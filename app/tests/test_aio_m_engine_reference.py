"""The retained upstream suite (test_all.py), run to its end and read.

test_all.py is one long script: a statement that raises ends it, part of it
wants the network, and it drives real windows. Discovery only checks that it
still fits this tree. The whole comparison runs by hand:

    python tests/test_aio_m_engine_reference.py CLONE

CLONE is a checkout of the project this one is a fork of; its `_tools` hold
the suite's fixtures. Both suites run statement by statement in a child
process each, with no network, a registry that can only be read, a private
profile and no window on the screen, about six minutes apiece. A check that
fails here and passes there is printed, unless KNOWN gives its reason.
"""
import ast
import ctypes
import importlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import types
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
SUITE = APP / "tests" / "test_all.py"
if __name__ != "__main__":                     # a child run takes its modules from the tree it was given
    sys.path.insert(0, str(APP))

# check name (or its start) -> why this tree answers differently
KNOWN = {
    "running game is refused":
        "a program is told by the folder it runs from; one of the same name elsewhere is not this game",
    "...but a dialog that cannot open does not block reporting":
        "a report is built from what the person ticked; with no dialog nothing is sent to the browser",
    "held.close()":
        "offline the install before it writes nothing, there as here; only the line after it differs",
}


# ---------------------------------------------------------------- the child: one suite

def _isolate() -> None:
    """Nothing this process does may reach the network, the registry, the clipboard or the screen."""
    import socket
    import tkinter
    import webbrowser
    import winreg

    def refuse(*_a, **_k):
        raise OSError("offline (reference run)")
    socket.socket.connect = refuse
    socket.create_connection = socket.getaddrinfo = refuse

    real_sleep = time.sleep

    def sleep(seconds):                        # no waiting between retries that cannot succeed
        asked_by = sys._getframe(1).f_code.co_filename
        real_sleep(0 if asked_by.endswith(("sources.py", "net.py")) else seconds)
    time.sleep = sleep

    def read_only(*_a, **_k):
        raise PermissionError(13, "the registry is read-only (reference run)")
    for name in ("CreateKey", "CreateKeyEx", "SetValue", "SetValueEx", "DeleteKey", "DeleteKeyEx", "DeleteValue"):
        setattr(winreg, name, read_only)
    real_open = winreg.OpenKey

    def open_key(key, sub, reserved=0, access=winreg.KEY_READ):
        if access & (winreg.KEY_SET_VALUE | winreg.KEY_CREATE_SUB_KEY):
            read_only()
        return real_open(key, sub, reserved, access)
    winreg.OpenKey = winreg.OpenKeyEx = open_key

    webbrowser.open = lambda *_a, **_k: False
    os.startfile = lambda *_a, **_k: None
    real_popen = subprocess.Popen.__init__

    def popen(self, args, *a, **k):
        if "tkinter" in (args if isinstance(args, str) else " ".join(map(str, args))):
            raise OSError("no window of its own (reference run)")
        k["creationflags"] = k.get("creationflags", 0) | subprocess.CREATE_NO_WINDOW
        return real_popen(self, args, *a, **k)
    subprocess.Popen.__init__ = popen
    real_run, listed = subprocess.run, []

    def run(args, *a, **k):                    # the process list costs seconds; one serves the whole run
        if list(args)[:1] != ["tasklist"]:
            return real_run(args, *a, **k)
        if not listed:
            listed.append(real_run(args, *a, **k))
        return listed[0]
    subprocess.run = run

    held = [""]

    def clipboard(self, **_k):
        if not held[0]:
            raise tkinter.TclError("the clipboard is empty")
        return held[0]
    tkinter.Misc.clipboard_clear = lambda self, **_k: held.__setitem__(0, "")
    tkinter.Misc.clipboard_append = lambda self, text, **_k: held.__setitem__(0, held[0] + text)
    tkinter.Misc.clipboard_get = clipboard


def run_suite(tree: Path, out: Path) -> None:
    """Execute the tree's test_all.py one top-level statement at a time."""
    _isolate()
    ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x4000)
    os.chdir(tree)
    sys.path.insert(0, str(tree))
    path = next(p for p in (tree / "tests" / "test_all.py", tree / "test_all.py") if p.is_file())
    sys.argv = [str(path)]
    source = path.read_text(encoding="utf8")
    # this PC's own library is nobody's fixture, and its watchdog would end the run
    source = source.replace("found = games.scan_all(lambda m: None)\n", "found = []\n")
    source = source.replace("_fh.dump_traceback_later(2700, exit=True)", "pass")
    module = types.ModuleType("__main__")
    module.__file__ = str(path)
    sys.modules["__main__"] = module
    space, results = module.__dict__, []
    log = open(out.with_suffix(".log"), "w", encoding="utf8", errors="replace", buffering=1)

    class Quiet(io.TextIOBase):
        def write(self, text):
            log.write(text)
            return len(text)

        def flush(self):
            log.flush()

        def reconfigure(self, **_k):
            pass
    sys.stdout = sys.stderr = Quiet()
    body = ast.parse(source, str(path)).body
    lines = source.split("\n")
    for node in body:
        try:
            exec(compile(ast.Module([node], []), str(path), "exec"), space)
        except SystemExit:
            if node is body[-1]:
                break
            results.append(["RAISE", lines[node.lineno - 1], "SystemExit"])
        except Exception as error:
            last = traceback.extract_tb(error.__traceback__)[-1]
            results.append(["RAISE", "\n".join(lines[node.lineno - 1:node.lineno + 1]),
                            f"{type(error).__name__}: {str(error)[:300]} @ {Path(last.filename).name}:{last.lineno}"])
        real = space.get("check")
        if callable(real) and not getattr(real, "reads", False):
            def check(name, cond, detail="", _real=real):
                results.append(["PASS" if cond else "FAIL", name, "" if cond else str(detail)[:400]])
                return _real(name, cond, detail)
            check.reads = True
            space["check"] = check
    out.write_text(json.dumps(results), encoding="utf8")
    log.close()
    os._exit(0)                                # daemon threads of the windows it opened


# ---------------------------------------------------------------- the parent: two suites, compared

def _tree(clone: Path, dest: Path) -> Path:
    """This app with the fixtures the suite reads from upstream's `_tools`."""
    skip = shutil.ignore_patterns("__pycache__")
    shutil.copytree(APP, dest, ignore=skip)
    shutil.copytree(clone / "_tools", dest / "_tools", ignore=skip, dirs_exist_ok=True)
    # those fixtures import a module this app has no use for
    if not (dest / "core" / "video.py").exists():
        shutil.copyfile(clone / "core" / "video.py", dest / "core" / "video.py")
    for own in (APP / "_tools").glob("*.py"):
        shutil.copyfile(own, dest / "_tools" / own.name)
    return dest


def _child(tree: Path, work: Path, name: str) -> list:
    home, out = work / f"{name}-profile", work / f"{name}.json"
    (home / "tmp").mkdir(parents=True)
    env = dict(os.environ, LOCALAPPDATA=str(home), APPDATA=str(home), TEMP=str(home / "tmp"), TMP=str(home / "tmp"),
               DLSS5_AIO_OFFLINE="1", DLSS5_OFFSCREEN="1", DLSS5_LANG="en", DLSS5_TEST_X64=sys.executable,
               PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    subprocess.run([sys.executable, str(Path(__file__).resolve()), "--suite", str(tree), str(out)],
                   env=env, creationflags=subprocess.CREATE_NO_WINDOW, timeout=1800, check=True)
    return json.loads(out.read_text(encoding="utf8"))


def unexplained(ours: list, theirs: list) -> list[tuple]:
    """What fails or raises here, not there, and has no reason in KNOWN."""
    there = {(kind, name) for kind, name, _d in theirs if kind != "PASS"}
    return [(kind, name, detail) for kind, name, detail in ours
            if kind != "PASS" and (kind, name) not in there and not name.startswith(tuple(KNOWN))]


def main(clone: Path) -> int:
    work = Path(tempfile.mkdtemp(prefix="aio-reference-"))
    try:
        upstream = shutil.copytree(clone, work / "upstream", ignore=shutil.ignore_patterns(".git", "target"))
        theirs = _child(upstream, work, "theirs")
        ours = _child(_tree(clone, work / "ours"), work, "mine")
        for label, rows in (("upstream", theirs), ("this tree", ours)):
            print(label, {kind: sum(r[0] == kind for r in rows) for kind in ("PASS", "FAIL", "RAISE")})
        news = unexplained(ours, theirs)
        for kind, name, detail in news:
            print(f"{kind}  {name.splitlines()[0][:160]}\n      {detail[:300]}")
        print(f"{len(news)} without a reason")
        return 1 if news else 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ---------------------------------------------------------------- what discovery checks

class ReferenceSuiteFitsThisTree(unittest.TestCase):
    def test_every_name_it_imports_from_core_is_here(self):
        missing = []
        for node in ast.walk(ast.parse(SUITE.read_text(encoding="utf8"))):
            if isinstance(node, ast.ImportFrom) and not node.level and (node.module or "").split(".")[0] == "core":
                for name in node.names:
                    try:
                        if not hasattr(importlib.import_module(node.module), name.name):
                            importlib.import_module(f"{node.module}.{name.name}")
                    except ImportError:
                        missing.append((node.lineno, f"{node.module}.{name.name}"))
        self.assertEqual(missing, [])

    def test_the_comparison_reports_news_only(self):
        known = next(iter(KNOWN))
        ours = [["FAIL", "new", "d"], ["FAIL", "both", "d"], ["FAIL", known, "d"], ["RAISE", "x = 1", "e"], ["PASS", "fine", ""]]
        theirs = [["FAIL", "both", "d"], ["PASS", "new", ""]]
        self.assertEqual([row[1] for row in unexplained(ours, theirs)], ["new", "x = 1"])


if __name__ == "__main__":
    if sys.argv[1:2] == ["--suite"]:
        run_suite(Path(sys.argv[2]), Path(sys.argv[3]))
    if len(sys.argv) == 2 and Path(sys.argv[1], "_tools").is_dir():
        sys.exit(main(Path(sys.argv[1]).resolve()))
    sys.path.insert(0, str(APP))
    unittest.main()
