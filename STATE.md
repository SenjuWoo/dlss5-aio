# State

What is true now, for whoever works here next. History is in `CHANGELOG.md` and Git.

## Where things are

| | |
| --- | --- |
| App | `app/dlss5_aio.py` (window and command line), `app/core` (engine), `app/core/ui` (window), `app/lang` (five languages) |
| Tests | `app/tests`; `python scripts/check.py` is what CI runs |
| Build | `scripts/Build-Release.ps1` (needs PowerShell 7 or 5.1, not Git Bash), `app/aio.spec`, `requirements-build.txt` (hashes) |
| Rules | `docs/AUDIT.md` (recovery), `docs/RUNTIME-SOURCES.md` (downloads), `DESIGN.md` (look), `app/UPSTREAM.md` (what came from where) |

## How the parts fit

- `installer.py` is the only writer of an installation: backup, checkpoint, staged write, hash, record. Every route and option goes through its helpers. `gamelock.exclusive` guards every write into a game.
- `dlssupdate.py` replaces DLSS, FSR and XeSS files and keeps its own record; its backups and the installer's can sit on one file, see the invariants at the top of that file.
- `nvprofile.py` (driver), `gpupref.py` and `tweaks.py` (Windows) write settings; `ledger.py` records each with the value before it, and `putback.py` takes any of them back only while the value is still ours.
- An undo ends at what belongs to the game now: a DLL that is not ours, in a game whose program changed since the record was made (`installer._games_own_now`, `dlssupdate._game_updated`), stays, and the older original goes aside. Without that change it is somebody's edit: kept beside the original that comes back.
- Folders and backups are made after the record names them, and the record is written before the swap, so a process that ends anywhere leaves something an uninstall can finish. The install a new one replaces is kept whole in `.dlss5-aio-previous` until then, with the date of the game's program; it goes back only while its record is there (`installer._kept`), and before anything else changes the game's files (`installer.finish_cut_off`).
- `foldertree.py` lets one scan read every folder once; whoever is about to write calls `dlss.forget_walk()` first.
- `runtimecatalog.py` holds the pinned publisher builds and asks the publishers for newer ones. `DLSS5_AIO_OFFLINE=1` turns off every lookup nobody asked for.

## Rules learned the hard way

- Never re-dump `app/lang/*.json`: they are grouped by hand. Every key exists in all five files; a test checks that and that no English literal reaches the window.
- `tests/test_all.py` is upstream's suite, adapted. It is one long script that ends at its first exception, so `check.py` leaves it out; `test_aio_m_engine_reference.py CLONE` runs it statement by statement and compares it with an upstream clone. Known differences are listed there with their reason.
- A new verdict in `core/diagnose` needs its stage in `core/verdicts.py`: without one no other route is offered and a shared result says nothing. `test_aio_fix_verdicts.py` checks it.
- What a person chose for a game is kept by its folder: name, hidden, graphics API, 32/64-bit, held DLSS files, own picture. Never give a listed game another folder; `_by_own_folders` carries them when a folder of games that 2.x listed as one is added again.
- Results shared from the app are issues of this repository. The list the app reads is DLSS5-Autopilot's own, so read and answer ours by hand.
- Run tests with an isolated `LOCALAPPDATA`, `APPDATA`, `TEMP` and `TMP`; `check.py` does. Game folders, the registry and the driver's profiles are read-only for tests.
- A PyInstaller stock start program is flagged by Defender's heuristics, so the release compiles its own (`scripts/Build-Bootloader.ps1`).
- `nvngx_dlssnr` 310.9.16 with RenoDX 4.7 fails on the 32-bit helper route; that route keeps 310.8.
- Not offered on purpose: DirectStorage, the D3D12 Agility SDK and `amdxcffx64` (not a game's to replace); driver settings that need administrator rights.

## Release steps

1. Version in `app/core/update.py`, entry in `CHANGELOG.md`, `python scripts/check.py`, `scripts/Build-Release.ps1`.
2. Push, wait until every check on that commit is green, look at Dependabot, code scanning and secret scanning. A pull request's findings are listed only under its own ref (`code-scanning/alerts?ref=refs/pull/<n>/head`), and its scan reports changed lines only: the scan of `main` counts.
3. Tag that commit on `main`. The release workflow takes the ZIP that CI built, tested and attested for it, publishes it and compares the public bytes.

## Status

3.0.0 is the current version, tag `v3.0.0` on `main`. Not tried: installing into real games and playing them, the administrator prompt for NVIDIA's on-screen label, a second monitor with another scaling, a touchpad, Battle.net on a PC that has it, translations read by native speakers.
