"""
icons.py - hand-drawn V2 icon set.

Icons are rendered with QPainter into pixmaps (supersampled 96px, logical
size 48) so they stay crisp at any button size and need no asset files -
which also means the PyInstaller exe needs nothing extra bundled.
Drawing space is [-24, 24] in both axes (y down, Qt convention).
"""
from __future__ import annotations

import math

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QBrush, QColor, QFont, QIcon, QPainter, QPen, QPixmap, QPolygonF

INK = QColor(222, 234, 250)
INK_DIM = QColor(150, 170, 200)


def _pen(width: float = 3.2, color: QColor = INK) -> QPen:
    pen = QPen(color)
    pen.setWidthF(width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return pen


def _poly(points) -> QPolygonF:
    return QPolygonF([QPointF(x, y) for x, y in points])


def _circle(p: QPainter, r: float, cx: float = 0.0, cy: float = 0.0, filled: bool = False) -> None:
    if filled:
        p.setBrush(QBrush(INK))
    p.drawEllipse(QRectF(cx - r, cy - r, 2 * r, 2 * r))
    p.setBrush(QBrush(Qt.BrushStyle.NoBrush))


def _circular_arrow(p: QPainter, flip: bool = False) -> None:
    if flip:
        p.save()
        p.scale(-1, 1)
    p.setPen(_pen(3.4))
    p.drawArc(QRectF(-13, -13, 26, 26), 35 * 16, 290 * 16)
    # arrowhead at the arc end (angle 325 deg in Qt's clockwise-from-3-o'clock)
    ex = 13 * math.cos(math.radians(325))
    ey = 13 * math.sin(math.radians(325))
    p.setBrush(QBrush(INK))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawPolygon(_poly([(ex + 7, ey - 6), (ex - 1, ey + 7), (ex - 8, ey - 3)]))
    p.setBrush(QBrush(Qt.BrushStyle.NoBrush))
    if flip:
        p.restore()


# ------------------------------------------------------------------- drawers
def _d_play(p): p.setBrush(QBrush(INK)); p.drawPolygon(_poly([(-9, -15), (16, 0), (-9, 15)]))


def _d_pause(p):
    p.setBrush(QBrush(INK))
    p.drawRoundedRect(QRectF(-14, -15, 9, 30), 3, 3)
    p.drawRoundedRect(QRectF(5, -15, 9, 30), 3, 3)


def _d_step(p):
    p.setBrush(QBrush(INK))
    p.drawPolygon(_poly([(-16, -13), (1, 0), (-16, 13)]))
    p.drawRoundedRect(QRectF(7, -14, 7, 28), 2, 2)


def _d_reset(p): _circular_arrow(p, flip=False)


def _d_undo(p): _circular_arrow(p, flip=True)


def _d_select(p):
    p.setBrush(QBrush(INK));
    p.setPen(_pen(2.4))
    p.drawPolygon(_poly([(-11, -17), (13, 4), (2, 6), (6, 17), (-2, 18), (-6, 7), (-13, 14)]))


def _d_move(p):
    p.setPen(_pen(3.2))
    p.drawLine(QPointF(-16, 0), QPointF(16, 0))
    p.drawLine(QPointF(0, -16), QPointF(0, 16))
    for tip, dx, dy in (((16, 0), -6, -5), ((16, 0), -6, 5)):
        p.drawLine(QPointF(*tip), QPointF(tip[0] + dx, tip[1] + dy))
    for tip, dx, dy in (((-16, 0), 6, -5), ((-16, 0), 6, 5), ((0, -16), -5, 6), ((0, -16), 5, 6), ((0, 16), -5, -6),
                        ((0, 16), 5, -6)):
        p.drawLine(QPointF(*tip), QPointF(tip[0] + dx, tip[1] + dy))


def _d_rotate(p): _circular_arrow(p, flip=True)


def _d_scale(p):
    p.setPen(_pen(3.2))
    for sx in (-1, 1):
        for sy in (-1, 1):
            p.drawPolyline(_poly([(sx * 7, sy * 16), (sx * 16, sy * 16), (sx * 16, sy * 7)]))
    _circle(p, 3.2, filled=True)


def _d_sphere(p):
    p.setPen(_pen(3.2));
    _circle(p, 15)
    p.setPen(_pen(2.6, INK_DIM))
    p.drawArc(QRectF(-11, -13, 13, 10), 120 * 16, 110 * 16)


def _d_box(p): _cube(p)


def _cube(p):
    p.setPen(_pen(3.0))
    p.drawPolygon(_poly([(0, -17), (15, -8), (15, 8), (0, 17), (-15, 8), (-15, -8)]))
    p.setPen(_pen(2.4))
    p.drawLine(QPointF(0, 0), QPointF(0, -17))
    p.drawLine(QPointF(0, 0), QPointF(-15, 8))
    p.drawLine(QPointF(0, 0), QPointF(15, 8))


def _d_capsule(p):
    p.setPen(_pen(3.2))
    p.drawRoundedRect(QRectF(-10, -18, 20, 36), 10, 10)
    p.setPen(_pen(2.4, INK_DIM))
    p.drawLine(QPointF(-10, 0), QPointF(10, 0))


def _d_kick(p):
    p.setBrush(QBrush(INK));
    p.setPen(Qt.PenStyle.NoPen)
    p.drawPolygon(_poly([(-3, -18), (13, -18), (3, -2), (13, -2), (-8, 18), (-2, 2), (-13, 2)]))


def _d_duplicate(p):
    p.setPen(_pen(3.0))
    p.drawRoundedRect(QRectF(-16, -16, 20, 20), 3, 3)
    p.setBrush(QBrush(QColor(24, 32, 48)))
    p.drawRoundedRect(QRectF(-4, -4, 20, 20), 3, 3)
    p.setBrush(QBrush(Qt.BrushStyle.NoBrush))


def _d_trash(p):
    p.setPen(_pen(3.0))
    p.drawLine(QPointF(-15, -10), QPointF(15, -10))
    p.drawLine(QPointF(-6, -10), QPointF(-6, -16))
    p.drawLine(QPointF(6, -10), QPointF(6, -16))
    p.drawLine(QPointF(-6, -16), QPointF(6, -16))
    p.drawPolyline(_poly([(-12, -6), (12, -6), (9, 17), (-9, 17), (-12, -6)]))
    p.setPen(_pen(2.4, INK_DIM))
    for x in (-4.5, 0, 4.5):
        p.drawLine(QPointF(x, -1), QPointF(x, 12))


def _d_focus(p):
    p.setPen(_pen(3.0));
    _circle(p, 10)
    for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0)):
        p.drawLine(QPointF(dx * 13, dy * 13), QPointF(dx * 18, dy * 18))
    _circle(p, 2.6, filled=True)


def _d_top(p):
    p.setPen(_pen(3.0));
    p.drawRect(QRectF(-14, -14, 28, 28))
    p.setBrush(QBrush(INK));
    p.fillRect(QRectF(-4, -4, 8, 8), QBrush(INK))


def _d_front(p):
    p.setPen(_pen(3.0));
    p.drawRect(QRectF(-14, -14, 28, 28))
    p.setPen(_pen(2.4, INK_DIM))
    p.drawLine(QPointF(-14, 0), QPointF(14, 0))
    p.drawLine(QPointF(0, -14), QPointF(0, 0))


def _d_add(p):
    p.setPen(_pen(4.2))
    p.drawLine(QPointF(-16, 0), QPointF(16, 0))
    p.drawLine(QPointF(0, -16), QPointF(0, 16))


def _d_place(p):
    p.setPen(_pen(2.8));
    _circle(p, 14)
    p.setPen(_pen(2.2, INK_DIM))
    p.drawEllipse(QRectF(-14, -6, 28, 12))
    p.drawEllipse(QRectF(-6, -14, 12, 28))


def _d_physics(p):
    p.setPen(_pen(2.8))
    knobs = {-10: -5, 0: 7, 10: -1}
    for y, kx in knobs.items():
        p.drawLine(QPointF(-16, y), QPointF(16, y))
        p.setBrush(QBrush(INK))
        p.drawEllipse(QRectF(kx - 4, y - 4, 8, 8))
        p.setBrush(QBrush(Qt.BrushStyle.NoBrush))


def _d_folder(p):
    p.setPen(_pen(3.0))
    p.drawPolyline(_poly([(-17, -12), (-6, -12), (-1, -6), (17, -6), (17, 14), (-17, 14), (-17, -12)]))


def _d_stats(p):
    p.setPen(_pen(3.0))
    p.drawPolyline(_poly([(-16, -15), (-16, 15), (16, 15)]))
    p.setBrush(QBrush(INK));
    p.setPen(Qt.PenStyle.NoPen)
    for x, h in ((-11, 12), (-3, 20), (5, 15), (12, 24)):
        p.fillRect(QRectF(x, 15 - h, 6, h), QBrush(INK))


def _d_help(p):
    p.setPen(_pen(2.0));
    p.setBrush(QBrush(INK))
    font = QFont("Segoe UI");
    font.setPixelSize(38);
    font.setBold(True)
    p.setFont(font)
    p.drawText(QRectF(-24, -24, 48, 48), Qt.AlignmentFlag.AlignCenter, "?")


def _d_close(p):
    p.setPen(_pen(4.0))
    p.drawLine(QPointF(-11, -11), QPointF(11, 11))
    p.drawLine(QPointF(11, -11), QPointF(-11, 11))


def _d_save(p):
    p.setPen(_pen(3.0))
    p.drawRect(QRectF(-14, -16, 28, 32))
    p.drawRect(QRectF(-8, -16, 15, 10))
    p.setBrush(QBrush(INK));
    p.fillRect(QRectF(-9, 3, 18, 13), QBrush(INK))


def _d_load(p):
    p.setPen(_pen(3.0))
    p.drawRect(QRectF(-13, -16, 26, 32))
    p.setPen(_pen(3.4))
    p.drawLine(QPointF(0, 9), QPointF(0, -6))
    p.drawPolyline(_poly([(-6, 0), (0, -7), (6, 0)]))


def _d_link(p):
    p.setPen(_pen(3.0))
    _circle(p, 6, cx=-11);
    _circle(p, 6, cx=11)
    p.setPen(_pen(2.6))
    p.drawPolyline(_poly([(-5, 0), (-3, -7), (-1, 7), (1, -7), (3, 7), (5, 0)]))


def _d_zero(p):
    p.setPen(_pen(3.2))
    p.drawArc(QRectF(-15, -12, 30, 24), 180 * 16, 180 * 16)
    p.drawLine(QPointF(0, 0), QPointF(9, -8))
    _circle(p, 2.8, filled=True)


def _d_pyramid(p):
    p.setPen(_pen(3.0))
    p.drawPolyline(_poly([(0, -16), (16, 14), (-16, 14), (0, -16)]))
    p.setPen(_pen(2.4, INK_DIM))
    p.drawLine(QPointF(0, -16), QPointF(-7, 14))
    p.drawLine(QPointF(0, -16), QPointF(7, 14))
    p.drawLine(QPointF(-10, 2), QPointF(10, 2))


def _d_ramp(p):
    p.setPen(_pen(3.0))
    p.drawPolyline(_poly([(-16, 13), (15, -10), (15, 13), (-16, 13)]))
    _circle(p, 5, cx=-8, cy=-10, filled=True)


def _d_earth(p): _d_place(p)


def _d_moon(p):
    p.setPen(Qt.PenStyle.NoPen);
    p.setBrush(QBrush(INK))
    p.drawEllipse(QRectF(-14, -14, 28, 28))
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
    p.drawEllipse(QRectF(-3, -17, 26, 26))
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)


def _d_mars(p):
    p.setPen(_pen(3.0));
    _circle(p, 10)
    p.save();
    p.translate(0, 4);
    p.rotate(-18)
    p.setPen(_pen(2.6, INK_DIM))
    p.drawEllipse(QRectF(-19, -5, 38, 10))
    p.restore()


def _d_lab(p):
    p.setPen(_pen(3.0))
    p.drawPolyline(_poly([(-5, -17), (5, -17), (5, -6), (13, 15), (-13, 15), (-5, -6), (-5, -17)]))
    p.setPen(_pen(2.4, INK_DIM))
    p.drawLine(QPointF(-8, 8), QPointF(8, 8))
    _circle(p, 2.2, cx=-3, cy=3, filled=True)
    _circle(p, 1.8, cx=4, cy=0, filled=True)


def _d_reef(p):
    p.setPen(_pen(3.0))
    for y0, amp in ((-7, 5), (7, 5)):
        pts = []
        for i in range(17):
            x = -17 + i * (34 / 16)
            y = y0 + amp * math.sin(i / 16 * 2 * math.pi)
            pts.append((x, y))
        p.drawPolyline(_poly(pts))


def _d_marble(p):
    p.setPen(_pen(3.0));
    _circle(p, 13)
    p.setPen(Qt.PenStyle.NoPen);
    p.setBrush(QBrush(INK))
    p.drawEllipse(QRectF(-9, -10, 6, 6))


def _d_tennis(p):
    p.setPen(_pen(3.0));
    _circle(p, 14)
    p.setPen(_pen(2.4, INK_DIM))
    p.drawArc(QRectF(-16, -14, 20, 28), 55 * 16, 120 * 16)
    p.drawArc(QRectF(-4, -14, 20, 28), 245 * 16, 120 * 16)


def _d_bowling(p):
    p.setPen(_pen(3.4));
    _circle(p, 15)
    p.setPen(Qt.PenStyle.NoPen);
    p.setBrush(QBrush(INK))
    for cx, cy in ((-4, -5), (5, -5), (0, 4)):
        p.drawEllipse(QRectF(cx - 3, cy - 3, 6, 6))


def _d_beachball(p):
    p.setPen(_pen(2.8));
    _circle(p, 15)
    p.setPen(_pen(2.2, INK_DIM))
    p.drawEllipse(QRectF(-9, -15, 18, 30))
    p.drawLine(QPointF(0, -15), QPointF(0, 15))


def _d_pebble(p):
    p.setPen(_pen(3.0))
    p.drawEllipse(QRectF(-14, -10, 28, 20))
    p.setPen(_pen(2.2, INK_DIM))
    p.drawArc(QRectF(-10, -8, 16, 12), 150 * 16, 120 * 16)


def _d_crate(p):
    p.setPen(_pen(3.0))
    p.drawRect(QRectF(-14, -14, 28, 28))
    p.setPen(_pen(2.4, INK_DIM))
    p.drawLine(QPointF(-14, -14), QPointF(14, 14))
    p.drawLine(QPointF(14, -14), QPointF(-14, 14))


def _d_brick(p):
    p.setPen(_pen(3.0))
    p.drawRect(QRectF(-17, -9, 34, 18))
    p.setPen(_pen(2.4, INK_DIM))
    p.drawLine(QPointF(-17, 0), QPointF(17, 0))
    p.drawLine(QPointF(-6, -9), QPointF(-6, 0))
    p.drawLine(QPointF(6, 0), QPointF(6, 9))


def _d_plank(p):
    p.setPen(_pen(3.0))
    p.drawRoundedRect(QRectF(-18, -7, 36, 14), 4, 4)
    p.setPen(_pen(2.2, INK_DIM))
    p.drawLine(QPointF(-14, -2), QPointF(10, -2))
    p.drawLine(QPointF(-10, 3), QPointF(14, 3))


def _d_slab(p):
    p.setPen(_pen(3.0))
    p.drawPolyline(_poly([(-17, -4), (-8, -13), (17, -13), (8, -4), (-17, -4)]))
    p.drawPolyline(_poly([(-17, -4), (-17, 8), (8, 8), (8, -4)]))
    p.drawLine(QPointF(8, 8), QPointF(17, -1))
    p.drawLine(QPointF(17, -13), QPointF(17, -1))


def _d_pillar(p):
    p.setPen(_pen(3.0))
    p.drawRect(QRectF(-16, -17, 32, 6))
    p.drawRect(QRectF(-7, -11, 14, 22))
    p.drawRect(QRectF(-16, 11, 32, 6))


def _d_pill(p):
    p.setPen(_pen(3.0))
    p.drawRoundedRect(QRectF(-11, -17, 22, 34), 11, 11)
    p.setBrush(QBrush(INK))
    from PyQt6.QtGui import QPainterPath
    path = QPainterPath()
    path.moveTo(0, -17)
    path.arcTo(QRectF(-11, -17, 22, 22), 0, 180)
    path.lineTo(0, 17)
    path.lineTo(0, -17)
    p.drawPath(path)


def _d_buoy(p):
    p.setPen(_pen(3.0))
    p.drawRoundedRect(QRectF(-12, -16, 24, 33), 12, 12)
    p.setPen(_pen(2.6, INK_DIM))
    p.drawLine(QPointF(-11, -5), QPointF(11, -5))
    p.drawLine(QPointF(-9, 6), QPointF(9, 6))
    p.setPen(_pen(2.6))
    p.drawEllipse(QRectF(-4, -21, 8, 7))


def _d_log(p):
    p.setPen(_pen(3.0))
    p.drawRoundedRect(QRectF(-18, -10, 34, 20), 10, 10)
    p.setPen(_pen(2.4, INK_DIM))
    p.drawEllipse(QRectF(6, -7, 14, 14))
    p.drawEllipse(QRectF(10, -3, 6, 6))


def _d_egg(p):
    from PyQt6.QtGui import QPainterPath
    p.setPen(_pen(3.0))
    path = QPainterPath()
    path.moveTo(0, -17)
    path.cubicTo(9, -6, 12, 2, 12, 7)
    path.cubicTo(12, 15, 7, 18, 0, 18)
    path.cubicTo(-7, 18, -12, 15, -12, 7)
    path.cubicTo(-12, 2, -9, -6, 0, -17)
    p.drawPath(path)


DRAWERS = {
    "play": _d_play, "pause": _d_pause, "step": _d_step, "reset": _d_reset,
    "undo": _d_undo, "select": _d_select, "move": _d_move, "rotate": _d_rotate,
    "scale": _d_scale, "sphere": _d_sphere, "box": _d_box, "capsule": _d_capsule,
    "kick": _d_kick, "duplicate": _d_duplicate, "trash": _d_trash,
    "focus": _d_focus, "top": _d_top, "front": _d_front, "iso": _d_box,
    "add": _d_add, "place": _d_place, "physics": _d_physics, "scene": _d_folder,
    "folder": _d_folder, "stats": _d_stats, "help": _d_help, "close": _d_close,
    "save": _d_save, "load": _d_load, "link": _d_link, "zero": _d_zero,
    "pyramid": _d_pyramid, "ramp": _d_ramp,
    "earth": _d_earth, "moon": _d_moon, "mars": _d_mars, "lab": _d_lab, "reef": _d_reef,
    "marble": _d_marble, "steelball": _d_marble, "tennis": _d_tennis, "bowling": _d_bowling,
    "beachball": _d_beachball, "pebble": _d_pebble, "crate": _d_crate,
    "brick": _d_brick, "plank": _d_plank, "slab": _d_slab, "pillar": _d_pillar,
    "pill": _d_pill, "buoy": _d_buoy, "log": _d_log, "egg": _d_egg,
}


def make_icon(name: str) -> QIcon:
    drawer = DRAWERS[name]
    pix = QPixmap(96, 96)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.translate(48, 48)
    p.scale(2.0, 2.0)
    drawer(p)
    p.end()
    return QIcon(pix)


def icon_pixmap(name: str, size: int = 28) -> QPixmap:
    return make_icon(name).pixmap(size, size)
