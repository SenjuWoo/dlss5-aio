r"""Render the real window off screen and save PNGs, without touching the user's profile.

Development tool, not shipped. The window is created outside the visible desktop,
fully transparent and never activated, so it does not steal focus from a running
game.

    python app/_tools/ui_shots.py --out .build/shots --profile .build/shots/profile library dlss
    python app/_tools/ui_shots.py --out .build/shots --profile <copy of a profile> --real library "game:Cyberpunk 2077"

Pages: library, dlss, game:<name part>, and any other page name the shell knows.
Options after a page, separated by '+': scroll=<px>, settings (open a game's
settings), wait=<seconds>, size=<WxH>, call=<App method, dotted for a part of
it, with words after a colon: call=shell.open_palette,
call=game_page.open_tab:driver>, pick=<n> (pick the first n games of the library).
A dialog the call opens is saved beside the page as <name>-dialog.png.
Without --real the library is a handful of disposable fake-PE games written to
the profile folder; no store on this PC is read, and the card, the driver and
the checks on "my PC" are those of an example PC.
"""
from __future__ import annotations

import argparse
import atexit
import ctypes
import json
import os
import re
import struct
import sys
import time
import zlib
from ctypes import wintypes
from pathlib import Path

HERE = Path(__file__).resolve().parent
OFF = -20000                    # where every window of this process goes


def _png(path: Path, w: int, h: int, bgra: bytes) -> None:
    rows = bytearray()
    stride = w * 4
    for y in range(h):
        line = bytearray(bgra[y * stride:(y + 1) * stride])
        line[0::4], line[2::4] = line[2::4], line[0::4]
        line[3::4] = b"\xff" * w
        rows += b"\0" + line

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(bytes(rows), 6)) + chunk(b"IEND", b""))


def grab(hwnd: int, path: Path) -> tuple[int, int]:
    """PrintWindow of the client area: works for a window outside the desktop."""
    u, g = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
    for f in (u.GetDC, g.CreateCompatibleDC, g.CreateCompatibleBitmap, g.SelectObject):
        f.restype = ctypes.c_void_p
    u.GetDC.argtypes = [wintypes.HWND]
    u.ReleaseDC.argtypes = [wintypes.HWND, ctypes.c_void_p]
    u.PrintWindow.argtypes = [wintypes.HWND, ctypes.c_void_p, wintypes.UINT]
    g.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
    g.CreateCompatibleBitmap.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
    g.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    g.DeleteObject.argtypes = g.DeleteDC.argtypes = [ctypes.c_void_p]
    g.GetDIBits.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT, wintypes.UINT,
                            ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]
    r = wintypes.RECT()
    u.GetClientRect(wintypes.HWND(hwnd), ctypes.byref(r))
    w, h = r.right, r.bottom
    dc = u.GetDC(hwnd)
    mem = g.CreateCompatibleDC(dc)
    bmp = g.CreateCompatibleBitmap(dc, w, h)
    old = g.SelectObject(mem, bmp)
    u.PrintWindow(hwnd, mem, 1 | 2)          # client only, full content
    head = struct.pack("<IiiHHIIiiII", 40, w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
    buf = ctypes.create_string_buffer(w * h * 4)
    info = ctypes.create_string_buffer(head + b"\0" * 16)
    g.SelectObject(mem, old)
    g.GetDIBits(mem, bmp, 0, h, buf, info, 0)
    g.DeleteObject(bmp)
    g.DeleteDC(mem)
    u.ReleaseDC(hwnd, dc)
    _png(path, w, h, buf.raw)
    return w, h


def fixtures(root: Path) -> list[Path]:
    """Disposable games that cover the states a page has to draw."""
    sys.path.insert(0, str(HERE))
    from fake_pe import dll
    out = []
    table = [
        ("Harbor Lights", {"nvngx_dlss.dll": "3.7.20", "nvngx_dlssg.dll": "3.7.10", "libxess.dll": "1.3.0"}),
        ("Cold Meridian", {"nvngx_dlss.dll": "310.9.16"}),
        ("Paper Rally", {"amd_fidelityfx_dx12.dll": "1.0.0"}),
        ("Quiet Orbit", {}),
        ("Glass Frontier Online", {"nvngx_dlss.dll": "3.5.0", "EasyAntiCheat/EasyAntiCheat_EOS_Setup.exe": "1.0"}),
        ("Night Freight", {"nvngx_dlss.dll": "310.4.0", "nvngx_dlssg.dll": "310.4.0", "nvngx_dlssd.dll": "310.4.0"}),
        ("Salt and Copper", {"nvngx_dlss.dll": "2.4.12"}),
        ("Tide Engine", {"nvngx_dlss.dll": "3.8.10", "libxess.dll": "2.0.2"}),
        ("Lantern Deep", {"amd_fidelityfx_vk.dll": "1.0.0"}),
        ("Iron Orchard", {"nvngx_dlss.dll": "310.9.16", "nvngx_dlssg.dll": "310.9.16"}),
    ]
    for name, files in table:
        d = root / name
        d.mkdir(parents=True, exist_ok=True)
        (d / (name.replace(" ", "") + ".exe")).write_bytes(dll("1.0.0", size=2_000_000))
        for rel, ver in files.items():
            p = d / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(dll(ver))
        out.append(d)
    return out


def draw_covers(made: list[Path], profile: Path) -> None:
    from types import SimpleNamespace

    import demo_covers
    from core import covers
    for folder in made:
        picture = profile / "drawn.png"
        picture.write_bytes(demo_covers.cover(*demo_covers.SET[folder.name]))
        covers.set_user(SimpleNamespace(folder=folder, name=folder.name), "cover", picture)


def _off_the_desktop() -> None:
    """Every window of this process (dialogs too) lands far left of the screens,
    is transparent, and is never activated. Tk centres a dialog on the screen,
    so the place it asks for is moved, not trusted. Once per process: a second
    call would free the hook Windows still calls for the first."""
    if hasattr(_off_the_desktop, "hook"):
        return
    import tkinter as tk
    geometry, state, focus, create = tk.Wm.wm_geometry, tk.Wm.wm_state, tk.Misc.focus_set, tk.Toplevel.__init__

    def moved(self, new=None):
        spec = re.fullmatch(r"(\d+x\d+)?(?:\+(-?\d+)\+(-?\d+))?", str(new or ""))
        if new and spec and spec.group(2) and int(spec.group(2)) > OFF // 2:
            new = f"{spec.group(1) or ''}+{int(spec.group(2)) + OFF}+{spec.group(3)}"
        return geometry(self, new)

    def normal(self, new=None):
        return state(self, "normal" if new == "zoomed" else new)

    def toplevel(self, *a, **k):
        create(self, *a, **k)
        self.wm_attributes("-alpha", 0.0)
        geometry(self, f"+{OFF}+0")
    tk.Toplevel.__init__ = toplevel
    tk.Wm.wm_geometry = tk.Wm.geometry = moved
    tk.Wm.wm_state = tk.Wm.state = normal
    tk.Misc.focus_force = lambda self: focus(self)
    # showing a window activates it, and a program the person has just started
    # is allowed the foreground: a hook on this thread refuses both, so what
    # they are typing into keeps the keyboard
    u, k = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
    proc = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
    u.SetWindowsHookExW.argtypes = [ctypes.c_int, proc, wintypes.HINSTANCE, wintypes.DWORD]
    u.SetWindowsHookExW.restype = wintypes.HHOOK
    u.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
    u.CallNextHookEx.restype = ctypes.c_ssize_t
    activate, set_focus = 5, 9

    def refuse(code, wparam, lparam):
        return 1 if code in (activate, set_focus) else u.CallNextHookEx(None, code, wparam, lparam)
    _off_the_desktop.hook = proc(refuse)            # kept: Windows calls it as long as the thread lives
    held = u.SetWindowsHookExW(5, _off_the_desktop.hook, None, k.GetCurrentThreadId())
    if not held:
        raise RuntimeError("the window could take the keyboard - nothing was shown")
    u.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
    atexit.register(u.UnhookWindowsHookEx, held)    # called after Python is gone, it ends the program with an error


def press_key(widget, name: str, state: int = 0) -> None:
    """Run what `widget` binds to a key. Tk drops a key event sent to a window
    without the focus, and this window never takes it."""
    parts = name.split("-")
    held = state | sum({"Shift": 1, "Control": 4, "Alt": 0x20000}.get(part, 0) for part in parts[:-1])
    values = {"K": parts[-1], "N": "0", "k": "0", "s": str(held), "W": str(widget), "T": "2", "A": "{}", "#": "1",
              "t": "0", "x": "0", "y": "0", "X": "0", "Y": "0", "D": "0", "E": "0"}
    for tag in widget.bindtags():
        script = next((found for found in (widget.tk.call("bind", tag, f"<{seq}>") for seq in (name, parts[-1], "Key"))
                       if found), "")
        script = re.sub(r"%(.)", lambda m: values.get(m[1], "??"), str(script))
        if script and int(widget.tk.call("catch", script)) == 3:       # the handler said "break"
            return


def example_pc() -> None:
    """A picture for the README shows this PC's card and Windows build otherwise."""
    from core import gpu, syscheck
    gpu.detect = lambda: ("NVIDIA GeForce RTX 5070", 120)
    gpu.driver_version = lambda: "616.56"
    gpu.list_adapters = lambda: []
    say = syscheck._say
    syscheck.scheduling = lambda: say("scheduling", syscheck.OK, "on")
    syscheck.windows = lambda: say("windows", syscheck.OK, "ok", name="Windows 11", build=26200)
    syscheck.runtime = lambda: say("runtime", syscheck.OK, "ok")
    syscheck.folder_guard = lambda: say("guard", syscheck.OK, "off")
    syscheck.space = lambda roots=(): say("space", syscheck.OK, "ok")
    syscheck.overlays = lambda: say("overlays", syscheck.NOTE, "found", names="RivaTuner Statistics Server")


class Window:
    """The real window, off the desktop, transparent and never activated.

    LOCALAPPDATA must already name a disposable profile: everything the window
    remembers goes there. Without real=True the library is `made` and no store
    on this PC is read.
    """

    def __init__(self, size: str = "1280x800", scale: float = 0, made: list | None = None, real: bool = False):
        import tkinter as tk
        from core import games, prefs
        from core.ui import app as appmod
        from core.ui import shell as shellmod
        from core.ui import theme, win
        if not real:
            prefs.set_("manual_folders", [str(p) for p in made or []])
            prefs.set_("online_art", False)
            games.scan_all = lambda progress=None: []
            games.quick_scan = lambda known, progress=None: (list(known), [])
        # started as administrator the window may take a leftover registration
        # off this PC; a picture of it must not
        appmod._machine_cleanup = lambda: False
        # the window opens maximised when nothing was remembered, and that maps
        # it on the desktop even while it is withdrawn
        self.restore, shellmod._restore = shellmod._restore, lambda *_a: False
        win.dpi_aware()
        _off_the_desktop()
        self.root = root = tk.Tk()
        root.withdraw()
        win.apply_scale(root)
        if scale:
            theme.set_scale(96 * scale)
            root.tk.call("tk", "scaling", scale * 96 / 72)
        self.app = appmod.App(root)
        u = ctypes.WinDLL("user32")
        hwnd = int(root.wm_frame(), 16)
        u.SetWindowLongW(hwnd, -20, u.GetWindowLongW(hwnd, -20) | 0x08000000 | 0x80)   # no activate, no taskbar
        self.place(size)
        root.update_idletasks()
        x, w = int(root.geometry().split("+", 1)[1].split("+")[0]), int(size.lower().split("x")[0])
        if root.state() != "withdrawn" or x + w > root.winfo_vrootx() - 100:
            raise RuntimeError("the window is not off the desktop - nothing was shown")
        # a layered window keeps its own surface, so it is painted off the
        # desktop too; at alpha 0 nothing could show even on it
        root.attributes("-alpha", 0.0)
        root.state("normal")             # maps it without activating; deiconify would take the focus
        root.update()
        self.spin(1.0)

    def place(self, size: str) -> None:
        w, h = (int(x) for x in size.lower().split("x"))
        self.root.geometry(f"{w}x{h}+{OFF}+0")

    def spin(self, seconds: float) -> None:
        end = time.perf_counter() + seconds
        while True:
            self.root.update()
            if time.perf_counter() >= end:
                return
            time.sleep(0.01)

    def until(self, done, seconds: float = 6.0) -> bool:
        end = time.perf_counter() + seconds
        while not done():
            if time.perf_counter() >= end:
                return False
            self.spin(0.05)
        return True

    def scan(self) -> None:
        self.app.scan()
        self.until(lambda: not (self.app.busy or self.app.scanning) and getattr(self.app, "all_games", None), 90)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("pages", nargs="+")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--profile", type=Path, required=True, help="becomes LOCALAPPDATA for this run")
    ap.add_argument("--size", default="1280x800")
    ap.add_argument("--scale", type=float, default=0, help="force a UI scale, e.g. 1.5")
    ap.add_argument("--real", action="store_true", help="read the real game library (read only)")
    ap.add_argument("--online", action="store_true", help="let covers and version lookups use the network")
    ap.add_argument("--lang", default="en", help="the window's language, e.g. ru")
    ap.add_argument("--covers", action="store_true", help="draw a cover for each made-up game")
    ap.add_argument("--app", type=Path, default=HERE.parent, help="app folder to render")
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    a.profile.mkdir(parents=True, exist_ok=True)
    os.environ["LOCALAPPDATA"] = str(a.profile.resolve())
    os.environ["DLSS5_LANG"] = a.lang
    if not a.online:
        os.environ["DLSS5_AIO_OFFLINE"] = "1"
    sys.path.insert(0, str(a.app.resolve()))
    from core import library, log
    log.start("shots")
    made = None if a.real else fixtures(a.profile / "games")
    if not a.real:
        example_pc()
    if a.covers and made:
        draw_covers(made, a.profile)
    try:
        window = Window(a.size, a.scale, made, a.real)
    except RuntimeError as e:
        print(e)
        return 1
    shown, spin = window.app, window.spin
    if not library.FILE.is_file() or not a.real:
        window.scan()
    else:
        window.until(lambda: not (shown.busy or shown.scanning) and getattr(shown, "all_games", None), 90)
    spin(1.5)
    report = []
    for spec in a.pages:
        page, *opts = spec.split("+")
        o = dict(x.split("=", 1) if "=" in x else (x, "1") for x in opts)
        if "size" in o:
            window.place(o["size"])
            spin(0.5)
        if page.startswith("game:"):
            want = page[5:].lower()
            g = next((x for x in shown.all_games if want in x.name.lower()), None)
            if g is None:
                print(f"no game matches {want!r}: {[x.name for x in shown.all_games][:60]}")
                continue
            shown.open_game(g)
        else:
            shown.shell.show(page)
        if "pick" in o:
            shown.picked = {str(card["g"].folder) for card in shown.shell.page.cards[:int(o["pick"])]}
            shown.refresh("library")
        spin(float(o.get("wait", "1.5")))
        if "call" in o:
            target, (name, *given) = shown, o["call"].split(":")
            for part in name.split("."):
                target = getattr(target, part)
            target(*given)
            spin(1.0)
        if "settings" in o:
            shown.game_page.toggle_settings()
            spin(1.0)
        if "scroll" in o:
            shown.shell.scroll_to(int(o["scroll"]))
            spin(0.4)
        name = "".join(c if c.isalnum() else "-" for c in spec).strip("-").lower()[:70]
        target = a.out / f"{name}.png"
        size = grab(int(window.root.wm_frame(), 16), target)
        report.append({"page": spec, "file": str(target), "size": size})
        for n, top in enumerate(w for w in window.root.winfo_children() if w.winfo_class() == "Toplevel"):
            extra = a.out / f"{name}-dialog{n or ''}.png"
            report.append({"page": spec, "file": str(extra), "size": grab(int(top.wm_frame(), 16), extra)})
            top.destroy()
    print(json.dumps(report, indent=1))
    window.root.destroy()
    return 0


if __name__ == "__main__":
    sys.exit(main())
