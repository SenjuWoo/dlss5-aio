"""A game's page in the real window: what it offers after an install, an
uninstall and a crash, what waits while a job runs, and its words in every
language. The window is test_aio_window's: transparent, offline, made-up games."""
from __future__ import annotations

import ast
import copy
import json
import re
import sys
import threading
import time
import unittest
import urllib.parse
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]

import test_aio_window as base  # noqa: E402
from core import (anticheat, autopilot, autotune, benchmark, community, components, diagnose, dlss, gamelock, i18n,  # noqa: E402
                  installer, nvprofile, optiscaler, probe, profiles, reshade_ini, said, sessioncard, verdicts,
                  wincrash)
from core.i18n import t  # noqa: E402
from core.said import Said, Short, drawn  # noqa: E402
from core.ui import ctl_game, driverpanel, kit, palette, setpanel  # noqa: E402

CLEAN = SimpleNamespace(present=[], unknown="", summary="", found="")


class GamePageTests(unittest.TestCase):
    """The window and the helpers are test_aio_window's."""
    pump = base.WindowTests.__dict__["pump"]
    until, texts, click = base.WindowTests.until, base.WindowTests.texts, base.WindowTests.click
    tearDown = base.WindowTests.tearDown
    used = 0

    @classmethod
    def setUpClass(cls):
        # the hook that keeps the window from taking the keyboard is the whole
        # process's: a second one would free the first while Windows calls it
        guard = base.ui_shots._off_the_desktop
        with patch.object(base.ui_shots, "_off_the_desktop",
                          (lambda: None) if hasattr(guard, "hook") else guard):
            base.WindowTests.setUpClass.__func__(cls)

    def setUp(self):
        base.WindowTests.setUp(self)
        self.enterContext(patch.object(installer, "LAUNCH_CRASHES", Path(self.app_dir()) / "launch-crashes.json"))
        self.enterContext(patch.object(anticheat, "of_game", return_value=CLEAN))
        self.enterContext(patch.object(community, "fetch", return_value={}))
        # each test its own game: nothing of one is left for the next
        self.g = self.games[type(self).used]
        type(self).used += 1
        self.addCleanup(self.shell.busy, "")

    def app_dir(self):
        return self.games[0].folder.parent

    def record(self, g=None, **more):
        """An install record in the game's folder, as an install leaves one."""
        g = g or self.g
        man = {"version": 1, "complete": True, "exe": "Game.exe", "path": "feeder", "api": g.api,
               "bitness": g.bitness, "files": []}
        man.update(more)
        g.install_dir.mkdir(parents=True, exist_ok=True)
        (g.install_dir / installer.MANIFEST).write_text(json.dumps(man), encoding="utf8")
        return man

    def enter(self, routes=(dlss.FEEDER, dlss.NATIVE, dlss.OPTI), g=None):
        g = g or self.g
        sup = dlss.Support(native_dlss=True, evidence=[], recommended=routes[0], options=list(routes), reason="")
        with patch.object(dlss, "detect", return_value=sup):
            self.app.open_game(g)
            self.assertTrue(self.until(lambda: not self.app.entering))
        self.pump(0.1)

    def has(self, label, kind=None):
        self.pump(0.02)
        return self.k.find(label, kind) is not None

    def crash(self, **more):
        now = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(time.time() + 1))
        return wincrash.Crash(**{"when": now, "exe": "Game.exe", "module": "nvngx_dlssnr.dll", "code": "0xC0000005",
                                 "provider": "", "ran_s": 4.0, **more})

    # --------------------------------------------------------- crash protection
    def test_a_crash_on_launch_ends_in_a_button_that_installs_without_the_pass(self):
        self.record()
        self.enter()
        rep = diagnose.Report(ran=True, verdict="Working. All good.", route="feeder")
        with patch.object(diagnose, "analyse", return_value=rep), \
                patch.object(wincrash, "last_crash", return_value=self.crash()):
            self.app.diagnose()
            self.assertTrue(self.until(lambda: self.has(t("btn.install_nr_off"), "button")),
                            "'did it work?' read the crash and the page offers nothing")
        sent = []
        with patch.object(installer, "install", side_effect=lambda g, opt, **_k: sent.append(opt) or
                          installer.Report()):
            self.click(self.k.find(t("btn.install_nr_off"), "button"))
            self.assertTrue(self.until(lambda: sent and not self.app.busy))
        self.assertEqual((sent[0].nr_off, sent[0].crash_guard), (True, True))

    def test_a_crash_the_watcher_saw_is_offered_when_the_page_opens(self):
        self.record()
        rep = diagnose.Report(ran=True, verdict="Working. All good.", route="feeder")
        with patch.object(self.shell, "toast"):
            self.app._on_lookdiag((str(self.g.install_dir), rep, [], self.crash()))
        self.enter()
        self.assertTrue(self.has(t("btn.install_nr_off"), "button"))

    def test_a_crash_the_watcher_saw_is_offered_on_the_page_that_is_open(self):
        self.record()
        self.enter()
        rep = diagnose.Report(ran=True, verdict="Working. All good.", route="feeder")
        with patch.object(self.shell, "toast"):
            self.app._on_lookdiag((str(self.g.install_dir), rep, [], self.crash()))
        self.assertTrue(self.until(lambda: self.has(t("btn.install_nr_off"), "button")))

    def test_a_note_is_not_split_inside_its_brackets(self):
        split = self.app.game_page.headline
        note = t("note.anticheat", name="NetEase anti-cheat", found="found: Game-Win64-Shipping.exe")
        self.assertEqual(split(note)[0], "NetEase anti-cheat is installed here")
        self.assertTrue(split(note)[1].startswith("(found: Game-Win64-Shipping.exe) - "))
        self.assertEqual(split("driver 621.47: it faults"), ("driver 621.47", "it faults"))

    def test_a_crash_with_the_pass_off_too_is_answered(self):
        self.record(nr_off=True)
        installer.remember_launch_crash(self.g.install_dir, time.time() + 1, "x.dll", "0xC0000005")
        self.enter()
        self.assertFalse(self.has(t("btn.install_nr_off"), "button"))
        self.assertTrue(any("It crashed on launch with DLSS 5 switched off too" in str(text)
                            for _kind, text in self.app.notes), self.app.notes)

    def test_cancel_at_a_question_leaves_the_settings_as_they_were(self):
        self.record()
        self.enter()
        a = self.app
        found = SimpleNamespace(present=["x"], unknown="", summary="Easy Anti-Cheat", found="found: x")
        with patch.object(anticheat, "of_game", return_value=found), \
                patch.object(self.shell, "ask", return_value=False), patch.object(installer, "install") as put:
            a.entry["crash"] = {"offer": True, "text": "x"}
            a.install_nr_off()
            self.assertEqual((a.settings["nr_off"], a._crash_guard), (False, False))
            a.entry["alt_proxy"] = ["d3d11.dll", "x"]
            a.use_alt_proxy()
            self.assertEqual(a.settings["reshade_proxy"], "")
        self.assertFalse(put.called)

    # ---------------------------------------------------- the folder read again
    def test_after_a_first_install_the_page_has_what_an_installed_game_has(self):
        self.enter()
        self.assertFalse(self.has(t("btn.bench")))

        def put(g, opt, **_k):
            self.record(files=["dxgi.dll", next(iter(probe.ADDONS))])
            return installer.Report(written=["dxgi.dll"])
        with patch.object(installer, "install", side_effect=put), patch.object(benchmark, "available",
                                                                               return_value=True):
            self.app.install()
            self.assertTrue(self.until(lambda: self.has(t("btn.bench"))),
                            "the benchmark is missing until the game is opened again")
        self.assertEqual(self.app.entry["manifest"]["path"], "feeder")

    def test_an_uninstall_takes_its_offers_with_it(self):
        self.record()
        self.enter()
        a = self.app
        a.entry.update(updated={"offer": True, "text": "an update took our files out"},
                       alt_proxy=["d3d11.dll", "never loaded"], shared="Other.exe")
        a._route_notes = a._notes_for(a.route)
        a._refresh_notes()
        a.shell.redraw()
        self.assertTrue(self.has(t("btn.repair"), "button"))
        self.assertTrue(any("Other.exe" in str(text) for _kind, text in a.notes))

        def out(g, **_k):
            (g.install_dir / installer.MANIFEST).unlink()
            return ["dxgi.dll"]
        with patch.object(self.shell, "ask", return_value=True), patch.object(installer, "uninstall",
                                                                              side_effect=out):
            a.uninstall()
            self.assertTrue(self.until(lambda: not a.busy))
        self.assertTrue(self.until(lambda: "manifest" in a.entry))
        self.assertFalse(self.has(t("btn.repair"), "button"))
        self.assertFalse(self.has(t("btn.alt_proxy", name="d3d11.dll"), "button"))
        self.assertFalse(any("Other.exe" in str(text) for _kind, text in a.notes), a.notes)

    def test_the_other_proxy_name_is_offered_once(self):
        self.record(proxy="dxgi.dll")
        self.enter()
        a = self.app
        a.entry["alt_proxy"] = ["d3d11.dll", "The game ran and never loaded dxgi.dll."]
        a.shell.redraw()
        label, sent = t("btn.alt_proxy", name="d3d11.dll"), []

        def put(g, opt, **_k):
            sent.append(opt.reshade_proxy)
            self.record(proxy=opt.reshade_proxy)
            return installer.Report()
        with patch.object(installer, "install", side_effect=put):
            self.click(self.k.find(label, "button"))
            self.assertTrue(self.until(lambda: sent and not a.busy))
        self.assertEqual(sent, ["d3d11.dll"])
        self.assertFalse(self.has(label, "button"))

    def test_an_autopilot_pass_leaves_no_answer_about_the_install_before_it(self):
        from core import autopilot
        self.record()
        self.enter()
        a = self.app
        a._last_diag = diagnose.Report(ran=True, verdict="Working.", route="feeder")
        a.entry["updated"] = {"offer": True, "text": "an update took our files out"}
        a.busy, a.action, a.job_game = True, "autopilot", self.g
        a._on_autopilot((self.g, autopilot.Outcome(stopped="stopped"), ([], []), [dlss.FEEDER]))
        self.assertIsNone(a._last_diag)
        self.assertEqual(a.repair_offer(), "")

    def test_a_rollback_shows_the_settings_it_put_back_and_a_repair_keeps_the_picks(self):
        self.record(path="native", nr_off=True, probe=False)
        self.enter()
        a = self.app
        a.set_setting("route", dlss.FEEDER)
        a.set_setting("probe", True)
        a.entry["updated"] = {"offer": True, "text": "an update took our files out"}
        with patch.object(installer, "repair", return_value=installer.Report()):
            a.repair()
            self.assertTrue(self.until(lambda: not a.busy))
        self.assertEqual((a.route, a.settings["probe"]), (dlss.FEEDER, True))
        self.assertTrue(self.until(lambda: not a.repair_offer()))
        with patch.object(installer, "rollback", return_value=installer.Report()):
            a._job("rollback")
            self.assertTrue(self.until(lambda: not a.busy))
        self.assertEqual((a.route, a.settings["nr_off"], a.settings["probe"]), (dlss.NATIVE, True, False))

    def test_an_older_read_never_replaces_a_newer_one(self):
        self.record()
        self.enter()
        a = self.app
        self.until(lambda: "manifest" in a.entry)
        turn = a._reads
        a._on_folderfacts((self.g, turn - 1, {"manifest": {"path": "old"}}))
        self.assertEqual(a.entry["manifest"]["path"], "feeder")
        # one that lands while the page is still being read waits for it
        with patch.object(dlss, "detect", side_effect=lambda *_a, **_k: time.sleep(0.2) or dlss.Support(
                recommended=dlss.FEEDER, options=[dlss.FEEDER], evidence=[])):
            a.enter_game(self.g)
            a._on_folderfacts((self.g, a._reads, {"manifest": {"path": "newest"}}))
            self.assertEqual(a.entry, {})
            self.assertTrue(self.until(lambda: not a.entering))
        self.assertEqual(a.entry["manifest"]["path"], "newest")

    def test_a_job_that_asks_shows_it_from_its_first_moment(self):
        self.record()
        self.enter()
        a = self.app
        for start, slow, action in ((a.preview, (installer, "preview"), "busy.preview"),
                                    (a.check_versions, (components, "check"), "busy.checking")):
            looked = threading.Event()
            with self.subTest(action), patch.object(*slow, side_effect=lambda *_a, on=looked: on.wait(10) and OSError("no")):
                self.shell.toggle_log(False)
                start()
                self.assertTrue(self.has(t(action), "button"))
                self.assertFalse(self.has(t("btn.install_again"), "button"))
                looked.set()
                self.assertTrue(self.until(lambda: not a.busy))
            self.assertTrue(self.until(lambda: self.has(t("btn.install_again"), "button")))

    # --------------------------------------------------------- the model preset
    def ini(self, folder, model=None):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "ReShade.ini").write_text("[RenoDX.DLSS5]\nIntensity=0.8\n"
                                            + (f"NRPreset={model}\n" if model else ""), encoding="utf8")

    def test_the_row_reads_the_file_beside_the_add_on(self):
        # the executable in a folder of its own, as Unreal games have it
        sub = self.g.folder / "Binaries" / "Win64"
        sub.mkdir(parents=True)
        self.g.exe = Path(self.g.exe).replace(sub / "Game.exe")
        self.record(path="native")
        self.ini(self.g.install_dir, 2)
        self.enter()
        self.assertEqual((self.app.route, self.app.settings["nr_preset"]), (dlss.NATIVE, 2))

    def test_the_helper_s_own_file_where_the_helper_runs_it(self):
        self.record(path="feeder", feed_helper=True)
        self.ini(self.g.install_dir, 1)
        self.ini(self.g.install_dir / installer.HOST_DIR, 2)
        self.enter()
        self.assertEqual(self.app.settings["nr_preset"], 2)

    def test_automatic_takes_out_a_model_that_is_in_the_file(self):
        self.record(path="native")
        self.ini(self.g.install_dir, 2)
        self.enter()
        a = self.app
        self.assertEqual(a.opts().nr_model, 2)
        a.set_setting("nr_preset", 0)
        self.assertEqual(a.opts().nr_model, reshade_ini.MODEL_OFF)
        reshade_ini.write_addon_only_ini(self.g.install_dir, a.opts().nr_model)
        ini = reshade_ini.Ini.load(self.g.install_dir / "ReShade.ini")
        self.assertIsNone(ini.get("RenoDX.DLSS5", "NRPreset"))
        self.assertEqual(ini.get("RenoDX.DLSS5", "Intensity"), "0.8")
        a.reread_folder()
        self.assertTrue(self.until(lambda: "model" in a.entry))
        self.assertEqual(a.opts().nr_model, 0)       # nothing left to take out

    def test_a_model_set_in_the_overlay_meanwhile_and_an_unknown_one_stay(self):
        self.record(path="native")
        self.ini(self.g.install_dir)
        self.enter()
        self.assertEqual(self.app.opts().nr_model, 0)
        for there, model in ((2, 0), (3, reshade_ini.MODEL_OFF)):
            self.ini(self.g.install_dir, there)
            reshade_ini.write_addon_only_ini(self.g.install_dir, model)
            ini = reshade_ini.Ini.load(self.g.install_dir / "ReShade.ini")
            self.assertEqual(ini.get("RenoDX.DLSS5", "NRPreset"), str(there))

    def test_optiscaler_s_preset_and_style_go_back_too(self):
        self.record(path="optiscaler", nr={"Preset": 2, "Style": 1, "WorkingScale": 0.75})
        self.enter()
        a = self.app
        self.assertEqual((a.opts().nr["Preset"], a.opts().nr["Style"]), (2, 1))
        a.set_setting("nr_preset", 0)
        a.set_setting("nr_style", 0)
        self.assertEqual((a.opts().nr["Preset"], a.opts().nr["Style"]), (0, 0))

    def test_reshade_routes_offer_only_the_models_their_add_on_knows(self):
        self.enter((dlss.OPTI, dlss.NATIVE, dlss.FEEDER))
        a = self.app
        with patch.object(a, "_sm", return_value=120):
            a.set_setting("opti_build", optiscaler.PRESR)
            self.assertIn(25, dict(a.choices("nr_preset")))
            a.set_setting("nr_preset", 25)
            a.set_setting("route", dlss.NATIVE)
            self.assertEqual([v for v, _l in a.choices("nr_preset")], [0, *reshade_ini.ADDON_MODELS])
            self.assertEqual(a.settings["nr_preset"], 0)
            hints = {}
            with patch.object(kit.Kit, "dropdown", lambda _s, *_a, label=None, tip="", **_k:
                              hints.setdefault(label, tip)):
                a.game_page.open_tab("neural")
                native = hints.pop(t("set.nr_preset"))
                a.set_setting("route", dlss.OPTI)
                opti = hints[t("set.nr_preset")]
        self.assertEqual((native, opti), (t("set.nr_preset.addon_hint"), t("set.nr_preset.hint")))

    def test_a_profile_leaves_the_model_as_it_is(self):
        self.enter()
        a = self.app
        a.set_setting("nr_preset", 2)
        with patch.object(profiles, "load", return_value=installer.Options(path=dlss.FEEDER)):
            a.load_profile("mine")
        self.assertEqual(a.settings["nr_preset"], 2)

    # -------------------------------------------------------- one job at a time
    def busy(self, action="", words="", job=None):
        a = self.app
        a.busy, a.action, a.job_game = True, action, job
        self.shell.busy(words)
        self.addCleanup(setattr, a, "job_game", None)

    def drawn_with_tips(self, tab):
        tips = {}
        real = kit.Kit.tip

        def tip(this, tag, text):
            tips[this.registry.get(tag, ("", ""))[1]] = text
            return real(this, tag, text)
        with patch.object(kit.Kit, "tip", tip):
            self.app.game_page.tab = tab
            self.shell.redraw()
        return tips

    def test_the_buttons_wait_and_say_for_which_job(self):
        self.record()
        self.enter()
        self.busy(words="updating 2/5: Harbor Lights")
        tips = self.drawn_with_tips("overview")
        wait = "updating 2/5: Harbor Lights - try again when it is done"
        for key in ("btn.play", "btn.did_it_work", "btn.install_again", "btn.uninstall", "btn.what_will_happen"):
            self.assertEqual(tips.get(t(key)), wait, key)
        for key in ("btn.play", "btn.install_again", "btn.uninstall"):
            self.assertFalse(self.k.objects[self.k.find(t(key), "button")].enabled, key)
        tips = self.drawn_with_tips("neural")
        for key in ("btn.reset_auto", "btn.delete", "btn.check_versions", "btn.use_my_file", "btn.edit"):
            self.assertEqual(tips.get(t(key)), wait, key)

    def test_the_job_is_named_with_its_game(self):
        a = self.app
        self.busy("installing", "[2/7] nvngx_dlss.dll", self.games[3])
        self.assertEqual(a.job_wait(), "installing: Game 003 - try again when it is done")
        self.busy("dlss", "updating the DLSS files of Game 004...")
        self.assertEqual(a.job_wait(), "updating the DLSS files of Game 004 - try again when it is done")
        self.busy()
        self.assertEqual(a.job_wait(), t("status.other_job"))
        a.busy = False
        self.assertEqual(a.job_wait(), "")

    def test_settings_wait_for_the_install_that_uses_them(self):
        self.record()
        self.enter()
        a = self.app
        a.set_setting("probe", False)
        self.busy("installing", job=self.g)
        before = dict(a.settings)
        with patch.object(profiles, "load") as load, patch.object(profiles, "delete") as gone, \
                patch.object(a, "enter_game") as again, patch("tkinter.filedialog.askopenfilename") as dialog:
            a.profile = "mine"
            for change in (a.reset_settings, lambda: a.reset_group("extras"), lambda: a.load_profile("Quality"),
                           a.delete_profile, lambda: a.set_api("DX11"), a.pick_renodx,
                           lambda: a.set_exe(self.g.folder / "Other.exe")):
                self.shell.status("ready")
                change()
                self.assertEqual(self.shell.status_text,
                                 f"installing: {self.g.name} - try again when it is done")
            a.profile, now = "(none)", a.profile
            self.assertFalse(load.called or gone.called or again.called or dialog.called)
        self.assertEqual((a.settings, now, self.g.api), (before, "mine", "DX12"))
        a._idle()
        self.assertEqual(self.shell.status_text, "ready")

    # ------------------------------------------------------ the window's language
    def speak(self, code):
        i18n.use(code)
        self.addCleanup(i18n.use, "en")

    def page(self, tab="overview"):
        self.app.game_page.tab = tab
        self.app.game_page.steps_open = True
        self.shell.redraw()
        return " ".join(" ".join(self.texts()).split())

    def test_a_result_is_english_in_the_log_and_the_window_s_language_on_the_page(self):
        self.record()
        self.enter()
        self.speak("ru")
        a = self.app
        a.steps = a.route_steps(dlss.FEEDER)
        for title, english, seen in (
                (Said("result.installed"), "installed", "установлено"),
                (Said("result.not_recorded"), "installed - not recorded", "без записи об установке"),
                (Said("result.installed_amd", tag="v1.2"), "installed - DLSSNR-AMD v1.2",
                 "установлено - DLSSNR-AMD v1.2")):
            self.assertEqual(title, english)
            a.result = {"kind": "installed", "title": title, "route": dlss.FEEDER, "warnings": []}
            self.assertIn(seen, self.page())
        page = self.page()
        self.assertIn("DirectX 12 64 бит добавлена вручную", page)
        self.assertNotIn("turn OFF the game's own MSAA", page)
        self.assertIn("ВЫКЛЮЧИТЕ в игре MSAA/SSAA", page)
        for _k, text in a.steps:            # its own ones, and dlss.CONFLICTS' lines
            self.assertNotEqual(drawn(text), text)
        a.result = {"kind": "removed", "title": Said("result.removed")}
        self.assertIn("собственные файлы игры на месте", self.page())

    def test_an_uninstall_that_cannot_finish_says_why_without_a_traceback(self):
        self.record()
        self.enter()
        failed = []
        with patch.object(self.shell, "ask", return_value=True), \
                patch.object(installer, "uninstall", side_effect=installer.InstallError("A file is in use.")), \
                patch.object(self.app, "_on_fail", side_effect=failed.append):
            self.app.uninstall()
            self.assertTrue(self.until(lambda: failed))
        self.app.busy = False
        self.assertEqual(failed[0][1], "A file is in use.")

    def test_a_folder_that_refuses_or_is_busy_is_a_sentence_and_no_crash(self):
        self.record()
        self.enter()
        failed = []
        for error in (gamelock.GameBusy("Another AIO operation is writing to this game."),
                      gamelock.GameFolderError("No permission to write into: that folder")):
            failed.clear()
            with self.subTest(str(error)), patch.object(self.shell, "ask", return_value=True), \
                    patch.object(installer, "uninstall", side_effect=error), \
                    patch.object(self.app, "_on_fail", side_effect=failed.append):
                self.app.uninstall()
                self.assertTrue(self.until(lambda: failed))
            self.app.busy = False
            self.assertEqual(failed[0][1], str(error))

    def test_back_on_a_game_the_tab_drawn_is_the_tab_it_is_on(self):
        self.enter()
        page, drew = self.shell.page, []
        real = type(page).draw

        def draw(this, width):
            drew.append(this.tab)
            return real(this, width)
        with patch.object(type(page), "draw", draw):
            page.open_tab("driver")
            self.shell.show("pc")
            self.shell.back()
            self.pump(0.1)
        self.assertIs(self.shell.page, page)
        self.assertEqual((drew[-1], page.tab), ("overview", "overview"))

    def test_an_uninstall_answers_in_the_window_s_language(self):
        self.record()
        self.enter()
        self.speak("es")
        a = self.app
        with patch.object(self.shell, "ask", return_value=True), \
                patch.object(installer, "uninstall", return_value=["dxgi.dll"]):
            a.uninstall()
            self.assertTrue(self.until(lambda: not a.busy))
        self.assertEqual(a.result["title"], "uninstalled - the game's own files are back")
        self.assertIn("los archivos propios del juego han vuelto", self.page())

    def test_progress_a_failure_and_the_running_game_in_the_window_s_language(self):
        self.record()
        self.enter()
        self.speak("pt-BR")
        a = self.app
        self.busy("installing", job=self.g)
        a.progress = (0, Said("result.starting"))
        self.assertIn("começando", self.page())
        a._idle()
        a.result = {"kind": "failed", "title": Said("result.stopped"),
                    "detail": f"Your own {installer.OWN_NAMES['dlssnr']} will not run on this card. abc"}
        page = self.page()
        self.assertIn("parou", page)
        self.assertIn("O seu nvngx_dlssnr.dll não vai rodar nesta placa. abc", page)
        with patch.object(a, "is_running", return_value=True):
            self.assertIn(f"{self.g.name} está rodando", self.page())

    def test_the_notes_and_the_offers_in_the_window_s_language(self):
        self.record()
        self.enter()
        self.speak("es")
        a = self.app
        a.entry["online"] = "Online PvP"
        found = SimpleNamespace(present=["x"], unknown="", summary="Easy Anti-Cheat", found="EasyAntiCheat_EOS.exe")
        a.entry["ac"] = found
        notes = a._notes_for(a.route)
        self.assertTrue(any("Easy Anti-Cheat" in n for _k, n in notes), notes)
        self.assertIn("Easy Anti-Cheat is installed here (EasyAntiCheat_EOS.exe) - an online game's",
                      " ".join(n for _k, n in notes))
        a.notes = [n for n in notes if n[0] == "bad"]
        page = self.page()
        self.assertIn("aquí está instalado Easy Anti-Cheat (EasyAntiCheat_EOS.exe) - el antitrampas", page)
        self.assertNotIn("is installed here", page)
        with patch.object(a, "repair_offer", return_value="The game updated and DLSS 5 is gone: Game.exe changed "
                          "since the install, and dxgi.dll is missing or replaced. Reinstall with the same settings "
                          "to put it back."):
            self.assertIn("Game.exe cambió desde la instalación, y dxgi.dll falta o fue reemplazado", self.page())

    def test_the_dropdowns_in_the_window_s_language(self):
        self.speak("ru")
        w = setpanel.value_word
        self.assertEqual(w("standard"), "стандартный")
        self.assertEqual(w("model b - optimized (310.9.16)"), "модель b - оптимизированная (310.9.16)")
        self.assertEqual(w("route default"), "как у маршрута")
        self.assertEqual(w("LumeniteFX Kernel 2.0  (recommended)"), "LumeniteFX Kernel 2.0  (рекомендуется)")
        for name in ("dxgi.dll", "310.9.16", "2x", "Preset K - transformer", "60 fps"):
            self.assertEqual(w(name), name)
        i18n.use("en")
        self.assertEqual(w("auto"), "auto")

    def test_every_value_a_dropdown_offers_is_translated_or_a_name(self):
        self.enter()
        a = self.app
        # versions, files, routes, keys, forks - and two words Spanish shares
        names = re.compile(r"[\w.:+/ -]*(\d|dll|DLSS|FSR|XeSS|[Pp]reset|[A-Z]{2})|[A-Z][a-z]+( (Up|Down|Lock))?$|"
                           r"\w+'s? (fork|DLSS-NR build)|Game\.exe|feeder|native|optiscaler|foveated|auto$|natural$")
        self.speak("es")
        left, seen = set(), 0
        for route in (dlss.FEEDER, dlss.NATIVE, dlss.OPTI, dlss.FOVEATED):
            a.route = route
            for _g, rows in setpanel.GROUPS:
                for row in rows:
                    if row[2] != "dd":
                        continue
                    for _v, label in a.choices(row[0]):
                        seen += 1
                        if setpanel.value_word(label) == label and not names.match(label):
                            left.add(label)
        self.assertGreater(seen, 100)
        self.assertEqual(left, set())

    def test_the_question_before_a_result_is_shared(self):
        rec = {"up": ["DLSS"], "res": 75, "ms": 7.2, "fps": 61, "route": dlss.FEEDER,
               "set": {"fg": True, "wa": 75, "mv": "2"}}
        self.assertEqual(
            ctl_game.share_words(rec, dlss.FEEDER, True, "person"),
            "Opening shares these prefilled details with GitHub in the URL; the issue is published only when you "
            "submit it. It carries the game's name and executable, the route and build, the graphics api, whether "
            "the game ships DLSS, FSR or XeSS, your card and driver, this tool's version, that it worked (your "
            "answer), the one-line verdict, and what it cost (75% work area, 7.2 ms a frame for the model and feed "
            "together, 61 fps), and the settings used (frame generation on, work area 75, motion vectors 2). Common "
            "local paths and credentials are redacted; review the text.")
        self.assertIn("this tool's version, that it did not work (Windows recorded a crash), and the one-line verdict.",
                      ctl_game.share_words({}, dlss.OPTI, False, "crash"))
        self.speak("es")
        words = ctl_game.share_words(rec, dlss.FEEDER, True, "person")
        self.assertIn("generación de fotogramas " + t("val.on"), words)
        self.assertNotRegex(words, r"\b(the|your|worked|frame generation)\b")

    def test_a_failed_result_says_what_the_check_found(self):
        """The verdict alone says "see the stage it names" (dlss5-aio#9)."""
        rep = diagnose.Report(route=dlss.STANDALONE)
        rep.add(diagnose.OK, "ReShade loaded.")
        rep.add(diagnose.WARN, "Running on zero-motion guides.")
        rep.add(diagnose.BAD, "The pipeline failed at DLSS SR feature creation: C:\\Users\\Someone\\Game\\x.dll.")
        said = community.found_by_the_check(rep.findings)
        self.assertEqual(len(said), 1)
        self.assertIn("The pipeline failed at DLSS SR feature creation", said[0])
        self.assertNotIn("Someone", said[0])
        self.assertEqual(community.found_by_the_check(rep.findings, "game.exe faulted in dxgi.dll 0x80000003")[0],
                         "Windows recorded: game.exe faulted in dxgi.dll 0x80000003")
        self.assertEqual(community.found_by_the_check(rep.findings[:2]), ["Running on zero-motion guides."])
        self.assertEqual(community.found_by_the_check([]), [])
        # Windows names some files with their folder: the file and the code stay
        self.assertEqual(community.found_by_the_check([], r"Game.exe faulted in C:\Program Files (x86)\A b\x.dll 0xC0000005"),
                         ["Windows recorded: Game.exe faulted in x.dll 0xC0000005"])
        many = [SimpleNamespace(level="bad", title=x) for x in ("One.", "Two.", "Three.", "Windows recorded: y.dll")]
        self.assertEqual(community.found_by_the_check(many, "y.dll")[0], "Windows recorded: y.dll")
        # the person's own answer is not a finding, and hides none
        rep.findings[2].title = "In the game you answered: it does not work."
        self.assertEqual(community.found_by_the_check(rep.findings), ["Running on zero-motion guides."])
        verdict = "The add-on's pipeline failed - see the stage it names."
        rec = community.record(self.g, dlss.STANDALONE, "failed", version="3.0.0")
        body = urllib.parse.unquote(community.issue_url(rec, verdict, said))
        self.assertIn("The check found:\n- " + said[0] + "\n", body)
        self.assertEqual(community.said_verdict(body.split("body=", 1)[1]), verdict)
        self.assertEqual(community.parse(body)["route"], dlss.STANDALONE)
        self.assertIn(f"what the check found ({said[0].rstrip('.')})", ctl_game.share_words(rec, dlss.STANDALONE, False, "", said))
        self.assertNotIn("check found", ctl_game.share_words(rec, dlss.STANDALONE, False, ""))

    def test_a_shared_result_is_about_the_route_that_was_played(self):
        """An OptiScaler session was shared as a feeder result, because the
        dropdown had moved on by then (dlss5-aio#6)."""
        a = self.app
        man = self.record(path=dlss.OPTI, components={"dlssnr": "310.8.0", "optiscaler": "v0.9", "own_fg": "x"})
        self.enter()
        rep = diagnose.Report(route=dlss.OPTI)
        rep.verdict = "The game refused OptiScaler's swapchain."
        rep.add(diagnose.BAD, "OptiScaler could not take the swapchain over.")
        for shown, installed in ((dlss.OPTI, dlss.OPTI), (dlss.FEEDER, dlss.OPTI), (dlss.FEEDER, dlss.FEEDER)):
            a.route, a._last_diag, a._last_crash = shown, rep, None
            opened = []
            with patch.object(diagnose, "_manifest", return_value={**man, "path": installed}), \
                    patch.object(community, "settings_of", return_value={"wa": 70}), \
                    patch.object(community, "record", wraps=community.record) as record, \
                    patch.object(self.shell, "ask", return_value=True) as ask, \
                    patch.object(ctl_game.webbrowser, "open", opened.append):
                a.share_result()
            record.assert_called_once()
            args, more = record.call_args
            self.assertEqual(args[1:3], (dlss.OPTI, "failed"))
            # another install's settings say nothing about this session
            self.assertEqual(more["settings"], {"wa": 70} if installed == dlss.OPTI else None, (shown, installed))
            url = urllib.parse.unquote(opened[0])
            self.assertIn(f"on the `{dlss.OPTI}` route", url)
            self.assertIn("- OptiScaler could not take the swapchain over.", url)
            self.assertIn("- build: " + ("optiscaler v0.9, dlssnr 310.8.0" if installed == dlss.OPTI else "-") + "\n", url)
            self.assertIn("OptiScaler could not take the swapchain over", ask.call_args.args[1])

    def test_the_person_says_whether_a_game_without_a_trace_was_played(self):
        """No log is what a game shows that was not started, and what one
        shows that loaded nothing: the first went out as "did not work"."""
        a = self.app
        self.record()
        self.enter()
        rep = diagnose.Report(route=dlss.FEEDER)
        rep.verdict, rep.never_ran = "Not started since the install - run the game once, then check again.", True
        a._last_diag = rep
        # a fault that is not this install's leaves it at that
        for crash in (None, wincrash.Crash("", "Game.exe", r"C:\Windows\System32\ntdll.dll", "0xC0000005", "")):
            a._last_crash = crash
            self.assertTrue(a.share_offer())
            with patch.object(self.shell, "ask", side_effect=[False, False]) as ask, \
                    patch.object(community, "record", wraps=community.record) as record:
                a.share_result()
            self.assertEqual(ask.call_args_list[0].args[1], t("ask.did_it_show"))
            self.assertEqual((record.call_args.args[2], record.call_args.kwargs["said_by"]), ("failed", "person"))
        # an install that did not finish, or was taken back, was no session
        for start in verdicts.NO_INSTALL:
            with patch.object(rep, "verdict", start + " - install again."):
                self.assertFalse(a.share_offer(), start)
        a.entry["manifest"]["complete"] = False
        self.assertFalse(a.share_offer())

    def test_a_lighter_work_area_is_offered_for_the_installed_route_only(self):
        """The page's value belongs to the route shown: after a crash at 40%
        the dropdown on another route made 50% the 'lighter' one."""
        a = self.app
        self.record(path=dlss.OPTI)
        self.enter()
        a.result = {"kind": "diagnosis", "ok": False, "ran": True, "findings": [], "title": "The game crashed"}
        a.entry["manifest"] = {"path": dlss.OPTI}
        a.route, a.settings["workres"] = dlss.OPTI, 100
        self.assertTrue(a.work_area_offer())
        a.route = dlss.NATIVE
        self.assertFalse(a.work_area_offer())
        # what the installed route reads is asked of its record
        a.route, a.game.api, a.game.bitness = dlss.OPTI, "DX11", 64
        for dxvk in (True, False):
            a.entry["manifest"] = {"path": dlss.FEEDER, "dxvk": dxvk}
            self.assertEqual(a.work_applies(dlss.FEEDER), not dxvk)

    def test_the_driver_s_reasons_say_what_the_driver_module_says(self):
        items = [SimpleNamespace(sm=sm, driver="610.47") for sm in (75, 86, 89, 120, 999)]
        items += [o for o in nvprofile.BY_KEY.values()]
        for item in items:
            for card in ((74, "600.10"), (89, "600.10"), (120, "621.47"), (None, None)):
                self.assertEqual(driverpanel.why_not(item, *card), nvprofile.why_not(item, *card))
        self.speak("zh-CN")
        self.assertEqual(driverpanel.why_not(items[0], 74, "600.10"), "需要 RTX 显卡")

    def test_the_palette_offers_no_job_while_one_runs(self):
        self.record()
        self.enter()
        jobs = {"update", "play", "did_it_work", "install_again", "install", "autopilot", "repair", "rollback",
                "uninstall", "bench", "what_will_happen", "steam", "paste_code"}

        def rows():
            f = palette.game_facts(self.app, self.g)
            return {x.id for x in palette.GAME_ACTIONS if x.shown(f)}
        self.assertLessEqual({"play", "install_again", "uninstall", "what_will_happen"}, rows())
        for action in ("", "installing", "spare"):
            self.busy(action, "updating 2/5: Harbor Lights")
            self.assertEqual(rows() & jobs, set(), action)


def literals():
    """Every text of the core modules, a field of an f-string as {x}."""
    out = []
    core = Path(said.__file__).parent
    for f in core.rglob("*.py"):
        if f.name == "said.py" or f.parent.name == "ui":
            continue
        for n in ast.walk(ast.parse(f.read_text(encoding="utf8"))):
            if isinstance(n, ast.Constant) and isinstance(n.value, str):
                out.append(" ".join(n.value.split()))
            elif isinstance(n, ast.JoinedStr):
                out.append(" ".join("".join(v.value if isinstance(v, ast.Constant) else "{x}"
                                            for v in n.values).split()))
    return out


class CoreSentenceTests(unittest.TestCase):
    """The sentences other modules write, found by their English (said.CORE):
    a reworded one would quietly come out in English again."""
    # put together from pieces: test_the_assembled_ones has the real functions
    ASSEMBLED = {"core.updated_one", "core.updated", "core.rollback_newest", "core.layer_left", "core.auto_loaded",
                 "core.auto_drawn", "core.auto_stopped", "core.auto_unfinished", "core.auto_unseen",
                 "core.auto_none_ran", "core.auto_still_running", "core.auto_elsewhere", "core.auto_no_frames",
                 "core.auto_no_feed"}

    def tearDown(self):
        i18n.use("en")

    def both(self, text, *keys):
        """`text`, a core function's own, is drawn from these keys alone."""
        i18n.use("en")
        self.assertEqual(drawn(text), text)
        i18n.use("ru")
        rest = drawn(text)
        self.assertNotRegex(rest, r"\b(the|is|was|that|with|not|and|of)\b", text)
        for key in keys:
            head = max(re.split(r"\{\w+\}", i18n.t(key)), key=len)
            self.assertIn(head, rest, key)

    def test_the_core_modules_still_write_them(self):
        texts = literals()
        for key in said.CORE:
            if key in self.ASSEMBLED:
                continue
            parts = re.split(r"\{\w+\}", i18n.t_in("en", key))
            rx = re.compile(r"\{\w+\}".join(map(re.escape, parts)))
            self.assertTrue(any(rx.search(x) for x in texts), f"{key} is written nowhere")

    def test_a_sentence_is_drawn_from_its_own_key(self):
        """No sentence is taken by a shorter one, and every field comes through."""
        for code in ("ru", "zh-CN", "es", "pt-BR"):
            i18n.use(code)
            for key in said.CORE:
                fields = {f: f"<{f}>" for f in re.findall(r"\{(\w+)\}", i18n.t_in("en", key))}
                self.assertEqual(drawn(i18n.t_in("en", key, **fields)), i18n.t(key, **fields), (code, key))

    def test_the_assembled_ones(self):
        A, O = autopilot.Attempt, autopilot.Outcome
        good = A("feeder", True, True, ours=["dxgi.dll", "a.addon64"])
        self.both(autopilot.summary(O([good], "feeder", True)), "core.auto_loaded")
        good.drawing = "drawing"
        self.both(autopilot.summary(O([good], "feeder", True)), "core.auto_drawn")
        for stopped, key in (("you pressed stop", "core.auto_stopped"),
                             ("the install did not finish", "core.auto_unfinished"),
                             ("the game was never seen running", "core.auto_unseen"),
                             ("the game is still running - the files it has open cannot be replaced while it is up",
                              "core.auto_still_running")):
            self.assertIn(stopped, " ".join(literals()))
            self.both(autopilot.summary(O([A("native", True, True)], stopped=stopped, installed="native")), key,
                      "core.auto_in_place")
        for a, key in ((A("native", True, True), "core.auto_none_ran"),
                       (A("native", True, True, elsewhere=["dxgi.dll"]), "core.auto_elsewhere"),
                       (A("native", True, True, ours=["x.dll"], drawing="no-frames"), "core.auto_no_frames"),
                       (A("native", True, True, ours=["x.dll"], drawing="frames-no-feed"), "core.auto_no_feed")):
            self.both(autopilot.summary(O([A("feeder", True, True), a], stopped="every route tried")), key,
                      "core.auto_report", "core.auto_empty")
        self.both(autopilot.summary(O([A("native")], stopped="you pressed stop", left="feeder")), "core.auto_left")
        with patch.object(installer.vulkan, "machine_dir", return_value=Path("X:/ReShade")):
            self.both(installer.machine_leftover_text(["ReShade64.json"]), "core.layer_left")
        worked = {"versions": {"renodx": "4.55"}, "record": {"path": "native", "components": {
            installer.UNPINNED_KINDS[0]: "1.2.3"}}}
        with patch.object(installer, "worked_versions", return_value=worked), \
                patch.object(installer, "_pin_missing", return_value=""):
            text = installer.rollback_check(SimpleNamespace(install_dir="X:/Game"))["text"]
        self.assertIn("1.2.3", text)
        self.both(text, "core.rollback", "core.rollback_newest")

    def test_an_updated_game(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "Game.exe").write_bytes(b"MZ new")
            g = SimpleNamespace(install_dir=root, exe=root / "Game.exe")
            for files, key in ((["dxgi.dll"], "core.updated_one"), (["a.dll", "b.dll", "c.dll", "d.dll"],
                                                                     "core.updated")):
                rec = {"files": files, "exe_stamp": [1, 1]}
                with patch.object(installer, "_previous_manifest", return_value=rec), \
                        patch.object(installer, "_options_from_data", return_value=object()):
                    text = installer.game_updated(g)["text"]
                self.assertIn(files[0], text)
                i18n.use("es")
                self.assertTrue(drawn(text).startswith("El juego se actualizó y DLSS 5 ya no está: Game.exe cambió"))
                self.both(text.replace(" and 1 more", ""), key)

    def test_a_line_cut_short_is_found_by_its_whole_sentence(self):
        for route in (dlss.FEEDER, dlss.NATIVE, dlss.STANDALONE):
            for driver in ("560.94", "610.47", "621.47"):
                warn = dlss.driver_warning(driver, route)
                if not warn:
                    continue
                line = Short(ctl_game.first_sentence(warn, 150), ctl_game.first_sentence(warn, len(warn) + 1))
                i18n.use("en")
                self.assertEqual(drawn(line), ctl_game.first_sentence(warn, 150))
                i18n.use("ru")
                self.assertIn("драйвер", drawn(line), warn[:120])

    def test_why_a_route_is_offered(self):
        for name in ("3 nothing of ours loaded", "4 the game refused the hook",
                     "5 loaded, the feed never got going", "8 the add-on crashed", "9 the model refused"):
            with patch.object(verdicts, "stage", return_value=(name, "")):
                self.both(verdicts.why_next("", "feeder") or self.fail(name))

    def test_what_a_route_asks_of_the_game_and_the_folder(self):
        i18n.use("pt-BR")
        for route, lines in dlss.CONFLICTS.items():
            for kind, line in lines:
                if kind in ("ingame", "folder"):
                    self.assertNotEqual(drawn(line), line, (route, line))

    def test_a_copy_is_the_same_sentence(self):
        i18n.use("es")
        for text in (Said("result.installed_amd", tag="v1"), Short("driver 1", "driver 1 is older than DLSS 5 itself.")):
            again = copy.deepcopy(text)
            self.assertEqual((again, type(again), drawn(again)), (text, type(text), drawn(text)))

    def test_text_of_nobody_s_stays_as_it_is(self):
        i18n.use("es")
        for text in ("C:\\Games\\the game must already.txt", "", "dxgi.dll", "0x80004005"):
            self.assertEqual(drawn(text), text)
        self.assertEqual(drawn(None), "")
        self.assertEqual(drawn(Said("status.not_from_here", why="No game executable found.")),
                         "no se pudo iniciar desde aquí (No se encontró el ejecutable del juego.)")


class SaidKeyTests(unittest.TestCase):
    def test_every_said_key_has_its_fields(self):
        """The rule test_aio_m_ui_i18n holds for t(), for Said()."""
        core = Path(said.__file__).parent
        seen = 0
        for f in (core / "ui" / "ctl_game.py", core / "ui" / "gamepage.py", core / "sessioncard.py"):
            for n in ast.walk(ast.parse(f.read_text(encoding="utf8"))):
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "Said":
                    key = n.args[0].value
                    seen += 1
                    self.assertEqual({k.arg for k in n.keywords},
                                     set(re.findall(r"\{(\w+)\}", i18n.t_in("en", key))), (f.name, n.lineno, key))
        self.assertGreater(seen, 60)

    def test_a_session_card_s_numbers_in_the_window_s_language(self):
        feed = autotune.Measured("feeder", 50, fps=48.0, frames=12431)
        opti = autotune.Measured("optiscaler", 75, model_ms=7.2)
        self.assertEqual(sessioncard.stat_line(feed), "48 fps  ·  50% work area  ·  12,431 frames")
        self.addCleanup(i18n.use, "en")
        i18n.use("ru")
        self.assertEqual(sessioncard.stat_line(feed), "48 fps  ·  рабочая область 50%  ·  12,431 кадр")
        self.assertEqual(sessioncard.stat_line(opti), "7.2 мс модели на кадр  ·  рабочая область 75%")
        self.assertEqual(sessioncard.build(None, None, None, "Harbor Lights")["headline"], "Harbor Lights запущена")


if __name__ == "__main__":
    unittest.main()
