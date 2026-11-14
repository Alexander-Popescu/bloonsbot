"""[tv-bucc] End-to-end: the real Sandbox trace matches through the Buccaneer's Aircraft Carrier, Grape Shot and
Crows Nest (ticks 2450..2650). Unit tests pinning the single fixes are in tests/verify/test_buccaneer.py."""

from __future__ import annotations

import pytest

from tests.conftest import needs_trace, trace_path

TRACE = trace_path("btdb_20261017_001524_p99111_m1.btrace")


@pytest.mark.slow
@needs_trace(TRACE)
def test_real_sandbox_trace_matches_through_the_carrier_plane_and_crows_nest():
    """2556: first strafe heading (plane starts at world (0, 0)); 2600: Crows Nest placement shot + MaxShots in Fire;
    2621: MultiFire float32 directions; 2639: carrier curves in world coordinates (+ verify1's world-coordinate bloon
    paths). Tick 3653 still differs: a plane dart over the left field (world x ~ 25) moves in the side frame (x ~ -231,
    coarser float32): shared projectile-frame issue."""
    from bloonsim.trace import diff

    args = [str(TRACE), "--mode", "Sandbox", "--max-ticks", "3652"]
    assert diff.main(args) == 0
