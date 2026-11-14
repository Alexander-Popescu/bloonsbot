"""The ECO table (``bloonsim/economy/eco_table.py``): the closed-form forward economy against real forks.

Boards: Park matches (full-tick C++ engine) built per board: both sides get farms at several tiers (banks among
them) and defence towers in round 1 (cash granted for the purchases, then set back), then the match runs to the
board's round and phase (mid-round, late in a round so the payouts cross a round start, between rounds). On each
board and each side, the hold is forked (``fork.forker.make_forker`` / ``VulnForker.run_plan`` with no sends) to the
tick of the k-th payout and its ``search.value.economy`` compared with the row's ``E_hold(+k)``.
"""

from __future__ import annotations

import json

import pytest

pytestmark = pytest.mark.needs_game_data

TOWERS = ("DartMonkey", "TackTower", "BananaFarm")
GAP_MAX = 0.02  # PLAN §2.8 T1: the closed form within 2 % of a forked ledger
LIVES = 100_000

#: name -> (seed, round, phase, {side: (farms [(p1, p2)], defence [(type, p1, p2)], cash)}); phase: ticks after the
#: round start (int), or "late" (600 ticks before the next round start) / "gap" (150 ticks before it)
BOARDS: dict[str, tuple] = {
    "r4_mid": (3, 4, 300, {0: ([(1, 0), (0, 0)], [("DartMonkey", 0, 2)], 250.0),
                           1: ([(2, 0)], [("DartMonkey", 1, 1)], 600.0)}),
    "r5_banks": (11, 5, 700, {0: ([(0, 3)], [("DartMonkey", 2, 2)], 400.0),
                              1: ([(1, 3), (1, 0)], [("TackTower", 2, 0)], 150.0)}),
    "r6_mid": (5, 6, 900, {0: ([(3, 0), (2, 1)], [("DartMonkey", 2, 2), ("TackTower", 1, 1)], 900.0),
                           1: ([(2, 0), (2, 0), (1, 1)], [("TackTower", 2, 0)], 80.0)}),
    "r7_nofarm": (9, 7, 400, {0: ([], [("DartMonkey", 2, 2), ("TackTower", 2, 1)], 1200.0),
                              1: ([(0, 3), (1, 0), (1, 0)], [("DartMonkey", 2, 1)], 300.0)}),
    "r8_late": (7, 8, "late", {0: ([(0, 3), (1, 0)], [("DartMonkey", 2, 2)], 500.0),
                               1: ([(2, 2)], [("TackTower", 2, 1), ("DartMonkey", 1, 1)], 700.0)}),
    "r9_mid": (13, 9, 600, {0: ([(4, 0)], [("DartMonkey", 2, 3)], 50.0),
                             1: ([(2, 2), (0, 2)], [("TackTower", 2, 2)], 2000.0)}),
    "r10_gap": (17, 10, "gap", {0: ([(3, 1), (0, 3)], [("DartMonkey", 2, 2), ("TackTower", 2, 0)], 300.0),
                                1: ([(4, 0), (1, 1)], [("DartMonkey", 3, 2)], 450.0)}),
    "r12_mid": (19, 12, 500, {0: ([(2, 3), (3, 2)], [("DartMonkey", 2, 3), ("TackTower", 2, 2)], 1500.0),
                              1: ([(0, 4)], [("TackTower", 3, 0), ("DartMonkey", 2, 2)], 100.0)}),
}

_STATES: dict[str, object] = {}


def _match(gd, seed):
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match

    cfg = MatchConfig(map_name="park", seed=int(seed), core="cpp_full", loadouts=(Loadout(TOWERS), Loadout(TOWERS)))
    return Match.new(cfg, gd)


def _to_round(m, r):
    while m.result is None and m.state.round.current < r:
        m.step(30)
    assert m.result is None, m.result


def _new_id(m, side, before):
    ids = [i for i, t in m.state.sides[side].towers.items() if i not in before and t.kind == "tower"]
    assert len(ids) == 1, ids
    return ids[0]


def _place(m, gd, side, typ):
    from bloonsim.maps_ai.placement import FieldGeometry, SpotPlanner, footprint_for, placement_candidates
    from bloonsim.match.actions import PlaceTower

    ms = m.state
    sd = ms.sides[side]
    if typ == "BananaFarm":
        sp = SpotPlanner(FieldGeometry.from_game_data(gd, sd.map_name, sd.map_side, TOWERS), 8.0)
        occ = [(sp.geom.footprints.get(x.type_name) or footprint_for(gd, x.type_name), (float(x.x), float(x.y)))
               for x in sd.towers.values() if x.kind == "tower"]
        p = sp.choose(typ, "farm", 0.0, occ)
        assert p is not None
        act = PlaceTower(typ, float(p[0]), float(p[1]))
    else:
        c = placement_candidates(ms, gd, side, (typ,))
        assert c, typ
        act = c[0][1]
    before = set(sd.towers)
    m.submit(side, [act])
    m.step(1)
    return _new_id(m, side, before)


def _upgrade(m, side, tid, p1, p2):
    from bloonsim.match.actions import UpgradeTower

    for path in (0,) * p1 + (1,) * p2:
        m.submit(side, [UpgradeTower(int(tid), path)])
        m.step(1)
    t = m.state.sides[side].towers[tid]
    assert (t.p1, t.p2) == (p1, p2), (t.type_name, t.upgrade_seq)


def board(gd, name):
    """The board's state (cached; a fresh clone per call)."""
    from bloonsim.match.snapshot import clone_state

    if name not in _STATES:
        seed, rnd, phase, sides = BOARDS[name]
        m = _match(gd, seed)
        _to_round(m, 1)
        m.step(30)
        for side, (farms, defence, _cash) in sides.items():
            # leaks cost no cash (no cash per pop or leak in the arena: match.economy), so the boards keep their
            # lives with a deep pool instead of a full defence; the defence towers are there for their sell values
            m.state.players[side].lives = LIVES
            m.state.players[side].cash = float(m.state.players[side].cash) + 1e6
            for typ, p1, p2 in defence:
                _upgrade(m, side, _place(m, gd, side, typ), p1, p2)
            for p1, p2 in farms:
                _upgrade(m, side, _place(m, gd, side, "BananaFarm"), p1, p2)
            m.state.players[side].cash = 300.0
        _to_round(m, rnd)
        if isinstance(phase, int):
            m.step(phase)
        else:
            f = m.fork()
            _to_round(f, rnd + 1)
            nxt = int(f.state.tick)
            m.step(max(1, nxt - (600 if phase == "late" else 150) - int(m.state.tick)))
        assert m.state.round.current == rnd, (name, m.state.round.current)
        for side, (_f, _d, cash) in sides.items():
            m.state.players[side].cash = float(cash)
            assert m.state.players[side].lives > 0
        _STATES[name] = clone_state(m.state, drop_events=True)
    return clone_state(_STATES[name], drop_events=True)


def fork_economy(state, side, gd, end_tick, ours=()):
    """``search.value.economy`` of ``side`` at ``end_tick`` in a hold fork (no sends; ``ours`` stamped)."""
    from bloonsim.fork.forker import make_forker
    from bloonsim.search.value import economy

    t0 = int(state.tick)
    vf = make_forker(state, side, gd, sim_s=(int(end_tick) - t0) / 60.0 + 5.0)
    try:
        o = vf.run_plan(tuple(ours), None, (), int(end_tick), set_key="hold", me=side)
    finally:
        vf.close()
    assert o.verdict == "plan" and o.ours is not None, o
    assert o.end_tick == int(end_tick), (o.end_tick, end_tick)
    assert not o.ours.dead
    return economy(o.ours, int(o.round), gd), o


# ------------------------------------------------------------------------------------------------------------------
# (a) E_hold(+k) against the fork
# ------------------------------------------------------------------------------------------------------------------

#: the closed form against the fork corrected for the expired bananas' multiplier (:func:`_expired_multiplier_fix`):
#: what is left is the pickups' timing (the RandomFire wait spreads them +-1 s around the model's tick; one $600
#: 4-0 crate on the wrong side of a payout is 1 % of E at r10)
FIXED_GAP_MAX = 0.012


@pytest.mark.parametrize("name", sorted(BOARDS))
def test_e_hold_matches_the_fork(gd, name):
    """(a) ``E_hold(+k)``, k = 1..3, within 2 % of ``search.value.economy`` of the hold fork at the k-th payout, on
    both sides; the projected round at each horizon equals the fork's.

    Systematic gap of the fork's read, not closed here: ``fork.forker.read_side`` counts the bananas that expired on
    the way at ``COLLECTABLE_EXPIRED``'s raw value, without the pickup's MoneyMultiplier (the x-1 / x-2 farms' has one),
    so the fork reads less than the closed form (the money the collector really gets) once such bananas outlive
    their 15 s; measured per board by :func:`_expired_multiplier_fix` and checked separately below."""
    from bloonsim.economy.eco_table import COLLECT_RATE, eco_row

    ms = board(gd, name)
    rows = []
    for side in (0, 1):
        row = eco_row(ms, side, gd)
        for k in (1, 2, 3):
            e_fork, o = fork_economy(ms, side, gd, row.horizon_ticks[k - 1])
            fix = COLLECT_RATE * _expired_multiplier_fix(gd, board(gd, name), side, row.horizon_ticks[k - 1])
            rows.append({"side": side, "k": k, "closed": round(row.e(k), 1), "fork": round(e_fork, 1),
                         "gap": (row.e(k) - e_fork) / max(1.0, abs(e_fork)),
                         "fixed": (row.e(k) - e_fork - fix) / max(1.0, abs(e_fork)),
                         "round": [row.horizon_rounds[k - 1], int(o.round)],
                         "fork_read": {"cash": o.ours.cash, "unc": o.ours.uncollected, "exp": o.ours.expired,
                                       "bank": o.ours.bank, "income": o.ours.income, "sell": o.ours.sell}})
    msg = json.dumps(rows, indent=1)
    assert all(abs(r["gap"]) <= GAP_MAX for r in rows), msg
    assert all(abs(r["fixed"]) <= FIXED_GAP_MAX for r in rows), msg
    assert all(r["round"][0] == r["round"][1] for r in rows), msg


def _expired_multiplier_fix(gd, state, side, end_tick):
    """The money the fork's read leaves out on the bananas that expire by ``end_tick``: COLLECTABLE_EXPIRED carries
    the raw value, the pickup pays value x MoneyMultiplier (the same engine run as the fork, stepped here 30 ticks
    at a time: a banana lives 900, so each one is seen alive)."""
    from bloonsim.engine.collectables import collectables_of
    from bloonsim.match.events import EventKind
    from bloonsim.match.match import Match

    m = Match.from_state(state, gd)
    t0 = int(m.state.tick)
    mm: dict[int, float] = {}
    while m.state.tick < end_tick:
        for c in collectables_of(m.state.sides[side], side):
            mm[int(c.id)] = float(c.money_multiplier)
        m.step(min(30, int(end_tick) - int(m.state.tick)))
    miss = 0.0
    for e in m.state.events.events:
        if e.tick >= t0 and e.player == side and e.kind is EventKind.COLLECTABLE_EXPIRED:
            miss += float(e.data.get("value", 0.0)) * (mm.get(int(e.data.get("id", -1)), 1.0) - 1.0)
    return miss


# ------------------------------------------------------------------------------------------------------------------
# (b) eco_delta of a sale
# ------------------------------------------------------------------------------------------------------------------

def test_eco_delta_of_a_farm_sale_is_its_sell_value_less_what_it_would_earn(gd):
    from bloonsim.economy.eco_table import COLLECT_RATE, eco_delta, eco_row
    from bloonsim.match.snapshot import clone_state
    from bloonsim.search.value import remaining

    ms = board(gd, "r6_mid")
    row = eco_row(ms, 0, gd)
    f = max((x for x in row.farms if not x.is_bank), key=lambda x: x.rate_per_round)
    for h in (1, 2, 3, "end"):
        k = {1: 0, 2: 1, 3: 2, "end": 3}[h]
        d = eco_delta(row, sells=[f.tower_id], horizon_payouts=h)
        assert d == pytest.approx(f.sell_value - f.hold_value[k])
    # the hold value is its bananas over the horizon x 0.98 + its forward rate + its resale
    r_rem, _p = remaining(row.horizon_rounds[2], gd)
    lost_fwd = f.rate_per_round * r_rem * COLLECT_RATE
    bananas = (f.hold_value[2] - lost_fwd - f.sell_value) / COLLECT_RATE
    assert 0.0 <= bananas <= f.rate_per_round + 1e-6  # 3 payouts are well under a round's bananas
    # the same board without that farm (its sale's cash in hand): the closed form moves by exactly eco_delta
    st = clone_state(ms, drop_events=True)
    del st.sides[0].towers[f.tower_id]
    st.players[0].cash = float(st.players[0].cash) + f.sell_value
    alt = eco_row(st, 0, gd)
    for h in (1, 2, 3, "end"):
        assert alt.e(h) - row.e(h) == pytest.approx(eco_delta(row, sells=[f.tower_id], horizon_payouts=h), abs=1e-6)
    # and the forks agree: sell it now vs hold, at the 3rd payout
    from bloonsim.match.actions import SellTower

    e_hold, _ = fork_economy(ms, 0, gd, row.horizon_ticks[2])
    e_sold, _ = fork_economy(ms, 0, gd, row.horizon_ticks[2], ours=((int(ms.tick), SellTower(f.tower_id)),))
    fd = e_sold - e_hold
    cd = eco_delta(row, sells=[f.tower_id])
    assert abs(cd - fd) <= max(0.1 * abs(fd), 50.0), (cd, fd)


def test_eco_delta_spend_defence_and_banks(gd):
    from bloonsim.economy.eco_table import eco_delta, eco_row

    ms = board(gd, "r5_banks")
    row = eco_row(ms, 1, gd)
    assert eco_delta(row) == 0.0
    assert eco_delta(row, spend=123.5) == pytest.approx(-123.5)
    for r in row.defence:
        assert eco_delta(row, sells=[r.tower_id]) == pytest.approx(r.sell_value)
    assert row.banks, "the board's 1-3 is a bank"
    b = row.banks[0]
    f = next(x for x in row.farms if x.tower_id == b.tower_id)
    assert f.is_bank
    assert eco_delta(row, sells=[b.tower_id]) == pytest.approx(f.sell_value + b.withdrawable - f.hold_value[2])
    assert eco_delta(row, withdraws=[b.tower_id]) == pytest.approx(b.withdraw_delta[2])
    assert eco_delta(row, sells=[b.tower_id, b.tower_id]) == eco_delta(row, sells=[b.tower_id])
    with pytest.raises(KeyError):
        eco_delta(row, sells=[10 ** 9])
    # deterministic
    ids = [x.tower_id for x in row.farms] + [x.tower_id for x in row.defence]
    assert eco_delta(row, spend=50.0, sells=ids) == eco_delta(row, spend=50.0, sells=ids)


# ------------------------------------------------------------------------------------------------------------------
# (c) liquid tiers, orders; (d) the record
# ------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", sorted(BOARDS))
def test_liquid_tiers_and_orders(gd, name):
    from bloonsim.economy.eco_table import eco_rows

    ms = board(gd, name)
    for row in eco_rows(ms, gd):
        assert row.liquid_l0 == row.cash
        assert row.liquid_l0 <= row.liquid_l1 <= row.liquid_l1_banks
        assert row.liquid_l1 == pytest.approx(row.cash + row.sellable_eco)
        l2 = (row.liquid_l1,) + row.liquid_l2
        assert all(a <= b for a, b in zip(l2, l2[1:]))
        assert row.liquid_l2 == () or row.liquid_l2[-1] == pytest.approx(row.liquid_l1 + row.sellable_defence)
        sv = [r.sell_value for r in row.defence]
        assert sv == sorted(sv)
        assert all(r.coverage_is_proxy for r in row.defence)
        assert sum(r.coverage_loss for r in row.defence) == pytest.approx(1.0 if row.defence else 0.0)
        assert sorted(row.eco_sell_order) == sorted(f.tower_id for f in row.farms)
        banks = {b.tower_id for b in row.banks}
        tail = [i for i in row.eco_sell_order if i in banks]
        assert list(row.eco_sell_order[len(row.eco_sell_order) - len(tail):]) == tail  # banks last
        assert row.sellable_eco == pytest.approx(sum(f.sell_value for f in row.farms)
                                                 + sum(b.withdrawable for b in row.banks))  # a sale pays the balance
        assert 0 <= (row.ticks_to_payout or 0) <= 361
        assert list(row.horizon_ticks) == sorted(row.horizon_ticks)


def test_row_round_trips_through_json(gd):
    from bloonsim.economy.eco_table import EcoRow, eco_row

    ms = board(gd, "r12_mid")
    for side in (0, 1):
        row = eco_row(ms, side, gd)
        d = row.to_dict()
        s = json.dumps(d, sort_keys=True)
        assert json.loads(s) == d
        assert EcoRow.from_dict(json.loads(s)) == row


def test_his_cash_interval(gd):
    from bloonsim.economy.eco_table import eco_row, eco_rows

    ms = board(gd, "r9_mid")
    ours, his = eco_rows(ms, gd)
    assert not ours.cash_is_estimate and not his.cash_is_estimate  # headless: both cash values are the engine's
    c = his.cash
    est = eco_row(ms, 1, gd, cash_interval=(c - 100.0, c + 250.0))
    assert est.cash_is_estimate and est.cash_interval == (c - 100.0, c + 250.0)
    assert all(not b.balance_known for b in est.banks)
    for e, lo, hi in zip(est.e_hold, est.e_hold_lo, est.e_hold_hi):
        assert (lo, hi) == (pytest.approx(e - 100.0), pytest.approx(e + 250.0))
    assert est.e_hold == his.e_hold
    # the state is not modified by a read
    again = eco_row(ms, 1, gd)
    assert again == his
