// The launcher's update code on a PC. "SD card" and "page" are folders; the last argument asks for trouble.
//   host <card>/ <page>/ [none|cut:<n>|flip:<n>|stop:<percent call>|missing:<n>]
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "../../launcher/src/updater.h"

static const char* s_page;
static char s_trouble[16];
static int s_n, s_fetches, s_steps;

static uint8_t* fetch(void* user, const char* path, size_t limit, size_t* size, long* status) {
  (void)user;
  char name[512];
  snprintf(name, sizeof(name), "%s%s", s_page, path);
  const int mine = ++s_fetches == s_n;
  FILE* f = mine && !strcmp(s_trouble, "missing") ? NULL : fopen(name, "rb");
  *status = f ? 200 : 404;
  if (!f) return NULL;
  uint8_t* p = malloc(limit);
  *size = fread(p, 1, limit, f);
  const int more = fgetc(f) != EOF;
  fclose(f);
  if (more) { free(p); return NULL; }
  if (mine && !strcmp(s_trouble, "cut")) *size /= 2;
  if (mine && !strcmp(s_trouble, "flip")) p[*size / 2] ^= 4;
  return p;
}

static int progress(void* user, const char* what, int percent) {
  (void)user, (void)what, (void)percent;
  return !(++s_steps == s_n && !strcmp(s_trouble, "stop"));
}

int main(int argc, char** argv) {
  if (argc < 3) return 2;
  s_page = argv[2];
  if (argc > 3) sscanf(argv[3], "%15[a-z]:%d", s_trouble, &s_n);
  const Updater u = {argv[1], fetch, progress, NULL};
  static UpdatePlan plan;
  update_recover(argv[1]);
  char name[512], text[1024];
  snprintf(name, sizeof(name), "%sswitch/wiisports-launcher/version.json", argv[1]);
  FILE* f = fopen(name, "rb");
  if (!f) return puts("no version"), 1;
  text[fread(text, 1, sizeof(text) - 1, f)] = 0;
  fclose(f);
  if (!update_version(text, plan.from)) return puts("bad version"), 1;
  size_t size;
  long status;
  uint8_t* body = fetch(NULL, "version.json", sizeof(plan.json) - 1, &size, &status);
  if (!body) return puts("offline"), 0;
  memcpy(plan.json, body, size);
  free(body);
  if (!update_version(plan.json, plan.to) || !update_newer(plan.to, plan.from)) return puts("up to date"), 0;
  if (!update_plan(&u, &plan)) return puts("rebuild"), 0;
  const char* problem = update_install(&u, &plan);
  printf("%s (steps %d)\n", problem ? problem : "updated", s_steps);
  return 0;
}
