r"""Two answers that sit in a game's own files and need no guessing.

Unity writes the graphics APIs a build may use, in order, into
<name>_Data\globalgamemanagers (class 141, BuildSettings). The player takes
the first one that works, so the first entry is what the game renders with.
Every Unity 6 build ships a DirectX 12 core DLL whether it uses it or not,
which is why the DLLs beside the exe do not answer this.

Xbox and Game Pass packages cannot be read as programs, but carry two XML
files that can: appxmanifest.xml names the processor architecture and
MicrosoftGame.config the exe, the title, and whether it is an add-on for
another game.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path

# ------------------------------------------------------------------ Unity

_UNITY = {0: "OPENGL", 1: "DX9", 2: "DX11", 17: "OPENGL", 18: "DX12", 21: "VULKAN",
          4: "", 8: "", 11: "", 16: ""}     # present in the list, not on Windows
MAX_UNITY = 64 * 1024 * 1024        # for the parts that are read; Albion's file is 72 MB


def unity_data(exe: Path) -> Path | None:
    """The data folder of a Unity player, or None when it is not one."""
    folder = exe.with_name(exe.stem + "_Data")
    for name in ("globalgamemanagers", "data.unity3d", "mainData"):
        if (folder / name).is_file():
            return folder
    return None


def unity_apis(exe: Path) -> list[str]:
    """The build's graphics APIs, first choice first; [] when it is not a
    Unity game or its settings are packed where this cannot read them.
    Unity 4 has no such list and draws with DirectX 9 unless told otherwise."""
    folder = unity_data(exe)
    if folder is None:
        return []
    for name in ("globalgamemanagers", "mainData"):
        try:
            with open(folder / name, "rb") as f:
                found = _build_apis(f)
        except (OSError, ValueError, IndexError, struct.error):
            continue
        if found:
            return [a for a in (_UNITY[n] for n in found) if a]
    return []


def _build_apis(f) -> list[int]:
    """BuildSettings.m_GraphicsAPIs out of a serialized file: its table of
    contents, which ends where the data starts, and the one object."""
    d = f.read(48)
    version, data_at = struct.unpack_from(">2I", d, 8)
    big = d[16]
    p = 20
    if version >= 22:
        data_at = struct.unpack_from(">Q", d, 32)[0]
        p = 48
    if not 9 <= version <= 40 or data_at > MAX_UNITY:
        raise ValueError("another format")
    f.seek(0)
    d = f.read(data_at)
    e = ">" if big else "<"
    engine = d[p:d.index(b"\0", p)]
    made_with = tuple(int(n) for n in engine.split(b".")[:2])
    if made_with < (5, 1):                      # the list came with 5.1; some builds hide theirs as 0.0.0
        return [1] if version < 14 else []
    p += len(engine) + 1 + 4                    # Unity's version, the platform
    if version >= 13:
        if d[p]:
            raise ValueError("carries type trees")
        p += 1
    count = struct.unpack_from(e + "i", d, p)[0]
    p += 4
    classes = []
    for _ in range(count):
        number = struct.unpack_from(e + "i", d, p)[0]
        p += 4 + (1 if version >= 16 else 0) + (2 if version >= 17 else 0)
        if version >= 13:
            if (version < 16 and number < 0) or (version >= 16 and number == 114):
                p += 16
            p += 16
        classes.append(number)
    if version < 14:
        p += 4
    objects = struct.unpack_from(e + "i", d, p)[0]
    p += 4
    for _ in range(objects):
        if version >= 14:
            p = (p + 3) & ~3
            p += 8
        else:
            p += 4
        at = struct.unpack_from(e + ("q" if version >= 22 else "I"), d, p)[0]
        p += 8 if version >= 22 else 4
        size, kind = struct.unpack_from(e + "Ii", d, p)
        p += 8
        if version < 16:
            kind = struct.unpack_from(e + "H", d, p)[0]
            p += 2 + (2 if version < 11 else 0)
        else:
            kind = classes[kind]
        if 11 <= version < 17:
            p += 2
        if version in (15, 16):
            p += 1
        if kind == 141 and size <= MAX_UNITY:
            f.seek(data_at + at)
            return _tail_list(f.read(size), e)
    return []


def _tail_list(b: bytes, e: str) -> list[int]:
    """The list of APIs is the last thing in the object: a count, then that
    many numbers this knows."""
    for n in range(1, 7):
        at = len(b) - 4 * (n + 1)
        if at < 0:
            break
        got = struct.unpack_from(f"{e}{n + 1}i", b, at)
        if got[0] == n and all(v in _UNITY for v in got[1:]):
            return list(got[1:])
    return []


# ------------------------------------------------------------------- Xbox

@dataclass(frozen=True)
class Package:
    title: str = ""
    exe: str = ""               # relative to the folder, forward slashes
    bitness: int | None = None
    addon: bool = False         # an expansion of another package


def _xml(path: Path):
    from xml.etree import ElementTree
    if not path.is_file() or path.stat().st_size > 1024 * 1024:
        return None
    raw = path.read_bytes()
    if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
        return None             # neither file has one; do not expand anything
    return ElementTree.fromstring(raw)


def _all(root, name: str) -> list:
    """Elements by local name: the two files use several namespaces."""
    return [e for e in root.iter() if isinstance(e.tag, str) and e.tag.rpartition("}")[2] == name]


def _said(value) -> str:
    """A text that is a text and not a pointer into a resource file."""
    value = (value or "").strip()
    return "" if value.lower().startswith("ms-resource") else value


def xbox_package(folder: Path) -> Package | None:
    """What the package files in `folder` say, or None when it has none."""
    from xml.etree import ElementTree
    title = exe = ""
    bitness, addon, seen = None, False, False
    try:
        root = _xml(folder / "appxmanifest.xml")
    except (OSError, ElementTree.ParseError):
        root = None
    if root is not None:
        seen = True
        for e in _all(root, "Identity"):
            bitness = {"x64": 64, "x86": 32}.get(e.get("ProcessorArchitecture", "").lower())
        for e in _all(root, "Properties"):
            for name in _all(e, "DisplayName"):
                title = _said(name.text)
    try:
        root = _xml(folder / "MicrosoftGame.config")
    except (OSError, ElementTree.ParseError):
        root = None
    if root is not None:
        seen = True
        programs = [e for e in _all(root, "Executable") if e.get("Name")]
        desktop = [e for e in programs if (e.get("TargetDeviceFamily") or "PC").upper() in ("PC", "WINDOWS.DESKTOP")]
        exe = (desktop or programs)[0].get("Name", "").replace("\\", "/").strip("/") if programs else ""
        for e in _all(root, "ShellVisuals"):
            title = _said(e.get("DefaultDisplayName")) or title
        addon = not programs and bool(_all(root, "MainPackageDependency") or _all(root, "TargetDeviceFamilyForDLC"))
    return Package(title, exe, bitness, addon) if seen else None
