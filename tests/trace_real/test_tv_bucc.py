"""[tv-bucc] End-to-end: the real Sandbox trace matches through the Buccaneer's Aircraft Carrier, Grape Shot and
Crows Nest (ticks 2450..2650). Unit tests pinning the single fixes are in tests/verify/test_buccaneer.py."""

from __future__ import annotations

from pathlib import Path

import pytest

TRACE = Path("/Users/alex/Documents/Programming Projects/bloonsBot/game_data/traces/"
             "btdb_20261017_001524_p99111_m1.btrace")


@pytest.mark.slow
@pytest.mark.skipif(not TRACE.exists(), reason="real Sandbox trace not present (git-ignored)")
def test_real_sandbox_trace_matches_through_the_carrier_plane_and_crows_nest():
    """2556: first strafe heading (plane starts at world (0, 0)); 2600: Crows Nest placement shot + MaxShots in Fire;
    2621: MultiFire float32 directions; 2639: carrier curves in world coordinates. Tick 2651 still differs (the BFB's
    x is interpolated in the side frame: shared world-coordinate path fix)."""
    from bloonsim.trace import diff

    args = [str(TRACE), "--mode", "Sandbox", "--max-ticks", "2650"]
    assert diff.main(args) == 0
