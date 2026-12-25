"""One-click goals pick only what fits; "put everything back" undoes in the
right order and carries on past a failure."""
import os
import sys
os.environ.setdefault("DLSS5_AIO_OFFLINE", "1")   # tests never reach the publishers
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import dlssupdate, installer, ledger, nvprofile as nv, prefs, putback, recipes, remixdl, tweaks


class Goals(unittest.TestCase):
    def test_every_goal_names_real_options(self):
        for recipe in recipes.RECIPES:
            with self.subTest(recipe.key):
                for key, choice in recipes.changes(recipe, 120, "621.47", "DX11", 144).items():
                    nv._wanted(nv.BY_KEY[key], choice)      # raises for one it does not offer

    def test_what_the_pc_or_the_game_cannot_use_is_left_out(self):
        speed = recipes.BY_KEY["speed"]
        self.assertNotIn("fg_dll", recipes.changes(speed, 86, "621.47", "DX12"))
        self.assertIn("fg_dll", recipes.changes(speed, 89, "621.47", "DX12"))
        latency = recipes.BY_KEY["latency"]
        self.assertIn("latency", recipes.changes(latency, 89, "621.47", "DX11"))
        self.assertNotIn("latency", recipes.changes(latency, 89, "621.47", "DX12"))
        self.assertNotIn("sr_dll", recipes.changes(recipes.BY_KEY["picture"], 61, "621.47", "DX12"))

    def test_frame_cap_stays_below_the_monitor(self):
        self.assertEqual([recipes.cap_for(h) for h in (60, 120, 144, 165, 240, 360)],
                         [57, 117, 140, 161, 234, 351])
        self.assertGreaterEqual(recipes.monitor_hz(), 20)

    def test_active_goal_is_named_only_when_all_of_it_is_set(self):
        want = recipes.changes(recipes.BY_KEY["quiet"], 89, "621.47", "DX12", 120)
        states = {k: nv.State(nv.DEFAULT, {}) for k in nv.BY_KEY}
        self.assertEqual(recipes.active(states, 89, "621.47", "DX12", 120), "")
        states.update({k: nv.State(v, {}) for k, v in want.items()})
        self.assertEqual(recipes.active(states, 89, "621.47", "DX12", 120), "quiet")
        states["power"] = nv.State("max", {})
        self.assertEqual(recipes.active(states, 89, "621.47", "DX12", 120), "")


class PutBack(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.swap(prefs, "FILE", self.dir / "settings.json")
        self.did = []

    def swap(self, target, name, value):
        p = patch.object(target, name, value)
        p.start()
        self.addCleanup(p.stop)

    def game(self, name, installed=True):
        return SimpleNamespace(name=name, installed=installed, install_dir=self.dir / name,
                               folder=self.dir / name, exe=self.dir / name / "g.exe")

    def test_an_unreadable_record_is_not_an_empty_one(self):
        ledger.hold(tweaks.KIND, self.dir / "g.exe", "G", {"gpu": {"was": ledger.ABSENT, "wrote": ["GpuPreference=2"]}})
        whole = ledger.path().read_text(encoding="utf8")
        self.assertEqual((ledger.problem(), len(putback.find([]))), ("", 1))
        for text in (whole[:-20], "", '{"version": 1, "held": {"windows": []}}',
                     '{"version": 1, "held": {"windows": {"x": {"items": 5}}}}',
                     '{"version": 1, "held": {"windows": {"x": {"items": {"fso": "off"}}}}, "log": []}',
                     '{"version": 1, "held": {}, "log": {"old": "history"}}', "[" * 200_000):
            ledger.path().write_text(text, encoding="utf8")
            self.assertEqual(putback.find([]), [])
            self.assertIn("changes.json", ledger.problem())
            with self.assertRaises(ledger.Unreadable):
                ledger.hold(tweaks.KIND, "x.exe", "", {"gpu": {"was": 1, "wrote": 2}})
            self.assertEqual(ledger.path().read_text(encoding="utf8"), text)
        ledger.path().unlink()
        self.assertEqual(ledger.problem(), "")

    def world(self, running=()):
        """The modules' undo functions, recording instead of doing."""
        def uninstall(g, on_log=None):
            self.did.append(("install", g.name))
            if g.name == "Broken":
                raise installer.InstallError("The install record could not be read.")

        def files(g, families=None):
            self.did.append(("files", g.name))
            return dlssupdate.Report()

        def driver(exe):
            self.did.append(("driver", exe))
            return 1, 2
        rows = {"A": [{"path": "nvngx_dlss.dll"}, {"path": "bin/nvngx_dlss.dll"}]}
        self.swap(installer, "uninstall", uninstall)
        self.swap(dlssupdate, "restore", files)
        self.swap(dlssupdate, "load_record", lambda g: rows.get(g.name, []))
        self.swap(dlssupdate, "running", lambda g, procs=None: "g.exe" if g.name in running else "")
        self.swap(nv, "changed", lambda: [{"target": r"C:\x\g.exe", "game": "A", "items": {"sr_preset": {}}}])
        self.swap(nv, "restore", driver)
        self.swap(tweaks, "changed", lambda: [])
        self.swap(tweaks, "indicator_ours", lambda: False)

    def test_the_list_and_the_order(self):
        self.world()
        items = putback.find([self.game("A"), self.game("B", installed=False)])
        self.assertEqual([(i.kind, i.game, i.detail) for i in items],
                         [("install", "A", ""), ("files", "A", "nvngx_dlss.dll"),
                          ("driver", "A", "Upscaling model")])
        got = putback.run(list(reversed(items)))
        self.assertEqual([d[0] for d in self.did], ["install", "files", "driver"])
        self.assertEqual((len(got.done), got.skipped, got.kept[0][1]), (3, [], 2))
        # uninstall and restore write their own lines
        self.assertEqual([(h["kind"], h["text"]) for h in ledger.history()],
                         [("undo", "Driver settings are back to what they were")])

    def test_a_remix_mod_goes_last_and_files_that_stay_are_counted(self):
        self.world()
        g = self.game("A")
        self.swap(dlssupdate, "restore", lambda g, families=None: dlssupdate.Report(kept=1))
        self.swap(remixdl, "installed", lambda d: {"mod_url": "https://github.com/who/mod"} if d == g.install_dir else None)
        self.swap(remixdl, "remove", lambda d, log=None: self.did.append(("mod", d)) or [])
        items = putback.find([g])
        self.assertEqual([(i.kind, i.detail, i.keys) for i in items],
                         [("install", "", []), ("files", "nvngx_dlss.dll", []), ("mod", "who/mod", []),
                          ("driver", "Upscaling model", ["sr_preset"])])
        got = putback.run(list(reversed(items)))
        self.assertEqual([d[0] for d in self.did], ["install", "mod", "driver"])
        self.assertEqual([(i.kind, n) for i, n in got.kept], [("files", 1), ("driver", 2)])
        self.assertIn("RTX Remix mod removed", [h["text"] for h in ledger.history()])

    def test_a_failure_and_a_running_game_do_not_stop_the_rest(self):
        self.world(running=("Busy",))
        with patch("core.log.exception"):
            got = putback.run(putback.find([self.game("Broken"), self.game("Busy"), self.game("Good")]))
        self.assertEqual({i.game: why for i, why in got.skipped},
                         {"Broken": "The install record could not be read.", "Busy": "g.exe is running"})
        self.assertIn(("install", "Good"), self.did)
        self.assertNotIn(("install", "Busy"), self.did)

    def test_stop_is_between_two_items(self):
        self.world()
        items = putback.find([self.game("A"), self.game("C")])
        got = putback.run(items, stop=lambda: len(self.did) >= 1)
        self.assertEqual(len(got.done), 1)
        self.assertEqual({why for _i, why in got.skipped}, {"stopped"})


if __name__ == "__main__":
    unittest.main()
