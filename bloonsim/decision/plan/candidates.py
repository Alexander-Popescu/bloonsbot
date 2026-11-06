"""The v2 planner's candidate generator (docs/decision/OVERHAUL_V2_SPEC_2026-11-05.md §3; INTERFACES §2).

:func:`generate` lists every candidate of the decision, never ranked (the forks and V rank them): the existing
generators called as pure functions on the position (``ctx.state`` is never mutated; the probes run on clones).

* ``hold``: nothing (the reference, always first);
* ``economy``: ``econ.candidates`` on our farms (farm place at the SpotPlanner "farm" spot anchored on our last farm,
  as ``player._enact_spot`` does; the next tier of each farm level; the bank chain), withdraw (``econ.withdraw_moves``
  / ``withdraw_cash_move`` on the banks' balances of the state), ``econ.sell_fund`` with ``max_sells`` 4 (spec §3.2);
  the round-1 opening set: on an empty board in round <= 1 one ``PlaceTower`` per loadout tower at its pro spot (the
  pro line's recorded place step of the type, mirrored to our side by route coordinates, else the pro spot book
  ``maps_ai/book_pro.json``), as separate candidates (data only: the forks judge them);
* ``eco_send``: the best income-per-dollar unlocked send of ``analysis.sends.catalogue``, one send and the quota
  (``econ.eco_chain`` at ``eco_choice.max_sends_per_decision`` / the EcoPolicy default, capped by the queue's free
  slots);
* ``tier``: ``vulnfinder.path_chains`` on every standing non-farm tower, both paths, up to 4 tiers, cap = cash + the
  two dearest sale values; pairs of two towers' next tier when the hold fails;
* ``new``: each loadout type at its best spot (``reactions.placement_candidates``) at 0-0 and as
  ``vulnfinder.new_tower_chains`` (the deepest affordable tier <= 4 per path), and the same at the pro spot when it
  differs;
* ``compound`` (hold fails only, spec §3.5): for every purchase set P (one or two units: tier chains, new towers)
  dearer than the cash, the funding sets S(P) of :func:`sale_set` (farms first / non-farms first, at most 4 sales,
  never the type placed in P, never a tower tiered in P) and the single dearest allowed sale; sales at offset 0, the
  purchases at ``enact_ticks`` (a placed tower's tiers bound on a probe at offset 0 with everything else);
* ``cycle`` (``vulnfinder.cycle_candidates``, ``is_cycle``), ``targeting`` (``vulnfinder.targeting_candidates``,
  round-robin over our towers, at most 6), ``ability`` (every ready ability of ours together);
* ``power``: each held defensive power (Tower / Track category, native, ready) alone and with the dearest tier the
  cash pays; the Eco Boost family when the round reaches ``power_use.eco_boost_round`` of its next use;
* ``attack``: one ``send:<key>`` per ``ctx.kill_plans`` row (the plan's purchase ticks relative to the decision
  tick), plus its Bloon Boost twin (``burst.exit_boost_tick``) when the plan has none and a boost power is held;
  ``penalty`` = ``econ.send_penalty``.

A single purchase the cash does not pay now but the payouts within ``econ.period_ticks`` do gets a ``wait:`` twin
bought right after that payout (the econ planner's ``wait`` move; spec §6 m19 t7227). Every candidate must be
affordable from cash + its sales + the income to its last purchase tick, else it is dropped.

Deleted with v2: the lottery path box (``lottery.stages``) and the sale demotion (``vulnfinder._kind_rank``).
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field, replace
from functools import lru_cache
from typing import Any, Iterable, Sequence

from bloonsim.decision.plan.types import KINDS, Candidate, PlanContext

#: [spec §3.2 / §3.5] the most sales of one funding set (``econ.sell_fund`` max_sells 4 in the spec)
MAX_SALES = 4
#: [spec §3.7] the targeting rows (``targeting_candidates`` <= 6)
MAX_TARGETING = 6
#: [spec §3.4] the deepest tier of a new-tower chain / a tier chain (tier <= 4: the game's last tier)
MAX_TIER = 4
#: [spec §3] the candidate cap after pruning (K 320 forks / B 5 branches)
CAP = 64
#: the purchase actions (cash outlays / funding) vs the free ones (dominance, spec §3 pruning)
PURCHASES = ("PlaceTower", "UpgradeTower", "SendBloons", "SellTower", "WithdrawBank")
FREE = ("SetTargeting", "UseAbility")
#: two spots closer than this are one spot (``players.scripted.SAME_SPOT_PX``)
_SAME_SPOT = None


def _same_spot_px() -> float:
    global _SAME_SPOT
    if _SAME_SPOT is None:
        from bloonsim.players.scripted import SAME_SPOT_PX

        _SAME_SPOT = float(SAME_SPOT_PX)
    return _SAME_SPOT


# ------------------------------------------------------------------------------------------------------------------
# the environment of one decision (read once from ctx)
# ------------------------------------------------------------------------------------------------------------------

@dataclass
class Env:
    ctx: PlanContext
    state: Any
    gd: Any
    me: int
    tick: int
    round: int
    cash: float
    income: float
    enact: int
    behaviour: Any
    map_name: str
    side: str
    loadout: tuple[str, ...]
    lottery: str
    eco: frozenset[str]
    towers: dict[int, Any]                      # our standing towers (kind "tower"), id -> TowerState
    sells: dict[int, float]                     # id -> engine sell value
    pays: tuple[int, ...] = ()                  # tick offsets (from the decision tick) of the income payouts
    notes: list[str] = field(default_factory=list)

    def payouts_before(self, off: int) -> int:
        """Payouts spendable by a purchase at offset ``off`` (payout ticks < tick + off: ``econ.payouts_between``)."""
        return sum(1 for p in self.pays if p < int(off))

    def avail(self, off: int) -> float:
        return self.cash + self.income * self.payouts_before(off)

    def knob(self, key: str, default: Any = None) -> Any:
        b = self.behaviour
        try:
            v = b.get(key, default) if b is not None else default
        except Exception:  # noqa: BLE001 - a stub behaviour
            v = default
        return default if v is None else v


def _behaviour(ctx: PlanContext) -> Any:
    if ctx.behaviour is not None:
        return ctx.behaviour
    try:
        from bloonsim.decision.behaviour import load_behaviour

        return load_behaviour("pro")  # the live behaviour's knobs (pro.json) when the caller passes none
    except Exception:  # noqa: BLE001 - no behaviour file: every knob's fallback
        return None


def _loadout(ctx: PlanContext) -> tuple[str, ...]:
    if ctx.loadout:
        return tuple(ctx.loadout)
    try:
        lt = tuple(ctx.obs.me.loadout_towers or ())
        if lt:
            return lt
    except AttributeError:
        pass
    try:
        return tuple(ctx.state.config.loadouts[ctx.me].towers)
    except (AttributeError, IndexError):
        return ()


def make_env(ctx: PlanContext) -> Env:
    from bloonsim.analysis.eco import payout_ticks
    from bloonsim.decision.reactions import ECO_TOWERS, sell_values

    st, gd, me = ctx.state, ctx.gd, int(ctx.me)
    sd = st.sides[me]
    towers = {int(tid): t for tid, t in sd.towers.items()
              if getattr(t, "kind", "tower") == "tower" and t.type_name in gd.towers}
    try:
        sells = {int(t): float(v) for t, v in sell_values(st, gd, me, {t.type_name for t in towers.values()})}
    except Exception:  # noqa: BLE001 - no sell prices: no sales
        sells = {}
    loadout = _loadout(ctx)
    eco = frozenset(ECO_TOWERS)
    # the lottery tower: the lobby's fourth (INTERFACES: "lottery tower last"), never an eco tower
    lottery = str(loadout[3]) if len(loadout) > 3 and loadout[3] not in eco else ""
    p = st.players[me]
    tick = int(ctx.tick)
    b = _behaviour(ctx)
    from bloonsim.decision import econ as E

    window = int(E.knob(b, "period_ticks")) + int(ctx.enact_ticks)
    try:
        pays = tuple(int(x) - tick for x in payout_ticks(float(p.income_timer), tick, tick + window + 1,
                                                          period=float(gd.rules.give_cash_timer)))
    except Exception:  # noqa: BLE001 - a stand-in state without a timer: no income counted
        pays = ()
    mult = float(getattr(p, "income_multiplier", 1.0) or 1.0)
    cash = float(ctx.free if ctx.free is not None else ctx.cash)
    return Env(ctx=ctx, state=st, gd=gd, me=me, tick=tick, round=int(ctx.round), cash=cash,
               income=float(ctx.income or 0.0) * mult, enact=int(ctx.enact_ticks), behaviour=b,
               map_name=str(ctx.map_name or sd.map_name), side=str(ctx.side or sd.map_side), loadout=loadout,
               lottery=lottery, eco=eco, towers=towers, sells=sells, pays=pays)


# ------------------------------------------------------------------------------------------------------------------
# candidate construction
# ------------------------------------------------------------------------------------------------------------------

def _name(a: Any) -> str:
    return type(a).__name__


def make(env: Env, label: str, kind: str, actions: Iterable[tuple[int, Any]], *, cost: float, origin: str,
         plan: Any = None, penalty: float = 0.0, is_cycle: bool = False, note: str = "") -> Candidate:
    """A :class:`Candidate` with its derived fields (sales from the engine's sell values, new types, sold / tiered
    ids, the power), actions sorted by offset (stable: the order within an offset is the issue order)."""
    acts = tuple(sorted(((int(o), a) for o, a in actions), key=lambda x: x[0]))
    sold = tuple(int(a.tower_id) for _o, a in acts if _name(a) == "SellTower")
    sales = sum(float(env.sells.get(t, 0.0)) for t in sold)
    new_types = tuple(dict.fromkeys(str(a.tower) for _o, a in acts
                                    if _name(a) == "PlaceTower" and str(a.tower) not in env.eco))
    ups = tuple(dict.fromkeys(int(a.tower_id) for _o, a in acts
                              if _name(a) == "UpgradeTower" and int(a.tower_id) in env.towers))
    power = next((str(a.power) for _o, a in acts if _name(a) == "ActivatePower"), None)
    return Candidate(label=label, kind=kind, actions=acts, cost=float(cost), sales=float(sales), origin=origin,
                     plan=plan, penalty=float(penalty), new_types=new_types, sold_ids=sold, upgraded_ids=ups,
                     power=power, is_cycle=bool(is_cycle), note=note)


def last_purchase_offset(c: Candidate) -> int:
    offs = [int(o) for o, a in c.actions if _name(a) in ("PlaceTower", "UpgradeTower", "SendBloons",
                                                          "ActivatePower")]
    return max(offs) if offs else 0


def affordable(env: Env, c: Candidate) -> bool:
    """Cash + the candidate's sales + the income paid before its last purchase covers its cost."""
    return float(c.cost) <= env.avail(last_purchase_offset(c)) + float(c.sales) + 1e-6


def _price(env: Env, actions: Sequence[Any]) -> float | None:
    """The list price of Place / Upgrade actions on our board (``analysis.eco.step_cost``, tier by tier)."""
    from bloonsim.analysis.eco import step_cost

    acts = [a for a in actions if _name(a) in ("PlaceTower", "UpgradeTower")]
    if not acts:
        return 0.0
    try:
        return float(step_cost(env.state, env.me, tuple(acts), env.gd))
    except Exception:  # noqa: BLE001 - e.g. a tier past the path's last, an id not on the board
        return None


def _native(env: Env, actions: Sequence[Any]) -> bool:
    from bloonsim.decision.reactions import upgrades_native

    try:
        return bool(upgrades_native(env.state, env.gd, env.me, actions))
    except Exception:  # noqa: BLE001
        return False


def wait_twin(env: Env, c: Candidate) -> Candidate | None:
    """[econ ``wait``] ``c`` (purchases at offset 0, no sales) bought right after the first payout that pays it
    within ``econ.period_ticks``; None when the cash pays it now or no payout in the window does."""
    if c.sales or float(c.cost) <= env.cash + 1e-6:
        return None
    for k, p in enumerate(env.pays):
        if p <= 0:
            continue
        if env.cash + env.income * (k + 1) >= float(c.cost) - 1e-6:
            off = int(p) + 1
            return replace(c, label=f"wait:{c.label}", actions=tuple((int(o) + off, a) for o, a in c.actions),
                           note=(c.note + " " if c.note else "") + f"bought after the payout at +{p} ticks")
    return None


# ------------------------------------------------------------------------------------------------------------------
# spots
# ------------------------------------------------------------------------------------------------------------------

def _occupied(env: Env, sp: Any) -> list[tuple[Any, tuple[float, float]]]:
    from bloonsim.players.scripted import footprint_for

    return [(sp.geom.footprints.get(t.type_name) or footprint_for(env.gd, t.type_name), (float(t.x), float(t.y)))
            for t in env.towers.values()]


def can_place(env: Env, tower: str, x: float, y: float) -> bool:
    from bloonsim.engine.placement import can_place as _cp

    try:
        return bool(_cp(env.state.sides[env.me], env.gd, env.map_name, tower, float(x), float(y)).ok)
    except Exception:  # noqa: BLE001
        return False


def farm_spot(env: Env, tower: str) -> tuple[float, float] | None:
    """The SpotPlanner's "farm" spot anchored on our last placed tower of the type (``player._enact_spot``), else
    the pro spot."""
    from bloonsim.decision.reactions import _place_planner
    from bloonsim.players.scripted import _tower_range

    try:
        types = tuple(sorted({tower} | {t.type_name for t in env.towers.values()}))
        sp = _place_planner(env.gd, env.map_name, env.side, types, 8.0)
        same = [t for t in env.towers.values() if t.type_name == tower]
        last = max(same, key=lambda t: int(t.id)) if same else None
        anchor = None if last is None else (float(last.x), float(last.y))
        p = sp.choose(tower, "farm", _tower_range(env.gd, tower), _occupied(env, sp), (), anchor=anchor)
        if p is not None:
            return float(p[0]), float(p[1])
    except Exception as e:  # noqa: BLE001 - no planner for this map side: the pro spot
        env.notes.append(f"farm spot: {type(e).__name__}: {e}")
    return pro_spot(env, tower)


def best_spot(env: Env, tower: str) -> tuple[float, float] | None:
    from bloonsim.decision.reactions import placement_candidates

    try:
        pc = placement_candidates(env.state, env.gd, env.me, (tower,))
    except Exception:  # noqa: BLE001
        pc = []
    if pc:
        return float(pc[0][1].x), float(pc[0][1].y)
    return None


@lru_cache(maxsize=None)
def _pro_line_steps(map_name: str, key: str) -> tuple[tuple[str, float, float, str], ...]:
    """(tower, x, y, side) of the place steps with a recorded spot in the pro line of (map, loadout key)
    (``decision/plans/pro/<map>/<key>.json``; read as data, never as a strategy)."""
    from bloonsim.decision.lines import PLANS_DIR

    p = PLANS_DIR / "pro" / map_name / f"{key}.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ()
    out = []
    for s in d.get("build") or ():
        pos = s.get("position")
        if s.get("kind") == "place" and s.get("tower") and pos and s.get("position_side"):
            out.append((str(s["tower"]), float(pos[0]), float(pos[1]), str(s["position_side"])))
    return tuple(out)


_GEO: dict[int, Any] = {}


def _mirror(env: Env, x: float, y: float, src: str) -> tuple[float, float] | None:
    """The point ``(x, y)`` of ``src`` side on our side: the same route kind / fraction / offset
    (``maps_ai.probook.mirror_point``)."""
    from bloonsim.maps_ai.probook import GameGeometry, mirror_point, route_coords

    geo = _GEO.get(id(env.gd))
    if geo is None:
        geo = _GEO[id(env.gd)] = GameGeometry(env.gd)
    try:
        rc = route_coords(geo.routes(env.map_name, src), x, y)
        return None if rc is None else mirror_point(geo, env.map_name, src, env.map_name, env.side, rc)
    except Exception:  # noqa: BLE001
        return None


def pro_spots(env: Env, tower: str) -> list[tuple[float, float]]:
    """The pro spots of ``tower`` on our side, in order: the pro line's recorded place steps of the type (mirrored
    when recorded on the other side), then the pro spot book (``maps_ai/book_pro.json``)."""
    from bloonsim.decision.loadouts import loadout_key
    from bloonsim.maps_ai.book import BOOK_PRO_PATH, load_book, side_spots

    main = tuple(t for t in env.loadout if t != env.lottery)
    out: list[tuple[float, float]] = []
    for t, x, y, s in _pro_line_steps(env.map_name, loadout_key(main)) if main else ():
        if t != tower:
            continue
        p = (x, y) if s == env.side else _mirror(env, x, y, s)
        if p is not None:
            out.append((float(p[0]), float(p[1])))
    try:
        out += list(side_spots(load_book(BOOK_PRO_PATH), env.map_name, env.side).get(tower, ()))
    except Exception:  # noqa: BLE001 - no pro book
        pass
    return out


def pro_spot(env: Env, tower: str) -> tuple[float, float] | None:
    for x, y in pro_spots(env, tower):
        if can_place(env, tower, x, y):
            return float(x), float(y)
    return None


# ------------------------------------------------------------------------------------------------------------------
# sale sets (pure: towers as (id, type, tier sum, sale value, is farm) rows)
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class SaleRow:
    tid: int
    type_name: str
    tiers: int
    value: float
    farm: bool


def sale_order(rows: Sequence[SaleRow], *, farms_first: bool) -> list[SaleRow]:
    """The lowest-value-per-defence order (spec §3.5): farms lowest tier first then the non-farms when
    ``farms_first`` (the hold branch dies), else the non-farms lowest tier first and the farms last; ties by the
    cheaper sale, then the id."""
    def k(r: SaleRow) -> tuple:
        return (int(r.tiers), float(r.value), int(r.tid))

    farms = sorted((r for r in rows if r.farm), key=k)
    other = sorted((r for r in rows if not r.farm), key=k)
    return farms + other if farms_first else other + farms


def allowed_sales(rows: Sequence[SaleRow], *, tiered: Iterable[int] = (), placed: Iterable[str] = ()) -> list[SaleRow]:
    """The towers a funding set may sell: never one tiered by the purchase, never one of a type the purchase places
    (``vulnfinder._sell_rebuys_same_type``: e10_match19 t2686 / t2970), never a free one."""
    tiered, placed = {int(t) for t in tiered}, {str(t) for t in placed}
    return [r for r in rows if r.tid not in tiered and r.type_name not in placed and r.value > 0]


def sale_set(rows: Sequence[SaleRow], need: float, *, farms_first: bool,
             max_sales: int = MAX_SALES) -> tuple[SaleRow, ...] | None:
    """S(P): the rows sold in :func:`sale_order` until their value covers ``need`` (cost - cash), at most
    ``max_sales``; None when they do not. () when nothing is needed."""
    if need <= 1e-9:
        return ()
    got, out = 0.0, []
    for r in sale_order(rows, farms_first=farms_first):
        if len(out) >= int(max_sales):
            break
        out.append(r)
        got += float(r.value)
        if got >= need - 1e-9:
            return tuple(out)
    return None


def dearest_sale(rows: Sequence[SaleRow], need: float) -> tuple[SaleRow, ...] | None:
    """The single dearest allowed sale, when it covers ``need``."""
    if not rows:
        return None
    r = max(rows, key=lambda x: (float(x.value), -int(x.tid)))
    return (r,) if float(r.value) >= need - 1e-9 else None


def sale_rows(env: Env) -> list[SaleRow]:
    return [SaleRow(int(tid), str(t.type_name), int(t.upgrade_seq.count(0)) + int(t.upgrade_seq.count(1)),
                    float(env.sells.get(int(tid), 0.0)), t.type_name in env.eco)
            for tid, t in sorted(env.towers.items())]


def two_dearest(env: Env) -> float:
    return sum(sorted(env.sells.values(), reverse=True)[:2])


# ------------------------------------------------------------------------------------------------------------------
# the generators
# ------------------------------------------------------------------------------------------------------------------

def hold(env: Env) -> list[Candidate]:
    return [make(env, "hold", "hold", (), cost=0.0, origin="hold")]


def _new_types(env: Env) -> tuple[str, ...]:
    """The loadout types a candidate may place new (``player._new_tower_types``): no eco tower, no manual-aim tower
    (owner rule 2026-11-03, ``loadouts.MANUAL_AIM_TOWERS``), the lottery tower only when ``lottery.take`` holds it
    and ``lottery.skip`` does not (pro.json)."""
    from bloonsim.decision.loadouts import MANUAL_AIM_TOWERS

    out = []
    for t in env.loadout:
        if t in env.eco or t in MANUAL_AIM_TOWERS or t not in env.gd.towers:
            continue
        if t == env.lottery:
            take = set(env.knob("lottery.take", ()) or ())
            skip = set(env.knob("lottery.skip", ()) or ())
            if t in skip or (take and t not in take):
                continue
        out.append(t)
    return tuple(dict.fromkeys(out))


def economy(env: Env) -> list[Candidate]:
    from bloonsim.decision import econ as E
    from bloonsim.decision.reactions import sell_values
    from bloonsim.match.actions import PlaceTower

    gd, b = env.gd, env.behaviour
    farms = tuple((int(t.id), str(t.type_name), int(t.upgrade_seq.count(0)), int(t.upgrade_seq.count(1)))
                  for t in sorted(env.towers.values(), key=lambda t: int(t.id)) if t.type_name in env.eco)
    tower = "BananaFarm" if "BananaFarm" in env.loadout else next((t for t in env.loadout if t in env.eco), None)
    place = None
    if tower is not None and tower in gd.towers:
        spot = farm_spot(env, tower)
        if spot is not None:
            act = PlaceTower(tower, spot[0], spot[1])
            price = _price(env, (act,))
            if price is not None:
                place = (tower, price, act)
    k = {n: E.knob(b, n) for n in E.DEFAULTS}
    try:
        o = env.ctx.obs
        ours = E.economy_parts(o.my_board.towers, o.me.income, gd, env.round)
        his = E.economy_parts(o.opponent_board.towers, o.opponent.income, gd, env.round)
        n_max = E.max_farms_for(k, ours["total"], his["total"], int(his["farm_count"]), rnd=env.round,
                                own=len(farms))
    except Exception:  # noqa: BLE001 - no observation: the pro curve / cap
        n_max = E.max_farms_for(k, None, None, 0, rnd=env.round)

    def cost_of(a: Any) -> float | None:
        return _price(env, (a,))

    def tier_cost(typ: str, path: int, tier: int) -> float | None:
        try:
            return float(gd.towers[typ].upgrade_prices[int(path)][int(tier)]) * float(gd.rules.price_modifier)
        except (KeyError, IndexError):
            return None

    moves = list(E.candidates(farms, cost_of=cost_of, place=place, max_farms=n_max, max_moves=int(k["max_moves"]),
                              bank=True, tier_cost=tier_cost))
    eco_sells = dict(sell_values(env.state, gd, env.me, env.eco))
    sf = E.sell_fund(moves, farms, sell_of=lambda t: eco_sells.get(int(t)), free=env.cash, reserves=0.0,
                     max_sells=MAX_SALES)
    banks = {int(tid): float(getattr(t.bank, "balance", 0.0) or 0.0) for tid, t in env.towers.items()
             if getattr(t, "bank", None) is not None}
    _now, later = E.split_moves(moves, env.cash, 0.0)
    extra = ([sf] if sf is not None else []) + E.withdraw_moves(later, banks, env.cash, 0.0)
    wc = E.withdraw_cash_move(banks)
    if wc is not None:
        extra.append(wc)
    out: list[Candidate] = []
    for m in moves + extra:
        acts = [m.action] + list(m.then)
        funded = any(_name(a) in ("SellTower", "WithdrawBank") for a in acts)
        price = _price(env, acts)
        if price is None:
            continue
        rows = [((0 if not funded or _name(a) in ("SellTower", "WithdrawBank") else env.enact), a) for a in acts]
        c = make(env, m.key, "economy", rows, cost=price, origin="econ", note=m.label)
        if funded and any(_name(a) == "WithdrawBank" for a in acts):
            got = sum(banks.get(int(a.tower_id), 0.0) for a in acts if _name(a) == "WithdrawBank")
            c = replace(c, sales=float(c.sales) + got, note=f"{m.label} (withdraw ${got:,.0f})")
        out.append(c)
        w = wait_twin(env, c)
        if w is not None:
            out.append(w)
    out += opening(env, tower)
    return out


def opening(env: Env, farm_type: str | None) -> list[Candidate]:
    """[spec §3.2] The round-1 opening set: on an empty board in round <= 1, one PlaceTower per loadout tower at its
    pro spot (the farm at its pro spot too), separate candidates."""
    from bloonsim.match.actions import PlaceTower

    if env.round > 1 or env.towers:
        return []
    out = []
    types = tuple(dict.fromkeys(([farm_type] if farm_type else []) + list(_new_types(env))))
    for t in types:
        spot = pro_spot(env, t)
        src = "pro"
        if spot is None:
            spot = farm_spot(env, t) if t in env.eco else best_spot(env, t)
            src = "planner"
        if spot is None:
            continue
        act = PlaceTower(t, spot[0], spot[1])
        price = _price(env, (act,))
        if price is None:
            continue
        c = make(env, f"open:{t}", "economy", [(0, act)], cost=price, origin="opening",
                 note=f"opening {t} at the {src} spot ({spot[0]:.0f}, {spot[1]:.0f})")
        out.append(c)
        w = wait_twin(env, c)
        if w is not None:
            out.append(w)
    return out


def eco_send(env: Env) -> list[Candidate]:
    from bloonsim.analysis.sends import catalogue, queue_free
    from bloonsim.decision import econ as E
    from bloonsim.match.actions import SendBloons
    from bloonsim.players.scripted import EcoPolicy

    try:
        cat = catalogue(env.state, env.me, env.gd)
        free = int(queue_free(env.state, env.me))
    except Exception as e:  # noqa: BLE001
        env.notes.append(f"eco_send: {type(e).__name__}: {e}")
        return []
    opts = [v for v in cat if v.unlocked and not v.moab and v.eco > 0 and v.cost > 0]
    if not opts or free <= 0:
        return []
    v = max(opts, key=lambda x: (x.eco_per_dollar, -x.cost, x.key))
    quota = min(free, int(env.knob("eco_choice.max_sends_per_decision", EcoPolicy().max_sends_per_decision)))
    n_q = E.eco_chain(env.cash, 0.0, float(v.cost), quota)
    out = []
    for n in sorted({1, n_q}):
        if n <= 0:
            continue
        acts = [(i, SendBloons(v.bloonset, camo=v.camo, regrow=v.regrow)) for i in range(n)]
        out.append(make(env, f"eco:{n}x{v.key}", "eco_send", acts, cost=float(v.cost) * n, origin="sends.catalogue",
                        note=f"income_change {v.eco:+.1f} per send ({v.eco * n:+.1f}), "
                             f"{v.eco_per_dollar:.3f}/$"))
    return out


@dataclass(frozen=True)
class Unit:
    """One purchase of a compound: a tier chain of a standing tower or a new tower (0-0 or its chain)."""

    label: str
    actions: tuple[Any, ...]
    cost: float
    tid: int | None = None          # the standing tower tiered (None: a new tower)
    placed: str | None = None       # the type placed
    top: int = 0                    # the deepest tier reached
    path: int = 0
    probe: bool = False             # a new tower with tiers naming the probe's id (bound again in a compound)


def tier_units(env: Env) -> list[Unit]:
    from bloonsim.decision.vulnfinder import path_chains

    try:
        rows = path_chains(env.state, env.me, env.gd, cap=env.cash + two_dearest(env), exclude=tuple(env.eco),
                           max_steps=MAX_TIER)
    except Exception as e:  # noqa: BLE001
        env.notes.append(f"tiers: {type(e).__name__}: {e}")
        return []
    out = []
    for c in rows:
        a0 = c.actions[0]
        t = env.towers.get(int(a0.tower_id))
        if t is None:
            continue
        top = int(t.upgrade_seq.count(int(a0.path))) + len(c.actions)
        out.append(Unit(str(c.label), tuple(c.actions), float(c.cost), int(a0.tower_id), None, top, int(a0.path)))
    return out


def new_units(env: Env) -> list[Unit]:
    """0-0 placements and the deepest affordable tier <= 4 per path, at the best spot and at the pro spot."""
    from bloonsim.decision.vulnfinder import _probe_cycle, new_tower_chains
    from bloonsim.match.actions import PlaceTower

    gd = env.gd
    pm = float(gd.rules.price_modifier)
    cap = env.cash + two_dearest(env)
    out: list[Unit] = []
    for typ in _new_types(env):
        best = best_spot(env, typ)
        if best is not None:
            act = PlaceTower(typ, best[0], best[1])
            price = _price(env, (act,))
            if price is not None:
                out.append(Unit(f"new:{typ}", (act,), price, None, typ, 0))
            try:
                rows = new_tower_chains(env.state, env.me, gd, cap=cap, loadout=(typ,), exclude=tuple(env.eco),
                                        max_tier=MAX_TIER)
            except Exception as e:  # noqa: BLE001
                env.notes.append(f"new chains {typ}: {type(e).__name__}: {e}")
                rows = []
            for c in rows:
                path = next((int(a.path) for a in c.actions if _name(a) == "UpgradeTower"), 0)
                n = sum(1 for a in c.actions if _name(a) == "UpgradeTower")
                out.append(Unit(f"new:{typ}->{n if path == 0 else 0}{n if path == 1 else 0}", tuple(c.actions),
                                float(c.cost), None, typ, n, path, True))
        ps = pro_spot(env, typ)
        if ps is None or (best is not None and math.hypot(ps[0] - best[0], ps[1] - best[1]) < _same_spot_px()):
            continue
        act = PlaceTower(typ, ps[0], ps[1])
        price = _price(env, (act,))
        if price is None:
            continue
        out.append(Unit(f"new:{typ}@pro", (act,), price, None, typ, 0))
        td = gd.towers[typ]
        for path in (0, 1):
            for tier in range(MAX_TIER, 2, -1):
                combo = [0, 0]
                combo[path] = tier
                if tuple(combo) not in td.legal_combos:
                    continue
                cost = pm * (float(td.base_cost) + sum(float(p) for p in td.upgrade_prices[path][:tier]))
                if cost > cap + 1e-9:
                    continue
                acts = _probe_cycle(env.state, env.me, gd, (act,), typ, path, tier, None, grant=cost + 1.0)
                if acts is not None:
                    out.append(Unit(f"new:{typ}@pro->{combo[0]}{combo[1]}", tuple(acts), cost, None, typ, tier,
                                    path, True))
                    break
    return out


def tiers(env: Env, units: Sequence[Unit], *, hold_fails: bool) -> list[Candidate]:
    out = []
    for u in units:
        c = make(env, u.label, "tier", [(0, a) for a in u.actions], cost=u.cost, origin="path_chains")
        out.append(c)
        w = wait_twin(env, c)
        if w is not None:
            out.append(w)
    if hold_fails:  # [spec §3.3] two towers' next tier (the same tower's next two is a chain above)
        ones = [u for u in units if len(u.actions) == 1]
        for i, a in enumerate(ones):
            for b in ones[i + 1:]:
                if a.tid == b.tid:
                    continue
                acts = a.actions + b.actions
                price = _price(env, acts)
                if price is None or price > env.cash + 1e-6 or not _native(env, acts):
                    continue
                out.append(make(env, f"{a.label}+{b.label}", "tier", [(0, x) for x in acts], cost=price,
                                origin="path_chains:pair"))
    return out


def new_towers(env: Env, units: Sequence[Unit]) -> list[Candidate]:
    out = []
    for u in units:
        c = make(env, u.label, "new", [(0, a) for a in u.actions], cost=u.cost, origin="new_tower_chains")
        out.append(c)
        if not u.probe:
            w = wait_twin(env, c)
            if w is not None:
                out.append(w)
    return out


def _bind(env: Env, pre: Sequence[Any], u: Unit, grant: float) -> tuple[Any, ...] | None:
    """A new tower's chain behind ``pre`` (the compound's sales and other purchases at the same tick): placed,
    tiered by the probe's id (``vulnfinder._probe_cycle``)."""
    from bloonsim.decision.vulnfinder import _probe_cycle

    place = u.actions[0]
    acts = _probe_cycle(env.state, env.me, env.gd, tuple(pre) + (place,), str(u.placed), int(u.path), int(u.top),
                        None, grant=grant)
    return acts


def pair_unit(u: Unit, base_tier: int | None, moab_tier: int) -> bool:
    """A unit that enters the purchase pairs (the lethal table's "two towers' MOAB tiers"): a tier chain ending at
    the path's first tier >= ``moab_tier`` (the next tier of a path already there), a new tower at its best spot at
    0-0 or chained to exactly ``moab_tier``. Deeper chains stay singles."""
    if u.tid is not None:
        first = max(int(moab_tier), int(base_tier or 0) + 1)
        return int(u.top) == first
    if u.label.find("@pro") >= 0:
        return False
    return int(u.top) == 0 or int(u.top) == int(moab_tier)


def compounds(env: Env, tier_u: Sequence[Unit], new_u: Sequence[Unit], *,
              orders: Sequence[bool]) -> list[Candidate]:
    """[spec §3.5] Purchase sets dearer than the cash, funded by sales: S(P) per order of ``orders`` (True = farms
    first) and the single dearest allowed sale. P: every unit alone, and the pairs of :func:`pair_unit` units on two
    towers (a new tower's chain pairs with standing towers' tiers only). Returned in the pruning order: one funding
    set per purchase set first (the first of ``orders``), upgrade-only sets before the ones with a new tower (spec
    §5 (e): upgrades before new towers), singles before pairs, the cheaper first; then the other funding sets."""
    from bloonsim.decision.vulnfinder import SCAN_MOAB_TIER
    from bloonsim.match.actions import SellTower

    rows_all = sale_rows(env)
    singles = list(tier_u) + list(new_u)
    def base_tier(u: Unit) -> int | None:
        t = env.towers.get(u.tid) if u.tid is not None else None
        return None if t is None else int(t.upgrade_seq.count(int(u.path)))

    deep = [u for u in singles if pair_unit(u, base_tier(u), SCAN_MOAB_TIER)]
    sets: list[tuple[Unit, ...]] = [(u,) for u in singles]
    for i, a in enumerate(deep):
        for b in deep[i + 1:]:
            if a.tid is not None and a.tid == b.tid:
                continue
            if a.tid is None and b.tid is None and a.placed == b.placed:
                continue
            if a.probe and b.probe:
                continue  # two placed towers' chains: one probe binds one placement
            sets.append((a, b))
    cash_now = env.avail(env.enact)
    top_sales = sum(sorted((r.value for r in rows_all), reverse=True)[:MAX_SALES])
    ranked: list[tuple[tuple, Candidate]] = []
    seen: set[tuple] = set()
    for P in sets:
        acts_p = tuple(a for u in P for a in u.actions)
        if all(u.tid is not None for u in P) and len(P) > 1:
            cost = _price(env, acts_p)
            if cost is None or not _native(env, acts_p):
                continue
        else:
            cost = sum(u.cost for u in P)
        need = float(cost) - cash_now
        if need <= 1e-9 or need > top_sales + 1e-9:
            continue
        allowed = allowed_sales(rows_all, tiered=[u.tid for u in P if u.tid is not None],
                                placed=[u.placed for u in P if u.placed])
        options: list[tuple[SaleRow, ...]] = []
        for ff in orders:
            s = sale_set(allowed, need, farms_first=ff)
            if s is not None:
                options.append(s)
        d = dearest_sale(allowed, need)
        if d is not None:
            options.append(d)
        rep = True  # the first funding set of this purchase set (the first pass of the pruning order)
        for S in options:
            key = (tuple(sorted(r.tid for r in S)), tuple(u.label for u in P))
            if key in seen:
                continue
            seen.add(key)
            sells = [SellTower(r.tid) for r in S]
            probe = next((u for u in P if u.probe), None)
            if probe is not None:  # a placed tower's tiers: everything at offset 0, the tiers bound on a probe
                others = [a for u in P if u is not probe for a in u.actions]
                bound = _bind(env, sells + others, probe, grant=float(cost) + 1.0)
                if bound is None:
                    continue
                rows = [(0, a) for a in bound]
            else:
                rows = [(0, a) for a in sells] + [(env.enact, a) for a in acts_p]
            label = "sell:" + "+".join(str(r.tid) for r in S) + "+" + "+".join(u.label for u in P)
            c = make(env, label, "compound", rows, cost=float(cost), origin="compound",
                     note=f"S(P) {len(S)} sales ${sum(r.value for r in S):,.0f} for ${cost:,.0f}")
            has_new = any(u.tid is None for u in P)
            ranked.append(((0 if rep else 2, int(has_new), len(P), float(cost), label), shape(P), c))
            rep = False
    ranked.sort(key=lambda x: x[0])
    # a purchase set symmetric to an earlier one (the same types and tiers on other copies: three 2-1 Apprentices
    # give three 0->31 sets) goes to a second pass: the cap keeps the distinct purchase shapes first
    shapes: set[tuple] = set()
    out = []
    for k, sh, c in ranked:
        if k[0] == 0:
            if sh in shapes:
                k = (1,) + k[1:]
            shapes.add(sh)
        out.append((k, c))
    out.sort(key=lambda x: x[0])
    return [c for _k, c in out]


def shape(P: Sequence[Unit]) -> tuple:
    """A purchase set's shape: per unit (type, tiers before, path, tiers bought) for a standing tower, (placed type,
    path, tier, at the pro spot) for a new one; order-free."""
    rows = []
    for u in P:
        if u.tid is not None:
            # path_chains labels: up:<type6>#<id>.<path>-><p1><p2> (the tiers after the chain)
            rows.append(("up", u.label.split("#", 1)[0], u.label.rsplit("->", 1)[-1], int(u.path), len(u.actions)))
        else:
            rows.append(("new", str(u.placed), int(u.path), int(u.top), "@pro" in u.label))
    return tuple(sorted(rows))


def cycle(env: Env) -> list[Candidate]:
    from bloonsim.decision.vulnfinder import CYCLE_MAX, CYCLE_MAX_SHIFT, CYCLE_MIN_SHIFT, cycle_candidates

    try:
        rows = cycle_candidates(env.state, env.me, env.gd, cap=env.cash + two_dearest(env),
                                loadout=_new_types(env),
                                min_shift=float(env.knob("scan.cycle_min_shift", CYCLE_MIN_SHIFT)),
                                max_shift=float(env.knob("scan.cycle_max_shift", CYCLE_MAX_SHIFT)),
                                max_n=int(env.knob("scan.cycle_max", CYCLE_MAX)))
    except Exception as e:  # noqa: BLE001
        env.notes.append(f"cycle: {type(e).__name__}: {e}")
        return []
    out = []
    for c in rows:
        sale = sum(float(env.sells.get(int(a.tower_id), 0.0)) for a in c.actions if _name(a) == "SellTower")
        out.append(make(env, str(c.label), "cycle", [(0, a) for a in c.actions], cost=float(c.cost) + sale,
                        origin="cycle", is_cycle=True))
    return out


def targeting(env: Env, cap: int | None = MAX_TARGETING) -> list[Candidate]:
    """Round-robin over our popping towers (most spent first): each tower's first alternative mode, then the
    second, ..., at most ``cap`` rows (None: every row)."""
    from bloonsim.decision.vulnfinder import targeting_candidates

    try:
        rows = targeting_candidates(env.state, env.me, env.gd, exclude=tuple(env.eco),
                                    max_towers=len(env.towers))
    except Exception as e:  # noqa: BLE001
        env.notes.append(f"targeting: {type(e).__name__}: {e}")
        return []
    by: dict[int, list[Any]] = {}
    for c in rows:
        by.setdefault(int(c.actions[0].tower_id), []).append(c)
    order = list(by)  # targeting_candidates' order: most spent first
    lim = len(rows) if cap is None else int(cap)
    out: list[Candidate] = []
    k = 0
    while len(out) < lim and any(len(v) > k for v in by.values()):
        for tid in order:
            if len(by[tid]) > k and len(out) < lim:
                c = by[tid][k]
                out.append(make(env, str(c.label), "targeting", [(0, a) for a in c.actions], cost=0.0,
                                origin="targeting_candidates"))
        k += 1
    return out


#: [orchestrator 2026-11-05, spec §6 m19 t8704 "up:Bloonc#534 0->10 + tgt"] the cheapest affordable single tiers
#: paired with targeting changes, and the most such pairs
TIER_TGT_TIERS = 3
TIER_TGT_MAX = 6


def _front_order(env: Env) -> dict[int, float]:
    """Our towers' distance to the track front: the leading bloon on our field (the largest share of its route
    covered, ``BloonView.distance / route_length``); {} without a bloon on the field."""
    try:
        bloons = tuple(env.ctx.obs.my_board.bloons or ())
    except AttributeError:
        return {}
    lead = max(bloons, key=lambda b: float(b.distance) / max(1e-9, float(b.route_length or 0.0)), default=None)
    if lead is None:
        return {}
    return {tid: math.hypot(float(t.x) - float(lead.x), float(t.y) - float(lead.y)) for tid, t in env.towers.items()}


def tier_targeting(env: Env, tier_cands: Sequence[Candidate]) -> list[Candidate]:
    """Kind ``tier`` pairs ``<tier label>+<tgt label>``: each of the :data:`TIER_TGT_TIERS` cheapest single tiers the
    cash pays now, with a targeting change (a mode of ``ReactionConfig.target_modes``, the targeting reactions the
    reaction catalogue offers) of another tower, the towers nearest the track front first (:func:`_front_order`;
    the most spent first without bloons), round-robin over the tiers, at most :data:`TIER_TGT_MAX`."""
    from bloonsim.decision.reactions import ReactionConfig

    modes = set(ReactionConfig().target_modes)
    singles = sorted((c for c in tier_cands if c.kind == "tier" and len(c.actions) == 1 and not c.sales
                      and c.actions[0][0] == 0 and float(c.cost) <= env.cash + 1e-6),
                     key=lambda c: (float(c.cost), c.label))[:TIER_TGT_TIERS]
    if not singles:
        return []
    front = _front_order(env)
    rows = [c for c in targeting(env, cap=None) if str(c.actions[0][1].mode) in modes]
    rows.sort(key=lambda c: front.get(int(c.actions[0][1].tower_id), 0.0))  # stable: most spent first on ties
    per = [[r for r in rows if int(r.actions[0][1].tower_id) not in set(t.upgraded_ids)] for t in singles]
    out: list[Candidate] = []
    k = 0
    while len(out) < TIER_TGT_MAX and any(len(p) > k for p in per):
        for t, p in zip(singles, per):
            if len(p) > k and len(out) < TIER_TGT_MAX:
                r = p[k]
                out.append(make(env, f"{t.label}+{r.label}", "tier", list(t.actions) + list(r.actions),
                                cost=float(t.cost), origin="path_chains+targeting"))
        k += 1
    return out


def abilities(env: Env) -> list[Candidate]:
    from bloonsim.match.actions import UseAbility

    try:
        views = tuple(env.ctx.obs.my_board.towers or ())
    except AttributeError:
        return []
    acts = tuple(UseAbility(int(t.id), int(s)) for t in views if getattr(t, "kind", "tower") == "tower"
                 for s, left in (getattr(t, "ability_ready", ()) or ()) if float(left) <= 0.0)
    if not acts:
        return []
    return [make(env, "abilities", "ability", [(0, a) for a in acts], cost=0.0, origin="abilities")]


def powers(env: Env, tier_cands: Sequence[Candidate]) -> list[Candidate]:
    """Each held defensive power alone and with the dearest tier the cash pays; the Eco Boost family when the round
    reaches the pros' round of its next use (``power_use.eco_boost_round``, p50)."""
    from bloonsim.decision import power_use
    from bloonsim.decision.reactions import DEFENSIVE_CATEGORIES, ReactionConfig, track_point
    from bloonsim.fast.powers import native_power
    from bloonsim.match.actions import ActivatePower

    gd, me = env.gd, env.me
    p = env.state.players[me]
    if float(getattr(p, "global_power_lock", 0.0) or 0.0) > 0.0:
        return []
    try:
        views = tuple(env.ctx.obs.me.powers or ())
    except AttributeError:
        views = ()
    uses = {str(t.power): int(t.uses) for t in getattr(p, "powers", ()) or ()}
    best = max((c for c in tier_cands if c.kind == "tier" and float(c.cost) <= env.cash + 1e-6 and not c.sales
                and not c.label.startswith("wait:") and all(_name(a) == "UpgradeTower" for _o, a in c.actions)),
               key=lambda c: (float(c.cost), c.label), default=None)
    sd = env.state.sides[me]
    out: list[Candidate] = []
    for pv in views:
        name = str(pv.power)
        pd = gd.powers.get(name)
        if pd is None or int(pv.uses_left) <= 0 or float(pv.ready_in) > 0.0:
            continue
        short = name.split("_", 1)[-1]
        if name in power_use.ECO_BOOST_PER_ROUND:
            r = power_use.eco_boost_round(uses.get(name, 0) + 1)
            if r is None or env.round >= int(r):
                out.append(make(env, f"power:{short}", "power", [(0, ActivatePower(name))], cost=0.0,
                                origin="power_use.eco_boost", note=f"eco boost use {uses.get(name, 0) + 1}, pro p50 r{r}"))
            continue
        if pd.category not in DEFENSIVE_CATEGORIES or pd.targeting_side not in ("Self", ""):
            continue
        if not native_power(gd, name):
            continue
        if pd.placement_mode == "Tower":
            pt = track_point(gd, sd.map_name, sd.map_side, name, float(ReactionConfig().track_fraction))
            if pt is None:
                continue
            act: Any = ActivatePower(name, x=pt[0], y=pt[1])
        elif pd.placement_mode in ("InstantUse", ""):
            act = ActivatePower(name)
        else:
            continue
        out.append(make(env, f"power:{short}", "power", [(0, act)], cost=0.0, origin="powers"))
        if best is not None:
            out.append(make(env, f"power:{short}+{best.label}", "power", [(0, act)] + list(best.actions),
                            cost=float(best.cost), origin="powers+tier"))
    return out


def attack(env: Env) -> list[Candidate]:
    """[INTERFACES §0.2] The kill scan's plans (``ctx.kill_plans``) as candidates, plus the boosted twin of a plan
    without a boost when a boost power is held and ready."""
    from bloonsim.decision import econ as E
    from bloonsim.decision.burst import exit_boost_tick
    from bloonsim.decision.rushes import BLOON_BOOST, boost_power_of_names
    from bloonsim.match.actions import ActivatePower, SendBloons

    if not env.ctx.kill_plans:
        return []
    try:
        views = tuple(env.ctx.obs.me.powers or ())
    except AttributeError:
        views = ()
    held = [str(v.power) for v in views if int(v.uses_left) > 0 and float(v.ready_in) <= 0.0]
    boost = boost_power_of_names(held, env.gd)
    out: list[Candidate] = []
    seen: set[str] = set()

    def one(plan: Any, verdict: str, power: str | None) -> None:
        pts = tuple(int(t) for t in plan.purchase_ticks)
        if not pts or plan.key in seen:
            return
        seen.add(plan.key)
        shift = max(0, env.tick - pts[0])  # a plan of an earlier scan: its schedule from now
        rows = [(t + shift - env.tick, SendBloons(so.bloonset, camo=so.camo, regrow=so.regrow))
                for so, t in zip(plan.sends, pts)]
        if plan.boost_tick is not None:
            rows.append((int(plan.boost_tick) + shift - env.tick, ActivatePower(power or BLOON_BOOST)))
        _loss, _r, pen = E.send_penalty(float(plan.eco or 0.0), env.round, env.behaviour, env.gd)
        out.append(make(env, f"send:{plan.key}", "attack", rows, cost=float(plan.cost), origin="kill_scan",
                        plan=plan, penalty=float(pen), note=f"verdict {verdict}"))

    for plan, verdict in env.ctx.kill_plans:
        one(plan, str(verdict), boost)
        if plan.boost == "none" and plan.boost_tick is None and boost is not None:
            anchor = next((i for i, so in enumerate(plan.sends)
                           if any(m in str(so.bloonset).upper() for m in E.MOAB_CLASS)), 0)
            spawn = plan.wave_starts[anchor] if anchor < len(plan.wave_starts) else plan.first_spawn_tick
            bt = exit_boost_tick(plan.purchase_ticks, anchor, int(spawn))
            if bt is not None:
                try:
                    twin = replace(plan, boost="exit", boost_tick=int(bt))
                except (TypeError, ValueError):
                    continue
                one(twin, str(verdict), boost)
    return out


# ------------------------------------------------------------------------------------------------------------------
# the API
# ------------------------------------------------------------------------------------------------------------------

def generate(ctx: PlanContext, *, hold_fails: bool = False, hold_dead: bool | None = None) -> list[Candidate]:
    """Every candidate of spec §3 (hold first), each affordable (cash + its sales + the income to its last purchase
    tick). ``hold_fails``: the hold branch's worst-case loss exceeds the tolerance (pairs and compounds are generated
    then). ``hold_dead`` (optional): the hold branch dies (S(P) sells farms first) / does not (non-farms first);
    None = both orders."""
    env = make_env(ctx)
    tier_u = tier_units(env)
    new_u = new_units(env)
    tc = tiers(env, tier_u, hold_fails=hold_fails)
    tc = tc + tier_targeting(env, tc)
    out: list[Candidate] = hold(env) + economy(env) + eco_send(env) + tc + attack(env)
    if hold_fails:
        orders = (True, False) if hold_dead is None else ((True,) if hold_dead else (False,))
        out += compounds(env, tier_u, new_u, orders=orders)
    out += new_towers(env, new_u) + cycle(env) + powers(env, tc) + targeting(env) + abilities(env)
    keep = [c for c in out if affordable(env, c)]
    ctx.notes.extend(f"candidates: {n}" for n in env.notes)
    return keep


def _multiset(c: Candidate) -> tuple:
    return tuple(sorted(repr(a) for _o, a in c.actions))


def _purchases(c: Candidate) -> tuple:
    return tuple(sorted(repr(a) for _o, a in c.actions if _name(a) in PURCHASES
                        or (_name(a) == "ActivatePower" and not _defensive_power(a))))


def _frees(c: Candidate) -> tuple:
    return tuple(sorted(repr(a) for _o, a in c.actions if _name(a) in FREE
                        or (_name(a) == "ActivatePower" and _defensive_power(a))))


def _defensive_power(a: Any) -> bool:
    from bloonsim.decision import power_use

    return str(getattr(a, "power", "")) not in power_use.ECO_BOOST_PER_ROUND


def _lottery_second(env: Env, c: Candidate) -> bool:
    """[lottery] ``c`` places a second copy of the lottery tower or tiers a copy that is not the first
    (``player._lottery_second_copy``)."""
    if not env.lottery:
        return False
    ids = sorted(int(t.id) for t in env.towers.values() if t.type_name == env.lottery)
    n = len(ids)
    for _o, a in c.actions:
        nm = _name(a)
        if nm == "SellTower" and int(a.tower_id) in ids:
            n -= 1
        elif nm == "PlaceTower" and str(a.tower) == env.lottery:
            n += 1
            if n > 1:
                return True
        elif nm == "UpgradeTower" and ids and int(a.tower_id) in ids[1:]:
            return True
    return False


def _lottery_over_share(env: Env, c: Candidate) -> bool:
    """The lottery type's spend share (its towers' total spent + this candidate's purchase of it) over
    ``lottery.spend_share`` of our tower spend (pro.json)."""
    share = float(env.knob("lottery.spend_share", 0.0) or 0.0)
    if share <= 0 or not env.lottery:
        return False
    total = sum(float(getattr(t, "total_spent", 0.0) or 0.0) for t in env.towers.values()) + float(c.cost)
    mine = sum(float(getattr(t, "total_spent", 0.0) or 0.0) for t in env.towers.values()
               if t.type_name == env.lottery)
    mine += float(c.cost)  # a second-copy candidate's purchase is the lottery tower's (upper bound)
    return mine / max(1.0, total) > share


def prune(cands: Sequence[Candidate], ctx: PlanContext, *, hold_fails: bool, cap: int = CAP) -> list[Candidate]:
    """Spec §3 pruning, in order: affordability; duplicates by action multiset (the first kept); dominance (a
    candidate with the purchases of a cheaper one plus free actions only when the hold fails); the lottery second
    copy past ``lottery.spend_share``; then, over ``cap``: one candidate of every kind (in :data:`KINDS` order),
    every targeting row when the hold fails, then the rest by kind priority (every generator stays represented)."""
    env = make_env(ctx)
    rows = [c for c in cands if affordable(env, c)]
    seen: set[tuple] = set()
    uniq = []
    for c in sorted(rows, key=lambda c: KINDS.index(c.kind) if c.kind in KINDS else len(KINDS)):
        k = _multiset(c)
        if k in seen:
            continue
        seen.add(k)
        uniq.append(c)
    if not hold_fails:
        by_p: dict[tuple, list[Candidate]] = {}
        for c in uniq:
            by_p.setdefault(_purchases(c), []).append(c)
        keep = []
        for c in uniq:
            fc = set(_frees(c))
            dom = any(o is not c and set(_frees(o)) < fc and float(o.cost) <= float(c.cost) + 1e-9
                      for o in by_p[_purchases(c)])
            if not dom:
                keep.append(c)
        uniq = keep
    uniq = [c for c in uniq if not (_lottery_second(env, c) and _lottery_over_share(env, c))]
    if len(uniq) <= int(cap):
        return uniq
    chosen: list[Candidate] = []
    ids: set[int] = set()
    for k in KINDS:
        c = next((x for x in uniq if x.kind == k), None)
        if c is not None and len(chosen) < int(cap):
            chosen.append(c)
            ids.add(id(c))
    if hold_fails:  # [orchestrator 2026-11-05] the single targeting changes stay when the hold fails (free holds)
        for c in uniq:
            if c.kind == "targeting" and id(c) not in ids and len(chosen) < int(cap):
                chosen.append(c)
                ids.add(id(c))
    for k in KINDS:
        for c in uniq:
            if len(chosen) >= int(cap):
                break
            if c.kind == k and id(c) not in ids:
                chosen.append(c)
                ids.add(id(c))
    order = {id(c): i for i, c in enumerate(uniq)}
    return sorted(chosen, key=lambda c: (KINDS.index(c.kind) if c.kind in KINDS else len(KINDS), order[id(c)]))


def counts(cands: Iterable[Candidate]) -> dict[str, int]:
    out: dict[str, int] = {}
    for c in cands:
        out[c.kind] = out.get(c.kind, 0) + 1
    return {k: out[k] for k in KINDS if k in out}


def signature(ctx: PlanContext) -> tuple:
    """``speculate.signature`` (round, his board hash, his cash, his lives, our board hash, our cash) extended by our
    lives, the hash of the waves queued / in flight on both fields and both powers-left tuples."""
    from bloonsim.decision.speculate import board_hash

    o = ctx.obs
    me, him = o.me, o.opponent

    def waves(board: Any) -> tuple:
        return tuple((str(s.bloonset), bool(s.camo), bool(s.regrow), int(getattr(s, "queued_tick", 0) or 0))
                     for s in (getattr(board, "incoming_sends", None) or ()))

    def left(pv: Any) -> tuple:
        return tuple((str(p.power), int(p.uses_left)) for p in (getattr(pv, "powers", None) or ()))

    # Observation.own_field_sends rows are (first_tick, bloonset, bloon, spawned, quantity, new): the wave's identity
    # (first tick, set, bloon, quantity) without the per-tick spawn count / new flag
    own = tuple((int(s[0]), str(s[1]), str(s[2]), int(s[4])) for s in (getattr(o, "own_field_sends", None) or ()))
    base = (int(o.round), board_hash(o.opponent_board.towers), float(him.cash or 0), int(him.lives or 0),
            board_hash(o.my_board.towers), float(me.cash or 0))
    return base + (int(me.lives or 0), hash((waves(o.my_board), waves(o.opponent_board), own)), left(me), left(him))
