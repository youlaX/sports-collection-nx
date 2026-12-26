// Brings the installed games and this launcher to the page's version with the patches published next to it:
//   updates/<new version>/<installed version>.txt lists them, and each line has the size and SHA-256 to expect.
// Everything is made and checked first, as <file>.new. Only then the files change places, the old ones staying as
// <file>.bak until the next update, and version.json is written last. Whatever fails before that changes nothing.
#include "updater.h"

#include <ctype.h>
#include <dirent.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

#include "patch.h"
#ifdef __SWITCH__
#include <switch.h>
#else
void sha256CalculateHash(void* dst, const void* src, size_t size);
#endif

#define VERSION_FILE "switch/wiisports-launcher/version.json"
enum { kPathRoom = 320, kFetchLimit = 64 << 20 };

// The files a patch may replace. Each game may also be in a folder of its own, as in main.c.
static const char* const kNros[][2] = {
    {"switch/wiisports.nro", "switch/wiisports/wiisports.nro"},
    {"switch/wiisportsresort.nro", "switch/wiisportsresort/wiisportsresort.nro"},
    {"switch/wiisports-launcher.nro", NULL},
};
enum { kNroCount = sizeof(kNros) / sizeof(kNros[0]) };

static int there(const char* path) {
  struct stat st;
  return stat(path, &st) == 0;
}

static void join(char* out, const char* card, const char* name, const char* end) { snprintf(out, kPathRoom, "%s%s%s", card, name, end); }

int update_version(const char* json, char out[32]) {
  const char* p = strstr(json, "\"version\"");
  if (!p || !(p = strchr(p + 9, ':')) || !(p = strchr(p, '"'))) return 0;
  unsigned a, b, c;
  int end = 0;
  if (sscanf(p + 1, "%5u.%5u.%5u%n", &a, &b, &c, &end) != 3 || p[1 + end] != '"') return 0;
  snprintf(out, 32, "%u.%u.%u", a, b, c);  // only digits and dots: it becomes a part of an address
  return 1;
}

int update_newer(const char* a, const char* b) {
  unsigned x[3] = {0}, y[3] = {0};
  sscanf(a, "%u.%u.%u", &x[0], &x[1], &x[2]);
  sscanf(b, "%u.%u.%u", &y[0], &y[1], &y[2]);
  for (int i = 0; i < 3; i++)
    if (x[i] != y[i]) return x[i] > y[i];
  return 0;
}

void update_recover(const char* card) {
  char path[kPathRoom], bak[kPathRoom], fresh[kPathRoom];
  for (int i = 0; i < kNroCount; i++) {
    for (int k = 0; k < 2 && kNros[i][k]; k++) {
      join(path, card, kNros[i][k], "");
      join(bak, card, kNros[i][k], ".bak");
      join(fresh, card, kNros[i][k], ".new");
      if (!there(path) && there(bak)) rename(bak, path);
      remove(fresh);
    }
  }
  join(path, card, VERSION_FILE, "");
  join(bak, card, VERSION_FILE, ".bak");
  if (!there(path) && there(bak)) rename(bak, path);
  static const char* const folders[] = {"switch/wiisports", "switch/wiisportsresort"};  // whole files an update brought
  for (int i = 0; i < 2; i++) {
    join(path, card, folders[i], "");
    DIR* d = opendir(path);
    if (!d) continue;
    for (struct dirent* e; (e = readdir(d));) {
      const size_t n = strlen(e->d_name);
      if (n < 5 || n > 120 || strcmp(e->d_name + n - 4, ".bak")) continue;
      snprintf(bak, sizeof(bak), "%s%s/%s", card, folders[i], e->d_name);
      snprintf(path, sizeof(path), "%.*s", (int)strlen(bak) - 4, bak);
      if (!there(path)) rename(bak, path);
    }
    closedir(d);
  }
}

static int plain_path(const char* p) {  // letters, digits and . - _ / only, nothing that climbs up
  if (*p == '/' || strstr(p, "..") || strstr(p, "//")) return 0;
  for (; *p; p++)
    if (!isalnum((unsigned char)*p) && !strchr(".-_/", *p)) return 0;
  return 1;
}

static int allowed(const UpdateItem* it) {
  if (!plain_path(it->target) || !plain_path(it->from) || strlen(it->sha) != 64 || !it->size || it->size > kFetchLimit) return 0;
  if (it->file) return !strncmp(it->target, "switch/wiisports/", 17) || !strncmp(it->target, "switch/wiisportsresort/", 23);
  for (int i = 0; i < kNroCount; i++)
    if (!strcmp(it->target, kNros[i][0])) return 1;
  return 0;
}

int update_plan(const Updater* u, UpdatePlan* plan) {
  char name[96];
  snprintf(name, sizeof(name), "updates/%s/%s.txt", plan->to, plan->from);
  size_t size = 0;
  long status = 0;
  plan->count = 0;
  char* text = (char*)u->fetch(u->user, name, 16 << 10, &size, &status);
  if (!text) return 0;
  char list[(16 << 10) + 1];
  memcpy(list, text, size);
  list[size] = 0;
  free(text);
  int first = 1, end = 0, ok = 1;
  for (char* line = strtok(list, "\r\n"); line && ok && !end; line = strtok(NULL, "\r\n")) {
    if (first) {
      ok = !strcmp(line, "sports-collection-update 1");
      first = 0;
    } else if (!strcmp(line, "end")) {
      end = 1;
    } else {
      char kind[8] = "";
      unsigned long bytes = 0;
      ok = plan->count < kUpdateItems;
      if (!ok) break;
      UpdateItem* it = &plan->item[plan->count];
      memset(it, 0, sizeof(*it));
      ok = sscanf(line, "%7s %95s %127s %lu %64s", kind, it->target, it->from, &bytes, it->sha) == 5;
      it->size = bytes;
      it->file = !strcmp(kind, "file");
      ok = ok && (it->file || !strcmp(kind, "patch")) && allowed(it);
      plan->count++;
    }
  }
  if (!ok || !end) plan->count = 0;
  return plan->count > 0;
}

static int same_sha(const uint8_t* data, size_t size, const char* expected) {
  uint8_t sha[32];
  char hex[65];
  sha256CalculateHash(sha, data, size);
  for (int i = 0; i < 32; i++) snprintf(hex + i * 2, 3, "%02x", sha[i]);
  return !strcmp(hex, expected);
}

static int write_file(const char* path, const void* data, size_t size) {
  FILE* f = fopen(path, "wb");
  if (!f) return 0;
  const int ok = fwrite(data, 1, size, f) == size;
  const int closed = fclose(f) == 0;
  if (ok && closed) return 1;
  remove(path);
  return 0;
}

typedef struct {
  const Updater* u;
  const char* what;
} Step;

static int step(void* user, int percent) {
  const Step* s = user;
  return s->u->progress(s->u->user, s->what, percent);
}

static const char* item_name(const UpdateItem* it) {
  if (strstr(it->target, "launcher")) return "Updating the launcher";
  return strstr(it->target, "resort") ? "Updating Wii Sports Resort" : "Updating Wii Sports";
}

// Makes <target>.new. NULL when it is made, or when there is nothing to do for this one.
static const char* prepare(const Updater* u, UpdateItem* it) {
  char path[kPathRoom], fresh[kPathRoom];
  join(path, u->card, it->target, "");
  if (!it->file && !there(path)) {  // the game may be in its own folder, or not installed at all
    const char* other = NULL;
    for (int i = 0; i < kNroCount; i++)
      if (!strcmp(it->target, kNros[i][0])) other = kNros[i][1];
    if (!other) return NULL;
    join(path, u->card, other, "");
    if (!there(path)) return NULL;
    snprintf(it->target, sizeof(it->target), "%s", other);
  }
  join(fresh, u->card, it->target, ".new");
  size_t size = 0;
  long status = 0;
  char from[160];
  snprintf(from, sizeof(from), "updates/%s", it->from);
  uint8_t* data = u->fetch(u->user, from, it->size, &size, &status);
  if (!data) return "The update could not be downloaded. Nothing was changed";
  const char* problem = NULL;
  if (size != it->size || !same_sha(data, size, it->sha)) {
    problem = "The download was damaged. Nothing was changed, try again later";
  } else if (it->file) {
    if (write_file(fresh, data, size)) it->ready = 1;
    else problem = "The SD card could not be written. Is it full? Nothing was changed";
  } else {
    Step s = {u, item_name(it)};
    switch (patch_apply(path, fresh, data, size, step, &s)) {
      case kPatchOk: it->ready = 1; break;
      case kPatchAlready: break;
      case kPatchOther: problem = "Your copy is not the one the page made. Build it again there"; break;
      case kPatchBad: problem = "This update does not work. Build it again on the page"; break;
      case kPatchMemory: problem = "Not enough memory. Restart the console and try again"; break;
      case kPatchRead: problem = "The game could not be read from the SD card. Nothing was changed"; break;
      case kPatchWrite: problem = "The SD card could not be written. Is it full? Nothing was changed"; break;
      case kPatchStopped: problem = "Stopped. Nothing was changed"; break;
    }
  }
  free(data);
  return problem;
}

// path -> path.bak, path.new -> path. Puts the old one back if the second step fails.
static int swap_in(const char* card, const char* name) {
  char path[kPathRoom], bak[kPathRoom], fresh[kPathRoom];
  join(path, card, name, "");
  join(bak, card, name, ".bak");
  join(fresh, card, name, ".new");
  remove(bak);
  if (there(path) && rename(path, bak)) return 0;
  if (!rename(fresh, path)) return 1;
  rename(bak, path);
  return 0;
}

static void swap_back(const char* card, const char* name) {
  char path[kPathRoom], bak[kPathRoom];
  join(path, card, name, "");
  join(bak, card, name, ".bak");
  remove(path);  // without a .bak it was not there before either
  rename(bak, path);
}

const char* update_install(const Updater* u, UpdatePlan* plan) {
  char path[kPathRoom];
  const char* problem = NULL;
  for (int i = 0; i < plan->count && !problem; i++) problem = prepare(u, &plan->item[i]);
  if (!problem) {
    join(path, u->card, VERSION_FILE, ".new");
    if (!write_file(path, plan->json, strlen(plan->json))) problem = "The SD card could not be written. Is it full? Nothing was changed";
  }
  if (!problem) {
    int ok = 1;
    for (int i = 0; i < plan->count && ok; i++)
      if (plan->item[i].ready) ok = plan->item[i].swapped = swap_in(u->card, plan->item[i].target);
    ok = ok && swap_in(u->card, VERSION_FILE);
    if (!ok) {
      for (int i = 0; i < plan->count; i++)
        if (plan->item[i].swapped) swap_back(u->card, plan->item[i].target);
      problem = "The files could not be replaced. The old version is back in place";
    }
  }
  for (int i = 0; i < plan->count; i++) {
    join(path, u->card, plan->item[i].target, ".new");
    remove(path);
  }
  join(path, u->card, VERSION_FILE, ".new");
  remove(path);
  return problem;
}
