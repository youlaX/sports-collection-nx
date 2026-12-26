// PC builds only: runs each native and the translation it replaces on the same input, on every call, and compares
// what they leave behind. With PC_NATCHECK=1; prints totals and both costs to stderr. (natives.py)
#pragma once
#include <x86intrin.h>
#include <cstdio>
#include <cstdlib>
#include <vector>
namespace wsr_nv {
struct Range { uint32_t at, size; };
struct State {
    std::vector<Range> ranges;
    std::vector<uint8_t> before, native;
    bool watching = false;
    const char* name = "";
};
inline State& state() { static State s; return s; }
inline int mode() { static const int m = std::getenv("PC_NATCHECK") ? std::atoi(std::getenv("PC_NATCHECK")) : 0; return m; }
inline void wrote(uint32_t address, uint32_t size) {
    State& s = state();
    if (!s.watching) return;
    for (const Range& r : s.ranges) if (address >= r.at && address + size <= r.at + r.size) return;
    static int said = 0;
    if (said++ < 20) std::fprintf(stderr, "[nat] %s DIFFERS: store at %08X outside its outputs\n", s.name, address);
}
struct Tally { unsigned long long calls = 0, differ = 0, left = 0, native = 0, original = 0; };
template <typename Native, typename Original, typename Ranges>
inline void run(CpuContext* ctx, const char* name, bool returns, Tally& t, Native native, Original original, Ranges ranges) {
    if (mode() == 0) { if (!native(ctx)) original(ctx); return; }
    State& s = state();
    const CpuContext entry = *ctx;
    s.ranges.clear(); s.before.clear(); s.native.clear(); s.name = name;
    ranges(entry, s.ranges);
    const auto save = [&](std::vector<uint8_t>& to) { for (const Range& r : s.ranges) to.insert(to.end(), MKW_FLAT_GUEST_BASE + r.at, MKW_FLAT_GUEST_BASE + r.at + r.size); };
    save(s.before);
    s.watching = true;
    unsigned long long a = __rdtsc();
    const bool did = native(ctx);
    unsigned long long b = __rdtsc();
    s.watching = false;
    ++t.calls;
    if (!did) { ++t.left; original(ctx); return; }
    const CpuContext mine = *ctx;
    save(s.native);
    size_t at = 0;
    for (const Range& r : s.ranges) { std::memcpy(MKW_FLAT_GUEST_BASE + r.at, s.before.data() + at, r.size); at += r.size; }
    *ctx = entry;
    unsigned long long c = __rdtsc();
    original(ctx);
    unsigned long long d = __rdtsc();
    t.native += b - a; t.original += d - c;
    char what[96] = "";
    at = 0;
    for (const Range& r : s.ranges) for (uint32_t i = 0; i < r.size; ++i, ++at)
        if (MKW_FLAT_GUEST_BASE[r.at + i] != s.native[at] && !what[0])
            std::snprintf(what, sizeof what, "memory %08X (+%u): %02X, translation %02X", r.at + i, i, s.native[at], MKW_FLAT_GUEST_BASE[r.at + i]);
    if (returns && ctx->gpr[3] != mine.gpr[3] && !what[0]) std::snprintf(what, sizeof what, "r3 %08X, translation %08X", mine.gpr[3], ctx->gpr[3]);
    for (int i = 1; i < 32 && !what[0]; ++i) {
        if (i >= 3 && i < 13) continue;
        if (ctx->gpr[i] != mine.gpr[i]) std::snprintf(what, sizeof what, "r%d %08X, translation %08X", i, mine.gpr[i], ctx->gpr[i]);
        if (i >= 14 && std::memcmp(&ctx->fpr[i], &mine.fpr[i], sizeof ctx->fpr[i])) std::snprintf(what, sizeof what, "f%d", i);
    }
    if (what[0] && t.differ++ < 10) std::fprintf(stderr, "[nat] %s DIFFERS: %s (lr %08X)\n", name, what, entry.lr);
    if ((t.calls & (t.calls - 1)) == 0 || t.calls % 100000 == 0)
        std::fprintf(stderr, "[nat] %s: %llu calls, %llu differ, %llu left to the translation; cycles per call %llu, translation %llu\n", name,
                     t.calls, t.differ, t.left, t.native / (t.calls - t.left), t.original / (t.calls - t.left));
}
}  // namespace wsr_nv
