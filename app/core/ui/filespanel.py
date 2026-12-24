"""The "DLSS files" tab of a game: every upscaler and frame-generation DLL the
game ships, its version beside the publisher's newest, and what this tool
did to it. The short form of the same rows is drawn on the overview."""
from __future__ import annotations

from pathlib import PureWindowsPath

from .. import dlssupdate as du
from ..i18n import t, tn
from . import theme as T
from .dlsspage import SHORT


def maker(family: str) -> str:
    return "nvidia" if family.startswith("dlss") else "intel" if family.startswith(("xess", "xell")) else "amd"


def merged(row: dict) -> list[tuple]:
    """[(entry, copies)]: the same build at several places is one line."""
    lines: dict[tuple, list] = {}
    for e in row["entries"]:
        lines.setdefault((e.family, e.version, e.state, e.original), [e, 0])[1] += 1
    return [(e, n) for e, n in lines.values()]


def is_newest(row: dict) -> bool:
    """Every file here has a known newest build and is that build."""
    own = [e for e in row["entries"] if e.state != du.INSTALL]
    return bool(own and not row["behind"] and all(e.version and e.family in row["news"] for e in own))


class FilesPanel:
    def __init__(self, page):
        self.page = page

    # ------------------------------------------------------------ the tab
    def draw(self, x, y, w, accent) -> int:
        page = self.page
        a, c, k = page.app, page.c, page.kit
        g = a.game
        tags = ("page",)
        row = a.dlss_row(g)
        if row is None:
            return self._nothing(g, x, y, w)
        busy = bool(a.dlss_job or a.dlss_scanning or a.busy)
        job = a.dlss_job == str(g.folder)
        # the action first: what the list below calls for
        bx, top = x, y
        if job:
            pct = a.dlss_pct
            b = k.button(x, y, T.px(200), t("busy.working") if pct < 0 else f"{pct}%", None, glyph="refresh",
                         kind="primary", h=T.px(44), tags=tags)
            if pct >= 0:
                b.set(progress=pct / 100)
            page.files_job = b
            bx += T.px(212)
        else:
            page.files_job = None
            asks = bool(row["anticheat"] or row["held"])
            acts = []
            if row["behind"]:
                acts.append((tn("files.update_n", len(row["behind"])), lambda: a.dlss_update(g),
                             "warn" if asks else "download", "secondary" if asks or row["running"] else "primary",
                             t("dlss.tip_asks", why=row["anticheat"] or t("dlss.kept_by_you")) if asks
                             else t("dlss.tip_close") if row["running"] else ""))
            if row["restorable"]:
                acts.append((t("btn.restore"), lambda: a.dlss_restore(g), "back", "secondary", t("dlss.tip_restore")))
            for label, cmd, glyph, kind, tip in acts:
                bw = k.button_width(label, glyph)
                k.button(bx, y, bw, label, cmd, glyph=glyph, kind=kind, accent=accent, h=T.px(44), tags=tags,
                         enabled=not busy, tip=tip)
                bx += bw + T.px(12)
        links = []
        if (row["behind"] and not row["anticheat"]) or row["held"]:
            links.append((t("dlss.allow") if row["held"] else t("dlss.keep_own"), lambda: a.dlss_toggle_hold(g),
                          "check" if row["held"] else "hide",
                          t("dlss.tip_allow") if row["held"] else t("dlss.tip_keep_own")))
        if row["builds"]:
            links.append((t("files.pick_build"), None, "chip", t("files.pick_tip")))
        links.append((t("dlss.check_again"), lambda: a.dlss_reread(g), "refresh", ""))
        if not acts_drawn(bx, x) and is_newest(row):
            k.glyph(x, y + T.px(22), "check", T.OK, 12, anchor="w", tags=tags)
            c.create_text(x + T.px(26), y + T.px(22), text=t("files.all_newest"), font=T.mono(11, True), fill=T.OK,
                          anchor="w", tags=tags)
            bx += T.px(26) + T.width(t("files.all_newest"), T.mono(11, True)) + T.px(12)
        bx += T.px(12)
        for label, cmd, glyph, tip in links:
            if bx > x and bx + T.width(label, T.mono(9)) + T.px(22) > x + w:
                bx, y = x, y + T.px(48 if y == top else 30)
            if cmd is None:
                cmd = lambda at=bx, under=y + T.px(40): self._builds(g, row["builds"], at, under)
            _tag, wide = k.link(bx, y + T.px(22), label, cmd if not busy else (lambda: None), glyph=glyph,
                                colour=T.MUTED if not busy else T.DIM, tags=tags, tip=tip)
            bx += wide + T.px(26)
        y += T.px(66)
        result = a.dlss_results.get(str(g.folder))
        for text, colour in ((result[1], T.OK if result[0] else T.WARN) if result else ("", ""),
                             (t("files.anticheat", name=row["anticheat"]), T.AMBER) if row["anticheat"] else ("", ""),
                             (t("dlss.running", exe=row["running"]), T.WARN) if row["running"] else ("", "")):
            if text:
                item = c.create_text(x, y - T.px(8), text=text, font=T.mono(10), fill=colour, anchor="nw", width=w,
                                     tags=tags)
                y = c.bbox(item)[3] + T.px(16)
        y = self._table(row, x, y + T.px(4), w)
        item = c.create_text(x, y, text=t("files.say"), font=T.mono(9), fill=T.DIM, anchor="nw", width=w, tags=tags)
        return c.bbox(item)[3] + T.px(20)

    def _builds(self, g, builds, x, y) -> None:
        """The menu of builds; the one that is in already cannot be picked."""
        a = self.page.app
        items = [(t("files.build_other" if n else "files.build_newest", build=b),
                  lambda b=b: self.page.c.after(1, lambda: a.dlss_pick(g, b)), not there)
                 for n, (b, there) in enumerate(builds)]
        self.page.kit.menu(x, y, items, width=max([T.px(240)] + [T.width(i[0], T.mono(10)) + T.px(48) for i in items]))

    def _nothing(self, g, x, y, w) -> int:
        a, c, k = self.page.app, self.page.c, self.page.kit
        data = a.dlss_state()
        action = None
        if g.bitness == 32:
            text = t("files.only_64")
        elif a.dlss_scanning or str(g.folder) in {str(q.folder) for q in a.dlss_reread_q}:
            text = t("dlss.reading")
        elif str(g.folder) in (data.get("seen") or []):
            text = t("files.none")
            action = (t("dlss.check_again"), lambda: a.dlss_reread(g), "refresh")
        else:
            text = t("dlss.not_checked")
            action = (t("dlss.check_mine"), a.dlss_scan, "search")
        item = c.create_text(x, y, text=text, font=T.mono(11), fill=T.MUTED, anchor="nw", width=w, tags=("page",))
        y = c.bbox(item)[3] + T.px(20)
        if action:
            label, cmd, glyph = action
            k.button(x, y, k.button_width(label, glyph), label, cmd, glyph=glyph, h=T.px(44), tags=("page",),
                     enabled=not a.busy)
            y += T.px(64)
        return y

    def _table(self, row, x, y, w) -> int:
        """File, version in the game, newest, what was done, where it is."""
        c = self.page.c
        tags = ("page",)
        f = T.mono(10)
        name_w = max(T.width(s, f) for s in SHORT.values()) + T.px(46)
        ver_w = T.px(140)
        note_w = T.px(250)
        spots = [(x + T.px(22), t("files.col_file")), (x + name_w, t("files.col_here")),
                 (x + name_w + ver_w, t("files.col_newest"))]
        nx = x + name_w + 2 * ver_w
        wide = x + w - nx > note_w + T.px(160)
        if wide:
            spots += [(nx, t("files.col_state")), (nx + note_w, t("files.col_where"))]
        for cx, text in spots:
            c.create_text(cx, y, text=text.upper(), font=T.label(9), fill=T.DIM, anchor="w", tags=tags)
        y += T.px(16)
        c.create_line(x, y, x + w, y, fill=T.LINE, tags=tags)
        y += T.px(20)
        blocked = {id(e) for e in row.get("blocked", ())}
        for e, copies in merged(row):
            new = row["news"].get(e.family) or {}
            late = du.outdated(e, new) and id(e) not in blocked
            c.create_rectangle(x, y - T.px(5), x + T.px(10), y + T.px(5), fill=T.VENDOR[maker(e.family)][0], outline="",
                               tags=tags)
            c.create_text(x + T.px(22), y, text=SHORT[e.family], font=f, fill=T.TEXT, anchor="w", tags=tags)
            gone = e.state == du.MISSING
            c.create_text(x + name_w, y, text=t("dlss.missing") if gone else e.version or t("dlss.no_stamp"),
                          font=T.mono(10, True), fill=T.WARN if gone else T.TEXT if e.version else T.DIM, anchor="w",
                          tags=tags)
            c.create_text(x + name_w + ver_w, y, text=new.get("version") or "\u2013", font=T.mono(10, late),
                          fill=T.AMBER if late else T.MUTED, anchor="w", tags=tags)
            note, colour = self._state(e, id(e) in blocked, new, late)
            rel = str(PureWindowsPath(e.rel)) + (f"  ({t('dlss.copies', n=copies)})" if copies > 1 else "")
            if wide:
                c.create_text(nx, y, text=T.fit(note, T.mono(9), note_w - T.px(14)), font=T.mono(9), fill=colour,
                              anchor="w", tags=tags)
                c.create_text(nx + note_w, y, text=T.fit_start(rel, T.mono(9), x + w - nx - note_w),
                              font=T.mono(9), fill=T.DIM, anchor="w", tags=tags)
            else:
                y += T.px(20)
                c.create_text(x + T.px(22), y, text=T.fit_start(f"{note}  \u00b7  {rel}" if note else rel, T.mono(9),
                                                               w - T.px(22)),
                              font=T.mono(9), fill=T.DIM, anchor="w", tags=tags)
            y += T.px(28)
        return y + T.px(8)

    @staticmethod
    def _state(e, blocked, new, late) -> tuple[str, str]:
        if e.state == du.MISSING:
            return t("dlss.missing_text"), T.WARN
        if e.state == du.UPDATED:
            if e.backup is None:
                return t("dlss.backup_gone"), T.WARN
            return (t("dlss.own_kept_v", v=e.original) if e.original else t("dlss.own_kept")), T.MUTED
        if e.state == du.INSTALL:
            return t("dlss.by_install"), T.MUTED
        if blocked:
            return t("dlss.needs_loader"), T.MUTED
        if not new:
            return t("dlss.no_update"), T.MUTED
        return (t("files.behind"), T.AMBER) if late else (t("page.dlss_newest"), T.OK)

    # ------------------------------------------------------------ overview
    def short(self, x, y, w, accent) -> int:
        """A few lines of the same: name, version, what is newer."""
        a, c = self.page.app, self.page.c
        g = a.game
        tags = ("page",)
        row = a.dlss_row(g)
        if row is None:
            seen = str(g.folder) in (a.dlss_state().get("seen") or [])
            said = t("files.only_64") if g.bitness == 32 else t("files.none") if seen else t("dlss.not_checked")
            item = c.create_text(x, y - T.px(8), text=said, font=T.mono(9), fill=T.MUTED, anchor="nw", width=w, tags=tags)
            return c.bbox(item)[3] + T.px(10)
        f = T.mono(9)
        for e, _n in merged(row)[:7]:
            new = row["news"].get(e.family) or {}
            late = any(e is b for b in row["behind"])
            c.create_rectangle(x, y - T.px(4), x + T.px(8), y + T.px(4), fill=T.VENDOR[maker(e.family)][0], outline="",
                               tags=tags)
            ver = e.version or "?"
            right = f"{ver}  \u2192  {new.get('version', '')}" if late else ver
            c.create_text(x + w, y, text=right, font=f, fill=T.AMBER if late else T.TEXT, anchor="e", tags=tags)
            c.create_text(x + T.px(18), y, text=T.fit(SHORT[e.family], f, w - T.width(right, f) - T.px(30)), font=f,
                          fill=T.MUTED, anchor="w", tags=tags)
            y += T.px(24)
        return y + T.px(2)


def acts_drawn(bx, x) -> bool:
    return bx > x
