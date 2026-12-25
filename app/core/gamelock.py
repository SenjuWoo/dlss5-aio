"""Serialize AIO writers to a game across the GUI and CLI.

The operating system releases the lock after a crash. Keeping the empty
sidecar avoids a race caused by deleting a file another process has opened.
"""
from contextlib import contextmanager, ExitStack
from functools import wraps
from pathlib import Path
import errno
import os
import threading

_held = threading.local()


class GameBusy(OSError):
    """Another install, update or restore is writing to this game now."""


class GameFolderError(OSError):
    """The folder cannot be written to at all, so waiting changes nothing."""


def cannot_write(folder, error: OSError) -> str:
    """What to tell the person whose game folder refused a write."""
    from . import games, net
    if not games._isdir(folder):
        return f"{folder} does not exist."
    if net.is_disk_full(error):
        return net.disk_full_message(error, folder, net.CACHE)
    if not isinstance(error, PermissionError) and error.errno != errno.EACCES:
        return f"Cannot write into {folder}: {error}"
    if games.is_locked_store_path(folder):
        # Xbox / Game Pass: the folder is owned by the system, and elevation
        # does not help - the Xbox app has the switch for it.
        return f"No permission to write into:\n{folder}\n\n{games.XBOX_HINT}"
    return (f"No permission to write into:\n{folder}\n\n"
            f"Close the game if it is running, then try again. If that is not "
            f"it, right-click DLSS5-AIO.exe and choose 'Run as "
            f"administrator' - some games installed outside Steam or Epic sit "
            f"in folders only an administrator can write to.")


@contextmanager
def locked(folder):
    """Hold one nonblocking OS lock; never take over another writer's lock."""
    path = Path(folder).resolve() / ".dlss5-aio.lock"
    key = os.path.normcase(str(path))
    held = getattr(_held, "paths", None)
    if held is None:
        held = _held.paths = set()
    # Route switching and failed-install rollback call uninstall internally.
    if key in held:
        yield
        return
    if path.is_symlink():
        raise OSError("The game's AIO lock is a symbolic link; no changes were made.")
    try:
        handle = path.open("a+b")
    except OSError as error:
        # Without a cause: prefs.mutation_lock() takes an error with one for
        # another writer's lock and waits for it.
        raise GameFolderError(error.errno, error.strerror, str(path)) from None
    with handle:
        if os.fstat(handle.fileno()).st_nlink != 1:
            raise OSError("The AIO lock has multiple hard links; no changes were made.")
        if handle.tell() == 0:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise GameBusy("Another AIO operation is writing to this game. Wait for it to finish.") from error
        held.add(key)
        try:
            yield
        finally:
            held.remove(key)
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle, fcntl.LOCK_UN)


# what the lock says when it is not given: a sentence for the person, never a crash
REFUSALS = (GameFolderError, GameBusy)


@contextmanager
def game_locked(folder):
    """locked() for a game's folder: one that refuses the lock says why in words."""
    with ExitStack() as stack:
        try:
            stack.enter_context(locked(folder))
        except GameFolderError as error:
            raise GameFolderError(cannot_write(folder, error)) from None
        yield


def exclusive(function):
    """Give the install and runtime updater the same game-folder boundary."""
    @wraps(function)
    def wrapped(game, *args, **kwargs):
        # CLI paths and library roots can differ, but share the executable's directory.
        folders = {Path(game.folder).resolve(), Path(getattr(game, "install_dir", game.folder)).resolve()}
        with ExitStack() as stack:
            for folder in sorted(folders, key=lambda item: os.path.normcase(str(item))):
                stack.enter_context(game_locked(folder))
            return function(game, *args, **kwargs)
    return wrapped
