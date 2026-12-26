"""GPU work that never reached the picture (extra_edits.py, both games).

A GX copy that also clears was made in two steps: the frame buffer was first copied to a scratch image, the texture
was made from that, and the clear came after. The texture is always made before the pass that clears begins
(render_impl), so the scratch image holds what the frame buffer still holds. It is left out where reading the frame
buffer itself gives the same bits: a plain copy, or a shader pass whose scratch image would be the whole target with
the same size (same coordinates, same filter). It stays for a cropped shader pass, whose coordinates would be rounded
differently.

The GPU bench (perf.cfg `gpu_bench N`, off by default) compares two ways of drawing on the console while the game is
played: they take turns every 40 frames, so both see the same scenes, and the log gets the GPU time of each:
1 = the scratch copies above against none, 2 = the other `dk_pass_l2`.
"""

BENCH = r"""
// GPU bench (gpu_fast.py): frames 0-39 as set, 40-79 the other way, and so on; the first 10 after a change do not count.
constexpr uint64_t kBenchTurn = 40, kBenchSkip = 10;
uint64_t g_benchBarriers[kTsSlots] = {};
int bench_option() {
    static const int option = kartpad_opt ? kartpad_opt("gpu_bench", 0) : 0;
    return option;
}
void bench_turn(uint64_t frame) {
    if (bench_option()) wsports_bench_other = (frame / kBenchTurn) & 1 ? bench_option() : 0;
}
void bench_note(uint64_t frame, uint64_t busyNs, uint64_t sceneNs) {
    if (!bench_option() || frame % kBenchTurn < kBenchSkip) return;
    constexpr size_t kFrames = 600;
    static std::vector<float> busy[2], scene[2];
    static double barriers[2] = {};
    const int way = int((frame / kBenchTurn) & 1);
    busy[way].push_back(float(busyNs) / 1e6f);
    scene[way].push_back(float(sceneNs) / 1e6f);
    barriers[way] += double(g_benchBarriers[(frame + 1) % kTsSlots] - g_benchBarriers[frame % kTsSlots]);
    if (busy[0].size() < kFrames || busy[1].size() < kFrames) return;
    for (int i = 0; i < 2; ++i) {
        const double n = double(busy[i].size());
        double sum = 0, sceneSum = 0;
        for (float v : busy[i]) sum += v;
        for (float v : scene[i]) sceneSum += v;
        std::sort(busy[i].begin(), busy[i].end());
        dklog("gpu bench %d, %s: busy %.3f ms mean, %.3f median, %.3f p95; picture %.3f ms; barriers %.1f; %d frames",
              bench_option(), i ? "other way" : "as set", sum / n, double(busy[i][size_t(n / 2)]),
              double(busy[i][size_t(n * 0.95)]), sceneSum / n, barriers[i] / n, int(n));
        busy[i].clear(), scene[i].clear();
        barriers[i] = 0;
    }
}
"""


def apply(edit):
    common = "build/wiicompiled-fpscr/aurora-main/lib/gfx/common.cpp"
    edit(common,
         ("  prevPass.snapshotColorResolveSource =\n"
          "      !gx::is_depth_format(resolveFormat) && (clearColor || clearAlpha || clearDepth);\n",
          "  prevPass.snapshotColorResolveSource =\n"
          "      !gx::is_depth_format(resolveFormat) && (clearColor || clearAlpha || clearDepth);\n"
          "  if (prevPass.snapshotColorResolveSource) {\n"
          "    const ClipRect kept = calculate_resolve_snapshot_rect(\n"
          "        prevPass.targetSize, sourceRect, samplingPlan, prevPass.resolveCopyFilterActive);\n"
          "    const bool plain = !samplingPlan.needsConversion && !samplingPlan.needsShaderSampling;\n"
          "    const bool whole = kept.x == 0 && kept.y == 0 && kept.width == targetWidth && kept.height == targetHeight;\n"
          "    GPU_COUNT(plain ? 0 : whole ? 1 : 2, uint64_t(kept.width) * uint64_t(kept.height));\n"
          "    static const bool direct = !kartpad_opt || kartpad_opt(\"wsports_copy_direct\", 1) != 0;\n"
          "    if (direct && GPU_DIRECT_NOW && (plain || whole)) prevPass.snapshotColorResolveSource = false;\n"
          "  } else {\n"
          "    GPU_COUNT(3, uint64_t(rect.width) * uint64_t(rect.height));\n"
          "  }\n"),
         ("static ClipRect calculate_resolve_snapshot_rect(const wgpu::Extent3D& targetSize,\n",
          "#ifdef GXH_VERIFY\n"
          "// PC builds: what the copies and passes of 600 frames were.\n"
          "static uint64_t s_gpuCount[8][2];\n"
          "#define GPU_COUNT(kind, area) (++s_gpuCount[kind][0], s_gpuCount[kind][1] += (area))\n"
          "// PC_COPY_SWAP=1: the old way and the new way take turns every 90 frames; a still picture must not change.\n"
          "static bool s_gpuDirect = true;\n#define GPU_DIRECT_NOW s_gpuDirect\n"
          "static void gpu_count_frame(const std::vector<RenderPass>& passes) {\n"
          "  static unsigned frames = 0;\n"
          "  static const bool swap = std::getenv(\"PC_COPY_SWAP\") != nullptr;\n"
          "  if (swap && frames % 90 == 0) {\n"
          "    s_gpuDirect = !s_gpuDirect;\n"
          "    std::fprintf(stderr, \"[gpu] frame %u: %s copies\\n\", frames, s_gpuDirect ? \"direct\" : \"scratch\");\n"
          "  }\n"
          "  for (const auto& pass : passes) GPU_COUNT(4, uint64_t(pass.targetSize.width) * pass.targetSize.height);\n"
          "  if (++frames % 600) return;\n"
          "  static const char* const names[] = {\"plain copy\", \"whole-target shader copy\", \"cropped shader copy\", \"copy without clear\", \"render pass\"};\n"
          "  for (int i = 0; i < 5; ++i) {\n"
          "    std::fprintf(stderr, \"[gpu] %s: %.2f a frame, %.0f pixels each\\n\", names[i], double(s_gpuCount[i][0]) / 600,\n"
          "                 s_gpuCount[i][0] ? double(s_gpuCount[i][1]) / double(s_gpuCount[i][0]) : 0.0);\n"
          "    s_gpuCount[i][0] = s_gpuCount[i][1] = 0;\n"
          "  }\n"
          "}\n"
          "#else\n#define GPU_COUNT(kind, area) ((void)0)\nextern \"C\" int wsports_bench_other __attribute__((weak));\n#define GPU_DIRECT_NOW (!&wsports_bench_other || wsports_bench_other != 1)\n#define gpu_count_frame(passes) ((void)0)\n#endif\n"
          "static ClipRect calculate_resolve_snapshot_rect(const wgpu::Extent3D& targetSize,\n"),
         ("  const bool encodeTextureBakes = interpolatedFrame < 0;\n",
          "  const bool encodeTextureBakes = interpolatedFrame < 0;\n  if (finalize) gpu_count_frame(renderPasses);\n"))
    edit("switch/deko/backend_commands.cpp",
         ("unsigned long long wsports_dk_barriers = 0;\n",
          "unsigned long long wsports_dk_barriers = 0;\nextern \"C\" int wsports_bench_other;\nint wsports_bench_other = 0;  // the option the GPU bench has turned over\n"),
         ("  return l2 ? kFullFlags : uint32_t(DkInvalidateFlags_Image);\n",
          "  return l2 != (wsports_bench_other == 2) ? kFullFlags : uint32_t(DkInvalidateFlags_Image);\n"))
    edit("switch/deko/device.cpp",
         ("extern unsigned long long wsports_dk_barriers;\n",
          "extern unsigned long long wsports_dk_barriers;\nextern \"C\" int wsports_bench_other;\n"),
         ("void gpu_ts_collect(uint64_t frame) {\n", BENCH.lstrip("\n") + "void gpu_ts_collect(uint64_t frame) {\n"),
         ("    if (a && b > a && b - a < 1000000000ull) g_gpuBusySum += busy;\n",
          "    if (a && b > a && b - a < 1000000000ull) {\n        g_gpuBusySum += busy;\n"
          "        bench_note(frame - (kTsSlots - 1), busy, scene > a ? scene - a : 0);\n    }\n"),
         ("    gpu_ts_report(frame, 0);\n",
          "    gpu_ts_report(frame, 0);\n    bench_turn(frame);\n    g_benchBarriers[frame % kTsSlots] = wsports_dk_barriers;\n"))
    edit("switch/deko/device.cpp", ("#include <algorithm>\n", "#include <algorithm>\n#include <vector>\n"))
    print("GX copies read the frame buffer directly; GPU bench added")
