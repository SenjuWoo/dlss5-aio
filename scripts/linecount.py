"""Which lines of app/core one test file runs, with the standard library only.

    AIO_COVERAGE=out.txt python scripts/linecount.py app/tests/test_x.py

Uses sys.monitoring (Python 3.12 and later): each line reports once and is
then switched off, so the tests run at nearly full speed.
"""
from __future__ import annotations

import os
import runpy
import sys
from pathlib import Path

CORE = Path(__file__).resolve().parents[1] / "app" / "core"


def lines_of(path: Path) -> set[int]:
    """Line numbers that hold code."""
    todo, out = [compile(path.read_bytes(), str(path), "exec")], set()
    while todo:
        code = todo.pop()
        out.update(line for _a, _b, line in code.co_lines() if line)
        todo.extend(c for c in code.co_consts if hasattr(c, "co_lines"))
    return out


def report(folder: Path, core: Path) -> float:
    seen: dict[str, set[int]] = {}
    for f in folder.glob("*.txt"):
        for row in f.read_text(encoding="utf8").splitlines():
            name, _, numbers = row.partition("\t")
            seen.setdefault(name, set()).update(map(int, numbers.split()))
    rows, have, want = [], 0, 0
    for path in sorted(core.rglob("*.py")):
        name = path.relative_to(core).as_posix()
        code = lines_of(path)
        hit = len(code & seen.get(name, set()))
        have, want = have + hit, want + len(code)
        rows.append((hit / len(code) if code else 1.0, name, len(code)))
    for share, name, count in sorted(rows):
        print(f"{share * 100:5.1f} %  {name}  ({count} lines)")
    total = 100 * have / want if want else 0.0
    print(f"{total:5.1f} %  of app/core")
    return total


def main() -> None:
    root, seen = str(CORE).lower() + os.sep, {}
    mon = sys.monitoring

    def on_line(code, line):
        name = code.co_filename
        if name.lower().startswith(root):
            seen.setdefault(name, set()).add(line)
        return mon.DISABLE

    mon.use_tool_id(mon.COVERAGE_ID, "linecount")
    mon.register_callback(mon.COVERAGE_ID, mon.events.LINE, on_line)
    mon.set_events(mon.COVERAGE_ID, mon.events.LINE)
    sys.argv = sys.argv[1:]
    sys.path[0] = str(Path(sys.argv[0]).resolve().parent)
    try:
        runpy.run_path(sys.argv[0], run_name="__main__")
    finally:
        mon.set_events(mon.COVERAGE_ID, 0)
        with open(os.environ["AIO_COVERAGE"], "w", encoding="utf8") as f:
            for name, numbers in seen.items():
                f.write(Path(name).relative_to(CORE).as_posix() + "\t" + " ".join(map(str, sorted(numbers))) + "\n")


if __name__ == "__main__":
    main()
