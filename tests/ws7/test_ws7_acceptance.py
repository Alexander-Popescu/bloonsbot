"""WS7 acceptance (docs/simulator/WORK_BREAKDOWN.md §2 WS7): full matches.  [WS7]

These need the whole engine (WS1-WS5, plus WS3/WS4 for towers and powers). Until it lands, every test skips when
it reaches a ``NotImplementedError``. Remove ``_skip_unimplemented`` once the engine is merged, so that a missing
piece fails instead of skipping.
"""

from __future__ import annotations

import contextlib
from dataclasses import replace

import pytest

from bloonsim.match.config import Loadout, MatchConfig
from bloonsim.match.observation import Observation
from bloonsim.players.bot_adapter import BotEnv, BotPlayer, PlayerPolicy, SimBackend
from bloonsim.players.idle import IdlePlayer
from bloonsim.players.scripted import EcoPolicy, ScriptedPlayer, load_strategy

MAPS = ("park", "the_rift", "offside", "shipwreck", "hydro_dam")
DECISION_PERIOD = 6
TICKS_PER_MIN = 60 * 60


@contextlib.contextmanager
def _skip_unimplemented():
    try:
        yield
    except NotImplementedError as e:
        pytest.skip(f"engine not implemented yet: {e}")


class ObservationOnly:
    """Wraps a player and checks it is only ever handed Observations (never the MatchState)."""

    def __init__(self, inner):
        self.inner = inner
        self.name = inner.name

    def reset(self, info):
        self.inner.reset(info)

    def act(self, obs):
        assert isinstance(obs, Observation), type(obs)
        return self.inner.act(obs)


def _loadout(strategy: str) -> Loadout:
    return Loadout(load_strategy(strategy).towers)


def _play(gd, config: MatchConfig, players, max_ticks: int):
    """Headless match (WS5 ``run_headless_match``) with state digests every 600 ticks."""
    from bloonsim.match.runner import PlayerSlot, run_headless_match

    with _skip_unimplemented():
        slots = tuple(PlayerSlot(player=p, decision_period_ticks=DECISION_PERIOD) for p in players)
        m = run_headless_match(config, slots, gd, max_ticks=max_ticks, digest_every=600,
                               tolerate_unimplemented=False)
    return m, dict(m.digests)


def _reject_rate(*players: ScriptedPlayer) -> float:
    issued = sum(p.stats["issued"] for p in players)
    rejected = sum(p.stats["rejected"] for p in players)
    return rejected / max(issued, 1)


@pytest.mark.needs_game_data
def test_scripted_beats_idle_on_park(gd):
    """WS7 acceptance: scripted wins and idle dies in round 4. Idle dies in round 4 to natural rounds alone
    (cumulative RBE 105 through round 3, 190 through round 4); the scripted side must hold those rounds. With its
    eco sends (from round 2) the meta preset kills idle no later than that."""
    cfg = MatchConfig(map_name="park", loadouts=(_loadout("meta"), _loadout("easy")), seed=1)
    defend_only = replace(load_strategy("meta"), eco=EcoPolicy(enabled=False), rushes=())
    bot = ScriptedPlayer(defend_only, gd=gd)
    m, _ = _play(gd, cfg, (ObservationOnly(bot), IdlePlayer()), max_ticks=20 * TICKS_PER_MIN)
    assert m.result is not None and m.result.winner == 0, m.result
    # Idle dies to the round-4 natural bloons, but the round counter can already read 5: the next round starts at
    # min(host-complete + 4.5 s, guest-complete + 4.0 s, ...) (engine_semantics.md §2.4), so a side that clears
    # round 4 quickly starts round 5 while idle's round-4 bloons are still leaking.
    assert m.result.round in (4, 5), m.result
    assert _reject_rate(bot) < 0.01, bot.stats

    bot = ScriptedPlayer(load_strategy("meta"), gd=gd)
    m, _ = _play(gd, cfg, (ObservationOnly(bot), IdlePlayer()), max_ticks=20 * TICKS_PER_MIN)
    assert m.result is not None and m.result.winner == 0 and m.result.round <= 4, m.result
    assert _reject_rate(bot) < 0.01, bot.stats


#: The meta mirror must last at least this many rounds (no early self-collapse). It was 30 ("full length"), but the
#: tuned meta mirror is decided earlier by a legitimate push: the round-13 boosted regrow zebra all-out (hydro_dam,
#: round 14) or the round-18 MOAB plus send pressure (the other maps, rounds 19-21). Harness evidence (scratch/,
#: 5 maps, both sides): no Chipper-Farm-Wizard variant reached round 30 in its mirror, including turtle variants
#: with capped eco and no rushes (they died on rounds 16-24 and lost to the meta); and in a stress test with unlimited
#: cash and no sends at all, a $38k defence (Chipper 4/2 + 3/2, three 2/3 and two 2/1 Wizards) leaks 130 lives to
#: the natural round 20 on hydro_dam and round 23-24 on the_rift/park. The old preset died on round 4 (both sides,
#: to grouped-red eco); 14 keeps that failure (and any collapse before the round-13 all-out) out.
MIRROR_MIN_ROUND = 14


@pytest.mark.slow
@pytest.mark.needs_game_data
@pytest.mark.parametrize("map_name", MAPS)
def test_scripted_vs_scripted_long_deterministic_and_clean(gd, map_name):
    cfg = MatchConfig(map_name=map_name, loadouts=(_loadout("meta"), _loadout("meta")), seed=1, max_round=30)
    runs = []
    for _ in range(2):
        players = (ScriptedPlayer(load_strategy("meta"), gd=gd), ScriptedPlayer(load_strategy("meta"), gd=gd))
        m, digests = _play(gd, cfg, tuple(ObservationOnly(p) for p in players), max_ticks=60 * TICKS_PER_MIN)
        runs.append((m.result, digests, players))
    (r1, d1, p1), (r2, d2, _p2) = runs
    assert d1 == d2 and r1 == r2  # deterministic
    assert r1 is not None and r1.round >= MIRROR_MIN_ROUND, r1  # no early self-collapse (see MIRROR_MIN_ROUND)
    assert _reject_rate(*p1) < 0.01, [p.stats for p in p1]


@pytest.mark.needs_game_data
def test_scripted_easy_vs_meta_runs(gd):
    cfg = MatchConfig(map_name="park", loadouts=(_loadout("easy"), _loadout("meta")), seed=2, max_round=15)
    players = (ScriptedPlayer(load_strategy("easy"), gd=gd), ScriptedPlayer(load_strategy("meta"), gd=gd))
    m, _ = _play(gd, cfg, players, max_ticks=30 * TICKS_PER_MIN)
    assert m.result is not None
    assert _reject_rate(*players) < 0.01, [p.stats for p in players]


@pytest.mark.slow
@pytest.mark.needs_game_data
def test_bot_env_runs_a_full_match(gd):
    cfg = MatchConfig(map_name="park", loadouts=(_loadout("meta"), _loadout("easy")), seed=3)
    env = BotEnv(gd, decision_period_ticks=DECISION_PERIOD, max_ticks=90 * TICKS_PER_MIN,
                 match_options={"tolerate_unimplemented": False})
    with _skip_unimplemented():
        obs = env.reset(cfg, ScriptedPlayer(load_strategy("easy"), gd=gd), bot_index=0)
        bot = BotPlayer(PlayerPolicy(ScriptedPlayer(load_strategy("meta"), gd=gd)))
        bot.reset(env.info())
        done = False
        while not done:
            step = env.step(bot.act(obs))
            obs, done = step.obs, step.done
    assert step.info["result"] is not None or step.info["tick"] >= 90 * TICKS_PER_MIN


@pytest.mark.slow
@pytest.mark.needs_game_data
def test_sim_backend_parallel_equals_serial(gd):
    from bloonsim.match.parallel import WhatIfJob, run_what_ifs

    cfg = MatchConfig(map_name="park", loadouts=(_loadout("meta"), _loadout("meta")), seed=4)
    players = (ScriptedPlayer(load_strategy("meta"), gd=gd), ScriptedPlayer(load_strategy("meta"), gd=gd))
    m, _ = _play(gd, replace(cfg, max_round=None), players, max_ticks=2 * TICKS_PER_MIN)
    with _skip_unimplemented():
        from bloonsim.match.snapshot import to_bytes

        state = to_bytes(m.state)
        jobs = [WhatIfJob(state_bytes=state, horizon_ticks=60 + 6 * i, tag=f"job{i}") for i in range(100)]
        parallel = SimBackend(gd, workers=2).run(jobs)
        serial = run_what_ifs(jobs, workers=0, gd=gd)
    assert parallel == serial
    assert [r.tag for r in parallel] == [j.tag for j in jobs]
