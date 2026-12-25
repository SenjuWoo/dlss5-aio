r"""DLSS 5 AIO - entry point.

GUI:            DLSS5-AIO.exe
Command line:   DLSS5-AIO.exe "D:\Games\Game" [--check | --remove]
                                                    [--route native|upstream|optiscaler|renodx|bridge|feeder|standalone|uplift|remix|amd|foveated]
                                                    [--dxvk | --no-dxvk] [--remix-swap] [--vr]
                                                    [--vr-headset | --no-vr-headset]
                                                    [--no-gpu-pref] [--test-without-dlss]
                                                    [--opti-build y4my4my4m|wilsjo2|wilsjo2-mfg|janblade|jlrouzies]
                                                    [--feed-helper] [--fps-cap 60]
                                                    [--highlight-protect | --no-highlight-protect]
                                                    [--own-fg "D:\Downloads\version.dll" | sm86 | enabler]
                                                    [--own dlssnr|optiscaler|reshade|feeder="D:\Downloads\file"]
One game's DLLs:  DLSS5-AIO.exe "D:\Games\Game" --scan-dlls | --update-dlls | --restore-dlls
Every game:       DLSS5-AIO.exe --list-games | --scan-all | --update-all | --restore-all

The four library commands take no game and print one JSON document on the
standard output; what they are doing goes to the error output. --list-games
and --scan-all write nothing. --update-all follows the window's "update
all": a game with an anti-cheat, one that is running, one marked "keep its
own" and one hidden in the library are left as they are, and each says so.
--restore-all puts the game's own files back wherever this tool changed
them, except in a game that is running. The exit code is 0 only when
nothing failed; a game left alone on purpose is not a failure.

--route amd runs DLSS 5's neural-rendering network on an AMD Radeon card
through TheAutomatic's DLSSNR-AMD, on Vulkan - NVIDIA's runtime is not
used. A 64-bit game with a DLSS, FSR or XeSS option gets it as an
OptiScaler plugin (End opens NR Control); other DirectX 10/11/12 games get
it through ReShade. RDNA4 (RX 9000) is its main target; RDNA3 and RDNA3.5
run it as experimental.

--route foveated installs ClarkCheekyKent's CheekyFoveatedDLSS: the game's
own DLSS at full cost in the centre of the frame and cheaper at the edges,
for ultrawide screens and VR, with the neural pass in the same place (F8
opens its menu). It needs a 64-bit DirectX 11/12 or Vulkan game that
already uses DLSS (SR); VR games with DLSS work the same way, per its
author. Its OpenXR layer has an installer of its own, which this tool
does not run. No ReShade.

--route uplift installs the GITC-Uplift add-on. It starts switched off:
its own tab in the ReShade overlay turns it on.

--test-without-dlss installs the route's loader and ReShade with the
neural pass switched off, to tell a crash of the game with the loader from
a crash of the pass. Install again without it to switch the pass on.

--dxvk runs a D3D11 game on Vulkan through DXVK, with ReShade as a Vulkan
layer instead of a DLL inside the game. Games known to need it (MGS V) get
it by default; --no-dxvk turns that off.

--remix-swap applies to --route remix only: when the game's RTX Remix mod
ships a runtime with no DLSS 5 neural pass, replace it with a community
build that has one. Experimental - it also replaces whatever game-specific
fixes the mod's own runtime carried.

--vr registers ReShade's OpenXR layer as well, for a game that draws
through OpenXR. The desktop window is only a mirror, so a proxy DLL on its
own changes nothing in the headset; OpenVR/SteamVR titles are not reached
either way. The registration is per user rather than per game, and the
last VR uninstall removes it. Untried with a headset here.

--vr-headset applies with --vr to a 64-bit game on the ReShade routes:
ReShade goes in as its OpenXR layer only, with no proxy DLL beside the
game. Untested.

--no-gpu-pref leaves Windows' graphics setting alone. By default, on a
machine with an NVIDIA card and another GPU (a laptop), the game - and the
feeder's helper process - are set to High performance so they draw on the
NVIDIA card; a choice already made there is kept, --remove takes it out.

--opti-build applies to --route optiscaler only and picks a fork other
than Dagherbou's: y4my4my4m (multi-pass, multi-frame generation),
wilsjo2 (the neural pass before the upscaler - installed with that
placement switched on, which is off in the fork's own default), or
wilsjo2-mfg (the same, from that fork's RTX 40 multi-frame generation
package; refused on a card known not to be an RTX 40), or janblade (a fork
of wilsjo2's, the same placement), or jlrouzies (wilsjo2's, with the
neural-rendering settings in OptiScaler.ini applied while the game runs).
None of them has been run here.

--feed-helper applies to --route feeder on a 64-bit game: DLSS runs in
host64\dlss5-feed-host64.exe instead of the game's own process, for a game
whose process cannot start it (feeder 1.18.0 and newer).

--fps-cap applies to --route optiscaler only: OptiScaler holds the game at
that many frames per second (1-1000); 0 takes the cap off.

--highlight-protect applies to --route feeder and bridge only: a shader
after the neural pass that keeps bright skies, lamps and fire from being
flattened by it.

A reinstall keeps the last install's headset mode, frame cap and highlight
protection unless one of these flags is given.

--own-fg applies to --route optiscaler on a D3D12 game only: frame
generation files you downloaded yourself - dlssg_for_sm86 (its version.dll,
with dlssg_sm86.ini beside it, or one of its alternatives\ proxies with the
ini copied beside it) or DLSS Enabler (its version.dll). Give the path of
the dll the first time; the tool keeps a copy, and after that its name is
enough: sm86, sm86-winmm, sm86-dxgi, sm86-d3d12, sm86-dbghelp or enabler.
Experimental, and out again on --remove.

--own puts a file you downloaded yourself in place of the download for
one component: --own dlssnr="D:\Downloads\nvngx_dlssnr.dll". The kinds are
dlssnr, optiscaler (its .zip or .7z), reshade (ReShade64.dll or
ReShade32.dll) and feeder (its .addon64 or .addon32); give --own once for
each. Every file is checked against the game, the route and the card
before anything is written.

--allow-anticheat installs into a game that has an anti-cheat, or into one
whose folder could not be checked for one. Without it such a game is
refused: the window asks first, and a command line cannot. Do not play the
game online with add-ons in it.
"""
from __future__ import annotations

import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from core import (community, dlss, games, gpu, installer,  # noqa: E402
                  optiscaler, prefs, reshade_ini, update)


class _Output:
    """stdout or stderr of a command. PowerShell closes the pipe of
    `DLSS5-AIO.exe ... > file` without waiting for a program that has no
    console, and a line of progress that could not be printed made the install
    a failed one, which was then taken back. What cannot be written is lost."""

    def __init__(self, stream):
        self._stream, self._lost = stream, False

    def _try(self, do, answer):
        if not self._lost:
            try:
                return do()
            except (OSError, ValueError) as error:
                from core import log
                self._lost = True
                log.write(f"the output of this command could not be written any more: {error}", "warn")
        return answer

    def write(self, text):
        return self._try(lambda: self._stream.write(text), len(text))

    def flush(self):
        return self._try(self._stream.flush, None)

    def __getattr__(self, name):
        return getattr(self._stream, name)


def _console() -> None:
    _attach()
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name)
        if stream is not None and not isinstance(stream, _Output):
            setattr(sys, name, _Output(stream))


def _attach() -> None:
    """The exe is built without a console window, so attach to the calling
    terminal when run from one - otherwise CLI output goes nowhere."""
    if sys.stdout is not None:
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
        return
    # Windowed executables still receive redirected handles from subprocesses.
    try:
        import _winapi
        import msvcrt
        import os
        process = _winapi.GetCurrentProcess()
        for name, kind in (("stdout", _winapi.STD_OUTPUT_HANDLE), ("stderr", _winapi.STD_ERROR_HANDLE)):
            handle = _winapi.GetStdHandle(kind)
            if handle not in (None, 0, -1):
                copied = _winapi.DuplicateHandle(process, handle, process, 0, False, _winapi.DUPLICATE_SAME_ACCESS)
                fd = msvcrt.open_osfhandle(copied, os.O_WRONLY | os.O_TEXT)
                setattr(sys, name, os.fdopen(fd, "w", encoding="utf-8", errors="replace", buffering=1))
        if sys.stdout is not None:
            return
    except (OSError, ImportError, AttributeError):
        pass
    try:
        import ctypes
        ATTACH_PARENT = -1
        if ctypes.windll.kernel32.AttachConsole(ATTACH_PARENT):
            sys.stdout = open("CONOUT$", "w", encoding="utf-8", errors="replace",
                              buffering=1)
            sys.stderr = open("CONOUT$", "w", encoding="utf-8", errors="replace",
                              buffering=1)
            return
    except Exception:
        pass
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def _settings(route: str, vr: bool, prev, vr_headset: bool | None,
              fps_cap: int | None, highlight_protect: bool | None):
    """Headset mode, frame cap and highlight protect for this run: the flag
    when one was given, else the last install's record - a command-line
    reinstall used to drop what the window had set. Each only where it
    applies. Returns (Options fields, lines to print)."""
    hs = vr_headset if vr_headset is not None else bool(prev is not None and prev.vr_headset)
    cap = fps_cap if fps_cap is not None else (prev.fps_cap if prev is not None else 0)
    hp = (highlight_protect if highlight_protect is not None
          else bool(prev is not None and prev.highlight_protect))
    applies_hs = vr and route not in (dlss.OPTI, dlss.REMIX, dlss.AMD, dlss.FOVEATED)
    applies_cap = route == dlss.OPTI
    applies_hp = route in installer.HP_ROUTES
    lines = []
    if vr_headset and not applies_hs:
        lines.append("note    : --vr-headset applies with --vr on the ReShade routes only; ignored here")
    if fps_cap and not applies_cap:
        lines.append("note    : --fps-cap applies to --route optiscaler only; ignored here")
    if highlight_protect and not applies_hp:
        lines.append("note    : --highlight-protect applies to --route feeder and bridge only; ignored here")
    hs, cap, hp = hs and applies_hs, (cap if applies_cap else 0), hp and applies_hp
    kept = [w for w, on, flag in (("VR headset mode", hs, vr_headset),
                                  (f"frame cap {cap} fps", cap, fps_cap),
                                  ("highlight protect", hp, highlight_protect))
            if on and flag is None]
    if kept:
        lines.append(f"kept    : {', '.join(kept)} (from the last install)")
    return dict(vr_headset=hs, fps_cap=cap, highlight_protect=hp,
                highlight_strength=prev.highlight_strength if hp and prev is not None else -1,
                highlight_threshold=prev.highlight_threshold if hp and prev is not None else -1), lines


def cli(target: Path, remove: bool, check: bool, route: str = "",
        dxvk: bool | None = None, game=None, remix_swap: bool = False,
        vr: bool = False, opti_build: str = "", gpu_pref: bool = True,
        own_fg: str = "", feed_helper: bool = False, vr_headset: bool | None = None,
        fps_cap: int | None = None, highlight_protect: bool | None = None,
        own_files: dict | None = None, nr_off: bool = False, allow_anticheat: bool = False) -> int:
    g = game or games.manual(target)
    recorded = any((g.install_dir / name).is_file()
                   for name in (installer.MANIFEST,) + installer.LEGACY_MANIFESTS)
    if not g.exe and not (remove and recorded):
        print(f"error: no executable found in {target}", file=sys.stderr)
        return 1
    # Recovery depends on the saved files, not whether a fresh install fits this PC.
    if remove:
        try:
            removed = installer.uninstall(g, on_log=print)
        except Exception as e:
            from core import log
            log.exception("removing neural installation", e)
            print(f"error: {e}", file=sys.stderr)
            return 1
        print(f"Removed {len(removed)} items from {g.install_dir}.")
        return 0
    need = installer.wants_dxvk(g)
    use_dxvk = bool(need) if dxvk is None else dxvk
    card, sm = gpu.detect()
    sup = dlss.detect(g.install_dir, g.folder, g.api, g.bitness or 0, sm,
                      driver=gpu.driver_version(), shared=community.cached(),
                      exe=g.exe)
    level, why_rel = installer.reliability(g, sup.recommended)
    print(f"game    : {g.name}")
    if card:
        drv = gpu.driver_version()
        print(f"gpu     : {card} ({gpu.label(sm)})" + (f"  driver {drv}" if drv else ""))
        # ...the warning itself is printed after --route has had its say,
        # a few lines below: it depends on which route is actually used.
    else:
        vendor = gpu.other_vendor()
        if vendor == "AMD":
            print("gpu     : no NVIDIA card detected")
            for line in gpu.AMD_ANSWER.splitlines():
                print("          " + line.strip())
        else:
            print("gpu     : no NVIDIA card detected - dlss5 will not run")
    print(f"exe     : {g.exe}")
    print(f"arch    : {g.bit_label}   API: {g.api} ({g.api_why})")
    if route:
        if route not in sup.options:
            print(f"error: route '{route}' is not available for this game "
                  f"(options: {', '.join(sup.options)})", file=sys.stderr)
            return 1
        sup.recommended = route
        # An explicit --route is the answer; the reason and the outlook
        # belong to the recommendation it just overrode - printing either
        # would describe a route this run is not taking.
        sup.reason = ""
        level, why_rel = installer.reliability(g, sup.recommended)
    if card:
        # The same warning the install page shows, for the route that will
        # actually be installed. A command-line install on a driver that
        # cannot run any of this used to proceed in silence.
        warn = dlss.driver_warning(sup.recommended, gpu.driver_version(),
                                   offered=sup.options)
        if warn:
            print(f"driver  : {warn}")
        said = community.driver_note(community.cached(), gpu.driver_version() or "",
                                     sup.recommended)
        if said:
            print(f"shared  : {said}")
    print(f"route   : {dlss.LABELS[sup.recommended]}")
    for o in sup.options:
        usable, note = dlss.fit(o, g.api, sup.native_dlss, sm,
                                upscaler=sup.upscaler)
        print(f"          {'*' if o == sup.recommended else ' '} {o:<11}"
              f"{'' if usable else 'NOT FOR THIS PC - '}{note}")
    if sup.native_dlss:
        print(f"          DLSS runtime files detected "
              f"({', '.join(sup.evidence[:3])})")
    elif sup.upscaler:
        print(f"          {dlss.UPSCALER_NAMES[sup.upscaler]} runtime files detected "
              f"and no DLSS found ({', '.join(sup.upscaler_evidence[:3])})")
    if sup.reason:
        print(f"          {sup.reason}")
    print(f"outlook : {level} - {why_rel}")
    if use_dxvk and not installer.uses_dxvk(g, installer.Options(path=sup.recommended, dxvk=True)):
        if dxvk:
            print(f"note    : --dxvk does not apply to {g.api} on --route {sup.recommended}; ignored here")
        use_dxvk = False
    if use_dxvk:
        print(f"dxvk    : yes - {need + ' closes itself when ReShade hooks it; ' if need else ''}"
              f"the game will render on Vulkan and ReShade loads as a Vulkan "
              f"layer (--no-dxvk to turn this off)")

    if own_fg and sup.recommended != installer.OPTI:
        print("note    : --own-fg applies to --route optiscaler only; ignored here")
        own_fg = ""
    elif own_fg and g.api != "DX12":
        # the window shows the row on D3D12 games only: DLSS frame
        # generation is D3D12 (gate 2.0.7)
        print(f"note    : --own-fg applies to D3D12 games only ({g.api} here); ignored")
        own_fg = ""
    elif own_fg:
        from core import ownfg as _ofg
        print(f"fg files: {_ofg.label(own_fg)} - {', '.join(_ofg.dests(own_fg))} "
              f"({_ofg.UNTRIED})")
    if opti_build and sup.recommended != installer.OPTI:
        print("note    : --opti-build applies to --route optiscaler only; ignored here")
        opti_build = ""
    if feed_helper and (sup.recommended != dlss.FEEDER or g.bitness != 64):
        print("note    : --feed-helper applies to --route feeder on a 64-bit game only; ignored here")
        feed_helper = False

    keep, lines = _settings(sup.recommended, vr, installer.options_from_manifest(g.install_dir),
                            vr_headset, fps_cap, highlight_protect)
    for line in lines:
        print(line)
    popt = installer.Options(path=sup.recommended, native_dlss=sup.native_dlss,
                             dxvk=use_dxvk, vr=vr, opti_build=opti_build, upscaler=sup.upscaler,
                             remix_swap=remix_swap, gpu_pref=gpu_pref, own_fg=own_fg,
                             feed_helper=feed_helper, own_files=dict(own_files or {}),
                             nr_off=nr_off, allow_anticheat=allow_anticheat, **keep)
    # --own: each file checked as the window checks it, before anything is
    # written (a wrong kind, a missing file, the wrong architecture or card)
    for kind, path in popt.own_files.items():
        problem = installer.own_file_problem(kind, path, g, popt)
        if problem:
            print(f"error: --own {kind}: {problem}", file=sys.stderr)
            return 2

    ok, why = installer.check_supported(g)
    if check:
        # The RTX 40 MFG package on another card is refused by install()
        # before a file is written; --check said "ready" over it (gate
        # 2.0.5). The same check, the same words.
        refused = (optiscaler.card_refusal(opti_build, sm)
                   if ok and sup.recommended == installer.OPTI else "")
        if ok and not refused:
            # the card no route runs on (#770), refused by install() too
            refused = gpu.no_dlss_here() or ""
        if ok and not refused and own_fg:
            refused = installer._own_fg_refusal(g.install_dir, popt)
        # ...and everything else install() refuses before the first write
        # (an old Radeon, another mod's loader, a mod manager's folder,
        # DLSS 5 built in, the game running): --check said "ready" over all
        # of them.
        blockers = installer.preview(g, popt).blockers if ok and not refused else []
        why_ac = installer.anticheat_problem(g) if ok else ""
        if why_ac and not allow_anticheat:
            blockers = blockers + [f"{why_ac} - use --allow-anticheat to install anyway"]
        print(f"installed: {'yes' if g.installed else 'no'}")
        print(f"status   : {(refused or (blockers[0] if blockers else 'ready')) if ok else why}")
        for b in blockers[1:]:
            print(f"blocked  : {b}")
        # The one mode whose whole job is "look, write nothing" was the one
        # that never said the executable is a launcher: the warning reached
        # the command line only in install()'s report, after the files were
        # already written.
        launcher = installer.launcher_warning(g)
        if launcher:
            print(f"warning  : {launcher}")
        if why_ac and allow_anticheat:
            print(f"warning  : {why_ac}")
        local, _ = prefs.find_renodx()
        print(f"renodx   : {local.name if local else 'will download from the mirror'}")
        if ok:
            print(f"plan     : {' -> '.join(installer.plan(g, popt))}")
            # ...and what the MFG package needs from the game, which only
            # the finished install used to say.
            for w in installer._mfg_warnings(g, popt, g.install_dir):
                print(f"warning  : {w}")
            if popt.opti_build == optiscaler.PRESR_MFG and popt.fg and g.api == "DX12":
                print(f"warning  : {installer.MFG_FSR_FG}")
            gp = installer._gpu_pref_line(g.install_dir, g, popt)
            if gp:
                print(f"outside  : {gp} (--no-gpu-pref to skip)")
        return 0 if ok and not refused and not blockers else 1
    if not ok:
        print(f"error: {why}", file=sys.stderr)
        return 1

    try:
        rep = installer.install(
            g, popt,
            on_log=print,
            on_prog=lambda p, m: print(f"\r  {p:3d}%  {m:<60}", end="", flush=True))
    except installer.InstallError as e:
        print(f"\nerror: {e}", file=sys.stderr)
        return 1
    if installer.record_lost(rep):
        print(f"\n\nInstalled, but no record was saved - {len(rep.written)} files written.")
    else:
        print(f"\n\nDone - {len(rep.written)} files written.")
    for w in rep.warnings:
        print(f"  ! {w}")
    # The remix route has no ReShade overlay at all - its settings live in
    # the Remix menu, so the usual advice would send people to a key that
    # does nothing there.
    if sup.recommended == dlss.REMIX or route == dlss.REMIX:
        print("In game: press Alt+X, then 'Developer Settings Menu', then the "
              "Post-Processing tab: 'Enable Neural Uplift (DLSS-NR)'.")
    elif nr_off:
        print("In game: play until it either crashes or clearly does not. DLSS 5 is "
              "switched off in this install; install again without --test-without-dlss "
              "to switch it on.")
    elif sup.recommended == dlss.FOVEATED:
        # no ReShade on this route; CheekyFoveatedDLSS has its own menu
        print("In game: turn DLSS on in the game's own settings - CheekyFoveatedDLSS "
              "works on the game's DLSS. F8 opens its menu, and what you change there "
              "is saved by it.")
    elif sup.recommended == dlss.AMD:
        # DLSSNR-AMD has no DLSS 5 panel: its keys and settings depend on how
        # it went in (OptiScaler plugin or ReShade), which install() says
        for n in rep.notes:
            print(f"  {n}")
    elif sup.recommended == dlss.UPLIFT:
        print(f"In game: press {reshade_ini.overlay_key_name()}, open the GITC "
              f"Uplift tab and tick Enable - it starts switched off. The card "
              f"at the top of the tab says whether it is working.")
    elif sup.recommended == dlss.FEEDER and g.bitness == 32:
        # See the matching note in gui.py: the DLSS 5 page is in the game's
        # own overlay and drives the 64-bit helper; the helper's separate
        # window must NOT be alt-tabbed to while playing.
        print(f"In game: press {reshade_ini.overlay_key_name()}, then turn on "
              f"neural rendering in the "
              "DLSS 5 page (F6 toggles it) - it drives the 64-bit helper for "
              "you. Play BORDERLESS or true fullscreen at your display's own "
              "resolution: in a bordered window the game presents a few "
              "pixels short and the result never lands on screen. Do NOT "
              "alt-tab to the helper's window while playing. Turn the game's "
              "own MSAA/SSAA off.")
    else:
        # The route's own key, not ReShade's: OptiScaler opens on Insert.
        _dflt = (optiscaler.OVERLAY_KEY if sup.recommended == dlss.OPTI
                 else "Home")
        print(f"In game: press {reshade_ini.overlay_key_name(_dflt)}, then "
              f"enable neural rendering in the DLSS 5 panel. Turn the game's "
              f"own MSAA/SSAA off.")
    return 0


# ---------------------------------------------------------------- every game at once

def _say(text) -> None:
    """Progress of a command whose standard output is one JSON document. A
    windowed build started with only its output redirected has no stderr, and
    print() would put the line into the document instead."""
    if sys.stderr is not None:
        print(text, file=sys.stderr, flush=True)


def _hidden() -> set:
    v = prefs.get("hidden_games")
    return {x for x in v if isinstance(x, str)} if isinstance(v, list) else set()


def _library() -> list:
    """Every game the window would list, read from the disk now."""
    from core.ui.ctl_library import with_manual
    return games.same_exe_once(with_manual(games.scan_all(progress=_say)))


def _game_json(g, hidden: set) -> dict:
    return {"name": g.name, "folder": str(g.folder), "exe": str(g.exe) if g.exe else None,
            "source": g.source, "bitness": g.bitness, "api": g.api, "installed": g.installed,
            "hidden": str(g.folder) in hidden, "error": g.error}


def _scan_row(g, news: dict, procs: list) -> dict:
    from core import dlssupdate as du
    entries = du.scan(g, fresh=True)
    rows = []
    for e in entries:
        new = news.get(e.family)
        needs = du.missing_dependency(e, entries, new) if du.outdated(e, new) else []
        rows.append(dict(e.to_json(), update=new["version"] if du.outdated(e, new) and not needs else "",
                         needs=needs))
    return {"runtimes": rows, "anticheat": du.anticheat_name(g) if entries else "",
            "running": du.running(g, procs) if entries else "", "kept": du.held(g)}


def _update_row(g, news: dict, hidden: set) -> dict:
    """One game of --update-all: {"state", ...}. The checks that need no
    write come first, so a game that is left alone does not even get the
    lock file an update takes."""
    from core import dlssupdate as du
    entries = du.scan(g, fresh=True)
    if not entries:
        return {"state": "no runtimes"}
    if not any(du.outdated(e, news.get(e.family)) and not du.missing_dependency(e, entries, news.get(e.family))
               for e in entries):
        return {"state": "current"}
    if str(g.folder) in hidden:
        return {"state": "left alone", "reason": "hidden in the library"}
    if du.held(g):
        return {"state": "left alone", "reason": "marked to keep its own files"}
    ac, found = du.anticheat_info(g)
    if ac:
        return {"state": "left alone", "reason": f"{ac} ({found})" if found else ac}
    online, alone = du.online_info(g)
    if alone:
        return {"state": "left alone", "reason": f"played online ({online})"}
    name = du.running(g)
    if name:
        return {"state": "left alone", "reason": f"{name} is running"}
    rep = du.update(g)
    if rep.refused in (du.R_ANTICHEAT, du.R_RUNNING):      # changed since the look above
        return {"state": "left alone", "reason": rep.error}
    return _report_json(rep, "updated" if rep.done else "current")


def _restore_row(g) -> dict:
    from core import dlssupdate as du
    if not any(e.backup is not None or e.state == du.UPDATED for e in du.scan(g, fresh=True)) \
            and not du.load_record(g):
        return {"state": "unchanged"}
    rep = du.restore(g)
    if rep.refused == du.R_RUNNING:
        return {"state": "left alone", "reason": rep.error}
    return _report_json(rep, "restored" if rep.done else "unchanged")


def _no_exe_row(g) -> dict:
    """--restore-all where no program was found, as in the middle of a
    launcher's update: files that were replaced there are still in place."""
    from core import dlssupdate as du
    try:
        du.record_path(g).stat()
    except FileNotFoundError:
        return {}
    except OSError as e:
        return {"state": "left alone", "reason": f"the folder cannot be read ({e.strerror or e})"}
    return {"state": "failed", "error": f"{g.error or 'no executable found'}: the replaced files are still in place"}


def _report_json(rep, state: str) -> dict:
    return {"state": state if rep.ok else "failed", "done": rep.done, "skipped": rep.skipped,
            "notes": rep.notes, "error": rep.error}


def library_command(what: str) -> int:
    """--list-games, --scan-all, --update-all, --restore-all: one JSON
    document on stdout. 1 when anything failed, else 0."""
    import json
    from collections import Counter
    from core import dlssupdate as du, log, runtimecatalog, watch
    doc: dict = {"command": what, "version": update.VERSION}
    failed = False
    try:
        found, hidden = _library(), _hidden()
        news: dict = {}
        if what in ("scan-all", "update-all"):
            _say("Reading the publishers' build lists...")
            news = du.newest(refresh=True)
            doc["latest"] = news
            missing = runtimecatalog.unread()
            doc["publishers_unread"] = missing      # their newest build is the one this version knows
            if missing:
                _say(f"Not reached: {', '.join(missing)}. A newer build of theirs may exist.")
            if not news and what == "update-all":
                raise RuntimeError("The publishers' runtime build lists could not be read. "
                                   "Check the connection and try again.")
        # one look at the processes for a command that only reads; an update
        # looks again for each game
        procs = watch.procs() if what == "scan-all" else []
        rows = []
        for i, g in enumerate(found, 1):
            row = _game_json(g, hidden)
            if what != "list-games" and g.exe:
                _say(f"{i}/{len(found)}: {g.name}")
                try:
                    row.update(_scan_row(g, news, procs) if what == "scan-all"
                               else _update_row(g, news, hidden) if what == "update-all"
                               else _restore_row(g))
                except Exception as e:
                    log.exception(f"{what} in {g.name}", e)
                    row.update(state="failed", error=str(e) or type(e).__name__)
            elif what == "restore-all":
                row.update(_no_exe_row(g))
            failed = failed or row.get("state") == "failed"
            rows.append(row)
        doc["games"] = rows
        if what in ("update-all", "restore-all"):
            doc["summary"] = dict(Counter(r["state"] for r in rows if "state" in r))
    except Exception as e:
        log.exception(what, e)
        doc["error"] = str(e) or type(e).__name__
        failed = True
    doc["ok"] = not failed
    print(json.dumps(doc, indent=2))
    return 1 if failed else 0


def _bundled() -> dict:
    """The files this build has to carry beside its code, each present or not."""
    from core import i18n
    return {"translations": i18n.t_in("en", "nav.games") != "nav.games",
            "highlight_shader": installer.hp_source() is not None,
            "probe": installer.probe_source(True) is not None and installer.probe_source(False) is not None}


def _fps_cap(text: str) -> int:
    import argparse
    if not (0 < len(text) <= 4 and all(c in "0123456789" for c in text)) or int(text) > installer.FPS_CAP_MAX:
        raise argparse.ArgumentTypeError(f"takes frames per second, 1-{installer.FPS_CAP_MAX}, or 0 for no cap")
    return int(text)


def _own_file(text: str) -> tuple[str, str]:
    import argparse
    kind, _eq, path = text.partition("=")
    if kind not in installer.OWN_KINDS or not path:
        raise argparse.ArgumentTypeError(f"takes kind=path, the kind one of: {', '.join(installer.OWN_KINDS)}")
    return kind, path


LIBRARY = ("list_games", "scan_all", "update_all", "restore_all")


def main() -> int:
    import argparse
    import json
    import os
    from core import log

    if sys.argv[1:]:
        _console()
    # No abbreviations: "--rest" must not decide between two commands that write.
    parser = argparse.ArgumentParser(prog="DLSS5-AIO", allow_abbrev=False,
                                     description="Game DLL maintenance and DLSS neural-rendering installation.")
    parser.add_argument("target", nargs="?", type=Path, help="game executable or folder; omitted to open the application")
    parser.add_argument("--version", action="version", version=update.VERSION)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--check", action="store_true", help="inspect neural injection compatibility without installing")
    actions.add_argument("--remove", action="store_true", help="restore the files changed by a neural installation")
    actions.add_argument("--scan-dlls", action="store_true", help="read installed runtime versions and publisher catalog")
    actions.add_argument("--update-dlls", action="store_true", help="update compatible existing runtime DLLs, keeping originals")
    parser.add_argument("--build", default="", metavar="VERSION",
                        help="with --update-dlls: this NVIDIA build of the DLSS files instead of the newest; "
                             "an older one keeps the game out of --update-all")
    actions.add_argument("--restore-dlls", action="store_true", help="restore originals from runtime DLL maintenance")
    actions.add_argument("--list-games", action="store_true", help="every game found on this PC, as JSON; takes no game")
    actions.add_argument("--scan-all", action="store_true", help="the runtime versions of every game found, as JSON; writes nothing")
    actions.add_argument("--update-all", action="store_true",
                         help="update the runtime DLLs of every game found, except games with an anti-cheat, running, "
                              "hidden, only played online or kept as they are; prints JSON")
    actions.add_argument("--restore-all", action="store_true",
                         help="put every game's own DLSS, FSR and XeSS files back, except in a running game; "
                              "neural installations stay; prints JSON")
    actions.add_argument("--self-test", action="store_true", help="check critical packaged modules without changing games")
    parser.add_argument("--route", choices=dlss.ALL_ROUTES, default="", help="installation route; omitted for the recommended one")
    dxvk = parser.add_mutually_exclusive_group()
    dxvk.add_argument("--dxvk", dest="dxvk", action="store_true", default=None, help="run a D3D11 game on Vulkan through DXVK")
    dxvk.add_argument("--no-dxvk", dest="dxvk", action="store_false")
    parser.add_argument("--remix-swap", action="store_true", help="route remix: replace a Remix runtime that has no neural pass")
    parser.add_argument("--vr", action="store_true", help="register ReShade's OpenXR layer as well")
    parser.add_argument("--vr-headset", action=argparse.BooleanOptionalAction, default=None,
                        help="with --vr: ReShade as its OpenXR layer only, no proxy DLL")
    parser.add_argument("--no-gpu-pref", action="store_true", help="leave Windows' graphics preference alone")
    parser.add_argument("--opti-build", choices=tuple(k for k in optiscaler.BUILDS if k), default="", help="route optiscaler: another fork")
    parser.add_argument("--feed-helper", action="store_true", help="route feeder, 64-bit: run DLSS in the helper process")
    parser.add_argument("--fps-cap", type=_fps_cap, default=None, metavar="FPS", help="route optiscaler: frame cap, 0 for none")
    parser.add_argument("--highlight-protect", action=argparse.BooleanOptionalAction, default=None,
                        help="routes feeder and bridge: keep bright areas from being flattened")
    parser.add_argument("--own-fg", default="", help="frame-generation DLL path or previously stored component name")
    parser.add_argument("--own", type=_own_file, action="append", default=[], metavar="KIND=PATH",
                        help=f"use your own file for a component ({', '.join(installer.OWN_KINDS)}); repeatable")
    parser.add_argument("--test-without-dlss", action="store_true", help="install the loader with the neural pass switched off")
    parser.add_argument("--allow-anticheat", action="store_true",
                        help="install into a game that has an anti-cheat, or that could not be checked for one")
    parser.add_argument("--debug", action="store_true", help="enable diagnostic details in the local log")
    args = parser.parse_args()
    if args.debug:
        os.environ["DLSS5_AIO_DEBUG"] = "1"
    own_files = dict(args.own)
    if len(own_files) != len(args.own):
        parser.error("--own was given twice for the same component")
    route_options = (args.route or args.opti_build or args.own_fg or args.remix_swap or args.vr or args.no_gpu_pref
                     or args.dxvk is not None or args.vr_headset is not None or args.feed_helper or args.own
                     or args.fps_cap is not None or args.highlight_protect is not None or args.test_without_dlss
                     or args.allow_anticheat)
    if args.build and not args.update_dlls:
        parser.error("--build is only accepted with --update-dlls")
    if args.self_test:
        from core import dlssupdate, gamelock, net, sources
        from core.ui import app
        assert update.REPO == "SenjuWoo/dlss5-aio"
        assert net.CACHE.parent.name == "dlss5-aio"
        assert "video" not in {item[0] for item in app.Shell.RAIL_ITEMS}
        assert callable(installer.install) and callable(dlssupdate.update)
        assert callable(gamelock.exclusive) and callable(sources.nvidia_dlss)
        # A release without its CA bundle fails its first download on a fresh Windows.
        bundle = bool(net.ca_bundle())
        assert bundle or not getattr(sys, "frozen", False), "the build has no CA bundle"
        net.ssl_context()
        carried = _bundled()
        # the probe is compiled beside the build; a build made without it says so here
        missing = [name for name, there in carried.items() if not there and name != "probe"]
        assert not missing or not getattr(sys, "frozen", False), f"the build is missing: {', '.join(missing)}"
        import platform
        import ssl
        print(json.dumps({"status": "ok", "version": update.VERSION, "python": platform.python_version(),
                          "openssl": ssl.OPENSSL_VERSION, "ca_bundle": bundle, "bundled": carried,
                          "profile": "dlss5-aio", "families": list(dlssupdate.FILE_OF)}))
        return 0
    command = next((name for name in LIBRARY if getattr(args, name)), "")
    if command:
        command = command.replace("_", "-")
        if args.target is not None or route_options:
            parser.error(f"--{command} works on every game; it takes no game and no installation options")
        log.start(update.VERSION)
        return library_command(command)
    selected_action = args.check or args.remove or args.scan_dlls or args.update_dlls or args.restore_dlls
    if args.target is None:
        if selected_action or route_options:
            parser.error("a game executable or folder is required for this operation")
        from core.ui import app
        return app.run()
    if args.scan_dlls or args.update_dlls or args.restore_dlls:
        if route_options:
            parser.error("injection options cannot be combined with DLL maintenance")
        from core import dlssupdate as du
        g = games.manual(args.target)
        if not g.exe:
            print(f"error: no executable found in {args.target}", file=sys.stderr)
            return 1
        if args.build and args.build not in du.builds():
            parser.error(f"--build takes one of: {', '.join(du.builds())}")
        log.start(update.VERSION)
        try:
            if args.scan_dlls:
                rows = [entry.to_json() for entry in du.scan(g, fresh=True)]
                latest = du.newest(refresh=True)
                print(json.dumps({"game": g.name, "bitness": g.bitness, "runtimes": rows,
                                  "latest": latest}, indent=2))
                return 0
            report = (du.restore(g) if args.restore_dlls else
                      du.update(g, ("dlss", "dlssg", "dlssd"), args.build) if args.build else du.update(g))
            print(json.dumps({"ok": report.ok, "done": report.done, "skipped": report.skipped,
                              "notes": report.notes, "error": report.error, "refused": report.refused}, indent=2))
            return 0 if report.ok else 1
        except Exception as e:
            log.exception("DLL maintenance", e)
            print(f"error: {e}", file=sys.stderr)
            return 1
    own_fg = args.own_fg
    if own_fg and (args.check or args.remove):
        parser.error("--own-fg is only accepted for an installation")
    if own_fg:
        from core import ownfg
        picked = own_fg.lower() if own_fg.lower() in ownfg.RECIPES else own_fg
        try:
            if picked in ownfg.RECIPES:
                if not ownfg.stored(picked):
                    raise ownfg.OwnFgError("the component is not stored yet; supply its DLL path")
                own_fg = picked
            else:
                own_fg, files = ownfg.identify([Path(picked)])
                ownfg.store(own_fg, files)
        except (ownfg.OwnFgError, OSError) as e:
            parser.error(f"--own-fg: {e}")
    log.start(update.VERSION)
    try:
        code = cli(args.target, remove=args.remove, check=args.check, route=args.route,
                   dxvk=args.dxvk, remix_swap=args.remix_swap, vr=args.vr,
                   opti_build=args.opti_build, gpu_pref=not args.no_gpu_pref, own_fg=own_fg,
                   feed_helper=args.feed_helper, vr_headset=args.vr_headset, fps_cap=args.fps_cap,
                   highlight_protect=args.highlight_protect, own_files=own_files,
                   nr_off=args.test_without_dlss, allow_anticheat=args.allow_anticheat)
    except Exception as e:
        # anything the installer did not put into a sentence of its own
        log.exception("command line", e)
        print(f"error: {str(e) or type(e).__name__}", file=sys.stderr)
        return 1
    if args.remove:
        installer.forget_lost_layers(print)
        # As administrator with no Vulkan install left, this also takes off
        # the all-users layer an earlier uninstall had no right to - the
        # clean-up the window does at start.
        from core import vulkan
        if vulkan.cleanup_machine(prefs.vulkan_games_or_none()):
            print("removed: our ReShade Vulkan layer from the all-users list (no Vulkan install left)")
    return code


if __name__ == "__main__":
    sys.exit(main())
