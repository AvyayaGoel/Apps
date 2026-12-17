"""
shapes.py - the three analytic shapes V2 simulates: sphere, box, capsule.

This is the core redesign decision vs. V1. V1 converted *everything* to a
generic convex mesh and ran GJK/EPA on it every step (slow, and it silently
required scipy). Analytic shapes have closed-form collision and inertia, so
contacts are exact, cheap, and - crucially for stacking - well-behaved.

A capsule's axis is local Y, from (0,-half_height,0) to (0,+half_height,0),
with hemispherical ends of ``radius``. A box is centred on the body origin.
Dimensions live on the Shape itself (no separate body scale), so what you
see in the inspector is exactly what is simulated and rendered.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from physics.math3d import Vec3, clamp

MIN_DIM = 0.05
MAX_DIM = 5.0


@dataclass(slots=True)
class Shape:
    kind: str = "sphere"  # "sphere" | "box" | "capsule"
    radius: float = 0.5
    half_extents: Vec3 = (0.5, 0.5, 0.5)
    half_height: float = 0.45  # capsule cylindrical-section half length

    def __post_init__(self) -> None:
        self.radius = clamp(float(self.radius), MIN_DIM, MAX_DIM)
        hx, hy, hz = self.half_extents
        self.half_extents = (
            clamp(float(hx), MIN_DIM, MAX_DIM),
            clamp(float(hy), MIN_DIM, MAX_DIM),
            clamp(float(hz), MIN_DIM, MAX_DIM),
        )
        self.half_height = clamp(float(self.half_height), 0.0, MAX_DIM)

    # -- constructors ------------------------------------------------------
    @classmethod
    def sphere(cls, radius: float = 0.5) -> "Shape":
        return cls(kind="sphere", radius=radius)

    @classmethod
    def box(cls, hx: float = 0.5, hy: float = 0.5, hz: float = 0.5) -> "Shape":
        return cls(kind="box", half_extents=(hx, hy, hz))

    @classmethod
    def capsule(cls, radius: float = 0.35, half_height: float = 0.45) -> "Shape":
        return cls(kind="capsule", radius=radius, half_height=half_height)

    def copy(self) -> "Shape":
        return Shape(self.kind, self.radius, tuple(self.half_extents), self.half_height)

    def key(self) -> tuple:
        """Hashable identity for the renderer's mesh cache."""
        return (
            self.kind,
            round(self.radius, 4),
            tuple(round(v, 4) for v in self.half_extents),
            round(self.half_height, 4),
        )

    # -- geometry ----------------------------------------------------------
    def bounding_radius(self) -> float:
        if self.kind == "sphere":
            return self.radius
        if self.kind == "box":
            hx, hy, hz = self.half_extents
            return math.sqrt(hx * hx + hy * hy + hz * hz)
        return math.sqrt(self.radius * self.radius + self.half_height * self.half_height)

    def local_aabb(self) -> tuple[Vec3, Vec3]:
        if self.kind == "sphere":
            r = self.radius
            return (-r, -r, -r), (r, r, r)
        if self.kind == "box":
            hx, hy, hz = self.half_extents
            return (-hx, -hy, -hz), (hx, hy, hz)
        r = self.radius
        h = self.half_height + r
        return (-r, -h, -r), (r, h, r)

    def lowest_local_y(self) -> float:
        """How far below the origin the shape reaches (resting height on ground)."""
        return self.local_aabb()[0][1]

    def frontal_area(self) -> float:
        """Approximate mean projected area (m^2), for aerodynamic drag."""
        if self.kind == "sphere":
            return math.pi * self.radius * self.radius
        if self.kind == "box":
            hx, hy, hz = self.half_extents
            return (4.0 * hy * hz + 4.0 * hx * hz + 4.0 * hx * hy) / 3.0
        r, hh = self.radius, self.half_height
        return math.pi * r * r + 2.0 * r * hh

    def drag_coefficient(self) -> float:
        """Typical bluff-body Cd for this shape."""
        if self.kind == "sphere":
            return 0.47
        if self.kind == "box":
            return 1.05
        return 0.80

    # -- mass properties ---------------------------------------------------
    def volume(self) -> float:
        if self.kind == "sphere":
            return 4.0 / 3.0 * math.pi * self.radius ** 3
        if self.kind == "box":
            hx, hy, hz = self.half_extents
            return 8.0 * hx * hy * hz
        r, hh = self.radius, self.half_height
        return math.pi * r * r * (2.0 * hh) + 4.0 / 3.0 * math.pi * r ** 3

    def mass_properties(self, density: float) -> tuple[float, Vec3]:
        """Returns (mass, inertia diagonal in local space)."""
        density = max(float(density), 1e-6)
        if self.kind == "sphere":
            r = self.radius
            m = density * self.volume()
            i = 0.4 * m * r * r
            return m, (i, i, i)
        if self.kind == "box":
            hx, hy, hz = self.half_extents
            m = density * self.volume()
            ix = m / 3.0 * (hy * hy + hz * hz)
            iy = m / 3.0 * (hx * hx + hz * hz)
            iz = m / 3.0 * (hx * hx + hy * hy)
            return m, (ix, iy, iz)
        # capsule: solid cylinder (radius r, height 2*hh) + solid sphere (r),
        # sphere treated as one lump (its two hemispheres are centred at
        # +/-hh; the parallel-axis terms are folded into Ix/Iz).
        r, hh = self.radius, self.half_height
        h = 2.0 * hh
        v_cyl = math.pi * r * r * h
        v_sph = 4.0 / 3.0 * math.pi * r ** 3
        m_cyl = density * v_cyl
        m_sph = density * v_sph
        m = m_cyl + m_sph
        if m <= 0:
            return 0.001, (0.001, 0.001, 0.001)
        iy = m_cyl * 0.5 * r * r + m_sph * 0.4 * r * r
        ix_cyl = m_cyl * (0.25 * r * r + h * h / 12.0)
        ix_sph = m_sph * (0.4 * r * r + hh * hh)
        ix = ix_cyl + ix_sph
        return m, (ix, iy, ix)

    # -- serialisation -----------------------------------------------------
    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "radius": self.radius,
            "half_extents": list(self.half_extents),
            "half_height": self.half_height,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Shape":
        return cls(
            kind=str(d.get("kind", "sphere")),
            radius=float(d.get("radius", 0.5)),
            half_extents=tuple(float(v) for v in d.get("half_extents", (0.5, 0.5, 0.5))),
            half_height=float(d.get("half_height", 0.45)),
        )


def default_shape_for_kind(kind: str) -> Shape:
    """The shape a freshly placed body of this kind starts with."""
    if kind == "box":
        return Shape.box()
    if kind == "capsule":
        return Shape.capsule()
    return Shape.sphere()
