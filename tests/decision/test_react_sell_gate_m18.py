"""[react-sell-fund] e10_match18_ceramic r16 t17194: the reaction sell gate sold a second farm ("rush on the field, cash
552 short of 4000: sell 2") for a $3,800 Chipper tier that cash + every sale could never reach (never bought), and
re-issued the scan fix's SellTower(518) (refused no_such_tower; the r13 twin t13769 SellTower(634)/(131)). A sale now
goes out only when cash + the candidate sales reach the purchase it funds (else the ladder's longest reachable prefix,
else no sale), and never for a tower the scan's fix sells or one no longer on our board."""

from __future__ import annotations

import pytest


def _reaction(sells, prices):
    from bloonsim.decision.reactions import Reaction
    from bloonsim.match.actions import SellTower, UpgradeTower

    ups = tuple(UpgradeTower(2714, 1) for _ in prices)
    sv = tuple((int(t), float(v)) for t, v in sells)
    return Reaction(key="sell_buy", kind="sell_buy", actions=tuple(SellTower(t) for t, _ in sells) + ups, price=1.0,
                    cash_need=max(0.0, prices[0] - sum(v for _, v in sv)), sell_values=sv,
                    buy_cost=float(sum(prices)), buy_min=float(prices[0]), prices=tuple(float(p) for p in prices))


def _policy(gd, **kw):
    from bloonsim.decision.reactions import ReactionConfig, ReactionPolicy

    pol = ReactionPolicy(gd, 0, ReactionConfig(delay_ticks=0, sell_rush_only=True, **kw))
    pol.rush_on_field = lambda: True  # the rush is on our field (the gate's precondition)
    return pol


def _sold(acts):
    return [int(a.tower_id) for a in acts if type(a).__name__ == "SellTower"]


@pytest.mark.needs_game_data
def test_t17194_unfundable_purchase_sells_nothing(gd):
    pol = _policy(gd)
    acts, _, why = pol.gated(_reaction([(5007, 650.0), (3371, 700.0)], [3800.0]), 552.0)
    assert _sold(acts) == []
    assert why == "rush on the field, cash 552 + sales 1350 < 3800: no sale (the purchase cannot be funded)"
    # the ladder's cheap first tier ($200) is reachable: the sale is sized for it, and the cash alone covers it
    acts, need, why = pol.gated(_reaction([(5007, 650.0), (3371, 700.0)], [200.0, 3800.0]), 552.0)
    assert _sold(acts) == [] and need == 200.0
    assert why.startswith("cash 552 covers 200: no sale") and "sized for the first 1 purchases $200" in why


@pytest.mark.needs_game_data
def test_one_sale_funds_the_purchase(gd):
    pol = _policy(gd)
    acts, need, why = pol.gated(_reaction([(5007, 650.0), (3371, 700.0)], [1000.0]), 552.0)
    assert _sold(acts) == [5007]  # the cheapest farm alone: 552 + 650 >= 1000
    assert why == "rush on the field, cash 552 short of 1000: sell 1" and need == 350.0


@pytest.mark.needs_game_data
def test_scan_fix_sale_and_gone_tower_not_sold_again(gd):
    from bloonsim.decision.reactions import ReactionView, Trigger
    from bloonsim.match.actions import SellTower, UpgradeTower

    pol = _policy(gd)
    del pol.rush_on_field  # the real window / trigger
    r = _reaction([(518, 700.0), (5007, 650.0), (3371, 700.0)], [1000.0])
    pol.arm((r,), 100, Trigger("rbe", 60.0))
    assert pol.decide(ReactionView(tick=100, lives=29, cash=552.0)) == []
    pol.scan_hold_actions = (SellTower(518), UpgradeTower(2714, 0))  # the fix sold 518 at t17170
    acts = pol.decide(ReactionView(tick=106, lives=29, started=[120], names=["BlueSpaced1"], cash=552.0,
                                   towers=frozenset({2714, 3371, 5007})))
    assert 518 not in _sold(acts)
    assert _sold(acts) == [5007]
    assert any("scan hold: SellTower(518) sold already: not issued again" in e.what for e in pol.log)
    assert any("sell gate sell_buy: 1 sold already or not on the board (518): not sold again" in e.what
               for e in pol.log)


@pytest.mark.needs_game_data
def test_not_lethal_gate_still_blocks(gd):
    pol = _policy(gd, sale_confirm=True)
    pol.scan_forecast = (8.0, False)
    acts, _, why = pol.gated(_reaction([(5007, 650.0), (3371, 700.0)], [1000.0]), 552.0)
    assert _sold(acts) == []
    assert why == "scan forecast 8 lives, not lethal (<= 40): no sale"
