"""Shapes several pages share: a section heading, a list row with a status
swatch, a line of tabs."""
from __future__ import annotations

import time

from ..i18n import t, tn
from . import theme as T


def heading(k, x, y, w, text, tags=("page",), note="", link=None, first=False) -> int:
    """A section title with an optional note after it and a link at the right
    end. Returns the y its content starts at."""
    c = k.c
    f = T.mono(13, True)
    if not first:
        c.create_line(x, y, x + w, y, fill=T.LINE, tags=tags)
        y += T.px(28)
    c.create_text(x, y, text=text, font=f, fill=T.TEXT, anchor="w", tags=tags)
    right = x + w
    if link:
        label, cmd, glyph = link[:3]
        k.link(right, y, label, cmd, glyph=glyph, colour=T.MUTED, anchor="e", tags=tags,
               tip=link[3] if len(link) > 3 else "")
        right -= T.width(label, T.mono(9)) + T.px(44)
    if note:
        nx = x + T.width(text, f) + T.px(16)
        room = right - nx
        if room > T.px(80):
            c.create_text(nx, y + T.px(1), text=T.fit(note, T.mono(9), room), font=T.mono(9), fill=T.MUTED,
                          anchor="w", tags=tags)
    return y + T.px(30)


def tabs(k, x, y, w, items, current, on_pick, tags=("page",)) -> int:
    """A line of tabs on a ruler. items: [(key, words, count or 0)]."""
    c = k.c
    k.ruler(x, x + w, y + T.px(20), tags=tags)
    for key, words, count in items:
        on = key == current
        f = T.mono(11, on)
        tag = k.uid("tab")
        k.registry[tag] = ("tab", words)
        wide = T.width(words, f)
        n = str(count) if count else ""
        nw = T.px(8) + T.width(n, T.mono(10, True)) if n else 0
        c.create_rectangle(x - T.px(6), y - T.px(16), x + wide + nw + T.px(8), y + T.px(18), fill="", outline="",
                           tags=tags + (tag,))
        word = c.create_text(x, y, text=words, font=f, fill=T.TEXT if on else T.MUTED, anchor="w",
                             tags=tags + (tag,))
        if n:
            c.create_text(x + wide + T.px(8), y, text=n, font=T.mono(10, True), fill=T.AMBER, anchor="w",
                          tags=tags + (tag,))
        if on:
            c.create_rectangle(x - T.px(2), y + T.px(17), x + wide + nw + T.px(2), y + T.px(22), fill=T.AMBER,
                               outline="", tags=tags)
        else:
            k.hover(tag, lambda i=word: c.itemconfigure(i, fill=T.TEXT),
                    lambda i=word: c.itemconfigure(i, fill=T.MUTED))
        k.on_click(tag, lambda key=key: on_pick(key))
        x += wide + nw + T.px(30)
    return y + T.px(44)


def when(at) -> str:
    """How long ago, then the date."""
    try:
        at = float(at)
    except (TypeError, ValueError):
        return ""
    s = max(0, time.time() - at)
    if s < 90:
        return t("dlss.just_now")
    if s < 5400:
        return tn("dlss.min_ago", int(s // 60))
    if s < 36 * 3600:
        return tn("dlss.hours_ago", int(s // 3600))
    if s < 14 * 86400:
        return tn("dlss.days_ago", int(s // 86400))
    return time.strftime("%Y-%m-%d", time.localtime(at))


def history(k, x, y, w, rows, tags=("page",), with_game=True) -> int:
    """Lines of the change log: when, which game, what."""
    c = k.c
    f = T.mono(9)
    a = T.px(130)
    b = T.px(240) if with_game else 0
    for r in rows:
        c.create_text(x, y, text=T.fit(when(r.get("at")), f, a - T.px(12)), font=f, fill=T.MUTED, anchor="w",
                      tags=tags)
        if with_game:
            c.create_text(x + a, y, text=T.fit(str(r.get("game") or "\u2013"), f, b - T.px(14)), font=f,
                          fill=T.TEXT, anchor="w", tags=tags)
        c.create_text(x + a + b, y, text=T.fit(str(r["text"]), f, w - a - b), font=f, fill=T.MUTED, anchor="w",
                      tags=tags)
        y += T.px(26)
    return y
