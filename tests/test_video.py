"""No desktop, real microphone, or live conversation required."""
import os
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from qt_support import install_missing_stubs
install_missing_stubs()

import video_delivery as delivery
from video_capture import AudioMix, dimensions, Recording, microphone


class VideoTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name)
        self.path = self.directory / ("d" * 32 + ".mp4")
        self.path.write_bytes(b"synthetic")
        self.clip = delivery.Clip.read(self.directory, self.path)
        self.keyboard = Mock()
        self.keyboard.foreground_app.return_value = "T3 Code (Beta).exe"
        self.keyboard.user32.GetForegroundWindow.return_value = 22
        self.keyboard.held_modifiers.return_value = ()
        for name, result in (("WindowsKeyboard", self.keyboard), ("editor_identity", b"original"),
                             ("clipboard_sequence", 8), ("copy_file", 8), ("still_copied", True),
                             ("copy_transcript", 5), ("paste_once", None)):
            replacement = patch.object(delivery, name, return_value=result)
            setattr(self, name, replacement.start())
            self.addCleanup(replacement.stop)
        host = patch.dict(os.environ, {"COMPUTERNAME": "Workstation"})
        host.start()
        self.addCleanup(host.stop)

    def test_one_file_one_attempt(self):
        dest = delivery.Destination()
        self.assertEqual(dest.deliver(self.clip), "issued")
        self.assertEqual(dest.deliver(self.clip), "check")
        self.paste_once.assert_called_once_with(self.keyboard)
        self.copy_file.assert_called_once_with(self.path, expected=8)
        self.copy_transcript.assert_not_called()

    def test_no_retry_after_ambiguous_result(self):
        self.paste_once.side_effect = OSError()
        dest = delivery.Destination()
        for _ in range(2):
            self.assertEqual(dest.deliver(self.clip), "check")
        self.paste_once.assert_called_once()

    def test_boundaries_and_path_text(self):
        with self.path.open("wb") as file:
            file.truncate(delivery.MAX_FILE)
        self.assertFalse(delivery.Clip.read(self.directory, self.path).as_path)
        with self.path.open("ab") as file:
            file.write(b"x")
        clip = delivery.Clip.read(self.directory, self.path)
        self.assertTrue(clip.as_path)
        self.assertEqual(clip.reference(), f"Schermvideo [WORKSTATION] {self.path} ")
        with patch.object(delivery.pyperclip, "paste", return_value=clip.reference()):
            self.assertEqual(delivery.Destination().deliver(clip), "issued")
        self.copy_file.assert_not_called()
        self.copy_transcript.assert_called_once_with(clip.reference(), history=False, expected=8)
        with patch.object(delivery.pyperclip, "paste", return_value="changed"):
            self.assertEqual(delivery.Destination().deliver(clip), "saved")
        self.paste_once.assert_called_once()

    def test_fails_closed_on_wrong_editor_or_window(self):
        for changed in [None, b"other"]:
            self.editor_identity.side_effect = [b"original", b"original", changed]
            self.assertEqual(delivery.Destination().deliver(self.clip), "saved")
        self.editor_identity.side_effect = None
        dest = delivery.Destination()
        self.keyboard.user32.GetForegroundWindow.return_value = 83
        self.assertEqual(dest.deliver(self.clip, return_to_editor=True), "copied")
        self.keyboard.foreground_app.return_value = "chrome.exe"
        self.assertEqual(delivery.Destination().deliver(self.clip), "copied")
        self.paste_once.assert_not_called()

    def test_clipboard_changed_before_or_after_copy(self):
        self.copy_file.return_value = 0
        self.assertEqual(delivery.Destination().deliver(self.clip), "saved")
        self.copy_file.return_value = 8
        self.clipboard_sequence.return_value = 9
        self.assertEqual(delivery.Destination().deliver(self.clip), "saved")
        self.paste_once.assert_not_called()

    def test_changed_file(self):
        self.path.write_bytes(b"replacement")
        with self.assertRaises(FileNotFoundError):
            self.clip.copy()
        self.assertIsNone(delivery.Clip.read(self.directory.parent, self.path))
        self.copy_file.assert_not_called()

    def test_screen_resolution_preserves_text_without_upscaling(self):
        for source, expected in [
            ((3840, 2160), (2560, 1440)),
            ((2160, 3840), (1440, 2560)),
            ((2560, 1440), (2560, 1440)),
            ((1920, 1080), (1920, 1080)),
            ((3840, 2400), (2304, 1440)),
            ((3440, 1440), (2560, 1070)),
            ((901, 1501), (900, 1500)),
        ]:
            with self.subTest(source=source):
                self.assertEqual(dimensions(*source, screen=True), expected)

    def test_window_preserves_tall_and_square_sources_within_pixel_budget(self):
        for source, expected in [
            ((1920, 2100), (1920, 2100)),
            ((2100, 1920), (2100, 1920)),
            ((3072, 3072), (2048, 2048)),
            ((3840, 2160), (2560, 1440)),
            ((2160, 3840), (1440, 2560)),
            ((901, 1501), (900, 1500)),
            ((320, 180), (320, 180)),
        ]:
            with self.subTest(source=source):
                self.assertEqual(dimensions(*source), expected)

    def test_discard(self):
        session = Recording()
        session.cancel()
        self.assertTrue(session.stop.is_set() and session.discard.is_set())

    def test_loopback_off_never_opens_output_and_failure_keeps_microphone(self):
        with patch("video_loopback.loopback", side_effect=OSError()), ExitStack() as cleanup:
            from video_loopback import loopback
            self.assertIsNone(Recording(system_audio=False).open_loopback(cleanup, 48000))
            loopback.assert_not_called()
            session = Recording(system_audio=True)
            with self.assertLogs(level="ERROR"):
                self.assertIsNone(session.open_loopback(cleanup, 44100))
            loopback.assert_called_once_with(44100)
            self.assertTrue(session.audio_failed)
            self.assertFalse(session.stop.is_set())

    def test_loopback_timing_across_mic_blocks_and_silent_gaps(self):
        import numpy as np
        mix = AudioMix(1000, 100_000_000)
        mix.add(98_000_000, np.full(4, .5))
        mix.add(104_000_000, np.full(4, -.5))
        mix.add(111_000_000, np.full(1, 1.))
        mic = np.full((1, 12), .25, dtype=np.float32)
        for pos in (0, 6):
            mix.mix(pos, mic[:, pos:pos+6])
        np.testing.assert_allclose(mic[0], [.65, .65, .25, .25, -.15, -.15, -.15, -.15, .25, .25, .25, 1.])
        self.assertFalse(mix.packets)

    def test_missing_configured_mic_does_not_open_another(self):
        settings = self.directory / "settings.json"
        settings.write_text('{"input_devices":["wasapi:Test device"]}')
        sd = Mock()
        sd.query_devices.return_value = [dict(name="Other", max_input_channels=1)]
        sd.query_hostapis.return_value = [dict(name="Windows WASAPI", devices=[0])]
        with patch.dict("sys.modules", {"sounddevice": sd}):
            with self.assertRaises(RuntimeError):
                microphone(settings, Mock())
        sd.InputStream.assert_not_called()
