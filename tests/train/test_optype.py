"""The opponent-type prior, data side (branch ``train-optype-data``; G4_STAGES45_PLAN §3.4, docs/training/OPTYPE.md).

Step 1: the ``t1`` features (names pinned, values hand-checked on a planted belief), the tracker's triggers and the
smoothed posterior (convergence on planted sequences, the base rates without weights).
"""

from __future__ import annotations

import ast
import math
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from bloonsim.decision import optype as ot

ROOT = Path(__file__).resolve().parents[2]


# ------------------------------------------------------------------------------------------------------------------
# a planted belief (duck-typed: the public attributes type_features reads)
# ------------------------------------------------------------------------------------------------------------------

class _Bound(SimpleNamespace):
    pass


def _wave(first, cost, eco, closed=True, certain=True):
    c = SimpleNamespace(cost=float(cost), eco=float(eco), bloonset="x")
    return SimpleNamespace(first_tick=int(first), closed=closed, certain=certain, candidates=[c],
                           cost_lo=float(cost), cost_hi=float(cost), eco_lo=float(eco), eco_hi=float(eco))


class _Belief:
    def __init__(self) -> None:
        self.payouts = [360 * (i + 1) for i in range(200)]  # a payout every 6 s
        self.last_tick = 360 * 10 + 30  # 10 payouts applied
        self.round = 9
        self.cash_seen = 1200.0
        self.lives = 120
        # eco waves (Red 25 -> +1: ratio 0.04) before the bank gap, then two Ceramic waves (no eco)
        self.sends = SimpleNamespace(waves=[_wave(1000, 25, 1), _wave(1500, 25, 1), _wave(2400, 25, 1),
                                            _wave(3300, 500, 0), _wave(3350, 500, 0)])
        self.rush_clusters = [[(1000, 1040, "RedGroup1", 25.0, 10), (1500, 1540, "RedGroup1", 25.0, 10)],
                              [(3300, 3400, "CeramicGroup1", 500.0, 1040), (3350, 3450, "CeramicGroup1", 500.0, 1040)]]
        self.activations = [(3200, "BloonPower_Boost"), (900, "TowerPower_Boost")]
        self.towers = {1: SimpleNamespace(type_name="DartMonkey", p1=2, p2=0, spent_lo=400.0, round_starts_seen=8),
                       2: SimpleNamespace(type_name="BananaFarm", p1=1, p2=0, spent_lo=500.0, round_starts_seen=5),
                       3: SimpleNamespace(type_name="BananaFarm", p1=0, p2=3, spent_lo=900.0, round_starts_seen=2)}

    def payouts_since_eco_send(self):
        return 3

    def is_eco_send(self, w, min_ratio):
        return min(c.eco / c.cost for c in w.candidates) >= min_ratio

    def income(self):
        return _Bound(lo=300.0, hi=340.0)

    def cash(self):
        return _Bound(lo=1200.0, hi=1200.0)


class _GD:
    SENDS = {"RedGroup1": (25.0, 1.0), "CeramicGroup1": (500.0, 0.0)}

    def send(self, name):
        c, e = self.SENDS[name]
        return SimpleNamespace(cost=c, income_change=e)


def _obs(tick=3630, rnd=9, me_cash=500.0, events=(), powers=()):
    return SimpleNamespace(tick=tick, round=rnd, events=tuple(events),
                           me=SimpleNamespace(cash=me_cash, powers=tuple(powers)))


# ------------------------------------------------------------------------------------------------------------------
# names and constants
# ------------------------------------------------------------------------------------------------------------------

def test_names_pinned():
    assert ot.TYPES == ("farmer", "banker", "early_rusher", "trigger_rusher", "eco_rusher", "heavy_rusher")
    assert ot.OPTYPE_FEATURES_VERSION == "t1"
    assert ot.T == 36 and len(set(ot.OPTYPE_FEATURE_NAMES)) == 36
    assert ot.OPTYPE_FEATURE_NAMES[:4] == ("round", "payouts_since_eco", "no_eco_yet", "eco_sends_last3")
    assert ot.OPTYPE_FEATURE_NAMES[-3:] == ("rush_after_our_boost", "rush_after_our_spend", "lives")


def test_constants_mirror_their_sources():
    from bloonsim.constants import DT
    from bloonsim.decision.bounds import OpponentCashModel
    from bloonsim.decision.counters import CALENDAR, round_bucket
    from bloonsim.decision.reactions import RushDetector

    m = OpponentCashModel.preset("lenient")
    assert (ot.ECO_MIN_RATIO, ot.REGIME_BANK_K, ot.REGIME_MIN_ROUND) == (m.eco_send_min_ratio, m.bank_k,
                                                                         m.bank_min_round)
    assert ot.CALENDAR == CALENDAR and all(ot.round_bucket(r) == round_bucket(r) for r in range(0, 40))
    kw =RushDetector.__init__.__kwdefaults__
    assert (kw["min_cost"], kw["income_mult"]) == (ot.RUSH_MIN_COST, ot.RUSH_INCOME_MULT)
    assert abs(1.0 / ot.TICKS_PER_S - float(DT)) < 1e-6


def test_decision_module_is_deterministic_and_numpy_only():
    src = (ROOT / "bloonsim" / "decision" / "optype.py").read_text()
    tree = ast.parse(src)
    top = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            top.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            top.add(node.module.split(".")[0])
    assert top <= {"__future__", "bisect", "math", "dataclasses", "typing", "numpy"}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            mods = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            assert not any(m.split(".")[0] in ("random", "time", "torch") for m in mods)
        if isinstance(node, ast.Attribute) and node.attr == "random":
            assert not (isinstance(node.value, ast.Name) and node.value.id in ("np", "numpy"))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id != "hash"


# ------------------------------------------------------------------------------------------------------------------
# features on the planted belief: a bank gap of 3 payouts, a rush cluster, two farms
# ------------------------------------------------------------------------------------------------------------------

def test_features_hand_checked():
    b, gd = _Belief(), _GD()
    x = ot.type_features(b, _obs(), 0, gd=gd)
    v = {n: float(x[i]) for i, n in enumerate(ot.OPTYPE_FEATURE_NAMES)}
    assert x.dtype == np.float32 and x.shape == (36,)
    assert v["round"] == pytest.approx(9 / 30)
    assert v["payouts_since_eco"] == pytest.approx(0.3) and v["no_eco_yet"] == 0.0
    # payouts at 360 k: the 3rd latest before 3630 is 2520 -> the eco wave at 2400 is older; the 5th is 1800
    assert v["eco_sends_last3"] == 0.0
    assert v["income_gain_last5"] == pytest.approx(1 / 100)  # only the Red at 2400 (Ceramics give 0)
    assert v["eco_per_dollar_last5"] == pytest.approx((0.04 * 3) / 5 * 25)
    assert v["income_lo"] == pytest.approx(0.3) and v["income_hi"] == pytest.approx(0.34)
    assert v["cash_lo"] == pytest.approx(0.24) and v["cash_width"] == 0.0 and v["cash_shown"] == 1.0
    assert v["regime_banking"] == 1.0 and v["regime_eco"] == 0.0  # round 9 >= 6, 3 payouts >= 2
    assert v["waves_seen"] == pytest.approx(5 / 20) and v["eco_waves_seen"] == pytest.approx(3 / 20)
    assert v["rush_waves_seen"] == pytest.approx(2 / 20)
    assert v["send_spend"] == pytest.approx(1075 / 5000)
    # cluster 1: Red only (eco) -> no rush; cluster 2: 1000 of Ceramic >= max(250, 320) -> a rush, under the boost
    assert v["rushes"] == pytest.approx(1 / 4)
    assert v["last_rush_round"] == pytest.approx(9 / 30) and v["first_rush_round"] == pytest.approx(9 / 30)
    assert v["last_rush_cost_income"] == pytest.approx(1000 / 320 / 4)
    assert v["rush_boosted"] == 1.0
    assert v["max_wave_rbe"] == pytest.approx(math.log1p(1040) / 10)
    assert v["defence_towers"] == pytest.approx(1 / 8) and v["max_tier"] == pytest.approx(2 / 4)
    assert v["defence_spend"] == pytest.approx(400 / 5000)
    assert v["farms"] == pytest.approx(2 / 4) and v["bank"] == 1.0
    assert v["rounds_since_first_farm"] == pytest.approx(5 / 30)
    assert v["tower_boost_uses"] == pytest.approx(1 / 3) and v["bloon_boost_uses"] == pytest.approx(1 / 3)
    assert v["red_hot_spikes_uses"] == 0.0
    assert v["rush_after_our_boost"] == 0.0 and v["rush_after_our_spend"] == 0.0  # no tracker
    assert v["lives"] == pytest.approx(0.8)


def test_tracker_triggers_and_cluster_notes():
    b, gd = _Belief(), _GD()
    tr = ot.TypeTracker(0)
    tb = SimpleNamespace(power="TowerPower_Boost", uses_left=2, ready_in=0.0)
    tb_used = SimpleNamespace(power="TowerPower_Boost", uses_left=1, ready_in=60.0)
    clusters = b.rush_clusters
    b.rush_clusters = clusters[:1]
    tr.observe(b, _obs(tick=2000, rnd=7, me_cash=1000.0, powers=(tb,)))
    tr.observe(b, _obs(tick=2006, rnd=7, me_cash=400.0, powers=(tb_used,)))  # our boost and a 60 % spend
    assert tr.boost_ticks == [2006] and tr.spend_ticks == [2006]
    b.rush_clusters = clusters
    tr.observe(b, _obs(tick=3400, rnd=9, me_cash=500.0, powers=(tb_used,)))
    assert [n.tick for n in tr.notes] == [2000, 3400] and tr.notes[1].income == pytest.approx(320.0)
    assert tr.notes[1].banked == 3
    x = ot.type_features(b, _obs(), 0, gd=gd, tracker=tr)
    f = ot.FEATURE_INDEX
    # the rush first spawned at 3300: 1294 ticks (< 30 s = 1800) after our boost and spend: both flags
    assert x[f["rush_after_our_boost"]] == 1.0 and x[f["rush_after_our_spend"]] == 1.0
    tr.boost_ticks[:] = [1000]  # 2300 ticks before the rush: outside the window
    tr.spend_ticks[:] = [3350]  # after the rush started
    x = ot.type_features(b, _obs(), 0, gd=gd, tracker=tr)
    assert x[f["rush_after_our_boost"]] == 0.0 and x[f["rush_after_our_spend"]] == 0.0


# ------------------------------------------------------------------------------------------------------------------
# the posterior
# ------------------------------------------------------------------------------------------------------------------

def _planted_fn(hot: int = 4, gain: float = 6.0):
    """A one-layer classify net whose logit for TYPES[hot] is ``gain x feature[hot_feature]``."""
    from bloonsim.decision.nets import MLP, Dense

    w = np.zeros((ot.T, ot.K), dtype=np.float32)
    w[ot.FEATURE_INDEX["rushes"], hot] = gain
    net = MLP((Dense(w, np.zeros(ot.K, dtype=np.float32)),), act="relu", out_act=None)
    spec = {"kind": "classify", "nets": {"main": {"act": "relu", "out_act": None}}, "features": "t1",
            "types": list(ot.TYPES), "base_rates": [0.1, 0.2, 0.1, 0.2, 0.3, 0.1],
            "tables": {"types": {t: {"all": {"p_rush": {"1": 0.1 * (i + 1), "3": 0.5, "6": 0.9},
                                             "cost_over_income": {"p50": 2.0, "p75": 3.0}}}
                                 for i, t in enumerate(ot.TYPES)}}}
    return ot.ClassifyFn(net=net, model_hash="planted", spec=spec)


def test_posterior_without_weights_stays_at_base_rates():
    p = ot.TypePosterior(None)
    x = np.ones(ot.T, dtype=np.float32)
    for _ in range(10):
        out = p.update(x)
    assert np.allclose(out, 1.0 / ot.K) and p.updates == 10
    p2 = ot.TypePosterior(None, base_rates=[1, 1, 1, 1, 4, 2])
    assert np.allclose(p2.update(x), np.array([1, 1, 1, 1, 4, 2]) / 10.0)
    assert p2.type() == "eco_rusher"


def test_posterior_converges_within_two_rounds():
    fn = _planted_fn(hot=1)
    post = ot.TypePosterior(fn, alpha=0.3)
    assert np.allclose(post.p, fn.base_rates)
    x = np.zeros(ot.T, dtype=np.float32)
    x[ot.FEATURE_INDEX["rushes"]] = 1.0
    # a round is about 30-40 s, a think about every 4 s: 2 rounds >= 15 updates
    for _ in range(15):
        p = post.update(x)
    assert post.type() == "banker" and float(p[1]) > 0.9
    assert p.dtype == np.float32 and abs(float(p.sum()) - 1.0) < 1e-5
    # deterministic: a second posterior on the same sequence gives the same bytes
    post2 = ot.TypePosterior(fn, alpha=0.3)
    for _ in range(15):
        p2 = post2.update(x)
    assert p.tobytes() == p2.tobytes()
    row = post.row()
    assert row["type"] == "banker" and row["updates"] == 15 and row["model_hash"] == "planted"


def test_posterior_tables_mix_by_p():
    fn = _planted_fn()
    post = ot.TypePosterior(fn)
    exp = sum(float(post.p[i]) * 0.1 * (i + 1) for i in range(ot.K))
    assert post.p_rush(1) == pytest.approx(exp, rel=1e-5)
    assert post.p_rush(6) == pytest.approx(0.9, rel=1e-5)
    assert post.expected_rush_cost_over_income() == pytest.approx(2.0, rel=1e-5)
    assert ot.TypePosterior(None).p_rush(3) == 0.0


def test_classify_fn_validates():
    fn = _planted_fn()
    assert fn.score(np.zeros((3, ot.T), dtype=np.float32)).shape == (3, ot.K)
    assert fn.w.dtype == np.float32
    with pytest.raises(ValueError):
        ot.ClassifyFn(net=fn.net, model_hash="x", spec={**fn.spec, "features": "t0"})
    with pytest.raises(ValueError):
        ot.ClassifyFn(net=fn.net, model_hash="x", spec={**fn.spec, "types": list(reversed(ot.TYPES))})
