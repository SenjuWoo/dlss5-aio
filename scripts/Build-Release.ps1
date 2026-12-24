# Build and verify a payload-only portable ZIP; never include game/runtime caches.
# Needs Python 3.14 with requirements-build.txt installed. The work folder under .build is removed
# after a build that passed its own test, and kept after one that did not or with -KeepBuild.
[CmdletBinding()]
param([string]$OutputDir, [string]$Python, [switch]$RequireCompiler, [switch]$KeepBuild)
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
if (-not $OutputDir) { $OutputDir = Join-Path $repo 'dist' }
$OutputDir = [IO.Path]::GetFullPath($OutputDir)
[IO.Directory]::CreateDirectory($OutputDir) | Out-Null

# The project's own .venv first, then a real installed interpreter, never a Windows Store alias.
if (-not $Python) { $Python = @(Join-Path $repo '.venv\Scripts\python.exe') | Where-Object { Test-Path -LiteralPath $_ } }
if (-not $Python) {
    $candidates = @(Get-Command python.exe -All -ErrorAction SilentlyContinue | ForEach-Object Source)
    $Python = $candidates | Where-Object { $_ -notlike '*\WindowsApps\*' -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
}
if (-not $Python) { throw 'No working Python found. Install Python 3.14 or pass -Python with its executable path.' }
$Python = (Resolve-Path -LiteralPath $Python).Path
$version = (& $Python (Join-Path $repo 'app\dlss5_aio.py') --version | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or $version -notmatch '^\d+\.\d+\.\d+$') { throw 'Cannot read the application version.' }

# A build is made of what the lock file names, not of whatever happens to be installed.
$wrong = & $Python -c @'
import importlib.metadata as m, re, sys
for name, wanted in re.findall(r'^([\w-]+)==([\w.]+)', open(sys.argv[1], encoding='utf8').read(), re.M):
    try:
        have = m.version(name)
    except m.PackageNotFoundError:
        have = 'missing'
    if have != wanted:
        print(f'{name} is {have}, not {wanted}')
'@ (Join-Path $repo 'requirements-build.txt')
if ($LASTEXITCODE -ne 0 -or $wrong) {
    throw "Install the locked build tools first (python -m pip install --require-hashes -r requirements-build.txt): $($wrong -join '; ')"
}
$buildRoot = Join-Path $repo ('.build\' + [guid]::NewGuid().ToString('N'))
$payload = Join-Path $buildRoot ('DLSS5-AIO-v' + $version)

# Defender's ML signatures flag the bootloader that ships inside the
# PyInstaller wheel (Trojan:Win32/Bearfoos.B!ml). The same source compiled
# here scans clean; on a machine without MSVC the stock one stays and the
# warning says so, unless -RequireCompiler makes that an error.
# Runs before PyInstaller, which copies whatever is there.
& (Join-Path $PSScriptRoot 'Build-Bootloader.ps1') -Python $Python -Require:$RequireCompiler

# The in-game probe, compiled from app\probe. Without it the program installs
# everything else and says that the probe is not in this build.
& cmd.exe /d /c (Join-Path $repo 'app\probe\build.bat')
if ($LASTEXITCODE -ne 0) {
    if ($RequireCompiler) { throw 'The in-game probe was not built.' }
    Write-Warning 'The in-game probe was not built; this package goes without it.'
}
[IO.Directory]::CreateDirectory($payload) | Out-Null

# Freeze from the committed spec; large publisher DLLs remain runtime downloads.
Push-Location $repo
try {
    & $Python -m PyInstaller --noconfirm --clean --distpath (Join-Path $buildRoot 'frozen') --workpath (Join-Path $buildRoot 'work') app/aio.spec
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed.' }
} finally { Pop-Location }
$frozen = Join-Path $buildRoot 'frozen\DLSS5-AIO'
if (-not (Test-Path -LiteralPath (Join-Path $frozen 'DLSS5-AIO.exe'))) { throw 'PyInstaller produced no one-folder build.' }
Copy-Item -Path (Join-Path $frozen '*') -Destination $payload -Recurse
foreach ($name in @('START-HERE.txt', 'CHANGELOG.md', 'LICENSE', 'LICENSE.md', 'CREDITS.md')) {
    Copy-Item -LiteralPath (Join-Path $repo $name) -Destination $payload
}
$notices = Join-Path $payload 'licenses'
[IO.Directory]::CreateDirectory($notices) | Out-Null
Copy-Item -LiteralPath (Join-Path $repo 'app\UPSTREAM-LICENSE.txt') -Destination (Join-Path $notices 'Autopilot-MIT.txt')
# base_prefix, not the exe folder: a venv's Scripts\ holds none of the license files.
$pythonRoot = (& $Python -c 'import sys; print(sys.base_prefix)' | Out-String).Trim()
foreach ($pair in @(@('LICENSE.txt', 'Python-LICENSE.txt'), @('tcl\tcl8.6\license.terms', 'Tcl-LICENSE.txt'), @('tcl\tk8.6\license.terms', 'Tk-LICENSE.txt'))) {
    $notice = Join-Path $pythonRoot $pair[0]
    # CPython's Windows distribution embeds Tcl's notice in its full license.
    if (-not (Test-Path -LiteralPath $notice) -and $pair[1] -eq 'Tcl-LICENSE.txt') {
        $notice = Join-Path $pythonRoot 'LICENSE.txt'
        if ((Get-Content -LiteralPath $notice -Raw) -notmatch 'Tcl/Tk') { $notice = $null }
    }
    # Newer CPython installs ship no Tcl/Tk notice; use the official license.terms vendored in app\.
    if (-not $notice -or -not (Test-Path -LiteralPath $notice)) {
        $notice = Join-Path $repo ('app\' + ($pair[1] -replace '-LICENSE\.txt$', '') + '-LICENSE.txt')
    }
    if (-not (Test-Path -LiteralPath $notice)) { throw ('Required runtime license missing: ' + $pair[0]) }
    Copy-Item -LiteralPath $notice -Destination (Join-Path $notices $pair[1])
}

# What the probe is compiled with.
foreach ($pair in @(@('reshade\LICENSE.md', 'ReShade-BSD-3-Clause.md'), @('imgui\LICENSE.txt', 'Dear-ImGui-MIT.txt'))) {
    Copy-Item -LiteralPath (Join-Path $repo ('app\probe\third_party\' + $pair[0])) -Destination (Join-Path $notices $pair[1])
}

# The CA bundle is the one third-party package inside the build; its notice ships with it.
$bundleLicense = (& $Python -c "import importlib.metadata as m; d = m.distribution('certifi'); print(next(str(d.locate_file(f)) for f in d.files if f.name == 'LICENSE'))" | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or -not $bundleLicense -or -not (Test-Path -LiteralPath $bundleLicense)) {
    throw 'certifi (requirements-build.txt) or its license is missing; the build would ship without a CA bundle.'
}
Copy-Item -LiteralPath $bundleLicense -Destination (Join-Path $notices 'certifi-MPL-2.0.txt')

# The shipped docs' relative source links need the referenced text alongside them.
[IO.Directory]::CreateDirectory((Join-Path $payload 'docs')) | Out-Null
foreach ($name in @('AUDIT.md', 'RUNTIME-SOURCES.md')) { Copy-Item -LiteralPath (Join-Path $repo ('docs\' + $name)) -Destination (Join-Path $payload 'docs') }
Copy-Item -LiteralPath (Join-Path $repo 'app\UPSTREAM.md') -Destination (Join-Path $notices 'UPSTREAM.md')
[IO.Directory]::CreateDirectory((Join-Path $payload 'app')) | Out-Null
foreach ($name in @('UPSTREAM.md', 'UPSTREAM-LICENSE.txt')) { Copy-Item -LiteralPath (Join-Path $repo ('app\' + $name)) -Destination (Join-Path $payload 'app') }
$packReadme = @"
DLSS 5 AIO $version

Run DLSS5-AIO.exe, then scan or add a game.
DLSS files updates the NVIDIA, AMD and Intel DLLs a game already has.
A game's page holds neural rendering, driver and Windows settings, diagnosis and its history.
My PC checks this PC and lists every change in force, with one button that puts all of it back.
Originals are kept and checked before they go back; files you changed later stay as they are.
Close the game and other mod managers before changing it.

Log: %LOCALAPPDATA%\dlss5-aio\aio.log
Detailed logging: help > debug logging, or --debug.
Source, illustrated documentation and validation: https://github.com/SenjuWoo/dlss5-aio
Licenses: LICENSE, LICENSE.md and licenses/.
This ZIP contains no NVIDIA/AMD/Intel DLLs or third-party installers.
"@
[IO.File]::WriteAllText((Join-Path $payload 'README.txt'), $packReadme, (New-Object Text.UTF8Encoding($false)))
[IO.File]::WriteAllText((Join-Path $payload 'README.md'), $packReadme, (New-Object Text.UTF8Encoding($false)))
$zip = Join-Path $OutputDir ('DLSS5-AIO-v' + $version + '-win-x64.zip')
Compress-Archive -Path $payload -DestinationPath $zip -Force
# No standalone EXE asset: the one-folder EXE cannot start without _internal. The self-updater
# checks the ZIP hash and the hash of the EXE inside it, so both are listed.
$sums = @()
foreach ($artifact in @((Join-Path $payload 'DLSS5-AIO.exe'), $zip)) {
    $sums += ((Get-FileHash -LiteralPath $artifact -Algorithm SHA256).Hash.ToLower() + '  ' + [IO.Path]::GetFileName($artifact))
}
[IO.File]::WriteAllLines((Join-Path $OutputDir 'SHA256SUMS.txt'), $sums, (New-Object Text.UTF8Encoding($false)))
& $Python (Join-Path $repo 'scripts\verify_package.py') $zip --version $version
if ($LASTEXITCODE -ne 0) { throw "Fresh package verification failed. The build is kept in $buildRoot" }

# Only folders this script made: named by a GUID, directly under .build, and no link.
function Remove-BuildFolder([string]$folder) {
    $item = Get-Item -LiteralPath $folder -Force
    if ($item.Name -notmatch '^[0-9a-f]{32}$' -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) { return }
    Remove-Item -LiteralPath $folder -Recurse -Force -ErrorAction SilentlyContinue
}
if (-not $KeepBuild) {
    Remove-BuildFolder $buildRoot
    Get-ChildItem -LiteralPath (Join-Path $repo '.build') -Directory |
        Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-7) } | ForEach-Object { Remove-BuildFolder $_.FullName }
}
Write-Output ('Verified release: ' + $zip)
