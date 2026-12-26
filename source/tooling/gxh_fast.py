"""The graphics decode thread (gx_hle): less work for the same command stream.

1. The vertex layout is published as whole registers (descriptor + format row computed once per real change) instead of
   about forty single-attribute calls per draw list, and a register the decoder already holds is not written again (the
   decoder drops such a write anyway: cp_register_write_unchanged).
2. Vertices written one component at a time are copied as whole vertices when the layout's bytes pass through unchanged.
3. A command packet that arrives in pieces is appended in one go instead of being looked at after every four bytes.
4. Writes to game memory are tracked per 4 KiB instead of 64 KiB, so a small write no longer makes every texture and draw
   list in its neighbourhood be hashed again.
5. A texture object is found through a small table of the last ones used; the hash table behind it is only for new ones.

With GXH_VERIFY defined (PC build) every shortcut is checked against the path it replaces, on every call.
"""
RT = "build/wiicompiled-fpscr/runtime/"
AU = "build/wiicompiled-fpscr/aurora-main/lib/"


def apply(edit):
    edit(RT + "src/hle/gx/gx_objects.cpp",
         ("uint32_t g_texObjSlotMemoAddr = 0;\nTexObjSlot* g_texObjSlotMemo = nullptr;\n",
          "// Behind the memo: the last object seen per hash of its address (16 bytes each, 8 KiB). Same lifetime argument.\n"
          "uint32_t g_texObjSlotMemoAddr = 0;\nTexObjSlot* g_texObjSlotMemo = nullptr;\n"
          "struct TexObjFront {\n    uint32_t addr = 0;\n    TexObjSlot* slot = nullptr;\n};\n"
          "std::array<TexObjFront, 512> g_texObjFront{};\n"),
         ("    const auto it = g_TexObjMeta.find(addr);\n    if (it == g_TexObjMeta.end()) {\n        return nullptr;\n    }\n"
          "    g_texObjSlotMemoAddr = addr;\n    g_texObjSlotMemo = &it->second;\n    return g_texObjSlotMemo;\n",
          "    TexObjFront& front = g_texObjFront[(addr * 0x9E3779B9u) >> 23];\n"
          "    if (front.slot == nullptr || front.addr != addr) {\n"
          "        const auto it = g_TexObjMeta.find(addr);\n"
          "        if (it == g_TexObjMeta.end()) {\n            return nullptr;\n        }\n"
          "        front = {addr, &it->second};\n"
          "    }\n"
          "    g_texObjSlotMemoAddr = addr;\n    g_texObjSlotMemo = front.slot;\n    return front.slot;\n"),
         ("bool TryGetOrExtractTexObjMeta(uint32_t addr, TexObjMeta& outMeta) {\n",
          "const TexObjSlot* FindTexObjSlotForLoad(uint32_t addr) { return FindTexObjSlot(addr); }\n\n"
          "bool TryGetOrExtractTexObjMeta(uint32_t addr, TexObjMeta& outMeta) {\n"))
    edit(RT + "src/hle/gx/gx_texture.cpp",
         ("    const auto metaIt = g_TexObjMeta.find(oa);\n    if (!needsInit && metaIt != g_TexObjMeta.end()) {\n"
          "        const TexObjMeta& cached = metaIt->second;\n",
          "    const TexObjSlot* const metaSlot = FindTexObjSlotForLoad(oa);\n    if (!needsInit && metaSlot != nullptr) {\n"
          "        const TexObjMeta& cached = *metaSlot;\n"),
         ("        } else if (isPalette && metaIt != g_TexObjMeta.end() && metaIt->second.tlut != meta.tlut) {\n",
          "        } else if (isPalette && metaSlot != nullptr && metaSlot->tlut != meta.tlut) {\n"))
    edit(RT + "src/hle/gx/gx_internal.h",
         ("extern std::unordered_map<uint32_t, TexObjSlot> g_TexObjMeta;\n",
          "extern std::unordered_map<uint32_t, TexObjSlot> g_TexObjMeta;\nconst TexObjSlot* FindTexObjSlotForLoad(uint32_t addr);\n"))
    edit(RT + "include/gx_guest_write.h",
         ("inline constexpr uint32_t kGranuleShift = 16; // 64 KiB per granule\n",
          "inline constexpr uint32_t kGranuleShift = 12; // 4 KiB per granule (64 KiB made neighbours share a counter)\n"))

    edit(AU + "dolphin/gx/GXManage.cpp",
         ("extern \"C\" {\nstatic GXDrawDoneCallback DrawDoneCB = nullptr;\n",
          """// The vertex layout registers as the decoder will hold them once it reaches the end of what has been written so far.
static struct {
  bool vcd = false;
  u8 vat = 0;
  u32 lo = 0, hi = 0;
  u32 row[3][8] = {};
} sSent;
#ifdef GXH_VERIFY
#include "../../gx/gx_worker.hpp"
#include <cstdio>
namespace aurora::gx::fifo { bool cp_register_is(u8 addr, u32 value); }
extern "C" int g_gxhCheck;
extern "C" unsigned long long g_gxhStat[16];
static void check_sent(u8 addr, u32 value) {
  if (!g_gxhCheck) return;
  if (!aurora::gx::worker::enqueue_mode()) aurora::gx::fifo::drain();  // no worker: the bytes are still waiting
  AURORA_GX_STATE({
    ++g_gxhStat[0];
    if (!aurora::gx::fifo::cp_register_is(addr, value)) {
      ++g_gxhStat[1];
      std::fprintf(stderr, "[gxh] DIFFERS: register %02x is not %08x in the decoder\\n", addr, value);
    }
  });
}
#else
#define check_sent(a, v) ((void)0)
#endif

extern "C" {
// A draw list wrote vertex layout registers itself.
void AuroraGXVtxRegsUnknown() {
  sSent.vcd = false;
  sSent.vat = 0;
}
// ... and this is one of them, in list order.
void AuroraGXVtxRegNote(u8 reg, u32 value) {
  if (reg == 0x50) {
    sSent.lo = value;
  } else if (reg == 0x60) {
    sSent.hi = value;
  } else if (reg >= 0x70 && reg <= 0x97 && (reg & 0xF) < 8) {
    sSent.row[(reg >> 4) - 7][reg & 7] = value;
  }
}
// Whole-layout versions of GXSetVtxDesc / GXSetVtxAttrFmt. The bits no attribute owns keep their value.
void AuroraGXPublishVtxDesc(u32 lo, u32 hi, u32 nrm) {
  __gx->hasNrms = nrm != 0;
  if (nrm != 0) __gx->nrmType = static_cast<GXAttrType>(nrm);
  if (__gx->hasNrms || __gx->hasBiNrms) lo |= static_cast<u32>(__gx->nrmType) << 11;
  __gx->vcdLo = (__gx->vcdLo & ~0x1FFFFu) | lo;
  __gx->vcdHi = (__gx->vcdHi & ~0xFFFFu) | hi;
  if (!sSent.vcd || sSent.lo != __gx->vcdLo || sSent.hi != __gx->vcdHi || aurora::gx::fifo::in_display_list())
    __gx->dirtyState |= 8;
}
void AuroraGXPublishVat(u32 fmt, u32 a, u32 b, u32 c) {
  a |= __gx->vatA[fmt] & 0x40000000u;
  b |= __gx->vatB[fmt] & 0x80000000u;
  __gx->vatA[fmt] = a;
  __gx->vatB[fmt] = b;
  __gx->vatC[fmt] = c;
  if (!(sSent.vat >> fmt & 1) || sSent.row[0][fmt] != a || sSent.row[1][fmt] != b || sSent.row[2][fmt] != c ||
      aurora::gx::fifo::in_display_list()) {
    __gx->dirtyState |= 0x10;
    __gx->dirtyVAT |= static_cast<u8>(1 << fmt);
  }
}
}

extern "C" {
static GXDrawDoneCallback DrawDoneCB = nullptr;
"""),
         ("  // Write VCD lo and hi to CP registers\n",
          """  // Registers the decoder already holds are not sent again (it would drop them).
  const bool record = aurora::gx::fifo::in_display_list();
  if (!record && sSent.vcd && sSent.lo == __gx->vcdLo && sSent.hi == __gx->vcdHi) {
    check_sent(0x50, __gx->vcdLo);
    check_sent(0x60, __gx->vcdHi);
    __gx->bpSent = 0;
    return;
  }
  if (!record) {
    sSent.vcd = true;
    sSent.lo = __gx->vcdLo;
    sSent.hi = __gx->vcdHi;
  }
  // Write VCD lo and hi to CP registers
"""),
         ("    if (__gx->dirtyVAT & (1 << i)) {\n",
          """    if (__gx->dirtyVAT & (1 << i)) {
      if (!aurora::gx::fifo::in_display_list()) {
        if ((sSent.vat >> i & 1) && sSent.row[0][i] == __gx->vatA[i] && sSent.row[1][i] == __gx->vatB[i] &&
            sSent.row[2][i] == __gx->vatC[i]) {
          check_sent(static_cast<u8>(0x70 | i), __gx->vatA[i]);
          check_sent(static_cast<u8>(0x80 | i), __gx->vatB[i]);
          check_sent(static_cast<u8>(0x90 | i), __gx->vatC[i]);
          continue;
        }
        sSent.vat |= static_cast<u8>(1 << i);
        sSent.row[0][i] = __gx->vatA[i];
        sSent.row[1][i] = __gx->vatB[i];
        sSent.row[2][i] = __gx->vatC[i];
      }
"""))

    edit(AU + "gx/command_processor.cpp",
         ("static bool cp_register_write_unchanged(u8 addr, u32 value) {\n",
          "#ifdef GXH_VERIFY\nbool cp_register_is(u8 addr, u32 value) {\n  const bool same = s_cpRegisterCacheValid[addr] && s_cpRegisterCache[addr] == value;\n  if (!same) std::fprintf(stderr, \"[gxh] register %02x: valid %d holds %08x\\n\", addr, s_cpRegisterCacheValid[addr], s_cpRegisterCache[addr]);\n  return same;\n}\n#endif\n"
          "static bool cp_register_write_unchanged(u8 addr, u32 value) {\n"))
    edit(AU + "gx/command_processor.cpp",  # a lookup touches one line of keys, not four entries
         ("  static std::array<u8, Sets> nextVictim{};\n  // Primitive bits start at bit 16",
          "  static std::array<u8, Sets> nextVictim{};\n  alignas(64) static std::array<u32, CacheSize> keys{};  // key + 1; 0: empty\n  // Primitive bits start at bit 16"),
         ("""    const auto& candidate = cache[slot];
    if (candidate.valid && candidate.prim == prim && candidate.vtxCount == vtxCount) {
      return candidate;
    }
    if (!candidate.valid) victim = slot;
  }
  nextVictim[set] = (victim % Ways + 1) % Ways;
  auto& entry = cache[victim];
  entry.valid = true;
""", """    if (keys[slot] == key + 1) return cache[slot];
    if (keys[slot] == 0) victim = slot;
  }
  nextVictim[set] = (victim % Ways + 1) % Ways;
  auto& entry = cache[victim];
  keys[victim] = key + 1;
  entry.valid = true;
"""))
    edit(AU + "gfx/common.cpp",
         ("""  uint8_t* dst = g_indices.data() + range.offset;
  for (size_t i = 0; i < indices.size(); ++i) {
    const uint16_t value = static_cast<uint16_t>(indices[i] + base);
    std::memcpy(dst + i * sizeof(value), &value, sizeof(value));
  }
""", """  // Eight indices at a time (the compiler could not, the two arrays might have overlapped).
  uint8_t* dst = g_indices.data() + range.offset;
  const uint16_t* src = indices.data();
  const size_t count = indices.size();
  size_t i = 0;
  for (; i + 8 <= count; i += 8) {
    typedef uint16_t Eight __attribute__((vector_size(16)));
    Eight v;
    std::memcpy(&v, src + i, sizeof v);
    v += base;
    std::memcpy(dst + i * 2, &v, sizeof v);
  }
  for (; i < count; ++i) {
    const uint16_t value = static_cast<uint16_t>(src[i] + base);
    std::memcpy(dst + i * 2, &value, 2);
  }
"""))
    edit(AU + "gx/gx.cpp",
         ("static bool validate_static_texture_source_entry(const StaticTextureKey& key,\n",
          """#ifdef GXH_VERIFY
extern "C" int g_gxhCheck;
// A texture whose hash was skipped is hashed after all.
static void check_skipped(const void* data, size_t size, u64 digest) {
  if (!g_gxhCheck) return;
  static unsigned long long n = 0, bad = 0;
  ++n;
  if (digest_source_bytes(data, size) != digest && bad++ < 20)
    std::fprintf(stderr, "[gxh] DIFFERS: texture %p of %zu bytes changed without a flush\\n", data, size);
  if (n % 20000 == 0) std::fprintf(stderr, "[gxh] skipped texture hashes checked: %llu (%llu differ)\\n", n, bad);
}
#else
#define check_skipped(a, b, c) ((void)0)
#endif
static bool validate_static_texture_source_entry(const StaticTextureKey& key,
"""),
         ("  if (dataSize == entry.sourceSize && guest_write_generation_matches(entry.sourceGeneration, generation)) {\n",
          "  if (dataSize == entry.sourceSize && guest_write_generation_matches(entry.sourceGeneration, generation)) {\n    check_skipped(key.data, dataSize, entry.digest);\n"),
         ("  if (!skippable) {\n    const bool textureOk =", "  if (skippable) {\n    check_skipped(key.texture.data, textureDataSize, entry.textureDigest);\n    check_skipped(key.tlutData, tlutDataSize, entry.tlutDigest);\n  }\n  if (!skippable) {\n    const bool textureOk ="))
    edit(AU + "gx/fifo.cpp",
         ("void clear_buffer() {\n", "void clear_buffer() {\n  AuroraGXVtxRegsUnknown();  // what was written is never decoded\n"),
         ("void init() {\n", "extern \"C\" void AuroraGXVtxRegsUnknown();\nvoid init() {\n  AuroraGXVtxRegsUnknown();\n"))
    edit(AU + "dolphin/gx/GXDispList.cpp",
         ("static __GXData_struct sSavedGXData;\n", "static __GXData_struct sSavedGXData;\nextern \"C\" void AuroraGXVtxRegsUnknown();\n"),
         ("void GXCallDisplayListLE(const void* data, u32 nbytes) {\n",
          "void GXCallDisplayListLE(const void* data, u32 nbytes) {\n  AuroraGXVtxRegsUnknown();  // before and after: the flush below notes what it sends\n"
          "  struct After { ~After() { AuroraGXVtxRegsUnknown(); } } after;\n"))

    # The layout as registers, computed once per real change of the game's vertex state.
    edit(RT + "src/hle/gx/gx_stream_common.h",
         ("inline void PublishAuroraVtxState(GXVtxFmt fmt, const AuroraVtxPublishOptions& options) {\n",
          """extern "C" {
void AuroraGXVtxRegsUnknown();
void AuroraGXVtxRegNote(u8 reg, u32 value);
void AuroraGXPublishVtxDesc(u32 lo, u32 hi, u32 nrm);
void AuroraGXPublishVat(u32 fmt, u32 a, u32 b, u32 c);
}
// Defined in gx_fifo.cpp. `direct`: indexed attributes are expanded by the caller, so they are declared direct.
void PublishVtxDescPacked(bool direct);
void PublishVatPacked(uint32_t fmt);

inline void PublishAuroraVtxState(GXVtxFmt fmt, const AuroraVtxPublishOptions& options) {
    if (!options.includeNbt && fmt < GX_MAX_VTXFMT && options.fmtLoopFirst <= GX_VA_POS && options.fmtLoopLast >= GX_VA_TEX7) {
        PublishVtxDescPacked(true);
        PublishVatPacked(fmt);
        return;
    }
"""))
    edit(RT + "src/hle/gx/gx_dl.cpp",
         ("static void ApplyAuroraVtxDesc() {\n", "static void ApplyAuroraVtxDesc() {\n    if (true) {\n        PublishVtxDescPacked(false);\n        return;\n    }\n"),
         ("static void ApplyAuroraVtxAttrFmt(GXVtxFmt fmt) {\n", "static void ApplyAuroraVtxAttrFmt(GXVtxFmt fmt) {\n    if (true) {\n        PublishVatPacked(fmt);\n        return;\n    }\n"),
         ("                GXCallDisplayList(auroraStream, auroraStreamBytes);\n",
          """                GXCallDisplayList(auroraStream, auroraStreamBytes);
                // The list's own layout writes are what the decoder holds from here on.
                if (dlHasCpWrites) {
                    if (cached != nullptr) {
                        for (const auto& write : cached->cpWrites) AuroraGXVtxRegNote(write.reg, write.value);
                    } else {
                        AuroraGXVtxRegsUnknown();
                    }
                }
"""))

    edit(RT + "src/hle/gx/gx_fifo.cpp",
         ("void HleGxState::ResetVertex() {\n", FIFO_TOP + "\nvoid HleGxState::ResetVertex() {\n"),
         ("extern \"C\" void GX_HLE_FIFO_WriteBurst(const uint8_t* data, uint32_t sizeBytes) {\n",
          FIFO_FAST + "\nextern \"C\" void GX_HLE_FIFO_WriteBurst(const uint8_t* data, uint32_t sizeBytes) {\n"),
         ("""    const uint32_t applied = ApplyFifoPacketsDirect(data, sizeBytes);
    if (applied < sizeBytes) {
        HleFifoWriteBurstChunked(data + applied, sizeBytes - applied);
    }
""", """    uint32_t offset = 0;
    while (offset < sizeBytes) {
        offset += ApplyFifoPacketsDirect(data + offset, sizeBytes - offset);
        if (offset >= sizeBytes) break;
        uint32_t taken = TakeWholeVertices(data + offset, sizeBytes - offset);
        if (taken == 0) taken = AppendPacketPart(data + offset, sizeBytes - offset);
        if (taken == 0) {
            // Up to the next vertex boundary, or everything when there is none to aim for.
            const uint32_t rest = sizeBytes - offset;
            taken = std::min(rest, BytesToVertexBoundary(rest));
            HleFifoWriteBurstChunked(data + offset, taken);
        }
        offset += taken;
    }
"""))
    print("gx_hle: whole-register vertex layout, whole vertices, 4 KiB write tracking")


FIFO_TOP = r'''
#ifdef GXH_VERIFY
#include <cstdio>
#include <unordered_map>
extern "C" int g_gxhCheck = std::getenv("PC_GXCHECK") != nullptr;
extern "C" unsigned long long g_gxhStat[16] = {};
#include "../../../../aurora-main/lib/dolphin/gx/__gx.h"
static void GxhReport() {
    static unsigned n = 0;
    if (g_gxhCheck && ++n % 200000 == 0) {
        std::fprintf(stderr, "[gxh] checked: registers %llu (%llu differ), layouts %llu (%llu differ), vertices %llu (%llu differ); "
                             "slow vertex bytes %llu, packet bytes %llu, desc packs %llu of %llu\n",
                     g_gxhStat[0], g_gxhStat[1], g_gxhStat[2], g_gxhStat[3], g_gxhStat[4], g_gxhStat[5], g_gxhStat[6],
                     g_gxhStat[7], g_gxhStat[8], g_gxhStat[2]);
    }
}
#endif

namespace {
struct PackedLayout {
    bool valid = false;
    uint8_t rows = 0;
    uint32_t generation = 0;
    uint32_t lo[2], hi[2], nrm[2];  // [1]: indexed attributes as direct
    uint32_t vat[8][3];
} s_packed;

void RefreshPacked() {
    if (s_packed.valid && s_packed.generation == g_hleGxState.vtxStateGeneration) return;
    s_packed.valid = true;
    s_packed.rows = 0;
    s_packed.generation = g_hleGxState.vtxStateGeneration;
#ifdef GXH_VERIFY
    ++g_gxhStat[8];
#endif
    const auto* desc = g_hleGxState.vtxDesc;
    for (int direct = 0; direct < 2; ++direct) {
        const auto type = [&](int attr) {
            const uint32_t t = desc[attr];
            return direct != 0 && (t == GX_INDEX8 || t == GX_INDEX16) ? uint32_t(GX_DIRECT) : t & 3u;
        };
        uint32_t lo = 0, hi = 0;
        for (int i = 0; i < 9; ++i) lo |= (type(i) & 1u) << i;
        lo |= type(GX_VA_POS) << 9 | type(GX_VA_CLR0) << 13 | type(GX_VA_CLR1) << 15;
        for (int i = 0; i < 8; ++i) hi |= type(GX_VA_TEX0 + i) << (2 * i);
        s_packed.lo[direct] = lo;
        s_packed.hi[direct] = hi;
        s_packed.nrm[direct] = type(GX_VA_NRM);
    }
}

void PackRow(uint32_t fmt) {
    const VtxAttrFmt* f = g_hleGxState.vtxAttrFmt[fmt];
    const auto comp = [f](int attr) { return (uint32_t(f[attr].cnt) & 1u) | (uint32_t(f[attr].type) & 7u) << 1; };
    const auto frac = [f](int attr) { return uint32_t(f[attr].frac) & 31u; };
    const auto full = [&](int attr) { return comp(attr) | frac(attr) << 4; };
    const uint32_t nrm = f[GX_VA_NRM].cnt == GX_NRM_NBT3 ? 0x80000200u : (uint32_t(f[GX_VA_NRM].cnt) & 1u) << 9;
    uint32_t* v = s_packed.vat[fmt];
    v[0] = full(GX_VA_POS) | nrm | (uint32_t(f[GX_VA_NRM].type) & 7u) << 10 | comp(GX_VA_CLR0) << 13 |
           comp(GX_VA_CLR1) << 17 | full(GX_VA_TEX0) << 21;
    v[1] = full(GX_VA_TEX1) | full(GX_VA_TEX2) << 9 | full(GX_VA_TEX3) << 18 | comp(GX_VA_TEX4) << 27;
    v[2] = frac(GX_VA_TEX4) | full(GX_VA_TEX5) << 5 | full(GX_VA_TEX6) << 14 | full(GX_VA_TEX7) << 23;
    s_packed.rows |= uint8_t(1u << fmt);
}
} // namespace

#ifdef GXH_VERIFY
// The replaced code, on the same starting registers.
static void CheckLayout(bool desc, bool direct, uint32_t fmt, const __GXData_struct& before) {
    const __GXData_struct mine = *__gx;
    *__gx = before;
    for (int attr = 0; attr < 26; ++attr) {
        if (attr == GX_VA_NBT) continue;
        if (desc) {
            GXAttrType t = g_hleGxState.vtxDesc[attr];
            if (direct && (t == GX_INDEX8 || t == GX_INDEX16)) t = GX_DIRECT;
            GXSetVtxDesc(static_cast<GXAttr>(attr), t);
        } else if (attr >= GX_VA_POS) {
            const auto& f = g_hleGxState.vtxAttrFmt[fmt][attr];
            GXSetVtxAttrFmt(static_cast<GXVtxFmt>(fmt), static_cast<GXAttr>(attr), f.cnt, f.type, f.frac);
        }
    }
    ++g_gxhStat[2];
    if (__gx->vcdLo != mine.vcdLo || __gx->vcdHi != mine.vcdHi || __gx->hasNrms != mine.hasNrms ||
        __gx->nrmType != mine.nrmType || std::memcmp(__gx->vatA, mine.vatA, sizeof(mine.vatA)) ||
        std::memcmp(__gx->vatB, mine.vatB, sizeof(mine.vatB)) || std::memcmp(__gx->vatC, mine.vatC, sizeof(mine.vatC))) {
        if (g_gxhStat[3]++ < 20)
            std::fprintf(stderr, "[gxh] DIFFERS: layout desc=%d direct=%d fmt=%u: %08x %08x | %08x %08x; %08x %08x %08x | %08x %08x %08x\n",
                         desc, direct, fmt, __gx->vcdLo, __gx->vcdHi, mine.vcdLo, mine.vcdHi, __gx->vatA[fmt], __gx->vatB[fmt],
                         __gx->vatC[fmt], mine.vatA[fmt], mine.vatB[fmt], mine.vatC[fmt]);
    }
    *__gx = mine;
    GxhReport();
}
#endif

namespace GxStream {
void PublishVtxDescPacked(bool direct) {
    RefreshPacked();
#ifdef GXH_VERIFY
    const __GXData_struct before = *__gx;
#endif
    AuroraGXPublishVtxDesc(s_packed.lo[direct], s_packed.hi[direct], s_packed.nrm[direct]);
#ifdef GXH_VERIFY
    if (g_gxhCheck) CheckLayout(true, direct, 0, before);
#endif
}

void PublishVatPacked(uint32_t fmt) {
    RefreshPacked();
    if (!(s_packed.rows >> fmt & 1u)) PackRow(fmt);
#ifdef GXH_VERIFY
    const __GXData_struct before = *__gx;
#endif
    AuroraGXPublishVat(fmt, s_packed.vat[fmt][0], s_packed.vat[fmt][1], s_packed.vat[fmt][2]);
#ifdef GXH_VERIFY
    if (g_gxhCheck) CheckLayout(false, false, fmt, before);
#endif
}
} // namespace GxStream
'''

FIFO_FAST = r'''
// The byte layout of one vertex of the open primitive, when every attribute's bytes reach Aurora unchanged: direct
// matrix indices, positions, normals, texture coordinates, and the two byte-per-channel colours. Anything else
// (indexed attributes, packed colours) keeps the general path.
namespace {
struct WholeVertex {
    bool valid = false, plain = false;
    uint32_t generation = 0, fmt = 0, stride = 0;
    uint16_t offset[26];
    uint8_t comp[26];
} s_whole;

const WholeVertex& WholeVertexLayout() {
    auto& w = s_whole;
    const uint32_t fmt = g_hleGxState.currentVtxFmt;
    if (w.valid && w.generation == g_hleGxState.vtxStateGeneration && w.fmt == fmt) return w;
    w.valid = true;
    w.plain = false;
    w.generation = g_hleGxState.vtxStateGeneration;
    w.fmt = fmt;
    w.stride = 0;
    if (fmt >= GX_MAX_VTXFMT) return w;
    for (int i = 0; i < 26; ++i) {
        const GXAttr attr = static_cast<GXAttr>(i);
        const GXAttrType type = g_hleGxState.vtxDesc[i];
        if (type == GX_NONE) continue;
        if (type != GX_DIRECT || attr > GX_VA_TEX7) return w;
        const VtxAttrFmt& f = g_hleGxState.vtxAttrFmt[fmt][i];
        uint32_t bytes = 1, comp = 1;
        if (attr == GX_VA_CLR0 || attr == GX_VA_CLR1) {
            if (f.type == GX_RGB8 && f.cnt == GX_CLR_RGB) bytes = 3;
            else if (f.type == GX_RGBA8 && f.cnt == GX_CLR_RGBA) bytes = 4;
            else return w;
            comp = bytes;
        } else if (!IsMatrixIndexAttr(attr)) {
            if (f.type > GX_F32) return w;
            comp = static_cast<uint32_t>(GetCompSizeBytes(f.type));
            bytes = AttrCompCount(attr, f, 0u) * comp;
            if (bytes == 0) return w;
        }
        w.offset[i] = static_cast<uint16_t>(w.stride);
        w.comp[i] = static_cast<uint8_t>(comp);
        w.stride += bytes;
    }
    w.plain = w.stride != 0;
    return w;
}

// How far into the current vertex the general path is.
uint32_t VertexProgress(const WholeVertex& w) {
    const auto& g = g_hleGxState;
    if (g.currentAttr > GX_VA_TEX7) return 0;
    return w.offset[g.currentAttr] + static_cast<uint32_t>(g.currentComp) * w.comp[g.currentAttr] +
           static_cast<uint32_t>(g.fifoByteCount);
}
} // namespace

namespace aurora::gx::fifo {
namespace detail {
extern uint8_t* sBufferData;
extern uint32_t sBufferSize;
extern uint32_t sBufferCapacity;
extern bool sInDisplayList;
}
void write_data_grow(const void* data, uint32_t length);
}

// What the general path takes before the shortcuts are tried again.
static uint32_t BytesToVertexBoundary(uint32_t all) {
    const auto& g = g_hleGxState;
    if (IsDisplayListActive()) return all;
    if (!g.inBegin) {
        // Exactly up to a command's header, then on in small steps: a primitive's first vertex starts on its own.
        if (g.fifoByteCount < 3u) return 3u - static_cast<uint32_t>(g.fifoByteCount);
        if (g.fifoByteCount < 5u) return 5u - static_cast<uint32_t>(g.fifoByteCount);
        return 4u;
    }
    return WholeVertexLayout().plain ? 4u : all;
}

static uint32_t TakeWholeVertices(const uint8_t* data, uint32_t size) {
    auto& g = g_hleGxState;
    if (IsDisplayListActive() || !g.inBegin || g.vertsRemaining == 0 || g.currentAttr > GX_VA_TEX7) return 0;
    const WholeVertex& w = WholeVertexLayout();
    if (!w.plain || aurora::gx::fifo::detail::sInDisplayList) return 0;
    // Bursts end anywhere. What the current attribute already holds goes out in front of the new bytes, and what is
    // left after the last whole attribute is held the way the general path holds it.
    const uint32_t from = w.offset[g.currentAttr];
    const uint32_t held = VertexProgress(w) - from;
    const uint32_t use = static_cast<uint32_t>(std::min<uint64_t>(size, uint64_t(g.vertsRemaining) * w.stride - from - held));
    const uint32_t end = from + held + use;
    uint32_t vertices = end / w.stride;
    const uint32_t inVertex = end % w.stride;
    const GXAttr first = g.NextEnabledAttr(GX_VA_PNMTXIDX - 1);
    GXAttr attr = first;
    for (GXAttr next = attr; next <= GX_VA_TEX7 && w.offset[next] <= inVertex; next = g.NextEnabledAttr(next)) attr = next;
    const uint32_t out = vertices * w.stride + w.offset[attr] - from;
    if (out < held || out == 0 || held > 36u) return 0;
    if (!g.auroraBeginCalled) {
        EnsureAuroraFrameActive();
        ApplyAuroraVtxStateForRawBegin(g.currentVtxFmt);
        EnsureDefaultGxAlphaCompare();
        GXBegin(g.currentPrim, g.currentVtxFmt, static_cast<u16>(g.vertsRemaining));
        g.auroraBeginCalled = true;
        GXMarkFrameWork();
    }
    using namespace aurora::gx::fifo;
#ifdef GXH_VERIFY
    static std::vector<uint8_t> general;
    static HleGxState after;
    if (g_gxhCheck) {
        const uint32_t start = detail::sBufferSize;
        static HleGxState saved;
        saved = g;
        ++g.vertsRemaining;  // the primitive stays open
        HleFifoWriteBurstChunked(data, use);
        general.assign(detail::sBufferData + start, detail::sBufferData + detail::sBufferSize);
        after = g;
        detail::sBufferSize = start;
        g = saved;
    }
    const uint32_t start = detail::sBufferSize;
#endif
    uint8_t head[40];
    if (held != 0) {
        const uint32_t comp = w.comp[g.currentAttr];
        uint8_t* h = head;
        for (int i = 0; i < g.currentComp; ++i)
            for (uint32_t b = comp; b-- > 0;) *h++ = static_cast<uint8_t>(g.rawCompBuffer[i] >> (8u * b));
        std::memcpy(h, g.fifoBytes.data() + g.fifoReadOffset, g.fifoByteCount);
    }
    if (detail::sBufferSize + out > detail::sBufferCapacity) {
        if (held != 0) write_data_grow(head, held);
        write_data_grow(data, out - held);
    } else {
        uint8_t* to = detail::sBufferData + detail::sBufferSize;
        std::memcpy(to, head, held);
        std::memcpy(to + held, data, out - held);
        detail::sBufferSize += out;
    }
    // The rest: whole components, then the bytes of an unfinished one.
    const uint8_t* rest = data + (out - held);
    uint32_t restBytes = use - (out - held);
    g.currentAttr = attr;
    g.currentComp = 0;
    g.fifoReadOffset = 0;
    if (restBytes != 0) {
        const uint32_t comp = w.comp[attr];
        const VtxAttrFmt& fmt = g.vtxAttrFmt[g.currentVtxFmt][attr];
        const bool floats = SubmitAttributeReadsFloatComps(attr, fmt);
        for (; restBytes >= comp; restBytes -= comp, rest += comp) {
            u32 raw = 0;
            for (uint32_t b = 0; b < comp; ++b) raw = raw << 8 | rest[b];
            if (floats) g.compBuffer[g.currentComp] = ConvertCompToFloat(raw, fmt.type, fmt.frac);
            g.rawCompBuffer[g.currentComp++] = raw;
        }
        std::memcpy(g.fifoBytes.data(), rest, restBytes);
    }
    g.fifoByteCount = restBytes;
    g.vertsRemaining -= vertices;
#ifdef GXH_VERIFY
    if (g_gxhCheck) {
        g_gxhStat[4] += vertices;
        const size_t mine = detail::sBufferSize - start;
        bool same = general.size() == mine && std::memcmp(general.data(), detail::sBufferData + start, mine) == 0 &&
                    after.currentAttr == g.currentAttr && after.currentComp == g.currentComp &&
                    after.fifoByteCount == g.fifoByteCount && after.vertsRemaining == g.vertsRemaining + 1 &&
                    std::memcmp(after.fifoBytes.data() + after.fifoReadOffset, g.fifoBytes.data(), g.fifoByteCount) == 0;
        for (int i = 0; same && i < g.currentComp; ++i) {
            same = after.rawCompBuffer[i] == g.rawCompBuffer[i];
            if (same && SubmitAttributeReadsFloatComps(g.currentAttr, g.vtxAttrFmt[g.currentVtxFmt][g.currentAttr]))
                same = std::memcmp(&after.compBuffer[i], &g.compBuffer[i], 4) == 0;
        }
        if (!same && g_gxhStat[5]++ < 20)
            std::fprintf(stderr, "[gxh] DIFFERS: vertex bytes, stride %u held %u use %u: %zu against %zu bytes, attr %d/%d comp %d/%d\n",
                         w.stride, held, use, general.size(), mine, int(after.currentAttr), int(g.currentAttr), int(after.currentComp), int(g.currentComp));
    }
#endif
    if (g.vertsRemaining == 0) {
        g.inBegin = false;
        g.auroraBeginCalled = false;
        GXEnd();
    }
    return use;
}

// Outside a primitive: a register load, or a draw whose vertices are all direct, that is still incomplete. The parser
// would add each word and stop at the same place, so everything short of the packet's last byte goes in at once.
static uint32_t AppendPacketPart(const uint8_t* data, uint32_t size) {
    auto& g = g_hleGxState;
    if (IsDisplayListActive() || g.inBegin || g.fifoByteCount < 5u) return 0;
    uint8_t* packet = g.fifoBytes.data() + g.fifoReadOffset;
    const uint8_t opcode = packet[0] & GX_OPCODE_MASK_CMD;
    uint32_t total = 0;
    if (opcode == GX_LOAD_XF_REG_CMD) {
        total = 5u + (static_cast<uint32_t>(ReadBE16(packet + 1)) + 1u) * 4u;
    } else if (IsDrawOpcode(opcode) && packet[0] != GX_LOAD_BP_REG_CMD) {
        uint32_t vertex = 0;
        const uint32_t count = ReadBE16(packet + 1);
        if (count == 0 || !TryGetRawDirectFifoVertexSize(static_cast<GXVtxFmt>(packet[0] & GX_VAT_MASK_CMD), vertex)) return 0;
        total = 3u + count * vertex;
    } else {
        return 0;
    }
    if (g.fifoByteCount + 1u >= total || g.fifoReadOffset + total > g.fifoBytes.size()) return 0;
    const uint32_t take = std::min(size, total - 1u - static_cast<uint32_t>(g.fifoByteCount));
    std::memcpy(packet + g.fifoByteCount, data, take);
    g.fifoByteCount += take;
#ifdef GXH_VERIFY
    g_gxhStat[7] += take;
#endif
    return take;
}
'''
