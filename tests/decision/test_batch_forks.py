"""The batch forker (bloonsim/match/forks.py), the position sampler (bloonsim/decision/positions.py) and the
forkpool's batched message (branch ``act-batch``; DESIGN "Batch forker and positions").

Positions: two meta-vs-meta Park matches recorded inline to round 14 (their action streams), one position each at
round bucket 13 for player 1, replayed to the tick. The acceptance of the scoping doc (§4 ``act-batch``): 2 positions
x 4 plans x 2 reaction sets inline == pool == the in-match finders' verdicts (``find_kill`` / ``find_vulnerabilities``
on the same positions); the records validate against ``declog``; the sampler covers every round bucket of a recorded
stream; the throughput is printed, not asserted.
"""

from __future__ import annotations

import time

import pytest

from bloonsim.decision.declog import (KILL_MAP, VULN_MAP, ForkRecord, MemorySink, canonical_json, strip_volatile)
from bloonsim.decision.forkpool import ForkPool, ForkPoolError, InProcessExecutor
from bloonsim.decision.positions import (read_positions, record_streams, replay_positions, replay_to_tick,
                                         sample_positions, write_positions)
from bloonsim.match.forks import KillSpec, VulnSpec, run_forks

pytestmark = pytest.mark.needs_game_data

ME = 1
BUCKET = 13
LATTICE = dict(max_variants=4, max_pairs=2)


@pytest.fixture(scope="module")
def streams(gd):
    from bloonsim.match.pool import meta_jobs

    return record_streams(meta_jobs(2, maps=("park",), max_round=14, seed=1), workers=0, gd=gd)


@pytest.fixture(scope="module")
def positions(gd, streams):
    pos = sample_positions(streams, buckets=(BUCKET,), per_bucket=1, sides=(ME,), seed=1, workers=0, gd=gd)
    assert len(pos) == 2
    pairs = list(replay_positions(pos, streams, workers=0, gd=gd))
    assert all(ms is not None and ms.tick == p.tick for p, ms in pairs)
    return pairs


@pytest.fixture(scope="module")
def pool(gd):
    p = ForkPool(gd, 3)
    yield p
    p.close()


def _specs(sets=("none", "joint")):
    return [KillSpec(max_plans=4, sets=sets, sets_when="always", lattice=LATTICE),
            VulnSpec(max_plans=4, sets=sets, sets_when="always")]


def _forks(sink: MemorySink) -> list[dict]:
    return [strip_volatile(r, versions=True) for r in sink.by_type("fork")]


def _key(r: dict) -> tuple:
    p = r["question"].get("plan")
    return (r["ids"]["position_id"], r["kind"], r["question"]["level"], p["key"] if p else "baseline",
            r["question"]["reaction_set"])


# ------------------------------------------------------------------------------------------------------------------
# the sampler
# ------------------------------------------------------------------------------------------------------------------

def test_sampler_covers_every_round_bucket_and_replays_to_the_tick(gd, streams, tmp_path):
    pos = sample_positions(streams, buckets=range(5, 31), per_bucket=1, sides=(0, 1), seed=1, workers=0, gd=gd)
    for i, s in enumerate(streams):
        mine = [p for p in pos if p.source["match"] == i]
        rounds = {p.params["round"] for p in mine}
        # every round played (the round the match ended in has ticks only if it lasted >= the sampler's step)
        assert set(range(5, min(30, s.end_round))) <= rounds <= set(range(5, min(30, s.end_round) + 1)), \
            (i, sorted(rounds), s.end_round)
        ticks = [p.tick for p in mine if p.side == 0]
        assert ticks == sorted(ticks) and len(set(ticks)) == len(ticks)  # later bucket, later tick
        assert all(p.tick % 6 == 0 and p.tick < s.end_tick for p in mine)
        assert all(p.kind == "match" and p.map == "park" and p.config["map_name"] == "park" for p in mine)
    # deterministic: the same draw again; a different seed draws other ticks
    again = sample_positions(streams, buckets=range(5, 31), per_bucket=1, sides=(0, 1), seed=1, workers=0, gd=gd)
    assert [p.to_dict() for p in again] == [p.to_dict() for p in pos]
    other = sample_positions(streams, buckets=range(5, 31), per_bucket=1, sides=(0,), seed=2, workers=0, gd=gd)
    assert [p.tick for p in other] != [p.tick for p in pos if p.side == 0]
    # the replayed state is at the tick and in the bucket's round; past the end there is no position
    s0 = streams[0]
    for p in [q for q in pos if q.source["match"] == 0 and q.side == 0][::4]:
        ms = replay_to_tick(s0.config, s0.actions, p.tick, gd)
        assert ms is not None and ms.tick == p.tick and int(ms.round.current) == p.params["round"]
    assert replay_to_tick(s0.config, s0.actions, s0.end_tick + 600, gd) is None
    # the pooled replay gives the same states as the inline one (hash) and the files round-trip
    some = [q for q in pos if q.params["round"] in (6, BUCKET)]
    inline = {(p.source["match"], p.tick, p.side): ms for p, ms in replay_positions(some, streams, workers=0, gd=gd)}
    from bloonsim.fast import state_hash

    pooled = list(replay_positions(some, streams, workers=2, gd=gd))
    assert [state_hash(ms, gd) for _, ms in pooled] == \
        [state_hash(inline[(p.source["match"], p.tick, p.side)], gd) for p, _ in pooled]
    pj, ps = write_positions(tmp_path / "set", some, streams)
    back, bstreams = read_positions(pj)
    assert [b.to_dict() for b in back] == [{**q.to_dict(), "source": {**q.source, "streams": ps.name}} for q in some]
    assert bstreams is not None and [b.actions for b in bstreams] == [s.actions for s in streams]


# ------------------------------------------------------------------------------------------------------------------
# the batched worker message
# ------------------------------------------------------------------------------------------------------------------

def test_batched_message_equals_single_jobs(gd, positions, pool):
    from bloonsim.decision.killfinder import KillFinder
    from bloonsim.decision.rushes import lattice_for_state
    from bloonsim.match.actions import SetLives

    _, ms = positions[0]
    cash = float(ms.players[ME].cash)
    plans = lattice_for_state(ms, ME, gd, cash=cash, **LATTICE).plans(7)
    ref = KillFinder(ms, 1 - ME, gd, attacker_cash=cash, executor=InProcessExecutor())
    jobs = [ref.kill_job(p) for p in plans] + [ref.kill_job(None)]
    want = ref.session().results(jobs)
    ref.close()
    kf = KillFinder(ms, 1 - ME, gd, attacker_cash=cash, executor=pool)
    s = kf.session()
    got = s.results_batched(jobs, batch=3)  # three messages of 3, 3, 2 jobs
    assert got == want
    before = pool.stats.jobs
    s.prefetch_batches(jobs, batch=3)  # nothing new: every job is done already
    assert pool.stats.jobs == before and s.results_batched(jobs[::-1], batch=3) == want[::-1]
    kf.close()
    # a job that needs the Python engine fails inside the batch, the others of the batch still answer
    bad = KillFinder(ms, 1 - ME, gd, attacker_cash=cash, executor=pool)
    bad.base.submit(1 - ME, SetLives(5))
    bs = bad.session()
    bs.prefetch_batches(jobs[:2], batch=2)
    with pytest.raises(ForkPoolError) as ei:
        bs.result(jobs[0])
    assert ei.value.kind == "native"
    bad.close()
    assert KillFinder(ms, 1 - ME, gd, attacker_cash=cash, executor=pool).fork(jobs[0]) == want[0]


# ------------------------------------------------------------------------------------------------------------------
# inline == pool == the in-match finders
# ------------------------------------------------------------------------------------------------------------------

def test_two_positions_four_plans_two_sets_inline_equals_pool_equals_finders(gd, positions, pool):
    from bloonsim.decision.killfinder import KillBudget, find_kill
    from bloonsim.decision.reactions import ReactionConfig, ReactionPolicy
    from bloonsim.decision.rushes import lattice_for_state
    from bloonsim.decision.vulnfinder import VulnBudget, find_vulnerabilities, opponent_plans

    pos = [p for p, _ in positions]
    specs = _specs()
    t0 = time.perf_counter()
    inline = MemorySink()
    st0 = run_forks(pos, specs, workers=0, states=positions, gd=gd, sink=inline)
    w0 = time.perf_counter() - t0
    t0 = time.perf_counter()
    pooled = MemorySink()
    st3 = run_forks(pos, specs, batch=5, states=positions, gd=gd, sink=pooled, executor=pool)
    w3 = time.perf_counter() - t0
    a, b = _forks(inline), _forks(pooled)
    assert len(a) == len(b) > 0 and a == b
    assert st0.forks == st3.forks == len(a) and st0.units == st3.units == 4 and st0.skipped == 0
    print(f"batch forker: {st0.forks} forks, inline {w0:.2f} s ({st0.forks / w0:.1f} forks/s), 3 workers "
          f"{w3:.2f} s ({st3.forks / w3:.1f} forks/s), batch 5")
    # the file form: header, forks, summary; every record validates against declog and carries the behaviour hash
    # the in-match finders stamp (the default behaviour when none is given)
    from bloonsim.decision.behaviour import load_behaviour

    bh = load_behaviour("default").hash
    types = [r["type"] for r in inline.records]
    assert types[0] == "header" and types[-1] == "summary" and set(types[1:-1]) == {"fork"}
    assert inline.records[0]["versions"]["behaviour_hash"] == bh and inline.records[0]["behaviour"]["hash"] == bh
    assert all(r["versions"]["behaviour_hash"] == bh for r in inline.by_type("fork"))
    for r in inline.by_type("fork"):
        fr = ForkRecord.from_dict(r)
        assert fr.to_dict() == r and canonical_json(r)
        assert fr.ids["role"] == "batch" and fr.ids["position_id"] and fr.ids["query_id"].startswith("batch:")
        assert fr.answer["source"] == "batch" and fr.extra == {}
        m = KILL_MAP if fr.kind == "kill" else VULN_MAP
        legacy = fr.to_trace()
        assert set(legacy) == set(m), (fr.kind, set(m) - set(legacy))
        assert {"side", "plan", "reaction_set", "start_offset", "attacker_cash", "tolerance", "allowance",
                "end_tick", "escalated", "rng_sample", "level"} <= set(fr.question)
        assert {"verdict", "raw_verdict", "ticks", "resolved", "pruned", "source"} <= set(fr.answer)
        assert "prior_rank" in fr.order
        assert {"compute_hash", "opponent_model_hash", "engine", "code_commit", "schema",
                "base_state_hash"} <= set(fr.versions or {})
    by_key = {_key(r): r for r in a}
    assert len(by_key) == len(a)
    # == the in-match finders on the same positions, same (plan, reaction set) forks
    for p, ms in positions:
        from bloonsim.decision.positions import position_id

        pid = position_id(p)
        cash = float(ms.players[ME].cash)
        plans = lattice_for_state(ms, ME, gd, cash=cash, **LATTICE).plans(4)
        res = find_kill(ms, 1 - ME, plans, KillBudget(max_forks=10 ** 6, refine_forks=0, stop_at_first_robust=False,
                                                       prune_margin=None, cost_prune=False),
                        gd=gd, attacker_cash=cash, executor=InProcessExecutor())
        want = {}
        for v in res.evaluated:
            assert v.verdict != "pruned"
            want[(v.plan.key, "none")] = (v.verdict, v.lives_taken, v.leak_tick, v.death_tick, v.ticks)
            for name, verdict in v.reactions.items():
                if verdict != "kill*":
                    want[(v.plan.key, name)] = (verdict,)
        n = 0
        for (pk, sk), exp in want.items():
            r = by_key.get((pid, "kill", "cash", pk, sk))
            if r is None:
                assert sk not in ("none", "all"), (pk, sk)  # only single reactions are outside the two sets
                continue
            n += 1
            ans = r["answer"]
            got = (ans["verdict"], ans["lives_taken"], ans["leak_tick"], ans["death_tick"], ans["ticks"])
            assert got[:len(exp)] == exp, (pk, sk, got, exp)
        assert n >= len(plans) and all((pid, "kill", "cash", q.key, "none") in by_key for q in plans)
        bl = by_key[(pid, "kill", "cash", "baseline", "baseline")]
        assert bl["answer"]["leak_tick"] == res.natural_leak
        # the vulnerability finder
        opp_cash = float(ms.players[1 - ME].cash)
        tol = int(int(ms.players[ME].lives) * 0.10)
        vplans = opponent_plans(ms, ME, gd, cash=opp_cash, max_plans=4)
        pol = ReactionPolicy(gd, ME, ReactionConfig())
        rep = find_vulnerabilities(ms, ME, vplans, pol, VulnBudget(max_forks=10 ** 6, prune=False), gd=gd,
                                   opp_cash=opp_cash, tolerance=tol, executor=InProcessExecutor())
        n = 0
        for row in rep.trace:
            if row.get("escalated") or row.get("offset"):
                continue
            r = by_key.get((pid, "vuln", "cash", row["plan"], row["set"]))
            if r is None:
                assert row["set"] not in ("none", "baseline"), row
                continue
            n += 1
            ans = r["answer"]
            got = (ans["verdict"], ans["lives_lost"], ans["leak_tick"], ans["death_tick"], ans["ticks"])
            assert got == (row["verdict"], row["lives_lost"], row["leak_tick"], row["death_tick"], row["ticks"]), \
                (row, got)
        assert n >= len(vplans) + 1
        assert by_key[(pid, "vuln", "cash", "baseline", "baseline")]["answer"]["lives_lost"] == rep.baseline_lost
