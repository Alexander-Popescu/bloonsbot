"""End-to-end: the Battles TV (spectating) Speed Bananza trace matches the simulator through tick 359.

Pins A4/G4 (a send into an empty queue ticks in its arrival tick: tick 38), the Red Hot Spikes placement derived from
the spike pile (tick 182), the spectator global power lock (not compared) and the Monkey Farmer (placed at tick 250,
collections from tick 294). Tick 360 still differs: the towers are reseeded 7 ticks after the round start on a
spectator (ES "Verified against real trace", Battles TV entry)."""

from __future__ import annotations

import pytest

from tests.conftest import needs_trace, trace_path

TRACE = trace_path("battles_tv/btdb_20261017_164552_swamp_Arena_m1.btrace")


@pytest.mark.slow
@needs_trace(TRACE)
def test_battles_tv_speed_bananza_matches_until_the_round_1_reseed():
    from bloonsim.trace import diff

    args = [str(TRACE), "--ignore", "player.cash", "--ignore", "player.income", "--max-ticks", "359"]
    assert diff.main(args) == 0
