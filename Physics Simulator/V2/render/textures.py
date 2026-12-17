"""
textures.py - procedural surface textures for catalog objects.

Each texture is painted with QPainter into a 256x256 QImage at first use
(no image files to bundle in the exe). Two families:
  * luminance-detail textures (wood, crate, brick, stone, steel, column,
    log bark, tennis felt) - near-white patterns multiplied by the body's
    colour in the shader, so inspector recolouring still works;
  * authored-colour textures (beachball panels, bowling swirl, pill
    two-tone, buoy stripes) - drawn in their real colours, tint = white.
A texture seam runs down the back of lathed shapes (u=0/1) by design.
"""
from __future__ import annotations

import math
import random

from OpenGL.GL import *
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QImage, QPainter, QPen

SIZE = 256
AUTHORED_KINDS = {"beachball", "bowling", "pill", "buoy"}

_images: dict[str, QImage] = {}
_gl_textures: dict[str, int] = {}


def _canvas(base: tuple[int, int, int]) -> tuple[QImage, QPainter]:
    img = QImage(SIZE, SIZE, QImage.Format.Format_RGBA8888)
    img.fill(QColor(*base, 255))
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    return img, p


def _speckle(p: QPainter, rng: random.Random, count: int, colors, size_max: int = 3) -> None:
    for _ in range(count):
        rgb = rng.choice(colors)
        c = QColor(rgb[0], rgb[1], rgb[2])
        c.setAlpha(rng.randint(60, 170))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        s = rng.randint(1, size_max)
        p.drawRect(rng.randint(0, SIZE - 1), rng.randint(0, SIZE - 1), s, s)
    p.setBrush(Qt.BrushStyle.NoBrush)


def _h_lines(p: QPainter, rng: random.Random, count: int, color, width: float = 1.6, alpha: int = 90) -> None:
    c = QColor(color[0], color[1], color[2])
    c.setAlpha(alpha)
    p.setPen(QPen(c, width))
    for _ in range(count):
        y = rng.uniform(0, SIZE)
        x0 = rng.uniform(-10, SIZE * 0.4)
        x1 = x0 + rng.uniform(40, 180)
        p.drawLine(int(x0), int(y), int(x1), int(y + rng.uniform(-2, 2)))


def _wood(p: QPainter, rng: random.Random) -> None:
    _h_lines(p, rng, 90, (120, 85, 50), 1.6, 110)
    _h_lines(p, rng, 40, (235, 220, 190), 2.2, 90)
    for _ in range(5):  # knots
        x, y = rng.uniform(20, 230), rng.uniform(20, 230)
        c = QColor(105, 72, 40, 160)
        p.setPen(QPen(c, 2.0))
        p.drawEllipse(int(x - 7), int(y - 5), 14, 10)


def _crate(p: QPainter, rng: random.Random) -> None:
    _wood(p, rng)
    # plank gaps
    p.setPen(QPen(QColor(70, 50, 30, 200), 3.0))
    for i in range(1, 4):
        y = i * SIZE // 4
        p.drawLine(0, y, SIZE, y)
    # frame battens
    p.setPen(QPen(QColor(90, 64, 38, 230), 17.0))
    p.drawRect(9, 9, SIZE - 18, SIZE - 18)
    # X brace
    p.setPen(QPen(QColor(90, 64, 38, 210), 13.0))
    p.drawLine(14, 14, SIZE - 14, SIZE - 14)
    p.drawLine(SIZE - 14, 14, 14, SIZE - 14)
    # rivets
    p.setBrush(QColor(60, 44, 28))
    p.setPen(Qt.PenStyle.NoPen)
    for x in (16, SIZE - 16):
        for y in (16, SIZE - 16):
            p.drawEllipse(x - 4, y - 4, 8, 8)


def _brick(p: QPainter, rng: random.Random) -> None:
    # per-brick tonal variation first, then strong mortar joints
    rows0 = 6
    rh0 = SIZE // rows0
    for r in range(rows0):
        offset = (r % 2) * 42
        for x in range(-84, SIZE + 1, 84):
            shade = rng.randint(178, 218)
            p.fillRect(x + offset, r * rh0, 84, rh0, QColor(shade, shade - 8, shade - 18))
    _speckle(p, rng, 900, [(130, 112, 98), (240, 232, 216)], 3)
    mortar = QColor(146, 140, 130)
    p.setPen(QPen(mortar, 7.0))
    rows = 6
    rh = SIZE // rows
    for r in range(rows + 1):
        p.drawLine(0, r * rh, SIZE, r * rh)
    p.setPen(QPen(mortar, 6.0))
    for r in range(rows):
        offset = (r % 2) * 42
        for x in range(offset, SIZE + 1, 84):
            p.drawLine(x, r * rh, x, (r + 1) * rh)


def _stone(p: QPainter, rng: random.Random) -> None:
    for _ in range(60):
        rgb = rng.choice([(150, 150, 150), (185, 185, 185), (120, 120, 122)])
        c = QColor(rgb[0], rgb[1], rgb[2])
        c.setAlpha(rng.randint(50, 120))
        p.setBrush(c)
        p.setPen(Qt.PenStyle.NoPen)
        w = rng.uniform(14, 52)
        p.drawEllipse(int(rng.uniform(0, SIZE)), int(rng.uniform(0, SIZE)), int(w), int(w * 0.6))
    _speckle(p, rng, 1200, [(110, 110, 112), (225, 225, 225)], 2)


def _steel(p: QPainter, rng: random.Random) -> None:
    _h_lines(p, rng, 160, (150, 158, 170), 1.0, 70)
    _h_lines(p, rng, 60, (240, 244, 250), 1.2, 80)


def _tennis(p: QPainter, rng: random.Random) -> None:
    _speckle(p, rng, 2600, [(200, 215, 150), (175, 195, 120)], 2)
    # wavy seam bands
    p.setPen(QPen(QColor(245, 245, 235), 11.0))
    for phase in (0.0, math.pi):
        pts = []
        for x in range(0, SIZE + 1, 8):
            y = SIZE / 2 + 52 * math.sin(2 * math.pi * x / SIZE * 2 + phase)
            pts.append((x, y))
        for a, b in zip(pts, pts[1:]):
            p.drawLine(int(a[0]), int(a[1]), int(b[0]), int(b[1]))


def _beachball(p: QPainter, rng: random.Random) -> None:
    colors = [(232, 72, 60), (245, 243, 238), (52, 112, 220), (245, 243, 238), (245, 196, 58), (245, 243, 238)]
    band = SIZE // len(colors)
    for i, c in enumerate(colors):
        p.fillRect(i * band, 0, band + 1, SIZE, QColor(*c))
    p.fillRect(0, 0, SIZE, 26, QColor(245, 243, 238))
    p.fillRect(0, SIZE - 26, SIZE, 26, QColor(245, 243, 238))
    _speckle(p, rng, 250, [(220, 220, 215)], 2)


def _bowling(p: QPainter, rng: random.Random) -> None:
    for i in range(26):
        rgb = rng.choice([(96, 64, 150), (52, 34, 96), (120, 90, 190), (40, 90, 120)])
        c = QColor(rgb[0], rgb[1], rgb[2])
        c.setAlpha(rng.randint(90, 190))
        p.setPen(QPen(c, rng.uniform(2, 7)))
        pts = []
        y0 = rng.uniform(0, SIZE)
        for x in range(0, SIZE + 1, 16):
            pts.append((x, y0 + 14 * math.sin(x / 34 + i)))
        for a, b in zip(pts, pts[1:]):
            p.drawLine(int(a[0]), int(a[1]), int(b[0]), int(b[1]))
    _speckle(p, rng, 500, [(200, 180, 255), (30, 20, 50)], 2)


def _pill(p: QPainter, rng: random.Random) -> None:
    p.fillRect(0, 0, SIZE, SIZE // 2, QColor(240, 240, 240))
    p.fillRect(0, SIZE // 2, SIZE, SIZE // 2, QColor(226, 62, 58))
    _speckle(p, rng, 200, [(210, 210, 210)], 2)


def _buoy(p: QPainter, rng: random.Random) -> None:
    p.fillRect(0, 0, SIZE, SIZE, QColor(242, 122, 42))
    for y0 in (52, 150):
        p.fillRect(0, y0, SIZE, 26, QColor(245, 245, 245))
    _speckle(p, rng, 500, [(215, 100, 35), (255, 160, 90)], 3)


def _logbark(p: QPainter, rng: random.Random) -> None:
    # vertical streaks (along the capsule's length in UV space)
    for _ in range(110):
        rgb = rng.choice([(95, 70, 45), (70, 50, 32), (125, 98, 66)])
        c = QColor(rgb[0], rgb[1], rgb[2])
        c.setAlpha(rng.randint(80, 180))
        p.setPen(QPen(c, rng.uniform(1.5, 4.5)))
        x = rng.uniform(0, SIZE)
        y0 = rng.uniform(-10, SIZE * 0.5)
        y1 = y0 + rng.uniform(50, 190)
        p.drawLine(int(x), int(y0), int(x + rng.uniform(-5, 5)), int(y1))
    _speckle(p, rng, 700, [(80, 60, 40)], 3)


def _column(p: QPainter, rng: random.Random) -> None:
    # vertical flutes
    flutes = 8
    fw = SIZE // flutes
    for i in range(flutes):
        if i % 2 == 0:
            p.fillRect(i * fw, 0, fw, SIZE, QColor(168, 170, 176))
    p.setPen(QPen(QColor(120, 122, 128, 160), 3.0))
    for i in range(flutes + 1):
        p.drawLine(i * fw, 0, i * fw, SIZE)
    # capital/base shadow bands
    p.fillRect(0, 0, SIZE, 14, QColor(130, 132, 138, 150))
    p.fillRect(0, SIZE - 14, SIZE, 14, QColor(130, 132, 138, 150))
    _speckle(p, rng, 500, [(175, 177, 182), (140, 142, 148)], 2)


_PAINTERS = {
    "wood": ((212, 190, 152), _wood),
    "crate": ((208, 192, 168), _crate),
    "brick": ((222, 214, 202), _brick),
    "stone": ((205, 205, 205), _stone),
    "steel": ((208, 213, 222), _steel),
    "tennis": ((218, 228, 182), _tennis),
    "beachball": ((245, 243, 238), _beachball),
    "bowling": ((62, 42, 105), _bowling),
    "pill": ((240, 240, 240), _pill),
    "buoy": ((242, 122, 42), _buoy),
    "logbark": ((198, 182, 158), _logbark),
    "column": ((218, 219, 224), _column),
}


def texture_image(kind: str) -> QImage:
    if kind in _images:
        return _images[kind]
    base, painter_fn = _PAINTERS.get(kind, _PAINTERS["stone"])
    img, p = _canvas(base)
    try:
        painter_fn(p, random.Random(abs(hash(kind)) % 100000))
    except Exception:
        # A texture painter bug must never abort the app from paintGL;
        # fall back to the plain base colour.
        pass
    finally:
        p.end()
    _images[kind] = img
    return img


def bind_texture(kind: str) -> int:
    """Bind (creating on first use) the GL texture for a kind; returns its id."""
    glActiveTexture(GL_TEXTURE0)
    tex_id = _gl_textures.get(kind)
    if tex_id is None:
        img = texture_image(kind)
        tex_id = _single(glGenTextures)
        glBindTexture(GL_TEXTURE_2D, tex_id)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_REPEAT)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_REPEAT)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR_MIPMAP_LINEAR)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR)
        ptr = img.bits()
        ptr.setsize(img.sizeInBytes())  # PyQt6 voidptr needs an explicit size
        data = bytes(ptr)
        glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA8, img.width(), img.height(), 0,
                     GL_RGBA, GL_UNSIGNED_BYTE, data)
        glGenerateMipmap(GL_TEXTURE_2D)
        _gl_textures[kind] = tex_id
    else:
        glBindTexture(GL_TEXTURE_2D, tex_id)
    return tex_id


def _single(gen_fn) -> int:
    result = gen_fn(1)
    try:
        return int(result[0])
    except Exception:
        return int(result)


def tint_for(kind: str | None, body_color) -> tuple[float, float, float]:
    """Shader tint: authored-colour textures are used as-is (white tint);
    luminance-detail textures are multiplied by the body colour."""
    if kind in AUTHORED_KINDS:
        return (1.0, 1.0, 1.0)
    return (float(body_color[0]), float(body_color[1]), float(body_color[2]))
