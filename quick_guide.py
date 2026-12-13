"""A short, replayable tour per installed version and user profile."""
import ctypes
import logging
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QPainter, QShortcut
from PySide6.QtWidgets import QDialog, QLabel, QPushButton

import config_store as config
from guide_animation import Canvas, PURPLE, Scene


def shortcut(listener):
    if listener and listener.current:
        return " + ".join(part.title() for part in str(listener.current).split("+"))
    return "Tray menu"


def animations_enabled():
    if sys.platform != "win32":
        return True
    enabled = ctypes.c_int(1)
    # SPI_GETCLIENTAREAANIMATION. Explicit Replay remains available.
    ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0)
    return bool(enabled.value)


class QuickGuide(QDialog):
    @staticmethod
    def marker():
        return config.APP_DIR / "quick-guide.txt"

    @classmethod
    def seen(cls):
        try:
            return cls.marker().read_text(encoding="utf-8").strip() == config.APP_VERSION
        except OSError:
            return False

    def __init__(self, host, automatic):
        super().__init__()
        self.setWindowTitle("Groq Insert Dictation · Quick guide")
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, automatic)
        self.setObjectName("guide")
        self.setFixedSize(456, 448)
        self.setStyleSheet("""
            QDialog#guide {background:transparent}
            QDialog#guide QLabel {background:transparent;color:#57546a;font:15px 'Segoe UI'}
            QDialog#guide QLabel#brand {color:#302c46;font:600 14px 'Segoe UI'}
            QDialog#guide QLabel#title {color:#242039;font:700 24px 'Segoe UI'}
            QDialog#guide QPushButton {border:1px solid transparent; border-radius:11px;
                background:transparent;color:#635f76; padding:0;min-height:0;font:600 14px 'Segoe UI'}
            QDialog#guide QPushButton:hover {background:#f3f0ff;color:#5233ca}
            QDialog#guide QPushButton#close {font:20px 'Segoe UI'}
            QDialog#guide QPushButton#next {background:#6342dc;color:white}
            QDialog#guide QPushButton#next:hover {background:#4f31c3}
            QDialog#guide QPushButton#next:pressed {background:#4027a1}
            QDialog#guide QPushButton#step {border-radius:13px;font:600 13px 'Segoe UI';background:#f4f2fa}
            QDialog#guide QPushButton#step:checked {background:#312754;color:white}
            QDialog#guide QPushButton:focus {border:2px solid #a48dfb}
        """)

        def label(name, x, y, w, h):
            widget = QLabel(self)
            widget.setObjectName(name)
            widget.setGeometry(x, y, w, h)
            widget.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            widget.setTextFormat(Qt.TextFormat.PlainText)
            return widget

        def button(text, x, y, w, h, action, name=""):
            widget = QPushButton(text, self)
            widget.setObjectName(name)
            widget.setAutoDefault(False)
            widget.setCursor(Qt.CursorShape.PointingHandCursor)
            widget.setGeometry(x, y, w, h)
            widget.clicked.connect(lambda: action())
            return widget

        label("brand", 66, 24, 188, 28).setText("Quick guide")
        self.replay = button("↻  Replay", 296, 22, 87, 32, self.play)
        close = button("×", 392, 22, 32, 32, self.reject, "close")
        close.setAccessibleName("Close quick guide")
        self.scene = Scene(self)
        self.scene.move(32, 66)
        self.title = label("title", 40, 274, 376, 38)
        self.title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.detail = label("detail", 45, 314, 366, 45)
        self.detail.setWordWrap(True)
        self.detail.setAlignment(Qt.AlignmentFlag.AlignCenter)

        voice = host.hotkeys if host.config.primary_for_voice else host.voice_hotkeys
        self.scene.video = bool(host.video)
        voice_hint = ("In T3, press once to talk and again to stop." if voice.current
                      else "Choose Voice note from the tray menu.")
        if host.config.auto_transcribe_voice:
            voice_hint += "\nGroq transcribes your audio."
        self.pages = [(0, "Record a voice note", shortcut(voice), voice_hint)]
        if host.video:
            self.pages.append((1, "Show what you mean", shortcut(host.video_hotkeys),
                               "Click a window and talk. Choose Screen to\nrecord everything, including notifications."))
        self.pages.append((2, "Check your draft", "",
                           "Stop, then check the attachment.\nDrag it in if needed. Only you can send it."))
        self.index = 0
        self.back = button("Skip", 34, 379, 75, 40, self.previous)
        self.steps = []
        for i, (_, title, _, _) in enumerate(self.pages):
            x = 215 + 35*i - 35*(len(self.pages)-1)//2
            step = button(str(i+1), x, 386, 26, 26, lambda i=i: self.go(i), "step")
            step.setCheckable(True)
            step.setAccessibleName(f"Step {i+1} of {len(self.pages)}. {title}")
            self.steps.append(step)
        self.next = button("Next  →", 321, 378, 103, 42, self.advance, "next")
        self.next.setDefault(True)
        QShortcut(Qt.Key.Key_Left, self, lambda: self.go(max(0, self.index-1)))
        QShortcut(Qt.Key.Key_Right, self, lambda: self.go(min(len(self.pages)-1, self.index+1)))
        self.next.setFocus()

    def previous(self):
        if self.index:
            self.go(self.index-1)
        else:
            self.reject()

    def advance(self):
        if self.index == len(self.pages)-1:
            self.accept()
        else:
            self.go(self.index+1)

    def play(self):
        self.scene.motion.stop()
        self.scene.motion.start()

    def go(self, index):
        self.index = index
        page, title, keys, detail = self.pages[index]
        self.scene.page, self.scene.keys = page, keys
        self.scene.setAccessibleName(f"{title}. {keys}".strip())
        self.title.setText(title)
        self.detail.setText(detail)
        self.back.setText("Back" if index else "Skip")
        self.next.setText("Done  ✓" if index == len(self.pages)-1 else "Next  →")
        for i, step in enumerate(self.steps):
            step.setChecked(i == index)
        self.scene.motion.stop()
        if animations_enabled():
            self.play()
        else:
            self.scene.motion.setCurrentTime(self.scene.motion.duration())
        self.scene.update()

    def showEvent(self, event):
        super().showEvent(event)
        self.go(0)
        try:
            self.marker().write_text(config.APP_VERSION, encoding="utf-8")
        except OSError:
            logging.warning("Could not save quick guide version")

    def hideEvent(self, event):
        self.scene.motion.stop()
        super().hideEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() < 65:
            self.windowHandle().startSystemMove()
        else:
            super().mousePressEvent(event)

    def paintEvent(self, event):
        p = Canvas(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for r in range(10, 0, -1):
            p.box(12-r, 16-r, 432+2*r, 424+2*r, 22+r, "#07242039")
        p.box(12, 12, 432, 424, 22, "#ffffff", "#e7e4f0", 1)
        p.box(33, 25, 26, 26, 9, PURPLE)
        for i, h in enumerate((5, 11, 16, 9, 5)):
            p.line(39+i*3.5, 38-h/2, 39+i*3.5, 38+h/2, "#ffffff", 2)
        p.end()
