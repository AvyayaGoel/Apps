"""
materials.py - real-world material presets for bodies.

Density is in kg/m^3, friction is a typical static coefficient of friction
(mu), restitution is the coefficient of restitution against a hard surface.
Choosing a preset in the inspector applies all three at once; touching any
slider afterwards switches the body to "Custom".
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class MaterialPreset:
    name: str
    density: float  # kg/m^3
    friction: float  # coefficient of friction
    restitution: float  # bounciness 0..1
    description: str


MATERIALS: dict[str, MaterialPreset] = {
    "Foam": MaterialPreset("Foam", 40.0, 0.35, 0.55, "Light packaging foam"),
    "Wood": MaterialPreset("Wood", 650.0, 0.45, 0.25, "Pine/oak timber"),
    "Plastic": MaterialPreset("Plastic", 950.0, 0.45, 0.35, "Rigid moulded plastic"),
    "Rubber": MaterialPreset("Rubber", 1100.0, 0.95, 0.65, "Solid rubber, grippy and bouncy"),
    "Aluminium": MaterialPreset("Aluminium", 2700.0, 0.35, 0.45, "Light metal"),
    "Steel": MaterialPreset("Steel", 7800.0, 0.30, 0.50, "Hard steel, heavy and springy"),
    "Lead": MaterialPreset("Lead", 11340.0, 0.45, 0.25, "Very dense soft metal"),
}

DEFAULT_MATERIAL = "Plastic"
CUSTOM_MATERIAL = "Custom"


def material_names() -> list[str]:
    return [*MATERIALS.keys(), CUSTOM_MATERIAL]
