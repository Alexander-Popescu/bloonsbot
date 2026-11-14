"""Scenario -> MatchState (fake WS2/WS3 seams)."""

from __future__ import annotations

import pytest

from bloonsim.match.config import Loadout, MatchConfig
from bloonsim.match.match import Match
from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state, default_total_spent

from . import _fakes

CFG = MatchConfig(map_name="park", loadouts=(Loadout(("DartMonkey", "TackTower")), Loadout(("DartMonkey",))))


def _scenario(**over):  # noqa: ANN003
    kw = dict(
        config=CFG, round=13, time_into_round=0.0, natural_waves="none",
        players=(PlayerSpec(cash=1234.5, income=410.0, lives=97, income_timer=2.5,
                            towers=(TowerSpec("DartMonkey", 50.0, 60.0, upgrade_seq=(1, 0, 1), targeting="Strong",
                                              rng_state=777),
                                    TowerSpec("TackTower", 120.0, 60.0))),
                 PlayerSpec(cash=300.0, income=250.0, lives=150, power_uses={"TowerPower_Boost": 1},
                            power_elapsed={"TowerPower_Boost": 4.0})),
        incoming_sends=(("RedGroup1", "BlueGroup1"), ()))
    kw.update(over)
    return Scenario(**kw)


def test_build_state(fgd, fakes, fake_towers):
    ms = build_state(_scenario(), fgd)
    p0, p1 = ms.players
    assert (p0.cash, p0.income, p0.lives, p0.income_timer) == (1234.5, 410.0, 97, 2.5)
    boost = next(t for t in p1.powers if t.power == "TowerPower_Boost")
    assert boost.uses == 1 and boost.elapsed == 4.0
    dart, tack = ms.sides[0].towers.values()
    assert dart.upgrade_seq == (1, 0, 1) and dart.targeting == "Strong" and dart.rng_state == 777
    assert dart.total_spent == 200 + 140 + 90 + 170
    assert tack.type_name == "TackTower" and tack.total_spent == 360.0
    assert ms.round.current == 13 and all(s.round.round == 13 for s in ms.sides)
    assert [w.bloonset for w in ms.sides[0].spawner.send_queue] == ["RedGroup1", "BlueGroup1"]
    assert all(w.sender == 1 for w in ms.sides[0].spawner.send_queue)
    m = Match.from_state(ms, fgd, **_fakes.STATIC_ROUNDS)
    m.step(120)
    assert m.state.players[0].lives < 97  # the fake spawner leaks the queued sends


def test_build_state_validation(fgd, fakes, fake_towers):
    with pytest.raises(ValueError, match="not in the loadout"):
        build_state(_scenario(players=(PlayerSpec(1.0, 1.0, 1, towers=(TowerSpec("BombTower", 1.0, 1.0),)),
                                       PlayerSpec(1.0, 1.0, 1))), fgd)
    with pytest.raises(ValueError, match="cannot place"):
        build_state(_scenario(players=(PlayerSpec(1.0, 1.0, 1, towers=(TowerSpec("DartMonkey", 1.0, 1.0),
                                                                        TowerSpec("TackTower", 2.0, 2.0))),
                                       PlayerSpec(1.0, 1.0, 1))), fgd)
    ok = build_state(_scenario(trust_positions=True,
                               players=(PlayerSpec(1.0, 1.0, 1, towers=(TowerSpec("DartMonkey", 1.0, 1.0),
                                                                         TowerSpec("TackTower", 2.0, 2.0))),
                                        PlayerSpec(1.0, 1.0, 1))), fgd)
    assert len(ok.sides[0].towers) == 2
    with pytest.raises(ValueError, match="power"):
        build_state(_scenario(players=(PlayerSpec(1.0, 1.0, 1, power_uses={"EconomyPower_EcoBoost": 1}),
                                       PlayerSpec(1.0, 1.0, 1))), fgd)
    with pytest.raises(ValueError, match="natural_waves"):
        build_state(_scenario(natural_waves="some"), fgd)


def test_default_total_spent(fgd):
    assert default_total_spent(fgd, "DartMonkey", (0, 0, 1)) == 200 + 90 + 160 + 140
