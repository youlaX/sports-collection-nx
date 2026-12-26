#!/usr/bin/env python3
"""Draw the launcher's screens and play its tune on a PC, with the same C code as on the console.

    preview.py <folder with clang and lld> <assets.bin> <output folder>

Needs no C library: ui.c and music.c use none. Writes screen-*.png and tune.wav.
"""
import ctypes as C
import struct
import subprocess
import sys
import wave
import zlib
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"
W, H = 1280, 720
SHIM = """
#include <stddef.h>
int _fltused = 1;
void* memset(void* d, int c, size_t n) { volatile unsigned char* p = d; while (n--) *p++ = (unsigned char)c; return d; }
void* memcpy(void* d, const void* s, size_t n) { volatile unsigned char* p = d; const unsigned char* q = s; while (n--) *p++ = *q++; return d; }
float sqrtf(float v) { __asm__("sqrtss %0, %0" : "+x"(v)); return v; }
int __stdcall DllMainCRTStartup(void* a, unsigned b, void* c) { return 1; }
"""


class Image(C.Structure):
    _fields_ = [("w", C.c_int), ("h", C.c_int), ("px", C.c_void_p)]


class Font(C.Structure):
    _fields_ = [("height", C.c_int), ("glyphs", C.c_void_p), ("alpha", C.c_void_p)]


class Assets(C.Structure):
    _fields_ = [("background", Image), ("card", Image * 2), ("title", Font), ("label", Font), ("small", Font)]


class State(C.Structure):
    _fields_ = [("selected", C.c_int), ("lift", C.c_float * 2), ("fade", C.c_float), ("time", C.c_float),
                ("installed", C.c_int * 2), ("musicOn", C.c_int), ("canUpdate", C.c_int), ("battery", C.c_int), ("charging", C.c_int),
                ("message", C.c_char_p)]


def png(path, rgba):
    rows = b"".join(b"\0" + rgba[y * W * 4:(y + 1) * W * 4] for y in range(H))
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, 6, 0, 0, 0)) +
                     chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b""))


def main():
    tools, assets, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    out.mkdir(parents=True, exist_ok=True)
    (out / "shim.c").write_text(SHIM)
    objects = []
    for src in (SRC / "ui.c", SRC / "music.c", out / "shim.c"):
        obj = out / (src.stem + ".o")
        subprocess.run([str(tools / "clang.exe"), "--target=x86_64-w64-windows-gnu", "-O2", "-Wall", "-ffreestanding",
                        "-mno-stack-arg-probe", "-c", str(src), "-o", str(obj)], check=True)
        objects.append(str(obj))
    dll = out / "preview.dll"
    subprocess.run([str(tools / "ld.lld.exe"), "-m", "i386pep", "--shared", "--export-all-symbols", "-e", "DllMainCRTStartup",
                    "-o", str(dll), *objects], check=True)
    lib = C.CDLL(str(dll.resolve()))
    data = assets.read_bytes()
    buffer = C.create_string_buffer(data, len(data))
    a = Assets()
    if not lib.ui_load(C.byref(a), buffer, len(data)):
        sys.exit("assets.bin was refused")
    refused = sum(not lib.ui_load(C.byref(Assets()), buffer, n) for n in (0, 4, 1000, 4 << 20, len(data) - 1))
    print("cut files refused:", refused, "of 5")
    fb = (C.c_uint32 * (W * H))()
    for name, s in {
        "1": State(0, (1, 0), 1, 0.5, (1, 1), 1, 0, 82, 1, None),
        "2": State(1, (0, 1), 1, 1.0, (1, 1), 0, 0, 12, 0, None),
        "missing": State(1, (0, 1), 1, 1.0, (1, 0), 1, 0, 100, 0, b"Copy wiisportsresort.nro to the switch folder of the SD card"),
        "update": State(0, (1, 0), 1, 1.0, (1, 1), 1, 1, 82, 0, b"Version 1.2.0 is out. Press X to update"),
        "working": State(0, (1, 0), 1, 1.0, (1, 1), 1, 0, 82, 0, b"Updating Wii Sports Resort... 100%   B: stop"),
        "other": State(0, (1, 0), 1, 1.0, (1, 1), 1, 0, 82, 0, b"The SD card could not be written. Is it full? Nothing was changed"),
        "album": State(0, (0.4, 0.6), 1, 1.0, (1, 1), 1, 0, -1, 0, b"Open the homebrew menu by holding R while starting any game, not from the Album"),
    }.items():
        lib.ui_draw(fb, C.byref(a), C.byref(s))
        png(out / f"screen-{name}.png", bytes(fb))
    print("hits:", [lib.ui_hit(x, y) for x, y in ((0, 0), (300, 300), (900, 300), (640, 300))])

    music = C.create_string_buffer(1 << 20)
    lib.music_start(music)
    seconds = 88  # twice through
    pcm = (C.c_int16 * (48000 * 2 * seconds))()
    lib.music_render(music, pcm, 48000 * seconds)
    top = max(max(pcm), -min(pcm))
    print("tune: peak", top, "clipped samples", sum(1 for v in pcm if abs(v) >= 32000))
    with wave.open(str(out / "tune.wav"), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(48000)
        w.writeframes(bytes(pcm))


main()
