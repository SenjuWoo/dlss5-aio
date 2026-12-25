"""My PC: is it ready, what this tool has changed on it, and the way back.

Four sections on one page: the checks (worst first), two tools that act on
every game, everything in force now with an undo beside each line and one
button for all of it, and the log of changes.
"""
from __future__ import annotations

from .. import ledger, net, putback, syscheck
from ..i18n import t, t_or, tn
from . import theme as T
from .parts import heading, history
from .shell import Page


class PcPage(Page):
    name = "pc"
    rail = 4

    SWATCH = {syscheck.OK: T.OK, syscheck.NOTE: T.AMBER, syscheck.WARN: T.WARN, syscheck.UNKNOWN: T.DIM}

    def __init__(self, shell, app):
        super().__init__(shell)
        self.app = app
        self.width = 0
        self.all_rows = False

    def shown(self) -> None:
        self.app.pc_load()

    def refresh(self) -> int:
        self.shell.redraw()
        return self.shell.page_h

    def draw(self, width: int) -> int:
        a, c, k = self.app, self.c, self.kit
        self.width = width
        pad = T.px(44)
        w = min(width - 2 * pad, T.px(1240))
        tags = ("page",)
        c.create_text(pad, T.px(56), text=t("title.pc"), font=T.display(34), fill=T.TEXT, anchor="w", tags=tags)
        checks = a.pc_checks
        if checks is None:
            said = t("pc.reading")
        else:
            bad = sum(ch.state == syscheck.WARN for ch in checks) + bool(a.pc_record)
            said = tn("pc.look", bad) if bad else t("pc.ready")
        y = T.px(140) + self.under_title(said, pad + T.px(2), T.px(96), w)
        label = t("btn.check_again")
        bw = k.button_width(label, "refresh")
        k.button(pad + w - bw, T.px(36), bw, label, a.pc_load, glyph="refresh", h=T.px(44), tags=tags,
                 enabled=not a.pc_reading)
        if checks is not None:
            y = self._checks(checks, pad, y, w)
        y = self._tools(pad, y + T.px(4), w)
        y = self._changes(pad, y, w)
        rows = a.pc_history()
        y = heading(k, pad, y, w, t("pc.history"))
        if rows:
            y = history(k, pad, y, w, rows)
        elif not a.pc_record:
            c.create_text(pad, y, text=t("pc.no_history"), font=T.mono(9), fill=T.MUTED, anchor="w", tags=tags)
        return y + T.px(60)

    # ------------------------------------------------------------ checks
    def _checks(self, checks, x, y, w) -> int:
        a, c, k = self.app, self.c, self.kit
        cols = 2 if w >= T.px(760) else 1
        gap = T.px(12)
        cw = (w - gap * (cols - 1)) / cols
        pad = T.px(16)
        for i in range(0, len(checks), cols):
            row, made, high = checks[i:i + cols], [], 0
            for ch in row:
                text = c.create_text(0, 0, text=t_or(f"chk.{ch.key}.{ch.code}", ch.text, **ch.args) if ch.code
                                     else ch.text, font=T.mono(9), fill=T.MUTED, anchor="nw",
                                     width=cw - 2 * pad - T.px(20), tags=("page",))
                box = c.bbox(text)
                high = max(high, box[3] - box[1] + T.px(54) + (T.px(24) if ch.link else 0))
                made.append(text)
            for col, (ch, text) in enumerate(zip(row, made)):
                px = x + col * (cw + gap)
                plate = c.create_polygon(T.tag_points(px, y, px + cw, y + high, T.px(10)), fill=T.SURF,
                                         outline=T.LINE, tags=("page",))
                c.tag_lower(plate, text)
                s = T.px(8)
                c.create_rectangle(px + pad, y + T.px(18), px + pad + s, y + T.px(18) + s, fill=self.SWATCH[ch.state],
                                   outline="", tags=("page",))
                c.create_text(px + pad + T.px(20), y + T.px(22), text=t_or("chk." + ch.key, ch.title),
                              font=T.mono(11, True), fill=T.TEXT, anchor="w", tags=("page",))
                c.coords(text, px + pad + T.px(20), y + T.px(38))
                if ch.link:
                    k.link(px + pad + T.px(20), y + high - T.px(20), t_or(f"chk.{ch.key}.link", ch.link_label),
                           lambda link=ch.link: a.pc_open(link), glyph="link", colour=T.AMBER, tags=("page",))
            y += high + gap
        return y + T.px(14)

    # ------------------------------------------------------------ tools
    def _tools(self, x, y, w) -> int:
        a, k = self.app, self.kit
        free = not a.pc_job
        y = heading(k, x, y, w, t("pc.tools"))
        k.toggle(x, y + T.px(4), t("pc.label"), a.pc_label, a.pc_set_label, tags=("page",), enabled=free,
                 tip=t("pc.label_tip"), width=w)
        k.line(x + T.px(30), y + T.px(26), t("pc.label_note"), w - T.px(30), tags=("page",))
        y += T.px(66)
        label = t("btn.clear_shaders")
        bw = k.button_width(label, "trash", 10)
        k.button(x, y - T.px(18), bw, label, a.pc_clear_caches, glyph="trash", h=T.px(38), size=10, tags=("page",),
                 enabled=free and bool(a.pc_cache))
        said = t("pc.reading") if a.pc_cache is None else t("pc.cache", size=f"{a.pc_cache / 1024 ** 3:.1f} GB")
        k.line(x + bw + T.px(18), y + T.px(1), said, w - bw - T.px(18), tags=("page",))
        if a.pc_spare:
            y += T.px(48)
            label = t("btn.free_backups")
            bw = k.button_width(label, "trash", 10)
            k.button(x, y - T.px(18), bw, label, a.pc_free_backups, glyph="trash", h=T.px(38), size=10,
                     tags=("page",), enabled=free and not a.busy)
            said = t("pc.spare", size=net.human(sum(a.pc_spare.values())))
            k.line(x + bw + T.px(18), y + T.px(1), said, w - bw - T.px(18), tags=("page",))
        return y + T.px(44)

    # ------------------------------------------------------------ changes
    SHOWN = 12

    def _changes(self, x, y, w) -> int:
        a, c, k = self.app, self.c, self.kit
        items = a.pc_items
        tags = ("page",)
        top = y
        y = heading(k, x, y, w, t("pc.changes"), note=tn("pc.changes_n", len(items)) if items else "")
        if items is None:
            c.create_text(x, y, text=t("pc.reading"), font=T.mono(9), fill=T.MUTED, anchor="w", tags=tags)
            return y + T.px(44)
        if not items and not a.pc_record:
            c.create_text(x, y, text=t("pc.no_changes"), font=T.mono(9), fill=T.MUTED, anchor="w", tags=tags)
            return y + T.px(44)
        free = not a.busy and not a.pc_job
        if a.pc_job == "putback":
            label, cmd, glyph, kind = t("btn.stop"), a.pc_stop, "close", "secondary"
        else:
            label, cmd, glyph, kind = t("btn.put_all_back"), lambda: a.pc_put_back(items), "back", "secondary"
        bw = k.button_width(label, glyph, 10) if items else 0
        if a.pc_record:             # what is missing from the list below, or why there is none
            said = t("pc.record_bad", why=a.pc_record, path=ledger.path())
            for text in T.wrap(said, T.mono(9), w - bw - (T.px(24) if bw else 0), 6):
                c.create_text(x, y, text=text, font=T.mono(9), fill=T.WARN, anchor="w", tags=tags)
                y += T.px(20)
            y += T.px(16)
        if not items:
            return y + T.px(8)
        k.button(x + w - bw, top + T.px(10), bw, label, cmd, glyph=glyph, kind=kind, h=T.px(38), size=10, tags=tags,
                 enabled=free or a.pc_job == "putback")
        y += T.px(8)
        name_w = T.px(270)
        what_w = T.px(210)
        undo = t("btn.undo")
        undo_w = T.width(undo, T.mono(9)) + T.px(40)
        for item in items if self.all_rows else items[:self.SHOWN]:
            c.create_text(x, y, text=T.fit(item.game or t("pc.every_game"), T.mono(10), name_w - T.px(16)),
                          font=T.mono(10), fill=T.TEXT, anchor="w", tags=tags)
            c.create_text(x + name_w, y, text=T.fit(t(a.KIND_WORDS[item.kind]), T.mono(9), what_w - T.px(12)),
                          font=T.mono(9), fill=T.MUTED, anchor="w", tags=tags)
            room = w - name_w - what_w - undo_w
            detail = a.pc_item_detail(item)
            if detail and item.kind != putback.LABEL and room > T.px(60):
                k.line(x + name_w + what_w, y, detail, room, T.DIM, tags=tags)
            k.link(x + w, y, undo, (lambda i=item: a.pc_put_back([i])) if free else (lambda: None), glyph="back",
                   colour=T.MUTED if free else T.DIM, anchor="e", tags=tags)
            y += T.px(30)
        if len(items) > self.SHOWN:
            k.link(x, y + T.px(2), t("pc.fewer") if self.all_rows else tn("pc.and_more", len(items) - self.SHOWN),
                   self._more, glyph="up" if self.all_rows else "down", colour=T.DIM, tags=tags)
            y += T.px(30)
        return y + T.px(16)

    def _more(self) -> None:
        self.all_rows = not self.all_rows
        self.shell.redraw()

    def key(self, e) -> bool:
        if e.keysym == "F5" and self.kit.top() is None:
            self.app.pc_load()
            return True
        return False
