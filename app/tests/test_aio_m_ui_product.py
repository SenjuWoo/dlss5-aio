"""What the merged window must not bring back, and what the build must carry."""
from __future__ import annotations

import ast
import os
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "core" / "ui"
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DLSS5_AIO_OFFLINE", "1")

WINDOW = [*sorted(UI.glob("*.py")), ROOT / "core" / "reportui.py", ROOT / "core" / "compareui.py"]
# Screen, video and image features belong to other products.
NOT_HERE = {"clip", "stream", "mirror", "sharecard", "ctl_media", "capturespage", "deckpage", "vidpage", "ctl_video"}


class Product(unittest.TestCase):
    def test_no_excluded_feature_is_here_or_named(self):
        for name in NOT_HERE:
            self.assertFalse((UI / f"{name}.py").exists() or (ROOT / "core" / f"{name}.py").exists(), name)
        for path in WINDOW:
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    named = {part for alias in node.names for part in alias.name.split(".")}
                    named |= set((getattr(node, "module", None) or "").split("."))
                    self.assertFalse(named & NOT_HERE, f"{path.name}:{node.lineno}")

    def test_no_merge_marker_is_left(self):
        marker = re.compile(r"^(?:<{7}|={7}|>{7})(?: |$)", re.M)
        for path in [*WINDOW, *(ROOT / "lang").glob("*.json"), ROOT / "aio.spec", ROOT / "_tools" / "ui_shots.py"]:
            self.assertIsNone(marker.search(path.read_text(encoding="utf-8")), path.name)

    def test_the_window_writes_no_game_file_itself(self):
        """Backup, ownership hash and record live in the installer: a page or a
        controller that wrote on its own would go around all three."""
        writers = {"write_bytes", "write_text", "unlink", "copyfile", "copy2", "copy", "move", "rmtree", "replace",
                   "rename", "enable_nr", "set_fps_cap"}
        # the window's own icon and the settings of the program itself
        allowed = {("win.py", "write_bytes"), ("ctl_game.py", "write_text")}
        for path in WINDOW:
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                    continue
                name, owner = node.func.attr, node.func.value
                if name not in writers:
                    continue
                module = owner.id if isinstance(owner, ast.Name) else ""
                if name in ("replace", "rename", "copy", "move", "copy2") and module not in ("os", "shutil"):
                    continue                     # text, a canvas item, the page's own rename()
                self.assertIn((path.name, name), allowed, f"{path.name}:{node.lineno} {module}.{name}")

    def test_the_build_carries_what_the_program_reads_beside_itself(self):
        """Run the spec with stand-ins for PyInstaller's names and read what it asks for."""
        asked = {}

        class Step:
            def __init__(self, *args, **words):
                asked.update({key: words[key] for key in ("datas", "excludes", "name") if key in words})
                self.pure = self.scripts = self.binaries = self.datas = []
        import types
        from unittest.mock import MagicMock, patch
        # the tests run without the build tools
        stand_in = types.ModuleType("versioninfo")
        for name in ("FixedFileInfo", "StringFileInfo", "StringStruct", "StringTable", "VarFileInfo", "VarStruct",
                     "VSVersionInfo"):
            setattr(stand_in, name, MagicMock())
        with patch.dict(sys.modules, {"PyInstaller": types.ModuleType("PyInstaller"),
                                      "PyInstaller.utils": types.ModuleType("utils"),
                                      "PyInstaller.utils.win32": types.ModuleType("win32"),
                                      "PyInstaller.utils.win32.versioninfo": stand_in}):
            exec(compile((ROOT / "aio.spec").read_text(encoding="utf-8"), "aio.spec", "exec"),
                 {"SPECPATH": str(ROOT), "Analysis": Step, "PYZ": Step, "EXE": Step, "COLLECT": Step})
        carried = {into: Path(source) for source, into in asked["datas"]}
        self.assertEqual(carried["lang"], ROOT / "lang")
        self.assertEqual(carried["shaders"], ROOT / "shaders")
        self.assertEqual(carried["."], ROOT / "DLSS5-AIO-cli.cmd")
        self.assertEqual("probe" in carried, (ROOT / "probe" / "bin").is_dir())
        self.assertEqual(asked["name"], "DLSS5-AIO")
        for name in asked.get("excludes", []):
            self.assertTrue((ROOT / Path(*name.split("."))).with_suffix(".py").exists(), f"{name} is not in the tree")

    def test_an_update_from_an_earlier_build_gets_the_command_file(self):
        import tempfile
        from unittest.mock import patch

        from core import selfupdate
        with tempfile.TemporaryDirectory() as folder, tempfile.TemporaryDirectory() as bundle, \
                patch.object(sys, "_MEIPASS", bundle, create=True):
            Path(bundle, selfupdate.CLI).write_bytes((ROOT / selfupdate.CLI).read_bytes())
            other = Path(folder, "renamed.exe")
            selfupdate.command_file(other)
            self.assertEqual(list(Path(folder).iterdir()), [])
            selfupdate.command_file(Path(folder, "DLSS5-AIO.exe"))
            put = Path(folder, selfupdate.CLI)
            self.assertEqual(put.read_bytes(), (ROOT / selfupdate.CLI).read_bytes())
            put.write_bytes(b"mine")
            selfupdate.command_file(Path(folder, "DLSS5-AIO.exe"))
            self.assertEqual(put.read_bytes(), b"mine")

    def test_a_frozen_build_finds_its_words(self):
        import tempfile
        from unittest.mock import patch

        from core import i18n
        with tempfile.TemporaryDirectory() as bundle, patch.object(sys, "frozen", True, create=True), \
                patch.object(sys, "_MEIPASS", bundle, create=True), patch.dict(os.environ):
            os.environ.pop("DLSS5_LANG_DIR", None)
            self.assertEqual(i18n.lang_dir(), Path(bundle) / "lang")


class NoWindow(unittest.TestCase):
    """The controllers' decisions, without a window."""

    def test_a_dropdown_value_is_drawn_in_the_windows_language(self):
        from core import i18n
        from core.ui import setpanel
        before = i18n.current()
        try:
            i18n.use("es")
            self.assertEqual(setpanel.value_word("auto"), i18n.t_in("es", "set.auto"))
            self.assertEqual(setpanel.value_word("feeder  (recommended)"), "feeder  (recomendada)")
            self.assertEqual(setpanel.value_word("your file: a.dll"), "tu archivo: a.dll")
            # a build's, a file's or a preset's own name stays
            for name in ("dxgi.dll", "310.9.16", "2x", "Preset K - transformer"):
                self.assertEqual(setpanel.value_word(name), name)
        finally:
            i18n.use(before)

    def test_the_results_site_is_the_one_the_shared_results_come_from(self):
        from urllib.parse import urlsplit

        from core import community
        from core.ui import ctl_game
        owner = urlsplit(community.FEED_URL).path.split("/")[1].lower()
        self.assertEqual(urlsplit(ctl_game.RESULTS_SITE).hostname, f"{owner}.github.io")

    def test_the_two_pages_name_one_list_of_jobs(self):
        from core.ui import ctl_game, gamepage, palette
        self.assertIs(gamepage.BUSY_ACTIONS, ctl_game.BUSY_ACTIONS)
        self.assertIs(palette.BUSY_ACTIONS, ctl_game.BUSY_ACTIONS)


if __name__ == "__main__":
    unittest.main()
