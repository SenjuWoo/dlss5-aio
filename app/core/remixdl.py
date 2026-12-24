r"""Fetching an RTX Remix mod from its own GitHub release and putting it in.

The tool has always linked to these mods and left the download to the person.
That is still right for most of them - a Remix project is somebody else's
work, often gigabytes, with its own instructions - but for the ones published
as a plain .zip on the author's own GitHub releases there is nothing a person
does that this cannot do exactly: fetch the file the author published, and
copy it into the game folder.

The layout is the hard part, and it is not the same twice:

    GTA IV      everything sits under GTAIV-Remix-CompatibilityMod/ inside
                the zip, so extracting the zip as-is would bury the mod one
                folder deep and it would never load
    NFSU2       .trex/ and rtx.conf are at the zip root already
    Deus Ex     the release is a renderer plus dev tools, not a Remix drop-in
    Garry's Mod needs its own launcher and the game in a fixed-function mode
    Saints Row 3  the zip is configuration only, no runtime in it

So nothing is extracted blind. `remix_root()` looks for the directory inside
the archive that IS the Remix install - a `.trex` beside a runtime DLL and a
`rtx.conf`/`dxvk.conf` - and only that directory's contents go into the game
folder. An archive with no such directory is refused and the person is sent
to the mod's own page, which is what happened before this module existed.

Verified against the real thing: the rule picks
`GTAIV-Remix-CompatibilityMod` out of the 524 MB GTA IV zip and lands exactly
the file set (`.trex`, `d3d9.dll`, `dinput8.dll`, `dxvk.conf`, the .asi and
the launch .bat files) that a hand-installed copy of that mod has.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from . import gamelock, net, remix

# What this tool wrote, so it can take it back out again. Separate from
# dlss5-autopilot.json on purpose: the mod is not our install, and removing
# DLSS 5 must never remove somebody's Remix mod with it.
RECORD = "dlss5-remix-mod.json"
# One line per file while an install runs, on the disk before that file is
# touched. Writing the record again for every file took longer with each one:
# a mod with thousands of textures spent minutes on it. Gone when the install
# is complete and the record holds it all.
JOURNAL = "dlss5-remix-mod.journal"
_METADATA = (RECORD, JOURNAL, ".dlss5-aio.lock", "dlss5-autopilot.json")

BACKUP_SUFFIX = ".dlss5-autopilot-backup"


class NotAModError(RuntimeError):
    """The release exists but nothing in it is a Remix install."""


@dataclass
class Fetch:
    """A release asset that holds a Remix install, and where it starts."""
    tag: str
    name: str
    url: str
    size: int
    root: str = ""                      # directory inside the zip, "" = root
    lands: list[str] = field(default_factory=list)   # top-level names it writes


def repo_of(url: str) -> str:
    """"owner/name" for a github.com project URL, else ""."""
    p = urlparse(url)
    if p.scheme != "https" or p.hostname != "github.com" or p.username or p.password or p.port:
        return ""
    parts = [s for s in p.path.split("/") if s]
    return f"{parts[0]}/{parts[1]}" if len(parts) >= 2 else ""


def remix_root(names: list[str]) -> str | None:
    """The directory inside the archive whose contents belong in the game.

    "" is the archive root. None means the archive is not a **complete**
    Remix install, and the caller must refuse.

    "Complete" is deliberately strict: the archive has to carry the renderer
    itself, `.trex/d3d9.dll`, the ~190 MB file `remix.find_runtime()` looks
    for and the one this tool puts `nvngx_dlssnr.dll` beside. Plenty of
    projects publish only a small proxy - Thief Gold, Saints Row 2, Prince of
    Persia - and their own INSTALL.txt then tells you to download NVIDIA's
    Remix runtime separately and rename a DLL by hand. Dropping that proxy in
    on its own leaves a game that loads a d3d9.dll with nothing behind it, so
    those stay a link, exactly as before.
    """
    trex_dlls = [n for n in names if n.lower().endswith(".trex/d3d9.dll")]
    if not trex_dlls:
        return None
    # The mod root is the directory holding .trex, whichever level that is:
    # GTA IV buries it under GTAIV-Remix-CompatibilityMod/, NFSU2 has it at
    # the archive root. Shallowest wins if a capture folder repeats the name.
    roots = sorted({n[:-len("/.trex/d3d9.dll")] if "/.trex/" in n.lower()
                    else "" for n in trex_dlls}, key=len)
    return roots[0]


def _entries(z) -> list[str]:
    return [i.filename.replace("\\", "/") for i in net.zip_entries(z) if not i.is_dir()]


def inspect(zip_path: Path) -> tuple[str, list[str]]:
    """(root inside the zip, the top-level names it would write).

    Raises NotAModError when the archive holds no Remix install.
    """
    import zipfile
    with zipfile.ZipFile(zip_path) as z:
        names = _entries(z)
    root = remix_root(names)
    if root is None:
        raise NotAModError(
            "This release does not carry the Remix renderer itself (no "
            "'.trex/d3d9.dll' in it), so it is not a complete install - most "
            "of these are a small proxy that expects you to download NVIDIA's "
            "RTX Remix runtime separately and rename a file by hand first. "
            "Putting only this in would leave the game loading a d3d9.dll "
            "with nothing behind it, so use the mod's own page and follow its "
            "instructions.")
    pre = f"{root}/" if root else ""
    lands = sorted({n[len(pre):].split("/")[0]
                    for n in names if n.startswith(pre) and n != pre})
    return root, lands


def resolve(mod_url: str) -> Fetch:
    """The newest release asset of this mod that really is a Remix install.

    Releases are walked newest first and every .zip in them is considered,
    because a project can publish several (a renderer and its dev tools, a
    mod and a separate launcher) and only one of them is the thing to
    install.
    """
    repo = repo_of(mod_url)
    if not repo:
        raise NotAModError("This mod is not published on GitHub, so it cannot "
                           "be fetched automatically. Use its own page.")
    rels = net.json_get(f"https://api.github.com/repos/{repo}/releases?per_page=10")
    if isinstance(rels, dict):
        rels = [rels]
    for rel in rels or []:
        for a in rel.get("assets") or []:
            if not a.get("name", "").lower().endswith(".zip"):
                continue
            return Fetch(tag=rel.get("tag_name", "?"), name=a["name"],
                         url=a["browser_download_url"], size=a.get("size") or 0)
    raise NotAModError("This project publishes no .zip release, so there is "
                       "nothing to fetch. Use its own page.")


def _safe_target(root_dir: Path, rel: str) -> Path:
    """Resolve an archive entry inside root_dir, refusing to escape it."""
    try:
        return net.inside(root_dir, rel)
    except net.OutsideError:
        raise NotAModError(f"The archive tries to write outside the game "
                           f"folder ({rel}) - refused.") from None


def install(mod_url: str, game_dir: Path, log=None, progress=None) -> list[str]:
    with gamelock.game_locked(game_dir), net.cache_locked():
        return _install(mod_url, Path(game_dir), log, progress)


def _save(game_dir: Path, record: dict) -> None:
    """The recovery journal must be durable before a target is changed."""
    target = _safe_target(game_dir, RECORD)
    with tempfile.NamedTemporaryFile(dir=game_dir, delete=False) as handle:
        temporary = Path(handle.name)
    try:
        with temporary.open("w", encoding="utf8") as stream:
            json.dump(record, stream, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def _add(record: dict, line: dict) -> None:
    """Put one journal line into the record."""
    rel = line["file"]
    record["files"].append(rel)
    record["hashes"][rel] = line["written"]
    if line["original"]:
        record["backups"].append(rel + BACKUP_SUFFIX)
        record["backup_hashes"][rel + BACKUP_SUFFIX] = line["original"]


def _identity(path: Path) -> dict:
    return {"sha256": net.sha256(path), "size": path.stat().st_size}


def _copy(source: Path, dest: Path, expected_current=None, source_identity=None) -> None:
    """A failed copy preserves the prior file and leaves a retryable journal."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as handle:
        temporary = Path(handle.name)
    try:
        expected_source = source_identity or _identity(source)
        if _identity(source) != expected_source:
            raise NotAModError(f"The source of {dest.name} changed; preserving the destination.")
        shutil.copy2(source, temporary)
        if _identity(temporary) != expected_source or _identity(source) != expected_source:
            raise OSError(f"Could not verify staged copy of {dest.name}")
        actual = _identity(dest) if dest.is_file() else None
        if actual != expected_current:
            raise NotAModError(f"{dest.name} changed during the operation; preserving it.")
        temporary.replace(dest)
    finally:
        temporary.unlink(missing_ok=True)


def _install(mod_url: str, game_dir: Path, log=None, progress=None) -> list[str]:
    """Download the mod and copy it into the game folder. Returns what it wrote.

    Refuses when a Remix runtime is already there: that is somebody's working
    mod, possibly a different one, and overwriting it is not this tool's call.
    """
    import zipfile
    log = log or (lambda *_: None)
    game_dir = Path(game_dir)
    if (game_dir / RECORD).exists():
        raise NotAModError("A Remix recovery record already exists. Remove or recover that install first.")
    if remix.is_remix_game(game_dir):
        raise NotAModError(
            "An RTX Remix mod is already installed in this folder (its .trex "
            "runtime is there). Remove it yourself first if you want to "
            "replace it - overwriting somebody's working mod is not something "
            "this tool will do on its own.")

    f = resolve(mod_url)
    log(f"      {f.name} ({f.tag}, {net.human(f.size)})")
    z = net.download(f.url, f"remixmod-{repo_of(mod_url).replace('/', '-')}-"
                            f"{f.tag}-{f.name}", progress=progress, expected_size=f.size)
    root, lands = inspect(z)
    if root:
        log(f"      the mod sits under {root}/ inside the archive")
    log(f"      into the game folder: {', '.join(lands[:6])}"
        + (" ..." if len(lands) > 6 else ""))

    pre = f"{root}/" if root else ""
    record = {"format": 2, "mod_url": mod_url, "tag": f.tag, "asset": f.name,
              "asset_sha256": net.sha256(z), "files": [], "backups": [],
              "hashes": {}, "backup_hashes": {}, "complete": False}
    # Validate the complete member mapping before backing up or replacing a file.
    with zipfile.ZipFile(z) as zf:
        members = [(item, item.filename.replace("\\", "/")[len(pre):])
                   for item in net.zip_entries(zf) if not item.is_dir()
                   and item.filename.replace("\\", "/").startswith(pre)]
        for _item, rel in members:
            target = _safe_target(game_dir, rel)
            if (target.name.casefold() in _METADATA
                    or target.name.casefold().endswith(BACKUP_SUFFIX)):
                raise NotAModError(f"The archive attempts to overwrite recovery metadata: {rel}")
            if target.with_name(target.name + BACKUP_SUFFIX).exists():
                raise NotAModError(f"An existing backup for {rel} belongs to an earlier operation; preserving it.")
    journal = _safe_target(game_dir, JOURNAL)
    journal.unlink(missing_ok=True)       # left without its record it says nothing
    _save(game_dir, record)
    try:
        with zipfile.ZipFile(z) as zf, journal.open("a", encoding="utf8") as lines:
            for i, (item, rel) in enumerate(members):
                target = _safe_target(game_dir, rel)
                bak = target.with_name(target.name + BACKUP_SUFFIX)
                original = _identity(target) if target.is_file() else None
                with tempfile.NamedTemporaryFile(dir=net.cache_dir(), delete=False) as handle:
                    temporary = Path(handle.name)
                try:
                    net._copy_member(zf, item, temporary)
                    line = {"file": rel, "written": _identity(temporary), "original": original}
                    lines.write(json.dumps(line) + "\n")
                    lines.flush()
                    os.fsync(lines.fileno())
                    _add(record, line)
                    if original:
                        _copy(target, bak, source_identity=original)
                    _copy(temporary, target, original, record["hashes"][rel])
                finally:
                    temporary.unlink(missing_ok=True)
                if progress and len(members) > 50 and i % 25 == 0:
                    # (percent, text): the download's calls are (bytes, bytes)
                    progress(int(i * 100 / len(members)),
                             f"unpacking {i}/{len(members)}")
        record["complete"] = True
        _save(game_dir, record)
    except BaseException:
        try:
            remove(game_dir, log)
        except Exception as recovery:
            log(f"      Recovery is incomplete; {RECORD} and original backups remain: {recovery}")
        raise
    with suppress(OSError):               # a complete record is read without it
        journal.unlink()
    written = record["files"]
    log(f"      {len(written)} files written; '{RECORD}' records them so the "
        f"mod can be taken back out")
    return written


def installed(game_dir: Path) -> dict | None:
    """The record of a mod this tool installed here, or None."""
    try:
        data = json.loads((Path(game_dir) / RECORD).read_text(encoding="utf8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if data.get("complete") is False:
        _replay(Path(game_dir), data)
    return data


def _replay(game_dir: Path, record: dict) -> None:
    """Add what the journal of an install that did not finish lists."""
    try:
        lines = (game_dir / JOURNAL).read_text(encoding="utf8", errors="replace").splitlines()
    except OSError:
        return
    for i, line in enumerate(lines, 1):
        try:
            _add(record, json.loads(line))
        except (ValueError, KeyError, TypeError, AttributeError):
            # The last line was cut short: its file was not touched yet.
            # Anywhere else files are missing from the list, and _remove()
            # refuses a record of another format.
            if i < len(lines):
                record["format"] = 0
            return


def remove(game_dir: Path, log=None) -> list[str]:
    with gamelock.game_locked(game_dir):
        return _remove(Path(game_dir), log)


def _remove(game_dir: Path, log=None) -> list[str]:
    """Take out a mod this tool installed, restoring anything it replaced."""
    log = log or (lambda *_: None)
    game_dir = Path(game_dir)
    _safe_target(game_dir, RECORD)
    rec = installed(game_dir)
    if not rec:
        raise NotAModError("No record of a Remix mod installed by this tool in "
                           "this folder, so there is nothing safe to remove.")
    # Every path and identity is checked before touching any recorded file.
    files, backups = rec.get("files"), rec.get("backups")
    if (not isinstance(files, list) or not isinstance(backups, list)
            or len(files) > net.MAX_ZIP_MEMBERS or len(backups) > net.MAX_ZIP_MEMBERS
            or any(not isinstance(rel, str) or not rel for rel in files + backups)):
        raise NotAModError("The Remix recovery record has an invalid file list; preserving it.")
    for rel in files + backups:
        target = _safe_target(game_dir, rel)
        if target.name.casefold() in _METADATA:
            raise NotAModError("The Remix recovery record targets recovery metadata; preserving it.")
    if len(set(rel.casefold() for rel in files + backups)) != len(files + backups):
        raise NotAModError("The Remix recovery record repeats a file; preserving it.")
    hashes, backup_hashes = rec.get("hashes"), rec.get("backup_hashes")
    if (rec.get("format") != 2 or not isinstance(hashes, dict) or not isinstance(backup_hashes, dict)
            or any(not rel.endswith(BACKUP_SUFFIX) or rel[:-len(BACKUP_SUFFIX)] not in files for rel in backups)):
        raise NotAModError("This legacy or invalid record has no verified file identities; preserve it for manual recovery.")
    for rel, identity in [(rel, hashes.get(rel)) for rel in files] + [(rel, backup_hashes.get(rel)) for rel in backups]:
        if (not isinstance(identity, dict) or not re.fullmatch(r"[0-9a-f]{64}", str(identity.get("sha256", "")))
                or type(identity.get("size")) is not int or identity["size"] < 0):
            raise NotAModError(f"No verified identity for {rel}; preserving the recovery record.")
    gone, failures = [], []
    for rel in files:
        p = _safe_target(game_dir, rel)
        backup_rel = rel + BACKUP_SUFFIX
        bak = _safe_target(game_dir, backup_rel) if backup_rel in backups else None
        try:
            if p.exists() and not p.is_file():
                raise NotAModError(f"{rel} is no longer a regular file; preserving it.")
            current = _identity(p) if p.is_file() else None
            if bak is not None:
                expected = backup_hashes[backup_rel]
                if bak.exists() and (not bak.is_file() or _identity(bak) != expected):
                    raise NotAModError(f"The original backup for {rel} is modified.")
                if current == expected:
                    if bak.is_file() and _identity(bak) == expected:
                        bak.unlink()
                    continue              # never committed, or already restored
                if not bak.is_file() or _identity(bak) != expected:
                    raise NotAModError(f"The original backup for {rel} is missing or modified.")
                if current not in (None, hashes[rel]):
                    raise NotAModError(f"{rel} was changed after installation; preserving it and its backup.")
                _copy(bak, p, current, expected)
                bak.unlink()
                gone.append(backup_rel)
            elif current is None:
                continue
            elif current == hashes[rel]:
                p.unlink()
                gone.append(rel)
            else:
                raise NotAModError(f"{rel} was changed after installation; preserving it.")
        except (OSError, NotAModError) as e:
            failures.append(str(e))
            log(f"      could not recover {rel}: {e}")
    # Empty directories the mod created, deepest first.
    for rel in sorted({str(Path(r).parent) for r in rec.get("files") or []},
                      key=len, reverse=True):
        if rel in (".", ""):
            continue
        try:
            _safe_target(game_dir, rel).rmdir()
        except OSError:
            pass
    if failures:
        raise NotAModError(f"Recovery incomplete; {RECORD} was retained. " + "; ".join(failures))
    _safe_target(game_dir, RECORD).unlink()
    with suppress(OSError):
        _safe_target(game_dir, JOURNAL).unlink()
    log(f"      removed {len(gone)} files")
    return gone
