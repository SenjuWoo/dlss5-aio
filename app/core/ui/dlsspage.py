"""The DLSS files page: which DLSS, FSR and XeSS files each game ships, how far
behind their publishers' newest they are, and one button to move them forward
or back.

One row per game that ships any. A row that is behind carries a primary
button; an anti-cheat game is
dimmed and names its anti-cheat; a running game says so instead of offering
a swap that Windows would refuse. The page opens on the last scan and scans
again on its own when that is old or the library has new games.
"""
from __future__ import annotations

import re
import time

from .. import dlssupdate as du
from ..i18n import t, tn
from . import theme as T
from .shell import Page

SHORT = du.LABEL


def newest_words(news: dict) -> list[str]:
    """The newest build of each publisher, in words a player knows: "DLSS
    310.9.16", not a row of bare numbers."""
    out = []
    for word, families in (("DLSS", ("dlss", "dlssd", "dlssg")), ("FSR", ("fsr4", "fsr31_dx12")), ("XeSS", ("xess",))):
        ver = next((str(news[f].get("version") or "") for f in families if isinstance(news.get(f), dict)), "")
        if ver:
            out.append(f"{word} {'.'.join(ver.split('.')[:3])}")
    return out


def _ago(at: float) -> str:
    s = max(0, time.time() - float(at or 0))
    if s < 90:
        return t("dlss.just_now")
    if s < 5400:
        return tn("dlss.min_ago", int(s // 60))
    if s < 36 * 3600:
        return tn("dlss.hours_ago", int(s // 3600))
    return tn("dlss.days_ago", int(s // 86400))


class DlssPage(Page):
    name = "dlss"
    rail = 1

    def __init__(self, shell, app):
        super().__init__(shell)
        self.app = app
        self.width = 0
        self._progress_item = None
        self._job_btn = None
        self._cover_wait = None
        self.list: list[dict] = []          # every row: what it says, where, is it drawn
        self._places: dict[str, str] = {}   # game folder -> the tag its row always has

    def shown(self) -> None:
        if self.app.dlss_due():
            self.app.dlss_scan()
        else:
            # a game closed since the scan must not stay "running"
            self.app.dlss_recheck_running()

    def refresh(self) -> int:
        self.shell.redraw()
        return self.shell.page_h

    # ------------------------------------------------------------ header
    def draw(self, width: int) -> int:
        a, c, k = self.app, self.c, self.kit
        self.width = width
        pad = T.px(44)
        tags = ("page",)
        data = a.dlss_state()
        rows = a.dlss_rows()
        todo = a.dlss_todo(rows)
        self.list = []
        busy = bool(a.dlss_job or a.dlss_scanning)
        title = t("title.dlss")
        c.create_text(pad, T.px(56), text=title, font=T.display(34), fill=T.TEXT, anchor="w", tags=tags)
        right = width - pad
        room = width - 2 * pad
        if todo:
            label = f"{t('btn.update_all')} ({len(todo)})"
            bw = k.button_width(label, "download")
            k.button(right - bw, T.px(36), bw, label, a.dlss_update_all, glyph="download", kind="primary",
                     h=T.px(44), tags=tags, enabled=not busy and not a.busy)
            right -= bw + T.px(24)
        if a.have_library() and data.get("at"):
            tag, wid = k.link(right, T.px(58), t("dlss.check_again"), lambda: None if busy else a.dlss_scan(fresh=True),
                              glyph="refresh", anchor="e", tags=tags, colour=T.DIM if busy else T.MUTED,
                              tip=t("dlss.tip_wait") if busy else t("dlss.tip_again"))
            if right - wid < pad + T.width(title, T.display(34)) + T.px(24):
                # no room beside the title: at the end of the line under it
                c.move(tag, width - pad - right, T.px(96 - 58))
                room -= wid + T.px(24)
        # what this does, and the one caution, in a line
        say = T.wrap(t("dlss.say"), T.mono(10), room, 3)
        warn = t("dlss.warn")
        f = T.mono(10)
        y = T.px(96) + self.under_title(t("dlss.say"), pad, T.px(96), room)
        sw = T.width(say[-1], f) + T.width("  ", f)
        if sw + T.width(warn, f) > room:
            sw, y = 0, y + T.px(22)
        c.create_text(pad + sw, y, text=warn, font=f, fill=T.AMBER, anchor="w", tags=tags)
        y = self._band(pad, y + T.px(42), width, data)
        if not a.have_library():
            return self._empty(pad, y, t("dlss.no_games"), t("dlss.no_games_text"),
                               (t("dlss.go_games"), self.shell.home, "game"))
        if not rows:
            if a.dlss_scanning:
                return self._empty(pad, y, t("dlss.reading"), "", None)
            if not data.get("at"):
                return self._empty(pad, y, t("dlss.not_checked"), t("dlss.not_checked_text"),
                                   (t("dlss.check_mine"), lambda: a.dlss_scan(), "search"))
            # 32-bit games are skipped, not read: they are not "checked"
            n = len(data.get("seen") or []) - int(data.get("x86") or 0)
            if n <= 0:
                return self._empty(pad, y, t("dlss.no_64"), "", None)
            return self._empty(pad, y, tn("dlss.none_ship", n), "", None)
        news = a.dlss_newest()
        behind = [r for r in rows if r["behind"]]
        if not news:
            head, col = t("dlss.no_newest"), T.DIM
        elif behind:
            n = len(behind)
            head, col = tn("dlss.behind", n), T.AMBER
            if len(todo) != n:
                held = n - len(todo)
                head += "  \u00b7  " + ((t("dlss.now", n=len(todo)) + ", ") if todo else "") + tn("dlss.look", held)
        else:
            unknown = any(e.family not in news for r in rows for e in r["entries"])
            head, col = (t("dlss.partly"), T.AMBER) if unknown else (t("dlss.all_current"), T.OK)
        c.create_text(pad, y, text=head, font=T.mono(10, True), fill=col, anchor="w", tags=tags)
        y += T.px(30)
        for r in rows:
            m = self._measure(r)
            place = self._places.setdefault(str(r["g"].folder), f"place_dlss{len(self._places)}")
            self.list.append({"r": r, "m": m, "y": y, "tag": place, "drawn": False})
            y += m["h"] + T.px(10)
        return y + T.px(60)                 # the rows themselves: scrolled(), which every draw ends with

    def scrolled(self) -> None:
        """Put the rows within a view's height of the window on the canvas and
        take off those far from it: 400 games were 7,600 items and 3 seconds."""
        c = self.c
        if not self.list:
            return
        view, top = max(1, c.winfo_height()), max(0.0, c.canvasy(0))
        waiting = drew = gone = False
        for i, row in enumerate(self.list):
            y, h = row["y"], row["m"]["h"]
            if row["drawn"]:
                if y + h < top - view * 2 or y > top + view * 3:
                    c.delete(row["tag"])
                    row["drawn"], gone = False, True
            elif i < 2 or y + h > top - view * 0.5 and y < top + view * 1.5:
                row["drawn"] = drew = True
                waiting = self._row(row["r"], row["m"], T.px(44), y, self.width, ("page", row["tag"])) or waiting
        if drew and self.kit.layers:
            self.shell._raise_layers()
        if gone:
            self.kit.prune()
        if waiting and self._cover_wait is None:
            self._cover_wait = c.after(500, self._covers_landed)

    def _band(self, pad, y, width, data) -> int:
        """The scan progress while it runs, else what the numbers rest on."""
        a, c = self.app, self.c
        tags = ("page",)
        if a.dlss_scanning:
            self._progress_item = c.create_text(pad, y, text=self._progress_text(), font=T.mono(9),
                                                fill=T.AMBER, anchor="w", tags=tags)
            c.create_rectangle(pad, y + T.px(14), width - pad, y + T.px(16), fill=T.SURF, outline="", tags=tags)
            self._bar = c.create_rectangle(pad, y + T.px(14), pad + T.px(120), y + T.px(16), fill=T.AMBER,
                                           outline="", tags=tags)
            self._sweep()
            return y + T.px(46)
        self._progress_item = None
        if not data.get("at"):
            return y + T.px(10)
        bits = []
        news = a.dlss_newest()
        vers = newest_words(news)
        if vers:
            bits.append(t("dlss.builds", list=", ".join(vers)))
        n = len(data.get("seen") or [])
        bits.append(tn("dlss.checked", n, ago=_ago(data.get("at"))))
        if data.get("x86"):
            bits.append(tn("dlss.skipped_32", data["x86"]))
        if data.get("offline"):
            bits.append(t("dlss.offline"))
        elif data.get("unread"):
            bits.append(t("dlss.unread", who=", ".join(str(x) for x in data["unread"])))
        self.kit.line(pad, y, "  \u00b7  ".join(bits), width - 2 * pad, T.DIM, tags=tags)
        return y + T.px(40)

    def _progress_text(self) -> str:
        i, n, name = self.app.dlss_seen
        return t("dlss.reading_n", i=min(i + 1, n), n=n) + (f"  \u00b7  {name}" if name else "")

    def progress(self) -> None:
        try:
            if self._progress_item is not None:
                self.c.itemconfigure(self._progress_item, text=T.fit(self._progress_text(), T.mono(9),
                                                                      self.width - T.px(88)))
        except Exception:
            pass

    def _sweep(self):
        pad = T.px(44)
        c = self.c

        def loop(kk):
            try:
                span = self.width - 2 * pad - T.px(120)
                x = pad + span * kk
                y1 = c.coords(self._bar)[1]
                c.coords(self._bar, x, y1, x + T.px(120), y1 + T.px(2))
            except Exception:
                pass

        def again():
            if self.app.dlss_scanning and self.shell.page is self:
                self.shell.motion.run("dlss_sweep", 1400, loop, again)
        self.shell.motion.run("dlss_sweep", 1400, loop, again)

    def _empty(self, pad, y, title, line, action) -> int:
        c, k = self.c, self.kit
        tags = ("page",)
        c.create_text(pad, y + T.px(10), text=title, font=T.mono(14, True), fill=T.TEXT, anchor="w", tags=tags)
        if line:
            c.create_text(pad, y + T.px(44), text=line, font=T.mono(10), fill=T.MUTED, anchor="w", tags=tags)
        if action:
            label, cmd, glyph = action
            bw = k.button_width(label, glyph)
            k.button(pad, y + T.px(78), bw, label, cmd, glyph=glyph, kind="primary", tags=tags)
            return y + T.px(180)
        return y + T.px(120)

    # ------------------------------------------------------------ a row
    def _measure(self, r) -> dict:
        """What a row says and how high that makes it."""
        entries = r["entries"]
        # One line per build: RE Engine keeps a second copy of each runtime
        # under _storage_, and six lines for three runtimes read as six.
        lines: dict[tuple, list] = {}
        for e in entries:
            lines.setdefault((e.family, e.version, e.state, e.original, e.origin), [e, 0])[1] += 1
        holds = bool((r["behind"] and not r["anticheat"]) or r["held"])
        # files of ours in a game with an anti-cheat: putting its own back is
        # the first thing to offer there, never a newer build
        ours = bool(r["anticheat"]) and any(e.state == du.UPDATED for e in entries)
        links = holds + bool(r["restorable"] and not ours)
        h = max(T.px(96), T.px(52) + len(lines) * T.px(24) + T.px(10), T.px(74) + links * T.px(24))
        result = self.app.dlss_results.get(str(r["g"].folder))
        if result:
            h += T.px(24) if result[0] else T.px(44)
        return {"lines": lines, "holds": holds, "ours": ours, "result": result, "h": h}

    def _row(self, r, m, pad, top, width, tags) -> bool:
        """Draw it; is its cover still being read?"""
        a, c, k = self.app, self.c, self.kit
        g = r["g"]
        folder = str(g.folder)
        entries = r["entries"]
        news = r["news"]
        dim = bool(r["anticheat"] or r["held"])
        lines, holds, ours, result, h = m["lines"], m["holds"], m["ours"], m["result"], m["h"]
        job = a.dlss_job == folder
        free = not (a.dlss_job or a.dlss_scanning or a.busy)
        # the record sits on a plate; the update button is what marks it as behind
        c.create_polygon(T.tag_points(pad, top, width - pad, top + h - T.px(6), T.px(12)), fill=T.SURF,
                         outline=T.LINE, tags=tags)
        # a small cover, when one is already cached (it is read on a worker)
        tw, th = T.px(48), T.px(72)
        tx = pad + T.px(16)
        waiting = False
        cov = a.cover(g, tw, th)
        if cov is None:
            waiting = True
        if cov and cov.get("levels"):
            img = a.cover_shade(cov, "dim" if dim else "")
            if cov.get("kind") == "icon":
                c.create_rectangle(tx, top + T.px(12), tx + tw, top + T.px(12) + th, fill=T.SURF2, outline=T.LINE,
                                   tags=tags)
                c.create_image(tx + tw / 2, top + T.px(12) + th / 2, image=img, tags=tags)
            else:
                c.create_image(tx, top + T.px(12), image=img, anchor="nw", tags=tags)
        else:
            c.create_rectangle(tx, top + T.px(12), tx + tw, top + T.px(12) + th, fill=T.SURF2, outline=T.LINE, tags=tags)
            letters = "".join(w[0] for w in re.split(r"[^A-Za-z0-9]+", a.shown_name(g)) if w)[:2].upper() or "?"
            c.create_text(tx + tw / 2, top + T.px(12) + th / 2, text=letters, font=T.display(20),
                          fill=T.DIM, tags=tags)
        x = tx + tw + T.px(22)
        bw = T.px(170)
        room = width - pad - bw - T.px(24) - x
        # the name opens the game's own page
        shown = a.shown_name(g)
        name = T.fit(shown, T.mono(11, True), room)
        ntag = k.uid("dlssname")
        colour = T.DIM if dim else T.TEXT
        nid = c.create_text(x, top + T.px(26), text=name, font=T.mono(11, True), fill=colour, anchor="w",
                            tags=tags + (ntag,))
        k.hover(ntag, lambda: c.itemconfigure(nid, fill=T.AMBER), lambda: c.itemconfigure(nid, fill=colour))
        k.on_click(ntag, lambda: a.open_game(g))
        mx = x + T.width(name, T.mono(11, True)) + T.px(18)
        tag_room = max(0, x + room - mx)
        if r["anticheat"] and tag_room > T.px(30):
            c.create_text(mx, top + T.px(27), text=T.fit(r["anticheat"].lower(), T.mono(8), tag_room),
                          font=T.mono(8), fill=T.AMBER, anchor="w", tags=tags)
        elif r["held"] and tag_room > T.px(30):
            c.create_text(mx, top + T.px(27), text=T.fit(t("dlss.kept_by_you"), T.mono(8), tag_room),
                          font=T.mono(8), fill=T.AMBER, anchor="w", tags=tags)
        elif r["running"] and tag_room > T.px(30):
            c.create_text(mx, top + T.px(27), text=T.fit(t("dlss.running", exe=r["running"]), T.mono(8), tag_room),
                          font=T.mono(8), fill=T.WARN, anchor="w", tags=tags)
        elif r["online"] and tag_room > T.px(30):
            kind = f" ({r['online']})" if r["online"] != "online" else ""
            c.create_text(mx, top + T.px(27), text=T.fit(t("dlss.online") + kind, T.mono(8), tag_room),
                          font=T.mono(8), fill=T.MUTED, anchor="w", tags=tags)
        ly = top + T.px(54)
        for e, copies in lines.values():
            # an anti-cheat game is dimmed as a whole, but a file this tool already
            # replaced is a change like any other and reads as one
            self._entry_line(e, news.get(e.family) or {}, x, ly, room, dim and e.state != du.UPDATED, copies,
                             blocked=any(e is b for b in r.get("blocked", ())), tags=tags)
            ly += T.px(24)
        if result:
            ok, text = result
            if ok:
                c.create_text(x, ly + T.px(2), text=T.fit(text, T.mono(9), room), font=T.mono(9),
                              fill=T.OK, anchor="w", tags=tags)
            else:
                # the reason and what to do: two lines, the rest is in the log
                first, second = "", ""
                for wd in str(text).split():
                    if not second and T.width((first + " " + wd).strip(), T.mono(9)) <= room:
                        first = (first + " " + wd).strip()
                    else:
                        second = (second + " " + wd).strip()
                c.create_text(x, ly + T.px(2), text=first, font=T.mono(9), fill=T.WARN, anchor="w", tags=tags)
                if second:
                    c.create_text(x, ly + T.px(22), text=T.fit(second, T.mono(9), room), font=T.mono(9),
                                  fill=T.WARN, anchor="w", tags=tags)
        # the action column
        bx = width - pad - bw
        by = top + T.px(12)
        if job:
            pct = a.dlss_pct
            b = k.button(bx, by, bw, t("busy.working") if pct < 0 else f"{pct}%", None, glyph="refresh", kind="primary",
                         h=T.px(38), tags=tags, size=10)
            if pct >= 0:
                b.set(progress=pct / 100)
            self._job_btn = b
        elif ours:
            k.button(bx, by, bw, t("btn.restore"), lambda: a.dlss_restore(g), glyph="back", kind="primary",
                     h=T.px(38), tags=tags, size=10, enabled=free, tip=t("dlss.tip_restore_ac"))
        elif r["behind"]:
            k.button(bx, by, bw, t("btn.update"), lambda: a.dlss_update(g), glyph="warn" if dim else "download",
                     kind="secondary" if dim or r["running"] else "primary", h=T.px(38), tags=tags, size=10,
                     enabled=free,
                     tip=t("dlss.tip_asks", why=r["anticheat"] or t("dlss.kept_by_you")) if dim
                     else (t("dlss.tip_close") if r["running"] else ""))
        elif news and all(e.family in news for e in entries) and any(e.state != du.INSTALL for e in entries) \
                and all(e.version for e in entries if e.state != du.INSTALL):
            k.glyph(bx + T.px(4), by + T.px(19), "check", T.OK, 11, anchor="w", tags=tags)
            c.create_text(bx + T.px(28), by + T.px(19), text=t("page.dlss_newest"), font=T.mono(9), fill=T.OK, anchor="w",
                          tags=tags)
        elif entries and all(e.state == du.INSTALL for e in entries):
            # every runtime here is the DLSS 5 install's swap: its build is
            # chosen in the game's settings, not on this page
            k.link(bx + T.px(4), by + T.px(19), t("dlss.game_settings"), lambda: a.open_game(g), glyph="gear",
                   colour=T.MUTED, tags=tags, tip=t("dlss.tip_install"))
        ly2 = by + T.px(54)
        if holds and not job:
            # "update all" takes every game that is behind unless it is marked
            # here (#856). An anti-cheat game is left out already.
            k.link(bx + T.px(4), ly2,
                   t("dlss.allow") if r["held"] else t("dlss.keep_own"),
                   lambda: a.dlss_toggle_hold(g) if free else None,
                   glyph="check" if r["held"] else "hide", colour=T.MUTED if free else T.DIM, tags=tags,
                   tip=t("dlss.tip_allow") if r["held"] else t("dlss.tip_keep_own"))
            ly2 += T.px(24)
        if r["restorable"] and not ours and not job:
            k.link(bx + T.px(4), ly2, t("btn.restore"), lambda: a.dlss_restore(g) if free else None,
                   glyph="back", colour=T.MUTED if free else T.DIM, tags=tags,
                   tip=t("dlss.tip_restore"))
        return waiting

    def _entry_line(self, e, new, x, y, room, dim, copies=1, blocked=False, tags=("page",)):
        c = self.c
        f = T.mono(10)
        fam = e.family
        vendor = "nvidia" if fam.startswith("dlss") else ("intel" if fam.startswith(("xess", "xell")) else "amd")
        colour = T.VENDOR[vendor][0]
        c.create_rectangle(x, y - T.px(5), x + T.px(10), y + T.px(5), fill=colour if not dim else T.LINE,
                           outline="", tags=tags)
        x += T.px(22)
        room -= T.px(22)
        c.create_text(x, y, text=SHORT[e.family], font=f, fill=T.DIM if dim else T.MUTED, anchor="w", tags=tags)
        vx = x + max(T.width(label, f) for label in SHORT.values()) + T.px(22)
        if e.state == du.MISSING:
            # gone from where the game loads it; the game's own is beside that place
            parts = [(t("dlss.missing"), T.WARN), ("   " + t("dlss.missing_text"), T.DIM)]
            e = None
        else:
            ver = e.version or t("dlss.no_stamp")
            parts = [(ver, T.DIM if dim or not e.version else T.TEXT)]
        if e is None:
            new = {}
            copies = 1
            for text, colour in parts:
                left = x + room - vx
                if left <= T.px(20):
                    break
                text = T.fit(text, f, left)
                c.create_text(vx, y, text=text, font=f, fill=colour, anchor="w", tags=tags)
                vx += T.width(text, f)
            return
        if e.origin:
            parts.append(("   " + t("dlss.from." + e.origin), T.DIM))
        elif not new and e.state not in (du.MISSING, du.INSTALL):
            parts.append(("   " + t("dlss.no_update"), T.DIM))
        if blocked:
            parts.append(("   " + t("dlss.needs_loader"), T.DIM))
        elif du.outdated(e, new):
            parts.append(("  \u2192  " + new.get("version", ""), T.DIM if dim else T.AMBER))
        if e.state == du.UPDATED:
            if e.backup is not None:
                parts.append(("   " + (t("dlss.own_kept_v", v=e.original) if e.original else t("dlss.own_kept")), T.DIM))
            else:
                parts.append(("   " + t("dlss.backup_gone"), T.WARN))
        elif e.state == du.INSTALL:
            parts.append(("   " + t("dlss.by_install"), T.DIM))
        if copies > 1:
            parts.append(("   " + t("dlss.copies", n=copies), T.DIM))
        for text, colour in parts:
            left = x + room - vx
            if left <= T.px(20):
                break
            text = T.fit(text, f, left)
            c.create_text(vx, y, text=text, font=f, fill=colour, anchor="w", tags=tags)
            vx += T.width(text, f)

    def job_progress(self) -> None:
        b = self._job_btn
        pct = self.app.dlss_pct
        try:
            if b is not None and self.c.find_withtag(b.tag) and pct >= 0:
                b.set(label=f"{pct}%", progress=pct / 100)
        except Exception:
            pass

    def _covers_landed(self) -> None:
        self._cover_wait = None
        if self.shell.page is self and not self.kit.top():
            self.shell.redraw()

    def key(self, e) -> bool:
        if self.kit.top() is not None:
            return False
        if e.keysym == "F5":
            self.app.dlss_scan(fresh=True)
            return True
        return False
