r"""Everything this tool has changed on this PC, and the way back.

`find` lists it: neural rendering installs, replaced DLSS, FSR and XeSS
files, RTX Remix mods, driver settings, Windows settings, NVIDIA's on-screen
label. `run`
undoes a list of them one after another, each through the undo its own
module already has, so a file or setting somebody changed later is kept
there exactly as it would be from the game's own page.

A game that is running is skipped and named. One failure does not stop the
rest.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

INSTALL, FILES, MOD, DRIVER, WINDOWS, LABEL = "install", "files", "mod", "driver", "windows", "label"


@dataclass
class Item:
    kind: str
    game: str
    target: str = ""        # the exe or folder
    detail: str = ""
    obj: object = None      # games.Game, for those that live in its folder
    keys: list = field(default_factory=list)        # the settings, by key


@dataclass
class Result:
    done: list = field(default_factory=list)        # Items
    skipped: list = field(default_factory=list)     # (Item, why)
    kept: list = field(default_factory=list)        # (Item, how many settings or files)


def find(games) -> list[Item]:
    """What is in force now. Reads records only; walks no game folder. When
    ledger.problem() says something, the settings are missing from it."""
    from . import dlssupdate, nvprofile, remixdl, tweaks
    out = []
    for g in games:
        if g.installed:
            out.append(Item(INSTALL, g.name, str(g.install_dir), obj=g))
        try:
            rows = dlssupdate.load_record(g)
        except Exception:
            rows = []
        if rows:
            out.append(Item(FILES, g.name, str(g.folder),
                            ", ".join(sorted({Path(str(r.get("path", ""))).name for r in rows})), g))
        mod = remixdl.installed(g.install_dir)
        if mod:
            out.append(Item(MOD, g.name, str(g.install_dir), remixdl.repo_of(str(mod.get("mod_url") or "")) or "", g))
    for kind, module in ((DRIVER, nvprofile), (WINDOWS, tweaks)):
        try:
            held = module.changed()
        except OSError:
            continue                # ledger.problem() has the reason, my PC shows it
        for rec in held:
            exe = rec["target"]
            keys = [k for k in rec["items"] if k in module.BY_KEY]
            out.append(Item(kind, rec["game"] or Path(exe).stem, exe,
                            ", ".join(module.BY_KEY[k].title for k in keys), keys=keys))
    if tweaks.indicator_ours():
        out.append(Item(LABEL, "", "", "NVIDIA's DLSS label in games"))
    return out


def _undo(item: Item, on_log) -> int:
    """Undo one; returns how many settings were kept because someone changed
    them since."""
    from . import dlssupdate, installer, nvprofile, remixdl, tweaks
    if item.kind == INSTALL:
        installer.uninstall(item.obj, on_log=on_log)
    elif item.kind == FILES:
        rep = dlssupdate.restore(item.obj)
        if not rep.ok:
            raise OSError(rep.error or "the files were not put back")
        return rep.kept
    elif item.kind == MOD:
        remixdl.remove(item.obj.install_dir, log=on_log)
    elif item.kind == DRIVER:
        return nvprofile.restore(item.target)[1]
    elif item.kind == WINDOWS:
        return tweaks.restore(item.target)[1]
    elif item.kind == LABEL:
        if tweaks.set_indicator(False):
            raise OSError("the label is still on")
    return 0


def _running(item: Item) -> str:
    """The program in the way, or "". Driver and Windows settings can change
    while a game runs; files cannot."""
    from . import dlssupdate
    if item.kind not in (INSTALL, FILES, MOD):
        return ""
    return dlssupdate.running(item.obj)


def run(items, on_step=None, on_log=None, stop=None) -> Result:
    """Undo `items` in order. `stop()` is asked between two of them, never
    inside one."""
    from . import ledger, log
    out = Result()
    # an install made after a DLSS update keeps the updated file as its
    # "before", so it comes out first and the update's own undo finds its file;
    # both may lie on top of a mod
    order = {kind: n for n, kind in enumerate((INSTALL, FILES, MOD, DRIVER, WINDOWS, LABEL))}
    items = sorted(items, key=lambda i: order[i.kind])
    for n, item in enumerate(items):
        if stop is not None and stop():
            out.skipped += [(i, "stopped") for i in items[n:]]
            break
        if on_step:
            on_step(n, len(items), item)
        try:
            busy = _running(item)
            if busy:
                out.skipped.append((item, f"{busy} is running"))
                continue
            kept = _undo(item, on_log)
        except Exception as e:
            log.exception(f"putting back {item.kind} of {item.game}", e)
            out.skipped.append((item, str(e).strip().splitlines()[0] if str(e).strip()
                                else type(e).__name__))
            continue
        out.done.append(item)
        if kept:
            out.kept.append((item, kept))
        if item.kind not in (INSTALL, FILES):       # those write their own line
            ledger.note("undo", item.game, {MOD: "RTX Remix mod removed",
                                            DRIVER: "Driver settings are back to what they were",
                                            WINDOWS: "Windows settings are back to what they were",
                                            LABEL: "DLSS label turned off"}[item.kind], item.target)
    return out
