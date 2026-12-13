"""Non-activating recording controls. The edge tab always remains reachable."""
import ctypes
from ctypes import wintypes
from PySide6.QtCore import QPoint, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QImage, QPainter
from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from video_style import dock_side, font, glyph, surface


class RecordingStrip(QWidget):
    stop = Signal()
    cancel = Signal()
    expanded = QSize(258, 68)

    def __init__(self):
        flags = Qt.WindowType
        super().__init__(None, flags.Tool | flags.FramelessWindowHint | flags.WindowStaysOnTopHint |
                         flags.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowTitle("Groq Insert Dictation · Recording")
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.stop_button = self.control(161, "stop", "Stop and save", self.stop)
        self.cancel_button = self.control(201, "trash", "Cancel and discard", self.cancel)
        self.grab_offset = self.dock = None
        self.levels = [0.] * 9
        self.stamp = ""

    def exclude_from_capture(self):
        # Even in demo mode, the native window must never appear a second time.
        return bool(ctypes.windll.user32.SetWindowDisplayAffinity(
            ctypes.c_void_p(int(self.winId())), 0x11))

    def overlay(self, source):
        """Render only our own widget on the GUI thread. Never sample desktop pixels."""
        import numpy as np
        rect = wintypes.RECT()
        if hasattr(source, "bounds"):
            left, top = source.bounds[:2]
        elif ctypes.windll.dwmapi.DwmGetWindowAttribute(
                wintypes.HWND(source.handle), 9, ctypes.byref(rect), ctypes.sizeof(rect)) == 0:
            left, top = rect.left, rect.top
        else:
            left, top = 0, 0
        ctypes.windll.user32.GetWindowRect(wintypes.HWND(int(self.winId())), ctypes.byref(rect))
        image = self.grab().toImage().convertToFormat(QImage.Format.Format_ARGB32)
        bgra = np.frombuffer(image.constBits(), dtype=np.uint8).reshape(image.height(), image.width(), 4)
        return rect.left-left, rect.top-top, bgra.copy()

    def control(self, x, name, tip, signal):
        button = QPushButton(glyph(name), "", self)
        button.setIconSize(QSize(21, 21))
        button.setGeometry(x, 17, 34, 34)
        button.setToolTip(tip)
        button.setAccessibleName(tip)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setStyleSheet("""
            QPushButton {border:none; border-radius:17px; background:transparent}
            QPushButton:hover {background:#494d58}
        """ + ("""
            QPushButton {background:#e03b50}
            QPushButton:hover {background:#fc5164}
        """ if name == "stop" else ""))
        button.clicked.connect(lambda: signal.emit())
        return button

    def begin(self):
        self.stamp = "Starting"
        self.levels = [0.] * 9
        area = (QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()).availableGeometry()
        self.place(area, QPoint(area.center().x(), area.bottom()-50))
        if not self.exclude_from_capture():
            return False
        self.show()
        self.raise_()
        return True

    def update_level(self, elapsed, level):
        self.stamp = f"{elapsed//60:02}:{elapsed%60:02}"
        self.levels = self.levels[1:] + [min(1., level**.5 * 1.8)]
        self.update()

    def place(self, area, center, edge=None):
        self.dock = edge
        self.grab_offset = None
        self.stop_button.setVisible(not edge)
        self.cancel_button.setVisible(not edge)
        self.setToolTip("Show recording controls" if edge else "Drag to move, or to an edge to tuck away")
        if edge:
            self.setFixedSize(QSize(18, 54) if edge in ("left", "right") else QSize(54, 18))
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.setFixedSize(self.expanded)
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        right = area.right()-self.width()+1
        bottom = area.bottom()-self.height()+1
        x = min(right, max(area.left(), center.x()-self.width()//2))
        y = min(bottom, max(area.top(), center.y()-self.height()//2))
        self.move({"left": area.left(), "right": right}.get(edge, x),
                  {"top": area.top(), "bottom": bottom}.get(edge, y))
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.grab_offset = event.globalPosition().toPoint() - self.pos()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self.grab_offset is not None and not self.dock and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self.grab_offset)

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or self.grab_offset is None:
            return
        pos = event.globalPosition().toPoint()
        area = (QApplication.screenAt(pos) or self.screen()).availableGeometry()
        center = self.geometry().center()
        self.place(area, center, None if self.dock else dock_side(area, pos, center))

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.dock:
            p.setPen(QColor("#812b39"))
            p.setBrush(QColor("#e73750"))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 8, 8)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("white"))
            p.drawEllipse(QPointF(self.width()/2, self.height()/2), 3.5, 3.5)
            p.end()
            return
        surface(p, QRectF(10, 10, self.width()-20, 48), 24)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#959aa7"))
        for x in (27, 32):
            for y in (29, 34, 39):
                p.drawEllipse(QPointF(x, y), 1.25, 1.25)
        p.setBrush(QColor("#fa566b"))
        p.drawEllipse(QPointF(50, 34), 4.5, 4.5)
        p.setFont(font(14 if self.stamp == "Starting" else 16, True))
        p.setPen(QColor("white"))
        p.drawText(QRectF(61, 10, 60, 48), Qt.AlignmentFlag.AlignVCenter, self.stamp)
        p.setPen(Qt.PenStyle.NoPen)
        for i, level in enumerate(self.levels):
            h = max(3, level * 22)
            p.setBrush(QColor("#8ce7cd" if level > .03 else "#838996"))
            p.drawRoundedRect(QRectF(118+i*4, 34-h/2, 2.5, h), 1.25, 1.25)
        p.end()
