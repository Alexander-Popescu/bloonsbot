"""The defender's reactions to a rush, and the one reaction policy shared by the forks and the live player (B3).

The instant reaction policy (moved verbatim out of ``decision/reactions.py``, 2026-11-07; that shim is gone, importers
use this module). The placement candidates (``placement_candidates``, ``_place_planner``) moved to
:mod:`bloonsim.maps_ai.placement`; the eco towers and their sell-back live in :mod:`bloonsim.economy.sells`.

Two parts:

* **Reaction catalogue** (:func:`reaction_catalogue`): what the defending player can actually execute at this moment,
  read from a (belief) state: its Tower and Track powers with a use left (Tower Boost and its variants, Red Hot
  Spikes, glue / acid / bundles / pineapples / lightning piles placed on its sent route, Glue Storm, Spike Storm,
  Shield, Juggerlanche), selling its eco towers to fund upgrades (``sell_buy``), emergency purchases from a candidate
  list (the base plan's next steps and single upgrades / new towers, funded by cash and, when short, eco sells:
  ``buy:<label>``), targeting changes of its attack towers (``target:Strong`` / ``target:First``) and ability use
  (``abilities``). Bloon, Economy and Sabotage powers act on the opponent or the economy and are not defensive
  reactions. Each :class:`Reaction` carries its actions, fixed when the catalogue is built (the fork and the live
  player issue the same actions), and a ``price`` (scarce resources: a free targeting change before a power use
  before an eco sell).
* **The policy** (:class:`ReactionPolicy`): one object owned by the live player. The vulnerability finder arms
  copies of it (:meth:`ReactionPolicy.fork_copy`) with candidate reaction sets inside its forks; the live player arms
  the set the finder chose (:meth:`ReactionPolicy.arm`) and calls :meth:`ReactionPolicy.live` at every decision.
  Both run the same :meth:`ReactionPolicy.decide` on a :class:`ReactionView` of the same observable facts, so the
  fork's held / not-held verdict is the outcome of what the player will really do:

  - *trigger*: the opponent's sends whose first bloon appeared on our track (``Observation.own_field_sends``
    entries flagged ``new``; the forks see the same fact at the same decision: :class:`.vulnfinder.VulnForker`)
    enter a sliding window of ``window_s``; the policy triggers at the first decision where the window holds the
    arming's :class:`Trigger` (chosen by the finder per think, the same object in its forks and the live arming):
    the RBE gate (``gate_rbe``, at least ``min_rbe``: a rush, not an eco send) always, plus for a ``class`` trigger
    a wave of a judged plan's bloon class (its first spawn) and for a ``price`` trigger the waves' plain price
    reaching the rush threshold; or (``on_leak``) where our lives dropped since the previous decision;
  - *delay*: it acts ``delay_ticks`` after the trigger (the bot sees the rush, then reacts), at its decision
    cadence; the armed set is active only from ``armed_from`` (the tick the think's result applies);
  - *actions*: every armed reaction's actions, in order (sells before purchases), once; an action refused because
    it was not possible yet (power cooling down, cash) is re-issued at the next decision, at most
    ``retries`` times; [dec-react-cash, 2026-10-31] with our cash in the view (``ReactionView.cash``: the live player
    and the forks) a ``buy`` / ``sell_buy`` whose ``cash_need`` the cash does not cover waits whole (sells included)
    until it does, an action refused ``insufficient_cash`` is re-issued only once the cash covers its price, both at
    most ``retries`` decisions and dropped by a re-arming that leaves their reaction out; a second power waits out
    the rules' global power cooldown (Arena) instead of being refused ``power_locked``;
  - *keep-last rule* (the scripted boost policy, ``meta.json`` ``keep_one_until_round``): a power's last use is not
    in the catalogue before that round unless our lives are at most ``emergency_lives``; the fork and the live
    player read the rule from the same :class:`ReactionConfig`.

The kill finder (:mod:`.killfinder`) models the *opponent's* reactions with the shared helpers here
(:func:`rhs_point`, :func:`sell_buy_actions`, :data:`ECO_TOWERS`).
"""

from __future__ import annotations

import math
from collections import OrderedDict
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Iterable, Mapping, Sequence

from bloonsim.analysis._core import TOWER_BOOST
from bloonsim.economy.sells import ECO_GROUP_SETS, ECO_TOWERS, _towers, sell_values

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.actions import Action
    from bloonsim.match.observation import Observation
    from bloonsim.match.state import MatchState

RED_HOT_SPIKES = "TrackPower_RedHotSpikes"
#: Red Hot Spikes (and other placed track powers): fraction of the defender's sent route
RHS_FRACTION = 0.85
#: power categories whose powers help the defender's own field
DEFENSIVE_CATEGORIES: tuple[str, ...] = ("Tower", "Track")
#: reject reasons worth a retry at the next decision (the action may become possible). Not ``ability_not_ready``
#: (round 11 fix): the catalogue offers only abilities ready now, and a refused one is not re-issued (snowy_castle
#: r11a2: a cooling ability re-issued every decision, 31 times per arming)
RETRY_REASONS: frozenset[str] = frozenset({"power_not_ready", "power_locked", "insufficient_cash"})
#: how long the live policy remembers the opponent waves seen on our track (``ReactionPolicy.recent_classes``)
ECO_MEMORY_TICKS = 300 * 60


# ------------------------------------------------------------------------------------------------------------------
# shared helpers (also used by the kill finder for the opponent's reactions)
# ------------------------------------------------------------------------------------------------------------------

_TRACK_POINTS: dict[tuple[Any, ...], tuple[float, float] | None] = {}
_TRACK_PLANNERS: dict[tuple[str, str, str], tuple[Any, Any]] = {}
#: a point of the first natural route within this many px of every other natural route is on their shared track
SHARED_TRACK_PX = 8.0


def track_planner(gd: "GameData", map_name: str, map_side: str, power: str = RED_HOT_SPIKES) -> tuple[Any, Any] | None:
    """(FieldGeometry, SpotPlanner at 8 px) of ``map_side`` for track power ``power``'s placement test (cached); None
    without the power. The geometry's routes are the sent route (index 0), then the spawn nodes' routes, duplicates
    dropped (:func:`route_index`)."""
    key = (power, map_name, map_side)
    if key not in _TRACK_PLANNERS:
        from bloonsim.maps_ai.placement import FieldGeometry, SpotPlanner

        pd = gd.powers.get(power)
        if pd is None:
            return None
        geom = FieldGeometry.from_game_data(gd, map_name, map_side, (), pd.tower_type)
        _TRACK_PLANNERS[key] = (geom, SpotPlanner(geom, 8.0))
    return _TRACK_PLANNERS[key]


def route_index(gd: "GameData", map_name: str, map_side: str, node: int) -> int | None:
    """The index in ``FieldGeometry.routes`` of the route that starts at path node ``node`` (its dedupe order: the
    sent route, then each spawn node's route); None when the route is not among them."""
    ms = gd.map(map_name).sides[map_side]
    seen: list[tuple[int, ...]] = []
    for r in [ms.sent_route()] + [ms.route_from(n) for n in ms.spawn_nodes]:
        if r.nodes not in seen:
            seen.append(r.nodes)
    want = ms.route_from(int(node)).nodes
    return seen.index(want) if want in seen else None


def track_point(gd: "GameData", map_name: str, map_side: str, power: str = RED_HOT_SPIKES,
                fraction: float = RHS_FRACTION, route_nodes: Sequence[int] | None = None
                ) -> tuple[float, float] | None:
    """A valid placement spot for track power ``power`` near ``fraction`` of a route's length (cached). Default: our
    sent route (the leak path of his sends). ``route_nodes``: the start nodes of the routes to cover (the natural
    round's spawn nodes, ``decision_core.opening.natural_nodes``): the point at ``fraction`` of the first one's
    length, preferring the points it shares with every other one (within :data:`SHARED_TRACK_PX`)."""
    nodes = tuple(int(n) for n in route_nodes) if route_nodes else ()
    key = (power, map_name, map_side, int(round(fraction * 1000)), nodes)
    if key not in _TRACK_POINTS:
        pl = track_planner(gd, map_name, map_side, power)
        if pl is None:
            _TRACK_POINTS[key] = None
        else:
            geom, sp = pl
            if not nodes:
                _TRACK_POINTS[key] = sp.route_point(fraction, geom.on_path)
            else:
                _TRACK_POINTS[key] = _route_nodes_point(gd, map_name, map_side, geom, sp, fraction, nodes)
    return _TRACK_POINTS[key]


def _route_nodes_point(gd: "GameData", map_name: str, map_side: str, geom: Any, sp: Any, fraction: float,
                       nodes: tuple[int, ...]) -> tuple[float, float] | None:
    import numpy as np

    idx = [route_index(gd, map_name, map_side, n) for n in nodes]
    idx = [i for i in idx if i is not None]
    if not idx:
        return sp.route_point(fraction, geom.on_path)
    first, others = idx[0], sorted(set(idx[1:]) - {idx[0]})
    if others:
        sel = np.nonzero(sp.route_index == first)[0]
        shared = []
        for i in sel:
            p = sp.samples[i]
            ok = True
            for o in others:
                q = sp.samples[sp.route_index == o]
                if len(q) == 0 or float(np.min(np.hypot(q[:, 0] - p[0], q[:, 1] - p[1]))) > SHARED_TRACK_PX:
                    ok = False
                    break
            if ok:
                shared.append(int(i))
        order = sorted(shared, key=lambda i: (abs(float(sp.frac[i]) - float(fraction)), i))
        for i in order:
            x, y = float(sp.samples[i, 0]), float(sp.samples[i, 1])
            if geom.on_path(x, y):
                return (x, y)
    return sp.route_point(fraction, geom.on_path, route=first)


def rhs_point(gd: "GameData", map_name: str, map_side: str, fraction: float = RHS_FRACTION
              ) -> tuple[float, float] | None:
    """A valid Red Hot Spikes spot on ``map_side``'s sent route near ``fraction`` of its length (cached)."""
    return track_point(gd, map_name, map_side, RED_HOT_SPIKES, fraction)


def sell_buy_actions(ms: "MatchState", gd: "GameData", side: int, *, eco_types: Iterable[str] = ECO_TOWERS,
                     cash: float | None = None, sell: bool = True, with_cost: bool = False) -> Any:
    """(sells, upgrades): the eco towers' SellTower actions and the upgrades ``side`` can then afford (its cash, or
    ``cash``, plus the sell values), cheapest legal upgrade first (repeatedly, over every attack tower).
    ``sell=False``: no sells, the upgrades the cash alone buys (the kill finder's ``income`` reaction).
    ``with_cost``: (sells, upgrades, each upgrade's price in order)."""
    from bloonsim.data.upgrades import is_legal_combo, tiers_of
    from bloonsim.fast.bridge import upgrade_native
    from bloonsim.match.actions import SellTower, UpgradeTower

    eco = {t for t in eco_types if t in gd.towers}
    total = float(ms.players[side].cash) if cash is None else float(cash)
    sells = []
    for tid, v in (sell_values(ms, gd, side, eco) if sell else ()):
        sells.append(SellTower(tid))
        total += v
    towers = _towers(ms, gd, side)
    pm = float(gd.rules.price_modifier)
    tiers = {t.id: list(tiers_of(tuple(t.upgrade_seq))) for t in towers if t.type_name not in eco}
    types = {t.id: t.type_name for t in towers}
    seqs = {t.id: tuple(t.upgrade_seq) for t in towers}  # [dec-native-guard] purchase orders (upgrade_native)
    ups = []
    prices_out: list[float] = []
    while True:
        best = None
        for tid, (p1, p2) in tiers.items():
            td = gd.towers[types[tid]]
            for path, (n1, n2) in ((0, (p1 + 1, p2)), (1, (p1, p2 + 1))):
                tier = (p1, p2)[path]
                prices = td.upgrade_prices[path] if path < len(td.upgrade_prices) else ()
                if tier >= len(prices) or not is_legal_combo(gd, types[tid], n1, n2):
                    continue
                c = float(prices[tier]) * pm
                if (c <= total and (best is None or (c, tid, path) < best[:3])
                        and upgrade_native(gd, types[tid], seqs[tid], path)):
                    best = (c, tid, path)  # never an upgrade the C++ engine refuses (NATIVE_GAPS §6a)
        if best is None:
            break
        c, tid, path = best
        total -= c
        prices_out.append(float(c))
        tiers[tid][path] += 1
        seqs[tid] = seqs[tid] + (path,)
        ups.append(UpgradeTower(tid, path))
    if with_cost:
        return sells, ups, prices_out
    return sells, ups


def upgrades_native(ms: "MatchState", gd: "GameData", side: int, actions: Iterable[Any]) -> bool:
    """[dec-native-guard] Whether every UpgradeTower of ``actions``, applied in order to ``side``'s towers in
    ``ms``, upgrades into a tier the C++ engine runs (``bridge.upgrade_native``; a fork carrying a refused one dies at
    its first step: docs/simulator/NATIVE_GAPS_2026-10-22.md §3). Other actions, and upgrades of a tower id not on
    the board, pass."""
    from bloonsim.fast.bridge import upgrade_native
    from bloonsim.match.actions import UpgradeTower

    towers = ms.sides[int(side)].towers
    after: dict[int, tuple[str, tuple[int, ...]]] = {}
    for a in actions:
        if not isinstance(a, UpgradeTower):
            continue
        tid = int(a.tower_id)
        cur = after.get(tid)
        if cur is None:
            t = towers.get(tid)
            if t is None:
                continue
            cur = (str(t.type_name), tuple(t.upgrade_seq))
        if not upgrade_native(gd, cur[0], cur[1], int(a.path)):
            return False
        after[tid] = (cur[0], cur[1] + (int(a.path),))
    return True


def tower_damage(gd: Any, tower: str, p1: int = 0, p2: int = 0) -> tuple[frozenset[str], bool] | None:
    """(the damage types a tower at tiers ``p1``-``p2`` deals, whether it targets camo) from its resolved active
    weapons and its aircraft: every ``Damage`` task reachable (a node's ``DisabledTasks`` children skipped: the base
    Dart's terminate-explosion), ``""`` for a damage-over-time status (``DamageRate`` > 0: the Bloonchipper's shred,
    typeless). Empty: the tower pops nothing (a farm, a village, the base Glue). None: not resolvable."""
    try:
        r = gd.resolved(tower, (0,) * int(p1) + (1,) * int(p2))
    except Exception:  # noqa: BLE001 - an unknown tower or an illegal combo
        return None
    kinds: set[str] = set()

    def walk(tasks: Sequence[Any]) -> None:
        for t in tasks:
            if t.type == "Damage":
                kinds.add(str(t.params.get("DamageType", "") or ""))
            elif t.type == "StatusEffect" and float(t.params.get("DamageRate", 0) or 0) > 0:
                kinds.add("")
            off = {int(i) for i in (t.params.get("DisabledTasks") or ())}
            walk([c for i, c in enumerate(t.children) if i not in off])

    camo = False
    for rt in (r, getattr(r, "aircraft", None)):
        if rt is None:
            continue
        camo = camo or bool(rt.can_target_camo)
        for i, w in enumerate(rt.weapons):
            if w is not None and (i >= len(rt.active_slots) or rt.active_slots[i]):
                walk(w.tasks)
    return frozenset(kinds), camo


def pops(damage: tuple[frozenset[str], bool] | None, bloon: Any, camo: bool) -> bool:
    """Whether a tower of ``damage`` (:func:`tower_damage`) can pop ``bloon`` (a ``BloonDef``; ``camo``: the camo
    variant): it sees it and one of its damage types is typeless or outside the bloon's immunity. An unresolved tower
    (None) counts as popping (the rule never fires on a tower it cannot read)."""
    if damage is None:
        return True
    kinds, sees_camo = damage
    if camo and not sees_camo:
        return False
    imm = getattr(bloon, "damage_immunity", frozenset())
    return any(k == "" or k not in imm for k in kinds)


#: [react-field-fit] (id(gd), tower type, path-1 tier, path-2 tier) -> (sees camo, pops lead); None = unresolved
_POPS: dict[tuple[int, str, int, int], tuple[bool, bool] | None] = {}


def tower_pops(gd: "GameData", tower: str, p1: int, p2: int) -> tuple[bool, bool] | None:
    """[react-field-fit] (sees camo, pops lead) of ``tower`` at tiers ``p1-p2`` from the game data's resolved weapons
    (:func:`tower_damage` / :func:`pops`: a damage type outside the Lead bloon's ``damage_immunity``, the
    tower's or its aircraft's ``can_target_camo``); None when the tower does not resolve (never filtered). E.g. the
    data: Bloonchipper x-0 sees no camo, x-1+ does, every tier pops lead; MonkeyAce sees camo from x-2, pops lead
    from x-1 (path 2) or 4-0."""
    k = (id(gd), str(tower), int(p1), int(p2))
    if k in _POPS:
        return _POPS[k]
    try:
        d = tower_damage(gd, str(tower), int(p1), int(p2))
    except Exception:  # noqa: BLE001 - an unreadable tier: unknown, never filtered
        d = None
    out = None
    if d is not None and d[0]:
        lead = gd.bloons.get("Lead") if hasattr(gd.bloons, "get") else None
        out = (bool(d[1]), bool(pops(d, lead, False)) if lead is not None else True)
    if len(_POPS) > 4096:
        _POPS.clear()
    _POPS[k] = out
    return out


def pop_props(ms: "MatchState", gd: "GameData", side: int, actions: Iterable[Any]
              ) -> tuple[tuple[bool, bool] | None, ...]:
    """[react-field-fit] Per action of ``actions`` (parallel): ``(camo, lead)`` = whether the purchase serves a camo /
    a lead field, None for a non-purchase or an unknown tower. A PlaceTower: its type at 0-0. An UpgradeTower to tier
    ``n`` on path ``p``: the tower at tier ``n'`` on ``p`` (the other path at its tier before ``actions``) for the
    highest ``n' >= n`` the chain buys on that path pops it (an upgrade on the way to a camo tier is kept; a path-1
    tier of a Chipper whose camo comes from path 2 is not)."""
    from bloonsim.data.upgrades import tiers_of

    acts = list(actions)
    towers = ms.sides[int(side)].towers
    base: dict[int, tuple[str, list[int]]] = {}
    tier_at: list[tuple[int, int, int] | None] = []  # (tower id, path, tier after) per action
    top: dict[tuple[int, int], int] = {}
    cur: dict[int, list[int]] = {}
    for a in acts:
        if type(a).__name__ != "UpgradeTower":
            tier_at.append(None)
            continue
        tid, p = int(a.tower_id), int(a.path)
        t = towers.get(tid)
        if t is None or p not in (0, 1):
            tier_at.append(None)
            continue
        if tid not in base:
            base[tid] = (str(t.type_name), list(tiers_of(tuple(t.upgrade_seq))))
            cur[tid] = list(base[tid][1])
        cur[tid][p] += 1
        tier_at.append((tid, p, cur[tid][p]))
        top[(tid, p)] = max(top.get((tid, p), 0), cur[tid][p])
    out: list[tuple[bool, bool] | None] = []
    for a, ta in zip(acts, tier_at):
        kind = type(a).__name__
        if kind == "PlaceTower":
            out.append(tower_pops(gd, str(a.tower), 0, 0) if str(a.tower) in gd.towers else None)
            continue
        if ta is None:
            out.append(None)
            continue
        tid, p, n = ta
        typ, t0 = base[tid]
        camo = lead = False
        known = False
        for n2 in range(n, top[(tid, p)] + 1):
            tiers = list(t0)
            tiers[p] = n2
            v = tower_pops(gd, typ, tiers[0], tiers[1])
            if v is None:
                continue
            known = True
            camo, lead = camo or v[0], lead or v[1]
        out.append((camo, lead) if known else None)
    return tuple(out)


def field_fit(props: tuple[bool, bool] | None, field: tuple[bool, bool] | None) -> bool:
    """[react-field-fit] Whether a purchase of ``props`` (:func:`pop_props`) serves the field ``(camo, lead)``: on a
    camo and / or lead field it must pop at least one of those properties; a plain field, an unknown field or an
    unknown purchase: always."""
    if props is None or field is None or not (field[0] or field[1]):
        return True
    return bool((field[0] and props[0]) or (field[1] and props[1]))


def power_ready_tick(ms: "MatchState", gd: "GameData", side: int, power: str) -> int:
    """First tick ``side``'s ``power`` is ready (its tracker accumulates float32 dt every tick)."""
    from bloonsim.constants import DT
    from bloonsim.match import powers as mp

    t = mp.tracker(ms, side, power)
    if t is None:
        return int(ms.tick)
    cd = float(mp.cooldown_of(ms, gd, side, power))
    return int(ms.tick) + max(0, int(math.ceil((cd - float(t.elapsed)) / float(DT))))


def send_rbe(gd: "GameData", bloonset: str) -> int:
    """RBE of one send of ``bloonset`` (quantity x the bloon's RBE)."""
    d = gd.send(bloonset)
    return int(d.quantity) * int(gd.bloons[d.bloon].rbe)


def action_key(a: Any) -> tuple:
    """Identity of an action for matching results (ignores engine-filled fields such as ``rng_state``)."""
    return (type(a).__name__,) + tuple((k, getattr(a, k)) for k in getattr(a, "__dataclass_fields__", {})
                                       if k != "rng_state")


# ------------------------------------------------------------------------------------------------------------------
# configuration and reactions
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class PowerReserve:
    """Keep-last rule of one power: its last use waits until ``keep_one_until_round`` unless lives <=
    ``emergency_lives`` (the scripted ``PowerPolicy`` fields of the same names)."""

    keep_one_until_round: int = 0
    emergency_lives: int = 0


@dataclass(frozen=True, slots=True)
class ReactionConfig:
    """The policy's rules (tuning, not game behaviour). Ticks are 1/60 s."""

    delay_ticks: int = 15  # the bot sees the rush, then acts (0.25 s)
    min_rbe: float = 60.0  # RBE started on our field within ``window_s`` that makes a rush
    #: [react-eco, E10 match 9b] a window whose every wave is one of the round's eco groups (``ECO_GROUP_SETS``) and
    #: whose RBE is below this cap is his eco stream, not a rush: it arms targeting only, no purchase / sell / power
    #: (match 9b: $11,200 of reaction upgrades r5-r20 on rbe>=60 against Blue / Green / Yellow / Pink eco groups; he
    #: never rushed). 0 = off (every window at the RBE gate reacts in full, the rule before). Spaced sets, regrow /
    #: camo, MOAB class or a window RBE at the cap react as before. A leak still reacts in full.
    eco_stream_max_rbe: float = 0.0
    window_s: float = 8.0
    on_leak: bool = True  # a life lost also triggers
    retries: int = 30  # re-issues of an action refused as not possible yet (one per decision)
    ready_slack_s: float = 5.0  # a power still cooling down is offered when ready within this many seconds
    track_fraction: float = RHS_FRACTION  # placed track powers: fraction of our sent route
    eco_types: tuple[str, ...] = ECO_TOWERS
    target_modes: tuple[str, ...] = ("Strong", "First")  # targeting reactions offered
    reserves: tuple[tuple[str, PowerReserve], ...] = ()  # power -> keep-last rule
    powers: bool = True
    sell_buy: bool = True
    buys: bool = True
    targeting: bool = True
    abilities: bool = True
    #: [dec-farm, owner 2026-11-04: "you shouldnt sell if a rush might come bruh sell if it DOES come"] a reaction's
    #: SellTower actions (``sell_buy``, a ``buy`` funded by eco sells) go out only while the arming's rush trigger
    #: holds on the window (opponent waves first seen on our track: :meth:`ReactionPolicy.rush_on_field`; a life lost
    #: to the natural round is not a rush) and only as far as the cash on hand (``ReactionView.cash``) does not cover
    #: the reaction's purchases (cheapest eco tower first); otherwise the purchases go out alone (what the cash
    #: covers). False = the rule before (every armed sell goes out at the trigger, the leak trigger included)
    sell_rush_only: bool = False
    #: [dec-farm-policy, owner after E10 match 5: "why sell before profit is made?"] under the sell gate, the eco
    #: tower is the last thing sold: no eco sale while one non-economy tower the reaction does not buy for
    #: (``Reaction.other_cover``) is worth the cash the purchases lack (behaviour key ``farm.sell_last``)
    farm_sell_last: bool = False
    #: [dec-farm-2, owner after E10 match 5: "why sell before profit is made?"; t3419 sold the farm against a forecast
    #: of 5 lives lost] proportionality under the sell gate: a SellTower (any tower) goes out only when the arming's
    #: no-fix forecast loses at least this many lives or is lethal (:meth:`ReactionPolicy.arm` ``loss`` /
    #: ``lethal``); below it the purchases go out as the cash allows and the leak is accepted. 0 = off; a forecast
    #: unknown (a fork's policy, an arming without one) keeps the rule before (behaviour key ``react.sell_min_loss``)
    sell_min_loss: float = 0.0
    #: [dec-farm-2] False: an eco tower is never sold before it has paid back (bananas collected
    #: ``ReactionPolicy.collected`` + its sell value >= the cash spent on it) unless the forecast is lethal
    #: (behaviour key ``farm.sell_before_payback``; True = the rule before)
    farm_sell_before_payback: bool = True
    #: [t7-farm] an economy sale needs the survival scan's word (``ReactionPolicy.scan_forecast``, the run-to-death
    #: fork of our field, set by the live player each decision): its forecast is lethal, or it loses more than
    #: ``sale_min_lives``; a threat fork's "dead" alone (E10 match 6 t1583: ``6xBlueSpaced1|allout: dead`` on a $225
    #: send, the scan 88 of 148, reality 4) sells nothing. The sale then funds only the scan's cheapest holding
    #: purchase (``ReactionPolicy.scan_hold_cost``): none when the cash covers it, none when no purchase holds short
    #: of a lethal forecast. No scan forecast (a fork, a harness without one): the rule before (behaviour key
    #: ``farm.sale_confirm``; False = the rule before)
    sale_confirm: bool = False
    sale_min_lives: float = 40.0
    #: [react-scan-gate, E10 match 10b: $10,150 of reaction purchases on his eco sends, "react trigger class=Black
    #: rbe=33" on BlueSpaced1 x5 + BlackSpaced1 ($185) at r7 while the scan said "loses 0 of 150"] a reaction BUYS
    #: (place / upgrade / sell / power) only while the survival scan's latest forecast (``ReactionPolicy.scan_forecast``,
    #: his sends on the field and queued) fails (loses more than ``ReactionPolicy.scan_max_loss`` or dies) or a life was
    #: lost since the arming; otherwise targeting only (the ``eco_only`` path: the purchases go out when it fails later
    #: in the arming). A forecast older than ``ReactionPolicy.scan_stale_ticks`` or none: unknown, the buy goes out.
    #: (behaviour key ``react.scan_gated``; False = the rule before)
    #: [react-natural-leak, e10_match11 t14703: $1,650 of upgrades on "trigger rbe=0 leak=True", 3 lives to the
    #: natural round 13, he had sent nothing; the scan's own search found a $0 targeting change that held] under
    #: ``scan_gated`` a leak with no send of his on our field (:meth:`ReactionPolicy.his_sends_on_field`) arms
    #: targeting only and buys nothing: the policy asks for the survival scan's search
    #: (``ReactionPolicy.scan_request``) and that search's fix need buys, if anything. His sends on the field: as above.
    scan_gated: bool = False
    #: [react-power-scarce, e10_match16 t5342] the survival scan's per-round tolerance (behaviour key
    #: ``scan.max_loss_by_round``, the ``leak_tolerance`` format; read by :func:`power_policy`): the lives the scan's
    #: forecast may lose and still hold at the policy's round (:meth:`ReactionPolicy.scan_tolerance`). Empty: the flat
    #: ``ReactionPolicy.scan_max_loss`` the player feeds (``scan.max_loss``; it judged the scan's "loses 11 -> holds"
    #: at r4, tolerance 20 by the table, as failing 11 > 10 and the reaction fired Tower Boost + Red Hot Spikes)
    scan_max_loss_by_round: str = ""
    #: [react-natural-leak] a wave of his first spawned within this many seconds counts as on our field (live:
    #: ``ReactionPolicy.stream``; the window's waves always count)
    send_field_s: float = 30.0
    #: [react-cash-bound, E10 match 10b: 11 upgrades refused insufficient_cash, Chipper 2-3 $4,000 asked with $88; 17
    #: dropped superseded] a reaction's purchases are cut to the prefix that cash + one payout
    #: (``ReactionPolicy.income``) covers, a purchase is issued only once the cash covers it, and a purchase equal to
    #: one posted and not answered yet waits for that answer (a newer decision's copy would supersede it in the
    #: executor). (behaviour key ``react.cash_bound``; False = the rule before)
    cash_bound: bool = False
    # ---- power scarcity (DESIGN "Power scarcity"; ``bounds.json`` ``power_policy``, read by :meth:`from_script`;
    # the defaults here are off, so a bare ReactionConfig() keeps the rules before 2026-10-19 branch dec-powers) ----
    #: power reactions fire only on the judged rush: the finder sets ``Trigger.power_price`` / ``power_classes``
    power_gate: bool = False
    power_min_price: float = 250.0  # power trigger: the window's plain price reaches at least this ...
    power_price_frac: float = 0.5  # ... and this fraction of the judged plan's cost
    #: added to a power reaction's price: a set spending a power use is chosen only when no set without one holds
    power_scarcity: float = 0.0
    #: before ``reserve_round`` the last ``reserve_uses`` uses of every power are offered only against a lethal plan
    reserve_round: int = 0
    reserve_uses: int = 0
    # ---- preference prices (the ``reaction_price`` / ``power_value`` hooks of behaviour/spec.py; the defaults
    # are the literals of main, a behaviour's come through :func:`power_policy` -> :meth:`from_script`) ----
    price_power: float = 10.0  # a power reaction: price_power + its rank + power_scarcity
    price_power_ranks: tuple[float, float, float] = (0.0, 1.0, 2.0)  # Tower Boost, Red Hot Spikes, other
    price_target: float = 1.0
    price_ability: float = 2.0
    price_sell_buy: float = 50.0  # + price_sell_buy_per_sell x sells
    price_sell_buy_per_sell: float = 1.0
    price_buy: float = 20.0  # + cost / price_buy_cost_div + price_buy_per_sell x eco sells needed
    price_buy_cost_div: float = 100.0
    price_buy_per_sell: float = 10.0
    # ---- the opponent's eco stream in the vulnerability forks (DESIGN "Eco stream in forks") ----
    eco_forks: bool = False
    eco_window_s: float = 12.0  # the last this-many seconds of eco waves seen on our track, replayed periodically
    eco_min_ratio: float = 0.035  # an eco send: income per dollar of the plain bloonset (bounds eco_send_min_ratio)

    def reserve(self, power: str) -> PowerReserve:
        for name, r in self.reserves:
            if name == power:
                return r
        return PowerReserve()

    @classmethod
    def from_script(cls, script_cfg: Any, *, live_policy: bool = False, behaviour: Any = None,
                    **kw: Any) -> "ReactionConfig":
        """The keep-last rules of a scripted strategy's ``tower_boost`` / ``red_hot_spikes`` policies (one boost
        policy for the fork and the reflex layer: B3). ``live_policy`` (the live SearchPlayer): plus the power
        scarcity and eco-fork rules and the preference prices of the behaviour (``behaviour`` None = the default
        behaviour file, formerly ``bounds.json`` ``power_policy``; :func:`power_policy`; ``kw`` overrides).
        The planner's checkpoint judge keeps the rules off (its stored lines were searched without them)."""
        names = script_cfg.power_names
        res = []
        for name, pol in ((names.tower_boost, script_cfg.tower_boost), (names.red_hot_spikes, script_cfg.red_hot_spikes)):
            if pol.keep_one_until_round or pol.emergency_lives:
                res.append((name, PowerReserve(int(pol.keep_one_until_round), int(pol.emergency_lives))))
        args = {**(power_policy(behaviour) if live_policy else {}), **kw}
        return cls(reserves=tuple(res), track_fraction=float(script_cfg.red_hot_spikes.path_fraction), **args)


#: behaviour ``power_policy`` key -> ReactionConfig field
_POWER_POLICY_FIELDS: tuple[tuple[str, str, type], ...] = (
    ("power_gate", "power_gate", bool), ("power_min_price", "power_min_price", float),
    ("power_price_frac", "power_price_frac", float), ("power_scarcity_price", "power_scarcity", float),
    ("power_reserve_round", "reserve_round", int), ("power_reserve_uses", "reserve_uses", int),
    ("eco_forks", "eco_forks", bool), ("eco_window_s", "eco_window_s", float),
    ("eco_stream_max_rbe", "eco_stream_max_rbe", float))


def power_policy(source: Any = None) -> dict[str, Any]:
    """The ReactionConfig fields of a behaviour's ``power_policy`` block (our policy, opponent-independent; missing
    keys keep the dataclass defaults), its ``reaction_price`` block (the preference prices and target modes:
    ``CheapPrior.reaction_config_fields``) and the eco-send ratio of the lenient cash preset (``bounds.json``, the
    opponent model). ``source``: None = the default behaviour (``behaviour/behaviours/default.json``, where the
    ``bounds.json`` ``power_policy`` block moved), a ``Behaviour``, or a behaviour name / path."""
    from bloonsim.behaviour.spec import behaviour_source
    from bloonsim.opponent.cash_model import load_bounds

    b = behaviour_source(source)
    pp = b.block("power_policy")
    out: dict[str, Any] = {}
    for key, fld, typ in _POWER_POLICY_FIELDS:
        if key in pp and pp[key] is not None:
            out[fld] = typ(pp[key])
    out.update(b.hooks.reaction_config_fields())
    table = b.get("scan.max_loss_by_round")  # [react-power-scarce] the scan's per-round tolerance
    if table:
        out["scan_max_loss_by_round"] = str(table)
    ratio =(load_bounds().get("presets", {}).get("lenient", {}) or {}).get("eco_send_min_ratio")
    if ratio is not None:
        out["eco_min_ratio"] = float(ratio)
    return out


def power_price(cfg: ReactionConfig, power: str) -> float:
    """The preference price of a power reaction (the ``power_value`` hook: ``price_power`` + the power's rank +
    the scarcity price; the keep-last and reserve rules are gates, not prices)."""
    rank = cfg.price_power_ranks[0 if power == TOWER_BOOST else 1 if power == RED_HOT_SPIKES else 2]
    return float(cfg.price_power) + float(rank) + float(cfg.power_scarcity)


@dataclass(frozen=True, slots=True)
class Reaction:
    """One executable reaction: ``actions`` issued in order at the policy's trigger (+ delay)."""

    key: str
    kind: str  # "power" | "sell_buy" | "upgrades" (dec-farm: sell_buy's upgrades from the cash) | "buy" | "target" | "ability"
    actions: tuple[Any, ...]
    price: float  # preference: lower = cheaper in scarce resources (tie-break by key)
    power: str | None = None
    cost: float = 0.0  # cash spent (buy / sell_buy upgrades), sell value given up included in ``note``
    note: str = ""
    #: [dec-react-cash] the cash on hand the reaction needs when it fires, beyond what its own sells return (a buy: its
    #: price less the eco sells it carries; a sell_buy: its first upgrade's price less the sell values): a policy given our
    #: cash (``ReactionView.cash``) holds the whole reaction back, sells included, until the cash is there
    cash_need: float = 0.0
    #: a power use the scarcity reserve keeps (``ReactionConfig.reserve_round`` / ``reserve_uses``): the finder offers
    #: it only against a plan that kills us without reactions
    reserved: bool = False
    #: [dec-farm] the eco sells' (tower id, sell value), in the order the actions carry them, and the cash the
    #: purchases cost in all (``sell_buy``: every upgrade; ``buy``: the candidate's price) and at least (``sell_buy``:
    #: its first upgrade; ``buy``: the price): the sell gate (``ReactionConfig.sell_rush_only``) sells only what the
    #: cash does not cover
    sell_values: tuple[tuple[int, float], ...] = ()
    buy_cost: float = 0.0
    buy_min: float = 0.0
    #: [dec-farm-policy] the largest sell value of one non-economy tower the reaction's actions do not touch (the
    #: sale that would cover the shortfall instead of the farm: ``ReactionConfig.farm_sell_last``)
    other_cover: float = 0.0
    #: [dec-farm-2] the eco sells' (tower id, cash spent on the tower), the payback rule's basis
    #: (``ReactionConfig.farm_sell_before_payback``)
    eco_spent: tuple[tuple[int, float], ...] = ()
    #: [react-cash-bound] the price of each purchase action (UpgradeTower / PlaceTower) in the order ``actions``
    #: carries them (empty: unknown, the reaction is all-or-nothing on ``cash_need``)
    prices: tuple[float, ...] = ()
    #: [react-field-fit] per action (parallel to ``actions``; empty: unknown): ``(camo, lead)`` the purchase serves
    #: (:func:`pop_props`), None for a non-purchase; the policy drops the purchases that do not fit the field
    pops: tuple[tuple[bool, bool] | None, ...] = ()


def _is_purchase(a: Any) -> bool:
    """[react-cash-bound] A cash purchase: an upgrade or a placement."""
    return type(a).__name__ in ("UpgradeTower", "PlaceTower")


def _eco_spent(ms: "MatchState", side: int, ids: Iterable[int]) -> tuple[tuple[int, float], ...]:
    """[dec-farm-2] (tower id, ``total_spent``) of ``side``'s towers ``ids`` (in that order)."""
    towers = ms.sides[side].towers
    return tuple((int(i), float(towers[i].total_spent)) for i in ids if i in towers)


def _other_cover(ms: "MatchState", gd: "GameData", side: int, eco: Iterable[str], actions: Iterable[Any]) -> float:
    """[dec-farm-policy] The largest sell value of one of ``side``'s non-economy towers no action of ``actions``
    names (an upgraded / retargeted tower is the purchase, not a sale)."""
    eco = set(eco)
    touched = {int(getattr(a, "tower_id")) for a in actions if getattr(a, "tower_id", None) is not None}
    types = {t.type_name for t in _towers(ms, gd, side) if t.type_name not in eco}
    return max((v for tid, v in sell_values(ms, gd, side, types) if int(tid) not in touched), default=0.0)


def reaction_set_key(rs: Sequence[Reaction]) -> str:
    return "+".join(r.key for r in rs) if rs else "none"


def power_allowed(cfg: ReactionConfig, power: str, uses_left: int, round_: int, lives: int) -> bool:
    """The keep-last rule (fork and live player alike)."""
    if uses_left <= 0:
        return False
    if uses_left == 1:
        r = cfg.reserve(power)
        if round_ < r.keep_one_until_round and not (r.emergency_lives > 0 and lives <= r.emergency_lives):
            return False
    return True


def reaction_catalogue(ms: "MatchState", gd: "GameData", side: int, cfg: ReactionConfig, *,
                       candidates: Sequence[Any] = (), cash: float | None = None,
                       cash_upgrades: bool = False) -> list[Reaction]:
    """Every reaction ``side`` can execute on ``ms`` (see the module docstring), cheapest first. ``candidates``:
    emergency purchases (objects with ``actions``, ``cost``, ``label``: ``search.DefenceCandidate``). ``cash``: the
    cash the purchases are filtered on in place of ``side``'s cash now (round 9 item 3: his mirror in our line forks
    is built on the cash he has within the line, its own cash gate deciding inside the fork). ``cash_upgrades``: the
    cash-only upgrades reaction also for a side with no eco tower to sell (default: only beside the selling one)."""
    from bloonsim.match.actions import ActivatePower, SellTower, SetTargeting, UseAbility

    out: list[Reaction] = []
    pl = ms.players[side]
    sd = ms.sides[side]
    rnd = int(ms.round.current)
    lives = int(pl.lives)
    if cfg.powers:
        from bloonsim.fast.powers import native_power

        for t in pl.powers:
            pd = gd.powers.get(t.power)
            if pd is None or pd.category not in DEFENSIVE_CATEGORIES or pd.targeting_side not in ("Self", ""):
                continue
            if not power_allowed(cfg, t.power, int(t.max_uses - t.uses), rnd, lives):
                continue
            if not native_power(gd, t.power):
                continue
            if power_ready_tick(ms, gd, side, t.power) > int(ms.tick) + int(round(cfg.ready_slack_s * 60.0)):
                continue  # cooling down beyond the slack: not executable at this moment
            if pd.placement_mode == "Tower":
                pt = track_point(gd, sd.map_name, sd.map_side, t.power, cfg.track_fraction)
                if pt is None:
                    continue
                act: Any = ActivatePower(t.power, x=pt[0], y=pt[1])
            elif pd.placement_mode in ("InstantUse", ""):
                act = ActivatePower(t.power)
            else:  # TargetTower: none among the defensive powers
                continue
            left = int(t.max_uses - t.uses)
            reserved = rnd < int(cfg.reserve_round) and left <= int(cfg.reserve_uses)
            out.append(Reaction(key=t.power.split("_", 1)[-1], kind="power", actions=(act,),
                                price=power_price(cfg, t.power), power=t.power, reserved=reserved,
                                note=f"{left} uses left" + (", reserved" if reserved else "")))
    towers = _towers(ms, gd, side)
    eco = {t for t in cfg.eco_types if t in gd.towers}
    attack = [t for t in towers if t.type_name not in eco]
    if cfg.targeting and attack:
        from bloonsim.match.match import allowed_target_modes

        for mode in cfg.target_modes:
            acts = tuple(SetTargeting(t.id, mode) for t in attack
                         if t.targeting != mode and mode in allowed_target_modes(ms, gd, t))
            if acts:
                out.append(Reaction(key=f"target:{mode}", kind="target", actions=acts, price=float(cfg.price_target)))
    if cfg.abilities and attack:
        from bloonsim.engine.abilities import ability_status, usable_ability_slots

        acts = []
        for t in attack:
            # round 11 fix: only an ability ready now (none cooling down: it would be refused ability_not_ready)
            left = dict(ability_status(ms, gd, t))
            # [sim-chinook-ability] own abilities, else the aircraft's (Heli x/4 Vital Supplies slot 8, Ace Ground Zero)
            for slot in usable_ability_slots(sd, gd, t):
                if float(left.get(slot, 0.0)) <= 0.0:
                    acts.append(UseAbility(t.id, slot))
        if acts:
            out.append(Reaction(key="abilities", kind="ability", actions=tuple(acts), price=float(cfg.price_ability)))
    sv = sell_values(ms, gd, side, eco)
    cash = float(pl.cash) if cash is None else float(cash)
    if cfg.sell_buy and sv:
        sells, ups, prices = sell_buy_actions(ms, gd, side, eco_types=eco, cash=cash, with_cost=True)
        if ups:
            out.append(Reaction(key="sell_buy", kind="sell_buy", actions=tuple(sells) + tuple(ups),
                                price=float(cfg.price_sell_buy) + float(cfg.price_sell_buy_per_sell) * len(sells),
                                cost=sum(v for _, v in sv) + cash,
                                note=f"sell {len(sells)} for {sum(v for _, v in sv):.0f}, {len(ups)} upgrades",
                                # the sale must at least buy the first upgrade (never a sale that buys nothing);
                                # the later ones go as the cash allows (refused ones wait for their price)
                                cash_need=max(0.0, float(prices[0]) - sum(v for _, v in sv)),
                                sell_values=tuple((int(tid), float(v)) for tid, v in sv),
                                buy_cost=float(sum(prices)), buy_min=float(prices[0]),
                                other_cover=_other_cover(ms, gd, side, eco, ups),
                                eco_spent=_eco_spent(ms, side, (tid for tid, _ in sv)),
                                prices=tuple(float(p) for p in prices),
                                pops=pop_props(ms, gd, side, tuple(sells) + tuple(ups))))
        if cfg.sell_rush_only:
            # [dec-farm] the same upgrades from the cash alone (no sale): the vulnerability finder's joint set takes
            # this one and arms the selling one only when the forks show the cash-only set breaks
            # (``vulnfinder.reaction_sets``)
            _, ups0, prices0 = sell_buy_actions(ms, gd, side, eco_types=eco, cash=cash, sell=False, with_cost=True)
            if ups0:
                c0 = float(sum(prices0))
                out.append(Reaction(key="upgrades", kind="upgrades", actions=tuple(ups0),
                                    price=float(cfg.price_buy) + c0 / float(cfg.price_buy_cost_div), cost=c0,
                                    note=f"{len(ups0)} upgrades from the cash", cash_need=float(prices0[0]),
                                    prices=tuple(float(p) for p in prices0),
                                    pops=pop_props(ms, gd, side, ups0)))
    elif cash_upgrades and cfg.sell_rush_only:
        # round 9 item 3: a side with no eco to sell still has the upgrades its cash buys (his mirror in our line
        # forks: the farmless eco-send player of baggage_claim had no mirror at all while broke)
        _, ups0, prices0 = sell_buy_actions(ms, gd, side, eco_types=eco, cash=cash, sell=False, with_cost=True)
        if ups0:
            c0 = float(sum(prices0))
            out.append(Reaction(key="upgrades", kind="upgrades", actions=tuple(ups0),
                                price=float(cfg.price_buy) + c0 / float(cfg.price_buy_cost_div), cost=c0,
                                note=f"{len(ups0)} upgrades from the cash", cash_need=float(prices0[0]),
                                prices=tuple(float(p) for p in prices0),
                                pops=pop_props(ms, gd, side, ups0)))
    if cfg.buys:
        for c in candidates:
            cost = float(c.cost)
            sells_needed: list[Any] = []
            sold: list[tuple[int, float]] = []
            have = cash
            freed = 0.0
            for tid, v in sorted(sv, key=lambda x: (x[1], x[0])):  # cheapest eco first
                if have >= cost:
                    break
                sells_needed.append(SellTower(tid))
                sold.append((int(tid), float(v)))
                have += v
                freed += v
            if have < cost:
                continue
            if not upgrades_native(ms, gd, side, c.actions):
                continue  # [dec-native-guard] an upgrade the C++ engine refuses: no fork could run it
            out.append(Reaction(key=f"buy:{c.label}", kind="buy", actions=tuple(sells_needed) + tuple(c.actions),
                                price=float(cfg.price_buy) + cost / float(cfg.price_buy_cost_div)
                                + float(cfg.price_buy_per_sell) * len(sells_needed), cost=cost,
                                note=f"{len(sells_needed)} eco sells", cash_need=max(0.0, cost - freed),
                                sell_values=tuple(sold), buy_cost=cost, buy_min=cost,
                                other_cover=_other_cover(ms, gd, side, eco, c.actions),
                                eco_spent=_eco_spent(ms, side, (tid for tid, _ in sold)),
                                pops=pop_props(ms, gd, side, tuple(sells_needed) + tuple(c.actions))))
    out.sort(key=lambda r: (r.price, r.key))
    return out


# ------------------------------------------------------------------------------------------------------------------
# the catalogue cache (act-fast §3): exact key only, so a cached catalogue is the one the build would give
# ------------------------------------------------------------------------------------------------------------------

_CATALOGUES: "OrderedDict[tuple, tuple]" = OrderedDict()  # key -> (gd, cfg, unknowns, reactions tuple)
_CATALOGUES_SIZE = 16
#: hits / misses of :func:`reaction_catalogue_cached` (reporting and tests)
CATALOGUE_STATS: dict[str, int] = {"hits": 0, "misses": 0}


def reaction_catalogue_key(ms: "MatchState", gd: "GameData", side: int, cfg: ReactionConfig,
                           candidates: Sequence[Any] = ()) -> tuple | None:
    """Everything :func:`reaction_catalogue` reads, as a hashable key (None: not cacheable): the game data and the
    config (by identity; the entry holds both), the round, ``side``'s lives and cash, its power trackers (uses and
    elapsed cooldown: the readiness within the slack and the uses left), its map side (track points), its towers
    (id, kind, type, upgrades, targeting, total spent = the sell value, the boost reducers that shorten a power's
    cooldown) and the candidates (label, cost, kind, actions). The tick is not read (a power's readiness is relative
    to it)."""
    try:
        pl = ms.players[side]
        sd = ms.sides[side]
        powers = tuple((str(t.power), int(t.uses), int(t.max_uses), float(t.elapsed)) for t in pl.powers)
        towers = tuple(sorted(
            (int(t.id), str(t.kind), str(t.type_name), tuple(t.upgrade_seq), str(t.targeting or ""),
             float(t.total_spent), repr((t.flags or {}).get("boost_reducer")) if t.flags else None)
            for t in sd.towers.values()))
        cands = tuple((str(c.label), float(c.cost), str(getattr(c, "kind", "")), tuple(repr(a) for a in c.actions))
                      for c in candidates)
        key = (id(gd), id(cfg), id(ms.config.unknowns), int(side), int(ms.round.current), int(sd.round.round),
               int(pl.lives), float(pl.cash), str(sd.map_name), str(sd.map_side), powers, towers, cands)
        _CATALOGUES.get(key)  # an unhashable field: TypeError, not cacheable
        return key
    except (AttributeError, KeyError, IndexError, TypeError):
        return None


def reaction_catalogue_cached(ms: "MatchState", gd: "GameData", side: int, cfg: ReactionConfig, *,
                              candidates: Sequence[Any] = ()) -> list[Reaction]:
    """:func:`reaction_catalogue`, cached per :func:`reaction_catalogue_key` (a fresh list of the same frozen
    reactions on a hit; the key covers every input the build reads, so the catalogue is rebuilt exactly when an
    input changed: a purchase, a sell, an upgrade, a power use, a round, the cash, the candidates)."""
    from bloonsim.analysis import _core as acore

    key = reaction_catalogue_key(ms, gd, side, cfg, candidates) if acore.FAST_PATHS else None
    if key is None:
        return reaction_catalogue(ms, gd, side, cfg, candidates=candidates)
    hit = _CATALOGUES.get(key)
    if hit is not None and hit[0] is gd and hit[1] is cfg and hit[2] is ms.config.unknowns:
        _CATALOGUES.move_to_end(key)
        CATALOGUE_STATS["hits"] += 1
        return list(hit[3])
    CATALOGUE_STATS["misses"] += 1
    out = reaction_catalogue(ms, gd, side, cfg, candidates=candidates)
    _CATALOGUES[key] = (gd, cfg, ms.config.unknowns, tuple(out))
    while len(_CATALOGUES) > _CATALOGUES_SIZE:
        _CATALOGUES.popitem(last=False)
    return out


def clear_catalogue_cache() -> None:
    """Empty the catalogue cache and its counters (tests)."""
    _CATALOGUES.clear()
    for k in CATALOGUE_STATS:
        CATALOGUE_STATS[k] = 0


# ------------------------------------------------------------------------------------------------------------------
# the policy
# ------------------------------------------------------------------------------------------------------------------

#: trigger kinds of an arming (:class:`Trigger`)
TRIGGER_KINDS: tuple[str, ...] = ("rbe", "class", "price")


@dataclass(frozen=True, slots=True)
class Trigger:
    """When an armed reaction set fires, chosen by the vulnerability finder per think and used by every fork of that
    think and by the live arming of its result (one object: fork and live fire on the same decision by
    construction). Every kind also fires on the RBE gate (``rbe``: RBE of the opponent waves first seen on our track
    within the policy's window) and, with ``ReactionConfig.on_leak``, on a life lost:

    * ``rbe``: the RBE gate only (the rule before 2026-10-19, branch ``dec-trigger``);
    * ``class``: a wave whose bloon type (``Observation.own_field_sends`` ``bloon``) is in ``classes`` first seen
      within the window: the first spawn of a wave of a judged plan's bloon class (the classes the opponent sent as
      eco recently are left out by the finder's caller, so an eco stream does not fire the reactions);
    * ``price``: the plain price of the window's waves (``prices``: the send catalogue at the think's round, a lower
      bound: camo / regrow cost more) reaches ``price`` (the rush detector's threshold, ``RushDetector``).

    **Power gate** (``power_price`` > 0 or ``power_classes``; set by the finder with ``ReactionConfig.power_gate``,
    DESIGN "Power scarcity"): the set's *power* reactions fire only on the judged rush: when a window wave's bloon
    type is in ``power_classes`` (the judged plans' rush classes: their MOAB-class bloons, else the class carrying
    most of their RBE, minus the opponent's eco classes) or the window's plain price reaches ``power_price`` (at
    least ``power_min_price`` and ``power_price_frac`` x the judged plan's cost). The other reactions keep the
    trigger above; the powers wait (no longer than the arming) and a power condition alone also triggers."""

    kind: str = "rbe"
    rbe: float = 0.0
    classes: frozenset[str] = frozenset()
    price: float = 0.0
    prices: Mapping[str, float] = field(default_factory=dict, compare=False, hash=False)
    power_price: float = 0.0
    power_classes: frozenset[str] = frozenset()

    @property
    def powers_gated(self) -> bool:
        return self.power_price > 0.0 or bool(self.power_classes)

    def describe(self) -> str:
        if self.kind == "class":
            out = f"class:{','.join(sorted(self.classes))}|rbe>={self.rbe:.0f}"
        elif self.kind == "price":
            out = f"price>={self.price:.0f}|rbe>={self.rbe:.0f}"
        else:
            out = f"rbe>={self.rbe:.0f}"
        if self.powers_gated:
            out += (f"|powers:price>={self.power_price:.0f}"
                    + (f",class:{','.join(sorted(self.power_classes))}" if self.power_classes else ""))
        return out

    def as_dict(self) -> dict[str, Any]:
        out = {"kind": self.kind, "rbe": round(self.rbe, 2), "classes": sorted(self.classes),
               "price": round(self.price, 2)}
        if self.powers_gated:
            out.update(power_price=round(self.power_price, 2), power_classes=sorted(self.power_classes))
        return out


def plan_classes(gd: "GameData", plans: Iterable[Any]) -> frozenset[str]:
    """Bloon types of the sends of ``plans`` (``rushes.RushPlan``)."""
    out: set[str] = set()
    for p in plans:
        for s in getattr(p, "sends", ()):
            try:
                out.add(str(gd.send(s.bloonset).bloon))
            except KeyError:
                continue
    return frozenset(out)


def rush_classes(gd: "GameData", plan: Any) -> frozenset[str]:
    """The bloon types that make ``plan`` (``rushes.RushPlan``) a rush, the power gate's classes: its MOAB-class
    bloons when it has any, else the type carrying most of its RBE (ties: the type name)."""
    rbe: dict[str, int] = {}
    moab: set[str] = set()
    for s in getattr(plan, "sends", ()):
        try:
            d = gd.send(s.bloonset)
        except KeyError:
            continue
        b = str(d.bloon)
        bd = gd.bloons.get(b)
        rbe[b] = rbe.get(b, 0) + int(d.quantity) * int(bd.rbe if bd is not None else 1)
        if bd is not None and bool(getattr(bd, "is_moab_class", False)):
            moab.add(b)
    if moab:
        return frozenset(moab)
    if not rbe:
        return frozenset()
    return frozenset({min(rbe, key=lambda b: (-rbe[b], b))})


def make_trigger(kind: str, rbe: float, *, classes: Iterable[str] = (), exclude: Iterable[str] = (),
                 price: float = 0.0, prices: Mapping[str, float] | None = None) -> Trigger:
    """The trigger of one arming: ``kind`` "class" with ``classes`` minus ``exclude`` (an empty set falls back to
    "rbe"), "price" with ``price`` > 0 and a price table (else "rbe"), or "rbe"."""
    if kind not in TRIGGER_KINDS:
        raise ValueError(f"react_trigger must be one of {TRIGGER_KINDS}, got {kind!r}")
    if kind == "class":
        cls = frozenset(classes) - frozenset(exclude)
        if cls:
            return Trigger("class", float(rbe), classes=cls)
    elif kind == "price" and price > 0 and prices:
        return Trigger("price", float(rbe), price=float(price), prices=dict(prices))
    return Trigger("rbe", float(rbe))


# ------------------------------------------------------------------------------------------------------------------
# interval spawn heads (M6, 2026-10-31): own_field_sends heads whose first tick is unknown
# ------------------------------------------------------------------------------------------------------------------

class IntervalHeads:
    """``Observation.own_field_sends`` with the heads of unknown first tick resolved (M6,
    ``docs/review/REVIEW_CORRECTNESS_2026-10-19.md``; 2026-10-31).

    The observation lists the opponent's wave spawning on our track (the queue head) with first tick ``-1`` and
    ``new`` False when its timer is off the fresh-wave recurrence (``match.observation.own_field_sends``), i.e. under
    an interval spawn modifier (Crowded Bloons, Jam Packed: Arena powers, so real on the Battle Arena ladder; the pro
    yardstick met two on 2026-10-31). No reader would see that wave. :meth:`entries` returns the observation's entries
    with such a head replaced by ``(estimate, bloonset, bloon, spawned, quantity, new)``:

    * ``new`` once per wave: a head is the previous observation's head (the entry with ``spawned < quantity``, its
      first tick known or not) when the bloonset is the same and ``spawned`` did not drop; anything else is a new
      wave (an observation without a head, between two waves, resets);
    * ``estimate``: ``obs.tick - 1`` at the observation that first lists it (the latest its first spawn can be: a
      listed wave spawned before ``tick``; it is late by at most the ticks since the previous observation, plus
      ``spawned - 1`` spawn intervals when the wave was already spawning before a modifier made its timer unknown --
      then the known first tick of the previous head is kept instead), kept while it stays head;
    * the same wave listed again by the finished-wave path (an entry with ``spawned == quantity``, flagged ``new``:
      its first spawn is recomputed without the modifier, so for a short wave under Jam Packed it can come after the
      wave finished) is not new a second time: the first such entry of that bloonset with a first tick at most
      ``estimate + its unmodified first-spawn delay`` (the latest that recomputed tick can be) is returned with
      ``new`` False.

    Without a head of unknown first tick (every Boosts Only match) the observation's own tuple is returned, so those
    paths are unchanged. Call it with every observation, in tick order, once per tick (the owners' ``observe``
    already skip an observation read before). The observation-gap caveat: two waves of one bloonset whose heads are
    listed in consecutive observations with no head-less observation between them read as one wave (impossible at a
    one-tick cadence: a promoted head waits at least one spawn interval before its first bloon)."""

    __slots__ = ("gd", "_head", "_dups", "_delays")

    def __init__(self, gd: "GameData") -> None:
        self.gd = gd
        #: (bloonset, spawned, first tick or estimate) of the head listed in the previous observation read
        self._head: tuple[str, int, int] | None = None
        #: (bloonset, latest recomputed first tick) of the interval waves flagged new whose finished-wave entry is
        #: still to come
        self._dups: list[tuple[str, int]] = []
        self._delays: dict[str, int] = {}

    def copy(self) -> "IntervalHeads":
        c = IntervalHeads(self.gd)
        c._head, c._dups, c._delays = self._head, list(self._dups), self._delays
        return c

    def _delay(self, bloonset: str) -> int:
        """Ticks from a fresh wave's first tick as head to its first spawn, without modifiers (0 when unknown)."""
        d = self._delays.get(bloonset)
        if d is None:
            from bloonsim.match.observation import sent_first_delay, sent_start, sent_step

            try:
                s = self.gd.send(bloonset)
                iv = float(s.interval)
                d = int(sent_first_delay(sent_step(int(s.quantity), iv), sent_start(iv)))
            except KeyError:
                d = 0
            self._delays[bloonset] = d
        return d

    def entries(self, obs: "Observation") -> tuple:
        """The observation's ``own_field_sends`` with the unknown heads resolved (class docstring)."""
        fs = obs.own_field_sends
        t = int(obs.tick)
        prev, self._head = self._head, None
        out: list | None = None
        for i, e in enumerate(fs):
            f, name, spawned, q = int(e[0]), str(e[1]), int(e[3]), int(e[4])
            if f >= 0:
                if spawned < q:
                    self._head = (name, spawned, f)
                elif e[5] and self._dups:
                    k = next((j for j, (n, d) in enumerate(self._dups) if n == name and f <= d), None)
                    if k is not None:  # the finished-wave entry of an interval wave already flagged new
                        self._dups.pop(k)
                        out = list(fs) if out is None else out
                        out[i] = (e[0], e[1], e[2], e[3], e[4], False)
                continue
            same = prev is not None and prev[0] == name and spawned >= prev[1]
            est = prev[2] if (same and prev is not None) else max(0, t - 1)
            if not same:
                self._dups.append((name, est + self._delay(name)))
            self._head = (name, spawned, est)
            out = list(fs) if out is None else out
            out[i] = (est, e[1], e[2], e[3], e[4], not same)
        if self._dups:
            # a finished-wave entry with first tick f is listed at the first observation after f: none after t > d
            self._dups = [x for x in self._dups if x[1] >= t]
        return fs if out is None else tuple(out)


@dataclass(slots=True)
class ReactionView:
    """What the policy reads at one decision: the tick, our lives, the RBE of each opponent send whose first bloon
    appeared on our track since the previous decision (before ``tick``), their bloonsets (``names``, parallel to
    ``started``; empty when unknown: the class and price triggers then see nothing), and the results of our own
    actions since then ((action, accepted, reason) or (action, accepted, reason, cost): ``cost`` the price the engine
    asked, e.g. of an ``insufficient_cash`` refusal). ``cash``: our cash now less what our purchases already issued
    will take ([dec-react-cash]; None = not known: no cash gate, the rules before 2026-10-31)."""

    tick: int
    lives: int
    started: Sequence[int] = ()
    results: Sequence[tuple[Any, ...]] = ()
    names: Sequence[str] = ()
    cash: float | None = None
    #: [react-field-fit] ``(camo, lead)`` bloons on our field or queued to spawn on it (None: not known, no filter)
    field: tuple[bool, bool] | None = None
    #: [react-power-scarce] the round (the scan's per-round tolerance; None: the last one observed)
    round: int | None = None
    #: [react-sell-fund] the ids of our towers on the board now (``my_board.towers``; None: not known, no filter):
    #: a SellTower of a tower no longer there is not issued (e10_match18 t17194 SellTower(518) no_such_tower)
    towers: frozenset[int] | None = None
    #: round 11: the RBE of the live bloons on our field past ``react_progress`` of their route
    #: (``opponent.danger.deep_rbe``; None: not read): the danger trigger's input (``ReactionPolicy.danger_mode``)
    deep_rbe: float | None = None


def field_props(obs: "Observation") -> tuple[bool, bool] | None:
    """[react-field-fit] ``(camo, lead)`` of our field: a camo bloon / a Lead bloon on our track or queued to spawn
    on it (``my_board.bloons`` / ``incoming_sends``); None when the board hides its bloons."""
    b = getattr(obs, "my_board", None)
    bloons = getattr(b, "bloons", None)
    if bloons is None:
        return None
    camo = any(bool(x.camo) for x in bloons)
    lead = any(str(x.type_name) == "Lead" for x in bloons)
    for s in getattr(b, "incoming_sends", None) or ():
        camo = camo or bool(getattr(s, "camo", False))
        lead = lead or str(getattr(s, "bloonset", "")).startswith("Lead")
    return camo, lead


@dataclass(slots=True)
class _Issued:
    action: Any
    retries: int
    #: [dec-react-cash] the reaction it belongs to ("" = unknown) and, for an action refused for cash, the price to
    #: wait for (it is issued again only once the view's cash covers it)
    key: str = ""
    need: float = 0.0
    cash_wait: bool = False


@dataclass(slots=True)
class PolicyLog:
    tick: int
    what: str


class ReactionPolicy:
    """The one reaction policy (module docstring). Plain Python state; :meth:`fork_copy` gives an independent copy
    with the same memory (the started-sends window, the last lives seen) and another armed set."""

    def __init__(self, gd: "GameData", side: int, cfg: ReactionConfig | None = None) -> None:
        self.gd = gd
        self.side = int(side)
        self.cfg = cfg or ReactionConfig()
        self.armed: tuple[Reaction, ...] = ()
        self.armed_from = 0
        self.gate_rbe = float(self.cfg.min_rbe)
        #: the arming's trigger (:class:`Trigger`; its ``rbe`` is ``gate_rbe``)
        self.trigger = Trigger("rbe", self.gate_rbe)
        self.window: list[tuple[int, int, str]] = []  # (decision tick first seen, rbe, bloonset)
        #: live: (observation tick, bloon type) of every opponent wave first seen on our track in the last
        #: ``ECO_MEMORY_TICKS`` (the classes the opponent sends as eco: :meth:`recent_classes`)
        self.seen: list[tuple[int, str]] = []
        self._cls: dict[str, str] = {}
        self.last_lives: int | None = None
        self.triggered_at: int | None = None
        #: [react-eco] the response fired on the opponent's eco stream: targeting only until a rush or a leak
        self.eco_only = False
        self.fired = False
        #: keys of the reactions whose actions went out in the current response (a re-arming during the response
        #: does not issue them again: :meth:`arm`)
        self.fired_keys: frozenset[str] = frozenset()
        #: the armed power reactions held back by the trigger's power gate (fired when the judged rush shows)
        self.power_wait: tuple[Reaction, ...] = ()
        #: live: (first spawn tick, bloonset) of every opponent wave seen on our track in the last
        #: ``ECO_MEMORY_TICKS`` (the eco stream the vulnerability forks replay: ``vulnfinder.eco_stream``)
        self.stream: list[tuple[int, str]] = []
        self.queue: list[_Issued] = []  # to issue at the next decision (retries)
        self.waiting: list[_Issued] = []  # issued, result not seen yet
        #: [dec-react-cash] fired reactions held back whole (sells included) until the view's cash covers their
        #: ``cash_need``: [reaction, decisions left] (``cfg.retries`` decisions, then dropped; a re-arming that leaves
        #: the reaction out drops it too)
        self.cash_wait: list[list[Any]] = []
        #: [dec-react-cash] the first tick the next power may be issued (the rules' global power cooldown, Arena: a
        #: second power issued with the first is refused ``power_locked``)
        self.power_next = -1
        #: [dec-react-cash] the reaction keys whose actions went out at the last decision (the player drops a fix need
        #: a ``buy:<label>`` reaction just bought)
        self.issued_keys: tuple[str, ...] = ()
        #: [dec-react-cash] live: the results of our actions in the observations read since the previous decision
        #: (an observation between two decisions carries results too; they were lost before 2026-10-31)
        self._results: list[tuple[Any, ...]] = []
        self.log: list[PolicyLog] = []
        #: fork copies: (set, tick, gate or trigger) armed at the first decision at or after tick
        self._next_arm: tuple[tuple[Reaction, ...], int, "float | Trigger | None"] | None = None
        #: live: (RBE, bloonset) of the opponent's waves whose first bloon was seen on our track
        #: (``Observation.own_field_sends`` entries flagged ``new``) since the previous decision, and the tick of the
        #: last observation read
        self._pending: list[tuple[int, str]] = []
        self._obs_tick = -1
        self._rbe: dict[str, int] = {}
        #: live: the waves of unknown first tick (an interval spawn modifier, M6) seen once (:class:`IntervalHeads`)
        self.heads = IntervalHeads(gd)
        #: [dec-farm-2] the arming's no-fix forecast (lives lost, lethal; None = unknown: a fork's copy, an arming
        #: without one), read by the proportionality and payback rules of :meth:`gated`
        self.forecast_loss: float | None = None
        self.forecast_lethal = False
        #: [t7-farm] the survival scan's latest forecast of our field ``(lives lost, dies)`` and the cost of its
        #: cheapest purchase that holds (None: no scan / no holding purchase found), for ``cfg.sale_confirm``
        self.scan_forecast: tuple[float, bool] | None = None
        self.scan_hold_cost: float | None = None
        #: [react-scan-first] the survival scan's holding purchase for the field on it (its actions, e.g. the Ace's
        #: camo tier; empty: none) and its deadline tick: a firing reaction issues it first and drops its own copies
        #: of it (e10_match12 t16563: the scan's `up:Monkey#44.1->32 $550: loses 10 vs 138` queued behind nine Chipper
        #: tiers); ``issued_fix``: those actions as issued at the last decision (the caller tags them ``fix:scan``)
        self.scan_hold_actions: tuple[Any, ...] = ()
        self.scan_hold_deadline: int | None = None
        self.issued_fix: tuple[Any, ...] = ()
        #: [react-scan-gate] the tick of ``scan_forecast`` (None: unknown), the lives it may lose and still hold (the
        #: scan's ``max_loss``), its age limit (``refresh_ticks`` x 2) and the lives at the arming
        self.scan_tick: int | None = None
        self.scan_max_loss: float = 10.0
        self.scan_stale_ticks: int = 600
        self.armed_lives: int | None = None
        #: [react-natural-leak] (tick, lives lost) of the latest decision whose leak had no send of his on the field
        #: (``cfg.scan_gated``): the reaction bought nothing and asks the live player for the scan's search
        self.scan_request: tuple[int, int] | None = None
        #: [react-cash-bound] our income per payout (fed by the live player; 0 = unknown)
        self.income: float = 0.0
        #: [dec-farm-2] bananas collected per eco tower id (fed by the caller when known; missing = 0)
        self.collected: dict[int, float] = {}
        #: [react-power-scarce] the round last observed (the scan's per-round tolerance), the tick the last purchase
        #: of this response went out (a power waits for a scan forecast newer than it), the last refusal line per power
        self.round: int | None = None
        self.power_buy_tick = -1
        self._power_note: dict[str, str] = {}
        #: round 11 (``opponent.danger``): the trigger is danger on our field, never a wave's class: a leak, or the
        #: view's ``deep_rbe`` (live bloons past ``react_progress`` of the route) at least ``danger_rbe``; the sell
        #: gate opens on the same danger. False: the RBE window of started waves (before round 11)
        self.danger_mode = False
        self.danger_rbe = 60.0
        self.danger_progress = 0.6
        self.danger_check_ticks = 30
        self._deep: float | None = None
        self._leak_now = False

    # ---- trigger helpers ----
    def bloon_of(self, bloonset: str) -> str:
        """The bloon type of a send (cached; "" when unknown)."""
        b = self._cls.get(bloonset)
        if b is None:
            try:
                b = str(self.gd.send(bloonset).bloon)
            except KeyError:
                b = ""
            self._cls[bloonset] = b
        return b

    def recent_classes(self, tick: int, lookback_ticks: int, until: int | None = None) -> frozenset[str]:
        """Bloon types of the opponent waves first seen on our track in ``[tick - lookback_ticks, until)`` (``until``
        default: no upper limit): the classes the opponent sent recently (eco), which a class trigger leaves out."""
        lo = int(tick) - int(lookback_ticks)
        hi = None if until is None else int(until)
        return frozenset(b for t, b in self.seen if t >= lo and (hi is None or t < hi) and b)

    def _as_trigger(self, gate: "float | Trigger | None") -> Trigger:
        floor = float(self.cfg.min_rbe)
        if isinstance(gate, Trigger):
            return replace(gate, rbe=max(floor, float(gate.rbe)))
        return Trigger("rbe", max(floor, float(gate or 0.0)))

    def eco_stream(self) -> bool:
        """[react-eco] The window is the opponent's eco stream (``ReactionConfig.eco_stream_max_rbe``): every wave a
        plain eco group (``ECO_GROUP_SETS``: no spaced set, no regrow / camo variant, no MOAB class) and the window's
        RBE below the cap. Off (cap 0) or an empty window: False."""
        cap = float(getattr(self.cfg, "eco_stream_max_rbe", 0.0) or 0.0)
        if cap <= 0.0 or not self.window:
            return False
        if any(str(name) not in ECO_GROUP_SETS for _, _, name in self.window):
            return False
        return sum(w[1] for w in self.window) < cap

    def _rush_now(self, leak: bool) -> bool:
        """[react-eco] A rush now: a leak (``on_leak``), or the window holds the trigger and is not the eco stream."""
        if self.cfg.on_leak and leak:
            return True
        if not self.window:
            return False
        fires, why = self._fires()
        return fires and not why.startswith("eco_stream")

    def scan_holds(self, tick: int, lives: int | None = None) -> bool | None:
        """[react-scan-gate] True: the survival scan's latest forecast holds (loses at most ``scan_max_loss``, does
        not die) and no life was lost since the arming; False: it fails, or a life was lost since the arming; None:
        unknown (no forecast, or older than ``scan_stale_ticks``: never block a buy on stale data)."""
        al = getattr(self, "armed_lives", None)
        if lives is not None and al is not None and int(lives) < int(al):
            return False
        sf = getattr(self, "scan_forecast", None)
        st = getattr(self, "scan_tick", None)
        if sf is None or st is None or int(tick) - int(st) > int(getattr(self, "scan_stale_ticks", 600)):
            return None
        return (not bool(sf[1])) and float(sf[0]) <= self.scan_tolerance() + 1e-9

    def scan_tolerance(self) -> float:
        """[react-power-scarce] The lives the scan's forecast may lose and still hold now: the scan's per-round
        table (``cfg.scan_max_loss_by_round``, the ``leak_tolerance`` format, at the last observed round) when set
        and the round known, else ``scan_max_loss`` (the flat ``scan.max_loss`` the player feeds). The player's scan
        judges its own verdict on the table (``SearchPlayer._scan_max_loss``): e10_match16 t5342 r4 the scan said
        "loses 11 of 150 -> holds" (table 20) while this policy judged 11 > 10 a failure."""
        table = str(getattr(self.cfg, "scan_max_loss_by_round", "") or "")
        rnd = getattr(self, "round", None)
        if table and rnd is not None:
            from bloonsim.behaviour.config import leak_tolerance

            try:
                return float(max(0, int(leak_tolerance(table, int(rnd)))))
            except (TypeError, ValueError):
                pass
        return float(getattr(self, "scan_max_loss", 10.0))

    def _purchases_pending(self, tick: int) -> int:
        """[react-power-scarce] Purchases / sells of this policy not answered yet: queued, held for cash, or issued
        within ``scan_stale_ticks`` of ``tick`` and not answered (an answer lost for longer never blocks a power)."""
        n = sum(1 for i in self.queue if _is_purchase(i.action) or type(i.action).__name__ == "SellTower")
        n += len(self.cash_wait)
        if int(tick) - int(self.power_buy_tick) <= int(getattr(self, "scan_stale_ticks", 600)):
            n += sum(1 for i in self.waiting if _is_purchase(i.action) or type(i.action).__name__ == "SellTower")
        return n

    def power_use_ok(self, r: "Reaction", tick: int, lives: int | None, avail: float | None) -> bool:
        """[react-power-scarce] Whether the armed power reaction ``r`` may go out now. A defensive power use (3 per
        match) is a scarce resource priced like cash; owner on e10_match16 t5342 ("you wasted a tower boost the first
        one was completely unnecessary tower boosts shouldnt be thrown around so easily"): the reaction fired Tower
        Boost + Red Hot Spikes at r4 beside two upgrades while the scan's own forecast of the real field held
        ("loses 11 of 150 -> holds"); real lives lost r4-r6: 0.

        The pros (``power_use.json``, 285 pro matches, :mod:`bloonsim.rush.powers`): Tower Boost, 205 holders, 268 uses = 1.31
        per holder (of 3); the first use at round p10 7 / p25 8 / p50 13 (all uses p10 8 / p50 16); 4 of its 235
        in-rush uses in rounds 1-5; every holder still has a use left at round 10 (``use_left_share`` 1.0) and 96 % at
        round 20; 88 % of uses inside a rush against them, at lives p50 73. The pooled rushes: 37 % answered with a
        defensive power (YP 34 %). So a power answers a rush the field cannot hold, not an early eco stream.

        Rule (only with the scan fed: ``scan_tick`` set; a fork / a harness without the scan keeps the rule before):
        a Bloon / Economy power (a kill order's Bloon Boost) is not gated. A Tower / Track power goes out only when
        (i) the scan's latest forecast fails beyond :meth:`scan_tolerance` (loses more, or dies), or (iii) the lives
        lost since the arming exceed it, or (stale scan) the arming's forecast is lethal; AND no purchase of this
        response is pending (purchases first: the power waits for a scan forecast newer than the last purchase) AND
        the scan's cheapest holding purchase (``scan_hold_cost``) is not affordable with ``avail``. One log line per
        use naming the alternative it beat, one per refusal (when its reason changes)."""
        p = str(r.power or "")
        if not p.startswith(("TowerPower_", "TrackPower_")) or getattr(self, "scan_tick", None) is None:
            return True
        t = int(tick)
        tol = self.scan_tolerance()
        sf = self.scan_forecast
        st = int(self.scan_tick)
        fresh = sf is not None and t - st <= int(getattr(self, "scan_stale_ticks", 600))
        al = getattr(self, "armed_lives", None)
        leaked = max(0, int(al) - int(lives)) if al is not None and lives is not None else 0
        loss = float(sf[0]) if fresh else 0.0
        need = ""
        if leaked > tol + 1e-9:
            need = f"lost {leaked} lives since the arming > tolerance {tol:.0f}"
        elif fresh and bool(sf[1]):
            need = f"forecast dies (loses {loss:.0f})"
        elif fresh and loss > tol + 1e-9:
            need = f"forecast loses {loss:.0f} > tolerance {tol:.0f}"
        elif not fresh and bool(self.forecast_lethal):
            need = "the arming's forecast is lethal (scan forecast unknown)"
        why = ""
        if not need:
            why = (f"forecast loses {loss:.0f} <= {tol:.0f}" if fresh
                   else f"scan forecast unknown, {leaked} lives lost <= {tol:.0f}")
        else:
            pend = self._purchases_pending(t)
            hold = self.scan_hold_cost
            if pend:
                why = f"purchases first ({pend} pending; re-check after them)"
            elif self.power_buy_tick >= 0 and st <= self.power_buy_tick and leaked <= tol + 1e-9:
                why = (f"purchases first (forecast t{st} not after the last purchase t{self.power_buy_tick}; "
                       f"re-check after them)")
            elif hold is not None and avail is not None and float(avail) >= float(hold) - 1e-6:
                why = f"purchases first (the scan's holding purchase ${float(hold):.0f} affordable, cash {avail:.0f})"
        if why:
            line = f"power {p} kept: {why}"
            if self._power_note.get(p) != line:
                self._power_note[p] = line
                self.log.append(PolicyLog(t, line))
            return False
        hold = self.scan_hold_cost
        alt = ("none found" if hold is None else
               f"cheapest fix ${float(hold):.0f} unaffordable" + ("" if avail is None else f", cash {avail:.0f}"))
        self._power_note.pop(p, None)
        self.log.append(PolicyLog(t, f"power {p}: {need}, no affordable purchase holds ({alt})"))
        return True

    def his_sends_on_field(self, tick: int) -> bool:
        """[react-natural-leak] A send of his is on our field: a wave in the window, or one first spawned within
        ``cfg.send_field_s`` (the live ``stream``)."""
        if self.window:
            return True
        span = int(round(float(getattr(self.cfg, "send_field_s", 0.0) or 0.0) * 60.0))
        return span > 0 and any(0 <= int(tick) - int(t0) <= span for t0, _ in getattr(self, "stream", ()))

    def natural_leak(self, tick: int, leak: bool) -> bool:
        """[react-natural-leak] Under ``cfg.scan_gated``: a life lost with no send of his on our field (the natural
        round's bloons): the reaction buys nothing, the survival scan's search decides."""
        return bool(getattr(self.cfg, "scan_gated", False) and self.cfg.on_leak and leak
                    and not self.his_sends_on_field(tick))

    def _buy_now(self, tick: int, leak: bool, lives: int | None) -> bool:
        """[react-eco / react-scan-gate] A targeting-only arming may buy now: a leak; under ``cfg.scan_gated`` the
        scan's verdict when known (fails = buy); otherwise :meth:`_rush_now`. [react-natural-leak] Under
        ``cfg.scan_gated`` never with no send of his on the field (the scan's search buys, if anything)."""
        if getattr(self.cfg, "scan_gated", False) and not self.his_sends_on_field(tick):
            return False
        if self.cfg.on_leak and leak:
            return True
        if getattr(self.cfg, "scan_gated", False):
            sh = self.scan_holds(tick, lives)
            if sh is not None:
                return not sh
        return self._rush_now(leak)

    def _fires(self) -> tuple[bool, str]:
        """Whether the window holds the arming's trigger (the RBE gate, or the class / price condition, or the
        power gate's condition). Round 11 ``danger_mode``: the deep RBE on our field at least ``danger_rbe``."""
        if getattr(self, "danger_mode", False):
            d = getattr(self, "_deep", None)
            ok = d is not None and float(d) + 1e-9 >= float(self.danger_rbe)
            return ok, f"danger deep_rbe={0.0 if d is None else float(d):.0f}"
        trig = self.trigger
        rbe = sum(w[1] for w in self.window)
        if rbe >= trig.rbe:
            if self.eco_stream():
                return True, f"eco_stream rbe={rbe}"
            return True, f"rbe={rbe}"
        if trig.kind == "class":
            for _, _, name in self.window:
                b = self.bloon_of(name) if name else ""
                if b and b in trig.classes:
                    return True, f"class={b} rbe={rbe}"
        elif trig.kind == "price":
            cost = sum(float(trig.prices.get(name, 0.0)) for _, _, name in self.window)
            if cost >= trig.price:
                return True, f"price={cost:.0f} rbe={rbe}"
        if trig.powers_gated:
            ok, why = self._power_fires()
            if ok:
                return True, f"{why} rbe={rbe}"
        return False, f"rbe={rbe}"

    def _power_fires(self) -> tuple[bool, str]:
        """The power gate (:class:`Trigger`): a window wave of a rush class, or the window's plain price at the power
        threshold. Always true without a gate."""
        trig = self.trigger
        if not trig.powers_gated:
            return True, "ungated"
        if trig.power_classes:
            for _, _, name in self.window:
                b = self.bloon_of(name) if name else ""
                if b and b in trig.power_classes:
                    return True, f"power class={b}"
        if trig.power_price > 0.0:
            cost = sum(float(trig.prices.get(name, 0.0)) for _, _, name in self.window)
            if cost >= trig.power_price:
                return True, f"power price={cost:.0f}"
        return False, ""

    # ---- the sell gate [dec-farm] ----
    def rush_on_field(self) -> bool:
        """[dec-farm] A rush is on our field now: the window (the opponent's waves whose first bloon appeared on our
        track within ``window_s``) holds the arming's trigger (:meth:`_fires`: its RBE gate, class or price
        condition). A leak alone (the natural round's bloons) is not one; neither is a rush the opponent *could*
        send (a threat think's possible plan: its waves are on the field only inside its forks). Round 11
        ``danger_mode``: danger on our field now (a leak at this decision, or the deep RBE at the gate)."""
        if getattr(self, "danger_mode", False):
            return bool(getattr(self, "_leak_now", False)) or self._fires()[0]
        return bool(self.window) and self._fires()[0]

    def gated(self, r: Reaction, avail: float | None) -> tuple[tuple[Any, ...], float, str]:
        """[dec-farm] ``(actions, cash need, note)`` of reaction ``r`` at this decision under the sell gate
        (``ReactionConfig.sell_rush_only``; off, or a reaction without eco sells: ``r`` as built, note ""). No rush
        on the field (:meth:`rush_on_field`): the purchases alone (the cash need = the first purchase's price).
        A rush on the field: the eco sells cheapest first only as far as the cash on hand ``avail`` does not cover
        the purchases (``Reaction.buy_cost``); none when it does; all of them with the cash unknown (None).

        [react-sell-fund, e10_match18 t17194] A tower the scan's fix sells (``scan_hold_actions``), a sale already
        issued and not answered, or a tower no longer on our board (``ReactionView.towers``) is never sold again. A
        sale goes out only when cash + the resale of the candidate sales reach the purchase it funds: the ladder's
        longest prefix (``Reaction.prices``) they reach, else no sale ("cash c + sales s < cost: no sale")."""
        if r.sell_values:
            r = self._sell_unskipped(r)
        if not self.cfg.sell_rush_only or not r.sell_values:
            return r.actions, float(r.cash_need), ""
        ids = {tid for tid, _ in r.sell_values}

        def is_sell(a: Any) -> bool:
            return type(a).__name__ == "SellTower" and int(a.tower_id) in ids

        if not self.rush_on_field():
            return tuple(a for a in r.actions if not is_sell(a)), float(r.buy_min), "no rush on the field: no sale"
        target = float(r.buy_cost)  # the purchases the sale may fund
        sf = self.scan_forecast if self.cfg.sale_confirm else None
        if sf is not None:
            # [t7-farm] the scan's run-to-death fork confirms the sale, not the threat fork's word
            s_loss, s_dead = float(sf[0]), bool(sf[1])
            unsold = tuple(a for a in r.actions if not is_sell(a))
            if not s_dead and s_loss <= float(self.cfg.sale_min_lives):
                return (unsold, float(r.buy_min), f"scan forecast {s_loss:.0f} lives, not lethal (<= "
                                                  f"{float(self.cfg.sale_min_lives):.0f}): no sale")
            hold = self.scan_hold_cost
            if hold is None and not s_dead:
                return unsold, float(r.buy_min), f"scan forecast {s_loss:.0f} lives, no holding purchase: no sale"
            if hold is not None:
                if avail is not None and float(avail) >= float(hold) - 1e-6:
                    return (unsold, float(r.buy_min), f"cash {float(avail):.0f} covers the scan's holding purchase "
                                                      f"${float(hold):.0f}: no sale")
                target = min(target, float(hold))
            loss, lethal = s_loss, s_dead
        else:
            loss, lethal = self.forecast_loss, bool(self.forecast_lethal)
        if loss is not None and not lethal and float(self.cfg.sell_min_loss) > 0 \
                and float(loss) < float(self.cfg.sell_min_loss):
            # [dec-farm-2] proportionality: no SellTower of any tower for a leak below the threshold
            return (tuple(a for a in r.actions if type(a).__name__ != "SellTower"), float(r.buy_min),
                    f"leak {float(loss):.0f} lives < {float(self.cfg.sell_min_loss):.0f}: no sale")
        if loss is not None and not lethal and not self.cfg.farm_sell_before_payback:
            spent = dict(r.eco_spent)
            unpaid = {tid for tid, v in r.sell_values
                      if float(self.collected.get(tid, 0.0)) + float(v) < spent.get(tid, 0.0) - 1e-6}
            if unpaid:
                # [dec-farm-2] payback: an eco tower not yet paid back is not sold short of a lethal forecast
                ids = ids - unpaid
                r = replace(r, actions=tuple(a for a in r.actions
                                             if not (type(a).__name__ == "SellTower" and int(a.tower_id) in unpaid)),
                            sell_values=tuple(x for x in r.sell_values if x[0] not in unpaid))
                self.log.append(PolicyLog(self._obs_tick, f"sell gate {r.key}: {len(unpaid)} eco not paid back "
                                                          f"(forecast {float(loss):.0f} lives, not lethal): kept"))
                if not r.sell_values:
                    return r.actions, float(r.buy_min), "eco not paid back: no sale"
        if avail is None:
            return r.actions, float(r.cash_need), ""
        # [react-sell-fund] a sale funds a purchase that then happens: cash + every candidate sale must reach it;
        # short of the whole ladder, the longest prefix of the purchases they reach; none reached: no sale
        sales = sum(float(v) for _, v in r.sell_values)
        reach = float(avail) + sales
        sized = ""
        if target > reach + 1e-6:
            n_buys = sum(1 for a in r.actions if _is_purchase(a))
            ladder = [float(p) for p in r.prices] if r.prices and len(r.prices) == n_buys else [float(r.buy_cost)]
            run, best, k = 0.0, 0.0, 0
            for p in ladder:
                if run + p > min(target, reach) + 1e-6:
                    break
                run += p
                best, k = run, k + 1
            if k == 0:
                return (tuple(a for a in r.actions if not is_sell(a)), float(r.buy_min),
                        f"rush on the field, cash {float(avail):.0f} + sales {sales:.0f} < {target:.0f}: no sale "
                        f"(the purchase cannot be funded)")
            sized = (f" (cash {float(avail):.0f} + sales {sales:.0f} < {target:.0f}: sized for the first {k} "
                     f"purchases ${best:.0f})")
            target = best
        cost_s = f"{target:.0f}" if sized else f"{r.buy_cost:.0f}"
        short = target - float(avail)
        if self.cfg.farm_sell_last and short > 1e-6 and float(r.other_cover) >= short:
            return (tuple(a for a in r.actions if not is_sell(a)), float(r.buy_min),
                    f"cash {avail:.0f} short of {r.buy_cost:.0f}, a non-economy sale ({r.other_cover:.0f}) covers "
                    f"it: no eco sale")
        keep: set[int] = set()
        have, freed = float(avail), 0.0
        for tid, v in sorted(r.sell_values, key=lambda x: (x[1], x[0])):
            if have >= target - 1e-6:
                break
            keep.add(tid)
            have += v
            freed += v
        acts = tuple(a for a in r.actions if not is_sell(a) or int(a.tower_id) in keep)
        note = (f"cash {avail:.0f} covers {cost_s}: no sale" if not keep
                else f"rush on the field, cash {avail:.0f} short of {cost_s}: sell {len(keep)}") + sized
        return acts, max(0.0, float(r.buy_min) - freed), note

    def _sell_unskipped(self, r: Reaction) -> Reaction:
        """[react-sell-fund] ``r`` without the SellTower of a tower the scan's fix sells (``scan_hold_actions``), one
        already issued or queued (``waiting`` / ``queue``) or one not on our board (``_board_ids``, from
        ``ReactionView.towers``; None: not known); its sell values and cash need follow. ``r`` itself when none."""
        skip = set(getattr(self, "_sell_skip", ()) or ())
        board = getattr(self, "_board_ids", None)
        drop = {int(tid) for tid, _ in r.sell_values if int(tid) in skip or (board is not None and int(tid) not in board)}
        if not drop:
            return r
        sv = tuple(x for x in r.sell_values if int(x[0]) not in drop)
        acts = tuple(a for a in r.actions if not (type(a).__name__ == "SellTower" and int(a.tower_id) in drop))
        noted = getattr(self, "_skip_noted", None)
        memo = (r.key, tuple(sorted(drop)))
        if noted is None or memo not in noted:  # one line per reaction and decision (gated runs more than once)
            if noted is not None:
                noted.add(memo)
            self.log.append(PolicyLog(self._obs_tick, f"sell gate {r.key}: {len(drop)} sold already or not on the "
                                                      f"board ({','.join(str(i) for i in sorted(drop))}): not sold "
                                                      f"again"))
        return replace(r, actions=acts, sell_values=sv,
                       cash_need=max(0.0, float(r.buy_min) - sum(float(v) for _, v in sv)),
                       eco_spent=tuple(x for x in r.eco_spent if int(x[0]) not in drop))

    def _sell_ids(self, acts: Iterable[Any]) -> set[int]:
        """[react-sell-fund] The tower ids of the SellTower actions of ``acts``."""
        return {int(a.tower_id) for a in acts if type(a).__name__ == "SellTower"}

    # ---- arming ----
    def arm(self, reactions: Sequence[Reaction], from_tick: int, gate_rbe: "float | Trigger | None" = None, *,
            loss: float | None = None, lethal: bool = False) -> None:
        """Arm ``reactions`` from ``from_tick`` on (replaces the armed set; actions already issued keep their
        retries). ``gate_rbe``: the arming's :class:`Trigger` (the finder's, the same in its forks), or the RBE
        threshold of an RBE-only trigger (at least ``cfg.min_rbe``; the finder scales it with the rushes it judged,
        so eco sends do not fire the reactions). [dec-farm-2] ``loss`` / ``lethal``: the arming's no-fix forecast
        (lives lost without reactions, and whether that kills us; None = unknown) for :meth:`gated`.

        Outside a response a new trigger is needed. **During a response** (the previous set triggered within
        ``window_s``: a think that ran on the rush itself, e.g. the rush-event re-check, applies its result while the
        rush is on the field) the trigger is kept, so the new set's reactions go out at the next decision without
        waiting for another trigger, and reactions already fired in this response (same key) are not issued again
        (a second Tower Boost use, an upgrade bought twice). Forks apply the same rule (one policy object)."""
        t = int(from_tick)
        span = int(round(self.cfg.window_s * 60.0))
        carry = self.triggered_at is not None and bool(self.armed) and t - self.triggered_at <= span
        self.armed = tuple(reactions)
        self.armed_from = t
        self.trigger = self._as_trigger(gate_rbe)
        self.gate_rbe = self.trigger.rbe
        self._next_arm = None
        self.forecast_loss = None if loss is None else float(loss)
        self.forecast_lethal = bool(lethal)
        gate =(f"gate {self.gate_rbe:.0f}" if self.trigger.kind == "rbe"
                else f"gate {self.gate_rbe:.0f} trigger {self.trigger.describe()}")
        self.power_wait = ()  # recomputed when the new set fires
        self._rejudge_cash_wait(t, carry)
        if carry:
            self.fired = False  # the new set's reactions not fired yet go out at the next decision
            self.log.append(PolicyLog(t, f"arm {reaction_set_key(self.armed)} {gate} (response "
                                         f"from {self.triggered_at}, done {','.join(sorted(self.fired_keys)) or '-'})"))
            return
        self.triggered_at = None
        self.eco_only = False
        self.power_buy_tick, self._power_note = -1, {}  # [react-power-scarce] a new response
        self.armed_lives = None  # [react-scan-gate] set at the next decision
        self.fired = False
        self.fired_keys = frozenset()
        self.log.append(PolicyLog(t, f"arm {reaction_set_key(self.armed)} {gate}"))

    def _rejudge_cash_wait(self, t: int, carry: bool) -> None:
        """[dec-react-cash] A re-arming re-judges what waits for cash (a reaction held back whole, an action refused
        ``insufficient_cash``): during a response (``carry``) what the new set still holds keeps waiting (a held
        reaction as the new set's copy of it); otherwise, and for a reaction the new set leaves out, it is dropped
        (the new set fires at its own trigger)."""
        if not self.cash_wait and not any(i.cash_wait for i in self.queue):
            return
        new = {r.key: r for r in self.armed}
        keep_w: list[list[Any]] = []
        for r, left in self.cash_wait:
            if carry and r.key in new:
                keep_w.append([new[r.key], left])
            else:
                self.log.append(PolicyLog(t, f"cash wait dropped {r.key}: re-armed"))
        self.cash_wait = keep_w
        q = []
        for i in self.queue:
            if i.cash_wait and not (carry and i.key in new):
                self.log.append(PolicyLog(t, f"cash retry dropped {type(i.action).__name__} ({i.key}): re-armed"))
                continue
            q.append(i)
        self.queue = q

    def forget(self, key: str, tick: int, why: str = "") -> bool:
        """[dec-react-cash] The armed reaction ``key`` is not to fire any more in this arming (the player bought what
        it would buy: a fix need of the same label): out of the cash wait and the power wait, its unissued actions
        out of the queue, counted as fired. True when something was dropped or the key was armed."""
        hit = False
        if any(r.key == key for r, _ in self.cash_wait):
            self.cash_wait = [w for w in self.cash_wait if w[0].key != key]
            hit = True
        if any(i.key == key for i in self.queue):
            self.queue = [i for i in self.queue if i.key != key]
            hit = True
        if any(r.key == key for r in self.power_wait):
            self.power_wait = tuple(r for r in self.power_wait if r.key != key)
            hit = True
        if any(r.key == key for r in self.armed) and key not in self.fired_keys:
            self.fired_keys = self.fired_keys | {key}
            hit = True
        if hit:
            self.log.append(PolicyLog(int(tick), f"forget {key}" + (f": {why}" if why else "")))
        return hit

    def fork_copy(self, reactions: Sequence[Reaction] | None = None, from_tick: int | None = None,
                  gate_rbe: "float | Trigger | None" = None) -> "ReactionPolicy":
        """A copy for a fork: the same memory and armed set; with ``reactions``, that set is armed at the first
        decision at or after ``from_tick`` with ``gate_rbe`` (a :class:`Trigger` or an RBE gate; the tick the
        think's result applies in the live player, which then calls :meth:`arm` with the same trigger; until then the
        current set stays armed with its own trigger, as it does live)."""
        p = ReactionPolicy.__new__(ReactionPolicy)
        p.gd, p.side, p.cfg = self.gd, self.side, self.cfg
        p.armed, p.armed_from, p.gate_rbe = self.armed, self.armed_from, self.gate_rbe
        p.trigger = self.trigger
        p.window = list(self.window)
        p.seen = []  # the eco memory is read by the live player only (recent_classes)
        p._cls = self._cls
        p.last_lives = self.last_lives
        p.triggered_at, p.fired, p.fired_keys = self.triggered_at, self.fired, self.fired_keys
        p.power_wait = self.power_wait
        p.stream = []  # the eco stream is read from the live policy only (vulnfinder.eco_stream)
        p.queue = [_Issued(i.action, i.retries, i.key, i.need, i.cash_wait) for i in self.queue]
        p.waiting = [_Issued(i.action, i.retries, i.key, i.need, i.cash_wait) for i in self.waiting]
        p.cash_wait = [[r, n] for r, n in self.cash_wait]
        p.power_next = self.power_next
        p.issued_keys = ()
        p._results = []  # the live observations' results are the live policy's (a fork gets its own in its views)
        p.log = []
        p._next_arm = self._next_arm
        p._pending, p._obs_tick, p._rbe = list(self._pending), self._obs_tick, self._rbe
        p.heads = self.heads.copy()
        # [dec-farm-2] a fork judges what a reaction set can hold: the live forecast's sale rules are not its own
        p.forecast_loss, p.forecast_lethal, p.collected = None, False, dict(self.collected)
        p.scan_forecast, p.scan_hold_cost = None, None
        p.scan_tick, p.scan_max_loss, p.scan_stale_ticks = None, self.scan_max_loss, self.scan_stale_ticks
        p.armed_lives, p.income = self.armed_lives, self.income
        p.round, p.power_buy_tick, p._power_note = self.round, self.power_buy_tick, {}
        p.danger_mode, p.danger_rbe = getattr(self, "danger_mode", False), getattr(self, "danger_rbe", 60.0)
        p.danger_progress = getattr(self, "danger_progress", 0.6)
        p.danger_check_ticks = getattr(self, "danger_check_ticks", 30)
        p._deep, p._leak_now = None, False
        if reactions is not None:
            p._next_arm = (tuple(reactions), int(self.armed_from if from_tick is None else from_tick),
                           gate_rbe)
        return p

    def peek_copy(self) -> "ReactionPolicy":
        """A copy that decides exactly as this policy would at its next decision and leaves this one untouched (the
        live player's priced reaction: what the policy would issue, before the line table prices it): every field
        the same, the containers a decision changes copied (unlike :meth:`fork_copy`, nothing is reset)."""
        import copy as _copy

        p = _copy.copy(self)
        p.window, p.seen, p.stream = list(self.window), list(self.seen), list(self.stream)
        p.queue, p.waiting = list(self.queue), list(self.waiting)
        p.cash_wait = [[r, n] for r, n in self.cash_wait]
        p._results, p._pending, p.log = list(self._results), list(self._pending), list(self.log)
        p._power_note, p.collected = dict(self._power_note), dict(self.collected)
        p.heads = self.heads.copy()
        return p

    @property
    def idle(self) -> bool:
        """Nothing left to do until re-armed (fired and every action answered, or nothing armed) and no arming
        scheduled with a non-empty set."""
        if self._next_arm is not None and self._next_arm[0]:
            return False
        return ((not self.armed or (self.fired and not self.power_wait)) and not self.queue and not self.waiting
                and not self.cash_wait)

    @property
    def responding(self) -> bool:
        """Triggered and armed: the rush response is under way (the live player pauses eco and builds)."""
        return self.triggered_at is not None and bool(self.armed)

    def responding_at(self, tick: int) -> bool:
        """The policy triggered on a rush within the last ``window_s`` (or still has actions to issue; powers held
        back by the power gate do not count: they may wait for a rush that never comes)."""
        if self.triggered_at is None or not self.armed:
            return False
        busy = (not self.fired or bool(self.queue) or bool(self.waiting) or bool(self.cash_wait)
                or (self._next_arm is not None and bool(self._next_arm[0])))
        return busy or int(tick) - self.triggered_at <= int(round(self.cfg.window_s * 60.0))

    # ---- the decision ----
    def decide(self, view: ReactionView) -> list[Any]:
        cfg = self.cfg
        t = int(view.tick)
        if getattr(view, "round", None) is not None:
            self.round = int(view.round)
        if self._next_arm is not None and t >= self._next_arm[1]:
            self.arm(self._next_arm[0], t, self._next_arm[2])
        names = view.names
        for i, rbe in enumerate(view.started):
            self.window.append((t, int(rbe), str(names[i]) if i < len(names) else ""))
        span = int(round(cfg.window_s * 60.0))
        if self.window and t - self.window[0][0] > span:
            self.window = [w for w in self.window if t - w[0] <= span]
        leak = self.last_lives is not None and view.lives < self.last_lives
        lost = int(self.last_lives) - int(view.lives) if leak and self.last_lives is not None else 0
        self.last_lives = int(view.lives)
        danger = bool(getattr(self, "danger_mode", False))
        if danger:  # round 11: the danger trigger's inputs at this decision
            self._deep = getattr(view, "deep_rbe", None)
            self._leak_now = bool(leak)
        self.issued_keys = ()
        self.issued_fix = ()
        fld = getattr(view, "field", None)
        #: [dec-react-cash] the cash this decision may still spend (None: not known, no cash gate)
        avail = None if view.cash is None else float(view.cash)
        if view.results and self.waiting:
            for res in view.results:
                act, ok, why = res[0], res[1], res[2]
                k = action_key(act)
                for i, w in enumerate(self.waiting):
                    if action_key(w.action) == k:
                        self.waiting.pop(i)
                        if not ok and w.retries > 0 and why in RETRY_REASONS:
                            if why == "insufficient_cash" and avail is not None:
                                # [dec-react-cash] not re-issued unchanged at the next decision: it waits until the
                                # cash covers the price the engine asked (else what the policy can price)
                                cost = res[3] if len(res) > 3 and res[3] is not None else self._price_of(w)
                                self.queue.append(_Issued(w.action, w.retries - 1, w.key, float(cost), True))
                            else:
                                self.queue.append(_Issued(w.action, w.retries - 1, w.key))
                        break
        # [react-sell-fund] what is not to be sold again at this decision: the scan fix's sells, the sales issued and
        # not answered or queued, and (the board known) the towers no longer on it
        self._board_ids = getattr(view, "towers", None)
        self._sell_skip = (self._sell_ids(getattr(self, "scan_hold_actions", ()) or ())
                           | self._sell_ids(w.action for w in self.waiting) | self._sell_ids(i.action for i in self.queue))
        self._skip_noted = set()
        if not self.armed or t < self.armed_from:
            return []
        if getattr(self, "armed_lives", None) is None:
            self.armed_lives = int(view.lives)  # [react-scan-gate] the lives at the arming
        natural = self.natural_leak(t, leak)
        if natural:  # [react-natural-leak] the live player launches the scan's search on it (not already searching)
            self.scan_request = (t, lost)
        if self.triggered_at is None:
            fires, why = self._fires()
            if fires or ((cfg.on_leak or danger) and leak):
                self.triggered_at = t
                # [react-eco] his eco stream (no leak): targeting only, no purchases
                self.eco_only = bool(fires and why.startswith("eco_stream") and not (cfg.on_leak and leak))
                note = " (eco stream: targeting only)" if self.eco_only else ""
                if natural:
                    self.eco_only = True
                    note = f" (natural leak {lost} lives, no send of his: targeting only, the scan decides)"
                elif getattr(cfg, "scan_gated", False) and not (cfg.on_leak and leak):
                    # [react-scan-gate] the scan's verdict decides the buys (unknown: the rule above)
                    sh = self.scan_holds(t, int(view.lives))
                    if sh is True:
                        self.eco_only = True
                        sf = self.scan_forecast or (0.0, False)
                        note = (f" (scan holds: {float(sf[0]):.0f} lives lost <= {self.scan_tolerance():.0f}, "
                                f"targeting only)")
                    elif sh is False:
                        self.eco_only = False
                        note = " (scan fails: buy)"
                self.log.append(PolicyLog(t, f"trigger {why} leak={leak}" + note))
            else:
                return []
        if t < self.triggered_at + cfg.delay_ticks:
            return []
        keys: list[str] = []

        def enqueue(r: Reaction) -> None:
            """``r``'s actions to the queue, from the cash it needs (a buy or sell_buy whose cash is not there waits
            whole, sells included: never a sale whose purchase then fails for cash). [dec-farm] Under the sell gate
            (``cfg.sell_rush_only``) the actions are :meth:`gated`'s: the sells only for a rush on the field and
            only those the cash needs."""
            nonlocal avail
            acts, need, why = self.gated(r, avail)
            if why:
                self.log.append(PolicyLog(t, f"sell gate {r.key}: {why}"))
            prices: tuple[float, ...] = ()
            if getattr(cfg, "cash_bound", False) and r.prices:
                acts, prices = self._cash_cut(r, acts, avail, t)
            for j, a in enumerate(acts):
                self.queue.append(_Issued(a, cfg.retries, r.key, prices[j] if j < len(prices) else 0.0))
            keys.append(r.key)
            if avail is not None:
                avail -= float(need)

        if self.cash_wait:  # [dec-react-cash] the reactions held back for cash, oldest first
            keep: list[list[Any]] = []
            for r, left in self.cash_wait:
                if avail is None or float(self.gated(r, avail)[1]) <= avail + 1e-6:
                    self.log.append(PolicyLog(t, f"cash ok {r.key}"))
                    enqueue(r)
                elif left > 0:
                    keep.append([r, left - 1])
                else:
                    self.log.append(PolicyLog(t, f"cash wait expired {r.key}"))
            self.cash_wait = keep
        if getattr(self, "eco_only", False) and self._buy_now(t, leak, int(view.lives)):
            # [react-eco] the eco stream became a rush (a spaced set, regrow / camo, MOAB class, RBE at the cap) or a
            # leak: the reactions skipped as eco-only fire now (they were never counted as fired)
            self.eco_only = False
            if self.fired:
                self.fired = False
                self.log.append(PolicyLog(t, f"eco stream became a rush (leak={leak}): full reaction"))
        if not self.fired:
            self.fired = True
            skipped: set[str] = set()
            # the power gate (Trigger.power_*): powers wait for the judged rush, the other reactions go out now
            gated = self.trigger.powers_gated and not self._power_fires()[0]
            wait = []
            powers: list[Reaction] = []
            strip: list[tuple] = []
            hold = tuple(getattr(self, "scan_hold_actions", ()) or ())
            if hold and not getattr(self, "eco_only", False):
                # [react-sell-fund] the fix's sale of a tower no longer on our board (the fix sold it: e10_match18
                # t17194 SellTower(518), t13769 SellTower(634)/(131), refused no_such_tower) or already issued: not
                # issued again
                board = self._board_ids
                pend = self._sell_ids(w.action for w in self.waiting) | self._sell_ids(i.action for i in self.queue)
                gone = {i for i in self._sell_ids(hold) if i in pend or (board is not None and i not in board)}
                if gone:
                    hold = tuple(a for a in hold if not (type(a).__name__ == "SellTower" and int(a.tower_id) in gone))
                    self.log.append(PolicyLog(t, "scan hold: SellTower(" + ",".join(str(i) for i in sorted(gone))
                                                 + ") sold already: not issued again"))
            if hold and not getattr(self, "eco_only", False):
                # [react-scan-first] the scan's holding purchase first (the fix rung's choice), then the reaction's
                # own candidates without their copies of it
                for a in hold:
                    self.queue.append(_Issued(a, cfg.retries, "fix:scan"))
                strip = [action_key(a) for a in hold]
                self.issued_fix = hold
                self.log.append(PolicyLog(t, "scan hold first: " + ",".join(
                    f"{type(a).__name__}({getattr(a, 'tower_id', getattr(a, 'tower', ''))}"
                    f"{', ' + str(a.path) if hasattr(a, 'path') else ''})" for a in hold)))
            for r in self.armed:
                if r.key in self.fired_keys:
                    continue  # already issued in this response (re-armed during it)
                if not getattr(self, "eco_only", False):
                    r2 = self._field_fit(r, fld, t, strip)
                    if r2 is None:
                        skipped.add(r.key)
                        continue
                    r = r2
                if getattr(self, "eco_only", False) and not (
                        r.actions and all(type(a).__name__ == "SetTargeting" for a in r.actions)):
                    if natural:  # [react-natural-leak] the sell gate's own note stays (nothing is bought)
                        g_why = self.gated(r, avail)[2]
                        if g_why:
                            self.log.append(PolicyLog(t, f"sell gate {r.key}: {g_why}"))
                    self.log.append(PolicyLog(t, f"eco stream: {r.key} not bought"))
                    skipped.add(r.key)
                    continue
                if gated and r.kind == "power":
                    wait.append(r)
                    continue
                if r.kind == "power":
                    powers.append(r)  # [react-power-scarce] judged after the purchases of this response
                    continue
                need = float(self.gated(r, avail)[1]) if avail is not None else 0.0
                if avail is not None and need > avail + 1e-6:
                    # [dec-react-cash] the cash is not there (spent since the arming): the reaction waits for it
                    self.cash_wait.append([r, int(cfg.retries)])
                    self.log.append(PolicyLog(t, f"cash wait {r.key} need {need:.0f} have {avail:.0f}"))
                    continue
                enqueue(r)
            for r in powers:  # [react-power-scarce] a power use only when nothing cheaper holds (power_use_ok)
                if self.power_use_ok(r, t, int(view.lives), avail):
                    enqueue(r)
                else:
                    wait.append(r)
            self.power_wait = tuple(wait)
            self.fired_keys = self.fired_keys | {r.key for r in self.armed
                                                 if r not in self.power_wait and r.key not in skipped}
            if wait:
                self.log.append(PolicyLog(t, f"powers wait {reaction_set_key(wait)}"))
        elif self.power_wait:
            ok, why = self._power_fires()
            if ok:
                # [react-power-scarce] each waiting power again under the scarcity rule (the re-check after the
                # purchases); a refused one keeps waiting
                go_p = [r for r in self.power_wait if self.power_use_ok(r, t, int(view.lives), avail)]
                for r in go_p:
                    enqueue(r)
                if go_p:
                    self.fired_keys = self.fired_keys | {r.key for r in go_p}
                    self.log.append(PolicyLog(t, f"powers {reaction_set_key(go_p)} on {why}"))
                self.power_wait = tuple(r for r in self.power_wait if r not in go_p)
        if not self.queue:
            return []
        gap = self._power_gap()
        go: list[_Issued] = []
        rest: list[_Issued] = []
        bound = bool(getattr(cfg, "cash_bound", False))
        left = None if view.cash is None else float(view.cash)  # [react-cash-bound] what the posted purchases leave
        posted = {action_key(w.action) for w in self.waiting} if bound else set()
        for i in self.queue:
            if bound and _is_purchase(i.action):
                if action_key(i.action) in posted:
                    # [react-cash-bound] the same purchase is posted and not answered: a newer decision's copy would
                    # supersede it in the executor; it waits for that answer
                    if i.retries > 0:
                        rest.append(_Issued(i.action, i.retries - 1, i.key, i.need, i.cash_wait))
                    else:
                        self.log.append(PolicyLog(t, f"posted wait expired {type(i.action).__name__} ({i.key})"))
                    continue
                if left is not None and not i.cash_wait and float(i.need) > 0.0:
                    if float(i.need) > left + 1e-6:
                        # [react-cash-bound] never posted above the cash: it waits for the price
                        self.log.append(PolicyLog(t, f"cash bound: {type(i.action).__name__} ({i.key}) "
                                                     f"${float(i.need):.0f} waits, cash {left:.0f}"))
                        rest.append(_Issued(i.action, i.retries, i.key, i.need, True))
                        continue
                    left -= float(i.need)
            if i.cash_wait and avail is not None:  # [dec-react-cash] refused for cash: only once the cash is there
                if float(i.need) > avail + 1e-6:
                    if i.retries > 0:
                        rest.append(_Issued(i.action, i.retries - 1, i.key, i.need, True))
                    else:
                        self.log.append(PolicyLog(t, f"cash retry expired {type(i.action).__name__} ({i.key})"))
                    continue
                avail -= float(i.need)
            if gap > 0 and type(i.action).__name__ == "ActivatePower":
                # [dec-react-cash] the rules' global power cooldown (Arena): one power per cooldown, the next waits
                if t < self.power_next:
                    rest.append(i)
                    continue
                self.power_next = t + gap
            go.append(i)
        self.queue = rest
        self.issued_keys = tuple(dict.fromkeys(keys))
        if not go:
            return []
        out = [i.action for i in go]
        if any(_is_purchase(a) or type(a).__name__ == "SellTower" for a in out):
            self.power_buy_tick = t  # [react-power-scarce] a power waits for a scan forecast after this tick
        self.waiting.extend(go)
        self.log.append(PolicyLog(t, "issue " + ",".join(type(a).__name__ for a in out)))
        return out

    def _field_fit(self, r: Reaction, fld: tuple[bool, bool] | None, t: int,
                   strip: Sequence[tuple] = ()) -> Reaction | None:
        """[react-field-fit] ``r`` with the purchases that do not serve the field ``fld`` (:func:`field_fit` on
        ``r.pops``: a camo field keeps only camo-popping purchases, a lead field lead-popping ones) and the copies of
        the scan's holding purchase (``strip``: action keys, one copy each) dropped; its prices and cash need follow.
        None: nothing left to buy (a ``buy`` is kept or dropped whole; a power / targeting reaction is unchanged)."""
        if r.kind not in ("sell_buy", "upgrades", "buy") or (not strip and (fld is None or not (fld[0] or fld[1]))):
            return r
        pops = r.pops if len(r.pops) == len(r.actions) else (None,) * len(r.actions)
        if r.kind == "buy":
            buys = [p for a, p in zip(r.actions, pops) if _is_purchase(a)]
            if buys and not any(field_fit(p, fld) for p in buys):
                self.log.append(PolicyLog(t, f"field fit {r.key}: no purchase pops the field "
                                             f"(camo={fld[0]}, lead={fld[1]}): dropped"))
                return None
            return r
        left = list(strip)
        prices = list(r.prices) if len(r.prices) == sum(1 for a in r.actions if _is_purchase(a)) else None
        acts: list[Any] = []
        kept_p: list[float] = []
        kept_pops: list[tuple[bool, bool] | None] = []
        dropped: list[str] = []
        k = 0
        for a, p in zip(r.actions, pops):
            if not _is_purchase(a):
                acts.append(a)
                kept_pops.append(p)
                continue
            price = prices[k] if prices is not None else 0.0
            k += 1
            ak = action_key(a)
            if ak in left:
                left.remove(ak)
                dropped.append(f"{type(a).__name__}({getattr(a, 'tower_id', '')}, {getattr(a, 'path', '')}) scan's")
                continue
            if not field_fit(p, fld):
                dropped.append(f"{type(a).__name__}({getattr(a, 'tower_id', '')}, {getattr(a, 'path', '')})")
                continue
            acts.append(a)
            kept_pops.append(p)
            kept_p.append(price)
        if not dropped:
            return r
        n_buys = sum(1 for a in acts if _is_purchase(a))
        note = "" if fld is None else f" (camo={fld[0]}, lead={fld[1]})"
        self.log.append(PolicyLog(t, f"field fit {r.key}{note}: dropped {len(dropped)}: " + ", ".join(dropped)))
        if n_buys == 0:
            return None
        sold = sum(v for _, v in r.sell_values)
        first = kept_p[0] if kept_p else 0.0
        need = max(0.0, first - sold) if r.kind == "sell_buy" else first
        return replace(r, actions=tuple(acts), pops=tuple(kept_pops),
                       prices=tuple(kept_p) if prices is not None else (), cash_need=need if prices is not None
                       else r.cash_need, buy_cost=float(sum(kept_p)) if prices is not None else r.buy_cost,
                       buy_min=first if prices is not None else r.buy_min)

    def _cash_cut(self, r: Reaction, acts: Sequence[Any], avail: float | None,
                  t: int) -> tuple[tuple[Any, ...], tuple[float, ...]]:
        """[react-cash-bound] ``acts`` (``r``'s actions after the sell gate) cut to the purchase prefix that the cash
        ``avail`` + one payout (``income``) + the sells ``acts`` keeps cover, and each kept action's price (parallel;
        0 for a non-purchase). The prices not parallel to the purchases: unchanged. The sell gate only drops sells,
        so the purchases of ``acts`` are ``r``'s purchases in order."""
        n_buys = sum(1 for a in r.actions if _is_purchase(a))
        if n_buys != len(r.prices) or sum(1 for a in acts if _is_purchase(a)) != n_buys:
            return tuple(acts), ()
        sold = dict(r.sell_values)
        budget = None if avail is None else float(avail) + max(0.0, float(getattr(self, "income", 0.0) or 0.0)) + sum(
            float(sold.get(int(a.tower_id), 0.0)) for a in acts if type(a).__name__ == "SellTower")
        out: list[Any] = []
        pout: list[float] = []
        cut = 0
        k = 0
        for a in acts:
            if not _is_purchase(a):
                out.append(a)
                pout.append(0.0)
                continue
            p = float(r.prices[k])
            k += 1
            if budget is not None and (cut or p > budget + 1e-6):
                cut += 1
                continue
            if budget is not None:
                budget -= p
            out.append(a)
            pout.append(p)
        if cut:
            self.log.append(PolicyLog(t, f"cash bound {r.key}: {cut} purchases above cash {float(avail):.0f} + "
                                         f"payout {float(getattr(self, 'income', 0.0) or 0.0):.0f} dropped"))
        return tuple(out), tuple(pout)

    def _power_gap(self) -> int:
        """Ticks between two power uses the rules allow (``rules.power_global_cooldown``, seconds; 0 in Boosts
        Only), plus one tick of float32 slack; 0 = no gap."""
        cd = float(getattr(getattr(self.gd, "rules", None), "power_global_cooldown", 0.0) or 0.0)
        return int(math.ceil(cd * 60.0 - 1e-9)) + 1 if cd > 0.0 else 0

    def _price_of(self, item: _Issued) -> float:
        """What a purchase refused for cash costs, when the engine did not say (a fork's results): a placement's
        price, else the cash its reaction needed; 0 = not known (issued again at the next decision)."""
        a = item.action
        if type(a).__name__ == "PlaceTower":
            td = getattr(self.gd, "towers", {}).get(getattr(a, "tower", None))
            if td is not None:
                pm = float(getattr(getattr(self.gd, "rules", None), "price_modifier", 1.0) or 1.0)
                return float(td.base_cost) * pm
        for r in self.armed:
            if r.key == item.key:
                return float(r.cash_need)
        return 0.0

    # ---- live ----
    def observe(self, obs: "Observation") -> None:
        """Read one Observation (call it with every observation, also those without a decision): the opponent's
        waves whose first bloon appeared on our track since the previous observation (``own_field_sends`` entries
        flagged ``new``) are kept for the next decision. An observation already read is ignored.

        M6 (REVIEW_CORRECTNESS_2026-10-19; 2026-10-31): a head listed with first tick -1 (an interval spawn modifier:
        Crowded Bloons / Jam Packed, Arena powers) is read through :class:`IntervalHeads`: new once, at the observation
        that first lists it, with its first tick estimated as the tick before (it was an assertion while the target
        was Boosts Only)."""
        if int(obs.tick) <= self._obs_tick:
            return
        self._obs_tick = t = int(obs.tick)
        rnd = getattr(obs, "round", None)
        if rnd is not None:
            self.round = int(rnd)  # [react-power-scarce] the scan's per-round tolerance
        if self.waiting:  # [dec-react-cash] our results of this observation, kept for the next decision
            for r in obs.action_results:
                info = getattr(r, "info", None) or {}
                self._results.append((r.action, bool(r.accepted), r.reason.value if r.reason is not None else None,
                                      info.get("cost")))
        for e in self.heads.entries(obs):
            if e[5]:
                name = e[1]
                if name not in self._rbe:
                    self._rbe[name] = send_rbe(self.gd, name)
                self._pending.append((self._rbe[name], name))
                self.seen.append((t, str(e[2]) if e[2] else self.bloon_of(name)))
                self.stream.append((int(e[0]), str(name)))
        if self.seen and t - self.seen[0][0] > ECO_MEMORY_TICKS:
            self.seen = [s for s in self.seen if t - s[0] <= ECO_MEMORY_TICKS]
        if self.stream and t - self.stream[0][0] > ECO_MEMORY_TICKS:
            self.stream = [s for s in self.stream if t - s[0] <= ECO_MEMORY_TICKS]

    def live_view(self, obs: "Observation", cash: float | None = None) -> ReactionView:
        """The view from the Observation alone: the waves seen since the previous decision, our lives and the
        results of our actions in every observation since the previous decision (``observe`` keeps them: a result
        shown between two decisions used to be lost, so the action stayed ``waiting`` and was never retried).
        ``cash``: what the caller can spend now (the live player: our cash less its pending purchases); None = no
        cash gate."""
        self.observe(obs)
        pend, self._pending = self._pending, []
        results, self._results = self._results, []
        b = getattr(obs, "my_board", None)
        tw = getattr(b, "towers", None) if b is not None else None
        deep = None
        if getattr(self, "danger_mode", False):  # round 11: the one danger trigger (``opponent.danger``)
            from bloonsim.opponent.danger import obs_deep_rbe

            deep = obs_deep_rbe(obs, float(getattr(self, "danger_progress", 0.6)))
        return ReactionView(tick=int(obs.tick), lives=int(obs.me.lives or 0), started=[r for r, _ in pend],
                            results=results, names=[n for _, n in pend],
                            cash=None if cash is None else float(cash), field=field_props(obs),
                            towers=frozenset(int(x.id) for x in tw) if tw else None, deep_rbe=deep)

    def live(self, obs: "Observation", cash: float | None = None) -> list[Any]:
        """One live decision: the actions to submit now (``cash``: :meth:`live_view`)."""
        return self.decide(self.live_view(obs, cash))


# ------------------------------------------------------------------------------------------------------------------
# rush events: the opponent's waves on our track that start the thinks at once (SearchConfig.rush_trigger)
# ------------------------------------------------------------------------------------------------------------------

@dataclass(slots=True)
class RushEvent:
    """An opponent rush seen on our track (:class:`RushDetector`). Ticks are absolute; ``cost`` is the plain price
    of the waves seen (a lower bound: camo / regrow cost more)."""

    tick: int  # the decision tick that saw it (the thinks start here)
    first_tick: int  # first-spawn tick of the cluster's first wave
    wave_tick: int  # first-spawn tick of the latest wave (the one that made it an event)
    waves: tuple[str, ...]  # bloonsets of the cluster so far, in order
    cost: float
    threshold: float
    rbe: int
    reason: str  # "rush" | "any" | "trigger"
    round: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {"tick": self.tick, "first_tick": self.first_tick, "wave_tick": self.wave_tick,
                "waves": list(self.waves), "cost": round(self.cost, 2), "threshold": round(self.threshold, 2),
                "rbe": self.rbe, "reason": self.reason, "round": self.round}


class RushDetector:
    """Clusters the opponent's waves seen on our track (``Observation.own_field_sends`` entries flagged ``new``) the
    way the replay dataset clusters a player's sends (``trace/dataset_tables.py`` ``RUSH_*``): a wave joins the
    current cluster when it starts at most ``gap_ticks`` after the previous wave's last spawn (first spawn + (count
    - 1) x step: back-to-back waves are queued), and a cluster is a rush once its plain price reaches
    ``max(min_cost, income_mult x the opponent's income estimate at the cluster's first wave)``. ``mode``: "rush"
    (an event when a cluster first reaches the threshold, and again each time it adds as much), "any" (every decision
    with a new wave), "off". Reads only the Observation (B4a); call :meth:`observe` with every observation and
    :meth:`take` at a decision."""

    def __init__(self, gd: "GameData", *, mode: str = "rush", min_cost: float = 250.0, income_mult: float = 1.0,
                 gap_ticks: int = 180) -> None:
        if mode not in ("rush", "any", "off"):
            raise ValueError(f"rush_trigger must be 'rush', 'any' or 'off', got {mode!r}")
        self.gd = gd
        self.mode = mode
        self.min_cost = float(min_cost)
        self.income_mult = float(income_mult)
        self.gap_ticks = int(gap_ticks)
        self.cluster: list[tuple[int, int, str, float, int]] = []  # (first tick, end tick, bloonset, cost, rbe)
        self.threshold = self.min_cost
        self.fired_cost = 0.0  # the cluster's cost at its last event (0: none yet)
        self.events: list[RushEvent] = []
        self._new = False  # a new wave since the last take ("any")
        self._event: RushEvent | None = None
        self._obs_tick = -1
        self._prices: dict[tuple[int, bool], dict[str, float]] = {}
        self._steps: dict[str, tuple[int, int]] = {}
        #: the waves of unknown first tick (an interval spawn modifier, M6) seen once (:class:`IntervalHeads`)
        self.heads = IntervalHeads(gd)

    def _price(self, obs: "Observation", bloonset: str) -> float:
        from bloonsim.analysis.sends import catalogue_for_round
        from bloonsim.opponent.sendinfer import _monkey_town_upgrade

        tt, path, tier = _monkey_town_upgrade()
        mt = any(t.type_name == tt and (t.p1 if path == 0 else t.p2) >= tier
                 for t in (obs.opponent_board.towers or ()))
        key = (max(int(obs.round), 0), mt)
        if key not in self._prices:
            self._prices[key] = {v.bloonset: float(v.cost) for v in catalogue_for_round(
                self.gd, key[0], monkey_town=mt, include_locked=True, modifiers=((False, False),))}
        return self._prices[key].get(bloonset, 0.0)

    def price_table(self, obs: "Observation") -> dict[str, float]:
        """The plain price of every send at the observation's round (the table :meth:`observe` prices waves with;
        a price trigger's ``prices``)."""
        self._price(obs, "")
        from bloonsim.opponent.sendinfer import _monkey_town_upgrade

        tt, path, tier = _monkey_town_upgrade()
        mt = any(t.type_name == tt and (t.p1 if path == 0 else t.p2) >= tier
                 for t in (obs.opponent_board.towers or ()))
        return dict(self._prices[(max(int(obs.round), 0), mt)])

    def threshold_now(self, income: float = 0.0) -> float:
        """The rush price threshold a new cluster would get now (a price trigger's ``price``)."""
        return max(self.min_cost, self.income_mult * float(income or 0.0))

    def _span(self, bloonset: str) -> int:
        """Ticks from a wave's first spawn to its last (``(count - 1) x step``)."""
        if bloonset not in self._steps:
            from bloonsim.match.observation import sent_step

            try:
                d = self.gd.send(bloonset)
                q = int(d.quantity)
                step = float(sent_step(q, float(d.interval)))
                self._steps[bloonset] = (q, int(math.ceil(max(0, q - 1) * step * 60.0 - 1e-9)))
            except KeyError:
                self._steps[bloonset] = (1, 0)
        return self._steps[bloonset][1]

    def observe(self, obs: "Observation", income: float = 0.0) -> None:
        """Read one observation (once per tick); ``income``: the opponent's income estimate (belief). A head of
        unknown first tick (an interval spawn modifier, M6) is read through :class:`IntervalHeads` (new once, first
        tick estimated as the tick before the observation that first lists it)."""
        if self.mode == "off" or int(obs.tick) <= self._obs_tick:
            return
        self._obs_tick = int(obs.tick)
        for e in self.heads.entries(obs):
            if not e[5]:
                continue
            first = int(e[0]) if int(e[0]) >= 0 else int(obs.tick) - 1
            name = str(e[1])
            cost = self._price(obs, name)
            rbe = send_rbe(self.gd, name) if name else 0
            if not self.cluster or first - self.cluster[-1][1] > self.gap_ticks:
                self.cluster = []
                self.threshold = max(self.min_cost, self.income_mult * float(income or 0.0))
                self.fired_cost = 0.0
            self.cluster.append((first, first + self._span(name), name, cost, rbe))
            self._new = True
            total = sum(c[3] for c in self.cluster)
            # an event when the cluster reaches the threshold, and again each time it adds the threshold's worth
            # (a rush right after a stream of eco sends is still seen; a stream fires about once per payout)
            if self.mode == "rush" and total - self.fired_cost >= self.threshold:
                self.fired_cost = total
                self._event = self._make(int(obs.tick), "rush", int(obs.round))

    def _make(self, tick: int, reason: str, rnd: int) -> RushEvent:
        c = self.cluster
        return RushEvent(tick=tick, first_tick=c[0][0] if c else tick, wave_tick=c[-1][0] if c else tick,
                         waves=tuple(x[2] for x in c), cost=sum(x[3] for x in c), threshold=self.threshold,
                         rbe=sum(x[4] for x in c), reason=reason, round=rnd)

    def take(self, tick: int, *, triggered: bool = False, round_: int = 0) -> RushEvent | None:
        """The event of this decision (None: none). ``triggered``: our reaction policy triggered at this decision
        (its RBE gate or a leak), which makes the current cluster an event too."""
        ev, self._event = self._event, None
        new, self._new = self._new, False
        if self.mode == "off":
            return None
        if ev is None and self.mode == "any" and new:
            ev = self._make(int(tick), "any", round_)
        if ev is None and triggered and self.cluster and self.fired_cost <= 0.0:
            # the policy's RBE gate fired before the cluster's cost made it a rush (once per cluster: a trigger
            # caused by the arming of an event think's own result is not another event)
            ev = self._make(int(tick), "trigger", round_)
            self.fired_cost = ev.cost
        if ev is not None:
            ev.tick = int(tick)
            self.events.append(ev)
        return ev


def reactions_by_key(reactions: Iterable[Reaction]) -> Mapping[str, Reaction]:
    return {r.key: r for r in reactions}


def with_delay(cfg: ReactionConfig, delay_ticks: int) -> ReactionConfig:
    return replace(cfg, delay_ticks=int(delay_ticks))


__all__ = ["ECO_TOWERS", "RED_HOT_SPIKES", "RHS_FRACTION", "TRIGGER_KINDS", "PolicyLog", "PowerReserve", "Reaction",
           "IntervalHeads", "ReactionConfig", "ReactionPolicy", "ReactionView", "RushDetector", "RushEvent", "Trigger",
           "action_key", "make_trigger", "plan_classes", "power_allowed", "power_policy", "power_price", "power_ready_tick",
           "reaction_catalogue",
           "CATALOGUE_STATS", "clear_catalogue_cache", "reaction_catalogue_cached", "reaction_catalogue_key",
           "reaction_set_key", "rhs_point", "rush_classes", "sell_buy_actions", "sell_values", "send_rbe",
           "track_point"]
