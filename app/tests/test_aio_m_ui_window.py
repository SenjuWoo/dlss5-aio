"""The real window, driven by real clicks and keys in a process of its own.

`python -m unittest` starts one child with a disposable profile and no network
(LOCALAPPDATA is read when core is imported, so the parent's stays out of it);
the child opens the window off the desktop, transparent, and runs `Window*`.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
INSIDE = "DLSS5_AIO_WINDOW_TEST"
sys.path[:0] = [str(ROOT), str(ROOT / "_tools")]


class InItsOwnProcess(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "the window is a Windows one")
    def test_the_window(self):
        with tempfile.TemporaryDirectory(prefix="aio-window-", ignore_cleanup_errors=True) as profile:
            env = dict(os.environ, LOCALAPPDATA=profile, TEMP=profile, TMP=profile, DLSS5_AIO_OFFLINE="1",
                       DLSS5_LANG="en", PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8", **{INSIDE: "1"})
            done = subprocess.run([sys.executable, str(Path(__file__).resolve())], env=env, capture_output=True,
                                  text=True, encoding="utf-8", errors="replace", timeout=240,
                                  creationflags=subprocess.CREATE_NO_WINDOW)
        told = done.stdout + done.stderr
        self.assertEqual(done.returncode, 0, told[-6000:])
        self.assertRegex(told, r"Ran [1-9]\d* tests?")


class Case(unittest.TestCase):
    """One window for every test; each starts on the library, in English."""

    @classmethod
    def setUpClass(cls):
        cls.win = window()
        cls.app, cls.shell = cls.win.app, cls.win.app.shell

    def setUp(self):
        self.shell.kit.close_all()
        self.shell.close_palette()
        self.shell.show("library")
        self.win.spin(0.1)
        self.crashes = []
        self.win.root.report_callback_exception = lambda kind, value, tb: self.crashes.append(repr(value))

    def tearDown(self):
        self.win.spin(0.05)
        self.assertEqual(self.crashes, [], "raised inside the window")

    # ------------------------------------------------------------ reading and pressing
    def texts(self, canvas=None) -> list:
        c = canvas or self.shell.content
        return [str(c.itemcget(i, "text")) for i in c.find_all() if c.type(i) == "text"]

    def labels(self, kind=None) -> list:
        return [label for _tag, _kind, label in self.shell.kit.controls(kind)]

    def click(self, tag, canvas=None, button=1):
        c = canvas or self.shell.content
        c.update_idletasks()
        box = c.bbox(tag)
        self.assertTrue(box, f"{tag} is not drawn")
        top = c.canvasy(0)
        if canvas is None and (box[1] < top or box[3] > top + c.winfo_height()):
            self.shell.scroll_to(max(0, box[1] - c.winfo_height() / 3))
            c.update_idletasks()
        x = int((box[0] + box[2]) / 2 - c.canvasx(0))
        y = int((box[1] + box[3]) / 2 - c.canvasy(0))
        c.event_generate("<Motion>", x=x, y=y)
        c.event_generate(f"<ButtonPress-{button}>", x=x, y=y)
        c.event_generate(f"<ButtonRelease-{button}>", x=x, y=y)
        self.win.spin(0.08)

    def press(self, label: str, kind=None):
        tag = self.shell.kit.find(label, kind)
        self.assertIsNotNone(tag, f"no control {label!r} in {self.labels(kind)}")
        self.click(tag)

    def key(self, handler):
        """A key's own handler. Tk drops a generated key while another program
        has the keyboard, and taking the keyboard is what this must not do."""
        handler(types.SimpleNamespace(widget=self.shell.content, char="", keysym=""))
        self.win.spin(0.2)

    def enter(self, name="Harbor Lights", route=None, options=None, installed=None, **extra):
        """Open a game's page with what the entry worker reads given here."""
        from core import dlss
        a = self.app
        game = next(g for g in a.all_games if g.name == name)
        options = options or [dlss.FEEDER, dlss.NATIVE, dlss.OPTI]
        support = dlss.Support(native_dlss=True, evidence=[], recommended=route or options[0], options=options,
                               reason="")
        record = game.install_dir / "dlss5-autopilot.json"
        if installed:
            record.write_text(json.dumps({"version": 1, "complete": True, "exe": game.exe.name, "path": options[0],
                                          "api": "DX12", "bitness": 64, "files": [], **installed}), encoding="utf-8")
            extra.setdefault("manifest", {"path": options[0], "files": [], **installed})
        else:
            record.unlink(missing_ok=True)
        with patch.object(dlss, "detect", lambda *a_, **k: support):
            a.game = None
            a.open_game(game)
            self.assertTrue(self.win.until(lambda: not a.entering, 10))
        read = {"ac": None, "reengine": False, "shared": "", "dxvk": False, "ok": (True, ""), "seen": None}
        a.q.put(("entered", (game, support, {o: (True, "") for o in options}, {**read, **extra})))
        self.assertTrue(self.win.until(lambda: a.support is support and not a.entering, 6))
        self.win.spin(0.3)
        return game


_window = None


def window():
    """The one window of this process."""
    global _window
    if _window is None:
        import ui_shots
        from core import community, log
        from core.ui import app
        # what the start would ask the network for
        for name in ("check_update", "load_board", "load_shared", "load_catalog"):
            setattr(app.App, name, lambda self, *a, **k: None)
        community.cached = lambda: {}
        community.fetch = lambda *a, **k: {}
        log.start("window test")
        _window = ui_shots.Window("1300x860", made=ui_shots.fixtures(Path(os.environ["LOCALAPPDATA"]) / "games"))
        # the person's clipboard is theirs: this window keeps its own
        root, held = _window.root, []
        root.clipboard_clear = held.clear
        root.clipboard_append = held.append
        root.clipboard_get = lambda: "".join(held)
        _window.scan()
        # no question may wait for an answer nobody gives
        shell = _window.app.shell
        shell.info = shell.error = lambda *a, **k: None
        shell.ask = lambda *a, **k: False
        shell.ask_text = lambda *a, **k: None
    return _window


class WindowPages(Case):
    def test_every_page_draws_in_every_language(self):
        from core import i18n
        kept = os.environ.pop("DLSS5_LANG", None)
        try:
            for code in i18n.LANGS:
                self.app.set_language(code)
                self.assertEqual(i18n.current(), code)
                self.assertEqual(i18n.setting(), code)
                for page in ("library", "dlss", "remix", "vr"):
                    with self.subTest(code=code, page=page):
                        self.shell.show(page)
                        self.win.spin(0.15)
                        self.assertEqual(self.shell.page.name, page)
                        self.assertGreater(len(self.texts()), 3)
                        # a key drawn as itself is a missing word
                        self.assertEqual([x for x in self.texts() + self.texts(self.shell.rail_c)
                                          if re.fullmatch(r"[a-z]+\.[a-z0-9_.]+", x)], [])
                self.assertIn(i18n.t("nav.games").upper(), self.texts(self.shell.rail_c))
        finally:
            if kept is not None:
                os.environ["DLSS5_LANG"] = kept
            self.app.set_language("en")

    def test_the_bar_is_the_navigation(self):
        self.assertEqual([page for page, _glyph, _word in self.shell.RAIL_ITEMS],
                         ["library", "dlss", "remix", "vr", "pc"])
        self.click("nav_vr", self.shell.rail_c)
        self.assertEqual(self.shell.page.name, "vr")
        self.click("nav_vr", self.shell.rail_c, button=3)
        self.assertIsNotNone(self.shell.kit.top())
        self.shell.kit.close_all()
        self.shell.set_rail_hidden("vr", True)
        self.win.spin(0.1)
        self.assertEqual(self.shell.page.name, "library")
        self.assertFalse(self.shell.rail_c.find_withtag("nav_vr"))
        self.shell.set_rail_hidden("vr", False)
        self.assertTrue(self.shell.rail_c.find_withtag("nav_vr"))

    def test_the_bar_fits_at_every_width(self):
        """The name gives way first, then the two sides; the pages never do."""
        words = ["ИГРЫ", "РАНТАЙМЫ", "REMIX", "VR"]
        seen = [self.shell.bar_fit(w, words, ("следит", "помощь")) for w in range(500, 2000, 20)]
        for (name, sides, _pad, _size), (name2, sides2, _p, _s) in zip(seen, seen[1:]):
            self.assertLessEqual((bool(name), bool(sides)), (bool(name2) or bool(name), bool(sides2) or bool(sides)))
        self.assertTrue(seen[-1][0] and seen[-1][1])

    def test_a_button_holds_its_words(self):
        """button_width is what the drawn label needs, so no language's word is cut."""
        from core import i18n
        from core.ui import theme as T
        for code in i18n.LANGS:
            for key in ("btn.install", "btn.uninstall", "btn.install_again", "btn.add_game"):
                label = i18n.t_in(code, key)
                for size in (10, 11):
                    self.assertGreaterEqual(self.shell.kit.button_width(label, "download", size),
                                            T.width(label.upper(), T.mono(size)) + T.px(36))

    def test_status_colours_read_as_ink_on_the_paper_tag(self):
        from core.ui import theme as T

        def light(colour):
            r, g, b = (int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5))
            r, g, b = (c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in (r, g, b))
            return 0.2126 * r + 0.7152 * g + 0.0722 * b
        for name in ("AMBER", "OK", "WARN", "BAD", "UNTRIED"):
            if not hasattr(T, name):
                continue
            ink, paper = light(T.on_paper(getattr(T, name))), light(T.PAPER)
            self.assertGreaterEqual((max(ink, paper) + 0.05) / (min(ink, paper) + 0.05), 4.5, name)


class WindowShell(Case):
    def test_ctrl_k_finds_and_runs_a_row(self):
        for keys in ("<Control-k>", "<Escape>"):
            self.assertTrue(self.win.root.bind(keys))
        self.key(self.shell._ctrl_k)
        self.assertIsNotNone(self.shell.palette)
        self.shell.palette.field.entry.insert(0, "fsr")     # by what is on the page, not by its name
        self.shell.palette._filter()
        self.win.spin(0.1)
        self.shell.palette._enter()
        self.win.spin(0.2)
        self.assertIsNone(self.shell.palette)
        self.assertEqual(self.shell.page.name, "dlss")

    def test_the_palette_lists_what_the_game_page_offers(self):
        from core.ui import palette
        self.enter(installed={"files": ["dxgi.dll", "dlss5-probe.addon64"]})
        rows = palette.matches(self.app.palette_items(), "")
        labels = [row.label for row in rows]
        for want in ("uninstall", "settings"):
            self.assertTrue(any(want in label for label in labels), labels)
        found = palette.matches(self.app.palette_items(), "cold mer")
        self.assertEqual([row.label for row in found], ["Cold Meridian"])

    def test_whats_new_shows_what_this_release_added(self):
        from core import prefs
        from core.i18n import t
        from core.ui import palette
        prefs.set_("whats_new", "")
        self.app._whats_new_start(upgraded=False)      # a first start: nothing is new to it
        self.assertEqual((self.shell.whats_new, prefs.get("whats_new")), (None, palette.WHATS_NEW))
        prefs.set_("whats_new", "")
        self.app._whats_new_start(upgraded=True)
        self.win.spin(0.2)
        texts = self.texts()
        for part in ("driver", "build", "probe", "bench", "worked", "diag", "repair", "pc", "keep", "lang"):
            self.assertIn(t(f"whatsnew.{part}"), texts)
        self.key(self.shell._escape)
        self.assertIsNone(self.shell.whats_new)
        self.app._whats_new_start(upgraded=True)       # once is enough
        self.assertIsNone(self.shell.whats_new)

    def test_help_has_every_row_and_each_does_something(self):
        rows = self.app.help_rows()
        ids = [row[0] for row in rows]
        self.assertEqual(len(ids), len(set(ids)))
        for _id, label, command, _key in rows:
            self.assertTrue(label and callable(command))

    def test_size_and_position_come_back(self):
        from core import prefs
        from core.ui import shell

        class Root:
            def __init__(self, state, geometry):
                self._state, self._geometry = state, geometry

            def state(self):
                return self._state

            def geometry(self, new=None):
                self._geometry = new or self._geometry
                return self._geometry

            def winfo_vrootx(self):
                return 0
            winfo_vrooty = winfo_vrootx

            def winfo_vrootwidth(self):
                return 2560

            def winfo_vrootheight(self):
                return 1440

        def close(state, geometry):
            shell.Shell.remember_window(types.SimpleNamespace(root=Root(state, geometry)))

        def open_again():
            root = Root("withdrawn", "1x1+0+0")
            return self.win.restore(root, 2560, 1440), root.geometry()
        prefs.set_("window", None)
        self.assertEqual(open_again(), (True, "1x1+0+0"))                  # nothing remembered: maximised
        close("normal", "1200x800+300+200")
        self.assertEqual(open_again(), (False, "1200x800+300+200"))
        close("zoomed", "2560x1440+0+0")
        self.assertEqual(open_again(), (True, "1200x800+300+200"))         # and the size under it is kept
        close("iconic", "160x28+0+0")
        self.assertEqual(open_again(), (True, "1200x800+300+200"))
        close("normal", "1200x800+5000+200")                               # that screen is gone
        self.assertEqual(open_again(), (False, "1200x800"))
        prefs.set_("window", {"w": "wide"})
        self.assertEqual(open_again()[0], True)

    def test_a_new_driver_is_said_once_with_what_it_changes(self):
        from core import community, drivernote, gpu, prefs
        prefs.set_(drivernote.PREF_KEY, "616.56")
        lines = ["Game A: the feeder route worked in 4 of 18 shared results on 616.64"]
        with patch.object(gpu, "driver_version", lambda *a, **k: "616.64"), \
                patch.object(community, "cached", lambda: {"games": {"a.exe": {}}}), \
                patch.object(drivernote, "driver_change_notes", lambda *a, **k: lines):
            self.app._driver_note_tick()
            self.assertTrue(self.win.until(lambda: "show it" in self.labels(), 10), self.texts())
        self.assertIn(lines[0], self.shell.log_text.get("1.0", "end"))
        self.assertEqual(prefs.get(drivernote.PREF_KEY), "616.64")


class WindowGame(Case):
    PROBED = {"files": ["dxgi.dll", "dlss5-probe.addon64"]}

    def test_repair_after_a_game_update(self):
        from core import installer
        offer = {"offer": True, "text": "The game updated and took dxgi.dll out."}
        game = self.enter(installed=self.PROBED, updated=offer)
        self.assertIn(offer["text"], " ".join(self.texts()))
        ran = []
        with patch.object(installer, "repair", lambda g, **k: ran.append(g) or installer.Report()):
            self.press("put our files back")
            self.assertTrue(self.win.until(lambda: ran and not self.app.busy))
        self.assertEqual(ran, [game])

    def test_back_to_what_worked(self):
        from core import installer
        game = self.enter(installed=self.PROBED, worked=True)
        self.assertFalse(self.app.rollback_offer())
        self.app.result = {"kind": "diagnosis", "ok": False, "ran": True, "findings": [],
                           "title": "It started, then the game crashed"}
        self.shell.redraw()
        self.win.spin(0.1)
        ran = []
        with patch.object(installer, "rollback", lambda g, *a, **k: ran.append(g) or installer.Report()), \
                patch.object(installer, "rollback_check", lambda g: {"ok": True, "text": "the versions that worked"}), \
                patch.object(self.shell, "ask", lambda *a, **k: True):
            self.press("go back to what worked")
            self.assertTrue(self.win.until(lambda: ran and not self.app.busy))
        self.assertEqual(ran, [game])

    def test_a_cards_mark_is_above_its_plate(self):
        """The mark is drawn before the plate, which covered it on every answer."""
        from core.ui import theme as T
        self.enter(installed=self.PROBED)
        for ok, words, mark in ((False, "It started, then the game crashed - see below.", "cross"), (True, "Working.", "check")):
            self.app.result = {"kind": "diagnosis", "ok": ok, "ran": True, "findings": [], "title": words}
            self.shell.redraw()
            self.win.spin(0.1)
            c = self.shell.content
            title = next(i for i in c.find_all() if c.type(i) == "text" and c.itemcget(i, "text") == words)
            x, y = c.bbox(title)[0] - T.px(20), c.bbox(title)[1] + T.px(8)
            top = c.find_overlapping(x - T.px(10), y - T.px(4), x + T.px(4), y + T.px(4))[-1]
            self.assertEqual((c.type(top), c.itemcget(top, "text") if c.type(top) == "text" else ""),
                             ("text", T.GLYPH[mark]))

    def test_a_toast_keeps_its_corner_when_a_banner_opens(self):
        c = self.shell.content
        self.shell.toast("a title", "some words", actions=[("open", lambda: None, True)], timeout=0)
        self.win.spin(0.6)
        before = c.winfo_height() - (c.bbox("toast")[3] - c.canvasy(0))
        height = c.winfo_height()
        self.shell.banner("test", "a line across the top")
        self.win.spin(0.4)
        self.assertLess(c.winfo_height(), height)
        self.assertAlmostEqual(c.winfo_height() - (c.bbox("toast")[3] - c.canvasy(0)), before, delta=2)
        self.shell.unbanner("test")
        self.shell._toast_out()
        self.win.spin(0.4)

    def test_apply_what_worked_for_others(self):
        from core import dlss
        game = self.enter()
        self.app.others, self.app.others_for = [(dlss.FEEDER, 7, 10)], str(game.install_dir)
        self.app._worked = {dlss.FEEDER: ({"preset": 10}, 7, 10)}
        self.shell.redraw()
        self.win.spin(0.1)
        self.press("apply what worked (7 of 10)")
        self.assertEqual(self.app.settings["preset"], 10)
        self.assertIsNone(self.shell.kit.find("apply what worked"))

    def test_a_settings_code_goes_out_and_comes_back(self):
        from core import dlss
        self.enter()
        self.app.set_setting("preset", 11)
        self.app.copy_code()
        code = self.win.root.clipboard_get()
        self.app.reset_settings()
        self.assertNotEqual(self.app.settings["preset"], 11)
        self.app.paste_code(code)
        self.assertEqual((self.app.route, self.app.settings["preset"]), (dlss.FEEDER, 11))
        before = dict(self.app.settings)
        self.app.paste_code("not a code")
        self.assertEqual(self.app.settings, before)

    def test_the_benchmark_asks_the_probe_and_can_be_stopped(self):
        from core import benchmark
        asked = []
        beat = {"presents": 5400, "effect_frames": 5300, "techniques_enabled": ["dlss5_feed.fx:Feed"]}
        self.enter(installed=self.PROBED, probe=beat)
        with patch.object(benchmark, "request", lambda d, exe, s: asked.append(s) or 1700000100), \
                patch.object(benchmark, "cancel", lambda d, exe: asked.append("cancel") or True):
            self.press("benchmark 60 s")
            self.press("stop benchmark")
        self.assertEqual(asked, [60, "cancel"])
        # an install without the probe has nothing to ask
        self.enter(installed={"files": ["dxgi.dll"]})
        self.assertIsNone(self.shell.kit.find("benchmark 60 s"))

    def test_launch_arguments_are_kept_for_the_game(self):
        from core import prefs
        game = self.enter()
        with patch.object(self.shell, "ask_text", lambda *a, **k: "-dx12 -novid"):
            self.app.edit_launch_args()
        self.assertEqual(prefs.launch_args(game.install_dir), "-dx12 -novid")
        self.assertEqual(self.app.launch_args(), "-dx12 -novid")
        self.app.copy_launch("line")
        self.assertIn("-dx12 -novid", self.win.root.clipboard_get())

    def test_the_game_goes_to_steam_with_its_arguments(self):
        from core import autopilot
        self.enter()
        wrote, said = [], []
        with patch.object(autopilot, "shortcut_files", lambda: ["a.vdf", "b.vdf"]), \
                patch.object(autopilot, "steam_shortcut", lambda f, g, on: wrote.append((f, on)) or (not on, "done")), \
                patch.object(self.shell, "info", lambda title, text, *a, **k: said.append(text)):
            with patch.object(autopilot, "steam_running", lambda: False):
                self.app.steam_shortcut()
            self.assertEqual(wrote, [("a.vdf", False), ("b.vdf", False)])
            wrote.clear()
            with patch.object(autopilot, "steam_running", lambda: True):
                self.app.steam_shortcut()
            self.assertEqual((wrote, said), ([("a.vdf", True)], ["done", "done"]))

    def test_your_own_file_is_checked_before_it_is_kept(self):
        from tkinter import filedialog

        from core import installer
        game = self.enter()
        mine = game.folder / "nvngx_dlssnr.dll"
        mine.write_bytes(b"MZ")
        said = []
        with patch.object(filedialog, "askopenfilename", lambda **k: str(mine)), \
                patch.object(self.shell, "error", lambda title, text, *a, **k: said.append(text)):
            with patch.object(installer, "own_file_problem", lambda *a: "it has no code for this card"):
                self.app.pick_own("own_dlssnr")
            self.assertEqual((said, self.app.settings.get("own_dlssnr") or ""), (["it has no code for this card"], ""))
            with patch.object(installer, "own_file_problem", lambda *a: ""):
                self.app.pick_own("own_dlssnr")
        self.assertEqual(self.app.opts().own_files, {"dlssnr": str(mine)})
        self.app.clear_own("own_dlssnr")
        self.assertEqual(self.app.opts().own_files, {})

    def test_the_work_area_goes_through_the_installer_and_a_refusal_changes_nothing(self):
        from core import dlss, installer
        self.enter(installed={"path": dlss.OPTI}, options=[dlss.OPTI, dlss.FEEDER])
        self.app.settings["workres"] = 75
        self.app.result = {"kind": "diagnosis", "ok": False, "ran": True, "findings": [],
                           "title": "It started, then the game crashed"}
        self.assertTrue(self.app.work_area_offer())
        # the fixture has no ownership record, so the real writer refuses
        self.app.try_work_area()
        self.assertEqual(self.app.settings["workres"], 75)
        self.assertFalse(self.app.busy)
        from core import i18n
        said = i18n.t("status.work_refused", why="")
        self.assertTrue(self.shell.status_text.startswith(said[:12]), self.shell.status_text)
        wrote = []
        with patch.object(installer, "apply_tune", lambda g, route, res, **k: wrote.append((route, res))):
            self.app.try_work_area()
        self.assertEqual((wrote, self.app.settings["workres"]), ([(dlss.OPTI, 50)], 50))

    def test_every_setting_row_draws_with_a_label_and_reaches_the_controller(self):
        self.enter(installed=self.PROBED)
        self.app.game_page.open_tab("neural")
        self.win.spin(0.3)
        labels = self.labels()
        for row in ("in-game probe", "test without DLSS 5", "protect highlights"):
            self.assertTrue(any(x.startswith(row) for x in labels), labels)
        self.press("protect highlights")
        self.assertIs(self.app.settings["highlight_protect"], True)
        self.app.reset_group("look")
        self.assertIs(self.app.settings["highlight_protect"], False)


class WindowLibrary(Case):
    def test_a_name_of_the_persons_own(self):
        game = next(g for g in self.app.all_games if g.name == "Paper Rally")
        self.app.rename_game(game, "Rally by night")
        self.win.spin(0.15)
        self.assertIn("Rally by night", self.texts())
        self.app.rename_game(game, "")
        self.win.spin(0.15)
        self.assertIn("Paper Rally", self.texts())

    def test_the_shared_results_can_be_switched_off(self):
        from core import prefs
        self.app.set_shared_results(False)
        self.assertIs(prefs.get("shared_results"), False)
        self.app.set_shared_results(True)
        self.assertIs(prefs.get("shared_results"), True)

    def test_a_game_can_keep_its_own_runtimes(self):
        """'keep its own' leaves the game out of 'update all' until it is put back."""
        self.shell.show("dlss")
        self.assertTrue(self.win.until(lambda: self.shell.kit.find("keep its own") is not None, 20))
        before = self.labels()
        self.press("keep its own")
        self.win.spin(0.3)
        self.assertNotEqual(self.labels(), before)
        self.assertEqual(self.labels().count("keep its own"), before.count("keep its own") - 1)


class WindowReport(Case):
    ANSWERS = {"started": "it started and ran", "happened": "the picture flickers in the menu"}

    def report(self, browser: bool, clipboard: bool) -> str:
        from core import reportui
        from core.ui import app
        with patch.object(reportui, "ask", lambda *a, **k: dict(self.ANSWERS)), \
                patch.object(app.webbrowser, "open", lambda url: browser), \
                patch.object(app.App, "_to_clipboard", lambda *a: clipboard):
            self.app.report_bug()
            self.win.spin(0.2)
        return " ".join(self.texts(self.shell.banner_c))

    def test_a_report_is_saved_before_anything_can_lose_it(self):
        from core import reportout
        self.enter()
        for browser, clipboard, word in ((True, True, "github"), (False, True, "clipboard"),
                                         (False, False, "save zip")):
            with self.subTest(browser=browser, clipboard=clipboard):
                for old in reportout.reports_dir().glob("*"):
                    old.unlink()
                self.assertIn(word, self.report(browser, clipboard))
                saved = list(reportout.reports_dir().glob("*"))
                self.assertEqual(len(saved), 1)
                body = saved[0].read_text(encoding="utf-8")
                self.assertIn(self.ANSWERS["happened"], body)
                self.assertNotIn(os.environ["LOCALAPPDATA"], body)


if __name__ == "__main__":
    if os.environ.get(INSIDE) != "1":
        unittest.main()
    loader = unittest.TestLoader()
    suite = unittest.TestSuite(loader.loadTestsFromTestCase(c) for c in list(globals().values())
                               if isinstance(c, type) and issubclass(c, Case) and c is not Case)
    good = unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful()
    sys.stdout.flush()
    sys.stderr.flush()
    # the window's daemon workers may still hold Tk objects: no interpreter
    # shutdown for them to race with
    os._exit(0 if good else 1)


def load_tests(loader, _tests, _pattern):
    """Discovery runs the child process only; the window's own cases need it."""
    return loader.loadTestsFromTestCase(InItsOwnProcess)
