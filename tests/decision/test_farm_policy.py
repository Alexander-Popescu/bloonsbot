"""[dec-farm-policy] The farm rules on E10 match 5 (``game_data/live_sessions/e10_match5``, ying_yang, a win at
round 21). The owner: "terrible confusing banana farm behavior the whole time. Why sell before profit is made? why
place two late game and not upgrade? like bruh if farming is the eco method do so early and confidently."

Match 5's farms: line step 0 placed farm #86 at t1440 (round 2, $1,100), step 1 took it to 1-0 at t2291 ($400);
the reaction policy sold it at t3419 (round 4, $1,200 back, $225 of bananas collected: net -$75) to fund three Sub
upgrades ($1,250): "rush on the field, cash 433 short of 1250: sell 1". Step 5 (t1 to 2-0) died with it; step 6
(the second farm) waited behind the failing targeting step 4 until round 20, then went down twice (t21624 and
t22282, the second because the step stayed open after the first stood), neither ever upgraded.

The rules (behaviour block ``farm``, pro.json): ``last_place_round`` 13 (the pros' p50 round of their last farm
placement), ``tier_before_next`` 2 (the pros' previous farm is at tier 2+ when the next goes down in 1,811 of 1,915
placements), ``sell_last`` (no eco sale while a non-economy tower the reaction does not buy for covers the cash the
purchases lack)."""

from __future__ import annotations

from pathlib import Path

import pytest

from bloonsim.match.config import Loadout, MatchConfig

LINE = (Path(__file__).resolve().parents[2] / "bloonsim" / "decision" / "plans" / "pro" / "ying_yang"
        / "BananaFarm+Bloonchipper+MonkeyAce.json")
US = ("BananaFarm", "Bloonchipper", "MonkeyAce", "MonkeySub")
THEM = ("Bloonchipper", "MonkeyApprentice", "SuperMonkey", "NinjaMonkey")
#: match 5's decision rows: the Sub at 168.0,78.5, farm #86 at 162.1,188.8, the round-20 farm at 89.4,199.9
SUB = (168.0, 78.5)
FARM = (162.1, 188.8)


def _state(gd, cash, *, round_=4, lives=150, towers=()):
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    cfg = MatchConfig(map_name="ying_yang", loadouts=(Loadout(US), Loadout(THEM)), seed=1, sandbox=True)
    sc = Scenario(config=cfg, round=round_, time_into_round=0.0,
                  players=(PlayerSpec(cash=cash, income=262.0, lives=lives, towers=tuple(towers)),
                           PlayerSpec(cash=900.0, income=250.0, lives=150)),
                  natural_waves="none", trust_positions=True)
    return build_state(sc, gd)


def _sells(acts):
    return [a for a in acts if type(a).__name__ == "SellTower"]


def _armed(gd, ms, cash, **cfg_kw):
    from bloonsim.decision.reactions import ReactionConfig, ReactionPolicy, ReactionView, Trigger, reaction_catalogue

    cfg = ReactionConfig(delay_ticks=0, sell_rush_only=True, farm_sell_last=True, **cfg_kw)
    r = next(x for x in reaction_catalogue(ms, gd, 0, cfg) if x.kind == "sell_buy")
    pol = ReactionPolicy(gd, 0, cfg)
    t0 = int(ms.tick)
    pol.arm((r,), t0, Trigger("rbe", 60.0))
    assert pol.decide(ReactionView(tick=t0, lives=150, cash=cash)) == []
    return pol, r, t0


@pytest.mark.needs_game_data
def test_match5_t3419_sale_is_the_last_resort_under_the_rule(gd):
    """t3419 (round 4, $433, RedGroup1 waves on our track): the only non-economy tower is the Sub the sale upgrades,
    so no other sale covers the $817 the upgrades lack: under the rule (rush on the field + cash short + no
    non-economy sale covers it) the farm sale still goes with the forecast unknown (a fork's policy); the live
    arming's forecast stops it (dec-farm-2: test_match5_t3419_no_sale_for_a_5_life_leak)."""
    from bloonsim.decision.reactions import ReactionView
    from bloonsim.match.scenario import TowerSpec

    ms = _state(gd, 433.0, towers=(TowerSpec("MonkeySub", *SUB, upgrade_seq=(0,)),
                                   TowerSpec("BananaFarm", *FARM, upgrade_seq=(0,))))
    pol, r, t0 = _armed(gd, ms, 433.0)
    assert r.other_cover == 0.0  # the Sub is the purchase, not a sale
    acts = pol.decide(ReactionView(tick=t0 + 6, lives=150, started=[120], names=["RedGroup1"], cash=433.0))
    assert len(_sells(acts)) == 1


@pytest.mark.needs_game_data
def test_a_non_economy_sale_that_covers_the_shortfall_keeps_the_farm(gd):
    """The same rush and cash with a gate reaction whose shortfall one untouched attack tower covers: no farm sale,
    the purchases go out as the cash allows."""
    from dataclasses import replace

    from bloonsim.decision.reactions import ReactionView
    from bloonsim.match.scenario import TowerSpec

    ms = _state(gd, 433.0, towers=(TowerSpec("MonkeySub", *SUB, upgrade_seq=(0,)),
                                   TowerSpec("BananaFarm", *FARM, upgrade_seq=(0,))))
    pol, r, t0 = _armed(gd, ms, 433.0)
    r2 = replace(r, other_cover=float(r.buy_cost))
    pol.arm((r2,), t0, pol.trigger)
    acts = pol.decide(ReactionView(tick=t0 + 6, lives=150, started=[120], names=["RedGroup1"], cash=433.0))
    assert _sells(acts) == []
    assert any(type(a).__name__ == "UpgradeTower" for a in acts)
    assert any("non-economy sale" in str(x) for x in pol.log)


def _t3419(gd, **cfg_kw):
    from bloonsim.match.scenario import TowerSpec

    ms = _state(gd, 433.0, towers=(TowerSpec("MonkeySub", *SUB, upgrade_seq=(0,)),
                                   TowerSpec("BananaFarm", *FARM, upgrade_seq=(0,))))
    return ms, _armed(gd, ms, 433.0, **cfg_kw)


def _fire(pol, r, t0, loss, lethal, collected=None):
    from bloonsim.decision.reactions import ReactionView

    pol.arm((r,), t0, pol.trigger, loss=loss, lethal=lethal)
    if collected:
        pol.collected.update(collected)
    return pol.decide(ReactionView(tick=t0 + 6, lives=150, started=[120], names=["RedGroup1"], cash=433.0))


@pytest.mark.needs_game_data
def test_match5_t3419_no_sale_for_a_5_life_leak(gd):
    """[dec-farm-2] t3419: the no-fix forecast loses 5 of 150 lives (< react.sell_min_loss 25, not lethal): no
    sale, the upgrades go out from the $433 on hand, the leak is accepted."""
    ms, (pol, r, t0) = _t3419(gd, sell_min_loss=25.0, farm_sell_before_payback=False)
    acts = _fire(pol, r, t0, 5.0, False)
    assert _sells(acts) == []
    ups = [a for a in acts if type(a).__name__ == "UpgradeTower"]
    assert ups and r.buy_min <= 433.0
    assert any("leak 5 lives < 25: no sale" in str(x) for x in pol.log)


@pytest.mark.needs_game_data
def test_farm_not_paid_back_is_kept_unless_lethal(gd):
    """[dec-farm-2] A 40-life forecast (above the threshold, not lethal): the 1-0 farm ($1,500 spent, $1,200 sell +
    $225 bananas) is not paid back: kept. Lethal: sold. Paid back (bananas $300): sold."""
    for loss, lethal, bananas, sold in ((40.0, False, 225.0, 0), (150.0, True, 225.0, 1), (40.0, False, 300.0, 1)):
        ms, (pol, r, t0) = _t3419(gd, sell_min_loss=25.0, farm_sell_before_payback=False)
        farm = next(tid for tid, _ in r.sell_values)
        assert dict(r.eco_spent)[farm] == pytest.approx(1500.0, abs=1.0)
        acts = _fire(pol, r, t0, loss, lethal, {farm: bananas})
        assert len(_sells(acts)) == sold, (loss, lethal, bananas)


def _obs(gd, ms):
    from bloonsim.match.match import Match

    return Match.from_state(ms, gd).observe(0)


@pytest.mark.needs_game_data
def test_m6_t1583_threat_fork_dead_without_the_scan_sells_nothing(gd):
    """[t7-farm] E10 match 6 t1583: the threat fork armed the sale as lethal (6xBlueSpaced1: dead), the scan said 88
    of 148 and found no holding purchase: no sale (the farm kept). The scan's holding purchase within the cash: no
    sale. The scan forecasting death: the sale goes, funding only the holding purchase."""
    for scan, hold, sold in (((88.0, False), None, 0), ((30.0, False), None, 0), ((88.0, False), 140.0, 0),
                             ((148.0, True), None, 1), ((148.0, True), 600.0, 1)):
        ms, (pol, r, t0) = _t3419(gd, sell_min_loss=25.0, farm_sell_before_payback=False, sale_confirm=True)
        pol.scan_forecast, pol.scan_hold_cost = scan, hold
        acts = _fire(pol, r, t0, 150.0, True)
        assert len(_sells(acts)) == sold, (scan, hold)
        if not sold:
            assert any("no sale" in str(x) for x in pol.log) or any(type(a).__name__ == "UpgradeTower" for a in acts)


