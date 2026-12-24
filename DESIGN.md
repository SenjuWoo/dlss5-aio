# Design system: DLSS 5 AIO

Recorded from the built window (3.0.0). Source of truth in code: `app/core/ui/theme.py` (tokens), `kit.py` (controls and keys), `shell.py` (bar, banners, toasts, dialogs), `parts.py` (tabs, section headings, setting rows).

## Idea

A conservation record. Each game is an object that is tagged, documented and treated reversibly. The window is the studio: neutral grey floor, paper tags for things that are catalogued, a scale bar under everything that is measured. It refuses the dark-dashboard default of a left icon rail, monospace type and one amber accent.

## Colour

| Role | Token | Value |
| --- | --- | --- |
| Floor | `BG` | `#1b1c1b` |
| Bar | `RAIL` | `#131413` |
| Plate | `SURF` / `SURF2` | `#252725` / `#2f312e` |
| Hairline | `LINE` | `#43463f` |
| Outline of anything that takes input | `EDGE` | `#777b71` |
| Text | `TEXT` / `MUTED` / `DIM` | `#ebe7dc` / `#a9aca3` / `#9a9e94` |
| Paper (tags, active page, chips) | `PAPER` | `#e8e2d2` |
| Print on paper | `INK` / `INK_SOFT` | `#191a18` / `#58594f` |
| Action (cyanotype) | `AMBER` (name kept for callers) | `#7fb6d6` |
| Good | `OK` | `#8fc49b` |
| Risk (vermilion) | `WARN` | `#f27a5f` |
| Vendors | `VENDOR` | NVIDIA `#86b53e`, AMD `#d9704a`, Intel `#5b8fd4` |

One action colour (cyanotype) and one risk colour (vermilion). State is always a swatch plus words, never colour alone. Vendors appear only as small swatches.

Measured contrast: every text colour is at least 4.8:1 on the floor and on both plates; `EDGE` is at least 3:1 on all three; `INK_SOFT` on paper is 5.5:1.

## Type

- Interface: Bahnschrift (falls back to Segoe UI Variable, Segoe UI). `T.mono()` is the historical name for this face.
- Labels and button text: Bahnschrift SemiCondensed, upper-case (`T.label`).
- Page titles: Bahnschrift Light 34 pt (`T.display`).
- Hashes, paths and the log: Consolas (`T.data`). Nothing else is monospaced.
- Sizes are points in the code and pixels on the canvas (`T.pt`), so a window dragged to a monitor with another scale is lettered for that monitor.

## Shapes and material

- Tag: a rectangle with its top-right corner clipped (`T.tag_points`). Buttons, menus, toasts, callouts, record plates and chips all use it; the corner size grows with the object.
- Paper tags hang under a cover plate in the library and carry name, status swatch with words, and bitness.
- Ruler (`Kit.ruler`): a hairline with ticks every 8 px and a longer tick every fifth. Under the top bar, under the library filters (the active filter is a cyan block on the bar), along the foot of each cover plate, and in dialogs. Three canvas items per ruler.
- No shadows, no gradients, no glow. Depth comes from paper against grey and from 1px hairlines.
- No coloured edge bars on cards, callouts or banners; urgency is outline colour or a swatch.

## Layout

- Top bar 64 px: mark and name, pages set on the ruler (active page is a paper tag), watch and help right-aligned. Pages: games, DLSS files, Remix, VR, my PC.
- Pages: 44 px side padding, a light 34 pt title, one muted line under it, content below.
- Library: plates in a fluid grid at one of three sizes, a paper tag under each, the game's DLSS version as a chip on the plate and a pick box in its corner. Only the rows near the view are drawn. Picking games opens a banner with what can be done to all of them.
- Game: name and paper tag, then the main actions, then tabs (overview, neural rendering, DLSS files, driver & Windows, history). The actions stay above the tabs, so install and play are one click away from every tab. From 1040 px of content width the overview has a second column that sums up the other tabs.
- DLSS files: one plate per game as a ledger of components (vendor swatch, component, current build, arrow, new build) with the update button at the right.
- Driver & Windows: one row per setting: name, what is in force and who set it, the choice. A setting with a single choice is a tick box.
- My PC: the check as rows with a swatch and one sentence each, then everything in force with its way back, then the history.

## Controls

- Primary: cyanotype fill, ink text. Secondary: `SURF2` fill, 1px `LINE` outline. Danger: vermilion. Disabled: `SURF`, dim text.
- Field: recessed `SURF` with a 1px outline that turns cyanotype on focus. Slider cursor: a narrow upright bar. Dropdown: outline turns cyanotype when changed.
- Menus drop from the control that opened them, clipped corner, hover is `LINE`. They stay inside the window: they open upwards when there is more room there and scroll when they are longer than the view.
- Keys: Tab and Shift+Tab go through everything that can be pressed, in reading order, and mark it with a 2 px paper outline; Return and Space press what is marked and nothing else. Arrow keys work in the library, in menus and on sliders; Page Up, Page Down, Home and End scroll.
- Questions mark one button. It is the confirming one, except where the answer cannot be taken back: there it is cancel.
- A toast is laid over the corner of the window. It takes no key and no click that was not made on it.
- A button that cannot be used now is dimmed and its tip says why.

## Icon

A pixel-built 5 in paper on a dark rounded tile with a hairline edge; one pixel (top right) is cyanotype, the one that "resolved" (`docs/images/logo.svg`, `app/dlss5-aio.ico`, `app/core/icon_png.py`).

## Not covered

The compare and report dialogs use these tokens and controls and were not recomposed one by one. The Remix and VR pages keep the layout of 2.1.0.
