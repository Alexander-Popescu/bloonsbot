"""[C9-1] Lazy bloon compaction in the full-tick C++ engine (fs_bloons.cpp purge_dead; docs/simulator/
C8_C9_PLAN_2026-10-19.md section 2 C9-1): dead rows are marked purged where BloonTable.compact runs and the column
move runs only past a threshold. Every reader that stands for the reference's table skips purged rows (row_of, the
grid, the export, the observation, the counts), so the state stays digest-equal to the Python reference.  [perf]
"""

from __future__ import annotations

import pytest

from bloonsim.match.match import Match

from .helpers import zoo_state


@pytest.fixture(scope="module")
def cfull():
    from bloonsim import fast

    if not fast.available():
        pytest.skip("bloonsim._cfull is not built (python tools/build_core.py)")
    if not hasattr(fast.lib.Sim, "bloon_rows"):
        pytest.skip("bloonsim._cfull predates the lazy compaction (rebuild)")
    return fast.lib


def test_lazy_compaction_purges_and_compacts(gd, cfull):
    """A zoo with many pops, 2,000 ticks: digest-equal to Python every 20 ticks, ``n_bloons`` equal to the reference
    table's length, purged rows present on some ticks and the real compaction (the purged count falling back) run at
    least once on each field."""
    from bloonsim.fast import Rollout
    from bloonsim.match.snapshot import clone_state

    ms = zoo_state(gd, "py", ("DartMonkey", "TackTower", "SuperMonkey"), tiers=2, round_index=25)
    m = Match.from_state(clone_state(ms), gd)
    r = Rollout(ms, gd, require_native=True)
    assert r.is_native, r.fallback_reason
    seen_purged = [0, 0]
    compactions = [0, 0]
    last = [0, 0]
    for _ in range(100):
        m.step(20)
        r.step(20)
        sim = r._sim
        for s in (0, 1):
            n, purged = sim.bloon_rows(s)
            assert 0 <= purged <= n
            assert sim.n_bloons(s) == n - purged == int(m.state.sides[s].bloons.n), (m.tick, s)
            seen_purged[s] = max(seen_purged[s], purged)
            if purged < last[s]:
                compactions[s] += 1
            last[s] = purged
        assert r.digest() == m.digest(), m.tick
    assert r.python_ticks == 0
    assert all(p > 0 for p in seen_purged), seen_purged
    assert all(c > 0 for c in compactions), compactions


def test_lazy_compaction_clone_and_reimport(gd, cfull):
    """A clone taken while purged rows are present steps on equal to the original, and an export / re-import (which
    holds no purged rows) is digest-equal too."""
    from bloonsim.fast import Rollout

    ms = zoo_state(gd, "py", ("DartMonkey", "TackTower", "SuperMonkey"), tiers=2, round_index=25)
    r = Rollout(ms, gd, require_native=True)
    for _ in range(60):
        r.step(10)
        if r._sim.bloon_rows(0)[1] > 0 and r._sim.bloon_rows(1)[1] > 0:
            break
    assert r._sim.bloon_rows(0)[1] > 0 or r._sim.bloon_rows(1)[1] > 0
    c = r.clone()
    fresh = Rollout(r.state, gd, require_native=True)  # exported state, re-imported: no purged rows
    assert fresh._sim.bloon_rows(0)[1] == 0 and fresh._sim.bloon_rows(1)[1] == 0
    for _ in range(30):
        r.step(10)
        c.step(10)
        fresh.step(10)
        assert c.digest() == r.digest() == fresh.digest()
