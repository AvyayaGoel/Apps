"""
scenery.py - procedural decor for each place, generated once per switch.

Decor is purely visual (no collision): pines and mountains on Earth, crater
rims on the Moon, mesas on Mars, gantry pillars in the lab, coral on the
reef. Geometry is built flat-shaded into per-colour merged meshes, so a
whole landscape is a handful of draw calls. Everything is placed outside
the central build area (radius ~9 m stays clear) and seeded per place, so
a place always looks the same.
"""
from __future__ import annotations

import math
import random

from physics.environments import Environment
from physics.math3d import Vec3
from render.meshes import Mesh


class _Builder:
    def __init__(self) -> None:
        self.data: dict[tuple, tuple[list[float], list[float], list[int]]] = {}

    def _bucket(self, color) -> tuple[list[float], list[float], list[int]]:
        return self.data.setdefault(color, ([], [], []))

    def tri(self, a: Vec3, b: Vec3, c: Vec3, color) -> None:
        ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
        vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
        nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
        ln = math.sqrt(nx * nx + ny * ny + nz * nz)
        if ln < 1e-12:
            return
        pos, norm, idx = self._bucket(color)
        base = len(pos) // 3
        for p in (a, b, c):
            pos.extend(p)
            norm.extend((nx / ln, ny / ln, nz / ln))
        idx.extend((base, base + 1, base + 2))

    def quad(self, a: Vec3, b: Vec3, c: Vec3, d: Vec3, color) -> None:
        self.tri(a, b, c, color)
        self.tri(a, c, d, color)

    # -- primitives ---------------------------------------------------------
    @staticmethod
    def _rot_y(p: Vec3, yaw_deg: float, center: Vec3) -> Vec3:
        t = math.radians(yaw_deg)
        c, s = math.cos(t), math.sin(t)
        return (center[0] + p[0] * c + p[2] * s, center[1] + p[1], center[2] - p[0] * s + p[2] * c)

    def box(self, center: Vec3, half: Vec3, color, yaw_deg: float = 0.0) -> None:
        hx, hy, hz = half
        faces = [
            ((hx, -hy, -hz), (hx, hy, -hz), (hx, hy, hz), (hx, -hy, hz)),
            ((-hx, -hy, hz), (-hx, hy, hz), (-hx, hy, -hz), (-hx, -hy, -hz)),
            ((-hx, hy, -hz), (-hx, hy, hz), (hx, hy, hz), (hx, hy, -hz)),
            ((-hx, -hy, hz), (-hx, -hy, -hz), (hx, -hy, -hz), (hx, -hy, hz)),
            ((-hx, -hy, hz), (hx, -hy, hz), (hx, hy, hz), (-hx, hy, hz)),
            ((hx, -hy, -hz), (-hx, -hy, -hz), (-hx, hy, -hz), (hx, hy, -hz)),
        ]
        for face in faces:
            pts = [self._rot_y(p, yaw_deg, center) for p in face]
            self.quad(pts[0], pts[1], pts[2], pts[3], color)

    def cone(self, base: Vec3, radius: float, height: float, color, segments: int = 8) -> None:
        apex = (base[0], base[1] + height, base[2])
        ring = [
            (base[0] + radius * math.cos(2 * math.pi * i / segments), base[1],
             base[2] + radius * math.sin(2 * math.pi * i / segments))
            for i in range(segments)
        ]
        for i in range(segments):
            j = (i + 1) % segments
            self.tri(ring[j], ring[i], apex, color)

    def frustum(self, base: Vec3, r_bottom: float, r_top: float, height: float, color, segments: int = 9) -> None:
        for i in range(segments):
            a0 = 2 * math.pi * i / segments
            a1 = 2 * math.pi * (i + 1) / segments
            b0 = (base[0] + r_bottom * math.cos(a0), base[1], base[2] + r_bottom * math.sin(a0))
            b1 = (base[0] + r_bottom * math.cos(a1), base[1], base[2] + r_bottom * math.sin(a1))
            t0 = (base[0] + r_top * math.cos(a0), base[1] + height, base[2] + r_top * math.sin(a0))
            t1 = (base[0] + r_top * math.cos(a1), base[1] + height, base[2] + r_top * math.sin(a1))
            self.quad(b1, b0, t0, t1, color)

    def cylinder(self, base: Vec3, radius: float, height: float, color, segments: int = 10) -> None:
        self.frustum(base, radius, radius, height, color, segments)

    def sphere(self, center: Vec3, radii: Vec3, color, lat: int = 7, lon: int = 10) -> None:
        def pt(i: int, j: int) -> Vec3:
            theta = -math.pi / 2 + math.pi * i / lat
            phi = 2 * math.pi * j / lon
            return (
                center[0] + radii[0] * math.cos(theta) * math.cos(phi),
                center[1] + radii[1] * math.sin(theta),
                center[2] + radii[2] * math.cos(theta) * math.sin(phi),
            )

        for i in range(lat):
            for j in range(lon):
                j2 = (j + 1) % lon
                self.quad(pt(i, j), pt(i + 1, j), pt(i + 1, j2), pt(i, j2), color)

    def disc(self, center: Vec3, radius: float, color, segments: int = 28) -> None:
        ring = [
            (center[0] + radius * math.cos(2 * math.pi * i / segments), center[1],
             center[2] + radius * math.sin(2 * math.pi * i / segments))
            for i in range(segments)
        ]
        for i in range(segments):
            j = (i + 1) % segments
            self.tri(center, ring[j], ring[i], color)

    def ring(self, center: Vec3, r_inner: float, r_outer: float, color, segments: int = 56) -> None:
        def rp(r: float, i: int) -> Vec3:
            a = 2 * math.pi * i / segments
            return (center[0] + r * math.cos(a), center[1], center[2] + r * math.sin(a))

        for i in range(segments):
            j = (i + 1) % segments
            self.tri(rp(r_inner, i), rp(r_outer, j), rp(r_outer, i), color)
            self.tri(rp(r_inner, i), rp(r_inner, j), rp(r_outer, j), color)

    def build(self) -> dict[tuple, Mesh]:
        out = {}
        for color, (pos, norm, idx) in self.data.items():
            out[color] = Mesh(tuple(pos), tuple(norm), tuple(idx))
        return out


def _ring_pos(rng: random.Random, r_lo: float, r_hi: float) -> tuple[float, float]:
    a = rng.uniform(0, 2 * math.pi)
    r = rng.uniform(r_lo, r_hi)
    return (r * math.cos(a), r * math.sin(a))


# --------------------------------------------------------------------- styles
def _meadow(b: _Builder, rng: random.Random) -> None:
    trunk = (0.36, 0.24, 0.13)
    greens = [(0.13, 0.34, 0.14), (0.18, 0.42, 0.18), (0.24, 0.48, 0.20)]
    # pines
    for _ in range(36):
        x, z = _ring_pos(rng, 11, 40)
        s = rng.uniform(0.8, 1.5)
        b.cylinder((x, 0, z), 0.16 * s, 1.1 * s, trunk)
        g = rng.choice(greens)
        b.cone((x, 0.7 * s, z), 1.35 * s, 1.9 * s, g, segments=8)
        b.cone((x, 1.8 * s, z), 1.0 * s, 1.6 * s, g, segments=8)
        b.cone((x, 2.8 * s, z), 0.62 * s, 1.4 * s, g, segments=8)
    # leafy trees
    for _ in range(16):
        x, z = _ring_pos(rng, 11, 36)
        s = rng.uniform(0.8, 1.3)
        b.cylinder((x, 0, z), 0.20 * s, 1.7 * s, trunk)
        g = rng.choice(greens)
        b.sphere((x, 2.3 * s, z), (1.15 * s, 0.95 * s, 1.15 * s), g)
        b.sphere((x + 0.6 * s, 1.9 * s, z + 0.3 * s), (0.75 * s, 0.6 * s, 0.75 * s), g)
    # bushes + grass tufts
    for _ in range(22):
        x, z = _ring_pos(rng, 9, 26)
        r = rng.uniform(0.45, 0.95)
        b.sphere((x, r * 0.55, z), (r, r * 0.7, r), rng.choice(greens), lat=6, lon=8)
    for _ in range(60):
        x, z = _ring_pos(rng, 9, 30)
        b.cone((x, 0, z), rng.uniform(0.12, 0.22), rng.uniform(0.35, 0.6), rng.choice(greens), segments=6)
    # rocks
    for _ in range(22):
        x, z = _ring_pos(rng, 9.5, 34)
        r = rng.uniform(0.35, 1.1)
        b.sphere((x, r * 0.3, z), (r, r * rng.uniform(0.45, 0.7), r * rng.uniform(0.7, 1.1)), (0.45, 0.46, 0.48), lat=6,
                 lon=8)
    # mountains with snow caps
    for i in range(10):
        a = 2 * math.pi * i / 10 + rng.uniform(-0.18, 0.18)
        dist = rng.uniform(62, 80)
        x, z = dist * math.cos(a), dist * math.sin(a)
        radius, height = rng.uniform(10, 17), rng.uniform(13, 24)
        b.cone((x, 0, z), radius, height, (0.42, 0.40, 0.50), segments=7)
        b.frustum((x, height * 0.62, z), radius * 0.38, 0.05, height * 0.38, (0.95, 0.96, 0.98), segments=7)
    # clouds
    for _ in range(7):
        x, z = _ring_pos(rng, 25, 55)
        y = rng.uniform(16, 25)
        for k in range(3):
            b.sphere((x + k * rng.uniform(1.5, 3.0) - 2, y + rng.uniform(-0.4, 0.4), z + rng.uniform(-1, 1)),
                     (rng.uniform(2.2, 3.6), 0.65, rng.uniform(1.3, 1.9)), (0.96, 0.97, 0.98), lat=6, lon=10)


def _lunar(b: _Builder, rng: random.Random) -> None:
    greys = [(0.42, 0.42, 0.44), (0.50, 0.50, 0.52), (0.36, 0.36, 0.38)]
    for _ in range(70):
        x, z = _ring_pos(rng, 9, 46)
        r = rng.uniform(0.3, 1.6)
        b.sphere((x, r * 0.25, z), (r, r * rng.uniform(0.4, 0.75), r), rng.choice(greys), lat=6, lon=8)
    for _ in range(9):  # craters: dark floor disc + rocky rim
        x, z = _ring_pos(rng, 12, 38)
        r = rng.uniform(1.2, 3.2)
        b.disc((x, 0.02, z), r, (0.26, 0.26, 0.28))
        for k in range(8):
            a = 2 * math.pi * k / 8 + rng.uniform(-0.2, 0.2)
            rr = rng.uniform(0.25, 0.55)
            b.sphere((x + (r + 0.15) * math.cos(a), rr * 0.35, z + (r + 0.15) * math.sin(a)),
                     (rr, rr * 0.6, rr), rng.choice(greys), lat=5, lon=7)
    for _ in range(8):  # distant hills
        x, z = _ring_pos(rng, 48, 68)
        b.sphere((x, 0, z), (rng.uniform(8, 14), rng.uniform(1.6, 3.2), rng.uniform(8, 14)),
                 (0.40, 0.40, 0.42), lat=7, lon=10)


def _mars(b: _Builder, rng: random.Random) -> None:
    rusts = [(0.58, 0.30, 0.16), (0.66, 0.36, 0.20), (0.50, 0.26, 0.15)]
    dark = (0.45, 0.23, 0.13)
    for _ in range(7):  # mesas
        x, z = _ring_pos(rng, 34, 58)
        r0 = rng.uniform(5, 10)
        h = rng.uniform(3, 7)
        col = rng.choice(rusts)
        b.frustum((x, 0, z), r0, r0 * 0.55, h, col, segments=7)
        b.disc((x, h, z), r0 * 0.55, col, segments=7)
    for _ in range(50):
        x, z = _ring_pos(rng, 9, 42)
        r = rng.uniform(0.3, 1.3)
        b.sphere((x, r * 0.3, z), (r, r * rng.uniform(0.45, 0.8), r * rng.uniform(0.7, 1.1)),
                 rng.choice(rusts), lat=6, lon=8)
    for _ in range(10):  # dunes
        x, z = _ring_pos(rng, 28, 55)
        b.sphere((x, 0, z), (rng.uniform(4, 8), rng.uniform(0.8, 1.6), rng.uniform(3, 5)),
                 (0.70, 0.40, 0.22), lat=6, lon=10)
    for _ in range(8):  # rock stacks
        x, z = _ring_pos(rng, 12, 30)
        y = 0.0
        for _seg in range(rng.randint(2, 4)):
            w = rng.uniform(0.5, 1.0)
            b.box((x, y + w * 0.4, z), (w, w * 0.45, w * rng.uniform(0.7, 1.0)),
                  dark, yaw_deg=rng.uniform(0, 180))
            y += w * 0.8


def _lab(b: _Builder, rng: random.Random) -> None:
    metal = (0.30, 0.34, 0.40)
    dark_metal = (0.20, 0.23, 0.28)
    accent = (0.25, 0.85, 1.0)
    pillars = []
    for i in range(8):
        a = 2 * math.pi * i / 8
        x, z = 13 * math.cos(a), 13 * math.sin(a)
        pillars.append((x, z))
        b.box((x, 2.5, z), (0.45, 2.5, 0.45), metal, yaw_deg=math.degrees(a))
        b.box((x, 0.25, z), (0.8, 0.25, 0.8), dark_metal, yaw_deg=math.degrees(a))
        b.box((x, 5.05, z), (0.55, 0.10, 0.55), accent, yaw_deg=math.degrees(a))
    for i in range(8):  # top beams between pillars
        x1, z1 = pillars[i]
        x2, z2 = pillars[(i + 1) % 8]
        mx, mz = (x1 + x2) / 2, (z1 + z2) / 2
        length = math.hypot(x2 - x1, z2 - z1) / 2
        yaw = math.degrees(math.atan2(-(z2 - z1), x2 - x1))
        b.box((mx, 4.9, mz), (length, 0.22, 0.30), dark_metal, yaw_deg=yaw)
    b.ring((0, 0.03, 0), 13.7, 14.0, accent)
    for _ in range(10):  # equipment crates outside the ring
        x, z = _ring_pos(rng, 15, 22)
        w = rng.uniform(0.6, 1.2)
        b.box((x, w * 0.5, z), (w, w * 0.5, w * rng.uniform(0.7, 1.0)),
              rng.choice([metal, dark_metal]), yaw_deg=rng.uniform(0, 180))
        if rng.random() < 0.5:
            b.box((x, w + w * 0.25, z), (w * 0.6, w * 0.25, w * 0.6), metal, yaw_deg=rng.uniform(0, 180))


def _reef(b: _Builder, rng: random.Random) -> None:
    sand_dark = (0.62, 0.54, 0.38)
    for _ in range(12):  # sand mounds
        x, z = _ring_pos(rng, 10, 34)
        b.sphere((x, -0.2, z), (rng.uniform(2, 5), rng.uniform(0.5, 1.0), rng.uniform(2, 4)),
                 sand_dark, lat=6, lon=10)
    for _ in range(24):  # rocks
        x, z = _ring_pos(rng, 9, 36)
        r = rng.uniform(0.4, 1.4)
        b.sphere((x, r * 0.3, z), (r, r * rng.uniform(0.5, 0.85), r),
                 rng.choice([(0.42, 0.44, 0.42), (0.48, 0.44, 0.36)]), lat=6, lon=8)
    corals = [(0.95, 0.45, 0.25), (0.95, 0.55, 0.60), (0.85, 0.30, 0.30), (0.98, 0.70, 0.30)]
    for _ in range(15):  # coral clusters
        x, z = _ring_pos(rng, 10, 32)
        for _k in range(rng.randint(2, 4)):
            cx, cz = x + rng.uniform(-0.6, 0.6), z + rng.uniform(-0.6, 0.6)
            b.cone((cx, 0, cz), rng.uniform(0.12, 0.28), rng.uniform(0.6, 1.5),
                   rng.choice(corals), segments=7)
            b.sphere((cx, rng.uniform(0.5, 1.2), cz), (0.16, 0.16, 0.16), rng.choice(corals), lat=5, lon=7)
    seaweed = (0.16, 0.48, 0.30)
    for _ in range(28):
        x, z = _ring_pos(rng, 9, 30)
        b.cone((x, 0, z), rng.uniform(0.14, 0.26), rng.uniform(1.8, 3.4), seaweed, segments=6)
    for _ in range(18):  # shells / pebbles
        x, z = _ring_pos(rng, 9, 24)
        r = rng.uniform(0.15, 0.35)
        b.sphere((x, r * 0.4, z), (r, r * 0.55, r * 0.8),
                 rng.choice([(0.92, 0.88, 0.78), (0.85, 0.70, 0.60)]), lat=5, lon=8)
    for _ in range(7):  # distant rock silhouettes in the murk
        x, z = _ring_pos(rng, 42, 60)
        b.cone((x, 0, z), rng.uniform(4, 8), rng.uniform(4, 9), (0.30, 0.48, 0.48), segments=7)


_STYLES = {
    "meadow": _meadow,
    "lunar": _lunar,
    "mars": _mars,
    "lab": _lab,
    "reef": _reef,
}


def generate_scenery(env: Environment) -> dict[tuple, Mesh]:
    rng = random.Random(env.seed)
    builder = _Builder()
    style_fn = _STYLES.get(env.decor_style, _meadow)
    style_fn(builder, rng)
    return builder.build()


def generate_stars(count: int = 700, seed: int = 3) -> tuple[float, ...]:
    """Points on a far dome, upper hemisphere plus a little below."""
    rng = random.Random(seed)
    pts: list[float] = []
    for _ in range(count):
        # uniform-ish direction with y biased upward
        y = rng.uniform(-0.05, 1.0)
        a = rng.uniform(0, 2 * math.pi)
        r = 180.0
        horiz = math.sqrt(max(0.0, 1.0 - y * y))
        pts.extend((r * horiz * math.cos(a), r * y, r * horiz * math.sin(a)))
    return tuple(pts)
