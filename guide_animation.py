"""Small, self-contained illustrations. No input, capture or clipboard APIs."""
from math import cos, exp, pi, sin

from PySide6.QtCore import QPointF, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

INK = "#242039"
PURPLE = "#6b4bea"
GOLD = "#ffca55"
MINT = "#48d8b2"
RED = "#fa5362"
WHITE = "#ffffff"


def ease(t, start, end):
    x = max(0., min(1., (t - start) / (end - start)))
    return x*x*(3-2*x)


def pop(t, start):
    x = max(0., t - start)
    return 1 - exp(-8*x) * cos(13*x)


def pen(color, width):
    if not color:
        return Qt.PenStyle.NoPen
    return QPen(QColor(color), width, Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)


class Canvas(QPainter):
    def box(self, x, y, w, h, r, color, outline=None, stroke=2):
        self.setPen(pen(outline, stroke))
        self.setBrush(QColor(color))
        self.drawRoundedRect(QRectF(x, y, w, h), r, r)

    def dot(self, x, y, r, color, outline=None):
        self.setPen(pen(outline, 2))
        self.setBrush(QColor(color))
        self.drawEllipse(QPointF(x, y), r, r)

    def line(self, x, y, a, b, color=INK, width=3):
        self.setPen(pen(color, width))
        self.drawLine(QPointF(x, y), QPointF(a, b))

    def shape(self, points, color, outline=None):
        self.setPen(pen(outline, 2))
        self.setBrush(QColor(color))
        self.drawPolygon(QPolygonF([QPointF(x, y) for x, y in points]))

    def caption(self, x, y, w, h, text, size, color=INK):
        font = QFont("Segoe UI")
        font.setPixelSize(size)
        font.setWeight(QFont.Weight.Bold)
        self.setFont(font)
        self.setPen(QColor(color))
        self.drawText(QRectF(x, y, w, h), Qt.AlignmentFlag.AlignCenter, text)

    def star(self, x, y, r, color):
        self.shape([(x + cos(i*pi/4)*r*(.34 if i%2 else 1),
                     y + sin(i*pi/4)*r*(.34 if i%2 else 1)) for i in range(8)], color)

    def cursor(self, x, y, click):
        self.save()
        self.translate(x, y)
        if 0 < click < .5:
            self.setBrush(Qt.BrushStyle.NoBrush)
            self.setPen(pen(WHITE, 3*(1-click*2)))
            self.drawEllipse(QPointF(), 9+42*click, 9+42*click)
        scale = 1 - .22*(ease(click, -.12, 0) - ease(click, 0, .18))
        self.scale(scale, scale)
        self.shape([(0, 0), (3, 27), (10, 20), (17, 32), (23, 28), (16, 17), (26, 15)], WHITE, INK)
        self.restore()

    def keys(self, keys, t):
        parts = keys.split(" + ")
        widths = [max(41, 12*len(k)+18) for k in parts]
        total = sum(widths) + 23*(len(parts)-1)
        self.save()
        self.translate(196, 159)
        scale = min(1, 320/total)
        self.scale(scale, scale)
        x = -total/2
        for i, (part, width) in enumerate(zip(parts, widths)):
            phase = t - i*.085
            down = 5*(ease(phase, .18, .34) - ease(phase, .58, .77))
            self.box(x, -12, width, 34, 8, INK)
            self.box(x, -17+down, width, 34, 8, GOLD if down > 3 else WHITE, INK)
            self.caption(x, -17+down, width, 33, part, 17)
            x += width
            if i < len(parts)-1:
                self.caption(x, -16, 23, 32, "+", 18)
                x += 23
        self.restore()

    def microphone(self, t):
        active = ease(t, .5, .82)
        self.box(157, 118, 78, 8, 4, "#c8bbfa")
        for side in (-1, 1):
            for i in range(9):
                height = 4 + active*(7+36*sin(.73*i+4*t+side)**2)*(1-i*.065)
                x = 196+side*(52+9*i)
                self.box(x-2.5, 65-height/2, 5, height, 2.5, PURPLE)
        self.save()
        self.translate(196, 67 - 5*sin(t*5)*active)
        self.rotate(-7 + 11*sin(t*4)*active)
        self.line(0, 28, 0, 48, INK, 5)
        self.line(-15, 48, 15, 48, INK, 5)
        self.box(-28, -41, 56, 71, 27, GOLD, INK, 2.5)
        for y in (-25, -19):
            self.line(-6, y, 6, y, "#b57527", 2.5)
        blink = max(.13, 1-abs(sin(t*2.7))**110)
        for side in (-1, 1):
            self.box(side*11-2.5, -4*blink, 5, 9*blink, 2.5, INK)
            self.box(side*18-4, 6, 8, 4, 2, "#f58a51")
        self.setPen(pen(INK, 2.5))
        self.setBrush(Qt.BrushStyle.NoBrush)
        self.drawArc(QRectF(-5, 2, 10, 10), 195*16, 150*16)
        self.setPen(pen(INK, 4))
        self.drawArc(QRectF(-36, -34, 72, 72), 180*16, 180*16)
        self.restore()
        self.star(112, 31, 8*pop(t, .6), WHITE)
        self.star(273, 100, 11*pop(t, .75), PURPLE)

    def window(self, t):
        select = ease(t, 1.65, 1.82)
        self.box(171, 37, 145, 92, 12, "#90d8cc", INK)
        for y in (58, 71, 84):
            self.line(267, y, 300, y, WHITE, 4)
        self.save()
        self.translate(165, 72)
        scale = 1+.06*(pop(t, 1.66)-select)
        self.scale(scale, scale)
        self.box(-88, -48, 176, 102, 12, INK)
        self.box(-88, -52, 176, 102, 12, WHITE, INK)
        for i, color in enumerate((RED, GOLD, MINT)):
            self.dot(-74+i*10, -41, 3, color)
        self.box(-80, -31, 160, 73, 6, "#dcd5ff")
        self.dot(47, -10, 13, GOLD)
        self.shape([(-80, 31), (-36, -13), (14, 42), (-80, 42)], PURPLE)
        self.shape([(-30, 42), (14, 0), (56, 42)], "#9981fd")
        self.shape([(8, 42), (56, 13), (80, 32), (80, 42)], "#4b36ad")
        if t > 1:
            self.setBrush(Qt.BrushStyle.NoBrush)
            self.setPen(pen("#008b73", 3))
            self.drawRoundedRect(QRectF(-94, -58, 188, 118), 16, 16)
        self.restore()
        if select:
            self.save()
            self.translate(269, 109)
            size = pop(t, 1.65)
            self.scale(size, size)
            self.box(-37, -14, 74, 28, 14, INK)
            self.dot(-22, 0, 5, RED)
            self.caption(-12, -14, 43, 27, "0:0"+str(int(t-1.65)), 13, WHITE)
            self.restore()
        move = ease(t, .52, 1.52)
        self.cursor(317 - 112*move, 129-56*move, t-1.65)
        self.star(53, 67, 9*pop(t, 1.68), "#12ad8b")

    def draft(self, t, video):
        stop = ease(t, 1.15, 1.55)
        land = ease(t, 1.37, 2.35)
        self.box(60, 98, 272, 76, 17, INK)
        self.box(60, 94, 272, 76, 17, WHITE, INK)
        self.line(81, 151, 94, 151)
        self.line(87.5, 144.5, 87.5, 157.5)
        self.line(107, 151, 172, 151, "#e1dee9", 5)
        self.save()
        self.setOpacity(1-stop)
        self.box(120, 26, 152, 42, 21, INK)
        self.dot(139, 47, 4, RED)
        self.caption(147, 26, 42, 41, "0:08", 14, WHITE)
        for i in range(7):
            h = 4+14*sin(i*.82+t*6)**2
            self.line(196+i*4, 47-h/2, 196+i*4, 47+h/2, MINT, 2.5)
        self.dot(250, 47, 14, RED)
        self.box(245, 42, 10, 10, 2, WHITE)
        approach = ease(t, .1, .95)
        self.cursor(306-55*approach, 80-31*approach, t-1.05)
        self.restore()
        if t > 1.26:
            self.save()
            self.translate(196-53*land, 47+75*land-18*sin(pi*land))
            self.rotate(-9*sin(pi*land))
            size = pop(t, 1.26)
            self.scale(size, size)
            self.box(-65, -16, 130, 32, 9, "#eeeaff")
            self.box(-59, -11, 24, 22, 6, PURPLE)
            if video:
                self.shape([(-50, -6), (-50, 6), (-41, 0)], WHITE)
            else:
                for i, h in enumerate((4, 10, 6)):
                    self.line(-51+4*i, -h/2, -51+4*i, h/2, WHITE, 2)
            self.caption(-31, -15, 93, 30, "Screen.mp4" if video else "Voice.wav", 13)
            self.restore()
        if t > 2.23:
            self.save()
            self.translate(294, 123)
            size = pop(t, 2.23)
            self.scale(size, size)
            self.dot(0, 0, 16, MINT, INK)
            self.line(-7, 0, -2, 5)
            self.line(-2, 5, 7, -5)
            self.restore()
            for x, y, r, color in ((77, 62, 10, PURPLE), (279, 49, 13, "#ed9641"), (235, 70, 7, WHITE)):
                self.star(x, y, r*pop(t, 2.32), color)


class Scene(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.setFixedSize(392, 196)
        self.motion = QVariantAnimation(self)
        self.motion.setDuration(4000)
        self.motion.setStartValue(0.)
        self.motion.setEndValue(4.)
        self.motion.valueChanged.connect(lambda _: self.update())
        self.page = 0
        self.keys = ""
        self.video = True

    def paintEvent(self, event):
        p = Canvas(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        t = self.motion.currentValue()
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), 18, 18)
        p.setClipPath(path)
        p.fillRect(self.rect(), QColor(("#e8e1ff", "#d3f6eb", "#ffe9d0")[self.page]))
        for x in range(14, self.width(), 16):
            for y in range(10, self.height(), 16):
                p.dot(x, y, .9, "#1c483966")
        if self.page == 0:
            p.microphone(t)
        elif self.page == 1:
            p.window(t)
        else:
            p.draft(t, self.video)
        if self.keys:
            p.keys(self.keys, t)
        p.end()
