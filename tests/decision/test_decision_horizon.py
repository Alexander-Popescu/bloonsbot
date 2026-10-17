"""Decision layer fixes of docs/review/strategic_review_2.md §2.1 and §2.3: fork horizons from the rush's slowest
bloon, the unresolved verdict, opponent lives and powers from the Observation only."""

from __future__ import annotations

import dataclasses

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


class _LegacyHorizon:
    """Inline executor with the pre-fix horizon (rush start + spawn span + 15 s): forks of slow rushes end with the
    rush still on the field."""

    def __init__(self) -> None:
        from bloonsim.decision.executor import InlineExecutor

        self._ex = InlineExecutor()
        self.stats = self._ex.stats

    def run(self, state, gd, rollouts):
        from bloonsim.analysis._core import secs_to_ticks
        from bloonsim.analysis.coverage import rush_span_ticks
        from bloonsim.analysis.sends import Rush

        out = []
        for r in rollouts:
            j = r.job
            if j.sends:
                h = j.start_tick_offset + rush_span_ticks(Rush(sends=j.sends), gd) + secs_to_ticks(15.0)
                r = dataclasses.replace(r, job=dataclasses.replace(j, horizon_ticks=min(h, j.horizon_ticks)))
            out.append(r)
        return self._ex.run(state, gd, out)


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
# (b) unresolved threat forks fail
# ---------------------------------------------------------------------------------------------------------------

@pytest.mark.needs_game_data
def test_unresolved_threat_fork_is_failing(gd):
    from bloonsim.decision.executor import InlineExecutor
    from bloonsim.decision.search import threat_check

    # 1000 lives: tolerance 300, so the natural waves leaking on our empty board never break us; only a rush can
    ms = _state(gd, opp_cash=2600.0, my_lives=1000, reducers=(0, 16))
    cfg = SearchConfig(threat_variants=8, threat_boosted=0)
    rep = threat_check(ms, gd, 0, cfg, _LegacyHorizon(), opp_cash=2600.0, opp_income=300.0)
    bfb = next(e for e in rep.evaluated if e.option.variant.startswith("BFB"))
    # the old horizon ends long before the BFB arrives: no life lost, rush still alive -> unresolved, failing
    assert not bfb.result.resolved and bfb.unresolved and bfb.lost(0) == 0 and not bfb.result.dead[0]
    assert bfb in rep.failing and not rep.safe and rep.unresolved >= 1
    # real breaks rank before unresolved forks
    ranks = [e.unresolved for e in rep.failing]
    assert ranks == sorted(ranks)
    # with the rush horizon the same fork resolves: the BFB crosses and kills us
    rep2 = threat_check(ms, gd, 0, cfg, InlineExecutor(), opp_cash=2600.0, opp_income=300.0)
    bfb2 = next(e for e in rep2.evaluated if e.option.key == bfb.option.key)
    assert bfb2.result.resolved and bfb2.result.dead[0] and bfb2 in rep2.failing


@pytest.mark.needs_game_data
def test_fix_search_treats_unresolved_as_not_held(gd):
    from bloonsim.analysis._core import ForkResult
    from bloonsim.analysis.sends import Rush, RushOption
    from bloonsim.decision.search import DefenceCandidate, Evaluated, ThreatReport, _breaks, fix_search

    def fr(lost: int, resolved: bool, dead: bool = False) -> ForkResult:
        return ForkResult(lives_lost=(lost, 0), first_leak_tick=(None, None), dead=(dead, False),
                          death_tick=(None, None), end_tick=100, start_tick=0, decided=resolved,
                          reason="cleared" if resolved else "horizon", sends_bought=1, sends_rejected=0,
                          rejected_reasons=(), lives_end=(150 - lost, 150), wall_s=0.0, resolved=resolved)

    assert _breaks(fr(0, False), 0, 10) and not _breaks(fr(0, True), 0, 10) and _breaks(fr(11, True), 0, 10)

    class Fake:
        def __init__(self, results):
            self.results = results

        def run(self, state, gd, rollouts):
            return [self.results[r.tag] for r in rollouts]

    opt = RushOption(rush=Rush.homogeneous("BFBSpaced1", 1), variant="BFBSpaced1", count=1, cost=2500.0, eco=0.0,
                     rbe=3164, timing="burst", purchase_ticks=(0,))
    report = ThreatReport(tick=0, safe=False, tolerance=10, evaluated=[], failing=[Evaluated(opt, fr(0, False))],
                          opp_cash=0.0, opp_income=0.0, unresolved=1)
    cands = [DefenceCandidate((), 100.0, "still-unresolved"), DefenceCandidate((), 300.0, "resolves")]
    ms = _state(gd)  # only read by rush_job (map, round); the fake executor returns the results
    rep = fix_search(ms, gd, 0, SearchConfig(fix_threats=1), Fake({"still-unresolved": fr(0, False),
                                                                    "resolves": fr(3, True)}), report, cands)
    table = {label: held for label, _, held, _ in rep.table}
    assert table == {"still-unresolved": False, "resolves": True}
    assert rep.choice is not None and rep.choice.label == "resolves" and rep.held_all


# ---------------------------------------------------------------------------------------------------------------
# (c) blimp kills are found
# ---------------------------------------------------------------------------------------------------------------

@pytest.mark.needs_game_data
def test_kill_check_finds_lethal_blimp_rush(gd):
    """Opponent with an empty board and 1000 lives (x1.15 margin = 1150): no affordable non-blimp rush is lethal
    (5 ceramics, a MOAB: < 700 RBE); one BFB (3164 RBE, ~78 s to cross Park) is. The pre-fix 30 s horizon ended
    every BFB fork with the BFB still on the track."""
    from bloonsim.decision.executor import InlineExecutor
    from bloonsim.decision.search import kill_check

    ms = _state(gd, my_cash=2600.0, opp_lives=1000, reducers=(16, 0))
    cfg = SearchConfig(kill_variants=8, kill_boosted=0, kill_refine=0)
    rep = kill_check(ms, gd, 0, cfg, InlineExecutor(), cash=2600.0, income=300.0)
    assert not rep.already
    assert rep.lethal and rep.option is not None and rep.option.variant.startswith("BFB")
    assert rep.unresolved == 0
    # the old horizon: nothing lethal, and the BFB fork is counted as unresolved
    old = kill_check(ms, gd, 0, cfg, _LegacyHorizon(), cash=2600.0, income=300.0)
    assert not old.lethal and old.unresolved >= 1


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
