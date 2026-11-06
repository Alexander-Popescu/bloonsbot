"""Actions -> mouse / keyboard steps on the game window, executed with timing and verified by re-reading.  [IO]

``ActionPlanner.plan(action, estimate)`` turns one ``bloonsim.match.actions`` action into ``Step``s in screen
points (via the calibrated ``FrameGeometry`` and the resolved HUD layout). ``Executor`` runs the steps on an
``InputBackend`` (``backends.QuartzBackend`` live, ``DryRunBackend`` logs only), waits, re-reads the screen through
a ``read()`` callback and checks the step's verification; failures are retried a bounded number of times and
reported. Successful actions are booked into the estimator (``StateEstimator.note_action``). ``Executor`` blocks
its caller until the action is verified: it is for offline and turn-based use (tests, ``SimGameWindow`` in game
time, the ``dryrun`` command).

Live, the estimator loop must never wait for the mouse: ``AsyncExecutor`` queues actions (``submit`` returns an
``ActionTicket`` at once), runs them on its own thread, and verifies them against the next frames the loop
publishes with ``observe(stamped_observation)`` -- it never captures, reads or books anything itself; finished
tickets come back from ``observe`` and the loop books them into the estimator on its own thread
(``bloonsim.screen.live.LiveLoop``). Each ticket carries click -> first frame showing the effect
("click-to-screen") and click -> verified Observation times.

Detached verification (``AsyncExecutor(async_verify=True)``; ``bloonsim.live.actuate.ScreenActuator`` turns it on
for the memory feed, whose predicates claim each event once, so two orders never verify on one effect): E10 match 2
held the queue ~2.0 s behind every failing verification (1.0 s timeout + publish slack on 1 Hz frames), 100 failed
sends pushed every later order 3-11 s back. The rules now:

* an order's input steps (its deselect / page-back included) go out at once; its *last* ``verify`` step is detached:
  it is checked on every frame ``observe`` publishes (capture at or after the last input before it, each frame once)
  for at most ``verify_bounds[kind]`` s (default sends 2 s, placements 3 s, else 2 s; capture time, plus
  ``publish_slack`` on the clock), and never holds the next order. Earlier ``verify`` steps (a precondition such as
  the screen's "upgrade panel open") still block, with their own timeout. A detached verification is never retried.
* physical conflicts are serialised explicitly: the worker finishes one order's input steps before the next order's
  first input (+ ``Timing.between_actions``: the 6.24 client refuses a placement at the same moment as a send), and an
  order that selects a tower (``conflict_key``: upgrade / sell / targeting / ability / withdraw / aim / a targeted
  power) waits until no detached verification on the same tower is pending (bounded by that verification's window).
* stale orders are dropped with a ``"dropped: ..."`` reason (branch live-caps-pro: a sampled pro gap, e.g. send ->
  place p50 5.3 s, is pacing, never age): an order is stale when it is more than ``max_age_s`` behind its *paced*
  time (``InputPacer.due``: the previous input's paced time + the order's gap, never before its submit; queue,
  conflict, panel and frame waits and slow posts put it behind, its own gap does not), checked when the worker takes
  it and again once its gap has elapsed; an order superseded by a newer decision's order with the same ``order_key``
  (kind + target) submitted while it waited is dropped at the same two points (a decision-paced order, a kill
  burst's input with ``gap_s``, is never superseded). As it goes out, an order whose decision's frame
  (``submit(t_decision=...)``) is older than ``max_frame_age_s`` (default 1 s) is planned again on the newest frame
  instead of being dropped (``AsyncExecutor.replanned``; a ``replan`` row in its gaps); a decision-paced order is
  never re-planned (its burst was planned from one state; its schedule is authoritative). [e10_match11] A purchase
  (:data:`PURCHASE_KINDS`: place / upgrade / power / targeting / sell) is never stale: it is dropped only when
  superseded, or refused by the plan (re-planned on the newest frame) at click time (farms 3.98 / 5.69 s and Eco
  Boost 5.92 / 8.25 s stale behind the routine send chain).
* a decision-paced order (``gap_s``: the kill burst's schedule, ``live.actuate.burst_gaps``) lands its *commit* (last
  input) on the gap: its inner gaps are pre-sampled and taken off the first (``InputPacer.fit``).
* ``idle``: nothing queued or posting, and no open verification other than a send's or an aim's.
* ``close`` finishes every ticket: the ones the worker had not taken and the pending verifications get an
  ``"executor closed ..."`` result, so no order's row is lost (E10 match 2: 131 submitted, 130 rows).

Human input timing (branch live-human-timing; owner 2026-11-04: "every input needs this treatment, bruh half a second
between each send is not human at all ... you literally have real data"; earlier "dont send everything on the same
tick"): every input an executor posts is spaced from the one before it by a gap sampled from the pro tables
(``decision/human_timing.json`` key ``executor``, built by ``tools/timing_tables.py`` from the 285 pro replay matches;
:class:`HumanGaps`), never a fixed constant:

* each input ``Step`` names the gap before it (``Step.gap``: ``hud_field`` card -> field / select -> panel button /
  power button -> field, ``send_repeat`` the same cell again, ``send_switch`` toggle / chevron / another cell,
  ``target_repeat``, ``key`` an Escape after a click, ``hover`` the move -> click of a placement); the UI planner's
  located gestures pace their inputs the same way (``live.enact_ui``). :class:`InputPacer` sleeps until the previous
  input + the sampled gap (time spent planning or waiting for a panel counts toward it: a gap is a floor, the client's
  own wait conditions stay as they are);
* the first input of an order waits the *between-actions* gap: commit to commit, sampled from the pair of the previous
  order and this one (``send_repeat`` for the same send set, ``send_switch`` another set, ``upgrade_repeat`` /
  ``button_to_button`` / ``other_tower`` for upgrades, ``placement``, ``target_repeat``, else ``pair:A->B`` or the
  pooled ``distinct``), less the order's own lead sub-step gap (``hud_field`` for a placement, a tower panel order or a
  placed power), which is pre-sampled and then used for that sub-step; a gap the decision passes
  (``submit(gap_s=...)`` or an action's ``gap_s`` attribute, ``dec-powers``) replaces the sampled total;
* the whole sampled total is kept (branch live-caps-pro: no longer cut under ``max_age_s``: the stale rule measures
  from the paced time) and waited before the order's first input, after its plan (``InputPacer.settle``);
* [live-urgency] an *urgent* order (:class:`Urgency`: the decision side's tag, ``SearchPlayer.urgency_of``: a fix
  need, a reaction to a rush, a kill order / the start of a kill burst, an empty-board buy) does not wait the pair
  gap from the previous order: it goes on the pros' *reaction* timing measured from its trigger (the rush's first
  spawn on our field, the scan's first failing forecast, the kill think's robust verdict): its first input is due
  ``sample(reaction table) - time since the trigger`` from now (``max(0, ...)``; the table: ``human_timing.json``
  ``reaction.first_input`` of the rush class, else the pooled ``all``: p10 0.37 s, p50 3.5 s, p90 13.4 s, n 3103),
  so a trigger already older than the sample sends the order at once, with only its sub-step gaps (and the one-tick
  floor after the previous input). Routine orders (line steps, eco sends, collects, Eco Boost, untagged) keep the
  pair gaps; a decision's gap (``gap_s``: a kill burst's later inputs) keeps its schedule. Every order's ``between``
  row names its ``rule`` (``routine`` / ``urgent`` / ``decision`` / ``legacy``);
* [live-priority] the queue has lanes (``AsyncExecutor.lane``): 0 collects, 1 urgent orders (fix / react / scan /
  kill, ``Urgency.urgent``), 2 routine; an order goes in behind the last queued one of its lane or a lower one (one
  lane keeps its order: a kill burst's inputs stay in sequence). A routine order still waiting its sampled gap
  before its first input yields to a queued urgent order (it goes back to the front of the routine lane, no input
  posted: ``InputPacer.settle(interrupt=)``); a routine order whose inputs began finishes first. A routine order
  superseded by a newer decision's order with the same ``order_key`` is dropped at that submit (never waits in the
  queue). The caps (``live.actuate``) count at the first input, so they are unchanged. [e10_match11] Inside the
  routine lane a purchase (and a decision-paced order, so a power's sequence stays whole) goes in ahead of the
  queued routine sends (not decision-paced; a ``jumped`` row in its gaps names how many), and a routine send still waiting its gap yields to a queued purchase the same way (back
  behind the queued purchases); a send whose input began finishes its click first;
* the one floor is :data:`INPUT_FLOOR_S` (one client tick): two inputs never share a tick;
* every gap of an order is logged on its ticket (``ActionTicket.gaps``: kind, planned s, waited s, source), the
  actuation rows carry them.

``human=None`` (an ``ActionPlanner``'s default; ``live.actuate.MemoryActionPlanner`` and ``live.enact_ui`` default to
the tables) keeps the layout era's ``Timing`` constants (offline / turn-based use and tests).

Client behaviour that is not known for the real game (layout ``options``): ``use_hotkeys`` (Steam hotkeys
1-4 towers, 5-7 powers, "," / "." upgrades, Backspace sell, Tab targeting; research/strategy/mechanics_tips.md),
``place_mode`` ("click": click shop then field; "drag": press on the shop button, release on the field),
``deselect`` ("escape" | "click_empty" | "none"). Since 6.24 the desktop client refuses a placement at the same
moment as a send, so the executor serialises actions with a gap (``Timing.between_actions``).
"""

from __future__ import annotations

import json
import logging
import math
import os
import queue
import random
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol, Sequence

import numpy as np

from bloonsim.match.actions import (ActivatePower, CollectAt, PlaceTower, SellTower, SendBloons, SetAimPoint,
                                    SetTargeting, TowerCommand, UpgradeTower, UseAbility, WithdrawBank)
from bloonsim.screen.calibrate import Calibration

Point = tuple[float, float]
log = logging.getLogger("bloonsim.screen.actuator")


@dataclass(frozen=True, slots=True)
class Step:
    kind: str  # move | click | down | up | key | wait | verify
    pt: Point | None = None
    key: str | None = None
    seconds: float = 0.0
    note: str = ""
    check: Callable[[Any], bool] | None = None  # verify: predicate on a fresh Estimate
    timeout: float = 0.0
    gap: str | None = None  # an input step: the kind of the gap before it (HumanGaps); None: the order's first input


@dataclass(frozen=True, slots=True)
class Timing:
    """The layout era's constants: used only where no :class:`HumanGaps` is given (``ActionPlanner.human`` None)."""

    after_click: float = 0.08
    after_key: float = 0.06
    between_actions: float = 0.12
    verify_timeout: float = 0.8
    verify_poll: float = 0.05


# ---------------------------------------------------------------------------------------------------------------
# human input timing (module docstring)
# ---------------------------------------------------------------------------------------------------------------
#: the pro timing tables (``tools/timing_tables.py``; key ``executor``)
HUMAN_TIMING_FILE = Path(__file__).resolve().parents[1] / "decision" / "human_timing.json"
#: the quantile grid of an executor table (p5 .. p95 every 5 points)
GAP_GRID: tuple[float, ...] = tuple(round(0.05 * i, 2) for i in range(1, 20))
#: one client tick (the replay's net tick, 60 per second)
TICK_S = 1.0 / 60.0
#: the one floor between two inputs: one client tick: never two in one tick
INPUT_FLOOR_S = TICK_S
#: [live-caps-pro] an order whose decision's frame is older than this (s) as it goes out is planned again on the newest
#: frame (``AsyncExecutor.max_frame_age_s``; a pro pair gap such as send -> place, p50 5.3 s, outlives the frame)
DEFAULT_MAX_FRAME_AGE_S = 1.0
#: gap kinds without a table of their own -> the table they sample. ``key`` (an Escape after a click): no
#: measurement of its own, the same-button repeat (the fastest hand gap); ``first``: an order's first input when no
#: between-actions gap applies (the pooled distinct-kinds table)
GAP_ALIASES: dict[str, str] = {"key": "send_repeat", "first": "distinct"}
#: an order's lead sub-step (its first gap inside the order), by action kind
LEAD_GAP: dict[str, str] = {"PlaceTower": "hud_field", "UpgradeTower": "hud_field", "SellTower": "hud_field",
                            "SetTargeting": "hud_field", "UseAbility": "hud_field", "WithdrawBank": "hud_field"}
#: the step kinds that post an input
INPUT_KINDS = frozenset({"move", "click", "down", "up", "key"})
#: [live-urgency] the urgency levels of an order (:class:`Urgency`)
URGENCY_LEVELS = ("routine", "urgent")
#: [live-urgency] a rush class's reaction table is used from this many measured rushes on (else the pooled ``all``)
REACTION_MIN_N = 20


@dataclass(frozen=True, slots=True)
class Urgency:
    """[live-urgency] The decision side's urgency tag of one order (module docstring). ``level``: "routine" | "urgent";
    ``why``: what marked it (``react``, ``fix:scan``, ``fix:event``, ``fix:threat``, ``kill``, ``line``, ``eco`` ...);
    ``t_trigger``: when its trigger appeared, on the executor's clock (None: no trigger, the pair gap applies);
    ``rush_class``: the rush family of the reaction table (``BWZ``, ``Blimp``, ``Ceramic``, ``Lead``, ``RBG``,
    ``Rainbow``, ``YP``; None: the pooled table)."""

    level: str = "routine"
    why: str = ""
    t_trigger: float | None = None
    rush_class: str | None = None
    #: [live-deadline] when the order must have gone out (the fix need's ``needed_by`` on the executor's clock;
    #: None: none given, the reaction sample is capped at the table's p75)
    t_deadline: float | None = None

    @property
    def urgent(self) -> bool:
        return self.level == "urgent"

    @classmethod
    def coerce(cls, tag: Any, now: float) -> "Urgency | None":
        """An :class:`Urgency` from a tag: an :class:`Urgency` as it is, or a mapping (the loop's tag:
        ``urgency``, ``why``, ``trigger_age_s`` = the trigger's age at ``now`` in s, or ``t_trigger``, ``rush_class``).
        None for None; an unknown level is routine."""
        if tag is None or isinstance(tag, Urgency):
            return tag
        if not isinstance(tag, Mapping):
            return None
        level = str(tag.get("urgency") or tag.get("level") or "routine")
        if level not in URGENCY_LEVELS:
            level = "routine"
        t = tag.get("t_trigger")
        age = tag.get("trigger_age_s")
        if t is None and age is not None:
            t = float(now) - max(0.0, float(age))
        rc = tag.get("rush_class")
        d = tag.get("t_deadline")
        din = tag.get("deadline_in_s")  # [live-deadline] s from now (negative: already past)
        if d is None and din is not None:
            d = float(now) + float(din)
        return cls(level, str(tag.get("why") or ""), None if t is None else float(t), None if not rc else str(rc),
                   None if d is None else float(d))


def session_rng() -> random.Random:
    """A fresh RNG for one session, seeded from the wall clock and the process id (never a fixed seed: two sessions
    never draw the same gaps or offsets)."""
    return random.Random(time.time_ns() ^ (os.getpid() << 20))


@dataclass(frozen=True)
class GapTable:
    """One measured gap distribution: ``q`` = its quantiles on :data:`GAP_GRID` (s). :meth:`sample` draws by inverse
    CDF (linear between the grid points) with u uniform on [0.05, 0.95]: every sample lies in the table's p5 .. p95."""

    kind: str
    q: tuple[float, ...]
    n: int = 0
    source: str = ""

    def quantile(self, u: float) -> float:
        return float(np.interp(float(u), GAP_GRID, self.q))

    def cdf(self, x: float) -> float:
        return float(np.interp(float(x), self.q, GAP_GRID))

    def sample(self, rng: random.Random, hi: float | None = None) -> float:
        """A gap; ``hi``: drawn from the part of the table at or under ``hi`` (``hi`` itself when it is under p5).
        The measured gaps are whole ticks (message arrival ticks), so the grid has flat runs: each draw is spread over
        its tick (+- half a tick, :data:`TICK_S`), kept inside p5 .. p95 (and ``hi``)."""
        top = GAP_GRID[-1]
        if hi is not None:
            if hi <= self.q[0]:
                return float(hi)
            top = min(top, self.cdf(hi))
        x = self.quantile(rng.uniform(GAP_GRID[0], max(GAP_GRID[0], top))) + (rng.random() - 0.5) * TICK_S
        return min(max(x, self.q[0]), self.q[-1] if hi is None else min(self.q[-1], float(hi)))


_TABLES_CACHE: dict[str, dict[str, Any]] = {}


def load_executor_tables(path: str | Path | None = None) -> dict[str, Any]:
    """The ``executor`` key of the timing tables file (cached per path)."""
    p = str(Path(path) if path is not None else HUMAN_TIMING_FILE)
    if p not in _TABLES_CACHE:
        data = json.loads(Path(p).read_text(encoding="utf-8"))
        ex = data.get("executor")
        if not ex:
            raise ValueError(f"{p}: no 'executor' tables (regenerate with tools/timing_tables.py)")
        _TABLES_CACHE[p] = ex
    return _TABLES_CACHE[p]


_REACTION_CACHE: dict[str, dict[str, Any]] = {}


def load_reaction_tables(path: str | Path | None = None) -> dict[str, Any]:
    """[live-urgency] The ``reaction.first_input`` key of the timing tables file (``{all, classes{family}}``: s from a
    rush's first spawn to the defender's first non-send input, quantiles on :data:`GAP_GRID`; cached per path)."""
    p = str(Path(path) if path is not None else HUMAN_TIMING_FILE)
    if p not in _REACTION_CACHE:
        data = json.loads(Path(p).read_text(encoding="utf-8"))
        r = (data.get("reaction") or {}).get("first_input")
        if not r or not (r.get("all") or {}).get("q"):
            raise ValueError(f"{p}: no 'reaction.first_input' tables (regenerate with tools/timing_tables.py)")
        _REACTION_CACHE[p] = r
    return _REACTION_CACHE[p]


class HumanGaps:
    """The pro gap tables of one session (module docstring) and its RNG (:func:`session_rng` unless given).

    ``sample(kind)`` -> s; ``between(prev, action)`` -> the table kind of the commit-to-commit gap from order ``prev``
    to order ``action``; ``jitter`` -> the measured placement scatter (``place_jitter``: sigma per size class)."""

    def __init__(self, tables: Mapping[str, Any], *, rng: random.Random | None = None,
                 floor_s: float = INPUT_FLOOR_S, source: str = "", reaction: Mapping[str, Any] | None = None) -> None:
        self.rng = rng if rng is not None else session_rng()
        self.floor_s = float(floor_s)
        self.source = source
        self.tables: dict[str, GapTable] = {}
        self.jitter: dict[str, Any] = {}
        #: [live-urgency] the reaction tables (``reaction.first_input``: ``all`` and per rush class), read from the
        #: default file on first use when not given
        self._reaction_src: Mapping[str, Any] | None = reaction
        self._reaction: dict[str, GapTable] | None = None
        for k, v in tables.items():
            if k == "place_jitter":
                self.jitter = dict(v)
            elif isinstance(v, Mapping) and v.get("q"):
                self.tables[k] = GapTable(k, tuple(float(x) for x in v["q"]), int(v.get("n", 0)),
                                          str(v.get("source", "")))
        if "distinct" not in self.tables:
            raise ValueError("HumanGaps: no 'distinct' table (the pooled fallback)")

    @classmethod
    def load(cls, path: str | Path | None = None, *, rng: random.Random | None = None) -> "HumanGaps":
        return cls(load_executor_tables(path), rng=rng, source=str(path or HUMAN_TIMING_FILE),
                   reaction=load_reaction_tables(path))

    def _reaction_tables(self) -> dict[str, GapTable]:
        if self._reaction is None:
            src = self._reaction_src if self._reaction_src is not None else load_reaction_tables()
            out: dict[str, GapTable] = {}
            rows = [("all", src.get("all") or {})] + sorted((src.get("classes") or {}).items())
            for k, v in rows:
                if isinstance(v, Mapping) and v.get("q") and (k == "all" or int(v.get("n", 0)) >= REACTION_MIN_N):
                    out[k] = GapTable(f"reaction:{k}", tuple(float(x) for x in v["q"]), int(v.get("n", 0)),
                                      "reaction.first_input")
            if "all" not in out:
                raise ValueError("HumanGaps: no pooled reaction table (reaction.first_input.all)")
            self._reaction = out
        return self._reaction

    def reaction_table(self, rush_class: str | None = None) -> GapTable:
        """[live-urgency] The reaction table of ``rush_class`` (measured on at least :data:`REACTION_MIN_N` rushes),
        else the pooled one."""
        t = self._reaction_tables()
        return t.get(str(rush_class), t["all"]) if rush_class else t["all"]

    def reaction(self, rush_class: str | None = None) -> tuple[GapTable, float]:
        """[live-urgency] An urgent order's reaction time: (its table, a sample in the table's p5 .. p95, s)."""
        t = self.reaction_table(rush_class)
        return t, max(0.0, t.sample(self.rng))

    def table(self, kind: str) -> GapTable:
        k = GAP_ALIASES.get(kind, kind)
        t = self.tables.get(k)
        if t is None and k.startswith("pair:"):
            t = self.tables["distinct"]
        if t is None:
            raise KeyError(f"no gap table {kind!r}")
        return t

    def cycle_plan(self, actions: Any, *, sold_xy: tuple[float, float] | None = None, min_shift: float = 12.0,
                   max_shift: float = 40.0, valid: Any = None, tries: int = 12) -> tuple[list[Any], list[float]]:
        """[scan.cycle] (owner 2026-11-05: "slight position changes and timing randomness on each sell / rebuy") The
        live inputs of a sell -> rebuy -> tiers -> ability cycle: the rebuy's spot redrawn at ``min_shift`` ..
        ``max_shift`` units from ``sold_xy`` (random angle / radius, ``valid(x, y)`` the client's can_place; the
        planned spot when no draw is valid) and the gap before each input sampled from the pro tables
        (:meth:`between`), never fixed. Returns (actions, gaps_s)."""
        import math

        from bloonsim.match.actions import PlaceTower

        out: list[Any] = []
        for a in actions:
            if isinstance(a, PlaceTower) and sold_xy is not None:
                for _k in range(max(1, int(tries))):
                    r = self.rng.uniform(float(min_shift), float(max_shift))
                    ang = self.rng.uniform(0.0, 2.0 * math.pi)
                    x, y = float(sold_xy[0]) + r * math.cos(ang), float(sold_xy[1]) + r * math.sin(ang)
                    if valid is None or valid(x, y):
                        a = PlaceTower(a.tower, x, y)
                        break
            out.append(a)
        gaps = [self.sample(self.between(p, a)) for p, a in zip([None] + out[:-1], out)]
        return out, gaps

    def sample(self, kind: str, *, hi: float | None = None) -> float:
        if kind == "hover":  # the move -> click of a placement: the client needs the cursor there for one frame
            return self.floor_s
        return max(self.floor_s, self.table(kind).sample(self.rng, hi))

    @staticmethod
    def between(prev: Any, action: Any) -> str:
        """The table kind of the gap from order ``prev``'s commit to order ``action``'s (``pair:A->B`` falls back to
        ``distinct`` in :meth:`table`)."""
        a, b = type(prev).__name__, type(action).__name__
        if a == b == "SendBloons":
            same = (prev.bloonset, bool(prev.camo), bool(prev.regrow)) == \
                   (action.bloonset, bool(action.camo), bool(action.regrow))
            return "send_repeat" if same else "send_switch"
        if a == b == "UpgradeTower":
            if int(prev.tower_id) != int(action.tower_id):
                return "other_tower"
            return "upgrade_repeat" if int(prev.path) == int(action.path) else "button_to_button"
        if a == b == "PlaceTower":
            return "placement"
        if a == b == "SetTargeting" and int(prev.tower_id) == int(action.tower_id):
            return "target_repeat"
        if a == b:
            return "distinct"
        return f"pair:{a}->{b}"

    def lead(self, action: Any) -> str | None:
        """The order's lead sub-step gap kind (:data:`LEAD_GAP`; a power with a field point or a target tower:
        ``hud_field``)."""
        k = type(action).__name__
        if k == "ActivatePower":
            placed = getattr(action, "x", None) is not None or getattr(action, "target_tower_id", None) is not None
            return "hud_field" if placed else None
        return LEAD_GAP.get(k)

    def place_sigma(self, big: bool) -> float | None:
        row = self.jitter.get("big" if big else "small") or {}
        s = row.get("sigma")
        return None if s is None else float(s)

    def place_bound(self, big: bool) -> float | None:
        """The jitter's radial bound: the measured scatter's p95 (a sample beyond it is drawn again)."""
        row = self.jitter.get("big" if big else "small") or {}
        s = row.get("radial_p95")
        return None if s is None else float(s)


class InputPacer:
    """Spaces the inputs of an executor's orders (module docstring). One per executor; used on its worker thread.

    ``begin(prev, action, ...)`` at an order's start; ``before(kind)`` right before each input (the first input of an
    order waits the between-actions gap, every later one the gap of ``kind`` after the previous input); ``after()``
    right after it. ``log``: the current order's gaps. ``human`` None: the ``Timing`` constants (legacy)."""

    def __init__(self, human: Callable[[], Any], timing: Callable[[], Timing], clock: Callable[[], float],
                 sleep: Callable[[float], None]) -> None:
        self._human = human
        self._timing = timing
        self.clock = clock
        self.sleep = sleep
        self.last: float | None = None
        self.prev: Any = None
        self._cur: Any = None
        self.not_before: float | None = None
        self._first = False
        self._settled = False
        self.preset: dict[str, float] = {}
        self.log: list[dict[str, Any]] = []
        #: [live-caps-pro] the paced timeline: ``vlast`` = when the previous input was due (its planned gaps from the
        #: order's ready time on, no delay: slow posts, panel / frame / conflict waits); ``due`` = when the current
        #: order's first input is due on it (``lateness``: how far behind its paced time the order is)
        self.vlast: float | None = None
        self.due: float | None = None
        self._vnext: float | None = None
        #: a decision-paced order's inner gaps, pre-sampled in step order (:meth:`fit`)
        self._inner: list[float] = []
        #: [live-priority] the last settle ended early on its interrupt (no input posted)
        self.interrupted = False

    @property
    def human(self) -> Any:
        return self._human()

    def _legacy(self, kind: str | None) -> float:
        """The layout era's wait after an input of step kind ``kind`` (``Timing``; a timing object without the
        attribute: ``Timing``'s default)."""
        tm = self._timing()
        v = {"key": "after_key", "move": 0.04, "down": 0.05}.get(kind or "", "after_click")
        return float(getattr(tm, v, getattr(Timing(), v))) if isinstance(v, str) else float(v)

    def begin(self, action: Any, *, gap_s: float | None = None, t_ready: float | None = None,
              urgency: Urgency | None = None) -> None:
        """A new order: its between-actions gap (commit to commit, less its pre-sampled lead sub-step) is set for its
        first input; ``gap_s``: the decision's gap (replaces the sampled total). The whole sampled total is kept (a
        long pair gap is pacing, never cut to an age budget: the stale rule measures from :attr:`due`).
        ``t_ready``: when the order was handed over (its submit): it is never due before that. ``urgency``
        ([live-urgency]): an urgent order with a trigger (and no decision gap) goes on the reaction rule instead
        (:meth:`_begin_urgent`)."""
        self.log = []
        self.preset = {}
        self._inner = []
        self._first = True
        self._settled = False
        self.not_before = None
        self._vnext = None
        h = self.human
        prev, self._cur = self.prev, action
        ready = self.clock() if t_ready is None else float(t_ready)
        u = urgency if urgency is not None and urgency.urgent and urgency.t_trigger is not None else None
        if u is not None and gap_s is None and h is not None:
            self._begin_urgent(action, prev, u, ready)
            return
        tag = {} if urgency is None else {"urgency": urgency.level, "why": urgency.why}
        if isinstance(action, CollectAt):  # [live-collect-now] immediate: one floor after the previous input, no pair gap
            fl = float(getattr(h, "floor_s", 0.0) or 0.0) if h is not None else 0.0
            self.not_before = None if self.last is None else self.last + fl
            self.due = ready
            self.log.append({"gap": "between", "rule": "collect", "kind": "collect", "first_s": round(fl, 4), **tag})
            return
        if self.last is None or prev is None:
            self.due = ready
            self.log.append({"gap": "between", "rule": "decision" if gap_s is not None else "routine", "kind": None,
                             "note": "no input before this order", **tag})
            return
        if h is None:
            first = float(getattr(self._timing(), "between_actions", Timing().between_actions))
            self.not_before = self.last + first
            self._set_due(ready, first)
            self.log.append({"gap": "between", "rule": "legacy", "kind": "legacy", "total_s": round(first, 4),
                             "first_s": round(first, 4), **tag})
            return
        kind = h.between(prev, action)
        src = "decision" if gap_s is not None else "sampled"
        total = max(h.floor_s, float(gap_s)) if gap_s is not None else h.sample(kind)
        cell = None
        if gap_s is None and is_purchase(action) and isinstance(prev, (SendBloons, CollectAt)):
            # [e10_match13 fix 5] a purchase after a send-chain cell (or a collect between cells) goes after the
            # CURRENT cell only: its gap is one send gap, not the pair table's send -> placement time (farm #1
            # t3603 waited 4.26 s of a 6.41 s `pair:SendBloons->PlaceTower` sample, farm #3 t11171 3.10 s of
            # `pair:CollectAt->PlaceTower`)
            cell = h.sample("send_switch")
            if cell < total:
                total = max(h.floor_s, cell)
            else:
                cell = None
        lead = h.lead(action)
        g_lead = h.sample(lead) if lead else 0.0
        if lead:
            self.preset[lead] = g_lead
        first = max(h.floor_s, total - g_lead)
        self.not_before = self.last + first
        self._set_due(ready, first)
        row = {"gap": "between", "rule": "decision" if gap_s is not None else "routine", "kind": kind,
               "table": h.table(kind).kind, "total_s": round(total, 4), "first_s": round(first, 4), "src": src, **tag}
        if lead:
            row.update(lead=lead, lead_s=round(g_lead, 4))
        if cell is not None:
            row.update(capped="send cell", cell_s=round(cell, 4))
        self.log.append(row)

    def _begin_urgent(self, action: Any, prev: Any, u: Urgency, ready: float) -> None:
        """[live-urgency] An urgent order's first input (module docstring): due at ``trigger + sample(reaction table)``
        (the pros' first-spawn -> first-input time), never before one floor after the previous input; no pair gap,
        no pre-sampled lead (its sub-steps sample their own gaps). A trigger older than the sample: at once."""
        h = self.human
        table, r = h.reaction(u.rush_class)
        now = self.clock()
        age = now - float(u.t_trigger)
        # [live-deadline] a survival order's reaction sample is capped: by its deadline less the enactor's own input
        # latency (the decision gave one), else by the table's p75 (e10_match10b: 17-18 s samples on fix:threat)
        sample, capped = r, None
        if u.t_deadline is not None:
            cap = max(0.0, float(u.t_deadline) - self.URGENT_INPUT_LATENCY_S - float(u.t_trigger))
            if r > cap:
                r, capped = cap, f"deadline {float(u.t_deadline) - now:.2f} s"
        else:
            cap = float(table.quantile(0.75))
            if r > cap:
                r, capped = cap, "p75"
        target = float(u.t_trigger) + r
        floor_t = -math.inf if self.last is None else self.last + h.floor_s
        nb = max(target, floor_t)
        self.not_before = nb
        v = self.vlast if self.vlast is not None else self.last
        self.due = max(ready, target, -math.inf if v is None else v + h.floor_s)
        row: dict[str, Any] = {"gap": "between", "rule": "urgent", "urgency": u.level, "why": u.why,
                               "kind": h.between(prev, action) if prev is not None else None, "table": table.kind,
                               "rush_class": u.rush_class, "reaction_s": round(r, 4), "trigger_age_s": round(age, 4),
                               "lead_s": round(max(0.0, r - age), 4), "late": bool(age >= r)}
        if capped is not None:
            row.update(capped=capped, sample_s=round(sample, 4), cap_s=round(r, 4))
        if self.last is not None:
            row["first_s"] = round(nb - self.last, 4)
        self.log.append(row)

    def _set_due(self, ready: float, first: float) -> None:
        v = self.vlast if self.vlast is not None else self.last
        self.due = ready if v is None else max(ready, v + first)

    def lateness(self, now: float | None = None) -> float:
        """How far (s) the current order is behind its paced time (:attr:`due`); 0 while its gap is still pending."""
        if self.due is None:
            return 0.0
        return max(0.0, (self.clock() if now is None else now) - self.due)

    def drop_lead(self, note: str = "") -> float:
        """The order's lead sub-step is not posted (a tower panel already open: no select click): its pre-sampled gap
        goes back into the first input's gap, so the first input (the panel button) waits the whole between-actions
        total. Returns the s moved."""
        h = self.human
        lead = h.lead(self._cur) if h is not None else None
        if not self._first or lead is None or lead not in self.preset:
            return 0.0
        g = self.preset.pop(lead)
        row = next((r for r in reversed(self.log) if r.get("gap") == "between"), None)
        shift = 0.0
        if self.not_before is not None and self.last is not None and row is not None and "total_s" in row:
            first = max(h.floor_s, float(row["total_s"]))  # the first input is the commit: the whole total
            shift = (self.last + first) - self.not_before
            self.not_before += shift
            if self.due is not None:
                self.due += shift
            row["first_s"] = round(first, 4)
        self.log.append({"gap": "lead_dropped", "lead": lead, "s": round(g, 4), "shift_s": round(shift, 4),
                         "note": note})
        return shift

    def fit(self, steps: Sequence[Any]) -> None:
        """A decision-paced order (``begin(gap_s=...)``): its commit (last input) lands ``gap_s`` after the previous
        order's: every inner gap of its input ``steps`` (a :class:`Step` list) is pre-sampled now and taken off the
        first input's gap. Steps the order paces itself (UI gestures) are left as they are."""
        h = self.human
        if h is None or not self._first or self.not_before is None or self.last is None:
            return
        ins = [s for s in steps if getattr(s, "kind", None) in INPUT_KINDS]
        if len(ins) < 2 or any(getattr(s, "kind", None) not in INPUT_KINDS | {"verify", "wait"} for s in steps):
            return
        row = next((r for r in reversed(self.log) if r.get("gap") == "between"), None)
        total = float(row["total_s"]) if row is not None and "total_s" in row else self.not_before - self.last
        # every inner gap drawn from its table's part under an equal share of the total (the first input keeps at
        # least one tick): the commit never lands after the decision's gap
        share = max(h.floor_s, (total - h.floor_s) / float(len(ins) - 1))
        self.preset = {}
        inner = [h.sample(s.gap or "first", hi=share) for s in ins[1:]]
        first = max(h.floor_s, total - sum(inner))
        self._inner = inner
        shift = (self.last + first) - self.not_before
        self.not_before = self.last + first
        if self.due is not None:
            self.due += shift
        if row is not None:
            row.update(first_s=round(first, 4), inner_s=[round(g, 4) for g in inner], fitted=True)

    def take(self, kind: str) -> float:
        """The gap of ``kind``: a decision-paced order's next pre-sampled inner gap (:meth:`fit`), else the order's
        pre-sampled lead when it is that kind (once), else a fresh sample."""
        if self._inner:
            return self._inner.pop(0)
        if kind in self.preset:
            return self.preset.pop(kind)
        h = self.human
        return h.sample(kind) if h is not None else 0.0  # legacy: the wait came after the previous input

    #: [live-priority] s between the interrupt checks of an interruptible settle
    INTERRUPT_STEP_S = 0.05
    #: [live-deadline] the enactor's own latency from an order's first input to its commit (s), taken off a deadline
    URGENT_INPUT_LATENCY_S = 0.7

    def settle(self, note: str = "", interrupt: Callable[[], bool] | None = None) -> float:
        """Wait the order's between-actions gap now, before the screen is read for its first input (a gesture that
        locates its widget at click time); that input then goes without a further wait. Returns the s waited.
        ``interrupt`` ([live-priority]): checked every :attr:`INTERRUPT_STEP_S` of the wait; True ends the wait with
        no input posted (:attr:`interrupted` set, a ``yielded`` row; the order is put back by the executor)."""
        self.interrupted = False
        if not self._first or self.not_before is None:
            return 0.0
        target = self.not_before
        wait = max(0.0, target - self.clock())
        if wait > 0.0 and interrupt is not None:
            t0 = self.clock()
            while True:
                if interrupt():
                    self.interrupted = True
                    self.log.append({"gap": "yielded", "step": note or "settle",
                                     "waited_s": round(self.clock() - t0, 4),
                                     "note": "an order ahead of it queued (urgent / purchase)"})
                    return self.clock() - t0
                rest = target - self.clock()
                if rest <= 0.0:
                    break
                before = self.clock()
                self.sleep(min(rest, self.INTERRUPT_STEP_S))
                if self.clock() <= before:  # a clock the sleep does not advance (replay): the wait ends here
                    break
        elif wait > 0.0:
            self.sleep(wait)
        self.not_before = None
        self.log.append({"gap": "first", "step": note or "settle", "planned_s": round(target - (self.last or target), 4),
                         "waited_s": round(wait, 4)})
        self._settled = True
        self._vnext = self.due
        return wait

    def before(self, kind: str | None = None, note: str = "") -> float:
        """Wait before an input (returns the s waited)."""
        now = self.clock()
        if self._first and self._settled:  # the gap was waited before the screen read (settle)
            self._first = self._settled = False
            self._vnext = self.due
            return 0.0
        if self._first:
            self._first = False
            target = self.not_before
            self.not_before = None
            planned = None if target is None or self.last is None else target - self.last
            row: dict[str, Any] = {"gap": "first", "step": note}
            self._vnext = self.due
        elif self.last is not None:
            planned = self.take(kind or "first")
            target = self.last + planned
            row = {"gap": kind or "first", "step": note}
            v = self.vlast if self.vlast is not None else self.last
            self._vnext = v + planned
        else:
            return 0.0
        wait = 0.0 if target is None else max(0.0, target - now)
        if wait > 0.0:
            self.sleep(wait)
        if planned is not None:
            row["planned_s"] = round(planned, 4)
        row["waited_s"] = round(wait, 4)
        self.log.append(row)
        return wait

    def after(self, input_kind: str | None = None) -> None:
        """An input (step kind ``input_kind``) was posted: the next gap counts from now; the order is the ``prev``
        of the next one (an order that posted nothing, dropped or refused, is not). Without tables (legacy) the
        layout era's wait after the input is slept here, as its plans' wait steps did."""
        self.last = self.clock()
        self.prev = self._cur
        # the paced timeline never runs ahead of the real one (an input posted before its paced time: a gesture
        # without a recorded gap)
        self.vlast = self.last if self._vnext is None else min(self.last, self._vnext)
        self._vnext = None
        if input_kind is not None and self.human is None:
            w = self._legacy(input_kind)
            if w > 0.0:
                self.sleep(w)

    def note(self, **kw: Any) -> None:
        self.log.append(kw)

    def take_log(self) -> list[dict[str, Any]]:
        out, self.log = self.log, []
        return out


class InputBackend(Protocol):
    def move(self, x: float, y: float) -> None: ...
    def click(self, x: float, y: float, button: str = "left") -> None: ...
    def down(self, x: float, y: float) -> None: ...
    def up(self, x: float, y: float) -> None: ...
    def key(self, name: str) -> None: ...
    def sleep(self, seconds: float) -> None: ...


@dataclass
class DryRunBackend:
    """Logs what would be sent; never touches the system."""

    log: list[str] = field(default_factory=list)
    echo: bool = False

    def _w(self, s: str) -> None:
        self.log.append(s)
        if self.echo:
            print(s)

    def move(self, x: float, y: float) -> None:
        self._w(f"move {x:.1f} {y:.1f}")

    def click(self, x: float, y: float, button: str = "left") -> None:
        self._w(f"click {button} {x:.1f} {y:.1f}")

    def down(self, x: float, y: float) -> None:
        self._w(f"down {x:.1f} {y:.1f}")

    def up(self, x: float, y: float) -> None:
        self._w(f"up {x:.1f} {y:.1f}")

    def key(self, name: str) -> None:
        self._w(f"key {name}")

    def sleep(self, seconds: float) -> None:
        self._w(f"sleep {seconds:.3f}")


class PlanError(ValueError):
    pass


HOTKEYS = {"shop": ("1", "2", "3", "4"), "power": ("5", "6", "7"), "up:0": ",", "up:1": ".", "sell": "backspace",
           "target": "tab"}


@dataclass
class ActionPlanner:
    calib: Calibration
    gd: Any
    loadout: Sequence[str]
    powers: Sequence[str]
    timing: Timing = field(default_factory=Timing)
    #: the pro gap tables (:class:`HumanGaps`); None: the ``timing`` constants (offline / turn-based use)
    human: Any = None
    #: the executor's :class:`InputPacer` (set by the executor): the UI planner's gestures pace their inputs on it
    pacer: Any = field(default=None, repr=False, compare=False)

    @property
    def opt(self) -> dict:
        return dict(self.calib.layout.options)

    # ---- coordinates ----
    def field_pt(self, x: float, y: float, side: str | None = None) -> Point:
        return self.calib.geometry.side_to_screen(side or self.calib.my_map_side, x, y)

    def button_pt(self, key: str) -> Point:
        from bloonsim.screen.layout import is_pending

        if is_pending(self.calib.layout, key):
            raise PlanError(f"layout {self.calib.layout.name!r}: button {key!r} is pending (not measured yet)")
        c = self.calib.resolved.button_centre(key)
        if c is None:
            raise PlanError(f"layout {self.calib.layout.name!r} has no button {key!r}")
        return self.calib.geometry.canon_to_screen(*c)

    def _press(self, key: str, hotkey: str | None, note: str, gap: str | None = None) -> list[Step]:
        """One button press (its hotkey when the layout uses them); ``gap``: the gap kind before it."""
        if self.opt.get("use_hotkeys") and hotkey:
            return [Step("key", key=hotkey, note=note, gap=gap)]
        return [Step("click", self.button_pt(key), note=note, gap=gap)]

    def _deselect(self) -> list[Step]:
        mode = self.opt.get("deselect", "escape")
        if mode == "escape":
            return [Step("key", key="escape", note="deselect", gap="key")]
        if mode == "click_empty":
            pt = self.opt.get("empty_point")
            if pt:
                return [Step("click", self.calib.geometry.canon_to_screen(*self.calib.resolved.to_canon(
                    (pt[0], pt[1], 0, 0))[:2]), note="deselect", gap="hud_field")]
        return []

    def place_selects(self) -> bool:
        """Whether a placed tower stays selected (layout option ``place_selects``; a ``tablet`` calibration saved
        before the option existed counts as True: arena match 2, ``layout.tablet_layout``)."""
        return bool(self.opt.get("place_selects", self.calib.layout.name == "tablet"))

    def _tower(self, est: Any, tower_id: int) -> Any:
        for tv in est.observation.my_board.towers or ():
            if tv.id == tower_id:
                return tv
        raise PlanError(f"no own tower {tower_id}")

    def _select(self, est: Any, tower_id: int) -> list[Step]:
        tv = self._tower(est, tower_id)
        steps = [Step("click", self.field_pt(tv.x, tv.y), note=f"select tower {tower_id}", gap="hud_field")]
        if self.calib.layout.upgrade_closed_probe[0]:
            steps.append(Step("verify", note="upgrade panel open", timeout=self.timing.verify_timeout,
                              check=lambda e: e.hud is not None and e.hud.upgrade is not None and e.hud.upgrade.open))
        return steps

    def locked_toggles(self, obs: Any) -> dict[str, str]:
        """The send menu's camo / regrow toggles still locked on ``obs`` (key -> why): the observer's round below
        ``Rules.CamoUnlockRound`` / ``RegenUnlockRound`` (12 / 8: the toggles' badges on the arena panel; raw, no
        ``BloonUnlockRoundOffset``, as ``match.sends.modifier_unlock_rounds``), or regrow disabled by the rules.
        Empty when the rules or the round are unknown."""
        rules = getattr(self.gd, "rules", None)
        rnd = getattr(obs, "round", None)
        if rules is None or rnd is None:
            return {}
        out: dict[str, str] = {}
        for key, attr in (("camo", "camo_unlock_round"), ("regrow", "regen_unlock_round")):
            need = int(getattr(rules, attr, 0) or 0)
            if int(rnd) < need:
                out[key] = f"locked until round {need} (round {int(rnd)})"
        if getattr(rules, "disable_regen_bloons", False):
            out["regrow"] = "regrow sends disabled by the rules"
        return out

    # ---- plans ----
    def plan(self, action: Any, est: Any) -> list[Step]:
        obs = est.observation
        cash0 = obs.me.cash or 0.0
        if isinstance(action, PlaceTower):
            if action.tower not in self.loadout:
                raise PlanError(f"{action.tower} not in loadout")
            i = list(self.loadout).index(action.tower)
            cost = float(self.gd.towers[action.tower].base_cost) * float(self.gd.rules.price_modifier)
            field_pt = self.field_pt(action.x, action.y)
            if self.opt.get("place_mode") == "drag" and not self.opt.get("use_hotkeys"):
                src = self.button_pt(f"shop:{i}")
                steps = [Step("down", src, note=f"pick {action.tower}"),
                         Step("move", field_pt, gap="hud_field"), Step("up", field_pt, note="drop", gap="hover")]
            else:
                steps = self._press(f"shop:{i}", HOTKEYS["shop"][i] if i < 4 else None, f"shop {action.tower}")
                steps += [Step("move", field_pt, gap="hud_field"),
                          Step("click", field_pt, note=f"place at {action.x:.1f},{action.y:.1f}", gap="hover")]
            if self.place_selects():  # the placed tower's panel would cover the send panel / shop (layout option)
                steps += self._deselect()
            steps.append(Step("verify", note=f"cash -{cost:.0f}", timeout=self.timing.verify_timeout,
                              check=lambda e, c0=cash0, c=cost: e.observation.me.cash is not None
                              and e.observation.me.cash <= c0 - 0.95 * c + 1e-6 + _income_slack(e)))
            return steps
        if isinstance(action, UpgradeTower):
            tv = self._tower(est, action.tower_id)
            td = self.gd.towers[tv.type_name]
            tier = (tv.p1, tv.p2)[action.path]
            if tier >= len(td.upgrade_prices[action.path]):
                raise PlanError("path maxed")
            cost = float(td.upgrade_prices[action.path][tier]) * float(self.gd.rules.price_modifier)
            want = (tv.p1 + (action.path == 0), tv.p2 + (action.path == 1))
            steps = self._select(est, action.tower_id)
            steps += self._press(f"up:{action.path}", HOTKEYS[f"up:{action.path}"], f"upgrade path {action.path + 1}",
                                 gap="hud_field")
            steps.append(Step("verify", note=f"tiers {want}", timeout=self.timing.verify_timeout,
                              check=lambda e, w=want, c0=cash0, c=cost: _tiers_are(e, w) or (
                                  e.observation.me.cash is not None
                                  and e.observation.me.cash <= c0 - 0.95 * c + _income_slack(e))))
            return steps + self._deselect()
        if isinstance(action, SellTower):
            steps = self._select(est, action.tower_id)
            steps += self._press("sell", HOTKEYS["sell"], "sell", gap="hud_field")
            sv = self._tower(est, action.tower_id).sell_value or 0
            steps.append(Step("verify", note=f"cash +{sv}", timeout=self.timing.verify_timeout,
                              check=lambda e, c0=cash0, s=sv: e.observation.me.cash is not None
                              and e.observation.me.cash >= c0 + 0.9 * s))
            return steps
        if isinstance(action, SetTargeting):
            tv = self._tower(est, action.tower_id)
            modes = self._cycle(tv.type_name)
            if action.mode not in modes:
                raise PlanError(f"{action.mode} not in {modes}")
            cur = tv.targeting if tv.targeting in modes else modes[0]
            n = (modes.index(action.mode) - modes.index(cur)) % len(modes)
            steps = self._select(est, action.tower_id)
            for k in range(n):
                steps += self._press("target", HOTKEYS["target"], "cycle targeting",
                                     gap="hud_field" if k == 0 else "target_repeat")
            if self.calib.layout.texts.get("targeting") is not None and n:
                steps.append(Step("verify", note=f"targeting {action.mode}", timeout=self.timing.verify_timeout,
                                  check=lambda e, m=action.mode: e.hud is not None and e.hud.upgrade is not None
                                  and e.hud.upgrade.targeting == m))
            return steps + self._deselect()
        if isinstance(action, SendBloons):
            steps: list[Step] = []
            if not self.opt.get("send_panel_always_open"):
                steps += [Step("click", self.button_pt("send_panel"), note="open send menu", gap="send_switch")]
            toggles = est.hud.toggles if est.hud is not None else {}
            locked = self.locked_toggles(obs)
            for key, want in (("camo", action.camo), ("regrow", action.regrow)):
                have = toggles.get(key)
                if key in locked:
                    # a locked toggle ignores the click, and the gate would flip the tracker for it: never clicked;
                    # a send that wants it on cannot be bought (the engine's MODIFIER_LOCKED)
                    if want:
                        raise PlanError(f"{action.bloonset} with {key}: the {key} toggle is {locked[key]}")
                    steps.append(Step("wait", seconds=0.0, note=f"{key} toggle not clicked: {locked[key]}"))
                    continue
                if have is None and not want:
                    continue
                if have is None or have != want:
                    steps += [Step("click", self.button_pt(f"toggle:{key}"), note=f"{key} {'on' if want else 'off'}",
                                   gap="send_switch")]
            opt = next((o for o in obs.send_menu if o.bloonset == action.bloonset), None)
            cost = float(opt.cost) if opt is not None else 0.0
            if opt is not None and action.camo and opt.camo_cost:
                cost = float(opt.camo_cost)
            if opt is not None and action.regrow and opt.regrow_cost:
                cost = float(opt.regrow_cost) if not action.camo else cost * float(opt.regrow_cost) / max(opt.cost, 1)
            # a paged send menu (layout option ``send_pages``: bloonset -> right-chevron clicks from page 0): page
            # there, click the cell, page back before the verification (a failed check still leaves page 0)
            page = int((self.opt.get("send_pages") or {}).get(action.bloonset, 0))
            for k in range(page):
                steps += [Step("click", self.button_pt("send_page_right"), note="send menu next page",
                               gap="send_switch" if k == 0 else "send_repeat")]
            steps += [Step("click", self.button_pt(f"send:{action.bloonset}"), note=f"send {action.bloonset}",
                           gap="send_switch")]
            for k in range(page):
                steps += [Step("click", self.button_pt("send_page_left"), note="send menu previous page",
                               gap="send_switch" if k == 0 else "send_repeat")]
            if cost > 0:
                steps.append(Step("verify", note=f"cash -{cost:.0f}", timeout=self.timing.verify_timeout,
                                  check=lambda e, c0=cash0, c=cost: e.observation.me.cash is not None
                                  and e.observation.me.cash <= c0 - 0.9 * c + _income_slack(e)))
            return steps
        if isinstance(action, ActivatePower):
            if action.power not in self.powers:
                raise PlanError(f"{action.power} not in powers")
            i = list(self.powers).index(action.power)
            pd = self.gd.powers[action.power]
            pr = next((p for p in (est.hud.powers if est.hud is not None else ()) if p.index == i), None)
            if pr is not None and pr.enabled is False:
                raise PlanError(f"{action.power} is not ready (button greyed)")
            steps = self._press(f"power:{i}", HOTKEYS["power"][i] if i < 3 else None, f"power {action.power}")
            if pd.placement_mode == "Tower":
                if action.x is None or action.y is None:
                    raise PlanError("power needs a position")
                steps += [Step("click", self.field_pt(action.x, action.y), note="place power", gap="hud_field")]
            elif pd.placement_mode == "TargetTower":
                if action.target_tower_id is None:
                    raise PlanError("power needs a target tower")
                tv = self._tower(est, action.target_tower_id)
                steps += [Step("click", self.field_pt(tv.x, tv.y), note="power target", gap="hud_field")]
            if pr is not None and pr.cooldown_frac is not None:  # the button shows the fresh cooldown
                steps.append(Step("verify", note="power on cooldown", timeout=self.timing.verify_timeout,
                                  check=lambda e, k=i: any(p.index == k and ((p.cooldown_frac or 0.0) > 0.5)
                                                           for p in (e.hud.powers if e.hud is not None else ()))))
            return steps
        if isinstance(action, CollectAt):
            pt = self.field_pt(action.x, action.y)
            return [Step("move", pt), Step("click", pt, note="collect", gap="hover")]
        if isinstance(action, UseAbility):
            return (self._select(est, action.tower_id) + self._press("ability", None, "ability", gap="hud_field")
                    + self._deselect())
        if isinstance(action, WithdrawBank):
            return (self._select(est, action.tower_id) + self._press("withdraw", None, "withdraw", gap="hud_field")
                    + self._deselect())
        if isinstance(action, (SetAimPoint, TowerCommand)):
            raise PlanError(f"{type(action).__name__}: the client's input for it is UNKNOWN (not planned)")
        raise PlanError(f"unsupported action {action!r}")

    def _cycle(self, type_name: str) -> tuple[str, ...]:
        from bloonsim.ui.catalog import DEFAULT_CYCLE_MODES

        modes = list(DEFAULT_CYCLE_MODES)
        for m in self.gd.towers[type_name].available_target_modes or ():
            if m not in modes:
                modes.append(m)
        return tuple(modes)


def _income_slack(e: Any) -> float:
    """A payout may land between the action and the re-read."""
    inc = e.observation.me.income
    return float(inc) if inc else 0.0


def _tiers_are(e: Any, want: tuple[int, int]) -> bool:
    u = e.hud.upgrade if e.hud is not None else None
    return bool(u is not None and u.open and u.tiers == want)


@dataclass(frozen=True, slots=True)
class ExecResult:
    action: Any
    ok: bool
    reason: str = ""
    steps: tuple[Step, ...] = ()
    attempts: int = 1
    tower_id: int | None = None


@dataclass
class Executor:
    backend: InputBackend
    planner: ActionPlanner
    read: Callable[[], Any] | None = None  # returns a fresh Estimate (after a capture); None: no verification
    estimator: Any = None  # StateEstimator to book successful actions into
    retries: int = 1
    clock: Callable[[], float] = time.monotonic
    dry_run: bool = False
    history: list[ExecResult] = field(default_factory=list)
    _last_t: float = -1e9
    #: the input pacer (:class:`InputPacer` on the planner's ``human`` tables; sleeps through the backend)
    pacer: InputPacer = field(init=False, repr=False)
    #: per action (``history`` order): the gaps its inputs waited
    gaps: list[list[dict[str, Any]]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.pacer = InputPacer(lambda: getattr(self.planner, "human", None),
                                lambda: getattr(self.planner, "timing", None) or Timing(),
                                lambda: self.clock(), lambda s: self.backend.sleep(s))
        if hasattr(self.planner, "pacer"):
            self.planner.pacer = self.pacer

    def execute(self, action: Any, est: Any, *, urgency: Any = None) -> ExecResult:
        """``urgency`` ([live-urgency]): the order's :class:`Urgency` (or the loop's tag mapping)."""
        self.pacer.begin(action, gap_s=getattr(action, "gap_s", None),
                         urgency=Urgency.coerce(urgency, self.clock()))
        try:
            steps = self.planner.plan(action, est)
        except PlanError as exc:
            res = ExecResult(action, False, f"plan: {exc}")
            self.history.append(res)
            self.gaps.append(self.pacer.take_log())
            return res
        attempt = 0
        reason = ""
        while attempt <= self.retries:
            attempt += 1
            ok, reason, cur = self._run(steps, est)
            if ok:
                tid = None
                if self.estimator is not None:
                    tid = self.estimator.note_action(action, self.clock())
                res = ExecResult(action, True, "", tuple(steps), attempt, tid)
                self.history.append(res)
                self.gaps.append(self.pacer.take_log())
                self._last_t = self.clock()
                return res
            if not reason.startswith("verify") or self.dry_run:
                break
            est = cur if cur is not None else est
            if attempt <= self.retries:  # a failed selection etc.: start over from a clean state
                for s in self.planner._deselect():
                    self._do(s)
        res = ExecResult(action, False, reason, tuple(steps), attempt)
        self.history.append(res)
        self.gaps.append(self.pacer.take_log())
        self._last_t = self.clock()
        return res

    def _do(self, s: Step) -> None:
        b = self.backend
        if s.kind == "wait":
            b.sleep(s.seconds)
            return
        if s.kind not in INPUT_KINDS:
            return
        self.pacer.before(s.gap, s.note)
        if s.kind == "move":
            b.move(*s.pt)
        elif s.kind == "click":
            b.click(*s.pt)
        elif s.kind == "down":
            b.down(*s.pt)
        elif s.kind == "up":
            b.up(*s.pt)
        elif s.kind == "key":
            b.key(s.key)
        self.pacer.after(s.kind)

    def _run(self, steps: Sequence[Step], est: Any) -> tuple[bool, str, Any]:
        cur = est
        for s in steps:
            if s.kind != "verify":
                self._do(s)
                continue
            if self.dry_run or self.read is None:
                continue
            deadline = self.clock() + s.timeout
            ok = False
            while True:
                cur = self.read()
                if cur is not None and s.check is not None and s.check(cur):
                    ok = True
                    break
                if self.clock() >= deadline:
                    break
                self.backend.sleep(self.planner.timing.verify_poll)
            if not ok:
                return False, f"verify failed: {s.note}", cur
        return True, "", cur


# ---------------------------------------------------------------------------------------------------------------
# asynchronous actuation
# ---------------------------------------------------------------------------------------------------------------
#: detached verification windows (s of capture time after the input before the verify step), by action kind;
#: "*": every other kind
DEFAULT_VERIFY_BOUNDS: dict[str, float] = {"SendBloons": 2.0, "PlaceTower": 3.0, "*": 2.0}
#: the reason prefix of an order dropped before planning (stale / superseded)
DROPPED_PREFIX = "dropped: "
#: [live-collect-now] a CollectAt's reach: the own pickups within 40 of its point (2 x the client's hover claim range
#: 20, ``engine.collectables.HOVER_CLAIM_RANGE``; ``live.actuate``'s hover plan uses the same reach)
COLLECT_REACH = 40.0
#: the reason prefix of an order finished by ``AsyncExecutor.close``
CLOSED_PREFIX = "executor closed"
#: [e10_match11] the purchases: never stale (only superseded / refused at click time), ahead of routine sends
PURCHASE_KINDS: tuple[type, ...] = (PlaceTower, UpgradeTower, ActivatePower, SetTargeting, SellTower)


def is_purchase(action: Any) -> bool:
    return isinstance(action, PURCHASE_KINDS)


def order_key(action: Any) -> tuple | None:
    """What a newer decision's order of the same kind supersedes (kind + target): a send's set and modifiers, a
    placement's tower type, an upgrade's tower and path, a power, a tower command's tower. None (never superseded):
    CollectAt and unknown actions."""
    kind = type(action).__name__
    if isinstance(action, SendBloons):
        return (kind, action.bloonset, bool(action.camo), bool(action.regrow))
    if isinstance(action, PlaceTower):
        return (kind, action.tower)
    if isinstance(action, UpgradeTower):
        return (kind, int(action.tower_id), int(action.path))
    if isinstance(action, ActivatePower):
        return (kind, action.power)
    if isinstance(action, UseAbility):
        return (kind, int(action.tower_id), action.slot)
    if isinstance(action, (SellTower, SetTargeting, SetAimPoint, WithdrawBank, TowerCommand)):
        return (kind, int(action.tower_id))
    return None


def conflict_key(action: Any) -> int | None:
    """The tower whose panel the order opens or whose state its plan reads (tier, targeting, sell value): two orders
    on one tower are serialised on the first one's verification. None: no tower."""
    if isinstance(action, (UpgradeTower, SellTower, SetTargeting, UseAbility, WithdrawBank, SetAimPoint, TowerCommand)):
        return int(action.tower_id)
    if isinstance(action, ActivatePower) and action.target_tower_id is not None:
        return int(action.target_tower_id)
    return None


@dataclass(eq=False)
class ActionTicket:
    action: Any
    seq: int
    t_submit: float
    t_start: float | None = None
    t_input: float | None = None  # the last input event before the (last) verification that passed
    t_last_input: float | None = None  # the most recent input event of this action
    t_effect_capture: float | None = None  # capture start of the frame that passed the (last) verification
    t_verified: float | None = None  # when that frame's Observation was ready
    result: ExecResult | None = None
    verify_frames: int = 0
    done: threading.Event = field(default_factory=threading.Event)
    #: the issuing decision (a number that grows with every decision) and its frame's source time (``max_age_s``)
    decision: int | None = None
    t_decision: float | None = None
    #: ``order_key(action)`` (None: never superseded)
    key: tuple | None = None
    #: when the worker released the queue (its input steps done) and when the result was known
    t_inputs_done: float | None = None
    t_done: float | None = None
    #: the decision's gap before this order (commit to commit, s; None: sampled from the tables)
    gap_s: float | None = None
    #: the gaps its inputs waited (``InputPacer.log``: kind, planned s, waited s, source); None until its inputs ran
    gaps: list[dict[str, Any]] | None = None
    #: [live-urgency] the decision side's urgency tag (None: untagged, routine)
    urgency: Urgency | None = None
    #: [live-collect-now] a CollectAt's soonest pickup expiry (s left) at submit (the collect lane's order)
    collect_expiry: float = math.inf
    #: [e10_match11] a purchase: the queued routine sends it went in ahead of at submit (a ``jumped`` gaps row)
    jumped: int = 0

    @property
    def ok(self) -> bool:
        return self.result is not None and self.result.ok

    @property
    def click_to_screen_s(self) -> float | None:
        if self.t_input is None or self.t_effect_capture is None:
            return None
        return self.t_effect_capture - self.t_input

    @property
    def click_to_verified_s(self) -> float | None:
        if self.t_input is None or self.t_verified is None:
            return None
        return self.t_verified - self.t_input

    def wait(self, timeout: float | None = None) -> bool:
        return self.done.wait(timeout)


@dataclass(eq=False)
class _PendingVerify:
    """A detached verification: ``step`` of ``ticket`` checked on frames captured in [``after``, ``deadline``]."""

    ticket: ActionTicket
    step: Step
    steps: tuple[Step, ...]
    after: float
    deadline: float
    conflict: int | None = None
    seen: int = -1


class AsyncExecutor:
    """Runs actions on a worker thread; verification by frames the estimator loop publishes (``observe``).

    ``observe`` takes a ``bloonsim.screen.live.StampedObservation`` (anything with ``seq``, ``estimate``,
    ``t_capture_start``, ``t_built`` on the executor's clock). ``sleep`` is real time (``time.sleep``) for a live
    or real-time simulated game. Nothing here blocks the caller: ``submit`` enqueues, ``observe`` swaps a reference
    and drains finished tickets. ``history`` grows by one ticket per action.

    ``async_verify`` / ``verify_bounds`` / ``max_age_s`` / ``supersede``: the detached verification, the stale and
    superseded drops (module docstring); off by default (the screen estimator's cash predicates could two orders
    verify on one payout), on for the memory feed (``live.actuate.ScreenActuator``)."""

    def __init__(self, backend: InputBackend, planner: ActionPlanner, *, retries: int = 1,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 verify: bool = True, max_queue: int = 64, start: bool = True, publish_slack: float = 1.0,
                 async_verify: bool = False, verify_bounds: dict[str, float] | None = None,
                 max_age_s: float | None = None, supersede: bool = True,
                 max_frame_age_s: float | None = DEFAULT_MAX_FRAME_AGE_S) -> None:
        self.backend = backend
        #: re-plan from the newest frame when the decision's frame is older than this as the order goes out
        self.max_frame_age_s = max_frame_age_s
        #: orders re-planned from a newer frame at go time (``max_frame_age_s``)
        self.replanned = 0
        self.publish_slack = publish_slack
        self.planner = planner
        self.retries = retries
        self.clock = clock
        self.sleep = sleep
        self.verify = verify
        self.async_verify = bool(async_verify)
        self.verify_bounds: dict[str, float] = dict(DEFAULT_VERIFY_BOUNDS if verify_bounds is None else verify_bounds)
        self.max_age_s = max_age_s
        self.supersede = bool(supersede)
        #: [t4-burst-exec] the kill-order queue rules (``live.actuate.KillBurstGuard``; None: the plain rules)
        self.burst_guard: Any = None
        self._q: queue.Queue = queue.Queue(maxsize=max_queue)
        self._cv = threading.Condition()
        self._latest: Any | None = None
        self._finished: list[ActionTicket] = []
        self._fin_lock = threading.Lock()
        #: the detached verifications (submit order) and their lock / wake-up
        self._verifying: list[_PendingVerify] = []
        self._vcv = threading.Condition()
        #: order_key -> the newest decision that submitted an order with that key
        self._newest: dict[tuple, int] = {}
        self._seq = 0
        self._last_t = -1e9
        self._stop = False
        self.history: list[ActionTicket] = []
        self.busy_s = 0.0
        #: orders dropped before planning, by reason kind ("stale", "superseded")
        self.dropped: dict[str, int] = {}
        #: s the worker waited on a same-tower verification (conflict_key)
        self.conflict_wait_s = 0.0
        #: the input pacer (module docstring): every input of every order waits its sampled gap on it
        self.pacer = InputPacer(lambda: getattr(self.planner, "human", None),
                                lambda: getattr(self.planner, "timing", None) or Timing(),
                                self.clock, lambda s: self.sleep(s))
        if hasattr(planner, "pacer"):
            planner.pacer = self.pacer
        self._current: ActionTicket | None = None
        #: [live-urgency] urgency tags marked for an action before its submit (:meth:`mark`): id -> (action, tag)
        self._marks: dict[int, tuple[Any, Urgency]] = {}
        self._mark_lock = threading.Lock()
        self._thread = threading.Thread(target=self._worker, name="AsyncExecutor", daemon=True)
        if start:
            self._thread.start()

    # ---- estimator-loop side (non-blocking) ----
    #: [live-urgency] marks kept at most (a mark whose submit took no ticket is dropped oldest first)
    MAX_MARKS = 256

    def mark(self, action: Any, urgency: Any) -> None:
        """[live-urgency] The urgency tag (an :class:`Urgency` or the loop's mapping, ``trigger_age_s`` at now) of the
        next ticket made for this very ``action`` object (identity): the side channel the enactors' ``submit`` need
        not carry (``live.enact.MemoryEnactor.tag``). A newer mark of the same object replaces the older."""
        u = Urgency.coerce(urgency, self.clock())
        with self._mark_lock:
            self._marks.pop(id(action), None)
            if u is not None:
                self._marks[id(action)] = (action, u)
                while len(self._marks) > self.MAX_MARKS:
                    self._marks.pop(next(iter(self._marks)))

    def _take_mark(self, action: Any) -> Urgency | None:
        with self._mark_lock:
            m = self._marks.get(id(action))
            if m is None or m[0] is not action:
                return None
            del self._marks[id(action)]
            return m[1]

    def new_ticket(self, action: Any, *, decision: int | None = None, t_decision: float | None = None,
                   gap_s: float | None = None, urgency: Any = None) -> ActionTicket:
        """A numbered ticket for ``action`` (the newest decision of its ``order_key`` noted; ``submit`` queues it,
        ``ScreenActuator``'s lockstep replay runs it at once). ``gap_s``: the decision's gap before it (else the
        action's ``gap_s`` attribute, else sampled). ``urgency`` ([live-urgency]): its tag, else the one
        :meth:`mark` left for the action, else none (routine)."""
        self._seq += 1
        if gap_s is None:
            gap_s = getattr(action, "gap_s", None)
        u = self._take_mark(action)
        if urgency is not None:
            u = Urgency.coerce(urgency, self.clock())
        t = ActionTicket(action, self._seq, self.clock(), decision=decision, t_decision=t_decision,
                         key=order_key(action) if self.supersede else None,
                         gap_s=None if gap_s is None else float(gap_s), urgency=u)
        if decision is not None and t.key is not None:
            with self._vcv:
                prev = self._newest.get(t.key)
                if prev is None or int(decision) > prev:
                    self._newest[t.key] = int(decision)
                rk = (t.key, self.why_rank(t))
                nb = getattr(self, "_newest_by", None)
                if nb is None:
                    nb = self._newest_by = {}
                p2 = nb.get(rk)
                if p2 is None or int(decision) > p2:
                    nb[rk] = int(decision)
        return t

    @staticmethod
    def why_rank(t: Any) -> int:
        """[react-scan-first] The supersede rank of an order's ``why``: 2 a fix (``fix:scan`` / ``fix:threat`` ...,
        the survival scan's choice), 1 a reaction (``react``), 0 anything else. A copy of the same target from a lower
        rank never supersedes a higher one (e10_match12 t16563-t17252: the scan's Ace camo tier dropped 3x as
        superseded across the react chain and the fix)."""
        why = str(getattr(getattr(t, "urgency", None), "why", "") or "")
        return 2 if why.startswith(("fix", "scan")) else 1 if why.startswith("react") else 0

    def _superseder(self, t: ActionTicket) -> int | None:
        """The newest decision that submitted an order with ``t``'s key at ``t``'s rank or above (None: none)."""
        rank = self.why_rank(t)
        nb = getattr(self, "_newest_by", None)
        if nb is None:
            return self._newest.get(t.key)
        ds = [d for (k, r), d in nb.items() if k == t.key and r >= rank]
        return max(ds) if ds else None

    def _live_higher(self, t: ActionTicket) -> ActionTicket | None:
        """[react-scan-first] A queued or running order with ``t``'s key and a higher rank (``t`` is its copy)."""
        if t.key is None:
            return None
        rank = self.why_rank(t)
        with self._q.mutex:
            cands = [o for o in list(self._q.queue) if o is not None]
        cur = self._current
        if cur is not None:
            cands.append(cur)
        for o in cands:
            if o is not t and o.key == t.key and self.why_rank(o) > rank and not o.done.is_set():
                return o
        return None

    def submit(self, action: Any, *, decision: int | None = None, t_decision: float | None = None,
               gap_s: float | None = None, urgency: Any = None) -> ActionTicket:
        t = self.new_ticket(action, decision=decision, t_decision=t_decision, gap_s=gap_s, urgency=urgency)
        if isinstance(action, CollectAt):  # [live-collect-now] the collect lane: ahead of every queued order
            self._put_collect(t)
            return t
        # [W8] a decision-paced order (``gap_s``: a transaction's step) is never superseded, whatever is queued
        hi = self._live_higher(t) if t.gap_s is None else None
        if hi is not None:  # [react-scan-first] the fix's copy of this target is queued / running: it stays
            self._drop(t, f"superseded by {getattr(hi.urgency, 'why', '')} order seq {hi.seq} at submit "
                          f"({' '.join(str(k) for k in t.key)})")
            return t
        self._purge_superseded(t)
        if self._routine_superseded(t):  # [live-priority] already older than a submitted order of its key
            self._drop(t, f"superseded by decision {self._newest.get(t.key)} at submit "
                          f"({' '.join(str(k) for k in t.key)})")
            return t
        with self._q.mutex:
            full = 0 < self._q.maxsize <= len(self._q.queue)
            if not full:
                t.jumped = self._insert_locked(t, self.lane(t))
        if full:
            self._finish(t, ExecResult(action, False, "queue full"))
        elif t.jumped:
            log.info("order seq %d %s (decision %s) queued ahead of %d routine sends", t.seq,
                     type(action).__name__, decision, t.jumped)
        return t

    # ---- [live-priority] the queue lanes (module docstring) ----
    #: a survival order's ``why`` prefixes (the decision side's tags: a fix need, a reaction, a kill order)
    URGENT_WHY = ("fix", "react", "scan", "kill")

    @classmethod
    def lane(cls, t: Any) -> int:
        """0: a collect; 1: an urgent order (``Urgency.urgent`` or a survival ``why``); 2: routine (eco sends, line
        steps, untagged)."""
        if isinstance(getattr(t, "action", None), CollectAt):
            return 0
        u = getattr(t, "urgency", None)
        if u is not None and (u.urgent or str(getattr(u, "why", "") or "").startswith(cls.URGENT_WHY)):
            return 1
        return 2

    @classmethod
    def _routine_send(cls, t: Any) -> bool:
        """[e10_match11] A routine send a purchase goes ahead of: a SendBloons in the routine lane, not decision-paced
        (a decision-paced send keeps its place in its sequence)."""
        return (t is not None and isinstance(getattr(t, "action", None), SendBloons)
                and getattr(t, "gap_s", None) is None and cls.lane(t) == 2)

    @classmethod
    def _jumper(cls, t: Any) -> bool:
        """[e10_match11] A routine order that goes in ahead of the queued routine sends: a purchase
        (:data:`PURCHASE_KINDS`), or a decision-paced order (``gap_s``: the rest of a sequence a purchase may start,
        e.g. a power then its sends, kept together)."""
        return (t is not None and cls.lane(t) == 2
                and (is_purchase(getattr(t, "action", None)) or getattr(t, "gap_s", None) is not None))

    def _insert_locked(self, t: ActionTicket, lane: int, *, front_of_lane: bool = False) -> int:
        """Put ``t`` behind the last queued order of a lane <= ``lane`` (``front_of_lane``: < ``lane``, i.e. ahead of
        its own lane: a yielded order back at the head of the routine lane; a yielded routine send stays behind the
        queued purchases). [e10_match11] A routine purchase (:meth:`_jumper`) also goes in ahead of the routine sends
        queued at the lane's tail (:meth:`_routine_send`). Returns the routine sends it went ahead of. Caller holds
        ``self._q.mutex``."""
        dq = self._q.queue
        i = len(dq)
        jump = lane == 2 and self._jumper(t)
        send = self._routine_send(t)
        fix = lane == 1 and self.why_rank(t) == 2
        jumped = 0
        while i > 0 and dq[i - 1] is not None:
            o = dq[i - 1]
            lo = self.lane(o)
            if lo > lane or (front_of_lane and lo == lane and not (send and self._jumper(o))):
                pass
            elif fix and lo == 1 and self.why_rank(o) == 1:
                pass  # [react-scan-first] the fix's purchase ahead of the queued reaction chain
            elif jump and self._routine_send(o):
                jumped += 1
            else:
                break
            i -= 1
        dq.insert(i, t)
        self._q.unfinished_tasks += 1
        self._q.not_empty.notify()
        return jumped if jump and not front_of_lane else 0

    def _routine_superseded(self, t: ActionTicket) -> bool:
        if self.lane(t) != 2 or t.key is None or t.decision is None or t.gap_s is not None:
            return False
        with self._vcv:
            newest = self._newest.get(t.key)
        return newest is not None and newest > int(t.decision)

    def _purge_superseded(self, t: ActionTicket) -> None:
        """Drop now the queued routine orders ``t`` supersedes (same ``order_key``, an older decision, not
        decision-paced): they never wait in the queue for their turn to be dropped."""
        if t.key is None or t.decision is None:
            return
        out: list[ActionTicket] = []
        rank = self.why_rank(t)
        with self._q.mutex:
            dq = self._q.queue
            for o in list(dq):
                if o is None or o is t or o.key != t.key or o.decision is None or o.gap_s is not None:
                    continue
                ro = self.why_rank(o)
                if ro > rank:
                    continue  # [react-scan-first] a fix's copy is never superseded by a lower rank's
                if (int(o.decision) < int(t.decision) and self.lane(o) == 2) or \
                        (ro < rank and int(o.decision) <= int(t.decision)):
                    # the routine rule, and [react-scan-first] a react copy queued when the fix's copy comes in
                    dq.remove(o)
                    out.append(o)
        for o in out:
            self._drop(o, f"superseded by decision {t.decision} at submit ({' '.join(str(k) for k in o.key)})")
            self._q.task_done()

    def _urgent_queued(self) -> bool:
        """An urgent order (lane 1) is waiting in the queue."""
        with self._q.mutex:
            return any(o is not None and self.lane(o) == 1 for o in self._q.queue)

    def _ahead_queued(self, t: ActionTicket) -> bool:
        """What a routine order still waiting its gap yields to: a queued urgent order, or (``t`` a routine send,
        [e10_match11]) a queued routine purchase (:meth:`_jumper`)."""
        send = self._routine_send(t)
        with self._q.mutex:
            return any(o is not None and (self.lane(o) == 1 or (send and self._jumper(o)))
                       for o in self._q.queue)

    def _requeue(self, t: ActionTicket) -> None:
        """A yielded routine order back at the head of the routine lane (behind the urgent orders)."""
        t.yielded = getattr(t, "yielded", 0) + 1
        with self._q.mutex:
            self._insert_locked(t, 2, front_of_lane=True)

    # ---- [live-collect-now] the collect lane (e10_match10b: "you let bananas despawn") ----
    #: s of a pickup's life a collect needs left at go time (the executor slot + the hover + the client's pull):
    #: a pickup with less is skipped (a "skipped:" row), not hovered
    COLLECT_MARGIN_S = 0.4

    def pickup_expiry(self, action: Any, est: Any = None) -> float:
        """The soonest expiry (s left) of the own pickups a CollectAt reaches (within 40 of its point) in ``est``
        (default: the newest frame); ``math.inf``: none known or none expiring (``expires_in`` 0 = never)."""
        if est is None:
            cur = self._latest
            est = getattr(cur, "estimate", None)
        obs = getattr(est, "observation", None)
        board = getattr(obs, "my_board", None)
        best = math.inf
        ax, ay = float(getattr(action, "x", 0.0)), float(getattr(action, "y", 0.0))
        for c in (getattr(board, "collectables", None) or ()):
            if math.hypot(float(c.x) - ax, float(c.y) - ay) <= COLLECT_REACH:
                e = float(getattr(c, "expires_in", 0.0) or 0.0)
                if e > 0.0:
                    best = min(best, e)
        return best

    def _put_collect(self, t: ActionTicket) -> None:
        """Queue a CollectAt at the front, behind the queued collects that expire sooner (one sweep, soonest
        expiry first). A full queue: the collect still goes in (it is cheap and the pickup is money)."""
        exp = self.pickup_expiry(t.action)
        t.collect_expiry = exp
        with self._q.mutex:
            dq = self._q.queue
            i = 0
            while i < len(dq) and dq[i] is not None and isinstance(dq[i].action, CollectAt) \
                    and getattr(dq[i], "collect_expiry", math.inf) <= exp:
                i += 1
            dq.insert(i, t)
            self._q.unfinished_tasks += 1
            self._q.not_empty.notify()

    def collect_skip(self, t: ActionTicket, est: Any) -> str | None:
        """Why a CollectAt is skipped at go time (None: hover it): every pickup in reach expires within
        :attr:`COLLECT_MARGIN_S` (the hover would land after it is gone), or a frame shows no own pickup in reach
        any more (collected by an earlier sweep or the parked pointer)."""
        board = getattr(getattr(est, "observation", None), "my_board", None)
        if board is not None:
            ax, ay = float(t.action.x), float(t.action.y)
            if not any(math.hypot(float(c.x) - ax, float(c.y) - ay) <= COLLECT_REACH
                       for c in (getattr(board, "collectables", None) or ())):
                return f"skipped: no own pickup within {COLLECT_REACH:g} of {ax:.1f},{ay:.1f} (collected since)"
        e = self.pickup_expiry(t.action, est)
        if e < float(self.COLLECT_MARGIN_S):
            return (f"skipped: pickup expires in {e:.2f} s (< margin {self.COLLECT_MARGIN_S:g} s), "
                    f"{self.clock() - float(t.t_submit):.2f} s after submit")
        return None

    def collect_cover(self, action: Any, est: Any = None) -> ActionTicket | None:
        """[e10_match11] The in-flight CollectAt that already covers ``action`` (None: none; then it is queued).
        e10_match11: the decision re-issued a collect for the same pickup every decision while the first waited in
        the queue (up to 8.9 s) or verified: 43 of 144 collects failed, most of them "skipped: ... (collected since)"
        duplicates. The own pickups in reach of ``action`` (newest frame, ``est`` default) are covered by
        * a queued collect or the running one not yet verifying (it plans its hovers from the newest frame at go
          time): its point within :data:`COLLECT_REACH` of ``action``'s and every such pickup within reach of its
          point;
        * a verifying collect (its hovers done): every such pickup one it hovered (its ``hover pickup <id>`` steps).
        No pickup in reach: covered by any in-flight collect within reach (it would only be skipped)."""
        if est is None:
            est = getattr(self._latest, "estimate", None)
        board = getattr(getattr(est, "observation", None), "my_board", None)
        ax, ay = float(action.x), float(action.y)
        mine = [c for c in (getattr(board, "collectables", None) or ())
                if math.hypot(float(c.x) - ax, float(c.y) - ay) <= COLLECT_REACH]
        with self._q.mutex:
            waiting = [o for o in self._q.queue if o is not None and isinstance(o.action, CollectAt)]
        verifying = [p for p in list(self._verifying) if isinstance(p.ticket.action, CollectAt)
                     and not p.ticket.done.is_set()]
        hovered_t = {id(p.ticket) for p in verifying}
        cur = self._current
        if cur is not None and isinstance(cur.action, CollectAt) and not cur.done.is_set() \
                and id(cur) not in hovered_t and all(o is not cur for o in waiting):
            waiting.append(cur)
        for o in waiting:
            bx, by = float(o.action.x), float(o.action.y)
            if math.hypot(bx - ax, by - ay) <= COLLECT_REACH and \
                    all(math.hypot(float(c.x) - bx, float(c.y) - by) <= COLLECT_REACH for c in mine):
                return o
        for p in verifying:
            bx, by = float(p.ticket.action.x), float(p.ticket.action.y)
            if not mine:
                if math.hypot(bx - ax, by - ay) <= COLLECT_REACH:
                    return p.ticket
                continue
            ids = set()
            for s in p.steps:
                note = str(getattr(s, "note", "") or "")
                if note.startswith("hover pickup "):
                    try:
                        ids.add(int(note.split()[2]))
                    except (IndexError, ValueError):
                        pass
            if all(int(c.id) in ids for c in mine):
                return p.ticket
        return None

    def observe(self, s: Any) -> list[ActionTicket]:
        """Publish the newest stamped observation (the detached verifications are checked on it); returns the
        tickets finished since the last call."""
        with self._cv:
            self._latest = s
            self._cv.notify_all()
        with self._vcv:
            if self._verifying:
                self._verifying = [p for p in self._verifying if not self._check_pending(p, s)]
                self._expire_locked(self.clock())
                self._vcv.notify_all()
        with self._fin_lock:
            out, self._finished = self._finished, []
        return out

    @property
    def pending(self) -> int:
        return self._q.unfinished_tasks

    @property
    def verifying(self) -> int:
        """Detached verifications still open."""
        with self._vcv:
            return len(self._verifying)

    #: kinds whose open detached verification does not make the executor busy (``idle``)
    IDLE_IGNORES: tuple[str, ...] = ("SendBloons", "SetAimPoint")

    def idle(self) -> bool:
        """No order queued or posting input, and no detached verification open except a send's or an aim's: a
        placement / upgrade / sell / targeting stays busy until verified as before (``live.run``'s probe waits for
        its last action's verification on ``idle``), the frequent sends and aims never hold ``LiveLoop``'s aims."""
        if self._q.unfinished_tasks:
            return False
        with self._vcv:
            return not any(type(p.ticket.action).__name__ not in self.IDLE_IGNORES for p in self._verifying)

    def close(self, timeout: float = 2.0) -> None:
        """Stop the worker; every ticket not finished yet (still queued, or its verification pending) is finished
        with an ``"executor closed ..."`` result, so each one reaches ``observe`` (its row is never lost)."""
        self._stop = True
        try:
            self._q.put_nowait(None)
        except queue.Full:
            pass
        with self._cv:
            self._cv.notify_all()
        with self._vcv:
            self._vcv.notify_all()
        if self._thread.is_alive():
            self._thread.join(timeout)
        while True:  # what the worker did not take
            try:
                t = self._q.get_nowait()
            except queue.Empty:
                break
            try:
                if t is not None and t.result is None:
                    self._finish(t, ExecResult(t.action, False, f"{CLOSED_PREFIX} (still queued)"))
            finally:
                self._q.task_done()
        with self._vcv:
            for p in self._verifying:
                self._finish(p.ticket, ExecResult(p.ticket.action, False, f"{CLOSED_PREFIX} before the verification "
                                                  f"({p.step.note})", tuple(p.steps), 1))
            self._verifying = []

    # ---- worker ----
    def _finish(self, t: ActionTicket, res: ExecResult) -> None:
        if t.done.is_set():
            return
        if t.gaps is None and t is self._current:
            t.gaps = self.pacer.take_log()
        t.result = res
        t.t_done = self.clock()
        with self._fin_lock:
            self._finished.append(t)
        self.history.append(t)
        t.done.set()

    def _wait_frame(self, after: float, deadline: float) -> Any | None:
        """The newest published observation whose capture started at or after ``after`` (None at the deadline)."""
        with self._cv:
            while not self._stop:
                s = self._latest
                if s is not None and s.t_capture_start >= after:
                    return s
                rest = deadline - self.clock()
                if rest <= 0:
                    return None
                self._cv.wait(min(rest, 0.05))
        return None

    #: [enact-housekeep] s without an order after which the worker calls :meth:`_idle` (None: it blocks on the queue)
    idle_poll_s: float | None = None

    def _idle(self) -> None:
        """Called on the worker thread after ``idle_poll_s`` without an order (``live.enact_ui.UIExecutor``: the
        enactor's housekeeping, the rules popup closed at match start)."""

    def _worker(self) -> None:
        while True:
            try:
                t = self._q.get(timeout=self.idle_poll_s) if self.idle_poll_s else self._q.get()
            except queue.Empty:
                if not self._stop:
                    try:
                        self._idle()
                    except Exception:  # noqa: BLE001 - never kill the worker
                        log.exception("idle hook failed")
                continue
            try:
                if t is None or self._stop:
                    if t is not None:
                        self._finish(t, ExecResult(t.action, False, f"{CLOSED_PREFIX} (still queued)"))
                    return  # the rest of the queue is finished by ``close``
                c0 = time.perf_counter()
                self._run_ticket(t)
                self.busy_s += time.perf_counter() - c0
            except Exception as exc:  # never kill the worker: report and go on
                if type(exc).__name__ == "Disarmed":  # live.actuate's input gate refused the input (a cap, Ctrl-C)
                    if t is not None and t.result is None:
                        self._finish(t, ExecResult(t.action, False, f"disarmed: {exc}"))
                    continue
                log.exception("action %r failed", t.action if t is not None else None)
                if t is not None and t.result is None:
                    self._finish(t, ExecResult(t.action, False, f"error: {exc!r}"))
            finally:
                self._q.task_done()

    def drop_reason(self, t: ActionTicket, *, paced: bool = False) -> str | None:
        """Why ``t`` is not worth posting any more (None: it is): a newer decision submitted an order with the same
        ``order_key`` (a decision-paced order, ``gap_s`` set: a burst's input, is never superseded), or (``paced``:
        once :meth:`InputPacer.begin` has put it on the paced timeline) it is more than ``max_age_s`` behind its paced
        time (module docstring: a gap still pending is pacing, not age). [t4-burst-exec] ``burst_guard`` (set by
        ``live.actuate.ScreenActuator``: ``KillBurstGuard``) decides a kill order's verdict instead."""
        if isinstance(t.action, CollectAt):  # [live-collect-now] a collect is never stale nor superseded
            return None
        g = getattr(self, "burst_guard", None)
        if g is not None:
            v = g.drop_reason(self, t, paced=paced)
            if v is not NotImplemented:
                return v
        u = getattr(t, "urgency", None)
        why = str(getattr(u, "why", "") or "")
        # [E10 match 8] a survival purchase (the scan's / a threat's fix, a reaction) is never stale: the second Sub
        # the scan chose at round 3 was dropped 3.39 s behind its paced time and the board died two rounds later
        survival = why.startswith(("fix", "react", "scan"))
        # [e10_match11] a purchase is never stale either: superseded (below) or refused by its plan on the newest
        # frame at click time (``_replan_if_old``), never by age alone (farms 3.98 / 5.69 s, Eco Boost 5.92 / 8.25 s
        # stale behind the routine send chain; the stale rule stays for sends: an old eco send is pointless)
        # [W8] a decision-paced order (``gap_s``: a transaction's step) is never stale: the transaction's own deadline
        # (``live.transaction``) judges it, and only an explicit cancel stops it
        if paced and self.max_age_s is not None and not survival and not is_purchase(t.action) and t.gap_s is None:
            late = self.pacer.lateness()
            if late > self.max_age_s:
                age = "" if t.t_decision is None else \
                    f", decision {t.decision} {self.clock() - float(t.t_decision):.2f} s old"
                return (f"stale: {late:.2f} s behind its paced time (> {self.max_age_s:g} s; queue / conflict / "
                        f"panel waits, its sampled gap not counted{age})")
        if t.key is not None and t.decision is not None and t.gap_s is None:
            with self._vcv:
                newest = self._superseder(t)  # [react-scan-first] at its rank or above only
            if newest is not None and newest > int(t.decision):
                return f"superseded by decision {newest} ({' '.join(str(k) for k in t.key)})"
        return None

    def peek_next(self) -> Any | None:
        """The action of the next queued order (None: nothing queued); for a planner deciding whether to leave a
        tower panel open for it."""
        with self._q.mutex:
            for t in self._q.queue:
                if t is not None:
                    return t.action
        return None

    def _drop(self, t: ActionTicket, why: str) -> None:
        kind = why.split(":", 1)[0].split(" ", 1)[0]
        self.dropped[kind] = self.dropped.get(kind, 0) + 1
        self._finish(t, ExecResult(t.action, False, DROPPED_PREFIX + why))

    def _wait_conflict(self, t: ActionTicket) -> None:
        """Hold ``t`` while a detached verification on the same tower (``conflict_key``) is open; bounded: every
        verification ends at its window (``_expire_locked``)."""
        ck = conflict_key(t.action)
        if ck is None:
            return
        c0 = self.clock()
        with self._vcv:
            while not self._stop:
                self._expire_locked(self.clock())
                if not any(p.conflict == ck for p in self._verifying):
                    break
                self._vcv.wait(0.05)
        self.conflict_wait_s += max(0.0, self.clock() - c0)

    def _bound(self, action: Any, s: Step) -> float:
        b = self.verify_bounds
        v = b.get(type(action).__name__, b.get("*"))
        return float(s.timeout if v is None else v)

    def _run_ticket(self, t: ActionTicket) -> None:
        self._current = t
        if self.async_verify:
            self._wait_conflict(t)
        why = self.drop_reason(t)
        if why is not None:
            self._drop(t, why)
            return
        # the gap since the previous order's last input: waited before this order's first input (planning, the
        # conflict wait and the frame wait count toward it)
        self.pacer.begin(t.action, gap_s=t.gap_s, t_ready=t.t_submit, urgency=t.urgency)
        if t.jumped:  # [e10_match11] the act.jsonl row shows the purchase went in ahead of the queued sends
            self.pacer.note(gap="jumped", sends=int(t.jumped), note=f"queued ahead of {t.jumped} routine sends")
        why = self.drop_reason(t, paced=True)
        if why is not None:
            self._drop(t, why)
            return
        t.t_start = self.clock()
        cur = self._wait_frame(-math.inf, self.clock() + 2.0)  # plan from the newest estimate
        if cur is None:
            self._finish(t, ExecResult(t.action, False, "no observation to plan from"))
            return
        if isinstance(t.action, CollectAt):  # [live-collect-now] a pickup about to expire: skipped, logged
            skip = self.collect_skip(t, cur.estimate)
            if skip is not None:
                self._finish(t, ExecResult(t.action, False, skip))
                return
        try:
            steps = self.planner.plan(t.action, cur.estimate)
        except PlanError as exc:
            self._finish(t, ExecResult(t.action, False, f"plan: {exc}"))
            return
        if t.gap_s is not None:  # a decision-paced order: its commit lands on the decision's gap
            self.pacer.fit(steps)
        # the order's paced gap is waited now; then it goes, unless a newer decision superseded it meanwhile, it fell
        # behind its paced time, or its decision's frame is old: re-planned from the newest frame
        # [live-priority] a routine order's sampled gap yields to an urgent order queued meanwhile (no input posted);
        # [e10_match11] a routine send's also to a queued purchase
        # an inline run (synchronous replay: the caller's thread while the worker runs) never yields: no worker
        # takes the queued order meanwhile, so the interrupt would spin on a clock the caller itself advances
        inline = self._thread.is_alive() and threading.current_thread() is not self._thread
        yields = self.lane(t) == 2 and t.gap_s is None and not inline
        self.pacer.settle("paced", interrupt=(lambda: self._ahead_queued(t)) if yields else None)
        if yields and self.pacer.interrupted:
            self._requeue(t)
            return
        why = self.drop_reason(t, paced=True)
        if why is not None:
            self._drop(t, why)
            return
        steps = self._replan_if_old(t, cur, steps)
        if steps is None:
            return
        if self.async_verify and self.verify:
            self._run_detached(t, steps)
            return
        attempt = 0
        reason = ""
        while attempt <= self.retries:
            attempt += 1
            ok, reason = self._run(steps, t)
            if ok:
                self._last_t = self.clock()
                self._finish(t, ExecResult(t.action, True, "", tuple(steps), attempt))
                return
            if not reason.startswith("verify"):
                break
            if attempt <= self.retries:
                for s in self.planner._deselect():
                    self._do(s, t)
        self._last_t = self.clock()
        self._finish(t, ExecResult(t.action, False, reason, tuple(steps), attempt))

    def _replan_if_old(self, t: ActionTicket, cur: Any, steps: list[Step]) -> list[Step] | None:
        """At go time: the decision's frame older than ``max_frame_age_s`` and a newer frame published than the one
        planned from: the order is planned again on the newest frame (None: that plan failed, ``t`` finished). A
        decision-paced order (``gap_s`` set: a kill burst's input) is never re-planned: the burst was planned from one
        state and its fitted schedule is authoritative; the frame-age rule is for routine / urgent orders only."""
        if self.max_frame_age_s is None or t.t_decision is None or t.gap_s is not None:
            return steps
        age = self.clock() - float(t.t_decision)
        new = self._latest
        if age <= self.max_frame_age_s or new is None or new is cur or getattr(new, "seq", None) == cur.seq:
            return steps
        try:
            steps = self.planner.plan(t.action, new.estimate)
        except PlanError as exc:
            self._finish(t, ExecResult(t.action, False, f"plan: {exc} (re-planned: decision frame {age:.2f} s old)"))
            return None
        self.replanned += 1
        self.pacer.note(gap="replan", frame_age_s=round(age, 4), max_frame_age_s=self.max_frame_age_s,
                        planned_seq=getattr(cur, "seq", None), newest_seq=getattr(new, "seq", None))
        return steps

    def _do(self, s: Step, t: ActionTicket) -> None:
        b = self.backend
        if s.kind == "wait":
            self.sleep(s.seconds)
            return
        if s.kind not in INPUT_KINDS:
            return
        self.pacer.before(getattr(s, "gap", None), s.note)
        self._post(s, b)  # a refused event (Disarmed) raises: nothing posted, nothing stamped
        if s.kind != "move":
            t.t_last_input = self.clock()
        self.pacer.after(s.kind)

    @staticmethod
    def _post(s: Step, b: Any) -> None:
        if s.kind == "move":
            b.move(*s.pt)
        elif s.kind == "click":
            b.click(*s.pt)
        elif s.kind == "down":
            b.down(*s.pt)
        elif s.kind == "up":
            b.up(*s.pt)
        elif s.kind == "key":
            b.key(s.key)

    def _run(self, steps: Sequence[Step], t: ActionTicket) -> tuple[bool, str]:
        for s in steps:
            if s.kind != "verify":
                self._do(s, t)
                continue
            if not self.verify:
                continue
            ok, reason = self._verify_blocking(s, t)
            if not ok:
                return False, reason
        return True, ""

    def _verify_blocking(self, s: Step, t: ActionTicket) -> tuple[bool, str]:
        t_click = t.t_last_input if t.t_last_input is not None else self.clock()
        after = t_click
        # the timeout bounds when the frame was *captured*; its Observation may arrive up to
        # ``publish_slack`` later (perception latency must not fail a verification)
        deadline = after + s.timeout
        seen = -1
        while True:
            cur = self._wait_frame(after, deadline + self.publish_slack)
            if cur is None or cur.t_capture_start > deadline:
                return False, f"verify failed: {s.note}"
            if cur.seq != seen:
                seen = cur.seq
                t.verify_frames += 1
                if s.check is None or s.check(cur.estimate):
                    t.t_input = t_click
                    t.t_effect_capture = cur.t_capture_start
                    t.t_verified = cur.t_built
                    return True, ""
            after = cur.t_capture_start + 1e-9  # wait for a newer frame

    # ---- detached verification ----
    def _run_detached(self, t: ActionTicket, steps: Sequence[Step]) -> None:
        """Post every input step of ``t`` now; earlier ``verify`` steps block (preconditions), the last one is
        detached (checked by ``observe`` within its window) and the worker goes on to the next order."""
        last = max((i for i, s in enumerate(steps) if s.kind == "verify"), default=-1)
        pend: _PendingVerify | None = None
        for i, s in enumerate(steps):
            if s.kind != "verify":
                self._do(s, t)
                continue
            if i == last:
                t_click = t.t_last_input if t.t_last_input is not None else self.clock()
                pend = _PendingVerify(t, s, tuple(steps), t_click, t_click + self._bound(t.action, s),
                                      conflict_key(t.action))
                continue
            ok, reason = self._verify_blocking(s, t)
            if not ok:
                self._inputs_done(t)
                self._finish(t, ExecResult(t.action, False, reason, tuple(steps), 1))
                return
        self._inputs_done(t)
        if pend is None:
            self._finish(t, ExecResult(t.action, True, "", tuple(steps), 1))
            return
        with self._vcv:
            s = self._latest
            if s is None or not self._check_pending(pend, s):  # a frame published since the click may show it
                self._verifying.append(pend)
            self._vcv.notify_all()

    def _inputs_done(self, t: ActionTicket) -> None:
        t.t_inputs_done = self._last_t = self.clock()
        if t.gaps is None and t is self._current:
            t.gaps = self.pacer.take_log()

    def _check_pending(self, p: "_PendingVerify", s: Any) -> bool:
        """Check ``p`` on the published frame ``s`` (under ``_vcv``); True when ``p`` is finished."""
        t = p.ticket
        if s.t_capture_start < p.after:
            return False
        if s.t_capture_start > p.deadline:
            self._finish(t, ExecResult(t.action, False, f"verify failed: {p.step.note}", p.steps, 1))
            return True
        if s.seq == p.seen:
            return False
        p.seen = s.seq
        t.verify_frames += 1
        try:
            ok = p.step.check is None or bool(p.step.check(s.estimate))
        except Exception as exc:  # noqa: BLE001 - a broken predicate fails its order, never the loop
            log.exception("verification of %r failed", t.action)
            self._finish(t, ExecResult(t.action, False, f"error: {exc!r}", p.steps, 1))
            return True
        if not ok:
            return False
        t.t_input = p.after
        t.t_effect_capture = s.t_capture_start
        t.t_verified = s.t_built
        self._finish(t, ExecResult(t.action, True, "", p.steps, 1))
        return True

    def _expire_locked(self, now: float) -> None:
        """Fail the detached verifications whose window (+ ``publish_slack``) has passed on the clock without a
        frame captured inside it showing the effect (under ``_vcv``)."""
        keep = []
        for p in self._verifying:
            if now > p.deadline + self.publish_slack:
                self._finish(p.ticket, ExecResult(p.ticket.action, False, f"verify failed: {p.step.note}", p.steps, 1))
            else:
                keep.append(p)
        self._verifying = keep

    # ---- reporting ----
    def latency_summary(self) -> dict[str, Any]:
        done = [t for t in self.history if t.ok]

        def stats(xs: list[float]) -> dict[str, float] | None:
            if not xs:
                return None
            v = np.array(xs) * 1000
            return {"n": len(xs), "mean_ms": round(float(v.mean()), 1), "p50_ms": round(float(np.percentile(v, 50)), 1),
                    "p95_ms": round(float(np.percentile(v, 95)), 1), "max_ms": round(float(v.max()), 1)}

        return {"actions": len(self.history), "ok": len(done),
                "click_to_screen": stats([t.click_to_screen_s for t in done if t.click_to_screen_s is not None]),
                "click_to_verified": stats([t.click_to_verified_s for t in done if t.click_to_verified_s is not None]),
                "submit_to_done": stats([t.t_verified - t.t_submit for t in done if t.t_verified is not None])}
