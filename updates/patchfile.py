"""The patch between two builds of one NRO: made here, applied by launcher/src/patch.c.

A game's NRO holds code made from the player's disc, so it can never be offered for download. A patch can: it says which
parts of the player's own NRO stay (moved, with other addresses in them) and carries only what the port itself added.
make_update.py refuses to write one that holds anything of the disc.

What is compared is the NRO without the two things that differ from player to player:
  the icon, which may be cut from the player's own cover picture, and
  the linker's build ID, 32 bytes in the header and once more in the notes.
"""
import hashlib
import struct
import zlib

import numpy as np

MAGIC = b"SPNXPAT1"
KEEP_ROMFS = 1  # the launcher: its files hold the player's own pictures and stay as they are
HEAD = struct.Struct("<8s9I32s32s32s7I")


class Nro:
    def __init__(self, data, keep_romfs=False):
        if data[0x10:0x14] != b"NRO0":
            raise ValueError("not an NRO")
        code = struct.unpack_from("<I", data, 0x18)[0]
        if data[code:code + 4] != b"ASET":
            raise ValueError("no asset section")
        parts = [struct.unpack_from("<QQ", data, code + 8 + i * 16) for i in range(3)]
        self.icon, self.nacp, self.romfs = (data[code + at:code + at + n] for at, n in parts)
        self.id = bytes(data[0x40:0x60])
        body = bytearray(data[:code])
        self.id_at = 0
        if any(self.id):
            key = self.id.rstrip(b"\0")
            found = data.find(key, 0x60, code)
            if found >= 0:
                if data.find(key, found + 1, code) >= 0:
                    raise ValueError("the build ID is there more than twice")
                self.id_at = found
                body[found:found + len(key)] = bytes(len(key))
        self.id_size = len(self.id.rstrip(b"\0"))
        body[0x40:0x60] = bytes(32)
        self.code = code
        self.same = bytes(body) + self.nacp + (b"" if keep_romfs else self.romfs)


def plain(words):
    """AArch64 instructions without the addresses in them: equal for the same code at another place."""
    w = words.copy()
    top = w >> 24
    w[(w & 0x7C000000) == 0x14000000] &= 0xFC000000                       # b, bl
    w[(top & 0x1F) == 0x10] &= 0x9F00001F                                 # adr, adrp
    page = ((w & 0x7F800000) == 0x11000000) | ((w & 0x3B000000) == 0x39000000)  # add, load and store: offset in a page
    w[page] &= ~np.uint32(0x3FFC00)
    return w


def words_of(data):
    return np.frombuffer(data + bytes(-len(data) % 4), "<u4")


def keys(w, n=8):
    h = np.zeros(len(w) - n + 1, "u8")
    with np.errstate(over="ignore"):
        for k in range(n):
            h *= np.uint64(0x9E3779B97F4A7C15)
            h += w[k:len(w) - n + 1 + k]
            h ^= h >> np.uint64(29)
    return h


def extend(same):
    """How far two pieces are worth reading on side by side: as long as matches outweigh the rest."""
    if not len(same):
        return 0
    score = np.cumsum(np.where(same, 1, -1))
    best = int(np.argmax(score))
    return best + 1 if score[best] > 0 else 0


def match(old, new):
    """[(new start, length, old start)] in 4-byte words, in order and without overlap."""
    a, b = plain(old), plain(new)
    ka = keys(a)
    order = np.argsort(ka, kind="stable")
    sorted_keys = ka[order]
    once = np.ones(len(ka), bool)
    equal = sorted_keys[1:] == sorted_keys[:-1]
    once[1:] &= ~equal
    once[:-1] &= ~equal
    at = np.arange(0, len(b) - 7, 2)
    kb = keys(b)[at]
    i = np.minimum(np.searchsorted(sorted_keys, kb), len(ka) - 1)
    hit = (sorted_keys[i] == kb) & once[i]
    at, source = at[hit], order[i[hit]]
    shift = source - at
    cut = np.flatnonzero(np.diff(shift)) + 1
    starts, ends = np.r_[0, cut], np.r_[cut, len(at)]
    out = []
    for s, e in zip(starts.tolist(), ends.tolist()):
        p, q, d = int(at[s]), int(at[e - 1]) + 8, int(shift[s])
        if out and out[-1][2] - out[-1][0] == d:  # goes on after a small change
            gap = b[out[-1][0] + out[-1][1]:p]
            if len(gap) <= 0 or np.count_nonzero(gap == a[p - len(gap) + d:p + d]) * 4 >= len(gap):
                out[-1][1] = max(out[-1][1], q - out[-1][0])
                continue
        if out and p < out[-1][0] + out[-1][1]:
            p = out[-1][0] + out[-1][1]
            if q - p < 8:
                continue
        out.append([p, q - p, p + d])
    # grow the pieces into the gaps between them
    done = []
    for k, (p, n, o) in enumerate(out):
        before = done[-1][0] + done[-1][1] if done else 0
        room = min(p - before, o)
        back = extend((b[p - room:p] == a[o - room:o])[::-1]) if room > 0 else 0
        p, n, o = p - back, n + back, o - back
        limit = min((out[k + 1][0] if k + 1 < len(out) else len(b)) - p - n, len(a) - o - n)
        if limit > 0:
            n += extend(b[p + n:p + n + limit] == a[o + n:o + n + limit])
        done.append([p, n, o])
    return done


def make(old_nro, new_nro, keep_romfs=False):
    """The patch, and what each word of the result is: 0 the player's own, 1 its address changed, 2 new."""
    x, y = Nro(old_nro, keep_romfs), Nro(new_nro, keep_romfs)
    old, new = words_of(x.same), words_of(y.same)
    ops, deltas, fresh = [], [], []
    changed = np.zeros(len(new), "u1")
    end = 0
    pieces = match(old, new) or [[0, 0, 0]]
    if pieces[0][0] > 0:
        pieces.insert(0, [0, 0, 0])
    for k, (p, n, o) in enumerate(pieces):
        stop = pieces[k + 1][0] if k + 1 < len(pieces) else len(new)
        with np.errstate(over="ignore"):
            delta = new[p:p + n] - old[o:o + n]
        changed[p:p + n] = np.where(delta == 0, 0, np.where(plain(new[p:p + n]) == plain(old[o:o + n]), 1, 2))
        changed[p + n:stop] = 2
        deltas.append(delta)
        fresh.append(new[p + n:stop])
        ops.append((o, n, stop - p - n))
    delta = np.concatenate(deltas)
    # Most words stay: only the others are written, each with the number of words since the last one.
    at = np.flatnonzero(delta)
    gaps = np.diff(np.r_[-1, at]) - 1
    streams = [np.array(ops, "<u4").tobytes(), gaps.astype("<u4"), delta[at].astype("<u4"), np.concatenate(fresh).tobytes()]
    for i in (1, 2):  # the four bytes of each number apart: far smaller packed
        streams[i] = np.frombuffer(streams[i].tobytes(), "u1").reshape(-1, 4).T.tobytes()
    packed = [zlib.compress(s, 9) for s in streams]
    head = HEAD.pack(MAGIC, KEEP_ROMFS if keep_romfs else 0, x.code, len(x.nacp), 0 if keep_romfs else len(x.romfs), y.code, len(y.nacp),
                     0 if keep_romfs else len(y.romfs), y.id_at, y.id_size, hashlib.sha256(x.same).digest(), hashlib.sha256(y.same).digest(), y.id,
                     len(ops), len(at), len(streams[3]), *[len(p) for p in packed])
    return head + b"".join(packed), changed, y
