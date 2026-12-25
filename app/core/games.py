r"""Finding installed games: Steam, Epic, GOG, emulators, manual folders.

Nothing is executed; library files are read and executable headers inspected.
Scanning is entirely local - no network access.
"""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
import pathlib
from pathlib import Path

from . import emulators, engineinfo, foldertree, log, pe, steaminfo

# If a game folder contains one of these, we have already installed there.
# Any of these next to the executable means we (or an older release of this
# tool) have installed here. The bridge and native routes leave no feeder
# add-on, so the manifest name is part of the check.
MARKER_FILES = ("dlss5-feed.addon64", "dlss5-feed.addon32", "dlss5-feed-helper.addon64",
                "dlss5-bridge.addon64", "dlss5-autopilot.json",
                "dlss5kur-kurulum.json", "dlss5-installer.json")


# An install that was being replaced when the program stopped: whole, and put
# back by the next install or uninstall.
KEPT = ".dlss5-aio-previous/index.json"

_ROLLED: dict = {}


def _rolled_back(record: Path) -> bool:
    """A record a failed fresh install left holding only its reason (2.0.6).

    Nothing of that install is in the folder, so it is not an install: the
    library showed "play" and "uninstall" over a folder the rollback had
    already put back. Cached on the file's time - the library asks for
    every game on every refresh."""
    try:
        st = record.stat()
    except OSError:
        return False
    key = (str(record), st.st_mtime_ns, st.st_size)
    if key not in _ROLLED:
        from .net import ROLLED_BACK_NOTE
        # A record is written by older builds too: any shape it has must
        # read as "installed", never raise out of the library (gate 2.0.7).
        try:
            data = json.loads(record.read_text(encoding="utf8"))
            notes = data.get("notes") if isinstance(data, dict) else None
            _ROLLED[key] = (isinstance(notes, list) and ROLLED_BACK_NOTE in notes
                            and not (data.get("files") or data.get("dosyalar")))
        except Exception:
            _ROLLED[key] = False
    return _ROLLED[key]


def _isdir(p) -> bool:
    """Path.is_dir() that survives a drive letter Windows will not talk about.

    A card reader with no card, a BitLocker volume that is locked, or a
    drive that went away raise OSError 87 ("wrong parameter") from stat()
    instead of returning False, and one such letter used to take the whole
    Xbox / folder / emulator scan down with it (issue #2).
    """
    try:
        return pathlib.Path(p).is_dir()
    except OSError:
        return False

# What to tell someone whose Xbox / Game Pass folder cannot be written to.
# One sentence, shared with the installer so both places say the same thing.
XBOX_HINT = ("Windows does not let anything write into this Xbox / Game Pass "
             "folder. Only games whose publisher allows modding have 'Enable "
             "mods' (or 'Manage > Files > Browse') in the Xbox app; if yours "
             "has it, turn it on and press rescan. If it does not - Microsoft "
             "Flight Simulator, most Store titles - no tool can change this "
             "folder, and the Steam version of the game is the one that can "
             "be set up.")
# A protected executable is a different thing from a locked folder (#157,
# Forza Horizon 6): the exe cannot be opened, the folder beside it can be
# written. What is lost is what the exe would have told us.
XBOX_EXE_HINT = ("Windows protects this Xbox game's executable, so the tool "
                 "cannot read it. Choose 64-bit or 32-bit in the game's "
                 "details (almost every Game Pass game is 64-bit) and check "
                 "the graphics API there - that guess comes from the files "
                 "beside the game, not from the game itself.")
# The same unreadable exe outside a store folder (#897: a Game Pass library on
# another drive). The Xbox wording would send somebody to an app that has
# nothing to do with their game, so it says the same without it.
EXE_PROTECTED_HINT = ("Windows does not let the tool read this game's "
                      "executable. Choose 64-bit or 32-bit in the game's "
                      "details and check the graphics API there - that guess "
                      "comes from the files beside the game, not from the "
                      "game itself.")
# ...and in the game's settings, where the choice has already been made.
XBOX_EXE_CHOSEN = ("Windows protects this executable: the architecture is "
                   "the one its Xbox package names or the one chosen in the "
                   "game's settings, and the graphics API is "
                   "chosen there or guessed from the files beside the game - "
                   "neither is read from the game.")

# A program that is no game (desktop_app). The person's own choice of an API
# outranks it.
DESKTOP_APP = ("This is a Windows desktop program, not a game that draws with "
               "Direct3D, Vulkan or OpenGL itself, so DLSS 5 has nothing to work "
               "on. If that is wrong, choose its 'graphics api' in the game's "
               "settings.")

# Seconds for the one repeat of a search that ran out of time
RETRY_SECONDS = 30.0
# A store's program this many times smaller than the best candidate only starts it
STARTER_SHARE = 10

# Folder names Windows keeps under its own ownership for store games. Exact
# segment match on purpose: ModifiableWindowsApps is the one that IS meant
# to be touched and must not be caught by a substring test.
_LOCKED_STORE_DIRS = ("xboxgames", "windowsapps")


def is_locked_store_path(path: Path) -> bool:
    r"""Is this path inside C:\XboxGames or a WindowsApps folder?

    Says nothing about read or write access; callers must probe separately.
    """
    try:
        parts = Path(path).parts
    except TypeError:
        return False
    return any(p.lower() in _LOCKED_STORE_DIRS for p in parts)


def _xbox_locked(g: Game) -> bool:
    """Warn about EXE protection without inferring directory write access."""
    # Any folder, not only C:\XboxGames and WindowsApps: a Game Pass library
    # on another drive has a name of the person's choosing, and its protected
    # exe was refused as "Cannot read ... Errno 13" with no way to choose the
    # architecture (#897).
    if g.exe is None:
        return False
    try:
        with open(g.exe, "rb") as f:
            f.read(1)
    except PermissionError:
        g.exe_warning = (XBOX_EXE_HINT if is_locked_store_path(g.exe)
                         else EXE_PROTECTED_HINT)
        log.write(f"{g.name}: {g.exe} is protected - {g.exe_warning}")
        return True
    except OSError:
        return False
    return False


@dataclass
class Game:
    name: str
    folder: Path                 # the game's root folder
    exe: Path | None = None      # chosen executable
    bitness: int | None = None   # 32 / 64
    api: str = "?"
    api_why: str = ""
    api_detected: str = ""          # what the executable said, before any override
    source: str = "Manual"       # Steam / Epic / GOG / Emulator / Manual
    candidates: list[Path] = field(default_factory=list)
    error: str = ""
    emu: object | None = None    # emulators.Profile, when applicable
    install_root: Path | None = None   # folder an earlier install wrote to
    kind: str = "game"             # "game" or "video" (a player, no depth)
    exe_warning: str = ""          # protected Xbox EXE; not a write-access verdict
    partial: bool = False          # read under a time limit that ran out
    appid: int = 0                 # Steam's number for it
    # who named the exe: "" our ranking, "store", "file" (added by hand), or
    # "hand" (picked in the game's settings: it stays)
    exe_from: str = ""

    @property
    def install_dir(self) -> Path:
        r"""Where files go: next to the executable.

        In many games the exe is not in the root (e.g. Kingdom Come 2 ->
        Bin\Win64MasterMasterSteamPGO\KingdomCome.exe). The ReShade proxy must
        sit beside the executable or it is never loaded.

        Once an install has happened, the folder it wrote to wins - see
        `adopt_previous_install`.
        """
        if self.install_root is not None:
            return self.install_root
        return self.exe.parent if self.exe else self.folder

    @property
    def installed(self) -> bool:
        """Has this tool (or an older release of it) set this folder up?

        The install record is the real answer. An add-on file alone is not:
        a Downloads folder full of components someone fetched by hand used
        to show as "installed" - so a loose add-on only counts when a loader
        (ReShade's proxy, a Vulkan layer install, or OptiScaler) sits beside
        it.
        """
        d = self.install_dir
        records = [d / m for m in MARKER_FILES if m.endswith(".json")]
        if any(p.is_file() and not _rolled_back(p) for p in records) or _still_kept(d):
            return True
        if not any((d / m).is_file() for m in MARKER_FILES if not m.endswith(".json")):
            return False
        loaders = ("dxgi.dll", "d3d11.dll", "d3d12.dll", "d3d9.dll", "d3d10.dll",
                   "opengl32.dll", "winmm.dll", "version.dll", "dbghelp.dll",
                   "ReShade.ini", "OptiScaler.ini")
        return any((d / n).is_file() for n in loaders)

    @property
    def bit_label(self) -> str:
        return f"{self.bitness}-bit" if self.bitness else "?"


def _still_kept(d: Path) -> bool:
    """Is an install kept here that has yet to go back? An index alone says
    nothing: another program had it open when the rest was cleaned up."""
    index = d / KEPT
    try:
        return index.is_file() and any(p.name != index.name for p in index.parent.iterdir())
    except OSError:
        return True


def _store_exe(g: Game, said) -> None:
    """Start from the program a store names. Not when that is a launcher or
    lies outside the game's folder: then the search alone decides."""
    if not isinstance(said, str) or not said.lower().endswith(".exe"):
        return
    rel = pathlib.PureWindowsPath(said)
    if rel.anchor or ".." in rel.parts:
        return
    exe = Path(g.folder, *rel.parts)
    try:
        if exe.is_file() and pe.looks_like_game(exe) and not pe.launcher_like(exe):
            g.exe, g.exe_from = exe, "store"
    except OSError:
        pass


# ---------------------------------------------------------------- Steam

def _steam_root() -> Path | None:
    try:
        import winreg
        for hive, key in ((winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam"),
                          (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam")):
            try:
                with winreg.OpenKey(hive, key) as k:
                    for val in ("SteamPath", "InstallPath"):
                        try:
                            p = Path(winreg.QueryValueEx(k, val)[0])
                            if p.is_dir():
                                return p
                        except OSError:
                            pass
            except OSError:
                continue
    except Exception:
        pass
    for guess in (r"C:\Program Files (x86)\Steam", r"C:\Program Files\Steam"):
        if Path(guess).is_dir():
            return Path(guess)
    return None


def _steam_libraries(root: Path) -> list[Path]:
    libs = [root]
    vdf = root / "steamapps" / "libraryfolders.vdf"
    try:
        text = vdf.read_text(encoding="utf8", errors="replace")
    except OSError:
        return libs
    for m in re.finditer(r'"path"\s*"([^"]+)"', text):
        p = Path(m.group(1).replace("\\\\", "\\"))
        if p.is_dir() and p not in libs:
            libs.append(p)
    return libs


def _manifest(acf: Path) -> tuple[int, str, str, bool] | None:
    """(appid, name, folder, installed) out of an appmanifest, None when it
    cannot be read or names no folder."""
    try:
        t = acf.read_text(encoding="utf8", errors="replace")
    except OSError:
        return None

    def said(key: str) -> str:
        m = re.search(rf'"{key}"\s*"([^"]+)"', t)
        return m.group(1) if m else ""
    folder, number, state = said("installdir"), said("appid"), said("StateFlags")
    if not folder:
        return None
    # StateFlags carries 4 when the game is fully installed. One that is
    # queued or still downloading has a manifest and a folder - Battlefield 6
    # sat in the list as an empty folder with StateFlags 1042 - and there is
    # nothing to install into until it is finished.
    return (int(number) if number.isdigit() else 0, said("name"), folder,
            bool(int(state) & 4) if state.isdigit() else True)


def _steam_ids(root: Path) -> list[int]:
    """Every app installed in any of Steam's libraries."""
    out = []
    for lib in _steam_libraries(root):
        try:
            names = os.listdir(lib / "steamapps")
        except OSError:
            continue
        out += [int(m.group(1)) for m in (re.fullmatch(r"appmanifest_(\d+)\.acf", n) for n in names) if m]
    return out


def steam_app(g: Game) -> steaminfo.App | None:
    """What Steam's own files on this PC say about this game: its type, what
    it starts with, whether it is played online. None for every other game.

    Reads files the first time: worker threads only."""
    if not g.appid:
        return None
    root = _steam_root()
    if root is None:
        return None
    return steaminfo.apps(root, [g.appid], more=lambda: _steam_ids(root)).get(g.appid)


def _the_game(listed: list[tuple[int, str]], apps: dict) -> tuple[int, str]:
    """Which of the apps in one folder is the game: a creation kit or a
    server is installed into the folder of the game it belongs to."""
    def program(entry) -> bool:
        app = apps.get(entry[0])
        return bool(app and app.program) or _tool_name(entry[1])
    return min(listed, key=program, default=(0, ""))


def _steam_id(folder: Path) -> int:
    r"""Steam's number for a folder chosen by hand, in or below
    <library>\steamapps\common\<game>; 0 for every other."""
    low = [p.lower() for p in folder.parts]
    at = next((i for i in range(len(low) - 2) if low[i:i + 2] == ["steamapps", "common"]), None)
    root = _steam_root() if at is not None else None
    if root is None:
        return 0
    try:
        found = [_manifest(p) for p in Path(*folder.parts[:at + 1]).glob("appmanifest_*.acf")]
    except OSError:
        return 0
    listed = [e[:2] for e in found if e and e[2].lower() == low[at + 2]]
    return _the_game(listed, steaminfo.apps(root, [e[0] for e in listed], more=lambda: _steam_ids(root)))[0]


def scan_steam() -> list[Game]:
    root = _steam_root()
    if not root:
        return []
    out: list[Game] = []
    programs: list[str] = []
    seen: set[Path] = set()
    for lib in _steam_libraries(root):
        apps = lib / "steamapps"
        common = apps / "common"
        if not common.is_dir():
            continue
        # what is installed in each folder: (appid, name), more than one where a
        # creation kit or a server shares the game's folder
        listed: dict[str, list[tuple[int, str]]] = {}
        # Steam deletes a game's appmanifest when it is uninstalled and
        # leaves the folder behind - saves, shader caches, config, sometimes
        # nothing at all. On this machine that is 29 of 32 folders in one
        # library, and every one of them used to be listed as a game the
        # tool could install into. A manifest is the only cheap proof that
        # the game is actually there.
        installed: set[str] = set()
        try:
            manifests = list(apps.glob("appmanifest_*.acf"))
        except OSError:
            manifests = []
        for acf in manifests:
            # One unreadable manifest used to abort the whole loop, and now
            # that the set decides what is shown, a file Steam happened to be
            # rewriting would have hidden every game after it.
            entry = _manifest(acf)
            if entry is None:
                continue
            appid, name, where, done = entry
            if done:
                installed.add(where.lower())
            listed.setdefault(where.lower(), []).append((appid, name))
        apps_ = steaminfo.apps(root, [appid for es in listed.values() for appid, _name in es],
                               more=lambda: _steam_ids(root))
        try:
            folders = [p for p in common.iterdir() if p.is_dir()]
        except OSError:
            continue
        for f in folders:
            rp = f.resolve()
            if rp in seen:
                continue
            seen.add(rp)
            # No manifest: believe the folder only if it still has an
            # executable of its own at the top level. That keeps a game
            # whose manifest is missing for some other reason, and drops the
            # leftovers, without walking into anything.
            # ...and never hide a folder this tool has installed into, even
            # when the game itself is gone: that is the one place someone
            # needs the entry, to press uninstall and get the leftovers out.
            if (f.name.lower() not in installed and not _has_exe(f)
                    and not _marked(f)):
                continue
            g = _steam_game(f, listed.get(f.name.lower(), []), apps_)
            if g is None:
                programs.append(f.name)
            else:
                out.append(g)
    if programs:
        log.write(f"scan Steam: left out as tools or programs by Steam's own list: {', '.join(programs)}")
    return out


def _steam_game(folder: Path, listed: list[tuple[int, str]], apps: dict) -> Game | None:
    """The game in one of Steam's folders, None when Steam says it is none."""
    appid, name = _the_game(listed, apps)
    app = apps.get(appid)
    # an install of ours is beside the program, which can sit in a subfolder
    if app and app.program and not any(map(_marked, [folder, *(Path(folder, e.exe).parent for e in app.launch)])) \
            and not any(emulators.profile_for(Path(e.exe)) for e in app.launch):
        return None
    if app and (not name or name == f"appid_{appid}"):
        name = app.name             # Steam had not fetched the title yet
    g = Game(name=name or folder.name, folder=folder, source="Steam", appid=appid)
    if app:
        _store_exe(g, app.starts)
    return g


def _has_exe(folder: Path, limit: int = 400) -> bool:
    """Is there an .exe directly in this folder? One listing, capped."""
    try:
        with os.scandir(folder) as it:
            for i, e in enumerate(it):
                if i >= limit:
                    return True     # a folder this full is not a leftover
                if e.name.lower().endswith(".exe") and e.is_file():
                    return True
    except OSError:
        return True                 # unreadable: leave it in the list
    return False


# ---------------------------------------------------------------- Epic

def _scan_epic_items() -> list[Game]:
    """The classic launcher's .item manifests."""
    man = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / \
        "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"
    if not man.is_dir():
        return []
    out: list[Game] = []
    for item in man.glob("*.item"):
        try:
            d = json.loads(item.read_text(encoding="utf8", errors="replace"))
        except (OSError, json.JSONDecodeError):
            continue
        # Epic also registers engine plugins, content packs and Unreal
        # Engine itself. A plugin's InstallLocation can be the entire engine
        # tree (Quixel Bridge), which is both a false game and a huge scan.
        # Older manifests without these flags still get inspected.
        if d.get("bIsApplication") is False or d.get("bIsExecutable") is False:
            continue
        loc = d.get("InstallLocation")
        if not loc or not Path(loc).is_dir():
            continue
        g = Game(name=d.get("DisplayName") or Path(loc).name,
                 folder=Path(loc), source="Epic")
        _store_exe(g, d.get("LaunchExecutable"))
        out.append(g)
    return out


# The new Epic Games Launcher ("Early Preview", 0.115, from October 2026) is
# installed per user and moves the games to %USERPROFILE%\Epic Games. It
# writes no .item manifests at all: every Epic game vanished from the
# library without an error (BoilR #641, steam-epic-games #26,
# Optiscaler-Client #134 - added there in 1.0.9). Its install list is
# %LOCALAPPDATA%\com.epicgames.eglv2\installations.jsonl, an append-only
# log: a header line, then one line per state change of an install. The
# last line of an installationId is its current state; an install still
# running has complete:false. There is no display name in it.
EGLV2_DIR = "com.epicgames.eglv2"


def _scan_eglv2() -> list[Game]:
    """The new launcher's installations.jsonl."""
    la = os.environ.get("LOCALAPPDATA")
    if not la:
        return []
    p = Path(la) / EGLV2_DIR / "installations.jsonl"
    if not p.is_file():
        return []
    try:
        text = p.read_text(encoding="utf8", errors="replace")
    except OSError:
        return []
    latest: dict[str, dict] = {}
    for line in text.splitlines():
        # A preview format, written by another program: a line that does
        # not parse is skipped, never the whole list.
        try:
            d = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if not isinstance(d, dict):
            continue
        iid, loc = d.get("installationId"), d.get("dir")
        if not isinstance(iid, str) or not isinstance(loc, str):
            continue                    # the header line, or an unknown record
        latest[iid] = d
    out: list[Game] = []
    for d in latest.values():
        if d.get("complete") is not True:
            continue
        loc = d["dir"]
        if not os.path.isabs(loc) or not Path(loc).is_dir():
            continue
        g = Game(name=Path(loc).name, folder=Path(loc), source="Epic")
        _store_exe(g, d.get("launchExecutable"))
        out.append(g)
    return out


def scan_epic() -> list[Game]:
    """Epic's installed games: the classic launcher, then the new one."""
    return _scan_epic_items() + _scan_eglv2()


# ---------------------------------------------------------------- GOG

def scan_gog() -> list[Game]:
    out: list[Game] = []
    try:
        import winreg
    except ImportError:
        return out
    for key in (r"SOFTWARE\WOW6432Node\GOG.com\Games", r"SOFTWARE\GOG.com\Games"):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as root:
                i = 0
                while True:
                    try:
                        sub = winreg.EnumKey(root, i)
                    except OSError:
                        break
                    i += 1
                    try:
                        with winreg.OpenKey(root, sub) as k:
                            path = Path(winreg.QueryValueEx(k, "path")[0])
                            name = winreg.QueryValueEx(k, "gameName")[0]
                            if path.is_dir():
                                out.append(Game(name=name, folder=path, source="GOG"))
                    except OSError:
                        continue
        except OSError:
            continue
    return out


# ------------------------------------------------- EA / Ubisoft / Battle.net

def _reg_walk(hive, key: str, value: str, name_value: str = "") -> list[Game]:
    """Every subkey of `key` that names an install folder in `value`."""
    out: list[Game] = []
    try:
        import winreg
    except ImportError:
        return out
    try:
        with winreg.OpenKey(hive, key) as root:
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(root, i)
                except OSError:
                    break
                i += 1
                try:
                    with winreg.OpenKey(root, sub) as k:
                        p = Path(winreg.QueryValueEx(k, value)[0])
                        if not p.is_dir():
                            continue
                        name = p.name
                        if name_value:
                            try:
                                name = winreg.QueryValueEx(k, name_value)[0] or name
                            except OSError:
                                pass
                        out.append(Game(name=name, folder=p))
                except (OSError, ValueError):
                    continue
    except OSError:
        pass
    return out


def scan_ea() -> list[Game]:
    """EA app / Origin. Battlefield and Dead Space live here, not on Steam."""
    out: list[Game] = []
    import sys as _sys
    hives = ()
    try:
        import winreg
        hives = ((winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Electronic Arts"),
                 (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Electronic Arts"))
    except ImportError:
        return out
    for hive, key in hives:
        for g in _reg_walk(hive, key, "Install Dir"):
            g.source = "EA"
            out.append(g)
    # The EA app also keeps a plain games folder.
    for guess in (r"C:\Program Files\EA Games", r"C:\Program Files (x86)\EA Games"):
        root = Path(guess)
        if not _isdir(root):
            continue
        try:
            for f in root.iterdir():
                if f.is_dir():
                    out.append(Game(name=f.name, folder=f, source="EA"))
        except OSError:
            pass
    del _sys
    return out


def scan_ubisoft() -> list[Game]:
    """Ubisoft Connect. Far Cry, Assassin's Creed, Avatar."""
    out: list[Game] = []
    try:
        import winreg
    except ImportError:
        return out
    for g in _reg_walk(winreg.HKEY_LOCAL_MACHINE,
                       r"SOFTWARE\WOW6432Node\Ubisoft\Launcher\Installs",
                       "InstallDir"):
        g.source = "Ubisoft"
        out.append(g)
    return out


def _uninstall_entries(wanted) -> list[tuple[str, Path]]:
    """(name, folder) of the programs in Windows' uninstall lists, of 64-bit
    and of 32-bit programs, whose key and command `wanted` accepts."""
    out: list[tuple[str, Path]] = []
    try:
        import winreg
    except ImportError:
        return out
    key = r"Microsoft\Windows\CurrentVersion\Uninstall"
    for hive, view in ((winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\"), (winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\WOW6432Node\\"),
                       (winreg.HKEY_CURRENT_USER, "SOFTWARE\\")):
        try:
            with winreg.OpenKey(hive, view + key) as root:
                i = 0
                while True:
                    try:
                        sub = winreg.EnumKey(root, i)
                    except OSError:
                        break
                    i += 1
                    try:
                        with winreg.OpenKey(root, sub) as k:
                            try:
                                command = str(winreg.QueryValueEx(k, "UninstallString")[0])
                            except OSError:
                                command = ""
                            if not wanted(sub, command):
                                continue
                            loc = Path(winreg.QueryValueEx(k, "InstallLocation")[0])
                            nm = winreg.QueryValueEx(k, "DisplayName")[0]
                            if loc.is_absolute() and loc.is_dir():      # some entries leave it empty
                                out.append((str(nm).strip(), loc))
                    except (OSError, ValueError):
                        continue
        except OSError:
            continue
    return out


def scan_battlenet() -> list[Game]:
    """Battle.net titles, from their uninstall entries. The keys carry only
    the game's name; the command is the launcher's own, with the game's id:
    ...\\Battle.net\\Agent\\Blizzard Uninstaller.exe" --lang=enUS --uid=fenris"""
    def title(_key, command):
        uid = re.search(r"(?i)\\battle\.net\\.*\s--uid=(\S+)", command)
        return uid is not None and uid[1].lower() not in ("battle.net", "bna", "agent")
    return [Game(name=nm, folder=loc, source="Battle.net") for nm, loc in _uninstall_entries(title)]


def scan_riot() -> list[Game]:
    """Riot's games, from their uninstall entries: "Riot Game
    league_of_legends.live". Its client has one of the same kind."""
    return [Game(name=nm, folder=loc, source="Riot")
            for nm, loc in _uninstall_entries(
                lambda key, _command: key.lower().startswith("riot game ") and "riot_client" not in key.lower())]


# Folders the Xbox app keeps beside the games. GameSave holds cloud saves in
# empty container directories and Minecraft Launcher is a launcher with a
# large runtime tree: both are unscannable, neither is a game (issue #8).
XBOX_NOT_GAMES = {"gamesave", "minecraft launcher"}


def scan_xbox() -> list[Game]:
    r"""Xbox / Game Pass.

    Discover the usual library folders. Executable read access is checked
    by enrich(); directory write access is checked by installer.preflight().
    """
    out: list[Game] = []
    roots = []
    for drive in emulators.drive_letters("CDEFGH"):
        roots.append(Path(f"{drive}:/Program Files/ModifiableWindowsApps"))
        roots.append(Path(f"{drive}:/XboxGames"))
    for root in roots:
        if not _isdir(root):
            continue
        try:
            for f in root.iterdir():
                if not f.is_dir():
                    continue
                if f.name.lower() in XBOX_NOT_GAMES:
                    continue
                # XboxGames puts the real files one level down, in Content.
                inner = f / "Content"
                g = Game(name=f.name, folder=inner if inner.is_dir() else f, source="Xbox")
                package = engineinfo.xbox_package(g.folder)
                if package:
                    if package.addon and not _marked(g.folder):
                        continue            # an expansion: files for another game
                    g.name = package.title or g.name
                    _store_exe(g, package.exe)
                out.append(g)
        except OSError:
            continue
    return out


# ---------------------------------------------------------------- emulators

# ---------------------------------------------- Rockstar / Amazon / itch / Heroic

def scan_rockstar() -> list[Game]:
    """Rockstar Games Launcher: GTA V, Red Dead Redemption 2 bought there."""
    out: list[Game] = []
    try:
        import winreg
    except ImportError:
        return out
    for key in (r"SOFTWARE\WOW6432Node\Rockstar Games", r"SOFTWARE\Rockstar Games"):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as root:
                i = 0
                while True:
                    try:
                        sub = winreg.EnumKey(root, i)
                    except OSError:
                        break
                    i += 1
                    # The launcher and Social Club register an InstallFolder of
                    # their own under the same key, and are not games.
                    if sub.lower() in ("launcher", "rockstar games launcher",
                                       "rockstar games social club", "social club"):
                        continue
                    try:
                        with winreg.OpenKey(root, sub) as k:
                            p = Path(winreg.QueryValueEx(k, "InstallFolder")[0])
                            if p.is_dir():
                                out.append(Game(name=sub, folder=p, source="Rockstar"))
                    except (OSError, ValueError):
                        continue
        except OSError:
            continue
    return out


def scan_amazon() -> list[Game]:
    """Amazon Games keeps every title under one library folder."""
    out: list[Game] = []
    base = Path(os.environ.get("LOCALAPPDATA", "")) / "Amazon Games" / "Library"
    # The launcher's SQLite db would be nicer, but the folder is enough and
    # needs no parser: each game is a folder with its exe inside.
    roots = [base]
    for drive in emulators.drive_letters("CDEFGH"):
        roots.append(Path(f"{drive}:/Amazon Games/Library"))
    for r in roots:
        try:
            if _isdir(r):
                out += [Game(name=f.name, folder=f, source="Amazon")
                        for f in r.iterdir() if f.is_dir()]
        except OSError:
            continue
    return out


def scan_itch() -> list[Game]:
    r"""itch.io app: %APPDATA%\itch\apps\<game>."""
    out: list[Game] = []
    base = Path(os.environ.get("APPDATA", "")) / "itch" / "apps"
    try:
        if _isdir(base):
            out += [Game(name=f.name, folder=f, source="itch")
                    for f in base.iterdir() if f.is_dir()]
    except OSError:
        pass
    return out


def scan_heroic() -> list[Game]:
    """Heroic (Epic/GOG/Amazon through one launcher): reads its own records."""
    out: list[Game] = []
    cfg = Path(os.environ.get("APPDATA", "")) / "heroic"
    for rel in ("legendaryConfig/legendary/installed.json",
                "gog_store/installed.json", "nile_config/nile/installed.json"):
        p = cfg / rel
        if not p.is_file():
            continue
        try:
            data = json.loads(p.read_text(encoding="utf8"))
        except (OSError, json.JSONDecodeError):
            continue
        items = data.values() if isinstance(data, dict) else data
        for it in items:
            if not isinstance(it, dict):
                continue
            loc = it.get("install_path") or it.get("path")
            name = it.get("title") or it.get("app_name") or ""
            if loc and Path(loc).is_dir():
                out.append(Game(name=name or Path(loc).name, folder=Path(loc),
                                source="Heroic"))
    return out


def is_removable(root: Path) -> bool:
    """A USB stick or external drive? Those hold backups and transfers, not
    the copy the person plays - an install landed on one (issue #18)."""
    try:
        import ctypes
        DRIVE_REMOVABLE = 2
        return ctypes.windll.kernel32.GetDriveTypeW(str(root)) == DRIVE_REMOVABLE
    except Exception:
        return False


# Folder names that say nothing about the game: "bin" was the name a report
# came in under (issue #17, World War Z lives in <game>\bin).
# Only names that are unmistakably a binaries folder: "Game", "Content" or
# "Engine" can be a real game's own folder, and walking past them would
# have named a Steam title "common".
GENERIC_DIRS = {"bin", "bin64", "binaries", "win64", "win32", "x64", "x86",
                "retail", "shipping", "release", "system", "exe", "executable",
                # #1038: Resident Evil 4 keeps bio4.exe in Bin32
                "bin32", "x86_64", "bin_x64", "bin_x86"}


# Where people and stores keep games. The name of such a folder says nothing
# about a game below it.
GAME_FOLDERS = ("Games", "Game", "Oyunlar", "Juegos", "Spiele", "Jeux", "Giochi",
                "My Games", "PC Games", "Installed Games")
STORE_FOLDERS = ("steamlibrary", "steamapps", "epic games", "gog galaxy", "ea games",
                 "ubisoft", "xboxgames", "amazon games", "battle.net", "common",
                 "riot games", "rockstar games")
_SHELVES = {n.lower() for n in GAME_FOLDERS} | set(STORE_FOLDERS) | {"gog games", "ubisoft game launcher"}
# ...and Unreal's own folder, beside the one named after the game
_NAMELESS = _SHELVES | GENERIC_DIRS | {"engine"}
_BUILD_NAME = re.compile(r"(-win(64|32|gdk))?-shipping$", re.I)


def display_name(folder: Path) -> str:
    """The nearest folder name up the path that is not a generic one."""
    for p in (folder, *folder.parents):
        if p.name and p.name.lower() not in GENERIC_DIRS:
            return p.name
    return folder.name


def title_of(folder: Path, exe: Path | None) -> str:
    """The title of a game no store names: its folder's. A folder that only
    says games are kept in it (or a whole drive, which has no name) leaves it
    to the game's own folder around it (ELDEN RING/Game), to the first one
    below it on the way to the program, then to the program: a shared result
    arrived titled "games" (dlss5-aio#5)."""
    if folder.name.lower() == "content" and folder.parent.parent.name.lower() == "xboxgames":
        return folder.parent.name
    top = next((p for p in (folder, *folder.parents) if p.name and p.name.lower() not in GENERIC_DIRS), folder)
    if exe is None or top.name and top.name.lower() not in _SHELVES:
        return top.name or str(folder)
    around = top.parent
    if around.name and around.name.lower() not in _NAMELESS and around.parent.name.lower() in _SHELVES:
        return around.name
    try:
        below = exe.parent.relative_to(folder).parts
    except ValueError:
        below = ()
    for part in below:
        if part.lower() not in _NAMELESS:
            return part
    stem = _BUILD_NAME.sub("", exe.stem)
    return top.name if top.name and stem.lower() in _NAMELESS else stem


def scan_folders() -> list[Game]:
    r"""Plain game folders people keep outside any launcher: D:\Games\X.

    "It does not list my game" was almost always one of these. Only folders
    with a game-looking name are scanned, one level deep, and only when a
    drive actually has such a folder - so this stays cheap.
    """
    out: list[Game] = []
    for drive in emulators.drive_letters("CDEFGHIJ"):
        base = Path(f"{drive}:/")
        if not _isdir(base) or is_removable(base):
            continue
        for n in GAME_FOLDERS:
            d = base / n
            try:
                if not d.is_dir():
                    continue
                for f in d.iterdir():
                    if f.is_dir() and not f.name.startswith(("." , "$")):
                        out.append(Game(name=f.name, folder=f, source="Folder"))
            except OSError:
                continue
    return out


def scan_emulators(progress=None) -> list[Game]:
    out: list[Game] = []
    for prof, exe in emulators.scan(progress):
        g = Game(name=f"{prof.name} ({prof.system})", folder=exe.parent,
                 exe=exe, source="Emulator")
        g.emu = prof
        out.append(g)
    return out


# ---------------------------------------------------------------- shared

def _marked(d: Path) -> bool:
    """Has an install of ours - or an older release's - left its record here?"""
    try:
        return any((d / m).is_file() for m in (*MARKER_FILES, KEPT))
    except OSError:
        return False


def _recorded_exe(d: Path) -> str | None:
    """The executable name the manifest in this folder was written for."""
    for name in ("dlss5-autopilot.json", "dlss5kur-kurulum.json",
                 "dlss5-installer.json"):
        f = d / name
        if not f.is_file():
            continue
        try:
            data = json.loads(f.read_text(encoding="utf8", errors="replace"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict):
            exe = data.get("exe")
            if isinstance(exe, str) and exe.strip():
                return exe.strip()
    return None


def adopt_previous_install(g: Game) -> None:
    r"""Point the game at the folder an earlier install actually wrote to.

    The executable is chosen fresh on every scan and `pe.find_game_exes` only
    ranks the candidates - so a game installed against `Bin\Win64\Game.exe`
    can be listed against a different executable the next time round.
    `install_dir` then pointed at a folder holding nothing of ours: the
    uninstall button stayed greyed out and the files stayed on disk. Reported
    as "uninstall does not work".

    So look for our record in every candidate executable's folder, and beside
    the programs that no longer count as candidates: an older version may have
    installed there. When one is found, adopt that folder - and the executable
    the manifest names, so the architecture and api shown describe the game
    that was actually patched.
    """
    here = g.exe.parent if g.exe else None
    dirs: list[Path] = []
    for d in ([here] if here else []) + [g.folder] + [c.parent for c in [*g.candidates, *pe.left_out(g.folder)]]:
        if d is not None and d not in dirs:
            dirs.append(d)
    for d in dirs:
        if not _marked(d):
            continue
        g.install_root = d
        if here is not None and d != here:
            log.write(f"{g.name}: an earlier install is recorded in {d}, "
                      f"not next to {g.exe.name}")
        chosen: Path | None = None
        want = _recorded_exe(d)
        if want and (d / want).is_file():
            chosen = d / want
        elif here != d:
            chosen = next((c for c in g.candidates if c.parent == d), None)
        if chosen is not None:
            g.exe = chosen
        return


def _starter(g: Game, top: Path) -> bool:
    """Is the program a store names only what starts `top`, the best candidate?

    PlayGTAV.exe, a bootstrapper, an updater: a fraction of the game's size,
    a launcher by name, or in front of an Unreal build that is marked as one.
    """
    if not pe.looks_like_game(top) or pe.launcher_like(top):
        return False
    if pe.launcher_like(g.exe) or not pe.looks_like_game(g.exe):
        return True
    if top.stem.lower().endswith("-shipping") and not g.exe.stem.lower().endswith("-shipping"):
        return True
    try:
        return g.exe.stat().st_size * STARTER_SHARE < top.stat().st_size
    except OSError:
        return False


def _prefer_real_exe(g: Game) -> None:
    r"""A store's launch executable is often a stub that starts the real one.

    Epic's manifest names GWT.exe in the root of Ghostwire Tokyo; the game is
    Snowfall\Binaries\Win64\GWT.exe. Files placed beside the stub are never
    loaded, and the install "does nothing". When the ranked candidates put an
    executable under a Binaries folder first and the store's pick is not in
    one, the ranking wins. It wins too over a store's pick that is a starter
    by itself (Fortnite's sits in the Binaries folder beside the game). What
    was picked in the game's settings stays.
    """
    if not g.exe or not g.candidates or g.exe_from == "hand":
        return
    top = g.candidates[0]
    if top == g.exe:
        return
    in_bin = lambda p: any(part.lower() == "binaries" for part in p.parts)
    if (in_bin(top) and not in_bin(g.exe)) or (g.exe_from == "store" and _starter(g, top)):
        log.write(f"{g.name}: the store names {g.exe.name} but the game runs "
                  f"from {top.relative_to(g.folder)} - using that")
        g.exe, g.exe_from = top, ""


APIS = ("DX8", "DX9", "DX10", "DX11", "DX12", "Vulkan", "OpenGL")


def api_override(folder: Path) -> str:
    """The graphics API the person chose for this folder, or ""."""
    try:
        from . import prefs
        return str((prefs.get("api_override") or {}).get(str(folder).lower(), "") or "")
    except Exception:
        return ""


def set_api_override(folder: Path, api: str | None) -> None:
    """Remember (or forget, with None/"") the API chosen for this folder."""
    from . import prefs
    d = dict(prefs.get("api_override") or {})
    key = str(folder).lower()
    if api and api in APIS:
        d[key] = api
    else:
        d.pop(key, None)
    prefs.set_("api_override", d)


def bitness_override(folder: Path) -> int | None:
    """Architecture chosen for a protected Xbox executable, or None."""
    from . import prefs
    try:
        value = (prefs.get("bitness_override") or {}).get(str(folder).lower())
        return value if type(value) is int and value in (32, 64) else None
    except (AttributeError, TypeError):
        return None


def protected_bitness(folder: Path) -> int | None:
    """Architecture of a program Windows will not let us read: the one chosen
    by hand, else the one its Xbox package names, None when neither says."""
    chosen = bitness_override(folder)
    if chosen:
        return chosen
    # an exe added by hand can sit a few folders below the package's files
    for d in (folder, *folder.parents[:3]):
        package = engineinfo.xbox_package(d)
        if package:
            return package.bitness
    return None


def set_bitness_override(folder: Path, bitness: int | None) -> None:
    """Remember an explicit architecture; None restores automatic detection."""
    if bitness is not None and (type(bitness) is not int or bitness not in (32, 64)):
        raise ValueError("Architecture must be 32 or 64.")
    from . import prefs
    d = dict(prefs.get("bitness_override") or {})
    key = str(folder).lower()
    if bitness is None:
        d.pop(key, None)
    else:
        d[key] = bitness
    prefs.set_("bitness_override", d)


def emu_api(g: Game, api: str, why: str) -> tuple[str, str]:
    """What an emulator that cannot present through Direct3D really draws with.

    eden.exe is a Qt program whose imports read as DX12: the Direct3D routes
    were offered, and the person had to know to set Vulkan by hand before the
    feeder was even recommended (#352). melonDS and mGBA are OpenGL only; the
    rest offer Vulkan, and the profile's own hint is what says which. One
    place, because 'auto' is decided in three: enrich(), the settings'
    "back to auto", and the dim label beside the dropdown.
    """
    if g is not None and g.emu is not None and not g.emu.d3d and str(api).upper().startswith("DX"):
        return ("Vulkan" if "vulkan" in g.emu.renderer_hint.lower() else "OpenGL",
                f"{g.emu.name} draws with Vulkan or OpenGL only (its imports read as {api})")
    return api, why


# Programs whose files name another renderer than the one they draw with.
# bg3.exe was read as DirectX 12 in every shared result of it, and its log
# said Vulkan; the same folder holds bg3_dx11.exe for the other one.
KNOWN_API = {"bg3.exe": ("Vulkan", "Baldur's Gate 3 draws with Vulkan in this program")}


def detected_api(g: Game) -> tuple[str, str]:
    """(api, why) when nobody set it by hand: what Steam's default start asks
    for by its arguments (Severed Steel: -d3d12), else what the files say."""
    if g.exe.name.lower() in KNOWN_API:
        return KNOWN_API[g.exe.name.lower()]
    app = steam_app(g)
    if app:
        # a program picked by hand counts only when Steam starts that very one
        only = ""
        if g.exe_from == "hand":
            only = str(g.exe.relative_to(g.folder) if g.exe.is_relative_to(g.folder) else g.exe)
        asked = steaminfo.api_of(app, only)
        if asked:
            return asked, "asked for by the arguments Steam starts it with"
    return pe.detect_api(g.exe)


# A drawing library beside a .NET program: it may be a game after all.
_DRAWS = re.compile(r"^(monogame|fna|microsoft\.xna|sharpdx|opentk|slimdx|silk\.net|veldrid|vortice|stride|"
                    r"evergine|sdl[23]|raylib|c?sfml|glfw|godot|unityplayer|vulkan)", re.I)


def desktop_app(exe: Path) -> bool:
    """A .NET program built on Windows' desktop toolkit (WPF, Windows Forms)
    with no library beside it that draws for a game: a desktop pet, a tool."""
    config, deps = (exe.with_name(exe.stem + end) for end in (".runtimeconfig.json", ".deps.json"))
    try:
        if not config.is_file() or "Microsoft.WindowsDesktop.App" not in config.read_text("utf8", "replace")[:65536]:
            return False
        names = os.listdir(exe.parent)
        if deps.is_file():
            names += json.loads(deps.read_text("utf8", "replace")).get("libraries") or {}
    except (OSError, ValueError, AttributeError, RecursionError):
        return False                # cannot tell: a game
    return not any(_DRAWS.match(n) for n in names)


def enrich(g: Game, chosen: bool = False) -> Game:
    """Pick the executable and detect its architecture / graphics API.

    `chosen` means the person picked this executable in the list: it is not
    replaced by the store's stub or by an earlier install's record, and the
    files go beside it (issue #56: Conan Exiles installed beside the launcher
    after the Shipping exe was chosen).
    """
    if chosen:
        g.install_root = None
        g.exe_from = "hand"
    # The last search ran out of time: once more, alone, with more of it. The
    # answer then stands, cut short or not, until the folder changes.
    again = g.partial and not chosen
    if again:
        g.partial = False
    g.error = g.exe_warning = ""
    g.bitness = None
    g.api, g.api_why, g.api_detected = "?", "", ""
    # a title taken from the folder or a program in it follows the program
    ours = {g.folder.name, display_name(g.folder), str(g.folder),
            *(title_of(g.folder, x) for x in (g.exe, *g.candidates))}
    try:
        there = g.exe if g.exe is not None and g.exe.is_file() else None
        if again or there is None or not g.candidates:
            found = pe.find_game_exes(g.folder, seconds=RETRY_SECONDS) if again else pe.find_game_exes(g.folder)
            if not again:
                g.partial = pe.cut_short(g.folder)
            if not found and there is None:
                g.error = pe.why_no_exe(g.folder) or "no executable found"
                adopt_previous_install(g)
                if g.exe is None:
                    # Reported as "sometimes it does not see my games". A folder
                    # with no executable we recognise is dropped from the list
                    # entirely, and without saying which one it looked random.
                    log.write(f"{g.name} will not be listed: {g.error} under {g.folder}", "warn")
                    return g
                # an install of ours stands beside it: shown, so that it can be taken out
                found, g.error = [g.exe], ""
            g.candidates = found or [there]
            if there is None or (again and not g.exe_from):
                g.exe, g.exe_from = g.candidates[0], ""
            else:
                # as the disk spells it, not as a store does
                g.exe = next((c for c in g.candidates if c == there), there)
        if not chosen:
            _prefer_real_exe(g)
            adopt_previous_install(g)
        if _xbox_locked(g):
            g.bitness = protected_bitness(g.folder)
        else:
            g.bitness = pe.exe_bitness(g.exe)
        g.api, g.api_why = detected_api(g)
        g.api_detected = g.api
        forced = api_override(g.folder)
        if forced:
            # The import table can lie: R.U.S.E. links D3D11 and renders
            # with D3D9 (#24). A choice made in the game's settings wins.
            g.api, g.api_why = forced, f"set by hand (detected {g.api_detected})"
        if g.emu is None:
            prof = emulators.profile_for(g.exe)
            if prof:
                g.emu = prof
                if g.source == "Manual":
                    g.name = f"{prof.name} ({prof.system})"
        if g.emu is None and g.source in ("Manual", "Folder") and g.name in ours:
            g.name = title_of(g.folder, g.exe)
        if not forced:
            g.api, g.api_why = emu_api(g, g.api, g.api_why)
            # a renderer in its files outweighs the toolkit it opens its windows with
            if g.emu is None and g.api == "Unknown" and desktop_app(g.exe) and not g.installed:
                g.error = DESKTOP_APP
    except pe.PEError as e:
        g.error = str(e)
        log.write(f"could not read {g.name}: {e}", "warn")
    except Exception as e:
        g.error = f"unreadable: {e}"
        log.write(f"could not read {g.name} ({g.folder}): {e}", "warn")
    return g


def workers(games: list[Game]) -> int:
    """How many games to read at a time: four, and two when a hard disk is
    among their drives - its head can only be in one place."""
    return 2 if any(emulators.spins(d) for d in {g.folder.drive for g in games}) else 4


def _timed_enrich(g: Game) -> None:
    started = time.monotonic()
    enrich(g)
    if time.monotonic() - started >= 1:
        log.write(f"inspected {g.name} in {time.monotonic() - started:.1f}s")


def scan_all(progress=None) -> list[Game]:
    """Scan every source, resolve executables, sort by name."""
    from concurrent.futures import ThreadPoolExecutor
    with foldertree.shared():
        games = list_games(progress)
        total = len(games)
        with ThreadPoolExecutor(workers(games), thread_name_prefix="scan") as pool:
            jobs = [pool.submit(_timed_enrich, g) for g in games]
            for i, (g, job) in enumerate(zip(games, jobs, strict=True), 1):
                if progress:
                    progress(f"Inspecting games... {i}/{total}: {g.name}")
                job.result()
    games = same_exe_once(games)
    games.sort(key=lambda g: g.name.lower())
    return games


def quick_scan(known: list, progress=None) -> tuple[list, list]:
    """The library as it stands, reading only what is new: (games, fresh).

    #144: six drives, one of them an old USB disk, and every new game meant
    walking all of them again. The stores' own lists are cheap to read - it
    is the per-game inspection and the emulator search across drives that
    take the time. So the stores are asked what they have, a game already
    in `known` is kept as it was read, and only folders not seen before are
    inspected. `fresh` are those, for the caller to check. Emulators are not
    searched for again; "full rescan" does that.
    """
    have: dict = {}
    for g in known:
        try:
            have[g.folder.resolve()] = g
        except OSError:
            continue
    fresh = []
    listed = list_games(progress, emulators=False)
    seen = set()
    for g in listed:
        try:
            seen.add(g.folder.resolve())
        except OSError:
            continue

    def still_here(g) -> bool:
        """Kept unless a store listed it before and lists it no more.

        A game removed in Steam often leaves its folder behind, and a quick
        rescan that only ever added would keep it forever. What no store
        lists in the first place stays: a folder chosen by hand, an emulator
        (not searched for here), and anything this tool set up, so it can
        still be uninstalled.
        """
        if not g.folder.exists() or is_non_game(g):
            return False
        if g.source in ("Manual", "Emulator") or getattr(g, "kind", "") == "video":
            return True
        try:
            if g.folder.resolve() in seen:
                return True
        except OSError:
            return True
        try:
            return bool(g.installed)
        except Exception:
            return True

    out = [g for g in known if still_here(g)]
    for g in listed:
        try:
            key = g.folder.resolve()
        except OSError:
            continue
        if key in have:
            continue
        if progress:
            progress(f"Inspecting a new game: {g.name}")
        enrich(g)
        have[key] = g
        out.append(g)
        fresh.append(g)
    out = same_exe_once(out)
    out.sort(key=lambda g: g.name.lower())
    return out, [g for g in fresh if g in out]


def list_games(progress=None, emulators: bool = True) -> list[Game]:
    """What every store says is installed, before anything is inspected."""
    games: list[Game] = []
    sources_ = [("Steam", scan_steam), ("Epic", scan_epic),
                ("GOG", scan_gog), ("EA", scan_ea),
                ("Ubisoft", scan_ubisoft), ("Battle.net", scan_battlenet),
                ("Rockstar", scan_rockstar), ("Riot", scan_riot), ("Amazon", scan_amazon),
                ("itch", scan_itch), ("Heroic", scan_heroic),
                ("Xbox", scan_xbox), ("Folders", scan_folders)]
    if emulators:
        sources_.append(("Emulator", scan_emulators))
    for label, fn in sources_:
        if progress:
            progress(f"Scanning {label}...")
        try:
            got = fn(progress) if label == "Emulator" else fn()
            games += got
            log.write(f"scan {label}: {len(got)} found")
        except Exception as e:
            # One store failing must not stop the others - but it must not be
            # silent either. "It finds no games" was impossible to act on
            # while every failure here was swallowed.
            log.exception(f"scanning {label} failed", e)
            if progress:
                progress(f"{label} could not be read: {type(e).__name__}")

    # The same folder may be reported by two stores; the store wins over a
    # plain folder scan, which is why Folders comes after them.
    uniq: dict[Path, Game] = {}
    for g in games:
        try:
            uniq.setdefault(g.folder.resolve(), g)
        except OSError:
            continue
    games = list(uniq.values())
    # A Games folder often holds the launcher libraries themselves
    # (D:\Games\SteamLibrary), which are not games.
    return [g for g in games
            if not (g.source == "Folder" and g.folder.name.lower() in STORE_FOLDERS)
            and not is_non_game(g)]


# Steam (and the other stores) list tools, runtimes and VR utilities beside the
# games. None of them has a graphics pipeline to put DLSS into. Matched on the
# name with everything but letters and digits dropped, so "OVR Toolkit",
# "OVRToolkit" and "ovr_toolkit" are one entry.
NON_GAME_NAMES = frozenset((
    "steamvr", "steamvrperformancetest", "steamworkscommonredistributables", "steamworksshared",
    "spacewar", "wallpaperengine", "ovrtoolkit", "ovradvancedsettings",
    "slimevr", "slimevrserver", "xsoverlay", "virtualdesktopstreamer", "losslessscaling",
    "blender", "obsstudio", "aseprite", "vroidstudio", "vseeface", "vtubestudio", "vnyan",
    "warudo", "facerig", "livesplit", "rivatunerstatisticsserver", "eaapp", "ubisoftconnect",
    "epiconlineservices", "battlenet", "geforcenow", "oculus", "metaquestlink",
))
NON_GAME_PREFIXES = ("steamlinuxruntime", "sourcesdkbase", "steamcontroller", "steamworks", "steamvr")
# Proton builds only ("Proton 9.0", "Proton Experimental"), never a game that starts with the word
_PROTON = re.compile(r"^proton(\d|experimental|hotfix|easyanticheat|battleye)")
# The engine itself, as Epic's launcher names its folder ("UE_5.9") or spelled out; a
# game made with it carries its own name
_ENGINE = re.compile(r"^(ue[45]\d*|unrealengine\d*)$")
NON_GAME_PARTS = ("dedicatedserver", "creationkit", "modkit", "sdk")


def _tool_name(raw) -> bool:
    """Does this name say tool, runtime or utility?"""
    n = re.sub(r"[^a-z0-9]", "", str(raw).lower())
    if not n:
        return False
    if (n in NON_GAME_NAMES or n.startswith(NON_GAME_PREFIXES) or _PROTON.match(n)
            or _ENGINE.match(n)):
        return True
    # "sdk" inside a word (a game called "Sdkfoo") is not a tool; as the whole
    # name or as its own word at the end ("Source SDK", "Creation Kit") it is
    tokens = re.findall(r"[a-z0-9]+", str(raw).lower())
    return bool(tokens) and (tokens[-1] == "sdk" or "".join(tokens[-2:]) in NON_GAME_PARTS
                             or "".join(tokens) in NON_GAME_PARTS)


def is_non_game(g: Game) -> bool:
    """A tool, runtime or utility a store lists next to the games.

    Never true for a folder this tool has installed into: that entry has to
    stay so the install can be taken out again.
    """
    try:
        if _marked(g.folder):
            return False
    except Exception:
        pass
    return _tool_name(g.name) or _tool_name(getattr(g.folder, "name", ""))


def same_exe_once(games: list) -> list:
    """One entry per game executable, the first store's.

    Two stores can report one install under different folders - Steam gives
    the library folder, the Rockstar launcher the GTAIV subfolder inside it -
    and the folder check above passes both. The executable is only known
    after enrich(), so this runs after it. Emulators are left alone: several
    games of one system can share an emulator's executable.
    """
    def weight(g) -> tuple:
        # The entry that carries something wins over the first one: an
        # install recorded against it, or a graphics API set by hand - both
        # are keyed by that entry's folder and would be lost with it.
        try:
            forced = bool(api_override(g.folder) or bitness_override(g.folder))
        except Exception:
            forced = False
        # A folder games are kept in shows another game once its own is gone,
        # and that one has an entry by its own folder.
        return (bool(getattr(g, "installed", False)), forced, not is_shelf(Path(g.folder)))

    at: dict = {}
    out = []
    for g in games:
        exe = getattr(g, "exe", None)
        if exe is None or getattr(g, "emu", None) is not None \
                or getattr(g, "kind", "game") != "game":
            out.append(g)
            continue
        try:
            key = str(Path(exe).resolve()).lower()
        except OSError:
            key = str(exe).lower()
        if key in at:
            i = at[key]
            if weight(g) > weight(out[i]):
                g, out[i] = out[i], g
            log.write(f"scan: {g.name} ({g.source}) is the same executable as "
                      f"{out[i].name} ({out[i].source}) - listed once")
            continue
        at[key] = len(out)
        out.append(g)
    return out


# where a store's folder keeps its games
_KEPT_IN = {"steamlibrary": "steamapps/common", "steamapps": "common", "gog galaxy": "Games",
            "ubisoft game launcher": "games", "amazon games": "Library"}
# in a folder of games: a store's own program, or what belongs to a game beside it
_NOT_A_GAME = frozenset((*STORE_FOLDERS, *GENERIC_DIRS, *pe._PRUNE_DIRS, *XBOX_NOT_GAMES,
                         "launcher", "riot client", "social club", "ubisoft game launcher core",
                         "tools", "tool", "mods", "mod", "modding", "editor", "server", "plugins", "benchmark"))


_STORES = (*STORE_FOLDERS, "ubisoft game launcher")


def is_shelf(folder: Path) -> bool:
    """A folder games are kept in, by its name. "Game" is not one: that is
    what a game calls its own ("ELDEN RING/Game")."""
    return folder.name.lower() in _SHELVES - {"game"}


def _kept_games(shelf: Path, depth: int = 0) -> list[Game]:
    """The games in a folder games are kept in; [] when it is one game's own
    folder that merely has such a name."""
    sub = _KEPT_IN.get(shelf.name.lower())
    if sub and _isdir(shelf / sub):
        shelf /= sub
    elif shelf.name.lower() in ("gog galaxy", "ubisoft game launcher"):
        return []                       # only the store itself
    try:
        inside = sorted(shelf.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return []
    below = [p for p in inside if p.name[:1] not in ".$" and _isdir(p)]
    if any(p.name.lower() == "engine" and pe.find_game_exes(p) for p in below):
        return []                       # an Unreal game's own folder
    shelves = [p for p in below if is_shelf(p)] if depth < 2 else []
    # the store's own versions are "Battle.net.<number>"
    own = [p for p in below if p not in shelves and p.name.lower() not in _NOT_A_GAME
           and p.name.lower().split(".")[:2] != ["battle", "net"]]
    if shelf.name.lower() == "xboxgames":
        own = [p / "Content" if _isdir(p / "Content") else p for p in own]
    from concurrent.futures import ThreadPoolExecutor
    with foldertree.shared(), ThreadPoolExecutor(workers([Game(name="", folder=shelf)])) as pool:
        found = [g for g in pool.map(manual, own)
                 if g.exe and not is_non_game(g) and (g.installed or pe.looks_like_game(g.exe))]
    # a store lists its own games; they are read here only when nothing else is in it
    for p in shelves:
        if p.name.lower() not in STORE_FOLDERS:
            found += _kept_games(p, depth + 1)
    # A program with its libraries beside it, or in a folder such as "bin", is
    # a game - in a store's folder it is the store. One more program below is a
    # part of that game; with several, it is listed beside them.
    parts = {p for p in below if p.name.lower() in GENERIC_DIRS}
    if shelf.name.lower() not in _STORES and (
            any(p.suffix.lower() == ".dll" for p in inside)
            and any(p.suffix.lower() == ".exe" and pe.looks_like_game(p) for p in inside)
            or any(pe.find_game_exes(p) for p in parts)):
        if len(found) < 2:
            return []
        exe = next((x for x in pe.find_game_exes(shelf)
                    if not any(p in x.parents for p in below if p not in parts)), None)
        if exe:
            found.insert(0, enrich(Game(name=display_name(shelf), folder=shelf, exe=exe, source="Manual",
                                        exe_from="file")))
    if not found:
        found = [g for p in shelves if p.name.lower() in STORE_FOLDERS for g in _kept_games(p, depth + 1)]
    return same_exe_once(found)


def picked(path: Path) -> list[Game]:
    """What is in the folder the person chose: the game - or every game, when
    it is a folder games are kept in. Read as one game, the first program
    found anywhere below it stood for all of them."""
    path = Path(path)
    found = _kept_games(path) if is_shelf(path) else []
    # a store's folder without a game holds the store's own programs
    if found or path.name.lower() in _STORES:
        return found
    return [manual(path)]


def manual(path: Path) -> Game:
    """Build a Game from a user-selected folder or executable."""
    path = Path(path)
    if path.is_file():
        g = Game(name=display_name(path.parent), folder=path.parent, exe=path,
                 source="Manual", exe_from="file")
    else:
        g = Game(name=display_name(path), folder=path, source="Manual")
    g.appid = _steam_id(g.folder)
    app = steam_app(g)
    if app and g.exe is None:
        _store_exe(g, app.starts)
    return enrich(g)
