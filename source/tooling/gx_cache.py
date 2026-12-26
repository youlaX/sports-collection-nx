"""The console's shaders for the generator in shader_edits.py, compiled on the PC (gx_shaders.bin, same format as the
toolkit's seed). shader_edits.py changes the text of every GX shader, so none of the older GX records can match again.

    merge(seed, gx, out)   the seed without those records and without the shaders only they used, plus gx_shaders.bin
    source_id(path)        identifies the generator gx_shaders.bin was made with (gx_shaders.id)"""
import hashlib, struct, zlib
from pathlib import Path


def records(data):
    at = 16
    while at < len(data):
        kind, size, crc = struct.unpack_from("<BII", data, at)
        payload = data[at + 9:at + 9 + size]
        if len(payload) != size or zlib.crc32(payload, zlib.crc32(bytes([kind]))) != crc:
            raise SystemExit("damaged shader cache")
        yield kind, payload, data[at:at + 9 + size]
        at += 9 + size


def merge(seed, gx, out):
    seed, gx = Path(seed).read_bytes(), Path(gx).read_bytes()
    if seed[:16] != gx[:16]:
        raise SystemExit("gx_shaders.bin was made for another shader compiler")
    dead, live, keep, fresh = set(), set(), [], set()
    for kind, p, raw in records(seed):
        if kind in (3, 4):
            name = p[2:2 + p[1]]
            (dead if name.endswith((b":vs_main", b":fs_main")) else live).add((p[0], p[2 + p[1]:10 + p[1]]))
    for kind, p, raw in records(gx):
        if kind == 1:
            fresh.add((p[0], p[1:9]))
    for kind, p, raw in records(seed):
        if kind == 1:
            key = (p[0], p[1:9])
            if key in fresh or (key in dead and key not in live):
                continue
        elif kind in (3, 4) and p[2:2 + p[1]].endswith((b":vs_main", b":fs_main")):
            continue
        keep.append(raw)
    Path(out).write_bytes(seed[:16] + b"".join(keep) + gx[16:])
    print(f"shader cache: {len(fresh)} GX shaders, {len(keep)} other records, {Path(out).stat().st_size} bytes (was {len(seed)})")


def source_id(path):
    return hashlib.sha256(Path(path).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
