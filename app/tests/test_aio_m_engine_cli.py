"""The command line: the options for the merged routes and the library commands."""
import io
import json
import os
os.environ.setdefault("DLSS5_AIO_OFFLINE", "1")   # tests never reach the publishers
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

APP = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(APP), str(APP / "_tools")]
import dlss5_aio as entry
from fake_pe import dll
from core import dlss, dlssupdate as du, games, installer, log, prefs, vulkan
from core.ui import ctl_library


class Command(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for target, name, value in ((prefs, "FILE", self.root / "settings.json"), (log, "start", lambda *a: None),
                                    (entry, "_console", lambda: None),
                                    (vulkan, "cleanup_machine", lambda *a: False)):
            self.enterContext(patch.object(target, name, value))

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["DLSS5-AIO.exe", *map(str, argv)]), redirect_stdout(out), redirect_stderr(err):
            try:
                code = entry.main()
            except SystemExit as e:
                code = e.code
        return code, out.getvalue(), err.getvalue()


class Failures(Command):
    def test_what_the_installer_did_not_word_is_still_one_line(self):
        game = self.root / "Game"
        game.mkdir()
        (game / "Game.exe").write_bytes(dll())
        for error in (OSError("Another AIO operation is writing to this game."), ValueError()):
            with patch.object(entry, "cli", side_effect=error), patch.object(log, "exception") as kept:
                code, out, err = self.run_main(game)
            self.assertEqual((code, out), (1, ""))
            self.assertEqual(err, f"error: {error}\n" if str(error) else "error: ValueError\n")
            kept.assert_called_once()

    def test_output_nobody_reads_does_not_fail_the_command(self):
        """PowerShell closes the pipe of a program without a console at once."""
        class Gone(io.StringIO):
            def write(self, _text):
                raise OSError(22, "Invalid argument")
            flush = write
        out = entry._Output(Gone())
        with patch.object(log, "write") as said:
            print("a line", file=out, flush=True)
            print("another", file=out, flush=True)
        said.assert_called_once()
        self.assertEqual(out.getvalue(), "")        # everything else is the stream's own

    def test_a_target_without_a_game_is_one_line(self):
        for command in ("--scan-dlls", "--update-dlls", "--restore-dlls"):
            code, out, err = self.run_main(self.root / "nothing here", command)
            self.assertEqual((code, out), (1, ""))
            self.assertEqual(err, f"error: no executable found in {self.root / 'nothing here'}\n")

    def test_a_build_is_checked_before_anything_is_read(self):
        (self.root / "Game.exe").write_bytes(dll())
        with patch.object(du, "builds", return_value=["310.9.16", "310.9.1"]), \
                patch.object(du, "update", return_value=du.Report()) as update:
            code, _out, err = self.run_main(self.root, "--update-dlls", "--build", "1.0")
            self.assertEqual(code, 2)
            self.assertIn("310.9.16, 310.9.1", err)
            self.assertEqual(self.run_main(self.root, "--scan-dlls", "--build", "310.9.1")[0], 2)
            update.assert_not_called()
            self.assertEqual(self.run_main(self.root, "--update-dlls", "--build", "310.9.1")[0], 0)
        self.assertEqual(update.call_args.args[1:], (("dlss", "dlssg", "dlssd"), "310.9.1"))

    def test_dxvk_is_not_announced_where_it_is_not_used(self):
        (self.root / "Game.exe").write_bytes(dll())
        game = games.Game("Game", self.root, self.root / "Game.exe", 64, "DX11")
        for route, said, other in ((dlss.OPTI, "--dxvk does not apply", "will render on Vulkan"),
                                   (dlss.FEEDER, "will render on Vulkan", "--dxvk does not apply")):
            found = dlss.Support(native_dlss=True, evidence=[], recommended=route, options=[route], reason="")
            with patch.object(games, "manual", return_value=game), patch.object(dlss, "detect", return_value=found):
                _code, out, _err = self.run_main(self.root, "--check", "--dxvk", "--no-gpu-pref")
            self.assertIn(said, out)
            self.assertNotIn(other, out)

    def test_a_publisher_that_did_not_answer_is_named(self):
        with patch.object(entry, "_library", return_value=[]), patch.object(entry, "_hidden", return_value=set()), \
                patch.object(du, "newest", return_value={}), \
                patch("core.runtimecatalog.unread", return_value=["intel"]):
            code, out, err = self.run_main("--scan-all")
        self.assertEqual((code, json.loads(out)["publishers_unread"]), (0, ["intel"]))
        self.assertIn("Not reached: intel", err)


class InstallOptions(Command):
    def parsed(self, *argv):
        with patch.object(entry, "cli", return_value=0) as cli:
            code, _out, err = self.run_main(self.root, *argv)
        self.assertEqual(code, 0, err)
        return cli.call_args.kwargs

    def test_every_new_option_reaches_the_install(self):
        kw = self.parsed("--route", "feeder", "--feed-helper", "--vr", "--vr-headset", "--fps-cap", "60",
                         "--highlight-protect", "--test-without-dlss", "--own", r"dlssnr=C:\a=b\x.dll",
                         "--own", "feeder=y.addon64")
        self.assertEqual((kw["route"], kw["feed_helper"], kw["vr_headset"], kw["fps_cap"], kw["highlight_protect"],
                          kw["nr_off"]), ("feeder", True, True, 60, True, True))
        self.assertEqual(kw["own_files"], {"dlssnr": r"C:\a=b\x.dll", "feeder": "y.addon64"})
        kw = self.parsed("--no-vr-headset", "--no-highlight-protect", "--fps-cap", "0")
        self.assertEqual((kw["vr_headset"], kw["highlight_protect"], kw["fps_cap"]), (False, False, 0))
        kw = self.parsed()
        self.assertEqual((kw["vr_headset"], kw["highlight_protect"], kw["fps_cap"]), (None, None, None))
        for route in ("uplift", "amd", "foveated"):
            self.assertEqual(self.parsed("--route", route)["route"], route)

    def test_bad_input_ends_before_anything_runs(self):
        game = str(self.root)
        with patch.object(entry, "cli", side_effect=AssertionError("ran")), \
                patch.object(entry, "library_command", side_effect=AssertionError("ran")):
            for argv in (["--fps-cap", "1001", game], ["--fps-cap", "-1", game], ["--fps-cap", "6e1", game],
                         ["--own", "nvapi=x.dll", game], ["--own", "dlssnr", game], ["--own", "dlssnr=", game],
                         ["--own", "feeder=a", "--own", "feeder=b", game], ["--rest", game], ["--update-al"],
                         ["--list-games", game], ["--update-all", "--route", "feeder"], ["--scan-all", "--fps-cap", "0"],
                         ["--update-all", "--restore-all"], ["--scan-dlls", game, "--test-without-dlss"],
                         ["--route", "clip", game], ["--feed-helper"]):
                with self.subTest(argv=argv):
                    self.assertEqual(self.run_main(*argv)[0], 2)

    def settings(self, route, vr=False, prev=None, headset=None, cap=None, protect=None):
        return entry._settings(route, vr, prev, headset, cap, protect)

    def test_a_reinstall_keeps_what_the_last_one_had_and_a_flag_wins(self):
        prev = installer.Options(path=dlss.OPTI, vr_headset=True, fps_cap=90, highlight_protect=True,
                                 highlight_strength=40, highlight_threshold=70)
        kept, lines = self.settings(dlss.OPTI, prev=prev)
        self.assertEqual((kept["fps_cap"], kept["vr_headset"], kept["highlight_protect"]), (90, False, False))
        self.assertIn("frame cap 90 fps", "".join(lines))
        self.assertEqual(self.settings(dlss.OPTI, prev=prev, cap=0), (
            dict(vr_headset=False, fps_cap=0, highlight_protect=False, highlight_strength=-1, highlight_threshold=-1), []))
        kept, _ = self.settings(dlss.FEEDER, vr=True, prev=prev)
        self.assertEqual((kept["vr_headset"], kept["fps_cap"], kept["highlight_protect"], kept["highlight_strength"]),
                         (True, 0, True, 40))
        kept, lines = self.settings(dlss.FEEDER, headset=True, cap=60)
        self.assertEqual((kept["vr_headset"], kept["fps_cap"], len(lines)), (False, 0, 2))

    def test_check_names_a_bad_own_file_and_every_blocker_and_writes_nothing(self):
        exe = self.root / "Game.exe"
        exe.write_bytes(Path(sys.executable).read_bytes())
        g = games.Game("Game", self.root, exe=exe, bitness=64, api="DX12")
        support = dlss.Support()
        support.options, support.recommended = [dlss.FEEDER], dlss.FEEDER
        before = sorted(p.name for p in self.root.iterdir())
        with patch.object(entry.gpu, "detect", return_value=("RTX", 89)), \
                patch.object(entry.gpu, "driver_version", return_value="610.74"), \
                patch.object(entry.gpu, "no_dlss_here", return_value=""), \
                patch.object(entry.dlss, "detect", return_value=support), \
                patch.object(entry.community, "cached", return_value={}):
            err = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(err):
                code = entry.cli(self.root, remove=False, check=True, game=g, own_files={"dlssnr": "missing.dll"})
            self.assertEqual(code, 2)
            self.assertIn("--own dlssnr", err.getvalue())
            out = io.StringIO()
            blocked = SimpleNamespace(blockers=["Close the game", "A mod manager's folder"], lines=lambda: [])
            with patch.object(installer, "check_supported", return_value=(True, "")), \
                    patch.object(installer, "preview", return_value=blocked), redirect_stdout(out):
                code = entry.cli(self.root, remove=False, check=True, game=g)
            self.assertEqual(code, 1)
            self.assertIn("status   : Close the game", out.getvalue())
            self.assertIn("blocked  : A mod manager's folder", out.getvalue())
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), before)

    def test_remove_also_takes_off_an_all_users_layer_nothing_needs(self):
        with patch.object(entry, "cli", return_value=0), patch.object(vulkan, "cleanup_machine", return_value=True) as c:
            code, out, _ = self.run_main(self.root, "--remove")
            self.assertEqual((code, c.call_count), (0, 1))
            self.assertIn("all-users list", out)
            self.run_main(self.root, "--check")
            self.assertEqual(c.call_count, 1)


class Library(Command):
    def setUp(self):
        super().setUp()
        self.found = [self.game(n) for n in ("Behind", "Current", "Guarded", "Playing", "Kept", "Hidden", "Broken")]
        self.found.append(games.Game("No exe", self.root / "No exe", error="no executable found"))
        prefs.set_("hidden_games", [str(self.root / "Hidden")])
        self.updated, self.restored = [], []
        self.catalog = {"SR": {"version": "310.9.0.0"}}
        self.entry = SimpleNamespace(family="SR", state=du.UPDATED, backup=None, to_json=lambda: {"family": "SR"})
        for target, name, value in (
                (games, "scan_all", lambda progress=None: (progress("looking"), list(self.found))[1]),
                (ctl_library, "with_manual", lambda found: found),
                (du, "newest", lambda *a, **k: self.catalog),
                (du, "scan", lambda g, fresh=False: self.scan(g)),
                (du, "outdated", lambda e, new: self.now != "Current" and bool(new)),
                (du, "missing_dependency", lambda *a: []),
                (du, "anticheat_info", lambda g: ("EAC", "found: eac.sys") if g.name == "Guarded" else ("", "")),
                (du, "running", lambda g, procs=None: "Playing.exe" if g.name == "Playing" else ""),
                (du, "held", lambda g: g.name == "Kept"),
                (du, "load_record", lambda g: []),
                (du, "update", self.update), (du, "restore", self.restore)):
            self.enterContext(patch.object(target, name, value))

    def game(self, name):
        folder = self.root / name
        folder.mkdir()
        return games.Game(name, folder, exe=folder / f"{name}.exe", bitness=64, api="DX12", source="Steam")

    def scan(self, g):
        self.now = g.name
        return [self.entry]

    def update(self, g, **kw):
        self.assertEqual(kw, {})                        # never past the anti-cheat question
        self.updated.append(g.name)
        if g.name == "Broken":
            raise PermissionError("read only")
        return du.Report(done=["SR 310.8.0.0 -> 310.9.0.0"])

    def restore(self, g, **kw):
        self.restored.append(g.name)
        if g.name == "Playing":
            return du.Report(error="Playing.exe is running", refused=du.R_RUNNING)
        return du.Report(done=["SR"])

    def document(self, *argv):
        code, out, err = self.run_main(*argv)
        doc = json.loads(out)                           # one document and nothing else
        self.assertEqual(doc["ok"], code == 0)
        self.assertIn("looking", err)
        return code, doc, {r["name"]: r for r in doc.get("games", [])}

    def test_list_and_scan_write_nothing(self):
        code, doc, rows = self.document("--list-games")
        self.assertEqual((code, len(rows), rows["Hidden"]["hidden"], rows["Behind"]["hidden"]), (0, 8, True, False))
        self.assertNotIn("runtimes", rows["Behind"])
        code, doc, rows = self.document("--scan-all")
        self.assertEqual((code, rows["Behind"]["runtimes"][0]["update"], rows["Current"]["runtimes"][0]["update"]),
                         (0, "310.9.0.0", ""))
        self.assertEqual((rows["Guarded"]["anticheat"], rows["Playing"]["running"], rows["Kept"]["kept"]),
                         ("EAC", "Playing.exe", True))
        self.assertEqual((self.updated, self.restored), ([], []))

    def test_update_all_leaves_out_what_the_window_leaves_out(self):
        code, doc, rows = self.document("--update-all")
        self.assertEqual(self.updated, ["Behind", "Broken"])
        self.assertEqual({n: r.get("state") for n, r in rows.items()}, {
            "Behind": "updated", "Current": "current", "Guarded": "left alone", "Playing": "left alone",
            "Kept": "left alone", "Hidden": "left alone", "Broken": "failed", "No exe": None})
        self.assertIn("eac.sys", rows["Guarded"]["reason"])
        self.assertEqual((code, doc["summary"]["left alone"], rows["Broken"]["error"]), (1, 4, "read only"))
        self.found = [g for g in self.found if g.name != "Broken"]
        self.assertEqual(self.document("--update-all")[0], 0)          # left alone is not a failure

    def test_update_all_without_the_publishers_lists_fails_and_touches_nothing(self):
        self.catalog = {}
        code, doc, _rows = self.document("--update-all")
        self.assertEqual((code, self.updated), (1, []))
        self.assertIn("could not be read", doc["error"])

    def test_restore_all_takes_every_game_but_a_running_one(self):
        code, _doc, rows = self.document("--restore-all")
        self.assertEqual((code, rows["Playing"]["state"], rows["Hidden"]["state"]), (0, "left alone", "restored"))
        self.assertNotIn("state", rows["No exe"])

    def test_restore_all_does_not_pass_over_a_changed_game_without_its_program(self):
        """A launcher in the middle of an update: the program is gone, the replaced files are not."""
        (self.root / "No exe").mkdir()
        du.record_path(self.found[-1]).write_text("{}", encoding="utf8")
        code, doc, rows = self.document("--restore-all")
        self.assertEqual((code, rows["No exe"]["state"], doc["summary"]["failed"]), (1, "failed", 1))
        self.assertIn("still in place", rows["No exe"]["error"])
        with patch.object(Path, "stat", side_effect=PermissionError(13, "Access is denied")):
            self.assertEqual(entry._no_exe_row(self.found[-1])["state"], "left alone")

    def test_a_library_that_cannot_be_read_is_one_json_answer(self):
        with patch.object(games, "scan_all", side_effect=OSError("disk")):
            code, out, _err = self.run_main("--list-games")
        self.assertEqual((code, json.loads(out)["error"]), (1, "disk"))

    def test_progress_never_reaches_stdout_without_a_stderr(self):
        out = io.StringIO()
        with patch.object(sys, "stderr", None), redirect_stdout(out):
            entry._say("looking")
        self.assertEqual(out.getvalue(), "")


class LibraryForReal(Command):
    """Only the stores and the network are replaced: the folder is on disk."""

    def test_a_folder_added_by_hand_is_listed_scanned_and_left_as_it_was(self):
        folder = self.root / "Fixture game"
        folder.mkdir()
        (folder / "Game.exe").write_bytes(dll("1.0.0", size=8192))
        runtime = folder / du.FILE_OF["dlss"]
        runtime.write_bytes(dll("310.1.0", size=8192))
        prefs.set_(ctl_library.MANUAL_KEY, [str(folder), "relative", str(self.root / "gone"), 5])
        dlss.forget_walk()
        before = {p.name: p.stat().st_mtime_ns for p in folder.iterdir()}
        news = {"dlss": {"version": "310.9.0.0", "label": "310.9"}}
        for catalog, update in ((news, "310.9.0.0"), ({}, "")):
            with patch.object(games, "scan_all", return_value=[]), patch.object(du, "newest", return_value=catalog):
                code, out, err = self.run_main("--scan-all")
            row, = json.loads(out)["games"]
            self.assertEqual((code, row["folder"], row["runtimes"][0]["family"], row["runtimes"][0]["update"]),
                             (0, str(folder), "dlss", update), err)
        with patch.object(games, "scan_all", return_value=[]):
            code, out, _err = self.run_main("--restore-all")
        self.assertEqual((code, json.loads(out)["games"][0]["state"]), (0, "unchanged"))
        self.assertEqual({p.name: p.stat().st_mtime_ns for p in folder.iterdir()}, before)


if __name__ == "__main__":
    unittest.main()
