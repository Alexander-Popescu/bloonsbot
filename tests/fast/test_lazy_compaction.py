"""[C9-1] Lazy bloon compaction in the full-tick C++ engine (fs_bloons.cpp purge_dead; docs/simulator/
C8_C9_PLAN_2026-10-19.md section 2 C9-1): dead rows are marked purged where BloonTable.compact runs and the column
move runs only past a threshold. Every reader that stands for the reference's table skips purged rows (row_of, the
grid, the export, the observation, the counts), so the state stays digest-equal to the Python reference.  [perf]

[C10-2] (docs/simulator/C10_PLAN_2026-10-21.md section 2.3) the bloon table keeps a live-row list (the non-purged
rows, ascending) that every per-row pass of the BLOONS phase and the grid build walks; the six per-tick status
columns are a list merged into the move (C10-4); the compaction threshold is half the table or 256 rows. The
``BLOONSIM_GRID_CHECK`` test hook checks the list against the purge marks at the end of every BLOONS phase.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from bloonsim.match.match import Match

from .helpers import zoo_state

ROOT = Path(__file__).resolve().parents[2]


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


def _named_zoo(gd, name: str):  # noqa: ANN001, ANN202
    from tests.fast.zoos import get_zoo, zoo_actions
    from tests.fast.zoos import zoo_state as named_zoo_state

    z = get_zoo(gd, name)
    st = named_zoo_state(gd, z)
    assert not zoo_actions(z, st.tick, gd), name  # stepped without actions below
    return st


@pytest.mark.parametrize("name", ["ice_glue_sub", "ice_viral"])
def test_status_rows_merge_with_purged_rows(gd, cfull, name):
    """[C10-4] The status pass's per-row results (slow / stop factors, the scaled-speed override, the regrow rate)
    reach the move and the regrow timers through the ascending status-row list instead of per-row columns: on the Ice /
    Glue / Sub zoos (camo / regrow sends; ``ice_viral`` interleaves moves and status ticks) with purged rows present the
    state stays digest-equal to Python every 10 ticks."""
    from bloonsim.fast import Rollout
    from bloonsim.match.snapshot import clone_state

    st = _named_zoo(gd, name)
    m = Match.from_state(clone_state(st), gd)
    r = Rollout(st, gd, require_native=True)
    seen_purged = 0
    for _ in range(60):
        m.step(10)
        r.step(10)
        assert r.digest() == m.digest(), (name, m.tick)
        seen_purged = max(seen_purged, max(r._sim.bloon_rows(s)[1] for s in (0, 1)))
    assert r.python_ticks == 0
    assert seen_purged > 0


def test_live_row_list_tracks_purge_marks(tmp_path: Path, cfull) -> None:
    """[C10-2] With ``BLOONSIM_GRID_CHECK`` set, every BLOONS phase ends with the live-row list checked against the
    purge marks (ascending, ``n - n_purged`` entries, none purged): a pop-heavy zoo and an interleaving Ice zoo, 1,500
    ticks each, natively; the purged rows pass the old quarter-of-the-table threshold on some tick (C10-2's half)."""
    out = tmp_path / "grid_check.txt"
    env = dict(os.environ, BLOONSIM_GRID_CHECK=str(out), PYTHONPATH=os.pathsep.join(p for p in sys.path if p))
    p = subprocess.run([sys.executable, "-m", "tests.fast.test_lazy_compaction", "1500"], cwd=ROOT, env=env,
                       capture_output=True, text=True, timeout=900)
    assert p.returncode == 0, p.stdout[-2000:] + p.stderr[-4000:]
    got = dict(ln.split("=", 1) for ln in out.read_text().split())
    print(f"live-row check: {got}; {p.stdout.strip()}")
    assert int(got["live_checks"]) >= 2 * 1500
    assert int(got["live_bad"]) == 0
    assert "over_quarter=1" in p.stdout


def _run_live(ticks: int) -> None:
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.fast import Rollout

    gd = load_game_data()
    over_quarter = 0
    for st in (zoo_state(gd, "py", ("DartMonkey", "TackTower", "SuperMonkey"), tiers=2, round_index=25),
               _named_zoo(gd, "ice_viral")):
        r = Rollout(st, gd, copy=False, require_native=True)
        for _ in range(ticks // 10):
            r.step(10)
            for s in (0, 1):
                n, purged = r._sim.bloon_rows(s)
                over_quarter |= int(purged * 4 > n)
        assert r.python_ticks == 0
    print(f"over_quarter={over_quarter}")


if __name__ == "__main__":
    _run_live(int(sys.argv[1]))
