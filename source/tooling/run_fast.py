"""Less work for the graphics worker with two players (extra_edits.py, after gxw_fast.py; both games).

From the console recordings of 2026-12-26 (table tennis for two): 750 display lists a frame, each a row of short strips,
and every strip went through the whole draw path; 4.5% of the thread's time waited for the lock the renderer holds
while it submits a frame; screen copies made new images in the middle of the game.

1. Strips, fans, triangles and quads that follow each other with the same vertex format join the draw before them in one
   loop: the vertices are copied and the indices written straight into the frame's buffers. The bytes are the same as
   from the one-by-one path, which still handles everything out of the ordinary (and the first primitive of a draw).
2. A copy target that is free again is used for any copy of the same size and format, not only for the same address, and
   it outlives the game flushing that address. Targets free for 300 copies' frames are given back.
   Every copy gets a number of its own, so a picture converted from an earlier use of the image is never taken for it.
3. Taking and giving back a reference to a bind group needs no lock unless it is the last (as for textures and views).
4. The texture budget is only added up when an image was made since the last time it was found to be kept.

And on the game's thread, from the same recordings (about 7% of its work):

5. The game's calls that only set graphics state saved and restored 36 registers each time, for functions that take
   plain numbers, queue a command and never touch those registers (kSimple). They are called straight.
6. What a queued call carries is copied with fixed-size moves instead of the C library's memmove.
"""
import re
import sys

FB = "dolphin/gx/GXFrameBuffer.cpp"
CP = "gx/command_processor.cpp"


# Each read in full: no CpuContext, no call back into the game, no waiting for another of the game's threads. Not here:
# display lists, Begin, DrawDone, copies and anything of the threads, messages or sound.
SIMPLE = """GX__SetArray GX__LoadTexMtxImm GX__SetColorUpdate GX__SetDstAlpha GX__SetAlphaUpdate GX__SetFog GX__LoadPosMtxIndx
GX__SetZCompLoc GX__SetScissorBoxOffset GX__SetZMode GX__LoadNrmMtxImm GX__SetAlphaCompare GX__SetScissor GX__SetViewport
GX__SetProjectionv GX__SetDither GX__SetChanAmbColor GX__SetChanMatColor GX__LoadNrmMtxIndx3x3 GX__SetTevColor GX__PixModeSync
GX__SetCopyFilter GX__SetTexCoordScaleManually GX__LoadLightObjImm GX__SetTexCopySrc GX__SetIndTexMtx GX__SetCopyClamp
GX__SetTexCopyDst GX__SetTexCoordBias GX__SetClipMode GX__EnableTexOffsets GX__SetIndTexCoordScale GX__SetProjection
GX__SetIndTexOrder GX__SetCoPlanar GX__SetZTexture GX__SetPixelFmt PPCSync LCQueueWait_HLE""".split()


def game_thread(edit, ws):
    runtime = "build/wiicompiled-fpscr/runtime/"
    text = "".join(p.read_text("utf8", "replace") for d in ("gx", "os") for p in sorted((ws / runtime / "src/hle" / d).glob("*.cpp")))
    addresses = {}
    for name in SIMPLE:
        found = set(re.findall(r'extern "C" void ' + name + r"_([0-9a-fA-F]{8})\((?!CpuContext\* \w)", text))
        if not found:
            sys.exit(f"run_fast.py: {name}: no definition found")
        addresses.update((int(a, 16), name) for a in found)  # SetArray has a second one that calls the first
    cases = "".join(f"        case 0x{a:08X}u:  // {n}\n" for a, n in sorted(addresses.items()))
    edit(runtime + "include/abi_bridge.h",
         ("using DirectCpuRawInvoker = void (*)(CpuContext*);\n",
          "using DirectCpuRawInvoker = void (*)(CpuContext*);\n"
          "// Native functions that only queue a graphics command: nothing they run can change r14-r31 or f14-f31.\n"
          "constexpr bool IsSimpleNativeTarget(uint32_t address) {\n    switch (address) {\n" + cases +
          "            return true;\n        default:\n            return false;\n    }\n}\n"),
         ("                       NonvolatileFprGuardMaskFor(info) == 0 &&\n"
          "                       !ShouldPreserveNonvolatileGprsForRawCpuCall(info);\n",
          "                       ((IsSimpleNativeTarget(Target) && info->kind == FunctionKind::Native) ||\n"
          "                        (NonvolatileFprGuardMaskFor(info) == 0 &&\n"
          "                         !ShouldPreserveNonvolatileGprsForRawCpuCall(info)));\n"))
    edit(runtime + "src/hle/gx/gx_hle_thread.cpp",
         ("inline void CopyCallPayload(void* out, const void* in, uint32_t size) {\n",
          """inline void CopyCallPayload(void* out, const void* in, uint32_t size) {
    // The first and the last bytes, which overlap in between: exactly `size` bytes read and written.
    auto* to = static_cast<uint8_t*>(out);
    const auto* from = static_cast<const uint8_t*>(in);
    if (size >= 16 && size <= 64) {
        using Block = uint8_t __attribute__((vector_size(16), aligned(1), may_alias));
        const auto load = [&](uint32_t at) { return *reinterpret_cast<const Block*>(from + at); };
        const auto store = [&](uint32_t at, Block b) { *reinterpret_cast<Block*>(to + at) = b; };
        const Block first = load(0), last = load(size - 16);
        if (size > 32) {
            const Block second = load(16), third = load(size - 32);
            store(16, second);
            store(size - 32, third);
        }
        store(0, first);
        store(size - 16, last);
        return;
    }
    if (size >= 4 && size < 16) {
        using Eight = uint64_t __attribute__((aligned(1), may_alias));
        using Four = uint32_t __attribute__((aligned(1), may_alias));
        if (size >= 8) {
            const uint64_t first = *reinterpret_cast<const Eight*>(from), last = *reinterpret_cast<const Eight*>(from + size - 8);
            *reinterpret_cast<Eight*>(to) = first;
            *reinterpret_cast<Eight*>(to + size - 8) = last;
        } else {
            const uint32_t first = *reinterpret_cast<const Four*>(from), last = *reinterpret_cast<const Four*>(from + size - 4);
            *reinterpret_cast<Four*>(to) = first;
            *reinterpret_cast<Four*>(to + size - 4) = last;
        }
        return;
    }
"""))
    print(f"game thread: {len(addresses)} simple graphics calls without register copies, queued calls copied inline")


def apply(edit, au, ws):
    game_thread(edit, ws)
    # 1.
    edit(au + "gfx/common.hpp",
         ("  [[nodiscard]] bool empty() const noexcept { return m_length == 0; }\n",
          "  [[nodiscard]] bool empty() const noexcept { return m_length == 0; }\n"
          "  [[nodiscard]] size_t room() const noexcept { return m_data != nullptr ? m_capacity - m_length : 0; }\n"
          "  void grow_within_room(size_t size) noexcept { m_length += size; }  // the bytes are written already\n"),
         ("Range push_offset_indices(ArrayRef<uint16_t> indices, uint16_t base);\n",
          """Range push_offset_indices(ArrayRef<uint16_t> indices, uint16_t base);
// A row of primitives of one vertex format, appended to the draw whose ranges end where the buffers do.
struct PrimitiveRun {
  uint32_t pos = 0;         // where the first command that was not taken starts
  uint32_t primitives = 0;  // 0: nothing was done
  uint32_t vertices = 0;
  uint32_t vertexBytes = 0;
  uint32_t indices = 0;
};
PrimitiveRun push_primitive_run(const uint8_t* data, uint32_t pos, uint32_t size, uint8_t vat, uint32_t vtxSize,
                                uint32_t base, uint32_t vertEnd, uint32_t idxEnd, bool bigEndian);
"""))
    edit(au + "gfx/common.cpp",
         ("Range push_uniform(const uint8_t* data, size_t length) {\n",
          """__attribute__((always_inline)) static inline void copy_vertices(uint8_t* dst, const uint8_t* src, size_t n) {
  typedef uint8_t Sixteen __attribute__((vector_size(16)));
  if (n < 16) {
    std::memcpy(dst, src, n);
    return;
  }
  Sixteen v;
  size_t i = 0;
  for (; i + 16 <= n; i += 16) {
    std::memcpy(&v, src + i, 16);
    std::memcpy(dst + i, &v, 16);
  }
  if (i != n) {  // the last sixteen, some of them again
    std::memcpy(&v, src + n - 16, 16);
    std::memcpy(dst + n - 16, &v, 16);
  }
}

// The indices of prepare_idx_template (command_processor.cpp) with `base` added. base + count is at most 65536.
__attribute__((always_inline)) static inline uint8_t* write_indices(uint8_t* out, uint8_t kind, uint32_t base, uint32_t count) {
  const auto put = [&out](uint32_t index) {
    const auto value = static_cast<uint16_t>(index);
    std::memcpy(out, &value, 2);
    out += 2;
  };
  const auto put4 = [&out](uint32_t a, uint32_t b, uint32_t c, uint32_t d) {
    const uint64_t value = uint64_t{a & 0xffffu} | uint64_t{b & 0xffffu} << 16 | uint64_t{c & 0xffffu} << 32 |
                           uint64_t{d & 0xffffu} << 48;
    std::memcpy(out, &value, 8);
    out += 8;
  };
  const auto put2 = [&out](uint32_t a, uint32_t b) {
    const uint32_t value = (a & 0xffffu) | (b & 0xffffu) << 16;
    std::memcpy(out, &value, 4);
    out += 4;
  };
  const uint32_t end = base + count;
  if (kind <= 0x88) {  // quads: every started one is complete
    for (uint32_t v = base; v < end; v += 4) {
      put4(v, v + 1, v + 2, v + 2);
      put2(v + 3, v);
    }
    return out;
  }
  if (kind == 0x90) {  // triangles
    uint32_t v = base;
    for (; v + 4 <= end; v += 4) put4(v, v + 1, v + 2, v + 3);
    for (; v < end; ++v) put(v);
    return out;
  }
  uint32_t v = base;
  for (; v < end && v < base + 3; ++v) put(v);
  if (kind == 0x98) {  // strip: the fourth vertex turns the other way, the fifth does not, and so on
    for (; v + 2 <= end; v += 2) {
      put4(v - 1, v - 2, v, v - 1);
      put2(v, v + 1);
    }
    if (v < end) {
      put2(v - 1, v - 2);
      put(v);
    }
    return out;
  }
  for (; v < end; ++v) {  // fan
    put2(base, v - 1);
    put(v);
  }
  return out;
}

PrimitiveRun push_primitive_run(const uint8_t* data, uint32_t pos, uint32_t size, uint8_t vat, uint32_t vtxSize,
                                uint32_t base, uint32_t vertEnd, uint32_t idxEnd, bool bigEndian) {
  PrimitiveRun run{.pos = pos};
  if (vtxSize == 0 || vertEnd != g_verts.size() || idxEnd != g_indices.size()) {
    return run;
  }
  uint8_t* const vertStart = g_verts.data() + g_verts.size();
  uint8_t* const idxStart = g_indices.data() + g_indices.size();
  uint8_t* vert = vertStart;
  uint8_t* idx = idxStart;
  size_t vertRoom = g_verts.room();
  size_t idxRoom = g_indices.room();
  const uint32_t first = base;
  while (size - pos >= 3) {
    const uint8_t cmd = data[pos];
    const uint8_t kind = cmd & 0xF8;
    if ((cmd & 7) != vat || kind < 0x80 || kind > 0xA0) {
      break;
    }
    const uint32_t count = bigEndian ? uint32_t{data[pos + 1]} << 8 | data[pos + 2]
                                     : uint32_t{data[pos + 2]} << 8 | data[pos + 1];
    const uint32_t bytes = count * vtxSize;
    const uint32_t reach = kind <= 0x88 ? (count + 3u) & ~3u : count;
    const uint32_t indexCount = kind <= 0x88 ? (count + 3u) / 4u * 6u
                                : kind == 0x90 || count <= 3 ? count
                                                             : 3u + (count - 3u) * 3u;
    if (count == 0 || base + reach > 65536u || bytes > size - pos - 3 || bytes > vertRoom || indexCount * 2 > idxRoom) {
      break;
    }
    copy_vertices(vert, data + pos + 3, bytes);
    idx = write_indices(idx, kind, base, count);
    vert += bytes;
    vertRoom -= bytes;
    idxRoom -= indexCount * 2;
    base += count;
    pos += 3 + bytes;
    ++run.primitives;
  }
  run.pos = pos;
  run.vertices = base - first;
  run.vertexBytes = static_cast<uint32_t>(vert - vertStart);
  run.indices = static_cast<uint32_t>(idx - idxStart) / 2;
  g_verts.grow_within_room(run.vertexBytes);
  g_indices.grow_within_room(run.indices * 2);
  return run;
}

Range push_uniform(const uint8_t* data, size_t length) {
"""))
    edit(au + CP,
         ("  // Push raw vertex data to buffer\n  const uint8_t* vertices = data + pos;\n",
          """  // The next primitives of the same draw, all in one go.
  if (!g_gxState.stateDirty && !s_lastDrawRecordedInterpolation && prim != GX_LINES && prim != GX_LINESTRIP &&
      prim != GX_POINTS) LIKELY {
    static_assert(GX_DRAW_QUADS == 0x80 && GX_DRAW_TRIANGLES == 0x90 && GX_DRAW_TRIANGLE_STRIP == 0x98 &&
                  GX_DRAW_TRIANGLE_FAN == 0xA0 && CP_VAT_MASK == 7 && CP_OPCODE_MASK == 0xF8);
    auto* lastDraw = gfx::get_last_draw_command<DrawData>();
    if (lastDraw != nullptr && lastDraw->instanceCount == 1) {
      const auto run = gfx::push_primitive_run(data, pos - 3, size, static_cast<u8>(fmt), vtxSize, lastDraw->vtxCount,
                                               lastDraw->vertRange.offset + lastDraw->vertRange.size,
                                               lastDraw->idxRange.offset + lastDraw->idxRange.size, bigEndian);
      if (run.primitives != 0) {
        lastDraw->vertRange.size += run.vertexBytes;
        lastDraw->idxRange.size += run.indices * 2;
        lastDraw->vtxCount += run.vertices;
        lastDraw->indexCount += run.indices;
        gfx::g_mergedDrawCallCount += run.primitives;
        pos = run.pos;
        return true;
      }
    }
  }
  // Push raw vertex data to buffer
  const uint8_t* vertices = data + pos;
"""))
    # 2.
    edit(au + FB,
         ("  u32 scaledHeight = 0;\n  aurora::gfx::TextureHandle handle;\n};\n",
          "  u32 scaledHeight = 0;\n  aurora::gfx::TextureHandle handle;\n"
          "  bool idle = false;  // seen free, first in frame idleSince\n  u32 idleSince = 0;\n};\n"),
         ("  // Keep only a few reusable copy targets per destination.\n"
          "constexpr size_t kCopyTexturePoolPerKey = 3;\n"
          "constexpr size_t kSmallCopyTexturePoolPerKey = 16;  // up to 256x256: at most 4 MiB a target\n",
          "// The pool holds what was in use at the same time in the last few seconds, no more.\n"
          "constexpr u32 kCopyTextureIdleFrames = 300;\nconstexpr size_t kCopyTexturePoolLimit = 256;\n"
          "u32 g_copyRevision = 0;  // of the last copy; no two copies share one\n"),
         ("""  size_t sameKey = 0;
  for (auto it = g_copyTexturePool.begin(); it != g_copyTexturePool.end();) {
    if (!(it->key == key)) {
      ++it;
      continue;
    }
    // Discard retired targets when their internal resolution changes.
    if ((it->scaledWidth != width || it->scaledHeight != height) && it->handle.use_count() <= 1) {
      it = g_copyTexturePool.erase(it);
      continue;
    }
    ++sameKey;
    if (it->scaledWidth == width && it->scaledHeight == height && it->handle.use_count() == 1) {
      return it->handle;
    }
    ++it;
  }

  auto handle = create_copy_texture(width, height, texCopyFmt);
  if (sameKey < (width * height <= 256u * 256u ? kSmallCopyTexturePoolPerKey : kCopyTexturePoolPerKey)) {
    g_copyTexturePool.push_back({key, width, height, handle});
  }
  return handle;
""", """  // First a free target of this very destination, else one of any other that was free before this frame began.
  const u32 frame = aurora::gfx::current_frame();
  constexpr size_t kNone = ~size_t{0};
  size_t own = kNone;
  size_t other = kNone;
  for (size_t i = 0; i < g_copyTexturePool.size();) {
    auto& entry = g_copyTexturePool[i];
    if (entry.handle.use_count() != 1) {
      entry.idle = false;
      ++i;
      continue;
    }
    if (!entry.idle) {
      entry.idle = true;
      entry.idleSince = frame;
    }
    const bool sameSize = entry.scaledWidth == width && entry.scaledHeight == height;
    // Give back what nothing has needed for a while, and what has another internal resolution now.
    if (frame - entry.idleSince > kCopyTextureIdleFrames || (entry.key == key && !sameSize)) {
      if (i + 1 != g_copyTexturePool.size()) {
        entry = std::move(g_copyTexturePool.back());
      }
      g_copyTexturePool.pop_back();
      continue;  // (own and other are before i, so they stay where they are)
    }
    if (sameSize && entry.key.format == texCopyFmt) {
      if (own == kNone && entry.key == key) {
        own = i;
      } else if (other == kNone && entry.idleSince != frame) {
        other = i;
      }
    }
    ++i;
  }
  if (const size_t found = own != kNone ? own : other; found != kNone) {
    auto& entry = g_copyTexturePool[found];
    entry.key = key;
    entry.idle = false;
    return entry.handle;
  }

  auto handle = create_copy_texture(width, height, texCopyFmt);
  if (g_copyTexturePool.size() < kCopyTexturePoolLimit) {
    g_copyTexturePool.push_back({key, width, height, handle});
  }
  return handle;
"""),
         ("  std::erase_if(g_copyTexturePool, [dest](const CopyTexturePoolEntry& entry) { return entry.key.dest == dest; });\n",
          "  // The images of one destination stay: they are free for the next copy of their size.\n"),
         ("  ++handle.revision;\n",
          "  if (++g_copyRevision == 0) {\n    g_copyRevision = 1;\n  }\n  handle.revision = g_copyRevision;\n"))
    # 3. The backend's own group lives exactly as long as the shadow, which counts for both.
    lock = "    std::lock_guard<std::recursive_mutex> apiLock(kartpad_deko_object_mutex());\n"
    edit("switch/deko/aurora/dk_objects.cpp",
         ("void __wrap_wgpuBindGroupAddRef(WGPUBindGroup group) {\n" + lock + "    kartpad_deko_group_ref(group, 1);\n",
          "void __wrap_wgpuBindGroupAddRef(WGPUBindGroup group) {\n"),
         ("void __wrap_wgpuBindGroupRelease(WGPUBindGroup group) {\n" + lock,
          "void __wrap_wgpuBindGroupRelease(WGPUBindGroup group) {\n"
          "    if (drop_shared(find(g_bindGroups, group))) {\n"
          "        __real_wgpuBindGroupRelease(group);\n        return;\n    }\n" + lock))
    # 4.
    edit(au + "gfx/texture.hpp",
         ("constexpr u32 InvalidTextureFormat = -1;\n",
          "constexpr u32 InvalidTextureFormat = -1;\ninline std::atomic<uint32_t> g_texturesMade{0};\n"),
         ("  , mipCount(mipCount)\n  , gxFormat(gxFormat) {}\n",
          "  , mipCount(mipCount)\n  , gxFormat(gxFormat) {\n    g_texturesMade.fetch_add(1, std::memory_order_relaxed);\n  }\n"),
         ("#include <utility>\n", "#include <atomic>\n#include <utility>\n"))
    edit(au + "gx/gx.cpp",
         ("static void enforce_static_texture_budget(u64 revision) noexcept {\n",
          "static void enforce_static_texture_budget(u64 revision) noexcept {\n"
          "  // Within the budget before and no image made since: still within it.\n"
          "  static bool within = false;\n  static u32 madeThen = 0;\n"
          "  const u32 made = gfx::g_texturesMade.load(std::memory_order_relaxed);\n"
          "  if (within && made == madeThen) {\n    return;\n  }\n  within = false;\n"),
         ("  if (total <= kStaticTextureBudgetBytes) {\n    return;\n",
          "  if (total <= kStaticTextureBudgetBytes) {\n    within = true;\n    madeThen = made;\n    return;\n"))
    print("graphics worker: rows of primitives, shared copy targets, bind group references without the lock")
