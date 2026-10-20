"""Shared helpers of the conformance suite.  [WS8]

* ``pending(...)``: marks a test whose expected value waits on an ES dynamic (lldb) check, a research open
  question, an ``UnknownsConfig`` knob or a ``constants.PROVISIONAL`` constant. It applies
  ``@pytest.mark.conformance``, ``@pytest.mark.pending`` and ``xfail(strict=True, raises=AssertionError)``, and it
  validates that every name it is given really exists (knob / constant / rule field / dynamic check).
* ``assert_confirmed(key, observed)``: the assertion every pending test ends with. It fails until the check's
  result is recorded in ``CONFIRMED`` below. When a result lands (WORK_BREAKDOWN §5), the PR adds it to
  ``CONFIRMED``; the strict xfail then turns into an XPASS failure, which forces it to drop the ``pending`` marker.
* Builders for matches and scenarios that use only the public skeleton signatures, plus small observation
  helpers (new projectiles per tick, bloon lookups, route geometry).

Workstreams that have not landed raise ``NotImplementedError``; ``conftest.py`` turns that into a skip.
"""

from __future__ import annotations

import dataclasses
import math
from pathlib import Path
from typing import Any, Callable, Iterable

import pytest

from bloonsim import constants
from bloonsim.constants import DT
from bloonsim.unknowns import UnknownsConfig

REPO = Path(__file__).resolve().parents[2]
#: Root of the ``bloonsim`` package actually imported (source scans must look at the code under test, which is
#: not necessarily the one next to this file when the suite is overlaid on another checkout).
PKG = Path(__import__("bloonsim").__file__).resolve().parent

# ---------------------------------------------------------------------------------------------------------------
# ES "Dynamic confirmation plan" (docs/simulator/engine_semantics.md, last table) and other open checks
# ---------------------------------------------------------------------------------------------------------------

DYNAMIC_CHECKS: dict[str, str] = {
    "ES#1": "dt and tick rate (§1.1)",
    "ES#2": "step and multipliers (§1.1, §1.4)",
    "ES#3": "simulation types (§1.3)",
    "ES#4": "income cadence and float accumulation (§2.3)",
    "ES#5": "round-1 delay (§2.4)",
    "ES#6": "round-end condition (§2.4)",
    "ES#7": "which round timer wins (§2.4)",
    "ES#8": "tower reseed order / host slot (§7.2)",
    "ES#9": "new-tower seed from clock() (§7.2)",
    "ES#10": "weapon state machine and intervals (§6.1)",
    "ES#11": "Tower Boost modifier (§9.2)",
    "ES#12": "Tower Boost scope and duration (§9.2)",
    "ES#13": "power trackers, initial charge, first boost tick (§9.1)",
    "ES#14": "PowerCooldownMultiplier unused (§9.1)",
    "ES#15": "Bloon Boost at spawn (§9.3)",
    "ES#16": "Bloon Boost on children (§9.3)",
    "ES#17": "send queue and spawn timing (§8)",
    "ES#18": "send arrival latency (§8.2)",
    "ES#19": "bloon movement and dt (§3.1)",
    "ES#20": "child spacing per type (§3.3)",
    "ES#21": "overkill and multi-layer (§3.4)",
    "ES#22": "regrow (§3.5)",
    "ES#23": "targeting choice (§4)",
    "ES#24": "range uses HitAddon (§4.3)",
    "ES#25": "grid cell size (§5.3)",
    "ES#26": "pierce on an immune hit (§5.4)",
    "ES#27": "PercentageChance for other statuses (§5.7)",
    "ES#28": "village non-stacking (§6.2)",
    "ES#29": "banana timing and value; farm placed between rounds (§6.4)",
    "ES#30": "Red Hot Spikes persistence and RNG (§9.4)",
    "ES#31": "ability freeze between rounds (§6.1)",
    "ES#32": "empty-region sync (§1.3)",
    # data / research questions that need an in-game observation rather than lldb
    "ARCH§14.1": "SpeedModifier 0.05 (Medium.mode) vs 0 (research): which one the live Assault game uses",
    "OQ:bloon_sends#2": "do CamoUnlockRound/RegenUnlockRound get BloonUnlockRoundOffset (+2)?",
    "OQ:banana_farm#1": "is the bank IncomeChange (+30/+80) cumulative every round?",
    "OQ:banana_farm#2": "bank order: deposit, interest, cap",
}

#: Results that have landed (key -> value the game showed), from the lldb plan or a real trace.
CONFIRMED: dict[str, Any] = {
    # [sim-a-powers] trace battles_tv/btdb_20261017_163720_mine_Arena_m1 frames 898-903 (ROADMAP A6, gap G2): the
    # boost trackers hold 15 + t float32 dt in frame t, first >= 30 in frame 901 (901 updates); a use precedes the
    # tick's tracker update (frame 10817), so the earliest accepted use is tick index 901 (frame 902, offset 1).
    # tests/trace_real/test_boost_ready_tick_mine.py
    "ES#13": 901,
    # [sim-a-powers] same trace, frames 10817-11537 (gap G3): the Tower Boost CApplyTowerModifierTask is alive in 720
    # frames and dies in frame 11537 (its 721st update) before the towers run: 720 boosted TOWERS phases.
    # tests/trace_real/test_tower_boost_window_mine.py
    "ES#12": 720,
}


def assert_confirmed(key: str, observed: Any) -> None:
    """Fail (-> strict xfail) until ``key`` has a recorded in-game result; then compare with it."""
    assert key in DYNAMIC_CHECKS, f"unknown check {key}"
    assert key in CONFIRMED, f"waiting on {key}: {DYNAMIC_CHECKS[key]} (no in-game result recorded yet)"
    assert observed == CONFIRMED[key], f"{key}: simulator {observed!r} != game {CONFIRMED[key]!r}"


_UNKNOWN_FIELDS = {f.name for f in dataclasses.fields(UnknownsConfig)}


def _rules_fields() -> set[str]:
    from bloonsim.data.rules import RulesInfo

    return {f.name for f in dataclasses.fields(RulesInfo)}


#: Behaviours that ES/research leave open but that have NO UnknownsConfig knob or PROVISIONAL constant yet. A
#: pending test that depends on one names it as ``gap:<key>``; docs/simulator/CONFORMANCE.md lists them as gaps.
KNOWN_GAPS: dict[str, str] = {
    "profile_0x240_timer": "ES UNKNOWN 10 (CGameProfile+0x240 timer meaning): no knob",
}
# Closed by a real trace ([sim-a-powers], ROADMAP A6; CONFIRMED "ES#13" / "ES#12" above): "first_boost_tick" (G2,
# 901 tracker updates) and "timed_modifier_first_tick" (G3, Tower Boost active for 720 TOWERS phases).


#: Knobs that later workstreams add (WS1 upgrade resolution, WS4 powers). On a checkout where they have not landed
#: yet, a pending test naming one is skipped instead of failing to import; ``test_registries`` checks that no
#: other knob name is missing.
LANDING_KNOBS: dict[str, str] = {
    "upgrade_swap_replay": "WS1 upgrade resolution (docs/simulator/upgrade_diff_report.md)",
    "rmuc_counters": "WS1 upgrade resolution",
    "adjust_absent_field": "WS1 upgrade resolution",
    "adjust_non_numeric": "WS1 upgrade resolution",
    "bloon_boost_child_copy": "WS4 powers (ES UNKNOWN 14)",
    "bank_deposits_capped": "WS4 bank",
}
#: Knob names a pending test used that this checkout's UnknownsConfig lacks.
MISSING_KNOBS: set[str] = set()


def validate_pending_name(name: str) -> None:
    """``knob:<UnknownsConfig field>``, ``const:<constants attr>``, ``rule:<RulesInfo field>``, ``gap:<KNOWN_GAPS>``."""
    kind, _, ident = name.partition(":")
    if kind == "knob":
        if ident not in _UNKNOWN_FIELDS and ident in LANDING_KNOBS:
            MISSING_KNOBS.add(ident)
            return
        assert ident in _UNKNOWN_FIELDS, f"no UnknownsConfig knob {ident!r}"
    elif kind == "const":
        assert hasattr(constants, ident), f"no constant {ident!r}"
    elif kind == "rule":
        assert ident in _rules_fields(), f"no RulesInfo field {ident!r}"
    elif kind == "gap":
        assert ident in KNOWN_GAPS, f"unregistered gap {ident!r}"
    else:
        raise AssertionError(f"pending name must be knob:/const:/rule:/gap:, got {name!r}")


def pending(check: str, *names: str, reason: str = "") -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Decorator for a test that waits on ``check`` and depends on the given knob/constant/rule ``names``."""
    assert check in DYNAMIC_CHECKS, f"unknown check {check}"
    assert names, "a pending test must name its knob, constant or rule"
    for n in names:
        validate_pending_name(n)
    label = f"pending {check} [{', '.join(names)}]" + (f": {reason}" if reason else "")
    absent = [n for n in names if n.startswith("knob:") and n[5:] not in _UNKNOWN_FIELDS]

    def deco(fn: Callable[..., Any]) -> Callable[..., Any]:
        if absent:
            fn = pytest.mark.skip(reason=f"{', '.join(absent)} not in UnknownsConfig yet ({label})")(fn)
        fn = pytest.mark.xfail(strict=True, raises=AssertionError, reason=label)(fn)
        fn = pytest.mark.pending(fn)
        fn = pytest.mark.conformance(fn)
        fn.__pending__ = {"check": check, "names": names, "reason": reason}  # type: ignore[attr-defined]
        return fn

    return deco


# ---------------------------------------------------------------------------------------------------------------
# Match / scenario builders (public skeleton API only)
# ---------------------------------------------------------------------------------------------------------------

DEFAULT_TOWERS = ("DartMonkey", "BananaFarm", "MonkeyVillage")
HUGE_LIVES = 10**9


def match_config(map_name: str = "park", *, seed: int = 1, towers: tuple[str, ...] = DEFAULT_TOWERS,
                 unknowns: UnknownsConfig | None = None, visibility: Any = None, **kw: Any) -> Any:
    from bloonsim.match.config import Loadout, MatchConfig, VisibilityConfig

    lo = Loadout(tuple(towers))
    vis = visibility if visibility is not None else (VisibilityConfig(), VisibilityConfig())
    return MatchConfig(map_name=map_name, loadouts=(lo, lo), seed=seed, unknowns=unknowns or UnknownsConfig(),
                       visibility=vis, **kw)


def new_match(gd: Any, map_name: str = "park", **kw: Any) -> Any:
    from bloonsim.match.match import Match

    return Match.new(match_config(map_name, **kw), gd)


def scenario_match(gd: Any, *, round: int = 20, time_into_round: float = 0.0, map_name: str = "park",
                   towers: tuple[tuple[Any, ...], tuple[Any, ...]] = ((), ()),
                   bloons: tuple[tuple[Any, ...], tuple[Any, ...]] = ((), ()),
                   cash: tuple[float, float] = (1e7, 1e7), income: tuple[float, float] = (250.0, 250.0),
                   lives: tuple[int, int] = (HUGE_LIVES, HUGE_LIVES), natural_waves: str = "none",
                   incoming_sends: tuple[tuple[str, ...], tuple[str, ...]] = ((), ()),
                   power_elapsed: tuple[dict[str, float], dict[str, float]] = ({}, {}),
                   power_uses: tuple[dict[str, int], dict[str, int]] = ({}, {}),
                   trust_positions: bool = True, loadout: tuple[str, ...] | None = None,
                   unknowns: UnknownsConfig | None = None, seed: int = 1) -> Any:
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    used = sorted({t.type_name for side in towers for t in side})
    lo = loadout or tuple(dict.fromkeys(used + list(DEFAULT_TOWERS)))[:max(3, len(used))]
    cfg = match_config(map_name, seed=seed, towers=lo, unknowns=unknowns)
    players = tuple(PlayerSpec(cash=cash[i], income=income[i], lives=lives[i], towers=tuple(towers[i]),
                               power_uses=dict(power_uses[i]), power_elapsed=dict(power_elapsed[i]))
                    for i in (0, 1))
    sc = Scenario(config=cfg, round=round, time_into_round=time_into_round, players=players,  # type: ignore[arg-type]
                  bloons=bloons, incoming_sends=incoming_sends, natural_waves=natural_waves,
                  trust_positions=trust_positions)
    m = Match.from_state(build_state(sc, gd), gd)
    if any(bloons):
        sync_bloon_positions(m)
    return m


def sync_bloon_positions(match: Any) -> None:
    """Set x/y of every bloon from its (route, distance). ``build_state`` sets the distance of scenario bloons but
    leaves x/y at the natural spawn point until the first BLOONS phase moves them (finding reported by WS8,
    see test_scenario.py); tests that read positions before stepping need the real ones."""
    from bloonsim.engine.bloons import field_routes

    for slot, side in enumerate(match.state.sides):
        b = side.bloons
        if not b.n:
            continue
        routes = field_routes(side, match.gd, step_ctx(match, slot))
        for i in range(b.n):
            x, y = routes[int(b.route[i])].position_at(float(b.distance[i]))
            b.x[i], b.y[i] = x, y


def step_ctx(match: Any, slot: int | None = 0) -> Any:
    from bloonsim.engine.phases import StepContext

    return StepContext(ms=match.state, gd=match.gd, tick=match.state.tick, slot=slot)


def run(match: Any, n: int, after: Callable[[int], Any] | None = None) -> None:
    """Step ``n`` ticks; ``after(tick)`` is called after each step with the index of the tick that just ran."""
    for _ in range(n):
        t = match.tick
        match.step()
        if after is not None:
            after(t)
        if match.result is not None:
            break


def run_until(match: Any, pred: Callable[[], bool], max_ticks: int) -> int | None:
    """Step until ``pred()`` holds after a step; returns that tick index (or None)."""
    for _ in range(max_ticks):
        t = match.tick
        match.step()
        if pred():
            return t
        if match.result is not None:
            return None
    return None


# ---------------------------------------------------------------------------------------------------------------
# Observation helpers (read the plain-data state)
# ---------------------------------------------------------------------------------------------------------------


def live_tasks(side: Any) -> list[Any]:
    return list(side.tasks.values()) + list(side.pending_tasks)


def projectiles(side: Any, owner_tower: int | None = None) -> list[Any]:
    return [t for t in live_tasks(side) if getattr(t, "kind", None) == "projectile"
            and (owner_tower is None or getattr(t, "owner_tower", None) == owner_tower)]


class ShotLog:
    """Records the ticks in which a tower created new projectiles (= fire ticks of its weapons)."""

    def __init__(self, side: Any, tower_id: int) -> None:
        self.side, self.tower_id = side, tower_id
        self.seen: set[int] = {p.id for p in projectiles(side, tower_id)}
        self.ticks: list[int] = []

    def __call__(self, tick: int) -> None:
        new = [p.id for p in projectiles(self.side, self.tower_id) if p.id not in self.seen]
        if new:
            self.seen.update(new)
            self.ticks.append(tick)


def diffs(xs: list[int]) -> list[int]:
    return [b - a for a, b in zip(xs, xs[1:])]


def bloon_type(gd: Any, side: Any, row: int) -> str:
    return gd.bloon_order[int(side.bloons.type_idx[row])]


def bloon_ids(side: Any) -> list[int]:
    b = side.bloons
    return [int(b.id[i]) for i in range(b.n) if bool(b.alive[i])]


def row_of(side: Any, bloon_id: int) -> int | None:
    b = side.bloons
    for i in range(b.n):
        if int(b.id[i]) == bloon_id and bool(b.alive[i]):
            return i
    return None


def only_tower(side: Any, type_name: str | None = None) -> Any:
    ts = [t for t in side.towers.values() if t.kind == "tower" and (type_name is None or t.type_name == type_name)]
    assert len(ts) == 1, ts
    return ts[0]


def events(match: Any, kind: Any, since: int = 0) -> list[Any]:
    return [e for e in match.state.events.events if e.kind is kind and e.tick >= since]


def results(match: Any, player: int | None = None) -> list[Any]:
    return [r for r in match.state.action_results if player is None or r.player == player]


def submit_and_step(match: Any, player: int, action: Any) -> Any:
    """Submit one action for the next tick, run that tick and return its ActionResult."""
    tick = match.tick
    match.submit(player, [action])
    match.step()
    rs = [r for r in match.state.action_results if r.tick == tick and r.player == player and r.action == action]
    assert rs, "no ActionResult recorded for the submitted action"
    r = rs[-1]
    reason = getattr(getattr(r, "reason", None), "name", "")
    if not r.accepted and reason == "UNSUPPORTED":  # the owning workstream has not landed this action yet
        raise NotImplementedError(f"{type(action).__name__}: {getattr(r, 'info', {})}")
    return r


def make_status(name: str, **kw: Any) -> Any:
    """A ``StatusInstance`` for status ``name``. Without ``remaining`` it has no timer (``permanent``, [WS4]);
    on a pre-WS4 checkout ``remaining=-1`` meant the same."""
    from bloonsim.engine.status import StatusInstance

    if "remaining" not in kw and "permanent" in {f.name for f in dataclasses.fields(StatusInstance)}:
        kw["permanent"] = True
    kw.setdefault("layers_left", -1)
    return StatusInstance(bit=constants.STATUS_FLAGS[name], remaining=kw.pop("remaining", -1.0), **kw)


def find_tasks(tasks: Iterable[Any], type_name: str) -> list[Any]:
    """Every TaskSpec of ``type_name`` in a task tree (depth-first, file order)."""
    out: list[Any] = []
    for t in tasks:
        if t.type == type_name:
            out.append(t)
        out.extend(find_tasks(t.children, type_name))
    return out


def all_sequences(p1: int, p2: int) -> list[tuple[int, ...]]:
    """Every purchase order reaching tiers (p1, p2): sequences of path indices (0 = path 1, 1 = path 2)."""
    from itertools import combinations

    n = p1 + p2
    out = []
    for pos in combinations(range(n), p1):
        seq = [1] * n
        for i in pos:
            seq[i] = 0
        out.append(tuple(seq))
    return out


def every_purchase_sequence(gd: Any) -> list[tuple[str, list[tuple[int, ...]]]]:
    """(tower, every legal purchase order of every legal combo) for each tower with sprite UpgradeLevels."""
    out = []
    for name in sorted(gd.towers):
        legal = sorted(gd.towers[name].legal_combos)
        if len(legal) <= 1:
            continue
        out.append((name, [s for a, b in legal for s in all_sequences(a, b)]))
    return out


# ---------------------------------------------------------------------------------------------------------------
# Route geometry (independent of engine.paths; research convention: Euclidean polyline + link gaps)
# ---------------------------------------------------------------------------------------------------------------


def route_def(gd: Any, map_name: str, side: str, node: int) -> Any:
    return gd.map(map_name).sides[side].route_from(node)


def point_at(points: Iterable[tuple[float, float]], distance: float) -> tuple[float, float]:
    pts = list(points)
    acc = 0.0
    for a, b in zip(pts, pts[1:]):
        seg = math.dist(a, b)
        if acc + seg >= distance and seg > 0:
            u = (distance - acc) / seg
            return (a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u)
        acc += seg
    return pts[-1]


def on_screen_distance(points: list[tuple[float, float]], margin: float = 20.0) -> float:
    """First distance along the polyline where the point is inside the 240x320 frame with ``margin``."""
    d = 0.0
    total = sum(math.dist(a, b) for a, b in zip(points, points[1:]))
    while d < total:
        x, y = point_at(points, d)
        if margin <= x <= 240 - margin and margin <= y <= 320 - margin:
            return d
        d += 1.0
    raise AssertionError("route never enters the frame")


def ticks(seconds: float) -> int:
    """float32 ticks needed for a timer to reach ``seconds`` (``elapsed >= threshold``)."""
    from ._oracle import ticks_until

    return ticks_until(seconds)


__all__ = [n for n in dir() if not n.startswith("_")] + ["DT"]
