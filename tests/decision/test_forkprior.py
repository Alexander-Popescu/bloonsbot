"""The learned fork order (branch ``train-prior``; G4 plan §3.5, ``decision/forkprior.py``, ``docs/training/PRIOR.md``).

Checked:

* default byte-equal: the default behaviour's ``PlanPrior`` is main's (fields, repr, hash of the behaviour); an
  unbound ``learned`` prior and a ``formula`` prior give pickle-equal lattices (the fixtures and
  ``actions_digests.json`` are the gate's ``test_declog`` / ``test_actions``);
* the behaviour reads ``plan_prior.mode`` / ``plan_prior.floor`` and refuses a learned mode without a 32-input net;
* ``context_features``: 24 named floats, hand-checked on the B3 ``base`` board;
* ``learned_order``: the floor keeps its slots, the rest by score, ties by the cheap rank;
* a planted ``learned`` prior (one dense layer that reverses the cheap order) on the B3 boards and Park r22, through
  the ``LATTICE`` query (kill lattice and threat lattice): the plan set equals the cheap one, the floor plans keep
  their slots, the order below changes, ``RushPlan.prior`` is the learned score, the prior is bound to the right
  defender; ``shadow`` keeps the order; the native lattice build still runs (no fallback);
* every verdict of every plan both orders forked is equal (KILL and THREAT queries at a think's budget on the four
  boards; ``tools/replay_decisions.py --compare-behaviours`` on the B3 positions: 0 verdict diffs, slow);
* determinism: the planted order on 0 / 8 fork workers (records equal) and in a second process.
"""

from __future__ import annotations

import json
import pickle
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

for _p in (Path(__file__).resolve().parent, Path(__file__).resolve().parents[2] / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

REPO = Path(__file__).resolve().parents[2]
ME = 1
KW_KILL = dict(spacing_options="allout,spaced:2", horizon_s=2.0, max_pairs=8)
KW_THREAT = dict(spacing_options="allout", max_variants=6, max_pairs=4, horizon_s=6.0)
DEFAULT_HASH = "d67d84f9a3677718eea0cbe8299d9dcdb61f5db0be40f42047767eeae0555989"


# ------------------------------------------------------------------------------------------------------------------
# the planted prior
# ------------------------------------------------------------------------------------------------------------------

def planted_arrays(sign: float = -1.0) -> dict:
    """One dense layer over plan_features || ctx: ``sign`` x (RBE/$ + 0.05 sqrt(RBE) + 0.1 boosted) + 0.01 round.
    ``sign`` -1 roughly reverses the cheap order (the formula grows with RBE/$, sqrt(RBE) and the boost)."""
    from bloonsim.decision.forkprior import FEATURES, N_FEATURES
    from bloonsim.decision.nets import encode_spec

    w = np.zeros((N_FEATURES, 1), dtype=np.float32)
    w[0, 0], w[2, 0], w[3, 0] = sign * 1.0, sign * 0.05, sign * 0.1
    w[8, 0] = 0.01  # the context's round: the same on every row of a lattice (exercises the context columns)
    spec = {"kind": "score", "nets": {"main": {"act": "relu", "out_act": None}}, "features": FEATURES,
            "trained": {"planted": "reverse" if sign < 0 else "forward"}}
    return {"plan_prior/main/l0.w": w, "plan_prior/main/l0.b": np.zeros((1,), dtype=np.float32),
            "plan_prior/__spec__": encode_spec(spec)}


def write_planted(out_dir: Path, name: str = "planted_rev", mode: str = "learned", floor: str = "tags",
                  sign: float = -1.0) -> Path:
    from bloonsim.train.behaviours import write_behaviour

    return write_behaviour(name, overrides={"plan_prior.mode": mode, "plan_prior.floor": floor},
                           arrays=planted_arrays(sign), out_dir=out_dir, overwrite=True,
                           doc="tests/decision/test_forkprior.py: a planted plan prior")


@pytest.fixture(scope="module")
def planted(tmp_path_factory):
    from bloonsim.decision.behaviour import load_behaviour

    d = tmp_path_factory.mktemp("planted_prior")
    return {"dir": d, "learned": load_behaviour(write_planted(d)),
            "shadow": load_behaviour(write_planted(d, "planted_shadow", mode="shadow")),
            "k3": load_behaviour(write_planted(d, "planted_k3", floor="3")),
            "path": write_planted(d)}


def _boards(gd):
    import test_killfinder as tk
    import test_vulnfinder as tv

    from bloonsim.match.snapshot import clone_state

    out = [(k, tv.board(gd, k), ME) for k in ("base", "rhs", "farms")]  # (name, state, our side)
    out.append(("park_r22", clone_state(tk.boards(gd, "park")[22], drop_events=True), 0))
    return out


def _lattice_query(gd, ms, prior, *, side, opponent: bool, cash: float, n: int):
    from bloonsim.decision.queries import Query, QuerySpec

    if opponent:
        params = dict(opponent=True, me=side, cash=cash, max_plans=n, prior=prior, **KW_THREAT)
    else:
        params = dict(sender=side, cash=cash, max_plans=n, prior=prior, **KW_KILL)
    return Query.run(ms, QuerySpec("LATTICE", params, query_id="LATTICE@t"), gd=gd).answer


# ------------------------------------------------------------------------------------------------------------------
# default byte-equal, behaviour reads
# ------------------------------------------------------------------------------------------------------------------

def test_default_prior_is_mains():
    from bloonsim.decision.behaviour import PlanPrior, load_behaviour
    from bloonsim.decision.rushes import DEFAULT_PRIOR

    d = load_behaviour("default")
    assert d.hash == DEFAULT_HASH
    pp = d.plan_prior
    assert pp == PlanPrior() == DEFAULT_PRIOR and hash(pp) == hash(PlanPrior())
    assert (pp.mode, pp.floor, pp.ctx, pp.net, pp.fn) == ("formula", "tags", None, None, None)
    assert repr(pp) == "PlanPrior(speed_w=0.25, boost_mult=1.15, fn_hash='')"  # main's repr
    assert pp.bind((1.0,) * 24) is pp  # a formula prior ignores the context


def test_behaviour_reads_mode_and_floor_and_refuses_bad_ones(tmp_path):
    from bloonsim.decision.behaviour import load_behaviour
    from bloonsim.train.behaviours import write_behaviour

    b = load_behaviour(write_planted(tmp_path))
    pp = b.plan_prior
    assert pp.mode == "learned" and pp.floor == "tags" and pp.fn is None and pp.net is b.fns["plan_prior"]
    assert pp.fn_hash == b.fns["plan_prior"].model_hash and b.hash != DEFAULT_HASH
    assert load_behaviour(write_planted(tmp_path, "p_k", floor="3")).plan_prior.floor == "3"
    with pytest.raises(ValueError, match="needs a plan_prior net"):
        write_behaviour("p_nonet", overrides={"plan_prior.mode": "learned"}, out_dir=tmp_path, doc="x")
    with pytest.raises(ValueError, match="plan_prior.mode"):
        write_behaviour("p_badmode", overrides={"plan_prior.mode": "fancy"}, arrays=planted_arrays(),
                        out_dir=tmp_path, doc="x")
    with pytest.raises(ValueError, match="floor"):
        write_behaviour("p_badfloor", overrides={"plan_prior.mode": "learned", "plan_prior.floor": "most"},
                        arrays=planted_arrays(), out_dir=tmp_path, doc="x")
    arr = planted_arrays()
    arr["plan_prior/main/l0.w"] = arr["plan_prior/main/l0.w"][:8]  # an 8-input net (plan features only)
    with pytest.raises(ValueError, match="32"):
        write_behaviour("p_dim", overrides={"plan_prior.mode": "learned"}, arrays=arr, out_dir=tmp_path, doc="x")
    # formula mode with the same weights would feed the net 8 features: the learned modes are the only users
    assert not (tmp_path / "p_nonet.json").exists()


def test_bind_and_hash_key_on_the_context(planted):
    pp = planted["learned"].plan_prior
    a, b = pp.bind((0.5,) * 24), pp.bind((0.25,) * 24)
    assert a.ctx == (0.5,) * 24 and a != b and hash(a) != hash(b) and a == pp.bind([0.5] * 24)
    assert a.net is pp.net and a.mode == "learned" and pp.ctx is None and a.bind(a.ctx) is a


# ------------------------------------------------------------------------------------------------------------------
# features and the order
# ------------------------------------------------------------------------------------------------------------------

@pytest.mark.needs_game_data
def test_context_features_by_hand_on_b3_base(gd):
    import test_vulnfinder as tv

    from bloonsim.analysis._core import TOWER_BOOST
    from bloonsim.decision import forkprior as fp
    from bloonsim.decision.reactions import RED_HOT_SPIKES
    from bloonsim.match import powers as mp

    assert (fp.TOWER_BOOST, fp.RED_HOT_SPIKES) == (TOWER_BOOST, RED_HOT_SPIKES)
    assert len(fp.CONTEXT_NAMES) == fp.N_CONTEXT == 24 and fp.N_FEATURES == 32
    ms = tv.board(gd, "base")
    for side in (0, 1):
        c = fp.context_features(ms, side, gd)
        assert len(c) == 24 and all(isinstance(x, float) for x in c)
        f = dict(zip(fp.CONTEXT_NAMES, c))
        assert f["round"] == pytest.approx(ms.sides[side].round.round / 30.0)
        assert f["lives"] == pytest.approx(ms.players[side].lives / 150.0)
        assert f["cash"] == pytest.approx(ms.players[side].cash / 5000.0, rel=1e-6)
        towers = [t for t in ms.sides[side].towers.values() if t.kind == "tower"]
        assert f["farms"] == pytest.approx(sum(t.type_name == "BananaFarm" for t in towers) / 4.0)
        chips = [t for t in towers if t.type_name == "Bloonchipper"]
        assert chips, "the meta board has a Bloonchipper"
        assert f["Bloonchipper.count"] == pytest.approx(len(chips) / 4.0)
        assert f["Bloonchipper.max_tier"] == pytest.approx(max(max(t.p1, t.p2) for t in chips) / 4.0)
        t = mp.tracker(ms, side, TOWER_BOOST)
        assert f["tb_uses_left"] == pytest.approx(min(3, t.max_uses - t.uses) / 3.0)
        assert f["tb_ready"] == (1.0 if mp.is_ready(ms, gd, side, TOWER_BOOST) else 0.0)
    rhs = tv.board(gd, "rhs")  # the Tower Boost uses exhausted on our side
    assert dict(zip(fp.CONTEXT_NAMES, fp.context_features(rhs, ME, gd)))["tb_uses_left"] == 0.0


def test_learned_order_floor_and_ties():
    from types import SimpleNamespace as N

    from bloonsim.decision.forkprior import floor_slots, learned_order

    a, b, c = frozenset({"camo"}), frozenset(), frozenset({"regrow"})
    plans = [N(k="p0", level=0, tags=b), N(k="p1", level=0, tags=a), N(k="p2", level=0, tags=c),
             N(k="p3", level=0, tags=b), N(k="p4", level=1, tags=a), N(k="p5", level=1, tags=frozenset({"x"})),
             N(k="p6", level=0, tags=a)]
    assert floor_slots(plans, "tags") == [0, 1, 2]  # the first of every tag set at level 0
    assert floor_slots(plans, "2") == [0, 1] and floor_slots(plans, 0) == [] and floor_slots(plans, "99") == list(
        range(7))
    with pytest.raises(ValueError):
        floor_slots(plans, "most")
    s = [0.0, 0.0, 0.0, 1.0, 5.0, 5.0, 3.0]
    assert [p.k for p in learned_order(plans, s, "tags")] == ["p0", "p1", "p2", "p4", "p5", "p6", "p3"]
    assert [p.k for p in learned_order(plans, s, "0")] == ["p4", "p5", "p6", "p3", "p0", "p1", "p2"]
    assert [p.k for p in learned_order(plans, [1.0] * 7, "0")] == [p.k for p in plans]  # ties: the cheap rank
    with pytest.raises(ValueError):
        learned_order(plans, s[:3])


# ------------------------------------------------------------------------------------------------------------------
# the planted prior on the boards
# ------------------------------------------------------------------------------------------------------------------

@pytest.mark.needs_game_data
def test_planted_prior_reorders_only_below_the_floor_on_the_boards(gd, planted):
    from bloonsim.decision import forkprior as fp
    from bloonsim.decision import rushes
    from bloonsim.decision.behaviour import load_behaviour

    default = load_behaviour("default").plan_prior
    learned = planted["learned"].plan_prior
    shadow = planted["shadow"].plan_prior
    k3 = planted["k3"].plan_prior
    moved = 0
    for name, ms, us in _boards(gd):
        for opponent, n, cash in ((False, 24, 2000.0), (True, 12, 1500.0)):
            # kill lattice: we send (``sender``), the opponent defends; threat lattice: they send, we defend (``me``)
            sender, defender = (1 - us, us) if opponent else (us, 1 - us)
            rushes.clear_caches()
            cheap = _lattice_query(gd, ms, default, side=us, opponent=opponent, cash=cash, n=n)
            got = _lattice_query(gd, ms, learned, side=us, opponent=opponent, cash=cash, n=n)
            sh = _lattice_query(gd, ms, shadow, side=us, opponent=opponent, cash=cash, n=n)
            kk = _lattice_query(gd, ms, k3, side=us, opponent=opponent, cash=cash, n=n)
            what = (name, "threat" if opponent else "kill")
            ck = [p.key for p in cheap.plans]
            gk = [p.key for p in got.plans]
            assert ck and sorted(ck) == sorted(gk) and len(set(gk)) == len(gk), what  # the plan set: the cheap one
            floor = fp.floor_slots(cheap.plans, "tags")
            assert floor and all(gk[i] == ck[i] for i in floor), what  # the floor keeps its slots
            assert [p.key for p in kk.plans[:3]] == ck[:3] and sorted(p.key for p in kk.plans) == sorted(ck), what
            # the bound context is the defender's board
            ctx = fp.context_features(ms, defender, gd)
            if not opponent:
                assert got.lattice.prior.ctx == ctx and got.lattice.prior.mode == "learned", what
            # RushPlan.prior is the learned score: one batched call over the cut list in the cheap order
            by = {p.key: p for p in got.plans}
            by_key = rushes.lattice_for_state(ms, sender, gd, cash=cash).by_key
            want = fp.score_plans(learned.bind(ctx), cheap.plans, by_key)
            assert [by[p.key].prior for p in cheap.plans] == [float(v) for v in want.tolist()], what
            rest = [k for i, k in enumerate(gk) if i not in floor]
            assert [by[k].prior for k in rest] == sorted((by[k].prior for k in rest), reverse=True), what
            moved += int(gk != ck)
            # shadow: the cheap order, the learned score logged
            assert [p.key for p in sh.plans] == ck, what
            assert [p.prior for p in sh.plans] == [by[k].prior for k in ck], what
            # every other field is the cheap plan's
            for p in got.plans:
                q = next(x for x in cheap.plans if x.key == p.key)
                assert (p.purchase_ticks, p.sends, p.cost, p.level, p.tags) == (q.purchase_ticks, q.sends, q.cost,
                                                                               q.level, q.tags), what
    assert moved >= 6, moved  # the reversing prior moves the order below the floor on (nearly) every lattice


@pytest.mark.needs_game_data
def test_unbound_learned_prior_is_the_formula_and_the_native_build_runs(gd, planted):
    from bloonsim import fast
    from bloonsim.decision import rushes
    from bloonsim.decision.rushes import lattice_for_state

    learned = planted["learned"].plan_prior
    for name, ms, us in _boards(gd)[:2]:
        rushes.clear_caches()
        a = lattice_for_state(ms, us, gd, cash=2000.0, **KW_KILL).plans(64)
        rushes.clear_caches()
        b = lattice_for_state(ms, us, gd, cash=2000.0, prior=learned, **KW_KILL).plans(64)
        assert pickle.dumps(a) == pickle.dumps(b), name  # unbound: exactly the cheap order
    if rushes._native_build() is None:
        pytest.skip("no native lattice build in this checkout")
    lib = fast.lib
    lib.lattice_reset_stats()
    rushes.clear_caches()
    ms = _boards(gd)[0][1]
    ctx = (0.3,) * 24
    lattice_for_state(ms, ME, gd, cash=2000.0, prior=learned.bind(ctx), **KW_KILL).plans(64)
    st = lib.lattice_stats()
    assert st["calls"] > 0 and st["fallbacks"] == 0, st  # the learned modes keep fn None: the native build


# ------------------------------------------------------------------------------------------------------------------
# verdicts unchanged
# ------------------------------------------------------------------------------------------------------------------

def _verdicts(q) -> dict:
    out = {}
    for r in q.fork_records:
        plan = (r.question.get("plan") or {}).get("key")
        if plan is None:
            continue
        v = str(r.answer.get("verdict"))
        if v != "pruned":
            out[(plan, r.question.get("reaction_set"), r.question.get("start_offset"))] = v
    return out


def _kill_and_threat(gd, ms, us, prior, executor=None):
    from bloonsim.decision.queries import Budget, Query, QuerySpec
    from bloonsim.decision.reactions import ReactionConfig, ReactionPolicy

    kl = _lattice_query(gd, ms, prior, side=us, opponent=False, cash=2000.0, n=24)
    kill = Query.run(ms, QuerySpec("KILL", dict(side=1 - us, plans=kl.plans, attacker_cash=2000.0, refine_forks=0),
                                   Budget(12, None), query_id="KILL@t"), gd=gd, executor=executor)
    tl = _lattice_query(gd, ms, prior, side=us, opponent=True, cash=1500.0, n=12)
    pol = ReactionPolicy(gd, us, ReactionConfig())
    threat = Query.run(ms, QuerySpec("THREAT", dict(me=us, plans=tl.plans, policy=pol, opp_cash=1500.0, tolerance=15,
                                                    next_decision=ms.tick, period=6, start_offsets="0"),
                                     Budget(10, 60000), query_id="THREAT@t"), gd=gd, executor=executor)
    return kl, kill, tl, threat


@pytest.mark.needs_game_data
def test_every_verdict_both_orders_forked_is_equal_on_the_boards(gd, planted):
    """KILL (12 forks) and THREAT (10 forks) at the cheap and at the planted order: the plans both forked have the
    same verdict per (plan, reaction set, offset); the forked sets differ (the budget meets other plans first)."""
    from bloonsim.decision import rushes
    from bloonsim.decision.behaviour import load_behaviour

    default = load_behaviour("default").plan_prior
    learned = planted["learned"].plan_prior
    shared = differ = 0
    rows = []
    for name, ms, us in _boards(gd):
        rushes.clear_caches()
        _, ka, _, ta = _kill_and_threat(gd, ms, us, default)
        rushes.clear_caches()
        _, kb, _, tb = _kill_and_threat(gd, ms, us, learned)
        for kind, a, b in (("kill", ka, kb), ("threat", ta, tb)):
            va, vb = _verdicts(a), _verdicts(b)
            both = set(va) & set(vb)
            assert all(va[k] == vb[k] for k in both), (name, kind, {k: (va[k], vb[k]) for k in both
                                                                    if va[k] != vb[k]})
            shared += len(both)
            differ += int(set(va) != set(vb))
            rows.append((name, kind, len(va), len(vb), len(both)))
    print("\nboard / lattice: forks cheap, forks learned, shared (plan, set, offset) verdicts:", rows)
    assert shared >= 20 and differ >= 1, (shared, differ, rows)


@pytest.mark.needs_game_data
def test_planted_order_equal_on_0_and_8_fork_workers(gd, planted):
    from bloonsim.decision import rushes
    from bloonsim.decision.forkpool import executor_for

    learned = planted["learned"].plan_prior
    name, ms, us = _boards(gd)[0]
    rushes.clear_caches()
    k0, kill0, t0, threat0 = _kill_and_threat(gd, ms, us, learned)
    rushes.clear_caches()
    k8, kill8, t8, threat8 = _kill_and_threat(gd, ms, us, learned, executor=executor_for(8, gd))  # the shared pool
    assert [(p.key, p.prior) for p in k0.plans] == [(p.key, p.prior) for p in k8.plans]
    assert [(p.key, p.prior) for p in t0.plans] == [(p.key, p.prior) for p in t8.plans]
    strip = ("wall_ms", "worker")
    for a, b in ((kill0, kill8), (threat0, threat8)):
        ra = [{**r.as_dict(), "answer": {k: v for k, v in r.answer.items() if k not in strip}} for r in a.fork_records]
        rb = [{**r.as_dict(), "answer": {k: v for k, v in r.answer.items() if k not in strip}} for r in b.fork_records]
        assert ra == rb


_SUB = """
import json, sys
sys.path[:] = json.loads(sys.argv[1])  # the parent's path: the same numpy build (its BLAS) as the parent
sys.path.insert(0, {tests!r})
from bloonsim.data.gamedata import load_game_data
from bloonsim.decision.behaviour import load_behaviour
import test_forkprior as t
gd = load_game_data()
b = load_behaviour({path!r})
print(json.dumps(t._scenario_order(gd, b.plan_prior)))
"""


def _scenario_order(gd, prior) -> list:
    """The planted order of the kill and threat lattices of a planted scenario (Park, round 18, no towers): cheap to
    build in a second process."""
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    meta = ("Bloonchipper", "BananaFarm", "MonkeyApprentice")
    cfg = MatchConfig(map_name="park", loadouts=(Loadout(meta), Loadout(meta)), seed=1)
    ms = build_state(Scenario(config=cfg, round=18, time_into_round=0.0,
                              players=(PlayerSpec(cash=3000.0, income=300.0, lives=150),
                                       PlayerSpec(cash=2500.0, income=300.0, lives=120)), natural_waves="none"), gd)
    out = []
    for opponent in (False, True):
        a = _lattice_query(gd, ms, prior, side=0, opponent=opponent, cash=3000.0, n=24)
        out.append([[p.key, p.prior] for p in a.plans])
    return out


@pytest.mark.needs_game_data
def test_planted_order_equal_in_a_second_process(gd, planted):
    from bloonsim.decision import rushes

    rushes.clear_caches()
    here = _scenario_order(gd, planted["learned"].plan_prior)
    assert here[0] and here[1]
    code = _SUB.format(tests=str(Path(__file__).resolve().parent), path=str(planted["path"]))
    r = subprocess.run([sys.executable, "-I", "-c", code, json.dumps(sys.path)], capture_output=True, text=True,
                       cwd=str(REPO), timeout=300)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout.strip().splitlines()[-1]) == here


@pytest.mark.slow
@pytest.mark.needs_game_data
def test_compare_behaviours_b3_zero_verdict_diffs(gd, planted):
    """``tools/replay_decisions.py --compare-behaviours default <planted> --positions b3:base,b3:rhs,b3:farms``:
    0 verdict diffs before the divergence (the player plays 8 s of each board with both behaviours)."""
    import replay_decisions as rd

    cmp = rd.compare_behaviours("default", str(planted["path"]), ["b3:base", "b3:rhs", "b3:farms"], gd)
    print("\n" + rd.format_comparison(cmp, 12))
    assert cmp["counts"]["verdicts"] == 0, cmp["counts"]
    assert cmp["hashes"]["a"] != cmp["hashes"]["b"]
