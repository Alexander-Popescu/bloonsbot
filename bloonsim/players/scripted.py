"""Baseline scripted AI adversary.  [WS7]

A simple, deterministic, data-driven opponent (docs/strategy/02_base_behavior.md, 07_micro_optimizations.md):
* plays an explicit **build order**: towers, positions and upgrades in purchase order. Each step has an earliest
  round (``min_round``) and a deadline (``by_round``). From its deadline on, a step is *urgent*: eco stops until
  the step is bought. Positions come from the map masks through the data layer's placement test
  (``data.mask.mask_allows`` / ``footprints_overlap``) and are ranked by path coverage (:class:`SpotPlanner`).
  With the strategy flag ``opening_book`` (default on) a place step first tries its spot from the per-map opening
  book (``bloonsim/maps_ai/book.json``: the k-th place step of a tower type gets that type's k-th book spot);
* runs an **eco policy**: eco sends from a start round, picking the best eco per second of queue time (or a fixed
  preference list), keeping the 5-slot send queue busy without overfilling it;
* fires a **rush schedule** (e.g. the round-13 all-out, research/strategy/rushes.md §2.7): save from a round, then
  send a list of bloonsets, optionally with Bloon Boost and after selling towers;
* uses **Tower Boost** reactively (bloons deep on the track or a leak), **Red Hot Spikes** near the exit as a leak
  stopper or insurance, keeping the last use of each until a configured round;
* **collects its own bananas** with ``CollectAt`` once they have settled.

Strategies are OPPONENT scripts: JSON files in ``bloonsim/players/opponents/`` (:func:`opponent_script`,
:func:`load_strategy`; moved from ``players/strategies`` to ``eval/opponents`` on 2026-11-05 and here on 2026-11-07
when the evaluation harness was archived: the decision player never loads one,
``docs/decision/OVERHAUL_V2_SPEC_2026-11-05.md`` §5 (f); its own base is ``decision/bot_base.json``,
``decision.lines.bot_config``). The player sees only its
``MatchInfo`` and ``Observation``s and never a ``MatchState`` (it imports neither ``match.state`` nor
``match.match``). Static game knowledge (prices, ranges, map geometry) comes from ``GameData`` through
:class:`GameKnowledge`, exactly what a human player knows from the game's menus. It uses no randomness: equal
observations give equal actions. It is a sparring partner and a regression opponent, not a strong bot.

All thresholds here (danger fractions, settle distances, spot weights) are AI tuning parameters, not game
behaviour; game numbers come from ``GameData``.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Mapping, Sequence

import numpy as np

from bloonsim.constants import DT, MASK_PATH
from bloonsim.match.actions import (ActivatePower, CollectAt, PlaceTower, RejectReason, SellTower, SendBloons,
                                    SetTargeting, UpgradeTower, WithdrawBank)
from bloonsim.match.events import EventKind

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.actions import Action, ActionResult
    from bloonsim.match.observation import Observation, PowerView, SendOption, TowerView
    from bloonsim.players.base import MatchInfo

#: the hand-built OPPONENT scripts (meta, easy, bank_farmer, checkpoint_banker): the headless evaluation's scripted
#: opponents only (owner 2026-11-05: "only the newest strategy should ever work"; the bot never reads this directory)
#: (in ``bloonsim/eval/opponents`` until the evaluation harness was archived, 2026-11-07)
OPPONENT_DIR = Path(__file__).resolve().parent / "opponents"


def opponent_script(name: str) -> Path:
    """The JSON file of the opponent script ``name`` (``bloonsim/players/opponents/<name>.json``)."""
    return OPPONENT_DIR / f"{name}.json"


# ---- AI heuristics (tuning, not game behaviour) ----
#: Pending actions without a result after this many ticks are forgotten (results normally arrive next observation).
PENDING_TIMEOUT_TICKS = 600
#: After a QUEUE_FULL rejection, no sends for this many ticks.
QUEUE_FULL_BACKOFF_TICKS = 60
#: Each QUEUE_FULL multiplies the send-occupancy estimate by this (up to the max): the AI learns a slower queue.
QUEUE_SCALE_STEP = 1.3
QUEUE_SCALE_MAX = 4.0
#: After a rejected power activation, wait this many ticks before retrying that power.
POWER_RETRY_TICKS = 60
#: Farm spots: prefer at least this distance (px) from the path, then cluster near farms already placed.
FARM_PATH_CLEARANCE_PX = 40.0
FARM_CLUSTER_WEIGHT = 0.05
#: Route sampling step (px) for coverage scores.
ROUTE_SAMPLE_STEP_PX = 2.0
#: Two positions closer than this (px) count as the same spot (blacklists, tower identification).
SAME_SPOT_PX = 1.0
#: [dec-spot-margin] a scored spot (``SpotPlanner.choose``) must also pass the mask test at (x +- M, y) and (x, y +- M),
#: M = this many side px: a spot on the edge of the placeable area is refused by the client when the sim's mask is a
#: few units off (E10 match 1: four BombTower placements at (126, 210) / (138, 102) on patch reached the client and
#: nothing was bought; (134, 210) fails the sim mask). When no candidate passes it, ``choose`` falls back to the old
#: rule (the best mask-valid free spot), so a planner never loses its spot. Explicit (recorded pro) and book spots are
#: not margin-tested: they keep winning over a scored spot (``ScriptedPlayer._choose_spot``).
#: [dec-spot-margin-2] The rule is the live bot's only: ``SpotPlanner``'s and ``ScriptedPlayer.spot_margin``'s default
#: is 0, so every sim player keeps its spots (applied everywhere, the margin moved the park pro line's Ninja 8-12 px
#: off the path, the LinePlayer mirror lost a round, and the recorded decision fixtures stopped replaying); the live
#: runs (``live.run`` live / replay) build their player with ``make_search_player(spot_margin=SPOT_MARGIN_PX)``.
SPOT_MARGIN_PX = 8.0
#: Round phases that mean "between rounds" (case-insensitive). WS5's builder emits PRE_GAME / ROUND / BETWEEN / OVER.
BETWEEN_ROUND_PHASES = ("pre_game", "pregame", "between", "between_rounds", "waiting", "intermission")


# =====================================================================================================
# Configuration (loaded from strategies/*.json)
# =====================================================================================================

@dataclass(frozen=True, slots=True)
class BuildStep:
    """One build-order step: place or upgrade, gated by round/cash conditions.

    Steps run strictly in list order, so the list is the purchase order (upgrade paths included). A step is
    *eligible* from ``min_round`` and *urgent* from ``by_round`` (default: ``min_round``). An urgent step that is not
    affordable reserves its cost: eco stops until it is bought. A non-urgent step is bought only from spare cash.
    """

    kind: str  # "place" | "upgrade" | "sell" | "target" | "withdraw"
    tower: str = ""  # tower type for "place"
    ref: str = ""  # symbolic name of a placed tower (for later upgrades)
    path: int = 0
    position: tuple[float, float] | None = None  # None = choose automatically
    min_round: int = 0
    by_round: int | None = None  # deadline (urgent from this round); None = min_round
    spot: str = "coverage"  # "coverage" | "early" | "late" | "farm" | "any" (SpotPlanner policies)
    mode: str = ""  # targeting mode for "target"
    timing: str = "any"  # "any" | "between_rounds" (e.g. farm buys that should pay out next round)
    max_attempts: int = 4  # rejected/failed attempts before the step is skipped
    #: [pro-line-spots] the map side ("left" | "right") ``position`` was recorded on (a pro line's place step: the
    #: two sides of a map do not share legal spots). Set: ``position`` is used by a player on that side as-is and, on
    #: the other side, through the player's ``side_transform`` (the route-relative mirror, ``maps_ai.probook``) when
    #: the mirrored point is placeable, both until the engine refuses it (the next attempt chooses automatically). None =
    #: ``position`` applies on every side (today's rule). Omitted from the JSON while None (``lines._plain``)
    position_side: str | None = field(default=None, metadata={"omit_none": True})

    def deadline(self) -> int:
        return self.min_round if self.by_round is None else self.by_round


@dataclass(frozen=True, slots=True)
class RushSend:
    bloonset: str
    camo: bool = False
    regrow: bool = False
    count: int = 1


@dataclass(frozen=True, slots=True)
class Rush:
    """A scheduled attack. Eco pauses from ``save_from_round``; firing starts in round ``round`` after ``delay_s``
    once cash >= ``min_cash`` (or after ``max_wait_s``). Sends go out in list order for ``window_s`` seconds."""

    round: int
    sends: tuple[RushSend, ...] = ()
    name: str = ""
    save_from_round: int | None = None
    delay_s: float = 0.0
    min_cash: float = 0.0
    max_wait_s: float = 30.0
    window_s: float = 12.0
    bloon_boost: bool = False
    sell_refs: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class EcoPolicy:
    enabled: bool = True
    start_round: int = 0
    stop_round: int | None = None  # no eco sends from this round on
    choice: str = "throughput"  # "throughput" (eco per second of queue time) | "list" (``prefer`` order)
    prefer: tuple[str, ...] = ()
    min_eco_per_dollar: float = 0.035  # skip poor eco sends (WhiteSpaced, ZebraGroup, LeadGroup, RainbowGroup)
    max_income: float | None = None  # stop eco at this income
    max_sends_per_decision: int = 5
    pause_while_saving: bool = True  # no eco while a rush is saving/firing
    #: [pro-eco-rate] eco-send quota of the eco window: by the end of round ``r`` of a window that starts at
    #: ``from_round`` at most ``floor(sends_per_round x (r - from_round + 1))`` eco sends in that window (a plain
    #: scripted player has one window, from round 0). None = no quota (the per-decision limit only). Omitted from the
    #: JSON when None (``lines._plain``), so a policy without it serialises as before.
    sends_per_round: float | None = field(default=None, metadata={"omit_none": True})


@dataclass(frozen=True, slots=True)
class PowerPolicy:
    """Tower Boost / Red Hot Spikes trigger. ``danger``: RBE of own bloons past ``danger_fraction`` of their route
    >= ``min_rbe``, or a leak within ``leak_memory_s``. The last use waits until ``keep_one_until_round`` unless
    lives <= ``emergency_lives``."""

    enabled: bool = True
    danger_fraction: float = 0.6
    min_rbe: float = 30.0
    on_leak: bool = True
    leak_memory_s: float = 2.0
    keep_one_until_round: int = 0
    emergency_lives: int = 0
    min_towers: int = 1
    path_fraction: float = 0.85  # Red Hot Spikes: where on the sent route (0 = entrance, 1 = exit)
    insurance_rounds: tuple[int, ...] = ()  # Red Hot Spikes: place at the start of these rounds regardless


@dataclass(frozen=True, slots=True)
class DefencePolicy:
    """Reactive defence ("alert"). A trigger is a leak (``leak_lives`` or more lives lost within ``leak_window_s``) or
    own bloons past ``danger_fraction`` of their route with total RBE >= ``danger_rbe``. For ``alert_s`` seconds after
    the last trigger the player pauses eco (``pause_eco``) and buys defence early: the first not-done build step on a
    tower outside ``economy_towers`` with ``min_round <= round + pull_rounds`` is treated as urgent (bought before
    anything else, its cost reserved). ``low_lives``: at or below this many lives the alert never ends."""

    enabled: bool = False
    leak_lives: int = 1
    leak_window_s: float = 6.0
    danger_fraction: float = 0.7
    danger_rbe: float = 1e9
    alert_s: float = 12.0
    pause_eco: bool = True
    pull_rounds: int = 2
    low_lives: int = 0
    economy_towers: tuple[str, ...] = ("BananaFarm",)


@dataclass(frozen=True, slots=True)
class BananaPolicy:
    settle_px: float = 3.0  # a pickup that moved less than this since the last observation is clicked
    click_radius: float = 40.0  # one click is assumed to cover pickups this close (game radius is larger)
    expiry_margin_s: float = 1.5  # click unsettled pickups this close to expiry
    reclick_ticks: int = 30


@dataclass(frozen=True, slots=True)
class PowerNames:
    tower_boost: str = "TowerPower_Boost"
    bloon_boost: str = "BloonPower_Boost"
    red_hot_spikes: str = "TrackPower_RedHotSpikes"


@dataclass(frozen=True, slots=True)
class ScriptConfig:
    towers: tuple[str, ...] = ()
    build: tuple[BuildStep, ...] = ()
    eco_reserve: float = 0.0
    rush_schedule: tuple[tuple[int, tuple[str, ...]], ...] = ()  # (round, bloonsets): shorthand for ``rushes``
    collect_bananas: bool = True
    seed: int = 0  # reserved: the baseline uses no randomness
    extra: dict[str, object] = field(default_factory=dict)
    # ---- [WS7] additions ----
    name: str = ""
    description: str = ""
    eco: EcoPolicy = field(default_factory=EcoPolicy)
    rushes: tuple[Rush, ...] = ()
    tower_boost: PowerPolicy = field(default_factory=PowerPolicy)
    red_hot_spikes: PowerPolicy = field(default_factory=lambda: PowerPolicy(danger_fraction=0.8, min_rbe=20.0))
    defence: DefencePolicy = field(default_factory=DefencePolicy)
    bananas: BananaPolicy = field(default_factory=BananaPolicy)
    power_names: PowerNames = field(default_factory=PowerNames)
    think_every_ticks: int = 1  # decide at most this often (slower = easier opponent)
    queue_limit: int = 4  # own sends assumed queued at once (game limit 5; one slot of slack)
    #: [strategy2] at most this many sends per decision (0 = no limit). The occupancy estimate can run short (e.g.
    #: eco right after a boosted rush): one send per decision turns a burst of QUEUE_FULL rejections into one,
    #: after which the learned occupancy scale and the backoff take over. Decisions are 0.1 s apart, sends occupy
    #: the queue 0.4 s or more, so throughput is unchanged.
    sends_per_decision: int = 0
    price_margin: float = 0.0  # extra cash required before buying (absorbs price-estimate errors)
    grid_step: float = 4.0  # candidate placement grid (px)
    #: [MAPS] place towers on the opening book's spots (bloonsim/maps_ai/book.json) when the book has one for the
    #: step's tower type on this map side; other steps, and book spots that are taken or rejected, use SpotPlanner
    opening_book: bool = True

    def all_rushes(self) -> tuple[Rush, ...]:
        legacy = tuple(Rush(round=r, sends=tuple(RushSend(b) for b in sets), name=f"schedule@{r}")
                       for r, sets in self.rush_schedule)
        return tuple(sorted(self.rushes + legacy, key=lambda r: r.round))

    def loadout_towers(self) -> tuple[str, ...]:
        return self.towers


# ---- JSON loading ----

_NESTED: dict[str, type] = {"eco": EcoPolicy, "tower_boost": PowerPolicy, "red_hot_spikes": PowerPolicy,
                            "defence": DefencePolicy, "bananas": BananaPolicy, "power_names": PowerNames}


def _tuplify(v: Any) -> Any:
    if isinstance(v, list):
        return tuple(_tuplify(x) for x in v)
    return v


def _make(cls: type, data: Mapping[str, Any], where: str) -> Any:
    if not isinstance(data, Mapping):
        raise ValueError(f"{where}: expected an object, got {type(data).__name__}")
    names = {f.name for f in fields(cls)}
    unknown = [k for k in data if k not in names and not k.startswith("_")]
    if unknown:
        raise ValueError(f"{where}: unknown keys {sorted(unknown)} for {cls.__name__}")
    kw = {k: _tuplify(v) for k, v in data.items() if not k.startswith("_")}
    return cls(**kw)


def config_from_dict(data: Mapping[str, Any]) -> ScriptConfig:
    """Build a :class:`ScriptConfig` from a JSON object (keys starting with ``_`` are comments)."""
    d = {k: v for k, v in data.items() if not k.startswith("_")}
    kw: dict[str, Any] = {}
    for key, value in d.items():
        if key in _NESTED:
            kw[key] = _make(_NESTED[key], value, key)
        elif key == "build":
            kw[key] = tuple(_make(BuildStep, s, f"build[{i}]") for i, s in enumerate(value))
        elif key == "rushes":
            rushes = []
            for i, r in enumerate(value):
                r = dict(r)
                sends = tuple(_make(RushSend, s, f"rushes[{i}].sends[{j}]") for j, s in enumerate(r.pop("sends", ())))
                rushes.append(_make(Rush, {**r, "sends": sends}, f"rushes[{i}]"))
            kw[key] = tuple(rushes)
        elif key == "rush_schedule":
            kw[key] = tuple((int(r), tuple(sets)) for r, sets in value)
        elif key == "extra":
            kw[key] = dict(value)
        else:
            kw[key] = _tuplify(value)
    return validate_config(_make(ScriptConfig, kw, "strategy"))


STEP_KINDS = ("place", "upgrade", "sell", "target", "withdraw")
SPOT_POLICIES = ("coverage", "early", "late", "farm", "any")
STEP_TIMINGS = ("any", "between_rounds")
ECO_CHOICES = ("throughput", "list")


def validate_config(cfg: ScriptConfig) -> ScriptConfig:
    """Raise ValueError for malformed strategies (unknown kinds/policies, refs used before placement,
    duplicate refs). Returns ``cfg``."""
    placed: dict[str, int] = {}
    for i, s in enumerate(cfg.build):
        where = f"build[{i}]"
        if s.kind not in STEP_KINDS:
            raise ValueError(f"{where}: kind {s.kind!r} not in {STEP_KINDS}")
        if s.spot not in SPOT_POLICIES:
            raise ValueError(f"{where}: spot {s.spot!r} not in {SPOT_POLICIES}")
        if s.timing not in STEP_TIMINGS:
            raise ValueError(f"{where}: timing {s.timing!r} not in {STEP_TIMINGS}")
        if s.kind == "place":
            if not s.tower or not s.ref:
                raise ValueError(f"{where}: place needs 'tower' and 'ref'")
            if s.ref in placed:
                raise ValueError(f"{where}: ref {s.ref!r} already placed by build[{placed[s.ref]}]")
            placed[s.ref] = i
        else:
            if s.ref not in placed:
                raise ValueError(f"{where}: ref {s.ref!r} used before it is placed")
            if s.kind == "upgrade" and s.path not in (0, 1):
                raise ValueError(f"{where}: path must be 0 or 1")
            if s.kind == "target" and not s.mode:
                raise ValueError(f"{where}: target needs 'mode'")
    if cfg.eco.choice not in ECO_CHOICES:
        raise ValueError(f"eco.choice {cfg.eco.choice!r} not in {ECO_CHOICES}")
    for r in cfg.all_rushes():
        for s in r.sends:
            if s.count < 0:
                raise ValueError(f"rush {r.name or r.round}: negative count")
        for ref in r.sell_refs:
            if ref not in placed:
                raise ValueError(f"rush {r.name or r.round}: sell_refs {ref!r} is never placed")
    return cfg


def available_strategies() -> tuple[str, ...]:
    return tuple(sorted(p.stem for p in OPPONENT_DIR.glob("*.json")))


def load_strategy(name_or_path: str | Path) -> ScriptConfig:
    """Load the opponent script ``name`` (:func:`opponent_script`, e.g. ``"easy"``, ``"meta"``) or a JSON file
    path."""
    p = Path(name_or_path)
    if not p.suffix:
        p = opponent_script(str(name_or_path))
    with open(p, encoding="utf-8") as fh:
        data = json.load(fh)
    cfg = config_from_dict(data)
    if not cfg.name:
        cfg = replace(cfg, name=p.stem)
    return cfg


# =====================================================================================================
# Static game knowledge (from GameData; tests build it by hand)
# =====================================================================================================

Point = tuple[float, float]


@dataclass(slots=True)
class FieldGeometry:
    """Placement geometry of the player's own side (side-local mask px).

    ``routes``: each route is a tuple of polylines (one per path node, teleport gaps excluded); route 0 is the sent
    route. ``allows(tower, x, y)``: the mask placement test. ``overlaps(fp_new, p_new, fp_old, p_old)``: the pairwise
    tower overlap test. ``on_path(x, y)``: a track-power placement test (Red Hot Spikes). ``aircraft``: [t8-aircraft]
    per aircraft tower type its plane's pattern and reach (``maps_ai.spots.AircraftReach``): its coverage spot
    integrates the pattern over the track (:meth:`SpotPlanner.pattern_coverage`)."""

    routes: tuple[tuple[np.ndarray, ...], ...]
    allows: Callable[[str, float, float], bool]
    footprints: dict[str, Any]
    overlaps: Callable[[Any, Point, Any, Point], bool]
    on_path: Callable[[float, float], bool]
    width: float = 240.0
    height: float = 320.0
    aircraft: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_game_data(cls, gd: "GameData", map_name: str, side: str, tower_types: Sequence[str],
                       track_power_tower: str | None = None) -> "FieldGeometry":
        from bloonsim.data.mask import footprints_overlap, mask_allows

        mside = gd.map(map_name).sides[side]
        candidates = [mside.sent_route()] + [mside.route_from(n) for n in mside.spawn_nodes]
        seen: list[tuple[int, ...]] = []
        routes: list[tuple[np.ndarray, ...]] = []
        for r in candidates:
            if r.nodes in seen:
                continue
            seen.append(r.nodes)
            routes.append(tuple(np.asarray(mside.nodes[n].points, dtype=np.float64).reshape(-1, 2) for n in r.nodes))
        types = [t for t in tower_types if t in gd.towers]
        if track_power_tower and track_power_tower in gd.towers:
            types.append(track_power_tower)
        fps = {t: footprint_for(gd, t) for t in types}
        mask = mside.mask

        def allows(t: str, x: float, y: float) -> bool:
            fp = fps.get(t)
            return fp is not None and bool(mask_allows(mask, fp, x, y))

        def on_path(x: float, y: float) -> bool:
            if track_power_tower and track_power_tower in fps:
                return allows(track_power_tower, x, y)
            xi, yi = int(x), int(y)
            return 0 <= xi < mask.width and 0 <= yi < mask.height and bool(mask.at(xi, yi) & MASK_PATH)

        air = {t: a for t in types if (a := _aircraft_reach(gd, t)) is not None}
        return cls(routes=tuple(routes), allows=allows, footprints=fps, overlaps=footprints_overlap,
                   on_path=on_path, width=float(mask.width), height=float(mask.height), aircraft=air)


def footprint_for(gd: "GameData", tower: str) -> Any:
    """Placement footprint of a tower type: ``engine.placement.footprint_of`` (WS3) when implemented, else the
    same field mapping from the ``TowerDef`` (tools/decode_mask.tower_info)."""
    try:
        from bloonsim.engine.placement import footprint_of

        return footprint_of(gd, tower)
    except NotImplementedError:
        pass
    from bloonsim.data.mask import Footprint

    td = gd.towers[tower]
    return Footprint(in_water=td.can_be_placed_in_water, on_land=td.can_be_placed_on_land,
                     on_path=td.can_be_placed_on_path, anywhere=td.can_be_placed_anywhere,
                     can_be_overlapped=td.can_be_overlapped, use_radius=td.use_radius_placement,
                     radius=td.placement_radius, w=td.placement_w, h=td.placement_h)


def route_side_transform(gd: "GameData") -> Callable[[str, str, str, Point], Point | None]:
    """[pro-spots-side] A recorded spot of one map side on the other: the pro book's route-relative mirror
    (``maps_ai.probook.route_coords`` on the record side's routes, then ``mirror_point``: same route kind, same
    fraction along it, same offset, its sign flipped when the two routes turn opposite ways). Data (book_pro.json,
    every map's right-side pro data clusters vs the nearest left-side data cluster of the type, 110 pairs): the
    route mirror lands at median 28.8 px (37 % within 15 px), the point mirror (W - x, H - y) at 146 px, the point
    as-is at 91 px: the two sides of a map are neither one frame nor one point reflection. None when the point has
    no route coordinates or the map no routes."""
    from bloonsim.maps_ai import probook

    geo = probook.GameGeometry(gd)

    def transform(map_name: str, src: str, dst: str, p: Point) -> Point | None:
        rc = probook.route_coords(geo.routes(map_name, src), float(p[0]), float(p[1]))
        return None if rc is None else probook.mirror_point(geo, map_name, src, map_name, dst, rc)

    return transform


def _tower_range(gd: "GameData", tower: str) -> float:
    """The tower's base ``TargetRange``; [t8-aircraft] an aircraft tower (Ace, Heli: no weapon of its own, match 6
    put the Ace in a corner on range 0) has its plane's effective range (``maps_ai.spots.aircraft_reach``: Ace =
    the pattern radius 120, Heli = its gun's 78.125); the first weapon that hits bloons wins over a spawner
    (Engineer: nail gun 81.25, not the sentry spawner's 0.625; ``maps_ai.spots.weapons_range``)."""
    from bloonsim.maps_ai.spots import weapons_range

    try:
        rng = weapons_range(gd.resolved(tower, ()).weapons)
        if rng > 0.0:
            return rng
    except NotImplementedError:
        pass
    td = gd.towers[tower]
    for f in td.default_weapons:
        w = gd.weapons.get((tower, f)) if f else None
        if w is not None and "TargetRange" in w.params:
            return float(w.params["TargetRange"])
    ar = _aircraft_reach(gd, tower)
    return ar.effective_range if ar is not None else 0.0


def _aircraft_reach(gd: "GameData", tower: str) -> Any:
    from bloonsim.maps_ai.spots import aircraft_reach

    try:
        return aircraft_reach(gd, tower, ())
    except NotImplementedError:
        return None


@dataclass(slots=True)
class GameKnowledge:
    """What a player knows from the menus: prices, ranges, send sizes, bloon RBE, and the map's geometry."""

    tower_cost: dict[str, float]
    upgrade_prices: dict[str, tuple[tuple[float, ...], tuple[float, ...]]]
    tower_range: dict[str, float]
    send_occupancy_s: dict[str, float]  # seconds a send blocks the receiver's queue (estimate)
    bloon_rbe: dict[str, float]
    geometry: FieldGeometry | None = None
    price_modifier: float = 1.0
    dt: float = DT

    def place_cost(self, tower: str) -> float | None:
        c = self.tower_cost.get(tower)
        return None if c is None else c * self.price_modifier

    def upgrade_cost(self, tower: str, path: int, current_tier: int) -> float | None:
        prices = self.upgrade_prices.get(tower)
        if prices is None or not 0 <= path < len(prices) or current_tier >= len(prices[path]):
            return None
        return prices[path][current_tier] * self.price_modifier

    @classmethod
    def from_game_data(cls, gd: "GameData", map_name: str, side: str, towers: Sequence[str],
                       power_names: PowerNames = PowerNames()) -> "GameKnowledge":
        towers = tuple(t for t in towers if t in gd.towers)
        rhs = gd.powers.get(power_names.red_hot_spikes)
        rhs_tower = rhs.tower_type if rhs is not None else None
        # A send's bloon k spawns at about (k+1) x Interval and the next wave becomes head on the following tick
        # (WORK_BREAKDOWN §2 WS2, sent waves); the AI uses that as its queue-occupancy estimate.
        occupancy = {s.name: (s.quantity + 1) * s.interval + DT for s in gd.sends}
        return cls(
            tower_cost={t: float(gd.towers[t].base_cost) for t in towers},
            upgrade_prices={t: tuple(tuple(float(p) for p in path) for path in gd.towers[t].upgrade_prices)
                            for t in towers},  # type: ignore[misc]
            tower_range={t: _tower_range(gd, t) for t in towers},
            send_occupancy_s=occupancy,
            bloon_rbe={name: float(b.rbe) for name, b in gd.bloons.items()},
            geometry=FieldGeometry.from_game_data(gd, map_name, side, towers, rhs_tower),
            price_modifier=float(gd.rules.price_modifier),
        )


# =====================================================================================================
# Spot planner
# =====================================================================================================

def _sample_routes(routes: Sequence[Sequence[np.ndarray]], step: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Points every ``step`` px along each route, their route fraction (0..1) and route index."""
    pts: list[np.ndarray] = []
    fracs: list[np.ndarray] = []
    ridx: list[np.ndarray] = []
    for ri, route in enumerate(routes):
        segs: list[tuple[np.ndarray, np.ndarray, float]] = []
        for poly in route:
            poly = np.asarray(poly, dtype=np.float64).reshape(-1, 2)
            for a, b in zip(poly[:-1], poly[1:]):
                segs.append((a, b, float(np.hypot(*(b - a)))))
        total = sum(s[2] for s in segs)
        if total <= 0:
            continue
        acc = 0.0
        for a, b, ln in segs:
            n = max(1, int(math.ceil(ln / step)))
            t = (np.arange(n) + 0.5) / n
            pts.append(a[None, :] + (b - a)[None, :] * t[:, None])
            fracs.append((acc + t * ln) / total)
            ridx.append(np.full(n, ri))
            acc += ln
    if not pts:
        return np.zeros((0, 2)), np.zeros(0), np.zeros(0, dtype=np.int64)
    return np.concatenate(pts), np.concatenate(fracs), np.concatenate(ridx)


class SpotPlanner:
    """Ranks candidate tower centres on a grid by path coverage (path length within range, weighted by where on
    the route it is) and returns the best mask-valid, non-overlapping one whose four ``margin`` neighbours are
    mask-valid too (``margin`` px, default 0 = off; the live bot's :data:`SPOT_MARGIN_PX`; none such: the best
    mask-valid one). Deterministic: ties keep grid order (rows top to bottom, then x)."""

    def __init__(self, geom: FieldGeometry, grid_step: float = 4.0, sample_step: float = ROUTE_SAMPLE_STEP_PX,
                 margin: float = 0.0):
        self.geom = geom
        self.margin = float(margin)
        self._margin_ok: dict[str, np.ndarray] = {}  # tower -> per candidate: -1 unknown, 0 fails, 1 passes
        half = grid_step / 2.0
        xs = np.arange(half, geom.width, grid_step)
        ys = np.arange(half, geom.height, grid_step)
        gx, gy = np.meshgrid(xs, ys)
        self.cand = np.stack([gx.ravel(), gy.ravel()], axis=1)
        self.samples, self.frac, self.route_index = _sample_routes(geom.routes, sample_step)
        self.sample_step = sample_step
        self.grid_step = float(grid_step)
        self.grid_shape = (len(ys), len(xs))
        self._valid: dict[str, np.ndarray] = {}
        self._cov: dict[tuple[float, str], np.ndarray] = {}
        self._pcov: dict[tuple[str, str], np.ndarray] = {}
        #: [T11] per (tower, weighting): the flight path index that scored best at each candidate (-1: no path)
        self._pbest: dict[tuple[str, str], np.ndarray] = {}
        self._min_dist: np.ndarray | None = None

    # ---- cached per-candidate quantities ----
    def valid(self, tower: str) -> np.ndarray:
        v = self._valid.get(tower)
        if v is None:
            allows = self.geom.allows
            v = np.fromiter((bool(allows(tower, float(x), float(y))) for x, y in self.cand), dtype=bool,
                            count=len(self.cand))
            self._valid[tower] = v
        return v

    def _chunks(self, fn: Callable[[np.ndarray], np.ndarray]) -> np.ndarray:
        out = np.zeros(len(self.cand))
        if len(self.samples) == 0:
            return out
        for i in range(0, len(self.cand), 256):
            c = self.cand[i:i + 256]
            d2 = ((c[:, None, :] - self.samples[None, :, :]) ** 2).sum(axis=2)
            out[i:i + 256] = fn(d2)
        return out

    def min_dist(self) -> np.ndarray:
        if self._min_dist is None:
            if len(self.samples) == 0:
                self._min_dist = np.full(len(self.cand), np.inf)
            else:
                self._min_dist = np.sqrt(self._chunks(lambda d2: d2.min(axis=1)))
        return self._min_dist

    def _weights(self, weighting: str) -> np.ndarray:
        if weighting == "early":
            return 1.5 - self.frac
        if weighting == "late":
            return 0.5 + self.frac
        return np.ones_like(self.frac)

    def coverage(self, rng: float, weighting: str = "coverage") -> np.ndarray:
        key = (float(rng), weighting)
        cov = self._cov.get(key)
        if cov is None:
            w = self._weights(weighting)
            r2 = float(rng) ** 2
            cov = self._chunks(lambda d2: ((d2 <= r2) * w[None, :]).sum(axis=1)) * self.sample_step
            self._cov[key] = cov
        return cov

    def pattern_coverage(self, tower: str, weighting: str = "coverage") -> np.ndarray | None:
        """[t8-aircraft] Per candidate: the time average, over the plane's pattern around that runway
        (``geom.aircraft[tower].offsets``, rounded to the grid), of the (weighted) track length within the plane's
        weapon reach; None for a tower without an aircraft. Disc coverage is taken on a grid padded by the pattern
        (planes fly off the field) and shifted per pattern point. [T11] A plane that follows a path (the Ace) scores
        its best flight path per candidate (``decision.targeting.path_offsets``: the max over the three paths, the
        lowest index on a tie); :meth:`best_path` reads the path chosen at a spot."""
        ar = self.geom.aircraft.get(tower)
        if ar is None:
            return None
        key = (tower, weighting)
        cov = self._pcov.get(key)
        if cov is not None:
            return cov
        if len(self.samples) == 0:
            cov = self._pcov[key] = np.zeros(len(self.cand))
            self._pbest[key] = np.full(len(self.cand), -1, dtype=np.int64)
            return cov
        from bloonsim.decision.targeting import path_offsets

        paths = path_offsets(ar)
        covs = np.stack([self._offsets_coverage(offs, float(ar.reach), weighting) for _, offs in paths])
        best = np.argmax(covs, axis=0)  # the first maximum: the lowest path index on a tie
        cov = self._pcov[key] = covs[best, np.arange(covs.shape[1])]
        self._pbest[key] = np.asarray([paths[i][0] for i in range(len(paths))], dtype=np.int64)[best]
        return cov

    def best_path(self, tower: str, p: Point, weighting: str = "coverage") -> int | None:
        """[T11] The flight path :meth:`pattern_coverage` scored best at the candidate nearest ``p`` (None: no
        aircraft, or a plane that follows no path)."""
        if self.pattern_coverage(tower, weighting) is None:
            return None
        best = self._pbest[(tower, weighting)]
        i = int(np.argmin((self.cand[:, 0] - p[0]) ** 2 + (self.cand[:, 1] - p[1]) ** 2))
        v = int(best[i])
        return v if v >= 0 else None

    def _offsets_coverage(self, offsets: np.ndarray, reach: float, weighting: str) -> np.ndarray:
        """Per candidate: the time average over ``offsets`` of the (weighted) track length within ``reach``."""
        ny, nx = self.grid_shape
        step = self.grid_step
        off = np.rint(np.asarray(offsets, dtype=np.float64) / step).astype(np.int64)  # (k, 2) cells (dx, dy)
        x0, y0 = max(0, -int(off[:, 0].min())), max(0, -int(off[:, 1].min()))
        x1, y1 = max(0, int(off[:, 0].max())), max(0, int(off[:, 1].max()))
        half = step / 2.0
        ex = half + step * np.arange(-x0, nx + x1)
        ey = half + step * np.arange(-y0, ny + y1)
        gx, gy = np.meshgrid(ex, ey)
        pts = np.stack([gx.ravel(), gy.ravel()], axis=1)
        w = self._weights(weighting)
        r2 = float(reach) ** 2
        ext = np.zeros(len(pts))
        for i in range(0, len(pts), 512):
            d2 = ((pts[i:i + 512, None, :] - self.samples[None, :, :]) ** 2).sum(axis=2)
            ext[i:i + 512] = ((d2 <= r2) * w[None, :]).sum(axis=1)
        ext = ext.reshape(len(ey), len(ex)) * self.sample_step
        acc = np.zeros((ny, nx))
        for dx, dy in off:
            acc += ext[y0 + dy:y0 + dy + ny, x0 + dx:x0 + dx + nx]
        return (acc / len(off)).ravel()

    def track_share(self, tower: str, p: Point, rng: float = 0.0) -> float:
        """[t8-aircraft] Share of the sampled track length a tower at ``p`` reaches: an aircraft tower's whole pattern
        (the union of its discs, ``AircraftReach.covered``), any other tower's ``rng`` disc."""
        if len(self.samples) == 0:
            return 0.0
        ar = self.geom.aircraft.get(tower)
        if ar is not None:
            hit = ar.covered((float(p[0]), float(p[1])), self.samples)
        else:
            hit = ((self.samples[:, 0] - p[0]) ** 2 + (self.samples[:, 1] - p[1]) ** 2) <= float(rng) ** 2
        return float(hit.mean())

    def score(self, policy: str, rng: float, anchor: Point | None = None, tower: str | None = None) -> np.ndarray:
        """Per candidate score of ``policy``. Coverage policies: an aircraft ``tower`` integrates its pattern
        (:meth:`pattern_coverage`); [t8-aircraft] a range <= 0 never scores every cell 0 (match 6: the Ace on the
        first legal cell, the field's corner): it ranks by closeness to the track."""
        if policy == "farm":
            s = np.minimum(self.min_dist(), FARM_PATH_CLEARANCE_PX)
            if anchor is not None:
                s = s - FARM_CLUSTER_WEIGHT * np.hypot(self.cand[:, 0] - anchor[0], self.cand[:, 1] - anchor[1])
            return s
        if policy == "any":
            return np.zeros(len(self.cand))
        weighting = policy if policy in ("early", "late") else "coverage"
        if tower is not None:
            pc = self.pattern_coverage(tower, weighting)
            if pc is not None:
                return pc
        if not float(rng) > 0.0:
            return -self.min_dist()
        return self.coverage(rng, weighting)

    # ---- selection ----
    def is_free(self, tower: str, p: Point, occupied: Sequence[tuple[Any, Point]]) -> bool:
        fp = self.geom.footprints.get(tower)
        if fp is None:
            return True
        return not any(self.geom.overlaps(fp, p, ofp, op) for ofp, op in occupied if ofp is not None)

    def margin_ok(self, tower: str, p: Point, margin: float | None = None) -> bool:
        """The margin rule: the mask test holds at the four points ``margin`` px left, right, above and below ``p``
        (``margin`` default: this planner's; <= 0 always passes)."""
        m = self.margin if margin is None else float(margin)
        if m <= 0.0:
            return True
        allows = self.geom.allows
        x, y = float(p[0]), float(p[1])
        return all(bool(allows(tower, x + dx, y + dy)) for dx, dy in ((m, 0.0), (-m, 0.0), (0.0, m), (0.0, -m)))

    def _margin_at(self, tower: str, i: int) -> bool:
        a = self._margin_ok.get(tower)
        if a is None:
            a = self._margin_ok[tower] = np.full(len(self.cand), -1, dtype=np.int8)
        if a[i] < 0:
            a[i] = 1 if self.margin_ok(tower, (float(self.cand[i, 0]), float(self.cand[i, 1]))) else 0
        return bool(a[i])

    def choose(self, tower: str, policy: str, rng: float, occupied: Sequence[tuple[Any, Point]] = (),
               blacklist: Sequence[Point] = (), anchor: Point | None = None) -> Point | None:
        """The best-scoring mask-valid, free, not blacklisted candidate that passes :meth:`margin_ok`; when none
        passes it, the best one without the margin rule (the rule before dec-spot-margin); None when none is free."""
        valid = self.valid(tower)
        score = self.score(policy, rng, anchor, tower)
        order = np.argsort(-score, kind="stable")
        fallback: Point | None = None
        for i in order:
            if not valid[i]:
                continue
            p = (float(self.cand[i, 0]), float(self.cand[i, 1]))
            if any(math.hypot(p[0] - b[0], p[1] - b[1]) < SAME_SPOT_PX for b in blacklist):
                continue
            if not self.is_free(tower, p, occupied):
                continue
            if self.margin <= 0.0 or self._margin_at(tower, int(i)):
                return p
            if fallback is None:
                fallback = p
        return fallback

    def route_point(self, fraction: float, ok: Callable[[float, float], bool], route: int = 0) -> Point | None:
        """The sample point of ``route`` closest to ``fraction`` that passes ``ok`` (e.g. a path-pixel test)."""
        if len(self.samples) == 0:
            return None
        sel = np.nonzero(self.route_index == route)[0]
        if len(sel) == 0:
            sel = np.arange(len(self.samples))
        order = sel[np.argsort(np.abs(self.frac[sel] - fraction), kind="stable")]
        for i in order:
            x, y = float(self.samples[i, 0]), float(self.samples[i, 1])
            if ok(x, y):
                return (x, y)
        return None


# =====================================================================================================
# The player
# =====================================================================================================

@dataclass(slots=True)
class _Pending:
    action: Any
    tick: int
    kind: str  # "place" | "upgrade" | "sell" | "target" | "withdraw" | "send" | "power" | "collect"
    cost: float = 0.0
    step: int | None = None
    ref: str = ""
    queue_entry: list[int] | None = None  # [end_tick] for sends


@dataclass(slots=True)
class _RushState:
    phase: str = "pending"  # pending -> saving -> waiting -> firing -> done
    waiting_since: int | None = None
    fired_at: int | None = None
    remaining: list[int] = field(default_factory=list)


class _Budget:
    __slots__ = ("cash", "reserve")

    def __init__(self, cash: float) -> None:
        self.cash = cash
        self.reserve = 0.0

    @property
    def free(self) -> float:
        return self.cash - self.reserve

    def spend(self, amount: float) -> None:
        self.cash -= amount


class ScriptedPlayer:
    """Data-driven baseline opponent. ``ScriptedPlayer(load_strategy("meta"))``; see the module docstring."""

    name = "scripted"
    #: [dec-spot-margin-2] the margin rule of the scored spots (``SpotPlanner(margin=)``, read at :meth:`reset`): 0 in
    #: the sim; ``live.loop.make_search_player(spot_margin=)`` sets it, ``live.run`` passes :data:`SPOT_MARGIN_PX`
    spot_margin: float = 0.0

    def __init__(self, cfg: ScriptConfig | None = None, *, gd: "GameData | None" = None,
                 knowledge: GameKnowledge | None = None, name: str | None = None,
                 book: Mapping[str, Any] | None = None) -> None:
        self.cfg = validate_config(cfg or ScriptConfig())
        if name:
            self.name = name
        elif self.cfg.name:
            self.name = f"scripted:{self.cfg.name}"
        self._gd = gd
        self._knowledge_override = knowledge
        #: [pro-spots-side] ``(map, record_side, my_side, (x, y)) -> (x, y) | None``: a recorded spot of the other map
        #: side on this side (:meth:`_sided_position`). None at construction = :func:`route_side_transform` of the
        #: game data at :meth:`reset` (a game-data knowledge only); a synthetic knowledge keeps None (no transform:
        #: the other side's spot is dropped, the automatic choice, the rule before)
        self.side_transform: Callable[[str, str, str, Point], Point | None] | None = None
        self._book = book  # None = the packaged opening book (maps_ai/book.json)
        self._book_spots: dict[str, Point] = {}
        self._book_targeting: dict[str, str] = {}
        self._book_targeted: set[str] = set()
        self.knowledge: GameKnowledge | None = knowledge
        self.planner: SpotPlanner | None = None
        self.info: "MatchInfo | None" = None
        self.stats: dict[str, Any] = {}
        self.log: list[str] = []
        self._init_state()

    # ------------------------------------------------------------------ lifecycle
    def _init_state(self) -> None:
        cfg = self.cfg
        self._rushes = cfg.all_rushes()
        self._refs: dict[str, int] = {}
        self._ref_pos: dict[str, Point] = {}
        self._dead_refs: dict[str, bool] = {}
        self._step_done = [False] * len(cfg.build)
        self._step_skipped = [False] * len(cfg.build)
        self._step_attempts = [0] * len(cfg.build)
        self._step_target_tier = self._upgrade_targets(cfg.build)
        self._blacklist: dict[str, list[Point]] = {}
        #: [pro-spots-side] (tower, recorded point, record side, my side) -> the transformed point (None = none) and
        #: the keys already noted (one note per step)
        self._side_spots: dict[tuple[Any, ...], Point | None] = {}
        self._side_noted: set[tuple[Any, ...]] = set()
        self._pending: list[_Pending] = []
        self._queue: list[list[int]] = []  # [end_tick] per own send believed queued
        self._send_backoff_until = 0
        self._occupancy_scale = 1.0
        self._power_retry_at: dict[str, int] = {}
        self._rush_state = [_RushState(remaining=[s.count for s in r.sends]) for r in self._rushes]
        self._round_start_tick: dict[int, int] = {}
        self._last_round = -1
        self._last_leak_tick: int | None = None
        self._collect_prev: dict[int, Point] = {}
        self._clicked: dict[int, int] = {}
        self._insurance_done: dict[int, bool] = {}
        self._rhs_point: Point | None = None
        self._rhs_point_ready = False
        self._next_think = 0
        self._decision_out: list[_Pending] = []  # actions of the decision being built (sends_per_decision)
        self._lives_hist: list[tuple[int, int]] = []  # (tick, lives) at each decision, for the alert window
        self._alert_until = -1
        #: [pro-eco-rate] the eco quota's window (``EcoPolicy.sends_per_round``): its start round and the eco-rung
        #: sends made in it (rush and reaction sends are not counted); a line's window change resets it
        self._eco_quota_from = 0
        self._eco_quota_sent = 0
        self.alerts = 0  # alert triggers (stats)
        self.stats = {"issued": 0, "accepted": 0, "rejected": 0, "rejects": {}, "by_kind": {}}
        self.log = []

    @staticmethod
    def _upgrade_targets(build: Sequence[BuildStep]) -> list[int]:
        counts: dict[tuple[str, int], int] = {}
        out = []
        for s in build:
            if s.kind == "upgrade":
                k = (s.ref, s.path)
                counts[k] = counts.get(k, 0) + 1
                out.append(counts[k])
            else:
                out.append(0)
        return out

    def reset(self, info: "MatchInfo") -> None:
        self.info = info
        self._init_state()
        towers = self.cfg.towers or info.my_towers
        missing = [t for t in self.cfg.towers if t not in info.my_towers]
        if missing:
            self._note(f"strategy towers {missing} are not in the loadout {info.my_towers}; their steps are skipped")
        if self._knowledge_override is not None:
            self.knowledge = self._knowledge_override
        else:
            gd = self._gd
            if gd is None:
                from bloonsim.data.gamedata import load_game_data

                gd = load_game_data(mode=info.mode, ruleset=info.ruleset)
            if self.side_transform is None:
                self.side_transform = route_side_transform(gd)
            self.knowledge = GameKnowledge.from_game_data(gd, info.map_name, info.my_map_side,
                                                          tuple(dict.fromkeys(tuple(towers) + info.my_towers)),
                                                          self.cfg.power_names)
        geom = self.knowledge.geometry
        self.planner = SpotPlanner(geom, self.cfg.grid_step, margin=self.spot_margin) if geom is not None else None
        self._fine_planner: SpotPlanner | None = None  # half-step grid, built on the first failed search
        self._book_spots = {}
        #: ref -> targeting mode of the book's simulated pick (``book_sim.json``; the ``spot_rank.targeting``
        #: behaviour switch of the decision player): set once the tower stands (:meth:`_book_targeting_pending`)
        self._book_targeting: dict[str, str] = {}
        self._book_targeted: set[str] = set()
        if self.cfg.opening_book and self._knowledge_override is None and geom is not None:
            # the book is real-map geometry: only used when the knowledge comes from the game data
            from bloonsim.maps_ai.book import assign_refs, assign_targeting, load_book

            book = self._book if self._book is not None else load_book()
            self._book_spots = assign_refs(book, info.map_name, info.my_map_side, self.cfg.build)
            b = getattr(self, "behaviour", None)
            if b is not None and b.hooks.book_targeting():
                self._book_targeting = assign_targeting(book, info.map_name, info.my_map_side, self.cfg.build)

    # ------------------------------------------------------------------ main entry
    def act(self, obs: "Observation") -> Sequence["Action"]:
        if self.info is None:
            raise RuntimeError("ScriptedPlayer.act called before reset")
        self._ingest(obs)
        if obs.match_over or obs.tick < self._next_think:
            return ()
        self._next_think = obs.tick + max(1, self.cfg.think_every_ticks)
        budget = _Budget(float(obs.me.cash or 0.0) - sum(p.cost for p in self._pending))
        out: list[_Pending] = []
        self._decision_out = out
        self._update_alert(obs)
        self._powers(obs, out)
        self._rush(obs, budget, out)
        self._build(obs, budget, out)
        self._eco(obs, budget, out)
        self._bananas(obs, out)
        self._pending.extend(out)
        self.stats["issued"] += len(out)
        for p in out:
            self.stats["by_kind"][p.kind] = self.stats["by_kind"].get(p.kind, 0) + 1
        return tuple(p.action for p in out)

    # ------------------------------------------------------------------ observation bookkeeping
    def _note(self, msg: str) -> None:
        if len(self.log) < 500:
            self.log.append(msg)

    def _ingest(self, obs: "Observation") -> None:
        me = obs.player
        if obs.round != self._last_round:
            if obs.round > self._last_round:
                self._round_start_tick.setdefault(obs.round, obs.tick)
            self._last_round = obs.round
        for e in obs.events:
            if e.kind in (EventKind.LIVES_LOST, EventKind.BLOON_LEAKED) and (e.player == me or e.side == me):
                self._last_leak_tick = e.tick
        for r in obs.action_results:
            if r.player != me:
                continue
            if r.accepted:
                self.stats["accepted"] += 1
            else:
                self.stats["rejected"] += 1
                key = r.reason.value if r.reason is not None else "unknown"
                self.stats["rejects"][key] = self.stats["rejects"].get(key, 0) + 1
            for i, p in enumerate(self._pending):
                if p.action == r.action:
                    del self._pending[i]
                    self._on_result(p, r, obs)
                    break
        stale = [p for p in self._pending if obs.tick - p.tick > PENDING_TIMEOUT_TICKS]
        if stale:
            self._pending = [p for p in self._pending if obs.tick - p.tick <= PENDING_TIMEOUT_TICKS]
        self._queue = [q for q in self._queue if q[0] > obs.tick]
        self._resolve_refs(obs)

    def _my_towers(self, obs: "Observation") -> tuple["TowerView", ...]:
        return obs.my_board.towers or ()

    def _resolve_refs(self, obs: "Observation") -> None:
        towers = self._my_towers(obs)
        by_id = {t.id: t for t in towers}
        taken = {tid: ref for ref, tid in self._refs.items()}
        for ref, (x, y) in self._ref_pos.items():
            if ref in self._refs or self._dead_refs.get(ref):
                continue
            tower = self._ref_tower_type(ref)
            for t in towers:
                if t.id in taken or (tower and t.type_name != tower):
                    continue
                if math.hypot(t.x - x, t.y - y) < SAME_SPOT_PX:
                    self._refs[ref] = t.id
                    taken[t.id] = ref
                    break
        # [line-bound-m19] an open place step whose tower another rung bought (E10 match 19 t4709 buy:plan:1, t8759
        # sell:492+plan:2) binds to that unnamed tower, else the line places it again (t5427, t11021)
        track = getattr(self, "_place_track", None) or {}
        for i, s in enumerate(self.cfg.build):
            ref = s.ref
            if (s.kind != "place" or self._step_skipped[i] or self._step_done[i] or ref in self._refs
                    or self._dead_refs.get(ref) or ref in track
                    or any(p.kind == "place" and p.ref == ref for p in self._pending)):
                continue
            tower = self._ref_tower_type(ref)
            free = [t for t in towers if t.id not in taken and t.type_name == tower]
            if not free:
                continue
            pos = s.position
            t = min(free, key=lambda c: (math.hypot(c.x - pos[0], c.y - pos[1]) if pos else 0.0, c.id))
            self._refs[ref] = t.id
            taken[t.id] = ref
            self._step_done[i] = True
            self._note(f"tick {obs.tick}: step {i} ref {ref} bound to tower {t.id} ({tower}) placed outside the line")
        for ref, tid in list(self._refs.items()):
            if tid not in by_id and not self._dead_refs.get(ref):
                pending_place = any(p.kind == "place" and p.ref == ref for p in self._pending)
                if not pending_place:
                    self._dead_refs[ref] = True
                    self._note(f"tick {obs.tick}: tower {ref} (id {tid}) is gone")

    def _ref_unavailable(self, ref: str) -> bool:
        """True when ``ref`` will never name a tower: sold/gone, or its place step is missing or skipped."""
        if self._dead_refs.get(ref):
            return True
        places = [i for i, s in enumerate(self.cfg.build) if s.kind == "place" and s.ref == ref]
        return not places or all(self._step_skipped[i] for i in places)

    def _ref_tower_type(self, ref: str) -> str:
        for s in self.cfg.build:
            if s.kind == "place" and s.ref == ref:
                return s.tower
        return ""

    def _on_result(self, p: _Pending, r: "ActionResult", obs: "Observation") -> None:
        reason = r.reason
        if p.kind == "send":
            if not r.accepted:
                if p.queue_entry is not None and p.queue_entry in self._queue:
                    self._queue.remove(p.queue_entry)
                if reason is RejectReason.QUEUE_FULL:
                    # the receiver's queue drains slower than estimated: learn it, back off
                    self._occupancy_scale = min(QUEUE_SCALE_MAX, self._occupancy_scale * QUEUE_SCALE_STEP)
                    self._send_backoff_until = obs.tick + QUEUE_FULL_BACKOFF_TICKS
                    for q in self._queue:
                        q[0] += QUEUE_FULL_BACKOFF_TICKS
            return
        if p.kind == "power":
            if not r.accepted:
                self._power_retry_at[p.action.power] = obs.tick + POWER_RETRY_TICKS
            return
        if p.step is None:
            return
        i = p.step
        if r.accepted:
            if p.kind == "place":
                tid = r.info.get("tower_id") if isinstance(r.info, Mapping) else None
                if isinstance(tid, int):
                    self._refs[p.ref] = tid
                    self._dead_refs.pop(p.ref, None)
            elif p.kind == "sell":
                self._dead_refs[p.ref] = True
            if p.kind in ("sell", "target", "withdraw"):
                self._step_done[i] = True
            return
        fatal = {RejectReason.NOT_IN_LOADOUT, RejectReason.MAX_TIER, RejectReason.ILLEGAL_CROSSPATH,
                 RejectReason.UPGRADE_LOCKED, RejectReason.NOT_OWNER, RejectReason.INVALID_TARGET_MODE,
                 RejectReason.UNSUPPORTED}
        if p.kind == "place" and reason is RejectReason.INVALID_PLACEMENT:
            pa = p.action
            self._blacklist.setdefault(pa.tower, []).append((pa.x, pa.y))
            self._ref_pos.pop(p.ref, None)
        if p.kind in ("sell", "upgrade", "target", "withdraw") and reason is RejectReason.NO_SUCH_TOWER:
            self._dead_refs[p.ref] = True
            if p.kind == "sell":
                self._step_done[i] = True
                return
            fatal = fatal | {RejectReason.NO_SUCH_TOWER}
        if reason in fatal:
            self._skip(i, f"rejected {reason.value if reason else '?'}")
        elif reason is not RejectReason.INSUFFICIENT_CASH:
            self._fail(i, f"rejected {reason.value if reason else '?'}")

    def _fail(self, i: int, why: str) -> None:
        self._step_attempts[i] += 1
        if self._step_attempts[i] >= self.cfg.build[i].max_attempts:
            self._skip(i, f"{why} ({self._step_attempts[i]} attempts)")

    def _skip(self, i: int, why: str) -> None:
        if not self._step_skipped[i]:
            self._step_skipped[i] = True
            self._note(f"build step {i} {self.cfg.build[i]} skipped: {why}")

    # ------------------------------------------------------------------ helpers
    def _between_rounds(self, obs: "Observation") -> bool:
        return (obs.round_phase or "").lower() in BETWEEN_ROUND_PHASES or obs.round <= 0

    def _ticks_into_round(self, obs: "Observation") -> int:
        return obs.tick - self._round_start_tick.get(obs.round, obs.tick)

    def _dt(self) -> float:
        return self.knowledge.dt if self.knowledge is not None else DT

    def _power_views(self, obs: "Observation") -> dict[str, "PowerView"]:
        return {p.power: p for p in (obs.me.powers or ())}

    def _pending_kind(self, kind: str, **match: Any) -> bool:
        for p in self._pending:
            if p.kind == kind and all(getattr(p, k) == v for k, v in match.items()):
                return True
        return False

    def _tower_view(self, obs: "Observation", ref: str) -> "TowerView | None":
        tid = self._refs.get(ref)
        if tid is None:
            return None
        for t in self._my_towers(obs):
            if t.id == tid:
                return t
        return None

    # ------------------------------------------------------------------ powers
    def _power_usable(self, pv: "PowerView | None", pol: PowerPolicy, obs: "Observation") -> bool:
        if pv is None or not pol.enabled or pv.uses_left <= 0 or pv.ready_in > 0:
            return False
        if obs.tick < self._power_retry_at.get(pv.power, 0):
            return False
        if any(p.kind == "power" and p.action.power == pv.power for p in self._pending):
            return False
        if pv.uses_left == 1 and obs.round < pol.keep_one_until_round:
            lives = obs.me.lives
            if not (pol.emergency_lives > 0 and lives is not None and lives <= pol.emergency_lives):
                return False
        return True

    def _danger(self, obs: "Observation", pol: PowerPolicy) -> bool:
        k = self.knowledge
        rbe = 0.0
        for b in obs.my_board.bloons or ():
            if b.route_length > 0 and b.distance / b.route_length >= pol.danger_fraction:
                rbe += k.bloon_rbe.get(b.type_name, 1.0) if k is not None else 1.0
        if rbe >= pol.min_rbe:
            return True
        if pol.on_leak and self._last_leak_tick is not None:
            return obs.tick - self._last_leak_tick <= pol.leak_memory_s / self._dt()
        return False

    def _rhs_spot(self) -> Point | None:
        if not self._rhs_point_ready:
            self._rhs_point_ready = True
            if self.planner is not None and self.knowledge is not None and self.knowledge.geometry is not None:
                self._rhs_point = self.planner.route_point(self.cfg.red_hot_spikes.path_fraction,
                                                           self.knowledge.geometry.on_path)
        return self._rhs_point

    def _powers(self, obs: "Observation", out: list[_Pending]) -> None:
        names = self.cfg.power_names
        views = self._power_views(obs)
        tb = views.get(names.tower_boost)
        pol = self.cfg.tower_boost
        if (self._power_usable(tb, pol, obs) and len(self._my_towers(obs)) >= pol.min_towers
                and self._danger(obs, pol)):
            out.append(_Pending(ActivatePower(names.tower_boost), obs.tick, "power"))
        rhs = views.get(names.red_hot_spikes)
        pol = self.cfg.red_hot_spikes
        if self._power_usable(rhs, pol, obs):
            insurance = (obs.round in pol.insurance_rounds and not self._insurance_done.get(obs.round)
                         and not self._between_rounds(obs))
            if insurance or self._danger(obs, pol):
                spot = self._rhs_spot()
                if spot is not None:
                    if insurance:
                        self._insurance_done[obs.round] = True
                    out.append(_Pending(ActivatePower(names.red_hot_spikes, x=spot[0], y=spot[1]), obs.tick, "power"))

    # ------------------------------------------------------------------ reactive defence
    def _update_alert(self, obs: "Observation") -> None:
        pol = self.cfg.defence
        if not pol.enabled:
            return
        lives = obs.me.lives
        if lives is None:
            return
        window = int(round(pol.leak_window_s / self._dt()))
        hist = self._lives_hist
        hist.append((obs.tick, int(lives)))
        while hist and obs.tick - hist[0][0] > window:
            hist.pop(0)
        triggered = hist[0][1] - int(lives) >= max(1, pol.leak_lives)
        if not triggered and pol.danger_rbe < 1e9:
            k = self.knowledge
            rbe = 0.0
            for b in obs.my_board.bloons or ():
                if b.route_length > 0 and b.distance / b.route_length >= pol.danger_fraction:
                    rbe += k.bloon_rbe.get(b.type_name, 1.0) if k is not None else 1.0
            triggered = rbe >= pol.danger_rbe
        if (pol.low_lives > 0 and lives <= pol.low_lives) or triggered:
            if obs.tick > self._alert_until:
                self.alerts += 1
            self._alert_until = obs.tick + int(round(pol.alert_s / self._dt()))

    def _alerted(self, obs: "Observation") -> bool:
        return self.cfg.defence.enabled and obs.tick <= self._alert_until

    def _alert_step(self, obs: "Observation") -> int | None:
        """The defence step to buy now while alerted (see :class:`DefencePolicy`), or None."""
        pol = self.cfg.defence
        for i, s in enumerate(self.cfg.build):
            if self._step_skipped[i] or self._step_done[i]:
                continue
            if s.min_round > obs.round + pol.pull_rounds:
                return None
            if s.kind not in ("place", "upgrade") or s.timing != "any":
                continue
            if self._step_is_done(i, obs):
                continue
            if s.kind == "place":
                if s.tower in pol.economy_towers:
                    continue
                return i
            if self._ref_tower_type(s.ref) in pol.economy_towers:
                continue
            if self._tower_view(obs, s.ref) is not None:
                return i
        return None

    # ------------------------------------------------------------------ sends
    def _queue_capacity(self, obs: "Observation") -> int:
        if obs.tick < self._send_backoff_until:
            return 0
        limit = self.cfg.sends_per_decision
        if limit > 0:
            left = limit - sum(1 for p in self._decision_out if p.kind == "send")
            if left <= 0:
                return 0
        else:
            left = self.cfg.queue_limit
        visible = obs.opponent_board.incoming_sends
        if visible is not None:
            in_flight = sum(1 for p in self._pending if p.kind == "send")
            used = len(visible) + in_flight
        else:
            used = sum(1 for q in self._queue if q[0] > obs.tick)
        return max(0, min(left, self.cfg.queue_limit - used))

    def _issue_send(self, obs: "Observation", opt: "SendOption", camo: bool, regrow: bool, cost: float,
                    out: list[_Pending]) -> None:
        k = self.knowledge
        occ = k.send_occupancy_s.get(opt.bloonset, 1.0) if k is not None else 1.0
        start = max([obs.tick + 1] + [q[0] for q in self._queue])
        entry = [start + int(math.ceil(occ * self._occupancy_scale / self._dt())) + 1]
        self._queue.append(entry)
        out.append(_Pending(SendBloons(opt.bloonset, camo=camo, regrow=regrow), obs.tick, "send", cost=cost,
                            queue_entry=entry))

    @staticmethod
    def _send_cost(opt: "SendOption", camo: bool, regrow: bool) -> tuple[float | None, bool, bool]:
        """Cost of a send with modifiers; modifiers the menu doesn't offer are dropped."""
        cost = opt.cost
        if camo and opt.camo_cost is None:
            camo = False
        if regrow and opt.regrow_cost is None:
            regrow = False
        if camo and regrow:
            # camo and regrow multiply (research/bloon_sends.md: Cost x CamoCostMod x RegenCostMod)
            return (opt.camo_cost * opt.regrow_cost / cost if cost > 0 else None), camo, regrow
        if camo:
            return opt.camo_cost, camo, regrow
        if regrow:
            return opt.regrow_cost, camo, regrow
        return cost, camo, regrow

    def _eco(self, obs: "Observation", budget: _Budget, out: list[_Pending]) -> None:
        """The scripted eco decision: no eco while a scheduled rush saves or fires, or while the reactive-defence
        alert pauses it; otherwise :meth:`_eco_sends`."""
        if self.cfg.eco.pause_while_saving and self._rush_active():
            return
        if self._alerted(obs) and self.cfg.defence.pause_eco:
            return
        self._eco_sends(obs, budget, out)

    def _eco_sends(self, obs: "Observation", budget: _Budget, out: list[_Pending]) -> None:
        """Actuation of the eco policy (``cfg.eco``: its rounds, income cap and send choice) with the cash
        ``budget`` leaves free above ``cfg.eco_reserve``. No reflex reads here: the scripted player gates it in
        :meth:`_eco`, the decision player in its spend decision (``decision.player``)."""
        pol = self.cfg.eco
        if not pol.enabled or obs.round < pol.start_round:
            return
        if pol.stop_round is not None and obs.round >= pol.stop_round:
            return
        income = obs.me.income
        if pol.max_income is not None and income is not None and income >= pol.max_income:
            return
        cap = self._queue_capacity(obs)
        if cap <= 0:
            return
        # the ranking (decision/behaviour.py ``rank_eco_options``, the ``eco_choice`` hook): the policy's filter and
        # order; a decision player's behaviour (``self.behaviour``) may override the choice / ratio / per-decision
        # limit, a plain scripted player has none and ranks exactly by its policy
        from bloonsim.decision.behaviour import eco_sends_limit, rank_eco_options

        b = getattr(self, "behaviour", None)
        options = rank_eco_options(obs, pol, self.knowledge, behaviour=b)
        limit = eco_sends_limit(pol, b)
        left = self._eco_quota_left(obs)
        if left is not None:
            limit = min(limit, left)
        sent = 0
        while cap > 0 and sent < limit:
            spare = budget.free - self.cfg.eco_reserve
            pick = next((o for o in options if o.cost <= spare), None)
            if pick is None:
                break
            self._issue_send(obs, pick, False, False, pick.cost, out)
            budget.spend(pick.cost)
            cap -= 1
            sent += 1
            self._eco_quota_sent += 1

    # ---- [pro-eco-rate] the eco quota (``EcoPolicy.sends_per_round``) ----
    def _eco_quota_window(self, from_round: int) -> None:
        """The eco window now starts at ``from_round``: a different start resets the quota's send count."""
        if int(from_round) != self._eco_quota_from:
            self._eco_quota_from = int(from_round)
            self._eco_quota_sent = 0

    def _eco_quota_left(self, obs: "Observation") -> int | None:
        """The eco sends the quota still allows this round: ``floor(sends_per_round x (round - from_round + 1))``
        less the eco sends made in this window (>= 0); None when the policy has no quota."""
        spr = self.cfg.eco.sends_per_round
        if spr is None:
            return None
        n = int(obs.round) - self._eco_quota_from + 1
        return max(0, math.floor(float(spr) * n + 1e-9) - self._eco_quota_sent)

    # ------------------------------------------------------------------ rushes
    def _rush_active(self) -> bool:
        return any(s.phase in ("saving", "waiting", "firing") for s in self._rush_state)

    def _rush(self, obs: "Observation", budget: _Budget, out: list[_Pending]) -> None:
        dt = self._dt()
        for i, rush in enumerate(self._rushes):
            st = self._rush_state[i]
            if st.phase == "done":
                continue
            if st.phase in ("pending", "saving"):
                if obs.round > rush.round + 1:
                    st.phase = "done"
                    self._note(f"rush {rush.name or rush.round} missed (round {obs.round})")
                    continue
                if rush.save_from_round is not None and rush.save_from_round <= obs.round < rush.round:
                    st.phase = "saving"
                if (obs.round >= rush.round and not self._between_rounds(obs)
                        and self._ticks_into_round(obs) * dt >= rush.delay_s):
                    st.phase = "waiting"
                    st.waiting_since = obs.tick
            if st.phase == "waiting":
                waited = (obs.tick - (st.waiting_since or obs.tick)) * dt
                if budget.free >= rush.min_cash or waited >= rush.max_wait_s:
                    self._start_rush(obs, rush, st, out)
            if st.phase == "firing":
                self._fire_rush(obs, rush, st, budget, out)
                if all(n <= 0 for n in st.remaining) or (obs.tick - (st.fired_at or obs.tick)) * dt >= rush.window_s:
                    st.phase = "done"
            if st.phase in ("saving", "waiting", "firing"):
                break  # one rush at a time; later rushes wait

    def _start_rush(self, obs: "Observation", rush: Rush, st: _RushState, out: list[_Pending]) -> None:
        st.phase = "firing"
        st.fired_at = obs.tick
        for ref in rush.sell_refs:
            tv = self._tower_view(obs, ref)
            if tv is not None:
                out.append(_Pending(SellTower(tv.id), obs.tick, "sell", ref=ref))
                self._dead_refs[ref] = True
        if rush.bloon_boost:
            name = self.cfg.power_names.bloon_boost
            pv = self._power_views(obs).get(name)
            if pv is not None and pv.uses_left > 0 and pv.ready_in <= 0 and not any(
                    p.kind == "power" and p.action.power == name for p in self._pending):
                out.append(_Pending(ActivatePower(name), obs.tick, "power"))

    def _fire_rush(self, obs: "Observation", rush: Rush, st: _RushState, budget: _Budget,
                   out: list[_Pending]) -> None:
        cap = self._queue_capacity(obs)
        menu = {o.bloonset: o for o in obs.send_menu}
        for j, s in enumerate(rush.sends):
            while st.remaining[j] > 0 and cap > 0:
                opt = menu.get(s.bloonset)
                if opt is None or not opt.unlocked:
                    self._note(f"rush {rush.name or rush.round}: {s.bloonset} not available, dropped")
                    st.remaining[j] = 0
                    break
                cost, camo, regrow = self._send_cost(opt, s.camo, s.regrow)
                if cost is None or cost > budget.free:
                    return  # keep the order: wait for cash for this entry
                self._issue_send(obs, opt, camo, regrow, cost, out)
                budget.spend(cost)
                st.remaining[j] -= 1
                cap -= 1
            if st.remaining[j] > 0:
                return

    # ------------------------------------------------------------------ build order
    def _step_is_done(self, i: int, obs: "Observation") -> bool:
        if self._step_done[i]:
            return True
        s = self.cfg.build[i]
        if s.kind == "place":
            return s.ref in self._refs or bool(self._dead_refs.get(s.ref))
        if s.kind == "sell":
            return bool(self._dead_refs.get(s.ref))
        if s.kind == "upgrade":
            tv = self._tower_view(obs, s.ref)
            if tv is None:
                return False
            return (tv.p1 if s.path == 0 else tv.p2) >= self._step_target_tier[i]
        if s.kind == "target":
            tv = self._tower_view(obs, s.ref)
            return tv is not None and tv.targeting == s.mode
        return False

    def _next_step(self, obs: "Observation") -> int | None:
        for i in range(len(self.cfg.build)):
            if self._step_skipped[i]:
                continue
            if self._step_is_done(i, obs):
                self._step_done[i] = True
                continue
            return i
        return None

    def _occupied(self, obs: "Observation") -> list[tuple[Any, Point]]:
        k = self.knowledge
        fps = k.geometry.footprints if k is not None and k.geometry is not None else {}
        occ = [(fps.get(t.type_name), (t.x, t.y)) for t in self._my_towers(obs)]
        for p in self._pending:
            if p.kind == "place":
                occ.append((fps.get(p.action.tower), (p.action.x, p.action.y)))
        return occ

    def _choose_spot(self, obs: "Observation", s: BuildStep) -> Point | None:
        """The spot of a place step: the legal candidates in order (the step's explicit position, a sided one only on
        its side and until refused, :meth:`_sided_position`; else its book
        spot: ``maps_ai/book.json``, or ``book_sim.json`` when the decision player's behaviour says
        ``spot_rank.book = "simscore"``) go through the ``spot_rank`` hook (decision/behaviour.py; the default takes
        the first, i.e. the rule of main); none legal: the ``SpotPlanner``'s coverage choice, then a finer grid."""
        planner = self.planner
        black = self._blacklist.get(s.tower, [])
        if planner is None:
            return s.position if s.position_side is None else self._sided_position(s, black)
        occupied = self._occupied(obs)

        def legal(p: Point) -> bool:
            return bool(self.knowledge.geometry.allows(s.tower, p[0], p[1]) and planner.is_free(s.tower, p, occupied)
                        and not any(math.hypot(p[0] - b[0], p[1] - b[1]) < SAME_SPOT_PX for b in black))

        cands: list[tuple[str, Point]] = []
        if s.position is not None and s.position_side is None:
            p = (float(s.position[0]), float(s.position[1]))
            if legal(p):
                cands.append(("explicit", p))
        else:
            # [pro-line-spots] a sided position (a pro's recorded spot) on its side while not refused; otherwise
            # (other side, illegal here, refused once: blacklisted) the automatic choice: book spot, then SpotPlanner
            p = self._sided_position(s, black) if s.position is not None else None
            if p is not None and legal(p):
                cands.append(("explicit", p))
            else:
                p = self._book_spots.get(s.ref)
                if p is not None and legal(p):
                    cands.append(("book", p))
        if cands:
            b = getattr(self, "behaviour", None)
            return b.hooks.spot_rank(s, cands) if b is not None else cands[0][1]
        anchor = None
        same = [t for t in self._my_towers(obs) if t.type_name == s.tower]
        if same:
            anchor = (sum(t.x for t in same) / len(same), sum(t.y for t in same) / len(same))
        rng = self.knowledge.tower_range.get(s.tower, 0.0) if self.knowledge is not None else 0.0
        p = planner.choose(s.tower, s.spot, rng, occupied, black, anchor)
        if p is None and self.cfg.grid_step > 2.0:
            if self._fine_planner is None:
                self._fine_planner = SpotPlanner(planner.geom, self.cfg.grid_step / 2.0, margin=planner.margin)
            p = self._fine_planner.choose(s.tower, s.spot, rng, occupied, black, anchor)
        return p

    def _sided_position(self, s: BuildStep, black: Sequence[Point]) -> Point | None:
        """[pro-line-spots] ``s.position`` of a step with ``position_side``: as-is on that side; [pro-spots-side] on
        the other side the point through :attr:`side_transform` (E10 match 17, cards, left side: the right-side
        record's Farm / Chipper / Ace spots were all dropped and the coverage maximum used). None (the automatic
        choice: book spot, then SpotPlanner) when no transform is known or it gives nothing, when the transformed
        point fails the side's mask (``geometry.allows``), or when the engine already refused the point
        (``INVALID_PLACEMENT`` blacklists it, :meth:`_on_result`). One note per step."""
        if s.position is None or self.info is None or s.position_side is None:
            return None
        rec = (float(s.position[0]), float(s.position[1]))
        mine = self.info.my_map_side
        key = (s.tower, rec, s.position_side, mine)
        head = f"pro spot {s.tower} ({rec[0]:.1f}, {rec[1]:.1f}) from the {s.position_side} record"
        if mine == s.position_side:
            p, msg = rec, f"{head}, used as-is"
        else:
            if key not in self._side_spots:
                q = None
                if self.side_transform is not None:
                    try:
                        q = self.side_transform(self.info.map_name, s.position_side, mine, rec)
                    except Exception as e:  # noqa: BLE001 - a transform failure is the automatic choice, not a crash
                        self._note(f"{head}: side transform failed ({type(e).__name__}: {e})")
                self._side_spots[key] = None if q is None else (float(q[0]), float(q[1]))
            p = self._side_spots[key]
            if p is None:
                self._note_side(key, f"{head}: no {mine}-side transform, automatic choice")
                return None
            geom = self.knowledge.geometry if self.knowledge is not None else None
            if geom is not None and not geom.allows(s.tower, p[0], p[1]):
                self._note_side(key, f"{head}: mirrored ({p[0]:.1f}, {p[1]:.1f}) not placeable on the {mine} side, "
                                     "automatic choice")
                return None
            msg = f"{head}, mirrored to ({p[0]:.1f}, {p[1]:.1f}) on the {mine} side"
        if any(math.hypot(p[0] - b[0], p[1] - b[1]) < SAME_SPOT_PX for b in black):
            return None
        self._note_side(key, msg)
        return p

    def _note_side(self, key: tuple[Any, ...], msg: str) -> None:
        if key not in self._side_noted:
            self._side_noted.add(key)
            self._note(msg)

    def _book_targeting_pending(self, obs: "Observation") -> list[_Pending]:
        """The targeting changes of the book's simulated picks (:attr:`_book_targeting`) whose tower stands and is
        not yet in that mode: one ``SetTargeting`` per ref, issued once (no cash; a refused mode is not retried).
        Empty for every player without the behaviour switch."""
        out: list[_Pending] = []
        for ref, mode in self._book_targeting.items():
            if ref in self._book_targeted or not mode:
                continue
            tv = self._tower_view(obs, ref)
            if tv is None:
                continue
            self._book_targeted.add(ref)
            if tv.targeting == mode or any(p.kind == "target" and p.ref == ref for p in self._pending):
                continue
            out.append(_Pending(SetTargeting(tv.id, mode), obs.tick, "target", ref=ref))
        return out

    def _build(self, obs: "Observation", budget: _Budget, out: list[_Pending]) -> None:
        i = self._next_step(obs)
        if self._alerted(obs) and not any(p.kind in ("place", "upgrade") for p in self._pending):
            j = self._alert_step(obs)
            if j is not None:
                self._buy_step(obs, j, True, budget, out)
                return
        if i is None:
            return
        s = self.cfg.build[i]
        if obs.round < s.min_round:
            return
        if any(p.step == i for p in self._pending):
            return
        if s.timing == "between_rounds" and not self._between_rounds(obs):
            return
        urgent = obs.round >= s.deadline()
        if self._rush_active() and not urgent:
            return
        self._buy_step(obs, i, urgent, budget, out)

    def _buy_step(self, obs: "Observation", i: int, urgent: bool, budget: _Budget, out: list[_Pending]) -> None:
        s = self.cfg.build[i]
        if any(p.step == i for p in self._pending):
            return
        info = self.info
        if s.kind == "place":
            if info is not None and s.tower not in info.my_towers:
                self._skip(i, "tower not in loadout")
                return
            cost = self.knowledge.place_cost(s.tower) if self.knowledge is not None else None
            if cost is None:
                self._skip(i, "unknown tower cost")
                return
            cost += self.cfg.price_margin
            if cost > budget.free:
                if urgent:
                    budget.reserve += cost
                return
            spot = self._choose_spot(obs, s)
            if spot is None:
                self._fail(i, "no valid spot")
                return
            self._ref_pos[s.ref] = spot
            out.append(_Pending(PlaceTower(s.tower, spot[0], spot[1]), obs.tick, "place", cost=cost, step=i,
                                ref=s.ref))
            budget.spend(cost)
            return
        tv = self._tower_view(obs, s.ref)
        if tv is None:
            if self._ref_unavailable(s.ref):
                self._skip(i, f"tower {s.ref!r} does not exist")
            return
        if s.kind == "upgrade":
            tier = tv.p1 if s.path == 0 else tv.p2
            cost = self.knowledge.upgrade_cost(tv.type_name, s.path, tier) if self.knowledge is not None else None
            if cost is None:
                self._skip(i, f"no upgrade price for {tv.type_name} path {s.path} tier {tier + 1}")
                return
            cost += self.cfg.price_margin
            if cost > budget.free:
                if urgent:
                    budget.reserve += cost
                return
            out.append(_Pending(UpgradeTower(tv.id, s.path), obs.tick, "upgrade", cost=cost, step=i, ref=s.ref))
            budget.spend(cost)
        elif s.kind == "sell":
            out.append(_Pending(SellTower(tv.id), obs.tick, "sell", step=i, ref=s.ref))
        elif s.kind == "target":
            out.append(_Pending(SetTargeting(tv.id, s.mode), obs.tick, "target", step=i, ref=s.ref))
        elif s.kind == "withdraw":
            out.append(_Pending(WithdrawBank(tv.id), obs.tick, "withdraw", step=i, ref=s.ref))
        else:
            self._skip(i, f"unknown step kind {s.kind!r}")

    # ------------------------------------------------------------------ bananas
    def _bananas(self, obs: "Observation", out: list[_Pending]) -> None:
        if not self.cfg.collect_bananas:
            return
        pol = self.cfg.bananas
        cols = obs.my_board.collectables or ()
        prev = self._collect_prev
        seen: dict[int, Point] = {}
        clicks: list[Point] = []
        for c in sorted(cols, key=lambda c: (c.expires_in, c.id)):
            seen[c.id] = (c.x, c.y)
            p = prev.get(c.id)
            settled = p is not None and math.hypot(c.x - p[0], c.y - p[1]) <= pol.settle_px
            if not (settled or c.expires_in <= pol.expiry_margin_s):
                continue
            last = self._clicked.get(c.id)
            if last is not None and obs.tick - last < pol.reclick_ticks:
                continue
            self._clicked[c.id] = obs.tick
            if any(math.hypot(c.x - x, c.y - y) <= pol.click_radius for x, y in clicks):
                continue
            clicks.append((c.x, c.y))
        self._collect_prev = seen
        self._clicked = {cid: t for cid, t in self._clicked.items() if cid in seen}
        out.extend(_Pending(CollectAt(x, y), obs.tick, "collect") for x, y in clicks)


def scripted_player(strategy: str | Path = "meta", **kwargs: Any) -> ScriptedPlayer:
    """Convenience: ``ScriptedPlayer(load_strategy(strategy), **kwargs)``."""
    return ScriptedPlayer(load_strategy(strategy), **kwargs)
