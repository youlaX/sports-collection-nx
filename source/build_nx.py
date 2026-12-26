#!/usr/bin/env python3
"""Build wiisports.nro / wiisportsresort.nro on plain Windows.

    build_nx.py tools                      unpack the KartPadNX tools and toolkit, fetch devkitPro's files
    build_nx.py <sports|resort> [step]     stage, translate, configure, compile: from that step to the end
    build_nx.py launcher <assets> <nro>    the launcher (no game code in it)

Same steps and options as the projects' scripts/build_switch.sh, without Git Bash, an installed
devkitPro or a Mario Kart disc (rekey_saved.py uses the saved address map). The output holds
translated game code: for your own console only.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOP = HERE.parent
B = TOP / "build"
EXT = TOP / "work/external"
AIO = EXT / "kartpadnx050/aio"
sys.path.insert(0, str(AIO / "pipeline"))
import kpnx_aio as aio  # noqa: E402

GAMES = {
    "sports": dict(root=HERE / "WiiSports-NX", project="wsports", dol="wiisports", nro="wiisports.nro", app="Wii Sports",
                   exempt="{ 0x8010FD20u, 0x801043F4u }"),
    "resort": dict(root=HERE / "WiiSportsResort-NX", project="wsr", dol="wiisportsresort", nro="wiisportsresort.nro",
                   app="Wii Sports Resort", exempt="{ 0x8004D350u, 0x80041244u }"),
}
BUNDLE_ZIP = TOP / "work/dl/KartPadNX-Builder-0.5.0.zip"
SHIM = B / "nxshim.exe"
# NX_TK=toolkit060 builds on KartPadNX 0.6.0 (make_tk060.py) in ws-<game>-060, beside the 0.5.0 trees.
TK = B / os.environ.get("NX_TK", "toolkit")
SUFFIX = {"toolkit060": "-060", "toolkit-gfx060": "-g060"}.get(os.environ.get("NX_TK", ""), "")
JOBS = int(os.environ.get("NX_JOBS", "5"))  # a translated shard can need 2.5 GB


def make_tools():
    manifest = json.loads((AIO / "manifest/tools.json").read_text(encoding="utf8"))
    return aio.Tools(B, manifest, SHIM)


def setup():
    (B / "logs").mkdir(parents=True, exist_ok=True)
    data = B / "KartPadNX-Builder.data"
    if not data.exists():
        with zipfile.ZipFile(BUNDLE_ZIP) as z:
            name = next(n for n in z.namelist() if n.endswith(".data"))
            with z.open(name) as src, open(str(data) + ".part", "wb") as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
        os.replace(str(data) + ".part", data)
    if not SHIM.exists():
        csc = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        subprocess.run([str(csc), "/nologo", "/target:exe", "/optimize+", f"/out:{SHIM}", str(AIO / "shim/nxshim.cs")], check=True)
    state, tools, bundle = aio.State(B / "state"), make_tools(), aio.Bundle(data)
    tools.install_local(state, bundle, True)
    if not (TK / "aio-toolkit.json").is_file():
        shutil.rmtree(TK, ignore_errors=True)
        bundle.extract_toolkit(TK)
    print((TK / "aio-toolkit.json").read_text(encoding="utf8")[:600])
    for attempt in range(1, 9):
        try:
            tools.install_devkitpro(state, True)
            break
        except Exception as e:  # the connection here drops often; the download resumes
            print(f"devkitPro attempt {attempt}: {type(e).__name__}: {e}", flush=True)
            time.sleep(5)
    tools.finish()
    print("TOOLS_OK")


def step(run, log, script, *args, env=None):
    """A project script through tooling/run_step.py, with its output in build/logs."""
    e = dict(run.env, **(env or {}))
    r = subprocess.run([sys.executable, str(HERE / "tooling/run_step.py"), str(script), *map(str, args)], env=e,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf8", errors="replace")
    log.write_text(r.stdout, encoding="utf8")
    print(f"--- {Path(script).name}: exit {r.returncode}")
    print("\n".join(line[:220] for line in r.stdout.splitlines()[-8:]), flush=True)
    if r.returncode:
        sys.exit(f"{script} failed, see {log}")


def junction(link, target):
    if not link.exists():
        link.parent.mkdir(parents=True, exist_ok=True)
        import _winapi
        _winapi.CreateJunction(str(target), str(link))


def stage(g, run, ws, logs):
    root = g["root"]
    junction(root / "external", EXT)
    sysdir = root / "work/extracted/sys"
    for d in (sysdir, root / "work/logs", root / "work/switch", root / "work/reports"):
        d.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(TOP / "work/dol" / g["dol"] / "main.dol", sysdir / "main.dol")
    step(run, logs / "patch_dol.log", root / "scripts/patch_dol.py")

    rt = root / "work/switch/runtime"
    shutil.rmtree(rt, ignore_errors=True)
    rt.mkdir(parents=True)
    env = {"WSPORTS_WIICOMPILED": str(TK / "build/wiicompiled-fpscr"),
           "WSPORTS_MKW_MAP": str(EXT / "wiicompiled/projects/mkwii/MAP.txt"),
           "WSPORTS_TARGET": "switch", "WSPORTS_RUNTIME": str(rt),
           "WSNX": str(HERE / "WiiSports-NX")}
    step(run, logs / "rekey.log", HERE / "rekey_saved.py", root, "--project", g["project"], "--out", rt, env=env)
    step(run, logs / "post_rekey.log", root / "scripts/post_rekey.py", env=env)

    # Keep the build tree, so a re-stage only recompiles what changed.
    keep = B / f"keep-{g['project']}{SUFFIX}"
    build = ws / "build/switch-fullapp"
    if build.exists():
        shutil.rmtree(keep, ignore_errors=True)
        build.rename(keep)
    shutil.rmtree(ws, ignore_errors=True)
    shutil.copytree(TK, ws)  # copy2 keeps the toolkit's dates, as the hard links did
    wc = ws / "build/wiicompiled-fpscr"
    for sub in ("src", "include"):
        shutil.rmtree(wc / "runtime" / sub)
        shutil.copytree(rt / sub, wc / "runtime" / sub)
    shutil.copy(rt / "CMakeLists.txt", wc / "runtime/CMakeLists.txt")
    step(run, logs / "stage.log", root / "scripts/stage_switch.py", ws, env=env)
    step(run, logs / "extra.log", HERE / "tooling/extra_edits.py", ws, env=env)

    import importlib
    sys.path.insert(0, str(HERE / "tooling"))
    winpatch = importlib.import_module("winpatch")
    for number in ("0001", "0002"):
        patch = next((EXT / "resortcompiled/patches/wiicompiled").glob(number + "-*.patch"))
        out, ok = winpatch.apply(patch.read_bytes().decode("utf8"), wc)
        print(out, end="")
        if not ok:
            sys.exit(f"{patch.name} did not apply")
    p = wc / "translator/src/Translator.Core/Analysis/GuestNonvolatilePreservationAnalyzer.cs"
    text = p.read_bytes().decode("utf8")
    if text.count("{ 0x801A1F58u, 0x801938FCu }") != 1:
        sys.exit("translator: EABI exemption list not found")
    p.write_bytes(text.replace("{ 0x801A1F58u, 0x801938FCu }", g["exempt"]).encode("utf8"))
    fix_paired_floats(wc / "translator/src/Translator.Core/CodeGen")
    # The .NET 9 SDK already installed builds it; the toolkit brings only the runtime.
    sdk = B / "dotnet-sdk/dotnet.exe"  # web/build_pc.py's copy, when the PC had none
    if not sdk.exists():
        sdk = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "dotnet/dotnet.exe"
    e = dict(os.environ, DOTNET_CLI_TELEMETRY_OPTOUT="1", DOTNET_NOLOGO="1", NUGET_PACKAGES=str(B / "nuget"))
    with open(logs / "translator-build.log", "w") as fh:
        rc = subprocess.run([str(sdk), "build", str(wc / "translator/src/Translator.Cli/Translator.Cli.csproj"), "-c", "Release",
                             "--nologo", "-v", "quiet",
                             "-p:WarningsNotAsErrors=NU1903"],  # a notice about YamlDotNet, which only reads our own project file
                            env=e, stdout=fh, stderr=subprocess.STDOUT, cwd=wc / "translator").returncode
    print(f"--- translator build: exit {rc}")
    if rc:
        sys.exit((logs / "translator-build.log").read_text()[-1500:])
    if keep.exists():
        keep.rename(build)


def fix_paired_floats(gen):
    """A guest float register is kept as one double (scalar) or as two floats (paired), and the translator
    converts where the two meet. It missed three places, where the value read back was garbage or NaN. Resort's
    table tennis lost its ball and camera to it (blue screen after a serve, 2026-12-12):
    - the layout at a branch target ignored the loads it had merged into a memory range;
    - a function that returned f1 paired on some paths only, or through a pointer, was read as scalar;
    - paired arguments of a call through a pointer were passed as they were."""
    def edit(name, *pairs):
        p = gen / name
        text = p.read_bytes().decode("utf8")
        crlf = "\r\n" in text
        text = text.replace("\r\n", "\n")
        for old, new in pairs:
            if text.count(old) != 1:
                sys.exit(f"translator {name}: {text.count(old)} matches for {old[:80]!r}")
            text = text.replace(old, new)
        p.write_bytes((text.replace("\n", "\r\n") if crlf else text).encode("utf8"))

    edit("CxxLinearCodeGenerator.Locals.cs",
         ("""                        case IrLoad load:
                            {
                                var destBit = PairedFloatRegisterBit(load.Destination);
""", """                        case IrResolvedLoad resolvedLoad:
                            {
                                var destBit = PairedFloatRegisterBit(resolvedLoad.Destination);
                                if (destBit >= 0)
                                {
                                    newOut &= ~(1u << destBit);
                                }
                                break;
                            }
                        case IrResolvedLoadPair resolvedPair:
                            {
                                var firstBit = PairedFloatRegisterBit(resolvedPair.FirstDestination);
                                var secondBit = PairedFloatRegisterBit(resolvedPair.SecondDestination);
                                if (firstBit >= 0)
                                {
                                    newOut &= ~(1u << firstBit);
                                }
                                if (secondBit >= 0)
                                {
                                    newOut &= ~(1u << secondBit);
                                }
                                break;
                            }
                        case IrResolvedPsqLoad resolvedPsq:
                            {
                                var destBit = PairedFloatRegisterBit(resolvedPsq.Destination);
                                if (destBit >= 0)
                                {
                                    newOut |= 1u << destBit;
                                }
                                break;
                            }
                        case IrLoad load:
                            {
                                var destBit = PairedFloatRegisterBit(load.Destination);
"""),
         ("""                                newOut &= ~f1Bit;
                                var destBit = PairedFloatRegisterBit(icall.Destination);
""", """                                newOut &= ~IndirectCallScalarArguments;
                                var destBit = PairedFloatRegisterBit(icall.Destination);
"""),
         ("""                        case IrIndirectCall icall:
                            newOut &= ~f1Bit;
""", """                        case IrIndirectCall icall:
                            newOut &= ~IndirectCallScalarArguments;
"""),
         ("    private static PairedFlowStateMaps ComputePairedFlowStates(\n",
          "    // f1-f8, the EABI's float arguments.\n    private const uint IndirectCallScalarArguments = 0x1FEu;\n\n"
          "    private static PairedFlowStateMaps ComputePairedFlowStates(\n"))
    edit("CxxLinearCodeGenerator.cs",
         ("""                        case IrReturn ret:
                            AppendExitFlush(body, "    ");
""", """                        case IrReturn ret:
                            if (localPaired.TryGetValue("f1", out var returnsPaired) && returnsPaired)
                            {
                                var returnExpr = _activeResidency is null
                                    ? "ctx->fpr[1].d"
                                    : _activeResidency.FprScalar(1, written: true);
                                body.AppendLine($"    {returnExpr} = PPC_PsToScalarInline({returnExpr});");
                            }
                            AppendExitFlush(body, "    ");
"""),
         # The liveness behind the conversions at a branch does not count f1 as read by a return.
         ("""        if (liveIn.TryGetValue(toLabel, out var targetLive))
            candidateRegs.IntersectWith(targetLive);
        else
            candidateRegs.Clear();
""", """        liveIn.TryGetValue(toLabel, out var targetLive);
        candidateRegs.RemoveWhere(reg =>
            !reg.Equals("f1", StringComparison.OrdinalIgnoreCase) && (targetLive is null || !targetLive.Contains(reg)));
"""))
    edit("CxxLinearCodeGenerator.EmitInstruction.cs",
         ("""                    AppendFlush(sb, pad);
                    sb.AppendLine($"{pad}InvokeIndirectCpu({indirectTarget}, ctx);");
""", """                    AppendFlush(sb, pad);
                    for (var argument = 1; argument <= 8; argument++)
                    {
                        if (!localPaired.TryGetValue($"f{argument}", out var argumentPaired) || !argumentPaired)
                        {
                            continue;
                        }
                        sb.AppendLine($"{pad}ctx->fpr[{argument}].d = PPC_PsToScalarInline(ctx->fpr[{argument}].d);");
                        localPaired[$"f{argument}"] = false;
                    }
                    sb.AppendLine($"{pad}InvokeIndirectCpu({indirectTarget}, ctx);");
"""))
    edit("InferredGuestFunctionAbiProvider.cs",
         ("                returnsPairedScalarFloat = InferReturnsPairedScalarFloat(ssa.Function, ssaCfg, signature);\n",
          "                _ = ssaCfg;  // every function returns f1 as a scalar now (CxxLinearCodeGenerator, IrReturn)\n"))
    print("paired float fixes applied")

# Table tennis and the code it shares (positions, collisions). A NaN or infinity written there names its first
# places in the log: "[nan] func line". Costs one test per stored float.
NAN_RANGES = ((0x80323000, 0x8032A000), (0x802B7000, 0x802BF000), (0x80457000, 0x8048C800))
NAN_MACRO = """extern "C" void wsr_nan_site(unsigned func, int line, unsigned long long bits, unsigned addr, unsigned lr);
#define WSR_NAN(F, A, V, PAIR) do { static bool said = false; const double nanValue = (V); \\
    const unsigned long long b = __builtin_bit_cast(unsigned long long, nanValue); \\
    if (__builtin_expect((PAIR) ? ((b >> 55 & 0xFF) == 0xFF || (b >> 23 & 0xFF) == 0xFF) : ((b >> 52 & 0x7FF) >= 1151), 0) && !said) { \\
        said = true; wsr_nan_site(F, __LINE__, b, (A), ctx->lr); } } while (0)
"""


def trap_nans(functions):
    store = re.compile(r"^\s*(?:MemoryInline::(?:FlatWriteFloat32|FlatWriteRamFloat32)\((?P<a>.+), (?P<f>f\d+)\.d\)"
                       r"|MemoryInline::WriteResolvedFloat32\(\w+, \d+u, (?P<a2>.+), (?P<f2>f\d+)\.d\)"
                       r"|PPC_PsqSt\w+<[01]u, 0u>\(ctx, (?:mkw_gqr0, )?(?P<a3>.+), (?P<f3>f\d+)\.d\));$")
    sites = files = 0
    for path in sorted(functions.glob("func_*.cpp")):
        func = int(path.stem[5:13], 16)
        if not any(lo <= func < hi for lo, hi in NAN_RANGES):
            continue
        out, found = [], 0
        for line in path.read_bytes().decode("utf8").replace("\r\n", "\n").split("\n"):
            m = store.match(line)
            addr = m and (m["a"] or m["a2"] or m["a3"])
            if addr and "{" not in line:
                reg = m["f"] or m["f2"] or m["f3"]
                line += f" WSR_NAN(0x{func:08X}u, {addr}, {reg}.d, {'true' if m['f3'] else 'false'});"
                found += 1
            out.append(line)
        if not found:
            continue
        last = max(i for i, line in enumerate(out) if line.startswith("#include"))
        out.insert(last + 1, "#ifndef WSR_NAN\n" + NAN_MACRO + "#endif")
        path.write_bytes("\n".join(out).encode("utf8"))
        sites, files = sites + found, files + 1
    print(f"NaN check on {sites} stores in {files} functions")


# An operand whose last write in the function text gives a single (single-precision results, lfs, a float
# argument). Anything else (lfd constants, estimates, double results) keeps the exact double path.
SINGLE_WRITE = re.compile(r"PpcF(?:add|sub|mul|div|n?madd|n?msub)sS\w+\((f\d+)\.d, ")
PLAIN_WRITE = re.compile(r"(f\d+)\.d = (.+);$")
OTHER_WRITE = re.compile(r"(?:PpcSetPairedFprInline\(|Ppc\w+\()(f\d+)(?:\.d)?, ")
FUSED = re.compile(r"(PpcFn?m(?:add|sub)s)StateInline\((f\d+)\.d, (f\d+)\.d, (f\d+)\.d, (f\d+)\.d\);$")


def single_fma(functions):
    done = left = 0
    for path in sorted(functions.glob("func_*.cpp")):
        text = path.read_bytes().decode("utf8")
        if "msubsState" not in text and "maddsState" not in text:
            continue
        single, out = {}, []
        for line in text.split("\n"):
            code = line.strip()
            fused = FUSED.match(code)
            if fused:
                if all(single.get(fused[n], False) for n in (3, 4, 5)):
                    line = line.replace(fused[1] + "StateInline", fused[1] + "SinglesInline")
                    done += 1
                else:
                    left += 1
            entry = re.match(r"PPC_FPR (f\d+) = (ctx->fpr\[|native_f)", code)
            if entry:
                single[entry[1]] = True
            elif SINGLE_WRITE.match(code):
                single[SINGLE_WRITE.match(code)[1]] = True
            elif PLAIN_WRITE.match(code):
                reg, value = PLAIN_WRITE.match(code).groups()
                copy = re.fullmatch(r"-?(f\d+)\.d|std::fabs\((f\d+)\.d\)", value)
                single[reg] = (single.get(copy[1] or copy[2], False) if copy else
                               "ReadFloat32(" in value or "ReadResolvedFloat32(" in value or "ReadRamFloat32(" in value)
            elif not code.startswith("(void)") and OTHER_WRITE.match(code):
                single[OTHER_WRITE.match(code)[1]] = False
            else:
                whole = re.match(r"(f\d+) = (.+);$", code)
                if whole:
                    single[whole[1]] = whole[2].startswith("ctx->fpr") or single.get(whole[2], False)
            out.append(line)
        path.write_bytes("\n".join(out).encode("utf8"))
    print(f"Single-precision multiply-add: {done} converted, {left} left as they were")


def translate(g, run, ws, logs):
    tr = ws / "private/self-build/translation"
    shutil.rmtree(tr, ignore_errors=True)
    tr.mkdir(parents=True)
    # Callers reload r14-r31 after every call unless the translator proves the callee keeps them (dataflow per
    # function, GuestNonvolatilePreservationAnalyzer). Proven on Mario Kart's code first; 1.5 turns it on for Resort,
    # whose table tennis physics is call-heavy (perf.cfg eabi_verify checks indirect calls at run time).
    # WSPORTS_RELOAD_ELISION=0/1 overrides the per-game default.
    elide = os.environ.get("WSPORTS_RELOAD_ELISION", "1" if g["project"] == "wsr" else "0")
    run.env.update(KARTPAD_RELOAD_ELISION=elide, WSPORTS_NO_RANGES="0")
    print("Reload elision", "on" if elide != "0" else "off")
    yml = ws / "build" / f"{g['project']}.yml"
    with open(logs / "translate.log", "w", encoding="utf8") as fh:
        aio.LOG = fh
        quiet = dict(progress=lambda line: None, quiet=True)
        run.translator("translate-recursive", "0x80006310", "--project", yml, "--threads", "8", "--prune-stale",
                       "--output-metadata", tr / "base_translation_output.json", **quiet)
        run.translator("generate-data-init", "--project", yml, **quiet)
        single_fma(tr / "functions")  # before the functions are merged into shards
        sys.path.insert(0, str(HERE / "tooling"))
        import natives  # hand-written versions of the hottest functions, the invisible strip
        natives.hook_functions(tr / "functions", g["project"])
        shutil.copyfile(HERE / "tooling/natives.h", ws / "build/wiicompiled-fpscr/runtime/include/natives.h")
        if g["project"] == "wsr" and os.environ.get("WSR_NAN_TRAPS"):  # slows the collision code down
            trap_nans(tr / "functions")
        run.translator("emit-build-shards", "--project", yml, "--base-metadata", tr / "base_translation_output.json",
                       "--base-functions-dir", tr / "functions", "--native-source-dir",
                       ws / "build/wiicompiled-fpscr/runtime/src", "--out", tr / "build_shards", **quiet)
        aio.LOG = None
    text = (tr / "build_shards/shards.cmake").read_text(encoding="utf8")
    print("TRANSLATE_OK", re.search(r"set\(MKW_BASE_FUNCTION_COUNT (\d+)\)", text)[0])


def deko_seeds(g, run, ws):
    """Shaders and pipelines this game used on consoles (<game>/deko), shipped in the NRO's RomFS.

    dksh_extra.bin is a console's Cache/deko/dksh_local.bin: it is merged into the toolkit's shader seed, so a
    sport's first visit no longer compiles about a second per shader on the console. initial_pipeline_cache.db
    (deko-training.py pack-pipelines of a console's pipeline_cache_deko.db) is prewarmed at boot. Neither
    holds game code or data: they are the renderer's own shaders and pipeline states."""
    mine, out = g["root"] / "deko", B / f"deko-{g['project']}"
    args = []
    seed = ws / "private/deko-training/initial_dksh_cache.bin"
    if (mine / "dksh_extra.bin").exists() and seed.exists():
        out.mkdir(parents=True, exist_ok=True)
        run.python("deko-training.py", "pack-dksh", out / "initial_dksh_cache.bin", seed, mine / "dksh_extra.bin",
                   progress=lambda line: None, quiet=True)
        sys.path.insert(0, str(HERE / "tooling"))
        import gx_cache
        made = (HERE / "tooling/gx_shaders.id").read_text().strip()
        if made != gx_cache.source_id(ws / "build/wiicompiled-fpscr/aurora-main/lib/gx/shader.cpp"):
            sys.exit("gx_shaders.bin does not belong to this shader generator: make it again (work/shaderlab/makecache.py)")
        gx_cache.merge(out / "initial_dksh_cache.bin", HERE / "tooling/gx_shaders.bin", out / "initial_dksh_cache.bin")
        args.append(f"-DKARTPAD_DEKO_SEED={(out / 'initial_dksh_cache.bin').as_posix()}")
    if (mine / "initial_pipeline_cache.db").exists() and (mine / "initial_pipeline_cache.id").exists():
        args.append(f"-DKARTPAD_PIPELINE_SEED={(mine / 'initial_pipeline_cache.db').as_posix()}")
    return args


def configure(g, run, ws, logs):
    with open(logs / "configure.log", "w", encoding="utf8") as fh:
        aio.LOG = fh
        run.python("integrate-deko.py", progress=lambda line: None, quiet=True)
        seeds = deko_seeds(g, run, ws)
        aio.PROFILES["base"].update(app=g["app"], nro=g["nro"])
        aio.pgo_name = lambda ws, profile: None  # the toolkit's profiles are Mario Kart's
        cmd = aio.cmake_configure_cmd(run, "base", ws / "build/switch-fullapp", ws / "private/self-build/translation")
        # Line tables in the ELF only: a profile recorded on the console can then also drive the compiler (PGO).
        cmd = list(cmd) + ["-DKARTPAD_PROFILE_LINES=ON", *seeds]
        # Hot functions side by side (cache lines, pages, TLB): an order made from the console's own profiles with
        # work\pc\prof_nm.py's ELF pairing and the toolkit's builder/section-order.py. Layout only.
        order = TOP / "work/pgo" / (g["project"] + ".order.ld")
        if order.is_file():
            cmd.append("-DKARTPAD_SECTION_ORDER=" + order.as_posix())
            print("hot-function order:", order.name)
        # The translated game code is compiled with what the console's own recordings say is hot (sample PGO).
        # work/pgo/<project>.extbin comes from builder/pgo-gen.py; WSPORTS_PGO=0 builds without it.
        pgo = TOP / "work/pgo" / (g["project"] + ".extbin")
        use = pgo.is_file() and os.environ.get("WSPORTS_PGO", "1") != "0"
        cmd.append("-DKARTPAD_PGO_PROFILE=" + (pgo.as_posix() if use else ""))
        # The recordings also cover the runtime, Aurora and the renderer: they get it too (WSPORTS_PGO=shards: only the game).
        everything = "ON" if use and os.environ.get("WSPORTS_PGO") != "shards" else "OFF"
        cmd += ["-DKARTPAD_PGO_ALL=" + everything, "-DKARTPAD_PGO_RENDERER=" + everything]
        print("profile-guided:", pgo.name if use else "off")
        run.run(cmd, progress=lambda line: None, quiet=True)
        aio.LOG = None
    print("CONFIGURE_OK")


def compile_(g, run, ws, logs):
    build = ws / "build/switch-fullapp"
    t0 = time.time()
    with open(logs / "compile.log", "w", encoding="utf8", errors="replace") as fh:
        rc = subprocess.run([str(run.t.cmake), "--build", str(build), "--target", "kartpad_full_nro", "--parallel", str(JOBS),
                             "--", "-k", "0"], env=run.env, stdout=fh, stderr=subprocess.STDOUT, cwd=ws).returncode
    print(f"BUILD_EXIT {rc} after {(time.time() - t0) / 60:.1f} min")
    if rc:
        shown = 0
        for line in (logs / "compile.log").read_text(encoding="utf8", errors="replace").splitlines():
            if re.search(r"error:|undefined (symbol|reference)|^FAILED:", line) and shown < 30:
                print(line[:260])
                shown += 1
        sys.exit(rc)
    nro, elf = build / g["nro"], build / "kartpad_full.elf"
    sha = aio.sha256_file(nro)
    out = TOP / "out"
    out.mkdir(exist_ok=True)
    shutil.copyfile(nro, out / f"{nro.stem}-{sha[:8]}.nro")
    shutil.copyfile(elf, out / f"{nro.stem}-{sha[:8]}.elf")
    print(f"NRO {nro.stat().st_size} bytes sha256 {sha}")


def main():
    if len(sys.argv) == 4 and sys.argv[1] == "launcher":
        run = aio.Runner(make_tools(), B / "ws-wsports")
        return subprocess.run([sys.executable, str(TOP / "launcher/build_launcher.py"), "build", str(run.t.dkp), *sys.argv[2:]],
                              env=run.env, check=True)
    if len(sys.argv) < 2 or (sys.argv[1] != "tools" and sys.argv[1] not in GAMES):
        sys.exit(__doc__)
    if sys.argv[1] == "tools":
        return setup()
    g = GAMES[sys.argv[1]]
    ws, logs = B / f"ws-{g['project']}{SUFFIX}", B / "logs" / (g["project"] + SUFFIX)
    logs.mkdir(parents=True, exist_ok=True)
    run = aio.Runner(make_tools(), ws)
    steps = [("stage", stage), ("translate", translate), ("configure", configure), ("compile", compile_)]
    names = [n for n, _ in steps]
    first = names.index(sys.argv[2]) if len(sys.argv) > 2 else 0
    last = names.index(sys.argv[3]) if len(sys.argv) > 3 else len(steps) - 1
    for name, fn in steps[first:last + 1]:
        print(f"=== {g['app']}: {name}", flush=True)
        fn(g, run, ws, logs)


if __name__ == "__main__":
    main()
