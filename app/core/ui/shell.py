"""The window around the pages: the ruler bar, scrolling content, banner, log drawer,
status line, toasts and dialogs.

Pages are objects with `draw(width)`; the shell calls it on show and again
when the window is resized, so every page is a function of its state and
never a pile of widgets that drift out of step with it.

Order of closing, everywhere: an open menu or panel (the kit's layers), then
the log drawer, then the page's own back. Esc walks that order one step per
press; the bar and the back arrow jump over it.
"""
from __future__ import annotations

import functools
import re
import time
import tkinter as tk
import tkinter.font as tkfont
from types import SimpleNamespace

from .. import log, prefs, systools
from . import theme as T
from . import win
from ..i18n import t, t_in
from .kit import Kit, Layer
from .motion import Motion, mix

TITLE = "DLSS 5 AIO"


class LiveText(str):
    """Words that can be said again once the language has changed:
    `LiveText(lambda: t("status.ready"))`. A plain string to everything else."""

    def __new__(cls, words):
        made = super().__new__(cls, words())
        made.words = words
        return made


def again(text):
    """The same words in the language the window has now."""
    return LiveText(text.words) if isinstance(text, LiveText) else text


@functools.lru_cache(maxsize=None)
def _shape(key: str) -> re.Pattern:
    parts = re.split(r"\{(\w+)\}", t_in("en", key))
    return re.compile("".join(f"(?P<{x}>.+?)" if i % 2 else re.escape(x) for i, x in enumerate(parts)), re.S)


def from_engine(text: str, keys) -> str:
    """A line the engine prints, in the window's language: the first of `keys`
    whose English text it is. A line none of them knows stays as it came."""
    for key in keys:
        hit = _shape(key).fullmatch(str(text))
        if hit:
            return t(key, **hit.groupdict())
    return text


class Page:
    """Base for a page: `draw` from state, `back` for Esc/Backspace."""
    name = ""
    rail = 0                       # which rail item lights up

    def __init__(self, shell: "Shell"):
        self.shell = shell
        self.kit = shell.kit
        self.c = shell.content

    def draw(self, width: int) -> int:
        """Draw at this width; return the content height."""
        return 0

    def under_title(self, text: str, x: int, y: int, room: int) -> int:
        """The muted line under a page's title, in as many lines as it needs;
        how far that moves the rest of the page down."""
        lines = T.wrap(text, T.mono(10), room, 3)
        for i, line in enumerate(lines):
            self.c.create_text(x, y + i * T.px(20), text=line, font=T.mono(10), fill=T.MUTED, anchor="w",
                               tags=("page",))
        return T.px(20) * (len(lines) - 1)

    def shown(self) -> None:
        pass

    def hidden(self) -> None:
        pass

    def back(self) -> bool:
        return False

    def scrolled(self) -> None:
        """The view moved, or changed its height."""

    def key(self, e) -> bool:
        return False


_GEOMETRY = re.compile(r"(\d+)x(\d+)\+(-?\d+)\+(-?\d+)")


def _restore(root: tk.Tk, sw: int, sh: int) -> bool:
    """Put the window back the way it was closed (#641: it opened maximised
    every time, across the whole of a 32:9 display). True when it should be
    maximised - which is also the answer when nothing was remembered.

    LIMITS: the size is kept only while it fits the desktop, and the place
    only while the title bar would still be on it - a display that was
    unplugged since must not leave the window where nobody can reach it."""
    was = prefs.get("window")
    if not isinstance(was, dict):
        return True
    try:
        w, h, x, y = (int(was[k]) for k in ("w", "h", "x", "y"))
        vx, vy = root.winfo_vrootx(), root.winfo_vrooty()
        vw, vh = max(sw, root.winfo_vrootwidth()), max(sh, root.winfo_vrootheight())
    except (KeyError, TypeError, ValueError, OverflowError, tk.TclError):
        return bool(was.get("zoomed", True))
    if 200 <= w <= vw and 200 <= h <= vh:
        reachable = vx <= x + w - 120 and x + 120 <= vx + vw and vy <= y and y + 40 <= vy + vh
        root.geometry(f"{w}x{h}+{x}+{y}" if reachable else f"{w}x{h}")
    return bool(was.get("zoomed", False))


class Shell:
    def remember_window(self) -> None:
        """Called as the window closes. A minimised or hidden window says
        nothing about where it belongs, and a maximised one keeps the size it
        had before, for the day it is restored."""
        try:
            state = self.root.state()
            at = _GEOMETRY.fullmatch(self.root.geometry())
        except tk.TclError:
            return
        if state not in ("normal", "zoomed"):
            return
        was = prefs.get("window")
        now = dict(was) if isinstance(was, dict) else {}
        now["zoomed"] = state == "zoomed"
        if state == "normal" and at:
            now.update(zip(("w", "h", "x", "y"), map(int, at.groups())))
        if now != was:
            prefs.set_("window", now)

    def __init__(self, root: tk.Tk):
        self.root = root
        root.title(TITLE)
        root.configure(bg=T.BG)
        win.set_icons(root)
        root.after(0, lambda: win.dark_titlebar(root))
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        root.geometry(f"{min(T.px(1400), int(sw * 0.95))}x{min(T.px(900), int(sh * 0.9))}")
        root.minsize(min(T.px(900), int(sw * 0.6)), min(T.px(620), int(sh * 0.5)))
        try:
            if _restore(root, sw, sh):
                root.state("zoomed")
        except tk.TclError:
            pass

        self.motion = Motion(root)
        self.rail_c = tk.Canvas(root, height=T.px(self.BAR_H), bg=T.RAIL, highlightthickness=0)
        self.rail_c.pack(side="top", fill="x")
        right = tk.Frame(root, bg=T.BG)
        right.pack(side="top", fill="both", expand=True)
        self.banner_c = tk.Canvas(right, height=0, bg=T.BG, highlightthickness=0)
        self.banner_c.pack(side="top", fill="x")
        self.bottom_c = tk.Canvas(right, height=T.px(34), bg=T.BG, highlightthickness=0)
        self.bottom_c.pack(side="bottom", fill="x")
        self.drawer = tk.Frame(right, bg=T.LOG_BG, height=1)
        self.drawer.pack_propagate(False)          # packed only while open
        self.content = tk.Canvas(right, bg=T.BG, highlightthickness=0, yscrollincrement=1)
        self.content.pack(side="top", fill="both", expand=True)

        self.kit = Kit(self.content, self.motion)
        # a click on empty page closes the log drawer, like every other panel
        self.kit.on_background = lambda: self.log_open and self.toggle_log(False)
        self.rail_kit = Kit(self.rail_c, self.motion)
        self.bottom_kit = Kit(self.bottom_c, self.motion)
        self.banner_kit = Kit(self.banner_c, self.motion)

        self.pages: dict[str, Page] = {}
        self.page: Page | None = None
        self.history: list[str] = []
        self.content_h = 0            # what can be scrolled: the page, or the view when that is higher
        self.page_h = 0               # what the page drew
        self.scrolls: dict[str, float] = {}     # page -> where it was left
        self.busy_stop = None
        self.ring = None              # the control the keyboard is on: (kit, tag, its name)
        self._ring_near = ""          # the row it was in, when that control went away
        self._resize_job = None
        self._dpi_job = None
        self._dpi = win.window_dpi(root)
        self._last_w = 0
        self.status_text = "ready"
        self.busy_text = ""
        self.banners: dict[str, dict] = {}
        self.watching = None          # (on, label) from the controller
        self.on_watch = None
        self.on_help = None           # list of (label, cmd) for the help menu
        self.on_palette = None        # list of palette.Item for Ctrl+K
        self.on_language = None       # opens the language menu (the What's new card's "choose")
        self.palette = None           # the Ctrl+K palette on screen, if any
        self.whats_new = None         # the What's new card on screen, if any
        self.log_open = False
        self.dialog: "Dialog | None" = None      # the question on screen, if any

        self._build_log()
        self.content.bind("<Configure>", self._configured)
        self.rail_c.bind("<Configure>", lambda _e: self.draw_rail())
        self.bottom_c.bind("<Configure>", lambda _e: self.draw_bottom())
        self.banner_c.bind("<Configure>", self._banner_width)
        root.bind_all("<MouseWheel>", self._wheel, add="+")
        try:
            root.bind_all("<TouchpadScroll>", self._touchpad, add="+")
        except tk.TclError:
            pass                                # Tk 8.6: a touchpad arrives as the wheel there
        root.bind("<Tab>", lambda e: self._tab(e, 1))
        root.bind("<Shift-Tab>", lambda e: self._tab(e, -1))
        root.bind("<ButtonPress-1>", lambda _e: self._ring_off(), add="+")
        root.bind("<Escape>", self._escape)
        root.bind("<BackSpace>", self._backspace)
        # a question that is open follows the window and comes back to the
        # front with it. Bound once, here: a dialog that bound its own had to
        # take them off again, and unbinding one handler takes all of them
        # with it on the Python the release is built with.
        root.bind("<Configure>", self._window_moved, add="+")
        root.bind("<FocusIn>", lambda _e: self.dialog and self.dialog._front(), add="+")
        # The window closing is an answer to whatever it was asking. Without
        # it the question's wait has no writer left: quitting from the tray
        # with one up left python.exe spinning on a dead interpreter for
        # ever, and every later launch then met the "already open" guard.
        root.bind("<Destroy>", lambda e: self._answer_dialog() if e.widget is root else None, add="+")
        root.bind("<Control-h>", lambda e: None if self._in_text(e) else self.home())
        # Ctrl+K from anywhere, a search box included; a second one closes it
        root.bind("<Control-k>", self._ctrl_k)
        self.kit.ctrl_k = self._ctrl_k
        root.bind("<Control-K>", self._ctrl_k)
        root.bind("<KeyPress>", self._key, add="+")

    # ============================================================ pages
    def add(self, page: Page) -> None:
        self.pages[page.name] = page

    def show(self, name: str, remember: bool = True) -> None:
        page = self.pages[name]
        self.kit.close_all()
        self.kit._hide_tip()
        # back from a game to the place in the library it was opened from
        back = self.scrolls.pop(name, 0) if self.page is not None and self.page.name == "game" else 0
        if self.page is not None and self.page is not page:
            self.scrolls[self.page.name] = self.content.canvasy(0)
            self.page.hidden()
            if remember:
                self.history.append(self.page.name)
                del self.history[:-10]
        self.page = page
        self.content.yview_moveto(0)
        self.redraw()
        if back > 0:
            self.scroll_to(back)
        self.draw_rail()
        page.shown()

    def home(self) -> None:
        self.history.clear()
        self.show("library", remember=False)

    def back(self) -> None:
        if self.page is not None and self.page.back():
            return
        hidden = self.rail_hidden()
        while self.history:
            name = self.history.pop()
            if name in self.pages and name not in hidden \
                    and (self.page is None or name != self.page.name):
                self.show(name, remember=False)
                return
        if self.page is None or self.page.name != "library":
            self.home()

    def redraw(self) -> None:
        if self.page is None:
            return
        c = self.content
        w = max(T.px(400), c.winfo_width())
        c.delete("page")
        # Only the page's own animations: stopping all of them left the log
        # drawer half open with log_open False and froze a toast mid-slide.
        self.kit.motion.stop_all(keep=self.SHELL_MOTION)
        h = self.page.draw(w) or 0
        self.set_height(h)

    # The animation keys the shell owns, which a page redraw never stops.
    # The pages' keys (card{i}, glow, sweep, dlss_sweep, backdrop) animate
    # items the redraw deletes; "scroll" is the view itself, from the wheel
    # or a page gliding to a section.
    SHELL_MOTION = ("drawer", "toast", "scroll")

    def set_height(self, h: int) -> None:
        """Every page draw and soft refresh ends here: the scroll region, then
        what sits above the page (a toast, an open menu) back on top of the
        items just drawn, then the kit's record of what is gone."""
        c = self.content
        view = max(1, c.winfo_height())
        self.page_h = h
        self.content_h = max(h, view)
        c.configure(scrollregion=(0, 0, c.winfo_width(), self.content_h))
        if c.canvasy(0) > self.content_h - view:
            c.yview_moveto(max(0, self.content_h - view) / self.content_h)
        if self.page is not None:
            self.page.scrolled()
        self._raise_layers()
        self.kit.prune()
        self._ring_back()
        self._toast_follow()
        self._thumb()

    def _raise_layers(self) -> None:
        c = self.content
        c.tag_raise("toast")                 # one sliding out is no layer any more
        for layer in list(self.kit.layers):
            c.tag_raise(layer.tag)
        c.tag_raise("kit_tip")

    def _configured(self, e) -> None:
        # a toast keeps its corner: a banner or the log opening under it cut
        # its buttons off
        self._toast_follow()
        for layer in [x for x in self.kit.layers if x.tag.startswith("menu")]:
            self.kit.remove(layer, animate=False)     # it was placed for the old size
        if abs(e.width - self._last_w) < 2 and self.page is not None:
            self.set_height(self.page_h)
            return
        self._last_w = e.width
        if self._resize_job:
            self.root.after_cancel(self._resize_job)
        self._resize_job = self.root.after(70, self.redraw)

    # ============================================================ scrolling
    def _in_text(self, e) -> bool:
        return isinstance(e.widget, (tk.Entry, tk.Text, tk.Spinbox))

    def _wheel(self, e):
        w = e.widget
        if isinstance(w, tk.Text):
            return None                      # the log scrolls itself
        top = self.kit.top()
        if top is not None and hasattr(top, "wheel") and top.wheel(e):
            return "break"
        inside = w is self.content or (isinstance(w, tk.Misc) and str(w).startswith(str(self.content)))
        if not inside:
            return None
        view = self.content.winfo_height()
        if self.content_h <= view:
            return "break"
        step = -int(e.delta / 120 * T.px(90))
        first = self.content.canvasy(0)
        # glide to where the notches add up to, instead of jumping a notch at
        # a time: a fast flick keeps adding to the same target
        base = self._scroll_to if self.motion.busy("scroll") else first
        target = max(0, min(self.content_h - view, base + step))
        self._scroll_to = target
        self._wheel_at = time.monotonic()
        self.kit._hide_tip()
        start = first

        def glide(k):
            now = self.content.canvasy(0)
            want = start + (target - start) * k
            if int(want - now):
                self.content.yview_scroll(int(want - now), "units")
            self._moved()
        self.motion.run("scroll", 160, glide)
        return "break"

    def scrolling(self) -> bool:
        """The wheel moved the page in the last moment."""
        return self.motion.busy("scroll") or time.monotonic() - getattr(self, "_wheel_at", 0.0) < 0.25

    def scroll_to(self, y: float) -> None:
        self.content.yview_moveto(max(0, min(1, y / max(1, self.content_h))))
        self._moved()

    def _moved(self) -> None:
        """The view is over another part of the page."""
        if self.page is not None:
            self.page.scrolled()
        self._toast_follow()
        self._thumb()

    def _touchpad(self, e):
        """Two fingers on a precision touchpad. Tk 9 packs both distances into
        one number and no longer sends wheel events for them, so the page did
        not move at all."""
        w = e.widget
        if isinstance(w, tk.Text):
            return None                      # the log scrolls itself
        packed = int(getattr(e, "delta", 0) or 0)
        dy = packed & 0xFFFF
        dy -= 0x10000 if dy >= 0x8000 else 0
        if not dy:
            return None
        top = self.kit.top()
        if top is not None and hasattr(top, "wheel"):
            self._pad = getattr(self, "_pad", 0) + dy
            notch, self._pad = int(self._pad / 40), self._pad - int(self._pad / 40) * 40
            for _ in range(abs(notch)):
                top.wheel(SimpleNamespace(x_root=e.x_root, y_root=e.y_root, delta=notch))
            return "break"
        inside = w is self.content or (isinstance(w, tk.Misc) and str(w).startswith(str(self.content)))
        view = self.content.winfo_height()
        if not inside or self.content_h <= view:
            return None
        self.motion.stop("scroll")
        self._wheel_at = time.monotonic()
        self.kit._hide_tip()
        self._scroll_px(-dy * T.px(90) / 120)
        return "break"

    def _scroll_px(self, by: float) -> None:
        view = self.content.winfo_height()
        self.scroll_to(max(0, min(self.content_h - view, self.content.canvasy(0) + by)))

    def _thumb(self) -> None:
        """The scroll bar at the right edge: a thin mark, with a wider strip
        around it to drag."""
        c = self.content
        view = c.winfo_height()
        if self.content_h <= view + 1:
            c.delete("thumb")
            return
        top = c.canvasy(0)
        h = max(T.px(30), view * view / self.content_h)
        y = top + (view - h) * (top / (self.content_h - view))
        x = c.canvasx(c.winfo_width())
        if not c.find_withtag("thumb"):
            c.create_rectangle(0, 0, 0, 0, fill="", outline="", tags=("thumb", "thumb_hit"))
            c.create_rectangle(0, 0, 0, 0, fill=T.EDGE, outline="", tags=("thumb", "thumb_bar"))
            c.tag_bind("thumb", "<Enter>", lambda _e: c.itemconfigure("thumb_bar", fill=T.MUTED))
            c.tag_bind("thumb", "<Leave>", lambda _e: c.itemconfigure("thumb_bar", fill=T.EDGE))
            c.tag_bind("thumb", "<Button-1>", self._thumb_grab)
            c.tag_bind("thumb", "<B1-Motion>", self._thumb_drag)
        c.coords("thumb_hit", x - T.px(14), y, x, y + h)
        c.coords("thumb_bar", x - T.px(6), y + T.px(2), x - T.px(2), y + h - T.px(2))
        c.tag_raise("thumb")

    def _thumb_grab(self, e) -> None:
        self.kit._handled = True
        self.motion.stop("scroll")
        self._grab = (e.y, self.content.canvasy(0))

    def _thumb_drag(self, e) -> None:
        view = self.content.winfo_height()
        y0, top = self._grab
        self.kit.down_at = time.monotonic()
        room = view - max(T.px(30), view * view / self.content_h)
        self.scroll_to(max(0, min(self.content_h - view, top + (e.y - y0) * (self.content_h - view) / max(1, room))))

    # ============================================================ the monitor's scale
    def _window_moved(self, e) -> None:
        if self.dialog:
            self.dialog._place()
        if e.widget is self.root and self._dpi_job is None:
            self._dpi_job = self.root.after(250, self._check_dpi)

    def _check_dpi(self) -> None:
        """A window dragged to a monitor with another scale is drawn again at
        that monitor's size."""
        self._dpi_job = None
        now = win.window_dpi(self.root)
        if now == self._dpi:
            return
        self._dpi = now
        win.apply_scale(self.root)
        self.kit.close_all()
        self.rail_c.configure(height=T.px(self.BAR_H))
        self.bottom_c.configure(height=T.px(34))
        self.root.minsize(min(T.px(900), int(self.root.winfo_screenwidth() * 0.6)),
                          min(T.px(620), int(self.root.winfo_screenheight() * 0.5)))
        self.log_text.configure(font=T.data(9))
        self.log_head.configure(height=T.px(34))
        for page in self.pages.values():
            if hasattr(page, "forget_cache"):
                page.forget_cache()
        self.draw_rail()
        self.draw_bottom()
        self._draw_banners()
        self._draw_log_head()
        self.redraw()

    # ============================================================ keys
    def _kits(self) -> list:
        return [k for k in (self.rail_kit, self.banner_kit, self.kit, self.log_head_kit if self.log_open else None,
                            self.bottom_kit) if k is not None]

    def _tab(self, e, step: int):
        """Tab goes through every control in reading order: the bar, a banner,
        the page, the log, the bottom line."""
        if self.dialog is not None or self.palette is not None:
            return None
        if isinstance(e.widget, tk.Text):
            return None
        kits = [self.kit] if self.kit.top() is not None else self._kits()
        stops = [(k, tag) for k in kits for tag in k.stops()]
        if not stops:
            return "break"
        if isinstance(e.widget, tk.Entry):
            self.content.focus_set()            # out of the search box, on to the page
            stop = next((i for i, (k, _t) in enumerate(stops) if k is self.kit), 0)
            at = stop - (1 if step > 0 else 0)
        elif self.ring and (self.ring[0], self.ring[1]) in stops:
            at = stops.index((self.ring[0], self.ring[1]))
        else:
            # from the row whose control went away, else from the page, where the work is
            at = next((i for i, (k, tag) in enumerate(stops)
                       if self._ring_near and self._ring_name(k, tag)[2] == self._ring_near), None)
            if at is None:
                at = next((i for i, (k, _t) in enumerate(stops) if k is self.kit), 0)
            at -= 1 if step > 0 else 0
        self._ring_on(*stops[(at + step) % len(stops)])
        return "break"

    def _ring_on(self, kit, tag: str) -> None:
        self._ring_off()
        name = self._ring_name(kit, tag)
        nth = [t for t in kit.stops() if self._ring_name(kit, t) == name].index(tag)
        self._ring_near = ""
        self.ring = (kit, tag, name, nth)
        if kit is self.kit:
            box = self.content.bbox(tag)
            view = self.content.winfo_height()
            top = self.content.canvasy(0)
            if box and (box[1] < top + T.px(8) or box[3] > top + view - T.px(8)):
                self.scroll_to(max(0, box[1] - view / 3))
        kit.ring(tag)

    @staticmethod
    def _ring_name(kit, tag: str) -> tuple:
        """What a control is, and the row it belongs to on a page that names
        its rows (a `place_` tag): the same words in the next row are another
        game's, and Enter there would act on that one."""
        place = next((x for i in kit.c.find_withtag(tag)[:1] for x in kit.c.gettags(i) if x.startswith("place_")), "")
        return (*kit.registry.get(tag, ("", "")), place)

    def _ring_off(self) -> None:
        if self.ring is not None:
            self.ring[0].ring(None)
            self.ring = None

    def _ring_back(self) -> None:
        """After a redraw: the same control has a new tag."""
        if self.ring is None or self.ring[0] is not self.kit:
            return
        kit, tag, name, nth = self.ring
        if not self.content.find_withtag(tag):
            same = [t for t in kit.stops() if self._ring_name(kit, t) == name]
            if not same:
                self._ring_off()
                self._ring_near = name[2]
                return
            tag = same[min(nth, len(same) - 1)]
            self.ring = (kit, tag, name, nth)
        kit.ring(tag)

    def _ring_key(self, ks: str) -> bool:
        """A key for the control with the ring."""
        kit, tag = self.ring[0], self.ring[1]
        if ks in ("Return", "KP_Enter", "space"):
            kit.press(tag)
            return True
        thing = kit.objects.get(tag)
        if ks in ("Left", "Right") and hasattr(thing, "nudge"):
            thing.nudge(1 if ks == "Right" else -1)
            return True
        return False

    # ============================================================ keys
    def _answer_dialog(self) -> bool:
        """Answer the question on screen the way cancelling it answers it."""
        d = self.dialog
        if d is None:
            return False
        d._finish(None if d.entry is not None else False)
        return True

    def _escape(self, e):
        if self._answer_dialog():
            # a question is up: it is what Escape is for, not the page behind it
            return "break"
        top = self.kit.top()
        if top is not None and not str(top.tag).startswith("toast"):
            # a menu closes even with the caret in the search box: a key that
            # does nothing where the person is looking reads as a stuck window.
            # A toast is not a menu - it goes on its own - so Escape with one
            # on screen still belongs to the search box and the page.
            self.kit._hide_tip()
            self.kit.pop()
            return "break"
        if isinstance(e.widget, tk.Entry):
            return None                      # the field clears itself first
        self.kit._hide_tip()
        if self.ring is not None:
            self._ring_off()
            return "break"
        if any(x.passive for x in self.kit.layers):
            self._toast_out()
        elif self.kit.top() is not None:
            self.kit.pop()
        elif self.log_open:
            self.toggle_log(False)
        else:
            self.back()
        return "break"

    def _backspace(self, e):
        if self._in_text(e):
            return None
        if self.kit.top() is None:
            self.back()
        return "break"

    def _key(self, e):
        if self.page is None or self._in_text(e):
            return
        top = self.kit.top()
        if top is not None:
            if hasattr(top, "key"):
                top.key(e)
            return
        if self.ring is not None and self._ring_key(e.keysym):
            return
        if self.page.key(e):
            return
        view = self.content.winfo_height()
        to = {"Prior": -0.9, "Next": 0.9, "Home": -1e6, "End": 1e6}.get(e.keysym)
        if to is not None and self.content_h > view:
            self._scroll_px(to * view)

    def _ctrl_k(self, _e=None):
        if self.dialog is None:
            self.open_palette()
        return "break"

    # ============================================================ Ctrl+K, What's new
    def open_palette(self) -> None:
        """The search over pages, games, the game's actions and help. Open
        already: closed (the second Ctrl+K)."""
        if self.palette is not None:
            self.close_palette()
            return
        from .palette import Palette
        self.kit.close_all()
        self.kit._hide_tip()
        try:
            items = list(self.on_palette() if callable(self.on_palette) else [])
        except Exception:
            log.exception("the palette's rows")
            items = []
        self.palette = Palette(self, items)

    def close_palette(self) -> None:
        p = self.palette
        if p is not None and p.layer in self.kit.layers:
            self.kit.remove(p.layer, animate=False)
        self.palette = None

    def show_whats_new(self) -> None:
        from .palette import WhatsNew
        self.close_whats_new()
        self.kit.close_all()
        self.whats_new = WhatsNew(self)

    def close_whats_new(self) -> None:
        w = self.whats_new
        if w is None:
            return
        for layer in [x for x in self.kit.layers if x.tag == w.TAG]:
            self.kit.remove(layer, animate=False)
        self.whats_new = None

    # ============================================================ rail
    # A page's `rail` is its index here: "dlss" sits after the games it is about.
    # (page, glyph, word): the word is the nav.* key, read when the bar is drawn.
    RAIL_ITEMS = (("library", "game", "games"), ("dlss", "chip", "dlss"),
                  ("remix", "remix", "remix"),
                  ("vr", "headset", "vr"), ("pc", "pc", "pc"))
    # The pages a person can take off the rail (#293). Games and dlss stay:
    # one is home, the other is where every game's DLSS files are.
    HIDEABLE = ("remix", "vr")

    def rail_hidden(self) -> set:
        """The rail items switched off. settings.json is a file a person can
        edit, so only names that can be hidden count."""
        v = prefs.get("rail_hidden") or []
        return {x for x in (v if isinstance(v, list) else []) if x in self.HIDEABLE}

    def set_rail_hidden(self, name: str, hide: bool) -> None:
        if name not in self.HIDEABLE:
            return
        now = self.rail_hidden()
        now = (now | {name}) if hide else (now - {name})
        prefs.set_("rail_hidden", [x for x in self.HIDEABLE if x in now])
        if hide:
            # Back must not land on a page the rail no longer shows, and the
            # page on screen goes home with it.
            self.history = [h for h in self.history if h != name]
            if self.page is not None and self.page.name == name:
                self.home()
        self.draw_rail()

    def _rail_item_menu(self, page: str) -> None:
        self.kit.close_all()
        self.rail_menu([(t("nav.hide", page=t("nav." + page)),
                         lambda: self.set_rail_hidden(page, True)),
                        (t("nav.hide_back"), lambda: None, False)],
                       f"nav_{page}", T.px(440), max_rows=2)

    BAR_H = 64                       # the ruler bar's height, in 96-DPI px

    # How the bar gives way when the words do not fit: (the product's name,
    # words beside watch and help, padding round a page's word, its size).
    BAR_FITS = ((True, True, 16, 11), (False, True, 16, 11), (False, False, 14, 11), (False, False, 8, 10))

    @classmethod
    def bar_fit(cls, w: int, words, side):
        """The roomiest of BAR_FITS whose pages end before watch and help
        begin, for a bar `w` px wide."""
        for shape in cls.BAR_FITS:
            name, sides, pad, size = shape
            f = T.label(size)
            need = T.px(24 + 34 + 24)                     # the mark and its air
            if name:
                need += T.width(TITLE, T.mono(12, True)) + T.px(28)
            need += sum(T.width(x, f) + 2 * T.px(pad) + T.px(6) for x in words)
            need += T.px(24 + 16) + sum((T.width(x, T.label(10)) if sides else 0) + T.px(40) for x in side)
            if need <= w:
                return shape
        return cls.BAR_FITS[-1]

    def _wait_for_release(self, kit, draw) -> bool:
        """The bar is being pressed: draw it again once the button is up."""
        if not kit.held():
            return False
        self.root.after(80, draw)
        return True

    def draw_rail(self) -> None:
        """The bar across the top: the mark, the pages set on a ruler, then
        watch and help. The active page is a paper tag; the scale runs under
        all of it. (Named `rail` for the callers and tests that predate it.)"""
        if self._wait_for_release(self.rail_kit, self.draw_rail):
            return
        c = self.rail_c
        k = self.rail_kit
        c.delete("all")
        self.content.delete("bar_hint")
        w = c.winfo_width()
        if w <= 1:                   # not laid out yet; <Configure> draws it again
            w = T.px(1280)
        h = T.px(self.BAR_H)
        active = self.RAIL_ITEMS[self.page.rail if self.page is not None else 0][0]
        hidden = self.rail_hidden()
        # the words are read at draw time: a language switch redraws the bar
        shown = [(page, t("nav." + word).upper()) for page, _glyph, word in self.RAIL_ITEMS if page not in hidden]
        on, label = self.watching or (False, "watch off")
        label, help_ = self.watch_label(label), t("nav.help")
        with_name, with_sides, pad, size = self.bar_fit(w, [word for _p, word in shown], (label, help_))
        mid = T.px(28)
        # the scale: a hairline on the bar's lower edge with ticks rising from it
        k.ruler(0, w, h - T.px(1), colour=T.LINE, major_colour=T.DIM, down=False)
        # mark and name
        x = T.px(24)
        logo = None
        try:
            logo = getattr(self, "_logo", None)
            if logo is None:
                from . import imaging
                buf = imaging.picture(win.ico_path(), T.px(34), T.px(34), bg=T.RAIL, cover=False)
                if buf:
                    logo = self._logo = imaging.photo(tk, buf, T.px(34), T.px(34), c)
        except Exception:
            logo = None
        if logo is not None:
            c.create_image(x, mid, image=logo, anchor="w", tags="logo")
            x += T.px(34) + T.px(12)
        if with_name or logo is None:
            name = c.create_text(x, mid, text=TITLE, font=T.mono(12, True), fill=T.TEXT, anchor="w", tags="logo")
            x = c.bbox(name)[2] + T.px(28)
        x += T.px(12)
        k.hover("logo")
        k.on_click("logo", self._rail_nav("library"))
        # the pages
        f = T.label(size)
        for page, word in shown:
            x1, x2 = x, x + T.width(word, f) + 2 * T.px(pad)
            y1, y2 = mid - T.px(15), mid + T.px(15)
            tag = f"nav_{page}"
            here = page == active
            if here:
                c.create_polygon(T.tag_points(x1, y1, x2, y2, T.px(7)), fill=T.PAPER, outline="", tags=tag)
            else:
                c.create_rectangle(x1, y1, x2, y2, fill=T.RAIL, outline="", tags=tag)
            item = c.create_text((x1 + x2) / 2, mid, text=word, font=f, fill=T.INK if here else T.MUTED, tags=tag)
            if here:
                k.hover(tag)
            else:
                k.hover(tag, lambda item=item: c.itemconfigure(item, fill=T.TEXT),
                        lambda item=item: c.itemconfigure(item, fill=T.MUTED))
            k.on_click(tag, self._rail_nav(page))
            if page in self.HIDEABLE:
                k._bind(tag, "<Button-3>", lambda _e, page=page: self._rail_item_menu(page), role="menu")
            x = x2 + T.px(6)
        # watch and help, right-aligned
        right = w - T.px(24)
        for tag, glyph, word, col, go in (
                ("nav_help", "help", help_, T.MUTED, self.open_help),
                ("nav_watch", "eye", label, T.OK if on else T.MUTED, lambda: self.on_watch and self.on_watch())):
            lf = T.label(10)
            x2 = right
            x1 = x2 - (T.width(word, lf) if with_sides else 0) - T.px(34)
            c.create_rectangle(x1, mid - T.px(15), x2, mid + T.px(15), fill=T.RAIL, outline="", tags=tag)
            parts = [k.glyph(x1 + T.px(14), mid, glyph, col, 11, tags=tag)]
            if with_sides:
                parts.append(c.create_text(x1 + T.px(28), mid, text=word, font=lf, fill=col, anchor="w", tags=tag))

            def enter(tag=tag, word=word, parts=parts):
                for i in parts:
                    c.itemconfigure(i, fill=T.TEXT)
                if not with_sides:
                    self._bar_hint(tag, word)

            def leave(parts=parts, col=col):
                for i in parts:
                    c.itemconfigure(i, fill=col)
                self.content.delete("bar_hint")
            k.hover(tag, enter, leave)
            k.on_click(tag, go)
            right = x1 - T.px(6)
        k.prune()

    @staticmethod
    def watch_label(label: str) -> str:
        """The watcher's word in the window's language. The controller keeps
        writing the English ("watch off" / "watching N"); only the drawing
        translates it."""
        if label == "watch off":
            return t("nav.watch_off")
        if isinstance(label, str) and label.startswith("watching "):
            return t("nav.watching", n=label[len("watching "):])
        return label

    def _bar_hint(self, tag: str, text: str) -> None:
        """Say the name of an item the bar had no room to write, on the page
        just under it: the bar's own canvas is too short for a tip."""
        c, r = self.content, self.rail_c
        c.delete("bar_hint")
        box = r.bbox(tag)
        if not box or not text:
            return
        mid = r.winfo_rootx() + (box[0] + box[2]) / 2 - c.winfo_rootx() + c.canvasx(0)
        pad = T.px(8)
        half = T.width(text, T.mono(9)) / 2 + pad
        mid = min(mid, c.canvasx(c.winfo_width()) - half - T.px(6))
        word = c.create_text(mid, c.canvasy(0) + T.px(18), text=text, font=T.mono(9), fill=T.TEXT, tags="bar_hint")
        x1, y1, x2, y2 = c.bbox(word)
        plate = c.create_rectangle(x1 - pad, y1 - T.px(4), x2 + pad, y2 + T.px(4), fill=T.SURF2, outline=T.LINE,
                                   tags="bar_hint")
        c.tag_lower(plate, word)
        c.tag_raise("bar_hint")

    def _rail_nav(self, page):
        def go():
            self.kit.close_all()
            if page == "library":
                self.home()
            elif page in self.pages:
                self.show(page)
        return go

    def open_help(self) -> None:
        top = self.kit.top()
        if top is not None and top.tag.startswith("menu") and getattr(self, "_help_menu", None) is top:
            self.kit.pop()
            return
        items = list(self.on_help() if callable(self.on_help) else [])
        if not items:
            return
        self._help_menu = self.rail_menu(items, "nav_help", T.px(300))

    def rail_menu(self, items, rail_tag: str, width: int, max_rows: int = 12):
        """A menu that drops from the bar item that asked for it - its left
        edge on the item's, or its right edge on the item's when the item sits
        near the window's right side."""
        from .kit import Menu
        c, r = self.content, self.rail_c
        box = r.bbox(rail_tag) or (0, 0, width, r.winfo_height())
        shift = r.winfo_rootx() - c.winfo_rootx() + c.canvasx(0)
        x1, x2 = box[0] + shift, box[2] + shift
        vx2 = c.canvasx(c.winfo_width())
        x = x2 - width if x1 + width > vx2 - T.px(8) else x1
        Menu(self.kit, x, c.canvasy(0) + T.px(8), items, opener=None, width=width,
             current=None, accent=T.AMBER, max_rows=max_rows)
        return self.kit.top()

    # ============================================================ bottom / status
    def relabel(self) -> None:
        """The words the shell keeps - banners, the bar, the bottom line - in
        the language set now. A status nobody can say again makes room for
        "ready" instead of staying in the language before."""
        for b in self.banners.values():
            b["text"] = again(b["text"])
            b["actions"] = [(again(label), cmd, primary) for label, cmd, primary in b["actions"]]
        self.status_text = again(self.status_text) if isinstance(self.status_text, LiveText) else "ready"
        self.busy_text = again(self.busy_text)
        self._draw_banners()
        self.draw_rail()
        self._draw_log_head()
        self.draw_bottom()

    def status(self, text: str) -> None:
        """What has just happened, on the bottom line. A `LiveText` follows a
        change of the language, a plain string is dropped by one."""
        self.status_text = text
        self.draw_bottom()

    def busy(self, text: str = "", stop=None) -> None:
        """What is being done, on the bottom line. `stop` ends the job after
        the part it is on, and is offered beside the words."""
        self.busy_text, self.busy_stop = text, stop if text else None
        self.draw_bottom()

    def draw_bottom(self) -> None:
        if self._wait_for_release(self.bottom_kit, self.draw_bottom):
            return
        c = self.bottom_c
        k = self.bottom_kit
        c.delete("all")
        w = c.winfo_width()
        h = T.px(34)
        c.create_line(T.px(24), 0, w - T.px(24), 0, fill=T.LINE)
        text = self.busy_text or self.status_text
        if text == "ready":                  # stored English, drawn in the window's language
            text = t("status.ready")
        col = T.AMBER if self.busy_text else T.DIM
        words = k.text(T.px(44), h / 2, T.fit(text, T.mono(9), w - T.px(360 if self.busy_stop else 200)), col, 9)
        if self.busy_stop is not None:
            k.link(c.bbox(words)[2] + T.px(24), h / 2, t("btn.stop_after"), self.busy_stop, glyph="close",
                   colour=T.TEXT)
        tag, wid = k.link(w - T.px(44), h / 2, t("shell.log"), lambda: self.toggle_log(),
                          glyph="up" if not self.log_open else "down", colour=T.DIM,
                          hot=T.TEXT, anchor="e")
        k.prune()          # redrawn on every status line: its old link's handlers go

    # ============================================================ log drawer
    def _build_log(self) -> None:
        d = self.drawer
        head = tk.Canvas(d, height=T.px(34), bg=T.LOG_BG, highlightthickness=0, cursor="sb_v_double_arrow")
        head.pack(side="top", fill="x")
        self.log_head = head
        self.log_head_kit = Kit(head, self.motion)
        self.log_text = tk.Text(d, bg=T.LOG_BG, fg=T.MUTED, insertbackground=T.MUTED,
                                font=T.data(9), borderwidth=0, wrap="word", spacing1=2,
                                highlightthickness=0, padx=T.px(40), pady=T.px(4))
        self.log_text.pack(side="top", fill="both", expand=True)
        for tag, colour in (("ok", T.OK), ("err", T.WARN), ("warn", T.AMBER), ("head", T.TEXT)):
            self.log_text.tag_configure(tag, foreground=colour)
        self.log_text.config(state="disabled")
        self.log_popped: tk.Text | None = None
        head.bind("<Configure>", lambda _e: self._draw_log_head())
        head.bind("<ButtonPress-1>", self._drag_start, add="+")
        head.bind("<B1-Motion>", self._drag, add="+")
        head.bind("<ButtonRelease-1>", self._drag_end, add="+")
        head.bind("<Double-1>", lambda _e: self._set_share(0, save=True))
        try:
            v = float(prefs.get("log_share") or 0)
        except (TypeError, ValueError):
            v = 0.0
        self.log_share = v if 0.1 <= v <= 0.9 else 0.0

    def _draw_log_head(self) -> None:
        c, k = self.log_head, self.log_head_kit
        c.delete("all")
        w = c.winfo_width()
        y = T.px(17)
        c.create_line(0, 0, w, 0, fill=T.LINE)
        c.create_rectangle(w / 2 - T.px(20), T.px(5), w / 2 + T.px(20), T.px(7), fill=T.LINE, outline="")
        k.text(T.px(40), y, t("title.log"), T.DIM, 9)
        x = w - T.px(40)
        for key, glyph, cmd in (("btn.close", "down", lambda: self.toggle_log(False)),
                                ("log.pop_out", "link", self.pop_log),
                                ("log.open_file", "folder", self.open_log_file),
                                ("log.copy", "copy", self.copy_log),
                                ("log.clear", "trash", self.clear_log)):
            tag, wid = k.link(x, y, t(key), cmd, glyph=glyph, colour=T.DIM, anchor="e")
            x -= wid + T.px(28)
        k.prune()

    def _drawer_height(self) -> int:
        total = self.root.winfo_height()
        if self.log_share:
            return int(total * self.log_share)
        return max(T.px(160), min(T.px(320), int(total * 0.32)))

    def toggle_log(self, open_: bool | None = None) -> None:
        want = (not self.log_open) if open_ is None else open_
        if want == self.log_open:
            return
        self.log_open = want
        # A frame cannot be 0 px tall - a closed drawer left a 3 px strip -
        # so it is packed only while it is open.
        if want and not self.drawer.winfo_ismapped():
            self.drawer.configure(height=1)
            self.drawer.pack(side="bottom", fill="x", before=self.content)
        start = self.drawer.winfo_height() if self.drawer.winfo_ismapped() else 1
        end = self._drawer_height() if want else 1

        def step(k):
            self.drawer.configure(height=max(1, int(start + (end - start) * k)))

        def done():
            if not self.log_open:
                self.drawer.pack_forget()
        self.motion.run("drawer", 220, step, done)
        if want:
            self.log_text.see("end")
        self.draw_bottom()

    def _drag_start(self, e):
        self._drag_y = e.y_root
        self._drag_h = self.drawer.winfo_height()

    def _drag(self, e):
        if not hasattr(self, "_drag_y"):
            return
        h = self._drag_h + (self._drag_y - e.y_root)
        total = max(1, self.root.winfo_height())
        h = max(T.px(90), min(int(total * 0.8), h))
        self.drawer.configure(height=h)

    def _drag_end(self, _e):
        if hasattr(self, "_drag_y"):
            total = max(1, self.root.winfo_height())
            self._set_share(round(int(self.drawer.cget("height")) / total, 3), save=True)
            del self._drag_y

    def _set_share(self, v: float, save: bool) -> None:
        self.log_share = v
        if self.log_open:
            self.drawer.configure(height=self._drawer_height())
        if save:
            prefs.set_("log_share", v)

    def write(self, text: str, tag: str = "") -> None:
        for box in (self.log_text, self.log_popped):
            if box is None:
                continue
            try:
                box.config(state="normal")
                box.insert("end", text + "\n", tag or ())
                box.see("end")
                box.config(state="disabled")
            except tk.TclError:
                self.log_popped = None

    def clear_log(self) -> None:
        for box in (self.log_text, self.log_popped):
            if box is None:
                continue
            try:
                box.config(state="normal")
                box.delete("1.0", "end")
                box.config(state="disabled")
            except tk.TclError:
                self.log_popped = None

    def copy_log(self) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(self.log_text.get("1.0", "end-1c"))
        self.status(t("status.log_clipboard"))

    def open_log_file(self) -> None:
        import subprocess
        try:
            p = log.path()
            if not p.is_file():
                log.write("log opened from the window")
            subprocess.Popen([systools.system_tool("explorer"), "/select,", str(p)])
        except Exception:
            self.info(t("title.log"), str(getattr(log, "path", lambda: "")()))

    def pop_log(self) -> None:
        w = getattr(self, "_logwin", None)
        try:
            if w is not None and w.winfo_exists():
                w.deiconify()
                w.lift()
                return
        except tk.TclError:
            pass
        w = tk.Toplevel(self.root)
        w.title(f"{TITLE} - {t('title.log')}")
        w.configure(bg=T.LOG_BG)
        w.geometry(f"{T.px(900)}x{T.px(600)}")
        win.dark_titlebar(w)
        tx = tk.Text(w, bg=T.LOG_BG, fg=T.MUTED, font=T.mono(9), borderwidth=0, wrap="word",
                    spacing1=2, highlightthickness=0, padx=T.px(16), pady=T.px(10))
        tx.pack(fill="both", expand=True)
        for tag, colour in (("ok", T.OK), ("err", T.WARN), ("warn", T.AMBER), ("head", T.TEXT)):
            tx.tag_configure(tag, foreground=colour)
        tx.insert("1.0", self.log_text.get("1.0", "end-1c"))
        for tag in ("ok", "err", "warn", "head"):
            r = self.log_text.tag_ranges(tag)
            for a, b in zip(r[0::2], r[1::2]):
                tx.tag_add(tag, a, b)
        tx.see("end")
        tx.config(state="disabled")

        def closed():
            self.log_popped = None
            w.destroy()
        w.protocol("WM_DELETE_WINDOW", closed)
        self._logwin, self.log_popped = w, tx

    # ============================================================ banner
    def banner(self, key: str, text: str, actions=(), colour=T.AMBER, on_close=None) -> None:
        """A line across the top: an update, a crash. actions: (label, cmd, primary).
        `on_close` runs when the person closes it. The text and the labels
        come as `LiveText`: a banner is still there when the language changes."""
        self.banners[key] = {"text": text, "actions": list(actions), "colour": colour, "close": on_close}
        self._draw_banners()

    def unbanner(self, key: str) -> None:
        if self.banners.pop(key, None) is not None:
            self._draw_banners()

    def _banner_width(self, e) -> None:
        # its own width only: drawing sets the height, which arrives here too
        if self.banners and abs(e.width - getattr(self, "_banner_w", 0)) > 1:
            self._draw_banners()

    def _close_banner(self, key: str) -> None:
        after = self.banners.get(key, {}).get("close")
        self.unbanner(key)
        if after:
            after()

    def _draw_banners(self) -> None:
        c, k = self.banner_c, self.banner_kit
        c.delete("all")
        w = c.winfo_width() if c.winfo_width() > 1 else self.root.winfo_width()
        self._banner_w = w
        f = T.mono(10)
        y, rows = 0, []
        for key, b in self.banners.items():
            room = w - T.px(100) - sum(k.button_width(label, size=9) + T.px(10) for label, _c, _p in b["actions"])
            lines = T.wrap(b["text"], f, max(T.px(80), room - T.px(56)), 2)
            row = T.px(44) + T.px(18) * (len(lines) - 1)
            rows.append((key, b, y, row, "\n".join(lines)))
            y += row
        c.configure(height=y)
        for key, b, y, row, text in rows:
            bg = mix(T.BG, b["colour"], 0.10)
            c.create_rectangle(0, y, w, y + row, fill=bg, outline="")
            c.create_line(0, y + row - 1, w, y + row - 1, fill=b["colour"])
            x = w - T.px(44)
            tag, wid = k.link(x, y + row / 2, "", lambda key=key: self._close_banner(key),
                              glyph="close", colour=T.DIM, anchor="e")
            x -= wid + T.px(20)
            for label, cmd, primary in reversed(b["actions"]):
                bw = k.button_width(label, size=9)
                k.button(x - bw, y + (row - T.px(28)) / 2, bw, label, cmd, kind="primary" if primary else "secondary",
                         accent=b["colour"], h=T.px(28), size=9)
                x -= bw + T.px(10)
            words = k.uid("words")
            k.text(T.px(44), y + row / 2, text, T.TEXT, 10, tags=(words,))
            if text.endswith("\u2026"):
                k.tip(words, b["text"])
        k.prune()

    # ============================================================ toast
    def toast(self, title: str, text: str = "", actions=(), accent=T.AMBER, timeout=9000,
              glyph="info") -> None:
        """A card in the corner. Its items carry "toast" and their own
        toast<n>, never "page": a page redraw deleted it (the watcher's answer
        is shown and then the game page refreshes) and left its layer
        swallowing clicks; now a redraw raises it back above the page."""
        c, k = self.content, self.kit
        # one toast at a time: the one before goes at once, with its slide
        for layer in [x for x in k.layers if x.tag.startswith("toast")]:
            k.remove(layer, animate=False)
        for key in [x for x in self.motion.jobs if x.startswith("toast")]:
            self.motion.stop(key)
        c.delete("toast")
        self._toast_n = getattr(self, "_toast_n", 0) + 1
        tag = f"toast{self._toast_n}"
        # wide enough for its buttons: two long labels ran past the card
        bws = [k.button_width(label, size=10) for label, _cmd, _p in actions]
        w = max(T.px(400), T.px(44) + sum(bws) + T.px(10) * max(0, len(bws) - 1))
        words = T.wrap(text, T.mono(9), w - T.px(44), 3) if text else []
        h = T.px(62) + (T.px(28) + T.px(17) * (len(words) - 1) if words else 0) + (T.px(44) if actions else 0)
        vx2 = c.canvasx(c.winfo_width())
        vy2 = c.canvasy(c.winfo_height())
        x, y = vx2 - w - T.px(28), vy2 - h - T.px(20)
        tags = (tag, "toast")
        c.create_polygon(T.tag_points(x, y, x + w, y + h), fill=T.SURF2, outline=T.LINE, tags=tags)
        k.glyph(x + T.px(22), y + T.px(26), glyph, accent, 11, anchor="w", tags=tags)
        k.text(x + T.px(46), y + T.px(26), T.fit(title, T.mono(10, True), w - T.px(90)), T.TEXT, 10, True, tags=tags)
        k.link(x + w - T.px(16), y + T.px(24), "", lambda: self._toast_out(tag), glyph="close",
               colour=T.DIM, anchor="e", tags=tags)
        for i, line in enumerate(words):
            k.text(x + T.px(22), y + T.px(54) + i * T.px(17), line, T.MUTED, 9, tags=tags)
        bx = x + T.px(22)
        for (label, cmd, primary), bw in zip(actions, bws):
            k.button(bx, y + h - T.px(44), bw, label,
                     (lambda cmd=cmd: (self._toast_out(tag), cmd())),
                     kind="primary" if primary else "secondary", accent=accent, h=T.px(32),
                     tags=tags, size=10)
            bx += bw + T.px(10)
        k.push(Layer(tag, lambda animate: self._toast_close(tag, animate), passive=True))
        self._toast_at = (vx2, vy2)
        c.move(tag, w + T.px(60), 0)
        moved = [0]

        def step(kk):
            want = int((w + T.px(60)) * kk)
            c.move(tag, -(want - moved[0]), 0)
            moved[0] = want
        self.motion.run(tag, 320, step)
        if getattr(self, "_toast_job", None):
            self.root.after_cancel(self._toast_job)
            self._toast_job = None
        if timeout:
            self._toast_job = self.root.after(timeout, lambda: self._toast_out(tag))

    def _toast_follow(self) -> None:
        """Keep it in the corner of the window while the page scrolls under it."""
        c = self.content
        if c.find_withtag("toast"):
            now = c.canvasx(c.winfo_width()), c.canvasy(c.winfo_height())
            was = getattr(self, "_toast_at", now)
            if now != was:
                c.move("toast", now[0] - was[0], now[1] - was[1])
            self._toast_at = now

    def _toast_out(self, tag: str | None = None) -> None:
        """Send this toast (or any) away - its own layer only: popping "it and
        everything above it" closed a menu opened after the toast came up."""
        for layer in list(self.kit.layers):
            if layer.tag.startswith("toast") and (tag is None or layer.tag == tag):
                self.kit.remove(layer)

    def _toast_close(self, tag, animate) -> None:
        c = self.content
        if not animate:
            self.motion.stop(tag)
            c.delete(tag)
            return
        moved = [0]

        def step(k):
            want = int(T.px(460) * k)
            c.move(tag, want - moved[0], 0)
            moved[0] = want
        self.motion.run(tag, 240, step, done=lambda: c.delete(tag))

    # ============================================================ dialogs
    def ask(self, title: str, text: str, ok: str = "ok", cancel: str | None = "cancel",
            danger: bool = False, accent: str = T.AMBER) -> bool:
        """A modal question inside the window's look. Blocks until answered."""
        # the default words are translated here; a caller's own label comes translated
        ok = t("btn.ok") if ok == "ok" else ok
        cancel = t("btn.cancel") if cancel == "cancel" else cancel
        return bool(Dialog(self, title, text, ok, cancel, danger, accent).run())

    def info(self, title: str, text) -> None:
        """`text` is a string, or [(name, words)] for two columns."""
        Dialog(self, title, text, t("btn.ok"), None, False, T.AMBER).run()

    def error(self, title: str, text: str) -> None:
        Dialog(self, title, text, t("btn.ok"), None, False, T.WARN, glyph="warn").run()

    def ask_text(self, title: str, prompt: str, initial: str = "") -> str | None:
        return Dialog(self, title, prompt, t("btn.save"), t("btn.cancel"), False, T.AMBER, entry=initial).run()


class Dialog:
    """A dark card over a dimmed window. Esc or a click outside = cancel. Enter
    presses the marked button: ok, but cancel when the answer cannot be taken
    back. Tab and the arrows move the mark."""

    def __init__(self, shell, title, text, ok, cancel, danger, accent, glyph=None, entry=None):
        self.shell, self.root = shell, shell.root
        self.title, self.text, self.ok, self.cancel = title, text, ok, cancel
        self.danger, self.accent, self.glyph, self.entry = danger, accent, glyph, entry
        self.result = None

    def _head(self, width: int) -> list[str]:
        """The title in the lines a card this wide has room for: a question
        about a game with a long name lost its end at the card's edge."""
        return T.wrap(self.title, T.mono(12, True), width - T.px(64) - (T.px(28) if self.glyph else 0), 5)

    def _body(self, c, width: int, y: int) -> int:
        """Write the text from y down; how high it came out."""
        f = T.mono(10)
        x, room = T.px(32), width - T.px(64)
        if not isinstance(self.text, (list, tuple)):
            box = c.bbox(c.create_text(x, y, text=self.text, font=f, fill=T.MUTED, width=room, anchor="nw"))
            return box[3] - box[1] if box else 0
        col = max(T.width(name, f) for name, _words in self.text) + T.px(28)
        top = y
        for name, words in self.text:
            ids = (c.create_text(x, y, text=name, font=f, fill=T.TEXT, anchor="nw"),
                   c.create_text(x + col, y, text=words, font=f, fill=T.MUTED, width=room - col, anchor="nw"))
            y = max(c.bbox(i)[3] for i in ids) + T.px(8)
        return y - top - T.px(8)

    def run(self):
        root = self.root
        # A question asked while the window is minimised or in the tray would
        # be placed on the window's own corner, which Windows reports as
        # -32000: an invisible modal, in front of everything, holding the
        # clicks. The window comes back first, and if it will not, the
        # question goes in the middle of the screen.
        if not root.winfo_viewable():
            try:
                root.deiconify()
                root.lift()
            except tk.TclError:
                pass
        root.update_idletasks()
        rx, ry = root.winfo_rootx(), root.winfo_rooty()
        rw, rh = root.winfo_width(), root.winfo_height()
        if rx < -1000 or ry < -1000 or rw < 100 or rh < 100:
            rw, rh = min(T.px(900), root.winfo_screenwidth()), min(T.px(600), root.winfo_screenheight())
            rx = (root.winfo_screenwidth() - rw) // 2
            ry = (root.winfo_screenheight() - rh) // 2
        scrim = tk.Toplevel(root)
        scrim.overrideredirect(True)
        scrim.configure(bg="#000000")
        scrim.geometry(f"{rw}x{rh}+{rx}+{ry}")
        # the dim and the card belong to the main window and stay over it: a
        # bare overrideredirect window went behind the moment anything else
        # was clicked, and the grab then swallowed every click (#263)
        try:
            scrim.transient(root)          # owned by the window: always over it,
        except tk.TclError:                # and away with it when it is minimised
            pass
        try:
            scrim.attributes("-alpha", 0.55)
        except tk.TclError:
            pass
        w = min(T.px(560), int(rw * 0.9))
        # measure the text to size the card
        probe = tk.Canvas(root)
        line = tkfont.Font(root=root, font=T.mono(12, True)).metrics("linespace")

        def lower(width):
            """How far a title of more than one line moves the rest down."""
            return line * (len(self._head(width)) - 1)

        def tall(width):
            text = self._body(probe, width, 0)
            probe.delete("all")
            return T.px(86) + lower(width) + text + T.px(90) + (T.px(52) if self.entry is not None else 0)
        h = tall(w)
        # #302: the card was cut to 85% of the WINDOW and a long text lost its
        # end in a small one. The card is its own window: it grows wider first,
        # and the screen is the limit, not the window under it.
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        if h > int(rh * 0.85):
            w = max(w, min(T.px(860), int(sw * 0.9)))
            h = tall(w)
        probe.destroy()
        h = min(h, int(sh * 0.9))
        # a child of the dim, not of the main window: a Tk grab covers the
        # window it is set on and everything under it, so with the grab on the
        # dim a click on the dim is delivered (cancel) and the card's own
        # buttons keep working. The grab used to sit on the card, which threw
        # away every click on the dim - "a click outside = cancel" never ran.
        card = tk.Toplevel(scrim)
        card.overrideredirect(True)
        card.configure(bg=T.SURF2)
        try:
            card.transient(root)
        except tk.TclError:
            pass
        cx, cy = self._pos(rx, ry, rw, rh, w, h)
        card.geometry(f"{w}x{h}+{cx}+{cy}")
        c = tk.Canvas(card, width=w, height=h, bg=T.SURF2, highlightthickness=0)
        c.pack(fill="both", expand=True)
        k = Kit(c)
        c.create_rectangle(0, 0, w - 1, h - 1, outline=T.LINE)
        down = lower(w)
        k.ruler(T.px(32), w - T.px(32), T.px(56) + down, colour=self.accent, major_colour=self.accent)
        x = T.px(32)
        if self.glyph:
            k.glyph(x, T.px(38), self.glyph, self.accent, 13, anchor="w")
            x += T.px(28)
        k.text(x, T.px(38) + down / 2, "\n".join(self._head(w)), T.TEXT, 12, True)
        self._body(c, w, T.px(78) + down)
        field = None
        if self.entry is not None:
            field = k.field(T.px(32), h - T.px(122), w - T.px(64), "", glyph=None, value=self.entry,
                            on_enter=lambda: self._finish(field.get().strip() or None))
            self._typing = root.after(50, lambda: (field.entry.focus_set(), field.entry.select_range(0, "end")))
        bx = w - T.px(32)
        by = h - T.px(62)
        ok_w = k.button_width(self.ok)
        bx -= ok_w
        buttons = [k.button(bx, by, ok_w, self.ok, lambda: self._finish(
            (field.get().strip() or None) if field is not None else True),
                            kind="danger" if self.danger else "primary", accent=self.accent, h=T.px(40))]
        if self.cancel:
            cw = k.button_width(self.cancel)
            buttons.append(k.button(bx - cw - T.px(12), by, cw, self.cancel, lambda: self._finish(
                None if field is not None else False), h=T.px(40)))
        self.kit, self.buttons = k, buttons
        self.at = len(buttons) - 1 if self.danger else 0
        self.scrim, self.card, self.field = scrim, card, field
        # mastered on the card, not on whatever tkinter thinks the default
        # root is: with a second Tk interpreter in the process the variable
        # was created in one and waited on in the other, so the answer
        # never arrived and the question hung for ever
        self.done = tk.BooleanVar(master=card, value=False)
        shut = lambda _e=None: self._finish(None if field is not None else False)
        scrim.bind("<Button-1>", shut)
        card.bind("<Escape>", shut)
        scrim.bind("<Escape>", shut)
        if field is None:
            k.ring(buttons[self.at].tag)
            for key, step in (("<Tab>", 1), ("<Shift-Tab>", 1), ("<Left>", 1), ("<Right>", 1)):
                card.bind(key, lambda _e, step=step: self._mark(step))
            for key in ("<Return>", "<KP_Enter>", "<space>"):
                card.bind(key, lambda _e: self._finish(self.at == 0))
        # Nothing is bound on the main window. Following it and coming back to
        # the front are the shell's own handlers (Shell.__init__), which ask
        # the dialog that is open. A dialog that bound its own had to unbind
        # them again, and on the Python the release is built with (3.12)
        # unbind(sequence, funcid) throws away EVERY binding for that
        # sequence - one answered question and the window's own Escape key
        # was gone for the rest of the session.
        card.lift()
        card.focus_force()
        # Drawn NOW. Almost every question is asked from inside a button press,
        # and a window made during one was mapped but never painted: people saw
        # the screen go dim with no card on it, nothing answered (the grab), and
        # only dragging the window brought it up - the move repainted it.
        for wdg in (scrim, card):
            try:
                wdg.deiconify()
                wdg.update_idletasks()
            except tk.TclError:
                pass
        try:
            scrim.grab_set()
        except tk.TclError:
            pass
        # and once the press that opened it has finished, in front and holding
        # the keyboard, whatever the press did to the focus
        self._first = root.after(1, self._front)
        # a question asked while another is open (a worker's failure landing
        # in the pump) goes on top of it, and the one underneath comes back
        under, self.shell.dialog = self.shell.dialog, self    # what a test answers, and what is open
        try:
            card.wait_variable(self.done)
        finally:
            self.shell.dialog = under
            if under is not None and not under.done.get():
                under._front(grab=True)
        return self.result

    def _mark(self, step: int):
        self.at = (self.at + step) % len(self.buttons)
        self.kit.ring(self.buttons[self.at].tag)
        return "break"

    def _front(self, grab: bool = False):
        """Back in front of the window, with the keyboard."""
        if self.done.get():
            return
        try:
            self.scrim.lift()
            self.card.lift()
            if grab:
                self.scrim.grab_set()
            # the keyboard goes to the field when there is one, and a caret
            # already inside the card is left where the person put it. A caret
            # in the window behind (the library's search box) is not: Escape
            # and Return went to that field and the question never closed
            here = self.card.focus_get()
            inside = here is not None and str(here).startswith(str(self.card))
            if self.field is not None and here is not self.field.entry:
                self.field.entry.focus_force()
            elif not inside:
                self.card.focus_force()
        except tk.TclError:
            pass

    def _place(self):
        if self.done.get():
            return
        try:
            r = self.root
            rx, ry, rw, rh = r.winfo_rootx(), r.winfo_rooty(), r.winfo_width(), r.winfo_height()
            if rx < -1000 or ry < -1000:
                return                        # the window is away; leave it where it is
            self.scrim.geometry(f"{rw}x{rh}+{rx}+{ry}")
            cw, ch = self.card.winfo_width(), self.card.winfo_height()
            cx, cy = self._pos(rx, ry, rw, rh, cw, ch)
            self.card.geometry(f"+{cx}+{cy}")
        except tk.TclError:
            pass

    def _pos(self, rx, ry, rw, rh, w, h):
        """The card centred on the window and kept on the desktop - the whole
        of it, the window may be on a second monitor left of or above the
        first. One place: the first placement clamped a card taller than its
        window (#302) and the next <Configure> centred it back off the top."""
        r = self.root
        vx, vy = r.winfo_vrootx(), r.winfo_vrooty()
        vw = max(r.winfo_screenwidth(), r.winfo_vrootwidth())
        vh = max(r.winfo_screenheight(), r.winfo_vrootheight())
        return (max(vx, min(rx + (rw - w) // 2, vx + vw - w)),
                max(vy, min(ry + (rh - h) // 2, vy + vh - h)))

    def _finish(self, value):
        if self.done.get():
            return
        self.result = value
        # no timer outlives it. Tcl calls one by a name made from an address,
        # and the next dialog's callback can have that name by then.
        for name in ("_first", "_typing"):
            job = getattr(self, name, None)
            if job:
                try:
                    self.root.after_cancel(job)
                except (tk.TclError, ValueError):
                    pass
                setattr(self, name, None)
        try:
            self.kit.close()
        except tk.TclError:
            pass
        for wdg in (self.card, self.scrim):
            try:
                wdg.grab_release()
                wdg.destroy()
            except tk.TclError:
                pass
        self.done.set(True)
