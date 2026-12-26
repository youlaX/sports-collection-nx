// The players menu: what wsports_wiimote.cpp (input, state) hands to wsports_menu_ui.cpp (drawing).
#pragma once

// Wii Sports Resort's copy: WSPORTS_MENU_RESORT picks its own disc files and colours.
#define WSPORTS_MENU_RESORT 1

#include <cstdint>

enum WsportsMenuTab : int {
  kWsportsTabPlayers = 0, kWsportsTabControls = 1, kWsportsTabUpdates = 2, kWsportsTabCount = 3
};

// What a controller is; the menu draws it accordingly.
enum WsportsMenuKind : int { kWsportsLeftJoyCon = 0, kWsportsRightJoyCon = 1, kWsportsPro = 2, kWsportsHandheld = 3, kWsportsOther = 4 };

constexpr int kWsportsMenuEntries = 5, kWsportsMenuRows = 12;

struct WsportsMenuEntry {
  int kind = kWsportsOther;
  // The controller's own colours as HID gives them: red in the low byte, as ImGui's IM_COL32 (0 unknown).
  // The console: body is the left Joy-Con, buttons the right one.
  uint32_t body = 0, buttons = 0;
  int role = -1;                   // -1 a player, k >= 0 the Nunchuk of entry k
  int player = 0;                  // 1..4 for a player
};

struct WsportsMenuRow {
  char label[40] = "";
  char value[40] = "";
  bool adjustable = false;  // left / right changes it
  bool action = false;      // A does something
};

struct WsportsMenuView {
  bool open = false;
  int tab = kWsportsTabPlayers;
  int active = -1;  // the entry that pressed last
  int count = 0;
  WsportsMenuEntry entries[kWsportsMenuEntries];
  int players = 0;
  // Controls and Updates: rows for the controller that is using the menu.
  char heading[64] = "";
  int rowCount = 0, focus = 0;
  bool capturing = false;  // waiting for the button to give to the focused row
  WsportsMenuRow rows[kWsportsMenuRows];
  char help[96] = "";  // the buttons that do something here, for the controller using the menu
};

// Filled by wsports_wiimote.cpp; false (and nothing drawn) while the menu is closed.
extern "C" bool WsportsMenuSnapshot(WsportsMenuView* view);
// wsports_menu_art.cpp: a picture from the disc files, or false while it is not (yet) there.
extern "C" bool WsportsMenuArt(const char* key, const uint8_t** rgba, int* width, int* height);
// wsports_update.cpp: the version installed and the newest one on the installer's page.
enum WsportsUpdateState : int { kWsportsUpdateIdle = 0, kWsportsUpdateChecking = 1, kWsportsUpdateDone = 2, kWsportsUpdateFailed = 3 };
extern "C" void WsportsUpdateCheck();
extern "C" int WsportsUpdateInfo(char* installed, char* newest, char* notes, int notesSize);
