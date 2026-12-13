import dataclasses
import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from config_store import APP_VERSION

if __name__ == "__main__" and "--version" in sys.argv:
    print(APP_VERSION)
    raise SystemExit(0)

import engine  # noqa: E402,F401 - enables the Windows certificate store before Groq loads
import pyperclip  # noqa: E402
import sounddevice as sd  # noqa: E402
from PySide6.QtCore import QMimeData, QObject, QRect, QRectF, QSize, Qt, QTimer, QUrl, Signal  # noqa: E402
from PySide6.QtGui import QColor, QCursor, QDesktopServices, QDrag, QFont, QFontMetrics, QGuiApplication, QPainter  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

import config_store  # noqa: E402
import updater  # noqa: E402
from audio_player import AudioPlayer, PlaybackStatus  # noqa: E402
from config_store import APP_NAME, Config, load_config, normalize_input_devices, save_config, setup_logging  # noqa: E402
from dictation_core import (  # noqa: E402
    DEFAULT_DEVICE_LABEL,
    clipboard_text,
    short_device_name,
    unavailable_microphones_text,
)
from engine import (  # noqa: E402
    WAVE_BAR_COUNT,
    WAVE_TICK_MS,
    DictationEngine,
    Groq,
    InputChoice,
    ensure_sounds,
    input_devices,
    resolve_input_device,
    smooth_audio_level,
    stable_input_selector,
)
from history import HistoryEntry, RecordingEntry, RecordingHistory, TranscriptionHistory  # noqa: E402
from hotkeys import HotkeyError, HotkeyListener  # noqa: E402
from microphone_test import MicrophoneTest, MicrophoneTestStatus  # noqa: E402
from voice_note import SavedVoice, recent_voices  # noqa: E402
from voice_clipboard import clipboard_sequence, copy_transcript  # noqa: E402
from settings_ui import MICROPHONE_TEST_KEY, SettingsWindow  # noqa: E402
from ui_theme import app_icon, apply_theme, current_theme, draw_glyph  # noqa: E402
from windows_services import (  # noqa: E402
    acquire_single_instance_lock,
    autostart_enabled,
    release_single_instance_lock,
    set_autostart,
)

BUBBLE_MARGIN = 12  # Room for the soft shadow around the pill.
BUBBLE_BOTTOM_OFFSET = 28  # Distance from the taskbar / bottom of the work area.
RECORD_RED = "#e5484d"
WAVE_FADED_BARS = 4  # The oldest bars fade into the pill background.
SPLASH_MIN_VISIBLE_MS = 900
SPLASH_READY_VISIBLE_MS = 350
SPLASH_TRAY_TIMEOUT_MS = 10_000
NOTICE_VISIBLE_MS = 3000
NO_MICROPHONE_VISIBLE_MS = 6000
# After switching to a lower-priority microphone a card above the recording
# pill says so for a few seconds; a small badge in the pill stays.
INPUT_NOTICE_MS = 3000
INPUT_NOTICE_GAP = 8
INPUT_NOTICE_MAX_WIDTH = 480
RECORDING_BADGE_WIDTH = 22


def bottom_centered_position(width: int, height: int, area: QRect, bottom_offset: int = BUBBLE_BOTTOM_OFFSET) -> tuple[int, int]:
    x = area.x() + max(0, (area.width() - width) // 2)
    y = area.y() + max(0, area.height() - height - bottom_offset)
    return x, y


def process_age_ms() -> float | None:
    """Milliseconds since this app was launched; includes a onefile bootloader."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        kernel32.GetProcessTimes.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.GetSystemTimeAsFileTime.argtypes = [ctypes.POINTER(wintypes.FILETIME)]

        def created(handle) -> int:
            times = [wintypes.FILETIME() for _ in range(4)]
            if not kernel32.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
                return 0
            return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime

        start = created(kernel32.GetCurrentProcess())
        if updater.install_layout() == "onefile":
            parent = kernel32.OpenProcess(0x1000, False, os.getppid())  # PROCESS_QUERY_LIMITED_INFORMATION
            if parent:
                try:
                    parent_start = created(parent)
                    if parent_start:
                        start = min(start, parent_start)
                finally:
                    kernel32.CloseHandle(parent)
        now = wintypes.FILETIME()
        kernel32.GetSystemTimeAsFileTime(ctypes.byref(now))
        current = (now.dwHighDateTime << 32) | now.dwLowDateTime
        return (current - start) / 10_000 if start else None
    except Exception:
        return None


class EngineBridge(QObject):
    """Moves engine callbacks from worker threads to the GUI thread."""

    status = Signal(str)
    state = Signal(str)
    input_selected = Signal(object)
    recordings_changed = Signal()
    invoke = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.invoke.connect(lambda function: function())

    def run_on_main(self, function) -> None:
        self.invoke.emit(function)


def make_non_activating(widget: QWidget) -> None:
    """Never take keyboard focus away from the window you are dictating into."""
    if os.name != "nt":
        return
    import ctypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    get_style = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
    set_style = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
    get_style.restype = ctypes.c_ssize_t
    get_style.argtypes = [ctypes.c_void_p, ctypes.c_int]
    set_style.restype = ctypes.c_ssize_t
    set_style.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
    hwnd = ctypes.c_void_p(int(widget.winId()))
    GWL_EXSTYLE = -20
    WS_EX_TOPMOST, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x8, 0x80, 0x08000000
    style = get_style(hwnd, GWL_EXSTYLE)
    set_style(hwnd, GWL_EXSTYLE, style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST)


def is_mouse_activate(message) -> bool:
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes

    msg = ctypes.cast(int(message), ctypes.POINTER(wintypes.MSG)).contents
    return msg.message == 0x0021  # WM_MOUSEACTIVATE


class VoiceActionButton(QPushButton):
    """Offer one local file for a user-initiated drag without touching the clipboard."""

    attachment: SavedVoice | None = None
    _origin = None

    def checked_file(self) -> Path | None:
        item = self.attachment
        if (item and item.path.parent == config_store.APP_DIR / "voice-notes"
                and SavedVoice.read(item.path, mp3=item.path.suffix == ".mp3") == item):
            return item.path
        return None

    def reset_drag(self) -> None:
        self._origin = None
        self.setDown(False)

    def arm_drag(self, event) -> None:
        if self.attachment and event.button() == Qt.MouseButton.LeftButton:
            # The button and the notice body share one gesture in screen coordinates.
            self._origin = event.globalPosition().toPoint()

    def drag_if_moved(self, event) -> bool:
        if (self._origin is None or not event.buttons() & Qt.MouseButton.LeftButton
                or (event.globalPosition().toPoint() - self._origin).manhattanLength() < QApplication.startDragDistance()):
            return False
        self.reset_drag()
        path = self.checked_file()
        if path:
            data = QMimeData()
            data.setUrls([QUrl.fromLocalFile(str(path))])
            drag = QDrag(self)
            drag.setMimeData(data)
            drag.exec(Qt.DropAction.CopyAction)
        return True

    def mousePressEvent(self, event) -> None:
        self.arm_drag(event)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if not self.drag_if_moved(event):
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._origin = None
        super().mouseReleaseEvent(event)


class StatusBubble(QWidget):
    """Translucent status pill at the bottom of the screen.

    It is a tool window that never accepts focus (Qt.WindowDoesNotAcceptFocus,
    WS_EX_NOACTIVATE and MA_NOACTIVATE), so showing or clicking it keeps the
    target window active and Ctrl+V lands where you were typing.
    """

    SIZES = {"processing": (176, 48)}
    TIMER_STOP_GAP = 10
    VOICE_BARS = 5
    QUIET_SECONDS = 5
    QUIET_LABEL = "Check mic"

    def __init__(self, on_click) -> None:
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus
                         | Qt.WindowType.NoDropShadowWindowHint)
        self.on_click = on_click
        self.on_cancel = None
        self.transcribe_button = VoiceActionButton("Transcribe", self)
        self.copy_text_available = False
        self.transcribe_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.mp3_source: SavedVoice | None = None
        self.transcribe_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.transcribe_button.hide()
        self.voice = False
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.state = "idle"
        self.message = ""
        self.notice_detail = ""
        self.notice_glyph = "warning"
        self.input_choice: InputChoice | None = None
        self.input_notice_visible = False
        self.wave_levels = [0.0] * WAVE_BAR_COUNT
        self.wave_envelope = 0.0
        self.audio_level_provider = lambda: 0.0
        self.recording_started_at = 0.0
        self.last_signal_at = 0.0
        self.quiet_width = 0
        self.spinner_started_at = 0.0
        self.pill_size = QSize(44, 44)
        self.wave_timer = QTimer(self)
        self.wave_timer.setInterval(WAVE_TICK_MS)
        self.wave_timer.timeout.connect(self.wave_tick)
        self.spinner_timer = QTimer(self)
        self.spinner_timer.setInterval(16)
        self.spinner_timer.timeout.connect(self.update)
        self.hide_timer = QTimer(self)
        self.hide_timer.setSingleShot(True)
        self.hide_timer.timeout.connect(self.hide)
        self.input_notice_timer = QTimer(self)
        self.input_notice_timer.setSingleShot(True)
        self.input_notice_timer.setInterval(INPUT_NOTICE_MS)
        self.input_notice_timer.timeout.connect(self.hide_input_notice)
        self.setWindowTitle(f"{APP_NAME} - Ready")
        self.winId()  # Create the native window now so its styles are in place before the first show.
        make_non_activating(self)

    # -- window --------------------------------------------------------------

    def nativeEvent(self, event_type, message):
        if is_mouse_activate(message):
            return True, 3  # MA_NOACTIVATE
        return super().nativeEvent(event_type, message)

    def resize_pill(self, width: int, height: int) -> None:
        self.pill_size = QSize(width, height)
        self.fit_window()

    def offer_transcription(self, enabled: bool, *, mp3_source: SavedVoice | None = None,
                            copy_text: bool = False, attachment: SavedVoice | None = None) -> None:
        button = self.transcribe_button
        self.mp3_source = mp3_source
        self.copy_text_available = copy_text
        button.reset_drag()
        button.attachment = attachment
        button.setCursor(Qt.CursorShape.OpenHandCursor if attachment else Qt.CursorShape.PointingHandCursor)
        enabled = enabled or mp3_source is not None or copy_text or attachment is not None
        if enabled:
            button.setText("Copy MP3" if mp3_source else "Transcribe")
            button.setAccessibleName("Copy saved voice note" if mp3_source else "Transcribe voice note with Groq")
            button.setToolTip("Copy the recording for manual paste" if mp3_source else
                              "Send this voice note to Groq and copy the text")
            if copy_text:
                button.setText("Copy text")
                button.setAccessibleName("Copy voice transcript")
                button.setToolTip("Replace the clipboard with this transcript")
            if attachment:
                kind = attachment.path.suffix[1:].upper()
                button.setText(f"Drag {kind}")
                button.setAccessibleName(f"Drag {kind} or click to show it in Explorer")
                button.setToolTip("Drag to the chat or click to show the file in Explorer")
            theme = current_theme()
            button.setStyleSheet(
                f"QPushButton {{background: {theme.accent_soft}; color: {theme.accent_text}; "
                "font: 600 10pt 'Segoe UI'; border: none; border-radius: 15px; padding: 0; min-height: 0;}"
                f"QPushButton:hover {{background: {theme.accent}; color: {theme.on_accent};}}"
                f"QPushButton:pressed {{background: {theme.accent_pressed}; color: {theme.on_accent};}}"
            )
            button.ensurePolished()
            button.setFixedSize(button.fontMetrics().horizontalAdvance(button.text()) + 26, 30)
        button.setVisible(enabled)

    def transcription_width(self) -> int:
        return 0 if self.transcribe_button.isHidden() else self.transcribe_button.width() + 8

    def voice_extension(self) -> int:
        if self.state == "recording" and self.voice:
            return self.transcription_width() + self.quiet_width
        return 0

    def set_voice_hover(self, hovered: bool) -> None:
        if self.state != "recording" or not self.voice or hovered == bool(self.transcription_width()):
            return
        self.offer_transcription(hovered)
        self.fit_window()
        self.position()
        self.update()

    def enterEvent(self, event) -> None:
        self.set_voice_hover(True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self.set_voice_hover(False)
        super().leaveEvent(event)

    def fit_window(self) -> None:
        width, height = self.pill_size.width(), self.pill_size.height()
        if self.input_notice_visible:
            card = self.input_notice_size()
            width = max(width, card.width())
            height += card.height() + INPUT_NOTICE_GAP
        self.setFixedSize(width + self.voice_extension() + 2 * BUBBLE_MARGIN, height + 2 * BUBBLE_MARGIN)
        if self.transcription_width():
            pill = self._pill_rect()
            left = pill.left() + 5 if self.voice_extension() else pill.right() - 10 - self.transcribe_button.width()
            self.transcribe_button.move(round(left), round(pill.center().y() - 15))

    def position(self) -> None:
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        if screen is None:
            return
        # Reveal Transcribe and mic warnings to the left of the fixed stop target.
        extra = self.voice_extension()
        x, y = bottom_centered_position(self.width() - extra, self.height(), screen.availableGeometry())
        self.move(x - extra, y)

    def show_bubble(self) -> None:
        self.hide_timer.stop()
        self.position()
        if not self.isVisible():
            self.show()
        self.raise_()

    def schedule_hide(self, delay_ms: int = NOTICE_VISIBLE_MS) -> None:
        self.hide_timer.start(delay_ms)

    def stop_animations(self) -> None:
        self.wave_timer.stop()
        self.spinner_timer.stop()

    # -- states --------------------------------------------------------------

    def set_input(self, choice: InputChoice | None) -> None:
        """Microphone of the next recording, or a switch during this one.

        A fallback gets the card and the badge; switching back to a higher
        priority during the recording gets a card too.
        """
        self.input_choice = choice
        if self.state == "recording":
            self.input_notice_visible = choice is not None and (choice.fallback or choice.returned)
            if self.input_notice_visible:
                self.input_notice_timer.start()
            self.fit_window()
            if self.isVisible():
                self.position()
            self.update()

    def hide_input_notice(self) -> None:
        self.input_notice_timer.stop()
        if not self.input_notice_visible:
            return
        self.input_notice_visible = False
        self.fit_window()
        if self.isVisible():
            self.position()
        self.update()

    def set_state(self, state: str, schedule_hide: bool = True) -> None:
        self.offer_transcription(False)
        self.voice = state in {"voice_recording", "voice_saving"}
        state = {"voice_recording": "recording", "voice_saving": "processing"}.get(state, state)
        self.state = state
        self.setCursor(Qt.CursorShape.PointingHandCursor if state == "recording" else Qt.CursorShape.ArrowCursor)
        self.stop_animations()
        if state != "recording":
            self.input_choice = None
        self.input_notice_visible = state == "recording" and self.shows_badge()
        if self.input_notice_visible:
            self.input_notice_timer.start()
        else:
            self.input_notice_timer.stop()
        titles = {"idle": "Ready", "recording": "Recording", "processing": "Transcribing"}
        if self.voice:
            titles.update(recording="Voice note", processing="Saving WAV")
        self.setWindowTitle(f"{APP_NAME} - {titles.get(state, titles['idle'])}")
        if state == "idle":
            if schedule_hide:
                self.hide()
            return
        self.resize_pill(*self.SIZES.get(state, (44, 44)))
        if state == "recording":
            self.start_wave()
        elif state == "processing":
            self.spinner_started_at = time.perf_counter()
            self.spinner_timer.start()
        self.show_bubble()
        self.set_voice_hover(self.underMouse())
        self.update()

    def show_notice(
        self, message: str, detail: str = "", *, glyph: str = "warning",
        visible_ms: int = NOTICE_VISIBLE_MS,
        transcribe: bool = False, mp3_source: SavedVoice | None = None,
        copy_text: bool = False, attachment: SavedVoice | None = None,
    ) -> None:
        self.stop_animations()
        self.state = "notice"
        self.offer_transcription(transcribe, mp3_source=mp3_source, copy_text=copy_text, attachment=attachment)
        self.message = message
        self.notice_detail = detail
        self.notice_glyph = glyph
        self.setCursor(Qt.CursorShape.OpenHandCursor if attachment else Qt.CursorShape.ArrowCursor)
        self.input_choice = None
        self.input_notice_visible = False
        self.input_notice_timer.stop()
        title_metrics = QFontMetrics(self._font(10, QFont.Weight.DemiBold))
        width = 58 + title_metrics.horizontalAdvance(message) + 20
        height = 48
        if detail:
            detail_metrics = QFontMetrics(self._font(9))
            width = max(width, 58 + detail_metrics.horizontalAdvance(detail) + 22)
            height = max(height, 24 + title_metrics.height() + 2 + detail_metrics.height())
        self.resize_pill(max(200, width) + self.transcription_width(), height)
        self.setWindowTitle(f"{APP_NAME} - {message}")
        self.show_bubble()
        self.update()
        self.schedule_hide(visible_ms)

    def start_wave(self) -> None:
        self.recording_started_at = time.perf_counter()
        self.last_signal_at = self.recording_started_at
        self.quiet_width = 0
        self.wave_levels = [0.0] * WAVE_BAR_COUNT
        self.wave_envelope = 0.0
        self.wave_tick()
        self.wave_timer.start(WAVE_TICK_MS)

    def wave_tick(self) -> None:
        if self.state != "recording":
            self.wave_timer.stop()
            return
        level = self.audio_level_provider()
        self.wave_envelope = smooth_audio_level(self.wave_envelope, level)
        self.wave_levels = self.wave_levels[1:] + [self.wave_envelope]
        font = self._font(10.5, QFont.Weight.DemiBold)
        metrics = QFontMetrics(font)
        was_quiet = bool(self.quiet_width)
        if self.voice:
            now = time.perf_counter()
            if level > 0:
                self.last_signal_at = now
            quiet = now - self.last_signal_at >= self.QUIET_SECONDS
            if quiet != was_quiet:
                self.quiet_width = metrics.horizontalAdvance(self.QUIET_LABEL) + 10 if quiet else 0
                self.setWindowTitle(f"{APP_NAME} - Voice note" + (" - Check mic" if quiet else ""))
        minute_digits = len(self.elapsed_label().split(":")[0])
        timer_width = max(metrics.horizontalAdvance(f"{digit * minute_digits}:{digit * 2}")
                          for digit in "0123456789")
        width = self.timer_offset() + timer_width + self.TIMER_STOP_GAP + 30 + self.stop_margin()
        if self.pill_size.width() != width or was_quiet != bool(self.quiet_width):
            self.resize_pill(width, 40 if self.voice else 48)
            if self.isVisible():
                self.position()
        self.update()

    def elapsed_label(self) -> str:
        elapsed = max(0, int(time.perf_counter() - self.recording_started_at))
        return f"{elapsed // 60:02d}:{elapsed % 60:02d}"

    def timer_offset(self) -> int:
        return self.badge_width() + (12 + self.VOICE_BARS * 5 + 8 if self.voice else 20 + WAVE_BAR_COUNT * 5 + 8)

    def stop_margin(self) -> int:
        return 5 if self.voice else 10

    def bar_heights(self) -> list[float]:
        return [3 + level * 18 for level in self.wave_levels]

    @staticmethod
    def bar_alpha(index: int) -> float:
        return min(1.0, 0.3 + 0.7 * index / WAVE_FADED_BARS)

    # -- input ---------------------------------------------------------------

    def mousePressEvent(self, event) -> None:
        if (event.button() == Qt.MouseButton.RightButton and self.state == "recording"
                and self.voice and self.on_cancel):
            self.on_cancel()
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self.state != "recording":
            self.transcribe_button.arm_drag(event)
            return
        if self.input_notice_visible and not self._pill_rect().contains(event.position()):
            return  # The card above only informs; the pill below stops the recording.
        self.on_click()

    def mouseMoveEvent(self, event) -> None:
        if not self.transcribe_button.drag_if_moved(event):
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self.transcribe_button.reset_drag()
        super().mouseReleaseEvent(event)

    # -- painting ------------------------------------------------------------

    @staticmethod
    def _font(points: float, weight=QFont.Weight.Normal) -> QFont:
        font = QFont("Segoe UI")
        font.setPointSizeF(points)
        font.setWeight(weight)
        return font

    def _pill_rect(self) -> QRectF:
        # The pill sits at the bottom, centred; a notice card may sit above it.
        width, height = self.pill_size.width(), self.pill_size.height()
        width += self.voice_extension()
        return QRectF((self.width() - width) / 2, self.height() - BUBBLE_MARGIN - height, width, height)

    def shows_badge(self) -> bool:
        return self.input_choice is not None and self.input_choice.fallback

    def badge_width(self) -> int:
        return RECORDING_BADGE_WIDTH if self.shows_badge() else 0

    def input_notice_texts(self) -> tuple[str, str]:
        choice = self.input_choice
        if choice is None:
            return "", ""
        name = short_device_name(choice.name) or DEFAULT_DEVICE_LABEL
        title = f"Switched to {name}"
        if choice.returned:
            title, detail = f"Back to {name}", "Reconnected"
        elif choice.lost:
            detail = f"Lost connection to {short_device_name(choice.lost)}"
        else:
            detail = unavailable_microphones_text(
                [short_device_name(skipped) for skipped in choice.skipped], connected=choice.skipped_missing,
            )
        if choice.windows_default and name != DEFAULT_DEVICE_LABEL:
            detail += f" · {DEFAULT_DEVICE_LABEL}"
        return title, detail

    def input_notice_size(self) -> QSize:
        title, detail = self.input_notice_texts()
        title_metrics = QFontMetrics(self._font(10, QFont.Weight.DemiBold))
        detail_metrics = QFontMetrics(self._font(9))
        text_width = max(title_metrics.horizontalAdvance(title), detail_metrics.horizontalAdvance(detail))
        width = min(INPUT_NOTICE_MAX_WIDTH, 12 + 26 + 10 + text_width + 18)
        return QSize(width, 20 + title_metrics.height() + 2 + detail_metrics.height())

    def _input_notice_rect(self) -> QRectF:
        size = self.input_notice_size()
        left = (self.width() + self.voice_extension() - size.width()) / 2
        return QRectF(left, BUBBLE_MARGIN, size.width(), size.height())

    def _paint_surface(self, painter: QPainter, rect: QRectF, radius: float, theme, border: QColor | None = None) -> None:
        # Soft shadow: stacked translucent outlines, cheaper than a blur effect.
        for step in range(BUBBLE_MARGIN, 0, -2):
            shadow = QColor(0, 0, 0, round(30 * (1 - step / BUBBLE_MARGIN) ** 2) + 2)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(shadow)
            grown = rect.adjusted(-step * 0.6, -step * 0.35, step * 0.6, step * 0.75)
            painter.drawRoundedRect(grown, radius + step * 0.5, radius + step * 0.5)
        fill = QColor("#202624") if theme.dark else QColor("#ffffff")
        fill.setAlpha(246)
        if border is None:
            border = QColor(255, 255, 255, 28) if theme.dark else QColor(0, 0, 0, 22)
        painter.setPen(border)
        painter.setBrush(fill)
        painter.drawRoundedRect(rect, radius, radius)

    def notice_tone(self, theme, *, card: bool) -> QColor:
        # Amber for a fallback; the card turns green when a higher priority is
        # back. The badge in the pill stays amber while it is still a fallback.
        returned = card and self.input_choice is not None and self.input_choice.returned
        return QColor(theme.success if returned else theme.warning_text)

    def _paint_priority_badge(self, painter: QPainter, rect: QRectF, tone: QColor, points: float) -> None:
        soft = QColor(tone)
        soft.setAlpha(40)
        ring = QColor(tone)
        ring.setAlpha(110)
        painter.setPen(ring)
        painter.setBrush(soft)
        painter.drawEllipse(rect.adjusted(0.5, 0.5, -0.5, -0.5))
        if self.input_choice is not None:
            painter.setPen(tone)
            painter.setFont(self._font(points, QFont.Weight.Bold))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, str(self.input_choice.priority))

    def _paint_input_notice(self, painter: QPainter, theme) -> None:
        card = self._input_notice_rect()
        border = self.notice_tone(theme, card=True)
        border.setAlpha(90)
        self._paint_surface(painter, card, 16, theme, border)
        badge = QRectF(card.left() + 12, card.center().y() - 13, 26, 26)
        self._paint_priority_badge(painter, badge, self.notice_tone(theme, card=True), 9.5)
        title, detail = self.input_notice_texts()
        text_left = badge.right() + 10
        text_width = card.right() - 16 - text_left
        title_font = self._font(10, QFont.Weight.DemiBold)
        detail_font = self._font(9)
        title_height = QFontMetrics(title_font).height()
        top = card.top() + 10
        painter.setPen(QColor(theme.text))
        painter.setFont(title_font)
        painter.drawText(QRectF(text_left, top, text_width, title_height), Qt.AlignmentFlag.AlignVCenter,
                         QFontMetrics(title_font).elidedText(title, Qt.TextElideMode.ElideRight, int(text_width)))
        painter.setPen(QColor(theme.muted))
        painter.setFont(detail_font)
        painter.drawText(QRectF(text_left, top + title_height + 2, text_width, QFontMetrics(detail_font).height()),
                         Qt.AlignmentFlag.AlignVCenter,
                         QFontMetrics(detail_font).elidedText(detail, Qt.TextElideMode.ElideRight, int(text_width)))

    def paintEvent(self, _event) -> None:
        if self.state == "idle":
            return
        theme = current_theme()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.input_notice_visible and self.state == "recording":
            self._paint_input_notice(painter, theme)
        pill = self._pill_rect()
        self._paint_surface(painter, pill, min(24.0, pill.height() / 2), theme)
        text_color = QColor(theme.text)
        if self.state == "recording":
            self._paint_recording(painter, pill, theme, text_color)
        elif self.state == "processing":
            self._paint_processing(painter, pill, theme, text_color)
        elif self.state == "notice":
            self._paint_notice(painter, pill, theme)

    def _paint_recording(self, painter: QPainter, pill: QRectF, theme, text_color: QColor) -> None:
        middle = pill.center().y()
        left = pill.left() + self.voice_extension()
        if self.shows_badge():
            self._paint_priority_badge(
                painter, QRectF(left - self.quiet_width + 14, middle - 10, 20, 20),
                self.notice_tone(theme, card=False), 8.5,
            )
        red = QColor(RECORD_RED)
        painter.setPen(Qt.PenStyle.NoPen)
        if self.quiet_width:
            tone = QColor(theme.warning_text)
            warning_left = left - self.quiet_width + self.badge_width() + 12
            draw_glyph(painter, "warning", QRectF(warning_left, middle - 10, 20, 20), tone)
            painter.setFont(self._font(10.5, QFont.Weight.DemiBold))
            painter.setPen(tone)
            painter.drawText(QRectF(warning_left + 25, pill.top(), self.quiet_width, pill.height()),
                             Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.QUIET_LABEL)
        else:
            heights = self.bar_heights()
            if self.voice:
                heights = heights[-self.VOICE_BARS:]
            for index, height in enumerate(heights):
                color = QColor(red)
                color.setAlphaF(self.bar_alpha(index))
                painter.setBrush(color)
                x = left + self.badge_width() + (12 if self.voice else 20) + index * 5
                painter.drawRoundedRect(QRectF(x, middle - height / 2, 2.6, height), 1.3, 1.3)
        painter.setPen(text_color)
        painter.setFont(self._font(10.5, QFont.Weight.DemiBold))
        timer_left = left + self.timer_offset()
        stop = QRectF(pill.right() - self.stop_margin() - 30, middle - 15, 30, 30)
        timer_width = stop.left() - self.TIMER_STOP_GAP - timer_left
        painter.drawText(QRectF(timer_left, pill.top(), timer_width, pill.height()),
                         Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.elapsed_label())
        soft = QColor(red)
        soft.setAlpha(38)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(soft)
        painter.drawEllipse(stop)
        draw_glyph(painter, "stop", stop.adjusted(7, 7, -7, -7), red)

    def _paint_processing(self, painter: QPainter, pill: QRectF, theme, text_color: QColor) -> None:
        middle = pill.center().y()
        ring = QRectF(pill.left() + 18, middle - 9, 18, 18)
        track = QColor(theme.accent)
        track.setAlpha(50)
        pen = painter.pen()
        pen.setWidthF(2.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setColor(track)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(ring)
        pen.setColor(QColor(theme.accent_text if theme.dark else theme.accent))
        painter.setPen(pen)
        angle = ((time.perf_counter() - self.spinner_started_at) * 400) % 360
        painter.drawArc(ring, int(-angle * 16), 110 * 16)
        painter.setPen(text_color)
        painter.setFont(self._font(10, QFont.Weight.DemiBold))
        painter.drawText(QRectF(ring.right() + 12, pill.top(), pill.width(), pill.height()),
                         Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "Saving WAV" if self.voice else "Transcribing")

    def _paint_notice(self, painter: QPainter, pill: QRectF, theme) -> None:
        middle = pill.center().y()
        badge = QRectF(pill.left() + 14, middle - 13, 26, 26)
        tone = QColor(theme.accent_text if self.notice_glyph == "copy" else theme.danger)
        soft = QColor(tone)
        soft.setAlpha(36)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(soft)
        painter.drawEllipse(badge)
        draw_glyph(painter, self.notice_glyph, badge.adjusted(5, 5, -5, -5), tone)
        title_font = self._font(10, QFont.Weight.DemiBold)
        painter.setPen(QColor(theme.text))
        painter.setFont(title_font)
        text_left = badge.right() + 10
        if not self.notice_detail:
            painter.drawText(QRectF(text_left, pill.top(), pill.width() - 60, pill.height()),
                             Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.message)
            return
        detail_font = self._font(9)
        title_height = QFontMetrics(title_font).height()
        detail_height = QFontMetrics(detail_font).height()
        top = middle - (title_height + 2 + detail_height) / 2
        painter.drawText(QRectF(text_left, top, pill.width() - 60, title_height),
                         Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.message)
        painter.setPen(QColor(theme.muted))
        painter.setFont(detail_font)
        painter.drawText(QRectF(text_left, top + title_height + 2, pill.width() - 60, detail_height),
                         Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.notice_detail)

    def destroy_bubble(self) -> None:
        self.stop_animations()
        self.hide_timer.stop()
        self.hide()
        self.deleteLater()


class StartupSplash(QWidget):
    width_px = 440
    height_px = 196

    def __init__(self) -> None:
        super().__init__(None, Qt.WindowType.SplashScreen | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowTitle(APP_NAME)
        self.destroyed_flag = False
        self.started_at = time.monotonic()
        self.setFixedSize(self.width_px, self.height_px)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 10, 10, 10)
        card = QFrame()
        card.setObjectName("card")
        outer.addWidget(card)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(8)
        brand = QHBoxLayout()
        brand.setSpacing(12)
        logo = QLabel()
        logo.setPixmap(app_icon().pixmap(QSize(40, 40)))
        brand.addWidget(logo)
        title = QLabel("Groq Windows Dictation")
        title.setObjectName("cardTitle")
        title.setStyleSheet("font-size: 14pt;")
        brand.addWidget(title, 1)
        layout.addLayout(brand)
        self.status = QLabel("Loading in the system tray...")
        layout.addWidget(self.status)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        layout.addWidget(self.progress)
        hint = QLabel("After that, the app stays available from the icon in the bottom-right corner.")
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            self.move(area.x() + (area.width() - self.width()) // 2, area.y() + (area.height() - self.height()) // 2)
        self.winId()
        make_non_activating(self)
        self.show()
        QApplication.processEvents()

    def minimum_time_has_elapsed(self) -> bool:
        return (time.monotonic() - self.started_at) * 1000 >= SPLASH_MIN_VISIBLE_MS

    def show_ready(self) -> None:
        if self.destroyed_flag:
            return
        self.progress.setRange(0, 1)
        self.progress.setValue(1)
        self.status.setText("Ready — running in the system tray")

    def destroy_splash(self) -> None:
        if self.destroyed_flag:
            return
        self.destroyed_flag = True
        self.hide()
        self.deleteLater()


def message(kind: str, text: str, parent=None) -> None:
    icon = {"info": QMessageBox.Icon.Information, "error": QMessageBox.Icon.Warning}[kind]
    box = QMessageBox(icon, APP_NAME, text, parent=parent)
    box.addButton("OK", QMessageBox.ButtonRole.AcceptRole)
    box.setWindowIcon(app_icon())
    box.exec()


class UpdateDialog(QDialog):
    def __init__(self, app: "TrayApp", update: updater.UpdateInfo) -> None:
        super().__init__(None)
        self.app = app
        self.update_info = update
        self.setWindowTitle("New version available")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setMinimumWidth(500)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(10)
        title = QLabel(f"A new version is available: {update.tag}")
        title.setObjectName("cardTitle")
        title.setStyleSheet("font-size: 13pt;")
        layout.addWidget(title)
        body = QLabel(
            f"You are using v{APP_VERSION}. Click Update to download the new version, "
            "replace the app and restart it. Your Groq API key, settings and history are kept."
        )
        body.setWordWrap(True)
        layout.addWidget(body)
        self.status = QLabel("")
        self.status.setObjectName("muted")
        layout.addWidget(self.status)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        later = QPushButton("Later")
        later.clicked.connect(self.close)
        self.update_button = QPushButton(f"Update to {update.tag}")
        self.update_button.setProperty("variant", "primary")
        self.update_button.setDefault(True)
        self.update_button.clicked.connect(self.start_update)
        buttons.addWidget(later)
        buttons.addWidget(self.update_button)
        layout.addLayout(buttons)

    def start_update(self) -> None:
        if self.app.recording_busy():
            self.status.setText("Finish the recording first.")
            return
        self.update_button.setEnabled(False)
        self.status.setText("Downloading and verifying...")
        update = self.update_info

        def run() -> None:
            try:
                staged = updater.download_update(update)
                updater.launch_update_script(staged, update.kind)
            except Exception as exc:
                logging.exception("Update failed")
                text = f"Update failed:\n{exc}"

                def failed() -> None:
                    try:
                        self.update_button.setEnabled(True)
                        self.status.setText("Update failed.")
                    except RuntimeError:
                        pass
                    message("error", text)

                self.app.bridge.run_on_main(failed)
                return
            self.app.bridge.run_on_main(self.app.quit)

        threading.Thread(target=run, name="update-download", daemon=True).start()


class TrayApp:
    app_name = APP_NAME
    app_version = APP_VERSION

    def __init__(self) -> None:
        setup_logging()
        self.qt = QApplication.instance() or QApplication(sys.argv)
        self.qt.setQuitOnLastWindowClosed(False)
        self.qt.setApplicationName(APP_NAME)
        self.qt.setApplicationVersion(APP_VERSION)
        self.qt.setWindowIcon(app_icon())
        apply_theme(self.qt)
        QGuiApplication.styleHints().colorSchemeChanged.connect(self.on_color_scheme_changed)
        self.bridge = EngineBridge()
        self.splash = StartupSplash()
        self.fatal_startup_error: Exception | None = None
        self.startup_finished = False
        self.startup_timer = QTimer()
        self.startup_timer.setInterval(25)
        self.startup_timer.timeout.connect(self._poll_startup_ready)

        try:
            ensure_sounds()
            self.config = load_config()
            self.config = dataclasses.replace(self.config, input_devices=normalize_input_devices(
                stable_input_selector(selector) for selector in self.config.input_devices
            ))
            self.bubble = StatusBubble(self.on_bubble_click)
            self.history = TranscriptionHistory(config_store.HISTORY_PATH)
            self.recordings = RecordingHistory(config_store.RECORDINGS_DIR)
            self.player = AudioPlayer(sd)
            self.bridge.status.connect(self.set_status)
            self.bridge.state.connect(self.set_engine_state)
            self.bridge.input_selected.connect(self.bubble.set_input)
            self.bridge.recordings_changed.connect(self._refresh_history_view)
            self.engine = DictationEngine(
                self.config, self.bridge.status.emit, self.bridge.state.emit, self.on_transcript,
                self.recordings, self.bridge.recordings_changed.emit,
                input_callback=self.bridge.input_selected.emit, refresh_inputs=self._reinitialize_portaudio,
            )
            self.bubble.audio_level_provider = self.engine.get_audio_level
            self.microphone_test: MicrophoneTest | None = None
            self.hotkeys = HotkeyListener(self.on_primary_shortcut)
            self.voice_hotkeys = HotkeyListener(self.engine.on_voice_shortcut)
            self.voice_text_hotkeys = HotkeyListener(self.engine.on_voice_text)
            self.bubble.transcribe_button.clicked.connect(self.on_voice_action)
            self.bubble.on_cancel = lambda: threading.Thread(target=self.engine.cancel_voice, daemon=True).start()
            self.hotkey_error: str | None = None
            self.settings_window: SettingsWindow | None = None
            self.update_window: UpdateDialog | None = None
            self.tray = QSystemTrayIcon(app_icon())
            self.tray.setToolTip(f"{APP_NAME} v{APP_VERSION}")
            self.menu = QMenu()
            self.menu.addAction("Voice note · Start / stop", self.engine.on_voice_shortcut)
            self.guide = None
            self.video = None
            try:
                from video_app import Controller
                self.video = Controller(self)
            except (ImportError, OSError, RuntimeError):
                logging.exception("Windows video support unavailable")
                self.menu.addAction("Screen video unavailable").setEnabled(False)
            self.video_hotkeys = HotkeyListener(self.video.toggle.emit) if self.video else None
            self.menu.addAction("Quick guide", self.show_guide)
            self.menu.addSeparator()
            self.copy_voice_text_action = self.menu.addAction("Copy voice transcript", self.copy_voice_text)
            self.restore_menu = self.menu.addMenu("Restore voice note")
            self.restore_menu.aboutToShow.connect(self.populate_restore_menu)
            self.transcribe_action = self.menu.addAction(
                "Transcribe last voice note with Groq", lambda: self.engine.on_voice_text(recent_only=False),
            )
            self.menu.aboutToShow.connect(self.update_voice_action)
            for text, action in (
                ("Copy last voice note as path", self.copy_last_voice_path),
                ("Open voice notes", self.open_voice_notes),
                ("Settings", self.open_settings),
                ("History", lambda: self.open_settings("history")),
                (None, None),
                ("Check for updates", self.check_for_updates_manual),
                ("Open log file", self.open_log),
                ("Restart app", self.restart),
                (None, None),
                ("Quit", self.quit),
            ):
                if text is None:
                    self.menu.addSeparator()
                else:
                    self.menu.addAction(text, action)
            self.tray.setContextMenu(self.menu)
        except Exception:
            self.splash.destroy_splash()
            raise

    # -- engine adapter (GUI thread) -----------------------------------------

    def set_status(self, text: str) -> None:
        self.tray.setToolTip(f"{APP_NAME} - {text[:80]}")

    def update_voice_action(self) -> None:
        path = self.engine.last_voice_path
        stamp = ""
        if path:
            try:
                stamp = time.strftime(" · %H:%M", time.localtime(path.stat().st_mtime))
            except OSError:
                pass
        self.transcribe_action.setText("Transcribe last voice note with Groq" + stamp)
        self.copy_voice_text_action.setText("Copy voice transcript" + stamp)
        self.copy_voice_text_action.setVisible(bool(self.engine.last_voice_transcript))
        self.transcribe_action.setEnabled(self.engine.state == "idle" and bool(stamp))
        self.restore_menu.setEnabled(self.engine.state == "idle")

    def populate_restore_menu(self) -> None:
        for action in self.restore_menu.actions():
            if action.menu() is not None:
                action.menu().deleteLater()
        self.restore_menu.clear()
        notes = recent_voices(config_store.APP_DIR / "voice-notes")
        if not notes:
            self.restore_menu.addAction("No saved recordings").setEnabled(False)
        for note in notes:
            menu = self.restore_menu.addMenu(note.label())
            menu.addAction("Copy WAV", lambda checked=False, item=note: self.restore_voice(item))
            menu.addAction("Copy path for T3", lambda checked=False, item=note: self.restore_voice(item, as_path=True))
            menu.addAction("Copy MP3", lambda checked=False, item=note: self.restore_mp3(item))

    def copy_voice_text(self) -> None:
        text = self.engine.last_voice_transcript
        if self.engine.state != "idle" or not text:
            return
        try:
            copy_transcript(text, history=self.config.voice_text_history)
        except OSError:
            self.bubble.show_notice("Clipboard busy", "Try again or open History.", copy_text=True)
        else:
            self.bubble.show_notice("Text copied", "Press Ctrl+V to paste.", glyph="copy")

    def on_voice_action(self) -> None:
        if self.bubble.transcribe_button.attachment is not None:
            path = self.bubble.transcribe_button.checked_file()
            if path is None:
                self.bubble.show_notice("Recording changed", "Use Restore voice note in the tray.")
                return
            try:
                subprocess.Popen(["explorer.exe", "/select,", str(path)])
            except OSError:
                self.bubble.show_notice("Could not open Explorer", "Use Restore voice note in the tray.")
        elif self.bubble.copy_text_available:
            self.copy_voice_text()
        elif self.bubble.mp3_source is not None:
            self.restore_mp3(self.bubble.mp3_source)
        else:
            self.engine.on_voice_text()

    def restore_mp3(self, note: SavedVoice) -> None:
        if self.engine.state != "idle":
            return
        sequence = clipboard_sequence()
        self.bubble.show_notice("Preparing MP3", "Your original WAV stays saved.", glyph="copy")

        def run():
            try:
                note.copy(config_store.APP_DIR / "voice-notes", mp3_sequence=sequence)
            except InterruptedError:
                message = ("Clipboard changed", "Kept your newer copy. Retry from the tray.")
            except Exception:
                message = ("MP3 unavailable", "Check the recording in Restore voice note.")
            else:
                message = ("MP3 copied", "Check the draft first. Paste once with Ctrl+V.")
            self.bridge.run_on_main(lambda: self.bubble.show_notice(*message, glyph="copy")
                                    if self.engine.state == "idle" else None)

        threading.Thread(target=run, name="restore-mp3", daemon=True).start()

    def restore_voice(self, note: SavedVoice, *, as_path: bool = False) -> None:
        if self.engine.state != "idle":
            return
        try:
            note.copy(config_store.APP_DIR / "voice-notes", as_path=as_path)
        except FileNotFoundError:
            self.bubble.show_notice("Recording changed", "Choose another saved note in Restore voice note.")
        except Exception:
            self.bubble.show_notice("Clipboard unavailable", "Try Restore voice note again.")
        else:
            self.bubble.show_notice("Path copied" if as_path else "WAV copied",
                                    "Check the draft first. Paste once with Ctrl+V.", glyph="copy")

    def show_recovery(self, title: str, hint: str, *, visible_ms: int = 10000) -> None:
        path = self.engine.last_voice_path
        note = SavedVoice.read(path) if path else None
        # A failed MP3 conversion must stay an explicit retry, never offer WAV in its place.
        if self.engine.last_voice_mp3 is True:
            self.bubble.show_notice(title, hint, mp3_source=note, visible_ms=visible_ms)
        else:
            self.bubble.show_notice(title, hint, attachment=note, visible_ms=visible_ms)

    def set_engine_state(self, state: str) -> None:
        if state == "voice_copied":
            self.bubble.show_notice("Voice note copied", "Paste with Ctrl+V.", glyph="copy",
                                    transcribe=True, visible_ms=8000)
        elif state == "voice_transcribing":
            self.bubble.show_notice("Voice note saved", "Transcribing with Groq…", glyph="copy")
        elif state == "voice_recovering":
            self.bubble.show_notice("Check your draft", "Audio saved. Transcribing with Groq…")
        elif state in ("voice_text_only", "voice_check_draft"):
            title = "Text copied · Check T3" if state == "voice_check_draft" else "Text copied · Audio not pasted"
            hint = "Ctrl+V to paste the text."
            if self.config.voice_text_history:
                hint = "Ctrl+V for text · Win+V for history"
            self.show_recovery(title, hint)
        elif state == "voice_unconfirmed":
            self.show_recovery("Check T3 for the WAV", "If missing, drag this bar into the chat.")
        elif state == "voice_manual_t3":
            self.bubble.show_notice("Not pasted in T3", "Audio copied. Check the draft, then press Ctrl+V.",
                                    glyph="copy", visible_ms=10000)
        elif state == "voice_clipboard_changed":
            if self.engine.last_voice_transcript:
                self.bubble.show_notice("Transcript ready", "Your clipboard is unchanged.",
                                        copy_text=True, visible_ms=10000)
            else:
                self.bubble.show_notice("Clipboard changed", "Kept your newer copy. Use the tray to retry.")
        elif state == "voice_messenger_ready":
            self.bubble.show_notice("Text copied", "No attachment? Drag this bar into the chat.",
                                    glyph="copy", attachment=self.engine.messenger_attachment, visible_ms=10000)
        elif state == "voice_text_ready":
            self.bubble.show_notice("Text copied", "Press Ctrl+V to paste.", glyph="copy")
        elif state == "voice_missing":
            self.bubble.show_notice("No voice note available", "Start a new voice note first.")
        elif state == "voice_expired":
            self.bubble.show_notice("No recent voice note", "Use Transcribe last voice note in the tray.")
        elif state == "voice_key_missing":
            self.bubble.show_notice("Groq key unavailable", "Check your regular Groq dictation settings.")
        elif state == "voice_silent":
            self.bubble.show_notice("No speech detected", "Your voice note is still saved.")
        elif state == "voice_text_failed":
            self.bubble.show_notice("Could not transcribe", "WAV saved. Retry from the tray.", visible_ms=6000)
        elif state == "voice_interrupted":
            self.bubble.show_notice("Recording interrupted", "Check the saved audio in Open voice notes.")
        elif state == "voice_saved":
            self.show_recovery("Voice note saved", "Check your draft before attaching.", visible_ms=8000)
        elif state == "voice_failed":
            self.bubble.show_notice("Could not save voice note", "Check the microphone and available disk space.")
        elif state == "voice_cancelled":
            self.bubble.show_notice("Voice note discarded")
        elif state == "too_short":
            self.bubble.show_notice("Transcript too short")
        elif state == "no_speech":
            self.bubble.show_notice("No speech detected")
        elif state == "cleanup_skipped":
            self.bubble.show_notice("Not cleaned up")
        elif state == "no_microphone":
            self.bubble.show_notice(
                "No microphone found", "Connect your headset or plug in a microphone.",
                glyph="mic-off", visible_ms=NO_MICROPHONE_VISIBLE_MS,
            )
        elif state == "microphone_unavailable":
            self.bubble.show_notice(
                "Could not open the microphone", "Right-click the tray icon and choose Settings to change microphones.",
                glyph="mic-off", visible_ms=NO_MICROPHONE_VISIBLE_MS,
            )
        else:
            if state in {"recording", "voice_recording"}:
                self.player.stop()  # Never mix playback into a dictation.
            self.bubble.set_state(state)
        self._refresh_history_view()

    def on_transcript(self, text: str) -> None:
        """Runs on the transcription worker; store first, then refresh any open window."""
        self.history.add(text)
        self.bridge.recordings_changed.emit()

    def on_bubble_click(self) -> None:
        if self.engine.state == "recording":
            if self.bubble.voice is True:
                self.engine.on_voice_shortcut()
            else:
                self.engine.on_shortcut()

    def on_color_scheme_changed(self, *_args) -> None:
        apply_theme(self.qt)
        for widget in self.qt.topLevelWidgets():
            widget.update()

    def copy_last_voice_path(self) -> None:
        from voice_note import reference
        path = self.engine.last_voice_path
        if not path or not path.is_file():
            self.bubble.show_notice("No recent voice note", "Record a voice note first.")
            return
        try:
            pyperclip.copy(reference(path))
        except Exception:
            self.bubble.show_notice("Clipboard unavailable", "Try copying the path again.")
            return
        self.bubble.show_notice("Voice note path copied", "Paste with Ctrl+V in T3 Code.", glyph="copy")

    def open_voice_notes(self) -> None:
        directory = config_store.APP_DIR / "voice-notes"
        directory.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(directory)))

    def on_primary_shortcut(self) -> None:
        if self.config.primary_for_voice:
            self.engine.on_voice_shortcut()
        else:
            self.engine.on_shortcut()

    def hide_guide(self):
        if self.guide:
            self.guide.close()

    def show_guide(self, *, automatic=False):
        from quick_guide import QuickGuide
        if automatic and (QuickGuide.seen() or self.recording_busy()):
            return
        if self.guide and self.guide.isVisible():
            self.guide.raise_()
            return
        self.guide = QuickGuide(self, automatic)
        self.guide.show()

    def offer_guide(self):
        self.show_guide(automatic=True)

    def install_hotkey(self) -> None:
        if self.video_hotkeys and self.video_hotkeys.current:
            self.video_hotkeys.clear()
        self.hotkeys.set_hotkey(self.config.shortcut)
        self.voice_hotkeys.set_hotkey(self.config.voice_shortcut or None)
        self.voice_text_hotkeys.set_hotkey(self.config.voice_text_shortcut or None)
        if self.video_hotkeys:
            self.video_hotkeys.set_hotkey(self.config.video_shortcut or None)
        self.hotkey_error = None

    def remove_hotkey(self) -> None:
        try:
            self.hotkeys.clear()
            self.voice_hotkeys.clear()
            self.voice_text_hotkeys.clear()
            if self.video_hotkeys:
                self.video_hotkeys.clear()
        except Exception as exc:
            logging.warning("Could not release hotkey: %s", exc)

    # -- SettingsController protocol -----------------------------------------

    @property
    def app_dir(self) -> str:
        return str(config_store.APP_DIR)

    def _reinitialize_portaudio(self) -> None:
        # PortAudio enumerates devices once, at initialization. Callers make
        # sure no dictation or test stream owns it; playback is released here.
        # The engine also calls this before every recording (about 40 ms).
        self.player.release()
        sd._terminate()
        sd._initialize()

    def _refresh_inputs_locked(self) -> None:
        # Callers hold both engine locks.
        if self.engine.state != "idle":
            raise RuntimeError("Stop the recording or microphone test before refreshing devices.")
        self._reinitialize_portaudio()

    def list_input_devices(self, *, refresh: bool = False) -> list[tuple[str, str]]:
        try:
            with self.engine.stream_transition_lock, self.engine.lock:
                if refresh or self.engine.state == "idle":
                    self._refresh_inputs_locked()
                return input_devices()
        except Exception as exc:
            if refresh:
                raise
            logging.warning("Could not list input devices: %s", exc)
            return [("", f"{DEFAULT_DEVICE_LABEL} (device unavailable)")]

    def start_microphone_test(self, selector: str) -> None:
        self.stop_microphone_test()
        with self.engine.stream_transition_lock, self.engine.lock:
            self._refresh_inputs_locked()
            device = resolve_input_device(selector)
            self.engine.state = "testing"

            def finished():
                with self.engine.lock:
                    if self.engine.state == "testing":
                        self.engine.state = "idle"

            self.microphone_test = MicrophoneTest(sd, device, wasapi=selector.startswith("wasapi:"), finished=finished)
            self.microphone_test.start()

    def microphone_test_status(self) -> MicrophoneTestStatus:
        return self.microphone_test.snapshot() if self.microphone_test else MicrophoneTestStatus()

    def play_microphone_test(self) -> float:
        if self.microphone_test is None:
            raise RuntimeError("Make a test recording first.")
        if self.recording_busy():
            raise RuntimeError("Wait until the recording has finished.")
        # Never open a stream while a starting dictation resets PortAudio.
        with self.engine.stream_transition_lock:
            return self.player.play(MICROPHONE_TEST_KEY, self.microphone_test.playback_path())

    def finish_microphone_test(self) -> None:
        if self.microphone_test is not None:
            self.microphone_test.finish()

    def stop_microphone_test(self) -> None:
        if self.player.status().key == MICROPHONE_TEST_KEY:
            self.player.release()
        if self.microphone_test is not None:
            self.microphone_test.close()
            self.microphone_test = None

    def autostart_enabled(self) -> bool:
        return autostart_enabled()

    def suspend_hotkey(self) -> None:
        if self.video and self.video.state != "idle":
            raise RuntimeError("Finish the screen video before changing shortcuts.")
        self.remove_hotkey()

    def resume_hotkey(self) -> None:
        self.install_hotkey()

    def apply_settings(self, new_config: Config) -> None:
        if self.video and self.video.state != "idle":
            raise RuntimeError("Finish the screen video before saving settings.")
        previous = self.config
        # Microphones in the priority list may be disconnected; each recording
        # uses the first one that is there.
        save_config(new_config)
        set_autostart(new_config.autostart)
        self.engine.update_config(new_config)
        self.config = new_config
        try:
            self.install_hotkey()
        except HotkeyError:
            # Keep everything else, but fall back to the shortcut that worked.
            self.config = dataclasses.replace(
                new_config, shortcut=previous.shortcut, voice_shortcut=previous.voice_shortcut,
                voice_text_shortcut=previous.voice_text_shortcut, video_shortcut=previous.video_shortcut,
            )
            self.engine.update_config(self.config)
            save_config(self.config)
            try:
                self.install_hotkey()
            except Exception as exc:
                logging.warning("Could not restore previous hotkey: %s", exc)
            raise

    def _refresh_history_view(self) -> None:
        if self.settings_window is not None:
            self.settings_window.refresh_history()

    def history_entries(self) -> tuple[HistoryEntry, ...]:
        return self.history.entries

    def recording_entries(self) -> tuple[RecordingEntry, ...]:
        return self.recordings.entries

    def recording_busy(self) -> bool:
        with self.engine.lock:
            return self.engine.state != "idle"

    def retry_recording(self, recording_id: str) -> None:
        self.engine.retry_recording(recording_id)

    def play_recording(self, recording_id: str, offset: float = 0.0) -> float:
        entry = self.recordings.get(recording_id)
        # Never open a stream while a starting dictation resets PortAudio.
        with self.engine.stream_transition_lock:
            return self.player.play(recording_id, self.recordings.audio_path(entry), offset)

    def stop_playback(self) -> None:
        self.player.stop()

    def playback_status(self) -> PlaybackStatus:
        return self.player.status()

    def copy_text(self, text: str) -> None:
        pyperclip.copy(clipboard_text(text))

    def clear_history(self) -> None:
        with self.engine.lock:
            if self.engine.state != "idle":
                raise RuntimeError("Wait until the current recording or transcription has finished.")
            self.player.release()
            self.recordings.clear()
            self.history.clear()
            self.engine.last_voice_transcript = ""

    def test_api_key(self, api_key: str) -> str:
        client = Groq(api_key=api_key)
        models = client.models.list()
        names = [str(getattr(model, "id", "")) for model in getattr(models, "data", [])]
        whisper = sorted(name for name in names if "whisper" in name.lower())
        if not whisper:
            return "Connected to Groq, but no Whisper model is available for this key."
        return f"Connected. Available speech models: {', '.join(whisper)}."

    # -- lifecycle -----------------------------------------------------------

    def run(self) -> None:
        # A startup save migrates a non-empty legacy/.env key to Credential
        # Manager, but must never interpret a temporary keyring read failure as
        # an explicit request to delete an existing secret.
        try:
            save_config(self.config)
            set_autostart(self.config.autostart)
            try:
                self.install_hotkey()
            except HotkeyError as exc:
                # Start anyway so the user can pick another shortcut in Settings.
                self.hotkey_error = str(exc)
                logging.warning("Hotkey unavailable at startup: %s", exc)
            self.tray.show()
            if self.config.voice_shortcut or self.config.primary_for_voice:
                from voice_note import warm_up_editor
                warm_up_editor()
            self.startup_timer.start()
        except Exception:
            self._cleanup_failed_startup()
            raise
        self.qt.exec()
        if self.fatal_startup_error is not None:
            raise self.fatal_startup_error

    def tray_ready(self) -> bool:
        return QSystemTrayIcon.isSystemTrayAvailable() and self.tray.isVisible()

    def _poll_startup_ready(self) -> None:
        if self.startup_finished:
            self.startup_timer.stop()
            return
        elapsed_ms = (time.monotonic() - self.splash.started_at) * 1000
        ready = self.tray_ready()
        if not ready and elapsed_ms >= SPLASH_TRAY_TIMEOUT_MS:
            self.startup_timer.stop()
            self._fail_startup(RuntimeError("The system tray could not be started in time."))
            return
        if ready and self.splash.minimum_time_has_elapsed():
            self.startup_timer.stop()
            self.splash.show_ready()
            QTimer.singleShot(SPLASH_READY_VISIBLE_MS, self._finish_startup)

    def _fail_startup(self, error: Exception) -> None:
        self.fatal_startup_error = error
        self._cleanup_failed_startup()

    def _cleanup_failed_startup(self) -> None:
        self.startup_finished = True
        self.splash.destroy_splash()
        self.remove_hotkey()
        try:
            self.tray.hide()
        except Exception:
            pass
        self.qt.quit()

    def _finish_startup(self) -> None:
        if self.startup_finished:
            return
        self.startup_finished = True
        self.splash.destroy_splash()
        age = process_age_ms()
        logging.info(
            "Startup ready: version %s, layout %s%s", APP_VERSION, updater.install_layout(),
            f", {age:.0f} ms after launch" if age is not None else "",
        )

        if not self.config.api_key and not self.hotkey_error:
            self.tray.showMessage(APP_NAME, "Right-click the tray icon and choose Settings to enter your Groq API key.")
        if self.hotkey_error:
            error = self.hotkey_error
            QTimer.singleShot(400, lambda: message("error", error))
        QTimer.singleShot(100, self.offer_guide)
        QTimer.singleShot(2500, self.check_for_updates_auto)
        QTimer.singleShot(5000, updater.confirm_startup_and_cleanup)

    def check_for_updates_auto(self) -> None:
        if not getattr(sys, "frozen", False) or config_store.profile_name():
            return
        self.check_for_updates(show_no_update=False)

    def check_for_updates_manual(self) -> None:
        self.check_for_updates(show_no_update=True)

    def check_for_updates(self, show_no_update: bool) -> None:
        def run() -> None:
            try:
                update = updater.fetch_latest_update()
            except Exception as exc:
                logging.warning("Update check failed: %s", exc)
                if show_no_update:
                    # Bind the message now: `exc` is unbound once the except block ends.
                    text = f"Update check failed:\n{exc}"
                    self.bridge.run_on_main(lambda: message("error", text))
                return

            if update is None:
                if show_no_update:
                    self.bridge.run_on_main(lambda: message("info", f"You are using the latest version: v{APP_VERSION}."))
                return

            self.bridge.run_on_main(lambda: self.show_update_window(update))

        threading.Thread(target=run, name="update-check", daemon=True).start()

    def show_update_window(self, update: updater.UpdateInfo) -> None:
        if self.update_window is not None:
            try:
                self.update_window.raise_()
                self.update_window.activateWindow()
                return
            except RuntimeError:
                self.update_window = None
        self.update_window = UpdateDialog(self, update)
        self.update_window.destroyed.connect(lambda *_: setattr(self, "update_window", None))
        self.update_window.show()

    def open_settings(self, page: str | None = None) -> None:
        if self.settings_window is None:
            self.settings_window = SettingsWindow(self)
            self.settings_window.closed.connect(self._settings_closed)
            self.settings_window.show()
        else:
            self.settings_window.showNormal()
        self.settings_window.raise_()
        self.settings_window.activateWindow()
        if page:
            self.settings_window.select_page(page)

    def _settings_closed(self) -> None:
        self.settings_window = None

    def open_log(self) -> None:
        config_store.LOG_PATH.touch(exist_ok=True)
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(config_store.LOG_PATH))):
            message("error", f"Could not open the log file:\n{config_store.LOG_PATH}")

    def restart(self) -> None:
        if self.video and self.video.state != "idle":
            self.tray.showMessage(APP_NAME, "Stop or discard the screen video first.")
            return
        env = os.environ.copy()
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        # Hand over what only one process can own before the successor starts:
        # it checks the single-instance claim right away (and would otherwise
        # exit silently) and registers the same global shortcut.
        self.remove_hotkey()
        self.hotkeys.stop()
        self.voice_hotkeys.stop()
        self.voice_text_hotkeys.stop()
        if self.video_hotkeys:
            self.video_hotkeys.stop()
        release_single_instance_lock()
        try:
            if getattr(sys, "frozen", False):
                executable = Path(sys.executable)
                subprocess.Popen([str(executable)], cwd=str(executable.parent), env=env, creationflags=creation_flags)
            else:
                pythonw = Path(sys.executable).with_name("pythonw.exe")
                launcher = pythonw if pythonw.exists() else Path(sys.executable)
                subprocess.Popen([str(launcher), str(Path(__file__).resolve())], cwd=str(Path(__file__).parent), env=env, creationflags=creation_flags)
        except Exception as exc:
            acquire_single_instance_lock()
            try:
                self.install_hotkey()
            except Exception as hotkey_exc:
                logging.warning("Could not restore hotkey after a failed restart: %s", hotkey_exc)
            message("error", f"Could not restart the app:\n{exc}")
            return

        self.quit()

    def quit(self) -> None:
        if self.video and self.video.state != "idle":
            self.tray.showMessage(APP_NAME, "Stop or discard the screen video first.")
            return
        self.startup_finished = True
        self.splash.destroy_splash()
        if self.settings_window is not None:
            self.settings_window.dirty = False
            self.settings_window.close()
        self.hotkeys.stop()
        self.voice_hotkeys.stop()
        self.voice_text_hotkeys.stop()
        if self.video_hotkeys:
            self.video_hotkeys.stop()
        self.stop_microphone_test()
        self.player.release()
        self.engine.shutdown()
        self.bubble.destroy_bubble()
        try:
            self.tray.hide()
        except Exception:
            pass
        self.qt.quit()


def main() -> None:
    if sys.argv[1:] == ["--video-self-test"]:
        import tempfile
        from video_self_test import run
        qt = QApplication.instance() or QApplication(sys.argv)
        with tempfile.TemporaryDirectory() as folder:
            run(qt, Path(folder))
            run(qt, Path(folder), cancel=True)
            run(qt, Path(folder), demo=True)
        return
    if not acquire_single_instance_lock():
        return

    try:
        TrayApp().run()
    except Exception as exc:
        setup_logging()
        logging.exception("Fatal startup error")
        try:
            QApplication.instance() or QApplication(sys.argv)
            message("error", f"Startup error:\n{exc}\n\nLog: {config_store.LOG_PATH}")
        except Exception:
            pass
        raise SystemExit(1)


if __name__ == "__main__":
    main()
