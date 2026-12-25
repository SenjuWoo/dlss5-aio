"""Everything CI checks, in one command:  python scripts/check.py

    python scripts/check.py                 lint, docs and links in the checkout, every test
    python scripts/check.py scan pe         only the tests whose file name contains a word
    python scripts/check.py --list          the test files
    python scripts/check.py --coverage      also how much of app/core the tests run

Each test file runs in its own process, a few at a time, with an empty
profile and temporary folder: no test can reach the settings, the log or the
download cache of the person running it, and none goes online.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "app" / "tests"
# The first two download the real third-party files. test_all.py is upstream's
# suite, one long script that needs the internet and ends at its first exception;
# test_aio_m_engine_reference.py runs it and compares it with upstream's own answers.
BY_HAND = {"test_install.py", "test_clean_machine.py", "test_all.py"}
TIMEOUT = 600


def test_files(words: list[str]) -> list[Path]:
    found = [p for p in sorted(TESTS.glob("test_*.py")) if p.name not in BY_HAND]
    return [p for p in found if not words or any(w in p.name for w in words)]


def run_test(path: Path, coverage: Path | None) -> tuple[Path, int, str, float]:
    with tempfile.TemporaryDirectory(prefix="aio-check-", ignore_cleanup_errors=True) as own:
        env = dict(os.environ, DLSS5_AIO_OFFLINE="1", PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
        for name in ("LOCALAPPDATA", "APPDATA", "TEMP", "TMP"):
            folder = Path(own, name.lower())
            folder.mkdir()
            env[name] = str(folder)
        if coverage:
            env["AIO_COVERAGE"] = str(coverage / (path.stem + ".txt"))
            cmd = [sys.executable, str(ROOT / "scripts" / "linecount.py"), str(path)]
        else:
            cmd = [sys.executable, str(path)]
        start = time.perf_counter()
        try:
            done = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf8",
                                  errors="replace", timeout=TIMEOUT)
            code, out = done.returncode, done.stdout + done.stderr
        except subprocess.TimeoutExpired as e:
            code, out = 1, f"{e.stdout or ''}{e.stderr or ''}\nstill running after {TIMEOUT} s"
        return path, code, out, time.perf_counter() - start


def ruff() -> int:
    found = shutil.which("ruff")
    if not found:
        print("lint     skipped, ruff is not installed (pip install ruff)")
        return 0
    done = subprocess.run([found, "check", "--quiet", "."], cwd=ROOT)
    print("lint     " + ("ok" if done.returncode == 0 else "FAILED"))
    return done.returncode


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("words", nargs="*")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--tests-only", action="store_true", help="skip lint and the document checks")
    ap.add_argument("--coverage", action="store_true")
    ap.add_argument("--floor", type=float, default=0.0, help="with --coverage: fail below this percentage")
    ap.add_argument("-j", type=int, default=max(1, min(4, (os.cpu_count() or 2) // 2)), help="test files at a time")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")     # a failure may quote any character
    files = test_files(a.words)
    if a.list:
        print("\n".join(p.name for p in files))
        return 0
    if not files:
        print("no test file has that in its name")
        return 2
    failed = 0
    if not a.tests_only and not a.words:
        failed += ruff() != 0
        failed += subprocess.run([sys.executable, str(ROOT / "scripts" / "check_release.py"), "--offline"]).returncode != 0

    folder = Path(tempfile.mkdtemp(prefix="aio-coverage-")) if a.coverage else None
    total, start = 0, time.perf_counter()
    with ThreadPoolExecutor(a.j) as pool:
        for path, code, out, took in pool.map(lambda p: run_test(p, folder), files):
            counts = re.findall(r"^Ran (\d+) tests?", out, re.M)
            total += sum(map(int, counts))
            print(f"{path.stem:28}{'ok' if code == 0 else 'FAILED':8}{took:6.1f} s  "
                  f"{counts[-1] + ' tests' if counts else ''}", flush=True)
            if code:
                failed += 1
                print("\n".join("    " + line for line in out.strip().splitlines()[-60:]), flush=True)
    print(f"\n{len(files)} files, {total} tests, {time.perf_counter() - start:.0f} s, {failed} failed")
    if folder:
        import linecount
        share = linecount.report(folder, ROOT / "app" / "core")
        shutil.rmtree(folder, ignore_errors=True)
        if share < a.floor:
            print(f"below the floor of {a.floor:.0f} %")
            failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
