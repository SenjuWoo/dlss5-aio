"""Settings outside the game folder: the driver's profile for a game, Windows'
own switches for it, the health check of this PC, and the way back from
everything this tool changed.

The driver takes a third of a second to read or write, so every call runs on
a worker and answers through the queue like any other job. One change is
written at a time; while it is, the panel's controls wait.
"""
from __future__ import annotations

import os
import threading
import webbrowser
from pathlib import Path

from .. import dlssupdate, gpu, installer, ledger, log, net, nvprofile, putback, recipes, syscheck, tweaks
from ..i18n import t, t_or, tn
from .shell import from_engine

# What the engine writes into the history, besides a setting and a goal.
LOG_SAYS = ("pc.log_installed", "pc.log_removed", "pc.log_mod_in", "pc.log_mod_out", "pc.log_back", "pc.log_drv_back",
            "pc.log_win_back", "pc.log_again", "pc.log_files", "pc.log_files_back", "pc.log_label_on",
            "pc.log_label_off", "pc.log_cache", "pc.log_spare")
SETTINGS = {"driver": nvprofile, "windows": tweaks}


def history_words(r: dict) -> str:
    """A line of the history in the window's language. Settings are kept by
    name; one this version does not know is shown as it was written."""
    option = SETTINGS[r["kind"]].BY_KEY.get(r.get("option")) if r.get("kind") in SETTINGS else None
    if option is not None:
        return f"{option_title(option)}: {choice_label(option, str(r.get('choice')))}"
    if isinstance(r.get("goal"), str):
        return t_or("goal." + r["goal"], r["text"])
    return from_engine(r["text"], LOG_SAYS)


def option_title(option) -> str:
    return t_or("drv." + option.key, option.title)


def choice_label(option, choice: str) -> str:
    """The words for a choice, in the window's language."""
    if choice == "default":
        return t_or("drv.default." + option.key, getattr(option, "default", "")) \
            if hasattr(option, "store") else t("drv.default")
    if choice == "custom":
        return t("drv.custom")
    if getattr(option, "number", ()) and str(choice).isdigit():
        return f"{choice} fps"
    said = next((c.label for c in option.choices if c.key == choice), str(choice))
    return t_or(f"drv.{option.key}.{choice}", said)


def _first(e: Exception) -> str:
    return (str(e).strip().splitlines() or [type(e).__name__])[0]


class PcControl:
    def _pc_init(self) -> None:
        self.drv: dict[str, dict] = {}      # exe -> what the last read said
        self._drv_reading: set[str] = set()
        self.drv_writing = ""               # the option being written
        self.pc_checks: list | None = None  # syscheck.Check, worst first
        self.pc_cache: int | None = None    # bytes of compiled shaders
        self.pc_items: list | None = None   # putback.Item
        self.pc_record = ""                 # why the list of changed settings cannot be read
        self.pc_spare: dict[str, int] = {}  # game folder -> bytes in backups that are a second copy
        self.pc_label = False               # NVIDIA's DLSS label is on
        self.pc_reading = False
        self.pc_job = ""                    # what the page is doing now
        self._pc_stop = threading.Event()

    # ------------------------------------------------------------ one game
    @staticmethod
    def drv_exe(g) -> str:
        return os.path.normpath(str(g.exe)) if g is not None and g.exe else ""

    @staticmethod
    def _drv_read_now(exe: str) -> dict:
        view: dict = {"exe": exe, "nv": None, "why": "", "win": {}}
        try:
            view["nv"] = nvprofile.read(exe)
        except OSError as e:
            view["why"] = _first(e)
        view["win"] = tweaks.read(exe)
        return view

    def drv_view(self, g) -> dict | None:
        """The last read for this game, or None while the first one runs."""
        exe = self.drv_exe(g)
        if exe and exe not in self.drv:
            self.drv_load(g)
        return self.drv.get(exe)

    def drv_load(self, g) -> None:
        exe = self.drv_exe(g)
        if not exe or exe in self._drv_reading:
            return
        self._drv_reading.add(exe)

        def work():
            try:
                view = self._drv_read_now(exe)
            except Exception as e:
                log.exception("reading the driver settings", e)
                view = {"exe": exe, "nv": None, "why": _first(e), "win": {}}
            self.q.put(("drvread", view))
        threading.Thread(target=work, daemon=True).start()

    def _on_drvread(self, view: dict) -> None:
        self._drv_reading.discard(view["exe"])
        self.drv[view["exe"]] = view
        self.refresh("game", soft=True)

    def _drv_job(self, g, name: str, work, said) -> None:
        """Run one write, read everything back, then say what happened.
        `work()` returns (ok, detail); `said(ok)` is the history line."""
        exe = self.drv_exe(g)
        if not exe or self.drv_writing:
            return
        self.drv_writing = name
        self.refresh("game", soft=True)

        def run():
            try:
                ok, detail = work(exe)
            except Exception as e:
                if not isinstance(e, OSError):
                    log.exception("changing a driver or Windows setting", e)
                ok, detail = False, _first(e)
            try:
                view = self._drv_read_now(exe)
            except Exception:
                view = None
            self.q.put(("drvwrote", (g, view, ok, detail, said)))
        threading.Thread(target=run, daemon=True).start()

    def _on_drvwrote(self, payload) -> None:
        g, view, ok, detail, said = payload
        self.drv_writing = ""
        if view is not None:
            self.drv[view["exe"]] = view
        if ok:
            self.shell.status(f"{self.shown_name(g)}: {said}")
            self.write(f"{g.name}: {said}" + (f" ({detail})" if detail else ""), "ok")
        else:
            self.write(f"{g.name}: {said} - {detail}", "err")
            self.shell.toast(t("drv.failed"), detail)
        self.pc_items = None
        self.refresh("game", soft=True)

    def drv_set(self, g, key: str, choice: str) -> None:
        """One driver setting. `choice` is a choice key, a number or "default"."""
        option = nvprofile.BY_KEY[key]

        def work(exe):
            rep = nvprofile.apply(exe, g.name, {key: choice})
            if key in rep.failed:
                return False, rep.failed[key]
            ledger.note("driver", g.name, f"{option.title}: {nvprofile.label(option, choice)}", exe,
                        option=key, choice=choice)
            return True, ""
        self._drv_job(g, key, work, f"{option_title(option)}: {choice_label(option, choice)}")

    def win_set(self, g, key: str, choice: str) -> None:
        option = tweaks.BY_KEY[key]

        def work(exe):
            rep = tweaks.apply(exe, g.name, {key: choice}, installs=installer.gpu_records(g) if key == "gpu" else ())
            if key in rep.failed:
                return False, rep.failed[key]
            ledger.note("windows", g.name, f"{option.title}: {tweaks.label(option, choice)}", exe,
                        option=key, choice=choice)
            return True, ""
        self._drv_job(g, key, work, f"{option_title(option)}: {choice_label(option, choice)}")

    def drv_goals(self, g) -> list:
        """[(recipe, its settings here, is it in force)] for this game."""
        sm, drv = gpu.detect()[1], gpu.driver_version()
        view = self.drv.get(self.drv_exe(g)) or {}
        states = view["nv"].states if view.get("nv") is not None else {}
        on = recipes.active(states, sm, drv, g.api)
        return [(r, got, r.key == on) for r in recipes.RECIPES
                if (got := recipes.changes(r, sm, drv, g.api))]

    def drv_goal(self, g, recipe, changes: dict) -> None:
        def work(exe):
            rep = nvprofile.apply(exe, g.name, changes)
            if not rep.done:
                return False, "; ".join(dict.fromkeys(rep.failed.values())) or t("drv.nothing_changed")
            ledger.note("driver", g.name, recipe.title, exe, goal=recipe.key)
            return True, tn("drv.goal_partly", len(rep.failed)) if rep.failed else ""
        self._drv_job(g, "goal", work, t_or("goal." + recipe.key, recipe.title))

    def drv_goal_many(self, games: list, recipe) -> None:
        """One goal for several games, each with what it can use."""
        sm, drv = gpu.detect()[1], gpu.driver_version()

        def one(g, exe):
            want = recipes.changes(recipe, sm, drv, g.api)
            if not want:
                return False
            rep = nvprofile.apply(exe, g.name, want)
            if not rep.done:
                raise OSError("; ".join(dict.fromkeys(rep.failed.values())) or t("drv.nothing_changed"))
            ledger.note("driver", g.name, recipe.title, exe, goal=recipe.key)
            return True
        title = t_or("goal." + recipe.key, recipe.title)
        self._drv_many(games, title, tn("ask.goal_many", len(games), goal=title), one)

    def drv_undo_many(self, games: list) -> None:
        def one(g, exe):
            nvprofile.restore(exe)
            tweaks.restore(exe)
            ledger.note("undo", g.name, "Driver and Windows settings are back to what they were", exe)
            return True
        self._drv_many(games, t("drv.undone"), tn("ask.undo_many", len(games)), one)

    def _drv_many(self, games: list, said: str, question: str, one) -> None:
        games = [g for g in games if g.exe]
        if not games or self.drv_writing:
            return
        names = ", ".join(self.shown_name(g) for g in games[:6]) + (
            " " + tn("pc.and_more", len(games) - 6) if len(games) > 6 else "")
        if not self.shell.ask(question, names + ".\n\n" + t("ask.many_body"), t("btn.apply"), t("btn.cancel")):
            return
        if self.drv_writing:
            return
        self.drv_writing = "many"
        self._pc_stop.clear()

        def work():
            done, failed = 0, []
            for n, g in enumerate(games, 1):
                if self._pc_stop.is_set():
                    break
                self.q.put(("drvstep", f"{n}/{len(games)}  \u00b7  {self.shown_name(g)}"))
                try:
                    done += bool(one(g, self.drv_exe(g)))
                except Exception as e:
                    if not isinstance(e, OSError):
                        log.exception("changing driver settings", e)
                    failed.append(f"{g.name}: {_first(e)}")
            self.q.put(("drvmany", (said, done, failed)))
        threading.Thread(target=work, daemon=True).start()

    def _on_drvstep(self, words: str) -> None:
        self.shell.busy(words, stop=self._pc_stop.set)

    def _on_drvmany(self, payload) -> None:
        said, done, failed = payload
        self.drv_writing = ""
        self.drv.clear()
        self.pc_items = None
        self.shell.busy("")
        words = f"{said}: " + tn("pc.games_n", done)
        self.write(words, "ok")
        self.shell.status(words)
        if failed:
            for line in failed:
                self.write(line, "err")
            self.shell.info(tn("drv.many_failed", len(failed)), "\n".join(failed[:12]))
        for page in ("game", "pc"):
            self.refresh(page, soft=True)

    def drv_undo(self, g) -> None:
        """Back to what the driver and Windows had before this tool."""
        def work(exe):
            kept = nvprofile.restore(exe)[1] + tweaks.restore(exe)[1]
            ledger.note("undo", g.name, "Driver and Windows settings are back to what they were", exe)
            return True, tn("drv.kept", kept) if kept else ""
        self._drv_job(g, "undo", work, t("drv.undone"))

    def drv_reapply(self, g) -> None:
        """A driver update cleared settings made here: write them again."""
        def work(exe):
            rep = nvprofile.reapply(exe, g.name)
            if rep.failed and not rep.done:
                return False, "; ".join(dict.fromkeys(rep.failed.values()))
            ledger.note("driver", g.name, f"Driver settings written again: {len(rep.done)}", exe)
            return True, ""
        self._drv_job(g, "reapply", work, t("drv.reapplied"))

    def drv_ask_number(self, g, key: str) -> None:
        option = nvprofile.BY_KEY[key]
        low, high = option.number
        said = self.shell.ask_text(option_title(option), t("drv.number", low=low, high=high), "")
        if said is None or not said.strip():
            return
        if not said.strip().isdigit() or not low <= int(said) <= high:
            self.shell.toast(option_title(option), t("drv.number", low=low, high=high))
            return
        self.drv_set(g, key, str(int(said)))

    # ------------------------------------------------------------ this PC
    def pc_load(self) -> None:
        """Every check, the shader caches' size and what is changed now. Each
        part is shown when it is read: comparing backups can mean gigabytes."""
        if self.pc_reading:
            return
        self.pc_reading = True
        games = list(self.all_games)

        def work():
            for name, read in (("pc_checks", lambda: syscheck.run({str(g.folder) for g in games})),
                               ("pc_record", ledger.problem), ("pc_items", lambda: putback.find(games)),
                               ("pc_label", tweaks.indicator_on), ("pc_cache", tweaks.cache_size),
                               ("pc_spare", lambda: self._pc_find_spare(games))):
                try:
                    self.q.put(("pcread", {name: read()}))
                except Exception as e:
                    log.exception(f"reading {name}", e)
            self.q.put(("pcread", {"pc_reading": False}))
        threading.Thread(target=work, daemon=True).start()

    def _on_pcread(self, got: dict) -> None:
        for name, value in got.items():
            setattr(self, name, value)
        self.refresh("pc", soft=True)

    @staticmethod
    def _pc_find_spare(games) -> dict[str, int]:
        found = ((str(g.folder), sum(dlssupdate.redundant_backups(g).values())) for g in games)
        return {folder: size for folder, size in found if size}

    def pc_free_backups(self) -> None:
        """Remove the backups that are the same as the file in the game."""
        games = [g for g in self.all_games if str(g.folder) in self.pc_spare]
        if self.busy:
            self.shell.status(t("status.other_job"))
            return
        if not games or self.pc_job:
            return
        self.busy, self.action = True, "spare"

        def work():
            freed, missed = 0, 0
            for g in games:
                try:
                    rep = dlssupdate.free_redundant_backups(g)
                    why = rep.error
                    freed += rep.freed
                    if rep.notes:
                        self.q.put(("log", (f"{g.name}: " + "; ".join(rep.notes), "")))
                except OSError as e:
                    why = _first(e)
                if why:
                    missed += 1
                    self.q.put(("log", (f"{g.name}: {why}", "warn")))
            size = net.human(freed)
            if freed:
                ledger.note("backups", "", f"Duplicate backups removed, {size}")
            return t("pc.spare_done", size=size) + (" " + tn("pc.spare_missed", missed) if missed else "")
        self._pc_run("spare", work, "sparedone")

    def _on_sparedone(self, payload) -> None:
        self._idle()
        self._on_pcdone(payload)

    def _pc_run(self, name: str, work, done: str = "pcdone") -> None:
        """A small job of the My PC page: `work()` returns the words to show."""
        if self.pc_job:
            return
        self.pc_job = name
        self.refresh("pc", soft=True)

        def run():
            try:
                ok, said = True, work()
            except Exception as e:
                if not isinstance(e, OSError):
                    log.exception(name, e)
                ok, said = False, _first(e)
            self.q.put((done, (ok, said)))
        threading.Thread(target=run, daemon=True).start()

    def _on_pcdone(self, payload) -> None:
        ok, said = payload
        self.pc_job = ""
        self.write(said, "ok" if ok else "err")
        self.shell.status(said)
        if not ok:
            self.shell.toast(t("drv.failed"), said)
        self.pc_load()
        self.refresh("pc", soft=True)

    def pc_set_label(self, on: bool) -> None:
        """NVIDIA's DLSS label in games. Windows asks for administrator rights."""
        def work():
            if tweaks.set_indicator(on) != on:
                raise OSError(t("pc.label_same"))
            ledger.note("label", "", "DLSS label turned on" if on else "DLSS label turned off")
            return t("pc.label_on") if on else t("pc.label_off")
        self._pc_run("label", work)

    def pc_clear_caches(self) -> None:
        if not self.shell.ask(t("ask.shaders.title"), t("ask.shaders.body"), t("btn.clear"), t("btn.cancel")):
            return

        def work():
            freed, held = tweaks.clear_caches()
            mb = f"{freed / 1024 ** 2:.0f}"
            size = mb + " MB"
            ledger.note("cache", "", f"Shader caches cleared, {size}")
            return t("pc.cache_done", mb=mb) + (" " + tn("pc.cache_held", held) if held else "")
        self._pc_run("cache", work)

    @staticmethod
    def pc_open(link: str) -> None:
        """A page of Windows Settings or of a publisher."""
        try:
            if link.startswith(("ms-settings:", "windowsdefender:")):
                os.startfile(link)
            else:
                webbrowser.open(link)
        except OSError as e:
            log.write(f"could not open {link}: {e}", "warn")

    # ------------------------------------------------------------ the way back
    def pc_put_back(self, items: list) -> None:
        """Undo the changes in `items`, one after another."""
        if not items or self.busy:
            if self.busy:
                self.shell.status(t("status.other_job"))
            return
        everything = len(items) > 1
        names = list(dict.fromkeys(i.game for i in items if i.game))
        body = (", ".join(names[:6]) + (" " + tn("pc.and_more", len(names) - 6) if len(names) > 6 else "") + ".\n\n"
                if names else "") + t("ask.putback.body")
        if not self.shell.ask(tn("ask.putback.title", len(items)) if everything
                              else t("ask.putback.one", what=self.pc_item_words(items[0])),
                              body, t("btn.put_back"), t("btn.cancel"), danger=True):
            return
        if self.busy:
            return
        self.busy, self.action = True, "putback"
        self._pc_stop.clear()
        self.pc_job = "putback"
        self.shell.busy(t("busy.putback"))
        self.refresh("pc", soft=True)

        def step(n, total, item):
            self.q.put(("pcstep", (n, total, self.pc_item_words(item))))

        def work():
            try:
                got = putback.run(items, on_step=step, on_log=lambda s: self.q.put(("log", s)),
                                  stop=self._pc_stop.is_set)
            except Exception as e:
                log.exception("putting everything back", e)
                got = putback.Result(skipped=[(i, _first(e)) for i in items])
            self.q.put(("putback", got))
        threading.Thread(target=work, daemon=True).start()

    def pc_stop(self) -> None:
        self._pc_stop.set()
        self.shell.busy(t("busy.stopping"))

    def _on_pcstep(self, payload) -> None:
        n, total, words = payload
        if not self._pc_stop.is_set():
            self.shell.busy(f"{n + 1}/{total}  \u00b7  {words}")

    def _on_putback(self, got) -> None:
        self.pc_job = ""
        for item in got.done:
            if item.kind == putback.INSTALL:
                self.after_removed(item.obj)
            elif item.kind == putback.FILES:
                self.dlss_reread(item.obj)
            elif item.kind == putback.MOD:
                self.forget_row(item.obj)
                self.remix_page.mod_removed(item.obj)
        self.drv.clear()
        self._idle()
        self.watch_refresh()
        self.remember_library()
        lines = [f"{self.pc_item_words(i)}: {why}" for i, why in got.skipped]
        for line in lines:
            self.write(line, "warn")
        for item, n in got.kept:
            self.write(f"{self.pc_item_words(item)}: "
                       + (t("pc.kept_newer") if item.kind == putback.FILES else tn("drv.kept", n)))
        said = tn("pc.put_back_n", len(got.done))
        self.write(said, "ok")
        self.shell.status(said)
        if lines:
            self.shell.info(tn("pc.put_back_left", len(lines)), "\n".join(lines))
        self.pc_load()
        for page in ("pc", "library", "dlss", "game"):
            self.refresh(page, soft=page != "dlss")

    KIND_WORDS = {putback.INSTALL: "pc.kind_install", putback.FILES: "pc.kind_files", putback.MOD: "pc.kind_mod",
                  putback.DRIVER: "pc.kind_driver", putback.WINDOWS: "pc.kind_windows",
                  putback.LABEL: "pc.kind_label"}

    def pc_item_words(self, item) -> str:
        what = t(self.KIND_WORDS[item.kind])
        return f"{item.game}: {what}" if item.game else what

    @staticmethod
    def pc_item_detail(item) -> str:
        """The files, or the settings by their names in the window's language."""
        if item.keys:
            return ", ".join(option_title(SETTINGS[item.kind].BY_KEY[k]) for k in item.keys)
        return item.detail

    def pc_history(self, g=None, most: int = 60) -> list[dict]:
        """The latest lines, of one game when it is given."""
        rows = ledger.history()
        if g is not None:
            exe, folder = self.drv_exe(g).lower(), str(g.folder).lower()
            rows = [r for r in rows if r.get("game") == g.name or (
                r.get("target") and (str(Path(r["target"])).lower() == exe
                                     or str(r["target"]).lower().startswith(folder + os.sep)))]
        return [dict(r, text=history_words(r)) for r in rows[:most]]
