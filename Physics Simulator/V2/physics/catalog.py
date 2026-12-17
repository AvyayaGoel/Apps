"""
catalog.py - the V2 object catalog: curated spawnable objects.

Deliberately *not* V1's 30-object list. Thirteen objects in three groups,
each built from the analytic shapes the solver handles exactly (sphere /
box / capsule) with its own size, material and colour - so everything here
simulates stably and previews accurately. Each entry carries everything
the catalog UI needs: icon name, description, and real stats (computed
from shape volume × density).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from physics.math3d import m_apply, q_from_euler_yxz, q_to_mat3
from physics.shapes import Shape


@dataclass(frozen=True)
class CatalogObject:
    id: str
    name: str
    category: str
    description: str
    shape: Shape
    material: str  # display label (may be a custom material)
    density: float  # kg/m^3
    friction: float
    restitution: float
    color: tuple[float, float, float]
    icon: str
    texture: str | None = None  # procedural texture kind (render/textures.py)
    rotation_euler_deg: tuple[float, float, float] = (0.0, 0.0, 0.0)  # pitch, yaw, roll
    is_static: bool = False

    def volume(self) -> float:
        return self.shape.volume()

    def mass(self) -> float:
        return self.volume() * self.density

    def dimensions_str(self) -> str:
        s = self.shape
        if s.kind == "sphere":
            return f"Ø {2 * s.radius:.2f} m sphere"
        if s.kind == "box":
            hx, hy, hz = s.half_extents
            return f"{2 * hx:.2f} × {2 * hy:.2f} × {2 * hz:.2f} m"
        return f"Ø {2 * s.radius:.2f} × {2 * (s.half_height + s.radius):.2f} m capsule"


def _obj(id_, name, cat, desc, shape, material, density, friction, restitution, color, icon, rotation=(0.0, 0.0, 0.0),
         texture=None):
    return CatalogObject(id_, name, cat, desc, shape, material, density, friction, restitution, color, icon, texture,
                         rotation)


CATALOG: list[CatalogObject] = [
    # --------------------------------------------------------------- Balls
    _obj("steelball", "Steel Ball", "Balls", "A solid polished steel ball. Small, heavy, relentless.",
         Shape.sphere(0.32), "Steel", 7800, 0.30, 0.50, (0.72, 0.80, 0.88), "steelball", texture="steel"),
    _obj("tennis", "Tennis Ball", "Balls", "Light, grippy and very bouncy.",
         Shape.sphere(0.34), "Rubber", 1100, 0.95, 0.65, (0.72, 0.88, 0.28), "tennis", texture="tennis"),
    _obj("bowling", "Bowling Ball", "Balls", "Heavy resin ball with grip for days.",
         Shape.sphere(0.55), "Hard resin", 6500, 0.25, 0.45, (0.32, 0.22, 0.48), "bowling", texture="bowling"),
    _obj("beachball", "Beach Ball", "Balls", "Huge and feather-light. Wind loves it.",
         Shape.sphere(0.9), "Foam", 40, 0.35, 0.55, (0.92, 0.38, 0.32), "beachball", texture="beachball"),
    _obj("pebble", "Pebble", "Balls", "A river stone. Dull thud, no bounce.",
         Shape.sphere(0.28), "Stone", 2600, 0.80, 0.12, (0.48, 0.48, 0.46), "pebble", texture="stone"),
    # -------------------------------------------------------------- Blocks
    _obj("crate", "Crate", "Blocks", "The classic wooden crate.",
         Shape.box(0.5, 0.5, 0.5), "Wood", 650, 0.45, 0.25, (0.72, 0.52, 0.30), "crate", texture="crate"),
    _obj("brick", "Brick", "Blocks", "Dense clay brick. Stacks beautifully.",
         Shape.box(0.5, 0.22, 0.25), "Clay brick", 1920, 0.70, 0.15, (0.72, 0.34, 0.25), "brick", texture="brick"),
    _obj("plank", "Plank", "Blocks", "Long thin board. Great for ramps and seesaws.",
         Shape.box(1.1, 0.09, 0.32), "Wood", 650, 0.45, 0.25, (0.80, 0.63, 0.39), "plank", texture="wood"),
    _obj("slab", "Slab", "Blocks", "Heavy flat steel platform.",
         Shape.box(1.2, 0.18, 1.2), "Steel", 7800, 0.30, 0.50, (0.58, 0.62, 0.68), "slab", texture="steel"),
    _obj("pillar", "Pillar", "Blocks", "Tall aluminium column. Stacks dangerously.",
         Shape.box(0.32, 1.1, 0.32), "Aluminium", 2700, 0.35, 0.45, (0.78, 0.80, 0.84), "pillar", texture="column"),
    # ------------------------------------------------------------ Capsules
    _obj("pill", "Pill", "Capsules", "A giant medicine capsule.",
         Shape.capsule(0.35, 0.45), "Plastic", 950, 0.45, 0.35, (0.85, 0.88, 0.92), "pill", texture="pill"),
    _obj("buoy", "Buoy", "Capsules", "Marker buoy. Spawns lying on its side.",
         Shape.capsule(0.42, 0.5), "Rubber", 1100, 0.95, 0.65, (0.95, 0.45, 0.20), "buoy",
         rotation=(90.0, 0.0, 0.0), texture="buoy"),
    _obj("log", "Log", "Capsules", "A timber log. Spawns lying on its side.",
         Shape.capsule(0.45, 0.9), "Wood", 650, 0.45, 0.25, (0.50, 0.36, 0.22), "log",
         rotation=(90.0, 0.0, 0.0), texture="logbark"),
]

CATALOG_BY_ID: dict[str, CatalogObject] = {o.id: o for o in CATALOG}
CATEGORIES: list[str] = []
for _o in CATALOG:
    if _o.category not in CATEGORIES:
        CATEGORIES.append(_o.category)


def objects_in_category(category: str | None) -> list[CatalogObject]:
    if category is None or category == "All":
        return list(CATALOG)
    return [o for o in CATALOG if o.category == category]


def rotated_min_y(shape: Shape, euler_deg: tuple[float, float, float]) -> float:
    """Lowest local Y (relative to centre) after applying an Euler rotation."""
    pitch, yaw, roll = (math.radians(v) for v in euler_deg)
    rot = q_to_mat3(q_from_euler_yxz(pitch, yaw, roll))
    lo, hi = shape.local_aabb()
    min_y = float("inf")
    for x in (lo[0], hi[0]):
        for y in (lo[1], hi[1]):
            for z in (lo[2], hi[2]):
                wy = m_apply(rot, (x, y, z))[1]
                if wy < min_y:
                    min_y = wy
    return min_y
