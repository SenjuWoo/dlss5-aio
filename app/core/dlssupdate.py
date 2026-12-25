r"""Keeping a game's own NVIDIA DLSS runtimes current, with or without DLSS 5.

A game ships super resolution (nvngx_dlss.dll), frame generation
(nvngx_dlssg.dll) and ray reconstruction (nvngx_dlssd.dll) where its engine
loads them, and keeps whatever build it shipped with for years. This module
finds them, compares them with NVIDIA's own newest build, replaces them, and
puts the game's own back on request.

The record
----------
`dlss5-dlss-update.json` in the game's root folder lists every file this
module replaced: its path relative to that folder, the family, the game's
own version, and the version, size and SHA-256 of what was written. The
game's own file is kept beside it as `<name>.dlss5-dlss-original`.

That suffix is deliberately NOT the DLSS 5 installer's `.dlss5-autopilot-
backup`. The installer's uninstall restores every backup with its own suffix
it finds in the install folder, and reads one beside a runtime as "this
install swapped it". Sharing it would make uninstalling DLSS 5 silently undo
a DLSS update, and would make the next DLSS 5 install treat the game's
runtime as its own. With separate suffixes the two writers stack:

    game's own  ->  DLSS update  ->  DLSS 5 install swap
                    (.dlss5-dlss-original)  (.dlss5-autopilot-backup)

and each one takes back only its own layer.

Invariants
----------
1. The game's own file exists on disk at all times: as the runtime itself,
   as our `.dlss5-dlss-original`, as the DLSS 5 install's backup, or set
   aside under a suffix of ours. No operation here deletes a runtime that is
   not a build this module wrote itself, or a backup that is not an exact
   copy of the file on disk; a runtime in the way is renamed
   `.dlss5-dlss-displaced-<time>`. A backup that is damaged is not put back
   and not deleted: the person is sent to the launcher, which can fetch the
   real one.
2. A backup is made from the file on disk when there is none, after the
   record names it, and never overwritten. Updating a build this module wrote keeps the first backup,
   and with that backup gone makes none: the file on disk is then byte for
   byte what this module wrote (the record's hash of it), not the game's
   own, and filing it as the original would let restore put it over a
   genuine file later. A backup found with no record (the record was lost)
   is adopted as the original.
3. A file the DLSS 5 install swapped (its backup sits beside it) is not
   updated here: the install owns that layer, and its uninstall would put
   back what was under it. The page says to change it in the game's
   settings.
4. A DLSS 5 install over a file updated here backs up OUR build as "what was
   there", and its uninstall restores it - so uninstalling DLSS 5 leaves the
   DLSS update in place. Restoring here while DLSS 5 is installed on top
   hands the game's own file to the install's backup slot - only when that
   backup is the build this module wrote; otherwise nothing moves and the
   page says to uninstall DLSS 5 first.
5. A file that is no longer what was written (a launcher verified its files,
   the game updated itself, another tool) is left alone. Its backup and
   record entry stay - another tool may put our build back, and only the
   backup holds the game's own - until the file on disk is an exact copy of
   the backup (the launcher put the game's own back): then the backup is a
   duplicate, and it and the entry go.
6. Restore with the backup missing leaves the updated file in place, drops
   the entry and says so. A runtime that disappeared while its backup is
   there is put back by restore.
7. Everything read from the record is untrusted: an entry must resolve
   inside the game (or its install folder) and name one of the three
   runtimes, and the backup path is derived from it, never read. Whether a
   backup is needed is decided from the disk, not from the record; the
   record only withholds one when the file's own bytes hash to what it says
   was written. Its version and size are not enough: a record naming the
   game's own build would otherwise send that file away unkept.
8. The download is a 64-bit Windows DLL of a sane size before anything is
   touched, the runtime is re-read right before it is replaced (another
   writer may have been at it), and it is replaced whole (written beside,
   then renamed over), never half.
9. One writer at a time: the window runs these jobs under the same busy flag
   installs, autopilot and uninstall wait for.
10. Only the game's own runtimes are updated. A copy that came with a mod or
    that a tool keeps for itself is listed (Entry.origin) and left alone
    unless it was asked for by name; one in a folder that is linked to
    somewhere outside of the game never is.
11. scan() remembers hashes between runs. Whatever writes, restores or
    deletes hashes the file itself.
"""
from __future__ import annotations

import functools
import json
import os
import shutil
import struct
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import (anticheat, dlss, foldertree, gamelock, games, installer, ledger, log, net, pe, prefs, runtimecatalog,
               sources, steaminfo, watch)

# Exact filenames keep AMD's incompatible combined and split APIs separate.
FAMILIES = runtimecatalog.FAMILIES
FILE_OF = {f: n for f, n, _ in FAMILIES}
FAMILY_OF = {n: f for f, n, _ in FAMILIES}
LABEL = {f: lab for f, _, lab in FAMILIES}
ORDER = {f: i for i, (f, _, _) in enumerate(FAMILIES)}

RECORD = "dlss5-dlss-update.json"
ORIGINAL_SUFFIX = ".dlss5-dlss-original"
DISPLACED_SUFFIX = ".dlss5-dlss-displaced"      # a runtime restore or update found in the way
PART_SUFFIX = ".dlss5-dlss-part"
CACHE_NAME = "dlss-scan.json"
DIGESTS_NAME = "dlss-digests.json"

ORIGINAL, UPDATED, INSTALL, MISSING = "original", "updated", "install", "missing"

# Refusal kinds, so the page can draw each one as its own state.
R_32BIT, R_RUNNING, R_ANTICHEAT, R_READONLY, R_OFFLINE, R_NOTHING, R_SPACE = (
    "32bit", "running", "anticheat", "readonly", "offline", "nothing", "space")

# Whose a runtime is, when it is not the game's own.
MOD, TOOL, OUTSIDE = "mod", "tool", "outside"
ORIGIN = {MOD: "supplied by a mod", TOOL: "a copy that a tool keeps",
          OUTSIDE: "in a folder linked to outside of the game"}
# Where mods for Bethesda's games keep upscalers. Detection's walk stays out
# of Data, and these must not make it a game with DLSS.
_MOD_HOMES = ("Data/Shaders/Upscaling", "Data/SKSE/Plugins", "Data/F4SE/Plugins")
# REDmod's own copies, and the ones REFramework makes again at every start.
_REDMOD, _STORAGE = ("tools", "redmod"), "_storage_"
# Vortex marks the folders it made and lists the files it put into others.
_VORTEX_MARK, _VORTEX_LIST = "__folder_managed_by_vortex", "vortex.deployment."
_VORTEX_MAX = 64 << 20

UNREAD = "unknown anti-cheat"       # anticheat_info()'s name for a folder nobody could read

SPARE = 64 << 20                    # left free on the game's drive


@dataclass
class Entry:
    path: Path
    rel: str
    family: str
    version: str
    state: str = ORIGINAL
    original: str = ""            # the game's own version, once swapped
    label: str = ""               # the build this module wrote there
    backup: Path | None = None    # our copy of the game's own, when present
    origin: str = ""              # "" for the game's own, else MOD, TOOL or OUTSIDE

    @property
    def name(self) -> str:
        return FILE_OF[self.family]

    def to_json(self) -> dict:
        return {"rel": self.rel, "family": self.family, "version": self.version,
                "state": self.state, "original": self.original, "label": self.label,
                "backup": self.backup is not None, "origin": self.origin}


@dataclass
class Report:
    done: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    error: str = ""
    refused: str = ""             # one of the R_ kinds when nothing was tried
    freed: int = 0                # bytes free_redundant_backups gave back
    kept: int = 0                 # newer files of the game's own that a restore left in place

    @property
    def ok(self) -> bool:
        return not self.error and not self.refused


# "Nothing was changed" is true of one runtime; after another went through it is not
_NOTHING = __import__("re").compile(r"[;,.]?\s*[Nn]othing was changed[.;]?")


class _Stop(Exception):
    def __init__(self, text: str, kind: str = ""):
        super().__init__(text)
        self.kind = kind


# ---------------------------------------------------------------- helpers

def _ver(s: str) -> tuple:
    return installer._ver(s)


def _number(label: str) -> str:
    """"310.9.1" from "310.9.1 (NVIDIA SDK)"."""
    import re
    m = re.match(r"\s*v?(\d+(?:\.\d+)*)", label or "")
    return m.group(1) if m else ""


def _key(p) -> str:
    try:
        return os.path.normcase(os.path.realpath(str(p)))
    except OSError:
        return os.path.normcase(os.path.abspath(str(p)))


def _rel(folder: Path, p: Path) -> str:
    """One spelling per file: resolved, relative to the resolved game folder.

    A junction or an 8.3 name would otherwise give the same runtime two
    record keys, or an absolute one the record then refuses.
    """
    try:
        return Path(os.path.realpath(str(p))).relative_to(os.path.realpath(str(folder))).as_posix()
    except (ValueError, OSError):
        try:
            return Path(p).relative_to(folder).as_posix()
        except ValueError:
            return str(p).replace("\\", "/")


def _is_x64(p: Path) -> bool:
    try:
        return pe.exe_bitness(p) == 64
    except (pe.PEError, OSError):
        return False


def _in_use(p: Path) -> bool:
    """There, and not even readable: a program holds it and shares nothing."""
    try:
        with open(p, "rb"):
            return False
    except FileNotFoundError:
        return False
    except OSError:
        return True


def _install_backup(p: Path) -> Path | None:
    """The DLSS 5 install's backup beside this runtime, when it swapped it."""
    for s in (installer.BACKUP_SUFFIX,) + tuple(installer.LEGACY_BACKUP_SUFFIXES):
        b = p.with_name(p.name + s)
        if b.is_file():
            return b
    return None


def _ours(p: Path) -> Path:
    return p.with_name(p.name + ORIGINAL_SUFFIX)


def _same_build(a: Path, b: Path, digest=None) -> bool:
    """Only byte identity permits deleting a supposedly duplicate backup.

    `digest` is scan()'s remembered hash; without it the files are read."""
    digest = digest or net.sha256
    va = pe.file_version(a)
    try:
        return (bool(va) and _ver(va) == _ver(pe.file_version(b))
                and _size(a) == _size(b) >= 0 and digest(a) == digest(b))
    except OSError:
        return False


def _identical(p: Path, bak: Path) -> bool:
    """Is the backup, byte for byte and read just now, the file in the game?
    Asked right before one is deleted; no when one is only a link to the other."""
    if p.is_symlink() or bak.is_symlink():
        return False
    with open(p, "rb") as a, open(bak, "rb") as b:
        while True:
            block = a.read(1 << 20)
            if block != b.read(1 << 20):
                return False
            if not block:
                return True


def _whole_dll(p: Path) -> bool:
    """A 64-bit DLL with every section and its signature inside the file: one
    that was cut off still has a good header and a version."""
    size = p.stat().st_size
    with open(p, "rb") as f:
        head = f.read(8192)
    try:
        off, = struct.unpack_from("<I", head, 0x3C)
        machine, sections = struct.unpack_from("<HH", head, off + 4)
        optional, = struct.unpack_from("<H", head, off + 20)
        if head[:2] != b"MZ" or head[off:off + 4] != b"PE\0\0" or machine != pe.PE_X64:
            return False
        ends = [sum(struct.unpack_from("<II", head, off + 24 + optional + 40 * i + 16)) for i in range(sections)]
        if struct.unpack_from("<I", head, off + 24 + 108)[0] > 4:
            ends.append(sum(struct.unpack_from("<II", head, off + 24 + 112 + 4 * 8)))
        return max(ends, default=0) <= size
    except struct.error:
        return False


def _damaged(bak: Path, r: dict | None) -> str:
    """Why this backup cannot be the game's own file, or "".

    The hash taken when it was made settles it. A record from before that was
    kept, or none, leaves the file's own structure and its version. Raises
    OSError when it cannot be read: a virus scanner holding it for a moment
    says nothing about what is in it."""
    r = r or {}
    if r.get("original_sha256"):
        return "" if net.sha256(bak) == r["original_sha256"] else "its content changed since it was made"
    if not _whole_dll(bak):
        return "it is not a whole 64-bit DLL"
    version = pe.file_version(bak)
    if r.get("original") and _ver(version) != _ver(r["original"]):
        return f"it is {version or 'a file without a version'}, and the game's own was {r['original']}"
    return ""


def _outside(g, p: Path) -> bool:
    """Does a linked folder on the way lead out of the game?"""
    try:
        installer._safe_target(Path(g.folder), p, Path(g.install_dir))
        return False
    except (net.OutsideError, OSError):
        return True


def _no_room(folder: Path, need: int) -> str:
    """"" when the drive has `need` bytes and some to spare, else what to say.
    A drive whose free space cannot be read is not called full."""
    try:
        free = shutil.disk_usage(folder).free
    except OSError:
        return ""
    return "" if free >= need + SPARE else _full(folder, need)


def _full(folder: Path, need: int) -> str:
    try:
        free = net.human(shutil.disk_usage(folder).free)
    except OSError:
        free = "not enough"
    return (f"The drive with {folder} is too full: this needs {net.human(need + SPARE)} and {free} is free. "
            f"Free some up, then try again.")


def _set_aside(p: Path, suffix: str, runtime: Path | None = None) -> Path:
    """Rename a file out of the way, never over another file.

    Named after the runtime it belongs to (`nvngx_dlss.dll<suffix>-<time>`),
    so a backup set aside does not end up with two suffixes.
    """
    stamp = int(time.time())
    for n in range(100):
        target = p.with_name(f"{(runtime or p).name}{suffix}-{stamp}" + (f"-{n}" if n else ""))
        if not target.exists():
            os.replace(p, target)
            return target
    raise OSError(f"no free name to set {p.name} aside")


def _size(p: Path) -> int:
    try:
        return p.stat().st_size
    except OSError:
        return -1


# ---------------------------------------------------------------- the record

def record_path(g) -> Path:
    return Path(g.folder) / RECORD


def load_record(g) -> list[dict]:
    """The record's entries that are safe to act on (invariant 7)."""
    p = record_path(g)
    try:
        data = json.loads(p.read_text(encoding="utf8"))
    except (OSError, ValueError):
        return []
    rows = data.get("files") if isinstance(data, dict) else None
    out: list[dict] = []
    seen: set[str] = set()
    for e in rows if isinstance(rows, list) else []:
        if not isinstance(e, dict):
            continue
        rel, fam = e.get("path"), e.get("family")
        if not isinstance(rel, str) or fam not in FILE_OF:
            continue
        target = None
        for base, absolute in ((Path(g.folder), False), (Path(g.install_dir), True)):
            try:
                target = net.inside(base, rel, absolute_ok=absolute)
                break
            except (net.OutsideError, OSError):
                continue
        if target is None:
            log.write(f"dlss update record: ignored an entry outside the game folder: {rel}", "warn")
            continue
        if target.name.lower() != FILE_OF[fam]:
            log.write(f"dlss update record: ignored an entry that is not a {FILE_OF[fam]}: {rel}", "warn")
            continue
        import posixpath
        rel = posixpath.normpath(rel.replace("\\", "/"))
        # one entry per FILE: an absolute and a relative spelling of one
        # runtime would otherwise be two entries, one of them always stale
        ident = _key(target)
        if ident in seen:
            continue
        seen.add(ident)
        if Path(rel).is_absolute():
            rel = _rel(Path(g.folder), target)
        try:
            size = int(e.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        out.append({"path": rel, "family": fam, "original": str(e.get("original") or ""),
                    "original_sha256": _hash_text(e.get("original_sha256")),
                    "written": str(e.get("written") or ""), "size": size,
                    "label": str(e.get("label") or ""), "at": e.get("at") or 0,
                    "sha256": _hash_text(e.get("sha256"))})
        if _hash_text(e.get("over")):
            out[-1]["over"] = _hash_text(e["over"])
        exe = e.get("exe")
        if isinstance(exe, list) and [type(x) for x in exe] == [str, int, int]:
            out[-1]["exe"] = exe
    return out


def _stamp(g) -> dict:
    """{"exe": [name, size, date]}: the game's program as it is now."""
    now = installer._exe_stamp(g.exe)
    return {"exe": [_rel(Path(g.folder), Path(g.exe)), *now]} if now else {}


def _game_updated(g, r: dict) -> bool:
    """Was the game updated since this file was written? The program recorded
    then is not the same any more; without one on the record (before 3.0) it
    is newer than the record."""
    name, *then = r.get("exe") or ("", "record", r.get("at"))
    try:
        exe = net.inside(Path(g.folder), name) if name else g.exe
    except (net.OutsideError, OSError):
        return False
    return bool(then[1]) and installer._exe_changed({"exe_stamp": then}, exe)


def _hash_text(value) -> str:
    text = str(value or "").lower()
    return text if len(text) == 64 and all(ch in "0123456789abcdef" for ch in text) else ""


def _save_record(g, rows: list[dict]) -> None:
    p = record_path(g)
    if not rows:
        try:
            p.unlink(missing_ok=True)
        except OSError:
            pass
        return
    installer._write_atomic(p, json.dumps({"tool": "dlss5-autopilot", "kind": "dlss-update",
                                           "version": 1, "files": rows}, indent=2))


def _find(rows: list[dict], rel: str) -> dict | None:
    return next((r for r in rows if r["path"].lower() == rel.lower()), None)


def _is(p: Path, want: str, digest=None) -> bool:
    """Does this file hash to `want`? No hash to compare with is a no."""
    try:
        return len(want) == 64 and (digest or net.sha256)(p) == want
    except OSError:
        return False


def _written_here(p: Path, r: dict, digest=None) -> bool:
    """Is the file on disk, byte for byte, what this module wrote there?

    The record's hash of the written file, taken right after writing it. A
    record without one (older, or hand-made) proves nothing."""
    return _is(p, r.get("sha256") or "", digest)


def _matches(p: Path, version: str, r: dict, digest=None) -> bool:
    """Is the file on disk still what this module wrote? While one build
    takes the place of another (`over`), either is."""
    if r.get("over") and _is(p, r["over"], digest):
        return True
    if not r.get("written") or not version:
        return False
    if _ver(version) != _ver(r["written"]):
        return False
    return (not r.get("size") or _size(p) == r["size"]) and _written_here(p, r, digest)


# ---------------------------------------------------------------- hashes scan() remembers

_digests: dict = {}             # {"file": which one was read, "rows": {path: [size, time, file number, hash]}}
_digests_lock = threading.Lock()


def _digest_rows() -> dict[str, list]:
    """The remembered hashes, read once. Call it with the lock held."""
    file = prefs.FILE.parent / DIGESTS_NAME
    if _digests.get("file") != file:
        try:
            rows = json.loads(file.read_text(encoding="utf8"))
        except (OSError, ValueError):
            rows = {}
        rows = {k: v for k, v in rows.items() if isinstance(v, list) and len(v) == 4 and _hash_text(v[3])
                and os.path.isfile(k)} if isinstance(rows, dict) else {}
        _digests.update(file=file, rows=rows, new=False)
    return _digests["rows"]


def _digest(p: Path) -> str:
    """The file's SHA-256 for scan(), which only shows it: remembered for as
    long as size, time and file number are the same. The runtimes of a big
    library are gigabytes, and were read again for every look at the page."""
    st = p.stat()
    seen = [st.st_size, st.st_mtime_ns, st.st_ino]
    key = _key(p)
    with _digests_lock:
        row = _digest_rows().get(key)
    if row and row[:3] == seen:
        return row[3]
    out = net.sha256(p)
    # a file written this very moment can change again under the same time
    if time.time_ns() - st.st_mtime_ns > 2_000_000_000:
        with _digests_lock:
            _digest_rows()[key] = [*seen, out]
            _digests["new"] = True
    return out


def _save_digests() -> None:
    with _digests_lock:
        if not _digests.get("new"):
            return
        try:
            _digests["file"].parent.mkdir(parents=True, exist_ok=True)
            installer._write_atomic(_digests["file"], json.dumps(_digests["rows"]))
            _digests["new"] = False
        except OSError as e:
            log.write(f"the runtimes' hashes could not be saved: {e}", "warn")


# ---------------------------------------------------------------- finding

def _manifest_files(g, extra_dirs) -> set[str]:
    """Every path a DLSS 5 install recorded as written, as comparable keys."""
    folder = Path(g.folder)
    roots = {Path(g.install_dir), folder} | set(extra_dirs)
    try:
        for d in prefs.installs():
            dp = Path(d)
            if dp == folder or folder in dp.parents:
                roots.add(dp)
    except Exception:
        pass
    out: set[str] = set()
    for r in roots:
        for name in (installer.MANIFEST,) + tuple(installer.LEGACY_MANIFESTS):
            m = r / name
            try:
                if not m.is_file():
                    continue
                data = json.loads(m.read_text(encoding="utf8", errors="replace"))
            except (OSError, ValueError):
                continue
            files = (data.get("files") or data.get("dosyalar") or []) if isinstance(data, dict) else []
            for f in files if isinstance(files, list) else []:
                if isinstance(f, str) and f.lower().endswith(tuple(FAMILY_OF)):
                    out.add(_key(r / f))
    return out


def _walk_hits(g, folder: Path) -> list[str]:
    """Every maintained runtime under the folder, from one bounded walk.

    Detection's own walk cannot answer this: it looks for NVIDIA's names only
    and stops at six matches, and a game with each vendor's runtime in its own
    plugin folder has more than six. The install folder's own files are added
    by the caller.
    """
    return dlss.walked(folder, names=tuple(FAMILY_OF), limit=0)


def _candidates(g, fresh: bool) -> list[Path]:
    folder = Path(g.folder)
    if fresh:
        dlss.forget_walk(folder)
    found: list[Path] = []
    try:
        # The same bounded, remembered walk detection uses (scan budgets),
        # asked only for the three runtimes this page is about.
        for h in _walk_hits(g, folder):
            found.append(folder / h)
        for home in _MOD_HOMES:
            for root, _dirs, files in foldertree.Walk(folder / home, depth=4, seconds=1.5, folders=500):
                found += [Path(root) / f for f in files if f.lower() in FAMILY_OF]
    except Exception:
        log.exception(f"looking for DLSS files in {folder}")
    for base in {Path(g.install_dir), folder}:
        for n in FAMILY_OF:
            if (base / n).is_file():
                found.append(base / n)
    # A file this module updated is looked at even when the walk ran out of
    # budget before reaching it: the record knows where it is.
    for r in load_record(g):
        p = folder / r["path"]
        if p.is_file():
            found.append(p)
    seen, out = set(), []
    for p in found:
        k = _key(p)
        if k not in seen and p.name.lower() in FAMILY_OF:
            seen.add(k)
            out.append(p)
    return out


def _origin(g, p: Path, rel: str, lists: dict[Path, bytes]) -> str:
    """Whose this runtime is, when it is not the game's own (invariant 10)."""
    if _outside(g, p):
        return OUTSIDE
    parts = tuple(part.lower() for part in Path(rel).parts)
    if parts[:2] == _REDMOD or _STORAGE in parts:
        return TOOL
    if "/".join(parts).startswith(tuple(home.lower() + "/" for home in _MOD_HOMES)):
        return MOD
    top = Path(g.folder) if Path(g.folder) in p.parents else Path(g.install_dir)
    for d in p.parents:
        for name in foldertree.listing(d)[1]:
            low = name.lower()
            if low == _VORTEX_MARK:
                return MOD
            if low.startswith(_VORTEX_LIST) and low.endswith(".json"):
                # searched as text: the list of a big mod setup is megabytes
                if d / name not in lists:
                    try:
                        small = (d / name).stat().st_size <= _VORTEX_MAX
                        lists[d / name] = (d / name).read_bytes().lower() if small else b""
                    except OSError:
                        lists[d / name] = b""
                if json.dumps(os.path.relpath(p, d), ensure_ascii=False).encode("utf8").lower() in lists[d / name]:
                    return MOD
        if d == top:
            break
    return ""


def scan(g, fresh: bool = False) -> list[Entry]:
    """The DLSS runtimes this game loads, with what each one is. Read-only.

    64-bit games only, and 64-bit files only. Not listed: anything under our
    host64 helper, and any runtime a DLSS 5 install wrote where the game had
    none (it is in the install's record with no backup beside it). Listed as
    MISSING: a runtime this module replaced that is gone while the game's own
    is still beside where it was. Copies that mods and tools brought are
    listed with their `origin`.
    """
    if getattr(g, "bitness", None) != 64 or not getattr(g, "folder", None):
        return []
    with foldertree.shared():
        out = _scan(g, fresh)
    _save_digests()
    return out


def _scan(g, fresh: bool) -> list[Entry]:
    folder = Path(g.folder)
    cands = _candidates(g, fresh)
    rows = load_record(g)
    written = _manifest_files(g, {p.parent for p in cands}) if cands else set()
    out: list[Entry] = []
    lists: dict[Path, bytes] = {}
    for p in cands:
        rel = _rel(folder, p)
        if any(part.lower() == installer.HOST_DIR for part in Path(rel).parts):
            continue
        if not _is_x64(p):
            continue
        ibak = _install_backup(p)
        if ibak is None and _key(p) in written:
            continue                      # our own file, never the game's
        e = Entry(path=p, rel=rel, family=FAMILY_OF[p.name.lower()], version=pe.file_version(p),
                  origin=_origin(g, p, rel, lists))
        r = _find(rows, rel)
        bak = _ours(p)
        has_bak = bak.is_file()
        if ibak is not None:
            # the DLSS 5 install's layer is on top - even when it wrote the
            # very build this module wrote before it
            e.state = INSTALL
            if has_bak:
                e.backup = bak
                e.original = r["original"] if r is not None else pe.file_version(bak)
        elif r is not None and _matches(p, e.version, r, _digest):
            e.state = UPDATED
            e.original, e.label = r["original"], r["label"]
            e.backup = bak if has_bak else None
        elif has_bak and not _same_build(p, bak, _digest):
            # Our copy of the game's own, beside a runtime that is not what the
            # record says was written: the record is gone, or something changed
            # the file since. Restorable; restore sets the file there aside.
            e.state = UPDATED
            e.backup = bak
            e.original = pe.file_version(bak)
        # else the game's own - also a backup of the very same build, which is
        # what a crash between the backup and the swap leaves
        out.append(e)
    for r in rows:
        p = folder / r["path"]
        if not p.exists() and _ours(p).is_file():
            out.append(Entry(path=p, rel=r["path"], family=r["family"], version="", state=MISSING,
                             original=r["original"], label=r["label"], backup=_ours(p)))
    out.sort(key=lambda e: (ORDER[e.family], e.rel.lower()))
    return out


# ---------------------------------------------------------------- newest

_NEWEST: dict[str, dict] = {}


def newest(catalog: dict | None = None, refresh: bool = False) -> dict[str, dict]:
    """{family: catalog entry + "version"} - NVIDIA's own newest per family.

    Network, so called from a worker. Remembered for the run once it has an
    answer; an empty one is asked again next time. `refresh` asks again
    anyway - the page's "check again", where a window left open for days
    would otherwise never see a build NVIDIA published meanwhile.
    """
    global _NEWEST
    remember = catalog is None
    patient = False
    if catalog is None and not refresh:
        # the first answer of a run asks the publishers, without spending API
        # requests on what was read a few hours ago; "check again" always asks
        refresh = patient = runtimecatalog.live_first()
    if refresh and catalog is None:
        # The installer's build list holds a copy of these rows for the run;
        # left alone, an install after "check again" would still take the
        # build from before it. What we had here stays until a new answer
        # replaces it, so an update right after a failed check has a build.
        sources._CATALOG_CACHE = None
    if catalog is None:
        if _NEWEST and not refresh:
            return dict(_NEWEST)
        try:
            catalog = runtimecatalog.catalog(refresh=refresh, patient=patient)
        except Exception as e:
            log.write(f"reading runtime builds failed: {e}", "warn")
            catalog = {}
    out: dict[str, dict] = {}
    for fam in FILE_OF:
        entries = [x for x in (catalog or {}).get(fam) or [] if isinstance(x, dict) and x.get("url")]
        if not entries:
            continue
        # newest version wins; on a tie the publisher's own file beats a community mirror's
        best = max(entries, key=lambda x: (_ver(str(x.get("version") or _number(str(x.get("label", ""))))),
                                           "mirror" not in str(x.get("source", ""))))
        out[fam] = dict(best, version=str(best.get("version") or _number(str(best.get("label", "")))))
    if remember and out:
        _NEWEST = out
    return out


def builds(catalog: dict | None = None) -> list[str]:
    """The versions NVIDIA's own SDKs offer for a game's DLSS files, newest
    first: what `update(build=)` takes. AMD's files come as a loader and
    effects with numbers of their own, so those only move together."""
    rows = (catalog if catalog is not None else runtimecatalog.catalog()).get("dlss") or []
    found = {str(x.get("version") or _number(str(x.get("label", "")))) for x in rows
             if isinstance(x, dict) and x.get("url") and "mirror" not in str(x.get("label", ""))}
    return sorted(found - {""}, key=_ver, reverse=True)


def missing_dependency(e: Entry, entries: list, new: dict | None) -> list[str]:
    """Files `new` needs beside `e` that the game does not have.

    AMD's split upscaler and frame generation only work with the loader of their SDK in
    the same folder, and a loader the game lacks cannot be supplied by renaming another
    DLL, so such a line can never be updated and must not count as "behind".
    """
    # a record saved before builds carried `requires` still knows the split AMD families
    needs = (new or {}).get("requires")
    if needs is None:
        needs = {FILE_OF["fsr_loader"]: ""} if e.family in ("fsr4", "fsr4_fg") else {}
    return [name for name in needs
            if not any(x.path.parent == e.path.parent and x.path.name.lower() == name.lower()
                       and x.state != MISSING for x in entries)]


def outdated(e: Entry, new: dict | None, copies: bool = False) -> bool:
    """Is there a newer build than the one on disk? Never for an install's
    swap, and for a mod's or a tool's copy only with `copies`."""
    if not new or e.state in (INSTALL, MISSING) or not e.version:
        return False
    if e.origin and not (copies and e.origin != OUTSIDE):
        return False
    if e.label and e.label == new.get("label"):
        # NVIDIA versions each runtime on its own: a file written from this
        # build is current even when its stamp reads lower than the SDK tag.
        return False
    return _ver(e.version) < _ver(new.get("version", ""))


# ---------------------------------------------------------------- guards

def running(g, all_procs=None) -> str:
    """The name of a process running out of the game's folder, or "".

    `all_procs` is one process snapshot shared by a scan of many games:
    taking a fresh one per game reads every process's image path each time.
    """
    try:
        ps = watch.from_folder(Path(g.folder), all_procs)
        if not ps and Path(g.install_dir) != Path(g.folder):
            ps = watch.from_folder(Path(g.install_dir), all_procs)
    except Exception:
        return ""
    return ps[0].name if ps else ""


def _hold_key(g) -> str:
    return os.path.normcase(str(getattr(g, "folder", "") or ""))


def holds() -> set[str]:
    """Every game marked "keep its own", for a page that asks about all."""
    try:
        return {os.path.normcase(str(x)) for x in (prefs.get("dlss_hold") or []) if isinstance(x, str)}
    except Exception:
        return set()


def held(g, among: set[str] | None = None) -> bool:
    """Did the person mark this game "keep its own"? Then "update all" leaves
    it out, and updating it by hand asks first - whatever detection says. The
    answer to #856: Black Ops 7 was updated by "update all", and the only
    protection was a name the tool did not know."""
    try:
        return _hold_key(g) in (holds() if among is None else among)
    except Exception:
        return False


def set_held(g, on: bool) -> None:
    key = _hold_key(g)
    if not key:
        return
    with prefs.mutation_lock():
        cur = prefs.get("dlss_hold")
        cur = [x for x in (cur if isinstance(cur, list) else [])
               if isinstance(x, str) and os.path.normcase(x) != key]
        if on:
            cur.append(str(g.folder))
        prefs.set_("dlss_hold", cur)


def anticheat_name(g) -> str:
    return anticheat_info(g)[0]


def anticheat_info(g) -> tuple[str, str]:
    """(the anti-cheat's name, "found: <files>") or ("", "").

    The files go into the page's question too: every other anti-cheat
    warning names what it rests on, so the person can check it is real. A
    folder that could not be read is UNREAD and the reason: not a clean one."""
    try:
        f = anticheat.of_game(g)
    except Exception as e:
        log.exception(f"looking for an anti-cheat in {getattr(g, 'folder', '')}")
        return UNREAD, f"could not be read: {type(e).__name__}"
    if f.present:
        return f.summary, f.found
    return (UNREAD, f"could not be read: {f.unknown}") if f.unknown else ("", "")


# Steam's categories for games that are played with others, and the games of
# that kind with a single-player part or none of the categories.
_TOGETHER = {1, 36, 38, 49}         # multi-player, online PvP, online co-op, PvP
_ONLINE_IDS = {*steaminfo.ONLINE_IDS, 1237970}                  # and Titanfall 2


def online_info(g) -> tuple[str, bool]:
    """("VAC", "MMO", "online PvP", "online" or "" - and: leave it out of
    "update all"?). Worker only, it reads Steam's files.

    A note, not an anti-cheat: nothing is refused for it. "Update all" leaves
    out what is only ever played online; a game with a single-player part
    and PvP beside it gets the note and takes part."""
    try:
        app = games.steam_app(g)
    except Exception:
        log.exception(f"reading what Steam says about {getattr(g, 'name', '')}")
        app = None
    if app is None:
        return "", False
    cats = app.categories
    out = bool(app.appid in _ONLINE_IDS or cats & {steaminfo.VAC, steaminfo.MMO}
               or (steaminfo.SINGLE_PLAYER not in cats and cats & _TOGETHER))
    return app.online or ("online" if out else ""), out


def _probe_write(folder: Path) -> str:
    """"" when a file can be created here, else where Windows refused."""
    try:
        with tempfile.NamedTemporaryFile(prefix=".dlss5-dlss-write-test-", dir=folder):
            pass
        return ""
    except OSError as e:
        why = e.strerror or type(e).__name__
        hint = games_hint(folder)
        return f"Windows refused to write into {folder} ({why}).{hint}"


def games_hint(folder: Path) -> str:
    if games.is_locked_store_path(folder):
        return " " + games.XBOX_HINT
    return (" Close the game and its launcher; if it is still refused, the folder needs "
            "administrator rights.")


def _closed(g, rep: Report) -> bool:
    name = running(g)
    if name:
        rep.refused = R_RUNNING
        rep.error = f"{name} is running from this game's folder. Close it first."
    return not name


def _whole(g, rep: Report) -> bool:
    """A DLSS 5 install that was cut off goes back to what it was before
    first. Until then the file and the backups of both sides do not say which
    is the game's own, and what is moved here is written over there."""
    said = installer.finish_cut_off(g)
    if said.startswith(installer.PUT_BACK_STUCK):
        rep.error = said
        return False
    if said:
        rep.notes.append(said)
        foldertree.forget(Path(g.folder))
    return True


def _guards(g, allow_anticheat: bool, rep: Report) -> bool:
    if getattr(g, "bitness", None) != 64:
        rep.refused = R_32BIT
        rep.error = "The available publisher runtime builds are 64-bit. This game's 32-bit DLLs are preserved."
        return False
    name = running(g)
    if name:
        rep.refused = R_RUNNING
        rep.error = (f"{name} is running from this game's folder. Close it first - Windows does not let "
                     f"anything replace a file a running program has open.")
        return False
    # a scan on another thread may hold this folder as it was a minute ago
    for folder in {Path(g.folder), Path(g.install_dir)}:
        foldertree.forget(folder)
    ac = anticheat_name(g)
    if ac and not allow_anticheat:
        rep.refused = R_ANTICHEAT
        what = (f"{ac} is installed with this game." if ac != UNREAD
                else "This game's folder could not be read to look for an anti-cheat.")
        rep.error = (f"{what} An anti-cheat can treat a changed DLSS file as "
                     f"tampering; for anything played online, keep the game's own.")
        return False
    return True


# ---------------------------------------------------------------- acting

def _noted(kind: str, words: str = ""):
    """What was done to the game's files goes into the history."""
    def wrap(function):
        @functools.wraps(function)
        def run(g, *args, **kwargs):
            rep = function(g, *args, **kwargs)
            if rep.done:
                n = len(rep.done)
                said = words or (rep.done[0] if n == 1 else f"DLSS files updated: {n}")
                ledger.note(kind, getattr(g, "name", ""), said, g.exe or g.folder)
            return rep
        return run
    return wrap


def settle(g) -> list[str]:
    """Drop record entries whose file is no longer what was written (invariant 5).

    Never deletes a backup: it cannot tell a launcher putting the game's own
    back from another tool writing a newer build, and only the first leaves a
    copy of the game's file anywhere. Writes only when there is a record, so
    for a game this module never touched it is a read.
    """
    rows = load_record(g)
    if not rows:
        return []
    folder = Path(g.folder)
    keep, said = [], []
    for r in rows:
        p = folder / r["path"]
        name = p.name
        bak = _ours(p)
        if not p.exists():
            if bak.is_file():
                keep.append(r)            # restore puts the game's own back (invariant 6)
            else:
                said.append(f"{name} is no longer at {r['path']}")
            continue
        if _in_use(p):
            keep.append(r)                # what it is now cannot be told
            continue
        v = pe.file_version(p)
        if _matches(p, v, r) or _install_backup(p) is not None:
            keep.append(r)
            continue
        if bak.is_file():
            old = pe.file_version(bak) or r["original"]
            own = _is(p, r["original_sha256"])
            if own or _same_build(p, bak):
                # The launcher put exactly the game's own back: the backup is a
                # second copy of the file on disk, and only then is it removed.
                # One that got damaged is none, and is set aside.
                try:
                    if _identical(p, bak):
                        installer._unlink(bak)
                    elif own and _damaged(bak, r):
                        _set_aside(bak, DISPLACED_SUFFIX, runtime=p)
                except OSError:
                    pass
                said.append(f"{name}: the game's own {v} is back (a launcher verified its files)")
            else:
                # Anything else - a newer build from the game, or another tool
                # that may put our build back later - keeps the game's own
                # where scan and restore find it, and keeps the entry: a later
                # settle still sees the launcher's exact copy, and our build
                # coming back still reads as ours.
                keep.append(r)
                if _game_updated(g, r):
                    continue          # restore and update both know what to do with it
                said.append(f"{name}: changed to {v or 'another build'} since the update; "
                            f"restore original still puts the game's own {old} back")
        elif not _is(p, r["original_sha256"]):      # else an update that ended before it did anything
            said.append(f"{name}: changed to {v or 'another build'} by something else - left as it is")
    if len(keep) != len(rows):
        try:
            _save_record(g, keep)
        except OSError as e:
            said.append(f"the record could not be written ({e})")
    for s_ in said:
        log.write(f"dlss update, {getattr(g, 'name', folder)}: {s_}")
    return said


def _backed_up(g, rows: list[dict]) -> list[Path]:
    """The runtimes with a record or a backup of ours."""
    folder = Path(g.folder)
    paths: dict[str, Path] = {}
    for r in rows:
        paths.setdefault(_key(folder / r["path"]), folder / r["path"])
    for p in _candidates(g, False):
        if _ours(p).is_file():
            paths.setdefault(_key(p), p)
    return list(paths.values())


def redundant_backups(g) -> dict[Path, int]:
    """{backup: size} for the backups that are a second copy of the file in
    the game: a launcher put the game's own back, or an update stopped half
    way. Only looks, with scan()'s hashes; free_redundant_backups() removes
    them and compares the files again.

    One under a DLSS 5 install is not listed: what lies on top of it may be
    the only other copy, and goes when that is uninstalled."""
    out: dict[Path, int] = {}
    for p in _backed_up(g, load_record(g)):
        bak = _ours(p)
        size = _size(bak)
        try:
            if size > 0 and _size(p) == size and _install_backup(p) is None and _digest(p) == _digest(bak):
                out[bak] = size
        except OSError:
            continue
    _save_digests()
    return out


@gamelock.exclusive
def free_redundant_backups(g) -> Report:
    """Delete the backups redundant_backups() names, each one only after the
    two files were compared byte for byte right before."""
    rep = Report()
    if not (_closed(g, rep) and _whole(g, rep)):
        return rep
    rows = load_record(g)
    for p in _backed_up(g, rows):
        bak = _ours(p)
        size = _size(bak)
        if size <= 0 or _size(p) != size or _install_backup(p) is not None:
            continue
        rel = _rel(Path(g.folder), p)
        try:
            if not _identical(p, bak):
                continue
            installer._unlink(bak)
        except OSError as ex:
            rep.notes.append(f"the second copy of {rel} could not be removed ({ex.strerror or ex})")
            continue
        rep.done.append(f"{LABEL[FAMILY_OF[p.name.lower()]]}: the second copy of {rel} is gone, {net.human(size)}")
        rep.freed += size
        r = _find(rows, rel)
        if r is not None:
            rows.remove(r)
            try:
                _save_record(g, rows)
            except OSError as ex:
                rep.notes.append(f"the record could not be written ({ex})")
    for line in rep.done + rep.notes:
        log.write(f"dlss backups, {getattr(g, 'name', '')}: {line}")
    return rep


def _sweep(g, paths) -> None:
    """Delete the staged copies a stopped update or restore left. Under the
    game's lock nobody is writing one now."""
    folder = Path(g.folder)
    installer.sweep_staged({folder, *(p.parent for p in paths)}, folder)


def _copy_whole(src: Path, dst: Path) -> None:
    # Unique staging names cannot overwrite an old file or follow a planted .part link.
    installer._atomic_copy(src, dst)


def _keep_record(g, rows: list[dict]) -> None:
    try:
        _save_record(g, rows)
    except OSError as ex:
        # The backup beside the file still makes it restorable (scan adopts it).
        log.write(f"dlss update record not written: {ex}", "warn")


def _replace_one(g, e: Entry, build: dict, progress) -> str:
    folder = e.path.parent
    if _outside(g, e.path):
        raise _Stop(f"{e.rel} is {ORIGIN[OUTSIDE]}. Nothing was changed.")
    want = int(build.get("size") or 0)
    need = (want or _size(e.path)) + (0 if _ours(e.path).is_file() else _size(e.path))
    why = _no_room(folder, need)
    if why:
        raise _Stop(f"{why} Nothing was changed.", R_SPACE)
    why = _probe_write(folder)
    if why:
        raise _Stop(why, R_READONLY)
    before = net.sha256(e.path)
    try:
        got = runtimecatalog.resolve(build, e.family, progress=progress)
    except Exception as ex:
        if net.is_disk_full(ex):
            raise _Stop(f"{_full(net.CACHE, want)} Nothing was changed.", R_SPACE) from ex
        # net words its errors for the installer, as whole sentences
        why = (str(ex).splitlines() or [type(ex).__name__])[0].rstrip(". ").replace("install again", "try again")
        raise _Stop(f"{e.name} could not be downloaded: {why}. Nothing was changed.", R_OFFLINE) from ex
    ok, why = installer._is_win64_dll(Path(got), least=4096)
    if ok and want and _size(Path(got)) != want:
        ok, why = False, f"the download is {_size(Path(got))} bytes where {want} were published"
    if not ok:
        try:
            Path(got).unlink()
        except OSError:
            pass
        raise _Stop(f"{e.name}: {why}. Nothing was changed.")
    # Invariant 8: re-read it now. The download takes a while, and a launcher
    # or an install may have written this very file in the meantime.
    now = pe.file_version(e.path) if e.path.is_file() else ""
    if (not e.path.is_file() or _ver(now) != _ver(e.version)
            or net.sha256(e.path) != before or _install_backup(e.path) is not None):
        raise _Stop(f"{e.name} changed while the update was downloading ({e.version or '?'} -> "
                    f"{now or 'gone'}). Nothing was changed; check again.")
    rows, earlier = load_record(g), load_record(g)
    r = _find(rows, e.rel)
    bak = _ours(e.path)
    made, aside = False, None
    mine = r is not None and _matches(e.path, e.version, r)
    new = dict(written=pe.file_version(Path(got)) or _number(build["label"]), size=_size(Path(got)),
               label=build["label"], at=round(time.time()), sha256=net.sha256(Path(got)), **_stamp(g))
    try:
        broken = _damaged(bak, r) if bak.is_file() else ""
    except OSError as ex:
        raise _Stop(f"the backup {bak} could not be read ({ex.strerror or ex}). Nothing was changed.",
                    R_READONLY) from ex
    if broken and not mine:
        if not (r or {}).get("sha256"):
            raise _Stop(f"the backup beside {e.path} is damaged: {broken}. Whether the file there is the game's own "
                        f"cannot be told. Verify the game's files in its launcher, then delete {bak.name}. "
                        f"Nothing was changed.")
        # the file on disk is not the build written here, so something put
        # the game's own back: that is the original, and is backed up below
        try:
            _set_aside(bak, DISPLACED_SUFFIX, runtime=e.path)
        except OSError as ex:
            raise _Stop(f"Windows refused to move {bak} aside ({ex.strerror or ex}). Nothing was changed.",
                        R_READONLY) from ex
    if mine and bak.is_file():
        # our own build, the game's own beside it: that backup stands
        if not broken and not r["original_sha256"]:
            r["original_sha256"] = net.sha256(bak)
    elif mine:
        # Our own build with the game's copy gone (deleted by hand, cleaned
        # by a tool). A "backup" made now would be OUR build filed as the
        # game's own: restore would later put it over a genuine file a
        # launcher verified, and the page would label it the game's. The
        # record keeps the game's own version; the page says its backup is
        # gone, as it did before this update. Version and size alone do not
        # prove it (a record naming the game's own build is not trusted,
        # invariant 7): the bytes must be the ones this module wrote.
        log.write(f"dlss update: the backup of the game's own {e.name} is gone; "
                  f"{e.version} there is the build this tool wrote, so it is not backed up", "warn")
    elif not bak.is_file():
        # Invariant 2/7: no copy of what is there yet, and it is not the
        # build the record says was written - so it is the game's. The record
        # goes first: beside a backup nobody wrote down, a file the game's
        # next update brings could not be told from one of ours.
        if r is None:
            r = {"path": e.rel, "family": e.family}
            rows.append(r)
        r.update(original=e.version, original_sha256=before, **new)
        _keep_record(g, rows)
        try:
            _copy_whole(e.path, bak)
        except OSError as ex:
            _keep_record(g, earlier)
            if net.is_disk_full(ex):
                raise _Stop(f"{_full(folder, need)} Nothing was changed.", R_SPACE) from ex
            raise _Stop(f"the game's own {e.name} could not be backed up ({ex}); nothing was changed.",
                        R_READONLY) from ex
        made = True
    else:
        # A backup of the game's own is there, and the file is not a build
        # this module wrote (the record is gone, or the file changed since).
        if r is not None and _game_updated(g, r) and not _same_build(e.path, bak):
            # the game's own update brought it: now this one is the original
            try:
                older = _set_aside(bak, DISPLACED_SUFFIX, runtime=e.path)
                _copy_whole(e.path, bak)
            except OSError as ex:
                raise _Stop(f"the game's own {e.name} could not be backed up ({ex}); nothing was changed.",
                            R_READONLY) from ex
            made = True
            log.write(f"dlss update: {older.name} is the {e.name} this game had before it was updated")
        elif not _same_build(e.path, bak):
            try:
                aside = _set_aside(e.path, DISPLACED_SUFFIX)
            except OSError as ex:
                raise _Stop(f"Windows refused to move {e.path} aside ({ex.strerror or ex}). Nothing was changed.",
                            R_READONLY) from ex
        if r is None:
            r = {"path": e.rel, "family": e.family}
            rows.append(r)
        r.update(original=pe.file_version(bak), original_sha256=net.sha256(bak))
    was = e.version
    r.update(new)
    # Both sides of the swap are on the record before it: stopped in between,
    # the next look tells by the bytes which one is there.
    _keep_record(g, rows if not mine else [dict(x, over=before) if x is r else x for x in rows])
    try:
        _copy_whole(Path(got), e.path)
    except OSError as ex:
        _keep_record(g, earlier)
        if aside is not None:
            try:
                os.replace(aside, e.path)
            except OSError:
                pass
        if made:
            try:
                bak.unlink()             # the game's own is still in place
            except OSError:
                pass
        if net.is_disk_full(ex):
            raise _Stop(f"{_full(folder, need)} Nothing was changed.", R_SPACE) from ex
        raise _Stop(f"Windows refused to replace {e.path} ({ex.strerror or ex}). Nothing was changed. "
                    f"Close the game and its launcher; a read-only file needs its attribute cleared.",
                    R_READONLY) from ex
    if mine:
        _keep_record(g, rows)
    line = f"{LABEL[e.family]}  {was or '?'} -> {r['written']}"
    return line + (f" (the file that was there is kept as {aside.name})" if aside is not None else "")


@gamelock.exclusive
@_noted("files")
def update(g, families=None, build: str | None = None, allow_anticheat: bool = False,
           progress=None, catalog: dict | None = None, copies: bool = False) -> Report:
    """Replace the game's DLSS runtimes with NVIDIA's newest (or `build`, a
    version, label or tag; an older one also marks the game "keep its own",
    or the next "update all" would take it out again).

    `families` limits it ("dlss", "dlssg", "dlssd"); None is every outdated
    one. `progress(done, total)` follows the download. `copies` takes those
    that mods and tools brought as well.
    """
    rep = Report()
    if not _guards(g, allow_anticheat, rep) or not _whole(g, rep):
        return rep
    rep.notes += settle(g)
    entries = [e for e in scan(g) if families is None or e.family in families]
    _sweep(g, [e.path for e in entries])
    # not in the scan, which takes what it cannot read for another program's
    shut = sorted({p.name for p in _candidates(g, False) if _in_use(p)
                   and (families is None or FAMILY_OF[p.name.lower()] in families)})
    unread = (f"{', '.join(shut)}: open in another program, so it could not be read. Close it, then try again."
              if shut else "")
    if not entries and unread:
        rep.error = unread
        return rep
    if not entries:
        rep.refused = R_NOTHING
        rep.error = "No supported 64-bit NVIDIA, AMD or Intel runtime was found to update."
        return rep
    news = newest(catalog)
    if not news:
        rep.refused = R_OFFLINE
        rep.error = ("The publishers' runtime build lists could not be read. "
                     "Check the connection and try again.")
        return rep
    older = False
    for e in entries:
        if e.state == INSTALL:
            rep.skipped.append(f"{LABEL[e.family]}: set by the DLSS 5 install - change it in the game's settings")
            continue
        if e.state == MISSING:
            rep.skipped.append(f"{LABEL[e.family]}: the file is gone - restore original puts the game's own back")
            continue
        if e.origin and not (copies and e.origin != OUTSIDE):
            line = f"{LABEL[e.family]}: {ORIGIN[e.origin]} - left as it is"
            if line not in rep.skipped:
                rep.skipped.append(line)
            continue
        new = news.get(e.family)
        if new is None:
            rep.skipped.append(f"{LABEL[e.family]}: no verified compatible publisher build is available")
            continue
        if build:
            pool = (catalog if catalog is not None else runtimecatalog.catalog()).get(e.family) or []
            wanted = next((x for x in pool if build in (x.get("label"), x.get("tag"), x.get("version"))), None)
            if wanted is None:
                rep.skipped.append(f"{LABEL[e.family]}: no build {build}")
                continue
            newer = new
            new = dict(wanted, version=_number(wanted["label"]))
            if e.version and _ver(e.version) == _ver(new["version"]):
                rep.skipped.append(f"{LABEL[e.family]}: {e.version} is current")
                continue
            older = older or _ver(new["version"]) < _ver(newer["version"])
        elif not e.version:
            # No stamp read means "unknown", never "current": the line is left
            # alone, and it says why instead of claiming an empty version is new.
            rep.skipped.append(f"{LABEL[e.family]}: no version could be read from the file - left unchanged")
            continue
        elif not outdated(e, new, copies):
            rep.skipped.append(f"{LABEL[e.family]}: {e.version} is current")
            continue
        # Split AMD runtimes need the publisher's matching loader. A missing
        # integration cannot be supplied by renaming another API's DLL.
        missing = []
        for filename, minimum in (new.get("requires") or {}).items():
            dependency = e.path.parent / filename
            if not dependency.is_file() or _ver(pe.file_version(dependency)) < _ver(minimum):
                missing.append(f"{filename} {minimum}+")
        if missing:
            rep.skipped.append(f"{LABEL[e.family]}: needs " + ", ".join(missing))
            continue
        try:
            rep.done.append(_replace_one(g, e, new, progress))
        except _Stop as ex:
            # after a runtime that did go through, "nothing was changed" is untrue
            rep.error = _NOTHING.sub(".", str(ex)) if rep.done else str(ex)
            if ex.kind in (R_READONLY, R_SPACE) and not rep.done:
                rep.refused = ex.kind
            break
    rep.error = rep.error or unread
    if rep.done and older:
        set_held(g, True)
    if rep.done:
        why, out = online_info(g)
        if out:
            rep.notes.append(f"this game is played online ({why}): if it complains about a changed file, "
                             f"restore original puts its own back")
    for line in rep.done:
        log.write(f"dlss update, {getattr(g, 'name', '')}: {line}")
    if rep.error:
        log.write(f"dlss update, {getattr(g, 'name', '')}: {rep.error}", "warn")
    return rep


@gamelock.exclusive
@_noted("undo", "The game's own DLSS files are back")
def restore(g, families=None) -> Report:
    """Put the game's own runtimes back and drop the record.

    Driven by the record and the backups on disk, not by scan(): a runtime
    that is gone, unreadable or no longer 64-bit still has its original put
    back.
    """
    rep = Report()
    known = _backed_up(g, load_record(g))
    if known:
        if installer.is_cut_off(g) and not (_closed(g, rep) and _whole(g, rep)):
            return rep
        _sweep(g, known)
    rep.notes += settle(g)
    rows = load_record(g)
    folder = Path(g.folder)
    targets = sorted((p for p in _backed_up(g, rows) if p.name.lower() in FAMILY_OF
                      and (families is None or FAMILY_OF[p.name.lower()] in families)),
                     key=lambda p: (ORDER[FAMILY_OF[p.name.lower()]], str(p).lower()))
    if not targets or not _closed(g, rep):
        return rep
    stay: list[str] = []            # why a backup was not put back
    for p in targets:
        rel = _rel(folder, p)
        r = _find(rows, rel)
        fam = FAMILY_OF[p.name.lower()]
        label = LABEL[fam]
        bak = _ours(p)
        ibak = _install_backup(p)
        drop = True
        try:
            broken = _damaged(bak, r) if bak.is_file() else ""
        except OSError as ex:
            stay.append(f"{label}: the backup {bak.name} could not be read ({ex.strerror or ex}), so it was not put "
                        f"back. Close the program that has it open, then try again.")
            continue
        if broken:
            # never written over a runtime, never deleted (invariant 1)
            was = pe.file_version(p) if p.exists() else ""
            if ibak is None and was and r is not None and r["sha256"] and not _matches(p, was, r):
                # not the build written here: something else put it there
                # since, most likely the launcher that was sent for
                try:
                    kept = _set_aside(bak, DISPLACED_SUFFIX, runtime=p).name
                except OSError:
                    kept = bak.name
                rep.notes.append(f"{label}: the {was} that is there stays. The backup is damaged ({broken}) and "
                                 f"is kept as {kept}")
            else:
                drop = False
                stay.append(f"{label}: the backup {bak.name} is damaged ({broken}), so it was not put back. "
                            f"Verify the game's files in its launcher to get the original.")
        elif ibak is not None:
            if bak.is_file() and r is not None and _matches(ibak, pe.file_version(ibak), r):
                # Invariant 4: the install's backup is the build we wrote; hand
                # it the game's own, so the install's uninstall restores that.
                # Its record has the backup's hash and would refuse another file.
                manifest = Path(g.install_dir) / installer.MANIFEST
                try:
                    before = manifest.read_text(encoding="utf8") if manifest.is_file() else ""
                    handed = installer.hand_over_backup(Path(g.install_dir), ibak, net.sha256(bak))
                    try:
                        os.replace(bak, ibak)
                    except OSError:
                        if handed:
                            installer._write_atomic(manifest, before)
                        raise
                except OSError as ex:
                    rep.error = f"Windows refused to move {bak} ({ex.strerror or ex}). Nothing was changed."
                    break
                rep.notes.append(f"{label}: DLSS 5 is installed over it - the game's own "
                                 f"{r['original'] or 'file'} comes back when DLSS 5 is uninstalled")
            elif bak.is_file():
                drop = False
                rep.notes.append(f"{label}: DLSS 5 was installed over a file that changed since the update - "
                                 f"uninstall DLSS 5 first, then restore original")
            else:
                rep.notes.append(f"{label}: set by the DLSS 5 install; nothing of ours is left under it")
        elif not bak.is_file():
            if p.exists():
                v = pe.file_version(p)
                rep.notes.append(f"{label}: the backup of the game's own {p.name} is gone - the {v or 'file there'} "
                                 f"stays. Verify the game's files in its launcher to get the original back.")
            else:
                rep.notes.append(f"{label}: {p.name} and its backup are both gone. Verify the game's files in "
                                 f"its launcher to get it back.")
        elif (p.exists() and r is not None and _game_updated(g, r) and not _same_build(p, bak)
              and not _matches(p, pe.file_version(p), r)):
            # the one that belongs to the game as it is now
            old = r["original"] or pe.file_version(bak) or "file"
            try:
                kept = _set_aside(bak, DISPLACED_SUFFIX, runtime=p)
            except OSError as ex:
                rep.error = f"Windows refused to move {bak} ({ex.strerror or ex}). Nothing was changed."
                break
            rep.kept += 1
            rep.notes.append(f"{label}: the game's own update brought the {pe.file_version(p) or 'file'} that is there, "
                             f"so it stays. The {old} from before is kept as {kept.name}")
        else:
            was = pe.file_version(p) if p.exists() else ""
            aside = None
            try:
                own = net.sha256(bak)
                if p.exists() and not (r is not None and _matches(p, was, r)) and not _same_build(p, bak):
                    aside = _set_aside(p, DISPLACED_SUFFIX)     # invariant 1: not ours, not deleted
                _copy_whole(bak, p)
            except OSError as ex:
                if aside is not None and not p.exists():
                    try:
                        os.replace(aside, p)
                    except OSError:
                        pass
                rep.error = (f"{_full(p.parent, _size(bak))} Nothing was changed." if net.is_disk_full(ex) else
                             f"Windows refused to replace {p} ({ex.strerror or ex}). Nothing was changed. "
                             f"Close the game and its launcher.")
                break
            if not _is(p, own):
                rep.error = f"{p} does not read back as the original that was written there. The backup stays."
                break
            try:
                installer._unlink(bak)
            except OSError:
                pass
            rep.done.append(f"{label}  {was or 'missing'} -> {pe.file_version(p) or '?'}")
            if aside is not None:
                rep.notes.append(f"{label}: the {was or 'file'} that was there is kept as {aside.name}")
            if _outside(g, p):
                rep.notes.append(f"{label}: {rel} is {ORIGIN[OUTSIDE]}; an update does not touch it any more")
        if drop and r is not None:
            rows.remove(r)
        try:
            _save_record(g, rows)
        except OSError as ex:
            rep.notes.append(f"the record could not be written ({ex})")
    # after one that did go back, "nothing was changed" is untrue
    rep.error = " ".join([_NOTHING.sub(".", rep.error) if rep.done else rep.error, *stay]).strip()
    for line in rep.done + rep.notes:
        log.write(f"dlss restore, {getattr(g, 'name', '')}: {line}")
    if rep.error:
        log.write(f"dlss restore, {getattr(g, 'name', '')}: {rep.error}", "warn")
    return rep


# ---------------------------------------------------------------- the page's cache

def cache_path() -> Path:
    # Read at call time: tests point prefs.FILE at a temporary folder.
    return prefs.FILE.parent / CACHE_NAME


def load_cache() -> dict:
    try:
        data = json.loads(cache_path().read_text(encoding="utf8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or not isinstance(data.get("games"), dict):
        return {}
    return data


def save_cache(data: dict) -> None:
    try:
        p = cache_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        installer._write_atomic(p, json.dumps(data, indent=1))
    except OSError as e:
        log.write(f"the dlss scan could not be saved: {e}", "warn")
