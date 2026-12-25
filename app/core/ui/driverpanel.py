"""The "driver & windows" tab of a game: NVIDIA's settings for it and
Windows' own, on one screen, with four one-click goals above them.

Nothing here touches the game folder. A control shows what is in force now;
one this tool changed is drawn in the accent, and a note under it names a
value that comes from somewhere else (NVIDIA's profile, or the settings for
every program), so "default" never hides what the game really gets.
"""
from __future__ import annotations

from .. import gpu, nvprofile, recipes, tweaks
from ..i18n import t, t_or, tn
from . import theme as T
from .ctl_pc import choice_label, option_title
from .parts import heading


def why_not(item, sm, driver) -> str:
    """nvprofile.why_not in the window's language."""
    if not nvprofile.why_not(item, sm, driver):
        return ""
    if item.sm and sm is not None and sm < item.sm:
        return {75: t("drv.needs_rtx"), 86: t("drv.needs_rtx_from", n=30), 89: t("drv.needs_rtx_from", n=40),
                120: t("drv.needs_rtx_50")}.get(item.sm) or t("drv.needs_newer")
    return t("drv.needs_driver", version=item.driver)


class DriverPanel:
    def __init__(self, page):
        self.page = page
        self.show_all = False       # also draw what this game or card cannot use

    # ------------------------------------------------------------ drawing
    def draw(self, x, y, w, accent) -> int:
        page = self.page
        a, c, k = page.app, page.c, page.kit
        g = a.game
        tags = ("page",)
        view = a.drv_view(g)
        if not g.exe:
            c.create_text(x, y, text=t("drv.no_exe"), font=T.mono(10), fill=T.MUTED, anchor="w", tags=tags)
            return y + T.px(40)
        if view is None:
            c.create_text(x, y, text=t("drv.reading"), font=T.mono(10), fill=T.MUTED, anchor="w", tags=tags)
            return y + T.px(40)
        free = not a.drv_writing
        ours = self._ours(view)
        nv = view["nv"]
        undo = (t("drv.undo"), lambda: a.drv_undo(g) if free else None, "back", t("drv.undo_tip")) if ours else None
        note = ""
        if nv is not None:
            note = t("drv.profile", name=nv.profile) if nv.profile else t("drv.no_profile")
            if nv.shared:
                note += "  \u00b7  " + tn("drv.shared", nv.shared)
        y = heading(k, x, y, w, t("drv.title"), note=note, link=undo, first=True)
        if nv is None:
            y = self._line(x, y, w, t("drv.unavailable", why=view["why"]), T.AMBER)
        else:
            if nv.lost and any(nv.states[key].ours is False for key in nv.lost):
                y = page._offer_box(tn("drv.lost", len(nv.lost)), t("btn.write_again"),
                                    lambda: a.drv_reapply(g), "refresh", x, y, page.width, accent)
            y = self._goals(g, x, y, w, accent, free)
            y = self._options(g, nv, x, y, w, accent, free)
        y = heading(k, x, y + T.px(6), w, t("drv.windows"),
                    link=(t("drv.windows_page"), lambda: a.pc_open(tweaks.GRAPHICS_PAGE), "link"))
        y = self._windows(g, view["win"], x, y, w, accent, free)
        return self._line(x, y + T.px(2), w, t("drv.next_start"), T.DIM)

    @staticmethod
    def in_force(view) -> list[tuple[str, str]]:
        """[(words, colour)]: every setting that is not the default here."""
        nv = view["nv"]
        out = []
        for options, states in ((nvprofile.OPTIONS, nv.states if nv is not None else {}), (tweaks.OPTIONS, view["win"])):
            for o in options:
                s = states.get(o.key)
                if s is not None and s.choice != "default":
                    out.append((f"{option_title(o)}: {choice_label(o, s.choice)}", T.AMBER if s.ours else T.MUTED))
        return out

    @staticmethod
    def _ours(view) -> bool:
        states = list(view["win"].values()) + (list(view["nv"].states.values()) if view["nv"] is not None else [])
        return any(s.ours for s in states)

    def _line(self, x, y, w, text, colour) -> int:
        c = self.page.c
        item = c.create_text(x, y - T.px(8), text=text, font=T.mono(9), fill=colour, anchor="nw", width=w,
                             tags=("page",))
        return c.bbox(item)[3] + T.px(16)

    @staticmethod
    def _grid(w) -> tuple[int, int, float]:
        cols = 3 if w >= T.px(1000) else 2 if w >= T.px(620) else 1
        gap = T.px(28)
        return cols, gap, (w - gap * (cols - 1)) / cols

    # ------------------------------------------------------------ goals
    def _goals(self, g, x, y, w, accent, free) -> int:
        """Four plates; the one whose settings are all in force is marked."""
        a, c, k = self.page.app, self.page.c, self.page.kit
        goals = a.drv_goals(g)
        if not goals:
            return y
        cols = len(goals) if w >= T.px(230) * len(goals) else 2 if w >= T.px(460) else 1
        gap = T.px(12)
        cw = (w - gap * (cols - 1)) / cols
        pad = T.px(14)
        helps = [c.create_text(0, 0, text=t_or(f"goal.{r.key}.hint", r.help), font=T.mono(9), fill=T.MUTED,
                               anchor="nw", width=cw - 2 * pad, tags=("page",)) for r, _want, _on in goals]
        h = max(c.bbox(i)[3] - c.bbox(i)[1] for i in helps) + T.px(62)
        for i, ((recipe, want, on), text) in enumerate(zip(goals, helps)):
            row, col = divmod(i, cols)
            gx, gy = x + col * (cw + gap), y + row * (h + gap)
            tag = k.uid("goal")
            title = t_or("goal." + recipe.key, recipe.title)
            k.registry[tag] = ("goal", title)
            tags = ("page", tag)
            plate = c.create_polygon(T.tag_points(gx, gy, gx + cw, gy + h, T.px(10)), fill=T.SURF,
                                     outline=accent if on else T.LINE, tags=tags)
            c.create_text(gx + pad, gy + T.px(22), text=title, font=T.mono(11, True),
                          fill=accent if on else T.TEXT if free else T.DIM, anchor="w", tags=tags)
            if on:
                k.glyph(gx + cw - T.px(20), gy + T.px(22), "check", accent, 11, tags=tags)
            c.coords(text, gx + pad, gy + T.px(42))
            c.addtag_withtag(tag, text)
            c.tag_raise(text, plate)
            if free and not on:
                k.hover(tag, lambda p=plate: c.itemconfigure(p, fill=T.SURF2),
                        lambda p=plate: c.itemconfigure(p, fill=T.SURF))
                k.on_click(tag, lambda r=recipe, v=want: a.drv_goal(g, r, v))
            said = "\n".join(f"{option_title(nvprofile.BY_KEY[key])}: {choice_label(nvprofile.BY_KEY[key], v)}"
                             for key, v in want.items())
            k.tip(tag, said)
        rows = (len(goals) + cols - 1) // cols
        return y + rows * (h + gap) + T.px(14)

    # ------------------------------------------------------------ driver
    def _options(self, g, nv, x, y, w, accent, free) -> int:
        k, c = self.page.kit, self.page.c
        sm, driver = gpu.detect()[1], gpu.driver_version()
        left = 0
        groups: dict[str, list] = {}
        for option in nvprofile.OPTIONS:
            state = nv.states[option.key]
            why = why_not(option, sm, driver) or (
                "" if nvprofile.for_api(option, g.api) else t("drv.not_api", api=T.api_name(g.api)))
            # a setting that is in force is shown even where it does nothing
            if why and state.choice == nvprofile.DEFAULT and not self.show_all:
                left += 1
                continue
            groups.setdefault(option.group, []).append((option, state, why))
        for group, rows in groups.items():
            slug = group.lower().replace(" ", "_")
            c.create_text(x, y, text=t_or("drv.group." + slug, group), font=T.mono(10, True), fill=T.MUTED,
                          anchor="w", tags=("page",))
            y = self._rows(x, y + T.px(26), w, rows, lambda o, s, why, cx, cy, cw: self._option(
                g, o, s, why, cx, cy, cw, accent, free, sm, driver))
        if left or self.show_all:
            words = t("drv.hide_rest") if self.show_all else tn("drv.show_rest", left)
            k.link(x, y, words, self._toggle_all, glyph="up" if self.show_all else "down", colour=T.DIM,
                   tags=("page",))
            y += T.px(34)
        return y

    def _toggle_all(self) -> None:
        self.show_all = not self.show_all
        self.page.app.refresh("game", soft=True)

    def _rows(self, x, y, w, rows, draw) -> int:
        cols, gap, cw = self._grid(w)
        high = 0
        for i, row in enumerate(rows):
            col = i % cols
            if col == 0 and i:
                y += high
                high = 0
            high = max(high, draw(*row, x + col * (cw + gap), y, cw))
        return y + high + T.px(10)

    def _option(self, g, option, state, why, x, y, w, accent, free, sm, driver) -> int:
        a = self.page.app
        now = state.choice
        elsewhere = state.nvidia or state.everywhere
        elsewhere = t("drv.own_value") if elsewhere == "custom" else elsewhere and choice_label(option, elsewhere)
        note = why
        if not note and now == nvprofile.DEFAULT and elsewhere:
            note = t("drv.by_nvidia", value=elsewhere) if state.nvidia else t("drv.by_global", value=elsewhere)
        words = [(nvprofile.DEFAULT, t("drv.default"))]
        if option.number:
            low, high = option.number
            hz = recipes.monitor_hz()
            values = [30, 60, 90, 120] if option.key == "fps_cap" else [15, 30, 60]
            if option.key == "fps_cap":
                words.append((str(recipes.cap_for(hz)), t("drv.cap_for", n=recipes.cap_for(hz), hz=hz)))
            words += [(str(v), f"{v} fps") for v in values if low <= v <= high and str(v) != words[-1][0]]
            if now not in [v for v, _l in words]:
                words.append((now, choice_label(option, now)))
            words.append(("?", t("drv.other_number")))
        else:
            words += [(ch.key, choice_label(option, ch.key)) for ch in option.choices
                      if not nvprofile.why_not(ch, sm, driver)]
            if now == "custom":
                words.append(("custom", t("drv.custom")))
        if len(option.choices) == 1 and not option.number and len(words) == 2 and now != "custom":
            return self._switch(option, now, note, state, x, y, w, accent, free and not why,
                                lambda on: a.drv_set(g, option.key, words[1][0] if on else nvprofile.DEFAULT))

        def pick(v):
            if v == "?":
                a.drv_ask_number(g, option.key)
            elif v not in ("custom", now):
                a.drv_set(g, option.key, v)
        return self._choice(option, now, words, note, state, x, y, w, accent,
                            free and (not why or now != nvprofile.DEFAULT), pick)

    # ------------------------------------------------------------ windows
    def _windows(self, g, states, x, y, w, accent, free) -> int:
        a = self.page.app

        def draw(option, state, cx, cy, cw):
            words = [(tweaks.DEFAULT, choice_label(option, tweaks.DEFAULT))]
            words += [(ch.key, choice_label(option, ch.key)) for ch in option.choices]
            if state.choice == "custom":
                words.append(("custom", t("drv.custom")))

            def pick(v):
                if v not in ("custom", state.choice):
                    a.win_set(g, option.key, v)
            return self._choice(option, state.choice, words, state.blocked, state, cx, cy, cw, accent,
                                free and not state.blocked, pick)
        return self._rows(x, y + T.px(4), w, [(o, states[o.key]) for o in tweaks.OPTIONS if o.key in states], draw)

    # ------------------------------------------------------------ controls
    def _help(self, option) -> str:
        return t_or(f"drv.{option.key}.hint", option.help)

    def _choice(self, option, now, words, note, state, x, y, w, accent, enabled, pick) -> int:
        k = self.page.kit
        k.dropdown(x, y, w, now, words, pick, label=option_title(option), tags=("page",), enabled=enabled,
                   changed=state.ours, accent=accent, tip=self._help(option))
        return T.px(74) + self._note(note, x, y + T.px(68), w)

    def _switch(self, option, now, note, state, x, y, w, accent, enabled, flip) -> int:
        k = self.page.kit
        tg = k.toggle(x, y + T.px(35), option_title(option), now != "default", flip, tags=("page",),
                      enabled=enabled, accent=accent if state.ours else T.MUTED, tip=self._help(option), width=w)
        return max(T.px(74), tg.bottom - y + T.px(18)) + self._note(note, x, tg.bottom + T.px(14), w)

    def _note(self, note, x, y, w) -> int:
        if not note:
            return 0
        self.page.c.create_text(x, y, text=T.fit(note, T.mono(8), w), font=T.mono(8), fill=T.MUTED, anchor="w",
                                tags=("page",))
        return T.px(18)
