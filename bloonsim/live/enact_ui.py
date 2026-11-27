"""In-match enactment over the game's own UI tree: every click located at click time, every effect read in memory.  [IO]

The enactment overhaul's A3 (design of record: the coordinator's ``enactment_overhaul.md``). The layer this replaces
(``live.actuate.MemoryActionPlanner`` on ``screen.actuator.ActionPlanner``) clicked fixed points of a calibrated
layout; three real matches each died on a point nobody had measured (E10 match 2: a placed tower stays selected and
its panel ate the send clicks; match 3: our field on the right, every placement clicked on the opponent's field).
Here nothing about the screen is assumed:

* **Widgets** come from the live UI tree (``bloonsim.live.ui_tree``, agent A1): ``ui.snapshot() -> Snapshot(tick,
  widgets)``, each ``Widget(path, cls, name, text, rect, visible, enabled, depth, extra)``, ``rect`` in game screen
  units (512 x 384, origin top-left, y down: the space of the trace's touch points and of the CMap rects).
  A widget is found by the tokens of the binary-derived HUD table (``screens_spec.json`` key ``derived_hud``, read
  from the 6.24 disassembly by hud-derived: each row's class, literal name, sprite, text and ``extra`` fields with
  its evidence address; :class:`UINames` holds exactly those tokens and a test pins them to the table): never a
  guessed name. Under its screen's root (the shop's ``CTowerSelectionScreen_Tablet``, the send panel's
  ``CBloonSpawningScreen_Tablet``, a selected tower's ``CTowerUpgradeScreen_Tablet``), re-read before every click,
  its rect centre mapped to window points by the injected ``to_window(x, y)`` (A1's one mapping: window frame, title
  bar, backing scale; read at each click, so a moved window is followed). A widget that is not in the tree is
  refused with the dumped list of the button-like widgets of that screen (``no input``); a widget of a
  ``never_click`` row (Quit, ConfirmYes, Rules, Info, ...) is never clicked; an end screen refuses every action.
* **The field** is mapped from the memory match record's CMap rect of OUR slot (:class:`FieldMap`): game =
  ``(x0 + x * (x1 - x0) / 240, y0 + y * (y1 - y0) / 320)`` for a side-local point, the inverse of
  ``importer.LiveContext.xy``. Real 512 x 384 matches record rect0 (16, 256, 0, 320) and rect1 (256, 496, 0, 320).
  Match 3 (slot 1, right side) proves it: every field touch of the old mapping in the trace (player.touch2 of slot 1,
  e.g. (128.01, 214.29) for the asked (112, 214)) is the asked side-local point plus rect0's offset, i.e. on the
  opponent's field (rect0 holds the opponent's towers, (99.85, 50.42) / (90.27, 73.55)); the right side's point is
  rect1's (368, 214). Towers are clicked at their memory position through the same map.
* **Every action** is precondition (memory + tree; a failing one refuses before any input: ``plan: ...`` or a game
  rule ``refused by the game rule: <RejectReason>: ...``) -> inputs (one :class:`UIStep` per located click, each with
  the panel guard) -> postcondition in memory (``MemoryActionPlanner.memory_check``'s predicates, reused unchanged).
* **The click point** (:func:`click_point`): a widget is clicked at its centre unless another screen's button lies
  under it there; the client gives a touch to every shown screen's enabled button under the point (E10 match 4: the
  tower panel's FirstUpgrade centre lay inside the send panel's PinkSpaced1 cell: 18 stray PinkSpaced1 sends; its
  SecondUpgrade centre inside the Regen toggle), so the point keeps :data:`CLICK_CLEARANCE` from each of them, or the
  click is not made. A panel button's point must also be the panel's in the hit test (``Snapshot.top_at``).
* **The panel guard** reads the tree, never a screen class list alone: before a click on a widget outside a selected
  tower's panel the panel is closed (Escape, re-read until gone); a popup whose rect covers the target is closed by its
  close widget (:attr:`UINames.close`) or Escape; the rules popup (``CRuleSetPopup``, E10 match 1) is always closed by
  its close widget first. A step that cannot clear the way ends the action (``ui: ...``, failed, its inputs listed).
* **The executor** is ``screen.actuator.AsyncExecutor`` (detached verification, stale / superseded drops, the same-tower
  serialisation) with UI steps (:class:`UIExecutor`), behind ``live.actuate.ScreenActuator`` (the input gate, the
  caps, the stop file, the send strikes, the collect caps, the act.jsonl rows) and ``live.enact.MemoryEnactor`` (the
  Enactor protocol). Every row / result carries ``evidence``: per step the widget (path, class, name, rect) or the
  field point, the game point, the window point, the tree tick, every Escape and why, the abort reason.

Kinds (:data:`UI_KINDS`): PlaceTower (the shop card = the unnamed ``CTowerSelectionButtons`` whose ``extra.tower``
is the tower, at its loadout index -> the field point after the ghost's verdict -> Escape when the placed tower's
panel shows), UpgradeTower / SellTower / SetTargeting (the tower clicked at its memory position -> the panel in the
tree, checked to be that tower's by its ``tower_id`` -> ``FirstUpgrade`` / ``SecondUpgrade`` (enabled exactly when the
path is available: ``CTowerUpgradeButtons_Tablet::SetAvailability``; disabled -> refused with the panel's state text),
``Sell``, ``NextTargetMode`` until the unnamed ``target_box``'s text reads ``Target: <mode>`` -> Escape), UseAbility
(the shop screen's ``CAbilityButton`` "Ability" whose sprite is the tower type's AbilityIcons.json icon: no panel),
SendBloons (``Camo`` / ``Regen`` by ``extra.on`` / ``locked``, read back after the click; the cell = column of the set
in BloonSets.json, row Top / Bottom, checked to carry the set's bloon type; refused on its padlock (``extra.locked``)
with its page / column / row and unlock round, never on ``enabled``: E10 match 4's real tree shows ``enabled`` is the
page (the scroller disables every column off the page shown); ``PrevPage`` / ``NextPage`` until the column is between
them and enabled),
ActivatePower (the ``CPowerButton`` "Power_<flag>" of the power, then the field point / target tower),
:class:`IncomeBoost` (the ``CIncomeBoostButton`` "Income" of ``extra.index``, verified by the income rising),
CollectAt (``MemoryActionPlanner``'s hover at the pickups' memory positions),
WithdrawBank (2026-11-05; a BananaFarm with path 2 at tier 3+: the tower's panel, checked to be the bank's ->
``CollectBalance`` (derived row collect_balance, SetupBankButton 0x1006cdde8, not yet seen in a real tree) located in
the panel at click time -> one click -> Escape; verified by our cash rising by at least 1; no CollectBalance in the
bank's panel: Escape, failed, and every later WithdrawBank refused ``unsupported: WithdrawBank (...)`` for the match).
Refused ``unsupported: <kind>``: SetAimPoint (no manual-aim towers) and every other kind of
``enact.UNSUPPORTED``.

Human input (branch live-human-timing; ``screen.actuator`` module docstring): every input of a gesture waits a gap
drawn from the pro tables on the executor's pacer (:meth:`UIActionPlanner._pace`; the order's between-actions gap is
waited before the tree is read for its first input, :meth:`UIActionPlanner._settle`), no fixed waits between the
steps; a widget click lands at a random point of the inner :data:`CLICK_INNER` of its rect that keeps the
:data:`CLICK_CLEARANCE` rule (:func:`jitter_click_point`, recorded as the click's ``jitter`` evidence); a placement's
field point is jittered around the decision's spot by ``MemoryActionPlanner.jitter_point``.

Consecutive orders on one tower (branch live-caps-pro; pros click the next upgrade ~0.15 s later on the open panel):
an upgrade / targeting whose next queued order (``AsyncExecutor.peek_next``) is an upgrade / targeting on the same
tower leaves the panel open (no Escape); that order, planned while the tree shows the tower's panel, skips the select
click and clicks the button as its first input after the between-actions gap (``upgrade_repeat`` for the same path;
``InputPacer.drop_lead``); a panel gone by then is selected after all.
"""

from __future__ import annotations

import json
import math
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from bloonsim.live.actuate import (TOWER_PANEL_CLASSES, GameRefusal, MemCheck, MemoryActionPlanner, ScreenActuator,
                                   ToggleTracker, _Meta)
from bloonsim.live.enact import UNSUPPORTED, MemoryEnactor, Ticket, _r, is_bloon_boost, kind_of
from bloonsim.match.actions import (ActivatePower, PlaceTower, RejectReason, SellTower, SendBloons, SetTargeting,
                                    TowerCommand, UpgradeTower, UseAbility, WithdrawBank)
from bloonsim.screen.actuator import ActionPlanner, AsyncExecutor, ExecResult, PlanError, Step, Timing

# ------------------------------------------------------------------------------------------------------------------
# kinds
# ------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class IncomeBoost:
    """Buy income boost ``index`` (``ScreenDefinitions/IncomeBoostButtons.json`` order: +2 / +15 / +70 / +700 income
    for $50 / $300 / $1000 / $7500), the practice HUD's ``CIncomeBoostScreen_Tablet`` buttons. Not an engine action
    (``match.actions`` has none yet): the decision side cannot emit it until the integration moves it there."""

    index: int


#: the kinds :class:`UIEnactor` enacts
UI_KINDS: frozenset[str] = frozenset({"PlaceTower", "UpgradeTower", "SellTower", "SetTargeting", "SendBloons",
                                      "ActivatePower", "UseAbility", "CollectAt", "IncomeBoost", "WithdrawBank",
                                      "TowerCommand"})
#: the TowerCommand names :class:`UIEnactor` enacts (the Ace's path arrows; any other command is refused at plan)
UI_TOWER_COMMANDS: frozenset[str] = frozenset({"flight_path"})
#: the Ace's flight paths (``engine.aircraft.unit_paths``: 0 vertical figure-8, 1 horizontal, 2 circle)
N_FLIGHT_PATHS = 3
#: kinds refused at submit, with the cause (``enact.UNSUPPORTED`` plus the one below)
UI_UNSUPPORTED: dict[str, str] = {
    **{k: v for k, v in UNSUPPORTED.items() if k != "WithdrawBank"},
    "SetAimPoint": "owner rule: no manual-aim towers",
}
#: the IncomeBoostButtons.json rows (cost, income boost), used when the data file is not found
DEFAULT_BOOSTS: tuple[tuple[float, float], ...] = ((50.0, 2.0), (300.0, 15.0), (1000.0, 70.0), (7500.0, 700.0))
#: the step kind of a :class:`UIStep`
UI_STEP = "ui"


def ui_unsupported_reason(action: Any) -> str | None:
    """``"unsupported: <kind> (<cause>)"`` for a kind :class:`UIEnactor` does not enact, else None."""
    k = kind_of(action)
    if k in UI_KINDS:
        return None
    return f"unsupported: {k} ({UI_UNSUPPORTED.get(k, 'not an action kind')})"


# ------------------------------------------------------------------------------------------------------------------
# the field mapping
# ------------------------------------------------------------------------------------------------------------------
SIDE_W, SIDE_H = 240.0, 320.0


@dataclass(frozen=True, slots=True)
class FieldMap:
    """Side-local field coordinates <-> game screen units for one slot, from that slot's CMap rect
    ``(x0, x1, y0, y1)`` (the match record's ``rect{slot}_a..d``; module docstring)."""

    slot: int
    rect: tuple[float, float, float, float]

    def to_game(self, x: float, y: float) -> tuple[float, float]:
        a, b, c, d = self.rect
        return a + float(x) * (b - a) / SIDE_W, c + float(y) * (d - c) / SIDE_H

    def to_local(self, gx: float, gy: float) -> tuple[float, float]:
        a, b, c, d = self.rect
        return (float(gx) - a) * SIDE_W / (b - a), (float(gy) - c) * SIDE_H / (d - c)

    def contains(self, gx: float, gy: float) -> bool:
        a, b, c, d = self.rect
        return a <= gx <= b and c <= gy <= d

    @classmethod
    def from_rects(cls, rects: Sequence[Sequence[float]] | None, slot: int) -> "FieldMap | None":
        """None when the slot is not 0 / 1 or its rect is missing or degenerate (never a guessed rect)."""
        if rects is None or slot not in (0, 1) or len(rects) <= slot:
            return None
        try:
            a, b, c, d = (float(v) for v in rects[slot])
        except (TypeError, ValueError):
            return None
        if not (b > a and d > c) or any(math.isnan(v) for v in (a, b, c, d)):
            return None
        return cls(int(slot), (a, b, c, d))

    @classmethod
    def from_match(cls, rec: Mapping[str, Any] | None, slot: int | None = None) -> "FieldMap | None":
        """From the memory match record (``local_slot``, ``rect{s}_{a,b,c,d}``); ``slot`` overrides ``local_slot``."""
        if not rec:
            return None
        s = int(rec.get("local_slot", -1)) if slot is None else int(slot)
        rects = [[rec.get(f"rect{k}_{c}", float("nan")) for c in "abcd"] for k in (0, 1)]
        return cls.from_rects(rects, s)

    @classmethod
    def from_context(cls, ctx: Any) -> "FieldMap | None":
        """From ``importer.LiveContext`` (``rects``, ``local_slot``)."""
        if ctx is None:
            return None
        return cls.from_rects(getattr(ctx, "rects", None), int(getattr(ctx, "local_slot", -1)))


# ------------------------------------------------------------------------------------------------------------------
# the binary-derived HUD table (screens_spec.json ``derived_hud``) and the tokens the locators use
# ------------------------------------------------------------------------------------------------------------------
SPEC_PATH = Path(__file__).with_name("screens_spec.json")
_DERIVED: dict[str, Any] | None = None


def derived_hud(path: str | Path | None = None) -> dict[str, Any]:
    """The ``derived_hud`` key of ``screens_spec.json`` (rows with evidence, the rules), cached; ``{}`` without it."""
    global _DERIVED
    if path is None and _DERIVED is not None:
        return _DERIVED
    try:
        d = json.loads(Path(path or SPEC_PATH).read_text(encoding="utf-8")).get("derived_hud") or {}
    except (OSError, ValueError):
        d = {}
    if path is None:
        _DERIVED = d
    return d


def derived_rows(screen: str | None = None) -> list[dict[str, Any]]:
    """The derived rows (of one screen class)."""
    return [r for r in derived_hud().get("rows") or () if screen is None or r.get("screen") == screen]


def derived_row(row_id: str) -> dict[str, Any]:
    """One derived row by id (``KeyError`` when the table has no such row)."""
    for r in derived_rows():
        if r.get("id") == row_id:
            return r
    raise KeyError(row_id)


def row_matches(row: Mapping[str, Any], w: Any) -> bool:
    """Is widget ``w`` an instance of derived row ``row`` (class, and the literal name or the name pattern)?"""
    if str(getattr(w, "cls", "")) != row.get("cls"):
        return False
    name = str(getattr(w, "name", "") or "")
    if row.get("name") is not None:
        return name == row["name"]
    pat = row.get("name_pattern")
    return bool(pat and re.search(pat, name))


def send_grid() -> tuple[tuple[str, ...], tuple[str, ...]]:
    """BloonSets.json's Top / Bottom as the derived table carries them (``rules.send_grid``), else
    ``screen.layout.SEND_TOP`` / ``SEND_BOTTOM`` (the same file, checked by a test)."""
    g = (derived_hud().get("rules") or {}).get("send_grid") or {}
    if g.get("top") and g.get("bottom"):
        return tuple(g["top"]), tuple(g["bottom"])
    from bloonsim.screen.layout import SEND_BOTTOM, SEND_TOP

    return tuple(SEND_TOP), tuple(SEND_BOTTOM)


def send_place(bloonset: str) -> tuple[int, int] | None:
    """(column, row) of ``bloonset`` in the send scroller: column c holds Top[c] (row 0) over Bottom[c] (row 1)
    (``CBloonSpawningScreen_Tablet::CreateScroller`` @0x10069b586); None: not a set of the grid."""
    top, bottom = send_grid()
    if bloonset in top:
        return top.index(bloonset), 0
    if bloonset in bottom:
        return bottom.index(bloonset), 1
    return None


def send_pages() -> list[int]:
    """The first column each page shows (rule send_grid ``page``): page 0 at column 0, NextPage + 4 columns, clamped
    to the last ``visible_columns`` columns (13 columns: 0, 4, 8, 9)."""
    top, bottom = send_grid()
    g = (derived_hud().get("rules") or {}).get("send_grid") or {}
    shown = int(g.get("visible_columns") or 4)
    step = int(g.get("page_step") or 4)
    ncols = max(shown, len(top), len(bottom))
    starts = [0]
    while starts[-1] + shown < ncols:
        starts.append(min(starts[-1] + step, ncols - shown))
    return starts


def send_where(bloonset: str) -> dict[str, Any] | None:
    """Where ``bloonset``'s cell is: ``{"column": c, "row": 0/1, "page": p, "page_column": c - first column of p,
    "text": "page 1, col 0, top"}`` (the first page that shows the column); None: not a set of the grid."""
    place = send_place(bloonset)
    if place is None:
        return None
    c, row = place
    starts = send_pages()
    shown = int(((derived_hud().get("rules") or {}).get("send_grid") or {}).get("visible_columns") or 4)
    page = next((k for k, s in enumerate(starts) if s <= c < s + shown), len(starts) - 1)
    pc = c - starts[page]
    return {"column": c, "row": row, "page": page, "page_column": pc,
            "text": f"page {page}, col {pc}, {('top', 'bottom')[row]}"}


#: the clearance (game units) a click point keeps from its own widget's edges and from every other screen's enabled
#: button whose rect it would also hit (E10 match 4: the tower panel's FirstUpgrade centre (374.75, 354.25) lay 0.25
#: inside the PinkSpaced1 cell (355.12, 354, 30.5, 30) of the send panel under it; the client gave the touch to both:
#: the upgrade AND a PinkSpaced1 went out, 18 times; SecondUpgrade's centre lay inside the Regen toggle and flipped it
#: at every path-2 upgrade)
CLICK_CLEARANCE = 0.75
#: a widget click lands at a uniform random point of the inner share of the widget's rect (not its
#: exact centre every time), the :data:`CLICK_CLEARANCE` rule kept; :data:`CLICK_JITTER_TRIES` draws, then the point
#: :func:`click_point` chose
CLICK_INNER = 0.6
CLICK_JITTER_TRIES = 12


def _rect_dist(p: tuple[float, float], r: tuple[float, float, float, float]) -> float:
    """Distance from point ``p`` to rect ``r`` (0 inside or on its edge)."""
    x, y, w, h = r
    dx = max(x - p[0], 0.0, p[0] - (x + w))
    dy = max(y - p[1], 0.0, p[1] - (y + h))
    return math.hypot(dx, dy)


def click_conflicts(snap: Any, w: Any) -> tuple[list[Any], list[Any]]:
    """The other buttons a click inside ``w``'s rect could also reach: (enabled, disabled) visible CBaseButtons
    (``Widget.button``) that are not ``w``, not inside it, not one of its ancestors, and overlap its rect. A widget on
    a popup screen has none (the popup is modal: the screens under it take no touch)."""
    ws = list(getattr(snap, "widgets", None) or ())
    if not ws or not getattr(w, "visible", False):
        return [], []
    popups = getattr(snap, "popups", None)
    try:
        pops = list(popups()) if callable(popups) else []
    except Exception:  # noqa: BLE001 - no popup list: no modal rule
        pops = []
    if any(_under(w, p) for p in pops):
        return [], []
    x, y, ww, h = _rect(w)
    hard, soft = [], []
    for o in ws:
        if o is w or getattr(o, "kind", "widget") == "screen" or not getattr(o, "button", False):
            continue
        if not getattr(o, "visible", False) or _under(o, w) or _under(w, o):
            continue
        ox, oy, ow, oh = _rect(o)
        if ow <= 0 or oh <= 0 or not (ox <= x + ww and x <= ox + ow and oy <= y + h and y <= oy + oh):
            continue
        (hard if getattr(o, "enabled", False) else soft).append(o)
    return hard, soft


def click_point(snap: Any, w: Any, clearance: float = CLICK_CLEARANCE) -> tuple[tuple[float, float] | None, dict]:
    """The point to click widget ``w`` at: its centre when it keeps ``clearance`` from every other button over the
    rect (:func:`click_conflicts`), else the point of the rect that keeps the most (at least ``clearance`` from its own
    edges and from every enabled one; preferring points outside the disabled ones too; then the one nearest the
    centre). ``(None, info)`` when no point of the rect is free of the enabled buttons over it: the click would also
    land on one of them. ``info``: the conflicts (path, name, rect), the clearance kept, ``moved`` (not the centre)."""
    x, y, ww, h = _rect(w)
    c = (x + ww / 2.0, y + h / 2.0)
    hard, soft = click_conflicts(snap, w)
    info: dict[str, Any] = {}
    if not hard and not soft:
        return c, info

    def d(p: tuple[float, float], group: list[Any]) -> float:
        return min((_rect_dist(p, _rect(o)) for o in group), default=math.inf)
    info["conflicts"] = [{"path": wjson(o)["path"], "name": str(getattr(o, "name", "")), "rect": wjson(o)["rect"],
                          "enabled": bool(getattr(o, "enabled", False))} for o in hard + soft]
    if d(c, hard) >= clearance and d(c, soft) >= clearance:
        info["clearance"] = round(min(d(c, hard), d(c, soft)), 3)
        return c, info
    xs = {x, x + ww}
    ys = {y, y + h}
    for o in hard + soft:
        ox, oy, ow, oh = _rect(o)
        xs |= {v for v in (ox, ox + ow) if x < v < x + ww}
        ys |= {v for v in (oy, oy + oh) if y < v < y + h}
    sx, sy = sorted(xs), sorted(ys)
    cx = {(a + b) / 2.0 for a, b in zip(sx, sx[1:])} | {c[0]}
    cy = {(a + b) / 2.0 for a, b in zip(sy, sy[1:])} | {c[1]}
    best, best_key = None, None
    for px in sorted(cx):
        for py in sorted(cy):
            p = (px, py)
            own = min(px - x, x + ww - px, py - y, y + h - py)
            m = min(own, d(p, hard))
            if m < clearance:
                continue
            ds = d(p, soft)
            free = ds >= clearance
            key = (free, min(m, ds) if free else m, -math.hypot(px - c[0], py - c[1]))
            if best_key is None or key > best_key:
                best, best_key = p, key
    if best is None:
        info["clearance"] = None
        return None, info
    info.update(clearance=round(best_key[1], 3), moved=True, centre=_pt(c),
                inside_disabled=not best_key[0])
    return best, info


def jitter_click_point(snap: Any, w: Any, gp: tuple[float, float], info: Mapping[str, Any], rng: Any, *,
                       clearance: float = CLICK_CLEARANCE, inner: float = CLICK_INNER,
                       tries: int = CLICK_JITTER_TRIES) -> tuple[tuple[float, float], dict[str, Any]]:
    """A random point for a click on ``w`` (``gp``: :func:`click_point`'s point, ``info`` its info): uniform in the
    inner ``inner`` share of the rect (around its centre), kept only when it keeps ``clearance`` from every enabled
    button over the rect (:func:`click_conflicts`), from the disabled ones too unless ``gp`` itself lies inside one,
    and (with any conflict) from the rect's own edges; ``tries`` draws, then ``gp``. Returns (point, record)."""
    x, y, ww, h = _rect(w)
    rec: dict[str, Any] = {"inner": inner}
    if rng is None or ww <= 0 or h <= 0:
        rec["why"] = "no rng / empty rect"
        return gp, rec
    hard, soft = click_conflicts(snap, w)
    need_soft = not info.get("inside_disabled")
    cx, cy = x + ww / 2.0, y + h / 2.0

    def d(p: tuple[float, float], group: list[Any]) -> float:
        return min((_rect_dist(p, _rect(o)) for o in group), default=math.inf)

    for i in range(1, max(1, int(tries)) + 1):
        p = (cx + (rng.random() - 0.5) * inner * ww, cy + (rng.random() - 0.5) * inner * h)
        if hard or soft:
            own = min(p[0] - x, x + ww - p[0], p[1] - y, y + h - p[1])
            if own < clearance or d(p, hard) < clearance or (need_soft and d(p, soft) < clearance):
                continue
        rec.update(offset=[round(p[0] - cx, 3), round(p[1] - cy, 3)], tries=i)
        return p, rec
    # [live-caps-pro] no draw of the inner share kept the clearance (match 4's real upgrade button over the send
    # cells: a narrow free band, so two clicks of one button landed on the same point): a point around click_point's
    # within its spare clearance (the distances move by at most the offset, so the rule still holds)
    own_gp = min(gp[0] - x, x + ww - gp[0], gp[1] - y, y + h - gp[1])
    spare = min(float(info.get("clearance") or 0.0), own_gp) - float(clearance)
    if (hard or soft) and spare > 1e-6:
        r = spare * math.sqrt(rng.random())
        a = 2.0 * math.pi * rng.random()
        p = (gp[0] + r * math.cos(a), gp[1] + r * math.sin(a))
        rec.update(offset=[round(p[0] - cx, 3), round(p[1] - cy, 3)], tries=int(tries), around="click_point",
                   spare=round(spare, 3))
        return p, rec
    rec.update(why=f"no draw kept the clearance in {tries}: click_point's point", tries=int(tries))
    return gp, rec


@dataclass(frozen=True)
class UINames:
    """The tokens the enactor looks for in the tree: exactly the derived table's (``derived_hud`` rows; the test
    ``test_names_are_the_derived_tables`` pins every one to its row). Names are compared exactly (the binary's
    literals); a widget without a literal name is told by its class and ``extra`` fields: the shop cards (unnamed
    CTowerSelectionButtons, ``extra.tower`` = the card's +0x158 tower name), the send cells (all "BloonSet": the
    column / row of the set, checked by ``extra.bloon``), the power buttons ("Power_<flag>": ``extra.power`` /
    ``power_flag``), the income boosts (all "Income": ``extra.index``), the panel's tower (the panel screen's
    ``extra.tower_id``), the ability buttons (all "Ability": their sprite = the tower type's AbilityIcons icon), the
    target mode box (unnamed: its sprite ``target_box``, its text ``Target: <mode>``)."""

    shop_screen: str = "CTowerSelectionScreen_Tablet"
    send_screen: str = "CBloonSpawningScreen_Tablet"
    income_screen: str = "CIncomeBoostScreen_Tablet"
    hud_screen: str = "CGameHudScreen_Tablet"
    panel_screen: str = "CTowerUpgradeScreen_Tablet"
    #: a selected tower's panel (and the manual target screen): ``live.actuate.TOWER_PANEL_CLASSES``
    panel_classes: str = TOWER_PANEL_CLASSES
    rules_popup: str = "CRuleSetPopup"
    confirm_popup: str = "CConfirmationScreen"
    #: row shop_card
    shop_card_cls: str = "CTowerSelectionButtons"
    #: row power_button ("Power_%llu" of the power flag)
    power_button_cls: str = "CPowerButton"
    power_name_prefix: str = "Power_"
    #: row upgrade_button (inside CTowerUpgradeButtons_Tablet)
    upgrade: tuple[tuple[str, ...], tuple[str, ...]] = (("FirstUpgrade",), ("SecondUpgrade",))
    upgrade_holder_cls: str = "CTowerUpgradeButtons_Tablet"
    #: row sell_button
    sell: tuple[str, ...] = ("Sell",)
    #: rows next_target / prev_target; target_box (unnamed, sprite target_box, text "Target: <mode>")
    target: tuple[str, ...] = ("NextTargetMode",)
    target_prev: tuple[str, ...] = ("PrevTargetMode",)
    target_box_sprite: str = "target_box"
    target_prefix: str = "Target: "
    #: the texts SetupTargetModeButton writes for the manual modes (0x40 / 0x80)
    target_specials: tuple[tuple[str, str], ...] = (("Set Target", "ManualActive"), ("Follow Mouse", "ManualPassive"),
                                                    ("Follow Touch", "ManualPassive"))
    #: row ability_button (CTowerSelectionScreen_Tablet's ability scroller)
    ability: tuple[str, ...] = ("Ability",)
    ability_cls: str = "CAbilityButton"
    #: rows prev_page / next_page / camo_toggle / regen_toggle
    next_page: tuple[str, ...] = ("NextPage",)
    prev_page: tuple[str, ...] = ("PrevPage",)
    camo: tuple[str, ...] = ("Camo",)
    regrow: tuple[str, ...] = ("Regen",)
    toggle_cls: str = "CToggleButton"
    #: the close widget of each in-match popup (rows rules_continue / confirm_no); the union for ``in`` tests
    close: tuple[str, ...] = ("Continue", "ConfirmNo")
    close_by_popup: tuple[tuple[str, str], ...] = (("CRuleSetPopup", "Continue"), ("CConfirmationScreen", "ConfirmNo"))
    #: row income_button
    boost_cls: str = "CIncomeBoostButton"
    boost_name: str = "Income"
    #: the ``extra`` keys of a toggle's state (CToggleButton IsOn / IsLocked)
    toggle_state_keys: tuple[str, ...] = ("on",)
    toggle_locked_keys: tuple[str, ...] = ("locked",)
    #: the panel screen's ``extra`` keys (CTowerUpgradeScreen_Tablet +0x4f8 -> the tower's id / type)
    panel_tower_id_keys: tuple[str, ...] = ("tower_id",)
    panel_tower_type_keys: tuple[str, ...] = ("tower_type",)
    #: the ``extra`` keys of a shop card's tower / a power button's power
    card_keys: tuple[str, ...] = ("tower",)
    power_keys: tuple[str, ...] = ("power",)
    #: row send_cell (in its CBloonButtonScrollerItem column)
    cell_name: str = "BloonSet"
    cell_cls: str = "CBloonButton"
    cell_item_cls: str = "CBloonButtonScrollerItem"
    #: row collect_balance: the bank's withdraw button in its tower panel (WithdrawBank)
    collect: tuple[str, ...] = ("CollectBalance",)
    #: names of the never_click rows: refused by every click step
    #: rows flight_arrow / flight_mode: the Ace panel's path arrows (clicked by TowerCommand flight_path); a widget of
    #: these names wider than ``flight_arrow_max_w`` is the box (never clicked: it lies over the Ability buttons)
    flight_next: tuple[str, ...] = ("NextFlightMode",)
    flight_prev: tuple[str, ...] = ("PrevFlightMode",)
    flight_arrow_max_w: float = 20.0
    never_click: tuple[str, ...] = ("Quit", "ConfirmYes", "Rules", "Info", "SwitchHand", "SetManualTarget",
                                    "Trash", "DontShowCheck",
                                    "Upgrades", "Everyplay", "Report", "CannedChat_Selection", "Set_Prev", "Set_Next")
    #: the end screens (rows end_home / win_home / gameover_home): every action refused while one is up
    end_screens: tuple[str, ...] = ("CEndGameScreen", "CWinScreen", "CGameOverScreen")

    def close_of(self, popup_cls: str) -> str | None:
        return dict(self.close_by_popup).get(str(popup_cls))


def _norm(s: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def _rect(w: Any) -> tuple[float, float, float, float]:
    r = w.rect
    try:
        return float(r.x), float(r.y), float(r.w), float(r.h)
    except AttributeError:
        x, y, ww, h = r
        return float(x), float(y), float(ww), float(h)


def _center(w: Any) -> tuple[float, float]:
    x, y, ww, h = _rect(w)
    return x + ww / 2.0, y + h / 2.0


def _inside(pt: tuple[float, float] | None, r: tuple[float, float, float, float]) -> bool:
    if pt is None:
        return False
    x, y, ww, h = r
    return x <= pt[0] <= x + ww and y <= pt[1] <= y + h


def _path(w: Any) -> tuple:
    return tuple(getattr(w, "path", ()) or ())


def _under(w: Any, root: Any) -> bool:
    rp, wp = _path(root), _path(w)
    return len(wp) > len(rp) and wp[:len(rp)] == rp


def _extra(w: Any) -> Mapping[str, Any]:
    e = getattr(w, "extra", None)
    return e if isinstance(e, Mapping) else {}


def _named(w: Any, names: Iterable[str]) -> bool:
    """The widget's name is one of the binary's literals ``names`` (exact: the CBaseButton +0x80 string)."""
    return str(getattr(w, "name", "") or "") in set(names)


def _sprite(w: Any) -> str:
    return str(_extra(w).get("sprite") or "")


def _buttonlike(w: Any) -> bool:
    if getattr(w, "kind", "widget") == "screen":
        return False
    if getattr(w, "button", False) or getattr(w, "touch", False) or "button" in str(getattr(w, "cls", "")).lower():
        return True  # ui_tree.is_button_like, plus named widgets and the walker's identity extras
    return bool(str(getattr(w, "name", "") or "")) or bool(set(_extra(w)) & {"tower", "bloon_flag", "power_flag", "cost"})


def dump_buttons(snap: Any, screen_cls: str | None, *, limit: int = 40) -> list[str]:
    """The button-like widgets of a screen (every screen: ``None``) as ``cls "name" sprite {extra}`` strings: what a
    refusal shows when the widget it needs is not in the tree."""
    roots = [w for w in (getattr(snap, "widgets", None) or ()) if getattr(w, "kind", "widget") == "screen"
             and (screen_cls is None or str(getattr(w, "cls", "")) == screen_cls)]
    out: list[str] = []
    for w in getattr(snap, "widgets", None) or ():
        if not _buttonlike(w):
            continue
        if screen_cls is not None and not any(_under(w, r) for r in roots):
            continue
        ex = {k: v for k, v in _extra(w).items() if k in ("tower", "bloon", "bloon_flag", "power", "power_flag", "index",
                                                          "cost", "boost", "on", "locked", "available", "sprite")}
        out.append(f"{getattr(w, 'cls', '')} {str(getattr(w, 'name', '') or '')!r}"
                   f"{'' if getattr(w, 'visible', False) else ' hidden'}"
                   f"{'' if getattr(w, 'enabled', False) else ' disabled'} {ex}")
        if len(out) >= limit:
            out.append("...")
            break
    return out


def wjson(w: Any) -> dict[str, Any]:
    """A widget as evidence (path, class, name, text, rect, visible, enabled)."""
    return {"path": "/".join(str(p) for p in _path(w)), "cls": str(getattr(w, "cls", "")),
            "name": str(getattr(w, "name", "")), "text": str(getattr(w, "text", ""))[:40],
            "rect": [round(v, 2) for v in _rect(w)], "visible": bool(getattr(w, "visible", False)),
            "enabled": bool(getattr(w, "enabled", False))}


def _pt(p: Sequence[float]) -> list[float]:
    return [round(float(p[0]), 2), round(float(p[1]), 2)]


def _rnd(v: float | None, nd: int = 2) -> float | None:
    return None if v is None else round(float(v), nd)


def _placement_of(s: Any) -> Any:
    """The snapshot's placement-ghost screen widget (``Snapshot.placement()``), None when none is up."""
    f = getattr(s, "placement", None) if s is not None else None
    return f() if callable(f) else None


def _ghost_pos(ex: Mapping[str, Any]) -> list[float] | None:
    """The ghost's position (``ghost_pos``, game units) from the placement screen's extra, None when unpublished."""
    p = ex.get("ghost_pos")
    try:
        return _pt(p) if p is not None and len(p) >= 2 else None
    except (TypeError, ValueError):
        return None


def bloon_of_set(bloonset: str) -> str | None:
    """A send set's bloon type: ``RedGroup1`` -> Red, ``MOABSpaced1`` -> MOAB (None: not a set name)."""
    m = re.match(r"^([A-Za-z]+?)(Group|Spaced)\d*$", str(bloonset or ""))
    return m.group(1) if m else None


def cell_bloon(w: Any) -> str | None:
    """A send cell's bloon type from the tree (``extra.bloon``, else ``extra.bloon_flag`` through the flag table)."""
    ex = _extra(w)
    if isinstance(ex.get("bloon"), str) and ex["bloon"]:
        return ex["bloon"]
    fl = ex.get("bloon_flag")
    if fl is not None:
        from bloonsim.constants import BLOON_TYPE_FLAGS

        return next((k for k, v in BLOON_TYPE_FLAGS.items() if v == int(fl)), None)
    return None


def greyed(w: Any) -> str | None:
    """Why the client shows widget ``w`` as not usable (ui-tree-2: ``Widget.grey``, a shop card's ``available``
    False with its ``availability`` code, a locked / disabled extra), None when it looks usable."""
    ex = _extra(w)
    if ex.get("available") is False:  # CTowerSelectionButtons +0x1a0 = CheckTowerAvailability (derived row shop_card)
        return (f"unavailable (availability {ex.get('availability')}: CheckTowerAvailability non-zero = none left / "
                f"unaffordable by the card's cost mode)")
    for k in ("locked", "disabled"):
        if ex.get(k):
            return k
    if ex.get("grey") or getattr(w, "grey", False) is True:
        return "greyed"
    return None


def upgrade_state(snap: Any, w: Any) -> str | None:
    """The upgrade box's state around button ``w`` (ui-tree-2 ``extra.upgrade_state``: ``available`` /
    ``unaffordable`` / ``locked``, from the box sprite on the button, its parent CTowerUpgradeButtons or a child)."""
    near = [w]
    p = getattr(w, "parent", None)
    ws = list(getattr(snap, "widgets", ()) or ())
    if isinstance(p, int) and 0 <= p < len(ws) and getattr(ws[p], "kind", "widget") != "screen":
        near.append(ws[p])
    sub = getattr(snap, "subtree", None)
    if callable(sub):
        try:
            near += list(sub(w))
        except Exception:  # noqa: BLE001 - a fake without a subtree: the button and its parent
            pass
    for x in near:
        s = _extra(x).get("upgrade_state")
        if s:
            return str(s)
    return None


#: CTowerUpgradeButtons_Tablet::SetAvailability's texts of the disabled states (derived rule upgrade_states)
UPGRADE_STATE_TEXTS: dict[str, str] = {"CAN'T\nAFFORD": "unaffordable", "UPGRADE\nPATH\nCLOSED": "path closed",
                                       "LOCKED": "locked", "XP TO\nUNLOCK": "xp to unlock", "MAX\nUPGRADES": "max upgrades"}


def upgrade_reason(snap: Any, w: Any, holder_cls: str = "CTowerUpgradeButtons_Tablet") -> str | None:
    """Why the Tablet panel shows upgrade button ``w`` disabled: the state / name text of its
    CTowerUpgradeButtons_Tablet (``SetAvailability``: CAN'T\\nAFFORD, UPGRADE\\nPATH\\nCLOSED, LOCKED, XP TO\\nUNLOCK,
    MAX\\nUPGRADES); None when no such text is in the tree."""
    ws = list(getattr(snap, "widgets", ()) or ())
    holder = None
    p = getattr(w, "parent", None)
    while isinstance(p, int) and 0 <= p < len(ws):
        if str(getattr(ws[p], "cls", "")) == holder_cls:
            holder = ws[p]
            break
        p = getattr(ws[p], "parent", None)
    if holder is None:
        return None
    for x in ws:
        if _under(x, holder) and str(getattr(x, "text", "") or "") in UPGRADE_STATE_TEXTS and getattr(x, "visible", True):
            return UPGRADE_STATE_TEXTS[str(x.text)]
    return None


def texture_grey_only(w: Any, row_id: str = "upgrade_button") -> bool:
    """The widget is "greyed" only by its texture's name: visible, enabled, no locked / disabled / unavailable extra,
    and its sprite is one of derived row ``row_id``'s own textures. The Tablet upgrade button's CSpriteButton is built
    on ``upgrade_box_red_greyscale`` (ctor 0x1002e6429) and tinted at run time, so the walker's grey-name rule
    (``ui_tree.GREY_SPRITE``) marks it grey in every state; the derived rule is that it is enabled exactly in
    SetAvailability state 0 (bench_ui_3 row 3: FirstUpgrade enabled, cash 250 >= 200 at tick 729, refused as
    greyed)."""
    if not getattr(w, "visible", False) or not getattr(w, "enabled", False):
        return False
    ex = _extra(w)
    if ex.get("available") is False or ex.get("locked") or ex.get("disabled"):
        return False
    try:
        own = set(derived_row(row_id).get("sprites") or ())
    except KeyError:
        return False
    sp = _sprite(w)
    return bool(sp) and sp in own


def upgrade_grey_reason(what: str, *, panel: str | None = None, box: str | None = None, sprite: str = "",
                        cash: float | None = None, price: float | None = None) -> str:
    """Why an upgrade button is not usable, in one text: the panel's state text (``panel``: unaffordable / path
    closed / locked / xp to unlock / max upgrades, :func:`upgrade_reason`), else the box state (``box``,
    :func:`upgrade_state`), else the memory's cash against the price; e.g. ``upgrade path 1 unaffordable: cash 100 <
    200 (box upgrade_box_red_greyscale)``. No derived reason and the cash covers the price: says so."""
    cash_txt = None
    short = cash is not None and price is not None and float(cash) + 1e-6 < float(price)
    if cash is not None and price is not None:
        cash_txt = f"cash {float(cash):g} {'<' if short else '>='} {float(price):g}"
    why = panel or (box if box not in (None, "available") else None)
    if short and why in (None, "unaffordable"):
        head = f"unaffordable: {cash_txt}"
    elif why == "unaffordable":
        head = "unaffordable by the panel" + (f" (memory {cash_txt})" if cash_txt else "")
    elif why is not None:
        head = why + (f" ({cash_txt})" if cash_txt else "")
    else:
        head = "unavailable with no derived reason (no state text, no box state" + (
            f", {cash_txt}: not the cash)" if cash_txt else ", price or cash unknown)")
    return f"{what} {head} (box {sprite or 'grey'})"


def target_mode_of_text(text: str, names: "UINames") -> str | None:
    """The targeting mode a ``target_box`` text names: ``Target: <mode>`` (FlagToString of the mode, the
    TARGET_MODE_FLAGS names), ``Set Target`` (ManualActive), ``Follow Mouse`` / ``Follow Touch`` (ManualPassive);
    None for any other text."""
    t = str(text or "")
    if t.startswith(names.target_prefix):
        return t[len(names.target_prefix):].strip() or None
    return dict(names.target_specials).get(t.strip())


def toggle_state(w: Any, keys: Sequence[str]) -> bool | None:
    """A toggle widget's on / off state from its ``extra`` (None: the tree does not say)."""
    ex = _extra(w)
    for k in keys:
        if k in ex and ex[k] is not None:
            v = ex[k]
            if isinstance(v, str):
                return v.strip().lower() in ("1", "true", "on", "yes", "checked", "selected")
            return bool(v)
    return None


# ------------------------------------------------------------------------------------------------------------------
# steps and the executor
# ------------------------------------------------------------------------------------------------------------------
class UIAbort(RuntimeError):
    """A UI step could not go on (the widget gone or disabled, a panel that will not close, the wrong tower's panel).
    ``sent``: input of this action had been posted (the result is ``failed``; else ``refused``, reason ``plan: ...``)."""

    def __init__(self, msg: str, *, sent: bool = False) -> None:
        super().__init__(msg)
        self.sent = bool(sent)


@dataclass(frozen=True)
class UIStep:
    """One located gesture: ``run(io) -> bool`` (input posted) reads the tree, clears the way and posts through
    ``io`` (the actuator's input gate). Carries ``Step``'s attributes so the executor's generic code reads it."""

    note: str
    run: Callable[[Any], bool]
    kind: str = UI_STEP
    pt: Any = None
    key: Any = None
    seconds: float = 0.0
    check: Any = None
    timeout: float = 0.0
    gap: Any = None  # the gesture paces its own inputs (UIActionPlanner._pace)


class UIExecutor(AsyncExecutor):
    """``AsyncExecutor`` (its queue rules unchanged) that runs :class:`UIStep`s and keeps each order's evidence list
    (``evidence[seq]``, filled by the planner while it plans and runs the order). A :class:`UIAbort` ends the order:
    ``plan: <why>`` when nothing of it was posted (refused), ``ui: <why>`` after input (failed)."""

    #: [enact-housekeep] the worker's idle call (``AsyncExecutor._idle``) at most every ``idle_poll_s`` s
    idle_poll_s: float | None = 1.0

    def __init__(self, *a: Any, idle_poll_s: float | None = 1.0, **kw: Any) -> None:
        self.idle_poll_s = idle_poll_s  # before the worker starts (super().__init__)
        #: [enact-housekeep] the idle step (set by :class:`UIEnactor`: :meth:`UIEnactor.housekeep`)
        self.on_idle: Callable[[], Any] | None = None
        super().__init__(*a, **kw)
        self.evidence: dict[int, list[dict[str, Any]]] = {}

    def busy(self) -> bool:
        """An order queued or being enacted (its ticket taken off the queue and not finished yet)."""
        return bool(self._q.unfinished_tasks) or getattr(self.planner, "cur_ticket", None) is not None

    def _idle(self) -> None:
        fn = self.on_idle
        if fn is not None and not self.busy():
            fn()

    def _do(self, s: Any, t: Any) -> None:
        if getattr(s, "kind", None) == UI_STEP:
            if s.run(self.backend):
                t.t_last_input = self.clock()
            return
        super()._do(s, t)

    def _run_ticket(self, t: Any) -> None:
        ev: list[dict[str, Any]] = []
        self.evidence[t.seq] = ev  # before anything can finish the ticket: its row reads it
        if len(self.evidence) > 4096:
            for k in sorted(self.evidence)[:1024]:
                self.evidence.pop(k, None)
        bind = getattr(self.planner, "bind_evidence", None)
        if callable(bind):
            bind(ev)
        if hasattr(self.planner, "latest") and self.planner.latest is None:  # a refusal's cash: the newest frame's
            self.planner.latest = lambda: self._latest
        if hasattr(self.planner, "next_order") and self.planner.next_order is None:  # the panel kept open for it
            self.planner.next_order = self.peek_next
        if hasattr(self.planner, "next_ticket") and self.planner.next_ticket is None:  # a burst's first send
            self.planner.next_ticket = self.peek_next_ticket
        if hasattr(self.planner, "cur_ticket"):
            self.planner.cur_ticket = t
        try:
            super()._run_ticket(t)
        except UIAbort as e:
            sent = bool(e.sent) or t.t_last_input is not None
            ev.append({"abort": str(e), "sent": sent})
            self._inputs_done(t)
            self._finish(t, ExecResult(t.action, False, f"{'ui' if sent else 'plan'}: {e}", (), 1))
        finally:
            if callable(bind):
                bind(None)
            if hasattr(self.planner, "cur_ticket"):
                self.planner.cur_ticket = None

    def peek_next_ticket(self) -> Any | None:
        """The next queued ticket (None: nothing queued): a Bloon Boost's planner reads whether a kill burst's send
        follows it (its ``gap_s``, ``decision``)."""
        with self._q.mutex:
            for t in self._q.queue:
                if t is not None:
                    return t
        return None


class UIScreenActuator(ScreenActuator):
    """``ScreenActuator`` whose rows carry the order's ``evidence`` (:class:`UIExecutor`)."""

    def _row(self, t: Any) -> dict[str, Any]:
        row = super()._row(t)
        store = getattr(self.executor, "evidence", None)
        row["evidence"] = (store.pop(int(t.seq), None) if isinstance(store, dict) else None) or []
        return row

    def housekeep_row(self, reason: str, evidence: list[dict[str, Any]], *, ok: bool) -> None:
        """[enact-housekeep] A ``Housekeep`` row in act.jsonl (the idle enactor closed the rules popup), as
        ``guard_row`` writes a ``PanelGuard`` one; ``tick`` = the newest frame's; the line on ``echo`` too."""
        obs = getattr(self._last, "observation", None)
        tick = int(getattr(obs, "tick", -1)) if obs is not None else -1
        row = self._row_refused(None, _Meta(-1, tick, False, None), self.clock(), reason)
        row.update({"kind": "Housekeep", "action": "Housekeep()", "ok": bool(ok), "evidence": list(evidence)})
        self._write(row)
        if self.echo is not None:
            self.echo(reason)


# ------------------------------------------------------------------------------------------------------------------
# the planner
# ------------------------------------------------------------------------------------------------------------------
class _UIPlans(ActionPlanner):
    """Sits between ``MemoryActionPlanner`` and ``ActionPlanner`` in :class:`UIActionPlanner`'s MRO: the memory
    planner's ``plan`` (power / toggle refusals, ``place_point``, the CollectAt hover, the memory predicate in place of
    the ``verify`` placeholder) calls this ``plan`` for the gesture."""

    def plan(self, action: Any, est: Any) -> list[Any]:  # noqa: D401 - the gesture of ``action``
        fn = getattr(self, f"_plan_{type(action).__name__}", None)
        if fn is None:
            raise PlanError(f"unsupported action {action!r}")
        return fn(action, est)


def _verify() -> Step:
    return Step("verify", note="memory")


@dataclass
class UIActionPlanner(MemoryActionPlanner, _UIPlans):
    """The UI-tree gestures of every kind with ``MemoryActionPlanner``'s memory predicates (module docstring).

    ``ui``: ``snapshot()``; ``to_window``: game screen units -> window points (None: the window is not there);
    ``field_map``: a :class:`FieldMap`, a callable returning one, or None = from ``importer.ctx`` at every plan.
    ``calib`` stays None (no layout, no calibration table)."""

    ui: Any = None
    to_window: Callable[[float, float], Any] | None = None
    field_map: Any = None
    names: UINames = field(default_factory=UINames)
    #: tree polling: a panel appearing after the tower click, a panel / popup gone after Escape, a page turned
    ui_poll_s: float = 0.01
    ui_wait_s: float = 0.5
    select_wait_s: float = 0.5
    #: tower clicks repeated when no panel opened within ``select_wait_s`` (then the order is aborted)
    select_retries: int = 2
    #: after a placement: how long to look for the placed tower's panel (then Escape); a later panel is closed by the
    #: next action's guard
    place_panel_wait_s: float = 0.25
    #: after the placement hover: how long to wait for the next frame before reading the ghost's verdict
    ghost_wait_s: float = 0.1
    #: the ghost's verdict counts only once its ``ghost_pos`` is within ``ghost_at_tol`` game units of the target
    #: (E10 match 5: all 13 red refusals were read with the ghost still at the shop card); wait ``ghost_arrive_s``
    #: re-reading every ``ghost_poll_s``, re-send the move once, wait again, then click anyway (memory verifies)
    ghost_at_tol: float = 10.0
    ghost_arrive_s: float = 0.6
    ghost_poll_s: float = 0.05
    guard_rounds: int = 3
    max_page_clicks: int = 8
    #: :data:`CLICK_CLEARANCE` (a click point's distance from the other screens' buttons over its widget)
    click_clearance: float = CLICK_CLEARANCE
    #: widget clicks at a random point of the rect's inner :data:`CLICK_INNER` (:func:`jitter_click_point`; needs
    #: ``human``, whose RNG it draws on)
    click_jitter: bool = True
    #: a HUD widget at most this many square units big that contains a field point covers it (placements refused)
    cover_max_area: float = 0.2 * 512.0 * 384.0
    #: tower type -> its ability icons (AbilityIcons.json Items: Icon / AltIcon); None: the data file, else {}
    ability_icons: Mapping[str, tuple[str, ...]] | None = None
    #: the income boost buttons ((cost, boost) per index; None: the data file, else :data:`DEFAULT_BOOSTS`)
    boosts: tuple[tuple[float, float], ...] | None = None
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    #: the executor's newest stamped frame (set by :class:`UIExecutor`): a panel refusal's memory cash
    latest: Callable[[], Any] | None = field(default=None, repr=False)
    #: the executor's next queued order's action (set by :class:`UIExecutor`, ``AsyncExecutor.peek_next``): an
    #: upgrade / targeting on the same tower keeps the panel open (no Escape, no select: :meth:`_run_keep_or_deselect`)
    next_order: Callable[[], Any] | None = field(default=None, repr=False)
    #: [enact-burst-prepage] the executor's next queued ticket and the ticket being run (set by :class:`UIExecutor`):
    #: a Bloon Boost whose next order is a decision-paced send (a kill burst) turns that send's page BEFORE the boost
    #: click (E10 match 5: 1.56 s lost to two NextPage clicks after the boost), and a burst held at the boost
    #: (``_held_burst``: its decision) refuses that decision's paced sends
    next_ticket: Callable[[], Any] | None = field(default=None, repr=False)
    cur_ticket: Any = field(default=None, repr=False)
    #: how long a Bloon Boost waits for the burst's first send to be queued (submitted right after it)
    burst_peek_s: float = 0.05
    #: [enact-housekeep] clicks on one rules popup's Continue before :meth:`housekeep` leaves it to the orders' guard
    housekeep_tries: int = 3
    _hk_tries: int = field(default=0, init=False, repr=False)
    _held_burst: Any = field(default=None, init=False, repr=False)
    #: [WithdrawBank] why the bank's panel had no CollectBalance (set once, at the first such panel): every later
    #: WithdrawBank is refused ``unsupported`` (the decision side's ``withdraw_on`` then stops the withdrawals)
    withdraw_missing: str | None = field(default=None, init=False, repr=False)
    _ev: Any = field(default=None, init=False, repr=False)

    # ---- the executor's hooks ---------------------------------------------------------------------------------
    def bind_evidence(self, ev: list | None) -> None:
        self._ev = ev

    def _evidence(self) -> list[dict[str, Any]]:
        if self._ev is None:
            self._ev = []
        return self._ev

    # the layout-era hooks: no layout, no screen-class guard, no blind deselect, no mortar aim
    def button_pt(self, key: str) -> tuple[float, float]:
        raise PlanError(f"UIActionPlanner has no layout button {key!r} (widgets come from the UI tree)")

    def before_click(self, x: float, y: float, io: Any) -> None:
        return None

    def pending_reason(self, action: Any) -> str | None:
        return None

    def can_aim_mortar(self) -> bool:
        return False

    def place_selects(self) -> bool:
        return False

    def _deselect(self) -> list[Step]:
        return []

    def _aim_steps(self, action: Any, est: Any) -> list[Step]:
        raise PlanError(f"SetAimPoint: {UI_UNSUPPORTED['SetAimPoint']}")

    @property
    def opt(self) -> dict:
        return {}

    # ---- geometry ---------------------------------------------------------------------------------------------
    def current_field(self) -> FieldMap | None:
        fm = self.field_map
        if callable(fm) and not isinstance(fm, FieldMap):
            fm = fm()
        if fm is None:
            fm = FieldMap.from_context(getattr(self.importer, "ctx", None))
        return fm

    def _field(self) -> FieldMap:
        fm = self.current_field()
        if fm is None:
            raise PlanError("field mapping unknown: no CMap rect for our slot (match record rect{slot}_a..d / "
                            "importer.ctx.rects): not guessed")
        return fm

    def window_pt(self, gp: Sequence[float]) -> tuple[float, float]:
        """Game screen units -> window points through ``to_window`` (:class:`UIAbort` when the window is not
        there)."""
        try:
            p = self.to_window(float(gp[0]), float(gp[1])) if self.to_window is not None else None
        except Exception as e:  # noqa: BLE001 - a window that went away mid-gesture ends the action
            raise UIAbort(f"to_window({gp[0]:.1f}, {gp[1]:.1f}): {type(e).__name__}: {e}") from e
        if p is None:
            raise UIAbort(f"to_window({gp[0]:.1f}, {gp[1]:.1f}): no window (moved off-screen, minimised or gone)")
        return float(p[0]), float(p[1])

    def field_pt(self, x: float, y: float, side: str | None = None) -> tuple[float, float]:
        """A side-local point of our field -> window points (``MemoryActionPlanner``'s CollectAt hover uses it)."""
        try:
            return self.window_pt(self._field().to_game(x, y))
        except UIAbort as e:
            raise PlanError(str(e)) from e

    # ---- the tree ---------------------------------------------------------------------------------------------
    def _snapshot(self) -> Any:
        if self.ui is None:
            return None
        try:
            return self.ui.snapshot()
        except Exception:  # noqa: BLE001 - an unreadable tree is "no snapshot"
            return None

    def _snap_plan(self) -> Any:
        s = self._snapshot()
        if s is None:
            raise PlanError("the UI tree is unavailable (no snapshot: dylib not loaded or the ring stalled)")
        self._window_check(s, plan=True)
        end = [c for c in self.names.end_screens if self._roots(s, c)]
        if end:  # derived rows end_home / win_home / gameover_home: the match is over, nothing is enacted
            raise PlanError(f"the match is over: end screen {end[0]} in the UI tree (tick {getattr(s, 'tick', None)})")
        if getattr(s, "truncated", False):
            self._note(tree="truncated", screens=list(getattr(s, "truncated_screens", ()) or ()),
                       tick=getattr(s, "tick", None))
        return s

    def _window_check(self, snap: Any, *, plan: bool = False, sent: bool = False) -> None:
        """``Geometry.usable()`` (ui-no-focus-hold): only an unknown mapping (no valid geometry / inputScale / window
        frame) takes no click: refused at plan time (:class:`PlanError`), an abort before the next input at run time.
        The window state (occluded, minimised, not key / main, app inactive, another Space, the overlay) is
        informational: input goes through the in-process ring, which needs no focus; it goes into the evidence once
        each time it changes, never a refusal. A tree without a geometry is left to ``to_window``."""
        g = getattr(snap, "geometry", None)
        if g is None:
            return
        notes_fn = getattr(g, "window_notes", None)
        notes = tuple(notes_fn()) if callable(notes_fn) else ()
        if notes != getattr(self, "_win_notes", ()):
            self._win_notes = notes
            st = g.window_state() if callable(getattr(g, "window_state", None)) else {}
            self._note(step="window state", notes=list(notes), tick=getattr(snap, "tick", None),
                       window_state={k: v for k, v in st.items() if k != "frame"},
                       note="informational: the in-process input ring needs no focus")
        why_fn = getattr(g, "unusable_reason", None)
        if callable(why_fn):
            why = why_fn()
        else:
            usable = getattr(g, "usable", None)
            why = "no input mapping" if callable(usable) and not usable() else None
        if why is None:
            return
        self._note(step="window geometry unknown", why=why, tick=getattr(snap, "tick", None))
        msg = f"the window geometry is unknown ({why}): no click"
        if plan:
            raise PlanError(msg)
        raise UIAbort(msg, sent=sent)

    def _snap_run(self, *, sent: bool = False) -> Any:
        s = self._snapshot()
        if s is None:
            raise UIAbort("the UI tree is unavailable (no snapshot)", sent=sent)
        return s

    def _wait(self, pred: Callable[[Any], bool], timeout: float) -> Any:
        """The first snapshot for which ``pred`` holds, polling every ``ui_poll_s`` for ``timeout`` s (None)."""
        t_end = self.clock() + float(timeout)
        while True:
            s = self._snapshot()
            if s is not None and pred(s):
                return s
            if self.clock() >= t_end:
                return None
            self.sleep(self.ui_poll_s)

    @staticmethod
    def _find(snap: Any, pred: Callable[[Any], bool]) -> list[Any]:
        return list(snap.find(pred=pred))

    def _roots(self, snap: Any, cls: str) -> list[Any]:
        return self._find(snap, lambda w: str(getattr(w, "cls", "")) == cls)

    def _in_screen(self, snap: Any, cls: str, pred: Callable[[Any], bool]) -> list[Any]:
        roots = self._roots(snap, cls)
        out = [w for w in self._find(snap, pred) if any(_under(w, r) for r in roots)]
        return sorted(out, key=lambda w: (not getattr(w, "visible", False), int(getattr(w, "depth", 0))))

    def _panels(self, snap: Any) -> list[Any]:
        """The visible tower panels (:attr:`UINames.panel_classes`)."""
        rx = self.names.panel_classes
        return [w for w in self._find(snap, lambda w: bool(re.search(rx, str(getattr(w, "cls", "")))))
                if getattr(w, "visible", False)]

    def _is_rules(self, w: Any) -> bool:
        """A modal in-match popup with a derived close widget (CRuleSetPopup Continue, CConfirmationScreen
        ConfirmNo): closed before anything else, wherever the target is."""
        return self.names.close_of(str(getattr(w, "cls", ""))) is not None

    def _popups(self, snap: Any) -> list[Any]:
        try:
            pops = list(snap.popups() or ())
        except Exception:  # noqa: BLE001 - a tree without the popup list: the rules popup by class only
            pops = []
        pops += self._roots(snap, self.names.rules_popup) + self._roots(snap, self.names.confirm_popup)
        out, seen = [], set()
        for p in pops:
            if getattr(p, "visible", False) and _path(p) not in seen:
                seen.add(_path(p))
                out.append(p)
        return sorted(out, key=lambda p: not self._is_rules(p))

    def _close_widget(self, snap: Any, popup: Any) -> Any:
        """The popup's derived close widget (CRuleSetPopup "Continue", CConfirmationScreen "ConfirmNo", never
        ConfirmYes / DontShowCheck); None for a popup without one (the guard then presses Escape)."""
        name = self.names.close_of(str(getattr(popup, "cls", "")))
        if name is None:
            return None
        c = [w for w in self._find(snap, lambda w: _under(w, popup) and _named(w, (name,)))
             if getattr(w, "visible", False)]
        c.sort(key=lambda w: (not getattr(w, "enabled", False), int(getattr(w, "depth", 0))))
        return c[0] if c else None

    def _blocker(self, snap: Any, w: Any, gp: tuple[float, float] | None) -> tuple[str, Any, str] | None:
        """What must close before a click on widget ``w`` (or the game point ``gp``): the rules popup; a popup whose
        rect holds the point (``w`` not inside it); a tower panel when ``w`` is not one of its widgets (a field point:
        when the panel's rect holds it)."""
        for p in self._popups(snap):
            if w is not None and (_under(w, p) or _path(w) == _path(p)):
                continue
            if self._is_rules(p) or _inside(gp, _rect(p)):
                return "popup", p, f"popup {p.cls} ({p.name})"
        for pn in self._panels(snap):
            if w is not None and (_under(w, pn) or _path(w) == _path(pn)):
                continue
            if w is None and not _inside(gp, _rect(pn)):
                continue
            return "panel", pn, f"tower panel {pn.cls}"
        cov_fn = getattr(snap, "covered_by", None)
        if w is not None and callable(cov_fn) and hasattr(w, "screen_index") and getattr(w, "visible", False):
            try:
                cov = cov_fn(w)  # ui-tree-2: the client's draw order (a modal popup above, else the top touch target)
            except Exception:  # noqa: BLE001 - no draw order: the class lists above decided
                cov = None
            if cov is not None:
                if getattr(cov, "kind", "widget") == "screen":
                    return "popup", cov, f"popup {cov.cls} drawn over the target"
                pn = next((p for p in self._panels(snap) if _under(cov, p)), None)
                if pn is not None:
                    return "panel", pn, f"tower panel {pn.cls} drawn over the target"
                return "cover", cov, f"{wjson(cov)['path']} drawn over the target"
        return None

    def _hud_cover(self, snap: Any, gp: tuple[float, float]) -> Any:
        """A visible, enabled HUD widget (not a big container, not a popup / panel: the guard closes those) whose rect
        holds the game point ``gp``."""
        def covers(w: Any) -> bool:
            if not (getattr(w, "visible", False) and getattr(w, "enabled", False)):
                return False
            if getattr(w, "kind", "widget") == "screen":
                return False
            if hasattr(w, "touch") and not (getattr(w, "touch", False) or getattr(w, "button", False)):
                return False  # ui_tree: only a widget that takes touches (IInput) eats the click; a sprite does not
            x, y, ww, h = _rect(w)
            return 0.0 < ww * h <= self.cover_max_area and _inside(gp, (x, y, ww, h))
        skip = self._popups(snap) + self._panels(snap)
        for w in self._find(snap, covers):
            if any(_under(w, s) or _path(w) == _path(s) for s in skip):
                continue
            return w
        return None

    # widgets by role (the derived table's tokens: rows shop_card, send_cell, prev_page / next_page, camo_toggle /
    # regen_toggle, power_button, income_button, upgrade_button, sell_button, target_box, next_target, ability_button)
    def missing(self, snap: Any, screen_cls: str | None, what: str) -> str:
        """The refusal text for a widget the tree does not show: what was looked for and the button-like widgets of
        that screen (no blind input); also noted in the evidence."""
        dump = dump_buttons(snap, screen_cls)
        self._note(missing=what, screen=screen_cls, buttons=dump, tick=getattr(snap, "tick", None))
        on = f"under {screen_cls}" if screen_cls else "in the UI tree"
        return f"{what}: not {on} (tick {getattr(snap, 'tick', None)}); its buttons: {dump[:12]}"

    def shop_cards(self, snap: Any) -> list[Any]:
        """The shop cards in tree order (= the CDynamicScroller's AddItem order = the match's tower list order)."""
        cls = self.names.shop_card_cls
        roots = self._roots(snap, self.names.shop_screen)
        return [w for w in self._find(snap, lambda w: str(getattr(w, "cls", "")) == cls)
                if any(_under(w, r) for r in roots)]

    def shop_card(self, snap: Any, tower: str) -> Any:
        """The unnamed CTowerSelectionButtons whose ``extra.tower`` (+0x158, the match's tower-list string) is
        ``tower`` (row shop_card)."""
        keys = self.names.card_keys
        c = [w for w in self.shop_cards(snap) if any(str(_extra(w).get(k) or "") == tower for k in keys)]
        c.sort(key=lambda w: not getattr(w, "visible", False))
        return c[0] if c else None

    def card_order_problem(self, snap: Any, tower: str, loadout: Sequence[str]) -> str | None:
        """The derived shop order rule: card i is the loadout's tower i. A contradiction (the card of ``tower`` at
        another index than ``tower``'s loadout index) is reported, None when consistent or not checkable."""
        if not loadout or tower not in loadout:
            return None
        names = [str(_extra(w).get("tower") or "") for w in self.shop_cards(snap)]
        if not all(names) or len(names) != len(loadout):
            return None
        idx = names.index(tower) if tower in names else -1
        if idx != list(loadout).index(tower):
            return f"shop order {names} is not the loadout order {list(loadout)}"
        return None

    def send_cells(self, snap: Any) -> list[Any]:
        nm = self.names
        return self._in_screen(snap, nm.send_screen, lambda w: str(getattr(w, "name", "")) == nm.cell_name
                               and str(getattr(w, "cls", "")) in (nm.cell_cls, ""))

    def send_columns(self, snap: Any) -> list[list[Any]]:
        """The send scroller's columns, each a list of its cells by y (row 0 = the upper): by the cells'
        CBloonButtonScrollerItem parent in tree order (CreateScroller adds one item per column, in order); a tree
        without the item parents: clustered by x."""
        cells = sorted(self.send_cells(snap), key=lambda w: getattr(w, "index", 0))
        ws = list(getattr(snap, "widgets", ()) or ())
        by_item: dict[int, list[Any]] = {}
        loose: list[Any] = []
        for c in cells:
            p = getattr(c, "parent", None)
            if isinstance(p, int) and 0 <= p < len(ws) and str(getattr(ws[p], "cls", "")) == self.names.cell_item_cls:
                by_item.setdefault(p, []).append(c)
            else:
                loose.append(c)
        if by_item and not loose:
            cols = [by_item[k] for k in sorted(by_item)]
        else:
            cols = []
            w0 = max((_rect(c)[2] for c in cells), default=1.0) or 1.0
            for c in sorted(cells, key=lambda c: _center(c)[0]):
                if cols and abs(_center(c)[0] - _center(cols[-1][0])[0]) < w0 / 2.0:
                    cols[-1].append(c)
                else:
                    cols.append([c])
        return [sorted(col, key=lambda c: _center(c)[1]) for col in cols]

    def send_cell(self, snap: Any, bloonset: str) -> Any:
        """The cell of ``bloonset`` (row send_cell, rule send_grid): column c of the scroller holds Top[c] over
        Bottom[c]; the cell must carry the set's bloon type (``extra.bloon`` / ``bloon_flag``); None otherwise."""
        place = send_place(bloonset)
        want = bloon_of_set(bloonset)
        if place is None or want is None:
            return None
        c, row = place
        top, bottom = send_grid()
        cols = self.send_columns(snap)
        if c >= len(cols):
            return None
        col = cols[c]
        rows_here = [r for r, names in enumerate((top, bottom)) if c < len(names)]
        cell = None
        if len(col) == len(rows_here) and row in rows_here:
            cell = col[rows_here.index(row)]
        else:  # a cell missing from the column: the one of the set's bloon type when it is unique
            same = [x for x in col if _norm(cell_bloon(x)) == _norm(want)]
            cell = same[0] if len(same) == 1 else None
        if cell is None or _norm(cell_bloon(cell)) != _norm(want):
            return None
        return cell

    def unlock_round(self, bloonset: str) -> int | None:
        """The set's unlock round under the match rules (``BloonSetDef.effective_unlock_round``), None unknown."""
        try:
            return int(self.gd.send(bloonset).effective_unlock_round(self.gd.rules))
        except Exception:  # noqa: BLE001 - no send data: the reason names no round
            return None

    def cell_state(self, snap: Any, cell: Any, bloonset: str, obs: Any = None) -> dict[str, Any]:
        """The send cell's state as the client shows it (E10 match 4's real tree): ``locked`` = its padlock
        (``extra.locked``, CBloonButton +0x250 shown: the set's unlock round not reached), ``shown`` = its column is
        on the page between the chevrons; ``enabled`` (CBaseButton) is the PAGE, not the lock: the scroller disables
        every column off the page shown (column 4, drawn under NextPage, is visible and disabled; PinkGroup1 was
        refused 148 times as "disabled" while unlocked and one NextPage away). ``refusal``: the reason text when the
        cell cannot be sent (padlock; disabled on the page shown), None when it can (after a page turn when not
        shown)."""
        where = send_where(bloonset) or {}
        txt = f"cell for {bloonset} ({where.get('text', '?')})"
        locked = bool(_extra(cell).get("locked"))
        shown = self._shown(snap, cell)
        rnd = getattr(obs, "round", None) if obs is not None else None
        tick = getattr(snap, "tick", None)
        refusal = None
        if locked:
            u = self.unlock_round(bloonset)
            refusal = (f"{txt} is locked (padlock shown, {wjson(cell)['path']}, tree tick {tick}): unlock round "
                       f"{'?' if u is None else u}, round {'?' if rnd is None else rnd}")
        elif shown and not getattr(cell, "enabled", False):
            refusal = (f"{txt} is disabled on the page shown with no padlock ({wjson(cell)['path']}, tree tick "
                       f"{tick}, round {'?' if rnd is None else rnd})")
        return {"where": where.get("text"), "locked": locked, "shown": shown,
                "enabled": bool(getattr(cell, "enabled", False)), "refusal": refusal}

    def send_widget(self, snap: Any, names: Sequence[str]) -> Any:
        c = self._in_screen(snap, self.names.send_screen, lambda w: _named(w, names))
        return c[0] if c else None

    def toggle(self, snap: Any, key: str) -> Any:
        return self.send_widget(snap, self.names.camo if key == "camo" else self.names.regrow)

    def chevron(self, snap: Any, direction: str) -> Any:
        return self.send_widget(snap, self.names.next_page if direction == "next" else self.names.prev_page)

    def _power_of(self, w: Any) -> str | None:
        """A power button's power: ``extra.power`` (the trace's names), else its flag (``extra.power_flag``, else the
        decimal of its name "Power_<flag>") through the importer's name tables."""
        ex = _extra(w)
        for k in self.names.power_keys:
            if ex.get(k):
                return str(ex[k])
        flag = ex.get("power_flag")
        name = str(getattr(w, "name", "") or "")
        if flag is None and name.startswith(self.names.power_name_prefix):
            try:
                flag = int(name[len(self.names.power_name_prefix):])
            except ValueError:
                flag = None
        names = getattr(getattr(self.importer, "ctx", None), "names", None)
        fn = getattr(names, "power", None)
        if flag is None or not callable(fn):
            return None
        try:
            s = str(fn(int(flag)))
        except Exception:  # noqa: BLE001 - an unknown flag: no name
            return None
        return None if not s or s.startswith("?") else s

    def power_buttons(self, snap: Any) -> list[Any]:
        cls = self.names.power_button_cls
        return self._find(snap, lambda w: str(getattr(w, "cls", "")) == cls)

    def power_button(self, snap: Any, power: str, index: int | None = None) -> Any:
        """The CPowerButton "Power_<flag>" whose power is ``power`` (row power_button; ``index`` is not used: the
        buttons' x order is not derived)."""
        hits = [w for w in self.power_buttons(snap) if self._power_of(w) == power]
        hits.sort(key=lambda w: (not getattr(w, "visible", False), int(getattr(w, "depth", 0))))
        return hits[0] if hits else None

    def boost_button(self, snap: Any, index: int, boost: float | None) -> Any:
        """The CIncomeBoostButton "Income" of IncomeBoostButtons.json row ``index``: ``extra.index`` (from its +0x260
        cost / +0x270 boost), else the button whose child text reads "+<boost>" (its "+%lu" label)."""
        nm = self.names

        def is_boost(w: Any) -> bool:
            return str(getattr(w, "cls", "")) == nm.boost_cls or str(getattr(w, "name", "")) == nm.boost_name
        btns = self._in_screen(snap, nm.income_screen, is_boost)
        by_index = [w for w in btns if _extra(w).get("index") == index]
        if by_index:
            return by_index[0]
        if boost is None:
            return None
        label = f"+{boost:g}"
        for w in btns:
            if any(str(getattr(x, "text", "") or "").strip() == label for x in self._find(snap, lambda x: _under(x, w))):
                return w
        return None

    def in_panel(self, snap: Any, panel: Any, names: Sequence[str]) -> Any:
        c = [w for w in self._find(snap, lambda w: _under(w, panel) and _named(w, names))]
        c.sort(key=lambda w: (not getattr(w, "visible", False), int(getattr(w, "depth", 0))))
        return c[0] if c else None

    def target_box(self, snap: Any, panel: Any) -> Any:
        """The panel's targeting box: the unnamed CSpriteButton whose sprite is ``target_box`` (row target_box)."""
        c = [w for w in self._find(snap, lambda w: _under(w, panel) and not str(getattr(w, "name", "") or "")
                                   and _sprite(w) == self.names.target_box_sprite)]
        return c[0] if c else None

    def target_readout(self, snap: Any, panel: Any) -> tuple[Any, str | None]:
        """(the text widget, the mode it names): the CTextObject under the target box (``Target: <mode>``), else any
        panel text of that shape; (None, None) when the tree shows none."""
        box = self.target_box(snap, panel)
        scope = box if box is not None else panel
        for w in self._find(snap, lambda w: _under(w, scope) and str(getattr(w, "text", "") or "")):
            m = target_mode_of_text(w.text, self.names)
            if m is not None:
                return w, m
        return None, None

    def ability_icons_of(self, tower_type: str) -> tuple[str, ...]:
        """The tower type's ability icons (AbilityIcons.json Items[tower]: Icon, AltIcon), from :attr:`ability_icons`
        or the data file."""
        if self.ability_icons is None:
            table: dict[str, tuple[str, ...]] = {}
            try:
                from bloonsim.ui.catalog import make_catalog

                items = (make_catalog(self.gd).raw("ScreenDefinitions/AbilitySelectionScreen/AbilityIcons.json")
                         or {}).get("Items") or {}
                for t, rows in items.items():
                    table[str(t)] = tuple(str(r[k]) for r in rows for k in ("Icon", "AltIcon") if r.get(k))
            except Exception:  # noqa: BLE001 - no data file: no icons (UseAbility refuses)
                table = {}
            self.ability_icons = table
        return tuple(self.ability_icons.get(tower_type, ()))

    def ability_button(self, snap: Any, tower_type: str) -> Any:
        """The shop screen's CAbilityButton "Ability" whose sprite is one of the tower type's icons (row
        ability_button)."""
        nm = self.names
        icons = set(self.ability_icons_of(tower_type))
        if not icons:
            return None
        # [E10 match 9b] the ability bar wherever the tree shows it (the shop screen's scroller, or a HUD bar outside
        # it), and the icon read from the button OR a widget under it: all 15 MOAB Assassin uses were refused with
        # three CAbilityButtons in the tree whose own sprite read "tower_thumbs_box" (the CSpriteButton's box part)
        btns = self._find(snap, lambda w: str(getattr(w, "cls", "")) == nm.ability_cls and _named(w, nm.ability))
        hits = [w for w in btns if _sprite(w) in icons or str(_extra(w).get("icon") or "") in icons]
        if not hits:
            for w in btns:
                if any(_sprite(c) in icons for c in self._find(snap, lambda c, w=w: _under(c, w))):
                    hits.append(w)
        # ability-icon: the walker reads the icon (+0x258 CSprite) into extra["icon"] and the ready count (+0x270) into
        # extra["ability_ready"]; a button known to be cooling sorts after a ready one (absent = unknown, not last)
        hits.sort(key=lambda w: (not getattr(w, "visible", False), not getattr(w, "enabled", False),
                                 _extra(w).get("ability_ready") is False))
        return hits[0] if hits else None

    def panel_identity(self, snap: Any, panel: Any) -> dict[str, Any]:
        """What the tree says the panel's tower is: ``tower_id`` (the game's id, CTowerUpgradeScreen_Tablet +0x4f8 ->
        +0x110) / ``tower_type`` (the trace's name of its +0x118 flag); empty: unknown."""
        ex, nm = _extra(panel), self.names
        out: dict[str, Any] = {}
        for k in nm.panel_tower_id_keys:
            if ex.get(k) is not None:
                out["tower_id"] = ex[k]
                break
        for k in nm.panel_tower_type_keys:
            if ex.get(k):
                out["tower_type"] = str(ex[k])
                break
        return out

    def _id_map(self) -> Mapping[int, int] | None:
        """Our slot's game tower id -> engine tower id (``importer.tower_ids``), None when unknown."""
        ids = getattr(self.importer, "tower_ids", None)
        ctx = getattr(self.importer, "ctx", None)
        slot = int(getattr(ctx, "local_slot", -1)) if ctx is not None else -1
        try:
            m = None if ids is None or slot not in (0, 1) else ids[slot]
        except (TypeError, AttributeError, IndexError, KeyError):
            return None
        return m if isinstance(m, Mapping) else None

    def panel_is(self, ident: Mapping[str, Any], tv: Any) -> bool | None:
        """Whether the panel named by ``ident`` is tower ``tv``'s: False on a contradiction (a game id that is not
        ``tv``'s in the importer's map, another type), True on a positive id or type match, None when the tree does not
        say."""
        verdict: bool | None = None
        ids = self._id_map()
        if "tower_id" in ident and ids is not None:
            try:
                gid = int(ident["tower_id"])
            except (TypeError, ValueError):
                gid = None
            if gid is not None:
                eid = ids.get(gid)
                if eid is None or int(eid) != int(tv.id):
                    return False
                verdict = True
        if "tower_type" in ident:
            want = {_norm(tv.type_name)}
            disp = self._display_name(tv.type_name)
            if disp:
                want.add(_norm(disp))
            if _norm(ident["tower_type"]) not in want:
                return False
            verdict = True if verdict is None else verdict
        return verdict

    def _display_name(self, type_name: str) -> str | None:
        try:
            raw = dict(self.gd.towers[type_name].raw or {})
            return str(raw.get("Name") or raw.get("DisplayName") or "") or None
        except Exception:  # noqa: BLE001 - no data: the type name only
            return None

    # ---- run-time gestures (each returns whether input was posted) ----------------------------------------------
    def _note(self, **kw: Any) -> None:
        self._evidence().append(kw)

    # ---- input pacing (screen.actuator module docstring: every input waits its sampled gap) ------------------
    def _pace(self, kind: str | None, what: str = "") -> None:
        p = self.pacer
        if p is not None:
            p.before(kind, what)

    def _posted(self, kind: str = "click") -> None:
        p = self.pacer
        if p is not None:
            p.after(kind)

    def _settle(self, what: str = "") -> None:
        """The order's between-actions gap, waited before the tree is read for its first input."""
        p = self.pacer
        if p is not None:
            p.settle(what)

    def _escape(self, io: Any, why: str, snap: Any = None) -> None:
        self._pace("key", "escape")
        io.key("escape")
        self._posted("key")
        self._note(step="escape", why=why, tick=getattr(snap, "tick", None))

    def _click(self, io: Any, snap: Any, w: Any, what: str, *, require_top: bool = False,
               gap: str | None = "button_to_button") -> None:
        """Click widget ``w`` at :func:`click_point` (its centre unless another screen's button lies under it: the
        client gives a touch to every screen's button under the point, E10 match 4), moved to a random point of its
        inner rect (:func:`jitter_click_point`, the clearance kept). No free point: aborted, nothing clicked.
        ``require_top``: the hit test (:meth:`Snapshot.top_at`) at the point must be ``w`` (or inside it), else
        aborted (a panel button clicked before its panel is drawn over the HUD). ``gap``: the gap kind before the
        click (the order's first input waits the between-actions gap instead)."""
        if _named(w, self.names.never_click):  # derived never_click rows (Quit = surrender, ConfirmYes, Rules, ...)
            # sent=False: the executor adds whether earlier steps of the order posted input (t_last_input)
            raise UIAbort(f"{what}: widget {wjson(w)['path']} is a never-click widget ({w.name}): not clicked")
        if self._flight_box(w):  # row flight_mode: the wide NextFlightMode box (over the Ability buttons)
            raise UIAbort(f"{what}: widget {wjson(w)['path']} is the flight-path box ({w.name}, "
                          f"{getattr(w.rect, 'w', None)} wide): never clicked")
        self._window_check(snap, sent=True)  # the first click of an order was checked by _clear (sent right there)
        gp, info = click_point(snap, w, self.click_clearance)
        if gp is None:
            over = [f"{c['name']} {c['rect']}" for c in info.get("conflicts", ()) if c["enabled"]]
            self._note(step=f"{what} no free point", widget=wjson(w), conflicts=info.get("conflicts"),
                       tick=getattr(snap, "tick", None))
            raise UIAbort(f"{what}: no point of widget {wjson(w)['path']} {wjson(w)['rect']} keeps "
                          f"{self.click_clearance:g} units from the enabled buttons of other screens over it ({over}): "
                          f"the click would reach them too; not clicked")
        jit = None
        rng = getattr(self.human, "rng", None) if self.click_jitter else None
        if rng is not None:
            gp, jit = jitter_click_point(snap, w, gp, info, rng, clearance=self.click_clearance)
        top_fn = getattr(snap, "top_at", None)
        if require_top and callable(top_fn):
            try:
                top = top_fn(gp[0], gp[1])
            except Exception:  # noqa: BLE001 - no draw order: the class lists decided
                top = None
            if top is not None and top is not w and not _under(top, w) and not _under(w, top):
                self._note(step=f"{what} hit test", widget=wjson(w), top=wjson(top), game=_pt(gp),
                           tick=getattr(snap, "tick", None))
                raise UIAbort(f"{what}: the hit test at game {gp[0]:.2f},{gp[1]:.2f} is {wjson(top)['path']} "
                              f"({getattr(top, 'name', '')}), not {wjson(w)['path']}: not clicked")
        self._pace(gap, what)
        wp = self.window_pt(gp)
        io.click(*wp)
        self._posted()
        ev: dict[str, Any] = dict(step=what, widget=wjson(w), game=_pt(gp), window=_pt(wp),
                                  tick=getattr(snap, "tick", None))
        if jit is not None:
            ev["jitter"] = jit
        if info.get("moved"):
            ev["click_point"] = {"centre": info.get("centre"), "clearance": info.get("clearance"),
                                 "inside_disabled": info.get("inside_disabled"),
                                 "avoided": [c["name"] + " " + str(c["rect"]) for c in info.get("conflicts", ())]}
        self._note(**ev)

    def _clear(self, io: Any, locate: Callable[[Any], Any] | None, point: tuple[float, float] | None,
               what: str, *, page_cover_ok: bool = False) -> tuple[Any, Any, bool]:
        """Close whatever must close before the click on ``locate(snap)`` (or the game ``point``): (snapshot, the
        located widget, input posted). :class:`UIAbort` after :attr:`guard_rounds` rounds. ``page_cover_ok``: the
        widget is only located, not clicked (a send cell off the page): a page chevron drawn over it is no blocker
        (E10 match 9b: 35 PinkGroup1 sends refused "PrevPage drawn over the target" on the page turn)."""
        posted, why = False, ""
        self._settle(what)
        for _ in range(max(1, int(self.guard_rounds))):
            snap = self._snap_run(sent=posted)
            w = locate(snap) if locate is not None else None
            gp = _center(w) if w is not None else point
            b = self._blocker(snap, w, gp)
            if b is None:
                self._window_check(snap, sent=posted)
                return snap, w, posted
            kind, bw, why = b
            if kind == "cover" and page_cover_ok and _named(bw, self.names.prev_page + self.names.next_page):
                self._window_check(snap, sent=posted)
                return snap, w, posted
            if kind == "cover":  # not a popup / panel the guard can close: the click would land on it
                raise UIAbort(f"{what}: {why}: not clicked", sent=posted)
            close = self._close_widget(snap, bw) if kind == "popup" else None
            if close is not None:
                self._click(io, snap, close, f"close {bw.cls} before {what}", gap="hud_field")
            else:
                self._escape(io, f"{why} up before {what}", snap)
            posted = True
            path, cls = _path(bw), str(getattr(bw, "cls", ""))
            self._wait(lambda s: not any(_path(x) == path and getattr(x, "visible", False)
                                         for x in s.find(cls=cls)), self.ui_wait_s)
        raise UIAbort(f"{what}: {why} still up after {self.guard_rounds} tries", sent=posted)

    def housekeep(self, io: Any) -> dict[str, Any] | None:
        """[enact-housekeep] The idle executor's step (:meth:`UIExecutor._idle`; e10_match11: CRuleSetPopup stayed up
        until the first order at tick 1825, the end of round 1). One tree read: a visible :attr:`UINames.rules_popup`
        over the match HUD (no end screen) has its derived close widget (``Continue``) clicked once, gap
        ``hud_field``, and its vanishing waited for, as :meth:`_clear` does. Never Escape, never another widget; at
        most :attr:`housekeep_tries` clicks per popup (a dry run's popup never goes). Returns what was done (one
        evidence dict) or None (nothing to do)."""
        snap = self._snapshot()
        if snap is None or not self._roots(snap, self.names.hud_screen):
            return None
        if any(self._roots(snap, c) for c in self.names.end_screens):
            return None
        pop = next((p for p in self._popups(snap) if str(getattr(p, "cls", "")) == self.names.rules_popup), None)
        if pop is None:
            self._hk_tries = 0
            return None
        if self._hk_tries >= int(self.housekeep_tries):
            return None
        close = self._close_widget(snap, pop)
        if close is None or not getattr(close, "enabled", False):
            return None  # not clickable yet: the next idle call reads again
        self._hk_tries += 1
        p = self.pacer
        if p is not None and getattr(p, "_first", False):  # a dropped order's pending first gap is not ours to wait
            p._first = p._settled = False
            p.not_before = None
        what = f"close {pop.cls} at match start"
        self._click(io, snap, close, what, gap="hud_field")
        path, cls = _path(pop), str(getattr(pop, "cls", ""))
        gone = self._wait(lambda s: not any(_path(x) == path and getattr(x, "visible", False)
                                            for x in s.find(cls=cls)), self.ui_wait_s)
        return {"step": what, "popup": cls, "closed": gone is not None, "try": self._hk_tries,
                "tick": getattr(snap, "tick", None)}

    def _run_click(self, io: Any, locate: Callable[[Any], Any], what: str, *, sent_before: bool = False,
                   gap: str | None = "button_to_button") -> bool:
        snap, w, posted = self._clear(io, locate, None, what)
        sent = posted or sent_before
        if w is None:
            raise UIAbort(f"{what}: no such widget in the UI tree: " + self.missing(snap, None, what), sent=sent)
        if not getattr(w, "visible", False):
            raise UIAbort(f"{what}: widget {wjson(w)['path']} not visible", sent=sent)
        if not getattr(w, "enabled", False):
            raise UIAbort(f"{what}: widget {wjson(w)['path']} disabled", sent=sent)
        why = greyed(w)
        if why:
            raise UIAbort(f"{what}: widget {wjson(w)['path']} {why}: not clicked", sent=sent)
        self._click(io, snap, w, what, gap=gap)
        return True

    def _run_shop(self, io: Any, tower: str) -> bool:
        """The shop card's click (its centre: A1, the CDynamicScroller around the cards takes the touch and passes it
        on), then the card's state read back into the evidence (``pressed``, the tower panel / a placement screen in
        the stack). Not a gate: the placement's memory predicate decides; the evidence says what the tree showed."""
        what = f"shop card {tower}"
        posted = self._run_click(io, lambda s: self.shop_card(s, tower), what)
        s = self._wait(lambda s: (lambda c: c is not None and bool(getattr(c, "pressed", False)))(
            self.shop_card(s, tower)), min(self.ui_wait_s, 0.1))
        s = s if s is not None else self._snapshot()
        card = self.shop_card(s, tower) if s is not None else None
        self._note(step=f"{what} read back", pressed=bool(getattr(card, "pressed", False)) if card else None,
                   panel=bool(s is not None and self._panels(s)),
                   screens=list(getattr(s, "screens", ()) or ())[-3:] if s is not None else None,
                   tick=getattr(s, "tick", None))
        return posted

    def _run_field(self, io: Any, fm: FieldMap, x: float, y: float, what: str, *, move_first: bool = False,
                   escape_on_abort: bool = False, ghost: bool = False) -> bool:
        """Click the side-local point ``(x, y)`` of our field (``fm``). ``ghost`` (a placement): after the hover, one
        new frame is waited for and the client's own can-place verdict read (ui-tree-2 ``placement_valid``: the
        ghost red = refused, track / mask / another tower / short cash); red: Escape, no click."""
        gp = fm.to_game(x, y)
        try:
            snap, _w, _posted = self._clear(io, None, gp, what)
            wp = self.window_pt(gp)
        except UIAbort as e:
            if escape_on_abort:
                self._escape(io, f"abort {what}: cancel the held selection")
            raise UIAbort(str(e), sent=True) from e
        if move_first:  # card -> field: the move carries the sub-step gap, the click after it waits one frame
            self._pace("hud_field", what)
            io.move(*wp)
            self._posted("move")
        if ghost:
            t0 = getattr(snap, "tick", None)
            t_w = self.clock()
            s = self._wait(lambda s: getattr(s, "tick", None) != t0, self.ghost_wait_s) or self._snapshot()
            at, dist, resent = True, None, False
            if s is not None and _placement_of(s) is not None:  # a ghost is up: its verdict counts only at the spot
                s, dist = self._ghost_arrival(s, gp)
                if dist is None or dist > self.ghost_at_tol:
                    self._note(step="ghost resend", target=_pt(gp), dist=_rnd(dist))
                    io.move(*wp)  # the hover was not followed (yet): once more, then wait again
                    self._posted("move")
                    resent = True
                    s, dist = self._ghost_arrival(s, gp)
                at = dist is not None and dist <= self.ghost_at_tol
            pv = getattr(s, "placement_valid", None) if s is not None else None
            gw = _placement_of(s)
            gex = _extra(gw)
            self._note(step="placement ghost", valid=pv, ghost={k: v for k, v in gex.items()
                                                               if k.startswith(("ghost_", "placement_"))},
                       ghost_pos=_ghost_pos(gex), target=_pt(gp), dist=_rnd(dist), at_spot=at, resent=resent,
                       wait_s=round(self.clock() - t_w, 3), tick=getattr(s, "tick", None))
            if not at:  # the verdict is the card's, not the spot's: click anyway, the memory verify decides
                self._note(step="ghost not at spot", target=_pt(gp), ghost_pos=_ghost_pos(gex), dist=_rnd(dist),
                           valid=pv)
            elif pv is False:
                self._escape(io, f"{what}: the placement ghost is red (the client refuses the spot)", s)
                raise UIAbort(f"{what}: the client's placement ghost is red at game {gp[0]:.1f},{gp[1]:.1f} "
                              f"(track / mask / another tower / cash): not clicked, Escape pressed", sent=True)
        self._pace("hover" if move_first else "hud_field", what)
        io.click(*wp)
        self._posted()
        self._note(step=what, field=_pt((x, y)), slot=fm.slot, rect=list(fm.rect), game=_pt(gp), window=_pt(wp),
                   tick=getattr(snap, "tick", None))
        return True

    def _ghost_arrival(self, s: Any, gp: Sequence[float]) -> tuple[Any, float | None]:
        """Re-read the tree every ``ghost_poll_s`` for up to ``ghost_arrive_s`` until the placement ghost stands within
        ``ghost_at_tol`` game units of ``gp``: (the last snapshot read, the ghost's distance; None = no position)."""
        def dist_of(x: Any) -> float | None:
            p = _ghost_pos(_extra(_placement_of(x)))
            return None if p is None else math.hypot(p[0] - float(gp[0]), p[1] - float(gp[1]))

        t_end = self.clock() + float(self.ghost_arrive_s)
        while True:
            d = dist_of(s) if s is not None else None
            if d is not None and d <= self.ghost_at_tol:
                return s, d
            if self.clock() >= t_end:
                return s, d
            self.sleep(self.ghost_poll_s)
            s = self._snapshot() or s

    def _run_select(self, io: Any, fm: FieldMap, tv: Any, what: str) -> bool:
        """Click tower ``tv`` at its memory position, wait for its panel, check the panel is that tower's."""
        self._settle(what)
        snap = self._snap_run()
        if self._panels(snap):  # whichever tower's panel is up: closed first, the click then opens ours
            self._escape(io, f"a tower panel was up before {what}", snap)
            if self._wait(lambda s: not self._panels(s), self.ui_wait_s) is None:
                raise UIAbort(f"{what}: a tower panel stayed up after Escape", sent=True)
        gp = fm.to_game(tv.x, tv.y)
        wp = self.window_pt(gp)
        for attempt in range(1 + self.select_retries):  # each try: a new snapshot, the click, the wait
            snap, _w, _p = self._clear(io, None, gp, what)
            if attempt and self._panels(snap):  # the last click's panel came after the wait: checked as it is
                s = snap
                break
            self._pace("hud_field", what)
            io.click(*wp)
            self._posted()
            self._note(step=what, tower_id=int(tv.id), type=tv.type_name, field=_pt((tv.x, tv.y)), slot=fm.slot,
                       game=_pt(gp), window=_pt(wp), tick=getattr(snap, "tick", None), attempt=attempt + 1)
            s = self._wait(lambda s: bool(self._panels(s)), self.select_wait_s)
            if s is not None:
                break
        else:
            raise UIAbort(f"{what}: no tower panel within {self.select_wait_s:g} s after each of "
                          f"{1 + self.select_retries} clicks on tower {tv.id} ({tv.type_name}) at game "
                          f"{gp[0]:.1f},{gp[1]:.1f}", sent=True)
        pn = self._panels(s)[0]
        ident = self.panel_identity(s, pn)
        ok = self.panel_is(ident, tv)
        self._note(step="panel", widget=wjson(pn), identity=ident, is_ours=ok, tick=getattr(s, "tick", None))
        if ok is False:
            self._escape(io, "the panel is another tower's", s)
            raise UIAbort(f"{what}: the open panel is {ident}, not tower {tv.id} ({tv.type_name}): not acted on, "
                          f"Escape pressed", sent=True)
        return True

    def _panel_now(self, io: Any, what: str) -> tuple[Any, Any]:
        snap = self._snap_run(sent=True)
        pans = self._panels(snap)
        if not pans:
            raise UIAbort(f"{what}: the tower panel closed before the click", sent=True)
        return snap, pans[0]

    def _mem_cash(self, cash: float | None, tick: Any) -> tuple[float | None, Any]:
        """The newest memory cash and its tick (the executor's latest frame), else the plan's ``cash`` / ``tick``."""
        try:
            s = self.latest() if callable(self.latest) else None
        except Exception:  # noqa: BLE001 - no frame: the plan's values
            s = None
        obs = getattr(s, "observation", None)
        c = getattr(getattr(obs, "me", None), "cash", None)
        if c is None:
            return (None if cash is None else float(cash)), tick
        return float(c), getattr(obs, "tick", tick)

    def _run_panel_button(self, io: Any, names: Sequence[str], what: str, *, upgrade: bool = False,
                          price: float | None = None, cash: float | None = None, tick: Any = None) -> bool:
        """Click the panel's button named one of ``names`` (rows upgrade_button / sell_button). Not there, hidden,
        disabled or greyed: Escape and abort with the reason (the Tablet upgrade button is disabled exactly when the
        path is not available: the reason is its CTowerUpgradeButtons_Tablet's state text, else its box state, else
        the memory's cash against ``price``: :func:`upgrade_grey_reason`). An enabled upgrade button "greyed" only by
        its own texture's name (:func:`texture_grey_only`) is usable unless memory says the cash is short."""
        snap, pn = self._panel_now(io, what)
        w = self.in_panel(snap, pn, names)
        state = None
        panel_why = box = None
        if w is None:
            state = self.missing(snap, self.names.panel_screen, "no widget named " + "/".join(names))
        elif not getattr(w, "visible", False) or not getattr(w, "enabled", False):
            state = f"widget {wjson(w)['path']} {'disabled' if getattr(w, 'visible', False) else 'not visible'}"
            if upgrade:
                panel_why = upgrade_reason(snap, w, self.names.upgrade_holder_cls)
                box = upgrade_state(snap, w)
                if panel_why:
                    state += f" (the panel shows {panel_why})"
        elif upgrade:
            box = upgrade_state(snap, w)
            panel_why = upgrade_reason(snap, w, self.names.upgrade_holder_cls)
            self._note(step=f"{what} box", upgrade_state=box, reason=panel_why, sprite=_sprite(w) or None,
                       widget=wjson(w), tick=getattr(snap, "tick", None))
            if box is not None and box != "available":
                state = f"the upgrade box shows {box}"
        if state is None and greyed(w):
            if upgrade and panel_why is None and texture_grey_only(w):
                mc, mt = self._mem_cash(cash, tick)
                if price is not None and mc is not None and mc + 1e-6 < float(price):
                    state = f"widget {wjson(w)['path']} enabled but memory cash short (tick {mt})"
                else:
                    self._note(step=f"{what} texture", sprite=_sprite(w), cash=mc, price=price, tick=mt,
                               note="grey only by the name of the Tablet button's own texture (derived row "
                                    "upgrade_button: enabled = SetAvailability state 0): usable")
            else:
                state = f"widget {wjson(w)['path']} {greyed(w)}" + (f" (sprite {_sprite(w)})" if _sprite(w) else "")
        if state is not None:
            if upgrade and w is not None:
                mc, mt = self._mem_cash(cash, tick)
                head = upgrade_grey_reason(what, panel=panel_why, box=box, sprite=_sprite(w), cash=mc, price=price)
                self._note(step=f"{what} refused", reason=head, cash=mc, price=price, cash_tick=mt)
                msg = f"{head}: {state}"
            else:
                msg = f"{what}: {state}"
            self._escape(io, msg, snap)
            raise UIAbort(f"{msg} in the panel; Escape pressed", sent=True)
        try:  # the panel is drawn over the HUD at the point and no other screen's button is under it
            self._click(io, snap, w, what, require_top=True, gap="hud_field")
        except UIAbort as e:
            self._escape(io, f"{what}: not clicked", snap)
            raise UIAbort(f"{e}; Escape pressed", sent=True) from e
        return True

    def _run_target(self, io: Any, tv: Any, mode: str, modes: Sequence[str]) -> bool:
        """The targeting (rows target_box / next_target): NextTargetMode clicked until the target box's text reads
        ``Target: <mode>`` (ChangeTargetMode(+1) cycles the tower's own mode list). No box text or no enabled
        NextTargetMode (a tower with one mode): Escape, abort with the panel's buttons (never a blind count)."""
        what = f"targeting {mode}"
        snap, pn = self._panel_now(io, what)
        cyc = self.in_panel(snap, pn, self.names.target)
        rd, cur = self.target_readout(snap, pn)
        self._note(step=f"{what} readout", text=getattr(rd, "text", None), mode=cur, tick=getattr(snap, "tick", None))
        if rd is None:
            why = self.missing(snap, self.names.panel_screen, "no target box text (Target: <mode>)")
            self._escape(io, f"{what}: no readout", snap)
            raise UIAbort(f"{what}: {why}; Escape pressed", sent=True)
        if _norm(cur) == _norm(mode):
            return False
        if cyc is None or not getattr(cyc, "enabled", False) or not getattr(cyc, "visible", False):
            why = self.missing(snap, self.names.panel_screen, "no enabled NextTargetMode (one mode only?)")
            self._escape(io, f"{what}: no target button", snap)
            raise UIAbort(f"{what}: {why}; Escape pressed", sent=True)
        names = self.names.target
        if click_point(snap, cyc, self.click_clearance)[0] is None:
            # E10 match 4: NextTargetMode (170.5, 358.75, 11.5, 16.5) lies inside the shop screen's ability button
            # (170.65, 358.85, 24.7, 24.3): its click would fire the ability. PrevTargetMode cycles the other way.
            alt = self.in_panel(snap, pn, self.names.target_prev)
            if (alt is not None and getattr(alt, "enabled", False) and getattr(alt, "visible", False)
                    and click_point(snap, alt, self.click_clearance)[0] is not None):
                self._note(step=f"{what} cycle button", use=wjson(alt)["name"],
                           why=f"{wjson(cyc)['name']} has no point free of the other screens' buttons over it",
                           tick=getattr(snap, "tick", None))
                cyc, names = alt, self.names.target_prev
        clicks = 0
        while _norm(cur) != _norm(mode):
            if clicks >= max(len(modes), 1) + 1:
                raise UIAbort(f"{what}: the box reads {rd.text!r} after {clicks} clicks", sent=True)
            prev = getattr(rd, "text", "")
            try:
                self._click(io, snap, cyc, f"{what} (cycle {clicks + 1}: reads {prev!r})", require_top=True,
                            gap="hud_field" if clicks == 0 else "target_repeat")
            except UIAbort as e:
                self._escape(io, f"{what}: not clicked", snap)
                raise UIAbort(f"{e}; Escape pressed", sent=True) from e
            clicks += 1
            s = self._wait(lambda s: (lambda r: r[0] is not None and getattr(r[0], "text", "") != prev)(
                self.target_readout(s, pn)), self.ui_wait_s)
            if s is None:
                raise UIAbort(f"{what}: the box still reads {prev!r} after the click", sent=True)
            snap = s
            rd, cur = self.target_readout(s, pn)
            cyc = self.in_panel(s, pn, names) or cyc
        return clicks > 0

    def _flight_box(self, w: Any) -> bool:
        """Row flight_mode: a NextFlightMode / PrevFlightMode wider than an arrow (the path box)."""
        names = tuple(self.names.flight_next) + tuple(self.names.flight_prev)
        rect = getattr(w, "rect", None)
        return (_named(w, names) and rect is not None
                and float(getattr(rect, "w", 0.0) or 0.0) > float(self.names.flight_arrow_max_w))

    def _flight_arrow(self, snap: Any, pn: Any) -> tuple[Any, str | None, str]:
        """(arrow, "next" | "prev", why): the enabled, visible path arrow in the panel with a click point clear of
        every other enabled button (:func:`click_point`, ``click_clearance``), NextFlightMode first; (None, None,
        why) when neither has one (E10 match 4: NextFlightMode lies inside an Ability button)."""
        why = []
        for names, way in ((self.names.flight_next, "next"), (self.names.flight_prev, "prev")):
            cands = [w for w in snap.widgets if _named(w, names) and w.under(pn) and not self._flight_box(w)]
            if not cands:
                why.append(f"no {names[0]} arrow")
                continue
            w = cands[0]
            if not getattr(w, "visible", False) or not getattr(w, "enabled", False):
                why.append(f"{names[0]} not visible / enabled")
                continue
            if click_point(snap, w, self.click_clearance)[0] is None:
                why.append(f"{names[0]} has no point {self.click_clearance} clear of the other enabled buttons")
                continue
            return w, way, "; ".join(why)
        return None, None, "; ".join(why)

    def _flight_path_now(self, tower_id: int) -> int | None:
        """The plane's path index (aircraft record +0x360) of tower ``tower_id`` in the live importer's state
        (``flight_reader`` when set: tests), else None."""
        rd = getattr(self, "flight_reader", None)
        if callable(rd):
            v = rd(int(tower_id))
            return None if v is None else int(v)
        ms = getattr(self.importer, "ms", None)
        if ms is None:
            return None
        from bloonsim.match.observation import flight_path_of

        for side in ms.sides:
            t = side.towers.get(int(tower_id))
            if t is not None:
                return flight_path_of(side, t)
        return None

    def _run_flight_path(self, io: Any, tv: Any, want: int, n_paths: int = 3) -> bool:
        """TowerCommand flight_path (rows flight_arrow / flight_mode): in the Ace's open panel, the path arrow with a
        free point is clicked until the plane's ``path_index`` in memory reads ``want`` (each click waits for the
        index to change; at most ``n_paths`` clicks: the arrows wrap). No arrow with a free point / no index in
        memory: Escape, abort (never a blind count)."""
        what = f"flight path {tv.id} -> {want}"
        snap, pn = self._panel_now(io, what)
        ident = self.panel_identity(snap, pn)
        if self.panel_is(ident, tv) is False:
            msg = f"{what}: the panel is not tower {tv.id}'s ({ident}): not acted on"
            self._escape(io, msg, snap)
            raise UIAbort(f"{msg}; Escape pressed", sent=True)
        cur = self._flight_path_now(int(tv.id))
        if cur is None:
            self._escape(io, f"{what}: no path index in memory", snap)
            raise UIAbort(f"{what}: the plane's path_index is not in memory; Escape pressed", sent=True)
        if int(cur) == int(want):
            return False
        arrow, way, why = self._flight_arrow(snap, pn)
        if arrow is None:
            detail = self.missing(snap, self.names.panel_screen, why or "no flight path arrow")
            self._note(step=f"{what} refused", reason=why, tower_id=int(tv.id), tick=getattr(snap, "tick", None))
            self._escape(io, f"{what}: no arrow", snap)
            raise UIAbort(f"{what}: {detail}; Escape pressed", sent=True)
        self._note(step=f"{what} arrow", widget=wjson(arrow), way=way, path=int(cur), why=why or None,
                   tick=getattr(snap, "tick", None))
        clicks = 0
        while int(cur) != int(want):
            if clicks >= max(int(n_paths), 1):
                raise UIAbort(f"{what}: path_index {cur} after {clicks} clicks", sent=True)
            prev = int(cur)
            try:
                self._click(io, snap, arrow, f"{what} (click {clicks + 1}: path {prev})", require_top=True,
                            gap="hud_field" if clicks == 0 else "target_repeat")
            except UIAbort as e:
                self._escape(io, f"{what}: not clicked", snap)
                raise UIAbort(f"{e}; Escape pressed", sent=True) from e
            clicks += 1
            s = self._wait(lambda s: (lambda p: p is not None and p != prev)(self._flight_path_now(int(tv.id))),
                           self.ui_wait_s)
            if s is None:
                raise UIAbort(f"{what}: path_index still {prev} after the click", sent=True)
            snap = s
            cur = self._flight_path_now(int(tv.id))
            self._note(step=f"{what} read back", path=cur, clicks=clicks, tick=getattr(s, "tick", None))
            fresh = [w for w in s.widgets if _named(w, (arrow.name,)) and w.under(pn) and not self._flight_box(w)]
            arrow = fresh[0] if fresh else arrow
        return clicks > 0

    def _run_deselect(self, io: Any, wait_s: float, what: str) -> bool:
        """Escape when (within ``wait_s``) a tower panel shows; nothing otherwise (never a blind Escape)."""
        self._settle(what)
        s = self._wait(lambda s: bool(self._panels(s)), wait_s) if wait_s > 0 else self._snapshot()
        if s is None or not self._panels(s):
            self._note(step=what, did="no tower panel up: no Escape")
            return False
        self._escape(io, f"{what}: {self._panels(s)[0].cls} up", s)
        if self._wait(lambda s: not self._panels(s), self.ui_wait_s) is None:
            self._note(step=what, did="the panel was still up after Escape (the next action's guard closes it)")
        return True

    def _run_toggle(self, io: Any, key: str, want: bool, believed: bool | None) -> bool:
        what = f"{key} toggle {'on' if want else 'off'}"
        snap, w, posted = self._clear(io, lambda s: self.toggle(s, key), None, what)
        if w is None:
            if not want:
                self._note(step=what, did="no toggle widget; wanted off: not clicked")
                return posted
            raise UIAbort(f"{what}: no {key} toggle widget in the send panel", sent=posted)
        state = toggle_state(w, self.names.toggle_state_keys)
        known = state is not None
        if state is None:
            state = believed
        if state is not None and bool(state) == bool(want):
            self._note(step=what, did=f"already {'on' if want else 'off'} ({'tree' if known else 'tracker'})",
                       widget=wjson(w))
            return posted
        if state is None and not want:
            return posted
        if not getattr(w, "enabled", False) or not getattr(w, "visible", False):
            raise UIAbort(f"{what}: widget {wjson(w)['path']} disabled", sent=posted)
        if toggle_state(w, self.names.toggle_locked_keys):
            raise UIAbort(f"{what}: the {key} toggle shows its padlock (extra.locked = CToggleButton +0x248 shown): "
                          f"a click does nothing", sent=posted)
        # derived rows camo_toggle / regen_toggle: extra.on = CToggleButton +0x240 (the on sprite) shown
        self._note(step=f"{what} read", on=state if known else None, believed=believed, tree=known,
                   tick=getattr(snap, "tick", None))
        self._click(io, snap, w, what, gap="send_switch")
        if self.tracker is not None:
            self.tracker.clicked(key)
        if known:
            s = self._wait(lambda s: (lambda t: t is not None and toggle_state(t, self.names.toggle_state_keys)
                                      == bool(want))(self.toggle(s, key)), self.ui_wait_s)
            if s is None:
                raise UIAbort(f"{what}: the tree still shows it {'off' if want else 'on'} after the click", sent=True)
            self._note(step=f"{what} read back", on=bool(want), tick=getattr(s, "tick", None))
        return True

    def _shown(self, snap: Any, cell: Any) -> bool:
        """A send cell on the page shown: visible, and between the chevrons when both are in the tree."""
        if not getattr(cell, "visible", False):
            return False
        p, n = self.chevron(snap, "prev"), self.chevron(snap, "next")
        if p is None or n is None:
            return True
        return _center(p)[0] < _center(cell)[0] < _center(n)[0]

    def _run_page(self, io: Any, bloonset: str) -> bool:
        """Turn the send panel's pages until ``bloonset``'s cell shows."""
        posted, tried_next_end = False, False
        for _ in range(max(1, int(self.max_page_clicks)) + 1):
            # a tower panel over the send panel (E10 match 2) or a popup over the cell: closed first
            snap, cell, pp = self._clear(io, lambda s: self.send_cell(s, bloonset), None, f"page to {bloonset}",
                                         page_cover_ok=True)
            posted = posted or pp
            if cell is None:
                raise UIAbort(f"send cell {bloonset} gone from the UI tree", sent=posted)
            if self._shown(snap, cell):
                if not getattr(cell, "enabled", False):  # the scroller enables a column when its page shows
                    self._wait(lambda s: (lambda c: c is not None and bool(getattr(c, "enabled", False)))(
                        self.send_cell(s, bloonset)), self.ui_wait_s)
                return posted
            p, n = self.chevron(snap, "prev"), self.chevron(snap, "next")
            cx = _center(cell)[0]
            if p is not None and n is not None and cx <= _center(p)[0]:
                direction = "prev"
            elif tried_next_end:
                direction = "prev"
            else:
                direction = "next"
            chev = p if direction == "prev" else n
            if chev is None or not getattr(chev, "enabled", False) or not getattr(chev, "visible", False):
                if direction == "next" and not tried_next_end:
                    tried_next_end = True
                    continue
                raise UIAbort(f"send cell {bloonset} not shown and the {direction} page chevron is "
                              f"{'missing' if chev is None else 'disabled'}", sent=posted)
            snap, chev, pp = self._clear(io, lambda s, d=direction: self.chevron(s, d), None, f"{direction} page")
            posted = posted or pp
            if chev is None:
                raise UIAbort(f"{direction} page chevron gone", sent=posted)
            self._click(io, snap, chev, f"{direction} page (for {bloonset})",
                        gap="send_repeat" if posted else "send_switch")
            posted = True
            self._wait(lambda s: (lambda c: c is not None and self._shown(s, c))(self.send_cell(s, bloonset)),
                       self.ui_wait_s)
        raise UIAbort(f"send cell {bloonset} not shown after {self.max_page_clicks} page clicks", sent=posted)

    # ---- plan-time checks -------------------------------------------------------------------------------------
    def _price(self, tower: str) -> float | None:
        try:
            return float(self.gd.towers[tower].base_cost) * float(self.gd.rules.price_modifier)
        except Exception:  # noqa: BLE001 - no data: the tree's enabled state only
            return None

    def _check_cash(self, obs: Any, price: float | None, what: str) -> None:
        cash = getattr(obs.me, "cash", None)
        if price is not None and cash is not None and float(cash) + 1e-6 < float(price):
            raise GameRefusal(RejectReason.INSUFFICIENT_CASH, f"{what} costs ${price:g}, cash ${float(cash):g} at "
                                                              f"tick {int(obs.tick)}")

    def _usable(self, snap: Any, w: Any, what: str) -> None:
        """Plan time: a disabled / hidden widget with nothing over it is refused (a panel or popup over it: the
        run-time guard closes that first and the click step re-checks)."""
        if getattr(w, "visible", False) and getattr(w, "enabled", False):
            return
        b = self._blocker(snap, w, _center(w))
        if b is not None and b[0] != "cover":
            return
        state = "disabled" if getattr(w, "visible", False) else "not visible"
        raise PlanError(f"{what}: widget {wjson(w)['path']} is {state} in the UI tree (tick "
                        f"{getattr(snap, 'tick', None)})")

    def _own_tower(self, est: Any, tower_id: int) -> Any:
        try:
            return self._tower(est, tower_id)
        except PlanError:
            raise GameRefusal(RejectReason.NO_SUCH_TOWER, f"no own tower {tower_id} at tick "
                                                          f"{int(est.observation.tick)}") from None

    def _clickable_point(self, snap: Any, gp: tuple[float, float], what: str) -> None:
        w = self._hud_cover(snap, gp)
        if w is not None:
            raise PlanError(f"{what}: game point {gp[0]:.1f},{gp[1]:.1f} lies under the HUD widget "
                            f"{wjson(w)['path']}")

    # ---- the gestures by kind (``_UIPlans.plan``) ---------------------------------------------------------------
    def _plan_PlaceTower(self, a: PlaceTower, est: Any) -> list[Any]:
        obs = est.observation
        loadout = tuple(getattr(obs.me, "loadout_towers", None) or self.loadout or ())
        if loadout and a.tower not in loadout:
            raise GameRefusal(RejectReason.NOT_IN_LOADOUT, f"{a.tower} not in the loadout {list(loadout)}")
        self._check_cash(obs, self._price(a.tower), a.tower)
        fm = self._field()
        legal = self._placeable(a.tower, est)
        if legal is not None and not legal(a.x, a.y):
            raise GameRefusal(RejectReason.INVALID_PLACEMENT, f"{a.tower} at {a.x:.1f},{a.y:.1f}: the sim's "
                                                              f"can_place says no on our side state")
        gp = fm.to_game(a.x, a.y)
        if not fm.contains(*gp):
            raise GameRefusal(RejectReason.INVALID_PLACEMENT, f"{a.x:.1f},{a.y:.1f} maps to game {gp[0]:.1f},"
                                                              f"{gp[1]:.1f}, outside our field rect {fm.rect}")
        snap = self._snap_plan()
        card = self.shop_card(snap, a.tower)
        if card is None:
            raise PlanError("no shop card widget for " + self.missing(snap, self.names.shop_screen,
                                                                     f"CTowerSelectionButtons extra.tower {a.tower}"))
        bad_order = self.card_order_problem(snap, a.tower, loadout)
        if bad_order is not None:  # the derived shop order rule contradicted: something unknown is on screen
            raise PlanError(f"shop card {a.tower}: {bad_order} (CreateTowerScroller adds the match's tower list in "
                            f"order): not clicked")
        self._usable(snap, card, f"shop card {a.tower}")
        if greyed(card):
            raise PlanError(f"shop card {a.tower} {greyed(card)} in the UI tree (tick {getattr(snap, 'tick', None)})")
        cover = self._hud_cover(snap, gp)
        if cover is not None:
            raise GameRefusal(RejectReason.INVALID_PLACEMENT, f"{a.x:.1f},{a.y:.1f} (game {gp[0]:.1f},{gp[1]:.1f}) "
                                                              f"lies under the HUD widget {wjson(cover)['path']}")
        self._note(plan="PlaceTower", card=wjson(card), field=_pt((a.x, a.y)), slot=fm.slot, game=_pt(gp),
                   tick=getattr(snap, "tick", None))
        what = f"place {a.tower} at {a.x:.1f},{a.y:.1f}"
        return [UIStep(f"shop card {a.tower}", lambda io: self._run_shop(io, a.tower)),
                UIStep(what, lambda io: self._run_field(io, fm, a.x, a.y, what, move_first=True,
                                                        escape_on_abort=True, ghost=True)),
                _verify(),
                UIStep("deselect after placement", lambda io: self._run_deselect(io, self.place_panel_wait_s,
                                                                                  "deselect after placement"))]

    def _tower_steps(self, est: Any, tv: Any, what: str, *, reuse: bool = False) -> tuple[FieldMap, list[Any]]:
        """The select step of a tower order. ``reuse`` (an upgrade / targeting) and the tree shows this tower's panel
        open (the previous order on it kept it: :meth:`_run_keep_or_deselect`): no select click; the run-time step
        checks the panel again (closed or another's: the select after all) and the order's lead gap goes back into
        its between-actions gap (``InputPacer.drop_lead``: the panel button is the first input, ``upgrade_repeat``
        after an upgrade of the same path)."""
        fm = self._field()
        snap = self._snap_plan()
        gp = fm.to_game(tv.x, tv.y)
        self._clickable_point(snap, gp, f"select tower {tv.id}")
        self._note(plan=what, tower_id=int(tv.id), type=tv.type_name, field=_pt((tv.x, tv.y)), slot=fm.slot,
                   game=_pt(gp), tick=getattr(snap, "tick", None))
        sel = f"select tower {tv.id}"
        if reuse and self._panel_is_ours(snap, tv):
            if self.pacer is not None:
                self.pacer.drop_lead(f"tower {tv.id}'s panel open: no select")
            self._note(plan=sel, did="panel open: no select planned", tick=getattr(snap, "tick", None))
            return fm, [UIStep(sel, lambda io: self._run_open_panel(io, fm, tv, sel))]
        return fm, [UIStep(sel, lambda io: self._run_select(io, fm, tv, sel))]

    def _panel_is_ours(self, snap: Any, tv: Any) -> bool:
        pans = self._panels(snap) if snap is not None else []
        return bool(pans) and self.panel_is(self.panel_identity(snap, pans[0]), tv) is True

    def _run_open_panel(self, io: Any, fm: FieldMap, tv: Any, what: str) -> bool:
        """The planned panel-open path at run time: the tree still shows tower ``tv``'s panel: nothing posted; else
        the select (:meth:`_run_select`)."""
        snap = self._snap_run()
        if self._panel_is_ours(snap, tv):
            self._note(step=what, did="panel open: no select", tower_id=int(tv.id), tick=getattr(snap, "tick", None))
            return False
        self._note(step=what, did="the panel is not tower's any more: select", tick=getattr(snap, "tick", None))
        return self._run_select(io, fm, tv, what)

    def _escape_after(self, what: str, tower_id: int | None = None) -> UIStep:
        if tower_id is None:
            return UIStep(f"deselect after {what}", lambda io: self._run_deselect(io, 0.0, f"deselect after {what}"))
        return UIStep(f"deselect after {what}", lambda io: self._run_keep_or_deselect(io, what, int(tower_id)))

    #: the orders that reuse a tower panel the previous order on the same tower left open
    PANEL_REUSE = (UpgradeTower, SetTargeting)

    def _run_keep_or_deselect(self, io: Any, what: str, tower_id: int) -> bool:
        """After an upgrade / targeting: the next queued order is an upgrade / targeting on the same tower and the
        panel is up: kept open (pros click the next upgrade 0.15 s later on the open panel); else the Escape."""
        nxt = None
        try:
            nxt = self.next_order() if callable(self.next_order) else None
        except Exception:  # noqa: BLE001 - no queue view: the Escape
            nxt = None
        if isinstance(nxt, self.PANEL_REUSE) and int(nxt.tower_id) == int(tower_id):
            snap = self._snapshot()
            if snap is not None and self._panels(snap):
                self._note(step=f"deselect after {what}",
                           did=f"panel kept open: the next order is {type(nxt).__name__} on tower {tower_id}",
                           tick=getattr(snap, "tick", None))
                return False
        return self._run_deselect(io, 0.0, f"deselect after {what}")

    def _plan_UpgradeTower(self, a: UpgradeTower, est: Any) -> list[Any]:
        obs = est.observation
        tv = self._own_tower(est, a.tower_id)
        path = int(a.path)
        if path not in (0, 1):
            raise GameRefusal(RejectReason.INVALID_ARGUMENT, f"upgrade path {a.path}")
        tier = (tv.p1, tv.p2)[path]
        price = None
        try:
            td = self.gd.towers[tv.type_name]
            prices = list(td.upgrade_prices[path])
            if tier >= len(prices):
                raise GameRefusal(RejectReason.MAX_TIER, f"tower {tv.id} ({tv.type_name}) path {path + 1} is at "
                                                         f"tier {tier} of {len(prices)}")
            combo = (tv.p1 + (path == 0), tv.p2 + (path == 1))
            legal = getattr(td, "legal_combos", None)
            if legal and combo not in set(map(tuple, legal)):
                raise GameRefusal(RejectReason.ILLEGAL_CROSSPATH, f"tower {tv.id} ({tv.type_name}) {tv.p1}-{tv.p2} "
                                                                  f"-> {combo[0]}-{combo[1]}")
            price = float(prices[tier]) * float(self.gd.rules.price_modifier)
        except (AttributeError, KeyError, TypeError, IndexError):
            price = None
        self._check_cash(obs, price, f"tower {tv.id} path {path + 1} tier {tier + 1}")
        _fm, steps = self._tower_steps(est, tv, f"upgrade {tv.id} path {path + 1}", reuse=True)
        what = f"upgrade path {path + 1}"
        cash0 = getattr(obs.me, "cash", None)
        tick0 = getattr(obs, "tick", None)
        return steps + [UIStep(what, lambda io: self._run_panel_button(io, self.names.upgrade[path], what,
                                                                        upgrade=True, price=price, cash=cash0,
                                                                        tick=tick0)),
                        _verify(), self._escape_after(what, int(tv.id))]

    def _plan_SellTower(self, a: SellTower, est: Any) -> list[Any]:
        tv = self._own_tower(est, a.tower_id)
        _fm, steps = self._tower_steps(est, tv, f"sell {tv.id}")
        return steps + [UIStep("sell", lambda io: self._run_panel_button(io, self.names.sell, "sell")), _verify()]

    def _plan_SetTargeting(self, a: SetTargeting, est: Any) -> list[Any]:
        tv = self._own_tower(est, a.tower_id)
        if tv.targeting == a.mode:
            return [_verify()]  # already so (the memory predicate is true at once): nothing clicked
        try:
            modes = self._cycle(tv.type_name)
        except Exception:  # noqa: BLE001 - no data: the default cycle
            from bloonsim.ui.catalog import DEFAULT_CYCLE_MODES

            modes = tuple(DEFAULT_CYCLE_MODES)
        if a.mode not in modes:
            raise GameRefusal(RejectReason.INVALID_TARGET_MODE, f"{a.mode} not in {list(modes)} ({tv.type_name})")
        _fm, steps = self._tower_steps(est, tv, f"targeting {tv.id} -> {a.mode}", reuse=True)
        return steps + [UIStep(f"targeting {a.mode}", lambda io: self._run_target(io, tv, a.mode, modes)),
                        _verify(), self._escape_after("targeting", int(tv.id))]

    def _plan_TowerCommand(self, a: TowerCommand, est: Any) -> list[Any]:
        """``TowerCommand(tower, "flight_path", (delta,))`` (loadout.targeting: the Ace's path change): the tower's
        panel -> the path arrow clicked until the plane's ``path_index`` in memory is (current + delta) mod 3 ->
        Escape; the memory predicate is the Observation's ``flight_path``. Any other command: unsupported."""
        if str(a.command) not in UI_TOWER_COMMANDS:
            raise PlanError(f"unsupported action TowerCommand {a.command!r} (live: {sorted(UI_TOWER_COMMANDS)})")
        tv = self._own_tower(est, a.tower_id)
        cur = getattr(tv, "flight_path", None)
        if cur is None:
            raise GameRefusal(RejectReason.INVALID_ARGUMENT, f"tower {tv.id} ({tv.type_name}) has no plane on a "
                                                             f"flight path")
        try:
            delta = int(a.args[0])
        except (IndexError, TypeError, ValueError):
            raise GameRefusal(RejectReason.INVALID_ARGUMENT, f"flight_path args {a.args!r}") from None
        want = (int(cur) + delta) % N_FLIGHT_PATHS
        if want == int(cur):
            return [_verify()]
        _fm, steps = self._tower_steps(est, tv, f"flight path {tv.id} -> {want}", reuse=True)
        return steps + [UIStep(f"flight path {want}", lambda io: self._run_flight_path(io, tv, want, N_FLIGHT_PATHS)),
                        _verify(), self._escape_after("flight path", int(tv.id))]

    #: a bank: a BananaFarm with path 2 at this tier or more (opponent.counters / optype: ``p2 >= 3``)
    BANK_TIER = 3

    def _plan_WithdrawBank(self, a: WithdrawBank, est: Any) -> list[Any]:
        """Row collect_balance: the bank's panel -> ``CollectBalance`` -> Escape; the memory predicate is our cash
        rising (:meth:`memory_check`)."""
        if self.withdraw_missing is not None:
            raise PlanError(f"unsupported action WithdrawBank: {self.withdraw_missing}")
        tv = self._own_tower(est, a.tower_id)
        if str(tv.type_name) != "BananaFarm" or int(getattr(tv, "p2", 0) or 0) < self.BANK_TIER:
            raise GameRefusal(RejectReason.INVALID_ARGUMENT, f"tower {tv.id} ({tv.type_name} {tv.p1}-{tv.p2}) is not a "
                                                             f"bank (BananaFarm x-{self.BANK_TIER}+)")
        _fm, steps = self._tower_steps(est, tv, f"withdraw {tv.id}")
        what = "withdraw"
        return steps + [UIStep(what, lambda io: self._run_withdraw(io, tv, what)), _verify(),
                        self._escape_after(what)]

    def _run_withdraw(self, io: Any, tv: Any, what: str = "withdraw") -> bool:
        """Click the bank's ``CollectBalance`` in its open panel (located at click time). The panel not the bank's:
        Escape, abort. No such button in it (the derived row is wrong for this build): Escape, abort, and
        :attr:`withdraw_missing` set (every later WithdrawBank refused ``unsupported``). Hidden / disabled: Escape,
        abort (an empty bank)."""
        snap, pn = self._panel_now(io, what)
        ident = self.panel_identity(snap, pn)
        if self.panel_is(ident, tv) is False:
            msg = f"WithdrawBank: the panel is not tower {tv.id}'s ({ident}): not acted on"
            self._escape(io, msg, snap)
            raise UIAbort(f"{msg}; Escape pressed", sent=True)
        w = self.in_panel(snap, pn, self.names.collect)
        if w is None:
            why = "no CollectBalance in the bank's panel"
            detail = self.missing(snap, self.names.panel_screen, "no widget named " + "/".join(self.names.collect))
            self.withdraw_missing = f"{why} (tower {tv.id}, tree tick {getattr(snap, 'tick', None)})"
            self._note(step=f"{what} refused", reason=why, detail=detail, tower_id=int(tv.id), identity=ident,
                       tick=getattr(snap, "tick", None))
            self._escape(io, f"WithdrawBank: {why}", snap)
            raise UIAbort(f"WithdrawBank: {why}: {detail}; Escape pressed", sent=True)
        if not getattr(w, "visible", False) or not getattr(w, "enabled", False) or greyed(w):
            state = ("not visible" if not getattr(w, "visible", False) else
                     "disabled" if not getattr(w, "enabled", False) else str(greyed(w)))
            msg = f"WithdrawBank: widget {wjson(w)['path']} {state}"
            self._escape(io, msg, snap)
            raise UIAbort(f"{msg} in the panel; Escape pressed", sent=True)
        self._note(step=f"{what} button", widget=wjson(w), tower_id=int(tv.id), identity=ident,
                   tick=getattr(snap, "tick", None))
        try:
            self._click(io, snap, w, what, require_top=True, gap="hud_field")
        except UIAbort as e:
            self._escape(io, f"{what}: not clicked", snap)
            raise UIAbort(f"{e}; Escape pressed", sent=True) from e
        return True

    def _plan_UseAbility(self, a: UseAbility, est: Any) -> list[Any]:
        tv = self._own_tower(est, a.tower_id)
        rows = getattr(tv, "ability_ready", None)
        if rows is not None:
            if not rows:
                raise GameRefusal(RejectReason.NO_ABILITY, f"tower {tv.id} ({tv.type_name}) has no ability")
            left = next((float(l) for s, l in rows if a.slot is None or int(s) == int(a.slot)), None)
            if left is None:
                raise GameRefusal(RejectReason.NO_ABILITY, f"tower {tv.id} has no ability slot {a.slot}")
            if left > 0.0:
                raise GameRefusal(RejectReason.ABILITY_NOT_READY, f"tower {tv.id} ability ready in {left:.2f} s")
        # row ability_button: the shop screen's CAbilityButton "Ability" of the tower type's icon (no tower panel);
        # it fires the button's next ready weapon of that ability (CAbilityButton::FireNextWeapon), not a chosen one
        snap = self._snap_plan()
        btn = self.ability_button(snap, tv.type_name)
        if btn is None:
            icons = self.ability_icons_of(tv.type_name)
            raise PlanError("ability: " + self.missing(snap, self.names.shop_screen, f"CAbilityButton \"Ability\" "
                                                                                   f"with sprite in {list(icons)}"))
        self._usable(snap, btn, f"ability {tv.type_name}")
        self._note(plan="UseAbility", button=wjson(btn), sprite=_sprite(btn), tower_id=int(tv.id),
                   note="FireNextWeapon fires the button's next ready weapon of this ability type",
                   tick=getattr(snap, "tick", None))
        what = f"ability {tv.type_name}"
        return [UIStep(what, lambda io: self._run_click(io, lambda s: self.ability_button(s, tv.type_name), what)),
                _verify()]

    # ---- [enact-burst-prepage] a kill burst: the first send's page before the boost -------------------------------
    def _burst_send(self) -> Any:
        """The next queued ticket when it is a kill burst's send (a :class:`SendBloons` with the decision's ``gap_s``,
        of the running ticket's decision), else None; waits up to :attr:`burst_peek_s` for it to be queued."""
        peek = self.next_ticket
        if not callable(peek):
            return None
        t_end = self.clock() + max(0.0, float(self.burst_peek_s))
        nt = peek()
        while nt is None and self.clock() < t_end:
            self.sleep(max(0.001, float(self.ui_poll_s)))
            nt = peek()
        if nt is None or not isinstance(getattr(nt, "action", None), SendBloons) or getattr(nt, "gap_s", None) is None:
            return None
        cur = self.cur_ticket
        dec = getattr(cur, "decision", None) if cur is not None else None
        if dec is not None and getattr(nt, "decision", None) != dec:
            return None
        return nt

    def _burst_hold(self, nt: Any, why: str, *, refusal: bool = True, tick: Any = None) -> None:
        bs = nt.action.bloonset
        dec = getattr(nt, "decision", None)
        if dec is not None:
            self._held_burst = dec
        self._note(plan="burst held", send=bs, decision=dec, why=why, tick=tick)
        msg = f"burst held (no boost): its first send {bs}: {why}"
        if refusal:
            raise GameRefusal(RejectReason.SEND_LOCKED, msg)
        raise PlanError(msg)

    def _burst_prepage(self, nt: Any, obs: Any, snap: Any) -> list[Any]:
        """The leading steps of a Bloon Boost followed by a kill burst's send ``nt``: every page turn its cell needs,
        before the boost click (each chevron with its own sampled gap); the send's own page step then posts nothing
        and its cell goes on the decision's lead. The first send locked / its cell missing / its page unreachable:
        the whole burst is held (refused, no input; :meth:`_plan_SendBloons` refuses the decision's paced sends)."""
        bs = nt.action.bloonset
        tick = getattr(snap, "tick", None)
        opt = next((o for o in (getattr(obs, "send_menu", None) or ()) if o.bloonset == bs), None)
        if opt is not None and not getattr(opt, "unlocked", True):
            self._burst_hold(nt, f"locked at round {getattr(obs, 'round', None)}", tick=tick)
        cell = self.send_cell(snap, bs)
        if cell is None:
            self._burst_hold(nt, "no send cell in the UI tree", refusal=False, tick=tick)
        state = self.cell_state(snap, cell, bs, obs)
        if state["refusal"] is not None:
            self._burst_hold(nt, state["refusal"], tick=tick)
        if not state["shown"] and (self.chevron(snap, "prev") is None or self.chevron(snap, "next") is None):
            self._burst_hold(nt, f"cell {state['where']} not shown and a page chevron is missing: the page cannot "
                                 f"be reached", refusal=False, tick=tick)
        self._note(plan="burst prepage", send=bs, where=state["where"], shown=state["shown"],
                   decision=getattr(nt, "decision", None), lead_s=getattr(nt, "gap_s", None), tick=tick)
        if state["shown"]:
            return []
        dec = getattr(nt, "decision", None)

        def run(io: Any) -> bool:
            try:
                return self._run_page(io, bs)
            except UIAbort as e:
                if dec is not None:
                    self._held_burst = dec
                raise UIAbort(f"burst held (no boost): its first send's page: {e}", sent=e.sent) from e

        return [UIStep(f"burst page to {bs}", run)]

    def _plan_SendBloons(self, a: SendBloons, est: Any) -> list[Any]:
        obs = est.observation
        bs = a.bloonset
        cur = self.cur_ticket
        if (self._held_burst is not None and cur is not None and getattr(cur, "gap_s", None) is not None
                and getattr(cur, "decision", None) == self._held_burst):
            raise PlanError(f"send {bs}: burst held: decision {self._held_burst}'s boost was held (its first send "
                            f"locked or its page unreachable), its paced sends go with it")
        menu = tuple(getattr(obs, "send_menu", None) or ())
        if not menu:
            raise PlanError(f"send {bs}: the Observation has no send menu (not an arena match)")
        opt = next((o for o in menu if o.bloonset == bs), None)
        if opt is None:
            raise GameRefusal(RejectReason.UNKNOWN_SEND, f"{bs} is not in the send menu")
        if not getattr(opt, "unlocked", True):
            raise GameRefusal(RejectReason.SEND_LOCKED, f"{bs} locked at round {getattr(obs, 'round', None)}")
        cost = float(opt.cost)
        if a.camo and opt.camo_cost:
            cost = float(opt.camo_cost)
        if a.regrow and opt.regrow_cost:
            cost = float(opt.regrow_cost) if not a.camo else cost * float(opt.regrow_cost) / max(opt.cost, 1)
        self._check_cash(obs, cost, f"send {bs}")
        snap = self._snap_plan()
        if not self._roots(snap, self.names.send_screen):
            raise PlanError(f"send {bs}: no {self.names.send_screen} in the UI tree")
        cell = self.send_cell(snap, bs)
        if cell is None:
            place = send_place(bs)
            raise PlanError(f"send {bs}: no send cell " + self.missing(
                snap, self.names.send_screen, f"CBloonButton \"BloonSet\" of bloon {bloon_of_set(bs)} at (column, row) "
                                              f"{place} ({len(self.send_columns(snap))} columns in the tree)"))
        state = self.cell_state(snap, cell, bs, obs)
        if state["refusal"] is not None:
            raise GameRefusal(RejectReason.SEND_LOCKED, state["refusal"])
        locked = self.locked_toggles(obs)
        have = est.hud.toggles if getattr(est, "hud", None) is not None else {}
        steps: list[Any] = []
        for key, want in (("camo", bool(a.camo)), ("regrow", bool(a.regrow))):
            tw = self.toggle(snap, key)
            tlocked = tw is not None and any(bool(_extra(tw).get(k)) for k in self.names.toggle_locked_keys)
            if want and tw is not None and (tlocked or not getattr(tw, "enabled", False)):
                raise GameRefusal(RejectReason.MODIFIER_LOCKED, f"{bs} with {key}: the UI tree shows the {key} "
                                                                f"toggle {'locked' if tlocked else 'disabled'}")
            if tlocked and not want:
                continue  # a locked toggle is off (extra.locked) and ignores clicks
            if key in locked and not want:
                continue  # a locked toggle is off and ignores clicks
            steps.append(UIStep(f"{key} {'on' if want else 'off'}",
                                lambda io, k=key, w=want, b=have.get(key): self._run_toggle(io, k, w, b)))
        self._note(plan="SendBloons", cell=wjson(cell), where=state["where"], locked=state["locked"],
                   shown=state["shown"], page_turn=not state["shown"], cost=cost, tick=getattr(snap, "tick", None))
        what = f"send cell {bs}"
        return steps + [UIStep(f"page to {bs}", lambda io: self._run_page(io, bs)),
                        UIStep(what, lambda io: self._run_click(io, lambda s: self.send_cell(s, bs), what,
                                                                gap="send_switch")),
                        _verify()]

    def _plan_ActivatePower(self, a: ActivatePower, est: Any) -> list[Any]:
        obs = est.observation
        powers = [p.power for p in (obs.me.powers or ())]
        index = powers.index(a.power) if a.power in powers else None
        try:
            mode = str(self.gd.powers[a.power].placement_mode)
        except Exception:  # noqa: BLE001 - unknown power data: instant use unless a point is given
            mode = "Tower" if a.x is not None else ("TargetTower" if a.target_tower_id is not None else "InstantUse")
        fm = None
        if mode == "Tower":
            if a.x is None or a.y is None:
                raise GameRefusal(RejectReason.INVALID_ARGUMENT, f"{a.power} needs a field point")
            fm = self._field()
        elif mode == "TargetTower":
            if a.target_tower_id is None:
                raise GameRefusal(RejectReason.INVALID_ARGUMENT, f"{a.power} needs a target tower")
            fm = self._field()
            tv = self._own_tower(est, a.target_tower_id)
        snap = self._snap_plan()
        btn = self.power_button(snap, a.power, index)
        if btn is None:
            raise PlanError(f"no power button widget for {a.power}: " + self.missing(
                snap, None, f"CPowerButton \"Power_<flag>\" of {a.power}"))
        if getattr(btn, "visible", False) and not getattr(btn, "enabled", False):
            raise GameRefusal(RejectReason.POWER_NOT_READY, f"the UI tree shows the {a.power} button disabled "
                                                            f"({wjson(btn)['path']})")
        self._usable(snap, btn, f"power {a.power}")
        # a kill burst's Bloon Boost: the first send's page turns go first, the boost after them (the send's cell then
        # lands on the decision's lead from the boost click)
        pre: list[Any] = []
        if is_bloon_boost(a.power):
            nt = self._burst_send()
            if nt is not None:
                pre = self._burst_prepage(nt, obs, snap)
        self._note(plan="ActivatePower", button=wjson(btn), mode=mode, tick=getattr(snap, "tick", None))
        what = f"power {a.power}"
        steps: list[Any] = pre + [UIStep(what, lambda io: self._run_click(
            io, lambda s: self.power_button(s, a.power, index), what, sent_before=bool(pre)))]
        if mode == "Tower":
            steps += [UIStep(f"{a.power} at {a.x:.1f},{a.y:.1f}", lambda io: self._run_field(
                io, fm, float(a.x), float(a.y), f"{a.power} at {a.x:.1f},{a.y:.1f}", escape_on_abort=True))]
        elif mode == "TargetTower":
            steps += [UIStep(f"{a.power} on tower {tv.id}", lambda io: self._run_field(
                io, fm, tv.x, tv.y, f"{a.power} on tower {tv.id}", escape_on_abort=True))]
        return steps + [_verify()]

    def boost_table(self) -> tuple[tuple[float, float], ...]:
        if self.boosts is not None:
            return tuple(self.boosts)
        try:
            from bloonsim.ui.catalog import make_catalog

            rows = (make_catalog(self.gd).raw("ScreenDefinitions/IncomeBoostButtons.json") or {}).get("Buttons")
            if rows:
                self.boosts = tuple((float(r["Cost"]), float(r["Boost"])) for r in rows)
                return self.boosts
        except Exception:  # noqa: BLE001 - no data file: the shipped table
            pass
        self.boosts = DEFAULT_BOOSTS
        return self.boosts

    def _plan_IncomeBoost(self, a: IncomeBoost, est: Any) -> list[Any]:
        obs = est.observation
        table = self.boost_table()
        i = int(a.index)
        if not 0 <= i < len(table):
            raise GameRefusal(RejectReason.INVALID_ARGUMENT, f"income boost {i} (buttons 0..{len(table) - 1})")
        cost, boost = table[i]
        self._check_cash(obs, cost, f"income boost {i}")
        snap = self._snap_plan()
        if not self._roots(snap, self.names.income_screen):
            raise PlanError(f"income boost {i}: no {self.names.income_screen} in the UI tree (the arena's send "
                            f"panel replaces it)")
        btn = self.boost_button(snap, i, boost)
        if btn is None:
            raise PlanError(f"income boost {i}: no button widget: " + self.missing(
                snap, self.names.income_screen, f"CIncomeBoostButton \"Income\" index {i} (+{boost:g})"))
        self._usable(snap, btn, f"income boost {i}")
        self._note(plan="IncomeBoost", button=wjson(btn), cost=cost, boost=boost, tick=getattr(snap, "tick", None))
        what = f"income boost {i}"
        return [UIStep(what, lambda io: self._run_click(io, lambda s: self.boost_button(s, i, boost), what)),
                _verify()]

    def memory_check(self, action: Any, est: Any, *, asked: tuple[float, float] | None = None) -> MemCheck | None:
        """``MemoryActionPlanner``'s predicates; :class:`IncomeBoost`: our income at least its boost above the
        plan's."""
        if isinstance(action, IncomeBoost):
            obs = est.observation
            inc0 = float(getattr(obs.me, "income", 0.0) or 0.0)
            table = self.boost_table()
            boost = table[int(action.index)][1] if 0 <= int(action.index) < len(table) else 0.0
            need = inc0 + max(boost, 1e-6) - 1e-6
            chk = MemCheck("income", f"income {inc0:g} -> at least {need:g}", int(obs.tick))

            def s_income(o: Any) -> bool:
                inc = getattr(o.me, "income", None)
                if inc is None or float(inc) < need:
                    return False
                chk.info = {"income_before": inc0, "income_after": float(inc), "boost": boost}
                return True

            chk._state = s_income
            return chk
        if isinstance(action, WithdrawBank):
            # the bank balance is not in the Observation: the withdrawal is seen as our cash rising by at least 1
            # (any income in the same window passes it too)
            obs = est.observation
            cash0 = float(getattr(obs.me, "cash", 0.0) or 0.0)
            need = cash0 + 1.0
            wchk = MemCheck("cash", f"withdraw bank {action.tower_id}: cash {cash0:g} -> at least {need:g}",
                            int(obs.tick))

            def s_cash(o: Any) -> bool:
                c = getattr(o.me, "cash", None)
                if c is None or float(c) < need:
                    return False
                wchk.info = {"tower_id": int(action.tower_id), "cash_before": cash0, "cash_after": float(c),
                             "withdrawn_at_least": round(float(c) - cash0, 2)}
                return True

            wchk._state = s_cash
            return wchk
        if isinstance(action, TowerCommand) and str(action.command) == "flight_path":
            obs = est.observation
            tid = int(action.tower_id)
            tv = self._own_tower(est, tid)
            cur = getattr(tv, "flight_path", None)
            want = None if cur is None else (int(cur) + int(action.args[0])) % N_FLIGHT_PATHS
            fchk = MemCheck("flight_path", f"tower {tid} flight path {cur} -> {want}", int(obs.tick))

            def s_path(o: Any) -> bool:
                if want is None:
                    return False
                v = next((getattr(t, "flight_path", None) for t in (o.my_board.towers or ()) if t.id == tid), None)
                if v is None or int(v) != want:
                    return False
                fchk.info = {"tower_id": tid, "path_before": cur, "path_after": int(v)}
                return True

            fchk._state = s_path
            return fchk
        return super().memory_check(action, est, asked=asked)


# ------------------------------------------------------------------------------------------------------------------
# the enactor
# ------------------------------------------------------------------------------------------------------------------
class UIEnactor(MemoryEnactor):
    """The Enactor (``live.enact`` protocol, statuses exactly as there) over :class:`UIActionPlanner` /
    :class:`UIExecutor` / :class:`UIScreenActuator`. ``feed``: the live feed (``importer``, ``note_results``);
    ``ui``: the UI tree; ``to_window``: game units -> window points; ``backend``: the input backend (window points;
    a ``DryRunBackend`` when ``dry_run``); ``guard``: the passed ``OfflineGuard`` result (armed). ``field_map``:
    :class:`FieldMap` / callable / None (from ``feed.importer.ctx``). ``planner_kw`` / ``executor_kw`` /
    ``actuator_kw``: the parts' own options (``Timing`` via ``timing=``)."""

    def __init__(self, feed: Any, ui: Any, to_window: Callable[[float, float], Any], backend: Any, gd: Any, *,
                 dry_run: bool = True, guard: Any = None, field_map: Any = None, names: UINames | None = None,
                 log_path: str | Path | None = None, clock: Callable[[], float] = time.monotonic,
                 timing: Timing | None = None, planner_kw: Mapping[str, Any] | None = None,
                 executor_kw: Mapping[str, Any] | None = None, actuator_kw: Mapping[str, Any] | None = None) -> None:
        planner = UIActionPlanner(None, gd, (), (), timing=timing or Timing(), ui=ui, to_window=to_window,
                                  field_map=field_map, names=names or UINames(),
                                  importer=getattr(feed, "importer", None), clock=clock, **dict(planner_kw or {}))
        ekw = {"retries": 0, "clock": clock, **dict(executor_kw or {})}
        executor = UIExecutor(backend, planner, **ekw)
        actuator = UIScreenActuator(feed, executor, dry_run=dry_run, guard=guard, log_path=log_path, clock=clock,
                                    tracker=ToggleTracker(), **dict(actuator_kw or {}))
        super().__init__(actuator)
        self.planner = planner
        self.executor = executor
        executor.on_idle = self.housekeep

    def capabilities(self) -> frozenset[str]:
        if self.planner.withdraw_missing is not None:  # the bank's panel had no CollectBalance
            return UI_KINDS - {"WithdrawBank"}
        return UI_KINDS

    def housekeep(self) -> dict[str, Any] | None:
        """[enact-housekeep] e10_match11: the arena match started under CRuleSetPopup and the first order (tick 1825,
        the end of round 1) had to close it. Called by the executor's worker when no order came for its
        ``idle_poll_s`` (about once a second; meant for that thread): nothing while an order is queued or enacted, or
        the actuator is disarmed; else :meth:`UIActionPlanner.housekeep` (the rules popup's Continue, through the
        input gate: a dry run's click goes to its ``DryRunBackend``). What it did is one ``Housekeep`` row in
        act.jsonl and one echo line; returns it (None: nothing to do)."""
        ex, act = self.executor, self.actuator
        if ex.busy() or act.disarm_reason() is not None:
            return None
        ev: list[dict[str, Any]] = []
        self.planner.bind_evidence(ev)
        try:
            did = self.planner.housekeep(ex.backend)
        except UIAbort as e:  # nothing clicked (no free point, the window unknown) or the wait after it
            did = {"step": "close the rules popup at match start", "abort": str(e), "sent": bool(e.sent)}
        finally:
            self.planner.bind_evidence(None)
        if did is None:
            return None
        ok = "abort" not in did and bool(did.get("closed"))
        if "abort" in did:
            msg = f"enact: rules popup at match start not closed: {did['abort']}"
        else:
            msg = (f"enact: closed {did['popup']} at match start (tick {did.get('tick')}, try {did.get('try')})"
                   if did.get("closed") else
                   f"enact: clicked {did['popup']} Continue at match start (tick {did.get('tick')}, try "
                   f"{did.get('try')}): still up after {self.planner.ui_wait_s:g} s")
        act.housekeep_row(msg, ev, ok=ok)
        did["reason"] = msg
        return did

    def submit(self, action: Any, *, tick: int, obs: Any = None, decision: int = 0, early: bool = False,
               gap_s: float | None = None) -> Ticket:
        """``gap_s``: the decision's gap before this order (``screen.actuator`` module docstring; else the action's
        ``gap_s`` attribute, else sampled from the pro tables)."""
        with self._lock:
            t = self._ticket(action, tick, decision, early)
            why = ui_unsupported_reason(action)
            if why is None and isinstance(action, WithdrawBank) and self.planner.withdraw_missing is not None:
                why = f"unsupported: WithdrawBank ({self.planner.withdraw_missing})"
            if why is not None:
                k = kind_of(action)
                self.unsupported[k] = self.unsupported.get(k, 0) + 1
                self.actuator._write(self._row_unsupported(t, why, obs))
                self._finish(t, "refused", why)
                return t
            rows = self.actuator.rows
            n0 = len(rows)
            et = self.actuator.submit(action, decision=int(decision), tick=int(tick), early=bool(early), gap_s=gap_s)
            if et is None:  # refused / dropped at submit (strikes, collect cap, disarmed): its row was written
                row = next((r for r in reversed(rows[n0:]) if r.get("seq") is None
                            and r.get("action") == repr(action)), None)
                if row is None:
                    self._finish(t, "dropped", "the actuator took no ticket")
                else:
                    self._result_of(t, row)
                return t
            self._by_seq[int(et.seq)] = t
            orphan = self._orphans.pop(int(et.seq), None)
            if orphan is not None:
                self._result_of(t, orphan)
        return t


def evidence_of(result: Any) -> list[dict[str, Any]]:
    """The evidence list of an ``enact.ActionResult`` from :class:`UIEnactor` (empty when none)."""
    return list((getattr(result, "detail", None) or {}).get("evidence") or [])


def dump_evidence(result: Any) -> str:
    """One JSON line of a result's status, reason and evidence (logs, reports)."""
    return json.dumps({"status": result.status, "reason": result.reason, "t_input": _r(result.t_input),
                       "evidence": evidence_of(result)}, default=str)


__all__ = ["CLICK_CLEARANCE", "CLICK_INNER", "jitter_click_point", "DEFAULT_BOOSTS", "FieldMap", "IncomeBoost", "SPEC_PATH", "UIAbort", "UIActionPlanner",
           "UIEnactor", "UIExecutor", "UINames", "UIScreenActuator", "UIStep", "UI_KINDS", "UI_STEP", "UI_UNSUPPORTED",
           "UPGRADE_STATE_TEXTS", "bloon_of_set", "cell_bloon", "click_conflicts", "click_point", "derived_hud",
           "derived_row", "derived_rows", "dump_buttons", "dump_evidence", "evidence_of", "greyed", "row_matches",
           "send_grid", "send_pages", "send_place", "send_where",
           "target_mode_of_text", "texture_grey_only", "toggle_state", "ui_unsupported_reason", "upgrade_grey_reason",
           "upgrade_reason", "upgrade_state", "wjson"]
