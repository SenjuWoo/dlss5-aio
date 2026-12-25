"""Reading game folders: one bounded walk, and one listing shared by a scan.

A scan asks several questions about every game folder (which program, which
upscalers, which anti-cheat, a Remix runtime), and each used to walk the tree
again. Inside `with shared():` a folder is read once and the answers are kept
until the last scan ends. Outside of it every listing is read from the disk,
so nothing here can be older than the question.

The walk goes breadth first. A game keeps its program and its runtimes near
the top; mods, saves and captures are deep, and a walk that went into them
first ran out of time before it had seen the game.
"""
from __future__ import annotations

import os
import threading
import time
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager

# why a walk ended
COMPLETE, TIME, FOLDERS, ENOUGH = "complete", "time", "folders", "enough"

MAX_FOLDERS = 6000
SECONDS = 6.0
KEEP_NAMES = 400_000            # names held by one scan; past it folders are read again

_lock = threading.Lock()
_users = 0
_kept: dict[str, tuple] = {}
_names = 0


def _key(folder) -> str:
    return os.path.normcase(os.path.abspath(folder))


@contextmanager
def shared() -> Iterator[None]:
    """Keep the listings read in here. Nested and parallel uses share them;
    the last one out drops them."""
    global _users
    with _lock:
        _users += 1
    try:
        yield
    finally:
        with _lock:
            _users -= 1
            if not _users:
                _forget()


def _forget() -> None:
    global _names
    _kept.clear()
    _names = 0


def forget(folder=None) -> None:
    """Something was written: read `folder` and what is under it again."""
    global _names
    with _lock:
        if folder is None:
            _forget()
            return
        top = _key(folder)
        for k in [k for k in _kept if k == top or k.startswith(top + os.sep)]:
            entry = _kept.pop(k)
            _names -= len(entry[0]) + len(entry[1])


def listing(folder) -> tuple[tuple[str, ...], tuple[str, ...], frozenset[str], frozenset[str]]:
    """(folders, files, symbolic links to folders, junctions) by name, in the
    order Windows gives them; all empty when the folder cannot be read. The
    links and junctions are among the folders too."""
    global _names
    key = _key(folder)
    hit = _kept.get(key)
    if hit is not None:
        return hit
    dirs, files, links, junctions = [], [], [], []
    try:
        with os.scandir(folder) as entries:
            for e in entries:
                try:
                    is_dir = e.is_dir()
                except OSError:
                    is_dir = False
                if not is_dir:
                    files.append(e.name)
                    continue
                dirs.append(e.name)
                if e.is_symlink():
                    links.append(e.name)
                elif e.is_junction():
                    junctions.append(e.name)
    except OSError:
        return (), (), frozenset(), frozenset()
    out = tuple(dirs), tuple(files), frozenset(links), frozenset(junctions)
    with _lock:
        if _users and _names < KEEP_NAMES and key not in _kept:
            _kept[key] = out
            _names += len(dirs) + len(files)
    return out


class Walk:
    """Iterate like os.walk: (folder, subfolders, files), where taking a name
    out of `subfolders` keeps the walk out of it. Symbolic links are listed
    and not followed; a junction is followed unless it leads back.

        walk = Walk(folder, depth=5)
        for root, dirs, files in walk: ...
        if walk.stopped != COMPLETE: ...

    `depth` is how many levels under `folder` are read. `stopped` says why it
    ended: everything was seen, the time was up, or the folder limit was
    reached. A loop that breaks out itself calls `enough()` first.
    """

    def __init__(self, folder, depth: int | None = None, seconds: float = SECONDS,
                 folders: int = MAX_FOLDERS):
        self.folder, self.depth = os.fspath(folder), depth
        self.seconds, self.folders = seconds, folders
        self.seen = 0
        self.stopped = COMPLETE

    def enough(self) -> None:
        self.stopped = ENOUGH

    def __iter__(self) -> Iterator[tuple[str, list[str], list[str]]]:
        self.seen, self.stopped = 0, COMPLETE
        until = time.monotonic() + self.seconds
        todo = deque([(self.folder, 0)])
        through: set[str] = set()        # where the junctions taken so far lead
        while todo:
            if self.seen >= self.folders:
                self.stopped = FOLDERS
                return
            if self.seen and time.monotonic() > until:
                self.stopped = TIME
                return
            root, level = todo.popleft()
            self.seen += 1
            dirs_, files_, links, junctions = listing(root)
            dirs, files = list(dirs_), list(files_)
            yield root, dirs, files
            if self.depth is not None and level >= self.depth:
                continue
            for name in dirs:
                if name in links:
                    continue
                sub = os.path.join(root, name)
                if name in junctions and not self._new(sub, through):
                    continue
                todo.append((sub, level + 1))

    @staticmethod
    def _new(junction: str, through: set[str]) -> bool:
        """Does it lead somewhere this walk has not been, and is not in?"""
        try:
            to = _key(os.path.realpath(junction))
        except OSError:
            return False
        here = _key(junction)
        if to in through or here == to or here.startswith(to.rstrip(os.sep) + os.sep):
            return False
        through.add(to)
        return True
