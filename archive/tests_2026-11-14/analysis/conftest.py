"""Fixtures of the analysis-layer tests: small real-data positions on Park."""

from __future__ import annotations

import pytest

TOWERS = ("DartMonkey", "MonkeyApprentice", "BananaFarm")


@pytest.fixture(scope="session")
def config():
    from bloonsim.match.config import Loadout, MatchConfig

    return MatchConfig(map_name="park", loadouts=(Loadout(TOWERS),) * 2, seed=1)


@pytest.fixture(scope="session")
def wizard_spot(gd):
    """Best path-coverage spot for a Wizard (Monkey Apprentice) on Park, left side."""
    from bloonsim.players.scripted import GameKnowledge, SpotPlanner

    kn = GameKnowledge.from_game_data(gd, "park", "left", TOWERS)
    return SpotPlanner(kn.geometry).choose("MonkeyApprentice", "coverage", kn.tower_range["MonkeyApprentice"])


@pytest.fixture(scope="session")
def scenario(gd, config):
    """``scenario(towers0=(), towers1=(), cash0=650, cash1=650, round=2, natural="from_round")`` -> MatchState."""
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    def make(towers0=(), towers1=(), cash0=650.0, cash1=650.0, round=2, natural="from_round"):  # noqa: A002
        sc = Scenario(config=config, round=round, time_into_round=0.0, natural_waves=natural,
                      players=(PlayerSpec(cash=cash0, income=250, lives=150, towers=tuple(towers0)),
                               PlayerSpec(cash=cash1, income=250, lives=150, towers=tuple(towers1))))
        return build_state(sc, gd)

    return make


@pytest.fixture(scope="session")
def wizard_22(wizard_spot):
    from bloonsim.match.scenario import TowerSpec

    return TowerSpec("MonkeyApprentice", wizard_spot[0], wizard_spot[1], upgrade_seq=(0, 1, 0, 1))
