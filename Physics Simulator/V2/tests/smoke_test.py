"""
smoke_test.py - V2 physics checks. Run:  python tests\\smoke_test.py

No pytest needed. Each check prints PASS/FAIL and the process exits
non-zero if anything fails.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from physics.body import RigidBody
from physics.environments import get_environment
from physics.materials import MATERIALS
from physics.math3d import q_from_euler_yxz
from physics.shapes import Shape
from physics.world import PhysicsWorld, Spring, WorldSettings
from render.meshes import build_helical_spring
from scene_io import world_from_dict, world_to_dict

FAILURES: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    status = "PASS" if cond else "FAIL"
    print(f"[{status}] {name} {detail}")
    if not cond:
        FAILURES.append(name)


def make_body(shape, pos, material="Plastic", static=False, euler_deg=(0.0, 0.0, 0.0), color=(0.4, 0.5, 0.9)):
    p = MATERIALS[material]
    return RigidBody(
        shape=shape,
        position=tuple(float(v) for v in pos),
        orientation=q_from_euler_yxz(math.radians(euler_deg[0]), math.radians(euler_deg[1]),
                                     math.radians(euler_deg[2])),
        color=color,
        material=p.name,
        density=p.density,
        friction=p.friction,
        restitution=p.restitution,
        is_static=static,
    )


def run(world: PhysicsWorld, seconds: float) -> None:
    steps = int(seconds * 60)
    for _ in range(steps):
        world.step_frame(1.0 / 60.0)


def earth_world() -> PhysicsWorld:
    w = PhysicsWorld()
    get_environment("earth").apply_to(w.settings)
    return w


def finite(world: PhysicsWorld) -> bool:
    return all(
        all(math.isfinite(v) for v in b.position) and all(math.isfinite(v) for v in b.velocity)
        for b in world.bodies
    )


def test_sphere_rest_sleep() -> None:
    w = earth_world()
    b = w.add_body(make_body(Shape.sphere(0.5), (0, 3, 0)))
    run(w, 6)
    check("sphere rests at r", abs(b.position[1] - 0.5) < 0.04, f"y={b.position[1]:.3f}")
    check("sphere sleeps", b.is_asleep, f"asleep={b.is_asleep} v={b.velocity}")


def test_box_stack() -> None:
    w = earth_world()
    boxes = [w.add_body(make_body(Shape.box(), (0, 0.5 + i, 0), material="Wood")) for i in range(4)]
    run(w, 8)
    ys = [round(b.position[1], 3) for b in boxes]
    check("box stack heights", all(abs(ys[i] - (0.5 + i)) < 0.09 for i in range(4)), f"ys={ys}")
    check("box stack all asleep", all(b.is_asleep for b in boxes),
          f"{[b.is_asleep for b in boxes]}")
    check("box stack finite", finite(w))


def test_box_pyramid() -> None:
    w = earth_world()
    for dx in (-0.55, 0.55):
        w.add_body(make_body(Shape.box(), (dx, 0.5, 0), material="Wood"))
    top = w.add_body(make_body(Shape.box(), (0, 1.5, 0), material="Wood"))
    run(w, 7)
    check("pyramid top rests", abs(top.position[1] - 1.5) < 0.12, f"y={top.position[1]:.3f} x={top.position[0]:.3f}")
    check("pyramid finite", finite(w))


def test_capsules() -> None:
    w = earth_world()
    stand = w.add_body(make_body(Shape.capsule(0.35, 0.45), (0, 2.0, 0), material="Rubber"))
    lie = w.add_body(make_body(Shape.capsule(0.35, 0.45), (2.5, 1.5, 0), material="Wood", euler_deg=(90, 0, 0)))
    run(w, 6)
    check("capsule standing rests", abs(stand.position[1] - 0.8) < 0.06, f"y={stand.position[1]:.3f}")
    check("capsule lying rests", abs(lie.position[1] - 0.35) < 0.06, f"y={lie.position[1]:.3f}")
    check("capsules asleep", stand.is_asleep and lie.is_asleep, f"{stand.is_asleep}/{lie.is_asleep}")


def test_sphere_on_platform() -> None:
    w = earth_world()
    w.add_body(make_body(Shape.box(2.0, 0.5, 2.0), (0, 0.5, 0), material="Steel", static=True))
    s = w.add_body(make_body(Shape.sphere(0.5), (0.3, 3.0, 0.2)))
    run(w, 6)
    check("sphere rests on platform", abs(s.position[1] - 1.5) < 0.05, f"y={s.position[1]:.3f}")


def test_moon_gravity() -> None:
    w = PhysicsWorld()
    get_environment("moon").apply_to(w.settings)
    b = w.add_body(make_body(Shape.sphere(0.5), (0, 3.0, 0)))
    run(w, 1.0)
    # 0.5 * 1.62 * 1^2 = 0.81 m fallen -> y ~ 2.19 (Earth would be ~0.9 lower)
    check("moon gravity 1.62", 1.9 < b.position[1] < 2.45, f"y={b.position[1]:.3f}")


def test_buoyancy_reef() -> None:
    w = PhysicsWorld()
    get_environment("reef").apply_to(w.settings)
    foam = w.add_body(make_body(Shape.sphere(0.5), (-1.5, 2.0, 0), material="Foam"))
    steel = w.add_body(make_body(Shape.sphere(0.5), (1.5, 2.0, 0), material="Steel"))
    run(w, 1.5)
    check("foam floats up in seawater", foam.position[1] > 2.3, f"y={foam.position[1]:.2f}")
    check("steel sinks in seawater", steel.position[1] < 1.95, f"y={steel.position[1]:.2f}")
    check("reef finite", finite(w))


def test_spring() -> None:
    w = earth_world()
    anchor = w.add_body(make_body(Shape.box(0.4, 0.4, 0.4), (0, 4.0, 0), material="Steel", static=True))
    ball = w.add_body(make_body(Shape.sphere(0.35), (0, 2.0, 0), material="Foam"))
    w.add_spring(Spring(anchor.id, ball.id, rest_length=1.0, stiffness=1500.0, damping=15.0))
    run(w, 6)
    dist = abs(anchor.position[1] - ball.position[1])
    speed = math.sqrt(sum(v * v for v in ball.velocity))
    check("spring settles near rest length", 0.85 < dist < 1.45, f"dist={dist:.3f}")
    check("spring bob settles", speed < 0.35, f"speed={speed:.3f}")


def test_spring_measurements() -> None:
    a = make_body(Shape.sphere(0.5), (0.0, 0.0, 0.0))
    b = make_body(Shape.sphere(0.5), (2.0, 0.0, 0.0))
    a.velocity = (1.0, 0.0, 0.0)
    b.velocity = (3.0, 3.0, 0.0)
    spring = Spring(a.id, b.id, rest_length=1.5, stiffness=100.0, damping=2.0)

    extension, tension, force_on_b = spring.measure(a, b)
    check("spring telemetry extension", abs(extension - 0.5) < 1e-9, f"extension={extension:.3f}")
    check("spring telemetry elastic tension", abs(tension - 50.0) < 1e-9, f"tension={tension:.1f}")
    check("spring telemetry force includes damping", force_on_b == (-54.0, 0.0, 0.0), f"force_on_b={force_on_b}")

    spring.rest_length = 2.5
    extension, tension, force_on_b = spring.measure(a, b)
    check("compressed spring telemetry is signed", abs(extension + 0.5) < 1e-9 and abs(tension + 50.0) < 1e-9,
          f"extension={extension:.3f} tension={tension:.1f}")
    check("compressed spring pushes endpoint B", force_on_b == (46.0, 0.0, 0.0), f"force_on_b={force_on_b}")


def test_spring_endpoint_lifecycle() -> None:
    w = PhysicsWorld(prefer_fast=False)
    w.settings.gravity = (0.0, 0.0, 0.0)
    w.settings.medium_density = 0.0
    body = w.add_body(make_body(Shape.sphere(0.5), (2.0, 1.0, 0.0)))
    spring = w.add_spring(Spring(
        None, None, 2.0, stiffness=100.0, damping=0.0,
        a_position=(0.0, 1.0, 0.0), b_position=(2.0, 1.0, 0.0)))

    check("placed spring keeps free endpoints", spring.id > 0
          and w.spring_endpoint_state(spring, "a")[0] == (0.0, 1.0, 0.0)
          and w.spring_endpoint_state(spring, "b")[0] == (2.0, 1.0, 0.0))
    w.connect_spring_endpoint(spring, "b", body, (2.5, 1.0, 0.0))
    body.position = (3.0, 1.0, 0.0)
    attached = w.spring_endpoint_state(spring, "b")[0]
    check("attached spring endpoint follows body-local anchor", attached == (3.5, 1.0, 0.0),
          f"endpoint={attached}")

    body.position = (2.0, 1.0, 0.0)
    spring.rest_length = 1.0
    w.step_frame(1.0 / 60.0)
    check("one-ended spring applies force to connected body", body.velocity[0] < 0.0,
          f"velocity={body.velocity}")

    w.disconnect_spring(spring)
    disconnected_a = w.spring_endpoint_state(spring, "a")[0]
    disconnected_b = w.spring_endpoint_state(spring, "b")[0]
    check("disconnect releases both endpoints in place", spring.a_id is None and spring.b_id is None
          and disconnected_a == (0.0, 1.0, 0.0) and disconnected_b[0] > 2.0,
          f"a={disconnected_a} b={disconnected_b}")


def test_spring_anchor_torque_and_body_removal() -> None:
    w = PhysicsWorld(prefer_fast=False)
    w.settings.gravity = (0.0, 0.0, 0.0)
    w.settings.medium_density = 0.0
    body = w.add_body(make_body(Shape.sphere(0.5), (0.0, 2.0, 0.0)))
    spring = w.add_spring(Spring(
        None, None, 1.0, stiffness=100.0, damping=0.0,
        a_position=(2.0, 2.0, 1.0), b_position=(0.5, 2.0, 0.0)))
    w.connect_spring_endpoint(spring, "b", body, (0.5, 2.0, 0.0))
    w.step_frame(1.0 / 120.0)
    check("off-center spring anchor applies torque", math.sqrt(sum(v * v for v in body.angular_velocity)) > 1e-6,
          f"angular_velocity={body.angular_velocity}")

    endpoint_before_delete = w.spring_endpoint_state(spring, "b")[0]
    w.remove_body(body)
    endpoint_after_delete = w.spring_endpoint_state(spring, "b")[0]
    check("deleting a body leaves a spring with a free endpoint", spring in w.springs and spring.b_id is None
          and endpoint_after_delete == endpoint_before_delete,
          f"connected={spring.b_id} endpoint={endpoint_after_delete}")


def test_helical_spring_mesh() -> None:
    mesh = build_helical_spring()
    vertex_count = len(mesh.positions) // 3
    tube_segments = 8
    ring_count = vertex_count // tube_segments

    def ring_radius(ring: int) -> float:
        start = ring * tube_segments * 3
        points = [mesh.positions[start + i * 3:start + i * 3 + 3] for i in range(tube_segments)]
        center_x = sum(point[0] for point in points) / tube_segments
        center_z = sum(point[2] for point in points) / tube_segments
        return math.hypot(center_x, center_z)

    normal_lengths = [math.sqrt(sum(mesh.normals[i + j] ** 2 for j in range(3)))
                      for i in range(0, len(mesh.normals), 3)]
    check("helical spring mesh has tube geometry", vertex_count > 1000 and len(mesh.indices) > 5000,
          f"vertices={vertex_count} indices={len(mesh.indices)}")
    check("helical spring ends retain their coil radius",
          ring_count > 2 and ring_radius(0) > 0.9 and ring_radius(ring_count - 1) > 0.9,
          f"start={ring_radius(0):.3f} end={ring_radius(ring_count - 1):.3f}")
    first_ring_y = [mesh.positions[i * 3 + 1] for i in range(tube_segments)]
    check("helical spring wire is not stretched into adjacent turns",
          max(first_ring_y) - min(first_ring_y) < 0.05,
          f"axial_wire_diameter={max(first_ring_y) - min(first_ring_y):.3f}")
    check("helical spring mesh indices are valid",
          bool(mesh.indices) and min(mesh.indices) >= 0 and max(mesh.indices) < vertex_count)
    check("helical spring mesh normals are unit length",
          all(math.isfinite(n) and abs(n - 1.0) < 1e-6 for n in normal_lengths))


def test_motion_telemetry() -> None:
    for label, prefer_fast in (("python", False), ("fast", True)):
        w = PhysicsWorld(prefer_fast=prefer_fast)
        w.settings.gravity = (0.0, -9.81, 0.0)
        w.settings.medium_density = 0.0
        body = w.add_body(make_body(Shape.sphere(0.5), (0.0, 10.0, 0.0)))
        w.step_frame(1.0 / 120.0)

        acceleration = getattr(body, "telemetry_acceleration", (0.0, 0.0, 0.0))
        forces = dict(getattr(body, "telemetry_forces", []))
        gravity = forces.get("Gravity", (0.0, 0.0, 0.0))
        check(f"{label} telemetry acceleration", abs(acceleration[1] + 9.81) < 0.1,
              f"a={acceleration}")
        check(f"{label} telemetry gravity", abs(gravity[1] + body.mass * 9.81) < 0.1,
              f"F={gravity} m={body.mass:.3f}")

        resting_world = PhysicsWorld(prefer_fast=prefer_fast)
        resting_world.settings.gravity = (0.0, -9.81, 0.0)
        resting_world.settings.medium_density = 0.0
        resting = resting_world.add_body(make_body(Shape.sphere(0.5), (0.0, 0.5, 0.0)))
        run(resting_world, 1.0)
        resting_forces = dict(getattr(resting, "telemetry_forces", []))
        support = resting_forces.get("Contact response", (0.0, 0.0, 0.0))
        check(f"{label} telemetry contact response", support[1] > resting.mass * 8.0,
              f"F={support} m={resting.mass:.3f}")


def test_save_load_roundtrip() -> None:
    w = earth_world()
    a = w.add_body(make_body(Shape.sphere(0.5), (1, 2, 3), material="Steel"))
    b = w.add_body(make_body(Shape.box(), (-2, 1, 0), material="Wood", static=True))
    w.add_spring(Spring(a.id, b.id, 2.5, 4000.0, 20.0))
    w.add_spring(Spring(None, None, 1.5, a_position=(3.0, 0.4, 1.0), b_position=(4.5, 0.4, 1.0)))
    w.connect_spring_endpoint(w.springs[0], "b", b, (-1.5, 1.0, 0.0))
    data = world_to_dict(w)
    w2 = world_from_dict(data)
    check("roundtrip body count", len(w2.bodies) == 2, f"n={len(w2.bodies)}")
    check("roundtrip attached spring anchors", len(w2.springs) == 2
          and w2.get_body(w2.springs[0].a_id) is not None
          and w2.get_body(w2.springs[0].b_id) is not None
          and w2.spring_endpoint_state(w2.springs[0], "b")[0] == (-1.5, 1.0, 0.0),
          f"springs={len(w2.springs)}")
    check("roundtrip free spring placement", w2.springs[1].a_id is None and w2.springs[1].b_id is None
          and w2.spring_endpoint_state(w2.springs[1], "a")[0] == (3.0, 0.4, 1.0),
          f"endpoints={w2.spring_endpoint_state(w2.springs[1], 'a')[0]}")
    check("roundtrip positions", w2.bodies[0].position == a.position, f"{w2.bodies[0].position}")
    check("roundtrip mass preserved", abs(w2.bodies[0].mass - a.mass) < 1e-6,
          f"{w2.bodies[0].mass:.1f} vs {a.mass:.1f}")


def test_fast_matches_python() -> None:
    """The C++ engine must agree with the pure-Python solver on a stack."""
    try:
        import fastphysics  # noqa: F401
    except Exception:
        print("[SKIP] fast_matches_python (fastphysics not built; run build_fast.ps1)")
        return
    outcomes = {}
    for label, prefer in (("python", False), ("fast", True)):
        w = PhysicsWorld(prefer_fast=prefer)
        get_environment("earth").apply_to(w.settings)
        if label == "fast" and not w.using_fast_engine:
            print("[SKIP] fast_matches_python (engine unavailable)")
            return
        boxes = [w.add_body(make_body(Shape.box(), (0, 0.5 + i, 0), material="Wood")) for i in range(4)]
        ball = w.add_body(make_body(Shape.sphere(0.5), (2.5, 3.0, 0), material="Rubber"))
        run(w, 6)
        outcomes[label] = (
            [tuple(round(v, 3) for v in b.position) for b in boxes + [ball]],
            [b.is_asleep for b in boxes],
        )
    py_pos, py_asleep = outcomes["python"]
    fa_pos, fa_asleep = outcomes["fast"]
    close = all(
        abs(a[1] - b[1]) < 0.06 and abs(a[0] - b[0]) < 0.10 and abs(a[2] - b[2]) < 0.10
        for a, b in zip(py_pos, fa_pos)
    )
    check("fast engine matches python (stack+ball)", close, f"py={py_pos} fast={fa_pos}")
    check("fast engine stack sleeps like python", fa_asleep == py_asleep, f"py={py_asleep} fast={fa_asleep}")


def test_stress_many_spheres() -> None:
    w = earth_world()
    for i in range(60):
        col, row = i % 8, i // 8
        w.add_body(make_body(
            Shape.sphere(0.5),
            (-4.2 + col * 1.2, 3.0 + row * 1.1, -2.5 + (row % 3) * 0.9)))
    run(w, 5)
    grounded = sum(1 for b in w.bodies if b.position[1] < 0.75)
    check("stress finite", finite(w))
    check("stress mostly grounded", grounded >= 45, f"grounded={grounded}/60")
    print(f"       stress stats: {w.stats()}")


def main() -> int:
    test_sphere_rest_sleep()
    test_box_stack()
    test_box_pyramid()
    test_capsules()
    test_sphere_on_platform()
    test_moon_gravity()
    test_buoyancy_reef()
    test_spring()
    test_spring_measurements()
    test_spring_endpoint_lifecycle()
    test_spring_anchor_torque_and_body_removal()
    test_helical_spring_mesh()
    test_motion_telemetry()
    test_save_load_roundtrip()
    test_fast_matches_python()
    test_stress_many_spheres()
    print()
    if FAILURES:
        print(f"FAILED ({len(FAILURES)}): {FAILURES}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
