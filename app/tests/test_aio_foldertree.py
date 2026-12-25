"""The shared walk over a game folder: order, limits, links and the cache."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import foldertree as ft  # noqa: E402


class FolderTreeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="aio_tree_")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        for name in ("a/a1/a2", "b", "mods/x/y/z"):
            (self.root / name).mkdir(parents=True)
        (self.root / "Game.exe").write_bytes(b"MZ")
        (self.root / "b" / "nvngx_dlss.dll").write_bytes(b"MZ")

    def rel(self, walk):
        return [os.path.relpath(r, self.root).replace("\\", "/") for r, _d, _f in walk]

    def test_same_folders_as_os_walk_shallow_ones_first(self):
        walk = ft.Walk(self.root)
        got = self.rel(walk)
        self.assertEqual(sorted(got), sorted(os.path.relpath(r, self.root).replace("\\", "/")
                                             for r, _d, _f in os.walk(self.root)))
        self.assertEqual([g.count("/") for g in got[1:]], sorted(g.count("/") for g in got[1:]))
        self.assertEqual(walk.stopped, ft.COMPLETE)

    def test_taking_a_name_out_keeps_the_walk_out(self):
        got = []
        for root, dirs, _files in ft.Walk(self.root):
            got.append(os.path.relpath(root, self.root).replace("\\", "/"))
            dirs[:] = [d for d in dirs if d != "mods"]
        self.assertNotIn("mods/x", got)
        self.assertIn("a/a1/a2", got)

    def test_depth_and_limits_say_why_they_stopped(self):
        self.assertNotIn("a/a1", self.rel(ft.Walk(self.root, depth=1)))
        few = ft.Walk(self.root, folders=2)
        self.assertEqual(len(self.rel(few)), 2)
        self.assertEqual(few.stopped, ft.FOLDERS)
        slow = ft.Walk(self.root, seconds=-1)
        self.assertEqual(self.rel(slow), ["."])       # the top is always read
        self.assertEqual(slow.stopped, ft.TIME)

    def test_a_folder_that_cannot_be_read_is_empty(self):
        self.assertEqual(ft.listing(self.root / "nowhere")[:2], ((), ()))

    def test_a_junction_is_followed_and_a_loop_ends(self):
        try:
            import _winapi
            other = tempfile.TemporaryDirectory(prefix="aio_other_")
            self.addCleanup(other.cleanup)
            (Path(other.name) / "Engine.dll").write_bytes(b"MZ")
            for name, to in (("Engine", other.name), ("a/back", str(self.root))):
                _winapi.CreateJunction(to, str(self.root / name))
                self.addCleanup(os.rmdir, self.root / name)
        except (ImportError, AttributeError, OSError) as e:
            self.skipTest(f"no junctions here: {e}")
        files = [f for _r, _d, fs in ft.Walk(self.root) for f in fs]
        self.assertIn("Engine.dll", files)
        self.assertEqual(files.count("Game.exe"), 1)

    def test_a_scan_reads_each_folder_once_and_forgets_at_the_end(self):
        real = os.scandir
        with patch.object(ft.os, "scandir", side_effect=real) as scandir:
            with ft.shared():
                first = self.rel(ft.Walk(self.root))
                once = scandir.call_count
                with ft.shared():
                    self.assertEqual(self.rel(ft.Walk(self.root)), first)
                self.assertEqual(self.rel(ft.Walk(self.root)), first)
                self.assertEqual(scandir.call_count, once)
                (self.root / "b" / "new.dll").write_bytes(b"MZ")
                self.assertNotIn("new.dll", ft.listing(self.root / "b")[1])
                ft.forget(self.root / "b")
                self.assertIn("new.dll", ft.listing(self.root / "b")[1])
            self.rel(ft.Walk(self.root))
            self.rel(ft.Walk(self.root))
            self.assertEqual(scandir.call_count, once * 3 + 1)
        self.assertEqual((ft._kept, ft._names), ({}, 0))


if __name__ == "__main__":
    unittest.main()
