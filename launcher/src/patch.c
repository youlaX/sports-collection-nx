// The new version of a game out of the player's own one and a small patch (updates/patchfile.py makes it and explains it).
// The player's icon stays, and so do the launcher's pictures. Before anything is written the file must have the SHA-256
// of the version the patch was made from, and what was written is read back at the end.
#include "patch.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <zlib.h>
#ifdef __SWITCH__
#include <switch.h>
#else
void sha256CalculateHash(void* dst, const void* src, size_t size);  // tests/sha256.c
#endif

enum { kKeepRomfs = 1, kHead = 168, kLimit = 256 << 20 };

typedef struct {
  uint32_t flags, oldCode, oldNacp, oldRomfs, newCode, newNacp, newRomfs, idAt, idSize;
  uint8_t oldSha[32], newSha[32], id[32];
  uint32_t ops, changes, fresh, packed[4];
} Head;

static uint32_t get32(const uint8_t* p) { return (uint32_t)p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24; }
static uint64_t get64(const uint8_t* p) { return get32(p) | (uint64_t)get32(p + 4) << 32; }
static void put32(uint8_t* p, uint32_t v) { for (int i = 0; i < 4; i++) p[i] = (uint8_t)(v >> (8 * i)); }
static void put64(uint8_t* p, uint64_t v) { put32(p, (uint32_t)v); put32(p + 4, (uint32_t)(v >> 32)); }
static size_t up4(size_t n) { return (n + 3) & ~(size_t)3; }

static int head_read(Head* h, const uint8_t* p, size_t size) {
  if (size < kHead || memcmp(p, "SPNXPAT1", 8)) return 0;
  uint32_t* const first[] = {&h->flags, &h->oldCode, &h->oldNacp, &h->oldRomfs, &h->newCode, &h->newNacp, &h->newRomfs, &h->idAt, &h->idSize};
  for (int i = 0; i < 9; i++) *first[i] = get32(p + 8 + i * 4);
  memcpy(h->oldSha, p + 44, 32);
  memcpy(h->newSha, p + 76, 32);
  memcpy(h->id, p + 108, 32);
  h->ops = get32(p + 140);
  h->changes = get32(p + 144);
  h->fresh = get32(p + 148);
  uint64_t total = kHead;
  for (int i = 0; i < 4; i++) total += h->packed[i] = get32(p + 152 + i * 4);
  const uint32_t sizes[] = {h->oldCode, h->oldNacp, h->oldRomfs, h->newCode, h->newNacp, h->newRomfs, h->fresh};
  for (int i = 0; i < 7; i++) if (sizes[i] > kLimit) return 0;
  if (h->ops > kLimit / 12 || h->changes > kLimit / 4 || h->newCode < 0x80 || h->idSize > 32) return 0;
  if (h->idAt && (h->idAt < 0x60 || (uint64_t)h->idAt + h->idSize > h->newCode)) return 0;
  return total == size;
}

typedef struct {
  uint8_t* file;
  size_t size, code;
  const uint8_t *icon, *nacp, *romfs;
  size_t iconSize, nacpSize, romfsSize;
} Nro;

static int nro_open(Nro* n) {
  const uint8_t* f = n->file;
  if (n->size < 0x80 || memcmp(f + 0x10, "NRO0", 4)) return 0;
  n->code = get32(f + 0x18);
  if (n->code < 0x80 || n->code + 0x38 > n->size || memcmp(f + n->code, "ASET", 4)) return 0;
  const uint8_t** const at[] = {&n->icon, &n->nacp, &n->romfs};
  size_t* const len[] = {&n->iconSize, &n->nacpSize, &n->romfsSize};
  for (int i = 0; i < 3; i++) {
    const uint64_t a = get64(f + n->code + 8 + i * 16), l = get64(f + n->code + 16 + i * 16), room = n->size - n->code;
    if (a > room || l > room - a) return 0;
    *at[i] = f + n->code + a;
    *len[i] = (size_t)l;
  }
  return 1;
}

// The bytes that are the same for every player: no icon, and the build ID blanked in both places.
static uint8_t* common_part(const Nro* n, int keepRomfs, size_t* size) {
  const size_t romfs = keepRomfs ? 0 : n->romfsSize;
  *size = n->code + n->nacpSize + romfs;
  uint8_t* p = malloc(up4(*size) + 4);
  if (!p) return NULL;
  memcpy(p, n->file, n->code);
  memcpy(p + n->code, n->nacp, n->nacpSize);
  if (romfs) memcpy(p + n->code + n->nacpSize, n->romfs, romfs);
  memset(p + *size, 0, up4(*size) + 4 - *size);
  uint8_t id[32];
  memcpy(id, p + 0x40, 32);
  size_t len = 32;
  while (len && !id[len - 1]) len--;
  if (len) {
    for (size_t i = 0x60; i + len <= n->code; i++) {
      const uint8_t* q = memchr(p + i, id[0], n->code - len + 1 - i);
      if (!q) break;
      i = (size_t)(q - p);
      if (!memcmp(q, id, len)) {
        memset(p + i, 0, len);
        break;
      }
    }
  }
  memset(p + 0x40, 0, 32);
  return p;
}

static uint8_t* unpacked(const uint8_t* p, uint32_t packed, size_t size) {
  uint8_t* out = malloc(size + 4);
  if (!out) return NULL;
  uLongf got = (uLongf)size;
  if (uncompress(out, &got, p, packed) == Z_OK && got == size) return out;
  free(out);
  return NULL;
}

// The numbers are kept as four planes, one for each byte.
static uint32_t plane(const uint8_t* p, size_t count, size_t i) {
  return (uint32_t)p[i] | (uint32_t)p[count + i] << 8 | (uint32_t)p[count * 2 + i] << 16 | (uint32_t)p[count * 3 + i] << 24;
}

static int build(const Head* h, const uint8_t* patch, const uint8_t* old, size_t oldSize, uint8_t* now, size_t nowSize) {
  uint8_t* s[4] = {0};
  const size_t raw[4] = {(size_t)h->ops * 12, (size_t)h->changes * 4, (size_t)h->changes * 4, h->fresh};
  const uint8_t* p = patch + kHead;
  int ok = 1;
  for (int i = 0; i < 4 && ok; i++) {
    ok = (s[i] = unpacked(p, h->packed[i], raw[i])) != NULL;
    p += h->packed[i];
  }
  const size_t oldRoom = up4(oldSize), nowRoom = up4(nowSize);
  size_t at = 0, fresh = 0, change = 0, word = 0;  // word: copied words so far, what the changes are counted in
  size_t next = ok && h->changes ? plane(s[1], h->changes, 0) : (size_t)-1;
  for (uint32_t i = 0; ok && i < h->ops; i++) {
    const size_t from = (size_t)get32(s[0] + i * 12) * 4, same = get32(s[0] + i * 12 + 4), add = (size_t)get32(s[0] + i * 12 + 8) * 4;
    if (from > oldRoom || same * 4 > oldRoom - from || same * 4 > nowRoom - at || add > nowRoom - at - same * 4 || add > h->fresh - fresh) {
      ok = 0;
      break;
    }
    memcpy(now + at, old + from, same * 4);
    while (next < word + same) {
      uint8_t* q = now + at + (next - word) * 4;
      put32(q, get32(q) + plane(s[2], h->changes, change));
      change++;
      next = change < h->changes ? next + 1 + plane(s[1], h->changes, change) : (size_t)-1;
    }
    word += same;
    at += same * 4;
    memcpy(now + at, s[3] + fresh, add);
    fresh += add;
    at += add;
  }
  ok = ok && at == nowRoom && fresh == h->fresh && change == h->changes;
  for (int i = 0; i < 4; i++) free(s[i]);
  return ok;
}

typedef struct {
  const void* data;
  size_t size;
} Block;

PatchResult patch_apply(const char* in, const char* out, const uint8_t* patch, size_t size, int (*progress)(void*, int), void* user) {
  Head h;
  if (!head_read(&h, patch, size)) return kPatchBad;
  const int keep = (h.flags & kKeepRomfs) != 0;
  Nro n = {0};
  uint8_t *old = NULL, *now = NULL, *check = NULL;
  FILE* f = fopen(in, "rb");
  PatchResult r = kPatchRead;
  if (!f) return r;
  fseek(f, 0, SEEK_END);
  const long length = ftell(f);
  fseek(f, 0, SEEK_SET);
  if (length <= 0 || length > kLimit) goto done;
  n.size = (size_t)length;
  if (!(n.file = malloc(n.size))) { r = kPatchMemory; goto done; }
  enum { kStep = 1 << 20 };
  for (size_t at = 0; at < n.size;) {
    const size_t want = n.size - at < kStep ? n.size - at : kStep;
    if (fread(n.file + at, 1, want, f) != want) goto done;
    at += want;
    if (!progress(user, (int)(at * 35 / n.size))) { r = kPatchStopped; goto done; }
  }
  fclose(f);
  f = NULL;
  r = kPatchOther;
  if (!nro_open(&n)) goto done;
  size_t oldSize = 0;
  if (!(old = common_part(&n, keep, &oldSize))) { r = kPatchMemory; goto done; }
  uint8_t sha[32];
  sha256CalculateHash(sha, old, oldSize);
  if (!memcmp(sha, h.newSha, 32)) { r = kPatchAlready; goto done; }
  if (memcmp(sha, h.oldSha, 32) || oldSize != (size_t)h.oldCode + h.oldNacp + h.oldRomfs) goto done;
  if (!progress(user, 40)) { r = kPatchStopped; goto done; }

  const size_t nowSize = (size_t)h.newCode + h.newNacp + h.newRomfs;
  if (!(now = malloc(up4(nowSize) + 4))) { r = kPatchMemory; goto done; }
  r = kPatchBad;
  if (!build(&h, patch, old, oldSize, now, nowSize)) goto done;
  free(old);
  old = NULL;
  sha256CalculateHash(sha, now, nowSize);
  if (memcmp(sha, h.newSha, 32)) goto done;
  memcpy(now + 0x40, h.id, 32);
  if (h.idAt) memcpy(now + h.idAt, h.id, h.idSize);
  if (!progress(user, 50)) { r = kPatchStopped; goto done; }

  uint8_t assets[0x38];
  memcpy(assets, n.file + n.code, 8);
  const Block blocks[] = {{now, h.newCode}, {assets, sizeof(assets)}, {n.icon, n.iconSize}, {now + h.newCode, h.newNacp},
                          {keep ? n.romfs : now + h.newCode + h.newNacp, keep ? n.romfsSize : h.newRomfs}};
  size_t total = 0;
  for (int i = 0; i < 5; i++) {
    if (i >= 2) {
      put64(assets + 8 + (i - 2) * 16, total - h.newCode);
      put64(assets + 16 + (i - 2) * 16, blocks[i].size);
    }
    total += blocks[i].size;
  }
  if (!(check = malloc(kStep))) { r = kPatchMemory; goto done; }
  for (int pass = 0; pass < 2; pass++) {  // written, then read back
    r = kPatchWrite;
    if (!(f = fopen(out, pass ? "rb" : "wb"))) goto done;
    size_t did = 0;
    for (int i = 0; i < 5; i++) {
      for (size_t at = 0; at < blocks[i].size;) {
        const size_t want = blocks[i].size - at < kStep ? blocks[i].size - at : kStep;
        const uint8_t* p = (const uint8_t*)blocks[i].data + at;
        if (pass ? fread(check, 1, want, f) != want || memcmp(check, p, want) : fwrite(p, 1, want, f) != want) goto done;
        at += want;
        did += want;
        if (!progress(user, 50 + pass * 30 + (int)(did * (pass ? 20 : 30) / total))) { r = kPatchStopped; goto done; }
      }
    }
    if (pass && fgetc(f) != EOF) goto done;
    const int closed = fclose(f);
    f = NULL;
    if (closed) goto done;
  }
  r = kPatchOk;
done:
  if (f) fclose(f);
  free(check);
  free(now);
  free(old);
  free(n.file);
  if (r != kPatchOk) remove(out);
  return r;
}
