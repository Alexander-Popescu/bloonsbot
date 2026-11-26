"""[limited] A LimitedAmount loadout tower (RoadSpikes, 10 per game) in both engines (match._do_place, fs_actions.cpp
do_place), digest-equal every tick with no Python tick: ten placements accepted, one sold (no placement given back),
the eleventh refused with ``limited_tower``; the observation's ``limited_towers`` counts down.
"""

from __future__ import annotations

import pytest

from bloonsim.match.config import Loadout, MatchConfig
from bloonsim.match.match import Match


@pytest.fixture(scope="module")
def cfull():
    from bloonsim import fast

    if not fast.available():
        pytest.skip("bloonsim._cfull is not built (python tools/build_core.py)")
    return fast.lib


def test_limited_two_engines_eleven_placements(gd, cfull, monkeypatch):
    from bloonsim import fast
    from bloonsim.engine.placement import can_place
    from bloonsim.fast import Rollout, bridge
    from bloonsim.match.actions import PlaceTower, SellTower
    from bloonsim.match.config import VisibilityConfig

    monkeypatch.delenv(bridge.NATIVE_TOWERS_ENV, raising=False)
    monkeypatch.delenv(fast.REQUIRE_NATIVE_ENV, raising=False)
    monkeypatch.setattr(bridge, "NATIVE_TOWER_TYPES", bridge.NATIVE_TOWER_TYPES | {"RoadSpikes"})
    m = Match.new(MatchConfig(map_name="park", loadouts=(Loadout(("RoadSpikes", "DartMonkey", "TackTower")),) * 2,
                              seed=5, max_round=40, core="py"), gd)
    assert [p.limited for p in m.state.players] == [{"RoadSpikes": 10}] * 2
    for p in m.state.players:
        p.cash = 1000000.0
    m.step(30)
    r = Rollout(m.state, gd, require_native=True)
    spots: list[tuple[float, float]] = []
    for y in range(10, 320, 3):
        for x in range(5, 240, 3):
            if all((x - a) ** 2 + (y - b) ** 2 >= 30 ** 2 for a, b in spots) and \
                    can_place(m.state.sides[0], gd, "park", "RoadSpikes", float(x), float(y)).ok:
                spots.append((float(x), float(y)))
    assert len(spots) >= 11, len(spots)
    t0 = m.tick

    def submit(dt: int, a) -> None:
        m.submit(0, [a], at_tick=t0 + dt)
        r.submit(0, a, at_tick=t0 + dt)

    def step(n: int) -> None:
        for _ in range(n):
            m.step(1)
            r.step(1)
            assert r.digest() == m.digest(), m.tick

    for k in range(10):
        submit(1 + k, PlaceTower("RoadSpikes", *spots[k]))
    step(12)
    side = m.state.sides[0]
    first = min(t.id for t in side.towers.values() if t.type_name == "RoadSpikes")
    submit(13, SellTower(first))
    submit(14, PlaceTower("RoadSpikes", *spots[10]))
    step(10)
    assert r.python_ticks == 0, r.fallback_counts
    for st in (m.state, r.state):
        res = [(type(x.action).__name__, x.accepted, x.reason.value if x.reason else None)
               for x in st.action_results if x.tick > t0]
        assert res == [("PlaceTower", True, None)] * 10 + [("SellTower", True, None),
                                                            ("PlaceTower", False, "limited_tower")], res
        assert st.players[0].limited == {"RoadSpikes": 0} and st.players[1].limited == {"RoadSpikes": 10}
    assert m.observe(0).me.limited_towers == (("RoadSpikes", 0),)
    assert r.observe(0, VisibilityConfig()).me.limited_towers == (("RoadSpikes", 0),)
