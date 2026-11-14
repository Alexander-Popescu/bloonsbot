"""The candidate generator of the search (docs/SPEC.md §2.3, PLAN §3C): 5-15 macro moves per decision, each a short
timed action list with an explicit choice point; the evaluator and the root choose among them.

Generators (each a pure function of the context and the priors; ``ctx.state`` is never mutated, probes run on
clones; ``hold`` always first):

* economy: ``econ.candidates`` (farm place at the farm-cluster spot = the pro book's BananaFarm spots nearest our
  last farm; the next tier of every farm level ordered by earliest payback; the Bank chain; ``sell_fund``;
  withdraw), each with its ``wait`` twin (bought right after the payout that pays it); the plantation
  sell-and-rebuy at the upgrade; the eco chain of the round's modal send (``income_curve.eco_send``) at the pro
  same-set burst gap (``rush_burst.json gaps.same`` p50); :func:`economy_schedules` (BOSS, top 3); rounds 1-2 the
  pro opening (one PlaceTower per loadout tower at its pro spot, ordered by the pro line).
* defence: the next tier of every standing non-farm tower on both paths (pro tier-path prior per tower and round
  band); a new loadout tower at the pro spot only when no tier candidate exists (or ``lethal``); targeting changes
  (at most 6); abilities (all ready together); each held defensive power alone; the ability sell-rebuy cycle with
  the spot jittered within 6 px by ``rng.Stream("search.cycle.<tick>")``; with ``lethal``: deeper tier chains,
  new-tower chains and compounds (<= 2 sells + <= 2 purchases, sells at 0, purchases at ``enact_ticks``).
* attack: ``opponent.sends.affordable_rushes`` priced for OUR side at {free cash, free + the plantation sales}, each
  plan unboosted and boosted (the exit boost, ``burst.exit_boost_tick``); against his ready Tower Boost the
  unboosted plan is the ``bait`` and no boosted twin is sent; while his boost runs the boosted twin waits for its
  expiry. Kills and pressure sends are the same objects: the evaluator tells them apart.

The board helpers (spots, pricing, ``wait`` twins, tier units, compounds, targeting, abilities, powers, the
position signature) live in :mod:`bloonsim.search.moves` (moved from the v2 ``decision/plan/`` package by W10).

Pruning: affordability (cash + sales + the payouts before the last purchase), duplicate action multisets,
dominance (same purchases and a superset of free actions at no lower cost; off when ``lethal``), then ``cap`` by
kind round-robin in :data:`KINDS` order.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from bloonsim.rng import Stream, fnv1a64, splitmix64
from bloonsim.search import moves as M

KINDS = ("hold", "economy", "defence", "attack")
CAP = 15
MAX_TARGETING = 6
#: the plantations a rush or a defence may sell (never the Bank / BIA / Republic: PLAN §1 "plantations first")
PLANTATION_MAX = 2
#: the pro's eco burst gap (rush_burst.json gaps.same p50, ticks) when the file is absent
ECO_GAP_TICKS = 12
#: the PLAN §1 power timings: Tower Boost 12 s, cooldown 30 s
TOWER_BOOST_S = 12.0
POWER_COOLDOWN_S = 30.0
CYCLE_JITTER_PX = 6.0
_MASK = (1 << 64) - 1


# ------------------------------------------------------------------------------------------------------------------
# data types
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Candidate:
    id: str
    kind: str
    choice: str
    actions: tuple[tuple[int, Any], ...]
    cost: float
    sales: float = 0.0
    plan: Any = None
    boost: str = "none"
    checkpoints: tuple[int, ...] = ()
    prior: float = 0.0
    sold_ids: tuple[int, ...] = ()
    upgraded_ids: tuple[int, ...] = ()
    new_types: tuple[str, ...] = ()
    power: str | None = None
    note: str = ""
    origin: str = ""             # provenance: the generator that made it

    @property
    def net_cost(self) -> float:
        return float(self.cost) - float(self.sales)


@dataclass
class SearchContext:
    obs: Any
    state: Any
    gd: Any
    me: int
    tick: int
    round: int
    map_name: str
    side: str
    loadout: tuple[str, ...]
    his_loadout: tuple[str, ...]
    cash: float
    free: float
    income: float
    seed: int
    budget_forks: int = 150
    wall_s: float = 1.5
    enact_ticks: int = 48
    cache: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    @classmethod
    def from_obs(cls, obs: Any, state: Any, gd: Any, me: int, *, seed: int = 1, free: float | None = None,
                 **kw: Any) -> "SearchContext":
        """The context of our Observation ``obs`` on the fork base ``state``."""
        sd = state.sides[int(me)]
        try:
            his = tuple(state.config.loadouts[1 - int(me)].towers)
        except (AttributeError, IndexError):
            his = ()
        cash = float(obs.me.cash)
        return cls(obs=obs, state=state, gd=gd, me=int(me), tick=int(obs.tick), round=int(obs.round),
                   map_name=str(sd.map_name), side=str(sd.map_side), loadout=tuple(obs.me.loadout_towers or ()),
                   his_loadout=his, cash=cash, free=cash if free is None else float(free),
                   income=float(obs.me.income or 0.0), seed=int(seed), **kw)


def stream(seed: int, name: str) -> Stream:
    """``rng.Stream`` of SPEC §3: ``splitmix64((seed ^ fnv1a64(name)) & MASK)``."""
    return Stream(state=splitmix64((int(seed) ^ fnv1a64(str(name))) & _MASK))


# ------------------------------------------------------------------------------------------------------------------
# priors (the tables of SPEC §1.7, loaded once)
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Priors:
    tier_paths: dict
    farm_spots: dict
    rush_templates: dict
    eco_bursts: dict
    farm_curve: dict
    income_curve: dict
    tower_count: dict
    book: dict
    lines: dict

    @classmethod
    def load(cls, *, dataset: Path | None = None) -> "Priors":
        from bloonsim.economy import curves
        from bloonsim.economy import ledger as econ

        def safe(fn: Callable[[], Any]) -> dict:
            try:
                return fn() or {}
            except Exception:  # noqa: BLE001 - a missing table: no prior from it
                return {}

        def bursts() -> dict:
            from bloonsim.rush.burst import DATA_FILE as p

            return json.loads(p.read_text(encoding="utf-8")).get("gaps") or {}

        def income() -> dict:
            from bloonsim.economy.curves import load_income_curve

            return load_income_curve()

        def towers() -> dict:
            p = Path(curves.__file__).with_name("tower_count_curve.json")
            return json.loads(p.read_text(encoding="utf-8"))

        def book() -> dict:
            from bloonsim.maps_ai.book import BOOK_PRO_PATH, load_book

            return load_book(BOOK_PRO_PATH)

        def templates() -> dict:
            from bloonsim.opponent.types import SEND_MODEL_PATH

            return json.loads(SEND_MODEL_PATH.read_text(encoding="utf-8")).get("templates") or {}

        return cls(tier_paths=safe(lambda: tier_path_table(dataset)), farm_spots={},
                   rush_templates=safe(templates), eco_bursts=safe(bursts), farm_curve=safe(econ.load_farm_curve),
                   income_curve=safe(income), tower_count=safe(towers), book=safe(book), lines={})

    @classmethod
    def empty(cls) -> "Priors":
        return cls({}, {}, {}, {}, {}, {}, {}, {}, {})

    def tier_share(self, tower: str, rnd: int, path: int) -> float:
        """The pros' share of tiers on ``path`` of ``tower`` in ``rnd``'s band (0.5 without data)."""
        from bloonsim.search.opponent_api import band_of

        row = self.tier_paths.get(f"{tower}|{band_of(rnd)}")
        if not row:
            return 0.5
        tot = float(row[0]) + float(row[1])
        return 0.5 if tot <= 0 else float(row[int(path)]) / tot

    def eco_gap_ticks(self) -> int:
        try:
            return max(1, int(round(float(self.eco_bursts["same"]["p50"]))))
        except (KeyError, TypeError, ValueError):
            return ECO_GAP_TICKS

    def farm_spots_for(self, map_name: str, side: str) -> list[tuple[float, float]]:
        key = f"{map_name}|{side}"
        hit = self.farm_spots.get(key)
        if hit is None:
            try:
                from bloonsim.maps_ai.book import side_spots

                hit = [(float(x), float(y)) for x, y in side_spots(self.book, map_name, side).get("BananaFarm", ())]
            except Exception:  # noqa: BLE001 - no book row for the map side
                hit = []
            self.farm_spots[key] = hit
        return hit


_TIER_PATHS: dict[str, dict] = {}


def tier_path_table(dataset: Path | None = None) -> dict:
    """``{"<tower>|<band>": [tiers on path 0, tiers on path 1]}`` summed over the pro placements' end-of-round tiers
    (``pro_tables.json`` ``groups[<g>]["placements"][].stage_tiers_by_round`` for the groups of
    ``maps_ai.probook.GROUP``, the pro book's: ``Arena/Default`` with ``Arena/FreePowerups_BoostsOnly`` pooled;
    ``Arena/PlayWithFire`` and the other rulesets are left out); {} without the table.

    B10 (2026-11-13): the table was read from a top-level ``placements`` key that ``tools/build_dataset.py`` never
    wrote (its placements live per group), so it was always empty and every tier prior was 0.5. A top-level
    ``placements`` list (or ``{"rows": [...]}``) is still read when the file has no ``groups``."""
    from bloonsim.maps_ai.probook import GROUP, split_groups
    from bloonsim.search.opponent_api import band_of

    if dataset is None:
        from bloonsim.trace.dataset import default_dataset_dir

        dataset = default_dataset_dir()
    key = str(dataset)
    if key in _TIER_PATHS:
        return _TIER_PATHS[key]
    out: dict[str, list[float]] = {}
    try:
        d = json.loads((Path(dataset) / "pro_tables.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    if isinstance(d.get("groups"), dict):
        tg = d["groups"]
        rows = [r for g in split_groups(GROUP) for r in ((tg.get(g) or {}).get("placements") or [])]
    else:
        rows = d.get("placements") or []
        if isinstance(rows, dict):
            rows = rows.get("rows") or []
    for row in rows:
        if not isinstance(row, dict):
            continue
        t = str(row.get("tower", ""))
        for r, tiers in (row.get("stage_tiers_by_round") or {}).items():
            try:
                a, b = int(tiers[0]), int(tiers[1])
                k = f"{t}|{band_of(int(r))}"
            except (TypeError, ValueError, IndexError):
                continue
            acc = out.setdefault(k, [0.0, 0.0])
            acc[0] += a
            acc[1] += b
    _TIER_PATHS[key] = out
    return out


# ------------------------------------------------------------------------------------------------------------------
# drafts -> candidates
# ------------------------------------------------------------------------------------------------------------------

def _name(a: Any) -> str:
    return type(a).__name__


def _short(text: str) -> str:
    return f"{fnv1a64(str(text)) & 0xFFFFFFFF:08x}"


def make_id(kind: str, choice: str, variant: str = "") -> str:
    return f"{kind}:{choice}" + (f":{variant}" if variant else "")


def from_draft(c2: M.Draft, kind: str, choice: str, variant: str = "", **kw: Any) -> Candidate:
    """A :class:`~bloonsim.search.moves.Draft` as a search candidate."""
    return Candidate(id=make_id(kind, choice, variant), kind=kind, choice=choice, actions=tuple(c2.actions),
                     cost=float(c2.cost), sales=float(c2.sales), plan=c2.plan,
                     sold_ids=tuple(c2.sold_ids), upgraded_ids=tuple(c2.upgraded_ids), new_types=tuple(c2.new_types),
                     power=c2.power, note=str(c2.note or ""), origin=str(c2.origin or ""), **kw)


def _make(env: Any, kind: str, choice: str, variant: str, actions: Iterable[tuple[int, Any]], *, cost: float,
          origin: str, **kw: Any) -> Candidate:
    note = kw.pop("note", "")
    c2 = M.make(env, choice, "hold", actions, cost=cost, origin=origin, note=note)
    return from_draft(c2, kind, choice, variant, **kw)


# ------------------------------------------------------------------------------------------------------------------
# economy
# ------------------------------------------------------------------------------------------------------------------

def _farm_type(env: Any) -> str | None:
    if "BananaFarm" in env.loadout:
        return "BananaFarm"
    return next((t for t in env.loadout if t in env.eco), None)


def _farms(env: Any) -> tuple[tuple[int, str, int, int], ...]:
    return tuple((int(t.id), str(t.type_name), int(t.upgrade_seq.count(0)), int(t.upgrade_seq.count(1)))
                 for t in sorted(env.towers.values(), key=lambda t: int(t.id)) if t.type_name in env.eco)


def farm_cluster_spots(env: Any, priors: Priors, tower: str, n: int = 3) -> list[tuple[float, float]]:
    """Up to ``n`` placeable spots of ``tower``: the pro book's BananaFarm spots of (map, side) nearest our last farm
    (the book order without one), at least 2 x ``SAME_SPOT_PX`` apart; else the SpotPlanner farm spot."""
    spots = priors.farm_spots_for(env.map_name, env.side) if tower == "BananaFarm" else []
    same = [t for t in env.towers.values() if t.type_name == tower]
    if same and spots:
        last = max(same, key=lambda t: int(t.id))
        spots = sorted(spots, key=lambda p: math.hypot(p[0] - float(last.x), p[1] - float(last.y)))
    gap = 2.0 * M._same_spot_px()
    out: list[tuple[float, float]] = []
    for x, y in spots:
        if len(out) >= n:
            break
        if any(math.hypot(x - a, y - b) < gap for a, b in out):
            continue
        if M.can_place(env, tower, x, y):
            out.append((x, y))
    if not out:
        p = M.farm_spot(env, tower)
        if p is not None and not M.bad_spot(getattr(env, "ctx", None), p[0], p[1]):
            out.append(p)
    return out


def _econ_choice(key: str) -> tuple[str, str]:
    """(choice, variant) of an ``econ`` move key."""
    variant = ""
    if key.startswith("wait:"):
        key, variant = key[5:], "wait"
    if key == "farm:place":
        return "farm.place", variant
    if key.startswith("farm:up:"):
        _f, _u, tid, path = key.split(":")[:4]
        return f"farm.tier:{tid}:{path}", variant
    if key.startswith("farm:bank:"):
        return f"bank.chain:{key.split(':')[2]}", variant
    if key.startswith("withdraw") or "withdraw" in key:
        return "withdraw", (variant or _short(key))
    if key.startswith("sell") or "sell" in key:
        return "farm.sellfund", (variant or _short(key))
    return f"econ:{key}", variant


def _payback(gd: Any, before: tuple | None, after: tuple | None, cost: float) -> float:
    """Rounds for a farm move to pay back its cost from the banana / bank-deposit rate it adds (inf: none)."""
    from bloonsim.economy import ledger as econ

    def rate(lv: tuple | None) -> float:
        if lv is None:
            return 0.0
        t, a, b = lv
        dep, cap, _ic = econ.bank_params(gd, t, a, b) if b >= 3 else (0.0, 0.0, 0.0)
        return dep if cap > 0 else econ.farm_rate(gd, [(t, a, b)])

    d = rate(after) - rate(before)
    return float("inf") if d <= 1e-9 else float(cost) / d


def economy(env: Any, ctx: SearchContext, priors: Priors) -> list[Candidate]:
    from bloonsim.economy import ledger as E
    from bloonsim.economy.sells import sell_values
    from bloonsim.match.actions import PlaceTower

    gd = env.gd
    farms = _farms(env)
    tower = _farm_type(env)
    place = None
    if tower is not None and tower in gd.towers:
        spots = farm_cluster_spots(env, priors, tower, n=1)
        if spots:
            act = PlaceTower(tower, spots[0][0], spots[0][1])
            price = M.price(env, (act,))
            if price is not None:
                place = (tower, price, act)

    def tier_cost(typ: str, path: int, tier: int) -> float | None:
        try:
            return float(gd.towers[typ].upgrade_prices[int(path)][int(tier)]) * float(gd.rules.price_modifier)
        except (KeyError, IndexError):
            return None

    moves = list(E.candidates(farms, cost_of=lambda a: M.price(env, (a,)), place=place,
                              max_farms=int(E.DEFAULTS["farm_cap"]), max_moves=8, bank=True, tier_cost=tier_cost))
    eco_sells = dict(sell_values(env.state, gd, env.me, env.eco))
    sf = E.sell_fund(moves, farms, sell_of=lambda t: eco_sells.get(int(t)), free=env.cash, reserves=0.0,
                     max_sells=2)
    banks = {int(tid): float(getattr(t.bank, "balance", 0.0) or 0.0) for tid, t in env.towers.items()
             if getattr(t, "bank", None) is not None}
    _now, later = E.split_moves(moves, env.cash, 0.0)
    extra = ([sf] if sf is not None else []) + E.withdraw_moves(later, banks, env.cash, 0.0)
    wc = E.withdraw_cash_move(banks)
    if wc is not None:
        extra.append(wc)
    out: list[tuple[float, Candidate]] = []
    p2_of = {int(f[0]): int(f[3]) for f in farms}
    for m in moves + extra:
        k = str(m.key)
        k = k[5:] if k.startswith("wait:") else k
        if k.startswith("farm:up:") and k.split(":")[3] == "1" and p2_of.get(int(k.split(":")[2]), 0) <= 0:
            # 2026-11-07 (arena_20261107T014730Z, owner: "when not going for a bank you have to upgrade ... left
            # side"): a right-side farm tier only on a farm whose bank line has begun (the bank.chain move opens it)
            continue
        acts = [m.action] + list(m.then)
        funded = any(_name(a) in ("SellTower", "WithdrawBank") for a in acts)
        price = M.price(env, acts)
        if price is None:
            continue
        rows = [((0 if not funded or _name(a) in ("SellTower", "WithdrawBank") else env.enact), a) for a in acts]
        c2 = M.make(env, m.key, "economy", rows, cost=price, origin="econ", note=m.label)
        if funded and any(_name(a) == "WithdrawBank" for a in acts):
            got = sum(banks.get(int(a.tower_id), 0.0) for a in acts if _name(a) == "WithdrawBank")
            c2 = replace(c2, sales=float(c2.sales) + got)
        pb = _payback(gd, m.before, m.after, price) if m.kind == "farm" else float("inf")
        prior = 0.0 if not math.isfinite(pb) else 1.0 / (1.0 + pb)
        for cc in (c2, M.wait_twin(env, c2)):
            if cc is None:
                continue
            choice, variant = _econ_choice(str(cc.label))
            out.append((pb, from_draft(cc, "economy", choice, variant, prior=prior)))
    # the earliest payback first (the farm placement ranks by its own payback)
    out.sort(key=lambda x: (x[0], x[1].id))
    cands = [c for _pb, c in out]
    cands += plantation_cycle(env, farms, out)
    cands += eco_chain(env, ctx, priors)
    cands += economy_schedules(ctx, priors)
    return cands


def plantation_cycle(env: Any, farms: Sequence[tuple[int, str, int, int]],
                     moves: Sequence[tuple[float, Candidate]]) -> list[Candidate]:
    """The sell-and-rebuy of the plantation at its upgrade: the earliest-payback single-path tier of a plantation
    (tiers <= 2 on one path) as SellTower + PlaceTower at the same spot + the tiers to the upgraded level, bound on a
    probe of the rebuilt tower (``vulnfinder._probe_cycle``), all at offset 0."""
    from bloonsim.fork.vulnfinder import _probe_cycle
    from bloonsim.match.actions import PlaceTower, SellTower

    for _pb, c in moves:
        if not c.choice.startswith("farm.tier:") or c.id.endswith(":wait"):
            continue
        _f, tid_s, path_s = c.choice.split(":")
        tid, path = int(tid_s), int(path_s)
        row = next((f for f in farms if f[0] == tid), None)
        t = env.towers.get(tid)
        if row is None or t is None:
            continue
        _tid, typ, p1, p2 = row
        cur = (p1, p2)[path]
        if (p2 if path == 0 else p1) != 0 or cur + 1 > PLANTATION_MAX + 1:
            continue
        place = PlaceTower(typ, float(t.x), float(t.y))
        try:
            td = env.gd.towers[typ]
            cost = float(env.gd.rules.price_modifier) * (float(td.base_cost) +
                                                          sum(float(p) for p in td.upgrade_prices[path][:cur + 1]))
            acts = _probe_cycle(env.state, env.me, env.gd, (SellTower(tid), place), typ, path, cur + 1, None,
                                grant=cost + 1.0)
        except Exception:  # noqa: BLE001 - the probe failed: no cycle
            acts = None
        if not acts:
            continue
        return [_make(env, "economy", f"plant.cycle:{tid}", "", [(0, a) for a in acts], cost=cost,
                      origin="plant.cycle", note=f"sell #{tid} {typ} {p1}-{p2}, rebuy at the spot, tier to {cur + 1}")]
    return []


def _eco_variant(env: Any, ctx: SearchContext, priors: Priors) -> Any:
    """The catalogue variant of the round's modal eco send (``income_curve.eco_send``), else the best income per
    dollar (the v2 rule); None when no eco send is unlocked."""
    from bloonsim.analysis.sends import catalogue
    from bloonsim.economy.curves import eco_send

    try:
        cat = catalogue(env.state, env.me, env.gd)
    except Exception as e:  # noqa: BLE001
        env.notes.append(f"eco: {type(e).__name__}: {e}")
        return None
    opts = [v for v in cat if v.unlocked and not v.moab and v.eco > 0 and v.cost > 0]
    if not opts:
        return None
    modal = None
    try:
        modal = eco_send(priors.income_curve, int(ctx.round)) if priors.income_curve else None
    except Exception:  # noqa: BLE001
        modal = None
    hit = [v for v in opts if modal and v.bloonset == modal and not v.camo and not v.regrow]
    return hit[0] if hit else max(opts, key=lambda x: (x.eco_per_dollar, -x.cost, x.key))


#: the eco chain's sends per decision when human_timing.json has no burst table
PRO_BURST_DEFAULT = 5


@lru_cache(maxsize=1)
def pro_burst_size() -> int:
    """The pro send burst size: the p90 run length of consecutive same-set sends (``rush/human_timing.json``
    ``send_bursts.run_length``: p50 1, mean 3.0, p90 5 over 32,358 runs of 285 pro matches); the eco chain's cap of
    sends per decision."""
    from bloonsim.screen.actuator import HUMAN_TIMING_FILE

    try:
        d = json.loads(Path(HUMAN_TIMING_FILE).read_text(encoding="utf-8"))
        return max(1, int(round(float(d["send_bursts"]["run_length"]["p90"]))))
    except (OSError, ValueError, KeyError, TypeError):
        return PRO_BURST_DEFAULT


def eco_chain(env: Any, ctx: SearchContext, priors: Priors) -> list[Candidate]:
    from bloonsim.analysis.sends import queue_free
    from bloonsim.economy import ledger as E
    from bloonsim.match.actions import SendBloons
    from bloonsim.players.scripted import EcoPolicy

    v = _eco_variant(env, ctx, priors)
    if v is None:
        return []
    try:
        free = int(queue_free(env.state, env.me))
    except Exception:  # noqa: BLE001
        free = 0
    # 2026-11-09: at most the pro burst per decision; the threat reserve (root) refuses it under a threat while free
    # cash minus its cost would fall below the cheapest fix
    quota = min(free, int(env.knob("eco_choice.max_sends_per_decision", EcoPolicy().max_sends_per_decision)),
                pro_burst_size())
    n_q = E.eco_chain(env.cash, 0.0, float(v.cost), quota)
    gap = priors.eco_gap_ticks()
    out = []
    for n in sorted({1, n_q}):
        if n <= 0:
            continue
        acts = [(i * gap, SendBloons(v.bloonset, camo=v.camo, regrow=v.regrow)) for i in range(n)]
        out.append(_make(env, "economy", f"eco.chain:{v.bloonset}", f"x{n}", acts, cost=float(v.cost) * n,
                         origin="eco.chain", note=f"{n} x {v.key} +{v.eco * n:.1f} income, gap {gap} ticks"))
    return out


def opening(env: Any, priors: Priors) -> list[Candidate]:
    """Rounds 1-2 on a board without towers: one PlaceTower per loadout tower at its pro spot (the v2 opening set),
    the prior = the pro line's order of the type (the farm first when the line opens with it)."""
    from bloonsim.loadout.loadouts import loadout_key

    if env.round > 2 or env.towers:
        return []
    farm = _farm_type(env)
    main = tuple(t for t in env.loadout if t != env.lottery)
    order = [t for t, *_ in M.pro_line_steps(env.map_name, loadout_key(main))] if main else []
    out = []
    for c2 in M.opening(replace(env, round=1), farm):
        t = str(c2.actions[0][1].tower)
        k = order.index(t) if t in order else len(order) + 1
        if t in env.eco:
            out.append(from_draft(c2, "economy", "farm.place", "open", prior=1.0 / (1 + k)))
        else:
            out.append(from_draft(c2, "defence", f"new:{t}", "open", prior=1.0 / (1 + k)))
    out.sort(key=lambda c: (-c.prior, c.id))
    return out


# ---- BOSS economy schedules ---------------------------------------------------------------------------------------

@dataclass(frozen=True)
class EcoMove:
    """One schedule move. ``before`` / ``after``: the farm level (tid, type, p1, p2) replaced / added; ``d_flow``:
    the added income + bananas + bank deposits per payout; ``resale``: the sell value it adds."""

    key: str
    cost: float
    d_flow: float = 0.0
    d_income: float = 0.0
    resale: float = 0.0
    before: tuple | None = None
    after: tuple | None = None
    withdraw: bool = False
    actions: tuple = ()          # (offset from the step, action)


@dataclass(frozen=True)
class SchedState:
    cash: float
    income: float
    bank: float
    farms: tuple                 # ((tid, type, p1, p2), ...)
    resale: float
    steps: tuple = ()            # ((step, move key), ...)
    acts: tuple = ()             # ((offset, action), ...)
    n_new: int = 0
    spent: float = 0.0
    withdrawn: float = 0.0


@dataclass(frozen=True)
class EcoModel:
    """The closed-form economy of the next ``len(pays)`` payouts. ``level_flow(type, p1, p2)`` -> (bananas per
    payout, bank deposit per payout, bank cap); ``moves(state, step)`` -> the moves (affordable or not);
    ``universe`` = every move the schedules can ever take (the bound's max return); ``p_rem`` the payouts after the
    window the score's flow term counts."""

    pays: tuple[int, ...]
    p_rem: float
    level_flow: Callable[[str, int, int], tuple[float, float, float]]
    moves: Callable[[SchedState, int], list[EcoMove]]
    universe: tuple[EcoMove, ...]
    beam: int = 64


def _flows(model: EcoModel, s: SchedState) -> tuple[float, float, float]:
    ban = dep = cap = 0.0
    for _tid, t, a, b in s.farms:
        x, y, z = model.level_flow(t, a, b)
        ban, dep, cap = ban + x, dep + y, cap + z
    return ban, dep, cap


def _payout(model: EcoModel, s: SchedState) -> SchedState:
    ban, dep, cap = _flows(model, s)
    bank = min(s.bank + dep, max(cap, s.bank)) if dep > 0 else s.bank
    return replace(s, cash=s.cash + s.income + ban, bank=bank)


def sched_score(model: EcoModel, s: SchedState) -> float:
    """``value.economy``'s closed form in per-payout units: cash + bank + resale + (income + bananas + deposits) x
    P_rem."""
    ban, dep, _cap = _flows(model, s)
    return s.cash + s.bank + s.resale + (s.income + ban + dep) * model.p_rem


def nothing_score(model: EcoModel, s: SchedState, step: int) -> float:
    for _ in range(int(step), len(model.pays)):
        s = _payout(model, s)
    return sched_score(model, s)


def upper_bound(model: EcoModel, s: SchedState, step: int) -> float:
    """The closed-form income bound: ``nothing_score + max(0, g_max) x S_max`` with ``g_max`` the best final-score
    return per dollar of any move bought now (``(-cost + resale + d_flow x (n_left + P_rem)) / cost``) and ``S_max``
    the most a schedule can spend from here, cash + the inflows of the window (income, bananas, deposits, the bank)
    grown by the moves' own inflows (``(C + B) / (1 - f_max)``, f_max = d_flow x n_left / cost). Admissible in the
    model: a schedule's final score is ``nothing_score`` plus each move's cost x its return, the caps only lower it."""
    n_left = len(model.pays) - int(step)
    base = nothing_score(model, s, step)
    if n_left <= 0:
        return base
    g = max(((-m.cost + m.resale + m.d_flow * (n_left + model.p_rem)) / m.cost
             for m in model.universe if m.cost > 0), default=0.0)
    if g <= 0:
        return base
    f = max((m.d_flow * n_left / m.cost for m in model.universe if m.cost > 0), default=0.0)
    if f >= 1.0:
        return float("inf")
    ban, dep, _cap = _flows(model, s)
    inflow = (s.income + ban + dep) * n_left + s.bank
    return base + g * (s.cash + inflow) / (1.0 - f)


def _apply(model: EcoModel, s: SchedState, m: EcoMove, step: int) -> SchedState | None:
    cash, bank, got = s.cash, s.bank, 0.0
    if m.withdraw:
        cash, bank, got = cash + bank, 0.0, bank
    if m.cost > cash + 1e-6:
        return None
    farms = list(s.farms)
    if m.before is not None:
        if m.before not in farms:
            return None
        farms.remove(m.before)
    n_new = s.n_new
    if m.after is not None:
        after = m.after
        if after[0] is None:  # a placement: a new farm, not tierable within the schedule (no id yet)
            n_new += 1
            after = (-n_new,) + tuple(after[1:])
        farms.append(after)
    off = 0 if step == 0 else int(model.pays[step - 1]) + 1
    acts = s.acts + tuple((off + int(o), a) for o, a in m.actions)
    return SchedState(cash=cash - m.cost, income=s.income + m.d_income, bank=bank, farms=tuple(sorted(farms, key=repr)),
                      resale=s.resale + m.resale, steps=s.steps + ((int(step), m.key),), acts=acts, n_new=n_new,
                      spent=s.spent + m.cost, withdrawn=s.withdrawn + got)


def _dominated(a: SchedState, b: SchedState) -> bool:
    """``b`` dominates ``a``: the same farm levels and no less cash, bank, income, resale."""
    return (b.cash >= a.cash - 1e-9 and b.bank >= a.bank - 1e-9 and b.income >= a.income - 1e-9
            and b.resale >= a.resale - 1e-9)


def _levels(s: SchedState) -> tuple:
    return tuple(sorted((t, p1, p2, tid >= 0) for tid, t, p1, p2 in s.farms))


def boss(model: EcoModel, start: SchedState, *, keep: int = 1) -> tuple[list[tuple[float, SchedState]],
                                                                         dict[str, int]]:
    """Bounded enumeration over the payouts of ``model``: at every step one move or nothing, then the payout;
    dominance within a farm-level multiset, branch-and-bound on :func:`upper_bound` against the ``keep``-th best
    do-nothing continuation (the exact top ``keep`` survive), a beam of ``model.beam`` states per step (by bound,
    the incumbents always kept). Returns the final states by score, best first, and counters (``expanded``,
    ``pruned``, ``dominated``, ``beam_cut``)."""
    stats = {"expanded": 0, "pruned": 0, "dominated": 0, "beam_cut": 0}
    n = len(model.pays)
    frontier = [start]
    for j in range(n):
        nxt: list[SchedState] = []
        for s in frontier:
            kids = [s] + [k for k in (_apply(model, s, m, j) for m in model.moves(s, j)) if k is not None]
            stats["expanded"] += len(kids)
            nxt.extend(_payout(model, k) for k in kids)
        groups: dict[tuple, list[SchedState]] = {}
        for s in nxt:
            groups.setdefault(_levels(s), []).append(s)
        kept: list[SchedState] = []
        for rows in groups.values():
            rows.sort(key=lambda r: (-r.cash, -r.bank, -r.income, len(r.steps), repr(r.steps)))
            mine: list[SchedState] = []
            for r in rows:
                if any(_dominated(r, o) for o in mine):
                    stats["dominated"] += 1
                    continue
                mine.append(r)
            kept.extend(mine)
        # the bounds by position in ``kept`` (never an identity key inside an ordering)
        lb = [nothing_score(model, s, j + 1) for s in kept]
        ub = [upper_bound(model, s, j + 1) for s in kept]
        by_lb = sorted(range(len(kept)), key=lambda i: (-lb[i], len(kept[i].steps), repr(kept[i].steps)))
        k = max(1, int(keep))
        # prune against the k-th best do-nothing continuation (the k incumbents themselves always stay)
        bar = lb[by_lb[k - 1]] if len(by_lb) >= k else float("-inf")
        inc = set(by_lb[:k])
        before = len(kept)
        keep_i = [i for i in range(len(kept)) if i in inc or ub[i] >= bar - 1e-6]
        stats["pruned"] += before - len(keep_i)
        if len(keep_i) > int(model.beam):
            # the incumbents survive the beam, so the bar stays reachable by kept lineages; the rest by bound
            rest = sorted((i for i in keep_i if i not in inc), key=lambda i: (-ub[i], repr(kept[i].steps)))
            stats["beam_cut"] += len(keep_i) - int(model.beam)
            keep_i = by_lb[:k] + rest[: max(0, int(model.beam) - len(inc))]
        kept = [kept[i] for i in keep_i]
        frontier = kept
    finals = sorted(((sched_score(model, s), s) for s in frontier), key=lambda x: (-x[0], len(x[1].steps),
                                                                                  repr(x[1].steps)))
    return finals, stats


def eco_model(ctx: SearchContext, priors: Priors, *, n_payouts: int = 6, env: Any = None,
              quota: int = 5) -> tuple[EcoModel, SchedState]:
    """The :class:`EcoModel` of the decision: payouts from our income timer, bananas = ``econ.farm_rate`` x 0.98 per
    round spread over the round's payouts, banks by ``econ.bank_params`` (deposit, cap; the interest is left out),
    the farm-cluster spots, the modal eco send, our standing farms (tiers on standing farms only). ``quota``: the eco
    chain's sends at most (``economy.moves.eco_chain_move`` passes the send queue's free room)."""
    from bloonsim.analysis.eco import payout_ticks
    from bloonsim.economy import ledger as E
    from bloonsim.match.actions import PlaceTower, SendBloons, UpgradeTower, WithdrawBank
    from bloonsim.search.value import COLLECT_RATE, remaining

    gd = ctx.gd
    env = env or M.make_env(ctx)
    me, tick = int(ctx.me), int(ctx.tick)
    p = ctx.state.players[me]
    period = float(gd.rules.give_cash_timer)
    per_ticks = int(round(period * 60.0))
    try:
        pays = tuple(int(x) - tick for x in payout_ticks(float(p.income_timer), tick,
                                                         tick + per_ticks * (int(n_payouts) + 1) + 1, period=period))
    except Exception:  # noqa: BLE001
        pays = tuple(per_ticks * (k + 1) for k in range(int(n_payouts)))
    pays = tuple(x for x in pays if x > 0)[: int(n_payouts)]
    try:
        rt = float(E.round_ticks(gd, max(1, int(ctx.round))))
    except Exception:  # noqa: BLE001
        rt = 1800.0
    share = per_ticks / max(1.0, rt)
    p_rem = float(remaining(max(1, int(ctx.round)), gd)[1])
    sell_mod = float(getattr(gd.rules, "sell_price_modifier", 0.8) or 0.8)
    pm = float(gd.rules.price_modifier)
    cache: dict[tuple, tuple[float, float, float]] = {}

    def level_flow(t: str, a: int, b: int) -> tuple[float, float, float]:
        k = (t, a, b)
        hit = cache.get(k)
        if hit is None:
            dep, cap, _ic = E.bank_params(gd, t, a, b) if b >= 3 else (0.0, 0.0, 0.0)
            if cap > 0:
                hit = (0.0, dep * share, cap)
            else:
                hit = (E.farm_rate(gd, [(t, a, b)]) * COLLECT_RATE * share, 0.0, 0.0)
            cache[k] = hit
        return hit

    def tier_cost(t: str, path: int, tier: int) -> float | None:
        try:
            return float(gd.towers[t].upgrade_prices[int(path)][int(tier)]) * pm
        except (KeyError, IndexError):
            return None

    def d_flow(before: tuple | None, after: tuple) -> float:
        x = sum(level_flow(*after[1:])[:2])
        y = sum(level_flow(*before[1:])[:2]) if before is not None else 0.0
        return x - y

    tower = _farm_type(env)
    spots = farm_cluster_spots(env, priors, tower, n=3) if tower in gd.towers else []
    place_cost = float(gd.towers[tower].base_cost) * pm if tower in gd.towers else 0.0
    eco = _eco_variant(env, ctx, priors)
    gap = priors.eco_gap_ticks()
    quota = max(0, int(quota))
    farm_cap = int(E.DEFAULTS["farm_cap"])

    def moves(s: SchedState, step: int) -> list[EcoMove]:
        out: list[EcoMove] = []
        if tower in gd.towers and s.n_new < len(spots) and len(s.farms) < farm_cap:
            x, y = spots[s.n_new]
            after = (None, tower, 0, 0)
            out.append(EcoMove("place", place_cost, d_flow(None, after), 0.0, sell_mod * place_cost, None, after,
                               actions=((0, PlaceTower(tower, x, y)),)))
        for f in s.farms:
            tid, t, a, b = f
            if tid < 0:
                continue
            for path, a2, b2 in E.next_tier(a, b, True):
                c = tier_cost(t, path, (a, b)[path])
                if c is None:
                    continue
                after = (tid, t, a2, b2)
                out.append(EcoMove(f"tier:{tid}:{path}", c, d_flow(f, after), 0.0, sell_mod * c, f, after,
                                   actions=((0, UpgradeTower(tid, path)),)))
            if a <= 2 and b < 2:
                cs = [tier_cost(t, 1, k) for k in range(b, 3)]
                if all(c is not None for c in cs):
                    c = float(sum(cs))  # type: ignore[arg-type]
                    after = (tid, t, a, 3)
                    out.append(EcoMove(f"bank:{tid}", c, d_flow(f, after), 0.0, sell_mod * c, f, after,
                                       actions=tuple((0, UpgradeTower(tid, 1)) for _ in range(b, 3))))
        if s.bank > 0:
            ids = [tid for tid, t, a, b in s.farms if tid >= 0 and level_flow(t, a, b)[2] > 0]
            if ids:
                out.append(EcoMove("withdraw", 0.0, withdraw=True,
                                   actions=tuple((0, WithdrawBank(i)) for i in ids)))
        if eco is not None and float(eco.cost) > 0:
            k = min(quota, int(math.floor(s.cash / float(eco.cost) + 1e-9)))
            for nn in sorted({1, k}):
                if nn <= 0:
                    continue
                out.append(EcoMove(f"eco:{nn}", float(eco.cost) * nn, float(eco.eco) * nn, float(eco.eco) * nn, 0.0,
                                   actions=tuple((i * gap, SendBloons(eco.bloonset, camo=eco.camo,
                                                                     regrow=eco.regrow)) for i in range(nn))))
        return out

    uni: list[EcoMove] = []
    if tower in gd.towers:
        uni.append(EcoMove("place", place_cost, d_flow(None, (None, tower, 0, 0)), 0.0, sell_mod * place_cost))
        for (a, b) in getattr(gd.towers[tower], "legal_combos", ()) or ():
            for path in (0, 1):
                c = tier_cost(tower, path, (a, b)[path])
                nxt = (a + (path == 0), b + (path == 1))
                if c is None or nxt not in gd.towers[tower].legal_combos:
                    continue
                uni.append(EcoMove("u", c, d_flow((0, tower, a, b), (0, tower) + nxt), 0.0, sell_mod * c))
    if eco is not None and float(eco.cost) > 0:
        uni.append(EcoMove("eco", float(eco.cost), float(eco.eco), float(eco.eco), 0.0))
    farms = _farms(env)
    try:
        from bloonsim.economy.sells import sell_values

        resale0 = sum(v for _t, v in sell_values(ctx.state, gd, me, env.eco, proceeds=False))  # balances: bank0
    except Exception:  # noqa: BLE001
        resale0 = 0.0
    bank0 = sum(float(getattr(t.bank, "balance", 0.0) or 0.0) for t in env.towers.values()
                if getattr(t, "bank", None) is not None)
    start = SchedState(cash=float(ctx.free), income=float(ctx.income), bank=bank0, farms=tuple(sorted(farms, key=repr)),
                       resale=float(resale0))
    return EcoModel(pays=pays, p_rem=p_rem, level_flow=level_flow, moves=moves, universe=tuple(uni)), start


def schedule_candidates(finals: Sequence[tuple[float, SchedState]], *, top: int = 3) -> list[tuple[float, SchedState]]:
    """The ``top`` best schedules with a move, distinct by their first move (step, key)."""
    out: list[tuple[float, SchedState]] = []
    seen: set[tuple] = set()
    for sc, s in finals:
        if not s.steps:
            continue
        k = s.steps[0]
        if k in seen:
            continue
        seen.add(k)
        out.append((sc, s))
        if len(out) >= int(top):
            break
    return out


def economy_schedules(ctx: SearchContext, priors: Priors, *, n_payouts: int = 6, top: int = 3) -> list[Candidate]:
    """BOSS-style schedules (module docstring): the ``top`` best by the closed-form economy at payout ``n_payouts``,
    as ``sched:<k>`` candidates whose ``checkpoints`` are the offsets their moves are keyed to."""
    try:
        model, start = eco_model(ctx, priors, n_payouts=n_payouts)
        finals, stats = boss(model, start, keep=3 * int(top))
    except Exception as e:  # noqa: BLE001 - no schedule this decision (logged)
        ctx.notes.append(f"schedules: {type(e).__name__}: {e}")
        return []
    ctx.cache["boss"] = stats
    base = nothing_score(model, start, 0)
    out = []
    for k, (sc, s) in enumerate(schedule_candidates(finals, top=top)):
        acts = tuple(sorted(s.acts, key=lambda x: x[0]))
        offs = sorted({0 if j == 0 else int(model.pays[j - 1]) + 1 for j, _key in s.steps})
        out.append(Candidate(id=make_id("economy", f"sched:{k}"), kind="economy", choice=f"sched:{k}", actions=acts,
                             cost=float(s.spent), sales=float(s.withdrawn),
                             checkpoints=tuple(offs), prior=0.0, origin="boss",
                             upgraded_ids=tuple(dict.fromkeys(int(a.tower_id) for _o, a in acts
                                                               if _name(a) == "UpgradeTower")),
                             note=" > ".join(f"{key}@{j}" for j, key in s.steps) + f" (E {sc:,.0f} vs hold {base:,.0f})"))
    return out


# ------------------------------------------------------------------------------------------------------------------
# defence
# ------------------------------------------------------------------------------------------------------------------

class _Jitter:
    """``random.Random``'s ``uniform`` over an ``rng.Stream`` (``vulnfinder.cycle_candidates`` draws the spot)."""

    def __init__(self, st: Stream) -> None:
        self.st = st

    def uniform(self, a: float, b: float) -> float:
        return float(a) + (float(b) - float(a)) * self.st.random()

    def random(self) -> float:
        return self.st.random()


def _variant_of(label: str) -> str:
    return _short(label)


def defence(env: Any, ctx: SearchContext, priors: Priors, *, lethal: bool, threat: bool = False) -> list[Candidate]:
    """The abilities, the ability sell-rebuy cycle and the held powers first (2026-11-07), then tiers on standing
    towers (the chain to the MOAB-class tier first while a blimp is plausible, :func:`blimp_plausible`), a new tower at
    the pro spot, targeting, the sale-funded compounds (lethal / ``threat`` / a plausible blimp: the farm sales are
    allowed only then). ``threat`` (2026-11-09: the hold's future-death risk > 0.02 or a rush on our field): the
    lethal set without its deadline (multi-tier chains, the new tower beside the tiers, the compounds)."""
    from bloonsim.match.actions import PlaceTower

    deep = bool(lethal or threat)
    blimp = blimp_plausible(ctx)
    out: list[Candidate] = []

    def part(name: str, fn: Callable[[], list[Candidate]]) -> list[Candidate]:
        try:
            return fn()
        except Exception as e:  # noqa: BLE001 - one sub-generator failing keeps the others (logged)
            env.notes.append(f"defence {name}: {type(e).__name__}: {e}")
            return []

    # arena_20261107T000608Z (owner: "didnt use tower boost or powers on the bfbs"): the abilities, the ability
    # sell-rebuy cycle and the held powers first: they fork before the purchases (the 70 ability candidates of that
    # match came after 16-28 others and 55 were cut by the wall), and the root's ties go to them (lives kept first)
    out += part("abilities", lambda: [from_draft(c2, "defence", "ability") for c2 in M.abilities(env)])
    out += part("cycle", lambda: cycle(env, ctx))
    out += part("powers", lambda: [from_draft(c2, "defence", f"power:{c2.power}") for c2 in M.powers(env)
                                   if c2.power])
    try:
        tier_u = M.tier_units(env)
    except Exception as e:  # noqa: BLE001
        env.notes.append(f"defence tiers: {type(e).__name__}: {e}")
        tier_u = []
    tiers: list[Candidate] = []
    for u in tier_u:
        # arena_20261107T000608Z (owner: "didnt put down a single moab bloonchipper upgrade"): while a blimp is
        # plausible, the chain of a standing tower to its MOAB-class tier (moves.SCAN_MOAB_TIER) is offered in every
        # mode and ranked first (it never reached the cap's cut outside the threat set before)
        moab = blimp and int(u.top) >= int(M.SCAN_MOAB_TIER)
        if len(u.actions) != 1 and not deep and not moab:
            continue
        t = env.towers.get(int(u.tid))
        typ = str(t.type_name) if t is not None else ""
        variant = "" if len(u.actions) == 1 else f"x{len(u.actions)}"
        prior = priors.tier_share(typ, ctx.round, u.path) + (1.0 if moab else 0.0)
        tiers.append(_make(env, "defence", f"tier:{u.tid}:{u.path}", variant, [(0, a) for a in u.actions],
                           cost=u.cost, origin="path_chains", prior=prior, note=str(u.label)))
    tiers.sort(key=lambda c: (-c.prior, len(c.actions), c.cost, c.id))
    out += tiers
    new_types = M.new_types(env)
    if deep or not any(len(c.actions) == 1 for c in tiers):
        for typ in new_types:
            spot = M.pro_spot(env, typ) or M.best_spot(env, typ)
            if spot is None:
                continue
            act = PlaceTower(typ, spot[0], spot[1])
            price = M.price(env, (act,))
            if price is not None:
                out.append(_make(env, "defence", f"new:{typ}", "", [(0, act)], cost=price, origin="pro_spot",
                                 note=f"{typ} at ({spot[0]:.0f}, {spot[1]:.0f})"))
    out += part("targeting", lambda: [from_draft(c2, "defence", f"target:{int(c2.actions[0][1].tower_id)}:"
                                                                 f"{c2.actions[0][1].mode}")
                                      for c2 in M.targeting(env, cap=MAX_TARGETING)])
    if deep or blimp:
        new_u = M.new_units(env)
        for u in new_u:
            if len(u.actions) > 1:
                out.append(_make(env, "defence", f"new:{u.placed}", _variant_of(u.label), [(0, a) for a in u.actions],
                                 cost=u.cost, origin="new_tower_chains", note=str(u.label)))
        for c2 in M.compounds(env, tier_u, new_u, orders=(True, False)):
            buys = {(_name(a), getattr(a, "tower_id", None) if _name(a) == "UpgradeTower" else getattr(a, "tower", None))
                    for _o, a in c2.actions if _name(a) in ("PlaceTower", "UpgradeTower")}
            placed = sum(1 for _o, a in c2.actions if _name(a) == "PlaceTower")
            ups = {getattr(a, "tower_id", None) for _o, a in c2.actions if _name(a) == "UpgradeTower"
                   and int(a.tower_id) in env.towers}
            if len(c2.sold_ids) > 2 or placed + len(ups) > 2 or not buys:
                continue
            out.append(from_draft(c2, "defence", "compound", _variant_of(c2.label)))
    try:
        out = defence_plan(env, ctx, out)
    except Exception as e:  # noqa: BLE001 - no plan this decision (logged)
        env.notes.append(f"defence plan: {type(e).__name__}: {e}")
    return out


#: 2026-11-07 (owner: "no overall vision game plan for defence, which it should have"): the pro winners' standing
#: defence per round (``tools/build_defence_curve.py``); a plan candidate's score gains the gap it closes x
#: dollars_to_v x PLAN_GAP_SHARE (with no threat, beside its own future-death reduction)
DEFENCE_CURVE_PATH = Path(__file__).with_name("defence_curve.json")
PLAN_GAP_SHARE = 0.5
_CURVE: dict = {}


def defence_curve() -> dict:
    if not _CURVE:
        try:
            _CURVE.update(json.loads(DEFENCE_CURVE_PATH.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            _CURVE["missing"] = True
    return _CURVE


def _curve_at(table: Mapping[str, Any], rnd: int) -> Any:
    """The entry at ``rnd``: the nearest round at or below it, else the first one."""
    keys = sorted(int(k) for k in table)
    if not keys:
        return None
    below = [k for k in keys if k <= int(rnd)]
    return table[str(below[-1] if below else keys[0])]


def defence_plan(env: Any, ctx: SearchContext, out: list[Candidate]) -> list[Candidate]:
    """Mark the plan candidates (origin ``defence_plan``, prior + 1, ``ctx.cache["plan_bonus"]``): with the farms at
    the pro curve (the economy keeps priority below it) and free cash above the next farm's cost, the next tier on
    the pro path of our main tower (the curve's most common tiers for its type) while our board is under the pro
    p50 non-farm value, else the new tower at the pro spot; their bonus = the gap closed x dollars_to_v x
    :data:`PLAN_GAP_SHARE` (applied by ``evaluate`` with no threat)."""
    from bloonsim.data.upgrades import tiers_of
    from bloonsim.economy.sells import ECO_TOWERS
    from bloonsim.search.root import below_farm_curve
    from bloonsim.search.value import dollars_to_v

    import os

    cur = defence_curve()
    if cur.get("missing") or os.environ.get("BTDB_NO_PLAN"):  # (attribution switch: no plan candidates)
        return out
    below, _why = below_farm_curve(ctx)
    gd = env.gd
    try:
        farm_cost = float(gd.towers["BananaFarm"].base_cost) * float(gd.rules.price_modifier)
    except (KeyError, AttributeError):
        farm_cost = 0.0
    if below or float(ctx.free) < farm_cost:
        return out
    target = float(_curve_at(cur.get("value_p50_by_round") or {}, int(ctx.round)) or 0.0)
    rows = []
    for tid, t in env.towers.items():
        if t.type_name in ECO_TOWERS or getattr(t, "kind", "tower") != "tower":
            continue
        p = tiers_of(tuple(t.upgrade_seq))
        rows.append((float(_tower_value(gd, t.type_name, p[0], p[1])), int(tid), str(t.type_name), p))
    ours = sum(r[0] for r in rows)
    gap = target - ours
    if gap <= 0:
        return out
    marks: dict[str, float] = {}
    if rows:
        _v, tid, typ, p = max(rows)
        want = _curve_at((cur.get("main_tiers") or {}).get(typ) or {}, int(ctx.round))
        if want is not None:
            for path in sorted((0, 1), key=lambda q: -(int(want[q]) - int(p[q]))):
                if int(p[path]) < int(want[path]):
                    c = next((c for c in out if c.choice == f"tier:{tid}:{path}" and len(c.actions) == 1), None)
                    if c is not None:
                        marks[c.id] = min(gap, float(c.cost))
                        break
    if not marks:
        c = next((c for c in out if c.choice.startswith("new:") and c.origin == "pro_spot"), None)
        if c is not None:
            marks[c.id] = min(gap, float(c.cost))
    if not marks:
        return out
    bonus = ctx.cache.setdefault("plan_bonus", {})
    res = []
    for c in out:
        if c.id in marks:
            try:
                bonus[c.id] = float(dollars_to_v(marks[c.id], int(ctx.round), gd)) * PLAN_GAP_SHARE
            except Exception:  # noqa: BLE001 - no value scale: no bonus
                bonus[c.id] = 0.0
            c = replace(c, origin="defence_plan", prior=float(c.prior) + 1.0,
                        note=f"{c.note} [plan: board ${ours:,.0f} vs pro p50 ${target:,.0f}]")
        res.append(c)
    return res


def pro_tier_choices(ctx: SearchContext) -> frozenset[str]:
    """The ``tier:<tid>:<path>`` choices on the pro path of our main tower (the most invested non-eco tower): the
    paths where its tier is below the defence curve's most common tiers for its type at this round."""
    from bloonsim.data.upgrades import tiers_of
    from bloonsim.economy.sells import ECO_TOWERS

    cur = defence_curve()
    try:
        towers = ctx.state.sides[int(ctx.me)].towers
    except (AttributeError, IndexError, KeyError, TypeError):
        return frozenset()
    rows = []
    for tid, t in towers.items():
        if t.type_name in ECO_TOWERS or getattr(t, "kind", "tower") != "tower":
            continue
        p = tiers_of(tuple(t.upgrade_seq))
        rows.append((_tower_value(ctx.gd, t.type_name, p[0], p[1]), int(tid), str(t.type_name), p))
    if not rows or cur.get("missing"):
        return frozenset()
    _v, tid, typ, p = max(rows)
    want = _curve_at((cur.get("main_tiers") or {}).get(typ) or {}, int(ctx.round))
    if want is None:
        return frozenset()
    return frozenset(f"tier:{tid}:{q}" for q in (0, 1) if int(p[q]) < int(want[q]))


def _tower_value(gd: Any, typ: str, p0: int, p1: int) -> float:
    td = gd.towers.get(typ)
    if td is None:
        return 0.0
    v = float(td.base_cost)
    for path, n in ((0, p0), (1, p1)):
        prices = td.upgrade_prices[path] if path < len(td.upgrade_prices) else ()
        v += sum(float(x) for x in prices[: int(n)])
    return v


def blimp_plausible(ctx: SearchContext) -> bool:
    """A MOAB-class rush of his is plausible: the send model's Blimp family at or above ``sends.P_PLAUSIBLE`` in the
    last P1 read (``ctx.cache["p1_info"]``), or a MOAB-class wave of his on our field (``rush_on_field``)."""
    from bloonsim.economy.ledger import MOAB_CLASS
    from bloonsim.opponent.sends import P_PLAUSIBLE

    info = ctx.cache.get("p1_info") or {}
    try:
        p = float((info.get("probs") or {}).get("Blimp", 0.0) or 0.0)
    except (TypeError, ValueError, AttributeError):
        p = 0.0
    field_ = str(ctx.cache.get("rush_on_field") or "").upper()
    return p >= float(P_PLAUSIBLE) or any(str(m).upper() in field_ for m in MOAB_CLASS)


def cycle(env: Any, ctx: SearchContext) -> list[Candidate]:
    """The ability sell-rebuy cycle (``vulnfinder.cycle_candidates``), the spot jittered within 6 px."""
    from bloonsim.fork.vulnfinder import CYCLE_MAX, CYCLE_MIN_SHIFT, cycle_candidates

    try:
        rows = cycle_candidates(env.state, env.me, env.gd, cap=env.cash + M.two_dearest(env),
                                loadout=M.new_types(env), rng=_Jitter(stream(ctx.seed, f"search.cycle.{ctx.tick}")),
                                min_shift=min(float(CYCLE_MIN_SHIFT), CYCLE_JITTER_PX), max_shift=CYCLE_JITTER_PX,
                                max_n=int(CYCLE_MAX))
    except Exception as e:  # noqa: BLE001
        env.notes.append(f"cycle: {type(e).__name__}: {e}")
        return []
    out = []
    for c in rows:
        sale = sum(float(env.sells.get(int(a.tower_id), 0.0)) for a in c.actions if _name(a) == "SellTower")
        tag = str(c.label).split(":", 1)[-1]
        out.append(_make(env, "defence", f"cycle:{tag}", "", [(0, a) for a in c.actions], cost=float(c.cost) + sale,
                         origin="cycle", note=str(c.label)))
    return out


# ------------------------------------------------------------------------------------------------------------------
# attack
# ------------------------------------------------------------------------------------------------------------------

def his_boost_state(obs: Any) -> tuple[str, int]:
    """His Tower Boost: ("ready", 0) | ("active", ticks left) | ("spent", 0) (used and over, or none held)."""
    from bloonsim.analysis._core import TOWER_BOOST

    for pv in tuple(getattr(getattr(obs, "opponent", None), "powers", None) or ()):
        if str(pv.power) != TOWER_BOOST:
            continue
        ready_in = float(pv.ready_in or 0.0)
        active_left = ready_in - (POWER_COOLDOWN_S - TOWER_BOOST_S)
        if active_left > 0:
            return "active", int(math.ceil(active_left * 60.0))
        if int(pv.uses_left) > 0 and ready_in <= 0.0:
            return "ready", 0
        return "spent", 0
    return "spent", 0


def _plantations(env: Any) -> list[tuple[float, int]]:
    """(sell value, id) of our plantations (eco towers with both paths <= 2), the cheapest first."""
    rows = []
    for tid, t in env.towers.items():
        if t.type_name not in env.eco:
            continue
        if int(t.upgrade_seq.count(0)) <= PLANTATION_MAX and int(t.upgrade_seq.count(1)) <= PLANTATION_MAX:
            v = float(env.sells.get(int(tid), 0.0))
            if v > 0:
                rows.append((v, int(tid)))
    return sorted(rows)


def eco_set_plan(plan: Any) -> bool:
    """Every send of ``plan`` is an eco set (``reactions.ECO_GROUP_SETS``, no camo / regrow): an eco-chain send, never
    an attack or pressure candidate."""
    from bloonsim.economy.sells import ECO_GROUP_SETS

    sends = tuple(getattr(plan, "sends", ()) or ())
    return bool(sends) and all(str(so.bloonset) in ECO_GROUP_SETS and not getattr(so, "camo", False)
                               and not getattr(so, "regrow", False) for so in sends)


def attack(env: Any, ctx: SearchContext, belief: Any, priors: Priors) -> list[Candidate]:
    from bloonsim.rush.burst import exit_boost_tick
    from bloonsim.economy.ledger import MOAB_CLASS
    from bloonsim.rush.lattice import boost_power_of_names
    from bloonsim.match.actions import SellTower
    from bloonsim.search import opponent_api
    from bloonsim.fork.forker import plan_actions, plan_at_offset

    obs, gd, me, tick = ctx.obs, ctx.gd, int(ctx.me), int(ctx.tick)
    views = tuple(getattr(getattr(obs, "me", None), "powers", None) or ())
    held = [str(v.power) for v in views if int(v.uses_left) > 0 and float(v.ready_in) <= 0.0]
    boost = boost_power_of_names(held, gd)
    tb, tb_left = his_boost_state(obs)
    plants = _plantations(env)
    free = float(ctx.free)
    levels = [(free, ())]
    if plants:
        levels.append((free + sum(v for v, _ in plants), tuple(plants)))
    out: list[Candidate] = []
    seen: set[str] = set()
    from bloonsim.opponent.sends import PRO_RUSH_ROUNDS, template_rushes

    for level, sellable in levels:
        try:
            plans = opponent_api.affordable_rushes(obs, ctx.state, gd, him=me, cash_hi=level, income=float(ctx.income),
                                                   boost_ready=boost is not None, max_plans=4)
        except Exception as e:  # noqa: BLE001
            env.notes.append(f"attack: {type(e).__name__}: {e}")
            plans = []
        tkeys: set[str] = set()
        if int(ctx.round) in PRO_RUSH_ROUNDS:
            # 2026-11-07 (owner: "you cant win if you dont rush"): at the pros' rush rounds the round's pro templates,
            # sized to this cash level (the plantation sales included), are explicit attack candidates
            try:
                tp = template_rushes(obs, ctx.state, gd, him=me, cash_hi=level, income=float(ctx.income),
                                     boost_ready=boost is not None, round=int(ctx.round))
            except Exception as e:  # noqa: BLE001
                env.notes.append(f"attack templates: {type(e).__name__}: {e}")
                tp = []
            have = {p.key for p in plans}
            tkeys = {p.key for p in tp}
            plans = [p for p in tp if p.key not in have] + list(plans)
        for plan in plans:
            if eco_set_plan(plan):
                continue  # step 1 (2026-11-09): eco-set sends belong to the economy eco-chain candidate only
            sells: list[tuple[float, int]] = []
            if sellable:
                if float(plan.cost) <= free + 1e-6:
                    continue  # the free level lists it
                got = 0.0
                for v, tid in sellable:
                    if free + got >= float(plan.cost) - 1e-6:
                        break
                    sells.append((v, tid))
                    got += v
                if free + got < float(plan.cost) - 1e-6:
                    continue
            off0 = int(ctx.enact_ticks) if sells else 0
            variants: list[tuple[str, Any, int]] = []  # (variant, plan, extra delay)
            boosted = str(plan.boost) != "none" or plan.boost_tick is not None
            if not boosted:
                variants.append(("bait" if tb == "ready" else "none", plan, 0))
                if boost is not None and tb != "ready":
                    anchor = next((i for i, so in enumerate(plan.sends)
                                   if any(m in str(so.bloonset).upper() for m in MOAB_CLASS)), 0)
                    spawn = plan.wave_starts[anchor] if anchor < len(plan.wave_starts) else plan.first_spawn_tick
                    bt = exit_boost_tick(plan.purchase_ticks, anchor, int(spawn))
                    if bt is not None:
                        try:
                            variants.append(("exit", replace(plan, boost="exit", boost_tick=int(bt)),
                                             tb_left if tb == "active" else 0))
                        except (TypeError, ValueError):
                            pass
            elif boost is not None and tb != "ready":
                variants.append(("exit", plan, tb_left if tb == "active" else 0))
            fam = str(getattr(plan, "family", "") or "rush")
            for variant, p, delay in variants:
                p2 = plan_at_offset(p, tick, off0 + delay)
                cid = make_id("attack", f"rush:{fam}", f"{_short(str(p.key))}{'s' if sells else ''}:{variant}")
                if cid in seen:
                    continue
                seen.add(cid)
                rows = [(0, SellTower(tid)) for _v, tid in sells] + plan_actions(p2, ctx.state, me, gd, tick)
                c = _make(env, "attack", f"rush:{fam}", "", rows, cost=float(p.cost),
                          origin="pro_template" if plan.key in tkeys else "affordable_rushes",
                          note=f"{p.key} ${float(p.cost):,.0f} rbe {float(p.rbe):,.0f}" +
                               (f" sells {len(sells)}" if sells else "") + (f" wait {delay}t" if delay else ""))
                out.append(replace(c, id=cid, plan=p2, boost="bait" if variant == "bait" else
                                   ("exit" if variant == "exit" else "none")))
    return out


# ------------------------------------------------------------------------------------------------------------------
# the API
# ------------------------------------------------------------------------------------------------------------------

def hold_candidate() -> Candidate:
    return Candidate(id="hold", kind="hold", choice="hold", actions=(), cost=0.0, origin="hold")


def last_offset(c: Candidate) -> int:
    offs = [int(o) for o, a in c.actions if _name(a) in ("PlaceTower", "UpgradeTower", "SendBloons", "ActivatePower")]
    return max(offs) if offs else 0


def generate(ctx: SearchContext, belief: Any, priors: Priors, *, lethal: bool = False,
             deadline_tick: int | None = None, exclude: Iterable[str] = (), threat: bool = False) -> list[Candidate]:
    """Every generator of the module docstring, pruned (:func:`prune`), hold first. ``lethal``: deeper tiers,
    new-tower chains, compounds (sells of every farm tier) and a new tower regardless of tier candidates;
    ``deadline_tick``: purchases after it are dropped (the leak's arrival minus the enact latency); ``exclude``:
    candidate ids left out before the cap (the lethal regeneration's already-evaluated ones); ``threat``: the
    defence generator only, in its threat mode (:func:`defence`)."""
    env = M.make_env(ctx)
    out: list[Candidate] = [hold_candidate()]
    gens = (lambda: opening(env, priors), lambda: economy(env, ctx, priors),
            lambda: defence(env, ctx, priors, lethal=lethal), lambda: attack(env, ctx, belief, priors))
    if threat:
        gens = (lambda: defence(env, ctx, priors, lethal=lethal, threat=True),)
    for gen in gens:
        try:
            out += gen()
        except Exception as e:  # noqa: BLE001 - one generator failing never empties the decision (logged)
            ctx.notes.append(f"generate: {type(e).__name__}: {e}")
    if deadline_tick is not None:
        lim = int(deadline_tick) - int(ctx.tick)
        out = [c for c in out if c.kind in ("hold", "attack") or last_offset(c) <= lim]
    skip = set(exclude)
    if skip:
        out = [c for c in out if c.kind == "hold" or c.id not in skip]
    ctx.notes.extend(f"candidates: {n}" for n in env.notes)
    return prune(out, ctx, lethal=lethal, env=env)


def prune(cands: list[Candidate], ctx: SearchContext, *, cap: int = CAP, lethal: bool = False,
          env: Any = None) -> list[Candidate]:
    env = env or M.make_env(ctx)
    rows = [c for c in cands if c.kind == "hold" or c.checkpoints or M.affordable(env, c)]
    seen: set[tuple] = set()
    uniq: list[Candidate] = []
    ids: set[str] = set()
    for c in rows:
        k = tuple(sorted(repr(a) for _o, a in c.actions))
        if k in seen or c.id in ids:
            continue
        seen.add(k)
        ids.add(c.id)
        uniq.append(c)
    if not lethal:
        # [m15 t36856] the hold never dominates: before, every pure-free candidate (targeting, abilities, each held
        # power) had the hold's purchases and a superset of its (empty) free actions, so the hold pruned them all and
        # the Boost that held round 26 with 0 lost was never forked
        by_p: dict[tuple, list[Candidate]] = {}
        for c in uniq:
            by_p.setdefault(M.purchases(c), []).append(c)
        uniq = [c for c in uniq if not any(o is not c and o.kind != "hold" and set(M.frees(o)) < set(M.frees(c))
                                           and float(o.cost) <= float(c.cost) + 1e-9 for o in by_p[M.purchases(c)])]
    if len(uniq) <= int(cap):
        return uniq
    # a held defensive power, the abilities and the ability cycle are never capped away (free, decisive answers; at
    # most one candidate per power)
    keep = [c for c in uniq if c.kind == "defence" and (c.choice.startswith(("power:", "cycle:"))
                                                        or c.choice == "ability")]
    order = {c.id: i for i, c in enumerate(uniq)}  # candidate ids are unique here (deduplicated above)
    uniq = [c for c in uniq if c not in keep]
    queues = {k: [c for c in uniq if c.kind == k] for k in KINDS}
    chosen: list[Candidate] = list(keep)
    while len(chosen) < int(cap) and any(queues.values()):
        for k in KINDS:
            if queues[k] and len(chosen) < int(cap):
                chosen.append(queues[k].pop(0))
    return sorted(chosen, key=lambda c: (KINDS.index(c.kind), order[c.id]))


def signature(ctx: SearchContext) -> tuple:
    """The decision's position signature (``moves.signature``: it reads the Observation only)."""
    return M.signature(ctx.obs)


def counts(cands: Iterable[Candidate]) -> dict[str, int]:
    out: dict[str, int] = {}
    for c in cands:
        out[c.kind] = out.get(c.kind, 0) + 1
    return {k: out[k] for k in KINDS if k in out}


__all__ = ["CAP", "Candidate", "EcoModel", "EcoMove", "KINDS", "Priors", "SchedState", "SearchContext", "boss",
           "counts", "economy_schedules", "eco_model", "generate", "hold_candidate", "make_id", "nothing_score",
           "prune", "sched_score", "signature", "stream", "upper_bound"]
