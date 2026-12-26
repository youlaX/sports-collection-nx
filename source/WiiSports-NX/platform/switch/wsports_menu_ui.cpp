// The players menu on screen, drawn with ImGui over the game from the overlay (settings_overlay.cpp calls
// WsportsDrawMenu). What it shows comes from wsports_wiimote.cpp (WsportsMenuSnapshot); input stays there.
//
// The look follows each game's own menus. The pictures are the player's own disc files, read at run time by
// wsports_menu_art.cpp: the title, the sports, the Wii Remote and (Resort) the Nunchuk. The text uses the console's own
// font. Without them the menu still works, with shapes and ImGui's font.
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cfloat>
#include <cstring>

#include <imgui.h>
#include <imgui_internal.h>
#include <switch.h>

#include "wsports_menu.h"

extern "C" ImTextureID aurora_imgui_add_texture(uint32_t width, uint32_t height, const void* rgba8);

namespace {

struct Theme {
  ImU32 top, bottom;  // behind everything
  ImU32 panel, edge;
  ImU32 accent, accentSoft;
  ImU32 second;  // the Nunchuk
  ImU32 text, textSoft;
  const char* title;
};

#if defined(WSPORTS_MENU_RESORT)
// Wuhu Island: its sky down to the sea foam, the blue of the logo, the orange of the game's buttons.
constexpr Theme kTheme = {IM_COL32(96, 190, 238, 248), IM_COL32(226, 246, 255, 248), IM_COL32(255, 255, 255, 242),
                          IM_COL32(168, 214, 240, 255), IM_COL32(0, 136, 212, 255),  IM_COL32(214, 238, 252, 255),
                          IM_COL32(246, 146, 24, 255),  IM_COL32(34, 58, 84, 255),   IM_COL32(104, 128, 152, 255),
                          "Wii Sports Resort"};
#else
// Wii Sports: the white and soft grey of its menus and the Wii's blue.
constexpr Theme kTheme = {IM_COL32(252, 253, 254, 248), IM_COL32(208, 216, 225, 248), IM_COL32(255, 255, 255, 245),
                          IM_COL32(204, 211, 219, 255), IM_COL32(40, 182, 234, 255),  IM_COL32(220, 243, 252, 255),
                          IM_COL32(248, 176, 32, 255),  IM_COL32(60, 64, 70, 255),    IM_COL32(128, 134, 142, 255),
                          "Wii Sports"};
#endif

constexpr ImU32 kWhite = IM_COL32(255, 255, 255, 255);

// ---- Pictures ----------------------------------------------------------------------------------------

struct Pic {
  char key[16] = "";
  ImTextureID id = 0;
  float width = 0, height = 0;
};
Pic g_pictures[16];

// The picture `key` from the disc, or nullptr while it is not there. Made into a texture once.
const Pic* Art(const char* key) {
  Pic* slot = nullptr;
  for (Pic& p : g_pictures) {
    if (p.key[0] && !std::strcmp(p.key, key)) {
      if (p.id) return &p;
      slot = &p;
      break;
    }
    if (!p.key[0] && !slot) slot = &p;
  }
  if (!slot) return nullptr;
  std::snprintf(slot->key, sizeof(slot->key), "%s", key);
  const uint8_t* rgba = nullptr;
  int w = 0, h = 0;
  if (!WsportsMenuArt(key, &rgba, &w, &h)) return nullptr;
  slot->id = aurora_imgui_add_texture(static_cast<uint32_t>(w), static_cast<uint32_t>(h), rgba);
  slot->width = static_cast<float>(w);
  slot->height = static_cast<float>(h);
  return slot->id ? slot : nullptr;
}

// ---- Text --------------------------------------------------------------------------------------------

// The console's own font, added to ImGui's atlas between two frames (the atlas is locked during one); the
// backend builds it again at the next frame. ImGui's own font until then.
ImFont* g_font = nullptr;
bool g_fontAdded = false;

void AddFontBetweenFrames(ImGuiContext*, ImGuiContextHook*) {
  if (g_fontAdded) return;
  g_fontAdded = true;
  PlFontData data{};
  if (R_FAILED(plInitialize(PlServiceType_User)) || R_FAILED(plGetSharedFontByType(&data, PlSharedFontType_Standard))) {
    std::fprintf(stderr, "[menu] no system font, ImGui's own is used\n");
    return;
  }
  ImFontConfig config;
  config.FontDataOwnedByAtlas = false;  // it stays mapped from the system
  config.OversampleH = 2;
  config.OversampleV = 1;
  g_font = ImGui::GetIO().Fonts->AddFontFromMemoryTTF(data.address, static_cast<int>(data.size), 48.0f, &config);
}

void WantFont() {
  static ImGuiContextHook hook;
  static bool registered = false;
  if (registered) return;
  registered = true;
  hook.Type = ImGuiContextHookType_EndFramePost;
  hook.Callback = AddFontBetweenFrames;
  ImGui::AddContextHook(ImGui::GetCurrentContext(), &hook);
}

ImFont* Font() { return g_font && g_font->IsLoaded() && g_font->FontSize > 0 ? g_font : ImGui::GetFont(); }

float g_scale = 1.0f;  // the screen against 720 lines
float S(float v) { return v * g_scale; }

ImVec2 TextSize(float size, const char* text) { return Font()->CalcTextSizeA(S(size), FLT_MAX, 0.0f, text); }

// align: 0 left, 0.5 centre, 1 right of x.
void Text(ImDrawList* d, float size, float x, float y, ImU32 color, const char* text, float align = 0.0f) {
  const ImVec2 s = TextSize(size, text);
  d->AddText(Font(), S(size), ImVec2(std::floor(x - s.x * align), std::floor(y)), color, text);
}

// ---- Shapes ------------------------------------------------------------------------------------------

ImU32 Shade(ImU32 c, float k) {
  const auto ch = [&](int shift) { return static_cast<ImU32>(std::clamp(((c >> shift) & 0xFF) * k, 0.0f, 255.0f)) << shift; };
  return ch(0) | ch(8) | ch(16) | (c & 0xFF000000u);
}

ImU32 WithAlpha(ImU32 c, float a) { return (c & 0x00FFFFFFu) | (static_cast<ImU32>(std::clamp(a, 0.0f, 1.0f) * 255.0f) << 24); }

ImU32 Opaque(uint32_t hid, ImU32 fallback) { return hid != 0 ? (hid | 0xFF000000u) : fallback; }

void Pill(ImDrawList* d, ImVec2 a, ImVec2 b, ImU32 fill, ImU32 border = 0, float thickness = 2.0f) {
  const float r = std::min(b.x - a.x, b.y - a.y) * 0.5f;
  d->AddRectFilled(a, b, fill, r);
  if (border) d->AddRect(a, b, border, r, 0, S(thickness));
}

void DrawPic(ImDrawList* d, const Pic* p, ImVec2 centre, float height, float rounding = 0.0f, ImU32 tint = kWhite) {
  const float width = height * p->width / p->height;
  const ImVec2 a(centre.x - width * 0.5f, centre.y - height * 0.5f), b(centre.x + width * 0.5f, centre.y + height * 0.5f);
  if (rounding > 0) d->AddImageRounded(p->id, a, b, ImVec2(0, 0), ImVec2(1, 1), tint, rounding);
  else d->AddImage(p->id, a, b, ImVec2(0, 0), ImVec2(1, 1), tint);
}

// A controller as it looks, in its own colours, `k` times its normal size, centred on c.
void DrawController(ImDrawList* d, ImVec2 c, float k, int kind, uint32_t bodyHid, uint32_t buttonsHid) {
  const ImU32 body = Opaque(bodyHid, IM_COL32(130, 132, 138, 255));
  const ImU32 buttons = Opaque(buttonsHid, IM_COL32(40, 40, 44, 255));
  const ImU32 dark = IM_COL32(44, 46, 52, 255);
  const auto P = [&](float x, float y) { return ImVec2(c.x + S(x * k), c.y + S(y * k)); };
  const auto R = [&](float r) { return S(r * k); };
  switch (kind) {
    case kWsportsLeftJoyCon:
    case kWsportsRightJoyCon: {
      const bool left = kind == kWsportsLeftJoyCon;
      d->AddRectFilled(P(-25, -78), P(25, 78), body, R(25));
      d->AddRect(P(-25, -78), P(25, 78), Shade(body, 0.7f), R(25), 0, R(2));
      d->AddRectFilled(left ? P(-25, -78) : P(18, -78), left ? P(-18, 78) : P(25, 78), Shade(body, 0.8f), R(6));  // rail
      const float stickY = left ? -30 : 22, padY = left ? 22 : -30;
      d->AddCircleFilled(P(0, stickY), R(13), dark);
      d->AddCircleFilled(P(0, stickY), R(9), IM_COL32(70, 72, 80, 255));
      for (int i = 0; i < 4; ++i) {
        const float ax = i == 0 ? -12 : i == 1 ? 12 : 0, ay = i == 2 ? -12 : i == 3 ? 12 : 0;
        d->AddCircleFilled(P(ax, padY + ay), R(5.5f), left ? dark : buttons);
      }
      d->AddRectFilled(P(-6, -64), P(6, -61), dark);  // - or +
      if (!left) d->AddRectFilled(P(-1.5f, -68.5f), P(1.5f, -56.5f), dark);
      break;
    }
    case kWsportsPro: {
      d->AddCircleFilled(P(-44, 30), R(26), body);
      d->AddCircleFilled(P(44, 30), R(26), body);
      d->AddRectFilled(P(-70, -36), P(70, 32), body, R(30));
      d->AddCircleFilled(P(-40, -8), R(12), dark);
      d->AddCircleFilled(P(18, 16), R(12), dark);
      for (int i = 0; i < 4; ++i) {
        const float ax = i == 0 ? -9 : i == 1 ? 9 : 0, ay = i == 2 ? -9 : i == 3 ? 9 : 0;
        d->AddCircleFilled(P(42 + ax, -10 + ay), R(5), buttons);
      }
      break;
    }
    case kWsportsHandheld: {
      d->AddRectFilled(P(-96, -44), P(-62, 44), body, R(16));
      d->AddRectFilled(P(62, -44), P(96, 44), buttons, R(16));
      d->AddRectFilled(P(-64, -44), P(64, 44), dark, R(4));
      d->AddRectFilled(P(-56, -36), P(56, 36), IM_COL32(86, 160, 210, 255), R(2));
      d->AddCircleFilled(P(-79, -20), R(8), dark);
      d->AddCircleFilled(P(79, 12), R(8), dark);
      break;
    }
    default:
      d->AddRectFilled(P(-40, -40), P(40, 40), body, R(16));
      break;
  }
}

// The Wii Remote or the Nunchuk a controller plays as; plain shapes when the disc picture is missing.
// Wii Sports has no picture of the Nunchuk alone, so there it is always drawn.
void DrawWiiPiece(ImDrawList* d, ImVec2 c, float height, bool nunchuk) {
  if (const Pic* p = Art(nunchuk ? "nunchuk" : "remote")) {
    DrawPic(d, p, c, height);
    return;
  }
  const ImU32 edge = IM_COL32(170, 176, 184, 255), button = IM_COL32(206, 210, 216, 255);
  if (nunchuk) {  // a round head with the stick, tapering to the grip
    const float w = height * 0.5f;
    const ImVec2 head(c.x, c.y - height * 0.2f);
    const ImVec2 grip(c.x, c.y + height * 0.32f);
    for (int pass = 0; pass < 2; ++pass) {  // the outline, then the body over it
      const float grow = pass == 0 ? S(2) : 0.0f;
      const ImU32 col = pass == 0 ? edge : kWhite;
      d->AddCircleFilled(head, w * 0.5f + grow, col, 32);
      d->AddCircleFilled(grip, w * 0.3f + grow, col, 32);
      d->AddQuadFilled(ImVec2(head.x - w * 0.5f - grow, head.y), ImVec2(head.x + w * 0.5f + grow, head.y),
                       ImVec2(grip.x + w * 0.3f + grow, grip.y), ImVec2(grip.x - w * 0.3f - grow, grip.y), col);
    }
    d->AddCircleFilled(head, w * 0.24f, button, 32);
    d->AddCircleFilled(head, w * 0.15f, IM_COL32(186, 190, 198, 255), 32);
    return;
  }
  const float w = height * 0.26f;
  d->AddRectFilled(ImVec2(c.x - w / 2, c.y - height / 2), ImVec2(c.x + w / 2, c.y + height / 2), kWhite, w / 2);
  d->AddRect(ImVec2(c.x - w / 2, c.y - height / 2), ImVec2(c.x + w / 2, c.y + height / 2), edge, w / 2, 0, S(2));
  d->AddCircleFilled(ImVec2(c.x, c.y - height * 0.25f), w * 0.22f, button);
}

const char* KindName(int kind) {
  switch (kind) {
    case kWsportsLeftJoyCon: return "Left Joy-Con";
    case kWsportsRightJoyCon: return "Right Joy-Con";
    case kWsportsPro: return "Pro Controller";
    case kWsportsHandheld: return "Console";
    default: return "Controller";
  }
}

// ---- The screen --------------------------------------------------------------------------------------

void DrawHeader(ImDrawList* d, float width, float t) {
  if (const Pic* logo = Art("logo")) {
    const float h = S(logo->height >= 100 ? 78 : 64);
    DrawPic(d, logo, ImVec2(S(40) + h * logo->width / logo->height * 0.5f, S(66)), h);
  } else {
    Text(d, 44, S(44), S(40), kTheme.accent, kTheme.title);
  }
  // The sports, gently bobbing.
  float x = width - S(40);
  for (int i = 4; i >= 0; --i) {
    char key[8];
    std::snprintf(key, sizeof(key), "sport%d", i);
    const Pic* p = Art(key);
    if (!p) continue;
    const float h = S(62), w = h * p->width / p->height;
    const float bob = std::sin(static_cast<float>(t) * 1.6f + i * 1.1f) * S(3);
    const ImVec2 centre(x - w * 0.5f, S(66) + bob);
    d->AddRectFilled(ImVec2(centre.x - w / 2 - S(3), centre.y - h / 2 - S(3)), ImVec2(centre.x + w / 2 + S(3), centre.y + h / 2 + S(3)),
                     kWhite, S(13));
    DrawPic(d, p, centre, h, S(10));
    x -= w + S(14);
  }
}

void DrawTabs(ImDrawList* d, float width, int tab) {
  static const char* const kNames[kWsportsTabCount] = {"Players", "Controls", "Updates"};
  const float w = S(170), h = S(44), gap = S(12), y = S(122);
  const float total = static_cast<float>(kWsportsTabCount) * w + static_cast<float>(kWsportsTabCount - 1) * gap;
  float x = (width - total) * 0.5f;
  for (int i = 0; i < kWsportsTabCount; ++i) {
    const bool on = i == tab;
    Pill(d, ImVec2(x, y), ImVec2(x + w, y + h), on ? kTheme.accent : kTheme.panel, on ? 0 : kTheme.accent);
    Text(d, 25, x + w * 0.5f, y + (h - S(25)) * 0.5f, on ? kWhite : kTheme.accent, kNames[i], 0.5f);
    x += w + gap;
  }
  // L and R change the tab.
  const float start = (width - total) * 0.5f;
  const char* keys[2] = {"L", "R"};
  for (int i = 0; i < 2; ++i) {
    const ImVec2 c(i == 0 ? start - S(34) : start + total + S(34), y + h * 0.5f);
    d->AddCircleFilled(c, S(17), kTheme.textSoft);
    Text(d, 20, c.x, c.y - S(10), kWhite, keys[i], 0.5f);
  }
}

void DrawPlayers(ImDrawList* d, const WsportsMenuView& v, ImVec2 a, ImVec2 b, float t) {
  Text(d, 24, (a.x + b.x) * 0.5f, a.y + S(16), kTheme.textSoft, v.heading, 0.5f);
  if (v.count == 0) {
    const float bob = std::sin(static_cast<float>(t) * 2.5f) * S(6);
    DrawWiiPiece(d, ImVec2((a.x + b.x) * 0.5f, (a.y + b.y) * 0.5f + bob), S(170), false);
    Text(d, 22, (a.x + b.x) * 0.5f, b.y - S(60), kTheme.textSoft, "Any button: join    + or -: play", 0.5f);
    return;
  }
  const float w = S(214), h = b.y - a.y - S(70), gap = S(14);
  const float total = v.count * w + (v.count - 1) * gap;
  float x = (a.x + b.x - total) * 0.5f;
  const float y0 = a.y + S(54);
  for (int i = 0; i < v.count; ++i, x += w + gap) {
    const WsportsMenuEntry& e = v.entries[i];
    const bool active = i == v.active, nunchuk = e.role >= 0;
    const float y = y0 + (active ? std::sin(static_cast<float>(t) * 3.0f) * S(3) : 0.0f);
    d->AddRectFilled(ImVec2(x + S(2), y + S(5)), ImVec2(x + w + S(2), y + h + S(5)), IM_COL32(0, 0, 0, 28), S(22));
    d->AddRectFilled(ImVec2(x, y), ImVec2(x + w, y + h), kWhite, S(22));
    d->AddRect(ImVec2(x, y), ImVec2(x + w, y + h), active ? kTheme.accent : kTheme.edge, S(22), 0, S(active ? 4 : 2));
    // Who it is.
    char badge[32];
    if (nunchuk) std::snprintf(badge, sizeof(badge), "Nunchuk of P%d", v.entries[e.role].player);
    else std::snprintf(badge, sizeof(badge), "Player %d", e.player);
    Pill(d, ImVec2(x + S(14), y + S(14)), ImVec2(x + w - S(14), y + S(54)), nunchuk ? kTheme.second : kTheme.accent);
    Text(d, nunchuk ? 21 : 25, x + w * 0.5f, y + S(nunchuk ? 22 : 20), kWhite, badge, 0.5f);
    // The four lights of a Wii Remote: this player's lit.
    const int lit = nunchuk ? v.entries[e.role].player : e.player;
    for (int led = 0; led < 4; ++led) {
      const float lx = x + w * 0.5f + (led - 1.5f) * S(30);
      const bool on = led + 1 == lit;
      d->AddRectFilled(ImVec2(lx - S(11), y + S(66)), ImVec2(lx + S(11), y + S(75)),
                       on ? (nunchuk ? kTheme.second : kTheme.accent) : IM_COL32(214, 219, 225, 255), S(4));
    }
    // The controller, and what it plays as.
    const float mid = y + S(88) + (h - S(150)) * 0.5f;
    const float k = e.kind == kWsportsHandheld ? 0.5f : e.kind == kWsportsPro ? 0.62f : 0.95f;
    DrawController(d, ImVec2(x + w * 0.33f, mid), k, e.kind, e.body, e.buttons);
    d->AddTriangleFilled(ImVec2(x + w * 0.56f, mid - S(7)), ImVec2(x + w * 0.56f, mid + S(7)), ImVec2(x + w * 0.56f + S(9), mid),
                         kTheme.textSoft);
    DrawWiiPiece(d, ImVec2(x + w * 0.78f, mid), S(nunchuk ? 104 : 140), nunchuk);
    Text(d, 22, x + w * 0.5f, y + h - S(68), kTheme.text, KindName(e.kind), 0.5f);
    if (active) {
      const float cy = y + h - S(28);
      Text(d, 19, x + w * 0.5f, cy - S(10), kTheme.accent, "change", 0.5f);
      const float half = TextSize(19, "change").x * 0.5f + S(14);
      d->AddTriangleFilled(ImVec2(x + w * 0.5f - half, cy), ImVec2(x + w * 0.5f - half + S(9), cy - S(7)),
                           ImVec2(x + w * 0.5f - half + S(9), cy + S(7)), kTheme.accent);
      d->AddTriangleFilled(ImVec2(x + w * 0.5f + half, cy), ImVec2(x + w * 0.5f + half - S(9), cy - S(7)),
                           ImVec2(x + w * 0.5f + half - S(9), cy + S(7)), kTheme.accent);
    }
  }
}

// Controls and Updates: what is set up on the left, the rows on the right.
void DrawRows(ImDrawList* d, const WsportsMenuView& v, ImVec2 a, ImVec2 b, float t) {
  const float split = a.x + S(320);
  const float cx = (a.x + split) * 0.5f;
  if (v.tab == kWsportsTabControls) {
    const WsportsMenuEntry* e = v.active >= 0 && v.active < v.count ? &v.entries[v.active] : nullptr;
    const int kind = e ? e->kind : kWsportsRightJoyCon;
    DrawController(d, ImVec2(cx, (a.y + b.y) * 0.5f - S(30)), kind == kWsportsPro || kind == kWsportsHandheld ? 1.2f : 1.5f, kind,
                   e ? e->body : 0, e ? e->buttons : 0);
    Text(d, 24, cx, b.y - S(110), kTheme.text, KindName(kind), 0.5f);
    Text(d, 18, cx, b.y - S(80), kTheme.textSoft, "the one that pressed last", 0.5f);
  } else if (const Pic* logo = Art("logo")) {
    const float h = std::min(S(110), (split - a.x - S(40)) * logo->height / logo->width);
    DrawPic(d, logo, ImVec2(cx, (a.y + b.y) * 0.5f - S(20)), h);
  } else {
    Text(d, 34, cx, (a.y + b.y) * 0.5f - S(40), kTheme.accent, kTheme.title, 0.5f);
  }
  d->AddLine(ImVec2(split, a.y + S(24)), ImVec2(split, b.y - S(24)), kTheme.edge, S(2));

  const float left = split + S(28), right = b.x - S(28);
  Text(d, 24, left, a.y + S(16), kTheme.textSoft, v.heading);
  const float rowH = std::min(S(37), (b.y - a.y - S(64)) / std::max(v.rowCount, 1));
  float y = a.y + S(56);
  const float pulse = 0.55f + 0.45f * std::sin(static_cast<float>(t) * 6.0f);
  for (int i = 0; i < v.rowCount; ++i, y += rowH) {
    const WsportsMenuRow& r = v.rows[i];
    const bool focus = i == v.focus && (r.action || r.adjustable);
    if (focus) {
      d->AddRectFilled(ImVec2(left - S(12), y), ImVec2(right + S(8), y + rowH - S(3)), kTheme.accentSoft, S(12));
      d->AddRectFilled(ImVec2(left - S(12), y + S(6)), ImVec2(left - S(7), y + rowH - S(9)), kTheme.accent, S(3));
    }
    const float textY = y + (rowH - S(3) - S(22)) * 0.5f;
    Text(d, 22, left, textY, kTheme.text, r.label);
    const char* value = r.value;
    if (!value[0] && r.action) value = v.tab == kWsportsTabUpdates ? "Check now" : "Reset";
    if (!value[0]) continue;
    const bool box = r.action || r.adjustable;
    const float pw = box ? S(230) : TextSize(22, value).x, px = right - pw;
    if (box) {
      const bool capture = focus && v.capturing;
      Pill(d, ImVec2(px, y + S(3)), ImVec2(right, y + rowH - S(6)), capture ? WithAlpha(kTheme.second, pulse) : kWhite,
           focus ? kTheme.accent : kTheme.edge);
      Text(d, 21, px + pw * 0.5f, textY + S(1), capture ? kWhite : kTheme.text, value, 0.5f);
      if (focus && r.adjustable) {
        const float my = y + (rowH - S(3)) * 0.5f;
        d->AddTriangleFilled(ImVec2(px + S(14), my), ImVec2(px + S(23), my - S(7)), ImVec2(px + S(23), my + S(7)), kTheme.accent);
        d->AddTriangleFilled(ImVec2(right - S(14), my), ImVec2(right - S(23), my - S(7)), ImVec2(right - S(23), my + S(7)), kTheme.accent);
      }
    } else {
      Text(d, 22, right, textY, kTheme.textSoft, value, 1.0f);
    }
  }
}

}  // namespace

extern "C" void WsportsDrawMenu() {
  static WsportsMenuView view;
  if (!WsportsMenuSnapshot(&view)) return;
  WantFont();
  const ImGuiIO& io = ImGui::GetIO();
  const float width = io.DisplaySize.x, height = io.DisplaySize.y;
  if (width <= 0 || height <= 0) return;
  g_scale = std::min(height / 720.0f, width / 1280.0f);
  const float t = static_cast<float>(ImGui::GetTime());
  ImDrawList* d = ImGui::GetForegroundDrawList();

  d->AddRectFilledMultiColor(ImVec2(0, 0), ImVec2(width, height), kTheme.top, kTheme.top, kTheme.bottom, kTheme.bottom);
  DrawHeader(d, width, t);
  DrawTabs(d, width, view.tab);

  const ImVec2 a(S(30), S(182)), b(width - S(30), height - S(68));
  d->AddRectFilled(ImVec2(a.x, a.y + S(6)), ImVec2(b.x, b.y + S(6)), IM_COL32(0, 0, 0, 30), S(28));
  d->AddRectFilled(a, b, kTheme.panel, S(28));
  d->AddRect(a, b, kTheme.edge, S(28), 0, S(2));
  if (view.tab == kWsportsTabPlayers) DrawPlayers(d, view, a, b, t);
  else DrawRows(d, view, a, b, t);

  // What the buttons do, for the controller that pressed last.
  const ImVec2 size = TextSize(20, view.help);
  const float hx = width * 0.5f, hy = height - S(50);
  Pill(d, ImVec2(hx - size.x * 0.5f - S(24), hy), ImVec2(hx + size.x * 0.5f + S(24), hy + S(36)), WithAlpha(kTheme.accent, 0.92f));
  Text(d, 20, hx, hy + S(8), kWhite, view.help, 0.5f);
}
