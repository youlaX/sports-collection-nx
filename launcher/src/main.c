// One entry in the homebrew menu for both games. It draws two cards and hands the chosen NRO to the homebrew
// loader (envSetNextLoad), which starts it as soon as this program returns. The idea of a collection launcher that
// chains to each game comes from gow-collection-nx (Guto Recomp, MIT); the code here is its own.
#include <malloc.h>
#include <mpg123.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <switch.h>
#include <sys/stat.h>

#include "music.h"
#include "ui.h"
#include "update.h"
#include "updater.h"

#define HOME "sdmc:/switch/wiisports-launcher"
// Where each game may be. The first one found is started.
static const char* const kPaths[kGames][2] = {
    {"sdmc:/switch/wiisports.nro", "sdmc:/switch/wiisports/wiisports.nro"},
    {"sdmc:/switch/wiisportsresort.nro", "sdmc:/switch/wiisportsresort/wiisportsresort.nro"},
};

static const char* find_game(int i) {
  struct stat st;
  for (int k = 0; k < 2; k++)
    if (stat(kPaths[i][k], &st) == 0 && st.st_size > 0) return kPaths[i][k];
  return NULL;
}

// ---- launcher.cfg: the last game and whether the music plays
static void config_load(int* selected, int* music) {
  FILE* f = fopen(HOME "/launcher.cfg", "r");
  if (!f) return;
  int s = 0, m = 1;
  if (fscanf(f, "selected %d music %d", &s, &m) == 2 && s >= 0 && s < kGames) {
    *selected = s;
    *music = m != 0;
  }
  fclose(f);
}

static void config_save(int selected, int music) {
  mkdir(HOME, 0777);
  FILE* f = fopen(HOME "/launcher.cfg", "w");
  if (!f) return;
  fprintf(f, "selected %d\nmusic %d\n", selected, music);
  fclose(f);
}

// ---- sound: music.mp3 from the card if the user put one there, else the built-in tune
enum { kBuffers = 4, kFrames = 2048 };
static Thread s_thread;
static bool s_soundUp;
static volatile bool s_stop, s_play;

static void sound_thread(void* arg) {
  (void)arg;
  static AudioOutBuffer buffers[kBuffers];
  const size_t bytes = kFrames * 4, room = (bytes + 0xFFF) & ~(size_t)0xFFF;
  int16_t* memory = memalign(0x1000, room * kBuffers);
  Music* tune = malloc(sizeof(Music));
  mpg123_handle* mp3 = NULL;
  if (memory && tune) {
    music_start(tune);
    mpg123_init();
    mp3 = mpg123_new(NULL, NULL);
    if (mp3) {
      mpg123_param(mp3, MPG123_ADD_FLAGS, MPG123_FORCE_STEREO | MPG123_QUIET, 0);
      mpg123_param(mp3, MPG123_FORCE_RATE, kRate, 0);
      mpg123_format_none(mp3);
      mpg123_format(mp3, kRate, MPG123_STEREO, MPG123_ENC_SIGNED_16);
      if (mpg123_open(mp3, HOME "/music.mp3") != MPG123_OK) {
        mpg123_delete(mp3);
        mp3 = NULL;
      }
    }
    float volume = 0;
    for (int i = 0; !s_stop; i++) {
      AudioOutBuffer* b = &buffers[i % kBuffers];
      if (i >= kBuffers) {
        AudioOutBuffer* done = NULL;
        u32 count = 0;
        if (R_FAILED(audoutWaitPlayFinish(&done, &count, 200000000ull)) || !done) {
          i--;
          continue;
        }
        b = done;
      } else {
        b->buffer = (u8*)memory + room * (size_t)i;
        b->buffer_size = room;
        b->data_size = bytes;
      }
      int16_t* out = b->buffer;
      size_t got = 0;
      for (int tries = 0; mp3 && got < bytes && tries < 8; tries++) {
        size_t n = 0;
        const int rc = mpg123_read(mp3, (unsigned char*)out + got, bytes - got, &n);
        got += n;
        if (rc == MPG123_DONE) {
          if (mpg123_seek(mp3, 0, SEEK_SET) < 0) break;
        } else if (rc != MPG123_OK && rc != MPG123_NEW_FORMAT) {
          break;
        }
      }
      if (mp3 && got == 0) {  // not a file it can play: back to the built-in tune
        mpg123_close(mp3);
        mpg123_delete(mp3);
        mp3 = NULL;
      }
      if (mp3) memset((u8*)out + got, 0, bytes - got);
      else music_render(tune, out, kFrames);
      const float goal = s_play ? 0.7f : 0.0f;
      for (int n = 0; n < kFrames; n++) {
        volume += (goal - volume) * 0.0004f;
        out[n * 2] = (int16_t)((float)out[n * 2] * volume);
        out[n * 2 + 1] = (int16_t)((float)out[n * 2 + 1] * volume);
      }
      armDCacheFlush(out, bytes);
      if (R_FAILED(audoutAppendAudioOutBuffer(b))) break;
    }
    if (mp3) {
      mpg123_close(mp3);
      mpg123_delete(mp3);
    }
    mpg123_exit();
  }
  audoutStopAudioOut();  // before the memory goes away
  free(tune);
  free(memory);
}

static void sound_start(void) {
  if (R_FAILED(audoutInitialize())) return;
  if (R_SUCCEEDED(audoutStartAudioOut())) {
    if (R_SUCCEEDED(threadCreate(&s_thread, sound_thread, NULL, NULL, 0x20000, 0x2B, -2))) {
      if (R_SUCCEEDED(threadStart(&s_thread))) {
        s_soundUp = true;
        return;
      }
      threadClose(&s_thread);
    }
    audoutStopAudioOut();
  }
  audoutExit();
}

static void sound_stop(void) {
  if (!s_soundUp) return;
  s_stop = true;
  threadWaitForExit(&s_thread);
  threadClose(&s_thread);
  audoutExit();
  s_soundUp = false;
}

// ---- assets
static uint8_t* read_file(const char* path, uint32_t* bytes) {
  FILE* f = fopen(path, "rb");
  if (!f) return NULL;
  fseek(f, 0, SEEK_END);
  const long n = ftell(f);
  fseek(f, 0, SEEK_SET);
  uint8_t* p = n > 0 ? malloc((size_t)n) : NULL;
  if (p && fread(p, 1, (size_t)n, f) != (size_t)n) {
    free(p);
    p = NULL;
  }
  fclose(f);
  *bytes = (uint32_t)n;
  return p;
}

// Pictures can be changed without a new build: an assets.bin in the launcher's folder comes first.
static uint8_t* load_assets(Assets* a) {
  const char* const places[] = {HOME "/assets.bin", "romfs:/assets.bin"};
  for (int i = 0; i < 2; i++) {
    uint32_t bytes = 0;
    uint8_t* p = read_file(places[i], &bytes);
    if (p && ui_load(a, p, bytes)) return p;
    free(p);
  }
  return NULL;
}

int main(void) {
  static Assets assets;
  UiState s = {.musicOn = 1, .battery = -1, .fade = 0};
  romfsInit();
  uint8_t* file = load_assets(&assets);
  romfsExit();
  uint32_t* canvas = memalign(0x1000, kScreenW * kScreenH * 4);
  if (!file || !canvas) {
    free(file);
    free(canvas);
    return 1;
  }
  config_load(&s.selected, &s.musicOn);
  update_recover("sdmc:/");  // before the games are looked for
  const char* game[kGames];
  for (int i = 0; i < kGames; i++) {
    game[i] = find_game(i);
    s.installed[i] = game[i] != NULL;
  }
  // From the album there is not enough memory for either game, and some loaders cannot chain.
  const AppletType type = appletGetAppletType();
  const char* blocked = NULL;
  if (type != AppletType_Application && type != AppletType_SystemApplication)
    blocked = "Open the homebrew menu by holding R while starting any game, not from the Album";
  else if (!envHasNextLoad())
    blocked = "Start this launcher from the homebrew menu";
  s.message = blocked;
  update_start();

  const bool power = R_SUCCEEDED(psmInitialize());
  s_play = s.musicOn;
  sound_start();
  padConfigureInput(8, HidNpadStyleSet_NpadStandard);
  PadState pad;
  padInitializeAny(&pad);
  hidInitializeTouchScreen();
  Framebuffer fb;
  framebufferCreate(&fb, nwindowGetDefault(), kScreenW, kScreenH, PIXEL_FORMAT_RGBA_8888, 2);
  framebufferMakeLinear(&fb);

  const char* start = NULL;
  bool leaving = false, touched = false, updating = false;
  int touchCard = -1;
  u64 last = armGetSystemTick(), batteryAt = 0, messageUntil = 0;
  for (int i = 0; i < kGames; i++) s.lift[i] = i == s.selected;
  while (appletMainLoop()) {
    const u64 now = armGetSystemTick();
    float dt = (float)armTicksToNs(now - last) / 1e9f;
    if (dt > 0.1f) dt = 0.1f;
    last = now;
    s.time += dt;
    if (s.time > 600) s.time -= 600;
    padUpdate(&pad);
    const u64 down = padGetButtonsDown(&pad);
    bool play = false;
    s.canUpdate = !blocked && update_can_install();
    if (update_busy()) {  // the games' files are being remade: nothing else until it ends
      if (down & HidNpadButton_B) update_cancel();
      updating = true;
    } else if (updating) {  // a game may have been put in place just now
      updating = false;
      for (int i = 0; i < kGames; i++) s.installed[i] = (game[i] = find_game(i)) != NULL;
    } else if (!leaving) {
      if (s.canUpdate && (down & HidNpadButton_X)) {
        update_install_start();
        updating = true;
      }
      if (down & HidNpadButton_AnyLeft) s.selected = 0;
      if (down & HidNpadButton_AnyRight) s.selected = 1;
      play = (down & (HidNpadButton_A | HidNpadButton_ZL | HidNpadButton_ZR)) != 0;
      HidTouchScreenState touch = {0};
      if (hidGetTouchScreenStates(&touch, 1) && touch.count > 0) {
        const int hit = ui_hit((int)touch.touches[0].x, (int)touch.touches[0].y);
        if (!touched) {
          touchCard = hit;
          if (hit >= 0) s.selected = hit;
        } else if (hit != touchCard) {
          touchCard = -1;  // slid off: not a tap
        }
        touched = true;
      } else if (touched) {
        touched = false;
        play = play || touchCard >= 0;
      }
      if (down & HidNpadButton_Y) {
        s.musicOn = !s.musicOn;
        s_play = s.musicOn;
        config_save(s.selected, s.musicOn);
      }
      if (down & HidNpadButton_Plus) leaving = !updating;
      if (play && !leaving && !updating) {
        if (!game[s.selected]) {
          s.message = s.selected ? "Copy wiisportsresort.nro to the switch folder of the SD card"
                                 : "Copy wiisports.nro to the switch folder of the SD card";
          messageUntil = now + armNsToTicks(4000000000ull);
        } else if (!blocked) {
          start = game[s.selected];
          config_save(s.selected, s.musicOn);
          leaving = true;
        }
      }
    }
    if (messageUntil && now > messageUntil) {
      messageUntil = 0;
      s.message = blocked;
    }
    if (!messageUntil && !blocked) s.message = update_notice();  // a newer version, or how its installation goes
    if (power && now >= batteryAt) {
      batteryAt = now + armNsToTicks(10000000000ull);
      u32 percent = 0;
      PsmChargerType charger = PsmChargerType_Unconnected;
      if (R_SUCCEEDED(psmGetBatteryChargePercentage(&percent))) s.battery = (int)percent;
      if (R_SUCCEEDED(psmGetChargerType(&charger))) s.charging = charger != PsmChargerType_Unconnected;
    }
    for (int i = 0; i < kGames; i++) {
      const float goal = i == s.selected ? 1.0f : 0.0f;
      const float k = dt * 12 > 1 ? 1 : dt * 12;
      s.lift[i] += (goal - s.lift[i]) * k;
    }
    s.fade += leaving ? -dt * 4 : dt * 4;
    if (s.fade > 1) s.fade = 1;
    if (leaving) s_play = false;

    ui_draw(canvas, &assets, &s);  // in cached memory: blending reads the pixels back
    u32 stride = 0;
    u8* to = framebufferBegin(&fb, &stride);
    for (int y = 0; y < kScreenH; y++) memcpy(to + (size_t)y * stride, canvas + y * kScreenW, kScreenW * 4);
    framebufferEnd(&fb);
    if (leaving && s.fade <= 0) break;
  }
  framebufferClose(&fb);
  update_stop();
  sound_stop();
  if (power) psmExit();
  free(canvas);
  free(file);
  if (start) {
    char args[256];
    snprintf(args, sizeof(args), "\"%s\"", start);
    envSetNextLoad(start, args);
  }
  return 0;
}
