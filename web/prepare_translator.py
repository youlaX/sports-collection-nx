#!/usr/bin/env python3
"""The translator's sources, ready to be compiled for the browser.

    prepare_translator.py <work tree that has built Wii Sports Resort> <out folder>

The translator is WiiCompiled's with KartPadNX's changes (GPLv3), as the PC build uses it. Every change below must fit
exactly once, or this stops.
"""
import re
import shutil
import sys
from pathlib import Path

work, out = (Path(a).resolve() for a in sys.argv[1:])
source = work / "build/ws-wsr/build/wiicompiled-fpscr/translator/src"
shutil.rmtree(out / "src", ignore_errors=True)
for name in ("Translator.Core", "Translator.Cli"):
    shutil.copytree(source / name, out / "src" / name, ignore=shutil.ignore_patterns("bin", "obj", "*.csproj"))
for name in ("translator.csproj", "Bridge.cs"):
    shutil.copyfile(Path(__file__).parent / "translator" / name, out / name)


def change(file, pattern, new):
    path = next((out / "src").rglob(file))
    text, n = re.subn(pattern, lambda m: new, path.read_bytes().decode("utf-8-sig"), flags=re.S)
    if n != 1:
        sys.exit(f"{file}: {n} places fit, not 1: {pattern}")
    path.write_bytes(text.encode())


# One build serves both games: the list of natives comes from the page instead of being fixed.
change("GuestNonvolatilePreservationAnalyzer.cs", r"DefaultNonEabiNatives \{ get; \} = new HashSet<uint>.*?;",
       'DefaultNonEabiNatives { get; } = new HashSet<uint>((Environment.GetEnvironmentVariable("WEB_NON_EABI") ?? "")'
       ".Split(',').Select(h => Convert.ToUInt32(h, 16)));")
# Only Resort uses this result (KARTPAD_RELOAD_ELISION), and it takes minutes in a browser.
change("Program.cs", r"\{\s*// Nonvolatile GPRs each body provably returns unchanged",
       "if (GuestNonvolatilePreservation.Enabled)\n            {\n                // Nonvolatile GPRs each body provably returns unchanged")
# Windows line ends, as on a PC: functions are put into files by their size, so this keeps the code the same as the PC build's.
for path in (out / "src").rglob("*.cs"):
    text = path.read_bytes().decode("utf-8-sig")
    new = text.replace(".AppendLine(", ".AppendWindowsLine(").replace("Environment.NewLine", '"\\r\\n"')
    new = re.sub(r"new StringWriter\((\w*)\)", r'new StringWriter(\1) { NewLine = "\\r\\n" }', new)
    if new != text:
        path.write_bytes(new.encode())
print(out)
