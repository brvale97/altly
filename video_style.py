"""Small vector controls shared by the picker and recording strip."""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPixmap


def surface(p, rect, radius):
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    for i in range(10, 0, -1):
        p.setBrush(QColor(0, 0, 0, 2 + (10 - i) * 2))
        p.drawRoundedRect(rect.adjusted(-i*.8, -i*.45, i*.8, i), radius+i, radius+i)
    p.setBrush(QColor(29, 31, 37, 253))
    p.setPen(QColor(255, 255, 255, 50))
    p.drawRoundedRect(rect, radius, radius)


def font(px, bold=False):
    f = QFont("Segoe UI")
    f.setPixelSize(px)
    if bold:
        f.setWeight(QFont.Weight.DemiBold)
    return f


def glyph(name, color="#f4f6fb"):
    pix = QPixmap(72, 72)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.scale(3, 3)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(QColor(color), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    if name == "window":
        p.drawRoundedRect(QRectF(2, 4, 20, 16), 3, 3)
        p.drawLine(2, 9, 22, 9)
        p.drawPoint(QPointF(5.5, 6.5))
    elif name == "screen":
        p.drawRoundedRect(QRectF(2, 3, 20, 14), 2.5, 2.5)
        p.drawLine(12, 17, 12, 21)
        p.drawLine(8, 21, 16, 21)
    elif name in ("speaker", "muted"):
        p.drawPolygon([QPointF(x, y) for x, y in [(3, 9), (7, 9), (12, 5), (12, 19), (7, 15), (3, 15)]])
        if name == "speaker":
            for radius in (4.5, 8.5):
                p.drawArc(QRectF(12-radius, 12-radius, 2*radius, 2*radius), -45*16, 90*16)
        else:
            p.drawLine(QPointF(16, 9.5), QPointF(21, 14.5))
            p.drawLine(QPointF(16, 14.5), QPointF(21, 9.5))
    elif name in ("mic", "mic-off"):
        p.drawRoundedRect(QRectF(9, 2, 6, 12), 3, 3)
        p.drawArc(QRectF(5, 3, 14, 15), 180*16, 180*16)
        p.drawLine(12, 18, 12, 22)
        if name == "mic-off":
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
            p.setPen(QPen(QColor(color), 4.5))
            p.drawLine(3, 3, 21, 21)
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            p.setPen(pen)
            p.drawLine(3, 3, 21, 21)
    elif name == "stop":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(color))
        p.drawRoundedRect(QRectF(5, 5, 14, 14), 3, 3)
    elif name == "trash":
        p.drawLine(3, 6, 21, 6)
        p.drawLine(9, 3, 15, 3)
        p.drawPolyline([QPointF(x, y) for x, y in [(5, 6), (6.5, 21), (17.5, 21), (19, 6)]])
        for x in (10, 14):
            p.drawLine(x, 10, x, 17)
    elif name == "down":
        p.drawLine(6, 9, 12, 15)
        p.drawLine(12, 15, 18, 9)
    elif name == "close":
        p.drawLine(6, 6, 18, 18)
        p.drawLine(18, 6, 6, 18)
    p.end()
    return QIcon(pix)


def dock_side(area, pos, center):
    """Collapse on edge contact or when the strip has been dragged mostly outside."""
    distances = (
        (min(pos.x(), center.x()) - area.left(), "left"),
        (area.right() - max(pos.x(), center.x()), "right"),
        (min(pos.y(), center.y()) - area.top(), "top"),
        (area.bottom() - max(pos.y(), center.y()), "bottom"),
    )
    distance, side = min(distances)
    return side if distance <= 8 else None
