#pragma once
#include <stddef.h>
#include <stdint.h>

// The whole update, apart from the network and the thread (update.c), so that it also runs on a PC (tests/).
typedef struct {
  const char* card;  // the SD card's root with a slash at the end
  // Reads page/<path> into memory of its own, at most `limit` bytes. NULL when it is not there; `status` gets the HTTP status or 0.
  uint8_t* (*fetch)(void* user, const char* path, size_t limit, size_t* size, long* status);
  int (*progress)(void* user, const char* what, int percent);  // 0 to stop
  void* user;
} Updater;

typedef struct {
  char target[96], from[128], sha[65];
  size_t size;
  int file;     // 0: a patch for `target`, 1: the whole file
  int ready;    // <target>.new waits
  int swapped;  // and is in place
} UpdateItem;

enum { kUpdateItems = 24 };

typedef struct {
  char from[32], to[32], json[1024];  // json: the page's version.json, kept on the card at the end
  UpdateItem item[kUpdateItems];
  int count;
} UpdatePlan;

int update_version(const char* json, char out[32]);                  // "version" as three numbers; 0 when there is none
int update_newer(const char* a, const char* b);                      // 1 when a is newer than b
void update_recover(const char* card);                               // at every start: a swap the console lost power in
int update_plan(const Updater* u, UpdatePlan* plan);                 // from, to and json are set. 0: no patch for this version
const char* update_install(const Updater* u, UpdatePlan* plan);      // NULL when all is in place, else what to tell the player
