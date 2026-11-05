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


@pytest.mark.needs_game_data
def test_pro_behaviour_sets_the_sale_rules(gd):
    ms = _state(gd, 1150.0, round_=1, towers=())
    p = _line_player(gd, ms)
    assert p.reactions.cfg.sell_min_loss == 25.0 and p.reactions.cfg.farm_sell_before_payback is False


@pytest.mark.needs_game_data
def test_match5_step6_binds_to_the_placed_farm_and_fires_once(gd):
    """[dec-farm-2] Match 5 round 20: step 6 (place farm t4) issued, no result before the pending timeout, the farm
    stands 3 px from the issued spot: the step binds to it, is done, and does not reopen (was a second farm at
    t22282)."""
    from bloonsim.match.actions import PlaceTower
    from bloonsim.match.scenario import TowerSpec
    from bloonsim.players.scripted import PENDING_TIMEOUT_TICKS, _Pending

    second = (89.4, 199.9)
    ms = _state(gd, 3000.0, round_=6, towers=(TowerSpec("BananaFarm", *FARM, upgrade_seq=(0, 0)),
                                             TowerSpec("BananaFarm", *second, upgrade_seq=())))
    p = _line_player(gd, ms)
    for i in range(6):
        p._step_done[i] = True
    obs = _obs(gd, ms)
    s6 = p.cfg.build[6]
    assert s6.kind == "place" and s6.tower == "BananaFarm"
    first = next(t for t in obs.my_board.towers if abs(t.x - FARM[0]) < 1.0)
    p._refs[p.cfg.build[0].ref] = first.id
    issue = int(obs.tick) - PENDING_TIMEOUT_TICKS - 100
    p._pending.append(_Pending(PlaceTower("BananaFarm", second[0] + 3.0, second[1]), issue, "place", cost=1100.0,
                               step=6, ref=s6.ref))
    p._tower_seen = {first.id: issue - 1}
    p._ingest(obs)
    assert not any(x.kind == "place" for x in p._pending)  # timed out, as live
    two = next(t for t in obs.my_board.towers if t.id != first.id)
    assert p._refs[s6.ref] == two.id and p._step_done[6]
    i, _, _ = p._line_open(obs)
    assert i != 6
    p._ingest(obs)
    assert p._step_done[6] and p._line_open(obs)[0] != 6


def _line_player(gd, ms, behaviour="pro"):
    from bloonsim.decision.config import preset
    from bloonsim.decision.lines import load_line
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.match.match import match_info

    p = SearchPlayer(preset(f"default,behaviour={behaviour}"), gd=gd)
    p.set_line(load_line(LINE))
    p.reset(match_info(ms, gd, 0))
    p.model = None
    return p


def _obs(gd, ms):
    from bloonsim.match.match import Match

    return Match.from_state(ms, gd).observe(0)


@pytest.mark.needs_game_data
def test_match5_round20_farm_step_is_skipped(gd):
    """Round 20 with step 6 (the second farm) next: past farm.last_place_round 13 it is skipped, no farm placed
    (match 5 placed two at t21624 / t22282 and never upgraded them). Two farms stand (farm.min_farms 2, E10 match
    9b: the last round is no skip while fewer eco towers stand)."""
    from bloonsim.match.scenario import TowerSpec

    ms = _state(gd, 2022.0, round_=20, lives=30, towers=(TowerSpec("BananaFarm", *FARM, upgrade_seq=(0, 0)),
                                                        TowerSpec("BananaFarm", 89.4, 199.9, upgrade_seq=(0, 0))))
    p = _line_player(gd, ms)
    for i in range(6):
        p._step_done[i] = True
    i, open_, _ = p._line_open(_obs(gd, ms))
    assert i is None and p._step_skipped[6]


@pytest.mark.needs_game_data
def test_farm_step_waits_for_the_standing_farm_to_reach_tier_2(gd):
    """Round 6, step 6 next, farm #1 still 1-0 (its line step 5 lost): the second farm waits; at 2-0 it goes."""
    from bloonsim.match.scenario import TowerSpec

    for seq, want in (((0,), False), ((0, 0), True)):
        ms = _state(gd, 1500.0, round_=6, towers=(TowerSpec("BananaFarm", *FARM, upgrade_seq=seq),))
        p = _line_player(gd, ms)
        for i in range(6):
            p._step_done[i] = True
        i, open_, _ = p._line_open(_obs(gd, ms))
        assert i == 6 and open_ is want and not p._step_skipped[6]


@pytest.mark.needs_game_data
def test_line_early_farm_step_still_goes(gd):
    """Round 1: on an empty board the first farm waits behind a defence only when the survival scan fails ([E10
    match 11]: no forecast yet in rounds <= 2, or a holding one, opens step 0; tests/decision/test_farm_round1.py);
    with one attack tower standing, step 0 (the first farm) is open."""
    from bloonsim.decision.vulnfinder import FieldScan
    from bloonsim.match.scenario import TowerSpec

    ms = _state(gd, 1150.0, round_=1, towers=())
    p = _line_player(gd, ms)
    assert p._line_open(_obs(gd, ms))[:2] == (0, True)
    p._scan = FieldScan(tick=0, lives=150, lost=30, dead=False, death_tick=None, leak_tick=None, horizon=1200,
                        max_loss=20)
    i, open_, _ = p._line_open(_obs(gd, ms))
    assert i != 0 and p.cfg.build[i].kind == "place" and p.cfg.build[i].tower != "BananaFarm"
    ms = _state(gd, 1150.0, round_=1, towers=(TowerSpec("MonkeySub", *SUB, upgrade_seq=()),))
    p = _line_player(gd, ms)
    i, open_, _ = p._line_open(_obs(gd, ms))
    assert (i, open_) == (0, True)
    assert p.reactions is not None and p.reactions.cfg.farm_sell_last and p.reactions.cfg.sale_confirm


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


@pytest.mark.needs_game_data
def test_sold_farm_steps_reopen_within_the_window_and_drop_after(gd):
    """[t7-farm] The farm t0 sold in round 2 (match 6): its place step re-opens (round <= farm.last_place_round)
    and its upgrade steps wait for the new farm instead of staying the open step on a dead ref; in round 15 the
    upgrade steps on the dead ref are dropped and the line goes on."""
    from bloonsim.match.scenario import TowerSpec

    ms = _state(gd, 900.0, round_=2, towers=(TowerSpec("MonkeySub", *SUB, upgrade_seq=()),))
    p = _line_player(gd, ms)
    ref = p.cfg.build[0].ref
    p._step_done[0] = True
    p._dead_refs[ref] = True
    i, open_, _ = p._line_open(_obs(gd, ms))
    assert i == 0 and not p._dead_refs.get(ref) and not p._step_done[0]
    ms = _state(gd, 900.0, round_=15, towers=(TowerSpec("MonkeySub", *SUB, upgrade_seq=()),))
    p = _line_player(gd, ms)
    p._step_done[0] = True
    p._dead_refs[ref] = True
    i, _, _ = p._line_open(_obs(gd, ms))
    ups = [j for j, s in enumerate(p.cfg.build) if s.ref == ref and s.kind == "upgrade"]
    assert ups and all(p._step_skipped[j] for j in ups) and i not in ups
