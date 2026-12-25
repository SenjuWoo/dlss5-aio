"""Driver settings per game: recorded first, read back, undone exactly."""
import copy
import json
import os
import sys
os.environ.setdefault("DLSS5_AIO_OFFLINE", "1")   # tests never reach the publishers
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import gpu, ledger, nvprofile as nv, prefs

EXE = r"C:\Games\Fixture\game.exe"
OTHER = r"C:\Games\Other\game.exe"


class FakeDriver:
    """The driver's saved database; a session works on a copy of it."""

    def __init__(self):
        self.profiles = {}      # name -> {predefined, apps, mine, shipped}
        self.everywhere = {}
        self.refuses = {}       # setting id -> status
        self.drops = set()      # accepted, then not there after a save
        self.saves = 0
        self.fail_save = False
        self.on_save = None

    def profile(self, name, apps, mine=None, shipped=None, predefined=True):
        self.profiles[name] = {"predefined": predefined, "apps": [a.lower() for a in apps],
                               "mine": dict(mine or {}), "shipped": dict(shipped or {})}

    def open(self):
        return FakeSession(self)


class FakeSession:
    def __init__(self, driver):
        self.d, self.p = driver, copy.deepcopy(driver.profiles)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def find(self, exe):
        full = str(exe).replace("\\", "/").lower()
        for name, p in self.p.items():
            if full in p["apps"] or full.rsplit("/", 1)[-1] in p["apps"]:
                return nv.Profile(name, p["predefined"], len(p["apps"]), len(p["mine"]))
        return None

    def get(self, profile, setting):
        p = self.p[profile.name]
        if setting in p["mine"]:
            v = p["mine"][setting]
            same = p["shipped"].get(setting) == v
            return nv.Value(v, not same, same)
        if setting in p["shipped"]:
            return nv.Value(p["shipped"][setting], False, True)
        if setting in self.d.everywhere:
            return nv.Value(self.d.everywhere[setting], False, False, True)
        return None

    def set(self, profile, setting, value):
        if setting in self.d.refuses:
            raise nv.DriverError("refused", self.d.refuses[setting])
        self.p[profile.name]["mine"][setting] = value

    def delete(self, profile, setting):
        self.p[profile.name]["mine"].pop(setting, None)

    def create(self, name, exe, friendly):
        if name in self.p:
            raise nv.DriverError("in use", -164)
        self.p[name] = {"predefined": False, "apps": [str(exe).replace("\\", "/").lower()],
                        "mine": {}, "shipped": {}}
        return nv.Profile(name, False, 1, 0)

    def remove(self, profile):
        del self.p[profile.name]

    def save(self):
        if self.d.on_save:
            self.d.on_save()
        if self.d.fail_save:
            raise nv.NeedsAdmin("no rights", -137)
        for p in self.p.values():
            for i in self.d.drops:
                p["mine"].pop(i, None)
        self.d.saves += 1
        self.d.profiles = copy.deepcopy(self.p)

    def export(self, path):
        Path(path).write_text("driver settings", encoding="utf8")


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.driver = FakeDriver()
        for p in (patch.object(prefs, "FILE", Path(tmp.name) / "settings.json"),
                  patch.object(nv, "backend", self.driver),
                  patch.object(gpu, "driver_version", lambda: "621.47")):
            p.start()
            self.addCleanup(p.stop)

    def choice(self, key, exe=EXE):
        return nv.read(exe).states[key].choice

    def mine(self, name="Fixture"):
        return self.driver.profiles[name]["mine"]


class Names(unittest.TestCase):
    def test_a_path_with_an_emoji_reaches_the_driver(self):
        for path in ("Games/\U0001f3ae Arcade/Game.exe", "Games/Plain/Game.exe"):
            held = nv._wide(path)
            self.assertEqual((held.value, len(held)), (path, 2048))
        self.assertEqual(len(nv._wide("\U0001f3ae" * 3000).value.encode("utf-16-le")) // 2, 2046)


class Options(unittest.TestCase):
    def test_no_setting_belongs_to_two_options(self):
        seen = {}
        for o in nv.OPTIONS:
            for i in o.ids:
                self.assertNotIn(i, seen, f"{o.key} and {seen.get(i)}")
                seen[i] = o.key

    def test_choices_only_set_what_the_option_owns_and_differ(self):
        for o in nv.OPTIONS:
            self.assertTrue(o.choices or o.number, o.key)
            for ch in o.choices:
                self.assertTrue(ch.ids and set(ch.ids) <= set(o.ids), (o.key, ch.key))
                self.assertEqual(nv._named(o, ch.ids), ch.key)

    def test_structures_match_the_driver_layout(self):
        import ctypes
        self.assertEqual([ctypes.sizeof(x) for x in nv._structs()], [0x3020, 0x500C, 0x1014])

    def test_card_and_driver_gates(self):
        fg = nv.BY_KEY["fg_mode"]
        self.assertIn("RTX 40", nv.why_not(fg, 86, "621.47"))
        self.assertEqual(nv.why_not(fg, 89, "621.47"), "")
        x4 = next(c for c in fg.choices if c.key == "x4")
        self.assertIn("RTX 50", nv.why_not(x4, 89, "621.47"))
        self.assertIn("610.47", nv.why_not(nv.BY_KEY["nr_preset"], 120, "600.10"))
        self.assertEqual(nv.why_not(fg, None, None), "")

    def test_api_gate(self):
        self.assertFalse(nv.for_api(nv.BY_KEY["aniso"], "dx12"))
        self.assertTrue(nv.for_api(nv.BY_KEY["aniso"], "D3D11"))
        self.assertTrue(nv.for_api(nv.BY_KEY["aniso"], ""))


class Writing(Case):
    def test_shipped_profile_is_used_and_put_back(self):
        self.driver.profile("Fixture", ["game.exe"], mine={nv.POWER: 5}, shipped={nv.FILTERING: 0})
        before = copy.deepcopy(self.driver.profiles)
        rep = nv.apply(EXE, "Fixture", {"power": "max", "fps_cap": 117, "filtering": "high"})
        self.assertEqual((sorted(rep.done), rep.failed), (["filtering", "fps_cap", "power"], {}))
        self.assertEqual(self.choice("power"), "max")
        self.assertEqual(self.choice("fps_cap"), "117")
        self.assertEqual(nv.restore(EXE), (3, 0))
        self.assertEqual(self.driver.profiles, before)
        self.assertEqual(ledger.targets(nv.KIND), [])

    def test_new_profile_holds_only_this_program_and_goes_again(self):
        rep = nv.apply(EXE, "Fixture", {"sr_preset": "k"})
        self.assertEqual(rep.profile, "Fixture (DLSS 5 AIO)")
        self.assertEqual(self.choice("sr_preset", OTHER), nv.DEFAULT)
        nv.apply(EXE, "Fixture", {"sr_preset": nv.DEFAULT})
        self.assertEqual(self.driver.profiles, {})
        self.assertEqual(ledger.targets(nv.KIND), [])

    def test_profile_name_already_taken(self):
        self.driver.profile("Fixture (DLSS 5 AIO)", ["else.exe"], predefined=False)
        rep = nv.apply(EXE, "Fixture", {"vsync": "off"})
        self.assertEqual(rep.profile, "Fixture (DLSS 5 AIO 2)")
        nv.restore(EXE)
        self.assertEqual(list(self.driver.profiles), ["Fixture (DLSS 5 AIO)"])

    def test_profile_someone_added_to_is_kept(self):
        nv.apply(EXE, "Fixture", {"sr_preset": "k"})
        self.mine("Fixture (DLSS 5 AIO)")[nv.VSYNC] = 1
        nv.restore(EXE)
        self.assertEqual(self.mine("Fixture (DLSS 5 AIO)"), {nv.VSYNC: 1})

    def test_second_change_keeps_the_first_original(self):
        self.driver.profile("Fixture", ["game.exe"], mine={nv.FPS_CAP: 60})
        nv.apply(EXE, "Fixture", {"fps_cap": 100})
        nv.apply(EXE, "Fixture", {"fps_cap": 140})
        nv.restore(EXE)
        self.assertEqual(self.mine(), {nv.FPS_CAP: 60})

    def test_value_changed_since_is_left_and_named(self):
        self.driver.profile("Fixture", ["game.exe"])
        nv.apply(EXE, "Fixture", {"fps_cap": 100, "vsync": "off"})
        self.mine()[nv.FPS_CAP] = 90
        self.assertFalse(nv.read(EXE).states["fps_cap"].ours)
        self.assertEqual(nv.restore(EXE), (1, 1))
        self.assertEqual(self.mine(), {nv.FPS_CAP: 90})

    def test_giving_back_a_choice_made_elsewhere_can_be_undone(self):
        self.driver.profile("Fixture", ["game.exe"], mine={nv.VSYNC: 0x47814940})
        nv.apply(EXE, "Fixture", {"vsync": nv.DEFAULT})
        self.assertEqual(self.mine(), {})
        nv.restore(EXE)
        self.assertEqual(self.mine(), {nv.VSYNC: 0x47814940})

    def test_record_is_on_disk_before_the_driver_is_told(self):
        seen = []
        self.driver.on_save = lambda: seen.append(ledger.held(nv.KIND, EXE))
        nv.apply(EXE, "Fixture", {"power": "max"})
        self.assertEqual(seen[0][nv._name(nv.POWER)], {"was": ledger.ABSENT, "wrote": 1})

    def test_unreadable_record_stops_before_any_write(self):
        self.driver.profile("Fixture", ["game.exe"])
        ledger.path().write_text("{broken", encoding="utf8")
        with self.assertRaises(ledger.Unreadable):
            nv.apply(EXE, "Fixture", {"power": "max"})
        self.assertEqual(self.driver.saves, 0)
        self.assertEqual(ledger.path().read_text(encoding="utf8"), "{broken")

    def test_refused_option_does_not_take_the_others_with_it(self):
        self.driver.profile("Fixture", ["game.exe"], mine={nv.ULL: 7})
        self.driver.refuses[nv.PRERENDER] = -160
        rep = nv.apply(EXE, "Fixture", {"latency": "ultra", "power": "max"})
        self.assertEqual(rep.done, ["power"])
        self.assertIn("latency", rep.failed)
        self.assertEqual(self.mine(), {nv.ULL: 7, nv.POWER: 1})
        self.assertEqual(list(ledger.held(nv.KIND, EXE)), [nv._name(nv.POWER)])

    def test_setting_the_driver_drops_is_not_called_done(self):
        self.driver.profile("Fixture", ["game.exe"])
        self.driver.drops.add(nv.SMOOTH)
        rep = nv.apply(EXE, "Fixture", {"smooth_motion": "on"})
        self.assertEqual((rep.done, list(rep.failed)), ([], ["smooth_motion"]))
        self.assertEqual(ledger.targets(nv.KIND), [])

    def test_refused_save_changes_nothing_and_records_nothing(self):
        self.driver.profile("Fixture", ["game.exe"], mine={nv.POWER: 5})
        self.driver.fail_save = True
        with self.assertRaises(nv.NeedsAdmin):
            nv.apply(EXE, "Fixture", {"power": "max"})
        self.driver.fail_save = False
        self.assertEqual((nv.changed(), nv.restore(EXE)), ([], (0, 0)))
        self.assertEqual(self.mine(), {nv.POWER: 5})

    def test_nvidias_own_value_counts_as_set(self):
        self.driver.profile("Fixture", ["game.exe"], shipped={nv.FILTERING: 0})
        rep = nv.apply(EXE, "Fixture", {"filtering": "quality"})
        self.assertEqual((rep.done, rep.failed, self.driver.saves), (["filtering"], {}, 0))

    def test_driver_reset_is_seen_and_put_back_on_request(self):
        self.driver.profile("Fixture", ["game.exe"])
        nv.apply(EXE, "Fixture", {"fps_cap": 117, "power": "max"})
        self.mine().clear()
        self.assertEqual(sorted(nv.read(EXE).lost), ["fps_cap", "power"])
        self.assertEqual(sorted(nv.reapply(EXE, "Fixture").done), ["fps_cap", "power"])
        self.assertEqual(nv.read(EXE).lost, [])
        nv.restore(EXE)
        self.assertEqual(self.mine(), {})

    def test_whole_driver_file_is_backed_up_once(self):
        rep = nv.apply(EXE, "Fixture", {"power": "max"})
        f = Path(rep.backup)
        self.assertEqual(f.name, "before-aio-621.47.nvidiaProfiles")
        f.write_text("first copy", encoding="utf8")
        nv.apply(EXE, "Fixture", {"power": "adaptive"})
        self.assertEqual(f.read_text(encoding="utf8"), "first copy")

    def test_bad_choices_never_open_the_driver(self):
        self.driver.open = lambda: self.fail("opened")
        rep = nv.apply(EXE, "x", {"fps_cap": 5, "sr_mode": "nope", "zz": "1"})
        self.assertEqual(sorted(rep.failed), ["fps_cap", "sr_mode", "zz"])

    def test_the_persons_value_comes_back_after_the_one_nvidia_ships(self):
        """The driver calls a value equal to NVIDIA's own NVIDIA's, not ours."""
        shipped = next(c for c in nv.BY_KEY["filtering"].choices if c.key == "quality").ids[nv.FILTERING]
        profile = self.driver.profile("Fixture", ["game.exe"], mine={nv.FILTERING: 10}, shipped={nv.FILTERING: shipped})
        self.assertEqual(nv.apply(EXE, "Fixture", {"filtering": "quality"}).done, ["filtering"])
        self.assertEqual(nv.read(EXE).lost, [])
        nv.apply(EXE, "Fixture", {"filtering": "high"})
        nv.apply(EXE, "Fixture", {"filtering": "quality"})
        self.assertEqual(nv.restore(EXE), (1, 0))
        self.assertEqual((profile or self.driver.profiles["Fixture"])["mine"], {nv.FILTERING: 10})

    def test_a_second_write_that_is_refused_leaves_the_first_one_ours(self):
        self.driver.profile("Fixture", ["game.exe"])
        for way in ("save", "setting"):
            with self.subTest(way):
                nv.apply(EXE, "Fixture", {"power": "max"})
                if way == "save":
                    self.driver.fail_save = True
                    with self.assertRaises(nv.DriverError):
                        nv.apply(EXE, "Fixture", {"power": "normal"})
                else:
                    self.driver.refuses[nv.POWER] = -1
                    self.assertEqual(list(nv.apply(EXE, "Fixture", {"power": "normal"}).failed), ["power"])
                self.driver.fail_save = False
                self.driver.refuses.clear()
                self.assertTrue(nv.read(EXE).states["power"].ours)
                self.assertEqual(nv.restore(EXE), (1, 0))
                self.assertEqual((self.driver.profiles["Fixture"]["mine"], nv.changed()), ({}, []))

    def test_inherited_value_is_shown_but_not_called_the_games(self):
        self.driver.profile("Fixture", ["game.exe"])
        self.driver.everywhere[nv.POWER] = 1
        state = nv.read(EXE).states["power"]
        self.assertEqual((state.choice, state.everywhere), (nv.DEFAULT, "max"))


class Ledger(Case):
    def test_paths_that_differ_only_in_spelling_are_one_program(self):
        ledger.hold("driver", r"C:\Games\A\b.exe", "A", {"x": {"was": 1, "wrote": 2}})
        self.assertEqual(ledger.held("driver", "c:/games/a/B.EXE"), {"x": {"was": 1, "wrote": 2}})

    def test_newer_record_is_not_touched(self):
        text = json.dumps({"version": 99, "held": {}, "log": []})
        ledger.path().write_text(text, encoding="utf8")
        with self.assertRaises(ledger.Unreadable):
            ledger.hold("driver", EXE, "", {"x": {"was": 1, "wrote": 2}})
        with patch("core.log.write"):
            ledger.note("driver", "A", "text")
        self.assertEqual(ledger.path().read_text(encoding="utf8"), text)

    def test_history_is_bounded_and_newest_first(self):
        with patch.object(ledger, "LOG_KEEP", 3):
            for n in range(5):
                ledger.note("driver", "A", f"line {n}")
        self.assertEqual([x["text"] for x in ledger.history()], ["line 4", "line 3", "line 2"])


if __name__ == "__main__":
    unittest.main()
