"""Finding and remembering games: what the stores' own files say, searches that
ran out of time, reading several games at once, and emulator settings."""
from __future__ import annotations

import _winapi
import json
import os
import struct
import sys
import tempfile
import threading
import types
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("DLSS5_AIO_OFFLINE", "1")   # tests never reach the publishers
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import (covers, dlss, dlssupdate, emulators, foldertree, games, installer, library, log, pe,  # noqa: E402
                  prefs, steaminfo, watch)
from core.ui import ctl_library  # noqa: E402


def program(path: Path, size: int = 200) -> Path:
    """A 64-bit program as far as its header goes."""
    data = bytearray(max(size, 128))
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 0x3c, 64)
    data[64:70] = b"PE\0\0" + struct.pack("<H", pe.PE_X64)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def tree(value: dict) -> bytes:
    out = b""
    for k, v in value.items():
        out += (b"\0" + k.encode() + b"\0" + tree(v)) if isinstance(v, dict) else (
            b"\1" + k.encode() + b"\0" + v.encode() + b"\0")
    return out + b"\x08"


def shard(apps: dict, longer: dict) -> bytes:
    """One of the files Steam keeps now: `longer` gives an app's entry in the
    table some bytes more than the usual 80."""
    names: list[bytes] = []

    def keyed(value: dict) -> bytes:
        out = b""
        for k, v in value.items():
            if k.encode() not in names:
                names.append(k.encode())
            key = struct.pack("<I", names.index(k.encode()))
            out += b"\0" + key + keyed(v) if isinstance(v, dict) else b"\1" + key + v.encode() + b"\0"
        return out + b"\x08"
    table = blobs = b""
    for appid, value in apps.items():
        blob, more = bytes(20) + keyed(value), longer.get(appid, 0)
        table += struct.pack("<4I", appid, len(blobs), len(blob), 64 + more) + bytes(64 + more)
        blobs += blob
    text = b"\0".join(names) + b"\0"
    return struct.pack("<9I", steaminfo.SHARD, 1, 0, 256, len(apps), len(table), len(names), len(text),
                       len(blobs)) + bytes(8) + table + text + blobs


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="aio_library_")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.set(prefs, "FILE", self.root / "settings.json")
        self.set(library, "FILE", self.root / "library.json")
        self.logs = self.enterContext(patch.object(log, "write"))
        prefs._good.clear()
        self.addCleanup(prefs._good.clear)

    def set(self, owner, name, value):
        self.enterContext(patch.object(owner, name, value))

    def protect(self, exe: Path):
        real = open

        def guarded(path, mode="r", *args, **kwargs):
            if Path(path) == exe and "b" in mode:
                raise PermissionError(13, "Permission denied", str(path))
            return real(path, mode, *args, **kwargs)
        self.enterContext(patch("builtins.open", side_effect=guarded))

    def reload(self):
        got = library.load("1", 0)
        self.assertIsNotNone(got)
        return got


class Steam(Case):
    def setUp(self):
        super().setUp()
        self.steam = self.root / "Steam"
        self.common = self.steam / "steamapps" / "common"
        self.common.mkdir(parents=True)
        self.set(games, "_steam_root", lambda: self.steam)
        self.apps: dict[int, dict] = {}

    def install(self, appid, name, folder, kind="game", launch=(), exes=()):
        """Steam's manifest, its app data and the files of one app."""
        (self.steam / "steamapps" / f"appmanifest_{appid}.acf").write_text(
            f'"AppState"{{"appid" "{appid}" "name" "{name}" "StateFlags" "4" "installdir" "{folder}"}}',
            encoding="utf8")
        self.apps[appid] = {"appinfo": {
            "common": {"name": f"Real {appid}", "type": kind},
            "config": {"launch": {str(i): {"executable": exe, "arguments": args}
                                  for i, (exe, args) in enumerate(launch)}}}}
        self.publish()
        for exe, size in exes:
            program(self.common / folder / exe, size)
        return self.common / folder

    def publish(self):
        out = struct.pack("<2I", 0x07564428, 1)
        for appid, value in self.apps.items():
            blob = bytes(60) + tree(value)
            out += struct.pack("<2I", appid, len(blob)) + blob
        (self.steam / "appcache").mkdir(exist_ok=True)
        (self.steam / "appcache" / "appinfo.vdf").write_bytes(out + bytes(4))

    def scan(self) -> dict:
        return {g.folder.name: g for g in games.scan_steam()}

    def test_a_creation_kit_in_the_games_folder_does_not_rename_it(self):
        # whichever manifest is read last
        for game, kit, folder in ((100, 200, "Stars"), (400, 300, "Fall")):
            self.install(game, f"{folder} Game", folder, exes=[("Game.exe", 200)])
            self.install(kit, f"{folder}: Creation Kit", folder, kind="tool")
        self.install(500, "Far Game", "Far", exes=[("Far.exe", 200)])
        self.install(600, "Far Editor", "Far", kind="Tool")     # only its type tells
        got = self.scan()
        self.assertEqual({k: (g.name, g.appid) for k, g in got.items()},
                         {"Stars": ("Stars Game", 100), "Fall": ("Fall Game", 400), "Far": ("Far Game", 500)})
        self.assertFalse(any(games.is_non_game(g) for g in got.values()))

    def test_tools_and_programs_are_left_out_unless_there_is_a_reason(self):
        self.install(1, "Paint Studio", "Paint", kind="application", exes=[("paint.exe", 200)])
        self.install(2, "Level Maker", "Maker", kind="tool", exes=[("maker.exe", 200)])
        self.install(3, "Old Console", "Console", kind="application", launch=[("retroarch.exe", "")],
                     exes=[("retroarch.exe", 200)])
        kept = self.install(4, "Set Up", "SetUp", kind="tool", exes=[("a.exe", 200)])
        (kept / "dlss5-autopilot.json").write_text("{}", encoding="utf8")
        self.install(5, "A Demo", "Demo", kind="demo", exes=[("demo.exe", 200)])
        deep = self.install(6, "Bench", "Bench", kind="application", launch=[("bin/x64/bench.exe", "")],
                            exes=[("bin/x64/bench.exe", 200)])
        (deep / "bin" / "x64" / "dlss5-autopilot.json").write_text("{}", encoding="utf8")
        self.assertEqual(set(self.scan()), {"Console", "SetUp", "Demo", "Bench"})
        self.assertIn("Paint", str(self.logs.call_args_list))   # and the log says which

    def test_steams_title_is_used_where_the_manifest_has_none(self):
        self.install(204, "appid_204", "Castle", exes=[("castle.exe", 200)])
        self.install(205, "Named", "Named", exes=[("n.exe", 200)])
        self.assertEqual({g.name for g in self.scan().values()}, {"Real 204", "Named"})

    def test_the_program_steam_starts_wins_over_a_larger_one(self):
        folder = self.install(7, "Witch", "Witch", launch=[("Witch.exe", ""), ("Witch_beta.exe", "")],
                              exes=[("witch.exe", 3000), ("WitchTools.exe", 9000)])
        self.set(pe, "find_game_exes", lambda f, seconds=None: [folder / "WitchTools.exe", folder / "witch.exe"])
        g = games.enrich(self.scan()["Witch"])
        self.assertEqual((str(g.exe), g.exe_from), (str(folder / "witch.exe"), "store"))   # as the disk spells it
        self.assertEqual(games.manual(folder).exe, folder / "witch.exe")
        self.assertEqual(games.manual(folder).appid, 7)

    def test_a_program_that_only_starts_the_game_is_not_used(self):
        for i, said in enumerate(("PlayIt.exe", "GameLauncher.exe", "../Elsewhere.exe", "C:/Windows/explorer.exe",
                                  "steam://open/tools", "missing.exe", "start.bat")):
            folder = self.install(20 + i, f"G{i}", f"G{i}", launch=[(said, "")],
                                  exes=[(f"G{i}.exe", 90_000), ("PlayIt.exe", 300), ("GameLauncher.exe", 300)])
            program(self.common / "Elsewhere.exe")
            with self.subTest(said=said):
                self.assertEqual(games.enrich(self.scan()[f"G{i}"]).exe, folder / f"G{i}.exe")

    def test_the_graphics_api_steam_asks_for(self):
        self.set(pe, "detect_api", lambda exe: ("DX11", "imports d3d11.dll"))
        folder = self.install(8, "Steel", "Steel", launch=[("Steel.exe", "-noraytracing -d3d12"), ("Old.exe", "")],
                              exes=[("Steel.exe", 5000), ("Old.exe", 200)])
        self.install(9, "Choice", "Choice", launch=[("c.exe", ""), ("c.exe", "-dx12")], exes=[("c.exe", 200)])
        got = self.scan()
        g = games.enrich(got["Steel"])
        self.assertEqual((g.api, g.api_detected), ("DX12", "DX12"))
        self.assertIn("Steam", g.api_why)
        self.assertEqual(games.enrich(got["Choice"]).api, "DX11")   # an option in the menu is no default
        g.exe = folder / "Old.exe"
        self.assertEqual(games.enrich(g, chosen=True).api, "DX11")
        g.exe = folder / "Steel.exe"
        games.set_api_override(folder, "DX9")
        self.assertEqual((games.enrich(g, chosen=True).api, g.api_detected), ("DX9", "DX12"))
        for flag, api in (("-vulkan", "Vulkan"), ("-opengl", "OpenGL")):
            asked = steaminfo.api_of(steaminfo.App(1, launch=(steaminfo.Launch("a.exe", flag),)))
            self.assertEqual(asked, api)
            self.assertIn(asked, games.APIS)

    def test_app_data_is_read_once_until_steam_writes_it_again(self):
        for i in (11, 12, 13):
            self.install(i, f"N{i}", f"N{i}", exes=[("a.exe", 200)])
        with patch.object(steaminfo, "read", side_effect=steaminfo.read) as read:
            found = [games.Game("x", self.common / f"N{i}", appid=i) for i in (11, 12, 13)]
            self.assertEqual([games.steam_app(g).name for g in found], ["Real 11", "Real 12", "Real 13"])
            self.assertEqual(read.call_count, 1)
            self.assertIsNone(games.steam_app(games.Game("x", self.root)))
            self.apps[11]["appinfo"]["common"]["name"] = "Another title"
            self.publish()
            self.assertEqual(games.steam_app(found[0]).name, "Another title")
            self.assertEqual(read.call_count, 2)

    def test_steams_number_survives_the_saved_library(self):
        self.install(31, "Kept", "Kept", launch=[("k.exe", "")], exes=[("k.exe", 200)])
        g = games.enrich(self.scan()["Kept"])
        library.save([g], {}, "1", 0)
        again = self.reload()[0][0]
        self.assertEqual((again.appid, again.exe_from), (31, "store"))


class SteamsFiles(Case):
    def read(self, *launch: dict, longer: dict | None = None) -> dict:
        """What is known about app 2, which stands between two others."""
        app = {"appinfo": {"common": {"name": "Two", "type": "Game"},
                           "config": {"launch": {str(i): entry for i, entry in enumerate(launch)}}}}
        other = {"appinfo": {"common": {"name": "Other", "type": "game"}}}
        folder = self.root / "appcache" / "appinfo"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "appinfo_00.vdf").write_bytes(shard({1: other, 2: app, 3: other}, longer or {}))
        return steaminfo.read(self.root, [1, 2, 3])

    def starts(self, *launch: dict) -> list[str]:
        return [entry.exe for entry in self.read(*launch)[2].launch]

    def test_a_longer_entry_does_not_cost_the_whole_file(self):
        for longer in ({}, {1: 8}, {1: 4, 2: 8, 3: 4}):
            got = self.read({"executable": "two.exe"}, longer=longer)
            self.assertEqual([(i, got[i].name) for i in sorted(got)], [(1, "Other"), (2, "Two"), (3, "Other")], longer)
            self.assertEqual(got[2].starts, "two.exe")

    def test_a_table_that_does_not_add_up_is_not_read(self):
        data = bytearray(shard({1: {"name": "One"}}, {}))
        struct.pack_into("<I", data, 20, 80 + 4)
        with self.assertRaises(ValueError):
            steaminfo._from_shard(bytes(data), {1}, {})

    def test_programs_of_other_branches_are_not_the_one_steam_starts(self):
        # as Steam writes it: another case, several branches in one text, "public" for everybody's
        self.assertEqual(self.starts({"executable": "old.exe", "config": {"BetaKey": "legacy, qa"}},
                                     {"executable": "new.exe", "config": {"BetaKey": "public,staging"}},
                                     {"executable": "tool.exe", "config": {"BetaKey": "Default"}},
                                     {"executable": "plain.exe"}), ["new.exe", "tool.exe", "plain.exe"])

    def test_a_program_for_32_bit_windows_counts_only_alone(self):
        old = {"executable": "Bin/game.exe", "config": {"osarch": "32"}}
        new = {"executable": "Bin64/game.exe", "config": {"osarch": "64"}}
        self.assertEqual(self.starts(old, new), ["Bin64/game.exe"])
        self.assertEqual(self.starts(old), ["Bin/game.exe"])


class Xbox(Case):
    MANIFEST = '<Package><Identity Name="A.B" ProcessorArchitecture="{}"/></Package>'

    def package(self, name, config, bits="x64") -> Path:
        folder = self.root / "XboxGames" / name / "Content"
        folder.mkdir(parents=True)
        (folder / "appxmanifest.xml").write_text(self.MANIFEST.format(bits), encoding="utf8")
        (folder / "MicrosoftGame.config").write_text(f"<Game>{config}</Game>", encoding="utf8")
        return folder

    def scan(self) -> dict:
        real = Path
        # the one drive of this test
        self.set(emulators, "drive_letters", lambda always: "Q")
        with patch.object(games, "Path", lambda *a: real(str(real(*a)).replace("Q:\\", f"{self.root}\\"))):
            return {g.folder.parent.name: g for g in games.scan_xbox()}

    def test_a_protected_game_gets_its_architecture_from_the_package(self):
        folder = self.package("Sky", '<ExecutableList><Executable Name="Binaries\\Sky.exe"/></ExecutableList>'
                                     '<ShellVisuals DefaultDisplayName="Sky Deluxe"/>')
        exe = program(folder / "Binaries" / "Sky.exe")
        program(folder / "Sky.exe")
        g = self.scan()["Sky"]
        self.assertEqual((g.name, g.exe, g.exe_from), ("Sky Deluxe", exe, "store"))
        self.protect(exe)
        games.enrich(g)
        self.assertEqual((g.bitness, g.exe_warning), (64, games.XBOX_EXE_HINT))
        library.save([g], {}, "1", 0)
        self.assertEqual(self.reload()[0][0].bitness, 64)
        self.assertEqual(games.manual(exe).bitness, 64)         # the package's files lie a folder higher
        games.set_bitness_override(folder, 32)
        self.assertEqual(games.enrich(g).bitness, 32)           # the person's own choice first
        self.assertEqual(self.reload()[0][0].bitness, 32)
        g.api = "DX12"
        self.assertTrue(installer.check_supported(g)[0])

    def test_neutral_says_nothing(self):
        folder = self.package("Any", "", bits="neutral")
        self.assertIsNone(games.protected_bitness(folder))
        self.assertIsNone(games.protected_bitness(self.root))

    def test_an_expansion_is_not_listed_unless_we_installed_into_it(self):
        dlc = '<DesktopRegistration><MainPackageDependency Name="A.Base"/></DesktopRegistration>'
        self.package("Race", '<ExecutableList><Executable Name="race.exe"/></ExecutableList>')
        self.package("Race Expansion", dlc)
        (self.package("Race Old", dlc) / "dlss5-autopilot.json").write_text("{}", encoding="utf8")
        self.assertEqual(set(self.scan()), {"Race", "Race Old"})


class Riot(Case):
    def scan(self, scan, lists: dict):
        """`scan` over these uninstall lists: {key path of the list: {key: values}}."""
        class Key(dict):
            def __exit__(self, *_exc):
                return False

            def __enter__(self):
                return self

        def open_key(parent, name):
            if isinstance(parent, str):
                if f"{parent}/{name}" not in lists:
                    raise OSError("no such key")
                return Key(lists[f"{parent}/{name}"])
            return Key(parent[name])

        def enum_key(key, i):
            if i >= len(key):
                raise OSError("no more")
            return list(key)[i]

        def query(key, name):
            if name not in key:
                raise OSError("no such value")
            return key[name], 1
        fake = types.SimpleNamespace(HKEY_LOCAL_MACHINE="machine", HKEY_CURRENT_USER="user", OpenKey=open_key,
                                     EnumKey=enum_key, QueryValueEx=query)
        with patch.dict(sys.modules, winreg=fake):
            return [(g.name, g.folder, g.source) for g in scan()]

    def test_battle_net_games_by_the_command_that_uninstalls_them(self):
        """Their keys carry no more than the name, in the list of 32-bit programs."""
        folder = {}
        for name in ("Sanctuary", "Azeroth", "Battle.net", "Tool"):
            folder[name] = self.root / name
            folder[name].mkdir()

        def entry(name, uid, by=r"C:\ProgramData\Battle.net\Agent\Blizzard Uninstaller.exe"):
            return {"DisplayName": name, "InstallLocation": str(folder[name]),
                    "UninstallString": f'"{by}" --lang=enUS --uid={uid} --displayname="{name}"'}
        path = r"Microsoft\Windows\CurrentVersion\Uninstall"
        got = self.scan(games.scan_battlenet, {
            rf"machine/SOFTWARE\{path}": {"Tool": entry("Tool", "x", r"C:\Tools\not-battle.net.example\un.exe")},
            rf"machine/SOFTWARE\WOW6432Node\{path}": {
                "Sanctuary": entry("Sanctuary", "fenris"), "Battle.net": entry("Battle.net", "battle.net"),
                "Azeroth": entry("Azeroth", "wow_enus"), "No command": {"InstallLocation": str(folder["Tool"])}}})
        self.assertEqual(got, [("Sanctuary", folder["Sanctuary"], "Battle.net"), ("Azeroth", folder["Azeroth"], "Battle.net")])

    def test_games_out_of_the_uninstall_list_without_the_client(self):
        arena, live = self.root / "Arena", self.root / "Tactics" / "Live"
        for d in (arena, live, self.root / "Client"):
            d.mkdir(parents=True)
        entries = {
            "Riot Game arena.live": ("Arena", arena), "Riot Game tactics.live": ("Tactics ", live),
            "Riot Game Riot_Client.": ("Riot Client ", self.root / "Client"),
            "Riot Game gone.live": ("Gone", self.root / "gone"), "Another Program": ("Another", arena),
            "Riot Game empty.live": ("Empty", ""), "Riot Vanguard": ("Riot Vanguard", self.root / "Client")}

        got = self.scan(games.scan_riot, {r"user/SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall": {
            key: {"DisplayName": title, "InstallLocation": str(folder).replace("\\", "/")}
            for key, (title, folder) in entries.items()}})
        # Tactics' folder is only called Live
        self.assertEqual(got, [("Arena", arena, "Riot"), ("Tactics", live, "Riot")])

    def test_it_is_one_of_the_stores(self):
        listed = games.Game("Arena", self.root, source="Riot")
        with patch.object(games, "scan_riot", return_value=[listed]):
            for name in ("steam", "epic", "gog", "ea", "ubisoft", "battlenet", "rockstar", "amazon", "itch", "heroic",
                         "xbox", "folders"):
                self.set(games, f"scan_{name}", list)
            self.assertEqual(games.list_games(emulators=False), [listed])


class StartersAndPicks(Case):
    def epic(self, launch: str) -> games.Game:
        folder = self.root / "Fort"
        manifests = self.root / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"
        manifests.mkdir(parents=True, exist_ok=True)
        (manifests / "a.item").write_text(json.dumps(
            {"DisplayName": "Fort", "InstallLocation": str(folder), "LaunchExecutable": launch}), encoding="utf8")
        self.enterContext(patch.dict(os.environ, PROGRAMDATA=str(self.root), LOCALAPPDATA=str(self.root)))
        return games.scan_epic()[0]

    def test_a_bootstrapper_beside_the_game_gives_way(self):
        bin_ = self.root / "Fort" / "Fort" / "Binaries" / "Win64"
        ship = program(bin_ / "FortClient-Win64-Shipping.exe", 4000)
        for name in ("FortBootstrapper.exe", "FortStarter.exe"):    # by its name; by what it starts
            program(bin_ / name, 3000)
            g = self.epic(f"Fort/Binaries/Win64/{name}")
            self.assertEqual(games.enrich(g).exe, ship)

    def test_an_extras_app_does_not_take_over(self):
        folder = self.root / "Fort"
        game = program(folder / "Fort.exe", 4000)
        extras = program(folder / "FortDigitalExtras-Win64-Shipping.exe", 90_000)
        self.set(pe, "find_game_exes", lambda f, seconds=None: [extras, game])
        self.assertEqual(games.enrich(self.epic("Fort.exe")).exe, game)

    def test_an_install_beside_a_program_that_no_longer_counts_is_still_found(self):
        folder = self.root / "Palace"
        old = program(folder / "epic" / "Launcher.exe")
        ship = program(folder / "epic" / "Game" / "Palace" / "Binaries" / "Win64" / "Palace-Win64-Shipping.exe", 4000)
        self.assertEqual(games.manual(folder).candidates, [ship])
        (old.parent / "dlss5-autopilot.json").write_text('{"exe": "Launcher.exe"}', encoding="utf8")
        g = games.manual(folder)
        self.assertEqual((g.exe, g.install_dir, g.installed), (old, old.parent, True))
        # a folder where nothing counts at all any more
        tool = program(self.root / "Mod" / "Utils" / "busybox64.exe")
        for name in ("Mod.dll", "Mod.runtimeconfig.json"):
            (self.root / "Mod" / name).touch()
        self.assertIsNone(games.manual(self.root / "Mod").exe)
        (tool.parent / "dlss5-autopilot.json").write_text('{"exe": "busybox64.exe"}', encoding="utf8")
        g = games.manual(self.root / "Mod")
        self.assertEqual((g.exe, g.installed, g.error, g.bitness), (tool, True, "", 64))

    def test_what_was_picked_in_the_settings_stays(self):
        folder = self.root / "Fort"
        ship = program(folder / "Binaries" / "Win64" / "Fort-Win64-Shipping.exe", 4000)
        stub = program(folder / "Fort.exe", 300)
        g = games.enrich(self.epic("Fort.exe"))
        self.assertEqual(g.exe, ship)
        g.exe = stub
        games.enrich(g, chosen=True)
        library.save([g], {}, "1", 0)
        again = games.enrich(self.reload()[0][0])           # as after a restart, when the folder changed
        self.assertEqual((again.exe, again.exe_from), (stub, "hand"))


class FoldersOfGames(Case):
    """A folder that only says games are kept in it is neither a title nor a
    game: "games" was shared as the name of The Black Ice (dlss5-aio#5)."""
    SHIP = "Ice-Win64-Shipping.exe"

    def test_the_title_comes_from_the_game_not_from_the_folder_it_is_kept_in(self):
        for i, (folder, exe, title) in enumerate((
                ("games", f"TheBlackIce/Binaries/Win64/{self.SHIP}", "TheBlackIce"),
                ("Games", f"Binaries/Win64/{self.SHIP}", "Ice"),
                ("Game", self.SHIP, "Ice"),
                ("Juegos/Bayonetta", "Bayonetta.exe", "Bayonetta"),
                ("Game", "Game.exe", "Game"),
                ("Black Ice", "Game/Ice.exe", "Black Ice"),
                ("XboxGames/Black Ice/Content", "Ice.exe", "Black Ice"),
                ("steamapps/common/ELDEN RING/Game", "eldenring.exe", "ELDEN RING"),
                ("Games/ELDEN RING/Game", "eldenring.exe", "ELDEN RING"))):
            with self.subTest(folder=folder, exe=exe):
                d = self.root / str(i) / folder
                program(d / exe, 4000)
                self.assertEqual(games.manual(d).name, title)
                g = games.Game(name=d.name, folder=d, source="Folder")
                self.assertEqual(games.enrich(g).name, title)

    def test_a_title_a_store_gave_stays(self):
        exe = program(self.root / "Games" / "Ice.exe", 4000)
        g = games.enrich(games.Game(name="The Black Ice", folder=exe.parent, source="Steam"))
        self.assertEqual((g.exe, g.name), (exe, "The Black Ice"))

    def test_a_title_taken_from_a_program_follows_the_program(self):
        """Frozen, the card and a shared result named another game."""
        d = self.root / "Games"
        ice, bay = program(d / "Black Ice" / "Ice.exe", 9000), program(d / "Bayonetta" / "Bayonetta.exe", 4000)
        g = games.manual(d)
        self.assertEqual((g.name, g.exe), ("Black Ice", ice))
        g.exe = bay
        self.assertEqual(games.enrich(g, chosen=True).name, "Bayonetta")
        # one game went, another came
        g = games.manual(d)
        ice.unlink()
        self.assertEqual((games.enrich(g).name, g.exe), ("Bayonetta", bay))

    def test_a_whole_drive_has_no_name_of_its_own(self):
        top = Path(self.root.anchor)
        self.assertEqual(games.title_of(top, top / "Ice" / "Binaries" / "Win64" / self.SHIP), "Ice")
        self.assertEqual(games.title_of(top, top / self.SHIP), "Ice")
        self.assertEqual(games.title_of(top, None), str(top))

    def test_every_game_in_a_folder_of_games_is_added(self):
        d = self.root / "Games"
        ice, bay = program(d / "Black Ice" / "Ice.exe", 4000), program(d / "Bayonetta" / "Bayonetta.exe", 4000)
        (d / "Saves").mkdir()
        program(d / "SteamLibrary" / "steamapps" / "common" / "Third" / "Third.exe", 4000)
        self.assertEqual({(g.name, g.exe) for g in games.picked(d)}, {("Black Ice", ice), ("Bayonetta", bay)})

    def picked(self, d: Path) -> list:
        return sorted((g.name, g.folder.relative_to(d).as_posix()) for g in games.picked(d))

    def folder(self, *files: str, name: str = "Games") -> Path:
        d = Path(tempfile.mkdtemp(dir=self.root)) / name
        for x in files:
            if x.endswith("/"):
                (d / x).mkdir(parents=True)
            else:
                program(d / x, 4000)
        return d

    def test_one_game_in_such_a_folder_keeps_its_own(self):
        """Not the folder of games: another game in it would be read as this one."""
        for beside in ("Saves/", "SteamLibrary/steamapps/common/Third/Binaries/Win64/Third-Win64-Shipping.exe",
                       "Lossless Scaling/LosslessScaling-Win64-Shipping.exe"):
            with self.subTest(beside=beside):
                self.assertEqual(self.picked(self.folder("Black Ice/Ice.exe", beside)), [("Black Ice", "Black Ice")])

    def test_what_comes_with_games_is_not_a_game(self):
        self.assertEqual(self.picked(self.folder(
            "Black Ice/Ice.exe", "_Redist/vc_redist.x64.exe", "DirectX/DXSETUP.exe", "Installers/setup_ice.exe",
            "Old/unins000.exe")), [("Black Ice", "Black Ice")])
        self.assertEqual(self.picked(self.folder(
            "Fortnite/Fortnite.exe", "Launcher/EpicGamesLauncher.exe", "DirectXRedist/DXSETUP.exe",
            name="Epic Games")), [("Fortnite", "Fortnite")])

    def test_the_folders_of_the_stores(self):
        two = ("Alpha/Alpha.exe", "Beta/Beta.exe")
        d = self.folder(*("steamapps/common/" + x for x in two), name="SteamLibrary")
        want = [(x, f"steamapps/common/{x}") for x in ("Alpha", "Beta")]
        self.assertEqual(self.picked(d), want)
        self.assertEqual(len(self.picked(d / "steamapps")), 2)
        d = self.folder("GalaxyClient.exe", "client.dll", *("Games/" + x for x in two), name="GOG Galaxy")
        self.assertEqual(self.picked(d), [("Alpha", "Games/Alpha"), ("Beta", "Games/Beta")])
        d = self.folder(*("GOG Games/" + x for x in two), "Epic Games/Gamma/Gamma.exe")
        self.assertEqual([x for x, _f in self.picked(d)], ["Alpha", "Beta"])
        d = self.folder("Epic Games/Gamma/Gamma.exe", "Ubisoft/Delta/Delta.exe")
        self.assertEqual([x for x, _f in self.picked(d)], ["Delta", "Gamma"])
        d = self.folder("Black Ice/Content/Ice.exe", "Bayonetta/Content/Bayonetta.exe", "GameSave/", name="XboxGames")
        self.assertEqual(self.picked(d), [("Bayonetta", "Bayonetta/Content"), ("Black Ice", "Black Ice/Content")])

    def test_a_tool_beside_the_games_does_not_stand_for_them(self):
        for beside in (("7z2409-x64.exe", "System/"), ("x86/helper.exe",),
                       ("Tools/LevelEditor.exe", "Mods/ModManager.exe")):
            with self.subTest(beside=beside):
                self.assertEqual(self.picked(self.folder("Alpha/Alpha.exe", "Beta/Beta.exe", *beside)),
                                 [("Alpha", "Alpha"), ("Beta", "Beta")])

    def test_a_game_with_several_programs_beside_it_is_not_lost(self):
        """Nothing tells its editor from another game, so all are listed."""
        for ice in (("Ice.exe", "ice.dll"), ("bin/x64/Ice.exe",)):
            for mods in ("ModManager/ModManager.exe", "ModManager/ModManager-Win64-Shipping.exe"):
                with self.subTest(ice=ice, mods=mods):
                    d = self.folder(*ice, mods, "WorldBuilder/WorldBuilder.exe")
                    got = games.picked(d)
                    self.assertEqual([(g.folder, g.exe) for g in got[:1]], [(d, d / ice[0])])
                    self.assertEqual({g.name for g in got[1:]}, {"ModManager", "WorldBuilder"})

    def test_a_store_s_own_program_is_not_a_game(self):
        self.assertEqual(self.picked(self.folder(
            "Battle.net.exe", "x.dll", "Battle.net.15123/Battle.net.exe", "Diablo IV/Diablo IV.exe",
            name="Battle.net")), [("Diablo IV", "Diablo IV")])
        self.assertEqual(self.picked(self.folder(
            "Riot Client/RiotClientServices.exe", "VALORANT/live/VALORANT.exe", name="Riot Games")),
            [("VALORANT", "VALORANT")])
        d = self.folder("Ubisoft Game Launcher/UbisoftConnect.exe", "Ubisoft Game Launcher/upc.dll",
                        "Ubisoft Game Launcher/games/Anno/Anno.exe", name="Ubisoft")
        for at in (d, d / "Ubisoft Game Launcher"):
            self.assertEqual([(g.name, g.folder.name) for g in games.picked(at)], [("Anno", "Anno")])
        d = self.folder("Ubisoft Game Launcher/UbisoftConnect.exe", "Ubisoft Game Launcher/games/",
                        "Ubisoft Game Launcher Core/UpcElevationService.exe", name="Ubisoft")
        self.assertEqual((games.picked(d), games.picked(d / "Ubisoft Game Launcher")), ([], []))
        d = self.folder("Ubisoft Game Launcher/UbisoftConnect.exe", "Ubisoft Game Launcher/shareplay/shareplay.exe",
                        name="Ubisoft")
        self.assertEqual(games.picked(d), [])
        d = self.folder("Library/Alpha/Alpha.exe", name="Amazon Games")
        self.assertEqual(self.picked(d), [("Alpha", "Library/Alpha")])

    def test_a_folder_that_leads_back_to_itself_ends(self):
        d = self.folder("Alpha/Alpha.exe")
        _winapi.CreateJunction(str(d), str(d / "GOG Games"))
        self.addCleanup(os.rmdir, d / "GOG Games")
        self.assertEqual([g.name for g in games.picked(d)], ["Alpha"])

    def test_a_game_with_such_a_name_stays_one_game(self):
        for files, name in ((("Ice.exe", "ice.dll", "Tools/Tool.exe", "Server/Server.exe"), "Games"),
                            (("Engine/Binaries/Win64/Prereq.exe", f"Ice/Binaries/Win64/{self.SHIP}", "Other/a.exe"),
                             "Games"),
                            (("Ice.exe",), "Games"), (("One/One.exe", "Two/Two.exe"), "Collection"),
                            (("Ice.exe", "Tools/LevelEditor.exe"), "Games"),
                            (("Ice.exe", "Mods/ModManager.exe"), "Games"),
                            (("bin/Ice.exe", "Kit/Kit.exe"), "Games")):
            with self.subTest(files=files):
                d = self.folder(*files, name=name)
                got = games.picked(d)
                self.assertEqual([g.folder for g in got], [d])
                if "Ice.exe" in files:
                    self.assertEqual(got[0].exe, d / "Ice.exe")
        self.assertEqual(len(games.picked(self.folder("Ice.exe") / "Ice.exe")), 1)
        self.assertEqual([g.exe for g in games.picked(self.root / "gone" / "Games")], [None])

    def test_an_entry_of_2_x_for_the_whole_folder_is_split_when_it_is_added_again(self):
        """It stood for one of them. What was chosen for it goes there, also
        when the game's own folder starts another program."""
        self.set(covers, "ROOT", self.root / "covers")
        for more in ((), ("Alpha/Config.exe",)):
            with self.subTest(more=more):
                d = self.folder("Alpha/Alpha.exe", *more, "Beta/Beta.exe")
                if more:
                    program(d / more[0], 90000)
                prefs.set_(ctl_library.MANUAL_KEY, [str(d)])
                games.set_api_override(d, "DX12")
                prefs.set_(ctl_library.NAMES_KEY, {ctl_library.name_key(d): "Mine", "other": "x"})
                # left alone until then: a drive can be away
                old, = ctl_library.with_manual([])
                self.assertEqual((old.folder, old.api, prefs.get(ctl_library.MANUAL_KEY)), (d, "DX12", [str(d)]))
                dlssupdate.set_held(old, True)
                picture = covers.dir_of(old) / "user-cover.png"
                picture.parent.mkdir(parents=True)
                picture.write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(64))
                found = games.picked(d)
                a, b = found
                # nothing on screen: the program a scan would show
                self.assertIs(ctl_library._by_own_folders(d, found, old.exe if more else None), a)
                self.assertEqual((a.name, a.folder, b.name), ("Alpha", d / "Alpha", "Beta"))
                self.assertFalse(ctl_library.added(d))
                self.assertEqual((a.api, games.api_override(b.folder), games.api_override(d)), ("DX12", "", ""))
                self.assertEqual(prefs.get(ctl_library.NAMES_KEY),
                                 {ctl_library.name_key(a.folder): "Mine", "other": "x"})
                self.assertEqual([dlssupdate.held(g) for g in (a, b, old)], [True, False, False])
                self.assertEqual((list(covers.user(a)), covers.user(b)), (["cover"], {}))

    def test_an_entry_that_stands_for_something_else_is_not_split(self):
        d = self.folder("Zeta/Zeta.exe", "Epic Games/Gamma/Gamma-Win64-Shipping.exe")
        prefs.set_(ctl_library.MANUAL_KEY, [str(d)])
        games.set_api_override(d, "DX9")
        found = games.picked(d)
        self.assertEqual([g.name for g in found], ["Zeta"])
        self.assertIsNone(ctl_library._by_own_folders(d, found, None))
        # a scan would show Zeta by now, the card shows a game whose drive is away
        found = games.picked(d)
        self.assertIsNone(ctl_library._by_own_folders(d, found, d / "Alpha" / "Alpha.exe"))
        self.assertEqual((ctl_library.added(d), games.api_override(d), games.api_override(found[0].folder)),
                         (True, "DX9", ""))

    def test_a_game_removed_from_beside_such_a_game_stays_removed(self):
        d = self.folder("Ice.exe", "ice.dll", "ModManager/ModManager.exe", "WorldBuilder/WorldBuilder.exe")
        prefs.set_(ctl_library.MANUAL_KEY, [str(d), str(d / "WorldBuilder")])
        self.assertEqual([g.name for g in ctl_library.with_manual([])], ["Ice", "WorldBuilder"])

    def test_a_game_s_own_folder_wins_over_the_one_it_is_kept_in(self):
        d = self.folder("Beta/Beta.exe")
        shelf, own = games.manual(d), games.manual(d / "Beta")
        for both in ([shelf, own], [own, shelf]):
            self.assertEqual(games.same_exe_once(both), [own])
        # ... unless something was chosen for that
        games.set_api_override(d, "DX9")
        self.assertEqual(games.same_exe_once([own, shelf]), [shelf])

    def test_a_folder_named_gog_games_is_still_listed(self):
        """Games moved from another PC are in no registry; hiding the folder
        would hide what is installed in it."""
        self.assertNotIn("gog games", games.STORE_FOLDERS)


class KnownPrograms(Case):
    def test_baldur_s_gate_3_is_read_by_its_program(self):
        """bg3.exe carries Direct3D 12 names and draws with Vulkan."""
        for name, api in (("bg3.exe", "Vulkan"), ("bg3_dx11.exe", "DX11")):
            exe = program(self.root / name[:-4] / name, 4000)
            exe.write_bytes(exe.read_bytes() + (b"d3d12.dll\0D3D12Core\0" if api == "Vulkan" else b"d3d11.dll\0"))
            self.assertEqual(games.manual(exe).api, api)
            line, = dlss.quirks(exe, api)
            self.assertIn("pick the one you play", line)
        # set by hand, the person's word stands
        games.set_api_override(exe.parent.parent / "bg3", "DX11")
        self.assertEqual(games.manual(self.root / "bg3" / "bg3.exe").api, "DX11")

    def test_elden_ring_says_what_its_anti_cheat_means(self):
        for name, app in (("eldenring.exe", "1245620"), ("nightreign.exe", "2622380")):
            line, = dlss.quirks(Path(name), "DX12")
            for word in ("Easy Anti-Cheat", "offline", name, app, "no DLSS"):
                self.assertIn(word, line)


class DesktopPrograms(Case):
    def pet(self, *files: str, deps: dict | None = None) -> Path:
        folder = Path(tempfile.mkdtemp(dir=self.root))
        exe = program(folder / "Pet.exe")
        (folder / "Pet.runtimeconfig.json").write_text(json.dumps({"runtimeOptions": {"includedFrameworks": [
            {"name": "Microsoft.NETCore.App"}, {"name": "Microsoft.WindowsDesktop.App"}]}}), encoding="utf8")
        if deps is not None:
            (folder / "Pet.deps.json").write_text(json.dumps(deps), encoding="utf8")
        for name in files:
            (folder / name).touch()
        return exe

    def test_a_wpf_program_is_listed_as_not_suitable(self):
        exe = self.pet("SkiaSharp.dll", "PresentationCore.dll", deps={"libraries": {"NAudio/2.0": {}}})
        g = games.manual(exe.parent)
        self.assertEqual((g.exe, g.error), (exe, games.DESKTOP_APP))
        self.assertEqual(installer.check_supported(g), (False, games.DESKTOP_APP))
        library.save([g], {}, "1", 0)
        # the person knows better: also without another look at the folder
        games.set_api_override(g.folder, "DX11")
        self.assertEqual((self.reload()[0][0].error, self.reload()[0][0].api), ("", "DX11"))
        self.assertEqual(games.enrich(g).error, "")

    def test_a_game_made_with_dotnet_is_a_game(self):
        for exe in (self.pet("MonoGame.Framework.dll"), self.pet("SDL2.dll"),
                    self.pet(deps={"libraries": {"SharpDX.Direct3D11/4.2.0": {}}})):
            self.assertFalse(games.desktop_app(exe), os.listdir(exe.parent))
            self.assertEqual(games.manual(exe.parent).error, "")
        own = self.pet()
        self.assertEqual(games.manual(own.parent).error, games.DESKTOP_APP)
        (own.parent / "Engine.dll").write_bytes(b"MZ d3d12.dll" + bytes(600_000))
        self.assertEqual((games.manual(own.parent).error, games.manual(own.parent).api), ("", "DX12"))
        plain = program(self.root / "plain" / "Game.exe")
        self.assertFalse(games.desktop_app(plain))
        installed = self.pet()
        (installed.parent / "dlss5-autopilot.json").write_text('{"exe": "Pet.exe"}', encoding="utf8")
        self.assertEqual(games.manual(installed.parent).error, "")


class CutShort(Case):
    """A search under a time limit: marked, repeated once with more time."""

    def setUp(self):
        super().setUp()
        self.folder = self.root / "Dungeon"
        self.right = program(self.folder / "deep" / "Dungeon.exe", 5000)
        self.wrong = program(self.folder / "ModManager.exe", 300)
        self.asked: list = []
        self.slow = True
        self.set(pe, "find_game_exes", self.find)
        self.set(pe, "cut_short", lambda folder: self.slow)

    def find(self, folder, seconds=None):
        self.asked.append(seconds)
        return [self.wrong] if self.slow and seconds is None else [self.right, self.wrong]

    def test_read_again_once_at_the_next_start(self):
        g = games.enrich(games.Game("Dungeon", self.folder, source="Steam"))
        self.assertEqual((g.exe, g.partial), (self.wrong, True))
        library.save([g], {(str(g.folder), str(g.exe)): (True,)}, "1", 0)
        (g,), rows, changed = self.reload()
        self.assertTrue(g.partial)
        self.assertEqual((changed, rows), ([g], {}))
        games.enrich(g)                     # still slow, but it had the time now
        self.assertEqual(self.asked, [None, games.RETRY_SECONDS])
        self.assertGreater(games.RETRY_SECONDS, foldertree.SECONDS)
        self.assertEqual((g.exe, g.partial), (self.right, False))
        library.save([g], {}, "1", 0)
        self.assertEqual(self.reload()[2], [])      # for good

    def test_a_named_program_is_kept_by_the_repeat(self):
        program(self.folder / "Mine.exe", 4000)
        for who in ("store", "file"):
            g = games.Game("Dungeon", self.folder, exe=self.folder / "Mine.exe", exe_from=who)
            games.enrich(games.enrich(g))
            self.assertEqual(g.exe.name, "Mine.exe")
        g = games.enrich(games.Game("Dungeon", self.folder))
        g.exe = self.wrong
        games.enrich(g, chosen=True)
        self.assertTrue(g.partial)          # its list of programs is still short
        games.enrich(g)
        self.assertEqual((g.exe, g.candidates, g.partial), (self.wrong, [self.right, self.wrong], False))

    def test_a_repeat_that_finds_nothing_keeps_what_was_known(self):
        g = games.enrich(games.Game("Dungeon", self.folder))
        self.set(pe, "find_game_exes", lambda folder, seconds=None: [])
        games.enrich(g)
        self.assertEqual((g.exe, g.partial), (self.wrong, False))

    def test_a_count_limit_is_not_a_reason(self):
        self.slow = False
        self.assertFalse(games.enrich(games.Game("Dungeon", self.folder)).partial)


class SeveralAtOnce(Case):
    def test_in_order_and_sharing_the_folders(self):
        listed = []
        for i in range(12):
            program(self.root / f"g{i}" / "sub" / f"g{i}.exe")
            listed.append(games.Game(f"Game {11 - i:02}", self.root / f"g{i}"))
        self.set(games, "list_games", lambda progress=None: list(listed))
        self.set(emulators, "spins", lambda drive: False)
        both, seen, main = threading.Barrier(4, timeout=10), [], threading.get_ident()
        real = games.enrich

        def enrich(g):
            if g in listed[:4]:
                both.wait()                 # passes only when four are read at once
            seen.append((threading.get_ident(), foldertree._users))
            return real(g)
        self.set(games, "enrich", enrich)
        told = []
        found = games.scan_all(lambda text: told.append((threading.get_ident(), text)))
        self.assertEqual([g.name for g in found], [f"Game {i:02}" for i in range(12)])
        self.assertEqual(told, [(main, f"Inspecting games... {i}/12: {g.name}") for i, g in enumerate(listed, 1)])
        self.assertTrue(all(who != main and users for who, users in seen))
        self.assertEqual((foldertree._users, foldertree._kept), (0, {}))

    def test_two_at_a_time_with_a_hard_disk(self):
        found = [games.Game("a", Path("C:/a")), games.Game("b", Path("D:/b"))]
        self.set(emulators, "spins", lambda drive: drive == "D:")
        self.assertEqual((games.workers(found), games.workers(found[:1])), (2, 4))

    def test_a_drive_that_does_not_answer_counts_as_none(self):
        self.assertFalse(emulators.spins("\\\\server\\share"))
        self.assertFalse(emulators.spins(""))
        self.assertIsInstance(emulators.spins(self.root.drive), bool)


class EmulatorSearch(Case):
    def scan(self, *roots: Path) -> list[Path]:
        self.set(emulators, "_registry_locations", list)
        self.set(emulators, "_search_roots", lambda: list(roots))
        return [exe for _profile, exe in emulators.scan()]

    def test_each_folder_is_listed_once_and_two_levels_down(self):
        near = program(self.root / "a" / "b" / "Dolphin.exe")
        far = program(self.root / "a" / "b" / "c" / "xemu.exe")
        program(self.root / "a" / "b" / "c" / "d" / "Cemu.exe")
        program(self.root / ".hidden" / "Cemu.exe")
        real, read = os.scandir, []

        def scandir(path):
            read.append(os.path.relpath(path, self.root))
            return real(path)
        with patch.object(os, "scandir", scandir), foldertree.shared():
            found = self.scan(self.root, self.root / "a", self.root)
        self.assertEqual(found, [near, far])        # `far` is within reach of the second root only
        self.assertEqual(read, [".", "a", "a\\b", "a\\b\\c"])
        with patch.object(foldertree, "listing", side_effect=foldertree.listing) as listing:
            self.scan(self.root / "a", self.root / "a", self.root / "a" / "b" / "c")
        self.assertEqual(listing.call_count, 5)     # a, b, c; then c again and d

    def test_a_folder_that_cannot_be_read_costs_only_itself(self):
        exe = program(self.root / "open" / "Dolphin.exe")
        (self.root / "closed").mkdir()
        real = os.scandir

        def scandir(path):
            if str(path).endswith("closed"):
                raise PermissionError(5, "Access is denied")
            return real(path)
        with patch.object(os, "scandir", scandir):
            self.assertEqual(self.scan(self.root), [exe])


class EmulatorSettings(Case):
    def setUp(self):
        super().setUp()
        self.profile = next(p for p in emulators.PROFILES if p.key == "duckstation")
        self.exe = self.root / "Duck" / "duckstation.exe"
        self.exe.parent.mkdir()
        self.running: list = []
        self.set(watch, "procs", lambda: list(self.running))
        self.use(self.exe.parent / "settings.ini")

    def use(self, cfg: Path):
        self.cfg = cfg
        cfg.parent.mkdir(exist_ok=True)
        cfg.write_bytes(b"[GPU]\r\nRenderer = Vulkan\r\n")
        self.enterContext(patch.dict(emulators._BACKENDS, duckstation=replace(
            emulators._BACKENDS["duckstation"], locate=lambda _exe: [cfg])))

    def proc(self, name, path=""):
        return watch.Proc(1, 0, name, str(path))

    def test_an_open_emulator_would_write_the_change_away(self):
        before = self.cfg.read_bytes()
        self.running = [self.proc("DuckStation.exe", self.exe)]
        with self.assertRaisesRegex(OSError, "DuckStation.exe is running"):
            emulators.set_backend(self.profile, self.exe)
        self.assertEqual((self.cfg.read_bytes(), os.listdir(self.cfg.parent)), (before, ["settings.ini"]))
        self.running = []
        emulators.set_backend(self.profile, self.exe)
        changed = self.cfg.read_bytes()
        self.running = [self.proc("duckstation-qt-x64.exe")]       # its path refused: may be this one
        with self.assertRaisesRegex(OSError, "running"):
            emulators.restore_backend(self.profile, self.exe)
        self.assertEqual(self.cfg.read_bytes(), changed)
        self.assertIn("already", emulators.set_backend(self.profile, self.exe)[0])  # nothing to write
        self.running = []
        emulators.restore_backend(self.profile, self.exe)
        self.assertEqual(self.cfg.read_bytes(), before)

    def test_another_copy_matters_only_for_a_file_they_share(self):
        self.running = [self.proc("duckstation.exe", self.root / "Other" / "duckstation.exe"),
                        self.proc("explorer.exe", self.exe.parent / "explorer.exe")]
        emulators.set_backend(self.profile, self.exe)
        emulators.restore_backend(self.profile, self.exe)
        self.use(self.root / "Documents" / "settings.ini")
        with self.assertRaisesRegex(OSError, "running"):
            emulators.set_backend(self.profile, self.exe)

    def test_an_emulator_reached_through_a_junction_is_the_same_one(self):
        link = self.root / "Link"
        _winapi.CreateJunction(str(self.exe.parent), str(link))
        self.use(link / "settings.ini")
        self.running = [self.proc("duckstation.exe", self.exe)]     # Windows names the real folder
        with self.assertRaisesRegex(OSError, "running"):
            emulators.set_backend(self.profile, link / "duckstation.exe")

    def test_a_refused_write_names_the_protection_and_this_program(self):
        for refusal in (PermissionError(13, "Permission denied"), FileNotFoundError(2, "No such file")):
            with patch.object(tempfile, "NamedTemporaryFile", side_effect=refusal), \
                    self.assertRaises(OSError) as said:
                emulators.set_backend(self.profile, self.exe)
            self.assertIn("Controlled folder access", str(said.exception))
            self.assertIn(Path(sys.executable).name, str(said.exception))

    def test_a_backend_chosen_between_two_installs_is_the_one_that_comes_back(self):
        emulators.set_backend(self.profile, self.exe)
        chosen = self.cfg.read_bytes().replace(b"D3D12", b"OpenGL")
        self.cfg.write_bytes(chosen)
        with self.assertRaises(emulators.BackendChanged):
            emulators.restore_backend(self.profile, self.exe)
        emulators.set_backend(self.profile, self.exe)
        self.assertIn(b"D3D12", self.cfg.read_bytes())
        emulators.restore_backend(self.profile, self.exe)
        self.assertEqual(self.cfg.read_bytes(), chosen)
        self.assertEqual(sorted(p.name for p in self.cfg.parent.iterdir()), [self.cfg.name])

    def test_settings_written_by_a_closing_emulator_are_not_overwritten(self):
        newer = self.cfg.read_bytes() + b"Volume = 7\r\n"

        def closes():
            self.cfg.write_bytes(newer)
            return []
        self.set(watch, "procs", closes)
        with self.assertRaisesRegex(OSError, "changed"):
            emulators.set_backend(self.profile, self.exe)
        self.assertEqual((self.cfg.read_bytes(), os.listdir(self.cfg.parent)), (newer, ["settings.ini"]))

    def test_a_backend_chosen_later_is_told_apart(self):
        emulators.set_backend(self.profile, self.exe)
        self.cfg.write_bytes(self.cfg.read_bytes().replace(b"D3D12", b"OpenGL"))
        with self.assertRaises(emulators.BackendChanged):
            emulators.restore_backend(self.profile, self.exe)


if __name__ == "__main__":
    unittest.main()
