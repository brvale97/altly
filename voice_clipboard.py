"""Publish a file or text. Check clipboard ownership while holding the Windows lock."""

from __future__ import annotations

import ctypes
import struct
import time
from ctypes import wintypes as w
from pathlib import Path

CF_HDROP = 15
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 2
GMEM_ZEROINIT = 0x40


def drop_files(path: Path) -> bytes:
    # DROPFILES followed by a double-NUL-terminated list of absolute UTF-16 paths.
    header = struct.pack("<IiiII", 20, 0, 0, 0, 1)
    return header + (str(path.absolute()) + "\0\0").encode("utf-16-le")


def copy_file(path: Path, *, expected: int | None = None) -> int:
    """Return the clipboard sequence number while we still own the write lock."""
    return _publish(CF_HDROP, drop_files(path), expected)


def copy_transcript(text: str, *, history: bool, expected: int | None = None) -> int:
    return _publish(CF_UNICODETEXT, (text + "\0").encode("utf-16-le"), expected, history=history)


def replace_if_unchanged(sequence: int, text: str, *, history: bool = False) -> bool:
    if not sequence:
        return False
    return bool(copy_transcript(text, expected=sequence, history=history))


def clipboard_sequence() -> int:
    user = ctypes.WinDLL("user32")
    user.GetClipboardSequenceNumber.restype = w.DWORD
    return user.GetClipboardSequenceNumber()


def _publish(format_id: int, data: bytes, expected: int | None = None, *, history: bool = False) -> int:
    user = ctypes.WinDLL("user32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    user.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int,
                                     ctypes.c_int, ctypes.c_int, ctypes.c_int, w.HWND, w.HMENU,
                                     w.HINSTANCE, w.LPVOID]
    user.CreateWindowExW.restype = w.HWND
    user.DestroyWindow.argtypes = [w.HWND]
    user.OpenClipboard.argtypes = [w.HWND]
    user.SetClipboardData.argtypes = [w.UINT, w.HANDLE]
    user.SetClipboardData.restype = w.HANDLE
    user.GetClipboardSequenceNumber.restype = w.DWORD
    user.RegisterClipboardFormatW.argtypes = [w.LPCWSTR]
    user.RegisterClipboardFormatW.restype = w.UINT
    kernel.GlobalAlloc.argtypes = [w.UINT, ctypes.c_size_t]
    kernel.GlobalAlloc.restype = w.HGLOBAL
    kernel.GlobalFree.argtypes = [w.HGLOBAL]
    kernel.GlobalFree.restype = w.HGLOBAL
    kernel.GlobalLock.argtypes = [w.HGLOBAL]
    kernel.GlobalLock.restype = w.LPVOID
    kernel.GlobalUnlock.argtypes = [w.HGLOBAL]

    owner = user.CreateWindowExW(0, "STATIC", None, 0, 0, 0, 0, 0, None, None, None, None)
    if not owner:
        raise ctypes.WinError(ctypes.get_last_error())
    handle = None
    try:
        handle = kernel.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        address = kernel.GlobalLock(handle)
        if not address:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            ctypes.memmove(address, data, len(data))
        finally:
            kernel.GlobalUnlock(handle)
        deadline = time.monotonic() + 0.5
        while not user.OpenClipboard(owner):
            if time.monotonic() >= deadline:
                raise ctypes.WinError(ctypes.get_last_error())
            time.sleep(.01)
        try:
            if expected is not None and user.GetClipboardSequenceNumber() != expected:
                return 0
            if not user.EmptyClipboard():
                raise ctypes.WinError(ctypes.get_last_error())
            # Zero DWORDs opt out. Only opted-in transcripts may enter local
            # clipboard history. Never allow cloud sync or file history.
            for name in ("CanIncludeInClipboardHistory", "CanUploadToCloudClipboard"):
                fmt = user.RegisterClipboardFormatW(name)
                flag = kernel.GlobalAlloc(GMEM_MOVEABLE | GMEM_ZEROINIT, 4)
                if flag and name == "CanIncludeInClipboardHistory" and history and format_id == CF_UNICODETEXT:
                    ptr = kernel.GlobalLock(flag)
                    if not ptr:
                        error = ctypes.get_last_error()
                        kernel.GlobalFree(flag)
                        raise ctypes.WinError(error)
                    w.DWORD.from_address(ptr).value = 1
                    kernel.GlobalUnlock(flag)
                if not flag or not fmt or not user.SetClipboardData(fmt, flag):
                    error = ctypes.get_last_error()
                    if flag:
                        kernel.GlobalFree(flag)
                    raise ctypes.WinError(error)
            if not user.SetClipboardData(format_id, handle):
                raise ctypes.WinError(ctypes.get_last_error())
            handle = None  # Ownership transferred to Windows.
            return user.GetClipboardSequenceNumber()
        finally:
            user.CloseClipboard()
    finally:
        if handle:
            kernel.GlobalFree(handle)
        user.DestroyWindow(owner)


def still_copied(sequence: int) -> bool:
    user = ctypes.WinDLL("user32")
    user.GetClipboardSequenceNumber.restype = w.DWORD
    return bool(sequence and user.IsClipboardFormatAvailable(CF_HDROP)
                and user.GetClipboardSequenceNumber() == sequence)
