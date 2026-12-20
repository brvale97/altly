"""Run with the Windows video environment. No live desktop or microphone capture."""
import os
import unittest
from importlib.util import find_spec
from unittest.mock import Mock, patch

if os.name == "nt" and find_spec("winrt"):
    from PySide6.QtCore import QPoint, QRect, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMenu
    import video_picker as picker
    from video_strip import RecordingStrip
    from video_style import dock_side
    from video_capture import unpainted_growth


@unittest.skipUnless(os.name == "nt" and find_spec("winrt"), "Windows video only")
class ControlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def controller(self):
        import video_app as video
        import threading
        host = Mock(menu=QMenu())
        host.engine.lock = threading.Lock()
        host.engine.state = "idle"
        # A hosted runner may have no interactive capture session.
        support = patch.object(video, "GraphicsCaptureSession")
        support.start().is_supported.return_value = True
        self.addCleanup(support.stop)
        control = video.Controller(host)
        self.addCleanup(control.bar.close)
        self.addCleanup(control.strip.close)
        return control

    def test_system_audio_is_only_disabled_for_one_recording(self):
        control = self.controller()
        with patch.object(control, "identify"), patch.object(control.strip, "begin", return_value=True), \
                patch("video_app.threading.Thread"), patch.object(picker.Window, "choose"):
            for action in ("cancel", "disable", "default"):
                control.press()
                panel = control.picker
                button = panel.layers[0].toolbar.audio_button
                self.assertTrue(button.isChecked())
                self.assertEqual(button.text(), "")
                self.assertIn("System audio on", button.accessibleName())
                self.assertIn("System audio on", button.toolTip())
                if action != "default":
                    button.click()
                    self.assertIn("System audio off", button.accessibleName())
                    self.assertIn("System audio off", button.toolTip())
                    panel.set_mode(True)
                    self.assertTrue(all(not layer.toolbar.audio_button.isChecked() for layer in panel.layers))
                    panel.set_mode(False)
                if action == "cancel":
                    panel.reject()
                    continue
                panel.select(picker.Window(1, 1, "Test"))
                self.assertFalse(control.session.screen)
                self.assertEqual(control.session.system_audio, action == "default")
                control.result(None, "cancel")

    def test_mic_resets_and_is_independent_of_system_sound(self):
        control = self.controller()
        with patch.object(control, "identify"), patch.object(control.strip, "begin", return_value=True), \
                patch("video_app.threading.Thread"), patch.object(picker.Display, "choose"):
            for mic, system in ((False, True), (False, False), (True, False), (True, True)):
                control.press()
                panel = control.picker
                bar = panel.layers[0].toolbar
                self.assertTrue(bar.mic_button.isChecked() and bar.audio_button.isChecked())
                if not mic:
                    bar.mic_button.click()
                    self.assertEqual(bar.mic_button.accessibleName(), "Microphone off")
                if not system:
                    bar.audio_button.click()
                panel.set_mode(True)
                for layer in panel.layers:
                    self.assertEqual(layer.toolbar.mic_button.isChecked(), mic)
                    self.assertEqual(layer.toolbar.audio_button.isChecked(), system)
                panel.select(picker.Display(1, (0, 0, 100, 100)))
                self.assertTrue(control.session.screen)
                self.assertEqual((control.session.mic_enabled, control.session.system_audio), (mic, system))
                control.result(None, "cancel")

    def test_picker_toolbar_is_compact_and_keeps_controls_accessible(self):
        control = self.make_picker()
        bar = control.layers[0].toolbar
        self.assertLess(bar.width(), 420)
        self.assertEqual(bar.window_button.text().strip(), "Window")
        self.assertEqual(bar.screen_button.text().strip(), "Screen")
        self.assertEqual(bar.audio_button.text(), "")
        self.assertEqual(bar.mic_button.text(), "")
        self.assertIn("Microphone on", bar.mic_button.toolTip())
        self.assertEqual(bar.mic_button.accessibleName(), "Microphone on")
        self.assertTrue(bar.window_button.isChecked())
        self.assertTrue(bar.down.isChecked())
        self.assertFalse(bar.screen_button.isChecked())
        self.assertTrue(bar.window_group.property("active"))

        bar.screen_button.click()
        self.assertTrue(control.screen_mode)
        self.assertTrue(bar.screen_button.isChecked())
        self.assertFalse(bar.window_button.isChecked())
        self.assertFalse(bar.window_group.property("active"))

        bar.audio_button.click()
        self.assertFalse(control.system_audio)
        self.assertFalse(bar.audio_button.isChecked())
        self.assertIn("System audio off", bar.audio_button.accessibleName())
        self.assertIn("System audio off", bar.audio_button.toolTip())

        bar.close_button.click()
        self.assertTrue(control.done)

    def test_microphone_ownership(self):
        control = self.controller()
        control.host.engine.state = "recording"
        with patch.object(control, "identify"):
            control.press()
            self.assertEqual(control.state, "idle")
            self.assertEqual(control.host.engine.state, "recording")
            control.host.engine.state = "idle"
            control.press()
            self.assertEqual(control.host.engine.state, "video")
            control.press()
            self.assertEqual(control.host.engine.state, "idle")

    def test_demo_resets_after_one_accepted_source(self):
        control = self.controller()
        self.assertFalse(control.demo_action.isChecked())
        for screen in (True, False):
            control.demo_action.trigger()
            for accept, demo in ((False, False), (True, True), (True, False)):
                with patch.object(control, "identify"), patch.object(control, "start") as start:
                    control.press()
                    control.update_menu()
                    self.assertFalse(control.demo_action.isEnabled())
                    panel = control.picker
                    source = picker.Display(1, (0, 0, 100, 100)) if screen else picker.Window(1, 1, "Test")
                    with patch.object(type(source), "choose") as choose:
                        panel.set_mode(screen)
                        if accept:
                            panel.select(source)
                            start.assert_called_once_with(choose.return_value, source if demo else None,
                                                          mic_enabled=True, system_audio=True, screen=screen)
                        else:
                            panel.reject()
                            start.assert_not_called()
                    control.result(None, "cancel")
                    control.update_menu()
                    self.assertTrue(control.demo_action.isEnabled())
                    self.assertEqual(control.demo_action.isChecked(), not accept)

    def test_no_capture_if_visibility_cannot_be_set(self):
        control = self.controller()
        with patch.object(control.strip, "exclude_from_capture", return_value=False), patch("video_app.Recording") as recording:
            control.start(object())
            recording.assert_not_called()
            self.assertFalse(control.strip.isVisible())
            self.assertEqual(control.state, "idle")

    def test_demo_composites_only_the_widget_on_a_clean_source(self):
        import numpy as np
        from video_capture import with_controls
        src = np.zeros((300, 500, 4), dtype=np.uint8)
        bar = np.full((30, 70, 4), 255, dtype=np.uint8)
        bar[0] = 0
        frame = with_controls(src, (-30, 900, bar))
        self.assertEqual(frame[270, 0, 0], 0)
        self.assertEqual(frame[271, 0, 0], 255)
        self.assertFalse(src.any())
        self.assertFalse(frame[:, 70:].any())
        self.assertEqual(with_controls(src[:15,:15], (0, 0, bar)).shape, (15, 15, 4))

    def test_move_restore_and_discard_are_distinct(self):
        strip = RecordingStrip()
        self.addCleanup(strip.close)
        actions = []
        strip.stop.connect(lambda: actions.append("stop"))
        strip.cancel.connect(lambda: actions.append("cancel"))
        with patch.object(strip, "exclude_from_capture", return_value=True):
            strip.begin()
        area = strip.screen().availableGeometry()
        for edge in ("left", "right", "top", "bottom"):
            strip.place(area, area.center(), edge)
            self.assertTrue(strip.stop_button.isHidden())
            self.assertTrue(strip.cancel_button.isHidden())
            self.assertTrue(area.contains(strip.geometry()))
            QTest.mouseClick(strip, Qt.MouseButton.LeftButton)
            self.assertIsNone(strip.dock)
            self.assertTrue(area.contains(strip.geometry()))
        self.assertEqual(actions, [])
        strip.cancel_button.click()
        self.assertEqual(actions, ["cancel"])
        strip.stop_button.click()
        self.assertEqual(actions, ["cancel", "stop"])

    def test_resize_keeps_previous_picture_only_while_padding_is_transparent(self):
        import numpy as np
        bgra = np.zeros((506, 900, 4), dtype=np.uint8)
        bgra[:450, :800, 3] = 255
        self.assertTrue(unpainted_growth(bgra, 800, 450))
        self.assertFalse(unpainted_growth(bgra, 900, 506))
        bgra.fill(0)
        bgra.reshape(-1, 4)[:800*450, 3] = 255
        self.assertTrue(unpainted_growth(bgra, 800, 450))
        bgra[:, :, 3] = 255
        self.assertFalse(unpainted_growth(bgra, 800, 450))

    def test_negative_screen_coordinates(self):
        area = QRect(-1920, -180, 1920, 1080)
        self.assertIsNone(dock_side(area, area.center(), area.center()))
        self.assertEqual(dock_side(area, QPoint(-3, 80), area.center()), "right")
        self.assertEqual(dock_side(area, QPoint(-1900, 80), QPoint(-1960, 80)), "left")

    def make_picker(self):
        with patch.object(picker, "displays", return_value=[]):
            control = picker.Picker()
        self.addCleanup(control.reject)
        return control

    def test_press_and_release_must_match_highlight(self):
        control = self.make_picker()
        layer = control.layers[0]
        first = picker.Window(1, 1, "First"), (0, 0, 200, 200)
        second = picker.Window(2, 1, "Second"), (0, 0, 200, 200)
        control.highlight(first)
        with patch.object(layer, "hit", side_effect=[first, second]), patch.object(control, "select") as select:
            QTest.mouseClick(layer, Qt.MouseButton.LeftButton, pos=QPoint(160, 160))
            select.assert_not_called()

    def test_no_display_capture_in_window_mode_or_after_cancel(self):
        control = self.make_picker()
        display = picker.Display(1, (0, 0, 1920, 1080))
        with patch.object(picker.Display, "choose") as choose:
            control.select(display)
            control.set_mode(True)
            control.reject()
            control.select(display)
            choose.assert_not_called()

    def test_screen_mode_requires_click_and_accepts_once(self):
        control = self.make_picker()
        display = picker.Display(1, (0, 0, 1920, 1080))
        with patch.object(picker.Display, "choose") as choose:
            control.set_mode(True)
            choose.assert_not_called()
            control.select(display)
            control.select(display)
            choose.assert_called_once()
