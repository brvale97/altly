"""Point at real windows through a translucent input shield. No previews, pixel reads or mic until a selection."""
import ctypes as c
from ctypes import wintypes as w
from dataclasses import dataclass
import os

from PySide6.QtCore import QObject, QPoint, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QPainter, QPen
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QMenu, QPushButton, QWidget

from video_style import font, glyph, surface
from winrt.windows.graphics.capture.interop import create_for_window, create_for_monitor

user = c.WinDLL("user32")
user.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, c.c_int]
user.GetWindowThreadProcessId.argtypes = [w.HWND, c.POINTER(w.DWORD)]
user.GetWindowLongW.argtypes = [w.HWND, c.c_int]
user.IsWindowVisible.argtypes = user.IsIconic.argtypes = [w.HWND]
user.GetShellWindow.restype = w.HWND
dwm = c.WinDLL("dwmapi")
dwm.DwmGetWindowAttribute.argtypes = [w.HWND, w.DWORD, c.c_void_p, w.DWORD]


@dataclass(frozen=True)
class Window:
    handle: int
    pid: int
    title: str

    @classmethod
    def read(cls, hwnd):
        pid = w.DWORD()
        user.GetWindowThreadProcessId(hwnd, c.byref(pid))
        if (not pid.value or pid.value == os.getpid() or not user.IsWindowVisible(hwnd)
                or user.IsIconic(hwnd) or hwnd == user.GetShellWindow()
                or user.GetWindowLongW(hwnd, -20) & 0x80):  # WS_EX_TOOLWINDOW
            return None
        cloaked = w.DWORD()
        if dwm.DwmGetWindowAttribute(hwnd, 14, c.byref(cloaked), 4) or cloaked.value:
            return None
        title = c.create_unicode_buffer(1024)
        if user.GetWindowTextW(hwnd, title, len(title)) and title.value.strip():
            return cls(hwnd, pid.value, title.value)
        return None

    def choose(self):
        if Window.read(self.handle) != self:
            raise OSError("Window changed")
        item = create_for_window(self.handle)
        if Window.read(self.handle) != self:
            raise OSError("Window changed")
        user.SetForegroundWindow(w.HWND(self.handle))
        return item


def windows():
    result = []

    @c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    def visit(hwnd, data):
        if candidate := Window.read(hwnd):
            result.append(candidate)
        return True

    user.EnumWindows(visit, 0)
    return result


@dataclass(frozen=True)
class Display:
    handle: int
    bounds: tuple

    def choose(self):
        if self not in displays():
            raise OSError("Display changed")
        return create_for_monitor(self.handle)


def displays():
    result = []

    @c.WINFUNCTYPE(w.BOOL, w.HANDLE, w.HDC, c.POINTER(w.RECT), w.LPARAM)
    def visit(handle, dc, rect, data):
        r = rect.contents
        result.append(Display(handle, (r.left, r.top, r.right - r.left, r.bottom - r.top)))
        return True

    user.EnumDisplayMonitors(None, None, visit, 0)
    return sorted(result, key=lambda screen: screen.bounds)


def window_at(x, y):
    """Stop at the front surface, even if it is ineligible. Never click through."""
    hit = None

    @c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    def visit(hwnd, data):
        nonlocal hit
        if not user.IsWindowVisible(hwnd) or user.IsIconic(hwnd):
            return True
        pid = w.DWORD()
        user.GetWindowThreadProcessId(hwnd, c.byref(pid))
        if pid.value == os.getpid():
            return True
        rect = w.RECT()
        if dwm.DwmGetWindowAttribute(hwnd, 9, c.byref(rect), c.sizeof(rect)):
            return True
        if not (rect.left <= x < rect.right and rect.top <= y < rect.bottom):
            return True
        cloaked = w.DWORD()
        if not dwm.DwmGetWindowAttribute(hwnd, 14, c.byref(cloaked), 4) and cloaked.value:
            return True
        source = Window.read(hwnd)
        if source:
            hit = source, (rect.left, rect.top, rect.right-rect.left, rect.bottom-rect.top)
        return False

    user.EnumWindows(visit, 0)
    return hit


class Toolbar(QWidget):
    def __init__(self, layer):
        super().__init__(layer)
        self.picker = layer.picker
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setStyleSheet("""
            QPushButton {
                font: 600 13px 'Segoe UI';
                color: #9ca5b5;
                background: transparent;
                border: 1px solid transparent;
                border-radius: 9px;
                height: 32px;
                padding: 0 10px;
            }
            QPushButton:hover {
                background: rgba(255, 255, 255, 0.07);
                color: #eef2f8;
            }
            QFrame#windowGroup {
                background: transparent;
                border: 1px solid transparent;
                border-radius: 9px;
            }
            QFrame#windowGroup[active="true"] {
                background: #303642;
                border: 1px solid rgba(255, 255, 255, 0.11);
            }
            QPushButton#window, QPushButton#down {
                border: none;
                background: transparent;
                height: 30px;
                padding: 0;
            }
            QPushButton#window {
                border-radius: 8px;
                border-top-right-radius: 0;
                border-bottom-right-radius: 0;
                padding: 0 7px 0 9px;
            }
            QPushButton#down {
                border-radius: 8px;
                border-top-left-radius: 0;
                border-bottom-left-radius: 0;
            }
            QPushButton#window:checked, QPushButton#down:checked {
                color: #f4f7fc;
            }
            QPushButton#window:hover, QPushButton#down:hover {
                background: rgba(255, 255, 255, 0.08);
            }
            QFrame#splitLine {
                background: transparent;
            }
            QFrame#splitLine[active="true"] {
                background: rgba(255, 255, 255, 0.11);
            }
            QPushButton#screen {
                padding: 0 10px;
            }
            QPushButton#screen:checked {
                background: #303642;
                border: 1px solid rgba(255, 255, 255, 0.11);
                color: #f4f7fc;
            }
            QPushButton#screen:checked:hover {
                background: #373e4c;
            }
            QFrame#divider {
                background: rgba(255, 255, 255, 0.09);
            }
            QLabel#mic {
                background: transparent;
            }
            QPushButton#system {
                padding: 0;
                background: rgba(255, 255, 255, 0.03);
                border: 1px solid rgba(255, 255, 255, 0.07);
            }
            QPushButton#system:hover {
                background: rgba(255, 255, 255, 0.09);
                border: 1px solid rgba(255, 255, 255, 0.17);
            }
            QPushButton#system:checked {
                background: #223a34;
                border: 1px solid #376458;
            }
            QPushButton#system:checked:hover {
                background: #29463f;
                border: 1px solid #4e8c7b;
            }
            QPushButton#close {
                padding: 0;
                border: none;
            }
            QPushButton#close:hover {
                background: rgba(255, 255, 255, 0.08);
            }
        """)
        box = QHBoxLayout(self)
        box.setContentsMargins(16, 16, 16, 16)
        box.setSpacing(0)

        def make_button(name, text, width, height, icon_px, tip, action, parent=self):
            b = QPushButton(glyph(name), text, parent)
            b.setObjectName(name)
            b.setFixedSize(width, height)
            b.setIconSize(QSize(icon_px, icon_px))
            b.setToolTip(tip)
            b.setAccessibleName(tip)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda: action())
            return b

        def divider():
            line = QFrame(self)
            line.setObjectName("divider")
            line.setFixedSize(1, 14)
            return line

        self.window_group = QFrame(self)
        self.window_group.setObjectName("windowGroup")
        self.window_group.setFixedHeight(32)
        group_layout = QHBoxLayout(self.window_group)
        group_layout.setContentsMargins(0, 0, 0, 0)
        group_layout.setSpacing(0)

        self.window_button = make_button(
            "window", " Window", 88, 30, 15, "Click a window to record",
            lambda: self.picker.set_mode(False), self.window_group,
        )
        self.window_button.setAccessibleName("Window")
        self.split_line = QFrame(self.window_group)
        self.split_line.setObjectName("splitLine")
        self.split_line.setFixedSize(1, 14)
        self.down = make_button(
            "down", "", 24, 30, 12, "Choose another open window",
            self.show_list, self.window_group,
        )
        self.down.setAccessibleName("Choose another open window")
        group_layout.addWidget(self.window_button)
        group_layout.addWidget(self.split_line, 0, Qt.AlignmentFlag.AlignVCenter)
        group_layout.addWidget(self.down)
        box.addWidget(self.window_group)

        box.addSpacing(4)
        self.screen_button = make_button(
            "screen", " Screen", 86, 32, 15, "Choose an entire display",
            lambda: self.picker.set_mode(True),
        )
        self.screen_button.setAccessibleName("Screen")
        box.addWidget(self.screen_button)

        for b in (self.window_button, self.down, self.screen_button):
            b.setCheckable(True)

        box.addSpacing(8)
        box.addWidget(divider(), 0, Qt.AlignmentFlag.AlignVCenter)
        box.addSpacing(7)

        self.mic_indicator = QLabel(self)
        self.mic_indicator.setObjectName("mic")
        self.mic_indicator.setFixedSize(24, 32)
        self.mic_indicator.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.mic_indicator.setPixmap(glyph("mic", "#82dfc0").pixmap(QSize(15, 15), layer.devicePixelRatioF()))
        self.mic_indicator.setToolTip("Microphone on · Included in this recording")
        self.mic_indicator.setAccessibleName("Microphone on")
        box.addWidget(self.mic_indicator)

        box.addSpacing(5)
        self.audio_button = make_button(
            "speaker", "", 34, 32, 16, "",
            lambda: self.picker.set_audio(self.audio_button.isChecked()),
        )
        self.audio_button.setObjectName("system")
        self.audio_button.setCheckable(True)
        box.addWidget(self.audio_button)
        self.audio(self.picker.system_audio)

        box.addSpacing(8)
        box.addWidget(divider(), 0, Qt.AlignmentFlag.AlignVCenter)
        box.addSpacing(6)

        self.close_button = make_button("close", "", 30, 32, 13, "Cancel (Esc)", self.picker.reject)
        self.close_button.setIcon(glyph("close", "#9ca5b5"))
        box.addWidget(self.close_button)

        self.mode(False)
        self.adjustSize()
        self.move((layer.width() - self.width()) // 2, 14)

    def audio(self, enabled):
        self.audio_button.setChecked(enabled)
        self.audio_button.setIcon(glyph("speaker" if enabled else "muted", "#84ecd0" if enabled else "#8b94a5"))
        self.audio_button.setText("")
        if enabled:
            self.audio_button.setToolTip(
                "System audio on · Click to mute for this recording\n"
                "Records all apps on the default Windows output. Resets to on next time."
            )
            self.audio_button.setAccessibleName("System audio on · All apps on the default Windows output")
        else:
            self.audio_button.setToolTip(
                "System audio off · Click to turn on\n"
                "Microphone only for this recording. Resets to on next time."
            )
            self.audio_button.setAccessibleName("System audio off · Microphone only for this recording")

    def mode(self, screen):
        window_active = not screen
        self.window_button.setChecked(window_active)
        self.down.setChecked(window_active)
        self.screen_button.setChecked(screen)
        self.window_button.setIcon(glyph("window", "#7fe8c8" if window_active else "#9ca5b5"))
        self.down.setIcon(glyph("down", "#cdd5e2" if window_active else "#8790a0"))
        self.screen_button.setIcon(glyph("screen", "#ffcb83" if screen else "#9ca5b5"))
        for widget in (self.window_group, self.split_line):
            widget.setProperty("active", window_active)
            widget.style().unpolish(widget)
            widget.style().polish(widget)

    def show_list(self):
        self.picker.set_mode(False)
        menu = QMenu(self)
        menu.setStyleSheet("""
            QMenu {background:#20232b; color:#f4f6fc; padding:6px; border:1px solid #474c58;
                   font: 14px 'Segoe UI'}
            QMenu::item {padding:9px 16px; border-radius:6px}
            QMenu::item:selected {background:#39434e}
        """)
        for source in windows():
            label = menu.fontMetrics().elidedText(source.title, Qt.TextElideMode.ElideMiddle, 440)
            action = menu.addAction(glyph("window"), label.replace("&", "&&"))
            action.triggered.connect(lambda checked=False, target=source: self.picker.select(target))
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(self.window_group.mapToGlobal(QPoint(0, self.window_group.height() + 8)))

    def paintEvent(self, event):
        p = QPainter(self)
        surface(p, QRectF(self.rect()).adjusted(10, 10, -10, -10), 15)
        p.end()


class Layer(QWidget):
    """One native window per display keeps mixed DPI coordinates unambiguous."""

    def __init__(self, picker, screen):
        flags = Qt.WindowType
        super().__init__(None, flags.FramelessWindowHint | flags.Tool | flags.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setScreen(screen)
        self.setGeometry(screen.geometry())
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.picker = picker
        self.toolbar = Toolbar(self)
        user.SetWindowDisplayAffinity(w.HWND(int(self.winId())), 0x11)
        self.pressed = None

    def hit(self, point):
        # Qt monitor origins and DWM bounds are physical on Windows. Local
        # widget coordinates use device-independent pixels.
        scale = self.devicePixelRatioF()
        origin = self.screen().geometry().topLeft()
        x = origin.x() + round(point.x()*scale)
        y = origin.y() + round(point.y()*scale)
        if self.picker.screen_mode:
            for display in self.picker.monitors:
                if QRect(*display.bounds).contains(x, y):
                    return display, display.bounds
            return None
        return window_at(x, y)

    def mouseMoveEvent(self, event):
        self.picker.highlight(self.hit(event.position()))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton:
            self.picker.reject()
        elif event.button() == Qt.MouseButton.LeftButton:
            self.pressed = None
            if self.toolbar.geometry().contains(event.position().toPoint()):
                return
            hit = self.hit(event.position())
            self.pressed = hit if hit and hit == self.picker.target else None
            self.picker.highlight(hit)

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        pressed, self.pressed = self.pressed, None
        if self.toolbar.geometry().contains(event.position().toPoint()):
            return
        hit = self.hit(event.position())
        if hit and pressed == hit == self.picker.target:
            self.picker.select(hit[0])
        else:
            self.picker.highlight(hit)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.picker.reject()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event):
        self.picker.reject()
        event.accept()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor(7, 11, 20, 108))
        target = self.picker.target
        label = "Click a window to record"
        color = QColor("#73f4cd")
        if target:
            source, (x, y, width, height) = target
            origin = self.screen().geometry().topLeft()
            scale = self.devicePixelRatioF()
            rect = QRectF((x-origin.x())/scale, (y-origin.y())/scale, width/scale, height/scale)
            # Even the clear part must receive the click on layered Windows widgets.
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
            p.fillRect(rect, QColor(0, 0, 0, 3))
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            p.setPen(QPen(QColor(0, 0, 0, 80), 5))
            p.drawRoundedRect(rect.adjusted(2, 2, -2, -2), 8, 8)
            p.setPen(QPen(color if isinstance(source, Window) else QColor("#ffbf64"), 3))
            p.drawRoundedRect(rect.adjusted(2, 2, -2, -2), 8, 8)
            if isinstance(source, Window):
                p.setFont(font(13))
                label = "Click to record   ·   " + p.fontMetrics().elidedText(
                    source.title, Qt.TextElideMode.ElideMiddle, min(360, self.width()-190))
        if self.picker.screen_mode:
            label = "Click to record this entire screen, including notifications"
            if self.picker.demo:
                label = "Demo  ·  Entire screen, including recording bar and notifications"
            color = QColor("#ffcb83")
        elif self.picker.demo:
            label = "Demo  ·  Recording bar included  ·  " + label
        if self.picker.error:
            label = "Window changed. Point at it again."
        p.setFont(font(13, True))
        width = p.fontMetrics().horizontalAdvance(label) + 32
        badge = QRectF((self.width()-width)/2, 76, width, 30)
        surface(p, badge, 15)
        p.setPen(color)
        p.drawText(badge, Qt.AlignmentFlag.AlignCenter, label)
        p.end()


class Picker(QObject):
    finished = Signal(bool)

    def __init__(self, demo=False):
        super().__init__()
        self.demo = demo
        self.system_audio = True
        self.item = self.target = self.source = None
        self.screen_mode = self.error = self.done = False
        self.monitors = displays()
        self.layers = [Layer(self, screen) for screen in QApplication.screens()]

    def show(self):
        for layer in self.layers:
            layer.show()
            layer.raise_()
        self.refresh()

    def activate(self):
        if not self.done and not QApplication.activePopupWidget():
            active = next((w for w in self.layers if w.geometry().contains(QCursor.pos())), self.layers[0])
            active.activateWindow()

    def refresh(self):
        for layer in self.layers:
            point = layer.mapFromGlobal(QCursor.pos())
            if layer.rect().contains(point):
                self.highlight(layer.hit(point))
                return

    def set_audio(self, enabled):
        self.system_audio = enabled
        for layer in self.layers:
            layer.toolbar.audio(enabled)
            layer.pressed = None

    def set_mode(self, screen):
        self.screen_mode = screen
        self.error = False
        for layer in self.layers:
            layer.toolbar.mode(screen)
            layer.pressed = None
            layer.update()
        self.refresh()

    def highlight(self, hit):
        if self.target != hit or self.error:
            self.target, self.error = hit, False
            for layer in self.layers:
                layer.update()

    def select(self, source):
        if self.done or self.screen_mode != isinstance(source, Display):
            return
        try:
            self.item = source.choose()
            self.source = source
        except (OSError, RuntimeError):
            self.error = True
            for layer in self.layers:
                layer.update()
            return
        self.finish(True)

    def reject(self):
        self.finish(False)

    def finish(self, accepted):
        if self.done:
            return
        self.done = True
        for layer in self.layers:
            layer.hide()
            layer.deleteLater()
        self.layers.clear()
        self.finished.emit(accepted)
