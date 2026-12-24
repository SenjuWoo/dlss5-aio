"""Every route the 3.0 merge brought or changed, against a real folder:
install, a write that fails part way, the roll-back, a reinstall, the
uninstall - and the folder byte for byte what it was."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_aio_m_install_bench import Bench, RESHADE, amdnr, installer, make_zip, net, optiscaler, sources, write
from core import dlss

HAND = {"ReShade.ini": b"[GENERAL]\r\nMine=1\r\n[INPUT]\r\nKeyOverlay=36,0,0,0\r\n",
        "ReShadePreset.ini": b"Techniques=SMAA@SMAA.fx\r\n"}


class RouteTests(Bench):
    def test_native(self):
        game = self.make_game(files={**HAND, "nvngx_dlssnr.dll": b"MZ the person's own",
                                     "d3dcompiler_47.dll": b"MZ old compiler",
                                     "dlss5-dx11-bridge.addon64": b"MZ older bridge"},
                              read_only=("nvngx_dlssnr.dll", "d3dcompiler_47.dll"))
        self.cycle(game, installer.Options(path=dlss.NATIVE, native_dlss=True), ran=("ReShade.log",))

    def test_bridge_with_highlight_protect_probe_and_look_of_the_feed(self):
        self.start(patch.object(installer, "PROBE_DIR", write(
            self.base / "addons" / "dlss5-probe.addon64", b"MZ probe").parent))
        game = self.make_game(files=HAND)
        self.cycle(game, installer.Options(path=dlss.BRIDGE, native_dlss=True, highlight_protect=True,
                                           highlight_strength=40, highlight_threshold=80),
                   ran=("dlss5-probe.json", "dlss5-bench.json"))

    def test_feeder_in_a_helper_process(self):
        game = self.make_game(files={"reshade-shaders/Shaders/Mine.fx": b"mine"})
        lines = self.cycle(game, installer.Options(path=dlss.FEEDER, feed_helper=True), ran=("dlss5-feed.log",))
        self.assertTrue([x for x in lines if "host64" in x])

    def test_uplift(self):
        game = self.make_game(files={**HAND, "nvngx_dlssnr.dll": b"MZ stray"})

        def placed(g):
            self.assertFalse((Path(g.folder) / "nvngx_dlssnr.dll").exists())
            self.assertIn("StartEnabled=1", (Path(g.folder) / "ReShade.ini").read_text().replace(" ", ""))
        self.cycle(game, installer.Options(path=dlss.UPLIFT, native_dlss=True), between=placed)

    def test_uplift_with_a_bad_checksum_writes_none_of_its_files(self):
        game = self.make_game()
        before = self.snap(game)
        with patch.object(net, "fetch_text", lambda *a, **k: ("0" * 64 + "  Addons/gitc-uplift.addon64\n").encode()):
            with self.assertRaisesRegex(installer.InstallError, "SHA-256"):
                installer._install_uplift(Path(game.folder), installer.Report(game_root=game.folder),
                                          lambda url, name: self._download(url, name),
                                          lambda *_: None, lambda *_: None)
        self.same(before, self.snap(game))
        self.assertFalse((self.cache / "GITC-Uplift-2.1.0.zip").exists())

    def test_foveated(self):
        game = self.make_game(api="DX12", files={"nvngx_dlss.dll": b"MZ the game's DLSS"})
        self.cycle(game, installer.Options(path=dlss.FOVEATED, native_dlss=True),
                   ran=(installer.FOVEATED_LOG, installer.FOVEATED_DIR + "/host.log"),
                   between=lambda g: self.assertTrue((Path(g.folder) / installer.FOVEATED_HOST).is_file()))

    def test_foveated_beside_a_reshade_of_the_person_s_own(self):
        game = self.make_game(api="DX12", files={"dxgi.dll": RESHADE + b"mine", **HAND})
        start = self.snap(game)
        preview = installer.preview(game, installer.Options(path=dlss.FOVEATED, native_dlss=True))
        self.assertEqual([r for r in preview.removes if "dxgi" in r], [])
        self.assertIn("version.dll", preview.writes)
        installer.install(game, installer.Options(path=dlss.FOVEATED, native_dlss=True))
        self.assertEqual((Path(game.folder) / "dxgi.dll").read_bytes(), RESHADE + b"mine")
        self.assertTrue((Path(game.folder) / "version.dll").is_file())
        installer.uninstall(game)
        self.same(start, self.snap(game))

    def test_foveated_settings_saved_in_game_are_kept(self):
        game = self.make_game(api="DX12")
        start = self.snap(game)
        opt = installer.Options(path=dlss.FOVEATED, native_dlss=True)
        installer.install(game, opt)
        ini = Path(game.folder) / installer.FOVEATED_INI
        ini.write_bytes(b"NrPreset=2\n")
        installer.install(game, opt)
        self.assertEqual(ini.read_bytes(), b"NrPreset=2\n")
        installer.uninstall(game)
        after = self.snap(game)
        self.assertEqual(after.pop(installer.FOVEATED_INI.replace("\\", "/"))[0], b"NrPreset=2\n")
        after.pop(installer.FOVEATED_DIR)
        self.same(start, after)

    def test_foveated_package_that_is_not_the_vetted_one_is_refused_before_a_write(self):
        game = self.make_game(api="DX12")
        start = self.snap(game)
        with patch.object(sources, "FOVEATED_SHA256", "0" * 64):
            with self.assertRaisesRegex(installer.InstallError, "SHA-256"):
                installer.install(game, installer.Options(path=dlss.FOVEATED, native_dlss=True))
        self.same(start, self.snap(game))
        self.assertFalse((self.cache / sources.FOVEATED_ZIP).exists())

    def test_optiscaler_with_every_ini_option(self):
        game = self.make_game(api="DX12", files={"dxgi.dll": b"MZ the game's own dxgi"})
        opt = installer.Options(path=dlss.OPTI, native_dlss=True, fg=True, fps_cap=60)

        def placed(g):
            ini = (Path(g.folder) / optiscaler.INI).read_text()
            self.assertIn("FramerateLimit=60", ini.replace(" ", ""))
            self.assertIn("FGOutput=fsrfg", ini.replace(" ", ""))
        self.cycle(game, opt, between=placed)

    def test_a_route_switch_ends_where_it_started(self):
        game = self.make_game(files=HAND)
        start = self.snap(game)
        for path in (dlss.NATIVE, dlss.UPLIFT, dlss.OPTI, dlss.BRIDGE, dlss.FOVEATED, dlss.NATIVE):
            installer.install(game, installer.Options(path=path, native_dlss=True))
            write(Path(game.folder) / "ReShade.log", b"runtime")
        installer.uninstall(game)
        self.same(start, self.snap(game))

    def test_a_log_that_was_there_before_is_never_ours_to_remove(self):
        game = self.make_game(files={"ReShade.log": b"an older ReShade's log"})
        start = self.snap(game)
        installer.install(game, installer.Options(path=dlss.NATIVE, native_dlss=True))
        installer.uninstall(game)
        self.same(start, self.snap(game))


class AmdTests(Bench):
    def setUp(self):
        super().setUp()
        self.adapters = ["AMD Radeon RX 9070 XT"]

    def test_reshade_side(self):
        game = self.make_game(files={**HAND, "reshade-shaders/Shaders/DLSS5_Feed.fx": b"somebody's"})

        def placed(g):
            text = (Path(g.folder) / amdnr.INI).read_text()
            self.assertIn("Enabled = 1", text)
            self.assertIn("Model = CC_SMALL_FP8", text)
            self.assertTrue((Path(g.folder) / amdnr.DIR / "CC_SMALL_FP8.bin").is_file())
        self.cycle(game, installer.Options(path=dlss.AMD), positions=(1, 3, 230), between=placed,
                   ran=(amdnr.LOG, amdnr.DIR + "/pipelines.cache"))

    def test_optiscaler_side_with_the_hud_left_alone_and_the_pass_off(self):
        game = self.make_game(api="DX12")

        def placed(g):
            text = (Path(g.folder) / amdnr.INI).read_text()
            self.assertIn("NRHookPoint = 1", text)
            self.assertIn("NeuralUplift = 0", text)
            self.assertIn("LoadAsiPlugins=true", (Path(g.folder) / "OptiScaler.ini").read_text())
        self.cycle(game, installer.Options(path=dlss.AMD, native_dlss=True, hud_untouched=True, nr_off=True),
                   positions=(2,), between=placed)

    def test_one_checkpoint_covers_a_group_of_files(self):
        game = self.make_game()
        saved = []
        real = installer._write_manifest
        with patch.object(installer, "_write_manifest", lambda *a, **k: saved.append(1) or real(*a, **k)):
            installer.install(game, installer.Options(path=dlss.AMD))
        self.assertLess(len(saved), 40)
        data = json.loads((Path(game.folder) / installer.MANIFEST).read_text(encoding="utf8"))
        keys = {k.replace("\\", "/") for k in data["hashes"]}
        self.assertLessEqual({f.replace("\\", "/") for f in data["files"]}, keys)

    def test_a_file_of_the_package_changed_later_is_kept(self):
        game = self.make_game()
        installer.install(game, installer.Options(path=dlss.AMD))
        mine = Path(game.folder) / amdnr.DIR / "shaders" / "0" / "s0000.spv"
        mine.write_bytes(b"edited by the person")
        installer.install(game, installer.Options(path=dlss.AMD))
        installer.uninstall(game)
        kept = [p for p in Path(game.folder).rglob("s0000.spv*")]
        self.assertEqual([p.read_bytes() for p in kept], [b"edited by the person"])

    def test_a_changed_unpacked_package_is_never_used_again(self):
        zpath = self.packages["DLSSNR-AMD-Vulkan-Windows-0.1.1m1-preview-x86_64.zip"]
        dest = amdnr.unpack(zpath, amdnr.package_dir(zpath.name), net.sha256(zpath))
        tool = dest / amdnr.EXTRACTOR
        self.assertFalse((dest / "install.ps1").exists())
        stamp = tool.stat().st_mtime_ns
        self.assertEqual(amdnr.unpack(zpath, dest), dest)
        self.assertEqual(tool.stat().st_mtime_ns, stamp)
        tool.write_bytes(b"MZ something else")
        amdnr.unpack(zpath, dest)
        self.assertEqual(tool.read_bytes(), b"MZ extractor")
        write(dest / "extra.dll", b"MZ planted")
        amdnr.unpack(zpath, dest)
        self.assertFalse((dest / "extra.dll").exists())

    def test_a_package_that_leaves_its_folder_or_fails_its_digest_is_refused(self):
        bad = make_zip(self.base / "bad.zip", {"reshade/../../../evil.dll": b"MZ"})
        with self.assertRaises(net.WrongContent):
            amdnr.unpack(bad, self.cache / "dlssnr-amd" / "bad")
        self.assertFalse(list(self.base.rglob("evil.dll")))
        with self.assertRaisesRegex(RuntimeError, "SHA-256"):
            amdnr.unpack(bad, self.cache / "dlssnr-amd" / "bad", "0" * 64)
        self.assertFalse(bad.exists())

    def test_the_cached_copy_is_offered_only_with_the_release_it_came_from(self):
        name = "DLSSNR-AMD-Vulkan-Windows-0.1.1m1-preview-x86_64.zip"
        write(self.cache / name, b"PK")
        with patch.object(sources, "_json", side_effect=OSError("offline")), \
                patch.object(sources, "release_tags_html", side_effect=OSError("offline")):
            resolve = self._real_resolve
            with self.assertRaisesRegex(RuntimeError, "Could not find"):
                resolve(64)
            for url, ok in (("https://example.org/" + name, False),
                            (f"https://github.com/{amdnr.REPO}/releases/download/v0.1.1m1/{name}", True)):
                write(self.cache / (name + ".source.json"), json.dumps({"url": url}))
                if ok:
                    self.assertEqual(resolve(64), ("v0.1.1m1", name, url, ""))
                else:
                    with self.assertRaises(RuntimeError):
                        resolve(64)

    _real_resolve = staticmethod(amdnr.resolve)

    def test_the_amd_route_is_refused_before_a_write(self):
        game = self.make_game()
        start = self.snap(game)
        self.adapters = ["AMD Radeon RX 6800"]
        with self.assertRaisesRegex(installer.InstallError, "RDNA3"):
            installer.install(game, installer.Options(path=dlss.AMD))
        self.adapters = ["AMD Radeon RX 9070 XT"]
        write(Path(game.folder) / amdnr.HAND_RECORD, b"x")
        with self.assertRaisesRegex(installer.InstallError, "own"):
            installer.install(game, installer.Options(path=dlss.AMD))
        (Path(game.folder) / amdnr.HAND_RECORD).unlink()
        self.same(start, self.snap(game))


if __name__ == "__main__":
    unittest.main()
