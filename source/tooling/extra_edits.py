#!/usr/bin/env python3
"""Edits to the staged toolkit that both games need (run after scripts/stage_switch.py).

The saved shader list (Cache/pipeline_cache_deko.db) repairs itself. In the 2026-11-29 logs the file was
"malformed" at every start: the list was then neither read nor rewritten, so nothing was prepared before
the game and every new effect stuttered, on every run.
"""
import sys
from pathlib import Path

WS = Path(sys.argv[1])


def edit(rel, *pairs):
    path = WS / rel
    text = path.read_bytes().decode("utf8")
    crlf = "\r\n" in text
    text = text.replace("\r\n", "\n")
    for old, new in pairs:
        if text.count(old) != 1:
            sys.exit(f"{rel}: expected once, found {text.count(old)}: {old[:80]!r}")
        text = text.replace(old, new)
    path.write_bytes((text.replace("\n", "\r\n") if crlf else text).encode("utf8"))


edit("build/wiicompiled-fpscr/aurora-main/lib/gfx/pipeline_cache.cpp",
     # A rollback journal that stays on the card: closing the game in the middle of a write no longer
     # leaves half a page behind. Only the writer thread pays for it.
     ("  ret = sqlite::exec(g_pipelineCacheDb, sqlite::CachePragmas);\n",
      "  ret = sqlite::exec(g_pipelineCacheDb, sqlite::CachePragmas);\n"
      "#ifdef AURORA_PLATFORM_SWITCH\n"
      "  if (ret == SQLITE_OK) ret = sqlite::exec(g_pipelineCacheDb, \"PRAGMA journal_mode=PERSIST;\");\n"
      "#endif\n"),
     ("static bool prepare_pipeline_cache_db() {\n  if (g_pipelineCacheBroken) {\n",
      "static bool prepare_pipeline_cache_db_once() {\n  if (g_pipelineCacheBroken) {\n"),
     ("static void prune_old_pipeline_cache_versions() {\n",
      "// A damaged list is moved aside and a new one is started, once per run.\n"
      "static bool prepare_pipeline_cache_db() {\n"
      "  const bool wasBroken = g_pipelineCacheBroken;\n"
      "  if (prepare_pipeline_cache_db_once()) {\n"
      "    return true;\n"
      "  }\n"
      "#if defined(AURORA_PLATFORM_SWITCH) && defined(AURORA_GFX_DEKO3D)\n"
      "  static bool repaired = false;\n"
      "  if (wasBroken || repaired) {\n"
      "    return false;\n"
      "  }\n"
      "  repaired = true;\n"
      "  const auto path =\n"
      "      fs_path_to_string(std::filesystem::path(g_config.pipelineCachePath) / \"pipeline_cache_deko.db\");\n"
      "  const auto bad = path + \".bad\";\n"
      "  std::remove(bad.c_str());\n"
      "  if (std::rename(path.c_str(), bad.c_str()) != 0 && std::remove(path.c_str()) != 0) {\n"
      "    Log.error(\"The damaged shader list could not be moved aside\");\n"
      "    return false;\n"
      "  }\n"
      "  std::remove((path + \"-journal\").c_str());\n"
      "  g_pipelineCacheBroken = false;\n"
      "  const bool ok = prepare_pipeline_cache_db_once();\n"
      "  Log.warn(\"Shader list was damaged: new list {}\", ok ? \"started\" : \"failed\");\n"
      "  return ok;\n"
      "#else\n"
      "  return false;\n"
      "#endif\n"
      "}\n\n"
      "static void prune_old_pipeline_cache_versions() {\n"))
text = (WS / "build/wiicompiled-fpscr/aurora-main/lib/gfx/pipeline_cache.cpp").read_text(encoding="utf8")
if "#include <cstdio>" not in text:
    edit("build/wiicompiled-fpscr/aurora-main/lib/gfx/pipeline_cache.cpp",
         ("#include <sqlite3.h>\n", "#include <sqlite3.h>\n#include <cstdio>\n"))
print("shader list repair added")

# "[dk] gpu frame: X ms" in the log and perf.cfg `dk_pass_l2`: parts 1-3 of the author's dk_gpu_lab.py, which
# their last console build had. Its CPU profiling (parts 4-8) times every GX call and is left out.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "WiiSports-NX/scripts"))
import dk_gpu_lab as lab  # noqa: E402

deko = WS / "switch/deko"
lab.edit(deko / "backend_internal.h", [(lab.DECL_OLD, lab.DECL_NEW)], "barrier_pass")
lab.edit(deko / "backend_commands.cpp",
         [(lab.GLOBAL_DECL, "unsigned long long wsports_dk_barriers = 0;\nnamespace kd {\n"),
          (lab.BARRIER_OLD, lab.BARRIER_NEW), (lab.BEGIN_OLD, lab.BEGIN_NEW), (lab.END_OLD, lab.END_NEW)], "barrier_pass")
lab.edit(deko / "device.cpp",
         [(lab.OPT_DECL, lab.OPT_DECL_NEW), (lab.STATS_OLD, lab.TIMER + lab.STATS_OLD),
          (lab.STATS_LOG_OLD, lab.STATS_LOG_NEW), (lab.OPEN_OLD, lab.OPEN_NEW), (lab.PRESENT_OLD, lab.PRESENT_NEW)],
         "gpu_ts_report")
print("GPU timer added")

# ---- 60 fps at the console's stock clocks (2026-12-12) ------------------------------------------------
# The 2026-11-29 logs were misread: a GPU timestamp counts 384 ticks per 625 ns, so "gpu frame 13.0 ms" was
# 21.2 ms, the whole frame period in every run. The game is GPU-bound. Hence: the render size follows the GPU
# time, GPU work is never serialized after a disc load, and no lock is held while waiting for the GPU.
AURORA = "build/wiicompiled-fpscr/aurora-main/lib/"

edit("switch/deko/device.cpp",
     # three timestamps a frame: start, end of the game's picture (before the display wait), end of the present
     ("kTsSlots * 32, \"GPU frame timer\"", "kTsSlots * 64, \"GPU frame timer\""),
     ("g_gpuTs.gpu + (frame % kTsSlots) * 32 + uint32_t(end) * 16",
      "g_gpuTs.gpu + (frame % kTsSlots) * 64 + uint32_t(end) * 16"),
     ("((frame - (kTsSlots - 1)) % kTsSlots) * 32);", "((frame - (kTsSlots - 1)) % kTsSlots) * 64);"),
     ("    const uint64_t a = p[1], b = p[3];\n", "    const uint64_t a = dkTimestampToNs(p[1]), b = dkTimestampToNs(p[3]);\n"
      "    const uint64_t scene = dkTimestampToNs(p[5]);\n"
      "    if (a && scene > a && scene - a < 1000000000ull) auto_res_note(scene - a);\n"),
     ("    p[1] = p[3] = 0;\n", "    p[1] = p[3] = p[5] = 0;\n"),
     ("void gpu_ts_collect(uint64_t frame) {\n", r"""
// The render size follows the GPU time, so that a frame fits in 1/60 s at stock clocks. perf.cfg: `auto_res 0`
// turns it off (Config.toml's resolution_multiplier then holds), `auto_res_min` / `auto_res_max` are percent of
// the Wii's resolution (136 = 1280x720).
constexpr float kAutoScales[] = {0.60f, 0.66f, 0.72f, 0.78f, 0.85f, 0.92f, 1.0f, 1.18f, 1.3637f};
constexpr int kAutoScaleCount = int(sizeof kAutoScales / sizeof kAutoScales[0]), kAutoStart = 6;
std::atomic<float> g_autoScale{0.0f};
// Part of a frame's GPU time does not depend on its pixels.
float auto_load(int i) { return 0.5f + 0.5f * kAutoScales[i] * kAutoScales[i]; }
void auto_res_note(uint64_t sceneNs) {  // once a frame, on the presenting thread
    static const bool on = !kartpad_opt || kartpad_opt("auto_res", 1) != 0;
    if (!on) return;
    static const float lowest = float(kartpad_opt ? kartpad_opt("auto_res_min", 100) : 100) / 100.0f - 0.005f;
    static const float highest = float(kartpad_opt ? kartpad_opt("auto_res_max", 136) : 136) / 100.0f + 0.005f;
    constexpr int kWindow = 30, kSettle = 12;
    constexpr uint64_t kRetryNs = 300'000'000'000ull;  // a size that was too slow is not tried again before this
    static int cur = kAutoStart, settle = kSettle, n = 0, calm = 0;
    static uint64_t times[kWindow], windowStart = 0, blocked[kAutoScaleCount] = {};
    if (g_autoScale.load(std::memory_order_relaxed) == 0.0f) {
        while (cur > 0 && kAutoScales[cur] > highest) cur--;
        g_autoScale.store(kAutoScales[cur], std::memory_order_release);
    }
    const uint64_t now = now_ns();
    if (settle > 0) {
        if (--settle == 0) n = 0, windowStart = now;
        return;
    }
    times[n++] = sceneNs;
    if (n < kWindow) return;
    std::nth_element(times, times + kWindow / 2, times + kWindow);
    const float gpuMs = float(times[kWindow / 2]) / 1e6f;
    const float frameMs = float(now - windowStart) / 1e6f / kWindow;
    n = 0;
    windowStart = now;
    const auto fits = [&](int i, float limit) { return gpuMs * auto_load(i) / auto_load(cur) <= limit; };
    int next = cur;
    if (frameMs > 17.2f && gpuMs > 14.0f) {
        calm = 0;
        while (next > 0 && kAutoScales[next - 1] >= lowest && (next == cur || !fits(next, 13.5f))) next--;
        if (next != cur)
            for (int i = next + 1; i <= cur; i++) blocked[i] = now + kRetryNs;
    } else if (cur + 1 < kAutoScaleCount && kAutoScales[cur + 1] <= highest && now >= blocked[cur + 1] &&
               fits(cur + 1, 12.0f)) {
        if (++calm >= 16) next = cur + 1, calm = 0;  // about 8 s of room
    } else {
        calm = 0;
    }
    if (next == cur) return;
    dklog("auto resolution: %.0f%% -> %.0f%% of the Wii's (GPU %.1f ms, frame %.1f ms)", kAutoScales[cur] * 100.0f,
          kAutoScales[next] * 100.0f, gpuMs, frameMs);
    cur = next;
    settle = kSettle;
    g_autoScale.store(kAutoScales[cur], std::memory_order_release);
}
void gpu_ts_collect(uint64_t frame) {
"""),
     ("void submit(const char* why) {\n",
      "void gpu_scene_end() {\n    if (R.frameOpen) gpu_ts_report(R.frame + 1, 2);\n}\n"
      "void add_fence_wait(uint64_t ns) { g_times.fenceNs += ns; }\n\n"
      "void submit(const char* why) {\n"),
     ("    R.zcull = zcull && *zcull && *zcull != '0';\n",
      "    R.zcull = (zcull && *zcull && *zcull != '0') || (kartpad_opt && kartpad_opt(\"dk_zcull\", 0) != 0);\n"),
     ("static std::atomic<uint64_t> g_captureAt{0};\n",
      "// The render size wanted now (aurora.cpp, gpu.cpp); 0 = Config.toml's.\n"
      "extern \"C\" float kartpad_auto_res_scale(void) { return g_autoScale.load(std::memory_order_acquire); }\n\n"
      "static std::atomic<uint64_t> g_captureAt{0};\n"))
text = (WS / "switch/deko/device.cpp").read_text(encoding="utf8")
for header in ("algorithm", "atomic"):
    if f"#include <{header}>" not in text:
        path = WS / "switch/deko/device.cpp"
        body = path.read_bytes().decode("utf8")
        at = body.index("#include <")
        path.write_bytes((body[:at] + f"#include <{header}>\n" + body[at:]).encode("utf8"))

edit("switch/deko/dk.h",
     ("void submit(const char* why);\n",
      "void submit(const char* why);\n"
      "void gpu_scene_end();                 // GPU timestamp: the game's picture is complete\n"
      "bool next_frame_fence(DkFence& out);  // the fence the next frame_open would wait for, if still pending\n"
      "void add_fence_wait(uint64_t ns);\n"))

edit("switch/deko/memory.cpp",
     ("void frame_begin(uint64_t frame) {\n",
      "bool next_frame_fence(DkFence& out) {\n"
      "    if (R.frameOpen) return false;\n"
      "    Slot& s = g_slots[(R.frame + 1) % kFrames];\n"
      "    std::lock_guard<std::mutex> lock(g_fenceMutex);\n"
      "    if (slot_done(s)) return false;\n"
      "    out = s.fence;\n"
      "    return true;\n"
      "}\n\n"
      "void frame_begin(uint64_t frame) {\n"))

# The renderer's lock was held while the next frame waited for the GPU, and the thread that decodes the game's
# graphics commands needs it for every texture reference.
edit("switch/deko/backend_internal.h",
     ("inline void idle() {\n",
      "// Before taking `mutex` to open a frame: waits for the GPU with the lock free.\n"
      "inline uint64_t wait_gpu_unlocked() {\n"
      "  DkFence fence;\n"
      "  {\n"
      "    Lock l(mutex);\n"
      "    if (!next_frame_fence(fence))\n"
      "      return 0;\n"
      "  }\n"
      "  const uint64_t start = now_ns();\n"
      "  dkFenceWait(&fence, 2'000'000'000ll);  // frame_begin still checks the result\n"
      "  return now_ns() - start;\n"
      "}\n"
      "inline void idle() {\n"))
edit("switch/deko/backend_commands.cpp",
     ("void __wrap_wgpuQueueSubmit(WGPUQueue q, size_t n, const WGPUCommandBuffer *b) {\n  kd::Lock l(kd::mutex);\n",
      "void __wrap_wgpuQueueSubmit(WGPUQueue q, size_t n, const WGPUCommandBuffer *b) {\n"
      "  const uint64_t waited = kd::wait_gpu_unlocked();\n  kd::Lock l(kd::mutex);\n  swdk::add_fence_wait(waited);\n"),
     ("  swdk::submit(\"Aurora queue submit\");\n", "  swdk::gpu_scene_end();\n  swdk::submit(\"Aurora queue submit\");\n"),
     ("                                 size_t n) {\n  kd::Lock l(kd::mutex);\n  auto b = kd::required(kd::buffers, h, __func__);\n"
      "  kd::GpuCheckpoint checkpoint(\"buffer upload\", off, n);\n",
      "                                 size_t n) {\n  const uint64_t waited = kd::wait_gpu_unlocked();\n"
      "  kd::Lock l(kd::mutex);\n  swdk::add_fence_wait(waited);\n  auto b = kd::required(kd::buffers, h, __func__);\n"
      "  kd::GpuCheckpoint checkpoint(\"buffer upload\", off, n);\n"),
     ("                                  const WGPUExtent3D *size) {\n  kd::Lock l(kd::mutex);\n  kd::open();\n",
      "                                  const WGPUExtent3D *size) {\n  const uint64_t waited = kd::wait_gpu_unlocked();\n"
      "  kd::Lock l(kd::mutex);\n  swdk::add_fence_wait(waited);\n  kd::open();\n"),
     # With the serialized mode off, this alone keeps the command ring (2048 entries) from filling.
     ("constexpr unsigned kChunk = 96, kInFlight = 6;", "constexpr unsigned kChunk = 96, kInFlight = 4;"))
edit("switch/deko/backend_present.cpp",
     ("  const bool acquired = swdk::present_acquire(&image);\n  kd::Lock l(kd::mutex);\n",
      "  const bool acquired = swdk::present_acquire(&image);\n  const uint64_t waited = kd::wait_gpu_unlocked();\n"
      "  kd::Lock l(kd::mutex);\n  swdk::add_fence_wait(waited);\n"))

# A caller of AddRef owns a reference, so the object cannot go away: the count is atomic and needs no lock. A
# Release that is not the last one is the same.
LOCK = "    std::lock_guard<std::recursive_mutex> apiLock(kartpad_deko_object_mutex());\n"
refs = []
for kind, arg, cls, table in (("Texture", "texture", "Tex", "g_textures"), ("TextureView", "view", "View", "g_views"),
                              ("Sampler", "sampler", "Samp", "g_samplers")):
    for op in ("AddRef", "Release"):
        head = f"void __wrap_wgpu{kind}{op}(WGPU{kind} {arg}) {{\n"
        fast = "" if op == "AddRef" else f"    if (drop_shared(find({table}, {arg}))) {{\n" \
            f"        __real_wgpu{kind}Release({arg});\n        return;\n    }}\n" + LOCK
        refs.append((head + LOCK, head + fast))
edit("switch/deko/aurora/dk_objects.cpp", *refs,
     ("using namespace aurora::gfx::dk;\n\nextern \"C\" {\n",
      "using namespace aurora::gfx::dk;\n\n"
      "// Gives back one reference unless it is the last.\n"
      "template <class T> static bool drop_shared(T* object) {\n"
      "    if (!object) return false;\n"
      "    auto n = object->refs.load(std::memory_order_relaxed);\n"
      "    while (n > 1)\n"
      "        if (object->refs.compare_exchange_weak(n, n - 1, std::memory_order_acq_rel)) return true;\n"
      "    return false;\n"
      "}\n\nextern \"C\" {\n"),
     # perf.cfg `dk_compress`: 0 none, 1 colour, 2 depth, 3 both (the default since 1.1: KartPadNX 0.6.0 turns both
     # on, measured on its console; less memory traffic, which is what 2 players in handheld wait for)
     ("std::recursive_mutex &kartpad_deko_object_mutex();\n",
      "std::recursive_mutex &kartpad_deko_object_mutex();\n"
      "extern \"C\" int kartpad_opt(const char* key, int fallback) __attribute__((weak));\n"),
     ("    if (render && g_compression && !f.depth) m.flags |= DkImageFlags_HwCompression;\n",
      "    static const int compress = kartpad_opt ? kartpad_opt(\"dk_compress\", 3) : 3;\n"
      "    if (render && f.canRender && (f.depth ? (compress & 2) != 0 : g_compression || (compress & 1) != 0))\n"
      "        m.flags |= DkImageFlags_HwCompression;\n"))

# The render size is applied where a size change from the settings menu is.
edit(AURORA + "aurora.cpp",
     ("bool begin_frame() noexcept {\n#ifdef AURORA_ENABLE_GX\n",
      "extern \"C\" float kartpad_auto_res_scale(void) __attribute__((weak));\n\n"
      "bool begin_frame() noexcept {\n#ifdef AURORA_ENABLE_GX\n"
      "  if (kartpad_auto_res_scale) {\n"
      "    if (const float scale = kartpad_auto_res_scale(); scale > 0.f) window::set_frame_buffer_scale(scale);\n"
      "  }\n"))
edit(AURORA + "webgpu/gpu.cpp",
     ("  if (efbWidth != 0 && efbHeight != 0) {\n    render_width = std::max(render_width, efbWidth);\n",
      "  // The automatic render size may go below the Wii's.\n"
      "  const bool autoSize = kartpad_auto_res_scale && kartpad_auto_res_scale() > 0.f;\n"
      "  if (!autoSize && efbWidth != 0 && efbHeight != 0) {\n    render_width = std::max(render_width, efbWidth);\n"),
     ("namespace aurora::webgpu {\n", "extern \"C\" float kartpad_auto_res_scale(void) __attribute__((weak));\n\n"
                                      "namespace aurora::webgpu {\n"))
print("automatic render size added")

# After every disc load the GPU ran one operation at a time for 3 s (3-16 fps, silent sound buffer). The toolkit
# itself turned this off on 2026-11-11: the timeouts were the command ring filling, which barrier_flags bounds.
edit("switch/src/transition_guard.cpp",
     ("static const bool enabled = !kartpad_opt || kartpad_opt(\"wsports_gpu_guard\", 1) != 0;",
      "static const bool enabled = kartpad_opt && kartpad_opt(\"wsports_gpu_guard\", 0) != 0;"))

# More sound queued ahead (about 75 ms instead of 35), so that a slow frame is not heard.
edit("build/wiicompiled-fpscr/runtime/src/hle/audio/audio.cpp",
     ("if (queuedSeconds >= 0.090) {", "if (queuedSeconds >= 0.130) {"),
     ("if (queuedSeconds > 0.070) {", "if (queuedSeconds > 0.100) {"),
     ("} else if (queuedSeconds < 0.035) {", "} else if (queuedSeconds < 0.070) {"))
print("free-running GPU and larger sound buffer set")

# ---- After the third console test (2026-12-12, evening) -----------------------------------------------
# Sound: the only place that fed the sound in a match was the wait of a frame that is on time, so Resort went
# silent ("ax blk/s=0") whenever it ran below 60. A late frame now feeds it once.
PUMP = ("{i}}} else if (paceToRetrace) {{\n{i}    OS_HLE_ProcessAlarmsDeferred(8);\n{i}    Audio_HLE_PollDeferred();\n{i}}}\n")
edit("build/wiicompiled-fpscr/runtime/src/hle/vi.cpp",
     ("            s_lastPacedRetraceCount = g_vi.retraceCount;\n        }\n        if (presentedXfb) {\n",
      "            s_lastPacedRetraceCount = g_vi.retraceCount;\n" + PUMP.format(i=" " * 8) +
      "        if (presentedXfb) {\n"),
     ("        s_lastPacedRetraceCount = g_vi.retraceCount;\n    }\n    settings_overlay::AdvancePresentedFrame();\n",
      "        s_lastPacedRetraceCount = g_vi.retraceCount;\n" + PUMP.format(i=" " * 4) +
      "    settings_overlay::AdvancePresentedFrame();\n"))
print("sound fed on late frames")

# Clocks: the games never change them. The toolkit raised the CPU to 1785 MHz from a menu setting, and always while
# shaders were prepared. Not every console stands that (the first model and the Lite above all), so it is the
# player's choice, with a tool of their own. The log still says which clocks were set.
def cut(rel, first, after):
    path = WS / rel
    text = path.read_bytes().decode("utf8")
    crlf = "\r\n" in text
    text = text.replace("\r\n", "\n")
    if text.count(first) != 1 or text.count(after) != 1 or text.index(after) < text.index(first):
        sys.exit(f"{rel}: cannot cut from {first[:60]!r} to {after[:60]!r}")
    text = text[:text.index(first)] + text[text.index(after):]
    path.write_bytes((text.replace("\n", "\r\n") if crlf else text).encode("utf8"))


cut("switch/src/perf_switch.cpp", "constexpr u32 kBoostCpuHz = 1785000000u;\n",
    "// Writes \"name#i=NN% ...\" for every tracked thread since the previous call.\n")
edit("switch/src/perf_switch.cpp",
     ("// clkrst sessions shared by the 1 Hz clock report and the CPU boost (two threads).\n",
      "// For the clock report. Rates are only read, never set.\n"),
     ("  static Clocks c;\n  return c;\n}\n", "  static Clocks c;\n  return c;\n}\n}  // namespace\n\n"),
     (" The CPU boost is re-applied here.\n", "\n"),
     ("  std::lock_guard clockLock(c.mutex);\n  apply_cpu_boost_locked(c);\n", "  std::lock_guard clockLock(c.mutex);\n"))
cut("switch/src/perf_switch.h", "// Port-menu CPU boost (Config.toml cpu_boost)", "#ifdef __cplusplus\n}\n#endif\n")
cut("build/wiicompiled-fpscr/runtime/include/runtime_config.h",
    "              \"# CPU boost: run the CPU at 1785 MHz", "              \"[audio]\\n\"\n")
edit("build/wiicompiled-fpscr/runtime/include/runtime_config.h",
     ("              \"lock_30fps = false\\n\"\n", "              \"lock_30fps = false\\n\\n\"\n"))
edit("build/wiicompiled-fpscr/runtime/src/settings_overlay.cpp",
     ("extern \"C\" void kartpad_set_cpu_boost(int on) __attribute__((weak));  // switch/src/perf_switch.cpp\n", ""),
     ("bool g_cpuBoost = RuntimeConfigFile::CpuBoost(false);\n", ""))
cut("build/wiicompiled-fpscr/runtime/src/settings_overlay.cpp", "    if (ImGui::Checkbox(\"CPU boost (1785 MHz)\"",
    "    ImGui::Separator();\n    ImGui::Text(\"Graphics API: %s\"")
cut("build/wiicompiled-fpscr/runtime/src/settings_overlay.cpp", "    // Config.toml cpu_boost takes effect",
    "    // Wait for the frame worker's DONE phase: it has replayed")
edit("build/wiicompiled-fpscr/aurora-main/lib/gfx/pipeline_cache.cpp",
     ("// the boot preload's stock boost-mode CPU clock (switch/src/perf_switch.cpp)\n"
      "extern \"C\" void kartpad_set_boot_cpu_boost(int on) __attribute__((weak));\n", ""),
     ("  if (kartpad_set_boot_cpu_boost) {\n    kartpad_set_boot_cpu_boost(1);\n  }\n", ""),
     ("  if (kartpad_set_boot_cpu_boost) {\n    kartpad_set_boot_cpu_boost(0);\n  }\n", ""))
print("clocks are left alone")

# Chrome and Edge let no web page create a .cfg file, so the online installer adds .txt to those names. The games take
# it off again, before anything reads a setting.
edit("switch/src/perf_switch.cpp",
     ("#include <mutex>\n", "#include <mutex>\n\n#include <sys/stat.h>\n"),
     ("// For the clock report. Rates are only read, never set.\n",
      """__attribute__((constructor(101))) void name_settings_files() {
  for (const char* name : {"perf.cfg", "controls.cfg", "grip.cfg"}) {
    char to[96], from[100];
    const int folder = static_cast<int>(std::strrchr(kConfigPath, '/') - kConfigPath) + 1;
    std::snprintf(to, sizeof(to), "%.*s%s", folder, kConfigPath, name);
    std::snprintf(from, sizeof(from), "%s.txt", to);
    struct stat info;
    if (stat(from, &info) != 0) continue;
    std::remove(to);
    std::rename(from, to);
  }
}

// For the clock report. Rates are only read, never set.
"""))
print("settings files may be called .cfg.txt")

# Every GPU operation has a full barrier before and after it, so two in a row meet twice. The one before is left
# out when nothing was recorded, and nothing submitted, since the one after the previous operation. perf.cfg
# `dk_merge_barriers 0` brings them back.
edit("switch/deko/backend_commands.cpp",
     ("Binding *binding(BoundGroup &g, uint32_t b) {\n", r"""constexpr uint32_t kFullFlags = DkInvalidateFlags_Image | DkInvalidateFlags_L2Cache;
static bool quiet = false;  // nothing recorded since the last barrier_after
static uint32_t quietFlags = 0;
static uint64_t quietSubmits = 0;
uint32_t pass_flags() {
  static const bool l2 = !kartpad_opt || kartpad_opt("dk_pass_l2", 1) != 0;
  return l2 ? kFullFlags : uint32_t(DkInvalidateFlags_Image);
}
void barrier_after(uint32_t flags) {
  const uint64_t submits = submit_stats().submits;
  barrier_flags(flags);
  quiet = submit_stats().submits == submits;
  quietFlags = flags;
  quietSubmits = submits;
}
void barrier_before(uint32_t flags) {
  static const bool merge = !kartpad_opt || kartpad_opt("dk_merge_barriers", 1) != 0;
  const bool covered = merge && quiet && quietSubmits == submit_stats().submits && (flags & ~quietFlags) == 0;
  quiet = false;
  if (!covered)
    barrier_flags(flags);
}
Binding *binding(BoundGroup &g, uint32_t b) {
"""),
     ("void barrier_flags(uint32_t flags) {\n", "static bool quiet;\nvoid barrier_flags(uint32_t flags) {\n  quiet = false;\n"),
     ("static bool quiet = false;  // nothing", "// `quiet`: nothing"),
     ("    kd::barrier_pass();\n    kd::state = {};\n", "    kd::barrier_before(kd::pass_flags());\n    kd::state = {};\n"),
     ("checkpoint(\"end render pass\");\n    kd::barrier_pass();\n",
      "checkpoint(\"end render pass\");\n    kd::barrier_after(kd::pass_flags());\n"))
path = WS / "switch/deko/backend_commands.cpp"
text = path.read_bytes().decode("utf8")
crlf = "\r\n" in text
text = text.replace("\r\n", "\n")
import re  # noqa: E402
text, before = re.subn(r"kd::open\(\);\n( +)kd::barrier\(\);\n", r"kd::open();\n\1kd::barrier_before(kd::kFullFlags);\n", text)
text, plain = re.subn(r"kd::barrier\(\);\n", "kd::barrier_after(kd::kFullFlags);\n", text)
text, shader = re.subn(r"kd::barrier\(DkInvalidateFlags_Shader\);\n",
                       "kd::barrier_after(kd::kFullFlags | DkInvalidateFlags_Shader);\n", text)
if (before, plain, shader) != (7, 3, 4):
    sys.exit(f"backend_commands.cpp barriers: found {before}, {plain}, {shader}")
path.write_bytes((text.replace("\n", "\r\n") if crlf else text).encode("utf8"))
print("double GPU barriers merged")

# ---- After the fourth console test (2026-12-13) -------------------------------------------------------
# Table tennis showed an empty sky for two seconds after a serve while every draw was still sent. A line a
# second with the position matrices of the last frame, and one for each frame with a broken one, tells whether
# the game's camera goes wrong.
edit(AURORA + "gx/command_processor.cpp",
     ("static bool copy_xf_data(u32 addr, const u8* data, u32 len, bool bigEndian) {\n", r"""static void note_position_matrix(const f32* m) {
  static u32 frame = 0, total = 0, front = 0, broken = 0, lines = 0, seconds = 0;
  static float nearest = 1e30f;
  static bool said = false;
  const u32 now = gfx::current_frame();
  if (now != frame) {
    if (broken != 0 && !said && lines < 60) {
      ++lines;
      std::fprintf(stderr, "[view] frame %u: %u of %u position matrices broken\n", frame, broken, total);
    }
    said = broken != 0;
    if (frame / 60 != now / 60 && ++seconds < 3600) {
      std::fprintf(stderr, "[view] frame %u: %u matrices, %u in front, nearest %.1f, broken %u\n", frame, total, front,
                   nearest < 1e29f ? nearest : 0.0f, broken);
    }
    frame = now;
    total = front = broken = 0;
    nearest = 1e30f;
  }
  ++total;
  bool bad = false;
  for (int i = 0; i < 12; ++i) bad |= !(std::fabs(m[i]) < 1e7f);  // also true for NaN
  if (bad) {
    ++broken;
  } else if (m[11] < 0.0f) {
    ++front;
    nearest = std::min(nearest, -m[11]);
  }
}

static bool copy_xf_data(u32 addr, const u8* data, u32 len, bool bigEndian) {
"""),
     ("    auto& mtx = g_gxState.pnMtx[mtxIdx].pos;\n    f32* flat = reinterpret_cast<f32*>(&mtx);\n"
      "    copy_matrix<3, 4>(flat, data, bigEndian);\n",
      "    auto& mtx = g_gxState.pnMtx[mtxIdx].pos;\n    f32* flat = reinterpret_cast<f32*>(&mtx);\n"
      "    copy_matrix<3, 4>(flat, data, bigEndian);\n    note_position_matrix(flat);\n"))
print("camera check in the log")

# ---- After the fifth console test (2026-12-13) --------------------------------------------------------
# The two-player screen showed the placeholder pictures "L" and "R". The game copies a new GXTexObj over the
# material's with plain stores and then calls GXInitTexObjFilter/WrapMode on it. Those update one or two cached
# fields, but marked the whole cached object as equal to guest memory, so the next load kept the old picture.
# Only a load has just compared or decoded every field: everything else leaves the object to be read again.
RUNTIME = "build/wiicompiled-fpscr/runtime/src/hle/gx/"
edit(RUNTIME + "gx_objects.cpp",
     ("    TexObjSlot& slot = FindOrCreateTexObjSlot(addr);\n    QueueTexObjIntervalUpdate(slot);\n"
      "    MarkTexObjSyncedLocked(slot);\n    return slot;\n",
      "    TexObjSlot& slot = FindOrCreateTexObjSlot(addr);\n    QueueTexObjIntervalUpdate(slot);\n"
      "    if (CapturedTexObjFor(addr) != nullptr) {\n        MarkTexObjSyncedLocked(slot);\n"
      "    } else {\n        slot.hasGuestShadow = false;\n    }\n    return slot;\n"))
print("swapped textures are read again")

# Resort's basketball ended in this abort while 134 new shaders were being built, two a second: the wait is
# only stuck when neither the shader count nor the HLE thread's position moves.
edit(RUNTIME + "gx_hle_thread.cpp",
     ("extern \"C\" int kartpad_thread_apply(int role, int index) __attribute__((weak));\n",
      "extern \"C\" int kartpad_thread_apply(int role, int index) __attribute__((weak));\n"
      "extern \"C\" void aurora_switch_pipeline_counters(uint64_t* out) __attribute__((weak));\n"
      "extern \"C\" void kartpad_log_shutdown(void) __attribute__((weak));\n"),
     ("    uint64_t nextStallLog = start + kStallLogNs;\n",
      "    uint64_t nextStallLog = start + kStallLogNs;\n"
      "    uint64_t progressAt = start, lastBuilt = 0, lastRead = 0;\n"),
     ("        const uint64_t now = NowNs();\n        if (now < nextStallLog) return;\n",
      "        const uint64_t now = NowNs();\n"
      "        uint64_t pipes[8] = {};\n"
      "        if (aurora_switch_pipeline_counters) aurora_switch_pipeline_counters(pipes);\n"
      "        const uint64_t read = g_read.load(std::memory_order_relaxed);\n"
      "        if (pipes[5] != lastBuilt || read != lastRead) {\n"
      "            lastBuilt = pipes[5];\n            lastRead = read;\n            progressAt = now;\n        }\n"
      "        if (now < nextStallLog) return;\n"),
     ("        if (now - start > 15'000'000'000ull) std::abort();\n",
      "        if (now - progressAt > 20'000'000'000ull) {\n"
      "            std::fprintf(stderr, \"[gx_hle] stuck in %s: aborting for a crash report\\n\", what);\n"
      "            if (kartpad_log_shutdown) kartpad_log_shutdown();\n"
      "            std::abort();\n        }\n"))
print("waiting for shaders is not a hang")

# ---- After the sixth console test (2026-12-13) --------------------------------------------------------
# Sound: the music of a mode repeated its first second and a serve was silent. The game loads both with a
# low-priority thread, which runs only while the main game thread sleeps. On the Wii it sleeps in GXDrawDone.
# Here that was a wait of the host thread, and a late frame has no other sleep: nothing was read. The main
# thread now parks there. perf.cfg `gx_drawdone_park 0` brings the old wait back.
edit("build/wiicompiled-fpscr/runtime/include/gx_hle_thread.h",
     ("// Guest thread only: acquire completed work without publishing or waiting.\n", """// Guest thread: a wait in which other guest threads may run (gx_stubs.cpp, GXDrawDone).
// SubmitMark queues and publishes a record that sets `*done`; Parked() is true from ParkBegin to ParkEnd, and
// the scheduler's idle loop sleeps in IdleWait() meanwhile, which the mark ends at once.
void SubmitMark(std::atomic<bool>* done);
bool SpinFor(const std::atomic<bool>* done) noexcept;
void ParkBegin(const std::atomic<bool>* done) noexcept;
void ParkEnd() noexcept;
bool Parked() noexcept;
bool ParkedDone() noexcept;
void IdleWait() noexcept;
void NoteDrawDoneWait(uint64_t ns) noexcept;

// Guest thread only: acquire completed work without publishing or waiting.
"""))

edit(RUNTIME + "gx_hle_thread.cpp",
     ("extern \"C\" void kartpad_log_shutdown(void) __attribute__((weak));\n",
      "extern \"C\" void kartpad_log_shutdown(void) __attribute__((weak));\n"
      "// gx_worker.cpp: wake the decode worker once per batch of records, and now if any are waiting.\n"
      "extern \"C\" void aurora_gx_worker_wake_batch(int records) __attribute__((weak));\n"
      "extern \"C\" void aurora_gx_worker_flush_wake(void) __attribute__((weak));\n"),
     ("std::atomic<bool> g_producerWaiting{false};\n",
      "std::atomic<bool> g_producerWaiting{false};\n"
      "std::atomic<uint64_t> g_wakeAt{0};             // read position the waiting guest needs\n"
      "std::atomic<const std::atomic<bool>*> g_parked{nullptr};\n"
      "std::atomic<bool> g_parkSignal{false};\n"),
     ("template <typename Pred>\nvoid ProducerWait(const char* what, Pred done) {\n",
      "template <typename Pred>\nvoid ProducerWait(const char* what, uint64_t wakeAt, Pred done) {\n"
      "    g_wakeAt.store(wakeAt, std::memory_order_seq_cst);\n"),
     ("ProducerWait(\"ring-full\", [&] {", "ProducerWait(\"ring-full\", pos + need - kRingBytes, [&] {"),
     ("ProducerWait(\"sync\", [&] {", "ProducerWait(\"sync\", target, [&] {"),
     ("ProducerWait(\"frame\", [&] {", "ProducerWait(\"frame\", 0, [&] {"),
     ("    for (;;) {\n        uint64_t write = g_write.load(std::memory_order_acquire);\n        if (read == write) {\n",
      "    if (aurora_gx_worker_wake_batch)\n"
      "        aurora_gx_worker_wake_batch(std::clamp(kartpad_opt ? kartpad_opt(\"gxw_wake_batch\", 32) : 32, 1, 256));\n"
      "    for (;;) {\n        uint64_t write = g_write.load(std::memory_order_acquire);\n        if (read == write) {\n"
      "            if (aurora_gx_worker_flush_wake) aurora_gx_worker_flush_wake();\n"),
     ("                g_read.store(read, std::memory_order_seq_cst);\n                WakeProducer();\n",
      "                g_read.store(read, std::memory_order_seq_cst);\n"
      "                if (read >= g_wakeAt.load(std::memory_order_seq_cst)) WakeProducer();\n"),
     ("void NoteFramePresented() {\n", r"""void SubmitMark(std::atomic<bool>* done) {
    using namespace ring;
    Submit([done]() {
        done->store(true, std::memory_order_seq_cst);
        g_parkSignal.store(true, std::memory_order_seq_cst);
        WakeProducer();
    });
    Publish();
    WakeWorker();
}

bool SpinFor(const std::atomic<bool>* done) noexcept {
    for (int spin = 0; spin < 2048; ++spin) {
        if (done->load(std::memory_order_acquire)) return true;
        ring::CpuRelax();
    }
    return false;
}

void ParkBegin(const std::atomic<bool>* done) noexcept { ring::g_parked.store(done, std::memory_order_release); }
void ParkEnd() noexcept { ring::g_parked.store(nullptr, std::memory_order_release); }
bool Parked() noexcept { return ring::g_parked.load(std::memory_order_acquire) != nullptr; }
bool ParkedDone() noexcept {
    const auto* done = ring::g_parked.load(std::memory_order_acquire);
    return done != nullptr && done->load(std::memory_order_acquire);
}

// At most 1 ms, since the idle loop also feeds the sound.
void IdleWait() noexcept {
    using namespace ring;
    if (g_parkSignal.exchange(false, std::memory_order_seq_cst)) return;
    constexpr uint64_t kIdleNs = 1'000'000;
    g_wakeAt.store(~uint64_t{0}, std::memory_order_seq_cst);  // only the mark wakes it
#if defined(__SWITCH__)
    leventClear(&g_producerEvent);
    g_producerWaiting.store(true, std::memory_order_seq_cst);
    if (!g_parkSignal.load(std::memory_order_seq_cst)) leventWait(&g_producerEvent, kIdleNs);
#else
    std::unique_lock lock(g_mutex);
    g_producerWaiting.store(true, std::memory_order_seq_cst);
    if (!g_parkSignal.load(std::memory_order_seq_cst)) g_producerCv.wait_for(lock, std::chrono::nanoseconds(kIdleNs));
#endif
    g_producerWaiting.store(false, std::memory_order_relaxed);
    g_parkSignal.store(false, std::memory_order_seq_cst);
}

void NoteDrawDoneWait(uint64_t ns) noexcept {
    ring::Bump(ring::g_statSyncs[kSyncDrawDone]);
    ring::Bump(ring::g_statSyncWaitNs, ns);
}

void NoteFramePresented() {
"""),
     ("    Sync(kSyncOther);\n    detail::g_active.store(false, std::memory_order_release);\n",
      "    Sync(kSyncOther);\n    if (aurora_gx_worker_wake_batch) aurora_gx_worker_wake_batch(1);\n"
      "    detail::g_active.store(false, std::memory_order_release);\n"))

edit(RUNTIME + "gx_stubs.cpp",
     ("// Full GXDrawDone waits completed: once one has finished after some point,", """// Queues the wait and parks the guest thread until it is over. False when it cannot park here.
bool ParkUntilDrawn() {
    static const bool enabled = !kartpad_opt || kartpad_opt("gx_drawdone_park", 1) != 0;
    CpuContext* ctx = TryGetCpuContext();
    // A callback runs on a copy of the registers, and only the live ones may change threads.
    if (!enabled || ctx == nullptr || ctx != &GetPersistentCpuContext()) return false;
    static std::atomic<bool> marks[16];
    static uint32_t next = 0;
    std::atomic<bool>* done = &marks[next++ % 16u];
    done->store(false, std::memory_order_relaxed);
    const auto start = std::chrono::steady_clock::now();
    GxHle::SubmitMark(done);
    bool drawn = GxHle::SpinFor(done);
    if (!drawn) {
        const CpuContext saved = *ctx;  // the caller does not expect any register to change
        GxHle::ParkBegin(done);
        drawn = OS_HLE_WaitHostWork(ctx, done);
        GxHle::ParkEnd();
        *ctx = saved;
    }
    if (drawn) {
        GxHle::NoteDrawDoneWait(static_cast<uint64_t>(
            std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now() - start).count()));
    }
    return drawn;
}
// Full GXDrawDone waits completed: once one has finished after some point,"""),
     ("        GxHle::Submit(drawDone);\n        GxHle::Sync(GxHle::kSyncDrawDone);\n",
      "        GxHle::Submit(drawDone);\n        if (!ParkUntilDrawn()) GxHle::Sync(GxHle::kSyncDrawDone);\n"),
     ("#include <atomic>\nextern std::atomic<bool> g_drawdone_deferred;\n",
      "#include <atomic>\n#include <chrono>\nextern std::atomic<bool> g_drawdone_deferred;\n"
      "extern \"C\" bool OS_HLE_WaitHostWork(CpuContext* ctx, const std::atomic<bool>* done);  // os_sleep.cpp\n"))

# The display's ticks are left for the game's own wait, as before: one taken here would cost it a whole frame.
edit("build/wiicompiled-fpscr/runtime/src/hle/os/os_scheduler.cpp",
     ("                VI_HLE_PollRetrace(cpu);\n",
      "                const bool gxWait = GxHle::Parked();\n"
      "                const bool gxDone = gxWait && GxHle::ParkedDone();\n"
      "                if (!gxWait) VI_HLE_PollRetrace(cpu);\n"),
     ("                interruptContext.Release();\n                const uint32_t ilHeld = OsHostThread::IlReleaseAll();\n"
      "                if (OsHostThread::HostedThreadRunning()) {\n",
      "                if (gxDone) {\n"
      "                    GxHle::ParkEnd();  // nobody woke up: that thread was cancelled\n"
      "                    continue;\n"
      "                }\n"
      "                interruptContext.Release();\n                const uint32_t ilHeld = OsHostThread::IlReleaseAll();\n"
      "                if (gxWait) {\n"
      "                    GxHle::IdleWait();\n"
      "                } else if (OsHostThread::HostedThreadRunning()) {\n"))
path = WS / "build/wiicompiled-fpscr/runtime/src/hle/os/os_scheduler.cpp"
body = path.read_bytes().decode("utf8")
if "gx_hle_thread.h" not in body:
    at = body.index("#include ")
    path.write_bytes((body[:at] + "#include \"gx_hle_thread.h\"\n" + body[at:]).encode("utf8"))
print("GXDrawDone lets the other game threads run")

# Speed. Every draw queued 25 closures for a field that nothing reads (1.25 of 1.36 million records a second in
# Resort), each with its own flush and wake-up of the decode thread.
edit(RUNTIME + "gx_dl.cpp",
     ("            GXSetSourceVtxDesc(gxAttr, type);\n", ""))
edit(AURORA + "gx/gx_worker.cpp",
     ("std::atomic<bool> g_producerWaiting{false};\n",
      "std::atomic<bool> g_producerWaiting{false};\n"
      "std::atomic<uint64_t> g_producerTarget{0};  // read position the waiting producer needs\n"
      "uint32_t g_wakeBatch = 1;                   // producer-private: records per wake-up of the worker\n"
      "uint32_t g_unwoken = 0;                     // producer-private: records since the last one\n"),
     ("  const uint64_t start = now_ns();\n  uint64_t nextStallLog = start + kStallLogNs;\n",
      "  const uint64_t start = now_ns();\n  uint64_t nextStallLog = start + kStallLogNs;\n"
      "  g_producerTarget.store(target, std::memory_order_seq_cst);\n"),
     ("  g_statBytes.store(g_localBytes += payload, std::memory_order_relaxed);\n  wake_worker();\n",
      "  g_statBytes.store(g_localBytes += payload, std::memory_order_relaxed);\n"
      "  if (++g_unwoken >= g_wakeBatch || payload >= 16384) {\n    g_unwoken = 0;\n    wake_worker();\n  }\n"),
     ("    const uint64_t start = now_ns();\n    while (read != write) {\n",
      "    const uint64_t start = now_ns();\n    uint32_t retired = 0;\n    while (read != write) {\n"),
     ("      g_read.store(read, std::memory_order_seq_cst);\n      wake_producer();\n",
      "      if (++retired == 32 || read == write) {\n        retired = 0;\n"
      "        g_read.store(read, std::memory_order_seq_cst);\n"
      "        if (read >= g_producerTarget.load(std::memory_order_seq_cst)) wake_producer();\n      }\n"),
     ("bool enqueue_mode() noexcept {",
      "void wake_batch(uint32_t records) noexcept { g_wakeBatch = records; }\n"
      "void flush_wake() noexcept {\n  if (g_unwoken == 0) return;\n  g_unwoken = 0;\n  wake_worker();\n}\n\n"
      "bool enqueue_mode() noexcept {"),
     ("extern \"C\" void aurora_gx_worker_configure(int enabled) {",
      "extern \"C\" void aurora_gx_worker_wake_batch(int records) { aurora::gx::worker::wake_batch(uint32_t(records)); }\n"
      "extern \"C\" void aurora_gx_worker_flush_wake(void) { aurora::gx::worker::flush_wake(); }\n\n"
      "extern \"C\" void aurora_gx_worker_configure(int enabled) {"))

# The system gives a program cores 0-2. The game's core was idle for half of each frame, while the decoder and the
# renderer shared another one at the same priority. The renderer may now use all three, behind both of them.
# perf.cfg `fw_any_core 0` puts it back.
edit("switch/src/perf_switch.cpp",
     ("    case KARTPAD_ROLE_FRAME_WORKER: return 0x2B;\n",
      "    case KARTPAD_ROLE_FRAME_WORKER: return kartpad_perf_int(\"fw_any_core\", 1) != 0 ? 0x2D : 0x2B;\n"),
     ("    default:\n      mask = worker_mask();\n      ideal = lowest_core(mask);\n      break;\n",
      "    case KARTPAD_ROLE_FRAME_WORKER:\n      mask = worker_mask();\n"
      "      if (kartpad_perf_int(\"fw_any_core\", 1) != 0) mask |= guest_mask();\n"
      "      ideal = lowest_core(mask);\n      break;\n"
      "    default:\n      mask = worker_mask();\n      ideal = lowest_core(mask);\n      break;\n"))

# Textures that ask for 2x or 4x filtering got 8x or 16x. Now what the Wii does; perf.cfg `gpu_max_aniso`.
edit(AURORA + "aurora.cpp",
     ("    g_config.maxTextureAnisotropy = 16;\n",
      "    g_config.maxTextureAnisotropy = kartpad_opt ? kartpad_opt(\"gpu_max_aniso\", 4) : 16;\n"))
path = WS / (AURORA + "aurora.cpp")
body = path.read_bytes().decode("utf8")
at = body.index("\nnamespace aurora")
path.write_bytes((body[:at] + "\nextern \"C\" int kartpad_opt(const char* key, int fallback) __attribute__((weak));\n" +
                  body[at:]).encode("utf8"))
print("fewer records and wake-ups, renderer on all cores, filtering as on the Wii")

# Mii icons: a small picture copied twice in a row to one address counted as redrawn every frame, so a part whose
# shader was not ready yet was left out, for good. Small copies always wait for their shaders now. "[copy-lost]"
# names a picture the game still shows after its copy was dropped.
edit(AURORA + "dolphin/gx/GXFrameBuffer.cpp",
     ("  const bool persistentCopy = !aurora::gx::is_depth_format(texCopyFmt) && !producedConsecutively;\n",
      "  const bool smallCopy = logicalDstWidth <= 256 && logicalDstHeight <= 256;\n"
      "  const bool persistentCopy = !aurora::gx::is_depth_format(texCopyFmt) && (smallCopy || !producedConsecutively);\n"))
edit(AURORA + "gx/gx.cpp",
     ("void evict_copy_texture(const void* dest) noexcept {\n",
      "struct LostCopy {\n  u32 width, height, frame;\n  int format;\n};\n"
      "static absl::flat_hash_map<const void*, LostCopy> s_lostCopies;\n\n"
      "static void note_lost_copy(const GXTexObj_& obj) noexcept {\n"
      "  static int reported = 0;\n"
      "  if (s_lostCopies.empty() || reported >= 60) return;\n"
      "  const auto it = s_lostCopies.find(obj.data);\n"
      "  if (it == s_lostCopies.end()) return;\n"
      "  if (it->second.width == obj.width() && it->second.height == obj.height()) {\n"
      "    ++reported;\n"
      "    std::fprintf(stderr, \"[copy-lost] %p %ux%u fmt=%d: now read from memory as fmt=%d (dropped in frame %u, now %u)\\n\",\n"
      "                 obj.data, it->second.width, it->second.height, it->second.format, (int)obj.format(),\n"
      "                 it->second.frame, gfx::current_frame());\n"
      "  }\n"
      "  s_lostCopies.erase(it);\n"
      "}\n\n"
      "void evict_copy_texture(const void* dest) noexcept {\n"
      "  if (const auto lost = g_gxState.copyTextures.find(dest); lost != g_gxState.copyTextures.end()) {\n"
      "    if (s_lostCopies.size() > 512) s_lostCopies.clear();\n"
      "    s_lostCopies[dest] = {u32(lost->second.width), u32(lost->second.height), u32(gfx::current_frame()),\n"
      "                          int(lost->second.format)};\n"
      "  }\n"),
     ("  // A guest allocation can be recycled while an old GPU-only EFB copy still exists.\n",
      "  note_lost_copy(obj);\n"
      "  // A guest allocation can be recycled while an old GPU-only EFB copy still exists.\n"))
print("small pictures wait for their shaders")


# ---- After the seventh console test (2026-12-13) ------------------------------------------------------
# A pause in the HOME menu while the game waits for the graphics thread is not a hang either.
edit("build/wiicompiled-fpscr/runtime/src/hle/gx/gx_hle_thread.cpp",
     ("    uint64_t progressAt = start, lastBuilt = 0, lastRead = 0;\n",
      "    uint64_t progressAt = start, lastBuilt = 0, lastRead = 0, lastCheck = start;\n"),
     ("        if (pipes[5] != lastBuilt || read != lastRead) {\n",
      "        const bool paused = now - lastCheck > 2'000'000'000ull;\n"
      "        lastCheck = now;\n"
      "        if (paused || pipes[5] != lastBuilt || read != lastRead) {\n"))

# The GPU timer spans a whole frame, so it also counts the GPU waiting for the next commands. "busy" adds up only
# the parts between a submit's first and last command.
edit("switch/deko/device.cpp",
     ("constexpr uint32_t kTsSlots = 8;\n",
      "constexpr uint32_t kTsSlots = 8, kTsStride = 512, kTsParts = 14;\n"
      "uint32_t g_gpuPart = 0;\nuint64_t g_gpuBusySum = 0;\n"),
     ("kTsSlots * 64, \"GPU frame timer\"", "kTsSlots * kTsStride, \"GPU frame timer\""),
     ("g_gpuTs.gpu + (frame % kTsSlots) * 64 + uint32_t(end) * 16);\n}\n",
      "g_gpuTs.gpu + (frame % kTsSlots) * kTsStride + uint32_t(end) * 16);\n}\n"
      "void gpu_part_report(uint64_t frame, bool end) {\n"
      "    if (!g_gpuTs || g_gpuPart >= kTsParts) return;\n"
      "    dkCmdBufReportCounter(R.cmd, end ? DkCounter_Timestamp : DkCounter_TimestampPipelineTop,\n"
      "                          g_gpuTs.gpu + (frame % kTsSlots) * kTsStride + 64 + g_gpuPart * 32 + (end ? 16 : 0));\n"
      "    if (end) g_gpuPart++;\n"
      "}\n"),
     ("((frame - (kTsSlots - 1)) % kTsSlots) * 64);", "((frame - (kTsSlots - 1)) % kTsSlots) * kTsStride);"),
     ("    p[1] = p[3] = p[5] = 0;\n",
      "    uint64_t last = 0, busy = 0;\n"
      "    for (uint32_t i = 0; i < kTsParts; i++) {\n"
      "        volatile uint64_t* q = p + 8 + i * 4;\n"
      "        uint64_t from = dkTimestampToNs(q[1]);\n"
      "        const uint64_t to = dkTimestampToNs(q[3]);\n"
      "        q[1] = q[3] = 0;\n"
      "        if (from < last) from = last;\n"
      "        if (from && to > from && to - from < 1000000000ull) busy += to - from;\n"
      "        if (to > last) last = to;\n"
      "    }\n"
      "    if (a && b > a && b - a < 1000000000ull) g_gpuBusySum += busy;\n"
      "    p[1] = p[3] = p[5] = 0;\n"),
     ("    dklog(\"gpu frame: %.2f ms avg, %.2f ms max over %llu frames; barriers",
      "    dklog(\"gpu busy: %.2f ms avg\", double(g_gpuBusySum) / n / 1e6);\n    g_gpuBusySum = 0;\n"
      "    dklog(\"gpu frame: %.2f ms avg, %.2f ms max over %llu frames; barriers"),
     ("void submit_list() {\n    check_queue(\"a submit\");\n",
      "void submit_list(bool last = false) {\n    check_queue(\"a submit\");\n    gpu_part_report(R.frame + 1, true);\n"),
     ("    g_submits.submits++;\n}\n", "    g_submits.submits++;\n    if (!last) gpu_part_report(R.frame + 1, false);\n}\n"),
     ("    gpu_ts_report(frame, 0);\n", "    gpu_ts_report(frame, 0);\n    g_gpuPart = 0;\n    gpu_part_report(frame, false);\n"),
     ("    const uint64_t t3 = now_ns();\n    submit_list();\n", "    const uint64_t t3 = now_ns();\n    submit_list(true);\n"))
print("real GPU work measured")

# ---- ninth build: guest code -------------------------------------------------------------------------
# Table tennis dips (round 8): when the ball comes near, the collision code runs 2-3x longer and the game
# thread misses the frame. Every paired load and store there carried NaN clean-up that keeps an x86 build and
# this one identical; the console does not do it (psq_l and psq_st move the bits, psq_st flushes denormals).
edit("build/wiicompiled-fpscr/runtime/include/isa/ppc_isa_quantized.h",
     ("inline uint32x2_t PpcLoadPairPsqFloatBitsLanesInline(uint32x2_t lanes)\n{\n",
      "inline uint32x2_t PpcLoadPairPsqFloatBitsLanesInline(uint32x2_t lanes)\n{\n"
      "#if defined(__SWITCH__)\n    return lanes;\n#endif\n"),
     ("inline uint32x2_t PpcStorePairPsqFloatBitsLanesInline(uint32x2_t lanes)\n{\n",
      "inline uint32x2_t PpcStorePairPsqFloatBitsLanesInline(uint32x2_t lanes)\n{\n"
      "#if defined(__SWITCH__)\n"
      "    // A denormal lane keeps only its sign: its all-ones mask without the top bit clears the rest.\n"
      "    const uint32x2_t abs = vreinterpret_u32_f32(vabs_f32(vreinterpret_f32_u32(lanes)));\n"
      "    uint32x2_t clear = vshr_n_u32(vclt_u32(abs, vdup_n_u32(0x00800000u)), 1);\n"
      "    __asm__(\"\" : \"+w\"(clear));  // clang turns the shift into two more constants otherwise\n"
      "    return vbic_u32(lanes, clear);\n#endif\n"),
     ("    const uint32_t raw = PpcReadUnpairedPsqInline<uint32_t>(addr);\n"
      "    return PpcMakePairedResultInline(\n        PpcBitCastToFloatInline(raw),\n        1.0f).d;\n",
      "#if defined(__SWITCH__)\n    return PpcLoadSinglePsqFloatFlatInline(addr);\n#else\n"
      "    const uint32_t raw = PpcReadUnpairedPsqInline<uint32_t>(addr);\n"
      "    return PpcMakePairedResultInline(\n        PpcBitCastToFloatInline(raw),\n        1.0f).d;\n#endif\n"),
     ("    const uint32_t raw = PpcReadUnpairedPsqStackInline<uint32_t>(addr);\n"
      "    return PpcMakePairedResultInline(PpcBitCastToFloatInline(raw), 1.0f).d;\n",
      "#if defined(__SWITCH__)\n    return PpcLoadSinglePsqFloatFlatInline(addr);\n#else\n"
      "    const uint32_t raw = PpcReadUnpairedPsqStackInline<uint32_t>(addr);\n"
      "    return PpcMakePairedResultInline(PpcBitCastToFloatInline(raw), 1.0f).d;\n#endif\n"),
     ("    const uint32_t first = PpcConvertToSingleFTZInline(\n"
      "        PpcBitCastToU64Inline(static_cast<double>(PpcGetPs0Inline(value))));\n"
      "    PpcWriteUnpairedPsqInline(addr, first);\n",
      "#if defined(__SWITCH__)\n    MemoryInline::FlatWrite32(addr, PpcPs0BitsFlushedInline(value));\n#else\n"
      "    const uint32_t first = PpcConvertToSingleFTZInline(\n"
      "        PpcBitCastToU64Inline(static_cast<double>(PpcGetPs0Inline(value))));\n"
      "    PpcWriteUnpairedPsqInline(addr, first);\n#endif\n"),
     ("    const uint32_t first = PpcConvertToSingleFTZInline(\n"
      "        PpcBitCastToU64Inline(static_cast<double>(PpcGetPs0Inline(value))));\n"
      "    PpcWriteUnpairedPsqStackInline(addr, first);\n",
      "#if defined(__SWITCH__)\n    MemoryInline::FlatWriteRam32(addr, PpcPs0BitsFlushedInline(value));\n#else\n"
      "    const uint32_t first = PpcConvertToSingleFTZInline(\n"
      "        PpcBitCastToU64Inline(static_cast<double>(PpcGetPs0Inline(value))));\n"
      "    PpcWriteUnpairedPsqStackInline(addr, first);\n#endif\n"),
     ("MKW_PPC_FORCE_INLINE double PpcLoadSinglePsqFloatFastInline(uint32_t addr)\n",
      "#if defined(__SWITCH__)\n"
      "// Straight from the flat view, like the scalar loads and the pair load above (it went through a page\n"
      "// table); lane 0 is ps1 = 1.0, lane 1 is ps0.\n"
      "MKW_PPC_FORCE_INLINE double PpcLoadSinglePsqFloatFlatInline(uint32_t addr)\n{\n"
      "    uint32_t raw;\n    std::memcpy(&raw, MKW_FLAT_GUEST_BASE + addr, sizeof(raw));\n"
      "    const uint32x2_t lanes = vreinterpret_u32_u8(vrev32_u8(vreinterpret_u8_u32(vdup_n_u32(raw))));\n"
      "    return PpcM128ToPsInline(vzip1_f32(vdup_n_f32(1.0f), vreinterpret_f32_u32(lanes)));\n}\n\n"
      "MKW_PPC_FORCE_INLINE uint32_t PpcPs0BitsFlushedInline(double value)\n{\n"
      "    return vget_lane_u32(PpcStorePairPsqFloatBitsLanesInline(\n"
      "        vreinterpret_u32_f32(PpcPsToM128Inline(value))), 1);\n}\n#endif\n\n"
      "MKW_PPC_FORCE_INLINE double PpcLoadSinglePsqFloatFastInline(uint32_t addr)\n"))
# The same four bits without a select, so a branch on one of them becomes one compare and one branch
# (ordered compares are false for a NaN already).
edit("build/wiicompiled-fpscr/runtime/include/isa/ppc_isa_cr.h",
     ("    uint32_t value = (std::isnan(a) || std::isnan(b)) ? 0x1u :\n"
      "        ((a < b ? 0x8u : 0u) | (a > b ? 0x4u : 0u) | (a == b ? 0x2u : 0u));\n",
      "    uint32_t value = (a < b ? 0x8u : 0u) | (a > b ? 0x4u : 0u) | (a == b ? 0x2u : 0u) |\n"
      "        (std::isunordered(a, b) ? 0x1u : 0u);\n"))
# fmadds and friends on values that are singles already: one fused single operation, rounded once as the
# console does, instead of a double one with a conversion before and after. build_nx.py (single_fma) uses
# these only where every operand is seen to be a single.
edit("build/wiicompiled-fpscr/runtime/include/ppc_runtime.h",
     ("inline bool PpcFnmsubStateInline(double& d, double a, double c, double b) {",
      "#if defined(__SWITCH__) && !KARTPAD_SCALAR_FP_EXCEPTIONS\n"
      "inline void PpcFmaddsSinglesInline(double& d, double a, double c, double b) {\n"
      "    d = std::fma(static_cast<float>(a), static_cast<float>(c), static_cast<float>(b));\n}\n"
      "inline void PpcFmsubsSinglesInline(double& d, double a, double c, double b) {\n"
      "    d = std::fma(static_cast<float>(a), static_cast<float>(c), -static_cast<float>(b));\n}\n"
      "inline void PpcFnmaddsSinglesInline(double& d, double a, double c, double b) {\n"
      "    d = -std::fma(static_cast<float>(a), static_cast<float>(c), static_cast<float>(b));\n}\n"
      "inline void PpcFnmsubsSinglesInline(double& d, double a, double c, double b) {\n"
      "    d = -std::fma(static_cast<float>(a), static_cast<float>(c), -static_cast<float>(b));\n}\n#endif\n"
      "inline bool PpcFnmsubStateInline(double& d, double a, double c, double b) {"))
print("guest float code shortened")

# ---- ninth build: graphics, sound, heap ---------------------------------------------------------------
# "Which vertex layout is set?" (asked for every effect): the game's own copy answers. It used to stop and wait
# for the graphics thread every 64 questions at the latest, and after every draw (perf.cfg
# gxh_vertex_payload_shadow 0), up to 4,700 times a second: a third of the game's time when effects are on
# screen. The graphics thread now compares the copy when it gets to the same point; one difference turns the copy off.
edit("build/wiicompiled-fpscr/runtime/src/hle/gx/gx_vertex.cpp",
     ("    if (mode == 0) {\n        GxHle::Sync(GxHle::kSyncVtxGetter);\n        return false;\n    }\n"
      "    const bool check = mode >= 2",
      "    if (mode == 0) {\n"
      "        if (g_vtxDescKnown) GxHle::VtxShadowInvalidate();\n"
      "        GxHle::Sync(GxHle::kSyncVtxGetter);\n        return false;\n    }\n"
      "    static const int later = kartpad_opt ? kartpad_opt(\"gxh_vtx_check_every\", 16) : 16;\n"
      "    if (mode == 1 && later > 0 && (formats ? g_vtxShadowValid : g_vtxDescKnown)) {\n"
      "        if (++g_vtxShadowChecks % static_cast<uint32_t>(later) == 0) QueueVtxCheck();\n"
      "        return true;\n    }\n"
      "    const bool check = mode >= 2"),
     ("// Guest thread, deferring: makes the shadow equal to the HLE-owned state (or reports that it is\n",
      "// The whole layout and one format row, compared on the HLE thread in order with the commands around it.\n"
      "void QueueVtxCheck() {\n"
      "    struct Check {\n"
      "        GXAttrType desc[GX_VA_MAX_ATTR];\n        VtxAttrFmt fmt[GX_VA_MAX_ATTR];\n"
      "        uint32_t known;\n        uint32_t row;\n"
      "        void operator()() const {\n"
      "            bool same = std::memcmp(desc, g_hleGxState.vtxDesc, sizeof(desc)) == 0;\n"
      "            for (uint32_t a = 0; same && a < GX_VA_MAX_ATTR; ++a) {\n"
      "                if (known & (1u << a)) same = SameFmt(fmt[a], g_hleGxState.vtxAttrFmt[row][a]);\n"
      "            }\n"
      "            if (!same) TurnVtxShadowOff(\"a later check found a difference\");\n"
      "        }\n    };\n"
      "    static uint32_t next = 0;\n"
      "    Check check;\n    check.row = next++ % GX_MAX_VTXFMT;\n    check.known = g_vtxFmtKnown[check.row];\n"
      "    std::memcpy(check.desc, g_vtxShadow.desc, sizeof(check.desc));\n"
      "    std::memcpy(check.fmt, g_vtxShadow.fmt[check.row], sizeof(check.fmt));\n"
      "    GxHle::Submit(check);\n}\n\n"
      "// Guest thread, deferring: makes the shadow equal to the HLE-owned state (or reports that it is\n"))

# The sound mixer ran only on the graphics thread's core and behind it, and the game waits for it. Now any worker
# core will do (perf.cfg mix_any_core 0 = before). The idle loop asks without taking the mixer's lock.
edit("switch/src/perf_switch.cpp",
     ("      ideal = index == 0 ? highest_core(mask) : lowest_core(mask);\n      mask = u64{1} << ideal;\n",
      "      ideal = index == 0 ? highest_core(mask) : lowest_core(mask);\n"
      "      if (index != 0 || kartpad_perf_int(\"mix_any_core\", 1) == 0) mask = u64{1} << ideal;\n"))
edit("build/wiicompiled-fpscr/runtime/src/hle/audio/ax_mix.cpp",
     ("        std::lock_guard<std::mutex> lock(m_mixMutex);\n        return m_mixPending || m_mixBusy;\n",
      "        return m_mixInFlight.load(std::memory_order_acquire);\n"))

# Host heap: pools for small blocks (tooling/malloc_switch.c says why).
(WS / "switch/src/malloc_switch.c").write_bytes((Path(__file__).parent / "malloc_switch.c").read_bytes())
edit("switch/cmake/GraphicsLink.cmake",
     ("    target_link_options(${target} PRIVATE \"LINKER:--wrap=malloc\")\n",
      "    foreach(_symbol malloc _malloc_r _free_r _calloc_r _realloc_r _memalign_r)\n"
      "      target_link_options(${target} PRIVATE \"LINKER:--wrap=${_symbol}\")\n    endforeach()\n"))
edit("switch/deko/device.cpp",
     ("extern \"C\" struct mallinfo mallinfo(void);\n",
      "extern \"C\" struct mallinfo mallinfo(void);\nextern \"C\" void kartpad_heap_report(char*, size_t);  // malloc_switch.c\n"
      "extern \"C\" int kartpad_heap_survivor(char*, size_t);\n"),
     ("          size_t(heap.fordblks) >> 20, size_t(heap.ordblks));\n    gpu_ts_log(n);\n",
      "          size_t(heap.fordblks) >> 20, size_t(heap.ordblks));\n"
      "    char pools[192];\n    kartpad_heap_report(pools, sizeof(pools));\n"
      "    dklog(\"heap: %zu MiB in use, of which %s\", size_t(heap.uordblks) >> 20, pools);\n"
      "    char kept[256];\n    for (int i = 0; i < 3 && kartpad_heap_survivor(kept, sizeof(kept)); i++) dklog(\"heap: %s\", kept);\n"
      "    gpu_ts_log(n);\n"))
print("heap pools, vertex questions and mixer set")

# The Mii face and hair parts come from the console itself (tooling/mii/mii_parts.h), once, at the first start.
for _name in ("mii_parts.c", "mii_parts.h", "mii_texture.c"):
    (WS / "switch/src" / _name).write_bytes((Path(__file__).parent / "mii" / _name).read_bytes())
edit("switch/CMakeLists.txt",
     ("    src/runtime_host_switch.cpp\n", "    src/runtime_host_switch.cpp\n    src/mii_parts.c\n    src/mii_texture.c\n"),
     ("add_library(kartpad_switch_shim STATIC ${SWITCH_SHIM_SOURCES})\n",
      "set_source_files_properties(src/mii_parts.c PROPERTIES INCLUDE_DIRECTORIES \"$ENV{DEVKITPRO}/portlibs/switch/include\")  # zlib.h\nadd_library(kartpad_switch_shim STATIC ${SWITCH_SHIM_SOURCES})\n"))
edit("switch/src/runtime_host_switch.cpp",
     ("#include \"runtime/disc_extractor.h\"\n", "extern \"C\" {\n#include \"mii_parts.h\"\n}\n#include \"runtime/disc_extractor.h\"\n"),
     ("void EnsureMiiParts() {\n  std::error_code ec;\n  if (fs::is_regular_file(kFaceLib, ec)) return;\n",
      """std::vector<unsigned char> ReadWhole(const char* path) {
  std::ifstream in(path, std::ios::binary);
  return std::vector<unsigned char>((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
}

// System archive 0100000000000802 holds the Mii parts of every Switch. It is only read.
bool MakeMiiPartsFromConsole() {
  std::printf("\\nPreparing the Mii characters from this console. This happens once.\\n");
  consoleUpdate(nullptr);
  FsStorage storage;
  if (R_FAILED(fsOpenDataStorageByDataId(&storage, 0x0100000000000802ULL, NcmStorageId_BuiltInSystem))) return false;
  if (R_FAILED(romfsMountFromStorage(storage, 0, "mii"))) {
    fsStorageClose(&storage);
    return false;
  }
  const std::vector<unsigned char> shape = ReadWhole("mii:/ShapeMid.dat"), texture = ReadWhole("mii:/NXTextureMidSRGB.dat");
  romfsUnmount("mii");
  size_t size = 0;
  unsigned char* made = mii_parts_make(shape.data(), shape.size(), texture.data(), texture.size(), &size);
  if (!made) return false;
  std::error_code ec;
  fs::create_directories(fs::path(kFaceLib).parent_path(), ec);
  const std::string part = std::string(kFaceLib) + ".new";
  std::ofstream out(part, std::ios::binary | std::ios::trunc);
  out.write(reinterpret_cast<const char*>(made), static_cast<std::streamsize>(size));
  out.close();
  std::free(made);
  if (!out) return false;
  fs::rename(part, kFaceLib, ec);
  std::printf(ec ? "The Mii parts could not be written.\\n" : "Mii parts ready, %zu bytes.\\n", size);
  return !ec;
}

void EnsureMiiParts() {
  std::error_code ec;
  if (fs::is_regular_file(kFaceLib, ec)) return;
  if (MakeMiiPartsFromConsole()) return;
"""),
     ("#include <cstdio>\n", "#include <cstdio>\n#include <cstdlib>\n"),
     ("      \"\\nMii parts not found (%s).\\n\"\n", "      \"\\nThis console's Mii parts could not be read, and there is no %s.\\n\"\n"))
print("Mii parts from the console")

# Version 1.1 (see edits_11.py).
import runpy  # noqa: E402
sys.argv = [str(Path(__file__).with_name("edits_11.py")), str(WS)]
runpy.run_path(sys.argv[0], run_name="__main__")

# ---- 1.1: Nintendo's 460.8 MHz handheld GPU profile (the user's choice, 2026-12-15) -----------------------------
# apm configuration 0x92220008 is one of the console's own handheld modes (CPU 1020, GPU 460.8, memory 1331.2 MHz),
# which retail games use; it is not an overclock. Chosen once per session the way a game does, docked untouched,
# put back at exit, and skipped when the handheld profile is not the default or a clock tool already set the GPU.
# perf.cfg `gpu_handheld_460 0` leaves the default (307.2 MHz). After KartPadNX 0.6.0's perf_switch.cpp.
HANDHELD = r"""// Nintendo's 460.8 MHz handheld profile (extra_edits.py, 1.1). Not an overclock; see the note there.
constexpr u32 kApmHandheldDefault = 0x00020003u, kApmHandheld460 = 0x92220008u;
bool g_apmRestore = false;

void restore_handheld_profile() {
  if (g_apmRestore) apmSetPerformanceConfiguration(ApmPerformanceMode_Normal, kApmHandheldDefault);
}

void apply_handheld_profile(ClkrstSession* gpu) {  // gpu: null when clkrst is unavailable
  if (kartpad_perf_int("gpu_handheld_460", 1) == 0) return;
  const char* skip = nullptr;
  u32 config = 0, gpuHz = 0;
  ApmPerformanceMode mode = ApmPerformanceMode_Invalid;
  if (R_FAILED(apmInitialize())) {
    skip = "apm unavailable";
  } else if (R_FAILED(apmGetPerformanceConfiguration(ApmPerformanceMode_Normal, &config)) ||
             config != kApmHandheldDefault) {
    skip = "handheld profile already changed";
  } else if (gpu && R_SUCCEEDED(apmGetPerformanceMode(&mode)) && R_SUCCEEDED(clkrstGetClockRate(gpu, &gpuHz)) &&
             gpuHz != 0 && gpuHz / 1000000u != (mode == ApmPerformanceMode_Boost ? 768u : 307u)) {
    skip = "GPU clock already set by another tool";
  } else if (R_FAILED(apmSetPerformanceConfiguration(ApmPerformanceMode_Normal, kApmHandheld460))) {
    skip = "apm refused 0x92220008";
  } else {
    g_apmRestore = true;  // the apm session stays open: the profile belongs to it
    std::atexit(restore_handheld_profile);
  }
  std::fprintf(stderr, "[clk] handheld GPU profile: %s (was 0x%08x, GPU %u MHz %s)\n",
               skip ? skip : "460.8 MHz (apm 0x92220008)", config, gpuHz / 1000000u,
               mode == ApmPerformanceMode_Boost ? "docked" : mode == ApmPerformanceMode_Normal ? "handheld" : "mode unread");
}

struct Clocks {
"""
edit("switch/src/perf_switch.cpp",
     ("struct Clocks {\n", HANDHELD),
     ("                  : -1;\n    }\n    return state == 1;\n",
      "                  : -1;\n      apply_handheld_profile(state == 1 ? &gpu : nullptr);\n    }\n    return state == 1;\n"))
if "#include <cstdlib>" not in (WS / "switch/src/perf_switch.cpp").read_text(encoding="utf8"):
    edit("switch/src/perf_switch.cpp", ("#include <cstdio>\n", "#include <cstdio>\n#include <cstdlib>\n"))
print("460.8 MHz handheld profile added")

# The GPU starts on the frame when Aurora submits it, not at the present (KartPadNX 0.6.0 by KawaiiBunga,
# gpu_submit_kickoff, 2dbe9113). Before, the submit only queued the passes and the GPU could sit idle until
# dkQueuePresentImage flushed them. perf.cfg `gpu_submit_kickoff 0` brings the old submit back.
edit("switch/deko/backend_commands.cpp",
     ("  swdk::gpu_scene_end();\n  swdk::submit(\"Aurora queue submit\");\n",
      "  swdk::gpu_scene_end();\n"
      "  static const bool kickoff = !kartpad_opt || kartpad_opt(\"gpu_submit_kickoff\", 1) != 0;\n"
      "  if (kickoff)\n"
      "    swdk::submit_readback(\"Aurora queue submit\");  // submit + dkQueueFlush\n"
      "  else\n"
      "    swdk::submit(\"Aurora queue submit\");\n"))
print("GPU starts at the queue submit")

# ---- 1.5: vertex strides cached per format (table tennis profile, 2026-12-19) ------------------------------------
# ShadowStrideFor walked all 26 attributes for every draw command and every display list the game thread followed,
# though the layout changes rarely: ~2-3 % of the game thread in table tennis. Each writer of the guest's layout copy
# now bumps a version and the stride of each format is kept until it moves. perf.cfg `gxh_stride_cache` 0 = off,
# 2 = also compute the old way and turn the shadow off (the safe fallback) on any difference.
_V = "build/wiicompiled-fpscr/runtime/src/hle/gx/gx_vertex.cpp"
edit(_V,
     ("uint32_t g_vtxFmtKnown[GX_MAX_VTXFMT]{};\n",
      "uint32_t g_vtxFmtKnown[GX_MAX_VTXFMT]{};\n"
      "uint64_t g_vtxLayoutVer = 1;   // guest thread only: bumped by every write to the shadow layout\n"),
     ("void ShadowVtxDesc(uint32_t a, uint32_t t) {\n    GxHle::detail::g_vertexPayloadBytes = 0;\n",
      "void ShadowVtxDesc(uint32_t a, uint32_t t) {\n    GxHle::detail::g_vertexPayloadBytes = 0;\n"
      "    ++g_vtxLayoutVer;\n"),
     ("void ShadowVtxFmt(uint32_t vf, uint32_t a, uint32_t c, uint32_t t, uint32_t fr) {\n"
      "    GxHle::detail::g_vertexPayloadBytes = 0;\n",
      "void ShadowVtxFmt(uint32_t vf, uint32_t a, uint32_t c, uint32_t t, uint32_t fr) {\n"
      "    GxHle::detail::g_vertexPayloadBytes = 0;\n    ++g_vtxLayoutVer;\n"),
     ("            TurnVtxShadowOff(\"verify mismatch (a writer is not tracked)\");\n",
      "            TurnVtxShadowOff(\"verify mismatch (a writer is not tracked)\");\n            ++g_vtxLayoutVer;\n"),
     ("    if (g_vtxShadowOff.load(std::memory_order_relaxed)) {\n        g_vtxShadowValid = false;\n",
      "    if (g_vtxShadowOff.load(std::memory_order_relaxed)) {\n        ++g_vtxLayoutVer;\n"
      "        g_vtxShadowValid = false;\n"),
     ("    std::memcpy(g_vtxShadow.desc, g_hleGxState.vtxDesc, sizeof(g_vtxShadow.desc));\n",
      "    ++g_vtxLayoutVer;\n    std::memcpy(g_vtxShadow.desc, g_hleGxState.vtxDesc, sizeof(g_vtxShadow.desc));\n"),
     ("        for (auto& mask : g_vtxFmtKnown) mask = 0;\n",
      "        for (auto& mask : g_vtxFmtKnown) mask = 0;\n        ++g_vtxLayoutVer;\n"),
     ("void ShadowApplyCp(uint8_t reg, uint32_t value) {\n",
      "void ShadowApplyCp(uint8_t reg, uint32_t value) {\n    ++g_vtxLayoutVer;\n"),
     ("        for (int i = 0; i < 26; ++i) g_vtxShadow.desc[i] = GX_NONE;\n",
      "        for (int i = 0; i < 26; ++i) g_vtxShadow.desc[i] = GX_NONE;\n        ++g_vtxLayoutVer;\n"),
     ("bool ShadowStrideFor(uint32_t vf, uint32_t& stride) {\n    stride = 0;\n",
      "bool ShadowStrideForSlow(uint32_t vf, uint32_t& stride);\n"
      "uint64_t g_strideVer[8]{};\nuint32_t g_strideVal[8]{};\nbool g_strideOk[8]{};\n"
      "bool ShadowStrideFor(uint32_t vf, uint32_t& stride) {\n"
      "    static const int mode = kartpad_opt ? kartpad_opt(\"gxh_stride_cache\", 1) : 1;\n"
      "    if (mode == 0 || vf >= 8) return ShadowStrideForSlow(vf, stride);\n"
      "    if (g_strideVer[vf] == g_vtxLayoutVer) {\n"
      "        stride = g_strideVal[vf];\n"
      "        if (mode == 2) {\n"
      "            uint32_t fresh = 0;\n"
      "            const bool ok = ShadowStrideForSlow(vf, fresh);\n"
      "            if (ok != g_strideOk[vf] || (ok && fresh != stride)) {\n"
      "                TurnVtxShadowOff(\"stride cache differs (an untracked layout write)\");\n"
      "                ++g_vtxLayoutVer;\n"
      "                stride = fresh;\n"
      "                return ok;\n"
      "            }\n"
      "        }\n"
      "        return g_strideOk[vf];\n"
      "    }\n"
      "    const bool ok = ShadowStrideForSlow(vf, stride);\n"
      "    g_strideVer[vf] = g_vtxLayoutVer;\n    g_strideVal[vf] = stride;\n    g_strideOk[vf] = ok;\n"
      "    return ok;\n}\n"
      "bool ShadowStrideForSlow(uint32_t vf, uint32_t& stride) {\n    stride = 0;\n"))
print("vertex strides cached per format")

# ---- 2026-12-26: from the other ports ----
# The sound clock also ticks when a picture is finished just in time: the wait for the screen serviced it
# only when more than 2.5 ms were left, so a busy scene could leave the sound without a tick (MK Deception).
edit("build/wiicompiled-fpscr/runtime/src/hle/vi.cpp",
     ("        break;\n    }\n    VI_HLE_ProcessRetracesDeferred(1);\n}\n",
      "        break;\n    }\n    VI_HLE_ProcessRetracesDeferred(1);\n    OS_HLE_ProcessAlarmsDeferred(8);\n    Audio_HLE_PollDeferred();\n}\n"))
# Paired loads and stores with a scale: powers of two are built directly (same bits as ldexp, work of
# MK Deception's scripts/psq_test.cpp), and the integer formats no longer take the slowest path.
PSQ = [("        ? std::ldexp(1.0f, static_cast<int>(scale))\n        : std::ldexp(1.0f, -(64 - static_cast<int>(scale)));",
        "        ? PpcPowerOfTwoInline(static_cast<int>(scale))\n        : PpcPowerOfTwoInline(-(64 - static_cast<int>(scale)));"),
       ("        ? std::ldexp(1.0f, -static_cast<int>(scale))\n        : std::ldexp(1.0f, static_cast<int>(64u - scale));",
        "        ? PpcPowerOfTwoInline(-static_cast<int>(scale))\n        : PpcPowerOfTwoInline(static_cast<int>(64u - scale));"),
       ("#include \"big_endian.h\"\n", "#include \"big_endian.h\"\n\nconstexpr float PpcPowerOfTwoInline(int exponent)  // -32 to 32\n{\n"
        "    return __builtin_bit_cast(float, static_cast<uint32_t>(127 + exponent) << 23);\n}\n")]
_T4 = (("4", "uint8_t"), ("5", "uint16_t"), ("6", "int8_t"), ("7", "int16_t"))
PSQ.append(("return PpcLoadPairPsqIntegerFastInline<int16_t>(addr);\n        default:\n            break;\n",
            "return PpcLoadPairPsqIntegerFastInline<int16_t>(addr);\n        default:\n            switch ((gqr >> 16) & 0x7u)\n            {\n"
            + "".join(f"            case {n}u: return PpcLoadPairPsqIntegerFastInline<{ty}>(addr, (gqr >> 24) & 0x3Fu);\n" for n, ty in _T4)
            + "            default: break;\n            }\n            break;\n"))
PSQ.append(("PpcStorePairPsqQuantizedFastInline<uint8_t>(addr, value, 61u);\n            return;\n        default:\n            break;\n",
            "PpcStorePairPsqQuantizedFastInline<uint8_t>(addr, value, 61u);\n            return;\n        default:\n            switch (gqr & 0x7u)\n            {\n"
            + "".join(f"            case {n}u: PpcStorePairPsqQuantizedFastInline<{ty}>(addr, value, (gqr >> 8) & 0x3Fu); return;\n" for n, ty in _T4)
            + "            default: break;\n            }\n            break;\n"))
edit("build/wiicompiled-fpscr/runtime/include/isa/ppc_isa_quantized.h", *PSQ)
print("sound clock at every retrace, scaled paired loads and stores")

# ---- 2026-12-26: GPU ----
# Ten shader optimisations whose pixels are identical (shader_edits.py). The shader caches are rebuilt with them.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from shader_edits import SHADER_EDITS
edit("build/wiicompiled-fpscr/aurora-main/lib/gx/shader.cpp", *SHADER_EDITS)
# A pipeline change sends only the fixed state that differs from what the pass already has, and a
# viewport or scissor set again to the same rectangle is not sent.
edit("switch/deko/backend_internal.h",
     ("  bool splitAlphaDirty = false;\n",
      "  bool splitAlphaDirty = false;\n"
      "  // Fixed state as last sent in this pass; valid while boundPipeline is set.\n"
      "  DkRasterizerState raster{};\n  DkDepthStencilState depth{};\n  DkColorState color{};\n  DkColorWriteState write{};\n"
      "  DkBlendState blend{};\n  std::array<float, 3> bias{};\n  bool vertexInput = true;\n"))
edit("switch/deko/backend_commands.cpp",
     ("#include <cstdlib>\n", "#include <cstdlib>\n#include <cstring>\n"),
     ("bool bind_pipeline() {\n",
      "template <class T> static bool changed(bool first, T &last, const T &now) {\n"
      "  if (!first && std::memcmp(&last, &now, sizeof(T)) == 0) return false;\n  last = now;\n  return true;\n}\n"
      "bool bind_pipeline() {\n"),
     ("    dkCmdBufBindRasterizerState(R.cmd, &p->raster);\n    dkCmdBufBindDepthStencilState(R.cmd, &p->depth);\n"
      "    dkCmdBufBindColorState(R.cmd, &p->color);\n    dkCmdBufBindColorWriteState(R.cmd, &p->write);\n    auto blend = p->blend;\n",
      "    const bool first = !state.boundPipeline, split = state.splitAlphaDirty;\n"
      "    if (changed(first, state.raster, p->raster)) dkCmdBufBindRasterizerState(R.cmd, &p->raster);\n"
      "    if (changed(first || split, state.depth, p->depth)) dkCmdBufBindDepthStencilState(R.cmd, &p->depth);\n"
      "    if (changed(first, state.color, p->color)) dkCmdBufBindColorState(R.cmd, &p->color);\n"
      "    if (changed(first || split, state.write, p->write)) dkCmdBufBindColorWriteState(R.cmd, &p->write);\n    auto blend = p->blend;\n"),
     ("    dkCmdBufBindBlendStates(R.cmd, 0, &blend, 1);\n    dkCmdBufSetDepthBias(R.cmd, p->bias[0], p->bias[1], p->bias[2]);\n"
      "    dkCmdBufBindVtxAttribState(",
      "    if (changed(first || split, state.blend, blend)) dkCmdBufBindBlendStates(R.cmd, 0, &blend, 1);\n"
      "    if (changed(first, state.bias, {p->bias[0], p->bias[1], p->bias[2]})) dkCmdBufSetDepthBias(R.cmd, p->bias[0], p->bias[1], p->bias[2]);\n"
      "    const bool vertexInput = !p->attributes.empty() || !p->vertexStates.empty();\n"
      "    if (first || vertexInput || state.vertexInput) {\n    dkCmdBufBindVtxAttribState("),
     ("                               p->vertexStates.size());\n    state.boundPipeline = p.get();\n",
      "                               p->vertexStates.size());\n    }\n    state.vertexInput = vertexInput;\n    state.boundPipeline = p.get();\n"),
     ("    DkViewport v{x, y, w, h, near, far};\n", "    DkViewport v{x, y, w, h, near, far};\n    if (std::memcmp(&kd::state.viewport, &v, sizeof v) == 0) return;\n"),
     ("    DkScissor s{x, y, w, h};\n", "    DkScissor s{x, y, w, h};\n    if (std::memcmp(&kd::state.scissor, &s, sizeof s) == 0) return;\n"))
print("ten shader optimisations, unchanged GPU state not sent again")

# The renderer thread's bookkeeping (deko_fast.py).
import deko_fast  # noqa: E402

deko_fast.apply(edit)

# The graphics decode thread and the worker behind it (gxh_fast.py).
import gxh_fast  # noqa: E402

gxh_fast.apply(edit)

# Nothing reads the vertex layout every frame any more (natives.py).
import natives  # noqa: E402

natives.apply(edit)

# GPU copies nothing needs (gpu_fast.py).
import gpu_fast  # noqa: E402

gpu_fast.apply(edit)

# Less work for the graphics worker (gxw_fast.py).
import gxw_fast  # noqa: E402

gxw_fast.apply(edit, AURORA)

# Rows of primitives, shared copy targets (run_fast.py).
import run_fast  # noqa: E402

run_fast.apply(edit, AURORA, WS)
