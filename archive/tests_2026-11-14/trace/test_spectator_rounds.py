"""[spectator] Spectating traces (Battles TV, both fields mirrors): round starts, tower reseeds and lives are inputs
derived from the trace (``MatchConfig.spectator``); an authoritative trace keeps the sim's own round scheduler.

The synthetic spectating trace is a sim run in spectator mode where round 1 starts at tick 367 (not 360, the
InitialRoundDelay of the scheduler) together with the host message's tower reseed, exported with the game recorder's
format; the inputs re-derived from it replay without divergence. Needs the decrypted game data."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from bloonsim.match import actions as A
from bloonsim.trace import inputs as I
from bloonsim.trace.diff import run_diff
from bloonsim.trace.reader import Frame, Trace
from bloonsim.trace.sim_export import export_match
from bloonsim.trace.view import Names

TICKS = 420
START = 367  # the round record's first round-1 frame on both mirrors (the host message's arrival)
TOWERS = ("DartMonkey", "TackTower")


def _config(spectator: bool):
    from bloonsim.match.config import Loadout, MatchConfig

    lo = Loadout(TOWERS)
    return MatchConfig(map_name="park", loadouts=(lo, lo), seed=3, spectator=spectator)


def _spot(gd, side, tower: str) -> tuple[float, float]:
    from bloonsim.engine import placement

    for y in range(40, 300, 20):
        for x in range(20, 230, 20):
            if placement.can_place(side, gd, "park", tower, float(x), float(y)).ok:
                return float(x), float(y)
    raise AssertionError("no placement spot on park")


def _run(gd, spectator: bool, path):
    """A match with one Dart Monkey per field (ticks 5 / 6); in spectator mode round 1 and the reseed at START."""
    from bloonsim.match.match import Match

    m = Match.new(_config(spectator), gd)
    spots = [_spot(gd, m.state.sides[p], "DartMonkey") for p in (0, 1)]
    script = {5: [(0, A.PlaceTower("DartMonkey", *spots[0]))], 6: [(1, A.PlaceTower("DartMonkey", *spots[1]))]}
    if spectator:
        script[START] = [(0, A.HostRoundScheduled(2)), (0, A.HostStartRound(1)), (1, A.HostStartRound(1))]

    def before(match) -> None:
        for p, a in script.get(match.tick, ()):
            match.submit(p, [a])

    export_match(m, path, TICKS, before_step=before)
    assert all(r.accepted for r in m.state.action_results), [r for r in m.state.action_results if not r.accepted]
    return m


@pytest.fixture(scope="module")
def spectating_trace(gd, tmp_path_factory):
    path = tmp_path_factory.mktemp("spec") / "spectating.btrace"
    return path, _run(gd, True, path)


@pytest.fixture(scope="module")
def authoritative_trace(gd, tmp_path_factory):
    path = tmp_path_factory.mktemp("auth") / "authoritative.btrace"
    return path, _run(gd, False, path)


def _rounds_and_rngs(path):
    out: dict[int, dict[int, tuple[int, list[int]]]] = {}
    for fr in Trace.open(path).frames():
        out.setdefault(fr.tick, {})[fr.slot] = (fr.round["round"], [int(t["rng"]) for t in fr.towers])
    return out


def test_synthetic_spectating_trace_starts_round_1_and_reseeds_at_367(spectating_trace):
    path, _ = spectating_trace
    by = _rounds_and_rngs(path)
    assert by[START - 1][0][0] == by[START - 1][1][0] == 0  # no scheduler: nothing at 360
    assert by[START][0][0] == by[START][1][0] == 1  # both fields at once (CGameScreen::StartRound)
    # ReSeedTowers: one Lehmer-16807 sequence from 1, slot 0's tower first (ES §7.2)
    assert by[START][0][1] == [16807] and by[START][1][1] == [282475249]
    assert by[START - 1][0][1] != [16807] and by[START - 1][1][1] != [282475249]  # clock-seeded until then


def test_spectator_inputs_are_derived_and_replay_without_divergence(gd, spectating_trace):
    path, _ = spectating_trace
    tr = Trace.open(path)
    acts, notes = I.derive_actions(tr.frames(), lambda: Names.of_trace(tr), gd, spectator=True)
    host = [(a.tick, a.player, a.action) for a in acts
            if isinstance(a.action, (A.HostStartRound, A.HostRoundScheduled, A.SetLives))]
    assert host == [(START, 0, A.HostStartRound(1)), (START, 0, A.HostRoundScheduled(0)),
                    (START, 1, A.HostStartRound(1))]
    assert any("1 SHostStartingARound arrivals" in n for n in notes)
    rep = run_diff(tr.frames(), lambda: Names.of_trace(tr), gd, _config(True), acts, tol=0.0)
    assert not rep.diverged, rep.format()
    assert rep.frames_compared == 2 * TICKS and not rep.rejected


#: frame (export numbering: the frame after the step of state.tick t is frame t) in which the scheduler's round-1
#: timer (InitialRoundDelay 6 s, float32 accumulation) starts round 1; the game records it as frame 360 (offset 1)
SCHED = 359


def test_spectating_trace_with_the_real_scheduler_diverges_at_the_timer(gd, spectating_trace):
    """Without spectator mode the sim's own round-1 timer starts the round (and reseeds) before the trace's 367."""
    path, _ = spectating_trace
    tr = Trace.open(path)
    acts, _ = I.derive_actions(tr.frames(), lambda: Names.of_trace(tr), gd)
    assert not [a for a in acts if isinstance(a.action, (A.HostStartRound, A.HostRoundScheduled, A.SetLives))]
    # [a0] the spectator export lists no scheduler timer while the authoritative config has its round-1 timer from
    # tick 0: compare as diff.main does a spectating trace (SPECTATOR_IGNORE includes the round-start timers)
    from bloonsim.trace.diff import SPECTATOR_IGNORE

    rep = run_diff(tr.frames(), lambda: Names.of_trace(tr), gd, _config(False), acts, tol=0.0,
                   ignore=SPECTATOR_IGNORE)
    assert rep.diverged and rep.tick == SCHED
    assert "round.round" in [d.path for d in rep.differences]


def test_authoritative_trace_keeps_the_scheduler(gd, authoritative_trace):
    path, m = authoritative_trace
    by = _rounds_and_rngs(path)
    assert by[SCHED - 1][0][0] == 0 and by[SCHED][0][0] == by[SCHED][1][0] == 1  # the host's timer
    assert by[SCHED][0][1] == [16807] and by[SCHED][1][1] == [282475249]  # host StartRound reseeds
    tr = Trace.open(path)
    assert not tr.match.get("spectating")
    acts, _ = I.derive_actions(tr.frames(), lambda: Names.of_trace(tr), gd)
    assert not [a for a in acts if isinstance(a.action, (A.HostStartRound, A.HostRoundScheduled, A.SetLives))]
    rep = run_diff(tr.frames(), lambda: Names.of_trace(tr), gd, _config(False), acts, tol=0.0)
    assert not rep.diverged, rep.format()


def test_host_actions_need_spectator_mode(gd):
    from bloonsim.match.actions import RejectReason
    from bloonsim.match.match import Match

    m = Match.new(_config(False), gd)
    m.submit(0, [A.HostStartRound(1), A.HostRoundScheduled(1), A.SetLives(3)])
    m.step()
    assert [r.reason for r in m.state.action_results] == [RejectReason.UNSUPPORTED] * 3
    assert m.state.players[0].lives == int(gd.rules.start_lives)


def test_spectator_lives_come_only_from_set_lives(gd):
    """CGame::ApplyPlayerDamage returns at once on a mirror: leaks cost nothing; event 9 (SetLives) sets the value."""
    from bloonsim.match.match import Match

    start = int(gd.rules.start_lives)
    m = Match.new(_config(True), gd)
    m.submit(0, [A.HostStartRound(1)], at_tick=0)
    ref = Match.new(_config(False), gd)
    for _ in range(60 * 40):
        m.step()
        ref.step()
        if ref.state.players[0].lives < start:
            break
    assert ref.state.players[0].lives < start  # the authoritative field leaked
    assert m.state.sides[0].round.round == 1 and m.state.players[0].lives == start
    assert not m.state.round.timers  # no fail-safe timer, no host scheduling
    m.submit(1, [A.SetLives(start - 7)])
    m.step()
    assert m.state.players[1].lives == start - 7 and m.state.players[0].lives == start


# ---- derivation details (no game data) ----------------------------------------------------------------------------
def _names():
    return SimpleNamespace(tower=lambda flag: "?", power=lambda key: "?", classes=None)


def _tower(tid: int, rng: int) -> dict:
    return {"id": tid, "type": 1, "removed": 0, "x": 0.0, "y": 0.0, "target_mode": 1, "ul0": 0, "ul1": 0,
            "rng": rng, "weapons": []}


def test_lives_changes_become_set_lives():
    def fr(t, lives):
        return Frame(slot=1, tick=t, frame={}, player={"lives": lives})

    acts, _ = I.derive_actions([fr(1, 150), fr(2, 150), fr(3, 149), fr(4, 149), fr(5, 145)], _names, None,
                               spectator=True)
    assert [(a.tick, a.player, a.action) for a in acts] == [(3, 1, A.SetLives(149)), (5, 1, A.SetLives(145))]
    acts, _ = I.derive_actions([fr(1, 150), fr(3, 149)], _names, None)
    assert not acts


def test_message_scan_finds_timers_and_reseeds_whose_timer_was_dropped():
    """A new timer (elapsed == dt, not in the first frame) is an arrival; so is a tower RNG reset to the ReSeedTowers
    sequence with no new timer (AddTimer dropped a later-firing timer). Plain draws after a reseed are not."""
    from bloonsim.constants import DT
    from bloonsim.f32 import f32
    from bloonsim.rng import minstd_next

    dt = f32(DT)

    def fr(slot, t, rngs, timers=()):
        return Frame(slot=slot, tick=t, frame={}, towers=[_tower(10 * slot + i, r) for i, r in enumerate(rngs)],
                     timers=[{"threshold": th, "elapsed": el, "round": r} for th, el, r in timers])

    x1, x2 = 16807, 282475249
    frames = [fr(0, 1, [], [(6.0, dt, 1)]), fr(1, 1, []),
              fr(0, 2, [111], [(6.0, 2 * dt, 1)]), fr(1, 2, [222]),
              fr(0, 3, [x1], [(22.5, dt, 2)]), fr(1, 3, [x2]),  # timer + reseed
              fr(0, 4, [minstd_next(x1)]), fr(1, 4, [x2]),  # a draw: no reseed
              fr(0, 5, [x1]), fr(1, 5, [minstd_next(x2)]),  # back to x1: reseed without a timer
              fr(0, 6, [x1]), fr(1, 6, [minstd_next(x2)])]  # nothing changed
    sc = I.SpectatorMessageScan()
    for f in frames:
        sc.feed(f)
    assert sc.result() == [(3, 2, "timer+reseed"), (5, 0, "reseed")]


def test_message_scan_ignores_upgrade_rngs_and_needs_one_sequence_over_both_fields():
    """[fix-tool2] Mine trace t11925: an upgrade sets the owner's tower RNG (event 17), here x_3 + one draw after the
    mirror's x_3 + three draws; read as a reseed it shifted every tower. An upgraded tower does not take part, a reseed
    needs the indices j to run upwards over slot 0's then slot 1's towers, and a real reseed in the frame of an upgrade
    (swamp t8399) is still found."""
    from bloonsim.rng import minstd_next as n

    x1, x2, x3 = 16807, 282475249, 1622650073

    def tw(tid, rng, ul0=0):
        return dict(_tower(tid, rng), ul0=ul0)

    def run(frames):
        sc = I.SpectatorMessageScan()
        for f in frames:
            sc.feed(f)
        return sc.result()

    def fr(slot, t, towers):
        return Frame(slot=slot, tick=t, frame={}, towers=towers)

    upgrade = [fr(0, 1, [tw(1, x1), tw(2, n(n(n(x3))))]), fr(1, 1, []),
               fr(0, 2, [tw(1, x1), tw(2, n(x3), ul0=1)]), fr(1, 2, [])]
    assert run(upgrade) == []
    wrong_order = [fr(0, 1, [tw(1, n(x2)), tw(2, n(n(x1)))]), fr(1, 1, []),
                   fr(0, 2, [tw(1, x2), tw(2, n(x1))]), fr(1, 2, [])]  # each went back, but j = 2 before j = 1
    assert run(wrong_order) == []
    reseed_and_upgrade = [fr(0, 1, [tw(1, n(x1))]), fr(1, 1, [tw(5, 123), tw(6, n(n(x3)))]),
                          fr(0, 2, [tw(1, x1)]), fr(1, 2, [tw(5, 456, ul0=1), tw(6, x3)])]
    assert run(reseed_and_upgrade) == [(2, 0, "reseed")]
