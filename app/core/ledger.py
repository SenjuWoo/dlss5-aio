r"""What this tool changed outside the game folders, and how to undo it.

An install keeps its record beside the game. A driver profile or a Windows
graphics preference has no game folder to keep one in, so those go here:

    %LOCALAPPDATA%\dlss5-aio\changes.json

`held` is what is in force now: per setting, the value that was there before
this tool first touched it and the value it wrote. `log` is the list shown on
the History page, newest last.

Two rules make the undo safe:
  - a record is written BEFORE the setting is, so a crash between the two
    leaves a record of a change that did not happen, never the reverse;
  - undo puts the old value back only while the setting still holds what was
    written. Anything else was chosen by the person since and stays.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from . import prefs

VERSION = 1
LOG_KEEP = 400

# What a setting that did not exist reads as. Not None: a JSON null in a
# hand-edited file must not be taken for "delete this value".
ABSENT = "absent"


def path() -> Path:
    """Beside settings.json, wherever that is (the tests move it)."""
    return prefs.FILE.with_name("changes.json")


class Unreadable(OSError):
    """The record exists and cannot be read. Nothing outside a game folder
    is changed then: the change could not be undone afterwards."""


def problem() -> str:
    """Why the record cannot be read; "" when it can. Whoever lists what is
    in force asks this too: an unreadable record is not an empty one."""
    try:
        _load()
    except OSError as e:
        return str(e)
    return ""


def _empty() -> dict:
    return {"version": VERSION, "held": {}, "log": []}


def _is_record(data) -> bool:
    """Every level has the shape this module writes. What is skipped instead
    of refused here would be missing from the list of changes in force, and
    gone for good with the next write."""
    def all_dicts(d) -> bool:
        return isinstance(d, dict) and all(isinstance(v, dict) for v in d.values())
    return (isinstance(data, dict) and isinstance(data.get("log", []), list) and all_dicts(data.get("held"))
            and all(all_dicts(kind) and all(all_dicts(rec.get("items")) for rec in kind.values())
                    for kind in data["held"].values()))


def _load() -> dict:
    try:
        text = path().read_text(encoding="utf8")
    except FileNotFoundError:
        return _empty()
    except (OSError, UnicodeError) as e:
        raise Unreadable(f"{path().name} cannot be read: {e}") from e
    try:
        data = json.loads(text)
    except (ValueError, RecursionError) as e:
        raise Unreadable(f"{path().name} is damaged: {e}") from e
    if not _is_record(data):
        raise Unreadable(f"{path().name} is not a change record")
    if type(data.get("version")) is not int or data["version"] > VERSION:
        raise Unreadable(f"{path().name} was written by a newer version of this tool")
    data.setdefault("log", [])
    return data


def _save(data: dict) -> None:
    f = path()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f"{f.name}.{os.getpid()}.tmp")
    try:
        with tmp.open("w", encoding="utf8") as h:
            json.dump(data, h, ensure_ascii=False, indent=1)
            h.flush()
            os.fsync(h.fileno())
        for attempt in range(6):
            try:
                os.replace(tmp, f)
                return
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(0.02)
    finally:
        tmp.unlink(missing_ok=True)


def _target(target) -> str:
    """One spelling per program: Windows paths ignore case and slash style."""
    return os.path.normpath(str(target)).lower() if target else ""


# ------------------------------------------------------------ what is held

def held(kind: str, target="") -> dict[str, dict]:
    """{setting name: record} in force for one target."""
    got = _load()["held"].get(kind)
    got = got.get(_target(target)) if isinstance(got, dict) else None
    items = got.get("items") if isinstance(got, dict) else None
    return {k: dict(v) for k, v in items.items() if isinstance(v, dict)} \
        if isinstance(items, dict) else {}


def targets(kind: str) -> list[dict]:
    """[{target, game, items}] for everything of one kind still in force."""
    got = _load()["held"].get(kind)
    if not isinstance(got, dict):
        return []
    out = []
    for rec in got.values():
        if isinstance(rec, dict) and isinstance(rec.get("items"), dict) and rec["items"]:
            out.append({"target": str(rec.get("target") or ""),
                        "game": str(rec.get("game") or ""),
                        "items": {k: dict(v) for k, v in rec["items"].items()
                                  if isinstance(v, dict)}})
    return out


def hold(kind: str, target, game: str, items: dict[str, dict]) -> None:
    """Record settings about to be written. `items` maps a name to at least
    {"was", "wrote"}; a name already held is replaced."""
    with prefs.mutation_lock():
        data = _load()
        rec = data["held"].setdefault(kind, {}).setdefault(_target(target), {})
        rec["target"] = str(target or "")
        if game:
            rec["game"] = game
        have = rec.setdefault("items", {})
        for name, item in items.items():
            have[name] = dict(item)
        _save(data)


def release(kind: str, target, names) -> None:
    """Forget settings that were put back (or are the person's now)."""
    with prefs.mutation_lock():
        data = _load()
        of_kind = data["held"].get(kind)
        rec = of_kind.get(_target(target)) if isinstance(of_kind, dict) else None
        if not isinstance(rec, dict) or not isinstance(rec.get("items"), dict):
            return
        for name in names:
            rec["items"].pop(name, None)
        if not rec["items"]:
            of_kind.pop(_target(target), None)
        if not of_kind:
            data["held"].pop(kind, None)
        _save(data)


def ours(now, record: dict | None) -> bool:
    """Is `now` what this tool wrote? Also the write before the last one,
    which stays when the last was refused or never came to be."""
    return record is not None and (now == record.get("wrote") or "over" in record and now == record["over"])


def before(now, record: dict | None):
    """The value to call "before this tool": the first one it replaced while
    its own write is still in place, else what is there now."""
    return record.get("was", ABSENT) if ours(now, record) else now


def replacing(now, wrote, record: dict | None) -> dict:
    """The record for writing `wrote` where `now` is: to be held before the
    write, and confirmed after it."""
    out = {"was": before(now, record), "wrote": wrote}
    if ours(now, record):
        out["over"] = now
    return out


def confirm(kind: str, target, now: dict) -> None:
    """What is there after a write, by name: each record then says what this
    tool left there, whether the write went in or not."""
    with prefs.mutation_lock():
        have, fixed = held(kind, target), {}
        for name, value in now.items():
            rec = have.get(name)
            if rec is None or "over" not in rec:
                continue
            over = rec.pop("over")
            if value != rec.get("wrote") and value == over:
                rec["wrote"] = over
            fixed[name] = rec
        if fixed:
            hold(kind, target, "", fixed)


# -------------------------------------------------------------- the history

def note(kind: str, game: str, text: str, target="", **extra) -> None:
    """One line for the History page. Never raises: the change it describes
    has already been made."""
    try:
        with prefs.mutation_lock():
            data = _load()
            data["log"].append({"at": int(time.time()), "kind": kind,
                                "game": game, "text": text,
                                "target": str(target or ""), **extra})
            del data["log"][:-LOG_KEEP]
            _save(data)
    except OSError as e:
        from . import log
        log.write(f"history line not saved: {e}", "warn")


def history() -> list[dict]:
    """The log, newest first; [] when it cannot be read."""
    try:
        lines = _load()["log"]
    except OSError:
        return []
    return [dict(x) for x in reversed(lines)
            if isinstance(x, dict) and isinstance(x.get("text"), str)]
