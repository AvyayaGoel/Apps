"""
meshes.py - CPU-side mesh generation for V2 shapes.

Meshes are generated once per distinct shape (the renderer caches them by
Shape.key()) and reused for every body of that shape. Rendering is indexed
triangles from VBOs - the per-frame Python loop over triangles that made
V1 slow is gone.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from physics.shapes import Shape


@dataclass
class Mesh:
    positions: tuple[float, ...]
    normals: tuple[float, ...]
    indices: tuple[int, ...]
    uvs: tuple[float, ...] = ()

    def index_count(self) -> int:
        return len(self.indices)


def _lathe(profile: list[tuple[float, float, float, float]], segments: int) -> Mesh:
    """Revolve a (radius, y, normal_radius, normal_y) profile around Y.

    UVs included: u goes around (with a duplicated seam column so textures
    don't smear across it), v goes along the profile.
    """
    positions: list[float] = []
    normals: list[float] = []
    uvs: list[float] = []
    indices: list[int] = []
    rings = len(profile)
    cols = segments + 1
    for i, (r, y, nr, ny) in enumerate(profile):
        v = i / max(rings - 1, 1)
        for s in range(cols):
            phi = 2.0 * math.pi * s / segments
            c, sn = math.cos(phi), math.sin(phi)
            positions.extend((r * c, y, r * sn))
            normals.extend((nr * c, ny, nr * sn))
            uvs.extend((s / segments, v))
    for i in range(rings - 1):
        for s in range(segments):
            a = i * cols + s
            b = a + 1
            c = (i + 1) * cols + s
            d = c + 1
            indices.extend((a, c, b, b, c, d))
    return Mesh(tuple(positions), tuple(normals), tuple(indices), tuple(uvs))


def _sphere_mesh(radius: float) -> Mesh:
    profile = []
    steps = 18
    for i in range(steps + 1):
        theta = -math.pi / 2.0 + math.pi * i / steps
        profile.append((radius * math.cos(theta), radius * math.sin(theta), math.cos(theta), math.sin(theta)))
    return _lathe(profile, 28)


def _capsule_mesh(radius: float, half_height: float) -> Mesh:
    profile = []
    steps = 6
    for i in range(steps + 1):  # bottom hemisphere
        theta = -math.pi / 2.0 + (math.pi / 2.0) * i / steps
        profile.append(
            (radius * math.cos(theta), -half_height + radius * math.sin(theta), math.cos(theta), math.sin(theta)))
    for i in range(steps + 1):  # top hemisphere (i=0 is the side point)
        theta = (math.pi / 2.0) * i / steps
        profile.append(
            (radius * math.cos(theta), half_height + radius * math.sin(theta), math.cos(theta), math.sin(theta)))
    return _lathe(profile, 24)


def _unit_cylinder_mesh() -> Mesh:
    # radius 0.5, height 1, axis Y. Duplicated profile points give the caps
    # and side their own normals.
    profile = [
        (0.0, -0.5, 0.0, -1.0),
        (0.5, -0.5, 0.0, -1.0),
        (0.5, -0.5, 1.0, 0.0),
        (0.5, 0.5, 1.0, 0.0),
        (0.0, 0.5, 0.0, 1.0),
    ]
    return _lathe(profile, 20)


def build_helical_spring(turns: float = 8.0, wire_radius: float = 0.14,
                         steps_per_turn: int = 24, tube_segments: int = 8,
                         axial_wire_scale: float = 0.1) -> Mesh:
    """Build a tubular helix with wire compressed for the renderer's axial stretch."""
    turns = max(1.0, float(turns))
    steps = max(8, int(turns * max(8, steps_per_turn)))
    sides = max(6, int(tube_segments))
    axial_wire_scale = max(1e-4, float(axial_wire_scale))
    centers: list[tuple[float, float, float]] = []
    angles: list[float] = []
    for i in range(steps + 1):
        t = i / steps
        angle = 2.0 * math.pi * turns * t
        centers.append((math.cos(angle), t - 0.5, math.sin(angle)))
        angles.append(angle)

    positions: list[float] = []
    normals: list[float] = []
    indices: list[int] = []
    for i, center in enumerate(centers):
        before = centers[max(0, i - 1)]
        after = centers[min(steps, i + 1)]
        tangent = tuple(after[j] - before[j] for j in range(3))
        tangent_len = math.sqrt(sum(v * v for v in tangent)) or 1.0
        tangent = tuple(v / tangent_len for v in tangent)

        angle = angles[i]
        radial = (math.cos(angle), 0.0, math.sin(angle))
        projection = sum(radial[j] * tangent[j] for j in range(3))
        normal = tuple(radial[j] - projection * tangent[j] for j in range(3))
        normal_len = math.sqrt(sum(v * v for v in normal)) or 1.0
        normal = tuple(v / normal_len for v in normal)
        binormal = (
            normal[1] * tangent[2] - normal[2] * tangent[1],
            normal[2] * tangent[0] - normal[0] * tangent[2],
            normal[0] * tangent[1] - normal[1] * tangent[0],
        )

        for side in range(sides):
            phi = 2.0 * math.pi * side / sides
            c, s = math.cos(phi), math.sin(phi)
            outward = tuple(c * normal[j] + s * binormal[j] for j in range(3))
            positions.extend((
                center[0] + wire_radius * outward[0],
                center[1] + wire_radius * axial_wire_scale * outward[1],
                center[2] + wire_radius * outward[2],
            ))
            local_normal = (outward[0], outward[1] / axial_wire_scale, outward[2])
            normal_len = math.sqrt(sum(v * v for v in local_normal)) or 1.0
            normals.extend(v / normal_len for v in local_normal)

    for i in range(steps):
        for side in range(sides):
            a = i * sides + side
            b = i * sides + (side + 1) % sides
            c = (i + 1) * sides + side
            d = (i + 1) * sides + (side + 1) % sides
            indices.extend((a, c, b, b, c, d))
    return Mesh(tuple(positions), tuple(normals), tuple(indices))


def _box_mesh(hx: float, hy: float, hz: float) -> Mesh:
    faces = [
        ((1, 0, 0), [(hx, -hy, -hz), (hx, hy, -hz), (hx, hy, hz), (hx, -hy, hz)]),
        ((-1, 0, 0), [(-hx, -hy, hz), (-hx, hy, hz), (-hx, hy, -hz), (-hx, -hy, -hz)]),
        ((0, 1, 0), [(-hx, hy, -hz), (-hx, hy, hz), (hx, hy, hz), (hx, hy, -hz)]),
        ((0, -1, 0), [(-hx, -hy, hz), (-hx, -hy, -hz), (hx, -hy, -hz), (hx, -hy, hz)]),
        ((0, 0, 1), [(-hx, -hy, hz), (hx, -hy, hz), (hx, hy, hz), (-hx, hy, hz)]),
        ((0, 0, -1), [(hx, -hy, -hz), (-hx, -hy, -hz), (-hx, hy, -hz), (hx, hy, -hz)]),
    ]
    positions: list[float] = []
    normals: list[float] = []
    uvs: list[float] = []
    indices: list[int] = []
    face_uvs = [(0.0, 0.0), (0.0, 1.0), (1.0, 1.0), (1.0, 0.0)]
    for n, corners in faces:
        base = len(positions) // 3
        for c, uv in zip(corners, face_uvs):
            positions.extend(c)
            normals.extend(n)
            uvs.extend(uv)
        indices.extend((base, base + 1, base + 2, base, base + 2, base + 3))
    return Mesh(tuple(positions), tuple(normals), tuple(indices), tuple(uvs))


def _disc_mesh(segments: int = 64) -> Mesh:
    positions = [0.0, 0.0, 0.0]
    normals = [0.0, 1.0, 0.0]
    indices: list[int] = []
    for i in range(segments):
        phi = 2.0 * math.pi * i / segments
        positions.extend((math.cos(phi), 0.0, math.sin(phi)))
        normals.extend((0.0, 1.0, 0.0))
    for i in range(segments):
        nxt = 1 + (i + 1) % segments
        indices.extend((0, 1 + i, nxt))
    return Mesh(tuple(positions), tuple(normals), tuple(indices))


def _ring_mesh(inner: float = 0.90, outer: float = 1.0, segments: int = 64) -> Mesh:
    positions: list[float] = []
    normals: list[float] = []
    indices: list[int] = []
    for i in range(segments):
        phi = 2.0 * math.pi * i / segments
        c, s = math.cos(phi), math.sin(phi)
        positions.extend((inner * c, 0.0, inner * s))
        positions.extend((outer * c, 0.0, outer * s))
        normals.extend((0.0, 1.0, 0.0))
        normals.extend((0.0, 1.0, 0.0))
    for i in range(segments):
        j = (i + 1) % segments
        a, b = 2 * i, 2 * i + 1
        c, d = 2 * j, 2 * j + 1
        indices.extend((a, b, c, b, d, c))
    return Mesh(tuple(positions), tuple(normals), tuple(indices))


def build_sphere(radius: float) -> Mesh:
    """Raw sphere mesh at any radius (for the sky dome; Shape clamps to 5m)."""
    return _sphere_mesh(radius)


def build_shape_mesh(shape: Shape) -> Mesh:
    if shape.kind == "sphere":
        return _sphere_mesh(shape.radius)
    if shape.kind == "box":
        hx, hy, hz = shape.half_extents
        return _box_mesh(hx, hy, hz)
    return _capsule_mesh(shape.radius, shape.half_height)


def build_unit_cylinder() -> Mesh:
    return _unit_cylinder_mesh()


def build_disc() -> Mesh:
    return _disc_mesh()


def build_ring() -> Mesh:
    return _ring_mesh()
