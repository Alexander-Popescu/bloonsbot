"""In-match enactment over the game's own UI tree: every click located at click time, every effect read in memory.  [IO]

The enactment overhaul's A3 (design of record: the coordinator's ``enactment_overhaul.md``). The layer this replaces
(``live.actuate.MemoryActionPlanner`` on ``screen.actuator.ActionPlanner``) clicked fixed points of a calibrated
layout; three real matches each died on a point nobody had measured (E10 match 2: a placed tower stays selected and
its panel ate the send clicks; match 3: our field on the right, every placement clicked on the opponent's field).
Here nothing about the screen is assumed:

* **Widgets** come from the live UI tree (``bloonsim.live.ui_tree``, agent A1): ``ui.snapshot() -> Snapshot(tick,
  widgets)``, each ``Widget(path, cls, name, text, rect, visible, enabled, depth, extra)``, ``rect`` in game screen
  units (512 x 384, origin top-left, y down: the space of the trace's touch points and of the CMap rects).
  A widget is found by its name / text (:class:`UINames`, the names A1's inventory must confirm) under its screen's
  root (the shop's ``CTowerSelectionScreen_Tablet``, the send panel's ``CBloonSpawningScreen_Tablet``, a selected
  tower's ``CTowerUpgradeScreen_Tablet``), re-read before every click, its rect centre mapped to window points by the
  injected ``to_window(x, y)`` (A1's one mapping: window frame, title bar, backing scale; read at each click, so a
  moved window is followed).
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
* **The panel guard** reads the tree, never a screen class list alone: before a click on a widget outside a selected
  tower's panel the panel is closed (Escape, re-read until gone); a popup whose rect covers the target is closed by its
  close widget (:attr:`UINames.close`) or Escape; the rules popup (``CRuleSetPopup``, E10 match 1) is always closed by
  its close widget first. A step that cannot clear the way ends the action (``ui: ...``, failed, its inputs listed).
* **The executor** is ``screen.actuator.AsyncExecutor`` (detached verification, stale / superseded drops, the same-tower
  serialisation) with UI steps (:class:`UIExecutor`), behind ``live.actuate.ScreenActuator`` (the input gate, the
  caps, the stop file, the send strikes, the collect caps, the act.jsonl rows) and ``live.enact.MemoryEnactor`` (the
  Enactor protocol). Every row / result carries ``evidence``: per step the widget (path, class, name, rect) or the
  field point, the game point, the window point, the tree tick, every Escape and why, the abort reason.

Kinds (:data:`UI_KINDS`): PlaceTower (shop card by tower name -> the field point -> Escape when the placed tower's
panel shows), UpgradeTower / SellTower / SetTargeting / UseAbility (the tower clicked at its memory position -> the
panel in the tree, checked to be that tower's when the tree names it -> the button by name -> Escape), SendBloons
(toggles by name, their state from the tree; pages via the chevrons until the cell shows; a disabled cell is refused),
ActivatePower (the power button by name, then the field point / target tower), :class:`IncomeBoost` (the boost button,
verified by the income rising), CollectAt (``MemoryActionPlanner``'s hover at the pickups' memory positions).
Refused ``unsupported: <kind>``: SetAimPoint (owner rule: no manual-aim towers), WithdrawBank (no memory postcondition)
and every kind of ``enact.UNSUPPORTED``.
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
                                   ToggleTracker)
from bloonsim.live.enact import UNSUPPORTED, MemoryEnactor, Ticket, _r, kind_of
from bloonsim.match.actions import (ActivatePower, PlaceTower, RejectReason, SellTower, SendBloons, SetTargeting,
                                    UpgradeTower, UseAbility)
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
                                      "ActivatePower", "UseAbility", "CollectAt", "IncomeBoost"})
#: kinds refused at submit, with the cause (``enact.UNSUPPORTED`` plus the two below)
UI_UNSUPPORTED: dict[str, str] = {
    **UNSUPPORTED,
    "SetAimPoint": "owner rule: no manual-aim towers",
    "WithdrawBank": "no memory postcondition (the bank balance is not in the Observation)",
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
# widget names (A1's inventory must confirm every one)
# ------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class UINames:
    """What the enactor looks for in the tree. Names / texts are compared normalised (lower case, letters and digits
    only), so "Monkey Apprentice" matches "MonkeyApprentice". The first name of each entry is A1's inventory (the
    dylib's widget walk + ScreenDefinitions + the binary's button constructions, ui-tree-dylib hand-back
    2026-11-04); the older guesses stay behind it. Located by ``extra`` (no name): the shop cards (unnamed
    CTowerSelectionButtons, ``extra.tower``), the send cells (all named "BloonSet": ``extra.bloon`` + the row + the
    order, :meth:`UIActionPlanner.send_cell`), the power buttons (``extra.power``), the income boosts (all named
    "Income": ``extra.index``), the panel's tower (the panel screen's ``extra.tower_id`` / ``tower_type``)."""

    shop_screen: str = "CTowerSelectionScreen_Tablet"
    send_screen: str = "CBloonSpawningScreen_Tablet"
    income_screen: str = "CIncomeBoostScreen_Tablet"
    #: a selected tower's panel (and the Mortar's target screen): ``live.actuate.TOWER_PANEL_CLASSES``
    panel_classes: str = TOWER_PANEL_CLASSES
    rules_popup: str = "CRuleSetPopup"
    #: the class of a power button (the HUD's three)
    power_button_cls: str = "CPowerButton"
    upgrade: tuple[tuple[str, ...], tuple[str, ...]] = (
        ("FirstUpgrade", "Upgrade0", "UpgradeButton0", "UpgradePath0", "Path0"),
        ("SecondUpgrade", "Upgrade1", "UpgradeButton1", "UpgradePath1", "Path1"))
    sell: tuple[str, ...] = ("Sell", "SellButton")
    #: the targeting cycle button (A1: PrevTargetMode / NextTargetMode, the mode's text between them, read live)
    target: tuple[str, ...] = ("NextTargetMode", "Target", "SetTarget", "TargetButton", "Targeting")
    target_prev: tuple[str, ...] = ("PrevTargetMode",)
    ability: tuple[str, ...] = ("Ability", "AbilityButton", "UseAbility")
    next_page: tuple[str, ...] = ("NextPage",)
    prev_page: tuple[str, ...] = ("PrevPage",)
    camo: tuple[str, ...] = ("Camo", "CamoToggle")
    regrow: tuple[str, ...] = ("Regen", "Regrow", "RegenToggle", "RegrowToggle")
    #: a popup's close widget (A1: CRuleSetPopup Continue, CEventsPanelPopup / CCrossPromoPopup Back,
    #: CDisconnectScreen Ok; never DontShowCheck / Open / Quit: not in the list)
    close: tuple[str, ...] = ("Continue", "Back", "Ok", "Close", "CloseButton", "X", "Okay", "Done", "Cancel", "No")
    #: a boost button: ``extra.index`` (A1: every button is named "Income"), else one of these with ``{i}`` = its
    #: index, else the text "+<boost>"
    boost: tuple[str, ...] = ("IncomeBoost{i}", "Boost{i}", "BoostButton{i}")
    #: the ``extra`` keys of a toggle's on / off state, and of its lock
    toggle_state_keys: tuple[str, ...] = ("on", "checked", "selected", "toggled", "active", "state")
    toggle_locked_keys: tuple[str, ...] = ("locked",)
    #: the ``extra`` keys naming the tower a panel belongs to: its game id / its type
    panel_tower_id_keys: tuple[str, ...] = ("tower_id", "tower_gid", "gid")
    panel_tower_type_keys: tuple[str, ...] = ("tower_type", "tower", "type")
    #: names of a panel's title widget (its text names the tower type)
    panel_title: tuple[str, ...] = ("TowerName", "Title", "Name")
    #: the ``extra`` keys of a shop card's tower / a send cell's bloon set / a power button's power
    card_keys: tuple[str, ...] = ("tower", "tower_type", "type")
    cell_keys: tuple[str, ...] = ("bloonset", "set")
    #: a send cell (A1: CBloonButton "BloonSet", ``extra.bloon`` = the bloon TYPE, ``extra.bloon_flag``)
    cell_name: str = "BloonSet"
    power_keys: tuple[str, ...] = ("power",)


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
    want = {_norm(n) for n in names}
    return _norm(getattr(w, "name", "")) in want or _norm(getattr(w, "text", "")) in want


def wjson(w: Any) -> dict[str, Any]:
    """A widget as evidence (path, class, name, text, rect, visible, enabled)."""
    return {"path": "/".join(str(p) for p in _path(w)), "cls": str(getattr(w, "cls", "")),
            "name": str(getattr(w, "name", "")), "text": str(getattr(w, "text", ""))[:40],
            "rect": [round(v, 2) for v in _rect(w)], "visible": bool(getattr(w, "visible", False)),
            "enabled": bool(getattr(w, "enabled", False))}


def _pt(p: Sequence[float]) -> list[float]:
    return [round(float(p[0]), 2), round(float(p[1]), 2)]


def bloon_of_set(bloonset: str) -> str | None:
    """A send set's bloon type: ``RedGroup1`` -> Red, ``MOABSpaced1`` -> MOAB (None: not a set name)."""
    m = re.match(r"^([A-Za-z]+?)(Group|Spaced)\d*$", str(bloonset or ""))
    return m.group(1) if m else None


def send_rows(top: Sequence[str] | None = None, bottom: Sequence[str] | None = None) -> dict[str, tuple[int, str, int]]:
    """bloonset -> (row, bloon type, k): the send panel's row (0: ``layout.SEND_TOP``, the upper; 1:
    ``SEND_BOTTOM``) and that the set is the k-th cell of its bloon type in its row, left to right
    (``ScreenDefinitions/BloonSpawningScreen/BloonSets.json`` order: RainbowSpaced1 is the bottom row's first Rainbow,
    RainbowGroup1 its second). A1: every cell is named "BloonSet" and knows only its bloon type."""
    if top is None or bottom is None:
        from bloonsim.screen.layout import SEND_BOTTOM, SEND_TOP

        top, bottom = SEND_TOP if top is None else top, SEND_BOTTOM if bottom is None else bottom
    out: dict[str, tuple[int, str, int]] = {}
    for row, names in enumerate((top, bottom)):
        seen: dict[str, int] = {}
        for n in names:
            b = bloon_of_set(n)
            if b is None:
                continue
            out.setdefault(n, (row, b, seen.get(b, 0)))
            seen[b] = seen.get(b, 0) + 1
    return out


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
    if ex.get("available") is False:
        return f"unavailable (availability {ex.get('availability')}: unaffordable / none left / locked)"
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


class UIExecutor(AsyncExecutor):
    """``AsyncExecutor`` (its queue rules unchanged) that runs :class:`UIStep`s and keeps each order's evidence list
    (``evidence[seq]``, filled by the planner while it plans and runs the order). A :class:`UIAbort` ends the order:
    ``plan: <why>`` when nothing of it was posted (refused), ``ui: <why>`` after input (failed)."""

    def __init__(self, *a: Any, **kw: Any) -> None:
        super().__init__(*a, **kw)
        self.evidence: dict[int, list[dict[str, Any]]] = {}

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


class UIScreenActuator(ScreenActuator):
    """``ScreenActuator`` whose rows carry the order's ``evidence`` (:class:`UIExecutor`)."""

    def _row(self, t: Any) -> dict[str, Any]:
        row = super()._row(t)
        store = getattr(self.executor, "evidence", None)
        row["evidence"] = (store.pop(int(t.seq), None) if isinstance(store, dict) else None) or []
        return row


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
    #: after a placement: how long to look for the placed tower's panel (then Escape); a later panel is closed by the
    #: next action's guard
    place_panel_wait_s: float = 0.25
    #: after the placement hover: how long to wait for the next frame before reading the ghost's verdict
    ghost_wait_s: float = 0.1
    guard_rounds: int = 3
    max_page_clicks: int = 8
    #: a HUD widget at most this many square units big that contains a field point covers it (placements refused)
    cover_max_area: float = 0.2 * 512.0 * 384.0
    #: locate a power button by its index among the power buttons (sorted by x) when no name matches (an assumption:
    #: off until A1 confirms the order)
    power_index_fallback: bool = False
    #: the income boost buttons ((cost, boost) per index; None: the data file, else :data:`DEFAULT_BOOSTS`)
    boosts: tuple[tuple[float, float], ...] | None = None
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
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
        if getattr(s, "truncated", False):
            self._note(tree="truncated", screens=list(getattr(s, "truncated_screens", ()) or ()),
                       tick=getattr(s, "tick", None))
        return s

    def _window_check(self, snap: Any, *, plan: bool = False, sent: bool = False) -> None:
        """ui-tree-2 ``Geometry.usable()``: a minimised / occluded / off-screen window or the Steam overlay up takes
        no click: refused at plan time (:class:`PlanError`), an abort before the next input at run time; the window
        state goes into the evidence. A tree without the state bits counts as usable."""
        g = getattr(snap, "geometry", None)
        usable = getattr(g, "usable", None)
        if not callable(usable) or usable():
            return
        st = g.window_state() if callable(getattr(g, "window_state", None)) else {}
        bad = [k for k, v in (("minimised", st.get("minimised")), ("occluded", st.get("occluded")),
                              ("off screen", st.get("on_screen") is False), ("overlay", st.get("overlay"))) if v]
        self._note(step="window not usable", window_state={k: v for k, v in st.items() if k != "frame"},
                   tick=getattr(snap, "tick", None))
        msg = f"the game window is not usable for input ({', '.join(bad) or 'no mapping'}): no click"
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
        return str(getattr(w, "cls", "")) == self.names.rules_popup

    def _popups(self, snap: Any) -> list[Any]:
        try:
            pops = list(snap.popups() or ())
        except Exception:  # noqa: BLE001 - a tree without the popup list: the rules popup by class only
            pops = []
        pops += self._roots(snap, self.names.rules_popup)
        out, seen = [], set()
        for p in pops:
            if getattr(p, "visible", False) and _path(p) not in seen:
                seen.add(_path(p))
                out.append(p)
        return sorted(out, key=lambda p: not self._is_rules(p))

    def _close_widget(self, snap: Any, popup: Any) -> Any:
        c = [w for w in self._find(snap, lambda w: _under(w, popup) and _named(w, self.names.close))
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

    # widgets by role
    def shop_card(self, snap: Any, tower: str) -> Any:
        keys = self.names.card_keys

        def pred(w: Any) -> bool:
            return _named(w, (tower,)) or any(_norm(_extra(w).get(k)) == _norm(tower) for k in keys)
        c = self._in_screen(snap, self.names.shop_screen, pred)
        return c[0] if c else None

    def send_cell(self, snap: Any, bloonset: str) -> Any:
        """The cell of ``bloonset``: a widget named / tagged with the set (a build that publishes it), else A1's
        shape: the "BloonSet" cells of the send panel split into the two rows by y (the upper row = ``SEND_TOP``),
        the k-th cell of the set's bloon type in its row, left to right (:func:`send_rows`); None when the tree does
        not show that many."""
        keys = self.names.cell_keys

        def pred(w: Any) -> bool:
            return _named(w, (bloonset,)) or any(_norm(_extra(w).get(k)) == _norm(bloonset) for k in keys)
        c = self._in_screen(snap, self.names.send_screen, pred)
        if c:
            return c[0]
        where = send_rows().get(bloonset)
        if where is None:
            return None
        row, bloon, k = where
        cells = self._in_screen(snap, self.names.send_screen,
                                lambda w: _norm(getattr(w, "name", "")) == _norm(self.names.cell_name)
                                and cell_bloon(w) is not None)
        if not cells:
            return None
        ys = sorted({round(_rect(w)[1], 1) for w in cells})
        h = max(_rect(w)[3] for w in cells) or 1.0
        split = (ys[0] + ys[-1]) / 2.0 if ys[-1] - ys[0] > h / 2.0 else None
        rows = ([w for w in cells if _rect(w)[1] < split], [w for w in cells if _rect(w)[1] >= split]) \
            if split is not None else (cells, [])
        same = sorted((w for w in rows[row] if _norm(cell_bloon(w)) == _norm(bloon)), key=lambda w: _rect(w)[0])
        return same[k] if k < len(same) else None

    def send_widget(self, snap: Any, names: Sequence[str]) -> Any:
        c = self._in_screen(snap, self.names.send_screen, lambda w: _named(w, names))
        return c[0] if c else None

    def toggle(self, snap: Any, key: str) -> Any:
        return self.send_widget(snap, self.names.camo if key == "camo" else self.names.regrow)

    def chevron(self, snap: Any, direction: str) -> Any:
        return self.send_widget(snap, self.names.next_page if direction == "next" else self.names.prev_page)

    def power_button(self, snap: Any, power: str, index: int | None) -> Any:
        cls, keys = self.names.power_button_cls, self.names.power_keys
        btns = self._find(snap, lambda w: str(getattr(w, "cls", "")) == cls)
        named = [w for w in btns if _named(w, (power,)) or any(_norm(_extra(w).get(k)) == _norm(power) for k in keys)]
        if not named:
            named = [w for w in self._find(snap, lambda w: any(_norm(_extra(w).get(k)) == _norm(power) for k in keys))]
        if named:
            return sorted(named, key=lambda w: int(getattr(w, "depth", 0)))[0]
        if self.power_index_fallback and index is not None:
            order = sorted((w for w in btns if getattr(w, "visible", False)), key=lambda w: _center(w)[0])
            return order[index] if 0 <= index < len(order) else None
        return None

    def boost_button(self, snap: Any, index: int, boost: float | None) -> Any:
        """``extra.index`` first (A1: the four buttons are all named "Income", with ``extra.cost / boost /
        index``), then a name with the index, then the text "+<boost>"."""
        by_index = self._in_screen(snap, self.names.income_screen, lambda w: _extra(w).get("index") == index)
        if by_index:
            return by_index[0]
        names = [n.format(i=index) for n in self.names.boost]
        texts = [f"+{boost:g}"] if boost is not None else []
        c = self._in_screen(snap, self.names.income_screen,
                            lambda w: _named(w, names) or (bool(texts) and _norm(getattr(w, "text", "")) in
                                                           {_norm(t) for t in texts}))
        return c[0] if c else None

    def in_panel(self, snap: Any, panel: Any, names: Sequence[str]) -> Any:
        c = [w for w in self._find(snap, lambda w: _under(w, panel) and _named(w, names))]
        c.sort(key=lambda w: (not getattr(w, "visible", False), int(getattr(w, "depth", 0))))
        return c[0] if c else None

    def panel_identity(self, snap: Any, panel: Any) -> dict[str, Any]:
        """What the tree says the panel's tower is: ``tower_id`` (the game's id) / ``tower_type`` (empty: unknown)."""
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
        if "tower_type" not in out:
            t = self.in_panel(snap, panel, nm.panel_title)
            if t is not None and str(getattr(t, "text", "")).strip():
                out["tower_type"] = str(t.text)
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

    def _escape(self, io: Any, why: str, snap: Any = None) -> None:
        io.key("escape")
        self._note(step="escape", why=why, tick=getattr(snap, "tick", None))

    def _click(self, io: Any, snap: Any, w: Any, what: str) -> None:
        self._window_check(snap, sent=True)  # the first click of an order was checked by _clear (sent right there)
        gp = _center(w)
        wp = self.window_pt(gp)
        io.click(*wp)
        self._note(step=what, widget=wjson(w), game=_pt(gp), window=_pt(wp), tick=getattr(snap, "tick", None))

    def _clear(self, io: Any, locate: Callable[[Any], Any] | None, point: tuple[float, float] | None,
               what: str) -> tuple[Any, Any, bool]:
        """Close whatever must close before the click on ``locate(snap)`` (or the game ``point``): (snapshot, the
        located widget, input posted). :class:`UIAbort` after :attr:`guard_rounds` rounds."""
        posted, why = False, ""
        for _ in range(max(1, int(self.guard_rounds))):
            snap = self._snap_run(sent=posted)
            w = locate(snap) if locate is not None else None
            gp = _center(w) if w is not None else point
            b = self._blocker(snap, w, gp)
            if b is None:
                self._window_check(snap, sent=posted)
                return snap, w, posted
            kind, bw, why = b
            if kind == "cover":  # not a popup / panel the guard can close: the click would land on it
                raise UIAbort(f"{what}: {why}: not clicked", sent=posted)
            close = self._close_widget(snap, bw) if kind == "popup" else None
            if close is not None:
                self._click(io, snap, close, f"close {bw.cls} before {what}")
            else:
                self._escape(io, f"{why} up before {what}", snap)
            posted = True
            path, cls = _path(bw), str(getattr(bw, "cls", ""))
            self._wait(lambda s: not any(_path(x) == path and getattr(x, "visible", False)
                                         for x in s.find(cls=cls)), self.ui_wait_s)
        raise UIAbort(f"{what}: {why} still up after {self.guard_rounds} tries", sent=posted)

    def _run_click(self, io: Any, locate: Callable[[Any], Any], what: str, *, sent_before: bool = False) -> bool:
        snap, w, posted = self._clear(io, locate, None, what)
        sent = posted or sent_before
        if w is None:
            raise UIAbort(f"{what}: no such widget in the UI tree (tick {getattr(snap, 'tick', None)})", sent=sent)
        if not getattr(w, "visible", False):
            raise UIAbort(f"{what}: widget {wjson(w)['path']} not visible", sent=sent)
        if not getattr(w, "enabled", False):
            raise UIAbort(f"{what}: widget {wjson(w)['path']} disabled", sent=sent)
        why = greyed(w)
        if why:
            raise UIAbort(f"{what}: widget {wjson(w)['path']} {why}: not clicked", sent=sent)
        self._click(io, snap, w, what)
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
        if move_first:
            io.move(*wp)
            self.sleep(0.04)
        if ghost:
            t0 = getattr(snap, "tick", None)
            s = self._wait(lambda s: getattr(s, "tick", None) != t0, self.ghost_wait_s) or self._snapshot()
            pv = getattr(s, "placement_valid", None) if s is not None else None
            gw = s.placement() if s is not None and callable(getattr(s, "placement", None)) else None
            self._note(step="placement ghost", valid=pv, ghost={k: v for k, v in _extra(gw).items()
                                                               if k.startswith(("ghost_", "placement_"))},
                       tick=getattr(s, "tick", None))
            if pv is False:
                self._escape(io, f"{what}: the placement ghost is red (the client refuses the spot)", s)
                raise UIAbort(f"{what}: the client's placement ghost is red at game {gp[0]:.1f},{gp[1]:.1f} "
                              f"(track / mask / another tower / cash): not clicked, Escape pressed", sent=True)
        io.click(*wp)
        self._note(step=what, field=_pt((x, y)), slot=fm.slot, rect=list(fm.rect), game=_pt(gp), window=_pt(wp),
                   tick=getattr(snap, "tick", None))
        return True

    def _run_select(self, io: Any, fm: FieldMap, tv: Any, what: str) -> bool:
        """Click tower ``tv`` at its memory position, wait for its panel, check the panel is that tower's."""
        snap = self._snap_run()
        if self._panels(snap):  # whichever tower's panel is up: closed first, the click then opens ours
            self._escape(io, f"a tower panel was up before {what}", snap)
            if self._wait(lambda s: not self._panels(s), self.ui_wait_s) is None:
                raise UIAbort(f"{what}: a tower panel stayed up after Escape", sent=True)
        gp = fm.to_game(tv.x, tv.y)
        snap, _w, _p = self._clear(io, None, gp, what)
        wp = self.window_pt(gp)
        io.click(*wp)
        self._note(step=what, tower_id=int(tv.id), type=tv.type_name, field=_pt((tv.x, tv.y)), slot=fm.slot,
                   game=_pt(gp), window=_pt(wp), tick=getattr(snap, "tick", None))
        s = self._wait(lambda s: bool(self._panels(s)), self.select_wait_s)
        if s is None:
            raise UIAbort(f"{what}: no tower panel within {self.select_wait_s:g} s after clicking tower {tv.id} "
                          f"({tv.type_name}) at game {gp[0]:.1f},{gp[1]:.1f}", sent=True)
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

    def _run_panel_button(self, io: Any, names: Sequence[str], what: str, *, anywhere: bool = False,
                          upgrade: bool = False) -> bool:
        snap, pn = self._panel_now(io, what)
        w = self.in_panel(snap, pn, names)
        if w is None and anywhere:
            c = [x for x in self._find(snap, lambda x: _named(x, names)) if getattr(x, "visible", False)]
            w = c[0] if c else None
        state = None
        if w is None or not getattr(w, "visible", False) or not getattr(w, "enabled", False):
            state = "no widget named " + "/".join(names) if w is None else \
                f"widget {wjson(w)['path']} {'disabled' if getattr(w, 'visible', False) else 'not visible'}"
        elif upgrade:
            us = upgrade_state(snap, w)
            self._note(step=f"{what} box", upgrade_state=us, widget=wjson(w), tick=getattr(snap, "tick", None))
            if us is not None and us != "available":
                state = f"the upgrade box shows {us}"
        if state is None and greyed(w):
            state = f"widget {wjson(w)['path']} {greyed(w)}"
        if state is not None:
            self._escape(io, f"{what}: {state}", snap)
            raise UIAbort(f"{what}: {state} in the panel; Escape pressed", sent=True)
        self._click(io, snap, w, what)
        return True

    def _run_target(self, io: Any, tv: Any, mode: str, modes: Sequence[str]) -> bool:
        """The targeting: a panel widget named the mode (clicked once), else the cycling button clicked until its text
        reads the mode (text not a mode: the memory count of clicks)."""
        what = f"targeting {mode}"
        snap, pn = self._panel_now(io, what)
        cyc = self.in_panel(snap, pn, self.names.target)
        known = {_norm(m) for m in modes}
        direct = [w for w in self._find(snap, lambda w: _under(w, pn) and _norm(getattr(w, "name", "")) == _norm(mode))
                  if cyc is None or _path(w) != _path(cyc)]
        if direct and getattr(direct[0], "enabled", False):
            self._click(io, snap, direct[0], what)
            return True
        if cyc is None or not getattr(cyc, "enabled", False):
            self._escape(io, f"{what}: no target button", snap)
            raise UIAbort(f"{what}: no enabled target button in the panel; Escape pressed", sent=True)

        def readout(s: Any) -> Any:
            """The mode's text (A1: a text widget of the panel between PrevTargetMode and NextTargetMode, read
            live): the cycle button's own text when it reads a mode, else the panel's text widget that does."""
            c = self.in_panel(s, pn, self.names.target)
            if c is not None and _norm(getattr(c, "text", "")) in known:
                return c
            ts = [w for w in self._find(s, lambda w: _under(w, pn) and _norm(getattr(w, "text", "")) in known)
                  if getattr(w, "visible", False)]
            return ts[0] if ts else None
        rd = readout(snap)
        if rd is None:  # the tree does not show the mode: the memory count
            cur = tv.targeting if tv.targeting in modes else modes[0]
            n = (list(modes).index(mode) - list(modes).index(cur)) % len(modes)
            for i in range(n):
                self._click(io, snap, cyc, f"{what} (cycle {i + 1} of {n}, from memory {cur})")
                self.sleep(self.timing.after_click)
            return n > 0
        clicks = 0
        while _norm(getattr(rd, "text", "")) != _norm(mode):
            if clicks >= len(modes):
                raise UIAbort(f"{what}: the mode reads {rd.text!r} after {clicks} clicks", sent=True)
            prev = getattr(rd, "text", "")
            self._click(io, snap, cyc, f"{what} (cycle {clicks + 1}: reads {prev!r})")
            clicks += 1
            s = self._wait(lambda s: (lambda r: r is not None and getattr(r, "text", "") != prev)(readout(s)),
                           self.ui_wait_s)
            if s is None:
                raise UIAbort(f"{what}: the mode still reads {prev!r} after the click", sent=True)
            snap, rd = s, readout(s)
            cyc = self.in_panel(s, pn, self.names.target) or cyc
        return clicks > 0

    def _run_deselect(self, io: Any, wait_s: float, what: str) -> bool:
        """Escape when (within ``wait_s``) a tower panel shows; nothing otherwise (never a blind Escape)."""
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
        self._click(io, snap, w, what)
        if self.tracker is not None:
            self.tracker.clicked(key)
        if known:
            s = self._wait(lambda s: (lambda t: t is not None and toggle_state(t, self.names.toggle_state_keys)
                                      == bool(want))(self.toggle(s, key)), self.ui_wait_s)
            if s is None:
                raise UIAbort(f"{what}: the tree still shows it {'off' if want else 'on'} after the click", sent=True)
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
            snap, cell, pp = self._clear(io, lambda s: self.send_cell(s, bloonset), None, f"page to {bloonset}")
            posted = posted or pp
            if cell is None:
                raise UIAbort(f"send cell {bloonset} gone from the UI tree", sent=posted)
            if self._shown(snap, cell):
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
            self._click(io, snap, chev, f"{direction} page (for {bloonset})")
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
            raise PlanError(f"no shop card widget for {a.tower} under {self.names.shop_screen} (tick "
                            f"{getattr(snap, 'tick', None)})")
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
                Step("wait", seconds=self.timing.after_click),
                UIStep(what, lambda io: self._run_field(io, fm, a.x, a.y, what, move_first=True,
                                                        escape_on_abort=True, ghost=True)),
                Step("wait", seconds=self.timing.after_click),
                _verify(),
                UIStep("deselect after placement", lambda io: self._run_deselect(io, self.place_panel_wait_s,
                                                                                  "deselect after placement"))]

    def _tower_steps(self, est: Any, tv: Any, what: str) -> tuple[FieldMap, list[Any]]:
        fm = self._field()
        snap = self._snap_plan()
        gp = fm.to_game(tv.x, tv.y)
        self._clickable_point(snap, gp, f"select tower {tv.id}")
        self._note(plan=what, tower_id=int(tv.id), type=tv.type_name, field=_pt((tv.x, tv.y)), slot=fm.slot,
                   game=_pt(gp), tick=getattr(snap, "tick", None))
        return fm, [UIStep(f"select tower {tv.id}", lambda io: self._run_select(io, fm, tv, f"select tower {tv.id}")),
                    Step("wait", seconds=self.timing.after_click)]

    def _escape_after(self, what: str) -> UIStep:
        return UIStep(f"deselect after {what}", lambda io: self._run_deselect(io, 0.0, f"deselect after {what}"))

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
        _fm, steps = self._tower_steps(est, tv, f"upgrade {tv.id} path {path + 1}")
        what = f"upgrade path {path + 1}"
        return steps + [UIStep(what, lambda io: self._run_panel_button(io, self.names.upgrade[path], what,
                                                                        upgrade=True)),
                        Step("wait", seconds=self.timing.after_click), _verify(), self._escape_after(what)]

    def _plan_SellTower(self, a: SellTower, est: Any) -> list[Any]:
        tv = self._own_tower(est, a.tower_id)
        _fm, steps = self._tower_steps(est, tv, f"sell {tv.id}")
        return steps + [UIStep("sell", lambda io: self._run_panel_button(io, self.names.sell, "sell")),
                        Step("wait", seconds=self.timing.after_click), _verify()]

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
        _fm, steps = self._tower_steps(est, tv, f"targeting {tv.id} -> {a.mode}")
        return steps + [UIStep(f"targeting {a.mode}", lambda io: self._run_target(io, tv, a.mode, modes)),
                        Step("wait", seconds=self.timing.after_click), _verify(), self._escape_after("targeting")]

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
        _fm, steps = self._tower_steps(est, tv, f"ability {tv.id}")
        return steps + [UIStep("ability", lambda io: self._run_panel_button(io, self.names.ability, "ability",
                                                                            anywhere=True)),
                        Step("wait", seconds=self.timing.after_click), _verify(), self._escape_after("ability")]

    def _plan_SendBloons(self, a: SendBloons, est: Any) -> list[Any]:
        obs = est.observation
        bs = a.bloonset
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
            raise PlanError(f"send {bs}: no send cell widget named {bs} under {self.names.send_screen}")
        if not getattr(cell, "enabled", False):
            raise GameRefusal(RejectReason.SEND_LOCKED, f"the UI tree shows the send cell {bs} disabled "
                                                        f"({wjson(cell)['path']}, tick {getattr(snap, 'tick', None)})")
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
        self._note(plan="SendBloons", cell=wjson(cell), cost=cost, tick=getattr(snap, "tick", None))
        what = f"send cell {bs}"
        return steps + [UIStep(f"page to {bs}", lambda io: self._run_page(io, bs)),
                        UIStep(what, lambda io: self._run_click(io, lambda s: self.send_cell(s, bs), what)),
                        Step("wait", seconds=self.timing.after_click), _verify()]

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
            raise PlanError(f"no power button widget for {a.power} ({self.names.power_button_cls})")
        if getattr(btn, "visible", False) and not getattr(btn, "enabled", False):
            raise GameRefusal(RejectReason.POWER_NOT_READY, f"the UI tree shows the {a.power} button disabled "
                                                            f"({wjson(btn)['path']})")
        self._usable(snap, btn, f"power {a.power}")
        self._note(plan="ActivatePower", button=wjson(btn), mode=mode, tick=getattr(snap, "tick", None))
        what = f"power {a.power}"
        steps: list[Any] = [UIStep(what, lambda io: self._run_click(
            io, lambda s: self.power_button(s, a.power, index), what)), Step("wait", seconds=self.timing.after_click)]
        if mode == "Tower":
            steps += [UIStep(f"{a.power} at {a.x:.1f},{a.y:.1f}", lambda io: self._run_field(
                io, fm, float(a.x), float(a.y), f"{a.power} at {a.x:.1f},{a.y:.1f}", escape_on_abort=True)),
                Step("wait", seconds=self.timing.after_click)]
        elif mode == "TargetTower":
            steps += [UIStep(f"{a.power} on tower {tv.id}", lambda io: self._run_field(
                io, fm, tv.x, tv.y, f"{a.power} on tower {tv.id}", escape_on_abort=True)),
                Step("wait", seconds=self.timing.after_click)]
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
            raise PlanError(f"income boost {i}: no button widget under {self.names.income_screen}")
        self._usable(snap, btn, f"income boost {i}")
        self._note(plan="IncomeBoost", button=wjson(btn), cost=cost, boost=boost, tick=getattr(snap, "tick", None))
        what = f"income boost {i}"
        return [UIStep(what, lambda io: self._run_click(io, lambda s: self.boost_button(s, i, boost), what)),
                Step("wait", seconds=self.timing.after_click), _verify()]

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

    def capabilities(self) -> frozenset[str]:
        return UI_KINDS

    def submit(self, action: Any, *, tick: int, obs: Any = None, decision: int = 0, early: bool = False) -> Ticket:
        with self._lock:
            t = self._ticket(action, tick, decision, early)
            why = ui_unsupported_reason(action)
            if why is not None:
                k = kind_of(action)
                self.unsupported[k] = self.unsupported.get(k, 0) + 1
                self.actuator._write(self._row_unsupported(t, why, obs))
                self._finish(t, "refused", why)
                return t
            rows = self.actuator.rows
            n0 = len(rows)
            et = self.actuator.submit(action, decision=int(decision), tick=int(tick), early=bool(early))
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


__all__ = ["DEFAULT_BOOSTS", "FieldMap", "IncomeBoost", "UIAbort", "UIActionPlanner", "UIEnactor", "UIExecutor",
           "UINames", "UIScreenActuator", "UIStep", "UI_KINDS", "UI_STEP", "UI_UNSUPPORTED", "bloon_of_set",
           "cell_bloon", "dump_evidence", "evidence_of", "greyed", "send_rows", "toggle_state", "ui_unsupported_reason",
           "upgrade_state", "wjson"]
