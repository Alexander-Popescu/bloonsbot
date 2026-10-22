"""The ordering surrogate's trainer (branch ``train-prior``; G4 plan §3.5, ``bloonsim/train/prior.py``,
``tools/train_prior.py``, ``docs/training/PRIOR.md``).

Checked:

* rows from a synthetic ``ForkRecord`` file: grouping by query, the cheap rank, the kill label (no-reaction + joint
  sets all ``kill``; a capped ``unresolved`` is not one), the threat label (the joint set not ``held``), pruned plans
  and the baseline dropped, the fork counts;
* ``evaluate`` on the planted file with a planted score: hand-computed decisive ranks, the within-k shares, the forks
  to the decisive fork, the floor;
* the trainer: two fits with ``threads=1`` export identical bytes, another seed other bytes, the loss falls, numpy ==
  torch within 1e-5 on the exported net (the standardisation folded into the first layer), the export loads as a
  ``learned`` behaviour through ``tools/train_prior.py export``;
* the split by match is stable; the positions file is found next to a label file;
* end to end on a real (short) position set: the batch forker's labels, the replay featurizer's rows equal the
  features of the replayed lattice, and ``tools/train_prior.py fit`` / ``eval`` run on the files.
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

import numpy as np
import pytest

from bloonsim.train import prior as tp

_TOOLS = Path(__file__).resolve().parents[2] / "tools"
if str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

ME = 1


class _Col0:
    """A planted score function: the first feature column."""

    model_hash = "planted"

    def score(self, x):
        return np.asarray(x, dtype=np.float32)[:, 0].copy()


def _rec(kind, qid, key, rank, set_name, verdict, *, match="m0", side=0, level=0, pruned=False, plan=True):
    p = {"key": key, "composition": [[key.split("|")[0].split("x", 1)[1], 1]], "boost": "none", "level": level} \
        if plan else None
    return {"type": "fork", "kind": kind,
            "ids": {"query_id": qid, "match_id": match, "position_id": f"{match}:r10:p{side}:t60", "role": "batch"},
            "question": {"kind": kind, "side": side, "plan": p, "set_name": set_name, "reaction_set": set_name},
            "answer": {"verdict": verdict, "pruned": pruned}, "order": {"prior_rank": rank}}


def planted_records() -> list[dict]:
    r = []
    # K1 (kill): P3 is the one robust kill (none + joint kill); P1's joint fails; baseline record first
    r.append(_rec("kill", "K1", None, None, "baseline", "held", plan=False))
    for i, (none, joint) in enumerate((("held", None), ("kill", "held"), ("held", None), ("kill", "kill"),
                                       ("held", None))):
        key = f"1xP{i}|allout"
        r.append(_rec("kill", "K1", key, i, "none", none, level=0 if i < 3 else 1))
        if joint is not None:
            r.append(_rec("kill", "K1", key, i, "joint", joint, level=0 if i < 3 else 1))
    r.append(_rec("kill", "K1", "1xP3|allout", 3, "single", "kill", level=1))  # a single set: not part of the rule
    # T1 (threat): Q2, Q3 not held under the joint set; Q1 broken without reactions only
    for i, (none, joint) in enumerate((("held", "held"), ("dead", "held"), ("dead", "dead"), ("leak", "leak"))):
        key = f"1xQ{i}|allout"
        r.append(_rec("vuln", "T1", key, i, "none", none, side=1))
        r.append(_rec("vuln", "T1", key, i, "joint", joint, side=1))
    # K2 (kill, another match): no robust kill (a capped kill is unresolved); a pruned plan is dropped
    r.append(_rec("kill", "K2", "1xR0|allout", 0, "none", "unresolved", match="m1"))
    r.append(_rec("kill", "K2", "1xR1|allout", 1, "none", "kill", match="m1"))
    r.append(_rec("kill", "K2", "1xR1|allout", 1, "joint", "fragile", match="m1"))
    r.append(_rec("kill", "K2", "1xR2|allout", 2, "none", "pruned", match="m1", pruned=True))
    return r


_TAGS = {"K1": [{"a"}, {"b"}, {"a"}, {"c"}, {"a"}], "T1": [set()] * 4, "K2": [set()] * 2}
_COL0 = {"K1": [0.1, 0.2, 0.3, 0.9, 0.4], "T1": [0.5, 0.1, 0.2, 0.8], "K2": [0.3, 0.6]}


def planted_features(queries) -> None:
    for q in queries:
        x = np.zeros((q.n, 32), dtype=np.float32)
        x[:, 0] = _COL0[q.query_id]
        q.x = x
        q.tags = [frozenset(t) for t in _TAGS[q.query_id]]


def _write(path: Path, records) -> Path:
    from bloonsim.decision.declog import JsonlWriter

    with JsonlWriter(path) as w:
        for r in records:
            w.write(r)
    return path


# ------------------------------------------------------------------------------------------------------------------
# rows and labels
# ------------------------------------------------------------------------------------------------------------------

def test_rows_labels_and_fork_counts_from_a_planted_file(tmp_path):
    p = _write(tmp_path / "planted.forks.jsonl.gz", planted_records())
    qs = {q.query_id: q for q in tp.load_queries([p])}
    assert sorted(qs) == ["K1", "K2", "T1"]
    k1, t1, k2 = qs["K1"], qs["T1"], qs["K2"]
    assert k1.role == "kill" and t1.role == "threat" and k1.match == "m0" and k2.match == "m1"
    assert k1.keys == [f"1xP{i}|allout" for i in range(5)] and k1.ranks == [0, 1, 2, 3, 4]
    assert k1.labels == [0, 0, 0, 1, 0] and k1.forks == [1, 2, 1, 3, 1] and k1.levels == [0, 0, 0, 1, 1]
    assert t1.labels == [0, 0, 1, 1] and t1.forks == [2, 2, 2, 2] and t1.side == 1
    assert k2.keys == ["1xR0|allout", "1xR1|allout"] and k2.labels == [0, 0]  # the pruned plan is dropped
    # an in-match threat log (no set names): the plan's last record decides
    rec = [_rec("vuln", "T9", "1xA|allout", 0, "", "dead"), _rec("vuln", "T9", "1xA|allout", 0, "", "held")]
    for r in rec:
        r["question"].pop("set_name")
    assert tp.group_queries(rec)[0].labels == [0]


def test_evaluate_hand_computed_ranks(tmp_path):
    qs = tp.load_queries([_write(tmp_path / "p.forks.jsonl.gz", planted_records())])
    planted_features(qs)
    cheap, learned = tp.query_orders(next(q for q in qs if q.query_id == "K1"), _Col0())
    assert cheap == [0, 1, 2, 3, 4] and learned == [0, 1, 3, 4, 2]  # the floor: the first of tag sets a, b
    rep = tp.evaluate(qs, _Col0())
    k, t = rep["roles"]["kill"], rep["roles"]["threat"]
    assert (k["queries"], k["decisive"]) == (2, 1) and (t["queries"], t["decisive"]) == (1, 1)
    assert k["rank_cheap"]["median"] == 4 and k["rank_learned"]["median"] == 3
    assert k["forks_cheap"] == 1 + 2 + 1 + 3 and k["forks_learned"] == 1 + 2 + 3
    assert k["fork_saving"] == pytest.approx(1 - 6 / 7)
    assert k["within_cheap"] == {"1": 0.0, "2": 0.0, "4": 1.0, "8": 1.0}
    assert k["within_learned"] == {"1": 0.0, "2": 0.0, "4": 1.0, "8": 1.0}
    assert t["rank_cheap"]["median"] == 3 and t["rank_learned"]["median"] == 2  # [Q0 (floor), Q3, Q2, Q1]
    assert t["forks_cheap"] == 6 and t["forks_learned"] == 4 and t["within_learned"]["2"] == 1.0
    # floor 0: nothing kept, K1 = [P3, P4, P2, P1, P0]
    k0 = tp.evaluate(qs, _Col0(), floor="0")["roles"]["kill"]
    assert k0["rank_learned"]["median"] == 1 and k0["forks_learned"] == 3
    text = tp.format_report(rep)
    assert "kill: 2 queries, 1 with a decisive plan" in text and "learned rank median 3" in text


def test_split_by_match_and_positions_path():
    ms = [f"park:{i}" for i in range(200)]
    s = [tp.split_of(m) for m in ms]
    assert s == [tp.split_of(m) for m in ms] and 60 < s.count("holdout") < 140
    assert tp.split_of("x", 0.0) == "train" and tp.split_of("x", 1.0) == "holdout"
    assert tp.positions_for("d/stage1.forks.jsonl.gz") == Path("d/stage1.positions.jsonl")
    assert tp.positions_for("d/a.jsonl") == Path("d/a.positions.jsonl")


# ------------------------------------------------------------------------------------------------------------------
# the trainer
# ------------------------------------------------------------------------------------------------------------------

def _synthetic_queries(n_q: int = 24, seed: int = 3):
    from numpy.random import PCG64, Generator

    g = Generator(PCG64(seed))
    qs = []
    for i in range(n_q):
        n = 6
        lab = [0] * n
        lab[int(g.integers(n))] = 1
        x = g.standard_normal((n, 32)).astype(np.float32)
        x[:, 0] += np.asarray(lab, dtype=np.float32) * 2.0  # the label is visible in column 0
        x[:, 9] = 5.0 + i * 0.1  # a context column: constant within a query, large scale (the standardisation)
        q = tp.LatticeQuery(query_id=f"q{i}", role="kill" if i % 2 else "threat", match=f"m{i % 5}",
                            position_id=None, side=0, keys=[f"k{j}" for j in range(n)], ranks=list(range(n)),
                            labels=lab, forks=[1] * n, levels=[0] * n, plans=[{}] * n)
        q.x, q.tags = x, [frozenset({str(j % 3)}) for j in range(n)]
        qs.append(q)
    return qs


def test_fit_is_deterministic_and_exports_the_numpy_net(tmp_path):
    torch = pytest.importorskip("torch")
    from bloonsim.decision.behaviour import _fns_from_npz, load_behaviour
    from bloonsim.decision.nets import MLPScoreFn
    from bloonsim.train.torchio import max_abs_diff, npz_bytes, save_npz

    qs = _synthetic_queries()
    a = tp.fit(qs, seed=1, threads=1, epochs=60)
    b = tp.fit(qs, seed=1, threads=1, epochs=60)
    c = tp.fit(qs, seed=2, threads=1, epochs=60)
    assert npz_bytes(a.arrays) == npz_bytes(b.arrays) and npz_bytes(a.arrays) != npz_bytes(c.arrays)
    assert a.losses == b.losses and a.losses[-1] < a.losses[0]
    assert a.rows == 24 * 6 and a.queries == 24 and a.pairs == 24 * 5 and a.trained["data"] == a.digest
    fns, _ = _fns_from_npz(io.BytesIO(npz_bytes(a.arrays)))
    fn = fns["plan_prior"]
    assert isinstance(fn, MLPScoreFn) and fn.net.in_dim == 32 and len(fn.net.layers) == 3
    assert fn.net.act == "relu" and fn.net.out_act == "sigmoid"
    X, _, _ = tp.matrix(qs)
    assert max_abs_diff(a.model, fn.net, X) < 1e-5  # raw features in (the standardisation folded)
    # the fitted order finds the labelled plan first more often than the cheap order (column 0 carries it)
    rep = tp.evaluate(qs, fn, floor="0")
    for r in rep["roles"].values():
        assert r["rank_learned"]["mean"] < r["rank_cheap"]["mean"]
    # export through the CLI: a learned behaviour that loads
    import train_prior

    npz = save_npz(tmp_path / "p.npz", a.arrays)
    assert train_prior.main(["export", "--npz", str(npz), "--name", "p_test", "--out-dir", str(tmp_path)]) == 0
    beh = load_behaviour(tmp_path / "p_test.json")
    assert beh.plan_prior.mode == "learned" and beh.plan_prior.net.model_hash == fn.model_hash
    assert torch is not None


# ------------------------------------------------------------------------------------------------------------------
# end to end on a short real position set
# ------------------------------------------------------------------------------------------------------------------

@pytest.mark.needs_game_data
def test_replay_featurizer_and_the_cli_on_real_labels(gd, tmp_path, capsys):
    from bloonsim.decision import forkprior as fp
    from bloonsim.decision.positions import (position_id, record_streams, replay_positions, sample_positions,
                                             write_positions)
    from bloonsim.decision.rushes import lattice_for_state
    from bloonsim.decision.vulnfinder import opponent_plans
    from bloonsim.match.forks import KillSpec, VulnSpec, run_forks
    from bloonsim.match.pool import meta_jobs

    streams = record_streams(meta_jobs(1, maps=("park",), max_round=8, seed=1), workers=0, gd=gd)
    pos = sample_positions(streams, buckets=(7,), per_bucket=1, sides=(ME,), seed=1, workers=0, gd=gd)
    assert len(pos) == 1
    base = tmp_path / "e2e"
    pj, _ = write_positions(base, pos, streams)
    lat_kw = dict(max_variants=4, max_pairs=2)
    specs = [KillSpec(levels=(1500.0,), max_plans=3, sets=("none", "joint"), sets_when="always", lattice=lat_kw),
             VulnSpec(max_plans=3, sets=("none", "joint"))]
    forks = tmp_path / "e2e.forks.jsonl.gz"
    run_forks(pos, specs, workers=0, streams=streams, gd=gd, out=forks)
    qs = tp.load_queries([forks])
    assert {q.role for q in qs} == {"kill", "threat"} and all(q.n == 3 for q in qs), [q.n for q in qs]
    got = tp.ReplayFeaturizer(tp.positions_for(forks), gd=gd)(qs)
    assert len(got) == 2 and tp.positions_for(forks) == pj
    (p, ms), = list(replay_positions(pos, streams, workers=0, gd=gd))
    assert all(q.position_id == position_id(p) for q in qs)
    for q in qs:
        if q.role == "kill":  # the kill unit: our side sends at the level's cash
            lat = lattice_for_state(ms, ME, gd, cash=1500.0, **lat_kw)
            plans = lat.plans(3)
            want = fp.feature_matrix(fp.plan_rows(plans, lat.by_key), fp.context_features(ms, 1 - ME, gd))
        else:  # the vuln unit: the opponent sends at their cash, we defend
            plans = opponent_plans(ms, ME, gd, cash=float(ms.players[1 - ME].cash), max_plans=3)
            by_key = lattice_for_state(ms, 1 - ME, gd, cash=float(ms.players[1 - ME].cash)).by_key
            want = fp.feature_matrix(fp.plan_rows(plans, by_key), fp.context_features(ms, ME, gd))
        assert [x.key for x in plans] == q.keys, q.role
        assert np.array_equal(q.x, want), q.role
        assert q.tags == [x.tags for x in plans], q.role
    # the CLI on the files: fit (a few epochs) and eval print, deterministic weights
    import train_prior

    pytest.importorskip("torch")
    for out in ("a.npz", "b.npz"):
        assert train_prior.main(["fit", "--forks", str(forks), "--out", str(tmp_path / out), "--epochs", "5"]) == 0
    assert (tmp_path / "a.npz").read_bytes() == (tmp_path / "b.npz").read_bytes()
    assert train_prior.main(["eval", "--forks", str(forks), "--npz", str(tmp_path / "a.npz"),
                             "--json", str(tmp_path / "rep.json")]) == 0
    text = capsys.readouterr().out
    assert "decisive-fork ranks" in text and "kill: 1 queries" in text and (tmp_path / "rep.json").exists()
