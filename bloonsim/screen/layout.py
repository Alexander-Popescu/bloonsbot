"""HUD layouts: where the readers look and where the actuator clicks, in canonical px.  [IO]

A layout is static data (JSON-serialisable). Positions are canonical px (2 px per game unit) **relative to the
top-left of the screen-left field**, so one layout fits every window size once the field geometry is calibrated.
An element may instead be relative to an *anchor*: a HUD sprite (``assets_local/hud`` frame) that calibration
looks for; the element then moves with the anchor that was found.

Three layouts ship with the code:

* :func:`sim_ui_layout` -- the bloonsim pygame UI (``bloonsim.ui.hud``), **exact**. Synthetic test frames are
  rendered with that UI, so every reader and the closed-loop actuator test run against it.
* :func:`tablet_layout` -- the real Steam client's tablet HUD, **measured** on the practice match screenshots of
  2026-11-02 (docs/io/LIVE_CALIBRATION.md §4); the arena's send panel is still pending.
* :func:`live_guess_layout` -- the old **provisional** guess for the real client (before any screenshot), kept for
  the tests that exercise anchor search at several scales.

Keys (shared with ``bloonsim.ui.hud.Hud.buttons`` where they exist): ``shop:<i>`` (loadout index), ``up:0``/``up:1``,
``sell``, ``target``, ``ability``, ``withdraw``, ``power:<i>`` (power index), ``toggle:camo``, ``toggle:regrow``,
``send:<bloonset>``, ``send_panel`` (opens/closes the send menu when the client hides it), ``aim`` (the tower
panel's target button of a Mortar: opens the client's target screen; ``live.actuate`` SetAimPoint). The option
``pending_buttons`` lists keys whose position waits for the owner's screenshot (an entry ending in ``:`` covers a
family, e.g. ``send:``): the planner refuses an action that needs one (``aim`` in :func:`live_guess_layout`, the
send panel in :func:`tablet_layout`).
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
    #: how to tell that the upgrade panel is closed: (text key, word) of a placeholder text, or ("", "")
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
    upgrade paths (current tier box + pips, then the next upgrade's buy button). The bottom-row elements move with
    the centre panel's art (anchors ``hourglass`` / ``cash_icon`` / ``quit_flag``, found by ``calibrate``); the top
    ones are field-relative. Unconfirmed: the targeting button of a tower without Set Target (assumed in the same
    box), the power index order (left, centre, right). Pending (``pending_buttons``): the arena's bloon send panel
    and its camo / regrow toggles, ability / withdraw buttons; the power faces' cooldown look (``power_faces``
    empty)."""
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
    }
    return HudLayout(
        name="tablet", anchors=anchors, texts=texts, buttons=buttons, button_anchor=button_anchor,
        upgrade_cells=cells, power_faces={},
        # practice: the Income Boost title shows while no tower is selected (the arena's closed-panel probe: pending)
        upgrade_closed_probe=("income_boost_title", "Income Boost"),
        options={"place_mode": "click",  # shop card, then the field point (take_lobby_shots run 15-17)
                 "use_hotkeys": False,  # unconfirmed on the Steam client
                 "send_panel_always_open": False, "deselect": "escape", "max_shop": 4, "max_powers": 3,
                 # the opponent's field is covered in practice: calibrate mirrors ours about the frame centre
                 "mirror_missing_field": True,
                 "pending_buttons": ["send_panel", "send:", "toggle:camo", "toggle:regrow", "ability", "withdraw"],
                 "unconfirmed": ["target (a tower without Set Target: assumed in the same box)",
                                 "power:0..2 order (left, centre, right)", "use_hotkeys"],
                 "reference_frame": "screen_calibration/lobby/in_match.png (2178x1540 px, 1089x770 pt, mondrian)"},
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
