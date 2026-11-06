"""[E10 match 18 t13327] The farm rung yields to a lethal scan (game_data/live_sessions/e10_match18_ceramic, r12, 29
lives, cash $1,282, his PinkGroup1+C x12 arriving): 'scan ... loses 29 of 29 lives (dead at t13889) -> searching',
'econ_yield_fix: econ: yields to the fix (... lethal, leak t13625)', then 'farm.policy_farms: place BananaFarm #3
$1100' took the cash to $182; the $500 Ace upgrade the scan search found holding 14 lives better was unaffordable.
Real SearchPlayer (pro behaviour), a planted riverside position with two 2-0 farms (farm #3 due from round 9), no
forks: (a) lethal scan + rush event open -> no farm, one 'held' line; (b) the scan holds -> farm #3 as before;
(c) ``farm.yield_lethal`` off -> the old purchase."""

from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from bloonsim.match.config import Loadout, MatchConfig
from tests.decision.test_farm_first_m16 import ACE_AT, EX, THEM, US, _act, _obs, _player

FARMS = ((20.39, 20.62), (60.0, 20.0))


def _state(gd, cash, round_=12, lives=29):
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state

    cfg = MatchConfig(map_name="riverside", loadouts=(Loadout(US), Loadout(THEM)), seed=1, sandbox=True)
    mine = (TowerSpec("MonkeyAce", *ACE_AT),) + tuple(TowerSpec("BananaFarm", x, y, upgrade_seq=(0, 0))
                                                      for x, y in FARMS)
    sc = Scenario(config=cfg, round=round_, time_into_round=0.0,
                  players=(PlayerSpec(cash=cash, income=436.0, lives=lives, towers=mine),
                           PlayerSpec(cash=900.0, income=436.0, lives=150)),
                  natural_waves="none", trust_positions=True)
    return build_state(sc, gd)


def _scan(tick, lost, dead, lives=29, max_loss=3):
    from bloonsim.decision.vulnfinder import FieldScan

    return FieldScan(tick=tick, lives=lives, lost=lost, dead=dead, death_tick=tick + 562 if dead else None,
                     leak_tick=tick + 298 if lost else None, horizon=1200, max_loss=max_loss)


def _position(gd, cash=1282.0, behaviour=None):
    ms = _state(gd, cash)
    p = _player(gd, ms)
    if behaviour is not None:
        p.behaviour = p.behaviour.with_params(behaviour)
    obs = _obs(gd, ms)
    farms = [t for t in p._my_towers(obs) if t.type_name == "BananaFarm"]
    assert len(farms) == 2 and all(max(t.p1, t.p2) >= 2 for t in farms)
    assert float(p.knowledge.place_cost("BananaFarm")) <= cash
    assert p.behaviour.get("scan.on") and p.scfg.defence
    p._scan_on = lambda: True  # scan.on (pro) with the defence on; no match bound in a planted position
    p._econ = None
    p._pending = []
    t = int(obs.tick)
    p.rush_events.append({"tick": t, "first_tick": t - 79, "waves": ["PinkGroup1"] * 3, "cost": 540.0,
                          "reason": "rush", "round": int(obs.round)})
    return p, obs


def _farms_bought(act):
    return [q for q in act.out if getattr(q.action, "tower", None) == "BananaFarm"]


@pytest.mark.needs_game_data
def test_m18_t13327_lethal_scan_holds_the_policy_farm(gd):
    from bloonsim.decision import actions

    p, obs = _position(gd)
    p._scan = _scan(int(obs.tick), 29, True)
    assert actions.scan_freezes_eco(p) and actions.econ_yield_reason(p, p._scan).startswith("lethal")
    act = _act(p, 1282.0)
    assert actions.farm_rung(p, obs, NS(line=None), act, EX) == ""
    assert not actions.policy_farm(p, obs, NS(line=None), act)
    assert _farms_bought(act) == [] and float(act.budget.cash) == 1282.0
    t = int(obs.tick)
    held = [o for o in p.orders if "farm.policy_farms: held" in o]
    assert held == [f"t{t} r12 farm.policy_farms: held: scan lethal (loses 29 of 29, dead at t{t + 562}): "
                    f"the defence comes first"]  # one line per round
    # a failing (not dead) scan with its fix search pending and the rush event open: held as well
    p, obs = _position(gd)
    p._scan = _scan(int(obs.tick), 12, False)
    p._scan_busy = True
    assert actions.farm_yield_reason(p, obs) == "scan failing (loses 12 > tol 3), fix search pending"


@pytest.mark.needs_game_data
def test_m18_scan_holds_policy_farm_bought_as_before(gd):
    from bloonsim.decision import actions

    p, obs = _position(gd)
    p._scan = _scan(int(obs.tick), 0, False)
    act = _act(p, 1282.0)
    assert actions.farm_rung(p, obs, NS(line=None), act, EX) == "policy"
    assert len(_farms_bought(act)) == 1
    assert not any("held" in o for o in p.orders)


@pytest.mark.needs_game_data
def test_m18_knob_off_buys_the_farm_on_the_lethal_scan(gd):
    from bloonsim.decision import actions

    p, obs = _position(gd, behaviour={"farm.yield_lethal": False})
    p._scan = _scan(int(obs.tick), 29, True)
    assert actions.scan_freezes_eco(p) and actions.farm_yield_reason(p, obs) == ""
    act = _act(p, 1282.0)
    assert actions.farm_rung(p, obs, NS(line=None), act, EX) == "policy"
    assert len(_farms_bought(act)) == 1
