<div align="center">

![DLSS 5 AIO: a pixel-built 5 in paper on a dark tile, one cyanotype pixel in its corner, with the tagline 'Update a game's DLSS, FSR and XeSS DLLs to signed publisher builds and install DLSS 5 neural rendering.'](docs/presentation/hero.png)

[![CI](https://github.com/SenjuWoo/dlss5-aio/actions/workflows/ci.yml/badge.svg)](https://github.com/SenjuWoo/dlss5-aio/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/SenjuWoo/dlss5-aio?label=release&color=7FB6D6&labelColor=1b1c1b)](https://github.com/SenjuWoo/dlss5-aio/releases/latest)
[![Windows 10/11 x64](https://img.shields.io/badge/Windows-10%20%2F%2011%20x64-e8e2d2?labelColor=1b1c1b)](#install)
[![Portable](https://img.shields.io/badge/install-portable%2C%20no%20Python-8fc49b?labelColor=1b1c1b)](#install)
[![License: MIT](https://img.shields.io/badge/license-MIT-7FB6D6?labelColor=1b1c1b)](LICENSE)

**[Install](#install)** · **[What it does](#what-it-does-to-a-game)** · **[Everything has a way back](#everything-has-a-way-back)** · **[Command line](#command-line)** · **[File versions](#file-versions-and-where-they-come-from)** · **[Changelog](CHANGELOG.md)**

</div>

One portable Windows app that finds your games and manages everything DLSS around them: the
DLSS, FSR and XeSS files they ship, DLSS 5 neural rendering, the NVIDIA driver's per-game
settings and the Windows options that matter to a game. It shows what will change before it
changes, writes down every change, and puts all of it back when you ask.

![The game page: the main actions, a summary of the driver settings, files and history, and tabs for each](docs/images/aio-game.png)

<sub>All pictures show the running app with made-up test games and an example PC.</sub>

## What it does to a game

| | Options | Touches |
| --- | --- | --- |
| **DLSS, FSR, XeSS files** | Update DLSS Super Resolution, Frame Generation and Ray Reconstruction, AMD FSR and Intel XeSS to the publishers' own signed builds, give a game an earlier NVIDIA build, or lock it so it is left alone. One game, the ones you picked, or the whole library. | the DLLs the game already has |
| **DLSS models** | Super Resolution model K, L, M or J and its quality mode, Ray Reconstruction model and mode, frame generation model, multi frame generation 2x to 6x or dynamic, and the newest DLSS files the driver itself holds. | the driver's profile for this game |
| **Frame rate and latency** | Smooth Motion, low latency mode, frame cap with a suggestion for your monitor, background frame cap, vertical sync. | the driver's profile |
| **Picture and memory** | Anisotropic and texture filtering, Resizable BAR, power mode, how Vulkan and OpenGL games are shown. | the driver's profile |
| **Windows** | Which graphics card runs the game, full screen optimisations, display scaling, run as administrator. | Windows' settings for this program |
| **Neural rendering** | DLSS 5 through the route that fits the game: native, OptiScaler, RenoDX, bridge, feeder with a 32-bit helper, standalone, RTX Remix and more, with a preview of every file first. On the OptiScaler route also render scale, output scaling, sharpness, texture sharpness and a frame cap. | the game folder |
| **Is it working?** | Reads the logs after a session and says what loaded, what ran and what to do if it did not. | nothing |

The driver and Windows options change no file in the game folder. They need an NVIDIA card
only where the row says driver; DLSS, FSR and XeSS files can be updated on any PC.

![The driver and Windows tab: four ready-made sets on top, then every setting of the driver with its own choice](docs/images/aio-driver.png)

## Finding games

Steam, Epic, GOG, Ubisoft Connect, EA, Battle.net, Xbox, Amazon, itch.io and other launchers,
emulators with their games, plain `Games` folders on every local drive, and anything you add by
hand: one game, or a whole `Games` or `SteamLibrary` folder. Tools, SDKs and dedicated servers are
left out. Sort by name, launcher, graphics API, route or status, filter by what is installed, works
or needs an update, search by name or launcher, choose the cover size, and Ctrl+click to change
several games at once.

![The library: covers with paper tags, each with the game's DLSS version, and a banner for the games picked](docs/images/aio-library.png)

## Everything has a way back

- **Before a file is replaced** the original is copied, checked byte by byte and recorded. **restore original** and **uninstall** put it back.
- **Driver and Windows settings** are recorded with the value they had, and only taken back while the value is still the one this app wrote. What NVIDIA App, the control panel or you set since then stays.
- **Files you edited afterwards** are kept beside the restored original, under a name containing `.dlss5-aio-displaced` (neural rendering) or `.dlss5-dlss-displaced` (DLSS, FSR and XeSS files).
- **my PC** lists every change in force in every game, with one button that puts all of it back, and a history.
- **A crash or power cut** in the middle leaves a record. The next install, repair or uninstall of that game puts a cut-off installation right; the next update or restore does the same for DLSS, FSR and XeSS files.

Games with a known anti-cheat, games that are only played online and games that are running are
skipped by updates of the whole library. Changed DLLs and injected add-ons can get an account banned; no tool can
promise otherwise.

![my PC: the check of this PC, what is in force, and the history](docs/images/aio-pc.png)

## Install

1. Download the ZIP from the [latest release](https://github.com/SenjuWoo/dlss5-aio/releases/latest) and extract it.
2. Run **DLSS5-AIO.exe**.

Windows 10 or 11, 64-bit. No installer and no Python; `_internal` has to stay beside the program.
The app is not signed, so SmartScreen may ask once. Neural rendering needs an NVIDIA RTX card, or a
Radeon RX 9000 through the DLSSNR-AMD route (RX 7000 and Radeon 700M/800M are experimental). The
driver options need an NVIDIA card with a current driver.

To check a download: its SHA256 is in `SHA256SUMS.txt` on the release page, and
`gh attestation verify DLSS5-AIO-v3.0.0-win-x64.zip --repo SenjuWoo/dlss5-aio` traces it to the
commit and the public build that made it.

When a newer version is out, the app downloads it in the background and replaces itself only when
you press the button; the help menu turns the download off. The previous build stays beside the new one as
`DLSS5-AIO.old.exe` and `_internal.old` until the new one has started once.

## First steps

1. **scan** finds your games.
2. **DLSS files** shows what can be updated. **update all** does it for every game that is not running, locked, only played online or protected by an anti-cheat.
3. Open a game for the rest. **what will happen?** lists every file before a neural rendering install.
4. Play, then press **did it work?**

Tab, arrow keys, Return and Space work everywhere, and the window follows Windows' display
scaling, also when it moves to another monitor. English, 简体中文, русский, español and português
(Brasil); the language is in the help menu.

![DLSS files: every upscaler file per game with its version and the newest one](docs/images/aio-dlss-files.png)

## Command line

Installing, removing, updating and restoring are also commands; picture settings and RTX Remix mods
are set in the window. `DLSS5-AIO-cli.cmd` waits until the work is done, so `.\DLSS5-AIO-cli --scan-all > games.json`
and the exit code work in PowerShell and in scripts: 0 is done, 1 failed, 2 a wrong option that changed nothing.

| Command | Does |
| --- | --- |
| `DLSS5-AIO-cli --list-games` | Every game found on this PC, as JSON. |
| `DLSS5-AIO-cli --scan-all` | The DLSS, FSR and XeSS versions of all of them, as JSON. Writes nothing. |
| `DLSS5-AIO-cli --update-all` | Updates them, except games that are running, hidden, locked, only played online or have an anti-cheat. |
| `DLSS5-AIO-cli --restore-all` | Puts every game's own DLSS, FSR and XeSS files back, except in running games and in folders Windows does not let it read. A changed game whose program is missing counts as failed. Neural rendering stays; `--remove` takes it out per game. |
| `DLSS5-AIO-cli "D:\Games\Game" --scan-dlls` | The versions in one game and the newest builds. |
| `DLSS5-AIO-cli "D:\Games\Game" --update-dlls` | Updates one game, keeping the originals. With `--build 310.9.1` it gets that NVIDIA build instead of the newest. |
| `DLSS5-AIO-cli "D:\Games\Game" --restore-dlls` | Puts its own files back. |
| `DLSS5-AIO-cli "D:\Games\Game" --check` | Which neural rendering routes fit, and the plan. Installs nothing. |
| `DLSS5-AIO-cli "D:\Games\Game" --route feeder` | Installs neural rendering by that route; without `--route`, by the recommended one. A game with an anti-cheat also needs `--allow-anticheat`. |
| `DLSS5-AIO-cli "D:\Games\Game" --remove` | Takes the installation out. |

`DLSS5-AIO-cli --help` lists every option.

## File versions and where they come from

| Files | Built-in version | Source |
| --- | --- | --- |
| DLSS Super Resolution, Frame Generation, Ray Reconstruction | **310.9.16** | NVIDIA DLSS SDK |
| FSR loader / upscaler / frame generation | 2.3.0.4555 / 4.1.2.4555 / 4.0.2.4555 | AMD FidelityFX SDK **2.4.0** |
| FSR combined DX12 / Vulkan | 1.0.1.41314 | AMD FidelityFX SDK 1.1.4 |
| XeSS and its DX11 bridge / frame generation / XeLL | 2.0.2.68 / 1.3.1.78 / 1.3.2.10 | Intel XeSS SDK **3.0.2** |

The app also asks NVIDIA's, AMD's and Intel's repositories itself. A newer file is taken only
when it matches the id GitHub lists for it and carries the publisher's valid signature. Every
download is checked for size, SHA256, architecture and version before it is used, and the
built-in list keeps working offline. Details: [where each file comes from](docs/RUNTIME-SOURCES.md).

A new file is not always a better picture. If a game looks worse, put its own file back or
choose another model under **driver & Windows**.

## Good to know

- **Replacing a file updates what a game has.** It does not add DLSS to a game without it, and it cannot update FSR that is compiled into the game.
- **An installed route is not proof that it renders.** That depends on the game, card and driver, which is what **did it work?** is for.
- **Close other mod managers, launchers that are updating the game, and emulators** before a change. The app locks its own work against a second copy of itself, not against other programs.
- **The log** is `%LOCALAPPDATA%\dlss5-aio\aio.log`; **debug logging** in the help menu adds detail. **report** fills in a GitHub form with private values removed; nothing is sent until you submit it.
- **What it asks the internet for:** a newer version of the app, the newest file versions and components from GitHub, and what worked for other players from [DLSS5-Autopilot](https://github.com/Kizzuwatnaa/DLSS5-Autopilot)'s public list. None of it sends anything about you or your games. Looking up covers sends game names to Steam, so the app asks before the first time. The library's **view** menu turns the shared results and the cover lookups off.
- Screen capture, video and image processing are not part of this app.

## Build it yourself

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install --require-hashes -r requirements-build.txt
.venv\Scripts\python scripts\check.py
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\Build-Release.ps1 -Python .venv\Scripts\python.exe
```

Python 3.14 and, for the launcher and the in-game probe, the Visual Studio C++ build tools. The
app itself uses only Python's standard library, Tk and Mozilla's certificate bundle.
[CONTRIBUTING.md](CONTRIBUTING.md) has the layout of the source and the tests,
[SECURITY.md](SECURITY.md) how to report a vulnerability.

## Credits and licence

MIT. The installer engine began as a fork of [DLSS5-Autopilot](https://github.com/Kizzuwatnaa/DLSS5-Autopilot)
([what was taken and what differs](app/UPSTREAM.md)). ReShade, OptiScaler, RenoDX, DLSS5-Feeder and
the other components are downloaded from their authors when a route needs them and keep their own
licences: [credits](CREDITS.md), [licences](LICENSE.md). Not affiliated with NVIDIA, AMD or Intel.
