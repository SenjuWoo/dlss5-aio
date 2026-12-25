"""The pages around the games, in the real window: what has to fit, and what
has to be said in the language the window is in."""
from __future__ import annotations

import ast
import re
import sys
import time
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

APP = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(APP), str(APP / "tests"), str(APP / "_tools")]

import test_aio_window as window  # noqa: E402
import ui_shots  # noqa: E402
from core import dlssupdate as du  # noqa: E402
from core import community, games, i18n, installer, ledger, library, prefs, putback, remixlist, reportout, verdicts  # noqa: E402
from core.i18n import t, t_in, tn  # noqa: E402
from core.ui import app as uiapp  # noqa: E402
from core.said import drawn  # noqa: E402
from core.ui import ctl_dlss, ctl_library, ctl_pc, shell as uishell, theme as T, win  # noqa: E402

LONG = "The Lord of the Rings: The Battle for Middle-earth II - The Rise of the Witch-king"
OTHERS = [code for code in i18n.LANGS if code != "en"]
LETTERS = re.compile(r"[A-Za-z]{2,}")


def engine_lines(*modules) -> set:
    """Every text these files can print, its fields as {}."""
    out = set()
    for name in modules:
        for node in ast.walk(ast.parse((APP / "core" / name).read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                out.add(node.value)
            elif isinstance(node, ast.JoinedStr):
                out.add("".join(x.value if isinstance(x, ast.Constant) else "{}" for x in node.values))
    return out


class Pages(unittest.TestCase):
    """The window of test_aio_window, worked the same way."""
    _w = window.WindowTests
    setUpClass, pump = classmethod(_w.setUpClass.__func__), classmethod(_w.pump.__func__)
    until, click, key, texts = _w.until, _w.click, _w.key, _w.texts

    dpi = None

    def setUp(self):
        self.addCleanup(self.as_it_was)
        self._w.setUp(self)
        self.scale(96)

    tearDown = _w.tearDown

    def as_it_was(self):
        self.shell.banners.clear()
        self.app.set_language("en")
        self.shell.relabel()
        self.app.dlss_results.clear()
        self.app.scan_failed = ""
        if self.dpi:
            self.dpi.stop()
            self.dpi = None
            self.shell._check_dpi()
        self.size(1200, 760)

    # ------------------------------------------------------------ the window
    def size(self, w, h):
        self.root.minsize(1, 1)             # both depend on the screen, and a build
        self.root.maxsize(8000, 8000)       # machine has one of 1024 x 768
        self.root.geometry(f"{w}x{h}+{ui_shots.OFF}+0")
        self.assertTrue(self.until(lambda: self.root.winfo_width() == w, 3), self.root.winfo_width())
        self.pump(0.15)

    def scale(self, dpi):
        """As on a monitor with this scale, until the test ends: the window
        asks again whenever it is moved or resized."""
        if self.dpi:
            self.dpi.stop()
        self.dpi = patch.object(win, "window_dpi", return_value=dpi)
        self.dpi.start()
        self.shell._check_dpi()
        self.pump(0.05)
        self.assertEqual(T.SCALE, dpi / 96)

    def bottom(self) -> str:
        c = self.shell.bottom_c
        return " ".join(str(c.itemcget(i, "text")) for i in c.find_all() if c.type(i) == "text")

    def banner(self) -> str:
        c = self.shell.banner_c
        return " ".join(str(c.itemcget(i, "text")) for i in c.find_all() if c.type(i) == "text")

    def dialog(self, ask, look):
        """Open a question, look at its card, cancel it."""
        got = []

        def now():
            d = self.shell.dialog
            card = next(w for w in d.card.winfo_children() if w.winfo_class() == "Canvas")
            card.update_idletasks()
            try:
                got.append(look(d, card))
            finally:
                d._finish(None)
        self.root.after(60, now)
        ask()
        self.pump(0.02)
        return got[0]

    # ------------------------------------------------------------ what has to fit
    def test_a_banner_keeps_its_buttons_when_the_window_gets_narrow(self):
        self.shell.banner("t", "a line across the top", actions=[("update now", lambda: None, True),
                                                                 ("what is new", lambda: None, False)])
        self.pump(0.1)
        self.size(910, 640)
        c = self.shell.banner_c
        self.assertLessEqual(c.bbox("all")[2], c.winfo_width() + 2)     # the frame's own line
        for label in ("update now", "what is new"):
            box = c.bbox(self.shell.banner_kit.find(label, "button"))
            self.assertGreater(box[0], 0)
            self.assertLess(box[2], c.winfo_width())

    def check_card(self, d, c):
        """The title is whole, inside the card and above everything else."""
        width, height = c.winfo_width(), c.winfo_height()
        texts = [(str(c.itemcget(i, "text")), c.bbox(i)) for i in c.find_all() if c.type(i) == "text"]
        squeezed = "".join(d.title.split())
        head = next(box for text, box in texts if "".join(text.split()) == squeezed)
        self.assertGreaterEqual(head[1], T.px(8))
        for text, box in texts:
            self.assertLessEqual(box[2], width - T.px(20), text)
            self.assertLessEqual(box[3], height - T.px(8), text)
            if box is not head and box[1] > head[1] + 2 and box[2] > head[0]:
                self.assertGreaterEqual(box[1], head[3], f"{text!r} is under the title")
        return head[3] - head[1]

    def test_a_question_about_a_long_name_stays_on_its_card(self):
        for dpi, size in ((96, (910, 640)), (144, (1360, 940))):
            self.scale(dpi)
            self.size(*size)
            for code in i18n.LANGS:
                self.app.set_language(code)
                asks = {
                    "held": lambda: self.shell.ask(t("ask.dlss_held.title", game=LONG), t("ask.dlss_held.body"),
                                                   t("btn.update_anyway"), t("btn.cancel")),
                    "rename": lambda: self.shell.ask_text(t("lib.rename_title", game=LONG),
                                                          t("lib.rename_body", original=LONG), LONG),
                    "error": lambda: self.shell.error(t("status.game_failed", game=LONG + " " + LONG), "text"),
                    "one word": lambda: self.shell.info("W" * 90, "text")}
                for name, ask in asks.items():
                    with self.subTest(dpi=dpi, code=code, ask=name):
                        high = self.dialog(ask, self.check_card)
                        self.assertGreater(high, T.px(26), "the name was meant to need a second line")

    def test_a_closed_question_leaves_no_timer_behind(self):
        """One that fires later runs whatever callback has its name by then."""
        def look(d, c):
            c.update_idletasks()
            d.kit._tip_job = c.after(450, lambda: None)
            return set(self.root.tk.splitlist(self.root.tk.call("after", "info")))
        before = set(self.root.tk.splitlist(self.root.tk.call("after", "info")))
        with patch.object(self.root, "after", side_effect=self.root.after) as later:
            during = self.dialog(lambda: self.shell.ask_text("title", "text", "name"), look)
            left = set(self.root.tk.splitlist(self.root.tk.call("after", "info")))
        self.assertIn(50, [call.args[0] for call in later.call_args_list])
        own = {job for job in during - before if job in left}
        self.assertFalse([job for job in own if "lambda" in str(self.root.tk.call("after", "info", job))])

    def test_a_short_question_looks_as_before(self):
        def look(d, c):
            self.check_card(d, c)
            return c.winfo_height()
        one = self.dialog(lambda: self.shell.info("title", "text"), look)
        self.assertLess(one, T.px(210))

    def test_the_keyboard_help_is_two_straight_columns(self):
        for code in i18n.LANGS:
            self.app.set_language(code)

            def look(d, c, code=code):
                at = {str(c.itemcget(i, "text")): c.bbox(i) for i in c.find_all() if c.type(i) == "text"}
                names = [at[t(name)] for name, _key in uiapp.App.SHORTCUT_KEYS]     # a key cap is its own text
                words = [at[t(key)] for _name, key in uiapp.App.SHORTCUT_KEYS]
                self.assertEqual(len({box[0] for box in names}), 1, code)
                self.assertEqual(len({box[0] for box in words}), 1, code)
                self.assertGreater(words[0][0], max(box[2] for box in names), code)
                for (name, word), (below, _w) in zip(zip(names, words), list(zip(names, words))[1:]):
                    self.assertLess(abs(name[1] - word[1]), 2)
                    self.assertGreaterEqual(below[1], word[3])
                self.assertLess(max(box[2] for box in words), c.winfo_width())
            self.dialog(self.app.shortcuts, look)

    def header(self):
        """Everything above the page's own content, as boxes that must not touch."""
        c, k = self.c, self.k
        low = T.px(112)
        out, taken = [], set()
        for tag, _kind, label in k.controls():
            items = c.find_withtag(tag)
            box = c.bbox(tag)
            if box and box[1] < low:
                taken.update(items)
                out.append((label or tag, box))
        for i in c.find_withtag("page"):
            if i not in taken and c.type(i) == "text" and c.itemcget(i, "text").strip():
                box = c.bbox(i)
                if box and box[1] < low:
                    out.append((c.itemcget(i, "text"), box))
        return out

    def dlss_state(self, n=12):
        old = {"rel": "nvngx_dlss.dll", "family": "dlss", "version": "3.7.0", "state": du.ORIGINAL}
        return {"at": __import__("time").time(), "newest": {"dlss": {"version": "310.9.16"}},
                "seen": [str(g.folder) for g in self.games],
                "games": {str(g.folder): {"entries": [old]} for g in self.games[:n]}}

    def test_no_page_header_runs_into_itself(self):
        a = self.app
        state = self.dlss_state()
        checks = [SimpleNamespace(state="warn", key="x", code="", text="text", title="title", link="", args={},
                                  link_label="")]
        with patch.object(a, "dlss_state", lambda: state), patch.object(a, "pc_load"), \
                patch.object(a, "pc_checks", checks):
            # the smallest window, at 100 % and at 150 % on a screen that small
            for dpi, size in ((96, (900, 620)), (144, (1350, 930)), (144, (1152, 640))):
                self.scale(dpi)
                self.size(*size)
                for code in i18n.LANGS:
                    a.set_language(code)
                    for page in ("library", "dlss", "remix", "vr", "pc"):
                        self.shell.show(page, remember=False)
                        self.pump(0.02)
                        boxes = self.header()
                        self.assertGreaterEqual(len(boxes), 2)
                        with self.subTest(dpi=dpi, size=size, code=code, page=page):
                            for i, (name, box) in enumerate(boxes):
                                self.assertGreaterEqual(box[0], 0, name)
                                self.assertLessEqual(box[2], self.c.winfo_width(), name)
                                for other, b in boxes[i + 1:]:
                                    apart = box[2] <= b[0] + 1 or b[2] <= box[0] + 1 \
                                        or box[3] <= b[1] + 3 or b[3] <= box[1] + 3
                                    self.assertTrue(apart, f"{name!r} {box} and {other!r} {b}")

    def test_a_build_is_chosen_from_the_files_tab(self):
        a, g, c, k = self.app, self.games[0], self.c, self.k
        state = dict(self.dlss_state(), builds=["310.9.16", "310.9.1"])
        entry = state["games"][str(g.folder)]["entries"][0]
        asked = []
        with patch.object(a, "dlss_state", lambda: state), \
                patch.object(du, "update", side_effect=lambda *x, **kw: asked.append((x[1], kw["build"]))
                             or du.Report(done=["DLSS  3.7.0 -> 310.9.1"])), \
                patch.object(a, "_dlss_read", return_value={"entries": [dict(entry, version="310.9.1")]}):
            a.open_game(g)
            self.assertTrue(self.until(lambda: not a.entering))
            a.game_page.open_tab("files")
            for dpi, size in ((144, (1350, 930)), (96, (900, 620)), (96, (1200, 760))):
                self.scale(dpi)
                self.size(*size)
                for code in i18n.LANGS:
                    a.set_language(code)
                    self.pump(0.02)
                    boxes = [c.bbox(tag) for tag, kind, _l in k.controls() if kind == "link"]
                    for box in boxes:
                        self.assertLessEqual(box[2], c.winfo_width(), (code, size))
            a.set_language("en")
            self.pump(0.05)
            self.click(k.find(t("files.pick_build"), "link"))
            self.pump(0.05)
            self.assertTrue(k.top().tag.startswith("menu"))
            shown = self.texts()
            for label in (t("files.build_newest", build="310.9.16"), t("files.build_other", build="310.9.1")):
                self.assertIn(label, shown)
            self.key("End")
            self.key("Return")
            self.assertTrue(self.until(lambda: asked and not a.dlss_job, 3))
        self.assertEqual(asked, [(("dlss", "dlssg", "dlssd"), "310.9.1")])
        with patch.object(a, "dlss_state", lambda: state):
            self.assertEqual(str(a.dlss_results[str(g.folder)][1]), t("dlss.done_build", build="310.9.1"))
            self.assertEqual(a._dlss_builds([du.Entry(path=g.folder / "nvngx_dlss.dll", rel="nvngx_dlss.dll",
                                                      family="dlss", version="310.9.1")]),
                             [("310.9.16", False), ("310.9.1", True)])

    def test_a_longer_title_sends_the_link_to_the_next_line(self):
        state = self.dlss_state()
        with patch.object(self.app, "dlss_state", lambda: state), \
                patch.dict(i18n._load("es"), {"title.dlss": "actualizaciones de runtimes"}):
            for dpi, size in ((96, (900, 620)), (144, (1350, 930))):
                self.scale(dpi)
                self.size(*size)
                self.app.set_language("es")
                self.shell.show("dlss", remember=False)
                self.pump(0.05)
                boxes = dict(self.header())
                title, link = boxes["actualizaciones de runtimes"], boxes[t("dlss.check_again")]
                self.assertGreaterEqual(link[1], title[3] - 3)
                self.assertLessEqual(link[2], self.c.winfo_width() - T.px(30))
                for name, box in boxes.items():
                    if name != t("dlss.check_again") and box[3] > link[1] + 3 and box[1] < link[3] - 3:
                        self.assertLessEqual(box[2], link[0], name)

    # ------------------------------------------------------------ the language
    def test_banners_and_the_status_line_follow_the_language(self):
        a = self.app
        a._on_update(("9.9.9", "https://example.invalid"))
        a._on_scanned((list(self.games[:3]), {}))
        n = len([g for g in a.all_games if g.exe])
        self.assertEqual(self.shell.status_text, tn("status.scan_complete", n))
        a.shell.busy(uishell.LiveText(lambda: t("busy.scanning")))
        for code in ("es", "zh-CN", "en"):
            a.set_language(code)
            self.pump(0.05)
            said = self.banner()
            self.assertIn(t("banner.update_out", latest="9.9.9", current=uiapp.update.VERSION).split()[0], said)
            self.assertIn(t("btn.update_now").lower(), said.lower())
            self.assertIn(t("busy.scanning"), self.bottom())
            self.assertEqual(self.shell.status_text, tn("status.scan_complete", n))
        a.shell.busy("")
        a.shell.status("words nobody can say again")
        a.set_language("ru")
        self.assertIn(t("status.ready"), self.bottom())
        self.assertEqual(self.shell.status_text, "ready")

    def test_a_failed_update_and_the_covers_question_are_said_again_too(self):
        a = self.app
        a._on_updfail("no space")
        with patch("core.covers.undecided", return_value=True):
            a._asked_online_art = False
            a.ask_online_art()
        a._crash_shown = False      # a window an earlier test closed may have offered it
        a.offer_crash_report()
        a.set_language("pt-BR")
        said = self.banner()
        for key, args in (("status.update_failed", {"error": "no space"}), ("banner.covers", {}), ("crash.banner", {})):
            self.assertIn(t(key, **args)[:24], said)
        a._crash_shown = False

    def test_the_report_says_what_reportout_says(self):
        for opened in (True, False):
            for cut in (True, False):
                for clip in (True, False):
                    done = SimpleNamespace(opened=opened, cut=cut, clip_ok=clip)
                    i18n.use("en")
                    self.assertEqual(uiapp.App._delivered(done), reportout.line_for(cut, opened, clip, None))

    def no_english(self, *said):
        """None of these is still an English sentence."""
        english = {" ".join(LETTERS.findall(w)).lower() for v in i18n._load("en").values()
                   for w in (v.values() if isinstance(v, dict) else [v]) if len(LETTERS.findall(w)) > 2}
        for text in said:
            self.assertTrue(text)
            self.assertNotIn(" ".join(LETTERS.findall(str(text))).lower(), english, text)

    def test_the_watch_menu_is_in_the_window_s_language(self):
        for code in i18n.LANGS:
            self.app.set_language(code)
            self.app.toggle_watch()
            self.pump(0.05)
            rows = " | ".join(self.texts())
            n = self.app.lookout.count()
            for key, args in (("watch.menu_on", {"n": n}), ("watch.menu_tray", {}), ("watch.menu_note", {})):
                self.assertIn(t(key, **args)[:30], rows, code)
            self.app.toggle_watch()
            self.pump(0.05)

    def test_what_the_watcher_says_is_in_the_window_s_language(self):
        a, g = self.app, self.games[0]
        for code in i18n.LANGS:
            a.set_language(code)
            for action, word in (("installing", t("busy.installing")), ("autopilot", "autopilot"),
                                 ("updating", t("busy.updating")), ("", t("watch.another_job"))):
                a.busy, a.action = True, action
                a.try_next(g, "optiscaler")
                self.assertIn(word, self.shell.status_text)
                self.assertTrue(self.shell.status_text.startswith(t("watch.busy_try").split("{")[0]))
            a.busy, a.action = False, ""
            with patch.object(a, "open_game", lambda g: (setattr(a, "game", g), setattr(a, "support", None))), \
                    patch.object(a, "TRY_WAIT", 0.0):
                a.try_next(g, "optiscaler")
                self.pump(0.3)
                self.assertEqual(self.shell.status_text, t(
                    "watch.slow_try", game=g.name, route=community.route_name("optiscaler")))
                a.check_game(g)
                self.pump(0.3)
                self.assertEqual(self.shell.status_text, t("watch.slow_check", game=g.name))
            a.busy = True
            with patch.object(self.root, "after"):
                a.quit()
            a.busy, a._quit_pending = False, False
            self.assertEqual(self.shell.status_text, t("watch.closing"))
        a.game = None

    # ------------------------------------------------------------ the DLSS files page
    def finish(self, g, what, rep):
        a = self.app
        a.busy, a.action, a.dlss_job = True, "dlss", str(g.folder)
        with patch.object(du, "save_cache"), patch.object(a, "dlss_state", lambda: {"games": {}}):
            a._on_dlssdone((str(g.folder), what, rep, None))
        self.assertFalse(a.busy)
        return a.dlss_results[str(g.folder)][1]

    def test_a_dlss_job_s_result_is_in_the_window_s_language_and_changes_with_it(self):
        a, g = self.app, self.games[0]
        folder = str(g.folder)
        file = "DLSS"
        cases = (
            ("update", du.Report(done=["DLSS 3.7.0  ->  310.9.16"]), lambda: t("dlss.done_update")),
            ("restore", du.Report(done=["DLSS"]), lambda: t("dlss.done_restore")),
            ("update", du.Report(), lambda: t("dlss.done_nothing")),
            ("update", du.Report(skipped=[f"{file}: 310.9.16 is current"]),
             lambda: t("dlss.eng_current", file=file, version="310.9.16")),
            ("update", du.Report(refused=du.R_OFFLINE, error=t_in("en", "dlss.eng_offline")),
             lambda: t("dlss.eng_offline")),
            ("restore", du.Report(refused=du.R_RUNNING, error=t_in("en", "dlss.eng_running", exe="Game.exe")),
             lambda: t("dlss.eng_running", exe="Game.exe")),
            ("update", du.Report(done=["DLSS 3.7.0  ->  310.9.16"], error=f"{folder} is full"),
             lambda: t("dlss.done_part", files="DLSS 3.7.0", why=t("dlss.game_folder") + " is full")))
        for what, rep, want in cases:
            a.set_language("en")
            self.finish(g, what, rep)
            for code in i18n.LANGS:
                a.set_language(code)
                self.assertEqual(a.dlss_results[folder][1], want())
                self.assertEqual(self.shell.status_text, f"Game 000: {want()}")

    def test_the_english_results_read_as_they_did(self):
        g = self.games[0]
        self.assertEqual(self.finish(g, "update", du.Report(done=["x  y"])), "updated")
        self.assertEqual(self.finish(g, "restore", du.Report(done=["x  y"])), "the game's own files are back")
        self.assertEqual(self.finish(g, "update", du.Report()), "nothing to change")
        self.assertEqual(self.finish(g, "update", du.Report(notes=["a note"], skipped=["b"])), "a note")
        self.assertEqual(self.finish(g, "update", du.Report(done=["DLSS 1  2"], error=f"{g.folder}\\x.dll is held")),
                         "DLSS 1 updated; x.dll is held")

    def test_what_the_dlss_page_says_while_it_waits(self):
        a, g = self.app, self.games[0]
        for code in i18n.LANGS:
            a.set_language(code)
            a.busy = True
            a.dlss_scan()
            self.assertEqual(self.shell.status_text, t("dlss.wait_job_scan"))
            self.assertFalse(a._dlss_can_start())
            self.assertEqual(self.shell.status_text, t("dlss.wait_job"))
            a.busy = False
            with patch.object(a, "scanning", True), patch.object(a, "_dlss_after_library"):
                a.dlss_scan()
            self.assertEqual(self.shell.status_text, t("dlss.wait_library"))
            for held, key in ((True, "dlss.hold_on"), (False, "dlss.hold_off")):
                a.dlss_toggle_hold(g)
                self.assertEqual(du.held(g), held)
                self.assertEqual(self.shell.status_text, t(key, game=g.name))

    def test_the_question_before_update_all_counts_in_the_window_s_language(self):
        a = self.app
        state = self.dlss_state(7)
        for code in i18n.LANGS:
            a.set_language(code)
            with patch.object(a, "dlss_state", lambda: state), \
                    patch.object(self.shell, "ask", return_value=False) as ask:
                a.dlss_update_all()
            self.assertIn(tn("pc.and_more", 3), ask.call_args.args[1])
        a.dlss_batch, a.dlss_queue = {"done": 2, "failed": ["Game 004"]}, []
        self.finish(self.games[0], "update", du.Report(done=["x  y"]))
        for code in i18n.LANGS:
            a.set_language(code)
            self.assertEqual(self.shell.status_text,
                             tn("dlss.batch_done", 3) + tn("dlss.batch_failed", 1, games="Game 004"))

    def test_the_engines_still_print_the_lines_that_are_translated(self):
        """from_engine() knows a line by its English text: one the engine no
        longer prints would come up in English again, and nobody would see it."""
        put_together = {"dlss.eng_mod", "dlss.eng_tool", "dlss.eng_outside", "dlss.eng_full_same", "dlss.eng_no_write",
                        "dlss.eng_whole", "dlss.eng_whole_but", "dlss.eng_not_whole", "dlss.eng_whole_held"}
        for keys, modules in ((ctl_dlss.ENGINE_SAYS, ("dlssupdate.py",)),
                              (ctl_library.SCAN_SAYS, ("games.py", "emulators.py")),
                              (ctl_pc.LOG_SAYS, ("installer.py", "putback.py", "dlssupdate.py", "ui/ctl_pc.py",
                                                 "ui/remixpage.py"))):
            printed = engine_lines(*modules)
            for key in set(keys) - put_together:
                line = re.sub(r"\{\w+\}", "{}", t_in("en", key))
                # "needs " + ", ".join(...): the last field may be added behind the text
                self.assertTrue({line, line.removesuffix("{}")} & printed, key)

        # the ones made of two pieces, from the engine itself
        folder = prefs.FILE.parent
        self.assertIn("{}: {} - left as it is", engine_lines("dlssupdate.py"))
        with patch("tempfile.NamedTemporaryFile", side_effect=PermissionError(13, "Permission denied")):
            refused = du._probe_write(folder)
        full = du._full(folder, 5 << 20)
        want = {f"DLSS: {words} - left as it is": f"dlss.eng_{kind}" for kind, words in du.ORIGIN.items()}
        want.update({refused: "dlss.eng_no_write", full: "dlss.eng_full", f"{full} Nothing was changed.":
                     "dlss.eng_full_same"})
        for head, rest, key in ((installer.PUT_BACK_HEAD, "{} as it was.", "whole"),
                                (installer.PUT_BACK_HEAD, "{}, but without {} - install it again.", "whole_but"),
                                (installer.PUT_BACK_STUCK, "{}. Close the game and try again; what is missing is kept in "
                                 "{}.", "not_whole"),
                                (installer.PUT_BACK_STUCK, "{}: another program is using {}. Close it and try again.",
                                 "whole_held")):
            self.assertIn(rest, engine_lines("installer.py"))
            want[rest.replace("{}", head, 1).replace("{}", "x.dll")] = f"dlss.eng_{key}"
        for line, key in want.items():
            i18n.use("en")
            self.assertEqual(uishell.from_engine(line, (key,)), line)
            i18n.use("ru")
            said = uishell.from_engine(line, ctl_dlss.ENGINE_SAYS)
            self.assertNotEqual(said, line)
            self.assertEqual(said, uishell.from_engine(line, (key,)))

    def test_why_another_route_is_offered_is_in_the_window_s_language(self):
        said = set()
        for name in ("3 nothing of ours loaded", "4 the game refused the hook", "5 loaded, the feed never got going",
                     "8 the add-on crashed", "9 the model refused"):
            with patch.object(verdicts, "stage", return_value=(name, "")):
                line = verdicts.why_next("", "renodx")
            i18n.use("en")
            self.assertEqual(drawn(line), line)
            i18n.use("es")
            said.add(drawn(line))
            self.assertNotIn(line, said)
        self.assertEqual(len(said), 5)

    # ------------------------------------------------------------ the library
    def test_the_scan_says_what_it_reads_in_the_window_s_language(self):
        a = self.app
        lines = {"Scanning Steam...": ("scan.store", {"store": "Steam"}),
                 "Inspecting games... 3/12: Half-Life 2: Episode One": (
                     "scan.inspecting", {"n": 3, "of": 12, "game": "Half-Life 2: Episode One"}),
                 "Inspecting a new game: Portal": ("scan.new_game", {"game": "Portal"}),
                 "Looking for emulators: D:\\Emu": ("scan.emulators", {"folder": "D:\\Emu"}),
                 "Epic could not be read: OSError": ("scan.store_failed", {"store": "Epic", "why": "OSError"}),
                 "a line nobody knows": None}
        for code in i18n.LANGS:
            a.set_language(code)
            for line, key in lines.items():
                a._on_scan(line)
                want = (t(key[0], **key[1]) if key else line).lower()
                self.assertEqual(self.shell.busy_text, want)
                if code == "en":
                    self.assertEqual(want, line.lower())
        self.shell.busy("")

    def test_a_scan_that_stopped_says_so_in_the_window_s_language(self):
        a = self.app
        for text, key, args in (("Traceback\nOSError: x", "lib.scan_stopped", {}),
                                ("rate limited", "lib.scan_stopped_why", {"why": "rate limited"})):
            a.set_language("en")
            with patch.object(a, "offer_crash_report"):
                a._on_scanfail(text)
            for code in i18n.LANGS:
                a.set_language(code)
                self.pump(0.02)
                self.assertEqual(a.scan_failed, t(key, **args))
                self.assertTrue(any(a.scan_failed[:12] in x for x in self.texts()), code)

    def test_pictures_and_the_folder_dialog(self):
        a, g = self.app, self.games[0]
        for code in i18n.LANGS:
            a.set_language(code)
            for kind in ("cover", "hero", "logo"):
                with patch("tkinter.filedialog.askopenfilename", return_value="") as ask:
                    a.choose_picture(g, kind)
                self.assertEqual(ask.call_args.kwargs["title"], t("lib.file." + kind, game=g.name))
                self.assertEqual(ask.call_args.kwargs["filetypes"][0][0], t("lib.file_types"))
                a._on_picture((g.name, kind, ""))
                self.assertEqual(self.shell.status_text, t("lib.set." + kind, game=g.name))
            a._on_picture((g.name, "", ""))
            self.assertEqual(self.shell.status_text, t("lib.set.auto", game=g.name))
            with patch.object(self.shell, "error") as error:
                a._on_picture((g.name, "cover", "not a picture"))
            error.assert_called_once_with(t("lib.pic_not_used"), "not a picture")
            with patch("tkinter.filedialog.askdirectory", return_value="") as ask:
                a.pick_folder()
            self.assertEqual(ask.call_args.kwargs["title"], t("add.pick_title"))

    def test_a_folder_of_games_lists_them_all(self):
        a, before = self.app, list(self.app.all_games)
        self.addCleanup(lambda: (a.all_games.__setitem__(slice(None), before), prefs.set_("hidden_games", []),
                                 setattr(a, "_hidden_cache", None), a.refresh("library")))
        new = [replace(before[0], name=x, folder=Path(f"C:/Games/{x}"), exe=Path(f"C:/Games/{x}/{x}.exe"),
                       source="Manual") for x in ("Black Ice", "Bayonetta")]
        a.set_hidden(before[1], True)
        with patch.object(ctl_library, "remember_manual") as remember, patch.object(a, "remember_library") as saved, \
                patch.object(a, "_read_rows") as read:
            a._on_picked(("C:/Games", [*new, replace(before[1]), before[2]], None))
            self.pump(0.05)
            self.assertEqual([c.args[0] for c in remember.call_args_list], [g.folder for g in new])
            self.assertEqual(read.call_args_list[0].args[0], new)
            self.assertEqual(a.all_games, new + before)
            self.assertNotIn(str(before[1].folder), a.hidden())
            self.assertEqual(self.shell.page.name, "library")
            saved.assert_called_once()       # before the rows, which can take a while
            for code in i18n.LANGS:
                a.set_language(code)
                self.assertEqual(self.shell.status_text, tn("status.added_n", 2))
            # every one of them is there already
            a._on_picked(("C:/Games", [replace(g) for g in new], None))
            self.assertEqual(a.all_games, new + before)
            with patch.object(self.shell, "error") as error:
                a._on_picked(("C:/Games", [replace(new[0], exe=None)], None))
                a._on_picked(("C:/Games", None, None))
            self.assertEqual(error.call_count, 2)

    def test_a_hidden_game_comes_back_when_its_folder_is_added(self):
        a, before = self.app, list(self.app.all_games)

        def back():
            a.all_games[:] = before
            for key in ("hidden_games", ctl_library.MANUAL_KEY):
                prefs.set_(key, [])
            a._hidden_cache = None
            a.refresh("library")
        self.addCleanup(back)
        ice, bay = (replace(before[0], name=x, folder=Path(f"C:/Games/{x}"), exe=Path(f"C:/Games/{x}/{x}.exe"),
                            source="Manual") for x in ("Black Ice", "Bayonetta"))
        # hidden, and out of the list since its drive was away
        prefs.set_("hidden_games", [str(bay.folder)])
        a._hidden_cache = None
        with patch.object(library, "save"), patch.object(a, "_read_rows"):
            a._on_picked(("C:/Games", [ice, bay], None))
        self.assertNotIn(str(bay.folder), a.hidden())
        self.assertEqual({Path(f) for f in prefs.get(ctl_library.MANUAL_KEY)}, {ice.folder, bay.folder})

    def test_the_card_of_a_split_folder_gives_way_to_its_games(self):
        a, before = self.app, list(self.app.all_games)

        def back():
            a.all_games = before
            a._recheck.clear()
            prefs.set_(ctl_library.MANUAL_KEY, [])
            a._names_cache = None
            a.refresh("library")
        self.addCleanup(back)
        shelf = Path("C:/Games")
        ice, bay = (replace(before[0], name=x, folder=shelf / x, exe=shelf / x / f"{x}.exe", source="Manual")
                    for x in ("Black Ice", "Bayonetta"))
        for split in (False, True):
            with self.subTest(split=split):
                # listed by the scan, with a program the person chose
                known = replace(bay, source="Folder", exe=bay.folder / "BayonettaDX.exe", api="?")
                a.all_games = [replace(bay if split else ice, folder=shelf), known, *before]
                # the only row there is: without one the library was not saved
                rows = {(str(known.folder), str(known.exe)): next(r for r in a._rows.values() if r)}
                with patch.object(library, "save") as save, patch.object(a, "_read_rows"), \
                        patch.object(a, "_rows", rows), patch.object(a, "_add_several"), \
                        patch.object(library, "FILE", Path(__file__)):
                    a._on_picked((str(shelf), [ice, bay], [(known, replace(known, api="DX9"))] if split else None))
                self.assertEqual([g.folder for g in a.all_games if shelf in (g.folder, g.folder.parent)],
                                 [bay.folder] if split else [shelf, bay.folder])
                # what was chosen for the card is there before a page reads it
                self.assertIn(known, a.all_games)
                self.assertEqual((known.api, known.source), ("DX9" if split else "?", "Folder"))
                self.assertEqual(bool(rows), not split)
                self.assertEqual([shelf in [g.folder for g in c.args[0]] for c in save.call_args_list],
                                 [False] if split else [])

    def test_a_folder_added_again_gives_its_choices_to_the_game_on_its_card(self):
        """The whole way, with real files: the dialog, the reading, the cards."""
        from test_aio_fix_library import program
        import tempfile
        from tkinter import filedialog
        a, before = self.app, list(self.app.all_games)
        tmp = tempfile.TemporaryDirectory(prefix="aio_pages_")
        self.addCleanup(tmp.cleanup)
        shelf = Path(tmp.name).resolve() / "Games"

        def back():
            a.all_games = before
            a._recheck.clear()
            prefs.set_(ctl_library.MANUAL_KEY, [])
            a._names_cache = None
            a.refresh("library")
        self.addCleanup(back)
        for name in ("Alpha", "Beta"):
            program(shelf / name / f"{name}.exe", 4000)
        prefs.set_(ctl_library.MANUAL_KEY, [str(shelf)])
        games.set_api_override(shelf, "DX9")
        # its card shows Beta; a reading now would show Alpha
        card = games.Game("Games", shelf, exe=shelf / "Beta" / "Beta.exe", source="Manual", exe_from="file")
        beta = games.enrich(games.Game("Beta", shelf / "Beta", source="Folder"))
        self.assertNotEqual(beta.api, "DX9")
        a.all_games = [card, beta, *before]
        got = []
        with patch.object(filedialog, "askdirectory", lambda **k: shelf.as_posix()), \
                patch.object(a.q, "put", got.append), patch.object(library, "save"), \
                patch.object(a, "_read_rows"):
            a.pick_folder()
            until = time.monotonic() + 20
            while not got and time.monotonic() < until:
                time.sleep(0.02)
            (kind, payload), = got
            self.assertEqual(kind, "picked")
            a._on_picked(payload)
        self.assertEqual({g.name: (g.folder.name, g.api == "DX9", g.source) for g in a.all_games
                          if shelf in (g.folder, g.folder.parent)},
                         {"Alpha": ("Alpha", False, "Manual"), "Beta": ("Beta", True, "Folder")})
        self.assertEqual(prefs.get(ctl_library.MANUAL_KEY), [str(shelf / "Alpha")])
        games.set_api_override(shelf / "Beta", None)

    def test_two_that_show_one_program_when_read_again_are_one_card(self):
        a, before = self.app, list(self.app.all_games)
        self.addCleanup(lambda: (setattr(a, "all_games", before), a.refresh("library")))
        own = replace(before[0], name="Bayonetta", folder=Path("C:/Games/Bayonetta"),
                      exe=Path("C:/Games/Bayonetta/Bayonetta.exe"), source="Manual", emu=None)
        a.all_games = [replace(own, folder=Path("C:/Games")), own, *before]
        with patch.object(library, "save"):
            a._on_rechecked((a._recheck_id, {}, ["C:/Games"]))
        self.assertEqual([g.folder for g in a.all_games if g.exe == own.exe], [own.folder])

    def test_a_game_picked_by_a_folder_inside_it_stays_where_it_is(self):
        a, before = self.app, list(self.app.all_games)
        self.addCleanup(lambda: (a.all_games.__setitem__(slice(None), before), a.refresh("library")))
        listed = replace(before[0], name="MyGame", folder=Path("C:/Stuff/MyGame"),
                         exe=Path("C:/Stuff/MyGame/Binaries/Win64/MyGame.exe"), source="Manual")
        a.all_games.insert(0, listed)
        with patch.object(ctl_library, "remember_manual") as remember, patch.object(a, "open_game") as opened:
            a._on_picked((str(listed.exe.parent), [replace(listed, folder=listed.exe.parent)], None))
        remember.assert_not_called()
        opened.assert_called_once_with(listed)
        self.assertEqual(listed.folder, Path("C:/Stuff/MyGame"))

    def test_the_library_is_saved_while_games_are_still_read(self):
        """One added while another was read was gone when the window closed;
        what is not read yet is read again on the next start."""
        a = self.app
        g = next(x for x in a.all_games if x.exe)
        self.addCleanup(a._recheck.discard, str(g.folder))
        a._recheck.add(str(g.folder))
        for rows in ({("a", "b"): False}, {}):
            with patch.object(library, "save") as save, patch.object(a, "_rows", rows):
                a.remember_library()
            self.assertIn(str(g.folder), save.call_args.args[4])

    def test_the_history_and_my_pc_are_in_the_window_s_language(self):
        a = self.app
        lines = [("driver", "Upscaling model: K", {"option": "sr_preset", "choice": "k"}),
                 ("driver", "Best picture", {"goal": "picture"}), ("windows", "x", {"option": "admin", "choice": "on"}),
                 *(("undo", re.sub(r"\{\w+\}", "7", t_in("en", key)), {}) for key in ctl_pc.LOG_SAYS)]
        item = putback.Item(putback.DRIVER, "Game 000", r"C:\x.exe", "Upscaling model, Frame cap", keys=["sr_preset", "fps_cap"])
        with patch.object(ledger, "history", lambda: [dict(more, kind=k, text=x, game="", at=1) for k, x, more in lines]):
            i18n.use("en")
            english = [r["text"] for r in a.pc_history()]
            self.assertEqual(english[3:], [x for _k, x, _m in lines[3:]])
            for code in i18n.LANGS:
                if code == "en":
                    continue
                i18n.use(code)
                said = [r["text"] for r in a.pc_history()]
                self.assertEqual([x for x, y in zip(said, english) if x == y], [], code)
                self.no_english(*said, a.pc_item_detail(item), a.pc_item_words(putback.Item(putback.MOD, "", "")))

    def test_words_are_measured_as_they_are_drawn_on_every_monitor(self):
        """The same pixels are another point size on a monitor with another
        scale, and Tk remembers the first."""
        for dpi in (120, 96, 144, 96, 120):
            self.scale(dpi)
            for font in (T.mono(9), T.mono(10, True), T.label(11), T.label(12), T.display(34)):
                item = self.c.create_text(0, 0, text="clear shader caches", font=font, tags=("page",))
                x1, _y, x2, _y2 = self.c.bbox(item)
                self.assertAlmostEqual(T.width("clear shader caches", font), x2 - x1, delta=3, msg=(dpi, font))
        self.c.delete("page")

    def test_my_pc_says_when_the_list_of_changed_settings_cannot_be_read(self):
        a = self.app
        item = putback.Item(putback.FILES, "Game 000", str(self.games[0].folder), "nvngx_dlss.dll", self.games[0])
        for items in ([], [item]):
            for bad in (ledger.problem(), "changes.json is damaged: x"):
                with patch.object(a, "pc_load"), patch.multiple(a, pc_items=items, pc_record=bad, pc_checks=[]):
                    self.shell.show("pc")
                    a.refresh("pc")
                    self.pump(0.05)
                    said = " ".join(self.c.itemcget(i, "text") for i in self.c.find_withtag("page")
                                    if self.c.type(i) == "text")
                self.assertEqual("changes.json is damaged" in said and str(ledger.path())[:3] in said, bool(bad))
                self.assertEqual(t("pc.no_changes") in said, not bad and not items)
                self.assertEqual(t("pc.ready") in said, not bad)

    def test_a_line_that_was_cut_has_a_tip_with_all_of_it(self):
        tips = {}
        with patch.object(self.k, "tip", lambda tag, text: tips.update({tag: text})):
            short = self.k.line(0, 0, "short", 400, tags=("page",))
            long = self.k.line(0, 0, "a much longer line " * 9, 120, tags=("page",))
        self.assertEqual(list(tips.values()), ["a much longer line " * 9])
        self.assertIn(list(tips)[0], self.c.gettags(long))
        self.assertEqual((self.c.itemcget(short, "text"), self.c.itemcget(long, "text")[-1]), ("short", "\u2026"))
        self.c.delete(short, long)

    # ------------------------------------------------------------ many games
    def test_hiding_many_games_is_one_write_and_one_redraw(self):
        a = self.app
        a.picked = {str(g.folder) for g in self.games[:100]}
        with patch.object(prefs, "set_") as write, patch.object(a, "refresh") as draw:
            a.hide_picked()
        self.assertEqual(([c.args[0] for c in write.call_args_list], draw.call_count, len(a.hidden())),
                         (["hidden_games"], 1, 100))
        a._hidden_cache = None

    def test_only_the_dlss_rows_near_the_view_are_drawn(self):
        a = self.app
        a.dlss_data = self.dlss_state(len(self.games))
        self.addCleanup(setattr, a, "dlss_data", None)
        self.shell.show("dlss")
        self.pump(0.1)
        page = self.shell.page

        def drawn():
            return [i for i, row in enumerate(page.list) if row["drawn"]]
        self.assertEqual(len(page.list), len(self.games))
        self.assertLess(len(drawn()), 40)
        self.c.yview_moveto(1.0)
        page.scrolled()
        self.pump(0.05)
        self.assertIn(len(self.games) - 1, drawn())
        self.assertNotIn(20, drawn())
        self.assertLess(len(drawn()), 60)

    def test_a_running_job_keeps_the_bottom_line(self):
        a = self.app
        a.busy, a.action = True, "installing"
        self.shell.busy("installing into Game 001")
        a._side_line("reading Game 002")
        self.assertIn("Game 001", self.bottom())
        a.busy = False
        a._side_line("reading Game 002")
        self.assertIn("Game 002", self.bottom())
        self.shell.busy("")

    def test_the_search_field_is_as_empty_as_the_filter(self):
        a = self.app
        a.query = "zzz"
        self.shell.show("library", remember=False)
        self.pump(0.05)
        a.query = ""
        self.shell.show("dlss")
        self.shell.show("library", remember=False)
        self.pump(0.05)
        self.assertEqual([f.entry.get() for f in self.k._widgets.values() if f.entry.get() == "zzz"], [])

    def test_vr_reads_the_games_again_after_a_scan(self):
        page = self.app.vr_page
        page.found, page.looking = {}, False
        page.games_changed()
        self.assertIsNone(page.found)
        page.looking = True                 # an answer about the games of before is on its way
        page.games_changed()
        with patch.object(page, "look", create=True):
            page.got_found({"old": []})
        self.assertNotEqual(page.found, {"old": []})
        page.looking, page.stale, page.found = False, False, None

    def test_update_all_names_the_game_that_failed(self):
        a = self.app
        for code in i18n.LANGS:
            i18n.use(code)
            a._on_updated_all((2, [], 0, "", ["Cold Meridian"]))
            self.assertIn("Cold Meridian", str(self.shell.status_text))

    def test_update_all_is_a_job_with_a_name(self):
        a = self.app
        old, kept = self.games[0], self.games[1]
        seen = []

        def install(g, opt, on_log=None):
            seen.append((a.busy, a.action, a._job_on(self.games[9].install_dir)))
            return SimpleNamespace(warnings=[])
        with patch.object(a, "update_targets", return_value=([old], [kept])), \
                patch.object(installer, "options_from_manifest", return_value=object()), \
                patch.object(installer, "install", install), \
                patch.object(installer, "record_lost", return_value=False), \
                patch.object(self.shell, "ask", return_value=True) as ask, patch.object(a, "dlss_reread"), \
                patch.object(prefs, "set_"):
            for code in i18n.LANGS:
                i18n.use(code)
                a.update_all()
                self.assertEqual((a.busy, a.action), (True, "updating"))
                self.assertIn(t("busy.updating"), self.bottom())
                self.assertTrue(ask.call_args.args[1].endswith(" " + tn("lib.left_ac", 1)))
                self.assertTrue(self.until(lambda: not a.busy))
                self.assertEqual(a.action, "")
                self.assertEqual(self.shell.status_text, tn("lib.updated_n", 1) + tn("lib.updated_left", 1))
        self.assertEqual(seen, [(True, "updating", "update all")] * len(i18n.LANGS))
        self.assertEqual(a._job_on(old.install_dir), "")

    def test_update_all_with_nothing_to_do_and_a_record_that_was_lost(self):
        a = self.app
        for code in i18n.LANGS:
            i18n.use(code)
            with patch.object(a, "update_targets", return_value=([], self.games[:2])):
                a.update_all()
            self.assertEqual(self.shell.status_text, t("lib.none_updated", left=tn("lib.left_ac", 2)))
            self.assertFalse(a.busy)
            a._on_updated_all((1, [], 0, "Game 007"))
            self.assertEqual(self.shell.status_text, tn("lib.updated_n", 1) + t("lib.updated_stopped", game="Game 007"))
        i18n.use("en")
        with patch.object(a, "update_targets", return_value=([], self.games[:1])):
            a.update_all()
        self.assertEqual(self.shell.status_text, "nothing updated - 1 game with anti-cheat is left for you to update "
                                                 "from its own page.")
        a._on_updated_all((2, [], 1, "X"))
        self.assertEqual(self.shell.status_text, "updated 2 games - stopped at X: no record could be saved - 1 with "
                                                 "anti-cheat left for you")

    def test_another_job_without_a_folder_is_not_taken_for_update_all(self):
        a = self.app
        a.busy, a.action = True, ""
        self.assertEqual(a._job_on(self.games[0].install_dir), "")

    # ------------------------------------------------------------ Remix and VR
    def test_every_word_about_a_remix_project_has_its_key(self):
        en = i18n._load("en")
        used = set()
        for m in remixlist.MODS + remixlist.BUILT_IN:
            for key, text in ((f"remix.note.{m.key}", m.note), (f"remix.mod.{m.key}", m.mod)):
                if key in en:
                    self.assertEqual(en[key], text, key)
                    used.add(key)
            # a name with a version in it is the same everywhere
            if m.note and m.note != "NewDark 1.27":
                self.assertIn(f"remix.note.{m.key}", en, m.note)
            if m in remixlist.BUILT_IN:
                self.assertIn(f"remix.mod.{m.key}", en, m.mod)
        self.assertEqual({k for k in en if k.startswith(("remix.note.", "remix.mod."))} - used, set())

    def test_the_remix_page_is_in_the_window_s_language(self):
        a, page = self.app, self.app.remix_page
        with patch.object(self.games[0], "name", "Garry's Mod"):
            for code in OTHERS:
                a.set_language(code)
                self.shell.show("remix", remember=False)
                self.pump(0.05)
                said = self.texts()
                for key in ("remix.more_all", "remix.more_notes", "remix.mod.prelude_rtx"):
                    self.assertIn(t(key), said, code)
                self.assertTrue(any(x[:14] == t("remix.note.garry")[:14] for x in said), code)
                self.no_english(*(m[1] or "-" for m in map(page.said, remixlist.MODS) if "NewDark" not in m[1]))

    def test_a_remix_job_says_its_end_in_the_window_s_language(self):
        page = self.app.remix_page
        mod = remixlist.MODS[0]
        for key, n in (("remix.installed", 3), ("remix.removed", 1)):
            i18n.use("en")
            said = uishell.LiveText(lambda key=key, n=n: tn(key, n, game=mod.game))
            page.done((mod, True, said))
            for code in i18n.LANGS:
                self.app.set_language(code)
                self.assertEqual(self.shell.status_text, tn(key, n, game=mod.game))
        with patch.object(self.app, "write") as write:
            page.done((mod, False, "it did not work"))
        write.assert_called_once_with("it did not work", "err")
        page.state.clear()

    def test_the_vr_page_sends_nobody_to_another_project_s_document(self):
        self.shell.show("vr", remember=False)
        self.pump(0.1)
        links = [tag for tag, _k, _l in self.k.controls("link")]
        self.assertTrue(links)
        with patch.object(uiapp.webbrowser, "open") as go:
            for tag in links:
                self.k.press(tag)
            self.pump(0.05)
        self.assertEqual(go.call_count, len(links))
        for call in go.call_args_list:
            self.assertNotIn("DLSS5-Autopilot", call.args[0])

    def test_a_long_name_leaves_the_remix_button_free(self):
        page = self.app.remix_page
        mod = next(m for m in remixlist.MODS if m.installable)
        self.size(910, 640)
        with patch.object(self.games[0], "name", LONG), \
                patch.object(remixlist, "for_library", lambda _g: [(self.games[0], mod)]):
            page.state.clear()
            self.shell.show("remix", remember=False)
            self.pump(0.1)
            button = self.c.bbox(self.k.find("download & install", "button"))
            for i in self.c.find_all():
                if self.c.type(i) == "text" and str(self.c.itemcget(i, "text"))[:12] in (LONG[:12], mod.mod[:12]):
                    self.assertLess(self.c.bbox(i)[2], button[0])


class LiveText(unittest.TestCase):
    def test_words_are_a_string_that_can_be_said_again(self):
        now = ["one"]
        said = uishell.LiveText(lambda: now[0])
        now[0] = "two"
        self.assertEqual((said, uishell.again(said), uishell.again("as it is")), ("one", "two", "as it is"))
        self.assertEqual(uishell.again(uishell.again(said)), "two")


if __name__ == "__main__":
    unittest.main()
