# Changelog

## 3.0.0 - 2026-12-25
The app now covers everything around DLSS in a game, not only its files, and every change it makes is written down and can be taken back from one place.

**New**
- **Driver settings per game** (tab **driver & Windows**): DLSS model and quality mode, Ray Reconstruction model and mode, frame generation 2x to 6x or dynamic and its model, the newest DLSS files the driver holds, Smooth Motion, low latency mode, frame caps, vertical sync, power mode, filtering, Resizable BAR and the Vulkan/OpenGL window. Each row says when a value comes from NVIDIA or from a setting made for every program. No file in the game folder changes.
- **Windows settings per game**: graphics card, full screen optimisations, display scaling, run as administrator.
- **my PC**: checks the graphics card, driver, Windows, graphics scheduling, Visual C++ files, overlays, folder protection and free space; shows or hides NVIDIA's DLSS label; clears shader caches; frees backups that are identical to the file in the game; lists every change in force in every game, with one button that puts all of it back; and keeps a history.
- **OptiScaler picture controls**: render scale, output scaling, sharpness and texture sharpness per game, beside the frame cap.
- **Several games at once**: Ctrl+click games in the library to update their DLSS files, set or take back driver settings, or hide them together. A batch can be stopped after the game it is on.
- **Library**: three cover sizes, sorting by launcher, graphics API, route and status, filters by state, the DLSS version on each cover, and play from the page of a game with neural rendering installed.
- **Choose a build**: give one game an earlier DLSS build signed by NVIDIA when the newest does not suit it, in the window or with `--update-dlls --build`. "Update all" then leaves that game alone.
- The background download of a new version of this app can be turned off in the help menu.
- **RTX Remix**: GTA IV installs again. Its project now publishes the renderer as a second file, and both parts go in and come out together. Of a release with several files, developer tools are never taken for the mod.
- **Command line**: `--list-games`, `--scan-all`, `--update-all`, `--restore-all`, with JSON output that also names a publisher that could not be reached. A failure ends with exit code 1 and an `error:` line; these four put it in the JSON. `DLSS5-AIO-cli.cmd` beside the program waits for the result, for scripts and for `>` in PowerShell.
- The installer engine is up to date with DLSS5-Autopilot 3.0.1, with this fork's recovery rules kept.

**Safer**
- Driver and Windows settings are only taken back while they still hold the value this app wrote. What you or another program set since stays.
- Anti-cheat: Call of Duty (Ricochet) and Marvel Rivals were read as clean, and a Skyrim mod file named "Ricochet" blocked Skyrim. Both are fixed. A folder that cannot be read counts as unknown instead of clean, and installing into a protected game from the command line needs `--allow-anticheat`. When a protected game still has files this app replaced, putting the game's own back is the first thing its row offers.
- Downloads: components are checked against the SHA256 GitHub publishes, cached files are checked again before use, and redirects are held to the listed hosts.
- **restore original** checks the backup before it writes, and keeps it when it is damaged.
- A reinstall, repair or route change that fails, for whatever reason, puts the earlier installation back as it was, also without internet. After a crash the next install, repair or uninstall of that game does it, and so does an update or **restore original** of its DLSS files.
- An uninstall that stopped half way, because a file was still in use, and an installation after it lost the game's own DLLs. The originals now survive a stop at any step, in any order.
- When a game or an RTX Remix mod updates a file this app had replaced, **uninstall** and **restore original** keep the new file instead of bringing the old one back, and a repair or another update backs up the new one.
- A game that moved to another library can be taken back completely, and a damaged installation record no longer locks the game.
- An installation whose shaders would go through a linked folder into other games is refused before anything is written.
- A folder with a second copy of OptiScaler no longer makes every installation fail. The copy is moved aside and comes back on uninstall.
- When an installed game crashes within two minutes of starting, the app says so and offers to install without neural rendering.
- An RTX Remix mod is only added or removed while the game is closed, and asks about an anti-cheat like every other change. It can be removed after you changed its settings; your version of the file is kept beside it.
- Windows' own tools are started by their full path. A `tasklist.exe` beside the app is never run.
- The DLL updater no longer follows folder links out of the game folder, and a full disk is noticed before anything is written.

**Better detection**
- The right program is found for Black Desert, Silver Palace, Skyrim, Garry's Mod, Noita, Koikatsu, Fortnite, tModLoader and others that ship a launcher, editor or patcher beside the game.
- Unity 6, SDL2, Electron and Game Pass games no longer get the wrong graphics API, and Game Pass games list their DLLs.
- Battle.net games are found through the launcher's own entries in Windows, wherever they are installed.
- A game with an online mode says so before a DLL is changed, and **update all** leaves out games that are only played online.
- DLSS files that a mod brought are shown and left alone.
- A game kept in a folder such as `Games` or `Game` is listed under its own name, and choosing a folder games are kept in, such as `Games` or `SteamLibrary`, adds every game in it (#5). A folder that an earlier version added as one game is split when you add it again; what you chose for it goes to the game it stood for.
- Baldur's Gate 3: `bg3.exe` is set up for Vulkan, which it draws with. It was read as DirectX 12. The page says that `bg3_dx11.exe` is the other one.
- ELDEN RING and NIGHTREIGN say before an installation what Easy Anti-Cheat means for it and how to start the game offline (#6).

**did it work? and shared results**
- After "The add-on's pipeline failed" and other failures the app did not count as one, the next route is now offered (#9). When frames had been drawn before it, the app says so and asks you.
- A shared result that did not work also says what the check found: the step that failed, or the file Windows saw crashing (#9). The question before it opens shows the same words.
- A shared result, the measurement and the work area belong to the route that was played, also when another one is selected on the page by then (#6).
- When there is no trace that the game was started, **share the result** asks you instead of noting a failure. It no longer appears after an installation that did not finish.

**Faster**
- A scan reads several games at a time and each folder once; the watcher in the tray uses a fraction of the processor time it did; the library and the DLSS files page only draw what is on screen, so 400 games open as fast as 40.

**The window**
- Tab, Shift+Tab, Return, Space and the arrow keys reach everything. Touchpads scroll. Menus stay inside the window. Text and outlines have more contrast. The window follows the scaling of the monitor it is on.
- A button that cannot be used now says why. A question that cannot be taken back starts on cancel.
- "Runtimes" is now called **DLSS files**, and much of the wording is plainer, in all five languages.

**The package**
- Python 3.14.11 with OpenSSL 3.5.10 instead of 3.12.10 with 3.0.16. The download has 102 files instead of 1013.
- Releases are built, tested and signed by GitHub Actions from the public source; `gh attestation verify` checks a download.
- The old folders 01 to 06 have been removed from the repository. They stay in its history and in the v1.4.8 release.

## 2.2.5 - 2026-11-25
- Command line: a game given by a relative path (`DLSS5-AIO.exe "Game" --scan-dlls` from the folder above it) read every runtime version as blank, and `--update-dlls` then reported a 3.7.20 DLL as "is current" and left it alone. Windows' version API resolves a relative file name through the DLL search path, and the release's launcher removes the working folder from that path. The version reader now always passes an absolute path; an absolute target always worked, and the window was never affected.
- A runtime whose version cannot be read is now reported as "no version could be read from the file - left unchanged" instead of "is current".
- The package check runs a relative-path `--scan-dlls` on a fixture game from the packaged executable, so this cannot come back unnoticed; the 2.2.4 release fails that check.
- The legacy refresher test put its scratch folder beside the repository, which the refresher correctly skips when the clone sits under a folder named `Backup`; it now uses the system temp folder (CI keeps using the runner's temp folder).
- README rebuilt around the real interface and terminal runs, with a command table and the built-in runtime versions in one place.

## 2.2.4 - 2026-11-13
Fixes from a whole-project audit.
- Runtimes page: a game that keeps each vendor's runtime in its own folder (the Unreal plugin layout) lost every DLL after the sixth. The folder search stopped at six matches, a limit meant for the route detector, while twelve runtime families are tracked. The page now lists them all.
- Game scan: Xbox, Amazon, emulator and plain `Games` folder searches only looked at drives C to H (C to J for folders). Every local fixed or removable drive is searched now, so a library on a later letter is found. Network and optical drives are not added.
- Unreal Engine installs (`UE_5.x`, "Unreal Engine") are not listed as games.
- Runtime check: a publisher build newer than the built-in list was downloaded again on every start until a release pinned it. It is now kept and re-verified from the cache (file id and publisher signature) instead.
- Runtime check: the lookup at the start of a run spent seven of GitHub's 60 anonymous API requests an hour. It now spends four the first time and none for the next six hours; **check again** still asks the publishers.
- An installation started after **check again** found a newer NVIDIA build now uses that build instead of the one from before the check.
- Downloads on a fresh Windows: the release now carries Mozilla's CA certificate bundle (certifi). The code already expected one and the build never shipped it, so a PC whose root store had not yet fetched GitHub's root could fail its first download with a certificate error. The package check refuses a build without the bundle.
- Help menu: "how it works" opened a README section that no longer exists; "compatibility list" opened the issue tracker and is now called "issues and reports".
- Documentation: README, START-HERE, runtime sources and the upstream notes described the runtime sources as they were before 2.2.0.

## 2.2.3 - 2026-11-01
- Antivirus false positive fixed at the source: Microsoft Defender's ML signatures flagged the shipped `DLSS5-AIO.exe` (`Trojan:Win32/Bearfoos.B!ml`, reproduced locally on the 2.2.2 release bytes). The trigger is the launcher stub that ships inside the PyInstaller wheel, not the app. The build now compiles that launcher from the pinned PyInstaller sdist with MSVC (`scripts/Build-Bootloader.ps1`) and the same app scans clean on the same signature set. A machine without MSVC keeps the stock stub and the build log says so.
- Anti-cheat: XIGNCODE3 was missed in games that keep it deep in a busy folder - Black Desert Online's `bin64\XignCode`, behind more than eighty files in the same folder. The scan stopped counting at 80 names per folder; it now reads them all. The whole-word rule that keeps `vanguard_outfit.pak` from counting as Riot Vanguard is unchanged.
- No gameplay, runtime or recovery behaviour changed in this release.

## 2.2.2 - 2026-10-31
- Neural rendering: the model is a choice on every route that can honour it, not only on OptiScaler. `nvngx_dlssnr` 310.9.16 carries two models - A, the September one, and B, the smaller FP8 model that is up to 40% faster at the same settings - and the tool writes the choice where each consumer reads it: `[RenoDX.DLSS5] NRPreset` in ReShade.ini for native, bridge, feeder and neural-upstream, `[DlssNr] Preset` in OptiScaler.ini for the OptiScaler routes.
- The row was mislabelled: it offered "Preset 1", "Preset 2" and a "Preset 3" that does not exist. The fork's own menu calls the key "NR model" with Automatic / Original / Optimized, and prints "Unavailable preset" for 3. Automatic leaves the runtime's default, which is model B on 310.9.16.
- Picking model B while a 310.8.x `nvngx_dlssnr` is installed now says so in the install notes - that runtime has no model B and falls back to its own default - instead of leaving a setting that silently does nothing.
- Pre-install driver note: on 621.01 and newer, a renodx-dlss5 build picked by hand (8.5, 10.8) crashes the game at startup with an access violation reading `nvngx_dlssnr.dll`. The automatic 4.55 pin on 616.64+ is unaffected; the note says to leave the build on Auto.

## 2.2.1 - 2026-10-30
- tModLoader (Terraria's mod loader, a Steam app people launch to play) is a game again: 2.2.0 wrongly listed it with the tools it hides.
- A game whose AMD FSR upscaler or frame-generation DLL is older but which has no AMD loader beside it (Helldivers 2, for one) no longer keeps a lit Update button: AMD's split builds only work with their loader and one cannot be supplied, so that line is shown as blocked with the reason and the game reads as up to date.

## 2.2.0 - 2026-10-30
- Runtimes: NVIDIA SR/RR/FG now pin the publisher's own signed 310.9.16 SDK (the community mirror stays as an alternative), AMD FSR loader, upscaler and frame generation move to FidelityFX SDK 2.4.0 (2.3.0.4555 / 4.1.2.4555 / 4.0.2.4555), Intel XeSS 3.0.2 confirmed current.
- Live refresh: the first lookup of each run and every Check again read NVIDIA's, AMD's and Intel's repositories and take any newer file that matches GitHub's blob id and carries the publisher's valid signature; failures keep the verified pins. Installation routes use the same newest build.
- Games: tools and utilities a store lists (SteamVR, SlimeVR, OVR Toolkit, tModLoader, Steamworks redistributables, Creation Kit, SDKs, dedicated servers, Proton and similar) are no longer shown as games, including from a previously saved library.
- Runtime page: files already updated in an anti-cheat game now read as changed like any other game's; only the not-yet-updated lines stay dimmed.
- New application icon: a pixel-built 5 on a dark tile.

## 2.1.0 - 2026-10-30
- New visual identity, replacing the look inherited from Autopilot: a conservation-record design. Neutral studio-grey ground, paper accession tags for games and chips, a scale-bar ruler for navigation and filters, vendor swatches (NVIDIA, AMD, Intel) in the runtime ledger, DIN-style Bahnschrift type, tag-shaped clipped-corner buttons, cyanotype blue as the single action colour and vermilion for risk only.
- Navigation moves from the left icon rail to a top bar with the pages set on the ruler; the log, help and watch controls keep their places on the right and bottom.
- Library, runtime updates, game, remix and VR pages recomposed; covers missing from a game show a lettered specimen plate instead of a controller icon. The page tint that followed the hovered cover is gone.
- New application icon and logo. Behaviour, safety logic, recovery and tests are unchanged.

## 2.0.2 - 2026-10-29
- Ship a one-folder build (`DLSS5-AIO.exe` + `_internal`) instead of a self-extracting single file. The 2.0.1 single-file EXE was blocked by Microsoft Defender (`Trojan:Win32/Suschil!rfn` on the ZIP, `Wacatac.B!ml`/`Contebrew.A!ml` on the EXE); these were false positives from the packed-executable layout. The one-folder build scans clean. No standalone EXE asset is published any more.
- Fix self-update on current Windows builds: the swap helper is now launched as `.\swap.bat` because `cmd /c <bare name>` no longer resolves from the working directory.
- Build script works from a virtual environment and Python versions without bundled Tcl/Tk notices (official Tcl/Tk license texts are vendored in `app/`).

## 2.0.1 - 2026-10-15
- Fix installer backup failures, interrupted writes and recovery records; preserve later personal edits and unowned files during reinstall, removal and optional-component changes.
- Constrain all recovery paths to the game and retain originals/records when recovery fails. Legacy records without byte ownership require conservative recovery.
- Bind caches to source URLs and archive digests, serialize cache/profile mutations, bound transfers and validate archive entries before extraction.
- Verify the entire self-update package and preserve rollback files when native replacement fails. Require a valid NVIDIA publisher signature for new unpinned mirror runtimes.
- Prevent shutdown or overlapping modal actions from terminating active writers; fix CLI recovery gates and unsupported check exit status.
- Correct native-upscaler detection, preserve preferences/configuration, redact issue-report details, and restore missing DLLs in the legacy refresher.
- Add failure-injection, concurrency, native Windows and component recovery checks from the whole-project re-audit.

## 2.0.0 - 2026-10-14
- Add a portable game-focused application with game discovery, renderer/architecture detection, installation previews, neural-rendering routes, diagnostics and removal.
- Combine compatible NVIDIA, AMD FidelityFX and Intel XeSS runtime maintenance in one page, with verified downloads and originals retained.
- Reuse the MIT-licensed DLSS 5 Autopilot game engine; isolate AIO settings and omit screen/video workflows.
- Add cross-process game write locking and detect same-version file changes during downloads.
- Fix the legacy refresher's backup, replacement and restore failure handling; validate pack sources and protect later personal edits.
- Replace universal compatibility and anti-cheat-safe claims with explicit support boundaries.
- Record the October 16 faster neural-rendering model as upcoming, separate from October 13 Frame Generation beta.

## 1.4.8
- Original manual component pack and PowerShell DLL refresher. Its release and archive hashes remain available for rollback.
