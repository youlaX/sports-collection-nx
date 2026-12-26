#!/usr/bin/env python3
"""For whoever publishes a version: everything between the finished source code and "git push", in one command.

    release.py <version> "<what is new>" [--built] [--rebuild]

    release.py 1.2.0 "Two players at 60 FPS, updates from the launcher"

It raises docs/install/version.json, builds the launcher and both games, remakes the page's engine from those builds and
makes the patches for the older versions. It publishes nothing: at the end it says what to commit. If it stops, solve what it
says and run it again.

    --built     the newest builds of both games are right already: do not build them again
    --rebuild   the translator changed: no patches, every player builds this version on the page

Needs a PC on which web/build_pc.py has worked once, and numpy (py -m pip install numpy). See updates/README.md.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOP = HERE.parent
GAMES = {"wiisports": ("sports", "wsports"), "wiisportsresort": ("resort", "wsr")}
VERSION = TOP / "docs/install/version.json"
ENGINE = TOP / "docs/install/engine"
COMPILERS = ("clang.js", "clang.wasm.gz", "lld.js", "lld.wasm.gz", "translator/translator.wasm")


class Stop(Exception):
    pass


def git(*args):
    r = subprocess.run(["git", *args], cwd=TOP, capture_output=True, text=True, encoding="utf8")
    return r.stdout.strip() if r.returncode == 0 else None


def run(*cmd):
    if subprocess.run([sys.executable, "-u", *map(str, cmd)], cwd=TOP, env=dict(os.environ, PYTHONUTF8="1")).returncode:
        raise Stop(f"{Path(cmd[0]).name} failed. What it said is above; nothing was published.")


def number(version):
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise Stop(f"{version}: a version is three numbers, like 1.2.0.")
    return tuple(map(int, version.split(".")))


def ready(version, built):
    """What would otherwise only be noticed after an hour of building."""
    if os.environ.get("NX_TK"):
        raise Stop("NX_TK is set, so the builds would not go where the page's engine is made from. Unset it first.")
    try:
        import numpy  # noqa: F401
    except ImportError:
        raise Stop("numpy is missing: py -m pip install numpy") from None
    wanted = [TOP / f"work/dol/{g}/main.dol" for g in GAMES]
    if built:
        wanted += [TOP / f"build/ws-{project}/build/switch-fullapp/{g}.nro" for g, (_, project) in GAMES.items()]
    if missing := [p for p in wanted if not p.exists()]:
        raise Stop(f"{missing[0]} is missing. Run web/build_pc.py with your disc image once on this PC.")
    if missing := [name for name in COMPILERS if not (ENGINE / name).exists()]:
        raise Stop(f"docs/install/engine/{missing[0]} is missing: git checkout -- docs/install/engine")
    if git("fetch", "-q", "origin", "main") is None:
        print("Note: GitHub could not be reached. This only compares with what was fetched last.")
    published = git("show", "origin/main:docs/install/version.json")
    if published and number(version) <= number(json.loads(published)["version"]):
        raise Stop(f"{json.loads(published)['version']} is out already. The new version must be higher than that.")
    if git("rev-parse", "origin/main") and git("merge-base", "--is-ancestor", "origin/main", "HEAD") is None:
        raise Stop("GitHub has changes that this folder does not have: git pull")


def same_build():
    """The engine comes from the build folder and the patches from out/: both must be the same build."""
    for game, (_, project) in GAMES.items():
        kept = sorted((TOP / "out").glob(f"{game}-????????.nro"), key=lambda p: p.stat().st_mtime)
        inside = TOP / f"build/ws-{project}/build/switch-fullapp/{game}.nro"
        if not kept or hashlib.sha256(kept[-1].read_bytes()).digest() != hashlib.sha256(inside.read_bytes()).digest():
            raise Stop(f"The newest {game} in out/ is not the one in build/. Run this again without --built.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("version")
    ap.add_argument("notes")
    ap.add_argument("--built", action="store_true")
    ap.add_argument("--rebuild", action="store_true")
    a = ap.parse_args()
    started, step = time.time(), lambda text: print(f"\n=== {text}", flush=True)
    step(f"Version {a.version}")
    number(a.version)
    ready(a.version, a.built)
    VERSION.write_text(json.dumps({"version": a.version, "notes": a.notes}) + "\n", encoding="utf8", newline="\n")

    with tempfile.TemporaryDirectory(dir=TOP / "build") as tmp:
        tmp = Path(tmp)
        step("Launcher")
        launcher = tmp / "wiisports-launcher.nro"
        run(TOP / "source/build_nx.py", "launcher", TOP / "launcher/assets", launcher)
        if not a.built:
            for game, (key, _) in GAMES.items():
                step(f"{game} (this takes a while)")
                run(TOP / "source/build_nx.py", key)
        same_build()
        step("What the page builds with")
        run(TOP / "web/make_kit.py", TOP, tmp / "kits")
        step("Patches")
        # The version is not out yet (checked above), so its copy from an earlier try may be replaced.
        run(HERE / "make_update.py", launcher, "--replace", *["--rebuild"] * a.rebuild)
        step("The page's engine")
        old = tmp / "engine"  # the compilers and the translator stay the same files
        shutil.copytree(ENGINE, old)
        run(TOP / "web/make_engine.py", tmp / "kits", old, old / "translator", launcher)

    step(f"Ready after {(time.time() - started) / 60:.0f} minutes. Nothing is public yet")
    if other := [line for line in (git("status", "--porcelain") or "").splitlines() if "docs/install/" not in line]:
        print("Not committed, and not part of the commands below:\n  " + "\n  ".join(other[:12]))
    print(f"Try the new version on a Switch, then:\n\n  git add -A docs/install\n  git commit -m \"Version {a.version}\"\n  git push\n\n"
          "Keep out/releases: the next patches are made from it. Never publish it, it holds the games.")


if __name__ == "__main__":
    try:
        main()
    except Stop as e:
        sys.exit(f"\nStopped: {e}")
