r"""Windows' own settings for one game: which graphics card draws it, full
screen optimisations, display scaling, administrator rights.

These are the switches on the Compatibility tab of an exe's Properties and on
Settings > System > Display > Graphics. Windows keeps both per person, by the
full path of the exe, in text values that hold several words at once:

    HKCU\Software\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Layers
        C:\Games\A\a.exe = "~ DISABLEDXMAXIMIZEDWINDOWEDMODE HIGHDPIAWARE"
    HKCU\Software\Microsoft\DirectX\UserGpuPreferences
        C:\Games\A\a.exe = "GpuPreference=2;"

So a change here adds or removes only its own words and leaves the others in
place and in order. A value of another registry type is not one Windows wrote
there, and is left alone.

Auto HDR per game is not offered: the numbers Windows stores for it differ
between builds and Microsoft does not document them. The page links to the
Windows screen that has the switch.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from . import gpupref, ledger, systools

KIND = "windows"
LAYERS = r"Software\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Layers"
GRAPHICS = r"Software\Microsoft\DirectX\UserGpuPreferences"
GRAPHICS_PAGE = "ms-settings:display-advancedgraphics"

DEFAULT = "default"
RAW = "@raw:"           # ledger entries holding a whole registry value


@dataclass(frozen=True)
class Choice:
    key: str
    label: str
    words: tuple


@dataclass(frozen=True)
class Option:
    key: str
    title: str
    help: str
    store: str          # LAYERS or GRAPHICS
    owns: tuple         # every word the option may add or remove
    choices: tuple
    default: str = "Windows decides"


OPTIONS: tuple[Option, ...] = (
    Option("gpu", "Graphics card",
           "On a PC with two graphics chips, which one draws the game. DLSS "
           "needs the NVIDIA card.",
           GRAPHICS, ("GpuPreference",), (
               Choice("high", "High performance", ("GpuPreference=2",)),
               Choice("saving", "Power saving", ("GpuPreference=1",)),
           )),
    Option("fso", "Full screen optimisations",
           "Windows runs full screen games as a fast borderless window. "
           "Turning that off can cure stutter or wrong colours in older "
           "games, and makes alt-tab slower.",
           LAYERS, ("DISABLEDXMAXIMIZEDWINDOWEDMODE",), (
               Choice("off", "Off", ("DISABLEDXMAXIMIZEDWINDOWEDMODE",)),
           ), default="On"),
    Option("dpi", "Display scaling",
           "Who enlarges the picture when Windows scales the desktop. "
           "\"The game\" cures a picture that is blurry or cut off.",
           LAYERS, ("HIGHDPIAWARE", "DPIUNAWARE", "GDIDPISCALING"), (
               Choice("game", "The game", ("HIGHDPIAWARE",)),
               Choice("system", "Windows", ("DPIUNAWARE",)),
               Choice("enhanced", "Windows, sharper text", ("GDIDPISCALING", "DPIUNAWARE")),
           ), default="The game's own setting"),
    Option("admin", "Run as administrator",
           "Only for a game that cannot save or start without it. A game "
           "running as administrator does not load Vulkan add-ons, so "
           "neural rendering stops working in Vulkan and DXVK games.",
           LAYERS, ("RUNASADMIN",), (
               Choice("on", "On", ("RUNASADMIN",)),
           ), default="Off"),
)

BY_KEY = {o.key: o for o in OPTIONS}


# ------------------------------------------------------------- the registry

class NotText(OSError):
    """A value Windows would not have written: left exactly as it is."""


class _WinReg:
    """The signed-in person's registry. Tests replace `backend`."""

    def get(self, key: str, name: str) -> str | None:
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
                value, kind = winreg.QueryValueEx(k, name)
        except FileNotFoundError:
            return None
        if kind != winreg.REG_SZ or not isinstance(value, str):
            raise NotText("the registry value has another type")
        return value

    def set(self, key: str, name: str, value: str) -> None:
        import winreg
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key, 0,
                                winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)

    def delete(self, key: str, name: str) -> None:
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0,
                                winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, name)
        except FileNotFoundError:
            pass


class Memory:
    """A registry that is a dict, for the tests."""

    def __init__(self):
        self.values: dict[tuple[str, str], object] = {}

    def get(self, key, name):
        value = self.values.get((key, name.lower()))
        if value is not None and not isinstance(value, str):
            raise NotText("the registry value has another type")
        return value

    def set(self, key, name, value):
        self.values[(key, name.lower())] = value

    def delete(self, key, name):
        self.values.pop((key, name.lower()), None)


backend = _WinReg()


# ---------------------------------------------------------------- the words

def _split(store: str, value: str | None) -> list[str]:
    if store == GRAPHICS:
        return [p.strip() for p in (value or "").split(";") if p.strip()]
    text = value or ""
    # "~HIGHDPIAWARE" and "~ HIGHDPIAWARE" are the same to Windows
    if text.startswith("~") and not text.startswith("~ "):
        text = "~ " + text[1:]
    return text.split()


def _join(store: str, words: list[str]) -> str:
    if store == GRAPHICS:
        return "".join(w + ";" for w in words)
    words = [w for w in words if w != "~"]
    return "~ " + " ".join(words) if words else ""


def _owned(option: Option, word: str) -> bool:
    name = word.partition("=")[0].strip().upper() if option.store == GRAPHICS else word.upper()
    return name in {o.upper() for o in option.owns}


def _have(option: Option, words: list[str]) -> list[str]:
    return [w for w in words if _owned(option, w)]


def _choice(option: Option, have: list[str]) -> str:
    if not have:
        return DEFAULT
    found = {w.replace(" ", "").upper() for w in have}
    for ch in option.choices:
        if found == {w.upper() for w in ch.words}:
            return ch.key
    if option.key == "gpu" and found == {"GPUPREFERENCE=0"}:
        return DEFAULT                  # Windows' own "Let Windows decide"
    return "custom"


def label(option: Option, choice: str) -> str:
    if choice == DEFAULT:
        return option.default
    return next((c.label for c in option.choices if c.key == choice), "Set elsewhere")


# -------------------------------------------------------------- read, write

@dataclass
class State:
    choice: str
    ours: bool = False
    blocked: str = ""       # why it cannot be changed here


@dataclass
class Report:
    done: list = field(default_factory=list)
    failed: dict = field(default_factory=dict)


def _program(exe) -> str:
    """The exe's path as Windows writes it, with backslashes."""
    return os.path.normpath(str(exe))


def read(exe) -> dict[str, State]:
    """Every option's state for one program."""
    name = _program(exe)
    try:
        held = ledger.held(KIND, exe)
    except OSError:
        held = {}
    out = {}
    for option in OPTIONS:
        try:
            have = _have(option, _split(option.store, backend.get(option.store, name)))
        except OSError as e:
            out[option.key] = State(DEFAULT, blocked=str(e))
            continue
        rec = held.get(option.key)
        out[option.key] = State(_choice(option, have),
                                ledger.ours(have or ledger.ABSENT, rec))
    return out


def _whole(store: str, held: dict, now, wrote, base) -> dict:
    """The record of the whole text, for putting it back byte for byte. Only
    while nobody else wrote into it: a text with a word of ours in it is not
    what was there before, and its options go back one by one instead."""
    raw = held.get(RAW + store)
    if raw is not None:
        return {RAW + store: ledger.replacing(now, wrote, raw)} if ledger.ours(now, raw) else {}
    if base is None or any(k in BY_KEY and BY_KEY[k].store == store for k in held):
        return {}
    return {RAW + store: {"was": base, "wrote": wrote}}


def _at_first(option: Option, exe, have, text, installs) -> tuple:
    """(the option's words, the whole text) before this tool. An install sets
    High performance by itself on a PC with two graphics cards: a choice made
    here takes that over, so the value has one record and not two. No text
    when somebody else wrote into it after the install."""
    if option.key == "gpu" and have == [f"{gpupref.TOKEN}={gpupref.HIGH}"]:
        for rec in installs or ():
            if isinstance(rec, dict) and _program(rec.get("exe", "")).lower() == _program(exe).lower():
                return ledger.ABSENT, (rec.get("was") or ledger.ABSENT) if text == rec.get("wrote") else None
    return have, text


def apply(exe, game: str, changes: dict, installs=()) -> Report:
    """Set options for one program; DEFAULT gives one back to Windows.
    `installs`: the graphics preferences an install of this game wrote."""
    out = Report()
    name = _program(exe)
    held = ledger.held(KIND, exe)       # Unreadable stops here, before any write
    for key, choice in changes.items():
        option = BY_KEY.get(key)
        words = () if choice in (None, "", DEFAULT) else next(
            (c.words for c in option.choices if c.key == choice), None) if option else None
        if option is None or words is None:
            out.failed[key] = "not a choice of this tool"
            continue
        try:
            was = backend.get(option.store, name)
            now, raw, absent = _split(option.store, was), RAW + option.store, ledger.ABSENT
            have, text = _have(option, now) or absent, absent if was is None else was
            first, base = _at_first(option, exe, have, text, () if option.key in held else installs)
            same = {w.upper() for w in _have(option, now)} == {w.upper() for w in words}
            if not same or first != have:
                wrote = text if same else _place(option, now, words) or absent
                items = {option.key: ledger.replacing(have, list(words) or absent, held.get(option.key)),
                         **_whole(option.store, held, text, wrote, base)}
                if first != have:
                    items[option.key]["was"] = first
                if raw in held and raw not in items:
                    ledger.release(KIND, exe, [raw])
                    held.pop(raw)
                ledger.hold(KIND, exe, game, items)
                held.update(items)
                if backend.get(option.store, name) != was:
                    raise OSError("the setting changed while it was being written")
                if not same:
                    _put(option.store, name, "" if wrote == absent else wrote)
                if backend.get(option.store, name) != (None if wrote == absent else wrote):
                    raise OSError("Windows did not keep the setting")
            out.done.append(key)
        except OSError as e:
            out.failed[key] = str(e)
    _confirm(exe, held)
    _tidy(exe)
    return out


def _confirm(exe, held: dict) -> None:
    """Each record says what is really there, also after a write that was refused."""
    now = {}
    for store in {BY_KEY[k].store for k in held if k in BY_KEY}:
        try:
            text = backend.get(store, _program(exe))
        except OSError:
            continue
        now[RAW + store] = ledger.ABSENT if text is None else text
        now |= {o.key: _have(o, _split(store, text)) or ledger.ABSENT for o in OPTIONS if o.store == store}
    ledger.confirm(KIND, exe, now)


def _place(option: Option, now: list[str], words) -> str:
    """The new text: this option's words swapped where they stood, so the
    order of everyone else's is kept."""
    at = next((i for i, w in enumerate(now) if _owned(option, w)), len(now))
    rest = [w for w in now if not _owned(option, w)]
    return _join(option.store, rest[:at] + list(words) + rest[at:])


def _put(store: str, name: str, text: str) -> None:
    if text:
        backend.set(store, name, text)
    else:
        backend.delete(store, name)


def _tidy(exe) -> None:
    """Drop records of settings that are back to what they were."""
    held = ledger.held(KIND, exe)
    gone = []
    for option in OPTIONS:
        rec = held.get(option.key)
        if rec is None:
            continue
        try:
            have = _have(option, _split(option.store, backend.get(option.store, _program(exe))))
        except OSError:
            continue
        if (have or ledger.ABSENT) == rec.get("was"):
            gone.append(option.key)
    left = {BY_KEY[k].store for k in held if k in BY_KEY and k not in gone}
    gone += [k for k in held if k.startswith(RAW) and k[len(RAW):] not in left]
    if gone:
        ledger.release(KIND, exe, gone)


def restore(exe) -> tuple[int, int]:
    """Undo everything this tool set for one program: (put back, left
    because it was changed since)."""
    held = ledger.held(KIND, exe)
    name = _program(exe)
    back = kept = 0
    for store in (LAYERS, GRAPHICS):
        mine = [BY_KEY[k] for k in held if k in BY_KEY and BY_KEY[k].store == store]
        if not mine:
            continue
        now = backend.get(store, name)
        raw = held.get(RAW + store)
        if ledger.ours(ledger.ABSENT if now is None else now, raw):
            # nobody touched it since: the old text goes back byte for byte
            was = raw.get("was")
            _put(store, name, "" if was == ledger.ABSENT else str(was))
            back += len(mine)
            continue
        words = _split(store, now)
        for option in mine:
            rec = held[option.key]
            have = _have(option, words) or ledger.ABSENT
            if have == rec.get("was"):
                back += 1
            elif not ledger.ours(have, rec):
                kept += 1
            else:
                was = rec.get("was")
                text = _place(option, words, [] if was == ledger.ABSENT else was)
                _put(store, name, text)
                words = _split(store, text)
                back += 1
    ledger.release(KIND, exe, list(held))
    return back, kept


def changed() -> list[dict]:
    """[{target, game, items}] for every program with settings from this tool."""
    out = []
    for rec in ledger.targets(KIND):
        rec["items"] = {k: v for k, v in rec["items"].items() if k in BY_KEY}
        if rec["items"] and rec["target"]:
            out.append(rec)
    return out


# ------------------------------------------------- NVIDIA's on-screen label

NGX = r"SOFTWARE\NVIDIA Corporation\Global\NGXCore"
INDICATOR = "ShowDlssIndicator"
INDICATOR_ON = 1024     # 1 shows it for developer builds of DLSS only


def indicator() -> int | None:
    """The label's registry number, None when it is not set."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, NGX, 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
            value, kind = winreg.QueryValueEx(k, INDICATOR)
        return value if kind == winreg.REG_DWORD else None
    except OSError:
        return None


def indicator_on() -> bool:
    return bool(indicator())


def indicator_ours() -> bool:
    """This tool turned the label on and it still is."""
    try:
        rec = ledger.held(KIND).get("indicator")
    except OSError:
        return False
    return rec is not None and rec.get("wrote") == indicator()


def indicator_command(value: int | None) -> list[str]:
    """What Windows' own registry tool is asked to do: store this number, or
    take the value out."""
    key = "HKLM\\" + NGX
    if value is None:
        return ["delete", key, "/v", INDICATOR, "/f", "/reg:64"]
    return ["add", key, "/v", INDICATOR, "/t", "REG_DWORD", "/d", str(value),
            "/f", "/reg:64"]


def set_indicator(on: bool, run=None) -> bool:
    """Show or hide NVIDIA's DLSS label in every game; returns whether it is
    on afterwards. Windows asks for administrator rights; saying no there
    changes nothing."""
    now = indicator()
    if bool(now) == on:
        return on
    rec = ledger.held(KIND).get("indicator")
    if on:
        was = ledger.ABSENT if now is None else now
        ledger.hold(KIND, "", "", {"indicator": {"was": was, "wrote": INDICATOR_ON}})
        target = INDICATOR_ON
    elif rec is not None and rec.get("wrote") == now:
        target = rec["was"] if type(rec.get("was")) is int else None
    else:
        target = 0              # someone else turned it on: just off
    try:
        (run or _elevated)(indicator_command(target))
    finally:
        after = indicator_on()
        if not after:
            ledger.release(KIND, "", ["indicator"])
    return after


def _elevated(args: list[str]) -> None:
    """Run reg.exe from System32 with the administrator prompt, and wait."""
    import ctypes
    import subprocess
    from ctypes import wintypes

    class Info(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("fMask", wintypes.ULONG),
                    ("hwnd", wintypes.HWND), ("lpVerb", wintypes.LPCWSTR),
                    ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                    ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int),
                    ("hInstApp", wintypes.HINSTANCE), ("lpIDList", ctypes.c_void_p),
                    ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                    ("dwHotKey", wintypes.DWORD), ("hIcon", wintypes.HANDLE),
                    ("hProcess", wintypes.HANDLE)]

    tool = systools.system_tool("reg")
    info = Info(cbSize=ctypes.sizeof(Info), fMask=0x40, lpVerb="runas",
                lpFile=tool, lpParameters=subprocess.list2cmdline(args), nShow=0)
    shell = ctypes.WinDLL("shell32", use_last_error=True)
    if not shell.ShellExecuteExW(ctypes.byref(info)):
        code = ctypes.get_last_error()
        raise OSError("administrator rights were not given" if code == 1223
                      else f"Windows did not start the change ({code})")
    kernel = ctypes.WinDLL("kernel32")
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    try:
        kernel.WaitForSingleObject(info.hProcess, 15000)
    finally:
        kernel.CloseHandle(info.hProcess)


# ------------------------------------------------------------ shader caches

def cache_folders() -> list[Path]:
    """Where NVIDIA's driver and Windows keep compiled shaders."""
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        return []
    base = Path(local)
    low = base.parent / "LocalLow" / "NVIDIA" / "PerDriverVersion"
    found = [base / "NVIDIA" / "DXCache", base / "NVIDIA" / "GLCache",
             low / "DXCache", low / "GLCache", base / "D3DSCache"]
    return [p for p in found if p.is_dir() and not p.is_symlink() and not p.is_junction()]


def cache_size() -> int:
    total = 0
    for folder in cache_folders():
        for root, _dirs, files in os.walk(folder):
            for f in files:
                try:
                    total += os.lstat(os.path.join(root, f)).st_size
                except OSError:
                    pass
    return total


def clear_caches() -> tuple[int, int]:
    """Delete compiled shaders: (bytes freed, files still in use). Games
    build them again on the next start, which takes a while the first time."""
    freed = busy = 0
    for folder in cache_folders():
        for root, dirs, files in os.walk(folder, topdown=False):
            for f in files:
                path = os.path.join(root, f)
                try:
                    size = os.lstat(path).st_size
                    os.unlink(path)
                    freed += size
                except OSError:
                    busy += 1
            for d in dirs:
                try:
                    os.rmdir(os.path.join(root, d))
                except OSError:
                    pass
    return freed, busy
