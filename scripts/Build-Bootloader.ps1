# Rebuild PyInstaller's Windows bootloader from the pinned sdist, with MSVC.
#
# Why: the prebuilt run.exe/runw.exe shipped in the PyInstaller wheel are what
# Microsoft Defender's ML signatures flag on every build of this app
# (Trojan:Win32/Bearfoos.B!ml, and Wacatac.B!ml on the single-file era). The
# same source compiled here produces different bytes and scans clean on the
# same signature set. PyInstaller documents replacing the bootloader binaries
# in its own package as the supported way to use a self-built one.
#
# A machine without MSVC keeps the stock bootloader and this script says so.
# With -Require it stops the build instead: CI passes that, so no release goes
# out with the stub Defender reports.
[CmdletBinding()]
param([string]$Python, [string]$CacheDir, [switch]$Require)
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
# Build in the user's local app data, not under the repo: this repo can live
# on a mapped drive, and the long-path prefix bsdtar uses for deep archive
# members is rejected there ("Invalid argument").
if (-not $CacheDir) {
    $root = if ($env:LOCALAPPDATA) { $env:LOCALAPPDATA } else { $env:TEMP }
    $CacheDir = Join-Path $root 'dlss5-aio-bootloader'
}

# The source this was checked against. Another version is another source tree:
# refuse rather than compile something nobody looked at. PyPI's own address,
# fetched as a plain file: `pip download` runs a package's build code to read
# its metadata, which would run it before the hash below was ever compared.
$SDIST_VERSION = '6.22.3'
$SDIST_URL = 'https://files.pythonhosted.org/packages/63/41/f90302845945abd4ed647933ff5ee7c6ac93983187be67f897b6cb613331/pyinstaller-6.22.3.tar.gz'
$SDIST_SHA256 = '05eb2f5615503e72939a7224d68b4aff572c6b0438ee4a17d0a4b481f399362d'

function Say([string]$text) { Write-Host $text }
function Use-Stock([string]$why) {
    if ($Require) { throw "The bootloader was not rebuilt: $why" }
    Write-Warning "$why Keeping the stock PyInstaller bootloader; Defender may flag the build."
}

if (-not $Python) {
    $candidates = @(Get-Command python.exe -All -ErrorAction SilentlyContinue | ForEach-Object Source)
    $Python = $candidates | Where-Object { $_ -notlike '*\WindowsApps\*' -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
}
if (-not $Python) { Use-Stock 'No Python found.'; return }
$Python = (Resolve-Path -LiteralPath $Python).Path

$requirements = Get-Content -LiteralPath (Join-Path $repo 'requirements-build.txt') -Raw
if ($requirements -notmatch 'PyInstaller==([0-9.]+)') {
    Use-Stock 'requirements-build.txt names no PyInstaller version.'
    return
}
$version = $Matches[1]
if ($version -ne $SDIST_VERSION) {
    Use-Stock "requirements-build.txt asks for PyInstaller $version, this script knows the source of $SDIST_VERSION."
    return
}

# Where the installed PyInstaller keeps the binaries it will actually use.
$pkg = (& $Python -c 'import PyInstaller, os; print(os.path.dirname(PyInstaller.__file__))' | Out-String).Trim()
if (-not $pkg -or -not (Test-Path -LiteralPath $pkg)) {
    Use-Stock 'PyInstaller is not installed for this interpreter.'
    return
}
$target = Join-Path $pkg 'bootloader\Windows-64bit-intel'

# A compiler is the one hard requirement. Find MSVC the way every other tool
# does, through vswhere, and give up quietly when it is not there.
$vcvars = $null
$vswhere = $null
if (${env:ProgramFiles(x86)}) {
    $candidate = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
    if (Test-Path -LiteralPath $candidate) { $vswhere = $candidate }
}
if ($vswhere) {
    $install = (& $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath | Out-String).Trim()
    if ($install) {
        $candidate = Join-Path $install 'VC\Auxiliary\Build\vcvars64.bat'
        if (Test-Path -LiteralPath $candidate) { $vcvars = $candidate }
    }
}
if (-not $vcvars) {
    foreach ($guess in @(
        (Join-Path ${env:ProgramFiles} 'Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat'),
        (Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat'))) {
        if (Test-Path -LiteralPath $guess) { $vcvars = $guess; break }
    }
}
if (-not $vcvars) {
    Use-Stock 'No MSVC found (vcvars64.bat).'
    return
}

[IO.Directory]::CreateDirectory($CacheDir) | Out-Null
$tarball = Join-Path $CacheDir ("pyinstaller-$version.tar.gz")
if (-not (Test-Path -LiteralPath $tarball)) {
    Say "  fetching the source of PyInstaller $version"
    $part = "$tarball.part"
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
        $ProgressPreference = 'SilentlyContinue'
        Invoke-WebRequest -Uri $SDIST_URL -OutFile $part -UseBasicParsing -TimeoutSec 120
        Move-Item -LiteralPath $part -Destination $tarball -Force
    } catch {
        Remove-Item -LiteralPath $part -Force -ErrorAction SilentlyContinue
        Use-Stock "Could not download PyInstaller's source ($($_.Exception.Message))."
        return
    }
}

$hash = (Get-FileHash -LiteralPath $tarball -Algorithm SHA256).Hash.ToLower()
if ($hash -ne $SDIST_SHA256) {
    Remove-Item -LiteralPath $tarball -Force
    Use-Stock "The PyInstaller source has the hash $hash, not $SDIST_SHA256."
    return
}

$tree = Join-Path $CacheDir "pyinstaller-$version"
$bootloader = Join-Path $tree 'bootloader'
if (-not (Test-Path -LiteralPath (Join-Path $bootloader 'waf'))) {
    if (Test-Path -LiteralPath $tree) { Remove-Item -LiteralPath $tree -Recurse -Force }
    Say "  extracting to $tree"
    # The Windows bsdtar by full path: a PATH that starts with MSYS's GNU tar
    # reads "Z:\..." as a remote host and fails with "Cannot connect to Z:".
    # Only the bootloader subtree is taken: the sdist's news/ and AppImage
    # test data carry symlinks, which bsdtar cannot create on Windows.
    & (Join-Path $env:SystemRoot 'System32\tar.exe') -xzf $tarball -C $CacheDir `
        "pyinstaller-$version/bootloader" "pyinstaller-$version/PyInstaller/_shared_with_waf.py"
    $install_dir = Join-Path $tree 'PyInstaller\bootloader\Windows-64bit-intel'
    if ($LASTEXITCODE -eq 0 -and -not (Test-Path -LiteralPath $install_dir)) {
        [IO.Directory]::CreateDirectory($install_dir) | Out-Null
    }
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath (Join-Path $bootloader 'waf'))) {
        Use-Stock 'Could not extract the PyInstaller source.'
        return
    }
}

# waf needs the compiler on PATH, so it runs inside the vcvars environment.
$log = Join-Path $CacheDir 'waf.log'
$cmd = 'call "{0}" >nul && "{1}" waf all' -f $vcvars, $Python
$built = Join-Path $tree 'PyInstaller\bootloader\Windows-64bit-intel'
# Delete what this run must produce. Their presence afterwards is the proof
# waf finished: Start-Process's ExitCode reads empty under Windows PowerShell
# 5.1 even when the process has exited, so it cannot be trusted here.
foreach ($name in @('run.exe', 'runw.exe')) {
    Remove-Item -LiteralPath (Join-Path $built $name) -Force -ErrorAction SilentlyContinue
}
$process = $null
Push-Location $bootloader
try {
    # Not -Wait: PowerShell's -Wait can follow a grandchild that outlives the
    # build (MSVC's mspdbsrv.exe does), which hung a CI job. WaitForExit on
    # the process itself, bounded, is what is actually meant here.
    $process = Start-Process -FilePath 'cmd.exe' -ArgumentList '/d', '/c', $cmd -PassThru -NoNewWindow `
        -RedirectStandardOutput $log -RedirectStandardError (Join-Path $CacheDir 'waf.err.log')
    if (-not $process.WaitForExit(600000)) {
        try { $process.Kill() } catch { }
        Use-Stock 'The bootloader build did not finish in 10 minutes.'
        return
    }
} catch {
    $failure = $_.Exception.Message
} finally { Pop-Location }
if (-not $process) { Use-Stock "Could not start the bootloader build ($failure)."; return }
$missing = @(@('run.exe', 'runw.exe') | Where-Object { -not (Test-Path -LiteralPath (Join-Path $built $_)) })
if ($missing.Count) {
    Use-Stock "The bootloader build produced no $($missing -join ', ') (see $log)."
    return
}

# Only now touch the installed package: both files exist and came from waf.
foreach ($name in @('run.exe', 'runw.exe')) {
    Copy-Item -LiteralPath (Join-Path $built $name) -Destination (Join-Path $target $name) -Force
}
foreach ($name in @('run.exe', 'runw.exe')) {
    $h = (Get-FileHash -LiteralPath (Join-Path $target $name) -Algorithm SHA256).Hash.ToLower()
    Say ("  bootloader {0} {1}" -f $name, $h)
}
Say '  PyInstaller bootloader rebuilt from source with MSVC (Defender-clean build)'
