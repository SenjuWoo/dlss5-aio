r"""One-click goals for a game's driver settings: best picture, highest frame
rate, lowest latency, cool and quiet.

A goal is only a set of the driver options in nvprofile, so everything it
turns on is visible in the list below it, can be changed one by one and
comes out with the same undo. Options this card, this driver or this game's
graphics API cannot use are left out of the set.
"""
from __future__ import annotations

from dataclasses import dataclass

from . import nvprofile as nv


@dataclass(frozen=True)
class Recipe:
    key: str
    title: str
    help: str
    wants: tuple        # ((option key, choice), ...); "@cap" = below the refresh rate


RECIPES: tuple[Recipe, ...] = (
    Recipe("picture", "Best picture",
           "Newest DLSS models, cleaner generated frames, full texture filtering.",
           (("sr_dll", "on"), ("sr_preset", "latest"), ("rr_dll", "on"), ("rr_preset", "latest"),
            ("fg_dll", "on"), ("fg_preset", "b"), ("aniso", "x16"), ("filtering", "high"))),
    Recipe("speed", "Highest frame rate",
           "DLSS in Performance mode with the model made for it, the lighter "
           "frame generation model and full clocks.",
           (("sr_dll", "on"), ("sr_mode", "performance"), ("sr_preset", "latest"),
            ("rr_mode", "performance"), ("fg_dll", "on"), ("fg_preset", "c"), ("power", "max"))),
    Recipe("latency", "Lowest latency",
           "Shortest queue of frames, no vertical sync, full clocks, no added frames.",
           (("latency", "ultra"), ("vsync", "off"), ("power", "max"), ("smooth_motion", nv.DEFAULT))),
    Recipe("quiet", "Cool and quiet",
           "Holds the frame rate just under the monitor's and slows down in the background.",
           (("fps_cap", "@cap"), ("fps_background", "30"), ("power", "normal"))),
)

BY_KEY = {r.key: r for r in RECIPES}


def cap_for(hz: int) -> int:
    """The frame cap that keeps G-SYNC in range: 3 to 5 below the refresh
    rate, a little more on fast monitors."""
    return max(20, hz - (3 if hz <= 120 else 4 if hz <= 165 else round(hz * 0.025)))


def monitor_hz() -> int:
    """The main monitor's refresh rate, 60 when Windows does not say."""
    try:
        import ctypes
        from ctypes import wintypes

        class DevMode(ctypes.Structure):
            _fields_ = [("name", wintypes.WCHAR * 32), ("spec", wintypes.WORD),
                        ("driver", wintypes.WORD), ("size", wintypes.WORD),
                        ("extra", wintypes.WORD), ("fields", wintypes.DWORD),
                        ("position", ctypes.c_int32 * 2), ("orientation", wintypes.DWORD),
                        ("fixed", wintypes.DWORD), ("colour", ctypes.c_short * 5),
                        ("form", wintypes.WCHAR * 32), ("logpixels", wintypes.WORD),
                        ("bits", wintypes.DWORD), ("width", wintypes.DWORD),
                        ("height", wintypes.DWORD), ("flags", wintypes.DWORD),
                        ("hz", wintypes.DWORD), ("rest", wintypes.DWORD * 8)]
        mode = DevMode(size=ctypes.sizeof(DevMode))
        if ctypes.WinDLL("user32").EnumDisplaySettingsW(None, 0xFFFFFFFF, ctypes.byref(mode)):
            return mode.hz if mode.hz > 1 else 60       # 0 and 1 mean "hardware default"
    except Exception:
        pass
    return 60


def changes(recipe: Recipe, sm: int | None, driver: str | None, api: str | None,
            hz: int = 0) -> dict[str, str]:
    """{option: choice} this PC and this game can use."""
    out = {}
    for key, choice in recipe.wants:
        option = nv.BY_KEY[key]
        if nv.why_not(option, sm, driver) or not nv.for_api(option, api):
            continue
        if choice == "@cap":
            choice = str(cap_for(hz or monitor_hz()))
        elif choice != nv.DEFAULT and not option.number:
            pick = next(c for c in option.choices if c.key == choice)
            if nv.why_not(pick, sm, driver):
                continue
        out[key] = choice
    return out


def active(states: dict, sm: int | None, driver: str | None, api: str | None, hz: int = 0) -> str:
    """The key of the goal whose settings are all in force now, or ""."""
    for recipe in RECIPES:
        want = changes(recipe, sm, driver, api, hz)
        if want and any(v != nv.DEFAULT for v in want.values()) and all(
                k in states and states[k].choice == v for k, v in want.items()):
            return recipe.key
    return ""
