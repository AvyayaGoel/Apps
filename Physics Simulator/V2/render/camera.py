"""
camera.py - damped orbit camera.

The goal values (target/azimuth/elevation/distance) are what input edits;
the current values ease toward them every frame, which gives the smooth,
weighty camera feel without any animation machinery. Presets (iso/top/front)
and focus-it are one-liners on top.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from physics.math3d import (
    UP, Vec3, clamp, mat4_look_at, mat4_perspective, v_add, v_cross, v_norm, v_scale, v_sub,
)


@dataclass
class OrbitCamera:
    target: Vec3 = (0.0, 1.0, 0.0)
    azimuth_deg: float = 38.0
    elevation_deg: float = 26.0
    distance: float = 15.0
    fov_deg: float = 50.0

    goal_target: Vec3 = field(default=(0.0, 1.0, 0.0))
    goal_azimuth_deg: float = 38.0
    goal_elevation_deg: float = 26.0
    goal_distance: float = 15.0

    def __post_init__(self) -> None:
        self.goal_target = tuple(self.target)  # type: ignore[assignment]
        self.goal_azimuth_deg = self.azimuth_deg
        self.goal_elevation_deg = self.elevation_deg
        self.goal_distance = self.distance

    # -- derived frame --------------------------------------------------------
    def eye(self) -> Vec3:
        az = math.radians(self.azimuth_deg)
        el = math.radians(self.elevation_deg)
        off = (
            math.cos(el) * math.sin(az),
            math.sin(el),
            math.cos(el) * math.cos(az),
        )
        return v_add(self.target, v_scale(off, self.distance))

    def basis(self) -> tuple[Vec3, Vec3, Vec3]:
        """(forward, right, up) - forward points from eye toward target."""
        forward = v_norm(v_sub(self.target, self.eye()))
        helper = UP if abs(forward[1]) < 0.999 else (0.0, 0.0, 1.0)
        right = v_norm(v_cross(forward, helper))
        up = v_cross(right, forward)
        return forward, right, up

    def view_matrix(self) -> tuple[float, ...]:
        _, _, up = self.basis()
        return mat4_look_at(self.eye(), self.target, up)

    def projection_matrix(self, aspect: float) -> tuple[float, ...]:
        return mat4_perspective(self.fov_deg, aspect, 0.1, 400.0)

    def ray(self, ndc_x: float, ndc_y: float, aspect: float) -> tuple[Vec3, Vec3]:
        forward, right, up = self.basis()
        t = math.tan(math.radians(self.fov_deg) * 0.5)
        direction = v_norm(
            v_add(forward, v_add(v_scale(right, ndc_x * t * aspect), v_scale(up, ndc_y * t)))
        )
        return self.eye(), direction

    # -- goal manipulation ------------------------------------------------------
    def orbit(self, dx_px: float, dy_px: float) -> None:
        # Dragging right/down orbits the camera right/down around the
        # target (scene appears to rotate the opposite way, like Unity).
        self.goal_azimuth_deg -= dx_px * 0.28
        self.goal_elevation_deg = clamp(self.goal_elevation_deg - dy_px * 0.22, -5.0, 88.0)

    def pan(self, dx_px: float, dy_px: float) -> None:
        _, right, up = self.basis()
        k = self.goal_distance * 0.0016
        move = v_add(v_scale(right, -dx_px * k), v_scale(up, dy_px * k))
        self.goal_target = (
            clamp(self.goal_target[0] + move[0], -60.0, 60.0),
            clamp(self.goal_target[1] + move[1], 0.0, 40.0),
            clamp(self.goal_target[2] + move[2], -60.0, 60.0),
        )

    def zoom(self, factor: float) -> None:
        self.goal_distance = clamp(self.goal_distance * factor, 3.0, 90.0)

    def set_view(self, name: str) -> None:
        if name == "top":
            self.goal_elevation_deg = 88.0
            self.goal_azimuth_deg = 0.0
        elif name == "front":
            self.goal_elevation_deg = 10.0
            self.goal_azimuth_deg = 0.0
        else:  # iso
            self.goal_elevation_deg = 26.0
            self.goal_azimuth_deg = 38.0

    def focus(self, point: Vec3, distance: float | None = None) -> None:
        self.goal_target = (float(point[0]), float(point[1]), float(point[2]))
        if distance is not None:
            self.goal_distance = clamp(distance, 3.0, 90.0)

    def snap(self) -> None:
        self.target = self.goal_target
        self.azimuth_deg = self.goal_azimuth_deg
        self.elevation_deg = self.goal_elevation_deg
        self.distance = self.goal_distance

    def update(self, dt: float) -> None:
        if dt <= 0.0:
            return
        k = 1.0 - math.exp(-14.0 * dt)
        # azimuth wraps at +/-180
        diff = (self.goal_azimuth_deg - self.azimuth_deg + 180.0) % 360.0 - 180.0
        self.azimuth_deg += diff * k
        self.elevation_deg += (self.goal_elevation_deg - self.elevation_deg) * k
        self.distance += (self.goal_distance - self.distance) * k
        t = self.target
        g = self.goal_target
        self.target = (t[0] + (g[0] - t[0]) * k, t[1] + (g[1] - t[1]) * k, t[2] + (g[2] - t[2]) * k)
