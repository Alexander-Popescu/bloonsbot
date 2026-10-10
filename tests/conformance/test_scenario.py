"""Scenario builder (ARCHITECTURE §10 "Scenario"; WORK_BREAKDOWN §2 WS5 "Scenario"): a scenario state must be the
state the game would be in, since what-ifs and bot training start from it."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.conformance


def _build(gd, specs):
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    from ._support import match_config

    players = (PlayerSpec(cash=650.0, income=250.0, lives=150), PlayerSpec(cash=650.0, income=250.0, lives=150))
    sc = Scenario(config=match_config(), round=10, time_into_round=0.0, players=players, bloons=(tuple(specs), ()),
                  natural_waves="none", trust_positions=True)
    return Match.from_state(build_state(sc, gd), gd)


def test_scenario_bloon_position_matches_its_distance(gd):
    """A bloon placed at distance d must be drawn, targeted and observed at the route point for d before the
    first tick (towers built in the same scenario target it in tick 0 only after the BLOONS phase has moved it)."""
    from bloonsim.engine.bloons import field_routes
    from bloonsim.match.scenario import BloonSpec

    from ._support import step_ctx

    m = _build(gd, [BloonSpec("Red", 0, 150.0), BloonSpec("Blue", 0, 320.0)])
    side = m.state.sides[0]
    routes = field_routes(side, gd, step_ctx(m, 0))
    for i in range(side.bloons.n):
        want = routes[int(side.bloons.route[i])].position_at(float(side.bloons.distance[i]))
        got = (float(side.bloons.x[i]), float(side.bloons.y[i]))
        assert got == pytest.approx(want, abs=1e-3), (i, got, want)


def test_scenario_bloons_keep_their_distance_until_the_first_tick(gd):
    from bloonsim.match.scenario import BloonSpec

    m = _build(gd, [BloonSpec("Red", 0, 150.0)])
    assert float(m.state.sides[0].bloons.distance[0]) == 150.0
