"""The window's words: every key the code asks for is in all five languages,
none is left over, and a translation takes the same fields as the English."""
from __future__ import annotations

import ast
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "core"
sys.path.insert(0, str(ROOT))

from core import i18n  # noqa: E402

PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
KEY = re.compile(r"[a-z][a-z0-9_]*(?:\.[a-z0-9_-]+)+")
CALLS = {"t": 0, "tn": 0, "t_or": 0, "t_in": 1}         # name -> where the key stands
# Names no language translates; a translation that lost one names nothing.
KEPT = ("DLSS 5", "ReShade", "OptiScaler", "DXVK", "Vulkan", "OpenXR", "NVIDIA", "Remix", "DLAA", "Steam", "Epic",
        "GOG", "Xbox", "Windows", "autopilot", "nvngx_dlss", "d3d11.dll", "dxgi", "ctrl+f", "ctrl+o", "ctrl+k",
        "esc", "Home", "Insert")
# A label that is the file's or the format's own name needs no key.
OWN_NAMES = {"dlss", "dlssnr", "hdr"}
# The functions of the window that put their words on the screen, and the named
# arguments that do in any call (a Tk item's text, a file dialog's title).
SHOWS = {"status", "info", "error", "ask", "ask_text", "banner", "toast", "busy", "notify", "link", "button", "toggle",
         "dropdown", "slider", "field", "tip", "text", "menu", "rail_menu", "under_title", "keyed"}
SHOWN = {"text", "title", "tip", "label", "placeholder", "filetypes"}
# What a call with one of these names is given is asked for, compared or
# written to the log, not shown.
QUIET = set(CALLS) | {"get", "startswith", "endswith", "split", "removeprefix", "removesuffix", "write", "exception",
                      "find", "find_withtag", "getattr", "hasattr"}
# English on the screen on purpose, or no words at all: {text: why}
ENGLISH = {
    "DLSS 5 AIO": "the product's name",
    "DLSS 5 AIO - watching your games": "tray.tip_text() finds its translation by this text",
    "watch off": "Shell.watch_label() finds its translation by this text",
    " fps": "the unit, the same in every language file",
    " GB": "the unit, the same in every language file",
    " MB": "the unit, the same in every language file",
}
PATTERNS = re.compile(r"\*\.\w+(?: \*\.\w+)*")            # what a file dialog lists
FILE_NAME = re.compile(r".*\.(?:py|md|json|dll|exe|ini|cfg|txt|log|png|zip)")


def forms(value) -> list:
    return list(value.values()) if isinstance(value, dict) else [value]


def fields(text: str) -> list:
    return sorted(set(PLACEHOLDER.findall(text)))


def tables() -> dict:
    return {code: json.loads((ROOT / "lang" / f"{code}.json").read_text(encoding="utf-8")) for code in i18n.LANGS}


def sources() -> dict:
    """{module name: its tree} for everything under core."""
    out = {}
    for path in sorted(CORE.rglob("*.py")):
        rel = path.relative_to(ROOT).with_suffix("")
        parts = rel.parts[:-1] if rel.name == "__init__" else rel.parts
        out[".".join(parts)] = ast.parse(path.read_text(encoding="utf-8"), str(path))
    return out


def shipped(trees: dict) -> set:
    """The modules the program reaches from its entry file. A page nobody
    imports yet is work in progress: its missing words are not a defect."""
    entry = ast.parse((ROOT / "dlss5_aio.py").read_text(encoding="utf-8"))
    packages = {name for name in trees if any(other.startswith(name + ".") for other in trees)}

    def imports(name: str, tree) -> set:
        found = set()
        package = name if name in packages else name.rpartition(".")[0]
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                found |= {alias.name for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                base = node.module or ""
                if node.level:
                    up = package.split(".")[:len(package.split(".")) - node.level + 1]
                    base = ".".join(up + ([node.module] if node.module else []))
                found |= {base} | {f"{base}.{alias.name}" for alias in node.names}
        return found & set(trees)

    seen, todo = set(), list(imports("dlss5_aio", entry))
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        parent = name.rpartition(".")[0]
        todo += [n for n in imports(name, trees[name]) | ({parent} & set(trees)) if n not in seen]
    return seen


def called(node) -> int | None:
    """Where the key stands in a call of the translation functions."""
    fn = node.func
    if isinstance(fn, ast.Attribute):
        name = fn.attr if isinstance(fn.value, ast.Name) and fn.value.id in ("i18n", "_i18n") else ""
    else:
        name = getattr(fn, "id", "")
    at = CALLS.get(name)
    return at if at is not None and len(node.args) > at else None


def pattern(node) -> str:
    """A key put together from parts as a pattern, "" for a plain name."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return re.escape(node.value)
    if isinstance(node, ast.JoinedStr):
        return "".join(re.escape(p.value) if isinstance(p, ast.Constant) else r"[a-z0-9_-]+" for p in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = pattern(node.left), pattern(node.right)
        return (left or r"[a-z0-9_-]+") + (right or r"[a-z0-9_-]+") if left or right else ""
    return ""


def shown_english(tree) -> list:
    """[(line, words)] for the English this file puts on the screen: a text with
    a space and a word in it that goes to one of SHOWS or SHOWN, or from a
    worker to the window, itself or through a variable of the same function."""
    out = {}

    def name_of(call) -> str:
        return getattr(call.func, "attr", getattr(call.func, "id", ""))

    def look(node, local, seen=()):
        """The texts `node` is made of."""
        if isinstance(node, ast.Constant):
            if isinstance(node.value, str) and " " in node.value and re.search(r"[A-Za-z]{2}", node.value) \
                    and node.value not in ENGLISH and not PATTERNS.fullmatch(node.value):
                out[node.lineno, node.value] = True
        elif isinstance(node, ast.Name):
            if node.id not in seen:
                for value in local.get(node.id, ()):
                    look(value, local, (*seen, node.id))
        elif isinstance(node, ast.IfExp):
            look(node.body, local, seen)
            look(node.orelse, local, seen)
        elif isinstance(node, ast.Call):
            if name_of(node) == "Said":
                for arg in node.args:
                    look(arg.body if isinstance(arg, ast.Lambda) else arg, local, seen)
            elif name_of(node) not in QUIET:
                if isinstance(node.func, ast.Attribute):
                    look(node.func.value, local, seen)
                for arg in [*node.args, *(k.value for k in node.keywords)]:
                    look(arg, local, seen)
        elif isinstance(node, ast.Subscript):
            look(node.value, local, seen)
        elif not isinstance(node, (ast.Compare, ast.Lambda)):       # a question, a command
            for child in ast.iter_child_nodes(node):
                look(child, local, seen)

    def variables(scope) -> dict:
        found = {}
        for node in ast.walk(scope):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        found.setdefault(target.id, []).append(node.value)
                    elif isinstance(target, ast.Tuple) and isinstance(node.value, ast.Tuple) \
                            and len(target.elts) == len(node.value.elts):
                        for t, v in zip(target.elts, node.value.elts):
                            if isinstance(t, ast.Name):
                                found.setdefault(t.id, []).append(v)
            elif isinstance(node, (ast.AugAssign, ast.AnnAssign)) and isinstance(node.target, ast.Name) and node.value:
                found.setdefault(node.target.id, []).append(node.value)
        return found

    def visit(node, local):
        for child in ast.iter_child_nodes(node):
            inner = local
            if isinstance(child, ast.FunctionDef):
                inner = {**local, **variables(child)}
            if isinstance(child, ast.Call):
                name = name_of(child)
                owner = getattr(getattr(child.func, "value", None), "id", "")
                if name in SHOWS and owner not in ("log", "logging"):
                    for arg in child.args:
                        look(arg, inner)
                for word in child.keywords:
                    if word.arg in SHOWN:
                        look(word.value, inner)
                if name == "put" and child.args and isinstance(child.args[0], ast.Tuple):
                    kind, *payload = child.args[0].elts
                    if getattr(kind, "value", "") != "log":
                        for part in payload:
                            look(part, inner)
            visit(child, inner)

    visit(tree, {})
    return sorted(out)


def families() -> dict:
    """The keys built from a value, by the values the code really has."""
    from core import optiscaler
    from core.ui import gamepage, setpanel, shell
    rows = [row for _group, group in setpanel.GROUPS for row in group if row[2]]
    return {
        r"set\.[a-z0-9_-]+": {f"set.{row[0]}" for row in rows if row[0] not in OWN_NAMES},
        r"set\.[a-z0-9_-]+\.hint": {f"set.{row[0]}.hint" for row in rows if row[3]},
        r"set\.section\.[a-z0-9_-]+": {f"set.section.{group}" for group, _rows in setpanel.GROUPS},
        r"opt\.opti_build\.[a-z0-9_-]+": {f"opt.opti_build.{build or 'default'}" for build in optiscaler.BUILDS},
        r"opt\.nr_preset\.[a-z0-9_-]+": {f"opt.nr_preset.{kind}" for kind in ("int8", "fp8", "nvfp4")},
        r"level\.[a-z0-9_-]+": {f"level.{level}" for level in ("stable", "beta", "experimental")},
        r"busy\.[a-z0-9_-]+": {f"busy.{action}" for action in gamepage.BUSY_ACTIONS},
        r"nav\.[a-z0-9_-]+": {f"nav.{word}" for _page, _glyph, word in shell.Shell.RAIL_ITEMS},
    }


class Words(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables = tables()
        cls.en = cls.tables["en"]
        cls.trees = sources()
        cls.shipped = shipped(cls.trees)
        cls.families = families()
        cls.calls, cls.literals, cls.built = [], {}, {}
        heads = {key.split(".")[0] for key in cls.en}
        for name, tree in cls.trees.items():
            if name == "core.i18n":
                continue
            pieces = {id(piece) for node in ast.walk(tree) if isinstance(node, ast.JoinedStr) for piece in node.values}
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in pieces:
                    if (KEY.fullmatch(node.value) and node.value.split(".")[0] in heads
                            and not FILE_NAME.fullmatch(node.value)):
                        cls.literals.setdefault(node.value, set()).add(name)
                if not isinstance(node, ast.Call) or called(node) is None:
                    continue
                arg = node.args[called(node)]
                for part in ([arg.body, arg.orelse] if isinstance(arg, ast.IfExp) else [arg]):
                    if isinstance(part, ast.Constant):
                        cls.calls.append((name, node, part.value))
                    elif pattern(part):
                        cls.built.setdefault(pattern(part), set()).add(name)

    def test_the_scan_sees_the_window(self):
        for name in ("core.ui.app", "core.ui.shell", "core.ui.gamepage", "core.ui.setpanel", "core.ui.dlsspage",
                     "core.ui.libpage", "core.ui.vrpage", "core.ui.remixpage", "core.reportui", "core.compareui"):
            self.assertIn(name, self.shipped)
        self.assertGreater(len(self.calls), 400)

    def test_the_window_says_nothing_in_plain_english(self):
        """A text put on the screen without a key is English in every language."""
        left = [f"{name.rpartition('.')[2]}.py:{line}: {text!r}" for name, tree in self.trees.items()
                if name.startswith("core.ui.") for line, text in shown_english(tree)]
        self.assertEqual(left, [], "give it a key, or name it in ENGLISH with the reason")

    def test_the_search_for_plain_english_finds_it(self):
        def found(*lines):
            return [text for _line, text in shown_english(ast.parse("\n".join(lines)))]
        for line in ('self.shell.status("two words")', 'sh.error(t("a.b"), f"{n} two words")',
                     'self.status(t("a.b") + " two words" if n else "")', 'askopenfilename(title="two words")',
                     'self.q.put(("done", (g, True, "two words")))', 'sh.status(Said(lambda: "two words"))',
                     'c.create_text(1, 2, text=T.fit("two words", f, 90))', 'k.link(x, y, "two words", lambda: go())'):
            self.assertEqual([text.strip() for text in found(line)], ["two words"], line)
        self.assertEqual(found("def f(self):", "    text = 'two words'", "    def g():", "        text = t('a.b')",
                               "        self.shell.status(text)", "    self.shell.status(text)"), ["two words"])
        for line in ('self.shell.status(t("a.b", n=rows["two words"]))', 'self.write("two words")',
                     'self.q.put(("log", ("two words", "ok")))', 'log.info("two words")',
                     'k.button(1, 2, 3, t("a.b"), lambda: self.write("two words"), kind="x" if s == "two words" else 1)'):
            self.assertEqual(found(line), [], line)

    def test_five_languages_with_the_same_keys(self):
        self.assertEqual(sorted(self.tables), sorted(p.stem for p in (ROOT / "lang").glob("*.json")))
        for code, table in self.tables.items():
            with self.subTest(code=code):
                self.assertEqual(sorted(set(self.en) - set(table)), [], "missing")
                self.assertEqual(sorted(set(table) - set(self.en)), [], "not an English key")

    def test_no_key_is_written_twice(self):
        for code in i18n.LANGS:
            pairs = []
            json.loads((ROOT / "lang" / f"{code}.json").read_text(encoding="utf-8"),
                       object_pairs_hook=lambda p, pairs=pairs: pairs.append([k for k, _v in p]) or dict(p))
            top = pairs[-1]
            self.assertEqual(sorted({k for k in top if top.count(k) > 1}), [], code)

    def test_every_key_asked_for_exists(self):
        lost = {f"{key} ({name}:{node.lineno})" for name, node, key in self.calls
                if name in self.shipped and key not in self.en}
        self.assertEqual(sorted(lost), [])

    def test_every_key_in_a_table_exists(self):
        """Keys that wait in a table (tray, palette, probe words, setcode's
        errors) and are looked up later."""
        lost = {f"{key} ({', '.join(sorted(where))})" for key, where in self.literals.items()
                if key not in self.en and where & self.shipped}
        self.assertEqual(sorted(lost), [])

    def test_every_built_key_exists(self):
        for shape, where in self.built.items():
            if not where & self.shipped:
                continue
            with self.subTest(shape=shape):
                have = {key for key in self.en if re.fullmatch(shape, key)}
                self.assertTrue(have, "no key fits")
                if shape in self.families:
                    # t_or() would draw the table's English in every language
                    lost = self.families[shape] - set(self.en)
                    self.assertEqual(sorted(lost), [])

    def test_no_key_is_left_over(self):
        used = set(self.literals) | {key for _n, _node, key in self.calls}
        for shape in self.built:
            used |= self.families.get(shape) or {key for key in self.en if re.fullmatch(shape, key)}
        # i18n.py asks for these itself
        used |= {"lang.name", "lang.auto"} | {key for key in self.en if key.startswith("verdict.")}
        self.assertEqual(sorted(set(self.en) - used), [])

    def test_the_settings_table_and_the_english_file_say_the_same(self):
        from core.ui import setpanel
        for _group, rows in setpanel.GROUPS:
            for key, label, _kind, hint in rows:
                self.assertEqual(self.en.get(f"set.{key}", label), label)
                self.assertEqual(self.en.get(f"set.{key}.hint", hint), hint)

    def test_verdict_headlines_are_printed_by_the_diagnosis(self):
        """verdict() swaps the English headline for its translation, so an
        English text the diagnosis no longer prints is a dead key."""
        printed = " ".join(node.value for name, tree in self.trees.items() if not name.startswith("core.ui")
                           for node in ast.walk(tree)
                           if isinstance(node, ast.Constant) and isinstance(node.value, str))
        for key, text in self.en.items():
            if key.startswith("verdict."):
                self.assertIn(text.rstrip(".")[:40], printed, key)

    def test_a_call_gives_every_field_its_text_has(self):
        lost = []
        for name, node, key in self.calls:
            if key not in self.en or any(word.arg is None for word in node.keywords):
                continue
            given = {word.arg for word in node.keywords}
            if getattr(node.func, "attr", getattr(node.func, "id", "")) == "tn":
                given.add("n")
            need = {f for form in forms(self.en[key]) for f in fields(form)}
            if need - given:
                lost.append(f"{key} ({name}:{node.lineno}) lacks {sorted(need - given)}")
            if given - need - {"n"}:
                lost.append(f"{key} ({name}:{node.lineno}) gives {sorted(given - need)}, which the text never shows")
        self.assertEqual(lost, [])

    def test_fields_match_across_languages(self):
        for code, table in self.tables.items():
            for key, value in table.items():
                with self.subTest(code=code, key=key):
                    self.assertEqual(isinstance(value, dict), isinstance(self.en[key], dict))
                    want = {f for form in forms(self.en[key]) for f in fields(form)}
                    for form in forms(value):
                        self.assertIsInstance(form, str)
                        self.assertTrue(form.strip())
                        # a "one" form may spell the number out
                        self.assertEqual(set(fields(form)) | ({"n"} & want), want)
                        self.assertEqual(PLACEHOLDER.sub("", form).count("{"), 0, "a brace that is no field")

    def test_plural_forms_are_the_languages_own(self):
        for code, table in self.tables.items():
            for key, value in table.items():
                if isinstance(value, dict):
                    self.assertEqual(sorted(value), sorted(i18n.PLURALS[code]), f"{code} {key}")

    def test_names_survive_translation(self):
        for name in KEPT:
            find = re.compile(r"(?<![A-Za-z0-9])" + re.escape(name) + r"(?![A-Za-z0-9])", re.I)
            for key, value in self.en.items():
                if not find.search(" ".join(forms(value))):
                    continue
                for code, table in self.tables.items():
                    self.assertRegex(" ".join(forms(table[key])), find, f"{code} {key} lost {name}")

    def test_a_control_named_in_a_text_carries_its_own_label(self):
        """'did it work?' inside a sentence is that button's label in every language."""
        labels = {text.lower(): key for key, text in self.en.items()
                  if isinstance(text, str) and key.split(".")[0] in ("btn", "set", "lib", "nav") and "{" not in text}
        for key, value in self.en.items():
            for named in re.findall(r"'([^']+)'", " ".join(forms(value))):
                label = labels.get(named.lower())
                if not label or label == key:
                    continue
                for code, table in self.tables.items():
                    self.assertIn(table[label].lower(), " ".join(forms(table[key])).lower(),
                                  f"{code} {key} names {label}")

    def test_the_words_are_translated(self):
        """A sentence that is still English in another language was never translated."""
        same = []
        for key, value in self.en.items():
            text = PLACEHOLDER.sub(" ", " ".join(forms(value)))
            for name in KEPT:
                text = re.sub(re.escape(name), " ", text, flags=re.I)
            if len(re.findall(r"[a-z]{3,}", text)) < 3:
                continue
            same += [f"{code} {key}" for code, table in self.tables.items() if code != "en" and table[key] == value]
        self.assertEqual(same, [])

    def test_the_product_is_named_once_and_right(self):
        for code, table in self.tables.items():
            for key, value in table.items():
                text = " ".join(forms(value))
                self.assertNotRegex(text, r"(?i)DLSS\s?5[ -]Autopilot", f"{code} {key}")

    def test_no_words_for_features_that_are_not_here(self):
        gone = ("video.", "mirror.", "deck.", "cap.", "card.", "clip.", "stream.")
        self.assertEqual([key for key in self.en if key.startswith(gone)], [])


if __name__ == "__main__":
    unittest.main()
