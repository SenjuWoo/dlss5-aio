"""Verify payload boundaries and real CLI behavior from a fresh ZIP extraction.

Only the packaged executable runs; no game is installed or changed.
"""
import argparse
import ctypes
import json
import os
import shutil
import subprocess
import tempfile
import sys
import zipfile
from ctypes import wintypes
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "_tools"))
from fake_pe import dll  # noqa: E402  (a real VERSIONINFO Windows itself reads)


def file_version(path: Path) -> str:
    """The version in the file's own properties, as Windows reads it."""
    api = ctypes.WinDLL("version")
    size = api.GetFileVersionInfoSizeW(str(path), None)
    data = ctypes.create_string_buffer(size)
    value, length = ctypes.c_void_p(), wintypes.UINT()
    if not size or not api.GetFileVersionInfoW(str(path), 0, size, data) or \
            not api.VerQueryValueW(data, "\\", ctypes.byref(value), ctypes.byref(length)):
        return ""
    fixed = ctypes.cast(value, ctypes.POINTER(wintypes.DWORD * 4)).contents
    return ".".join(str(n) for n in (fixed[2] >> 16, fixed[2] & 0xFFFF, fixed[3] >> 16, fixed[3] & 0xFFFF))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("--version", required=True)
    args = parser.parse_args()
    with zipfile.ZipFile(args.archive) as archive:
        names = archive.namelist()
        for name in names:
            path = PurePosixPath(name.replace("\\", "/"))
            assert not path.is_absolute() and ".." not in path.parts and ":" not in str(path), name
            assert path.suffix.lower() not in (".ps1", ".bat"), name
            # the one add-on inside is the probe built from this source
            assert path.suffix.lower() not in (".addon64", ".addon32") or \
                path.match("_internal/probe/dlss5-probe.addon*"), name
            # Tcl's time zones and translated messages: about 750 files nothing here reads
            assert not any(p in path.parts for p in ("tzdata", "msgs")), name
            # Only the frozen Python runtime under _internal may carry .py/.dll; never publisher DLLs at top level.
            assert path.suffix.lower() not in (".py", ".dll") or "_internal" in path.parts, name
            assert not any(v in path.name.lower() for v in ("nvngx", "streamline", "amd_fidelityfx", "libxess")), name
        roots = {PurePosixPath(name).parts[0] for name in names}
        assert roots == {f"DLSS5-AIO-v{args.version}"}, roots
        with tempfile.TemporaryDirectory(prefix="AIO fresh extraction with spaces ") as directory:
            archive.extractall(directory)
            folder = Path(directory) / next(iter(roots))
            exe = folder / "DLSS5-AIO.exe"
            assert exe.stat().st_size > 1_000_000
            assert (folder / "_internal").is_dir(), "one-folder runtime missing"
            for name in ("README.txt", "CHANGELOG.md", "LICENSE", "licenses/Python-LICENSE.txt",
                         "licenses/Tcl-LICENSE.txt", "licenses/Tk-LICENSE.txt", "licenses/Autopilot-MIT.txt",
                         "licenses/certifi-MPL-2.0.txt", "_internal/certifi/cacert.pem",
                         "DLSS5-AIO-cli.cmd", "_internal/DLSS5-AIO-cli.cmd", "_internal/lang/en.json", "_internal/probe/dlss5-probe.addon64",
                         "_internal/probe/dlss5-probe.addon32"):
                assert (folder / name).is_file(), name
            assert file_version(exe) == args.version + ".0", file_version(exe)
            env = dict(os.environ, LOCALAPPDATA=str(Path(directory) / "isolated-profile"))
            for flag, code, expected in (("--version", 0, args.version), ("--self-test", 0, '"status": "ok"'),
                                          ("--unknown-option", 2, "unrecognized arguments")):
                result = subprocess.run([str(exe), flag], capture_output=True, text=True, env=env,
                                        cwd=folder, timeout=60)
                assert result.returncode == code, (flag, result.returncode, result.stdout, result.stderr)
                assert expected in result.stdout + result.stderr, (flag, result.stdout, result.stderr)
                if flag == "--self-test":
                    report = json.loads(result.stdout)
                    assert report["status"] == "ok" and report["ca_bundle"] is True, report
                    # what a security fix has to reach: the interpreter and the TLS library inside
                    assert tuple(map(int, report["python"].split(".")[:2])) >= (3, 14), report
                    assert tuple(map(int, report["openssl"].split()[1].split(".")[:2])) >= (3, 5), report
                    print(f"python {report['python']}, {report['openssl']}")
            # PowerShell neither waits for a program without a console nor keeps what it prints; the
            # command file does both, with > and with $r =.
            for shell in filter(None, (shutil.which(name) for name in ("powershell", "pwsh"))):
                script = Path(directory) / "redirect.ps1"
                script.write_text("& $args[0] --self-test > $args[1]\n$a = $LASTEXITCODE\n"
                                  "$b = & $args[0] --version\n& $args[0] --unknown-option 2> $null\n"
                                  "Write-Output \"$a|$b|$LASTEXITCODE\"\n", encoding="ascii")
                told = Path(directory) / "self test.json"
                result = subprocess.run([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script),
                                         str(folder / "DLSS5-AIO-cli.cmd"), str(told)],
                                        capture_output=True, text=True, env=env, cwd=directory, timeout=180)
                assert result.stdout.strip() == f"0|{args.version}|2", (shell, result.stdout, result.stderr)
                raw = told.read_bytes()
                assert json.loads(raw.decode("utf-16" if raw[:2] == b"\xff\xfe" else "utf-8-sig"))["status"] == "ok"
            # A game named by a relative path: the bootloader's SetDllDirectoryW made 2.2.4
            # read every version as "" here. Source runs cannot see this; only the frozen exe can.
            game = Path(directory) / "Fixture Game" / "bin"
            game.mkdir(parents=True)
            (game / "FixtureGame.exe").write_bytes(dll("1.0.0"))
            (game / "nvngx_dlss.dll").write_bytes(dll("3.7.20"))
            result = subprocess.run([str(exe), "Fixture Game", "--scan-dlls"], capture_output=True, text=True,
                                    env=env, cwd=directory, timeout=180)
            assert result.returncode == 0, ("--scan-dlls", result.returncode, result.stdout, result.stderr)
            rows = json.loads(result.stdout)["runtimes"]
            assert [(r["family"], r["version"]) for r in rows] == [("dlss", "3.7.20")], rows
    print("PASS: payload-only ZIP, licenses, fresh extraction, packaged version/self-test/invalid CLI, "
          "relative-target runtime scan, output and exit code in PowerShell")


if __name__ == "__main__":
    main()
