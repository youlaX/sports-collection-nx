#!/usr/bin/env python3
"""For whoever publishes the website: put everything the page loads into docs/install/engine.

    make_engine.py <kits folder> <clang and lld folder> <translator's _framework folder> <wiisports-launcher.nro>

The kits come from make_kit.py. How the compiler and the translator are built for the browser is in web/README.md.
The launcher must be the one with the project's own drawings (launcher/assets), never one with a cover in it.
"""
import gzip
import hashlib
import json
import shutil
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
ENGINE = HERE / "docs/install/engine"


def packed(data):
    return gzip.compress(data, 9, mtime=0)


def main():
    kits, tools, translator, launcher = (Path(a).resolve() for a in sys.argv[1:])
    shutil.rmtree(ENGINE, ignore_errors=True)
    (ENGINE / "translator").mkdir(parents=True)
    for name in ("clang", "lld"):
        shutil.copyfile(tools / f"{name}.js", ENGINE / f"{name}.js")
        ready = tools / f"{name}.wasm.gz"  # from an engine made before: the same file again, not packed anew
        (ENGINE / ready.name).write_bytes(ready.read_bytes() if ready.exists() else packed((tools / f"{name}.wasm").read_bytes()))
    for f in translator.iterdir():
        if f.is_file() and f.suffix in (".js", ".wasm", ".json"):
            shutil.copyfile(f, ENGINE / "translator" / f.name)
    for name in ("wsports.kit", "wsr.kit", "shared.bin"):
        shutil.copyfile(kits / name, ENGINE / name)

    program, own = launcher.read_bytes(), (HERE / "launcher/assets/assets.bin").read_bytes()
    if own not in program or (HERE / "launcher/assets/icon.jpg").read_bytes() not in program:
        sys.exit(f"{launcher} does not have the project's own pictures")
    files = {"/wiisports-launcher.nro": program}
    for name in ("icon-sports.jpg", "icon-resort.jpg"):
        files["/" + name] = (HERE / "launcher/assets" / name).read_bytes()
    for p in sorted((HERE / "source/sd").rglob("*")):
        if p.is_file():
            files[f"/switch/{p.relative_to(HERE / 'source/sd').as_posix()}"] = p.read_bytes()
    index, data = {}, b""
    for name, b in files.items():
        index[name] = [len(data), len(b), 0]
        data += b
    head = json.dumps({"files": index}).encode()
    (ENGINE / "extras.kit").write_bytes(packed(struct.pack("<I", len(head)) + head + data))

    sizes = {p.name: p.stat().st_size for p in sorted(ENGINE.iterdir()) if p.suffix in (".gz", ".kit", ".bin")}
    (ENGINE / "manifest.json").write_text(json.dumps(sizes))
    everything = [p for p in ENGINE.rglob("*") if p.is_file()]
    for p in sorted(everything, key=lambda p: -p.stat().st_size)[:8]:
        print(f"{p.stat().st_size / 1048576:6.1f} MB  {p.relative_to(ENGINE).as_posix()}  {hashlib.sha256(p.read_bytes()).hexdigest()[:16]}")
    print(f"{sum(p.stat().st_size for p in everything) / 1048576:.1f} MB in {len(everything)} files")


main()
