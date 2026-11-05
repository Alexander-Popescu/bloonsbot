"""[react-scan-gate / react-cash-bound] E10 match 10b fixes 3 and 9. $10,150 of reaction purchases went out on his
eco sends ("react trigger class=Black rbe=33 leak=False" on BlueSpaced1 x5 + BlackSpaced1 at r7 while the scan said
"loses 0 of 150"); 11 upgrades were refused insufficient_cash ($1,600-$4,000 tiers asked with $14-$141 cash).
``ReactionConfig.scan_gated``: a reaction buys only while the scan's latest forecast fails or a life was lost since
the arming; ``ReactionConfig.cash_bound``: the purchases are cut to what cash + one payout covers."""

from __future__ import annotations

import pytest

from bloonsim.decision.reactions import Reaction, ReactionConfig, ReactionPolicy, ReactionView
from bloonsim.match.actions import SetTargeting, UpgradeTower

pytestmark = pytest.mark.needs_game_data

TGT = SetTargeting(1, "Strong")
UP = UpgradeTower(2, 0)
STREAM = ("BlackSpaced1", "BlueSpaced1")


def _policy(gd, forecast=None, scan_tick=0, **kw) -> ReactionPolicy:
    p = ReactionPolicy(gd, 1, ReactionConfig(scan_gated=True, cash_bound=True, delay_ticks=0, min_rbe=30.0, **kw))
    p.arm([Reaction("target:1", "target", (TGT,), 0.0), Reaction("up:2", "upgrades", (UP,), 1.0, cost=300.0,
                                                                  cash_need=300.0, prices=(300.0,))], 0)
    # the fake scan feed (player._farm_scan_feed): (lives lost, dies) at scan_tick, max_loss 10, stale after 600
    p.scan_forecast, p.scan_tick, p.scan_max_loss, p.scan_stale_ticks = forecast, scan_tick, 10.0, 600
    return p


def _stream(p, tick=10, lives=150, cash=1000.0):
    return p.decide(ReactionView(tick=tick, lives=lives, started=(33, 10), names=STREAM, cash=cash))


def test_a_spaced_black_stream_with_a_holding_forecast_arms_targeting_only(gd):
    p = _policy(gd, forecast=(0.0, False))
    assert _stream(p) == [TGT]
    assert p.eco_only and "up:2" not in p.fired_keys
    assert any("scan holds" in e.what for e in p.log)
    assert p.decide(ReactionView(tick=20, lives=150, cash=1000.0)) == []


def test_the_same_stream_with_a_failing_forecast_buys(gd):
    p = _policy(gd, forecast=(25.0, False))
    assert _stream(p) == [TGT, UP]


def test_a_forecast_failing_later_in_the_arming_buys_then(gd):
    p = _policy(gd, forecast=(0.0, False))
    assert _stream(p) == [TGT]
    p.scan_forecast, p.scan_tick = (0.0, True), 15
    assert p.decide(ReactionView(tick=20, lives=150, cash=1000.0)) == [UP]


def test_a_stale_forecast_is_unknown_and_never_blocks(gd):
    p = _policy(gd, forecast=(0.0, False), scan_tick=-1000)
    assert _stream(p) == [TGT, UP]


def test_a_leak_buys(gd):
    p = _policy(gd, forecast=(0.0, False))
    assert _stream(p) == [TGT]
    assert p.decide(ReactionView(tick=20, lives=149, cash=1000.0)) == [UP]


def test_the_plan_with_141_cash_never_asks_a_1600_tier(gd):
    p = ReactionPolicy(gd, 1, ReactionConfig(cash_bound=True, delay_ticks=0, min_rbe=30.0, sell_rush_only=True))
    a1, a2 = UpgradeTower(2, 0), UpgradeTower(3, 1)
    # a sell_buy planned with the farm's sale: $100 + $1,600; no rush on the field (an eco trigger), so no sale
    r = Reaction("sell_buy", "sell_buy", (a1, a2), 50.0, cash_need=0.0, sell_values=((9, 2000.0),),
                 buy_cost=1700.0, buy_min=100.0, prices=(100.0, 1600.0))
    p.arm([r], 0)
    p.income = 0.0
    assert p.decide(ReactionView(tick=5, lives=150, cash=141.0)) == []
    out = p.decide(ReactionView(tick=10, lives=149, cash=141.0))  # a leak triggers; no rush on the field: no sale
    assert a1 in out and a2 not in out
    assert any("cash bound" in e.what for e in p.log)
    assert all(not (i.action == a2) for i in p.queue)


def test_a_purchase_above_the_cash_waits_and_a_posted_one_is_not_reissued(gd):
    p = ReactionPolicy(gd, 1, ReactionConfig(cash_bound=True, delay_ticks=0, min_rbe=30.0))
    a = UpgradeTower(2, 0)
    p.arm([Reaction("upgrades", "upgrades", (a, a), 1.0, cash_need=100.0, prices=(100.0, 200.0))], 0)
    p.income = 400.0  # one payout lets the plan keep the $200 tier; the cash does not cover it yet
    assert p.decide(ReactionView(tick=5, lives=150, cash=150.0)) == []
    assert p.decide(ReactionView(tick=10, lives=149, cash=150.0)) == [a]
    # the $200 tier: cash now covers it but the same upgrade is posted and not answered: it waits for that answer
    assert p.decide(ReactionView(tick=20, lives=149, cash=500.0)) == []
    assert p.decide(ReactionView(tick=30, lives=149, cash=500.0, results=((a, True, None),))) == [a]
