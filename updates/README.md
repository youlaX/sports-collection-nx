# Updates without building again

The games are made from each player's own disc, so they can never be offered for download. A patch can: it lists which parts
of the player's own NRO stay, and carries only what the port itself added. Between two versions it is 1 to 1.5 MB for each game.
The launcher downloads it, makes the new NRO out of the old one, checks it, and only then swaps the files.

## Putting out a version

On a PC where `web/build_pc.py` has worked once, with numpy (`py -m pip install numpy`):

```
py updates/release.py 1.2.1 "What is new, in one line"
```

It raises `docs/install/version.json`, builds the launcher and both games, remakes the page's engine from those same builds, and
makes the patches. Nothing is public until you push: it ends with the three git commands for that. If it stops, solve what it
says and run it again; `--built` skips building the games when that part was already done.

Before you push:

1. Try the version on a Switch.
2. When the runtime, renderer or compile options changed, also build once with the page from this folder
   (`py -m http.server -d docs`, then `http://localhost:8000/install/`) and run `py updates/check_page.py <its switch folder>`.
   Patches start from the files the page makes, so those must be the same as this PC's.

A copy of each version stays in `out/releases/<version>/`. **Do not delete that folder, and never publish it**: the next patches
are made from it, and it holds game code. Git ignores it. Without the copy of a version, players who have it must build
again on the page. So put out every version from the same PC. The five versions before the new one can update.

The first version with this updater has no patches: players build it on the page one last time.

## When players have to build again anyway

- The translator or its settings changed, so the game's own code came out differently. The patches are refused then.
  Run `release.py` again with `--built --rebuild`: no patches, and the launcher tells players to build again.
- Their NRO is not the one the page made for their version, for example a test build.
- The launcher's pictures changed size: its patch keeps the player's own.

A changed `perf.cfg` or other settings file does not reach players who update. It holds their settings, so a new default
belongs in the code. New files in `source/sd` do reach them.

## What the script checks

- Every translated function (`func_XXXXXXXX`) must be the player's own one, with nothing but addresses changed.
- No stretch of the new build that the patch adds to may match either game's program from the disc.

It stops and writes nothing if one of them fails.

## On the console

`launcher/src/updater.c` does the update, `patch.c` applies one patch, and `update.c` has the network and the thread. Every
download has its size and SHA-256 in the list. The old files stay as `.bak` until the next update. If the console loses power
during the swap, the launcher puts them back at its next start.

`tests/run.py` runs the same C code on a PC with real builds: the update itself, broken downloads, stopping at any moment, another
build of a game, damaged patches, and a patch maker that is offered game code.
