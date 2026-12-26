#pragma once
#include <stddef.h>
#include <stdint.h>

typedef enum {
  kPatchOk,
  kPatchAlready,  // the file is the new version already
  kPatchOther,    // the file is not the version the patch was made from
  kPatchBad,      // the patch itself is damaged
  kPatchMemory,
  kPatchRead,
  kPatchWrite,
  kPatchStopped,
} PatchResult;

// Writes `out`, the new version of the NRO `in`. `in` is only read. `progress` gets 0..100; the work stops when it returns 0.
PatchResult patch_apply(const char* in, const char* out, const uint8_t* patch, size_t size, int (*progress)(void* user, int percent), void* user);
