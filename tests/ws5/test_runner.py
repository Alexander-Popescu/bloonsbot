"""RealtimePacer, drive and run_headless (WORK_BREAKDOWN §2 WS5 "Pacing")."""

from __future__ import annotations

from bloonsim.constants import DT
from bloonsim.match.actions import SendBloons
from bloonsim.match.config import Loadout, MatchConfig
from bloonsim.match.runner import PlayerSlot, RealtimePacer, drive, run_headless, run_headless_match, start_players
from bloonsim.players.idle import IdlePlayer

from . import _fakes


class ScriptPlayer:
    """Test player: returns ``script[tick]`` at that tick; records what it saw."""

    name = "script"

    def __init__(self, script: dict[int, list] | None = None) -> None:
        self.script = dict(script or {})
        self.seen: list[int] = []
        self.results: list = []
        self.info = None

    def reset(self, info) -> None:  # noqa: ANN001
        self.info = info

    def act(self, obs):  # noqa: ANN001, ANN201
        self.seen.append(obs.tick)
        self.results.extend(obs.action_results)
        return self.script.get(obs.tick, ())


# ---- pacer ----

def test_pacer_speed1_at_most_6_ticks_per_frame():
    p = RealtimePacer(dt=DT)
    assert p.ticks_due(0.25) == 6  # excess dropped
    assert p._carry == 0.0
    assert p.ticks_due(1.0) == 6
    for wall in (0.001, 0.01, 0.0166, 0.05, 0.1, 0.11, 0.5, 3.0):
        assert 0 <= p.ticks_due(wall) <= 6


def test_pacer_60fps_one_tick_per_frame_on_average():
    p = RealtimePacer(dt=DT)
    n = sum(p.ticks_due(1 / 60) for _ in range(600))
    assert 595 <= n <= 600


def test_pacer_carries_fractions_and_pause():
    p = RealtimePacer(dt=DT)
    assert p.ticks_due(DT / 2) == 0
    assert p.ticks_due(DT / 2 + 1e-6) == 1
    p.paused = True
    assert p.ticks_due(1.0) == 0
    p.paused = False
    p.speed = 0.0
    assert p.ticks_due(1.0) == 0


def test_pacer_faster_speeds_scale_the_cap():
    p = RealtimePacer(dt=DT, speed=8.0)
    assert p.ticks_due(0.25) == 48
    p = RealtimePacer(dt=DT, speed=2.0)
    assert p.ticks_due(1 / 60) in (1, 2) and p.ticks_due(1.0) == 12


def _paced_run(fgd, opts, speed: float, until: int):  # noqa: ANN001
    from bloonsim.match.match import Match

    cfg = MatchConfig(map_name="park", loadouts=(Loadout(("DartMonkey",)),) * 2, seed=4)
    m = Match.new(cfg, fgd, **opts)
    slots = (PlayerSlot(ScriptPlayer({1000: [SendBloons("RedGroup1")]})),
             PlayerSlot(ScriptPlayer({1001: [SendBloons("RedGroup1")]}), reaction_delay_ticks=3))
    start_players(m, slots)
    pacer = RealtimePacer(dt=DT, speed=speed)
    frames = 0
    while m.tick < until:
        n = min(pacer.ticks_due(1 / 60), until - m.tick)
        drive(m, slots, n)
        frames += 1
    return m, frames


def test_speed_1_and_8_reach_the_same_digest(fgd, fakes):
    a, fa = _paced_run(fgd, fakes, 1.0, 1500)
    b, fb = _paced_run(fgd, fakes, 8.0, 1500)
    assert a.tick == b.tick == 1500 and a.digest() == b.digest()
    assert fb < fa / 4
    assert a.state.players[0].stats.get("sends") == 1 and a.state.players[1].stats.get("sends") == 1


# ---- drive ----

def test_drive_decision_period_and_reaction_delay(new_match):
    m = new_match(match_options=_fakes.STATIC_ROUNDS)
    m.state.round.current = 2
    for s in m.state.sides:
        s.round.round = 2
    p0 = ScriptPlayer({4: [SendBloons("RedGroup1")]})
    p1 = ScriptPlayer()
    slots = (PlayerSlot(p0, decision_period_ticks=2, reaction_delay_ticks=5), PlayerSlot(p1, decision_period_ticks=3))
    start_players(m, slots)
    drive(m, slots, 12)
    assert p0.seen == [0, 2, 4, 6, 8, 10] and p1.seen == [0, 3, 6, 9]
    (res,) = m.state.action_results
    assert res.tick == 9 and res.accepted  # stamped obs.tick + 5
    assert len(p0.results) == 1 and p0.results[0].tick == 9  # delivered in the observation after it applied
    assert p0.info.player == 0 and p1.info.player == 1


def test_run_headless_limit(fgd, fakes):
    cfg = MatchConfig(map_name="park", loadouts=(Loadout(("DartMonkey",)),) * 2)
    slots = (PlayerSlot(IdlePlayer(), decision_period_ticks=60), PlayerSlot(IdlePlayer(), decision_period_ticks=60))
    r = run_headless(cfg, slots, fgd, max_ticks=700, **fakes)
    assert r.reason == "limit" and r.tick == 700 and r.winner is None
    cfg2 = MatchConfig(map_name="park", loadouts=(Loadout(("DartMonkey",)),) * 2, max_ticks=300)
    m = run_headless_match(cfg2, slots, fgd, **fakes)
    assert m.result.reason == "limit" and m.tick == 300


def test_run_headless_to_a_loser(fgd, fakes):
    """Sends leak at once with the fake spawner, so a player that keeps sending wins on lives."""
    cfg = MatchConfig(map_name="park", loadouts=(Loadout(("DartMonkey",)),) * 2)

    class Spammer(ScriptPlayer):
        def act(self, obs):  # noqa: ANN001, ANN201
            return [SendBloons("RedGroup1")] if obs.round >= 2 and obs.me.cash >= 25 else ()

    slots = (PlayerSlot(Spammer(), decision_period_ticks=10), PlayerSlot(IdlePlayer(), decision_period_ticks=60))
    r = run_headless(cfg, slots, fgd, max_ticks=20_000, **fakes)
    assert r.reason == "lives" and r.winner == 0
