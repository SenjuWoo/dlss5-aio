"""Downloads that are what they should be, the self-update, locks, the Remix
journal and the process watch. No request leaves the machine."""
from __future__ import annotations

import hashlib
import io
import json
import os
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("DLSS5_AIO_OFFLINE", "1")   # tests never reach the publishers
APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))

from core import gamelock, installer, log, lookout, net, prefs, remixdl, selfupdate, sources, update, watch  # noqa: E402

REPO = "https://github.com/publisher/project/releases"
URL = REPO + "/download/v1.2/part.dll"
STORE = "https://release-assets.githubusercontent.com/part"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def page(url: str, digest: str) -> bytes:
    """The part of a release page the tool reads: a link, its hash below it."""
    return f'<a href="{url.removeprefix("https://github.com")}"></a><b>sha256:{digest}</b>'.encode()


class Answer(io.BytesIO):
    status = 200

    def __init__(self, data: bytes, final: str = "", etag: str = ""):
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data)), "ETag": etag}
        self.final = final

    def geturl(self):
        return self.final


class Offline(unittest.TestCase):
    """A cache, a log and a listing cache of its own, and a server in memory."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="aio_net_", ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.served: dict[str, list] = {}         # address -> answers, the last one stays
        self.asked: list = []
        for patcher in (patch.object(net, "CACHE", self.root / "cache"),
                        patch.object(net, "ssl_context", return_value=None),
                        patch.object(net.time, "sleep"),
                        patch.object(log, "DIR", self.root), patch.object(log, "FILE", self.root / "aio.log"),
                        patch.object(sources, "_API_CACHE", self.root / "api"),
                        patch.dict(sources._PUBLISHED, clear=True),
                        patch.object(urllib.request, "urlopen", self.serve)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def serve(self, request, timeout=None, context=None):
        self.asked.append(request)
        answers = self.served.get(request.full_url)
        if not answers:
            raise urllib.error.URLError(OSError("getaddrinfo failed"))
        body = answers.pop(0) if len(answers) > 1 else answers[0]
        final = STORE if "/download/" in request.full_url else request.full_url
        return Answer(body, final, '"tag"') if isinstance(body, bytes) else body

    def requests(self) -> list[str]:
        return [r.full_url for r in self.asked]

    def said(self) -> str:
        return log.FILE.read_text(encoding="utf8") if log.FILE.exists() else ""

    def record(self, name="part.dll") -> dict:
        return json.loads((net.CACHE / (name + ".source.json")).read_text(encoding="utf8"))


class Downloads(Offline):
    def test_the_cache_keeps_address_hash_size_and_etag(self):
        self.served[URL] = [b"MZgood"]
        got = net.download(URL, "part.dll")
        self.assertEqual(self.record(), {"url": URL, "sha256": sha(b"MZgood"), "size": 6, "etag": '"tag"'})
        self.assertEqual(net.cached_url(got), URL)
        self.assertIn("not verified", self.said())
        net.download(URL, "part.dll")
        self.assertEqual(len(self.asked), 1)

    def test_an_altered_or_cut_file_is_never_served(self):
        good = b"MZ" + b"good" * 1000
        for damaged in (b"MZ" + b"evil" + good[6:], good[:2000]):
            with self.subTest(size=len(damaged)):
                self.served[URL] = [good]
                got = net.download(URL, "part.dll")
                got.write_bytes(damaged)
                self.assertEqual(net.download(URL, "part.dll").read_bytes(), good)
                got.write_bytes(damaged)
                self.served.clear()
                with self.assertRaises(urllib.error.URLError):
                    net.download(URL, "part.dll")

    def old_entry(self, data=b"MZfrom an older version"):
        """What a version before the hashes left in the cache."""
        (net.cache_dir() / "part.dll").write_bytes(data)
        (net.CACHE / "part.dll.source.json").write_text(json.dumps({"url": URL}))
        return data

    def test_an_entry_without_a_hash_is_asked_for_again_and_used_offline(self):
        old = self.old_entry()
        self.assertEqual(net.download(URL, "part.dll").read_bytes(), old)
        self.assertIn("already in the cache is used, unchecked", self.said())
        self.served[URL] = [b"MZnew"]
        self.assertEqual(net.download(URL, "part.dll").read_bytes(), b"MZnew")
        self.assertEqual(self.record()["sha256"], sha(b"MZnew"))

    def test_an_entry_without_a_hash_is_kept_when_the_release_lists_that_hash(self):
        old = self.old_entry()
        sources._PUBLISHED[URL] = sha(old)
        self.assertEqual(net.download(URL, "part.dll").read_bytes(), old)
        self.assertEqual((self.asked, self.record()["sha256"]), ([], sha(old)))

    def test_the_expected_hash_and_size_decide(self):
        self.served[URL] = [b"MZdamaged", b"MZgood"]
        got = net.download(URL, "part.dll", expected_sha256=sha(b"MZgood").upper(), expected_size=6)
        self.assertEqual((got.read_bytes(), len(self.asked)), (b"MZgood", 2))
        for wanted in ({"expected_sha256": sha(b"MZother")}, {"expected_size": 7}):
            with self.subTest(wanted=wanted):
                self.asked.clear()
                with self.assertRaisesRegex(net.HashMismatch, "not the one it should be"):
                    net.download(URL, "other.dll", **wanted)
                self.assertEqual(len(self.asked), 2)          # one more try, not four
                self.assertEqual(list(net.CACHE.glob("other.dll*")), [])

    def test_a_copy_without_the_expected_hash_is_replaced(self):
        self.served[URL] = [b"MZfirst build"]
        net.download(URL, "part.dll")
        self.served[URL] = [b"MZrebuilt"]
        got = net.download(URL, "part.dll", expected_sha256=sha(b"MZrebuilt"))
        self.assertEqual(got.read_bytes(), b"MZrebuilt")

    def test_callers_that_pass_only_an_address_get_the_published_hash(self):
        api = "https://api.github.com/repos/publisher/project/releases/latest"
        asset = {"name": "part.dll", "browser_download_url": URL, "digest": "sha256:" + sha(b"MZgood")}
        for read in (sources._json, net.json_get):
            with self.subTest(read=read.__name__):
                sources._PUBLISHED.clear()
                self.served = {api: [json.dumps({"tag_name": "v1.2", "assets": [asset]}).encode()],
                               URL: [b"MZsomething else"]}
                read(api)
                with self.assertRaises(net.HashMismatch):
                    net.download(URL, "part.dll")
        sources._PUBLISHED.clear()
        sources._json(api)                       # from the listing kept on the disk
        self.assertEqual(sources.published(URL), sha(b"MZgood"))
        self.served[URL] = [b"MZgood"]
        self.assertEqual(net.download(URL, "part.dll").read_bytes(), b"MZgood")
        self.assertNotIn("not verified", self.said())

    def test_listings_without_hashes_still_work(self):
        for listing in ({"assets": [{"name": "a", "browser_download_url": URL, "digest": None}]},
                        [{"assets": None}, {"assets": ["?"]}, "?"], {}, None):
            self.assertEqual(sources.note_digests(listing), listing)
        self.assertEqual(sources.published(URL), "")

    def test_a_list_that_is_hours_old_is_read_again_before_a_file_is_refused(self):
        sources._PUBLISHED[URL] = sha(b"MZthe file before")
        self.served = {URL: [b"MZcorrected"], REPO + "/expanded_assets/v1.2": [page(URL, sha(b"MZcorrected"))]}
        self.assertEqual(net.download(URL, "part.dll").read_bytes(), b"MZcorrected")
        self.assertEqual(self.requests().count(URL), 1)

    def test_a_numbered_release_that_changes_its_file_stops_and_says_how_to_go_on(self):
        self.served[URL] = [b"MZfirst"]
        net.download(URL, "part.dll")
        sources._PUBLISHED[URL] = sha(b"MZsecond")
        self.served = {URL: [b"MZsecond"], REPO + "/expanded_assets/v1.2": [page(URL, sha(b"MZsecond"))]}
        self.asked.clear()
        with self.assertRaises(net.Replaced) as caught:
            net.download(URL, "part.dll")
        self.assertNotIn(URL, self.requests())
        for part in (REPO + "/tag/v1.2", "delete part.dll.source.json", str(net.CACHE)):
            self.assertIn(part, str(caught.exception))
        self.assertEqual((net.CACHE / "part.dll").read_bytes(), b"MZfirst")
        (net.CACHE / "part.dll.source.json").unlink()
        self.assertEqual(net.download(URL, "part.dll").read_bytes(), b"MZsecond")

    def test_a_damaged_copy_is_not_replaced_by_other_bytes_of_the_same_release(self):
        self.served[URL] = [b"MZfirst"]
        net.download(URL, "part.dll").write_bytes(b"MZdamaged")
        self.served[URL] = [b"MZsecond"]
        with self.assertRaises(net.Replaced):
            net.download(URL, "part.dll")

    def first_then(self, sent, listed):
        """First b"MZfirst", listed like that; then the copy is gone, the
        server sends `sent` and the release's page lists `listed`."""
        self.served[URL] = [b"MZfirst"]
        sources._PUBLISHED[URL] = sha(b"MZfirst")
        net.download(URL, "part.dll").unlink()
        self.served = {URL: [sent], REPO + "/expanded_assets/v1.2": [page(URL, sha(listed))]}
        with self.assertRaises(net.HashMismatch) as caught:
            net.download(URL, "part.dll")
        self.assertEqual(self.record()["sha256"], sha(b"MZfirst"))
        self.assertEqual([p.name for p in net.CACHE.glob("part.dll*")], ["part.dll.source.json"])
        return caught.exception

    def test_a_changed_release_is_noticed_when_the_list_kept_here_is_older(self):
        self.assertIsInstance(self.first_then(b"MZsecond", b"MZsecond"), net.Replaced)

    def test_a_damaged_transfer_is_not_called_a_changed_release(self):
        error = self.first_then(b"MZbroken", b"MZfirst")
        self.assertNotIsInstance(error, net.Replaced)
        self.assertIn("damaged on the way", str(error))

    def test_an_address_that_moves_on_is_asked_again(self):
        for url in (REPO + "/latest/download/part.dll", REPO + "/download/nightly/part.dll"):
            with self.subTest(url=url):
                self.served = {url: [b"MZone"]}
                net.download(url, "part.dll")
                self.served = {url: [b"MZtwo"]}
                self.assertEqual(net.download(url, "part.dll").read_bytes(), b"MZtwo")
                self.served = {}
                self.assertEqual(net.download(url, "part.dll").read_bytes(), b"MZtwo")

    def test_a_pinned_build_is_refused_whatever_its_release_says(self):
        url = next(iter(sources.PINNED_SHA256))
        sources._PUBLISHED[url] = sha(b"PK\x05\x06" + b"\0" * 18)
        self.served[url] = [b"PK\x05\x06" + b"\0" * 18]
        with self.assertRaises(net.HashMismatch):
            net.download(url, "pinned.zip")

    def test_a_redirect_to_an_unknown_host_is_refused(self):
        elsewhere = "https://files.example.invalid/part.dll"
        with patch.object(urllib.request, "urlopen",
                          side_effect=lambda *_a, **_k: Answer(b"MZbad", elsewhere)) as transport:
            with self.assertRaisesRegex(net.WrongContent, "files.example.invalid"):
                net.download(URL, "part.dll")
            self.assertEqual(transport.call_count, 1)
            for read in (net.fetch_text, sources._get):
                with self.assertRaisesRegex(net.WrongContent, "files.example.invalid"):
                    read("https://raw.githubusercontent.com/publisher/project/main/list.json")
            self.assertEqual(sources._page(REPO), "")
        self.assertEqual(list(net.CACHE.glob("part.dll*")), [])

    def test_github_may_move_its_files_to_another_of_its_hosts(self):
        for host, known in (("objects.githubusercontent.com", True), ("new-assets.githubusercontent.com", True),
                            ("evilgithubusercontent.com", False), ("githubusercontent.com.example.invalid", False)):
            with self.subTest(host=host):
                answer = Answer(b"", f"https://{host}/part.dll")
                if known:
                    self.assertEqual(net.check_final_host(URL, answer), host)
                else:
                    with self.assertRaises(net.WrongContent):
                        net.check_final_host(URL, answer)

    def test_every_request_names_this_version(self):
        self.served = {URL: [b"MZ"], REPO: [b"x"]}
        net.download(URL, "part.dll")
        for read in (net.fetch_text, sources._get, sources._page):
            read(REPO)
        self.assertEqual({r.get_header("User-agent") for r in self.asked},
                         {f"dlss5-aio/{update.VERSION} (+local install helper)"})
        self.assertIs(net.UA, sources.UA)

    def test_the_transport_is_not_loaded_with_the_modules(self):
        code = ("import sys; sys.path.insert(0, sys.argv[1]); from core import net, selfupdate, sources, update; "
                "print([m for m in ('ssl', 'http.client', 'urllib.request') if m in sys.modules]); "
                "print(net.urllib.request.__name__)")
        env = dict(os.environ, LOCALAPPDATA=str(self.root))
        out = subprocess.run([sys.executable, "-c", code, str(APP)], capture_output=True, text=True,
                             timeout=60, env=env)
        self.assertEqual(out.stdout.split("\n")[:2], ["[]", "urllib.request"], out.stderr)


class Fallbacks(Offline):
    def test_the_release_page_gives_hashes_and_a_version(self):
        """With the API gone the page is read, not the redirect that names no version."""
        cases = ((sources.UPSTREAM_API, sources.resolve_upstream, (sources.UPSTREAM_ASSET,)),
                 (sources.REMIX_RUNTIME_API, sources.resolve_remix_runtime, sources.REMIX_RUNTIME_ASSETS),
                 (sources.STANDALONE_API, sources.resolve_standalone, ("DLSS5-AIO-v7.1-64-bit.zip",)))
        for api, resolve, names in cases:
            with self.subTest(api=api):
                releases = "https://github.com/" + api.split("/repos/")[1].removesuffix("/latest")
                links = [f"{releases}/download/v7.1/{n}" for n in names]
                self.served = {releases + "/expanded_assets/v7.1": [b"".join(page(u, sha(u.encode())) for u in links)]}
                with patch.object(sources, "latest_tag", return_value="v7.1"):
                    tag, got = resolve()
                self.assertEqual(tag, "v7.1")
                self.assertLessEqual(set(links), set(got.values()) if isinstance(got, dict) else {got})
                self.assertEqual([sources.published(u) for u in links], [sha(u.encode()) for u in links])

    def test_each_hash_belongs_to_the_link_above_it(self):
        a, b, c = (f"{REPO}/download/v1.2/{n}" for n in ("a.zip", "b.zip", "c%2B.zip"))
        html = page(a, "a" * 64) + page(b, "").replace(b"sha256:", b"") + page(c, "c" * 64)
        self.served = {REPO + "/expanded_assets/v1.2": [html]}
        got = sources.release_json_html("https://api.github.com/repos/publisher/project/releases/tags/v1.2")
        self.assertEqual([(x["name"], x["digest"]) for x in got["assets"]],
                         [("a.zip", "sha256:" + "a" * 64), ("b.zip", None), ("c+.zip", "sha256:" + "c" * 64)])


class SelfUpdate(Offline):
    def setUp(self):
        super().setUp()
        pe = bytearray(1024)
        pe[:2] = b"MZ"
        struct.pack_into("<I", pe, 0x3C, 0x80)
        pe[0x80:0x86] = b"PE\0\0\x64\x86"
        packed = io.BytesIO()
        with zipfile.ZipFile(packed, "w") as z:
            z.writestr("DLSS5-AIO.exe", pe)
            z.writestr("_internal/python.dll", b"runtime")
        self.archive = packed.getvalue()
        name = "DLSS5-AIO-v99.0-win64.zip"
        self.zip_url = f"https://github.com/{update.REPO}/releases/download/v99.0/{name}"
        self.release("v99.0")
        self.served[self.zip_url] = [self.archive]
        self.served["https://github.com/sums"] = [
            f"{sha(self.archive)}  {name}\n{sha(bytes(pe))}  DLSS5-AIO.exe\n".encode()]
        temp = self.root / "temp"
        temp.mkdir()
        for patcher in (patch.object(selfupdate, "MIN_BYTES", 1024),
                        patch.object(tempfile, "tempdir", str(temp)),
                        patch.dict(selfupdate._STAGED, clear=True),
                        patch.object(selfupdate, "running_exe", return_value=self.root / "app" / "DLSS5-AIO.exe")):
            patcher.start()
            self.addCleanup(patcher.stop)

    def release(self, tag):
        self.served[update.API] = [json.dumps({"tag_name": tag, "assets": [
            {"name": self.zip_url.rsplit("/", 1)[1], "browser_download_url": self.zip_url},
            {"name": "SHA256SUMS.txt", "browser_download_url": "https://github.com/sums"}]}).encode()]

    def test_a_damaged_download_does_not_block_the_next_ones(self):
        damaged = self.archive[:200] + b"XXXX" + self.archive[204:]
        self.served[self.zip_url] = [damaged, self.archive]
        self.assertTrue(selfupdate.fetch().is_file())
        net.clear_cache()
        self.served[self.zip_url] = [damaged]
        with self.assertRaisesRegex(selfupdate.UpdateError, "does not match SHA256SUMS.txt"):
            selfupdate.fetch()
        self.served[self.zip_url] = [self.archive]
        self.assertTrue(selfupdate.fetch().is_file())
        (net.CACHE / "update-99.0.zip").write_bytes(damaged)      # and one already in the cache
        self.assertTrue(selfupdate.fetch().is_file())

    def test_only_a_newer_release_is_fetched(self):
        for tag in ("v0.0.1", "v" + update.VERSION):
            with self.subTest(tag=tag):
                self.release(tag)
                with self.assertRaisesRegex(selfupdate.UpdateError, "not newer"):
                    selfupdate.fetch()
                self.assertNotIn(self.zip_url, self.requests())

    def apply(self, exe):
        with patch.object(selfupdate.subprocess, "Popen") as started, \
                patch.object(selfupdate.os, "_exit", side_effect=SystemExit):
            try:
                selfupdate.apply_and_restart(exe)
            except SystemExit:
                pass
        return started

    def test_a_staged_build_that_changed_is_not_installed(self):
        changes = {"exe": lambda e: e.write_bytes(e.read_bytes() + b"x"),
                   "changed": lambda e: (e.parent / "_internal/python.dll").write_bytes(b"RUNTIME"),
                   "gone": lambda e: (e.parent / "_internal/python.dll").unlink(),
                   "added": lambda e: (e.parent / "_internal/version.dll").write_bytes(b"MZ")}
        for what, change in changes.items():
            with self.subTest(what=what):
                exe = selfupdate.fetch()
                change(exe)
                with self.assertRaisesRegex(selfupdate.UpdateError, "changed after it was checked"):
                    self.apply(exe).assert_not_called()
                self.assertFalse(exe.parent.exists())

    @unittest.skipUnless(os.name == "nt", "the swap is a Windows batch file")
    def test_the_swap_starts_windows_own_cmd_on_a_file_of_its_own(self):
        with patch.dict(os.environ, {"SystemRoot": str(self.root)}):
            first, second = (self.apply(selfupdate.fetch()).call_args for _ in range(2))
        scripts = list((self.root / "temp").glob("*.bat"))
        self.assertEqual(len(scripts), 2)
        for call in (first, second):
            cmd = Path(call.args[0][0])
            self.assertTrue(cmd.is_absolute() and cmd.is_file() and self.root not in cmd.parents, cmd)
        self.assertNotIn("%SystemRoot%", scripts[0].read_text(encoding="utf8"))


class Locks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="aio_lock_")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def refusing(self, name):
        """A folder whose lock file cannot be opened."""
        folder = self.root / name
        (folder / ".dlss5-aio.lock").mkdir(parents=True)
        return folder

    def run_on(self, folder):
        ran = []
        gamelock.exclusive(lambda g: ran.append(g))(SimpleNamespace(folder=folder, install_dir=folder))
        return ran

    def test_a_folder_that_refuses_a_write_says_what_to_do(self):
        for name, words in (("game", "Run as administrator"), ("XboxGames/game", "Xbox")):
            with self.subTest(name=name):
                folder = self.refusing(name)
                with self.assertRaises(gamelock.GameFolderError) as caught:
                    self.run_on(folder)
                self.assertIn(words, str(caught.exception))
                self.assertIn(f"No permission to write into:\n{folder}", str(caught.exception))
                self.assertNotIn("Errno", str(caught.exception))
        with self.assertRaisesRegex(gamelock.GameFolderError, "does not exist"):
            self.run_on(self.root / "nowhere")

    def test_the_remix_mod_says_it_in_the_same_words(self):
        folder = self.refusing("game")
        with self.assertRaisesRegex(gamelock.GameFolderError, "No permission to write into"):
            remixdl.install("https://github.com/publisher/mod", folder)
        with self.assertRaisesRegex(gamelock.GameFolderError, "No permission to write into"):
            remixdl.remove(folder)

    def test_an_error_of_the_work_itself_is_left_alone(self):
        error = gamelock.GameFolderError(13, "Permission denied", "settings")
        with self.assertRaises(gamelock.GameFolderError) as caught:
            with gamelock.game_locked(self.root):
                raise error
        self.assertIs(caught.exception, error)
        self.assertEqual(len(self.run_on(self.root)), 1)             # and the lock is free again

    def test_a_full_drive_is_told_apart(self):
        error = OSError(28, "No space left on device", str(self.root))
        self.assertIn("Out of disk space", gamelock.cannot_write(self.root, error))

    def test_another_writer_is_still_something_to_wait_for(self):
        errors = []

        def other():
            try:
                self.run_on(self.root)
            except OSError as e:
                errors.append(e)
        with gamelock.locked(self.root):
            thread = threading.Thread(target=other)
            thread.start()
            thread.join(10)
        self.assertNotIsInstance(errors[0], gamelock.GameFolderError)
        self.assertIsNotNone(errors[0].__cause__)
        self.assertEqual(len(self.run_on(self.root)), 1)

    def test_settings_do_not_wait_for_a_folder_that_refuses(self):
        folder = self.refusing("profile")
        started = time.monotonic()
        with patch.object(prefs, "FILE", folder / "settings.json"), self.assertRaises(gamelock.GameFolderError):
            with prefs.mutation_lock():
                self.fail("no lock was held")
        self.assertLess(time.monotonic() - started, 5)


class RemixRelease(Offline):
    def pick(self, *names):
        rels = [{"tag_name": "v1", "assets": [{"name": n, "browser_download_url": REPO + "/" + n, "size": 5} for n in names]}]
        with patch.object(net, "json_get", return_value=rels):
            got = remixdl.resolve("https://github.com/publisher/mod")
        return got.name, got.runtime.name if got.runtime else ""

    def test_the_right_archive_of_a_release_is_taken(self):
        self.assertEqual(self.pick("Mod-devtools.zip", "Mod.zip"), ("Mod.zip", ""))
        self.assertEqual(self.pick("GTAIV-Remix-CompatibilityMod-1.8.0.zip", "Installer.exe", "GTAIV-Remix-RemixRuntime-1.8.0.zip"),
                         ("GTAIV-Remix-CompatibilityMod-1.8.0.zip", "GTAIV-Remix-RemixRuntime-1.8.0.zip"))
        self.assertEqual(self.pick("GTAIV-Remix-CompatibilityMod-1.5.2.zip"), ("GTAIV-Remix-CompatibilityMod-1.5.2.zip", ""))
        with self.assertRaises(remixdl.NotAModError):
            self.pick("Mod-symbols.zip", "Mod.7z")


class RemixJournal(Offline):
    FILES = 40

    def setUp(self):
        super().setUp()
        self.game = self.root / "game"
        self.game.mkdir()
        (self.game / "d3d9.dll").write_bytes(b"the game's own")
        self.archive = self.root / "mod.zip"
        with zipfile.ZipFile(self.archive, "w") as z:
            for name in ("d3d9.dll", ".trex/d3d9.dll", "rtx.conf", *(f"textures/{i}.dds" for i in range(self.FILES))):
                z.writestr(name, "mod " + name)
        fetch = remixdl.Fetch("v1", "mod.zip", REPO + "/download/v1/mod.zip", self.archive.stat().st_size)
        for patcher in (patch.object(remixdl, "resolve", return_value=fetch),
                        patch.object(net, "download", return_value=self.archive)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def install(self):
        return remixdl.install("https://github.com/publisher/mod", self.game)

    def left(self):
        return sorted(p.relative_to(self.game).as_posix() for p in self.game.rglob("*") if p.is_file())

    def test_a_mod_and_its_runtime_go_in_together_and_come_out_together(self):
        """GTA IV since 1.7: the renderer is a zip of its own."""
        mod, runtime = self.root / "Mod.zip", self.root / "RemixRuntime.zip"
        with zipfile.ZipFile(mod, "w") as z:
            for name in ("_options/rtx/deep/rtx.conf", "Mod/rtx.conf", "Mod/a.asi", "Mod/.trex/bridge.conf", "Mod/.trex/usd/ar/x.json",
                         "Mod/update/common/shaders/y.fxc"):
                z.writestr(name, "mod " + name)
        (self.game / "update").mkdir()              # the game's own, empty
        with zipfile.ZipFile(runtime, "w") as z:
            for name in ("d3d9.dll", ".trex/d3d9.dll", ".trex/Bridge.conf"):
                z.writestr(name, "runtime " + name)
        fetch = remixdl.Fetch("v1", mod.name, REPO + "/download/v1/Mod.zip", mod.stat().st_size,
                              runtime=remixdl.Fetch("v1", runtime.name, REPO + "/download/v1/R.zip", runtime.stat().st_size))
        with patch.object(remixdl, "resolve", return_value=fetch), \
                patch.object(net, "download", side_effect=lambda url, *a, **k: runtime if url.endswith("R.zip") else mod):
            self.install()
            self.assertEqual(self.left(), sorted((".dlss5-aio.lock", ".trex/bridge.conf", ".trex/d3d9.dll", "a.asi",
                                                  ".trex/usd/ar/x.json", "update/common/shaders/y.fxc",
                                                  "d3d9.dll", "d3d9.dll" + remixdl.BACKUP_SUFFIX, remixdl.RECORD, "rtx.conf")))
            self.assertEqual((self.game / ".trex/bridge.conf").read_text(), "mod Mod/.trex/bridge.conf")
            self.assertEqual(remixdl.installed(self.game)["runtime_asset"], runtime.name)
            remixdl.remove(self.game)
        self.assertEqual((self.game / "d3d9.dll").read_bytes(), b"the game's own")
        self.assertEqual(sorted(p.name for p in self.game.rglob("*")), [".dlss5-aio.lock", "d3d9.dll", "update"])

    def test_a_mod_whose_settings_were_changed_comes_out(self):
        """One saved rtx.conf kept the mod in for good."""
        self.install()
        (self.game / "rtx.conf").write_bytes(b"saved in the mod's menu")
        (self.game / "d3d9.dll").write_bytes(b"another renderer")
        remixdl.remove(self.game)
        self.assertIsNone(remixdl.installed(self.game))
        kept = installer.DISPLACED_SUFFIX
        self.assertEqual(self.left(), [".dlss5-aio.lock", "d3d9.dll", "d3d9.dll" + kept, "rtx.conf" + kept])
        self.assertEqual((self.game / "d3d9.dll").read_bytes(), b"the game's own")
        self.assertEqual((self.game / ("rtx.conf" + kept)).read_bytes(), b"saved in the mod's menu")

    def test_staged_copies_of_a_mod_are_swept(self):
        parts = [self.game / "textures" / "3.dds.x1.aio-part", self.game / "d3d9.dll.x1.aio-part"]
        for step in (self.install, lambda: remixdl.remove(self.game)):
            for part in parts:
                part.parent.mkdir(exist_ok=True)
                part.write_bytes(b"half a file")
            step()
            self.assertEqual([p for p in parts if p.exists()], [])

    def test_a_mod_without_its_runtime_is_still_refused(self):
        with zipfile.ZipFile(self.archive, "w") as z:
            z.writestr("rtx.conf", "settings only")
        with self.assertRaisesRegex(remixdl.NotAModError, "does not carry the Remix renderer"):
            self.install()
        self.assertEqual((self.game / "d3d9.dll").read_bytes(), b"the game's own")

    def test_the_record_is_written_twice_however_many_files_there_are(self):
        with patch.object(remixdl, "_save", side_effect=remixdl._save) as save:
            written = self.install()
        self.assertEqual((save.call_count, len(written)), (2, self.FILES + 3))
        self.assertFalse((self.game / remixdl.JOURNAL).exists())
        record = remixdl.installed(self.game)
        self.assertEqual((record["files"], record["complete"]), (written, True))
        self.assertEqual(record["asset_sha256"], net.sha256(self.archive))
        self.assertEqual(record["backups"], ["d3d9.dll" + remixdl.BACKUP_SUFFIX])
        remixdl.remove(self.game)
        self.assertEqual(self.left(), [".dlss5-aio.lock", "d3d9.dll"])
        self.assertEqual((self.game / "d3d9.dll").read_bytes(), b"the game's own")

    def cut_short(self):
        """The process dies while a file is copied: nothing is rolled back."""
        copy = remixdl._copy

        def dying(source, dest, *args, **kwargs):
            if dest.name == "20.dds":
                raise KeyboardInterrupt
            return copy(source, dest, *args, **kwargs)
        with patch.object(remixdl, "_copy", side_effect=dying), patch.object(remixdl, "remove"), \
                self.assertRaises(KeyboardInterrupt):
            self.install()
        return self.game / remixdl.JOURNAL

    def test_an_interrupted_install_is_taken_out_from_the_journal(self):
        journal = self.cut_short()
        with journal.open("a", encoding="utf8") as f:
            f.write('{"file": "textures/21.dds", "wri')      # the line being written then
        record = remixdl.installed(self.game)
        self.assertEqual((record["complete"], len(record["files"])), (False, 24))
        with self.assertRaisesRegex(remixdl.NotAModError, "recovery record already exists"):
            self.install()
        remixdl.remove(self.game)
        self.assertEqual(self.left(), [".dlss5-aio.lock", "d3d9.dll"])
        self.assertEqual((self.game / "d3d9.dll").read_bytes(), b"the game's own")

    def test_a_journal_damaged_in_the_middle_removes_nothing(self):
        journal = self.cut_short()
        lines = journal.read_text(encoding="utf8").splitlines()
        lines[5] = "?"
        journal.write_text("\n".join(lines), encoding="utf8")
        before = self.left()
        with self.assertRaisesRegex(remixdl.NotAModError, "manual recovery"):
            remixdl.remove(self.game)
        self.assertEqual(self.left(), before)

    def test_an_archive_cannot_bring_a_journal(self):
        with zipfile.ZipFile(self.archive, "a") as z:
            z.writestr(remixdl.JOURNAL.upper(), "{}")
        with self.assertRaisesRegex(remixdl.NotAModError, "recovery metadata"):
            self.install()
        self.assertEqual(self.left(), [".dlss5-aio.lock", "d3d9.dll"])


class ProcessWatch(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="aio_watch_")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        watch._real_exe.cache_clear()

    def procs(self, *paths):
        return [watch.Proc(i, 0, Path(p).name, str(p)) for i, p in enumerate(paths, 1)]

    def test_paths_are_resolved_once_per_executable_and_folder(self):
        folders = [self.root / f"game{i}" for i in range(8)]
        ps = self.procs(*[f / "Game.exe" for f in folders] * 25)
        real, calls = Path.resolve, []

        def counted(path, *args, **kwargs):
            calls.append(path)
            return real(path, *args, **kwargs)
        with patch.object(Path, "resolve", counted):
            found = [len(watch.from_folder(f, ps)) for f in folders]
        self.assertEqual(found, [25] * 8)
        self.assertLessEqual(len(calls), 16)

    def test_what_counts_as_inside(self):
        exe = self.root / "game" / "bin" / "Game.exe"
        ps = self.procs(exe, self.root / "game-other" / "Other.exe", "")
        for folder, want in ((self.root / "game", [1]), (str(self.root / "GAME") + "\\", [1]), (exe, [1]),
                             (self.root / "gam", []), (Path(self.root.anchor), [1, 2])):
            with self.subTest(folder=folder):
                self.assertEqual(sorted(p.pid for p in watch.from_folder(folder, ps)), want)

    def test_what_cannot_be_resolved_matches_nothing_and_is_tried_again(self):
        ps = self.procs(self.root / "game" / "Game.exe", r"\\server\share\Tool.exe")
        with patch.object(Path, "resolve", side_effect=OSError("the drive is gone")):
            self.assertEqual(watch.from_folder(self.root / "game", ps), [])
        self.assertEqual([p.pid for p in watch.from_folder(self.root / "game", ps)], [1])
        with patch.object(watch, "_real_exe", side_effect=OSError("the drive is gone")):
            self.assertEqual(watch.from_folder(self.root / "game", ps), [])

    @unittest.skipUnless(os.name == "nt", "reads the Windows process list")
    def test_the_short_list_names_this_process_and_reads_a_path_once(self):
        with patch.dict(watch._known, clear=True):
            mine = next(p for p in watch.paths() if p.pid == os.getpid())
            self.assertEqual(os.path.normcase(mine.path), os.path.normcase(watch._image_path(os.getpid())))
            born, _path = watch._known[os.getpid()]
            kept = r"C:\kept\Same.exe"
            for started, path in ((born, kept), (born - 1, mine.path)):       # the second had this pid before
                watch._known[os.getpid()] = (started, kept)
                again = next(p for p in watch.paths() if p.pid == os.getpid())
                self.assertEqual(again.path, path)

    def test_the_lookout_sees_a_start_and_a_close_without_the_snapshot(self):
        events = []
        look = lookout.Lookout(events.append, settle=0)
        look._folders = {"k": {"folder": self.root, "ours": [], "exe": "Game.exe", "name": "Game"}}
        up = self.procs(self.root / "Game.exe")
        with patch.object(watch, "procs", side_effect=AssertionError("the full snapshot was taken")), \
                patch.object(watch, "inspect", return_value=[]), \
                patch.object(watch, "paths", side_effect=[[], up, up, []]):
            for _ in range(4):
                look._tick()
        self.assertEqual([(kind, folder) for kind, folder, _ in events],
                         [("started", self.root), ("closed", self.root)])


if __name__ == "__main__":
    unittest.main()
