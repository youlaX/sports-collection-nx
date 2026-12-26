#!/usr/bin/env python3
"""The whole update on a PC, with real builds: make_update.py makes it, the launcher's own C code installs it.

    run.py <gcc> <old folder> <new folder> <folder with the games' main.dol> <work folder>

Each folder of builds holds wiisports.nro/.elf, wiisportsresort.nro/.elf and wiisports-launcher.nro. The work folder is emptied.
gcc is one for this PC that has zlib. Takes about three minutes; the results hold game code: never publish them.
"""
import hashlib
import json
import os
import random
import shutil
import struct
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOP = HERE.parent.parent
sys.path[:0] = [str(HERE.parent), str(TOP / "launcher")]
import make_update as M  # noqa: E402
import patchfile  # noqa: E402

NAMES = ("wiisports", "wiisportsresort", "wiisports-launcher")
PICTURE = b"\xff\xd8\xff\xe0" + bytes(range(256)) * 90  # another size than the project's icons


def personal(data, launcher=False):
    """The same build as another player has it: own cover pictures, and another build ID as from another linker run."""
    n = patchfile.Nro(data)
    body = bytearray(data[:n.code])
    if n.id_at:
        other = hashlib.sha256(b"another").digest()[:n.id_size]
        body[0x40:0x40 + n.id_size] = body[n.id_at:n.id_at + n.id_size] = other
    romfs = bytearray(n.romfs)
    if launcher:
        romfs[-200000:-100000] = random.Random(5).randbytes(100000)
    return whole(body, data[n.code + 4:n.code + 8], PICTURE, n.nacp, bytes(romfs))


def whole(code, version, *blocks):
    at, head = 0x38, b"ASET" + version
    for b in blocks:
        head += struct.pack("<QQ", at, len(b))
        at += len(b)
    return bytes(code) + head + b"".join(blocks)


def expected(mine, new, launcher=False):
    a, b = patchfile.Nro(mine), patchfile.Nro(new)
    return whole(new[:b.code], new[b.code + 4:b.code + 8], a.icon, b.nacp, a.romfs if launcher else b.romfs)


def state(folder):
    return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.rglob("*") if p.is_file()}


failed = 0


def ok(what, good, more=""):
    global failed
    failed += not good
    print(("ok    " if good else "FAIL  ") + what, more if not good else "", flush=True)


def main():
    gcc, old, new, dols, work = sys.argv[1], *(Path(a).resolve() for a in sys.argv[2:])
    shutil.rmtree(work, ignore_errors=True)
    fake, page, card = work / "repo", work / "repo/docs/install", work / "card"
    (fake / "work").mkdir(parents=True)
    page.mkdir(parents=True)
    shutil.copytree(dols, fake / "work/dol")
    shutil.copytree(TOP / "source/sd", fake / "source/sd")
    M.TOP, M.RELEASES, M.SITE = fake, fake / "out/releases", page / "updates"
    exe = work / "host.exe"
    subprocess.run([gcc, "-std=gnu11", "-O2", "-Wall", "-Wextra", "-Werror", "-o", exe, HERE / "host.c", HERE / "sha256.c",
                    TOP / "launcher/src/updater.c", TOP / "launcher/src/patch.c", "-static", "-lz"], check=True,
                   env=dict(os.environ, PATH=str(Path(gcc).parent) + os.pathsep + os.environ["PATH"]))

    def release(version, folder):
        (page / "version.json").write_text(json.dumps({"version": version, "notes": "Test"}))
        shutil.rmtree(fake / "out/builds", ignore_errors=True)
        for name in NAMES[:2]:
            for end in ("nro", "elf"):
                shutil.copyfile(folder / f"{name}.{end}", fake / f"out/{name}-{version.replace('.', '').zfill(8)}.{end}")
        sys.argv = ["make_update.py", str(folder / "wiisports-launcher.nro")]
        M.main()

    (fake / "out").mkdir()
    release("1.2.0", old)
    (fake / "source/sd/wiisports/font_extra.bin").write_bytes(b"a new file" * 50)
    (fake / "source/sd/wiisports/font_western.bin").write_bytes(b"a changed file" * 50)
    release("1.2.1", new)

    before = {n: personal((old / f"{n}.nro").read_bytes(), "launcher" in n) for n in NAMES}
    after = {n: expected(before[n], (new / f"{n}.nro").read_bytes(), "launcher" in n) for n in NAMES}

    def fresh(games=NAMES, own_folder=False):
        shutil.rmtree(card, ignore_errors=True)
        shutil.copytree(TOP / "source/sd", card / "switch")
        (card / "switch/wiisports-launcher").mkdir()
        (card / "switch/wiisports-launcher/version.json").write_text('{"version": "1.2.0", "notes": "x"}')
        for n in games:
            (card / "switch" / (f"{n}/{n}.nro" if own_folder and "launcher" not in n else f"{n}.nro")).write_bytes(before[n])

    def run(trouble="none"):
        r = subprocess.run([exe, f"{card.as_posix()}/", f"{page.as_posix()}/", trouble], capture_output=True, text=True)
        return r.stdout.strip() if r.returncode == 0 else f"exit {r.returncode}: {r.stdout}"

    def is_new(name, path=None):
        return (card / "switch" / (path or f"{name}.nro")).read_bytes() == after[name]

    fresh()
    said = run()
    ok("all three files updated", said.startswith("updated"), said)
    for n in NAMES:
        ok(f"  {n}: exactly the new build, with the player's own icon", is_new(n))
    ok("  a changed and a new file arrived", (card / "switch/wiisports/font_extra.bin").exists() and
       (card / "switch/wiisports/font_western.bin").read_bytes().startswith(b"a changed file"))
    ok("  the old versions are kept", (card / "switch/wiisports.nro.bak").read_bytes() == before["wiisports"])
    ok("  the version is written", json.loads((card / "switch/wiisports-launcher/version.json").read_text())["version"] == "1.2.1")
    ok("  nothing half-made is left", not list(card.rglob("*.new")))
    ok("  asked again: up to date", run() == "up to date")

    (card / "switch/wiisports.nro").unlink()  # power lost between the two renames
    said = run()
    ok("power lost during the swap: the old game is back", (card / "switch/wiisports.nro").read_bytes() == before["wiisports"], said)
    (card / "switch/wiisports-launcher/version.json").write_text('{"version": "1.2.0"}')
    said = run()
    ok("  and the update can be repeated", said.startswith("updated") and is_new("wiisports") and is_new("wiisportsresort"), said)

    fresh(("wiisports", "wiisports-launcher"), own_folder=True)
    said = run()
    ok("one game only, in its own folder", said.startswith("updated") and is_new("wiisports", "wiisports/wiisports.nro"), said)

    # From here on nothing may change. Fetches: 1 version, 2 list, 3 Wii Sports, 4 Resort, 5 launcher, 6 and 7 files.
    for trouble in ("cut:3", "flip:3", "missing:3", "flip:5", "missing:7", "cut:2", "stop:1", "stop:70", "stop:150", "stop:260", "stop:330"):
        fresh()
        was = state(card)
        said = run(trouble)
        ok(f"trouble {trouble}: nothing changed", state(card) == was and not said.startswith("updated"), said)
        print("        said:", said)
    fresh()
    damaged = bytearray(before["wiisportsresort"])
    damaged[0x300000] ^= 1
    (card / "switch/wiisportsresort.nro").write_bytes(damaged)
    was = state(card)
    said = run()
    ok("another build of one game: nothing changed", state(card) == was and "Build it again" in said, said)
    fresh()
    (card / "switch/wiisports-launcher/version.json").write_text('{"version": "1.1.0"}')
    ok("no patch for that version: build again", run() == "rebuild")

    # Damaged patches that the list calls right: refused by the code that reads them.
    listing = page / "updates/1.2.1/1.2.0.txt"
    good, target = listing.read_text(), page / "updates/1.2.1/1.2.0-wiisports-launcher.patch"
    patch, rng, crashed = target.read_bytes(), random.Random(1), []
    head = patchfile.HEAD.size
    for k in range(60):
        bad = bytearray(patch)
        at = rng.randrange(8, head) if k % 2 else rng.randrange(head, len(patch))
        bad[at] ^= 1 << rng.randrange(8)
        target.write_bytes(bad)
        listing.write_text("sports-collection-update 1\npatch switch/wiisports-launcher.nro 1.2.1/1.2.0-wiisports-launcher.patch "
                           f"{len(bad)} {hashlib.sha256(bad).hexdigest()}\nend\n", newline="\n")
        if k == 0:
            fresh(("wiisports-launcher",))
            was = state(card)
        said = run()
        if state(card) != was:
            if 108 <= at < 140 and said.startswith("updated"):  # only the build ID itself, which nothing reads
                fresh(("wiisports-launcher",))
                continue
            crashed.append((at, said))
            fresh(("wiisports-launcher",))
        elif said.startswith("exit"):
            crashed.append((at, said))
    ok("60 damaged patches refused without a crash", not crashed, crashed[:3])
    for line in ("patch switch/../evil.nro a 1 " + "0" * 64, "file switch/other.nro a 1 " + "0" * 64, "file switch/wiisports/../../x a 1 " + "0" * 64,
                 "patch switch/wiisports.nro ../../../a 1 " + "0" * 64, "file switch/wiisports/a https://b 1 " + "0" * 64):
        listing.write_text(f"sports-collection-update 1\n{line}\nend\n", newline="\n")
        ok(f"refused: {line[:44]}", run() == "rebuild")
    listing.write_text(good, newline="\n")
    target.write_bytes(patch)

    # The maker itself must refuse to write anything of the disc.
    elf = bytearray((new / "wiisports.elf").read_bytes())
    nro = bytearray((new / "wiisports.nro").read_bytes())
    found, sections, _ = M.functions(new / "wiisports.elf")
    text = next(s for s in sections if s[1] == 1 and s[2] & 4 and s[5] > 1 << 20)
    address, size = max(found, key=lambda f: f[1])
    program = (dols / "wiisportsresort/main.dol").read_bytes()  # the other game's: its own is in the player's NRO already
    mine = bytes((old / "wiisports.nro").read_bytes())

    def refused(what, nro, elf):
        (work / "bad.nro").write_bytes(nro)
        (work / "bad.elf").write_bytes(elf)
        try:
            M.one(("wiisports", str(old / "wiisports.nro"), str(work / "bad.nro"), str(work / "bad.patch"), str(work / "bad.elf"),
                   [str(dols / g / "main.dol") for g in NAMES[:2]]))
            ok(what, False, "a patch was written")
        except M.Stop as e:
            ok(what, not (work / "bad.patch").exists(), str(e))
            print("        said:", e)

    changed_nro, changed_elf = nro[:], elf[:]
    for k in range(16):  # sixteen other instructions inside one of the game's functions
        word = struct.pack("<I", 0x9B007C00 + k * 0x21)
        changed_nro[address + 400 + k * 4:address + 404 + k * 4] = word
        changed_elf[text[4] + address - text[3] + 400 + k * 4:text[4] + address - text[3] + 404 + k * 4] = word
    refused("game code that changed", changed_nro, changed_elf)
    at = next(i for i in range(0x100, len(program) - 256, 256) if len(set(program[i:i + 256])) > 90 and mine.find(program[i + 96:i + 160]) < 0)
    data = next(s for s in sections if s[5] > 1 << 20 and s[2] & 2 and not s[2] & 4 and s[1] == 1)
    leak = nro[:]
    leak[data[3] + 0x1000:data[3] + 0x1100] = program[at:at + 256]
    refused("a piece of the disc's program in the data", leak, elf)
    print("FAILED" if failed else "All passed", failed or "")
    return failed


if __name__ == "__main__":
    sys.exit(main())
