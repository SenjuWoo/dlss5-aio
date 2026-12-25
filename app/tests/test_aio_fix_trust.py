"""What the program may believe about a game folder, and what it may change there.

Anti-cheat by the names the products really ship, the bounded walks behind
detection, and the runtime updater: damaged backups, a full drive, linked
folders, copies of mods and tools, online games and remembered hashes.
Everything happens in temporary folders; only the transport, the process list
and Windows' service list are substituted.
"""
from __future__ import annotations

import errno
import json
import os
import shutil
import stat
import sys
import tempfile
import time
import unittest
from collections import Counter, namedtuple
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("DLSS5_AIO_OFFLINE", "1")   # tests never reach the publishers
APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP / "_tools"))
from fake_pe import dll  # noqa: E402

from core import (  # noqa: E402
    anticheat, dlss, foldertree, games, installer, net, pe, prefs, remix, runtimecatalog, steaminfo)
from core import dlssupdate as du  # noqa: E402

ACCESS = "Access is denied"


def junction(target: Path, link: Path) -> None:
    import _winapi
    _winapi.CreateJunction(str(target), str(link))


@contextmanager
def held_open(p: Path):
    """Another program has the file open and lets nobody read it. It may be
    renamed and deleted: that is what makes a wrong move possible."""
    import _winapi
    handle = _winapi.CreateFile(str(p), _winapi.GENERIC_READ, 4, 0, _winapi.OPEN_EXISTING, 0, 0)
    try:
        yield
    finally:
        _winapi.CloseHandle(handle)


class FolderCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="aio_trust_")
        self.addCleanup(tmp.cleanup)
        self.top = Path(tmp.name).resolve()
        self.root = self.top / "game"
        self.root.mkdir()
        self.services = []
        for target, name, new in ((prefs, "FILE", self.top / "profile" / "settings.json"),
                                  (anticheat, "_read_services", lambda: list(self.services))):
            p = patch.object(target, name, new)
            p.start()
            self.addCleanup(p.stop)
        anticheat._known = (0.0, [])
        dlss.forget_walk()

    def put(self, rel: str, data: bytes = b"MZ") -> Path:
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return p

    def game(self, exe="Game.exe", bits=64, candidates=()) -> games.Game:
        if not (self.root / exe).exists():
            self.put(exe, dll("1.0.0", size=5000))
        return games.Game("Some game", self.root, self.root / exe, bits, "DX12",
                          candidates=[self.root / c for c in candidates])


class AnticheatNames(unittest.TestCase):
    """The names as they are on disk, not the markers they are matched with."""

    def test_programs_the_products_ship(self):
        for name, product in {
                "PnkBstrA.exe": "PunkBuster", "PnkBstrB.exe": "PunkBuster", "pbsvc.exe": "PunkBuster",
                "GameMon.des": "GameGuard", "GameMon64.des": "GameGuard", "npggNT64.des": "GameGuard",
                "x3.xem": "XIGNCODE3", "x3_x64.xem": "XIGNCODE3", "xhunter1.sys": "XIGNCODE3",
                "Randgrid.sys": "Ricochet", "cod22-cod.exe": "Ricochet",
                "start_protected_game.exe": "Easy Anti-Cheat", "EACLauncher.exe": "Easy Anti-Cheat",
                "EasyAntiCheat_EOS_Setup.exe": "Easy Anti-Cheat",
                "BELauncher.exe": "BattlEye", "BEService_x64.exe": "BattlEye",
                "SGuardSvc64.exe": "ACE", "SGuard64.exe": "ACE",
                "NeacSafe64.sys": "NetEase", "NEACClient.exe": "NetEase", "Marvel-Win64-Shipping.exe": "NetEase",
                "mhypbase.dll": "HoYoverse", "HoYoKProtect.sys": "HoYoverse", "YuanShen.exe": "HoYoverse",
                "BH3.exe": "HoYoverse", "VALORANT-Win64-Shipping.exe": "Vanguard", "cs2.exe": "VAC",
                "Overwatch.exe": "Warden", "RobloxPlayerBeta.exe": "Hyperion"}.items():
            with self.subTest(name):
                self.assertIn(product.lower(), (anticheat.match(name) or "").lower())

    def test_files_that_only_carry_the_word(self):
        for name in ("Ricochet Framework - MCM.esp", "Ricochet Framework - MCM.bsa", "ricochet1.wav",
                     "Effects__Effect_Ricochet.bundle", "faceit.dds", "EasyAntiCheat.txt", "vanguard_outfit.pak",
                     "RiceRicochetFX.dll", "code.exe", "decode.exe"):
            with self.subTest(name):
                self.assertIsNone(anticheat.match(name))

    def test_a_folder_counts_by_its_whole_name_only(self):
        self.assertEqual(anticheat.match("EasyAntiCheat", folder=True), "Easy Anti-Cheat")
        self.assertEqual(anticheat.match("BattlEye", folder=True), "BattlEye")
        self.assertIsNone(anticheat.match("BattlEye skins", folder=True))
        self.assertIsNone(anticheat.match("Ricochet", folder=True))


class AnticheatFolders(FolderCase):
    def test_a_mods_name_is_no_evidence(self):
        for f in ("Data/Ricochet Framework - MCM.esp", "Data/Ricochet Framework - MCM.bsa",
                  "Assets/Audio/ricochet1.wav"):
            self.put(f)
        self.assertEqual(anticheat.detect(self.root, self.root), anticheat.Finding([], []))

    def test_several_folders_down(self):
        self.put("Game/Binaries/Win64/EasyAntiCheat/readme.txt")
        self.put("Engine/Binaries/ThirdParty/BattlEye/readme.txt")
        self.assertEqual(anticheat.detect(self.root, self.root).products, ["BattlEye", "Easy Anti-Cheat"])

    def test_beside_the_real_program_deeper_than_the_walk(self):
        deep = "a/b/c/d/e/f/g/Win64"
        self.put(deep + "/Real.exe")
        self.put(deep + "/BEService_x64.exe")
        g = self.game()
        self.assertFalse(anticheat.of_game(g).present)
        g.candidates = [self.root / deep / "Real.exe"]
        self.assertEqual(anticheat.of_game(g).products, ["BattlEye"])

    def test_a_folder_that_cannot_be_read_is_unknown_not_clean(self):
        gone = anticheat.detect(self.top / "gone", self.top / "gone")
        self.assertFalse(gone.present)
        self.assertTrue(gone.unknown)
        self.assertEqual(anticheat.detect(self.root, self.root).unknown, "")

    def test_one_unreadable_subfolder_is_only_logged(self):
        (self.root / "locked").mkdir()
        with patch.object(anticheat, "_refused", lambda f: ACCESS if str(f).endswith("locked") else ""), \
                patch.object(anticheat.log, "write") as said:
            self.assertEqual(anticheat.detect(self.root, self.root).unknown, "")
        self.assertIn("1 could not be read", said.call_args.args[0])

    def test_a_driver_service_inside_the_game_folder(self):
        self.services[:] = [(1, str(self.root / "Newname.sys")),
                            (1, str(self.top / "game two" / "Other.sys")),
                            (16, r"C:\Program Files\EasyAntiCheat_EOS\EasyAntiCheat_EOS.exe")]
        found = anticheat.detect(self.root, self.root)
        self.assertEqual((found.products, found.evidence), (["a kernel driver"], ["Newname.sys"]))

    def test_the_answer_for_the_window_is_remembered_until_something_is_written(self):
        g = self.game()
        self.assertFalse(anticheat.last(g).present)
        self.put("EasyAntiCheat/x.txt")
        self.assertFalse(anticheat.last(g).present)
        self.assertTrue(anticheat.of_game(g).present, "whoever writes gets a fresh look")
        shutil.rmtree(self.root / "EasyAntiCheat")
        dlss.forget_walk(self.root)
        self.assertFalse(anticheat.last(g).present)


class RuntimeWalk(FolderCase):
    def test_the_games_own_files_come_before_deep_mod_trees(self):
        for i in range(20):
            (self.root / f"a_mods/{i}/x/y").mkdir(parents=True)
        self.put("z/bin/nvngx_dlss.dll")
        with patch.object(dlss, "_WALK_DIRS", 30):
            self.assertEqual(dlss.walked(self.root), [os.path.join("z", "bin", "nvngx_dlss.dll")])

    def test_an_answer_cut_off_by_the_clock_is_asked_again_once(self):
        self.put("bin/nvngx_dlss.dll")
        with patch.object(dlss, "_WALK_SECONDS", -1):
            self.assertEqual(dlss.walked(self.root), [])
            self.assertTrue(dlss.cut_short(self.root))
        self.assertEqual(len(dlss.walked(self.root)), 1)
        self.assertFalse(dlss.cut_short(self.root))

    def test_a_disk_that_is_always_slow_does_not_cost_every_click(self):
        (self.root / "bin").mkdir()
        with patch.object(dlss, "_WALK_SECONDS", -1), \
                patch.object(dlss, "find_dlss_files", side_effect=dlss.find_dlss_files) as walk:
            for _ in range(4):
                dlss.walked(self.root)
        self.assertEqual(walk.call_count, 2)
        self.put("bin/nvngx_dlss.dll")
        self.assertEqual(len(dlss.walked(self.root, seconds=30)), 1)
        self.assertEqual(len(dlss.walked(self.root)), 1, "the longer try is what is remembered")

    def test_a_longer_try_that_ran_out_too_is_not_replaced_by_a_shorter_one(self):
        self.put("nvngx_dlss.dll")
        (self.root / "bin").mkdir()
        self.assertEqual(len(dlss.walked(self.root, seconds=-1)), 1)
        self.assertTrue(dlss.cut_short(self.root))
        with patch.object(dlss, "find_dlss_files", side_effect=AssertionError("walked again")):
            self.assertEqual(len(dlss.walked(self.root)), 1)

    def test_the_limit_on_folders_is_no_reason_to_ask_again(self):
        for i in range(5):
            (self.root / str(i)).mkdir()
        with patch.object(dlss, "_WALK_DIRS", 3):
            dlss.walked(self.root)
        self.assertFalse(dlss.cut_short(self.root))

    def test_one_walk_answers_detection_upscalers_and_updater(self):
        self.put("bin/nvngx_dlss.dll")
        self.put("bin/libxess.dll")
        self.put("OptiScaler/libxess.dll")
        with patch.object(dlss, "find_dlss_files", side_effect=dlss.find_dlss_files) as walk:
            self.assertEqual(dlss.walked(self.root), [os.path.join("bin", "nvngx_dlss.dll")])
            self.assertEqual(dlss.find_upscaler_files(self.root), [os.path.join("bin", "libxess.dll")])
            self.assertEqual(dlss.walked(self.root, skip_dir=self.root / "bin"), [])
            self.assertEqual(len(du._walk_hits(self.game(), self.root)), 3)
        self.assertEqual(walk.call_count, 1)

    def test_a_scan_reads_each_folder_once(self):
        self.put("bin/nvngx_dlss.dll")
        self.put("a/b/c/x.txt")
        (self.root / "data").mkdir()
        read = Counter()
        real = os.scandir

        def scandir(folder):
            read[os.path.normcase(str(folder))] += 1
            return real(folder)

        with patch.object(foldertree.os, "scandir", scandir), foldertree.shared():
            dlss.walked(self.root)
            dlss.find_upscaler_files(self.root)
            remix.find_runtime(self.root)
        self.assertEqual(read.most_common(1)[0][1], 1, read)

    def test_a_moved_folder_behind_a_junction_is_still_the_games(self):
        other = self.top / "other disk"
        (other / "Win64").mkdir(parents=True)
        (other / "Win64" / "nvngx_dlss.dll").write_bytes(b"MZ")
        junction(other, self.root / "Engine")
        self.assertEqual(dlss.walked(self.root), [os.path.join("Engine", "Win64", "nvngx_dlss.dll")])

    def test_remix_runtime_the_nearest_one_that_holds_the_dll(self):
        (self.root / ".trex").mkdir()
        self.assertIsNone(remix.find_runtime(self.root))
        self.put("a/b/.trex/d3d9.dll")
        near = self.put("z/.trex/d3d9.dll").parent
        self.assertEqual(remix.find_runtime(self.root), near)


class Updater(FolderCase):
    OLD, NEW = "3.7.20", "310.9.1"

    def setUp(self):
        super().setUp()
        self.fetched = []
        self.cache = self.top / "cache"
        self.cache.mkdir()
        for target, name, new in ((du, "running", lambda *a, **k: ""),
                                  (runtimecatalog, "resolve", self.resolve)):
            p = patch.object(target, name, new)
            p.start()
            self.addCleanup(p.stop)
        du._digests.clear()

    def resolve(self, build, family, progress=None):
        self.fetched.append(family)
        p = self.cache / f"{build['version']}-{du.FILE_OF[family]}"
        p.write_bytes(dll(build["version"], size=9000))
        return p

    def catalog(self, version=NEW, families=("dlss", "dlssg")):
        return {f: [{"url": "https://example.invalid/x", "label": f"{version} (fixture)", "version": version,
                     "raw": du.FILE_OF[f]}] for f in families}

    def own(self, rel="nvngx_dlss.dll", version=OLD, tag=b"") -> Path:
        return self.put(rel, dll(version, size=8192) + tag)

    def update(self, g, version=NEW, **kw):
        return du.update(g, catalog=self.catalog(version), **kw)

    def entry(self, g, rel="nvngx_dlss.dll"):
        return next(e for e in du.scan(g, fresh=True) if e.rel == rel)


class DamagedBackups(Updater):
    def updated(self, legacy=False):
        g, p = self.game(), self.own()
        self.original = p.read_bytes()
        self.assertTrue(self.update(g).ok)
        if legacy:
            data = json.loads(du.record_path(g).read_text(encoding="utf8"))
            for row in data["files"]:
                row.pop("original_sha256")
            du.record_path(g).write_text(json.dumps(data), encoding="utf8")
        return g, p, du._ours(p)

    def test_the_record_keeps_the_originals_hash_through_a_rewrite(self):
        g, p, bak = self.updated()
        self.assertTrue(self.update(g, "310.10.0").ok)
        self.assertEqual(du.load_record(g)[0]["original_sha256"], net.sha256(bak))
        self.assertEqual(bak.read_bytes(), self.original)

    def damage(self, kind):
        whole = bytearray(self.original)
        whole[-1] ^= 1
        return {"cut": self.original[:600], "junk": b"not a dll" * 500, "flipped": bytes(whole)}[kind]

    def test_a_damaged_backup_is_neither_put_back_nor_deleted(self):
        for legacy, kinds in ((False, ("cut", "junk", "flipped")), (True, ("cut", "junk"))):
            for kind in kinds:
                with self.subTest(kind, legacy=legacy):
                    g, p, bak = self.updated(legacy)
                    ours = p.read_bytes()
                    bak.write_bytes(self.damage(kind))
                    rep = du.restore(g)
                    self.assertFalse(rep.ok)
                    self.assertFalse(rep.done)
                    self.assertIn("Verify the game's files in its launcher", rep.error)
                    self.assertEqual(p.read_bytes(), ours)
                    self.assertEqual(bak.read_bytes(), self.damage(kind))
                    self.assertEqual(len(du.load_record(g)), 1)
                    # the launcher does what it was asked to
                    p.write_bytes(self.original)
                    self.assertTrue(du.restore(g).ok)
                    self.assertEqual(p.read_bytes(), self.original)
                    kept, = self.root.glob("*dlss5-dlss*")
                    self.assertEqual(kept.read_bytes(), self.damage(kind))
                    kept.unlink()

    def test_a_whole_backup_of_another_version_is_not_the_original(self):
        g, p, bak = self.updated(legacy=True)
        bak.write_bytes(dll("2.0.0", size=8192))
        rep = du.restore(g)
        self.assertIn("2.0.0", rep.error)
        self.assertEqual(pe.file_version(p), self.NEW)

    def test_one_damaged_backup_does_not_keep_the_others(self):
        g, p = self.game(), self.own()
        fg = self.own("nvngx_dlssg.dll")
        want = fg.read_bytes()
        self.assertTrue(self.update(g).ok)
        du._ours(p).write_bytes(b"junk")
        rep = du.restore(g)
        self.assertFalse(rep.ok)
        self.assertEqual(len(rep.done), 1)
        self.assertEqual(fg.read_bytes(), want)

    def test_a_damaged_backup_is_not_handed_to_a_dlss5_install(self):
        g, p, bak = self.updated()
        under = p.with_name(p.name + installer.BACKUP_SUFFIX)
        shutil.copyfile(p, under)
        p.write_bytes(dll("320.0.0", size=9100))
        ours = under.read_bytes()
        bak.write_bytes(self.damage("flipped"))
        rep = du.restore(g)
        self.assertFalse(rep.ok)
        self.assertEqual(under.read_bytes(), ours)
        self.assertEqual(bak.read_bytes(), self.damage("flipped"))
        bak.write_bytes(self.original)
        self.assertTrue(du.restore(g).ok)
        self.assertEqual(under.read_bytes(), self.original)

    def test_a_backup_is_kept_until_what_was_written_is_read_back(self):
        g, p, bak = self.updated()

        def half(src, dst):
            Path(dst).write_bytes(Path(src).read_bytes()[:-1])

        with patch.object(du, "_copy_whole", half):
            rep = du.restore(g)
        self.assertFalse(rep.ok)
        self.assertEqual(bak.read_bytes(), self.original)

    def test_a_backup_nobody_can_read_right_now_is_not_a_damaged_one(self):
        """A virus scanner had it open: it was renamed, and the next update
        took another tool's file for the original."""
        for legacy in (False, True):
            for other in (None, dll("320.0.0", size=9100)):
                with self.subTest(legacy=legacy, changed=bool(other)):
                    g, p, bak = self.updated(legacy)
                    if other:
                        p.write_bytes(other)
                    there = p.read_bytes()
                    with held_open(bak):
                        self.assertIn("could not be read", du.restore(g).error)
                        self.assertIn("could not be read", self.update(g, "330.0.0").error)
                    self.assertEqual((p.read_bytes(), bak.read_bytes()), (there, self.original))
                    self.assertEqual(len(du.load_record(g)), 1)
                    self.assertTrue(du.restore(g).ok)
                    self.assertEqual(p.read_bytes(), self.original)
                    for f in self.root.glob("*dlss5-dlss*"):
                        f.unlink()

    def test_the_original_comes_back_through_the_dlss5_uninstall(self):
        """Updated here, DLSS 5 installed over it, restored here, DLSS 5
        removed: the install's record refused the file it was handed."""
        g, p, bak = self.updated()
        rep = installer.Report(game_root=self.root)
        rep.checkpoint = lambda: installer._write_manifest(
            self.root, g, installer.Options(), rep, "", installer.STABLE, False)
        new = self.top / "new.dll"
        new.write_bytes(dll("320.0.0", size=9100))
        installer._copy(new, p, rep, self.root)
        self.assertEqual(self.entry(g).state, du.INSTALL)
        self.assertTrue(du.restore(g).ok)
        installer.uninstall(g)
        self.assertEqual(p.read_bytes(), self.original)

    def test_what_did_go_back_is_not_denied(self):
        g, p = self.game(), self.own()
        self.own("nvngx_dlssg.dll")
        self.assertTrue(self.update(g).ok)
        with open(self.root / "nvngx_dlssg.dll", "rb"):         # a program has it loaded
            rep = du.restore(g)
        self.assertEqual((len(rep.done), pe.file_version(p)), (1, self.OLD))
        self.assertIn("Windows refused", rep.error)
        self.assertNotIn("othing was changed", rep.error)
        self.assertEqual(len(du.load_record(g)), 1)

    def test_a_damaged_backup_without_a_record_stops_the_update(self):
        g, p = self.game(), self.own()
        before = p.read_bytes()
        du._ours(p).write_bytes(before[:600])
        rep = self.update(g)
        self.assertIn("damaged", rep.error)
        self.assertEqual(p.read_bytes(), before)
        self.assertEqual(du._ours(p).read_bytes(), before[:600])

    def test_an_adopted_backup_gets_its_hash(self):
        g, p, bak = self.updated()
        du.record_path(g).unlink()
        self.assertTrue(self.update(g, "310.10.0").ok)
        self.assertEqual(du.load_record(g)[0]["original_sha256"], net.sha256(bak))


class PatchedGame(Updater):
    """The game was updated after its DLSS files were."""
    LATER = "310.12.0"

    def patched(self, g, p: Path) -> bytes:
        p.write_bytes(dll(self.LATER, size=9100) + b"of the update")
        with g.exe.open("ab") as f:
            f.write(b"updated")
        return p.read_bytes()

    def names(self) -> list[str]:
        return sorted(p.name.split("-1")[0] for p in self.root.iterdir() if p.name.startswith("nvngx"))

    def test_the_file_the_update_brought_stays(self):
        g, p = self.game(), self.own(tag=b"first")
        first = p.read_bytes()
        self.assertTrue(self.update(g).ok)
        now = self.patched(g, p)
        rep = du.restore(g)
        self.assertEqual((rep.ok, rep.done, rep.kept, len(rep.notes)), (True, [], 1, 1))
        self.assertIn("the game's own update brought the 310.12.0", rep.notes[0])
        self.assertEqual(p.read_bytes(), now)
        kept, = self.root.glob(f"*{du.DISPLACED_SUFFIX}-*")
        self.assertEqual((kept.read_bytes(), du.load_record(g), du._ours(p).exists()), (first, [], False))
        self.assertEqual((du.restore(g).kept, p.read_bytes()), (0, now))

    def test_without_an_update_of_the_game_it_is_somebody_elses(self):
        g, p = self.game(), self.own(tag=b"first")
        first = p.read_bytes()
        self.assertTrue(self.update(g).ok)
        p.write_bytes(dll(self.LATER, size=9100) + b"by hand")
        rep = du.restore(g)
        self.assertEqual((rep.kept, p.read_bytes()), (0, first), rep.notes)

    def test_a_record_from_before_goes_by_its_date(self):
        for newer in (True, False):
            with self.subTest(newer=newer):
                g, p = self.game(), self.own(tag=b"first")
                first = p.read_bytes()
                self.assertTrue(self.update(g).ok)
                rows = du.load_record(g)
                del rows[0]["exe"]
                du._save_record(g, rows)
                now = self.patched(g, p)
                os.utime(g.exe, (time.time(), rows[0]["at"] + (3600 if newer else -3600)))
                du.restore(g)
                self.assertEqual(p.read_bytes(), now if newer else first)

    def test_the_next_update_backs_up_what_the_game_brought(self):
        g, p = self.game(), self.own(tag=b"first")
        self.assertTrue(self.update(g).ok)
        now = self.patched(g, p)
        self.assertTrue(self.update(g, version="310.13.0").ok)
        self.assertEqual(du._ours(p).read_bytes(), now)
        rep = du.restore(g)
        self.assertEqual((rep.kept, p.read_bytes()), (0, now), rep.error)

    def test_the_program_on_the_record_must_lie_in_the_game(self):
        g, p = self.game(), self.own()
        self.assertTrue(self.update(g).ok)
        self.patched(g, p)
        for exe in (["../other.exe", 1, 1], [r"\\server\share\x.exe", 1, 1], "Game.exe", [1, 2, 3], ["Game.exe", 1]):
            rows = du.load_record(g)
            rows[0]["exe"] = exe
            du._save_record(g, rows)
            with self.subTest(str(exe)):
                self.assertFalse(du._game_updated(g, du.load_record(g)[0]) and isinstance(exe, list) and len(exe) == 3)


class StoppedUpdate(Updater):
    """The process ended in the middle: what is there belongs to somebody."""

    def test_on_either_side_of_the_swap_a_restore_leaves_nothing_of_ours(self):
        real = installer._atomic_copy
        for before in (True, False):
            for second in (False, True):
                with self.subTest(before=before, second=second):
                    g, p = self.game(), self.own(tag=b"first")
                    first = p.read_bytes()
                    if second:
                        self.assertTrue(self.update(g, version="310.8.0").ok)

                    def dying(src, dst, p=p, before=before):
                        if Path(dst) == p:
                            if not before:
                                real(src, dst)
                            raise KeyboardInterrupt
                        real(src, dst)
                    with patch.object(installer, "_atomic_copy", dying), self.assertRaises(KeyboardInterrupt):
                        self.update(g)
                    self.assertEqual(len(du.load_record(g)), 1)
                    self.assertTrue(du.restore(g).ok)
                    self.assertEqual(p.read_bytes(), first)
                    self.assertEqual([x.name for x in self.root.iterdir() if x.name.startswith("nvngx")], [p.name])

    def test_staged_copies_are_swept(self):
        g, p = self.game(), self.own("bin/x64/nvngx_dlss.dll")
        for undo in (False, True):
            with self.subTest(undo=undo):
                if undo:
                    self.assertTrue(self.update(g).ok)
                part = p.with_name(p.name + ".x1.aio-part")
                part.write_bytes(b"half a file")
                self.assertTrue((du.restore(g) if undo else self.update(g)).ok)
                self.assertFalse(part.exists())

    def test_a_refused_swap_leaves_the_record_as_it_was(self):
        g, p = self.game(), self.own()
        real = installer._atomic_copy
        for first in (True, False):
            rows = du.load_record(g)

            def refused(src, dst):
                if Path(dst) == p:
                    raise PermissionError(13, "in use")
                real(src, dst)
            with self.subTest(first=first), patch.object(installer, "_atomic_copy", refused):
                self.assertEqual(self.update(g, version="310.10.0").refused, du.R_READONLY)
                self.assertEqual(du.load_record(g), rows)
            self.update(g)


class FullDrive(Updater):
    def test_too_little_room_is_said_before_the_download(self):
        g, p = self.game(), self.own()
        usage = namedtuple("usage", "total used free")
        with patch.object(du.shutil, "disk_usage", return_value=usage(1, 1, du.SPARE + 100)):
            rep = self.update(g)
        self.assertEqual((rep.refused, self.fetched), (du.R_SPACE, []))
        self.assertIn("too full", rep.error)
        self.assertEqual(pe.file_version(p), self.OLD)

    def test_unknown_room_is_no_refusal(self):
        g, _p = self.game(), self.own()
        with patch.object(du.shutil, "disk_usage", side_effect=OSError(5, ACCESS)):
            self.assertTrue(self.update(g).ok)

    def test_a_drive_that_fills_up_is_not_called_read_only(self):
        real = du._copy_whole
        for step in (1, 2):                     # the backup, then the swap
            with self.subTest(step):
                g, p = self.game(), self.own()
                before, calls = p.read_bytes(), []

                def copy(src, dst, step=step, calls=calls):
                    calls.append(dst)
                    if len(calls) == step:
                        raise OSError(errno.ENOSPC, "No space left on device", str(dst))
                    real(src, dst)

                with patch.object(du, "_copy_whole", copy):
                    rep = self.update(g)
                self.assertEqual(rep.refused, du.R_SPACE)
                self.assertNotIn("read-only", rep.error)
                self.assertEqual(p.read_bytes(), before)
                self.assertFalse(du._ours(p).exists())

    def test_a_full_drive_during_the_download(self):
        g, _p = self.game(), self.own()
        with patch.object(runtimecatalog, "resolve", side_effect=OSError(errno.ENOSPC, "No space left")):
            self.assertEqual(self.update(g).refused, du.R_SPACE)


class LinkedFolders(Updater):
    def setUp(self):
        super().setUp()
        self.other = self.top / "shared runtimes"
        self.other.mkdir()
        self.dll = self.other / "nvngx_dlss.dll"
        self.dll.write_bytes(dll(self.OLD, size=8192))
        junction(self.other, self.root / "plugins")

    def test_a_runtime_outside_of_the_game_is_shown_and_left_alone(self):
        g = self.game()
        before = self.dll.read_bytes()
        found, = du.scan(g, fresh=True)
        self.assertEqual(found.origin, du.OUTSIDE)
        self.assertFalse(du.outdated(found, {"version": self.NEW}, copies=True))
        for copies in (False, True):
            rep = self.update(g, copies=copies)
            self.assertFalse(rep.done)
            self.assertIn("linked to outside", rep.skipped[0])
        with self.assertRaisesRegex(du._Stop, "linked to outside"):
            du._replace_one(g, found, self.catalog()["dlss"][0], None)
        self.assertEqual(self.dll.read_bytes(), before)
        self.assertEqual([p.name for p in self.other.iterdir()], [self.dll.name])

    def test_one_updated_by_an_older_version_gets_its_original_back(self):
        g = self.game()
        before = self.dll.read_bytes()
        du._ours(self.dll).write_bytes(before)
        self.dll.write_bytes(dll(self.NEW, size=9000))
        rep = du.restore(g)
        self.assertTrue(rep.ok, rep.error)
        self.assertEqual(self.dll.read_bytes(), before)
        self.assertTrue(any("linked to outside" in n for n in rep.notes), rep.notes)

    def test_a_game_folder_that_is_a_junction_itself_is_the_game(self):
        moved = self.top / "library entry"
        junction(self.root, moved)
        self.own()
        g = games.Game("Moved", moved, moved / "Game.exe", 64, "DX12")
        self.put("Game.exe", dll("1.0.0", size=5000))
        self.assertEqual([e.origin for e in du.scan(g, fresh=True) if e.rel == "nvngx_dlss.dll"], [""])
        self.assertEqual(len(self.update(g).done), 1)


class Guards(Updater):
    def test_an_unreadable_folder_asks_first(self):
        g, _p = self.game(), self.own()
        with patch.object(anticheat, "_refused", lambda f: ACCESS):
            name, why = du.anticheat_info(g)
            rep = self.update(g)
            self.assertEqual(name, du.UNREAD)
            self.assertIn(ACCESS, why)
            self.assertEqual(rep.refused, du.R_ANTICHEAT)
            self.assertIn("could not be read", rep.error)
            self.assertTrue(self.update(g, allow_anticheat=True).ok)

    def test_a_check_that_fails_is_not_a_clean_game(self):
        with patch.object(anticheat, "of_game", side_effect=RuntimeError("x")), \
                patch.object(du.log, "exception"):
            self.assertEqual(du.anticheat_info(self.game())[0], du.UNREAD)

    def test_the_check_before_a_write_is_not_the_one_of_a_running_scan(self):
        g, p = self.game(), self.own()
        with foldertree.shared():
            self.assertEqual(du.anticheat_name(g), "")
            self.put("Randgrid.sys")
            self.assertEqual(self.update(g).refused, du.R_ANTICHEAT)
        self.assertEqual(pe.file_version(p), self.OLD)

    def steam(self, categories, appid=77):
        return patch.object(games, "steam_app", lambda g: steaminfo.App(appid, categories=frozenset(categories)))

    def test_online_games_by_steams_categories(self):
        g = self.game()
        for categories, appid, left_out, note in (
                ({2, 8}, 1, True, True),                 # VAC
                ({2, 20, 1}, 1, True, True),             # MMO
                ({1, 36}, 1, True, True),                # only with others
                ({1, 38}, 1, True, True),
                ({2, 1, 36, 49}, 1, False, True),        # single-player, PvP beside it
                ({2, 1, 38}, 1, False, False),           # single-player and co-op
                ({2}, 1, False, False), (set(), 1, False, False),
                ({2, 36}, 1237970, True, True), (set(), 230410, True, True)):
            with self.subTest(categories, appid=appid):
                with self.steam(categories, appid):
                    why, out = du.online_info(g)
                self.assertEqual((out, bool(why)), (left_out, note), why)

    def test_an_online_game_is_updated_when_asked_for_with_a_note(self):
        g, _p = self.game(), self.own()
        with self.steam({1, 36}):
            rep = self.update(g)
        self.assertEqual(len(rep.done), 1)
        self.assertTrue(any("played online" in n for n in rep.notes), rep.notes)

    def test_a_game_that_is_not_steams(self):
        self.assertEqual(du.online_info(self.game()), ("", False))


class Copies(Updater):
    def origins(self, g):
        return {e.rel: e.origin for e in du.scan(g, fresh=True)}

    def test_whose_a_runtime_is(self):
        g = self.game("bin/x64/Game.exe")
        for rel in ("bin/x64/nvngx_dlss.dll", "tools/redmod/bin/nvngx_dlss.dll", "_storage_/nvngx_dlss.dll",
                    "bin/x64/plugins/amod/sr/nvngx_dlss.dll", "bin/x64/listed/nvngx_dlss.dll"):
            self.own(rel)
        self.put("bin/x64/plugins/amod/__folder_managed_by_vortex", b"")
        self.put("bin/x64/vortex.deployment.json", json.dumps(
            {"files": [{"relPath": "listed\\nvngx_dlss.dll", "source": "a mod"}]}).encode())
        self.assertEqual(self.origins(g), {
            "bin/x64/nvngx_dlss.dll": "", "tools/redmod/bin/nvngx_dlss.dll": du.TOOL,
            "_storage_/nvngx_dlss.dll": du.TOOL, "bin/x64/plugins/amod/sr/nvngx_dlss.dll": du.MOD,
            "bin/x64/listed/nvngx_dlss.dll": du.MOD})

    def test_a_mark_above_the_games_folders_is_not_the_games(self):
        """The program can lie outside of the store's folder for the game."""
        beside = self.top / "elsewhere" / "bin"
        beside.mkdir(parents=True)
        (self.top / "__folder_managed_by_vortex").touch()
        for name in ("Game.exe", "nvngx_dlss.dll"):
            (beside / name).write_bytes(dll(self.OLD, size=8192))
        g = games.Game("Some game", self.root, beside / "Game.exe", 64, "DX12")
        self.assertEqual([e.origin for e in du.scan(g, fresh=True)], [""])

    def test_only_the_games_own_is_updated(self):
        g, p = self.game(), self.own()
        copy = self.own("tools/redmod/bin/nvngx_dlss.dll")
        rep = self.update(g)
        self.assertEqual((len(rep.done), pe.file_version(p), pe.file_version(copy)), (1, self.NEW, self.OLD))
        self.assertIn("a copy that a tool keeps", rep.skipped[0])

    def test_a_copy_updated_before_stays_listed_and_goes_back(self):
        g = self.game()
        copy = self.own("tools/redmod/bin/nvngx_dlss.dll")
        before = copy.read_bytes()
        self.assertEqual(len(self.update(g, copies=True).done), 1)
        e = self.entry(g, "tools/redmod/bin/nvngx_dlss.dll")
        self.assertEqual((e.origin, e.state, e.to_json()["origin"]), (du.TOOL, du.UPDATED, du.TOOL))
        self.assertIsNotNone(e.backup)
        self.assertTrue(du.restore(g).ok)
        self.assertEqual(copy.read_bytes(), before)

    def test_mod_supplied_upscalers_are_listed_and_are_no_native_dlss(self):
        g = self.game()
        for rel in ("Data/Shaders/Upscaling/Streamline/nvngx_dlss.dll",
                    "Data/SKSE/Plugins/SomeMod/Streamline/nvngx_dlss.dll"):
            self.own(rel)
        self.assertEqual(set(self.origins(g).values()), {du.MOD})
        self.assertEqual(len(self.origins(g)), 2)
        self.assertEqual(dlss.walked(self.root), [])


class RememberedHashes(Updater):
    def setUp(self):
        super().setUp()
        self.hashed = []
        real = net.sha256

        def sha(p):
            self.hashed.append(Path(p).name)
            return real(p)

        p = patch.object(net, "sha256", sha)
        p.start()
        self.addCleanup(p.stop)

    def age(self):
        for p in self.root.iterdir():
            if p.is_file() and p.suffix != ".exe":      # another date there is an update of the game
                st = p.stat()
                os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns - 3600 * 10**9))

    def flip(self, p: Path):
        """Change a byte and leave size, time and file number as they were."""
        st = p.stat()
        with open(p, "r+b") as f:
            f.seek(-1, os.SEEK_END)
            last = f.read(1)
            f.seek(-1, os.SEEK_END)
            f.write(bytes([last[0] ^ 1]))
        os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
        self.assertEqual(p.stat().st_mtime_ns, st.st_mtime_ns)

    def updated(self):
        g, p = self.game(), self.own()
        self.assertTrue(self.update(g).ok)
        self.age()
        du.scan(g, fresh=True)
        self.hashed.clear()
        return g, p

    def test_a_second_scan_reads_no_file_also_after_a_restart(self):
        g, p = self.updated()
        self.assertEqual(self.entry(g).state, du.UPDATED)
        du._digests.clear()
        self.assertEqual(self.entry(g).state, du.UPDATED)
        self.assertEqual(self.hashed, [])
        self.assertTrue((prefs.FILE.parent / du.DIGESTS_NAME).is_file())

    def test_a_changed_file_is_read_again(self):
        g, p = self.updated()
        p.write_bytes(dll(self.NEW, size=9000)[:-1] + b"x")
        self.assertEqual(self.entry(g).label, "")
        self.assertIn(p.name, self.hashed)

    def test_a_file_written_just_now_is_not_remembered(self):
        p = self.own()
        du._digest(p)
        du._digest(p)
        self.assertEqual(self.hashed, [p.name] * 2)

    def test_what_is_gone_leaves_the_list(self):
        g, p = self.updated()
        p.unlink()
        du._digests.clear()
        with du._digests_lock:
            self.assertNotIn(du._key(p), du._digest_rows())

    def test_a_broken_list_is_an_empty_one(self):
        g, _p = self.updated()
        for text in ("{", "[]", '{"x": 1}'):
            (prefs.FILE.parent / du.DIGESTS_NAME).write_text(text, encoding="utf8")
            du._digests.clear()
            self.assertEqual(self.entry(g).state, du.UPDATED)

    def test_whoever_writes_reads_the_file_itself(self):
        g, p = self.updated()
        self.flip(p)
        changed = p.read_bytes()
        self.assertEqual(self.entry(g).state, du.UPDATED, "the list cannot see it")
        rep = du.restore(g)
        self.assertEqual(pe.file_version(p), self.OLD, (rep.error, rep.notes))
        kept, = self.root.glob(f"*{du.DISPLACED_SUFFIX}-*")
        self.assertEqual(kept.read_bytes(), changed, rep.notes)

    # ------------------------------------------------ the backups nobody needs

    def put_back(self):
        """An updated game whose launcher put its own file back."""
        g, p = self.game(), self.own()
        original = p.read_bytes()
        self.assertTrue(self.update(g).ok)
        p.write_bytes(original)
        self.age()
        return g, p, du._ours(p), original

    def test_a_second_copy_is_offered_and_removed(self):
        g, p, bak, original = self.put_back()
        self.assertEqual(du.redundant_backups(g), {bak: len(original)})
        self.assertTrue(bak.exists(), "asking removes nothing")
        rep = du.free_redundant_backups(g)
        self.assertEqual((rep.ok, rep.freed, len(rep.done)), (True, len(original), 1))
        self.assertFalse(bak.exists())
        self.assertFalse(du.record_path(g).exists())
        self.assertEqual(p.read_bytes(), original)
        self.assertEqual(du.redundant_backups(g), {})

    def test_one_without_a_record_too(self):
        g, p, bak, original = self.put_back()
        du.record_path(g).unlink()
        self.assertEqual(list(du.redundant_backups(g)), [bak])
        self.assertEqual(du.free_redundant_backups(g).freed, len(original))

    def test_a_read_only_copy_goes_and_one_in_use_is_named(self):
        g, p = self.updated()
        du._ours(p).chmod(stat.S_IREAD)
        self.assertTrue(du.restore(g).ok)
        self.assertFalse(du._ours(p).exists())
        p.chmod(stat.S_IREAD | stat.S_IWRITE)       # the mark came back with the bytes
        g, p, bak, original = self.put_back()
        bak.chmod(stat.S_IREAD)
        with open(bak, "rb"):
            rep = du.free_redundant_backups(g)
        self.assertEqual((rep.done, rep.freed), ([], 0))
        self.assertIn("could not be removed", rep.notes[0])
        self.assertEqual(len(du.load_record(g)), 1)
        bak.chmod(stat.S_IREAD)
        self.assertEqual(du.free_redundant_backups(g).freed, len(original))
        self.assertFalse(bak.exists())

    def test_the_only_copy_of_an_original_is_never_removed(self):
        g, p = self.updated()
        bak = du._ours(p)
        self.assertEqual(du.redundant_backups(g), {})
        self.assertEqual(du.free_redundant_backups(g).freed, 0)
        self.assertTrue(bak.exists())
        p.unlink()
        self.assertEqual(du.free_redundant_backups(g).freed, 0)
        self.assertTrue(bak.exists())

    def test_the_files_are_compared_again_before_a_backup_goes(self):
        g, p, bak, _original = self.put_back()
        du.redundant_backups(g)
        self.flip(p)
        self.assertEqual(list(du.redundant_backups(g)), [bak], "the list cannot see it")
        self.assertEqual(du.free_redundant_backups(g).freed, 0)
        self.assertTrue(bak.exists())

    def test_not_while_the_game_runs_nor_under_an_install(self):
        g, p, bak, _original = self.put_back()
        with patch.object(du, "running", lambda *a, **k: "Game.exe"):
            self.assertEqual(du.free_redundant_backups(g).refused, du.R_RUNNING)
        shutil.copyfile(p, p.with_name(p.name + installer.BACKUP_SUFFIX))
        self.assertEqual(du.redundant_backups(g), {})
        self.assertEqual(du.free_redundant_backups(g).freed, 0)
        self.assertTrue(bak.exists())


if __name__ == "__main__":
    unittest.main()
