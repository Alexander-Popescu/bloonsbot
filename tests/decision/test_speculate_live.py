"""The speculation layer under the LIVE construction (e10_match10b: no 'speculate' orders line in 592 decisions).

Cause: ``Behaviour.params`` holds flattened dotted keys ("speculate.on"), so ``Speculator.from_behaviour``'s
``behaviour.get("speculate")`` was None and the player's ``spec`` stayed None live although pro.json has the block on.
"""

from __future__ import annotations

import pytest

from bloonsim.match.config import Loadout, MatchConfig


def test_from_behaviour_reads_the_flattened_pro_block() -> None:
    from bloonsim.decision.behaviour import load_behaviour
    from bloonsim.decision.speculate import Speculator

    b = load_behaviour("pro")
    assert b.get("speculate") is None and b.get("speculate.on") is True  # the shape that hid the knob
    s = Speculator.from_behaviour(b, workers=8)
    assert s is not None and s.on and s.rate == 4.0
    assert s.cache.max_age("kill") == 240


@pytest.mark.needs_game_data
def test_live_player_has_spec_and_writes_the_line(gd) -> None:
    from bloonsim.live.loop import make_search_player
    from bloonsim.live.memobs import memory_visibility
    from bloonsim.match.match import Match, match_info
    from bloonsim.match.observation import build_observation
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    cfg = MatchConfig(map_name="concrete_alley", seed=1,
                      loadouts=(Loadout(("BananaFarm", "Bloonchipper", "MonkeyAce")),
                                Loadout(("DartMonkey", "NinjaMonkey", "MonkeyApprentice"))))
    sc = Scenario(config=cfg, round=6, time_into_round=1.0,
                  players=(PlayerSpec(cash=3000.0, income=250.0, lives=150),
                           PlayerSpec(cash=650.0, income=250.0, lives=150)))
    m = Match.from_state(build_state(sc, gd), gd)
    # the live run's path (e10_match10b header: player search:default@pro): deferred thinks on a ThreadRunner
    lp = make_search_player(gd, 0, match_info(m.state, gd, 0), preset_name="default,behaviour=pro", workers=0,
                            think_mode="deferred", echo=None)
    p = lp.player
    assert p.behaviour.name == "pro"
    assert p._deferred and type(p.think_runner).__name__ == "ThreadRunner"
    assert p.spec is not None, "speculate.on in pro.json but the live player has no Speculator"
    launched: list = []
    p._launch = lambda obs, tk, inp, run, finish: launched.append(tk)  # no fork runs in the test
    obs = build_observation(m.state, gd, 0, memory_visibility(), max(0, int(m.state.tick) - 1))
    p.orders = []
    p._spec_step(obs)
    lines = [o for o in p.orders if " speculate " in o]
    assert lines and lines[-1].startswith(f"t{obs.tick} r{obs.round} speculate queued "), p.orders
    assert not any("items error" in o for o in p.orders), p.orders
