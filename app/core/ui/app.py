"""The application: the shell, the pages, and the queue workers talk through.

Every long job runs on a worker thread and answers through `self.q` as
(kind, payload); `_pump` hands each kind to the method named `_on_<kind>`,
so a message with no handler is a bug the log names instead of a silent
drop. Nothing in this file walks a folder on the Tk thread.
"""
from __future__ import annotations

import queue
import threading
import tkinter as tk
import webbrowser
from pathlib import Path

from .. import community, gpu, i18n, library, log, prefs, selfupdate, systools, update
from ..i18n import t
from . import theme as T
from . import win
from .ctl_dlss import DlssControl
from .ctl_game import RESULTS_SITE, GameControl
from .ctl_library import LibraryControl
from .ctl_pc import PcControl
from .ctl_watch import WatchControl
from .dlsspage import DlssPage
from .gamepage import GamePage
from .libpage import LibraryPage
from .pcpage import PcPage
from .remixpage import RemixPage
from .vrpage import VrPage
from .shell import TITLE, LiveText, Shell, again

REPO_URL = f"https://github.com/{update.REPO}"

# The queue kinds whose handler ends a job that set `busy`. A handler of one
# of these that raises still ends the job; any other handler that raises (a
# progress line, a cover landing) runs while the job's worker is still
# writing, and clearing `busy` there let a second install start beside it.
JOB_ENDS = frozenset(("installed", "fail", "autopilot", "autofail", "removed", "preview",
                      "components", "diagnosed", "diagfail", "updated_all", "dlssdone",
                      "updfail", "swap", "putback", "sparedone"))


MACHINE_CLEANED = ("removed: our ReShade Vulkan layer from the all-users "
                   "list (no Vulkan install left)")


def _machine_cleanup() -> bool:
    """Run as administrator with no Vulkan install left: take off the
    all-users Vulkan layer an earlier uninstall had no right to remove.
    True when it did. Never a reason the window does not open."""
    try:
        from .. import installer, vulkan
        installer.forget_lost_layers()
        if vulkan.cleanup_machine(prefs.vulkan_games_or_none()):
            log.write(MACHINE_CLEANED)
            return True
    except Exception:
        pass
    return False


class App(LibraryControl, GameControl, WatchControl, DlssControl, PcControl):
    def __init__(self, root: tk.Tk):
        self.root = root
        self.q: queue.Queue = queue.Queue()
        self.busy = False
        self._pumping = False
        self._dirty: dict[str, bool] = {}   # page -> a soft redraw is enough
        self.game = None
        self.update_url: str | None = None
        self.update_ready: Path | None = None
        self._crash_shown = False
        cleaned = _machine_cleanup()
        self._library_init()
        self._game_init()
        self._watch_init()
        self._dlss_init()
        self._pc_init()
        self.shell = Shell(root)
        self.shell.on_help = self.help_items
        self.shell.on_palette = self.palette_items
        self.shell.on_language = self.choose_language
        self.shell.on_watch = self.toggle_watch
        self.shell.watching = (False, "watch off")
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.shell.add(LibraryPage(self.shell, self))
        self.game_page = GamePage(self.shell, self)
        self.shell.add(self.game_page)
        self.shell.add(DlssPage(self.shell, self))
        self.remix_page = RemixPage(self.shell, self)
        self.shell.add(self.remix_page)
        self.vr_page = VrPage(self.shell, self)
        self.shell.add(self.vr_page)
        self.shell.add(PcPage(self.shell, self))
        self._open_start()
        # The person was told "start this tool once as administrator and it
        # takes it off": say that it did.
        if cleaned:
            try:
                self.shell.status(LiveText(lambda: t("status.layer_cleaned")))
                self.write(MACHINE_CLEANED, "ok")     # the status line moves on
            except Exception:
                pass
        self.watch_refresh()
        root.after(60, self._pump)
        self.check_update()
        self.load_board()
        self.load_shared()
        # read which DLSS the games ship once the library is up (a day-old read only)
        root.after(5000, self.dlss_background)
        # the window is up: the build before an update can go on the next start
        root.after(3000, self._settle_update)
        # what a new NVIDIA driver did to the installed routes, once the
        # library has its games (the saved one at once, a scan when it ends)
        self._drivernote_tries = 0
        root.after(1500, self._driver_note_tick)
        # 3.0's new parts, named once, after the page has drawn
        root.after(1200, self._whats_new_start)

    # ------------------------------------------------------------ what's new
    def _whats_new_start(self, upgraded: bool | None = None) -> None:
        """The card shows once per palette.WHATS_NEW, to someone who used an
        earlier version (a remembered window says so). A first start only
        marks it seen: there is nothing new to someone for whom all of it is.

        `upgraded` is read once, on the first call: a retry while a question
        is up must not read the window this session has saved since, or a
        first start turns into an "upgrade"."""
        from .palette import WHATS_NEW
        try:
            if prefs.get("whats_new") == WHATS_NEW:
                return
            if upgraded is None:
                upgraded = prefs.get("window") is not None
            if upgraded and self.shell.dialog is not None:
                # a question is up: the card waits for it, and is not marked
                # seen before anybody saw it
                self.root.after(1000, lambda: self._whats_new_start(upgraded))
                return
            prefs.set_("whats_new", WHATS_NEW)
        except Exception:
            log.exception("the What's new card")
            return
        if upgraded:
            self.shell.show_whats_new()

    # ------------------------------------------------------------ driver note
    DRIVERNOTE_WAIT = 240            # ticks of 500 ms a running scan is waited for

    def _driver_note_tick(self) -> None:
        """Once per start: wait out a running scan (the names of the games
        come from the library), then ask drivernote off the Tk thread."""
        if getattr(self, "scanning", False) and self._drivernote_tries < self.DRIVERNOTE_WAIT:
            self._drivernote_tries += 1
            self.root.after(500, self._driver_note_tick)
            return
        games = list(getattr(self, "all_games", []) or [])

        def work():
            from .. import drivernote
            try:
                notes = drivernote.check_driver_change(games)
            except Exception:
                log.exception("the driver-change notice")
                notes = []
            self.q.put(("drivernote", notes))
        threading.Thread(target=work, daemon=True).start()

    def _on_drivernote(self, notes) -> None:
        """The lines stay English (counts, route ids); the frame is translated.
        They go to the log as well, where they outlive the toast."""
        notes = [n for n in (notes or []) if isinstance(n, str) and n]
        if not notes:
            return
        for line in notes:
            self.write(line, "warn")
        title = t("drivernote.title")
        self.shell.toast(title, t("drivernote.text"),
                         actions=[(t("btn.show_it"), lambda: self.root.after(1, lambda: self.shell.info(title, "\n\n".join(notes))), True)],
                         # deferred: a modal opened inside the press never shows
                         timeout=30000)

    def _settle_update(self) -> None:
        def work():
            try:
                for p in selfupdate.settle():
                    log.write(f"removed the previous build: {p}")
            except Exception:
                log.exception("removing the previous build")
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------ start
    def _open_start(self) -> None:
        opened = False
        at_start = prefs.get("scan_on_start", True)
        try:
            if at_start and self.load_cached():
                opened = True
        except Exception:
            log.exception("opening on the saved library")
        self.shell.show("library", remember=False)
        if not opened and at_start and library.FILE.is_file():
            self.scan()

    # ------------------------------------------------------------ plumbing
    def write(self, text: str, tag: str = "") -> None:
        self.shell.write(text, tag)

    def refresh(self, page: str, soft: bool = False) -> None:
        """Redraw `page` if it is the one on screen."""
        sp = self.shell.page
        if sp is None or sp.name != page:
            return
        if self._pumping:
            # worker answers come in bunches: one redraw for all of them, and
            # not while a button is held down on the thing it would replace
            self._dirty[page] = self._dirty.get(page, True) and soft
            return
        if soft and hasattr(sp, "refresh"):
            self.shell.set_height(sp.refresh())
        else:
            self.shell.redraw()

    def _flush(self) -> None:
        """Draw what the worker answers changed."""
        if not self._dirty or self.shell.kit.held():
            return
        dirty, self._dirty = self._dirty, {}
        for page, soft in dirty.items():
            self.refresh(page, soft)

    def _job_over(self) -> None:
        """A job's last message was handled: nothing on screen may still say
        it is running, whatever the handler drew or did not draw."""
        name = self.shell.page.name if self.shell.page is not None else ""
        if name:
            self.refresh(name, soft=True)

    def _pump(self) -> None:
        self._pumping = True
        try:
            while True:
                kind, payload = self.q.get_nowait()
                handler = getattr(self, f"_on_{kind}", None)
                if handler is None:
                    log.write(f"no handler for queue message '{kind}'", "warn")
                    continue
                try:
                    handler(payload)
                except Exception as e:
                    log.exception(f"handling '{kind}'", e)
                    if kind in JOB_ENDS:
                        self.busy = False
                        try:
                            self._idle()
                        except Exception:
                            log.exception("ending the job")
                    self.write(f"!! internal error - see the log file ({log.path()})", "err")
                    self.offer_crash_report()
                if kind in JOB_ENDS and hasattr(self, "_job_over"):
                    self._job_over()
        except queue.Empty:
            pass
        finally:
            self._pumping = False
            try:
                self._flush()
            except Exception:
                log.exception("drawing the page")
            try:
                if log.crashed():
                    self.offer_crash_report()
            except Exception:
                pass
            try:
                # not into a window that has gone: the timer outlived the root
                # and Tk ended the run on "invalid command name ..._pump"
                if getattr(self.root, "winfo_exists", lambda: True)():
                    self.root.after(60, self._pump)
            except tk.TclError:
                pass

    def _on_log(self, payload) -> None:
        text, tag = payload if isinstance(payload, tuple) else (payload, "")
        self.write(text, tag)

    # ------------------------------------------------------------ navigation
    def open_game(self, g) -> None:
        self.enter_game(g)
        self.shell.show("game")

    def _on_backdrop(self, payload) -> None:
        self.game_page.got_backdrop(payload)

    def _on_vrfound(self, payload) -> None:
        self.vr_page.got_found(payload)

    def _on_remixed(self, payload) -> None:
        self.remix_page.done(payload)

    def _on_remixhave(self, payload) -> None:
        self.remix_page.got_have(payload)

    # ------------------------------------------------------------ help / watch
    def help_rows(self) -> list:
        """(id, label, command, key hint) for each help row that does something."""
        return [
            ("how", t("help.how_it_works"), lambda: webbrowser.open(f"{REPO_URL}#what-it-does-to-a-game"), ""),
            ("issues", t("help.issues"), lambda: webbrowser.open(community.PAGE_URL), ""),
            ("compat", t("help.compat_list"), lambda: webbrowser.open(RESULTS_SITE), ""),
            # the log doctor reads a pasted log in the browser: next to the list it feeds
            ("doctor", t("help.doctor"), lambda: webbrowser.open(RESULTS_SITE + "doctor/"), ""),
            ("report", t("help.report_bug"), lambda: self.report_bug("bug"), ""),
            ("suggest", t("help.suggest"), self.suggest, ""),
            ("log", t("help.open_log"), self.shell.open_log_file, ""),
            ("debug", t("help.debug_on") if log.debug_enabled() else t("help.debug_off"), self.toggle_debug, ""),
            ("fetch", t("help.fetch_on") if prefs.get("auto_update", True) else t("help.fetch_off"), self.toggle_fetch, ""),
            ("keys", t("help.shortcuts"), self.shortcuts, ""),
            ("palette", t("help.palette"), self.shell.open_palette, "ctrl+k"),
            ("whatsnew", t("help.whats_new"), self.shell.show_whats_new, ""),
            ("lang", self.language_row(), self.choose_language, ""),
        ]

    def help_items(self) -> list:
        try:
            name, sm = gpu.detect()
            card = t("help.card", card=name, driver=gpu.driver_version() or "?")
        except Exception:
            card = t("help.card_unread")
        from .kit import Kit
        return [(Kit.keyed(label, key), cmd) for _id, label, cmd, key in self.help_rows()] + [
            None,
            (f"v{update.VERSION}  \u00b7  {card}", lambda: None, False),
        ]

    def toggle_debug(self) -> None:
        """Keep diagnostic detail in this application's own preferences."""
        prefs.set_("debug_log", not bool(prefs.get("debug_log", False)))
        log.write("debug logging " + ("enabled" if log.debug_enabled() else "disabled"))
        self.shell.status(t("status.debug_on") if log.debug_enabled() else t("status.debug_off"))

    def toggle_fetch(self) -> None:
        """Whether a newer release is downloaded before "update now" is pressed."""
        on = not prefs.get("auto_update", True)
        prefs.set_("auto_update", on)
        self.shell.status(t("status.fetch_on") if on else t("status.fetch_off"))

    # ------------------------------------------------------------ Ctrl+K
    PAGE_ROWS = (("library", "game", "nav.games", "ctrl+h"), ("dlss", "chip", "nav.dlss", ""),
                 ("remix", "remix", "nav.remix", ""), ("vr", "headset", "nav.vr", ""),
                 ("pc", "pc", "nav.pc", ""))

    def palette_items(self) -> list:
        """The palette's rows: what the game on screen can do, the pages, the
        games by name (once something is typed), then help."""
        from .palette import Item, game_rows
        sh = self.shell
        out = []
        g = self.game if sh.page is not None and sh.page.name == "game" else None
        if g is not None:
            out += game_rows(self, g)
        hidden = sh.rail_hidden()
        for page, glyph, key, hint in self.PAGE_ROWS:
            if page in hidden or page not in sh.pages:
                continue
            go = sh.home if page == "library" else (lambda page=page: sh.show(page))
            # the DLSS files page is looked for by the names of what is on it
            out.append(Item(glyph, t(key), hint or t("palette.page"), go,
                            also="dlss fsr xess" if page == "dlss" else ""))
        for game in list(getattr(self, "all_games", []) or []):
            out.append(Item("game", self.shown_name(game), t("palette.game"),
                            lambda game=game: self.open_game(game), True, str(game.name)))
        for rid, label, cmd, _key in self.help_rows():
            if rid != "palette":
                out.append(Item("help", label, t("nav.help"), cmd))
        return out

    # the key names stay as printed on the keyboard; what they do is translated
    SHORTCUT_KEYS = (("keys.arrow_keys", "keys.arrows"), ("enter", "keys.enter"), ("esc", "keys.esc"),
                     ("backspace", "keys.backspace"), ("ctrl+f", "keys.ctrl_f"),
                     ("shift+f10", "keys.shift_f10"), ("ctrl+h", "keys.ctrl_h"), ("ctrl+k", "keys.ctrl_k"))

    def shortcuts(self) -> None:
        self.shell.info(t("keys.title"), [(t(k) if k == "keys.arrow_keys" else k, t(key))
                                          for k, key in self.SHORTCUT_KEYS])

    # ------------------------------------------------------------ language
    @staticmethod
    def language_row() -> str:
        """The help menu's language row: the setting's name, then the
        language picked in its own name ("auto ..." when following Windows)."""
        names = dict(i18n.choices())
        s = i18n.setting()
        return f"{t('set.language')}: {names.get(s, s)}"

    def choose_language(self) -> None:
        """auto first, then each language in its own name; the one picked
        carries a dot. A pick switches the window at once."""
        self.shell.kit.close_all()
        s = i18n.setting()
        items = [(("\u2022 " if code == s else "  ") + label, lambda code=code: self.set_language(code))
                 for code, label in i18n.choices()]
        self.shell.rail_menu(items, "nav_help", T.px(300), max_rows=len(items))

    def set_language(self, code: str) -> None:
        """Store the pick ("auto" = follow Windows) and redraw every word
        on screen. What cannot redraw - the tray icon's tooltip, set when
        the icon was made - says so with a toast."""
        before = i18n.current()
        now = i18n.set_lang(code)
        log.write(f"window language: {code} ({now})")
        if now == before:
            return
        App.relabel(self)
        if getattr(self, "tray", None) is not None:
            self.shell.toast(t("set.language"), t("set.language.restart"))

    def relabel(self) -> None:
        """Every piece that holds words drawn earlier, drawn again."""
        sh = self.shell
        for page in sh.pages.values():
            forget = getattr(page, "forget_cache", None)
            if callable(forget):
                try:
                    forget()
                except Exception:
                    log.exception("relabel: " + str(getattr(page, "name", page)))
        self.scan_failed = again(self.scan_failed)
        self.dlss_results = {folder: (ok, again(text)) for folder, (ok, text) in self.dlss_results.items()}
        sh.relabel()
        sh.redraw()

    def report_bug(self, kind: str = "bug") -> None:
        """Opening the prefilled URL sends details to GitHub; submission publishes it.

        Works with no game picked - the 1.9 window read the picked game's
        install folder outside any guard and raised from the help menu."""
        from .. import diagnose, installer, reportout, reportprivacy, reportui
        try:
            name, sm = gpu.detect()
        except Exception:
            name, sm = "unknown", None
        drv = gpu.driver_version() or "?"
        g = self.game if self.shell.page is not None and self.shell.page.name == "game" else None
        title = {"crash": "crash: ", "notwork": "not working: "}.get(kind, "bug: ") + (g.name if g else "")
        install_dir = g.install_dir if g is not None else None
        title = reportprivacy.public_text(title, (install_dir,))
        try:
            answers = reportui.ask(self.root, getattr(g, "name", "") or "")
        except Exception as error:
            log.exception("opening the report review form", error)
            self.shell.error(t("help.report_bug"), t("report.form_failed"))
            return
        if answers is None:
            return
        # what is installed first: the dropdown may show a route the person
        # was only looking at, and the report's helper log follows the route
        route = "-"
        if install_dir:
            try:
                route = diagnose._manifest(Path(install_dir)).get("path") or "-"
            except Exception:
                pass
        if route == "-" and g is not None and self.route:
            route = self.route
        last_error = None
        if install_dir is not None:
            try:
                last_error = installer.last_failure(install_dir)
            except Exception:
                last_error = None
        body = diagnose.issue_body(
            update.VERSION, name, sm, drv, g, route,
            (getattr(self._last_diag, "answered_from", None) or self._last_diag) if g is not None else None,
            log.tail(60, 6000), log.path(), install_dir, last_error=last_error,
            session_error=log.last_error(), answers=answers,
            crash=self._last_crash if g is not None else None)
        App._reprint_answered(self, g, route, answers)
        try:
            url, cut = diagnose.issue_url(REPO_URL, title, body)
        except Exception:
            url, cut = f"{REPO_URL}/issues/new", True
        done = reportout.deliver(body, url, cut, lambda s: App._to_clipboard(self, s), webbrowser.open,
                                 g.name if g is not None else "",
                                 link=lambda ok: diagnose.issue_url(REPO_URL, title, body, pasted=ok))
        App._report_banner(self, LiveText(lambda: App._delivered(done)), body, install_dir, g.name if g is not None else "")

    def _to_clipboard(self, text: str) -> bool:
        """Put the text on the clipboard and read it back: "it is on your
        clipboard" is only said when it is."""
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            # no update(): it ran every pending event inside the report
            # handler; Tk reads its own selection back without it
            got = self.root.clipboard_get()
        except Exception:
            return False
        return got.replace("\r\n", "\n") == text.replace("\r\n", "\n")

    @staticmethod
    def _delivered(done) -> str:
        """What became of the report: reportout.line_for() in the window's language."""
        if done.opened:
            return t("report.sent_part") if done.cut and done.clip_ok else t("report.sent_cut") if done.cut \
                else t("report.sent")
        return t("report.no_browser") if done.clip_ok else t("report.no_browser_clip")

    def _report_banner(self, text: str, body: str, install_dir, name: str, extra=()) -> None:
        """What happened to the report, in one line, with the two things that
        can still be done: copy it again, or save it with its logs as a zip."""
        from .. import reportout

        def copy() -> None:
            self.shell.status(t("status.report_clipboard") if App._to_clipboard(self, body)
                              else t("status.report_no_clipboard"))

        def zipit() -> None:
            p = reportout.save_zip(body, install_dir, name)
            if p is None:
                self.shell.status(t("status.zip_failed"))
                return
            App._report_banner(self, LiveText(lambda: t("status.zip_saved", file=p.name)), body, install_dir, name,
                               extra=[(LiveText(lambda: t("btn.show_it")), lambda: App._show_file(p), True)])

        actions = list(extra) + [(LiveText(lambda: t("btn.copy_report")), copy, False),
                                 (LiveText(lambda: t("btn.save_zip")), zipit, False)]
        self.shell.banner("report", text, actions=actions, colour=T.AMBER)

    @staticmethod
    def _show_file(p) -> None:
        import subprocess
        try:
            subprocess.Popen([systools.system_tool("explorer"), "/select,", str(p)])
        except OSError:
            pass

    def _reprint_answered(self, g, route: str, answers) -> None:
        """What the report now says, on the screen and the card as well.

        The report corrects a "look in the overlay" or "Working." verdict
        when the person says the game closed itself or never started (#412).
        Left there, the window kept the old verdict and the game's card kept
        saying it worked - one answer in the report, another on screen."""
        from .. import diagnose
        shown = self._last_diag
        # Always from the logs' own reading: a second report in the same
        # session that says "it started and ran" puts it back (gate 2.0.5).
        rep = getattr(shown, "answered_from", None) or shown
        if g is None or rep is None or not answers:
            return
        try:
            import copy
            d = Path(g.install_dir)
            presence = diagnose._presence(d, diagnose._manifest(d), route,
                                          getattr(g, "folder", None))
            new = diagnose.answered(copy.deepcopy(rep), str(answers.get("started") or ""),
                                    presence, str(getattr(g, "kind", "") or "game"),
                                    diagnose.event_line(getattr(self, "_last_crash", None)),
                                    diagnose.refused_reason(d),
                                    diagnose.anticheat_named(d, getattr(g, "folder", None)))
        except Exception:
            return
        if new.verdict == shown.verdict:
            return
        if new.verdict != rep.verdict:
            new.answered_from = rep
        self._last_diag = new
        self.write("")
        self.write("=== with what you said ===", "head")
        self.write(f"> {new.verdict}", "warn")
        for f_ in new.findings:
            if f_ in rep.findings:
                continue
            mark = {"ok": "[ok]  ", "warn": "[!!]  ", "bad": "[fail]", "info": "[--]  "}[f_.level]
            self.write(f"{mark} {f_.title}", {"ok": "ok", "warn": "warn", "bad": "err"}.get(f_.level, ""))
            if f_.detail:
                self.write(f"        {f_.detail}")
        # The panel above the log is the third place the verdict is printed
        # (gate 2.0.5: it kept a green "Working." over the correction).
        if isinstance(getattr(self, "result", None), dict) and self.result.get("kind") == "diagnosis":
            working = new.verdict.startswith("Working")
            self.result = dict(self.result, ok=working, title=new.verdict,
                               findings=[(f.level, f.title) for f in new.findings
                                         if f.level in ("bad", "warn")][:3])
        try:
            self._record_verdict(new, self._measured)
            self.refresh("game", soft=True)
        except Exception:
            pass

    def suggest(self) -> None:
        from urllib.parse import quote
        try:
            name, sm = gpu.detect()
        except Exception:
            name, sm = "unknown", None
        body = ("**What would you like it to do**\n\n\n**Why / which game**\n\n\n---\n"
                f"- version: {update.VERSION}\n- gpu: {name} (sm_{sm})\n")
        webbrowser.open(f"{REPO_URL}/issues/new?labels=enhancement&title={quote('idea: ')}&body={quote(body)}")

    def offer_crash_report(self) -> None:
        if self._crash_shown:
            return
        self._crash_shown = True
        self.shell.banner("crash", LiveText(lambda: t("crash.banner")),
                          actions=[(LiveText(lambda: t("btn.report_it")), lambda: self.report_bug("crash"), True)],
                          colour=T.WARN)

    # ------------------------------------------------------------ update
    def check_update(self) -> None:
        def work():
            try:
                newer, latest, url = update.check()
            except Exception:
                return
            if not newer:
                return
            self.q.put(("update", (latest, url)))
            if selfupdate.running_exe() is None or not prefs.get("auto_update", True):
                return
            try:
                self.q.put(("update_ready", (latest, selfupdate.fetch())))
            except Exception as e:
                log.write(f"auto-update download failed: {e}", "warn")
        threading.Thread(target=work, daemon=True).start()

    def _on_update(self, payload) -> None:
        latest, url = payload
        self.update_url = url
        downloading = selfupdate.running_exe() and prefs.get("auto_update", True)
        self.shell.banner("update", LiveText(lambda: t("banner.update_out", latest=latest, current=update.VERSION)
                                         + (t("banner.downloading_tail") if downloading else "")),
                          actions=[(LiveText(lambda: t("btn.update_now")), self.do_update, True)])

    def _on_update_ready(self, payload) -> None:
        latest, exe = payload
        self.update_ready = exe
        self.shell.banner("update", LiveText(lambda: t("banner.update_ready", latest=latest)),
                          actions=[(LiveText(lambda: t("btn.restart_into")), self.do_update, True)])

    def do_update(self) -> None:
        if self.busy:
            return
        if self.update_ready is not None and not Path(self.update_ready).is_file():
            self.update_ready = None
        if self.update_ready is not None:
            self.busy = True
            self.shell.banner("update", LiveText(lambda: t("busy.restarting")))
            self.root.update()
            self._restart_into(self.update_ready)
            return
        if selfupdate.running_exe() is None:
            webbrowser.open(self.update_url or update.RELEASES_PAGE)
            return
        if not self.shell.ask(t("ask.update_restart.title"), t("ask.update_restart.body"),
                              t("btn.update"), t("btn.not_now")):
            return
        if self.busy:
            return
        self.busy = True
        self.shell.banner("update", LiveText(lambda: t("busy.downloading_update")))

        def work():
            try:
                exe = selfupdate.fetch(progress=lambda done, _total: self.q.put(
                    ("scan", t("busy.update_mb", mb=f"{done / 1048576:.1f}"))))
                self.q.put(("swap", exe))
            except Exception as e:
                self.q.put(("updfail", str(e)))
        threading.Thread(target=work, daemon=True).start()

    def _on_swap(self, exe) -> None:
        self.shell.banner("update", LiveText(lambda: t("busy.restarting")))
        self.root.update()
        self._restart_into(exe)

    def _restart_into(self, exe) -> None:
        # The restart ends the process without the close handler, so the
        # window's place is written down here (#641).
        try:
            self.shell.remember_window()
        except Exception:
            pass
        try:
            selfupdate.apply_and_restart(exe)
        except (selfupdate.UpdateError, OSError) as e:
            log.write(f"update not applied: {e}", "warn")
            self.update_ready = None
            self._on_updfail(str(e))

    def _on_updfail(self, text: str) -> None:
        self.busy = False
        self.shell.busy("")
        self.shell.banner("update", LiveText(lambda: t("status.update_failed", error=text)),
                          actions=[(LiveText(lambda: t("btn.try_again")), self.do_update, True)], colour=T.WARN)


MUTEX_NAME = "Local\\DLSS5AIOWindow"
_mutex = None          # held for the life of the process; Windows frees it on exit


def _win32():
    """(kernel32, user32, last_error) with the prototypes used below - the seam
    the checks replace."""
    import ctypes
    from ctypes import wintypes as w
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    u = ctypes.WinDLL("user32", use_last_error=True)
    k.CreateMutexW.restype = w.HANDLE
    k.CreateMutexW.argtypes = [w.LPVOID, w.BOOL, w.LPCWSTR]
    u.FindWindowW.restype = w.HWND
    u.FindWindowW.argtypes = [w.LPCWSTR, w.LPCWSTR]
    for name in ("IsWindowVisible", "IsIconic", "SetForegroundWindow"):
        getattr(u, name).argtypes = [w.HWND]
    u.ShowWindow.argtypes = [w.HWND, ctypes.c_int]
    u.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
    return k, u, ctypes.get_last_error


def already_open(win32=None) -> bool:
    """Is the window open in another process? Then that one comes forward and
    this one does not open.

    Two copies meant two watchers, two answers for every game that closed,
    and each overwriting the other's last answers and autopilot plans. Any
    failure here opens the window as before - a second copy is better than
    none."""
    global _mutex
    try:
        k, u, last_error = win32 or _win32()
        handle = k.CreateMutexW(None, False, MUTEX_NAME)
        if not handle:
            return False
        if last_error() != 183:               # ERROR_ALREADY_EXISTS
            _mutex = handle
            return False
        from .tray import WM_LBUTTONUP, WM_TRAY
        main = u.FindWindowW("TkTopLevel", TITLE)
        if main and u.IsWindowVisible(main):
            if u.IsIconic(main):
                u.ShowWindow(main, 9)            # SW_RESTORE
            u.SetForegroundWindow(main)
            return True
        # hidden in the tray: the message a click on its icon sends
        tray = u.FindWindowW("dlss5AIOTray", None)
        if tray:
            u.PostMessageW(tray, WM_TRAY, 0, WM_LBUTTONUP)
            return True
        # the mutex is there and no window is: still starting, or stuck -
        # open this one rather than nothing
        return False
    except Exception:
        return False


def run() -> int:
    log.start(update.VERSION)
    if already_open():
        log.write("already open - brought the running window forward")
        return 0
    win.dpi_aware()
    root = tk.Tk()
    try:
        win.apply_scale(root)
    except Exception:
        pass
    log.install_handlers(root)
    try:
        App(root)
    except Exception as e:
        log.exception("building the main window", e)
        raise
    root.mainloop()
    log.write("closed normally")
    return 0
