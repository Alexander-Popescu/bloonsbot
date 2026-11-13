"""The ANSWER table's rows (T3, docs/PLAN_2026-11-07_PRUNE_AND_TABLES.md §2.4, owner answers Q5 / Q6): every priced
defensive move we could make now, as plain data the DefenceLab (T6) forks against his plausible rushes.

:func:`enumerate_answers` returns :class:`AnswerSpec` rows (schema :data:`SCHEMA`):

* ``hold``: nothing (always first);
* ``upgrade``: the next tier of every standing non-eco tower, on both paths (legal combo, native in the C++ engine);
* ``chain``: the next two tiers of one path of one tower, priced as the sum (tier by tier);
* ``place``: a new tower of each loadout type (no eco tower, no manual-aim tower) at its pro spot
  (``maps_ai.placement.pro_spot``), else at the coverage spot (``best_spot``); a spot the game refused this match
  (``bad_spots``) is skipped;
* ``place_chain``: that placement plus its first tier, and plus its first two tiers, on each path; the tiers name
  the new tower by :data:`NEW_TOWER` (``-1``), bound to the real id by :func:`apply_answer` once the placement lands;
* ``targeting``: every mode the tower's targeting box offers (``loadout.targeting.tower_options``: First / Last /
  Close / Strong and the tower's own modes) other than the current one, for every tower whose type is not in
  ``NO_TARGET_TYPES``, and the Ace's other flight paths (``TowerCommand(id, "flight_path", (delta,))``, the paths of
  ``loadout.targeting.path_offsets``); free rows (cost 0);
* ``ability``: every ready ability (``engine.abilities``: the tower's own slots, else its aircraft's; the readiness
  test of ``fork.killfinder._ability_actions`` / ``search.moves.ability_usable``), each alone and all together; free
  rows (an ability's cooldown is not priced: one note per row says so);
* ``power``: every defensive power we hold with a use left and ready within :data:`POWER_READY_WINDOW_S` (Tower /
  Track category, self-targeted, native: Tower Boost, Red Hot Spikes at the exit spot, Glue / Lightning / Glue Storm
  ...), at its ready tick when it is still cooling down; priced by :func:`power_price` (never free, owner Q5);
* ``sell_fund``: every cash row whose cost exceeds the cash, with the cheapest sufficient sells in :func:`sell_order`
  (farms by latest next-tier payback first, then banks, then defence towers by lowest sell value; ``sell_order``
  overrides) sold first; ``base`` names the funded row's kind. A row costing more than the cash exists only in this
  form; one the cash plus every allowed sale cannot fund does not exist;
* ``compound``: two rows at once (an upgrade plus a targeting change on the same tower, a power plus an upgrade, a
  place plus an upgrade on another tower, two upgrades), capped so the table stays within ``max_specs``.

Every row's actions carry their offsets (ticks from the state's tick) at enact latency: the first action at
``enact_ticks`` (the search's ``SearchContext.enact_ticks`` default, 48), each next one a human gap later
(``rush.burst.human_gap_s``: the pros' p50 gap between two sends, the same one again or another one). Rows whose
post-apply board (:func:`board_signature`: per tower type, tiers, spot, targeting, flight path) and power / abilities
are identical are one row (the first in generation order: the simpler kind, the cheaper one). Ordering: ``hold``
first, then ``net_cash`` ascending, then ``key``.

**Power price** (:func:`power_price`): ``V(r_f) x max_uses / uses_left`` where ``V(r)`` is the pros' cash on hand when
they answered a rush with a defensive power (``rush.powers.purchase_threshold(r, "p75")``: a purchase that holds and
costs no more than this is one the pros would buy instead of the power, so one use is worth at least this much in
round ``r``'s bucket), ``r_f = max(round now, rush.powers.schedule_round(power, category, uses + 1, "p50"))`` is the
round the pros make this ordinal use of the power (spending it now loses it there), and ``max_uses / uses_left`` is the
scarcity (the last of three uses costs three times the first). Never below :data:`MIN_POWER_PRICE` (no table: that
floor), so a power is never free. The priced cost is ``power_price``; ``cost`` / ``net_cash`` stay cash.

**Targeting priors** (:data:`TARGETING_PRIORS`, :func:`targeting_rows_for`): a minimal first cut from the known pro
patterns (owner Q6): Strong on the MOAB-class answer tower when a blimp is sent, Last for leaking ceramics on the exit
tower, First on the camo / lead answer. T3b mines the real (round, rush family, tower, targeting) table from the pro
rush rows (``bloonsim/opponent/live_rush_rows.json`` and the dataset) so both labs share it.

Not enumerated here (see the module's report in the T3 hand-back): eco towers' tiers (the ECO table's moves), the
Eco Boost family and Bloon / Sabotage powers (not defensive answers), TargetTower-placed powers (none defensive),
manual-aim towers (no Dartling / Mortar live), village-bought tiers of a new tower's chain at other spots, and sells
of a tower for its own sake (a sale is only a funding source here). Pure functions of the state: ``state`` is never
mutated (spots and probes read it; :func:`apply_answer` runs on a clone).
"""

from __future__ import annotations

import builtins
import math
from dataclasses import dataclass, field, fields, replace
from types import SimpleNamespace
from typing import Any, Iterable, Mapping, Sequence

SCHEMA = "answer_spec/1"
KINDS: tuple[str, ...] = ("hold", "upgrade", "chain", "place", "place_chain", "targeting", "ability", "power",
                          "sell_fund", "compound")
#: the tower id a row's tiers name for the tower its own PlaceTower puts down (bound by :func:`apply_answer`)
NEW_TOWER = -1
#: the most rows of one table (:func:`enumerate_answers` ``max_specs``)
MAX_SPECS = 300
#: a defensive power ready within this many seconds is offered at its ready tick (``search.moves`` the same)
POWER_READY_WINDOW_S = 6.0
#: the least a power use is priced at (no ``power_use.json`` row): powers are never free
MIN_POWER_PRICE = 1.0
#: the round a power's ``V(r)`` defaults to when the table has no ordinal row
_ROUND_FALLBACK = 1
_round = builtins.round


def _enact_default() -> int:
    """The search's enact latency (``search.candidates.SearchContext.enact_ticks``'s default)."""
    try:
        from bloonsim.search.candidates import SearchContext

        return int(SearchContext.__dataclass_fields__["enact_ticks"].default)
    except Exception:  # noqa: BLE001 - the search package gone (T9): the value it had
        return 48


ENACT_TICKS = _enact_default()


# ------------------------------------------------------------------------------------------------------------------
# the row
# ------------------------------------------------------------------------------------------------------------------

def _name(a: Any) -> str:
    return type(a).__name__


def action_to_dict(a: Any) -> dict[str, Any]:
    """An Action as plain data: ``{"type": <class>, <field>: <value>, ...}`` (``rng_state`` left out while None)."""
    d: dict[str, Any] = {"type": _name(a)}
    for f in fields(a):
        v = getattr(a, f.name)
        if f.name == "rng_state" and v is None:
            continue
        d[f.name] = list(v) if isinstance(v, tuple) else v
    return d


def action_from_dict(d: Mapping[str, Any]) -> Any:
    from bloonsim.match.actions import ACTION_TYPES

    cls = {c.__name__: c for c in ACTION_TYPES}[str(d["type"])]
    kw = {k: (tuple(v) if isinstance(v, list) else v) for k, v in d.items() if k != "type"}
    return cls(**kw)


@dataclass(frozen=True)
class AnswerSpec:
    """One priced defensive move (see the module docstring). ``actions``: (offset ticks from the state's tick,
    Action), sorted by offset. ``cost``: the cash its purchases cost; ``sells``: (tower id, sell value) it sells first;
    ``net_cash = cost - sum(sells)``. ``power`` / ``power_price``: the power it uses and that use's priced future
    value (:func:`power_price`). ``targets``: the standing towers it upgrades / retargets / fires; ``new_types``: the
    types it places; ``upgraded``: (tower id, path, tier after) per tier bought (:data:`NEW_TOWER` for its own new
    tower); ``targeting``: (tower id, mode) per targeting change (``"path:<i>"`` for a flight path). ``base``: the kind
    a ``sell_fund`` row funds (else "")."""

    kind: str
    actions: tuple[tuple[int, Any], ...]
    cost: float
    sells: tuple[tuple[int, float], ...] = ()
    net_cash: float = 0.0
    power: str | None = None
    power_price: float = 0.0
    targets: tuple[int, ...] = ()
    new_types: tuple[str, ...] = ()
    upgraded: tuple[tuple[int, int, int], ...] = ()
    targeting: tuple[tuple[int, str], ...] = ()
    key: str = ""
    note: str = ""
    base: str = ""

    @property
    def sales(self) -> float:
        return float(sum(v for _t, v in self.sells))

    def to_dict(self) -> dict[str, Any]:
        return {"schema": SCHEMA, "kind": self.kind,
                "actions": [[int(o), action_to_dict(a)] for o, a in self.actions],
                "cost": float(self.cost), "sells": [[int(t), float(v)] for t, v in self.sells],
                "net_cash": float(self.net_cash), "power": self.power, "power_price": float(self.power_price),
                "targets": [int(t) for t in self.targets], "new_types": list(self.new_types),
                "upgraded": [[int(t), int(p), int(k)] for t, p, k in self.upgraded],
                "targeting": [[int(t), str(m)] for t, m in self.targeting], "key": self.key, "note": self.note,
                "base": self.base}

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "AnswerSpec":
        if d.get("schema", SCHEMA) != SCHEMA:
            raise ValueError(f"not a {SCHEMA} row: {d.get('schema')!r}")
        return cls(kind=str(d["kind"]), actions=tuple((int(o), action_from_dict(a)) for o, a in d["actions"]),
                   cost=float(d["cost"]), sells=tuple((int(t), float(v)) for t, v in d.get("sells") or ()),
                   net_cash=float(d.get("net_cash", d["cost"])), power=d.get("power"),
                   power_price=float(d.get("power_price") or 0.0),
                   targets=tuple(int(t) for t in d.get("targets") or ()),
                   new_types=tuple(str(t) for t in d.get("new_types") or ()),
                   upgraded=tuple((int(t), int(p), int(k)) for t, p, k in d.get("upgraded") or ()),
                   targeting=tuple((int(t), str(m)) for t, m in d.get("targeting") or ()),
                   key=str(d.get("key", "")), note=str(d.get("note", "")), base=str(d.get("base", "")))


HOLD = AnswerSpec(kind="hold", actions=(), cost=0.0, key="hold", note="nothing")


# ------------------------------------------------------------------------------------------------------------------
# the context of one enumeration
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class _Draft:
    """A row before funding and offsets: ``acts`` in issue order, ``min_off`` per action (a power's ready tick)."""

    kind: str
    acts: tuple[Any, ...]
    cost: float
    key: str
    note: str = ""
    power: str | None = None
    power_price: float = 0.0
    min_off: tuple[int, ...] = ()


@dataclass
class _Ctx:
    state: Any
    me: int
    gd: Any
    cash: float
    rnd: int
    enact: int
    loadout: tuple[str, ...]
    eco: frozenset[str]
    towers: dict[int, Any]
    sell_values: dict[int, float]
    sell_order: tuple[int, ...]
    env: Any
    gap_same: int
    gap_change: int
    notes: list[str] = field(default_factory=list)


def _gaps() -> tuple[int, int]:
    """The human gaps (ticks) between two steps of one row: the same action again, another one."""
    try:
        from bloonsim.rush.burst import human_gap_s

        return (max(1, int(_round(human_gap_s(True) * 60.0))), max(1, int(_round(human_gap_s(False) * 60.0))))
    except Exception:  # noqa: BLE001 - no burst table: one tick
        return 1, 1


def _spot_env(state: Any, me: int, gd: Any, loadout: Sequence[str], bad_spots: Iterable[Any] = ()) -> Any:
    """The light ``search.moves.Env`` stand-in ``maps_ai.placement``'s spot functions read."""
    from bloonsim.economy.sells import ECO_TOWERS

    sd = state.sides[int(me)]
    lt = tuple(str(t) for t in loadout)
    lottery = lt[3] if len(lt) > 3 and lt[3] not in ECO_TOWERS else ""
    towers = {int(tid): t for tid, t in sd.towers.items()
              if getattr(t, "kind", "tower") == "tower" and t.type_name in gd.towers}
    return SimpleNamespace(ctx=SimpleNamespace(cache={"bad_spots": tuple(bad_spots or ())}), state=state, gd=gd,
                           me=int(me), loadout=lt, lottery=lottery, map_name=str(sd.map_name),
                           side=str(sd.map_side), towers=towers, notes=[])


def _ctx(state: Any, me: int, gd: Any, *, cash: float | None, loadout: Sequence[str], rnd: int | None,
         enact_ticks: int, sell_order: Sequence[int] | None, bad_spots: Iterable[Any]) -> _Ctx:
    from bloonsim.economy.sells import ECO_TOWERS, sell_values

    me = int(me)
    sd = state.sides[me]
    towers = {int(tid): t for tid, t in sorted(sd.towers.items())
              if getattr(t, "kind", "tower") == "tower" and t.type_name in gd.towers}
    try:
        sv = {int(t): float(v) for t, v in sell_values(state, gd, me, {t.type_name for t in towers.values()})}
    except Exception:  # noqa: BLE001 - no sell prices: no sales
        sv = {}
    r = int(rnd) if rnd is not None else int(getattr(sd.round, "round", 0) or state.round.current or 0)
    g1, g2 = _gaps()
    c = _Ctx(state=state, me=me, gd=gd, cash=float(state.players[me].cash if cash is None else cash), rnd=r,
             enact=int(enact_ticks), loadout=tuple(str(t) for t in loadout),
             eco=frozenset(t for t in ECO_TOWERS if t in gd.towers), towers=towers, sell_values=sv, sell_order=(),
             env=_spot_env(state, me, gd, loadout, bad_spots), gap_same=g1, gap_change=g2)
    c.sell_order = tuple(int(t) for t in sell_order) if sell_order is not None else tuple(default_sell_order(c))
    return c


# ------------------------------------------------------------------------------------------------------------------
# prices
# ------------------------------------------------------------------------------------------------------------------

def _tiers(t: Any) -> list[int]:
    return [int(t.upgrade_seq.count(0)), int(t.upgrade_seq.count(1))]


def price_actions(state: Any, me: int, gd: Any, acts: Sequence[Any]) -> float | None:
    """The cash ``acts`` cost in order (``match.match.tower_price``, the engine's rule: base / tier price x
    PriceModifier, village Cost modifiers, multiples of 5), tier by tier per tower; a tier of :data:`NEW_TOWER` at
    the row's placement spot. None: a tier past the path's last, an id not on the board, an illegal combo, an upgrade
    the C++ engine refuses."""
    from bloonsim.fast.bridge import upgrade_native
    from bloonsim.match.match import tower_price

    me = int(me)
    sd = state.sides[me]
    total = 0.0
    tiers: dict[int, list[int]] = {}
    seqs: dict[int, tuple[int, ...]] = {}
    types: dict[int, str] = {}
    spots: dict[int, tuple[float, float]] = {}
    for a in acts:
        n = _name(a)
        if n == "PlaceTower":
            td = gd.towers.get(str(a.tower))
            if td is None:
                return None
            total += float(tower_price(state, gd, me, float(td.base_cost), float(a.x), float(a.y),
                                       type_name=str(a.tower)))
            tiers[NEW_TOWER], seqs[NEW_TOWER], types[NEW_TOWER] = [0, 0], (), str(a.tower)
            spots[NEW_TOWER] = (float(a.x), float(a.y))
        elif n == "UpgradeTower":
            tid, path = int(a.tower_id), int(a.path)
            if tid not in tiers:
                t = sd.towers.get(tid)
                if t is None or getattr(t, "kind", "tower") != "tower":
                    return None
                tiers[tid], seqs[tid], types[tid] = _tiers(t), tuple(t.upgrade_seq), str(t.type_name)
                spots[tid] = (float(t.x), float(t.y))
            td = gd.towers[types[tid]]
            cur = tiers[tid]
            if path not in (0, 1) or cur[path] >= len(td.upgrade_prices[path]):
                return None
            nxt = list(cur)
            nxt[path] += 1
            if tuple(nxt) not in td.legal_combos or not upgrade_native(gd, types[tid], seqs[tid], path):
                return None
            base = float(td.upgrade_prices[path][cur[path]])
            x, y = spots[tid]
            if tid == NEW_TOWER:
                total += float(tower_price(state, gd, me, base, x, y, type_name=types[tid]))
            else:
                total += float(tower_price(state, gd, me, base, x, y, tower_id=tid))
            tiers[tid] = nxt
            seqs[tid] = seqs[tid] + (path,)
    return total


def power_value(round_: int) -> float | None:
    """``V(r)``: the pros' cash on hand when they answered a rush with a defensive power, p75, in round ``r``'s bucket
    (``rush.powers.purchase_threshold``); None without the table."""
    from bloonsim.rush import powers as PU

    return PU.purchase_threshold(int(round_), "p75")


def power_price(gd: Any, power: str, *, uses: int, max_uses: int, round_: int) -> float:
    """The priced future value of one use of ``power`` now (module docstring): ``V(r_f) x max_uses / uses_left``,
    ``r_f`` = max(``round_``, the pros' p50 round of use number ``uses + 1``), at least :data:`MIN_POWER_PRICE`."""
    from bloonsim.rush import powers as PU

    pd = gd.powers.get(power) if gd is not None else None
    cat = str(getattr(pd, "category", "") or ("Track" if power.startswith("TrackPower") else "Tower"))
    left = max(1, int(max_uses) - int(uses))
    sched = PU.schedule_round(power, cat, int(uses) + 1, "p50")
    r_f = max(int(round_), int(sched) if sched is not None else _ROUND_FALLBACK)
    v = power_value(r_f)
    if v is None:
        return MIN_POWER_PRICE
    return max(MIN_POWER_PRICE, float(v) * float(max(1, int(max_uses))) / float(left))


# ------------------------------------------------------------------------------------------------------------------
# the sell order
# ------------------------------------------------------------------------------------------------------------------

def _is_bank(gd: Any, t: Any) -> bool:
    from bloonsim.economy import ledger as L

    if str(t.type_name) == "MonkeyBank":
        return True
    p1, p2 = _tiers(t)
    _dep, cap, _ic = L.bank_params(gd, str(t.type_name), p1, p2)
    return cap > 0


def _farm_rate(gd: Any, typ: str, p1: int, p2: int) -> float:
    from bloonsim.economy import ledger as L

    dep, cap, _ic = L.bank_params(gd, typ, p1, p2)
    return dep if cap > 0 else L.farm_rate(gd, [(typ, p1, p2)])


def next_tier_payback(c: _Ctx, tid: int) -> float:
    """Rounds for the farm's best next tier (``economy.ledger.next_tier``, the bank path too) to pay back its price
    from the banana / deposit rate it adds; inf when none adds a rate (a 4-x farm, an unknown combo)."""
    from bloonsim.economy import ledger as L
    from bloonsim.match.actions import UpgradeTower

    t = c.towers[tid]
    p1, p2 = _tiers(t)
    typ = str(t.type_name)
    before = _farm_rate(c.gd, typ, p1, p2)
    best = math.inf
    for path, a, b in L.next_tier(p1, p2, bank=True):
        cost = price_actions(c.state, c.me, c.gd, (UpgradeTower(tid, int(path)),))
        if cost is None:
            continue
        d = _farm_rate(c.gd, typ, int(a), int(b)) - before
        if d > 1e-9:
            best = min(best, float(cost) / d)
    return best


def default_sell_order(c: _Ctx) -> list[int]:
    """Farms by latest next-tier payback first (the farm whose future pays least goes first; ties: the cheaper sale,
    then the id), then banks (cheapest sale first), then defence towers by lowest sell value (then the id). Towers
    with no sell value are not sold."""
    farms, banks, other = [], [], []
    for tid, t in sorted(c.towers.items()):
        v = float(c.sell_values.get(tid, 0.0))
        if v <= 0.0:
            continue
        if t.type_name in c.eco:
            if _is_bank(c.gd, t):
                banks.append((v, tid))
            else:
                pb = next_tier_payback(c, tid)
                farms.append((-pb if math.isfinite(pb) else -math.inf, v, tid))
        else:
            other.append((v, tid))
    farms.sort()
    banks.sort()
    other.sort()
    return [r[-1] for r in farms] + [r[-1] for r in banks] + [r[-1] for r in other]


def sell_order(state: Any, me: int, gd: Any, *, loadout: Sequence[str] = ()) -> list[int]:
    """The default funding order of ``me``'s towers on ``state`` (:func:`default_sell_order`)."""
    return list(_ctx(state, me, gd, cash=None, loadout=loadout, rnd=None, enact_ticks=ENACT_TICKS, sell_order=None,
                     bad_spots=()).sell_order)


# ------------------------------------------------------------------------------------------------------------------
# drafts: one function per family
# ------------------------------------------------------------------------------------------------------------------

def _upgrade_drafts(c: _Ctx) -> tuple[list[_Draft], list[_Draft]]:
    """(next tier of each standing non-eco tower on both paths, the next two tiers of one path)."""
    from bloonsim.match.actions import UpgradeTower

    ups: list[_Draft] = []
    chains: list[_Draft] = []
    for tid, t in sorted(c.towers.items()):
        if t.type_name in c.eco:
            continue
        p = _tiers(t)
        for path in (0, 1):
            one = (UpgradeTower(tid, path),)
            cost1 = price_actions(c.state, c.me, c.gd, one)
            if cost1 is None:
                continue
            a1 = list(p)
            a1[path] += 1
            ups.append(_Draft("upgrade", one, cost1, f"up:{tid}.{path}->{a1[0]}{a1[1]}",
                              note=f"{t.type_name}#{tid} {p[0]}-{p[1]} -> {a1[0]}-{a1[1]} ${cost1:,.0f}"))
            two = one + (UpgradeTower(tid, path),)
            cost2 = price_actions(c.state, c.me, c.gd, two)
            if cost2 is None:
                continue
            a2 = list(a1)
            a2[path] += 1
            chains.append(_Draft("chain", two, cost2, f"chain:{tid}.{path}->{a2[0]}{a2[1]}",
                                 note=f"{t.type_name}#{tid} {p[0]}-{p[1]} -> {a2[0]}-{a2[1]} ${cost2:,.0f}"))
    return ups, chains


def _place_types(c: _Ctx) -> list[str]:
    from bloonsim.loadout.loadouts import MANUAL_AIM_TOWERS

    return [t for t in dict.fromkeys(c.loadout)
            if t in c.gd.towers and t not in c.eco and t not in MANUAL_AIM_TOWERS]


def _spot(c: _Ctx, typ: str) -> tuple[tuple[float, float], str] | None:
    from bloonsim.maps_ai.placement import bad_spot, best_spot, can_place, pro_spot

    try:
        p = pro_spot(c.env, typ)
    except Exception as e:  # noqa: BLE001 - no pro line / book for this map side
        c.notes.append(f"pro spot {typ}: {type(e).__name__}: {e}")
        p = None
    if p is not None:
        return (float(p[0]), float(p[1])), "pro"
    try:
        p = best_spot(c.env, typ)
    except Exception as e:  # noqa: BLE001
        c.notes.append(f"best spot {typ}: {type(e).__name__}: {e}")
        p = None
    if p is None or bad_spot(c.env.ctx, p[0], p[1]) or not can_place(c.env, typ, p[0], p[1]):
        return None
    return (float(p[0]), float(p[1])), "coverage"


def _place_drafts(c: _Ctx) -> tuple[list[_Draft], list[_Draft]]:
    """(a new tower of each loadout type at its spot, its place + 1-tier / place + 2-tier chains on each path)."""
    from bloonsim.match.actions import PlaceTower, UpgradeTower

    places: list[_Draft] = []
    chains: list[_Draft] = []
    for typ in _place_types(c):
        hit = _spot(c, typ)
        if hit is None:
            c.notes.append(f"place {typ}: no spot")
            continue
        (x, y), src = hit
        act = PlaceTower(typ, x, y)
        cost = price_actions(c.state, c.me, c.gd, (act,))
        if cost is None:
            continue
        at = f"{typ}@{x:.1f},{y:.1f}"
        places.append(_Draft("place", (act,), cost, f"place:{at}", note=f"{typ} at the {src} spot ${cost:,.0f}"))
        for path in (0, 1):
            acts: tuple[Any, ...] = (act,)
            for n in (1, 2):
                acts = acts + (UpgradeTower(NEW_TOWER, path),)
                k = price_actions(c.state, c.me, c.gd, acts)
                if k is None:
                    break
                p = (n, 0) if path == 0 else (0, n)
                chains.append(_Draft("place_chain", acts, k, f"place_chain:{at}->{p[0]}{p[1]}",
                                     note=f"{typ} at the {src} spot -> {p[0]}-{p[1]} ${k:,.0f}"))
    return places, chains


def _targeting_drafts(c: _Ctx) -> list[_Draft]:
    """Every offered targeting mode other than the current one and every other flight path, per tower (free)."""
    from bloonsim.loadout.targeting import NO_TARGET_TYPES, n_paths, tower_options
    from bloonsim.match.actions import SetTargeting, TowerCommand

    out: list[_Draft] = []
    for tid, t in sorted(c.towers.items()):
        if t.type_name in NO_TARGET_TYPES or t.type_name in c.eco:
            continue
        try:
            modes, cur_path = tower_options(c.state, c.gd, tid)
        except Exception as e:  # noqa: BLE001 - a tower without a targeting say
            c.notes.append(f"targeting #{tid}: {type(e).__name__}: {e}")
            continue
        cur = str(t.targeting) if t.targeting is not None else None
        for m in modes:
            if m == cur:
                continue
            out.append(_Draft("targeting", (SetTargeting(tid, str(m)),), 0.0, f"tgt:{tid}->{m}",
                              note=f"{t.type_name}#{tid} {cur} -> {m}"))
        if cur_path is not None:
            n = n_paths()
            for p in range(n):
                if p == int(cur_path):
                    continue
                out.append(_Draft("targeting", (TowerCommand(tid, "flight_path", ((p - int(cur_path)) % n,)),), 0.0,
                                  f"tgt:{tid}->path{p}", note=f"{t.type_name}#{tid} flight path {cur_path} -> {p}"))
    return out


def _ability_actions(c: _Ctx) -> list[Any]:
    """``UseAbility`` of every ready ability slot of our towers (own slots: ``ability_ready``; an aircraft's: the
    aircraft ``aircraft_user`` picks is enabled and ready), by id then slot."""
    from bloonsim.engine.abilities import ability_ready, aircraft_user, tower_ability_slots, usable_ability_slots
    from bloonsim.match.actions import UseAbility

    sd = c.state.sides[c.me]
    out = []
    for tid, t in sorted(c.towers.items()):
        try:
            own = tower_ability_slots(c.gd, t)
            slots = usable_ability_slots(sd, c.gd, t)
        except Exception:  # noqa: BLE001 - a tower the ability data cannot read
            continue
        for slot in slots:
            try:
                if slot in own:
                    ok = ability_ready(t, slot)
                else:
                    u = aircraft_user(sd, c.gd, t, slot)
                    ok = u is not None and bool(u[0].enabled and ability_ready(u[0], u[1]))
            except Exception:  # noqa: BLE001
                ok = False
            if ok:
                out.append(UseAbility(tid, int(slot)))
    return out


def _ability_drafts(c: _Ctx) -> list[_Draft]:
    acts = _ability_actions(c)
    out = [_Draft("ability", (a,), 0.0, f"ability:{a.tower_id}.{a.slot}",
                  note=f"{c.towers[int(a.tower_id)].type_name}#{a.tower_id} slot {a.slot} (cooldown not priced)")
           for a in acts]
    if len(acts) > 1:
        out.append(_Draft("ability", tuple(acts), 0.0, "ability:all", note=f"{len(acts)} abilities (not priced)"))
    return out


def power_refused_now(state: Any, gd: Any, me: int, name: str) -> str | None:
    """The reason the engine's own button check (``match.powers.activate_power``, before placement: Power Lock
    sabotage, no uses left, the global power lock, the tracker's cooldown) refuses ``name`` for player ``me`` on
    ``state`` now (``power_locked`` / ``power_no_uses`` / ``power_not_ready``); None when it would accept the press.
    A state the check cannot read (a stand-in) reads None."""
    try:
        from bloonsim.engine.tasks import powers_sabotage as sab
        from bloonsim.match import powers as mp

        t = mp.tracker(state, int(me), str(name))
        if t is None:
            return "not_in_loadout"
        if sab.ui_feature_disabled(state, int(me), sab.FEATURE_POWERS):
            return "power_locked"
        if int(t.uses) >= int(t.max_uses):
            return "power_no_uses"
        if float(state.players[int(me)].global_power_lock or 0.0) > 0.0:
            return "power_locked"
        if float(t.elapsed) < float(mp.cooldown_of(state, gd, int(me), str(name))):
            return "power_not_ready"
    except Exception:  # noqa: BLE001 - a stand-in state: the match decides
        return None
    return None


def _power_drafts(c: _Ctx) -> list[_Draft]:
    """Each held defensive power with a use left that the engine's own check accepts at the base tick
    (:func:`power_refused_now`; F7 of the 2026-11-12 loss reading: a power under our own global power lock was
    offered at its ready offset, the core shifts a row's first action to offset 0, and the engine refused it
    ``power_locked``). The ready window (:data:`POWER_READY_WINDOW_S`) is kept for a state the check cannot read."""
    from bloonsim.constants import DT
    from bloonsim.fast.powers import native_power
    from bloonsim.match.actions import ActivatePower
    from bloonsim.opponent.instant import DEFENSIVE_CATEGORIES, RHS_FRACTION, power_ready_tick, track_point

    p = c.state.players[c.me]
    sd = c.state.sides[c.me]
    lock = max(0.0, float(getattr(p, "global_power_lock", 0.0) or 0.0))
    lock_off = int(math.ceil(lock / float(DT))) if lock > 0 else 0
    window = int(_round(POWER_READY_WINDOW_S * 60.0))
    out: list[_Draft] = []
    for tr in getattr(p, "powers", ()) or ():
        name = str(tr.power)
        pd = c.gd.powers.get(name)
        if pd is None or int(tr.uses) >= int(tr.max_uses):
            continue
        if pd.category not in DEFENSIVE_CATEGORIES or pd.targeting_side not in ("Self", ""):
            continue  # the Eco Boost family, Bloon and Sabotage powers: not defensive answers
        if not native_power(c.gd, name):
            c.notes.append(f"power {name}: not native")
            continue
        why = power_refused_now(c.state, c.gd, c.me, name)
        if why is not None:
            c.notes.append(f"power {name}: the engine refuses it now ({why})")
            continue
        try:
            ready = max(0, int(power_ready_tick(c.state, c.gd, c.me, name)) - int(c.state.tick))
        except Exception:  # noqa: BLE001 - no tracker: the match decides
            ready = 0
        ready = max(ready, lock_off)
        if ready > window:
            continue
        if pd.placement_mode == "Tower":
            pt = track_point(c.gd, sd.map_name, sd.map_side, name, RHS_FRACTION)
            if pt is None:
                c.notes.append(f"power {name}: no track point")
                continue
            act: Any = ActivatePower(name, x=float(pt[0]), y=float(pt[1]))
        elif pd.placement_mode in ("InstantUse", ""):
            act = ActivatePower(name)
        else:  # TargetTower: none among the defensive powers
            c.notes.append(f"power {name}: placement {pd.placement_mode} not enumerated")
            continue
        price = power_price(c.gd, name, uses=int(tr.uses), max_uses=int(tr.max_uses), round_=c.rnd)
        left = int(tr.max_uses) - int(tr.uses)
        short = name.split("_", 1)[-1]
        out.append(_Draft("power", (act,), 0.0, f"power:{short}", power=name, power_price=price,
                          min_off=(ready,),
                          note=f"{short}: {left}/{int(tr.max_uses)} uses left, priced ${price:,.0f}"
                               + (f", ready in {ready} ticks" if ready else "")))
    return out


# ------------------------------------------------------------------------------------------------------------------
# funding, offsets, the spec
# ------------------------------------------------------------------------------------------------------------------

def _touched(acts: Iterable[Any]) -> set[int]:
    return {int(a.tower_id) for a in acts if getattr(a, "tower_id", None) is not None and int(a.tower_id) >= 0}


def _funding(c: _Ctx, d: _Draft) -> tuple[tuple[int, float], ...] | None:
    """The sells that fund ``d``: () when the cash pays it, the shortest prefix of the sell order (towers the row acts
    on left out) whose values cover the shortfall, None when nothing covers it."""
    need = float(d.cost) - float(c.cash)
    if need <= 1e-9:
        return ()
    touched = _touched(d.acts)
    got, out = 0.0, []
    for tid in c.sell_order:
        if tid in touched or tid not in c.towers:
            continue
        v = float(c.sell_values.get(tid, 0.0))
        if v <= 0.0:
            continue
        out.append((int(tid), v))
        got += v
        if got >= need - 1e-9:
            return tuple(out)
    return None


def _offsets(c: _Ctx, acts: Sequence[Any], mins: Sequence[int]) -> tuple[tuple[int, Any], ...]:
    """The first action at ``enact``, each next one a human gap later (the same gap for the same action type on the
    same tower again, the change gap otherwise), never before its own minimum (a power's ready tick)."""
    out: list[tuple[int, Any]] = []
    prev: Any = None
    off = 0
    for i, a in enumerate(acts):
        if prev is None:
            off = int(c.enact)
        else:
            same = _name(a) == _name(prev) and getattr(a, "tower_id", None) == getattr(prev, "tower_id", None)
            off += int(c.gap_same if same else c.gap_change)
        m = int(mins[i]) if i < len(mins) else 0
        off = max(off, m)
        out.append((off, a))
        prev = a
    return tuple(out)


def _spec(c: _Ctx, d: _Draft, sells: tuple[tuple[int, float], ...]) -> AnswerSpec:
    from bloonsim.match.actions import SellTower

    acts = tuple(SellTower(t) for t, _v in sells) + tuple(d.acts)
    mins = (0,) * len(sells) + (tuple(d.min_off) + (0,) * (len(d.acts) - len(d.min_off)))
    timed = _offsets(c, acts, mins)
    tiers: dict[int, list[int]] = {}
    upgraded: list[tuple[int, int, int]] = []
    for a in d.acts:
        if _name(a) == "PlaceTower":
            tiers[NEW_TOWER] = [0, 0]
        elif _name(a) == "UpgradeTower":
            tid = int(a.tower_id)
            if tid not in tiers:
                tiers[tid] = _tiers(c.towers[tid]) if tid in c.towers else [0, 0]
            tiers[tid][int(a.path)] += 1
            upgraded.append((tid, int(a.path), int(tiers[tid][int(a.path)])))
    tgt: list[tuple[int, str]] = []
    for a in d.acts:
        if _name(a) == "SetTargeting":
            tgt.append((int(a.tower_id), str(a.mode)))
        elif _name(a) == "TowerCommand" and str(a.command) == "flight_path":
            t = c.towers.get(int(a.tower_id))
            from bloonsim.loadout.targeting import n_paths, tower_options

            try:
                cur = tower_options(c.state, c.gd, int(a.tower_id))[1] if t is not None else None
            except Exception:  # noqa: BLE001
                cur = None
            delta = int(a.args[0]) if a.args else 0
            tgt.append((int(a.tower_id), f"path:{(int(cur or 0) + delta) % n_paths()}"))
    sales = float(sum(v for _t, v in sells))
    targets = tuple(sorted(_touched(d.acts) & set(c.towers)))
    new_types = tuple(dict.fromkeys(str(a.tower) for a in d.acts if _name(a) == "PlaceTower"))
    if sells:
        key = "sell:" + "+".join(str(t) for t, _v in sells) + "|" + d.key
        note = f"sell {len(sells)} for ${sales:,.0f} (cash ${c.cash:,.0f}); {d.note}"
        kind, base = "sell_fund", d.kind
    else:
        key, note, kind, base = d.key, d.note, d.kind, ""
    return AnswerSpec(kind=kind, actions=timed, cost=float(d.cost), sells=tuple(sells),
                      net_cash=float(d.cost) - sales, power=d.power, power_price=float(d.power_price),
                      targets=targets, new_types=new_types, upgraded=tuple(upgraded), targeting=tuple(tgt), key=key,
                      note=note, base=base)


def _fund(c: _Ctx, d: _Draft) -> AnswerSpec | None:
    """The row of ``d``: as is when the cash pays it, the sell-funded row otherwise, None when unfundable."""
    s = _funding(c, d)
    if s is None:
        return None
    return _spec(c, d, s)


def _compose(c: _Ctx, a: _Draft, b: _Draft) -> _Draft | None:
    """Two drafts at once (``a``'s actions, then ``b``'s), repriced together (tier by tier); None when illegal (two
    placements, an upgrade past a legal combo) or when the second names a tower the first places."""
    if any(_name(x) == "PlaceTower" for x in a.acts) and any(_name(x) == "PlaceTower" for x in b.acts):
        return None
    acts = tuple(a.acts) + tuple(b.acts)
    cost = price_actions(c.state, c.me, c.gd, acts)
    if cost is None:
        return None
    if a.power and b.power:
        return None
    return _Draft("compound", acts, float(cost), f"cmp:{a.key}&{b.key}", note=f"{a.note}; {b.note}",
                  power=a.power or b.power, power_price=float(a.power_price) + float(b.power_price),
                  min_off=tuple(a.min_off) + (0,) * (len(a.acts) - len(a.min_off)) + tuple(b.min_off))


def _draft_of(spec: AnswerSpec) -> _Draft:
    """A spec's draft (its sells and offsets stripped; a power's offset kept as its minimum)."""
    acts = tuple(a for _o, a in spec.actions if _name(a) != "SellTower")
    mins = tuple(int(o) if _name(a) == "ActivatePower" else 0 for o, a in spec.actions if _name(a) != "SellTower")
    key = spec.key.split("|", 1)[1] if spec.kind == "sell_fund" and "|" in spec.key else spec.key
    kind = spec.base or spec.kind
    note = spec.note.split("; ", 1)[1] if spec.kind == "sell_fund" and "; " in spec.note else spec.note
    return _Draft(kind, acts, float(spec.cost), key, note=note, power=spec.power,
                  power_price=float(spec.power_price), min_off=mins)


# ------------------------------------------------------------------------------------------------------------------
# board signatures and dedupe
# ------------------------------------------------------------------------------------------------------------------

def _plane_path(state: Any, me: int, t: Any) -> int | None:
    try:
        from bloonsim.loadout.targeting import _plane

        st = _plane(state, int(me), t)
        return None if st is None else int(st.path_index)
    except Exception:  # noqa: BLE001
        return None


def _board_rows(state: Any, me: int) -> dict[int, tuple]:
    sd = state.sides[int(me)]
    out = {}
    for tid, t in sorted(sd.towers.items()):
        if getattr(t, "kind", "tower") != "tower":
            continue
        p = _tiers(t)
        out[int(tid)] = (str(t.type_name), p[0], p[1], _round(float(t.x), 1), _round(float(t.y), 1),
                         None if t.targeting is None else str(t.targeting), _plane_path(state, me, t))
    return out


def board_signature(state: Any, me: int) -> tuple:
    """Our board as an order-free value: per standing tower (type, path-1 tier, path-2 tier, x, y (0.1 px), targeting
    mode, the plane's flight path or None), sorted. Two answers whose applied boards have the same signature share
    their forks (PLAN §2.4)."""
    return tuple(sorted(_board_rows(state, me).values(), key=repr))


def _default_mode(gd: Any, typ: str) -> str:
    td = gd.towers.get(typ)
    m = (getattr(td, "raw", None) or {}).get("TargetingMode") if td is not None else None
    return str(m) if m else "First"


def predicted_signature(state: Any, me: int, gd: Any, spec: AnswerSpec) -> tuple:
    """:func:`board_signature` of ``spec`` applied, computed from the actions without the engine (a placed tower at
    its type's default mode; a flight path change on the current path; an upgrade's own mode change not modelled)."""
    from bloonsim.loadout.targeting import n_paths

    rows = {k: list(v) for k, v in _board_rows(state, me).items()}
    for _o, a in spec.actions:
        n = _name(a)
        if n == "PlaceTower":
            rows[NEW_TOWER] = [str(a.tower), 0, 0, _round(float(a.x), 1), _round(float(a.y), 1),
                               _default_mode(gd, str(a.tower)), None]
        elif n == "UpgradeTower" and int(a.tower_id) in rows:
            rows[int(a.tower_id)][1 + int(a.path)] += 1
        elif n == "SellTower":
            rows.pop(int(a.tower_id), None)
        elif n == "SetTargeting" and int(a.tower_id) in rows:
            rows[int(a.tower_id)][5] = str(a.mode)
        elif n == "TowerCommand" and str(a.command) == "flight_path" and int(a.tower_id) in rows:
            r = rows[int(a.tower_id)]
            if r[6] is not None and a.args:
                r[6] = (int(r[6]) + int(a.args[0])) % n_paths()
    return tuple(sorted((tuple(v) for v in rows.values()), key=repr))


def dedupe_key(state: Any, me: int, gd: Any, spec: AnswerSpec) -> tuple:
    """What makes two rows the same answer: the predicted post-apply board, the power used and the abilities fired."""
    abil = tuple(sorted((int(a.tower_id), int(a.slot or 0)) for _o, a in spec.actions if _name(a) == "UseAbility"))
    return (predicted_signature(state, me, gd, spec), spec.power, abil)


def dedupe(state: Any, me: int, gd: Any, specs: Iterable[AnswerSpec]) -> list[AnswerSpec]:
    """``specs`` without the rows whose :func:`dedupe_key` an earlier row has (the earlier one kept)."""
    seen: set[tuple] = set()
    out = []
    for s in specs:
        k = dedupe_key(state, me, gd, s)
        if k in seen:
            continue
        seen.add(k)
        out.append(s)
    return out


def _order(s: AnswerSpec) -> tuple:
    return (0 if s.kind == "hold" else 1, float(s.net_cash), s.key)


# ------------------------------------------------------------------------------------------------------------------
# the enumeration
# ------------------------------------------------------------------------------------------------------------------

def enumerate_answers(state: Any, me: int, gd: Any, *, cash: float | None = None, loadout: Sequence[str],
                      round: int | None = None, enact_ticks: int = ENACT_TICKS, max_specs: int = MAX_SPECS,
                      sell_order: Sequence[int] | None = None, bad_spots: Iterable[Any] = (),
                      notes: list[str] | None = None) -> list[AnswerSpec]:
    """Every priced defensive move of ``me`` on ``state`` (module docstring), at most ``max_specs`` rows: ``hold``
    first, then by ``net_cash`` ascending, then ``key``. ``cash``: the cash the rows may spend (default ours);
    ``round``: the round the powers are priced at (default our field's); ``sell_order``: the tower ids in the order
    they fund a row (default :func:`default_sell_order`; a tower not listed is never sold); ``bad_spots``: (type, x,
    y) placements the game refused this match; ``notes``: receives one line per family that could not be read.

    Generation order (the truncation and dedupe priority): hold, upgrades, chains, powers, abilities, places, place
    chains, targeting, then the compounds (upgrade + targeting on the same tower, power + upgrade, place + upgrade on
    a standing tower, two upgrades) while room is left."""
    c = _ctx(state, me, gd, cash=cash, loadout=loadout, rnd=round, enact_ticks=enact_ticks, sell_order=sell_order,
             bad_spots=bad_spots)
    cap = max(1, int(max_specs))

    def part(name: str, fn: Any) -> Any:
        try:
            return fn()
        except Exception as e:  # noqa: BLE001 - one family failing keeps the others (noted)
            c.notes.append(f"{name}: {type(e).__name__}: {e}")
            return [] if name not in ("upgrades", "places") else ([], [])

    ups, chains = part("upgrades", lambda: _upgrade_drafts(c))
    pows = part("powers", lambda: _power_drafts(c))
    abil = part("abilities", lambda: _ability_drafts(c))
    places, pchains = part("places", lambda: _place_drafts(c))
    tgts = part("targeting", lambda: _targeting_drafts(c))
    rows: list[AnswerSpec] = [HOLD]
    keys: set[tuple] = {dedupe_key(state, c.me, gd, HOLD)}

    def add(d: _Draft | None) -> bool:
        if len(rows) >= cap:
            return False
        if d is None:
            return True
        s = _fund(c, d)
        if s is None:
            return True
        k = dedupe_key(state, c.me, gd, s)
        if k not in keys:
            keys.add(k)
            rows.append(s)
        return True

    for d in list(ups) + list(chains) + list(pows) + list(abil) + list(places) + list(pchains) + list(tgts):
        if not add(d):
            break
    # the compounds, while room is left
    by_tower: dict[int, list[_Draft]] = {}
    for t in tgts:
        by_tower.setdefault(int(t.acts[0].tower_id), []).append(t)
    pairs: list[tuple[_Draft, _Draft]] = []
    for u in ups:
        for t in by_tower.get(int(u.acts[0].tower_id), ()):
            pairs.append((u, t))
    pairs += [(p, u) for p in pows for u in ups]
    pairs += [(p, u) for p in places for u in ups]
    pairs += [(a, b) for i, a in enumerate(ups) for b in ups[i + 1:]]
    for a, b in pairs:
        if len(rows) >= cap:
            break
        add(_compose(c, a, b))
    if notes is not None:
        notes.extend(c.notes)
    return sorted(rows, key=_order)


def compose(state: Any, me: int, gd: Any, first: AnswerSpec, second: AnswerSpec, *, cash: float | None = None,
            loadout: Sequence[str] = (), enact_ticks: int = ENACT_TICKS,
            sell_order: Sequence[int] | None = None) -> AnswerSpec | None:
    """The compound of two rows (``first``'s purchases / changes, then ``second``'s; their sells dropped and the pair
    funded again), priced together; None when the pair is illegal or unfundable."""
    c = _ctx(state, me, gd, cash=cash, loadout=loadout, rnd=None, enact_ticks=enact_ticks, sell_order=sell_order,
             bad_spots=())
    d = _compose(c, _draft_of(first), _draft_of(second))
    return None if d is None else _fund(c, d)


# ------------------------------------------------------------------------------------------------------------------
# applying a row
# ------------------------------------------------------------------------------------------------------------------

class AnswerRefused(RuntimeError):
    """An action of an applied row was refused by the match (``reasons``: (action, reason) pairs)."""

    def __init__(self, key: str, reasons: Sequence[tuple[Any, Any]]) -> None:
        super().__init__(f"{key}: " + "; ".join(f"{_name(a)} {r}" for a, r in reasons))
        self.reasons = tuple(reasons)


def apply_answer(state: Any, me: int, gd: Any, spec: AnswerSpec, *, check: bool = True) -> Any:
    """A clone of ``state`` (``fast.rollout.Rollout``, which clones through ``match.snapshot.clone_state``) with
    ``spec``'s actions stamped for ``state.tick + offset`` through the engine's action path and the match run until
    the last of them is applied (``state.tick + last offset + 1``; the hold row: the clone as is). A tier of
    :data:`NEW_TOWER` is bound to the id the row's placement got. ``check``: raise :class:`AnswerRefused` when the
    match refused an action. Returns the MatchState."""
    from bloonsim.fast.rollout import Rollout

    me = int(me)
    r = Rollout(state, gd, require_native=False)
    if not spec.actions:
        return r.state
    t0 = int(r.tick)
    new_id: int | None = None
    place: tuple[int, str, set[int]] | None = None  # (tick, type, ids before)
    submitted: dict[int, Any] = {}
    for off, a in spec.actions:
        at = t0 + int(off)
        if getattr(a, "tower_id", None) == NEW_TOWER:
            if new_id is None:
                if place is None:
                    raise ValueError(f"{spec.key}: a tier of the new tower without its placement")
                if int(r.tick) <= place[0]:
                    r.step(place[0] + 1 - int(r.tick))
                ids = [int(t.id) for t in r.state.sides[me].towers.values()
                       if getattr(t, "kind", "tower") == "tower" and t.type_name == place[1] and t.id not in place[2]]
                if not ids:
                    if check:
                        raise AnswerRefused(spec.key, [(a, "the placement did not land")])
                    break
                new_id = min(ids)
            a = replace(a, tower_id=new_id)
        at = max(at, int(r.tick))
        if _name(a) == "PlaceTower":
            place = (at, str(a.tower), {int(t) for t in r.state.sides[me].towers})
        sa = r.submit(me, a, at_tick=at)
        submitted[int(sa.seq)] = a
    last = t0 + max(int(o) for o, _a in spec.actions)
    if int(r.tick) <= last:
        r.step(last + 1 - int(r.tick))
    if check:
        bad = [(submitted[seq], why) for seq, ok, why in r.poll_results() if seq in submitted and not ok]
        if bad:
            raise AnswerRefused(spec.key, bad)
    return r.state


# ------------------------------------------------------------------------------------------------------------------
# pro targeting priors (first cut; T3b mines the real table)
# ------------------------------------------------------------------------------------------------------------------

#: (threat class, tower role) -> the mode the pros set (owner Q6): Strong on the MOAB-class answer tower when a blimp
#: is sent, Last on the exit tower for leaking ceramics, First on the camo / lead answer. Threat classes:
#: ``blimp`` (MOAB / BFB / ZOMG / DDT / Blimp), ``ceramic``, ``camo``, ``lead``; roles: see :func:`tower_roles`.
#: Order is precedence. T3b replaces this with the (round, rush family, tower, targeting) table mined from the pro
#: rush rows (``bloonsim/opponent/live_rush_rows.json`` and the dataset).
TARGETING_PRIORS: dict[tuple[str, str], str] = {
    ("blimp", "moab_answer"): "Strong",
    ("ceramic", "exit"): "Last",
    ("camo", "camo_lead"): "First",
    ("lead", "camo_lead"): "First",
}
_BLIMPS = frozenset({"moab", "bfb", "zomg", "ddt", "blimp"})


def threat_classes(threat_family: str) -> frozenset[str]:
    """The prior classes of a rush family string (``RushSpec`` families such as "MOAB", "Ceramic", "Lead", with
    modifiers as "+camo" / "_camo" / " camo"; case-free)."""
    toks = {t for t in str(threat_family).lower().replace("|", "+").replace("_", "+").replace(" ", "+").split("+")
            if t}
    out = set()
    if toks & _BLIMPS:
        out.add("blimp")
    if "ceramic" in toks:
        out.add("ceramic")
    if "camo" in toks:
        out.add("camo")
    if "lead" in toks:
        out.add("lead")
    return frozenset(out)


def tower_roles(state: Any, me: int, gd: Any) -> dict[str, tuple[int, ...]]:
    """Our popping towers by role: ``moab_answer`` (the towers at a tier >= 3 on a path, else the most spent one),
    ``exit`` (the tower whose range reaches furthest along our sent route), ``camo_lead`` (the towers that see camo
    and pop lead, else the ones that see camo)."""
    from bloonsim.economy.sells import ECO_TOWERS
    from bloonsim.loadout.targeting import NO_TARGET_TYPES
    from bloonsim.opponent.instant import tower_pops

    me = int(me)
    sd = state.sides[me]
    pop = [t for _tid, t in sorted(sd.towers.items()) if getattr(t, "kind", "tower") == "tower"
           and t.type_name in gd.towers and t.type_name not in ECO_TOWERS and t.type_name not in NO_TARGET_TYPES]
    roles: dict[str, tuple[int, ...]] = {"moab_answer": (), "exit": (), "camo_lead": ()}
    if not pop:
        return roles
    deep = tuple(int(t.id) for t in pop if max(_tiers(t)) >= 3)
    if not deep:
        best = max(pop, key=lambda t: (float(getattr(t, "total_spent", 0.0) or 0.0), -int(t.id)))
        deep = (int(best.id),)
    roles["moab_answer"] = deep
    try:
        from bloonsim.maps_ai.placement import _place_planner, _tower_range

        types = tuple(sorted({t.type_name for t in pop}))
        sp = _place_planner(gd, sd.map_name, sd.map_side, types, 8.0)
        reach = []
        for t in pop:
            rng = float(_tower_range(gd, t.type_name))
            d2 = (sp.samples[:, 0] - float(t.x)) ** 2 + (sp.samples[:, 1] - float(t.y)) ** 2
            hit = sp.frac[(d2 <= rng * rng) & (sp.route_index == 0)]
            reach.append((float(hit.max()) if len(hit) else -1.0, -int(t.id), int(t.id)))
        top = max(reach)
        if top[0] >= 0.0:
            roles["exit"] = (top[2],)
    except Exception:  # noqa: BLE001 - no route geometry: no exit tower
        pass
    full, camo = [], []
    for t in pop:
        p = _tiers(t)
        props = tower_pops(gd, t.type_name, p[0], p[1])
        if props is None:
            continue
        if props[0] and props[1]:
            full.append(int(t.id))
        if props[0]:
            camo.append(int(t.id))
    roles["camo_lead"] = tuple(full or camo)
    return roles


def preferred_modes(threat_family: str, state: Any, me: int, gd: Any) -> list[tuple[int, str, str]]:
    """(tower id, mode, why) the priors ask for against ``threat_family``, in :data:`TARGETING_PRIORS` precedence."""
    cls = threat_classes(threat_family)
    roles = tower_roles(state, me, gd)
    out: list[tuple[int, str, str]] = []
    for (threat, role), mode in TARGETING_PRIORS.items():
        if threat not in cls:
            continue
        for tid in roles.get(role, ()):
            out.append((int(tid), str(mode), f"{threat}/{role}"))
    return out


def targeting_rows_for(threat_family: str, state: Any, me: int, gd: Any, *, enact_ticks: int = ENACT_TICKS,
                       loadout: Sequence[str] = ()) -> list[AnswerSpec]:
    """The targeting rows of ``state`` (every offered mode and flight path, free) ranked with the prior's rows first
    (:func:`preferred_modes` order), then the rest by key. A prior row's note names the pattern."""
    c = _ctx(state, me, gd, cash=None, loadout=loadout, rnd=None, enact_ticks=enact_ticks, sell_order=None,
             bad_spots=())
    specs = [_spec(c, d, ()) for d in _targeting_drafts(c)]
    prefs = preferred_modes(threat_family, state, me, gd)
    rank = {}
    for i, (tid, mode, why) in enumerate(prefs):
        rank.setdefault((tid, mode), (i, why))
    out = []
    for s in specs:
        hit = rank.get(s.targeting[0]) if s.targeting else None
        if hit is not None:
            s = replace(s, note=f"{s.note} [pro prior {hit[1]}]")
        out.append((0 if hit is not None else 1, hit[0] if hit is not None else 0, s.key, s))
    out.sort(key=lambda x: x[:3])
    return [s for *_k, s in out]


def counts(specs: Iterable[AnswerSpec]) -> dict[str, int]:
    """Rows per kind (``sell_fund`` rows counted under their own kind)."""
    out: dict[str, int] = {}
    for s in specs:
        out[s.kind] = out.get(s.kind, 0) + 1
    return out


__all__ = ["AnswerRefused", "AnswerSpec", "ENACT_TICKS", "HOLD", "KINDS", "MAX_SPECS", "MIN_POWER_PRICE", "NEW_TOWER",
           "POWER_READY_WINDOW_S", "SCHEMA", "TARGETING_PRIORS", "action_from_dict", "action_to_dict", "apply_answer",
           "board_signature", "compose", "counts", "dedupe", "dedupe_key", "default_sell_order", "enumerate_answers",
           "next_tier_payback", "power_price", "power_value", "predicted_signature", "preferred_modes",
           "price_actions", "sell_order", "targeting_rows_for", "threat_classes", "tower_roles"]
