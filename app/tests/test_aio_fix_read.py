"""Reading a game folder: which program is the game, and what it draws with."""
from __future__ import annotations

import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import engineinfo, foldertree, pe  # noqa: E402

MB = 1024 * 1024


def program(imports=None, delay=(), bits=64, tail=b"", size=0) -> bytes:
    """A PE file with an import table ({dll: functions}) and a delay-load one."""
    wide = bits == 64
    step, base = (8, 0x1000) if wide else (4, 0x1000)
    data = bytearray(4096)              # the tables; names and thunks follow them

    def put(raw: bytes) -> int:
        data.extend(raw + bytes(-len(raw) % 8))
        return base + len(data) - len(raw) - (-len(raw) % 8)

    for i, (dll, functions) in enumerate((imports or {}).items()):
        entries = [put(b"\0\0" + f.encode() + b"\0") for f in functions]
        thunks = put(b"".join(e.to_bytes(step, "little") for e in [*entries, 0]))
        struct.pack_into("<5I", data, i * 20, thunks, 0, 0, put(dll.encode() + b"\0"), thunks)
    for i, dll in enumerate(delay):
        struct.pack_into("<2I", data, 2048 + i * 32, 1, put(dll.encode() + b"\0"))
    dirs = bytearray(128)
    if imports:
        struct.pack_into("<2I", dirs, 8, base, 2048)
    if delay:
        struct.pack_into("<2I", dirs, 13 * 8, base + 2048, 2048)
    optional = struct.pack("<H", 0x20B if wide else 0x10B) + bytes((112 if wide else 96) - 6) + struct.pack("<I", 16)
    head = b"MZ" + bytes(0x3A) + struct.pack("<I", 0x40) + b"PE\0\0"
    head += struct.pack("<2H12x2H", 0x8664 if wide else 0x14C, 1, len(optional + dirs), 0) + optional + dirs
    head += struct.pack("<8s4I16x", b".all", len(data), base, len(data), 1024)
    out = head + bytes(1024 - len(head)) + data + tail
    return out + bytes(max(0, size - len(out)))


def unity_4_settings() -> bytes:
    """The head of a mainData from before the list."""
    return struct.pack(">4I", 40, 60, 9, 60) + bytes(4) + b"4.6.9f1\0" + bytes(32)


def unity_settings(apis, engine=b"6000.0.1f1") -> bytes:
    """globalgamemanagers with the build's list of graphics APIs."""
    body = b"level names" + bytes(9) + struct.pack(f"<{len(apis) + 1}i", len(apis), *apis)
    meta = engine + b"\0" + struct.pack("<i", 19) + b"\0" + struct.pack("<i", 1)
    meta += struct.pack("<ibh", 141, 0, -1) + bytes(16) + struct.pack("<i", 1)
    meta += bytes(-(48 + len(meta)) % 4) + struct.pack("<qqIi", 1, 0, len(body), 0)
    head = struct.pack(">4I", 0, 0, 22, 0) + bytes(4) + struct.pack(">IQQ", len(meta), 0, 48 + len(meta)) + bytes(8)
    return head + meta + body


class Folder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="aio_read_")
        self.addCleanup(tmp.cleanup)
        self.top = Path(tmp.name).resolve()

    def put(self, name: str, data: bytes = b"MZ") -> Path:
        path = self.top / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def exes(self, folder: str, **sizes) -> list[str]:
        """The ranking for a folder of these programs (size in MB)."""
        return [p.relative_to(self.top / folder).as_posix() for p in pe.find_game_exes(self.top / folder)]


class WhichProgram(Folder):
    def game(self, folder: str, programs: dict) -> list[str]:
        for name, mb in programs.items():
            self.put(f"{folder}/{name}", program(size=int(mb * MB)))
        return self.exes(folder)

    def test_a_patcher_is_not_the_game(self):
        got = self.game("Black Desert Online", {"BlackDesertPatcher32.exe": 4, "PERS.exe": 3.5,
                                                "BlackDesertLauncher.exe": 7, "bin64/BlackDesert64.exe": 2})
        self.assertEqual(got[0], "bin64/BlackDesert64.exe")
        self.assertNotIn("BlackDesertPatcher32.exe", got)

    def test_words_inside_a_name_do_not_make_a_tool(self):
        for name in ("Dispatcher.exe", "Warhammer.exe", "Hammerwatch.exe", "Vpkiller.exe"):
            self.assertTrue(pe.looks_like_game(Path(name)), name)
        for name in ("GamePatcher.exe", "Patcher64.exe", "hammer.exe", "studiomdl.exe", "vpk.exe", "CreationKit.exe",
                     "BsSndRpt64.exe", "busybox64.exe"):
            self.assertFalse(pe.looks_like_game(Path(name)), name)

    def test_the_editor_beside_the_game(self):
        got = self.game("Skyrim Special Edition", {"CreationKit.exe": 4, "SkyrimRuntimeSwapper.exe": 3,
                                                   "SkyrimSE.exe": 1, "skse64_loader.exe": 0.3})
        self.assertEqual(got[0], "SkyrimSE.exe")
        self.assertNotIn("CreationKit.exe", got)

    def test_a_name_beginning_like_the_folder_beats_size_but_not_with_a_long_tail(self):
        got = self.game("Skyrim Special Edition", {"Other.exe": 3, "SkyrimRuntimeSwapper.exe": 2, "SkyrimSE.exe": 1})
        self.assertEqual(got, ["SkyrimSE.exe", "Other.exe", "SkyrimRuntimeSwapper.exe"])

    def test_the_plain_build_is_the_game(self):
        got = self.game("Koikatsu", {"KoikatuVR.exe": 1.2, "CharaStudio.exe": 1.1, "Koikatu.exe": 1})
        self.assertEqual(got[0], "Koikatu.exe")
        self.assertIn("KoikatuVR.exe", got)
        self.assertEqual(self.game("Noita", {"noita_dev.exe": 1.1, "noita.exe": 1}), ["noita.exe", "noita_dev.exe"])
        got = self.game("The Old Republic", {"retail/swtor_RC2.exe": 1.2, "retail/swtor.exe": 1})
        self.assertEqual(got, ["retail/swtor.exe", "retail/swtor_RC2.exe"])
        self.assertEqual(self.game("Alone", {"AloneVR.exe": 1}), ["AloneVR.exe"])

    def test_a_program_folder_counts_only_with_the_games_name(self):
        got = self.game("Some Wars 2", {"Sw2-64.exe": 1, "bin64/Browser_Host.exe": 3})
        self.assertEqual(got[0], "Sw2-64.exe")
        got = self.game("Other Game", {"OtherGame.exe": 0.2, "bin64/OtherGame.exe": 3})
        self.assertEqual(got[0], "bin64/OtherGame.exe")

    def test_a_bootstrapper_starts_the_game(self):
        self.assertTrue(pe.launcher_like(Path("FortniteBootstrapper.exe")))
        self.assertFalse(pe.launcher_like(Path("Bootstrap Bill.exe")))

    def test_an_epic_game_deep_under_its_launcher(self):
        deep = "epic/Game/Palace Epic/Palace/Binaries/Win64/PalaceClient-Win64-Shipping.exe"
        self.assertEqual(self.game("PalaceLauncher", {"epic/Launcher.exe": 1, deep: 1})[0], deep)

    def test_a_dotnet_game_without_a_program(self):
        self.put("tMod/tMod.dll")
        self.put("tMod/tMod.runtimeconfig.json", b"{}")
        self.assertEqual(self.game("tMod", {"LaunchUtils/busybox64.exe": 1, "LaunchUtils/QuickEditDisable.exe": 1}), [])
        self.assertIn("start it once", pe.why_no_exe(self.top / "tMod"))
        with self.assertRaisesRegex(pe.PEError, "start it once"):
            pe.resolve_target(self.top / "tMod")
        host = self.put("tMod/dotnet/dotnet.exe", program())
        self.assertEqual(pe.find_game_exes(self.top / "tMod"), [host])
        self.put("tMod/Libraries/Native/Windows/FNA3D.dll", b"MZ d3d11.dll opengl32.dll")
        self.assertEqual(pe.detect_api(host)[0], "DX11")
        self.put("Tools/setup.exe", program())
        self.assertEqual(self.exes("Tools"), ["setup.exe"])
        self.assertEqual(pe.why_no_exe(self.top / "Tools"), "")


class TheSearch(Folder):
    def setUp(self):
        super().setUp()
        self.logs = patch.object(pe.log, "write").start()
        self.addCleanup(patch.stopall)
        for i in range(3):
            self.put(f"a_mods/m{i}/deep/tool{i}.exe")
        self.game = self.put("win/Game.exe")

    def test_what_is_near_the_top_is_seen_first(self):
        with patch.object(pe, "_WALK_DIRS", 3):
            self.assertEqual(pe._walk_exes(self.top), [self.game])
        self.assertIn("too big", self.logs.call_args.args[0])
        self.assertFalse(pe.cut_short(self.top), "a limit on the count ends at the same place again")

    def test_running_out_of_time_is_said_and_a_longer_look_takes_it_back(self):
        self.put("setup.exe")
        self.assertEqual([p.name for p in pe.find_game_exes(self.top, seconds=-1)], ["setup.exe"])
        self.assertTrue(pe.cut_short(str(self.top) + "/"))
        self.assertIn("out of time", self.logs.call_args.args[0])
        self.assertEqual(pe.find_game_exes(self.top, seconds=60)[0], self.game)
        self.assertFalse(pe.cut_short(self.top))

    def test_enough_programs_is_not_a_lack_of_time(self):
        for i in range(401):
            self.put(f"p{i}.exe", b"")
        self.assertEqual(len(pe._walk_exes(self.top)), 401)
        self.assertFalse(pe.cut_short(self.top))
        self.assertIn("enough", self.logs.call_args.args[0])

    def test_a_scan_reads_each_folder_once(self):
        with foldertree.shared():
            first = pe.find_game_exes(self.top)
            with patch.object(foldertree.os, "scandir", side_effect=AssertionError("read again")):
                self.assertEqual(pe._walk_exes(self.top)[0], first[0])


class NamesInAFile(Folder):
    def test_names_on_a_border_in_both_encodings_and_any_case(self):
        with patch.object(pe, "_CHUNK", 100):
            for name in pe._RUNTIME_API:
                for enc in ("ascii", "utf-16-le"):
                    for at in range(70, 101, 3):
                        path = self.put("x.bin", bytes(at) + name.upper().encode(enc) + bytes(90))
                        self.assertEqual(pe._names_in(path), {name}, (name, enc, at))

    def test_other_libraries_are_not_names(self):
        path = self.put("x.bin", b"d3d13.dll kernel32.dll d3d11.dl" + bytes(40) + b"d3d9.dllx")
        self.assertEqual(pe._names_in(path), {"d3d9.dll"})
        self.assertEqual(pe._names_in(self.put("empty.bin", b"")), set())
        self.assertEqual(pe._names_in(self.top / "none.bin"), set())

    def test_a_huge_file_is_left_alone(self):
        path = self.put("x.bin", b"d3d11.dll")
        with patch.object(pe, "_RUNTIME_SCAN_MAX", 4):
            self.assertEqual(pe._names_in(path), set())


class WhatItDrawsWith(Folder):
    def api(self, exe: Path) -> str:
        return pe.detect_api(exe)[0]

    def exe(self, name="Game.exe", **how) -> Path:
        return self.put(name, program(**how))

    # -- Unity

    def test_unity_says_it_itself(self):
        exe = self.exe(imports={"opengl32.dll": ["wglMakeCurrent"]})        # Unity 5 imports it
        self.put("D3D12/D3D12Core.dll")                                     # Unity 6 always ships it
        for apis, want in (([2, 18], "DX11"), ([18, 2], "DX12"), ([21, 2], "Vulkan"), ([17], "OpenGL")):
            self.put("Game_Data/globalgamemanagers", unity_settings(apis))
            self.assertEqual(self.api(exe), want)
        self.assertIn("Unity", pe.detect_api(exe)[1])
        self.assertEqual(pe._engine_default(exe)[0], "OpenGL")              # the diagnosis asks here

    def test_packed_unity_settings(self):
        exe = self.exe()
        self.put("D3D12/D3D12Core.dll")
        self.put("Game_Data/data.unity3d", b"UnityFS")
        self.assertEqual(self.api(exe), "DX11")
        self.put("Game_Data/Plugins/x86_64/nvngx_dlssg.dll")
        self.assertEqual(self.api(exe), "DX12")

    def test_unity_before_the_list_existed(self):
        exe = self.exe()
        self.put("Game_Data/mainData", unity_4_settings())
        self.assertEqual(self.api(exe), "DX9")
        self.put("Game_Data/mainData", unity_settings([0], b"5.0.4f1"))     # not a list, bytes that look like one
        self.assertEqual(self.api(exe), "DX11")

    def test_a_hidden_unity_version_is_not_an_old_one(self):
        exe = self.exe()
        self.put("Game_Data/globalgamemanagers", unity_settings([2], b"0.0.0"))
        self.assertEqual(self.api(exe), "DX11")

    def test_a_large_unity_file_is_not_read_whole(self):
        exe = self.exe()
        self.put("Game_Data/globalgamemanagers", unity_settings([18]) + bytes(5000))
        with patch.object(engineinfo, "MAX_UNITY", 1000):
            self.assertEqual(engineinfo.unity_apis(exe), ["DX12"])
        with patch.object(engineinfo, "MAX_UNITY", 50):
            self.assertEqual(engineinfo.unity_apis(exe), [])

    # -- Valve's engines

    def test_source_names_its_renderer_by_a_file(self):
        exe = self.exe(bits=32)
        self.put("bin/shaderapidx9.dll")
        self.put("bin/libGLESv2.dll", b"MZ" + b"d3d12.dll dxgi.dll" + bytes(MB))
        self.assertEqual(self.api(exe), "DX9")
        fall = self.exe("Fall/Fall2.exe")
        self.put("Fall/bin/x64_retail/materialsystem_dx11.dll")
        self.assertEqual(self.api(fall), "DX11")
        lock = self.exe("Lock/game/bin/win64/lock.exe")
        self.put("Lock/game/bin/win64/rendersystemvulkan.dll")
        self.assertEqual(self.api(lock), "Vulkan")
        self.put("Lock/game/bin/win64/rendersystemdx11.dll")
        self.assertEqual(self.api(lock), "DX11")

    # -- .NET

    def test_xna(self):
        self.put("d3dx9_41.dll", b"MZ d3d10.dll" + bytes(MB))
        self.put("Microsoft.Xna.Framework.Video.dll")
        self.assertEqual(self.api(self.exe(imports={"mscoree.dll": ["_CorExeMain"]}, bits=32)), "DX9")
        self.assertEqual(self.api(self.exe("Native.exe")), "Unknown")

    def test_fna_depends_on_its_library(self):
        exe = self.exe(imports={"mscoree.dll": ["_CorExeMain"]})
        self.put("FNA.dll")
        self.put("Microsoft.Xna.Framework.dll")
        self.put("FNA3D.dll", b"MZ d3d11.dll opengl32.dll" + bytes(MB))
        self.assertEqual(self.api(exe), "DX11")
        self.put("FNA3D.dll", b"MZ SDLGPU d3d11.dll opengl32.dll" + bytes(MB))
        self.assertEqual(self.api(exe), "Unknown")
        self.assertIsNone(pe._engine_default(exe), "the diagnosis would call it a renderer no route reaches")

    def test_monogame(self):
        exe = self.exe()
        self.put("MonoGame.Framework.dll")
        self.put("SDL2.dll", b"MZ dxgi.dll" + bytes(MB))
        self.assertEqual(self.api(exe), "OpenGL")
        self.put("SharpDX.Direct3D11.dll")
        self.assertEqual(self.api(exe), "DX11")

    # -- what is no evidence

    def test_libraries_that_can_draw_with_anything(self):
        exe = self.exe(tail=b"\0opengl32.dll\0")
        for name in ("SDL2.dll", "SDL3.dll", "glfw3.dll", "libGLESv2.dll", "libcef.dll", "libSkiaSharp.dll",
                     "Qt5Gui.dll", "Qt6Gui.dll", "d3dx9_43.dll", "d3dx10_43.dll", "d3dcompiler_46.dll",
                     "avutil-56.dll"):
            self.put(name, program(imports={"dxgi.dll": ["CreateDXGIFactory"]}, tail=b"d3d12.dll", size=MB))
        self.assertEqual(self.api(exe), "OpenGL")
        self.put("engine.dll", b"MZ d3d11.dll" + bytes(MB))
        self.assertEqual(self.api(exe), "DX11")

    def test_a_delay_load_is_a_record_and_a_name_is_not(self):
        exe = self.exe(delay=["d3d11.dll", "dxgi.dll"], tail=b"\0d3d12.dll\0D3D12CreateDevice\0")
        self.assertEqual(self.api(exe), "DX11")
        self.assertIn("delay-loads", pe.detect_api(exe)[1])
        self.assertEqual(self.api(self.exe(delay=["dxgi.dll"], tail=b"\0d3d12.dll\0")), "DX12")

    def test_a_web_game(self):
        exe = self.exe(tail=b"\0d3d12.dll\0vulkan-1.dll\0")
        self.put("resources/app.asar")
        self.assertEqual(self.api(exe), "DX11")
        self.assertIn("Chromium", pe.detect_api(exe)[1])

    # -- d3d9.dll

    def test_debug_markers_are_no_renderer(self):
        names = b"\0d3d11.dll\0D3D11CreateDevice\0d3d12.dll\0"
        marks = {"kernel32.dll": ["Sleep"], "d3d9.dll": ["D3DPERF_BeginEvent", "D3DPERF_EndEvent"]}
        self.assertEqual(self.api(self.exe(imports=marks, tail=names)), "DX11")
        self.assertEqual(self.api(self.exe(imports=marks, tail=names + b"D3D12CreateDevice\0")), "DX12")
        self.assertEqual(self.api(self.exe(imports=marks)), "DX9")
        for functions in (["Direct3DCreate9"], ["D3DPERF_BeginEvent", "Direct3DCreate9Ex"]):
            self.assertEqual(self.api(self.exe(imports={"d3d9.dll": functions}, tail=names)), "DX9")

    def test_imported_functions(self):
        for bits in (64, 32):
            exe = self.exe(imports={"a.dll": ["One"], "D3D9.dll": ["Two", "Three"]}, bits=bits)
            self.assertEqual(pe.pe_imports(exe), ["a.dll", "d3d9.dll"])
            self.assertEqual(pe._imported_functions(exe, "d3d9.dll"), {"Two", "Three"})
        for junk in (b"", b"MZ", b"MZ" + bytes(200), program()[:300]):
            self.assertEqual(pe._imported_functions(self.put("junk.exe", junk), "d3d9.dll"), set())

    def test_two_clients_in_one_folder(self):
        self.put("Engine.Render.Core2.PlatformPcDx12.dll", program(delay=["d3d12.dll"]))
        nine = {"d3d9.dll": ["Direct3DCreate9"]}
        self.assertEqual(self.api(self.exe("swtor.exe", imports=nine)), "DX9")
        self.assertEqual(self.api(self.exe("swtor_RC2.exe", imports=nine | {"RemoteRenderer_RC2.dll": ["f"]})), "DX12")

    # -- DLSS files

    def test_frame_generation_on_vulkan(self):
        exe = self.exe()
        self.put("nvngx_dlssg.dll")
        self.assertEqual(self.api(exe), "DX12")
        self.put("amd_fidelityfx_upscaler_vk.dll")
        self.assertEqual(self.api(exe), "Vulkan")
        other = self.put("ffx_fsr2_api_dx12_x64.dll")
        self.assertEqual(self.api(exe), "DX12")
        self.put("dlss5-autopilot.json", json.dumps({"files": [other.name]}).encode())
        self.assertEqual(self.api(exe), "Vulkan")       # that one an install of ours wrote
        self.put("D3D12/D3D12Core.dll")
        self.assertEqual(self.api(exe), "DX12")

    def test_the_vulkan_build_of_fsr_alone_says_nothing(self):
        exe = self.exe(imports={"d3d11.dll": ["D3D11CreateDevice"]})
        self.put("amd_fidelityfx_vk.dll")
        self.assertEqual(self.api(exe), "DX11")

    def test_unreal_plugins_wherever_the_studio_keeps_them(self):
        exe = self.exe("Game/Proj/Binaries/Win64/Proj-Win64-Shipping.exe", imports={"d3d11.dll": ["D3D11CreateDevice"]})
        (self.top / "Game/Engine").mkdir()
        self.assertEqual(self.api(exe), "DX11")
        for place in ("Engine/Plugins/Marketplace/DLSS", "Proj/Plugins/Own/Nv/Streamline"):
            dll = self.put(f"Game/{place}/Binaries/ThirdParty/Win64/nvngx_dlssg.dll")
            self.assertEqual(self.api(exe), "DX12", place)
            dll.unlink()
        self.put("Game/Proj/Content/nvngx_dlssg.dll")
        self.assertEqual(self.api(exe), "DX11")


if __name__ == "__main__":
    unittest.main()
