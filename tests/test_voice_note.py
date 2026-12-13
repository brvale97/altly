"""Synthetic audio and isolated editor identities only."""
import os
import tempfile
import threading
import time
import unittest
import wave
from pathlib import Path
from unittest import mock

from qt_support import install_missing_stubs
install_missing_stubs()

import numpy as np
import engine
import voice_note
import voice_clipboard
from config_store import Config
from history import RecordingHistory


class VoiceNoteTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.done = threading.Event()
        self.states = []

        def state(value):
            self.states.append(value)
            if value in ("voice_copied", "voice_cancelled", "voice_failed", "voice_interrupted", "idle"):
                self.done.set()

        self.engine = engine.DictationEngine(
            Config(api_key="", auto_transcribe_voice=False), state_callback=state,
            recording_history=RecordingHistory(self.root / "history"),
        )
        self.engine._open_input = mock.Mock(return_value=(mock.Mock(), engine.InputChoice(3, "Synthetic", 1, True)))
        self.engine._watch_input = mock.Mock()
        self.engine.transcribe_and_output = mock.Mock()
        self.pcm = np.arange(16000, dtype=np.int16).reshape((-1, 1))
        self.copy = mock.Mock()
        self.file_copy = mock.Mock(return_value=87)
        for patch in (
            mock.patch.object(engine.config_store, "APP_DIR", self.root),
            mock.patch.object(engine, "play_sound"),
            mock.patch.object(voice_note.pyperclip, "copy", self.copy),
            mock.patch.object(voice_note, "copy_file", self.file_copy),
            mock.patch.dict(os.environ, {"COMPUTERNAME": "AMD"}),
            mock.patch.object(voice_note, "WindowsKeyboard"),
            mock.patch.object(engine, "speech_upload", side_effect=AssertionError),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def start(self):
        self.engine.toggle_recording(True)
        self.assertEqual(self.states, ["voice_recording"])
        self.engine.audio_callback(self.pcm, len(self.pcm), None, None)

    def test_voice_toggle_never_transcribes(self):
        self.start()
        self.engine.toggle_recording(True)
        self.assertTrue(self.done.wait(3))
        self.engine.transcribe_and_output.assert_not_called()
        self.assertEqual(self.states, ["voice_recording", "voice_saving", "voice_copied"])
        saved, = (self.root / "voice-notes").glob("*.wav")
        self.copy.assert_not_called()
        self.file_copy.assert_called_once_with(saved)
        self.assertEqual(self.engine.last_voice_path, saved)
        with wave.open(str(saved)) as audio:
            self.assertEqual((audio.getframerate(), audio.getnchannels(), audio.getsampwidth()), (16000, 1, 2))
            self.assertEqual(audio.readframes(16000), self.pcm.tobytes())
        self.assertFalse(self.engine.recordings.entries)

    def test_dictation_key_finishes_live_voice_once_and_pastes_text_only(self):
        self.engine.client = engine.QaClient(["Hele opname"])
        self.start()
        note = self.engine.active_session.voice
        note.start_window, note.window = 123, 0
        keyboard = voice_note.WindowsKeyboard.return_value
        keyboard.user32.GetForegroundWindow.return_value = 123
        keyboard.held_modifiers.return_value = ()
        keyboard.clipboard_free.return_value = True
        self.engine.audio_callback(-self.pcm, len(self.pcm), None, None)
        with mock.patch.object(voice_note.pyperclip, "paste", return_value="Hele opname "):
            self.engine.toggle_recording()
        self.assertEqual(self.states, ["voice_recording", "voice_saving", "processing", "idle"])
        self.engine._open_input.assert_called_once()
        self.assertEqual(self.engine.client.audio.transcriptions.calls, 1)
        self.file_copy.assert_not_called()
        self.copy.assert_called_once_with("Hele opname ")
        self.assertEqual(keyboard.send_key.call_count, 4)
        with wave.open(str(self.engine.last_voice_path)) as wav:
            self.assertEqual(wav.readframes(32000), self.pcm.tobytes() + (-self.pcm).tobytes())

    def test_live_dictation_respects_paste_preference(self):
        self.engine.client = engine.QaClient(["Hallo"])
        self.engine.config.paste_after_transcription = False
        self.start()
        with mock.patch.object(voice_note.VoiceNote, "paste_transcript") as paste:
            self.engine.toggle_recording()
        paste.assert_not_called()
        self.copy.assert_called_once_with("Hallo ")
        self.assertEqual(self.states[-1], "voice_text_ready")

    def test_live_dictation_never_pastes_after_window_editor_or_clipboard_change(self):
        note = voice_note.VoiceNote()
        note.start_window = note.window = 123
        note.editor = voice_note.Editor(b"composer")
        keyboard = voice_note.WindowsKeyboard.return_value
        keyboard.held_modifiers.return_value = ()
        keyboard.clipboard_free.return_value = True
        for hwnd, editor, clip in [(124, note.editor, "a"), (123, None, "a"), (123, note.editor, "b")]:
            keyboard.user32.GetForegroundWindow.return_value = hwnd
            with mock.patch.object(voice_note, "editor_identity", return_value=editor), \
                    mock.patch.object(voice_note.pyperclip, "paste", return_value=clip):
                self.assertFalse(note.paste_transcript("a"))
        keyboard.send_key.assert_not_called()

    def test_late_dictation_request_cannot_convert_a_finished_or_new_voice(self):
        self.engine.client = engine.QaClient(["Wrong note"])
        self.start()
        previous = self.engine.active_session.voice
        self.engine.stop_recording()
        self.engine.transcribe_voice(dictation_note=previous)
        self.engine.toggle_recording(True)
        self.engine.transcribe_voice(dictation_note=previous)
        self.assertEqual(self.engine.state, "recording")
        self.assertEqual(self.engine.client.audio.transcriptions.calls, 0)
        self.engine.cancel_voice()

    def test_voice_shortcut_during_regular_dictation_does_not_open_a_second_stream(self):
        self.engine.client = engine.QaClient(["Ordinary dictation"])
        self.engine.toggle_recording()
        current = self.engine.active_session
        self.engine.toggle_recording(True)
        self.assertIs(self.engine.active_session, current)
        self.assertIsNone(current.voice)
        self.engine._open_input.assert_called_once()
        self.engine.stop_recording()

    def _auto_setup(self):
        self.engine.client = engine.QaClient(["Hele opname"])
        self.engine.config.auto_transcribe_voice = True
        self.start()
        note = self.engine.active_session.voice
        note.paste_sequence = 87
        note.deliver = mock.Mock(return_value=True)
        return note

    def _wait_auto(self):
        deadline = time.monotonic() + 3
        while self.engine._auto_path is not None:
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.01)

    def test_auto_transcribes_after_paste_only_and_never_pastes_again(self):
        note = self._auto_setup()
        with mock.patch.object(engine, "VOICE_PASTE_GRACE_SECONDS", .05), \
                mock.patch.object(engine, "replace_if_unchanged", return_value=True) as replace, \
                mock.patch.object(engine, "paste_clipboard") as paste:
            self.engine.stop_recording()
            self.assertEqual(self.engine.state, "idle")
            self._wait_auto()
            note.deliver.assert_called_once_with(self.engine.last_voice_path)
            self.assertEqual(self.engine.client.audio.transcriptions.calls, 1)
            replace.assert_called_once_with(87, "Hele opname ", history=False)
            self.copy.assert_not_called()
            paste.assert_not_called()
            self.assertEqual(self.states[-2:], ["voice_transcribing", "voice_text_ready"])
            self.assertTrue(self.engine.last_voice_path.is_file())

    def test_auto_skips_interruption_and_opt_out(self):
        for case in ("interrupt", "off", "no_token", "clipboard_changed"):
            self.states.clear()
            note = self._auto_setup()
            note.interrupted = case == "interrupt"
            note.clipboard_replaced = case == "clipboard_changed"
            self.engine.config.auto_transcribe_voice = case != "off"
            if case == "no_token":
                note.paste_sequence = 0
            self.engine.stop_recording()
            self.assertIsNone(self.engine._auto_path)
            self.assertEqual(self.engine.client.audio.transcriptions.calls, 0)

    def test_opted_in_history_survives_delivery_failures_without_clobbering_clipboard(self):
        for case in ("changed", "no token", "busy", "delivery error", "ok"):
            self.states.clear()
            note = self._auto_setup()
            self.engine.config.voice_text_history = True
            self.engine.transcript_callback = mock.Mock()
            note.deliver.return_value = False
            note.clipboard_replaced = case == "changed"
            if case == "delivery error":
                note.deliver.side_effect = OSError("busy")
            if case == "no token":
                note.paste_sequence = 0
            with mock.patch.object(engine, "VOICE_PASTE_GRACE_SECONDS", 0), \
                    mock.patch.object(engine, "replace_if_unchanged", return_value=True,
                                      side_effect=OSError if case == "busy" else None) as replace:
                self.engine.stop_recording()
                self._wait_auto()
            self.engine.transcript_callback.assert_called_once_with("Hele opname")
            self.assertEqual(self.engine.last_voice_transcript, "Hele opname ")
            if case in ("ok", "busy"):
                replace.assert_called_once_with(87, "Hele opname ", history=True)
            else:
                replace.assert_not_called()
            self.assertEqual(self.states[-1], "voice_text_only" if case == "ok" else "voice_clipboard_changed")

    def test_auto_still_copies_text_and_offers_recovery_after_missing_paste(self):
        for uncertain in (False, True):
            self.states.clear()
            note = self._auto_setup()
            note.mode = "t3"
            note.unconfirmed = uncertain
            note.deliver.return_value = False
            with mock.patch.object(engine, "VOICE_PASTE_GRACE_SECONDS", 0), \
                    mock.patch.object(engine, "replace_if_unchanged", return_value=True) as replace:
                self.engine.stop_recording()
                self._wait_auto()
                replace.assert_called_once_with(87, "Hele opname ", history=False)
                result = "voice_check_draft" if uncertain else "voice_text_only"
                self.assertEqual(self.states[-2:], ["voice_recovering", result])
                self.assertEqual(self.engine.client.audio.transcriptions.calls, 1)
                self.assertTrue(self.engine.last_voice_path.is_file())

    def test_history_copies_selected_wav_or_path_without_pasting(self):
        self.start()
        self.engine.stop_recording()
        first = self.engine.last_voice_path
        os.utime(first, (100, 100))
        self.states.clear()
        self.start()
        self.engine.stop_recording()
        directory = first.parent
        (directory / "unrelated.wav").write_bytes(b"a" * 100)
        (directory / ("0" * 32 + ".part")).write_bytes(b"a" * 100)
        newer, older = voice_note.recent_voices(directory)
        self.assertEqual(older.path, first)
        self.assertIn("0:01", older.label())
        self.assertEqual(newer.path, self.engine.last_voice_path)
        self.file_copy.reset_mock()
        older.copy(directory)
        self.file_copy.assert_called_once_with(first)
        older.copy(directory, as_path=True)
        self.copy.assert_called_once_with(voice_note.reference(first))
        voice_note.WindowsKeyboard.return_value.send_key.assert_not_called()
        first.write_bytes(b"replaced")
        with self.assertRaises(FileNotFoundError):
            older.copy(directory)
        with self.assertRaises(FileNotFoundError):
            newer.copy(self.root)
        self.file_copy.assert_called_once()

    def test_t3_retry_only_before_first_paste_then_check_exact_chip(self):
        path = self.root / ("a" * 32 + ".wav")
        path.write_bytes(b"RIFF")
        original = voice_note.Editor(b"editor")
        other = voice_note.Editor(b"changed")
        confirmed = voice_note.Editor(b"editor", (path.name,))
        wrong = voice_note.Editor(b"editor", ("b" * 32 + ".wav",))
        kb = voice_note.WindowsKeyboard.return_value
        kb.held_modifiers.return_value = ()
        kb.clipboard_free.return_value = True
        kb.user32.GetForegroundWindow.return_value = 42
        for reads, keys, accepted in [
                ([None, original, original, confirmed], 4, True),
                ([original, original, confirmed], 4, True),
                ([original, wrong, wrong, wrong], 4, False),
                ([original, other], 4, False),
                ([None, other], 0, False),
                ([other], 0, False),
                ([confirmed], 0, False),
                ([None, None], 0, False)]:
            note = voice_note.VoiceNote()
            note.window, note.editor, note.mode = 42, original, "t3"
            kb.send_key.reset_mock()
            with self.subTest(reads=reads), mock.patch.object(voice_note, "editor_identity", side_effect=reads), \
                    mock.patch.object(voice_note, "still_copied", return_value=True):
                self.assertEqual(note.deliver(path), accepted)
                self.assertEqual(kb.send_key.call_count, keys)
                self.assertEqual(note.unconfirmed, bool(keys and not accepted))

        with mock.patch.object(voice_note, "paste_clipboard", side_effect=OSError("input error")) as send:
            self.assertFalse(note.deliver(path))
            self.assertTrue(note.unconfirmed)
            send.assert_called_once()

    def test_auto_preserves_newer_clipboard_and_reports_failure(self):
        for case in ("changed", "failed"):
            self.states.clear()
            self._auto_setup()
            with mock.patch.object(engine, "VOICE_PASTE_GRACE_SECONDS", 0), \
                    mock.patch.object(engine, "replace_if_unchanged", return_value=False) as replace, \
                    mock.patch.object(self.engine, "transcribe", return_value="Text",
                                      side_effect=TimeoutError if case == "failed" else None):
                self.engine.stop_recording()
                self._wait_auto()
                self.assertEqual(replace.call_count, int(case == "changed"))
                self.assertEqual(self.states[-1], "voice_clipboard_changed" if case == "changed" else "voice_text_failed")
                self.copy.assert_not_called()
                self.assertTrue(self.engine.last_voice_path.is_file())

    def test_auto_does_not_block_next_recording_or_replace_its_clipboard(self):
        self._auto_setup()
        busy, resume, done = threading.Event(), threading.Event(), threading.Event()
        def delayed(*args):
            busy.set()
            resume.wait(3)
            return "Stale"
        original = self.engine._auto_transcribe
        def worker(*args):
            original(*args)
            done.set()
        with mock.patch.object(self.engine, "_auto_transcribe", side_effect=worker), \
                mock.patch.object(self.engine, "transcribe", side_effect=delayed) as transcribe, \
                mock.patch.object(engine, "replace_if_unchanged") as replace:
            self.engine.stop_recording()
            self.assertTrue(busy.wait(3))
            self.engine.transcribe_voice()
            transcribe.assert_called_once()
            self.engine.toggle_recording(True)
            resume.set()
            self.assertTrue(done.wait(3))
            replace.assert_not_called()
            self.assertEqual(self.states[-1], "voice_recording")
            self.engine.cancel_voice()

    def test_discard(self):
        self.start()
        self.engine.cancel_voice()
        self.file_copy.assert_not_called()
        self.assertTrue(self.done.wait(3))
        self.copy.assert_not_called()
        self.assertFalse(list(self.root.rglob("*.wav")))
        self.assertEqual(self.states[-1], "voice_cancelled")

    def test_streams_to_disk_before_stop_and_cleans_up_on_quit(self):
        self.start()
        partial = self.engine.active_session.voice.writer.path
        deadline = time.monotonic() + 3
        while not partial.exists() or partial.stat().st_size < 16000:
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.01)
        self.assertFalse(list(self.root.rglob("*.wav")))
        self.engine.shutdown()
        self.assertFalse(partial.exists())
        self.copy.assert_not_called()

    def test_open_error_discards_partial_file(self):
        self.engine._open_input.side_effect = RuntimeError("no device")
        with self.assertRaises(RuntimeError):
            self.engine.start_recording(True)
        self.assertEqual(self.engine.state, "idle")
        self.assertFalse(list(self.root.rglob("*.part")))
        self.copy.assert_not_called()

    def test_storage_error_never_pastes_a_path(self):
        with mock.patch.object(voice_note.wave, "open", side_effect=OSError("disk full")):
            self.start()
            self.engine.stop_recording()
        self.assertEqual(self.states[-1], "voice_failed")
        self.assertFalse(list(self.root.rglob("*.part")))
        self.copy.assert_not_called()

    def test_long_recording_is_complete(self):
        self.start()
        for _ in range(1650):
            self.engine.audio_queue.put(self.pcm)
        self.engine.stop_recording()
        self.assertTrue(self.done.wait(10))
        saved, = (self.root / "voice-notes").glob("*.wav")
        self.assertEqual(saved.stat().st_size, 1651 * 32000 + 44)
        self.file_copy.assert_not_called()
        self.copy.assert_called_once_with(f"Spraakbericht [AMD] {saved} ")

    def test_windows_drop_is_unicode_files_only(self):
        path = self.root / "wéér een stem.wav"
        blob = voice_clipboard.drop_files(path)
        self.assertEqual(blob[:20], bytes([20]) + bytes(15) + bytes([1, 0, 0, 0]))
        self.assertEqual(blob[20:].decode("utf-16-le"), str(path) + "\0\0")

    def test_falls_back_to_path_on_file_clipboard_failure(self):
        self.file_copy.side_effect = OSError("clipboard unavailable")
        self.start()
        self.engine.stop_recording()
        self.copy.assert_called_once_with(voice_note.reference(self.engine.last_voice_path))

    def test_editor_and_aggregate_budget(self):
        name = "a" * 32 + ".wav"
        previous = self.root / name
        previous.write_bytes(b"0123456789")
        current = self.root / "current.wav"
        current.write_bytes(b"1234")
        snapshot = voice_note.parse_editor(b"ZWQ=|" + name.encode())
        self.assertEqual(snapshot.wavs, (name,))
        self.assertIsNone(voice_note.parse_editor(b"not a reply"))
        with mock.patch.object(voice_note, "MAX_AUDIO_BYTES", 14):
            self.assertTrue(voice_note.fits_audio_budget(current, snapshot))
            current.write_bytes(b"12345")
            self.assertFalse(voice_note.fits_audio_budget(current, snapshot))
            for invalid in ("?", "../file.wav", "b"*32 + ".wav"):
                self.assertFalse(voice_note.fits_audio_budget(current, voice_note.Editor(b"id", (invalid,))))

    def test_chat_paste_is_opt_in_and_limited_to_chat_apps_and_browsers(self):
        for app in ("WhatsApp.Root.exe", "WHATSAPP.EXE"):
            self.assertEqual(voice_note.target_mode(app, True), "whatsapp")
            self.assertEqual(voice_note.target_mode(app, False), "")
        for app in ("Signal.exe", "Messenger.exe",
                    "Discord.exe", "ms-teams.exe", "Telegram.exe", "Slack.exe"):
            self.assertEqual(voice_note.target_mode(app, True), "chat")
            self.assertEqual(voice_note.target_mode(app, False), "")
        for app in ("chrome.exe", "msedge.exe", "firefox.exe", "brave.exe"):
            self.assertEqual(voice_note.target_mode(app, True), "web")
            self.assertEqual(voice_note.target_mode(app, False), "")
        for app in ("explorer.exe", "cmd.exe", "notepad.exe", "other-signal.exe", ""):
            self.assertEqual(voice_note.target_mode(app, True), "")
        self.assertEqual(voice_note.target_mode("T3 Code (Beta).exe", False), "t3")

    def test_messenger_web_pastes_one_mp3_and_keeps_transcript_for_manual_drag(self):
        self.engine.config.auto_transcribe_voice = True
        self.engine.config.voice_text_history = True
        self.engine.client = engine.QaClient(["Hele opname"])
        self.start()
        note = self.engine.active_session.voice
        note.mode, note.window = "web", 123
        note.editor = voice_note.parse_editor(b"YWJj|@messenger")
        self.assertTrue(note.editor.messenger)
        self.assertFalse(note.editor.whatsapp)
        kb = voice_note.WindowsKeyboard.return_value
        kb.user32.GetForegroundWindow.return_value = 123
        kb.held_modifiers.return_value = ()
        kb.clipboard_free.return_value = True
        with mock.patch.object(voice_note, "editor_identity", return_value=note.editor), \
                mock.patch.object(voice_note, "clipboard_sequence", return_value=31), \
                mock.patch.object(voice_note, "still_copied", return_value=True), \
                mock.patch.object(engine, "VOICE_PASTE_GRACE_SECONDS", 0), \
                mock.patch.object(engine, "replace_if_unchanged", return_value=True) as replace:
            self.engine.stop_recording()
            self._wait_auto()
        wav = self.engine.last_voice_path
        self.assertEqual(wav.read_bytes()[44:], self.pcm.tobytes())
        mp3 = wav.with_suffix(".mp3")
        self.file_copy.assert_called_once_with(mp3, expected=31)
        self.assertEqual(self.engine.messenger_attachment.path, mp3)
        self.assertEqual(self.engine.client.audio.transcriptions.calls, 1)
        self.assertEqual(kb.send_key.call_count, 4)
        replace.assert_called_once_with(87, "Hele opname ", history=True)
        self.assertEqual(self.states[-1], "voice_messenger_ready")
        self.copy.assert_not_called()

    def test_whatsapp_pastes_one_mp3_and_transcribes_original_wav(self):
        self.engine.config.auto_transcribe_voice = True
        self.engine.client = engine.QaClient(["Hele opname"])
        self.start()
        note = self.engine.active_session.voice
        note.mode, note.window = "whatsapp", 123
        note.editor = voice_note.parse_editor(b"YWJj|@whatsapp")
        self.assertTrue(note.editor.whatsapp)
        self.assertFalse(note.editor.wavs)
        kb = voice_note.WindowsKeyboard.return_value
        kb.user32.GetForegroundWindow.return_value = 123
        kb.held_modifiers.return_value = ()
        kb.clipboard_free.return_value = True
        with mock.patch.object(voice_note, "editor_identity", return_value=note.editor), \
                mock.patch.object(voice_note, "clipboard_sequence", return_value=31), \
                mock.patch.object(voice_note, "still_copied", return_value=True), \
                mock.patch.object(engine, "VOICE_PASTE_GRACE_SECONDS", 0), \
                mock.patch.object(engine, "replace_if_unchanged", return_value=True) as replace:
            self.engine.stop_recording()
            self._wait_auto()
        wav = self.engine.last_voice_path
        self.assertEqual(wav.suffix, ".wav")
        self.assertEqual(wav.read_bytes()[44:], self.pcm.tobytes())
        mp3 = wav.with_suffix(".mp3")
        self.file_copy.assert_called_once_with(mp3, expected=31)
        self.assertTrue(mp3.read_bytes().startswith(b"\xff"))
        self.assertLess(mp3.stat().st_size, wav.stat().st_size)
        self.assertEqual(kb.send_key.call_count, 4)
        self.assertTrue(self.engine.last_voice_mp3)
        replace.assert_called_once_with(87, "Hele opname ", history=False)
        self.assertEqual(self.engine.client.audio.transcriptions.calls, 1)
        self.copy.assert_not_called()
        saved, = voice_note.recent_voices(wav.parent)
        saved.copy(wav.parent, mp3_sequence=56)
        self.file_copy.assert_called_with(mp3, expected=56)
        self.assertEqual(kb.send_key.call_count, 4)

    def test_whatsapp_changed_clipboard_and_conversion_failure_never_paste_wav_or_path(self):
        self.start()
        self.engine.stop_recording()
        wav = self.engine.last_voice_path
        self.file_copy.reset_mock()
        with mock.patch.object(voice_note, "clipboard_sequence", return_value=31):
            note = voice_note.VoiceNote()
            note.mode, note.editor = "web", voice_note.Editor(b"chat", whatsapp=True)
            self.file_copy.return_value = 0
            self.assertFalse(note.deliver(wav))
            self.assertTrue(note.clipboard_replaced)
            self.file_copy.assert_called_once_with(wav.with_suffix(".mp3"), expected=31)
            self.file_copy.reset_mock()
            with mock.patch("lameenc.Encoder", side_effect=ValueError):
                note = voice_note.VoiceNote()
                note.mode = "whatsapp"
                self.assertFalse(note.deliver(wav))
                self.assertEqual(note.paste_sequence, 31)
                self.assertFalse(note.clipboard_replaced)
                self.assertFalse(list(wav.parent.glob("*.tmp")))
                self.assertTrue(wav.exists())
                self.file_copy.assert_not_called()
            self.copy.assert_not_called()
            voice_note.WindowsKeyboard.return_value.send_key.assert_not_called()

    def test_chat_file_only_ignores_t3_budget_and_never_pastes_a_path(self):
        note = voice_note.VoiceNote()
        note.window, note.editor = 123, voice_note.Editor(b"chat")
        path = self.root / "example.wav"
        path.write_bytes(b"RIFF")
        kb = voice_note.WindowsKeyboard.return_value
        kb.user32.GetForegroundWindow.return_value = 123
        kb.held_modifiers.return_value = ()
        kb.clipboard_free.return_value = True
        for mode in ("chat", "web"):
            note.mode = mode
            with mock.patch.object(voice_note, "MAX_AUDIO_BYTES", 1), \
                    mock.patch.object(voice_note, "editor_identity", return_value=note.editor) as identify, \
                    mock.patch.object(voice_note, "still_copied", return_value=True):
                self.file_copy.side_effect = None
                kb.send_key.reset_mock()
                self.assertTrue(note.deliver(path))
                identify.assert_called_once_with(123, mode)
                self.assertEqual(note.paste_sequence, 87)
                self.assertEqual(kb.send_key.call_count, 4)
                self.file_copy.side_effect = OSError("clipboard busy")
                self.assertFalse(note.deliver(path))
                self.assertEqual(kb.send_key.call_count, 4)
                self.copy.assert_not_called()

    def test_changed_chat_editor_or_focus_keeps_file_for_manual_paste(self):
        note = voice_note.VoiceNote()
        note.window, note.editor, note.mode = 123, voice_note.Editor(b"original"), "chat"
        kb = voice_note.WindowsKeyboard.return_value
        kb.held_modifiers.return_value = ()
        kb.clipboard_free.return_value = True
        for handle, editor in [(124, note.editor), (123, None), (123, voice_note.Editor(b"other"))]:
            kb.user32.GetForegroundWindow.return_value = handle
            with mock.patch.object(voice_note, "editor_identity", return_value=editor), \
                    mock.patch.object(voice_note, "still_copied", return_value=True):
                self.assertFalse(note.deliver(self.root / "example.wav"))
                self.assertTrue(note.as_file)
                kb.send_key.assert_not_called()

    def test_file_guard_checks_sequence_and_existing_attachments(self):
        path = self.root / "test.wav"
        path.write_bytes(b"RIFF")
        note = voice_note.VoiceNote()
        note.window, note.editor = 123, voice_note.Editor(b"composer")
        keyboard = voice_note.WindowsKeyboard.return_value
        keyboard.user32.GetForegroundWindow.return_value = 123
        keyboard.held_modifiers.return_value = ()
        keyboard.clipboard_free.return_value = True
        for seq, target, expected in [(False, note.editor, False), (True, None, False),
                                      (True, voice_note.Editor(b"composer", ("?",)), False),
                                      (True, note.editor, True)]:
            with mock.patch.object(voice_note, "editor_identity", return_value=target), \
                    mock.patch.object(voice_note, "still_copied", return_value=seq):
                keyboard.send_key.reset_mock()
                self.assertEqual(note.deliver(path), expected)
                self.assertEqual(keyboard.send_key.call_count, 4 if expected else 0)
        self.copy.assert_not_called()

    def test_paste_only_when_window_editor_and_clipboard_still_match(self):
        note = voice_note.VoiceNote()
        path = self.root / "path"
        path.write_bytes(b"test")
        self.file_copy.side_effect = OSError("file clipboard unavailable")
        note.window, note.editor = 123, voice_note.Editor(b"composer-1")
        keyboard = voice_note.WindowsKeyboard.return_value
        keyboard.held_modifiers.return_value = ()
        keyboard.clipboard_free.return_value = True
        for hwnd, identity, clip, expected in [
            (124, note.editor, voice_note.reference(path), False),
            (123, voice_note.Editor(b"composer-2"), voice_note.reference(path), False),
            (123, None, voice_note.reference(path), False),
            (123, note.editor, "other", False),
            (123, note.editor, voice_note.reference(path), True),
        ]:
            with self.subTest(hwnd=hwnd, identity=identity, clip=clip), \
                    mock.patch.object(voice_note, "editor_identity", return_value=identity), \
                    mock.patch.object(voice_note.pyperclip, "paste", return_value=clip):
                keyboard.user32.GetForegroundWindow.return_value = hwnd
                keyboard.send_key.reset_mock()
                self.assertEqual(note.deliver(path), expected)
                self.assertEqual(keyboard.send_key.call_count, 4 if expected else 0)

    def test_correct_during_recording_copies_text_and_never_pastes_file_or_text(self):
        self.engine.client = engine.QaClient(["Grok werkt."])
        self.engine.config.word_replacements = (("Grok", "Groq"),)
        self.engine.config.remove_final_period = True
        self.start()
        with mock.patch.object(engine, "paste_clipboard") as paste:
            self.engine.transcribe_voice()
        self.assertEqual(self.engine.state, "idle")
        self.assertEqual(self.states[-2:], ["processing", "voice_text_ready"])
        self.file_copy.assert_not_called()
        paste.assert_not_called()
        self.copy.assert_called_once_with("Groq werkt ")
        self.assertTrue(self.engine.last_voice_path.is_file())
        self.assertFalse(self.engine.recordings.entries)

    def test_after_stop_converts_original_without_replacing_attachment_or_creating_history(self):
        self.engine.client = engine.QaClient(["Tekst van de opname"])
        self.start()
        self.engine.stop_recording()
        path = self.engine.last_voice_path
        original = path.read_bytes()
        self.assertEqual(self.engine.client.audio.transcriptions.calls, 0)
        self.engine.transcribe_voice()
        self.assertEqual(self.engine.client.audio.transcriptions.calls, 1)
        self.assertEqual(self.states[-1], "voice_text_ready")
        self.copy.assert_called_once_with("Tekst van de opname ")
        self.file_copy.assert_called_once_with(path)
        self.assertEqual(path.read_bytes(), original)
        self.assertFalse(self.engine.recordings.entries)

    def test_cancel_never_revives_an_older_recording(self):
        self.engine.client = engine.QaClient(["Old"])
        self.start()
        self.engine.stop_recording()
        self.states.clear()
        self.start()
        self.engine.cancel_voice()
        self.engine.transcribe_voice(recent_only=False)
        self.assertEqual(self.states[-1], "voice_missing")
        self.assertEqual(self.engine.client.audio.transcriptions.calls, 0)

    def test_shortcut_expires_but_tray_still_works(self):
        self.engine.client = engine.QaClient(["Later"])
        self.start()
        self.engine.stop_recording()
        self.engine.last_voice_time -= engine.RECENT_VOICE_SECONDS + 1
        self.engine.transcribe_voice()
        self.assertEqual(self.states[-1], "voice_expired")
        self.assertEqual(self.engine.client.audio.transcriptions.calls, 0)
        self.engine.transcribe_voice(recent_only=False)
        self.copy.assert_called_once_with("Later ")

    def test_missing_or_changed_file_is_not_transcribed(self):
        self.engine.client = engine.QaClient(["Old"])
        self.start()
        self.engine.stop_recording()
        path = self.engine.last_voice_path
        path.write_bytes(b"changed")
        self.engine.transcribe_voice()
        self.assertEqual(self.states[-1], "voice_missing")
        path.unlink()
        self.engine.transcribe_voice(recent_only=False)
        self.assertEqual(self.engine.client.audio.transcriptions.calls, 0)
        self.copy.assert_not_called()

    def test_missing_key_and_failed_transcription_preserve_wav_for_retry(self):
        self.start()
        self.engine.transcribe_voice()
        self.assertEqual(self.states[-1], "voice_key_missing")
        self.engine.client = engine.QaClient(["failure"])
        with mock.patch.object(self.engine, "transcribe", side_effect=RuntimeError("test")):
            self.engine.transcribe_voice()
        self.assertEqual(self.states[-1], "voice_text_failed")
        self.assertTrue(self.engine.last_voice_path.is_file())
        self.assertEqual(self.engine.state, "idle")
        self.file_copy.assert_not_called()
        self.copy.assert_not_called()

    def test_double_click_and_dictation_in_progress_do_not_start_another_request(self):
        self.engine.client = engine.QaClient(["Test"])
        self.start()
        self.engine.stop_recording()
        busy = threading.Event()
        resume = threading.Event()
        def transcribe(*args):
            busy.set()
            resume.wait(3)
            return "Ready"
        with mock.patch.object(self.engine, "transcribe", side_effect=transcribe) as request:
            self.engine.on_voice_text()
            self.assertTrue(busy.wait(3))
            self.engine.transcribe_voice()
            request.assert_called_once()
            self.done.clear()
            resume.set()
            deadline = time.monotonic() + 3
            while self.engine.state != "idle":
                self.assertLess(time.monotonic(), deadline)
                time.sleep(.01)
            self.engine.state = "recording"
            self.engine.active_session = mock.Mock(voice=None)
            self.engine.transcribe_voice()
            request.assert_called_once()
            self.assertEqual(self.engine.state, "recording")

    def test_installed_config_used_only_for_explicit_conversion_and_not_saved(self):
        config = Config(api_key="test-key", model="whisper-large-v3", language="nl", cleanup_enabled=False,
                        auto_transcribe_voice=False)
        client = mock.Mock()
        client.audio.transcriptions.create.return_value = mock.Mock(text="Hallo", segments=[])
        self.engine.config = config
        self.engine.client = client
        with mock.patch.object(engine.config_store, "load_config") as read, \
                mock.patch.object(engine, "voice_uploads", return_value=[("test.wav", b"RIFF")]), \
                mock.patch.object(engine.config_store, "save_config") as save:
            self.start()
            self.engine.stop_recording()
            read.assert_not_called()
            self.engine.transcribe_voice()
            read.assert_not_called()
            save.assert_not_called()
        kwargs = client.audio.transcriptions.create.call_args.kwargs
        self.assertEqual(kwargs["model"], "whisper-large-v3")
        self.assertEqual(kwargs["language"], "nl")
        self.assertIs(self.engine.config, config)
        self.assertIs(self.engine.client, client)
        self.copy.assert_called_once_with("Hallo ")

    def test_middle_chunk_failure_never_copies_partial_text(self):
        self.engine.client = mock.Mock()
        self.start()
        self.engine.stop_recording()
        with mock.patch.object(engine, "voice_uploads", return_value=[("a", b"1"), ("b", b"2")]), \
                mock.patch.object(self.engine, "transcribe", side_effect=["part one", TimeoutError()]):
            self.engine.transcribe_voice()
        self.assertEqual(self.states[-1], "voice_text_failed")
        self.copy.assert_not_called()
        self.assertTrue(self.engine.last_voice_path.is_file())

    def test_silence_never_calls_service(self):
        self.engine.client = mock.Mock()
        self.start()
        with mock.patch.object(engine, "voice_uploads", return_value=iter(())):
            self.engine.transcribe_voice()
        self.assertEqual(self.states[-1], "voice_silent")
        self.engine.client.audio.transcriptions.create.assert_not_called()
        self.copy.assert_not_called()
