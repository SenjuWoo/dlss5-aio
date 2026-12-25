"""Where Windows keeps its own tools.

A bare name handed to CreateProcess is looked up in the program's own folder
and in the current folder before System32, so a file called tasklist.exe in a
downloads folder would be started in place of Windows' own. Everything this
tool starts that belongs to Windows is started by the full path given here.
"""
from __future__ import annotations

import os
from pathlib import Path

# Beside System32 itself: PowerShell has a folder of its own in there, and
# explorer.exe sits one level up.
_BELOW = ("", "WindowsPowerShell/v1.0", "..")


def system_folder() -> Path:
    """System32, as Windows itself names it; %SystemRoot% can be changed by
    whoever started this program."""
    if os.name == "nt":
        import ctypes
        buffer = ctypes.create_unicode_buffer(32768)
        length = ctypes.windll.kernel32.GetSystemDirectoryW(buffer, len(buffer))
        if 0 < length < len(buffer):
            return Path(buffer.value)
    return Path(r"C:\Windows\System32")


def system_tool(name: str) -> str:
    """The full path of one of Windows' own programs ("tasklist", "tar.exe").

    A tool this Windows does not have still gets a full path in System32:
    starting it then fails with "not found" and never finds another file of
    that name on the way.
    """
    file = Path(name).name
    if not Path(file).suffix:
        file += ".exe"
    folder = system_folder()
    for below in _BELOW:
        path = Path(os.path.normpath(folder / below / file))
        if path.is_file():
            return str(path)
    return str(folder / file)
