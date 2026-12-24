"""The library page: covers, search, filters, one glance at every game.

The header (title, search, scan) is drawn once per width; the grid below it
is redrawn from state whenever something changes, so typing in the search
box never loses focus to a redraw. Every card has its place in the grid, but
only the rows near the view are on the canvas: a library of 300 games costs
what one of 40 does. Hovering a cover lights it up and outlines it.

Ctrl+click, shift+click, ctrl+a or the box on a card's corner pick several
games; what can be done with them is in the bar above the page.
"""
from __future__ import annotations

import re
from types import SimpleNamespace

from .. import prefs
from ..i18n import t, t_or, tn
from . import theme as T
from .ctl_library import ARCH, FILTERS, SORTS, card_words
from .motion import mix
from .shell import Page


def tab_word(f: str) -> str:
    """A filter tab's word; the controller keeps the English id."""
    return {"all": t("lib.tab_all"), "installed": t("lib.tab_installed"), "working": t("lib.tab_working"),
            "needs a look": t("lib.tab_look"), "update": t("lib.tab_update"),
            "dlss": t("lib.tab_dlss")}.get(f, f)


def sort_word(key: str) -> str:
    return {"": t("lib.sort_scan"), "name": t("lib.sort_name"), "source": t("lib.sort_source"),
            "api": t("lib.sort_api"), "route": t("lib.sort_route"), "status": t("lib.sort_status")}.get(
        key, dict(SORTS).get(key, key))


def arch_word(key: str) -> str:
    return {"all": t("lib.arch_all"), "64": t("lib.arch_64"), "32": t("lib.arch_32")}.get(
        key, dict(ARCH).get(key, key))


class LibraryPage(Page):
    name = "library"
    rail = 0

    def __init__(self, shell, app):
        super().__init__(shell)
        self.app = app
        self.field = None
        self.cards: list = []
        self.sel = None              # index of the card with the ring
        self.sel_key = None          # the same as (folder, exe): what a redraw keeps
        self.pick_from = None        # where a shift+click starts from
        self.heat: dict[str, float] = {}
        self.width = 0
        self.cols = 1

    def forget_cache(self) -> None:
        """After a language change: the header is drawn from t() on the next
        full draw (shell.redraw), so only the width it was drawn for goes."""
        self.width = 0

    # ------------------------------------------------------------ layout
    SIZES = {"small": 128, "medium": 160, "large": 208}

    def metrics(self, width):
        """(margin, cover width, cover height, columns, gap). The covers grow
        a little to fill the row, in steps, so a window being resized does
        not ask for a new set of pictures at every pixel."""
        pad, gap = T.px(44), T.px(20)
        least = T.px(self.SIZES.get(str(prefs.get("card_size") or ""), self.SIZES["medium"]))
        room = width - 2 * pad
        cols = max(2, (room + gap) // (least + gap))
        step = T.px(8)
        cw = max(least, int((room - gap * (cols - 1)) / cols) // step * step)
        gap = (room - cols * cw) / (cols - 1)
        return pad, cw, cw * 3 // 2, cols, gap

    def draw(self, width: int) -> int:
        c, k, a = self.c, self.kit, self.app
        self.width = width
        pad = T.px(44)
        tags = ("page",)
        c.create_text(pad, T.px(52), text=t("title.games"), font=T.display(34), fill=T.TEXT, anchor="w",
                      tags=tags)
        # what is in it, in words, under the title - a bare number beside it
        # read as a badge nobody could explain
        self.count = c.create_text(pad + T.px(2), T.px(90), text="", font=T.mono(10), fill=T.MUTED,
                                   anchor="w", tags=tags)
        # scan, with a menu of the other ways to fill the library
        scan_label = t("btn.scan")
        bw = max(T.px(132), k.button_width(scan_label, "scan"))
        bx = width - pad - bw
        self.scan_btn = k.button(bx, T.px(36), bw, scan_label, self.scan_menu, glyph="scan",
                                 tags=tags, h=T.px(44), tip=t("tip.scan"))
        # a game the scan did not find, beside the scan and not in its menu:
        # two people asked for a feature that was already behind 'scan'
        # (#374, #441). Only the icon when the words would cut the search's
        # own hint. The search starts after the title's own width: a fixed
        # 220 px for a five-letter word left it 58 px at the window's narrowest.
        left = pad + T.width(t("title.games"), T.display(34)) + T.px(32)
        hint = T.width(t("lib.search"), T.mono(10)) + T.px(76)
        add_label = t("btn.add_game")
        aw = k.button_width(add_label, "add")
        if bx - T.px(12) - aw - T.px(12) - left < max(T.px(150), hint):
            aw = T.px(46)
        ax = bx - T.px(12) - aw
        self.add_btn = k.button(ax, T.px(36), aw, add_label if aw > T.px(46) else "", a.pick_folder,
                                glyph="add", tags=tags, h=T.px(44), tip=t("tip.add_game"))
        fw = min(T.px(360), ax - T.px(12) - left)
        prev = self.field.get() if self.field else a.query
        self.field = k.field(ax - T.px(12) - fw, T.px(38), fw, t("lib.search"),
                             on_change=self._typed, on_enter=self._first, tags=tags, value=prev)
        # the count line under the title stops short of the search box, which
        # now starts where the title ends
        self.count_room = ax - T.px(12) - fw - T.px(16) - pad
        self.header_h = T.px(176)
        h = self.refresh(first_draw=True)
        return h

    def refresh(self, first_draw: bool = False) -> int:
        """Filters and grid only - the header and its search box stay."""
        # counts(), visible() and every card ask each game's card once per pass
        with self.app.card_pass():
            return self._refresh()

    def _refresh(self) -> int:
        c, k, a = self.c, self.kit, self.app
        c.delete("grid")
        width = self.width
        pad, cw, ch, cols, gap = self.metrics(width)
        self.cols = cols
        tags = ("page", "grid")
        n = a.counts()
        shown = a.visible()
        total = n["all"]
        said = [tn("lib.count_some", total, shown=len(shown)) if len(shown) != total
                else tn("lib.count_all", total)]
        if n["installed"]:
            said.append(t("lib.count_dlss", n=n["installed"]))
        # a scan that stopped (GitHub's rate limit, a store that did not
        # answer) says so where the games are, not only in the closed log
        if a.scan_failed and not a.scanning:
            said.append(a.scan_failed)
        c.itemconfigure(self.count, text=T.fit("  \u00b7  ".join(said), T.mono(10),
                                               min(width - 2 * pad, getattr(self, "count_room", width))))
        # the filter tabs
        y = T.px(132)
        x = pad
        # the filters sit on a scale bar; the one in force is marked on the bar itself
        k.ruler(pad, width - pad, y + T.px(20), tags=tags)
        for f in FILTERS:
            if f in ("working", "needs a look", "update", "dlss") and not n[f] and a.filter != f:
                continue
            on = a.filter == f
            font = T.mono(11, on)
            label = tab_word(f)
            tag = k.uid("flt")
            wid = T.width(label, font)
            c.create_rectangle(x - T.px(6), y - T.px(14), x + wid + T.px(34), y + T.px(18), fill="",
                               outline="", tags=tags + (tag,))
            ti = c.create_text(x, y, text=label, font=font, fill=T.TEXT if on else T.MUTED, anchor="w",
                              tags=tags + (tag,))
            if f != "all" and n[f]:
                colour = {"update": T.AMBER, "needs a look": T.WARN, "working": T.OK, "dlss": T.AMBER}.get(f, T.DIM)
                c.create_text(x + wid + T.px(8), y, text=str(n[f]), font=T.mono(11, True),
                              fill=colour, anchor="w", tags=tags + (tag,))
                wid += T.px(8) + T.width(str(n[f]), T.mono(11, True))
            if on:
                c.create_rectangle(x - T.px(2), y + T.px(17), x + wid + T.px(2), y + T.px(22), fill=T.AMBER,
                                   outline="", tags=tags)
            else:
                k.hover(tag, lambda ti=ti: c.itemconfigure(ti, fill=T.TEXT),
                        lambda ti=ti: c.itemconfigure(ti, fill=T.MUTED))
            k.on_click(tag, lambda f=f: a.set_filter(f))
            x += wid + T.px(30)
        # view menu: architecture, hidden games, sort, scan at start
        bits = [arch_word(a.arch)] if a.arch != "all" else []
        if a.show_hidden:
            bits.append(t("lib.hidden_shown"))
        if a.sort:
            bits.append(t("lib.sort_by", label=sort_word(a.sort))
                        + (" " + t("lib.sort_desc") if a.sort_desc else ""))
        view = "  \u00b7  ".join(bits)
        _tag, wide = k.link(width - pad, y, t("lib.view"), self.view_menu, glyph="more", anchor="e", tags=tags,
                            colour=T.AMBER if view else T.MUTED, tip=t("lib.view_tip"))
        right = width - pad - wide - T.px(20)
        if view and right - x > T.px(80):
            c.create_text(right, y, text=T.fit(view, T.mono(9), right - x), font=T.mono(9), fill=T.MUTED, anchor="e",
                          tags=tags)
        # scanning line
        if a.scanning:
            self._bar = c.create_rectangle(pad, y + T.px(17), pad + T.px(120), y + T.px(22), fill=T.AMBER,
                                           outline="", tags=tags)
            self._sweep()
        top = self.header_h
        self.cards = []
        if not shown:
            return self._empty(top, n)
        step = ch + self.TAG_H + T.px(28)
        for i, g in enumerate(shown):
            r, col = divmod(i, cols)
            self.cards.append({"g": g, "tag": k.uid("card"), "x": int(pad + col * (cw + gap)), "y": top + r * step,
                               "w": cw, "h": ch, "row": r, "items": None})
        rows = (len(shown) + cols - 1) // cols
        foot = top + rows * step + T.px(10)
        # the selection follows its game, not its place in the list
        self.sel = next((i for i, card in enumerate(self.cards) if self._key(card["g"]) == self.sel_key), None) \
            if self.sel_key else None
        self._draw_near()
        # only what the person can act on: games that are hidden (and where to get them back)
        if n["hidden"] and not a.show_hidden:
            c.create_text(pad, foot, text=tn("lib.hidden", n["hidden"]),
                          font=T.mono(9), fill=T.DIM, anchor="w", tags=tags)
        if self.sel is not None:
            self._heat(self.sel, 1.0, ms=1)
        self._pick_bar()
        return foot + T.px(40)

    # ------------------------------------------------------------ what is drawn
    @staticmethod
    def _key(g) -> tuple:
        return str(g.folder), str(g.exe)

    def _draw_near(self) -> None:
        """Put the rows within a view's height of the window on the canvas,
        and take off those far from it. Two rows at least: the window has no
        height yet when the first page is drawn."""
        c = self.c
        if not self.cards:
            return
        view = max(1, c.winfo_height())
        top = max(0.0, c.canvasy(0))
        rows = {card["row"] for card in self.cards
                if card["y"] + card["h"] + self.TAG_H > top - view * 0.5 and card["y"] < top + view * 1.5} | {0, 1}
        far = [card for card in self.cards if card["items"] is not None and card["row"] not in rows
               and not top - view * 2 < card["y"] < top + view * 3]
        for card in far:
            c.delete(card["tag"], card["tag"] + "box")
            card["items"] = None
        new = [i for i, card in enumerate(self.cards) if card["items"] is None and card["row"] in rows]
        with self.app.card_pass():
            for i in new:
                self._card(i)
        if new and self.kit.layers:
            self.shell._raise_layers()
        if far:
            self.kit.prune()

    def scrolled(self) -> None:
        """The view moved over the page."""
        self._draw_near()

    def card_changed(self, folder: str) -> None:
        """Draw one game's card again (its cover arrived)."""
        for i, card in enumerate(self.cards):
            if card["items"] is not None and str(card["g"].folder) == folder:
                self.c.delete(card["tag"], card["tag"] + "box")
                card["items"] = None
                self._card(i)
                if i == self.sel:
                    self._heat(i, 1.0, ms=1)
                if self.kit.layers:
                    self.shell._raise_layers()

    def _empty(self, top, n) -> int:
        c, k, a = self.c, self.kit, self.app
        pad = T.px(44)
        tags = ("page", "grid")
        if not a.have_library():
            if a.scanning:
                c.create_text(pad, top + T.px(40), text=t("lib.finding"), font=T.mono(14, True),
                              fill=T.TEXT, anchor="w", tags=tags)
                c.create_text(pad, top + T.px(74), text=t("lib.finding_where"),
                              font=T.mono(10), fill=T.MUTED, anchor="w", tags=tags)
                return top + T.px(200)
            c.create_text(pad, top + T.px(40), text=t("lib.empty_title"), font=T.mono(16, True),
                          fill=T.TEXT, anchor="w", tags=tags)
            c.create_text(pad, top + T.px(76),
                          text=t("lib.empty_text"),
                          font=T.mono(10), fill=T.MUTED, anchor="w", tags=tags)
            # measured: the words differ per language, the English sizes are the floor
            find_label, add_label = t("btn.find_games"), t("btn.add_game")
            find_w = max(T.px(240), k.button_width(find_label, "search"))
            add_w = max(T.px(220), k.button_width(add_label, "add"))
            k.button(pad, top + T.px(110), find_w, find_label, lambda: a.scan(full=True),
                     glyph="search", kind="primary", tags=tags)
            k.button(pad + find_w + T.px(12), top + T.px(110), add_w, add_label, a.pick_folder,
                     glyph="add", tags=tags)
            y = top + T.px(200)
            for line, colour in ((t("lib.best_1"), T.DIM), (t("lib.best_2"), T.DIM), (t("lib.best_3"), T.AMBER)):
                c.create_text(pad, y, text=line, font=T.mono(9), fill=colour, anchor="w", tags=tags)
                y += T.px(22)
            return y + T.px(60)
        q = a.query.strip()
        if q:
            msg = t("lib.no_match", q=q)
        elif a.filter != "all":
            msg = t("lib.no_filter", filter=tab_word(a.filter))
        elif n["hidden"] and not a.show_hidden:
            msg = tn("lib.all_hidden", n["hidden"])
        else:
            msg = t("lib.no_view")
        c.create_text(pad, top + T.px(40), text=T.fit(msg, T.mono(12), self.width - 2 * pad), font=T.mono(12),
                      fill=T.MUTED, anchor="w", tags=tags)
        k.link(pad, top + T.px(76), t("lib.show_all"), self._reset_view, glyph="refresh", colour=T.AMBER,
               hot=T.TEXT, tags=tags)
        # A row of its own, and only when a search found nothing: that is
        # the moment a game the scanners do not know about is being looked
        # for, and until now the only way in was a dropdown behind 'scan'
        # (#374 - "please add a button that can search for a game").
        if q:
            k.link(pad, top + T.px(106), t("lib.add_link"), a.pick_folder, glyph="add", tags=tags,
                   tip=t("lib.add_tip"))
            return top + T.px(190)
        return top + T.px(160)

    # ------------------------------------------------------------ a card
    @property
    def TAG_H(self) -> int:
        return T.px(62)

    # A swatch beside the status words, never the message itself.
    PATCH = {"working": "#3f8f55", "update": "#2c78a8", "look": "#c4492b", "unsupported": "#c4492b",
             "installed": "#3f8f55", "anticheat": "#58594f", "ready": "#b9b3a2", "reading": "#b9b3a2"}
    NAME_HOT = "#1d5f86"

    def _card(self, i):
        """A specimen: the cover (or a lettered plate) with its paper tag hung
        underneath. The tag carries the name, a status swatch with its words,
        and the bitness; the cover's corner the upscaler the game ships."""
        c, k, a = self.c, self.kit, self.app
        card = self.cards[i]
        g, x, y, cw, ch, tag = card["g"], card["x"], card["y"], card["w"], card["h"], card["tag"]
        # card{i} stays on the items as the name the checks find a card by
        tags = ("page", "grid", tag, f"card{i}")
        info = a.card(g)
        cov = a.cover(g, cw, ch)
        th, cut, ins = self.TAG_H, T.px(12), T.px(12)
        dim = bool(info["dim"])
        items = {"ring": c.create_rectangle(x - T.px(5), y - T.px(5), x + cw + T.px(5), y + ch + th + T.px(5),
                                            outline="", width=T.px(2), tags=tags)}
        shown = a.shown_name(g)              # the person's own name for it, when there is one
        card.update(items=items, cov=None, dim=dim)
        if cov and cov["kind"] == "cover":
            card["cov"] = cov
            items["img"] = c.create_image(x, y, image=a.cover_shade(cov, "dim" if dim else ""), anchor="nw", tags=tags)
        else:
            # no cover: the plate is a lettered specimen of the game's own name
            c.create_rectangle(x, y, x + cw, y + ch, fill=T.SURF, outline=T.LINE, tags=tags)
            if cov and cov["kind"] == "icon" and cov["levels"]:
                c.create_image(x + cw / 2, y + ch / 2 - T.px(12), image=cov["levels"][0], tags=tags)
            else:
                words = [w for w in re.split(r"[^A-Za-z0-9]+", shown) if w]
                letters = "".join(w[0] for w in words[:2]).upper() or "?"
                c.create_text(x + T.px(12), y + ch - T.px(18), text=letters, font=T.display(min(66, cw // T.px(3))),
                              anchor="sw", fill=T.LINE if dim else T.MUTED, tags=tags)
            k.ruler(x + 1, x + cw - 1, y + ch - T.px(2), tags=tags, down=False)
        badge, late = a.dlss_badge(g)
        if badge:
            bf = T.mono(8, late)
            wide = T.width(badge, bf) + T.px(12) + (T.px(14) if late else 0)
            c.create_rectangle(x + T.px(8), y + T.px(8), x + T.px(8) + wide, y + T.px(27), fill=T.BG, outline="",
                               tags=tags)
            c.create_text(x + T.px(14), y + T.px(18), text=badge, font=bf, fill=T.AMBER if late else T.TEXT, anchor="w",
                          tags=tags)
            if late:
                k.glyph(x + wide - T.px(1), y + T.px(18), "up", T.AMBER, 8, tags=tags)
        c.create_polygon(x, y + ch, x + cw, y + ch, x + cw, y + ch + th - cut, x + cw - cut, y + ch + th,
                         x, y + ch + th, fill=mix(T.PAPER, T.BG, 0.42) if dim else T.PAPER, outline="",
                         tags=tags)
        items["name"] = c.create_text(x + ins, y + ch + T.px(19),
                                      text=T.fit(T.plain_name(shown), T.mono(10, True), cw - 2 * ins),
                                      font=T.mono(10, True), fill=T.INK, anchor="w", tags=tags)
        sy = y + ch + T.px(43)
        c.create_rectangle(x + ins, sy - T.px(4), x + ins + T.px(8), sy + T.px(4),
                           fill=self.PATCH.get(info["kind"], "#b9b3a2"), outline="", tags=tags)
        bits = getattr(g, "bitness", None)
        right = T.label(9)
        rtext = t("lib.bits", bits=bits) if bits else ""
        rw = T.width(rtext, right) + T.px(10) if rtext else 0
        api = getattr(g, "api", None)
        said = card_words(info["status"]) or (T.api_name(api) if api != "Unknown" else t("lib.api_unknown"))
        c.create_text(x + ins + T.px(16), sy, text=T.fit(said, T.mono(9), cw - 2 * ins - T.px(16) - rw),
                      font=T.mono(9), fill=T.INK_SOFT if not dim else T.INK, anchor="w", tags=tags)
        if rtext:
            c.create_text(x + cw - ins - cut / 2, sy, text=rtext, font=right, fill=T.INK_SOFT if not dim else T.INK,
                          anchor="e", tags=tags)
        # the box that picks this game; it shows on the card under the pointer
        # and on every card while games are picked
        box = tag + "box"
        s, bx, by = T.px(22), x + cw - T.px(30), y + T.px(8)
        items["box"] = c.create_rectangle(bx, by, bx + s, by + s, width=T.px(1), tags=("page", "grid", box, f"card{i}"))
        items["tick"] = k.glyph(bx + s / 2, by + s / 2, "check", T.BG, 10, tags=("page", "grid", box, f"card{i}"))
        self._mark(card)
        key = str(g.folder)
        self.heat[key] = 0.0
        # not while the wheel is moving the page: every cover passing under
        # the pointer would light up
        for area in (tag, box):
            k.hover(area, lambda i=i: None if self.shell.scrolling() else self._select(i))
        k.on_click(tag, lambda g=g, i=i: self._pressed(i, g), key=False)
        k.on_click(box, lambda i=i: self._pick(i), key=False)
        # through the kit, which forgets it with the card: a bare tag_bind left
        # one Tcl command behind per card per redraw
        k._bind(tag, "<Button-3>", lambda e, g=g: self._card_menu(e, g), role="menu")

    # ------------------------------------------------------------ several games
    def _pressed(self, i, g) -> None:
        """A click opens the game; with ctrl or shift, or while games are
        picked, it picks."""
        state = self.kit.click_state
        if state & 0x1:
            self._pick(i, through=True)
        elif state & 0x4 or self.app.picked:
            self._pick(i)
        else:
            self.app.open_game(g)

    def _pick(self, i, through: bool = False) -> None:
        if i >= len(self.cards):
            return
        a = self.app
        if through and self.pick_from is not None and self.pick_from < len(self.cards):
            lo, hi = sorted((self.pick_from, i))
            a.picked |= {str(card["g"].folder) for card in self.cards[lo:hi + 1]}
        else:
            a.picked ^= {str(self.cards[i]["g"].folder)}
            self.pick_from = i
        self._marks()

    def pick_all(self) -> None:
        self.app.picked |= {str(card["g"].folder) for card in self.cards}
        self._marks()

    def unpick(self) -> None:
        self.app.picked.clear()
        self.pick_from = None
        self._marks()

    def _marks(self) -> None:
        for card in self.cards:
            if card["items"] is not None:
                self._mark(card)
        self._pick_bar()

    def _mark(self, card) -> None:
        a, c, items = self.app, self.c, card["items"]
        on = str(card["g"].folder) in a.picked
        c.itemconfigure(items["box"], fill=T.AMBER if on else T.BG, outline=T.AMBER if on else T.EDGE,
                        state="normal" if on or a.picked or card.get("hot") else "hidden")
        c.itemconfigure(items["tick"], state="normal" if on else "hidden")
        c.itemconfigure(items["ring"], outline=T.AMBER if on or card.get("hot") else "")

    def _pick_bar(self) -> None:
        """What can be done with the picked games, in the bar above the page."""
        a, sh = self.app, self.shell
        picked = a.picked_games()
        if not picked:
            sh.unbanner("picked")
            return
        late = len([1 for r in (a.dlss_row(g) for g in picked)
                    if r and r["behind"] and not r["anticheat"] and not r["held"]])
        acts = []
        if late:
            acts.append((tn("lib.pick_update", late), lambda: a.dlss_update_all(a.picked_games()), True))
        acts += [(t("lib.pick_driver"), self._goal_menu, False), (t("lib.pick_hide"), a.hide_picked, False),
                 (t("lib.pick_all"), self.pick_all, False)]
        sh.banner("picked", tn("lib.picked", len(picked)), acts, on_close=self.unpick)

    def _goal_menu(self) -> None:
        from .. import recipes
        a = self.app
        items = [(t_or("goal." + r.key, r.title), lambda r=r: a.drv_goal_many(a.picked_games(), r))
                 for r in recipes.RECIPES]
        items += [None, (t("drv.undo"), lambda: a.drv_undo_many(a.picked_games()))]
        self.shell.root.after(1, lambda: self._view_drop(items, len(items), top=self.c.canvasy(0) + T.px(8)))

    def hidden(self) -> None:
        self.shell.unbanner("picked")

    def back(self) -> bool:
        if self.app.picked:
            self.unpick()
            return True
        return False

    # ------------------------------------------------------------ hover
    def _select(self, i):
        if i is None or i >= len(self.cards):
            return
        if self.sel is not None and self.sel != i and self.sel < len(self.cards):
            self._heat(self.sel, 0.0)
        self.sel = i
        self.sel_key = self._key(self.cards[i]["g"])
        self._heat(i, 1.0)

    def _heat(self, i, to, ms=None):
        card = self.cards[i]
        items = card["items"]
        card["hot"] = to > 0
        if items is None:
            return
        key = str(card["g"].folder)
        k0 = self.heat.get(key, 0.0)
        c, a = self.c, self.app
        self._mark(card)
        picked = key in a.picked
        cov = card.get("cov")
        lit = a.cover_shade(cov, "hover") if cov and to and not card["dim"] else None

        def step(kk):
            h = k0 + (to - k0) * kk
            self.heat[key] = h
            if cov and not card["dim"]:
                c.itemconfigure(items["img"], image=lit if lit is not None and h > 0.5 else a.cover_shade(cov))
            c.itemconfigure(items["ring"], outline=T.AMBER if picked else mix(T.BG, T.AMBER, h) if h > 0.02 else "")
            c.itemconfigure(items["name"], fill=mix(T.INK, self.NAME_HOT, h))
        self.shell.motion.run(card["tag"], ms or (180 if to else 260), step)

    def _sweep(self):
        """The scanning line: a short bar travelling across, while scanning."""
        pad = T.px(44)
        span = self.width - 2 * pad - T.px(120)
        c = self.c

        def loop(k):
            try:
                x = pad + span * k
                y1 = c.coords(self._bar)[1]
                c.coords(self._bar, x, y1, x + T.px(120), y1 + T.px(2))
            except Exception:
                pass

        def again():
            if self.app.scanning and self.shell.page is self:
                self.shell.motion.run("sweep", 1400, loop, again)
        self.shell.motion.run("sweep", 1400, loop, again)

    # ------------------------------------------------------------ menus
    def scan_menu(self):
        a = self.app
        items = [(t("lib.menu_rescan"), lambda: a.scan()),
                 (t("lib.menu_full"), lambda: a.scan(full=True)),
                 (t("lib.menu_add"), a.pick_folder),
                 (t("lib.menu_search"), lambda: self.c.after(1, self.field.focus) if self.field else None)]
        # the number update all acts on, not the update tab's: a 'reinstall -
        # was DX11' card and a game with anti-cheat are on the tab, and update
        # all leaves both alone
        todo, _skipped = a.update_targets()
        if todo:
            items.append((t("lib.menu_update_all", n=len(todo)), a.update_all))
        x1, y1, x2, y2 = self.c.bbox(self.scan_btn.tag)
        self.kit.menu(x2 - T.px(380), y2 + T.px(4), items, opener=self.scan_btn.tag, width=T.px(380))

    def view_menu(self):
        a = self.app
        n = a.counts()
        cur = a.sort
        items = []
        for key, _label in SORTS:
            mark = ("  " + (t("lib.sort_desc") if a.sort_desc else t("lib.sort_asc"))) if key and key == cur else ""
            items.append((t("lib.sort", label=sort_word(key)) + mark, lambda key=key: a.set_sort(key)))
        items.append(None)
        for key, _label in ARCH:
            items.append((("\u2022 " if a.arch == key else "  ") + arch_word(key), lambda key=key: a.set_arch(key)))
        items.append(None)
        items.append(((t("lib.hidden_hide", n=n["hidden"]) if a.show_hidden else t("lib.hidden_show", n=n["hidden"])),
                      self._toggle_hidden))
        at_start = prefs.get("scan_on_start", True)
        items.append((("\u2022 " if at_start else "  ") + t("lib.scan_on_start"),
                      lambda: prefs.set_("scan_on_start", not at_start)))
        # the one setting that sends something (a game's name to Steam's
        # store search), so it says so where it is switched
        from .. import covers as _covers
        online = _covers.online()
        items.append((("\u2022 " if online else "  ") + t("lib.online_art"),
                      lambda: a.set_online_art(not online)))
        shared = bool(prefs.get("shared_results", True))
        items.append((("\u2022 " if shared else "  ") + t("lib.shared_results"),
                      lambda: a.set_shared_results(not shared)))
        size = str(prefs.get("card_size") or "medium")
        items.append(None)
        for key in self.SIZES:
            items.append((("\u2022 " if size == key else "  ") + t(f"lib.size_{key}"), lambda key=key: self._set_size(key)))
        items.append(None)
        hidden = self.shell.rail_hidden()
        shown = [t_or("nav." + p, p) for p in self.shell.HIDEABLE if p not in hidden]
        items.append((t("lib.sidebar", pages=", ".join(shown) if shown else t("lib.sidebar_none")),
                      lambda: self.shell.root.after(1, self.sidebar_menu)))
        self._view_drop(items, len(items))

    def sidebar_menu(self):
        """Which of remix and vr the bar shows (#293)."""
        sh = self.shell
        hidden = sh.rail_hidden()
        items = [(("\u2022 " if p not in hidden else "  ") + t("lib.in_sidebar", page=t_or("nav." + p, p)),
                  lambda p=p: sh.set_rail_hidden(p, p not in hidden))
                 for p in sh.HIDEABLE]
        self._view_drop(items, len(items))

    def _set_size(self, key: str) -> None:
        prefs.set_("card_size", key)
        self.app.refresh("library", soft=True)

    def _view_drop(self, items, rows, top=None):
        """A menu under "view", as wide as its longest row in this language."""
        w = max([T.px(400)] + [T.width(i[0], T.mono(10)) + T.px(48) for i in items if i])
        self.kit.menu(self.c.canvasx(self.c.winfo_width()) - T.px(44) - w, T.px(144) if top is None else top, items,
                      width=w, max_rows=rows)

    def _toggle_hidden(self):
        self.app.show_hidden = not self.app.show_hidden
        self.app.refresh("library")

    def _card_menu(self, e, g):
        a = self.app
        hid = str(g.folder) in a.hidden()
        # One way out of the list. A game added by hand leaves the list of
        # added folders; a scanned one would come back with the next scan, so
        # removing it hides it, and the label says so. Nothing on disk moves.
        if hid:
            out = (t("lib.card_unhide"), lambda: a.set_hidden(g, False))
        elif a.added_by_hand(g):
            out = (t("lib.card_remove"), lambda: a.remove_game(g))
        else:
            out = (t("lib.card_hide"), lambda: a.remove_game(g))
        i = next((n for n, card in enumerate(self.cards) if card["g"] is g), None)
        items = [(t("lib.card_open"), lambda: a.open_game(g)),
                 (t("lib.card_unpick") if str(g.folder) in a.picked else t("lib.card_pick"), lambda: self._pick(i)), out,
                 (t("lib.card_folder"), lambda: __import__("webbrowser").open(str(g.install_dir))),
                 None,
                 # the dialog opens after the click, never inside it
                 (t("lib.card_rename"), lambda: self.c.after(1, lambda: self.rename(g)))]
        if a.renamed(g):
            items.append((t("lib.card_name_back"), lambda: a.rename_game(g, "")))
        items += a.picture_items(g)
        if getattr(g, "installed", False):
            # the install comes out from here too, without opening the game's
            # settings (#259). "uninstall" alone, in a menu whose other entries
            # act on the game, reads as uninstalling the game.
            items += [None, (t("lib.card_uninstall"), lambda: (a.open_game(g),
                                                               self.shell.root.after(1, a.uninstall)))]
        # as wide as its longest row: Russian and Spanish rows ran past 300 px
        w = max([T.px(300)] + [T.width(i[0], T.mono(10)) + T.px(48) for i in items if i])
        self.kit.menu(self.c.canvasx(e.x), self.c.canvasy(e.y), items, width=w)

    def rename(self, g) -> None:
        """Ask for the name this tool shows for a game."""
        a = self.app
        name = self.shell.ask_text(t("lib.rename_title", game=a.shown_name(g)),
                                   t("lib.rename_body", original=g.name), a.shown_name(g))
        if name is not None:
            a.rename_game(g, name)

    # ------------------------------------------------------------ keys and search
    def _typed(self, text):
        self.app.query = text
        self.sel = self.sel_key = None
        if getattr(self, "_typed_job", None):
            self.c.after_cancel(self._typed_job)
        self._typed_job = self.c.after(120, lambda: self.app.refresh("library", soft=True))

    def _first(self):
        if self.cards:
            self.c.focus_set()
            self._select(0)

    def _reset_view(self):
        a = self.app
        a.filter, a.arch, a.show_hidden = "all", "all", False
        if self.field:
            self.field.reset()
        a.query = ""
        a.refresh("library")

    def key(self, e) -> bool:
        if self.kit.top() is not None:
            return False
        ks = e.keysym
        if ks in ("Left", "Right", "Up", "Down") and self.cards:
            d = {"Left": -1, "Right": 1, "Up": -self.cols, "Down": self.cols}[ks]
            i = 0 if self.sel is None else max(0, min(len(self.cards) - 1, self.sel + d))
            self._select(i)
            self._scroll_to_card(i)
            return True
        if ks == "Return" and self.sel is not None and self.sel < len(self.cards):
            self.app.open_game(self.cards[self.sel]["g"])
            return True
        # the right-click menu from the keyboard: Shift+F10 or the Menu key
        if (ks == "App" or (ks == "F10" and e.state & 0x1)) and self.cards:
            i = self.sel if self.sel is not None and self.sel < len(self.cards) else 0
            self._select(i)
            self._scroll_to_card(i)
            card = self.cards[i]
            self._card_menu(SimpleNamespace(x=card["x"] - self.c.canvasx(0) + T.px(24),
                                            y=card["y"] - self.c.canvasy(0) + T.px(24)), card["g"])
            return True
        if ks == "space" and self.sel is not None and self.sel < len(self.cards) and e.state & 0x4:
            self._pick(self.sel)
            return True
        if (e.state & 0x4) and ks.lower() == "a":
            self.pick_all()
            return True
        if (e.state & 0x4) and ks.lower() == "f":
            self.field.focus()
            return True
        # 'add a game' from the keyboard; the folder dialog opens after the
        # key, not inside its handler
        if (e.state & 0x4) and ks.lower() == "o":
            self.c.after(1, self.app.pick_folder)
            return True
        if e.char and e.char.isprintable() and not (e.state & 0x4) and self.field:
            self.field.focus(append=e.char)
            return True
        return False

    def _scroll_to_card(self, i):
        c, card = self.c, self.cards[i]
        y1, y2 = card["y"], card["y"] + card["h"] + self.TAG_H
        top, bottom = c.canvasy(0), c.canvasy(c.winfo_height())
        if y1 < top + T.px(20) or y2 > bottom - T.px(20):
            self.shell.scroll_to(max(0, y1 - T.px(160)))

    def shown(self) -> None:
        self._pick_bar()
