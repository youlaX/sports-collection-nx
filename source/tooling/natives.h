// Hand-written versions of the guest functions Resort's game thread spends most time in (natives.py hooks them
// in). Each gives the translation's exact results: the same float operations in the same order, the same stores.
// natives.py keeps the translation behind each one: a native that returns false (a case it leaves alone) runs it.
#pragma once
#include <cmath>
#include <cstdint>
#include <cstring>
#include "ppc_runtime.h"
#include "memory.h"

#ifdef WSR_NATIVE_VERIFY
#include "natives_verify.h"
#define WSR_WROTE(A, N) wsr_nv::wrote(A, N)
#else
#define WSR_WROTE(A, N) ((void)0)
#endif

namespace wsr_native {
namespace M = MemoryInline;
struct V3 { float x, y, z; };
using F4 = float __attribute__((vector_size(16)));
using I4 = int32_t __attribute__((vector_size(16)));

static inline __attribute__((always_inline)) uint32_t R32(uint32_t a) { return M::FlatRead32(a); }
static inline __attribute__((always_inline)) uint32_t R16(uint32_t a) { return M::FlatRead16(a); }
static inline __attribute__((always_inline)) float RF(uint32_t a) { return M::FlatReadFloat32(a); }
static inline __attribute__((always_inline)) V3 RV(uint32_t a) { return {RF(a), RF(a + 4), RF(a + 8)}; }
static inline __attribute__((always_inline)) void W32(uint32_t a, uint32_t v) { WSR_WROTE(a, 4); M::FlatWriteRam32(a, v); }
static inline __attribute__((always_inline)) void W16(uint32_t a, uint32_t v) { WSR_WROTE(a, 2); M::FlatWriteRam16(a, static_cast<uint16_t>(v)); }
static inline __attribute__((always_inline)) void W8(uint32_t a, uint32_t v) { WSR_WROTE(a, 1); M::FlatWriteRam8(a, static_cast<uint8_t>(v)); }
static inline __attribute__((always_inline)) void WF(uint32_t a, float v) { W32(a, __builtin_bit_cast(uint32_t, v)); }
static inline __attribute__((always_inline)) void WV(uint32_t a, V3 v) { WF(a, v.x); WF(a + 4, v.y); WF(a + 8, v.z); }
static inline __attribute__((always_inline)) void CopyV(uint32_t to, uint32_t from) {
    const uint32_t x = R32(from), y = R32(from + 4), z = R32(from + 8);
    W32(to, x); W32(to + 4, y); W32(to + 8, z);
}
static inline __attribute__((always_inline)) void Fetch(uint32_t a) { __builtin_prefetch(MKW_FLAT_GUEST_BASE + a); }
static inline __attribute__((always_inline)) float fma3(float a, float c, float b) { return __builtin_fmaf(a, c, b); }

// 8013B9F0: one Newton step on the console's square root estimate.
static inline float RSqrt(uint32_t r2, float x) {
    double e = 0, sq, r;
    PpcFrsqrteStateInline(e, x);
    PpcFmulsStateInline(sq, e, e);
    PpcFmulsStateInline(r, e, RF(r2 - 28164));
    PpcFnmsubsSinglesInline(sq, sq, x, RF(r2 - 28160));
    PpcFmulsStateInline(r, sq, r);
    return static_cast<float>(r);
}

// 803479B8: does a sphere touch this collision prism, and how deep.
// r3 {data, prism, position @8}, r4 centre, f1 radius; r5 receives {normal, depth, attribute}.
static inline __attribute__((always_inline)) bool SphereOnPrism(uint32_t r2, uint32_t normals, uint32_t prism, V3 c, V3 o,
                                                                float radius, uint32_t out) {
    const float px = c.x - o.x, py = c.y - o.y, pz = c.z - o.z;
    const float zero = RF(r2 - 10556);
    const uint32_t a1 = normals + R16(prism + 8) * 12;
    const V3 n1 = RV(a1);
    const float d1 = fma3(pz, n1.z, fma3(px, n1.x, py * n1.y));
    if (d1 >= radius) return false;
    const V3 n2 = RV(normals + R16(prism + 10) * 12);
    const float d2 = fma3(pz, n2.z, fma3(px, n2.x, py * n2.y));
    if (d2 >= radius) return false;
    const V3 n3 = RV(normals + R16(prism + 12) * 12);
    const float d3 = fma3(pz, n3.z, fma3(px, n3.x, py * n3.y)) - RF(prism);
    if (d3 >= radius) return false;
    const uint32_t face = normals + R16(prism + 6) * 12;
    const V3 nf = RV(face);
    const float height = fma3(pz, nf.z, fma3(px, nf.x, py * nf.y));
    float depth = radius - height;
    if (depth < zero || height < zero) { WF(out + 12, depth); return false; }

    // The two edges the centre is furthest outside of.
    float most, next;
    V3 m, s;
    if (d1 > d2) {
        if (d1 > d3) { most = d1; m = n1; if (d2 > d3) { next = d2; s = n2; } else { next = d3; s = n3; } }
        else { most = d3; m = n3; next = d1; s = n1; }
    } else if (d1 > d3) { most = d2; m = n2; next = d1; s = n1; }
    else if (d2 > d3) { most = d2; m = n2; next = d3; s = n3; }
    else { most = d3; m = n3; next = d2; s = n2; }

    if (!(most <= zero)) {
        const float cosine = fma3(m.z, s.z, fma3(m.x, s.x, m.y * s.y));
        float rest;
        if (cosine * most > next) {  // beside one edge
            if (most > height) { WF(out + 12, depth); return false; }
            rest = fma3(radius, radius, -(most * most));
        } else {  // beside a corner
            const float det = fma3(cosine, cosine, -RF(r2 - 10552));
            if (det <= zero) { WF(out + 12, depth); return false; }
            const float t = fma3(cosine, next, -most) / det;
            const float u = -fma3(t, cosine, -next);
            const float x = m.x * t + s.x * u, y = m.y * t + s.y * u, z = m.z * t + s.z * u;
            const float square = fma3(z, z, fma3(x, x, y * y));
            const float length = square <= zero ? zero : square * RSqrt(r2, square);
            if (length > height || length >= radius) { WF(out + 12, depth); return false; }
            rest = fma3(radius, radius, -square);
        }
        const float half = rest <= zero ? zero : rest * RSqrt(r2, rest);
        depth = half - height;
        if (depth < zero) { WF(out + 12, depth); return false; }
    }
    WF(out + 12, depth);
    CopyV(out, face);
    W16(out + 16, R16(prism + 14));
    return true;
}
static inline bool f_803479B8(CpuContext* ctx) {
    const uint32_t self = ctx->gpr[3];
    ctx->gpr[3] = SphereOnPrism(ctx->gpr[2], R32(R32(self) + 4), R32(self + 4), RV(ctx->gpr[4]), RV(self + 8),
                                static_cast<float>(ctx->fpr[1].d), ctx->gpr[5]);
    return true;
}

// 80347600: the next prism of a collision cell's list, and its position.
static inline bool f_80347600(CpuContext* ctx) {
    const uint32_t self = ctx->gpr[3];
    uint32_t list = R32(self + 36);
    ctx->gpr[3] = 0;
    if (!list) return true;
    W32(self + 36, list += 2);
    const uint32_t index = R16(list);
    if (!index) return true;
    const uint32_t data = R32(self), prism = R32(data + 8) + (index << 4);
    // The caller tests this prism next and then asks for the one after it: have that one on its way.
    const uint32_t prisms = R32(data + 8);
    Fetch(prisms + (R16(list + 2) << 4));
    W32(self + 4, data);
    W32(self + 8, prism);
    const V3 v = RV(R32(data) + R16(prism + 4) * 12), base = RV(self + 24);
    WV(self + 12, {v.x + base.x, v.y + base.y, v.z + base.z});
    ctx->gpr[3] = self + 4;
    return true;
}

// The ball's step (8046C44C) asks for a prism, tests it and asks for the next until the list ends; nearly all of
// them miss, and nothing happens between the two calls then. Called when 80347600 has just given one (r3): goes on
// to the first that is hit, or to the end of the list, and leaves the iterator and r3 as the two calls would have.
// The game tests the one that is hit again itself.
static inline void SkipMisses(CpuContext* ctx, uint32_t centre, float radius, uint32_t out) {
    if (!ctx->gpr[3]) return;
    const uint32_t self = ctx->gpr[3] - 4, r2 = ctx->gpr[2], data = R32(self);
    const uint32_t points = R32(data), normals = R32(data + 4), prisms = R32(data + 8);
    const V3 c = RV(centre), base = RV(self + 24);
    uint32_t list = R32(self + 36), prism = R32(self + 8);
    V3 o = RV(self + 12);
    while (!SphereOnPrism(r2, normals, prism, c, o, radius, out)) {
        const uint32_t index = R16(list += 2);
        if (!index) { ctx->gpr[3] = 0; break; }
        prism = prisms + (index << 4);
        const V3 v = RV(points + R16(prism + 4) * 12);
        o = {v.x + base.x, v.y + base.y, v.z + base.z};
    }
    W32(self + 36, list);
    W32(self + 8, prism);
    WV(self + 12, o);
}

// 8034769C: the list of prisms near the point r4: down the octree to its cell.
static inline uint32_t Srw(uint32_t v, uint32_t by) { return by & 32 ? 0 : v >> (by & 31); }
static inline uint32_t Slw(uint32_t v, uint32_t by) { return by & 32 ? 0 : v << (by & 31); }
static inline bool f_8034769C(CpuContext* ctx) {
    const uint32_t self = ctx->gpr[3], data = R32(self);
    const V3 p = RV(ctx->gpr[4]), base = RV(self + 24), low = RV(data + 20);
    const float fx = (p.x - base.x) - low.x, fy = (p.y - base.y) - low.y, fz = (p.z - base.z) - low.z;
    const auto fits = [](float v) { return v > -2.0e9f && v < 2.0e9f; };
    if (!fits(fx) || !fits(fy) || !fits(fz)) return false;
    const uint32_t x = static_cast<uint32_t>(static_cast<int32_t>(fx)), y = static_cast<uint32_t>(static_cast<int32_t>(fy)),
                   z = static_cast<uint32_t>(static_cast<int32_t>(fz));
    W32(self + 36, 0);
    ctx->gpr[3] = 0;
    if ((x & R32(data + 32)) || (y & R32(data + 36)) || (z & R32(data + 40))) return true;
    uint32_t shift = R32(data + 44), node = R32(data + 12);
    uint32_t at = Slw(Srw(z, shift), R32(data + 52)) | Slw(Srw(y, shift), R32(data + 48)) | Srw(x, shift);
    uint32_t value;
    while (static_cast<int32_t>(value = R32(node + at * 4)) >= 0) {
        --shift;
        node += value;
        at = (Srw(z, shift) & 1) << 2 | (Srw(y, shift) & 1) << 1 | (Srw(x, shift) & 1);
    }
    W32(self + 36, node + (value & 0x7FFFFFFF));
    ctx->gpr[3] = 1;
    return true;
}

// 802ADBA8: weld a shadow mesh's vertices. For i from the last down, the nearest earlier vertex within the
// tolerance takes over everything that points at i (the original goes on comparing after that, with nothing
// left to change); then every vertex takes its replacement's place.
static inline bool f_802ADBA8(CpuContext* ctx) {
    constexpr uint32_t kMost = 2048;
    const uint32_t vertices = R32(ctx->gpr[3]), n = R16(ctx->gpr[3] + 4), table = ctx->gpr[4];
    if (n < 2) return true;
    if (n > kMost) return false;
    // Only the game thread runs this and nothing in here yields: static, as its stacks are small.
    alignas(16) static float xs[kMost + 4], ys[kMost + 4], zs[kMost + 4];
    static uint16_t to[kMost];
    for (uint32_t i = 0; i < n; ++i) {
        const V3 v = RV(vertices + i * 12);
        xs[i] = v.x; ys[i] = v.y; zs[i] = v.z; to[i] = static_cast<uint16_t>(i);
    }
    const float limit = RF(ctx->gpr[2] - 14264);
    const F4 limits = {limit, limit, limit, limit};
    for (uint32_t i = n - 1; i >= 1; --i) {
        const F4 x = {xs[i], xs[i], xs[i], xs[i]}, y = {ys[i], ys[i], ys[i], ys[i]}, z = {zs[i], zs[i], zs[i], zs[i]};
        int32_t found = -1;
        for (int32_t j = static_cast<int32_t>((i - 1) & ~3u); j >= 0; j -= 4) {
            F4 a, b, c;
            std::memcpy(&a, xs + j, 16); std::memcpy(&b, ys + j, 16); std::memcpy(&c, zs + j, 16);
            a -= x; b -= y; c -= z;
            const I4 near = (__builtin_elementwise_fma(c, c, a * a) + b * b) <= limits;
            if (__builtin_reduce_or(near) == 0) [[likely]] continue;
            for (int32_t k = 3; k >= 0; --k)
                if (near[k] && j + k < static_cast<int32_t>(i)) { found = j + k; break; }
            if (found >= 0) break;
        }
        if (found < 0) continue;
        for (uint32_t k = i; k < n; ++k) to[k] = to[k] == i ? static_cast<uint16_t>(found) : to[k];
    }
    for (uint32_t k = n; k-- > 0;) {
        W16(table + k * 2, to[k]);
        if (to[k] != k) CopyV(vertices + k * 12, vertices + to[k] * 12u);
    }
    return true;
}

// 802AD794: cut a polygon {9 vertices, count @108} by a plane {point, normal}; keeps the front part.
static inline bool f_802AD794(CpuContext* ctx) {
    const uint32_t plane = ctx->gpr[4], in = ctx->gpr[5], out = ctx->gpr[6];
    const int32_t count = static_cast<int32_t>(R32(in + 108));
    if (count < 3) { W32(out + 108, 0); return true; }
    if (count > 16 || (in < out + 112 && out < in + 112)) return false;
    const V3 p = RV(plane), normal = RV(plane + 12);
    const float zero = RF(ctx->gpr[2] - 14324);
    const auto dist = [&](V3 v) __attribute__((always_inline)) {
        const float x = v.x - p.x, y = v.y - p.y, z = v.z - p.z;
        return fma3(x, normal.x, y * normal.y) + z * normal.z;
    };
    uint32_t to = out;
    const auto cut = [&](V3 a, V3 b, float da, float db) __attribute__((always_inline)) {
        const float t = da / (da + db);
        WV(to, {fma3(b.x - a.x, t, a.x), fma3(b.y - a.y, t, a.y), fma3(b.z - a.z, t, a.z)});
        to += 12;
    };
    const V3 first = RV(in);
    const float firstDist = dist(first);
    V3 a = first;
    float da = firstDist;
    for (int32_t i = 1; i <= count; ++i) {
        const V3 b = i < count ? RV(in + static_cast<uint32_t>(i) * 12) : first;
        const float db = i < count ? dist(b) : firstDist;
        if (da >= zero) {
            WV(to, a); to += 12;
            if (db < zero) cut(a, b, da, -db);
        } else if (db >= zero) {
            cut(a, b, -da, db);
        }
        a = b; da = db;
    }
    W32(out + 108, (to - out) / 12);
    return true;
}

// 802A962C: is a box {r4 low, r5 high} outside the view volume r3 (its bounds @144, six planes @168)?
static inline __attribute__((always_inline)) bool BoxOutside(uint32_t view, uint32_t low, uint32_t high, float zero) {
    const V3 lo = RV(low), hi = RV(high);
    if (lo.x > RF(view + 156) || RF(view + 144) > hi.x || lo.y > RF(view + 160) || RF(view + 148) > hi.y ||
        lo.z > RF(view + 164) || RF(view + 152) > hi.z) return true;
    for (uint32_t plane = view + 168; plane != view + 264; plane += 16) {
        const float a = RF(plane), b = RF(plane + 4), c = RF(plane + 8);
        const float x = a >= 0.0f ? lo.x : hi.x, y = b >= 0.0f ? lo.y : hi.y, z = c >= 0.0f ? lo.z : hi.z;
        if (RF(plane + 12) + (fma3(a, x, b * y) + c * z) > zero) return true;
    }
    return false;
}
static inline bool f_802A962C(CpuContext* ctx) {
    ctx->gpr[3] = BoxOutside(ctx->gpr[3], ctx->gpr[4], ctx->gpr[5], RF(ctx->gpr[2] - 14416));
    return true;
}

// 802A7E80: mark which of a model's shapes camera r5 sees: r3 model, r4 view volume.
static inline bool f_802A7E80(CpuContext* ctx) {
    const uint32_t self = ctx->gpr[3], view = ctx->gpr[4], shift = ctx->gpr[5] & 63;
    const uint32_t bit = shift < 32 ? 1u << shift : 0;
    const uint32_t flags = R32(self + 8), count = R16(self + 4);
    if (!count) { ctx->gpr[3] = 0; return true; }
    const float zero = RF(ctx->gpr[2] - 14416);
    const uint32_t res = R32(R32(self) + 52), shapes = R32(self + 12);
    const V3 rx = RV(view), ry = RV(view + 16), rz = RV(view + 32);
    const float tx = RF(view + 12), ty = RF(view + 28), tz = RF(view + 44), nearest = RF(view + 96);
    V3 sides[4];
    for (uint32_t k = 0; k < 4; ++k) sides[k] = RV(view + 264 + k * 12);
    for (uint32_t i = 0; i < count; ++i) {
        if (i + 6 < count) Fetch(R32(shapes + (i + 6) * 4));  // each shape's state word is somewhere else
        const uint32_t flag = M::FlatRead8(flags + i);
        bool out;
        if (flag & 0x40) {
            const uint32_t ball = R32(R32(res + 16) + 16) + i * 16;
            const float radius = RF(ball), x = RF(ball + 4), y = RF(ball + 8), z = RF(ball + 12);
            const float vz = tz + fma3(rz.z, z, fma3(rz.x, x, rz.y * y));
            out = -vz + radius < nearest;
            if (!out) {
                const float vy = ty + fma3(ry.z, z, fma3(ry.x, x, ry.y * y));
                const float vx = tx + fma3(rx.z, z, fma3(rx.x, x, rx.y * y));
                for (const V3& s : sides)
                    if (fma3(vz, s.z, fma3(vx, s.x, vy * s.y)) > radius) { out = true; break; }
            }
        } else {
            const uint32_t box = R32(R32(res + 12) + 24) + i * 24;
            out = BoxOutside(view, box, box + 12, zero);
        }
        const uint32_t shape = R32(shapes + i * 4), state = R32(shape);
        W32(shape, out ? state | 2 : state & ~2u);
        W8(flags + i, out ? flag & ~bit : flag | bit);
    }
    ctx->gpr[3] = count;
    return true;
}

// 8047036C: a recorded path's position and time at a fraction f1 of its length.
static inline bool f_8047036C(CpuContext* ctx) {
    const uint32_t self = ctx->gpr[3], tail = self + 0x10000;
    if (R32(tail + 20872) == self + 8) { ctx->gpr[3] = 0; return true; }
    const uint32_t begin = R32(tail + 20888), end = R32(tail + 20884);
    int32_t n = static_cast<int32_t>(end - begin) / 36;
    if (n < 0) n = 0;
    const float at = static_cast<float>(n) * static_cast<float>(ctx->fpr[1].d);
    if (!(at > -2.0e9f && at < 2.0e9f)) return false;
    const int32_t whole = static_cast<int32_t>(at);
    const float part = at - static_cast<float>(whole);
    const uint32_t from = begin + static_cast<uint32_t>(whole) * 36;
    const uint32_t to = from + 36 > end ? end : from + 36;
    const V3 a = RV(from), b = RV(to);
    WV(ctx->gpr[4], {a.x + (b.x - a.x) * part, a.y + (b.y - a.y) * part, a.z + (b.z - a.z) * part});
    const int32_t ta = static_cast<int32_t>(R32(from + 24)), tb = static_cast<int32_t>(R32(to + 24));
    WF(ctx->gpr[5], fma3(part, static_cast<float>(static_cast<int32_t>(static_cast<uint32_t>(tb) - static_cast<uint32_t>(ta))),
                         static_cast<float>(ta)));
    ctx->gpr[3] = 1;
    return true;
}

// 80463888: the ball's path (r4) at 32 moments, latest last, as the player r3 sees it: {x, 0, z, time} @652 and down.
// A swing being planned asks for it at every step it looks ahead.
static inline bool f_80463888(CpuContext* ctx) {
    const uint32_t self = ctx->gpr[3], r2 = ctx->gpr[2], path = R32(ctx->gpr[4] + 248), tail = path + 0x10000;
    if (R32(tail + 20872) == path + 8) return true;
    const uint32_t begin = R32(tail + 20888), end = R32(tail + 20884);
    int32_t n = static_cast<int32_t>(end - begin) / 36;
    if (n < 0) n = 0;
    const float count = static_cast<float>(n), whole = RF(r2 + 3832), level = RF(r2 + 3760);
    const bool turned = R32(R32(self + 8) + 40) != 0;
    uint32_t to = self + 652;
    for (int32_t k = 0; k < 32; ++k, to -= 16) {
        const float at = count * (static_cast<float>(k) / whole);
        if (!(at > -2.0e9f && at < 2.0e9f)) return false;
        const int32_t first = static_cast<int32_t>(at);
        const float part = at - static_cast<float>(first);
        const uint32_t a = begin + static_cast<uint32_t>(first) * 36, b = a + 36 > end ? end : a + 36;
        const float ax = RF(a), az = RF(a + 8);
        const float x = ax + (RF(b) - ax) * part, z = az + (RF(b + 8) - az) * part;
        const uint32_t ta = R32(a + 24), tb = R32(b + 24);
        WF(to, turned ? -x : x);
        WF(to + 4, level);
        WF(to + 8, turned ? -z : z);
        WF(to + 12, fma3(part, static_cast<float>(static_cast<int32_t>(tb - ta)), static_cast<float>(static_cast<int32_t>(ta))));
    }
    return true;
}
// ---- Shared maths of the next eight. RD: the game's own double constants, read where it reads them.
static inline __attribute__((always_inline)) double RD(uint32_t a) { return M::FlatReadFloat64(a); }
static inline __attribute__((always_inline)) uint32_t HighWord(double x) { return static_cast<uint32_t>(__builtin_bit_cast(uint64_t, x) >> 32); }

// One Newton step on the square root estimate, with the constants the caller's module uses.
static inline float RSqrtWith(float x, float half, float three) {
    double e = 0, sq, r;
    PpcFrsqrteStateInline(e, x);
    PpcFmulsStateInline(sq, e, e);
    PpcFmulsStateInline(r, e, half);
    PpcFnmsubsSinglesInline(sq, sq, x, three);
    PpcFmulsStateInline(r, sq, r);
    return static_cast<float>(r);
}
static inline V3 Cross(V3 a, V3 b) {  // 80045AD0
    return {fma3(a.y, b.z, -(b.y * a.z)), -fma3(a.x, b.z, -(b.x * a.z)), -fma3(a.y, b.x, -(b.y * a.x))};
}

// The C library's kernels (sums and products of doubles, none fused).
static inline double KernelSin(uint32_t r2, double x) {  // 800161C8 without a tail
    if ((HighWord(x) & 0x7FFFFFFF) < 0x3E400000) return x;
    const double z = x * x, v = z * x;
    const double r = RD(r2 - 31608) + z * (RD(r2 - 31600) + z * (RD(r2 - 31592) + z * (RD(r2 - 31584) + RD(r2 - 31576) * z)));
    return x + v * (RD(r2 - 31568) + z * r);
}
static inline double KernelCos(uint32_t r2, double x, double y) {  // 80014A00
    const uint32_t hx = HighWord(x) & 0x7FFFFFFF;
    const double one = RD(r2 - 31744);
    if (hx < 0x3E400000) return one;
    const double z = x * x;
    const double r = z * (RD(r2 - 31736) + z * (RD(r2 - 31728) + z * (RD(r2 - 31720) + z * (RD(r2 - 31712) + z * (RD(r2 - 31704) + RD(r2 - 31696) * z)))));
    const double half = RD(r2 - 31688) * z, tail = z * r - x * y;
    if (hx < 0x3FD33333) return one - (half - tail);
    const double qx = hx > 0x3FE90000 ? RD(r2 - 31680) : __builtin_bit_cast(double, static_cast<uint64_t>(hx - 0x200000) << 32);
    return (one - qx) - ((half - qx) - tail);
}
// Up to 3/4 of a turn's half (2.356); false beyond, where the translation reduces the angle.
static inline bool Sin(uint32_t r2, double x, double& out) {
    const uint32_t high = HighWord(x), hx = high & 0x7FFFFFFF;
    if (hx <= 0x3FE921FB) { out = KernelSin(r2, x); return true; }
    if (hx >= 0x4002D97C) return false;
    const bool near = hx == 0x3FF921FB;  // close to a quarter turn: 33 more bits of it
    const double part = RD(r2 - 31824), tail = near ? RD(r2 - 31800) : RD(r2 - 31816);
    if (static_cast<int32_t>(high) > 0) {
        double z = x - part;
        if (near) z = z - RD(r2 - 31808);
        const double y = z - tail;
        out = KernelCos(r2, y, (z - y) - tail);
    } else {
        double z = part + x;
        if (near) z = z + RD(r2 - 31808);
        const double y = tail + z;
        out = -KernelCos(r2, y, tail + (z - y));
    }
    return true;
}
// Inside -1..1 and at both ends; false outside, where the game sets its error number.
static inline bool Acos(uint32_t r2, double x, double& out) {
    const uint32_t high = HighWord(x), hx = high & 0x7FFFFFFF;
    if (hx >= 0x3FF00000) {
        if (hx != 0x3FF00000 || static_cast<uint32_t>(__builtin_bit_cast(uint64_t, x)) != 0) return false;
        out = static_cast<int32_t>(high) > 0 ? RD(r2 - 32640) : RD(r2 - 32632);
        return true;
    }
    const auto ratio = [r2](double z) __attribute__((always_inline)) {
        const double p = z * (RD(r2 - 32616) + z * (RD(r2 - 32608) + z * (RD(r2 - 32600) + z * (RD(r2 - 32592) + z * (RD(r2 - 32584) + RD(r2 - 32576) * z)))));
        const double q = RD(r2 - 32568) + z * (RD(r2 - 32560) + z * (RD(r2 - 32552) + z * (RD(r2 - 32544) + RD(r2 - 32536) * z)));
        return p / q;
    };
    if (hx < 0x3FE00000) {
        if (hx <= 0x3C600000) { out = RD(r2 - 32624); return true; }
        out = RD(r2 - 32624) - (x - (RD(r2 - 32528) - x * ratio(x * x)));
    } else if (static_cast<int32_t>(high) < 0) {
        const double z = RD(r2 - 32520) * (RD(r2 - 32568) + x), s = __builtin_sqrt(z);
        out = RD(r2 - 32632) - RD(r2 - 32512) * (s + (ratio(z) * s - RD(r2 - 32528)));
    } else {
        const double z = RD(r2 - 32520) * (RD(r2 - 32568) - x), s = __builtin_sqrt(z);
        const double df = __builtin_bit_cast(double, __builtin_bit_cast(uint64_t, s) & 0xFFFFFFFF00000000ull);
        const double c = (z - df * df) / (s + df);
        out = RD(r2 - 32512) * (df + (c + ratio(z) * s));
    }
    return true;
}

// 80012F64: acos.
static inline bool f_80012F64(CpuContext* ctx) {
    double out;
    if (!Acos(ctx->gpr[2], ctx->fpr[1].d, out)) return false;
    ctx->fpr[1].d = out;
    return true;
}

// 80016D88: sin.
static inline bool f_80016D88(CpuContext* ctx) {
    double out;
    if (!Sin(ctx->gpr[2], ctx->fpr[1].d, out)) return false;
    ctx->fpr[1].d = out;
    return true;
}

// 80007790: a double to an unsigned word.
static inline bool f_80007790(CpuContext* ctx) {
    constexpr uint32_t kLimits = 0x80656A50;  // 0, 2^32, 2^31
    const double x = ctx->fpr[1].d;
    if (!(x >= RD(kLimits) && x < RD(kLimits + 8))) return false;
    const double top = RD(kLimits + 16);
    ctx->gpr[3] = x < top ? static_cast<uint32_t>(static_cast<int32_t>(x))
                          : static_cast<uint32_t>(static_cast<int32_t>(x - top)) + 0x80000000u;
    return true;
}

// 80044A50: r5 = r3 * r4, 3x4 matrices.
static inline __attribute__((always_inline)) F4 LoadRow(uint32_t a) {
    using B16 = uint8_t __attribute__((vector_size(16)));
    B16 b;
    std::memcpy(&b, MKW_FLAT_GUEST_BASE + a, 16);
    return reinterpret_cast<F4>(__builtin_shufflevector(b, b, 3, 2, 1, 0, 7, 6, 5, 4, 11, 10, 9, 8, 15, 14, 13, 12));
}
static inline bool f_80044A50(CpuContext* ctx) {
    const uint32_t pa = ctx->gpr[3], pb = ctx->gpr[4], out = ctx->gpr[5];
    const F4 a[3] = {LoadRow(pa), LoadRow(pa + 16), LoadRow(pa + 32)};
    const F4 b0 = LoadRow(pb), b1 = LoadRow(pb + 16), b2 = LoadRow(pb + 32);
    const float u = RF(0x806F2798), w = RF(0x806F279C);  // 0, 1
    const F4 unit = {u, w, u, w};
    F4 r[3];
    for (int i = 0; i < 3; ++i) {
        F4 v = b0 * __builtin_shufflevector(a[i], a[i], 0, 0, 0, 0);
        v = __builtin_elementwise_fma(b1, F4(__builtin_shufflevector(a[i], a[i], 1, 1, 1, 1)), v);
        v = __builtin_elementwise_fma(b2, F4(__builtin_shufflevector(a[i], a[i], 2, 2, 2, 2)), v);
        const F4 moved = __builtin_elementwise_fma(unit, F4(__builtin_shufflevector(a[i], a[i], 3, 3, 3, 3)), v);
        r[i] = __builtin_shufflevector(v, moved, 0, 1, 6, 7);  // the last step is for z and w only
    }
    for (uint32_t i = 0; i < 3; ++i)
        for (uint32_t k = 0; k < 4; ++k) WF(out + i * 16 + k * 4, r[i][k]);
    return true;
}

// 806189FC: is the point r4 on a triangle's inside, within reach behind it (Swordplay)? r3 {corner* @4, plane
// normals @60, 72, 84, 96, width @108}; r5 receives the normal, r6 the depth, r7 the point.
static inline bool f_806189FC(CpuContext* ctx) {
    const uint32_t self = ctx->gpr[3], point = ctx->gpr[4], out = ctx->gpr[5], to = ctx->gpr[7];
    const V3 p = RV(point), c = RV(R32(self + 4));
    const float x = p.x - c.x, y = p.y - c.y, z = p.z - c.z;
    const auto along = [&](uint32_t at) __attribute__((always_inline)) {
        const V3 n = RV(self + at);
        return fma3(x, n.x, y * n.y) + z * n.z;
    };
    const float zero = RF(ctx->gpr[2] + 27496);
    const float height = along(60);
    if (height >= zero) { ctx->gpr[3] = 0; return true; }
    ctx->gpr[3] = 1;
    if (height <= -RF(ctx->gpr[13] - 18284)) return true;
    WF(ctx->gpr[6], -height);
    if (along(72) >= zero || along(84) >= zero || along(96) - RF(self + 108) >= zero) return true;
    W32(out, R32(self + 60));
    const uint32_t px = R32(point);
    W32(out + 4, R32(self + 64));
    const uint32_t py = R32(point + 4);
    W32(out + 8, R32(self + 68));
    const uint32_t pz = R32(point + 8);
    W32(to, px); W32(to + 4, py); W32(to + 8, pz);
    ctx->gpr[3] = 2;
    return true;
}

// 80045F30: a rotation w of the way from quaternion a to b.
struct Quat { float v[4]; };
static inline Quat ReadQuat(uint32_t a) { return {{RF(a), RF(a + 4), RF(a + 8), RF(a + 12)}}; }
static inline bool Slerp(uint32_t r2, const Quat& a, const Quat& b, double w, Quat& out) {
    float dot = a.v[3] * b.v[3] + (a.v[2] * b.v[2] + (a.v[0] * b.v[0] + a.v[1] * b.v[1]));
    const float one = RF(r2 - 30780);
    float toB = one, toA;
    if (dot < RF(r2 - 30776)) { dot = -dot; toB = -toB; }
    if (dot <= RF(r2 - 30764)) {
        double value;
        if (!Acos(r2, dot, value)) return false;
        const float angle = static_cast<float>(value);
        if (!Sin(r2, angle, value)) return false;
        const float whole = static_cast<float>(value);
        const float rest = static_cast<float>(one - w);
        if (!Sin(r2, rest * angle, value)) return false;
        toA = static_cast<float>(value) / whole;
        if (!Sin(r2, static_cast<float>(w * angle), value)) return false;
        toB = toB * (static_cast<float>(value) / whole);
    } else {
        toB = static_cast<float>(toB * w);
        toA = static_cast<float>(one - w);
    }
    for (int i = 0; i < 4; ++i) out.v[i] = toA * a.v[i] + toB * b.v[i];
    return true;
}
static inline bool f_80045F30(CpuContext* ctx) {
    Quat q;
    if (!Slerp(ctx->gpr[2], ReadQuat(ctx->gpr[3]), ReadQuat(ctx->gpr[4]), ctx->fpr[1].d, q)) return false;
    for (uint32_t i = 0; i < 4; ++i) WF(ctx->gpr[5] + i * 4, q.v[i]);
    return true;
}

// 80327198: a rotation f1 of the way from matrix r4 to r5 (3x3), by way of quaternions.
static inline Quat QuatOf(uint32_t r2, uint32_t matrix) {  // 80326F60
    float m[3][3];
    for (uint32_t i = 0; i < 9; ++i) m[i / 3][i % 3] = RF(matrix + i * 4);
    const float zero = RF(r2 - 11428), one = RF(r2 - 11424), half = RF(r2 - 11392), three = RF(r2 - 11420);
    const auto root = [&](float x) { return x == zero ? x : RSqrtWith(x, half, three) * x; };  // 80328508
    Quat q;
    const float trace = m[2][2] + (m[0][0] + m[1][1]);
    if (trace > zero) {
        const float s = root(one + trace), t = half / s;
        q.v[3] = half * s;
        q.v[0] = t * (m[1][2] - m[2][1]);
        q.v[1] = t * (m[2][0] - m[0][2]);
        q.v[2] = t * (m[0][1] - m[1][0]);
        return q;
    }
    int i = m[1][1] > m[0][0] ? 1 : 0;
    if (m[2][2] > m[i][i]) i = 2;
    const int j = i == 2 ? 0 : i + 1, k = j == 2 ? 0 : j + 1;
    const float s = root(one + (m[i][i] - (m[j][j] + m[k][k])));
    const float t = zero == s ? s : half / s;
    q.v[i] = half * s;
    q.v[3] = t * (m[j][k] - m[k][j]);
    q.v[j] = t * (m[j][i] + m[i][j]);
    q.v[k] = t * (m[k][i] + m[i][k]);
    return q;
}
static inline bool f_80327198(CpuContext* ctx) {
    const uint32_t r2 = ctx->gpr[2], out = ctx->gpr[3], a = ctx->gpr[4], b = ctx->gpr[5];
    const double way = ctx->fpr[1].d;
    if (way <= RF(r2 - 11428) || way >= RF(r2 - 11424)) {
        const uint32_t from = way <= RF(r2 - 11428) ? a : b;
        for (uint32_t i = 0; i < 36; i += 12) CopyV(out + i, from + i);
        return true;
    }
    Quat q;
    if (!Slerp(r2, QuatOf(r2, a), QuatOf(r2, b), way, q)) return false;
    // 80326EAC
    const float x = q.v[0], y = q.v[1], z = q.v[2], w = q.v[3], one = RF(r2 - 11424);
    const float s = RF(r2 - 11412) / fma3(w, w, fma3(z, z, fma3(x, x, y * y)));
    const float zs = z * s, ys = y * s, xs = x * s;
    const float zz = z * zs, yy = y * ys, xx = x * xs, wx = w * xs, yz = y * zs, wy = w * ys, xz = x * zs, wz = w * zs, xy = x * ys;
    WV(out, {one - (yy + zz), xy + wz, xz - wy});
    WV(out + 12, {xy - wz, one - (xx + zz), yz + wx});
    WV(out + 24, {xz + wy, yz - wx, one - (xx + yy)});
    return true;
}

// 80463040: a point r5 of the table's frame, seen from r4: turned by the direction that faces the middle (r6).
static inline V3 FaceMiddle(uint32_t r2, uint32_t from, V3 by) {
    const float level = RF(r2 + 3760);
    const float ax = RF(from), az = RF(from + 8);
    V3 f = {-(ax + by.x), level, RF(r2 + 3884) - (az + by.z)};
    const float zero = RF(r2 - 11428);  // 803284B4 from here
    const float square = fma3(f.z, f.z, f.x * f.x) + f.y * f.y;
    float length = square;
    if (square != zero) {
        const float t = RSqrtWith(square, RF(r2 - 11392), RF(r2 - 11420));
        f = {f.x * t, f.y * t, f.z * t};
        length = square * t;
    }
    if (length == level) f = RV(0x807D65BC);
    const V3 side = Cross(RV(0x807D65B0), f);
    return {fma3(f.x, by.z, fma3(side.x, by.x, ax)), level, fma3(f.z, by.z, fma3(side.z, by.x, az))};
}
static inline bool f_80463040(CpuContext* ctx) {
    const uint32_t from = ctx->gpr[4], by = ctx->gpr[5], out = ctx->gpr[6];
    // The game writes r6 first and reads the other two again after it.
    if ((out < from + 12 && from < out + 12) || (out < by + 12 && by < out + 12)) return false;
    WV(out, FaceMiddle(ctx->gpr[2], from, RV(by)));
    return true;
}

// 80463258: where a player who picks the side of the swing meets the ball: the earliest of the 32 moments (80463888)
// that can still be reached. r5 receives the place, r6 the time, r7 the side.
static inline bool f_80463258(CpuContext* ctx) {
    const uint32_t self = ctx->gpr[3], ball = ctx->gpr[4], place = ctx->gpr[5], time = ctx->gpr[6], which = ctx->gpr[7];
    const uint32_t r2 = ctx->gpr[2], player = R32(self + 8);
    const float zero = RF(r2 + 3760);
    const float now = static_cast<float>(static_cast<int32_t>(ball ? R32(ball + 384) : 0));
    const uint32_t info = R32(player + 132);
    const bool left = info == 0 || R32(info + 756) != 0;
    // 804630F0: from the body to the bat, for either side.
    const auto arm = [&](uint32_t right, uint32_t other) {
        const uint32_t at = left ? other : right;
        return V3{left ? -RF(at) : RF(at), zero, RF(at + 8)};
    };
    const V3 bys[2] = {arm(0x807D9840, 0x807D984C), arm(0x807D984C, 0x807D9840)};
    // 80463214 and 804631C8: the speed on foot, and whether a place is within reach after so many frames.
    const float energy = RF(self + 820), knee = RF(r2 + 3780), slope = RF(r2 + 3784);
    const float speed = energy > knee ? fma3(slope * (energy - knee), RF(r2 + 3808), RF(r2 + 3804))
                                      : fma3(slope * energy, RF(r2 + 3816), RF(r2 + 3812));
    const float x = RF(self + 12), z = RF(self + 20);
    const auto within = [&](float frames, float pace, V3 at) {
        const float far = frames * pace, dz = at.z - z, dx = at.x - x;
        return far * far >= fma3(dx, dx, dz * dz);
    };
    uint32_t moment = self + 652, side = 2;
    V3 at{};
    if (R32(player + 216) == 1 && ball && RF(ball + 548) >= zero) {
        // The opponent's place decides which side is tried first; that one at a pace of its own.
        const uint32_t pair = R32(R32(ctx->gpr[13] - 10592) + 360) + (R32(player + 12) == 0 ? 4 : 0);
        const uint32_t opponent = R32(R32(pair + 16) + 188) + 12;
        const float pace = RF(r2 + 3820);
        const uint32_t best = RF(opponent) >= zero ? 1 : 0;
        for (; moment >= self + 156; moment -= 16) {
            const float frames = RF(moment + 12) - now;
            if (frames <= zero) continue;
            at = FaceMiddle(r2, moment, bys[best]);
            if (within(frames, pace, at)) { side = best; break; }
            const float px = RF(moment);
            if (best ? !(x < px) : !(x >= px)) continue;
            at = FaceMiddle(r2, moment, bys[best ^ 1]);
            if (within(frames, speed, at)) { side = best ^ 1; break; }
        }
    } else {
        for (; moment >= self + 156; moment -= 16) {
            const float frames = RF(moment + 12) - now;
            if (frames <= zero) continue;
            const uint32_t one = x >= RF(moment) ? 1 : 0;
            at = FaceMiddle(r2, moment, bys[one]);
            if (within(frames, speed, at)) { side = one; break; }
        }
    }
    if (side == 2) {  // none: the last moment it is
        moment = self + 156;
        side = x >= RF(moment) ? 1 : 0;
        at = FaceMiddle(r2, moment, bys[side]);
    }
    W32(self + 668, moment);
    WV(place, at);
    WF(time, RF(moment + 12));
    W32(which, side);
    return true;
}
}  // namespace wsr_native
