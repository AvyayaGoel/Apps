// fast_engine.cpp - C++ physics core for Physics Sandbox V2.
//
// This is a port of the Python solver's hot paths (broadphase, narrowphase,
// sequential-impulse solve, integration, sleep) - the parts that were
// slow in pure Python. The Python side keeps authority over scene state
// (bodies, selection, save/load, UI) and calls Engine::step_frame once per
// rendered frame with flat float32 arrays; this module runs all fixed
// substeps internally, keeps its warm-start cache between calls, and
// writes the resulting states back into the same buffer.
//
// Body record layout (stride 30 floats):
//   0-2 pos, 3-5 vel, 6-9 quat(xyzw), 10-12 angvel, 13 inv_mass,
//   14-16 inv_inertia_local, 17 friction, 18 restitution, 19 density,
//   20 is_static, 21 asleep, 22 sleep_timer, 23 shape_kind (0 sphere,
//   1 box, 2 capsule), 24 radius, 25-27 half_extents, 28 half_height,
//   29 mass
// Settings layout (12+ floats):
//   0-2 gravity, 3-5 wind_velocity, 6 medium_density, 7 angular_drag,
//   8 ground_friction, 9 ground_restitution, 10 solver_iterations,
//   11 sleep_enabled
// Spring layout (stride 6): a_index, b_index, rest_length, stiffness,
//   damping, enabled
#include <pybind11/pybind11.h>

#include <algorithm>
#include <array>
#include <cmath>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

namespace py = pybind11;

// --------------------------------------------------------------------- math
struct V {
    double x = 0, y = 0, z = 0;
    V() = default;
    V(double x_, double y_, double z_) : x(x_), y(y_), z(z_) {}
    V operator+(const V& o) const { return {x + o.x, y + o.y, z + o.z}; }
    V operator-(const V& o) const { return {x - o.x, y - o.y, z - o.z}; }
    V operator*(double s) const { return {x * s, y * s, z * s}; }
    V operator-() const { return {-x, -y, -z}; }
    V& operator+=(const V& o) { x += o.x; y += o.y; z += o.z; return *this; }
};

inline double dot(const V& a, const V& b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
inline V cross(const V& a, const V& b) {
    return {a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x};
}
inline double len2(const V& a) { return dot(a, a); }
inline double vlen(const V& a) { return std::sqrt(len2(a)); }
inline V vnorm(const V& a) {
    double n = vlen(a);
    if (n < 1e-12) return {0, 0, 0};
    return a * (1.0 / n);
}
inline double clampd(double v, double lo, double hi) { return v < lo ? lo : (v > hi ? hi : v); }

struct Q { double x = 0, y = 0, z = 0, w = 1; };

inline Q qnorm(const Q& q) {
    double n = std::sqrt(q.x * q.x + q.y * q.y + q.z * q.z + q.w * q.w);
    if (n < 1e-12) return {0, 0, 0, 1};
    return {q.x / n, q.y / n, q.z / n, q.w / n};
}
inline Q qmul(const Q& a, const Q& b) {
    return {
        a.w * b.x + a.x * b.w + a.y * b.z - a.z * b.y,
        a.w * b.y - a.x * b.z + a.y * b.w + a.z * b.x,
        a.w * b.z + a.x * b.y - a.y * b.x + a.z * b.w,
        a.w * b.w - a.x * b.x - a.y * b.y - a.z * b.z,
    };
}
inline Q qIntegrate(const Q& q, const V& omega, double dt) {
    if (len2(omega) < 1e-18 || dt == 0.0) return qnorm(q);
    Q dq = qmul({omega.x, omega.y, omega.z, 0.0}, q);
    double f = 0.5 * dt;
    return qnorm({q.x + dq.x * f, q.y + dq.y * f, q.z + dq.z * f, q.w + dq.w * f});
}
// row-major 3x3
inline std::array<double, 9> qToMat3(const Q& qq) {
    Q q = qnorm(qq);
    double xx = q.x * q.x, yy = q.y * q.y, zz = q.z * q.z;
    double xy = q.x * q.y, xz = q.x * q.z, yz = q.y * q.z;
    double wx = q.w * q.x, wy = q.w * q.y, wz = q.w * q.z;
    return {
        1.0 - 2.0 * (yy + zz), 2.0 * (xy - wz), 2.0 * (xz + wy),
        2.0 * (xy + wz), 1.0 - 2.0 * (xx + zz), 2.0 * (yz - wx),
        2.0 * (xz - wy), 2.0 * (yz + wx), 1.0 - 2.0 * (xx + yy),
    };
}
inline V mApply(const std::array<double, 9>& m, const V& v) {
    return {m[0] * v.x + m[1] * v.y + m[2] * v.z,
            m[3] * v.x + m[4] * v.y + m[5] * v.z,
            m[6] * v.x + m[7] * v.y + m[8] * v.z};
}
inline V mApplyT(const std::array<double, 9>& m, const V& v) {
    return {m[0] * v.x + m[3] * v.y + m[6] * v.z,
            m[1] * v.x + m[4] * v.y + m[7] * v.z,
            m[2] * v.x + m[5] * v.y + m[8] * v.z};
}

// --------------------------------------------------------------------- body
struct Body {
    V pos, vel, ang;
    Q quat{0, 0, 0, 1};
    std::array<double, 9> rot{1, 0, 0, 0, 1, 0, 0, 0, 1};
    double invMass = 1;
    double invInertia[3] = {1, 1, 1};
    double friction = 0.5, restitution = 0.3, density = 950, mass = 1;
    bool isStatic = false, asleep = false;
    double sleepTimer = 0;
    int kind = 0;  // 0 sphere, 1 box, 2 capsule
    double radius = 0.5;
    double half[3] = {0.5, 0.5, 0.5};
    double halfHeight = 0.45;
    int id = 0;
    bool identityRot = true;
    bool isoInertia = false;

    void refreshRotation() {
        quat = qnorm(quat);
        rot = qToMat3(quat);
        identityRot = std::abs(quat.x) < 1e-12 && std::abs(quat.y) < 1e-12 && std::abs(quat.z) < 1e-12;
        isoInertia = std::abs(invInertia[0] - invInertia[1]) < 1e-12 &&
                     std::abs(invInertia[1] - invInertia[2]) < 1e-12;
    }
    V localToWorld(const V& p) const { return mApply(rot, p) + pos; }
    V worldToLocal(const V& p) const { return mApplyT(rot, p - pos); }
    V boxAxes(int i) const {  // column i of R
        const auto& m = rot;
        if (i == 0) return {m[0], m[3], m[6]};
        if (i == 1) return {m[1], m[4], m[7]};
        return {m[2], m[5], m[8]};
    }
    double boundingRadius() const {
        if (kind == 0) return radius;
        if (kind == 1) return std::sqrt(half[0] * half[0] + half[1] * half[1] + half[2] * half[2]);
        return std::sqrt(radius * radius + halfHeight * halfHeight);
    }
    void localAabb(V& lo, V& hi) const {
        if (kind == 0) {
            lo = {-radius, -radius, -radius};
            hi = {radius, radius, radius};
        } else if (kind == 1) {
            lo = {-half[0], -half[1], -half[2]};
            hi = {half[0], half[1], half[2]};
        } else {
            double h = halfHeight + radius;
            lo = {-radius, -h, -radius};
            hi = {radius, h, radius};
        }
    }
    // returns {minx,miny,minz,maxx,maxy,maxz} in arr[0..5]
    std::array<double, 6> aabb() const {
        if (kind == 0) {
            return {pos.x - radius, pos.y - radius, pos.z - radius,
                    pos.x + radius, pos.y + radius, pos.z + radius};
        }
        V lo, hi;
        localAabb(lo, hi);
        std::array<double, 6> out{1e300, 1e300, 1e300, -1e300, -1e300, -1e300};
        for (double x : {lo.x, hi.x})
            for (double y : {lo.y, hi.y})
                for (double z : {lo.z, hi.z}) {
                    V w = localToWorld({x, y, z});
                    out[0] = std::min(out[0], w.x); out[3] = std::max(out[3], w.x);
                    out[1] = std::min(out[1], w.y); out[4] = std::max(out[4], w.y);
                    out[2] = std::min(out[2], w.z); out[5] = std::max(out[5], w.z);
                }
        return out;
    }
    V invInertiaApply(const V& v) const {
        if (isStatic || asleep) return {0, 0, 0};
        if (isoInertia) return v * invInertia[0];
        if (identityRot) return {v.x * invInertia[0], v.y * invInertia[1], v.z * invInertia[2]};
        V local = mApplyT(rot, v);
        V scaled{local.x * invInertia[0], local.y * invInertia[1], local.z * invInertia[2]};
        return mApply(rot, scaled);
    }
    V velocityAtR(const V& r) const { return vel + cross(ang, r); }
    V velocityAtPoint(const V& p) const { return velocityAtR(p - pos); }
    void applyImpulseR(const V& impulse, const V& r) {
        if (isStatic || asleep || invMass == 0.0) return;
        vel += impulse * invMass;
        ang += invInertiaApply(cross(r, impulse));
    }
    void wake() { asleep = false; sleepTimer = 0.0; }
    double frontalArea() const {
        const double pi = 3.141592653589793;
        if (kind == 0) return pi * radius * radius;
        if (kind == 1)
            return (4.0 * half[1] * half[2] + 4.0 * half[0] * half[2] + 4.0 * half[0] * half[1]) / 3.0;
        return pi * radius * radius + 2.0 * radius * halfHeight;
    }
    double dragCd() const { return kind == 0 ? 0.47 : (kind == 1 ? 1.05 : 0.80); }
};

inline void capsuleEndpoints(const Body& b, V& p1, V& p2) {
    p1 = b.localToWorld({0, -b.halfHeight, 0});
    p2 = b.localToWorld({0, b.halfHeight, 0});
}

// ---------------------------------------------------------- segment closest
inline void segmentClosest(const V& p1, const V& q1, const V& p2, const V& q2,
                           V& c1, V& c2, double& t1out, double& t2out) {
    double d1x = q1.x - p1.x, d1y = q1.y - p1.y, d1z = q1.z - p1.z;
    double d2x = q2.x - p2.x, d2y = q2.y - p2.y, d2z = q2.z - p2.z;
    double rx = p1.x - p2.x, ry = p1.y - p2.y, rz = p1.z - p2.z;
    double a = d1x * d1x + d1y * d1y + d1z * d1z;
    double e = d2x * d2x + d2y * d2y + d2z * d2z;
    double f = d2x * rx + d2y * ry + d2z * rz;
    const double eps = 1e-12;
    double t1 = 0, t2 = 0;
    if (a <= eps && e <= eps) { c1 = p1; c2 = p2; t1out = 0; t2out = 0; return; }
    if (a <= eps) {
        t2 = e > eps ? clampd(f / e, 0, 1) : 0;
        c1 = p1; c2 = {p2.x + d2x * t2, p2.y + d2y * t2, p2.z + d2z * t2};
        t1out = 0; t2out = t2; return;
    }
    double c = d1x * rx + d1y * ry + d1z * rz;
    if (e <= eps) {
        t1 = clampd(-c / a, 0, 1);
        c1 = {p1.x + d1x * t1, p1.y + d1y * t1, p1.z + d1z * t1}; c2 = p2;
        t1out = t1; t2out = 0; return;
    }
    double b = d1x * d2x + d1y * d2y + d1z * d2z;
    double denom = a * e - b * b;
    t1 = denom > eps ? clampd((b * f - c * e) / denom, 0, 1) : 0;
    t2 = (b * t1 + f) / e;
    if (t2 < 0.0) { t2 = 0.0; t1 = clampd(-c / a, 0, 1); }
    else if (t2 > 1.0) { t2 = 1.0; t1 = clampd((b - c) / a, 0, 1); }
    t2 = clampd(t2, 0, 1);
    c1 = {p1.x + d1x * t1, p1.y + d1y * t1, p1.z + d1z * t1};
    c2 = {p2.x + d2x * t2, p2.y + d2y * t2, p2.z + d2z * t2};
    t1out = t1; t2out = t2;
}

// ------------------------------------------------------------------ contacts
struct Contact {
    V point, normal;
    double pen = 0;
    int feature = 0;
};

inline std::array<V, 8> boxCorners(const Body& b) {
    V ax = b.boxAxes(0), ay = b.boxAxes(1), az = b.boxAxes(2);
    std::array<V, 8> out;
    int idx = 0;
    for (double sx : {-1.0, 1.0})
        for (double sy : {-1.0, 1.0})
            for (double sz : {-1.0, 1.0}) {
                out[idx++] = {
                    b.pos.x + ax.x * sx * b.half[0] + ay.x * sy * b.half[1] + az.x * sz * b.half[2],
                    b.pos.y + ax.y * sx * b.half[0] + ay.y * sy * b.half[1] + az.y * sz * b.half[2],
                    b.pos.z + ax.z * sx * b.half[0] + ay.z * sy * b.half[1] + az.z * sz * b.half[2],
                };
            }
    return out;
}

inline void flipContacts(std::vector<Contact>& cs) {
    for (auto& c : cs) c.normal = -c.normal;
}

inline std::vector<Contact> dedupContacts(std::vector<Contact>&& in, double tol) {
    std::vector<Contact> out;
    double tol2 = tol * tol;
    for (auto& c : in) {
        bool dup = false;
        for (auto& o : out) if (len2(c.point - o.point) < tol2) { dup = true; break; }
        if (!dup) out.push_back(c);
    }
    return out;
}

inline std::vector<Contact> sphereSphere(const Body& a, const Body& b) {
    V d = b.pos - a.pos;
    double dist2 = len2(d);
    double rr = a.radius + b.radius;
    if (dist2 >= rr * rr) return {};
    double dist = std::sqrt(dist2);
    V n = dist > 1e-9 ? d * (1.0 / dist) : V{0, 1, 0};
    double pen = rr - dist;
    return {{a.pos + n * (a.radius - pen * 0.5), n, pen, 0}};
}

// normal points sphere -> box
inline std::vector<Contact> sphereBoxContacts(const V& center, double radius, const Body& box, int featureBase = 0) {
    V lc = box.worldToLocal(center);
    double half[3] = {box.half[0], box.half[1], box.half[2]};
    V closest{clampd(lc.x, -half[0], half[0]), clampd(lc.y, -half[1], half[1]), clampd(lc.z, -half[2], half[2])};
    bool outside = (closest.x != lc.x || closest.y != lc.y || closest.z != lc.z);
    if (outside) {
        V cp = box.localToWorld(closest);
        V delta = center - cp;
        double dist2 = len2(delta);
        if (dist2 >= radius * radius) return {};
        double dist = std::sqrt(dist2);
        V nBoxToSphere = dist > 1e-9 ? delta * (1.0 / dist) : V{0, 1, 0};
        double pen = radius - dist;
        return {{cp, -nBoxToSphere, pen, featureBase}};
    }
    int bestAxis = 0;
    double bestSign = 1.0, bestDist = 1e300;
    double lcArr[3] = {lc.x, lc.y, lc.z};
    for (int i = 0; i < 3; i++) {
        double df = half[i] - std::abs(lcArr[i]);
        if (df < bestDist) { bestDist = df; bestAxis = i; bestSign = lcArr[i] >= 0 ? 1.0 : -1.0; }
    }
    double exitLocal[3] = {0, 0, 0};
    exitLocal[bestAxis] = bestSign;
    V exitDir = mApply(box.rot, {exitLocal[0], exitLocal[1], exitLocal[2]});
    double faceLocal[3] = {lc.x, lc.y, lc.z};
    faceLocal[bestAxis] = bestSign * half[bestAxis];
    V cp = box.localToWorld({faceLocal[0], faceLocal[1], faceLocal[2]});
    return {{cp, -exitDir, radius + bestDist, featureBase}};
}

inline std::vector<Contact> sphereBox(const Body& a, const Body& b) {  // a sphere, b box
    return sphereBoxContacts(a.pos, a.radius, b, 0);
}

inline std::vector<Contact> capsuleSphere(const Body& cap, const Body& sph) {  // cap -> sph
    V p1, p2;
    capsuleEndpoints(cap, p1, p2);
    V axis = p2 - p1;
    double denom = len2(axis);
    double t = denom < 1e-12 ? 0 : clampd(dot(sph.pos - p1, axis) / denom, 0, 1);
    V cp = p1 + axis * t;
    V delta = sph.pos - cp;
    double dist = vlen(delta);
    double rr = cap.radius + sph.radius;
    if (dist >= rr) return {};
    V n = dist > 1e-9 ? delta * (1.0 / dist) : V{0, 1, 0};
    double pen = rr - dist;
    return {{cp + n * (cap.radius - pen * 0.5), n, pen, 0}};
}

inline std::vector<Contact> capsuleCapsule(const Body& a, const Body& b) {
    V p1, p2, p3, p4;
    capsuleEndpoints(a, p1, p2);
    capsuleEndpoints(b, p3, p4);
    V c1, c2;
    double t1, t2;
    segmentClosest(p1, p2, p3, p4, c1, c2, t1, t2);
    V delta = c2 - c1;
    double dist = vlen(delta);
    double rr = a.radius + b.radius;
    if (dist >= rr) return {};
    V n = dist > 1e-9 ? delta * (1.0 / dist) : V{0, 1, 0};
    double pen = rr - dist;
    return {{c1 + n * (a.radius - pen * 0.5), n, pen, 0}};
}

inline std::vector<Contact> capsuleBox(const Body& cap, const Body& box) {  // cap -> box
    V p1, p2;
    capsuleEndpoints(cap, p1, p2);
    V mid = (p1 + p2) * 0.5;
    std::vector<Contact> out;
    V centers[3] = {p1, mid, p2};
    for (int i = 0; i < 3; i++) {
        auto cs = sphereBoxContacts(centers[i], cap.radius, box, i);
        out.insert(out.end(), cs.begin(), cs.end());
    }
    return dedupContacts(std::move(out), 1e-3);
}

inline bool evalSatAxis(const V& axis, const V& d,
                        const std::array<V, 3>& axA, const std::array<V, 3>& axB,
                        const double ha[3], const double hb[3],
                        double& bestPen, V& bestAxis) {
    double dist = dot(d, axis);
    double ra = 0, rb = 0;
    for (int i = 0; i < 3; i++) {
        ra += ha[i] * std::abs(dot(axA[i], axis));
        rb += hb[i] * std::abs(dot(axB[i], axis));
    }
    double overlap = ra + rb - std::abs(dist);
    if (overlap < 0.0) return false;
    if (overlap < bestPen) {
        bestPen = overlap;
        bestAxis = dist >= 0 ? axis : -axis;
    }
    return true;
}

inline bool pointInBox(const V& point, const std::array<V, 3>& axes, const double half[3], const V& center) {
    V r = point - center;
    const double eps = 1e-4;
    return std::abs(dot(axes[0], r)) <= half[0] + eps &&
           std::abs(dot(axes[1], r)) <= half[1] + eps &&
           std::abs(dot(axes[2], r)) <= half[2] + eps;
}

inline std::vector<Contact> boxBox(const Body& a, const Body& b) {
    std::array<V, 3> axA{a.boxAxes(0), a.boxAxes(1), a.boxAxes(2)};
    std::array<V, 3> axB{b.boxAxes(0), b.boxAxes(1), b.boxAxes(2)};
    double ha[3] = {a.half[0], a.half[1], a.half[2]};
    double hb[3] = {b.half[0], b.half[1], b.half[2]};
    V d = b.pos - a.pos;
    double bestPen = 1e300;
    V bestAxis{0, 1, 0};
    for (int i = 0; i < 3; i++) if (!evalSatAxis(axA[i], d, axA, axB, ha, hb, bestPen, bestAxis)) return {};
    for (int i = 0; i < 3; i++) if (!evalSatAxis(axB[i], d, axA, axB, ha, hb, bestPen, bestAxis)) return {};
    for (int i = 0; i < 3; i++)
        for (int j = 0; j < 3; j++) {
            V cr = cross(axA[i], axB[j]);
            double ln = vlen(cr);
            if (ln > 1e-6) {
                if (!evalSatAxis(cr * (1.0 / ln), d, axA, axB, ha, hb, bestPen, bestAxis)) return {};
            }
        }
    double pen = bestPen;
    V n = bestAxis;
    auto ca = boxCorners(a);
    auto cb = boxCorners(b);
    std::vector<Contact> contacts;
    for (int i = 0; i < 8; i++)
        if (pointInBox(ca[i], axB, hb, b.pos)) contacts.push_back({ca[i], n, pen, 100 + i});
    for (int i = 0; i < 8; i++)
        if (pointInBox(cb[i], axA, ha, a.pos)) contacts.push_back({cb[i], n, pen, 200 + i});

    if (contacts.size() < 2) {
        // interior edge-edge closest points (only when vertices found < 2)
        auto makeEdges = [](const std::array<V, 8>& corners) {
            std::vector<std::pair<V, V>> edges;
            for (int i = 0; i < 8; i++)
                for (int bit : {4, 2, 1}) {
                    int j = i ^ bit;
                    if (j > i) edges.push_back({corners[i], corners[j]});
                }
            return edges;
        };
        auto ea = makeEdges(ca);
        auto eb = makeEdges(cb);
        struct ED { V p, q, mid; double halfLen; };
        auto edgeData = [](const std::vector<std::pair<V, V>>& edges) {
            std::vector<ED> out;
            for (auto& e : edges) {
                V mid = (e.first + e.second) * 0.5;
                out.push_back({e.first, e.second, mid, vlen(e.second - e.first) * 0.5});
            }
            return out;
        };
        auto eaD = edgeData(ea);
        auto ebD = edgeData(eb);
        double touch2 = std::max(1e-8, (pen * 0.5) * (pen * 0.5));
        for (auto& ea1 : eaD)
            for (auto& eb1 : ebD) {
                double reach = ea1.halfLen + eb1.halfLen + 0.02;
                if (len2(ea1.mid - eb1.mid) > reach * reach) continue;
                V c1, c2;
                double t1, t2;
                segmentClosest(ea1.p, ea1.q, eb1.p, eb1.q, c1, c2, t1, t2);
                if (t1 > 0.05 && t1 < 0.95 && t2 > 0.05 && t2 < 0.95 && len2(c1 - c2) < touch2)
                    contacts.push_back({(c1 + c2) * 0.5, n, pen, 300});
            }
    }
    double tol = std::max(0.04, pen * 2.0);
    contacts = dedupContacts(std::move(contacts), tol);
    if (!contacts.empty()) return contacts;
    // fallback: support points toward each other
    auto support = [](const std::array<V, 8>& corners, const V& dir) {
        V best = corners[0];
        double bd = dot(best, dir);
        for (auto& c : corners) {
            double dv = dot(c, dir);
            if (dv > bd) { bd = dv; best = c; }
        }
        return best;
    };
    V pa = support(ca, n);
    V pb = support(cb, -n);
    return {{(pa + pb) * 0.5, n, pen, 0}};
}

inline std::vector<Contact> collidePair(const Body& a, const Body& b) {
    int ka = a.kind, kb = b.kind;
    if (ka == kb && ka == 0) return sphereSphere(a, b);
    if (ka == kb && ka == 1) return boxBox(a, b);
    if (ka == kb && ka == 2) return capsuleCapsule(a, b);
    if ((ka == 0 && kb == 1) || (ka == 1 && kb == 0)) {
        if (ka == 0) return sphereBox(a, b);
        auto cs = sphereBox(b, a);
        flipContacts(cs);
        return cs;
    }
    if ((ka == 2 && kb == 0) || (ka == 0 && kb == 2)) {
        if (ka == 2) return capsuleSphere(a, b);
        auto cs = capsuleSphere(b, a);
        flipContacts(cs);
        return cs;
    }
    if ((ka == 2 && kb == 1) || (ka == 1 && kb == 2)) {
        if (ka == 2) return capsuleBox(a, b);
        auto cs = capsuleBox(b, a);
        flipContacts(cs);
        return cs;
    }
    return {};
}

inline std::vector<Contact> collideGround(const Body& body) {
    const V DOWN{0, -1, 0};
    if (body.kind == 0) {
        double r = body.radius;
        if (body.pos.y - r >= 0.0) return {};
        return {{{body.pos.x, 0, body.pos.z}, DOWN, r - body.pos.y, 0}};
    }
    if (body.kind == 1) {
        std::vector<Contact> out;
        auto corners = boxCorners(body);
        for (int i = 0; i < 8; i++)
            if (corners[i].y < 0.0)
                out.push_back({{corners[i].x, 0, corners[i].z}, DOWN, -corners[i].y, 400 + i});
        return out;
    }
    V p1, p2;
    capsuleEndpoints(body, p1, p2);
    V mid = (p1 + p2) * 0.5;
    double r = body.radius;
    std::vector<Contact> out;
    V centers[3] = {p1, mid, p2};
    for (int i = 0; i < 3; i++)
        if (centers[i].y - r < 0.0)
            out.push_back({{centers[i].x, 0, centers[i].z}, DOWN, r - centers[i].y, 500 + i});
    return dedupContacts(std::move(out), 1e-3);
}

// --------------------------------------------------------------------- engine
struct Settings {
    V gravity{0, -9.81, 0};
    V wind{0, 0, 0};
    double mediumDensity = 1.225;
    double angularDrag = 0.12;
    double groundFriction = 0.55;
    double groundRestitution = 0.18;
    int iterations = 8;
    bool sleepEnabled = true;
};

struct Spring {
    int a = -1, b = -1;
    double rest = 1, stiffness = 30, damping = 0.8;
    bool enabled = true;
};

struct Prepared {
    int ia = -1, ib = -1;  // ib == -1 => ground
    V point, normal, t1, t2, ra, rb;
    double massN = 0, massT1 = 0, massT2 = 0;
    double friction = 0, bias = 0, invMassSum = 0;
    double accN = 0, accT1 = 0, accT2 = 0;
    long long key = 0;
};

class Engine {
public:
    // bodies: flat float32 stride 30 (see header), ids: int32 per body,
    // springs: flat float32 stride 6, settings: flat float32 (12+).
    // frame_dt is already time-scaled by the caller.
    // Returns (contact_count, sim_time, step_count).
    py::tuple step_frame(py::buffer bodiesBuf, py::buffer idsBuf,
                         py::buffer springsBuf, py::buffer settingsBuf,
                         double frame_dt) {
        auto binfo = bodiesBuf.request();
        auto iinfo = idsBuf.request();
        auto sinfo = springsBuf.request();
        auto setinfo = settingsBuf.request();
        if (binfo.itemsize != 4 || iinfo.itemsize != 4 || sinfo.itemsize != 4 || setinfo.itemsize != 4)
            throw py::value_error("expected float32/int32 buffers");
        float* bdata = static_cast<float*>(binfo.ptr);
        const int* ids = static_cast<const int*>(iinfo.ptr);
        const float* sdata = static_cast<const float*>(sinfo.ptr);
        const float* setdata = static_cast<const float*>(setinfo.ptr);
        const int n = static_cast<int>(binfo.shape[0]);  // flat length
        const int nBodies = n / 30;

        Settings cfg;
        cfg.gravity = {setdata[0], setdata[1], setdata[2]};
        cfg.wind = {setdata[3], setdata[4], setdata[5]};
        cfg.mediumDensity = setdata[6];
        cfg.angularDrag = setdata[7];
        cfg.groundFriction = setdata[8];
        cfg.groundRestitution = setdata[9];
        cfg.iterations = static_cast<int>(setdata[10]);
        cfg.sleepEnabled = setdata[11] > 0.5f;

        std::vector<Body> bodies(nBodies);
        for (int i = 0; i < nBodies; i++) {
            const float* r = bdata + i * 30;
            Body& b = bodies[i];
            b.pos = {r[0], r[1], r[2]};
            b.vel = {r[3], r[4], r[5]};
            b.quat = {r[6], r[7], r[8], r[9]};
            b.ang = {r[10], r[11], r[12]};
            b.invMass = r[13];
            b.invInertia[0] = r[14]; b.invInertia[1] = r[15]; b.invInertia[2] = r[16];
            b.friction = r[17]; b.restitution = r[18]; b.density = r[19];
            b.isStatic = r[20] > 0.5f;
            b.asleep = r[21] > 0.5f;
            b.sleepTimer = r[22];
            b.kind = static_cast<int>(r[23]);
            b.radius = r[24];
            b.half[0] = r[25]; b.half[1] = r[26]; b.half[2] = r[27];
            b.halfHeight = r[28];
            b.mass = r[29];
            b.id = ids[i];
            b.refreshRotation();
        }

        std::vector<Spring> springs;
        const int nSprings = static_cast<int>(sinfo.shape[0]) / 6;
        for (int i = 0; i < nSprings; i++) {
            const float* r = sdata + i * 6;
            springs.push_back({static_cast<int>(r[0]), static_cast<int>(r[1]), r[2], r[3], r[4], r[5] > 0.5f});
        }

        accumulator_ += frame_dt;
        int steps = 0;
        constexpr double DT = 1.0 / 120.0;
        while (accumulator_ >= DT && steps < 10) {
            substep(bodies, springs, cfg, DT);
            accumulator_ -= DT;
            steps++;
        }
        if (steps >= 10) accumulator_ = 0.0;

        for (int i = 0; i < nBodies; i++) {
            float* r = bdata + i * 30;
            const Body& b = bodies[i];
            r[0] = (float)b.pos.x; r[1] = (float)b.pos.y; r[2] = (float)b.pos.z;
            r[3] = (float)b.vel.x; r[4] = (float)b.vel.y; r[5] = (float)b.vel.z;
            r[6] = (float)b.quat.x; r[7] = (float)b.quat.y; r[8] = (float)b.quat.z; r[9] = (float)b.quat.w;
            r[10] = (float)b.ang.x; r[11] = (float)b.ang.y; r[12] = (float)b.ang.z;
            r[21] = b.asleep ? 1.0f : 0.0f;
            r[22] = (float)b.sleepTimer;
        }
        return py::make_tuple(lastContacts_, simTime_, stepCount_);
    }

private:
    double accumulator_ = 0.0;
    double simTime_ = 0.0;
    long long stepCount_ = 0;
    int lastContacts_ = 0;
    std::unordered_map<long long, std::array<double, 3>> warm_;

    static long long warmKey(int idA, int idB, int feature) {
        long long a = (long long)(idA + 1), b = (long long)(idB + 1);
        return (a * 1000003LL + b) * 1024LL + (long long)feature;
    }

    static void applyImpulse(std::vector<Body>& bodies, const Prepared& pc, const V& impulse) {
        bodies[pc.ia].applyImpulseR(-impulse, pc.ra);
        if (pc.ib >= 0) bodies[pc.ib].applyImpulseR(impulse, pc.rb);
    }

    void substep(std::vector<Body>& bodies, const std::vector<Spring>& springs,
                 const Settings& cfg, double dt) {
        const int n = (int)bodies.size();
        // 1. forces -> velocity
        std::vector<V> springAccel(n);
        for (const auto& s : springs) {
            if (!s.enabled) continue;
            if (s.a < 0 || s.a >= n || s.b < 0 || s.b >= n) continue;
            Body& a = bodies[s.a];
            Body& b = bodies[s.b];
            V delta = b.pos - a.pos;
            double dist = vlen(delta);
            if (dist < 1e-9) continue;
            V dir = delta * (1.0 / dist);
            double relV = dot(b.vel - a.vel, dir);
            double forceMag = s.stiffness * (dist - s.rest) + s.damping * relV;
            V f = dir * forceMag;
            if (!a.isStatic) springAccel[s.a] += f * a.invMass;
            if (!b.isStatic) springAccel[s.b] += f * (-b.invMass);
        }
        for (int i = 0; i < n; i++) {
            Body& body = bodies[i];
            if (body.isStatic || body.asleep) continue;
            double rhoBody = std::max(body.density, 1.0);
            double buoy = 1.0 - cfg.mediumDensity / rhoBody;
            V accel = cfg.gravity * buoy;
            if (cfg.mediumDensity > 0.0) {
                V rel = body.vel - cfg.wind;
                double speed = vlen(rel);
                if (speed > 1e-9) {
                    double k = 0.5 * cfg.mediumDensity * body.dragCd() * body.frontalArea() /
                               std::max(body.mass, 1e-9);
                    accel += rel * (-k * speed);
                }
            }
            accel += springAccel[i];
            body.vel += accel * dt;
            if (cfg.angularDrag > 0.0) body.ang = body.ang * std::exp(-cfg.angularDrag * dt);
        }
        // 2. positions
        for (auto& body : bodies) {
            if (body.isStatic || body.asleep) continue;
            body.pos += body.vel * dt;
            if (len2(body.ang) > 1e-18) {
                body.quat = qIntegrate(body.quat, body.ang, dt);
                body.refreshRotation();
            }
        }
        // 3. broadphase (spatial hash for dynamics, brute vs statics)
        std::vector<std::array<double, 6>> boxes(n);
        for (int i = 0; i < n; i++) boxes[i] = bodies[i].aabb();
        auto overlaps = [&](int i, int j) {
            const auto& A = boxes[i];
            const auto& B = boxes[j];
            return A[0] <= B[3] && B[0] <= A[3] && A[1] <= B[4] && B[1] <= A[4] && A[2] <= B[5] && B[2] <= A[5];
        };
        struct Raw { int ia, ib; std::vector<Contact> contacts; };
        std::vector<Raw> raw;
        {
            std::vector<int> dynIdx, statIdx;
            for (int i = 0; i < n; i++) (bodies[i].isStatic ? statIdx : dynIdx).push_back(i);
            std::unordered_set<long long> pairKeys;
            if (!dynIdx.empty()) {
                double maxR = 0;
                for (int i : dynIdx) maxR = std::max(maxR, bodies[i].boundingRadius());
                double cell = clampd(2.0 * maxR, 1.0, 4.0);
                std::unordered_map<long long, std::vector<int>> grid;
                grid.reserve(dynIdx.size() * 4);
                for (int i : dynIdx) {
                    const auto& bb = boxes[i];
                    long long c0x = (long long)std::floor(bb[0] / cell), c0y = (long long)std::floor(bb[1] / cell), c0z = (long long)std::floor(bb[2] / cell);
                    long long c1x = (long long)std::floor(bb[3] / cell), c1y = (long long)std::floor(bb[4] / cell), c1z = (long long)std::floor(bb[5] / cell);
                    double count = double(c1x - c0x + 1) * double(c1y - c0y + 1) * double(c1z - c0z + 1);
                    if (count > 512) continue;
                    for (long long cx = c0x; cx <= c1x; cx++)
                        for (long long cy = c0y; cy <= c1y; cy++)
                            for (long long cz = c0z; cz <= c1z; cz++) {
                                long long kx = clampd((double)cx, -2048, 2047) + 2048;
                                long long ky = clampd((double)cy, -2048, 2047) + 2048;
                                long long kz = clampd((double)cz, -2048, 2047);
                                long long key = (kx << 42) | (ky << 21) | (unsigned long long)kz;
                                grid[key].push_back(i);
                            }
                }
                for (auto& kv : grid) {
                    auto& idsCell = kv.second;
                    for (size_t a = 0; a < idsCell.size(); a++)
                        for (size_t b = a + 1; b < idsCell.size(); b++) {
                            long long pk = ((long long)idsCell[a] << 32) | (unsigned int)idsCell[b];
                            pairKeys.insert(pk);
                        }
                }
            }
            for (long long pk : pairKeys) {
                int i = (int)(pk >> 32), j = (int)(pk & 0xffffffffLL);
                if (bodies[i].asleep && bodies[j].asleep) continue;
                if (!overlaps(i, j)) continue;
                auto cs = collidePair(bodies[i], bodies[j]);
                if (!cs.empty()) raw.push_back({i, j, std::move(cs)});
            }
            for (int d : dynIdx)
                for (int s : statIdx) {
                    if (bodies[d].asleep && bodies[s].asleep) continue;
                    if (!overlaps(d, s)) continue;
                    int ia = bodies[d].id < bodies[s].id ? d : s;
                    int ib = bodies[d].id < bodies[s].id ? s : d;
                    auto cs = collidePair(bodies[ia], bodies[ib]);
                    if (!cs.empty()) raw.push_back({ia, ib, std::move(cs)});
                }
        }
        for (int i = 0; i < n; i++) {
            if (bodies[i].isStatic || bodies[i].asleep) continue;
            auto cs = collideGround(bodies[i]);
            if (!cs.empty()) raw.push_back({i, -1, std::move(cs)});
        }
        // wake sleepers hit hard
        for (auto& r : raw) {
            if (r.ib < 0) continue;
            Body& a = bodies[r.ia];
            Body& b = bodies[r.ib];
            if (a.isStatic || b.isStatic) continue;
            if (!a.asleep && !b.asleep) continue;
            for (auto& c : r.contacts) {
                V rel = b.velocityAtPoint(c.point) - a.velocityAtPoint(c.point);
                if (dot(rel, c.normal) < -1.0) {
                    if (a.asleep) a.wake();
                    if (b.asleep) b.wake();
                    break;
                }
            }
        }
        // 4+5. prepare + solve
        std::vector<Prepared> pre;
        pre.reserve(raw.size() * 2);
        std::vector<int> contactCount(n, 0);
        Body groundDummy;
        groundDummy.isStatic = true;
        groundDummy.invMass = 0;
        groundDummy.pos = {0, -0.5, 0};
        groundDummy.id = -1;
        for (auto& r : raw) {
            const Body& a = bodies[r.ia];
            const Body& b = r.ib >= 0 ? bodies[r.ib] : groundDummy;
            int idA = a.id, idB = r.ib >= 0 ? b.id : -1;
            for (auto& c : r.contacts) {
                auto pr = prepare(bodies, r.ia, r.ib, a, b, c, cfg, dt, idA, idB);
                if (!pr.ok) continue;
                pre.push_back(pr.pc);
                contactCount[r.ia]++;
                if (r.ib >= 0) contactCount[r.ib]++;
            }
        }
        solve(pre, bodies, cfg.iterations);
        std::unordered_map<long long, std::array<double, 3>> newWarm;
        newWarm.reserve(pre.size() * 2);
        for (auto& pc : pre) newWarm[pc.key] = {pc.accN, pc.accT1, pc.accT2};
        warm_ = std::move(newWarm);
        lastContacts_ = (int)pre.size();
        // 6. sleep
        if (cfg.sleepEnabled) {
            for (int i = 0; i < n; i++) {
                Body& body = bodies[i];
                if (body.isStatic || body.asleep) continue;
                bool slow = len2(body.vel) < 0.12 * 0.12 && len2(body.ang) < 0.25 * 0.25;
                bool inContact = contactCount[i] > 0;
                if (slow && inContact) {
                    body.sleepTimer += dt;
                    if (body.sleepTimer >= 0.6) {
                        body.asleep = true;
                        body.vel = {0, 0, 0};
                        body.ang = {0, 0, 0};
                        body.sleepTimer = 0.0;
                    }
                } else {
                    body.sleepTimer = 0.0;
                }
            }
        }
        simTime_ += dt;
        stepCount_++;
    }

    // returns prepared contact or nullopt-ish via bool + out param pattern:
    struct PrepResult { bool ok = false; Prepared pc; };
    PrepResult prepare(std::vector<Body>& bodies, int ia, int ib,
                       const Body& a, const Body& b, const Contact& c,
                       const Settings& cfg, double dt, int idA, int idB) {
        PrepResult res;
        V n = c.normal;
        V chosen = std::abs(n.x) < 0.9 ? V{1, 0, 0} : V{0, 1, 0};
        V t1 = vnorm(cross(n, chosen));
        V t2 = cross(n, t1);
        V ra = c.point - a.pos;
        V rb = c.point - b.pos;
        auto effMass = [&](const V& dir) -> double {
            double denom = 0.0;
            const Body* pair[2] = {&a, &b};
            V rs[2] = {ra, rb};
            for (int k = 0; k < 2; k++) {
                const Body& body = *pair[k];
                if (body.isStatic || body.asleep) continue;
                V ang = body.invInertiaApply(cross(rs[k], dir));
                denom += body.invMass + dot(dir, cross(ang, rs[k]));
            }
            return denom > 1e-12 ? 1.0 / denom : 0.0;
        };
        double massN = effMass(n);
        if (massN <= 0.0) return res;
        double friction, restitution;
        if (ib < 0) {
            friction = std::sqrt(std::max(a.friction, 0.0) * std::max(cfg.groundFriction, 0.0));
            restitution = std::max(a.restitution, cfg.groundRestitution);
        } else {
            friction = std::sqrt(std::max(a.friction, 0.0) * std::max(b.friction, 0.0));
            restitution = std::max(a.restitution, b.restitution);
        }
        V rel = b.velocityAtR(rb) - a.velocityAtR(ra);
        double vn0 = dot(rel, n);
        constexpr double SLOP = 0.004, BAUMGARTE = 0.22, MAXBIAS = 4.0, REST_THRESH = 1.0;
        double baum = (BAUMGARTE / dt) * std::max(0.0, c.pen - SLOP);
        double restTarget = vn0 < -REST_THRESH ? -restitution * vn0 : 0.0;
        double bias = std::min(std::max(baum, restTarget), MAXBIAS);
        double invSum = (a.isStatic || a.asleep ? 0.0 : a.invMass) +
                        (b.isStatic || b.asleep ? 0.0 : b.invMass);
        Prepared pc;
        pc.ia = ia; pc.ib = ib; pc.point = c.point; pc.normal = n;
        pc.t1 = t1; pc.t2 = t2; pc.ra = ra; pc.rb = rb;
        pc.massN = massN; pc.massT1 = effMass(t1); pc.massT2 = effMass(t2);
        pc.friction = friction; pc.bias = bias; pc.invMassSum = invSum;
        pc.key = warmKey(idA, idB, c.feature);
        auto it = warm_.find(pc.key);
        if (it != warm_.end()) {
            pc.accN = it->second[0]; pc.accT1 = it->second[1]; pc.accT2 = it->second[2];
            applyImpulse(bodies, pc, n * pc.accN + t1 * pc.accT1 + t2 * pc.accT2);
        }
        res.ok = true;
        res.pc = pc;
        return res;
    }

    void solve(std::vector<Prepared>& contacts, std::vector<Body>& bodies, int cfgIterations) {
        int iterations = std::max(1, cfgIterations);
        if ((int)contacts.size() >= 40) iterations = std::min(iterations, 6);
        // Ground partner (ib < 0) has zero velocity by definition.
        auto relVel = [&](const Prepared& pc) -> V {
            V vb = pc.ib >= 0 ? bodies[pc.ib].velocityAtR(pc.rb) : V{0, 0, 0};
            return vb - bodies[pc.ia].velocityAtR(pc.ra);
        };
        for (int iter = 0; iter < iterations; iter++) {
            double maxVelDelta = 0.0;
            for (auto& pc : contacts) {
                V rel = relVel(pc);
                V n = pc.normal;
                double vn = dot(rel, n);
                double lam = pc.massN * (pc.bias - vn);
                double newAcc = std::max(0.0, pc.accN + lam);
                double delta = newAcc - pc.accN;
                pc.accN = newAcc;
                if (delta != 0.0) {
                    applyImpulse(bodies, pc, n * delta);
                    maxVelDelta = std::max(maxVelDelta, std::abs(delta * pc.invMassSum));
                }
                double maxF = pc.friction * pc.accN;
                if (maxF > 0.0 && pc.massT1 > 0.0) {
                    rel = relVel(pc);
                    struct Tang { V dir; double mass; bool isT1; };
                    Tang tangs[2] = {{pc.t1, pc.massT1, true}, {pc.t2, pc.massT2, false}};
                    for (int ti = 0; ti < 2; ti++) {
                        auto& tg = tangs[ti];
                        if (tg.mass <= 0.0) continue;
                        double accT = tg.isT1 ? pc.accT1 : pc.accT2;
                        double vt = dot(rel, tg.dir);
                        double lamT = tg.mass * (-vt);
                        double newT = clampd(accT + lamT, -maxF, maxF);
                        double dT = newT - accT;
                        if (dT != 0.0) {
                            if (tg.isT1) pc.accT1 = newT; else pc.accT2 = newT;
                            applyImpulse(bodies, pc, tg.dir * dT);
                            maxVelDelta = std::max(maxVelDelta, std::abs(dT * pc.invMassSum));
                            if (ti == 0) rel = relVel(pc);
                        }
                    }
                    double mag = std::hypot(pc.accT1, pc.accT2);
                    if (mag > maxF && mag > 1e-12) {
                        double s = maxF / mag;
                        pc.accT1 *= s; pc.accT2 *= s;
                    }
                }
            }
            if (maxVelDelta < 1e-3) break;
        }
    }
};

PYBIND11_MODULE(fastphysics, m) {
    m.doc() = "C++ physics core for Physics Sandbox V2 (broadphase, contacts, solver, sleep).";
    py::class_<Engine>(m, "Engine")
        .def(py::init<>())
        .def("step_frame", &Engine::step_frame,
             py::arg("bodies"), py::arg("ids"), py::arg("springs"), py::arg("settings"), py::arg("frame_dt"));
}

