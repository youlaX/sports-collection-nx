#!/usr/bin/env python3
"""Version 1.1 edits to the staged toolkit that both games need. Run by extra_edits.py; each edit is
skipped when its text is already there, so this file can also be run again on a staged tree:
    python edits_11.py <staged tree, e.g. build/ws-wsr>
"""
import sys
from pathlib import Path

WS = Path(sys.argv[1])
AURORA = "build/wiicompiled-fpscr/aurora-main/lib/"


def edit(rel, marker, *pairs):
    path = WS / rel
    text = path.read_bytes().decode("utf8")
    if marker in text:
        return
    crlf = "\r\n" in text
    text = text.replace("\r\n", "\n")
    for old, new in pairs:
        if text.count(old) != 1:
            sys.exit(f"{rel}: expected once, found {text.count(old)}: {old[:80]!r}")
        text = text.replace(old, new)
    path.write_bytes((text.replace("\n", "\r\n") if crlf else text).encode("utf8"))


# Swordplay's Speed Slice closed after a minute of play (console, 1.0; reproduced on the PC test build): the
# frame's vertex arrays go to a fixed 8 MiB storage buffer, and when a frame needed more the buffer called
# abort(). The game invalidates the vertex cache before every object, so each draw uploaded all its arrays
# again, and the sliced pieces made that grow through the round (1 MiB to 7.4 MiB per frame, then the abort).
edit(AURORA + "gfx/common.cpp", "storage_fits",
     ("  mapBuffer(g_storage, StorageBufferSize);\n",
      "  mapBuffer(g_storage, StorageBufferSize);\n  ++g_storageFrame;\n"),
     ("Range push_storage(const uint8_t* data, size_t length) {\n",
      "// Whether this frame's storage still holds `length` bytes: past the end, push_storage aborts.\n"
      "bool storage_fits(size_t length) {\n"
      "  const size_t align = g_cachedLimits.minStorageBufferOffsetAlignment;\n"
      "  return g_storage.size() + length + align <= StorageBufferSize;\n"
      "}\n"
      "uint64_t storage_frame() { return g_storageFrame; }\n"
      "Range push_storage(const uint8_t* data, size_t length) {\n"),
     ('static Module Log("aurora::gfx");\n',
      'static Module Log("aurora::gfx");\nstatic uint64_t g_storageFrame = 0;  // counts the mappings of g_storage, one a frame\n'))

# 8 MiB was not enough in Slice Mode (console log, 2026-12-26): the draws left out were the broken picture.
edit(AURORA + "gfx/common.hpp", "StorageBufferSize = 33554432",
     ("StorageBufferSize = 8388608;   // 8mb", "StorageBufferSize = 33554432;  // 32mb"),
     ("VertexBufferSize = 3145728;    // 3mb", "VertexBufferSize = 8388608;    // 8mb"),
     ("IndexBufferSize = 2097152;     // 2mb", "IndexBufferSize = 4194304;     // 4mb"))

edit(AURORA + "gfx/common.hpp", "storage_fits",
     ("Range push_storage(const uint8_t* data, size_t length);\n",
      "Range push_storage(const uint8_t* data, size_t length);\n"
      "bool storage_fits(size_t length);\n"
      "uint64_t storage_frame();\n"))

edit(AURORA + "gx/command_processor.cpp", "push_array_once",
     ("""    auto& array = g_gxState.arrays[i];
    if (array.cachedRange.size > 0) {
      ranges.vaRanges[i - GX_VA_POS] = array.cachedRange;
    } else {
      const auto range = gfx::push_storage(static_cast<const uint8_t*>(array.data), array.size);
      ranges.vaRanges[i - GX_VA_POS] = range;
      array.cachedRange = range;
    }
  }
""", """    auto& array = g_gxState.arrays[i];
    if (array.cachedRange.size > 0) {
      ranges.vaRanges[i - GX_VA_POS] = array.cachedRange;
    } else {
      const auto range = push_array_once(array.data, array.size);
      if (range.size == 0) {
        return;  // the frame's storage is full: this draw is left out, not the game
      }
      ranges.vaRanges[i - GX_VA_POS] = range;
      array.cachedRange = range;
    }
  }
"""),
     ("static const CachedIndexTemplate& cached_index_template(GXPrimitive prim, u16 vtxCount) {\n",
      """// A vertex array goes to the frame's storage once, whatever part of it a draw reaches: `size` is only the furthest
// vertex of that draw, and Slice Mode draws hundreds of pieces from one array. The upload is as long as the longest
// use of this frame or the last, and a draw takes its start. What the game writes for the GPU it flushes, and flushes
// are counted per 4 KiB page (guest_write_generation): only pages whose count moved are looked at, and only a real
// change is uploaded again. If the storage is full the draw is skipped instead of aborting.
static gfx::Range push_array_once(const void* data, u32 size) {
  constexpr uintptr_t kPage = 4096;
  struct Upload {
    uint64_t frame = ~0ull;
    u32 offset = 0;
    u32 length = 0;    // bytes uploaded this frame
    u32 longest = 0;   // longest use of this frame
    u32 expected = 0;  // longest use of the last frame that used it
    u32 hashFor = 0;   // frames left in which its pages are hashed: it was flushed between two draws
    bool hashed = false;
    bool changed = false;                 // uploaded again this frame because its bytes changed
    std::vector<u64> counts;  // per page, read before the bytes
    std::vector<u64> sums;    // of counts[0..i]: what one look at pages 0..i gives
    std::vector<HashType> hashes;
  };
  static absl::flat_hash_map<const void*, Upload> uploads;
  static uint64_t frame = ~0ull;
  if (frame != gfx::storage_frame()) {
    frame = gfx::storage_frame();
    if (uploads.size() > 4096) {
      uploads.clear();
    }
  }
  if (data == nullptr || size == 0) {
    return {};
  }
  Upload& up = uploads[data];
  const auto begin = reinterpret_cast<uintptr_t>(data);
  const uintptr_t firstPage = begin & ~(kPage - 1);
  const auto page_start = [&](size_t i) { return i == 0 ? begin : firstPage + i * kPage; };
  const auto page_end = [&](size_t i, u32 length) { return std::min<uintptr_t>(firstPage + (i + 1) * kPage, begin + length); };
  const auto last_page = [&](u32 length) { return static_cast<size_t>((begin + length - 1 - firstPage) / kPage); };

  if (up.frame != frame) {
    up.frame = frame;
    up.expected = up.longest;
    up.longest = 0;
    up.length = 0;
    up.changed = false;
    if (up.hashFor != 0) {
      --up.hashFor;
    }
  }
  up.longest = std::max(up.longest, size);

  if (size <= up.length) {
    const size_t last = last_page(size);
    if (guest_write_generation_matches(up.sums[last], guest_write_generation(data, size))) {
      return {up.offset, size};
    }
    up.hashFor = 32;
    bool same = up.hashed;
    for (size_t i = 0; same && i <= last; ++i) {
      const uintptr_t at = page_start(i);
      const size_t length = page_end(i, up.length) - at;
      const auto* bytes = reinterpret_cast<const void*>(at);
      const u64 count = guest_write_generation(bytes, length);
      if (!guest_write_generation_matches(up.counts[i], count)) {
        same = xxh3_hash_s(bytes, length) == up.hashes[i];
        up.counts[i] = count;  // only kept if the page is the same: otherwise all of it is uploaded again
      }
    }
    if (same) {
      u64 sum = 0;
      for (size_t i = 0; i < up.counts.size(); ++i) {
        sum += up.counts[i];
        up.sums[i] = sum;
      }
      return {up.offset, size};
    }
    up.changed = true;
  }

  // The first upload takes all that the last frame used; one that grows, or whose bytes changed, at most doubles.
  u32 length = std::max(up.expected, up.longest);
  if (up.length != 0) {
    length = std::max<u32>(size, static_cast<u32>(std::min<u64>(length, static_cast<u64>(up.changed ? size : up.length) * 2)));
  }
  if (!gfx::storage_fits(length)) {
    length = size;
  }
  if (!gfx::storage_fits(length)) {
    static uint32_t skipped = 0;
    if (skipped++ < 5 || skipped % 10000 == 0) {
      std::fprintf(stderr, "[gx] vertex storage full this frame: draw skipped (%u bytes, %u so far)\\n", size, skipped);
    }
    up.length = 0;
    return {};
  }
  const size_t pages = last_page(length) + 1;
  up.counts.resize(pages);
  up.sums.resize(pages);
  up.hashes.resize(pages);
  up.hashed = up.hashFor != 0;
  u64 sum = 0;
  // Count, then hash, then copy: a write in between costs another look, never a missed one.
  for (size_t i = 0; i < pages; ++i) {
    const uintptr_t at = page_start(i);
    const size_t bytes = page_end(i, length) - at;
    up.counts[i] = guest_write_generation(reinterpret_cast<const void*>(at), bytes);
    sum += up.counts[i];
    up.sums[i] = sum;
    if (up.hashed) {
      up.hashes[i] = xxh3_hash_s(reinterpret_cast<const void*>(at), bytes);
    }
  }
  up.offset = gfx::push_storage(static_cast<const uint8_t*>(data), length).offset;
  up.length = length;
  return {up.offset, size};
}

static const CachedIndexTemplate& cached_index_template(GXPrimitive prim, u16 vtxCount) {\n"""))

# The pipeline only depends on an array's stride and byte order: another address or length needs new bindings, not
# the pipeline's description built and hashed again (2-player tennis: 1 in 6 of the bytes hashed).
edit(AURORA + "gx/command_processor.cpp", "const bool orderChanged = array.le != le;",
     ("""      array.data = newData;
      array.size = arraySize;
      array.le = le;
      // Only drop the cached upload when the backing array actually changes.
      array.cachedRange = {};
      mark_pipeline_state_dirty();
""", """      const bool orderChanged = array.le != le;
      array.data = newData;
      array.size = arraySize;
      array.le = le;
      // Only drop the cached upload when the backing array actually changes.
      array.cachedRange = {};
      if (orderChanged) {
        mark_pipeline_state_dirty();
      } else {
        g_gxState.stateDirty = true;
      }
"""))
