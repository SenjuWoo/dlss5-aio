"""Steam's app data, Unity's build settings and Xbox manifests, read from
files built here byte by byte."""
import os
import struct
import sys
os.environ.setdefault("DLSS5_AIO_OFFLINE", "1")   # tests never reach the publishers
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import engineinfo, steaminfo


def tree(value: dict, key) -> bytes:
    out = b""
    for k, v in value.items():
        if isinstance(v, dict):
            out += b"\0" + key(k) + tree(v, key)
        elif isinstance(v, str):
            out += b"\1" + key(k) + v.encode() + b"\0"
        else:
            out += b"\2" + key(k) + struct.pack("<i", v)
    return out + b"\x08"


NOITA = {"appinfo": {
    "common": {"name": "Noita", "type": "Game", "category": {"category_2": 1}},
    "config": {"launch": {
        "0": {"executable": "bin\\noita.exe", "arguments": "-dx11", "config": {"oslist": "windows"}},
        "1": {"executable": "noita_beta.exe", "config": {"betakey": "x"}},
        "2": {"executable": "noita.sh", "config": {"oslist": "linux"}}}}}}
ARENA = {"appinfo": {"common": {"name": "Arena", "type": "game", "category": {"category_36": 1, "category_8": 1}}}}


class Steam(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.steam = Path(tmp.name)
        self.cache = self.steam / "appcache"
        self.cache.mkdir()

    def keyed(self):
        names: list[str] = []

        def key(k):
            if k not in names:
                names.append(k)
            return struct.pack("<I", names.index(k))
        return names, key

    def shard(self, apps: dict, damage: int = 0) -> bytes:
        names, key = self.keyed()
        blobs, table = b"", b""
        for appid, value in apps.items():
            blob = bytes(20) + tree(value, key)
            if appid == damage:
                blob = blob[:30]
            table += struct.pack("<3I", appid, len(blobs), len(blob)) + bytes(68)
            blobs += blob
        strings = b"\0".join(n.encode() for n in names) + b"\0"
        return struct.pack("<9I", steaminfo.SHARD, 1, 0, 256, len(apps), len(table), len(names), len(strings),
                           len(blobs)) + bytes(8) + table + strings + blobs

    def check(self, got):
        self.assertEqual((got[881100].name, got[881100].type, got[881100].online), ("Noita", "game", ""))
        self.assertEqual([(x.exe, x.args) for x in got[881100].launch], [("bin/noita.exe", "-dx11")])
        self.assertEqual(steaminfo.api_of(got[881100]), "DX11")
        self.assertEqual(got[7].online, "VAC")

    def test_sharded_files(self):
        (self.cache / "appinfo").mkdir()
        (self.cache / "appinfo" / "appinfo_00.vdf").write_bytes(self.shard({881100: NOITA, 5: ARENA}))
        (self.cache / "appinfo" / "appinfo_01.vdf").write_bytes(self.shard({7: ARENA}))
        got = steaminfo.read(self.steam, [881100, 7, 99])
        self.assertEqual(set(got), {881100, 7})
        self.check(got)

    def test_one_damaged_entry_costs_only_itself(self):
        (self.cache / "appinfo").mkdir()
        (self.cache / "appinfo" / "appinfo_00.vdf").write_bytes(self.shard({881100: NOITA, 7: ARENA}, damage=881100))
        self.assertEqual(set(steaminfo.read(self.steam, [881100, 7])), {7})

    def test_the_older_single_file_with_and_without_a_key_table(self):
        for magic, table in steaminfo.SINGLE.items():
            names, key = self.keyed()
            if not table:
                def key(k):
                    return k.encode() + b"\0"
            body = b""
            for appid, value in ((881100, NOITA), (7, ARENA)):
                blob = bytes(60) + tree(value, key)
                body += struct.pack("<2I", appid, len(blob)) + blob
            body += bytes(4)
            head = struct.pack("<2I", magic, 1)
            if table:
                head += struct.pack("<q", 16 + len(body))
                body += struct.pack("<I", len(names)) + b"".join(n.encode() + b"\0" for n in names)
            (self.cache / "appinfo.vdf").write_bytes(head + body)
            with self.subTest(hex(magic)):
                self.check(steaminfo.read(self.steam, [881100, 7]))

    def test_anything_else_gives_no_answer(self):
        for junk in (b"", b"\0" * 64, b"text file", struct.pack("<9I", steaminfo.SHARD, 1, 0, 1, 9, 9, 9, 9, 9),
                     struct.pack("<2Iq", 0x07564429, 1, 1 << 40)):
            (self.cache / "appinfo.vdf").write_bytes(junk)
            self.assertEqual(steaminfo.read(self.steam, [1]), {})
        self.assertEqual(steaminfo.read(self.steam / "none", [1]), {})


class Unity(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.exe = Path(tmp.name) / "Pets.exe"
        self.data = Path(tmp.name) / "Pets_Data"

    def write(self, apis, version=22):
        body = b"level names" + bytes(9) + struct.pack(f"<{len(apis) + 1}i", len(apis), *apis)
        meta = b"6000.0.1f1\0" + struct.pack("<i", 19) + b"\0" + struct.pack("<i", 2)
        for number in (1, 141):
            meta += struct.pack("<ibh", number, 0, -1) + bytes(16)
        meta += struct.pack("<i", 1)
        meta += bytes(-(48 + len(meta)) % 4) + struct.pack("<qqIi", 1, 0, len(body), 1)
        data_at = 48 + len(meta)
        head = struct.pack(">4I", 0, 0, version, 0) + bytes(4) + struct.pack(">IQQ", len(meta), 0, data_at) + bytes(8)
        self.data.mkdir(exist_ok=True)
        (self.data / "globalgamemanagers").write_bytes(head + meta + body)

    def test_the_first_entry_is_the_games_choice(self):
        for apis, want in (([2, 18], ["DX11", "DX12"]), ([18], ["DX12"]), ([21, 17, 2], ["VULKAN", "OPENGL", "DX11"])):
            self.write(apis)
            self.assertEqual(engineinfo.unity_apis(self.exe), want)

    def test_what_cannot_be_read_gives_no_answer(self):
        self.assertEqual(engineinfo.unity_apis(self.exe), [])
        self.assertIsNone(engineinfo.unity_data(self.exe))
        self.write([2], version=99)
        self.assertEqual(engineinfo.unity_apis(self.exe), [])
        self.assertEqual(engineinfo.unity_data(self.exe), self.data)
        (self.data / "globalgamemanagers").write_bytes(b"\0" * 21)
        self.assertEqual(engineinfo.unity_apis(self.exe), [])


class Xbox(unittest.TestCase):
    MANIFEST = ('<Package xmlns="http://schemas.microsoft.com/appx/manifest/foundation/windows10">'
                '<Identity Name="M.G" ProcessorArchitecture="x64"/><Properties>'
                '<DisplayName>ms-resource:AppName</DisplayName></Properties></Package>')

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def test_a_game(self):
        (self.dir / "appxmanifest.xml").write_text(self.MANIFEST)
        (self.dir / "MicrosoftGame.config").write_text(
            '<Game configVersion="1"><ExecutableList><Executable Name="Binaries\\NMS.exe" TargetDeviceFamily="PC"/>'
            '</ExecutableList><ShellVisuals DefaultDisplayName="No Man\'s Sky"/></Game>')
        got = engineinfo.xbox_package(self.dir)
        self.assertEqual((got.title, got.exe, got.bitness, got.addon),
                         ("No Man's Sky", "Binaries/NMS.exe", 64, False))

    def test_an_expansion_is_not_a_game(self):
        (self.dir / "MicrosoftGame.config").write_text(
            '<Game><DesktopRegistration><MainPackageDependency Name="M.Base"/></DesktopRegistration></Game>')
        self.assertTrue(engineinfo.xbox_package(self.dir).addon)

    def test_no_or_strange_files(self):
        self.assertIsNone(engineinfo.xbox_package(self.dir))
        for text in ("<broken", '<!DOCTYPE a [<!ENTITY b "c">]><Package/>'):
            (self.dir / "appxmanifest.xml").write_text(text)
            self.assertIsNone(engineinfo.xbox_package(self.dir))


if __name__ == "__main__":
    unittest.main()
