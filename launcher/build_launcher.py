#!/usr/bin/env python3
"""Build wiisports-launcher.nro, and put pictures on the games' NROs.

    build_launcher.py build <devkitpro folder> <assets folder> <out.nro>
    build_launcher.py icon  <game.nro> <icon.jpg> <out.nro>

The assets folder holds assets.bin and icon.jpg (tools/make_assets.ps1). It holds no game code or data.
"""
import json
import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
# One version for the whole collection, the one the launcher checks for updates (src/update.c).
VERSION = json.loads((HERE.parent / "docs/install/version.json").read_text(encoding="utf8"))["version"]


def build(devkitpro, assets, out):
    dkp = Path(devkitpro)
    portlibs = dkp / "portlibs/switch"
    arch = ["-march=armv8-a+crc+crypto", "-mtune=cortex-a57", "-mtp=soft", "-fPIE"]
    link = dkp / "devkitA64/bin/aarch64-none-elf-gcc.exe"
    cc = [str(link), *arch]
    if not link.exists():
        # The KartPadNX tools: clang compiles, and their aarch64-none-elf-g++ stand-in only links.
        link = link.with_name("aarch64-none-elf-g++.exe")
        root = dkp / "devkitA64"
        cc = [str(Path(os.environ["KPNX_LLVM"]) / "bin/clang.exe"), "--target=aarch64-none-elf", f"--sysroot={root / 'aarch64-none-elf'}",
              "-march=armv8-a+crc+crypto", "-mtune=cortex-a57", "-fPIE", "-D_GNU_SOURCE"]
    specs = (dkp / "libnx/switch.specs").as_posix()
    env = dict(os.environ, DEVKITPRO=dkp.as_posix())
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        objects = []
        for name in ("main", "ui", "music", "update", "updater", "patch"):
            obj = tmp / f"{name}.o"
            subprocess.run([*cc, "-std=gnu11", "-O2", "-Wall", "-Wextra", "-D__SWITCH__",
                            f"-I{dkp / 'libnx/include'}", f"-I{portlibs / 'include'}",
                            "-c", str(HERE / f"src/{name}.c"), "-o", str(obj)], check=True, env=env)
            objects.append(str(obj))
        elf, nacp, romfs = tmp / "launcher.elf", tmp / "launcher.nacp", tmp / "romfs"
        subprocess.run([str(link), f"-specs={specs}", *arch, "-o", str(elf), *objects, f"-L{portlibs / 'lib'}",
                        f"-L{dkp / 'libnx/lib'}", "-lmpg123", "-lcurl", "-lz", "-lnx", "-lm"], check=True, env=env)
        romfs.mkdir()
        (romfs / "assets.bin").write_bytes((Path(assets) / "assets.bin").read_bytes())
        tools = dkp / "tools/bin"
        subprocess.run([str(tools / "nacptool.exe"), "--create", "Sports Collection Launcher", "Alex, youla", VERSION, str(nacp)], check=True)
        subprocess.run([str(tools / "elf2nro.exe"), str(elf), str(out), f"--nacp={nacp}",
                        f"--icon={Path(assets) / 'icon.jpg'}", f"--romfsdir={romfs}"], check=True)
    print(f"{out}: {Path(out).stat().st_size} bytes")


def icon(nro, picture, out):
    """An NRO ends with "ASET": the icon, the title block and an optional romfs. Only the icon changes."""
    data, jpg = Path(nro).read_bytes(), Path(picture).read_bytes()
    if data[0x10:0x14] != b"NRO0":
        sys.exit(f"{nro} is not an NRO")
    size = struct.unpack_from("<I", data, 0x18)[0]
    if data[size:size + 4] != b"ASET":
        sys.exit(f"{nro} has no asset section")
    parts = [struct.unpack_from("<QQ", data, size + 8 + i * 16) for i in range(3)]
    nacp, romfs = (data[size + at:size + at + n] for at, n in parts[1:])
    blocks, at = [], 0x38
    head = b"ASET" + data[size + 4:size + 8]
    for block in (jpg, nacp, romfs):
        head += struct.pack("<QQ", at, len(block))
        blocks.append(block)
        at += len(block)
    Path(out).write_bytes(data[:size] + head + b"".join(blocks))
    print(f"{out}: icon {len(jpg)} bytes, code unchanged")


if __name__ == "__main__":
    if len(sys.argv) == 5 and sys.argv[1] in ("build", "icon"):
        (build if sys.argv[1] == "build" else icon)(*sys.argv[2:])
    else:
        sys.exit(__doc__)
