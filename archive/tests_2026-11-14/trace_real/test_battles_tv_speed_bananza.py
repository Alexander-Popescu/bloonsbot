"""End-to-end: the Battles TV (spectating) Speed Bananza trace matches the simulator.

Trace 9 (``battles_tv/btdb_20261017_164552_swamp_Arena_m1``, swamp, Speed_Bananza, both fields mirrors; cash and
income are lagging network copies and are not compared).

* ``test_battles_tv_speed_bananza_matches_until_the_round_1_reseed`` (through tick 359): A4/G4 (a send into an empty
  queue ticks in its arrival tick: tick 38), the Red Hot Spikes placement derived from the spike pile (tick 182), the
  spectator global power lock (not compared) and the Monkey Farmer (placed at tick 250, collections from tick 294).
  Written when tick 360 still differed (the spectator's tower reseed 7 ticks after the round start), which
  ``MatchConfig.spectator`` has modelled since (ES "Verified against real trace", Battles TV entry).
* ``test_battles_tv_speed_bananza_powers_clean_through_2972`` (ROADMAP A7, Phase A plan §5 row ``sim-a-powers``):
  through tick 2972: six Red Hot Spikes uses (field 0: 182, 657, 982; field 1: 346, 627, 935; placement, spread seed
  0, pile persistence across rounds) and two Bloon Boost windows (player 1 at 1348 onto field 0, player 0 at 1438 onto
  field 1: the spawn window, the children's copies of ``BloonSpeedBoost`` / ``BloonSpeedBoostEffect`` and the speed
  effect on every bloon position), plus the first 111 ticks of player 0's Tower Boost at 2861 (the Heli darts fire in
  the boosted ticks the trace shows). The clean region ends at tick 2973 itself (the plan's "clean through 2973" is one
  tick long): slot 0, two Heli Pilot darts 0.09 / 0.18 px off. Both sides list the same darts, so the fire ticks
  match; the aircraft position differs, because this v3 trace records no aircraft and the FollowPlayer cursor of 8 of
  the 24 Helis is solved from their fire samples (``heli_gap_plan``). A v4 recording removes that limit (RUNBOOK §4).
  About 1 minute.
"""

from __future__ import annotations

import pytest

from tests.conftest import needs_trace, trace_path

TRACE = trace_path("battles_tv/btdb_20261017_164552_swamp_Arena_m1.btrace")
RHS, BB, TB = "TrackPower_RedHotSpikes", "BloonPower_Boost", "TowerPower_Boost"
#: (frame, slot, power) of every power use the trace records up to frame 2973 (the Phase A plan's inventory)
USES_TO_2973 = [(182, 0, RHS), (346, 1, RHS), (627, 1, RHS), (657, 0, RHS), (935, 1, RHS), (982, 0, RHS),
                (1348, 1, BB), (1438, 0, BB), (2861, 0, TB)]


@pytest.mark.slow
@needs_trace(TRACE)
def test_battles_tv_speed_bananza_matches_until_the_round_1_reseed():
    from bloonsim.trace import diff

    args = [str(TRACE), "--ignore", "player.cash", "--ignore", "player.income", "--max-ticks", "359"]
    assert diff.main(args) == 0


@pytest.mark.slow
@needs_trace(TRACE)
def test_battles_tv_speed_bananza_powers_clean_through_2972(monkeypatch, capsys):
    from tests.trace_real._powers import accepted_power_uses, power_uses, run_diff_capturing

    assert power_uses(TRACE, until=2972) == USES_TO_2973
    args = [str(TRACE), "--ignore", "player.cash", "--ignore", "player.income", "--max-ticks", "2972"]
    cap = run_diff_capturing(args, monkeypatch)
    out = capsys.readouterr().out
    assert cap.code == 0, out
    assert "NO DIVERGENCE" in out
    rep = cap.report
    assert rep.offset == 1 and rep.last_tick == 2972 and rep.rejected == []
    # every recorded use was applied by the sim in its frame (Track powers late, after the tick's phases)
    assert accepted_power_uses(cap.match, rep.offset) == USES_TO_2973


@needs_trace(TRACE)
def test_red_hot_spikes_piles_persist_across_round_starts_until_used_up():
    """The six piles of the clean region (ES §9.4 "Lifetime"): the first ones outlive the round starts at 360 and 1363,
    and every pile is listed until its pierce is spent (the last pierce loss of a tick can take more than one)."""
    from tests.trace_real._powers import rhs_piles, round_starts

    piles = rhs_piles(TRACE, until=2972)
    assert [(p.first, p.slot) for p in piles] == [(f, s) for f, s, p in USES_TO_2973 if p == RHS]
    assert round_starts(TRACE, 0, until=2972) == [360, 1363, 2424]
    spans = {p.first: (p.last, p.pierce[-1][1]) for p in piles}
    assert spans == {182: (1459, 1), 346: (2105, 1), 627: (1258, 1), 657: (1236, 2), 935: (1122, 1), 982: (1344, 1)}
    assert all(p.last < 2972 for p in piles)  # all used up inside the clean region
