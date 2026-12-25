"""What follows from a verdict: its stage, the next route, and whether a shared
result takes it as the answer. The verdicts are read from the code that prints
them."""
from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))

from core import verdicts  # noqa: E402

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
        for start in ("The add-on's pipeline failed", "The game is on Vulkan; the optiscaler route",
                      "DLSS never started.", "DLSSNR-AMD crashed the game"):
            self.assertTrue(verdicts.route_failed(self.of(start)), start)
        # what stays the same on every route offers none
        for start in ("Neural rendering never ran - the game's own upscaler", "No NGX core in the driver",
                      "The neural pass cannot compile", "Frames flow, but neural rendering is silently",
                      "Loaded, but switched off", "This game has DLSS 5 built in and a mod",
                      "The add-on loaded but is missing a runtime file", "The uninstall left files behind"):
            self.assertFalse(verdicts.route_failed(self.of(start)), start)

    def test_what_is_no_answer_is_asked_of_the_person(self):
        for start in ("The game is on Vulkan; the optiscaler route", "The uninstall left files behind",
                      "Neural rendering ran, then the add-on stopped at a device re-creation",
                      "CheekyFoveatedDLSS attached and a DLSS frame failed", "OptiScaler's log is off",
                      "Set up, no frame through yet", "Started since the install"):
            self.assertIsNone(verdicts.outcome(self.of(start)), start)
        self.assertEqual(verdicts.outcome(self.of("The add-on's pipeline failed")), "failed")


if __name__ == "__main__":
    unittest.main()
