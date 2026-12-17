"""
geometry_query.py - the computational-geometry substrate: given two convex
point sets (or a point set and a half-space), determine whether they
overlap, and if so, the penetration depth and a separating normal; if not,
the separation distance and closest points.

This module knows nothing about rigid bodies, mass, physics, or object
identity. It operates on:
  - a "support function" (direction -> farthest point of a shape along
    that direction) for arbitrary convex geometry, and
  - a half-space (point + outward normal) for an infinite planar surface.

Any shape that can produce a support function participates identically -
a box, a sphere-approximating icosphere, a car's full mesh, an imported
OBJ nobody has seen before. Support mapping over a mesh's own vertex list
is mathematically exactly the support function of that mesh's CONVEX HULL
(the farthest vertex along any direction is always a hull vertex), so
this treats arbitrary geometry as its convex hull without ever computing
one explicitly. That is an honest, named limitation - concave detail
inside the hull (e.g. a mug's cavity) is not resolved for contact
purposes - and the fix (per-relationship convex decomposition into
multiple support-mappable pieces) slots into the same interface later
without changing anything above this module.

Algorithms:
  - GJK (Gilbert-Johnson-Keerthi): determines whether the Minkowski
    difference of two convex shapes contains the origin (equivalently,
    whether the shapes overlap), and when it does not, produces the
    closest points between the two shapes.
  - EPA (Expanding Polytope Algorithm): given a GJK simplex that encloses
    the origin, expands it into the actual penetration depth and contact
    normal. Implemented by rebuilding the convex hull of the growing
    point set each iteration (scipy.spatial.ConvexHull / qhull) rather
    than hand-maintaining polytope face/edge structure incrementally - an
    earlier hand-rolled incremental version had a real bug (got stuck
    expanding in the wrong directions on a near-degenerate starting
    simplex, never converging) caught only by testing against a known
    penetration depth, not by the code looking correct. Rebuilding from
    qhull each iteration costs more per iteration but is exactly as
    correct as qhull itself, which is not worth re-debugging by hand.
  - Point-vs-halfspace: exact, O(1) - the correct tool for "body meets an
    infinite flat surface" the way GJK is the correct tool for "body meets
    bounded convex body". Using the exact-and-cheap tool for a case that
    has one is "reduce work", not "special-case the ground as a concept".
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Tuple

import numpy as np

logger = logging.getLogger(__name__)

SupportFn = Callable[[np.ndarray], np.ndarray]

_GJK_MAX_ITERATIONS = 64
_EPA_MAX_ITERATIONS = 64
_EPA_TOLERANCE = 1e-6
_ORIGIN = np.zeros(3)


def make_support_fn(points: np.ndarray) -> SupportFn:
    """Build a support function from a point cloud (e.g. a body's
    transformed mesh vertices). The result is the support function of the
    point cloud's convex hull, without computing the hull."""
    pts = np.asarray(points, dtype=np.float64)

    def support(direction: np.ndarray) -> np.ndarray:
        if len(pts) == 0:
            return _ORIGIN.copy()
        idx = int(np.argmax(pts @ direction))
        return pts[idx]

    return support


def minkowski_support(support_a: SupportFn, support_b: SupportFn, direction: np.ndarray
                      ) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Support point of the Minkowski difference A - B along `direction`,
    returned alongside the witness points on A and B that produced it (EPA
    needs the witnesses to reconstruct a contact point on the real
    surfaces, not just the difference)."""
    pa = support_a(direction)
    pb = support_b(-direction)
    return pa - pb, pa, pb


@dataclass
class GJKResult:
    overlapping: bool
    # valid when overlapping: the simplex enclosing the origin, for EPA
    simplex: List[np.ndarray] = field(default_factory=list)
    simplex_witnesses_a: List[np.ndarray] = field(default_factory=list)
    simplex_witnesses_b: List[np.ndarray] = field(default_factory=list)
    # valid when NOT overlapping: closest points / distance
    closest_point_a: Optional[np.ndarray] = None
    closest_point_b: Optional[np.ndarray] = None
    distance: float = 0.0


def gjk(support_a: SupportFn, support_b: SupportFn,
        initial_direction: Optional[np.ndarray] = None) -> GJKResult:
    """Run GJK on the Minkowski difference of A and B.

    Returns overlapping=True with a simplex enclosing the origin (hand off
    to epa() for penetration depth/normal), or overlapping=False with the
    closest points between A and B and the separation distance.
    """
    d = initial_direction if initial_direction is not None else np.array([1.0, 0.0, 0.0])
    if np.linalg.norm(d) < 1e-12:
        d = np.array([1.0, 0.0, 0.0])

    simplex: List[np.ndarray] = []
    witnesses_a: List[np.ndarray] = []
    witnesses_b: List[np.ndarray] = []

    def add_point(dir_vec: np.ndarray) -> np.ndarray:
        p, wa, wb = minkowski_support(support_a, support_b, dir_vec)
        simplex.append(p)
        witnesses_a.append(wa)
        witnesses_b.append(wb)
        return p

    add_point(d)
    d = _ORIGIN - simplex[0]

    for _ in range(_GJK_MAX_ITERATIONS):
        if np.linalg.norm(d) < 1e-12:
            return GJKResult(overlapping=True, simplex=simplex,
                             simplex_witnesses_a=witnesses_a, simplex_witnesses_b=witnesses_b)

        new_point = add_point(d)
        if np.dot(new_point, d) < 0:
            simplex.pop();
            witnesses_a.pop();
            witnesses_b.pop()
            return _gjk_closest_points(simplex, witnesses_a, witnesses_b, support_a, support_b)

        contains_origin, d, simplex, witnesses_a, witnesses_b = _do_simplex(
            simplex, witnesses_a, witnesses_b
        )
        if contains_origin:
            return GJKResult(overlapping=True, simplex=simplex,
                             simplex_witnesses_a=witnesses_a, simplex_witnesses_b=witnesses_b)

    logger.debug("GJK exceeded max iterations without resolving")
    return _gjk_closest_points(simplex, witnesses_a, witnesses_b, support_a, support_b)


def _do_simplex(simplex, wa, wb):
    n = len(simplex)
    if n == 2:
        return _simplex_line(simplex, wa, wb)
    if n == 3:
        return _simplex_triangle(simplex, wa, wb)
    if n == 4:
        return _simplex_tetrahedron(simplex, wa, wb)
    d = _ORIGIN - simplex[0]
    return False, d, simplex, wa, wb


def _simplex_line(simplex, wa, wb):
    b, a = simplex[0], simplex[1]
    ab = b - a
    ao = _ORIGIN - a
    if np.dot(ab, ao) > 0:
        d = np.cross(np.cross(ab, ao), ab)
        if np.linalg.norm(d) < 1e-12:
            d = _any_perpendicular(ab)
        return False, d, simplex, wa, wb
    return False, ao, [a], [wa[1]], [wb[1]]


def _simplex_triangle(simplex, wa, wb):
    c, b, a = simplex[0], simplex[1], simplex[2]
    ab, ac, ao = b - a, c - a, _ORIGIN - a
    abc = np.cross(ab, ac)

    if np.dot(np.cross(abc, ac), ao) > 0:
        if np.dot(ac, ao) > 0:
            d = np.cross(np.cross(ac, ao), ac)
            return False, d, [c, a], [wa[0], wa[2]], [wb[0], wb[2]]
        return _simplex_line([b, a], [wa[1], wa[2]], [wb[1], wb[2]])

    if np.dot(np.cross(ab, abc), ao) > 0:
        return _simplex_line([b, a], [wa[1], wa[2]], [wb[1], wb[2]])

    if np.dot(abc, ao) > 0:
        return False, abc, simplex, wa, wb
    return False, -abc, [c, b, a], [wa[0], wa[1], wa[2]], [wb[0], wb[1], wb[2]]


def _simplex_tetrahedron(simplex, wa, wb):
    d_, c, b, a = simplex[0], simplex[1], simplex[2], simplex[3]
    ao = _ORIGIN - a
    ab, ac, ad = b - a, c - a, d_ - a

    abc = np.cross(ab, ac)
    acd = np.cross(ac, ad)
    adb = np.cross(ad, ab)

    if np.dot(abc, d_ - a) > 0:
        abc = -abc
    if np.dot(acd, b - a) > 0:
        acd = -acd
    if np.dot(adb, c - a) > 0:
        adb = -adb

    outside_abc = np.dot(abc, ao) > 0
    outside_acd = np.dot(acd, ao) > 0
    outside_adb = np.dot(adb, ao) > 0

    if not (outside_abc or outside_acd or outside_adb):
        return True, _ORIGIN.copy(), simplex, wa, wb

    if outside_abc:
        return _simplex_triangle([c, b, a], [wa[1], wa[2], wa[3]], [wb[1], wb[2], wb[3]])
    if outside_acd:
        return _simplex_triangle([d_, c, a], [wa[0], wa[1], wa[3]], [wb[0], wb[1], wb[3]])
    return _simplex_triangle([b, d_, a], [wa[2], wa[0], wa[3]], [wb[2], wb[0], wb[3]])


def _any_perpendicular(v: np.ndarray) -> np.ndarray:
    axis = np.array([1.0, 0.0, 0.0]) if abs(v[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    return np.cross(v, axis)


def _gjk_closest_points(simplex, wa, wb, support_a, support_b) -> GJKResult:
    """When GJK terminates without enclosing the origin, find the closest
    point to the origin on the current simplex (a point, segment, or
    triangle) and map it back to witness points on A and B via barycentric
    weights."""
    if not simplex:
        pa, pb = support_a(np.array([1.0, 0.0, 0.0])), support_b(np.array([-1.0, 0.0, 0.0]))
        return GJKResult(overlapping=False, closest_point_a=pa, closest_point_b=pb,
                         distance=float(np.linalg.norm(pa - pb)))

    if len(simplex) == 1:
        weights = [1.0]
    elif len(simplex) == 2:
        weights = _closest_on_segment(simplex[0], simplex[1])
    else:
        weights = _closest_on_triangle(simplex[0], simplex[1], simplex[2])

    pa = sum(w * p for w, p in zip(weights, wa))
    pb = sum(w * p for w, p in zip(weights, wb))
    closest = sum(w * p for w, p in zip(weights, simplex))
    return GJKResult(overlapping=False, closest_point_a=pa, closest_point_b=pb,
                     distance=float(np.linalg.norm(closest)))


def _closest_on_segment(b, a) -> List[float]:
    ab = b - a
    denom = np.dot(ab, ab)
    if denom < 1e-12:
        return [0.0, 1.0]
    t = float(np.clip(-np.dot(a, ab) / denom, 0.0, 1.0))
    return [t, 1.0 - t]


def _closest_on_triangle(c, b, a) -> List[float]:
    # Standard closest-point-on-triangle-to-point (here point = origin),
    # via barycentric coordinates - see Ericson, "Real-Time Collision
    # Detection", 5.1.5, adapted for origin as the query point.
    v0, v1 = b - a, c - a
    v2 = a - _ORIGIN
    d00, d01, d11 = np.dot(v0, v0), np.dot(v0, v1), np.dot(v1, v1)
    d20, d21 = np.dot(-v2, v0), np.dot(-v2, v1)
    denom = d00 * d11 - d01 * d01
    if abs(denom) < 1e-12:
        return [1.0 / 3, 1.0 / 3, 1.0 / 3]
    v = (d11 * d20 - d01 * d21) / denom
    w = (d00 * d21 - d01 * d20) / denom
    u = 1.0 - v - w
    u, v, w = max(u, 0.0), max(v, 0.0), max(w, 0.0)
    total = u + v + w
    if total < 1e-12:
        return [1.0 / 3, 1.0 / 3, 1.0 / 3]
    return [w / total, v / total, u / total]  # weights for [c, b, a]


@dataclass
class EPAResult:
    normal: np.ndarray  # points from A toward B
    penetration: float
    point_a: np.ndarray  # witness point on A's surface (or manifold centroid)
    point_b: np.ndarray  # witness point on B's surface (or manifold centroid)
    manifold: List[np.ndarray] = field(
        default_factory=list)  # optional: multiple contact points at near-equal depth (see overlap_vs_halfspace)


def epa(support_a: SupportFn, support_b: SupportFn, gjk_result: GJKResult) -> Optional[EPAResult]:
    """Expand a GJK simplex known to enclose the origin into the actual
    penetration depth and normal (see module docstring for why this
    rebuilds the hull each iteration rather than hand-maintaining it)."""
    from scipy.spatial import ConvexHull, QhullError

    verts = list(gjk_result.simplex)
    wa = list(gjk_result.simplex_witnesses_a)
    wb = list(gjk_result.simplex_witnesses_b)

    if len(verts) < 4:
        return None  # degenerate contact (a single point/edge/face touch)

    for _ in range(_EPA_MAX_ITERATIONS):
        points = np.array(verts)
        try:
            hull = ConvexHull(points)
        except QhullError:
            return None

        # Each hull facet's equation is normal.x + offset = 0, normal
        # pointing outward; distance from the origin to the facet's plane
        # along that outward normal is -offset (facets satisfy
        # normal.x + offset <= 0 for interior points, so the origin being
        # enclosed means offset <= 0 for every facet). The CLOSEST face is
        # the one with the SMALLEST such distance (verified against known
        # penetration depths - an earlier version picked the farthest
        # face here by mistake, an inverted-sign bug caught only by
        # testing against a known-correct answer).
        offsets = hull.equations[:, 3]
        normals = hull.equations[:, :3]
        distances = -offsets
        face_idx = int(np.argmin(distances))
        normal = normals[face_idx]
        dist = float(distances[face_idx])

        p, pa, pb = minkowski_support(support_a, support_b, normal)
        d = float(np.dot(p, normal))

        if d - dist < _EPA_TOLERANCE or any(np.linalg.norm(p - v) < 1e-9 for v in verts):
            simplex_ids = hull.simplices[face_idx]
            bary = _closest_on_triangle(points[simplex_ids[2]], points[simplex_ids[1]], points[simplex_ids[0]])
            point_a = (bary[0] * wa[simplex_ids[2]] + bary[1] * wa[simplex_ids[1]] + bary[2] * wa[simplex_ids[0]])
            point_b = (bary[0] * wb[simplex_ids[2]] + bary[1] * wb[simplex_ids[1]] + bary[2] * wb[simplex_ids[0]])
            return EPAResult(normal=normal, penetration=max(dist, 0.0),
                             point_a=point_a, point_b=point_b)

        verts.append(p);
        wa.append(pa);
        wb.append(pb)

    logger.debug("EPA exceeded max iterations")
    return None


def closest_point_on_hull(support_fn: SupportFn, point: np.ndarray) -> np.ndarray:
    """Closest point on a convex hull (given by its support function) to
    an arbitrary world-space point - used for relationship discovery
    (proximity) rather than overlap."""
    point_support = lambda d: point  # noqa: E731
    result = gjk(support_fn, point_support)
    if result.overlapping:
        return point.copy()
    return result.closest_point_a


def contact_manifold_points(points_a: np.ndarray, points_b: np.ndarray, normal: np.ndarray,
                            max_points: int = 4, tolerance: float = 0.01) -> List[np.ndarray]:
    """Generic multi-point contact manifold for two bodies' vertex sets
    given an already-known contact normal (from EPA). Finds A's vertices
    closest to touching B (most extreme along +normal) and B's vertices
    closest to touching A (most extreme along -normal), and returns their
    union as a set of secondary contact points.

    This is the body-body counterpart to overlap_vs_halfspace's manifold:
    a flat face resting on another flat face (e.g. a box stacked on a
    box) has several vertices on EACH side near the contact plane
    simultaneously, and an impulse response using only the single EPA
    witness point cannot damp rotation centered near that point - a
    stacked box was observed to tip and scatter instead of settling
    until this was added. Not a true clipped contact polygon (which would
    pair up matching features on each side) - just the near-extremal
    vertices from both bodies, which is enough to damp in-plane spin and
    is a strict improvement over a single point for the same reason the
    ground case's manifold is.
    """
    out: List[np.ndarray] = []
    if len(points_a):
        proj_a = points_a @ normal
        near_a = points_a[proj_a >= proj_a.max() - tolerance]
        if len(near_a) > max_points:
            step = len(near_a) // max_points
            near_a = near_a[::max(1, step)][:max_points]
        out.extend(near_a)
    if len(points_b):
        proj_b = points_b @ normal
        near_b = points_b[proj_b <= proj_b.min() + tolerance]
        if len(near_b) > max_points:
            step = len(near_b) // max_points
            near_b = near_b[::max(1, step)][:max_points]
        out.extend(near_b)
    return out


# ---------------------------------------------------------------------------
# Half-space (infinite planar surface) - exact, O(1). See module docstring
# for why this is a geometric primitive rather than a "ground" concept.
# ---------------------------------------------------------------------------

@dataclass
class HalfSpace:
    point: np.ndarray  # any point on the surface
    normal: np.ndarray  # outward unit normal


def overlap_vs_halfspace(points: np.ndarray, half_space: HalfSpace, max_manifold_points: int = 4
                         ) -> Optional[EPAResult]:
    """Exact penetration test of a point cloud (a body's transformed
    vertices - any convex OR concave mesh; the deepest points are always
    actual vertices, unlike the convex-hull approximation GJK/EPA make for
    body-body contact) against a half-space. Returns None if not
    penetrating.

    `EPAResult.manifold` holds every vertex within `tolerance` of the
    single deepest one (up to `max_manifold_points`), not just their
    average. A flat face resting on the ground has several vertices at
    (near) the same depth simultaneously - collapsing them to a single
    averaged contact point loses exactly the information needed to damp
    in-plane spin: an impulse applied only at the centroid has zero
    effect on rotation centered near that centroid, even though the
    actual corners are visibly sliding (observed directly: a box toppled
    flat, then spun in place indefinitely instead of settling, until this
    was fixed).

    `tolerance` is a FIXED absolute value (not scaled by penetration
    depth) - a shallow-penetration, near-flat contact still needs several
    corners recognized as the same patch even though their depths differ
    by a few millimeters; scaling tolerance down with depth was tried and
    silently degenerated to single-point contact for exactly the shallow
    contacts where multi-point matters most.
    """
    if len(points) == 0:
        return None
    signed = (points - half_space.point) @ half_space.normal
    min_signed = float(signed.min())
    depth = -min_signed
    if depth <= 0:
        return None
    tolerance = 0.01
    near_deepest = points[signed <= min_signed + tolerance]
    if len(near_deepest) > max_manifold_points:
        step = len(near_deepest) // max_manifold_points
        near_deepest = near_deepest[::max(1, step)][:max_manifold_points]
    manifold = [p - half_space.normal * float(np.dot(p - half_space.point, half_space.normal))
                for p in near_deepest]
    deepest = near_deepest.mean(axis=0)
    surface_point = deepest - half_space.normal * float(np.dot(deepest - half_space.point, half_space.normal))
    return EPAResult(normal=half_space.normal.copy(), penetration=depth,
                     point_a=deepest, point_b=surface_point, manifold=manifold)
