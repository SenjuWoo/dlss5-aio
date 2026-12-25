# Where the installer engine comes from

The game installation engine is adapted from the MIT-licensed
[DLSS5-Autopilot](https://github.com/Kizzuwatnaa/DLSS5-Autopilot). Its copyright and
license are retained in [UPSTREAM-LICENSE.txt](UPSTREAM-LICENSE.txt).

| | Upstream commit | Version |
| --- | --- | --- |
| Fork point | `f7e347c6493361e30c6609f40be66ee2e77677ce` | 2.0.8 |
| Merged for 3.0.0 | `b04f044b` | 3.0.1, the Python application |

The merge was a three-way merge per file, with the fork point as the base. The look of the
window (palette, type, navigation, controls, icon, page layouts), the DLSS files page, the driver
and Windows settings, the change record, **my PC** and the command line for the whole library are
this project's own; see [DESIGN.md](https://github.com/SenjuWoo/dlss5-aio/blob/main/DESIGN.md).

## What this fork does differently

- **Every write goes through recovery.** Files are staged, compared by hash and swapped in; the original is copied and checked first; a record is saved before each step, and a failure rolls back. Upstream's newer routes and options were moved onto the same helpers.
- **Ownership is proven, not assumed.** Uninstall removes a file only while it still is the file that was installed. Files changed later are kept beside the restored original. Without a record nothing is guessed: files are left for you to review.
- **Downloads are bound to their source.** A cached package is used only when it came from the address it is asked for and still has its recorded hash. Sizes, redirects, archive contents and unpack time are limited.
- **DLSS files and neural rendering are separate jobs.** The pinned list of publisher builds and its live check are this project's own.
- **Registry and driver changes are recorded** with the value they replaced, and taken back only while the value is still the one written here.
- **Anti-cheat games are held back**, in the window and on the command line.
- **Nothing is shared with Autopilot** at run time: profile, cache, log, mutex and updater are separate, and its settings are neither read nor changed. The names of the record and backup files in a game folder are the same, so an installation made with Autopilot is recognised. Autopilot does not know this app's locks; do not run both on one game.

## Left out on purpose

- Screen capture, clips, streaming, mirroring, share cards, and video and image processing.
- The Steam Deck and Linux parts and the separate Rust window.

## What it still reads from upstream

The library can show what worked for other people. That comes from the public results list in the
DLSS5-Autopilot repository, a file read without sending anything about you. **view > read what worked
for others** turns it off. Results you report go to this repository's issue tracker, and only when
you submit the form.

## The in-game probe

`probe/` is upstream's ReShade add-on under this app's name, without the clip recorder. It is
compiled during the release build and never committed as a binary. Its sources and headers are
listed in [probe/README.md](https://github.com/SenjuWoo/dlss5-aio/blob/main/app/probe/README.md).

## Tests

`tests/test_all.py` is upstream's own suite, adapted to this fork. The files named
`test_aio_*.py` are this project's. `python scripts/check.py` runs all of them offline.
`test_install.py` and `test_clean_machine.py` download the real components and are run by hand.
