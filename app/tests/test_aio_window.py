"""The real window, driven with keys, clicks and the wheel. It is mapped but
fully transparent, offline, and works on made-up game folders."""
from __future__ import annotations

import sys
import tempfile
import time
import tkinter as tk
import threading
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[1] / "_tools")]

import ui_shots  # noqa: E402
from core import dlssupdate as du  # noqa: E402
from core import anticheat, games, installer, ledger, log, net, prefs, remixdl, watch, wincrash  # noqa: E402
from core.ui import app as uiapp  # noqa: E402
from core.ui import kit, theme as T  # noqa: E402
from core.ui import ctl_game  # noqa: E402
from core.ui.ctl_game import GameControl  # noqa: E402
from core.ui.ctl_library import LibraryControl  # noqa: E402
from core.lookout import Lookout  # noqa: E402


class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stack = ExitStack()
        cls.addClassCleanup(cls.stack.close)
        tmp = Path(cls.stack.enter_context(tempfile.TemporaryDirectory(prefix="aio_window_")))
        for owner, name, value in ((watch, "RECORD", tmp / "sightings.json"), (log, "FILE", tmp / "aio.log"),
                                   (net, "CACHE", tmp / "cache"), (prefs, "FILE", tmp / "prefs.json")):
            cls.stack.enter_context(patch.object(owner, name, value))
        cls.stack.enter_context(patch("urllib.request.urlopen", side_effect=OSError("offline test")))
        cls.stack.enter_context(patch("webbrowser.open"))
        for owner, name in ((uiapp.App, "check_update"), (uiapp.App, "dlss_background"),
                            (uiapp.App, "_whats_new_start"), (uiapp.App, "_settle_update"),
                            (LibraryControl, "load_board"), (LibraryControl, "load_shared"),
                            (LibraryControl, "scan"), (GameControl, "load_catalog"), (Lookout, "start")):
            cls.stack.enter_context(patch.object(owner, name, lambda *_a, **_k: None))
        ui_shots._off_the_desktop()         # the person at this PC keeps the keyboard
        try:
            cls.root = tk.Tk()
        except tk.TclError as e:
            raise unittest.SkipTest(f"no display: {e}") from e
        cls.addClassCleanup(cls.root.destroy)
        cls.failures = []
        cls.root.report_callback_exception = lambda *args: cls.failures.append(args)
        cls.root.attributes("-alpha", 0.0)
        cls.app = uiapp.App(cls.root)
        cls.root.state("normal")
        cls.root.geometry(f"1200x760+{ui_shots.OFF}+0")
        cls.shell, cls.c, cls.k = cls.app.shell, cls.app.shell.content, cls.app.shell.kit
        cls.games = []
        for i in range(120):
            d = tmp / f"Game {i:03d}"
            d.mkdir()
            exe = d / "Game.exe"
            exe.write_bytes(b"MZ" + b"\0" * 64)
            cls.games.append(games.Game(name=f"Game {i:03d}", folder=d, exe=exe, bitness=64, api="DX12",
                                        api_detected="DX12", source="Manual", candidates=[exe]))
        cls.pump(0.4)

    @classmethod
    def pump(cls, seconds=0.05):
        end = time.monotonic() + seconds
        while True:
            cls.root.update()
            if time.monotonic() >= end:
                return
            time.sleep(0.005)

    def until(self, cond, seconds=8.0):
        end = time.monotonic() + seconds
        while time.monotonic() < end and not cond():
            self.pump(0.02)
        return cond()

    def setUp(self):
        a = self.app
        self.failures.clear()
        self.shell.kit.close_all(animate=False)
        self.shell.toggle_log(False)
        self.shell._ring_off()
        a.busy, a.action, a.picked = False, "", set()
        a.all_games = list(self.games)
        a.query, a.filter = "", "all"
        self.shell.show("library", remember=False)
        self.pump(0.1)

    def tearDown(self):
        self.assertEqual(self.failures, [])

    def key(self, name, **kw):
        self.c.focus_set()
        ui_shots.press_key(self.c, name, **kw)
        self.pump(0.03)

    def texts(self):
        return [self.c.itemcget(i, "text") for i in self.c.find_all() if self.c.type(i) == "text"]

    def click(self, tag, seq=("<Motion>", "<Button-1>", "<ButtonRelease-1>"), **kw):
        box = self.c.bbox(tag)
        self.assertTrue(box, f"{tag} is not drawn")
        x = int((box[0] + box[2]) / 2 - self.c.canvasx(0))
        y = int((box[1] + box[3]) / 2 - self.c.canvasy(0))
        for s in seq:
            self.c.event_generate(s, x=x, y=y, when="now", **({} if s == "<Motion>" else kw))
        self.pump(0.05)

    # ------------------------------------------------------------ the library
    def test_only_the_cards_near_the_view_are_drawn(self):
        page = self.shell.page
        self.assertEqual(len(page.cards), 120)
        drawn = [i for i in range(120) if self.c.find_withtag(f"card{i}")]
        self.assertIn(0, drawn)
        self.assertLess(len(drawn), 60)
        self.shell.scroll_to(self.shell.content_h)
        self.pump(0.1)
        self.assertTrue(self.c.find_withtag("card119"), "the last card is not drawn at the bottom")

    def test_the_place_in_the_library_is_kept_over_a_visit_to_a_game(self):
        self.shell.scroll_to(900)
        self.pump()
        at = self.c.canvasy(0)
        self.assertGreater(at, 500)
        self.app.open_game(self.games[40])
        self.pump(0.1)
        self.assertEqual(self.shell.page.name, "game")
        self.shell.home()
        self.pump(0.1)
        self.assertAlmostEqual(self.c.canvasy(0), at, delta=3)

    def test_ctrl_click_picks_and_escape_lets_go(self):
        self.click("card0", state=0x4)
        self.click("card2", state=0x4)
        self.assertEqual(self.shell.page.name, "library")
        self.assertEqual(self.app.picked, {str(self.games[0].folder), str(self.games[2].folder)})
        self.key("Escape")
        self.assertEqual(self.app.picked, set())

    def test_the_keyboard_choice_follows_the_game_not_the_position(self):
        page = self.shell.page
        for _ in range(3):
            self.key("Right")
        chosen = page.cards[page.sel]["g"]
        self.app.all_games = [g for g in self.games if g is not self.games[0]]
        self.shell.redraw()
        self.pump()
        self.assertIs(page.cards[page.sel]["g"], chosen)

    # ------------------------------------------------------------ keys
    def test_tab_reaches_controls_and_return_presses_only_what_is_marked(self):
        pressed = []
        with patch.object(self.app, "pick_folder", lambda: pressed.append(1)):
            self.shell.redraw()
            self.key("Return")
            self.assertEqual(pressed, [])
            self.setUp()
            for _ in range(60):
                self.key("Tab")
                ring = self.shell.ring
                self.assertIsNotNone(ring)
                if ring[0].registry.get(ring[1], ("", ""))[1] == "add a game":
                    break
            else:
                self.fail("Tab never reached 'add a game'")
            self.assertTrue(self.c.find_withtag("kit_ring"))
            self.key("Return")
            self.assertEqual(pressed, [1])
        self.key("Escape")
        self.assertIsNone(self.shell.ring)
        self.assertFalse(self.c.find_withtag("kit_ring"))

    def test_the_mark_survives_a_redraw(self):
        for _ in range(3):
            self.key("Tab")
        kit_, _tag, name, _nth = self.shell.ring
        self.shell.redraw()
        self.pump()
        self.assertEqual(self.shell.ring[2], name)
        self.assertTrue(kit_.c.find_withtag(self.shell.ring[1]))

    def test_page_keys_scroll(self):
        self.app.open_game(self.games[0])
        self.shell.show("library", remember=False)
        self.pump()
        self.shell.page.sel_key = None
        self.key("Next")
        self.assertGreater(self.c.canvasy(0), 100)
        self.key("Prior")
        self.assertLess(self.c.canvasy(0), 5)

    # ------------------------------------------------------------ menus
    def menu(self, n, at=(100, 100), **kw):
        self.picked = []
        return kit.Menu(self.k, *at, [(f"row {i}", lambda i=i: self.picked.append(i)) for i in range(n)],
                        **{"opener": None, "width": 200, "current": None, "accent": T.AMBER, "max_rows": 14, **kw})

    def test_a_menu_near_the_bottom_stays_in_the_window(self):
        view = self.c.winfo_height()
        m = self.menu(10, at=(self.c.winfo_width() - 40, view - 30))
        box = self.c.bbox(m.tag)
        self.assertGreaterEqual(box[1], 0)
        self.assertLessEqual(box[3], view)
        self.assertLessEqual(box[2], self.c.winfo_width())

    def test_a_long_menu_is_worked_with_the_keys(self):
        m = self.menu(80)
        self.assertLessEqual(self.c.bbox(m.tag)[3], self.c.winfo_height())
        self.key("End")
        self.assertTrue(self.c.find_withtag(f"{m.tag}r79"), "the last row is out of reach")
        self.key("Home")
        self.key("Down")
        self.key("Return")
        self.assertEqual(self.picked, [1])
        self.assertIsNone(self.k.top())

    # ------------------------------------------------------------ messages
    def test_a_message_takes_neither_the_keys_nor_the_next_click(self):
        self.shell.toast("done", "word " * 60)
        self.pump(0.5)
        self.assertIsNone(self.k.top())
        self.assertTrue(self.c.find_withtag("toast"))
        self.click("card0")
        self.assertEqual(self.shell.page.name, "game")

    def test_a_message_stays_in_the_corner_while_the_page_scrolls(self):
        self.shell.toast("done", "text")
        self.pump(0.5)
        before = self.c.bbox("toast")[3] - self.c.canvasy(0)
        self.shell.scroll_to(600)
        self.pump()
        self.assertAlmostEqual(self.c.bbox("toast")[3] - self.c.canvasy(0), before, delta=2)

    def test_a_long_banner_is_wrapped_beside_its_buttons(self):
        self.shell.banner("t", "words that do not fit in one line " * 9, actions=[("one", lambda: None, True)])
        self.pump()
        c = self.shell.banner_c
        self.assertGreater(int(c.cget("height")), T.px(50))
        texts = [i for i in c.find_all() if c.type(i) == "text" and "words that" in c.itemcget(i, "text")]
        button = c.bbox(self.shell.banner_kit.find("one", "button"))
        self.assertLess(c.bbox(texts[0])[2], button[0])
        self.shell.banner("t", "")

    # ------------------------------------------------------------ questions
    def ask(self, *keys, danger):
        def answer():
            card = self.shell.dialog.card
            for name in keys:
                ui_shots.press_key(card, name)
        self.root.after(150, answer)
        return self.shell.ask("title", "text", "yes", "no", danger=danger)

    def test_return_does_not_confirm_what_cannot_be_taken_back(self):
        self.assertFalse(self.ask("Return", danger=True))
        self.assertTrue(self.ask("Tab", "Return", danger=True))
        self.assertTrue(self.ask("Return", danger=False))

    # ------------------------------------------------------------ work
    def test_twenty_answers_are_one_redraw(self):
        self.app._on_probe = lambda _p: self.app.refresh("library")
        self.addCleanup(delattr, self.app, "_on_probe")
        with patch.object(self.shell, "redraw", wraps=self.shell.redraw) as redraw:
            for _ in range(20):
                self.app.q.put(("probe", None))
            self.assertTrue(self.until(lambda: self.app.q.empty()))
            self.pump(0.15)
            self.assertEqual(redraw.call_count, 1)

    def test_a_held_button_is_not_redrawn_away(self):
        self.app._on_probe = lambda _p: self.app.refresh("library")
        self.addCleanup(delattr, self.app, "_on_probe")
        with patch.object(self.shell, "redraw", wraps=self.shell.redraw) as redraw:
            self.c.event_generate("<ButtonPress-1>", x=3, y=400, when="now")
            self.app.q.put(("probe", None))
            self.pump(0.3)
            self.assertEqual(redraw.call_count, 0)
            self.c.event_generate("<ButtonRelease-1>", x=3, y=400, when="now")
            self.pump(0.3)
            self.assertEqual(redraw.call_count, 1)

    def test_a_job_that_ends_leaves_no_working_row_behind(self):
        g = self.games[0]
        self.app.open_game(g)
        self.assertTrue(self.until(lambda: not self.app.entering))
        self.pump(0.1)
        ready = self.k.find("install", "button")
        self.assertIsNotNone(ready)
        with patch.object(installer, "preview", side_effect=lambda *_a: time.sleep(0.3) or OSError("no")):
            self.app.preview()
            self.app.refresh("game", soft=True)
            self.assertTrue(self.until(lambda: self.k.find("install", "button") is None))
            self.assertTrue(self.until(lambda: not self.app.busy))
        self.assertTrue(self.until(lambda: self.k.find("install", "button")), "the page still shows the job")

    def test_an_answer_for_another_game_is_kept_on_its_card(self):
        a, b = self.games[0], self.games[1]
        self.app.game = b
        rep = SimpleNamespace(verdict="Working. All good.", findings=[], log_time="", ran=True)
        with patch.object(type(a), "installed", True, create=True), patch.object(prefs, "set_"):
            self.app._on_diagnosed((a.install_dir, rep, None))
        self.assertTrue(self.app.verdicts[str(a.install_dir)]["ok"])
        self.assertNotIn(str(b.install_dir), self.app.verdicts)
        self.app.verdicts.clear()

    def test_a_crash_on_launch_is_told_from_one_an_hour_in(self):
        row = "2026-12-24T20:15:05|Application Error|Game.exe~1~2~d3d12.dll~3~4~c0000005~5~7~{began}~x"

        def began(seconds):             # Windows' own way to write that moment, taken from a real record
            return 134426169050000000 - int(seconds * 1e7)
        for text, ran in ((str(began(9)), 9), (hex(began(9)), 9), (str(began(3600)), 3600),
                          (str(began(-1)), 0), (str(began(-60)), None), ("", None), ("0", None), ("zz", None)):
            with self.subTest(text), patch.object(wincrash, "_ps", return_value=row.format(began=text)):
                crash = wincrash.last_crash("Game.exe")
                self.assertEqual((crash.module, crash.ran_s, crash.on_launch),
                                 ("d3d12.dll", ran, ran is not None and ran < 100))
        self.assertFalse(wincrash.Crash("2026-12-24 20:15:05", "Game.exe", "x.dll", "", "").on_launch)

    def test_only_a_crash_on_launch_is_remembered(self):
        g = self.games[0]
        self.app.game = g
        for ran, kept in ((4.0, 1), (4000.0, 0), (None, 0)):
            crash = wincrash.Crash("2026-12-24 20:15:05", "Game.exe", "x.dll", "0xC0000005", "", ran)
            with self.subTest(ran), patch.object(ctl_game, "crash_counts", return_value=True), \
                    patch.object(installer, "remember_launch_crash") as remember:
                self.app._on_wincrash((g.install_dir, crash, ("title", "detail")))
                self.assertEqual(remember.call_count, kept)
        self.app.forget_diagnosis()

    def test_a_batch_offers_a_stop(self):
        self.app.dlss_queue = ["x", "y"]
        self.app._on_updstep("updating 1/3: Game")
        self.pump()
        tag = self.shell.bottom_kit.find("stop after this one")
        self.assertIsNotNone(tag)
        self.shell.bottom_kit.press(tag)
        self.pump()
        self.assertTrue(self.app._auto_stop)
        self.assertEqual(self.app.dlss_queue, [])
        self.shell.busy("")
        self.assertIsNone(self.shell.bottom_kit.find("stop after this one"))

    def test_a_game_that_cannot_be_read_says_so_and_offers_another_try(self):
        g = self.games[0]
        self.app.open_game(g)
        self.assertTrue(self.until(lambda: not self.app.entering))
        self.app.support = None
        self.app._on_enterfail((g, "Traceback\nOSError: the drive is gone"))
        self.pump(0.1)
        self.assertIsNotNone(self.k.find("try again", "button"))
        texts = " ".join(self.c.itemcget(i, "text") for i in self.c.find_all() if self.c.type(i) == "text")
        self.assertIn("the drive is gone", texts)

    # ------------------------------------------------------------ the page's height
    def test_update_all_leaves_out_online_games_and_a_mod_s_own_files(self):
        a = self.app
        old = {"rel": "nvngx_dlss.dll", "family": "dlss", "version": "3.7.0", "state": du.ORIGINAL}
        rows = {"alone": {}, "online": {"online": "co-op"}, "only": {"online": "online", "online_only": True},
                "eac": {"anticheat": "Easy Anti-Cheat"}, "busy": {"running": "Game.exe"}, "mod": {}}
        state = {"newest": {"dlss": {"version": "310.9.16"}}, "games": {}}
        for g, (name, more) in zip(self.games, rows.items()):
            entry = dict(old, origin="mod") if name == "mod" else old
            state["games"][str(g.folder)] = {"entries": [entry], **more}
        with patch.object(a, "dlss_state", lambda: state):
            todo = [r["g"].name for r in a.dlss_todo()]
            self.assertEqual(todo, ["Game 000", "Game 001"])
            self.shell.show("dlss")
            self.pump(0.1)
            said = self.texts()
            self.c.yview_moveto(1.0)            # only the rows near the view are drawn
            self.shell.page.scrolled()
            said += self.texts()
        for words in ("online game (co-op)", "online game", "easy anti-cheat"):
            self.assertIn(words, said)
        self.assertTrue(any("supplied by a mod" in w for w in said), said)

    def test_our_files_in_an_anti_cheat_game_are_offered_back_first(self):
        a, g = self.app, self.games[0]
        row = {"rel": "nvngx_dlss.dll", "family": "dlss", "version": "310.2.1", "state": du.UPDATED,
               "original": "3.7.0", "backup": True}
        state = {"newest": {"dlss": {"version": "310.9.16"}},
                 "games": {str(g.folder): {"entries": [row], "anticheat": "NetEase"}}}
        with patch.object(a, "dlss_state", lambda: state), patch.object(a, "dlss_restore") as back:
            self.shell.show("dlss")
            self.assertTrue(self.until(lambda: not a.dlss_scanning))
            self.pump(0.1)
            self.assertIsNone(self.k.find("update", "button"))
            self.click(self.k.find("restore original", "button"))
        back.assert_called_once_with(g)

    def test_my_pc_shows_each_part_when_it_is_read(self):
        """Comparing the backups can take many seconds; the checks do not wait for it."""
        a = self.app
        a.pc_checks = None
        slow = threading.Event()
        with patch.object(a, "_pc_find_spare", side_effect=lambda games: slow.wait(20) and {}):
            try:
                self.shell.show("pc")
                self.assertTrue(self.until(lambda: a.pc_checks is not None and a.pc_items is not None))
                self.assertTrue(a.pc_reading)
            finally:
                slow.set()
            self.assertTrue(self.until(lambda: not a.pc_reading))

    def test_spare_backups_are_removed_as_a_job(self):
        a = self.app
        done = []

        def free(g):
            self.assertTrue(a.busy)
            done.append(g.name)
            if g is self.games[1]:
                raise OSError("in use")
            return SimpleNamespace(error="", freed=5 * 1024 ** 2, notes=["one is in use"])
        a.pc_spare = {str(g.folder): 5 * 1024 ** 2 for g in self.games[:2]}
        with patch.object(du, "free_redundant_backups", free), patch.object(a, "pc_load"), \
                patch.object(ledger, "note") as note:
            self.shell.show("pc")
            self.pump(0.1)
            self.click(self.k.find("free duplicate backups", "button"))
            self.assertTrue(self.until(lambda: not a.busy and not a.pc_job))
        self.assertEqual(done, ["Game 000", "Game 001"])
        self.assertIn("5.0 MB freed", self.shell.status_text)
        self.assertIn("1 game was skipped", self.shell.status_text)
        note.assert_called_once()

    def test_a_remix_mod_is_stopped_or_asked_for_like_an_install(self):
        page, g = self.app.remix_page, self.games[3]
        mod = SimpleNamespace(url="https://example.invalid/mod", game="Game 003", mod="a mod", note="")
        found = SimpleNamespace(present=["x"], unknown="", summary="Easy Anti-Cheat", found="found: x")
        clean = SimpleNamespace(present=[], unknown="", summary="", found="")
        with patch.object(remixdl, "install", return_value=["a"]) as put, \
                patch.object(remixdl, "remove") as out, patch.object(self.shell, "error") as said, \
                patch.object(self.shell, "ask", return_value=False) as ask:
            with patch.object(installer, "running_program", return_value="Game.exe"):
                page.fetch(mod, g)
                page.drop(mod, g)
            self.assertEqual([("Game.exe is running" in c.args[1]) for c in said.call_args_list], [True, True])
            with patch.object(installer, "running_program", return_value=""):
                with patch.object(anticheat, "of_game", return_value=found):
                    page.fetch(mod, g)
                self.assertIn("Easy Anti-Cheat", ask.call_args.args[0])
                self.assertFalse(put.called or out.called or self.app.busy)
                with patch.object(anticheat, "of_game", return_value=clean):
                    page.fetch(mod, g)
                    self.assertTrue(self.until(lambda: not self.app.busy))
            put.assert_called_once()

    def test_a_shorter_page_leaves_no_empty_scroll(self):
        self.shell.set_height(5000)
        self.shell.scroll_to(4000)
        self.shell.set_height(10)
        self.assertEqual(self.shell.content_h, max(1, self.c.winfo_height()))
        self.assertEqual(self.c.canvasy(0), 0)

    def test_touchpad_scrolls(self):
        self.shell.scroll_to(0)
        e = SimpleNamespace(widget=self.c, delta=(-240) & 0xFFFF, x_root=0, y_root=0)
        self.shell._touchpad(e)
        self.pump()
        self.assertGreater(self.c.canvasy(0), 100)


if __name__ == "__main__":
    unittest.main()
