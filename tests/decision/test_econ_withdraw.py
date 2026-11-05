"""econ.withdraw: the bot withdraws its own banks (e10_match15: his cash-out 6,540 -> 44,883 at r30; ours stopped
at the cap). The ledger (a lower bound of our balances), the rung (at cap / a fix or kill need, never eco), the
planner's withdraw candidate. No forks."""

from __future__ import annotations

import math
from types import SimpleNamespace as NS

from tests.decision.test_econ_planner import _act, _econ_player


def _gd():
    from bloonsim.data.gamedata import load_game_data

    return load_game_data()


def _player(balances, caps, **kw):
    from bloonsim.decision.econ import BankLedger

    p = NS(behaviour={"econ.withdraw": True}, _pending=[], spend_stats={}, orders=[], _kill=None, _need=None,
           _kill_pending=None, _due=[], _think_pending={}, enact=None)
    for k, v in kw.items():
        setattr(p, k, v)
    p._bank_ledger = BankLedger(balances=dict(balances), caps=dict(caps), since={t: 5 for t in balances}, round=20)
    p._bank_ledger_tick = 30000  # the ledger is current for this tick: no update from the board
    return p


def test_ledger_counts_full_rounds_interest_first_and_stops_at_the_cap():
    from bloonsim.decision import econ as E

    gd = _gd()
    dep, cap, _ic = E.bank_params(gd, "BananaFarm", 0, 3)
    mult = E.bank_interest(gd, "BananaFarm", 0, 3)
    led = E.BankLedger()
    farms = [(64, "BananaFarm", 0, 3), (3, "BananaFarm", 2, 0)]
    led.update(gd, farms, 8)  # bought during r8: that round's deposits are partial, not counted
    assert led.balances == {64: 0.0} and led.caps == {64: cap}
    led.update(gd, farms, 9)
    assert led.balances[64] == 0.0
    led.update(gd, farms, 10)  # r9 was a full round: 675 deposited, then the r10 start's interest (engine order)
    assert led.balances[64] == math.trunc(dep * mult) == 742.0
    led.update(gd, farms, 11)
    assert led.balances[64] == 1558.0  # trunc(f32(742 + 675) x 1.1f)
    led.update(gd, farms, 30)
    assert led.balances[64] == cap and led.at_cap() == [(64, cap)]
    led.withdrawn(64)
    assert led.total() == 0.0
    led.update(gd, [(3, "BananaFarm", 2, 0)], 31)  # sold
    assert led.balances == {}


def test_bank_at_cap_withdraws_with_the_line():
    from bloonsim.decision import actions as A
    from bloonsim.match.actions import WithdrawBank

    p = _player({64: 5000.0, 70: 1200.0}, {64: 5000.0, 70: 20000.0})
    act = _act(p, 300.0)
    assert A.bank_rung(p, NS(tick=30000, round=20), act) == 1
    assert act.out[0].action == WithdrawBank(64) and act.out[0].kind == "withdraw"
    assert act.budget.free == 5300.0 and p._bank_ledger.balances[64] == 0.0
    assert any("econ.withdraw: econ: withdraw Bank#64 $5,000 (at cap)" in o for o in p.orders)
    act = _act(p, 300.0)  # emptied: nothing more
    assert A.bank_rung(p, NS(tick=30000, round=20), act) == 0 and act.out == []


def test_kill_order_9000_with_cash_4000_and_a_bank_6000_withdraws_then_the_order_goes():
    from bloonsim.decision import actions as A
    from bloonsim.match.actions import WithdrawBank

    order = NS(cost=9000.0, issued=0, label="1xZOMGSpaced1")
    p = _player({64: 6000.0}, {64: 20000.0}, _kill=order)
    act = _act(p, 4000.0)
    assert A.bank_withdrawable(p, NS(tick=30000, round=20)) == 6000.0  # the kill finder's cash counts it
    assert A.bank_rung(p, NS(tick=30000, round=20), act) == 1
    assert act.out[0].action == WithdrawBank(64)
    assert act.budget.free >= order.cost  # the order's sends go in this decision, after the withdrawal
    assert any("econ: withdraw Bank#64 $6,000 (funds kill 1xZOMGSpaced1)" in o for o in p.orders)
    # a bank too small for the shortfall: no withdrawal (the order waits / drops as before)
    p = _player({64: 3000.0}, {64: 20000.0}, _kill=order)
    act = _act(p, 4000.0)
    assert A.bank_rung(p, NS(tick=30000, round=20), act) == 0 and act.out == []
    # a fix need being bought counts the same way
    need = NS(state="buy", cand=NS(cost=2500.0, label="Ace 2-0"))
    p = _player({64: 1500.0}, {64: 5000.0}, _need=need)
    act = _act(p, 1200.0)
    assert A.bank_rung(p, NS(tick=30000, round=20), act) == 1
    assert any("(funds fix Ace 2-0)" in o for o in p.orders)
    # live: the enactor refused WithdrawBank as unsupported: no withdrawal, no bank cash for the kill finder
    p = _player({64: 6000.0}, {64: 20000.0}, _kill=order, enact=NS(unsupported={"WithdrawBank"}))
    assert A.bank_withdrawable(p, NS(tick=30000, round=20)) == 0.0
    assert A.bank_rung(p, NS(tick=30000, round=20), _act(p, 4000.0)) == 0


def test_an_eco_send_never_withdraws():
    """No fix / kill need, the banks below their cap, the planner's verdict 'eco': nothing is withdrawn, whatever the
    eco rung would like to spend."""
    from bloonsim.decision import actions as A

    p = _player({64: 4900.0}, {64: 5000.0})
    p._econ = NS(best=NS(kind="eco", key="eco", cost=0.0))
    act = _act(p, 10.0)
    assert A.bank_rung(p, NS(tick=30000, round=20), act) == 0 and act.out == [] and act.budget.free == 10.0
    p.behaviour = {}  # knob off: nothing either, even at the cap
    p._bank_ledger.balances[64] = 5000.0
    assert A.bank_rung(p, NS(tick=30000, round=20), _act(p, 10.0)) == 0


def test_planner_withdraw_candidate_and_its_rung():
    """Farm #7's x-4 ($5,700) with $3,000 free and Bank #64 holding $4,000 (at its 0-3 cap 5,000 soon): the
    candidate 'withdraw:64:farm:up:7:1' (net $1,700) withdraws then buys at the same fork tick; the rung emits the
    withdrawal first with its line. A full bank held at H is worth no further deposits (bank_split held)."""
    from bloonsim.decision import econ as E
    from bloonsim.match.actions import UpgradeTower, WithdrawBank

    up = E.EconMove("farm", "farm:up:7:1", 5700.0, UpgradeTower(7, 1), "BananaFarm#7 2-4",
                    before=("BananaFarm", 2, 3), after=("BananaFarm", 2, 4))
    cheap = E.EconMove("farm", "farm:up:3:0", 500.0, UpgradeTower(3, 0), "BananaFarm#3 3-0",
                       before=("BananaFarm", 2, 0), after=("BananaFarm", 3, 0))
    ws = E.withdraw_moves([cheap, up], {64: 4000.0}, free=3000.0, reserves=0.0)
    assert [m.key for m in ws] == ["withdraw:64:farm:up:7:1"]
    w = ws[0]
    assert w.cost == 1700.0 and w.action == WithdrawBank(64) and w.then == (UpgradeTower(7, 1),)
    assert E.fork_plan(w, 100, 48) == ((148, WithdrawBank(64)), (148, UpgradeTower(7, 1)))
    assert E.withdraw_moves([up], {64: 2000.0}, free=3000.0, reserves=0.0) == []  # short by more than the bank
    gd = _gd()
    farms = [("BananaFarm", 0, 3)]
    full = E.bank_split(gd, farms, r_rem=10, p_rem=50, held=5000.0)[1]
    empty = E.bank_split(gd, farms, r_rem=10, p_rem=50, held=0.0)[1]
    assert empty - full == 5000.0  # the withdrawn bank deposits again; the full one stops
    # the rung under the verdict
    from bloonsim.decision import actions as A
    from bloonsim.decision.econ import BankLedger

    farm7 = NS(id=7, type_name="BananaFarm", p1=2, p2=3)
    bank = NS(id=64, type_name="BananaFarm", p1=0, p2=3)
    v = E.EconVerdict(tick=1100, round=13, best=w, values=[E.MoveValue(E.EconMove("hold", "hold"), 1.0),
                                                              E.MoveValue(w, 9000.0)], horizon_tick=3500,
                      sig=(13, ()))
    p = _econ_player(v, [farm7, bank])
    p.threat_reserve = None
    p._bank_ledger = BankLedger(balances={64: 4000.0}, caps={64: 5000.0}, since={64: 5}, round=13)
    obs = NS(tick=1100, round=13)
    ex = NS(responding=False, fix="", holding=False)
    assert A.econ_live(p, obs, ex)
    act = _act(p, 3000.0)
    assert A.farm_rung(p, obs, NS(line=None), act, ex) == "upgrade"
    assert [q.action for q in act.out] == [WithdrawBank(64), UpgradeTower(7, 1)]
    assert [q.kind for q in act.out] == ["withdraw", "upgrade"] and act.budget.free == 1300.0
    assert p._bank_ledger.balances[64] == 0.0
    assert any("econ: withdraw Bank#64 $4,000 (funds BananaFarm#7 2-4)" in o for o in p.orders)


def test_withdraw_at_any_time_candidate_and_its_rung():
    """Owner 2026-11-05 "able to withdraw at any time": 'withdraw:64+65:cash' exists whenever a bank holds a
    balance (no buy, no cap, no need); the rung emits the withdrawals alone."""
    from bloonsim.decision import actions as A
    from bloonsim.decision import econ as E
    from bloonsim.decision.econ import BankLedger
    from bloonsim.match.actions import WithdrawBank

    assert E.withdraw_cash_move({64: 0.0}) is None
    w = E.withdraw_cash_move({64: 1200.0, 65: 3000.0, 66: 0.0})
    assert w.key == "withdraw:65+64:cash" and w.cost == 0.0 and w.then == (WithdrawBank(64),)
    assert E.fork_plan(w, 100, 48) == ((148, WithdrawBank(65)), (148, WithdrawBank(64)))
    banks = [NS(id=64, type_name="BananaFarm", p1=0, p2=3), NS(id=65, type_name="BananaFarm", p1=2, p2=3)]
    v = E.EconVerdict(tick=1100, round=13, best=w, values=[E.MoveValue(E.EconMove("hold", "hold"), 1.0),
                                                              E.MoveValue(w, 9000.0)], horizon_tick=3500,
                      sig=(13, ()))
    p = _econ_player(v, banks)
    p.threat_reserve = None
    p._bank_ledger = BankLedger(balances={64: 1200.0, 65: 3000.0}, caps={64: 5000.0, 65: 5000.0},
                                since={64: 5, 65: 5}, round=13)
    obs = NS(tick=1100, round=13)
    ex = NS(responding=False, fix="", holding=False)
    act = _act(p, 100.0)
    assert A.farm_rung(p, obs, NS(line=None), act, ex) == "upgrade"
    assert [q.action for q in act.out] == [WithdrawBank(65), WithdrawBank(64)]
    assert p._bank_ledger.total() == 0.0
