"""
world.py - the V2 simulation step.

Pipeline per substep (fixed 120 Hz, decoupled from render rate):
  1. forces      - gravity + wind + springs, integrated into velocity
  2. integrate   - positions/orientations move
  3. broadphase  - spatial hash for dynamic bodies, brute force vs statics
  4. narrowphase - analytic contacts (collisions.py) + ground plane
  5. solve       - sequential impulses, 10-16 iterations, warm-started from
                   last step's accumulated impulses, Baumgarte penetration
                   bias (position correction lives in the velocity solve,
                   split by the accumulated-impulse clamp), Coulomb friction
  6. sleep       - bodies that stay slow *and* in contact fall asleep and
                   stop costing anything; a hard impact or a structural
                   change (delete/move/resize) wakes them

Sleeping bodies are treated as immovable by the solver unless hit hard
(impact velocity > 1 m/s), which is what lets a stack actually settle:
the bottom body sleeps, the ones above rest on it, quieten down, and sleep.
"""
from __future__ import annotations

import logging
import math
import os
import time
from array import array
from dataclasses import dataclass

logger = logging.getLogger(__name__)

try:  # optional C++ accelerator (native/fast_engine.cpp, built by build_fast.ps1)
    import fastphysics
except Exception:  # not built (e.g. fresh checkout) - Python solver is used
    fastphysics = None  # type: ignore[assignment]

_KIND_TO_INT = {"sphere": 0, "box": 1, "capsule": 2}

from physics.body import RigidBody
from physics.collisions import Contact, collide_ground, collide_pair
from physics.math3d import Vec3, clamp, v_add, v_cross, v_dot, v_len, v_norm, v_scale, v_sub
from physics.shapes import Shape

FIXED_DT = 1.0 / 120.0
SPRING_DEFAULT_LENGTH = 2.4
SPRING_COIL_RADIUS = 0.30
SPRING_END_RADIUS = 0.10
SLOP = 0.004  # penetration allowed before position correction kicks in
BAUMGARTE = 0.22  # fraction of excess penetration corrected per substep
MAX_BIAS_SPEED = 4.0  # m/s, caps Baumgarte/restitution target velocity
REST_VELOCITY_THRESHOLD = 1.0  # below this impact speed, no bounce (kills jitter)
WAKE_IMPACT_SPEED = 1.0


@dataclass
class WorldSettings:
    """Live world factors. Defaults are Earth-like; switching place copies
    that place's real values in (see physics/environments.py)."""
    gravity: Vec3 = (0.0, -9.81, 0.0)  # m/s^2
    ground_friction: float = 0.55  # surface mu
    ground_restitution: float = 0.18
    medium_density: float = 1.225  # kg/m^3: air 1.225, vacuum 0, seawater 1025
    angular_drag: float = 0.12  # 1/s rotational damping of the medium
    wind_velocity: Vec3 = (0.0, 0.0, 0.0)  # medium velocity, m/s
    solver_iterations: int = 8
    time_scale: float = 1.0
    sleep_enabled: bool = True

    def to_dict(self) -> dict:
        return {
            "gravity": list(self.gravity),
            "ground_friction": self.ground_friction,
            "ground_restitution": self.ground_restitution,
            "medium_density": self.medium_density,
            "angular_drag": self.angular_drag,
            "wind_velocity": list(self.wind_velocity),
            "solver_iterations": self.solver_iterations,
            "time_scale": self.time_scale,
            "sleep_enabled": self.sleep_enabled,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "WorldSettings":
        return cls(
            gravity=tuple(float(v) for v in d.get("gravity", (0.0, -9.81, 0.0))),  # type: ignore[arg-type]
            ground_friction=float(d.get("ground_friction", 0.55)),
            ground_restitution=float(d.get("ground_restitution", 0.18)),
            medium_density=float(d.get("medium_density", 1.225)),
            angular_drag=float(d.get("angular_drag", 0.12)),
            wind_velocity=tuple(float(v) for v in d.get("wind_velocity", (0.0, 0.0, 0.0))),  # type: ignore[arg-type]
            solver_iterations=int(d.get("solver_iterations", 8)),
            time_scale=float(d.get("time_scale", 1.0)),
            sleep_enabled=bool(d.get("sleep_enabled", True)),
        )


@dataclass(slots=True)
class Spring:
    a_id: int | None
    b_id: int | None
    rest_length: float
    stiffness: float = 30.0  # N/m (times inv-mass gives accel)
    damping: float = 0.8
    enabled: bool = True
    id: int = 0
    a_position: Vec3 = (0.0, 0.0, 0.0)
    b_position: Vec3 = (0.0, 0.0, 0.0)
    a_local: Vec3 = (0.0, 0.0, 0.0)
    b_local: Vec3 = (0.0, 0.0, 0.0)

    def measure(self, a: RigidBody, b: RigidBody) -> tuple[float, float, Vec3]:
        """Return extension, signed elastic tension, and net force on endpoint B."""
        return self.measure_points(a.position, a.velocity, b.position, b.velocity)

    def measure_points(self, a_position: Vec3, a_velocity: Vec3,
                       b_position: Vec3, b_velocity: Vec3) -> tuple[float, float, Vec3]:
        delta = v_sub(b_position, a_position)
        distance = v_len(delta)
        extension = distance - self.rest_length
        tension = self.stiffness * extension
        if not self.enabled:
            return extension, 0.0, (0.0, 0.0, 0.0)
        if distance < 1e-9:
            return extension, tension, (0.0, 0.0, 0.0)
        direction = v_scale(delta, 1.0 / distance)
        relative_speed = v_dot(v_sub(b_velocity, a_velocity), direction)
        force_magnitude = tension + self.damping * relative_speed
        force_on_b = v_scale(direction, -force_magnitude)
        return extension, tension, force_on_b

    def to_dict(self) -> dict:
        return {
            "a_id": self.a_id, "b_id": self.b_id,
            "rest_length": self.rest_length,
            "stiffness": self.stiffness, "damping": self.damping,
            "enabled": self.enabled,
            "a_position": list(self.a_position), "b_position": list(self.b_position),
            "a_local": list(self.a_local), "b_local": list(self.b_local),
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Spring":
        return cls(
            a_id=int(d["a_id"]) if d.get("a_id") is not None else None,
            b_id=int(d["b_id"]) if d.get("b_id") is not None else None,
            rest_length=float(d.get("rest_length", 1.0)),
            stiffness=float(d.get("stiffness", 30.0)),
            damping=float(d.get("damping", 0.8)),
            enabled=bool(d.get("enabled", True)),
            a_position=tuple(float(v) for v in d.get("a_position", (0.0, 0.0, 0.0))),
            b_position=tuple(float(v) for v in d.get("b_position", (0.0, 0.0, 0.0))),
            a_local=tuple(float(v) for v in d.get("a_local", (0.0, 0.0, 0.0))),
            b_local=tuple(float(v) for v in d.get("b_local", (0.0, 0.0, 0.0))),
        )


@dataclass(slots=True)
class _Prepared:
    a: RigidBody
    b: RigidBody
    point: Vec3
    normal: Vec3
    t1: Vec3
    t2: Vec3
    mass_n: float
    mass_t1: float
    mass_t2: float
    friction: float
    bias: float
    key: tuple
    ra: Vec3 = (0.0, 0.0, 0.0)
    rb: Vec3 = (0.0, 0.0, 0.0)
    inv_mass_sum: float = 0.0
    acc_n: float = 0.0
    acc_t1: float = 0.0
    acc_t2: float = 0.0


class PhysicsWorld:
    def __init__(self, settings: WorldSettings | None = None, prefer_fast: bool = True) -> None:
        self.settings = settings or WorldSettings()
        self.bodies: list[RigidBody] = []
        self.springs: list[Spring] = []
        self._next_id = 1
        self._next_spring_id = 1
        self._accumulator = 0.0
        self.sim_time = 0.0
        self._warm: dict[tuple, tuple[float, float, float]] = {}
        # stats (read by the UI status bar)
        self.last_phys_ms = 0.0
        self.last_contact_count = 0
        self.step_count = 0
        # static ground proxy (never moves; only used as contact partner B)
        self._ground = RigidBody(
            shape=Shape.box(60.0, 0.5, 60.0),
            position=(0.0, -0.5, 0.0),
            is_static=True,
        )
        self._ground.id = -1
        # optional C++ engine (same algorithms, native speed); the Python
        # solver below remains the fallback if the extension is absent
        self._fast_engine = None
        self._use_fast = False
        if prefer_fast and fastphysics is not None and not os.environ.get("PHYSICS_NO_FAST"):
            try:
                self._fast_engine = fastphysics.Engine()
                self._use_fast = True
                logger.debug("Using C++ fastphysics engine")
            except Exception:
                logger.exception("fastphysics.Engine() failed; using Python solver")
                self._fast_engine = None
                self._use_fast = False

    @property
    def using_fast_engine(self) -> bool:
        return self._use_fast

    # -------------------------------------------------------------- management
    def add_body(self, body: RigidBody) -> RigidBody:
        body.id = self._next_id
        self._next_id += 1
        self.bodies.append(body)
        return body

    def get_body(self, body_id: int) -> RigidBody | None:
        for b in self.bodies:
            if b.id == body_id:
                return b
        return None

    def remove_body(self, body: RigidBody) -> None:
        for spring in self.springs:
            for endpoint in ("a", "b"):
                if getattr(spring, f"{endpoint}_id") == body.id:
                    position, _velocity = self.spring_endpoint_state(spring, endpoint)
                    setattr(spring, f"{endpoint}_position", position)
                    setattr(spring, f"{endpoint}_id", None)
                    setattr(spring, f"{endpoint}_local", (0.0, 0.0, 0.0))
        if body in self.bodies:
            self.bodies.remove(body)
        # a sleeping body may have been resting on the removed one
        self.wake_all()

    def wake_all(self) -> None:
        for b in self.bodies:
            if b.is_asleep:
                b.wake()

    def add_spring(self, spring: Spring) -> Spring:
        spring.id = self._next_spring_id
        self._next_spring_id += 1
        for endpoint in ("a", "b"):
            body_id = getattr(spring, f"{endpoint}_id")
            body = self.get_body(body_id) if body_id is not None else None
            if body is None:
                setattr(spring, f"{endpoint}_id", None)
                setattr(spring, f"{endpoint}_local", (0.0, 0.0, 0.0))
            else:
                position = body.local_to_world(getattr(spring, f"{endpoint}_local"))
                setattr(spring, f"{endpoint}_position", position)
        self.springs.append(spring)
        for body_id in (spring.a_id, spring.b_id):
            body = self.get_body(body_id) if body_id is not None else None
            if body is not None:
                body.wake()
        return spring

    def spring_endpoint_state(self, spring: Spring, endpoint: str) -> tuple[Vec3, Vec3]:
        if endpoint not in ("a", "b"):
            raise ValueError(f"Unknown spring endpoint: {endpoint}")
        body_id = getattr(spring, f"{endpoint}_id")
        body = self.get_body(body_id) if body_id is not None else None
        if body is None:
            return getattr(spring, f"{endpoint}_position"), (0.0, 0.0, 0.0)
        point = body.local_to_world(getattr(spring, f"{endpoint}_local"))
        return point, body.velocity_at_point(point)

    def connect_spring_endpoint(self, spring: Spring, endpoint: str,
                                body: RigidBody, position: Vec3) -> None:
        if spring not in self.springs or body not in self.bodies:
            return
        if endpoint not in ("a", "b"):
            raise ValueError(f"Unknown spring endpoint: {endpoint}")
        setattr(spring, f"{endpoint}_id", body.id)
        setattr(spring, f"{endpoint}_position", position)
        setattr(spring, f"{endpoint}_local", body.world_to_local(position))
        body.wake()

    def disconnect_spring(self, spring: Spring) -> None:
        if spring not in self.springs:
            return
        for endpoint in ("a", "b"):
            position, _velocity = self.spring_endpoint_state(spring, endpoint)
            setattr(spring, f"{endpoint}_position", position)
            setattr(spring, f"{endpoint}_id", None)
            setattr(spring, f"{endpoint}_local", (0.0, 0.0, 0.0))
        self.wake_all()

    def remove_spring(self, spring: Spring) -> None:
        if spring in self.springs:
            self.springs.remove(spring)

    def clear(self) -> None:
        self.bodies = []
        self.springs = []
        self._warm.clear()
        self._accumulator = 0.0
        self.sim_time = 0.0
        self.step_count = 0
        if self._use_fast and fastphysics is not None:
            self._fast_engine = fastphysics.Engine()  # reset native accumulator/warm cache

    def stats(self) -> dict:
        awake = sum(1 for b in self.bodies if not b.is_static and not b.is_asleep)
        asleep = sum(1 for b in self.bodies if b.is_asleep)
        return {
            "bodies": len(self.bodies),
            "awake": awake,
            "asleep": asleep,
            "contacts": self.last_contact_count,
            "phys_ms": self.last_phys_ms,
            "sim_time": self.sim_time,
        }

    # ------------------------------------------------------------ broadphase
    def _broadphase_pairs(self) -> list[tuple[RigidBody, RigidBody]]:
        pairs: set[tuple[int, int]] = set()
        by_id = {b.id: b for b in self.bodies}
        dynamic = [b for b in self.bodies if not b.is_static]
        statics = [b for b in self.bodies if b.is_static]

        _aabb_cache: dict[int, tuple] = {}

        def get_aabb(body: RigidBody):
            cached = _aabb_cache.get(body.id)
            if cached is None:
                cached = body.aabb()
                _aabb_cache[body.id] = cached
            return cached

        def overlaps(x_body: RigidBody, y_body: RigidBody) -> bool:
            alo, ahi = get_aabb(x_body)
            blo, bhi = get_aabb(y_body)
            return (
                    alo[0] <= bhi[0] and blo[0] <= ahi[0]
                    and alo[1] <= bhi[1] and blo[1] <= ahi[1]
                    and alo[2] <= bhi[2] and blo[2] <= ahi[2]
            )

        if dynamic:
            max_r = max(b.shape.bounding_radius() for b in dynamic)
            cell = clamp(2.0 * max_r, 1.0, 4.0)
            grid: dict[tuple[int, int, int], list[int]] = {}
            for b in dynamic:
                lo, hi = get_aabb(b)
                c0 = (math.floor(lo[0] / cell), math.floor(lo[1] / cell), math.floor(lo[2] / cell))
                c1 = (math.floor(hi[0] / cell), math.floor(hi[1] / cell), math.floor(hi[2] / cell))
                # guard against absurd cell counts for giant bodies
                if (c1[0] - c0[0] + 1) * (c1[1] - c0[1] + 1) * (c1[2] - c0[2] + 1) > 512:
                    continue
                for cx in range(c0[0], c1[0] + 1):
                    for cy in range(c0[1], c1[1] + 1):
                        for cz in range(c0[2], c1[2] + 1):
                            grid.setdefault((cx, cy, cz), []).append(b.id)
            for ids in grid.values():
                if len(ids) < 2:
                    continue
                ids.sort()
                for i in range(len(ids)):
                    for j in range(i + 1, len(ids)):
                        pairs.add((ids[i], ids[j]))

        out: list[tuple[RigidBody, RigidBody]] = []
        for ia, ib in pairs:
            a, b = by_id[ia], by_id[ib]
            if a.is_asleep and b.is_asleep:
                continue
            if overlaps(a, b):
                out.append((a, b))
        # dynamic vs static (statics are few; brute force is fine and exact)
        for d in dynamic:
            for s in statics:
                if s.id == d.id:
                    continue
                if d.is_asleep and s.is_asleep:
                    continue
                if overlaps(d, s):
                    pair = (d, s) if d.id < s.id else (s, d)
                    out.append(pair)
        return out

    @staticmethod
    def _aabbs_overlap(a: RigidBody, b: RigidBody) -> bool:
        alo, ahi = a.aabb()
        blo, bhi = b.aabb()
        return (
                alo[0] <= bhi[0] and blo[0] <= ahi[0]
                and alo[1] <= bhi[1] and blo[1] <= ahi[1]
                and alo[2] <= bhi[2] and blo[2] <= ahi[2]
        )

    # ----------------------------------------------------------------- solver
    def _prepare(self, a: RigidBody, b: RigidBody, c: Contact, dt: float) -> _Prepared | None:
        n = c.normal
        # tangent basis
        chosen = (1.0, 0.0, 0.0) if abs(n[0]) < 0.9 else (0.0, 1.0, 0.0)
        t1 = v_norm(v_cross(n, chosen))
        t2 = v_cross(n, t1)

        ra = v_sub(c.point, a.position)
        rb = v_sub(c.point, b.position)

        def eff_mass(direction: Vec3) -> float:
            denom = 0.0
            for body, r in ((a, ra), (b, rb)):
                if body.is_static or body.is_asleep:
                    continue
                ang = body.inv_inertia_apply(v_cross(r, direction))
                denom += body.inv_mass + v_dot(direction, v_cross(ang, r))
            return 1.0 / denom if denom > 1e-12 else 0.0

        mass_n = eff_mass(n)
        if mass_n <= 0.0:
            return None
        is_ground = b is self._ground or a is self._ground
        if is_ground:
            body = a if b is self._ground else b
            friction = math.sqrt(max(body.friction, 0.0) * max(self.settings.ground_friction, 0.0))
            restitution = max(body.restitution, self.settings.ground_restitution)
        else:
            friction = math.sqrt(max(a.friction, 0.0) * max(b.friction, 0.0))
            restitution = max(a.restitution, b.restitution)

        rel = v_sub(b.velocity_at_point(c.point), a.velocity_at_point(c.point))
        vn0 = v_dot(rel, n)
        baum = (BAUMGARTE / dt) * max(0.0, c.penetration - SLOP)
        rest_target = -restitution * vn0 if vn0 < -REST_VELOCITY_THRESHOLD else 0.0
        bias = min(max(baum, rest_target), MAX_BIAS_SPEED)
        key = (a.id, b.id, c.feature)
        inv_sum = (0.0 if (a.is_static or a.is_asleep) else a.inv_mass) + (
            0.0 if (b.is_static or b.is_asleep) else b.inv_mass)
        pc = _Prepared(
            a=a, b=b, point=c.point, normal=n, t1=t1, t2=t2,
            mass_n=mass_n, mass_t1=eff_mass(t1), mass_t2=eff_mass(t2),
            friction=friction, bias=bias, key=key, ra=ra, rb=rb, inv_mass_sum=inv_sum,
        )
        warm = self._warm.get(key)
        if warm is not None:
            pc.acc_n, pc.acc_t1, pc.acc_t2 = warm
            self._apply(pc, v_add(v_add(v_scale(n, pc.acc_n), v_scale(t1, pc.acc_t1)), v_scale(t2, pc.acc_t2)))
        return pc

    @staticmethod
    def _apply(pc: _Prepared, impulse: Vec3) -> None:
        pc.a.apply_impulse_r(v_scale(impulse, -1.0), pc.ra)
        pc.b.apply_impulse_r(impulse, pc.rb)

    def _solve(self, contacts: list[_Prepared]) -> None:
        # Sequential impulses. Relative velocity at the contact point is
        # recomputed from live body velocities before the normal solve and
        # again before each tangent solve - approximating it from the last
        # impulse ignores angular coupling and pumps energy into rocking
        # stacks. Iterations stop early once corrections are negligible.
        def rel_at(pc: _Prepared) -> Vec3:
            av = pc.a.velocity_at_r(pc.ra)
            bv = pc.b.velocity_at_r(pc.rb)
            return (bv[0] - av[0], bv[1] - av[1], bv[2] - av[2])

        iterations = max(1, self.settings.solver_iterations)
        if len(contacts) >= 40:
            iterations = min(iterations, 6)  # big piles: warm starts carry it
        for _ in range(iterations):
            max_vel_delta = 0.0
            for pc in contacts:
                rel = rel_at(pc)
                n = pc.normal
                vn = rel[0] * n[0] + rel[1] * n[1] + rel[2] * n[2]
                lam = pc.mass_n * (pc.bias - vn)
                new_acc = pc.acc_n + lam
                if new_acc < 0.0:
                    new_acc = 0.0
                delta = new_acc - pc.acc_n
                pc.acc_n = new_acc
                if delta != 0.0:
                    self._apply(pc, v_scale(n, delta))
                    corr = abs(delta * pc.inv_mass_sum)
                    if corr > max_vel_delta:
                        max_vel_delta = corr
                # friction along both tangents, vector-clamped to mu * acc_n
                max_f = pc.friction * pc.acc_n
                if max_f > 0.0 and pc.mass_t1 > 0.0:
                    rel = rel_at(pc)
                    for idx, (tangent, mass_t, is_t1) in enumerate(
                            ((pc.t1, pc.mass_t1, True), (pc.t2, pc.mass_t2, False))
                    ):
                        if mass_t <= 0.0:
                            continue
                        acc_t = pc.acc_t1 if is_t1 else pc.acc_t2
                        vt = rel[0] * tangent[0] + rel[1] * tangent[1] + rel[2] * tangent[2]
                        lam_t = mass_t * (-vt)
                        new_t = acc_t + lam_t
                        if new_t > max_f:
                            new_t = max_f
                        elif new_t < -max_f:
                            new_t = -max_f
                        d_t = new_t - acc_t
                        if d_t != 0.0:
                            if is_t1:
                                pc.acc_t1 = new_t
                            else:
                                pc.acc_t2 = new_t
                            self._apply(pc, v_scale(tangent, d_t))
                            corr_t = abs(d_t * pc.inv_mass_sum)
                            if corr_t > max_vel_delta:
                                max_vel_delta = corr_t
                            if idx == 0:
                                rel = rel_at(pc)
                    mag = math.hypot(pc.acc_t1, pc.acc_t2)
                    if mag > max_f and mag > 1e-12:
                        scale = max_f / mag
                        pc.acc_t1 *= scale
                        pc.acc_t2 *= scale
            if max_vel_delta < 1e-3:
                break

    # ------------------------------------------------------------------- step
    def _spring_loads(self, by_id: dict[int, RigidBody]) -> tuple[dict[int, Vec3], dict[int, Vec3]]:
        spring_accel: dict[int, Vec3] = {}
        spring_torque: dict[int, Vec3] = {}
        for spring in self.springs:
            if not spring.enabled:
                continue
            a_position, a_velocity = self.spring_endpoint_state(spring, "a")
            b_position, b_velocity = self.spring_endpoint_state(spring, "b")
            _extension, _tension, force_on_b = spring.measure_points(
                a_position, a_velocity, b_position, b_velocity)
            for endpoint, point, force in (
                    ("a", a_position, v_scale(force_on_b, -1.0)),
                    ("b", b_position, force_on_b)):
                body_id = getattr(spring, f"{endpoint}_id")
                body = by_id.get(body_id) if body_id is not None else None
                if body is None or body.is_static:
                    continue
                if body.is_asleep and v_len(force) > 1e-8:
                    body.wake()
                spring_accel[body.id] = v_add(
                    spring_accel.get(body.id, (0.0, 0.0, 0.0)), v_scale(force, body.inv_mass))
                torque = v_cross(v_sub(point, body.position), force)
                spring_torque[body.id] = v_add(spring_torque.get(body.id, (0.0, 0.0, 0.0)), torque)
        return spring_accel, spring_torque

    def _spring_accelerations(self, by_id: dict[int, RigidBody]) -> dict[int, Vec3]:
        return self._spring_loads(by_id)[0]

    def _force_components(self, body: RigidBody, spring_accel: Vec3) -> list[tuple[str, Vec3]]:
        cfg = self.settings
        gravity = v_scale(cfg.gravity, body.mass)
        rho_body = max(body.density, 1.0)
        buoyancy = v_scale(gravity, -cfg.medium_density / rho_body)
        components = [("Gravity", gravity), ("Buoyancy", buoyancy)]

        if cfg.medium_density > 0.0:
            relative_velocity = v_sub(body.velocity, cfg.wind_velocity)
            speed = v_len(relative_velocity)
            if speed > 1e-9:
                drag = v_scale(
                    relative_velocity,
                    -0.5 * cfg.medium_density * body.shape.drag_coefficient()
                    * body.shape.frontal_area() * speed,
                )
                components.append(("Medium drag", drag))

        spring_force = v_scale(spring_accel, body.mass)
        components.append(("Spring", spring_force))
        return [(name, force) for name, force in components if v_len(force) > 1e-6]

    def _update_motion_telemetry(self, previous_velocities: dict[int, Vec3], elapsed: float) -> None:
        if elapsed <= 0.0:
            return
        spring_accels = self._spring_accelerations({body.id: body for body in self.bodies})
        for body in self.bodies:
            previous = previous_velocities.get(body.id, body.velocity)
            body.telemetry_acceleration = v_scale(v_sub(body.velocity, previous), 1.0 / elapsed)
            forces = self._force_components(body, spring_accels.get(body.id, (0.0, 0.0, 0.0)))
            known_force = (0.0, 0.0, 0.0)
            for _, force in forces:
                known_force = v_add(known_force, force)
            contact_response = v_sub(v_scale(body.telemetry_acceleration, body.mass), known_force)
            if v_len(contact_response) > 0.05:
                forces.append(("Contact response", contact_response))
            body.telemetry_forces = forces

    def _step_frame_fast(self, real_dt: float) -> None:
        """One frame through the C++ engine. Builds flat buffers from the
        live bodies, lets native code run all substeps (it owns the
        accumulator + warm-start cache between calls), writes states back."""
        t0 = time.perf_counter()
        cfg = self.settings
        frame_dt = min(real_dt, 0.1) * max(cfg.time_scale, 0.0)
        previous_velocities = {body.id: body.velocity for body in self.bodies}
        previous_step_count = self.step_count
        n = len(self.bodies)
        buf = array("f", [0.0]) * (30 * n) if n else array("f")
        ids = array("i", [b.id for b in self.bodies])
        for i, b in enumerate(self.bodies):
            shape = b.shape
            o = i * 30
            buf[o:o + 30] = array("f", [
                b.position[0], b.position[1], b.position[2],
                b.velocity[0], b.velocity[1], b.velocity[2],
                b.orientation[0], b.orientation[1], b.orientation[2], b.orientation[3],
                b.angular_velocity[0], b.angular_velocity[1], b.angular_velocity[2],
                b.inv_mass,
                b.inv_inertia_local[0], b.inv_inertia_local[1], b.inv_inertia_local[2],
                b.friction, b.restitution, b.density,
                1.0 if b.is_static else 0.0,
                1.0 if b.is_asleep else 0.0,
                b.sleep_timer,
                float(_KIND_TO_INT.get(shape.kind, 0)),
                shape.radius,
                shape.half_extents[0], shape.half_extents[1], shape.half_extents[2],
                shape.half_height,
                b.mass,
            ])
        id_to_idx = {b.id: i for i, b in enumerate(self.bodies)}
        springs_buf = array("f")
        for s in self.springs:
            ai = id_to_idx.get(s.a_id)
            bi = id_to_idx.get(s.b_id)
            if ai is None or bi is None:
                continue
            springs_buf.extend([float(ai), float(bi), float(s.rest_length),
                                float(s.stiffness), float(s.damping),
                                1.0 if s.enabled else 0.0])
        settings_buf = array("f", [
            cfg.gravity[0], cfg.gravity[1], cfg.gravity[2],
            cfg.wind_velocity[0], cfg.wind_velocity[1], cfg.wind_velocity[2],
            cfg.medium_density, cfg.angular_drag,
            cfg.ground_friction, cfg.ground_restitution,
            float(cfg.solver_iterations), 1.0 if cfg.sleep_enabled else 0.0,
        ])
        contacts, sim_time, step_count = self._fast_engine.step_frame(
            buf, ids, springs_buf, settings_buf, float(frame_dt))
        for i, b in enumerate(self.bodies):
            o = i * 30
            b.position = (buf[o], buf[o + 1], buf[o + 2])
            b.velocity = (buf[o + 3], buf[o + 4], buf[o + 5])
            b.set_orientation((buf[o + 6], buf[o + 7], buf[o + 8], buf[o + 9]))
            b.angular_velocity = (buf[o + 10], buf[o + 11], buf[o + 12])
            b.is_asleep = buf[o + 21] > 0.5
            b.sleep_timer = float(buf[o + 22])
        substeps = max(0, int(step_count) - previous_step_count)
        if substeps:
            self._update_motion_telemetry(previous_velocities, substeps * FIXED_DT)
        fallen = [b for b in self.bodies if b.position[1] < -30.0]
        for b in fallen:
            self.remove_body(b)
        self.step_count = int(step_count)
        self.sim_time = float(sim_time)
        self.last_contact_count = int(contacts)
        ms = (time.perf_counter() - t0) * 1000.0
        self.last_phys_ms = ms if previous_step_count == 0 else self.last_phys_ms * 0.85 + ms * 0.15

    def step_frame(self, real_dt: float) -> None:
        """Advance by real_dt seconds (time-scaled), in fixed substeps."""
        if self._use_fast:
            if any(s.a_id is None or s.b_id is None
                   or v_len(s.a_local) > 1e-9 or v_len(s.b_local) > 1e-9 for s in self.springs):
                self._use_fast = False
        if self._use_fast:
            try:
                self._step_frame_fast(real_dt)
                return
            except Exception:
                logger.exception("fastphysics step failed; falling back to Python solver")
                self._use_fast = False
        t0 = time.perf_counter()
        frame_dt = min(real_dt, 0.1) * max(self.settings.time_scale, 0.0)
        self._accumulator += frame_dt
        steps = 0
        previous_velocities = {body.id: body.velocity for body in self.bodies}
        max_steps = 10
        while self._accumulator >= FIXED_DT and steps < max_steps:
            self._substep(FIXED_DT)
            self._accumulator -= FIXED_DT
            steps += 1
        if steps >= max_steps:
            self._accumulator = 0.0
        if steps:
            self._update_motion_telemetry(previous_velocities, steps * FIXED_DT)
        ms = (time.perf_counter() - t0) * 1000.0
        # smoothed so the HUD number doesn't flicker
        self.last_phys_ms = ms if self.step_count == 0 else self.last_phys_ms * 0.85 + ms * 0.15

    def _substep(self, dt: float) -> None:
        cfg = self.settings
        by_id = {b.id: b for b in self.bodies}

        # 1. forces -> velocity
        spring_accel, spring_torque = self._spring_loads(by_id)
        for body in self.bodies:
            if body.is_static or body.is_asleep:
                continue
            # Buoyancy: net gravity is scaled by (1 - rho_medium / rho_body).
            # In air this is ~1 for everything; in seawater foam floats up,
            # steel sinks slightly slower. In vacuum there is no buoyancy.
            rho_body = max(body.density, 1.0)
            buoy_factor = 1.0 - cfg.medium_density / rho_body
            accel = v_scale(cfg.gravity, buoy_factor)
            # Quadratic medium drag: a = -0.5 * rho * Cd * A / m * |v_rel| * v_rel
            # where v_rel is relative to the moving medium (wind/current).
            if cfg.medium_density > 0.0:
                rel = v_sub(body.velocity, cfg.wind_velocity)
                speed = v_len(rel)
                if speed > 1e-9:
                    k = 0.5 * cfg.medium_density * body.shape.drag_coefficient() * body.shape.frontal_area() / max(
                        body.mass, 1e-9)
                    accel = v_add(accel, v_scale(rel, -k * speed))
            accel = v_add(accel, spring_accel.get(body.id, (0.0, 0.0, 0.0)))
            body.apply_acceleration(accel, dt, cfg.angular_drag)
            torque = spring_torque.get(body.id)
            if torque is not None:
                body.angular_velocity = v_add(
                    body.angular_velocity, v_scale(body.inv_inertia_apply(torque), dt))

        # 2. positions
        for body in self.bodies:
            body.integrate_positions(dt)

        # 3+4. contacts
        raw: list[tuple[RigidBody, RigidBody, list[Contact]]] = []
        for a, b in self._broadphase_pairs():
            contacts = collide_pair(a, b)
            if contacts:
                raw.append((a, b, contacts))
        for body in self.bodies:
            if body.is_static or body.is_asleep:
                continue
            contacts = collide_ground(body)
            if contacts:
                raw.append((body, self._ground, contacts))

        # wake sleepers hit hard
        for a, b, contacts in raw:
            if (a.is_asleep or b.is_asleep) and not (a.is_static or b.is_static):
                for c in contacts:
                    rel = v_sub(b.velocity_at_point(c.point), a.velocity_at_point(c.point))
                    if v_dot(rel, c.normal) < -WAKE_IMPACT_SPEED:
                        if a.is_asleep:
                            a.wake()
                        if b.is_asleep:
                            b.wake()
                        break

        # 5. solve
        prepared: list[_Prepared] = []
        new_warm: dict[tuple, tuple[float, float, float]] = {}
        contact_count_by_body: dict[int, int] = {}
        for a, b, contacts in raw:
            for c in contacts:
                pc = self._prepare(a, b, c, dt)
                if pc is None:
                    continue
                prepared.append(pc)
                contact_count_by_body[a.id] = contact_count_by_body.get(a.id, 0) + 1
                contact_count_by_body[b.id] = contact_count_by_body.get(b.id, 0) + 1
        self._solve(prepared)
        for pc in prepared:
            new_warm[pc.key] = (pc.acc_n, pc.acc_t1, pc.acc_t2)
        self._warm = new_warm
        self.last_contact_count = len(prepared)

        # 6. sleep + cleanup
        if cfg.sleep_enabled:
            for body in self.bodies:
                if body.is_static or body.is_asleep:
                    continue
                slow = body.linear_speed2() < 0.12 * 0.12 and body.angular_speed2() < 0.25 * 0.25
                in_contact = contact_count_by_body.get(body.id, 0) > 0
                if slow and in_contact:
                    body.sleep_timer += dt
                    if body.sleep_timer >= 0.6:
                        body.sleep()
                else:
                    body.sleep_timer = 0.0

        fallen = [b for b in self.bodies if b.position[1] < -30.0]
        for b in fallen:
            self.remove_body(b)

        self.sim_time += dt
        self.step_count += 1
