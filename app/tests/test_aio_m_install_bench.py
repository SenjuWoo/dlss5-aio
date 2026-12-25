"""The bench the test_aio_m_install_* suites share: a game folder of its own,
publishers that are fixtures, a registry that is a dict, and the folder
compared byte for byte. It holds no tests itself."""
import hashlib
import os
os.environ.setdefault("DLSS5_AIO_OFFLINE", "1")   # tests never reach the publishers
from pathlib import Path
import shutil
import stat
import sys
import tempfile
import types
import unittest
from unittest.mock import patch
import zipfile

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
from core import (amdnr, games, gpu, gpupref, installer, net, optiscaler,  # noqa: E402
                  prefs, sources, wincrash)

LOCK = ".dlss5-aio.lock"        # gamelock keeps its empty sidecar on purpose
RESHADE = b"ReShade fixture " + b"\0" * (1 << 20)
AMD_FILES = 230                 # more than one checkpoint group


class Crash(BaseException):
    """The process ends here: no handler of install() runs."""


def write(path: Path, data) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode("utf8"))
    return path


def make_zip(path: Path, rows: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as z:
        for name, data in rows.items():
            z.writestr(name, data)
    return path


class FakeRegistry(types.ModuleType):
    """The part of winreg the layer code uses, over a dict."""
    HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE = "HKCU", "HKLM"
    KEY_READ, KEY_SET_VALUE, KEY_ALL_ACCESS = 0x20019, 0x2, 0xF003F
    KEY_WOW64_64KEY, KEY_WOW64_32KEY = 0x100, 0x200
    REG_DWORD, REG_SZ = 4, 1

    class Key:
        def __init__(self, values):
            self.values = values

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    def __init__(self, program_files: Path):
        super().__init__("winreg")
        self.keys = {}
        self.admin = False
        self.keys[("HKLM", r"software\microsoft\windows\currentversion", 0x100)] = {
            "ProgramFilesDir": (str(program_files), self.REG_SZ)}

    def _where(self, hive, key, access):
        # HKLM\Software is redirected per architecture, HKCU is not.
        view = (access & 0x300 or 0x100) if hive == "HKLM" else 0
        return hive, key.lower(), view

    def OpenKey(self, hive, key, _reserved=0, access=0x20019):
        where = self._where(hive, key, access)
        if where not in self.keys:
            raise FileNotFoundError(2, "no such key")
        if hive == "HKLM" and access & 0x2 and not self.admin:
            raise PermissionError(5, "access denied")
        return self.Key(self.keys[where])

    def CreateKeyEx(self, hive, key, _reserved=0, access=0x20019):
        if hive == "HKLM" and not self.admin:
            raise PermissionError(5, "access denied")
        return self.Key(self.keys.setdefault(self._where(hive, key, access), {}))

    def EnumValue(self, key, index):
        rows = list(key.values.items())
        if index >= len(rows):
            raise OSError(259, "no more data")
        name, (value, kind) = rows[index]
        return name, value, kind

    def EnumKey(self, _key, _index):
        raise OSError(259, "no more data")

    def QueryValueEx(self, key, name):
        if name not in key.values:
            raise FileNotFoundError(2, "no such value")
        return key.values[name]

    def SetValueEx(self, key, name, _reserved, kind, value):
        key.values[name] = (value, kind)

    def DeleteValue(self, key, name):
        if name not in key.values:
            raise FileNotFoundError(2, "no such value")
        del key.values[name]

    def layers(self, hive):
        """Every layer manifest registered under that hive."""
        return sorted(name for (h, k, _v), values in self.keys.items()
                      if h == hive and "layers" in k for name in values)


class Bench(unittest.TestCase):
    """install -> fail part way -> rolled back -> install -> uninstall."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="aio-m-install-")
        self.addCleanup(self._remove)
        self.base = Path(self.temp.name).resolve()
        self.cache = self.base / "cache"
        self.cache.mkdir()
        self.registry = FakeRegistry(self.base / "Program Files")
        self.fetched = []
        self.packages = {}
        self.adapters = ["NVIDIA GeForce RTX 4080 SUPER"]
        self.running = set()
        self.elevated = False
        self._packages()
        for target, name, value in (
                (prefs, "FILE", self.base / "profile" / "settings.json"),
                (net, "CACHE", self.cache),
                (net, "download", self._download),
                (net, "fetch_text", self._fetch_text),
                (sources, "resolve_reshade", lambda: ("6.9.0", "https://reshade.me/setup.exe")),
                (sources, "resolve_bridge", lambda: ("v1.0.30", "https://github.com/f/bridge")),
                (sources, "resolve_feeder", self._feeder),
                (sources, "resolve_uplift", lambda: (
                    "v2.1.0", "https://github.com/f/GITC-Uplift-2.1.0.zip", "https://github.com/f/SHA256SUMS.txt")),
                (sources, "resolve_foveated", lambda: (
                    sources.FOVEATED_TAG, sources.FOVEATED_ZIP, "https://github.com/f/foveated.zip")),
                (sources, "FOVEATED_SHA256", net.sha256(self.packages[sources.FOVEATED_ZIP])),
                (sources, "rhi_catalog", self._catalog),
                (optiscaler, "resolve", lambda *a: ("v9.9", "https://github.com/f/OptiScaler_v9.9.zip")),
                (amdnr, "resolve", self._amd_release),
                (amdnr, "_run", self._amd_tool),
                (amdnr, "MODEL_SHA", {n: hashlib.sha256(b"model " + n.encode()).hexdigest()
                                      for n in amdnr.MODEL_SHA}),
                (gpu, "_adapters", lambda: self.adapters),
                (gpu, "detect", lambda: (self.adapters[0], 89) if "NVIDIA" in self.adapters[0] else (None, None)),
                (gpu, "no_dlss_here", lambda: None),
                (gpu, "check", lambda *_: (True, "fixture")),
                (gpu, "driver_at_least", lambda *_: False),
                (gpupref, "backend", gpupref.Memory()),
                (gpupref, "other_gpu", lambda: ""),
                (gpupref, "hybrid", lambda: False),
                (installer, "_running_processes", lambda: self.running),
                (installer, "_check_lumenite", lambda *_: None),
                (installer, "PROBE_DIR", self.base / "no-probe"),
                (installer, "LAUNCH_CRASHES", self.base / "profile" / "launch-crashes.json"),
                (installer, "WORKED", self.base / "profile" / "worked-versions.json"),
                (wincrash, "elevated", lambda: self.elevated)):
            self.start(patch.object(target, name, value))
        self.start(patch.dict(sys.modules, {"winreg": self.registry}))
        self.start(patch.dict(os.environ, {"LOCALAPPDATA": str(self.base / "local")}))

    def _remove(self):
        for p in self.base.rglob("*"):          # Windows deletes no read-only file
            if p.is_file():
                p.chmod(stat.S_IWRITE | stat.S_IREAD)
        self.temp.cleanup()

    def start(self, patcher):
        patcher.start()
        self.addCleanup(patcher.stop)

    # ------------------------------------------------------- the publishers

    def _packages(self):
        """name in the cache -> the file a publisher would have sent."""
        def package(name, rows):
            self.packages[name] = make_zip(self.base / "publisher" / name, rows)

        layer = b'{"layer": {"name": "VK_LAYER_reshade", "library_path": ".\\\\x.dll"}}'
        package("ReShade_Setup_6.9.0_Addon.exe", {
            "ReShade64.dll": RESHADE + b"64", "ReShade32.dll": RESHADE + b"32",
            "ReShade64.json": layer, "ReShade32.json": layer,
            "ReShade64_XR.json": b'{"api_layer": {"name": "XR_APILAYER_reshade", "library_path": "x"}}',
            "ReShade32_XR.json": b'{"api_layer": {"name": "XR_APILAYER_reshade", "library_path": "x"}}'})
        for name in ("renodx-4.70", "renodx-4.55"):
            package(name + ".zip", {"renodx-dlss5.addon64": b"MZ renodx " + name.encode()})
        package("renodx-sf-1.2.zip", {"renodx-dlss.addon64": b"MZ renodx-dlss SF"})
        for label in ("310.9.16-nvidia", "310.8.0"):
            package(f"dlssnr-{label}.zip", {"nvngx_dlssnr.dll": b"MZ dlssnr " + label.encode()})
        package("dlss-310.9.1.zip", {"nvngx_dlss.dll": b"MZ dlss 310.9.1"})
        write(self.base / "publisher" / "bridge", b"MZ bridge")
        self.packages["dlss5-bridge-v1.0.30.addon64"] = self.base / "publisher" / "bridge"
        package("feeder.zip", {n: b"feeder " + n.encode() for n in (
            installer.FEEDER_ADDON64, installer.FEEDER_ADDON32, installer.FEEDER_HELPER64,
            installer.FEEDER_HOST, installer.FEEDER_FX)})
        package(sources.LUMENITE_ZIP_NAME, {
            "LumeniteFX-main/Shaders/lumenite_Kernel.fx": b"kernel",
            "LumeniteFX-main/Shaders/include/lumenite_common.fxh": b"common",
            "LumeniteFX-main/Textures/lumenite_noise.png": b"noise"})
        package("GITC-Uplift-2.1.0.zip", {
            **{"Addons/" + n: b"MZ uplift " + n.encode() for n in sources.UPLIFT_ADDONS},
            **{"Shaders/" + n: b"uplift fx " + n.encode() for n in sources.UPLIFT_SHADERS}})
        base = "CheekyFoveatedDLSS-0.7.0-Standalone/"
        package(sources.FOVEATED_ZIP, {
            base + installer.FOVEATED_HOST: b"MZ cheeky host",
            base + installer.FOVEATED_DIR + "/bin/runtime.dll": b"MZ cheeky runtime",
            base + installer.FOVEATED_LAYER_JSON: b"{}",
            base + "dxgi.dll": b"MZ cheeky loader", base + "version.dll": b"MZ cheeky loader",
            base + installer.FOVEATED_LAYER: b"MZ cheeky layer",
            base + "licenses/GPL.txt": b"GPL", base + "README.md": b"readme"})
        ini = ("[Plugins]\nLoadAsiPlugins=auto\n[Log]\nLogToFile=auto\nLogLevel=auto\n"
               "[Menu]\nFGShortcutKey=auto\nShortcutKey=auto\n[Framerate]\nFramerateLimit=auto\n"
               "[DlssNr]\nEnabled=auto\nRunBeforeSR=auto\n[FrameGen]\nEnabled=auto\n")
        opti = optiscaler.MAIN_DLL.encode("utf-16-le") + b"\0" * (1 << 20)
        package("OptiScaler_v9.9.zip", {
            optiscaler.MAIN_DLL: b"MZ" + opti, optiscaler.INI: ini,
            **{n: b"MZ fsr " + n.encode() for n in optiscaler.FG_LIBS},
            "Licenses/OptiScaler.txt": b"licence"})
        rows = {"install.ps1": b"never run", "LICENSE": b"PolyForm",
                "reshade/ReShade64.dll": RESHADE + b"amd", "reshade/dlssnr_amd.addon64": b"MZ amd addon",
                "reshade/ReShade.ini": b"[GENERAL]\r\nPresetPath=.\\ReShadePreset.ini\r\n",
                "reshade/ReShadePreset.ini": b"Techniques=DLSS5_Feed@DLSS5_Feed.fx\r\n",
                "reshade/reshade-shaders/Shaders/DLSS5_Feed.fx": b"feed",
                "optiscaler/release/OptiScaler.dll": b"MZ" + opti,
                "optiscaler/release/OptiScaler.ini": ini,
                "optiscaler/release/OptiScaler/amd_fidelityfx.dll": b"MZ ffx",
                "optiscaler/release/Licenses/x.txt": b"x",
                "optiscaler/OptiScaler_LICENSE.txt": b"GPL", "optiscaler/OptiScaler_SOURCE.txt": b"source",
                "optiscaler/asi/dlssnr-amd.asi": b"MZ asi", "optiscaler/asi/nr_present_probe.exe": b"MZ probe",
                "ini/dlssnr-amd-addon.ini": b"[RenoDX]\nEnabled = 0\nNRHookPoint = 0\nNeuralUplift = 1\n"
                                            b"[Network]\nModel = X\n",
                "ini/dlssnr-amd-optiscaler-renodx.ini": b"[RenoDX]\nEnabled = 1\nNRHookPoint = 0\nNeuralUplift = 1\n"
                                                        b"[Network]\nModel = X\n",
                "model-tools/dlssnr_extract_model.exe": b"MZ extractor"}
        rows.update({f"dlssnr-amd/shaders/{n % 7}/s{n:04}.spv": b"spirv %d" % n for n in range(AMD_FILES)})
        package("DLSSNR-AMD-Vulkan-Windows-0.1.1m1-preview-x86_64.zip", rows)

    def _amd_release(self, bits):
        name = "DLSSNR-AMD-Vulkan-Windows-0.1.1m1-preview-x86_64.zip"
        return "v0.1.1m1", name, "https://github.com/TheAutomatic/DLSSNR-AMD/releases/x.zip", \
            net.sha256(self.packages[name])

    def _amd_tool(self, args, _log):
        if args[0].endswith("dlssnr_extract_model.exe"):
            for name in amdnr.MODEL_SHA:
                (Path(args[2]) / name).write_bytes(b"model " + name.encode())
        return 0

    def _feeder(self, prerelease=False, tag=""):
        return "2.0.0", {"dlss5-feeder.zip": "https://github.com/f/dlss5-feeder.zip"}

    def _catalog(self, force=False):
        def rows(family, *labels):
            return [{"label": x, "tag": x, "url": f"https://github.com/f/{family}-{x}.zip"} for x in labels]
        return {"dlssnr": rows("dlssnr", "310.9.16-nvidia", "310.8.0"), "dlss": rows("dlss", "310.9.1"),
                "renodx": rows("renodx", "4.70", "4.55"), "renodx_sf": rows("renodx-sf", "1.2"),
                "dlssg": [], "dlssd": []}

    def _download(self, url, name, progress=None, **_):
        self.fetched.append(name)
        key = ("feeder.zip" if name.endswith("dlss5-feeder.zip") else
               "OptiScaler_v9.9.zip" if name.startswith("OptiScaler-DLSSNR-") else name)
        dest = self.cache / name
        shutil.copyfile(self.packages[key], dest)
        if progress:
            progress(1, 1)
        return dest

    def _fetch_text(self, url, *_a, **_k):
        if url.endswith("SHA256SUMS.txt"):
            return "".join(
                f"{hashlib.sha256(b'MZ uplift ' + n.encode()).hexdigest()}  Addons/{n}\n"
                for n in sources.UPLIFT_ADDONS).encode()
        return b"// " + url.rsplit("/", 1)[-1].encode()

    # ------------------------------------------------------------ the game

    def make_game(self, name="game", api="DX11", files=None, read_only=()):
        root = self.base / name
        root.mkdir()
        shutil.copyfile(sys.executable, root / "Game.exe")
        write(root / "data" / "level.pak", b"LEVEL")
        for rel, data in (files or {}).items():
            write(root / rel, data)
        for rel in read_only:
            (root / rel).chmod(stat.S_IREAD)
        return games.Game("Fixture", root, exe=root / "Game.exe", bitness=64, api=api)

    @staticmethod
    def snap(game) -> dict:
        """Every file with its bytes and read-only flag, every folder."""
        root = Path(game.folder)
        return {p.relative_to(root).as_posix():
                None if p.is_dir() else (p.read_bytes(), bool(p.stat().st_mode & stat.S_IWRITE))
                for p in sorted(root.rglob("*")) if p.name != LOCK}

    def same(self, before: dict, after: dict, *ignore, msg=""):
        a = {k: v for k, v in after.items() if k not in ignore}
        self.assertEqual(sorted(before), sorted(a), msg)
        for k, v in before.items():
            self.assertEqual(v, a[k], f"{msg}: {k} differs")

    def writes(self, game, run, fail_at=None, error=None):
        """Run `run` counting the staged replacements inside the game folder;
        the one numbered `fail_at` raises `error` instead of being made."""
        real, seen, root = installer._atomic_copy, [], Path(game.folder)

        def copy(src, dst):
            if root in Path(dst).parents:
                seen.append(Path(dst).relative_to(root).as_posix())
                if fail_at == len(seen):
                    raise error
            return real(src, dst)
        with patch.object(installer, "_atomic_copy", copy):
            try:
                run()
            finally:
                self.seen = seen
        return seen

    def cycle(self, game, opt, positions=None, ran=(), between=None):
        """The whole promise for one route or option. Returns the log lines
        of the first install."""
        from dataclasses import replace
        start, lines = self.snap(game), []
        fresh = lambda: replace(opt)            # install() may complete its options
        made = self.writes(game, lambda: installer.install(game, fresh(), on_log=lines.append))
        self.assertGreater(len(made), 0)
        self.assertNotEqual(start, self.snap(game))
        if between:
            between(game)
        for name in ran:                        # what a component writes in the game
            write(Path(game.install_dir) / name, b"runtime " + name.encode())
        installer.install(game, fresh(), on_log=lambda *_: None)
        installer.uninstall(game)
        self.same(start, self.snap(game), msg="after install, reinstall, uninstall")
        for at in positions or sorted({1, 2, len(made) // 2, len(made) - 1, len(made)}):
            errors = [OSError("injected write failure"), Crash()]
            if at == 2:                         # the branch a locked file takes
                errors.append(PermissionError(13, "injected lock"))
            for error in errors:
                kind = type(error).__name__
                with self.subTest(write=f"{at}/{len(made)} {made[min(at, len(made)) - 1]}", error=kind):
                    try:
                        self.writes(game, lambda: installer.install(game, fresh()), at, error)
                    except Crash:
                        pass                    # nothing cleaned up; the record is all there is
                    except Exception:
                        self.same(start, self.snap(game), installer.MANIFEST,
                                  msg=f"rolled back after {kind}")
                    if (Path(game.install_dir) / installer.MANIFEST).is_file():
                        installer.uninstall(game)
                    self.same(start, self.snap(game), msg=f"uninstalled after {kind}")
        return lines


class BenchChecks(Bench):
    def test_the_bench_sees_what_an_install_changes(self):
        game = self.make_game(files={"ReShade.ini": b"mine"}, read_only=("ReShade.ini",))
        before = self.snap(game)
        self.same(before, self.snap(game))
        for change in (lambda: write(Path(game.folder) / "new.dll", b"x"),
                       lambda: (Path(game.folder) / "ReShade.ini").chmod(stat.S_IWRITE)):
            change()
            with self.assertRaises(AssertionError):
                self.same(before, self.snap(game))
            (Path(game.folder) / "new.dll").unlink(missing_ok=True)

    def test_nothing_of_it_reaches_the_person_s_profile(self):
        for path in (prefs.FILE, net.CACHE, installer.LAUNCH_CRASHES, installer.WORKED):
            self.assertIn(self.base, Path(path).parents)
        self.assertIs(sys.modules["winreg"], self.registry)


if __name__ == "__main__":
    unittest.main()
