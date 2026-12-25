"""The way back: an uninstall or install that stopped half way, a game or a mod
that brought new files of its own, a game that moved, a record that is gone.
Whatever happened in between, the folder ends as the person had it."""
from __future__ import annotations

import _winapi
import json
import os
import shutil
import stat
import sys
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_aio_m_install_bench as bench  # noqa: E402
from core import (dlss, dlssupdate as du, games, gpupref, installer, mfg, net, optiscaler, ownfg, pe,  # noqa: E402
                  prefs, putback, reengine, refw, sources)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "_tools"))
from fake_pe import dll  # noqa: E402

OPT, Crash, write = installer.Options, bench.Crash, bench.write
NATIVE = OPT(path=dlss.NATIVE, native_dlss=True)
OPTI = OPT(path=dlss.OPTI, native_dlss=True)
FEEDER = OPT(path=dlss.FEEDER)
BRIDGE = OPT(path=dlss.BRIDGE, native_dlss=True)
FOVEATED = OPT(path=dlss.FOVEATED, native_dlss=True)
REMIX = OPT(path=dlss.REMIX, remix_swap=True)
HAND = {"ReShade.ini": b"[GENERAL]\r\nMine=1\r\n", "ReShadePreset.ini": b"Techniques=SMAA@SMAA.fx\r\n"}
ASIDE = installer.SUPERSEDED_SUFFIX


class Killed:
    """The process ends at the k-th change inside `root`: neither that change
    nor anything after it reaches the disk, so no clean-up runs either."""
    NAMES = ("replace", "unlink", "remove", "rename")

    def __init__(self, root, at=0):
        self.root, self.at, self.n = os.path.normcase(str(root)) + os.sep, at, 0

    def wrap(self, name, real):
        def call(*args, **kwargs):
            target = os.path.normcase(os.fspath(args[1] if name in ("replace", "rename") else args[0]))
            if not target.startswith(self.root) or target.endswith((bench.LOCK, ".aio-part")):
                return real(*args, **kwargs)
            self.n += 1
            if self.at and self.n >= self.at:
                raise Crash()
            try:
                return real(*args, **kwargs)
            except PermissionError:
                self.n -= 1         # a virus scanner was in the file; the app tries that one again
                raise
        return call

    def __enter__(self):
        self.patches = [patch.object(os, n, self.wrap(n, getattr(os, n))) for n in self.NAMES]
        for p in self.patches:
            p.start()
        return self

    def __exit__(self, *_):
        for p in self.patches:
            p.stop()


class Bench(bench.Bench):
    def record(self, game) -> dict:
        return json.loads((Path(game.install_dir) / installer.MANIFEST).read_text(encoding="utf8"))

    def install(self, game, opt, **changes):
        return installer.install(game, replace(opt, **changes))

    def undo(self, game):
        """What a person can do afterwards, whatever is left."""
        if (Path(game.install_dir) / installer.MANIFEST).is_file():
            installer.uninstall(game)

    def new_builds(self):
        """Every publisher ships other bytes in every file of its package."""
        for name, path in self.packages.items():
            if name == sources.FOVEATED_ZIP or name.startswith("GITC"):     # pinned by hash
                continue
            if zipfile.is_zipfile(path):
                with zipfile.ZipFile(path) as z:
                    rows = {i.filename: z.read(i) + (b" " if i.filename.endswith((".json", ".ini")) else b" v2")
                            for i in z.infolist()}
                bench.make_zip(path, rows)
            else:
                path.write_bytes(path.read_bytes() + b" v2")

    def junction(self, link: Path, target: Path):
        _winapi.CreateJunction(str(target), str(link))
        self.addCleanup(lambda: os.path.lexists(link) and os.rmdir(link))


class HalfWay(Bench):
    def test_an_uninstall_that_stopped_and_then_an_install_keep_the_originals(self):
        """The originals it had put back were taken for our own files by the
        next install, and deleted by the uninstall after it."""
        own = {**HAND, "nvngx_dlssnr.dll": b"MZ the person's own", "dxgi.dll": bench.RESHADE + b"theirs"}
        for number, held in enumerate(("renodx-dlss5.addon64", "nvngx_dlssnr.dll", "ReShade.ini")):
            with self.subTest(held):
                game = self.make_game(f"g{number}", files=own)
                start = self.snap(game)
                self.install(game, NATIVE)
                with (Path(game.folder) / held).open("rb"), self.assertRaises(installer.InstallError):
                    installer.uninstall(game)
                self.install(game, NATIVE)
                installer.uninstall(game)
                self.same(start, self.snap(game), msg=held)

    def test_killed_anywhere_then_installed_again_and_taken_out(self):
        for number, (opt, api, files) in enumerate((
                (NATIVE, "DX11", {**HAND, "nvngx_dlssnr.dll": b"MZ own"}),
                (OPTI, "DX12", {"OptiScaler.ini": b"[Menu]\nmine=1\n", "nvngx_dlssnr.dll": b"MZ own"}))):
            for step, run in (("install", lambda g, opt=opt: self.install(g, opt)), ("uninstall", installer.uninstall)):
                game = self.make_game(f"{step}{number}", api=api, files=files)
                start = self.snap(game)
                if step == "uninstall":
                    self.install(game, opt)
                with Killed(game.folder) as count:
                    run(game)
                for at in range(1, count.n + 1, 3):
                    with self.subTest(opt.path, step=step, at=at, of=count.n):
                        self.undo(game)
                        if step == "uninstall":
                            self.install(game, opt)
                        with Killed(game.folder, at), self.assertRaises(Crash):
                            run(game)
                        self.install(game, opt)
                        installer.uninstall(game)
                        self.same(start, self.snap(game))

    def test_staged_copies_of_a_killed_run_are_swept(self):
        game = self.make_game()
        start = self.snap(game)
        self.install(game, NATIVE)
        stray = write(Path(game.folder) / "nvngx_dlssnr.dll.x1.aio-part", b"half a file")
        stray.chmod(stat.S_IREAD)
        installer.uninstall(game)
        self.same(start, self.snap(game))

    def test_an_install_that_wrote_nothing_does_not_count_as_one(self):
        game = self.make_game()
        with patch.object(self, "_download", side_effect=net.WrongContent("cut off")), \
                patch.object(net, "download", side_effect=net.WrongContent("cut off")), self.assertRaises(Exception):
            self.install(game, NATIVE)
        if (Path(game.folder) / installer.MANIFEST).is_file():
            self.assertIn(net.ROLLED_BACK_NOTE, self.record(game)["notes"])
        self.assertEqual(prefs.installs(), [])

    def test_a_tune_that_was_refused_or_killed_can_be_repeated(self):
        for name, stop in (("refused", lambda g: patch.object(
                installer, "_atomic_copy", side_effect=PermissionError(13, "in use"))),
                ("killed", lambda g: Killed(g.folder, 3))):
            with self.subTest(name):
                game = self.make_game(name, api="DX12")
                start = self.snap(game)
                self.install(game, OPTI)
                with stop(game), self.assertRaises((PermissionError, installer.InstallError, Crash)):
                    installer.apply_tune(game, dlss.OPTI, 50)
                installer.apply_tune(game, dlss.OPTI, 50)
                record = self.record(game)
                self.assertEqual((record["complete"], record["pending"], "tuning" in record), (True, {}, False))
                self.assertEqual(installer._record_hash(record, optiscaler.INI),
                                 net.sha256(Path(game.folder) / optiscaler.INI))
                installer.uninstall(game)
                self.same(start, self.snap(game))


class Again(Bench):
    def test_new_builds_over_old_ones_leave_a_true_record(self):
        """One spelling per file, and the hash of what is on disk."""
        for number, (opt, api) in enumerate(((NATIVE, "DX11"), (BRIDGE, "DX11"), (FEEDER, "DX11"),
                                             (replace(FEEDER, feed_helper=True), "DX11"), (OPTI, "DX12"),
                                             (FOVEATED, "DX12"))):
            with self.subTest(opt.path, number=number):
                game = self.make_game(f"g{number}", api=api, files=HAND)
                start = self.snap(game)
                self.install(game, opt)
                self.new_builds()
                self.install(game, opt)
                record, root = self.record(game), Path(game.folder)
                keys = [installer._entry_key(f) for f in record["files"]]
                self.assertEqual(sorted(keys), sorted(set(keys)))
                self.assertFalse([f for f in record["files"] if "\\" in f])
                for name in record["files"]:
                    if (root / name).is_file():
                        self.assertEqual(installer._record_hash(record, name), net.sha256(root / name), name)
                installer.uninstall(game)
                self.same(start, self.snap(game))

    def test_a_game_update_brings_a_new_original(self):
        for name, files in (("had one", {"nvngx_dlssnr.dll": b"MZ game v1"}), ("had none", {})):
            for later in ("repair", "uninstall"):
                with self.subTest(name, later=later):
                    game = self.make_game(f"{name} {later}", files=files)
                    root = Path(game.folder)
                    self.install(game, NATIVE)
                    write(root / "nvngx_dlssnr.dll", b"MZ game v2 of this file")
                    with (root / "Game.exe").open("ab") as f:
                        f.write(b"updated")
                    if later == "repair":
                        self.install(game, NATIVE)
                        self.assertNotEqual((root / "nvngx_dlssnr.dll").read_bytes(), b"MZ game v2 of this file")
                    installer.uninstall(game)
                    self.assertEqual((root / "nvngx_dlssnr.dll").read_bytes(), b"MZ game v2 of this file")
                    self.assertEqual([p.read_bytes() for p in root.glob("*" + ASIDE)], list(files.values()))
                    self.assertEqual(list(root.glob("*displaced*")), [])

    def patched(self, game, **files):
        """The game's own update: new files, and a new program."""
        root = Path(game.folder)
        for name, data in files.items():
            write(root / (name + ".dll"), data)
        with (root / "Game.exe").open("ab") as f:
            f.write(b"updated")

    def held(self, game, name: str, now: bytes, before: bytes):
        """The file is the one the update brought; the older one is set aside."""
        root = Path(game.folder)
        self.assertEqual((root / name).read_bytes(), now)
        self.assertEqual([p.read_bytes() for p in root.glob(name + ASIDE)], [before])
        self.assertEqual([p.name for p in root.glob(name + ".*") if ASIDE not in p.name], [])
        self.assertFalse(game.installed)

    def test_a_game_update_brings_what_the_install_had_only_moved_away(self):
        """There is no hash of a file of ours under these names, so the old
        one went back over the one that belongs to the game now."""
        uplift = OPT(path=dlss.UPLIFT, native_dlss=True)
        for number, (name, opt, api) in enumerate((("d3dcompiler_47", NATIVE, "DX11"), ("nvngx_dlssnr", uplift, "DX11"),
                                                   ("nvngx", OPTI, "DX12"))):
            for later in ("uninstall", "repair"):
                with self.subTest(name, later=later):
                    game = self.make_game(f"{number}{later}", api=api, files={name + ".dll": b"MZ game v1"})
                    self.install(game, opt)
                    self.patched(game, **{name: b"MZ game v2 of this file"})
                    if later == "repair":
                        self.install(game, opt)
                    installer.uninstall(game)
                    self.held(game, name + ".dll", b"MZ game v2 of this file", b"MZ game v1")

    def test_a_file_the_next_install_leaves_alone_is_the_game_s_too(self):
        """Carried onto a record newer than the update, it was an edit there."""
        game = self.make_game(api="DX12", files={"nvngx_dlss.dll": b"MZ game v1", "nvngx_dlssnr.dll": b"MZ own"})
        start = self.snap(game)
        self.install(game, OPTI, keep_game_dlss=False)
        rel = "nvngx_dlss.dll"
        self.assertNotEqual((Path(game.folder) / rel).read_bytes(), b"MZ game v1")
        self.patched(game, nvngx_dlss=b"MZ game v2 of this file")
        self.install(game, OPTI)
        self.assertNotIn(rel, self.record(game)["files"])
        installer.uninstall(game)
        self.held(game, rel, b"MZ game v2 of this file", b"MZ game v1")
        self.assertEqual(self.snap(game)["nvngx_dlssnr.dll"], start["nvngx_dlssnr.dll"])

    def test_an_install_that_was_killed_and_then_a_game_update(self):
        """Named in the record before the copy was made, a backup that never
        came to be locked the folder for good."""
        for number, (opt, api, name) in enumerate(((NATIVE, "DX11", "nvngx_dlssnr"), (NATIVE, "DX11", "d3dcompiler_47"),
                                                   (OPTI, "DX12", "nvngx_dlssnr"))):
            for at in range(1, 27, 2):
                with self.subTest(opt.path, name=name, at=at):
                    game = self.make_game(f"{number}-{at}", api=api, files={name + ".dll": b"MZ game v1"})
                    with Killed(game.folder, at), self.assertRaises(Crash):
                        self.install(game, opt)
                    self.patched(game, **{name: b"MZ game v2 of this file"})
                    if game.installed:
                        installer.uninstall(game)
                    self.assertEqual((Path(game.folder) / (name + ".dll")).read_bytes(), b"MZ game v2 of this file")
                    self.assertFalse(game.installed)

    def test_a_reinstall_that_was_killed_and_then_a_game_update(self):
        game = self.make_game(files={"nvngx_dlssnr.dll": b"MZ game v1"})
        self.install(game, NATIVE)
        self.new_builds()
        with Killed(game.folder, 14), self.assertRaises(Crash):
            self.install(game, NATIVE)
        self.patched(game, nvngx_dlssnr=b"MZ game v2 of this file")
        installer.uninstall(game)
        self.held(game, "nvngx_dlssnr.dll", b"MZ game v2 of this file", b"MZ game v1")

    def test_a_change_of_route_that_was_killed_and_then_a_game_update(self):
        """Between the two records there is none: what was kept of the first
        install has to say that the game was updated since."""
        for number, (old, new, points) in enumerate(((OPTI, FEEDER, (11, 13)), (NATIVE, OPTI, (9, 11)),
                                                     (FEEDER, BRIDGE, (19, 21)))):
            for at in points:
                for updated in (True, False) if at == points[0] else (True,):
                    with self.subTest(f"{old.path} > {new.path}", at=at, updated=updated):
                        game = self.make_game(f"{number}-{at}-{updated}", api="DX12", files={"nvngx_dlssnr.dll": b"MZ game v1"})
                        self.install(game, old)
                        with Killed(game.folder, at), self.assertRaises(Crash):
                            self.install(game, new)
                        if updated:
                            self.patched(game, nvngx_dlssnr=b"MZ game v2 of this file")
                        installer.uninstall(game)
                        self.assertEqual((Path(game.folder) / "nvngx_dlssnr.dll").read_bytes(),
                                         b"MZ game v2 of this file" if updated else b"MZ game v1")
                        self.assertFalse((Path(game.folder) / installer.KEPT_DIR).exists())
                        self.assertFalse(game.installed)

    def test_dlss_files_are_changed_only_after_a_cut_off_install_is_whole_again(self):
        """restore original handed the game's own DLL to an install that was
        half replaced, and putting that one back wrote over it."""
        own, built = dll("1.0.0", size=8192), self.base / "built.dll"
        builds = {"dlss": [{"url": "https://example.invalid/x", "label": "2.0.0", "version": "2.0.0", "raw": "nvngx_dlss.dll"}]}
        built.write_bytes(dll("2.0.0", size=9000))
        self.start(patch.object(du, "running", return_value=""))
        self.start(patch.object(du.runtimecatalog, "resolve", lambda *a, **k: built))
        does = {"restore": du.restore, "update": lambda g: du.update(g, catalog=builds), "free": du.free_redundant_backups}
        for number, (what, at) in enumerate((what, at) for what in does for at in (13, 22, 31, 40)):
            with self.subTest(what, at=at):
                game = self.make_game(f"dlss {number}", api="DX12", files={"nvngx_dlss.dll": own})
                target = Path(game.folder) / "nvngx_dlss.dll"
                self.assertEqual(du.update(game, catalog=builds).error, "")
                self.install(game, NATIVE, keep_game_dlss=False)
                whole = target.read_bytes()
                self.assertNotIn(whole, (own, built.read_bytes()))
                with Killed(game.folder, at), self.assertRaises(Crash):
                    self.install(game, OPTI, keep_game_dlss=False)
                self.assertTrue(installer.is_cut_off(game))
                rep = does[what](game)
                self.assertTrue(rep.notes[0].startswith(installer.PUT_BACK_HEAD), rep)
                self.assertEqual((installer.is_cut_off(game), target.read_bytes()), (False, whole))
                installer.uninstall(game)
                self.assertEqual(du.restore(game).error, "")
                self.assertEqual(target.read_bytes(), own)
                self.assertEqual([p.name for p in target.parent.glob("nvngx_dlss.dll*")], ["nvngx_dlss.dll"])

    def test_a_record_from_before_the_stamp_goes_by_its_date(self):
        for updated in (True, False):
            with self.subTest(updated=updated):
                game = self.make_game(f"old {updated}", files={"nvngx_dlssnr.dll": b"MZ game v1"})
                self.install(game, NATIVE)
                record = self.record(game)
                del record["exe_stamp"]
                man = Path(game.install_dir) / installer.MANIFEST
                man.write_text(json.dumps(record), encoding="utf8")
                write(Path(game.folder) / "nvngx_dlssnr.dll", b"MZ another one")
                now = man.stat().st_mtime
                os.utime(game.exe, (now, now + (3600 if updated else -3600)))
                installer.uninstall(game)
                self.assertEqual((Path(game.folder) / "nvngx_dlssnr.dll").read_bytes(),
                                 b"MZ another one" if updated else b"MZ game v1")

    def test_a_backup_somebody_deleted(self):
        for name, suffix in (("nvngx_dlssnr.dll", installer.BACKUP_SUFFIX), ("d3dcompiler_47.dll", installer.SIDELINE_SUFFIX)):
            with self.subTest(name):
                game = self.make_game(name[:5], files={name: b"MZ game v1"})
                self.install(game, NATIVE)
                (Path(game.folder) / (name + suffix)).unlink()
                with self.assertRaisesRegex(installer.InstallError, f"original of {name} is gone. Verify the game's files"):
                    installer.uninstall(game)
                self.assertTrue(game.installed)
                write(Path(game.folder) / name, b"MZ game v1")          # the launcher did
                installer.uninstall(game)
                self.assertEqual((Path(game.folder) / name).read_bytes(), b"MZ game v1")
                self.assertFalse(game.installed)

    def test_a_route_change_that_was_killed_is_listed_and_undone(self):
        """Between the old record and the new one the folder looked untouched,
        with the whole first install kept inside it."""
        seen = 0
        for at in range(8, 20):
            game = self.make_game(f"switch{at}", api="DX12", files={**HAND, "nvngx_dlssnr.dll": b"MZ own"})
            start = self.snap(game)
            self.install(game, NATIVE)
            with Killed(game.folder, at), self.assertRaises(Crash):
                self.install(game, OPTI)
            seen += not (Path(game.install_dir) / installer.MANIFEST).is_file()
            with self.subTest(at=at):
                self.assertTrue(game.installed)
                self.assertEqual([i.kind for i in putback.find([game])][:1], [putback.INSTALL])
                installer.uninstall(game)
                self.same(start, self.snap(game))
        self.assertTrue(seen, "no kill point lay between the two records")

    def test_the_same_file_in_a_game_that_did_not_change_is_an_edit(self):
        game = self.make_game()
        self.install(game, NATIVE)
        write(Path(game.folder) / "nvngx_dlssnr.dll", b"MZ picked by hand")
        self.install(game, NATIVE)
        self.assertEqual([p.read_bytes() for p in Path(game.folder).glob("*displaced*")], [b"MZ picked by hand"])

    def test_read_only_originals_stay_read_only(self):
        for number, (opt, api, files) in enumerate((
                (NATIVE, "DX11", {**HAND, "nvngx_dlssnr.dll": b"MZ own"}),
                (OPTI, "DX12", {"OptiScaler.ini": b"[x]\na=1\n", "nvngx_dlssnr.dll": b"MZ own"}),
                (FEEDER, "DX11", {**HAND, "nvngx_dlss.dll": b"MZ own"}))):
            with self.subTest(opt.path):
                game = self.make_game(f"g{number}", api=api, files=files, read_only=files)
                start = self.snap(game)
                self.install(game, opt)
                self.install(game, opt)
                installer.uninstall(game)
                self.same(start, self.snap(game))


class Options(Bench):
    def test_multi_frame_generation_off_takes_only_its_own_files(self):
        big = b"\0" * (1 << 20)
        for name, rows in (("REFramework_n1.zip", {"dinput8.dll": b"MZ REFramework" + big}),
                           ("RTX40MFG-Unlock-v1.2.1.zip", {n: b"MZ mfg " + n.encode() for n in mfg.FILES}),
                           ("Ultimate-ASI-Loader-v9.7.4_x64.zip", {"dinput8.dll": b"MZ Ultimate ASI Loader" + big})):
            self.packages[name] = bench.make_zip(self.base / "publisher" / name, rows)
        for target, name, value in ((refw, "resolve", lambda: ("n1", "https://github.com/f/REFramework.zip")),
                                    (mfg, "resolve", lambda: ("v1.2.1", "https://github.com/f/m.zip")),
                                    (mfg, "resolve_loader", lambda: ("v9.7.4", "https://github.com/f/l.zip")),
                                    (pe, "pe_imports", lambda *_: ["dinput8.dll", "version.dll"])):
            self.start(patch.object(target, name, value))
        game = self.make_game(api="DX12", files={
            reengine.MARKER: b"pak", "nvngx_dlssg.dll": b"MZ fg", "nvngx_dlss.dll": b"MZ d",
            "version.ini": b"[mine]\r\nx=1\r\n"})
        root, start = Path(game.folder), self.snap(game)
        self.install(game, NATIVE, mfg=True)
        self.assertTrue((root / "version.dll").is_file())
        self.install(game, NATIVE, mfg=False)
        self.assertTrue((root / "dinput8.dll").is_file(), "REFramework went with the frame generation")
        self.assertEqual((root / "version.ini").read_bytes(), b"[mine]\r\nx=1\r\n")
        self.assertFalse((root / "version.dll").exists())
        installer.uninstall(game)
        self.same(start, self.snap(game))

    def test_own_frame_generation_off_does_not_take_the_new_loader(self):
        """OptiScaler moves to the name the frame generation had."""
        ownfg.store("sm86", {d: write(self.base / "picked" / d, b"MZ sm86 " + d.encode())
                             for d in ownfg.dests("sm86")})
        game = self.make_game(api="DX12")
        start = self.snap(game)
        self.install(game, OPTI, own_fg="sm86")
        self.install(game, OPTI, own_fg="", opti_proxy="version.dll")
        self.assertTrue(optiscaler.is_optiscaler(Path(game.folder) / "version.dll"))
        self.assertIn("version.dll", self.record(game)["files"])
        installer.uninstall(game)
        self.same(start, self.snap(game))

    def test_a_failed_foveated_update_keeps_what_is_known_of_its_settings(self):
        game = self.make_game(api="DX12")
        start = self.snap(game)
        self.install(game, FOVEATED)
        known = self.record(game)["foveated"]
        self.assertTrue(known)
        with patch.object(net, "download", side_effect=OSError("connection reset")), self.assertRaises(Exception):
            self.install(game, FOVEATED)
        self.assertEqual(self.record(game)["foveated"], known)
        self.install(game, FOVEATED, fov={"NrPreset": 3})
        self.assertIn(b"NrPreset=3", (Path(game.folder) / installer.FOVEATED_INI).read_bytes())
        installer.uninstall(game)
        self.same(start, self.snap(game))

    def test_foveated_settings_the_person_kept_are_no_other_install(self):
        game = self.make_game(api="DX12")
        self.install(game, FOVEATED)
        write(Path(game.folder) / installer.FOVEATED_INI, b"[CheekyFoveatedDLSS]\nNrPreset=2\n")
        installer.uninstall(game)
        self.assertTrue((Path(game.folder) / installer.FOVEATED_INI).is_file())
        self.install(game, FOVEATED)
        self.assertTrue(self.record(game)["complete"])

    def remix_game(self, name, conf=b"rtx.a = 1\r\n"):
        for file, data in (("d3d9.dll", b"MZ remix runtime ours rtx.neuralRendering"), ("remix_nvngx.dll", b"MZ rnv")):
            self.packages["remix-runtime-r1-" + file] = write(self.base / "publisher" / ("r-" + file), data)
        self.start(patch.object(sources, "resolve_remix_runtime", lambda: (
            "r1", {n: "https://github.com/f/" + n for n in sources.REMIX_RUNTIME_ASSETS})))
        files = {".trex/d3d9.dll": b"MZ remix runtime mod v1", "d3d9.dll": b"MZ remix stub"}
        if conf is not None:
            files["rtx.conf"] = conf
        return self.make_game(name, api="DX9", files=files)

    def test_a_remix_conf_comes_back_byte_for_byte(self):
        for name, conf in (("ended", b"rtx.a = 1\r\n"), ("open end", b"rtx.a = 1"), ("none", None)):
            with self.subTest(name):
                game = self.remix_game(name, conf)
                start = self.snap(game)
                self.install(game, REMIX)
                self.install(game, REMIX)
                installer.uninstall(game)
                self.same(start, self.snap(game))

    def test_a_mod_that_updated_its_remix_runtime_keeps_the_new_one(self):
        new = b"MZ remix runtime mod v2, a longer one than ours"
        for later in ("reinstall", "uninstall"):
            with self.subTest(later):
                game = self.remix_game(later)
                runtime = Path(game.folder) / ".trex" / "d3d9.dll"
                self.install(game, REMIX)
                write(runtime, new)
                if later == "reinstall":
                    self.install(game, REMIX)
                    self.assertNotEqual(runtime.read_bytes(), new)
                installer.uninstall(game)
                self.assertEqual(runtime.read_bytes(), new)
                self.assertEqual((runtime.parent / ("d3d9.dll" + ASIDE)).read_bytes(), b"MZ remix runtime mod v1")


class Moved(Bench):
    def moved(self, game, api):
        new = self.base / "other library" / Path(game.folder).name
        new.parent.mkdir(exist_ok=True)
        shutil.move(str(game.folder), str(new))
        return games.Game("Fixture", new, exe=new / Path(game.exe).relative_to(game.folder), bitness=64, api=api)

    def test_files_outside_the_program_folder_come_back_after_a_move(self):
        game = self.make_game(api="DX12", files={"Engine/Plugins/DLSS/nvngx_dlss.dll": b"MZ the game's nested one"})
        root = Path(game.folder)
        (root / "Game" / "Win64").mkdir(parents=True)
        (root / "Game.exe").rename(root / "Game" / "Win64" / "Game.exe")
        game = games.Game("Fixture", root, exe=root / "Game" / "Win64" / "Game.exe", bitness=64, api="DX12")
        start = self.snap(game)
        self.install(game, NATIVE, keep_game_dlss=False)
        self.assertNotEqual(start["Engine/Plugins/DLSS/nvngx_dlss.dll"],
                            self.snap(game).get("Engine/Plugins/DLSS/nvngx_dlss.dll"))
        game = self.moved(game, "DX12")
        installer.uninstall(game)
        self.same(start, self.snap(game))

    def test_the_old_place_gives_up_its_layer_and_graphics_setting(self):
        self.start(patch.object(gpupref, "hybrid", lambda: True))
        self.start(patch.object(gpupref, "other_gpu", lambda: "Intel"))
        game = self.make_game(api="Vulkan")
        self.install(game, NATIVE)
        self.assertTrue(prefs.vulkan_games() and gpupref.backend.values and self.registry.layers("HKCU"))
        installer.uninstall(self.moved(game, "Vulkan"))
        self.assertEqual((prefs.vulkan_games(), gpupref.backend.values, self.registry.layers("HKCU")), ([], {}, []))


class Record(Bench):
    def test_a_damaged_or_deleted_record_is_no_dead_end(self):
        for how in ("damaged", "deleted"):
            with self.subTest(how):
                game = self.make_game(how, files={**HAND, "nvngx_dlssnr.dll": b"MZ own"})
                start, root = self.snap(game), Path(game.folder)
                self.install(game, NATIVE)
                record = root / installer.MANIFEST
                if how == "damaged":
                    record.write_bytes(record.read_bytes()[:200])
                else:
                    record.unlink()
                self.install(game, NATIVE)
                installer.uninstall(game)
                after = self.snap(game)
                for name in ("ReShade.ini", "ReShadePreset.ini", "nvngx_dlssnr.dll"):
                    self.assertEqual(after[name], start[name], name)
                self.assertFalse(record.exists())
                self.install(game, BRIDGE)

    def test_a_linked_shader_folder_is_left_alone(self):
        shared = self.base / "shared"
        write(shared / "Shaders" / "Mine.fx", b"mine")
        for number, opt in enumerate((NATIVE, FEEDER, BRIDGE)):
            with self.subTest(opt.path):
                game = self.make_game(f"g{number}")
                link = Path(game.folder) / "reshade-shaders"
                self.junction(link, shared)
                if opt is NATIVE:
                    self.install(game, opt)
                    installer.uninstall(game)
                else:
                    with self.assertRaisesRegex(installer.InstallError, "is a link to a folder outside"):
                        self.install(game, opt)
                    self.assertFalse((Path(game.folder) / installer.MANIFEST).exists())
                self.assertTrue(os.path.lexists(link))
                self.assertEqual([p.name for p in shared.rglob("*")], ["Shaders", "Mine.fx"])

    def test_a_layer_is_unregistered_before_its_game_leaves_the_list(self):
        """Stopped in between, the list must still say there is work to do."""
        game = self.make_game(api="Vulkan")
        self.install(game, NATIVE)
        with patch.object(self.registry, "DeleteValue", side_effect=Crash()), self.assertRaises(Crash):
            installer.uninstall(game)
        self.assertEqual(prefs.vulkan_games(), [str(game.folder)])
        self.undo(game)
        installer.forget_lost_layers()
        self.assertEqual((prefs.vulkan_games(), self.registry.layers("HKCU")), ([], []))


if __name__ == "__main__":
    unittest.main()
