"""Video controls sharing the main tray, profile, and recording state."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import logging
import os
import subprocess
import threading
import time
from config_store import APP_DIR, SETTINGS_PATH, save_config

from PySide6.QtCore import QRectF, QMimeData, QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QCursor, QDrag, QPainter
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QLabel,
                               QPushButton, QVBoxLayout, QWidget)
from winrt.windows.graphics.capture import GraphicsCaptureSession

from video_capture import Recording, microphone
from video_picker import Picker
from video_strip import RecordingStrip
from video_style import surface
from video_delivery import Clip, Destination
from windows_paste import WindowsKeyboard

VIDEOS = APP_DIR / "video-notes"


class Bar(QWidget):
    """Only our local MP4 is ever available as a drag source."""
    locked = Signal()

    def __init__(self):
        flags = Qt.WindowType
        super().__init__(None, flags.Tool | flags.FramelessWindowHint | flags.WindowStaysOnTopHint |
                         flags.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowTitle("Groq Insert Dictation · Video")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setStyleSheet("""
            QLabel {font: 13px 'Segoe UI'; color:#bdcdd6}
            QLabel#heading {font: 600 15px 'Segoe UI'; color:white}
            QPushButton {border:none; border-radius:7px; padding:8px 13px;
                         background:#393d47; color:white; font:600 13px 'Segoe UI'}
            QPushButton:hover {background:#4b505c}
        """)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(27, 21, 22, 21)
        layout.setSpacing(10)
        text = QVBoxLayout()
        text.setSpacing(1)
        self.heading, self.detail = QLabel(), QLabel()
        self.heading.setObjectName("heading")
        for label in (self.heading, self.detail):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            text.addWidget(label)
        layout.addLayout(text, 1)
        self.buttons = []
        self.clip = self.origin = None
        self.hide_timer = QTimer(self, singleShot=True)
        self.hide_timer.timeout.connect(self.hide)
        # Exclude controls from full-display recordings where supported.
        ctypes.windll.user32.SetWindowDisplayAffinity(ctypes.c_void_p(int(self.winId())), 0x11)

        ctypes.windll.wtsapi32.WTSRegisterSessionNotification(ctypes.c_void_p(int(self.winId())), 0)

    def paintEvent(self, event):
        p = QPainter(self)
        surface(p, QRectF(self.rect()).adjusted(10, 10, -10, -10), 19)
        p.end()

    def nativeEvent(self, kind, message):
        msg = wintypes.MSG.from_address(int(message))
        if msg.message == 0x02B1 and msg.wParam in (2, 4, 7):  # disconnect or lock
            self.locked.emit()
        return super().nativeEvent(kind, message)

    def present(self, title, detail, actions=(), clip=None, timeout=0):
        self.hide_timer.stop()
        self.clip, self.origin = clip, None
        self.setCursor(Qt.CursorShape.OpenHandCursor if clip else Qt.CursorShape.ArrowCursor)
        self.heading.setStyleSheet("color:white")
        self.heading.setMinimumWidth(200)
        self.heading.setText(title)
        self.detail.setText(detail)
        for b in self.buttons:
            self.layout().removeWidget(b)
            b.hide()
            b.deleteLater()
        self.buttons.clear()
        for label, fn in actions:
            button = QPushButton(label)
            button.clicked.connect(lambda checked=False, callback=fn: callback())
            self.buttons.append(button)
            self.layout().addWidget(button)
            button.show()
        self.layout().activate()
        self.adjustSize()
        area = (QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()).availableGeometry()
        self.move(area.center().x() - self.width()//2, area.bottom() - self.height() - 24)
        self.show()
        self.raise_()
        if timeout:
            self.hide_timer.start(timeout)

    def mousePressEvent(self, event):
        if self.clip and event.button() == Qt.MouseButton.LeftButton:
            self.origin = event.globalPosition().toPoint()

    def mouseMoveEvent(self, event):
        if not self.origin or not event.buttons() & Qt.MouseButton.LeftButton:
            return
        if (event.globalPosition().toPoint() - self.origin).manhattanLength() < QApplication.startDragDistance():
            return
        self.origin = None
        clip = self.clip
        if clip and Clip.read(VIDEOS, clip.path) == clip:
            data = QMimeData()
            data.setUrls([QUrl.fromLocalFile(str(clip.path))])
            drag = QDrag(self)
            drag.setMimeData(data)
            self.hide_timer.stop()
            drag.exec(Qt.DropAction.CopyAction)
            if self.clip == clip:
                self.hide_timer.start(5000)


class Controller(QObject):
    toggle = Signal()
    ready = Signal(object, object)
    finished = Signal(object, str)

    def __init__(self, host):
        super().__init__()
        self.host = host
        self.tray = host.tray
        self.menu = host.menu
        self.state = "idle"
        self.last = self.session = self.destination = None
        self.strip = RecordingStrip()
        self.strip.stop.connect(self.press)
        self.strip.cancel.connect(self.cancel)
        self.bar = Bar()
        self.bar.locked.connect(self.locked)
        self.video_action = self.menu.addAction("Screen video · Start / stop", self.press)
        self.demo_action = self.menu.addAction("Demo · Show bar in next video")
        self.demo_action.setCheckable(True)
        self.library = self.menu.addMenu("Video files")
        self.library.addAction("Open videos", self.open_folder)
        self.file_action = self.library.addAction("Copy last MP4", lambda: self.copy(False))
        self.path_action = self.library.addAction("Copy last path for T3", lambda: self.copy(True))
        self.cancel_action = self.menu.addAction("Discard video", self.cancel)
        self.menu.aboutToShow.connect(self.update_menu)
        self.toggle.connect(self.press)
        self.ready.connect(self.identified)
        self.finished.connect(self.result)
        self.timer = QTimer(self, interval=80)
        self.timer.timeout.connect(self.update_bar)

    def locked(self):
        if self.state == "choosing":
            self.picker.reject()
        elif self.session:
            self.session.interrupted = True
            self.session.stop.set()

    def update_menu(self):
        self.demo_action.setEnabled(self.state == "idle")
        self.cancel_action.setVisible(self.state == "recording")
        self.video_action.setEnabled(self.state != "saving")
        self.cancel_action.setEnabled(self.state == "recording")
        for action in (self.file_action, self.path_action):
            action.setEnabled(bool(self.last) and self.state == "idle")

    def open_folder(self):
        VIDEOS.mkdir(parents=True, exist_ok=True)
        os.startfile(VIDEOS)

    def copy(self, as_path):
        try:
            self.last.copy(as_path=as_path)
            self.tray.showMessage("Video path copied" if as_path else "MP4 copied", "Paste with Ctrl+V.")
        except OSError:
            self.tray.showMessage("Could not copy", "Check Open videos in the tray.")

    def press(self):
        if self.state == "choosing":
            self.picker.reject()
        elif self.state == "recording":
            self.state = "saving"
            self.session.stop.set()
            self.strip.hide()
            self.bar.present("Saving video…", "Preparing your draft")
        elif self.state == "idle":
            if not GraphicsCaptureSession.is_supported():
                self.tray.showMessage("Screen video unavailable", "Windows Graphics Capture is unavailable.")
                return
            engine = self.host.engine
            with engine.lock:
                if engine.state != "idle":
                    self.tray.showMessage("Microphone busy", "Finish the current recording or test first.")
                    return
                # Voice, dictation and device tests all claim this same state
                # under this lock. Reserve it before opening the picker.
                engine.state = "video"
            self.host.hide_guide()
            self.host.bubble.hide()
            self.state = "choosing"
            self.destination = None
            self.bar.hide()
            try:
                original = WindowsKeyboard().user32.GetForegroundWindow()
                picker = self.picker = Picker(demo=self.demo_action.isChecked(),
                                              system_audio=self.host.config.video_system_audio)
                picker.audio_changed.connect(self.set_audio)
                picker.finished.connect(self.selected)
                # Show without taking focus while UI Automation checks the
                # original editor. Selection never waits for the helper.
                threading.Thread(target=self.identify, args=(picker, original), daemon=True).start()
                picker.show()
                QTimer.singleShot(550, picker.activate)
            except Exception:
                logging.exception("Could not open picker")
                if getattr(self, "picker", None):
                    self.picker.reject()
                self.result(None, "picker")

    def set_audio(self, enabled):
        self.host.config.video_system_audio = enabled
        try:
            save_config(self.host.config)
        except Exception:
            logging.exception("Could not save video audio preference")
            self.tray.showMessage("Could not save system audio setting", "Check it again after restarting.")

    def identify(self, picker, original):
        try:
            destination = Destination()
            if not original or destination.window != original:
                destination = None
        except Exception:
            destination = None
        self.ready.emit(picker, destination)

    def identified(self, picker, destination):
        if self.state == "choosing" and self.picker is picker:
            self.destination = destination
            picker.activate()

    def selected(self, result):
        item = self.picker.item
        demo = self.picker.source if self.picker.demo else None
        self.picker.deleteLater()
        self.picker = None
        if not result or item is None:
            self.result(None, "cancel")
            return
        if demo:
            self.demo_action.setChecked(False)
        self.start(item, demo)

    def update_bar(self):
        if self.state == "recording" and self.session.started:
            if self.session.audio_failed and not self.warned_audio:
                self.warned_audio = True
                self.tray.showMessage("System audio unavailable", "Recording continues with the microphone.")
            elapsed = int(time.monotonic() - self.session.started)
            self.strip.update_level(elapsed, self.session.level)
            if self.demo_source:
                self.session.overlay = self.strip.overlay(self.demo_source)

    def start(self, item, demo=None):
        if not self.strip.begin():
            self.result(None, "controls")
            return
        self.state = "recording"
        self.session = Recording(system_audio=self.host.config.video_system_audio)
        self.demo_source = demo
        self.warned_audio = False
        if demo:
            try:
                self.session.overlay = self.strip.overlay(demo)
            except Exception:
                logging.exception("Could not render demo controls")
                self.result(None, "controls")
                return
        self.timer.start()
        threading.Thread(target=self.work, args=(item,), daemon=True).start()

    def cancel(self):
        if self.state == "recording":
            self.state = "saving"
            self.session.cancel()
            self.strip.hide()
            self.bar.present("Discarding…", "Nothing will be pasted.")

    def work(self, item):
        session = self.session
        try:
            path = session.record(item, VIDEOS, lambda callback: microphone(SETTINGS_PATH, callback))
        except Exception as exc:
            logging.warning("Recording failed (%s)", type(exc).__name__)
            self.finished.emit(None, "cancel" if session.discard.is_set() else "error")
            return
        if session.discard.is_set() or path is None:
            if path:
                path.unlink(missing_ok=True)
            self.finished.emit(None, "cancel")
            return
        clip = Clip.read(VIDEOS, path)
        status = "interrupted"
        if clip and not session.interrupted:
            try:
                status = (self.destination.deliver(clip, return_to_editor=True) if self.destination
                          else "copied" if clip.copy() else "saved")
            except Exception as exc:
                logging.warning("Clipboard failed (%s)", type(exc).__name__)
                status = "saved"
        self.finished.emit(clip, status)

    def result(self, clip, status):
        self.timer.stop()
        self.strip.hide()
        self.state = "idle"
        audio_failed = self.session is not None and self.session.audio_failed
        self.session = self.destination = None
        self.demo_source = None
        with self.host.engine.lock:
            if self.host.engine.state == "video":
                self.host.engine.state = "idle"
        if status == "cancel":
            self.bar.hide()
        elif status == "controls":
            self.bar.present("Recording did not start", "Windows could not set recording bar visibility.",
                             [("Close", self.bar.hide)], timeout=9000)
        elif not clip:
            message = ("Source picker unavailable" if status == "picker" else "Could not record video")
            self.bar.present(message, "Check Windows capture, microphone and disk space.",
                             [("Close", self.bar.hide)], timeout=9000)
        else:
            self.last = clip
            kind = "Video path" if clip.as_path else "MP4"
            heading = {"issued": f"{kind} · Check your T3 draft", "check": "Check T3 before attaching",
                       "interrupted": "Interrupted · Check video", "saved": "Video saved locally",
                       "copied": f"{kind} copied · Paste with Ctrl+V"}[status]
            detail = "Drag this bar for the MP4" if not clip.as_path else "Over 50 MiB · Keep this PC online"
            if audio_failed:
                detail = "System audio unavailable for part or all of this video"
            show = lambda: subprocess.Popen(["explorer.exe", "/select,", str(clip.path)])
            self.bar.present(heading, detail, [("Show file", show), ("Close", self.bar.hide)], clip, 14000)
