"""Spotting anti-cheat before it wastes the user's time - or gets them banned.

ReShade with add-ons injects a DLL and detours graphics entry points. Every
kernel-level anti-cheat treats that as tampering. The result is one of:

  * the game refuses to start
  * ReShade is silently prevented from loading, so nothing happens and the
    user assumes the tool is broken
  * an account ban

Arma 3 and Arma Reforger are the common report: both ship BattlEye, both do
nothing when set up, and neither is a tool bug. Saying so up front is more
useful than letting someone install and wonder.

Detection is by file, so it covers games nobody has told us about. A few games
keep their anti-cheat outside of their folder; those are known by the name of
their program.

A marker matches a whole word of a program's file name, or the whole name of
a folder, never the middle of one: "vanguard" inside some asset name told the
owner of Rise of the Tomb Raider - a single-player game - that Riot Vanguard
was installed (#187), and a mod called "Ricochet Framework" did the same to
Skyrim. And every warning names the file it rests on, so a wrong one can be
checked.
"""
from __future__ import annotations

import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from . import foldertree, log

EAC, HOYO, NETEASE = "Easy Anti-Cheat", "HoYoverse anti-cheat", "NetEase anti-cheat"
ACE, PUNKBUSTER, GAMEGUARD = "ACE (Anti-Cheat Expert)", "PunkBuster", "nProtect GameGuard"

# (marker, product). Matched case-insensitively as a whole word: the character
# before it and after it (digits after it aside, mhyprot3.sys) must not be a
# letter or digit.
MARKERS: tuple[tuple[str, str], ...] = (
    ("beservice", "BattlEye"),
    ("beclient", "BattlEye"),
    ("belauncher", "BattlEye"),
    ("battleye", "BattlEye"),
    ("easyanticheat", EAC),
    ("eac_launcher", EAC),
    ("eaclauncher", EAC),
    ("start_protected_game", EAC),
    # Riot Vanguard and FACEIT install outside of every game folder; only
    # their own files are evidence, not the word.
    ("vgk.sys", "Riot Vanguard"),
    ("vgc.exe", "Riot Vanguard"),
    ("faceit.sys", "FACEIT AC"),
    ("gameguard", GAMEGUARD),
    ("gamemon.des", GAMEGUARD),
    ("gamemon64.des", GAMEGUARD),
    ("npggnt", GAMEGUARD),
    ("xigncode", "XIGNCODE3"),
    ("x3.xem", "XIGNCODE3"),
    ("x3_x64.xem", "XIGNCODE3"),
    ("xhunter", "XIGNCODE3"),
    # Denuvo alone is the copy protection most single-player games carry;
    # only its anti-cheat product is anti-cheat.
    ("denuvo-anti-cheat", "Denuvo Anti-Cheat"),
    ("denuvoanticheat", "Denuvo Anti-Cheat"),
    ("punkbuster", PUNKBUSTER),
    ("pnkbstra", PUNKBUSTER),
    ("pnkbstrb", PUNKBUSTER),
    ("pbsvc", PUNKBUSTER),
    ("equ8", "EQU8"),
    # The driver Activision's games keep beside them. Not the word: mods and
    # sounds are called ricochet too.
    ("randgrid.sys", "Ricochet"),
    # EA's own anti-cheat (EA SPORTS FC, Battlefield): the service launcher
    # sits beside the game.
    ("eaanticheat", "EA Javelin"),
    ("ea_anticheat", "EA Javelin"),
    ("mhyprot", HOYO),
    ("mhypbase", HOYO),
    ("hoyokprotect", HOYO),
    # Elytra: a kernel anti-cheat that new Unreal shooters ship as a folder
    # of its own beside the game, with its installer in it (WARDOGS). No
    # file next to the executable, so the folder name is the evidence.
    ("elytra", "Elytra Anti-Cheat"),
    ("ace-base", ACE),
    ("anticheatexpert", ACE),
    ("sguard", ACE),
    ("sguardsvc", ACE),
    ("tenprotect", "TenProtect"),
    ("neacclient", NETEASE),
    ("neacsafe", NETEASE),

    # Games with nothing in their folder named after the anti-cheat: the
    # program's own name is the evidence.
    # Activision's PC titles since Warzone/Vanguard (Black Ops 6/7, Modern
    # Warfare II/III), also as cod22-cod.exe (#856: Black Ops 7 took part in
    # "update all").
    ("cod.exe", "Ricochet"),
    # HoYoverse titles: the driver installs system-wide and closes the game
    # the moment a proxy DLL is seen (#29).
    ("zenlesszonezero.exe", HOYO),
    ("genshinimpact.exe", HOYO),
    ("yuanshen.exe", HOYO),
    ("starrail.exe", HOYO),
    ("bh3.exe", HOYO),
    # Arknights: Endfield named our dxgi.dll an "illegal hijack module"
    # (#991 #992).
    ("endfield.exe", ACE),
    ("marvel-win64-shipping.exe", NETEASE),
    ("narakabladepoint.exe", NETEASE),
    ("valorant-win64-shipping.exe", "Riot Vanguard"),
    ("league of legends.exe", "Riot Vanguard"),
    ("cs2.exe", "VAC"),
    ("dota2.exe", "VAC"),
    ("overwatch.exe", "Warden"),
    ("wow.exe", "Warden"),
    ("wowclassic.exe", "Warden"),
    ("robloxplayerbeta.exe", "Hyperion"),
)

_PRODUCT = dict(MARKERS)
# One pattern for all of them: a game folder has tens of thousands of names.
_NAMES = "(" + "|".join(re.escape(m) for m in _PRODUCT) + r")\d*"
_WORD = re.compile(r"(?<![a-z0-9])" + _NAMES + r"(?![a-z0-9])")
_WHOLE = re.compile(_NAMES)
# What an anti-cheat is made of. Mods, sounds and textures use the same words.
PROGRAMS = (".exe", ".dll", ".sys", ".des", ".xem")

# How far detect() goes down from the game folder. The walk is breadth first:
# what the limits leave out of a big tree is its deepest part, and the folders
# with programs in them are looked at on their own.
DEPTH = 5
MAX_FOLDERS = 400
SECONDS = 2.0


def match(name: str, folder: bool = False) -> str | None:
    """The product a file name (or, with `folder`, a folder name) belongs to,
    or None."""
    low = name.lower()
    if folder:
        hit = _WHOLE.fullmatch(low)
    else:
        hit = _WORD.search(low) if low.endswith(PROGRAMS) else None
    return _PRODUCT[hit.group(1)] if hit else None


@dataclass
class Finding:
    products: list[str]
    evidence: list[str]
    # Why the folder could not be read. Nothing found in a folder nobody could
    # look into is not "no anti-cheat": whoever acts on this asks first.
    unknown: str = ""

    @property
    def present(self) -> bool:
        return bool(self.products)

    @property
    def summary(self) -> str:
        return ", ".join(sorted(set(self.products)))

    @property
    def found(self) -> str:
        """The files the warning rests on, for the person to check."""
        return "found: " + ", ".join(self.evidence) if self.evidence else ""


def _refused(folder) -> str:
    """"" when this folder can be listed, else what Windows said."""
    try:
        with os.scandir(folder):
            return ""
    except OSError as e:
        return f"{folder}: {e.strerror or type(e).__name__}"


# --------------------------------------------------------------- services

_SERVICES = r"SYSTEM\CurrentControlSet\Services"
_KERNEL = (1, 2)                # driver, file system driver
_IMAGE = re.compile(r'"([^"]+)"|(.*?\.(?:exe|sys))(?=\s|$)', re.IGNORECASE)
_known: tuple[float, list[tuple[int, str, str]]] = (0.0, [])
_lock = threading.Lock()


def _read_services() -> list[tuple[int, str]]:
    """(type, program) of every Windows service and driver. Read only."""
    out: list[tuple[int, str]] = []
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _SERVICES) as top:
            for i in range(winreg.QueryInfoKey(top)[0]):
                try:
                    with winreg.OpenKey(top, winreg.EnumKey(top, i)) as k:
                        kind = winreg.QueryValueEx(k, "Type")[0]
                        image = winreg.QueryValueEx(k, "ImagePath")[0]
                except OSError:
                    continue
                if isinstance(image, str):
                    image = os.path.expandvars(image).removeprefix("\\??\\")
                    hit = _IMAGE.match(image)
                    out.append((kind, (hit.group(1) or hit.group(2)) if hit else image))
    except (ImportError, OSError):
        pass
    return out


def _services() -> list[tuple[int, str, str]]:
    """(type, path to compare, file name), read again after half a minute: a
    scan asks for every game."""
    global _known
    with _lock:
        at, rows = _known
        if not at or time.monotonic() - at > 30:
            rows = [(kind, os.path.normcase(image), os.path.basename(image)) for kind, image in _read_services()]
            _known = (time.monotonic(), rows)
        return rows


def _services_in(folders) -> list[tuple[str, str]]:
    """(file, product) of the services that run out of these folders.

    Only those: a PC with Vanguard or EA's service on it says nothing about
    the game at hand. A kernel driver inside a game folder is an anti-cheat
    under whatever name it has.
    """
    tops = tuple({os.path.normcase(spell(d)).rstrip(os.sep) + os.sep
                  for d in folders for spell in (os.path.abspath, os.path.realpath)})
    out = []
    for kind, image, name in _services():
        if image.startswith(tops):
            product = match(name) or ("a kernel driver" if kind in _KERNEL else None)
            if product:
                out.append((name, product))
    return out


# -------------------------------------------------------------- detection

def _beside(folder: Path, places) -> list[Path]:
    """The folders the game's programs are in and those between them and the
    game folder: an anti-cheat sits beside a program or beside its folder."""
    out: list[Path] = []
    for place in map(Path, places):
        for d in [place, *place.parents]:
            if d == folder or (d != place and folder not in d.parents):
                break
            if d not in out:
                out.append(d)
    return out


def detect(install_dir: Path, folder: Path, programs=()) -> Finding:
    """Look for anti-cheat in the game folder and beside the game's programs.

    `programs` are more folders with a program of the game in them: one that
    starts through a launcher has its anti-cheat beside the real program
    (see of_game). Inside of a scan it is answered from the scan's listings:
    whoever is about to write calls dlss.forget_walk() first.
    """
    install_dir, folder = Path(install_dir), Path(folder)
    found: dict[str, str] = {}
    closed = 0
    whole = foldertree.Walk(folder, depth=DEPTH, seconds=SECONDS, folders=MAX_FOLDERS)
    near = [foldertree.Walk(d, depth=1, seconds=SECONDS) for d in _beside(folder, [install_dir, *programs])]
    for walk in [*near, whole]:
        for root, dirs, files in walk:
            for name in dirs:
                product = match(name, folder=True)
                if product:
                    found[name] = product
            for name in files:
                product = match(name)
                if product:
                    found[name] = product
            closed += not dirs and not files and bool(_refused(root))
    found.update(_services_in((folder, install_dir)))

    unknown = _refused(folder)
    if not unknown and install_dir != folder and install_dir.is_dir():
        unknown = _refused(install_dir)
    if closed or whole.stopped == foldertree.TIME:
        log.write(f"anti-cheat check of {folder}: {whole.seen} folders read"
                  + (", then the time was up" if whole.stopped == foldertree.TIME else "")
                  + (f"; {closed} could not be read" if closed else ""), "warn")
    return Finding(products=sorted(set(found.values())), evidence=sorted(found)[:4], unknown=unknown)


# What of_game() said, so that a question asked on the window's thread does
# not wait for a walk.
_answers: dict[tuple[str, str], Finding] = {}


def _key(install_dir, folder) -> tuple[str, str]:
    return os.path.normcase(os.path.abspath(install_dir)), os.path.normcase(os.path.abspath(folder))


def of_game(game) -> Finding:
    """detect() for a game of the library: beside every program it could be
    started with, not only the chosen one."""
    out = detect(game.install_dir, game.folder,
                 [Path(c).parent for c in getattr(game, "candidates", None) or ()])
    if not out.unknown:
        _answers[_key(game.install_dir, game.folder)] = out
    return out


def last(game) -> Finding:
    """The answer this run already has for the game, else a new one. For the
    words of a question; what decides about a write is of_game()."""
    return _answers.get(_key(game.install_dir, game.folder)) or of_game(game)


def forget(folder=None) -> None:
    """Something was written into `folder` (or anywhere): look again."""
    if folder is None:
        _answers.clear()
        return
    top = _key(folder, folder)[0]
    for k in list(_answers):
        if top in k:
            _answers.pop(k, None)


WARNING = (
    "{product} is installed with this game.\n\n"
    "Anti-cheat and ReShade add-ons do not coexist. Expect one of: the game "
    "refuses to start, ReShade is blocked so nothing happens at all, or your "
    "account is banned. This is not something the tool can work around - it is "
    "the anti-cheat doing its job.\n\n"
    "If you play this game online, do not install here."
)


# Replacing a runtime the game ships is not the same act as injecting a
# DLL, and it carries its own risk: a launcher that verifies its files puts
# the old one back (harmless), and an online game's anti-cheat may treat a
# changed file as tampering (not harmless). Said before the swap, not after.
SWAP_WARNING = (
    "Swapping {name} replaces a file the game itself ships.\n\n"
    "The one that is there is backed up and comes back when you uninstall, "
    "so nothing is lost. Two things to know before you do it: a launcher "
    "that verifies its files will simply put its own copy back, and in an "
    "online game an anti-cheat can treat a changed file as tampering.\n\n"
    "For a single-player game this is the usual way to move off an old "
    "build. For anything you play online, keep the game's own file."
)


def swap_message(name: str) -> str:
    """What to say before replacing a runtime the game shipped."""
    return SWAP_WARNING.format(name=name)


def message(f: Finding) -> str:
    return WARNING.format(product=f.summary) + (f"\n\n({f.found})" if f.found else "")
