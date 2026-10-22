"""Numpy MLP inference and the torch export (branch ``train-infer``; ``docs/training/G4_PLAN_2026-10-21.md`` §3.2,
§4.2, §4.5; ``docs/training/INFERENCE.md``):

* ``decision/nets.py``: hand-checked MLP semantics (relu / tanh between layers, sigmoid / tanh out, the overflow-free
  sigmoid); random MLPs (1-4 layers) and a two-net bundle equal torch within 1e-5;
* the npz format: ``<hook>/<net>/l<i>.w|b`` + ``<hook>/__spec__`` -> ``MLPScoreFn`` / ``NetBundle`` through
  ``behaviour._fns_from_npz``; the hashed bytes (sorted names, float32, the spec as uint8); every refusal;
* export -> npz -> ``write_behaviour`` -> ``load_behaviour``: the same outputs as torch, the same hash, model hashes
  and outputs in a second process (which never imports torch);
* the ``default`` / ``test_alt`` hashes are those of main; ``write_behaviour``'s round trip, inheritance and refusals;
* static: nothing under ``bloonsim/decision/`` imports torch (or ``bloonsim.train``), ``bloonsim/train/*`` imports it
  only inside functions, no other ``bloonsim`` module imports it;
* the inference time of a margin-sized bundle (§4.5, K = 10) is printed, not asserted.

Torch tests skip without torch (``pytest.importorskip``).
"""

from __future__ import annotations

import ast
import hashlib
import io
import json
import pathlib
import subprocess
import sys
import time

import numpy as np
import pytest
from numpy.random import PCG64, Generator

from bloonsim.decision import nets
from bloonsim.decision.behaviour import (BEHAVIOURS_DIR, HOOKS, LinearScoreFn, _fns_from_npz, available,
                                         load_behaviour, plan_features)
from bloonsim.train.behaviours import write_behaviour
from bloonsim.train.torchio import normalise_arrays, npz_bytes, save_npz

REPO = pathlib.Path(__file__).resolve().parents[2]
PKG = REPO / "bloonsim"
#: main bf37590: decision/behaviours/default.json (champion 0) and test_alt.json + test_alt.npz
DEFAULT_HASH = "d67d84f9a3677718eea0cbe8299d9dcdb61f5db0be40f42047767eeae0555989"
TEST_ALT_HASH = "abc42a3751c2701529b1e817f4efcc0892ed1c5cdf3fccc96e5d9d0f5edb20d0"
TEST_ALT_PRIOR_HASH = "58a2836ddb2271ba"
TOL = 1e-5


def _rng(seed: int) -> Generator:
    return Generator(PCG64(seed))


def _np_net(rng: Generator, hook: str, net: str, dims, scale: float = 0.3) -> dict[str, np.ndarray]:
    out = {}
    for i in range(len(dims) - 1):
        out[f"{hook}/{net}/l{i}.w"] = (rng.standard_normal((dims[i], dims[i + 1])) * scale).astype(np.float32)
        out[f"{hook}/{net}/l{i}.b"] = (rng.standard_normal(dims[i + 1]) * scale).astype(np.float32)
    return out


def _spec(hook: str, kind: str, net_acts: dict, features: str = "", trained=None) -> dict[str, np.ndarray]:
    return {f"{hook}/__spec__": nets.encode_spec({"kind": kind, "nets": net_acts, "features": features,
                                                 "trained": trained or {}})}


def _score_arrays(seed: int = 1, dims=(8, 16, 1), out_act="sigmoid") -> dict[str, np.ndarray]:
    a = _np_net(_rng(seed), "plan_prior", "main", dims)
    a.update(_spec("plan_prior", "score", {"main": {"act": "relu", "out_act": out_act}}, "plan_v1"))
    return a


def _margin_arrays(seed: int, F: int, G: int, hs=(256, 128), ho=64, hj=64) -> dict[str, np.ndarray]:
    rng = _rng(seed)
    a = {}
    a.update(_np_net(rng, "hold_value", "state", (F, *hs), 0.05))
    a.update(_np_net(rng, "hold_value", "option", (G, ho), 0.1))
    a.update(_np_net(rng, "hold_value", "joint", (hs[-1] + ho, hj, 1), 0.1))
    a.update(_np_net(rng, "hold_value", "v_win", (hs[-1], 64, 1), 0.1))
    a.update(_np_net(rng, "hold_value", "v_lives", (hs[-1], 64, 1), 0.1))
    acts = {n: {"act": "relu", "out_act": None} for n in nets.MARGIN_V1_NETS}
    acts["v_win"]["out_act"] = "sigmoid"
    a.update(_spec("hold_value", "margin_v1", acts, "s1/o1"))
    return a


def _load(arrays) -> dict:
    return _fns_from_npz(io.BytesIO(npz_bytes(arrays)))[0]


# ------------------------------------------------------------------------------------------------------------------
# numpy semantics (no torch)
# ------------------------------------------------------------------------------------------------------------------

def test_mlp_semantics_hand_checked():
    l0 = nets.Dense(np.array([[1.0, -1.0], [2.0, 0.0]]), np.array([0.5, -0.5]))
    l1 = nets.Dense(np.array([[1.0], [1.0]]), np.array([0.0]))
    assert l0.w.dtype == np.float32 and not l0.w.flags.writeable and l0.in_dim == 2 and l0.out_dim == 2
    x = np.array([[1.0, 1.0], [-1.0, 0.0]], dtype=np.float32)
    # layer 0: [3.5, -1.5] / [-0.5, 0.5]; relu: [3.5, 0] / [0, 0.5]; layer 1: 3.5 / 0.5
    relu = nets.MLP((l0, l1))
    assert relu(x).dtype == np.float32 and relu(x)[:, 0].tolist() == [3.5, 0.5]
    tanh = nets.MLP((l0, l1), act="tanh", out_act="sigmoid")
    h = np.tanh(np.array([[3.5, -1.5], [-0.5, 0.5]], dtype=np.float32)).sum(axis=1)
    assert np.allclose(tanh(x)[:, 0], 1.0 / (1.0 + np.exp(-h)), atol=1e-7)
    assert relu(x[0]).shape == (1, 1)  # a 1-D row is one sample
    with pytest.raises(ValueError, match="expects"):
        relu(np.zeros((3, 5), dtype=np.float32))
    # the sigmoid never overflows
    big = nets.MLP((nets.Dense(np.array([[1.0]]), np.array([0.0])),), out_act="sigmoid")
    with np.errstate(over="raise", invalid="raise", divide="raise"):
        y = big(np.array([[-1e4], [-100.0], [0.0], [100.0], [1e4]], dtype=np.float32))[:, 0]
    assert y.tolist() == [0.0, pytest.approx(3.72e-44, abs=1e-43), 0.5, 1.0, 1.0] and np.isfinite(y).all()
    sf = nets.MLPScoreFn(relu, model_hash="x")
    assert sf.score(x).shape == (2,) and sf.score(x).tolist() == [3.5, 0.5]
    with pytest.raises(ValueError, match="one output"):
        nets.MLPScoreFn(nets.MLP((l0,)), model_hash="x")
    with pytest.raises(ValueError, match="layer 1 expects"):
        nets.MLP((l0, nets.Dense(np.zeros((3, 1)), np.zeros(1))))
    with pytest.raises(ValueError, match="hidden activation"):
        nets.MLP((l0, l1), act="gelu")
    with pytest.raises(ValueError, match="output activation"):
        nets.MLP((l0, l1), out_act="relu")
    with pytest.raises(ValueError, match="finite"):
        nets.Dense(np.array([[np.nan]]), np.array([0.0]))


# ------------------------------------------------------------------------------------------------------------------
# numpy == torch
# ------------------------------------------------------------------------------------------------------------------

def _seq(torch, dims, act, out_act):
    acts = {"relu": torch.nn.ReLU, "tanh": torch.nn.Tanh, "sigmoid": torch.nn.Sigmoid}
    mods = []
    for i in range(len(dims) - 1):
        mods.append(torch.nn.Linear(dims[i], dims[i + 1]))
        if i < len(dims) - 2:
            mods.append(acts[act]())
    if out_act is not None:
        mods.append(acts[out_act]())
    return torch.nn.Sequential(*mods)


ARCHS = [((8, 1), "relu", "sigmoid"), ((8, 16, 1), "relu", None), ((8, 32, 16, 1), "tanh", "sigmoid"),
         ((12, 64, 32, 16, 4), "relu", "tanh"), ((5, 7, 3), "tanh", None), ((190, 256, 128), "relu", None),
         ((24, 64, 64, 1), "relu", "sigmoid")]


@pytest.mark.parametrize("k", range(len(ARCHS)))
def test_random_mlp_numpy_equals_torch(k):
    torch = pytest.importorskip("torch")
    from bloonsim.train.torchio import export_mlp, max_abs_diff, net_spec, set_determinism

    dims, act, out_act = ARCHS[k]
    set_determinism(100 + k, threads=1)
    seq = _seq(torch, dims, act, out_act)
    arrays = export_mlp(seq, "plan_prior", "main")
    assert sorted(arrays) == sorted(f"plan_prior/main/l{i}.{s}" for i in range(len(dims) - 1) for s in "wb")
    assert all(a.dtype == np.float32 for a in arrays.values())
    assert net_spec(seq) == {"act": act if len(dims) > 2 else "relu", "out_act": out_act}
    arrays.update(_spec("plan_prior", "bundle_test", {"main": net_spec(seq)}))
    bundle = _load(arrays)["plan_prior"]
    assert isinstance(bundle, nets.NetBundle) and bundle.kind == "bundle_test"
    x = (_rng(k).standard_normal((64, dims[0])) * 2.0).astype(np.float32)
    d = max_abs_diff(seq, bundle["main"], x)
    assert d < TOL, (dims, act, out_act, d)


def test_two_net_bundle_numpy_equals_torch(tmp_path):
    torch = pytest.importorskip("torch")
    from bloonsim.train.torchio import export_bundle, max_abs_diff, set_determinism

    set_determinism(7, threads=1)
    a, b = _seq(torch, (10, 32, 4), "tanh", None), _seq(torch, (4, 16, 16, 1), "relu", "sigmoid")
    arrays = export_bundle({"enc": a, "head": b}, "hold_value", kind="pair_v1", features="t1",
                           trained={"seed": 7, "steps": 0})
    p1, p2 = save_npz(tmp_path / "x.npz", arrays), save_npz(tmp_path / "y.npz", arrays)
    assert p1.read_bytes() == p2.read_bytes()  # deterministic bytes (no zip timestamps)
    fns, digest = _fns_from_npz(p1)
    nb = fns["hold_value"]
    assert isinstance(nb, nets.NetBundle) and nb.kind == "pair_v1" and nb.features == "t1"
    assert nb.spec["trained"] == {"seed": 7, "steps": 0} and sorted(nb.nets) == ["enc", "head"]
    assert nb["enc"].act == "tanh" and nb["head"].out_act == "sigmoid"
    x = _rng(3).standard_normal((32, 10)).astype(np.float32)
    assert max_abs_diff(a, nb["enc"], x) < TOL
    assert max_abs_diff(b, nb["head"], nb["enc"](x)) < TOL
    composed = torch.nn.Sequential(a, b)
    assert max_abs_diff(composed, lambda z: nb["head"](nb["enc"](z)), x) < TOL
    assert digest == nets.weights_digest(arrays) and len(nb.model_hash) == 16
    with pytest.raises(ValueError, match="exactly one net"):
        export_bundle({"enc": a, "head": b}, "plan_prior", kind="score")
    with pytest.raises(ValueError, match="unsupported module"):
        export_bundle({"x": torch.nn.Sequential(torch.nn.Linear(3, 2), torch.nn.GELU())}, "plan_prior")


# ------------------------------------------------------------------------------------------------------------------
# export -> npz -> write_behaviour -> load_behaviour, and a second process
# ------------------------------------------------------------------------------------------------------------------

_CHILD = r"""
import json, sys
sys.path[:0] = json.loads(sys.argv[1])
import numpy as np
from types import SimpleNamespace as N
from bloonsim.decision.behaviour import load_behaviour
b = load_behaviour(sys.argv[2])
x8 = np.load(sys.argv[3]); xs = np.load(sys.argv[4]); ox = np.load(sys.argv[5])
hv = b.fns["hold_value"]
h = hv["state"](xs)
o = hv["option"](ox)
j = hv["joint"](np.concatenate([np.repeat(h, o.shape[0], axis=0), o], axis=1))
print(json.dumps({"hash": b.hash, "fns": {k: v.model_hash for k, v in sorted(b.fns.items())},
                  "score": b.fns["plan_prior"].score(x8).tolist(), "joint": j[:, 0].tolist(),
                  "v_win": hv["v_win"](h).tolist(), "prior": b.plan_prior.score(
                      [(N(rbe=100, cost=50.0, speed=1.2, camo=False, regrow=True), 3)], "first"),
                  "torch": "torch" in sys.modules}))
"""


def test_export_to_behaviour_same_outputs_and_hash_in_a_second_process(tmp_path):
    torch = pytest.importorskip("torch")
    from bloonsim.decision.champions import stamp
    from bloonsim.train.torchio import export_bundle, max_abs_diff, set_determinism

    set_determinism(11, threads=1)
    prior = _seq(torch, (8, 16, 1), "relu", "sigmoid")
    F, G = 20, 6
    margin = {"state": _seq(torch, (F, 32, 16), "relu", None), "option": _seq(torch, (G, 8), "relu", None),
              "joint": _seq(torch, (24, 8, 1), "relu", None), "v_win": _seq(torch, (16, 8, 1), "relu", "sigmoid"),
              "v_lives": _seq(torch, (16, 8, 1), "relu", None)}
    arrays = export_bundle({"main": prior}, "plan_prior", kind="score", features="plan_v1", trained={"seed": 11})
    arrays.update(export_bundle(margin, "hold_value", kind="margin_v1", features="s1/o1"))
    path = write_behaviour("t_infer", overrides={"plan_prior.speed_w": 0.5}, arrays=arrays,
                           doc="tests/train/test_nets.py", out_dir=tmp_path)
    assert path == tmp_path / "t_infer.json" and path.with_suffix(".npz").exists()
    b = load_behaviour(path)
    sf, hv = b.fns["plan_prior"], b.fns["hold_value"]
    assert isinstance(sf, nets.MLPScoreFn) and isinstance(hv, nets.NetBundle) and hv.kind == "margin_v1"
    assert b.plan_prior.fn is sf and b.plan_prior.fn_hash == sf.model_hash and b.params["plan_prior.speed_w"] == 0.5
    # the outputs are torch's
    rng = _rng(5)
    x8, xs, ox = (rng.standard_normal(s).astype(np.float32) for s in ((16, 8), (1, F), (10, G)))
    assert max_abs_diff(prior, lambda z: sf.score(z)[:, None], x8) < TOL
    for name, seq in margin.items():
        xin = rng.standard_normal((9, hv[name].in_dim)).astype(np.float32)
        assert max_abs_diff(seq, hv[name], xin) < TOL, name
    pairs = [(type("V", (), dict(rbe=100, cost=50.0, speed=1.2, camo=False, regrow=True))(), 3)]
    assert b.plan_prior.score(pairs, "first") == float(sf.score(plan_features(pairs, "first"))[0])
    # the hashed bytes: every array sorted by name, float32, the spec arrays as their uint8 bytes
    with np.load(path.with_suffix(".npz")) as z:
        stored = {k: z[k] for k in z.files}
    h = hashlib.sha256()
    for k in sorted(stored):
        h.update(k.encode())
        h.update(stored[k].tobytes() if k.endswith("/__spec__") else stored[k].astype(np.float32).tobytes())
    assert b.weights == h.digest() and stored["plan_prior/__spec__"].dtype == np.uint8
    # the registry stamps a model hash per hook
    st = stamp(path)
    assert st["behaviour"]["hash"] == b.hash and st["weights"] == {"hold_value": hv.model_hash,
                                                                   "plan_prior": sf.model_hash}
    # a second process: the same hash, model hashes and bit-equal outputs, and no torch import
    for nm, arr in (("x8", x8), ("xs", xs), ("ox", ox)):
        np.save(tmp_path / f"{nm}.npy", arr)
    r = subprocess.run([sys.executable, "-I", "-c", _CHILD, json.dumps(sys.path), str(path),
                        str(tmp_path / "x8.npy"), str(tmp_path / "xs.npy"), str(tmp_path / "ox.npy")],
                       capture_output=True, text=True, cwd=str(REPO), timeout=120)
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout.strip().splitlines()[-1])
    h_ = hv["state"](xs)
    o_ = hv["option"](ox)
    j_ = hv["joint"](np.concatenate([np.repeat(h_, 10, axis=0), o_], axis=1))
    here = {"hash": b.hash, "fns": {"hold_value": hv.model_hash, "plan_prior": sf.model_hash},
            "score": sf.score(x8).tolist(), "joint": j_[:, 0].tolist(), "v_win": hv["v_win"](h_).tolist(),
            "prior": b.plan_prior.score([(type("V", (), dict(rbe=100, cost=50.0, speed=1.2, camo=False,
                                                              regrow=True))(), 3)], "first"),
            "torch": False}
    assert got == here


def test_default_and_test_alt_unchanged():
    d, a = load_behaviour("default"), load_behaviour("test_alt")
    assert d.hash == DEFAULT_HASH and not d.fns and d.weights == b""
    assert a.hash == TEST_ALT_HASH
    fn = a.fns["plan_prior"]
    assert isinstance(fn, LinearScoreFn) and fn.model_hash == TEST_ALT_PRIOR_HASH and set(a.fns) == {"plan_prior"}
    with np.load(BEHAVIOURS_DIR / "test_alt.npz") as z:
        legacy = {k: z[k] for k in z.files}
    assert a.weights == nets.weights_digest(legacy)  # the legacy rule is the general rule on '.w' / '.b' keys


# ------------------------------------------------------------------------------------------------------------------
# the npz parser: hashing and refusals (no torch)
# ------------------------------------------------------------------------------------------------------------------

def test_model_hash_and_digest_rule():
    arrays = _score_arrays(2)
    fns, digest = _fns_from_npz(io.BytesIO(npz_bytes(arrays)))
    sf = fns["plan_prior"]
    assert isinstance(sf, nets.MLPScoreFn) and sf.net.out_act == "sigmoid" and sf.net.act == "relu"
    keys = sorted(arrays)
    h = hashlib.sha256()
    for k in keys:
        h.update(k.encode())
        h.update(arrays[k].tobytes())  # float32 weights, uint8 spec: no float32 cast of the spec
    assert digest == h.digest() and sf.model_hash == h.hexdigest()[:16]
    # float64 input is stored and hashed as float32
    a64 = {k: (v.astype(np.float64) if not k.endswith("__spec__") else v) for k, v in arrays.items()}
    assert _fns_from_npz(io.BytesIO(npz_bytes(a64)))[1] == digest
    assert npz_bytes(a64) == npz_bytes(arrays) == npz_bytes(dict(reversed(list(arrays.items()))))
    # provenance in the spec is part of the hash; a legacy hook next to a net hook keeps its own fn
    b = dict(arrays)
    b.update(_spec("plan_prior", "score", {"main": {"act": "relu", "out_act": "sigmoid"}}, "plan_v1", {"run": 2}))
    fb, db = _fns_from_npz(io.BytesIO(npz_bytes(b)))
    assert db != digest and fb["plan_prior"].model_hash != sf.model_hash
    b.update({"threat_prior.w": np.ones(5, dtype=np.float32), "threat_prior.b": np.float32(0.5)})
    fb = _load(b)
    assert isinstance(fb["threat_prior"], LinearScoreFn) and isinstance(fb["plan_prior"], nets.MLPScoreFn)
    x = _rng(1).standard_normal((4, 8)).astype(np.float32)
    assert fb["plan_prior"].score(x).tolist() == sf.score(x).tolist() == sf.score(x).tolist()


def _bad(case: str) -> dict[str, np.ndarray]:
    a = _score_arrays(3)
    acts = {"main": {"act": "relu", "out_act": "sigmoid"}}
    if case == "unknown hook":
        return {k.replace("plan_prior", "nope"): v for k, v in a.items()}
    if case == "no spec":
        del a["plan_prior/__spec__"]
    elif case == "shape":
        a["plan_prior/main/l1.w"] = np.zeros((5, 1), dtype=np.float32)
    elif case == "extra net":
        a["plan_prior/other/l0.w"] = np.zeros((8, 1), dtype=np.float32)
    elif case == "gap":
        a["plan_prior/main/l3.w"] = np.zeros((1, 1), dtype=np.float32)
        a["plan_prior/main/l3.b"] = np.zeros(1, dtype=np.float32)
    elif case == "no bias":
        del a["plan_prior/main/l1.b"]
    elif case == "bias shape":
        a["plan_prior/main/l0.b"] = np.zeros(3, dtype=np.float32)
    elif case == "act":
        a.update(_spec("plan_prior", "score", {"main": {"act": "gelu", "out_act": None}}))
    elif case == "two nets":
        a.update(_np_net(_rng(4), "plan_prior", "aux", (8, 1)))
        a.update(_spec("plan_prior", "score", {**acts, "aux": {"act": "relu", "out_act": None}}))
    elif case == "two outputs":
        a = _np_net(_rng(5), "plan_prior", "main", (8, 4, 2))
        a.update(_spec("plan_prior", "score", acts))
    elif case == "both forms":
        a["plan_prior.w"] = np.ones(8, dtype=np.float32)
    elif case == "no layers":
        a.update(_spec("plan_prior", "score", {**acts}))
        a = {k: v for k, v in a.items() if "/main/" not in k}
        a.update(_np_net(_rng(6), "plan_prior", "aux", (8, 1)))
    elif case == "no kind":
        a["plan_prior/__spec__"] = nets.encode_spec({"nets": acts})
    elif case == "margin":
        a = _margin_arrays(1, 12, 4, hs=(16, 8), ho=4, hj=8)
        a = {k: v for k, v in a.items() if "/v_lives/" not in k}
        a.update(_spec("hold_value", "margin_v1", {n: {"act": "relu", "out_act": None}
                                                   for n in nets.MARGIN_V1_NETS if n != "v_lives"}))
    elif case == "margin dims":
        a = _margin_arrays(1, 12, 4, hs=(16, 8), ho=4, hj=8)
        a["hold_value/joint/l0.w"] = np.zeros((10, 8), dtype=np.float32)
    return a


BAD = {"unknown hook": "unknown hook", "no spec": "without", "shape": "expects", "extra net": "not accounted",
       "gap": "not accounted", "no bias": "without", "bias shape": "bias shape", "act": "hidden activation",
       "two nets": "exactly one net", "two outputs": "one output", "both forms": "both linear",
       "no layers": "no layers", "no kind": "kind", "margin": "margin_v1", "margin dims": "joint expects"}


@pytest.mark.parametrize("case", sorted(BAD))
def test_npz_parser_refusals(case):
    with pytest.raises(ValueError, match=BAD[case]):
        _load(_bad(case))


def test_spec_array_must_be_uint8():
    a = _score_arrays(3)
    a["plan_prior/__spec__"] = a["plan_prior/__spec__"].astype(np.float32)
    buf = io.BytesIO()
    np.savez(buf, **a)
    with pytest.raises(ValueError, match="uint8"):
        _fns_from_npz(io.BytesIO(buf.getvalue()))
    with pytest.raises(ValueError, match="uint8"):
        normalise_arrays(a)


# ------------------------------------------------------------------------------------------------------------------
# write_behaviour (no torch)
# ------------------------------------------------------------------------------------------------------------------

def test_write_behaviour_round_trip_inheritance_and_refusals(tmp_path):
    before = sorted(available())
    default_bytes = (BEHAVIOURS_DIR / "default.json").read_bytes()
    d = load_behaviour("default")
    over = {"spend.kill_save_payouts": 3, "counter.table": "v1", "counter.seed_fixes": True,
            "arbiter.margin_mode": "shadow", "leak_tolerance.lives": "0:30,10:15,13:5,22:0"}
    p = write_behaviour("t_rt", overrides=over, doc="round trip", out_dir=tmp_path)
    data = json.loads(p.read_text())
    want = json.loads(json.dumps(d.data))
    for k in ("doc", "note", "notes"):
        want.pop(k, None)
    want.update(name="t_rt", version=1)
    want["spend"]["kill_save_payouts"] = 3
    want["counter"] = {"table": "v1", "seed_fixes": True}
    want["arbiter"]["margin_mode"] = "shadow"
    want["leak_tolerance"]["lives"] = "0:30,10:15,13:5,22:0"
    assert data["doc"] == "round trip" and "write_behaviour" in data["note"]
    assert {k: v for k, v in data.items() if k not in ("doc", "note")} == want
    b = load_behaviour(p)
    assert b.name == "t_rt" and b.hash != DEFAULT_HASH and not b.fns and not p.with_suffix(".npz").exists()
    assert b.params["counter.table"] == "v1" and b.params["spend.kill_save_payouts"] == 3
    assert write_behaviour("t_v", overrides={}, doc="v", version=3, out_dir=tmp_path).exists()
    assert load_behaviour(tmp_path / "t_v.json").version == 3

    # weights: deterministic bytes, a rewrite with overwrite gives the same file and hash
    pw = write_behaviour("t_w", overrides={}, arrays=_score_arrays(1), doc="w", out_dir=tmp_path)
    npz1 = pw.with_suffix(".npz").read_bytes()
    h1 = load_behaviour(pw).hash
    write_behaviour("t_w", overrides={}, arrays=_score_arrays(1), doc="w", out_dir=tmp_path, overwrite=True)
    assert pw.with_suffix(".npz").read_bytes() == npz1 and load_behaviour(pw).hash == h1
    assert isinstance(load_behaviour(pw).fns["plan_prior"], nets.MLPScoreFn)
    # inheritance: arrays=None keeps the base's; given arrays replace per hook; inherit_weights=False drops them
    c0 = load_behaviour(write_behaviour("t_c0", base=str(pw), overrides={}, doc="c", out_dir=tmp_path))
    assert c0.fns["plan_prior"].model_hash == load_behaviour(pw).fns["plan_prior"].model_hash
    margin = _margin_arrays(2, 12, 4, hs=(16, 8), ho=4, hj=8)
    c1 = load_behaviour(write_behaviour("t_c1", base=str(pw), overrides={}, arrays=margin, doc="c",
                                        out_dir=tmp_path))
    assert set(c1.fns) == {"plan_prior", "hold_value"} and c1.fns["plan_prior"].model_hash == \
        c0.fns["plan_prior"].model_hash
    c2 = load_behaviour(write_behaviour("t_c2", base=str(pw), overrides={}, doc="c",
                                        arrays=_score_arrays(9, dims=(8, 4, 4, 1), out_act=None), out_dir=tmp_path))
    assert len(c2.fns["plan_prior"].net.layers) == 3 and c2.fns["plan_prior"].model_hash != \
        c0.fns["plan_prior"].model_hash
    with np.load(tmp_path / "t_c2.npz") as z:
        assert sorted(z.files) == sorted(_score_arrays(9, dims=(8, 4, 4, 1), out_act=None))
    c3 = load_behaviour(write_behaviour("t_c3", base=str(pw), overrides={}, doc="c", inherit_weights=False,
                                        out_dir=tmp_path))
    assert not c3.fns and not (tmp_path / "t_c3.npz").exists()
    # a legacy linear base is inherited unchanged
    la = load_behaviour(write_behaviour("t_la", base="test_alt", overrides={}, doc="c", out_dir=tmp_path))
    assert isinstance(la.fns["plan_prior"], LinearScoreFn) and la.fns["plan_prior"].model_hash == TEST_ALT_PRIOR_HASH
    # overwrite without weights removes a stale weights file
    write_behaviour("t_w", overrides={}, doc="w", out_dir=tmp_path, overwrite=True, inherit_weights=False)
    assert not pw.with_suffix(".npz").exists() and not load_behaviour(pw).fns

    # refusals
    with pytest.raises(ValueError, match="never writes"):
        write_behaviour("default", overrides={}, doc="x", out_dir=tmp_path)
    with pytest.raises(ValueError, match="never writes"):
        write_behaviour("default", overrides={}, doc="x")
    for bad in ("a/b", "x.json", "", "-x", "a b"):
        with pytest.raises(ValueError, match="bad behaviour name"):
            write_behaviour(bad, overrides={}, doc="x", out_dir=tmp_path)
    with pytest.raises(FileExistsError):
        write_behaviour("t_rt", overrides={}, doc="x", out_dir=tmp_path)
    with pytest.raises(ValueError, match="doc"):
        write_behaviour("t_nodoc", overrides={}, doc=" ", out_dir=tmp_path)
    refused = {"t_tol": ({"leak_tolerance.lives": "0:35,10:15,13:5,22:3"}, None, "round 22"),
               "t_blk": ({"spend": 3}, None, "block"),
               "t_scl": ({"spend.kill_save_payouts.x": 1}, None, "scalar"),
               "t_nam": ({"name": "x"}, None, "name"),
               "t_nan": ({"spend.fix_plan_discount": float("nan")}, None, "finite"),
               "t_obj": ({"spend.x": object()}, None, "JSON"),
               "t_hook": ({}, {k.replace("plan_prior", "nope"): v for k, v in _score_arrays(1).items()},
                          "unknown hook"),
               "t_shape": ({}, _bad("shape"), "expects")}
    for nm, (ov, arr, msg) in refused.items():
        with pytest.raises(ValueError, match=msg):
            write_behaviour(nm, overrides=ov, arrays=arr, doc="x", out_dir=tmp_path)
        assert not (tmp_path / f"{nm}.json").exists() and not (tmp_path / f"{nm}.npz").exists(), nm
    # nothing reached decision/behaviours; champion 0 untouched
    assert sorted(available()) == before
    assert (BEHAVIOURS_DIR / "default.json").read_bytes() == default_bytes
    assert load_behaviour("default").hash == DEFAULT_HASH


# ------------------------------------------------------------------------------------------------------------------
# static rules: torch stays out of the decision layer
# ------------------------------------------------------------------------------------------------------------------

def _imports(tree: ast.AST):
    """(module top name, full module, inside a function) of every import of ``tree``."""
    out = []

    def visit(node, in_fn):
        for child in ast.iter_child_nodes(node):
            fn = in_fn or isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))
            if isinstance(child, ast.Import):
                out.extend((a.name.split(".")[0], a.name, in_fn) for a in child.names)
            elif isinstance(child, ast.ImportFrom) and child.module and child.level == 0:
                out.append((child.module.split(".")[0], child.module, in_fn))
            visit(child, fn)

    visit(tree, False)
    return out


def test_torch_only_inside_train_functions():
    bad = []
    seen_train = []
    for p in sorted(PKG.rglob("*.py")):
        if "__pycache__" in p.parts:
            continue
        rel = p.relative_to(PKG).as_posix()
        for top, full, in_fn in _imports(ast.parse(p.read_text())):
            if rel.startswith("decision/") and (top == "torch" or full.startswith("bloonsim.train")):
                bad.append(f"{rel}: import {full}")
            elif top == "torch" and not rel.startswith("train/"):
                bad.append(f"{rel}: import {full} (torch only in bloonsim/train/ and tools/)")
            elif top == "torch" and not in_fn:
                bad.append(f"{rel}: module-level import {full}")
            elif top == "torch":
                seen_train.append(rel)
    assert bad == []
    assert "train/torchio.py" in seen_train  # the scan sees the function-level imports
    # at run time: the decision layer and the train package's numpy side import no torch
    code = ("import json, sys\nsys.path[:0] = json.loads(sys.argv[1])\n"
            "import bloonsim.decision.nets, bloonsim.decision.behaviour, bloonsim.decision.player\n"
            "import bloonsim.train, bloonsim.train.torchio, bloonsim.train.behaviours\n"
            "from bloonsim.decision.behaviour import load_behaviour\n"
            "load_behaviour('test_alt')\n"
            "print(json.dumps('torch' in sys.modules))\n")
    r = subprocess.run([sys.executable, "-I", "-c", code, json.dumps(sys.path)], capture_output=True, text=True,
                       cwd=str(REPO), timeout=120)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout.strip().splitlines()[-1]) is False


# ------------------------------------------------------------------------------------------------------------------
# a margin-sized bundle (§4.5): structure and inference time (printed, not asserted)
# ------------------------------------------------------------------------------------------------------------------

def test_margin_bundle_inference_time():
    F, G, K = 184, 24, 10
    nb = _load(_margin_arrays(1, F, G))["hold_value"]
    assert isinstance(nb, nets.NetBundle) and nb.kind == "margin_v1" and nb.features == "s1/o1"
    assert nb["state"].in_dim == F and nb["option"].in_dim == G and nb["joint"].in_dim == 192
    rng = _rng(2)
    x = rng.standard_normal(F).astype(np.float32)
    ox = rng.standard_normal((K, G)).astype(np.float32)
    mask = np.ones(K, dtype=bool)
    mask[7:] = False

    def policy():
        h = nb["state"](x)
        o = nb["option"](ox)
        logits = nb["joint"](np.concatenate([np.repeat(h, K, axis=0), o], axis=1))[:, 0]
        logits = np.where(mask, logits, np.float32(-np.inf)).astype(np.float32)
        return logits, np.array([nb["v_win"](h)[0, 0], nb["v_lives"](h)[0, 0]], dtype=np.float32)

    lg, v = policy()
    assert lg.dtype == np.float32 and lg.shape == (K,) and np.isfinite(lg[:7]).all() and np.isinf(lg[7:]).all()
    assert v.shape == (2,) and 0.0 < v[0] < 1.0
    a, b = policy()
    assert a.tolist() == lg.tolist() and b.tolist() == v.tolist()
    ts = []
    for _ in range(300):
        t0 = time.perf_counter()
        policy()
        ts.append(time.perf_counter() - t0)
    ts.sort()
    print(f"\n[margin_v1 F={F} G={G} K={K}, {nb.n_params} params] inference p50 {ts[150] * 1e3:.3f} ms, "
          f"p95 {ts[284] * 1e3:.3f} ms")
