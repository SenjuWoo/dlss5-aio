r"""Is this PC ready for DLSS and frame generation? One list for the System page.

Every line is something that was looked up just now, with what it means and,
where there is one, the place to change it. Reading only: nothing here
writes a setting, and a check that cannot be read says so instead of passing.
"""
from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

from . import gpu, prefs, sources

OK, NOTE, WARN, UNKNOWN = "ok", "note", "warn", "unknown"

GRAPHICS_PAGE = "ms-settings:display-advancedgraphics"
SECURITY_PAGE = "windowsdefender://ransomwareprotection"
DRIVER_PAGE = "https://www.nvidia.com/drivers/"

LOW_SPACE = 5 * 1024 ** 3

TITLES = {"card": "Graphics card", "driver": "NVIDIA driver", "scheduling": "GPU scheduling",
          "windows": "Windows", "runtime": "Visual C++ files",
          "guard": "Controlled folder access", "space": "Free space",
          "overlays": "Other overlays"}

# Every sentence a check can say. The window looks up "chk.<key>.<code>" and
# falls back to these.
TEXTS = {
    "card.other": "{name} graphics. DLSS needs an NVIDIA RTX card; FSR and XeSS files can still be updated.",
    "card.none": "No NVIDIA card was found.",
    "card.no_dlss": "{why}",
    "card.rtx": "{name}: DLSS upscaling and Ray Reconstruction.",
    "card.rtx40": "{name}: DLSS upscaling, Ray Reconstruction and 2x frame generation.",
    "card.rtx50": "{name}: everything in DLSS, up to 6x frame generation.",
    "card.ok": "{name}.",
    "driver.unread": "The driver version could not be read.",
    "driver.old": "{version}. Neural rendering needs 616.56 or newer.",
    "driver.ok": "{version}.",
    "driver.picked": "{version}. The neural add-on that works on this driver is chosen automatically.",
    "scheduling.on": "On. DLSS Frame Generation needs it.",
    "scheduling.off": "Off. DLSS Frame Generation stays greyed out in games until it is on.",
    "scheduling.unset": "Never set, so Windows uses the driver's default.",
    "windows.unread": "The version could not be read.",
    "windows.old": "{name}, build {build}. DLSS Frame Generation needs build 19041 or newer.",
    "windows.ok": "{name}, build {build}.",
    "runtime.missing": "Missing: {files}. Add-ons will not load without them.",
    "runtime.ok": "Installed.",
    "guard.unread": "Windows did not say whether it is on.",
    "guard.on": "On. Windows may stop this tool from writing to games inside Documents or other protected "
                "folders. If an install is refused, allow the tool there.",
    "guard.off": "Off, so it does not block installs.",
    "space.low": "{drives}. An install keeps a copy of every file it replaces.",
    "space.ok": "Enough on every drive with games.",
    "overlays.unread": "The running programs could not be read.",
    "overlays.found": "Running now: {names}. If neural rendering does not show up in a game, close it and try again.",
    "overlays.ok": "None that get in the way are running.",
    "failed": "This could not be checked.",
}
LINKS = {"driver": (DRIVER_PAGE, "NVIDIA drivers"),
         "scheduling": (GRAPHICS_PAGE, "Open Windows graphics settings"),
         "runtime": ("https://aka.ms/vs/17/release/vc_redist.x64.exe", "Microsoft's installer"),
         "guard": (SECURITY_PAGE, "Open Windows Security")}


@dataclass(frozen=True)
class Check:
    key: str
    state: str
    code: str
    args: dict = field(default_factory=dict)
    link: str = ""          # where to change it
    link_label: str = ""

    @property
    def title(self) -> str:
        return TITLES[self.key]

    @property
    def text(self) -> str:
        return TEXTS.get(f"{self.key}.{self.code}", TEXTS["failed"]).format(**self.args)


def _say(key: str, state: str, code: str, link: bool = False, **args) -> Check:
    return Check(key, state, code, args, *(LINKS[key] if link else ()))


def _reg(root: str, key: str, name: str):
    """A registry value, None when it is not there. Other errors are raised."""
    import winreg
    try:
        with winreg.OpenKey(getattr(winreg, root), key, 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
            return winreg.QueryValueEx(k, name)[0]
    except FileNotFoundError:
        return None


# ------------------------------------------------------------- the checks

def card() -> Check:
    name, sm = gpu.detect()
    if not name:
        other = gpu.other_vendor()
        return _say("card", WARN, "other", name=other) if other else _say("card", UNKNOWN, "none")
    why = gpu.no_dlss(name, sm)
    if why:
        return _say("card", WARN, "no_dlss", why=why)
    return _say("card", OK, {75: "rtx", 86: "rtx", 89: "rtx40", 120: "rtx50"}.get(sm or 0, "ok"), name=name)


def driver() -> Check:
    have = gpu.driver_version()
    if not have:
        return _say("driver", UNKNOWN, "unread", True)
    if gpu.driver_at_least("616.56", have) is False:
        return _say("driver", WARN, "old", True, version=have)
    picked = gpu.driver_at_least(sources.DRIVER_FAULT_MIN, have)
    return _say("driver", OK, "picked" if picked else "ok", version=have)


def scheduling(read=_reg) -> Check:
    try:
        mode = read("HKEY_LOCAL_MACHINE",
                    r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers", "HwSchMode")
    except OSError:
        mode = None
    if mode == 2:
        return _say("scheduling", OK, "on")
    sm = gpu.detect()[1]
    if mode == 1:
        return _say("scheduling", WARN if sm is not None and sm >= 89 else NOTE, "off", True)
    return _say("scheduling", NOTE, "unset", True)


def windows() -> Check:
    build = sys.getwindowsversion().build if os.name == "nt" else 0
    if not build:
        return _say("windows", UNKNOWN, "unread")
    name = "Windows 11" if build >= 22000 else "Windows 10"
    old = build < 19041
    return _say("windows", WARN if old else OK, "old" if old else "ok", name=name, build=build)


def runtime() -> Check:
    """The Visual C++ files the add-ons and OptiScaler are built against."""
    system = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    missing = [n for n in ("vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll")
               if not (system / n).is_file()]
    if missing:
        return _say("runtime", WARN, "missing", True, files=", ".join(missing))
    return _say("runtime", OK, "ok")


def folder_guard(read=_reg) -> Check:
    base = r"\Windows Defender Exploit Guard\Controlled Folder Access"
    try:
        on = read("HKEY_LOCAL_MACHINE",
                  r"SOFTWARE\Policies\Microsoft\Windows Defender" + base,
                  "EnableControlledFolderAccess")
        if on is None:
            on = read("HKEY_LOCAL_MACHINE", r"SOFTWARE\Microsoft\Windows Defender" + base,
                      "EnableControlledFolderAccess")
    except OSError:
        return _say("guard", UNKNOWN, "unread")
    return _say("guard", NOTE, "on", True) if on == 1 else _say("guard", OK, "off")


def space(roots=()) -> Check:
    """Free space where downloads go and where the games are."""
    low, seen = [], set()
    for folder in (prefs.FILE.parent, *roots):
        drive = Path(folder).anchor
        if not drive or drive.lower() in seen:
            continue
        seen.add(drive.lower())
        try:
            free = shutil.disk_usage(drive).free
        except OSError:
            continue
        if free < LOW_SPACE:
            low.append(f"{drive} {free / 1024 ** 3:.1f} GB")
    return _say("space", WARN, "low", drives=", ".join(low)) if low else _say("space", OK, "ok")


# Programs that put their own code into a game's picture. Two of them in one
# game is the usual reason an add-on never shows up.
_HOOKS = {"rtss.exe": "RivaTuner Statistics Server", "rtsshooksloader64.exe":
          "RivaTuner Statistics Server", "skif.exe": "Special K",
          "skifsvc64.exe": "Special K", "losslessscaling.exe": "Lossless Scaling",
          "gamescope.exe": "Gamescope", "bdcam.exe": "Bandicam",
          "fraps.exe": "Fraps", "dxtory.exe": "Dxtory"}


def overlays(names=None) -> Check:
    if names is None:
        names = _running()
    if names is None:
        return _say("overlays", UNKNOWN, "unread")
    found = sorted({_HOOKS[n.lower()] for n in names if n.lower() in _HOOKS})
    return _say("overlays", NOTE, "found", names=", ".join(found)) if found else _say("overlays", OK, "ok")


def _running() -> list[str] | None:
    from . import watch
    try:
        return [p.name for p in watch.procs()] or None      # [] is "could not look"
    except Exception:
        return None


def run(roots=()) -> list[Check]:
    """Every check, worst first. One that fails says so and stops nothing."""
    out = []
    for key, check in (("card", card), ("driver", driver), ("scheduling", scheduling),
                       ("windows", windows), ("runtime", runtime), ("guard", folder_guard),
                       ("space", lambda: space(roots)), ("overlays", overlays)):
        try:
            out.append(check())
        except Exception as e:
            from . import log
            log.exception(f"system check {key}", e)
            out.append(_say(key, UNKNOWN, "failed"))
    rank = {WARN: 0, UNKNOWN: 1, NOTE: 2, OK: 3}
    return sorted(out, key=lambda c: rank[c.state])
