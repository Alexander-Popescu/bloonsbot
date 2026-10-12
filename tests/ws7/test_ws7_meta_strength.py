"""The tuned meta preset against a pool of scripted opponents (full matches).  [WS7]

Opponents live in ``tests/ws7/strategies/`` (test fixtures, not presets): ``meta_v0`` (the meta before tuning),
``eco_rush`` (max-throughput eco from round 1 behind Dart/Tack/Boomerang, boosted regrow pushes), ``early_rush``
(all-in boosted grouped red/blue/green/yellow/pink pushes on rounds 2-10) and ``greedy_farm`` (farms first, little
defence), plus the ``easy`` preset. The scratch harness that tuned the meta plays the same pool on all five maps.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from bloonsim.match.config import Loadout, MatchConfig
from bloonsim.players.scripted import ScriptedPlayer, load_strategy

POOL_DIR = Path(__file__).with_name("strategies")
POOL = ("meta_v0", "easy", "eco_rush", "early_rush", "greedy_farm")
MAPS = ("park", "the_rift", "offside", "shipwreck", "hydro_dam")
DECISION_PERIOD = 6
TICKS_PER_MIN = 60 * 60


def _strategy(name: str):
    p = POOL_DIR / f"{name}.json"
    return load_strategy(p if p.is_file() else name)


def _play(gd, map_name: str, names: tuple[str, str], max_round: int | None, minutes: int):
    from bloonsim.match.runner import PlayerSlot, run_headless_match

    cfgs = [_strategy(n) for n in names]
    config = MatchConfig(map_name=map_name, loadouts=(Loadout(cfgs[0].towers), Loadout(cfgs[1].towers)), seed=1,
                         max_round=max_round)
    players = tuple(ScriptedPlayer(c, gd=gd) for c in cfgs)
    slots = tuple(PlayerSlot(player=p, decision_period_ticks=DECISION_PERIOD) for p in players)
    m = run_headless_match(config, slots, gd, max_ticks=minutes * TICKS_PER_MIN, tolerate_unimplemented=False)
    return m, players


def _reject_rate(p: ScriptedPlayer) -> float:
    return p.stats["rejected"] / max(p.stats["issued"], 1)


@pytest.mark.slow
@pytest.mark.needs_game_data
@pytest.mark.parametrize("opponent", POOL)
def test_meta_beats_pool_opponent_on_park(gd, opponent):
    m, (meta, _opp) = _play(gd, "park", ("meta", opponent), max_round=None, minutes=40)
    assert m.result is not None and m.result.winner == 0, m.result
    assert m.state.players[0].lives >= 100, m.state.players[0].lives  # won comfortably, not on the last life
    assert _reject_rate(meta) < 0.01, meta.stats


@pytest.mark.slow
@pytest.mark.needs_game_data
@pytest.mark.parametrize("map_name", MAPS)
@pytest.mark.parametrize("opponent", ("eco_rush", "meta"))
def test_meta_survives_standard_early_eco(gd, map_name, opponent):
    """Rounds 2-6 against max-throughput send eco (eco_rush, and the meta mirror) cost the meta almost nothing: the
    round-4 self-collapse of the old preset (both sides leaking ~86 grouped reds) must not come back."""
    m, (meta, _opp) = _play(gd, map_name, ("meta", opponent), max_round=6, minutes=15)
    assert m.result is not None and m.result.winner != 1, m.result
    assert m.state.players[0].lives >= 140, (map_name, m.state.players[0].lives)
    assert _reject_rate(meta) < 0.01, meta.stats
