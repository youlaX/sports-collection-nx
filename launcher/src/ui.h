// The launcher's picture, drawn in plain C into a 1280x720 RGBA buffer. No libnx in here, so the same code
// also runs on a PC (tools/preview.py) and the screens can be checked without a console.
#pragma once
#include <stdint.h>

enum { kScreenW = 1280, kScreenH = 720, kGames = 2 };

typedef struct {
  int w, h;
  const uint32_t* px;  // r | g << 8 | b << 16 | a << 24
} Image;

// A baked font (tools/make_assets.ps1): ASCII 32..126, 8 bit alpha, all cells the same height.
typedef struct {
  int height;
  const int16_t* glyphs;  // 95 x { cell width, advance }
  const uint8_t* alpha;   // the cells one after the other
} Font;

typedef struct {
  Image background, card[kGames];
  Font title, label, small;
} Assets;

typedef struct {
  int selected;
  float lift[kGames];  // 0..1, how far each card is raised
  float fade;          // 1 = fully visible
  float time;          // seconds
  int installed[kGames];
  int musicOn;
  int canUpdate;  // show X
  int battery, charging;  // percent, or -1
  const char* message;    // a warning above the button hints, or NULL
} UiState;

int ui_load(Assets* out, const uint8_t* file, uint32_t bytes);  // assets.bin; 0 when it is damaged
void ui_draw(uint32_t* fb, const Assets* a, const UiState* s);
int ui_hit(int x, int y);  // the card under a touch, or -1
