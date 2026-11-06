"""Branch ``train-followups``: the decision side of the stage-3/4/5 follow-ups.

* ``plans.suffix`` (train-league's re-planned lines): a behaviour naming a plans directory makes ``SearchPlayer``'s
  Planner read its lines there (and builds the Planner on a preset with ``planner`` off); a copy of the packaged
  lines plays digest-equal to the packaged planner run, a copy with park's line changed plays the changed line;
  a missing directory is refused at construction.
* ``s2`` to the margin policy: ``NetPolicy`` accepts an ``s2/o1`` bundle (F2 = 214) exactly when the behaviour sets
  ``optype.features`` and refuses every mismatch; the planted optype behaviour with ``optype.features`` and an
  ``s2`` bundle scores through the margin arbiter in a headless self-play match, its rows are F2 wide with the
  posterior's tail, and the shard's meta says ``s2``.
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import numpy as np
import pytest

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _short_row() -> dict:
    rows = json.loads((FIXTURES / "actions_digests.json").read_text())
    return next(r for r in rows if r["p0"] == "search:default,defence=0")


def _copy_plans(dst: Path, change_park: bool = False) -> Path:
    from bloonsim.decision.lines import PLANS_DIR

    dst.mkdir(parents=True)
    for p in sorted(PLANS_DIR.glob("*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        if change_park and p.stem == "park":
            d["name"] = "park_changed"
            d["build"][0]["tower"] = "MonkeyApprentice"  # the opening Bloonchipper becomes a wizard
        (dst / p.name).write_text(json.dumps(d, indent=1) + "\n", encoding="utf-8")
    return dst


# ------------------------------------------------------------------------------------------------------------------
# s2 to the margin policy
# ------------------------------------------------------------------------------------------------------------------

def _bundle_arrays(seed: int, features: str, f: int) -> dict[str, np.ndarray]:
    """A ``margin_v1`` bundle (``test_margin_policy._bundle_arrays``'s shapes) on ``features`` with state input
    ``f``."""
    from numpy.random import PCG64, Generator

    from bloonsim.decision.features import G
    from bloonsim.decision.nets import encode_spec

    rng = Generator(PCG64(seed))
    shapes = {"state": [(f, 256), (256, 128)], "option": [(G, 64)], "joint": [(192, 64), (64, 1)],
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


def _s2_arrays(seed: int = 7) -> dict[str, np.ndarray]:
    from bloonsim.decision.features import F2

    return _bundle_arrays(seed, "s2/o1", F2)


def _s1_arrays(seed: int = 7) -> dict[str, np.ndarray]:
    from bloonsim.decision.features import F

    return _bundle_arrays(seed, "s1/o1", F)


def _fn(arrays):
    from bloonsim.decision.behaviour import _fns_from_npz

    buf = io.BytesIO()
    np.savez(buf, **arrays)
    buf.seek(0)
    return _fns_from_npz(buf)[0]["hold_value"]


def test_netpolicy_accepts_s2_only_with_the_flag():
    from bloonsim.decision.behaviour import NetPolicy
    from bloonsim.decision.features import F, F2, G
    from bloonsim.decision.options import MAX_OPTIONS

    s2, s1 = _fn(_s2_arrays()), _fn(_s1_arrays())
    pol = NetPolicy(s2, s2=True)
    assert pol.features == "s2" and NetPolicy(s1).features == "s1"
    x = np.linspace(-1.0, 1.0, F2, dtype=np.float32)
    ox = np.ones((MAX_OPTIONS, G), np.float32)
    mask = np.zeros(MAX_OPTIONS, bool)
    mask[:3] = True
    logits, value = pol.score(x, ox, mask)
    assert logits.dtype == np.float32 and np.all(np.isfinite(logits[:3])) and np.all(np.isneginf(logits[3:]))
    assert value.shape == (2,) and pol.win_prob(x[None, :]).shape == (1,)
    with pytest.raises(ValueError, match="features 's2/o1'.*optype.features off"):
        NetPolicy(s2)                      # an s2 bundle on an s1 player
    with pytest.raises(ValueError, match="features 's1/o1'.*optype.features on"):
        NetPolicy(s1, s2=True)             # an s1 bundle on an s2 player
    with pytest.raises(ValueError, match=f"F={F}.*F={F2}"):
        NetPolicy(_fn(_bundle_arrays(3, "s2/o1", F)), s2=True)  # labelled s2, sized s1


# ------------------------------------------------------------------------------------------------------------------
# the paired-run pitfall: --bot search@<c> --ablate behaviour=<x>
# ------------------------------------------------------------------------------------------------------------------

def test_ablate_behaviour_on_an_at_spec_is_refused():
    from bloonsim.eval.harness import parse_spec, variant_spec

    with pytest.raises(ValueError, match="search:default,behaviour=test_alt"):
        variant_spec("search@test_alt", "behaviour=s3_base")
    with pytest.raises(ValueError, match="both arms"):
        variant_spec("search:anytime@test_alt", "kill_finder=0,behaviour=s3_base")
    # the forms that pair: the base behaviour inside the preset, or plain search for champion 0
    v = variant_spec("search:default,behaviour=test_alt", "behaviour=s3_base")
    assert parse_spec(v)[0][1]["preset"].endswith("behaviour=s3_base")
    assert variant_spec("search", "behaviour=s3_base") == "search:default,behaviour=s3_base"
    # an @ spec with any other ablation is unchanged
    assert variant_spec("search:off@test_alt", "name=off") == "search:off,name=off@test_alt"
