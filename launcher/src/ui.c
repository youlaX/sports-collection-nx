#include "ui.h"

#include <stddef.h>

enum { kCardW = 500, kPicH = 281, kCardH = 372, kCardY = 158, kCardX0 = 110, kCardStep = 560, kRadius = 26 };
static const char* const kNames[kGames] = {"Wii Sports", "Wii Sports Resort"};

#define RGB(r, g, b) ((uint32_t)(r) | (uint32_t)(g) << 8 | (uint32_t)(b) << 16 | 0xFF000000u)

static int str_len(const char* s) {
  int n = 0;
  while (s[n]) n++;
  return n;
}

static float clamp01(float v) { return v < 0 ? 0 : v > 1 ? 1 : v; }

static inline void blend(uint32_t* d, uint32_t c, int a) {
  if (a <= 0) return;
  if (a > 255) a = 255;
  const uint32_t k = (uint32_t)a + ((uint32_t)a >> 7);  // 0..256
  const uint32_t rb = ((*d & 0xFF00FF) * (256 - k) + (c & 0xFF00FF) * k) >> 8 & 0xFF00FF;
  const uint32_t g = ((*d & 0x00FF00) * (256 - k) + (c & 0x00FF00) * k) >> 8 & 0x00FF00;
  *d = rb | g | 0xFF000000u;
}

// How much of pixel (x, y) is inside a w x h box with round corners: 0..1.
static float cover(float x, float y, float w, float h, float r) {
  const float cx = x < r ? r - x : x > w - r ? x - (w - r) : 0;
  const float cy = y < r ? r - y : y > h - r ? y - (h - r) : 0;
  if (cx <= 0 || cy <= 0) return 1;
  return clamp01(r - __builtin_sqrtf(cx * cx + cy * cy) + 0.5f);
}

static void round_box(uint32_t* fb, int x, int y, int w, int h, int r, uint32_t c, int alpha) {
  for (int j = 0; j < h; j++) {
    if (y + j < 0 || y + j >= kScreenH) continue;
    for (int i = 0; i < w; i++) {
      if (x + i < 0 || x + i >= kScreenW) continue;
      blend(&fb[(y + j) * kScreenW + x + i], c, (int)(cover(i + 0.5f, j + 0.5f, w, h, r) * alpha));
    }
  }
}

// A soft shadow: the distance to the box, faded over `size` pixels.
static void shadow(uint32_t* fb, int x, int y, int w, int h, int size, int alpha) {
  for (int j = -size; j < h + size; j++) {
    if (y + j < 0 || y + j >= kScreenH) continue;
    for (int i = -size; i < w + size; i++) {
      if (x + i < 0 || x + i >= kScreenW) continue;
      const int inX = kRadius, inY = kRadius;
      const float dx = i < inX ? inX - i : i > w - inX ? i - (w - inX) : 0;
      const float dy = j < inY ? inY - j : j > h - inY ? j - (h - inY) : 0;
      const float d = __builtin_sqrtf(dx * dx + dy * dy) - kRadius;
      const float t = clamp01(1 - d / size);
      blend(&fb[(y + j) * kScreenW + x + i], RGB(40, 70, 100), (int)(t * t * alpha));
    }
  }
}

// Picture with round upper corners.
static void picture(uint32_t* fb, const Image* im, int x, int y, int h, int alpha) {
  for (int j = 0; j < im->h && j < h; j++) {
    if (y + j < 0 || y + j >= kScreenH) continue;
    for (int i = 0; i < im->w; i++) {
      if (x + i < 0 || x + i >= kScreenW) continue;
      const float c = cover(i + 0.5f, j + 0.5f, im->w, 4096, kRadius);
      blend(&fb[(y + j) * kScreenW + x + i], im->px[j * im->w + i], (int)(c * alpha));
    }
  }
}

static int text_width(const Font* f, const char* s) {
  int w = 0;
  for (; *s; s++) {
    const int g = (unsigned char)*s - 32;
    if (g >= 0 && g < 95) w += f->glyphs[g * 2 + 1];
  }
  return w;
}

static int text(uint32_t* fb, const Font* f, int x, int y, const char* s, uint32_t c, int alpha) {
  for (; *s; s++) {
    const int g = (unsigned char)*s - 32;
    if (g < 0 || g >= 95) continue;
    const uint8_t* a = f->alpha;
    for (int k = 0; k < g; k++) a += f->glyphs[k * 2] * f->height;
    const int w = f->glyphs[g * 2];
    for (int j = 0; j < f->height; j++) {
      if (y + j < 0 || y + j >= kScreenH) continue;
      for (int i = 0; i < w; i++) {
        const int px = x - 4 + i;  // every cell starts 4 pixels before the pen
        if (px >= 0 && px < kScreenW && a[j * w + i]) blend(&fb[(y + j) * kScreenW + px], c, a[j * w + i] * alpha / 255);
      }
    }
    x += f->glyphs[g * 2 + 1];
  }
  return x;
}

static void centred(uint32_t* fb, const Font* f, int cx, int y, const char* s, uint32_t c, int alpha) {
  text(fb, f, cx - text_width(f, s) / 2, y, s, c, alpha);
}

// A round button with its letter, then what it does. Returns where the next one starts.
static int hint(uint32_t* fb, const Assets* a, int x, int y, const char* button, const char* what) {
  const int w = str_len(button) > 1 ? text_width(&a->small, button) + 22 : 34;
  round_box(fb, x, y, w, 34, 17, RGB(92, 112, 130), 255);
  centred(fb, &a->small, x + w / 2, y + (34 - a->small.height) / 2, button, RGB(255, 255, 255), 255);
  return text(fb, &a->small, x + w + 10, y + (34 - a->small.height) / 2, what, RGB(70, 90, 108), 255) + 34;
}

static int card_x(int i) { return kCardX0 + i * kCardStep; }

int ui_hit(int x, int y) {
  for (int i = 0; i < kGames; i++)
    if (x >= card_x(i) && x < card_x(i) + kCardW && y >= kCardY - 12 && y < kCardY + kCardH) return i;
  return -1;
}

static void card(uint32_t* fb, const Assets* a, const UiState* s, int i) {
  const float lift = s->lift[i];
  const int x = card_x(i), y = kCardY - (int)(lift * 12 + 0.5f);
  shadow(fb, x, y + 8, kCardW, kCardH, 20 + (int)(lift * 14), 60 + (int)(lift * 50));
  if (lift > 0.01f) {  // a ring that breathes slowly around the chosen card
    float t = s->time - (int)(s->time / 2) * 2;  // 0..2
    t = t > 1 ? 2 - t : t;
    round_box(fb, x - 6, y - 6, kCardW + 12, kCardH + 12, kRadius + 6, RGB(24, 160, 220), (int)(lift * (150 + 105 * t)));
  }
  round_box(fb, x, y, kCardW, kCardH, kRadius, RGB(255, 255, 255), 255);
  picture(fb, &a->card[i], x, y, kPicH, s->installed[i] ? 255 : 110);
  const int installed = s->installed[i];
  centred(fb, &a->label, x + kCardW / 2, y + kPicH + 12, kNames[i], RGB(44, 62, 78), 255);
  centred(fb, &a->small, x + kCardW / 2, y + kPicH + 52,
          installed ? (i == 0 ? "Tennis, baseball, bowling, golf, boxing" : "Twelve sports on the island") : "Not installed",
          installed ? RGB(110, 128, 144) : RGB(200, 80, 60), 255);
}

static void battery(uint32_t* fb, const Assets* a, const UiState* s) {
  if (s->battery < 0) return;
  char t[8];
  int n = 0, v = s->battery > 100 ? 100 : s->battery;
  if (v >= 100) t[n++] = '1';
  if (v >= 10) t[n++] = (char)('0' + v / 10 % 10);
  t[n++] = (char)('0' + v % 10);
  t[n++] = '%';
  t[n] = 0;
  const int right = kScreenW - 60, y = 58;
  round_box(fb, right - 42, y, 38, 20, 5, RGB(92, 112, 130), 255);
  round_box(fb, right - 40, y + 2, 34, 16, 3, RGB(240, 247, 251), 255);
  round_box(fb, right - 38, y + 4, 2 + 28 * v / 100, 12, 2,
            s->charging ? RGB(60, 180, 90) : v <= 15 ? RGB(214, 70, 60) : RGB(92, 112, 130), 255);
  round_box(fb, right - 4, y + 6, 4, 8, 1, RGB(92, 112, 130), 255);
  text(fb, &a->small, right - 54 - text_width(&a->small, t), y + 10 - a->small.height / 2, t, RGB(70, 90, 108), 255);
}

void ui_draw(uint32_t* fb, const Assets* a, const UiState* s) {
  for (int i = 0; i < kScreenW * kScreenH; i++) fb[i] = a->background.px[i];
  text(fb, &a->title, kCardX0, 38, "Choose a game", RGB(44, 62, 78), 255);
  battery(fb, a, s);
  for (int k = 0; k < kGames; k++)  // the chosen card last, its shadow lies over the other
    if (k != s->selected) card(fb, a, s, k);
  card(fb, a, s, s->selected);
  if (s->message) {
    const int w = text_width(&a->small, s->message) + 48;
    round_box(fb, (kScreenW - w) / 2, 570, w, 44, 22, RGB(255, 240, 214), 255);
    centred(fb, &a->small, kScreenW / 2, 570 + (44 - a->small.height) / 2, s->message, RGB(140, 84, 20), 255);
  }
  int x = hint(fb, a, kCardX0, 648, "A", "Play");
  x = hint(fb, a, x, 648, "Y", s->musicOn ? "Music off" : "Music on");
  if (s->canUpdate) x = hint(fb, a, x, 648, "X", "Update");
  hint(fb, a, x, 648, "+", "Exit");
  const char* by = "Port: Alex, youla";
  text(fb, &a->small, card_x(1) + kCardW - text_width(&a->small, by), 648 + (34 - a->small.height) / 2, by,
       RGB(130, 148, 162), 255);
  if (s->fade < 1) {
    const int k = (int)(clamp01(1 - s->fade) * 255);
    for (int i = 0; i < kScreenW * kScreenH; i++) blend(&fb[i], RGB(255, 255, 255), k);
  }
}

// assets.bin: "WSLA", then 32 bit little endian words. Three images (w, h, pixels): background, card 1, card 2.
// Three fonts (height, bytes of alpha rounded up to 4, 95 x {cell width, advance} as 16 bit, alpha).
static uint32_t word(const uint8_t* p) { return p[0] | p[1] << 8 | p[2] << 16 | (uint32_t)p[3] << 24; }

int ui_load(Assets* out, const uint8_t* f, uint32_t bytes) {
  if (bytes < 4 || word(f) != 0x414C5357u) return 0;
  uint32_t at = 4;
  Image* im[3] = {&out->background, &out->card[0], &out->card[1]};
  for (int i = 0; i < 3; i++) {
    if (bytes - at < 8) return 0;
    const uint32_t w = word(f + at), h = word(f + at + 4);
    at += 8;
    if (w == 0 || h == 0 || w > kScreenW || h > kScreenH || bytes - at < w * h * 4) return 0;
    im[i]->w = (int)w;
    im[i]->h = (int)h;
    im[i]->px = (const uint32_t*)(const void*)(f + at);
    at += w * h * 4;
  }
  if (out->background.w != kScreenW || out->background.h != kScreenH || out->card[0].w != kCardW || out->card[1].w != kCardW)
    return 0;
  Font* fo[3] = {&out->title, &out->label, &out->small};
  for (int i = 0; i < 3; i++) {
    if (bytes - at < 8 + 380) return 0;
    fo[i]->height = (int)word(f + at);
    const uint32_t n = word(f + at + 4);
    fo[i]->glyphs = (const int16_t*)(const void*)(f + at + 8);
    fo[i]->alpha = f + at + 8 + 380;
    at += 8 + 380;
    uint32_t need = 0;
    for (int g = 0; g < 95; g++) need += (uint32_t)fo[i]->glyphs[g * 2] * (uint32_t)fo[i]->height;
    if (fo[i]->height <= 0 || fo[i]->height > 128 || need > n || bytes - at < n) return 0;
    at += n;
  }
  return 1;
}
