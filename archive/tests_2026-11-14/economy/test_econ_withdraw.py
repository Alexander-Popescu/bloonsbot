"""econ.withdraw: the bot withdraws its own banks (e10_match15: his cash-out 6,540 -> 44,883 at r30; ours stopped
at the cap). The ledger (a lower bound of our balances) and the withdraw candidates (econ.py). No forks."""

from __future__ import annotations

import math


def _gd():
    from bloonsim.data.gamedata import load_game_data

    return load_game_data()


def test_ledger_counts_full_rounds_interest_first_and_stops_at_the_cap():
    from bloonsim.economy import ledger as E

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


def test_planner_withdraw_candidate():
    """Farm #7's x-4 ($5,700) with $3,000 free and Bank #64 holding $4,000: the candidate 'withdraw:64:farm:up:7:1'
    (net $1,700) withdraws then buys at the same fork tick. A full bank held at H is worth no further deposits."""
    from bloonsim.economy import ledger as E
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


def test_withdraw_at_any_time_candidate():
    """Owner 2026-11-05 "able to withdraw at any time": 'withdraw:64+65:cash' exists whenever a bank holds a
    balance (no buy, no cap, no need)."""
    from bloonsim.economy import ledger as E
    from bloonsim.match.actions import WithdrawBank

    assert E.withdraw_cash_move({64: 0.0}) is None
    w = E.withdraw_cash_move({64: 1200.0, 65: 3000.0, 66: 0.0})
    assert w.key == "withdraw:65+64:cash" and w.cost == 0.0 and w.then == (WithdrawBank(64),)
    assert E.fork_plan(w, 100, 48) == ((148, WithdrawBank(65)), (148, WithdrawBank(64)))
