"""
math3d.py - small, dependency-free 3D math for V2.

Vectors are plain ``(x, y, z)`` tuples, quaternions are ``(x, y, z, w)`` tuples,
and 3x3 matrices are 9-tuples in row-major order. Tuples (instead of numpy
arrays) keep per-body physics math cheap: for the handful of operations a
contact needs, numpy's per-call overhead is actually *slower* than plain
Python floats, and it removes numpy from the dependency list entirely.

4x4 matrices are column-major (OpenGL order), 16-tuples.
"""
from __future__ import annotations

import math

Vec3 = tuple[float, float, float]
Quat = tuple[float, float, float, float]
Mat3 = tuple[float, ...]  # 9 elements, row-major

ZERO: Vec3 = (0.0, 0.0, 0.0)
UP: Vec3 = (0.0, 1.0, 0.0)
IDENTITY_Q: Quat = (0.0, 0.0, 0.0, 1.0)
IDENTITY_M3: Mat3 = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)


# --------------------------------------------------------------------- vectors
def v_add(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def v_sub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def v_scale(a: Vec3, s: float) -> Vec3:
    return (a[0] * s, a[1] * s, a[2] * s)


def v_neg(a: Vec3) -> Vec3:
    return (-a[0], -a[1], -a[2])


def v_dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def v_cross(a: Vec3, b: Vec3) -> Vec3:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def v_len2(a: Vec3) -> float:
    return a[0] * a[0] + a[1] * a[1] + a[2] * a[2]


def v_len(a: Vec3) -> float:
    return math.sqrt(v_len2(a))


def v_norm(a: Vec3) -> Vec3:
    n = v_len(a)
    if n < 1e-12:
        return ZERO
    inv = 1.0 / n
    return (a[0] * inv, a[1] * inv, a[2] * inv)


def v_lerp(a: Vec3, b: Vec3, t: float) -> Vec3:
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t)


def clamp(x: float, lo: float, hi: float) -> float:
    return lo if x < lo else (hi if x > hi else x)


# ----------------------------------------------------------------- quaternions
def q_norm(q: Quat) -> Quat:
    n = math.sqrt(q[0] * q[0] + q[1] * q[1] + q[2] * q[2] + q[3] * q[3])
    if n < 1e-12:
        return IDENTITY_Q
    inv = 1.0 / n
    return (q[0] * inv, q[1] * inv, q[2] * inv, q[3] * inv)


def q_mul(a: Quat, b: Quat) -> Quat:
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return (
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
        aw * bw - ax * bx - ay * by - az * bz,
    )


def q_conjugate(q: Quat) -> Quat:
    return (-q[0], -q[1], -q[2], q[3])


def q_from_axis_angle(axis: Vec3, angle_rad: float) -> Quat:
    ax = v_norm(axis)
    s = math.sin(angle_rad * 0.5)
    return (ax[0] * s, ax[1] * s, ax[2] * s, math.cos(angle_rad * 0.5))


def q_rotate(q: Quat, v: Vec3) -> Vec3:
    # v' = v + 2 * cross(q.xyz, cross(q.xyz, v) + q.w * v)
    qv = (q[0], q[1], q[2])
    t = v_scale(v_add(v_cross(qv, v), v_scale(v, q[3])), 2.0)
    return v_add(v, v_cross(qv, t))


def q_to_mat3(q: Quat) -> Mat3:
    x, y, z, w = q_norm(q)
    xx, yy, zz = x * x, y * y, z * z
    xy, xz, yz = x * y, x * z, y * z
    wx, wy, wz = w * x, w * y, w * z
    return (
        1.0 - 2.0 * (yy + zz), 2.0 * (xy - wz), 2.0 * (xz + wy),
        2.0 * (xy + wz), 1.0 - 2.0 * (xx + zz), 2.0 * (yz - wx),
        2.0 * (xz - wy), 2.0 * (yz + wx), 1.0 - 2.0 * (xx + yy),
    )


def q_from_euler_yxz(pitch: float, yaw: float, roll: float) -> Quat:
    """Euler (radians) in the UI-friendly order: yaw about Y, then pitch
    about X, then roll about Z. q = qY * qX * qZ."""
    qy = q_from_axis_angle(UP, yaw)
    qx = q_from_axis_angle((1.0, 0.0, 0.0), pitch)
    qz = q_from_axis_angle((0.0, 0.0, 1.0), roll)
    return q_norm(q_mul(q_mul(qy, qx), qz))


def q_to_euler_yxz(q: Quat) -> tuple[float, float, float]:
    """Returns (pitch, yaw, roll) in radians, matching q_from_euler_yxz."""
    m = q_to_mat3(q)
    pitch = math.asin(clamp(-m[5], -1.0, 1.0))
    cp = math.cos(pitch)
    if abs(cp) > 1e-6:
        yaw = math.atan2(m[2], m[8])
        roll = math.atan2(m[3], m[4])
    else:  # gimbal lock: fold roll into yaw, approximately
        yaw = math.atan2(-m[6], m[0])
        roll = 0.0
    return (pitch, yaw, roll)


def q_integrate(q: Quat, omega_world: Vec3, dt: float) -> Quat:
    if v_len2(omega_world) < 1e-18 or dt == 0.0:
        return q_norm(q)
    wq: Quat = (omega_world[0], omega_world[1], omega_world[2], 0.0)
    dq = q_mul(wq, q)
    f = 0.5 * dt
    return q_norm((q[0] + dq[0] * f, q[1] + dq[1] * f, q[2] + dq[2] * f, q[3] + dq[3] * f))


# ---------------------------------------------------------------------- mat3
def m_apply(m: Mat3, v: Vec3) -> Vec3:
    return (
        m[0] * v[0] + m[1] * v[1] + m[2] * v[2],
        m[3] * v[0] + m[4] * v[1] + m[5] * v[2],
        m[6] * v[0] + m[7] * v[1] + m[8] * v[2],
    )


def m_apply_transpose(m: Mat3, v: Vec3) -> Vec3:
    return (
        m[0] * v[0] + m[3] * v[1] + m[6] * v[2],
        m[1] * v[0] + m[4] * v[1] + m[7] * v[2],
        m[2] * v[0] + m[5] * v[1] + m[8] * v[2],
    )


def m_columns(m: Mat3) -> tuple[Vec3, Vec3, Vec3]:
    """The three basis images (columns) of a row-major mat3."""
    return (
        (m[0], m[3], m[6]),
        (m[1], m[4], m[7]),
        (m[2], m[5], m[8]),
    )


# ---------------------------------------------------------------------- mat4
def mat4_perspective(fov_deg: float, aspect: float, near: float, far: float) -> tuple[float, ...]:
    f = 1.0 / math.tan(math.radians(fov_deg) * 0.5)
    a = aspect if aspect != 0.0 else 1.0
    return (
        f / a, 0.0, 0.0, 0.0,
        0.0, f, 0.0, 0.0,
        0.0, 0.0, (far + near) / (near - far), -1.0,
        0.0, 0.0, (2.0 * far * near) / (near - far), 0.0,
    )


def mat4_look_at(eye: Vec3, center: Vec3, up: Vec3) -> tuple[float, ...]:
    f = v_norm(v_sub(center, eye))
    s = v_norm(v_cross(f, up))
    u = v_cross(s, f)
    return (
        s[0], u[0], -f[0], 0.0,
        s[1], u[1], -f[1], 0.0,
        s[2], u[2], -f[2], 0.0,
        -v_dot(s, eye), -v_dot(u, eye), v_dot(f, eye), 1.0,
    )


def mat4_model(position: Vec3, quat: Quat, scale: Vec3 = (1.0, 1.0, 1.0)) -> tuple[float, ...]:
    r = q_to_mat3(quat)
    c0, c1, c2 = m_columns(r)
    return (
        c0[0] * scale[0], c0[1] * scale[0], c0[2] * scale[0], 0.0,
        c1[0] * scale[1], c1[1] * scale[1], c1[2] * scale[1], 0.0,
        c2[0] * scale[2], c2[1] * scale[2], c2[2] * scale[2], 0.0,
        position[0], position[1], position[2], 1.0,
    )


def mat4_from_basis(position: Vec3, col_x: Vec3, col_y: Vec3, col_z: Vec3) -> tuple[float, ...]:
    return (
        col_x[0], col_x[1], col_x[2], 0.0,
        col_y[0], col_y[1], col_y[2], 0.0,
        col_z[0], col_z[1], col_z[2], 0.0,
        position[0], position[1], position[2], 1.0,
    )


def mat4_translation(position: Vec3) -> tuple[float, ...]:
    return (
        1.0, 0.0, 0.0, 0.0,
        0.0, 1.0, 0.0, 0.0,
        0.0, 0.0, 1.0, 0.0,
        position[0], position[1], position[2], 1.0,
    )
