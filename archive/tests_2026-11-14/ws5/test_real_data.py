"""WS5 against the real game data (skipped until WS1's ``load_game_data`` lands; run with the real phase table)."""

from __future__ import annotations

import pytest

from bloonsim.match.actions import SendBloons
from bloonsim.match.config import Loadout, MatchConfig
from bloonsim.match.match import Match

from .conftest import set_round

pytestmark = [pytest.mark.needs_game_data, pytest.mark.conformance]

FORCED = ("TowerPower_Boost", "BloonPower_Boost", "TrackPower_RedHotSpikes")


def _cfg(**over):  # noqa: ANN003
    kw = dict(map_name="park", loadouts=(Loadout(("DartMonkey", "TackTower", "BombTower")),) * 2, seed=1)
    kw.update(over)
    return MatchConfig(**kw)


def test_start_state_from_rules(gd):
    m = Match.new(_cfg(), gd)
    for p in m.state.players:
        assert (p.cash, p.income, p.lives) == (650.0, 250.0, 150)
        assert tuple(t.power for t in p.powers) == FORCED
        el = {t.power: t.elapsed for t in p.powers}
        assert el["TowerPower_Boost"] == 15.0 and el["BloonPower_Boost"] == 15.0
        assert el["TrackPower_RedHotSpikes"] == 0.0


def test_income_with_real_rules(gd):
    m = Match.new(_cfg(), gd)
    m.step(360)
    assert m.state.players[0].cash == 900.0
    m.step(3600 - 360)
    assert m.state.players[0].cash == 3150.0


def test_send_with_real_rules(gd, fakes):
    m = Match.new(_cfg(), gd, **fakes)
    set_round(m, 2)
    m.submit(0, [SendBloons("RedGroup1")])
    m.step()
    assert m.state.players[0].cash == 625.0 and m.state.players[0].income == 251.0
    obs = m.observe(0)
    assert [s.bloonset for s in obs.send_menu][0] == "RedGroup1" and len(obs.send_menu) == 25
