#!/usr/bin/env python3
"""Checks on the checkout that need no build and no third-party package.

    python scripts/check_release.py              everything, links on the web included
    python scripts/check_release.py --offline    what the checkout alone can answer
    python scripts/check_release.py --print-version
    python scripts/check_release.py --notes 3.0.0     that version's part of the changelog

1. One version: the changelog has an entry for core/update.py's VERSION, and the
   bootloader script knows the source of the PyInstaller the lock file asks for.
2. Links: relative ones and their #anchors in every document, links into this
   repository (in the documents and in the app's own code) against the files
   here, and the rest of the documents' web links online.
3. Documents that must exist, and nothing of the machine they were written on.
4. No shader of the providers whose licence forbids bundling.

Only a dead web link (404, 410) fails; a site that blocks robots or is down is
printed as a warning, so the check does not depend on somebody's firewall.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = "https://github.com/SenjuWoo/dlss5-aio"
NEEDED = ("README.md", "CHANGELOG.md", "CREDITS.md", "LICENSE", "LICENSE.md", "START-HERE.txt", "SECURITY.md",
          "docs/RUNTIME-SOURCES.md", "app/UPSTREAM.md", "app/UPSTREAM-LICENSE.txt")
WEB_DOCS = ("README.md", "CREDITS.md", "START-HERE.txt", "LICENSE.md")
RESTRICTED = re.compile(r"(lumenite|quantmotion|martys|launchpad|immerse|vort)", re.IGNORECASE)
URL = re.compile(r"https?://[^\s\)\[\]\"'<>`]+")
MD_LINK = re.compile(r"\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)|<(?:img|a)\b[^>]*?(?:src|href)=\"([^\"]+)\"")
PRIVATE = re.compile(r"[A-Za-z]:[\\/]Users[\\/](?!you\b|name\b|<)\w+|/home/(?!you\b|user\b)\w+", re.IGNORECASE)

problems: list[str] = []


def text(path: Path) -> str:
    return path.read_text(encoding="utf8", errors="replace")


def tracked() -> list[Path]:
    """Files of the repository, new ones not yet added included."""
    out = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=ROOT,
                         capture_output=True, check=True).stdout.decode("utf8")
    return [p for p in (ROOT / n for n in out.split("\0") if n) if p.is_file()]


def version() -> str:
    found = re.search(r'^VERSION = "(\d+\.\d+\.\d+)"', text(ROOT / "app/core/update.py"), re.M)
    if not found:
        raise SystemExit("app/core/update.py has no VERSION = \"x.y.z\"")
    return found[1]


def notes(wanted: str) -> str:
    part = re.search(rf"^## {re.escape(wanted)}\b[^\n]*\n(.*?)(?=^## |\Z)", text(ROOT / "CHANGELOG.md"), re.M | re.S)
    return part[1].strip() if part else ""


def anchors(path: Path) -> set[str]:
    """The names GitHub gives a document's headings."""
    out: set[str] = set()
    body = re.sub(r"^```.*?^```", "", text(path), flags=re.M | re.S)
    for title in re.findall(r"^#{1,6}\s+(.+?)\s*#*$", body, re.M):
        title = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", title).replace("`", "")
        name = re.sub(r"[^\w\- ]", "", title.lower()).strip().replace(" ", "-")
        n, plain = 0, name
        while name in out:
            n += 1
            name = f"{plain}-{n}"
        out.add(name)
    out.update(re.findall(r"<a (?:id|name)=\"([^\"]+)\"", body))
    return out


def check_target(where: str, path: Path, anchor: str) -> None:
    if not path.exists():
        problems.append(f"{where}: {path.relative_to(ROOT) if path.is_relative_to(ROOT) else path} does not exist")
    elif anchor and path.suffix == ".md" and anchor.lower() not in anchors(path):
        problems.append(f"{where}: {path.name} has no heading #{anchor}")


def check_versions() -> None:
    now = version()
    if not notes(now):
        problems.append(f"CHANGELOG.md has no entry for {now}")
    asked = re.search(r"^pyinstaller==([\d.]+)", text(ROOT / "requirements-build.txt"), re.M | re.I)
    known = re.search(r"\$SDIST_VERSION = '([\d.]+)'", text(ROOT / "scripts/Build-Bootloader.ps1"))
    if not asked or not known or asked[1] != known[1]:
        problems.append("requirements-build.txt and scripts/Build-Bootloader.ps1 name different PyInstaller versions")
    top = dict(re.findall(r"^([A-Za-z][\w.-]*)==([\w.]+)", text(ROOT / "requirements-build.in"), re.M))
    lock = {k.lower(): v for k, v in re.findall(r"^([\w.-]+)==([\w.]+)", text(ROOT / "requirements-build.txt"), re.M)}
    for name, wanted in top.items():
        if lock.get(name.lower()) != wanted:
            problems.append(f"requirements-build.txt does not hold {name}=={wanted}; run the uv line in its header")


def check_documents(files: list[Path]) -> set[str]:
    """Relative links and links into this repository. Returns the other web links."""
    web: set[str] = set()
    for path in files:
        name = path.relative_to(ROOT).as_posix()
        if path.suffix not in (".md", ".txt", ".py", ".yml") or name.startswith("app/tests/"):
            continue
        body = text(path)
        if path.suffix == ".md":
            for found in MD_LINK.findall(body):
                link = (found[0] or found[1]).strip("<>")
                if re.match(r"[a-z]+:", link):
                    continue
                target, _, anchor = link.partition("#")
                check_target(name, (path.parent / target).resolve() if target else path, anchor)
        if path.suffix in (".md", ".txt") and (hit := PRIVATE.search(body)):
            problems.append(f"{name}: names a folder of somebody's PC ({hit[0]})")
        for url in URL.findall(body):
            url = url.rstrip(".,;:!?\\")
            inside = re.match(re.escape(REPO) + r"/(?:blob|tree|raw)/main/([^#?]+)#?(.*)$", url)
            if inside and "{" not in url:
                check_target(name, ROOT / inside[1], inside[2])
            elif (own := re.match(re.escape(REPO) + r"/?#(.+)$", url)):
                check_target(name, ROOT / "README.md", own[1])
            elif name in WEB_DOCS:
                web.add(url)
    return web


def ask(url: str) -> tuple[str, int, str]:
    request = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) dlss5-aio-linkcheck", "Accept": "*/*"})
    try:
        with urllib.request.urlopen(request, timeout=20) as reply:
            return url, reply.status, ""
    except urllib.error.HTTPError as e:
        return url, e.code, ""
    except (OSError, ValueError) as e:
        return url, 0, str(getattr(e, "reason", e))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--print-version", action="store_true")
    ap.add_argument("--notes", metavar="VERSION")
    a = ap.parse_args()
    if a.print_version:
        print(version())
        return 0
    if a.notes:
        found = notes(a.notes)
        sys.stdout.buffer.write((found + "\n").encode("utf8"))
        return 0 if found else 1

    files = tracked()
    check_versions()
    web = check_documents(files)
    problems.extend(f"{name} is missing" for name in NEEDED if not (ROOT / name).is_file())
    problems.extend(f"{p.relative_to(ROOT).as_posix()}: this provider's licence forbids bundling its files" for p in files
                    if RESTRICTED.search(p.relative_to(ROOT).as_posix()) and p.suffix in (".fx", ".fxh", ".zip", ".7z"))
    if not a.offline:
        with ThreadPoolExecutor(8) as pool:
            for url, status, why in pool.map(ask, sorted(web)):
                if status in (404, 410):
                    problems.append(f"dead link ({status}): {url}")
                elif status != 200:
                    print(f"docs     not verified: {url} ({status or why})")
    for line in problems:
        print("docs     " + line)
    print(f"docs     {'FAILED' if problems else 'ok'}: version {version()}, {len(files)} files, "
          f"{len(web)} web links{' not asked' if a.offline else ''}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
