"""
environments.py - data-driven "places".

One Environment value bundles *everything* that changes when you move the
sandbox to a new place:

  physics factors   gravity (m/s^2, real values), medium density (kg/m^3:
                    air 1.225, vacuum 0, seawater 1025), rotational drag,
                    ground friction/restitution for the surface material
  look              sky zenith/horizon colours, fog colour+density, sun
                    direction/colour, ground colour/grid, stars on/off
  scenery           decor style key understood by render/scenery.py

Switching place in the UI applies the factors to the world and rebuilds the
scenery. Adding a new place later = adding one entry here (plus, if you want
new decor, one style branch in the scenery generator). The user can then
override individual factors in the Physics panel (the place becomes
"customised", and Reset restores the place's real values).
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Environment:
    id: str
    name: str
    tagline: str
    # real-world physics factors
    gravity: float  # m/s^2
    medium_name: str  # "Air", "Vacuum", "Thin CO2 atmosphere", "Seawater"
    medium_density: float  # kg/m^3 (drives buoyancy + quadratic drag)
    angular_drag: float  # 1/s rotational damping of the medium
    ground_name: str  # surface material label
    ground_friction: float  # mu of the surface
    ground_restitution: float
    # look
    sky_zenith: tuple[float, float, float]
    sky_horizon: tuple[float, float, float]
    fog_color: tuple[float, float, float]
    fog_density: float
    sun_direction: tuple[float, float, float]  # direction *toward* the sun
    sun_color: tuple[float, float, float]
    ground_color: tuple[float, float, float]
    grid_scale: float  # metres per minor grid line
    decor_style: str  # meadow | lunar | mars | lab | reef
    seed: int = 42
    stars: bool = False

    def fact_lines(self) -> list[str]:
        return [
            f"Gravity {self.gravity:.2f} m/s² · {self.medium_name} {self.medium_density:g} kg/m³",
            f"Surface: {self.ground_name} (µ {self.ground_friction:.2f})",
        ]

    def apply_to(self, settings) -> None:
        """Copy this place's real factors into a WorldSettings."""
        settings.gravity = (0.0, -float(self.gravity), 0.0)
        settings.medium_density = float(self.medium_density)
        settings.angular_drag = float(self.angular_drag)
        settings.ground_friction = float(self.ground_friction)
        settings.ground_restitution = float(self.ground_restitution)
        settings.wind_velocity = (0.0, 0.0, 0.0)


ENVIRONMENTS: list[Environment] = [
    Environment(
        id="earth",
        name="Earth Meadow",
        tagline="9.81 m/s² · air · grass & soil",
        gravity=9.81,
        medium_name="Air",
        medium_density=1.225,
        angular_drag=0.12,
        ground_name="Grass & soil",
        ground_friction=0.55,
        ground_restitution=0.18,
        sky_zenith=(0.20, 0.45, 0.85),
        sky_horizon=(0.72, 0.83, 0.94),
        fog_color=(0.72, 0.83, 0.94),
        fog_density=0.008,
        sun_direction=(0.45, 0.75, 0.35),
        sun_color=(1.0, 0.96, 0.88),
        ground_color=(0.32, 0.55, 0.24),
        grid_scale=1.0,
        decor_style="meadow",
        seed=42,
        stars=False,
    ),
    Environment(
        id="moon",
        name="Moon Surface",
        tagline="1.62 m/s² · vacuum · regolith",
        gravity=1.62,
        medium_name="Vacuum",
        medium_density=0.0,
        angular_drag=0.0,
        ground_name="Lunar regolith",
        ground_friction=0.75,
        ground_restitution=0.05,
        sky_zenith=(0.01, 0.01, 0.03),
        sky_horizon=(0.10, 0.11, 0.16),
        fog_color=(0.10, 0.11, 0.16),
        fog_density=0.004,
        sun_direction=(0.55, 0.45, -0.30),
        sun_color=(1.0, 0.99, 0.96),
        ground_color=(0.52, 0.52, 0.54),
        grid_scale=2.0,
        decor_style="lunar",
        seed=7,
        stars=True,
    ),
    Environment(
        id="mars",
        name="Mars Outpost",
        tagline="3.71 m/s² · thin CO₂ · rocky soil",
        gravity=3.71,
        medium_name="Thin CO2 atmosphere",
        medium_density=0.02,
        angular_drag=0.01,
        ground_name="Rocky soil",
        ground_friction=0.65,
        ground_restitution=0.12,
        sky_zenith=(0.45, 0.25, 0.18),
        sky_horizon=(0.85, 0.55, 0.38),
        fog_color=(0.82, 0.52, 0.36),
        fog_density=0.010,
        sun_direction=(0.35, 0.65, 0.45),
        sun_color=(1.0, 0.85, 0.70),
        ground_color=(0.62, 0.32, 0.18),
        grid_scale=2.0,
        decor_style="mars",
        seed=99,
        stars=False,
    ),
    Environment(
        id="lab",
        name="Zero-G Vacuum Lab",
        tagline="0 m/s² · vacuum · polished steel floor",
        gravity=0.0,
        medium_name="Vacuum",
        medium_density=0.0,
        angular_drag=0.0,
        ground_name="Polished steel",
        ground_friction=0.18,
        ground_restitution=0.55,
        sky_zenith=(0.015, 0.02, 0.045),
        sky_horizon=(0.05, 0.07, 0.12),
        fog_color=(0.05, 0.07, 0.12),
        fog_density=0.003,
        sun_direction=(0.30, 0.80, 0.40),
        sun_color=(0.85, 0.92, 1.0),
        ground_color=(0.16, 0.18, 0.22),
        grid_scale=1.0,
        decor_style="lab",
        seed=5,
        stars=True,
    ),
    Environment(
        id="reef",
        name="Shallow Reef",
        tagline="9.81 m/s² · seawater · sand (buoyancy!)",
        gravity=9.81,
        medium_name="Seawater",
        medium_density=1025.0,
        angular_drag=1.40,
        ground_name="Sand",
        ground_friction=0.65,
        ground_restitution=0.08,
        sky_zenith=(0.10, 0.45, 0.55),
        sky_horizon=(0.35, 0.70, 0.72),
        fog_color=(0.22, 0.58, 0.62),
        fog_density=0.038,
        sun_direction=(0.25, 0.85, 0.20),
        sun_color=(0.75, 0.95, 0.90),
        ground_color=(0.76, 0.68, 0.47),
        grid_scale=1.0,
        decor_style="reef",
        seed=1234,
        stars=False,
    ),
]

DEFAULT_ENVIRONMENT = ENVIRONMENTS[0]


def get_environment(env_id: str) -> Environment:
    for env in ENVIRONMENTS:
        if env.id == env_id:
            return env
    return DEFAULT_ENVIRONMENT
