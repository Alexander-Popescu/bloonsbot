"""ScriptedPlayer / BotEnv / SimBackend inside a real WS5 ``Match``.  [WS7]

Uses WS5's test stand-ins (``tests/ws5/_fakes.py``: a small hand-written GameData, fake round flow, sends that
"leak" one life per spawned bloon, inert towers) until WS1-WS4 land. Skips when WS5 is not present.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # tests/ (for the ws5 package)
_fakes = pytest.importorskip("ws5._fakes")

import ws7_helpers as h  # noqa: E402
from bloonsim.match.actions import PlaceTower, SendBloons  # noqa: E402
from bloonsim.match.config import Loadout, MatchConfig  # noqa: E402
from bloonsim.players.bot_adapter import BotEnv, BotPlayer, PlayerPolicy, SimBackend  # noqa: E402
from bloonsim.players.idle import IdlePlayer  # noqa: E402
from bloonsim.players.scripted import (BuildStep, EcoPolicy, PowerPolicy, Rush, RushSend, ScriptConfig,  # noqa: E402
                                       ScriptedPlayer)

LOADOUT = Loadout(("DartMonkey", "TackTower", "BombTower"))
CFG = ScriptConfig(
    name="ws5-fake", towers=("DartMonkey", "TackTower"),
    build=(BuildStep("place", "DartMonkey", "d1"), BuildStep("place", "TackTower", "t1", by_round=2),
           BuildStep("upgrade", ref="d1", path=1, min_round=2, by_round=3),
           BuildStep("upgrade", ref="d1", path=1, min_round=3, by_round=4),
           BuildStep("place", "DartMonkey", "d2", min_round=4, by_round=6),
           BuildStep("upgrade", ref="d2", path=0, min_round=6, by_round=8)),
    eco=EcoPolicy(start_round=2), think_every_ticks=6,
    rushes=(Rush(round=20, sends=(RushSend("MOABGroup1", count=2),), min_cash=3000, max_wait_s=20.0,
                 name="moabs"),),
    tower_boost=PowerPolicy(enabled=False), red_hot_spikes=PowerPolicy(enabled=False))


@pytest.fixture
def ws5(monkeypatch):
    from bloonsim.engine import placement, spawning, towers

    monkeypatch.setattr(spawning, "enqueue_sent_wave", _fakes.fake_enqueue_sent_wave)
    for name, fn in _fakes.TOWER_FAKES:
        monkeypatch.setattr(towers, name, fn)
    monkeypatch.setattr(placement, "can_place", _fakes.fake_can_place)
    return _fakes.make_gd(), dict(_fakes.MATCH_OPTIONS)


def _scripted() -> ScriptedPlayer:
    return ScriptedPlayer(CFG, knowledge=h.knowledge())


def test_scripted_vs_idle_in_a_real_match(ws5):
    from bloonsim.match.runner import PlayerSlot, run_headless_match

    gd, opts = ws5
    config = MatchConfig(map_name="park", loadouts=(LOADOUT, LOADOUT), seed=1)
    bot = _scripted()
    slots = (PlayerSlot(bot, decision_period_ticks=6), PlayerSlot(IdlePlayer(), decision_period_ticks=6))
    m = run_headless_match(config, slots, gd, max_ticks=360 + 25 * _fakes.ROUND_PERIOD, **opts)
    st = bot.stats
    assert st["by_kind"].get("place", 0) >= 2 and st["by_kind"].get("upgrade", 0) >= 2
    assert st["by_kind"].get("send", 0) > 20
    assert st["rejected"] / max(1, st["issued"]) < 0.01, st
    towers = m.state.sides[0].towers
    assert {t.type_name for t in towers.values()} == {"DartMonkey", "TackTower"}
    assert max(len(t.upgrade_seq) for t in towers.values()) == 2  # d1: path 2 twice, in purchase order
    # idle took the eco sends (the fakes cost one life per spawned bloon): the scripted player won
    assert m.result is not None and m.result.winner == 0, m.result


def test_scripted_vs_scripted_is_deterministic(ws5):
    from bloonsim.match.runner import PlayerSlot, run_headless_match

    gd, opts = ws5
    config = MatchConfig(map_name="park", loadouts=(LOADOUT, LOADOUT), seed=7)

    def run():
        slots = (PlayerSlot(_scripted(), decision_period_ticks=6), PlayerSlot(_scripted(), decision_period_ticks=6))
        m = run_headless_match(config, slots, gd, max_ticks=360 + 8 * _fakes.ROUND_PERIOD, **opts)
        return m.digest(), m.result, [p.player.stats for p in slots]

    a, b = run(), run()
    assert a == b
    for st in a[2]:
        assert st["rejected"] / max(1, st["issued"]) < 0.01, st


def test_bot_env_and_sim_backend(ws5):
    from bloonsim.match.parallel import WhatIfJob, run_what_ifs
    from bloonsim.match.snapshot import to_bytes

    gd, opts = ws5
    config = MatchConfig(map_name="park", loadouts=(LOADOUT, LOADOUT), seed=3)
    env = BotEnv(gd, decision_period_ticks=6, max_ticks=360 + 6 * _fakes.ROUND_PERIOD, match_options=opts)
    obs = env.reset(config, IdlePlayer(), bot_index=0)
    bot = BotPlayer(PlayerPolicy(_scripted()))
    bot.reset(env.info())
    seen = []
    done = False
    while not done:
        acts = bot.act(obs)
        seen.extend(acts)
        step = env.step(acts)
        obs, done = step.obs, step.done
    assert any(isinstance(a, PlaceTower) for a in seen) and any(isinstance(a, SendBloons) for a in seen)
    assert step.info["tick"] >= 360 + 6 * _fakes.ROUND_PERIOD or step.info["result"] is not None

    state = to_bytes(env.match.state)
    jobs = [WhatIfJob(state_bytes=state, horizon_ticks=30 + 3 * i, tag=f"j{i}") for i in range(100)]
    backend = SimBackend(gd, workers=2, match_options=opts, setup="ws5._fakes:install")
    assert backend.run(jobs) == run_what_ifs(jobs, workers=0, gd=gd, match_options=opts)
