"""
consequences.py - turns a characterized Relationship into forces/impulses
and applies them, via impulse_solver.py's generic mass/inertia machinery.

Dispatch here is on `relationship.kind` (one of exactly three geometric
shapes: "overlap", "distance", "axis") - never on what the entities are
named or registered as. Within "distance", *behavior* (spring-like vs
rope-like) is read from `relationship.properties["mode"]`:

    mode="spring"  -> continuous restoring force, proportional to
                      (distance - rest_length), every step
    mode="limit"   -> no effect while within the limit; once distance
                      exceeds the limit, a rope-like impulse/position
                      correction identical in KIND to a contact response
                      ("rope past its limit" and "two solids touching"
                      are the same relationship shape: a one-sided
                      inequality being violated)

There is no SpringConsequence/RopeConsequence class - one function per
relationship KIND, with MODE only selecting which property values feed it.
"""
from __future__ import annotations

from typing import Optional

import numpy as np

from impulse_solver import apply_point_contact, apply_axial_correction, apply_point_impulse


def apply_consequence(relationship, dt: float, default_restitution: float = 0.3,
                      default_friction: float = 0.5, apply_manifold: bool = True,
                      correct_position: bool = True) -> None:
    kind = relationship.kind
    if kind == "overlap":
        _apply_overlap(relationship, default_restitution, default_friction, apply_manifold, correct_position)
    elif kind == "distance":
        _apply_distance(relationship, dt)
    elif kind == "axis":
        _apply_axis(relationship, dt)
    else:
        raise ValueError(f"Unknown relationship kind {kind!r} - not a physics-concept name, "
                         f"an actual bug: only 'overlap'/'distance'/'axis' are defined.")


def _apply_overlap(relationship, default_restitution: float, default_friction: float,
                   apply_manifold: bool = True, correct_position: bool = True) -> None:
    a, b = relationship.entity_a, relationship.entity_b
    state = relationship.state

    # Combining two materials' restitution/friction into one coefficient
    # is itself a small piece of general "how do two properties combine"
    # machinery, not a physics-concept branch - but a half-space (the
    # ground, entity_a=None) isn't a body with its own restitution/
    # friction fields, so its combination uses the world's configured
    # ground coefficients directly rather than combining two bodies'
    # properties (preserved as-is from the pre-migration code's
    # multiplicative-with-ground-config vs min/average combination rather
    # than silently unified).
    restitution = relationship.properties.get("restitution")
    friction = relationship.properties.get("friction")
    if restitution is None:
        if a is None or b is None:
            body = b if a is None else a
            restitution = body.restitution * default_restitution
        else:
            restitution = min(a.restitution, b.restitution)
    if friction is None:
        if a is None or b is None:
            body = b if a is None else a
            friction = min(1.0, body.friction * default_friction)
        else:
            friction = (a.friction + b.friction) * 0.5

    apply_point_contact(
        a, b, normal=state["normal"], penetration=state["penetration"], contact_point=state["point"],
        restitution_coef=restitution, friction_coef=friction, position_correct=correct_position,
    )
    manifold = state.get("manifold")
    if apply_manifold and manifold and len(manifold) > 1:
        # A flat (or near-flat) contact patch, not a single point.
        # Sequential impulses at each manifold point (standard multi-
        # point contact resolution) is what actually stops a flat object
        # from spinning in place forever - an impulse applied only at the
        # centroid has zero effect on rotation centered near that
        # centroid. restitution is forced to 0 here - these secondary
        # points exist to damp rotation via friction, not to each
        # independently apply a bounce.
        for point in manifold:
            apply_point_contact(
                a, b, normal=state["normal"], penetration=state["penetration"], contact_point=point,
                restitution_coef=0.0, friction_coef=friction, position_correct=False,
            )
    for entity in (a, b):
        if entity is not None and state["penetration"] > 0.01:
            entity.wake()


def _apply_distance(relationship, dt: float) -> None:
    a, b = relationship.entity_a, relationship.entity_b
    state = relationship.state
    props = relationship.properties
    mode = props.get("mode", "spring")
    direction = state["direction"]
    dist = state["distance"]

    if mode == "spring":
        rest_length = props.get("rest_length", 1.0)
        stiffness = props.get("stiffness", 100.0)
        damping = props.get("damping", 0.1)

        vel_a = a.velocity if a is not None else np.zeros(3)
        vel_b = b.velocity if b is not None else np.zeros(3)
        vel_along = float(np.dot(vel_b - vel_a, direction))

        force_mag = -stiffness * (dist - rest_length) - damping * vel_along
        impulse = direction * (force_mag * dt)
        apply_point_impulse(a, b, impulse, state["point_b"])
        _wake_if_moving(a, b)
        return

    if mode == "limit":
        limit = props.get("limit", 1.0)
        if dist <= limit:
            relationship.valid = False
            return
        stretch = dist - limit
        apply_axial_correction(a, b, direction, stretch, state["point_a"], state["point_b"])
        _wake_if_moving(a, b)
        return

    raise ValueError(f"Unknown distance relationship mode {mode!r}")


def _apply_axis(relationship, dt: float) -> None:
    a, b = relationship.entity_a, relationship.entity_b
    state = relationship.state
    props = relationship.properties

    apply_axial_correction(a, b, np.array([1.0, 0.0, 0.0]) if np.linalg.norm(state["pivot_offset"]) < 1e-9
    else state["pivot_offset"] / np.linalg.norm(state["pivot_offset"]),
                           float(np.linalg.norm(state["pivot_offset"])),
                           state["point_a"], state["point_b"], bidirectional=True)

    # Cancel relative angular velocity perpendicular to the shared axis -
    # what actually makes this a HINGE (rotation confined to one axis)
    # rather than a ball joint (pivot coincident, free rotation). The
    # previous HingeConstraint never did this; its `axis` field was
    # unused. Preserving old behavior means keeping the pivot-coincidence
    # part; this adds the part the name "hinge" actually implies.
    off_axis_spin = state["off_axis_angular_velocity"]
    spin_mag = float(np.linalg.norm(off_axis_spin))
    if spin_mag > 1e-6:
        correction_axis = off_axis_spin / spin_mag
        inv_I_a = a.get_world_inv_inertia_tensor() if (a is not None and not a.is_static) else None
        inv_I_b = b.get_world_inv_inertia_tensor() if (b is not None and not b.is_static) else None
        k = 0.0
        if inv_I_a is not None:
            k += float(correction_axis @ inv_I_a @ correction_axis)
        if inv_I_b is not None:
            k += float(correction_axis @ inv_I_b @ correction_axis)
        if k > 1e-9:
            angular_impulse = correction_axis * (-spin_mag / k)
            if a is not None and inv_I_a is not None:
                a.angular_velocity -= inv_I_a @ angular_impulse
            if b is not None and inv_I_b is not None:
                b.angular_velocity += inv_I_b @ angular_impulse

    _wake_if_moving(a, b)


def _wake_if_moving(a, b) -> None:
    for entity in (a, b):
        if entity is not None:
            entity.wake()
