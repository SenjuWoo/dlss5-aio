"""The System page says what it looked up, and never passes what it could not read."""
import os
import sys
os.environ.setdefault("DLSS5_AIO_OFFLINE", "1")   # tests never reach the publishers
import tempfile
import unittest
from collections import namedtuple
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import gpu, syscheck as sc


def reg(values):
    def read(_root, _key, name):
        got = values.get(name)
        if isinstance(got, Exception):
            raise got
        return got
    return read


class Checks(unittest.TestCase):
    def card(self, name, sm):
        return patch.object(gpu, "detect", lambda: (name, sm))

    def test_scheduling(self):
        with self.card("RTX 4080", 89):
            self.assertEqual(sc.scheduling(reg({"HwSchMode": 2})).state, sc.OK)
            off = sc.scheduling(reg({"HwSchMode": 1}))
            self.assertEqual((off.state, off.link), (sc.WARN, sc.GRAPHICS_PAGE))
            for unknown in ({}, {"HwSchMode": PermissionError()}):
                self.assertEqual(sc.scheduling(reg(unknown)).state, sc.NOTE)
        with self.card("RTX 3080", 86):
            self.assertEqual(sc.scheduling(reg({"HwSchMode": 1})).state, sc.NOTE)

    def test_folder_guard(self):
        name = "EnableControlledFolderAccess"
        self.assertEqual(sc.folder_guard(reg({name: 1})).state, sc.NOTE)
        self.assertEqual(sc.folder_guard(reg({})).state, sc.OK)
        self.assertEqual(sc.folder_guard(reg({name: PermissionError()})).state, sc.UNKNOWN)

    def test_driver(self):
        for version, state in ((None, sc.UNKNOWN), ("600.10", sc.WARN),
                               ("616.56", sc.OK), ("621.47", sc.OK)):
            with patch.object(gpu, "driver_version", lambda v=version: v):
                self.assertEqual(sc.driver().state, state, version)

    def test_card(self):
        with self.card("NVIDIA GeForce GTX 1080", 61):
            self.assertEqual(sc.card().state, sc.WARN)
        with self.card("NVIDIA GeForce RTX 5090", 120):
            self.assertIn("6x", sc.card().text)
        with self.card(None, None), patch.object(gpu, "other_vendor", lambda: "AMD"):
            self.assertIn("FSR", sc.card().text)

    def test_overlays_that_could_not_be_listed_are_not_called_fine(self):
        self.assertEqual(sc.overlays(["RTSS.exe", "game.exe"]).state, sc.NOTE)
        self.assertEqual(sc.overlays(["game.exe"]).state, sc.OK)
        from core import watch
        with patch.object(watch, "procs", lambda: []):
            self.assertEqual(sc.overlays().state, sc.UNKNOWN)

    def test_low_space_names_the_drive_once(self):
        usage = namedtuple("usage", "total used free")
        with tempfile.TemporaryDirectory() as a, \
                patch.object(sc.shutil, "disk_usage", lambda _d: usage(9, 9, 1024 ** 3)):
            got = sc.space([a, a])
        self.assertEqual(got.state, sc.WARN)
        self.assertEqual(got.text.count("1.0 GB"), len({Path(a).anchor.lower(),
                                                       sc.prefs.FILE.anchor.lower()}))

    def test_one_failing_check_is_named_and_the_rest_still_run(self):
        def broken():
            raise RuntimeError("fixture")
        with patch.object(sc, "windows", broken), patch("core.log.exception"):
            got = sc.run()
        self.assertEqual(len(got), 8)
        bad = next(c for c in got if c.key == "windows")
        self.assertEqual((bad.state, bad.title), (sc.UNKNOWN, "Windows"))
        order = [{"warn": 0, "unknown": 1, "note": 2, "ok": 3}[c.state] for c in got]
        self.assertEqual(order, sorted(order))


if __name__ == "__main__":
    unittest.main()
