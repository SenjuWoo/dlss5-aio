# Build the game-only Windows application; runtime files come from publishers.
# One-folder layout on purpose: the single-file build self-extracts to %TEMP% and
# is flagged by Microsoft Defender's ML (Wacatac/Contebrew) and reputation (Suschil!rfn) engines.
import re
from pathlib import Path

from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo)

app_dir = Path(SPECPATH)
# The one place that holds the version is core/update.py.
version = re.search(r'^VERSION = "(\d+\.\d+\.\d+)"', (app_dir / "core" / "update.py").read_text(encoding="utf8"), re.M)[1]
numbers = (*map(int, version.split(".")), 0)
properties = VSVersionInfo(
    ffi=FixedFileInfo(filevers=numbers, prodvers=numbers, mask=0x3F, flags=0, OS=0x40004, fileType=1, subtype=0),
    kids=[StringFileInfo([StringTable("040904B0", [StringStruct(name, value) for name, value in (
        ("CompanyName", "SenjuWoo"),
        ("FileDescription", "DLSS 5 AIO game DLL and neural rendering manager"),
        ("FileVersion", f"{version}.0"),
        ("InternalName", "DLSS5-AIO"),
        ("LegalCopyright", "MIT licensed. Upstream copyrights preserved in UPSTREAM-LICENSE.txt."),
        ("OriginalFilename", "DLSS5-AIO.exe"),
        ("ProductName", "DLSS 5 AIO"),
        ("ProductVersion", f"{version}.0"),
        ("Comments", "https://github.com/SenjuWoo/dlss5-aio"),
    )])]), VarFileInfo([VarStruct("Translation", [1033, 1200])])])

# read at runtime from beside core/: the window's words, the shaders this tool
# wrote, and the in-game probe once it has been built
datas = [(str(app_dir / folder), into) for folder, into in (("lang", "lang"), ("shaders", "shaders"), ("probe/bin", "probe"))
         if (app_dir / folder).is_dir()]
datas.append((str(app_dir / "DLSS5-AIO-cli.cmd"), "."))
a = Analysis(
    [str(app_dir / "dlss5_aio.py")],
    pathex=[str(app_dir)],
    binaries=[],
    datas=datas,
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
# Tcl's time zones and its own translated messages: about 750 small files that
# nothing here reads, and most of the time an extraction took.
a.datas = [entry for entry in a.datas if not {"tzdata", "msgs"} & set(Path(entry[0]).parts)]
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [], exclude_binaries=True,
    name="DLSS5-AIO", debug=False, bootloader_ignore_signals=False,
    strip=False, upx=False, console=False, disable_windowed_traceback=False,
    icon=str(app_dir / "dlss5-aio.ico"),
    version=properties,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="DLSS5-AIO")
