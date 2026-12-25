"""The merged engine modules: shared results, bounded files, Steam, reports."""
import json
import os
os.environ.setdefault("DLSS5_AIO_OFFLINE", "1")   # tests never reach the publishers
import re
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP / "_tools"))
from fake_pe import dll  # noqa: E402
from core import (autopilot, benchmark, community, dlss, dlssupdate, gamelock, games, installer, log, net, pe,
                  prefs, reportout, setcode, sources, update)
from core.reportprivacy import public_text


class Isolated(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for target, name, value in ((prefs, "FILE", self.root / "profile" / "settings.json"),
                                    (net, "CACHE", self.root / "cache"),
                                    (log, "DIR", self.root / "log"),
                                    (log, "FILE", self.root / "log" / "aio.log")):
            p = patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def game(self, name="Game", **over):
        folder = self.root / name
        folder.mkdir(parents=True, exist_ok=True)
        values = dict(name=name, folder=folder, install_dir=folder, exe=folder / f"{name}.exe")
        return SimpleNamespace(**{**values, **over})


FEED = {"generated": "2026-12-20", "reports": 3,
        "games": {"Game.EXE": {"name": "Game", "routes": {"feeder": {"worked": 2, "failed": "x"}, "bad": 7},
                               "drivers": [], "settings": {"feeder": {"runs": 1}, "native": "no"}},
                  "broken.exe": ["not", "a", "table"]},
        "by_class": {"DX12": {"feeder": {"worked": 1, "failed": 0}}}, "by_driver": "nonsense"}


class SharedResults(Isolated):
    def setUp(self):
        super().setUp()
        p = patch.dict(os.environ)
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop("DLSS5_AIO_OFFLINE", None)
        community._CACHED = None
        self.addCleanup(setattr, community, "_CACHED", None)

    def fetch(self, answer, **kw):
        asked = []

        def text(url, *a):
            asked.append(url)
            if isinstance(answer, Exception):
                raise answer
            return answer
        with patch.object(net, "fetch_text", text):
            return community.fetch(**kw), asked

    def test_feed_is_reduced_to_the_types_the_page_uses_and_cached(self):
        data, asked = self.fetch(json.dumps(FEED).encode())
        self.assertEqual(asked, [community.FEED_URL])
        entry = data["games"]["game.exe"]
        self.assertEqual(entry["routes"], {"feeder": {"worked": 2, "failed": 0}})
        self.assertEqual((entry["drivers"], entry["settings"]), ({}, {"feeder": {"runs": 1}}))
        self.assertNotIn("broken.exe", data["games"])
        self.assertNotIn("by_driver", data)
        self.assertEqual(community.cached(), data)
        again, asked = self.fetch(OSError("must not be asked"))     # fresh on disk
        self.assertEqual((again, asked), (data, []))

    def test_turned_off_neither_asks_nor_shows_the_copy_on_disk(self):
        self.fetch(json.dumps(FEED).encode())
        prefs.set_("shared_results", False)
        self.assertEqual(self.fetch(json.dumps(FEED).encode(), force=True), ({}, []))
        self.assertEqual(community.cached(), {})

    def test_offline_and_failure_answer_from_disk_and_never_raise(self):
        data, _ = self.fetch(json.dumps(FEED).encode())
        for bad in (OSError("down"), b"[1, 2]", b"{\"games\": 4}", b"\xff\xfe", b"[" * 100000):
            with self.subTest(bad=str(bad)[:20]):
                self.assertEqual(self.fetch(bad, force=True)[0], data)
        with patch.dict(os.environ, DLSS5_AIO_OFFLINE="1"):
            self.assertEqual(self.fetch(b"", force=True), (data, []))
        community._cache().write_bytes(b"{")
        self.assertEqual(self.fetch(OSError("down"), force=True)[0], {})


class Files(Isolated):
    def zipped(self, members):
        path = self.root / "fixture.zip"
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            for name, data in members:
                z.writestr(name, data)
        return path

    def test_replace_bytes_keeps_the_old_file_when_the_check_or_the_disk_says_no(self):
        target = self.root / "file.bin"
        target.write_bytes(b"old")

        def no():
            raise OSError("changed")
        with self.assertRaises(OSError):
            net.replace_bytes(target, b"new", check=no)
        with patch.object(net.os, "replace", side_effect=PermissionError("in use")), self.assertRaises(OSError):
            net.replace_bytes(target, b"new")
        self.assertEqual([p.name for p in self.root.glob("file.bin*")], ["file.bin"])
        self.assertEqual(target.read_bytes(), b"old")
        net.replace_bytes(target, b"new")
        self.assertEqual(target.read_bytes(), b"new")

    def test_unzip_inside_is_bounded_and_refuses_before_the_first_write(self):
        out = self.root / "out"
        for members in ([("ok.txt", b"1"), ("../evil.txt", b"2")], [("ok.txt", b"1"), ("C:/evil.txt", b"2")]):
            with self.assertRaises(net.OutsideError):
                net.unzip_inside(self.zipped(members), out)
        with patch.object(net, "MAX_UNPACKED", 10), self.assertRaises(Exception):
            net.unzip_inside(self.zipped([("big.bin", b"0" * 64)]), out)
        self.assertFalse(out.exists())
        net.unzip_inside(self.zipped([("a/b.txt", b"1"), ("c.txt", b"2")]), out)
        self.assertEqual(sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()),
                         ["a/b.txt", "c.txt"])

    def test_uplift_falls_back_to_the_url_its_cached_zip_came_from(self):
        cache = net.cache_dir()
        name = "GITC-Uplift-1.2.3.zip"
        (cache / name).write_bytes(b"zip")
        with patch.object(sources, "_json", side_effect=OSError("offline")):
            with patch.object(net, "cached_url", return_value=""), self.assertRaises(RuntimeError):
                sources.resolve_uplift()
            url = f"https://github.com/o/r/releases/download/v1.2.3/{name}"
            with patch.object(net, "cached_url", return_value=url):
                self.assertEqual(sources.resolve_uplift(), ("v1.2.3", url, ""))

    def test_requests_name_this_app_and_this_version(self):
        self.assertIn(f"dlss5-aio/{update.VERSION}", str(sources.UA))


class Settings(Isolated):
    def test_launch_arguments_from_many_threads_are_all_kept(self):
        games = [self.root / f"g{i}" for i in range(12)]
        workers = [threading.Thread(target=prefs.set_launch_args, args=(g, f"-windowed {i}"))
                   for i, g in enumerate(games)]
        workers += [threading.Thread(target=dlssupdate.set_held, args=(self.game(f"h{i}"), True)) for i in range(6)]
        for w in workers:
            w.start()
        for w in workers:
            w.join()
        self.assertEqual([prefs.launch_args(g) for g in games], [f"-windowed {i}" for i in range(12)])
        self.assertTrue(all(dlssupdate.held(self.game(f"h{i}")) for i in range(6)))
        dlssupdate.set_held(self.game("h0"), False)
        self.assertFalse(dlssupdate.held(self.game("h0")))

    def test_settings_code_refusals_name_this_app(self):
        self.assertIn("DLSS 5 AIO", setcode.NEWER)
        self.assertNotIn("Autopilot", setcode.NEWER + setcode.OUT_OF_RANGE)


LOCALCONFIG = ('"UserLocalConfigStore"\n{\n\t"Software"\n\t{\n\t\t"Valve"\n\t\t{\n\t\t\t"Steam"\n\t\t\t{\n'
               '\t\t\t\t"apps"\n\t\t\t\t{\n\t\t\t\t\t"123"\n\t\t\t\t\t{\n\t\t\t\t\t\t"LastPlayed"\t\t"1"\n'
               '\t\t\t\t\t}\n\t\t\t\t}\n\t\t\t}\n\t\t}\n\t}\n}\n')


class Steam(Isolated):
    def steam_game(self):
        apps = self.root / "lib" / "steamapps"
        folder = apps / "common" / "Some Game"
        folder.mkdir(parents=True)
        (apps / "appmanifest_9.acf").write_text('"AppState"{"appid" "9" "installdir" "Other"}')
        (apps / "appmanifest_123.acf").write_text('"AppState"\n{\n"appid"\t"123"\n"installdir"\t"some game"\n}')
        return SimpleNamespace(name="Some Game", folder=folder, install_dir=folder, exe=folder / "game.exe")

    def test_a_steam_game_gets_its_options_with_the_first_file_kept(self):
        g = self.steam_game()
        self.assertEqual(autopilot.steam_appid(g), "123")
        self.assertEqual(autopilot.steam_appid(self.game("elsewhere")), "")
        prefs.set_launch_args(g.install_dir, '-dx12 -name "a b"')
        vdf = self.root / "shortcuts.vdf"
        config = self.root / autopilot.LOCALCONFIG
        config.write_bytes(LOCALCONFIG.encode())
        self.assertFalse(autopilot.steam_shortcut(vdf, g, running=True)[0])
        self.assertEqual(config.read_bytes(), LOCALCONFIG.encode())
        ok, words = autopilot.steam_shortcut(vdf, g, running=False)
        self.assertTrue(ok, words)
        self.assertFalse(vdf.exists())                  # never a second copy of a Steam game
        self.assertIn('"LaunchOptions"\t\t"-dx12 -name \\"a b\\""', config.read_text())
        kept = config.with_name(config.name + autopilot.SHORTCUTS_BACKUP)
        self.assertEqual(kept.read_bytes(), LOCALCONFIG.encode())
        prefs.set_launch_args(g.install_dir, "-dx11")
        self.assertTrue(autopilot.steam_shortcut(vdf, g, running=False)[0])
        self.assertEqual(kept.read_bytes(), LOCALCONFIG.encode())    # the first one, not the last

    def test_nothing_is_written_when_the_copy_fails_or_steam_wrote_meanwhile(self):
        g = self.game("Loose")
        vdf = self.root / "shortcuts.vdf"
        self.assertTrue(autopilot.steam_shortcut(vdf, g, running=False)[0])
        before = vdf.read_bytes()
        prefs.set_launch_args(g.install_dir, "-windowed")
        real = net.replace_bytes

        def no_copy(path, data, check=None):
            if path.name.endswith(autopilot.SHORTCUTS_BACKUP):
                raise PermissionError("read only")
            return real(path, data, check)
        with patch.object(net, "replace_bytes", no_copy):
            self.assertFalse(autopilot.steam_shortcut(vdf, g, running=False)[0])
        self.assertEqual(vdf.read_bytes(), before)

        def steam_closes(path, data, check=None):
            if path == vdf:
                vdf.write_bytes(before + b"\x08")
            return real(path, data, check)
        with patch.object(net, "replace_bytes", steam_closes):
            self.assertFalse(autopilot.steam_shortcut(vdf, g, running=False)[0])
        self.assertEqual(vdf.read_bytes(), before + b"\x08")
        self.assertEqual(list(self.root.glob("*.aio-part")), [])


class Benchmark(Isolated):
    def test_request_and_cancel_touch_one_file_under_the_games_lock(self):
        g = self.game()
        since = benchmark.request(g.folder, g.exe, seconds=60, now=1000)
        self.assertEqual(since, 1000)
        self.assertEqual(benchmark.parse_request((g.folder / benchmark.REQUEST).read_text()), (60, 1000))
        self.assertTrue(benchmark.cancel(g.folder, g.exe))
        self.assertFalse(benchmark.cancel(g.folder, g.exe))
        (g.folder / benchmark.REQUEST).write_text("someone's notes")
        self.assertFalse(benchmark.cancel(g.folder, g.exe))
        self.assertTrue((g.folder / benchmark.REQUEST).exists())

    def test_a_missing_folder_is_not_made_and_a_busy_game_is_said(self):
        gone = self.root / "gone"
        with self.assertRaises(benchmark.BenchError):
            benchmark.request(gone, None)
        self.assertFalse(gone.exists())
        g = self.game()
        entered, leave, said = threading.Event(), threading.Event(), []

        def holder():
            with gamelock.locked(g.folder):
                entered.set()
                leave.wait(10)
        t = threading.Thread(target=holder)
        t.start()
        self.assertTrue(entered.wait(5))
        try:
            benchmark.request(g.folder, g.exe)
        except benchmark.BenchError as e:
            said.append(str(e))
        finally:
            leave.set()
            t.join()
        self.assertEqual(len(said), 1)
        self.assertFalse((g.folder / benchmark.REQUEST).exists())


class Detection(Isolated):
    def test_a_games_own_nr_runtime_beside_any_streamline_part_is_built_in(self):
        g = self.game()
        (g.folder / dlss.NR_RUNTIME).write_bytes(b"x")
        with patch.object(dlss, "_games_nr_runtime", return_value=True):
            self.assertEqual(dlss.built_in_nr(g.folder, g.folder, []), [])
            (g.folder / "sl.reflex.dll").write_bytes(b"x")
            self.assertEqual(dlss.built_in_nr(g.folder, g.folder, []), [dlss.NR_RUNTIME])


class Reports(Isolated):
    def test_the_zip_holds_filtered_logs(self):
        g = self.game("Secret Game")
        home = str(Path.home())
        from core import diagnose
        (g.folder / diagnose.RESHADE_LOG).write_text(
            f"loaded {g.folder}\\x.dll and {home}\\Documents\\y.ini runtime 310.8.0.0 peer 192.168.1.20\n", encoding="utf8")
        with patch.object(reportout, "reports_dir", return_value=self.root / "reports"):
            saved = reportout.save_zip("body", g.folder, "Secret Game")
        with zipfile.ZipFile(saved) as z:
            text = z.read(diagnose.RESHADE_LOG).decode()
        self.assertNotIn(home.lower(), text.lower())
        self.assertNotIn("192.168.1.20", text)
        self.assertIn("310.8.0.0", text)
        self.assertEqual([p.suffix for p in (self.root / "reports").iterdir()], [".zip"])

    def test_a_runtime_version_is_not_an_address(self):
        self.assertIn("310.9.16.0", public_text("dlssnr 310.9.16.0", ()))
        self.assertNotIn("10.0.0.5", public_text("peer 10.0.0.5", ()))
        for line in ("libxess.dll 2.0.2.68", "nvngx_dlss.dll 3.7.20.0", "Intel XeSS super resolution  1.3.0.9 -> 2.0.2.68",
                     "version 1.3.1.78"):
            self.assertEqual(public_text(line, ()), line)
        for line in ("connected to 8.8.8.8", "nvngx_dlss.dll from 93.184.216.34:443", "peer 9.9.9.9 -> closed",
                     "dlss https://1.1.1.1/a.dll", "libxess.dll 192.168.1.20"):
            self.assertIn("<ip>", public_text(line, ()), line)

    def test_a_password_typed_as_a_launch_option_stays_here(self):
        said = public_text("game.exe -login bob -password hunter2 --token=abc -windowed -user", ())
        for word in ("bob", "hunter2", "abc"):
            self.assertNotIn(word, said)
        self.assertIn("-windowed -user", said)
        from core import prefs
        with patch.object(prefs, "load", return_value={"launch_args": {"a game": "-password hunter2"}, "x": 1}), \
                patch.object(log, "debug_enabled", return_value=True), patch.object(log, "write") as wrote:
            log.start("0")
        said = " ".join(str(call.args[0]) for call in wrote.call_args_list)
        self.assertIn("set for 1", said)
        self.assertNotIn("hunter2", said)

    def test_four_megabytes_of_log_are_filtered_in_reasonable_time(self):
        line = "12:00:00 [ab12] | INFO | loaded C:\\Users\\someone\\Games\\bin\\nvngx_dlssnr.dll 310.8.0.0\n"
        start = time.monotonic()
        out = public_text(line * (4 * 1024 * 1024 // len(line)), ())
        self.assertLess(time.monotonic() - start, 20)
        self.assertIsNone(re.search(r"Users\\someone", out))


@unittest.skipUnless(os.name == "nt", "Windows version API")
class RuntimeUnderAnInstall(Isolated):
    """runtimes page update -> DLSS 5 install over it -> restore -> uninstall."""

    def setUp(self):
        super().setUp()
        folder = self.root / "Two Writers"
        folder.mkdir()
        self.sr = folder / "nvngx_dlss.dll"
        self.sr.write_bytes(dll("3.7.20", size=8192) + b"the game's own")
        (folder / "Game.exe").write_bytes(dll("1.0.0", size=8192))
        self.own = self.sr.read_bytes()
        self.target = games.Game("Two Writers", folder, folder / "Game.exe", 64, "DX12")
        self.backup = self.sr.with_name(self.sr.name + installer.BACKUP_SUFFIX)
        dlss.forget_walk()
        for obj, name, value in ((dlssupdate.watch, "from_folder", lambda *a, **k: []),
                                 (dlssupdate.runtimecatalog, "resolve", self.build)):
            p = patch.object(obj, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.assertEqual(dlssupdate.update(self.target, catalog=self.catalog("310.9.1")).error, "")
        self.install("310.10.0")

    def catalog(self, version):
        return {"dlss": [{"label": f"{version} (NVIDIA SDK)", "version": version,
                          "url": f"https://example.invalid/{version}/nvngx_dlss.dll", "raw": True}]}

    def build(self, build, family, progress=None):
        path = self.root / f"build-{build['version']}.dll"
        path.write_bytes(dll(build["version"], size=8192))
        return path

    def install(self, version):
        """What an install that swaps the game's DLSS writes, through its own recorded writer."""
        rep = installer.Report()
        installer._copy(self.build({"version": version}, "dlss"), self.sr, rep, self.target.install_dir)
        opt = installer.Options(path=dlss.OPTI, native_dlss=True, keep_game_dlss=False)
        installer._write_manifest(self.target.install_dir, self.target, opt, rep, "dxgi.dll",
                                  installer.BETA, complete=True)
        self.assertEqual(pe.file_version(self.backup), "310.9.1")

    def test_uninstall_after_the_restore_puts_the_games_own_back(self):
        rep = dlssupdate.restore(self.target)
        self.assertEqual(rep.error, "")
        self.assertEqual(self.backup.read_bytes(), self.own)
        self.assertEqual(pe.file_version(self.sr), "310.10.0")
        installer.uninstall(self.target, on_log=lambda s: None)
        self.assertEqual(self.sr.read_bytes(), self.own)
        self.assertFalse(self.backup.exists())
        self.assertFalse((self.target.install_dir / installer.MANIFEST).exists())

    def test_a_refused_move_leaves_record_and_backups_as_they_were(self):
        record = self.target.install_dir / installer.MANIFEST
        before = record.read_text(encoding="utf8")
        real = os.replace

        def refuse(src, dst):
            if Path(dst) == self.backup:
                raise PermissionError(13, "held open")
            return real(src, dst)
        with patch.object(dlssupdate.os, "replace", refuse):
            rep = dlssupdate.restore(self.target)
        self.assertIn("Nothing was changed", rep.error)
        self.assertEqual(json.loads(record.read_text(encoding="utf8")), json.loads(before))
        self.assertEqual(pe.file_version(self.backup), "310.9.1")
        self.assertEqual(dlssupdate.restore(self.target).error, "")
        installer.uninstall(self.target, on_log=lambda s: None)
        self.assertEqual(self.sr.read_bytes(), self.own)


if __name__ == "__main__":
    unittest.main()
