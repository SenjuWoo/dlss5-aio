"""Colours, type, glyphs and scale for the whole window - one place.

The look is a conservation record: objects photographed on a neutral studio
grey, each carrying a warm paper tag, measured against a ruler. Every screen
and dialog takes its look from here, so a colour changed once changes
everywhere and no dialog drifts into a look of its own.
"""
from __future__ import annotations

import tkinter.font as tkfont
import unicodedata

from .. import i18n

BG = "#1b1c1b"          # the studio floor: neutral grey, a hair warm
RAIL = "#131413"        # the ruler bar across the top
SURF = "#252725"        # fields, rows, plates
SURF2 = "#2f312e"       # buttons, menus, a raised surface
LINE = "#43463f"        # hairlines, hover on SURF2
EDGE = "#777b71"        # the outline of a field, a tick box, a slider: 3:1 on every surface
TEXT = "#ebe7dc"        # paper white
MUTED = "#a9aca3"
DIM = "#9a9e94"         # the quietest text: 4.8:1 on SURF2
AMBER = "#7fb6d6"       # cyanotype blue: the one action colour (name kept for callers)
PAPER = "#e8e2d2"       # accession-tag stock
INK = "#191a18"         # print on the paper
INK_SOFT = "#58594f"    # secondary print on the paper
OK = "#8fc49b"          # calibration green
WARN = "#f27a5f"        # vermilion: risk, and only risk
UNTRIED = "#b59f78"    # a route nobody has proven yet: aged brass, not red
LOG_BG = "#101110"

# Vendor identity is a colour-checker patch, never a logo.
VENDOR = {"nvidia": ("#86b53e", "N"), "amd": ("#d9704a", "A"), "intel": ("#5b8fd4", "I")}

UI_FAMILIES = ("Bahnschrift", "Segoe UI Variable Text", "Segoe UI")
COND_FAMILIES = ("Bahnschrift SemiCondensed", "Bahnschrift", "Segoe UI Semibold", "Segoe UI")
# Bahnschrift has no Chinese, and what Windows puts in its place on a PC in
# another language draws the punctuation of Traditional Chinese.
CHINESE_FAMILIES = ("Microsoft YaHei UI", "Microsoft YaHei")
DATA_FAMILIES = ("Consolas", "Cascadia Mono", "Courier New")
ICON_FAMILIES = ("Segoe Fluent Icons", "Segoe MDL2 Assets", "Segoe UI Symbol")

# Segoe MDL2 Assets / Fluent Icons code points (the same in both)
GLYPH = {
    "search": "", "scan": "", "gear": "", "play": "",
    "check": "", "cross": "", "game": "",
    "remix": "", "help": "", "eye": "", "down": "",
    "up": "", "back": "", "folder": "", "trash": "",
    "compare": "", "people": "", "pilot": "",
    "close": "", "add": "", "warn": "", "info": "",
    "bug": "", "copy": "", "download": "", "link": "",
    "hide": "", "more": "", "refresh": "", "save": "",
    "camera": "", "headset": "", "screen": "", "file": "", "update": "", "chip": "",
    "pc": "",
}

SCALE = 1.0             # pixels per 96-DPI pixel; changes when the window moves to another monitor


def set_scale(dpi: float) -> None:
    global SCALE
    SCALE = max(1.0, dpi / 96.0)
    _measure.clear()


def px(n: float) -> int:
    """A layout length in pixels at the current scale."""
    return max(1, round(n * SCALE))


def pt(size: int) -> int:
    """A font size in points as Tk's pixel size (negative) at this scale. Tk
    works a point size out once per font and keeps it, so a window moved to
    a monitor with another scale kept its old lettering."""
    return -max(1, round(size * SCALE * 96 / 72))


_families: dict[str, str] = {}


def _first_available(names: tuple[str, ...]) -> str:
    if names in (UI_FAMILIES, COND_FAMILIES) and i18n.current() == "zh-CN":
        names = CHINESE_FAMILIES + names
    key = names[0]
    if key not in _families:
        have = set(tkfont.families())
        _families[key] = next((n for n in names if n in have), names[-1])
    return _families[key]


def mono(size: int = 10, bold: bool = False) -> tuple:
    """The interface face (DIN-style); sizes are points. Named `mono` for the
    callers that predate the redesign; only `data` is monospaced now."""
    return (_first_available(UI_FAMILIES), pt(size), "bold" if bold else "normal")


ui = mono


def label(size: int = 9) -> tuple:
    """Semi-condensed face for tag lines and small caps-style labels."""
    return (_first_available(COND_FAMILIES), pt(size), "normal")


def display(size: int = 30) -> tuple:
    """Large headings: the light cut, so a page title reads as lettering."""
    fam = _first_available(UI_FAMILIES)
    return ((fam + " Light") if fam == "Bahnschrift" and "Bahnschrift Light" in set(tkfont.families()) else fam,
            pt(size), "normal")


def data(size: int = 10, bold: bool = False) -> tuple:
    """Hashes, paths and anything that must line up character by character."""
    return (_first_available(DATA_FAMILIES), pt(size), "bold" if bold else "normal")


def icons(size: int = 12) -> tuple:
    return (_first_available(ICON_FAMILIES), pt(size))


_measure: dict[tuple, tkfont.Font] = {}


def in_px(font: tuple) -> tkfont.Font:
    """The face at exactly its pixels. Made from the tuple as it is, Tk would
    go through points, and for a size it has drawn before through those of the
    monitor it was first drawn on: too narrow on one with another scale."""
    family, size, *style = font
    return tkfont.Font(family=family, size=size, weight="bold" if "bold" in style else "normal")


def width(text: str, font: tuple) -> int:
    import tkinter as _tk
    key = (font, id(_tk._default_root))
    f = _measure.get(key)
    if f is None:
        f = _measure[key] = in_px(font)
    return f.measure(text)


def fit(text: str, font: tuple, room: int) -> str:
    """The text, cut with an ellipsis where it would not fit in `room` px."""
    if width(text, font) <= room:
        return text
    lo, hi = 0, len(text)           # the longest start that fits with its ellipsis
    while lo < hi:
        mid = (lo + hi + 1) // 2
        lo, hi = (mid, hi) if width(text[:mid] + "…", font) <= room else (lo, mid - 1)
    return text[:lo].rstrip() + "…"


def wrap(text: str, font: tuple, room: int, most: int = 3) -> list[str]:
    """The text in at most `most` lines, the last one cut if it must be. It
    breaks at a space, or anywhere in writing that has none."""
    out: list[str] = []
    for part in str(text).splitlines() or [""]:
        while part:
            if len(out) == most - 1 or width(part, font) <= room:
                out.append(fit(part, font, room))
                break
            n = len(fit(part, font, room)) - 1
            at = part.rfind(" ", 0, n + 1)
            n = at if at > n // 2 else max(1, n)
            out.append(part[:n].rstrip())
            part = part[n:].lstrip()
        if len(out) >= most:
            break
    return out or [""]


def plain_name(text: str) -> str:
    """A game's name without emoji, for drawing. Tk looks through every font
    on the PC for the first one: 200 to 800 ms before the window shows."""
    return "".join(ch for ch in text if not (
        ch in "\u200d\u20e3" or "\ufe00" <= ch <= "\ufe0f"
        or ord(ch) > 0xFFFF and unicodedata.category(ch) in ("So", "Sk", "Cs", "Co", "Cn", "Cf"))).strip() or text


def fit_start(text: str, font: tuple, room: int) -> str:
    """The end of a path, with the ellipsis in front where it is cut."""
    if width(text, font) <= room:
        return text
    while text and width("\u2026" + text, font) > room:
        text = text[1:]
    return "\u2026" + text


def tag_points(x1, y1, x2, y2, cut=None):
    """Polygon for a paper tag: a rectangle with its top-right corner clipped."""
    cut = px(8) if cut is None else cut
    return (x1, y1, x2 - cut, y1, x2, y1 + cut, x2, y2, x1, y2)


# The status colours are mixed for the dark ground; printed on the paper tag
# they need their darker cut to stay readable.
_ON_PAPER = {OK: "#286b3b", WARN: "#b53a1f", AMBER: "#1d5f86", UNTRIED: "#7a5f2c",
             TEXT: INK, MUTED: INK_SOFT, DIM: INK_SOFT}


def on_paper(colour: str) -> str:
    """The same status colour as ink on the paper tag."""
    return _ON_PAPER.get(colour, colour)


API_NAMES = {"DX8": "DirectX 8", "DX9": "DirectX 9", "DX10": "DirectX 10", "DX11": "DirectX 11",
             "DX12": "DirectX 12", "OPENGL": "OpenGL", "VULKAN": "Vulkan"}


def level_colour(level: str) -> str:
    """The level of a route, as a calm status colour (red is for failures only)."""
    return {"stable": OK, "beta": AMBER}.get(level, UNTRIED)


def api_name(api: str | None) -> str:
    return API_NAMES.get(str(api or "").upper().replace(" ", ""), str(api or "?"))
