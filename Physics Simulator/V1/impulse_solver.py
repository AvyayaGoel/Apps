"""
impulse_solver.py - the one piece of genuinely fixed response machinery:
given a point (or axis) and two entities' mass/inertia, compute and apply
the impulse that respects rigid-body dynamics there.

This is deliberately small and does not know what produced the point it's
given - a contact point from GJK/EPA, a spring anchor, a rope attachment,
a hinge axis. All of them ultimately reduce to "push/pull here, respecting
each body's inverse mass and inverse inertia tensor" - that reduction is
the actual physics; everything above this module (relationships.py,
consequences.py) only differs in HOW the point/axis/magnitude is derived,
never in how it's applied.
"""
from __future__ import annotations

from typing import Optional

import numpy as np

from body import RigidBody
from math_utils import fast_cross3


def effective_mass_along(inv_mass_a: float, inv_mass_b: float,
                         r_a: np.ndarray, r_b: np.ndarray,
                         inv_I_a: Optional[np.ndarray], inv_I_b: Optional[np.ndarray],
                         axis: np.ndarray) -> float:
    """K = 1/m_a + 1/m_b + axis . ((invI_a (r_a x axis)) x r_a) + axis . ((invI_b (r_b x axis)) x r_b)
    - the effective mass a unit impulse along `axis`, applied at points
    r_a/r_b relative to each body's center of mass, is resisted by.
    Either body may be None/static (pass inv_mass=0, inv_I=None)."""
    k = inv_mass_a + inv_mass_b
    if inv_I_a is not None:
        term_a = inv_I_a @ fast_cross3(r_a, axis)
        k += float(np.dot(axis, fast_cross3(term_a, r_a)))
    if inv_I_b is not None:
        term_b = inv_I_b @ fast_cross3(r_b, axis)
        k += float(np.dot(axis, fast_cross3(term_b, r_b)))
    return k


def relative_velocity_at(a: Optional[RigidBody], b: Optional[RigidBody],
                         r_a: np.ndarray, r_b: np.ndarray) -> np.ndarray:
    vel_a = (a.velocity + fast_cross3(a.angular_velocity, r_a)) if a is not None else np.zeros(3)
    vel_b = (b.velocity + fast_cross3(b.angular_velocity, r_b)) if b is not None else np.zeros(3)
    return vel_b - vel_a


def apply_point_impulse(a: Optional[RigidBody], b: Optional[RigidBody], impulse: np.ndarray,
                        point: np.ndarray) -> None:
    """Apply an already-computed impulse at a world-space point to both
    bodies (impulse acts on b in the +impulse direction, on a in
    -impulse, matching Newton's third law)."""
    if a is not None and not a.is_static:
        a.apply_impulse(-impulse, point)
    if b is not None and not b.is_static:
        b.apply_impulse(impulse, point)


def apply_point_contact(a: Optional[RigidBody], b: Optional[RigidBody], normal: np.ndarray,
                        penetration: float, contact_point: np.ndarray,
                        restitution_coef: float, friction_coef: float,
                        position_correct: bool = True) -> None:
    """Resolve a single point contact between `a` and `b`, where `normal`
    always points from a's side toward b's side (either may be None for a
    static half-space - e.g. the ground, characterized as a HalfSpace in
    geometry_query.py). Applies proper normal + Coulomb-friction impulses
    using each body's real world-space inverse inertia tensor, so torque
    from an off-center contact point is not lost."""
    inv_mass_a = a.inv_mass if a is not None else 0.0
    inv_mass_b = b.inv_mass if b is not None else 0.0
    total_inv_mass = inv_mass_a + inv_mass_b
    if total_inv_mass <= 1e-9:
        return

    r_a = (contact_point - a.position) if a is not None else np.zeros(3)
    r_b = (contact_point - b.position) if b is not None else np.zeros(3)
    inv_I_a = a.get_world_inv_inertia_tensor() if (a is not None and inv_mass_a > 0) else None
    inv_I_b = b.get_world_inv_inertia_tensor() if (b is not None and inv_mass_b > 0) else None

    if position_correct:
        slop = 0.0015
        percent = 0.8
        correction_mag = max(penetration - slop, 0.0) * percent / total_inv_mass
        correction = normal * correction_mag
        if a is not None:
            a.position -= correction * inv_mass_a
        if b is not None:
            b.position += correction * inv_mass_b

    rel_vel = relative_velocity_at(a, b, r_a, r_b)
    vn = float(np.dot(rel_vel, normal))
    if vn > 0:
        return  # already separating along the normal

    eff_restitution = restitution_coef if abs(vn) > 0.5 else 0.0

    k_n = effective_mass_along(inv_mass_a, inv_mass_b, r_a, r_b, inv_I_a, inv_I_b, normal)
    if k_n <= 1e-9:
        return
    j = -(1.0 + eff_restitution) * vn / k_n
    impulse = normal * j

    if a is not None:
        a.velocity -= impulse * inv_mass_a
        if inv_I_a is not None:
            a.angular_velocity -= inv_I_a @ fast_cross3(r_a, impulse)
    if b is not None:
        b.velocity += impulse * inv_mass_b
        if inv_I_b is not None:
            b.angular_velocity += inv_I_b @ fast_cross3(r_b, impulse)

    rel_vel = relative_velocity_at(a, b, r_a, r_b)
    tangent_vel = rel_vel - normal * float(np.dot(rel_vel, normal))
    t_speed = float(np.linalg.norm(tangent_vel))
    if t_speed > 1e-6:
        tangent = tangent_vel / t_speed
        k_t = effective_mass_along(inv_mass_a, inv_mass_b, r_a, r_b, inv_I_a, inv_I_b, tangent)
        if k_t > 1e-9:
            jt = -t_speed / k_t
            max_friction = friction_coef * abs(j)
            jt = max(-max_friction, min(max_friction, jt))
            friction_impulse = tangent * jt
            if a is not None:
                a.velocity -= friction_impulse * inv_mass_a
                if inv_I_a is not None:
                    a.angular_velocity -= inv_I_a @ fast_cross3(r_a, friction_impulse)
            if b is not None:
                b.velocity += friction_impulse * inv_mass_b
                if inv_I_b is not None:
                    b.angular_velocity += inv_I_b @ fast_cross3(r_b, friction_impulse)


def apply_axial_correction(a: Optional[RigidBody], b: Optional[RigidBody], axis: np.ndarray,
                           error: float, point_a: np.ndarray, point_b: np.ndarray,
                           correct_position: bool = True, bidirectional: bool = False) -> None:
    """Push/pull two points together along `axis` (pointing from a's
    anchor toward b's anchor) by `error` (a positive distance) and cancel
    their relative velocity along that axis.

    `bidirectional`: a rope should only ever resist STRETCHING (moving
    apart) - a slack rope does nothing when the anchors approach each
    other, so the velocity correction is skipped unless they're
    separating. A hinge's pivot-coincidence constraint has no such
    one-sided physical meaning - the two anchor points must stay
    together regardless of which way they'd otherwise drift - so it
    needs the correction applied unconditionally. Passing the rope's
    one-sided gate to the hinge case was an actual bug: gravity
    consistently drifted the anchor in the direction the gate happened to
    treat as "not separating", so the hinge's velocity correction never
    fired at all and only the position correction (which has no such
    gate) was doing any work - a hinged body just hung frozen instead of
    swinging like a pendulum. Caught by testing that, not by the code
    looking right. There was also a real r_a/r_b argument-order bug in
    the velocity/effective-mass calls below (swapped relative to what
    the rest of this function uses), harmless only by coincidence for a
    fixed-to-world anchor (r_a=0 either way) - fixed here too.
    """
    inv_mass_a = a.inv_mass if a is not None else 0.0
    inv_mass_b = b.inv_mass if b is not None else 0.0
    total_inv_mass = inv_mass_a + inv_mass_b
    if total_inv_mass <= 1e-9:
        return

    if correct_position and abs(error) > 1e-9:
        correction = axis * (error / total_inv_mass)
        if a is not None:
            a.position += correction * inv_mass_a
        if b is not None:
            b.position -= correction * inv_mass_b

    r_a = (point_a - a.position) if a is not None else np.zeros(3)
    r_b = (point_b - b.position) if b is not None else np.zeros(3)
    inv_I_a = a.get_world_inv_inertia_tensor() if (a is not None and inv_mass_a > 0) else None
    inv_I_b = b.get_world_inv_inertia_tensor() if (b is not None and inv_mass_b > 0) else None

    # vel_along > 0 means b's anchor is moving away from a's anchor along
    # `axis` (separating/stretching); < 0 means approaching.
    rel_vel = relative_velocity_at(a, b, r_a, r_b)
    vel_along = float(np.dot(rel_vel, axis))
    if not bidirectional and vel_along <= 0:
        return  # rope: slack or closing - nothing to resist
    k = effective_mass_along(inv_mass_a, inv_mass_b, r_a, r_b, inv_I_a, inv_I_b, axis)
    if k <= 1e-9:
        return
    j = -vel_along / k
    impulse = axis * j
    if a is not None:
        a.velocity -= impulse * inv_mass_a
        if inv_I_a is not None:
            a.angular_velocity -= inv_I_a @ fast_cross3(r_a, impulse)
    if b is not None:
        b.velocity += impulse * inv_mass_b
        if inv_I_b is not None:
            b.angular_velocity += inv_I_b @ fast_cross3(r_b, impulse)
