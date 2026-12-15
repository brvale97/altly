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
        host.config.video_system_audio = True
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

    def test_audio_toggle_synced_and_used_for_next_recording(self):
        control = self.controller()
        with patch.object(control, "identify"), patch("video_app.save_config") as save:
            control.press()
            panel = control.picker
            self.assertTrue(panel.layers[0].toolbar.audio_button.isChecked())
            panel.layers[0].toolbar.audio_button.click()
            save.assert_called_once_with(control.host.config)
            self.assertFalse(control.host.config.video_system_audio)
            panel.set_mode(True)
            self.assertTrue(all(not layer.toolbar.audio_button.isChecked() for layer in panel.layers))
            panel.reject()
            control.press()
            panel = control.picker
            self.assertFalse(panel.layers[0].toolbar.audio_button.isChecked())
            with patch.object(picker.Window, "choose"), patch.object(control.strip, "begin", return_value=True), \
                    patch("video_app.threading.Thread"):
                panel.select(picker.Window(1, 1, "Test"))
                self.assertFalse(control.session.system_audio)
                control.result(None, "cancel")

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
                            start.assert_called_once_with(choose.return_value, source if demo else None)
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
