"""The deko3d command path without per-call locks, map lookups and reference counts (extra_edits.py, both games).

The renderer thread's own work was mostly bookkeeping (console profile, 2026-12-26, table tennis): every bind group,
pipeline and draw took the object lock twice, looked its object up in a hash table, copied a shared pointer in and out
of a recorded closure and, at submit, looked every texture up again. Now a command holds plain pointers; the objects
stay alive through one reference per command buffer. Order, timing of submits and the deko3d calls are the same:
work/dkbench runs both versions on the same input and compares the calls.
"""


def apply(edit):
    edit("switch/deko/command_arena.h",
         ("    void (*destroy)(void*) noexcept;\n    size_t bytes;\n",
          "    void (*destroy)(void*) noexcept;\n    Entry* owning;  // the previous entry with something to destroy\n    size_t bytes;\n"),
         ("  std::vector<Page> pages;\n  size_t count = 0;\n",
          "  std::vector<Page> pages;\n  Entry* owning = nullptr;\n  size_t count = 0;\n"),
         ("""    for (auto& page : pages)
      for (size_t off = 0; off < page.used;) {
        auto* entry = reinterpret_cast<Entry*>(page.data.get() + off);
        entry->destroy(entry + 1);
        off += entry->bytes;
      }
  }
""", """    for (auto* entry = owning; entry; entry = entry->owning)
      entry->destroy(entry + 1);
  }
"""),
         ("        [](void* p) noexcept { static_cast<T*>(p)->~T(); }, bytes};\n",
          "        [](void* p) noexcept { static_cast<T*>(p)->~T(); }, owning, bytes};\n"
          "    if constexpr (!std::is_trivially_destructible_v<T>)\n"
          "      owning = entry;\n"))

    edit("switch/deko/backend_internal.h",
         ("  wgpu::TextureView view;\n  wgpu::Sampler sampler;\n};\nstruct Group {",
          "  wgpu::TextureView view;\n  wgpu::Sampler sampler;\n"
          "  // The same two, looked up once: they live as long as the references above.\n"
          "  View *nativeView = nullptr;\n  Samp *nativeSampler = nullptr;\n};\nstruct Group {"),
         ("struct Pipeline {\n  std::string label;\n",
          "struct Pipeline {\n  static constexpr uint64_t kMagic = 0x6b64506970656c6eull;\n"
          "  uint64_t magic = kMagic;  // tells the adapter's own handles from Dawn's without a lookup\n  std::string label;\n"),
         ("  DkPrimitive topology = DkPrimitive_Triangles;\n  std::vector<DkVtxAttribState> attributes;\n"
          "  std::vector<DkVtxBufferState> vertexStates;\n  int refs = 1;\n",
          "  DkPrimitive topology = DkPrimitive_Triangles;\n  std::vector<DkVtxAttribState> attributes;\n"
          "  std::vector<DkVtxBufferState> vertexStates;\n  std::atomic<int> refs{1};\n"),
         ("using Commands = CommandArena;\n", """struct Commands : CommandArena {
  // The objects the recorded commands name. Each is kept once, until the command buffer goes away; a bind group's
  // Dawn handle too, so that its address cannot come back as another group while this encoder is open.
  struct Pin {
    const void *handle = nullptr;
    void *object = nullptr;
  };
  std::array<Pin, 512> recent{};
  std::vector<std::shared_ptr<void>> owned;
  std::vector<wgpu::BindGroup> ownedGroups;
  std::vector<wgpu::Buffer> ownedBuffers;
  static size_t slot(const void *h) {
    const auto v = reinterpret_cast<uintptr_t>(h) >> 4;
    return (v ^ (v >> 9)) & 511;
  }
  template <class T, class Map, class Handle> T *pin(Map &objects, Handle h, const char *operation) {
    Pin &p = recent[slot(h)];
    if (p.handle == h)
      return static_cast<T *>(p.object);
    Lock l(mutex);
    auto object = required(objects, h, operation);
    T *raw = object.get();
    owned.push_back(std::move(object));
    if constexpr (std::is_same_v<Handle, WGPUBindGroup>) {
      wgpuBindGroupAddRef(h);
      ownedGroups.push_back(wgpu::BindGroup::Acquire(h));
    } else if constexpr (std::is_same_v<Handle, WGPUBuffer>) {
      wgpuBufferAddRef(h);
      ownedBuffers.push_back(wgpu::Buffer::Acquire(h));
    }
    p = {h, raw};
    return raw;
  }
};
"""),
         ("struct BoundGroup {\n  std::shared_ptr<Group> group;\n", "struct BoundGroup {\n  Group *group = nullptr;\n"),
         ("  BindingCache bindings;\n  std::shared_ptr<Pipeline> pipeline;\n",
          "  BindingCache bindings;\n  Pipeline *pipeline = nullptr;  // (the objects are the running command buffer's)\n"
          "  uint32_t groupsChanged = ~0u;   // bind groups set since their slots were last sent\n"),
         ("  bool vertexInput = true;\n  std::shared_ptr<Buffer> index;\n", "  bool vertexInput = true;\n  Buffer *index = nullptr;\n"),
         ("""template <class F> void record_pass(WGPURenderPassEncoder p, F &&f) {
  Lock l(mutex);
  required(passes, p, __func__).commands->emplace_back(std::forward<F>(f));
}
""", """// The commands of an open pass. A pass is recorded by one thread, which looks it up once; ending any pass makes
// every thread look again.
extern std::atomic<uint64_t> passesEnded;
inline Commands &pass_commands(WGPURenderPassEncoder p) {
  thread_local WGPURenderPassEncoder last = nullptr;
  thread_local Commands *commands = nullptr;
  thread_local uint64_t ended = 0;
  const uint64_t now = passesEnded.load(std::memory_order_acquire);
  if (last != p || ended != now || !commands) {
    Lock l(mutex);
    commands = required(passes, p, __func__).commands.get();
    last = p;
    ended = now;
  }
  return *commands;
}
template <class F> void record_pass(WGPURenderPassEncoder p, F &&f) {
  pass_commands(p).emplace_back(std::forward<F>(f));
}
"""))

    edit("switch/deko/backend_objects.cpp",
         ("      b.view = kd::keep(e.textureView);\n", "      b.view = kd::keep(e.textureView), b.nativeView = kd::find_view(e.textureView);\n"),
         ("      b.sampler = kd::keep(e.sampler);\n", "      b.sampler = kd::keep(e.sampler), b.nativeSampler = kd::find_sampler(e.sampler);\n"))

    edit("switch/deko/backend_pipelines.cpp",
         ("""  {
    kd::Lock l(kd::mutex);
    if (auto it = kd::pipelines.find(h); it != kd::pipelines.end()) {
      ++it->second->refs;
      return;
    }
  }
""", """  if (auto *p = reinterpret_cast<kd::Pipeline *>(h); p->magic == kd::Pipeline::kMagic) {
    p->refs.fetch_add(1, std::memory_order_relaxed);
    return;
  }
"""),
         ("""  {
    kd::Lock l(kd::mutex);
    if (auto it = kd::pipelines.find(h); it != kd::pipelines.end()) {
      if (!--it->second->refs)
        kd::pipelines.erase(it);
      return;
    }
  }
""", """  if (auto *p = reinterpret_cast<kd::Pipeline *>(h); p->magic == kd::Pipeline::kMagic) {
    if (p->refs.fetch_sub(1, std::memory_order_acq_rel) == 1) {
      kd::Lock l(kd::mutex);
      kd::pipelines.erase(h);
    }
    return;
  }
"""))

    edit("switch/deko/memory.cpp",
         ("bool code_take_written() { return g_codeWritten.exchange(false, std::memory_order_acq_rel); }",
          "bool code_take_written() {\n    return g_codeWritten.load(std::memory_order_relaxed) && g_codeWritten.exchange(false, std::memory_order_acq_rel);\n}"))

    edit("switch/deko/backend_commands.cpp",
         ("std::unordered_map<WGPURenderPassEncoder, Pass> passes;\n",
          "std::unordered_map<WGPURenderPassEncoder, Pass> passes;\nstd::atomic<uint64_t> passesEnded{0};\n"),
         ("""  if (g.group)
    for (auto &e : g.group->entries)
""", """  if (g.group && b < g.group->entries.size() && g.group->entries[b].binding == b)
    return &g.group->entries[b];
  if (g.group)
    for (auto &e : g.group->entries)
"""),
         ("""    if (slot.group >= state.groups.size())
      fatal("Invalid bind group");
""", """    if (slot.group >= state.groups.size())
      fatal("Invalid bind group");
    // Neither group set again since this pipeline's last draw: the slot holds what this would send.
    const uint32_t used = 1u << slot.group |
        (slot.kind == SlotBinding::Kind::Sampler && slot.samplerGroup < state.groups.size() ? 1u << slot.samplerGroup : 0u);
    if (!(state.groupsChanged & used) && slot.slot < 32)
      continue;
"""),
         ("""          texture_handle(b ? find_view(b->view.Get()) : nullptr,
                         sampler ? find_sampler(sampler->sampler.Get()) : nullptr);
""", """          texture_handle(b ? b->nativeView : nullptr, sampler ? sampler->nativeSampler : nullptr);
"""),
         ("  if (state.boundPipeline != p.get()) {\n",
          "  if (state.boundPipeline != p) {\n    state.groupsChanged = ~0u;\n"),
         ("    state.boundPipeline = p.get();\n", "    state.boundPipeline = p;\n"),
         ("  bind_stage(p->fs, DkStage_Fragment);\n", "  bind_stage(p->fs, DkStage_Fragment);\n  state.groupsChanged = 0;\n"),
         ("  const auto pipeline = kd::state.pipeline;\n", "  const auto *pipeline = kd::state.pipeline;\n"),
         ("""  kd::Lock l(kd::mutex);
  auto pipe = kd::required(kd::pipelines, h, __func__);
  kd::record_pass(p, [pipe] { kd::state.pipeline = pipe; });
""", """  auto &commands = kd::pass_commands(p);
  auto *pipe = commands.pin<kd::Pipeline>(kd::pipelines, h, __func__);
  commands.emplace_back([pipe] { kd::state.pipeline = pipe; });
"""),
         ("""  kd::Lock l(kd::mutex);
  auto g = h ? kd::required(kd::groups, h, __func__) : nullptr;
  std::array<uint32_t, 8> o{};
""", """  auto &commands = kd::pass_commands(p);
  auto *g = h ? commands.pin<kd::Group>(kd::groups, h, __func__) : nullptr;
  std::array<uint32_t, 8> o{};
"""),
         ("  kd::record_pass(p, [i, g, o] { kd::state.groups.at(i) = {g, o}; });\n",
          """  commands.emplace_back([i, g, o] {
    auto &bound = kd::state.groups.at(i);
    if (bound.group == g && bound.offsets == o)
      return;
    bound = {g, o};
    kd::state.groupsChanged |= 1u << i;
  });
"""),
         ("""  kd::Lock l(kd::mutex);
  auto b = kd::required(kd::buffers, h, __func__);
  kd::record_pass(p, [=] {
    kd::state.index = b;
""", """  auto &commands = kd::pass_commands(p);
  auto *b = commands.pin<kd::Buffer>(kd::buffers, h, __func__);
  commands.emplace_back([=] {
    kd::state.index = b;
"""),
         ("  __real_wgpuRenderPassEncoderEnd(p);\n  kd::passes.erase(p);\n",
          "  __real_wgpuRenderPassEncoderEnd(p);\n  kd::passes.erase(p);\n  kd::passesEnded.fetch_add(1, std::memory_order_release);\n"),
         ("  auto view = kd::keep(desc->colorAttachments[0].view);\n",
          "  kd::passesEnded.fetch_add(1, std::memory_order_release);  // the handle may be an old pass's\n"
          "  auto view = kd::keep(desc->colorAttachments[0].view);\n"),
         ("  kd::retire_uploads();\n  __real_wgpuQueueSubmit(q, n, b);\n",
          "  kd::retire_uploads();\n  kd::state = {};  // what it names lives only as long as the commands\n  __real_wgpuQueueSubmit(q, n, b);\n"))
    print("deko3d command path: plain pointers, no lock per call")
