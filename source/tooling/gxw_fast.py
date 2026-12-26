"""Less work for the graphics worker (extra_edits.py, both games), from the console recordings of 2026-12-26:
Speed Slice spent 23% of it hashing vertex arrays, tennis for two 7% hashing textures again and 10% on copies.

1. A copy that only refreshes a target the game copied to before no longer forgets which textures are not copies:
   that answer depends on the set of targets (address, size, format), not on what they hold.
2. A small copy target has up to 16 images to take turns with instead of 3, so none is made in the middle of a frame
   (each cost an image, its bindings, and a wait for the lock the frame worker holds).
3. A texture whose memory was written is checked again only where it was written (4 KiB pages), once it has proved to
   hold the same picture.
4. The binding that shows a finished frame is kept while its image and sampler are the same.

5. All of the game's memory has write counts (see the note at the hooks below).
6. A copy looks for older targets at the same address only when its own target is new, instead of walking all of them.
7. The pipeline lookup clears only the TEV stages the last material used and finds its slot with the CPU's CRC
   instructions; the full comparison that decides is the same.
8. A texture binding that already shows the right texture is not assigned again (two atomic counts each), a copy already
   marked as used this frame is not looked up again, and the group of bindings made last frame is reused this frame.

The vertex arrays themselves are in edits_11.py (push_array_once).
"""

GX = "gx/gx.cpp"
RT = "build/wiicompiled-fpscr/runtime/"
FB = "dolphin/gx/GXFrameBuffer.cpp"


def apply(edit, au):
    edit(au + FB,
         ("  // Keep one live copy per destination and retire stale GPU textures.\n",
          "  bool newTarget = false;  // the set of copy targets changes\n"
          "  // Keep one live copy per destination and retire stale GPU textures.\n"),
         ("      g_gxState.copyTextureCache.erase(cacheIt++);\n    } else {\n",
          "      g_gxState.copyTextureCache.erase(cacheIt++);\n      newTarget = true;\n    } else {\n"),
         ("  if (it == g_gxState.copyTextureCache.end()) {\n",
          "  if (it == g_gxState.copyTextureCache.end()) {\n    newTarget = true;\n"),
         ("  aurora::gx::notify_copy_texture_created();\n  g_gxState.copyTextures[dest] = handle;\n",
          "  auto& live = g_gxState.copyTextures[dest];\n"
          "  if (newTarget || !live.handle || live.width != handle.width || live.height != handle.height ||\n"
          "      live.format != handle.format) {\n"
          "    aurora::gx::notify_copy_texture_created();\n"
          "  }\n"
          "  live = handle;\n"),
         ("constexpr size_t kCopyTexturePoolPerKey = 3;\n",
          "constexpr size_t kCopyTexturePoolPerKey = 3;\n"
          "constexpr size_t kSmallCopyTexturePoolPerKey = 16;  // up to 256x256: at most 4 MiB a target\n"),
         ("  if (sameKey < kCopyTexturePoolPerKey) {\n",
          "  if (sameKey < (width * height <= 256u * 256u ? kSmallCopyTexturePoolPerKey : kCopyTexturePoolPerKey)) {\n"))
    edit(au + GX,
         ("  u32 sourceSize = 0;\n  u64 validationRevision = 0;\n  u64 sourceGeneration = kGuestWriteUntracked;\n};\n",
          """  u32 sourceSize = 0;
  u64 validationRevision = 0;
  u64 sourceGeneration = kGuestWriteUntracked;
  // Written but found unchanged before: from the second time on, each 4 KiB page has its own write count and hash.
  struct Page {
    u64 generation;
    u64 digest;
  };
  bool provedOnce = false;
  u32 flushedSame = 0;  // looks that found pages flushed and none changed
  u32 trusted = 0;      // looks answered by the write count alone
  std::vector<Page> pages{};
};
"""),
         ("static bool validate_static_texture_source_entry(const StaticTextureKey& key,\n",
          """// Whether the texture still holds what was uploaded, reading only the pages written since the last look.
static bool source_matches_by_page(const void* data, u32 size, StaticTextureSourceEntry& entry) noexcept {
  constexpr uintptr_t kPage = 4096;
  if (data == nullptr || size != entry.sourceSize) {
    return false;
  }
  if (!entry.provedOnce || size < 4 * kPage) {
    entry.provedOnce = true;
    return digest_source_bytes(data, size) == entry.digest;
  }
  const auto begin = reinterpret_cast<uintptr_t>(data);
  const auto end = begin + size;
  const bool first = entry.pages.empty();
  size_t i = 0;
  u32 same = 0;
  for (uintptr_t at = begin; at < end; ++i) {
    const uintptr_t next = std::min<uintptr_t>((at & ~(kPage - 1)) + kPage, end);
    const auto* bytes = reinterpret_cast<const void*>(at);
    const size_t length = next - at;
    // The count is read before the bytes: a write in between costs another look, never a missed one.
    const u64 generation = guest_write_generation(bytes, length);
    if (first) {
      entry.pages.push_back({generation, digest_source_bytes(bytes, length)});
    } else if (auto& page = entry.pages[i]; !guest_write_generation_matches(page.generation, generation)) {
      if (digest_source_bytes(bytes, length) != page.digest) {
        return false;
      }
      page.generation = generation;
      ++same;
    }
    at = next;
  }
  // The pages are only worth something if together they are the uploaded picture, looked at after them.
  if (first && digest_source_bytes(data, size) != entry.digest) {
    entry.pages.clear();
    return false;
  }
  // Which textures the game keeps flushing without a change: a few lines for the log, nothing else depends on it.
  static u32 told = 0;
  if (same != 0 && ++entry.flushedSame == 600 && told < 24) {
    ++told;
    std::fprintf(stderr, "[gx] texture %p (%u bytes): flushed 600 times unchanged, %u of %zu pages this time\\n", data, size,
                 same, entry.pages.size());
  }
  return true;
}

static bool validate_static_texture_source_entry(const StaticTextureKey& key,
"""),
         ("  if (dataSize == entry.sourceSize && guest_write_generation_matches(entry.sourceGeneration, generation)) {\n",
          """  if (dataSize == entry.sourceSize && guest_write_generation_matches(entry.sourceGeneration, generation)) {
    // Every 64th time the picture is read anyway: a write that came without a flush heals in about a second, and the
    // log says so. The address spreads the reads over the frames.
    if (((++entry.trusted + (reinterpret_cast<uintptr_t>(key.data) >> 5)) & 63u) == 0 &&
        digest_source_bytes(key.data, dataSize) != entry.digest) {
      static u32 told = 0;
      if (told < 8) {
        ++told;
        std::fprintf(stderr, "[gx] texture %p (%u bytes) changed without a flush\\n", key.data, dataSize);
      }
      return false;
    }
"""),
         ("  if (!source_matches_digest(key.data, dataSize, entry.digest, entry.sourceSize)) {\n",
          "  if (!source_matches_by_page(key.data, dataSize, entry)) {\n"),
         ("  g_gxState.displayCopyBindGroup = webgpu::create_copy_bind_group(g_gxState.displayCopyTexture->sampleTextureView,\n"
          "                                                                  webgpu::present_source().sampler);\n",
          """  // Both are held by the binding, so an address cannot come back as another image or sampler.
  static WGPUTextureView boundView = nullptr;
  static WGPUSampler boundSampler = nullptr;
  const auto& view = g_gxState.displayCopyTexture->sampleTextureView;
  const auto& sampler = webgpu::present_source().sampler;
  if (!g_gxState.displayCopyBindGroup || boundView != view.Get() || boundSampler != sampler.Get()) {
    g_gxState.displayCopyBindGroup = webgpu::create_copy_bind_group(view, sampler);
    boundView = view.Get();
    boundSampler = sampler.Get();
  }
"""))
    edit(au + GX,
         ("  u32 textureSize = 0;\n  u32 tlutSize = 0;\n", "  u32 textureSize = 0;\n  u32 tlutSize = 0;\n  u32 trusted = 0;  // as above\n"),
         ("  const bool skippable = textureDataSize == entry.textureSize &&",
          "  const bool skippable = ((++entry.trusted + (reinterpret_cast<uintptr_t>(key.texture.data) >> 5)) & 63u) != 0 &&\n"
          "                         textureDataSize == entry.textureSize &&"))
    # 6. Every target enters the cache right after this loop, so an address never has two.
    edit(au + FB,
         ("  for (auto cacheIt = g_gxState.copyTextureCache.begin(); cacheIt != g_gxState.copyTextureCache.end();) {\n",
          "  auto it = g_gxState.copyTextureCache.find(key);\n"
          "  for (auto cacheIt = it != g_gxState.copyTextureCache.end() ? it : g_gxState.copyTextureCache.begin();\n"
          "       it == g_gxState.copyTextureCache.end() && cacheIt != g_gxState.copyTextureCache.end();) {\n"),
         ("  auto it = g_gxState.copyTextureCache.find(key);\n  if (it == g_gxState.copyTextureCache.end()) {\n    newTarget = true;\n",
          "  if (it == g_gxState.copyTextureCache.end()) {\n    newTarget = true;\n"))
    # 7.
    edit(au + "gx/command_processor.cpp",
         ("static const CachedPipelineState& cached_pipeline_state(const PipelineConfig& config) {\n",
          """// Finds the slot only: the configs are compared in full afterwards.
static HashType slot_hash(const u8* a, size_t aBytes, const u8* b, size_t bBytes) {
#if defined(__ARM_FEATURE_CRC32)
  u32 lane[4] = {0x9E3779B9u, 0x7F4A7C15u, 0xF39CC060u, 0x5CEDC834u};
  const auto eat = [&lane](const u8* p, size_t n) {
    u32 l0 = lane[0], l1 = lane[1], l2 = lane[2], l3 = lane[3];
    u64 w[4];
    for (; n >= 32; n -= 32, p += 32) {
      std::memcpy(w, p, 32);
      l0 = __crc32cd(l0, w[0]);
      l1 = __crc32cd(l1, w[1]);
      l2 = __crc32cd(l2, w[2]);
      l3 = __crc32cd(l3, w[3]);
    }
    if (n != 0) {
      std::memset(w, 0, 32);
      std::memcpy(w, p, n);
      l0 = __crc32cd(l0, w[0]);
      l1 = __crc32cd(l1, w[1]);
      l2 = __crc32cd(l2, w[2]);
      l3 = __crc32cd(l3, w[3]);
    }
    lane[0] = l0, lane[1] = l1, lane[2] = l2, lane[3] = l3;
  };
  eat(a, aBytes);
  eat(b, bBytes);
  const u64 x = ((static_cast<u64>(lane[0]) << 32) | lane[1]) * 0x9E3779B97F4A7C15ull;
  const u64 y = ((static_cast<u64>(lane[2]) << 32) | lane[3]) * 0xC2B2AE3D27D4EB4Full;
  const u64 h = x ^ ((y << 29) | (y >> 35));
  return static_cast<HashType>(h ^ (h >> 32));
#else
  return xxh3_hash_s(a, aBytes) ^ (xxh3_hash_s(b, bBytes) * 0x100000001B3ull);
#endif
}

static const CachedPipelineState& cached_pipeline_state(const PipelineConfig& config) {
"""),
         ("      xxh3_hash_s(bytes, prefixBytes, static_cast<HashType>(gfx::ShaderType::GX)) ^\n"
          "      (xxh3_hash_s(bytes + kSuffixOffset, suffixBytes, 0x9E3779B97F4A7C15ull) * 0x100000001B3ull);\n",
          "      slot_hash(bytes, prefixBytes, bytes + kSuffixOffset, suffixBytes);\n"),
         ("  PipelineConfig config{};\n  populate_pipeline_config(config, prim, fmt);\n",
          """  // As a new PipelineConfig each time: the stages past the last material's are still untouched.
  constexpr size_t kStages = offsetof(PipelineConfig, shaderConfig) + offsetof(ShaderConfig, tevStages);
  constexpr size_t kAfter = offsetof(PipelineConfig, shaderConfig) + offsetof(ShaderConfig, tevStageCount);
  static const PipelineConfig blank{};
  static PipelineConfig config{};
  static u32 usedStages = 0;
  std::memcpy(static_cast<void*>(&config), &blank, kStages + usedStages * sizeof(TevStage));
  std::memcpy(reinterpret_cast<u8*>(&config) + kAfter, reinterpret_cast<const u8*>(&blank) + kAfter,
              sizeof(PipelineConfig) - kAfter);
  populate_pipeline_config(config, prim, fmt);
  usedStages = std::min<u32>(config.shaderConfig.tevStageCount, MaxTevStages);
"""),
         ("#include <absl/container/flat_hash_map.h>\n",
          "#include <absl/container/flat_hash_map.h>\n#if defined(__ARM_FEATURE_CRC32)\n#include <arm_acle.h>\n#endif\n"))
    # 8.
    edit(au + GX,
         ("        textureBind = entry.binding;\n",
          "        if (textureBind.ref == entry.binding.ref) {\n"
          "          textureBind.texObj = entry.binding.texObj;\n"
          "        } else {\n"
          "          textureBind = entry.binding;\n"
          "        }\n"),
         ("  const auto frame = gfx::current_frame();\n  copyRef.lastSampledFrame = frame;\n",
          "  const auto frame = gfx::current_frame();\n"
          "  // The two entries of a target are written together, here and by the copy, so both are marked already.\n"
          "  if (copyRef.sampledThisFrame && copyRef.lastSampledFrame == frame) {\n    return;\n  }\n"
          "  copyRef.lastSampledFrame = frame;\n"),
         ("  if (entry.valid && entry.frame == frame && entry.hash == hash && entry.key == key) {\n    return entry.bindGroups;\n  }\n",
          "  if (entry.valid && entry.hash == hash && entry.key == key) {\n"
          "    if (entry.frame == frame) {\n      return entry.bindGroups;\n    }\n"
          "    // From an earlier frame it is good as long as the group still exists. The group may have been dropped and\n"
          "    // made again under the same id since (another entry can ask for the same one), so its handle is read anew.\n"
          "    if (const WGPUBindGroup group = gfx::touch_bind_group(entry.bindGroups.textureBindGroup)) {\n"
          "      entry.bindGroups.resolvedTextureBindGroup = group;\n"
          "      entry.frame = frame;\n"
          "      return entry.bindGroups;\n"
          "    }\n"
          "  }\n"))
    edit(au + "gfx/common.hpp",
         ("wgpu::BindGroup& find_bind_group(BindGroupRef id);\n",
          "wgpu::BindGroup& find_bind_group(BindGroupRef id);\nWGPUBindGroup touch_bind_group(BindGroupRef id);  // null if it is gone\n"))
    edit(au + "gfx/common.cpp",
         ("wgpu::BindGroup& find_bind_group(BindGroupRef id) {\n",
          "WGPUBindGroup touch_bind_group(BindGroupRef id) {\n"
          "  const auto it = g_cachedBindGroups.find(id);\n"
          "  if (it == g_cachedBindGroups.end()) {\n    return nullptr;\n  }\n"
          "  it->second.lastUsedFrame = g_frameIndex;\n  return it->second.bindGroup.Get();\n}\n\n"
          "wgpu::BindGroup& find_bind_group(BindGroupRef id) {\n"))
    # Where the game's memory really is. On the Switch the second bank (MEM2) is two blocks of 32 MiB at unrelated host
    # addresses, while the hooks took it for one of 128 MiB: everything in the upper block had no write count, so its
    # textures were hashed every frame and its vertex arrays at every draw (and with an unlucky layout the upper block
    # would have got the counts of other memory).
    edit(RT + "src/hle/gx/gx_guest_write_hooks.cpp",
         ("#include \"memory.h\"\n", "#include \"memory.h\"\n#include \"guest_flat_memory.h\"\n"),
         ("// EFB copy destinations) and has no guest-address concept. Both MEM1 and MEM2\n"
          "// are one contiguous host mapping each - every guest alias of a physical byte\n"
          "// resolves to the same host address - so a single base per bank inverts the\n"
          "// translation exactly.\n",
          "// EFB copy destinations) and has no guest-address concept. Each bank is one or\n"
          "// more contiguous host mappings, found by walking it once at the start; the flat\n"
          "// view, used for ranges that cross two mappings, is one more per bank.\n"),
         ("std::array<GuestRamAlias, 2> g_aliases{};\n",
          "std::array<GuestRamAlias, 12> g_aliases{};\nsize_t g_aliasCount = 0;\n"),
         ("    for (const auto& alias : g_aliases) {\n",
          "    for (size_t i = 0; i < g_aliasCount; ++i) {\n        const auto& alias = g_aliases[i];\n"),
         ("GuestRamAlias ResolveAlias(uint32_t guestBase, size_t size) noexcept {\n"
          "    try {\n"
          "        if (const void* host = Memory::GetPointer(guestBase, 1)) {\n"
          "            return {host, static_cast<uint64_t>(size), guestBase};\n"
          "        }\n"
          "    } catch (...) {\n"
          "    }\n"
          "    return {};\n"
          "}\n",
          """// Adds the host mappings of a bank; false if it has none or too many.
bool AddBank(uint32_t guestBase, size_t size) noexcept {
    constexpr size_t kStep = 64u * 1024u;
    const size_t before = g_aliasCount;
    size_t mapped = 0;
    try {
        for (size_t at = 0; at < size; at += kStep) {
            const uint32_t addr = guestBase + static_cast<uint32_t>(at);
            if (!Memory::Contains(addr, 1)) break;  // the bank is smaller than its address range
            const uint8_t* host = Memory::GetPointer(addr, 1);
            if (host == nullptr) break;
            mapped = at + kStep;
            if (g_aliasCount != before) {
                auto& last = g_aliases[g_aliasCount - 1];
                if (static_cast<const uint8_t*>(last.hostBase) + last.size == host) {
                    last.size += kStep;
                    continue;
                }
            }
            if (g_aliasCount == g_aliases.size()) return false;
            g_aliases[g_aliasCount++] = {host, kStep, addr};
        }
    } catch (...) {
        return false;
    }
    return mapped != 0;
}

void AddFlatView(uint32_t guestBase, size_t size) noexcept {
#if defined(__SWITCH__)
    uint8_t* const flat = GuestFlat::LiveFlatGuestBase();
    if (flat != nullptr && g_aliasCount < g_aliases.size()) {
        g_aliases[g_aliasCount++] = {flat + guestBase, static_cast<uint64_t>(size), guestBase};
    }
#else
    (void)guestBase;
    (void)size;
#endif
}
"""),
         ("    g_aliases[0] = ResolveAlias(Memory::kMem1CachedBase, Memory::kMem1Size);\n"
          "    g_aliases[1] = ResolveAlias(Memory::kMem2CachedBase, Memory::kMem2Size);\n"
          "    if (g_aliases[0].hostBase == nullptr || g_aliases[1].hostBase == nullptr) {\n",
          """    g_aliasCount = 0;
    const bool mem2 = AddBank(Memory::kMem2CachedBase, Memory::kMem2Size);
    const bool mem1 = AddBank(Memory::kMem1CachedBase, Memory::kMem1Size);
    const size_t blocks = g_aliasCount;
    uint64_t bytes = 0;
    for (size_t i = 0; i < blocks; ++i) bytes += g_aliases[i].size;
    AddFlatView(Memory::kMem2CachedBase, Memory::kMem2Size);
    AddFlatView(Memory::kMem1CachedBase, Memory::kMem1Size);
    std::fprintf(stderr, "[gx] write counts cover %llu MiB of game memory in %zu blocks\\n",
                 static_cast<unsigned long long>(bytes >> 20), blocks);
    if (!mem1 || !mem2) {
"""))
    print("graphics worker: copy targets, texture pages, display binding, write counts for all of the game's memory")
