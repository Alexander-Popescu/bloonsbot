"""[C10-3] The incremental grid build of the full-tick engine (fs_targeting.cpp ``build_grid``) equals the full build.

docs/simulator/C10_PLAN_2026-10-21.md section 2.4. The grid order is a strict total order over (cell key, packed
sort key, row); the incremental build starts from the previous build's order, takes out the rows that left a cell
(purged, or moved to another cell), merges in the arrivals (new rows and the movers), repairs every cell that is no
longer sorted, and updates ``cell_start`` / ``rkey`` from the per-cell count changes. With ``BLOONSIM_GRID_CHECK=<file>``
every incremental build is followed by a full build into a scratch grid and the two are compared field by field
(``rows``, ``keys``, ``cell_start``, ``rec``, ``rkey``, ``max_addon``, ``n``); the live-row list of C10-2 is checked at
the end of every BLOONS phase too. The engine writes the counts to the file at exit. ``inject:<file>`` skips the
in-cell repair (a planted wrong merge): the comparison must then report mismatches, so it is not vacuous.

The runs are native only (no Python reference: the strict zoo diffs and the digests pin the semantics); a subprocess
per run because the hook is read once per process. ``-m slow``: the six round-20 / round-30 meta boards
(tools/bench/snapshots.py cache, ``BLOONSIM_BENCH_CACHE`` overrides; building a missing snapshot takes about a minute).
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from bloonsim import fast

pytestmark = pytest.mark.skipif(not fast.available(), reason="bloonsim._cfull not built")

ROOT = Path(__file__).resolve().parents[2]
BOARDS = ("park:20", "mine:20", "interchange:20", "park:30", "mine:30", "interchange:30")


def check_run(tmp_path: Path, mode: str, *args: str) -> dict[str, int]:
    """The hook's counts of a subprocess ``python -m tests.fast.test_grid_incremental <args>`` in mode ``mode``."""
    out = tmp_path / "grid_check.txt"
    env = dict(os.environ, BLOONSIM_GRID_CHECK=f"{mode}{out}", PYTHONPATH=os.pathsep.join(p for p in sys.path if p))
    p = subprocess.run([sys.executable, "-m", "tests.fast.test_grid_incremental", *args], cwd=ROOT, env=env,
                       capture_output=True, text=True, timeout=1800)
    assert p.returncode == 0, p.stdout[-2000:] + p.stderr[-4000:]
    got = {k: int(v) for k, v in (ln.split("=", 1) for ln in out.read_text().split())}
    print(f"grid check {' '.join(args)}: {got}")
    return got


def assert_clean(got: dict[str, int], min_inc: int) -> None:
    assert got["live_bad"] == 0, got
    assert got["checks"] == got["inc_builds"], got
    assert got["inc_builds"] >= min_inc, got
    assert got["bad"] == 0, got


def test_incremental_grid_equals_full_build_on_the_zoos(tmp_path: Path) -> None:
    """Every named zoo (``tests/fast/zoos.py``, 1,800 ticks, the zoo's opening actions): 0 mismatches."""
    got = check_run(tmp_path, "", "zoos", "1800")
    assert_clean(got, min_inc=50_000)
    assert got["full_builds"] > 0  # the fallbacks ran too (small fields, compactions, many movers)


def test_incremental_grid_equals_full_build_on_the_fields(tmp_path: Path) -> None:
    """``dense`` (park r28, the bench field) and the bench zoo (r25), 1,800 ticks: 0 mismatches."""
    got = check_run(tmp_path, "", "fields", "1800")
    assert_clean(got, min_inc=3_000)


def test_grid_check_catches_a_planted_wrong_merge(tmp_path: Path) -> None:
    """``inject:`` skips the in-cell repair after the merge: the check must see mismatches."""
    got = check_run(tmp_path, "inject:", "zoos", "300", "meta,ice,group0")
    assert got["inc_builds"] > 0, got
    assert got["bad"] > 0, got


@pytest.mark.slow
def test_incremental_grid_equals_full_build_on_the_meta_boards(tmp_path: Path) -> None:
    """The round-20 and round-30 meta boards of the bench (park / mine / interchange), 1,800 ticks: 0 mismatches."""
    got = check_run(tmp_path, "", "boards", "1800")
    assert_clean(got, min_inc=3_000)


# ------------------------------------------------------------------------------------------------------------------
# the subprocess side
# ------------------------------------------------------------------------------------------------------------------

def _step_with_actions(r: Any, actions: list, end: int) -> None:
    ai = 0
    while r.tick < end and not r.over:
        while ai < len(actions) and actions[ai][0] <= r.tick:
            sa = actions[ai][1]
            r.submit(sa.player, sa.action, at_tick=sa.tick)
            ai += 1
        nxt = actions[ai][0] if ai < len(actions) else end
        r.step(max(1, min(end, nxt) - r.tick))


def run_zoos(gd: Any, ticks: int, names: list[str] | None) -> None:
    from bloonsim.fast import Rollout
    from tests.fast.zoos import get_zoo, zoo_actions, zoo_names, zoo_state

    for name in names or [n for n in zoo_names(gd) if not n.startswith("tower:")]:
        z = get_zoo(gd, name)
        st = zoo_state(gd, z)
        r = Rollout(st, gd, copy=False)
        if not r.is_native:  # a refused spec (every tick would run on Python, no grid build; [sim-cobra] group1 is native)
            print(f"{name}: not native ({r.fallback_reason})", flush=True)
            continue
        _step_with_actions(r, zoo_actions(z, st.tick, gd), st.tick + ticks)
        print(f"{name}: {r.tick - st.tick} ticks, python_ticks {r.python_ticks}", flush=True)


def run_fields(gd: Any, ticks: int) -> None:
    from bloonsim.fast import Rollout
    from tools.bench import snapshots as S
    from tools.bench import training as T

    cache = Path(os.environ.get("BLOONSIM_BENCH_CACHE") or S.DEFAULT_CACHE)
    p = T.Params()
    for name, st in (("dense", T.dense_state(gd, p.dense_round, cache)), ("zoo", T.zoo_state(gd, "cpp_full", p))):
        r = Rollout(T.with_core(st, "cpp_full"), gd, copy=False, require_native=True)
        r.step(ticks)
        print(f"{name}: {r.tick} ticks, digest {r.digest()[:16]}", flush=True)


def run_boards(gd: Any, ticks: int) -> None:
    from bloonsim.fast import Rollout
    from tools.bench import snapshots as S
    from tools.bench import training as T

    cache = Path(os.environ.get("BLOONSIM_BENCH_CACHE") or S.DEFAULT_CACHE)
    for b in BOARDS:
        mp, rnd = b.split(":")
        snap = S.ensure(gd, mp, (int(rnd),), cache_dir=cache, log=lambda s: print(s, flush=True))[int(rnd)]
        r = Rollout(T.with_core(snap.state(), "cpp_full"), gd, copy=False, require_native=True)
        r.step(ticks)
        print(f"{mp} r{rnd}: {r.tick} ticks, digest {r.digest()[:16]}", flush=True)


if __name__ == "__main__":
    from bloonsim.data.gamedata import load_game_data

    _gd = load_game_data()
    _kind, _ticks = sys.argv[1], int(sys.argv[2])
    if _kind == "zoos":
        run_zoos(_gd, _ticks, sys.argv[3].split(",") if len(sys.argv) > 3 else None)
    elif _kind == "fields":
        run_fields(_gd, _ticks)
    else:
        run_boards(_gd, _ticks)
