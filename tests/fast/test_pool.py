"""[C5] The training process pool (``bloonsim.match.pool``), the native ``Sim.state_hash``, GIL-free stepping and the
digest-free fast path.

Fast: 2 workers x 2 short meta matches, determinism across worker counts / inline / processes, hard failure on an
unsupported loadout, a Python tick, a worker exception, a dead worker and a digest mismatch, the Python check of a
pool match, replays, the hash, the GIL. Slow (``-m slow``): a 16-worker run."""

from __future__ import annotations

import dataclasses
import os
import re
import sys
import threading
import time
from pathlib import Path

import pytest

ROUNDS = 3  # short matches: round-limited meta mirrors


@pytest.fixture(scope="module")
def cfull():
    from bloonsim import fast

    if not fast.available():
        pytest.skip("bloonsim._cfull is not built (python tools/build_core.py)")
    return fast.lib


@pytest.fixture(scope="module")
def jobs(cfull):
    from bloonsim.match.pool import meta_jobs

    return meta_jobs(4, maps=("park", "mine"), max_round=ROUNDS, seed=11)


def _key(o):
    return (o.index, o.seed, o.map_name, o.end_tick, o.end_round, o.winner, o.reason, o.lives, o.actions, o.rejected,
            o.state_hash)


# worker hooks (imported by spawned workers through "tests.fast.test_pool:...")
def _force_python_towers() -> None:
    from bloonsim.fast import bridge

    os.environ[bridge.NATIVE_TOWERS_ENV] = "none"


def _crash_factory(spec, gd):  # noqa: ANN001, ANN202
    os._exit(3)


def _raise_factory(spec, gd):  # noqa: ANN001, ANN202
    raise ValueError("planted player failure")


# ---------------------------------------------------------------------------------------------------------------
# pool
# ---------------------------------------------------------------------------------------------------------------


def test_pool_two_workers_deterministic(gd, jobs, game_data_root):
    from bloonsim.match.pool import run_matches, summary

    inline = run_matches(jobs[:2], workers=0, gd=gd)
    t0 = time.perf_counter()
    two = run_matches(jobs[:2], workers=2, gd=gd)  # spawn, gd pickled once per worker
    s = summary(two, time.perf_counter() - t0)
    assert [o.index for o in two] == [0, 1] and s["matches"] == 2
    assert [_key(o) for o in two] == [_key(o) for o in inline]
    assert len({o.pid for o in two} - {os.getpid()}) >= 1  # really ran in other processes
    one = run_matches(jobs[:2], workers=1, root=str(game_data_root), pickle_gd=False)  # workers load the data
    assert [_key(o) for o in one] == [_key(o) for o in inline]
    for o in two:
        assert o.reason == "limit" and o.winner is None  # max_round reached
        assert o.end_round >= ROUNDS and o.actions > 0 and o.state_hash != 0


def test_pool_python_check_and_replay(gd, jobs):
    from bloonsim.match.pool import replay_job, run_matches, sample_indices

    out = run_matches([dataclasses.replace(jobs[1], record_actions=True)], workers=0, gd=gd, check_every=1)
    o = out[0]
    assert o.checked and o.digest and o.action_log and len(o.action_log) == o.actions
    rj = replay_job(jobs[1], o, hash_every=600)
    r = run_matches([rj, rj], workers=0, gd=gd, check_fraction=0.5)  # job 0 replayed on Python too
    assert r[0].checked and not r[1].checked
    assert r[0].state_hash == r[1].state_hash == o.state_hash and r[0].end_tick == o.end_tick
    assert r[0].hashes and all(t % 600 == 0 for t, _ in r[0].hashes)
    assert sample_indices(100, 0.01) == [0] and sample_indices(10, 0.25) == [0, 3, 6]
    assert sample_indices(5, 0) == [] and sample_indices(3, 1.0) == [0, 1, 2]


def test_pool_refuses_unsupported_loadout_up_front(gd, jobs, monkeypatch):
    from bloonsim.fast import bridge
    from bloonsim.match.config import Loadout
    from bloonsim.match.pool import PoolError, run_matches

    # every loadout type is in the native set once package 3 lands: the Cobra is left out through the env override
    monkeypatch.setenv(bridge.NATIVE_TOWERS_ENV, ",".join(sorted(bridge.NATIVE_TOWER_TYPES - {"CobraMonkey"})))
    bad = dataclasses.replace(jobs[0], config=dataclasses.replace(
        jobs[0].config, loadouts=(Loadout(("CobraMonkey", "DartMonkey", "TackTower")),) * 2), tag="cobra")
    with pytest.raises(PoolError) as ei:
        run_matches([jobs[1], bad], workers=2, gd=gd)
    e = ei.value
    assert e.kind == "config" and e.index == 1 and e.tag == "cobra"
    assert e.reason.kind == "tower_type" and "CobraMonkey" in str(e)


def test_pool_fails_on_a_python_tick(gd, jobs):
    from bloonsim.match.pool import PoolError, run_matches

    with pytest.raises(PoolError) as ei:  # the parent's training_check passes; the workers treat no tower as native
        run_matches(jobs[:2], workers=2, gd=gd, setup="tests.fast.test_pool:_force_python_towers")
    e = ei.value
    assert e.kind == "native" and e.index in (0, 1) and e.tick is not None  # the first PlaceTower (tick 0)
    assert e.reason.kind in ("action", "tower_type") and "Bloonchipper" in str(e)


def test_pool_fails_on_a_tower_power_until_package_8(gd):
    from bloonsim.match.pool import PoolError, meta_jobs, run_matches

    j = meta_jobs(1, maps=("hydro_dam",), max_round=6, seed=111)  # this mirror activates Tower Boost at tick 6660
    with pytest.raises(PoolError) as ei:
        run_matches(j, workers=0, gd=gd)
    assert ei.value.kind == "native" and ei.value.tick == 6660 and "TowerPower_Boost" in str(ei.value)
    off = run_matches(meta_jobs(1, maps=("hydro_dam",), max_round=6, seed=111, tower_powers=False), workers=0, gd=gd)
    assert off[0].end_round >= 6


def test_pool_fails_on_worker_error_and_crash(gd, jobs):
    from bloonsim.match.pool import PlayerSpec, PoolError, run_matches

    boom = dataclasses.replace(jobs[0], players=(PlayerSpec(factory="tests.fast.test_pool:_raise_factory"),) * 2)
    with pytest.raises(PoolError) as ei:
        run_matches([jobs[1], boom], workers=2, gd=gd)
    assert ei.value.kind == "error" and ei.value.index == 1 and "planted player failure" in str(ei.value)
    dead = dataclasses.replace(jobs[0], players=(PlayerSpec(factory="tests.fast.test_pool:_crash_factory"),) * 2)
    with pytest.raises(PoolError) as ei:
        run_matches([dead, jobs[1]], workers=2, gd=gd)
    assert ei.value.kind == "crash"


def test_pool_fails_on_digest_mismatch(gd, jobs, monkeypatch):
    from bloonsim.match import pool

    real = pool.reference_match

    def other_seed(job, gd):  # noqa: ANN001, ANN202
        return real(dataclasses.replace(job, config=dataclasses.replace(job.config, seed=job.config.seed + 1)), gd)

    monkeypatch.setattr(pool, "reference_match", other_seed)
    with pytest.raises(pool.PoolError) as ei:
        pool.run_matches(jobs[:1], workers=0, gd=gd, check_every=1)
    assert ei.value.kind == "digest" and ei.value.index == 0 and ei.value.tick == ei.value.tick and "Python" in str(
        ei.value)


def test_pool_error_pickles():
    import pickle

    from bloonsim.fast import FallbackReason
    from bloonsim.match.pool import PoolError

    e = PoolError("native", "x", index=3, tag="t", tick=99, reason=FallbackReason("tower_type", "IceTower"))
    e2 = pickle.loads(pickle.dumps(e))
    assert (e2.kind, e2.index, e2.tag, e2.tick, e2.reason.kind) == ("native", 3, "t", 99, "tower_type")


# ---------------------------------------------------------------------------------------------------------------
# state_hash
# ---------------------------------------------------------------------------------------------------------------


def _idle_state(gd, seed: int = 7, core: str = "cpp_full"):
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import new_state

    lo = Loadout(("DartMonkey", "TackTower", "SuperMonkey"))
    ms = new_state(MatchConfig(map_name="park", loadouts=(lo, lo), seed=seed, max_round=40, core=core), gd)
    for p in ms.players:
        p.lives = 10 ** 6
    return ms


def test_state_hash_clones_logs_and_engines(gd, cfull):
    from bloonsim import fast
    from bloonsim.fast import Rollout
    from bloonsim.match.match import Match

    r = Rollout(_idle_state(gd), gd, require_native=True)
    r.step(3000)
    h = r.state_hash()
    c = r.clone()
    assert c.state_hash() == h and c.state_hash(logs=True) == r.state_hash(logs=True)
    assert r.state_hash(logs=True) != h  # events since the import are in the logs
    c.step(1)
    assert c.state_hash() != h
    m = Match(_idle_state(gd, core="py"), gd)
    m.step(3000)
    assert fast.state_hash(m.state, gd) == h  # the Python-stepped state, imported
    assert Rollout(_idle_state(gd, seed=8), gd).state_hash() != Rollout(_idle_state(gd), gd).state_hash()


# ---------------------------------------------------------------------------------------------------------------
# GIL, intern prewarm, digest-free stepping
# ---------------------------------------------------------------------------------------------------------------


def test_step_releases_the_gil_on_a_tower_free_field(gd, cfull):
    from bloonsim.fast import bridge
    from bloonsim.match.snapshot import state_digest

    def run(release: bool):
        prev = cfull.set_release_gil(release)
        # With the GIL held, the spinning thread still runs at every interpreter switch (5 ms by default); on a
        # loaded machine the step takes long enough for that to blur the comparison, so switch rarely here.
        prev_interval = sys.getswitchinterval()
        sys.setswitchinterval(1.0)
        try:
            sim = bridge.to_sim(_idle_state(gd), gd)
            count = [0]
            stop = threading.Event()

            def spin():
                while not stop.is_set():
                    count[0] += 1

            th = threading.Thread(target=spin)
            th.start()
            time.sleep(0.02)
            cfull.reset_gil_stats()
            before = count[0]
            sim.step(30000)  # one call
            during = count[0] - before
            stats = cfull.gil_stats()
            stop.set()
            th.join()
            return sim, during, stats
        finally:
            sys.setswitchinterval(prev_interval)
            cfull.set_release_gil(prev)

    s_on, during_on, st_on = run(True)
    s_off, during_off, st_off = run(False)
    assert st_on["nogil_ticks"] == 30000 and st_on["intern_violations"] == 0
    assert st_off["nogil_ticks"] == 0 and st_off["gil_ticks"] == 30000
    assert during_on > 1000 and during_off < during_on / 10  # the other thread ran only while the GIL was free
    assert s_on.state_hash() == s_off.state_hash()
    ms_on, ms_off = _idle_state(gd), _idle_state(gd)
    bridge.export_into(s_on, ms_on)
    bridge.export_into(s_off, ms_off)
    assert state_digest(ms_on) == state_digest(ms_off)


def test_threads_stepping_sims_match_sequential(gd, cfull):
    from bloonsim.fast import bridge

    sims = [bridge.to_sim(_idle_state(gd, seed=s), gd) for s in range(4)]
    seq = [s.clone() for s in sims]
    for s in seq:
        s.step(8000)
    par = [s.clone() for s in sims]
    th = [threading.Thread(target=s.step, args=(8000,)) for s in par]
    for t in th:
        t.start()
    for t in th:
        t.join()
    assert [s.state_hash() for s in par] == [s.state_hash() for s in seq]
    assert cfull.gil_stats()["intern_violations"] == 0


def test_tower_boards_keep_the_gil(gd, cfull, jobs):
    from bloonsim.match.pool import play_match

    cfull.reset_gil_stats()
    play_match(jobs[0], gd)
    st = cfull.gil_stats()
    assert st["gil_ticks"] > 0 and st["intern_violations"] == 0  # towers from the first decisions on


def test_prewarmed_interns_cover_the_engine_sources(cfull):
    src = Path(__file__).resolve().parents[2] / "bloonsim" / "cpp" / "full"
    rx = re.compile(r'(?<![A-Za-z_])intern\(\s*"((?:[^"\\]|\\.)*)"\s*\)')
    lits = set()
    for p in sorted(src.iterdir()):
        if p.suffix in (".cpp", ".h") and p.name not in ("fullsim.cpp", "fs_hash.cpp", "module_stamp.cpp"):
            lits.update(rx.findall(p.read_text()))
    missing = sorted(lits - set(cfull.PREWARMED))
    assert not missing, f"add these lazily interned strings to PREWARM in fullsim.cpp: {missing}"


def test_no_digest_or_export_without_digest_every(gd, cfull, monkeypatch):
    from bloonsim.fast import Rollout, bridge
    from bloonsim.match import snapshot
    from bloonsim.match.match import Match

    calls = {"export": 0, "digest": 0}
    real_export, real_digest = bridge.export_into, snapshot.state_digest

    def ex(*a, **k):  # noqa: ANN002, ANN003, ANN202
        calls["export"] += 1
        return real_export(*a, **k)

    def dg(*a, **k):  # noqa: ANN002, ANN003, ANN202
        calls["digest"] += 1
        return real_digest(*a, **k)

    monkeypatch.setattr(bridge, "export_into", ex)
    monkeypatch.setattr(snapshot, "state_digest", dg)
    r = Rollout(_idle_state(gd), gd, require_native=True)
    r.step(2000)
    r.step(10)
    assert calls == {"export": 0, "digest": 0}
    m = Match(_idle_state(gd), gd, digest_every=None)
    m.step(2000)  # one C++ chunk, written back once, never digested
    assert calls == {"export": 1, "digest": 0}
    m2 = Match(_idle_state(gd), gd, digest_every=600)
    m2.step(1200)
    assert calls["digest"] == 2


# ---------------------------------------------------------------------------------------------------------------
# slow
# ---------------------------------------------------------------------------------------------------------------


@pytest.mark.slow
def test_pool_sixteen_workers(gd):
    from bloonsim.match.pool import meta_jobs, run_matches, summary

    js = meta_jobs(32, maps=("park", "mine", "hydro_dam", "interchange"), max_round=8, seed=101,
                   tower_powers=False)  # Tower Boost / Red Hot Spikes: package 8
    t0 = time.perf_counter()
    out = run_matches(js, workers=16, gd=gd, check_fraction=1 / 16)
    s = summary(out, time.perf_counter() - t0)
    assert [o.index for o in out] == list(range(32)) and s["checked"] == 2
    again = run_matches(js[:8], workers=3, gd=gd)
    assert [_key(o) for o in again] == [_key(o) for o in out[:8]]
