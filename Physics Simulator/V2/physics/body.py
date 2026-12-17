"""
body.py - a V2 rigid body.

One body = one analytic Shape + rigid-body state (position, orientation
quaternion, velocities, mass properties derived from the shape). No mesh is
involved in physics at all, which keeps mass/inertia exact and collisions
closed-form.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from physics.math3d import (
    IDENTITY_M3, IDENTITY_Q, Mat3, Quat, Vec3,
    m_apply, m_apply_transpose, q_integrate, q_norm, q_rotate, q_to_mat3,
    v_add, v_cross, v_len2, v_scale,
)
from physics.shapes import Shape


@dataclass(eq=False)
class RigidBody:
    shape: Shape = field(default_factory=lambda: Shape.sphere())
    position: Vec3 = (0.0, 1.0, 0.0)
    velocity: Vec3 = (0.0, 0.0, 0.0)
    orientation: Quat = IDENTITY_Q
    angular_velocity: Vec3 = (0.0, 0.0, 0.0)
    telemetry_acceleration: Vec3 = (0.0, 0.0, 0.0)
    telemetry_forces: list[tuple[str, Vec3]] = field(default_factory=list, repr=False)
    color: tuple[float, float, float] = (0.35, 0.55, 0.95)
    # real-world material (see physics/materials.py); density is kg/m^3
    material: str = "Plastic"
    texture_kind: str | None = None  # procedural surface texture (render/textures.py)
    density: float = 950.0
    friction: float = 0.45
    restitution: float = 0.35
    is_static: bool = False
    # world-assigned
    id: int = 0
    # derived (kept in sync by _update_mass_properties)
    mass: float = 1.0
    inv_mass: float = 1.0
    inertia_local: Vec3 = (1.0, 1.0, 1.0)
    inv_inertia_local: Vec3 = (1.0, 1.0, 1.0)
    # sleep
    is_asleep: bool = False
    sleep_timer: float = 0.0
    # cached rotation matrix (row-major), refreshed whenever orientation changes
    rotation: Mat3 = field(default=IDENTITY_M3, repr=False)

    def __post_init__(self) -> None:
        self.position = tuple(float(v) for v in self.position)
        self.velocity = tuple(float(v) for v in self.velocity)
        self.angular_velocity = tuple(float(v) for v in self.angular_velocity)
        self.orientation = q_norm(self.orientation)
        self._inv_inertia_isotropic = False
        self._rotation_identity = True
        self._update_mass_properties()
        self.rotation = q_to_mat3(self.orientation)
        self._rotation_identity = abs(self.orientation[0]) < 1e-12 and abs(self.orientation[1]) < 1e-12 and abs(
            self.orientation[2]) < 1e-12

    # -- mass / inertia ------------------------------------------------------
    def _update_mass_properties(self) -> None:
        mass, inertia = self.shape.mass_properties(self.density)
        self.mass = max(mass, 1e-4)
        self.inertia_local = tuple(max(i, 1e-9) for i in inertia)  # type: ignore[assignment]
        if self.is_static:
            self.inv_mass = 0.0
            self.inv_inertia_local = (0.0, 0.0, 0.0)
        else:
            self.inv_mass = 1.0 / self.mass
            self.inv_inertia_local = tuple(1.0 / i for i in self.inertia_local)  # type: ignore[assignment]
        ii = self.inv_inertia_local
        self._inv_inertia_isotropic = abs(ii[0] - ii[1]) < 1e-12 and abs(ii[1] - ii[2]) < 1e-12

    def inv_inertia_apply(self, v: Vec3) -> Vec3:
        """World-space inverse inertia tensor applied to a vector."""
        if self.is_static or self.is_asleep:
            return (0.0, 0.0, 0.0)
        ii = self.inv_inertia_local
        if getattr(self, "_inv_inertia_isotropic", False):
            s = ii[0]
            return (v[0] * s, v[1] * s, v[2] * s)
        if getattr(self, "_rotation_identity", False):
            return (v[0] * ii[0], v[1] * ii[1], v[2] * ii[2])
        local = m_apply_transpose(self.rotation, v)
        scaled = (local[0] * ii[0], local[1] * ii[1], local[2] * ii[2])
        return m_apply(self.rotation, scaled)

    def set_static(self, value: bool) -> None:
        self.is_static = bool(value)
        if self.is_static:
            self.velocity = (0.0, 0.0, 0.0)
            self.angular_velocity = (0.0, 0.0, 0.0)
        self._update_mass_properties()
        self.wake()

    def set_shape(self, shape: Shape) -> None:
        self.shape = shape
        self._update_mass_properties()
        self.wake()

    def set_density(self, density: float) -> None:
        self.density = max(float(density), 1e-4)
        self._update_mass_properties()
        self.wake()

    # -- transforms ----------------------------------------------------------
    def set_orientation(self, q: Quat) -> None:
        self.orientation = q_norm(q)
        self.rotation = q_to_mat3(self.orientation)
        o = self.orientation
        self._rotation_identity = abs(o[0]) < 1e-12 and abs(o[1]) < 1e-12 and abs(o[2]) < 1e-12

    def local_to_world(self, p: Vec3) -> Vec3:
        return v_add(m_apply(self.rotation, p), self.position)

    def world_to_local(self, p: Vec3) -> Vec3:
        return m_apply_transpose(self.rotation,
                                 (p[0] - self.position[0], p[1] - self.position[1], p[2] - self.position[2]))

    def box_axes(self) -> tuple[Vec3, Vec3, Vec3]:
        """World directions of the local X/Y/Z axes (columns of R)."""
        m = self.rotation
        return ((m[0], m[3], m[6]), (m[1], m[4], m[7]), (m[2], m[5], m[8]))

    def aabb(self) -> tuple[Vec3, Vec3]:
        lo, hi = self.shape.local_aabb()
        # for a sphere the local AABB is exact after rotation (uniform)
        if self.shape.kind == "sphere":
            r = self.shape.radius
            p = self.position
            return (p[0] - r, p[1] - r, p[2] - r), (p[0] + r, p[1] + r, p[2] + r)
        mins = [float("inf")] * 3
        maxs = [float("-inf")] * 3
        for x in (lo[0], hi[0]):
            for y in (lo[1], hi[1]):
                for z in (lo[2], hi[2]):
                    w = self.local_to_world((x, y, z))
                    for i in range(3):
                        if w[i] < mins[i]:
                            mins[i] = w[i]
                        if w[i] > maxs[i]:
                            maxs[i] = w[i]
        return (mins[0], mins[1], mins[2]), (maxs[0], maxs[1], maxs[2])

    # -- dynamics ------------------------------------------------------------
    @property
    def is_dynamic(self) -> bool:
        return not self.is_static

    def wake(self) -> None:
        self.is_asleep = False
        self.sleep_timer = 0.0

    def sleep(self) -> None:
        self.is_asleep = True
        self.velocity = (0.0, 0.0, 0.0)
        self.angular_velocity = (0.0, 0.0, 0.0)
        self.sleep_timer = 0.0

    def velocity_at_point(self, point: Vec3) -> Vec3:
        r = (point[0] - self.position[0], point[1] - self.position[1], point[2] - self.position[2])
        return v_add(self.velocity, v_cross(self.angular_velocity, r))

    def apply_impulse_at(self, impulse: Vec3, point: Vec3, wake: bool = True) -> None:
        if self.is_static or self.inv_mass == 0.0:
            return
        if self.is_asleep:
            if not wake:
                return
            self.wake()
        self.velocity = v_add(self.velocity, v_scale(impulse, self.inv_mass))
        r = (point[0] - self.position[0], point[1] - self.position[1], point[2] - self.position[2])
        ang = self.inv_inertia_apply(v_cross(r, impulse))
        self.angular_velocity = v_add(self.angular_velocity, ang)

    def apply_acceleration(self, accel: Vec3, dt: float, angular_drag: float) -> None:
        """Velocity update from a total acceleration (gravity net of buoyancy,
        spring forces and medium drag are all folded into ``accel`` by the
        world). Rotational damping of the medium is applied here."""
        if self.is_static or self.is_asleep:
            return
        self.velocity = v_add(self.velocity, v_scale(accel, dt))
        if angular_drag > 0.0:
            f = math.exp(-angular_drag * dt)
            self.angular_velocity = v_scale(self.angular_velocity, f)

    def apply_impulse_r(self, impulse: Vec3, r: Vec3) -> None:
        """Solver fast path: impulse at a point whose offset r from the
        centre is already known (no wake, no point subtraction). Sleeping
        and static bodies are immovable here by design."""
        if self.is_static or self.is_asleep or self.inv_mass == 0.0:
            return
        im = self.inv_mass
        v = self.velocity
        self.velocity = (v[0] + impulse[0] * im, v[1] + impulse[1] * im, v[2] + impulse[2] * im)
        torque = (
            r[1] * impulse[2] - r[2] * impulse[1],
            r[2] * impulse[0] - r[0] * impulse[2],
            r[0] * impulse[1] - r[1] * impulse[0],
        )
        ang = self.inv_inertia_apply(torque)
        w = self.angular_velocity
        self.angular_velocity = (w[0] + ang[0], w[1] + ang[1], w[2] + ang[2])

    def velocity_at_r(self, r: Vec3) -> Vec3:
        w = self.angular_velocity
        return (
            self.velocity[0] + w[1] * r[2] - w[2] * r[1],
            self.velocity[1] + w[2] * r[0] - w[0] * r[2],
            self.velocity[2] + w[0] * r[1] - w[1] * r[0],
        )

    def integrate_positions(self, dt: float) -> None:
        if self.is_static or self.is_asleep:
            return
        self.position = v_add(self.position, v_scale(self.velocity, dt))
        if v_len2(self.angular_velocity) > 1e-18:
            self.set_orientation(q_integrate(self.orientation, self.angular_velocity, dt))

    # -- capsule helpers -----------------------------------------------------
    def capsule_axis_endpoints(self) -> tuple[Vec3, Vec3]:
        hh = self.shape.half_height
        return self.local_to_world((0.0, -hh, 0.0)), self.local_to_world((0.0, hh, 0.0))

    # -- speed helpers -------------------------------------------------------
    def linear_speed2(self) -> float:
        return v_len2(self.velocity)

    def angular_speed2(self) -> float:
        return v_len2(self.angular_velocity)

    # -- serialisation -------------------------------------------------------
    def to_dict(self) -> dict:
        return {
            "shape": self.shape.to_dict(),
            "position": list(self.position),
            "velocity": list(self.velocity),
            "orientation": list(self.orientation),
            "angular_velocity": list(self.angular_velocity),
            "color": list(self.color),
            "material": self.material,
            "texture_kind": self.texture_kind,
            "density": self.density,
            "friction": self.friction,
            "restitution": self.restitution,
            "is_static": self.is_static,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "RigidBody":
        body = cls(
            shape=Shape.from_dict(d.get("shape", {})),
            position=tuple(float(v) for v in d.get("position", (0.0, 1.0, 0.0))),
            velocity=tuple(float(v) for v in d.get("velocity", (0.0, 0.0, 0.0))),
            orientation=q_norm(tuple(float(v) for v in d.get("orientation", IDENTITY_Q))),  # type: ignore[arg-type]
            angular_velocity=tuple(float(v) for v in d.get("angular_velocity", (0.0, 0.0, 0.0))),
            color=tuple(float(v) for v in d.get("color", (0.35, 0.55, 0.95))),  # type: ignore[arg-type]
            material=str(d.get("material", "Plastic")),
            texture_kind=d.get("texture_kind"),
            density=float(d.get("density", 950.0)),
            friction=float(d.get("friction", 0.45)),
            restitution=float(d.get("restitution", 0.35)),
            is_static=bool(d.get("is_static", False)),
        )
        return body

    def describe(self) -> str:
        names = {"sphere": "Sphere", "box": "Box", "capsule": "Capsule"}
        return f"{names.get(self.shape.kind, self.shape.kind)} #{self.id}"
