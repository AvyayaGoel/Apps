"""
collisions.py - narrow-phase contact generation for analytic shapes.

Convention used everywhere in V2: a Contact's ``normal`` points from body A
toward body B (i.e. the direction that separates B from A), ``penetration``
is the overlap depth along that normal (> 0 when returned), and ``point``
is a world-space contact point. For ground contacts A is the body and B is
the (static) ground proxy, so the normal points down into the ground and
the solver pushes A back out along -normal.

Box-box uses SAT for the minimum translation, then gathers candidate points
(vertices of one box inside the other, plus interior edge-edge closest
points). For the common sandbox cases (face-face stacks, edge-face rests)
that yields a stable multi-point manifold without a full clipping pipeline.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from physics.body import RigidBody
from physics.math3d import (
    Vec3, clamp, m_apply, v_add, v_cross, v_dot, v_len, v_len2, v_norm, v_scale, v_sub,
)

DOWN: Vec3 = (0.0, -1.0, 0.0)


@dataclass(slots=True)
class Contact:
    point: Vec3
    normal: Vec3  # from A toward B
    penetration: float
    feature: int = 0  # stable id within the pair, used for warm starting


# --------------------------------------------------------------------- helpers
def segment_closest(p1: Vec3, q1: Vec3, p2: Vec3, q2: Vec3) -> tuple[Vec3, Vec3, float, float]:
    """Closest points between segments p1-q1 and p2-q2.

    Returns (point_on_1, point_on_2, t1, t2). Standard clamped algorithm,
    written with scalars (this is a hot path in box-box edge checks).
    """
    d1x, d1y, d1z = q1[0] - p1[0], q1[1] - p1[1], q1[2] - p1[2]
    d2x, d2y, d2z = q2[0] - p2[0], q2[1] - p2[1], q2[2] - p2[2]
    rx, ry, rz = p1[0] - p2[0], p1[1] - p2[1], p1[2] - p2[2]
    a = d1x * d1x + d1y * d1y + d1z * d1z
    e = d2x * d2x + d2y * d2y + d2z * d2z
    f = d2x * rx + d2y * ry + d2z * rz
    eps = 1e-12
    if a <= eps and e <= eps:
        return p1, p2, 0.0, 0.0
    if a <= eps:
        t2 = clamp(f / e, 0.0, 1.0) if e > eps else 0.0
        return p1, (p2[0] + d2x * t2, p2[1] + d2y * t2, p2[2] + d2z * t2), 0.0, t2
    c = d1x * rx + d1y * ry + d1z * rz
    if e <= eps:
        t1 = clamp(-c / a, 0.0, 1.0)
        return (p1[0] + d1x * t1, p1[1] + d1y * t1, p1[2] + d1z * t1), p2, t1, 0.0
    b = d1x * d2x + d1y * d2y + d1z * d2z
    denom = a * e - b * b
    t1 = clamp((b * f - c * e) / denom, 0.0, 1.0) if denom > eps else 0.0
    t2 = (b * t1 + f) / e
    if t2 < 0.0:
        t2 = 0.0
        t1 = clamp(-c / a, 0.0, 1.0)
    elif t2 > 1.0:
        t2 = 1.0
        t1 = clamp((b - c) / a, 0.0, 1.0)
    t2 = clamp(t2, 0.0, 1.0)
    return (
        (p1[0] + d1x * t1, p1[1] + d1y * t1, p1[2] + d1z * t1),
        (p2[0] + d2x * t2, p2[1] + d2y * t2, p2[2] + d2z * t2),
        t1, t2,
    )


def box_corners(body: RigidBody) -> list[Vec3]:
    hx, hy, hz = body.shape.half_extents
    (axx, axy, axz), (ayx, ayy, ayz), (azx, azy, azz) = body.box_axes()
    px, py, pz = body.position
    corners = []
    for sx in (-1.0, 1.0):
        for sy in (-1.0, 1.0):
            for sz in (-1.0, 1.0):
                corners.append((
                    px + axx * sx * hx + ayx * sy * hy + azx * sz * hz,
                    py + axy * sx * hx + ayy * sy * hy + azy * sz * hz,
                    pz + axz * sx * hx + ayz * sy * hy + azz * sz * hz,
                ))
    return corners


def box_edges(corners: list[Vec3]) -> list[tuple[Vec3, Vec3]]:
    # corners are ordered x-major, then y, then z: index = (x?4:0)|(y?2:0)|(z?1:0)
    pairs = []
    for i in range(8):
        for bit in (4, 2, 1):
            j = i ^ bit
            if j > i:
                pairs.append((corners[i], corners[j]))
    return pairs


def _flip(contacts: list[Contact]) -> list[Contact]:
    for c in contacts:
        c.normal = v_scale(c.normal, -1.0)
    return contacts


def _dedup(contacts: list[Contact], tol: float = 1e-3) -> list[Contact]:
    out: list[Contact] = []
    tol2 = tol * tol
    for c in contacts:
        if any(v_len2(v_sub(c.point, o.point)) < tol2 for o in out):
            continue
        out.append(c)
    return out


# ------------------------------------------------------------------ primitives
def _sphere_sphere(a: RigidBody, b: RigidBody) -> list[Contact]:
    d = v_sub(b.position, a.position)
    dist2 = v_len2(d)
    ra, rb = a.shape.radius, b.shape.radius
    rr = ra + rb
    if dist2 >= rr * rr:
        return []
    dist = math.sqrt(dist2)
    n = v_scale(d, 1.0 / dist) if dist > 1e-9 else (0.0, 1.0, 0.0)
    pen = rr - dist
    point = v_add(a.position, v_scale(n, ra - pen * 0.5))
    return [Contact(point, n, pen, 0)]


def _sphere_box_contacts(center: Vec3, radius: float, box: RigidBody, feature_base: int = 0) -> list[Contact]:
    """Contacts for a sphere at ``center`` against OBB ``box``.

    Normal convention: points from the sphere toward the box.
    """
    lc = box.world_to_local(center)
    hx, hy, hz = box.shape.half_extents
    half = (hx, hy, hz)
    closest_local = (clamp(lc[0], -hx, hx), clamp(lc[1], -hy, hy), clamp(lc[2], -hz, hz))
    if closest_local != lc:  # centre outside the box
        cp = box.local_to_world(closest_local)
        delta = v_sub(center, cp)  # box -> sphere
        dist2 = v_len2(delta)
        if dist2 >= radius * radius:
            return []
        dist = math.sqrt(dist2)
        if dist > 1e-9:
            n_box_to_sphere = v_scale(delta, 1.0 / dist)
            pen = radius - dist
        else:
            n_box_to_sphere = (0.0, 1.0, 0.0)
            pen = radius
        return [Contact(cp, v_scale(n_box_to_sphere, -1.0), pen, feature_base)]
    # centre inside: exit through the nearest face
    best_axis, best_sign, best_dist = 0, 1.0, float("inf")
    for i in range(3):
        d_face = half[i] - abs(lc[i])
        if d_face < best_dist:
            best_dist = d_face
            best_axis = i
            best_sign = 1.0 if lc[i] >= 0 else -1.0
    exit_dir_local = [0.0, 0.0, 0.0]
    exit_dir_local[best_axis] = best_sign
    exit_dir = m_apply(box.rotation, (exit_dir_local[0], exit_dir_local[1], exit_dir_local[2]))
    pen = radius + best_dist
    # contact point on the box face, under the sphere centre
    face_local = list(lc)
    face_local[best_axis] = best_sign * half[best_axis]
    cp = box.local_to_world((face_local[0], face_local[1], face_local[2]))
    return [Contact(cp, v_scale(exit_dir, -1.0), pen, feature_base)]


def _sphere_box(a: RigidBody, b: RigidBody) -> list[Contact]:
    """a is the sphere, b is the box; normal must point a->b (sphere->box)."""
    return _sphere_box_contacts(a.position, a.shape.radius, b)


def _capsule_sphere(cap: RigidBody, sph: RigidBody) -> list[Contact]:
    """cap is A, sphere is B; normal points A->B (capsule->sphere)."""
    p1, p2 = cap.capsule_axis_endpoints()
    # closest point on the capsule axis to the sphere centre
    axis = v_sub(p2, p1)
    denom = v_len2(axis)
    t = 0.0 if denom < 1e-12 else clamp(v_dot(v_sub(sph.position, p1), axis) / denom, 0.0, 1.0)
    cp = v_add(p1, v_scale(axis, t))
    delta = v_sub(sph.position, cp)  # capsule -> sphere
    dist = v_len(delta)
    rr = cap.shape.radius + sph.shape.radius
    if dist >= rr:
        return []
    n = v_scale(delta, 1.0 / dist) if dist > 1e-9 else (0.0, 1.0, 0.0)
    pen = rr - dist
    point = v_add(cp, v_scale(n, cap.shape.radius - pen * 0.5))
    return [Contact(point, n, pen, 0)]


def _capsule_capsule(a: RigidBody, b: RigidBody) -> list[Contact]:
    p1, p2 = a.capsule_axis_endpoints()
    p3, p4 = b.capsule_axis_endpoints()
    c1, c2, _, _ = segment_closest(p1, p2, p3, p4)
    delta = v_sub(c2, c1)
    dist = v_len(delta)
    rr = a.shape.radius + b.shape.radius
    if dist >= rr:
        return []
    n = v_scale(delta, 1.0 / dist) if dist > 1e-9 else (0.0, 1.0, 0.0)
    pen = rr - dist
    point = v_add(c1, v_scale(n, a.shape.radius - pen * 0.5))
    return [Contact(point, n, pen, 0)]


def _capsule_box(cap: RigidBody, box: RigidBody) -> list[Contact]:
    """cap is A, box is B. Sample spheres along the capsule axis (both ends
    and the middle): a capsule lying on a face gets three contacts, a
    standing capsule gets its end contact. Normal points capsule->box."""
    p1, p2 = cap.capsule_axis_endpoints()
    mid = v_scale(v_add(p1, p2), 0.5)
    out: list[Contact] = []
    for i, c in enumerate((p1, mid, p2)):
        out.extend(_sphere_box_contacts(c, cap.shape.radius, box, feature_base=i))
    return _dedup(out)


def _box_box(a: RigidBody, b: RigidBody) -> list[Contact]:
    ax_a = a.box_axes()
    ax_b = b.box_axes()
    ha = a.shape.half_extents
    hb = b.shape.half_extents
    dx = b.position[0] - a.position[0]
    dy = b.position[1] - a.position[1]
    dz = b.position[2] - a.position[2]

    # SAT with scalar arithmetic (hot path: ~15 axes per pair per substep)
    best_pen = float("inf")
    best_axis: Vec3 = (0.0, 1.0, 0.0)

    def eval_axis(axis: Vec3):
        nonlocal best_pen, best_axis
        ux, uy, uz = axis
        dist = dx * ux + dy * uy + dz * uz
        ra = (
                ha[0] * abs(ax_a[0][0] * ux + ax_a[0][1] * uy + ax_a[0][2] * uz)
                + ha[1] * abs(ax_a[1][0] * ux + ax_a[1][1] * uy + ax_a[1][2] * uz)
                + ha[2] * abs(ax_a[2][0] * ux + ax_a[2][1] * uy + ax_a[2][2] * uz)
        )
        rb = (
                hb[0] * abs(ax_b[0][0] * ux + ax_b[0][1] * uy + ax_b[0][2] * uz)
                + hb[1] * abs(ax_b[1][0] * ux + ax_b[1][1] * uy + ax_b[1][2] * uz)
                + hb[2] * abs(ax_b[2][0] * ux + ax_b[2][1] * uy + ax_b[2][2] * uz)
        )
        overlap = ra + rb - abs(dist)
        if overlap < 0.0:
            return False
        if overlap < best_pen:
            best_pen = overlap
            best_axis = axis if dist >= 0 else (-ux, -uy, -uz)
        return True

    for axis in ax_a:
        if not eval_axis(axis):
            return []
    for axis in ax_b:
        if not eval_axis(axis):
            return []
    for i in range(3):
        for j in range(3):
            p, q = ax_a[i], ax_b[j]
            cx = p[1] * q[2] - p[2] * q[1]
            cy = p[2] * q[0] - p[0] * q[2]
            cz = p[0] * q[1] - p[1] * q[0]
            ln = math.sqrt(cx * cx + cy * cy + cz * cz)
            if ln > 1e-6:
                inv = 1.0 / ln
                if not eval_axis((cx * inv, cy * inv, cz * inv)):
                    return []
    pen = best_pen
    n = best_axis  # A -> B

    contacts: list[Contact] = []
    ca = box_corners(a)
    cb = box_corners(b)

    def inside(point: Vec3, axes, half, center) -> bool:
        rx = point[0] - center[0]
        ry = point[1] - center[1]
        rz = point[2] - center[2]
        eps = 1e-4
        return (
                abs(axes[0][0] * rx + axes[0][1] * ry + axes[0][2] * rz) <= half[0] + eps
                and abs(axes[1][0] * rx + axes[1][1] * ry + axes[1][2] * rz) <= half[1] + eps
                and abs(axes[2][0] * rx + axes[2][1] * ry + axes[2][2] * rz) <= half[2] + eps
        )

    for i, v in enumerate(ca):
        if inside(v, ax_b, hb, b.position):
            contacts.append(Contact(v, n, pen, 100 + i))
    for i, v in enumerate(cb):
        if inside(v, ax_a, ha, a.position):
            contacts.append(Contact(v, n, pen, 200 + i))

    # Interior edge-edge closest points (edge/edge rests). Only needed when
    # vertex-inside tests found fewer than 2 contacts - face/edge rests
    # already have a manifold by then, and this is the expensive part.
    if len(contacts) < 2:
        ea = box_edges(ca)
        eb = box_edges(cb)

        def edge_data(edges):
            out = []
            for p, q in edges:
                mid = ((p[0] + q[0]) * 0.5, (p[1] + q[1]) * 0.5, (p[2] + q[2]) * 0.5)
                half_len = math.sqrt((q[0] - p[0]) ** 2 + (q[1] - p[1]) ** 2 + (q[2] - p[2]) ** 2) * 0.5
                out.append((p, q, mid, half_len))
            return out

        ea_d = edge_data(ea)
        eb_d = edge_data(eb)
        touch2 = max(1e-8, (pen * 0.5) ** 2)
        for (a1, a2, amid, ah) in ea_d:
            for (b1, b2, bmid, bh) in eb_d:
                reach = ah + bh + 0.02
                ddx = amid[0] - bmid[0]
                ddy = amid[1] - bmid[1]
                ddz = amid[2] - bmid[2]
                if ddx * ddx + ddy * ddy + ddz * ddz > reach * reach:
                    continue
                c1, c2, t1, t2 = segment_closest(a1, a2, b1, b2)
                if 0.05 < t1 < 0.95 and 0.05 < t2 < 0.95 and v_len2(v_sub(c1, c2)) < touch2:
                    contacts.append(Contact(v_scale(v_add(c1, c2), 0.5), n, pen, 300))

    # vertices from the two boxes sit ~pen apart at a face interface (and a
    # few cm apart when rocking/sliding slightly), so dedup generously or
    # every corner gets solved twice with flipping feature ids
    contacts = _dedup(contacts, tol=max(0.04, pen * 2.0))
    if contacts:
        return contacts

    # fallback: support points toward each other
    def support(corners: list[Vec3], direction: Vec3) -> Vec3:
        return max(corners, key=lambda c: v_dot(c, direction))

    pa = support(ca, n)
    pb = support(cb, v_scale(n, -1.0))
    return [Contact(v_scale(v_add(pa, pb), 0.5), n, pen, 0)]


# ------------------------------------------------------------------------ pair
def collide_pair(a: RigidBody, b: RigidBody) -> list[Contact]:
    """Contacts with normal pointing from a toward b. Empty if separated."""
    ka, kb = a.shape.kind, b.shape.kind
    if ka == kb == "sphere":
        return _sphere_sphere(a, b)
    if ka == kb == "box":
        return _box_box(a, b)
    if ka == kb == "capsule":
        return _capsule_capsule(a, b)
    if {ka, kb} == {"sphere", "box"}:
        if ka == "sphere":
            return _sphere_box(a, b)
        return _flip(_sphere_box(b, a))
    if {ka, kb} == {"sphere", "capsule"}:
        if ka == "capsule":
            return _capsule_sphere(a, b)
        return _flip(_capsule_sphere(b, a))
    if {ka, kb} == {"box", "capsule"}:
        if ka == "capsule":
            return _capsule_box(a, b)
        return _flip(_capsule_box(b, a))
    return []


# ---------------------------------------------------------------------- ground
def collide_ground(body: RigidBody) -> list[Contact]:
    """Contacts with the y=0 plane. A is the body, B is the ground proxy,
    so normals point down (separating the body is along -normal)."""
    kind = body.shape.kind
    if kind == "sphere":
        r = body.shape.radius
        y = body.position[1]
        if y - r >= 0.0:
            return []
        return [Contact((body.position[0], 0.0, body.position[2]), DOWN, r - y, 0)]
    if kind == "box":
        out = []
        for i, v in enumerate(box_corners(body)):
            if v[1] < 0.0:
                out.append(Contact((v[0], 0.0, v[2]), DOWN, -v[1], 400 + i))
        return out
    if kind == "capsule":
        p1, p2 = body.capsule_axis_endpoints()
        mid = v_scale(v_add(p1, p2), 0.5)
        r = body.shape.radius
        out = []
        for i, c in enumerate((p1, mid, p2)):
            if c[1] - r < 0.0:
                out.append(Contact((c[0], 0.0, c[2]), DOWN, r - c[1], 500 + i))
        return _dedup(out)
    return []
