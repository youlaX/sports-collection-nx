# What is behind the online installer

The page in `docs/install` does in a browser what `web/build_pc.py` does on a PC:

1. `lib/disc.js` reads the player's disc image. `lib/build.js` checks both executables against a SHA-256 and changes the few
   instructions the port replaces.
2. `engine/translator` is WiiCompiled's translator, compiled to WebAssembly. It turns the executable into C++.
3. `engine/clang` and `engine/lld` are the compiler and linker, also WebAssembly. Each file is compiled in its own worker.
4. `lib/nro.js` makes the NRO. The finished folder is written straight to where the player wants it, or into one `.zip`.

Code that is not from the games is compiled beforehand and comes with the page as `engine/*.kit` and `engine/shared.bin`.
Nothing made from a game may be in them. `make_kit.py` leaves such files out by name, then searches the result for pieces of
the executable, and stops if it finds one.

## Versions

`docs/install/version.json` is the collection's version. The installer copies it next to the launcher, and the launcher
compares it with the page's own copy at every start (`launcher/src/update.c`): when the page has a newer one, it says
so. If there is a patch for the installed version, the launcher offers to install it; otherwise the games have to be built again.
`updates/release.py` puts out a version in one go, engine and patches included: see `updates/README.md`.

## Remaking `docs/install/engine`

You need a work tree that has built both games: run `python web/build_pc.py <disc image> <folder>` once. Then:

```
python web/make_kit.py . <kits>
python web/make_engine.py <kits> <LLVM build>/bin <translator>/wwwroot/_framework <launcher with the project's drawings>
```

`updates/release.py` does both of these with the compilers that are already in `docs/install/engine`. Remake the kits after every change to the runtime or renderer. The compiler and translator only change when their own
sources do.

### The compiler and linker

LLVM 19.1.7, the version the PC build uses, built with Emscripten 7.0.5. First `llvm-tblgen` and `clang-tblgen` for your own
PC, then:

```
emcmake cmake -G Ninja -S llvm -B wasm -DCMAKE_BUILD_TYPE=Release "-DLLVM_ENABLE_PROJECTS=clang;lld"
  -DLLVM_TARGETS_TO_BUILD=AArch64 -DLLVM_DEFAULT_TARGET_TRIPLE=aarch64-none-elf -DLLVM_HOST_TRIPLE=wasm32-unknown-emscripten
  -DLLVM_ENABLE_THREADS=OFF -DLLVM_ENABLE_PIC=OFF -DLLVM_BUILD_TOOLS=OFF -DLLVM_INCLUDE_TESTS=OFF
  -DLLVM_INCLUDE_BENCHMARKS=OFF -DLLVM_INCLUDE_EXAMPLES=OFF -DCLANG_ENABLE_ARCMT=OFF -DCLANG_ENABLE_STATIC_ANALYZER=OFF
  -DLLVM_ENABLE_ZLIB=OFF -DLLVM_ENABLE_ZSTD=OFF -DLLVM_ENABLE_LIBXML2=OFF -DLLVM_ENABLE_CRASH_OVERRIDES=OFF
  -DLLVM_ENABLE_BACKTRACES=OFF -DLLVM_TABLEGEN=<host>/llvm-tblgen -DCLANG_TABLEGEN=<host>/clang-tblgen
  "-DCMAKE_EXE_LINKER_FLAGS=-sALLOW_MEMORY_GROWTH=1 -sINITIAL_MEMORY=64MB -sMAXIMUM_MEMORY=4GB -sSTACK_SIZE=8MB
     -sMODULARIZE=1 -sEXPORT_ES6=1 -sENVIRONMENT=web,worker,node -sEXIT_RUNTIME=0 -sINVOKE_RUN=0
     -sEXPORTED_RUNTIME_METHODS=FS,callMain -sFORCE_FILESYSTEM=1"
ninja -C wasm clang lld
```

Its machine code was compared with the PC compiler's on three large files of Resort: all 1717 code sections were the same.

### The translator

`prepare_translator.py` copies the translator's sources out of the work tree and makes the changes the browser needs.
Then, with the .NET 9 SDK and its `wasm-tools` workload:

```
python web/prepare_translator.py . <folder>
dotnet publish <folder>/translator.csproj -c Release -o <translator>
```

Two things cost time here. .NET cannot pass anything to JavaScript once its memory is over 2 GB, and Resort needs more, so
the whole translation is one call and the files go through Emscripten's own disk. And a worker that has `onmessage` set is
taken for one of .NET's own threads: `dotnet.create()` then never returns.

The translator writes Windows line ends, as on a PC: file sizes decide how functions are grouped, so other line ends give
differently arranged code. All its output was compared with the PC build's: every file is the same, apart from the folder names
in `data_sections_init_blobs.S`.

## Checked against the PC build

On 2026-12-13 the page's two games were compared with the PC build from the same sources. Code, read-only data and data are
the same byte for byte, except for the linker's build ID, which is stored twice. The title block and the files are the same
too. For that the kits must keep the PC's compile flags, debug ones included: without `-g` clang arranges some functions
differently. The linker drops the debug data itself. One run took 12 minutes with 6 compilers side by side.

## For another game

Change `GAMES`, `DISC` and `targets()` in `docs/install/lib/build.js`, and the list at the top of `make_kit.py`.
