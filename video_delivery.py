"""One local clip, one optional paste into the original T3 editor."""
from __future__ import annotations

import ctypes
import os
import re
import time

from dataclasses import dataclass
from pathlib import Path

import pyperclip

from voice_clipboard import clipboard_sequence, copy_file, copy_transcript, still_copied
from voice_note import editor_identity, target_mode
from windows_paste import INPUT, INPUT_KEYBOARD, KEYBDINPUT, KEYEVENTF_KEYUP, VK_CONTROL, VK_V, WindowsKeyboard

MAX_FILE = 50 * 1024 * 1024


@dataclass(frozen=True)
class Clip:
    path: Path
    size: int
    modified: int
    inode: int

    @classmethod
    def read(cls, directory, path):
        if path.parent != directory or not re.fullmatch(r"[a-f0-9]{32}\.mp4", path.name):
            return None
        try:
            if path.is_symlink() or not path.is_file():
                return None
            stat = path.stat()
            if stat.st_size:
                return cls(path, stat.st_size, stat.st_mtime_ns, stat.st_ino)
        except OSError:
            pass
        return None

    @property
    def as_path(self):
        return self.size > MAX_FILE

    def reference(self):
        machine = os.environ["COMPUTERNAME"].upper()
        return f"Schermvideo [{machine}] {self.path} "

    def copy(self, *, as_path=None, expected=None):
        if self.read(self.path.parent, self.path) != self:
            raise FileNotFoundError("Video has changed")
        if as_path is None:
            as_path = self.as_path
        if as_path:
            return copy_transcript(self.reference(), history=False, expected=expected)
        return copy_file(self.path, expected=expected)


def paste_once(keyboard):
    # Submit all four events together. Never retry a partial or uncertain result.
    events = (INPUT * 4)()
    for event, key, up in zip(events, (VK_CONTROL, VK_V, VK_V, VK_CONTROL), (False, False, True, True)):
        event.type = INPUT_KEYBOARD
        event.union.ki = KEYBDINPUT(wVk=key, dwFlags=KEYEVENTF_KEYUP if up else 0)
    if keyboard.user32.SendInput(4, events, ctypes.sizeof(INPUT)) != 4:
        raise OSError("Unconfirmed paste")


class Destination:
    def __init__(self):
        self.keyboard = WindowsKeyboard()
        self.window = self.keyboard.user32.GetForegroundWindow()
        self.editor = None
        self.used = False
        if self.window and target_mode(self.keyboard.foreground_app(), False) == "t3":
            self.editor = editor_identity(self.window, "video")
            if not self.foreground():
                self.editor = None

    def foreground(self):
        return self.keyboard.user32.GetForegroundWindow() == self.window

    def matches(self):
        return (self.editor and self.foreground() and
                target_mode(self.keyboard.foreground_app(), False) == "t3" and
                editor_identity(self.window, "video") == self.editor and self.foreground())

    def deliver(self, clip, *, return_to_editor=False):
        if self.used:
            return "check"
        self.used = True
        keyboard = self.keyboard
        before = clipboard_sequence()
        if self.editor and return_to_editor and not self.foreground():
            # Windows may refuse activation. Never redirect input to the current app.
            keyboard.user32.SetForegroundWindow(ctypes.c_void_p(self.window))
            time.sleep(.15)
        can_paste = self.matches()
        sequence = clip.copy(expected=before)
        if not sequence:
            return "saved"
        if clip.as_path:
            # CloseClipboard can synthesize CF_TEXT/CF_OEMTEXT and bump the
            # sequence after publishing Unicode. Validate the actual text too.
            sequence = clipboard_sequence()
            if pyperclip.paste() != clip.reference():
                return "saved"
        if not can_paste:
            return "copied"
        time.sleep(.08)
        if (not self.matches() or keyboard.held_modifiers() or not keyboard.clipboard_free()
                or (not clip.as_path and not still_copied(sequence))
                or clipboard_sequence() != sequence or not self.foreground()):
            return "saved"
        try:
            paste_once(keyboard)
        except OSError:
            return "check"
        return "issued"
