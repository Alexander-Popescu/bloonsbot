"""The options of a decision (``docs/league/DECISION_DESIGN_2026-11-13.md`` §1.2, M1; grown from B1's opening
generator): every purchase the bot could start now, GENERATED from the live position (no table of stored moves is
read; ``opening_lines.json`` and ``tools/build_opening_lines.py`` only check the generator).

**Options** (:func:`generate`), each an :class:`Option` whose ``steps`` are the line's own steps (``line_policy``):

* ``place``: a placement of each tower type of the loadout (the lottery and manual-aim towers aside) at each spot
  class of the lab's spot list for it: an eco tower at its "farm" spot (``maps_ai.placement.farm_spot``), any other
  type at its "pro" spot (``pro_spot``) and its "coverage" spot (``best_spot``); a class whose spot equals an earlier
  class's is left out;
* ``up``: the next tier of each tower standing on our board (farms and banks included) on each path;
* ``target``: a board the bot does not have, bought step by step as the cash comes: a new tower (each type, each spot
  class) taken to tier t of a path, t = 1 up to the top legal tier, and a standing tower taken two or more tiers up a
  path (one tier is ``up``);
* ``power``: Red Hot Spikes at each spot of ``opening.spike_spots`` (route fractions of every natural lane, and the
  sent route's point) while a use is left and the engine takes a power now.

Funding forms (M1): ``now`` when the first step's price is at most the cash; ``save`` when it is above the cash and
the line's price is at most the save limit (``cash + income x the payouts before the horizon + the bananas the
standing farms pay before the horizon``, :func:`save_limit`). A line whose price is above the limit is no option.
(``sale`` funding, eco sends and rushes are options from M4 / M5; R2 / R5 / R6 hold them in M1.)

The cash is the cash after our pending actions (``lab.answers.pending_cash``: the in-flight rows the player stamps
on the fork base, the harness's reaction delay), the cash every fork starts from.

Order and cap (M1's interim order; M2 orders by the evaluation's bound): round robin over the groups power, place now,
up now, place / up saved for, target, each by price descending (then key); at most ``max_rows``. "wait" (no purchase:
the continuation alone) is the lab's extra row.

The pre-M1 opening generator (B1, ``RuleCoreV2.lines_decide`` False) is :func:`opening_candidates` /
:func:`make_opening_policy`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence

from bloonsim.decision_core.opening import OpeningStep, _farm_type, _main_loadout

#: farm spots bound on the root for the continuation's new farms
CONT_FARM_SPOTS = 3
#: the wait line's key
WAIT_KEY = "line:wait"


@dataclass(frozen=True)
class Candidate:
    """One pre-M1 opening candidate (B1): ``key`` (its row key), ``cls`` (``place:<type>`` / ``up:<type>``), ``spot``
    (the spot class of a placement, else ""), the step, its action and cash cost on the state it was generated on."""

    key: str
    cls: str
    spot: str
    step: OpeningStep
    action: Any
    cost: float

    @property
    def label(self) -> str:
        s = self.step
        if s.kind == "place":
            return f"place {s.tower}#{s.nth}@{self.spot}"
        return f"up {s.tower}#{s.nth}.{s.path}->{s.tier}"


@dataclass(frozen=True)
class Option:
    """One option (module docstring): ``key`` (stable across roots of one board: kind, type / tower, spot class,
    path, tier; never an engine id beyond the k-th tower of a type), ``kind``, ``funding`` (now / save), ``label``,
    ``steps`` (``line_policy.step_tuple`` rows), ``first`` (the first step's action on the state it was generated
    on), ``cost`` (the whole line's cash price), ``first_cost``."""

    key: str
    kind: str
    funding: str
    label: str
    steps: tuple
    first: Any
    cost: float
    first_cost: float
    #: M2's bound: the farm income per round the line adds (eco towers), whether its towers are eco towers, and where
    #: the option comes from ("generated"; "stored": a stored line, owner's ruling 2026-11-13: an extra option valued
    #: like the generated ones, no preference)
    rate_added: float = 0.0
    eco: bool = False
    source: str = "generated"
    #: M4: the answer this option is (``lab.answers.AnswerSpec``; source "answers"): enacted whole by the core (a
    #: sale-funded or targeting row is a transaction), None for the generated / stored options
    spec: Any = None
    #: follow-up item 2: an eco send's income per payout added (the catalogue's eco of its bloonsets: the bound counts
    #: it over the payouts left to the horizon and the tail) and the most of his lives its bloons can take (their RBE)
    pay_added: float = 0.0
    his_lives_max: int = 0
    #: follow-up item 4 ([A-SEP]): a send of ours as a line: the offence lab's RUSH row (plain dict, the core enacts
    #: it by ``rules.rush_actions``), its actions (offset from the root, action) stamped into every fork of the line,
    #: and his side's change per branch of the offence lab (``value.send_branches``)
    rush: Any = None
    rush_acts: tuple = ()
    send: Any = None
    #: an economy power's use (``_eco_power_options``): the power's full name (``EconomyPower_*``), its bound read from
    #: ``value.ECO_POWER_INCOME_MAX`` and its row always forked; None for every other option (a defence power too)
    eco_power: str | None = None


def answer_options(specs: Sequence[Any], state: Any, me: int, gd: Any, *, cash: float,
                   max_rows: int | None = None, include_economy: bool = False) -> list[Option]:
    """M4 (design §6 M4): the ANSWER enumeration's rows (``lab.answers.enumerate_answers``: upgrade, chain, place,
    place_chain, deep, targeting, ability, power, sell_fund with farm and defence sales, compound) as options of the
    line forks: key ``line:ans:<spec key>``, the spec's actions as the line's steps (``line_policy.act_step``, in order,
    each tier priced on its own: the incremental price of the spec's purchases), funding "now" when the cash pays its
    net cost, "sell" when its own sales fund it (an unaffordable row with no sale is not an option: the
    enumeration's ``_funding`` makes every row dearer than the cash a sale row). The hold is not an option; the
    economy rows (``economy.moves`` as answers: eco sends, farm moves, withdrawals) only with ``include_economy``
    (M5: sends are options; eco options, ``eco`` True). ``max_rows``: the first so many in the enumeration's
    order (the economy rows not counted)."""
    from bloonsim.decision_core.line_policy import act_step
    from bloonsim.lab.answers import price_actions

    out: list[Option] = []
    n_def = 0
    send_eco: dict[str, float] | None = None
    ppr = 0.0
    for s in specs:
        econ = str(s.kind) == "economy"
        if s.key == "hold" or (econ and not include_economy) or not s.actions:
            continue
        if econ and str(getattr(s, "base", "")) in ("farm.place", "farm.tier"):
            continue  # the generated farm options are these moves (their farm income known to the bound)
        if not econ and max_rows is not None and n_def >= int(max_rows):
            continue
        acts = [a for _o, a in s.actions]
        steps = []
        prev = 0.0
        buys: list[Any] = []
        for a in acts:
            n = type(a).__name__
            price = 0.0
            if n in ("PlaceTower", "UpgradeTower"):
                buys.append(a)
                try:
                    tot = float(price_actions(state, me, gd, tuple(buys)) or 0.0)
                except Exception:  # noqa: BLE001 - an unpriceable prefix: the spec's own cost at the last step
                    tot = prev
                price, prev = max(0.0, tot - prev), max(prev, tot)
            steps.append(act_step(a, price))
        if s.sells:
            funding = "now" if float(s.cost) <= float(cash) + 1e-6 else "sell"
        elif float(s.cost) <= float(cash) + 1e-6:
            funding = "now"
        else:
            continue
        first = acts[0]
        kind = "eco" if econ else ("power" if s.power else "answer")
        rate = 0.0
        if econ:
            # the bound's income term of an eco send: the income per payout its sends add (our send catalogue's eco
            # of each bloonset) per round, in the farm-rate units of ``value.dfw_max``
            if send_eco is None:
                send_eco = {}
                try:
                    from bloonsim.analysis.sends import catalogue
                    from bloonsim.decision_core.value import COLLECT_RATE, payouts_per_round
                    from bloonsim.economy import ledger as L

                    send_eco = {v.bloonset: float(v.eco) for v in catalogue(state, int(me), gd,
                                                                             modifiers=((False, False),))}
                    rnd = int(getattr(state.round, "current", 1) or 1)
                    ppr = payouts_per_round(gd, float(L.round_ticks(gd, max(1, rnd)))) / COLLECT_RATE
                except Exception:  # noqa: BLE001 - no catalogue: the bound has no income term (the row is kept)
                    send_eco, ppr = {}, 0.0
            sends = [str(getattr(a, "bloonset", "")) for a in acts if type(a).__name__ == "SendBloons"]
            pay = sum(send_eco.get(b, 0.0) for b in sends)
            rate = pay * ppr
            take = 0
            for b in sends:
                try:
                    from bloonsim.decision_core.his_sends import _bloon_rbe

                    sd = gd.send(b)
                    take += int(round(float(int(sd.quantity)) * float(_bloon_rbe(gd, sd.bloon))))
                except Exception:  # noqa: BLE001 - an unknown set: no take counted (the bound's his term 0)
                    pass
        else:
            pay, take = 0.0, 0
        out.append(Option(key=f"line:{'eco' if econ else 'ans'}:{s.key}", kind=kind, funding=funding,
                          label=f"{'economy' if econ else 'answer'} {s.key}", steps=tuple(steps), first=first,
                          cost=float(s.cost), first_cost=float(steps[0][2]), rate_added=float(rate), eco=econ,
                          source="economy" if econ else "answers", spec=s, pay_added=float(pay),
                          his_lives_max=int(take)))
        n_def += 0 if econ else 1
    return out


#: item 8: the longest eco send chain an option holds (the eco chain's quota, ``economy.moves.eco_chain_move``)
ECO_SEND_MAX = 5


def eco_send_options(state: Any, me: int, gd: Any, *, cash: float, max_n: int = ECO_SEND_MAX) -> list[Option]:
    """Follow-up item 8: every unlocked send of ours whose eco adds income (``analysis.sends.catalogue``, plain
    sends) as an economy option: a chain of as many as the cash, the send queue's free room (less our sends not
    applied yet) and ``max_n`` allow, its sends one human gap apart (``lab.answers`` change gap), enacted whole (an
    ``AnswerSpec`` of kind economy); key ``line:eco:send:<bloonset>x<n>``. An option no dearer, adding no less income
    per payout and taking no fewer of his lives than another (and better in one) is dominated by its bound and is not
    made."""
    from bloonsim.analysis.sends import catalogue, queue_free
    from bloonsim.decision_core.line_policy import act_step
    from bloonsim.lab.answers import AnswerSpec, _gaps
    from bloonsim.match.actions import SendBloons

    try:
        mine = sum(1 for sa in getattr(state, "pending_actions", ()) or ()
                   if int(sa.player) == int(me) and type(sa.action).__name__ == "SendBloons")
        room = int(queue_free(state, me)) - int(mine)
        cat = [v for v in catalogue(state, int(me), gd, modifiers=((False, False),))
               if v.unlocked and float(v.eco) > 0.0 and float(v.cost) > 0.0]
        rnd = int(getattr(state.round, "current", 1) or 1)
        from bloonsim.decision_core.value import COLLECT_RATE, payouts_per_round
        from bloonsim.economy import ledger as L

        ppr = payouts_per_round(gd, float(L.round_ticks(gd, max(1, rnd)))) / COLLECT_RATE
    except Exception:  # noqa: BLE001 - no catalogue / queue on this state: no eco send options
        return []
    if room <= 0:
        return []
    gap = int(_gaps()[0])
    cands = []
    for v in cat:
        n = min(int(max_n), int(room), int(float(cash) // float(v.cost)))
        if n < 1:
            continue
        cands.append((float(v.cost) * n, float(v.eco) * n, int(v.rbe) * n, v, n))

    def dominated(c: tuple) -> bool:
        return any(d is not c and d[0] <= c[0] + 1e-9 and d[1] >= c[1] - 1e-9 and d[2] >= c[2]
                   and (d[0] < c[0] - 1e-9 or d[1] > c[1] + 1e-9 or d[2] > c[2]) for d in cands)

    out = []
    for cost, pay, take, v, n in cands:
        if dominated((cost, pay, take, v, n)):
            continue
        acts = tuple((i * gap, SendBloons(v.bloonset)) for i in range(n))
        key = f"eco:send:{v.bloonset}x{n}"
        spec = AnswerSpec(kind="economy", actions=acts, cost=cost, net_cash=cost, key=key,
                          note=f"{n} x {v.bloonset} ${cost:,.0f} +{pay:.1f} income", base="eco.send")
        out.append(Option(key=f"line:{key}", kind="eco", funding="now", label=f"economy {key}",
                          steps=tuple(act_step(a, float(v.cost)) for _o, a in acts), first=acts[0][1], cost=cost,
                          first_cost=float(v.cost), rate_added=pay * ppr, eco=True, source="economy", spec=spec,
                          pay_added=pay, his_lives_max=take))
    return out


def _farm_rate(gd: Any, typ: str, p1: int, p2: int) -> float:
    from bloonsim.economy import ledger as econ

    try:
        return float(econ.farm_rate(gd, [(str(typ), int(p1), int(p2))]))
    except Exception:  # noqa: BLE001 - not an eco tower
        return 0.0


def recourse_options(state: Any, me: int, gd: Any, *, reactions: Sequence[Any] = (),
                     have: Sequence[str] = ()) -> list[Option]:
    """Round 10 decision B (no root without recourse): every sale of a tower of ours not already being sold (key
    ``line:sell:<type>#<k>``, the k-th of its type by id) and every reaction of the live reaction's catalogue
    (``reactions``: ``opponent.instant.Reaction``, key ``line:react:<key>``; its actions as the line's steps, funded by
    its own sales when it has some), as options; none whose key is in ``have``. Only an action already in flight is
    left out (its sale, or the same tier of the same tower: in every fork already)."""
    from bloonsim.decision_core.line_policy import act_step
    from bloonsim.economy.sells import ECO_TOWERS
    from bloonsim.match.actions import SellTower

    p_ups, _p_places, p_sells = _pending(state, me)
    seen = set(have)
    out: list[Option] = []
    per: dict[str, int] = {}
    for t in _towers(state, int(me)):
        typ = str(t.type_name)
        per[typ] = per.get(typ, 0) + 1
        if int(t.id) in p_sells or typ not in gd.towers:
            continue
        key = f"line:sell:{typ}#{per[typ]}"
        if key in seen:
            continue
        seen.add(key)
        act = SellTower(int(t.id))
        out.append(Option(key=key, kind="answer", funding="now", label=f"sell {typ}#{per[typ]}",
                          steps=(act_step(act, 0.0),), first=act, cost=0.0, first_cost=0.0,
                          eco=False, source="recourse"))
    for rx in reactions or ():
        acts = tuple(getattr(rx, "actions", ()) or ())
        if not acts:
            continue
        dup = False
        for a in acts:
            n = type(a).__name__
            if (n == "SellTower" and int(a.tower_id) in p_sells) or (
                    n == "UpgradeTower" and (int(a.tower_id), int(a.path)) in p_ups):
                dup = True
        key = f"line:react:{getattr(rx, 'key', '')}"
        if dup or key in seen:
            continue
        seen.add(key)
        from bloonsim.lab.answers import price_actions

        steps, buys, prev = [], [], 0.0
        for a in acts:  # each purchase priced on its own (the incremental price), as answer_options does
            price = 0.0
            if type(a).__name__ in ("PlaceTower", "UpgradeTower"):
                buys.append(a)
                try:
                    tot = float(price_actions(state, me, gd, tuple(buys)) or 0.0)
                except Exception:  # noqa: BLE001 - an unpriceable prefix: no price on this step
                    tot = prev
                price, prev = max(0.0, tot - prev), max(prev, tot)
            steps.append(act_step(a, price))
        sells = tuple(getattr(rx, "sell_values", ()) or ())
        out.append(Option(key=key, kind="answer", funding="sell" if sells else "now",
                          label=f"react {getattr(rx, 'key', '')}", steps=tuple(steps),
                          first=acts[0], cost=float(prev), first_cost=float(prev), eco=False, source="recourse"))
    return out


def _pending(state: Any, me: int) -> tuple[set, set, set]:
    """(the (tower id, path) pairs our pending actions upgrade, the (type, x, y) they place, the ids they sell): the
    purchases in flight are already in every fork of the root (M2: the root is the state plus the pending actions),
    so an option repeating one is no option."""
    ups, places, sells = set(), set(), set()
    for sa in getattr(state, "pending_actions", ()) or ():
        if int(getattr(sa, "player", -1)) != int(me):
            continue
        a = sa.action
        n = type(a).__name__
        if n == "UpgradeTower":
            ups.add((int(a.tower_id), int(a.path)))
        elif n == "PlaceTower":
            places.add((str(a.tower), round(float(a.x)), round(float(a.y))))
        elif n == "SellTower":
            sells.add(int(a.tower_id))
    return ups, places, sells


def _types(gd: Any, loadout: Sequence[str]) -> list[str]:
    from bloonsim.loadout.loadouts import MANUAL_AIM_TOWERS

    return [t for t in dict.fromkeys(_main_loadout(loadout)) if t in gd.towers and t not in MANUAL_AIM_TOWERS]


def place_spot(state: Any, me: int, gd: Any, loadout: Sequence[str], typ: str, cls: str,
               bad_spots: Sequence[Any] = ()) -> tuple[float, float] | None:
    """The spot of spot class ``cls`` ("farm" / "pro" / "coverage") for ``typ`` on ``state`` (the lab's spot list:
    ``lab.answers._spot``'s functions), None when it gives none or the engine refuses it."""
    from bloonsim.lab.answers import _spot_env
    from bloonsim.maps_ai.placement import best_spot, can_place, farm_spot, pro_spot

    env = _spot_env(state, me, gd, loadout, bad_spots)
    try:
        p = (farm_spot(env, typ) if cls == "farm" else pro_spot(env, typ) if cls == "pro" else best_spot(env, typ))
    except Exception:  # noqa: BLE001 - no spot this state
        p = None
    if p is None or not can_place(env, typ, float(p[0]), float(p[1])):
        return None
    return float(p[0]), float(p[1])


#: M7 (READINESS C4): spots computed from the map's route for every tower type: this many of the SpotPlanner's
#: coverage spots, each chosen with the earlier ones taken (``route_spots``)
ROUTE_SPOTS = 3
#: round 3 item 6: spots per type with the route's start, and with its end, weighted most (after the coverage ones).
#: 1 covers 119 of the 136 playable ZOMG seats' first spots within 20 px against 118 with 0, for 2 more options per
#: type at every root: off (0) by default
ROUTE_WEIGHTED = 0


def route_spots(env: Any, typ: str, n: int = ROUTE_SPOTS) -> list[tuple[float, float]]:
    """M7: ``n`` spots of ``typ`` from the map's route (``maps_ai.placement``'s SpotPlanner, the "coverage" choice of
    the most route within reach, the board's towers taken), each next one with the earlier ones' footprints taken
    too; an eco type's reach counts as 40 px. Spots the engine refuses are left out."""
    from bloonsim.maps_ai.placement import _occupied, _place_planner, _tower_range, can_place, footprint_for

    try:
        types = tuple(sorted({typ} | {str(t.type_name) for t in env.towers.values()}))
        sp = _place_planner(env.gd, env.map_name, env.side, types, 8.0)
        occ = list(_occupied(env, sp))
        rng = max(float(_tower_range(env.gd, typ)), 40.0)
        fp = sp.geom.footprints.get(typ) or footprint_for(env.gd, typ)
    except Exception:  # noqa: BLE001 - no planner for this map side: no route spots
        return []
    out: list[tuple[float, float]] = []
    # round 3 item 6: the most route in reach (``n`` spots), then the route's start and its end weighted most
    # (``ROUTE_WEIGHTED`` spots each: the planner's "early" / "late" weightings)
    plan = ["coverage"] * max(0, int(n)) + [w for w in ("early", "late") for _ in range(int(ROUTE_WEIGHTED))
                                            if int(n) > 0]
    for pol in plan:
        try:
            p = sp.choose(typ, pol, rng, occ)
        except Exception:  # noqa: BLE001
            p = None
        if p is None:
            continue
        q = (float(p[0]), float(p[1]))
        occ.append((fp, q))
        if can_place(env, typ, q[0], q[1]):
            out.append(q)
    return out


def extra_spots(state: Any, me: int, gd: Any, loadout: Sequence[str], typ: str, bad_spots: Sequence[Any] = (), *,
                route_n: int = ROUTE_SPOTS, stored: bool = True) -> list[tuple[str, tuple[float, float], str]]:
    """M7 (READINESS C4 / C5): ``(spot class, spot, source)`` of ``typ`` beyond the classes of :func:`place_spot`: with
    ``stored``, every pro spot (``maps_ai.placement.pro_spots``: the pro line's recorded steps, source
    ``stored:plans/pro``, then the pro spot book, ``stored:book_pro``), and ``route_n`` spots from the map's route
    (:func:`route_spots`, source ``generated``). The caller drops a spot equal to an earlier class's."""
    from bloonsim.lab.answers import _spot_env
    from bloonsim.maps_ai.placement import can_place, pro_spots

    env = _spot_env(state, me, gd, loadout, bad_spots)
    out: list[tuple[str, tuple[float, float], str]] = []
    if stored:
        try:
            from bloonsim.maps_ai.book import BOOK_PRO_PATH, load_book, side_spots

            book = list(side_spots(load_book(BOOK_PRO_PATH), env.map_name, env.side).get(typ, ()))
        except Exception:  # noqa: BLE001 - no pro book
            book = []
        try:
            ps = pro_spots(env, typ)
        except Exception:  # noqa: BLE001
            ps = []
        for i, p in enumerate(ps):
            if not can_place(env, typ, float(p[0]), float(p[1])):
                continue
            src = ("stored:book_pro" if any(abs(float(p[0]) - b[0]) < 0.5 and abs(float(p[1]) - b[1]) < 0.5
                                            for b in book) else "stored:plans/pro")
            out.append((f"stored{i}", (float(p[0]), float(p[1])), src))
    for i, p in enumerate(route_spots(env, typ, route_n)):
        out.append((f"route{i}", p, "generated"))
    from bloonsim.economy.sells import ECO_TOWERS

    if typ in ECO_TOWERS:
        for i, p in enumerate(farm_rank_spots(env, typ, FARM_RANK_N)):
            out.append((f"farmrank{i}", p, "generated"))
        for i, p in enumerate(farm_rank_spots(env, typ, FARM_EDGE_N, edge_px=FARM_EDGE_PX)):
            out.append((f"farmedge{i}", p, "generated"))
    return out


#: round 4 item 9: farm spots by clearance rank (route-independent): this many per eco type, each the free cell of
#: the most track clearance at least ``FARM_RANK_SPREAD_PX`` from the others (the "farm" class's ties go to grid order)
FARM_RANK_N = 3
FARM_RANK_SPREAD_PX = 80.0
FARM_RANK_MIN_CLEAR_PX = 24.0
#: and this many in the band ``FARM_EDGE_PX`` wide along the map's border, by the same rank (the pros' farms on the
#: C5 seats the clearance rank misses sit at the border, 29-52 px from the track: temple, bottomless_pit, the_rift,
#: ink_blot)
FARM_EDGE_N = 3
FARM_EDGE_PX = 32.0


def farm_rank_spots(env: Any, typ: str, n: int = FARM_RANK_N, edge_px: float | None = None
                    ) -> list[tuple[float, float]]:
    """Round 4 item 9: ``n`` spots of an eco tower ranked by their clearance from the track (the planner's distance to
    the route samples, uncapped), the free and legal ones at least :data:`FARM_RANK_MIN_CLEAR_PX` from it, each next
    one at least :data:`FARM_RANK_SPREAD_PX` from the earlier ones. ``edge_px``: only the cells within it of the
    candidate grid's outer border."""
    import math

    import numpy as np

    from bloonsim.maps_ai.placement import _occupied, _place_planner, can_place, footprint_for

    if n <= 0:
        return []
    try:
        types = tuple(sorted({typ} | {str(t.type_name) for t in env.towers.values()}))
        sp = _place_planner(env.gd, env.map_name, env.side, types, 8.0)
        occ = list(_occupied(env, sp))
        fp = sp.geom.footprints.get(typ) or footprint_for(env.gd, typ)
        md = sp.min_dist()
        valid = sp.valid(typ)
    except Exception:  # noqa: BLE001 - no planner for this map side
        return []
    out: list[tuple[float, float]] = []
    edge = None
    if edge_px is not None:
        lo, hi = sp.cand.min(axis=0), sp.cand.max(axis=0)
        e = float(edge_px)
        edge = ((sp.cand[:, 0] <= lo[0] + e) | (sp.cand[:, 0] >= hi[0] - e)
                | (sp.cand[:, 1] <= lo[1] + e) | (sp.cand[:, 1] >= hi[1] - e))
    for i in np.argsort(-md, kind="stable"):
        if len(out) >= int(n):
            break
        if not valid[i] or float(md[i]) < FARM_RANK_MIN_CLEAR_PX or (edge is not None and not edge[i]):
            continue
        p = (float(sp.cand[i, 0]), float(sp.cand[i, 1]))
        if any(math.hypot(p[0] - q[0], p[1] - q[1]) < FARM_RANK_SPREAD_PX for q in out):
            continue
        if not sp.is_free(typ, p, occ) or not can_place(env, typ, p[0], p[1]):
            continue
        out.append(p)
        occ.append((fp, p))
    return out


def _towers(state: Any, me: int) -> list[Any]:
    sd = state.sides[int(me)]
    return [t for _i, t in sorted(sd.towers.items()) if getattr(t, "kind", "tower") == "tower"]


def cash_after_pending(state: Any, me: int, gd: Any) -> float:
    """Our cash after the actions stamped on ``state`` and not applied yet (``lab.answers.pending_cash``: spend out,
    sale proceeds in)."""
    from bloonsim.economy.sells import sell_values
    from bloonsim.lab.answers import pending_cash

    me = int(me)
    try:
        sv = {int(t): float(v) for t, v in sell_values(state, gd, me, {t.type_name for t in _towers(state, me)})}
    except Exception:  # noqa: BLE001 - no sell prices: no proceeds counted
        sv = {}
    spend, proceeds, _sold = pending_cash(state, me, gd, sv)
    return float(state.players[me].cash) - float(spend) + float(proceeds)


def save_limit(state: Any, me: int, gd: Any, cash: float, horizon_ticks: float,
               round_ticks: float | None = None) -> float:
    """The most a ``save`` line may cost: ``cash`` + income x the multiplier x the payouts in the next
    ``horizon_ticks`` (the engine's payout schedule from the player's ``income_timer``: ``analysis.eco.payout_ticks``)
    + the standing farms' bananas in the rounds to the horizon (farm rate x :data:`value.COLLECT_RATE`; the rounds at
    ``round_ticks``, the round clock the line forks measured, else ``economy.ledger.round_ticks``' length)."""
    from bloonsim.analysis.eco import payout_ticks as schedule
    from bloonsim.decision_core.value import COLLECT_RATE
    from bloonsim.economy import ledger as econ
    from bloonsim.economy.sells import ECO_TOWERS

    me = int(me)
    pl = state.players[me]
    h = max(0, int(horizon_ticks))
    t0 = int(state.tick)
    try:
        n = len(schedule(float(pl.income_timer), t0, t0 + h, period=float(gd.rules.give_cash_timer)))
    except Exception:  # noqa: BLE001 - no timer on a stand-in state: whole periods
        from bloonsim.decision_core.value import payout_ticks

        n = int(h // max(1.0, payout_ticks(gd)))
    inc = float(pl.income) * float(getattr(pl, "income_multiplier", 1.0))
    farms = [(str(t.type_name), int(t.upgrade_seq.count(0)), int(t.upgrade_seq.count(1))) for t in _towers(state, me)
             if t.type_name in ECO_TOWERS]
    try:
        rate = float(econ.farm_rate(gd, farms)) if farms else 0.0
        rl = float(round_ticks) if round_ticks else float(econ.round_ticks(gd, max(1, int(state.round.current or 1))))
        rounds = h / max(1.0, rl)
    except Exception:  # noqa: BLE001 - no farm data: no bananas counted
        rate, rounds = 0.0, 0.0
    return float(cash) + inc * n + rate * COLLECT_RATE * rounds


def _step(kind: str, **kw: Any) -> tuple:
    from bloonsim.decision_core.line_policy import step_tuple

    return step_tuple(kind, **kw)


def _stored_options(state: Any, me: int, gd: Any, loadout: Sequence[str], cash: float, limit: float,
                    bad_spots: Sequence[Any]) -> list[Option]:
    """Stored moves as extra options (the owner's ruling, 2026-11-13: forked and valued like the generated ones, no
    preference): the pro line of this map and loadout (``loadout/plans/pro``, ``opening.opening_steps``: the steps
    not done yet on this state, at their recorded spots), its next bindable steps (up to the first upgrade of a
    tower it has not placed yet) as one line, when its price is within the save limit. The spikes of that list are
    left out (they are power options already)."""
    from bloonsim.decision_core.opening import opening_steps
    from bloonsim.economy.sells import ECO_TOWERS

    try:
        sd = state.sides[int(me)]
        rows = opening_steps(str(sd.map_name), str(sd.map_side), tuple(loadout), state=state, me=int(me), gd=gd,
                             bad_spots=tuple(bad_spots or ()), rounds=10 ** 3)
    except Exception:  # noqa: BLE001 - no stored line on this state
        return []
    steps, labels, total = [], [], 0.0
    first, first_cost, eco, rate = None, 0.0, True, 0.0
    ok_types = set(_types(gd, loadout))  # M7: never a manual-aim tower or the lottery slot (the generator's rule)
    for act, cost, s in rows:
        if s.kind == "power":
            continue
        if s.tower not in ok_types:
            break  # the pro line goes on with a tower the bot does not play: the line stops before it
        if s.kind == "place":
            xy = (float(act.x), float(act.y))
            st = _step("place", tower=s.tower, nth=int(s.nth), xy=xy, price=float(cost))
        else:
            st = _step("upgrade", tower=s.tower, nth=int(s.nth), path=int(s.path), tier=int(s.tier),
                       price=float(cost))
        if total + float(cost) > float(limit) + 1e-6:
            break
        if first is None:
            first, first_cost = act, float(cost)
        steps.append(st)
        labels.append(s.label)
        total += float(cost)
        eco = eco and s.tower in ECO_TOWERS
        if s.kind == "place" and s.tower in ECO_TOWERS:
            rate += _farm_rate(gd, s.tower, 0, 0)
        if len(steps) >= 3:
            break
    if first is None:
        return []
    return [Option(key=f"line:stored:pro:{labels[0]}", kind="stored", funding="now" if first_cost <= cash + 1e-6
                   else "save", label="pro line: " + ", ".join(labels), steps=tuple(steps), first=first,
                   cost=float(total), first_cost=first_cost, rate_added=rate if eco else 0.0, eco=eco,
                   source="stored:plans/pro")]


#: M7: the pros' opening lines of a map read as options (``opening_lines.json``, winners first): at most this many
OPENING_LINES_MAX = 3


def _opening_line_options(state: Any, me: int, gd: Any, loadout: Sequence[str], cash: float, limit: float,
                          bad_spots: Sequence[Any]) -> list[Option]:
    """M7 (READINESS C4): the pros' openings of this map (``decision_core/opening_lines.json``: steps ``[kind, tower,
    nth, path, tier]`` without spots, winners' lines first) as options: per line (at most :data:`OPENING_LINES_MAX`,
    only towers of our loadout), its steps not done on this state, a placement at the type's pro spot (else its
    coverage spot), up to three steps within the save limit; source ``stored:opening_lines``."""
    import json
    from pathlib import Path

    from bloonsim.economy.sells import ECO_TOWERS

    try:
        doc = json.loads((Path(__file__).with_name("opening_lines.json")).read_text(encoding="utf-8"))
        sd = state.sides[int(me)]
        lines = (doc.get("maps") or {}).get(str(sd.map_name)) or []
    except (OSError, ValueError, AttributeError):
        return []
    own = set(_types(gd, loadout))  # never a manual-aim tower or the lottery slot (the generator's rule)
    towers = _towers(state, me)
    out: list[Option] = []
    seen: set = set()
    for li, ln in enumerate(lines):
        if len(out) >= OPENING_LINES_MAX:
            break
        steps_raw = [tuple(s) for s in ln.get("steps") or ()]
        if not steps_raw or any(str(s[1]) not in own for s in steps_raw):
            continue
        steps, labels, total = [], [], 0.0
        first, first_cost, eco, rate = None, 0.0, True, 0.0
        placed: dict[str, int] = {}
        new_acts: dict[str, list] = {}
        for kind, typ, nth, path, tier in steps_raw:
            typ, nth, path, tier = str(typ), int(nth), int(path), int(tier)
            have = [t for t in towers if t.type_name == typ]
            if kind == "place":
                if len(have) + placed.get(typ, 0) >= nth:
                    continue  # done on this state
                p = (place_spot(state, me, gd, loadout, typ, "pro", bad_spots)
                     or place_spot(state, me, gd, loadout, typ, "coverage", bad_spots)
                     or place_spot(state, me, gd, loadout, typ, "farm", bad_spots))
                if p is None:
                    break
                from bloonsim.lab.answers import price_actions
                from bloonsim.match.actions import PlaceTower

                act = PlaceTower(typ, float(p[0]), float(p[1]))
                c = price_actions(state, me, gd, (act,))
                if c is None:
                    break
                st = _step("place", tower=typ, nth=nth, xy=(float(p[0]), float(p[1])), price=float(c))
                placed[typ] = placed.get(typ, 0) + 1
                new_acts[typ] = [act]
                if typ in ECO_TOWERS:
                    rate += _farm_rate(gd, typ, 0, 0)
                lab = f"place {typ}#{nth}"
            else:
                from bloonsim.lab.answers import NEW_TOWER, price_actions
                from bloonsim.match.actions import UpgradeTower

                if len(have) >= nth and int(have[nth - 1].upgrade_seq.count(path)) >= tier:
                    continue  # done on this state
                act = None
                if len(have) >= nth:
                    act = UpgradeTower(int(have[nth - 1].id), path)
                    c = price_actions(state, me, gd, (act,))
                elif typ in new_acts:
                    # a tier of the tower this line places: its price after the placement (``NEW_TOWER``)
                    base = price_actions(state, me, gd, tuple(new_acts[typ]))
                    new_acts[typ].append(UpgradeTower(NEW_TOWER, path))
                    tot = price_actions(state, me, gd, tuple(new_acts[typ]))
                    c = None if base is None or tot is None else float(tot) - float(base)
                else:
                    c = None
                if c is None:
                    break
                st = _step("upgrade", tower=typ, nth=nth, path=path, tier=tier, price=float(c))
                lab = f"up {typ}#{nth}.{path}->{tier}"
            if total + float(c) > float(limit) + 1e-6:
                break
            if first is None:
                if act is None:
                    break  # the line's first step must be bindable now
                first, first_cost = act, float(c)
            steps.append(st)
            labels.append(lab)
            total += float(c)
            eco = eco and typ in ECO_TOWERS
            if len(steps) >= 3:
                break
        if first is None:
            continue
        sig = tuple(labels)
        if sig in seen:
            continue
        seen.add(sig)
        out.append(Option(key=f"line:stored:opening_lines:{li}", kind="stored",
                          funding="now" if first_cost <= cash + 1e-6 else "save",
                          label="pro opening: " + ", ".join(labels), steps=tuple(steps), first=first,
                          cost=float(total), first_cost=first_cost, rate_added=rate if eco else 0.0, eco=eco,
                          source="stored:opening_lines"))
    return out


#: round 6 item 4: where the search's lines are read (``docs/league/SEARCH_V2.md`` §16): every
#: ``game_data/league/ladder/<version>/search_lines.json`` of the main checkout; ``SEARCH_LINES_FILES`` set to paths
#: reads only those
SEARCH_LINES_FILES: tuple[str, ...] | None = None
#: a placement / a tower of a step is the board's when within this many pixels of the step's spot
SEARCH_LINE_SPOT_PX = 4.0
#: at most this many steps of a matched line form one option (the rest is the line's continuation)
SEARCH_LINE_STEPS_MAX = 4
_SEARCH_LINES_CACHE: dict[str, Any] = {}


def _search_lines_docs() -> list[tuple[str, dict]]:
    """(path, document) of every search_lines file (module constants), cached by modification time."""
    import json
    from pathlib import Path

    if SEARCH_LINES_FILES is not None:
        paths = [Path(p) for p in SEARCH_LINES_FILES]
    else:
        try:
            from bloonsim.league.paths import main_checkout

            paths = sorted((main_checkout() / "game_data" / "league" / "ladder").glob("*/search_lines.json"))
        except Exception:  # noqa: BLE001 - no ladder folder
            paths = []
    out = []
    for p in paths:
        try:
            mt = p.stat().st_mtime
        except OSError:
            continue
        hit = _SEARCH_LINES_CACHE.get(str(p))
        if hit is None or hit[0] != mt:
            try:
                hit = (mt, json.loads(p.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
            _SEARCH_LINES_CACHE[str(p)] = hit
        out.append((str(p), hit[1]))
    return out


def _search_line_options(state: Any, me: int, gd: Any, loadout: Sequence[str], cash: float, limit: float,
                         notes: list[str] | None = None) -> list[Option]:
    """Round 6 item 4: the search's best lines (``search_lines.json``, SEARCH_V2 §16) as options, source
    ``stored:search_lines``. A line applies on this map, seat side and round, every tower of it in our loadout. Its
    steps already on our board (a placement of the type at its spot, a tier reached, the targeting set, a sale done)
    are the done ones: when they are the line's first k steps (its start holds) its next steps are one option (up to
    :data:`SEARCH_LINE_STEPS_MAX` within the save limit, the first payable or saved for); otherwise each remaining step
    that is legal now is an option of its own. ``eco`` and ``power`` steps are not offered (noted)."""
    import math

    from bloonsim.economy.sells import ECO_TOWERS
    from bloonsim.lab.answers import NEW_TOWER, price_actions
    from bloonsim.maps_ai.placement import can_place
    from bloonsim.match.actions import PlaceTower, SellTower, SetTargeting, UpgradeTower

    from bloonsim.decision_core.line_policy import act_step
    from bloonsim.lab.answers import _spot_env

    notes = notes if notes is not None else []
    sd = state.sides[int(me)]
    rnd = int(state.round.current or sd.round.round or 1)
    own = set(_types(gd, loadout))
    towers = _towers(state, me)
    env = _spot_env(state, me, gd, loadout, ())

    def at(typ: str | None, x: Any, y: Any) -> Any:
        if x is None or y is None:
            return None
        best = None
        for t in towers:
            if typ is not None and t.type_name != typ:
                continue
            d = math.hypot(float(t.x) - float(x), float(t.y) - float(y))
            if d <= SEARCH_LINE_SPOT_PX and (best is None or d < best[0]):
                best = (d, t)
        return None if best is None else best[1]

    def done(s: list) -> bool:
        kind, typ, _nth, path, tier, x, y = s[0], s[1], s[2], s[3], s[4], s[5], s[6]
        extra = s[8] if len(s) > 8 else None
        t = at(typ, x, y)
        if kind == "place":
            return t is not None
        if kind == "upgrade":
            return t is not None and int(tuple(t.upgrade_seq).count(int(path))) >= int(tier)
        if kind == "target":
            return t is not None and t.targeting is not None and str(t.targeting) == str(extra)
        if kind == "sell":
            return at(typ, x, y) is None
        return False

    out: list[Option] = []
    for path, doc in _search_lines_docs():
        for key, e in sorted(((doc or {}).get("lines") or {}).items()):
            if str(e.get("map")) != str(sd.map_name) or str(e.get("side")) != str(sd.map_side) \
                    or int(e.get("round") or 0) != rnd:
                continue
            steps_raw = [list(s) for s in e.get("steps") or ()]
            if not steps_raw:
                continue
            if any(s[1] is not None and str(s[0]) in ("place", "upgrade") and str(s[1]) not in own
                   for s in steps_raw):
                notes.append(f"search line {key}: a tower outside our loadout")
                continue
            flags = [done(s) for s in steps_raw]
            k = 0
            while k < len(flags) and flags[k]:
                k += 1
            start_holds = not any(flags[k:])
            rest = [(i, s) for i, s in enumerate(steps_raw) if not flags[i]]
            groups = [rest[:SEARCH_LINE_STEPS_MAX]] if start_holds else [[r] for r in rest]
            for grp in groups:
                steps, labels, acts, total = [], [], [], 0.0
                first, first_cost, eco_all, rate = None, 0.0, True, 0.0
                new_tid: dict[tuple, Any] = {}
                for i, s in grp:
                    kind, typ = str(s[0]), (None if s[1] is None else str(s[1]))
                    x, y = s[5], s[6]
                    extra = s[8] if len(s) > 8 else None
                    t = at(typ, x, y)
                    act = None
                    if kind == "place":
                        if typ is None or x is None or not can_place(env, typ, float(x), float(y)):
                            break
                        act = PlaceTower(typ, float(x), float(y))
                        st = _step("place", tower=typ, nth=int(s[2] or 1), xy=(float(x), float(y)))
                        new_tid[(typ, float(x), float(y))] = act
                        lab = f"place {typ}@{x:.0f},{y:.0f}"
                    elif kind == "upgrade":
                        if t is not None:
                            act = UpgradeTower(int(t.id), int(s[3]))
                        elif (typ, float(x), float(y)) in new_tid:
                            act = UpgradeTower(NEW_TOWER, int(s[3]))
                        else:
                            break
                        lab = f"up {typ}@{x:.0f},{y:.0f}.{s[3]}->{s[4]}"
                        st = None
                    elif kind == "target":
                        if t is None:
                            break
                        act = SetTargeting(int(t.id), str(extra))
                        lab = f"tgt {typ}->{extra}"
                        st = None
                    elif kind == "sell":
                        if t is None:
                            break
                        act = SellTower(int(t.id))
                        lab = f"sell {typ}@{x:.0f},{y:.0f}"
                        st = None
                    else:
                        notes.append(f"search line {key}: step {i} ({kind}) not offered")
                        break
                    c = price_actions(state, me, gd, tuple(acts + [act]))
                    base = price_actions(state, me, gd, tuple(acts)) if acts else 0.0
                    if c is None or base is None:
                        break
                    c = float(c) - float(base)
                    if total + max(0.0, c) > float(limit) + 1e-6:
                        break
                    if st is None or kind == "place":
                        st = act_step(act, max(0.0, c)) if kind != "place" else _step(
                            "place", tower=typ, nth=int(s[2] or 1), xy=(float(x), float(y)), price=max(0.0, c))
                    if first is None:
                        if getattr(act, "tower_id", None) == NEW_TOWER:
                            break
                        first, first_cost = act, max(0.0, c)
                    acts.append(act)
                    steps.append(st)
                    labels.append(lab)
                    total += max(0.0, c)
                    eco_all = eco_all and typ in ECO_TOWERS
                    if kind == "place" and typ in ECO_TOWERS:
                        rate += _farm_rate(gd, typ, 0, 0)
                if first is None:
                    continue
                tag = f"{grp[0][0]}" + (f"-{grp[-1][0]}" if len(grp) > 1 else "")
                out.append(Option(key=f"line:stored:search_lines:{key}:{tag}", kind="stored",
                                  funding="now" if first_cost <= cash + 1e-6 else "save",
                                  label=f"search line {e.get('loadout')} r{rnd}: " + ", ".join(labels),
                                  steps=tuple(steps), first=first, cost=float(total), first_cost=first_cost,
                                  rate_added=rate if eco_all else 0.0, eco=eco_all, source="stored:search_lines"))
    return out


def _spike_point_options(state: Any, me: int, gd: Any) -> list[Option]:
    """M7 (READINESS C4): the pros' Red Hot Spikes points of this map and side (``decision_core/spike_points.json``,
    winners first) as power options while a use is left and the engine takes the power now; source
    ``stored:spike_points``. The shipped file holds no point yet (its build found none in the ZOMG rounds it read)."""
    import json
    from pathlib import Path

    from bloonsim.lab.answers import power_refused_now
    from bloonsim.match.actions import ActivatePower
    from bloonsim.opponent.instant import RED_HOT_SPIKES

    try:
        doc = json.loads((Path(__file__).with_name("spike_points.json")).read_text(encoding="utf-8"))
        sd = state.sides[int(me)]
        pts = ((doc.get("maps") or {}).get(str(sd.map_name)) or {}).get(str(sd.map_side)) or []
        if not pts:
            return []
        tr = next((x for x in getattr(state.players[int(me)], "powers", ()) or () if str(x.power) == RED_HOT_SPIKES),
                  None)
        if tr is None or int(tr.uses) >= int(tr.max_uses) or power_refused_now(state, gd, int(me), RED_HOT_SPIKES):
            return []
    except (OSError, ValueError, AttributeError):
        return []
    out = []
    for q in pts:
        x, y = float(q["x"]), float(q["y"])
        out.append(Option(key=f"line:power:spikes@{x:.1f},{y:.1f}", kind="power", funding="now",
                          label=f"spikes at ({x:.0f}, {y:.0f}) [pro point]",
                          steps=(_step("power", xy=(x, y), power=RED_HOT_SPIKES),),
                          first=ActivatePower(RED_HOT_SPIKES, x=x, y=y), cost=0.0, first_cost=0.0,
                          source="stored:spike_points"))
    return out


def generate(state: Any, me: int, gd: Any, loadout: Sequence[str], *, cash: float, limit: float,
             max_rows: int | None = None, bad_spots: Sequence[Any] = (), spike_jitter_px: float = 0.0,
             seed: int = 1, stored: bool = True, route_n: int = 0) -> list[Option]:
    """The options of ``state`` (module docstring) with ``cash`` (after pending actions) and the save ``limit``;
    ``max_rows`` None (M2): every option (the lab orders them by ``value.upper_bound``), else M1's round robin cap.
    M7: ``stored`` (``RuleCoreV2.stored_as_options``): every stored source as options beside the generated ones,
    valued alike, the source in ``Option.source`` (``stored:plans/pro`` the pro line and its spots,
    ``stored:book_pro`` the pro spot book, ``stored:opening_lines`` the pros' openings of the map,
    ``stored:spike_points`` the pros' spike points); ``route_n``: placements at that many spots from the map's
    route per type (:func:`route_spots`)."""
    from bloonsim.lab.answers import NEW_TOWER, price_actions
    from bloonsim.match.actions import PlaceTower, UpgradeTower

    from bloonsim.economy.sells import ECO_TOWERS

    me = int(me)
    cash, limit = float(cash), max(float(cash), float(limit))
    towers = _towers(state, me)
    p_ups, p_places, p_sells = _pending(state, me)
    towers = [t for t in towers if int(t.id) not in p_sells]  # a tower being sold is gone
    groups: dict[str, list[Option]] = {"power": [], "place_now": [], "up_now": [], "save": [], "target": [],
                                       "stored": []}

    def add(group: str, o: Option) -> None:
        groups["save" if group in ("place", "up") and o.funding == "save" else
               f"{group}_now" if group in ("place", "up") else group].append(o)

    def fund(first_cost: float) -> str:
        return "now" if first_cost <= cash + 1e-6 else "save"

    for typ in _types(gd, loadout):
        eco = typ in ECO_TOWERS
        nth = sum(1 for t in towers if t.type_name == typ) + 1 + sum(1 for q in p_places if q[0] == typ)
        seen: list[tuple[float, float]] = []
        for cls in (("farm",) if eco else ("pro", "coverage")):
            p = place_spot(state, me, gd, loadout, typ, cls, bad_spots)
            if p is None or any(abs(p[0] - a) < 0.5 and abs(p[1] - b) < 0.5 for a, b in seen):
                continue
            seen.append(p)
            if (typ, round(p[0]), round(p[1])) in p_places:
                continue  # that placement is in flight
            act = PlaceTower(typ, p[0], p[1])
            c0 = price_actions(state, me, gd, (act,))
            if c0 is None or float(c0) > limit + 1e-6:
                continue
            c0 = float(c0)
            st0 = _step("place", tower=typ, nth=nth, xy=p, price=c0)
            add("place", Option(key=f"line:place:{typ}:{cls}", kind="place", funding=fund(c0),
                                label=f"place {typ}#{nth}@{cls}", steps=(st0,), first=act, cost=c0, first_cost=c0,
                                rate_added=_farm_rate(gd, typ, 0, 0) if eco else 0.0, eco=eco))
            for path in (0, 1):
                acts: list[Any] = [act]
                steps = [st0]
                prev = c0
                for tier in range(1, 10):
                    acts.append(UpgradeTower(NEW_TOWER, path))
                    c = price_actions(state, me, gd, tuple(acts))
                    if c is None or float(c) > limit + 1e-6:
                        break
                    steps.append(_step("upgrade", tower=typ, nth=nth, path=path, tier=tier, price=float(c) - prev))
                    prev = float(c)
                    ra = _farm_rate(gd, typ, tier if path == 0 else 0, tier if path == 1 else 0) if eco else 0.0
                    add("target", Option(key=f"line:target:{typ}:{cls}:p{path}t{tier}", kind="target",
                                         funding=fund(c0), label=f"{typ}#{nth}@{cls} to {path}-{tier}",
                                         steps=tuple(steps), first=act, cost=float(c), first_cost=c0,
                                         rate_added=ra, eco=eco))
        # M7: the other pro spots (stored) and the spots from the map's route, a placement each
        try:
            more = extra_spots(state, me, gd, loadout, typ, bad_spots, route_n=int(route_n), stored=bool(stored))
        except Exception:  # noqa: BLE001 - no extra spot this state
            more = []
        for cls, p, src in more:
            if any(abs(p[0] - a) < 0.5 and abs(p[1] - b) < 0.5 for a, b in seen):
                continue
            seen.append(p)
            if (typ, round(p[0]), round(p[1])) in p_places:
                continue
            act = PlaceTower(typ, p[0], p[1])
            c0 = price_actions(state, me, gd, (act,))
            if c0 is None or float(c0) > limit + 1e-6:
                continue
            c0 = float(c0)
            add("place", Option(key=f"line:place:{typ}:{cls}", kind="place", funding=fund(c0),
                                label=f"place {typ}#{nth}@{cls} ({p[0]:.0f}, {p[1]:.0f})",
                                steps=(_step("place", tower=typ, nth=nth, xy=p, price=c0),), first=act, cost=c0,
                                first_cost=c0, rate_added=_farm_rate(gd, typ, 0, 0) if eco else 0.0, eco=eco,
                                source=src))
    per: dict[str, int] = {}
    for t in towers:
        typ = str(t.type_name)
        per[typ] = per.get(typ, 0) + 1
        if typ not in gd.towers:
            continue
        k = per[typ]
        eco = typ in ECO_TOWERS
        a0, b0 = int(t.upgrade_seq.count(0)), int(t.upgrade_seq.count(1))
        for path in (0, 1):
            if (int(t.id), path) in p_ups:
                continue  # its next tier is in flight: in every fork already
            cur = (a0, b0)[path]
            acts = []
            steps = []
            prev = 0.0
            c0 = None
            for n in range(1, 10):
                acts.append(UpgradeTower(int(t.id), path))
                c = price_actions(state, me, gd, tuple(acts))
                if c is None or float(c) > limit + 1e-6:
                    break
                if c0 is None:
                    c0 = float(c)
                steps.append(_step("upgrade", tower=typ, nth=k, path=path, tier=cur + n, price=float(c) - prev))
                prev = float(c)
                ra = (_farm_rate(gd, typ, a0 + (n if path == 0 else 0), b0 + (n if path == 1 else 0))
                      - _farm_rate(gd, typ, a0, b0)) if eco else 0.0
                if n == 1:
                    add("up", Option(key=f"line:up:{typ}#{k}.{path}", kind="up", funding=fund(c0),
                                     label=f"up {typ}#{k}.{path}->{cur + 1}", steps=tuple(steps), first=acts[0],
                                     cost=float(c), first_cost=c0, rate_added=ra, eco=eco))
                else:
                    add("target", Option(key=f"line:target:{typ}#{k}.{path}t{cur + n}", kind="target",
                                         funding=fund(c0), label=f"{typ}#{k} to {path}-{cur + n}",
                                         steps=tuple(steps), first=acts[0], cost=float(c), first_cost=c0,
                                         rate_added=ra, eco=eco))
    groups["power"] = _spike_options(state, me, gd, spike_jitter_px, seed)
    have_p = {o.key for o in groups["power"]}
    groups["power"] += [o for o in _eco_power_options(state, me, gd) if o.key not in have_p]
    groups["stored"] = _stored_options(state, me, gd, loadout, cash, limit, bad_spots)  # the pro line (M1)
    if stored:
        groups["stored"] += _opening_line_options(state, me, gd, loadout, cash, limit, bad_spots)
        try:  # round 6 item 4: the search's best lines of this map, side and round
            groups["stored"] += _search_line_options(state, me, gd, loadout, cash, limit)
        except Exception:  # noqa: BLE001 - no search line on this state
            pass
        have = {o.key for o in groups["power"]}
        groups["power"] += [o for o in _spike_point_options(state, me, gd) if o.key not in have]
    for g in groups.values():
        g.sort(key=lambda o: (-o.cost, o.key))
    if max_rows is None:  # M2: every option; the lab orders them by the evaluation's bound
        return [o for g in ("power", "place_now", "up_now", "save", "target", "stored") for o in groups[g]]
    out: list[Option] = []
    order = ("power", "place_now", "up_now", "save", "target", "stored")
    idx = {g: 0 for g in order}
    cap = max(0, int(max_rows))
    while len(out) < cap and any(idx[g] < len(groups[g]) for g in order):
        for g in order:
            if len(out) >= cap:
                break
            if idx[g] < len(groups[g]):
                out.append(groups[g][idx[g]])
                idx[g] += 1
    return out


def _spike_options(state: Any, me: int, gd: Any, jitter_px: float, seed: int) -> list[Option]:
    """Red Hot Spikes at every spot of ``opening.spike_spots`` while we hold a use and the engine takes it now."""
    from bloonsim.decision_core.opening import spike_spots
    from bloonsim.lab.answers import power_refused_now
    from bloonsim.match.actions import ActivatePower
    from bloonsim.opponent.instant import RED_HOT_SPIKES

    try:
        tr = next((x for x in getattr(state.players[int(me)], "powers", ()) or () if str(x.power) == RED_HOT_SPIKES),
                  None)
        if tr is None or int(tr.uses) >= int(tr.max_uses):
            return []
        if power_refused_now(state, gd, int(me), RED_HOT_SPIKES) is not None:
            return []
        spots = spike_spots(state, me, gd, 10 ** 3, jitter_px=float(jitter_px), seed=int(seed))
    except Exception:  # noqa: BLE001 - no spike spot on this state
        return []
    out = []
    for x, y, src in spots:
        act = ActivatePower(RED_HOT_SPIKES, x=float(x), y=float(y))
        out.append(Option(key=f"line:power:spikes@{float(x):.1f},{float(y):.1f}", kind="power", funding="now",
                          label=f"spikes at ({float(x):.0f}, {float(y):.0f}) [{src}]",
                          steps=(_step("power", xy=(float(x), float(y)), power=RED_HOT_SPIKES),), first=act,
                          cost=0.0, first_cost=0.0))
    return out


def _eco_power_options(state: Any, me: int, gd: Any) -> list[Option]:
    """Each held economy power (``EconomyPower_*``, e.g. Salted Wounds) with a use left that the engine takes now,
    as a one-step power line with no spot (``line_policy`` issues ``ActivatePower(name)``)."""
    from bloonsim.lab.answers import power_refused_now
    from bloonsim.match.actions import ActivatePower

    out: list[Option] = []
    try:
        for x in getattr(state.players[int(me)], "powers", ()) or ():
            name = str(x.power)
            if not name.startswith("EconomyPower_") or int(x.uses) >= int(x.max_uses):
                continue
            if power_refused_now(state, gd, int(me), name) is not None:
                continue
            short = name.split("_", 1)[1]
            out.append(Option(key=f"line:power:{name}", kind="power", funding="now", label=f"power {short}",
                              steps=(_step("power", power=name),), first=ActivatePower(name), cost=0.0,
                              first_cost=0.0, eco_power=name))
    except Exception:  # noqa: BLE001 - no economy power on this state
        return []
    return out


def root_board(state: Any, me: int) -> tuple[dict, list[int]]:
    """(type -> [[id, tier path 0, tier path 1], ...] by id, the tower ids) of our board on ``state``."""
    sd = state.sides[int(me)]
    board: dict[str, list[list[int]]] = {}
    for t in _towers(state, me):
        board.setdefault(str(t.type_name), []).append(
            [int(t.id), int(t.upgrade_seq.count(0)), int(t.upgrade_seq.count(1))])
    return board, sorted(int(t) for t in sd.towers)


def _cont(state: Any, me: int, gd: Any, loadout: Sequence[str], value_rounds: float, sell_mod: float,
          farm_spots: Sequence[tuple[float, float]], skip_types: Sequence[str] = ()) -> dict | None:
    farm = _farm_type(_main_loadout(loadout))
    if farm is None or farm not in gd.towers:
        return None
    rate, nxt, place = eco_tables(gd, farm)
    spots = [p for p in farm_spots if farm not in {str(t) for t in skip_types}]
    return {"farm": farm, "rate": rate, "next": nxt, "place": place, "spots": [list(p) for p in spots],
            "rounds": float(value_rounds), "sell_mod": float(sell_mod)}


def make_line_policy(o: Option | None, state: Any, me: int, gd: Any, loadout: Sequence[str], *, value_rounds: float,
                     sell_mod: float, farm_spots: Sequence[tuple[float, float]] = (),
                     stop_round: int | None = None) -> Any:
    """The fork policy of option ``o`` (None: the wait line, the continuation alone) on ``state``
    (``line_policy.LinePolicy``)."""
    from bloonsim.decision_core.line_policy import LinePolicy

    board, known = root_board(state, me)
    cont = _cont(state, me, gd, loadout, value_rounds, sell_mod, farm_spots)
    return LinePolicy(steps=() if o is None else tuple(o.steps), board=board, known=known, cont=cont,
                      stop_round=stop_round)


# ------------------------------------------------------------------------------------------------------------------
# the pre-M1 opening (B1; ``RuleCoreV2.lines_decide`` False)
# ------------------------------------------------------------------------------------------------------------------

def opening_candidates(state: Any, me: int, gd: Any, loadout: Sequence[str], limit: float, *, max_rows: int = 6,
                       bad_spots: Sequence[Any] = (), skip_types: Sequence[str] = ()) -> list[Candidate]:
    """B1's candidates of ``state`` whose cash cost is at most ``limit`` (each placement of a loadout type at each
    spot class, each next tier of a standing tower; cost descending, at most ``max_rows``); ``skip_types``: no new
    tower of these types (B4 (b): R2 sold one this match)."""
    from bloonsim.economy.sells import ECO_TOWERS
    from bloonsim.lab.answers import price_actions
    from bloonsim.match.actions import PlaceTower, UpgradeTower

    me = int(me)
    skip = {str(t) for t in skip_types}
    towers = _towers(state, me)
    out: list[Candidate] = []
    for typ in _types(gd, loadout):
        if typ in skip:
            continue
        nth = sum(1 for t in towers if t.type_name == typ) + 1
        seen: list[tuple[float, float]] = []
        for cls in (("farm",) if typ in ECO_TOWERS else ("pro", "coverage")):
            p = place_spot(state, me, gd, loadout, typ, cls, bad_spots)
            if p is None or any(abs(p[0] - a) < 0.5 and abs(p[1] - b) < 0.5 for a, b in seen):
                continue
            seen.append(p)
            act = PlaceTower(typ, p[0], p[1])
            c = price_actions(state, me, gd, (act,))
            if c is None or float(c) > float(limit) + 1e-6:
                continue
            out.append(Candidate(key=f"open:place:{typ}:{cls}", cls=f"place:{typ}", spot=cls,
                                 step=OpeningStep(kind="place", tower=typ, nth=nth, x=p[0], y=p[1]),
                                 action=act, cost=float(c)))
    per: dict[str, int] = {}
    for t in towers:
        typ = str(t.type_name)
        per[typ] = per.get(typ, 0) + 1
        if typ not in gd.towers:
            continue
        for path in (0, 1):
            act = UpgradeTower(int(t.id), path)
            c = price_actions(state, me, gd, (act,))
            if c is None or float(c) > float(limit) + 1e-6:
                continue
            tier = int(t.upgrade_seq.count(path)) + 1
            out.append(Candidate(key=f"open:up:{typ}#{per[typ]}.{path}", cls=f"up:{typ}", spot="",
                                 step=OpeningStep(kind="upgrade", tower=typ, nth=per[typ], path=path, tier=tier),
                                 action=act, cost=float(c)))
    out.sort(key=lambda c: (-c.cost, c.key))
    return out[:max(0, int(max_rows))]


def _with_placed(state: Any, me: int, gd: Any, act: Any) -> Any | None:
    """A clone of ``state`` with the placement ``act`` on our board (the engine's action path; the clone's cash
    raised so the price never refuses it), so that a later placement is bound around it. None: refused."""
    from bloonsim.fast.rollout import Rollout

    try:
        r = Rollout(state, gd, require_native=False)
        ms = r.state
        before = {int(t) for t in ms.sides[int(me)].towers}
        ms.players[int(me)].cash = float(ms.players[int(me)].cash) + 1.0e6
        r.invalidate()
        r.submit(int(me), act, at_tick=int(r.tick))
        r.step(2)
        out = r.state
        if not any(int(t) not in before for t in out.sides[int(me)].towers):
            return None
        return out
    except Exception:  # noqa: BLE001 - no clone: the root's board
        return None


def _price(gd: Any, base: float) -> float:
    pm = float(getattr(gd.rules, "price_modifier", 1.0))
    return round(float(base) * pm / 5.0) * 5.0


def eco_tables(gd: Any, farm: str) -> tuple[dict, dict, float]:
    """(farm income per round by (p1, p2), the next tier's list price by (p1, p2, path), the placement price) of the
    eco tower ``farm`` (``economy.ledger.farm_rate``; the legal combos of its tier data)."""
    from bloonsim.economy import ledger as econ

    td = gd.towers[farm]
    combos = {tuple(int(x) for x in c) for c in (td.legal_combos or ())} | {(0, 0)}
    rate = {c: float(econ.farm_rate(gd, [(farm, c[0], c[1])])) for c in combos}
    nxt: dict[tuple[int, int, int], float] = {}
    for a, b in combos:
        for path in (0, 1):
            cur = (a, b)[path]
            n = (a + 1, b) if path == 0 else (a, b + 1)
            prices = td.upgrade_prices[path] if path < len(td.upgrade_prices) else ()
            if n in combos and cur < len(prices):
                nxt[(a, b, path)] = _price(gd, float(prices[cur]))
    return ({f"{k[0]},{k[1]}": v for k, v in rate.items()}, {f"{k[0]},{k[1]},{k[2]}": v for k, v in nxt.items()},
            _price(gd, float(td.base_cost)))


def make_opening_policy(c: Candidate | None, state: Any, me: int, gd: Any, loadout: Sequence[str], *,
                        value_rounds: float, sell_mod: float, farm_spots: Sequence[tuple[float, float]] = (),
                        skip_types: Sequence[str] = ()) -> Any:
    """B1's fork policy of candidate ``c`` (None: "open:stop", no purchase at all): its one purchase, then the greedy
    eco continuation (a ``LinePolicy`` of one step, the tick horizon)."""
    from bloonsim.decision_core.line_policy import LinePolicy

    board, known = root_board(state, me)
    if c is None:
        return LinePolicy(steps=(), board=board, known=known)
    s = c.step
    first = _step("place" if s.kind == "place" else "upgrade", tower=s.tower, nth=int(s.nth), path=int(s.path),
                  tier=int(s.tier), xy=None if s.kind != "place" else (float(s.x), float(s.y)), price=float(c.cost))
    cont = _cont(state, me, gd, loadout, value_rounds, sell_mod, farm_spots, skip_types)
    return LinePolicy(steps=(first,), board=board, known=known, cont=cont)


def continuation_farm_spots(state: Any, me: int, gd: Any, loadout: Sequence[str], n: int = CONT_FARM_SPOTS,
                            bad_spots: Sequence[Any] = ()) -> list[tuple[float, float]]:
    """``n`` farm spots bound one after another on the root (each around the previous ones, on a clone), for the
    continuation's new farms."""
    from bloonsim.match.actions import PlaceTower

    farm = _farm_type(_main_loadout(loadout))
    if farm is None or farm not in gd.towers:
        return []
    cur, out = state, []
    for _i in range(max(0, int(n))):
        p = place_spot(cur, me, gd, loadout, farm, "farm", bad_spots)
        if p is None:
            break
        out.append(p)
        nxt = _with_placed(cur, me, gd, PlaceTower(farm, p[0], p[1]))
        if nxt is None:
            break
        cur = nxt
    return out


__all__ = ["CONT_FARM_SPOTS", "Candidate", "Option", "WAIT_KEY", "cash_after_pending", "continuation_farm_spots",
           "eco_tables", "generate", "make_line_policy", "make_opening_policy", "opening_candidates", "place_spot",
           "root_board", "save_limit"]
