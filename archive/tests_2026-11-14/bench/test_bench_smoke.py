"""Smoke tests of the training-shaped benchmark suite (tools/bench, ``tools/bench_sim.py suite``).  [perf]

* the cached meta-vs-meta snapshots load and digest deterministically, and a continuation with the restored
  scripted players is digest-identical to the live match (so "step with players" from a snapshot is the real match);
* ``bench_sim.py suite`` runs end to end with tiny tick counts (``slow``): every scenario / phase / engine row is
  there and the exact engines agree on every window digest.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from tools.bench import snapshots as S

pytestmark = pytest.mark.needs_game_data
ROOT = Path(__file__).resolve().parents[2]


def _gen_core() -> str:
    from bloonsim import core

    return "cpp" if core.available() else "py"


def test_snapshot_cache_loads_and_digests_deterministically(gd, tmp_path):
    from bloonsim.match.match import Match
    from bloonsim.match.runner import drive
    from bloonsim.match.snapshot import state_digest
    from tools.bench.training import with_core

    rnd = 3
    # live match up to the first tick of round `rnd`, the snapshot taken as ensure() takes it
    m, slots = S.meta_match(gd, "park", rnd + 2, core=_gen_core())
    while m.state.round.current < rnd:
        drive(m, slots, 1)
    key = S.cache_key(gd, "park", rnd)
    snap = S.make_snapshot(m, slots, key)
    S.save(snap, tmp_path)

    # load from disk: same bytes, same digest, twice
    a = S.load(key, tmp_path)
    b = S.ensure(gd, "park", (rnd,), cache_dir=tmp_path, log=lambda s: None)[rnd]
    assert a is not None and a.reached and b.reached
    assert a.state_bytes == snap.state_bytes == b.state_bytes
    d0 = state_digest(snap.state())
    assert state_digest(a.state()) == d0 == state_digest(b.state())
    assert state_digest(m.state) == d0  # the snapshot is the live state (config.core is not digested)

    # stepping two fresh copies (no players) stays equal
    m1, m2 = Match.from_state(a.state(), gd), Match.from_state(b.state(), gd)
    m1.step(90)
    m2.step(90)
    assert m1.digest() == m2.digest()

    # restored players continue exactly like the live ones
    live_slots = slots
    restored = Match.from_state(with_core(a.state(), _gen_core()), gd)
    r_slots = a.players(gd, restored)
    drive(m, live_slots, 240)
    drive(restored, r_slots, 240)
    assert restored.tick == m.tick
    assert restored.digest() == m.digest()

    # a key mismatch (other strategy hash) is not served from the cache
    other = dict(key, strategy_hash="0" * 64)
    assert S.load(other, tmp_path) is None


@pytest.mark.slow
def test_suite_end_to_end_tiny(tmp_path):
    out = tmp_path / "suite.json"
    md = tmp_path / "suite.md"
    cmd = [sys.executable, "-I", str(ROOT / "tools" / "venv_run.py"), str(ROOT), "tools/bench_sim.py", "suite",
           "--maps", "park", "--snap-rounds", "5", "--rush-rounds", "13,22", "--ticks", "24", "--player-ticks", "24",
           "--rollout-ticks", "12", "--clone-reps", "1", "--phases", "--cache-dir", str(tmp_path / "cache"),
           "--json", str(out), "--md", str(md)]
    subprocess.run(cmd, check=True, cwd=ROOT, capture_output=True, text=True, timeout=1800)
    res = json.loads(out.read_text())
    rows = res["rows"]
    engines = {r["engine"] for r in rows}
    assert "py" in engines
    have = {(r["scenario"], r["phase"], r["engine"]) for r in rows}
    for e in engines - {"-"}:
        for ph in ("step", "players", "rollout", "clone"):
            assert ("meta_vs_meta", ph, e) in have, (ph, e)
        assert ("rush", "step", e) in have
        for sc in ("dense", "zoo", "idle"):
            assert (sc, "step", e) in have and (sc, "clone", e) in have
    assert ("meta_vs_meta", "phases", "py") in have
    for r in rows:
        if r["phase"] in ("step", "players", "rollout"):
            assert r["ticks"] > 0 and r["tps"] > 0
    assert res["digest_checks"]["mismatches"] == []
    rush = [r for r in rows if r["scenario"] == "rush" and r["engine"] == "py"]
    assert all(r["actions"]["accepted"] > 0 for r in rush)
    text = md.read_text()
    assert "meta_vs_meta" in text and "Digest check" in text
