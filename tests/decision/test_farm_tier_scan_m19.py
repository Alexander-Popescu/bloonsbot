"""[E10 match 19 t7227] The farm tier waits for the defence of the field now (game_data/live_sessions/e10_match19_moab,
r6: 82 of his 30 grouped Greens on the field, 'scan: field 82 bloons RBE 178; the board loses 17 of 137 lives ->
searching' (tolerance 15), 'econ_no_yield' (no fix purchase yet), yet 'farm.first: upgrade BananaFarm#857 path 0 $400'
spent the cash; the scan's answer (Ace 2-x $500, t7314) was unaffordable at $124, the $250 Chipper tier refused at
t7435, the Ace tier only at t8517 into his second rush). Real SearchPlayer (pro behaviour), a planted riverside
position with one 0-0 farm (below ``farm.first_tier`` 2; its 1-0 within the cash), no forks: (a) a failing scan -> no tier, one 'tier waits'
line; (b) the scan holds -> the tier as before; (c) no scan at all -> the tier as before; (d) the knob off -> the tier."""

from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from bloonsim.match.config import Loadout, MatchConfig
from tests.decision.test_farm_first_m16 import ACE_AT, EX, THEM, US, _act, _obs, _player

FARM_AT = (20.39, 20.62)
CASH = 1000.0


def _state(gd, round_=6, lives=137):
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state

    cfg = MatchConfig(map_name="riverside", loadouts=(Loadout(US), Loadout(THEM)), seed=1, sandbox=True)
    mine = (TowerSpec("MonkeyAce", *ACE_AT), TowerSpec("BananaFarm", *FARM_AT))
    sc = Scenario(config=cfg, round=round_, time_into_round=0.0,
                  players=(PlayerSpec(cash=CASH, income=330.0, lives=lives, towers=mine),
                           PlayerSpec(cash=900.0, income=330.0, lives=150)),
                  natural_waves="none", trust_positions=True)
    return build_state(sc, gd)


def _scan(tick, lost, lives=137, max_loss=15):
    from bloonsim.decision.vulnfinder import FieldScan

    return FieldScan(tick=tick, lives=lives, lost=lost, dead=False, death_tick=None,
                     leak_tick=tick + 300 if lost else None, horizon=1200, max_loss=max_loss)


def _position(gd, behaviour=None):
    ms = _state(gd)
    p = _player(gd, ms)
    if behaviour is not None:
        p.behaviour = p.behaviour.with_params(behaviour)
    obs = _obs(gd, ms)
    farms = [t for t in p._my_towers(obs) if t.type_name == "BananaFarm"]
    assert len(farms) == 1 and (farms[0].p1, farms[0].p2) == (0, 0)
    p._scan_on = lambda: True  # scan.on (pro); no match bound in a planted position
    p._econ = None
    p._pending = []
    return p, obs


def _tiers(act):
    return [q for q in act.out if q.kind == "upgrade"]


@pytest.mark.needs_game_data
def test_m19_t7227_failing_scan_holds_the_farm_tier(gd):
    from bloonsim.decision import actions

    p, obs = _position(gd)
    p._scan = _scan(int(obs.tick), 17)
    assert actions.scan_freezes_eco(p) and actions.econ_yield_reason(p, p._scan) == ""  # 'econ_no_yield'
    act = _act(p, CASH)
    assert actions.farm_first(p, obs, NS(line=None), act) == ""
    assert act.out == [] and float(act.budget.cash) == CASH
    assert actions.farm_first(p, obs, NS(line=None), act) == ""  # the next decision of the round: no second line
    t = int(obs.tick)
    waits = [o for o in p.orders if "tier waits" in o]
    assert waits == [f"t{t} r6 farm.first: tier waits: the scan fails (loses 17 of 137, tolerance 15)"]
    assert p.spend_stats["farm_first_tier_waits"] == 2


@pytest.mark.needs_game_data
def test_m19_holding_scan_buys_the_tier(gd):
    from bloonsim.decision import actions

    p, obs = _position(gd)
    p._scan = _scan(int(obs.tick), 5)
    act = _act(p, CASH)
    assert actions.farm_first(p, obs, NS(line=None), act) == "upgrade"
    assert len(_tiers(act)) == 1 and not any("tier waits" in o for o in p.orders)


@pytest.mark.needs_game_data
def test_m19_no_scan_buys_the_tier_as_before(gd):
    from bloonsim.decision import actions

    p, obs = _position(gd)
    p._scan = None
    act = _act(p, CASH)
    assert actions.farm_first(p, obs, NS(line=None), act) == "upgrade"
    assert len(_tiers(act)) == 1


@pytest.mark.needs_game_data
def test_m19_no_holding_scan_with_sends_on_the_field_waits(gd):
    from bloonsim.decision import actions

    p, obs = _position(gd)
    p._scan = None
    p._danger_field_until = int(obs.tick) + 300  # a rush event's re-check: sends on our field
    act = _act(p, CASH)
    assert actions.farm_first(p, obs, NS(line=None), act) == ""
    assert any("tier waits: no holding scan while his sends are on our field" in o for o in p.orders)


@pytest.mark.needs_game_data
def test_m19_knob_off_buys_the_tier_on_the_failing_scan(gd):
    from bloonsim.decision import actions

    p, obs = _position(gd, behaviour={"farm.tier_scan": False, "farm.yield_lethal": False})
    p._scan = _scan(int(obs.tick), 17)
    act = _act(p, CASH)
    assert actions.farm_first(p, obs, NS(line=None), act) == "upgrade"
