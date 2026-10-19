"""Decision layer fixes of docs/review/strategic_review_2.md §2.1 and §2.3: fork horizons from the rush's slowest
bloon, the unresolved verdict, opponent lives and powers from the Observation only."""

from __future__ import annotations

import pytest

from bloonsim.decision.config import SearchConfig, preset
from bloonsim.match.config import Loadout, MatchConfig

META = ("Bloonchipper", "BananaFarm", "MonkeyApprentice")


def _state(gd, *, my_cash=650.0, opp_cash=650.0, my_lives=150, opp_lives=150, rnd=6, reducers=(0, 0)):
    """Empty boards on Park, no natural waves left in the current round. ``reducers``: per player, rounds taken off
    every send's unlock round (``PlayerState.send_unlock_reducers``, the COBRA Offensive Push list), so blimp sends
    are buyable at a round whose natural waves an empty board survives."""
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    cfg = MatchConfig(map_name="park", loadouts=(Loadout(META), Loadout(META)), seed=1)
    sc = Scenario(config=cfg, round=rnd, time_into_round=0.0,
                  players=(PlayerSpec(cash=my_cash, income=300.0, lives=my_lives),
                           PlayerSpec(cash=opp_cash, income=300.0, lives=opp_lives)),
                  natural_waves="none")
    ms = build_state(sc, gd)
    for i, r in enumerate(reducers):
        ms.players[i].send_unlock_reducers = int(r)
    return ms


def _tail_s(job, rush, gd) -> float:
    from bloonsim.analysis._core import ticks_to_secs
    from bloonsim.analysis.coverage import rush_span_ticks

    return ticks_to_secs(job.horizon_ticks - job.start_tick_offset - rush_span_ticks(rush, gd))


# ---------------------------------------------------------------------------------------------------------------
# (a) horizon from the rush
# ---------------------------------------------------------------------------------------------------------------

@pytest.mark.needs_game_data
def test_horizon_covers_the_slowest_bloon(gd):
    from bloonsim.analysis.coverage import rush_cross_s, rush_job, sent_route_length
    from bloonsim.analysis.sends import Rush

    ms = _state(gd)
    assert sent_route_length(gd, ms, 0) == pytest.approx(1046.0, abs=0.5)  # Park's sent route
    bfb = Rush.homogeneous("BFBSpaced1", 1)
    pink = Rush.homogeneous("PinkGroup1", 5)
    t_bfb = _tail_s(rush_job(bfb, 0, gd, sim_s=15.0, state=ms), bfb, gd)
    t_pink = _tail_s(rush_job(pink, 0, gd, sim_s=15.0, state=ms), pink, gd)
    # a BFB (45 x 9/14-scaled base speed x (0.25 + 0.05) = 13.5 px/s) needs ~77 s for 1046 px
    assert rush_cross_s(bfb, gd, 1046.0, 6) == pytest.approx(1046.0 / 13.5, rel=1e-3)
    assert t_bfb > 50.0
    # pinks are fast, but a pink popped at the entrance ends as a red (47.25 px/s: 22 s for 1046 px): near the old
    # 15 s, far below the BFB
    assert 15.0 <= t_pink < 30.0
    # Bloon Boost shortens it (x1.2 for 12 s), the pre-fix rule is still available, sim_s stays a floor
    boosted = Rush(sends=bfb.sends, boost=True)
    assert _tail_s(rush_job(boosted, 0, gd, sim_s=15.0, state=ms), boosted, gd) < t_bfb
    assert _tail_s(rush_job(bfb, 0, gd, sim_s=15.0, state=ms, auto_horizon=False), bfb, gd) == pytest.approx(15.0)
    assert _tail_s(rush_job(pink, 0, gd, sim_s=40.0, state=ms), pink, gd) == pytest.approx(40.0)
    # deterministic, and the stateless fallback is at least as long (the longest sent route of any map)
    assert rush_job(bfb, 0, gd, state=ms) == rush_job(bfb, 0, gd, state=ms)
    assert rush_job(bfb, 0, gd).horizon_ticks >= rush_job(bfb, 0, gd, state=ms).horizon_ticks


# ---------------------------------------------------------------------------------------------------------------
# (d) no privileged reads
# ---------------------------------------------------------------------------------------------------------------

class _NoState:
    """A bound match whose true state must not be read."""

    @property
    def state(self):
        raise AssertionError("privileged read of the true match state")


@pytest.mark.needs_game_data
def test_kill_signature_reads_only_the_observation(gd):
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.match.match import Match
    from bloonsim.match.observation import build_observation

    m = Match.new(MatchConfig(map_name="park", seed=1, loadouts=(Loadout(META), Loadout(META))), gd)
    m.state.players[1].lives = 77
    obs = build_observation(m.state, gd, 0, m.state.config.visibility[0], 0)
    assert obs.opponent.lives == 77  # VisibilityConfig default: EXACT (shown in the HUD)
    p = SearchPlayer(preset("default"), gd=gd)
    p._match = _NoState()
    sig = p._kill_signature(obs, 1000.0)
    assert 77 in sig
    # hidden lives: the last value the opponent model saw, never the true field
    from bloonsim.decision.opponent import OpponentModel
    from bloonsim.match.config import Visibility, VisibilityConfig

    hidden = build_observation(m.state, gd, 0, VisibilityConfig(opponent_lives=Visibility.HIDDEN), 0)
    assert hidden.opponent.lives is None
    p.model = OpponentModel(gd, 0)
    p.model.lives = 120
    assert 120 in p._kill_signature(hidden, 1000.0)


@pytest.mark.needs_game_data
def test_belief_takes_opponent_lives_and_powers_from_observations(gd):
    from bloonsim.decision.belief import build_belief
    from bloonsim.decision.opponent import OpponentModel
    from bloonsim.match.actions import ActivatePower
    from bloonsim.match.match import Match

    m = Match.new(MatchConfig(map_name="park", seed=1, loadouts=(Loadout(META), Loadout(META))), gd)
    model = OpponentModel(gd, 0)
    tb = next(t.power for t in m.state.players[1].powers if t.power == "TowerPower_Boost")
    while m.state.tick < 4000:
        if m.state.tick == 3000:
            m.submit(1, [ActivatePower(tb)])
        m.step(10)
        model.update(m.observe(0), m.state)
    seen = m.state.players[1].lives
    m.state.players[1].lives = seen - 7  # changed after the last observation: the belief must not see it
    b = build_belief(m.state, gd, 0, model, SearchConfig())
    assert b.players[1].lives == seen == model.lives
    true = {t.power: (t.uses, t.elapsed) for t in m.state.players[1].powers}
    derived = {t.power: (t.uses, t.elapsed) for t in b.players[1].powers}
    assert true[tb][0] == 1 and derived == true
    assert [p for _, p in model.activations] == [tb]
