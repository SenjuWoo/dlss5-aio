"""An install that fails leaves the one before it, and the checks made before
the first change: anti-cheat, running programs, whose file is whose."""
from __future__ import annotations

import _winapi
import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_aio_m_install_bench as bench  # noqa: E402
from core import (anticheat, dlss, emulators, games, gpupref, installer, ledger, mfg, net,  # noqa: E402
                  optiscaler, prefs, sources, systools, vulkan, watch)
import dlss5_aio as entry  # noqa: E402

OPT = installer.Options
OWN = b"MZ the game's own" + bytes(1 << 20)
CUT = (installer.InstallError, net.WrongContent)
NATIVE = OPT(path=dlss.NATIVE, native_dlss=True)
FEEDER = OPT(path=dlss.FEEDER)
OPTI = OPT(path=dlss.OPTI, native_dlss=True)
BRIDGE = OPT(path=dlss.BRIDGE, native_dlss=True)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Bench(bench.Bench):
    def setUp(self):
        super().setUp()
        self.fail_at, self.requests, self.on_fail = 0, 0, None

    def _request(self):
        """One request to a publisher; the one numbered `fail_at` is cut off."""
        self.requests += 1
        if self.requests == self.fail_at:
            if self.on_fail:
                self.on_fail()
            raise net.WrongContent("the connection was cut off")

    def _download(self, *args, **kwargs):
        self._request()
        return super()._download(*args, **kwargs)

    def _fetch_text(self, *args, **kwargs):
        self._request()
        return super()._fetch_text(*args, **kwargs)

    def install(self, game, opt, fail_at=0, **kwargs):
        from dataclasses import replace
        self.requests, self.fail_at = 0, fail_at
        try:
            return installer.install(game, replace(opt), **kwargs)
        finally:
            self.fail_at = 0

    @staticmethod
    def dated(game) -> dict:
        """What snap() says and when each file was written."""
        root = Path(game.folder)
        return {k: (v, (root / k).stat().st_mtime_ns if v else 0) for k, v in Bench.snap(game).items()}

    def unchanged(self, before, game):
        now = self.dated(game)
        self.assertEqual([], sorted(k for k in before.keys() | now.keys() if before.get(k) != now.get(k)))

    def set_up(self, opt, **kwargs):
        """A game with an install the person has played with and changed."""
        game = self.make_game(**kwargs)
        root = Path(game.folder)
        for name in kwargs.get("files", {}):
            (root / name).chmod(stat.S_IREAD)
        start = self.snap(game)
        self.install(game, opt)
        bench.write(root / "ReShade.log", b"runtime log")
        if (root / "ReShade.ini").is_file():
            with (root / "ReShade.ini").open("ab") as f:
                f.write(b"\r\n[MINE]\r\nKey=1\r\n")
        return game, start

    def failures(self, game, opt, before, outside=lambda: None):
        """Fail every request the install makes, one after another; then let
        it finish. Returns how many there were. `outside` reads what an
        install changes besides the folder."""
        was = outside()
        for at in range(1, 60):
            try:
                self.install(game, opt, fail_at=at)
            except Exception as e:
                with self.subTest(route=opt.path, request=at):
                    self.unchanged(before, game)
                    self.assertEqual(was, outside())
                    if isinstance(e, installer.InstallError):
                        self.assertTrue(str(e).startswith(installer.PUT_BACK_HEAD + " as it was."), str(e))
                    self.assertEqual(prefs.installs(), [str(game.folder)])
            else:
                return at - 1
        self.fail("the install never finished")


class FailedInstall(Bench):
    def test_a_failed_download_leaves_the_route_before_it_at_every_step(self):
        for name, old, new in (("one", NATIVE, FEEDER), ("two", FEEDER, OPTI), ("three", OPTI, BRIDGE)):
            game, start = self.set_up(old, name=name, files={"nvngx_dlssnr.dll": OWN})
            prefs.set_("installs", [str(game.folder)])
            made = self.failures(game, new, self.dated(game))
            self.assertGreater(made, 1)
            self.assertFalse((Path(game.folder) / installer.KEPT_DIR).exists())
            self.assertEqual(json.loads((Path(game.folder) / installer.MANIFEST).read_text("utf8"))["path"], new.path)
            installer.uninstall(game)
            after = self.snap(game)
            self.same(start, after, *(k for k in after if installer.DISPLACED_SUFFIX in k), msg=name)

    def test_a_failed_download_leaves_the_same_route_as_it_was(self):
        game, start = self.set_up(NATIVE, files={"nvngx_dlssnr.dll": OWN})
        root = Path(game.folder)
        # an older build than the one the next install brings
        self.install(game, OPT(path=dlss.NATIVE, native_dlss=True, dlssnr="310.8.0"))
        self.assertGreater(self.failures(game, NATIVE, self.dated(game)), 1)
        self.assertNotIn(b"310.8.0", (root / "nvngx_dlssnr.dll").read_bytes())
        installer.uninstall(game)
        after = self.snap(game)
        self.same(start, after, *(k for k in after if installer.DISPLACED_SUFFIX in k))

    def test_a_failed_write_and_a_step_outside_the_handlers_do_the_same(self):
        game, _start = self.set_up(NATIVE)
        before = self.dated(game)
        writes = len(self.writes(self.set_up(NATIVE, name="count")[0], lambda: self.install(
            games.Game("Fixture", self.base / "count", exe=self.base / "count" / "Game.exe", bitness=64, api="DX11"),
            FEEDER)))
        for at in (1, 2, writes // 2, writes):
            for error in (OSError(28, "No space left on device"), PermissionError(13, "in use"), KeyboardInterrupt()):
                with self.subTest(write=at, error=type(error).__name__):
                    with self.assertRaises((installer.InstallError, type(error))):
                        self.writes(game, lambda: self.install(game, FEEDER), at, error)
                    self.unchanged(before, game)
        for step in ("_verify_written", "_sideline", "_set_gpu_pref"):
            with self.subTest(step=step), patch.object(installer, step, side_effect=OSError("later")):
                with self.assertRaises(OSError):
                    self.install(game, FEEDER)
                self.unchanged(before, game)

    def test_a_drive_without_hard_links_keeps_copies(self):
        game, _start = self.set_up(NATIVE)
        with patch.object(installer.os, "link", side_effect=OSError(1, "not supported")):
            self.assertGreater(self.failures(game, FEEDER, self.dated(game)), 1)

    def test_no_copy_no_change(self):
        game, _start = self.set_up(NATIVE)
        before = self.dated(game)
        with patch.object(installer, "_second_name", side_effect=OSError(28, "No space left on device")):
            with self.assertRaises(installer.InstallError):
                self.install(game, FEEDER)
        self.unchanged(before, game)

    def test_after_a_crash_the_next_attempt_starts_from_the_install_before(self):
        game, start = self.set_up(NATIVE)
        before, root = self.dated(game), Path(game.folder)
        for at in (1, 2, 5, 9):
            for then in ("install", "uninstall"):
                with self.subTest(write=at, then=then):
                    # the process ends: nothing of install() runs any more
                    with patch.object(installer, "_put_previous_back", return_value=""), \
                            self.assertRaises(bench.Crash):
                        self.writes(game, lambda: self.install(game, FEEDER), at, bench.Crash())
                    self.assertTrue((root / installer.KEPT_DIR / installer.KEPT_INDEX).is_file())
                    if then == "install":
                        with self.assertRaises(CUT):
                            self.install(game, FEEDER, fail_at=1)
                        self.unchanged(before, game)
                        continue
                    installer.uninstall(game)
                    after = self.snap(game)
                    aside = [k for k in after if installer.DISPLACED_SUFFIX in k]
                    self.same(start, after, *aside)
                    for k in aside:
                        (root / k).unlink()
                    self.install(game, NATIVE)          # and set up again for the next round
                    bench.write(root / "ReShade.log", b"runtime log")
                    before = self.dated(game)

    def test_a_copy_left_behind_by_a_finished_install_is_dropped(self):
        game, _start = self.set_up(NATIVE)
        root = Path(game.folder)
        with patch.object(installer, "_drop_kept"):
            self.install(game, FEEDER)
        self.assertTrue((root / installer.KEPT_DIR).is_dir())
        self.install(game, FEEDER)
        self.assertFalse((root / installer.KEPT_DIR).exists())
        self.assertEqual(installer._previous_route(root), dlss.FEEDER)

    def half_replaced(self, name):
        """An install stopped half way over another that had moved a file of
        the player's away, and somebody else has the index of the kept one open."""
        game = self.make_game(name, api="DX12", files={"nvngx.dll": b"MZ the player's own"})
        start, root = self.snap(game), Path(game.folder)
        self.install(game, OPTI)
        self.assertFalse((root / "nvngx.dll").exists())
        with patch.object(installer, "_put_previous_back", return_value=""), self.assertRaises(CUT):
            self.install(game, FEEDER, fail_at=4)
        self.enterContext(patch.object(installer.time, "sleep"))
        return game, start, (root / installer.KEPT_DIR / installer.KEPT_INDEX).open("rb")

    def test_an_install_put_back_once_is_not_put_back_again(self):
        """The next uninstall took the old install for one that still has to
        go back, and deleted the player's own file."""
        game, start, scanner = self.half_replaced("held")
        with scanner, self.assertRaisesRegex(installer.InstallError, installer.PUT_BACK_STUCK):
            installer.uninstall(game)
        installer.uninstall(game)
        self.same(start, self.snap(game))
        self.assertFalse(game.installed)

    def test_a_copy_that_could_not_be_dropped_is_known_to_be_spent(self):
        """As a run that ended between putting it back and dropping it leaves it."""
        game, start, scanner = self.half_replaced("spent")
        drop, root = installer._drop_kept, Path(game.folder)
        with scanner, patch.object(installer, "_drop_kept", lambda r: drop(r) or True):
            installer.uninstall(game)
            self.assertTrue((root / installer.KEPT_DIR / installer.KEPT_INDEX).is_file())
            self.assertIsNone(installer._kept(root))
            self.assertFalse(game.installed)        # the window offers no uninstall for an index alone
        self.assertEqual(installer.uninstall(game), [])
        self.assertFalse((root / installer.KEPT_DIR).exists())
        self.same(start, self.snap(game))
        with self.assertRaisesRegex(installer.InstallError, "No install record"):
            installer.uninstall(game)

    def test_an_original_without_its_backup_is_never_deleted(self):
        game, _start, scanner = self.half_replaced("only copy")
        scanner.close()
        root = Path(game.folder)
        data = installer._kept(root)
        number = next(n for n, r in enumerate(data["files"]) if r["name"] == "nvngx.dll" + installer.BACKUP_SUFFIX)
        (root / installer.KEPT_DIR / str(number)).unlink()
        self.assertEqual((root / "nvngx.dll").read_bytes(), b"MZ the player's own")
        installer._put_previous_back(game, root, lambda s: None)
        self.assertEqual((root / "nvngx.dll").read_bytes(), b"MZ the player's own")

    def test_a_file_in_use_is_said_and_finished_later(self):
        game, _start = self.set_up(NATIVE)
        before, root, held = self.dated(game), Path(game.folder), []
        made = self.requests_of(FEEDER)
        self.on_fail = lambda: held.append((root / installer.FEEDER_ADDON64).open("rb"))
        with self.assertRaises(installer.InstallError) as got:
            self.install(game, FEEDER, fail_at=made)
        self.assertTrue(str(got.exception).startswith(installer.PUT_BACK_STUCK), str(got.exception))
        self.assertIn("cut off", installer.cause_of(got.exception))
        self.assertTrue((root / installer.KEPT_DIR).is_dir())
        self.on_fail = None
        held[0].close()
        with self.assertRaises(CUT):
            self.install(game, FEEDER, fail_at=1)
        self.unchanged(before, game)

    def closed(self, name, times):
        """While the previous install is put back, `name` cannot be replaced
        the first `times` times. Nobody waits for that; what a real scanner
        holds on this PC is still waited for."""
        real, back, wait, tries, now = os.replace, installer._restore_kept, installer.time.sleep, [], [False]

        def replace(src, dst):
            now[0] = installer.KEPT_DIR in str(src) and Path(dst).name == name and len(tries) < times
            if now[0]:
                tries.append(1)
                raise PermissionError(13, "in use")
            return real(src, dst)

        def restore(*args):
            with patch.object(os, "replace", replace), \
                    patch.object(installer.time, "sleep", lambda s: None if now[0] else wait(s)):
                return back(*args)
        return patch.object(installer, "_restore_kept", restore)

    def test_a_scanner_that_holds_a_file_for_a_moment_costs_nothing(self):
        game, _start = self.set_up(NATIVE)
        before = self.dated(game)
        with self.closed("dxgi.dll", 2), self.assertRaises(CUT):
            self.install(game, FEEDER, fail_at=4)
        self.unchanged(before, game)

    def test_the_games_own_file_survives_a_put_back_that_stops_anywhere(self):
        own = "nvngx_dlssnr.dll"
        for n, name in enumerate((installer.MANIFEST, own + installer.BACKUP_SUFFIX, own, "dxgi.dll")):
            for then in ("uninstall", "install"):
                with self.subTest(closed=name, then=then):
                    game, start = self.set_up(NATIVE, name=f"{then}{n}", files={own: b"MZ the game's own"})
                    root, before = Path(game.folder), self.dated(game)
                    with self.closed(name, 99), \
                            self.assertRaisesRegex(installer.InstallError, installer.PUT_BACK_STUCK):
                        self.install(game, FEEDER, fail_at=4)
                    # in the folder itself, not only among the kept files
                    self.assertIn(b"MZ the game's own", [p.read_bytes() for p in root.glob(own + "*")])
                    if then == "install":
                        with self.assertRaises(CUT):
                            self.install(game, FEEDER, fail_at=1)
                        self.unchanged(before, game)
                    installer.uninstall(game)
                    after = self.snap(game)
                    self.same(start, after, *(k for k in after if installer.DISPLACED_SUFFIX in k))

    def test_a_full_drive_has_room_to_put_it_back(self):
        game, _start = self.set_up(NATIVE)
        before, back = self.dated(game), installer._restore_kept
        full = OSError(28, "No space left on device")

        def restore(*args):
            with patch.object(shutil, "copy2", side_effect=full), patch.object(os, "link", side_effect=full):
                return back(*args)
        with patch.object(installer, "_restore_kept", restore), \
                self.assertRaises(CUT):
            self.install(game, FEEDER, fail_at=4)
        self.unchanged(before, game)

    def test_what_was_changed_between_two_tries_is_newer_not_lost(self):
        game, _start = self.set_up(NATIVE)
        root = Path(game.folder)
        with self.closed("dxgi.dll", 99), self.assertRaisesRegex(installer.InstallError, installer.PUT_BACK_STUCK):
            self.install(game, FEEDER, fail_at=4)
        bench.write(root / "ReShade.ini", b"[MINE]\r\nKey=2\r\n")      # played in between
        said = []
        with self.assertRaises(CUT):
            self.install(game, BRIDGE, fail_at=1, on_log=said.append)
        self.assertEqual([line for line in said if "put back, without" in line], [])
        self.assertEqual((root / "ReShade.ini").read_bytes(), b"[MINE]\r\nKey=2\r\n")
        self.assertFalse((root / installer.KEPT_DIR).exists())

    def requests_of(self, opt) -> int:
        game = self.make_game(name="counted")
        self.install(game, opt)
        prefs.drop_install(game.folder)
        return self.requests

    def test_layers_and_the_graphics_setting_come_back_too(self):
        backend = gpupref.Memory()
        self.start(patch.object(gpupref, "backend", backend))
        self.start(patch.object(gpupref, "hybrid", lambda: True))
        game, start = self.set_up(NATIVE, api="Vulkan")

        def outside():
            return backend.get(str(game.exe)), len(self.registry.layers("HKCU")), prefs.vulkan_games()

        installed = ("GpuPreference=2;", 1, [str(game.folder)])
        self.assertEqual(outside(), installed)
        self.assertGreater(self.failures(game, FEEDER, self.dated(game), outside), 1)
        self.assertEqual(outside(), installed)
        installer.uninstall(game)
        self.assertEqual(outside(), (None, 0, []))
        after = self.snap(game)
        self.same(start, after, *(k for k in after if installer.DISPLACED_SUFFIX in k))

    def test_a_layer_the_new_install_does_not_use_is_given_up(self):
        game, _start = self.set_up(OPT(path=dlss.NATIVE, native_dlss=True, vr=True))
        self.assertEqual(len(prefs.openxr_games()), 1)
        with self.assertRaises(CUT):
            self.install(game, FEEDER, fail_at=1)
        self.assertEqual(len(prefs.openxr_games()), 1)
        self.install(game, FEEDER)
        self.assertEqual((prefs.openxr_games(), self.registry.layers("HKCU")), ([], []))

    def test_the_layer_for_all_users_goes_with_the_last_install_that_used_it(self):
        self.registry.admin = self.elevated = True
        game = self.make_game(api="Vulkan")
        self.install(game, NATIVE)
        self.assertTrue(self.registry.layers("HKLM"))
        self.install(game, OPTI)
        self.assertEqual((self.registry.layers("HKCU"), self.registry.layers("HKLM")), ([], []))

    def test_the_history_has_one_line_for_each_thing_the_person_did(self):
        game = self.make_game()
        self.install(game, NATIVE)
        with self.assertRaises(CUT):
            self.install(game, FEEDER, fail_at=1)
        self.install(game, FEEDER)
        installer.uninstall(game)
        lines = [(r["kind"], r["game"]) for r in ledger.history()]
        self.assertEqual(lines, [("undo", "Fixture"), ("install", "Fixture"), ("install", "Fixture")])


class BeforeTheFirstChange(Bench):
    def test_an_anti_cheat_is_refused_unless_allowed(self):
        game = self.make_game()
        self.install(game, NATIVE)
        bench.write(Path(game.folder) / "EasyAntiCheat" / "EasyAntiCheat.sys", b"MZ")
        before, lines = self.snap(game), []
        with self.assertRaisesRegex(installer.InstallError, "Easy Anti-Cheat.*--allow-anticheat"):
            self.install(game, FEEDER)
        self.assertEqual(before, self.snap(game))
        rep = self.install(game, OPT(path=dlss.FEEDER, allow_anticheat=True), on_log=lines.append)
        self.assertTrue([x for x in lines if "installing anyway" in x and "Easy Anti-Cheat" in x])
        self.assertTrue([x for x in rep.warnings if "Easy Anti-Cheat" in x])
        # the next install asks again
        self.assertNotIn("allow_anticheat", (Path(game.folder) / installer.MANIFEST).read_text("utf8"))
        self.assertFalse(installer.options_from_manifest(Path(game.folder)).allow_anticheat)
        with self.assertRaisesRegex(installer.InstallError, "Easy Anti-Cheat"):
            installer.repair(game)
        installer.repair(game, allow_anticheat=True)

    def test_a_folder_that_could_not_be_read_is_not_a_clean_one(self):
        game = self.make_game()
        closed = anticheat.Finding([], [], unknown="Data: Access is denied")
        with patch.object(anticheat, "detect", return_value=closed):
            with self.assertRaisesRegex(installer.InstallError, "could not be checked.*Access is denied"):
                self.install(game, NATIVE)
            self.install(game, OPT(path=dlss.NATIVE, native_dlss=True, allow_anticheat=True))

    def command(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["DLSS5-AIO", *argv]), patch.object(entry, "_console"), \
                redirect_stdout(out), redirect_stderr(err):
            code = entry.main()
        return code, out.getvalue(), err.getvalue()

    def test_the_command_line_says_it_in_one_sentence(self):
        game = self.make_game()
        bench.write(Path(game.folder) / "EasyAntiCheat.exe", b"MZ")
        target, before = str(game.folder), self.snap(game)
        self.start(patch.object(games, "manual", lambda _t: game))
        self.start(patch.object(installer, "check_supported", lambda _g: (True, "")))
        code, _out, err = self.command(target, "--route", "feeder")
        self.assertEqual((code, self.snap(game)), (1, before))
        self.assertEqual(len([x for x in err.splitlines() if x.strip()]), 1, err)
        self.assertIn("--allow-anticheat", err)
        code, out, _err = self.command(target, "--route", "feeder", "--check")
        self.assertEqual((code, self.snap(game)), (1, before))
        self.assertIn("Easy Anti-Cheat", out)
        code, out, _err = self.command(target, "--route", "feeder", "--allow-anticheat")
        self.assertEqual(code, 0, _err)
        self.assertIn("installing anyway", out)

    def processes(self, *rows):
        rows = [watch.Proc(4, 0, "System")] + [watch.Proc(100 + n, 1, Path(p).name, str(p)) for n, p in enumerate(rows)]
        return patch.object(watch, "procs", lambda: rows)

    def test_any_program_of_the_game_folder_stops_every_change(self):
        game = self.make_game()
        self.install(game, FEEDER)
        root = Path(game.folder)
        before = self.snap(game)
        with self.processes(root / "bin" / "Launcher.exe"):
            for change in (lambda: self.install(game, FEEDER), lambda: self.install(game, NATIVE),
                           lambda: installer.uninstall(game),
                           lambda: installer.apply_tune(game, dlss.FEEDER, 75)):
                with self.assertRaisesRegex(installer.InstallError, "Launcher.exe is running"):
                    change()
            self.assertIn("Launcher.exe is running. Close the game first.",
                          installer.preview(game, FEEDER).blockers)
        self.assertEqual(before, self.snap(game))
        # another game of the same name and this tool itself do not count
        with self.processes(self.base / "other" / "Game.exe", sys.executable):
            self.assertEqual(installer.running_program(game), "")
        # the helper does: with its files open an uninstall stops half way
        with self.processes(root / installer.HOST_DIR / installer.FEEDER_HOST), \
                self.assertRaisesRegex(installer.InstallError, installer.FEEDER_HOST + " is running"):
            installer.uninstall(game)
        self.assertEqual(before, self.snap(game))
        self.running = {"game.exe"}             # one whose folder Windows does not tell
        with self.assertRaisesRegex(installer.InstallError, "Game.exe is running"):
            installer.uninstall(game)

    def test_without_a_list_of_programs_the_files_are_asked(self):
        game = self.make_game()
        self.install(game, NATIVE)
        with patch.object(watch, "procs", lambda: []):
            handle = _winapi.CreateFile(str(Path(game.folder) / "dxgi.dll"), _winapi.GENERIC_READ, 0, 0,
                                        _winapi.OPEN_EXISTING, 0, 0)
            try:
                with self.assertRaisesRegex(installer.InstallError, "dxgi.dll is in use"):
                    installer.uninstall(game)
            finally:
                _winapi.CloseHandle(handle)
            installer.uninstall(game)

    def test_no_program_is_started_to_see_what_runs(self):
        with patch.object(subprocess, "Popen", side_effect=AssertionError("started a program")):
            self.assertEqual(installer.running_program(self.make_game()), "")


class Tools(unittest.TestCase):
    def test_windows_own_tools_are_named_in_full(self):
        system = Path(systools.system_folder())
        self.assertEqual(Path(systools.system_tool("tasklist")), system / "tasklist.exe")
        self.assertEqual(Path(systools.system_tool("explorer.exe")).parent, system.parent)
        self.assertTrue(Path(systools.system_tool("powershell")).is_file())
        self.assertEqual(systools.system_tool("..\\not-there"), str(system / "not-there.exe"))
        self.assertEqual(optiscaler._tar_exe(), system / "tar.exe")

    def test_a_7z_exe_in_the_current_folder_is_not_7_zip(self):
        with tempfile.TemporaryDirectory(prefix="aio_7z_") as folder:
            for name in ("7z.exe", "7za.exe", "7zr.exe"):
                (Path(folder) / name).write_bytes(b"MZ")
            here = os.getcwd()
            os.chdir(folder)
            try:
                found = optiscaler._seven_zip()
                self.assertTrue(found is None or found.resolve().parent != Path(folder).resolve(), found)
                with patch.object(shutil, "which", lambda n: str(Path(folder) / (n + ".exe"))), \
                        patch.object(optiscaler, "_seven_zip_home", return_value=""):
                    found = optiscaler._seven_zip()
                    self.assertTrue(found is None or found.parent != Path(folder), found)
            finally:
                os.chdir(here)

    def test_the_last_entry_of_a_listing_may_end_without_a_value(self):
        listing = ("\nPath = OptiScaler.dll\nSize = 3\nFolder = -\nAttributes = A\nEncrypted = -\nBlock = 0\n\n"
                   "Path = empty.ini\nSize = 0\nFolder = -\nAttributes = A\nEncrypted = -\nBlock = \n\n")
        done = subprocess.CompletedProcess([], 0, listing, "")
        with patch.object(optiscaler, "_unpacker_output", return_value=done):
            optiscaler._preflight_7z(Path("7z.exe"), Path("a.7z"), Path("dest").absolute(), 0)

    def test_the_frame_generation_unlock_is_skipped_not_failed(self):
        gone = urllib.error.HTTPError(mfg.API, 404, "Not Found", None, None)
        self.addCleanup(gone.close)
        with patch.object(net, "json_get", side_effect=gone), self.assertRaises(mfg.ShapeChanged):
            mfg.resolve()
        self.assertIn("per_page=100", mfg.API)

    def test_a_changed_unlock_package_is_not_placed(self):
        url = next(u for u in sources.PINNED_SHA256 if f"/MFG-Unlocker/releases/download/{mfg.PIN_TAG}/" in u)
        with tempfile.TemporaryDirectory(prefix="aio_unlock_") as folder:
            game = Path(folder) / "game"
            game.mkdir()
            with patch.object(net, "CACHE", Path(folder) / "cache"), \
                    patch.object(net, "_transfer", lambda url, dest, *rest: rest[-1](sha(b"MZ other"), 8)), \
                    patch.object(mfg, "resolve", return_value=(mfg.PIN_TAG, url)), \
                    patch.object(mfg, "loader_name", return_value="version.dll"), \
                    self.assertRaises(net.HashMismatch):
                mfg.install(game, None)
            self.assertEqual(list(game.iterdir()), [])

    def test_a_latest_address_is_asked_again_and_the_cache_serves_offline(self):
        url, sent = "https://github.com/f/x/releases/latest/download/a.addon64", []

        def transfer(url, dest, *_rest):
            if not sent:
                raise net.WrongContent("offline")
            dest.write_bytes(sent[0])
            net._bind(dest, url, sha(sent[0]))
        with tempfile.TemporaryDirectory(prefix="aio_latest_") as folder, \
                patch.object(net, "CACHE", Path(folder)), patch.object(net, "_transfer", transfer):
            for data, want in ((b"MZ one", b"MZ one"), (b"MZ two", b"MZ two"), (None, b"MZ two")):
                sent[:] = [data] if data else []
                self.assertEqual(installer._fetch(url, "a.addon64", lambda *_: None).read_bytes(), want)


class PutBack(Bench):
    def record(self, game, files, **more):
        (Path(game.folder) / installer.MANIFEST).write_text(
            json.dumps({"version": 1, "path": dlss.NATIVE, "files": files, **more}), encoding="utf8")

    def test_an_emulator_backend_the_person_changed_does_not_hold_the_uninstall_up(self):
        game = self.make_game()
        start = self.snap(game)
        self.install(game, NATIVE)
        game.emu, lines = object(), []
        with patch.object(emulators, "restore_backend", side_effect=emulators.BackendChanged("changed since")):
            installer.uninstall(game, on_log=lines.append)
        self.same(start, self.snap(game))
        self.assertTrue([x for x in lines if "your own choice" in x])

    def test_an_old_record_without_checksums_can_be_uninstalled(self):
        game = self.make_game(api="Vulkan")
        root, start = Path(game.folder), self.snap(game)
        self.install(game, NATIVE)
        names = ["d3d11.dll", installer.FEEDER_ADDON64]
        bench.write(root / names[0], bench.RESHADE)
        bench.write(root / names[1], b"MZ old add-on")
        for name in [k for k in self.snap(game) if k not in start and k not in names]:
            shutil.rmtree(root / name, ignore_errors=True) if (root / name).is_dir() \
                else (root / name).unlink(missing_ok=True)
        bench.write(root / "notes.txt", b"whose?")
        self.record(game, [*names, "notes.txt"])
        with self.assertRaisesRegex(installer.InstallError, "incomplete.*notes.txt"):
            installer.uninstall(game)
        self.assertEqual((root / "notes.txt").read_bytes(), b"whose?")
        self.assertFalse([n for n in names if (root / n).exists()])
        self.assertEqual({p.read_bytes() for p in root.glob("*" + installer.DISPLACED_SUFFIX)},
                         {bench.RESHADE, b"MZ old add-on"})
        # the rest of the install is gone although the record stays
        self.assertEqual((prefs.installs(), prefs.vulkan_games(), self.registry.layers("HKCU")), ([], [], []))
        (root / "notes.txt").unlink()
        installer.uninstall(game)
        self.assertFalse((root / installer.MANIFEST).exists())

    def test_an_original_the_runtime_updater_hands_over_is_put_back(self):
        for crash in (False, True):
            with self.subTest(crash=crash):
                game = self.make_game(name=f"handover{crash}")
                root = Path(game.folder)
                rep = installer.Report(game_root=root)
                rep.checkpoint = lambda rep=rep, root=root, game=game: installer._write_manifest(
                    root, game, OPT(), rep, "", installer.STABLE, False)
                own = bench.write(root / "nvngx_dlss.dll", b"MZ updated")          # the updater was here
                installer._copy(bench.write(self.base / "ours.dll", b"MZ ours"), own, rep, root)
                backup = root / ("nvngx_dlss.dll" + installer.BACKUP_SUFFIX)
                older = bench.write(root / "nvngx_dlss.dll.updater", b"MZ the game's own")
                self.assertTrue(installer.hand_over_backup(root, backup, sha(b"MZ the game's own")))
                if not crash:
                    os.replace(older, backup)
                installer.uninstall(game)
                self.assertEqual(own.read_bytes(), b"MZ updated" if crash else b"MZ the game's own")
                self.assertFalse(installer.hand_over_backup(root, backup, sha(b"")))

    def test_an_original_keeps_its_date_and_its_mark(self):
        game = self.make_game()
        root = Path(game.folder)
        own = bench.write(root / "nvngx_dlss.dll", b"MZ the game's own")
        os.utime(own, (1_500_000_000, 1_500_000_000))
        own.chmod(stat.S_IREAD)
        rep = installer.Report(game_root=root)
        rep.checkpoint = lambda: installer._write_manifest(root, game, OPT(), rep, "", installer.STABLE, False)
        installer._copy(bench.write(self.base / "ours.dll", b"MZ ours"), own, rep, root)
        installer.uninstall(game)
        self.assertEqual((own.read_bytes(), own.stat().st_mtime), (b"MZ the game's own", 1_500_000_000))
        self.assertFalse(own.stat().st_mode & stat.S_IWRITE)

    def test_the_same_edit_is_set_aside_once(self):
        game = self.make_game()
        root = Path(game.folder)
        for _ in range(3):
            self.install(game, NATIVE)
            bench.write(root / "ReShade.ini", b"[GENERAL]\r\nMine=1\r\n")
            self.install(game, NATIVE)
            installer.uninstall(game)
        kept = {p.read_bytes() for p in root.glob("ReShade.ini" + installer.DISPLACED_SUFFIX + "*")}
        self.assertEqual(len(list(root.glob("ReShade.ini" + installer.DISPLACED_SUFFIX + "*"))), len(kept))
        self.assertIn(b"[GENERAL]\r\nMine=1\r\n", kept)

    def test_the_layer_goes_however_the_folder_is_spelled(self):
        for name, spell in (("Case", lambda p: Path(str(p).swapcase())), ("Link", self.junction)):
            with self.subTest(name):
                game = self.make_game(name=name, api="Vulkan")
                self.install(game, NATIVE)
                self.assertEqual(len(self.registry.layers("HKCU")), 1)
                other = spell(Path(game.folder))
                again = games.Game("Fixture", other, exe=other / "Game.exe", bitness=64, api="Vulkan")
                self.assertTrue(prefs.uses_layer("Vulkan", other))
                installer.uninstall(again)
                self.assertEqual((prefs.vulkan_games(), self.registry.layers("HKCU")), ([], []))

    def junction(self, folder: Path) -> Path:
        link = self.base / (folder.name + " link")
        _winapi.CreateJunction(str(folder), str(link))
        self.addCleanup(lambda: os.path.lexists(link) and os.rmdir(link))
        return link

    def test_a_deleted_game_gives_its_layer_up_and_an_absent_drive_does_not(self):
        game = self.make_game(api="Vulkan")
        self.install(game, NATIVE)
        away = self.base / "not here" / "Game"
        prefs.add_vulkan_game(away)
        installer.forget_lost_layers()
        self.assertEqual(prefs.vulkan_games(), [str(game.folder), str(away)])
        shutil.rmtree(game.folder)
        installer.forget_lost_layers()
        self.assertEqual((prefs.vulkan_games(), len(self.registry.layers("HKCU"))), ([str(away)], 1))
        prefs.drop_vulkan_game(away)
        prefs.add_vulkan_game(game.folder)
        installer.forget_lost_layers()
        self.assertEqual((prefs.vulkan_games(), self.registry.layers("HKCU")), ([], []))

    def test_the_layer_is_described_as_it_works(self):
        game = self.make_game(api="Vulkan")
        said = " ".join(installer.preview(game, NATIVE).outside)
        said += " ".join(self.install(game, NATIVE).notes) + installer.machine_leftover_text([vulkan.MANIFEST])
        self.assertNotIn("EVERY", said)
        self.assertEqual(said.count("ReShade.ini beside them"), 3)


if __name__ == "__main__":
    unittest.main()
