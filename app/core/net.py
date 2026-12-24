r"""Downloading, caching and zip extraction.

nvngx_dlssnr.dll alone is 165 MB. Without a cache every game would pull
~150 MB again, so downloads are kept under %LOCALAPPDATA%\dlss5-aio\cache
and later installs finish instantly.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit

from . import log, sources

UA = sources.UA                # what every request of this tool calls itself

CACHE = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "dlss5-aio" / "cache"
_CACHE_LOCK = threading.RLock()
MAX_DOWNLOAD = 2 * 1024 * 1024 * 1024
# OptiScaler packages with their models unpack to about 2 GiB already.
MAX_UNPACKED = 2 * MAX_DOWNLOAD
MAX_TEXT = 16 * 1024 * 1024
MAX_ZIP_MEMBERS = 20000


def __getattr__(name: str):
    """`net.urllib` is loaded by the first one who asks for it.

    urllib.request, ssl and zipfile are imported where they are used: at the
    top of the file they cost every start about a tenth of a second before
    the window is there, whether anything is downloaded or not."""
    if name == "urllib":
        import urllib.request
        return urllib
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


@contextmanager
def cache_locked():
    """Cache partial files are shared by different games and app processes."""
    from . import gamelock
    with _CACHE_LOCK, gamelock.locked(cache_dir()):
        yield


def cache_dir() -> Path:
    CACHE.mkdir(parents=True, exist_ok=True)
    return CACHE


def cache_size() -> int:
    if not CACHE.is_dir():
        return 0
    return sum(p.stat().st_size for p in CACHE.rglob("*") if p.is_file())


def clear_cache() -> None:
    if CACHE.is_dir():
        with cache_locked():
            # Keep the lock inode: another process must lock this same file.
            for path in CACHE.iterdir():
                if path.name == ".dlss5-aio.lock":
                    continue
                if path.is_dir() and not path.is_symlink():
                    shutil.rmtree(path)
                else:
                    path.unlink()


# errno 28 is what Python says; ERROR_DISK_FULL (112) and
# ERROR_HANDLE_DISK_FULL (39) are what Windows says underneath it.
_FULL_ERRNO = 28
_FULL_WINERROR = (112, 39)
# The note an install that stopped on a full drive leaves in its record,
# for the diagnosis to read.
STOP_NOTE = "install stopped: "
DISK_FULL_NOTE = STOP_NOTE + "the drive ran out of space"
# ...and the note beside it when the files that install wrote were taken
# back out again (installer._roll_back): the record then holds the reason
# and nothing else, and "whatever came before that step is in place" would
# describe a folder that is not there.
ROLLED_BACK_NOTE = "rolled back: nothing of this install was left in the folder"


def is_disk_full(e: BaseException | None) -> bool:
    """Did this fail because a drive ran out of space - here or underneath?

    The OSError is often wrapped (a zip that could not be written comes up
    as something else), so the chain it was raised from is followed too.
    """
    seen = 0
    while e is not None and seen < 8:
        if isinstance(e, OSError) and (
                e.errno == _FULL_ERRNO
                or getattr(e, "winerror", None) in _FULL_WINERROR):
            return True
        e = e.__cause__ or e.__context__
        seen += 1
    return False


def _drive_of(p) -> str:
    try:
        return Path(p).drive or Path(os.path.abspath(p)).drive
    except (OSError, ValueError, TypeError):
        return ""


def _free_on(drive: str) -> str:
    try:
        return human(shutil.disk_usage(drive + "\\").free) + " free"
    except OSError:
        return "free space unknown"


def disk_full_message(e: BaseException, game_dir=None, cache_dir=None) -> str:
    """What to tell someone whose drive is full: which drive, how much is free.

    #148's drive was full, and the report carried a Python traceback where
    "free up space" belonged. The drive named as full is the one the failed
    write was on; the game's drive and the cache's are listed for what they
    are, not as full as well.
    """
    full = ""
    cur: BaseException | None = e
    while cur is not None and not full:
        name = getattr(cur, "filename", None)
        if name:
            full = _drive_of(str(name))
        cur = cur.__cause__ or cur.__context__
    head = (f"Out of disk space on {full} ({_free_on(full)})." if full
            else "A drive ran out of space.")
    g, c = _drive_of(game_dir) if game_dir else "", _drive_of(cache_dir) if cache_dir else ""
    where = []
    if g:
        where.append(f"beside the game ({g}, {_free_on(g)})")
    if c:
        where.append(f"in the tool's download cache (%LOCALAPPDATA%\\dlss5-aio, "
                     f"{c}, {_free_on(c)})")
    need = " and ".join(where) if where else "beside the game and in the tool's cache"
    # wilsjo2's OptiScaler package unpacks to 1.95 GB per game folder and
    # sits in the cache as a 1.13 GB zip plus the same 1.95 GB (v0.10.3.3).
    return (f"{head} Most installs need a few hundred MB {need}; wilsjo2's "
            f"OptiScaler build needs about 2 GB beside the game and 3 GB in "
            f"the cache. Free some up, then install again.")


_SSL = None                    # the context ssl_context() made


def _host(url: str) -> str:
    """The host out of a URL, for a message that names what to go and check."""
    return url.split("/")[2] if "//" in url else url


def untrusted(name: str, e: Exception) -> RuntimeError | None:
    """The error to raise when TLS verification failed, else None.

    urlopen reports a failed verification as a URLError whose reason is
    the SSLError, so the text is checked rather than the type.

    One OpenSSL error code, four different faults - and the instruction for
    one is useless for the others. #175 arrived as "Hostname mismatch,
    certificate is not valid for 'api.github.com'" and was answered with
    "open github.com in Edge so Windows fetches the missing root", which
    could not have helped: the chain verified, the name on it did not
    match, so something on that network answered for GitHub. The reason
    text decides the answer.
    """
    text = str(e)
    if "CERTIFICATE_VERIFY_FAILED" not in text:
        return None
    host = name.split("/")[0] or name
    low = text.lower()
    if "hostname mismatch" in low or "certificate is not valid for" in low:
        return RuntimeError(
            f"{host}: something on this network answered for {host} with a "
            f"certificate issued to a different name ({e}). The certificate "
            f"was trusted - it is the name on it that is wrong, so this is "
            f"not a missing Windows root and opening the site in Edge does "
            f"not fix it: the connection did not reach {host} at all. The "
            f"usual causes, in order - a DNS or family-filter service, an "
            f"ISP or router block page, a hotel/campus wifi login page, or a "
            f"VPN. Try a phone hotspot or set this PC's DNS to 1.1.1.1, then "
            f"install again.")
    if "certificate has expired" in low or "not yet valid" in low:
        return RuntimeError(
            f"{host}: the certificate is outside its dates as far as this PC "
            f"is concerned ({e}). That is almost always the PC's own clock: "
            f"check the date and time in Windows settings (turn 'Set time "
            f"automatically' on), then install again. A wrong date makes "
            f"every HTTPS site untrusted, not only this one.")
    if "self signed" in low or "self-signed" in low:
        return RuntimeError(
            f"{host}: the certificate offered for {host} was signed by "
            f"something on this PC rather than by a public authority ({e}). "
            f"That is an antivirus, a VPN or a company proxy inspecting "
            f"HTTPS, and its root is not one Windows trusts here. Exclude "
            f"this tool from the HTTPS/SSL scanning (or turn it off), then "
            f"install again.")
    return RuntimeError(
        f"{host}: Windows does not trust the certificate for {host} ({e}). "
        f"Open https://{host} once in Edge (Windows fetches a missing root "
        f"certificate the first time a Microsoft program needs it), then "
        f"try again. An antivirus that inspects HTTPS causes this too - "
        f"exclude this tool or turn that off.")


# Connection failures that are not about the certificate, by the reason
# text, not the class: urllib wraps the socket error in a URLError and the
# class name is often gone by the time anybody reads the line, and the
# WinError text is in the PC's own language (#26 German, a Chinese one) -
# so the codes are matched, and the English words only where there is no
# code. One family, several faults: #434's 10013 is Windows refusing the
# socket and installing again gets the same refusal; #438's EOF in the
# handshake is the connection being cut, four attempts in a row.
# (kind, what is matched in the lowered text). First match wins.
_NET_KINDS = (
    ("blocked", ("winerror 10013", "errno 10013")),
    ("dns", ("getaddrinfo", "gaierror", "winerror 11001", "winerror 11004",
             "errno 11001", "errno 11004", "name or service not known")),
    ("refused", ("winerror 10061", "connectionrefused", "connection refused")),
    ("timeout", ("winerror 10060", "timed out", "timeouterror")),
    ("cut", ("unexpected_eof", "eof occurred in violation", "winerror 10054",
             "winerror 10053", "connectionreset", "connectionaborted",
             "remotedisconnected", "remote end closed", "incompleteread",
             "connection reset", "connection aborted")),
)


def net_kind(e) -> str:
    """"blocked" / "dns" / "refused" / "timeout" / "cut", or "".

    Takes an exception or its text (a traceback line from a report). A
    certificate failure is not one of these: untrusted() has its own four
    answers for it, and an HTTP status is an answer, not a failed connection.
    """
    text = str(e or "")
    low = text.lower()
    if "certificate_verify_failed" in low:
        return ""
    if isinstance(e, HTTPError):
        return ""
    winerror = getattr(e, "winerror", None) or getattr(
        getattr(e, "reason", None), "winerror", None)
    if winerror == 10013:
        return "blocked"
    for kind, keys in _NET_KINDS:
        if any(k in low for k in keys):
            return kind
    return ""


def net_explain(kind: str, host: str = "") -> tuple[str, str]:
    """(what happened, what to do) for a net_kind(), in words.

    `host` is the server that was being reached, "" when nobody knows it
    (a traceback from an older build carries no URL)."""
    h = host or "the download server"
    if kind == "blocked":
        return (f"Windows would not let this tool open a connection to {h} "
                f"(WinError 10013) - a firewall or security program is "
                f"blocking DLSS5-AIO.exe",
                "Installing again gets the same refusal. Allow "
                "DLSS5-AIO.exe in Windows Firewall, and in the "
                "antivirus's own firewall if it has one, then install again.")
    if kind == "cut":
        return (f"the connection to {h} was cut off before the download "
                f"finished",
                f"Something between this PC and {h} keeps closing it - a VPN "
                f"or proxy, an antivirus that scans HTTPS, or a network or "
                f"provider that filters the site. Try another network (a "
                f"phone hotspot is the quickest test) or turn the VPN/proxy "
                f"off, then install again; what already downloaded is kept.")
    if kind == "dns":
        return (f"this PC could not look up {h}",
                "The internet connection or its DNS is not answering. Check "
                "that the PC is online, or set its DNS to 1.1.1.1, then "
                "install again.")
    if kind == "refused":
        return (f"{h} refused the connection",
                "That is usually a proxy or VPN in the way rather than the "
                "server. Turn it off or try another network, then install "
                "again.")
    if kind == "timeout":
        return (f"{h} did not answer in time",
                "A slow or filtered connection. Try again in a few minutes "
                "or from another network; what already downloaded is kept.")
    return "", ""


class Unreachable(URLError):
    """A connection that failed for a reason net_kind() can name.

    A URLError still, so every caller that catches one keeps working; its
    text names the host and the fault, so the line at the bottom of a
    traceback - the one a report carries and the diagnosis reads - says
    what happened instead of "[WinError 10013] An attempt was made..."."""

    def __init__(self, host: str, kind: str, original: BaseException):
        super().__init__(getattr(original, "reason", original))
        self.host, self.kind = host, kind
        what, todo = net_explain(kind, host)
        self.message = f"{host}: {what} ({original}). {todo}"

    def __str__(self) -> str:
        return self.message


def unreachable(host: str, e: BaseException) -> Unreachable | None:
    """The error to raise for a connection net_kind() names, else None."""
    if isinstance(e, Unreachable):
        return e
    kind = net_kind(e)
    return Unreachable(host, kind, e) if kind else None


def ssl_context():
    """Windows' root store plus the certifi bundle shipped in the exe.

    Python reads the Windows certificate store once, as it is. A freshly
    installed Windows has only a handful of roots in it and fetches the rest
    on demand through CryptoAPI - which Python's OpenSSL never asks for - so
    the first download on a new machine died with 'unable to get local
    issuer certificate' (issue #54, Windows 11 25H2, two reporters). The
    bundle covers that; the system store stays, so a corporate or antivirus
    root that inspects HTTPS is still trusted.

    The release build carries the bundle (requirements-build.txt, and the
    package check refuses a build without it). Run from source without
    certifi installed, the Windows store alone is used.
    """
    global _SSL
    import ssl
    if _SSL is None:
        ctx = ssl.create_default_context()
        bundle = ca_bundle()
        if bundle:
            try:
                ctx.load_verify_locations(cafile=bundle)
            except (OSError, ssl.SSLError):
                pass
        _SSL = ctx
    return _SSL


def ca_bundle() -> str:
    """The path of the CA bundle shipped with the build, or "" when there is none."""
    try:
        import certifi
        path = certifi.where()
        return path if os.path.isfile(path) else ""
    except Exception:
        return ""


# A server that is overloaded for a second is the commonest failure of
# all, and it used to end the install with a traceback (#103).
RETRY_CODES = (500, 502, 503, 504, 408)
RETRIES = 3
RETRY_WAIT = 2.0


# What a file saved under these suffixes starts with. Deliberately a small
# set where the answer is certain: every other suffix passes unchecked.
_MAGIC = {
    ".zip": (b"PK\x03\x04", b"PK\x05\x06"),
    ".7z": (b"7z\xbc\xaf\x27\x1c",),
    ".exe": (b"MZ",),
    ".dll": (b"MZ",),
    ".addon64": (b"MZ",),
    ".addon32": (b"MZ",),
}


class WrongContent(RuntimeError):
    """The server answered, but not with the file that was asked for."""


class HashMismatch(WrongContent):
    """The file arrived whole and is not the one the SHA-256 stands for."""


class Replaced(HashMismatch):
    """A numbered release holds another file than this PC first got from it."""


def _looks_right(path: Path, suffix: str) -> bool:
    """Does the file start the way a `suffix` file must?

    A captive portal, a DNS filter or an antivirus answers 200 with an HTML
    page, and a cut connection can leave a zip without its directory. Either
    one used to be cached and served again on every retry, so the install
    failed with "File is not a zip file" however often it was run (#140).
    """
    magic = _MAGIC.get(suffix.lower())
    if magic is None:
        return True
    try:
        with open(path, "rb") as f:
            head = f.read(8)
    except OSError:
        return False
    if not head.startswith(magic):
        return False
    if suffix.lower() == ".zip":
        import zipfile
        return zipfile.is_zipfile(path)
    return True


def _head(path: Path, n: int = 24) -> bytes:
    try:
        with open(path, "rb") as f:
            return f.read(n)
    except OSError:
        return b""


def _https_url(url: str) -> None:
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("A download must use HTTPS without embedded credentials.")


def check_final_host(url: str, response) -> str:
    """The host an answer really came from, after any redirect.

    A host this tool names (sources.known_host) may only send it on to
    another of them: github.com keeps its files on a second host, and any
    other address is somebody else's file."""
    final = response.geturl() if callable(getattr(response, "geturl", None)) else url
    _https_url(final)
    asked, host = urlsplit(url).hostname, urlsplit(final).hostname
    if sources.known_host(asked) and not sources.known_host(host):
        raise WrongContent(
            f"{asked} passed this download on to {host}, which is not one of "
            f"the servers this tool downloads from. That is usually a proxy, "
            f"a DNS filter or a login page in the way. Nothing was written; "
            f"try again from another network.")
    return host


def read_bounded(stream, limit: int = MAX_TEXT) -> bytes:
    """Small API/HTML responses must not consume arbitrary memory."""
    data = stream.read(limit + 1)
    if len(data) > limit:
        raise WrongContent(f"The response exceeds the {limit}-byte limit.")
    return data


def _binding(name: str) -> dict:
    """{url, sha256, size, etag} as kept beside a cached file, or {}."""
    try:
        bound = json.loads(inside(cache_dir(), name + ".source.json").read_text(encoding="utf8"))
    except (OSError, ValueError):
        return {}
    return bound if isinstance(bound, dict) else {}


def _bind(dest: Path, url: str, digest: str, etag: str = "") -> None:
    replace_bytes(dest.with_name(dest.name + ".source.json"), json.dumps(
        {"url": url, "sha256": digest, "size": dest.stat().st_size, "etag": etag}).encode("utf8"))


def cached_url(path: Path) -> str:
    """The address a file in the cache was downloaded from, or "". Handing it
    back to download() under the same name serves the file without a request,
    so a resolver that cannot reach its API can offer the copy it already has."""
    try:
        url = _binding(Path(path).name)["url"]
        _https_url(url)
        return url
    except (ValueError, KeyError, TypeError, AttributeError):
        return ""


def download(url: str, name: str, progress=None, force: bool = False,
             attempts: int = 4, max_bytes: int = MAX_DOWNLOAD,
             expected_sha256: str = "", expected_size: int = 0) -> Path:
    """Fetch one origin-bound cache entry without concurrent partial-file writes.

    `expected_sha256` and `expected_size` are what the caller knows about the
    file. Without a hash the one GitHub lists for a release file is used
    (sources.published), so callers that pass only an address are checked too.
    """
    with cache_locked():
        return _download(url, name, progress, force, attempts, max_bytes,
                         expected_sha256.lower(), expected_size)


def _download(url: str, name: str, progress, force: bool, attempts: int, max_bytes: int,
              given: str, size: int) -> Path:
    """The cached file when it still is what was downloaded, else a new one.

    Every hit is hashed again: a file somebody changed or a disk damaged
    would otherwise go into every game installed after it. That takes a
    second for each gigabyte, and the largest package is a little over one.
    """
    _https_url(url)
    if not name or Path(name).name != name or "/" in name or "\\" in name or ":" in name:
        raise ValueError("A download cache name must be a plain filename.")
    dest = inside(cache_dir(), name)
    bound = _binding(dest.name)
    same_source = bound.get("url") == url
    recorded = str(bound.get("sha256") or "") if same_source else ""
    # A release with a number in its tag is one build for good. GitHub's
    # "latest" redirect and a tag like "nightly" hand out a new file under
    # the same address on purpose, so those are asked for again every time.
    tag = sources.release_tag(url)
    numbered = bool(re.search(r"\d", tag or ""))
    moving = tag is not None and not numbered
    first = recorded if numbered and not given else ""

    def wanted(digest: str) -> str:
        """The hash the file should have, "" when nobody gives one. A list
        that disagrees with the file is read again: it can be hours old."""
        want = given or sources.published(url)
        return want if given or want in ("", digest) else sources.published(url, live=True)

    def check(digest: str, length: int) -> str:
        want = wanted(digest)
        # Listed like this, or not listed at all. A list that names another
        # file than the one that came means it was damaged on the way.
        if first and digest != first and want in ("", digest):
            raise _replaced(url, dest, first, digest)
        want = want or first
        if (want and digest != want) or (size and length != size):
            expected = f"SHA-256 {want[:12]}..." if want and digest != want else f"{size} bytes"
            raise HashMismatch(
                f"{name}: {_host(url)} sent a file that is not the one it should be "
                f"({length} bytes, SHA-256 {digest[:12]}...; expected {expected}). It was "
                f"damaged on the way, or somebody changed it. Nothing was "
                f"written; try again later or from another network.")
        return want

    if first and wanted(first) not in ("", first):
        raise _replaced(url, dest, first, wanted(first))
    spare = False
    if (same_source and not force and dest.is_file() and 0 < dest.stat().st_size <= max_bytes
            and _looks_right(dest, dest.suffix)):
        length, have = dest.stat().st_size, sha256(dest)
        if recorded and have != recorded:
            log.write(f"download cache: {name} is not what was saved; it is fetched again", "warn")
        elif size in (0, length):
            want = wanted(have)
            if have == want or (recorded and not want and not moving):
                if not recorded:
                    _bind(dest, url, have)
                if progress:
                    progress(length, length)
                return dest
            # Nothing to check it against: an entry from before hashes were
            # kept, or an address that moves on. Asked for again, and good
            # enough while there is no connection.
            spare = not want
        # A bad file in the cache is fetched again, not served forever (#140).
    # Unbound partial bytes might belong to a different URL or an older asset.
    if not same_source:
        dest.with_name(dest.name + ".part").unlink(missing_ok=True)
    try:
        _transfer(url, dest, progress, attempts, max_bytes, check)
    except Exception as e:
        if not spare:
            raise
        log.write(f"download {name}: {e}. The copy already in the cache is used, unchecked.", "warn")
    return dest


def _replaced(url: str, dest: Path, first: str, now: str) -> Replaced:
    page = url.rsplit("/", 1)[0].replace("/releases/download/", "/releases/tag/")
    return Replaced(
        f"{dest.name}: the file in this release is not the one this PC first "
        f"downloaded from it (SHA-256 {first[:12]}... then, {now[:12]}... now), "
        f"and the release still has the same version. The publisher may have "
        f"put a correction there, or somebody else may have: see {page}. "
        f"Nothing was written. To take the new file, delete "
        f"{dest.name}.source.json in {dest.parent} and try again.")


def _transfer(url: str, dest: Path, progress, attempts: int, max_bytes: int, check) -> None:
    """Download into the cache. progress(done, total); check(sha256, size)
    raises HashMismatch, or returns the hash it compared with.

    Retries on failure and resumes from a partial file with an HTTP Range
    request - dropping 150 MB and starting over because a connection blipped
    is miserable on a slow line.
    """
    import ssl
    import urllib.request
    name = dest.name
    tmp = inside(cache_dir(), name + ".part")
    last: Exception | None = None
    etag = None

    for attempt in range(attempts):
        have = tmp.stat().st_size if tmp.is_file() else 0
        headers = dict(UA)
        if have and attempt and etag:            # resume only the same entity
            headers["Range"] = f"bytes={have}-"
            headers["If-Range"] = etag
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=120, context=ssl_context()) as r:
                host = check_final_host(url, r)
                resuming = r.status == 206
                if resuming:
                    content_range = str(r.headers.get("Content-Range") or "")
                    if "Range" not in headers or not content_range.startswith(f"bytes {have}-"):
                        raise WrongContent(f"{name}: invalid partial download response.")
                if not resuming:
                    have = 0
                etag = r.headers.get("ETag")
                total = int(r.headers.get("Content-Length") or 0) + have
                if total > max_bytes or have > max_bytes:
                    raise WrongContent(f"{name}: download exceeds the {max_bytes}-byte limit.")
                done = have
                with open(tmp, "ab" if resuming else "wb") as f:
                    while True:
                        chunk = r.read(256 * 1024)
                        if not chunk:
                            break
                        if done + len(chunk) > max_bytes:
                            raise WrongContent(f"{name}: download exceeds the {max_bytes}-byte limit.")
                        f.write(chunk)
                        done += len(chunk)
                        if progress:
                            progress(done, total)
            # If the server declared a size, catch truncated downloads here.
            if total and tmp.stat().st_size != total:
                raise RuntimeError(
                    f"{name}: incomplete download "
                    f"({tmp.stat().st_size}/{total} bytes).")
            if not _looks_right(tmp, dest.suffix):
                head = _head(tmp)
                tmp.unlink(missing_ok=True)
                host = url.split("/")[2] if "//" in url else url
                raise WrongContent(
                    f"{name}: {host} answered with something that is not a "
                    f"{dest.suffix} file (it starts with {head!r}). That is "
                    f"usually a proxy, DNS filter or antivirus page standing "
                    f"in for the download. Nothing was written; try again "
                    f"or from another network.")
            digest = sha256(tmp)
            listed = check(digest, tmp.stat().st_size)
            tmp.replace(dest)
            _bind(dest, url, digest, etag or "")
            log.write(f"download {name}: {dest.stat().st_size} bytes from {host}, SHA-256 {digest}"
                      + ("" if listed else " (not verified: no published hash)"))
            return
        except HashMismatch as e:
            tmp.unlink(missing_ok=True)
            # Once is a bad transfer; twice is what the server has.
            if isinstance(last, HashMismatch) or attempt == attempts - 1:
                raise
            last = e
        except WrongContent:
            tmp.unlink(missing_ok=True)
            raise                                # the same page comes back
        except HTTPError as e:
            tmp.unlink(missing_ok=True)          # 4xx/5xx: resuming won't help
            # ...but a 5xx is the server having a bad second, not a wrong
            # URL. The big files come through here, and an overloaded host
            # used to end the install with a traceback (#103).
            if e.code in RETRY_CODES and attempt < attempts - 1:
                last = e
                time.sleep(RETRY_WAIT * (attempt + 1))
                continue
            if e.code in RETRY_CODES:
                host = url.split("/")[2] if "/" in url else url
                raise sources.Unavailable(
                    f"{host} is not answering right now (HTTP {e.code}). "
                    f"That is the server this file is published on, not your "
                    f"connection and not this tool - it was asked "
                    f"{attempts} times. Wait a few minutes and install "
                    f"again: anything already downloaded is cached and will "
                    f"not be fetched twice.") from e
            raise
        except ssl.SSLError as e:
            # "decryption failed or bad record mac" is not a hiccup: it is
            # almost always an antivirus or a VPN sitting in the middle of the
            # TLS connection. Retrying instantly three times just reproduces
            # it, so back off - and if it survives that, say what it means
            # instead of showing a raw ssl.c traceback (issue #7).
            last = e
            if attempt == attempts - 1:
                tmp.unlink(missing_ok=True)
                # The host, not the file name: untrusted() names what to
                # open in a browser and what answered for it, and "open
                # https://renodx-4.55.zip" is not an instruction.
                if untrusted(_host(url), e):
                    raise untrusted(_host(url), e) from e
                # An EOF is the connection being closed on us, not a
                # scrambled one: its own answer, with the host in it.
                if unreachable(_host(url), e):
                    raise unreachable(_host(url), e) from e
                raise RuntimeError(
                    f"{name}: the secure connection kept breaking ({e}). "
                    f"Something is sitting between this PC and {_host(url)} - an "
                    f"antivirus with HTTPS/SSL scanning, a VPN or a proxy. "
                    f"Turn that off (or exclude this tool) and try again; the "
                    f"download resumes where it stopped.") from e
            time.sleep(1.5 * (attempt + 1))
        except Exception as e:                   # network hiccup - retry
            if is_disk_full(e):
                # Asking again fills the same drive again; the partial file
                # goes, so the space it took comes back (#148).
                tmp.unlink(missing_ok=True)
                raise
            last = e
            if attempt == attempts - 1:
                tmp.unlink(missing_ok=True)
                if untrusted(_host(url), e):
                    raise untrusted(_host(url), e) from e
                # #434/#438: "[WinError 10013]" and an EOF in the handshake
                # came out as the bare socket error, with no host and no
                # hint that installing again would change nothing.
                if unreachable(_host(url), e):
                    raise unreachable(_host(url), e) from e
                raise
            time.sleep(1.0 * (attempt + 1))
    raise last if last else RuntimeError(f"{name}: download failed")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for blk in iter(lambda: f.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def replace_bytes(path: Path, data: bytes, check=None) -> None:
    """Write a whole file beside itself, then swap it in: a failed or
    concurrent write never leaves half a file under the real name. `check()`
    runs right before the swap; what it raises leaves the old file alone."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=path.name + ".", suffix=".aio-part", dir=path.parent)
    part = Path(name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if part.read_bytes() != data:
            raise OSError(f"{path.name} did not read back as written")
        if check:
            check()
        os.replace(part, path)
    finally:
        part.unlink(missing_ok=True)


class OutsideError(ValueError):
    """A path from a file or an archive pointed outside where it may write."""


def inside(root: Path, rel: str, absolute_ok: bool = False) -> Path:
    """Resolve `rel` under `root`, refusing anything that leaves it.

    Every path this tool writes to comes out of something somebody else
    wrote: an archive's member names, or the install manifest sitting in the
    game folder. `..` in either of those walks out of the folder, and a
    string prefix test is not enough to catch it - "C:/Games/game-other"
    starts with "C:/Games/game" (#79). Compare whole path parts instead.

    An archive member is never absolute, so `absolute_ok` is off by default.
    The install manifest is the exception: this tool writes an absolute
    entry itself when a backup or a Remix runtime lands outside the install
    folder, and refusing those meant an uninstall silently left them behind.
    Even then the path has to resolve under `root` - what is refused is a
    path that ESCAPES, not one that is written differently.
    """
    root = Path(root).resolve()
    p = Path(rel.replace("\\", "/"))
    parts = p.parts[1:] if p.anchor else p.parts
    for part in parts:
        if part in (".", ".."):
            continue
        if (":" in part or part.endswith((".", " ")) or any(ord(c) < 32 for c in part)
                or part.split(".", 1)[0].upper() in _WINDOWS_DEVICES):
            raise OutsideError(f"{rel} contains an unsafe Windows filename - refused.")
    if (p.is_absolute() or p.drive or rel.startswith(("/", "\\"))) \
            and not absolute_ok:
        raise OutsideError(f"{rel} is an absolute path - refused.")
    target = (p if p.is_absolute() else root / p).resolve()
    if target != root and root not in target.parents:
        raise OutsideError(f"{rel} points outside {root} - refused.")
    return target


def unzip_inside(zpath: Path, dest: Path) -> None:
    """Unpack a whole downloaded zip into dest, refusing it before the first
    write when any member would land outside dest or is a symbolic link.

    CPython's extractall already drops `..` and drive parts, but it does so
    silently and keeps going, and a link member is somebody else's path we
    would write through next (#1025). A release archive never needs either.
    zip_entries then bounds the count and the unpacked size, and every member
    is checked against the size and CRC the archive gives for it."""
    import zipfile
    dest = Path(dest)
    with zipfile.ZipFile(zpath) as z:
        for info in z.infolist():
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise OutsideError(f"{zpath.name}: {info.filename} is a symbolic link - refused.")
            inside(dest, info.filename)
        infos = zip_entries(z)
        dest.mkdir(parents=True, exist_ok=True)
        for info in infos:
            target = inside(dest, info.filename)
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            _copy_member(z, info, target)


def refuse_links(root: Path) -> None:
    """After an outside program unpacked into root (7-Zip, tar.exe): no link,
    junction or reparse point may be in there (#1025)."""
    root = Path(root)
    for dirpath, dirs, files in os.walk(root, followlinks=False):
        for n in dirs + files:
            p = Path(dirpath) / n
            try:
                st = os.lstat(p)
            except OSError:
                continue
            if os.path.islink(p) or getattr(st, "st_file_attributes", 0) & 0x400:
                raise OutsideError(f"{p.relative_to(root)} in the unpacked archive is a link - refused.")


def zip_members(zpath: Path) -> list[str]:
    import zipfile
    with zipfile.ZipFile(zpath) as z:
        return [info.filename for info in zip_entries(z)]


_WINDOWS_DEVICES = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
                    *(f"LPT{i}" for i in range(1, 10))}


def zip_entries(archive) -> list:
    """The members of an open ZipFile, their names and sizes checked before
    any of them reaches the disk."""
    infos = archive.infolist()
    if len(infos) > MAX_ZIP_MEMBERS or sum(info.file_size for info in infos) > MAX_UNPACKED:
        raise WrongContent("The archive exceeds its extraction limit.")
    seen = set()
    for info in infos:
        name = info.filename.replace("\\", "/")
        path = PurePosixPath(name)
        key = str(path).casefold()
        if (not path.parts or path.is_absolute() or ".." in path.parts or key in seen
                or any(":" in part or any(ord(c) < 32 for c in part) or part.endswith((".", " "))
                       or part.split(".", 1)[0].upper() in _WINDOWS_DEVICES for part in path.parts)
                or stat.S_ISLNK(info.external_attr >> 16) or info.external_attr & 0x400 or info.flag_bits & 1
                or info.file_size > MAX_DOWNLOAD
                or info.file_size > max(1, info.compress_size) * 1000):
            raise WrongContent(f"Unsafe or duplicate archive member: {info.filename}")
        seen.add(key)
    return infos


def _copy_member(archive, member, target: Path) -> None:
    with archive.open(member) as source, target.open("wb") as dest:
        shutil.copyfileobj(source, dest, 1 << 20)
    if target.stat().st_size != member.file_size:
        raise WrongContent(f"Truncated archive member: {member.filename}")


def extract_one(zpath: Path, member_suffix: str, dest: Path, writer=None) -> None:
    """Extract one unambiguous member, committing only after CRC/size checks."""
    import zipfile
    with zipfile.ZipFile(zpath) as z:
        suffix = member_suffix.replace("\\", "/").lower()
        matches = [info for info in zip_entries(z) if not info.is_dir()
                   and (info.filename.replace("\\", "/").lower().endswith(suffix)
                        if suffix.startswith(".") else
                        info.filename.replace("\\", "/").lower() == suffix
                        or info.filename.replace("\\", "/").lower().endswith("/" + suffix))]
        if not matches:
            raise RuntimeError(f"{zpath.name} does not contain {member_suffix}.")
        if len(matches) != 1:
            raise RuntimeError(f"{zpath.name} contains multiple matches for {member_suffix}.")
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as handle:
            temporary = Path(handle.name)
        try:
            _copy_member(z, matches[0], temporary)
            if writer:
                writer(temporary, dest)
            else:
                temporary.replace(dest)
        finally:
            temporary.unlink(missing_ok=True)


def extract_tree(zpath: Path, inner_dir: str, dest_dir: str, out_root: Path,
                 only_ext: tuple[str, ...] | None = None,
                 only_names: tuple[str, ...] | None = None, writer=None) -> list[Path]:
    """Flatten files under inner_dir into out_root/dest_dir.

    `only_names` keeps just those file names (case-insensitive) - used to
    take one shader out of a pack instead of the whole pack."""
    import zipfile
    written: list[Path] = []
    key = inner_dir.strip("/").lower()
    with zipfile.ZipFile(zpath) as z:
        selected, targets = [], set()
        for info in zip_entries(z):
            n = info.filename.replace("\\", "/")
            if info.is_dir():
                continue
            parts = n.split("/")
            # 'LumeniteFX-mainline/Shaders/x.fx' -> drop the archive root
            rel = "/".join(parts[1:]) if len(parts) > 1 else n
            rl = rel.lower()
            if not rl.startswith(key + "/"):
                continue
            tail = rel[len(key) + 1:]
            if "/" in tail:            # only files at this level
                continue
            if only_ext and not tail.lower().endswith(only_ext):
                continue
            if only_names and tail.lower() not in tuple(n.lower() for n in only_names):
                continue
            try:
                target = inside(Path(out_root) / dest_dir, tail)
            except OutsideError:
                raise WrongContent(f"Unsafe archive member: {n}") from None
            if str(target).casefold() in targets:
                raise WrongContent(f"Multiple archive members write {tail}.")
            targets.add(str(target).casefold())
            selected.append((info, target, tail))
        for info, target, tail in selected:
            target.parent.mkdir(parents=True, exist_ok=True)
            # The name of a staged copy: the next install removes one a crash left.
            with tempfile.NamedTemporaryFile(dir=target.parent, prefix=target.name + ".", suffix=".aio-part",
                                             delete=False) as handle:
                temporary = Path(handle.name)
            try:
                _copy_member(z, info, temporary)
                if writer:
                    writer(temporary, target)
                else:
                    temporary.replace(target)
            finally:
                temporary.unlink(missing_ok=True)
            # In the caller's own spelling of the folder: inside() resolves,
            # and a game reached through a junction (a Steam library moved
            # with mklink) resolves to another path - every caller then does
            # relative_to(out_root) and the install died there (#306).
            written.append(Path(out_root) / dest_dir / tail)
    return written


def fetch_text(url: str, _try: int = 0) -> bytes:
    _https_url(url)
    import urllib.request
    req = urllib.request.Request(url, headers=UA)
    try:
        with urllib.request.urlopen(req, timeout=60, context=ssl_context()) as r:
            check_final_host(url, r)
            return read_bounded(r)
    except URLError as e:
        if (isinstance(e, HTTPError)
                and e.code in RETRY_CODES and _try < RETRIES):
            time.sleep(RETRY_WAIT * (_try + 1))
            return fetch_text(url, _try + 1)
        if not isinstance(e, HTTPError):
            if untrusted(url.split("/")[2], e):
                raise untrusted(url.split("/")[2], e) from e
            if unreachable(_host(url), e):
                raise unreachable(_host(url), e) from e
            raise
        # (HTTPError is a URLError; the checks below apply to it only)
        # Same anonymous API allowance as sources._get; keep the message
        # identical so the user sees one clear explanation either way.
        if e.code in (403, 429) and urlsplit(url).hostname == "api.github.com":
            raise sources.RateLimited(
                "GitHub is rate limiting this connection (60 anonymous API "
                "requests per hour). Wait an hour and try again, or use a VPN / "
                "different network. Downloads already in the cache still work."
            ) from e
        if e.code in RETRY_CODES:
            host = url.split("/")[2] if "/" in url else url
            raise sources.Unavailable(
                f"{host} is not answering right now (HTTP {e.code}). That is "
                f"the server this file is published on, not your connection "
                f"and not this tool - it was asked {RETRIES + 1} times. "
                f"Wait a few minutes and install again: anything already "
                f"downloaded is cached and will not be fetched twice.") from e
        raise


# Said once, wherever the answer came off github.com's pages instead of
# the API - sources.json_or_html sets the same line for the components it
# resolves, and the installer prints whichever is set.
_HTML_FALLBACK = ("GitHub's API could not be reached; this release was read "
                  "from github.com's release pages instead.")


def json_get(url: str):
    """Read JSON from a URL, with github.com behind api.github.com.

    Every component that is not in sources.py reaches GitHub through here,
    and the API is the one host that fails on its own - 60 anonymous calls
    an hour, and the name a filter or an inspecting antivirus catches
    (#175). When the request fails for a reason that is about reaching the
    host rather than about the answer, the same release information is read
    off github.com's pages in the API's own shape, so the caller's asset
    matching is unchanged. A 404 or a 401 IS the answer and is raised.
    """
    try:
        return sources.note_digests(json.loads(fetch_text(url).decode("utf8")))
    except HTTPError as e:
        if e.code in (401, 404, 410):
            raise
        data = sources.release_json_html(url)
        if data is None:
            raise
        sources.last_fallback = _HTML_FALLBACK
        return data
    except Exception:
        data = sources.release_json_html(url)
        if data is None:
            raise
        sources.last_fallback = _HTML_FALLBACK
        return data


def offline() -> bool:
    """DLSS5_AIO_OFFLINE=1: nothing is asked of the network that the person
    did not ask for by installing or updating something."""
    return bool(os.environ.get("DLSS5_AIO_OFFLINE"))


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"
