# Shaders and pipelines recorded on a console

Shipped in the NRO's RomFS by `source/build_nx.py` (`deko_seeds`), so they are ready from the first start.

- `dksh_extra.bin`: a console's `Cache/deko/dksh_local.bin`, the shaders it compiled itself. It is merged into the
  toolkit's `initial_dksh_cache.bin` with `deko-training.py pack-dksh`. Without it a sport's first visit compiles about a
  second per shader on the console, and draws whose shader is not ready are skipped.
- `initial_pipeline_cache.db` and `.id`: `deko-training.py pack-pipelines` of the same console's
  `Cache/pipeline_cache_deko.db`. Aurora merges it once per id and prewarms the pipelines at boot.

Both are the renderer's own shaders and pipeline states: no game code or data. To add more, play every sport on a
console, copy those two files from the game's `Cache` folder, and pack them again (the old file goes in first).

Recorded 2026-12-15 on an original Switch, from playing both games.
