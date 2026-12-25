r"""NVIDIA driver settings for one game: DLSS models and modes, frame
generation, Smooth Motion, latency, frame cap, power, filtering.

The driver keeps a profile per program - what NVIDIA Control Panel, the
NVIDIA App and Profile Inspector all edit. NVAPI's DRS calls read and write
it, so nothing here goes near the game folder: no DLL is replaced and a game
update cannot undo it.

Ids and values come from NVIDIA's own header (github.com/NVIDIA/nvapi,
NvApiDriverSettings.h). The few that header leaves out - Smooth Motion, the
low-latency switch, Resizable BAR - are the ones Profile Inspector lists;
they carry `listed=False`. NVIDIA's public calls answer "not found" for
those, so the wider pair of calls Profile Inspector uses reads and writes
them. Settings the driver keeps for administrators are not offered.

What a write does:
  - finds the profile the driver would use for this exact exe. When there is
    none, makes one holding only this exe;
  - records the value that was there (or that there was none) before writing;
  - reads every setting back from a fresh session and calls it done only when
    the driver returns the value that was written.

What an undo does: puts that value back, or removes the setting so NVIDIA's
own default applies again, and only while the setting still holds what this
tool wrote. A profile this tool made goes too once nothing of anyone else's
is in it.
"""
from __future__ import annotations

import functools
import os
import threading
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path

from . import ledger

KIND = "driver"
PROFILE = "@profile"        # the ledger entry for a profile this tool made

# The one lock: a DRS session is a whole copy of the driver's database, and
# two of them saved in turn would lose the first one's change.
_lock = threading.RLock()


# --------------------------------------------------------------- the options

@dataclass(frozen=True)
class Choice:
    key: str
    label: str
    ids: dict = field(default_factory=dict)     # {setting id: value}
    sm: int = 0             # oldest card series that has it (0 = any)
    driver: str = ""        # oldest driver that has it


@dataclass(frozen=True)
class Option:
    key: str
    group: str
    title: str
    help: str
    ids: tuple              # every setting id the option owns
    choices: tuple = ()
    number: tuple = ()      # (lowest, highest) when it takes a number
    fixed: dict = field(default_factory=dict)   # set along with the number
    unit: str = ""
    sm: int = 0
    driver: str = ""
    apis: tuple = ()        # graphics APIs it does anything for, () = all
    listed: bool = True     # in NVIDIA's public header


DEFAULT = "default"         # "leave it to the game and the driver"
LATEST = 0x00FFFFFF

SR_DLL, SR_PRESET, SR_MODE, SR_RATIO = 0x10E41E01, 0x10E41DF3, 0x10AFB768, 0x10E41DF5
RR_DLL, RR_PRESET, RR_MODE, RR_RATIO = 0x10E41E02, 0x10E41DF7, 0x10BD9423, 0x10C7D4A2
FG_DLL, FG_PRESET, FG_MODE, FG_COUNT = 0x10E41E03, 0x10E41DF1, 0x10308298, 0x104D6667
FG_MAX, FG_TARGET = 0x10562D0F, 0x10CF4125
NR_DLL, NR_SL, NR_PRESET = 0x10E41E04, 0x10E41E05, 0x10E41DF8
SMOOTH = 0xB0D384C0
ULL, ULL_STATE, PRERENDER = 0x10835000, 0x0005F543, 0x007BA09E
FPS_CAP, FPS_BACKGROUND = 0x10835002, 0x10835005
VSYNC, POWER = 0x00A879CF, 0x1057EB71
ANISO_MODE, ANISO_LEVEL, FILTERING = 0x10D2BB16, 0x101E61A9, 0x00CE2691
REBAR, GL_PRESENT = 0x000BFA21, 0x20D690F8

_RENDER = (("dlaa", "DLAA (native resolution)", 4), ("quality", "Quality", 2),
           ("balanced", "Balanced", 1), ("performance", "Performance", 0),
           ("ultra", "Ultra Performance", 5))


def _render(mode_id: int) -> tuple:
    return tuple(Choice(k, label, {mode_id: v}) for k, label, v in _RENDER)


OPTIONS: tuple[Option, ...] = (
    # ---- DLSS models
    Option("sr_preset", "DLSS models", "Upscaling model",
           "The model DLSS Super Resolution uses. The game's own DLSS file has "
           "to contain it: K needs DLSS 310 or newer, L and M need 310.5.",
           (SR_PRESET,), (
               Choice("latest", "NVIDIA's pick for each mode", {SR_PRESET: LATEST}),
               Choice("k", "K - best quality at DLAA to Balanced", {SR_PRESET: 11}),
               Choice("m", "M - made for Performance", {SR_PRESET: 13}),
               Choice("l", "L - sharpest, made for Ultra Performance", {SR_PRESET: 12}),
               Choice("j", "J - less ghosting, more flicker", {SR_PRESET: 10}),
           ), sm=75),
    Option("sr_mode", "DLSS models", "Upscaling mode",
           "Overrides the quality mode picked in the game's menu. Not every "
           "game obeys it.",
           (SR_MODE, SR_RATIO), _render(SR_MODE), sm=75),
    Option("sr_dll", "DLSS models", "Newest DLSS from the driver",
           "Loads the newest upscaling file NVIDIA has sent to the driver in "
           "place of the game's own. No file in the game folder changes.",
           (SR_DLL,), (Choice("on", "On", {SR_DLL: 1}),), sm=75),
    Option("rr_preset", "DLSS models", "Ray Reconstruction model",
           "The denoiser model, for games with Ray Reconstruction. F is the "
           "newest and needs DLSS 310.9.",
           (RR_PRESET,), (
               Choice("latest", "NVIDIA's pick", {RR_PRESET: LATEST}),
               Choice("f", "F - newest", {RR_PRESET: 6}),
               Choice("e", "E", {RR_PRESET: 5}),
               Choice("d", "D - first transformer model", {RR_PRESET: 4}),
           ), sm=75),
    Option("rr_mode", "DLSS models", "Ray Reconstruction mode",
           "Overrides the quality mode while Ray Reconstruction is on.",
           (RR_MODE, RR_RATIO), _render(RR_MODE), sm=75),
    Option("rr_dll", "DLSS models", "Newest Ray Reconstruction from the driver",
           "Loads the newest file NVIDIA has sent to the driver in place of "
           "the game's own.",
           (RR_DLL,), (Choice("on", "On", {RR_DLL: 1}),), sm=75),
    # ---- neural rendering
    Option("nr_preset", "Neural rendering", "Neural rendering model",
           "For games with DLSS 5 built in. The add-ons this tool installs "
           "pick their own model.",
           (NR_PRESET,), (
               Choice("latest", "NVIDIA's pick", {NR_PRESET: LATEST}),
               Choice("a", "A", {NR_PRESET: 1}), Choice("b", "B", {NR_PRESET: 2}),
               Choice("c", "C", {NR_PRESET: 3}), Choice("d", "D", {NR_PRESET: 4}),
           ), sm=75, driver="610.47"),
    Option("nr_dll", "Neural rendering", "Newest neural rendering from the driver",
           "Loads the newest DLSS 5 file and its Streamline plugin from the "
           "driver, in games with DLSS 5 built in.",
           (NR_DLL, NR_SL), (Choice("on", "On", {NR_DLL: 1, NR_SL: 1}),),
           sm=75, driver="610.47"),
    # ---- frame generation
    Option("fg_mode", "Frame generation", "Frames per rendered frame",
           "Overrides the frame generation setting in games that have DLSS "
           "Frame Generation. It has to be on in the game's menu.",
           (FG_MODE, FG_COUNT, FG_MAX, FG_TARGET), (
               Choice("x2", "2x", {FG_MODE: 2, FG_COUNT: 1}, sm=89),
               Choice("x3", "3x", {FG_MODE: 2, FG_COUNT: 2}, sm=120),
               Choice("x4", "4x", {FG_MODE: 2, FG_COUNT: 3}, sm=120),
               Choice("x5", "5x", {FG_MODE: 2, FG_COUNT: 4}, sm=120, driver="595.97"),
               Choice("x6", "6x", {FG_MODE: 2, FG_COUNT: 5}, sm=120, driver="595.97"),
               Choice("dynamic", "Dynamic, up to your refresh rate",
                      {FG_MODE: 4, FG_MAX: 5, FG_TARGET: 0x01000000},
                      sm=120, driver="595.97"),
           ), sm=89),
    Option("fg_preset", "Frame generation", "Frame generation model",
           "B keeps menus and minimaps cleaner. C is lighter and a little "
           "less exact.",
           (FG_PRESET,), (
               Choice("latest", "NVIDIA's pick", {FG_PRESET: 0x00FFFFFE}),
               Choice("b", "B - cleaner interface", {FG_PRESET: 2}),
               Choice("c", "C - faster", {FG_PRESET: 3}),
               Choice("a", "A - older model", {FG_PRESET: 1}),
           ), sm=89),
    Option("fg_dll", "Frame generation", "Newest frame generation from the driver",
           "Loads the newest file NVIDIA has sent to the driver in place of "
           "the game's own.",
           (FG_DLL,), (Choice("on", "On", {FG_DLL: 1}),), sm=89),
    Option("smooth_motion", "Frame generation", "Smooth Motion",
           "The driver adds a frame between every two, in any DirectX 11, "
           "DirectX 12 or Vulkan game. Leave it off where the game has its "
           "own frame generation.",
           (SMOOTH,), (Choice("on", "On", {SMOOTH: 1}),),
           sm=89, driver="571.86", apis=("dx11", "dx12", "vulkan"), listed=False),
    # ---- latency and pacing
    Option("latency", "Frame rate and latency", "Low latency mode",
           "Keeps the queue of waiting frames short. Games with Reflex do "
           "this themselves, and better.",
           (ULL, ULL_STATE, PRERENDER), (
               Choice("on", "On", {ULL: 0, ULL_STATE: 1, PRERENDER: 1}),
               Choice("ultra", "Ultra", {ULL: 1, ULL_STATE: 2, PRERENDER: 1}),
           ), apis=("dx9", "dx10", "dx11"), listed=False),
    Option("fps_cap", "Frame rate and latency", "Frame cap",
           "The driver's own limiter. Three to five below the monitor's "
           "refresh rate keeps G-SYNC working.",
           (FPS_CAP,), number=(20, 1000), unit="fps"),
    Option("fps_background", "Frame rate and latency", "Frame cap in the background",
           "The limit while another window is in front. Saves power and heat.",
           (FPS_BACKGROUND,), number=(5, 1000), unit="fps", listed=False),
    Option("vsync", "Frame rate and latency", "Vertical sync",
           "Overrides the game's own switch.",
           (VSYNC,), (
               Choice("off", "Off", {VSYNC: 0x08416747}),
               Choice("on", "On", {VSYNC: 0x47814940}),
               Choice("fast", "Fast", {VSYNC: 0x18888888}),
           )),
    Option("power", "Frame rate and latency", "Power mode",
           "Maximum performance holds the clocks up. It helps games that "
           "stutter at low load and uses more power.",
           (POWER,), (
               Choice("max", "Maximum performance", {POWER: 1}),
               Choice("adaptive", "Adaptive", {POWER: 0}),
               Choice("normal", "Normal", {POWER: 5}),
           )),
    # ---- image and memory
    Option("aniso", "Picture and memory", "Anisotropic filtering",
           "Sharper ground and walls at an angle. DirectX 12 and Vulkan games "
           "ignore it.",
           (ANISO_MODE, ANISO_LEVEL), tuple(
               Choice(f"x{n}", f"{n}x", {ANISO_MODE: 1, ANISO_LEVEL: n})
               for n in (16, 8, 4, 2)),
           apis=("dx9", "dx10", "dx11", "opengl")),
    Option("filtering", "Picture and memory", "Texture filtering",
           "High quality turns the driver's filtering shortcuts off.",
           (FILTERING,), (
               Choice("high", "High quality", {FILTERING: 0xFFFFFFF6}),
               Choice("quality", "Quality", {FILTERING: 0}),
               Choice("performance", "Performance", {FILTERING: 10}),
           ), apis=("dx9", "dx10", "dx11", "opengl")),
    Option("rebar", "Picture and memory", "Resizable BAR",
           "Lets the processor reach all of the card's memory. Faster in some "
           "games, slower in others: compare before keeping it.",
           (REBAR,), (
               Choice("on", "On", {REBAR: 2}),
               Choice("auto", "NVIDIA decides", {REBAR: 1}),
               Choice("off", "Off", {REBAR: 0}),
           ), sm=86, driver="616.56", apis=("dx12", "vulkan"), listed=False),
    Option("gl_present", "Picture and memory", "Vulkan and OpenGL window",
           "Shows the game through a DirectX window, which G-SYNC, HDR and "
           "overlays handle better.",
           (GL_PRESENT,), (
               Choice("dxgi", "Through DirectX", {GL_PRESENT: 1}),
               Choice("native", "Native", {GL_PRESENT: 0}),
           ), apis=("vulkan", "opengl")),
)

BY_KEY = {o.key: o for o in OPTIONS}


def why_not(item, sm: int | None, driver: str | None) -> str:
    """Why this PC cannot use an option or a choice, or ""."""
    from . import gpu
    if item.sm and sm is not None and sm < item.sm:
        return {75: "Needs an RTX card", 86: "Needs an RTX 30 card or newer",
                89: "Needs an RTX 40 card or newer",
                120: "Needs an RTX 50 card"}.get(item.sm, "Needs a newer card")
    if item.driver and gpu.driver_at_least(item.driver, driver) is False:
        return f"Needs driver {item.driver} or newer"
    return ""


def for_api(option: Option, api: str | None) -> bool:
    """False when the option does nothing for a game on this graphics API."""
    a = (api or "").lower().replace("d3d", "dx").replace("directx ", "dx")
    return not option.apis or not a or a in option.apis


# --------------------------------------------------------------- the driver

class DriverError(OSError):
    """The driver refused. `status` is NVAPI's code, 0 when there is none."""

    def __init__(self, text: str, status: int = 0):
        super().__init__(text)
        self.status = status


class NeedsAdmin(DriverError):
    pass


@dataclass
class Value:
    now: int
    mine: bool              # set in this program's profile by a person or tool
    nvidia: bool            # NVIDIA ships this value in the profile
    shared: bool = False    # comes from the settings for every program


@dataclass
class Profile:
    name: str
    predefined: bool        # shipped by NVIDIA
    apps: int               # programs sharing it
    settings: int
    handle: object = None
    app: str = ""           # how the profile names this program


_WHAT = {-2: "the NVIDIA driver is not installed", -6: "no NVIDIA card was found",
         -9: "this driver uses another data layout",
         -137: "Windows asks for administrator rights",
         -175: "access was denied",
         -160: "this driver does not know the setting",
         -164: "a profile with that name already exists",
         -167: "another profile already holds this program"}

_FN = {"init": 0x0150E828, "create_session": 0x0694D52E, "destroy_session": 0xDAD9CFF8,
       "load": 0x375DBD6B, "save": 0xFCBC7E14, "save_file": 0x2BE25DF8,
       "create_profile": 0xCC176068, "delete_profile": 0x17093206,
       "profile_info": 0x61CD6FD6, "create_app": 0x4347A9DE,
       "find_app": 0xEEE566B2, "set": 0x8A2CF5F5, "get": 0xEA99498D,
       "delete": 0xD20D29DF}
# The public forms, for a driver without the wider ones. The extra arguments
# they are then called with are ignored by the x64 calling convention.
_PUBLIC = {"set": 0x577DD202, "get": 0x73BF8338, "delete": 0xE4A26362}


def _wide(text: str):
    """The driver's text of 2048 UTF-16 units; an emoji in a folder name is two."""
    import ctypes
    held = ctypes.create_unicode_buffer(2048)
    held.value = text.encode("utf-16-le", "surrogatepass")[:2 * 2047].decode("utf-16-le", "ignore")
    return held


@functools.lru_cache(maxsize=1)
def _structs():
    """The three structures, laid out as nvapi.h has them (pack 4)."""
    import ctypes as c
    Text = c.c_wchar * 2048

    class Data(c.Union):
        _pack_ = 4
        _layout_ = "ms"
        _fields_ = [("u32", c.c_uint32), ("raw", c.c_ubyte * 4100)]

    class Setting(c.Structure):
        _pack_ = 4
        _layout_ = "ms"
        _fields_ = [("version", c.c_uint32), ("name", Text), ("id", c.c_uint32),
                    ("type", c.c_uint32), ("location", c.c_uint32),
                    ("is_predefined", c.c_uint32), ("has_predefined", c.c_uint32),
                    ("predefined", Data), ("current", Data)]

    class App(c.Structure):
        _pack_ = 4
        _layout_ = "ms"
        _fields_ = [("version", c.c_uint32), ("predefined", c.c_uint32),
                    ("name", Text), ("friendly", Text), ("launcher", Text),
                    ("in_folder", Text), ("flags", c.c_uint32), ("command", Text)]

    class Info(c.Structure):
        _pack_ = 4
        _layout_ = "ms"
        _fields_ = [("version", c.c_uint32), ("name", Text), ("gpus", c.c_uint32),
                    ("predefined", c.c_uint32), ("apps", c.c_uint32),
                    ("settings", c.c_uint32)]
    return Setting, App, Info


class _NvApi:
    """nvapi64.dll. One instance per process, made on first use."""

    def __init__(self):
        self._fn = None
        self._why = ""

    def _ready(self):
        if self._fn is not None:
            return self._fn
        if self._why:
            raise DriverError(self._why)
        import ctypes as c
        try:
            # System32 only: a DLL of that name beside the tool or the game
            # is not the driver.
            dll = c.CDLL("nvapi64.dll", winmode=0x800)
            query = dll.nvapi_QueryInterface
        except (OSError, AttributeError):
            self._why = _WHAT[-2]
            raise DriverError(self._why, -2) from None
        query.restype, query.argtypes = c.c_void_p, [c.c_uint32]
        ptr, u32 = c.c_void_p, c.c_uint32
        args = {"init": [], "create_session": [ptr], "destroy_session": [ptr],
                "load": [ptr], "save": [ptr], "save_file": [ptr, ptr],
                "create_profile": [ptr, ptr, ptr], "delete_profile": [ptr, ptr],
                "profile_info": [ptr, ptr, ptr], "create_app": [ptr, ptr, ptr],
                "find_app": [ptr, ptr, ptr, ptr],
                "set": [ptr, ptr, ptr, u32, u32],
                "get": [ptr, ptr, u32, ptr, ptr], "delete": [ptr, ptr, u32]}
        fn = {}
        for name, number in _FN.items():
            address = query(number) or query(_PUBLIC.get(name, number))
            if not address:
                self._why = "this driver has no profile interface"
                raise DriverError(self._why, -3)
            fn[name] = c.CFUNCTYPE(c.c_int32, *args[name])(address)
        status = fn["init"]()
        if status:
            self._why = _WHAT.get(status, f"NVAPI did not start ({status})")
            raise DriverError(self._why, status)
        self._keep = dll
        self._fn = fn
        return fn

    def open(self) -> "_Session":
        return _Session(self._ready())


class _Session:
    """One loaded copy of the driver's settings. Changes reach the driver
    only through save()."""

    def __init__(self, fn):
        import ctypes as c
        self._c, self._fn = c, fn
        self._Setting, self._App, self._Info = _structs()
        self._h = c.c_void_p()
        self._call("create_session", c.byref(self._h))
        try:
            self._call("load", self._h)
        except DriverError:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()

    def close(self) -> None:
        if self._h:
            self._fn["destroy_session"](self._h)
            self._h = self._c.c_void_p()

    def _call(self, name, *args, quiet=()) -> int:
        status = self._fn[name](*args)
        if status and status not in quiet:
            kind = NeedsAdmin if status in (-137, -175) else DriverError
            raise kind(_WHAT.get(status, f"the driver answered {status} to {name}"), status)
        return status

    def _version(self, struct, number: int) -> int:
        return self._c.sizeof(struct) | number << 16

    def find(self, exe) -> Profile | None:
        """The profile the driver uses for this exact program, or None."""
        c = self._c
        app = self._App()
        app.version = self._version(self._App, 4)
        profile = c.c_void_p()
        name = _wide(str(exe).replace("\\", "/"))
        if self._call("find_app", self._h, name, c.byref(profile), c.byref(app),
                      quiet=(-166, -163)):
            return None
        info = self._Info()
        info.version = self._version(self._Info, 1)
        self._call("profile_info", self._h, profile, c.byref(info))
        return Profile(info.name, bool(info.predefined), int(info.apps),
                       int(info.settings), profile, app.name)

    def get(self, profile: Profile, setting: int) -> Value | None:
        """What the setting is for this profile, inherited values included.
        None when the driver has no value for it anywhere."""
        s = self._Setting()
        s.version = self._version(self._Setting, 1)
        if self._call("get", self._h, profile.handle, setting, self._c.byref(s),
                      self._c.byref(self._c.c_uint32()), quiet=(-160,)):
            return None
        if s.type != 0:                         # not a DWORD: not one of ours
            return None
        here = s.location == 0
        return Value(int(s.current.u32), here and not s.is_predefined,
                     here and bool(s.is_predefined),
                     s.location == 1 and not s.is_predefined)

    def set(self, profile: Profile, setting: int, value: int) -> None:
        s = self._Setting()
        s.version = self._version(self._Setting, 1)
        s.id, s.type, s.location = setting, 0, 0
        s.current.u32 = value & 0xFFFFFFFF
        self._call("set", self._h, profile.handle, self._c.byref(s), 0, 0)

    def delete(self, profile: Profile, setting: int) -> None:
        self._call("delete", self._h, profile.handle, setting, quiet=(-160,))

    def create(self, name: str, exe, friendly: str) -> Profile:
        c = self._c
        info = self._Info()
        info.version = self._version(self._Info, 1)
        info.name = name[:2047]
        handle = c.c_void_p()
        self._call("create_profile", self._h, c.byref(info), c.byref(handle))
        app = self._App()
        app.version = self._version(self._App, 4)
        # The full path, so another game's "game.exe" is left out of it.
        app.name = str(exe).replace("\\", "/")[:2047]
        app.friendly = friendly[:2047]
        self._call("create_app", self._h, handle, c.byref(app))
        return Profile(name, False, 1, 0, handle, app.name)

    def remove(self, profile: Profile) -> None:
        self._call("delete_profile", self._h, profile.handle)

    def save(self) -> None:
        self._call("save", self._h)

    def export(self, path) -> None:
        name = _wide(str(path))
        self._call("save_file", self._h, name)


backend = _NvApi()      # the tests put a fake here


def unavailable() -> str:
    """Why driver settings cannot be used on this PC, or ""."""
    if os.name != "nt":
        return "Driver settings need Windows."
    try:
        with _lock, backend.open():
            return ""
    except DriverError as e:
        return f"Driver settings are not available: {e}."


# ------------------------------------------------------------------ reading

@dataclass
class State:
    choice: str             # a Choice key, "custom", a number as text, or DEFAULT
    raw: dict               # {id: value} set for this program
    ours: bool = False      # this tool wrote what is there now
    nvidia: str = ""        # what NVIDIA's own profile picks, when it does
    everywhere: str = ""    # what the settings for every program pick


@dataclass
class Reading:
    profile: str = ""
    shared: int = 0         # other programs in the same profile
    states: dict = field(default_factory=dict)
    lost: list = field(default_factory=list)    # options a driver reset took


def _named(option: Option, raw: dict) -> str:
    """Which choice a set of raw values is."""
    if not raw:
        return DEFAULT
    if option.number:
        v = raw.get(option.ids[0])
        return DEFAULT if not v else str(v)
    for ch in option.choices:
        if raw == ch.ids:
            return ch.key
    return "custom"


def _read(session, exe) -> tuple[Profile | None, dict[int, Value]]:
    profile = session.find(exe)
    if profile is None:
        return None, {}
    out = {}
    for option in OPTIONS:
        for i in option.ids:
            v = session.get(profile, i)
            if v is not None:
                out[i] = v
    return profile, out


def read(exe) -> Reading:
    """Every option's state for this program."""
    with _lock, backend.open() as session:
        profile, values = _read(session, exe)
    try:
        held = ledger.held(KIND, exe)
    except OSError:
        held = {}
    out = Reading(profile.name if profile else "",
                  max(0, profile.apps - 1) if profile else 0)
    for option in OPTIONS:
        raw = {i: values[i].now for i in option.ids if i in values and values[i].mine}
        shipped = {i: values[i].now for i in option.ids if i in values and values[i].nvidia}
        mine = {i: held[_name(i)] for i in option.ids if _name(i) in held}
        wrote = {i: r.get("wrote") for i, r in mine.items()}
        nv = _named(option, shipped)
        every = _named(option, {i: values[i].now for i in option.ids
                                if i in values and values[i].shared})
        out.states[option.key] = State(
            _named(option, raw), raw,
            bool(wrote) and all(_held_now(values, i, mine[i]) == w for i, w in wrote.items()),
            "" if nv == DEFAULT else nv, "" if every in (DEFAULT, "custom") else every)
        if any(w != ledger.ABSENT and i not in raw and not _is(values, i, w) for i, w in wrote.items()):
            out.lost.append(option.key)
    return out


def label(option: Option, choice: str) -> str:
    if choice == DEFAULT:
        return "Game and driver decide"
    if option.number and choice.isdigit():
        return f"{choice} {option.unit}".strip()
    for ch in option.choices:
        if ch.key == choice:
            return ch.label
    return "Set elsewhere"


# ------------------------------------------------------------------ writing

@dataclass
class Report:
    done: list = field(default_factory=list)        # option keys now in force
    failed: dict = field(default_factory=dict)      # option key -> why
    profile: str = ""
    backup: str = ""


def _name(setting: int) -> str:
    return f"{setting:08x}"


def _wanted(option: Option, choice) -> dict[int, object]:
    """{id: value or ABSENT} that makes `choice` true, for every id the
    option owns. Raises ValueError for one it does not offer."""
    out: dict[int, object] = {i: ledger.ABSENT for i in option.ids}
    if choice in (None, "", DEFAULT):
        return out
    if option.number:
        try:
            n = int(choice)
        except (TypeError, ValueError):
            raise ValueError(f"{option.title} takes a number") from None
        low, high = option.number
        if not low <= n <= high:
            raise ValueError(f"{option.title} takes {low} to {high}")
        out[option.ids[0]] = n
        out.update(option.fixed)
        return out
    for ch in option.choices:
        if ch.key == choice:
            out.update(ch.ids)
            return out
    raise ValueError(f"{option.title} has no choice called {choice}")


def _backup(session) -> str:
    """The driver's whole settings file, saved once per driver version
    before this tool's first write. Profile Inspector can load it."""
    from . import gpu
    folder = ledger.path().parent / "driver-backup"
    target = folder / f"before-aio-{gpu.driver_version() or 'unknown'}.nvidiaProfiles"
    if target.is_file() and target.stat().st_size:
        return str(target)
    folder.mkdir(parents=True, exist_ok=True)
    session.export(target)
    if not target.is_file() or not target.stat().st_size:
        raise DriverError("the driver's settings could not be backed up")
    return str(target)


def _create(session, exe, game: str, items: dict) -> Profile:
    """A new profile holding only this program. Its name is recorded before
    the driver hears of it."""
    base = (game or Path(str(exe)).stem).strip() or "Game"
    for n in range(1, 21):
        name = f"{base} (DLSS 5 AIO)" if n == 1 else f"{base} (DLSS 5 AIO {n})"
        items[PROFILE] = {"was": ledger.ABSENT, "wrote": name}
        ledger.hold(KIND, exe, game, items)
        try:
            return session.create(name, exe, game or Path(str(exe)).stem)
        except DriverError as e:
            if e.status != -164:
                raise
    raise DriverError("no free profile name was found", -164)


def _own_settings(values: dict[int, Value]) -> dict[int, int]:
    return {i: v.now for i, v in values.items() if v.mine}


def _is(values: dict[int, Value], setting: int, want) -> bool:
    """Does the driver hold `want` for this program? NVIDIA's own value
    counts: writing the same number over it leaves it NVIDIA's."""
    v = values.get(setting)
    if want == ledger.ABSENT:
        return v is None or not v.mine
    return v is not None and (v.mine or v.nvidia) and v.now == want


def _held_now(values: dict[int, Value], setting: int, rec: dict | None):
    """What the driver holds for this program. A value of ours that is the
    one NVIDIA ships is reported as NVIDIA's, and is still ours."""
    v = values.get(setting)
    if v is not None and not v.mine and rec is not None:
        for wrote in (rec.get("wrote"), rec.get("over", ledger.ABSENT)):
            if wrote != ledger.ABSENT and _is(values, setting, wrote):
                return wrote
    return v.now if v is not None and v.mine else ledger.ABSENT


def _refused(exe, items: dict) -> None:
    """The driver took none of it: the records say what is there again."""
    ledger.confirm(KIND, exe, {n: r["over"] for n, r in items.items() if "over" in r})
    ledger.release(KIND, exe, [n for n, r in items.items() if "over" not in r and n != PROFILE])
    with suppress(DriverError):
        _drop_profile(exe)


def apply(exe, game: str, changes: dict) -> Report:
    """Set options for one program. `changes` maps an option key to a choice
    key, a number, or DEFAULT to give it back.

    Every value is recorded before it is written and read back from a new
    session afterwards; an option counts as done only when every one of its
    settings came back as written."""
    out = Report()
    want: dict[str, dict] = {}
    for key, choice in changes.items():
        option = BY_KEY.get(key)
        if option is None:
            out.failed[key] = "not an option of this tool"
            continue
        try:
            want[key] = _wanted(option, choice)
        except ValueError as e:
            out.failed[key] = str(e)
    if not want:
        return out
    with _lock:
        held = ledger.held(KIND, exe)       # Unreadable stops here, before any write
        items: dict[str, dict] = {}
        try:
            with backend.open() as session:
                profile, values = _read(session, exe)
                now = _own_settings(values)
                todo = {i: v for ids in want.values() for i, v in ids.items() if not _is(values, i, v)}
                if todo:
                    out.backup = _backup(session)
                    for i, v in todo.items():
                        rec = held.get(_name(i))
                        items[_name(i)] = ledger.replacing(_held_now(values, i, rec), v, rec)
                    if profile is None and any(v != ledger.ABSENT for v in todo.values()):
                        profile = _create(session, exe, game, items)
                    else:
                        ledger.hold(KIND, exe, game, items)
                    if profile is not None:
                        _write(session, profile, want, todo, now, out)
                    session.save()
        except DriverError:
            _refused(exe, items)
            raise
        out.profile, after = _verify(exe)
        for key, ids in want.items():
            if key in out.failed:
                continue
            if not all(_is(after, i, v) for i, v in ids.items()):
                out.failed[key] = "the driver did not keep the setting"
            else:
                out.done.append(key)
        # A setting that is back to what it was, or that never went in, is
        # no longer held.
        rest = ledger.held(KIND, exe)
        ledger.confirm(KIND, exe, {n: _held_now(after, int(n, 16), r) for n, r in rest.items() if n != PROFILE})
        back = [n for n, r in rest.items() if n != PROFILE
                and _is(after, int(n, 16), r.get("was"))]
        if back:
            ledger.release(KIND, exe, back)
        _drop_profile(exe)
    return out


def _write(session, profile, want: dict, todo: dict, now: dict, out: Report) -> None:
    """Put each option in, whole or not at all: one the driver refuses is
    taken back out and named, and the others still go in."""
    def put(i, v):
        if v == ledger.ABSENT:
            session.delete(profile, i)
        else:
            session.set(profile, i, v)

    for key, ids in want.items():
        done = []
        try:
            for i in ids:
                if i in todo:
                    put(i, todo[i])
                    done.append(i)
        except DriverError as e:
            for i in done:
                put(i, now.get(i, ledger.ABSENT))
            out.failed[key] = str(e)


def _verify(exe) -> tuple[str, dict[int, Value]]:
    """The profile's name and values as a session opened now sees them."""
    with backend.open() as session:
        profile, values = _read(session, exe)
        return (profile.name if profile else ""), values


def _drop_profile(exe) -> None:
    """Remove the profile this tool made, once only this tool's empty shell
    is left of it."""
    held = ledger.held(KIND, exe)
    made = held.get(PROFILE)
    if made is None or len(held) > 1:
        return
    with backend.open() as session:
        profile = session.find(exe)
        if profile is not None and profile.name == made.get("wrote"):
            if profile.predefined or profile.apps > 1 or profile.settings:
                pass            # someone added to it: theirs now
            else:
                session.remove(profile)
                session.save()
    ledger.release(KIND, exe, [PROFILE])


def restore(exe) -> tuple[int, int]:
    """Undo everything this tool set for one program.

    Returns (settings put back, settings left because they were changed
    since)."""
    with _lock:
        held = ledger.held(KIND, exe)
        items = {n: r for n, r in held.items() if n != PROFILE}
        back = kept = 0
        if items:
            with backend.open() as session:
                profile, values = _read(session, exe)
                now = _own_settings(values)
                tried = []
                for n, rec in items.items():
                    i = int(n, 16)
                    have = _held_now(values, i, rec)
                    was = rec.get("was", ledger.ABSENT)
                    if have == was or was == ledger.ABSENT and i not in now:
                        back += 1
                        continue
                    if profile is None or not ledger.ours(have, rec):
                        kept += 1
                        continue
                    if was == ledger.ABSENT:
                        session.delete(profile, i)
                    else:
                        session.set(profile, i, int(was))
                    back += 1
                    tried.append(n)
                if tried:
                    session.save()
            after = _verify(exe)[1]
            stuck = [n for n in tried if not _is(after, int(n, 16), items[n].get("was", ledger.ABSENT))]
            if stuck:
                raise DriverError(f"{len(stuck)} driver settings did not go back")
            ledger.release(KIND, exe, list(items))
        _drop_profile(exe)
        return back, kept


def reapply(exe, game: str = "") -> Report:
    """Write the held settings again, after a driver install reset them."""
    held = ledger.held(KIND, exe)
    changes = {}
    for option in OPTIONS:
        raw = {i: held[_name(i)].get("wrote") for i in option.ids if _name(i) in held}
        raw = {i: v for i, v in raw.items() if v != ledger.ABSENT}
        choice = _named(option, raw)
        if choice not in (DEFAULT, "custom"):
            changes[option.key] = choice
    return apply(exe, game, changes) if changes else Report()


def changed() -> list[dict]:
    """[{target, game, items}] for every program with settings from this tool."""
    return ledger.targets(KIND)
