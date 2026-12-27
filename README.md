# Sports Collection NX

*Wii Sports* and *Wii Sports Resort* as native Nintendo Switch homebrew, with one launcher for both. Made through static
recompilation: the games' code is translated to C++ and compiled for the Switch. It is not an emulator.

**[Open the web installer](https://youlax.github.io/sports-collection-nx/install/)**

> [!IMPORTANT]
> This repository has no game code, game data or finished NROs. The installer makes them in your browser, from your own disc.
> Do not share the NROs it makes: they contain translated game code.

## Clock speed

Version 1.5 is tuned for the console's stock clocks. The games never change your clocks, and the menu no longer has a clock
setting. The one exception is handheld mode, where they use Nintendo's own 460.8 MHz GPU profile, the one Nintendo gives other
games (`gpu_handheld_460 0` in perf.cfg turns it off).

If you raise the clocks yourself, with a tool such as sys-clk or Horizon OC, read up on safe limits for your model first: it
makes more heat, uses more battery and is at your own risk.

## Version 1.5.2

A small update for table tennis and swordplay in Wii Sports Resort. Wii Sports is unchanged.

- After hard hits to the left or right, the racket or sword should no longer stay turned. It eases back to straight ahead once your hand is calm.
- Fast swings no longer upset the correction for slow drift.

If you have 1.5.0 or 1.5.1, open the launcher and install it from there. You do not need the web installer again.

## Version 1.5.1

A small update for the motion controls in Wii Sports Resort. Wii Sports is unchanged.

- Point the Joy-Con forward, shake it, point it forward again: the game should now come back to the same spot.
- The racket in table tennis and the sword in swordplay follow the same direction as the other sports.
- Clicking the stick sets the direction straight in every sport. In table tennis and swordplay, Down does it too.
- Opening and closing the players menu no longer loses the direction.

## Version 1.5

Much better optimised than the last version. Overclocking is no longer needed. If you find some stutters, a very small overclock should fix them.

**Tested sports.** These ran at full speed without noticeable stutters in our play tests, on a real Switch at stock clocks:

- Tennis
- Table tennis
- Baseball
- Swordplay
- Basketball
- Boxing (two players not tested)

The other sports have not been tested as closely yet.

### Improvements and changes since the last version

**Faster:**
- The game code is compiled with profiles recorded on the console, so the busiest parts run faster.
- Resort: 18 of the most used functions, such as the table tennis ball physics, are written by hand.
- Rows of small shapes are drawn in one go instead of one by one.
- Textures and models that did not change are no longer checked again every frame.
- Screen copies reuse free images instead of making new ones during play.
- The game and graphics threads wait less for each other, and calls into the graphics library are cheaper.
- Ten shader optimisations that leave the picture the same, and more shaders are ready before the first match.
- The GPU compresses colour and depth buffers.

**Fixed:**
- Baseball no longer stays on the VS screen: short button presses are not missed any more.
- Swordplay's Speed Slice no longer closes after about a minute.
- Wii Sports: slow aiming, such as with the pointer, is no longer cancelled out as gyro drift.

**Changed:**
- The clock speed setting (Console tab) is gone from the players menu.
- The launcher can install later versions by itself. For 1.5 everyone has to build once more with the installer.

## Known issues

- Mii avatars can still look corrupted.
- Motion movement is not very accurate.
- In the slice minigame, the background shaders sometimes break. It is not a big issue.

## Install

Everything happens in the installer's page. There is nothing to install, and your files are not uploaded. You need:

- Chrome or Edge on a computer with at least 8 GB of memory.
- your own image of the American disc with both games on it (`SP2E01`), as `.iso`, `.wbfs` or `.nkit.iso`. Other discs have
  different builds and are refused.
- a Switch that runs homebrew, with 1.5 GB free on its SD card.

1. Open the [web installer](https://youlax.github.io/sports-collection-nx/install/) and pick your disc image.
2. Press *Build my games* and pick a folder, or the SD card itself. Keep the tab open until it is done.
3. Copy the finished `switch` folder to the root of the SD card, if you did not pick the card.
4. On the Switch, hold **R** while starting any game to open the homebrew menu, then open the launcher. The Album does not
   give the games enough memory.

The installer makes three programs: `wiisports-launcher.nro`, `wiisports.nro` and `wiisportsresort.nro`.

The games use the Miis saved on your Switch. The first time you start a game it also converts the console's own Mii face and
hair parts, which takes a few seconds.

## Launcher

| Button | Does |
|---|---|
| Left / Right, or touch | Choose a game |
| A | Play |
| Y | Music on or off |
| + | Exit |

The tune is an original one, made for this launcher. To use your own, put `music.mp3` in
`/switch/wiisports-launcher/`. Your own pictures: pick a cover in the installer.

## Controls

With two or more controllers connected, the game starts with a players menu. It looks like each game's
own menus, with the title, the sports and the Wii Remote taken from your disc files (nothing of the game
is in this repository), and the text in the console's own font. L and R change its tab:

- **Players.** Press a button on each controller to put it in the list, then left or right on it to choose
  what it is: a player, or the Nunchuk of a player who holds the opposite Joy-Con. X (down on a left
  Joy-Con) takes it off the list. Each card shows the controller in its own colours.
- **Controls.** The Wii buttons of the controller that pressed last, one set for a left Joy-Con and one for
  everything else. Pick a row and press A (a stick click on a left Joy-Con), then the button you want.
  The pointer speed is set here too. Kept in `buttons.cfg` and `controls.cfg` next to the game.
- **Updates.** The version installed and the newest one; press A to check. The launcher installs a new
  version when there is a patch for yours; otherwise build it again with the installer, from your disc.

Press + or - to play. SL and SR are not needed.

| You want | Do this |
|---|---|
| Open the players menu again | Hold + for 1.5 s (or press a stick and hold + or - for 1.5 s); your players stay as they were |
| Remote and Nunchuk for one player | In the menu: left or right on the opposite Joy-Con |
| Another player with one Joy-Con | In the menu: press a button on that Joy-Con |
| Other buttons | In the menu: Controls |
| Without the menu (one controller at start) | Press a button to join; the opposite Joy-Con becomes the Nunchuk, SL + SR makes it a player |
| Re-center the pointer | Click the stick |

The standard buttons:

| Wii Remote | Right Joy-Con | Left Joy-Con |
|---|---|---|
| A | A | Right |
| B | ZR | ZL |
| 1 / 2 | X / Y | Up / Left |
| + / - | + / B | SL / - |

## What changed since the first version

- 60 frames a second in most scenes, up from about 20. How it was done is in
  [the porting guide](docs/PORTING-A-WII-GAME.md#6-speed).
- Motion is no longer inverted, and one person can hold two Joy-Cons.
- Fixed: the blank screen in table tennis, the two-player screen, missing and repeating sound, and several crashes.
- Picture up to 720p, never below the Wii's, and shaders prepared before the game starts.
- A launcher, an installer that builds the games inside a web page, and builds that need no second disc.

## Make the next Wii port

[docs/PORTING-A-WII-GAME.md](docs/PORTING-A-WII-GAME.md) has the whole method, what went wrong, the tools in this
repository and a prompt to start another game.

| Folder | What is in it |
|---|---|
| `source/` | The port: build script, runtime changes, controllers, address maps |
| `launcher/` | The launcher and its PC preview |
| `docs/` | The website, the online installer and the guide |
| `web/` | How the online installer's parts are made, and the same build on a PC |

## Credits

| Who | What |
|---|---|
| **[Alex](https://github.com/Alexgg1014)** | Original author of both ports |
| **youla** | Author of this version: launcher, installer, controls, fixes and the 1.1 optimisations |
| [patchzyy](https://github.com/patchzyy/Wiicompiled) | WiiCompiled, the recompiler |
| [redluigi323](https://github.com/redluigi323/ResortCompiled) | ResortCompiled |
| [KawaiiBunga](https://github.com/KawaiiBunga/KartPadNX) | KartPadNX, the Switch toolkit |
| [Luke Street](https://github.com/encounter/aurora) | Aurora and nod |
| [ChanseyIsTheBest](https://github.com/ChanseyIsTheBest/renut_nx_ultimate_base) | The porting and optimising guides this work followed |
| [Guto Recomp](https://github.com/gerisson1996/gow-collection-nx) | The idea of a collection launcher |
| [ChanseyIsTheBest](https://github.com/ChanseyIsTheBest/renut_nx_ultimate_installer) | The web installers this one is modelled on |
| Dolphin, devkitPro, deko3d, Nunito | Replacement fonts, toolchain, graphics API, typeface |

Parts of this version were written with Claude.

Licence: GPLv3, as the projects it comes from. See [LICENSE](LICENSE) and [NOTICE.md](NOTICE.md).

This is an unofficial fan project, not connected to or approved by Nintendo. Game and console names belong to their owners
and are used only to say what the software works with.
