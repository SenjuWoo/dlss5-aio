"""Keeping games' DLSS current: the scan, the update and the restore behind
the dlss page. Logic only - dlsspage draws it.

Every folder walk, download and file swap runs on a worker; the page reads
the last scan from %LOCALAPPDATA%\\dlss5-aio\\dlss-scan.json, so it opens
with its rows at once and is usable while a new scan runs.
"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

from .. import dlssupdate as du
from .. import foldertree, i18n, log, runtimecatalog, watch
from .shell import LiveText, from_engine

# A scan older than this is run again when the page opens: NVIDIA publishes
# a few builds a year, and a launcher can put an old file back any day.
RESCAN_AFTER = 24 * 3600
NVIDIA = ("dlss", "dlssg", "dlssd")

# What dlssupdate says about a file it left alone, or why it did not start.
# A line that names a path or Windows' own reason stays as it was printed.
ENGINE_SAYS = ("dlss.eng_running", "dlss.eng_running_why", "dlss.eng_none", "dlss.eng_offline", "dlss.eng_current",
               "dlss.eng_install", "dlss.eng_gone", "dlss.eng_no_build", "dlss.eng_unread", "dlss.eng_needs",
             "dlss.eng_mod", "dlss.eng_tool", "dlss.eng_outside", "dlss.eng_not_that_build", "dlss.eng_over_install",
             "dlss.eng_over_changed", "dlss.eng_under_install", "dlss.eng_no_backup", "dlss.eng_both_gone",
             "dlss.eng_full", "dlss.eng_full_same", "dlss.eng_no_write", "dlss.eng_no_replace",
             "dlss.eng_no_put_back", "dlss.eng_in_use", "dlss.eng_newer", "dlss.eng_whole", "dlss.eng_whole_but",
             "dlss.eng_not_whole", "dlss.eng_whole_held")


def _first_line(text: str) -> str:
    return (str(text).strip().splitlines() or [""])[0]


def waits(r) -> bool:
    """Is this game left out of "update all"? An anti-cheat, a game that is
    only played online, one the person keeps as it is, one that is running."""
    return bool(r["anticheat"] or r["online_only"] or r["held"] or r["running"])


class DlssControl:
    # ------------------------------------------------------------ state
    dlss_data: dict | None = None     # the last scan, loaded on first use

    def _dlss_init(self) -> None:
        self.dlss_scanning = False
        self.dlss_seen = (0, 0, "")            # (games read, of, the one being read)
        self.dlss_job: str | None = None       # folder being updated or restored
        self.dlss_pct = -1                     # download progress of that job
        self.dlss_queue: list[str] = []        # folders "update all" still has to do
        self.dlss_results: dict[str, tuple[bool, str]] = {}
        self.dlss_batch: dict | None = None     # what "update all" did so far
        self._dlss_cards: dict[str, tuple] = {}  # what _dlss_known worked out, by folder
        self.dlss_reread_q: list = []           # games dlss_reread still has to read
        self._dlss_rereading = False            # the one worker draining that queue
        self._dlss_rq_lock = threading.Lock()
        self._dlss_late: dict[str, dict] = {}   # rows re-read while a scan of every game ran
        self._dlss_waiting = False              # a read waits for the library scan to end
        self._dlss_wait_fresh = False

    def dlss_state(self) -> dict:
        if self.dlss_data is None:
            self.dlss_data = du.load_cache()
        return self.dlss_data

    def _dlss_games(self) -> list:
        # A game hidden in the library is one the person set aside: it is not
        # listed here and "update all" does not change its files.
        try:
            hid = self.hidden()
        except Exception:
            hid = set()
        return [g for g in self.all_games if g.exe and str(g.folder) not in hid]

    @staticmethod
    def _dlss_stamp(g) -> float:
        """The newest mtime of the game's folder and install folder. Worker only.

        Cheap enough to take for every game, unlike the walk: a game whose
        stamp did not move since its last read is not read again when a read
        of the new games runs."""
        t = 0.0
        for d in {str(g.folder), str(g.install_dir)}:
            try:
                t = max(t, os.stat(d).st_mtime)
            except OSError:
                pass
        return t

    @staticmethod
    def _dlss_entry(folder: str, d: dict) -> du.Entry:
        return du.Entry(path=Path(folder) / str(d.get("rel", "")), rel=str(d.get("rel", "")),
                        family=d.get("family") if d.get("family") in du.FILE_OF else "dlss",
                        version=str(d.get("version") or ""), state=str(d.get("state") or du.ORIGINAL),
                        original=str(d.get("original") or ""), label=str(d.get("label") or ""),
                        backup=Path("backup") if d.get("backup") else None, origin=str(d.get("origin") or ""))

    def dlss_newest(self) -> dict:
        n = self.dlss_state().get("newest")
        return n if isinstance(n, dict) else {}

    def _dlss_builds(self, entries: list) -> list[tuple[str, bool]]:
        """[(version, every DLSS file here is that one)] a game can be given,
        newest first. Empty when there is nothing to choose or to put it in."""
        known = [str(b) for b in self.dlss_state().get("builds") or []]
        mine = [e for e in entries if e.family in NVIDIA and e.state not in (du.INSTALL, du.MISSING) and not e.origin]
        if len(known) < 2 or not mine:
            return []
        return [(b, all(e.version == b for e in mine)) for b in known]

    def dlss_row(self, g, holds: set | None = None) -> dict | None:
        """What the last scan said about this game, with the page's verdicts added."""
        info = (self.dlss_state().get("games") or {}).get(str(g.folder))
        if not isinstance(info, dict) or not info.get("entries"):
            return None
        news = self.dlss_newest()
        entries = [self._dlss_entry(str(g.folder), d) for d in info["entries"] if isinstance(d, dict)]
        late = [e for e in entries if du.outdated(e, news.get(e.family))]
        # a line whose build needs a loader the game does not have can never move
        blocked = [e for e in late if du.missing_dependency(e, entries, news.get(e.family))]
        behind = [e for e in late if e not in blocked]
        return {"g": g, "entries": entries, "behind": behind, "blocked": blocked, "news": news,
                "builds": self._dlss_builds(entries),
                "anticheat": str(info.get("anticheat") or ""), "running": str(info.get("running") or ""),
                "anticheat_found": str(info.get("anticheat_found") or ""),
                "held": du.held(g, holds), "online": str(info.get("online") or ""),
                "online_only": bool(info.get("online_only")),
                "restorable": any(e.backup is not None or e.state == du.UPDATED for e in entries)}

    def _dlss_known(self, g) -> tuple[str, bool]:
        """(the upscaler on the game's card, is one of its files behind),
        kept until this game or the newest builds are read again."""
        info = (self.dlss_state().get("games") or {}).get(str(g.folder))
        if not isinstance(info, dict):
            return "", False
        news = self.dlss_state().get("newest")
        kept = self._dlss_cards.get(str(g.folder))
        if kept is not None and kept[0] is info and kept[1] is news:
            return kept[2]
        got = ("", False)
        r = self.dlss_row(g)
        if r is not None:
            for first, words in (("dlss", "DLSS"), ("dlssg", "DLSS"), ("fsr", "FSR"), ("xess", "XeSS")):
                e = next((x for x in r["entries"] if x.family.startswith(first) and x.version), None)
                if e is not None:
                    got = (f"{words} " + ".".join(e.version.split(".")[:3]), bool(r["behind"]))
                    break
            else:
                got = ("", bool(r["behind"]))
        self._dlss_cards[str(g.folder)] = (info, news, got)
        return got

    def dlss_badge(self, g) -> tuple[str, bool]:
        return self._dlss_known(g)

    def dlss_late(self, g) -> bool:
        """A newer build is out for a file this game ships."""
        return self._dlss_known(g)[1]

    @staticmethod
    def _dlss_rank(r) -> tuple:
        # what can be updated now first, then what is behind but needs a look
        # (anti-cheat, online, running), then the rest
        now = bool(r["behind"] and not waits(r))
        return (not now, not r["behind"], r["g"].name.lower())

    def dlss_rows(self) -> list[dict]:
        holds = du.holds()
        rows = [r for r in (self.dlss_row(g, holds) for g in self._dlss_games()) if r is not None]
        # Ordered once per scan, then kept: a row that jumps down the moment
        # its update ends (and again for every game of "update all") loses
        # the person's place. New rows go after the ordered ones.
        order = {f: i for i, f in enumerate(self.dlss_state().get("order") or [])}
        rows.sort(key=lambda r: (order.get(str(r["g"].folder), len(order)), self._dlss_rank(r)))
        return rows

    def dlss_todo(self, rows: list | None = None) -> list[dict]:
        """What "update all" takes."""
        return [r for r in (self.dlss_rows() if rows is None else rows) if r["behind"] and not waits(r)]

    def dlss_toggle_hold(self, g) -> None:
        """"keep its own" / "allow updates" on a game's row (#856)."""
        on = not du.held(g)
        du.set_held(g, on)
        self.shell.status(LiveText(lambda: i18n.t("dlss.hold_on" if on else "dlss.hold_off", game=g.name)))
        self.refresh("dlss")
        self.refresh("game")

    def dlss_background(self) -> None:
        """At start: read the games quietly when the last read is old, so a
        game page can point out an older DLSS without the dlss page ever
        having been opened."""
        try:
            if self.scanning or self.busy:
                # the library is still being read, or an install runs: later
                self.root.after(15000, self.dlss_background)
            elif self.dlss_due():
                self.dlss_scan()
        except Exception:
            log.exception("starting the dlss read")

    def dlss_recheck_running(self) -> None:
        """Which listed games are running now - one process snapshot, on a worker."""
        rows = [r for r in self.dlss_rows()]
        if not rows or self.dlss_scanning:
            return

        def work():
            try:
                procs = watch.procs()
                now = {str(r["g"].folder): du.running(r["g"], procs) for r in rows}
            except Exception:
                return
            self.q.put(("dlssrunning", now))
        threading.Thread(target=work, daemon=True).start()

    def _on_dlssrunning(self, now: dict) -> None:
        games_ = self.dlss_state().get("games") or {}
        changed = False
        for folder, name in now.items():
            info = games_.get(folder)
            if isinstance(info, dict) and (info.get("running") or "") != name:
                info["running"] = name
                changed = True
        if changed:
            self.refresh("dlss")

    def dlss_due(self) -> bool:
        """Should opening the page start a scan by itself?"""
        if self.dlss_scanning or not self.have_library():
            return False
        data = self.dlss_state()
        if not data.get("at") or time.time() - float(data.get("at") or 0) > RESCAN_AFTER:
            return True
        seen = set(data.get("seen") or [])
        # A game whose bitness is not read yet (the library is enriching it)
        # cannot be read either; it becomes due once it is known.
        return any(str(g.folder) not in seen for g in self._dlss_games()
                   if getattr(g, "bitness", None) is not None)

    # ------------------------------------------------------------ scan
    def _dlss_read(self, g, fresh: bool, procs=None) -> dict:
        # No settle() here: a scan runs beside installs and other jobs, and
        # settle changes files. update() and restore() settle under busy.
        notes: list[str] = []
        stamp = self._dlss_stamp(g)
        with foldertree.shared():
            entries = du.scan(g, fresh=fresh)
            ac, found = du.anticheat_info(g) if entries else ("", "")
            online, alone = du.online_info(g) if entries else ("", False)
        return {"name": g.name, "at": time.time(), "entries": [e.to_json() for e in entries],
                "anticheat": ac, "anticheat_found": found, "stamp": stamp,
                "online": online, "online_only": alone,
                "running": du.running(g, procs) if entries else "", "notes": notes}

    def dlss_reread(self, g) -> None:
        """One game read again after something changed its files (a DLSS 5
        install or uninstall, autopilot, a library-wide update), so its page
        and row do not show the build from before.

        Called for many games in a row: they queue, and one worker reads them
        one after another instead of a thread and a walk per call at once. A
        game already queued is not queued twice."""
        if g is None or getattr(g, "bitness", None) != 64 or not self.dlss_state().get("games"):
            return
        with self._dlss_rq_lock:
            if any(str(x.folder) == str(g.folder) for x in self.dlss_reread_q):
                return
            self.dlss_reread_q.append(g)
            if self._dlss_rereading:
                return
            self._dlss_rereading = True

        def work():
            while True:
                # the queue and the flag change together, so a game queued
                # while the worker is finishing is never left unread
                with self._dlss_rq_lock:
                    if not self.dlss_reread_q:
                        self._dlss_rereading = False
                        return
                    one = self.dlss_reread_q.pop(0)
                try:
                    row = self._dlss_read(one, True)
                except Exception:
                    log.exception(f"reading the DLSS files of {one.name} again")
                    continue
                self.q.put(("dlssone", (str(one.folder), row)))
        threading.Thread(target=work, daemon=True).start()

    def _on_dlssone(self, payload) -> None:
        folder, row = payload
        data = self.dlss_state()
        if not isinstance(data.get("games"), dict):
            return
        if self.dlss_scanning:
            # the scan's answer replaces the whole table and may have read
            # this game before its files changed: this row goes on top of it
            self._dlss_late[folder] = row
        data["games"][folder] = row
        try:
            du.save_cache(data)
        except Exception:
            log.exception("saving the dlss read")
        self.refresh("dlss")
        self.refresh("game", soft=True)

    def dlss_scan(self, fresh: bool = False) -> None:
        if self.dlss_scanning or self.dlss_job:
            return
        if self.busy:
            self.shell.status(i18n.t("dlss.wait_job_scan"))
            return
        if getattr(self, "scanning", False):
            # The library scan re-reads games while this would read them: a
            # game mid-enrich has no bitness yet, and was counted "32-bit
            # skipped" for a day. Read once the library is done.
            self.shell.status(i18n.t("dlss.wait_library"))
            self._dlss_after_library(fresh)
            return
        gs = self._dlss_games()
        if not gs:
            return
        data = self.dlss_state()
        # Only the day-old read and "check again" read every game. A read
        # started because the library has new games reads those, and the
        # games whose folder changed since their last read.
        partial = (not fresh and bool(data.get("at")) and isinstance(data.get("games"), dict)
                   and time.time() - float(data.get("at") or 0) <= RESCAN_AFTER)
        seen_before = set(data.get("seen") or []) if partial else set()
        stamps = {f: (v.get("stamp") if isinstance(v, dict) else None)
                  for f, v in (data.get("games") or {}).items()} if partial else {}
        self.dlss_scanning = True
        self._dlss_late = {}
        self.dlss_seen = (0, len(gs), "")
        self.refresh("dlss")

        def work():
            news = {}
            try:
                news = {f: {"label": e.get("label", ""), "version": e.get("version", ""),
                            **({"requires": dict(e["requires"])} if isinstance(e.get("requires"), dict) else {})}
                        for f, e in du.newest(refresh=fresh).items()}
            except Exception:
                log.exception("reading NVIDIA's newest DLSS builds")
            try:
                builds = du.builds()
            except Exception:
                builds = []
            try:
                procs = watch.procs()
            except Exception:
                procs = []
            known = [g for g in gs if getattr(g, "bitness", None) is not None]
            x86 = len([g for g in known if g.bitness != 64])
            todo = [g for g in known if g.bitness == 64]
            if partial:
                todo = [g for g in todo if str(g.folder) not in seen_before
                        or stamps.get(str(g.folder)) != self._dlss_stamp(g)]
            out = {}
            for i, g in enumerate(todo, 1):
                self.q.put(("dlssseen", (i - 1, len(todo), g.name)))
                try:
                    out[str(g.folder)] = self._dlss_read(g, fresh, procs)
                except Exception:
                    log.exception(f"reading the DLSS files of {g.name}")
            # an unread bitness is neither checked nor skipped: not in `seen`,
            # so the game is read once the library knows it
            self.q.put(("dlssscanned", {"at": time.time(), "newest": news, "builds": builds, "games": out, "x86": x86,
                                        "seen": [str(g.folder) for g in known], "partial": partial,
                                        "unread": [x.split("-")[0] for x in runtimecatalog.unread()
                                                   if x != "offline"]}))
        threading.Thread(target=work, daemon=True).start()

    def _dlss_after_library(self, fresh: bool) -> None:
        """One read, started when the library scan ends - however often asked."""
        self._dlss_wait_fresh = self._dlss_wait_fresh or fresh
        if self._dlss_waiting:
            return
        self._dlss_waiting = True

        def again():
            if getattr(self, "scanning", False):
                self.root.after(2000, again)
                return
            self._dlss_waiting = False
            f, self._dlss_wait_fresh = self._dlss_wait_fresh, False
            try:
                if f or self.dlss_due():
                    self.dlss_scan(fresh=f)
            except Exception:
                log.exception("reading the dlss files after the library scan")
        self.root.after(2000, again)

    def _on_dlssseen(self, payload) -> None:
        self.dlss_seen = payload
        page = self.shell.pages.get("dlss")
        if self.shell.page is page and hasattr(page, "progress"):
            page.progress()

    def _on_dlssscanned(self, data: dict) -> None:
        old = self.dlss_state()
        if not data.get("newest"):
            # offline: the rows are new, the newest builds are what was known
            data["newest"] = old.get("newest") or {}
            data["offline"] = True
        if data.pop("partial", False):
            # the games read now go over the last full read, which keeps its
            # time: the day-old read of every game still comes when it is due
            rows = dict(old.get("games") or {})
            rows.update(data["games"])
            data["games"] = rows
            data["at"] = old.get("at") or data["at"]
        # rows a re-read took while this ran are newer than what it read
        data["games"].update(self._dlss_late)
        self._dlss_late = {}
        self.dlss_data = data
        self.dlss_scanning = False
        data["order"] = []
        data["order"] = [str(r["g"].folder) for r in sorted(self.dlss_rows(), key=self._dlss_rank)]
        du.save_cache(data)
        n = len([1 for v in data["games"].values() if v.get("entries")])
        behind = len([r for r in self.dlss_rows() if r["behind"]])
        self.shell.status(LiveText(lambda: i18n.tn("status.dlss_ship", n)
                               + (i18n.tn("status.dlss_behind", behind) if behind else "")))
        self.refresh("dlss")
        self.refresh("game")

    # ------------------------------------------------------------ update / restore
    def _dlss_can_start(self) -> bool:
        if self.dlss_job or self.dlss_scanning:
            return False
        if self.busy:
            self.shell.status(i18n.t("dlss.wait_job"))
            return False
        return True

    def dlss_pick(self, g, build: str) -> None:
        """One of NVIDIA's builds by its version, older or newer."""
        self.dlss_update(g, NVIDIA, build)

    def dlss_update(self, g, families=None, build: str = "") -> None:
        if not self._dlss_can_start():
            return
        r = self.dlss_row(g) or {}
        allow = False
        if r.get("anticheat"):
            if not self.shell.ask(
                    i18n.t("ask.dlss_ac.title", anticheat=r["anticheat"]),
                    i18n.t("ask.dlss_ac.body", game=self.shown_name(g), anticheat=str(r["anticheat"])
                           + (f" ({r['anticheat_found']})" if r.get("anticheat_found") else "")),
                    i18n.t("btn.update_anyway"), i18n.t("btn.cancel"), danger=True):
                return
            allow = True
            # the question is modal, but timers are not: a job may have begun meanwhile
            if not self._dlss_can_start():
                return
        elif r.get("held") and not build:
            if not self.shell.ask(
                    i18n.t("ask.dlss_held.title", game=self.shown_name(g)),
                    i18n.t("ask.dlss_held.body"),
                    i18n.t("btn.update_anyway"), i18n.t("btn.cancel")):
                return
            if not self._dlss_can_start():
                return
        self._dlss_start(g, "update", families, allow, build)

    def dlss_restore(self, g) -> None:
        if not self._dlss_can_start():
            return
        self._dlss_start(g, "restore", None, False)

    def dlss_update_all(self, games: list | None = None) -> None:
        """Every game that is behind, or those of `games` that are."""
        if not self._dlss_can_start():
            return
        only = {str(g.folder) for g in games} if games is not None else None
        todo = [r for r in self.dlss_todo() if only is None or str(r["g"].folder) in only]
        if not todo:
            return
        names = ", ".join(r["g"].name for r in todo[:4]) + (" " + i18n.tn("pc.and_more", len(todo) - 4) if len(todo) > 4 else "")
        if not self.shell.ask(i18n.tn("ask.update_dlss.title", len(todo)),
                              f"{names}.\n\n" + i18n.t("ask.update_dlss.body"),
                              i18n.t("btn.update"), i18n.t("btn.cancel")):
            return
        if not self._dlss_can_start():
            return
        self.dlss_queue = [str(r["g"].folder) for r in todo[1:]]
        self.dlss_batch = {"done": 0, "failed": []}
        self._dlss_start(todo[0]["g"], "update", None, False)

    def _dlss_start(self, g, what: str, families, allow: bool, build: str = "") -> None:
        folder = str(g.folder)
        self.dlss_job, self.dlss_pct = folder, -1
        # The same flag install, autopilot and uninstall wait for: two writers
        # of one runtime at once is how the game's own file gets lost.
        self.busy, self.action = True, "dlss"
        self.dlss_results.pop(folder, None)
        batch = getattr(self, "dlss_batch", None)
        words = LiveText(lambda: i18n.t("busy.dlss_update" if what == "update" else "busy.dlss_restore", game=g.name))
        if batch is not None and self.dlss_queue:
            self.shell.busy(words, stop=self.stop_batch)
        else:
            self.shell.busy(words)
        self.refresh("dlss")
        last = [0.0]

        def prog(done, total):
            now = time.monotonic()
            if total and (now - last[0] > 0.15 or done >= total):
                last[0] = now
                self.q.put(("dlssprog", (folder, int(done * 100 / total))))

        def work():
            try:
                if what == "update":
                    rep = du.update(g, families, build=build or None, allow_anticheat=allow, progress=prog)
                else:
                    rep = du.restore(g)
            except Exception as e:
                log.exception(f"dlss {what} in {g.name}", e)
                rep = du.Report(error=_first_line(e) or type(e).__name__)
            try:
                row = self._dlss_read(g, fresh=False)
            except Exception:
                row = None
            self.q.put(("dlssdone", (folder, build or what, rep, row)))
        threading.Thread(target=work, daemon=True).start()

    def _on_dlssprog(self, payload) -> None:
        folder, pct = payload
        if folder == self.dlss_job:
            self.dlss_pct = pct
            page = self.shell.pages.get("dlss")
            if self.shell.page is page and hasattr(page, "job_progress"):
                page.job_progress()

    def _on_dlssdone(self, payload) -> None:
        try:
            self._dlss_done(payload)
        except Exception:
            # whatever went wrong drawing the answer, the job is over: a
            # "working" row and a stuck flag would block every later job
            self.dlss_job, self.dlss_pct, self.dlss_queue, self.dlss_batch = None, -1, [], None
            self.busy, self.action = False, ""
            self.shell.busy("")
            raise

    def _dlss_done(self, payload) -> None:
        folder, what, rep, row = payload
        data = self.dlss_state()
        if row is not None:
            if rep.refused == du.R_RUNNING:
                row["running"] = row.get("running") or rep.error.split(" is running")[0]
            data.setdefault("games", {})[folder] = row
            du.save_cache(data)
        name = (row or {}).get("name") or Path(folder).name
        g_ = getattr(self, "game", None)
        if rep.done and g_ is not None and str(getattr(g_, "folder", "")) == str(folder) \
                and hasattr(self, "forget_diagnosis"):
            # a runtime was swapped or put back: the last answer read the old one (#761's class)
            self.forget_diagnosis()
        if rep.ok:
            # The row's own lines already show the versions; what the row adds
            # is a note the person has to know (a launcher put its file back,
            # a backup was gone), else one word.
            line = (rep.notes + rep.skipped + [""])[0]

            def words() -> str:
                if rep.done and what not in ("update", "restore") and what != (self.dlss_state().get("builds") or [""])[0]:
                    return i18n.t("dlss.done_build", build=what)
                if rep.done:
                    return i18n.t("dlss.done_restore" if what == "restore" else "dlss.done_update")
                return from_engine(line, ENGINE_SAYS) or i18n.t("dlss.done_nothing")
            self.write(f"{name}: " + "; ".join(rep.done + rep.notes + rep.skipped), "ok")
        else:
            def words() -> str:
                # the row names the file inside the game; the log keeps the whole path
                why = from_engine(rep.error, ENGINE_SAYS).replace(folder + os.sep, "").replace(folder + "/", "")
                why = why.replace(folder, i18n.t("dlss.game_folder"))
                if not rep.done:
                    return why
                # part of it went through: say so, above the part that did not
                return i18n.t("dlss.done_part", files=", ".join(line.split("  ")[0] for line in rep.done), why=why)
            self.write(f"{name}: " + "; ".join(rep.done + [rep.error]), "err")
        self.dlss_results[folder] = (rep.ok, LiveText(words))
        self.busy, self.action = False, ""
        if self.dlss_batch is not None:
            if rep.ok and rep.done:
                self.dlss_batch["done"] += 1
            elif not rep.ok:
                self.dlss_batch["failed"].append(name)
        self.dlss_job, self.dlss_pct = None, -1
        nxt = None
        while self.dlss_queue and nxt is None:
            f = self.dlss_queue.pop(0)
            nxt = next((g for g in self._dlss_games() if str(g.folder) == f), None)
        if nxt is not None:
            self._dlss_start(nxt, "update", None, False)
            return
        self.shell.busy("")
        batch, self.dlss_batch = self.dlss_batch, None
        if batch is not None:
            failed = batch["failed"]
            self.shell.status(LiveText(lambda: i18n.tn("dlss.batch_done", batch["done"]) + (
                i18n.tn("dlss.batch_failed", len(failed), games=", ".join(failed[:3])) if failed else "")))
        else:
            self.shell.status(LiveText(lambda: f"{name}: {_first_line(words())}"))
        self.refresh("dlss")
        self.refresh("game")
