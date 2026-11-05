"""[E10 match 16] Farm #1 first against every purchase path (game_data/live_sessions/e10_match16_ceramic, riverside,
slot 0, line pro_riverside_BananaFarm+Bloonchipper+MonkeyAce: step 0 place Ace from round 1, the farm step from
round 3). Real SearchPlayer, planted positions, no forks.

(a) t743 r1, cash 1,150, empty board: the planner's verdict 'hold' came from a think launched at cash 900 (the farm
unaffordable); ``_farm1_wait`` opened the line on "affordable", the farm rung (the planner's stale hold) bought
nothing and the line step bought the Ace. The farm came at t4700 (round 4).
(b) t1892 r2, cash 1,050, the Ace standing: the threat reserve plan:2 (Bloonchipper $600, state ``react``) was
bought on a rush event of 3 BlueSpaced1 ($75) while the scan of the real field held (8 of 150 lives, tolerance 10)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from bloonsim.match.config import Loadout, MatchConfig

LINE = (Path(__file__).resolve().parents[2] / "bloonsim" / "decision" / "plans" / "pro" / "riverside"
        / "BananaFarm+Bloonchipper+MonkeyAce.json")
US = ("BananaFarm", "Bloonchipper", "MonkeyAce", "MonkeySub")
THEM = ("Bloonchipper", "MonkeyApprentice", "SuperMonkey", "NinjaMonkey")
ACE_AT = (143.76, 102.31)


def _state(gd, cash, round_, towers=()):
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state

    cfg = MatchConfig(map_name="riverside", loadouts=(Loadout(US), Loadout(THEM)), seed=1, sandbox=True)
    mine = tuple(TowerSpec(t, x, y) for t, x, y in towers)
    sc = Scenario(config=cfg, round=round_, time_into_round=0.0,
                  players=(PlayerSpec(cash=cash, income=250.0, lives=150, towers=mine),
                           PlayerSpec(cash=900.0, income=250.0, lives=150)),
                  natural_waves="none", trust_positions=True)
    return build_state(sc, gd)


def _player(gd, ms):
    from bloonsim.decision.config import preset
    from bloonsim.decision.lines import load_line
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.match.match import match_info

    p = SearchPlayer(preset("default,behaviour=pro"), gd=gd)
    p.set_line(load_line(LINE))
    p.reset(match_info(ms, gd, 0))
    p.model = None
    return p


def _obs(gd, ms):
    from bloonsim.match.match import Match

    return Match.from_state(ms, gd).observe(0)


def _scan(tick, lost, max_loss):
    from bloonsim.decision.vulnfinder import FieldScan

    return FieldScan(tick=tick, lives=150, lost=lost, dead=False, death_tick=None, leak_tick=None, horizon=1200,
                     max_loss=max_loss)


def _hold_verdict(tick):
    """The planner's verdict of the t392 think (cash 900, the farm unaffordable at launch): 'hold'."""
    from bloonsim.decision import econ as E

    hold = E.EconMove("hold", "hold")
    vals = [E.MoveValue(hold, 12833.0), E.MoveValue(E.EconMove("eco", "eco"), 12000.0)]
    return E.EconVerdict(tick=tick, round=1, best=hold, values=vals, horizon_tick=2990, sig=(1, ()),
                         rate_ours=250.0, rate_his=250.0, eco_send="RedGroup1", eco_quota=0)


def _act(p, cash):
    from bloonsim.decision import actions
    from bloonsim.players.scripted import _Budget

    return actions.Actuation(p, _Budget(cash), [])


EX = NS(responding=False, fix="", holding=False)


@pytest.mark.needs_game_data
def test_m16_t743_stale_hold_verdict_buys_the_farm_not_the_ace(gd, monkeypatch):
    from bloonsim.decision import actions

    ms = _state(gd, 1150.0, 1)
    p = _player(gd, ms)
    obs = _obs(gd, ms)
    farm = float(p.knowledge.place_cost("BananaFarm"))
    ace = float(p.knowledge.place_cost("MonkeyAce"))
    assert ace <= 1150.0 and farm <= 1150.0 and p.cfg.build[0].tower == "MonkeyAce"
    p._scan = _scan(int(obs.tick), 1, 20)
    p._econ = _hold_verdict(int(obs.tick) - 243)
    monkeypatch.setattr(actions, "econ_live", lambda *a, **k: True)  # the planner's stale 'hold' governs the rung
    assert p._farm1_wanted(obs) == ("BananaFarm", farm)
    i, open_, _ = p._line_open(obs)
    assert p.cfg.build[i].tower == "MonkeyAce" and open_ is False  # the Ace step waits, affordable or not
    # the line step, were it open: waits while farm #1 is wanted, whatever the planner says
    ace_line = NS(open=True, step_kind="place", tower="MonkeyAce", key="line:0:place:MonkeyAce")
    assert actions.econ_line_waits(p, obs, NS(line=ace_line))
    line = p._line_candidate(obs)
    act = _act(p, 1150.0)
    assert actions.econ_rung(p, obs, NS(line=line), _act(p, 1150.0)) == ""  # the bug: the hold buys nothing
    got = actions.farm_rung(p, obs, NS(line=line), act, EX)
    assert got == "place" and [q.action.tower for q in act.out] == ["BananaFarm"]
    assert p._farm1_bought == int(obs.tick) and not any(h.reason == "econ" for h in act.holds)
    if line is not None and not actions.econ_line_waits(p, obs, NS(line=line)):
        act.emit(obs, line)
    assert [q.action.tower for q in act.out] == ["BananaFarm"]  # no Ace
    assert any("farm.first: farm #1 bought over the planner's 'hold'" in o for o in p.orders)
    assert any("farm.first_wanted: BananaFarm #1" in o for o in p.orders)


@pytest.mark.needs_game_data
def test_m16_t743_no_planner_verdict_farm_rung_buys_the_farm(gd):
    from bloonsim.decision import actions

    ms = _state(gd, 1150.0, 1)
    p = _player(gd, ms)
    obs = _obs(gd, ms)
    p._scan = _scan(int(obs.tick), 1, 20)
    p._econ = None
    act = _act(p, 1150.0)
    assert actions.farm_rung(p, obs, NS(line=p._line_candidate(obs)), act, EX) == "place"
    assert [q.action.tower for q in act.out] == ["BananaFarm"]


def _need(p, obs, state):
    from bloonsim.decision.actions import FixNeed
    from bloonsim.decision.search import DefenceCandidate
    from bloonsim.match.actions import PlaceTower

    cand = DefenceCandidate(actions=(PlaceTower("Bloonchipper", 63.45, 98.69),), cost=600.0, label="plan:2")
    t = int(obs.tick)
    return FixNeed(cand=cand, created=t - 121, expires=t + 1200, needed_by=t + 1200, source="threat",
                   plans=("15xBlueSpaced1|allout",), state=state)


def _ace_position(gd, cash=1050.0):
    ms = _state(gd, cash, 2, towers=(("MonkeyAce",) + ACE_AT,))
    p = _player(gd, ms)
    obs = _obs(gd, ms)
    assert "MonkeyAce" in [t.type_name for t in p._my_towers(obs)]
    return p, obs


@pytest.mark.needs_game_data
def test_m16_t1892_rush_event_keeps_the_threat_reserve_while_the_scan_holds(gd):
    from bloonsim.decision.threats import ThreatReserve

    p, obs = _ace_position(gd)
    p._scan = _scan(int(obs.tick), 8, 10)
    p._need = _need(p, obs, "react")
    p.threat_reserve = ThreatReserve(amount=600.0, plan="15xBlueSpaced1|allout", family="react", round_=2,
                                     defence="plan:2")
    p._rush_event_need(obs)  # 3 BlueSpaced1 ($75) on the field
    assert p._need.state == "react"
    assert not any("fix react plan:2" in o for o in p.orders)
    assert [o for o in p.orders if "threat buy" in o] == [
        f"t{int(obs.tick)} r2 farm.first: threat buy plan:2 stays a reserve (scan holds, farm #1 wanted)"]
    assert p.threat_reserve is not None and p.threat_reserve.amount == 600.0  # still held above eco
    # converted anyway (e.g. an older path): the fix rung neither holds nor buys it
    p._need.state = "new"
    p._need.needed_by = int(obs.tick)
    act = _act(p, 1050.0)
    assert p._fix_step(obs, act) == "" and act.out == [] and act.holds == []
    p._rush_event_need(obs)
    assert len([o for o in p.orders if "threat buy" in o]) == 1  # one line per label and round


@pytest.mark.needs_game_data
def test_m16_t1892_failing_scan_or_lethal_still_buys_the_defence(gd):
    p, obs = _ace_position(gd)
    p._scan = _scan(int(obs.tick), 26, 10)  # the field fails: the defence first, as before
    p._need = _need(p, obs, "react")
    p._rush_event_need(obs)
    assert p._need.state == "new" and any("fix react plan:2: rush event" in o for o in p.orders)
    p._need.needed_by = int(obs.tick)
    act = _act(p, 1050.0)
    assert p._fix_step(obs, act) == "buy"
    assert [q.action.tower for q in act.out] == ["Bloonchipper"]
    # the scan holds but the need is a trusted lethal forecast: bought
    p, obs = _ace_position(gd)
    p._scan = _scan(int(obs.tick), 8, 10)
    p._need = _need(p, obs, "react")
    p._fix_lethal["plan:2"] = True
    p._rush_event_need(obs)
    assert p._need.state == "new"
    # farm #1 standing: no farm wait, the reserve converts as before
    ms = _state(gd, 1050.0, 2, towers=(("MonkeyAce",) + ACE_AT, ("BananaFarm", 20.39, 20.62)))
    p = _player(gd, ms)
    obs = _obs(gd, ms)
    p._scan = _scan(int(obs.tick), 8, 10)
    p._need = _need(p, obs, "react")
    assert p._farm1_wanted(obs) is None
    p._rush_event_need(obs)
    assert p._need.state == "new"
