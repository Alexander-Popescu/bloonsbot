"""The ``hold_value`` and ``line_proposal`` hooks (branch ``train-value``; G4 plan §3.8 "Hooks wired", tests): a
``margin_v1`` bundle (numpy-built, no torch) gives a ``NetPolicy`` whose logits are masked and batched; a behaviour
without the bundle gives ``PriorityPolicy``; ``s3_base`` is ``default`` + the margin arbiter in act mode;
``line_proposal`` with ``default.json`` is ``OPS_SMALL`` element by element and a search with the behaviour is the
same mutation sequence and the same keys; the planted economy set passes with the planted linear policy and fails
with its negation."""

from __future__ import annotations

import hashlib
import io
from dataclasses import replace

import numpy as np
import pytest

from bloonsim.decision.behaviour import NetPolicy, _build, _fns_from_npz, line_hashes, load_behaviour
from bloonsim.decision.features import F, G
from bloonsim.decision.nets import encode_spec
from bloonsim.decision.options import MAX_OPTIONS, PriorityPolicy, argmax_choice

DEFAULT_HASH = "d67d84f9a3677718eea0cbe8299d9dcdb61f5db0be40f42047767eeae0555989"


def _bundle_arrays(seed: int = 0, features: str = "s1/o1", f: int = F, g: int = G) -> dict[str, np.ndarray]:
    from numpy.random import PCG64, Generator

    rng = Generator(PCG64(seed))
    shapes = {"state": [(f, 256), (256, 128)], "option": [(g, 64)], "joint": [(192, 64), (64, 1)],
              "v_win": [(128, 64), (64, 1)], "v_lives": [(128, 64), (64, 1)]}
    out: dict[str, np.ndarray] = {}
    nets = {}
    for net, layers in shapes.items():
        for i, (a, b) in enumerate(layers):
            out[f"hold_value/{net}/l{i}.w"] = (rng.standard_normal((a, b)) / np.sqrt(a)).astype(np.float32)
            out[f"hold_value/{net}/l{i}.b"] = (rng.standard_normal(b) * 0.1).astype(np.float32)
        nets[net] = {"act": "relu", "out_act": "sigmoid" if net == "v_win" else None}
    out["hold_value/__spec__"] = encode_spec({"kind": "margin_v1", "nets": nets, "features": features,
                                              "trained": {}})
    return out


def _npz(arrays: dict[str, np.ndarray]) -> io.BytesIO:
    buf = io.BytesIO()
    np.savez(buf, **arrays)
    buf.seek(0)
    return buf


def _relu(v):
    return np.maximum(v, 0.0)


def test_netpolicy_masked_batched_and_by_hand():
    arrays = _bundle_arrays(1)
    fns, _ = _fns_from_npz(_npz(arrays))
    pol = NetPolicy(fns["hold_value"])
    assert pol.name == "net" and pol.model_hash == fns["hold_value"].model_hash
    from numpy.random import PCG64, Generator

    rng = Generator(PCG64(3))
    x = rng.standard_normal(F).astype(np.float32)
    ox = rng.standard_normal((MAX_OPTIONS, G)).astype(np.float32)
    mask = np.array([True, True, False, True, False, False, True, False, False, False])
    logits, value = pol.score(x, ox, mask)
    assert logits.dtype == np.float32 and logits.shape == (MAX_OPTIONS,) and value.shape == (2,)
    assert np.all(np.isneginf(logits[~mask])) and np.all(np.isfinite(logits[mask]))
    assert mask[argmax_choice(logits, mask)]
    # the composition by hand (float64): relu embeddings, the joint per option, the two heads
    a = {k: v.astype(np.float64) for k, v in arrays.items() if not k.endswith("__spec__")}
    h = _relu(_relu(x @ a["hold_value/state/l0.w"] + a["hold_value/state/l0.b"]) @ a["hold_value/state/l1.w"]
              + a["hold_value/state/l1.b"])
    e = _relu(ox @ a["hold_value/option/l0.w"] + a["hold_value/option/l0.b"])
    j = np.concatenate([np.repeat(h[None], MAX_OPTIONS, 0), e], 1)
    raw = _relu(j @ a["hold_value/joint/l0.w"] + a["hold_value/joint/l0.b"]) @ a["hold_value/joint/l1.w"] \
        + a["hold_value/joint/l1.b"]
    assert np.allclose(logits[mask], raw[mask, 0], atol=1e-4)
    zw = _relu(h @ a["hold_value/v_win/l0.w"] + a["hold_value/v_win/l0.b"]) @ a["hold_value/v_win/l1.w"] \
        + a["hold_value/v_win/l1.b"]
    assert abs(float(value[0]) - 1.0 / (1.0 + np.exp(-zw[0]))) < 1e-5
    # options do not interact: one option's logit does not depend on the others (one batch call, K rows)
    ox2 = ox.copy()
    ox2[3] += 1.0
    l2, _ = pol.score(x, ox2, mask)
    assert np.array_equal(np.delete(l2, 3), np.delete(logits, 3))
    # deterministic
    assert np.array_equal(pol.score(x, ox, mask)[0], logits)


def test_netpolicy_refuses_other_features_and_sizes():
    fns, _ = _fns_from_npz(_npz(_bundle_arrays(2, features="s0/o0")))
    with pytest.raises(ValueError, match="features"):
        NetPolicy(fns["hold_value"])
    fns, _ = _fns_from_npz(_npz(_bundle_arrays(2, f=F - 1)))
    with pytest.raises(ValueError, match="F="):
        NetPolicy(fns["hold_value"])


def _behaviour_with(arrays, base="s3_base"):
    b0 = load_behaviour(base)
    blob = _npz(arrays).getvalue()
    fns, weights = _fns_from_npz(io.BytesIO(blob))
    return _build("t_margin", dict(b0.data), fns, weights, line_hashes())


def test_margin_policy_hook():
    assert isinstance(load_behaviour("default").hooks.margin_policy(), PriorityPolicy)
    s3 = load_behaviour("s3_base")
    assert isinstance(s3.hooks.margin_policy(), PriorityPolicy)
    b = _behaviour_with(_bundle_arrays(5))
    pol = b.hooks.margin_policy()
    assert isinstance(pol, NetPolicy) and b.hooks.margin_policy() is pol
    # a linear hold_value weight is not a margin policy
    lin = _behaviour_with({"hold_value.w": np.ones(3, np.float32), "hold_value.b": np.zeros(1, np.float32)})
    with pytest.raises(ValueError, match="margin_v1"):
        lin.hooks.margin_policy()
    from types import SimpleNamespace

    from bloonsim.decision.actions import MarginArbiter

    assert MarginArbiter().get_policy(SimpleNamespace(behaviour=b)) is pol


def test_s3_base_is_default_plus_margin_act():
    d, s3 = load_behaviour("default"), load_behaviour("s3_base")
    assert d.hash == DEFAULT_HASH
    assert s3.get("arbiter.kind") == "margin" and s3.get("arbiter.margin_mode") == "act"
    assert not s3.fns and s3.weights == b""
    diff = {k for k in set(d.params) | set(s3.params) if d.params.get(k) != s3.params.get(k)}
    assert diff == {"arbiter.kind", "arbiter.margin_mode"}
    assert type(s3.arbiter()).__name__ == "MarginArbiter" and type(d.arbiter()).__name__ == "PriorityArbiter"


# ------------------------------------------------------------------------------------------------------------------
# line_proposal
# ------------------------------------------------------------------------------------------------------------------

def test_line_proposal_default_is_ops_small():
    from bloonsim.decision import planner

    assert load_behaviour("default").hooks.line_proposal() == planner.OPS_SMALL  # element by element
    assert planner.line_ops(None) == planner.OPS_SMALL
    assert planner.line_ops("default") == planner.OPS_SMALL
    assert planner.line_ops("default", planner.OPS_WIDE) == planner.OPS_SMALL
    b = load_behaviour("default")
    empty = b.with_params({"line_proposal.ops": ""})
    assert planner.line_ops(empty, planner.OPS_WIDE) == planner.OPS_WIDE  # empty: the ops argument
    bad = b.with_params({"line_proposal.ops": "reserve,teleport"})
    with pytest.raises(ValueError, match="teleport"):
        planner.line_ops(bad)
    assert planner.line_ops(b.with_params({"line_proposal.ops": "cash,cash"})) == ("cash", "cash")


class _FakeEval:
    def __init__(self, line):
        self.k = int(hashlib.sha256(repr(line.describe()).encode()).hexdigest()[:8], 16)

    def key(self):
        return (self.k,)

    def summary(self):
        return {"k": self.k}


def _fake_search(monkeypatch, **kw):
    from bloonsim.decision import planner

    seen: list[str] = []

    def fake(items, ecfg=None, **_):
        out = []
        for it in items:
            line = it[0]
            seen.append(repr(line.describe()))
            out.append(_FakeEval(line))
        return out

    monkeypatch.setattr(planner, "evaluate_lines", fake)
    from bloonsim.decision.lines import strategy_line

    # [B1 2026-11-05] no default start: the opponent script's line as the offline start, explicitly
    logs = planner.search_lines(["park", "the_rift"], start=strategy_line("meta", rushes=False), generations=2,
                                pop=4, seed=1, workers=0, gd=object(), log=lambda *_: None, **kw)
    return seen, {m: (lg.best.key(), lg.generations, lg.best_line.meta["search"]["ops"]) for m, lg in logs.items()}


def test_line_proposal_same_mutation_sequence(monkeypatch):
    """The mutation sequence (every candidate line in order) and the keys of a 2-generation search are the same
    with ``behaviour=None``, ``behaviour="default"`` and ``ops=OPS_SMALL``; another op list changes them."""
    a = _fake_search(monkeypatch)
    b = _fake_search(monkeypatch, behaviour="default")
    c = _fake_search(monkeypatch, behaviour=load_behaviour("default"))
    assert a == b == c
    assert len(a[0]) == 2 + 2 * 2 * 4
    other = load_behaviour("default").with_params({"line_proposal.ops": "cash,eco_start"})
    d = _fake_search(monkeypatch, behaviour=other)
    assert d[0] != a[0]


@pytest.mark.needs_game_data
def test_line_proposal_planted_search_byte_equal(gd):
    """The real search (``kinds=("eco",)``, ``max_round`` 8, no checkpoints, 2 generations x 1 mutant, seed 1):
    the same lines, keys and history with and without the default behaviour (one mutant per generation: about
    10 s per search; the fake-evaluation test above checks the full sequence of a 2 x 4 search)."""
    from bloonsim.decision import planner

    from bloonsim.decision.lines import strategy_line

    ecfg = planner.EvalConfig(kinds=("eco",), max_round=8, checkpoints=())
    start = strategy_line("meta", rushes=False)  # [B1] explicit offline start (no default since 2026-11-05)

    def run(**kw):
        logs = planner.search_lines(["park"], start=start, ecfg=ecfg, generations=2, pop=1, seed=1, workers=0,
                                    gd=gd, log=lambda *_: None, **kw)
        lg = logs["park"]
        meta = {k: v for k, v in lg.best_line.meta["search"].items() if k != "wall_s"}
        return (lg.best.key(), lg.start.key(), lg.generations, lg.evaluated, repr(replace(lg.best_line, meta={})),
                meta)

    assert run() == run(behaviour="default")


# ------------------------------------------------------------------------------------------------------------------
# the planted economy set
# ------------------------------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def econ_positions(gd):
    from bloonsim.train.econ import build_econ_positions

    return build_econ_positions(gd)


@pytest.mark.needs_game_data
def test_planted_economy_set(econ_positions, gd):
    from bloonsim.train.econ import build_econ_positions, planted_check, planted_linear_policy

    pos = econ_positions
    kills = [p.kill for p in pos]
    assert any(kills) and not all(kills), [p.as_dict() for p in pos]
    for p in pos:
        assert p.keys[0] == "line_eco" and p.keys[1].startswith("save:") and any(k.startswith("eco:") for k in p.keys)
        assert p.x.shape == (F,) and p.ox.shape == (MAX_OPTIONS, G) and int(p.mask.sum()) == len(p.keys)
        if p.kill:
            assert p.curve.payouts is not None and p.curve.payouts <= 2 and p.curve.plan
    good = planted_check(planted_linear_policy(1.0), pos)
    bad = planted_check(planted_linear_policy(-1.0), pos)
    assert good["accuracy"] == 1.0, good["rows"]
    assert bad["accuracy"] == 0.0
    prio = planted_check(PriorityPolicy(), pos)
    print("planted economy set:", [(p.name, p.kill, p.curve.payouts, p.curve.forks) for p in pos],
          "priority accuracy", prio["accuracy"])
    again = build_econ_positions(gd)
    assert [p.as_dict() for p in again] == [p.as_dict() for p in pos]  # deterministic


def test_kendall_tau_and_bootstrap():
    from bloonsim.train.econ import bootstrap, kendall_tau_b, priority_scores

    assert kendall_tau_b([1, 2, 3], [10, 20, 30]) == 1.0
    assert kendall_tau_b([1, 2, 3], [30, 20, 10]) == -1.0
    assert kendall_tau_b([1, 1, 1], [1, 2, 3]) is None
    # tau-b with ties: (C - D) / sqrt((C + D + Ta)(C + D + Tb)); a = [1, 0, 0], b = [3, 1, 2]: C = 2, D = 0, Ta = 1
    assert abs(kendall_tau_b([1, 0, 0], [3, 1, 2]) - 2 / np.sqrt(3 * 2)) < 1e-12
    assert priority_scores(["line_eco", "bank:1", "eco:X"]) == [1.0, 0.0, 0.0]
    lo, hi = bootstrap([0.1, 0.2, 0.3, 0.4], seed=1)
    assert 0.1 <= lo <= hi <= 0.4 and bootstrap([0.1, 0.2, 0.3, 0.4], seed=1) == (lo, hi)
