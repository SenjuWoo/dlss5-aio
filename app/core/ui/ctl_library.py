"""The library: scanning, the saved library, hiding, sorting, filtering, and
what each card says. Logic only - libpage draws it.

Ported from the 1.9 window with its behaviour kept: the quick rescan that
reads only what is new, the saved library that opens at once and re-reads
changed games off the Tk thread, rows that never walk a folder on the Tk
thread, the hidden-games list cached from settings.
"""
from __future__ import annotations

import copy
import itertools
import queue
import threading
import time
import traceback
from contextlib import contextmanager
from pathlib import Path

from .. import (anticheat, community, components, covers, diagnose, dlss, dlssupdate, foldertree, games, gpu,
                installer, library, log, prefs, sources, update)
from .. import i18n
from . import art, imaging
from . import theme as T
from .shell import LiveText, from_engine

SORTS = (("", "scan order"), ("name", "name"), ("source", "store"), ("api", "graphics api"),
         ("route", "route"), ("status", "status"))
FILTERS = ("all", "installed", "working", "needs a look", "update", "dlss")
ARCH = (("all", "32 + 64-bit"), ("64", "64-bit only"), ("32", "32-bit only"))
# what the scan prints while it reads the stores and the games
SCAN_SAYS = ("scan.inspecting", "scan.new_game", "scan.store", "scan.emulators", "scan.store_failed")


def first_line(e: Exception) -> str:
    """Why it stopped, in one line - the cause, not the rollback sentence a
    failed install opens with (gate 2.0.7)."""
    from .. import installer
    return installer.cause_of(e)


# Folders picked with "add a game" (#441). The saved library is dropped on a
# new version and a full scan finds only what launchers list, so a folder
# added by hand is remembered here and put back by every full scan.
MANUAL_KEY = "manual_folders"


def remember_manual(folder) -> None:
    have = [str(f) for f in (prefs.get(MANUAL_KEY, []) or []) if isinstance(f, str)]
    if str(folder).lower() not in {f.lower() for f in have}:
        prefs.set_(MANUAL_KEY, have + [str(folder)])


def added(folder) -> bool:
    """Is this folder one the person added?"""
    v = prefs.get(MANUAL_KEY, [])
    return str(folder).lower() in {str(Path(f)).lower() for f in (v if isinstance(v, list) else [])
                                   if isinstance(f, str)}


def forget_manual(folder) -> None:
    key = str(folder).lower()
    v = prefs.get(MANUAL_KEY, [])
    have = [f for f in (v if isinstance(v, list) else []) if isinstance(f, str)]
    prefs.set_(MANUAL_KEY, [f for f in have if str(Path(f)).lower() != key])


# The name a person gave a game (#rename), by its folder as Windows compares
# names. Only the drawing reads it: logs, reports, the shared list and the
# cover lookup keep the name the store or the folder gave.
NAMES_KEY = "game_names"


def name_key(folder) -> str:
    return str(folder).lower()


def card_words(status) -> str:
    """A card's status in the window's language. card() keeps the English:
    the status sort, the filters and the checks read that."""
    s = str(status or "")
    fixed = {"installed": i18n.t("lib.st_installed"), "needs a look": i18n.t("lib.st_look"),
             "beta": i18n.t("lib.st_beta"), "experimental": i18n.t("lib.st_experimental"),
             "reading...": i18n.t("lib.st_reading"), "unreadable": i18n.t("lib.st_unreadable"),
             "choose architecture / api": i18n.t("lib.st_choose"), "unsupported": i18n.t("lib.st_unsupported")}
    if s in fixed:
        return fixed[s]
    if s == "working" or s.startswith("working  "):
        return i18n.t("lib.st_working") + s[7:]
    if s.startswith("update (") and s.endswith(")"):
        return i18n.t("lib.st_update", n=s[8:-1])
    if s.startswith("reinstall - was "):
        return i18n.t("lib.st_reinstall", api=s[16:])
    tail = " worked for others"
    if s.endswith(tail) and " of " in s:
        a, b = s[:-len(tail)].split(" of ", 1)
        return i18n.t("lib.st_shared", n=a, total=b)
    return s


def with_manual(gs: list) -> list:
    """The scanned games plus the folders added by hand. Worker thread only:
    it reads each folder's executables."""
    have = {str(g.folder).lower() for g in gs}
    out = list(gs)
    # prefs.json is a file people edit: only a list of absolute folders counts
    v = prefs.get(MANUAL_KEY, [])
    for f in v if isinstance(v, list) else []:
        if not isinstance(f, str) or not Path(f).is_absolute():
            continue
        p = Path(f)
        if str(p).lower() in have or not p.is_dir():
            continue
        try:
            # what is beside a game whose own folder is called "Games" has an
            # entry of its own, or was removed
            g = (next((g for g in games.picked(p) if g.folder == p), None) if games.is_shelf(p) else None
                 ) or games.manual(p)
        except Exception:
            log.exception(f"reading the added folder {p}")
            continue
        if g.exe:
            # after the scanned ones: a store's entry for the same exe wins
            # the one-entry-per-exe merge
            out.append(g)
            have.add(str(p).lower())
    return out


def _by_own_folders(shelf: Path, found: list, shown: Path | None):
    """Before 3.0 a folder of games was listed as one game, the first program
    found in it. Added again, it is remembered by its games, and what was
    chosen for that entry goes to the game whose program its card showed:
    that game is returned, or None when nothing was split. Worker thread only."""
    if any(g.folder == shelf for g in found) or not added(shelf):
        return None
    old = games.Game(name="", folder=shelf)
    exe = shown or games.manual(shelf).exe
    g = next((g for g in found if exe and g.folder in exe.parents), None)
    if g is None:
        return None             # it stands for something that was not found now
    for chosen, choose in ((games.api_override, games.set_api_override),
                           (games.bitness_override, games.set_bitness_override)):
        if chosen(shelf) and not chosen(g.folder):
            choose(g.folder, chosen(shelf))
        choose(shelf, None)
    names = prefs.get(NAMES_KEY)
    if isinstance(names, dict) and name_key(shelf) in names:
        names = {name_key(g.folder): names[name_key(shelf)], **names}
        del names[name_key(shelf)]
        prefs.set_(NAMES_KEY, names)
    if dlssupdate.held(old):
        dlssupdate.set_held(g, True)
        dlssupdate.set_held(old, False)
    for kind, picture in covers.user(old).items():
        if kind not in covers.user(g):
            covers.set_user(g, kind, picture)
    games.enrich(g)
    forget_manual(shelf)
    return g


class LibraryControl:
    # ------------------------------------------------------------ state
    def _library_init(self) -> None:
        self.all_games: list[games.Game] = []
        self._rows: dict[tuple, object] = {}
        self._recheck: set[str] = set()
        self._recheck_id = 0
        self.stale: dict[str, int] = {}
        self.scanning = False
        # why the last scan stopped, drawn under the library's title; "" when it did not
        self.scan_failed = ""
        self.board = ""
        self.query = ""
        self.filter = "all"
        v = prefs.get("games_arch")
        self.arch = v if isinstance(v, str) and v in ("all", "32", "64") else "all"
        self.show_hidden = False
        # a hand-edited settings file can hold anything: [[...]] here raised
        # TypeError (a list is not hashable) and the window never opened
        s = prefs.get("games_sort")
        self.sort = s[0] if isinstance(s, list) and s and isinstance(s[0], str) and s[0] in dict(SORTS) else ""
        self.sort_desc = bool(s[1]) if isinstance(s, list) and len(s) > 1 and isinstance(s[1], (bool, int)) \
            else False
        self._lib_job = None
        self._card_memo: dict | None = None
        self._hidden_cache: set | None = None
        self._names_cache: dict | None = None
        self.covers: dict[str, dict] = {}
        self._cover_busy: set[str] = set()
        self._cover_todo: queue.LifoQueue = queue.LifoQueue()
        self._cover_lock = threading.Lock()
        self._cover_workers = 0
        self.picked: set[str] = set()       # folders of the games picked on the library page
        # a cover found online lands on the art thread; it reaches the window
        # as an ("art", folder) message, never as a call into Tk from there
        art.listen(lambda folder: self.q.put(("art", folder)))
        self.sm: int | None = None
        v = prefs.get("last_verdicts")
        self.verdicts: dict = v if isinstance(v, dict) else {}
        self.shared = None          # the compatibility list, once fetched

    def _sm(self) -> int | None:
        if self.sm is None:
            try:
                _, self.sm = gpu.detect()
            except Exception:
                self.sm = None
        return self.sm

    def have_library(self) -> bool:
        return bool(self.all_games)

    # ------------------------------------------------------------ rows
    @staticmethod
    def inspect_row(g: games.Game, sm: int | None):
        """The compatibility row for a card. Walks folders: worker threads only."""
        try:
            ok, _ = installer.check_supported(g)
            if not ok:
                return False, "-", installer.EXPERIMENTAL, "-", False, ""
            sup = dlss.detect(g.install_dir, g.folder, g.api, g.bitness or 0, sm,
                              driver=gpu.driver_version(), shared=community.cached(), exe=g.exe)
            level, _ = installer.reliability(g, sup.recommended)
            outlook = {installer.STABLE: "reliable", installer.BETA: "beta",
                       installer.EXPERIMENTAL: "often fails"}[level]
            ac = anticheat.of_game(g)
            return ok, sup.recommended, level, outlook, ac.present, ac.summary
        except Exception as e:
            log.exception(f"inspecting {g.name}", e)
            return False

    @classmethod
    def read_row(cls, g: games.Game, sm: int | None, again: bool = False):
        """inspect_row() for a scan. A walk that ran out of time leaves the
        game marked, and the next scan gives it (`again`) more, once."""
        if again and dlss.cut_short(g.folder):
            dlss.walked(g.folder, seconds=games.RETRY_SECONDS)
        row = cls.inspect_row(g, sm)
        if not again and dlss.cut_short(g.folder):
            g.partial = True
        return row

    @staticmethod
    def matches(g: games.Game, terms: list[str], shown: str = "") -> bool:
        """The search finds a game by the name it shows and by its own."""
        if not terms:
            return True
        hay = f"{shown} {g.name} {g.folder} {g.source}".lower()
        return all(t in hay for t in terms)

    def row_of(self, g):
        """The row, or None while a worker reads it (never read here)."""
        key = (str(g.folder), str(g.exe))
        row = self._rows.get(key)
        if row is None and str(g.folder) not in self._recheck and not self.scanning:
            self._read_rows([g])
        return row

    def _read_rows(self, gs: list) -> None:
        """Rows for games that have none yet (a folder picked by hand, an
        install that changed), on a worker; the page redraws when they land."""
        todo = [g for g in gs if g.exe and str(g.folder) not in self._recheck]
        if not todo:
            return
        for g in todo:
            self._recheck.add(str(g.folder))
        sm = self._sm()
        gen = self._recheck_id

        def work():
            rows = {}
            for g in todo:
                rows[(str(g.folder), str(g.exe))] = self.inspect_row(g, sm)
            self.q.put(("rechecked", (gen, rows, [str(g.folder) for g in todo])))
        threading.Thread(target=work, daemon=True).start()

    def forget_row(self, g) -> None:
        if g is not None and getattr(g, "exe", None):
            self._rows.pop((str(g.folder), str(g.exe)), None)
        else:
            self._rows.clear()

    # ------------------------------------------------------------ hidden / sort / filter
    def hidden(self) -> set:
        if self._hidden_cache is None:
            v = prefs.get("hidden_games")
            self._hidden_cache = {x for x in v if isinstance(x, str)} if isinstance(v, list) else set()
        return set(self._hidden_cache)

    def set_hidden(self, g, hide: bool) -> None:
        self._hide([g], hide)

    def _hide(self, games_: list, hide: bool) -> None:
        folders = {str(g.folder) for g in games_}
        hid = self.hidden() | folders if hide else self.hidden() - folders
        prefs.set_("hidden_games", sorted(hid))
        self._hidden_cache = hid
        self.refresh("library")

    # ------------------------------------------------------------ rename / remove
    def _names(self) -> dict:
        if self._names_cache is None:
            v = prefs.get(NAMES_KEY)
            self._names_cache = {k: n for k, n in v.items() if isinstance(k, str) and isinstance(n, str)
                                 and n.strip()} if isinstance(v, dict) else {}
        return self._names_cache

    def shown_name(self, g) -> str:
        """The name the window shows: the person's own, else the game's."""
        return self._names().get(name_key(g.folder)) or str(g.name)

    def renamed(self, g) -> bool:
        return name_key(g.folder) in self._names()

    def rename_game(self, g, name) -> None:
        """Show a game under another name; "" or its own name puts that back."""
        new = str(name or "").strip()
        names = dict(self._names())
        key = name_key(g.folder)
        if not new or new == str(g.name):
            if key not in names:
                return
            del names[key]
        elif names.get(key) == new:
            return
        else:
            names[key] = new
        prefs.set_(NAMES_KEY, names)
        self._names_cache = names
        self.refresh("library")
        self.refresh("game", soft=True)

    @staticmethod
    def added_by_hand(g) -> bool:
        return getattr(g, "source", "") == "Manual"

    def remove_game(self, g) -> None:
        """Take a game out of the library; its files are never touched. A game
        added by hand leaves the list of added folders; a scanned game would
        come back with the next scan, so it is hidden (view > hidden games)."""
        if not self.added_by_hand(g):
            self.set_hidden(g, True)
            return
        said = self.shown_name(g)
        key = name_key(g.folder)
        try:
            forget_manual(g.folder)
        except Exception:
            log.exception("forgetting the added folder")
        self.all_games = [x for x in self.all_games
                          if x is not g and not (self.added_by_hand(x) and name_key(x.folder) == key)]
        hid = self.hidden()
        if str(g.folder) in hid:
            hid.discard(str(g.folder))
            prefs.set_("hidden_games", sorted(hid))
            self._hidden_cache = hid
        names = dict(self._names())
        if key in names:
            del names[key]
            prefs.set_(NAMES_KEY, names)
            self._names_cache = names
        if g.exe:
            self.forget_row(g)
        self.remember_library()
        self.shell.status(i18n.t("lib.removed", game=said))
        self.refresh("library")

    def set_sort(self, col: str) -> None:
        if col == self.sort and col:
            self.sort_desc = not self.sort_desc
        else:
            self.sort, self.sort_desc = col, False
        prefs.set_("games_sort", [self.sort, self.sort_desc])
        self.refresh("library")

    def set_arch(self, arch: str) -> None:
        self.arch = arch
        prefs.set_("games_arch", arch)
        self.refresh("library")

    def set_filter(self, f: str) -> None:
        self.filter = f
        self.refresh("library")

    def set_query(self, q: str) -> None:
        self.query = q
        self.refresh("library")

    def verdict_of(self, g) -> dict | None:
        v = self.verdicts.get(str(g.install_dir))
        return v if isinstance(v, dict) and g.installed else None

    @contextmanager
    def card_pass(self):
        """One redraw of the library: counts(), visible() and every card ask
        card() for the same game, and each ask checked about nine files and
        read the install record. Inside a pass each game is worked out once."""
        outer = self._card_memo is not None
        if not outer:
            self._card_memo = {}
        try:
            yield
        finally:
            if not outer:
                self._card_memo = None

    def card(self, g) -> dict:
        """What a game's card says: one short status, its colour, and whether
        the cover is dimmed. The same rules the 1.9 list used, plus the last
        real verdict the tool itself recorded for the folder."""
        memo = self._card_memo
        if memo is not None:
            hit = memo.get(id(g))
            if hit is not None and hit[0] is g:
                return hit[1]
        out = self._card(g)
        if memo is not None:
            memo[id(g)] = (g, out)
        return out

    def _card(self, g) -> dict:
        row = self.row_of(g)
        hid = str(g.folder) in self.hidden()
        out = {"status": "", "colour": T.MUTED, "dot": False, "dim": hid, "kind": "ready",
               "route": "", "level": ""}
        if row is None:
            out.update(status="reading...", colour=T.DIM, kind="reading")
            return out
        if row is False:
            out.update(status="unreadable", colour=T.WARN, kind="unsupported", dim=True)
            return out
        ok, route, level, outlook, ac_present, ac_summary = row
        out.update(route=route, level=level, anticheat=bool(ac_present))
        installed = g.installed
        if not ok:
            label = ("choose architecture / api" if g.exe_warning and not g.error else "unsupported")
            out.update(status=label, colour=T.WARN, kind="unsupported", dim=True)
        elif ac_present and not installed:
            out.update(status=ac_summary, colour=T.DIM, kind="anticheat", dim=True)
        elif installed:
            # Installed comes before anti-cheat: an installed game with an
            # anti-cheat was dropping out of the installed, working and update
            # tabs, while update all still reinstalled it.
            n_stale = self.stale.get(str(g.install_dir), 0)
            man = diagnose._manifest(g.install_dir)
            man_api = man.get("api") or ""
            v = self.verdict_of(g)
            if man_api and man_api != g.api and not man.get("dxvk") \
                    and man.get("proxy") != diagnose.VULKAN_LAYER:
                out.update(status=f"reinstall - was {man_api}", colour=T.AMBER, kind="update", dot=True)
            elif n_stale:
                out.update(status=f"update ({n_stale})", colour=T.AMBER, kind="update", dot=True)
            elif v and v.get("ok"):
                out.update(status="working" + (f"  \u00b7  {v['fps']} fps" if v.get("fps") else ""),
                           colour=T.OK, kind="working", dot=True)
            elif v and not v.get("ok"):
                out.update(status="needs a look", colour=T.WARN, kind="look", dot=True)
            else:
                out.update(status="installed", colour=T.MUTED, kind="installed")
        else:
            out.update(status={"reliable": "", "beta": "beta", "often fails": "experimental"}.get(outlook, ""),
                       colour=T.DIM, kind="ready")
            said = self.shared_line(g)
            if said:
                out.update(status=said, colour=T.AMBER)
        return out

    def shared_line(self, g) -> str:
        """'5 of 7 worked' for a game other people reported on, from the shared
        list - only when a route worked for somebody, never a count of failures."""
        data = self.shared
        if not data:
            return ""
        try:
            entry = community.for_game(data, g)
            routes = (entry or {}).get("routes") or {}
            best = max(((r.get("worked", 0), r.get("worked", 0) + r.get("failed", 0))
                        for r in routes.values() if isinstance(r, dict)), default=(0, 0))
        except Exception:
            return ""
        if not best[0]:
            return ""
        return f"{best[0]} of {best[1]} worked for others"

    def set_shared_results(self, on: bool) -> None:
        """Read what other people's games did, or not. Off drops what this
        window already shows from it; nothing is ever sent for either."""
        prefs.set_("shared_results", bool(on))
        self.shared = self._community = None
        self.others, self.others_for = [], None
        self._worked, self._slugs = {}, None
        if on:
            self.load_shared()
        self.refresh("library", soft=True)

    def load_shared(self) -> None:
        if not prefs.get("shared_results", True):
            return

        def work():
            try:
                self.q.put(("shared", community.fetch()))
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    def _on_shared(self, data) -> None:
        self.shared = data
        if self._community is None:
            self._community = data
        self.refresh("library", soft=True)

    def visible(self) -> list:
        terms = self.query.strip().lower().split()
        hid = self.hidden()
        out = []
        for g in self.all_games:
            if not g.exe:
                continue
            if self.arch != "all" and g.bitness is not None and str(g.bitness) != self.arch:
                continue
            if not self.show_hidden and str(g.folder) in hid:
                continue
            if not self.matches(g, terms, self.shown_name(g)):
                continue
            if self.filter == "dlss":
                if not self.dlss_late(g):
                    continue
            elif self.filter != "all":
                kind = self.card(g)["kind"]
                want = {"installed": ("installed", "working", "look", "update"),
                        "working": ("working",), "needs a look": ("look",),
                        "update": ("update",)}[self.filter]
                if kind not in want:
                    continue
            out.append(g)
        if self.sort:
            def key(g):
                if self.sort == "name":
                    return self.shown_name(g).lower()
                if self.sort == "source":
                    return str(g.source).lower()
                if self.sort == "api":
                    return str(g.api).lower()
                c = self.card(g)
                return (c["route"] if self.sort == "route" else c["status"]).lower()
            out.sort(key=key, reverse=self.sort_desc)
        return out

    def counts(self) -> dict:
        n = {"all": 0, "installed": 0, "working": 0, "needs a look": 0, "update": 0, "dlss": 0, "hidden": 0,
             "noexe": 0}
        hid = self.hidden()
        for g in self.all_games:
            if not g.exe:
                n["noexe"] += 1
                continue
            # the tabs count what the grid can show: a 32-bit game is not one
            # of "3 installed" while the view shows 64-bit only
            if self.arch != "all" and g.bitness is not None and str(g.bitness) != self.arch:
                continue
            if str(g.folder) in hid:
                n["hidden"] += 1
                if not self.show_hidden:
                    continue
            n["all"] += 1
            kind = self.card(g)["kind"]
            if kind in ("installed", "working", "look", "update"):
                n["installed"] += 1
            if kind == "working":
                n["working"] += 1
            if kind == "look":
                n["needs a look"] += 1
            if kind == "update":
                n["update"] += 1
            if self.dlss_late(g):
                n["dlss"] += 1
        return n

    # ------------------------------------------------------------ several games
    def picked_games(self) -> list:
        """The picked games still in the library, in its order."""
        return [g for g in self.all_games if g.exe and str(g.folder) in self.picked] if self.picked else []

    def hide_picked(self) -> None:
        gone = self.picked_games()
        self.picked.clear()
        self._hide(gone, True)

    # ------------------------------------------------------------ covers
    def cover(self, g, w: int, h: int):
        """The cover images for a card (five brightness steps), or None while
        they are read; the page is redrawn when they land."""
        key = f"{g.folder}|{w}x{h}"
        hit = self.covers.get(key)
        if hit is not None:
            return hit
        if key not in self._cover_busy:
            self._cover_busy.add(key)
            self._cover_todo.put((g, key, w, h))
            with self._cover_lock:
                if self._cover_workers < self.COVER_WORKERS:
                    self._cover_workers += 1
                    threading.Thread(target=self._read_covers, daemon=True).start()
        return None

    COVER_WORKERS = 4

    def _read_covers(self) -> None:
        """Read what is waiting, the latest request first: that is the row on
        screen now. A few workers, not one per game - a first start with 300
        games had 286 threads decoding at once."""
        while True:
            with self._cover_lock:
                try:
                    g, key, w, h = self._cover_todo.get_nowait()
                except queue.Empty:
                    self._cover_workers -= 1
                    return
            buf, accent, kind = None, None, "none"
            try:
                a = art.find(g)
                accent = a.accent
                if a.cover:
                    buf = imaging.picture(a.cover, w, h, bg=T.BG)
                    kind = "cover"
                if buf is None and g.exe:
                    size = min(w, h) // 2
                    ib = imaging.exe_icon(g.exe, size, T.SURF)
                    if ib:
                        buf, kind = (ib, size, size), "icon"
            except Exception:
                log.exception(f"cover for {g.name}")
            self.q.put(("cover", (key, buf, w, h, accent, kind)))

    SHADES = {"": 0.9, "hover": 1.08, "dim": 0.35}

    def cover_shade(self, cov: dict, shade: str = ""):
        """A cover at rest, lit up ("hover") or darkened ("dim"). The other
        two are made when first asked for: most are never shown."""
        import tkinter as tk
        if shade and shade not in cov and cov.get("buf"):
            buf, w, h = cov["buf"]
            try:
                cov[shade] = imaging.photo(tk, imaging.brightness(buf, self.SHADES[shade]), w, h, self.root)
            except Exception:
                log.exception("making a cover image")
        return cov.get(shade) or (cov["levels"][0] if cov["levels"] else None)

    def _on_cover(self, payload) -> None:
        import tkinter as tk
        key, buf, w, h, accent, kind = payload
        self._cover_busy.discard(key)
        entry = {"accent": accent or T.AMBER, "kind": kind, "levels": []}
        try:
            if kind == "cover" and buf:
                entry["levels"] = [imaging.photo(tk, imaging.brightness(buf, self.SHADES[""]), w, h, self.root)]
                entry["buf"] = (buf, w, h)
            elif kind == "icon" and buf:
                ib, iw, ih = buf
                entry["levels"] = [imaging.photo(tk, ib, iw, ih, self.root)]
        except Exception:
            log.exception("making a cover image")
        self.covers[key] = entry
        # the oldest go; a card on screen keeps its own picture alive
        while len(self.covers) > self.COVERS_KEPT:
            del self.covers[next(iter(self.covers))]
        if kind != "cover":
            self.ask_online_art()
        page = self.shell.page
        if page is not None and page.name == "library":
            page.card_changed(key.rsplit("|", 1)[0])

    COVERS_KEPT = 400

    def library_soon(self) -> None:
        """One redraw of the library for everything that landed in the next
        100 ms. At start every cover lands on its own, and each redrew the
        whole grid (with every card's file checks): quadratic in games."""
        if self._lib_job is not None:
            return

        def run():
            self._lib_job = None
            self.refresh("library", soft=True)
        try:
            self._lib_job = self.root.after(100, run)
        except Exception:
            self._lib_job = None
            self.refresh("library", soft=True)

    def _on_art(self, folder: str) -> None:
        """New pictures for one game: its cards and backdrops are made again."""
        pre = f"{folder}|"
        for k in [k for k in self.covers if k.startswith(pre)]:
            del self.covers[k]
        page = getattr(self, "game_page", None)
        if page is not None:
            for k in [k for k in page.backdrops if k.startswith(pre)]:
                del page.backdrops[k]
        self.library_soon()
        shown = getattr(self, "game", None)
        if shown is not None and str(shown.folder) == folder:
            self.refresh("game")

    # ------------------------------------------------------------ pictures by hand
    def picture_items(self, g) -> list:
        """The menu entries that change a game's pictures."""
        items = [(i18n.t("lib.pic_cover"), lambda: self.choose_picture(g, "cover")),
                 (i18n.t("lib.pic_hero"), lambda: self.choose_picture(g, "hero")),
                 (i18n.t("lib.pic_logo"), lambda: self.choose_picture(g, "logo"))]
        known = art.peek(g)
        if known is not None and known.chosen:
            items.append((i18n.t("lib.pic_auto"), lambda: self.reset_pictures(g)))
        return items

    def choose_picture(self, g, kind: str) -> None:
        from tkinter import filedialog
        # only what GDI+ draws: it has no WebP decoder on every Windows
        p = filedialog.askopenfilename(
            title=i18n.t("lib.file." + kind, game=g.name),
            parent=self.root, filetypes=[(i18n.t("lib.file_types"), "*.jpg *.jpeg *.png *.bmp")])
        if not p:
            return

        def work():
            try:
                said = art.choose(g, kind, p)
            except Exception as e:
                log.exception("choosing a picture")
                said = first_line(e)
            self.q.put(("picture", (g.name, kind, said)))
        threading.Thread(target=work, daemon=True).start()

    def reset_pictures(self, g) -> None:
        def work():
            try:
                art.reset(g)
                said = ""
            except Exception as e:
                said = first_line(e)
            self.q.put(("picture", (g.name, "", said)))
        threading.Thread(target=work, daemon=True).start()

    def _on_picture(self, payload) -> None:
        name, kind, said = payload
        if said:
            self.shell.error(i18n.t("lib.pic_not_used"), said)
        else:
            self.shell.status(LiveText(lambda: i18n.t("lib.set." + (kind or "auto"), game=name)))

    def ask_online_art(self) -> None:
        """Once, when a game has no picture on this PC: may its name go to
        Steam's store to find one? A banner, not a dialog - nothing waits on it."""
        from .. import covers
        if not covers.undecided() or getattr(self, "_asked_online_art", False):
            return
        self._asked_online_art = True

        def answer(on):
            self.shell.unbanner("covers")
            self.set_online_art(on)
        self.shell.banner("covers", LiveText(lambda: i18n.t("banner.covers")),
                          [(LiveText(lambda: i18n.t("btn.look_up")), lambda: answer(True), True),
                           (LiveText(lambda: i18n.t("btn.no")), lambda: answer(False), False)])

    def set_online_art(self, on: bool) -> None:
        prefs.set_("online_art", bool(on))
        if on:
            art.retry()
            self.covers.clear()
            page = getattr(self, "game_page", None)
            if page is not None:
                page.backdrops.clear()
        self.refresh("library", soft=True)

    # ------------------------------------------------------------ the saved library
    def remember_library(self, no_rows: bool = False) -> None:
        """Without a row nothing is written over a saved library, unless
        `no_rows` says that one has to go."""
        if self.have_library() and (self._rows or self._recheck or no_rows or not library.FILE.is_file()):
            library.save(self.all_games, self._rows, update.VERSION, self._sm(), frozenset(self._recheck))

    def load_cached(self) -> bool:
        try:
            got = library.load(update.VERSION, self._sm())
        except Exception:
            log.exception("reading the library cache")
            got = None
        if not got:
            return False
        gs, rows, changed = got
        # a library saved by 2.x can still hold its video-player row
        self.all_games = [g for g in gs if getattr(g, "kind", "game") != "video" and not games.is_non_game(g)]
        self._rows.clear()
        self._rows.update(rows)
        self._recheck = {str(g.folder) for g in changed}
        self._recheck_id += 1
        if changed:
            self._recheck_changed(changed)
        # 'update (n)' came up only after a scan, an install or an uninstall;
        # a normal start opens here and never asked. Worker thread.
        self.check_stale()
        return True

    def _recheck_changed(self, changed: list) -> None:
        sm = self._sm()
        gen = self._recheck_id

        def work():
            rows = {}
            for g in changed:
                again = g.partial
                try:
                    games.enrich(g)
                except Exception:
                    log.exception(f"re-reading {g.name}")
                if g.exe:
                    rows[(str(g.folder), str(g.exe))] = self.read_row(g, sm, again)
            self.q.put(("rechecked", (gen, rows, [str(g.folder) for g in changed])))
        threading.Thread(target=work, daemon=True).start()

    def _on_rechecked(self, payload) -> None:
        gen, rows, folders = payload
        if gen != self._recheck_id:
            return
        self._rows.update(rows)
        for f in folders:
            self._recheck.discard(f)
        # read again, one can show the program of another
        exes = [str(g.exe).lower() for g in self.all_games if g.exe and getattr(g, "emu", None) is None]
        if len(set(exes)) < len(exes):
            self.all_games = games.same_exe_once(self.all_games)
        if not self._recheck:
            self.remember_library()
        self.library_soon()

    def scan(self, full: bool = False) -> None:
        if self.scanning or self._held():
            return
        self.scanning = True
        self._recheck = set()
        self._recheck_id += 1
        self.scan_failed = ""
        self.shell.busy(i18n.t("busy.scanning"))
        self.refresh("library")

        def rows_for(gs, sm, only=None, again=()):
            from concurrent.futures import ThreadPoolExecutor
            todo = [g for g in gs if g.exe and (only is None or g in only)]
            count = itertools.count(1)

            def one(g):
                self.q.put(("scan", i18n.t("scan.compat", n=next(count), of=len(todo), game=g.name)))
                started = time.monotonic()
                row = self.read_row(g, sm, g in again)
                if time.monotonic() - started >= 1:
                    log.write(f"checked {g.name} in {time.monotonic() - started:.1f}s")
                return (str(g.folder), str(g.exe)), row
            if not todo:
                return {}
            with ThreadPoolExecutor(games.workers(todo)) as pool:
                return dict(pool.map(one, todo))

        def quick(cached):
            known, rows, changed = cached
            gs, fresh = games.quick_scan(known, progress=lambda m: self.q.put(("scan", m)))
            sm = self._sm()
            again = [g for g in changed if g.partial]
            for g in changed:
                try:
                    games.enrich(g)
                except Exception:
                    log.exception(f"re-reading {g.name}")
            keep = {(str(g.folder), str(g.exe)) for g in gs if g.exe}
            rows = {k: r for k, r in rows.items() if k in keep}
            rows.update(rows_for(gs, sm, only=fresh + [c for c in changed if c in gs], again=again))
            log.write(f"quick rescan: {len(fresh)} new, {len(changed)} changed, {len(gs)} in all")
            library.save(gs, rows, update.VERSION, sm)
            self.q.put(("scanned", (gs, rows)))

        def work():
            gs = with_manual(games.scan_all(progress=lambda m: self.q.put(("scan", m))))
            sm = self._sm()
            rows = rows_for(gs, sm)
            library.save(gs, rows, update.VERSION, sm)
            self.q.put(("scanned", (gs, rows)))

        def start():
            try:
                cached = None
                if not full:
                    try:
                        cached = library.load(update.VERSION, self._sm())
                    except Exception:
                        log.exception("reading the library cache")
                with foldertree.shared():          # every reader of a folder gets the same listing
                    (quick if cached else (lambda _c: work()))(cached)
            except (sources.RateLimited, sources.Unavailable) as e:
                self.q.put(("scanfail", str(e)))
            except Exception:
                log.exception("scanning the library")
                self.q.put(("scanfail", traceback.format_exc()))
        threading.Thread(target=start, daemon=True).start()

    def _side_line(self, words: str) -> None:
        """What a scan or a folder being read says on the bottom line. A job
        that runs meanwhile keeps the line."""
        if not self.busy:
            self.shell.busy(words)

    def _on_scan(self, text: str) -> None:
        self._side_line(from_engine(text, SCAN_SAYS).lower())

    def _on_scanned(self, payload) -> None:
        gs, rows = payload
        self.scanning = False
        self._side_line("")
        kept = [g for g in self.all_games if g.source == "Manual" and not any(
            x.folder == g.folder for x in gs)]
        allg = kept + list(gs)
        try:
            # it returns the list with one entry per executable; the answer
            # was dropped, and a game two stores report stayed in twice
            allg = list(games.same_exe_once(allg))
        except Exception:
            log.exception("merging games two stores report")
        self.all_games = allg
        self._rows = dict(rows)
        art.forget()
        n = len([g for g in allg if g.exe])
        self.scan_failed = ""
        self.shell.status(LiveText(lambda: i18n.tn("status.scan_complete", n)))
        self.remember_library()
        self.check_stale()
        self.watch_refresh()
        self.vr_page.games_changed()
        self.refresh("library")

    def _on_scanfail(self, text: str) -> None:
        self.scanning = False
        self._side_line("")
        text = str(text or "")
        # said under the library's title: one line in a closed log was all a
        # rate-limited scan left behind (#163)
        if "Traceback" in text or not text.strip():
            self.scan_failed = LiveText(lambda: i18n.t("lib.scan_stopped"))
        else:
            self.scan_failed = LiveText(lambda: i18n.t("lib.scan_stopped_why", why=first_line(Exception(text.strip()))))
        self.write(text.strip().splitlines()[-1] if text.strip() else "scan failed", "err")
        if "Traceback" in text:
            self.offer_crash_report()
        self.refresh("library")

    def check_stale(self) -> None:
        # which games are installed is a few file checks each: asked on the
        # worker, since this now also runs when the window opens
        todo = [g for g in self.all_games if g.exe]
        if not todo:
            return

        def work():
            try:
                roots = [g.install_dir for g in todo if g.installed]
                if roots:
                    self.q.put(("stale", components.stale_counts(roots)))
            except Exception:
                log.exception("checking installed games for updates")
        threading.Thread(target=work, daemon=True).start()

    def _on_stale(self, counts: dict) -> None:
        self.stale = dict(counts or {})
        self.library_soon()
        self.refresh("game", soft=True)

    def load_board(self) -> None:
        """Nothing draws the component board in 2.0, and it asked GitHub six
        times on every start for it. Kept as a name only while app.py still
        calls it."""
        return

    def _on_board(self, text: str) -> None:
        self.board = text

    def update_targets(self) -> tuple[list, list]:
        """(games update all installs again, installed games with newer parts
        it leaves alone because of their anti-cheat). The scan menu's count
        and update all read this one answer, so they cannot disagree."""
        todo, skipped = [], []
        for g in self.all_games:
            if not g.exe or not self.stale.get(str(g.install_dir)) or not g.installed:
                continue
            row = self._rows.get((str(g.folder), str(g.exe)))
            if isinstance(row, tuple) and len(row) > 4 and row[4]:
                skipped.append(g)
            else:
                todo.append(g)
        return todo, skipped

    def update_all(self) -> None:
        if self.busy:
            return
        targets, skipped = self.update_targets()
        if not targets:
            self.shell.status(LiveText(lambda: i18n.t("lib.none_updated", left=i18n.tn("lib.left_ac", len(skipped)))
                                   if skipped else i18n.t("status.nothing_to_update")))
            return
        if not self.shell.ask(i18n.tn("ask.update_games.title", len(targets)), i18n.t("ask.update_games.body")
                              + (" " + i18n.tn("lib.left_ac", len(skipped)) if skipped else ""),
                              i18n.t("btn.update"), i18n.t("btn.cancel")):
            return
        if self.busy:
            return
        # a name like every other job: the game page and the watcher ask for it
        self.busy, self.action = True, "updating"
        self._auto_stop = False
        self.shell.busy(i18n.t("busy.updating"), stop=self.stop_batch)
        self.refresh("game")

        def work():
            done, failed = [], []
            stopped = ""
            for n, g in enumerate(targets, 1):
                if getattr(self, "_auto_stop", False):
                    self.q.put(("log", ("> stopped - the games after this were not updated", "")))
                    break
                self.q.put(("updstep", i18n.t("status.updating_n", n=n, of=len(targets), game=g.name)))
                try:
                    # inside the try: a malformed record raised here, the
                    # message never came and busy stayed on for good
                    opt = installer.options_from_manifest(g.install_dir)
                    if opt is None:
                        continue
                    # read again here: the row's answer may be older than the folder
                    ac = anticheat.of_game(g)
                    if ac.present or ac.unknown:
                        failed.append(g.name)
                        self.q.put(("log", (f"{g.name}: {'anti-cheat found' if ac.present else ac.unknown}"
                                            f" - not updated", "warn")))
                        continue
                    rep = installer.install(g, opt, on_log=lambda t: log.write(t))
                    done.append(g)
                    if installer.record_lost(rep):
                        # the next game would meet the same full drive
                        stopped = g.name
                        self.q.put(("log", (f"{g.name}: {installer.cause_of(rep.warnings[-1])} "
                                            f"- update all stopped here, the games after it were not updated", "warn")))
                        break
                except Exception as e:
                    log.exception(f"updating {g.name}", e)
                    failed.append(g.name)
                    self.q.put(("log", (f"{g.name}: {first_line(e)}", "err")))
            self.q.put(("updated_all", (len(done), done, len(skipped), stopped, failed)))
        threading.Thread(target=work, daemon=True).start()

    def _on_updstep(self, words: str) -> None:
        self.shell.busy(words, stop=self.stop_batch)

    def stop_batch(self) -> None:
        """No game after the one being written; that one is finished."""
        self._auto_stop = True
        self.dlss_queue = []
        self.shell.busy(i18n.t("status.stopping_batch"))

    def _on_updated_all(self, payload) -> None:
        stopped, failed = "", []
        if isinstance(payload, tuple):
            n, done, skipped = payload[:3]
            stopped = payload[3] if len(payload) > 3 else ""
            failed = payload[4] if len(payload) > 4 else []
        else:
            n, done, skipped = int(payload or 0), [], 0
        self.watch_refresh()
        self.busy, self.action = False, ""
        self.stale = {}
        self._rows.clear()
        self.shell.busy("")
        # what the cards and pages said came from the installs before the
        # update: the verdict, the offer of a next route, the DLSS build read
        for g in done:
            self.verdicts.pop(str(g.install_dir), None)
            if g is getattr(self, "game", None) and hasattr(self, "forget_diagnosis"):
                self.forget_diagnosis()  # the page's answer was about the old install
            try:
                self.dlss_reread(g)
            except Exception:
                log.exception(f"reading the DLSS files of {g.name} again")
        if done:
            prefs.set_("last_verdicts", self.verdicts)
        self.shell.status(LiveText(lambda: i18n.tn("lib.updated_n", n)
                               + (i18n.tn("dlss.batch_failed", len(failed), games=", ".join(failed)) if failed else "")
                               + (i18n.t("lib.updated_stopped", game=stopped) if stopped else "")
                               + (i18n.tn("lib.updated_left", skipped) if skipped else "")))
        self.check_stale()
        self.refresh("library")
        self.refresh("game")

    def pick_folder(self) -> None:
        from tkinter import filedialog
        d = filedialog.askdirectory(title=i18n.t("add.pick_title"), parent=self.root)
        if not d:
            return
        self._side_line(i18n.t("status.reading_folder", folder=Path(d).name or d))
        listed = list(self.all_games)
        shown = next((x.exe for x in listed if self.added_by_hand(x) and x.folder == Path(d)), None)

        def work():
            found = split = None
            try:
                found = games.picked(Path(d))
                g = _by_own_folders(Path(d), found, shown)
                if g is not None:
                    # one that is listed already, read with what was chosen there
                    split = [(x, games.enrich(copy.copy(x))) for x in listed if x.folder == g.folder]
            except Exception as e:
                log.exception("reading the picked folder", e)
            self.q.put(("picked", (d, found, split)))
        threading.Thread(target=work, daemon=True).start()

    def _on_picked(self, payload) -> None:
        """The folder the person chose was read: open the game in it, or list
        the games in it."""
        d, found, split = payload
        self._side_line("")
        found = [g for g in found or () if g.exe]
        if not found:
            self.shell.error(i18n.t("add.no_exe"), i18n.t("add.no_exe_text", folder=d))
            return
        if split is not None:
            self._drop_split(Path(d), split)
        if len(found) > 1:
            self._add_several(found)
            return
        g = found[0]
        same = self._listed(g)
        if same is not None:
            if str(same.folder) in self.hidden():
                self.set_hidden(same, False)
            self.query = ""
            self.filter = "all"
            self.shell.status(i18n.t("status.already_listed", game=same.name))
            self.open_game(same)
            return
        self._add_games([g])
        self.open_game(g)

    def _drop_split(self, shelf: Path, read: list) -> None:
        """The card _by_own_folders split gives way to its games. `read` holds
        those listed already, each with a copy read again since."""
        self._names_cache = None
        for x in [x for x in self.all_games if self.added_by_hand(x) and x.folder == shelf]:
            self.all_games = [y for y in self.all_games if y is not x]
            self.forget_row(x)
        for x, now in read:
            self.forget_row(x)
            vars(x).update(vars(now))
        self.remember_library(no_rows=True)

    def _listed(self, g):
        """A game the scan already found, under a name the person did not
        search for: that one is opened, and brought back if it was hidden - a
        second card for the same executable only merged on the next start."""
        return next((x for x in self.all_games if getattr(x, "exe", None)
                     and (x.exe == g.exe or x.folder == g.folder)), None)

    def _add_games(self, new: list) -> None:
        self.all_games[:0] = new
        for g in new:
            try:
                remember_manual(g.folder)
            except Exception:
                log.exception("remembering the added folder")
        self.query = ""
        self.filter = "all"
        # before their rows are read: until then nothing is saved, and a window
        # closed meanwhile would open again without them
        self.remember_library()
        self._read_rows(new)
        self.vr_page.games_changed()

    def _add_several(self, found: list) -> None:
        known = [(g, self._listed(g)) for g in found]
        hidden = self.hidden()
        back = [x or g for g, x in known if str((x or g).folder) in hidden]
        if back:
            self._hide(back, False)
        new = [g for g, x in known if x is None]
        self._add_games(new)
        self.shell.show("library")
        n = len(new)
        self.shell.status(LiveText(lambda: i18n.tn("status.added_n", n)))
