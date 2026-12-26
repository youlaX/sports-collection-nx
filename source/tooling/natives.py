"""Hooks the hand-written functions of natives.h into the translated code (Resort only).

A function keeps its symbol and its translation: it first asks the native, and the translation runs only if that
answers false. hook(text, verify) works on a single function file and on a merged shard alike. With verify (PC
builds) every call runs both and compares them (natives_verify.h); the ranges say which memory each one writes.
"""
import re

# address: (returns a value in r3, C++ that lists the memory it writes from the entry registers g[])
NATIVES = {
    0x803479B8: (True, "o.push_back({g[5], 32});"),
    0x80347600: (True, "o.push_back({g[3], 48});"),
    0x802ADBA8: (False, "const uint32_t n = M::FlatRead16(g[3] + 4); o.push_back({M::FlatRead32(g[3]), n * 12 + 32}); o.push_back({g[4], n * 2 + 32}); o.push_back({g[3], 16});"),
    0x802AD794: (False, "o.push_back({g[6], 128}); o.push_back({g[5], 112});"),
    0x802A962C: (True, "o.push_back({g[3], 272});"),
    0x802A7E80: (False, "const uint32_t n = M::FlatRead16(g[3] + 4), t = M::FlatRead32(g[3] + 12); o.push_back({M::FlatRead32(g[3] + 8), n + 8});"
                        " for (uint32_t i = 0; i < n; ++i) o.push_back({M::FlatRead32(t + i * 4), 8});"),
    0x8034769C: (True, "o.push_back({g[3], 48});"),
    0x80463888: (False, "o.push_back({g[3] + 156, 512});"),
    0x80463258: (False, "o.push_back({g[3] + 668, 4}); o.push_back({g[5], 12}); o.push_back({g[6], 4}); o.push_back({g[7], 4});"),
    0x8047036C: (True, "o.push_back({g[4], 12}); o.push_back({g[5], 4});"),
    # The C library and the shared matrix code; a function that answers in f1 has no memory to list.
    0x80012F64: (False, ""),
    0x80016D88: (False, ""),
    0x80007790: (True, ""),
    0x80044A50: (False, "o.push_back({g[5], 48});"),
    0x80045F30: (False, "o.push_back({g[5], 16});"),
    0x80327198: (False, "o.push_back({g[3], 36});"),
    0x80463040: (False, "o.push_back({g[6], 12});"),
    0x806189FC: (True, "o.push_back({g[5], 12}); o.push_back({g[6], 4}); o.push_back({g[7], 12});"),
}


# nw4r::ef::DrawStrategyImpl::SetupGP asks GX for the vertex layout and then draws a strip of 8 vertices with
# every byte zero, a workaround for the console's own graphics chip. All 8 are the same point whatever the layout
# (index 0 when indexed), so no triangle of it has an area and it never gives a pixel. Leaving it out saves a draw
# per emitter, and with it goes the only regular reader of the layout: the game thread no longer follows every
# display list and command byte to answer it (gxh_vtx_shadow, natives.apply).
# project: (function, first label of the strip, label after it)
STRIPS = {"wsr": ("8012BDF0", "8012BF18", "8012C3A4"), "wsports": ("80027B90", "80027CB8", "80028144")}


def skip_strip(text, project):
    function, first, after = STRIPS[project]
    head = f"[[maybe_unused]] loc_{first}:\n{{\n"
    if text.count(head) != 1 or text.count(f"[[maybe_unused]] loc_{after}:\n") != 1:
        raise SystemExit(f"natives: SetupGP {function} does not look as expected")
    return text.replace(head, head + f"    goto loc_{after};  // the strip cannot be seen (natives.py)\n")


def apply(edit):
    edit("build/wiicompiled-fpscr/runtime/src/hle/gx/gx_vertex.cpp",
         ('kartpad_opt("gxh_vtx_shadow", EfDummyStripEnabled() ? 0 : 1) : 0;', 'kartpad_opt("gxh_vtx_shadow", 0) : 0;'))


def hook(text, verify=False):
    done = []
    for address, (returns, ranges) in NATIVES.items():
        name = f"{address:08X}"
        head = re.compile(rf'extern "C" void func_{name}\(CpuContext\* MKW_RESTRICT ctx\)\n\{{\n')
        found = head.findall(text)
        if not found:
            continue
        if len(found) != 1 or f"f_{name}(ctx)" in text:
            raise SystemExit(f"natives: {len(found)} definitions of {name}, or hooked already")
        if verify:
            new = (f'static void orig_{name}(CpuContext* MKW_RESTRICT ctx);\n'
                   f'extern "C" void func_{name}(CpuContext* MKW_RESTRICT ctx)\n{{\n'
                   f'    static wsr_nv::Tally tally;\n    namespace M = MemoryInline;\n'
                   f'    wsr_nv::run(ctx, "{name}", {str(returns).lower()}, tally, wsr_native::f_{name}, orig_{name},\n'
                   f'                [](const CpuContext& c, std::vector<wsr_nv::Range>& o) {{ const uint32_t* g = c.gpr; {ranges} }});\n}}\n'
                   f'static void orig_{name}(CpuContext* MKW_RESTRICT ctx)\n{{\n')
        else:
            new = found[0] + f"    if (wsr_native::f_{name}(ctx)) [[likely]] return;\n"
        text = head.sub(lambda _: new, text)
        done.append(address)
    if done:
        lines = text.split("\n")
        first = next(i for i, line in enumerate(lines) if line.startswith('extern "C" void func_') or line.startswith("static void orig_"))
        last = max(i for i, line in enumerate(lines[:first]) if line.startswith("#include"))
        lines.insert(last + 1, ("#define WSR_NATIVE_VERIFY 1\n" if verify else "") + '#include "natives.h"')
        text = "\n".join(lines)
    return text, done


def skip_misses(text):
    """The ball's step 8046C44C goes through the collision prisms near it in two loops; see SkipMisses."""
    call = "    InvokeDirectCpu<0x80347600u>(ctx);\n"
    if text.count(call) != 2 or text.count("InvokeDirectCpu<0x803479B8u>(ctx);") != 2 or "natives.h" in text:
        raise SystemExit("natives: the ball's step does not look as expected")
    text = text.replace(call, call + "    wsr_native::SkipMisses(ctx, r27 + 8, wsr_native::RF(r13 - 24652), r1 + 104);\n")
    return text.replace('#include "recomp_mod_loader.h"\n', '#include "recomp_mod_loader.h"\n#include "natives.h"\n', 1)


def hook_functions(folder, project):
    path = folder / f"func_{STRIPS[project][0]}.cpp"
    path.write_bytes(skip_strip(path.read_bytes().decode("utf8").replace("\r\n", "\n"), project).encode("utf8"))
    print("SetupGP's invisible strip left out")
    if project != "wsr":
        return
    path = folder / "func_8046C44C.cpp"
    path.write_bytes(skip_misses(path.read_bytes().decode("utf8").replace("\r\n", "\n")).encode("utf8"))
    done = []
    for address in NATIVES:
        path = folder / f"func_{address:08X}.cpp"
        text, one = hook(path.read_bytes().decode("utf8").replace("\r\n", "\n"))
        path.write_bytes(text.encode("utf8"))
        done += one
    if sorted(done) != sorted(NATIVES):
        raise SystemExit(f"natives: hooked {len(done)} of {len(NATIVES)}")
    print(f"Native functions: {len(done)}")


def web_rules(project):
    """The same changes for the installer page's translator (web/translator/Bridge.cs), as plain replacements:
    [{file, edits: [[old, new, times]], include: true}]. test_translator.mjs compares the result with hook_functions()."""
    function, first, after = STRIPS[project]
    head = f"[[maybe_unused]] loc_{first}:\n{{\n"
    rules = [dict(file=f"func_{function}.cpp", edits=[[head, head + f"    goto loc_{after};  // the strip cannot be seen (natives.py)\n", 1]])]
    if project != "wsr":
        return rules
    call, include = "    InvokeDirectCpu<0x80347600u>(ctx);\n", '#include "recomp_mod_loader.h"\n'
    rules.append(dict(file="func_8046C44C.cpp", edits=[
        [call, call + "    wsr_native::SkipMisses(ctx, r27 + 8, wsr_native::RF(r13 - 24652), r1 + 104);\n", 2],
        [include, include + '#include "natives.h"\n', 1]]))
    for address in NATIVES:
        name = f"{address:08X}"
        start = f'extern "C" void func_{name}(CpuContext* MKW_RESTRICT ctx)\n{{\n'
        rules.append(dict(file=f"func_{name}.cpp", include=True,
                          edits=[[start, start + f"    if (wsr_native::f_{name}(ctx)) [[likely]] return;\n", 1]]))
    return rules
