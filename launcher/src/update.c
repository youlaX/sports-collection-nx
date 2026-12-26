// Is a newer version out, and can the games here be brought to it? The installer writes the version it built into
// version.json next to launcher.cfg, and the page publishes the current one. The games are built from each player's own
// disc, so they are never downloaded: a small patch holds only what the port changed (updater.c, patch.c). A version
// without a patch for the one installed has to be built again on the page.
#include "update.h"

#include <curl/curl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <switch.h>

#include "updater.h"

#define PAGE "youlax.github.io/sports-collection-nx/install"
#define CARD "sdmc:/"

typedef enum { kIdle, kRebuild, kOffer, kWorking, kDone, kFailed } State;

static Thread s_thread;
static bool s_started, s_socket;
static volatile bool s_stop, s_cancel;
static volatile State s_state;
static UpdatePlan s_plan;
static Mutex s_lock;
static char s_text[160], s_shown[160];

static void say(State state, const char* format, const char* a, const char* b) {
  mutexLock(&s_lock);
  snprintf(s_text, sizeof(s_text), format, a, b);
  mutexUnlock(&s_lock);
  __atomic_store_n(&s_state, state, __ATOMIC_RELEASE);
}

typedef struct {
  uint8_t* data;
  size_t size, room;
} Buffer;

static size_t sink(char* p, size_t size, size_t count, void* user) {
  Buffer* b = user;
  const size_t n = size * count;
  if (n > b->room - b->size) return 0;  // more than announced: stop
  memcpy(b->data + b->size, p, n);
  b->size += n;
  return n;
}

static int transfer(void* user, curl_off_t total, curl_off_t now, curl_off_t c, curl_off_t d) {
  (void)user, (void)c, (void)d;
  if (s_state == kWorking && total > 0) {
    char percent[8];
    snprintf(percent, sizeof(percent), "%d", (int)(now * 100 / total));
    say(kWorking, "Downloading... %s%%   B: stop%s", percent, "");
  }
  return s_stop || s_cancel;
}

static uint8_t* fetch(void* user, const char* path, size_t limit, size_t* size, long* status) {
  (void)user;
  char url[256];
  snprintf(url, sizeof(url), "https://" PAGE "/%s", path);
  Buffer b = {malloc(limit), 0, limit};
  CURL* curl = b.data ? curl_easy_init() : NULL;
  *status = 0;
  CURLcode rc = CURLE_FAILED_INIT;
  if (curl) {
    curl_easy_setopt(curl, CURLOPT_URL, url);
    curl_easy_setopt(curl, CURLOPT_FOLLOWLOCATION, 1L);
    curl_easy_setopt(curl, CURLOPT_CONNECTTIMEOUT, 8L);
    curl_easy_setopt(curl, CURLOPT_LOW_SPEED_LIMIT, 100L);  // a stalled connection, however large the file is
    curl_easy_setopt(curl, CURLOPT_LOW_SPEED_TIME, 15L);
    curl_easy_setopt(curl, CURLOPT_USERAGENT, "sports-collection-launcher");
    curl_easy_setopt(curl, CURLOPT_WRITEFUNCTION, sink);
    curl_easy_setopt(curl, CURLOPT_WRITEDATA, &b);
    curl_easy_setopt(curl, CURLOPT_NOPROGRESS, 0L);
    curl_easy_setopt(curl, CURLOPT_XFERINFOFUNCTION, transfer);
    rc = curl_easy_perform(curl);
    if (rc == CURLE_OK) curl_easy_getinfo(curl, CURLINFO_RESPONSE_CODE, status);
    curl_easy_cleanup(curl);
  }
  if (rc != CURLE_OK || *status != 200) {
    free(b.data);
    return NULL;
  }
  *size = b.size;
  return b.data;
}

static int progress(void* user, const char* what, int percent) {
  (void)user;
  char number[8];
  snprintf(number, sizeof(number), "%d", percent);
  say(kWorking, "%s... %s%%   B: stop", what, number);
  return !s_stop && !s_cancel;
}

static const Updater kUpdater = {CARD, fetch, progress, NULL};

static void check(void* arg) {
  (void)arg;
  char text[1024] = "";
  FILE* f = fopen(CARD "switch/wiisports-launcher/version.json", "r");
  if (!f) return;  // a folder from before the launcher knew its version: nothing to compare
  const size_t n = fread(text, 1, sizeof(text) - 1, f);
  text[n] = 0;
  fclose(f);
  if (!update_version(text, s_plan.from) || !s_socket) return;
  size_t size = 0;
  long status = 0;
  uint8_t* body = fetch(NULL, "version.json", sizeof(s_plan.json) - 1, &size, &status);
  if (!body) return;
  memcpy(s_plan.json, body, size);
  s_plan.json[size] = 0;
  free(body);
  if (!update_version(s_plan.json, s_plan.to) || !update_newer(s_plan.to, s_plan.from)) return;
  if (update_plan(&kUpdater, &s_plan)) say(kOffer, "Version %s is out. Press X to update%s", s_plan.to, "");
  else if (!s_stop) say(kRebuild, "Version %s is out. Build it again at %s", s_plan.to, PAGE);
}

static void install(void* arg) {
  (void)arg;
  const char* problem = update_install(&kUpdater, &s_plan);
  appletSetAutoSleepDisabled(false);
  if (problem) say(kFailed, "%s%s", problem, "");
  else say(kDone, "Updated to version %s. Have fun!%s", s_plan.to, "");
}

static bool run(ThreadFunc work, size_t stack) {
  if (s_started) {
    threadWaitForExit(&s_thread);
    threadClose(&s_thread);
  }
  s_started = false;
  if (R_FAILED(threadCreate(&s_thread, work, NULL, NULL, stack, 0x2C, -2))) return false;
  s_started = R_SUCCEEDED(threadStart(&s_thread));
  if (!s_started) threadClose(&s_thread);
  return s_started;
}

void update_start(void) {
  mutexInit(&s_lock);
  s_socket = R_SUCCEEDED(socketInitializeDefault());
  if (s_socket) curl_global_init(CURL_GLOBAL_DEFAULT);
  run(check, 0x40000);
}

const char* update_notice(void) {
  if (__atomic_load_n(&s_state, __ATOMIC_ACQUIRE) == kIdle) return NULL;
  mutexLock(&s_lock);
  memcpy(s_shown, s_text, sizeof(s_shown));
  mutexUnlock(&s_lock);
  return s_shown;
}

bool update_can_install(void) { return s_state == kOffer; }
bool update_busy(void) { return s_state == kWorking; }

void update_install_start(void) {
  if (s_state != kOffer) return;
  s_cancel = false;
  say(kWorking, "Downloading...%s%s", "", "");
  appletSetAutoSleepDisabled(true);
  if (!run(install, 0x40000)) say(kFailed, "The update could not be started%s%s", "", "");
}

void update_cancel(void) { s_cancel = true; }

void update_stop(void) {
  s_stop = true;
  if (s_started) {
    threadWaitForExit(&s_thread);
    threadClose(&s_thread);
    s_started = false;
  }
  appletSetAutoSleepDisabled(false);
  if (s_socket) {
    curl_global_cleanup();
    socketExit();
    s_socket = false;
  }
}
