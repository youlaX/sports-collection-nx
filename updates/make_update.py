#!/usr/bin/env python3
"""For whoever publishes a version: keep its builds, and make the patches that bring older versions to it.

    make_update.py <wiisports-launcher.nro> [--replace] [--rebuild]

release.py runs it, after everything that has to happen before.

Needs numpy (py -m pip install numpy). Run it after both games were built and docs/install/version.json was raised.
It takes the newest build of each game in out/, keeps it in out/releases/<version>/ and writes docs/install/updates/<version>/:
one list and up to three patches for each older version kept. Commit that folder, never out/releases: it holds the games.
With --rebuild it makes no patches, and later versions start from this one: for when the translator changed.
Stops if a patch would carry anything made from a disc. See updates/README.md.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

import patchfile

TOP = Path(__file__).resolve().parent.parent
RELEASES, SITE = TOP / "out/releases", TOP / "docs/install/updates"
GAMES = ("wiisports", "wiisportsresort")
LAUNCHER = "wiisports-launcher"
OLDER = 5  # versions that can update; from before those, the installer's page builds a new folder
GAME_CODE = re.compile(r"^func_[0-9A-Fa-f]{8}$")  # every function the translator writes, and nothing else, has such a name
WINDOW, TEXT_WINDOW = 32, 64  # bytes in a row that are also in the disc's program: more than chance


class Stop(Exception):
    pass


def version_key(name):
    return tuple(int(n) for n in name.split("."))


def functions(elf):
    """The translated functions: [(address, size)]."""
    data = Path(elf).read_bytes()
    table, = struct.unpack_from("<Q", data, 40)
    count, = struct.unpack_from("<H", data, 60)
    sections = [struct.unpack_from("<IIQQQQIIQQ", data, table + 64 * i) for i in range(count)]
    symbols = next((s for s in sections if s[1] == 2), None)
    if not symbols:
        raise Stop(f"{elf} has no symbols: the game's own functions cannot be told apart.")
    names, found = sections[symbols[6]][4], set()
    for at in range(symbols[4], symbols[4] + symbols[5], 24):
        name, info, _, _, address, size = struct.unpack_from("<IBBHQQ", data, at)
        if info & 15 == 2 and size:
            start = names + name
            if GAME_CODE.match(data[start:data.index(b"\0", start)].decode("latin1")):
                found.add((address, size))
    if len(found) < 1000:
        raise Stop(f"{elf}: only {len(found)} translated functions found. Did their names change?")
    return sorted(found), sections, data


def check(name, elf, dols, changed, new):
    """Nothing of the disc in what the patch carries: neither translated functions nor pieces of either program."""
    found, sections, data = functions(elf)
    text = next(s for s in sections if s[1] == 1 and s[2] & 4 and s[5] > 1 << 20)
    piece = data[text[4]:text[4] + text[5]]
    if new.same[text[3] + 0x80:text[3] + text[5]] != piece[0x80:]:
        raise Stop(f"{name}: {Path(elf).name} is not the file this NRO was made from.")
    for address, size in found:
        if (changed[address // 4:(address + size + 3) // 4] == 2).any():
            raise Stop(f"{name}: the game's own code differs from the older version (at {address:#x}), so a patch would carry "
                       "game code. The translator or its settings changed: add --rebuild, and players build this version on the page.")
    # Every stretch of the result with two new words in it that are not just zero, against both programs at any alignment and in both byte orders.
    # The disc's programs and ours share a few file names, so text has to match for longer.
    words, compared = patchfile.words_of(new.same), 0
    for size, text_too in ((WINDOW, False), (TEXT_WINDOW, True)):
        n = size // 4
        at = np.flatnonzero(np.convolve((changed != 0) & (words != 0), np.ones(n, "u1"))[n - 1:len(changed)] > 1)
        around = words[at[:, None] + np.arange(n)].copy().view("u1").reshape(-1, size)
        letters = (((around >= 32) & (around < 127)) | (around == 0)).all(axis=1)
        plain = (np.diff(np.sort(around, axis=1), axis=1) != 0).sum(axis=1) < 6  # zeros and the like say nothing
        at = at[~plain & (text_too | ~letters)]
        compared += len(at)
        mine = patchfile.keys(words, n)[at]
        for dol in dols:
            program = Path(dol).read_bytes()
            for skip in range(4):
                part = program[skip:len(program) - (len(program) - skip) % 4]
                for order in ("<u4", ">u4"):
                    hit = np.isin(mine, patchfile.keys(np.frombuffer(part, order).astype("<u4"), n))
                    if hit.any():
                        where = int(at[np.argmax(hit)]) * 4
                        raise Stop(f"{name}: the patch would carry bytes of the disc's program: {int(hit.sum())} places, the first at "
                                   f"{where:#x} of the new build ({new.same[where:where + 24]!r}).")
    return len(found), compared


def one(job):
    name, old, new, out, elf, dols = job
    before, after = Path(old).read_bytes(), Path(new).read_bytes()
    launcher = name == LAUNCHER
    if launcher and len(patchfile.Nro(before).romfs) != len(patchfile.Nro(after).romfs):
        raise Stop("The launcher's pictures have another size than before. Its patch keeps the player's own: add "
                   "--rebuild, and players build this version on the page.")
    patch, changed, result = patchfile.make(before, after, launcher)
    note = "no game code in the launcher"
    if not launcher:
        count, windows = check(name, elf, dols, changed, result)
        note = f"{count} game functions unchanged, {windows} new places compared with the disc"
    Path(out).write_bytes(patch)
    return name, len(patch), hashlib.sha256(patch).hexdigest(), note


def newest(stem):
    found = sorted((TOP / "out").glob(f"{stem}-????????.nro"), key=lambda p: p.stat().st_mtime)
    if not found or not found[-1].with_suffix(".elf").exists():
        raise Stop(f"No build of {stem} in out/. Build both games first: source/build_nx.py")
    return found[-1]


def keep(version, launcher, replace):
    """The release's own copy in out/releases/<version>/."""
    home = RELEASES / version
    wanted = {f"{LAUNCHER}.nro": launcher}
    for game in GAMES:
        nro = newest(game)
        wanted[f"{game}.nro"], wanted[f"{game}.elf"] = nro, nro.with_suffix(".elf")
    digest = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
    if home.exists():
        other = [n for n, p in wanted.items() if n.endswith(".nro") and (not (home / n).exists() or digest(home / n) != digest(p))]
        if other and not replace:
            raise Stop(f"Version {version} is kept already, with another {', '.join(other)}. Raise docs/install/version.json, or add "
                       "--replace if that version never went out.")
    home.mkdir(parents=True, exist_ok=True)
    for name, path in wanted.items():
        (home / name).unlink(missing_ok=True)
        try:
            os.link(path, home / name)  # the same file under a second name: takes no space of its own
        except OSError:
            shutil.copyfile(path, home / name)
    files = {p.relative_to(TOP / "source/sd").as_posix(): digest(p) for p in sorted((TOP / "source/sd").rglob("*")) if p.is_file()}
    (home / "files.json").write_text(json.dumps(files, indent=1), encoding="utf8")
    return home


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("launcher", type=Path)
    ap.add_argument("--replace", action="store_true")
    ap.add_argument("--rebuild", action="store_true")
    a = ap.parse_args()
    version = json.loads((TOP / "docs/install/version.json").read_text(encoding="utf8"))["version"]
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise Stop(f"docs/install/version.json says {version}: it must be three numbers, like 1.2.0.")
    dols = [TOP / "work/dol" / g / "main.dol" for g in GAMES]
    if missing := [str(d) for d in dols if not d.exists()]:
        raise Stop(f"Missing: {', '.join(missing)}. The patches are compared with the disc's programs.")
    home = keep(version, a.launcher, a.replace)
    older = sorted((p.name for p in RELEASES.iterdir() if re.fullmatch(r"\d+\.\d+\.\d+", p.name)), key=version_key)
    older = [v for v in older if version_key(v) < version_key(version)][-OLDER:]
    first = home / "first.txt"  # no patch leads from an older version to this one or past it
    if a.rebuild:
        first.write_text("Made with --rebuild\n")
    else:
        first.unlink(missing_ok=True)
    barriers = [v for v in (*older, version) if (RELEASES / v / first.name).exists()]
    if barriers:
        older = [v for v in older if version_key(v) >= version_key(barriers[-1])]
    print(f"Version {version} kept in {home}")
    if not older:
        shutil.rmtree(SITE, ignore_errors=True)
        print("No older version can update to it: players build it on the page. The next version updates from it.")
        return
    work = RELEASES / "new"
    shutil.rmtree(work, ignore_errors=True)
    (work / version).mkdir(parents=True)
    jobs = [(v, (name, str(RELEASES / v / f"{name}.nro"), str(home / f"{name}.nro"), str(work / version / f"{v}-{name}.patch"),
                 str(home / f"{name}.elf"), [str(d) for d in dols])) for v in older for name in (*GAMES, LAUNCHER)]
    done = {}
    with ProcessPoolExecutor(max_workers=2) as pool:  # each needs about 2 GB
        for (v, job), (name, size, sha, note) in zip(jobs, pool.map(one, [j for _, j in jobs])):
            done.setdefault(v, []).append(f"patch switch/{name}.nro {version}/{v}-{name}.patch {size} {sha}")
            print(f"  {v} -> {version}  {name}: {size / 1048576:.2f} MB, {note}")
    now = json.loads((home / "files.json").read_text(encoding="utf8"))
    for v in older:
        before = json.loads((RELEASES / v / "files.json").read_text(encoding="utf8"))
        for name, sha in now.items():
            if before.get(name) == sha:
                continue
            if name.endswith((".cfg", ".toml")) and name in before:
                print(f"  Note: {name} changed since {v}. It holds the player's settings, so the update leaves theirs alone.")
                continue
            target = work / version / name.replace("/", "-")
            shutil.copyfile(TOP / "source/sd" / name, target)
            done[v].append(f"file switch/{name} {version}/{target.name} {target.stat().st_size} {sha}")
        (work / version / f"{v}.txt").write_text("\n".join(["sports-collection-update 1", *done[v], "end", ""]), encoding="ascii", newline="\n")
    shutil.rmtree(SITE, ignore_errors=True)  # only the newest version is ever asked for
    shutil.move(str(work), str(SITE))
    total = sum(p.stat().st_size for p in SITE.rglob("*") if p.is_file())
    print(f"{SITE}: {total / 1048576:.1f} MB. Commit it together with docs/install/version.json and the page's new engine.")


if __name__ == "__main__":
    try:
        main()
    except Stop as e:
        sys.exit(f"Stopped: {e}")
