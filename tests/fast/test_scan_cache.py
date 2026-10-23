"""[C9-2] The per-weapon window cache of the First / Last scans (fs_targeting.cpp ``WinCache``): new scan == old scan.

A subprocess steps random boards natively (random maps, rounds, send queues, tower types / crosspaths / positions /
targeting modes) with ``BLOONSIM_SCAN_CHECK`` set. In that mode every First / Last scan that uses a weapon slot's
window cache is run again without it, plus three random variants of it (point moved by up to 40 units, range scaled
from 0.1x to 3x or set to 0 / 1 / 300, First or Last, camo / underground flags flipped) each with a freshly built
cache and again without one; the engine counts the cases and the mismatches and writes them at exit. The ``inject:``
mode plants a wrong inside-cell mask (every interior window cell treated as inside the range) and must be caught, so
the comparison is not vacuous.
"""

from __future__ import annotations

import os
import random
import subprocess
import sys
from pathlib import Path
from typing import Any, Iterator

import pytest

from bloonsim import fast

pytestmark = pytest.mark.skipif(not fast.available(), reason="bloonsim._cfull not built")

ROOT = Path(__file__).resolve().parents[2]
MAPS = ("park", "hydro_dam", "mine", "interchange", "swamp", "the_rift")
MODES = ("First", "Last", "First", "Last", "Close", "Strong")
SENDS = ("CeramicGroup1", "RainbowGroup1", "MOABSpaced1", "ZebraGroup1", "LeadGroup1", "BFBGroup1")
#: towers with tiers that are not native (PERFORMANCE section 9): a fallback tick runs no C++ scan ([sim-cobra] every
#: Cobra tier is native, PERFORMANCE §9.17)
NOT_NATIVE = {"HeliPilot", "MonkeyEngineer"}


def random_boards(gd: Any, n: int, seed: int) -> Iterator[Any]:
    """``n`` random scenario states (both fields, 2-10 towers each, natural round 6-34, 0-5 queued sends)."""
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state

    from tests.fast.helpers import zoo_towers

    rng = random.Random(seed)
    types = [t for t in zoo_towers(gd) if t not in NOT_NATIVE]
    for _ in range(n):
        loadout = tuple(rng.sample(types, 3))
        cfg = MatchConfig(map_name=rng.choice(MAPS), loadouts=(Loadout(loadout), Loadout(loadout)),
                          seed=rng.randrange(10**6), core="cpp_full")
        specs = []
        for _side in (0, 1):
            out = []
            for _k in range(rng.randint(2, 10)):
                a, b = rng.randint(0, 4), rng.randint(0, 2)
                if rng.random() < 0.5:
                    a, b = b, a
                hi, lo = (0, 1) if a >= b else (1, 0)
                seq = (hi,) * max(a, b) + (lo,) * min(a, b)
                out.append(TowerSpec(rng.choice(loadout), rng.uniform(5.0, 235.0), rng.uniform(5.0, 315.0), seq,
                                     rng.choice(MODES)))
            specs.append(tuple(out))
        queue = tuple(rng.choice(SENDS) for _ in range(rng.randint(0, 5)))  # the send queue holds 5
        sc = Scenario(config=cfg, round=rng.randint(6, 34), time_into_round=0.0,
                      players=tuple(PlayerSpec(cash=0.0, income=250.0, lives=10**6, towers=specs[i]) for i in (0, 1)),
                      incoming_sends=(queue, queue), trust_positions=True)
        yield build_state(sc, gd)


def run_boards(n: int, ticks: int, seed: int) -> None:
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.fast import Rollout

    gd = load_game_data()
    for ms in random_boards(gd, n, seed):
        Rollout(ms, gd, copy=False).step(ticks)


def scan_check(tmp_path: Path, mode: str, n: int, ticks: int, seed: int) -> tuple[int, int, int]:
    """(real cached scans, cases compared, mismatches) of a subprocess run in BLOONSIM_SCAN_CHECK mode ``mode``."""
    out = tmp_path / "scan_check.txt"
    env = dict(os.environ, BLOONSIM_SCAN_CHECK=f"{mode}{out}",
               PYTHONPATH=os.pathsep.join(p for p in sys.path if p))
    p = subprocess.run([sys.executable, "-m", "tests.fast.test_scan_cache", str(n), str(ticks), str(seed)],
                       cwd=ROOT, env=env, capture_output=True, text=True, timeout=900)
    assert p.returncode == 0, p.stdout[-2000:] + p.stderr[-4000:]
    real, cases, mismatches = (int(v) for v in out.read_text().split())
    return real, cases, mismatches


def test_window_cache_scan_equals_uncached(tmp_path: Path) -> None:
    real, cases, mismatches = scan_check(tmp_path, "", n=16, ticks=420, seed=20261019)
    print(f"scan check: {real} cached scans, {cases} cases, {mismatches} mismatches")
    assert cases >= 10_000
    assert real >= 2_500
    assert mismatches == 0


def test_scan_check_catches_a_wrong_inside_mask(tmp_path: Path) -> None:
    real, cases, mismatches = scan_check(tmp_path, "inject:", n=4, ticks=300, seed=7)
    print(f"scan check, wrong inside mask planted: {cases} cases, {mismatches} mismatches")
    assert cases > 0
    assert mismatches > 0


if __name__ == "__main__":
    run_boards(int(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]))
