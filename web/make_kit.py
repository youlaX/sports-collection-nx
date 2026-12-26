#!/usr/bin/env python3
"""For whoever publishes the website: everything the page needs to build the games, except what comes from the player's disc.

    make_kit.py <work tree that has built both games> <out folder>

It takes the exact inputs of the PC build's link, leaves out every object made from the game, strips debug data, and adds
the headers the game's code is compiled with. It stops if anything made from the game is left.
"""
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

GAMES = {"wsports": dict(source="WiiSports-NX", nro="wiisports", title="Wii Sports", non_eabi="8010FD20,801043F4"),
         "wsr": dict(source="WiiSportsResort-NX", nro="wiisportsresort", title="Wii Sports Resort", non_eabi="8004D350,80041244")}
GAME_MADE = re.compile(r"self-build|/translation/|main(_patched)?\.dol|mkw_data_init|data_sections_init|guest_symbol_table")
NOT_NEEDED = {"-MD", "-pipe"}  # the debug options stay: without them the code comes out slightly different


def run(*cmd, **kw):
    return subprocess.run([str(c) for c in cmd], check=True, capture_output=True, text=True, **kw).stdout


def windows_args(text):
    return [a or b for a, b in re.findall(r'"([^"]*)"|(\S+)', text)]


def pack(path, data):
    with open(path, "wb") as f, gzip.GzipFile(fileobj=f, mode="wb", compresslevel=9, mtime=0, filename="") as z:
        z.write(data)
    print(f"{path.name}: {len(data) >> 20} MB, {path.stat().st_size / 1048576:.1f} MB packed")


def write_kits(out, kits):
    """One file per game: a JSON index, then the data, gzip over all of it. What both games use is in shared.bin."""
    common = set.intersection(*({hashlib.sha256(d).digest() for d in files.values()} for _, files in kits))
    shared, where = io.BytesIO(), {}
    for info, files in kits:
        own, index = io.BytesIO(), {}
        for name, data in files.items():
            digest = hashlib.sha256(data).digest()
            if digest in common:
                if digest not in where:
                    where[digest] = [shared.tell(), len(data), 1]
                    shared.write(data)
                index[name] = where[digest]
            else:
                index[name] = [own.tell(), len(data), 0]
                own.write(data)
        head = json.dumps(dict(info, files=index), separators=(",", ":")).encode()
        pack(out / f"{info['project']}.kit", struct.pack("<I", len(head)) + head + own.getvalue())
    pack(out / "shared.bin", shared.getvalue())


def no_game_bytes(data, dol, count=200):
    """Names can mislead: look for pieces of the game itself, spread over the whole executable."""
    step, found, tried = len(dol) // (count * 4), [], 0
    for at in range(0x100, len(dol) - 32, step):
        piece = dol[at:at + 32]
        if len(set(piece)) < 14:  # padding and tables of small numbers are everywhere
            continue
        tried += 1
        if piece in data:
            found.append(at)
    print(f"{tried} pieces of the game looked for, {len(found)} found")
    if found or tried < count // 2:
        sys.exit(f"this kit has game data in it: {[hex(a) for a in found[:8]]}")


def make(work, project):
    game, ws = GAMES[project], work / f"build/ws-{project}"
    build, tools = ws / "build/switch-fullapp", work / "build/tools"
    llvm, dkp = tools / "llvm/bin", tools / "devkitpro"
    ninja = tools / "ninja/ninja.exe"
    root = work.as_posix() + "/"
    kit = {}

    def web(text):  # this PC's paths as the page's
        text = text.replace('\\"', '"').replace("\\", "/").replace(root, "/w/")
        if re.search(r"(?<![A-Za-z])[A-Za-z]:/", text):
            sys.exit(f"still a PC path: {text}")
        return text

    def absolute(path):
        return path if re.match(r"[A-Za-z]:", path) else f"{build.as_posix()}/{path}"

    # 1. The link: the PC build's own command, with lld writing down every file it opens.
    link = next(c for c in json.loads(run(ninja, "-C", build, "-t", "compdb", "-x")) if c["output"] == "kartpad_full.elf")["command"]
    link = re.search(r'cd \. && (.*) && cd \."?$', link)[1]
    with tempfile.TemporaryDirectory(dir=work / "build") as tmp:
        tmp = Path(tmp)
        (tmp / "args.rsp").write_text(re.search(r'aarch64-none-elf-g\+\+\.exe"? (.*)$', link, re.S)[1])
        env = dict(os.environ, KPNX_PYTHON=sys.executable, KPNX_NXTOOLS=str(next((work / "work/external/kartpadnx050").rglob("nxtools.py"))),
                   KPNX_DEVKITPRO=str(dkp), KPNX_LLVM=str(tools / "llvm"), TEMP=str(tmp), TMP=str(tmp))
        args = [a for a in windows_args((tmp / "args.rsp").read_text())]
        args[args.index("-o") + 1] = str(tmp / "kartpad_full.elf")  # the name ends up in the NRO
        for i, a in enumerate(args):
            if a.endswith(".map"):
                args[i] = str(tmp / "check.map")
        (tmp / "args.rsp").write_text("\n".join(f'"{a}"' for a in args))
        subprocess.run([str(dkp / "devkitA64/bin/aarch64-none-elf-g++.exe"), f"@{tmp / 'args.rsp'}", "-Xlinker", f"--reproduce={tmp / 'r.tar'}"],
                       check=True, cwd=build, env=env)
        with tarfile.open(tmp / "r.tar") as tar:
            opened = {m.name.partition("/")[2] for m in tar if m.isfile()}
            tar.extractall(tmp / "r", members=[m for m in tar if not GAME_MADE.search(m.name)], filter="data")
        top = tmp / "r/r"
        response = (top / "response.txt").read_text().splitlines()
        drive = work.drive.rstrip(":") + "/" + root[3:]  # lld writes G:/x as G/x
        temp = drive + tmp.relative_to(work).as_posix() + "/"

        def linked(path):
            name = path.replace("\\", "/").replace(temp, "/w/link/").replace(drive, "/w/")
            name = re.sub(r"kpnx-link-\w+/", "", name)
            return name if name.startswith("/w/") else sys.exit(f"outside the work tree: {path}")

        arguments, skip = ["--strip-debug"], False
        for line in response:
            for a in windows_args(line):
                if skip:
                    skip = False
                    continue
                if a in ("--chroot", "--rsp-quoting", "-Map", "-o"):
                    skip = True
                elif a in opened and "/" in a:
                    if GAME_MADE.search(a) or re.search(r"libmkw_(base_shared|data_init)\.a$", a):
                        # The page's own objects go exactly here: with two definitions of a function, the first one wins.
                        kind = next(k for k, p in dict(dispatch="indirect_dispatch", registration=r"registration_\d", data="mkw_data_init",
                                                       shards="mkw_base_shared").items() if re.search(p, a))
                        if f"@{kind}@" not in arguments:
                            arguments.append(f"@{kind}@")
                    else:
                        arguments.append(linked(a))
                elif "/" in a and (top / a).exists():
                    arguments.append(linked(a))
                elif "/" in a and arguments and arguments[-1] == "-L":
                    arguments.append(linked(a))
                else:
                    arguments.append(a)
        files = [p for p in top.rglob("*") if p.is_file() and p.suffix in (".o", ".a", ".ld", ".sym")]  # .sym: the order of the most used functions
        for p in files:
            rel = p.relative_to(top).as_posix()
            if GAME_MADE.search(rel) or re.search(r"libmkw_(base_shared|data_init)\.a$", rel):
                continue
            if p.suffix in (".o", ".a"):
                run(llvm / "llvm-objcopy.exe", "--strip-debug", p)
            if p.suffix == ".a":
                for member in run(llvm / "llvm-ar.exe", "t", p).split():
                    if re.search(r"shard_|registration_\d|indirect_dispatch|data_sections_init|guest_symbol_table", member):
                        sys.exit(f"game object {member} in {rel}")
            kit[linked(rel)] = p.read_bytes()
    folders = {arguments[i + 1] for i, a in enumerate(arguments[:-1]) if a == "-L"}
    for a in arguments:
        path = re.search(r"/w/.*", a)
        if path and path[0] not in kit and path[0] not in folders and not a.startswith(("-L", "-rpath")):
            sys.exit(f"the linker needs {a}, which is not in the kit")

    # 2. How the game's code is compiled, and the headers it includes.
    commands = [c for c in run(ninja, "-C", build, "-t", "commands", "kartpad_full.elf").splitlines()
                if " -c " in c and "self-build" in c]
    kinds = {"shard": r"/shard_", "dispatch": r"/indirect_dispatch", "registration": r"/registration_\d", "data": r"data_sections_init\.|guest_symbol_table"}
    flags, headers = {}, set()
    for c in commands:
        kind = next(k for k, pattern in kinds.items() if re.search(pattern, c))
        a = windows_args(c)[1:]
        native = a[a.index("-o") + 1]
        keep, i = [], 0
        while i < len(a):
            if a[i] in ("-o", "-MT", "-MF", "-c"):
                i += 2
                continue
            if a[i] not in NOT_NEEDED:
                keep.append(web(a[i]))
            i += 1
        if flags.setdefault(kind, keep) != keep:
            sys.exit(f"{kind}: not all files are compiled alike")
        for line in run(ninja, "-C", build, "-t", "deps", native).splitlines()[1:]:
            if line.strip() and "self-build" not in line:
                headers.add(absolute(line.strip()))
    # What the console's recordings say is hot (work/pgo, sample PGO): names of functions and counts, no code.
    for profile in sorted({a.partition("=")[2] for keep in flags.values() for a in keep if a.startswith("-fprofile-sample-use=")}):
        if not profile.startswith("/w/work/pgo/"):
            sys.exit(f"{profile}: a profile from outside work/pgo")
        kit[profile] = (work / profile[3:]).read_bytes()
    for h in sorted(headers):
        real = Path(h).resolve()
        kit[web(real.as_posix()) if real.is_relative_to(work) else web(h)] = Path(h).read_bytes()

    # 3. For the translator: the project, the address map, and the runtime sources it checks against.
    source = work / "source" / game["source"]
    runtime = ws / "build/wiicompiled-fpscr/runtime/src"
    for p in sorted(runtime.rglob("*")):
        if p.suffix in (".cpp", ".h", ".hpp", ".inc", ".c"):
            kit[f"/ws/build/wiicompiled-fpscr/runtime/src/{p.relative_to(runtime).as_posix()}"] = p.read_bytes()
    kit["/ws/MAP.txt"] = (source / f"projects/{project}/MAP.txt").read_bytes()
    yml = (ws / f"build/{project}.yml").read_text(encoding="utf8")
    yml = re.sub(r"path: \S*main(_patched)?\.dol", "path: /ws/main.dol", re.sub(r"path: \S*MAP\.txt", "path: /ws/MAP.txt", yml))
    kit["/ws/build/project.yml"] = yml.encode()

    sys.path.insert(0, str(work / "source/tooling"))
    import natives
    kit["/ws/natives.json"] = json.dumps(natives.web_rules(project)).encode()

    # 4. The few instructions of the game that are replaced before translating (patch_dol.py), as a list.
    old, new = ((source / "work/extracted/sys" / n).read_bytes() for n in ("main.dol", "main_patched.dol"))
    assert len(old) == len(new)
    patches = [[i, struct.unpack_from(">I", new, i)[0]] for i in range(0, len(old) - 3, 4) if old[i:i + 4] != new[i:i + 4]]

    # 5. The NRO's title block and files: shaders of the renderer, nothing of the game.
    kit["/nro/nacp"] = (build / "kartpad-full.nacp").read_bytes()
    romfs = build / "kartpad-romfs"
    for p in sorted(romfs.rglob("*")):
        if p.is_file():
            kit[f"/romfs/{p.relative_to(romfs).as_posix()}"] = p.read_bytes()
    for name in kit:
        if GAME_MADE.search(name.replace("/ws/build/wiicompiled-fpscr/runtime/src/", "")):
            sys.exit(f"{name} must not be in a kit")
    no_game_bytes(b"".join(kit.values()), old)
    print(f"{project}: {list(flags)}, {len(headers)} headers, {len(patches)} replaced instructions, {len(arguments)} link arguments")
    return dict(project=project, nro=game["nro"], title=game["title"], non_eabi=game["non_eabi"],
                reload_elision="1" if project == "wsr" else "0",  # as translate() in source/build_nx.py
                link=arguments, flags=flags,
                dol=dict(sha256=hashlib.sha256(old).hexdigest(), patched=hashlib.sha256(new).hexdigest(), patches=patches)), kit


if __name__ == "__main__":
    folder = Path(sys.argv[2]).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    write_kits(folder, [make(Path(sys.argv[1]).resolve(), project) for project in GAMES])