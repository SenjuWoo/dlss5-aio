"""What follows from a verdict: its stage, the next route, and whether a shared
result takes it as the answer. The verdicts are read from the code that prints
them."""
from __future__ import annotations

import ast
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

APP = Path(__file__).resolve().parents[1]
os.environ.setdefault("DLSS5_AIO_OFFLINE", "1")   # tests never reach the publishers
sys.path.insert(0, str(APP))

from core import diagnose, verdicts  # noqa: E402
from core.diagnose import evidence  # noqa: E402

PRINTED_BY = [*sorted((APP / "core" / "diagnose").glob("*.py")), APP / "core" / "ui" / "ctl_game.py"]


def said(node) -> list[str]:
    """The texts an expression can be, its fields as {}."""
    if isinstance(node, ast.Constant):
        return [node.value] if isinstance(node.value, str) else []
    if isinstance(node, ast.JoinedStr):
        return ["".join(v.value if isinstance(v, ast.Constant) else "{}" for v in node.values)]
    if isinstance(node, ast.IfExp):
        return said(node.body) + said(node.orelse)
    if isinstance(node, ast.BinOp):
        return [a + b for a in said(node.left) or ["{}"] for b in said(node.right) or ["{}"]]
    return []


def printed() -> dict[str, str]:
    """{verdict: where it is written}"""
    out = {}
    for path in PRINTED_BY:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf8"))):
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Attribute) and t.attr == "verdict"
                                                    for t in node.targets):
                out.update((text, f"{path.name}:{node.lineno}") for text in said(node.value) if len(text) > 6)
    return out


class EveryVerdict(unittest.TestCase):
    # written behind another verdict, whose stage counts
    BEHIND = ("{} A ReShade with {} is loading as well", "{} CheekyFoveatedDLSS's own NR is on as well",
              "{} Another DLSS hook was loaded beside ours too", "{} This game has DLSS 5 built in")

    @classmethod
    def setUpClass(cls):
        cls.printed = printed()

    def of(self, start: str) -> str:
        found = [text for text in self.printed if text.startswith(start)]
        self.assertEqual(len(found), 1, start)
        return found[0]

    def test_has_a_stage(self):
        """One without never offers the next route: "The add-on's pipeline
        failed" was shared as a crash, and nothing came after it (dlss5-aio#9)."""
        self.assertGreater(len(self.printed), 150)
        for text in self.BEHIND:
            self.assertTrue(any(x.startswith(text) for x in self.printed), text)
        self.assertEqual([(where, text) for text, where in self.printed.items() if not text.startswith(self.BEHIND)
                          and verdicts.stage(text)[0].startswith("unmapped")], [])

    def test_is_known_by_words_that_are_printed(self):
        texts = {text.lower() for path in [*PRINTED_BY, APP / "core" / "gpu.py"]
                 for node in ast.walk(ast.parse(path.read_text(encoding="utf8"))) for text in said(node)}
        lost = [x for _stage, _who, starts in verdicts.CHAIN for x in starts if not any(x.lower() in t for t in texts)]
        self.assertEqual(lost, [])

    def test_a_failed_route_leads_to_the_next(self):
        for start in ("The add-on's pipeline failed", "DLSS never started.", "DLSSNR-AMD crashed the game"):
            self.assertTrue(verdicts.route_failed(self.of(start)), start)
        # what stays the same on every route offers none
        for start in ("Neural rendering never ran - the game's own upscaler", "No NGX core in the driver",
                      "The neural pass cannot compile", "Frames flow, but neural rendering is silently",
                      "Loaded, but switched off", "This game has DLSS 5 built in and a mod",
                      "The add-on loaded but is missing a runtime file", "The uninstall left files behind",
                      "The game is on Vulkan; the optiscaler route", "The swapped Remix runtime",
                      "Neural rendering ran, then the add-on's pipeline failed"):
            self.assertFalse(verdicts.route_failed(self.of(start)), start)
        # a game that was not started is not a failed route
        text = "Nothing to read yet - start the game once, then ask again."
        self.assertIn(text, self.printed)
        self.assertEqual((verdicts.route_failed(text), verdicts.outcome(text)), (False, None))

    def test_an_install_that_did_not_arrive_is_no_session(self):
        rep = diagnose.Report()
        errors = [f'File "core/net.py", line 9, in get\n{x}' for x in ("OSError: [Errno 28] No space left on device",
                                                                        "ValueError: x")]
        with patch.object(evidence, "_install_modules", lambda: {"net"}):
            for error in errors:
                self.assertTrue(evidence._crash_verdict(rep, error))
                self.printed.setdefault(rep.verdict, "evidence.py")
        found = [text for text in self.printed if text.startswith(verdicts.NO_INSTALL)]
        self.assertEqual({s for s in verdicts.NO_INSTALL if any(x.startswith(s) for x in found)},
                         set(verdicts.NO_INSTALL))
        for text in (*found, *evidence._NET_VERDICTS.values()):
            self.assertTrue(verdicts.stage(text)[0].startswith("1 "), text)
            self.assertTrue(text.startswith(verdicts.NO_INSTALL), text)

    def test_what_stays_beside_every_route_is_not_the_route_s_fault(self):
        failed = self.of("The add-on's pipeline failed")
        for behind in self.BEHIND[:3]:
            text, = (x for x in self.printed if x.startswith(behind))
            self.assertFalse(verdicts.route_failed(text.replace("{}", failed, 1)), text)

    def test_what_is_no_answer_is_asked_of_the_person(self):
        for start in ("The game is on Vulkan; the optiscaler route", "The uninstall left files behind",
                      "Neural rendering ran, then the add-on stopped at a device re-creation",
                      "Neural rendering ran, then the add-on's pipeline failed", "The swapped Remix runtime",
                      "CheekyFoveatedDLSS attached and a DLSS frame failed", "OptiScaler's log is off",
                      "Set up, no frame through yet", "Started since the install"):
            self.assertIsNone(verdicts.outcome(self.of(start)), start)
        self.assertEqual(verdicts.outcome(self.of("The add-on's pipeline failed")), "failed")
        never = self.of("DLSSNR-AMD's {} never loaded")
        # the plugin loads only with the game's upscaler on; the add-on always
        self.assertEqual([verdicts.outcome(never.replace("{}", x)) for x in ("OptiScaler plugin", "ReShade add-on")],
                         [None, "failed"])


class StandaloneLog(unittest.TestCase):
    """A pipeline that failed before, after or between frames."""
    ATTACH = "Standalone DLSS-NR + SR 2.2.4 attached; requested profile=Auto model=1 NR=on\n"
    FRAME = "on-present frame {}: NR=Success passes=1\n"
    FAILED = "standalone pipeline FAILED at DLSS SR feature creation: 0xBAD00010\n"

    def read(self, *lines: str):
        with tempfile.TemporaryDirectory(prefix="aio_verdict_") as tmp:
            d = Path(tmp, "Game")
            d.mkdir()
            (d / "dlss5-autopilot.json").write_text(json.dumps({
                "version": 1, "complete": True, "exe": "Game.exe", "bitness": 64, "api": "DX11", "proxy": "dxgi.dll",
                "path": "standalone", "files": ["dxgi.dll", "standalone-dlssnr.addon64", "nvngx.dll"]}), encoding="utf8")
            for name in ("Game.exe", "dxgi.dll", "standalone-dlssnr.addon64", "nvngx.dll"):
                (d / name).write_bytes(b"MZ")
            (d / "ReShade.log").write_text('INFO | Registered add-on "Standalone DLSS-NR + SR 2.2.4" v2.2.4.0\n',
                                           encoding="utf8")
            log = Path(tmp, "standalone-dlssnr.log")
            log.write_text(self.ATTACH + "standalone contract ready: NR=on at 1920x1080\n" + "".join(lines),
                           encoding="utf8")
            with patch.object(diagnose.model, "STANDALONE_LOG", log):
                return diagnose.analyse(d)

    def test_the_order_of_frames_and_failure_is_read(self):
        frames = self.FRAME.format(1) + self.FRAME.format(72000)
        rep = self.read(self.FAILED)
        self.assertEqual(rep.verdict, "The add-on's pipeline failed - see the stage it names.")
        self.assertIn("The pipeline failed at DLSS SR feature creation: 0xBAD00010.", [f.title for f in rep.findings])
        rep = self.read(frames, self.FAILED)
        self.assertEqual(rep.verdict, "Neural rendering ran, then the add-on's pipeline failed - see the stage it names.")
        rep = self.read(self.FAILED, frames)
        self.assertEqual(rep.verdict, "Working.")
        self.assertIn("The pipeline failed at DLSS SR feature creation: 0xBAD00010, and came back.",
                      [f.title for f in rep.findings])
        self.assertEqual(self.read(frames).verdict, "Working.")


if __name__ == "__main__":
    unittest.main()
