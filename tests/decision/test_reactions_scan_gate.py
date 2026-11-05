"""[react-scan-gate / react-cash-bound] E10 match 10b fixes 3 and 9. $10,150 of reaction purchases went out on his
eco sends ("react trigger class=Black rbe=33 leak=False" on BlueSpaced1 x5 + BlackSpaced1 at r7 while the scan said
"loses 0 of 150"); 11 upgrades were refused insufficient_cash ($1,600-$4,000 tiers asked with $14-$141 cash).
``ReactionConfig.scan_gated``: a reaction buys only while the scan's latest forecast fails or a life was lost since
the arming; ``ReactionConfig.cash_bound``: the purchases are cut to what cash + one payout covers."""

from __future__ import annotations

import pytest

from bloonsim.decision.reactions import Reaction, ReactionConfig, ReactionPolicy, ReactionView, send_rbe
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


def _t14703(gd, *, his_sends=()):
    """e10_match11 t14703: armed Ace 0-1 + Chipper 1-0 x2 ($700) and a targeting change; cash $2,900; the scan's
    forecast held (5 of 147); then 3 lives lost to the natural round 13."""
    up1, up2, up3 = UpgradeTower(5, 1), UpgradeTower(94, 0), UpgradeTower(4066, 0)
    p = ReactionPolicy(gd, 1, ReactionConfig(scan_gated=True, cash_bound=True, delay_ticks=0, min_rbe=60.0))
    p.arm([Reaction("target:4066", "target", (SetTargeting(4066, "First"),), 0.0),
           Reaction("up1", "upgrades", (up1, up2, up3), 1.0, cost=700.0, cash_need=200.0,
                    prices=(200.0, 250.0, 250.0))], 14600)
    p.scan_forecast, p.scan_tick, p.scan_max_loss, p.scan_stale_ticks = (5.0, False), 14679, 10.0, 600
    p.income = 712.0
    assert p.decide(ReactionView(tick=14679, lives=150, cash=2900.0)) == []
    names = tuple(his_sends)
    out = p.decide(ReactionView(tick=14703, lives=147, started=tuple(send_rbe(gd, n) for n in names), names=names,
                                cash=2900.0))
    return p, out, (up1, up2, up3)


def test_t14703_natural_leak_with_no_send_of_his_arms_targeting_only(gd):
    p, out, ups = _t14703(gd)
    assert out == [SetTargeting(4066, "First")]
    assert p.eco_only and p.scan_request == (14703, 3)
    assert any("natural leak 3 lives, no send of his: targeting only" in e.what for e in p.log)
    # the next decisions (no more leak, a life lost since the arming): still no purchase from the reaction
    assert p.decide(ReactionView(tick=14709, lives=147, cash=2900.0)) == []
    assert p.decide(ReactionView(tick=14715, lives=146, cash=2900.0)) == []
    assert p.scan_request == (14715, 1)
    assert not any(i.action in ups for i in p.waiting + p.queue)


def test_t14703_with_his_pink_groups_on_the_field_buys_as_before(gd):
    p, out, ups = _t14703(gd, his_sends=("PinkGroup1",) * 20)
    assert SetTargeting(4066, "First") in out and ups[0] in out
    assert p.scan_request is None


def test_a_natural_leak_launches_the_scan_search_and_logs_the_rule():
    from types import SimpleNamespace as NS

    from bloonsim.decision.player import SearchPlayer

    launched = []
    cur = NS(error="", failing=True, lost=15, lives=147, tick=14703, leak_tick=14790, death_tick=None)
    p = NS(_scan=cur, _scan_on=lambda: True, _scan_busy=False, _need=None, _scan_sig=("sig",),
           _scan_waiting=lambda sig: [], _own_cash=lambda obs: 2900.0, _scan_param=lambda k, d=None: d,
           _scan_search_sig=None, _scan_verdict_text=lambda: "no search yet", orders=[], spend_stats={})

    def launch(obs, c, cash):
        launched.append((c, cash))
        p._scan_busy = True

    p._scan_launch = launch
    obs = NS(tick=14703, round=13)
    SearchPlayer._react_natural_leak(p, obs, 3)
    assert launched == [(cur, 2900.0)]
    assert p.orders == ["t14703 r13 react.scan_gated: react: natural leak 3 lives, no send of his: targeting only, "
                        "scan search launched"]
    assert p.spend_stats["react.scan_gated"] == 1
    SearchPlayer._react_natural_leak(p, obs, 1)  # already searching: not launched again
    assert len(launched) == 1 and p.orders[-1].endswith("scan search running")
    # the reaction's deadline: the forecast's first lost life
    assert SearchPlayer._react_deadline_tick(p, obs) == 14790
    cur.leak_tick = None
    assert SearchPlayer._react_deadline_tick(p, obs) is None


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
