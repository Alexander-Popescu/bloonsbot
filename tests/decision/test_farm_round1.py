"""[E10 match 11] Farm #1 in round 1 on the survival scan's verdict (``SearchPlayer._farm_defended``, real player, no
stub of the predicate). Match 11 (2026-11-05, the pool line BananaFarm+Bloonchipper+MonkeyAce: 0 place farm, 1 farm
upgrade, 2 place Ace from round 2): t191..t1703 (rounds 0-1) the board was empty with cash 650 -> 1,650 and the only
line candidate was ``line:2:place:MonkeyAce`` (not open before round 2): the farm waited for a standing defence
while the scan held (t1522: 10 of 150 lives lost, tolerance 20). The farm came at t2346, after the t1825 scan fix.
The pros place the farm in round 1 and their first defence in rounds 2-3."""

from __future__ import annotations

from pathlib import Path

import pytest

from bloonsim.match.config import Loadout, MatchConfig

LINE = (Path(__file__).resolve().parents[2] / "bloonsim" / "decision" / "plans" / "pro" / "_pool"
        / "BananaFarm+Bloonchipper+MonkeyAce.json")
US = ("BananaFarm", "Bloonchipper", "MonkeyAce", "MonkeySub")
THEM = ("Bloonchipper", "MonkeyApprentice", "SuperMonkey", "NinjaMonkey")


def _state(gd, cash, round_):
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    cfg = MatchConfig(map_name="ying_yang", loadouts=(Loadout(US), Loadout(THEM)), seed=1, sandbox=True)
    sc = Scenario(config=cfg, round=round_, time_into_round=0.0,
                  players=(PlayerSpec(cash=cash, income=250.0, lives=150), PlayerSpec(cash=900.0, income=250.0,
                                                                                       lives=150)),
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


def _scan(tick, lost, max_loss=20, dead=False):
    from bloonsim.decision.vulnfinder import FieldScan

    return FieldScan(tick=tick, lives=150, lost=lost, dead=dead, death_tick=None, leak_tick=None, horizon=1200,
                     max_loss=max_loss)


def _farm_first(p, obs, cash):
    from types import SimpleNamespace as NS

    from bloonsim.decision import actions
    from bloonsim.players.scripted import _Budget

    act = actions.Actuation(p, _Budget(cash), [])
    return actions.farm_first(p, obs, NS(line=p._line_candidate(obs)), act), act


@pytest.mark.needs_game_data
def test_m11_t1522_farm_open_and_bought_on_a_holding_scan(gd):
    """Round 1, $1,650, empty board, the scan holding at 10 of 150 lives (tolerance 20): step 0 (the farm) is the
    open line step and the farm rung buys it, with the undefended reason in the farm.first line."""
    ms = _state(gd, 1650.0, 1)
    p = _player(gd, ms)
    obs = _obs(gd, ms)
    p._scan = _scan(int(obs.tick), 10)
    i, open_, _ = p._line_open(obs)
    assert (i, open_) == (0, True) and p.cfg.build[0].tower == "BananaFarm"
    line = p._line_candidate(obs)
    assert line.key == "line:0:place:BananaFarm" and line.open
    got, act = _farm_first(p, obs, 1650.0)
    assert got == "line"
    assert [type(q.action).__name__ for q in act.out] == ["PlaceTower"] and act.out[0].action.tower == "BananaFarm"
    notes = [o for o in p.orders if "farm.first:" in o]
    assert notes and "farm #1 undefended: scan holds (10 lives lost <= tolerance 20" in notes[-1]


@pytest.mark.needs_game_data
def test_failing_scan_keeps_the_farm_behind_the_defence_step(gd):
    """The same position with the scan failing (26 of 150 > 20, match 11's t1764 forecast): the farm waits behind
    the line's next non-eco place step (the Ace, not open before round 2) and the farm rung buys nothing."""
    ms = _state(gd, 1650.0, 1)
    p = _player(gd, ms)
    obs = _obs(gd, ms)
    p._scan = _scan(int(obs.tick), 26)
    i, open_, _ = p._line_open(obs)
    assert i != 0 and p.cfg.build[i].tower == "MonkeyAce" and open_ is False
    got, act = _farm_first(p, obs, 1650.0)
    assert got == "" and act.out == []


@pytest.mark.needs_game_data
def test_no_forecast_yet_defended_through_round_2_only(gd):
    """No scan result: round 1 the farm step is open (the pros' farm round); round 3 on an empty board it waits
    behind the defence step."""
    ms = _state(gd, 1650.0, 1)
    p = _player(gd, ms)
    assert p._scan is None
    assert p._line_open(_obs(gd, ms))[:2] == (0, True)
    ms = _state(gd, 1650.0, 3)
    p = _player(gd, ms)
    i, _, _ = p._line_open(_obs(gd, ms))
    assert i != 0 and p.cfg.build[i].tower != "BananaFarm"


def _ace_first_player(gd, ms, farm_step):
    """Match 13's shape: line step 0 = place MonkeyAce from round 1 (no min_cash), farm #1 a later line step
    (``farm_step``) or outside the line (the farm rung)."""
    import json

    from bloonsim.decision.config import preset
    from bloonsim.decision.lines import line_from_dict
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.match.match import match_info

    d = json.loads(LINE.read_text(encoding="utf-8"))
    farm, ace = dict(d["build"][0]), dict(d["build"][2])
    ace.update(min_round=1, min_cash=0.0)
    farm.update(ref="t9", min_round=1, min_cash=0.0)
    d["build"] = [ace, farm] if farm_step else [ace]
    p = SearchPlayer(preset("default,behaviour=pro"), gd=gd)
    p.set_line(line_from_dict(d))
    p.reset(match_info(ms, gd, 0))
    p.model = None
    return p


def _held(p, obs, cash):
    from types import SimpleNamespace as NS

    from bloonsim.decision import actions
    from bloonsim.players.scripted import _Budget

    act = actions.Actuation(p, _Budget(cash), [])
    with actions.eco_spend_held(obs, act, NS(line=p._line_candidate(obs))):
        pass
    return [h.text for h in act.holds]


@pytest.mark.needs_game_data
def test_m13_line_ace_waits_for_farm_1_outside_the_line(gd):
    """e10_match13_ceramic round 1: cash 900, the farm $1,100, line step 0 MonkeyAce $850 bought at t445, the farm at
    t3603 (round 3). Now, the scan holding: the Ace waits (nothing bought, the farm price held from eco, one
    ``farm.first: line waits`` line); with the farm's price in cash the farm rung buys the farm first."""
    ms = _state(gd, 900.0, 1)
    p = _ace_first_player(gd, ms, farm_step=False)
    farm = float(p.knowledge.place_cost("BananaFarm"))
    ace = float(p.knowledge.place_cost("MonkeyAce"))
    cash = farm - 200.0
    assert ace <= cash
    ms = _state(gd, cash, 1)
    p = _ace_first_player(gd, ms, farm_step=False)
    obs = _obs(gd, ms)
    p._scan = _scan(int(obs.tick), 10)
    i, open_, _ = p._line_open(obs)
    assert p.cfg.build[i].tower == "MonkeyAce" and open_ is False
    got, act = _farm_first(p, obs, cash)
    assert got == "" and act.out == []
    line = p._line_candidate(obs)
    act.emit(obs, line)
    assert act.out == []  # the Ace waits
    assert f"farm reserve ${farm:.0f}" in _held(p, obs, cash)
    notes = [o for o in p.orders if "farm.first: line waits" in o]
    assert notes == [f"t{int(obs.tick)} r1 farm.first: line waits for BananaFarm #1 ${farm:.0f} "
                     f"(cash {cash:.0f}, scan holds)"]
    p._line_open(obs)
    assert len([o for o in p.orders if "farm.first: line waits" in o]) == 1  # once per round
    # the next decision with the farm's price: the farm first, the Ace from what is left
    ms = _state(gd, farm + 50.0, 1)
    p = _ace_first_player(gd, ms, farm_step=False)
    obs = _obs(gd, ms)
    p._scan = _scan(int(obs.tick), 10)
    got, act = _farm_first(p, obs, farm + 50.0)
    assert got == "place" and act.out[0].action.tower == "BananaFarm"
    act.emit(obs, p._line_candidate(obs))
    assert [type(q.action).__name__ for q in act.out] == ["PlaceTower"]  # $50 left: the Ace next


@pytest.mark.needs_game_data
def test_m13_line_farm_step_after_the_ace_goes_first(gd):
    """The farm as a later line step: it becomes the open line step (its price reserved), the Ace waits."""
    ms = _state(gd, 900.0, 1)
    p = _ace_first_player(gd, ms, farm_step=True)
    farm = float(p.knowledge.place_cost("BananaFarm"))
    obs = _obs(gd, ms)
    p._scan = _scan(int(obs.tick), 10)
    i, open_, _ = p._line_open(obs)
    assert (i, open_) == (1, True) and p.cfg.build[1].tower == "BananaFarm"
    got, act = _farm_first(p, obs, farm - 200.0)
    assert got == "" and act.out == []
    assert f"farm reserve ${farm:.0f}" in _held(p, obs, farm - 200.0)
    got, act = _farm_first(p, obs, farm + 50.0)
    assert got == "line" and act.out[0].action.tower == "BananaFarm"


@pytest.mark.needs_game_data
def test_m13_failing_scan_buys_the_defence_first(gd):
    """The same round-1 position with the scan failing: no farm wait, the Ace step is open as before."""
    ms = _state(gd, 900.0, 1)
    p = _ace_first_player(gd, ms, farm_step=False)
    obs = _obs(gd, ms)
    p._scan = _scan(int(obs.tick), 26)
    i, open_, _ = p._line_open(obs)
    assert p.cfg.build[i].tower == "MonkeyAce" and open_ is True
    assert not [o for o in p.orders if "line waits" in o]
    got, act = _farm_first(p, obs, 900.0)
    assert got == "" and act.out == []
    act.emit(obs, p._line_candidate(obs))
    assert [q.action.tower for q in act.out] == ["MonkeyAce"]


@pytest.mark.needs_game_data
def test_first_defence_knob_is_the_strict_mode(gd):
    """``farm.first_defence`` > 0: a holding scan alone does not defend farm #1 (a standing non-eco tower worth that
    much must)."""
    ms = _state(gd, 1650.0, 1)
    p = _player(gd, ms)
    obs = _obs(gd, ms)
    p._scan = _scan(int(obs.tick), 10)
    p._farm_key = lambda key, default=None: 500.0 if key == "first_defence" else type(p)._farm_key(p, key, default)
    assert p._farm_defended(obs, ("BananaFarm", "MonkeyBank")) is False
