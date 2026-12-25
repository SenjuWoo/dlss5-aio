r"""What Steam's own files say about the installed games: the real name, whether
it is a game or a tool, which exe it starts with which arguments, and
whether it is played online.

Steam keeps this on the PC, in one of two shapes:

    appcache\appinfo\appinfo_00.vdf ... appinfo_ff.vdf     clients since 2026
    appcache\appinfo.vdf                                    older clients

Both are lists of small binary trees ("binary VDF"). Only the apps asked for
are decoded. Reading only, nothing goes online, and a file in a shape not
known here gives no answer instead of a wrong one.
"""
from __future__ import annotations

import os
import struct
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

SHARD = 0x0756442A
SINGLE = {0x07564428: False, 0x07564429: True}      # magic -> keys live in a table
MAX_FILE = 512 * 1024 * 1024
MAX_DEPTH = 32

# Steam's store categories
VAC, MMO, ONLINE_PVP = 8, 20, 36
SINGLE_PLAYER = 2

# Steam's own word for what is installed beside the games and is none
PROGRAMS = ("tool", "application", "config")

# Played against others, and Steam's categories do not say so
ONLINE_IDS = {230410: "Warframe", 1422450: "Deadlock"}


@dataclass(frozen=True)
class Launch:
    exe: str            # as Steam writes it, with forward slashes
    args: str = ""
    kind: str = ""      # "default", "vr", "option1", ...


@dataclass(frozen=True)
class App:
    appid: int
    name: str = ""
    type: str = ""              # game, tool, application, demo, dlc, music ...
    launch: tuple = ()          # for Windows, in Steam's order
    categories: frozenset = field(default_factory=frozenset)

    @property
    def program(self) -> bool:
        """A creation kit, a server, an editor: installed by Steam, not played."""
        return self.type in PROGRAMS

    @property
    def starts(self) -> str:
        """The program behind Steam's play button: the first entry. The others
        are launchers, editors and test builds."""
        return self.launch[0].exe if self.launch else ""

    @property
    def online(self) -> str:
        """Why changing this game's files deserves a question first, or ""."""
        if VAC in self.categories:
            return "VAC"
        if MMO in self.categories:
            return "MMO"
        if ONLINE_PVP in self.categories or self.appid in ONLINE_IDS:
            return "online PvP"
        return ""


# ------------------------------------------------------------- binary VDF

def _text(b: bytes, p: int) -> tuple[str, int]:
    end = b.index(b"\0", p)
    return b[p:end].decode("utf8", "replace"), end + 1


def _tree(b: bytes, p: int, keys: list[str] | None, depth: int = 0) -> tuple[dict, int]:
    if depth > MAX_DEPTH:
        raise ValueError("nested too deep")
    out: dict = {}
    while True:
        kind = b[p]
        p += 1
        if kind == 8:
            return out, p
        if keys is None:
            key, p = _text(b, p)
        else:
            key = keys[struct.unpack_from("<I", b, p)[0]]
            p += 4
        key = key.lower()           # Steam does not mind the case: it writes BetaKey
        if kind == 0:
            out[key], p = _tree(b, p, keys, depth + 1)
        elif kind == 1:
            out[key], p = _text(b, p)
        elif kind == 2:
            out[key] = struct.unpack_from("<i", b, p)[0]
            p += 4
        elif kind == 7:
            out[key] = struct.unpack_from("<Q", b, p)[0]
            p += 8
        else:
            raise ValueError(f"unknown value type {kind}")


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _for_a_branch(where: dict) -> bool:
    """Is a start entry only for other branches than the one everybody has?
    Several can be named, and that one is "public" or "default"."""
    branches = str(where.get("betakey") or "").lower().replace(",", " ").split()
    return bool(branches) and not {"public", "default"} & set(branches)


def _app(appid: int, tree: dict) -> App:
    tree = _dict(tree.get("appinfo")) or tree
    common, config = _dict(tree.get("common")), _dict(tree.get("config"))
    cats = set()
    for key in _dict(common.get("category")):
        number = key.rpartition("_")[2]
        if number.isdigit():
            cats.add(int(number))
    launch, old = [], []
    for entry in _dict(config.get("launch")).values():
        entry = _dict(entry)
        where = _dict(entry.get("config"))
        exe = str(entry.get("executable") or "").replace("\\", "/").strip("/ ")
        if not exe or _for_a_branch(where) or "windows" not in str(where.get("oslist") or "windows"):
            continue
        # "32" is for a 32-bit Windows; Steam passes over it on every other
        (old if str(where.get("osarch")) == "32" else launch).append(
            Launch(exe, str(entry.get("arguments") or "").strip(), str(entry.get("type") or "")))
    launch = launch or old
    return App(appid, str(common.get("name") or ""), str(common.get("type") or "").lower(),
               tuple(launch), frozenset(cats))


# -------------------------------------------------------------- the files

def _read(path: Path) -> bytes:
    if path.stat().st_size > MAX_FILE:
        raise ValueError("too large")
    return path.read_bytes()


def _from_shard(d: bytes, wanted: set[int], out: dict) -> None:
    magic, _universe, _index, _shards, count, table, _n, strings, _blobs = struct.unpack_from("<9I", d)
    if magic != SHARD:
        raise ValueError("another format")
    start = 44 + table
    p, listed = 44, []
    for _ in range(count):
        appid, offset, size, rest = struct.unpack_from("<4I", d, p)
        listed.append((appid, offset, size))
        # 80 bytes each; in a longer table some are longer and say by how much
        p += 80 if table == 80 * count else 16 + rest
    if p != start:
        raise ValueError("another format")
    keys = None
    for appid, offset, size in listed:
        if appid not in wanted:
            continue
        if keys is None:
            keys = [k.decode("utf8", "replace") for k in d[start:start + strings].split(b"\0")]
        at = start + strings + offset
        try:
            out[appid] = _app(appid, _tree(d[at:at + size], 20, keys)[0])
        except (ValueError, IndexError, struct.error):
            continue            # one damaged entry costs only itself


def _from_single(d: bytes, wanted: set[int], out: dict) -> None:
    magic = struct.unpack_from("<I", d)[0]
    if magic not in SINGLE:
        raise ValueError("another format")
    p, keys = 8, None
    if SINGLE[magic]:
        table = struct.unpack_from("<q", d, 8)[0]
        p = 16
        count = struct.unpack_from("<I", d, table)[0]
        keys = [k.decode("utf8", "replace") for k in d[table + 4:].split(b"\0")[:count]]
    while p + 8 <= len(d):
        appid, size = struct.unpack_from("<2I", d, p)
        p += 8
        if appid == 0:
            break
        if appid in wanted:
            try:
                # state, time, token, two hashes and the change number come first
                out[appid] = _app(appid, _tree(d[p + 60:p + size], 0, keys)[0])
            except (ValueError, IndexError, struct.error):
                pass
        p += size


def read(steam: Path, wanted) -> dict[int, App]:
    """{appid: App} for the ids asked for, as far as Steam's files have them."""
    wanted = {int(a) for a in wanted}
    out: dict[int, App] = {}
    if not wanted:
        return out
    cache = Path(steam) / "appcache"
    try:
        shards = sorted((cache / "appinfo").glob("appinfo_*.vdf"))
    except OSError:
        shards = []
    for path, parse in [(p, _from_shard) for p in shards] or [(cache / "appinfo.vdf", _from_single)]:
        try:
            parse(_read(path), wanted, out)
        except (OSError, ValueError, IndexError, struct.error):
            continue
        if len(out) == len(wanted):
            break
    return out


_lock = threading.Lock()
_stamp: tuple = ()
_known: dict[int, App | None] = {}


def _written(steam: Path) -> tuple:
    """Which files hold the apps, and when Steam wrote each."""
    out = [str(steam)]
    for folder in (steam / "appcache" / "appinfo", steam / "appcache"):
        try:
            with os.scandir(folder) as entries:
                for e in entries:
                    if e.name.startswith("appinfo") and e.name.endswith(".vdf"):
                        st = e.stat()
                        out.append((e.name, st.st_mtime_ns, st.st_size))
        except OSError:
            continue
    return tuple(out)


def apps(steam: Path, wanted: Iterable[int], more: Callable[[], Iterable[int]] | None = None) -> dict[int, App]:
    """read(), with the answers kept until Steam writes its files again.

    An app not asked for before means reading every file once more, so `more`
    names the ones worth having out of the same pass."""
    global _stamp
    wanted = {int(a) for a in wanted}
    now = _written(Path(steam))
    with _lock:
        if now != _stamp:
            _known.clear()
            _stamp = now
        if wanted - _known.keys():
            missing = (wanted | set(more() if more else ())) - _known.keys()
            found = read(steam, missing)
            _known.update({a: found.get(a) for a in missing})
        return {a: _known[a] for a in wanted if _known[a] is not None}


# ------------------------------------------------------------ launch flags

# the names games.APIS uses
_FLAGS = (("DX12", ("-dx12", "-d3d12", "-force-d3d12", "/dx12")),
          ("DX11", ("-dx11", "-d3d11", "-force-d3d11", "/dx11")),
          ("Vulkan", ("-vulkan", "-vk", "-force-vulkan")),
          ("OpenGL", ("-opengl", "-gl", "-force-glcore")))


def api_of(app: App, exe: str = "") -> str:
    """The graphics API Steam's default entry asks for by its arguments, or
    "" when it asks for none."""
    exe = exe.replace("\\", "/").lower()
    for entry in app.launch:
        if exe and entry.exe.lower() != exe:
            continue
        words = entry.args.lower().split()
        for api, flags in _FLAGS:
            if any(f in words for f in flags):
                return api
        return ""               # the first entry is the one Steam starts
    return ""
