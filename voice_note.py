"""Windows voice notes. Only T3 can receive a local path instead of a file."""

from __future__ import annotations

import base64
import hashlib
import logging
import os
import queue
import re
import subprocess
import threading
import time
import uuid
import wave
from dataclasses import dataclass
from pathlib import Path

import pyperclip

from voice_clipboard import clipboard_sequence, copy_file, still_copied
from windows_paste import WindowsKeyboard, paste_clipboard

# Use Windows' built-in UI Automation client. Read the editor identity, never
# the draft text. Chromium can take a moment to publish its accessibility tree.
_EDITOR = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
function Read-Chat($root, $e, $mode) {
    $current = $e.Current
    if (!$current.IsEnabled -or $current.IsPassword) { return '-' }
    $label = $current.Name
    if ($label -match '(?i)search|zoeken|zoek |filter|password|wachtwoord|address bar|adresbalk') { return '-' }
    if ($e.GetCurrentPropertyValue([Windows.Automation.ValuePattern]::IsReadOnlyProperty) -eq $true) { return '-' }
    $message = $label -match '(?i)(^|\s)(message|bericht|mensaje|nachricht|mensagem|messaggio|aa)(\s|$|[.:,])'
    $composer = $current.ClassName -match '(^| )(ql-editor|ProseMirror|QTextEdit|compose-input|input-message-input|slateTextArea_\w+)( |$)'
    $wa = $mode -eq 'whatsapp'
    $messenger = $false
    $id = ($e.GetRuntimeId() -join '.') + '|' + $label + '|' + $root.Current.Name
    if ($mode -eq 'web') {
        # A browser edit alone could be a search box, form or address bar.
        # Only inspect the ancestor document URL, never the editable value.
        $node = $e
        $url = $null
        for ($i=0; $i -lt 50; $i++) {
            $node = [Windows.Automation.TreeWalker]::ControlViewWalker.GetParent($node)
            if (!$node) { break }
            if ($node.Current.ControlType -eq [Windows.Automation.ControlType]::Document) {
                $url = $node.GetCurrentPropertyValue([Windows.Automation.ValuePattern]::ValueProperty)
                break
            }
        }
        if (!$url -or $url -notmatch '^https://((www\.)?messenger\.com/|((www|web|m)\.)?facebook\.com/|web\.whatsapp\.com/|web\.telegram\.org/|((canary|ptb)\.)?discord\.com/channels/|app\.slack\.com/|teams\.(live|microsoft)\.com/|chat\.google\.com/)') { return '-' }
        # Messenger exposes "Chatbericht" as HelpText on Dutch Chrome.
        # Only accept this hint in the message editor on a thread route.
        if ($url -match '^https://(?:(?:www\.)?messenger\.com|(?:(?:www|web|m)\.)?facebook\.com/messages)/(?:e2ee/)?t/[^/?#]+/?(?:[?#].*)?$') {
            # A same-document navigation can leave Chromium's accessible
            # Document URL stale. Bind to the visible address as well.
            $barClass = New-Object Windows.Automation.PropertyCondition([Windows.Automation.AutomationElement]::ClassNameProperty,'OmniboxViewViews')
            $bar = $root.FindFirst([Windows.Automation.TreeScope]::Descendants, $barClass)
            if ($bar) {
                if ($bar.Current.HasKeyboardFocus -or $bar.Current.IsPassword) { return '-' }
                $address = $bar.GetCurrentPropertyValue([Windows.Automation.ValuePattern]::ValueProperty)
                if ($address -notmatch '^(?:https://)?(?:(?:www\.)?messenger\.com|(?:(?:www|web|m)\.)?facebook\.com/messages)/(?:e2ee/)?t/[^/?#]+/?(?:[?#].*)?$') { return '-' }
                $id = ($e.GetRuntimeId() -join '.') + '|' + $label + '|' + $address.Split('?')[0].Split('#')[0]
                if ($current.ClassName -match '(^| )notranslate( |$)' -and
                    $current.HelpText -match '^(Chatbericht|Chat message|Message|Bericht|Aa)$') { $message = $true }
            }
            if (!$message) { return '-' }
            $messenger = $true
            $url = $url.Split('?')[0].Split('#')[0]
        }
        if ($url -match '^https://([^/]+\.)?facebook\.com/' -and !$message) { return '-' }
        $wa = $url -match '^https://web\.whatsapp\.com/'
        $id += '|' + $url
    }
    if ($wa) {
        # WebView2 can expose the placeholder only as HelpText, with a
        # conversation-specific accessible name. Keep that name in the hash.
        if ($current.HelpText -match '^(Typ een bericht|Type a message)[. ]*$' -and
            $label -match '^(Typ|Type|Write|Schrijf)') { $message = $true }
    }
    if (!($message -or $composer)) { return '-' }
    $pattern = $e.GetCurrentPattern([Windows.Automation.TextPattern]::Pattern)
    foreach ($range in $pattern.GetSelection()) {
        if ($range.CompareEndpoints('Start',$range,'End') -ne 0) { return '-' }
    }
    # Keep window titles and document URLs inside the UI Automation helper.
    $hash = [Security.Cryptography.SHA256]::Create()
    $suffix = if ($wa) { '|@whatsapp' } elseif ($messenger) { '|@messenger' } else { '|' }
    try { return [Convert]::ToBase64String($hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($id))) + $suffix }
    finally { $hash.Dispose() }
}
function Read-Editor([long]$handle, $mode) {
    $video = $mode -eq 'video'
    if ($video) { $mode = 't3' }
    $root = [Windows.Automation.AutomationElement]::FromHandle([IntPtr]$handle)
    if ($mode -eq 'whatsapp' -and $root.Current.ClassName -eq 'WinUIDesktopWin32WindowClass') {
        # The WinUI root stops at the WebView2 boundary. Reopen its input
        # site by HWND, scoped to this window, to reach the actual edits.
        $filter = New-Object Windows.Automation.PropertyCondition([Windows.Automation.AutomationElement]::ClassNameProperty,'InputSiteWindowClass')
        $site = $root.FindFirst([Windows.Automation.TreeScope]::Descendants, $filter)
        if (!$site -or !$site.Current.NativeWindowHandle) { return '-' }
        $root = [Windows.Automation.AutomationElement]::FromHandle([IntPtr]$site.Current.NativeWindowHandle)
    }
    $cond = New-Object Windows.Automation.PropertyCondition([Windows.Automation.AutomationElement]::ControlTypeProperty,[Windows.Automation.ControlType]::Edit)
    if ($mode -eq 'whatsapp') {
        $focused = New-Object Windows.Automation.PropertyCondition([Windows.Automation.AutomationElement]::HasKeyboardFocusProperty,$true)
        $cond = New-Object Windows.Automation.AndCondition($cond,$focused)
    }
    for ($n = 0; $n -lt 6; $n++) {
        foreach ($e in $root.FindAll([Windows.Automation.TreeScope]::Descendants, $cond)) {
            if ($mode -ne 't3' -and $e.Current.HasKeyboardFocus) { return Read-Chat $root $e $mode }
            if ($mode -ne 't3') { continue }
            if (!$e.Current.HasKeyboardFocus -or $e.Current.ClassName -notmatch '(^| )composer-tiptap( |$)' -or
                $e.Current.Name -notmatch '^(Message|Bericht)( |$)') { continue }
            $pattern = $e.GetCurrentPattern([Windows.Automation.TextPattern]::Pattern)
            foreach ($range in $pattern.GetSelection()) {
                if ($range.CompareEndpoints('Start',$range,'End') -ne 0) { return "-" }
            }
            # The first response can rename the thread during recording. T3 puts
            # that mutable title in the edit label. Bind to the actual route
            # instead, including the environment, and never read draft text.
            $node = $e
            $route = $null
            for ($i=0; $i -lt 50; $i++) {
                $node = [Windows.Automation.TreeWalker]::ControlViewWalker.GetParent($node)
                if (!$node) { break }
                if ($node.Current.ControlType -eq [Windows.Automation.ControlType]::Document) {
                    $url = $node.GetCurrentPropertyValue([Windows.Automation.ValuePattern]::ValueProperty)
                    if ($url -cmatch '^t3code://app/#/((?:linked/[^/?#]+/)?[^/?#]+/[^/?#]+)(?:\?.*)?$') {
                        $route = $Matches[1]
                    }
                    break
                }
            }
            if (!$route) { return '-' }
            $id = ($e.GetRuntimeId() -join '.') + '|' + $route
            # Attachment chips live inside the focused edit control. Never search
            # sidebar entries, other conversations or the user's draft text.
            $buttons = New-Object Windows.Automation.PropertyCondition([Windows.Automation.AutomationElement]::ControlTypeProperty,[Windows.Automation.ControlType]::Button)
            $chips = $e.FindAll([Windows.Automation.TreeScope]::Descendants, $buttons)
            if ($video) {
                # Reject a changed title or chip set even if Chromium has a stale route.
                $id += '|' + $e.Current.Name + '|' + $root.Current.Name
                foreach ($chip in $chips) { $id += '|' + $chip.Current.Name }
                $hash = [Security.Cryptography.SHA256]::Create()
                try { return [Convert]::ToBase64String($hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($id))) + '|' }
                finally { $hash.Dispose() }
            }
            $wavs = foreach ($button in $chips) {
                $label = $button.Current.Name
                if ($label -match '\.wav(,| |$)') {
                    if ($label -match '(?:^|, )([0-9a-f]{32}\.wav)(?:,|$)') { $Matches[1] }
                    else { '?' }
                }
            }
            return [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($id)) + '|' + ($wavs -join ',')
        }
        Start-Sleep -Milliseconds 60
    }
    return "-"
}
while ($null -ne ($line = [Console]::ReadLine())) {
    try {
        $handle, $mode = $line.Split(' ')
        $reply = if ($handle -eq '0') { 'ready' } else { Read-Editor ([long]$handle) $mode }
        [Console]::WriteLine([string]$reply)
    } catch { [Console]::WriteLine('-') }
}
"""


# Keep UI Automation warm. Only recording, delivery and its bounded check query a window.
# Closing the parent's pipe ends the helper. It never monitors the foreground.
_editor_lock = threading.Lock()
_worker = None


MAX_AUDIO_BYTES = 50 * 1024 * 1024
CHAT_APPS = {
    "signal.exe", "signal beta.exe", "messenger.exe",
    "telegram.exe", "discord.exe", "discordcanary.exe", "discordptb.exe", "slack.exe",
    "ms-teams.exe", "teams.exe", "element.exe", "signal-desktop.exe",
}
BROWSERS = {
    "chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "vivaldi.exe", "opera.exe",
    "msedge_proxy.exe", "chrome_proxy.exe", "msedgewebview2.exe",
}


def target_mode(app: str, chats: bool) -> str:
    app = app.casefold()
    if app in {"t3 code (beta).exe", "t3 code.exe"}:
        return "t3"
    if chats and app in {"whatsapp.exe", "whatsapp.root.exe"}:
        return "whatsapp"
    if chats and app in CHAT_APPS:
        return "chat"
    if chats and app in BROWSERS:
        return "web"
    return ""


@dataclass(frozen=True)
class Editor:
    identity: bytes
    wavs: tuple[str, ...] = ()
    whatsapp: bool = False
    messenger: bool = False


def parse_editor(reply: bytes) -> Editor | None:
    encoded, sep, files = reply.partition(b"|")
    if not sep or not encoded:
        return None
    try:
        identity = base64.b64decode(encoded, validate=True)
        if files == b"@whatsapp":
            return Editor(hashlib.sha256(identity).digest(), whatsapp=True)
        if files == b"@messenger":
            return Editor(hashlib.sha256(identity).digest(), messenger=True)
        names = tuple(files.decode("ascii").split(",")) if files else ()
    except ValueError:
        return None
    return Editor(hashlib.sha256(identity).digest(), names)


def fits_audio_budget(path: Path, editor: Editor | None) -> bool:
    total = path.stat().st_size
    for name in editor.wavs if editor else ():
        # Never turn arbitrary UI labels into file paths. Unfamiliar WAVs,
        # including ones from other devices, have no reliable local byte count.
        if not re.fullmatch(r"[a-f0-9]{32}\.wav", name):
            return False
        try:
            total += (path.parent / name).stat().st_size
        except OSError:
            return False
    return total <= MAX_AUDIO_BYTES


def encode_chat_mp3(path: Path) -> Path:
    """Encode the closed VoiceWriter WAV in bounded chunks, keeping the original."""
    import lameenc

    target = path.with_suffix(".mp3")
    temporary = path.with_name(uuid.uuid4().hex + ".mp3.tmp")
    try:
        with wave.open(str(path), "rb") as wav, temporary.open("xb") as output:
            if wav.getparams()[:3] != (1, 2, 16000) or not wav.getnframes():
                raise ValueError("Unexpected voice note format")
            encoder = lameenc.Encoder()
            encoder.set_channels(1)
            encoder.set_in_sample_rate(16000)
            # Keep even a full hour below 16 MB. Prefer 64 kbps for short notes.
            encoder.set_bit_rate(64 if wav.getnframes() <= 16000 * 1900 else 32)
            encoder.set_quality(2)
            while frames := wav.readframes(65536):
                output.write(encoder.encode(frames))
            if wav.tell() != wav.getnframes():
                raise ValueError("Incomplete recording")
            output.write(encoder.flush())
        os.replace(temporary, target)
        return target
    finally:
        temporary.unlink(missing_ok=True)


def reference(path: Path) -> str:
    return f"Spraakbericht [{os.environ.get('COMPUTERNAME', 'PC')}] {path} "


@dataclass(frozen=True)
class SavedVoice:
    path: Path
    modified_ns: int
    size: int
    inode: int

    @classmethod
    def read(cls, path: Path, *, mp3: bool = False) -> SavedVoice | None:
        if path.suffix != (".mp3" if mp3 else ".wav") or not re.fullmatch(r"[a-f0-9]{32}", path.stem):
            return None
        try:
            if path.is_symlink() or not path.is_file():
                return None
            info = path.stat()
            if info.st_size <= 44:
                return None
            return cls(path, info.st_mtime_ns, info.st_size, info.st_ino)
        except OSError:
            return None

    def label(self) -> str:
        stamp = time.strftime("%d %b %H:%M:%S", time.localtime(self.modified_ns / 1e9))
        # VoiceWriter always writes mono 16 kHz 16-bit PCM with a 44-byte header.
        seconds = max(1, round((self.size - 44) / 32000))
        return f"{stamp}  ·  {seconds // 60}:{seconds % 60:02d}"

    def copy(self, directory: Path, *, as_path: bool = False, mp3_sequence: int | None = None) -> None:
        if self.path.parent != directory or self.read(self.path) != self:
            raise FileNotFoundError("Saved recording changed")
        if as_path:
            pyperclip.copy(reference(self.path))
        elif mp3_sequence is not None:
            if not copy_file(encode_chat_mp3(self.path), expected=mp3_sequence):
                raise InterruptedError("Clipboard changed")
        else:
            copy_file(self.path)


def recent_voices(directory: Path) -> list[SavedVoice]:
    try:
        notes = [note for path in directory.glob("*.wav") if (note := SavedVoice.read(path))]
    except OSError:
        return []
    return sorted(notes, key=lambda note: note.modified_ns, reverse=True)[:12]


def editor_identity(hwnd: int, mode: str = "t3") -> Editor | None:
    global _worker
    with _editor_lock:
        try:
            if _worker is None or _worker.poll() is not None:
                powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
                _worker = subprocess.Popen(
                    [str(powershell), "-NoProfile", "-NonInteractive", "-Command", _EDITOR],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            worker = _worker
            timeout = threading.Timer(4, worker.kill)
            timeout.daemon = True
            timeout.start()
            try:
                worker.stdin.write(f"{int(hwnd)} {mode}\n".encode("ascii"))
                worker.stdin.flush()
                reply = worker.stdout.readline().strip()
                if hwnd and reply and reply != b"-":
                    return parse_editor(reply)
            finally:
                timeout.cancel()
        except OSError:
            if _worker is not None:
                _worker.kill()
                _worker = None
    return None


def warm_up_editor() -> None:
    if os.name == "nt":
        threading.Thread(target=editor_identity, args=(0,), name="voice-ready", daemon=True).start()


class VoiceWriter:
    """Drain the input queue off the audio callback thread, directly to disk."""

    def __init__(self, frames: queue.SimpleQueue, directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / (uuid.uuid4().hex + ".part")
        self.frames = frames
        self.error = None
        self.thread = threading.Thread(target=self._write, name="voice-wav", daemon=True)
        self.thread.start()

    def _write(self) -> None:
        try:
            with self.path.open("xb") as file, wave.open(file, "wb") as wav:
                wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                while (frame := self.frames.get()) is not None:
                    wav.writeframesraw(frame.tobytes())
                if not wav.getnframes():
                    raise ValueError("No audio recorded")
        except Exception as exc:
            self.error = exc

    def close(self, discard=False) -> Path | None:
        self.frames.put(None)
        self.thread.join()
        if discard or self.error:
            self.path.unlink(missing_ok=True)
            if not discard:
                raise self.error
            return None
        target = self.path.with_suffix(".wav")
        os.replace(self.path, target)
        return target


class VoiceNote:
    def __init__(self, *, chats: bool = False) -> None:
        self.started = time.monotonic()
        self.writer: VoiceWriter | None = None
        self.start_window = 0
        self.window = 0
        self.mode = ""
        self.editor: Editor | None = None
        self.as_file = False
        self.messenger_attachment: SavedVoice | None = None
        self.clipboard_replaced = False
        self.paste_sequence = 0
        self.unconfirmed = False
        self.cancelled = False
        self.interrupted = False
        if os.name == "nt":
            keyboard = WindowsKeyboard()
            hwnd = keyboard.user32.GetForegroundWindow()
            self.start_window = hwnd
            self.mode = target_mode(keyboard.foreground_app(), chats)
            if hwnd and self.mode:
                self.window = hwnd
                threading.Thread(target=self._identify, daemon=True).start()

    def _identify(self) -> None:
        self.editor = editor_identity(self.window, self.mode)

    @property
    def uses_mp3(self) -> bool:
        return self.mode == "whatsapp" or bool(
            self.mode == "web" and self.editor and (self.editor.whatsapp or self.editor.messenger)
        )

    def paste_transcript(self, text: str) -> bool:
        """Only the live dictation shortcut may paste, in the original window."""
        if not self.start_window or self.interrupted:
            return False
        keyboard = WindowsKeyboard()

        def guard() -> bool:
            if keyboard.user32.GetForegroundWindow() != self.start_window:
                return False
            if self.window and (not self.editor or editor_identity(self.window, self.mode) != self.editor):
                return False
            return pyperclip.paste() == text and keyboard.user32.GetForegroundWindow() == self.start_window

        return paste_clipboard(keyboard, guard=guard) is not None

    def deliver(self, path: Path) -> bool:
        editor = self.editor
        self.unconfirmed = False
        sequence = None
        chat = self.mode in {"chat", "web", "whatsapp"}
        before = 0
        if not self.interrupted and (chat or fits_audio_budget(path, editor)):
            try:
                if self.uses_mp3:
                    before = clipboard_sequence()
                    try:
                        attachment = encode_chat_mp3(path)
                    except Exception as exc:
                        logging.warning("Voice delivery: MP3 conversion failed (%s)", type(exc).__name__)
                        self.paste_sequence = before
                        return False
                    if editor and editor.messenger:
                        self.messenger_attachment = SavedVoice.read(attachment, mp3=True)
                    sequence = copy_file(attachment, expected=before)
                    if not sequence:
                        self.clipboard_replaced = True
                        return False
                else:
                    sequence = copy_file(path)
            except OSError:
                if self.uses_mp3:
                    self.paste_sequence = before
                    return False
                if chat:
                    self.clipboard_replaced = True
                    return False
                pass  # Try the regular text clipboard if file transfer is unavailable.
        if chat and sequence is None:
            self.clipboard_replaced = True
            return False
        self.as_file = sequence is not None
        text = reference(path)
        if not self.as_file:
            pyperclip.copy(text)
        # Save the token before Ctrl+V, never after switching to a worker.
        self.paste_sequence = sequence if self.as_file else (clipboard_sequence() if os.name == "nt" else 0)
        if not editor or self.interrupted:
            logging.info("Voice delivery: no original editor or interrupted, no paste")
            return False
        keyboard = WindowsKeyboard()

        def still_here() -> bool:
            return keyboard.user32.GetForegroundWindow() == self.window

        retryable = True

        def guard() -> bool:
            nonlocal retryable
            if not still_here():
                retryable = False
                return False
            current = editor_identity(self.window, self.mode)
            if current is None or current != editor or path.name in current.wavs:
                retryable = current is None
                return False
            matches = still_copied(sequence) if sequence is not None else pyperclip.paste() == text
            self.clipboard_replaced = not matches
            retryable = matches and still_here()
            return retryable

        if not still_here():
            logging.info("Voice delivery: window changed, no paste")
            return False
        try:
            sent = paste_clipboard(keyboard, guard=guard)
            # None means the keyboard helper issued no key events. A missing chip
            # after SendInput is ambiguous (upload, removal, send): never resend.
            if sent is None and self.mode == "t3" and retryable and still_here() and guard():
                logging.info("Voice delivery: retrying before first paste")
                sent = paste_clipboard(keyboard, guard=guard)
        except OSError:
            # Some of the key events may already have reached the application.
            self.unconfirmed = self.mode == "t3"
            logging.warning("Voice delivery: input error, no second paste")
            return False
        if sent is None:
            logging.info("Voice delivery: paste blocked, clipboard changed=%s", self.clipboard_replaced)
            return False
        if self.mode == "t3" and self.as_file:
            for delay in (.04, .14, .32):
                time.sleep(delay)
                if not still_here():
                    break
                current = editor_identity(self.window, self.mode)
                if not current or current.identity != editor.identity or not still_here():
                    break
                if path.name in current.wavs:
                    logging.info("Voice delivery: T3 attachment confirmed")
                    return True
            self.unconfirmed = True
            logging.info("Voice delivery: T3 attachment unconfirmed, no second paste")
            return False
        kind = "Messenger MP3" if self.messenger_attachment else ("file" if self.as_file else "path")
        logging.info("Voice delivery: %s paste issued", kind)
        return True
