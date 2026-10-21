"""Session P against the simulator, the whole recording (ROADMAP A1 private row, A2-A5, A7, A8, A10, A11, A14 R8).
[sim-p-audit]

``private_wattle_P1`` (``validation/btdb_20261021_163615_wattle_resorts_Assault_m1.btrace``, recorder v5, a live
online private match, 18 168 frames): the recording client is the guest (slot 1 authoritative, slot 0 its mirror of
the opponent). ``bloonsim.trace.diff`` runs it in client mode (``MatchConfig.local_slot`` 1, host slot 0): the local
field's cash, income, income timer, lives, powers, sends and bank balance are computed and compared on every frame;
the mirror takes SetCash / SetLives / upgrade RNGs from the trace and its cash / income / global lock are not
compared; the guest's round-start timers come from the recorded ``SHostStartingARound`` messages
(``HostRoundScheduled(round, threshold)``) after its own round-1 timer.

Result: **NO DIVERGENCE on either slot through frame 17972** (every tower, weapon, task, bloon, aircraft, timer,
tracker, sent queue, the bank balance, the local economy and lives). The first and only difference is the game-over
frame 17973: the local lives reach 0 in its bloon phase and the game stops the round (``round.active`` 0) and skips
the rest of the tick (the farm's and the Heli's weapon timers are not advanced, the Heli's weapon targets are
cleared), while the sim runs the tick to its end and reports ``MatchResult(winner=0, reason="lives")`` for that tick.
The recording goes on to 18168 with the frozen game; nothing else moves. (The diff's standard tolerance: 1e-5
relative, positions with the float32 floor ``trace.view.POS_ABS_TOL``. At a near-exact 1e-12 the trace is clean to
17376 after [p-wave]; the first excess, a mirror Super Monkey projectile's x at 17377 by 2.6e-4, is the [verify1]
side-local projectile integration; ``test_private_park_economy.py`` runs the near-exact replay through round 15.)

What the diff pins (each fact has its own test in ``test_private_park_economy.py`` / ``test_private_park_powers.py``
or a unit test): the client mode (``tests/trace/test_client_mode.py``), the local send entering the mirror's queue in
its purchase tick, the guest's timers, 49 income payouts, 27 local send costs, the bank's deposits / interest / cap,
the Monkey Glue press-before-decrement and late tasks, the Heli's FollowPlayer flight on the recorded target and its
Pursuit over regrow bloons with the two regrow redirects ([p-pursuit]: ``tests/verify/test_heli_pursuit_regrow.py``),
the hover collections with the cursor between samples ([p-hover], ``trace.inputs``).
"""

from __future__ import annotations

import pytest

from tests.trace_real._traces import needs, path

KEY = "private_wattle_P1"
#: the game-over frame: the local lives reach 0 in its bloon phase (the real game freezes there; the sim ends the
#: match in that tick)
GAME_OVER = 17973
pytestmark = [needs(KEY), pytest.mark.slow]


def _offset() -> int:
    from bloonsim.trace import dataset as DS

    return int(DS.open_context(path(KEY)).offset)


def test_p_trace_clean_through_the_game_over_frame():
    from bloonsim.trace import diff

    rep = diff.run([str(path(KEY)), "--max-ticks", str(GAME_OVER - 1 - _offset())])
    assert not rep.diverged, rep.format(5)
    assert rep.frames_compared == 2 * (GAME_OVER - 1 - _offset()) or rep.last_tick == GAME_OVER - 1
    assert any("client mode (MatchConfig.local_slot 1)" in n for n in rep.notes)
    assert any("43 SHostStartingARound arrivals" in n for n in rep.notes)
    assert any("1 late power uses" in n for n in rep.notes)


def test_p_trace_differs_only_in_the_game_over_frame():
    """``--scan``: the first divergence is frame 17973 on the local slot (``round.active`` 0 in the game), every
    scanned difference is in that one frame (the frozen weapon timers / targets of the game-over tick), and the sim's
    match ended there with the local player out of lives."""
    from bloonsim.trace import diff

    rep = diff.run([str(path(KEY)), "--scan"])
    assert rep.diverged and (rep.tick, rep.slot) == (GAME_OVER, 1) and rep.first.path == "round.active"
    assert rep.first.real == 0 and rep.first.sim == 1
    assert all(e.tick == GAME_OVER and e.last == GAME_OVER for e in rep.scan.values()), rep.format(10)
    paths = {k[1] for k in rep.scan}  # generic paths
    assert paths <= {"round.active", "towers.*.weapons.*.timer", "aircraft.*.weapons.*.timer",
                     "aircraft.*.weapons.*.target"}, paths
    assert any("result MatchResult(winner=0, reason='lives'" in n for n in rep.notes)
