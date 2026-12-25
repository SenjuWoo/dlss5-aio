"""Windows settings per game: only this tool's words, put back exactly."""
import os
import sys
os.environ.setdefault("DLSS5_AIO_OFFLINE", "1")   # tests never reach the publishers
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import gpupref, ledger, prefs, tweaks as tw

EXE = r"C:\Games\Fixture\game.exe"
L, G = (tw.LAYERS, EXE.lower()), (tw.GRAPHICS, EXE.lower())


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.reg = tw.Memory()
        for p in (patch.object(prefs, "FILE", Path(tmp.name) / "settings.json"),
                  patch.object(tw, "backend", self.reg)):
            p.start()
            self.addCleanup(p.stop)


class Words(Case):
    def test_every_choice_goes_in_and_out_leaving_nothing(self):
        for o in tw.OPTIONS:
            for ch in o.choices:
                rep = tw.apply(EXE, "Fixture", {o.key: ch.key})
                self.assertEqual((rep.done, rep.failed), ([o.key], {}))
                state = tw.read(EXE)[o.key]
                self.assertEqual((state.choice, state.ours), (ch.key, True))
            self.assertEqual(tw.restore(EXE), (1, 0))
            self.assertEqual(self.reg.values, {})
        self.assertEqual(ledger.targets(tw.KIND), [])

    def test_other_words_keep_their_place(self):
        self.reg.values[L] = "~ WIN8RTM RUNASADMIN 256COLOR"
        tw.apply(EXE, "Fixture", {"fso": "off", "admin": tw.DEFAULT})
        self.assertEqual(self.reg.values[L], "~ WIN8RTM 256COLOR DISABLEDXMAXIMIZEDWINDOWEDMODE")
        self.assertEqual(tw.restore(EXE), (2, 0))
        self.assertEqual(self.reg.values[L], "~ WIN8RTM RUNASADMIN 256COLOR")

    def test_text_without_the_tilde_comes_back_byte_for_byte(self):
        self.reg.values[L] = "RUNASADMIN"
        tw.apply(EXE, "Fixture", {"dpi": "enhanced"})
        self.assertEqual(self.reg.values[L], "~ RUNASADMIN GDIDPISCALING DPIUNAWARE")
        tw.restore(EXE)
        self.assertEqual(self.reg.values[L], "RUNASADMIN")

    def test_undo_after_windows_added_a_word_removes_only_ours(self):
        tw.apply(EXE, "Fixture", {"dpi": "game", "gpu": "saving"})
        self.reg.values[L] += " WIN7RTM"
        self.reg.values[G] += "SwapEffectUpgradeEnable=0;"
        self.assertEqual(tw.restore(EXE), (2, 0))
        self.assertEqual(self.reg.values, {L: "~ WIN7RTM", G: "SwapEffectUpgradeEnable=0;"})

    def test_a_second_option_after_somebody_elses_word_goes_back_too(self):
        """The text with our first word in it was taken for what was there before."""
        tw.apply(EXE, "Fixture", {"fso": "off", "gpu": "high"})
        self.reg.values[L] += " WIN7RTM"
        self.reg.values[G] += "SwapEffectUpgradeEnable=1;"
        tw.apply(EXE, "Fixture", {"admin": "on", "gpu": "saving"})
        self.assertEqual(tw.restore(EXE), (3, 0))
        self.assertEqual(self.reg.values, {L: "~ WIN7RTM", G: "SwapEffectUpgradeEnable=1;"})

    def test_the_persons_word_comes_back_when_the_text_changed_in_between(self):
        self.reg.values[L] = "~ RUNASADMIN"
        tw.apply(EXE, "Fixture", {"admin": tw.DEFAULT})
        self.reg.values[L] = "~ WIN8RTM"
        tw.apply(EXE, "Fixture", {"dpi": "game"})
        self.assertEqual(tw.restore(EXE), (2, 0))
        self.assertEqual(sorted(self.reg.values[L].split()), ["RUNASADMIN", "WIN8RTM", "~"])

    def test_a_second_write_that_is_refused_leaves_the_first_one_ours(self):
        tw.apply(EXE, "Fixture", {"gpu": "high"})
        with patch.object(self.reg, "set", side_effect=PermissionError(13, "access denied")):
            self.assertEqual(list(tw.apply(EXE, "Fixture", {"gpu": "saving"}).failed), ["gpu"])
        self.assertTrue(tw.read(EXE)["gpu"].ours)
        self.assertEqual(tw.restore(EXE), (1, 0))
        self.assertEqual(self.reg.values, {})

    def test_a_choice_made_here_takes_the_installs_over(self):
        """One registry value, two records: whichever was undone last put
        the other one's High performance back."""
        both = type("Both", (), {"get": lambda _s, n: self.reg.get(tw.GRAPHICS, n),
                                 "set": lambda _s, n, v: self.reg.set(tw.GRAPHICS, n, v),
                                 "delete": lambda _s, n: self.reg.delete(tw.GRAPHICS, n)})()
        for choice, stays in (("saving", {G: "GpuPreference=1;"}), ("high", {G: "GpuPreference=2;"}), (tw.DEFAULT, {})):
            for undo_first in ("install", "setting"):
                with self.subTest(choice, first=undo_first), patch.object(gpupref, "backend", both):
                    records, _theirs = gpupref.apply([EXE])
                    self.assertEqual(self.reg.values, {G: "GpuPreference=2;"})
                    tw.apply(EXE, "Fixture", {"gpu": choice}, installs=records)
                    self.assertEqual(self.reg.values, stays)
                    if undo_first == "install":
                        gpupref.restore(records)
                        self.assertEqual(self.reg.values, stays)
                    tw.restore(EXE)
                    self.assertEqual(self.reg.values, {})
                    gpupref.restore(records)
                    self.assertEqual((self.reg.values, ledger.targets(tw.KIND)), ({}, []))

    def test_a_choice_changed_since_is_left(self):
        tw.apply(EXE, "Fixture", {"dpi": "game"})
        self.reg.values[L] = "~ DPIUNAWARE"
        self.assertEqual(tw.restore(EXE), (0, 1))
        self.assertEqual(self.reg.values[L], "~ DPIUNAWARE")
        self.assertEqual(ledger.targets(tw.KIND), [])

    def test_value_of_another_type_is_never_written(self):
        self.reg.values[L] = 7
        self.assertTrue(tw.read(EXE)["fso"].blocked)
        rep = tw.apply(EXE, "Fixture", {"fso": "off", "gpu": "high"})
        self.assertEqual((rep.done, list(rep.failed)), (["gpu"], ["fso"]))
        self.assertEqual(self.reg.values[L], 7)

    def test_word_without_a_value_survives(self):
        self.reg.values[G] = "foo;GpuPreference=1;AutoHDREnable=2097;"
        tw.apply(EXE, "Fixture", {"gpu": "high"})
        self.assertEqual(self.reg.values[G], "foo;GpuPreference=2;AutoHDREnable=2097;")

    def test_record_comes_before_the_write(self):
        def refuse(*_a, **_k):
            raise OSError("no space")
        with patch.object(ledger, "hold", refuse):
            rep = tw.apply(EXE, "Fixture", {"admin": "on"})
        self.assertIn("admin", rep.failed)
        self.assertEqual(self.reg.values, {})

    def test_damaged_record_stops_before_any_write(self):
        ledger.path().write_text("[]", encoding="utf8")
        with self.assertRaises(ledger.Unreadable):
            tw.apply(EXE, "Fixture", {"admin": "on"})
        self.assertEqual(self.reg.values, {})

    def test_windows_own_let_windows_decide_is_the_default(self):
        self.reg.values[G] = "GpuPreference=0;"
        self.assertEqual(tw.read(EXE)["gpu"].choice, tw.DEFAULT)


class Label(Case):
    def setUp(self):
        super().setUp()
        self.value = None
        p = patch.object(tw, "indicator", lambda: self.value)
        p.start()
        self.addCleanup(p.stop)

    def run_reg(self, args):
        self.value = None if args[0] == "delete" else int(args[args.index("/d") + 1])

    def test_off_puts_back_absence_or_the_old_number(self):
        for before in (None, 0):
            self.value = before
            self.assertTrue(tw.set_indicator(True, self.run_reg))
            self.assertEqual(self.value, 1024)
            self.assertFalse(tw.set_indicator(False, self.run_reg))
            self.assertEqual(self.value, before)
            self.assertEqual(ledger.held(tw.KIND), {})

    def test_turned_on_by_someone_else_is_only_turned_off(self):
        self.value = 1
        tw.set_indicator(False, self.run_reg)
        self.assertEqual(self.value, 0)

    def test_refused_prompt_leaves_no_record(self):
        def refuse(_args):
            raise OSError("administrator rights were not given")
        with self.assertRaises(OSError):
            tw.set_indicator(True, refuse)
        self.assertEqual((self.value, ledger.held(tw.KIND)), (None, {}))


class Elevated(unittest.TestCase):
    def test_the_tool_started_as_administrator_is_windows_own(self):
        import ctypes
        from core import systools
        asked = []

        class Shell:
            @staticmethod
            def ShellExecuteExW(info):
                asked.append(info._obj.lpFile)
                return 0
        own = systools.system_tool("reg")
        with tempfile.TemporaryDirectory() as other, patch.dict(os.environ, {"SystemRoot": other}), \
                patch.object(ctypes, "WinDLL", return_value=Shell()):
            with self.assertRaises(OSError):
                tw._elevated(["add", "nothing"])
        self.assertEqual(asked, [own])


class Caches(unittest.TestCase):
    def test_only_the_known_folders_are_emptied(self):
        with tempfile.TemporaryDirectory() as tmp:
            local = Path(tmp) / "Local"
            keep = local / "NVIDIA" / "NGX" / "model.bin"
            gone = [local / "NVIDIA" / "DXCache" / "a.toc", local / "D3DSCache" / "x" / "b.val"]
            for f in (keep, *gone):
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_bytes(b"12345")
            with patch.dict(os.environ, {"LOCALAPPDATA": str(local)}):
                self.assertEqual(tw.cache_size(), 10)
                self.assertEqual(tw.clear_caches(), (10, 0))
                self.assertEqual(tw.cache_size(), 0)
            self.assertTrue(keep.is_file())
            self.assertFalse(any(f.exists() for f in gone))


if __name__ == "__main__":
    unittest.main()
