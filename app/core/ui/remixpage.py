"""The RTX Remix page: which of your games have a mod, and the rest of them.

A few Remix builds carry DLSS 5 inside their own renderer; this tool
switches it on. Where a project publishes a complete install and the game is
in the library, the mod is fetched and put in from here.
"""
from __future__ import annotations

import threading
import webbrowser

from .. import anticheat, gamelock, installer, ledger, log, net, remixdl, remixlist
from ..i18n import t, t_or, tn
from . import theme as T
from .shell import Page, LiveText

# self.state holds these English words (compared below and by the checks);
# they are translated only where they are drawn
STATE_KEYS = {"download & install": "remix.download_install", "working...": "remix.working",
              "retry": "remix.retry"}


class RemixPage(Page):
    name = "remix"
    rail = 2

    def __init__(self, shell, app):
        super().__init__(shell)
        self.app = app
        self.busy_mod = None
        self.state: dict[str, tuple[str, str]] = {}      # mod url -> (label, colour)
        self._dropped: str | None = None                # the mod url a removal is running for
        self._ours: dict[str, bool] = {}                # game folder -> a mod this tool wrote is in it

    def refresh(self) -> int:
        self.shell.redraw()
        return self.shell.page_h

    def shown(self) -> None:
        """Which owned games already have a mod in - a folder walk, so on a worker."""
        a = self.app
        self._tries = 0
        owned = [(g, m) for g, m in remixlist.for_library(a.all_games)]

        def work():
            from .. import remix
            have = {}
            ours = {}
            for g, m in owned:
                try:
                    have[m.url] = bool(remix.is_remix_game(g.install_dir))
                except Exception:
                    have[m.url] = False
                try:
                    # the record beside the mod, read here and not in draw():
                    # a file read per row per frame is what made the library
                    # stutter when it was done that way
                    ours[str(g.install_dir)] = bool(remixdl.installed(g.install_dir))
                except Exception:
                    ours[str(g.install_dir)] = False
            a.q.put(("remixhave", (have, ours)))
        threading.Thread(target=work, daemon=True).start()

    def got_have(self, payload) -> None:
        have, ours = payload if isinstance(payload, tuple) else (payload, {})
        self._ours = ours
        for url, present in have.items():
            if present and self.state.get(url, ("",))[0] != "working...":
                self.state[url] = ("already in", T.MUTED)
        if self.shell.page is self:
            self.shell.redraw()

    def draw(self, width: int) -> int:
        a, c, k = self.app, self.c, self.kit
        pad = T.px(44)
        tags = ("page",)
        w = width - 2 * pad
        # the same header as the library: a title, one muted line under it
        c.create_text(pad, T.px(52), text=t("title.remix"), font=T.display(34), fill=T.TEXT, anchor="w", tags=tags)
        y = T.px(130) + self.under_title(t("page.remix_sub"), pad + T.px(2), T.px(90), w)
        how = c.create_text(pad, y, text=t("remix.how"), font=T.mono(9), fill=T.DIM, anchor="nw", width=w,
                            tags=tags)
        box = c.bbox(how)
        y += (box[3] - box[1] if box else T.px(16)) + T.px(30)
        owned = remixlist.for_library(a.all_games)
        seen = set()
        mine = []
        for g, m in owned:
            if id(m) not in seen:
                seen.add(id(m))
                mine.append((g, m))
        self._waiting = False
        if mine:
            y = self._heading(t("remix.in_library"), pad, y, w, len(mine))
            for g, m in mine:
                y = self._owned(g, m, pad, y, w)
        elif not a.have_library():
            c.create_text(pad, y + T.px(6), text=t("page.remix_scan_first"),
                          font=T.mono(9), fill=T.DIM, anchor="w", tags=tags)
            y += T.px(40)
        y = self._heading(t("remix.built_in"), pad, y + T.px(12), w)
        y = self._tiles(list(remixlist.BUILT_IN), pad, y, w)
        y = self._heading(t("remix.community"), pad, y + T.px(12), w)
        y = self._tiles([m for m in remixlist.MODS if id(m) not in seen], pad, y, w)
        y += T.px(18)
        x = pad
        more = t("page.remix_more")
        c.create_text(x, y, text=more, font=T.mono(9), fill=T.DIM, anchor="w", tags=tags)
        x += T.width(more, T.mono(9)) + T.px(22)
        for key, url in remixlist.MORE:
            tag, wid = k.link(x, y, t(key), lambda u=url: webbrowser.open(u), glyph="link", colour=T.AMBER, tags=tags)
            if x > pad and x + wid > pad + w:
                c.move(tag, pad - x, T.px(26))
                x, y = pad, y + T.px(26)
            x += wid + T.px(28)
        if not self._waiting:
            # every cover is in: the next wait (a rescan, new games) gets its
            # own 20 tries - the count never went back and later ones had none
            self._tries = 0
        elif getattr(self, "_tries", 0) < 20:
            # a cover is still being read: draw again once it has landed
            self._tries = getattr(self, "_tries", 0) + 1
            c.after(500, lambda: self.shell.page is self and self.shell.redraw())
        return y + T.px(60)

    def _heading(self, text, x, y, w, count=None):
        c = self.c
        f = T.mono(9, True)
        c.create_text(x, y, text=text, font=f, fill=T.MUTED, anchor="w", tags=("page",))
        tx = x + T.width(text, f)
        if count is not None:
            c.create_text(tx + T.px(10), y, text=str(count), font=f, fill=T.AMBER, anchor="w", tags=("page",))
            tx += T.px(10) + T.width(str(count), f)
        c.create_line(tx + T.px(14), y, x + w, y, fill=T.LINE, tags=("page",))
        return y + T.px(26)

    @staticmethod
    def said(m) -> tuple[str, str]:
        """(what it is, the note about it). The list is English; a project's
        own name has no key and stays."""
        return t_or("remix.mod." + m.key, m.mod), t_or("remix.note." + m.key, m.note)

    def _owned(self, g, m, x, y, w):
        """A game of yours that has a mod: its cover, what the mod is, and the one thing to do."""
        a, c, k = self.app, self.c, self.kit
        tags = ("page",)
        cw, ch = T.px(76), T.px(114)
        h = ch + T.px(20)
        c.create_polygon(T.tag_points(x, y, x + w, y + h, T.px(12)), fill=T.SURF, outline=T.LINE, tags=tags)
        cov = a.cover(g, cw, ch)
        if cov and cov.get("kind") == "cover" and cov.get("levels"):
            c.create_image(x + T.px(18), y + T.px(10), image=cov["levels"][-1], anchor="nw", tags=tags)
        else:
            if cov is None:
                self._waiting = True
            c.create_rectangle(x + T.px(18), y + T.px(10), x + T.px(18) + cw, y + T.px(10) + ch, fill=T.SURF2,
                               outline="", tags=tags)
        tx = x + T.px(18) + cw + T.px(22)
        right = x + w - T.px(18)
        room = right - T.px(280) - tx
        c.create_text(tx, y + T.px(34), text=T.fit(g.name, T.mono(12, True), room), font=T.mono(12, True),
                      fill=T.TEXT, anchor="w", tags=tags)
        mod, note = self.said(m)
        c.create_text(tx, y + T.px(60), text=T.fit(mod, T.mono(9), room), font=T.mono(9), fill=T.MUTED, anchor="w",
                      tags=tags)
        if note:
            c.create_text(tx, y + T.px(84), text=T.fit(note, T.mono(9), room), font=T.mono(9), fill=T.DIM,
                          anchor="w", tags=tags)
        tag, wid = k.link(right, y + h - T.px(24), t("remix.open_page"), lambda u=m.url: webbrowser.open(u), glyph="link",
                          colour=T.MUTED, anchor="e", tags=tags)
        by = y + T.px(22)
        if m.installable:
            label, colour = self.state.get(m.url, ("download & install", T.OK))
            if label in ("already in", "installed"):
                k.glyph(right - T.px(150), by + T.px(17), "check", T.OK, 11, anchor="w", tags=tags)
                c.create_text(right - T.px(126), by + T.px(17), text=t("remix.mod_in"), font=T.mono(10), fill=T.OK,
                              anchor="w", tags=tags)
                # only a mod THIS tool wrote can be taken back out: the record
                # beside it says which files were written and what they replaced
                if getattr(self, "_ours", {}).get(str(g.install_dir)):
                    k.link(right - T.px(150), by + T.px(46), t("btn.remove"), lambda mm=m, gg=g: self.drop(mm, gg),
                           glyph="trash", colour=T.WARN, hot=T.TEXT, tags=tags,
                           tip=t("remix.remove_tip"))
            else:
                k.button(right - T.px(260), by, T.px(260), t(STATE_KEYS[label]) if label in STATE_KEYS else label,
                         lambda mm=m, gg=g: self.fetch(mm, gg),
                         glyph="download", kind="primary" if label == "download & install" else "secondary",
                         h=T.px(38), tags=tags, size=10, enabled=self.busy_mod is None)
        else:
            c.create_text(right, by + T.px(17), text=t("remix.from_page"), font=T.mono(9), fill=T.DIM,
                          anchor="e", tags=tags)
        return y + h + T.px(12)

    def _tiles(self, mods, x, y, w):
        """Every other project as a tile; the whole tile opens its page."""
        c, k = self.c, self.kit
        if not mods:
            return y
        cols = max(1, min(3, int((w + T.px(14)) // T.px(380))))
        gap = T.px(14)
        tw = (w - gap * (cols - 1)) / cols
        th = T.px(84)
        for i, m in enumerate(mods):
            col, row = i % cols, i // cols
            tx, ty = x + col * (tw + gap), y + row * (th + gap)
            tag = k.uid("mod")
            tags = ("page", tag)
            box = c.create_polygon(T.tag_points(tx, ty, tx + tw, ty + th, T.px(10)), fill=T.SURF, outline=T.LINE, tags=tags)
            name = c.create_text(tx + T.px(18), ty + T.px(24), text=T.fit(m.game, T.mono(10, True), tw - T.px(56)),
                                 font=T.mono(10, True), fill=T.TEXT, anchor="w", tags=tags)
            mod, note = self.said(m)
            c.create_text(tx + T.px(18), ty + T.px(46), text=T.fit(mod, T.mono(9), tw - T.px(36)), font=T.mono(9),
                          fill=T.MUTED, anchor="w", tags=tags)
            said = T.fit(note, T.mono(8), tw - T.px(36))
            if note:
                c.create_text(tx + T.px(18), ty + T.px(66), text=said, font=T.mono(8), fill=T.DIM, anchor="w", tags=tags)
            arrow = k.glyph(tx + tw - T.px(22), ty + T.px(24), "link", T.DIM, 10, tags=tags)
            k.registry[tag] = ("link", m.game)
            k.hover(tag, lambda b=box, n=name, ar=arrow: (c.itemconfigure(b, fill=T.SURF2),
                                                          c.itemconfigure(ar, fill=T.AMBER)),
                    lambda b=box, n=name, ar=arrow: (c.itemconfigure(b, fill=T.SURF),
                                                     c.itemconfigure(ar, fill=T.DIM)))
            k.tip(tag, t("remix.tile_tip") if said == note else f"{note}\n\n{t('remix.tile_tip')}")
            k.on_click(tag, lambda u=m.url: webbrowser.open(u))
        rows = (len(mods) + cols - 1) // cols
        return y + rows * (th + gap) + T.px(8)

    def _may_write(self, game) -> bool:
        """What every other write into a game is stopped or asked for: the game
        is running, or an anti-cheat reads its folder."""
        try:
            installer.refuse_running(game, t("remix.running_why"))
        except installer.InstallError as e:
            self.shell.error(t("title.remix"), str(e))
            return False
        found = anticheat.of_game(game)
        if found.present:
            title, body = (t("ask.anticheat.title", anticheat=found.summary),
                           f"{found.found}.\n\n" + t("ask.anticheat.body"))
        elif found.unknown:
            title, body = t("ask.unread.title"), t("ask.unread.body", why=found.unknown)
        else:
            return True
        return bool(self.shell.ask(title, body, t("btn.go_on_anyway"), t("btn.cancel"), danger=True))

    def fetch(self, mod, game):
        if self.busy_mod is not None:
            return
        a = self.app
        if a.busy:
            # an install, uninstall or DLSS update is writing somewhere; a mod
            # unpacked into the same folder meanwhile races it
            self.shell.info(t("title.remix"), t("ask.wait_job"))
            return
        if not self._may_write(game) or a.busy or self.busy_mod is not None:    # a question pumps events
            return
        self.busy_mod = mod
        self.state[mod.url] = ("working...", T.AMBER)
        a.busy, a.action = True, "remix"
        a.job_game = game
        self.shell.redraw()
        said = {"pct": -1, "at": 0.0}

        def prog(done, total):
            """Two shapes reach here: (bytes, bytes) from the download, and
            (percent, "unpacking i/n") from remixdl while it unpacks. The second
            raised TypeError on the first file and the install stopped with
            its files in the folder and no record of them.

            One line per 5 percent, not one per 256 KB chunk."""
            import time as _time
            if isinstance(total, str):
                pct, text = int(done or 0), f"{mod.game}: {total}"
            else:
                pct = int(done * 100 / total) if total else 0
                text = f"{mod.game}: {pct}%  {net.human(done)} / {net.human(total)}"
            now = _time.monotonic()
            if pct == said["pct"] or (pct < 100 and pct - said["pct"] < 5 and now - said["at"] < 2.0):
                return
            said["pct"], said["at"] = pct, now
            a.q.put(("log", (text, "")))

        def work():
            try:
                written = remixdl.install(mod.url, game.install_dir,
                                          log=lambda t: a.q.put(("log", (t.strip(), ""))), progress=prog)
                ledger.note("install", game.name, f"RTX Remix mod installed ({mod.mod})", game.exe or game.folder)
                a.q.put(("log", (f"{mod.game}: installed, {len(written)} files", "ok")))
                a.q.put(("remixed", (mod, True, LiveText(lambda: tn("remix.installed", len(written), game=mod.game)))))
            except (remixdl.NotAModError, *gamelock.REFUSALS) as e:
                a.q.put(("remixed", (mod, False, f"{mod.game}: {e}")))
            except Exception as e:
                log.exception("fetching a remix mod")
                a.q.put(("remixed", (mod, False, f"{mod.game}: {type(e).__name__}: {e}")))
        threading.Thread(target=work, daemon=True).start()

    def drop(self, mod, game):
        """Take a mod this tool installed back out of the game folder."""
        if self.busy_mod is not None:
            return
        a = self.app
        if a.busy:
            self.shell.info(t("title.remix"), t("ask.wait_job"))
            return
        try:
            installer.refuse_running(game, t("remix.running_why"))
        except installer.InstallError as e:
            self.shell.error(t("title.remix"), str(e))
            return
        rec = remixdl.installed(game.install_dir)
        n = len(rec.get("files") or []) if rec else 0
        if not self.shell.ask(t("ask.remove_mod.title"), tn("remix.remove_ask", n, mod=mod.mod, game=game.name),
                              t("btn.remove"), t("btn.keep"), danger=True):
            return
        if a.busy or self.busy_mod is not None:
            return
        self.busy_mod = mod
        self._dropped = mod.url
        self.state[mod.url] = ("working...", T.AMBER)
        a.busy, a.action = True, "remix"
        a.job_game = game
        self.shell.redraw()

        def work():
            try:
                gone = remixdl.remove(game.install_dir, log=lambda t: a.q.put(("log", (t.strip(), ""))))
                ledger.note("undo", game.name, "RTX Remix mod removed", game.exe or game.folder)
                a.q.put(("log", (f"{mod.game}: the mod is out, {len(gone)} files", "ok")))
                a.q.put(("remixed", (mod, True, LiveText(lambda: tn("remix.removed", len(gone), game=mod.game)))))
            except (remixdl.NotAModError, *gamelock.REFUSALS) as e:
                a.q.put(("remixed", (mod, False, f"{mod.game}: {e}")))
            except Exception as e:
                log.exception("removing a remix mod")
                a.q.put(("remixed", (mod, False, f"{mod.game}: {type(e).__name__}: {e}")))
        threading.Thread(target=work, daemon=True).start()

    def mod_removed(self, game) -> None:
        """My PC took a mod out: its row offers the install again."""
        self._ours = {k: v for k, v in self._ours.items() if k != str(game.install_dir)}
        for g, m in remixlist.for_library(self.app.all_games):
            if g is game or str(g.install_dir) == str(game.install_dir):
                self.state.pop(m.url, None)

    def done(self, payload):
        mod, ok, text = payload
        self.busy_mod = None
        a = self.app
        if getattr(a, "action", "") == "remix":
            a.busy, a.action = False, ""
            a.job_game = None
        # getattr: a page built without __init__ (a check does exactly
        # that) must still be able to finish a job rather than raise
        if getattr(self, "_dropped", None) == mod.url:
            # a removal, not an install. Taken out, the row offers the install
            # again; half out, it must not offer "retry", which downloads the
            # mod and writes it over what is still there.
            if ok:
                self.state.pop(mod.url, None)
            else:
                self.state[mod.url] = ("already in", T.MUTED)
        else:
            self.state[mod.url] = ("installed" if ok else "retry", T.OK if ok else T.WARN)
        self._dropped = None
        if not ok:
            self.app.write(text, "err")         # what went well is in the log already
        self.shell.status(text)
        if self.shell.page is self:
            self.shell.redraw()
