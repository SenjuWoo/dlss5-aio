"""The 3.0 install options and recovery buttons, on fixture folders: each is
written, taken back out, and never costs the person a file."""
import json
import os
from pathlib import Path
import stat
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_aio_m_install_bench import APP, Bench, Crash, RESHADE, installer, optiscaler, prefs, write
from core import dlss, openxr, ownfg, pe, probe, reshade_ini, vulkan, watch

OPT = installer.Options


class OptionTests(Bench):
    def ini(self, game, name="ReShade.ini"):
        return (Path(game.folder) / name).read_text(encoding="utf8").replace(" ", "")

    def record(self, game):
        return json.loads((Path(game.folder) / installer.MANIFEST).read_text(encoding="utf8"))

    def probe_files(self):
        folder = self.base / "addons"
        write(folder / probe.ADDON64, b"MZ probe 64")
        write(folder / probe.ADDON32, b"MZ probe 32")
        self.start(patch.object(installer, "PROBE_DIR", folder))

    # ------------------------------------------------------------ the probe

    def test_the_probe_goes_in_and_comes_out_with_the_box(self):
        self.probe_files()
        game = self.make_game()
        start = self.snap(game)
        installer.install(game, OPT(path=dlss.NATIVE, native_dlss=True))
        self.assertTrue((Path(game.folder) / probe.ADDON64).is_file())
        self.assertTrue(any("'DLSS 5 AIO' tab" in n for n in self.record(game)["notes"]))
        installer.install(game, OPT(path=dlss.NATIVE, native_dlss=True, probe=False))
        self.assertFalse((Path(game.folder) / probe.ADDON64).exists())
        self.assertNotIn(probe.ADDON64, self.record(game)["files"])
        installer.uninstall(game)
        self.same(start, self.snap(game))

    def test_an_edited_probe_file_is_kept_when_the_box_goes_off(self):
        self.probe_files()
        game = self.make_game()
        installer.install(game, OPT(path=dlss.NATIVE, native_dlss=True))
        write(Path(game.folder) / probe.ADDON64, b"MZ somebody else's")
        installer.install(game, OPT(path=dlss.NATIVE, native_dlss=True, probe=False))
        kept = list(Path(game.folder).glob(probe.ADDON64 + ".dlss5-aio-displaced*"))
        self.assertEqual([p.read_bytes() for p in kept], [b"MZ somebody else's"])

    def test_components_are_looked_for_where_this_repository_builds_them(self):
        with patch.object(installer, "PROBE_DIR", None), patch.object(installer, "HP_DIR", None):
            self.assertEqual(installer.hp_source(), APP / "shaders" / reshade_ini.HP_EFFECT)
            here = installer.probe_source(True)
            self.assertIn(here, (None, APP / "probe" / "bin" / probe.ADDON64))
            frozen = self.base / "meipass"
            write(frozen / "probe" / probe.ADDON32, b"MZ")
            write(frozen / "shaders" / reshade_ini.HP_EFFECT, b"fx")
            with patch.object(sys, "frozen", True, create=True), \
                    patch.object(sys, "_MEIPASS", str(frozen), create=True):
                self.assertEqual(installer.probe_source(False), frozen / "probe" / probe.ADDON32)
                self.assertEqual(installer.hp_source(), frozen / "shaders" / reshade_ini.HP_EFFECT)

    # ------------------------------------------- the add-ons' own switches

    def test_highlight_protect_off_again_takes_its_shader_out(self):
        game = self.make_game(files={"ReShadePreset.ini": b"Techniques=SMAA@SMAA.fx\r\n"})
        start = self.snap(game)
        shader = Path(game.folder) / installer.SHADERS / reshade_ini.HP_EFFECT
        installer.install(game, OPT(path=dlss.BRIDGE, native_dlss=True, highlight_protect=True))
        self.assertTrue(shader.is_file())
        self.assertIn(reshade_ini.HP_EFFECT, self.ini(game, "ReShadePreset.ini"))
        installer.install(game, OPT(path=dlss.BRIDGE, native_dlss=True))
        self.assertFalse(shader.exists())
        self.assertIn("SMAA@SMAA.fx", self.ini(game, "ReShadePreset.ini"))
        installer.uninstall(game)
        self.same(start, self.snap(game))

    def test_without_dlss_every_route_switches_its_own_pass_off_and_on(self):
        for route, api, name, off, on in (
                (dlss.NATIVE, "DX11", "ReShade.ini", "NeuralUplift=0", "NeuralUplift=1"),
                (dlss.RENODX, "DX11", "ReShade.ini", reshade_ini.SF_HOOK_KEY + "=0", ""),
                (dlss.UPLIFT, "DX11", "ReShade.ini", "StartEnabled=0", "StartEnabled=1"),
                (dlss.OPTI, "DX12", optiscaler.INI, "Enabled=false", "Enabled=true")):
            with self.subTest(route=route):
                game = self.make_game(route, api=api)
                start = self.snap(game)
                installer.install(game, OPT(path=route, native_dlss=True, nr_off=True))
                self.assertIn(off, self.ini(game, name))
                self.assertTrue(self.record(game)["nr_off"])
                installer.install(game, OPT(path=route, native_dlss=True))
                self.assertIn(on, self.ini(game, name))
                if not on:
                    self.assertNotIn(off, self.ini(game, name))
                installer.uninstall(game)
                self.same(start, self.snap(game))

    def test_crash_protection_switches_the_pass_off_after_a_crash_on_launch(self):
        game = self.make_game()
        opt = OPT(path=dlss.NATIVE, native_dlss=True, crash_guard=True)
        installer.install(game, opt)
        self.assertEqual(installer.crash_offer(game), {"offer": False, "text": ""})
        installer.remember_launch_crash(game.folder, time.time() + 1, "nvngx_dlssnr.dll", "c0000005")
        self.assertTrue(installer.crash_offer(game)["offer"])
        installer.install(game, OPT(path=dlss.NATIVE, native_dlss=True, crash_guard=True))
        self.assertTrue(self.record(game)["nr_off"])
        self.assertIn("NeuralUplift=0", self.ini(game))

    def test_a_second_optiscaler_is_moved_aside_and_put_back(self):
        double = b"MZ" + bytes(1 << 20) + "OptiScaler.dll".encode("utf-16-le")
        game = self.make_game(api="DX12", files={"version.dll": double, "nvngx.dll": b"an old leftover"})
        before = self.snap(game)
        installer.install(game, OPT(path=dlss.OPTI, native_dlss=True, opti_proxy="winmm.dll"))
        root = Path(game.folder)
        self.assertFalse((root / "version.dll").exists())
        self.assertFalse((root / "nvngx.dll").exists())
        self.assertTrue((root / "winmm.dll").is_file())
        installer.uninstall(game)
        self.same(before, self.snap(game))

    def test_the_look_of_renodx_sf(self):
        game = self.make_game()
        installer.install(game, OPT(path=dlss.RENODX, look={"LocalToneStrength": 40, "AutoMask": 1}))
        text = self.ini(game)
        self.assertIn("DirectNeuralRenderingLocalToneStrength=0.40", text)
        self.assertIn("DirectNeuralRenderingAutoMask=1", text)

    def test_hud_untouched_on_a_fork_that_can_and_a_warning_on_one_that_cannot(self):
        for build, applied in ((optiscaler.PRESR, True), ("", False)):
            with self.subTest(build=build):
                game = self.make_game("hud" + (build or "plain"), api="DX12")
                rep = installer.install(game, OPT(path=dlss.OPTI, native_dlss=True, opti_build=build,
                                                  hud_untouched=True))
                self.assertEqual("RunBeforeSR=true" in self.ini(game, optiscaler.INI), applied)
                self.assertEqual(any("HUD untouched" in w for w in rep.warnings), not applied)

    def test_the_frame_cap_comes_off_again(self):
        game = self.make_game(api="DX12")
        installer.install(game, OPT(path=dlss.OPTI, native_dlss=True, fps_cap=90))
        self.assertIn("FramerateLimit=90", self.ini(game, optiscaler.INI))
        installer.install(game, OPT(path=dlss.OPTI, native_dlss=True))
        self.assertNotIn("FramerateLimit=90", self.ini(game, optiscaler.INI))

    def test_optiscaler_s_picture_controls(self):
        game = self.make_game()
        start = self.snap(game)
        opt = lambda **tune: OPT(path=dlss.OPTI, native_dlss=True, tune=tune)
        installer.install(game, opt(sharpness=40, ratio=150, output=200, mip=-10, bogus=3))
        text = self.ini(game, optiscaler.INI)
        for line in ("Sharpness=0.40", "OverrideSharpness=true", "UpscaleRatioOverrideValue=1.50",
                     "UpscaleRatioOverrideEnabled=true", "Multiplier=2.00", "MipmapBiasOverride=-1.0"):
            self.assertIn(line, text)
        self.assertEqual(self.record(game)["tune"], {"sharpness": 40, "ratio": 150, "output": 200, "mip": -10})
        self.assertEqual(installer.options_from_manifest(Path(game.folder)).tune, self.record(game)["tune"])
        # taken back out: OptiScaler's own value, not the old number
        installer.install(game, opt(sharpness=40))
        text = self.ini(game, optiscaler.INI)
        self.assertIn("Sharpness=0.40", text)
        for line in ("UpscaleRatioOverrideValue=1.50", "Multiplier=2.00", "MipmapBiasOverride=-1.0"):
            self.assertNotIn(line, text)
        installer.uninstall(game)
        self.same(start, self.snap(game))
        # a record or a profile is a file anybody can edit
        self.assertEqual(optiscaler.tune_values({"sharpness": 900, "ratio": "2", "mip": True, "output": 150}),
                         {"output": 150})
        self.assertEqual(optiscaler.tune_values("no"), {})

    # ------------------------------------------------------ files of their own

    def test_the_person_s_own_files(self):
        mine = self.base / "mine"
        files = {"dlssnr": write(mine / "nvngx_dlssnr.dll", b"MZ my dlssnr"),
                 "reshade": write(mine / "ReShade64.dll", RESHADE + b"mine")}
        game = self.make_game(files={"nvngx_dlssnr.dll": b"MZ the game's"})
        with patch.object(installer, "_is_win64_dll", lambda p: (True, "")), \
                patch.object(pe, "exe_bitness", lambda p: 64):
            self.cycle(game, OPT(path=dlss.NATIVE, native_dlss=True,
                                 own_files={k: str(v) for k, v in files.items()}),
                       between=lambda g: self.assertEqual(
                           ((Path(g.folder) / "nvngx_dlssnr.dll").read_bytes(),
                            (Path(g.folder) / "dxgi.dll").read_bytes()),
                           (b"MZ my dlssnr", RESHADE + b"mine")), positions=(1, 3))
            self.assertFalse([n for n in self.fetched if n.startswith(("dlssnr", "ReShade_Setup"))])

    def test_an_own_optiscaler_package_and_one_that_is_none(self):
        game = self.make_game(api="DX12")
        start = self.snap(game)
        good = self.packages["OptiScaler_v9.9.zip"]
        installer.install(game, OPT(path=dlss.OPTI, native_dlss=True, own_files={"optiscaler": str(good)}))
        self.assertTrue(self.record(game)["components"]["optiscaler"].startswith("own:"))
        files = [f.replace("\\", "/").lower() for f in self.record(game)["files"]]
        self.assertEqual(sorted(files), sorted(set(files)))
        installer.uninstall(game)
        self.same(start, self.snap(game))
        bad = self.packages["GITC-Uplift-2.1.0.zip"]
        with self.assertRaisesRegex(installer.InstallError, "OptiScaler.dll"):
            installer.install(game, OPT(path=dlss.OPTI, native_dlss=True, own_files={"optiscaler": str(bad)}))
        self.same(start, self.snap(game))

    def test_a_cached_copy_of_an_own_file_is_never_trusted_by_its_name(self):
        src = write(self.base / "mine" / "OptiScaler.zip", b"PK mine")
        cached = installer._own_package(src)
        cached.write_bytes(b"PK replaced")
        self.assertEqual(installer._own_package(src).read_bytes(), b"PK mine")

    # -------------------------------------------------- the global layers

    def test_vr_headset_mode_registers_the_layer_and_no_proxy(self):
        game = self.make_game()
        start = self.snap(game)
        installer.install(game, OPT(path=dlss.NATIVE, native_dlss=True, vr=True, vr_headset=True))
        self.assertFalse((Path(game.folder) / "dxgi.dll").exists())
        self.assertEqual(self.registry.layers("HKCU"), [str(openxr.layer_dir() / openxr.MANIFEST)])
        self.assertEqual(prefs.openxr_games(), [str(game.folder)])
        installer.uninstall(game)
        self.assertEqual(self.registry.layers("HKCU"), [])
        self.assertEqual(prefs.openxr_games(), [])
        self.same(start, self.snap(game))

    def test_the_vulkan_layer_goes_with_the_last_game(self):
        one, two = self.make_game("one", api="Vulkan"), self.make_game("two", api="Vulkan")
        for game in (one, two):
            installer.install(game, OPT(path=dlss.NATIVE, native_dlss=True))
        self.assertEqual(self.registry.layers("HKCU"), [str(vulkan.layer_dir() / vulkan.MANIFEST)])
        self.assertEqual(self.registry.layers("HKLM"), [])
        installer.uninstall(one)
        self.assertEqual(len(self.registry.layers("HKCU")), 1)
        installer.uninstall(two)
        self.assertEqual(self.registry.layers("HKCU"), [])

    def test_a_failed_vulkan_install_takes_its_registration_back(self):
        game = self.make_game(api="Vulkan")
        with patch.object(self, "packages", {k: v for k, v in self.packages.items() if not k.startswith("dlssnr")}):
            with self.assertRaises(Exception):
                installer.install(game, OPT(path=dlss.NATIVE, native_dlss=True))
        self.assertEqual(self.registry.layers("HKCU"), [])
        self.assertEqual(prefs.vulkan_games(), [])

    def test_the_all_users_layer_is_taken_off_by_the_next_elevated_start(self):
        game = self.make_game(api="Vulkan")
        start = self.snap(game)
        self.elevated = self.registry.admin = True
        installer.install(game, OPT(path=dlss.NATIVE, native_dlss=True))
        machine = vulkan.machine_dir()
        self.assertEqual(machine, self.base / "Program Files" / "dlss5-aio" / "reshade-vulkan")
        self.assertEqual(self.registry.layers("HKLM"), [str(machine / vulkan.MANIFEST)])
        self.assertTrue((machine / vulkan.DLL).is_file())
        # taken out without the rights: said, and nothing pretends it is gone
        self.elevated = self.registry.admin = False
        lines = []
        installer.uninstall(game, on_log=lines.append)
        self.same(start, self.snap(game))
        self.assertEqual(self.registry.layers("HKCU"), [])
        self.assertEqual(vulkan.machine_leftover(), [vulkan.MANIFEST])
        self.assertTrue([x for x in lines if "administrator" in x])
        self.assertFalse(vulkan.cleanup_machine([]))
        self.elevated = self.registry.admin = True
        self.assertFalse(vulkan.cleanup_machine(None))
        self.assertFalse(vulkan.cleanup_machine([str(game.folder)]))
        self.assertTrue(vulkan.cleanup_machine([]))
        self.assertEqual(self.registry.layers("HKLM"), [])
        self.assertFalse(machine.exists())

    # ------------------------------------------------------- going back

    def test_repair_after_a_game_update(self):
        game = self.make_game()
        start = self.snap(game)
        installer.install(game, OPT(path=dlss.BRIDGE, native_dlss=True, highlight_protect=True))
        self.assertFalse(installer.game_updated(game)["offer"])
        for name in ("dxgi.dll", "dlss5-bridge.addon64"):
            (Path(game.folder) / name).unlink()
        self.assertFalse(installer.game_updated(game)["offer"])     # gone, but the exe is the same
        with open(game.exe, "ab") as f:
            f.write(b"update")
        got = installer.game_updated(game)
        self.assertTrue(got["offer"], got)
        installer.repair(game)
        self.assertTrue(self.record(game)["highlight_protect"])
        self.assertTrue((Path(game.folder) / "dxgi.dll").is_file())
        installer.uninstall(game)
        after = self.snap(game)
        self.assertNotEqual(after.pop("Game.exe"), start.pop("Game.exe"))
        self.same(start, after)

    def test_going_back_to_the_versions_that_worked(self):
        game = self.make_game()
        with self.assertRaises(installer.InstallError):
            installer.rollback(game)
        installer.install(game, OPT(path=dlss.NATIVE, native_dlss=True, renodx="4.55", dlssnr="310.8.0"))
        self.assertTrue(installer.remember_working(game.folder, "did_it_work"))
        self.assertNotIn("hashes", installer.worked_versions(game.folder)["record"])
        installer.install(game, OPT(path=dlss.NATIVE, native_dlss=True, renodx="4.70"))
        self.assertEqual(self.record(game)["components"]["renodx"], "4.70")
        self.assertTrue(installer.rollback_check(game)["ok"], installer.rollback_check(game))
        installer.rollback(game)
        parts = self.record(game)["components"]
        self.assertEqual((parts["renodx"], parts["dlssnr"], parts["reshade"]), ("4.55", "310.8.0", "6.9.0"))

    def test_the_next_proxy_name_after_one_the_game_never_loaded(self):
        game = self.make_game()
        self.start(patch.object(watch, "RECORD", self.base / "profile" / "sightings.json"))
        installer.install(game, OPT(path=dlss.NATIVE, native_dlss=True))
        self.assertEqual(installer.alternate_proxy(game), ("", ""))

        def unseen(name):
            write(watch.RECORD, json.dumps({os.path.normcase(str(game.folder)): {
                "at": time.time() + 1, "missing": [name]}}))
        unseen("dxgi.dll")
        name, _why = installer.alternate_proxy(game)
        self.assertEqual(name, "d3d11.dll")
        installer.install(game, OPT(path=dlss.NATIVE, native_dlss=True, reshade_proxy=name))
        self.assertEqual(self.record(game)["proxies_tried"], ["dxgi.dll"])
        self.assertFalse((Path(game.folder) / "dxgi.dll").exists())
        unseen("d3d11.dll")
        self.assertEqual(installer.alternate_proxy(game), ("", ""))
        installer.uninstall(game)

    # ---------------------------------------------- folders that are not it

    def test_a_mod_manager_s_folder_is_refused_before_a_write(self):
        write(self.base / "MO2" / "ModOrganizer.ini", b"[General]\n")
        (self.base / "MO2" / "mods").mkdir()
        with patch.object(self, "base", self.base / "MO2" / "mods"):
            inside = self.make_game("mods-game")
        staged = self.make_game("staged", files={installer.VORTEX_STAGING: b""})
        for game, word in ((inside, "Mod Organizer 2"), (staged, "Vortex")):
            start = self.snap(game)
            opt = OPT(path=dlss.NATIVE, native_dlss=True)
            self.assertTrue([b for b in installer.preview(game, opt).blockers if word in b])
            with self.assertRaisesRegex(installer.InstallError, word):
                installer.install(game, opt)
            self.same(start, self.snap(game))

    def test_a_cheeky_loader_of_the_person_s_own_is_never_written_over(self):
        game = self.make_game(files={"dxgi.dll": b"MZ" + b"CheekyFoveatedDLSS" + b"\0" * 64,
                                     "CheekyFoveatedDLSS/CheekyFoveatedDLSSHost.dll": b"MZ host"})
        with patch.object(pe, "cheeky_keep", lambda folder: {"dxgi.dll"}):
            start = self.snap(game)
            with self.assertRaisesRegex(installer.InstallError, "CheekyFoveatedDLSS"):
                installer.install(game, OPT(path=dlss.NATIVE, native_dlss=True))
            self.same(start, self.snap(game))

    def test_frame_generation_files_the_person_downloaded(self):
        files = {"version.dll": write(self.base / "dl" / "version.dll", b"MZ dlssg_sm86" + b"\0" * 64),
                 "dlssg_sm86.ini": write(self.base / "dl" / "dlssg_sm86.ini", b"[dlssg]\n")}
        self.start(patch.object(ownfg, "_is_x64_dll", lambda p: True))
        ownfg.store("sm86", files)
        game = self.make_game(api="DX12")
        start = self.snap(game)
        self.cycle(game, OPT(path=dlss.OPTI, native_dlss=True, own_fg="sm86"), positions=(3,), between=lambda g:
                   self.assertEqual((Path(g.folder) / "version.dll").read_bytes()[:14], b"MZ dlssg_sm86\0"))
        installer.install(game, OPT(path=dlss.OPTI, native_dlss=True, own_fg="sm86"))
        installer.install(game, OPT(path=dlss.OPTI, native_dlss=True))
        self.assertFalse((Path(game.folder) / "version.dll").exists())
        installer.uninstall(game)
        self.same(start, self.snap(game))

    # -------------------------------------------- what the page says first

    def test_the_preview_names_every_file_an_install_writes(self):
        self.probe_files()
        for name, api, opt in (
                ("native", "DX11", OPT(path=dlss.NATIVE, native_dlss=True)),
                ("bridge", "DX11", OPT(path=dlss.BRIDGE, native_dlss=True, highlight_protect=True)),
                ("feeder", "DX11", OPT(path=dlss.FEEDER)),
                ("helper", "DX11", OPT(path=dlss.FEEDER, feed_helper=True)),
                ("renodx", "DX11", OPT(path=dlss.RENODX)),
                ("uplift", "DX11", OPT(path=dlss.UPLIFT)),
                ("optiscaler", "DX12", OPT(path=dlss.OPTI, native_dlss=True)),
                ("foveated", "DX11", OPT(path=dlss.FOVEATED, native_dlss=True))):
            with self.subTest(route=name):
                game = self.make_game("preview-" + name, api=api)
                before = self.snap(game)
                pv = installer.preview(game, opt)
                self.assertEqual(pv.blockers, [])
                self.same(before, self.snap(game))
                installer.install(game, opt)
                said = [w.replace("\\", "/").split("*")[0] for row in pv.writes
                        for w in row.split(" (")[0].split(" and ")]
                after = self.snap(game)
                new = [k for k, v in after.items() if v is not None and before.get(k) != v]
                self.assertEqual([k for k in new if k not in said and not
                                  any(s and s[-1] in "/_" and k.startswith(s) for s in said)], [])

    # -------------------------------------------------------- the recovery

    def test_a_crash_between_the_record_and_the_replacement(self):
        """The record already names the new bytes; the file still holds ours
        from before. That is no edit of the person's to set aside."""
        game = self.make_game(api="DX12")
        start = self.snap(game)
        opt = lambda cap: OPT(path=dlss.OPTI, native_dlss=True, fps_cap=cap)
        installer.install(game, opt(60))
        made = self.writes(game, lambda: installer.install(game, opt(60)))
        for at in [n + 1 for n, name in enumerate(made) if name == optiscaler.INI]:
            for undo in (installer.uninstall, lambda g: installer.install(g, opt(60))):
                with self.subTest(at=at, undo=undo.__name__):
                    installer.install(game, opt(60))
                    # a process that is gone puts nothing back either
                    with self.assertRaises(Crash), patch.object(installer, "_put_previous_back", lambda *_: ""):
                        self.writes(game, lambda: installer.install(game, opt(90)), at, Crash())
                    self.assertTrue(self.record(game)["pending"])
                    undo(game)
                    self.assertEqual(list(Path(game.folder).glob("*displaced*")), [])
                    if (Path(game.folder) / installer.MANIFEST).is_file():
                        self.assertFalse(self.record(game)["pending"])
                        installer.uninstall(game)
                    self.same(start, self.snap(game))

    def test_a_checkpoint_keeps_what_the_last_install_put_in(self):
        game = self.make_game(api="DX9")
        write(Path(game.folder) / installer.MANIFEST, json.dumps({
            "path": dlss.REMIX, "complete": True, "files": ["Game.exe"], "own_fg": {"recipe": "sm86", "files": ["version.dll"]},
            "components": {"remix_runtime": "r1", "remix_runtime_stamp": [9, 9], "dxvk": "2.7"}}))
        rep = installer.Report(game_root=game.folder)
        for complete in (False, False, True):
            installer._write_manifest(Path(game.folder), game, OPT(path=dlss.REMIX), rep, "", "", complete=complete)
            got = self.record(game)
            self.assertEqual(got["components"], {} if complete else
                             {"remix_runtime": "r1", "remix_runtime_stamp": [9, 9]})
            self.assertEqual(got["own_fg"].get("recipe"), None if complete else "sm86")

    def test_a_7z_that_ends_with_a_folder_is_read(self):
        row = ("Path = {}\r\nSize = 0\r\nPacked Size = 0\r\nAttributes = {}\r\nCRC = \r\n"
               "Encrypted = -\r\nMethod = \r\nBlock = \r\n\r\n")
        listing = row.format("OptiScaler.dll", "A") + row.format("OptiScaler", "D drwxrwxrwx")
        import subprocess
        with patch.object(optiscaler, "_unpacker_output",
                          return_value=subprocess.CompletedProcess([], 0, listing, "")):
            optiscaler._preflight_7z(Path("7z.exe"), self.base / "x.7z", self.base / "out", 0)

    def test_a_read_only_original_goes_back_read_only(self):
        game = self.make_game(files={"ReShade.ini": b"[GENERAL]\r\n"}, read_only=("ReShade.ini",))
        start = self.snap(game)
        installer.install(game, OPT(path=dlss.NATIVE, native_dlss=True))
        self.assertTrue((Path(game.folder) / "ReShade.ini").stat().st_mode & stat.S_IWRITE)
        installer.uninstall(game)
        self.same(start, self.snap(game))

    def test_a_reinstall_that_fails_leaves_the_working_one_removable(self):
        game = self.make_game()
        start = self.snap(game)
        opt = lambda: OPT(path=dlss.NATIVE, native_dlss=True, renodx="4.55")
        made = self.writes(game, lambda: installer.install(game, opt()))
        for at in range(1, 4):
            for error in (OSError("injected"), KeyboardInterrupt()):
                with self.assertRaises((Exception, KeyboardInterrupt)):
                    self.writes(game, lambda: installer.install(
                        game, OPT(path=dlss.NATIVE, native_dlss=True, dlssnr="310.8.0")), at, error)
        self.assertGreater(len(made), 3)
        installer.uninstall(game)
        self.same(start, self.snap(game))

    def test_a_full_drive_is_said_and_rolled_back(self):
        game = self.make_game(files={"ReShade.ini": b"mine"})
        start = self.snap(game)
        with self.assertRaisesRegex(installer.InstallError, "(?i)space|full"):
            self.writes(game, lambda: installer.install(game, OPT(path=dlss.NATIVE, native_dlss=True)),
                        2, OSError(28, "No space left on device"))
        self.same(start, self.snap(game), installer.MANIFEST)

    def test_the_records_of_crashes_and_working_versions_survive_a_bad_edit(self):
        write(installer.WORKED, json.dumps({str(n): {"at": "yesterday"} for n in range(300)}))
        write(installer.LAUNCH_CRASHES, json.dumps({str(n): None for n in range(300)}))
        game = self.make_game()
        installer.install(game, OPT(path=dlss.NATIVE, native_dlss=True))
        self.assertTrue(installer.remember_working(game.folder, "probe"))
        installer.remember_launch_crash(game.folder, time.time() + 1)
        self.assertTrue(installer.launch_crash(game.folder))
        self.assertTrue(installer.worked_versions(game.folder))

    def test_identity_of_what_is_written_outside_a_game(self):
        for name in ("installer", "vulkan", "openxr", "feedcfg"):
            source = (APP / "core" / f"{name}.py").read_text(encoding="utf8")
            self.assertNotIn('/ "dlss5-autopilot"', source)
            self.assertNotIn("DLSS 5 Autopilot", source)
        self.assertEqual(vulkan.machine_dir().parent.name, "dlss5-aio")


if __name__ == "__main__":
    unittest.main()
