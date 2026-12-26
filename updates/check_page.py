#!/usr/bin/env python3
"""For whoever publishes a version: does the page build the same files as this PC? Only then do later patches fit.

    check_page.py <the switch folder the page made>

Compares it with the version kept last in out/releases. The covers and the linker's build ID may differ, nothing else.
"""
import json
import sys
from pathlib import Path

import patchfile

TOP = Path(__file__).resolve().parent.parent


def main():
    folder = Path(sys.argv[1])
    version = json.loads((TOP / "docs/install/version.json").read_text(encoding="utf8"))["version"]
    bad = 0
    for name in ("wiisports", "wiisportsresort", "wiisports-launcher"):
        launcher = name == "wiisports-launcher"
        page, kept = (patchfile.Nro(p.read_bytes(), launcher).same for p in (folder / f"{name}.nro", TOP / f"out/releases/{version}/{name}.nro"))
        bad += page != kept
        print(f"{name}: {'the same' if page == kept else 'DIFFERENT'}")
    print("Later versions can update this one." if not bad else f"Do not publish {version}: players could not update from it. Were the "
          "engine and out/releases made by the same run of release.py?")
    return bad


if __name__ == "__main__":
    sys.exit(__doc__ if len(sys.argv) != 2 else main())
