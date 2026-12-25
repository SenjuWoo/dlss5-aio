"""Sentences kept in English and drawn in the window's language.

The log, the report and the rules that read a result's title need its English;
the page needs it in the language of the window. `Said` is the English text of
a language key that remembers the key. The core modules write plain English:
their sentences are found by the English text of the keys in CORE. drawn()
turns either into what the window shows, and leaves anything else as it is.
"""
from __future__ import annotations

import re
from functools import lru_cache

from . import i18n

# Sentences of core modules that a game's page shows: autopilot, benchmark,
# dlss, games, gpu, installer, ownfg, profiles and verdicts write them, the
# language files hold their wording.
CORE = ("core.crash_offer", "core.crash_off_too", "core.alt_proxy", "core.updated_one", "core.updated",
        "core.rollback", "core.rollback_newest", "core.no_worked", "core.layer_left", "core.second_gpu",
        "core.builtin_nr", "core.builtin_nr_card", "core.xbox_exe", "core.no_exe", "core.choose_arch",
        "core.no_arch", "core.dx8_64", "core.desktop_app", "core.opengl", "core.needs_upscaler", "core.needs_dlss",
        "core.drv_old", "core.drv_pinned", "core.drv_own_addon", "core.drv_standalone", "core.drv_faults",
        "core.smooth_off", "core.smooth_off_all", "core.up_cadence", "core.opti_fg_off", "core.amd_opti",
        "core.uplift_enable", "core.sa_all_off", "core.fov_dlss_on", "core.remix_toggle",
        "core.mix_native", "core.mix_upstream", "core.mix_opti_reshade", "core.mix_opti_fg", "core.mix_bridge",
        "core.mix_feeder", "core.mix_renodx", "core.mix_amd", "core.mix_uplift", "core.mix_standalone",
        "core.mix_foveated", "core.mix_remix",
        "core.quirk_eac", "core.quirk_bg3",
        "core.auto_loaded", "core.auto_drawn", "core.auto_nothing", "core.auto_in_place", "core.auto_empty",
        "core.auto_stopped", "core.auto_unfinished", "core.auto_unseen", "core.auto_none_ran", "core.auto_report",
        "core.auto_still_running", "core.auto_elsewhere", "core.auto_no_frames", "core.auto_no_feed", "core.auto_left",
        "core.start_running", "core.start_launcher", "core.start_refused", "core.start_no_exe",
        "core.steam_running", "core.steam_running_own", "core.steam_by_hand", "core.steam_no_args",
        "core.steam_now", "core.steam_added",
        "core.steam_no_app", "core.steam_unreadable", "core.steam_no_config", "core.steam_no_write",
        "core.steam_no_exe", "core.why_not_loaded", "core.why_refused_hook", "core.why_no_feed",
        "core.why_addon_crashed", "core.why_model_refused", "core.bench_lost", "core.bench_stale", "core.bench_old",
        "core.bench_other", "core.bench_bad", "core.bench_no_write", "core.bench_failed", "core.own_not_route",
        "core.own_missing", "core.own_no_archive", "core.own_holds_no", "core.own_wrong_card", "core.own_no_binary",
        "core.own_bits", "core.own_no_reshade", "core.own_layer", "core.fg_ini_alone", "core.fg_not_64",
        "core.fg_proxy", "core.fg_unknown", "core.fg_not_beside", "core.profile_builtin", "core.profile_conflict",
        "core.profile_unread", "core.profile_none", "core.profile_route", "core.profile_json")


class Said(str):
    """The English of a language key, with the key and its fields kept."""

    def __new__(cls, key, /, **fmt):
        self = super().__new__(cls, i18n.t_in(i18n.DEFAULT, key, **fmt))
        self.key, self.fmt = key, fmt
        return self

    def __getnewargs_ex__(self):            # a copy is made from the key, not from the text
        return (self.key,), self.fmt


class Short(str):
    """A core sentence cut to one line. `whole` is what it was cut from: a
    translation is found by the whole sentence."""

    def __new__(cls, text, whole):
        self = super().__new__(cls, text)
        self.whole = whole
        return self

    def __getnewargs__(self):
        return str(self), self.whole


@lru_cache(maxsize=None)
def _patterns(keys: tuple) -> tuple:
    """((key, the English text as a pattern), ...), the longest first: a short
    sentence can be the beginning of a longer one."""
    out = []
    for key in keys:
        text = i18n.t_in(i18n.DEFAULT, key)
        rx, seen = "", set()
        for i, part in enumerate(re.split(r"\{(\w+)\}", text)):
            if not i % 2:
                rx += re.sub(r"(\\ )+", r"\\s+", re.escape(part))
            elif part in seen:
                rx += f"(?P={part})"
            else:                       # a field stays inside its sentence
                seen.add(part)
                rx += f"(?P<{part}>(?:(?!\\. )[^\\n])+?)"
        out.append((key, len(text), rx))
    return tuple((key, rx) for key, _n, rx in sorted(out, key=lambda x: -x[1]))


@lru_cache(maxsize=None)
def _inside(rx: str):
    """The pattern as a sentence of a longer text."""
    return re.compile(r"(?:^|(?<=[.:;(] )|(?<=- ))" + rx + r"(?!\w)")


@lru_cache(maxsize=None)
def _alone(rx: str):
    return re.compile(rx)


def word(text: str, keys: tuple) -> str:
    """A short text - a dropdown's value - in the window's language: the key
    among `keys` whose English it is. A name that is none of them stays."""
    if i18n.current() != i18n.DEFAULT:
        for key, rx in _patterns(keys):
            m = _alone(rx).fullmatch(text)
            if m:
                return i18n.t(key, **m.groupdict())
    return text


def drawn(text) -> str:
    """A text as the window shows it."""
    if isinstance(text, Said):
        return i18n.t_in(i18n.current(), text.key,
                         **{k: drawn(v) if isinstance(v, str) else v for k, v in text.fmt.items()})
    if text is None:
        return ""
    if i18n.current() == i18n.DEFAULT:
        return str(text)
    if isinstance(text, Short):
        whole = drawn(text.whole)
        return whole if whole != text.whole else str(text)
    out = str(text)
    for key, rx in _patterns(CORE):
        out = _inside(rx).sub(lambda m, key=key: i18n.t(key, **m.groupdict()), out)
    return out
