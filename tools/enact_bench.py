"""Enactment bench: one scripted action per kind on the real client, each judged by memory.  [IO]

The owner's directive (2026-11-03): the decision logic and the enactment logic are separate and can be perfected
one at a time; the real client is only for what the simulator cannot show, i.e. whether an input lands. In match 2,
100 of 115 sends and 2 of 4 aims failed verification and the farm was never collected, and no one had checked each
action kind on the real client one by one. This bench does that check.

    PYTHONHASHSEED=0 python3 tools/venv_run.py . -m tools.enact_bench --armed --session-dir game_data/live_sessions/bench_1 \\
        --loadout BananaFarm,GlueGunner,BombTower [--kinds place,upgrade,sell,send,toggle,collect,boost,ability,
        power,target] [--calib 'screen_calibration/calib_{map}.json']

``--ui`` (the enactment overhaul's path, as ``live.run --ui``): Navigator2 over the game's UI tree into the practice
match and out, ``enact_ui.UIEnactor`` in it (every widget located in the tree at click time; no calibration), the
same schedule, verdicts and report (no Deselect cleanup rows: the enactor's guard closes a panel left open):

    PYTHONHASHSEED=0 python3 tools/venv_run.py . -m tools.enact_bench --armed --ui --session-dir \\
        game_data/live_sessions/bench_ui_1 --loadout BananaFarm,GlueGunner,BombTower

It launches and navigates exactly as ``python -m bloonsim.live.run practice`` does (``practice.PracticeGame.launch``
with the recorder dylib, ``enter_practice`` into an offline Battle School practice match with ``--loadout``; the
navigation works blind, on fixed points, when captures are black). In the match it does **not** run the decision
engine. The same live chain as ``live.run`` is built (``guard_reader``: offline Training only; the calibration of the
match's map with the ``calib_tablet.json`` fallback; ``_input_backend``: the in-process ring behind ``WindowInput``,
only after the guard passed; ``build_actuator``: the ``ScreenActuator`` over the ``AsyncExecutor``, no retry), with
:class:`BenchPlanner` (``MemoryActionPlanner`` plus the practice Income Boost buttons and a memory check for
``CollectAt``). Then one scripted action at a time is submitted to the actuator and waited for: its memory verdict
before the next one. The verdict is the actuator's detached ``verify`` step, as ``live.run``: checked on each frame
for the executor's window after the last input (``screen.actuator.DEFAULT_VERIFY_BOUNDS``: placements 3 s, sends
2 s, else 2 s; ``--verify-bound`` sets one window for every kind) plus the channel's publish slack on the clock;
``--verify-timeout`` is only the timeout of an earlier, blocking ``verify`` step. The bench waits for the ticket's
row; while the feed is quiet it polls the actuator (``ScreenActuator.poll``), so a window that passed without a
frame still ends as ``verify failed`` rather than holding the item. Then it leaves the match (Quit? flag, SURRENDER? YES, home) and quits the game,
also when an action or the bench raised. The screen is never captured in the match: the only screen input is the
dylib's memscreen segment (``practice.World.read_screen``: the classes of the top screen's subtree).

The schedule (:func:`build_schedule`, filtered by ``--kinds``; ``bench.md``'s header prints the planned order). In
bench_2 the old order (the three placements first, each waiting serially for its cash, farm first) starved the
defence: the practice AI's bloons leaked, the match ended at round 5 and 15 rows never ran. The order now keeps
lives up first:

1. the **defence head**: ``PlaceTower`` of the cheapest loadout tower that pops bloons (not a BananaFarm /
   GlueGunner / MonkeyVillage; the game data's price, else the first such in loadout order) at its first legal
   book spot, then ``SetTargeting`` and ``UpgradeTower`` path 1 on it (cheap; they keep lives up);
2. ``ActivatePower`` power:0; 3. the other placements (farms first, then loadout order); 4. ``CollectAt`` (only if
   it has not run earlier, see below); 5. ``SellTower`` on the last tower (bench_3: in their old slot at the end the
   +70 / +700 cash waits ran out the match first); 6. ``UpgradeTower`` path 2 on the first tower; 7. the Income
   Boost buttons; 8. send / toggle / ability (unavailable in practice).
   A loadout without a popping tower: the placements first, then the rest in the same order.

A cash wait is a loop: while the current item waits (``Wait``), each frame the bench also services the **interleaved
rows**: ``CollectAt`` as soon as a farm stands and an own pickup appears, and the Income Boost buttons of cost at
most ``interleave_boost_max_cost`` (300: the +2 / +15) as soon as the cash covers them, except while a defence-head
item waits. Such a row runs at once (its ticket before the waiting item's next try) and is reported in finishing
order. The +70 / +700 buttons only run in their own slot, within ``--boost-wait-s`` (else ``unavailable`` as
before). The **lives guard**: when our lives drop below ``guard_lives`` (60) while rows remain, the bench places one
more defence-head tower (the next legal book spot) before it goes on (a ``defence`` row; the waiting item restarts
after it), at most ``max_guards`` (2) times, the second only when the lives fell further after the first.

Both paths (the layout actuator and ``--ui``) share the cash wait: an item is submitted only once the frame's memory
cash covers its price (:meth:`Bench.resolve`). When the actuator still answers with a cash refusal (``rejected
insufficient_cash`` at plan time on a newer frame, or the ``--ui`` panel reason ``... unaffordable ...``), the item
goes back to its cash wait inside its window, at most ``cash_refusal_retries`` (2) times (``cash_refusals`` in the
row).

The kinds:

1. ``place``: ``PlaceTower`` of each loadout tower at the first legal spot of the map book for
   that tower on our side (``live.run.ProbePlayer._spot``: book spots, then a grid; ``engine.placement.can_place``
   on the importer's live state), once the cash covers its price (``--cash-wait-s``).
2. ``upgrade``: ``UpgradeTower`` path 1 then path 2 on the first tower the bench placed (cash wait).
3. ``sell``: ``SellTower`` on the last tower the bench placed (a lives-guard tower is never sold).
4. ``collect``: ``CollectAt`` on the first banana of our field once one appears (``--collect-wait-s``). The live
   Observation has no collectables (``live/importer.py``: "collectables are not imported"; ``live/gate.py``
   ``my_board.collectables``) and ``MemoryActionPlanner.memory_check`` has no predicate for it (``live/actuate.py``,
   ``CollectAt / WithdrawBank -> none``), so the live decision layer can neither see nor confirm a banana: that is
   where support has to be added. The bench reads the frame's raw task records instead: a ``CCollectableTask``
   (class name from the trace's class table, ``trace.reader.Trace.classes``) of our slot, side-local through the
   importer's ``ctx.xy``; landed = that pickup's record gone or dead in a later frame (evidence: a cursor pull
   ``CCollectCollectableTask``, cash before / after, its elapsed / lifetime).
5. ``boost``: practice shows ``CIncomeBoostScreen_Tablet`` where the arena has the send panel. Its four buttons
   (layout ``income_boost:0..3``; offers from ``ScreenDefinitions/IncomeBoostButtons.json``: cost 50 / 300 / 1000 /
   7500 for income +2 / +15 / +70 / +700, cooldowns 3 / 12 / 60 / 180 s) are clicked one each once the cash covers
   the cost (``--boost-wait-s``); landed = the player record's income up by the boost.
6. ``send``: ``SendBloons`` of the first set of send-panel page 0 and of page 1 (``layout.send_page_table``) when
   the mode has a send panel; practice has none (offline Training: no opponent, the Income Boost panel in that
   corner, a click on a send cell would hit an Income Boost button): unavailable in practice.
7. ``toggle``: camo / regrow (a ``SendBloons`` with the toggle on, verified by the queued wave's flags): likewise.
8. ``ability``: ``UseAbility`` on the first own tower with an ability timer (else skipped); the tablet layout's
   ``ability`` button is pending, so the actuator refuses it before any input (unavailable, the reason says so).
9. ``power``: ``ActivatePower`` of power slot 0 (``power:0``) once the engine's checks pass
   (``actuate.power_refusal``; ``--power-wait-s``); an instant power as is, a TargetTower power on our first tower,
   a Tower (track) power at a point of our first route.
10. ``target``: ``SetTargeting`` to the next mode of the cycle on the first bench tower that targets (a farm has no
    targeting).

Each action's verdict: ``landed`` (memory showed the effect: the row says which field), ``failed`` (no effect within
the timeout, a plan error, an error), ``unavailable`` (not possible in this mode / layout / loadout / cash window:
the reason says why), ``skipped`` (its precondition never happened, e.g. no tower with an ability), ``dry-run``
(no input reached the game), ``not run`` (the run ended first). A tower panel left open (memscreen shows
``CTowerUpgradeScreen_Tablet``) is closed with the layout's deselect before the next action (a ``cleanup`` row).

Output: ``<session>/bench.json`` and ``<session>/bench.md`` (one row per action: kind, target, the clicks sent in
window points, t_submit -> t_first_input -> t_effect, the verdict with its reason, the memory evidence and the field
that confirmed it), rewritten after every row. The session folder also holds ``traces/`` (the recorder's trace and
the stop file ``traces/STOP``), ``nav/`` (the navigation log and any ``unknown_*.png``), ``act.jsonl`` (the actuator's
rows) and ``summary.json``.

Exit codes: 0 done, 2 no feed / bad calibration, 3 refused (stop file present, guard, calibration, input not ready),
4 the game could not be launched or navigated (the game was quit).
"""

from __future__ import annotations

import argparse
import bisect
import json
import math
import signal
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bloonsim.live.actuate import MemCheck, MemoryActionPlanner, power_refusal  # noqa: E402
from bloonsim.match.actions import (ActivatePower, CollectAt, PlaceTower, RejectReason, SellTower,  # noqa: E402
                                    SendBloons, SetTargeting, UpgradeTower, UseAbility)
from bloonsim.screen.actuator import DryRunBackend, PlanError, Step  # noqa: E402

#: the action kinds (``--kinds``; the schedule's order is :func:`build_schedule`'s)
KINDS: tuple[str, ...] = ("place", "upgrade", "sell", "collect", "boost", "send", "toggle", "ability", "power",
                          "target")
#: towers that do not pop bloons (never the defence head)
NON_DEFENCE: frozenset[str] = frozenset({"BananaFarm", "GlueGunner", "MonkeyVillage"})
DEFAULT_LOADOUT: tuple[str, ...] = ("BananaFarm", "GlueGunner", "BombTower")
#: verdicts
LANDED, FAILED, UNAVAILABLE, SKIPPED, DRY_RUN, NOT_RUN, CLEANUP = (
    "landed", "failed", "unavailable", "skipped", "dry-run", "not run", "cleanup")
#: the memory field that confirms each kind (the row's ``field``)
FIELDS: dict[str, str] = {
    "place": "event tower_placed (importer: a new tower record of our slot: type, x, y, spent)",
    "defence": "event tower_placed (importer: a new tower record of our slot: type, x, y, spent)",
    "upgrade": "event tower_upgraded (tower record ul0 / ul1: the path's tier)",
    "sell": "event tower_sold (tower record removed)",
    "collect": "frame task record CCollectableTask of our slot gone or dead (cursor pull CCollectCollectableTask, "
               "player cash)",
    "boost": "player record income (up by the boost; cash down by the cost)",
    "send": "event send_queued on the opponent's field (mirror queue wave record)",
    "toggle": "event send_queued: the queued wave record's camo / regen flags",
    "ability": "Observation tower ability_ready timer rising",
    "power": "event power_activated (power tracker uses)",
    "target": "event targeting_changed (tower record target_mode)",
}
#: the practice Income Boost panel (``ScreenDefinitions/IncomeBoostButtons.json``; this copy when the data is absent)
INCOME_BOOST_FILE = "ScreenDefinitions/IncomeBoostButtons.json"
INCOME_BOOSTS_BUILTIN: tuple[dict[str, float], ...] = (
    {"cost": 50.0, "boost": 2.0, "cooldown": 3.0}, {"cost": 300.0, "boost": 15.0, "cooldown": 12.0},
    {"cost": 1000.0, "boost": 70.0, "cooldown": 60.0}, {"cost": 7500.0, "boost": 700.0, "cooldown": 180.0})
#: memscreen classes: practice's Income Boost panel, a selected tower's panel
INCOME_PANEL = "CIncomeBoostScreen_Tablet"
TOWER_PANEL = "CTowerUpgradeScreen_Tablet"
#: a hover pull claims the first pickup within this distance (``match.actions.HoverCollect``)
COLLECT_RADIUS = 20.0
EXIT_OK, EXIT_NO_FEED, EXIT_REFUSED, EXIT_NAV = 0, 2, 3, 4


# ------------------------------------------------------------------------------------------------------------------
# bench-only actions (planned by BenchPlanner; the engine never sees them)
# ------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class IncomeBoost:
    """A click on the practice Income Boost panel's button ``index`` (layout ``income_boost:<index>``)."""

    index: int
    cost: float
    boost: float


@dataclass(frozen=True, slots=True)
class Deselect:
    """The layout's deselect (Escape / an empty point): closes a tower panel left open."""


# ------------------------------------------------------------------------------------------------------------------
# the schedule
# ------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Item:
    kind: str
    label: str
    params: Mapping[str, Any] = field(default_factory=dict)
    #: part of the defence head (or a lives-guard row): no Income Boost is interleaved while it waits
    defence: bool = False


def income_boost_offers(root: str | Path | None = None) -> tuple[list[dict[str, float]], str]:
    """The Income Boost panel's offers (cost, boost, cooldown per button) and where they came from."""
    if root is None:
        try:
            from bloonsim.data.locate import try_find_game_data_root

            root = try_find_game_data_root()
        except Exception:  # noqa: BLE001 - no data: the built-in copy
            root = None
    if root is not None:
        p = Path(root) / INCOME_BOOST_FILE
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            offers = [{"cost": float(b["Cost"]), "boost": float(b["Boost"]), "cooldown": float(b.get("Cooldown", 0))}
                      for b in d["Buttons"]]
            if offers:
                return offers, str(p)
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return [dict(b) for b in INCOME_BOOSTS_BUILTIN], "built-in copy of " + INCOME_BOOST_FILE


def send_sets_by_page() -> dict[int, str]:
    """page -> the first bloonset of that send-panel page (top row, first column)."""
    from bloonsim.screen.layout import send_page_table

    out: dict[int, str] = {}
    for name, (page, row, col) in sorted(send_page_table().items(), key=lambda kv: kv[1]):
        out.setdefault(int(page), name)
    return out


def defence_tower(loadout: Sequence[str], gd: Any = None) -> str | None:
    """The cheapest loadout tower that pops bloons (``gd``'s base cost; no ``gd`` / no price: loadout order)."""
    cands = [(i, t) for i, t in enumerate(loadout) if t not in NON_DEFENCE]
    if not cands:
        return None

    def price(it: tuple[int, str]) -> tuple[float, int]:
        try:
            return float(gd.towers[it[1]].base_cost), it[0]
        except (AttributeError, KeyError, TypeError, ValueError):
            return math.inf, it[0]

    return min(cands, key=price)[1] if gd is not None else cands[0][1]


def build_schedule(loadout: Sequence[str], kinds: Iterable[str] = KINDS, *,
                   offers: Sequence[Mapping[str, float]] | None = None,
                   send_sets: Mapping[int, str] | None = None, gd: Any = None) -> list[Item]:
    """The scripted actions for ``loadout`` in the planned order (module docstring), restricted to ``kinds``.
    ``gd``: game data, for the cheapest defence tower."""
    want = set(kinds)
    bad = sorted(want - set(KINDS))
    if bad:
        raise ValueError(f"unknown kinds {bad}: one of {list(KINDS)}")
    if offers is None:
        offers = income_boost_offers()[0]
    if send_sets is None:
        send_sets = send_sets_by_page()
    head = defence_tower(loadout, gd)
    places = [Item("place", f"PlaceTower {t}", {"tower": t, "index": i}) for i, t in enumerate(loadout)]
    lead = [Item(p.kind, p.label, p.params, defence=True) for p in places if p.params["tower"] == head][:1]
    rest = [p for p in places if not lead or p.params["index"] != lead[0].params["index"]]
    rest.sort(key=lambda p: (p.params["tower"] != "BananaFarm", p.params["index"]))
    by: dict[str, list[Item]] = {
        "place": lead + rest,
        "upgrade": [Item("upgrade", f"UpgradeTower path {p + 1} on the first tower", {"path": p}) for p in (0, 1)],
        "sell": [Item("sell", "SellTower on the last tower")],
        "collect": [Item("collect", "CollectAt the first banana of our field")],
        "boost": [Item("boost", f"IncomeBoost +{o['boost']:g} for ${o['cost']:g} (income_boost:{i})",
                       {"index": i, "cost": float(o["cost"]), "boost": float(o["boost"])})
                  for i, o in enumerate(offers)],
        "send": [Item("send", f"SendBloons {send_sets[p]} (send panel page {p})", {"bloonset": send_sets[p],
                                                                                   "page": p})
                 for p in (0, 1) if p in send_sets],
        "toggle": [Item("toggle", f"toggle {k} (SendBloons {send_sets.get(0, 'RedGroup1')} with {k})",
                        {"key": k, "bloonset": send_sets.get(0, "RedGroup1")}) for k in ("camo", "regrow")],
        "ability": [Item("ability", "UseAbility on the first tower with an ability")],
        "power": [Item("power", "ActivatePower power:0")],
        "target": [Item("target", "SetTargeting next mode on the first tower that targets")],
    }
    by = {k: (v if k in want else []) for k, v in by.items()}
    defended = bool(by["place"]) and by["place"][0].defence

    def head_item(it: Item) -> Item:
        return Item(it.kind, it.label, it.params, defence=defended)

    first_places, later_places = (by["place"][:1], by["place"][1:]) if defended else (by["place"], [])
    # bench_3: the +70 / +700 waits ran out the match before collect / sell (still unproven) ever ran: those two
    # come right after the placements, before the second upgrade and the boosts
    return (first_places + [head_item(i) for i in by["target"]] + [head_item(i) for i in by["upgrade"][:1]]
            + by["power"] + later_places + by["collect"] + by["sell"] + by["upgrade"][1:] + by["boost"]
            + by["send"] + by["toggle"] + by["ability"])


def parse_kinds(s: str) -> tuple[str, ...]:
    ks = tuple(k.strip() for k in str(s).split(",") if k.strip())
    bad = [k for k in ks if k not in KINDS]
    if bad:
        raise argparse.ArgumentTypeError(f"unknown kinds {bad}: one of {','.join(KINDS)}")
    return ks


# ------------------------------------------------------------------------------------------------------------------
# bananas in the raw frame
# ------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Pickup:
    ptr: int
    x: float
    y: float
    dead: bool
    elapsed: float | None = None
    lifetime: float | None = None


@dataclass(frozen=True)
class PickupRead:
    pickups: tuple[Pickup, ...] = ()
    #: cursor pulls (``CCollectCollectableTask`` without an owner tower) in the frame
    pulls: int = 0

    def alive(self) -> list[Pickup]:
        return [p for p in self.pickups if not p.dead]


class ClassTable:
    """vtable -> C++ class name: the importer's table, refreshed from the growing trace file
    (``trace.reader.Trace.classes``, a metadata scan) when a vtable is unknown, at most every ``every_s``."""

    def __init__(self, initial: Mapping[int, str] | None = None, path: str | Path | None = None, *,
                 every_s: float = 5.0, clock: Callable[[], float] = time.monotonic) -> None:
        self.table: dict[int, str] = dict(initial or {})
        self.path = Path(path) if path else None
        self.every_s = float(every_s)
        self.clock = clock
        self._last = -math.inf
        self.refreshes = 0

    def names(self, vtables: Iterable[int]) -> dict[int, str]:
        vts = set(int(v) for v in vtables)
        if self.path is not None and (vts - set(self.table)) and self.clock() - self._last >= self.every_s:
            self._last = self.clock()
            try:
                from bloonsim.trace.reader import Trace

                self.table.update(Trace.open(self.path).classes)
                self.refreshes += 1
            except Exception:  # noqa: BLE001 - a trace being written: the next refresh
                pass
        return self.table


def read_pickups(snapshot: Any, slot: int, classes: ClassTable | Mapping[int, str],
                 xy: Callable[[int, float, float], tuple[float, float]] | None = None) -> PickupRead:
    """Our field's pickups (``CCollectableTask``) and cursor pulls in ``snapshot`` (a ``LiveSnapshot``)."""
    frame = getattr(snapshot, "frame", None)
    fr = frame(int(slot)) if callable(frame) else None
    tasks = list(getattr(fr, "tasks", None) or ())
    if not tasks:
        return PickupRead()
    table = classes.names(int(k["vtable"]) for k in tasks) if isinstance(classes, ClassTable) else classes
    out, pulls = [], 0
    for k in tasks:
        name = str(table.get(int(k["vtable"]), ""))
        if name.endswith("CCollectCollectableTask"):
            pulls += int(not k.get("owner_tower_id"))
        elif name.endswith("CCollectableTask"):
            x, y = float(k["x"]), float(k["y"])
            if xy is not None:
                x, y = (float(v) for v in xy(int(slot), x, y))
            out.append(Pickup(int(k["ptr"]), x, y, bool(k.get("dead")), _num(k.get("elapsed")),
                              _num(k.get("lifetime"))))
    return PickupRead(tuple(out), pulls)


def _num(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if f != f else f


# ------------------------------------------------------------------------------------------------------------------
# the planner
# ------------------------------------------------------------------------------------------------------------------
@dataclass
class BenchPlanner(MemoryActionPlanner):
    """``MemoryActionPlanner`` plus :class:`IncomeBoost` (a click on ``income_boost:<i>``, verified by the income),
    :class:`Deselect` and a memory check for ``CollectAt`` (``pickups(estimate) -> PickupRead``: the frame's
    pickups; the target pickup's record gone or dead)."""

    pickups: Callable[[Any], PickupRead] | None = None

    def plan(self, action: Any, est: Any) -> list[Step]:
        if isinstance(action, Deselect):
            return list(self._deselect())
        if isinstance(action, IncomeBoost):
            steps = [Step("click", self.button_pt(f"income_boost:{int(action.index)}"),
                          note=f"income boost +{action.boost:g}"), Step("wait", seconds=self.timing.after_click)]
            chk = self.memory_check(action, est)
            return steps + [Step("verify", note=chk.note, timeout=self.verify_timeout_s, check=chk)]
        return list(super().plan(action, est))

    def memory_check(self, action: Any, est: Any, *, asked: tuple[float, float] | None = None) -> MemCheck | None:
        obs = est.observation
        t0 = int(obs.tick)
        if isinstance(action, IncomeBoost):
            inc0, cash0, boost, cost = obs.me.income, obs.me.cash, float(action.boost), float(action.cost)
            chk = MemCheck("boost", f"income +{boost:g} (cash -{cost:g})", t0)

            def f_boost(e: Any) -> bool:
                o = e.observation
                inc = o.me.income
                if inc is None or inc0 is None or float(inc) + 1e-6 < float(inc0) + 0.999 * boost:
                    return False
                chk.info = {"income_before": inc0, "income_after": inc, "cash_before": cash0, "cash_after": o.me.cash,
                            "boost": boost, "cost": cost}
                return True

            chk._frame = f_boost
            return chk
        if isinstance(action, CollectAt):
            return collect_check(self.pickups, action, est)
        if isinstance(action, Deselect):
            return None
        return super().memory_check(action, est, asked=asked)


def collect_check(pickups: Callable[[Any], PickupRead] | None, action: Any, est: Any) -> MemCheck | None:
    """The bench's ``CollectAt`` memory check (``pickups(estimate) -> PickupRead``: the frame's pickups): the target
    pickup's record gone or dead (an expiry without a cursor pull is a mismatch); None without ``pickups``."""
    if pickups is None:
        return None
    obs = est.observation
    t0 = int(obs.tick)
    read = pickups(est)
    near = sorted((math.hypot(p.x - action.x, p.y - action.y), p.ptr, p) for p in read.alive())
    if not near or near[0][0] > COLLECT_RADIUS:
        raise PlanError(f"no banana within {COLLECT_RADIUS:g} of {action.x:.1f},{action.y:.1f} at tick {t0}")
    target = near[0][2]
    cash0 = obs.me.cash
    chk = MemCheck("collect", f"pickup {target.ptr:#x} at {target.x:.1f},{target.y:.1f} gone", t0)
    seen = {"pulls": 0, "last": target}

    def f_collect(e: Any) -> bool:
        cur = pickups(e)
        seen["pulls"] += cur.pulls
        mine = next((p for p in cur.pickups if p.ptr == target.ptr), None)
        if mine is not None and not mine.dead:
            seen["last"] = mine
            return False
        last = seen["last"]
        chk.info = {"pickup_ptr": f"{target.ptr:#x}", "x": round(target.x, 2), "y": round(target.y, 2),
                    "record": "dead" if mine is not None else "gone", "cursor_pulls": seen["pulls"],
                    "cash_before": cash0, "cash_after": e.observation.me.cash,
                    "elapsed": last.elapsed, "lifetime": last.lifetime}
        if (seen["pulls"] == 0 and last.lifetime and last.elapsed is not None
                and last.elapsed >= last.lifetime - 0.25):
            chk.mismatch = (f"the pickup expired (elapsed {last.elapsed:.2f} of {last.lifetime:.2f} s, no "
                            f"cursor pull): not a collection")
        return True

    chk._frame = f_collect
    return chk


def ui_action(action: Any) -> Any:
    """``--ui``: the bench's :class:`IncomeBoost` as ``enact_ui.IncomeBoost`` (the button located by its index in
    the tree); every other action unchanged."""
    if isinstance(action, IncomeBoost):
        from bloonsim.live.enact_ui import IncomeBoost as UIIncomeBoost

        return UIIncomeBoost(int(action.index))
    return action


def with_collect_check(planner: Any, pickups: Callable[[Any], PickupRead] | None) -> Any:
    """``--ui``: the UI planner's memory checks plus the bench's :func:`collect_check` for ``CollectAt`` (the enactor
    builds its own planner: the check is set on the instance)."""
    inner = planner.memory_check

    def memory_check(action: Any, est: Any, *, asked: tuple[float, float] | None = None) -> MemCheck | None:
        if isinstance(action, CollectAt) and pickups is not None:
            return collect_check(pickups, action, est)
        return inner(action, est, asked=asked)

    planner.memory_check = memory_check
    return planner


# ------------------------------------------------------------------------------------------------------------------
# input recording (window points)
# ------------------------------------------------------------------------------------------------------------------
class InputRecorder:
    """The actuator's backend recorded: every event in window points (``window()``: the calibration's
    ``WindowInfo``; the screen point minus the window origin, as ``live.run.WindowInput`` sends it)."""

    def __init__(self, inner: Any, window: Callable[[], Any] | None, clock: Callable[[], float]) -> None:
        self.inner = inner
        self.window = window
        self.clock = clock
        self.events: list[dict[str, Any]] = []

    def _w(self, kind: str, x: float | None = None, y: float | None = None, key: str | None = None) -> None:
        ev: dict[str, Any] = {"t": round(float(self.clock()), 6), "kind": kind}
        if x is not None:
            w = self.window() if self.window is not None else None
            ox, oy = (float(getattr(w, "x_pt", 0.0) or 0.0), float(getattr(w, "y_pt", 0.0) or 0.0))
            ev.update(x=round(float(x) - ox, 1), y=round(float(y) - oy, 1))
        if key is not None:
            ev["key"] = key
        self.events.append(ev)

    def move(self, x: float, y: float) -> None:
        self.inner.move(x, y)
        self._w("move", x, y)

    def click(self, x: float, y: float, button: str = "left") -> None:
        self.inner.click(x, y, button)
        self._w("click", x, y)

    def down(self, x: float, y: float) -> None:
        self.inner.down(x, y)
        self._w("down", x, y)

    def up(self, x: float, y: float) -> None:
        self.inner.up(x, y)
        self._w("up", x, y)

    def key(self, name: str) -> None:
        self.inner.key(name)
        self._w("key", key=name)

    def sleep(self, seconds: float) -> None:
        self.inner.sleep(seconds)


class _DryInputRecorder(InputRecorder, DryRunBackend):
    """The dry run's recorder (``ScreenActuator(dry_run=True)`` needs a ``DryRunBackend``)."""

    def __init__(self, inner: Any, window: Callable[[], Any] | None, clock: Callable[[], float]) -> None:
        InputRecorder.__init__(self, inner, window, clock)
        self.log = getattr(inner, "log", [])
        self.echo = False


def recording_backend(inner: Any, window: Callable[[], Any] | None, clock: Callable[[], float]) -> InputRecorder:
    cls = _DryInputRecorder if isinstance(inner, DryRunBackend) else InputRecorder
    return cls(inner, window, clock)


# ------------------------------------------------------------------------------------------------------------------
# the bench
# ------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Wait:
    """The precondition is not met yet (waited for until the item's window ends)."""

    reason: str
    verdict: str = UNAVAILABLE


@dataclass(frozen=True)
class Verdict:
    """The item ends without an action."""

    verdict: str
    reason: str


@dataclass
class BenchConfig:
    cash_wait_s: float = 120.0
    collect_wait_s: float = 90.0
    boost_wait_s: float = 30.0
    power_wait_s: float = 60.0
    #: an action's verdict: the actuator's ticket must finish within this long after the submit
    ticket_timeout_s: float = 15.0
    #: the whole bench (the items left are "not run")
    max_s: float = 900.0
    step_timeout_s: float = 0.5
    #: the match mode (the guard's: "Training" in practice) and whether it has a send panel (None: from the mode
    #: and the memscreen classes)
    mode: str | None = "Training"
    send_panel: bool | None = None
    #: the cash wait services the collect row and the Income Boost buttons up to this cost (module docstring)
    interleave: bool = True
    interleave_boost_max_cost: float = 300.0
    #: the lives guard: below this many lives one more defence-head tower, at most ``max_guards`` times
    guard_lives: float = 60.0
    max_guards: int = 2
    #: a cash refusal from the actuator (module docstring): back to the cash wait at most this many times per item
    cash_refusal_retries: int = 2


#: the kinds whose precondition is the cash wait (:meth:`Bench.resolve`)
CASH_KINDS = ("place", "defence", "upgrade", "boost")


@dataclass
class _Cur:
    n: int
    item: Item
    t_begin: float
    action: Any = None
    target: str = ""
    ticket: Any = None
    t_submit: float | None = None
    rec_i: int = 0
    #: the ticket in flight is the deselect cleanup; ``cleaned``: one cleanup per item at most
    cleanup: bool = False
    cleaned: bool = False
    screen_before: list[str] | None = None
    last_wait: Wait | None = None
    #: the item's place in the schedule (an item put back returns there; -1: a lives-guard row)
    pos: int = 0
    #: run inside another item's cash wait: that item's label
    during: str | None = None
    #: the actuator's cash refusals that sent the item back to its cash wait (their reasons)
    cash_refusals: list[str] = field(default_factory=list)


class Bench:
    """Runs the schedule on a live feed through an actuator (``submit`` / ``observe`` / ``rows`` /
    ``idle`` / ``disarm`` / ``close``: ``live.actuate.ScreenActuator`` or a test's fake), one item at a time.

    ``gd``: game data (prices, targeting, powers); ``slot``: ours; ``spot(obs, tower) -> (x, y) | None``;
    ``pickups(stamped) -> PickupRead``; ``track_point(obs) -> (x, y) | None``; ``screen() -> practice.ScreenRead |
    None`` (the memscreen segment); ``recorder``: the :class:`InputRecorder` the clicks are read from;
    ``on_row(row)``: called after each row (the files are rewritten)."""

    def __init__(self, schedule: Sequence[Item], actuator: Any, *, gd: Any, slot: int, clock: Callable[[], float],
                 spot: Callable[[Any, str], tuple[float, float] | None] | None = None,
                 pickups: Callable[[Any], PickupRead] | None = None,
                 track_point: Callable[[Any], tuple[float, float] | None] | None = None,
                 screen: Callable[[], Any] | None = None, recorder: InputRecorder | None = None,
                 cfg: BenchConfig | None = None, out: Callable[[str], None] | None = None,
                 on_row: Callable[[dict[str, Any]], None] | None = None, ui: bool = False) -> None:
        #: ``--ui``: the actuator is ``enact_ui.UIEnactor``'s (its guard closes a panel left open: no Deselect
        #: cleanup row; the Income Boost buttons as ``enact_ui.IncomeBoost``)
        self.ui = bool(ui)
        self.schedule = list(schedule)
        self.act = actuator
        self.gd = gd
        self.slot = int(slot)
        self.clock = clock
        self.spot = spot
        self.pickups = pickups
        self.track_point = track_point
        self.screen = screen
        self.recorder = recorder
        self.cfg = cfg or BenchConfig()
        self.out = out or (lambda s: None)
        self.on_row = on_row
        self.rows: list[dict[str, Any]] = []
        #: (tower id, type) of the towers the bench's place rows placed and memory confirmed, in order
        self.placed: list[tuple[int, str]] = []
        #: the same for the lives guard's defence rows (never upgraded, retargeted or sold)
        self.guard_placed: list[tuple[int, str]] = []
        self.sold: set[int] = set()
        self.screen_at_start: list[str] | None = None
        self.t0: float | None = None
        self.ended: str | None = None
        #: the defence head's tower (the lives guard places more of it); None: no guard
        self.defence_tower: str | None = next((str(i.params["tower"]) for i in self.schedule
                                               if i.kind == "place" and i.defence), None)
        self.guards = 0
        #: the items not started yet, (schedule position, item), in order
        self._todo: list[tuple[int, Item]] = list(enumerate(self.schedule))
        self._cur: _Cur | None = None
        #: an interleaved item (collect / boost) running inside the current item's cash wait
        self._side: _Cur | None = None
        self._ids = 0
        self._row_n = 0
        self._lives: float | None = None
        self._guard_lives = math.inf
        self._last_st: Any = None

    @property
    def dry_run(self) -> bool:
        return bool(getattr(self.act, "dry_run", False))

    def planned_order(self) -> list[str]:
        """The schedule as ``bench.md``'s header prints it."""
        out = []
        for k, it in enumerate(self.schedule, 1):
            note = " [defence head]" if it.defence else ""
            if it.kind == "collect":
                note = " [as soon as a farm stands and a banana appears, inside any cash wait; else here]"
            elif (it.kind == "boost" and self.cfg.interleave
                  and float(it.params.get("cost", math.inf)) <= self.cfg.interleave_boost_max_cost):
                note = " [also inside a cash wait once affordable, not the defence head's]"
            out.append(f"{k}. {it.label}{note}")
        if self.defence_tower is not None and self.cfg.max_guards > 0:
            out.append(f"lives guard: below {self.cfg.guard_lives:g} lives one more {self.defence_tower} at the next "
                       f"book spot before going on (a defence row), at most {self.cfg.max_guards}")
        return out

    # ---- the loop ----
    def run(self, feed: Any) -> list[dict[str, Any]]:
        """Step ``feed`` (``live.run.RunFeed``: ``step`` / ``done`` / ``ended``) until the schedule is through, the
        feed is done or ``max_s`` passed; every frame goes to the actuator first. Returns the rows."""
        self.t0 = self.clock()
        self.screen_at_start = self._classes()
        try:
            while self._todo or self._cur is not None or self._side is not None:
                if getattr(feed, "done", False):
                    self.ended = str(getattr(feed, "ended", None) or "feed done")
                    break
                if self.clock() - self.t0 > self.cfg.max_s:
                    self.ended = f"bench time cap {self.cfg.max_s:g} s"
                    break
                try:
                    st = feed.step(timeout=self.cfg.step_timeout_s)
                except TimeoutError:
                    self._poll()  # no frame: a detached verification's window still ends on the clock
                    continue
                self.act.observe(st)
                self._last_st = st
                self.tick(st)
            else:
                self.ended = "schedule done"
        finally:
            self._finish_open()
        return self.rows

    def _finish_open(self) -> None:
        """The run ended: the open item gets its verdict if the actuator has it, the rest are "not run"."""
        why = self.ended or "the run stopped"
        for cur in (self._side, self._cur):
            if cur is None:
                continue
            if cur.ticket is not None:
                self._poll()
            row = self._actuator_row(cur.ticket) if cur.ticket is not None else None
            if row is not None and not cur.cleanup:
                self._judge(cur, row, final=True)
            else:
                self._done(cur, NOT_RUN if cur.ticket is None or cur.cleanup else FAILED,
                           f"the run ended ({why}) before " + ("its verdict" if cur.ticket is not None
                                                               and not cur.cleanup else "the action"))
        self._side = self._cur = None
        while self._todo:
            pos, item = self._todo.pop(0)
            self._done(self._start(pos, item, self.clock(), quiet=True), NOT_RUN, f"the run ended ({why})")

    def _start(self, pos: int, item: Item, now: float, *, during: _Cur | None = None, quiet: bool = False) -> _Cur:
        self._ids += 1
        cur = _Cur(self._ids, item, now, pos=pos, during=None if during is None else during.item.label)
        if not quiet:
            self.out(f"bench {cur.n}: {item.label}" + (f" (inside the wait of: {during.item.label})"
                                                         if during is not None else ""))
        return cur

    def _put_back(self, cur: _Cur) -> None:
        """An item that has not sent its action returns to its place in the schedule (it restarts later)."""
        if cur.pos >= 0:
            bisect.insort(self._todo, (cur.pos, cur.item), key=lambda pi: pi[0])

    def tick(self, st: Any) -> None:
        """One frame: a ticket in flight first (the interleaved one, then the current one); the lives guard; then
        the current item (started from the schedule if none): submit its action once its precondition holds, else,
        while it waits, an interleaved row whose action is possible now."""
        now = self.clock()
        self._lives = _num(getattr(getattr(st.observation, "me", None), "lives", None))
        for c in (self._side, self._cur):
            if c is not None and c.ticket is not None:
                self._ticket(c, now)
                return
        if self._side is not None:  # its panel cleanup is done: its action now
            self._advance(self._side, st, now)
            return
        self._guard(now)
        if self._cur is None:
            if not self._todo:
                return
            pos, item = self._todo.pop(0)
            self._cur = self._start(pos, item, now)
        self._advance(self._cur, st, now)

    def _ticket(self, cur: _Cur, now: float) -> None:
        row = self._actuator_row(cur.ticket)
        if row is not None:
            if cur.cleanup:
                self._cleanup_row(cur, row)
                cur.ticket, cur.cleanup = None, False
                return
            self._judge(cur, row)
        elif now - (cur.t_submit or now) > self.cfg.ticket_timeout_s:
            if cur.cleanup:
                cur.ticket, cur.cleanup = None, False
                self.out(f"bench {cur.n}: the deselect cleanup gave no result")
                return
            self._done(cur, FAILED, f"the actuator gave no result within {self.cfg.ticket_timeout_s:g} s")

    def _advance(self, cur: _Cur, st: Any, now: float) -> None:
        side = cur is self._side
        try:
            r = self.resolve(cur.item, st)
        except Exception as e:  # noqa: BLE001 - a bench bug on one item: recorded, the bench goes on
            self._done(cur, FAILED, f"error: {type(e).__name__}: {e}")
            return
        if isinstance(r, Verdict):
            self._done(cur, r.verdict, r.reason)
            return
        if isinstance(r, Wait):
            if side:  # the chance passed during its panel cleanup: back to its place
                self._side = None
                self._put_back(cur)
                return
            cur.last_wait = r
            window = self._window(cur.item.kind)
            if now - cur.t_begin >= window:
                self._done(cur, r.verdict, f"{r.reason} (waited {window:g} s)")
                return
            self._interleave(cur, st, now)
            return
        action, target = r
        if not self.dry_run and not self.ui and not cur.cleaned and self._panel_open():
            cur.cleanup = cur.cleaned = True
            self._submit(cur, Deselect(), st)
            return
        cur.cleanup = False
        cur.action, cur.target = action, target
        cur.screen_before = self._classes()
        self._submit(cur, action, st)

    def _interleavable(self, item: Item, waiting: _Cur) -> bool:
        if not self.cfg.interleave:
            return False
        if item.kind == "collect":
            return True
        return (item.kind == "boost" and not waiting.item.defence
                and float(item.params.get("cost", math.inf)) <= self.cfg.interleave_boost_max_cost)

    def _interleave(self, waiting: _Cur, st: Any, now: float) -> None:
        """The cash wait's loop: the first collect / cheap boost row whose action is possible now runs at once."""
        for k, (pos, item) in enumerate(self._todo):
            if not self._interleavable(item, waiting):
                continue
            try:
                r = self.resolve(item, st)
            except Exception:  # noqa: BLE001 - it gets its own verdict in its slot
                continue
            if not isinstance(r, tuple):
                continue
            del self._todo[k]
            self._side = self._start(pos, item, now, during=waiting)
            self._advance(self._side, st, now)
            return

    def _guard(self, now: float) -> None:
        """The lives guard: lives below ``guard_lives`` (and below the lives at the last guard row's end) while rows
        remain: a defence row runs now; the waiting item goes back to its place."""
        lives, cur = self._lives, self._cur
        if (self.defence_tower is None or self.guards >= self.cfg.max_guards or lives is None
                or lives >= self.cfg.guard_lives or lives >= self._guard_lives):
            return
        if not self._todo and cur is None:
            return
        if cur is not None and cur.item.defence and cur.item.kind in ("place", "defence"):
            return  # a defence placement is already the next action
        self.guards += 1
        self._guard_lives = lives
        if cur is not None:
            self._put_back(cur)
        tower = self.defence_tower
        item = Item("defence", f"PlaceTower {tower} (lives guard {self.guards}: lives {lives:g} < "
                               f"{self.cfg.guard_lives:g})", {"tower": tower, "guard": self.guards}, defence=True)
        self._cur = self._start(-1, item, now)

    def _submit(self, cur: _Cur, action: Any, st: Any) -> None:
        cur.rec_i = len(self.recorder.events) if self.recorder is not None else 0
        cur.t_submit = self.clock()
        if self.ui:
            action = ui_action(action)
        try:
            t = self.act.submit(action, decision=cur.n, tick=int(st.observation.tick), early=False)
        except Exception as e:  # noqa: BLE001 - recorded, the bench goes on
            if cur.cleanup:
                cur.cleanup = False
                self.out(f"bench {cur.n}: cleanup failed: {type(e).__name__}: {e}")
                return
            self._done(cur, FAILED, f"error: submit raised {type(e).__name__}: {e}")
            return
        if t is None:  # refused at submit (a pending layout button, disarmed): the row is the actuator's last
            row = self.act.rows[-1] if getattr(self.act, "rows", None) else {"ok": False, "reason": "refused"}
            if cur.cleanup:
                cur.cleanup = False
                return
            self._judge(cur, row)
            return
        cur.ticket = t

    def _window(self, kind: str) -> float:
        c = self.cfg
        return {"place": c.cash_wait_s, "defence": c.cash_wait_s, "upgrade": c.cash_wait_s,
                "collect": c.collect_wait_s, "boost": c.boost_wait_s, "power": c.power_wait_s}.get(kind, 0.0)

    # ---- preconditions -> actions ----
    def _own(self, obs: Any) -> list[Any]:
        return list(getattr(obs.my_board, "towers", None) or ())

    def _alive_placed(self, obs: Any) -> list[tuple[Any, str]]:
        own = {int(t.id): t for t in self._own(obs)}
        return [(own[i], name) for i, name in self.placed if i in own and i not in self.sold]

    def _price(self, base: float) -> float:
        return float(base) * float(getattr(self.gd.rules, "price_modifier", 1.0) or 1.0)

    @staticmethod
    def _cash(obs: Any) -> float:
        return float(obs.me.cash or 0.0)

    def send_panel(self) -> tuple[bool, str]:
        """Whether this match has a send panel, and why not."""
        if self.cfg.send_panel is not None:
            return bool(self.cfg.send_panel), "no send panel (configured)"
        cls = self.screen_at_start or []
        if self.cfg.mode == "Training" or INCOME_PANEL in cls:
            seen = f"memscreen shows {INCOME_PANEL}" if INCOME_PANEL in cls else f"mode {self.cfg.mode}"
            return False, (f"unavailable in practice ({seen}): offline Training has no opponent field and the "
                           f"Income Boost panel stands where the arena has the send panel (a click on a send cell "
                           f"would hit an Income Boost button)")
        return True, ""

    def resolve(self, item: Item, st: Any) -> Any:
        """``(action, target text)``, a :class:`Wait` or a :class:`Verdict` for ``item`` on frame ``st``."""
        obs = st.observation
        kind, p = item.kind, item.params
        if kind in ("place", "defence"):
            tower = str(p["tower"])
            lo = tuple(obs.me.loadout_towers or ())
            if lo and tower not in lo:
                return Verdict(UNAVAILABLE, f"{tower} is not in the match's loadout {list(lo)}")
            cost = self._price(self.gd.towers[tower].base_cost)
            if self._cash(obs) < cost:
                return Wait(f"cash {self._cash(obs):.0f} < {tower} price {cost:.0f}")
            xy = self.spot(obs, tower) if self.spot is not None else None
            if xy is None:
                return Wait(f"no legal spot for {tower} on our side")
            return PlaceTower(tower, float(xy[0]), float(xy[1])), f"{tower} at {xy[0]:.1f},{xy[1]:.1f}"
        if kind == "upgrade":
            alive = self._alive_placed(obs)
            if not alive:
                return Verdict(SKIPPED, "no tower the bench placed is on the board (no place row landed)")
            tv, name = alive[0]
            path = int(p["path"])
            prices = self.gd.towers[tv.type_name].upgrade_prices[path]
            tier = (int(tv.p1), int(tv.p2))[path]
            if tier >= len(prices):
                return Verdict(UNAVAILABLE, f"{name} path {path + 1} is maxed")
            cost = self._price(prices[tier])
            if self._cash(obs) < cost:
                return Wait(f"cash {self._cash(obs):.0f} < {name} path {path + 1} tier {tier + 1} price {cost:.0f}")
            return UpgradeTower(int(tv.id), path), f"{name} #{tv.id} path {path + 1} -> tier {tier + 1}"
        if kind == "sell":
            alive = self._alive_placed(obs)
            if not alive:
                return Verdict(SKIPPED, "no tower the bench placed is on the board")
            tv, name = alive[-1]
            return SellTower(int(tv.id)), f"{name} #{tv.id} (sell value {tv.sell_value})"
        if kind == "collect":
            if not any(t.type_name == "BananaFarm" for t in self._own(obs)):
                return Verdict(SKIPPED, "no BananaFarm on our board")
            read = self.pickups(st) if self.pickups is not None else PickupRead()
            alive = read.alive()
            if not alive:
                return Wait("no banana on our field yet (frame task records)", SKIPPED)
            b = alive[0]
            return CollectAt(float(b.x), float(b.y)), f"banana {b.ptr:#x} at {b.x:.1f},{b.y:.1f}"
        if kind == "boost":
            cls = self._classes() or self.screen_at_start or []
            if cls and INCOME_PANEL not in cls and self.cfg.mode != "Training":
                return Verdict(UNAVAILABLE, f"no Income Boost panel ({INCOME_PANEL} not in the memscreen classes)")
            cost, boost, i = float(p["cost"]), float(p["boost"]), int(p["index"])
            if self._cash(obs) < cost:
                return Wait(f"cash {self._cash(obs):.0f} < the +{boost:g} button's cost {cost:.0f}")
            return IncomeBoost(i, cost, boost), f"income_boost:{i} (+{boost:g} for ${cost:g})"
        if kind in ("send", "toggle"):
            ok, why = self.send_panel()
            if not ok:
                return Verdict(UNAVAILABLE, why)
            bs = str(p["bloonset"])
            if kind == "send":
                return SendBloons(bs), f"{bs} (page {p.get('page', 0)})"
            key = str(p["key"])
            return SendBloons(bs, camo=key == "camo", regrow=key == "regrow"), f"{bs} with {key}"
        if kind == "ability":
            tv = next((t for t in self._own(obs) if t.ability_ready), None)
            if tv is None:
                return Verdict(SKIPPED, "no own tower with an ability")
            return UseAbility(int(tv.id)), f"{tv.type_name} #{tv.id}"
        if kind == "power":
            pws = tuple(obs.me.powers or ())
            if not pws:
                return Verdict(UNAVAILABLE, "no power in the match's loadout")
            name = pws[0].power
            why = power_refusal(obs, name)
            if why == RejectReason.POWER_NOT_READY:
                return Wait(f"{name} not ready (ready in {float(pws[0].ready_in):.1f} s)")
            if why is not None:
                return Verdict(UNAVAILABLE, f"{name}: {why.value}")
            pd = self.gd.powers.get(name) if hasattr(self.gd.powers, "get") else None
            mode = getattr(pd, "placement_mode", "InstantUse")
            if mode == "TargetTower":
                own = self._own(obs)
                if not own:
                    return Wait(f"{name} needs a target tower")
                return ActivatePower(name, target_tower_id=int(own[0].id)), f"{name} on #{own[0].id}"
            if mode == "Tower":
                xy = self.track_point(obs) if self.track_point is not None else None
                if xy is None:
                    return Verdict(UNAVAILABLE, f"{name} needs a track point (none found)")
                return ActivatePower(name, float(xy[0]), float(xy[1])), f"{name} at {xy[0]:.1f},{xy[1]:.1f}"
            return ActivatePower(name), f"{name} (power:0, {mode})"
        if kind == "target":
            for tv, name in self._alive_placed(obs):
                td = self.gd.towers[tv.type_name]
                if getattr(td, "targeting_mode", None) is None:
                    continue
                mode = self._next_mode(tv)
                if mode is None:
                    continue
                return SetTargeting(int(tv.id), mode), f"{name} #{tv.id} {tv.targeting} -> {mode}"
            return Verdict(SKIPPED, "no tower the bench placed has targeting (a farm has none)")
        return Verdict(FAILED, f"unknown kind {kind}")

    def _next_mode(self, tv: Any) -> str | None:
        from bloonsim.ui.catalog import DEFAULT_CYCLE_MODES

        modes = list(DEFAULT_CYCLE_MODES)
        for m in self.gd.towers[tv.type_name].available_target_modes or ():
            if m not in modes:
                modes.append(m)
        cur = tv.targeting if tv.targeting in modes else modes[0]
        return modes[(modes.index(cur) + 1) % len(modes)] if len(modes) > 1 else None

    # ---- verdicts ----
    def _poll(self) -> None:
        """The actuator closes the detached verifications whose window passed without a frame (``poll``; an
        actuator without it: nothing)."""
        poll = getattr(self.act, "poll", None)
        if poll is None:
            return
        try:
            poll()
        except Exception as e:  # noqa: BLE001 - recorded, the bench goes on
            self.out(f"bench: actuator poll failed: {type(e).__name__}: {e}")

    def _actuator_row(self, ticket: Any) -> dict[str, Any] | None:
        seq = getattr(ticket, "seq", None)
        for r in reversed(list(getattr(self.act, "rows", None) or ())):
            if r.get("seq") == seq:
                return r
        return None

    def _cash_refused(self, cur: _Cur, row: Mapping[str, Any]) -> bool:
        """The actuator refused on cash although the frame's memory covered the price (a newer frame at plan time:
        ``rejected insufficient_cash``; the ``--ui`` panel: ``... unaffordable ...``): the item goes back to its cash
        wait (inside its window, at most ``cash_refusal_retries`` times). True: handled, no verdict yet."""
        if cur.item.kind not in CASH_KINDS or cur.cleanup or self.dry_run or row.get("ok"):
            return False
        reason = str(row.get("reason") or "")
        rej = str(row.get("rejected") or "")
        if rej != RejectReason.INSUFFICIENT_CASH.value and " unaffordable" not in reason:
            return False
        if len(cur.cash_refusals) >= self.cfg.cash_refusal_retries:
            return False
        if self.clock() - cur.t_begin >= self._window(cur.item.kind):
            return False
        cur.cash_refusals.append(reason)
        cur.ticket = cur.t_submit = cur.action = None
        cur.target = ""
        cur.last_wait = Wait(f"the game refused on cash: {reason}")
        self.out(f"bench {cur.n}: cash refusal ({reason}): back to the cash wait")
        return True

    def _judge(self, cur: _Cur, row: Mapping[str, Any], *, final: bool = False) -> None:
        if not final and self._cash_refused(cur, row):
            return
        reason = str(row.get("reason") or "")
        eff = row.get("effect") or None
        if reason.startswith("pending:"):
            verdict, why = UNAVAILABLE, reason[len("pending: "):]
        elif row.get("rejected"):
            verdict, why = UNAVAILABLE, reason
        elif row.get("plan_error"):
            verdict = UNAVAILABLE if "is pending" in reason else FAILED
            why = reason
        elif row.get("dry_run") or self.dry_run:
            verdict, why = DRY_RUN, "dry run: no input reached the game (the verifier is not judged)"
        elif row.get("ok") and eff:
            verdict, why = LANDED, ""
        elif row.get("ok"):
            verdict, why = FAILED, reason or "no memory evidence"
        else:
            verdict, why = FAILED, reason or "not verified"
        if verdict == LANDED:
            self._note_effect(cur, eff)
        self._done(cur, verdict, why, row=row)

    def _note_effect(self, cur: _Cur, eff: Mapping[str, Any]) -> None:
        kind = cur.item.kind
        if kind in ("place", "defence") and eff.get("tower_id") is not None:
            (self.placed if kind == "place" else self.guard_placed).append(
                (int(eff["tower_id"]), str(eff.get("type") or cur.item.params.get("tower"))))
        elif kind == "sell" and eff.get("tower_id") is not None:
            self.sold.add(int(eff["tower_id"]))

    def _cleanup_row(self, cur: _Cur, row: Mapping[str, Any]) -> None:
        self._emit({"n": None, "kind": "cleanup", "item": f"deselect before {cur.item.label}", "action": "Deselect()",
                    "target": f"{TOWER_PANEL} open", "clicks": self._clicks(cur), "verdict": CLEANUP,
                    "reason": str(row.get("reason") or ""), "t_submit": row.get("t_submit"),
                    "t_first_input": row.get("t_first_input"), "t_effect": None, "t_verified": None,
                    "field": "memscreen classes", "evidence": {"screen_after": self._classes()}})

    def _clicks(self, cur: _Cur) -> list[dict[str, Any]]:
        if self.recorder is None:
            return []
        return [dict(e) for e in self.recorder.events[cur.rec_i:]]

    def _done(self, cur: _Cur, verdict: str, reason: str, *, row: Mapping[str, Any] | None = None) -> None:
        r = dict(row or {})
        clicks = self._clicks(cur) if cur.t_submit is not None else []
        ts, ti, te, tv = r.get("t_submit"), r.get("t_first_input"), r.get("verify_source_t"), r.get("t_verified")
        if ts is None:
            ts = cur.t_submit
        if ti is None and clicks:
            ti = clicks[0]["t"]
        self._row_n += 1
        out = {"n": self._row_n, "kind": cur.item.kind, "item": cur.item.label, "params": dict(cur.item.params),
               "action": None if cur.action is None else repr(cur.action), "target": cur.target,
               "clicks": clicks, "t_submit": _r(ts), "t_first_input": _r(ti), "t_effect": _r(te), "t_verified": _r(tv),
               "submit_to_input_ms": _ms(ts, ti), "input_to_effect_ms": _ms(ti, te),
               "verdict": verdict, "reason": reason, "field": FIELDS.get(cur.item.kind, ""),
               "evidence": r.get("effect"), "waited_s": round(float((cur.t_submit or self.clock()) - cur.t_begin), 2),
               "verify_tick": r.get("verify_tick"), "screen_before": cur.screen_before,
               "screen_after": self._classes() if cur.t_submit is not None else None,
               "actuator": {k: r.get(k) for k in ("seq", "ok", "reason", "plan_error", "rejected", "attempts",
                                                   "t_last_input")} if r else None,
               "during": cur.during, "cash_refusals": list(cur.cash_refusals)}
        if self._cur is cur:
            self._cur = None
        if self._side is cur:
            self._side = None
        if cur.item.kind == "defence" and self._lives is not None:
            self._guard_lives = min(self._guard_lives, self._lives)
        self._emit(out)
        self.out(f"bench {cur.n}: {cur.item.label}: {verdict.upper()}" + (f" ({reason})" if reason else ""))

    def _emit(self, row: dict[str, Any]) -> None:
        self.rows.append(row)
        if self.on_row is not None:
            try:
                self.on_row(row)
            except Exception as e:  # noqa: BLE001 - a file error never stops the bench
                self.out(f"bench: writing the row failed: {type(e).__name__}: {e}")

    # ---- the memscreen segment ----
    def _classes(self) -> list[str] | None:
        if self.screen is None:
            return None
        try:
            r = self.screen()
        except Exception:  # noqa: BLE001 - no segment: unknown
            return None
        return None if r is None else list(getattr(r, "classes", ()) or ())

    def _panel_open(self) -> bool:
        cls = self._classes()
        return bool(cls) and TOWER_PANEL in cls


def _r(v: Any) -> float | None:
    return None if v is None else round(float(v), 6)


def _ms(a: Any, b: Any) -> float | None:
    return None if a is None or b is None else round(1000.0 * (float(b) - float(a)), 1)


# ------------------------------------------------------------------------------------------------------------------
# the report
# ------------------------------------------------------------------------------------------------------------------
def counts(rows: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for r in rows:
        if r.get("kind") == "cleanup":
            continue
        out[r["verdict"]] = out.get(r["verdict"], 0) + 1
    return out


def by_kind(rows: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for r in rows:
        if r.get("kind") == "cleanup":
            continue
        d = out.setdefault(r["kind"], {})
        d[r["verdict"]] = d.get(r["verdict"], 0) + 1
    return out


def _cell(v: Any) -> str:
    s = "" if v is None else str(v)
    return s.replace("|", "\\|").replace("\n", " ")


def _rel(t: Any, t0: Any) -> str:
    return "-" if t is None or t0 is None else f"{float(t) - float(t0):.2f}"


def render_md(report: Mapping[str, Any]) -> str:
    rows = list(report.get("rows") or ())
    t0 = report.get("t0")
    lines = [f"# Enactment bench {report.get('session') or ''}".rstrip(), "",
             f"- armed: {report.get('armed')}; mode {report.get('mode')}; map {report.get('map')}; "
             f"slot {report.get('slot')}",
             f"- loadout asked {report.get('loadout')}; seen {report.get('loadout_seen')}",
             f"- guard: {report.get('guard')}",
             f"- calibration: {report.get('calibration')}",
             f"- screen at the start (memscreen): {report.get('screen_at_start')}",
             f"- ended: {report.get('ended')}; verdicts {counts(rows)}"]
    planned = list(report.get("planned_order") or ())
    if planned:
        lines += ["- planned order (rows below are in finishing order; an interleaved row says inside whose wait "
                  "in bench.json `during`):"] + [f"  - {s}" for s in planned]
    lines += ["", "Times are seconds from the bench start (t0 = the first frame); clicks are window points.", "",
             "| # | kind | target | clicks (window pt) | t_submit -> t_first_input -> t_effect | verdict | reason | "
             "evidence (field) |", "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        clicks = " ".join(f"{e['kind']}" + (f"({e['x']:.0f},{e['y']:.0f})" if "x" in e else f"[{e.get('key')}]")
                          for e in (r.get("clicks") or ()))
        times = f"{_rel(r.get('t_submit'), t0)} -> {_rel(r.get('t_first_input'), t0)} -> {_rel(r.get('t_effect'), t0)}"
        ev = r.get("evidence")
        evs = ", ".join(f"{k}={v}" for k, v in ev.items()) if isinstance(ev, Mapping) else _cell(ev)
        if r.get("field"):
            evs = f"{evs} ({r['field']})" if evs else f"({r['field']})"
        lines.append(f"| {r.get('n') or ''} | {r.get('kind')} | {_cell(r.get('target') or r.get('item'))} | "
                     f"{_cell(clicks)} | {times} | {r.get('verdict')} | {_cell(r.get('reason'))} | {_cell(evs)} |")
    unav = [r for r in rows if r.get("verdict") in (UNAVAILABLE, SKIPPED)]
    lines += ["", "## Unavailable / skipped in this mode", ""]
    lines += [f"- {r['item']} ({r['verdict']}): {r['reason']}" for r in unav] or ["- none"]
    offers = report.get("income_boost_offers") or []
    lines += ["", f"## Income Boost panel ({report.get('income_boost_source')})", "",
              "| button | cost | income + | cooldown s | verdict |", "|---|---|---|---|---|"]
    bv = {int(r["params"]["index"]): r["verdict"] for r in rows
          if r.get("kind") == "boost" and "index" in (r.get("params") or {})}
    for i, o in enumerate(offers):
        lines.append(f"| income_boost:{i} | {o['cost']:g} | {o['boost']:g} | {o.get('cooldown', 0):g} | "
                     f"{bv.get(i, '-')} |")
    return "\n".join(lines) + "\n"


def write_report(session_dir: Path, report: Mapping[str, Any]) -> None:
    session_dir.mkdir(parents=True, exist_ok=True)
    (session_dir / "bench.json").write_text(json.dumps(report, indent=1, default=str) + "\n", encoding="utf-8")
    (session_dir / "bench.md").write_text(render_md(report), encoding="utf-8")


# ------------------------------------------------------------------------------------------------------------------
# the live match (the chain of live.run, without the decision engine)
# ------------------------------------------------------------------------------------------------------------------
def live_helpers(imp: Any, gd: Any, slot: int, classes: ClassTable) -> dict[str, Callable[..., Any]]:
    """The bench's spot / pickups / track point on the importer's live state."""
    from types import SimpleNamespace

    from bloonsim.live.run import ProbePlayer

    probe = ProbePlayer(gd, slot)

    def spot(obs: Any, tower: str) -> tuple[float, float] | None:
        state = SimpleNamespace(sides=imp.ms.sides, config=imp.ctx.config)
        return probe._spot(obs, state, tower)

    def pickups(st: Any) -> PickupRead:
        est = getattr(st, "estimate", st)
        snap = getattr(est, "snapshot", None)
        return read_pickups(snap, slot, classes, imp.ctx.xy)

    def track_point(obs: Any) -> tuple[float, float] | None:
        try:
            from bloonsim.live.importer import RouteResolver

            routes = RouteResolver(imp.ctx).routes[slot]
            r = next(iter(routes.values()))
            return tuple(float(v) for v in r.position_at(0.35 * float(r.length)))  # type: ignore[return-value]
        except Exception:  # noqa: BLE001
            return None

    return {"spot": spot, "pickups": pickups, "track_point": track_point}


def bench_match(a: Any, reader: Any, imp: Any, slot: int, *, game: Any, out: Callable[[str], None],
                window_finder: Callable[[], Any] | None, report: dict[str, Any],
                on_row: Callable[[dict[str, Any]], None] | None = None) -> int:
    """The guard, the calibration, the backend, the actuator (``live.run``'s helpers), then :class:`Bench`."""
    from bloonsim.live import run as R
    from bloonsim.live.actuate import ToggleTracker
    from bloonsim.live.feed import MemoryFeed
    from bloonsim.screen.actuator import Timing
    from bloonsim.screen.live import FreshnessLog

    armed = bool(a.armed)
    guard = R.guard_reader(reader)
    out(guard.line())
    report["guard"] = {"ok": guard.ok, "reason": guard.reason}
    report["mode"] = guard.mode
    if armed and not guard.ok:
        out(f"refusing --armed: {guard.reason}")
        report["ended"] = "refused"
        return EXIT_REFUSED
    cfg = imp.ctx.config
    report["map"] = cfg.map_name
    report["slot"] = slot
    if getattr(a, "ui", False):
        return bench_match_ui(a, reader, imp, slot, guard, game=game, out=out, report=report, on_row=on_row)
    my_side = imp.ms.sides[slot].map_side
    calib = R.calib_path(a.calib, map_name=cfg.map_name, my_side=my_side)
    fallback = R.calib_fallback(a.calib, calib)
    if fallback is not None:
        out(f"calibration: no {calib}; using {fallback} for map {cfg.map_name}")
        calib = fallback
    report["calibration"] = calib
    try:
        cal = R.load_calibration(calib, map_name=cfg.map_name, my_side=my_side, hotkeys=a.hotkeys,
                                 deselect=a.deselect)
    except (OSError, ValueError, KeyError) as e:
        out(f"cannot load the calibration {calib}: {type(e).__name__}: {e}")
        report["ended"] = "no calibration"
        return EXIT_NO_FEED
    if fallback is not None:
        for n in R.retarget_calibration(cal, map_name=cfg.map_name, my_side=my_side):
            out(f"calibration fallback: {n}")
    problems = R.check_calibration(cal, map_name=cfg.map_name, my_side=my_side)
    if calib != "synthetic":
        if window_finder is None:
            from bloonsim.screen.backends import find_game_window as window_finder
        w = R.refresh_window(cal, window_finder)
        if w is not None:
            problems.append(w)
    for p in problems:
        out(f"calibration: {p}")
    report["calibration_problems"] = problems
    if armed and problems:
        out("refusing --armed: the calibration does not fit this match / window")
        report["ended"] = "refused"
        return EXIT_REFUSED
    try:
        inner = R._input_backend(armed, guard, echo=False, window=lambda: cal.geometry.window)
    except R.Refused as e:
        out(str(e))
        report["ended"] = "refused"
        return EXIT_REFUSED
    feed = MemoryFeed(reader, imp, slot, freshness=FreshnessLog(every=0))
    recorder = recording_backend(inner, lambda: cal.geometry.window, feed.clock)
    gd = imp.gd
    classes = ClassTable(getattr(imp.ctx.names, "classes", None), getattr(reader, "path", None))
    helpers = live_helpers(imp, gd, slot, classes)
    loadout = tuple(cfg.loadouts[slot].towers)
    powers = tuple(t.power for t in imp.ms.players[slot].powers)
    report["loadout_match"] = list(loadout)
    planner = BenchPlanner(cal, gd, loadout, powers, Timing(), tracker=ToggleTracker(a.toggles_start),
                           verify_timeout_s=a.verify_timeout, importer=imp,
                           pickups=lambda est: helpers["pickups"](est))
    slack = R.PUBLISH_SLACK_S.get(str(feed.channel), 2.0)
    act = R.build_actuator(feed, planner, recorder, dry_run=not armed, guard=guard if armed else None,
                           log_path=a.actuation_log, stop_file=a.stop_file, clock=feed.clock,
                           max_rate_s=a.max_rate or None, max_actions=a.max_actions or None, verify=armed,
                           publish_slack=slack, echo=None if a.quiet else out, session=a.session)
    return _run_bench(a, feed, act, recorder, guard, slot=slot, gd=gd, helpers=helpers, slack=slack, game=game,
                      out=out, report=report, on_row=on_row)


def bench_match_ui(a: Any, reader: Any, imp: Any, slot: int, guard: Any, *, game: Any, out: Callable[[str], None],
                   report: dict[str, Any], on_row: Callable[[dict[str, Any]], None] | None = None) -> int:
    """``--ui``: :func:`bench_match` on the UI tree: no calibration; ``live.run``'s ``--ui`` chain (the tree with
    the trace's name tables, the field mapping from the match record, the ring behind ``UIWindowInput`` after the
    guard, :class:`enact_ui.UIEnactor`'s actuator with the bench's ``CollectAt`` check); the same schedule, verdicts
    and report."""
    from bloonsim.live import run as R
    from bloonsim.live.actuate import ToggleTracker
    from bloonsim.live.enact_ui import FieldMap, UIEnactor
    from bloonsim.live.feed import MemoryFeed
    from bloonsim.screen.live import FreshnessLog

    armed = bool(a.armed)
    factory = getattr(a, "ui_tree_factory", None) or (lambda names=None: R.LazyUITree(names=names))
    ui = factory(names=getattr(imp.ctx, "names", None))
    fm = FieldMap.from_rects(getattr(imp.ctx, "rects", None), slot)
    report["calibration"] = None
    report["calibration_problems"] = []
    report["ui"] = {"tree": str(getattr(ui, "source", None) or type(ui).__name__),
                    "field_map": None if fm is None else {"slot": fm.slot, "rect": list(fm.rect)}}
    out(f"ui: enactment on the UI tree; field mapping {report['ui']['field_map']}")
    try:
        inner = R._ui_input_backend(armed, guard, echo=False, ui=ui)
    except R.Refused as e:
        out(str(e))
        report["ended"] = "refused"
        return EXIT_REFUSED
    feed = MemoryFeed(reader, imp, slot, freshness=FreshnessLog(every=0))
    recorder = recording_backend(inner, None, feed.clock)  # the UI path's points are window points already
    gd = imp.gd
    classes = ClassTable(getattr(imp.ctx.names, "classes", None), getattr(reader, "path", None))
    helpers = live_helpers(imp, gd, slot, classes)
    report["loadout_match"] = list(imp.ctx.config.loadouts[slot].towers)
    slack = R.PUBLISH_SLACK_S.get(str(feed.channel), 2.0)
    enactor = UIEnactor(feed, ui, ui.to_window, recorder, gd, dry_run=not armed, guard=guard if armed else None,
                        field_map=fm, log_path=a.actuation_log, clock=feed.clock,
                        planner_kw={"tracker": ToggleTracker(a.toggles_start), "verify_timeout_s": a.verify_timeout},
                        executor_kw={"verify": armed, "publish_slack": slack},
                        actuator_kw={"max_rate_s": a.max_rate or None, "max_actions": a.max_actions or None,
                                     "stop_file": a.stop_file, "echo": None if a.quiet else out})
    with_collect_check(enactor.planner, lambda est: helpers["pickups"](est))
    act = enactor.actuator
    act.session = a.session
    try:
        return _run_bench(a, feed, act, recorder, guard, slot=slot, gd=gd, helpers=helpers, slack=slack, game=game,
                          out=out, report=report, on_row=on_row, ui=True)
    finally:
        close = getattr(ui, "close", None)
        if callable(close):
            close()


def _run_bench(a: Any, feed: Any, act: Any, recorder: Any, guard: Any, *, slot: int, gd: Any,
               helpers: Mapping[str, Callable[..., Any]], slack: float, game: Any, out: Callable[[str], None],
               report: dict[str, Any], on_row: Callable[[dict[str, Any]], None] | None, ui: bool = False) -> int:
    """The bench on a built actuator (both paths): the verify windows, the schedule, :class:`Bench` on the
    :class:`live.run.RunFeed`, the disarm and the actuator's summary."""
    from bloonsim.live import run as R

    bounds = getattr(act.executor, "verify_bounds", None)
    if isinstance(bounds, dict):
        if a.verify_bound is not None:  # one detached window for every kind
            act.executor.verify_bounds = bounds = {**{k: float(a.verify_bound) for k in bounds},
                                                   "*": float(a.verify_bound)}
        report["verify_bounds"] = dict(bounds)
    window = max([float(a.verify_timeout), *(float(v) for v in (bounds or {}).values())])
    rfeed = R.RunFeed(feed, stop_file=Path(a.stop_file), idle_s=a.idle_s, actuator=act)
    bcfg = BenchConfig(cash_wait_s=a.cash_wait_s, collect_wait_s=a.collect_wait_s, boost_wait_s=a.boost_wait_s,
                       power_wait_s=a.power_wait_s, ticket_timeout_s=window + slack + 10.0,
                       max_s=a.max_s, mode=guard.mode)
    schedule = build_schedule(a.loadout, a.kinds, offers=report.get("income_boost_offers"), gd=gd)
    screen = getattr(getattr(game, "world", None), "read_screen", None)
    bench = Bench(schedule, act, gd=gd, slot=slot, clock=feed.clock, spot=helpers["spot"],
                  pickups=helpers["pickups"], track_point=helpers["track_point"], screen=screen, recorder=recorder,
                  cfg=bcfg, out=out, on_row=on_row, ui=ui)
    report["bench"] = bench
    try:
        with R._SigintDisarm(act):
            bench.run(rfeed)
    finally:
        act.disarm("bench over")
        t_end = time.monotonic() + 3.0
        while not act.idle() and time.monotonic() < t_end:
            time.sleep(0.05)
        act.close()
        report["actuator"] = act.summary()
        report["channel"] = str(feed.channel)
        report["final"] = R.final_state(feed)
    return EXIT_OK


# ------------------------------------------------------------------------------------------------------------------
# the command
# ------------------------------------------------------------------------------------------------------------------
def session_paths(a: Any) -> Path:
    sdir = Path(a.session_dir)
    a.trace_dir = str(sdir / "traces")
    a.nav_dir = str(sdir / "nav")
    a.actuation_log = str(sdir / "act.jsonl")
    a.summary = str(sdir / "summary.json")
    a.stop_file = str(Path(a.trace_dir) / "STOP")
    return sdir


def _report_base(a: Any, offers: Sequence[Mapping[str, float]], source: str) -> dict[str, Any]:
    return {"session": a.session, "argv": a.argv, "armed": bool(a.armed), "loadout": list(a.loadout),
            "loadout_seen": None, "kinds": list(a.kinds), "mode": None, "map": None, "slot": None, "guard": None,
            "calibration": None, "screen_at_start": None, "income_boost_offers": [dict(o) for o in offers],
            "income_boost_source": source, "t0": None, "rows": [], "counts": {}, "by_kind": {}, "ended": None,
            "practice": None, "actuator": None, "planned_order": None}


def _snapshot(report: Mapping[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in report.items() if k != "bench"}
    b = report.get("bench")
    if b is not None:
        out["rows"] = list(b.rows)
        out["t0"] = b.t0
        out["screen_at_start"] = b.screen_at_start
        out["bench_ended"] = b.ended
        out["placed"] = [list(p) for p in b.placed]
        out["guard_placed"] = [list(p) for p in b.guard_placed]
        out["planned_order"] = b.planned_order()
    out["counts"] = counts(out.get("rows") or ())
    out["by_kind"] = by_kind(out.get("rows") or ())
    return out


def run_bench_session(a: Any, game: Any, out: Callable[[str], None], report: dict[str, Any], *,
                      opener: Callable[..., Any] | None = None, window_finder: Callable[[], Any] | None = None,
                      on_row: Callable[[dict[str, Any]], None] | None = None) -> int:
    """Open the live feed of the practice match (``live.run._open``) and run :func:`bench_match` on it."""
    from bloonsim.live import run as R

    opened = R._open(a, opener, out)
    if opened is None:
        report["ended"] = "no feed"
        return EXIT_NO_FEED
    reader, imp, slot = opened
    try:
        return bench_match(a, reader, imp, slot, game=game, out=out,
                           window_finder=window_finder or getattr(game, "find_window", None), report=report,
                           on_row=on_row)
    finally:
        close = getattr(reader, "close", None)
        if close is not None:
            close()


def parse_args(argv: Sequence[str] | None) -> Any:
    from bloonsim.live.run import _loadout_arg

    p = argparse.ArgumentParser(description="enactment bench: one scripted action per kind in a Battle School practice "
                                            "match, each judged by memory (dry run unless --armed)")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--dry-run", action="store_true", help="the default: navigation clicks only, no bench input")
    g.add_argument("--armed", action="store_true", help="post the bench's actions (offline Training only)")
    p.add_argument("--session-dir", required=True, help="the session folder: traces/, nav/, act.jsonl, summary.json, "
                                                        "bench.json, bench.md")
    p.add_argument("--loadout", type=_loadout_arg, default=DEFAULT_LOADOUT,
                   help=f"the practice lobby's picks (default {','.join(DEFAULT_LOADOUT)})")
    p.add_argument("--kinds", type=parse_kinds, default=KINDS,
                   help=f"of {','.join(KINDS)} (the planned order kept: defence head first)")
    p.add_argument("--calib", default="screen_calibration/calib_{map}.json",
                   help="calibration JSON; {map} / {side} filled from the match (calib_tablet.json fallback)")
    p.add_argument("--hotkeys", choices=("layout", "on", "off"), default="layout")
    p.add_argument("--deselect", choices=("layout", "escape", "click_empty", "none"), default="layout")
    p.add_argument("--toggles-start", choices=("off", "on", "unknown"), default="off")
    p.add_argument("--verify-timeout", type=float, default=1.0,
                   help="s an earlier (blocking) verify step waits; the final verification is detached (--verify-bound)")
    p.add_argument("--verify-bound", type=float, default=None,
                   help="s after the last input the detached verification checks frames, every kind (default: the "
                        "executor's, as live.run: placements 3 s, sends 2 s, else 2 s)")
    from bloonsim.live.actuate import cap_arg

    p.add_argument("--max-rate", type=cap_arg, default="pro", help="'pro' (live.actuate.pro_rate_caps) or /s; 0 off")
    p.add_argument("--max-actions", type=cap_arg, default="pro", help="'pro' or a count; 0 off")
    p.add_argument("--channel", choices=("auto", "ring", "file"), default="auto")
    p.add_argument("--ring-name", default="btdb_live")
    p.add_argument("--wait-s", type=float, default=120.0, help="wait this long for the recorder's match")
    p.add_argument("--idle-s", type=float, default=30.0, help="end after this long without a frame")
    p.add_argument("--cash-wait-s", type=float, default=120.0, help="place / upgrade: wait this long for the cash")
    p.add_argument("--collect-wait-s", type=float, default=90.0, help="collect: wait this long for a banana")
    p.add_argument("--boost-wait-s", type=float, default=30.0, help="boost: wait this long for each button's cost")
    p.add_argument("--power-wait-s", type=float, default=60.0, help="power: wait this long for it to be ready")
    p.add_argument("--max-s", type=float, default=900.0, help="the whole bench in the match")
    p.add_argument("--quiet", action="store_true")
    p.add_argument("--ui", action="store_true",
                   help="the UI-tree path (live.run --ui): Navigator2 into the practice match, enact_ui.UIEnactor in "
                        "it, no calibration (--calib unused); the same schedule, verdicts and report")
    p.add_argument("--observe", action="store_true",
                   help="with --ui: only the read-only observe walk (main menu -> select play -> training -> back -> "
                        "back, certain-identity widgets only, no match, nothing armed); each distinct screen's real "
                        "ui tree record goes to <session dir>/ui/<class>.json; then the game is quit")
    p.add_argument("--observe-route", choices=("training", "arena"), default=None,
                   help="with --observe: the walk (training: the default, menu -> select play -> training -> back -> "
                        "back; arena: menu -> select play -> BATTLE ARENAS -> the room carousel, one page right and "
                        "one left, recorded after each settled page -> back -> back; never a room card, an enter "
                        "button or a fee: no matchmaking, no lobby)")
    a = p.parse_args(argv)
    a.trace = None
    if a.observe and not a.ui:
        p.error("--observe needs --ui")
    if a.observe and a.armed:
        p.error("--observe is read-only: no --armed")
    if a.observe_route is not None and not a.observe:
        p.error("--observe-route needs --observe")
    a.observe_route = a.observe_route or "training"
    return a


def main(argv: Sequence[str] | None = None, *, opener: Callable[..., Any] | None = None,
         out: Callable[[str], None] = print, window_finder: Callable[[], Any] | None = None,
         practice_game: Callable[..., Any] | None = None, session: Callable[..., int] | None = None,
         ui_tree: Callable[..., Any] | None = None) -> int:
    """The command (module docstring). ``practice_game``: ``practice.PracticeGame.launch`` (tests pass a fake
    game's); ``session(a, game, out, report, opener=, window_finder=, on_row=) -> rc``: :func:`run_bench_session`
    (tests pass one on a fake feed and actuator); ``ui_tree``: the ``--ui`` tree factory (``names=`` -> a tree;
    default ``live.run.LazyUITree``).

    ``enact_bench.py tx|acts|replay|belief ...``: the offline benches of ``tools/transaction_bench.py`` (the recorded
    sessions' act logs and traces; nothing launches the game)."""
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] in ("tx", "acts", "replay", "belief"):
        import importlib.util

        spec = importlib.util.spec_from_file_location("transaction_bench", Path(__file__).with_name(
            "transaction_bench.py"))
        mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
        spec.loader.exec_module(mod)  # type: ignore[union-attr]
        return int(mod.main(args))
    from bloonsim.live import practice as PR
    from bloonsim.live.run import new_session_id, ui_game

    a = parse_args(argv)
    a.ui_tree_factory = ui_tree
    a.session = new_session_id()
    a.argv = list(sys.argv[1:] if argv is None else argv)
    sdir = session_paths(a)
    out(f"session {a.session}; session dir {sdir}")
    stop_file = Path(a.stop_file)
    if stop_file.exists():
        out(f"refusing the bench: the stop file {stop_file} exists (remove it first)")
        return EXIT_REFUSED
    offers, source = income_boost_offers()
    report = _report_base(a, offers, source)
    sdir.mkdir(parents=True, exist_ok=True)

    def save() -> None:
        write_report(sdir, _snapshot(report))

    def stamp(s: str) -> None:
        out(time.strftime("%H:%M:%S ") + s)

    out(f"{'ARMED: the bench clicks in the match' if a.armed else 'dry run: no bench input reaches the game'}; "
        f"loadout {','.join(a.loadout)}; kinds {','.join(a.kinds)}; stop: Ctrl-C or touch {stop_file}")
    block: dict[str, Any] = {"nav_dir": a.nav_dir, "nav_log": str(Path(a.nav_dir) / "nav.jsonl"),
                             "loadout": list(a.loadout), "loadout_seen": None, "entered": False, "left": None,
                             "quit": None, "stop": None}
    report["practice"] = block
    try:
        game = (practice_game or PR.PracticeGame.launch)(Path(a.nav_dir), stop_file=stop_file,
                                                         trace_dir=a.trace_dir, ring=a.ring_name, echo=stamp)
    except PR.LaunchRefused as e:
        out(f"bench: {e}")
        block["stop"] = str(e)
        report["ended"] = "launch refused"
        save()
        return EXIT_NAV
    game.log.row("bench_session", session=a.session, armed=bool(a.armed), loadout=list(a.loadout),
                 kinds=list(a.kinds), ui=bool(a.ui), observe=bool(getattr(a, "observe", False)))
    if getattr(a, "observe", False):
        a.ui_record_dir = str(sdir / "ui")
    game = ui_game(a, game)
    rc = EXIT_NAV
    if getattr(a, "observe", False):
        route = getattr(a, "observe_route", None) or "training"
        if getattr(game, "nav2", None) is not None:
            game.nav2.observe_route = route
        game.log.row("bench_observe", route=route)
        try:
            r = game.observe()
            d = r.detail or {}
            report["observe"] = {"ok": r.ok, "why": r.why, "route": route, "records": d.get("records", []),
                                 "skipped": d.get("skipped", []), "views": d.get("views", [])}
            out(f"observe ({route}): {r.why}; ui tree records {report['observe']['records']}")
            rc = EXIT_OK if r.ok else EXIT_NAV
        except PR.Abort as e:
            report["observe"] = {"ok": False, "why": f"{e} (screen {e.state})", "route": route,
                                 "records": sorted(getattr(game.nav2, "records", {}).values())}
            out(f"observe: stopped: {e} (screen {e.state}); ui tree records {report['observe']['records']}")
        except KeyboardInterrupt:
            report["observe"] = {"ok": False, "why": "interrupted", "route": route,
                                 "records": sorted(getattr(game.nav2, "records", {}).values())}
        finally:
            block["quit"] = game.quit()
            report["ended"] = "observe"
            game.log.row("bench_end", rc=rc, observe=report["observe"], quit=block["quit"])
            save()
        return rc
    old_term = None
    if threading.current_thread() is threading.main_thread():
        def on_term(*_: Any) -> None:
            raise KeyboardInterrupt  # a SIGTERM stops the bench like Ctrl-C: the game is still quit

        old_term = signal.getsignal(signal.SIGTERM)
        signal.signal(signal.SIGTERM, on_term)
    try:
        try:
            game.enter_practice(a.loadout)
        except PR.Abort as e:
            block["stop"] = f"before the match: {e} (screen {e.state})"
            out(f"bench: stopped before the match: {e} (screen {e.state})")
            report["ended"] = "navigation stopped"
            return EXIT_NAV
        block["entered"] = True
        block["loadout_seen"] = game.loadout
        report["loadout_seen"] = game.loadout
        try:
            rc = (session or run_bench_session)(a, game, out, report, opener=opener, window_finder=window_finder,
                                                on_row=lambda row: save())
        except Exception as e:  # noqa: BLE001 - the bench broke: recorded; the match is still left, the game quit
            out(f"bench: error: {type(e).__name__}: {e}")
            report["error"] = f"{type(e).__name__}: {e}"
            rc = EXIT_NAV
        b = report.get("bench")
        report["ended"] = report.get("ended") or (b.ended if b is not None else None)
        ended = str(report.get("ended") or "")
        try:
            game.leave_match(to_menu=True, wait_end_s=30.0 if ended.startswith("match ended") else 0.0)
            block["left"] = "ok"
        except PR.Abort as e:
            block["left"] = f"stopped: {e} (screen {e.state})"
            out(f"bench: leaving the match stopped: {e} (screen {e.state})")
            if rc == EXIT_OK:
                rc = EXIT_NAV
    except KeyboardInterrupt:
        block["stop"] = "interrupted"
        report["ended"] = report.get("ended") or "interrupted"
        out("bench: interrupted")
    finally:
        if old_term is not None:
            signal.signal(signal.SIGTERM, old_term)
        block["quit"] = game.quit()
        game.log.row("bench_end", rc=rc, **{k: block[k] for k in ("entered", "left", "quit", "stop")})
        save()
        try:
            snap = _snapshot(report)
            Path(a.summary).write_text(json.dumps({k: snap.get(k) for k in (
                "session", "armed", "mode", "map", "guard", "calibration", "ended", "counts", "by_kind", "practice",
                "actuator", "final")}, indent=1, default=str) + "\n", encoding="utf-8")
        except OSError:
            pass
        out(f"bench: game quit ({block['quit']}); {sdir / 'bench.md'}; verdicts {counts(_snapshot(report)['rows'])}")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
