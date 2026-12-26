// Wii Sports: Joy-Cons as Wii Remotes and Nunchuks, delivered at KPADReadEx.
//
// The game reads KPAD once a frame and uses every sample of the batch, newest first. Accelerometer
// samples are passed one by one, in g, so gesture detection stays the game's own. The pointer is
// gyro aiming; there is no IR camera involved.
//
// Sensor frame and units: libnx reports acceleration in g and rate in turns per second. The axis
// conversion follows nezumiiruka (GPLv2+): a remote lying face up reads -1 g on the sensor's Z.
// Every sign can be overridden in sdmc:/switch/wiisportsresort/controls.cfg without rebuilding.
//
// Players: a menu on screen (OpenPlayerMenu) lists every controller and what it is, and sets buttons and
// pointer speed. It opens at start with two or more controllers, and with a stick pressed together with + or -
// for 1.5 s.
// Grip, before the menu: pressing a stick with + or - for 1.5 s flipped between a Joy-Con pair per player
// (remote and Nunchuk) and one Joy-Con per player. The choice stays in sdmc:/switch/wiisportsresort/grip.cfg.
//   One Joy-Con: no applet, it will not take a lone Joy-Con. Joy-Cons are split here and the first
//   controller to press a button is player 1. The opposite Joy-Con joins that player as the Nunchuk; with
//   SL + SR it is the next player instead (ClaimControllers).
//   Pair: Joy-Cons are joined again and the system controller applet assigns players.
#include <algorithm>
#include <array>
#include <atomic>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <utility>
#include <vector>

#include <switch.h>

#include "abi_bridge.h"
#include "guest_interrupt_context.h"
#include "hle_stubs.h"
#include "memory.h"
#include "ppc_runtime.h"
#include "wsports_menu.h"

extern "C" int64_t WsportsMsSinceXfbPresent();
extern "C" void WsportsDumpGuestThreads();
extern "C" int64_t WsportsMsSinceDiscLoad();
// Resort's KPAD MotionPlus code, translated: the per-sample solver and the reset the game uses to
// recentre (PAL 800CFCB0 and 800CE180 in ResortCompiled).
extern "C" void func_800D02B0(CpuContext*);
extern "C" void func_800CE780(CpuContext*);

namespace {

constexpr uint32_t kChannels = 4;
constexpr uint32_t kMaxSamples = 16;

// KPADStatus of this SDK: 0xF0 bytes (KPADReadEx multiplies by 240).
constexpr uint32_t kStatusSize = 0xF0;
constexpr uint32_t kHold = 0x00, kTrig = 0x04, kRelease = 0x08, kAcc = 0x0C, kAccValue = 0x18, kAccSpeed = 0x1C,
                   kPos = 0x20, kVec = 0x28, kSpeed = 0x30, kHorizon = 0x34, kDist = 0x48, kAccVertical = 0x54,
                   kDevType = 0x5C, kWpadErr = 0x5D, kDpdValid = 0x5E, kDataFormat = 0x5F, kFsStick = 0x60,
                   kFsAcc = 0x68, kFsAccValue = 0x74, kFsAccSpeed = 0x78;
constexpr uint8_t kDevCore = 0, kDevFreestyle = 1, kDevNotFound = 0xFD;
constexpr uint8_t kFmtCoreAccDpd = 2, kFmtFreestyleAccDpd = 5;
constexpr int32_t kKpadErrNone = 0, kKpadErrNoController = -2;

// MotionPlus. The pack's KPAD is a newer SDK than the PAL disc ResortCompiled reads, so its layout
// was read again from this DOL (notes/PLAN.md, section 3):
//   KPAD state: lis 0x8077 / addi 0x240, mulli 0x688 (PAL 0x8076A718, 0x668); KPADEnableMpls
//   (800CCF40) stores the mode the game wants at +0x679 (PAL +0x659).
//   Solver work area: pointer at r13-0x3B38 (PAL -15184), 0xDB0 bytes a channel as in PAL; the
//   raw-sample ring it reads is at +0xDA0 / +0xDA4 with its count at +0xDA8.
//   KPADUnifiedWpadStatus: 0x42 bytes (PAL 0x40). MotionPlus fields are where PAL has them, the
//   format byte moved to +0x40 (the game's own checks at 80278760 and 800CC234).
constexpr uint32_t kKpadStateBase = 0x80770240u, kKpadStateStride = 0x688u, kKpadMplsMode = 0x679u;
constexpr int32_t kMplsWorkPtr = -0x3B38;
constexpr uint32_t kMplsWorkSize = 0xDB0u, kMplsRingA = 0xDA0u, kMplsRingB = 0xDA4u, kMplsRingCount = 0xDA8u;
constexpr uint32_t kRawSize = 0x42u;
constexpr uint32_t kRawButton = 0x00, kRawAcc = 0x02, kRawObj = 0x08, kRawDev = 0x28, kRawErr = 0x29,
                   kRawMpStat = 0x36, kRawMpPitch = 0x38, kRawMpYaw = 0x3A, kRawMpRoll = 0x3C, kRawFmt = 0x40;
constexpr uint32_t kMpls = 0xB0, kMplsAngle = 0xBC, kMplsDirX = 0xC8, kMplsWords = 15;
constexpr uint8_t kDevMpls = 5, kDevMplsFreestyle = 6, kFmtMpls = 0x10;
constexpr float kTau = 6.2831853f;

enum : uint32_t {
  kBtnLeft = 0x0001, kBtnRight = 0x0002, kBtnDown = 0x0004, kBtnUp = 0x0008, kBtnPlus = 0x0010,
  kBtn2 = 0x0100, kBtn1 = 0x0200, kBtnB = 0x0400, kBtnA = 0x0800, kBtnMinus = 0x1000, kBtnZ = 0x2000,
  kBtnC = 0x4000, kBtnHome = 0x8000,
};

struct Settings {
  bool leftIsRemote = false;  // with a pair: which Joy-Con is the remote
  bool leftTurn = false;  // test: the old half turn on a left Joy-Con
  float accSign[3] = {-1, 1, 1};
  float accClamp = 3.4f;  // the remote's sensor saturates around here
  float pointerYaw = 35.0f, pointerPitch = 25.0f;  // degrees from centre to screen edge
  bool recordMotion = false;  // test: write every sample to wsports_motion.bin
  int gpuHandheld = 0;  // the menu's Console tab: 0 the game's default (1.1: 460), or 307, 384 or 460 MHz handheld
  int cpuMhz = 0;  // the same tab: 0 the system's, 1224 or 1428 MHz
  int fakeMotion = 0;  // test: 1 sensors off and L or R punches, 2 real sensors but one sample a frame
  float gyroSign[3] = {1, 1, 1};  // MotionPlus pitch, roll and yaw axes, if a console test shows one reversed
  bool autoCentre = true;  // CentreHeading
  bool mplsLog = false;  // one line a second with what the MotionPlus sends and gets back
};
Settings g_settings;

void LoadSettings() {
  std::FILE* f = std::fopen("sdmc:/switch/wiisportsresort/controls.cfg", "r");
  if (!f) return;
  char key[32];
  float value;
  while (std::fscanf(f, "%31s %f", key, &value) == 2) {
    if (!std::strcmp(key, "left_remote")) g_settings.leftIsRemote = value != 0;
    else if (!std::strcmp(key, "left_turn")) g_settings.leftTurn = value != 0;
    else if (!std::strcmp(key, "acc_sign_x")) g_settings.accSign[0] = value;
    else if (!std::strcmp(key, "acc_sign_y")) g_settings.accSign[1] = value;
    else if (!std::strcmp(key, "acc_sign_z")) g_settings.accSign[2] = value;
    else if (!std::strcmp(key, "acc_clamp")) g_settings.accClamp = value;
    else if (!std::strcmp(key, "pointer_yaw")) g_settings.pointerYaw = value;
    else if (!std::strcmp(key, "pointer_pitch")) g_settings.pointerPitch = value;
    else if (!std::strcmp(key, "record_motion")) g_settings.recordMotion = value != 0;
    else if (!std::strcmp(key, "cpu_mhz")) g_settings.cpuMhz = static_cast<int>(value);
    else if (!std::strcmp(key, "gpu_handheld")) g_settings.gpuHandheld = static_cast<int>(value);
    else if (!std::strcmp(key, "fake_motion")) g_settings.fakeMotion = static_cast<int>(value);
    else if (!std::strcmp(key, "gyro_sign_pitch")) g_settings.gyroSign[0] = value;
    else if (!std::strcmp(key, "gyro_sign_roll")) g_settings.gyroSign[1] = value;
    else if (!std::strcmp(key, "gyro_sign_yaw")) g_settings.gyroSign[2] = value;
    else if (!std::strcmp(key, "mpls_log")) g_settings.mplsLog = value != 0;
    else if (!std::strcmp(key, "auto_center")) g_settings.autoCentre = value != 0;
  }
  std::fclose(f);
}

enum class Grip : int { Pair = 0, Single = 1 };
constexpr const char* kGripPath = "sdmc:/switch/wiisportsresort/grip.cfg";
std::atomic<Grip> g_grip{Grip::Pair};
std::atomic<bool> g_selectorOpen{false};
std::atomic<uint32_t> g_assignment{0};  // bumped when the applet may have moved controllers

void LoadGrip() {
  std::FILE* f = std::fopen(kGripPath, "r");
  if (!f) return;
  int value = 0;
  if (std::fscanf(f, "grip %d", &value) == 1) g_grip = value == 1 ? Grip::Single : Grip::Pair;
  std::fclose(f);
}

void SaveGrip(Grip grip) {
  std::FILE* f = std::fopen(kGripPath, "w");
  if (!f) return;
  std::fprintf(f, "grip %d\n", static_cast<int>(grip));
  std::fclose(f);
}

// What each controller became, shown for a few seconds at the top of the screen. The overlay reads
// it on the GX thread. One line per player and one for the grip; ImGui's font has no accents.
struct ToastLine {
  char text[64] = "";
  u64 until = 0;
};
std::array<ToastLine, kChannels + 1> g_toast;
Mutex g_toastLock;

void SetToast(uint32_t slot, const char* text) {
  mutexLock(&g_toastLock);
  std::snprintf(g_toast[slot].text, sizeof(g_toast[slot].text), "%s", text);
  g_toast[slot].until = armGetSystemTick() + armNsToTicks(4'000'000'000);
  mutexUnlock(&g_toastLock);
}

struct Vec { float x = 0, y = 0, z = 0; };
float Len(Vec v) { return std::sqrt(v.x * v.x + v.y * v.y + v.z * v.z); }

// Both Joy-Cons report in the same frame. The half turn run60 gave the left one made its motion go the
// wrong way: in the 2026-12-12 logs both read y near -1 with the tip up, and the left one's gyro agrees
// with its gravity without any turn (Wii Sports run68 found the same). controls.cfg `left_turn 1` puts it back.
HidVector RightJoyConFrame(const HidVector& v, bool left) {
  return left && g_settings.leftTurn ? HidVector{-v.x, -v.y, v.z} : v;
}

// KPAD frame: x right, y down, z backwards; at rest face up it reads (0, -1, 0).
Vec ToKpad(const HidVector& a) {
  const float c = g_settings.accClamp;
  return {std::clamp(a.x * g_settings.accSign[0], -c, c), std::clamp(a.z * g_settings.accSign[1], -c, c),
          std::clamp(a.y * g_settings.accSign[2], -c, c)};
}

// What the game's MotionPlus solver takes, in rad/s, with the calibration WPADGetMplsCalibration_HLE gives. An
// upright Joy-Con reports on right, tip and face; the solver wants (x, y, -z). It was (-x, -y, z) until
// 2026-12-13, every rotation backwards: running the solver itself (800D02B0) on known movements, its "down" then
// left gravity by up to 154 degrees and its tip pointed up to 148 degrees off after a swing, against 1 degree
// with these signs (work/ppcsim, t2 to t4). libnx gives turns per second.
Vec ToWiiGyro(const HidVector& v) {
  return {v.x * kTau * g_settings.gyroSign[0], v.y * kTau * g_settings.gyroSign[1], -v.z * kTau * g_settings.gyroSign[2]};
}

struct Sample {
  Vec acc, nunchukAcc;
  float posX = 0, posY = 0;
  Vec gyro;  // MotionPlus frame, rad/s, rest bias removed
  float dt = 0.005f;
  uint32_t mpls[kMplsWords]{};  // the game's solver output for this sample: KPADStatus +0xB0..+0xEC
  bool mplsValid = false;
};

// Rest rate of the gyro, in turns per second, learnt only while the Joy-Con lies still: a hand always trembles
// more than this. The rule before it took every turn under 7 degrees/s for drift and cancelled it within half a
// second, which is how fast a bow or a pointer is aimed.
struct StillBias {
  HidVector mean{}, bias{};
  float duration = 0;
  bool still = false;
  HidVector Correct(const HidVector& v, float dt) {
    const HidVector d{v.x - mean.x, v.y - mean.y, v.z - mean.z};
    const auto len = [](const HidVector& a) { return std::sqrt(a.x * a.x + a.y * a.y + a.z * a.z); };
    if (len(v) > 0.008f || (duration > 0 && len(d) > 0.0016f)) {
      mean = v;
      duration = 0;
      still = false;
    } else {
      duration += dt;
      const float k = std::min(dt / duration, 1.0f);
      mean = {mean.x + d.x * k, mean.y + d.y * k, mean.z + d.z * k};
      if (duration >= 1.0f) {
        bias = mean;
        still = true;
      }
    }
    if (still) return {};
    return {v.x - bias.x, v.y - bias.y, v.z - bias.z};
  }
};

// Every sensor report, kept by a small thread: the system keeps only the last 16 (80 ms), and what a longer
// frame missed was a turn the game never heard of. That error stayed until the next re-centre.
constexpr size_t kReports = 256;
struct SensorRing {
  HidSixAxisSensorHandle handle{};
  bool on = false;
  u64 last = 0, total = 0;  // newest report's number; reports ever kept
  std::array<HidSixAxisSensorState, kReports> ring{};
};
SensorRing g_rings[kChannels][2];  // remote, Nunchuk
Mutex g_ringLock;

void PumpRing(SensorRing& r) {
  if (!r.on) return;
  HidSixAxisSensorState states[16]{};
  const size_t got = hidGetSixAxisSensorStates(r.handle, states, 16);
  size_t fresh = 0;
  while (fresh < got && states[fresh].sampling_number > r.last) ++fresh;
  for (size_t i = fresh; i-- > 0;) r.ring[r.total++ % kReports] = states[i];
  if (got) r.last = states[0].sampling_number;
}

void SensorMain(void*) {
  for (;;) {
    svcSleepThread(20'000'000);
    mutexLock(&g_ringLock);
    for (auto& channel : g_rings)
      for (SensorRing& r : channel) PumpRing(r);
    mutexUnlock(&g_ringLock);
  }
}

void WatchSensors(uint32_t chan, bool remoteOn, HidSixAxisSensorHandle remote, bool nunchukOn, HidSixAxisSensorHandle nunchuk) {
  static Thread thread;
  static bool started = false;
  mutexLock(&g_ringLock);
  g_rings[chan][0] = {};
  g_rings[chan][1] = {};
  g_rings[chan][0].handle = remote;
  g_rings[chan][0].on = remoteOn;
  g_rings[chan][1].handle = nunchuk;
  g_rings[chan][1].on = nunchukOn;
  mutexUnlock(&g_ringLock);
  if (started) return;
  started = true;
  if (R_SUCCEEDED(threadCreate(&thread, SensorMain, nullptr, nullptr, 0x8000, 0x2B, -2))) threadStart(&thread);
}

// The reports since the last call, newest first.
size_t TakeReports(uint32_t chan, int which, u64& seen, std::vector<HidSixAxisSensorState>& out) {
  out.clear();
  mutexLock(&g_ringLock);
  SensorRing& r = g_rings[chan][which];
  PumpRing(r);
  if (seen > r.total) seen = 0;
  const u64 n = std::min<u64>(r.total - seen, kReports);
  for (u64 i = 0; i < n; ++i) out.push_back(r.ring[(r.total - 1 - i) % kReports]);
  seen = r.total;
  mutexUnlock(&g_ringLock);
  return out.size();
}

struct Channel {
  PadState pad{};
  bool padReady = false;
  u32 style = 0, sides = 0;
  uint32_t assignment = 0;
  HidSixAxisSensorHandle remote{}, nunchuk{};
  bool hasRemote = false, hasNunchuk = false, remoteIsLeft = false;
  bool claimed = false;  // one Joy-Con grip: a controller pressed a button for this channel
  HidNpadIdType npad = HidNpadIdType_No1;
  u64 stickPressStart = 0;
  bool stickPressUsed = false;
  u64 prevHeld = 0;
  u64 menuHintUntil = 0;  // + pressed (the game's pause): a stick click opens the players menu
  u64 punchTick = 0;
  u64 lastSampling = 0;
  float posX = 0, posY = 0;
  Vec up{0, 0, 1};  // which way is up, in the Joy-Con's frame
  bool upReady = false;
  StillBias still;
  u64 seenNunchuk = 0;
  std::vector<HidSixAxisSensorState> reports, nunchukReports;
  std::array<Sample, kMaxSamples> samples{};
  uint32_t count = 0;
  u64 lastStep = 0;
  uint32_t batch = 0;
  uint32_t hold = 0;
  float stickX = 0, stickY = 0;
  Vec prevAcc{0, -1, 0}, prevNunchuk{0, -1, 0};
  Sample last;  // newest sample handed out, repeated while no sensor report comes
  float headingFix = 0, lastHeading = 0;  // CentreHeading, radians
  Vec angle;  // integrated rate in turns, for KPADStatus when the solver is not there
  uint8_t mplsMode = 0;  // what the game last asked for; a change resets the bias learning
  uint32_t solved = 0, solveFailed = 0;
};
std::array<Channel, kChannels> g_channels;

struct Reader { uint32_t buffer = 0, batch = 0, prevHold = 0; };
std::array<Reader, 8> g_readers;

Reader& ReaderFor(uint32_t buffer) {
  for (Reader& r : g_readers)
    if (r.buffer == buffer) return r;
  for (Reader& r : g_readers)
    if (r.buffer == 0) {
      r.buffer = buffer;
      return r;
    }
  return g_readers[0];
}

HidNpadIdType NpadOf(uint32_t chan) { return static_cast<HidNpadIdType>(HidNpadIdType_No1 + chan); }

// One Joy-Con grip: who may claim a channel.
struct Slot {
  HidNpadIdType npad;
  PadState pad{};
  bool ready = false, taken = false;
  u64 railStart = 0;  // SL + SR held
  bool railUsed = false;
  bool ignored = false;  // the player menu set it to not playing
};
Slot g_slots[] = {{HidNpadIdType_No1}, {HidNpadIdType_No2}, {HidNpadIdType_No3}, {HidNpadIdType_No4}, {HidNpadIdType_Handheld}};

// A controller that moved to another channel keeps its sensor there: the players menu hands the
// Joy-Cons around, and stopping the old handle froze the new player's pointer (gyro 0 on P2).
bool SensorUsedElsewhere(const Channel& self, HidSixAxisSensorHandle h) {
  for (const Channel& o : g_channels) {
    if (&o == &self) continue;
    if ((o.hasRemote && o.remote.type_value == h.type_value) || (o.hasNunchuk && o.nunchuk.type_value == h.type_value))
      return true;
  }
  return false;
}

void StopSensors(Channel& c) {
  if (c.hasRemote && !SensorUsedElsewhere(c, c.remote)) hidStopSixAxisSensor(c.remote);
  if (c.hasNunchuk && !SensorUsedElsewhere(c, c.nunchuk)) hidStopSixAxisSensor(c.nunchuk);
  c.hasRemote = c.hasNunchuk = false;
}

// Docking, undocking and reattaching a Joy-Con change the style and invalidate the handles.
void AttachSensors(Channel& c, uint32_t chan, u32 style, u32 sides) {
  const bool hadController = c.hasRemote;
  StopSensors(c);
  c.style = style;
  c.sides = sides;
  c.assignment = g_assignment;
  c.remoteIsLeft = false;
  c.lastSampling = 0;
  HidSixAxisSensorHandle h[2]{};
  if (style & HidNpadStyleTag_NpadHandheld) {
    if (R_SUCCEEDED(hidGetSixAxisSensorHandles(h, 1, HidNpadIdType_Handheld, HidNpadStyleTag_NpadHandheld))) {
      c.remote = h[0];
      c.hasRemote = true;
    }
  } else if (style & HidNpadStyleTag_NpadFullKey) {
    if (R_SUCCEEDED(hidGetSixAxisSensorHandles(h, 1, c.npad, HidNpadStyleTag_NpadFullKey))) {
      c.remote = h[0];
      c.hasRemote = true;
    }
  } else if (style & HidNpadStyleTag_NpadJoyDual) {
    if (R_SUCCEEDED(hidGetSixAxisSensorHandles(h, 2, c.npad, HidNpadStyleTag_NpadJoyDual))) {
      // One Joy-Con alone also reports this style while its npad is in dual assignment.
      const bool left = sides & HidNpadAttribute_IsLeftConnected, right = sides & HidNpadAttribute_IsRightConnected;
      c.remoteIsLeft = left && (!right || g_settings.leftIsRemote);
      c.remote = h[c.remoteIsLeft ? 0 : 1];
      c.hasRemote = true;
      if (left && right) {
        c.nunchuk = h[c.remoteIsLeft ? 1 : 0];
        c.hasNunchuk = true;
      }
    }
  } else if (style & (HidNpadStyleTag_NpadJoyLeft | HidNpadStyleTag_NpadJoyRight)) {
    const auto tag = (style & HidNpadStyleTag_NpadJoyLeft) ? HidNpadStyleTag_NpadJoyLeft : HidNpadStyleTag_NpadJoyRight;
    if (R_SUCCEEDED(hidGetSixAxisSensorHandles(h, 1, c.npad, tag))) {
      c.remote = h[0];
      c.hasRemote = true;
      c.remoteIsLeft = tag == HidNpadStyleTag_NpadJoyLeft;
    }
  }
  const Result startRemote = c.hasRemote ? hidStartSixAxisSensor(c.remote) : 0;
  const Result startNunchuk = c.hasNunchuk ? hidStartSixAxisSensor(c.nunchuk) : 0;
  WatchSensors(chan, c.hasRemote, c.remote, c.hasNunchuk, c.nunchuk);
  c.seenNunchuk = 0;
  c.still = {};
  c.upReady = false;
  std::fprintf(stderr, "[wiimote] chan %u style 0x%x sides 0x%x grip %d remote=%d left=%d nunchuk=%d start=0x%x/0x%x\n", chan,
               style, sides, static_cast<int>(g_grip.load()), c.hasRemote, c.remoteIsLeft, c.hasNunchuk, startRemote,
               startNunchuk);
  if (!c.hasRemote && !hadController) return;
  const char* name = "disconnected";
  if (c.hasNunchuk) name = "Two Joy-Cons (Remote + Nunchuk)";
  else if (style & HidNpadStyleTag_NpadHandheld) name = "Handheld (Wii Remote)";
  else if (style & HidNpadStyleTag_NpadFullKey) name = "Pro Controller (Wii Remote)";
  else if (c.hasRemote) name = c.remoteIsLeft ? "Left Joy-Con (Wii Remote)" : "Right Joy-Con (Wii Remote)";
  char line[64];
  std::snprintf(line, sizeof(line), "P%u: %s", chan + 1, name);
  SetToast(chan, line);
}

void ResetAssignment() {
  for (uint32_t chan = 0; chan < kChannels; ++chan) hidSetNpadJoyAssignmentModeDual(NpadOf(chan));
}

bool IsLoneJoyCon(u32 style, bool left) {
  return !(style & HidNpadStyleTag_NpadJoyDual) &&
         (style & (left ? HidNpadStyleTag_NpadJoyLeft : HidNpadStyleTag_NpadJoyRight));
}

// Joy-Cons left in single assignment become pairs again: left with right, in player order. The merge
// goes first, while the styles still tell them apart; the toolkit falls back the same way.
void JoinLoneJoyCons() {
  for (uint32_t a = 0; a < kChannels; ++a) {
    const u32 mine = hidGetNpadStyleSet(NpadOf(a));
    const bool left = IsLoneJoyCon(mine, true);
    if (!left && !IsLoneJoyCon(mine, false)) continue;
    for (uint32_t b = a + 1; b < kChannels; ++b) {
      if (!IsLoneJoyCon(hidGetNpadStyleSet(NpadOf(b)), !left)) continue;
      Result rc = hidMergeSingleJoyAsDualJoy(NpadOf(a), NpadOf(b));
      if (R_FAILED(rc)) {
        hidSetNpadJoyAssignmentModeDual(NpadOf(a));
        hidSetNpadJoyAssignmentModeDual(NpadOf(b));
        rc = hidMergeSingleJoyAsDualJoy(NpadOf(a), NpadOf(b));
      }
      std::fprintf(stderr, "[wiimote] join npads %u and %u: rc=0x%x\n", a, b, rc);
      break;
    }
  }
}

void ResetAssignmentAtExit() {
  static bool registered = false;
  if (!registered) {
    registered = true;
    std::atexit(ResetAssignment);  // single assignment outlives the process
  }
}

HidNpadIdType g_splitDest[kChannels];  // where SplitJoyCons sent the other half of each npad, or itself
HidNpadJoyDeviceType g_splitKept[kChannels];
void SplitJoyCons() {
  ResetAssignmentAtExit();
  for (uint32_t chan = 0; chan < kChannels; ++chan) {
    const HidNpadIdType id = NpadOf(chan);
    const u32 device = hidGetNpadDeviceType(id);
    const bool rightOnly = (device & HidDeviceTypeBits_JoyRight) && !(device & HidDeviceTypeBits_JoyLeft);
    const HidNpadJoyDeviceType kept = rightOnly ? HidNpadJoyDeviceType_Right : HidNpadJoyDeviceType_Left;
    bool moved = false;
    HidNpadIdType dest = id;
    Result rc = hidSetNpadJoyAssignmentModeSingleWithDestination(id, kept, &moved, &dest);
    if (R_FAILED(rc)) rc = hidSetNpadJoyAssignmentModeSingle(id, kept);  // before 5.0.0
    g_splitKept[chan] = kept;
    g_splitDest[chan] = moved ? dest : id;
    std::fprintf(stderr, "[wiimote] split npad %u: rc=0x%x, other half to %d\n", chan, rc, moved ? static_cast<int>(dest) : -1);
  }
}

void EnterSingleGrip() {
  SplitJoyCons();
  for (Slot& s : g_slots) {
    s.taken = false;
    s.railStart = 0;
  }
  for (Channel& c : g_channels) c.claimed = false;
  g_grip = Grip::Single;
  ++g_assignment;
  SetToast(kChannels, "Press a button to join. A 2nd Joy-Con is the Nunchuk");
}

// Moving a stick also counts as a button in libnx; it no longer joins the game.
constexpr u64 kStickMoves = HidNpadButton_StickLLeft | HidNpadButton_StickLUp | HidNpadButton_StickLRight | HidNpadButton_StickLDown |
                            HidNpadButton_StickRLeft | HidNpadButton_StickRUp | HidNpadButton_StickRRight | HidNpadButton_StickRDown;
constexpr u64 kRailLeft = HidNpadButton_LeftSL | HidNpadButton_LeftSR, kRailRight = HidNpadButton_RightSL | HidNpadButton_RightSR;
bool RailHeld(u64 held) { return (held & kRailLeft) == kRailLeft || (held & kRailRight) == kRailRight; }

// While HID moves Joy-Cons between npads they drop out for a moment; nobody joins or leaves until then.
u64 g_settleUntil = 0;
void Settle() { g_settleUntil = armGetSystemTick() + armNsToTicks(1'000'000'000); }

// Which Joy-Con is alone on this npad: 1 left, 2 right, 0 neither (a pair, a Pro Controller, handheld).
int LoneSide(const PadState& pad) {
  const u32 style = padGetStyleSet(&pad);
  if (style & (HidNpadStyleTag_NpadHandheld | HidNpadStyleTag_NpadFullKey)) return 0;
  if (style & HidNpadStyleTag_NpadJoyDual) {
    const u32 sides = padGetAttributes(&pad);
    const bool left = sides & HidNpadAttribute_IsLeftConnected, right = sides & HidNpadAttribute_IsRightConnected;
    return left == right ? 0 : left ? 1 : 2;
  }
  return (style & HidNpadStyleTag_NpadJoyLeft) ? 1 : (style & HidNpadStyleTag_NpadJoyRight) ? 2 : 0;
}

Channel* ChannelOf(const Slot& s) {
  for (Channel& c : g_channels)
    if (c.claimed && c.npad == s.npad) return &c;
  return nullptr;
}

bool ClaimChannel(Slot& s) {
  for (uint32_t chan = 0; chan < kChannels; ++chan) {
    Channel& c = g_channels[chan];
    if (c.claimed) continue;
    c.claimed = true;
    c.npad = s.npad;
    c.padReady = false;
    s.taken = true;
    s.railStart = 0;
    s.railUsed = true;  // an SL + SR that joined the game must be let go first
    std::fprintf(stderr, "[wiimote] npad %d is player %u\n", static_cast<int>(s.npad), chan + 1);
    return true;
  }
  return false;
}

// Makes this lone Joy-Con the other half of a player who holds the opposite one: Remote and Nunchuk.
bool JoinAsHalf(Slot& s) {
  const int side = LoneSide(s.pad);
  if (side == 0) return false;
  for (Channel& c : g_channels) {
    if (!c.claimed || c.npad == s.npad) continue;
    for (Slot& mate : g_slots) {
      if (mate.npad != c.npad || !mate.ready || !padIsConnected(&mate.pad) || LoneSide(mate.pad) != 3 - side) continue;
      Result rc = hidMergeSingleJoyAsDualJoy(mate.npad, s.npad);
      if (R_FAILED(rc)) {
        hidSetNpadJoyAssignmentModeDual(mate.npad);
        hidSetNpadJoyAssignmentModeDual(s.npad);
        rc = hidMergeSingleJoyAsDualJoy(mate.npad, s.npad);
      }
      const uint32_t player = static_cast<uint32_t>(&c - g_channels.data()) + 1;
      std::fprintf(stderr, "[wiimote] npad %d joins npad %d (player %u): rc=0x%x\n", static_cast<int>(s.npad),
                   static_cast<int>(mate.npad), player, rc);
      if (R_FAILED(rc)) return false;
      if (Channel* old = ChannelOf(s)) old->claimed = false;
      s.taken = false;
      s.railStart = mate.railStart = 0;
      s.railUsed = mate.railUsed = true;
      Settle();
      SetToast(kChannels, "For a 2nd player: hold SL + SR on that Joy-Con");
      return true;
    }
  }
  return false;
}

// A pair becomes two players: the remote stays, the other half is the next player.
void SplitPair(Slot& s, Channel& c) {
  bool moved = false;
  HidNpadIdType dest = s.npad;
  const Result rc = hidSetNpadJoyAssignmentModeSingleWithDestination(
      s.npad, c.remoteIsLeft ? HidNpadJoyDeviceType_Left : HidNpadJoyDeviceType_Right, &moved, &dest);
  std::fprintf(stderr, "[wiimote] split npad %d: rc=0x%x, other half to %d\n", static_cast<int>(s.npad), rc,
               moved ? static_cast<int>(dest) : -1);
  if (R_FAILED(rc) || !moved) return;
  Settle();
  for (Slot& other : g_slots)
    if (other.npad == dest && !other.taken) ClaimChannel(other);
}

// The first controller to press a button is player 1. The opposite Joy-Con then completes that player's pair
// (Remote and Nunchuk); SL + SR on it makes its holder the next player instead. Held for a second later on,
// SL + SR switches between the two.
void ClaimControllers() {
  const u64 now = armGetSystemTick();
  const bool settled = now >= g_settleUntil;
  for (Slot& s : g_slots) {
    if (!s.ready) {
      padInitialize(&s.pad, s.npad);
      s.ready = true;
    }
    padUpdate(&s.pad);
  }
  if (!settled) return;
  for (Slot& s : g_slots) {
    const bool connected = padIsConnected(&s.pad);
    const u64 held = padGetButtons(&s.pad);
    if (s.taken) {
      Channel* c = ChannelOf(s);
      if (!connected || !c) {
        s.taken = false;
        if (c) c->claimed = false;
        std::fprintf(stderr, "[wiimote] npad %d left\n", static_cast<int>(s.npad));
        continue;
      }
      if (!RailHeld(held)) {
        s.railStart = 0;
        s.railUsed = false;
      } else if (s.railStart == 0) {
        s.railStart = now;
      } else if (!s.railUsed && armTicksToNs(now - s.railStart) >= 1'000'000'000) {
        s.railUsed = true;
        if (c->hasNunchuk) SplitPair(s, *c);
        else JoinAsHalf(s);
        if (now < g_settleUntil) return;
      }
      continue;
    }
    const u64 down = padGetButtonsDown(&s.pad) & ~kStickMoves;
    if (!connected || !down || s.ignored) continue;
    if (!RailHeld(held)) {
      bool first = true;
      for (const Channel& c : g_channels) first = first && !c.claimed;
      // SL or SR alone may be the start of SL + SR: wait for the other one.
      if (!first && !(down & ~(kRailLeft | kRailRight))) continue;
      if (JoinAsHalf(s)) return;
    }
    ClaimChannel(s);
  }
}

// The applet blocks until it closes, so it gets its own thread and the game keeps running behind it.
// It only orders players here, so cancelling it changes nothing.
void SelectorMain(void*) {
  ResetAssignmentAtExit();
  JoinLoneJoyCons();
  ResetAssignment();
  for (uint32_t chan = 0; chan < kChannels; ++chan) g_channels[chan].npad = NpadOf(chan);
  g_grip = Grip::Pair;
  SetToast(kChannels, "Two Joy-Cons each");

  HidLaControllerSupportArg arg;
  hidLaCreateControllerSupportArg(&arg);
  arg.hdr.player_count_min = 1;
  arg.hdr.player_count_max = kChannels;
  arg.hdr.enable_permit_joy_dual = 1;
  // Handheld needs single mode, which also means one player; the system refuses it otherwise.
  arg.hdr.enable_single_mode = (hidGetNpadStyleSet(HidNpadIdType_Handheld) & HidNpadStyleTag_NpadHandheld) != 0;
  arg.enable_explain_text = 1;
  for (uint32_t chan = 0; chan < kChannels; ++chan) {
    char text[64];
    std::snprintf(text, sizeof(text), "Player %u: two Joy-Cons", chan + 1);
    hidLaSetExplainText(&arg, text, NpadOf(chan));
  }
  HidLaControllerSupportResultInfo info{};
  // The applet refuses the upright hold type (0x5D59), as the toolkit's own call notes.
  hidSetNpadJoyHoldType(HidNpadJoyHoldType_Horizontal);
  const Result rc = hidLaShowControllerSupport(&info, &arg);
  hidSetNpadJoyHoldType(HidNpadJoyHoldType_Vertical);
  std::fprintf(stderr, "[wiimote] applet: rc=0x%x, %d player(s)\n", rc, static_cast<int>(info.player_count));
  ++g_assignment;
  g_selectorOpen = false;
}

[[maybe_unused]] void OpenSelector() {
  static Thread thread;
  static bool created = false;
  if (g_selectorOpen.exchange(true)) return;
  if (created) {
    threadWaitForExit(&thread);
    threadClose(&thread);
    created = false;
  }
  if (R_FAILED(threadCreate(&thread, SelectorMain, nullptr, nullptr, 0x10000, 0x2C, -2))) {
    g_selectorOpen = false;
    return;
  }
  created = true;
  if (R_FAILED(threadStart(&thread))) g_selectorOpen = false;
}

// The buttons each kind of controller gives the game, in two sets: a left Joy-Con as the remote, and every other
// controller (a right Joy-Con, a Pro Controller, the console). The players menu changes them; buttons.cfg keeps them.
struct WiiButton {
  const char* name;
  uint32_t bit;
};
constexpr WiiButton kWiiButtons[] = {{"A", kBtnA}, {"B", kBtnB}, {"1", kBtn1}, {"2", kBtn2},
                                     {"+", kBtnPlus}, {"-", kBtnMinus}, {"C (Nunchuk)", kBtnC}, {"Z (Nunchuk)", kBtnZ}};
constexpr int kWiiButtonCount = 8;
constexpr int kLeftSet = 0, kRightSet = 1;
constexpr u64 kDefaultButtons[2][kWiiButtonCount] = {
    {HidNpadButton_Right, HidNpadButton_ZL, HidNpadButton_Up, HidNpadButton_Left, HidNpadButton_Minus,
     HidNpadButton_AnySL, HidNpadButton_R, HidNpadButton_ZR},
    {HidNpadButton_A, HidNpadButton_ZR, HidNpadButton_X, HidNpadButton_Y, HidNpadButton_Plus,
     HidNpadButton_B | HidNpadButton_Minus, HidNpadButton_L, HidNpadButton_ZL}};
u64 g_buttons[2][kWiiButtonCount];
constexpr const char* kButtonsPath = "sdmc:/switch/wiisportsresort/buttons.cfg";
constexpr const char* kSetNames[2] = {"left", "right"};

void LoadButtons() {
  std::memcpy(g_buttons, kDefaultButtons, sizeof(g_buttons));
  std::FILE* f = std::fopen(kButtonsPath, "r");
  if (!f) return;
  char set[16], button[16];
  unsigned long long mask = 0;
  while (std::fscanf(f, "%15s %15s %llx", set, button, &mask) == 3) {
    const int s = !std::strcmp(set, "left") ? kLeftSet : !std::strcmp(set, "right") ? kRightSet : -1;
    for (int i = 0; s >= 0 && mask != 0 && i < kWiiButtonCount; ++i) {
      char key[16];
      std::snprintf(key, sizeof(key), "%.1s", kWiiButtons[i].name);
      if (!std::strcmp(key, button)) g_buttons[s][i] = mask;
    }
  }
  std::fclose(f);
}

void SaveButtons() {
  std::FILE* f = std::fopen(kButtonsPath, "w");
  if (!f) return;
  for (int s = 0; s < 2; ++s)
    for (int i = 0; i < kWiiButtonCount; ++i)
      std::fprintf(f, "%s %.1s 0x%llx\n", kSetNames[s], kWiiButtons[i].name, static_cast<unsigned long long>(g_buttons[s][i]));
  std::fclose(f);
}

const char* HidButtonName(u64 mask) {
  if (mask == (HidNpadButton_B | HidNpadButton_Minus)) return "B or -";
  if (mask == HidNpadButton_AnySL || mask == HidNpadButton_LeftSL || mask == HidNpadButton_RightSL) return "SL";
  if (mask == HidNpadButton_AnySR || mask == HidNpadButton_LeftSR || mask == HidNpadButton_RightSR) return "SR";
  static const std::pair<u64, const char*> kNames[] = {
      {HidNpadButton_A, "A"}, {HidNpadButton_B, "B"}, {HidNpadButton_X, "X"}, {HidNpadButton_Y, "Y"},
      {HidNpadButton_StickL, "Stick click"}, {HidNpadButton_StickR, "Stick click"}, {HidNpadButton_L, "L"},
      {HidNpadButton_R, "R"}, {HidNpadButton_ZL, "ZL"}, {HidNpadButton_ZR, "ZR"}, {HidNpadButton_Plus, "+"},
      {HidNpadButton_Minus, "-"}, {HidNpadButton_Left, "Left"}, {HidNpadButton_Up, "Up"},
      {HidNpadButton_Right, "Right"}, {HidNpadButton_Down, "Down"}};
  for (const auto& [bit, name] : kNames)
    if (mask & bit) return name;
  return "(none)";
}

// controls.cfg is the player's own file: only the line for this key changes.
void SaveControlValue(const char* key, float value) {
  constexpr const char* kPath = "sdmc:/switch/wiisportsresort/controls.cfg";
  std::vector<std::string> lines;
  if (std::FILE* f = std::fopen(kPath, "r")) {
    char line[256];
    while (std::fgets(line, sizeof(line), f)) {
      char first[32] = "";
      if (std::sscanf(line, "%31s", first) == 1 && !std::strcmp(first, key)) continue;
      lines.emplace_back(line);
      if (lines.back().empty() || lines.back().back() != '\n') lines.back() += '\n';
    }
    std::fclose(f);
  }
  char line[64];
  std::snprintf(line, sizeof(line), "%s %.1f\n", key, value);
  lines.emplace_back(line);
  std::FILE* f = std::fopen(kPath, "w");
  if (!f) return;
  for (const std::string& l : lines) std::fputs(l.c_str(), f);
  std::fclose(f);
}

// Players menu (drawn by wsports_menu_ui.cpp): who plays and with what, picked on screen without SL + SR (many
// Joy-Cons have worn ones), the buttons each kind of controller gives the game, the pointer's speed, and whether a
// newer version is out. Every controller presses a button to appear in the list. It opens at start when two or
// more controllers are connected, and with a stick pressed together with + or - for 1.5 s. The game gets no
// buttons while it is open.
//   Players: left / right changes what a controller is: a player, or the Nunchuk of a player who holds the
//            opposite Joy-Con. X (down on a left Joy-Con) takes it off the list until it presses a button again.
//   Controls: up / down picks a row, left / right changes a value, A or a stick click asks for a new button.
//   Updates: A or a stick click looks for a newer version.
// L / ZL and R / ZR change the tab; + or - plays.
struct MenuEntry {
  Slot* slot = nullptr;
  int side = 0;   // LoneSide: 1 left Joy-Con, 2 right Joy-Con, 0 anything else
  int role = -1;  // kPlayer, or k >= 0: the Nunchuk of entry k
  int kind = kWsportsOther;
  uint32_t body = 0, buttons = 0;
};
constexpr int kPlayer = -1;
constexpr int kMenuEntries = kWsportsMenuEntries;
constexpr size_t kSlotCount = sizeof(g_slots) / sizeof(g_slots[0]);
std::atomic<bool> g_menuOpen{false};
std::array<MenuEntry, kMenuEntries> g_menu;
int g_menuCount = 0, g_menuActive = -1;
int g_menuTab = kWsportsTabPlayers, g_menuFocus = 0;
int g_menuCapture = -1;  // the Controls row waiting for its new button
u64 g_menuCaptureUntil = 0;
bool g_menuRemoved[kSlotCount] = {};
u64 g_menuLastStep = 0;
Mutex g_menuLock;  // the view is drawn on the GX thread
WsportsMenuView g_menuView;
u64 g_autoMenuUntil = 0, g_autoMenuChecked = 0;

// Controls tab rows: the Wii buttons, then the pointer's speed both ways, then defaults.
constexpr int kRowSpeedX = kWiiButtonCount, kRowSpeedY = kWiiButtonCount + 1, kRowDefaults = kWiiButtonCount + 2;
constexpr int kControlRows = kWiiButtonCount + 3;
constexpr float kDefaultYaw = 35.0f, kDefaultPitch = 25.0f;

// Controllers, not npads: a Joy-Con pair counts two. The console's own Joy-Cons count one.
int CountControllers() {
  int n = 0;
  for (uint32_t chan = 0; chan < kChannels; ++chan) {
    const u32 device = hidGetNpadDeviceType(NpadOf(chan));
    const int joyCons = ((device & HidDeviceTypeBits_JoyLeft) != 0) + ((device & HidDeviceTypeBits_JoyRight) != 0);
    n += joyCons != 0 ? joyCons : (device != 0 ? 1 : 0);
  }
  if (hidGetNpadStyleSet(HidNpadIdType_Handheld) & HidNpadStyleTag_NpadHandheld) ++n;
  return n;
}

int MenuKind(const Slot& s, int side) {
  if (s.npad == HidNpadIdType_Handheld) return kWsportsHandheld;
  if (padGetStyleSet(&s.pad) & HidNpadStyleTag_NpadFullKey) return kWsportsPro;
  return side == 1 ? kWsportsLeftJoyCon : side == 2 ? kWsportsRightJoyCon : kWsportsOther;
}

const char* MenuName(const MenuEntry& e) {
  switch (e.kind) {
    case kWsportsHandheld: return "Console (handheld)";
    case kWsportsPro: return "Pro Controller";
    case kWsportsLeftJoyCon: return "Left Joy-Con";
    case kWsportsRightJoyCon: return "Right Joy-Con";
    default: return "Controller";
  }
}

// The colours the controller reports, so the menu draws it as it looks.
void ReadColours(MenuEntry& e) {
  HidNpadControllerColor left{}, right{}, single{};
  if (e.kind != kWsportsPro && R_SUCCEEDED(hidGetNpadControllerColorSplit(e.slot->npad, &left, &right))) {
    const HidNpadControllerColor& mine = e.kind == kWsportsRightJoyCon ? right : left;
    if (e.kind == kWsportsHandheld) {
      e.body = left.main;
      e.buttons = right.main;
    } else {
      e.body = mine.main;
      e.buttons = mine.sub;
    }
    if (e.body != 0) return;
  }
  if (R_SUCCEEDED(hidGetNpadControllerColorSingle(e.slot->npad, &single))) {
    e.body = single.main;
    e.buttons = single.sub;
  }
}

int MenuPlayers() {
  int n = 0;
  for (int i = 0; i < g_menuCount; ++i) n += g_menu[i].role == kPlayer;
  return n;
}

// Player numbers follow the list order, as the channels are claimed in that order.
int MenuPlayerNumber(int entry) {
  int n = 0;
  for (int i = 0; i <= entry; ++i) n += g_menu[i].role == kPlayer;
  return n;
}

int MenuIndexOf(const Slot* s) {
  for (int i = 0; i < g_menuCount; ++i)
    if (g_menu[i].slot == s) return i;
  return -1;
}

void RemoveMenuEntry(int index) {
  for (int i = index; i + 1 < g_menuCount; ++i) g_menu[i] = g_menu[i + 1];
  --g_menuCount;
  for (int i = 0; i < g_menuCount; ++i) {
    if (g_menu[i].role == index) g_menu[i].role = kPlayer;
    else if (g_menu[i].role > index) --g_menu[i].role;
  }
  if (g_menuActive >= g_menuCount) g_menuActive = g_menuCount - 1;
}

// What entry `index` can be: a player, then the Nunchuk of each player it can complete (the opposite Joy-Con,
// nobody's Nunchuk yet).
int MenuOptions(int index, int* options) {
  const MenuEntry& e = g_menu[index];
  int count = 0;
  options[count++] = kPlayer;
  for (int j = 0; j < g_menuCount; ++j) {
    const MenuEntry& other = g_menu[j];
    if (j == index || other.role != kPlayer || e.side == 0 || other.side != 3 - e.side) continue;
    bool taken = false;
    for (int k = 0; k < g_menuCount; ++k) taken = taken || (k != index && g_menu[k].role == j);
    if (!taken) options[count++] = j;
  }
  return count;
}

void CycleMenuRole(int index, int direction) {
  MenuEntry& e = g_menu[index];
  int options[kMenuEntries + 1];
  const int count = MenuOptions(index, options);
  int at = 0;
  while (at < count && options[at] != e.role) ++at;
  if (at == count) at = 0;
  for (int tries = 0; tries < count; ++tries) {
    at = (at + direction + count) % count;
    if (options[at] != kPlayer || e.role == kPlayer || MenuPlayers() < static_cast<int>(kChannels)) break;
  }
  if (options[at] == kPlayer && e.role != kPlayer && MenuPlayers() >= static_cast<int>(kChannels)) return;  // four already
  if (e.role == kPlayer && options[at] != kPlayer) {
    for (int k = 0; k < g_menuCount; ++k)
      if (g_menu[k].role == index) g_menu[k].role = kPlayer;  // its Nunchuk becomes a player of its own
  }
  e.role = options[at];
}

int MenuButtonSet() {
  return g_menuActive >= 0 && g_menu[g_menuActive].kind == kWsportsLeftJoyCon ? kLeftSet : kRightSet;
}

int SpeedPercent(float degrees, float standard) { return static_cast<int>(std::lround(standard * 100.0f / degrees)); }

void AdjustSpeed(bool sideways, int direction) {
  float& degrees = sideways ? g_settings.pointerYaw : g_settings.pointerPitch;
  const float standard = sideways ? kDefaultYaw : kDefaultPitch;
  const int percent = std::clamp(SpeedPercent(degrees, standard) / 10 * 10 + direction * 10, 30, 300);
  degrees = standard * 100.0f / percent;
  SaveControlValue(sideways ? "pointer_yaw" : "pointer_pitch", degrees);
}

// The button just pressed becomes the focused Wii button. A Wii button that had it gets this one's old button.
void CaptureButton(u64 down) {
  const int set = MenuButtonSet(), row = g_menuCapture;
  const u64 mask = down & (~down + 1);  // one button
  const u64 old = g_buttons[set][row];
  for (int i = 0; i < kWiiButtonCount; ++i) {
    if (i == row || !(g_buttons[set][i] & mask)) continue;
    g_buttons[set][i] &= ~mask;
    if (g_buttons[set][i] == 0) g_buttons[set][i] = old;
  }
  g_buttons[set][row] = mask;
  g_menuCapture = -1;
  SaveButtons();
  std::fprintf(stderr, "[wiimote] menu: %s set, Wii %s is 0x%llx\n", kSetNames[set], kWiiButtons[row].name,
               static_cast<unsigned long long>(mask));
}

void ControlsInput(int direction, int vertical, bool action) {
  if (vertical) g_menuFocus = (g_menuFocus + vertical + kControlRows) % kControlRows;
  if (g_menuFocus == kRowSpeedX || g_menuFocus == kRowSpeedY) {
    if (direction) AdjustSpeed(g_menuFocus == kRowSpeedX, direction);
  } else if (g_menuFocus == kRowDefaults) {
    if (action) {
      const int set = MenuButtonSet();
      std::memcpy(g_buttons[set], kDefaultButtons[set], sizeof(g_buttons[set]));
      SaveButtons();
      if (g_settings.pointerYaw != kDefaultYaw) SaveControlValue("pointer_yaw", g_settings.pointerYaw = kDefaultYaw);
      if (g_settings.pointerPitch != kDefaultPitch) SaveControlValue("pointer_pitch", g_settings.pointerPitch = kDefaultPitch);
    }
  } else if (action) {
    g_menuCapture = g_menuFocus;
    g_menuCaptureUntil = armGetSystemTick() + armNsToTicks(5'000'000'000);
  }
}

// Handheld GPU, picked in the menu's Console tab (controls.cfg gpu_handheld 0 = the game's default, which perf_switch.cpp
// sets to 460.8 since 1.1, or 307, 384 or 460). These are Nintendo's
// own handheld performance configurations, set through apm as KartPadNX 0.6.0 does (KawaiiBunga, GPL-3):
// 0x00020003 is the default (CPU 1020, GPU 307.2, memory 1331.2 MHz), 0x00020004 the same with the GPU at 384,
// 0x92220008 with it at 460.8. Docked uses another configuration and is not touched. sys-clk, Horizon-OC and
// similar tools can still change the clocks on top.
constexpr u32 kApmHandheldDefault = 0x00020003u, kApmHandheld384 = 0x00020004u, kApmHandheld460 = 0x92220008u;
bool g_apmReady = false, g_apmChanged = false;
Result g_apmResult = 0;

void RestoreGpuProfile() {
  if (g_apmChanged) apmSetPerformanceConfiguration(ApmPerformanceMode_Normal, kApmHandheldDefault);
}

void ApplyGpuProfile(const char* why) {
  if (!g_apmReady) {
    g_apmResult = apmInitialize();
    if (R_FAILED(g_apmResult)) {
      std::fprintf(stderr, "[clk] apm unavailable: rc=0x%x\n", g_apmResult);
      return;
    }
    g_apmReady = true;
    std::atexit(RestoreGpuProfile);
  }
  const int mhz = g_settings.gpuHandheld;
  if (mhz != 307 && mhz != 384 && mhz != 460) return;  // the game's default: perf_switch.cpp's own profile
  const u32 config = mhz == 460 ? kApmHandheld460 : mhz == 384 ? kApmHandheld384 : kApmHandheldDefault;
  g_apmResult = apmSetPerformanceConfiguration(ApmPerformanceMode_Normal, config);
  if (R_SUCCEEDED(g_apmResult)) g_apmChanged = true;
  std::fprintf(stderr, "[clk] handheld profile 0x%08x (GPU %d, %s): rc=0x%x\n", config, mhz ? mhz : 307, why, g_apmResult);
}

// The clocks right now, read at most twice a second while the Console tab is open.
struct Clocks {
  u32 cpu = 0, gpu = 0, emc = 0, config = 0;
  bool handheld = true;
};
Clocks ReadClocks() {
  static Clocks last;
  static u64 when = 0;
  const u64 now = armGetSystemTick();
  if (when != 0 && armTicksToNs(now - when) < 500'000'000) return last;
  when = now;
  if (R_SUCCEEDED(clkrstInitialize())) {
    const auto mhz = [](PcvModuleId id) {
      ClkrstSession s;
      u32 hz = 0;
      if (R_SUCCEEDED(clkrstOpenSession(&s, id, 3))) {
        clkrstGetClockRate(&s, &hz);
        clkrstCloseSession(&s);
      }
      return hz / 1000000u;
    };
    last.cpu = mhz(PcvModuleId_CpuBus);
    last.gpu = mhz(PcvModuleId_GPU);
    last.emc = mhz(PcvModuleId_EMC);
    clkrstExit();
  }
  last.config = 0;
  if (g_apmReady) apmGetPerformanceConfiguration(ApmPerformanceMode_Normal, &last.config);
  last.handheld = appletGetOperationMode() == AppletOperationMode_Handheld;
  return last;
}

// CPU, picked in the same tab (controls.cfg cpu_mhz 0, 1224 or 1428): set through clkrst, checked once a second
// because the system puts its own rate back (a profile change, the boot boost ending, waking up). It is only
// raised: a tool that set it higher keeps its rate. Standard puts 1020 back if this set it.
ClkrstSession g_cpuSession;
bool g_cpuSessionOk = false, g_cpuSessionFailed = false;
u32 g_cpuSetHz = 0;  // the rate this set last, 0 none

void SetCpuHz(u32 hz, const char* why) {
  const Result rc = clkrstSetClockRate(&g_cpuSession, hz);
  u32 now = 0;
  clkrstGetClockRate(&g_cpuSession, &now);
  std::fprintf(stderr, "[clk] cpu %u MHz (%s): rc=0x%x, now %u MHz\n", hz / 1000000u, why, rc, now / 1000000u);
  g_cpuSetHz = hz == 1020000000u ? 0 : now;
}

void RestoreCpu() {
  if (g_cpuSessionOk && g_cpuSetHz != 0) clkrstSetClockRate(&g_cpuSession, 1020000000u);
}

void WatchClocks(u64 now) {
  static u64 last = 0;
  if (last != 0 && armTicksToNs(now - last) < 1'000'000'000) return;
  last = now;
  const int want = g_settings.cpuMhz;
  if ((want != 1224 && want != 1428 && g_cpuSetHz == 0) || g_cpuSessionFailed) return;
  if (!g_cpuSessionOk) {
    const Result rc = clkrstInitialize();
    if (R_FAILED(rc) || R_FAILED(clkrstOpenSession(&g_cpuSession, PcvModuleId_CpuBus, 3))) {
      std::fprintf(stderr, "[clk] cpu: clkrst unavailable (0x%x)\n", rc);
      g_cpuSessionFailed = true;
      return;
    }
    g_cpuSessionOk = true;
    std::atexit(RestoreCpu);
  }
  u32 hz = 0;
  if (R_FAILED(clkrstGetClockRate(&g_cpuSession, &hz))) return;
  if (want != 1224 && want != 1428) {
    if (hz == g_cpuSetHz) SetCpuHz(1020000000u, "standard again");
    g_cpuSetHz = 0;
    return;
  }
  const u32 target = static_cast<u32>(want) * 1000000u;
  if (hz + 1000000u < target || (g_cpuSetHz != 0 && hz == g_cpuSetHz && hz != target)) SetCpuHz(target, "menu choice");
}

void ConsoleInput(int direction, int vertical) {
  if (vertical) g_menuFocus = (g_menuFocus + vertical + 2) % 2;
  if (!direction) return;
  const bool cpu = g_menuFocus == 1;
  static const int kGpu[4] = {0, 307, 384, 460}, kCpu[3] = {0, 1224, 1428};
  const int* choices = cpu ? kCpu : kGpu;
  const int count = cpu ? 3 : 4;
  int& value = cpu ? g_settings.cpuMhz : g_settings.gpuHandheld;
  int at = 0;
  while (at < count && choices[at] != value) ++at;
  if (at == count) at = 0;
  value = choices[(at + direction + count) % count];
  SaveControlValue(cpu ? "cpu_mhz" : "gpu_handheld", static_cast<float>(value));
  if (cpu) WatchClocks(armGetSystemTick() + armNsToTicks(2'000'000'000));  // at once, not in a second
  else ApplyGpuProfile("menu");
}

void Row(WsportsMenuView& v, const char* label, const char* value, bool adjustable = false, bool action = false) {
  if (v.rowCount >= kWsportsMenuRows) return;
  WsportsMenuRow& r = v.rows[v.rowCount++];
  std::snprintf(r.label, sizeof(r.label), "%s", label);
  std::snprintf(r.value, sizeof(r.value), "%s", value);
  r.adjustable = adjustable;
  r.action = action;
}

void RebuildMenuView() {
  WsportsMenuView v;
  v.open = true;
  v.tab = g_menuTab;
  v.active = g_menuActive;
  v.count = g_menuCount;
  v.players = MenuPlayers();
  for (int i = 0; i < g_menuCount; ++i) {
    const MenuEntry& e = g_menu[i];
    WsportsMenuEntry& out = v.entries[i];
    out.kind = e.kind;
    out.body = e.body;
    out.buttons = e.buttons;
    out.role = e.role;
    out.player = e.role == kPlayer ? MenuPlayerNumber(i) : 0;
  }
  const bool left = g_menuActive >= 0 && g_menu[g_menuActive].kind == kWsportsLeftJoyCon;
  const char* play = left ? "-: play" : "+: play";
  const char* act = left ? "Stick click" : "A";
  if (g_menuTab == kWsportsTabPlayers) {
    std::snprintf(v.heading, sizeof(v.heading), "%s", "Press a button on each controller");
    std::snprintf(v.help, sizeof(v.help), "Left/Right: what it is    %s: remove    L/R: tabs    %s",
                  left ? "Down" : "X", v.players > 0 ? play : "+: play (needs a player)");
  } else if (g_menuTab == kWsportsTabControls) {
    const int set = MenuButtonSet();
    std::snprintf(v.heading, sizeof(v.heading), "%s",
                  set == kLeftSet ? "Buttons of a left Joy-Con" : "Buttons of a right Joy-Con, Pro Controller or the console");
    for (int i = 0; i < kWiiButtonCount; ++i) {
      char label[40];
      std::snprintf(label, sizeof(label), "Wii %s", kWiiButtons[i].name);
      Row(v, label, g_menuCapture == i ? "press a button..." : HidButtonName(g_buttons[set][i]), false, true);
    }
    char value[16];
    std::snprintf(value, sizeof(value), "%d %%", SpeedPercent(g_settings.pointerYaw, kDefaultYaw));
    Row(v, "Pointer speed, sideways", value, true);
    std::snprintf(value, sizeof(value), "%d %%", SpeedPercent(g_settings.pointerPitch, kDefaultPitch));
    Row(v, "Pointer speed, up and down", value, true);
    Row(v, "Back to the standard buttons", "", false, true);
    v.focus = g_menuFocus;
    v.capturing = g_menuCapture >= 0;
    if (v.capturing) std::snprintf(v.help, sizeof(v.help), "%s", "Press the new button on this controller");
    else std::snprintf(v.help, sizeof(v.help), "Up/Down: pick    %s: change    Left/Right: adjust    L/R: tabs    %s", act, play);
  } else if (g_menuTab == kWsportsTabConsole) {
    const Clocks c = ReadClocks();
    std::snprintf(v.heading, sizeof(v.heading), "%s", "Console speed");
    const int mhz = g_settings.gpuHandheld;
    Row(v, "Handheld GPU", mhz == 460 ? "460 MHz" : mhz == 384 ? "384 MHz" : mhz == 307 ? "307 MHz" : "Game default", true);
    const int cpu = g_settings.cpuMhz;
    Row(v, "CPU", cpu == 1428 ? "1428 MHz" : cpu == 1224 ? "1224 MHz" : "Standard (1020 MHz)", true);
    char value[40];
    Row(v, "Playing", c.handheld ? "handheld" : "docked (not changed)");
    std::snprintf(value, sizeof(value), "%u MHz", c.cpu);
    Row(v, "CPU now", c.cpu ? value : "unknown");
    std::snprintf(value, sizeof(value), "%u MHz", c.gpu);
    Row(v, "GPU now", c.gpu ? value : "unknown");
    std::snprintf(value, sizeof(value), "%u MHz", c.emc);
    Row(v, "Memory now", c.emc ? value : "unknown");
    if (R_FAILED(g_apmResult)) {
      std::snprintf(value, sizeof(value), "refused (0x%x)", g_apmResult);
      Row(v, "Last change", value);
    }
    Row(v, "The GPU choices are retail speeds.", "");
    Row(v, "A faster CPU uses more battery.", "");
    Row(v, "sys-clk or Horizon-OC can override it.", "");
    v.focus = g_menuFocus;
    std::snprintf(v.help, sizeof(v.help), "Up/Down: pick    Left/Right: change    L/R: tabs    %s", play);
  } else {
    char installed[32], newest[32], notes[160];
    const int state = WsportsUpdateInfo(installed, newest, notes, sizeof(notes));
    std::snprintf(v.heading, sizeof(v.heading), "%s", "Updates");
    Row(v, "Installed", installed[0] ? installed : "unknown");
    const char* status = state == kWsportsUpdateChecking ? "checking..."
                         : state == kWsportsUpdateFailed ? "no connection"
                         : newest[0]                     ? newest
                                                         : "not checked yet";
    Row(v, "Newest", status);
    unsigned a[3] = {0}, b[3] = {0};
    std::sscanf(newest, "%u.%u.%u", &a[0], &a[1], &a[2]);
    std::sscanf(installed, "%u.%u.%u", &b[0], &b[1], &b[2]);
    bool newer = false;
    for (int i = 0; i < 3 && newest[0] && installed[0]; ++i)
      if (a[i] != b[i]) {
        newer = a[i] > b[i];
        break;
      }
    if (state == kWsportsUpdateDone)
      Row(v, newer ? "A new version is out" : "Up to date", newer ? "open the launcher to update" : "");
    // What's new, a row a line, broken between words.
    for (const char* rest = notes; *rest && v.rowCount < kWsportsMenuRows - 1;) {
      size_t take = std::strlen(rest);
      if (take > 39) {
        take = 39;
        while (take > 0 && rest[take] != ' ') --take;
        if (take == 0) take = 39;
      }
      char part[40];
      std::snprintf(part, sizeof(part), "%.*s", static_cast<int>(take), rest);
      Row(v, rest == notes ? "What's new" : "", part);
      rest += take;
      while (*rest == ' ') ++rest;
    }
    Row(v, "Check for updates", "", false, true);
    v.focus = v.rowCount - 1;
    std::snprintf(v.help, sizeof(v.help), "%s: check now    L/R: tabs    %s", act, play);
  }
  mutexLock(&g_menuLock);
  g_menuView = v;
  mutexUnlock(&g_menuLock);
}

// The list the menu applied last, so opening it again starts from it instead of from nothing.
struct KeptEntry {
  HidNpadIdType npad;
  int side, role, kind;
  uint32_t body, buttons;
};
KeptEntry g_kept[kMenuEntries];
int g_keptCount = 0;

Slot* SlotOf(HidNpadIdType npad) {
  for (Slot& s : g_slots)
    if (s.npad == npad) return &s;
  return nullptr;
}

// After the split each Joy-Con of a pair is on its own npad again: the kept side where the pair was, the
// other where the split sent it.
void RestoreKeptEntries() {
  int map[kMenuEntries];
  for (int i = 0; i < g_keptCount; ++i) {
    const KeptEntry& k = g_kept[i];
    map[i] = -1;
    HidNpadIdType npad = k.npad;
    const int ch = static_cast<int>(npad) - static_cast<int>(HidNpadIdType_No1);
    const bool paired = k.role >= 0 || [&] {
      for (int j = 0; j < g_keptCount; ++j)
        if (g_kept[j].role == i) return true;
      return false;
    }();
    if (paired && ch >= 0 && ch < static_cast<int>(kChannels)) {
      const int keptSide = g_splitKept[ch] == HidNpadJoyDeviceType_Right ? 2 : 1;
      if (k.side != keptSide) npad = g_splitDest[ch];
    }
    Slot* s = SlotOf(npad);
    if (!s || g_menuCount >= kMenuEntries) continue;
    const u32 device = hidGetNpadDeviceType(npad);
    if (device == 0 && npad != HidNpadIdType_Handheld) continue;  // gone since
    MenuEntry& e = g_menu[g_menuCount];
    e = MenuEntry{};
    e.slot = s;
    e.side = k.side;
    e.kind = k.kind;
    e.body = k.body;
    e.buttons = k.buttons;
    e.role = k.role >= 0 && k.role < i && map[k.role] >= 0 ? map[k.role] : kPlayer;
    map[i] = g_menuCount++;
  }
  std::fprintf(stderr, "[wiimote] menu: %d of %d controllers kept from last time\n", g_menuCount, g_keptCount);
}

void OpenPlayerMenu() {
  if (g_menuOpen) return;
  SplitJoyCons();
  for (Slot& s : g_slots) {
    s.taken = false;
    s.ignored = false;
    s.railStart = 0;
  }
  for (Channel& c : g_channels) c.claimed = false;
  g_grip = Grip::Single;
  SaveGrip(Grip::Single);
  ++g_assignment;
  Settle();
  g_menuCount = 0;
  g_menuActive = -1;
  g_menuTab = kWsportsTabPlayers;
  g_menuFocus = 0;
  g_menuCapture = -1;
  if (g_keptCount > 0) RestoreKeptEntries();  // players taken off last time stay off
  else
    for (bool& removed : g_menuRemoved) removed = false;
  g_autoMenuUntil = 0;
  RebuildMenuView();
  g_menuOpen = true;
  std::fprintf(stderr, "[wiimote] player menu opened (%d controllers)\n", CountControllers());
}

void ApplyPlayerMenu() {
  g_keptCount = 0;
  for (int i = 0; i < g_menuCount; ++i) {
    const MenuEntry& e = g_menu[i];
    g_kept[g_keptCount++] = KeptEntry{e.slot->npad, e.side, e.role, e.kind, e.body, e.buttons};
  }
  // Pairs first: the Nunchuk half moves onto its player's npad.
  for (int i = 0; i < g_menuCount; ++i) {
    const MenuEntry& e = g_menu[i];
    if (e.role < 0) continue;
    Slot& remote = *g_menu[e.role].slot;
    Slot& half = *e.slot;
    Result rc = hidMergeSingleJoyAsDualJoy(remote.npad, half.npad);
    if (R_FAILED(rc)) {
      hidSetNpadJoyAssignmentModeDual(remote.npad);
      hidSetNpadJoyAssignmentModeDual(half.npad);
      rc = hidMergeSingleJoyAsDualJoy(remote.npad, half.npad);
    }
    std::fprintf(stderr, "[wiimote] menu: npad %d is the Nunchuk of npad %d: rc=0x%x\n", static_cast<int>(half.npad),
                 static_cast<int>(remote.npad), rc);
  }
  for (size_t i = 0; i < kSlotCount; ++i) {
    g_slots[i].taken = false;
    g_slots[i].ignored = g_menuRemoved[i];  // taken off the list: pressing a button later does not join
  }
  for (Channel& c : g_channels) c.claimed = false;
  for (int i = 0; i < g_menuCount; ++i)
    if (g_menu[i].role == kPlayer) ClaimChannel(*g_menu[i].slot);
  Settle();
  ++g_assignment;
  g_menuOpen = false;
  mutexLock(&g_menuLock);
  g_menuView.open = false;
  mutexUnlock(&g_menuLock);
  SetToast(kChannels, "Hold + for 1.5 s: players menu");
  std::fprintf(stderr, "[wiimote] player menu closed: %d player(s)\n", MenuPlayers());
}

void MenuStep() {
  const u64 now = armGetSystemTick();
  if (g_menuLastStep != 0 && armTicksToNs(now - g_menuLastStep) < 8'000'000) return;  // once a frame
  g_menuLastStep = now;
  for (Slot& s : g_slots) {
    if (!s.ready) {
      padInitialize(&s.pad, s.npad);
      s.ready = true;
    }
    padUpdate(&s.pad);
  }
  if (now < g_settleUntil) return;  // Joy-Cons are still being split
  bool confirm = false;
  for (int i = 0; i < g_menuCount;) {
    if (padIsConnected(&g_menu[i].slot->pad)) {
      ++i;
      continue;
    }
    if (i == g_menuActive) g_menuCapture = -1;
    RemoveMenuEntry(i);
  }
  if (g_menuCapture >= 0 && now > g_menuCaptureUntil) g_menuCapture = -1;
  constexpr u64 kConfirm = HidNpadButton_Plus | HidNpadButton_Minus;
  constexpr u64 kLeft = HidNpadButton_Left | HidNpadButton_StickLLeft | HidNpadButton_StickRLeft;
  constexpr u64 kRight = HidNpadButton_Right | HidNpadButton_StickLRight | HidNpadButton_StickRRight;
  constexpr u64 kUp = HidNpadButton_Up | HidNpadButton_StickLUp | HidNpadButton_StickRUp;
  constexpr u64 kDown = HidNpadButton_Down | HidNpadButton_StickLDown | HidNpadButton_StickRDown;
  constexpr u64 kAction = HidNpadButton_A | HidNpadButton_StickL | HidNpadButton_StickR;
  constexpr u64 kPrevTab = HidNpadButton_L | HidNpadButton_ZL, kNextTab = HidNpadButton_R | HidNpadButton_ZR;
  for (size_t si = 0; si < kSlotCount; ++si) {
    Slot& s = g_slots[si];
    if (!padIsConnected(&s.pad)) continue;
    const u64 down = padGetButtonsDown(&s.pad);
    if (!down) continue;
    const int index = MenuIndexOf(&s);
    if (index < 0) {
      if (!(down & ~(kStickMoves | kConfirm)) || g_menuCount >= kMenuEntries) continue;
      MenuEntry& e = g_menu[g_menuCount];
      e = MenuEntry{};
      e.slot = &s;
      e.side = LoneSide(s.pad);
      e.kind = MenuKind(s, e.side);
      e.role = kPlayer;
      ReadColours(e);
      if (MenuPlayers() >= static_cast<int>(kChannels)) {  // four players: it can only be a Nunchuk
        int options[kMenuEntries + 1];
        ++g_menuCount;
        if (MenuOptions(g_menuCount - 1, options) < 2) {
          --g_menuCount;
          continue;
        }
        e.role = options[1];
      } else {
        ++g_menuCount;
      }
      g_menuActive = g_menuCount - 1;
      g_menuRemoved[si] = false;
      std::fprintf(stderr, "[wiimote] menu: npad %d listed (%s, colour 0x%08x)\n", static_cast<int>(s.npad), MenuName(e), e.body);
      continue;
    }
    if (g_menuCapture >= 0) {  // only the controller being set up, and any button it has
      if (index == g_menuActive && (down & ~kStickMoves)) CaptureButton(down & ~kStickMoves);
      continue;
    }
    g_menuActive = index;
    if (down & kConfirm) {
      confirm = true;
      continue;
    }
    if (down & (kPrevTab | kNextTab)) {
      g_menuTab = (g_menuTab + ((down & kNextTab) ? 1 : kWsportsTabCount - 1)) % kWsportsTabCount;
      g_menuFocus = 0;
      continue;
    }
    const int direction = (down & kRight) ? 1 : (down & kLeft) ? -1 : 0;
    const int vertical = (down & kDown) ? 1 : (down & kUp) ? -1 : 0;
    const bool action = down & kAction;
    if (g_menuTab == kWsportsTabPlayers) {
      const bool left = g_menu[index].kind == kWsportsLeftJoyCon;
      if ((down & HidNpadButton_X) || (left && (down & HidNpadButton_Down))) {
        std::fprintf(stderr, "[wiimote] menu: npad %d taken off the list\n", static_cast<int>(s.npad));
        g_menuRemoved[si] = true;
        RemoveMenuEntry(index);
      } else if (direction) {
        CycleMenuRole(index, direction);
      }
    } else if (g_menuTab == kWsportsTabControls) {
      ControlsInput(direction, vertical, action);
    } else if (g_menuTab == kWsportsTabConsole) {
      ConsoleInput(direction, vertical);
    } else if (action) {
      WsportsUpdateCheck();
    }
  }
  if (confirm && MenuPlayers() > 0) {
    ApplyPlayerMenu();
    return;
  }
  RebuildMenuView();
}

// At start the controllers may not be reported yet, so the count is looked at for a few seconds.
void WatchAutoMenu(u64 now) {
  if (g_autoMenuUntil == 0 || g_menuOpen) return;
  if (now >= g_autoMenuUntil) {
    g_autoMenuUntil = 0;
    return;
  }
  if (g_autoMenuChecked != 0 && armTicksToNs(now - g_autoMenuChecked) < 250'000'000) return;
  g_autoMenuChecked = now;
  if (CountControllers() >= 2) OpenPlayerMenu();
}

// Assigning controllers is a stick pressed together with + or - for 1.5 s, on whatever controller the
// player holds (each Joy-Con has one of the two). A stick alone switched grips by accident in run61:
// gripping a Joy-Con hard clicks its stick.
//
// Shorter: hold the button that gives the game + (its pause) for 1.5 s. A stick click after + opened it before,
// but a stick click also recentres the pointer.
void WatchPauseShortcut(Channel& c, u64 held, u64 now) {
  const u64 down = held & ~c.prevHeld;
  c.prevHeld = held;
  constexpr u64 kSticks = HidNpadButton_StickL | HidNpadButton_StickR;
  const u64 plus = g_buttons[c.remoteIsLeft ? kLeftSet : kRightSet][4];  // kWiiButtons[4] is +
  if (!(held & plus) || (held & kSticks)) {  // a stick with it is the older shortcut, watched below
    c.menuHintUntil = 0;
    return;
  }
  if (down & plus) {
    c.menuHintUntil = now + armNsToTicks(1'500'000'000);
    SetToast(kChannels, "Keep holding + for the players menu");
    return;
  }
  if (c.menuHintUntil != 0 && now >= c.menuHintUntil) {
    c.menuHintUntil = 0;
    std::fprintf(stderr, "[wiimote] players menu from holding + on npad %d\n", static_cast<int>(c.npad));
    OpenPlayerMenu();
  }
}

void WatchSelectorButton(Channel& c, u64 held, u64 now) {
  WatchPauseShortcut(c, held, now);
  if (!(held & (HidNpadButton_StickL | HidNpadButton_StickR)) || !(held & (HidNpadButton_Plus | HidNpadButton_Minus))) {
    c.stickPressStart = 0;
    c.stickPressUsed = false;
    return;
  }
  if (c.stickPressStart == 0) c.stickPressStart = now;
  if (!c.stickPressUsed && armTicksToNs(now - c.stickPressStart) >= 1'500'000'000) {
    c.stickPressUsed = true;
    std::fprintf(stderr, "[wiimote] grip shortcut on npad %d: held 0x%llx\n", static_cast<int>(c.npad),
                 static_cast<unsigned long long>(held));
    OpenPlayerMenu();
  }
}

// What the sport's controller check asks for (NoteExtensionCheck_HLE): 0 nothing on the MotionPlus,
// 1 the Nunchuk, 2 either. With one Joy-Con a needed Nunchuk is emulated, or the sport would not start.
std::atomic<uint32_t> g_extensionNeed{0};
bool NunchukShown(const Channel& c) {
  const uint32_t need = g_extensionNeed.load(std::memory_order_relaxed);
  return need == 1 || (need == 2 && c.hasNunchuk);
}

uint32_t MapButtons(const Channel& c, u64 held) {
  uint32_t out = 0;
  const auto map = [&](u64 mask, uint32_t button) {
    if (held & mask) out |= button;
  };
  // The players menu's Controls tab sets these (g_buttons, buttons.cfg).
  const u64* buttons = g_buttons[c.remoteIsLeft ? kLeftSet : kRightSet];
  for (int i = 0; i < kWiiButtonCount; ++i) map(buttons[i], kWiiButtons[i].bit);
  if (!c.remoteIsLeft) {
    if (c.style & (HidNpadStyleTag_NpadFullKey | HidNpadStyleTag_NpadHandheld | HidNpadStyleTag_NpadJoyDual)) {
      map(HidNpadButton_Up, kBtnUp);
      map(HidNpadButton_Down, kBtnDown);
      map(HidNpadButton_Left, kBtnLeft);
      map(HidNpadButton_Right, kBtnRight);
    }
  }
  if (NunchukShown(c) && !c.hasNunchuk) {  // the Nunchuk is emulated on the same Joy-Con
    map(c.remoteIsLeft ? HidNpadButton_L : HidNpadButton_R, kBtnZ);
    map(HidNpadButton_AnySR, kBtnC);
  }
  // Without a D-pad on this Joy-Con the stick drives the remote's.
  const bool nunchuk = NunchukShown(c) && c.hasNunchuk;
  if (held & (HidNpadButton_StickLUp | HidNpadButton_StickRUp)) out |= (nunchuk ? 0 : kBtnUp);
  if (held & (HidNpadButton_StickLDown | HidNpadButton_StickRDown)) out |= (nunchuk ? 0 : kBtnDown);
  if (held & (HidNpadButton_StickLLeft | HidNpadButton_StickRLeft)) out |= (nunchuk ? 0 : kBtnLeft);
  if (held & (HidNpadButton_StickLRight | HidNpadButton_StickRRight)) out |= (nunchuk ? 0 : kBtnRight);
  return out;
}

// The pointer turns with the room, not with the Joy-Con: left is left however the hand is rolled. `up` follows
// the gyro and is pulled to gravity whenever the hand is calm. With the tip near vertical there is no such left
// and right, and the Joy-Con's own axes are used.
void AimPointer(Channel& c, const HidVector& rate, const HidVector& acc, int flip, float dt) {
  Vec& up = c.up;
  const float k = dt * 6.2831853f, g = std::sqrt(acc.x * acc.x + acc.y * acc.y + acc.z * acc.z);
  up = {up.x + (up.y * rate.z - up.z * rate.y) * k, up.y + (up.z * rate.x - up.x * rate.z) * k,
        up.z + (up.x * rate.y - up.y * rate.x) * k};
  if (g > 0.3f) {
    const float pull = c.upReady ? std::max(0.0f, 1.0f - std::fabs(g - 1.0f) * 5.0f) * 0.02f : 1.0f;
    up = {up.x + (-acc.x / g - up.x) * pull, up.y + (-acc.y / g - up.y) * pull, up.z + (-acc.z / g - up.z) * pull};
    c.upReady = true;
  }
  const float length = std::max(Len(up), 0.01f);
  up = {up.x / length, up.y / length, up.z / length};
  const float flat = std::sqrt(up.x * up.x + up.z * up.z), room = std::clamp((flat - 0.35f) * 4.0f, 0.0f, 1.0f);
  const float yawRoom = rate.x * up.x + rate.y * up.y + rate.z * up.z;
  const float pitchRoom = (rate.x * up.z - rate.z * up.x) / std::max(flat, 0.01f);
  float yawLeft = rate.z + (yawRoom - rate.z) * room, pitchUp = rate.x + (pitchRoom - rate.x) * room;
  if (flip & 1) pitchUp = -pitchUp;
  if (flip & 2) yawLeft = -yawLeft;
  c.posX -= yawLeft * 360.0f * dt / g_settings.pointerYaw;
  c.posY -= pitchUp * 360.0f * dt / g_settings.pointerPitch;
  // A swing leaves the screen and comes back to where it was. Stopping the pointer at the edge, as before,
  // moved its centre every time. If the hand stays outside, the edge comes to it within a second.
  c.posX = std::clamp(c.posX, -5.0f, 5.0f);
  c.posY = std::clamp(c.posY, -5.0f, 5.0f);
  if (std::fabs(rate.x) + std::fabs(rate.y) + std::fabs(rate.z) < 0.12f) {
    const auto ease = [dt](float& p) {
      const float edge = std::clamp(p, -1.05f, 1.05f);
      p += (edge - p) * std::min(dt * 1.5f, 1.0f);
    };
    ease(c.posX);
    ease(c.posY);
  }
}

// One batch per game frame, so every reader of a frame gets the same samples. Timed on the system
// clock: this runtime's GX frame counter does not advance on Switch.
// Autopilot: sdmc:/switch/wiisportsresort/wsports_script.txt plays a Wii Remote with a Nunchuk on channel 0.
// Each line is "seconds x y buttons", buttons in hex, held until the next line; bit 16 is a punch.
// The clock stops while the game loads, so a script timed anywhere works on a slower machine, and the
// reads go through the normal status path with several samples a frame, as real Joy-Cons do.
// A sdmc:/switch/wiisportsresort/wsports_motion.bin (recorded with record_motion 1) replaces the synthetic punch.
struct ScriptStep { float time, x, y; uint32_t buttons; };
ScriptStep g_script[1024];
uint32_t g_scriptLength = 0, g_scriptIndex = 0;
float g_scriptClock = 0;
u64 g_scriptTick = 0, g_punchStart = 0;
bool g_scriptDone = false;

struct MotionFrame { Vec acc, nunchuk; };
std::vector<MotionFrame> g_motion;
size_t g_motionCursor = 0;
std::FILE* g_motionOut = nullptr;

void LoadScript() {
  std::FILE* f = std::fopen("sdmc:/switch/wiisportsresort/wsports_script.txt", "r");
  if (!f) return;
  ScriptStep s{};
  while (g_scriptLength < 1024 && std::fscanf(f, "%f %f %f %x", &s.time, &s.x, &s.y, &s.buttons) == 4)
    g_script[g_scriptLength++] = s;
  std::fclose(f);
  std::fprintf(stderr, "[auto] script: %u steps\n", g_scriptLength);
  if (std::FILE* m = std::fopen("sdmc:/switch/wiisportsresort/wsports_motion.bin", "rb")) {
    MotionFrame frame;
    while (std::fread(&frame, sizeof(frame), 1, m) == 1) g_motion.push_back(frame);
    std::fclose(m);
    std::fprintf(stderr, "[auto] motion: %zu samples\n", g_motion.size());
  }
}

void RecordSample(const Sample& s) {
  if (!g_settings.recordMotion) return;
  if (!g_motionOut) g_motionOut = std::fopen("sdmc:/switch/wiisportsresort/wsports_motion.bin", "wb");
  if (!g_motionOut) return;
  const MotionFrame frame{s.acc, s.nunchukAcc};
  std::fwrite(&frame, sizeof(frame), 1, g_motionOut);
  std::fflush(g_motionOut);
}

void StepScript(Channel& c, u64 now) {
  c.hasRemote = c.hasNunchuk = true;
  const float dt = g_scriptTick ? std::min(armTicksToNs(now - g_scriptTick) / 1e9f, 0.1f) : 0.0f;
  g_scriptTick = now;
  if (WsportsMsSinceXfbPresent() < 500 && WsportsMsSinceDiscLoad() > 800) g_scriptClock += dt;
  while (g_scriptIndex + 1 < g_scriptLength && g_script[g_scriptIndex + 1].time <= g_scriptClock) {
    ++g_scriptIndex;
    if (g_script[g_scriptIndex].buttons != 0) {
      std::fprintf(stderr, "[auto] t=%.1f step %u buttons %x\n", g_scriptClock, g_scriptIndex, g_script[g_scriptIndex].buttons);
    }
  }
  if (!g_scriptDone && g_scriptIndex + 1 == g_scriptLength) {
    g_scriptDone = true;
    std::fprintf(stderr, "[auto] script finished at t=%.1f\n", g_scriptClock);
  }
  const ScriptStep& step = g_script[g_scriptIndex];
  c.hold = step.buttons & 0xFFFF;
  c.posX = step.x;
  c.posY = step.y;
  c.stickX = c.stickY = 0;
  const bool punching = step.buttons & 0x10000;
  if (!punching) g_punchStart = 0;
  else if (g_punchStart == 0) g_punchStart = now;
  c.count = 4;
  for (uint32_t i = 0; i < c.count; ++i) {
    Sample& s = c.samples[i];
    s.posX = c.posX;
    s.posY = c.posY;
    s.acc = {0, -1, 0};
    s.nunchukAcc = {0, -1, 0};
    if (!punching) continue;
    if (!g_motion.empty()) {
      const MotionFrame& frame = g_motion[g_motionCursor++ % g_motion.size()];
      s.acc = frame.acc;
      s.nunchukAcc = frame.nunchuk;
      continue;
    }
    const float elapsed = armTicksToNs(now - g_punchStart) / 1e9f - i * 0.005f;
    const float thrust = 3.0f * std::sin(std::fmod(std::max(elapsed, 0.0f), 0.3f) / 0.3f * 6.2832f);
    s.acc.z = thrust;
    s.nunchukAcc.z = -thrust;
  }
}

// ------------------------------------------------------------------------------------------ MotionPlus
void WriteFloat(uint32_t a, float v);
void WriteVec(uint32_t a, Vec v);

uint8_t RequestedMplsMode(uint32_t chan) {
  return chan < kChannels ? Memory::Read8(kKpadStateBase + chan * kKpadStateStride + kKpadMplsMode) : 0;
}

void Zero(uint32_t a, uint32_t size) {
  uint32_t o = 0;
  for (; o + 4 <= size; o += 4) Memory::Write32(a + o, 0);
  for (; o < size; ++o) Memory::Write8(a + o, 0);
}

// MotionPlus counts: 14 bits centred on 8192, 4352 counts at 270 deg/s (slow) or 1200 (fast). The
// same scale as the calibration below and as Dolphin's emulated MotionPlus.
struct RawAxis { uint16_t value; bool slow; };
RawAxis EncodeRate(float radPerSec) {
  const float degrees = radPerSec * (180.0f / 3.14159265f);
  const bool slow = std::fabs(degrees) < 8192.0f * 270.0f / 4352.0f;
  const float scale = 4352.0f / (slow ? 270.0f : 1200.0f);
  return {static_cast<uint16_t>(std::clamp(std::lround(8192.0f + degrees * scale), 0l, 16383l)), slow};
}

uint16_t RawAcc(float g) { return static_cast<uint16_t>(std::clamp(512.0f + g * 100.0f, 0.0f, 1023.0f)); }

// One KPADUnifiedWpadStatus. The game reads err, dev and format from it; KPAD's solver reads the
// MotionPlus counts. Accelerometer and pointer follow ResortCompiled.
void WriteRaw(uint32_t a, const Sample& s, uint32_t hold, bool mpls, bool nunchuk) {
  Zero(a, kRawSize);
  Memory::Write16(a + kRawButton, static_cast<uint16_t>(hold & 0xFFFF));
  Memory::Write16(a + kRawAcc + 0, RawAcc(-s.acc.x));
  Memory::Write16(a + kRawAcc + 2, RawAcc(s.acc.z));
  Memory::Write16(a + kRawAcc + 4, RawAcc(-s.acc.y));
  const bool onScreen = std::fabs(s.posX) <= 1.1f && std::fabs(s.posY) <= 1.1f;
  for (uint32_t i = 0; i < 4; ++i) {  // two sensor-bar dots on the 1024x768 camera image, mirrored
    const uint32_t o = a + kRawObj + i * 8;
    if (i < 2 && onScreen) {
      const float cx = 512.0f - s.posX * 384.0f + (i == 0 ? -90.0f : 90.0f), cy = 384.0f - s.posY * 288.0f;
      Memory::Write16(o + 0, static_cast<uint16_t>(std::clamp(cx, 0.0f, 1023.0f)));
      Memory::Write16(o + 2, static_cast<uint16_t>(std::clamp(cy, 0.0f, 767.0f)));
      Memory::Write16(o + 4, 4);
      Memory::Write8(o + 6, static_cast<uint8_t>(i));
    } else {
      Memory::Write16(o + 0, 0x3FF);
      Memory::Write16(o + 2, 0x3FF);
    }
  }
  Memory::Write8(a + kRawDev, mpls ? (nunchuk ? kDevMplsFreestyle : kDevMpls) : (nunchuk ? kDevFreestyle : kDevCore));
  Memory::Write8(a + kRawErr, 0);
  if (mpls) {
    const RawAxis pitch = EncodeRate(s.gyro.x), roll = EncodeRate(s.gyro.y), yaw = EncodeRate(s.gyro.z);
    // Slow-mode flags as the solver tests them: roll 2, pitch 4, yaw 8 (800CF350 and the next two).
    Memory::Write8(a + kRawMpStat, 0x01 | (roll.slow ? 2 : 0) | (pitch.slow ? 4 : 0) | (yaw.slow ? 8 : 0));
    Memory::Write16(a + kRawMpPitch, pitch.value);
    Memory::Write16(a + kRawMpYaw, yaw.value);
    Memory::Write16(a + kRawMpRoll, roll.value);
  }
  Memory::Write8(a + kRawFmt, mpls ? kFmtMpls : (nunchuk ? kFmtFreestyleAccDpd : kFmtCoreAccDpd));
}

// Runs Resort's own MotionPlus solver on one sample, as KPADReadEx does on the console: it turns the
// rates into the angles and direction vectors the sports read, with the game's calibration and its
// direction-revise settings. The sample is handed in through the solver's raw-sample ring, which
// points at a scratch copy below the guest stack for the length of the call.
bool ProcessMotionPlus(uint32_t chan, Sample& s, uint32_t hold, bool nunchuk) {
  if (TryGetCpuContext() == nullptr) return false;  // only from guest code, which has its registers live
  GuestInterruptCallbackContext call;
  CpuContext* ctx = call.get();
  uint32_t base = 0;
  if (!Memory::TryRead32(ctx->gpr[13] + kMplsWorkPtr, base) || base == 0) return false;
  const uint32_t work = base + chan * kMplsWorkSize;
  if (!Memory::Contains(work, kMplsWorkSize) || !Memory::Contains(ctx->gpr[1] - 0x800, 0x800)) return false;
  const uint32_t scratch = ctx->gpr[1] - 0x400;  // raw sample +0, KPADStatus +0x50, result +0x140
  const uint32_t status = scratch + 0x50, out = scratch + 0x140;
  ctx->gpr[1] -= 0x500;
  WriteRaw(scratch, s, hold, true, nunchuk);
  Zero(status, kStatusSize);
  WriteVec(status + kAcc, s.acc);
  Memory::Write8(status + kDpdValid, 0);  // the gyro pointer is no optical fix: no direction revise from it
  uint32_t saved[3];
  for (int i = 0; i < 3; ++i) saved[i] = Memory::Read32(work + kMplsRingA + i * 4);
  Memory::Write32(work + kMplsRingA, scratch);
  Memory::Write32(work + kMplsRingB, scratch);
  Memory::Write32(work + kMplsRingCount, 0);
  // solver(chan, out, 2, 1, status) with the sample time in f1: one new sample, at ring index 0.
  ctx->gpr[3] = chan;
  ctx->gpr[4] = out;
  ctx->gpr[5] = 2;
  ctx->gpr[6] = 1;
  ctx->gpr[7] = status;
  ctx->fpr[1].d = s.dt;
  func_800D02B0(ctx);
  for (int i = 0; i < 3; ++i) Memory::Write32(work + kMplsRingA + i * 4, saved[i]);
  for (uint32_t i = 0; i < kMplsWords; ++i) s.mpls[i] = Memory::Read32(out + i * 4);
  s.mplsValid = true;
  return true;
}

// The game's recentre: KPADResetMpls-like, also run by the game itself when a sport starts.
void ResetMotionPlus(uint32_t chan) {
  if (TryGetCpuContext() == nullptr) return;
  GuestInterruptCallbackContext call;
  call.get()->gpr[3] = chan;
  func_800CE780(call.get());
}

// Left and right of the MotionPlus. Gravity keeps up and down right, but nothing here tells where the TV is: the
// Wii re-read that from the sensor bar whenever the remote pointed at it, and without it a small error per swing
// adds up until the racket or the sword points the wrong way. A player faces the TV, so over time the middle of
// what the hand does is the TV. The heading is pulled there: hardly at all near the middle, faster the further
// off, and never while A, B or Z is held (a drawn bow, a guard, a throw) or the hand swings.
enum class Scene : int { Other = 0, Swing = 1 };
std::atomic<Scene> g_scene{Scene::Other};

void CentreHeading(Channel& c, Sample& s) {
  float d[9];
  std::memcpy(d, &s.mpls[6], sizeof(d));  // the remote's x, y and z axes in the room
  const float sn = d[6] - d[2], cs = d[0] + d[8];
  if (sn * sn + cs * cs < 0.1f) return;  // upside down: no heading
  const auto wrap = [](float a) { return std::remainder(a, kTau); };
  const float heading = std::atan2(sn, cs), turned = Len(s.gyro) * s.dt;
  // The game re-centred by itself (a sport starts): what was corrected until now is void.
  if (std::fabs(wrap(heading - c.lastHeading)) > turned * 3.0f + 0.5f) c.headingFix = 0;
  c.lastHeading = heading;
  if (!g_settings.autoCentre || g_scene.load(std::memory_order_relaxed) != Scene::Swing) return;
  if (!(c.hold & (kBtnA | kBtnB | kBtnZ)) && Len(s.gyro) < 2.0f) {
    const float off = wrap(heading + c.headingFix), far = std::fabs(off);
    const float seconds = far < 0.35f ? 40.0f : far < 1.4f ? 15.0f : 3.0f;
    c.headingFix = wrap(c.headingFix - off * s.dt / seconds);
  }
  const float co = std::cos(c.headingFix), si = std::sin(c.headingFix);
  for (int i = 0; i < 9; i += 3) {
    const float x = d[i], z = d[i + 2];
    d[i] = co * x + si * z;
    d[i + 2] = co * z - si * x;
  }
  std::memcpy(&s.mpls[6], d, sizeof(d));
}

void HoldLastSample(Channel& c) {
  Sample& s = c.samples[0];
  s = c.last;  // the solver's last angles and directions: no new report means no new rotation
  s.gyro = {};
  for (int i = 0; i < 3; ++i) s.mpls[i] = 0;  // and no rate, or a sport that integrates it keeps turning
  s.acc = c.prevAcc;
  s.nunchukAcc = c.prevNunchuk;
  s.posX = c.posX;
  s.posY = c.posY;
  c.count = 1;
}

void Step(uint32_t chan) {
  Channel& c = g_channels[chan];
  const u64 now = armGetSystemTick();
  if (c.lastStep != 0 && armTicksToNs(now - c.lastStep) < 10'000'000) return;
  c.lastStep = now;
  ++c.batch;
  c.count = 0;

  if (chan == 0) WatchAutoMenu(now);
  if (chan == 0) WatchClocks(now);
  if (g_menuOpen) {  // the player menu has every controller's input
    MenuStep();
    c.hold = 0;
    HoldLastSample(c);
    return;
  }
  if (g_selectorOpen) {  // input belongs to the applet; the controller stays attached for the game
    c.hold = 0;
    HoldLastSample(c);
    return;
  }
  if (g_scriptLength != 0) {
    if (chan == 0) StepScript(c, now);
    return;
  }
  if (c.assignment != g_assignment) c.padReady = false;
  const bool single = g_grip == Grip::Single;
  if (single && chan == 0) ClaimControllers();
  if (single && !c.claimed) {
    if (c.style != 0) AttachSensors(c, chan, 0, 0);
    return;
  }
  if (!c.padReady) {
    if (single) padInitialize(&c.pad, c.npad);
    else if (chan == 0) padInitializeDefault(&c.pad);
    else padInitialize(&c.pad, NpadOf(chan));
    c.padReady = true;
  }
  padUpdate(&c.pad);
  const u32 style = padIsConnected(&c.pad) ? padGetStyleSet(&c.pad) : 0;
  const u32 sides = padGetAttributes(&c.pad) & (HidNpadAttribute_IsLeftConnected | HidNpadAttribute_IsRightConnected);
  if (single && !style && c.style != 0 && now < g_settleUntil) {  // joining or splitting: no "disconnected" in the game
    c.hold = 0;
    HoldLastSample(c);
    return;
  }
  if (style != c.style || sides != c.sides || c.assignment != g_assignment) AttachSensors(c, chan, style, sides);
  if (!style) return;

  const u64 held = padGetButtons(&c.pad);
  WatchSelectorButton(c, held, now);
  c.hold = MapButtons(c, held);
  const uint8_t mode = RequestedMplsMode(chan);
  if (mode != c.mplsMode) {
    std::fprintf(stderr, "[mpls] chan %u: mode %u -> %u\n", chan, c.mplsMode, mode);
    c.mplsMode = mode;
    c.angle = {};
  }
  if (padGetButtonsDown(&c.pad) & (HidNpadButton_StickL | HidNpadButton_StickR)) {  // recentre
    c.posX = c.posY = 0;
    c.angle = {};
    if (mode != 0) {
      ResetMotionPlus(chan);
      c.headingFix = c.lastHeading = 0;
      std::fprintf(stderr, "[mpls] chan %u: recentred\n", chan);
    }
  }
  // A pair: the Nunchuk half's stick. One Joy-Con: its own, for the emulated Nunchuk.
  const bool ownStick = !c.hasNunchuk && !(c.style & (HidNpadStyleTag_NpadHandheld | HidNpadStyleTag_NpadFullKey));
  const HidAnalogStickState stick = padGetStickPos(&c.pad, c.remoteIsLeft != ownStick ? 1 : 0);
  c.stickX = stick.x / 32767.0f;
  c.stickY = stick.y / 32767.0f;

  const size_t got = c.hasRemote ? TakeReports(chan, 0, c.lastSampling, c.reports) : 0;
  size_t gotNunchuk = c.hasNunchuk ? TakeReports(chan, 1, c.seenNunchuk, c.nunchukReports) : 0;
  const std::vector<HidSixAxisSensorState>&states = c.reports, &nunchuk = c.nunchukReports;

  // Sensor reports arrive newest first. Aim oldest to newest, then store them newest first.
  const size_t fresh = got;
  for (size_t i = fresh; i-- > 0;) {
    const float dt = std::clamp(states[i].delta_time / 1e9f, 0.001f, 0.03f);
    const HidVector rate = c.still.Correct(RightJoyConFrame(states[i].angular_velocity, c.remoteIsLeft), dt);
    AimPointer(c, rate, RightJoyConFrame(states[i].acceleration, c.remoteIsLeft), 0, dt);
    Sample older;  // past the 16 the game can take: its turn still counts
    Sample& s = i < kMaxSamples ? c.samples[i] : older;
    s.acc = ToKpad(RightJoyConFrame(states[i].acceleration, c.remoteIsLeft));
    // The Nunchuk (the pair's other Joy-Con) keeps its raw frame: boxing plays right with it, and
    // nothing has measured its tilt yet.
    s.nunchukAcc = gotNunchuk ? ToKpad(nunchuk[std::min(i, gotNunchuk - 1)].acceleration) : c.prevNunchuk;
    RecordSample(s);
    s.posX = c.posX;
    s.posY = c.posY;
    // MotionPlus: every report, oldest first, each with its own time, so a fast swing keeps all of
    // its samples (the Dolphin ports read only the newest one a frame).
    s.dt = dt;
    s.gyro = ToWiiGyro(rate);
    s.mplsValid = false;
    if (mode != 0) {
      if (ProcessMotionPlus(chan, s, c.hold, NunchukShown(c))) {
        ++c.solved;
        CentreHeading(c, s);
      } else {
        ++c.solveFailed;
      }
    }
    c.angle = {c.angle.x + s.gyro.x * dt / kTau, c.angle.y + s.gyro.y * dt / kTau, c.angle.z + s.gyro.z * dt / kTau};
  }
  c.count = static_cast<uint32_t>(std::min<size_t>(fresh, kMaxSamples));
  if (chan == 0 && (c.batch % 120) == 1) {
    std::fprintf(stderr, "[wiimote] batch %u held 0x%llx hold 0x%x got %zu fresh %zu pos %.2f %.2f rate %.3f %.3f acc %.2f %.2f %.2f\n",
                 c.batch, static_cast<unsigned long long>(held), c.hold, got, fresh, c.posX, c.posY,
                 got ? states[0].angular_velocity.x : 0.0f, got ? states[0].angular_velocity.z : 0.0f,
                 got ? states[0].acceleration.x : 0.0f, got ? states[0].acceleration.y : 0.0f,
                 got ? states[0].acceleration.z : 0.0f);
  }
  if ((mode != 0 || g_settings.mplsLog) && (c.batch % (g_settings.mplsLog ? 60 : 600)) == 1 && fresh) {
    const Sample& s = c.samples[0];
    float rate[3]{};
    for (int i = 0; i < 3; ++i) std::memcpy(&rate[i], &s.mpls[i], 4);
    // The solver's "up" against gravity: a few degrees while the Joy-Con is still, or an axis is wrong.
    float up[3]{};
    for (int i = 0; i < 3; ++i) std::memcpy(&up[i], &s.mpls[7 + i * 3], 4);
    const float length = std::max(Len(s.acc), 0.01f);
    const float tilt = std::acos(std::clamp(-(up[0] * s.acc.x + up[1] * s.acc.y + up[2] * s.acc.z) / length, -1.0f, 1.0f)) *
                       (360.0f / kTau);
    std::fprintf(stderr, "[mpls] chan %u mode %u solved %u failed %u gyro %.2f %.2f %.2f bias %.4f heading %.0f fix %.0f kpad rate %.3f %.3f %.3f tilt error %.0f g %.2f\n",
                 chan, mode, c.solved, c.solveFailed, s.gyro.x, s.gyro.y, s.gyro.z, c.still.bias.x,
                 c.lastHeading * 57.3f, c.headingFix * 57.3f, rate[0], rate[1], rate[2], tilt, length);
  }
  if (c.count == 0) HoldLastSample(c);  // a frame without reports still needs one status
  c.last = c.samples[0];
  if (g_settings.fakeMotion == 2) c.count = 1;
  if (g_settings.fakeMotion == 1) {
    // A full swing every 0.3 s while a shoulder button is held: at this frame rate one short pulse
    // leaves too few samples for the game to see a punch.
    const bool punching = held & (HidNpadButton_R | HidNpadButton_L | HidNpadButton_AnySL | HidNpadButton_AnySR);
    if (punching && c.punchTick == 0) c.punchTick = now;
    if (!punching) c.punchTick = 0;
    const float phase = punching ? std::fmod(armTicksToNs(now - c.punchTick) / 1e9f, 0.3f) / 0.3f : 0.0f;
    const float thrust = punching ? 3.0f * std::sin(phase * 6.2832f) : 0.0f;
    Sample& s = c.samples[0];
    s.acc = {0, -1, thrust};
    s.nunchukAcc = {0, -1, thrust};
    s.posX = c.posX;
    s.posY = c.posY;
    c.count = 1;
  }
}

void WriteFloat(uint32_t a, float v) {
  uint32_t bits;
  std::memcpy(&bits, &v, 4);
  Memory::Write32(a, bits);
}

void WriteVec(uint32_t a, Vec v) {
  WriteFloat(a, v.x);
  WriteFloat(a + 4, v.y);
  WriteFloat(a + 8, v.z);
}

void WriteStatus(uint32_t a, const Channel& c, const Sample& s, const Sample* older, uint32_t trig, uint32_t release) {
  for (uint32_t o = 0; o < kStatusSize; o += 4) Memory::Write32(a + o, 0);
  Memory::Write32(a + kHold, c.hold);
  Memory::Write32(a + kTrig, trig);
  Memory::Write32(a + kRelease, release);
  WriteVec(a + kAcc, s.acc);
  WriteFloat(a + kAccValue, Len(s.acc));
  const Vec delta = older ? Vec{s.acc.x - older->acc.x, s.acc.y - older->acc.y, s.acc.z - older->acc.z} : Vec{};
  WriteFloat(a + kAccSpeed, Len(delta));
  WriteFloat(a + kPos, s.posX);
  WriteFloat(a + kPos + 4, s.posY);
  if (older) {
    const float vx = s.posX - older->posX, vy = s.posY - older->posY;
    WriteFloat(a + kVec, vx);
    WriteFloat(a + kVec + 4, vy);
    WriteFloat(a + kSpeed, std::sqrt(vx * vx + vy * vy));
  }
  WriteFloat(a + kHorizon, 1.0f);
  WriteFloat(a + kDist, 2.0f);
  WriteFloat(a + kAccVertical, -s.acc.y);
  WriteFloat(a + kAccVertical + 4, s.acc.z);
  Memory::Write8(a + kWpadErr, 0);
  const bool onScreen = std::fabs(s.posX) <= 1.1f && std::fabs(s.posY) <= 1.1f;
  Memory::Write8(a + kDpdValid, onScreen ? 2 : 0);
  if (NunchukShown(c)) {
    Memory::Write8(a + kDevType, kDevFreestyle);
    Memory::Write8(a + kDataFormat, kFmtFreestyleAccDpd);
    WriteFloat(a + kFsStick, c.stickX);
    WriteFloat(a + kFsStick + 4, c.stickY);
    WriteVec(a + kFsAcc, s.nunchukAcc);
    WriteFloat(a + kFsAccValue, Len(s.nunchukAcc));
  } else {
    Memory::Write8(a + kDevType, kDevCore);
    Memory::Write8(a + kDataFormat, kFmtCoreAccDpd);
  }
  if (c.mplsMode == 0) return;
  Memory::Write8(a + kDevType, NunchukShown(c) ? kDevMplsFreestyle : kDevMpls);
  Memory::Write8(a + kDataFormat, kFmtMpls);
  if (s.mplsValid) {
    for (uint32_t i = 0; i < kMplsWords; ++i) Memory::Write32(a + kMpls + i * 4, s.mpls[i]);
    return;
  }
  // No solver work area yet: rate in turns per second and its integral, remote axes unturned.
  WriteVec(a + kMpls, Vec{s.gyro.x / kTau, s.gyro.y / kTau, s.gyro.z / kTau});
  WriteVec(a + kMplsAngle, c.angle);
  WriteVec(a + kMplsDirX, Vec{1, 0, 0});
  WriteVec(a + kMplsDirX + 12, Vec{0, 1, 0});
  WriteVec(a + kMplsDirX + 24, Vec{0, 0, 1});
}

}  // namespace

// dvd.cpp, every file the game looks up: which sport is loaded. Table tennis, swordplay and archery are played
// facing the TV; a plane or a canoe turns for real.
extern "C" void WsportsNoteDiscFile(const char* path) {
  path = path ? std::strstr(path, "Stage/") : nullptr;
  if (path == nullptr || std::strstr(path, "Scene/") == nullptr) return;
  const bool swing = !std::strncmp(path + 6, "Png", 3) || !std::strncmp(path + 6, "Swf", 3) || !std::strncmp(path + 6, "Arc", 3);
  g_scene.store(swing ? Scene::Swing : Scene::Other, std::memory_order_relaxed);
}

extern "C" int WsportsToastLines(char (*lines)[64], int maxLines) {
  const u64 now = armGetSystemTick();
  int count = 0;
  mutexLock(&g_toastLock);
  for (uint32_t i = kChannels + 1; i-- > 0 && count < maxLines;) {  // the grip first
    if (now >= g_toast[i].until) continue;
    std::memcpy(lines[count++], g_toast[i].text, sizeof(g_toast[i].text));
  }
  mutexUnlock(&g_toastLock);
  return count;
}

// The player menu's lines while it is open, for the overlay; 0 when closed.
extern "C" bool WsportsMenuSnapshot(WsportsMenuView* view) {
  if (!g_menuOpen) return false;
  mutexLock(&g_menuLock);
  *view = g_menuView;
  mutexUnlock(&g_menuLock);
  return view->open;
}

// Diagnostics that do not depend on the guest thread being alive.
extern "C" void kartpad_log_flush_sync(void) __attribute__((weak));

namespace {

void FlushLog() {
  std::fflush(stderr);
  if (kartpad_log_flush_sync) kartpad_log_flush_sync();
}

// The guest call chain from a stack pointer: back chain at 0(sp), saved LR at 4(next).
void DumpGuestStack(const char* name, uint32_t sp) {
  char line[256];
  int n = std::snprintf(line, sizeof(line), "[diag] %s sp %08x:", name, sp);
  for (int depth = 0; depth < 16 && n > 0 && n < 240; ++depth) {
    uint32_t next = 0, ret = 0;
    if (!Memory::TryRead32(sp, next) || next <= sp || !Memory::TryRead32(next + 4, ret)) break;
    n += std::snprintf(line + n, sizeof(line) - n, " %08x", ret);
    sp = next;
  }
  std::fprintf(stderr, "%s\n", line);
}

void DumpGuestContext(const char* name, const CpuContext& c) {
  std::fprintf(stderr, "[diag] %s pc %08x lr %08x ctr %08x cr %08x\n", name, c.pc, c.lr, c.ctr, c.cr);
  for (int i = 0; i < 32; i += 8) {
    std::fprintf(stderr, "[diag]  r%-2d %08x %08x %08x %08x %08x %08x %08x %08x\n", i, c.gpr[i], c.gpr[i + 1], c.gpr[i + 2],
                 c.gpr[i + 3], c.gpr[i + 4], c.gpr[i + 5], c.gpr[i + 6], c.gpr[i + 7]);
  }
  DumpGuestStack(name, c.gpr[1]);
}

// No frame for this long means a hang: log what each thread is doing, then crash on purpose so the
// system's report names the host function every thread is stuck in.
constexpr int64_t kWarnMs = 4000, kAbortMs = 10000;
// A sport's first visit compiles its shaders on the console, about a second each through uam, and the
// game waits on some of them: baseball's first entry stalled for over 10 s with 48 pipelines queued and
// one finishing every second (run59). That is progress, not a hang.
// One shader can take several seconds on its own.
constexpr int64_t kCompileProgressMs = 20000;

}  // namespace
extern "C" void aurora_switch_pipeline_counters(uint64_t* out) __attribute__((weak));
extern "C" void aurora_switch_dk_compile_boost(bool on) __attribute__((weak));
namespace {

void WatchdogMain(void*) {
  bool armed = false;
  int warned = 0;
  bool boosted = false;
  uint64_t lastCreated = 0;
  int64_t lastProgressMs = 0;
  int64_t lastLoopMs = 0;
  for (;;) {
    svcSleepThread(500'000'000);
    const int64_t since = WsportsMsSinceXfbPresent();
    const int64_t now = static_cast<int64_t>(armGetSystemTick() / (armGetSystemTickFreq() / 1000));
    // A loop that took far longer than its half second: the console slept or the game was paused in the HOME
    // menu, every thread with it. The time since the last frame then says nothing (a 24 s pause was taken
    // for a hang on 2026-12-13); wait for the next frame again.
    const bool slept = lastLoopMs != 0 && now - lastLoopMs > 3000;
    lastLoopMs = now;
    if (slept) {
      armed = false;
      lastProgressMs = now;
      continue;
    }
    uint64_t pipes[8] = {};
    if (aurora_switch_pipeline_counters) aurora_switch_pipeline_counters(pipes);
    const bool queued = pipes[6] != 0;
    if (pipes[5] != lastCreated) {
      lastCreated = pipes[5];
      lastProgressMs = now;
    }
    // While the picture waits on queued pipelines, the shader compiler gets the game thread's priority
    // (as in the boot preload); back to background once frames come again.
    if (aurora_switch_dk_compile_boost) {
      if (!boosted && queued && since > 500) {
        boosted = true;
        aurora_switch_dk_compile_boost(true);
        std::fprintf(stderr, "[diag] waiting on %llu queued pipelines: compiler boosted\n",
                     static_cast<unsigned long long>(pipes[6]));
      } else if (boosted && (!queued || since < 200)) {
        boosted = false;
        aurora_switch_dk_compile_boost(false);
      }
    }
    if (since < 1000) {
      armed = true;
      warned = 0;
    }
    // In the HOME menu (or asleep) the game stops on purpose: run61 aborted after 1106 s there. It
    // re-arms on the first frame back.
    if (appletGetFocusState() != AppletFocusState_InFocus) {
      armed = false;
      continue;
    }
    if (!armed || g_selectorOpen) continue;
    // The snapshots taken here 15 s and 30 s into every run are gone: the guest thread list changes while
    // it is read from this thread, and that crashed the game (three reports of 2026-12-12).
    if (queued && now - lastProgressMs < kCompileProgressMs) continue;
    if (since > kWarnMs && warned == 0) {
      warned = 1;
      std::fprintf(stderr, "[diag] no frame for %lld ms\n", static_cast<long long>(since));
      DumpGuestContext("live", GetPersistentCpuContext());
      FlushLog();
    }
    if (since > kAbortMs) {
      std::fprintf(stderr, "[diag] hang: aborting for a crash report\n");
      DumpGuestContext("live", GetPersistentCpuContext());
      FlushLog();
      svcBreak(0, 0, 0);
    }
  }
}

void StartWatchdog() {
  static Thread thread;
  if (R_SUCCEEDED(threadCreate(&thread, WatchdogMain, nullptr, nullptr, 0x10000, 0x20, -2))) threadStart(&thread);
}

}  // namespace

// build_nx.py trap_nans: the first places that store a NaN or an infinity, once each.
extern "C" void wsr_nan_site(unsigned func, int line, unsigned long long bits, unsigned addr, unsigned lr) {
  static std::atomic<int> count{0};
  if (count.fetch_add(1, std::memory_order_relaxed) >= 200) return;
  std::fprintf(stderr, "[nan] func %08x line %d value %016llx to %08x lr %08x\n", func, line, bits, addr, lr);
}
// Every crash, before the system's report: which guest code was running and who called it.
extern "C" {
alignas(16) u8 __nx_exception_stack[0x10000];
u64 __nx_exception_stack_size = sizeof(__nx_exception_stack);

void __libnx_exception_handler(ThreadExceptionDump* e) {
  static bool once = false;
  if (once) svcBreak(0, 0, 0);
  once = true;
  std::fprintf(stderr, "[diag] CRASH desc 0x%x pc %016llx lr %016llx sp %016llx far %016llx esr %08x\n", e->error_desc,
               static_cast<unsigned long long>(e->pc.x), static_cast<unsigned long long>(e->lr.x),
               static_cast<unsigned long long>(e->sp.x), static_cast<unsigned long long>(e->far.x), e->esr);
  for (int i = 0; i < 29; i += 4) {
    std::fprintf(stderr, "[diag]  x%-2d %016llx %016llx %016llx %016llx\n", i, static_cast<unsigned long long>(e->cpu_gprs[i].x),
                 static_cast<unsigned long long>(i + 1 < 29 ? e->cpu_gprs[i + 1].x : 0),
                 static_cast<unsigned long long>(i + 2 < 29 ? e->cpu_gprs[i + 2].x : 0),
                 static_cast<unsigned long long>(i + 3 < 29 ? e->cpu_gprs[i + 3].x : 0));
  }
  DumpGuestContext("live", GetPersistentCpuContext());
  if (const CpuContext* ambient = TryGetCpuContext()) DumpGuestContext("ambient", *ambient);
  // Translated code keeps r1 in a host register: any register that looks like a guest stack.
  int walked = 0;
  for (int i = 0; i < 29 && walked < 4; ++i) {
    const u64 v = e->cpu_gprs[i].x;
    if (v >= 0x80400000u && v < 0x81800000u && (v & 7) == 0) {
      char name[16];
      std::snprintf(name, sizeof(name), "x%d", i);
      DumpGuestStack(name, static_cast<uint32_t>(v));
      ++walked;
    }
  }
  FlushLog();  // first: the list below can fault again, and the log of the real crash was lost
  WsportsDumpGuestThreads();
  FlushLog();
  svcBreak(0, 0, 0);
}
}

// The host thread that runs guest code: the first one to ask for a controller.
static Handle g_guestHostThread = 0;
extern "C" bool WsportsOnGuestThread() { return g_guestHostThread != 0 && threadGetCurHandle() == g_guestHostThread; }

// wpad.cpp reports the attached device through this.
extern "C" bool WsportsProbe(uint32_t chan, uint32_t* type) {
  if (chan >= kChannels) return false;
  static bool loaded = false;
  if (!loaded) {
    loaded = true;
    g_guestHostThread = threadGetCurHandle();
    LoadSettings();
    LoadButtons();
    ApplyGpuProfile("start");
    LoadGrip();
    LoadScript();
    // SDL's start-up left one player configured. Remotes are held upright.
    StartWatchdog();
    padConfigureInput(kChannels, HidNpadStyleSet_NpadStandard);
    hidSetNpadJoyHoldType(HidNpadJoyHoldType_Vertical);
    for (uint32_t i = 0; i < kChannels; ++i) g_channels[i].npad = NpadOf(i);
    if (g_grip == Grip::Single) EnterSingleGrip();
    g_autoMenuUntil = armGetSystemTick() + armNsToTicks(8'000'000'000);  // WatchAutoMenu
  }
  Step(chan);
  const Channel& c = g_channels[chan];
  if (!c.hasRemote) return false;
  // Every remote carries a MotionPlus; it shows up once the game switches it on (KPADEnableMpls),
  // as on the console. KPAD's solver checks this type before it touches a sample.
  if (RequestedMplsMode(chan) != 0) *type = NunchukShown(c) ? kDevMplsFreestyle : kDevMpls;
  else *type = NunchukShown(c) ? kDevFreestyle : kDevCore;
  return true;
}

extern "C" int32_t KPADReadEx_HLE(uint32_t chan, uint32_t buf, uint32_t len, uint32_t errPtr, uint32_t) {
  uint32_t type = 0;
  if (buf == 0 || len == 0 || !WsportsProbe(chan, &type)) {
    if (buf != 0 && len != 0) {
      for (uint32_t o = 0; o < kStatusSize; o += 4) Memory::Write32(buf + o, 0);
      Memory::Write8(buf + kDevType, kDevNotFound);
      Memory::Write8(buf + kWpadErr, 0xFF);
    }
    if (errPtr) Memory::Write32(errPtr, static_cast<uint32_t>(kKpadErrNoController));
    return 0;
  }
  Channel& c = g_channels[chan];
  Reader& reader = ReaderFor(buf);
  if (reader.batch == c.batch) {
    if (errPtr) Memory::Write32(errPtr, static_cast<uint32_t>(-1));
    return 0;
  }
  reader.batch = c.batch;
  const uint32_t n = std::min({len, kMaxSamples, c.count});
  for (uint32_t i = 0; i < n; ++i) {
    // Button edges go on the newest sample only, so code that ORs samples sees one press.
    const uint32_t trig = i == 0 ? c.hold & ~reader.prevHold : 0;
    const uint32_t release = i == 0 ? reader.prevHold & ~c.hold : 0;
    // Every press the game is handed, with the guest code that asked (baseball's VS screen ignored
    // presses that the 2-second batch log could not show, run61).
    static uint32_t pressLines = 0;
    if (trig != 0 && pressLines < 400) {
      ++pressLines;
      std::fprintf(stderr, "[kpad] chan %u trig 0x%x hold 0x%x buf 0x%08x n %u lr 0x%08x dev %s\n", chan, trig, c.hold,
                   buf, n, GetPersistentCpuContext().lr, NunchukShown(c) ? "nunchuk" : "core");
    }
    WriteStatus(buf + i * kStatusSize, c, c.samples[i], i + 1 < n ? &c.samples[i + 1] : nullptr, trig, release);
  }
  reader.prevHold = c.hold;
  c.prevAcc = c.samples[0].acc;
  c.prevNunchuk = c.samples[0].nunchukAcc;
  // KPAD keeps the newest status at the start of its channel state (KPADReadEx fills dev, err and
  // format there at 800CC208); KPAD's own getters read it.
  if (n != 0) {
    const uint32_t state = kKpadStateBase + chan * kKpadStateStride;
    for (uint32_t o = 0; o < kStatusSize; o += 4) Memory::Write32(state + o, Memory::Read32(buf + o));
  }
  if (errPtr) Memory::Write32(errPtr, static_cast<uint32_t>(kKpadErrNone));
  return static_cast<int32_t>(n);
}
PPC_NATIVE_OVERRIDE(800CBEA0, KPADReadEx_HLE, int32_t,
                    (uint32_t chan, uint32_t buf, uint32_t len, uint32_t errPtr, uint32_t keepLast),
                    (chan, buf, len, errPtr, keepLast));

// KPADGetUnifiedWpadStatus(chan, dst, count): the raw samples behind the last read, newest first,
// 0x42 bytes each in this SDK. The game's MotionPlus and Nunchuk code check dev, err and format here.
extern "C" void KPADGetUnifiedWpadStatus_HLE(uint32_t chan, uint32_t dst, uint32_t count) {
  if (dst == 0) return;
  count = std::min<uint32_t>(count, kMaxSamples);
  const bool active = chan < kChannels && g_channels[chan].hasRemote;
  for (uint32_t i = 0; i < count; ++i) {
    const uint32_t a = dst + i * kRawSize;
    if (!active) {
      Zero(a, kRawSize);
      Memory::Write8(a + kRawDev, kDevNotFound);
      Memory::Write8(a + kRawErr, 0xFF);  // WPAD_ERR_NO_CONTROLLER
      continue;
    }
    const Channel& c = g_channels[chan];
    const uint32_t idx = std::min(i, c.count ? c.count - 1 : 0u);
    WriteRaw(a, c.samples[idx], c.hold, c.mplsMode != 0, NunchukShown(c));
  }
}
PPC_NATIVE_OVERRIDE_VOID(800CDC40, KPADGetUnifiedWpadStatus_HLE, (uint32_t chan, uint32_t dst, uint32_t count),
                         (chan, dst, count));

// WPADGetMplsStatus: the MotionPlus switches at once to the mode KPADEnableMpls asked for; the game
// polls this until the two match.
extern "C" uint32_t WPADGetMplsStatus_HLE(uint32_t chan) {
  return chan < kChannels && g_channels[chan].hasRemote ? RequestedMplsMode(chan) : 0u;
}
PPC_NATIVE_OVERRIDE(80024390, WPADGetMplsStatus_HLE, uint32_t, (uint32_t chan), (chan));

// WPADControlMpls(chan, mode, callback): done at once. Without the callback KPAD stays in its short
// start-up bias learning, which swallows a held swing after about 225 ms (ResortCompiled).
extern "C" int32_t WPADControlMpls_HLE(uint32_t chan, uint32_t mode, uint32_t callback) {
  const int32_t result = chan < kChannels && g_channels[chan].hasRemote ? 0 : -1;
  std::fprintf(stderr, "[mpls] chan %u: control mode %u -> %d\n", chan, mode, result);
  if (callback != 0 && TranslatedFunctionRegistry::FindByAddressPtr(callback)) {
    GuestInterruptCallbackContext call;
    call.get()->gpr[3] = chan;
    call.get()->gpr[4] = static_cast<uint32_t>(result);
    InvokeIndirectCpu(callback, call.get());
  }
  return result;
}
PPC_NATIVE_OVERRIDE(80025570, WPADControlMpls_HLE, int32_t, (uint32_t chan, uint32_t mode, uint32_t callback),
                    (chan, mode, callback));

// WPADGetMplsCalibration(chan, fast, slow): on the console this comes over Bluetooth; WPADInit is
// replaced, so give the calibration the counts above are made with. Per axis zero then scale, pitch
// and yaw scales negative, roll positive, then the range in deg/s.
extern "C" void WPADGetMplsCalibration_HLE(uint32_t chan, uint32_t fast, uint32_t slow) {
  if (chan >= kChannels) return;
  for (int b = 0; b < 2; ++b) {
    const uint32_t out = b ? slow : fast;
    if (out == 0) continue;
    for (uint32_t axis = 0; axis < 3; ++axis) {
      WriteFloat(out + axis * 8, 8192.0f);
      WriteFloat(out + axis * 8 + 4, axis == 2 ? 4352.0f : -4352.0f);
    }
    Memory::Write32(out + 24, b ? 270u : 1200u);
  }
}
PPC_NATIVE_OVERRIDE_VOID(800258E0, WPADGetMplsCalibration_HLE, (uint32_t chan, uint32_t fast, uint32_t slow),
                         (chan, fast, slow));

// WPADInit is replaced, so the control blocks this getter reads do not exist.
extern "C" uint32_t WPADIsDpdEnabled_HLE(uint32_t chan) {
  uint32_t type = 0;
  return WsportsProbe(chan, &type) ? 1u : 0u;
}
PPC_NATIVE_OVERRIDE(80023040, WPADIsDpdEnabled_HLE, uint32_t, (uint32_t chan), (chan));

// 80314D00(manager, check, players, need, flag): every controller check screen goes through it to say
// what the sport needs and to fetch the state of the four players. Same stores as the game's; the need
// is kept for NunchukShown, so nobody is asked to unplug or plug in a Nunchuk. (Not 80315818, the store
// of one player's state: the translator inlines it, so an override there never runs.)
extern "C" void NoteExtensionCheck_HLE(uint32_t manager, uint32_t check, uint32_t players, uint32_t need, uint32_t flag) {
  Memory::Write32(check + 4, players);
  Memory::Write32(check + 8, need);
  Memory::Write8(check + 12, static_cast<uint8_t>(flag));
  for (uint32_t i = 0; i < 4; ++i)
    Memory::Write32(check + 16 + i * 4, Memory::Read32(Memory::Read32(manager + 148 + i * 4) + 56));
  if (need <= 2 && g_extensionNeed.exchange(need) != need)
    std::fprintf(stderr, "[wiimote] the sport needs %s\n",
                 need == 1 ? "the Nunchuk" : need == 2 ? "a remote, Nunchuk optional" : "only the remote");
}
PPC_NATIVE_OVERRIDE_VOID(80314D00, NoteExtensionCheck_HLE,
                         (uint32_t manager, uint32_t check, uint32_t players, uint32_t need, uint32_t flag),
                         (manager, check, players, need, flag));
