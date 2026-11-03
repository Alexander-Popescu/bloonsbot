"""HUD layouts: where the readers look and where the actuator clicks, in canonical px.  [IO]

A layout is static data (JSON-serialisable). Positions are canonical px (2 px per game unit) **relative to the
top-left of the screen-left field**, so one layout fits every window size once the field geometry is calibrated.
An element may instead be relative to an *anchor*: a HUD sprite (``assets_local/hud`` frame) that calibration
looks for; the element then moves with the anchor that was found.

Three layouts ship with the code:

* :func:`sim_ui_layout` -- the bloonsim pygame UI (``bloonsim.ui.hud``), **exact**. Synthetic test frames are
  rendered with that UI, so every reader and the closed-loop actuator test run against it.
* :func:`tablet_layout` -- the real Steam client's tablet HUD, **measured** on the practice match screenshots of
  2026-11-02 (docs/io/LIVE_CALIBRATION.md §4), the arena's paged send panel on the arena's pregame frame.
* :func:`live_guess_layout` -- the old **provisional** guess for the real client (before any screenshot), kept for
  the tests that exercise anchor search at several scales.

Keys (shared with ``bloonsim.ui.hud.Hud.buttons`` where they exist): ``shop:<i>`` (loadout index), ``up:0``/``up:1``,
``sell``, ``target``, ``ability``, ``withdraw``, ``power:<i>`` (power index), ``toggle:camo``, ``toggle:regrow``,
``send:<bloonset>``, ``send_panel`` (opens/closes the send menu when the client hides it), ``aim`` (the tower
panel's target button of a Mortar: opens the client's target screen; ``live.actuate`` SetAimPoint). The option
``send_page_left`` / ``send_page_right`` (a paged send menu: option ``send_pages`` maps a bloonset to its page). The
option ``pending_buttons`` lists keys whose position waits for the owner's screenshot (an entry ending in ``:``
covers a family, e.g. ``send:``): the planner refuses an action that needs one (``aim`` in
:func:`live_guess_layout`, ``ability`` / ``withdraw`` in :func:`tablet_layout`).
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Mapping

from bloonsim.screen.geometry import FrameGeometry

Rect = tuple[float, float, float, float]


@dataclass(frozen=True, slots=True)
class AnchorSpec:
    template: str  # hud frame name (assets_local frame_index)
    pos: tuple[float, float]  # expected top-left (layout coords)
    scale: float = 1.0  # template px -> canonical px
    search: float = 24.0  # search radius (canonical px); <= 0 means "search the whole frame"
    min_score: float = 0.6


@dataclass(frozen=True, slots=True)
class TextSpec:
    rect: Rect
    font: str
    size: float
    charset: str = "0123456789"
    parse: str = "int"  # int | signed | round | word | raw
    anchor: str | None = None  # rect relative to this anchor's top-left
    words: tuple[str, ...] = ()  # parse == "word"


@dataclass(frozen=True, slots=True)
class HudLayout:
    name: str
    anchors: Mapping[str, AnchorSpec] = field(default_factory=dict)
    texts: Mapping[str, TextSpec] = field(default_factory=dict)
    buttons: Mapping[str, Rect] = field(default_factory=dict)
    button_anchor: Mapping[str, str] = field(default_factory=dict)  # button key -> anchor name
    #: upgrade path cells ("tier pips"), per path, in tier order
    upgrade_cells: Mapping[str, tuple[Rect, ...]] = field(default_factory=dict)
    #: per power index: the button face where a cooldown overlay is drawn
    power_faces: Mapping[str, Rect] = field(default_factory=dict)
    #: how to tell that the upgrade panel is closed: (text key, word) of a placeholder text, or ("", "");
    #: alternatives joined by "|" in both ("a|b", "x|y": closed when text a reads x or text b reads y)
    upgrade_closed_probe: tuple[str, str] = ("", "")
    #: client behaviour options (see actuator)
    options: Mapping[str, Any] = field(default_factory=dict)
    provisional: bool = False

    # ---- JSON ----
    def to_json(self) -> dict:
        d = asdict(self)
        return d

    @classmethod
    def from_json(cls, d: Mapping) -> "HudLayout":
        return cls(
            name=str(d.get("name", "layout")),
            anchors={k: AnchorSpec(v["template"], tuple(v["pos"]), float(v.get("scale", 1.0)),
                                   float(v.get("search", 24.0)), float(v.get("min_score", 0.6)))
                     for k, v in (d.get("anchors") or {}).items()},
            texts={k: TextSpec(tuple(v["rect"]), v["font"], float(v["size"]), v.get("charset", "0123456789"),
                               v.get("parse", "int"), v.get("anchor"), tuple(v.get("words") or ()))
                   for k, v in (d.get("texts") or {}).items()},
            buttons={k: tuple(v) for k, v in (d.get("buttons") or {}).items()},
            button_anchor=dict(d.get("button_anchor") or {}),
            upgrade_cells={k: tuple(tuple(r) for r in v) for k, v in (d.get("upgrade_cells") or {}).items()},
            power_faces={k: tuple(v) for k, v in (d.get("power_faces") or {}).items()},
            upgrade_closed_probe=tuple(d.get("upgrade_closed_probe") or ("", "")),
            options=dict(d.get("options") or {}),
            provisional=bool(d.get("provisional", False)),
        )

    def save(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps(self.to_json(), indent=1), encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path) -> "HudLayout":
        return cls.from_json(json.loads(Path(path).read_text(encoding="utf-8")))


@dataclass(frozen=True, slots=True)
class ResolvedLayout:
    """A layout placed on a calibrated frame: canonical rects for every key."""

    layout: HudLayout
    geometry: FrameGeometry
    anchor_pos: Mapping[str, tuple[float, float]] = field(default_factory=dict)  # found top-lefts (layout coords)

    @property
    def ref(self) -> tuple[float, float]:
        return self.geometry.field_origin[self.geometry.screen_left_side]

    def _shift(self, anchor: str | None) -> tuple[float, float]:
        if not anchor:
            return 0.0, 0.0
        spec = self.layout.anchors.get(anchor)
        found = self.anchor_pos.get(anchor)
        if spec is None:
            return 0.0, 0.0
        base = found if found is not None else spec.pos
        return base[0], base[1]

    def to_canon(self, rect: Rect, anchor: str | None = None) -> Rect:
        rx, ry = self.ref
        ax, ay = self._shift(anchor)
        x, y, w, h = rect
        return rx + ax + x, ry + ay + y, w, h

    def text(self, key: str) -> tuple[TextSpec, Rect] | None:
        spec = self.layout.texts.get(key)
        if spec is None:
            return None
        return spec, self.to_canon(spec.rect, spec.anchor)

    def button(self, key: str) -> Rect | None:
        r = self.layout.buttons.get(key)
        if r is None:
            return None
        return self.to_canon(r, self.layout.button_anchor.get(key))

    def button_centre(self, key: str) -> tuple[float, float] | None:
        r = self.button(key)
        if r is None:
            return None
        return r[0] + r[2] / 2.0, r[1] + r[3] / 2.0

    def cells(self, path: int) -> tuple[Rect, ...]:
        anchor = self.layout.button_anchor.get(f"up:{path}")
        return tuple(self.to_canon(r, anchor) for r in self.layout.upgrade_cells.get(str(path), ()))

    def power_face(self, i: int) -> Rect | None:
        r = self.layout.power_faces.get(str(i))
        return None if r is None else self.to_canon(r, self.layout.button_anchor.get(f"power:{i}"))


# --------------------------------------------------------------------------------------------------
# Built-in layouts
# --------------------------------------------------------------------------------------------------

def _rel(x: float, y: float, w: float, h: float, ref: tuple[float, float]) -> Rect:
    return (x - ref[0], y - ref[1], w, h)


def sim_ui_layout() -> HudLayout:
    """The bloonsim pygame UI (bloonsim.ui.hud / render), exact. Mirrors ``Hud.buttons`` (checked by tests)."""
    from bloonsim.ui.render import Layout

    g = Layout()
    ref = (float(g.left_field[0]), float(g.left_field[1]))
    lx, rx, ly = g.left_panel[0], g.right_panel[0], g.lower[1]
    f30, f22 = "oetztype_30_black_stroke", "oetztype_22_black_stroke"
    texts = {
        "cash": TextSpec(_rel(lx + 34, 2, 148, 40, ref), f30, 0.95, "0123456789,", "int"),
        "income": TextSpec(_rel(lx + 40, 46, 128, 30, ref), f22, 0.85, "+0123456789,", "int"),
        "lives": TextSpec(_rel(lx + 38, 88, 128, 40, ref), f30, 0.9, "0123456789", "int"),
        "round": TextSpec(_rel(rx + 4, 108, 180, 40, ref), f30, 0.9, "0123456789ROUND", "round"),
        "upgrade_tiers": TextSpec(_rel(lx + 2, 372 + 2, 46, 28, ref), f22, 0.7, "01234/", "raw"),
        "sell_value": TextSpec(_rel(lx + 4, 372 + 216 + 18, 86, 26, ref), f22, 0.6, "$0123456789,", "int"),
        "targeting": TextSpec(_rel(lx + 94, 372 + 216 + 18, 90, 26, ref), f22, 0.6, "", "word",
                              words=("First", "Last", "Close", "Strong", "AnyInRange", "Any", "None",
                                     "ManualActive", "ManualPassive")),
        "upgrade_hint": TextSpec(_rel(lx + 2, 372 + 34, 184, 28, ref), f22, 0.6, "", "word",
                                 words=("Click a tower",)),
        "opp_lives": TextSpec(_rel(rx + 60, 32, 120, 22, ref), f22, 0.6, "0123456789?", "int"),
        "opp_cash": TextSpec(_rel(rx + 60, 52, 120, 22, ref), f22, 0.6, "$0123456789,?", "int"),
        "opp_income": TextSpec(_rel(rx + 80, 72, 100, 22, ref), f22, 0.6, "+0123456789?", "int"),
    }
    buttons: dict[str, Rect] = {}
    for i in range(4):
        col, row = i % 2, i // 2
        buttons[f"shop:{i}"] = _rel(lx + 8 + col * 90, 168 + row * 98, 84, 94, ref)
    y0 = 372
    cells: dict[str, tuple[Rect, ...]] = {}
    for path in (0, 1):
        bx, by, bw, bh = lx + 4, y0 + 34 + path * 90, 180, 86
        buttons[f"up:{path}"] = _rel(bx, by, bw, bh, ref)
        cells[str(path)] = tuple(_rel(bx + 8 + k * 14, by + bh - 18, 12, 12, ref) for k in range(4))
    buttons["sell"] = _rel(lx + 4, y0 + 216, 86, 46, ref)
    buttons["target"] = _rel(lx + 94, y0 + 216, 90, 46, ref)
    buttons["ability"] = _rel(lx + 118, y0 + 2, 66, 28, ref)
    buttons["withdraw"] = _rel(lx + 118, y0 + 2, 66, 28, ref)
    faces: dict[str, Rect] = {}
    for i in range(3):
        buttons[f"power:{i}"] = _rel(rx + 6, 206 + i * 74, 176, 70, ref)
        faces[str(i)] = _rel(rx + 6 + 3, 206 + i * 74 + 2, 64, 64, ref)
        texts[f"power_uses:{i}"] = TextSpec(_rel(rx + 6 + 72, 206 + i * 74 + 20, 40, 24, ref), f22, 0.7,
                                            "x0123456789", "int")
    buttons["toggle:camo"] = _rel(8, ly + 34, 82, 92, ref)
    buttons["toggle:regrow"] = _rel(96, ly + 34, 82, 92, ref)
    # send menu: the two rows of BloonSpawningScreen/BloonSets.json (Hud._send_cells)
    top, bottom = _send_rows()
    x0, x1 = 192, g.lower[2] - 6
    ncol = max(len(top), len(bottom), 1)
    cw = (x1 - x0) // ncol
    for r, row in enumerate((top, bottom)):
        for c, name in enumerate(row):
            buttons[f"send:{name}"] = _rel(x0 + c * cw, ly + 6 + r * 72, cw - 4, 68, ref)
    return HudLayout(
        name="sim_ui", texts=texts, buttons=buttons, upgrade_cells=cells, power_faces=faces,
        upgrade_closed_probe=("upgrade_hint", "Click a tower"),
        options={"place_mode": "click", "use_hotkeys": False, "send_panel_always_open": True,
                 "toggle_label": [10, 70, 62, 16], "power_overlay_redness": -60.0,
                 "deselect": "escape", "max_shop": 4, "max_powers": 3},
        provisional=False)


def _send_rows() -> tuple[tuple[str, ...], tuple[str, ...]]:
    from bloonsim.data.locate import try_find_game_data_root

    root = try_find_game_data_root()
    if root is None:
        return (), ()
    p = Path(root) / "ScreenDefinitions" / "BloonSpawningScreen" / "BloonSets.json"
    if not p.is_file():
        return (), ()
    from bloonsim.ui.catalog import load_lenient

    raw = load_lenient(p) or {}
    return tuple(raw.get("Top") or ()), tuple(raw.get("Bottom") or ())


def live_guess_layout() -> HudLayout:
    """PROVISIONAL layout for the Steam client (UNKNOWN arrangement; see module docstring).

    Anchors are searched across the whole frame (``search <= 0``) at calibration; texts and buttons are placed
    relative to them. The guesses follow the HUD art sizes (``in_game_hud`` atlas at 2 px/unit): a cash icon with
    the cash number to its right, a lives icon with the lives number to its right, the round counter on the
    ``round_button``, power buttons ``powers_button``, the send menu opener ``bloon_button``. Every value here must
    be confirmed on a real screenshot (docs/io/LIVE_CALIBRATION.md, step 4)."""
    f30, f22 = "oetztype_30_black_stroke", "oetztype_22_black_stroke"
    anchors = {
        "cash_icon": AnchorSpec("cash_icon", (-150.0, 10.0), 1.0, 0.0),
        "lives_icon": AnchorSpec("lives_icon", (-150.0, 50.0), 1.0, 0.0),
        "income_button": AnchorSpec("income_button_yellow", (-160.0, 90.0), 1.0, 0.0, 0.55),
        "round_button": AnchorSpec("round_button", (420.0, 560.0), 1.0, 0.0, 0.55),
        "bloon_button": AnchorSpec("bloon_button", (380.0, 560.0), 1.0, 0.0, 0.55),
        "tower_button": AnchorSpec("tower_button", (-200.0, 560.0), 1.0, 0.0, 0.55),
        "powers_button": AnchorSpec("powers_button", (-200.0, 460.0), 1.0, 0.0, 0.55),
    }
    texts = {
        "cash": TextSpec((24.0, -10.0, 170.0, 44.0), f30, 1.0, "0123456789,", "int", "cash_icon"),
        "lives": TextSpec((32.0, -8.0, 120.0, 44.0), f30, 1.0, "0123456789", "int", "lives_icon"),
        "income": TextSpec((104.0, 20.0, 130.0, 36.0), f22, 1.0, "+0123456789,", "int", "income_button"),
        "round": TextSpec((10.0, 30.0, 110.0, 50.0), f30, 1.0, "0123456789", "int", "round_button"),
    }
    buttons = {
        "send_panel": (0.0, 0.0, 101.0, 84.0),
        "shop:0": (0.0, 0.0, 101.0, 84.0),
        "power:0": (0.0, 0.0, 91.0, 91.0),
    }
    return HudLayout(
        name="live_guess", anchors=anchors, texts=texts, buttons=buttons,
        button_anchor={"send_panel": "bloon_button", "shop:0": "tower_button", "power:0": "powers_button"},
        options={"place_mode": "click", "use_hotkeys": True, "send_panel_always_open": False,
                 "deselect": "none", "max_shop": 4, "max_powers": 3,
                 # PLACEHOLDER: the Mortar panel's target button ("aim") is not placed yet: add its rect to the
                 # calibrated layout_live.json from the owner's screenshot and remove it from this list
                 "pending_buttons": ["aim"]},
        provisional=True)


#: the reference frame of :func:`tablet_layout`: ``screen_calibration/lobby/in_match.png`` (2178 x 1540 px = the
#: 1089 x 770 pt window with its title bar, backing scale 2; map mondrian). Its calibration: the screen-left field's
#: top-left in frame px and frame px per canonical px (``calibrate_fields``, NCC 0.74).
TABLET_REF_FIELD_PX = (161.2134, 56.5085)
TABLET_REF_PX_PER_CANON = 1.933727
TABLET_REF_FRAME = (2178, 1540)

#: the arena's send menu (CBloonSpawningScreen_Tablet), ``ScreenDefinitions/BloonSpawningScreen/BloonSets.json``:
#: column ``c`` of the scroller holds ``Top[c]`` (drawn at y -15 in its item, the upper row) over ``Bottom[c]`` (y +15)
#: (``CBloonSpawningScreen_Tablet::CreateScroller`` @0x10069b586). Checked against the data file by a test. The panel's
#: y axis points down: ``InitLayout`` @0x10069c3da puts the Camo toggle at y = -h and the Regen toggle at y = +h under
#: the same parent, and the screenshot shows Camo above Regen; so Top (-15) is the upper row and RedGroup1 the
#: upper-left cell (the pregame frame cannot tell: every cell is a padlock, rounds 2 / 4 / 6 / 8 on both rows).
SEND_TOP = ("RedGroup1", "BlueGroup1", "GreenGroup1", "YellowGroup1", "PinkGroup1", "WhiteGroup1", "BlackGroup1",
            "ZebraGroup1", "LeadGroup1", "CeramicGroup1", "MOABGroup1", "BFBGroup1", "ZOMGGroup1")
SEND_BOTTOM = ("BlueSpaced1", "PinkSpaced1", "BlackSpaced1", "WhiteSpaced1", "LeadSpaced1", "ZebraSpaced1",
               "RainbowSpaced1", "RainbowGroup1", "CeramicSpaced1", "MOABSpaced1", "BFBSpaced1", "ZOMGSpaced1")
#: visible columns; columns per chevron click. ``CBloonSpawningScreen_Tablet::ButtonPressed`` @0x10069cbe2: "NextPage"
#: sets the scroll to ``max(pos - 4, -1.5 - (ncols - 4 - 0.01))``, "PrevPage" to ``min(pos + 4, -1.5)``
#: (``CDynamicScroller::SetIncrementalScroll``: immediate, no animation). So the pages start at columns 0, 4, 8 and
#: the last one is clamped to the last four columns (9..12); the left chevron stops at page 0 (no wrap) and ``p``
#: left clicks from page ``p`` always land on page 0 (from the clamped page 3: -10.49 -> -6.49 -> -2.49 -> -1.5).
SEND_VISIBLE = 4
SEND_PAGE_STEP = 4


def send_page_table(top: tuple[str, ...] = SEND_TOP, bottom: tuple[str, ...] = SEND_BOTTOM,
                    visible: int = SEND_VISIBLE, step: int = SEND_PAGE_STEP) -> dict[str, tuple[int, int, int]]:
    """bloonset -> (page, row, visible column): the first page (right-chevron clicks from page 0) that shows it."""
    ncol = max(len(top), len(bottom))
    pages = 1 + max(0, -(-(ncol - visible) // step))
    out: dict[str, tuple[int, int, int]] = {}
    for page in range(pages):
        start = min(step * page, max(0, ncol - visible))
        for c in range(visible):
            for row, names in enumerate((top, bottom)):
                if start + c < len(names) and names[start + c] not in out:
                    out[names[start + c]] = (page, row, c)
    return out


#: the send cells' centres in reference frame px (in_match_arena.png: grey boxes 100 px wide at x 1352 / 1480 / 1608 /
#: 1737, rows y 1316-1415 and 1432-1531; window points x 701 / 765 / 829 / 893, y 683 / 741)
SEND_CELL_X_PX = (1402.0, 1530.0, 1658.0, 1787.0)
SEND_CELL_Y_PX = (1366.0, 1482.0)


def send_cells_px() -> dict[str, tuple[float, float]]:
    """bloonset -> its cell's centre (reference frame px) on the page that shows it."""
    return {name: (SEND_CELL_X_PX[c], SEND_CELL_Y_PX[row]) for name, (_p, row, c) in send_page_table().items()}


def tablet_layout() -> HudLayout:
    """The real Steam client's tablet HUD (CGameHudScreen_Tablet + CTowerSelectionScreen_Tablet +
    CIncomeBoostScreen_Tablet; a selected tower: CTowerUpgradeScreen_Tablet), measured on the practice match frames
    of 2026-11-02 (``screen_calibration/lobby/in_match.png``, ``in_match_mortar_target.png``; docs/io/
    LIVE_CALIBRATION.md §4). Every rect below is written in **frame px of the reference frame**
    (:data:`TABLET_REF_FRAME`) and converted here to layout coordinates (canonical px from the screen-left field),
    so the numbers can be checked against the PNG directly.

    Arrangement: our field is the screen-left half (the opponent's the right half; in practice covered by DO NOT
    CROSS tape, so calibration mirrors it: option ``mirror_missing_field``); lives top-left; the round counter and
    the three power buttons top centre; the centre-bottom blue panel holds the timer (hourglass), cash, income and
    the Quit? flag; bottom-left the four shop cards (loadout order), replaced by the selected tower's panel (name,
    Pops, Sell, Set Target / targeting, ?); bottom-right the Income Boost panel (practice), replaced by the two
    upgrade paths (current tier box + pips, then the next upgrade's buy button). In an arena match the bottom-right
    is the bloon send panel instead (``screen_calibration/lobby/in_match_arena.png``, pregame): a left chevron, a
    grid of four columns x two rows (the Top sets over the Bottom sets of BloonSets.json, :data:`SEND_TOP` /
    :data:`SEND_BOTTOM`), a right chevron, then the Camo and Regen toggles (their badges: the unlock rounds 12 / 8,
    ``CamoUnlockRound`` / ``RegenUnlockRound``); the opponent's name and lives top-right. The bottom-row elements
    move with the centre panel's art (anchors ``hourglass`` / ``cash_icon`` / ``quit_flag``, found by
    ``calibrate``); the top ones are field-relative. Unconfirmed (option ``unconfirmed``): the targeting button of a
    tower without Set Target (assumed in the same box), the power index order (left, centre, right), every send
    panel element (one pregame frame). Pending (``pending_buttons``): ability / withdraw buttons; the power faces'
    cooldown look (``power_faces`` empty)."""
    s = 1.0 / TABLET_REF_PX_PER_CANON
    fx, fy = TABLET_REF_FIELD_PX
    f30, f22 = "oetztype_30_black_stroke", "oetztype_22_black_stroke"
    # anchors: sprite, top-left in reference frame px, sprite scale (canonical px per sprite px)
    anchor_px = {"hourglass": ("hourglass_icon", (985.8, 1226.7), 1.2),
                 "cash_icon": ("cash_icon", (983.5, 1307.2), 1.45),
                 "quit_flag": ("quit_flag", (977.4, 1465.0), 0.5)}
    anchors = {k: AnchorSpec(t, ((x - fx) * s, (y - fy) * s), sc, 40.0, 0.7) for k, (t, (x, y), sc) in anchor_px.items()}

    def at(x: float, y: float, w: float, h: float, anchor: str | None = None) -> Rect:
        ox, oy = (fx, fy) if anchor is None else anchor_px[anchor][1]
        return ((x - ox) * s, (y - oy) * s, w * s, h * s)

    buttons: dict[str, Rect] = {}
    button_anchor: dict[str, str] = {}

    def button(key: str, rect: tuple[float, float, float, float], anchor: str | None) -> None:
        buttons[key] = at(*rect, anchor)
        if anchor:
            button_anchor[key] = anchor

    for i, x0 in enumerate((288.0, 440.0, 596.0, 750.0)):  # the shop cards with their price, loadout order
        button(f"shop:{i}", (x0, 1305.0, 112.0, 140.0), "hourglass")
    button("sell", (612.0, 1375.0, 266.0, 53.0), "hourglass")
    button("target", (350.0, 1437.0, 466.0, 76.0), "hourglass")  # targeting: assumed in the Set Target box
    button("aim", (350.0, 1437.0, 466.0, 76.0), "hourglass")  # the Mortar's Set Target (CManualTargetScreen)
    button("tower_help", (848.0, 1455.0, 52.0, 50.0), "hourglass")
    button("up:0", (1449.0, 1328.0, 196.0, 192.0), "hourglass")
    button("up:1", (1854.0, 1328.0, 198.0, 192.0), "hourglass")
    for i, (x0, w) in enumerate(((1305.0, 167.0), (1502.0, 166.0), (1700.0, 165.0), (1900.0, 162.0))):
        button(f"income_boost:{i}", (x0, 1355.0, w, 160.0), "hourglass")  # practice: +2 / +15 / +70 / +700
    button("quit", (965.0, 1455.0, 210.0, 80.0), "quit_flag")
    for i, (cx, cy) in enumerate(((965.0, 170.0), (1090.0, 250.0), (1215.0, 170.0))):
        button(f"power:{i}", (cx - 58.0, cy - 58.0, 116.0, 116.0), None)
    # the arena's send panel (in_match_arena.png, pregame: every cell locked), moving with the centre panel's cash
    # icon (found on the arena frame; the hourglass is covered there by the rules popup's "Don't show again")
    for key, (sx, sy) in send_cells_px().items():
        button(f"send:{key}", (sx - 50.0, sy - 52.0, 100.0, 104.0), "cash_icon")
    button("send_page_left", (1270.0, 1368.0, 60.0, 106.0), "cash_icon")  # "PrevPage"
    button("send_page_right", (1852.0, 1366.0, 58.0, 100.0), "cash_icon")  # "NextPage"
    button("toggle:camo", (1925.0, 1308.0, 125.0, 114.0), "cash_icon")  # "Camo" label over its unlock round (12)
    button("toggle:regrow", (1925.0, 1424.0, 125.0, 114.0), "cash_icon")  # "Regen" over 8
    button("send_panel", (1270.0, 1305.0, 790.0, 230.0), "cash_icon")  # extent only: always shown, never clicked
    cells = {"0": tuple(at(x, 1492.0, w, 27.0, "hourglass")
                        for x, w in ((1260.0, 47.0), (1308.0, 46.0), (1355.0, 46.0), (1402.0, 45.0))),
             "1": tuple(at(x, 1492.0, w, 27.0, "hourglass")
                        for x, w in ((1664.0, 47.0), (1712.0, 46.0), (1759.0, 46.0), (1806.0, 45.0)))}
    texts = {
        "cash": TextSpec(at(1040.0, 1310.0, 160.0, 58.0, "cash_icon"), f30, 0.75, "$0123456789,", "int", "cash_icon"),
        "income": TextSpec(at(1040.0, 1388.0, 130.0, 54.0, "cash_icon"), f30, 0.75, "$+0123456789,", "int",
                           "cash_icon"),
        "lives": TextSpec(at(236.0, 64.0, 100.0, 56.0), f30, 0.75, "0123456789", "int"),
        "round": TextSpec(at(1046.0, 126.0, 86.0, 52.0), f30, 0.75, "0123456789", "round"),
        "timer": TextSpec(at(1052.0, 1238.0, 150.0, 56.0, "hourglass"), f30, 0.75, "0123456789:", "raw", "hourglass"),
        "sell_value": TextSpec(at(612.0, 1375.0, 266.0, 53.0, "hourglass"), f30, 0.65, "Sel:$0123456789,", "int",
                               "hourglass"),
        "targeting": TextSpec(at(340.0, 1420.0, 486.0, 110.0, "hourglass"), f22, 1.0, "", "word", "hourglass",
                              ("Set Target", "First", "Last", "Close", "Strong")),
        "income_boost_title": TextSpec(at(1420.0, 1280.0, 370.0, 100.0, "hourglass"), f22, 1.0, "", "word",
                                       "hourglass", ("Income Boost",)),
        # arena: the camo toggle's label, shown with the send panel (no tower selected)
        "send_camo_label": TextSpec(at(1905.0, 1298.0, 170.0, 60.0, "cash_icon"), f30, 0.75, "", "word",
                                    "cash_icon", ("Camo",)),
        # arena: the opponent's lives, top-right (right-aligned after the opponent's name)
        "opp_lives": TextSpec(at(1890.0, 62.0, 118.0, 58.0), f30, 0.75, "0123456789", "int"),
    }
    return HudLayout(
        name="tablet", anchors=anchors, texts=texts, buttons=buttons, button_anchor=button_anchor,
        upgrade_cells=cells, power_faces={},
        # no tower selected: the Income Boost title (practice) or the camo toggle's label (arena) shows; "|" separates
        # the alternatives (readers.hud.HudReader.upgrade_panel)
        upgrade_closed_probe=("income_boost_title|send_camo_label", "Income Boost|Camo"),
        options={"place_mode": "click",  # shop card, then the field point (take_lobby_shots run 15-17)
                 "use_hotkeys": False,  # unconfirmed on the Steam client
                 # the arena's send panel is part of the HUD (no opener); a selected tower's panel replaces it
                 # (assumed as for the Income Boost panel), and every tower action ends with the deselect
                 "send_panel_always_open": True, "deselect": "escape", "max_shop": 4, "max_powers": 3,
                 # a placed tower stays selected (its CTowerUpgradeScreen_Tablet panel covers the send panel and the
                 # shop's bottom row) until Escape: arena match 2 (2026-11-03 e10_match2 trace + recorder.log) bought
                 # Engineer path-0 tiers with "BlueGroup1" clicks at (765, 683) (t4399 / t4761 / t5486), BananaFarm
                 # path-1 tiers with the "PinkGroup1" right chevron at (940.5, 708) (t10572 / t12263 / t15895) and
                 # sold the GlueGunner with the next shop click (t3975); ActionPlanner presses the deselect after
                 # every placement click
                 "place_selects": True,
                 # bloonset -> right-chevron clicks from page 0 (ActionPlanner.plan pages there and back)
                 "send_pages": {k: p for k, (p, _r, _c) in send_page_table().items()},
                 # the opponent's field is covered in practice: calibrate mirrors ours about the frame centre
                 "mirror_missing_field": True,
                 "pending_buttons": ["ability", "withdraw"],
                 "unconfirmed": ["target (a tower without Set Target: assumed in the same box)",
                                 "power:0..2 order (left, centre, right)", "use_hotkeys",
                                 "send:<set> cells other than page 0's top columns 0-2 (RedGroup1 (701, 683), "
                                 "BlueGroup1 (765, 683) and GreenGroup1 (829, 683) bought their set at its price in "
                                 "arena match 2; column 3, the bottom row and pages 1-3 were never clicked with the "
                                 "send panel showing)",
                                 "send_page_left / send_page_right (pages 1-3 never seen: match 2's chevron clicks "
                                 "all landed on a selected BananaFarm's upgrade panel)",
                                 "toggle:camo / toggle:regrow (rects only; the on / off look is not known: state "
                                 "from the ToggleTracker and the sent wave's flags)",
                                 "send_camo_label (closed-panel probe: its absence with a tower selected not seen)"],
                 "reference_frame": "screen_calibration/lobby/in_match.png (2178x1540 px, 1089x770 pt, mondrian); "
                                    "send panel: in_match_arena.png (same window, patch; match 1's pregame frame, "
                                    "re-measured within 2 px on match 2's round-1 frame, frozen_river)"},
        provisional=False)


BUILTIN = {"sim_ui": sim_ui_layout, "live_guess": live_guess_layout, "tablet": tablet_layout}


def is_pending(layout: HudLayout, key: str) -> bool:
    """Whether ``key`` waits for a screenshot (``pending_buttons``; an entry ending in ``:`` covers a key family,
    e.g. ``send:``)."""
    for p in layout.options.get("pending_buttons") or ():
        if key == p or (str(p).endswith(":") and key.startswith(str(p))):
            return True
    return False


def get_layout(name_or_path: str) -> HudLayout:
    if name_or_path in BUILTIN:
        return BUILTIN[name_or_path]()
    return HudLayout.load(name_or_path)
