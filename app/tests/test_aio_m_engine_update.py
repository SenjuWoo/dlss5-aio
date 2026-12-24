"""The updater's swap, run for real on copies in a temporary folder."""
import os
os.environ.setdefault("DLSS5_AIO_OFFLINE", "1")   # tests never reach the publishers
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
from core import selfupdate

CHILD = """
import sys; sys.path.insert(0, sys.argv[1])
from pathlib import Path
from core import selfupdate
selfupdate.running_exe = lambda: Path(sys.argv[2])
selfupdate.apply_and_restart(Path(sys.argv[3]))
"""


@unittest.skipUnless(sys.platform == "win32", "the swap is a Windows batch file")
class Swap(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.temp = self.root / "temp"
        self.app = self.root / "100% Yeni klas\u00f6r"
        self.stage = self.temp / (selfupdate.PREFIX + "x")
        for folder, text in ((self.app, "old"), (self.stage, "new")):
            (folder / "_internal").mkdir(parents=True)
            (folder / "_internal" / f"{text}.txt").write_text(text)
        # a program with no window and no console, so starting it shows nothing
        silent = Path(os.environ["SystemRoot"]) / "System32" / "rundll32.exe"
        self.target, self.source = self.app / "DLSS5-AIO.exe", self.stage / "DLSS5-AIO.exe"
        shutil.copyfile(silent, self.target)
        self.source.write_bytes(silent.read_bytes() + b"NEW")
        self.old = self.target.read_bytes()

    def swap(self, release_after):
        """Start the swap while the program file is still held open."""
        env = dict(os.environ, TEMP=str(self.temp), TMP=str(self.temp), LOCALAPPDATA=str(self.root / "profile"))
        with open(self.target, "rb"):
            subprocess.run([sys.executable, "-c", CHILD, str(APP), str(self.target), str(self.source)],
                           env=env, check=True, timeout=60, creationflags=0x08000000)
            self.assertEqual(len(list(self.temp.glob("*.bat"))), 1)
            time.sleep(release_after)
            self.assertEqual(self.target.read_bytes(), self.old)
        end = time.monotonic() + 60
        while list(self.temp.glob("*.bat")) and time.monotonic() < end:
            time.sleep(0.2)
        self.assertEqual(list(self.temp.glob("*.bat")), [])

    def test_waits_for_the_program_then_swaps_both_and_keeps_the_old_pair(self):
        self.swap(3)
        self.assertTrue(self.target.read_bytes().endswith(b"NEW"))
        self.assertEqual([p.name for p in (self.app / "_internal").iterdir()], ["new.txt"])
        old, old_int = selfupdate.old_build(self.target)
        self.assertEqual(old.read_bytes(), self.old)
        self.assertEqual([p.name for p in old_int.iterdir()], ["old.txt"])
        self.assertFalse(self.stage.exists())

    def test_a_folder_still_in_use_puts_the_old_program_back_and_says_so(self):
        (self.root / "profile" / "dlss5-aio").mkdir(parents=True)      # the running app has made it
        with open(self.app / "_internal" / "old.txt", "rb"):
            self.swap(0)
        self.assertEqual(self.target.read_bytes(), self.old)
        self.assertEqual([p.name for p in (self.app / "_internal").iterdir()], ["old.txt"])
        said = (self.root / "profile" / "dlss5-aio" / "aio.log").read_text(encoding="utf8", errors="replace")
        self.assertIn("the previous build was restored", said)


if __name__ == "__main__":
    unittest.main()
