"""[sim-chinook-ability] The decision layer plans an aircraft's ability (docs/simulator/CHINOOK_ABILITY_2026-10-23.md).

A planted position with a Heli 0/4 (Support Chinook: Vital Supplies on its aircraft's slot 8) and an Ace x/4 (Ground
Zero on its aircraft's slot 5): the reaction catalogue's ``abilities`` reaction lists ``UseAbility(parent, slot)`` for
both, the Observation's ``TowerView.ability_ready`` reports the aircraft's slot on the parent, and the listed action is
accepted by the engine (a crate owned by the aircraft follows).
"""

from __future__ import annotations

from bloonsim.match.actions import UseAbility
from bloonsim.match.match import Match

ME = 0


def _state(gd):
    from tests.fast.zoos import Zoo, zoo_state

    z = Zoo(("HeliPilot@0/4", "MonkeyAce@2/4", "DartMonkey"), 0, 25, "park",
            loadout=("HeliPilot", "MonkeyAce", "DartMonkey"), lives=1000, cash=50000.0)
    return zoo_state(gd, z)


def test_catalogue_lists_the_aircraft_abilities(gd):
    from bloonsim.decision.reactions import ReactionConfig, reaction_catalogue

    ms = _state(gd)
    side = ms.sides[ME]
    helis = sorted(t.id for t in side.towers.values() if t.type_name == "HeliPilot")
    aces = sorted(t.id for t in side.towers.values() if t.type_name == "MonkeyAce")
    cat = {r.key: r for r in reaction_catalogue(ms, gd, ME, ReactionConfig())}
    acts = set(cat["abilities"].actions)
    assert {UseAbility(h, 8) for h in helis} <= acts
    assert {UseAbility(a, 5) for a in aces} <= acts
    assert not any(a.slot == 7 for a in acts)  # the Chinook's Redeploy is a TowerCommand, not UseAbility


def _ready(obs, tid):
    return next(t for t in obs.my_board.towers if t.id == tid).ability_ready


def test_observation_reports_the_aircraft_ability_and_the_action_fires_it(gd):
    ms = _state(gd)
    m = Match.from_state(ms, gd)
    heli = min(t.id for t in m.state.sides[ME].towers.values() if t.type_name == "HeliPilot")
    ace = min(t.id for t in m.state.sides[ME].towers.values() if t.type_name == "MonkeyAce")
    obs = m.observe(ME)
    assert _ready(obs, heli) == ((8, 0.0),) and _ready(obs, ace) == ((5, 0.0),)
    n0 = len(m.state.action_results)
    m.submit(ME, [UseAbility(heli, 8)])
    m.step(1)
    res = m.state.action_results[n0:]
    assert [(r.accepted, r.reason) for r in res] == [(True, None)]
    left = _ready(m.observe(ME), heli)
    assert left[0][0] == 8 and 59.9 < left[0][1] <= 60.0


def test_native_observation_matches(gd):
    """fs_obs.cpp ability_ready reports the aircraft route like abilities.ability_status (the native observation)."""
    import pytest

    from bloonsim import fast

    if not fast.available():
        pytest.skip("bloonsim._cfull is not built")
    from bloonsim.fast import Rollout

    m = Match.from_state(_state(gd), gd)
    heli = min(t.id for t in m.state.sides[ME].towers.values() if t.type_name == "HeliPilot")
    r = Rollout(m.state, gd)
    m.submit(ME, [UseAbility(heli)])
    r.submit(ME, UseAbility(heli))
    m.step(30)
    r.step(30)
    py = m.observe(ME, since_tick=0)
    nat = r.observe(ME, since_tick=0, native=True)
    assert [(t.id, t.ability_ready) for t in nat.my_board.towers] == \
        [(t.id, t.ability_ready) for t in py.my_board.towers]
    assert _ready(nat, heli)[0][0] == 8 and _ready(nat, heli)[0][1] > 59.0
