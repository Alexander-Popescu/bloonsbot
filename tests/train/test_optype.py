"""The opponent-type prior, data side (branch ``train-optype-data``; G4_STAGES45_PLAN §3.4, docs/training/OPTYPE.md).

The ``t1`` features (names pinned, values hand-checked on a planted belief), the tracker's triggers and the smoothed
posterior (convergence on planted sequences, the base rates without weights); the trainer: labels, rows from two
planted streams (equal on 0 / 2 workers and in a second process), the files, the tables, the fit (identical bytes
twice), the evaluation (hand-computed), the hook through ``load_behaviour``, the human path on a planted ReplayLog.
"""

from __future__ import annotations

import ast
import math
import pickle
import subprocess
import sys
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


# ------------------------------------------------------------------------------------------------------------------
# the trainer: labels
# ------------------------------------------------------------------------------------------------------------------

def test_member_types():
    from bloonsim.train import optype as to

    assert to.type_of_member("greedy_farm") == "farmer" and to.type_of_member("bank_farmer") == "farmer"
    assert to.type_of_member("br_bank13") == "banker" and to.type_of_member("br_10x_bank18") == "banker"
    assert to.type_of_member("checkpoint_banker") == "banker" and to.type_of_member("xs_g3_8") == "banker"
    assert to.type_of_member("early_rush") == "early_rusher" and to.type_of_member("br_greedy_early") == "early_rusher"
    assert to.type_of_member("br_trig_tb") == "trigger_rusher"
    assert to.type_of_member("br_killfinder") == "eco_rusher" and to.type_of_member("br_4x") == "eco_rusher"
    assert to.type_of_member("br_10x") == "heavy_rusher" and to.type_of_member("xs_g1_8") == "heavy_rusher"
    assert to.type_of_member("league-g1-x") is None
    assert to.type_of_member("lg", {"genome": {"bank": {"until": 15}, "trigger": None, "kill": {}}}) == "banker"
    assert to.type_of_member("lg", {"genome": {"bank": None, "trigger": {"kind": "tb_used"}}}) == "trigger_rusher"
    assert to.type_of_member("lg", {"genome": {"kill": {"kill_finder_forks": 120}}}) == "heavy_rusher"
    assert to.type_of_member("lg", {"genome": {"kill": {"kill_finder_forks": 48}}}) == "eco_rusher"
    assert to.type_of_member("lg", {"spec": "br:killfinder,kill_finder_forks=240"}) == "heavy_rusher"
    assert to.bot_side_of_tag("br_10x|g3:the_rift:bot1:br:killfinder,x=1") == 1
    assert to.member_of_tag("br_10x|g3:the_rift:bot1:br") == "br_10x"
    # every committed pool member has a type
    from bloonsim.eval.harness import load_exploiter_entries

    rows = load_exploiter_entries()
    assert {n: to.type_of_member(n, r) for n, r in rows.items() if to.type_of_member(n, r) is None} == {}
    fam = to.family_key("ZebraGroup+c+CeramicGroup|allout|boost")
    assert fam == "ZebraGroup+CeramicGroup|boost" and to.family_key("CeramicGroup|spaced") == "CeramicGroup"
    assert to._family(["CeramicGroup1", "CeramicGroup2", "MOAB1"], True) == "CeramicGroup+MOAB|boost"


# ------------------------------------------------------------------------------------------------------------------
# the trainer: rows from two planted streams (a greedy_farm and a br:killfinder game to round 8; seconds)
# ------------------------------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def gd():
    from bloonsim.data.gamedata import load_game_data

    return load_game_data()


@pytest.fixture(scope="module")
def planted(tmp_path_factory, gd):
    from bloonsim.decision.positions import Stream, write_streams
    from bloonsim.eval.harness import EvalConfig, build_jobs
    from bloonsim.match.pool import run_matches

    streams = []
    for member, spec in (("greedy_farm", "scripted:pool:greedy_farm"), ("br_killfinder", "br:killfinder")):
        cfg = EvalConfig(bot="scripted:pool:meta_v0", opponent=spec, maps=("park",), seed=3, rounds=8, max_games=2,
                         batch=2, workers=0, sprt_stop=False, record_actions=True)
        jobs, _ = build_jobs(cfg, gd, 1, 1)  # game 1: the bot on side 1
        out = run_matches(jobs, workers=0, gd=gd)[0]
        streams.append(Stream(config=jobs[0].config, tag=f"{member}|{jobs[0].tag}", actions=tuple(out.action_log),
                              end_tick=int(out.end_tick), end_round=int(out.end_round)))
    path = tmp_path_factory.mktemp("optype") / "planted.streams.pkl"
    write_streams(path, streams)
    return path, streams


def test_rows_on_planted_streams(planted, gd, tmp_path):
    from bloonsim.train import optype as to

    path, streams = planted
    ds = to.rows(streams, workers=0, gd=gd)
    assert [m["type"] for m in ds.matches] == ["farmer", "eco_rusher"]
    assert [m["side"] for m in ds.matches] == [1, 1]
    assert ds.n > 20 and ds.x.dtype == np.float32 and ds.x.shape[1] == ot.T
    assert int(ds.round.min()) >= 2
    assert set(ds.y.tolist()) == {0, 4}
    # rows every 4 s (240 ticks) or more within a match, ticks increasing
    for mi in range(2):
        t = ds.tick[ds.match == mi]
        assert np.all(np.diff(t) >= 240)
    # the eco rusher's rows see waves, the farmer's rows see farms
    f = ot.FEATURE_INDEX
    assert ds.x[ds.match == 1, f["waves_seen"]].max() > 0
    assert ds.x[ds.match == 0, f["farms"]].max() > 0
    # 2 workers: the same rows
    ds2 = to.rows(streams, workers=2, gd=gd)
    assert ds2.digest() == ds.digest()
    # save / load round trip with deterministic bytes
    p1 = to.save_rows(tmp_path / "a.npz", ds)
    p2 = to.save_rows(tmp_path / "b.npz", ds2)
    assert p1.read_bytes() == p2.read_bytes()
    back = to.load_rows(p1)
    assert back.digest() == ds.digest() and back.counts() == ds.counts()
    # a second process: the same digest
    code = ("import sys; from bloonsim.decision.positions import read_streams; from bloonsim.train import optype as to;"
            f"print(to.rows(read_streams({str(path)!r}), workers=0).digest())")
    res = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT), capture_output=True, text=True,
                         env={"PYTHONPATH": str(ROOT) + ":" + ":".join(p for p in sys.path if "site-packages" in p),
                              "PATH": "/usr/bin:/bin"})
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip().splitlines()[-1] == ds.digest()


def test_tables_and_split(planted, gd):
    from bloonsim.train import optype as to

    _, streams = planted
    ds = to.rows(streams, workers=0, gd=gd)
    tab = to.fit_tables(ds)
    assert tab["schema"] == 1 and set(tab["types"]) == {"farmer", "eco_rusher"}
    a = tab["types"]["eco_rusher"]["all"]
    assert a["rows"] == int(np.sum(ds.y == 4))
    assert 0.0 <= a["p_rush"]["1"] <= a["p_rush"]["3"] <= a["p_rush"]["6"] <= 1.0
    # p_rush hand-computed from rush_next
    rn = ds.rush_next[ds.y == 4]
    assert a["p_rush"]["3"] == pytest.approx(float(np.mean((rn >= 0) & (rn < 3))), abs=1e-6)
    assert a["rushes"] == len(ds.matches[1]["rushes"])
    json_ok = __import__("json").dumps(tab)
    assert json_ok
    tr, ho = to.split_by_match(ds)
    assert tr.n + ho.n == ds.n and len(tr.matches) + len(ho.matches) == 2


def _planted_ds():
    from bloonsim.train import optype as to

    x = np.zeros((4, ot.T), dtype=np.float32)
    x[0, ot.FEATURE_INDEX["rushes"]] = 1.0
    x[:, ot.FEATURE_INDEX["round"]] = 13 / 30
    return to.Dataset(x=x, y=np.asarray([1, 1, 0, 0], dtype=np.int8), round=np.full(4, 13, dtype=np.int16),
                      tick=np.asarray([10, 20, 10, 20], dtype=np.int32), match=np.asarray([0, 0, 1, 1], dtype=np.int32),
                      side=np.zeros(4, dtype=np.int8), rush_next=np.asarray([0, -1, -1, -1], dtype=np.int16),
                      matches=[{"tag": "a", "type": "banker", "label": 1, "seed": 1, "map": "park", "side": 0,
                                "rushes": [{"round": 13, "first_tick": 15, "cost": 900.0, "income": 300.0,
                                            "banked": 3, "family": "CeramicGroup"}]},
                               {"tag": "b", "type": "farmer", "label": 0, "seed": 2, "map": "park", "side": 0,
                                "rushes": []}])


def test_evaluate_hand_computed():
    from bloonsim.train import optype as to

    fn = _planted_fn(hot=1)
    rep = to.evaluate(_planted_ds(), fn, alpha=0.3)
    raw = rep["raw"]["all"]
    # raw argmax: row 0 banker (logit 6), rows 1-3 all-zero logits -> farmer (index 0)
    assert raw["accuracy"] == pytest.approx(0.75)
    p_hot = math.exp(6) / (math.exp(6) + 5)
    assert raw["log_loss"] == pytest.approx((-math.log(p_hot) + 3 * math.log(6)) / 4, rel=1e-5)
    assert raw["log_loss_base"] == pytest.approx((-2 * math.log(0.2) - 2 * math.log(0.1)) / 4, rel=1e-5)
    assert raw["farmer_vs_rusher"] == pytest.approx(0.75)
    assert raw["macro_f1"] == pytest.approx((2 / 3 + 0.8) / 2)  # banker 2*1/(2+0+1), farmer 2*2/(4+1+0)
    assert sum(sum(r) for r in rep["confusion_r13"]) == 4
    assert rep["top_r13"]["matches"] == 2 and "13" in rep["smoothed"]
    # the smoothed posterior equals a TypePosterior replay
    post = ot.TypePosterior(fn, alpha=0.3)
    p0 = post.update(_planted_ds().x[0])
    assert rep["smoothed"]["all"]["rows"] == 4 and float(p0[1]) > float(fn.base_rates[1])
    assert "optype classifier" in to.format_report(rep)


def test_tables_hand_computed():
    from bloonsim.train import optype as to

    tab = to.fit_tables(_planted_ds())
    b = tab["types"]["banker"]["all"]
    assert b["p_rush"] == {"1": 0.5, "3": 0.5, "6": 0.5}
    assert b["cost_over_income"]["p50"] == pytest.approx(3.0) and b["banked_payouts"]["p50"] == 3.0
    assert b["banked_share"]["p50"] == pytest.approx(1.0) and b["families"] == {"CeramicGroup": 1.0}
    assert tab["by_type"]["banker"] == {"rush_income_mult": 3.0, "bank_k": 3.0, "bank_frac": 1.0}
    assert tab["types"]["farmer"]["all"]["rushes"] == 0 and "13" in tab["types"]["farmer"]


# ------------------------------------------------------------------------------------------------------------------
# the fit, the hook, the export
# ------------------------------------------------------------------------------------------------------------------

def test_fit_is_deterministic_and_loads(planted, gd, tmp_path, monkeypatch):
    pytest.importorskip("torch")
    from bloonsim.decision import behaviour as bh
    from bloonsim.train import optype as to

    _, streams = planted
    ds = to.rows(streams, workers=0, gd=gd)
    r1 = to.fit(ds, seed=1, threads=1, epochs=40)
    r2 = to.fit(ds, seed=1, threads=1, epochs=40)
    a = to.save_fit(tmp_path / "a.npz", r1)
    b = to.save_fit(tmp_path / "b.npz", r2)
    assert a.read_bytes() == b.read_bytes()
    assert r1.losses[-1] < r1.losses[0]
    fn = ot.load_optype_fn(a)
    assert isinstance(fn, ot.ClassifyFn) and fn.net.in_dim == ot.T and fn.net.out_dim == ot.K
    assert fn.spec["kind"] == "classify" and fn.spec["types"] == list(ot.TYPES)
    assert len(fn.spec["base_rates"]) == ot.K and "eco_rusher" in fn.spec["tables"]["types"]
    # torch == numpy on the training rows (the standardisation folded into the first layer)
    from bloonsim.train.torchio import max_abs_diff

    assert max_abs_diff(r1.model, fn.net, ds.x) < 1e-4
    # the posterior on the farmer match's rows ends on its label
    post = ot.TypePosterior(fn)
    for xi in ds.x[ds.match == 1]:
        post.update(xi)
    assert post.type() == "eco_rusher"
    # export refuses while the hook is unknown to behaviour.py (before train-optype-hooks: a monkeypatched HOOKS)
    monkeypatch.setattr(bh, "HOOKS", tuple(h for h in bh.HOOKS if h != "optype"))
    with pytest.raises(RuntimeError, match="HOOKS"):
        to.export(a, "optype_tmp", out_dir=tmp_path)
    monkeypatch.undo()
    # train-optype-hooks put "optype" in behaviour.HOOKS: the npz loads through load_behaviour as hook optype
    assert "optype" in bh.HOOKS
    jp = to.export(a, "optype_tmp", out_dir=tmp_path)
    bh.clear_cache()
    beh = bh.load_behaviour(jp)
    assert beh.get("optype.enabled") is True
    cf = ot.optype_fn_of(beh.fns)
    assert cf.model_hash == fn.model_hash
    assert np.array_equal(cf.score(ds.x[:5]), fn.score(ds.x[:5]))
    bh.clear_cache()


def test_cli_on_planted_rows(tmp_path, capsys):
    pytest.importorskip("torch")
    import importlib.util
    import json

    from bloonsim.train import optype as to

    spec = importlib.util.spec_from_file_location("train_optype_cli", ROOT / "tools" / "train_optype.py")
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    rows = to.save_rows(tmp_path / "rows.npz", _planted_ds())
    assert cli.main(["tables", "--rows", str(rows), "--out", str(tmp_path / "t.json")]) == 0
    tab = json.loads((tmp_path / "t.json").read_text())
    assert tab["by_type"]["banker"]["bank_k"] == 3.0
    assert cli.main(["fit", "--rows", str(rows), "--split", "all", "--epochs", "5",
                     "--out", str(tmp_path / "w.npz")]) == 0
    assert cli.main(["eval", "--rows", str(rows), "--split", "all", "--npz", str(tmp_path / "w.npz"),
                     "--json", str(tmp_path / "r.json"), "--md", str(tmp_path / "r.md")]) == 0
    assert json.loads((tmp_path / "r.json").read_text())["rows"] == 4
    assert "top type at r13" in capsys.readouterr().out


def test_default_play_does_not_read_the_hook():
    # the hook's readers are the train-optype-hooks consumers only (each behind optype.enabled, absent from
    # default.json: tests/decision/test_optype_hooks.py pins default play byte-equal); nothing else under bloonsim/
    # reads the optype modules
    allowed = {"bloonsim/decision/optype_hooks.py", "bloonsim/decision/behaviour.py", "bloonsim/decision/bounds.py",
               "bloonsim/decision/player.py", "bloonsim/decision/features.py", "bloonsim/decision/declog.py",
               "bloonsim/decision/rushes.py"}
    hits = []
    for p in (ROOT / "bloonsim").rglob("*.py"):
        if p.name == "optype.py":
            continue
        src = p.read_text(encoding="utf-8")
        if "optype" in src and str(p.relative_to(ROOT)) not in allowed:
            hits.append(str(p.relative_to(ROOT)))
    assert hits == []
    import json

    default = json.loads((ROOT / "bloonsim" / "decision" / "behaviours" / "default.json").read_text())
    assert "optype" not in default


def test_human_rows_on_a_planted_replaylog(planted, gd, tmp_path):
    from bloonsim.match.actions import StampedAction
    from bloonsim.players.replay import ReplayLog
    from bloonsim.train import optype as to

    _, streams = planted
    s = streams[0]
    acts = [StampedAction(tick=int(t), player=int(p), seq=i, action=a) for i, (t, p, a) in enumerate(s.actions)]
    d = tmp_path / "human"
    d.mkdir()
    ReplayLog(config=s.config, data_fingerprint=gd.fingerprint, actions=acts, submit_ticks=[a.tick for a in acts],
              end_tick=s.end_tick).save(d / "rec1.json")
    hs = to.human_streams(d)
    assert len(hs) == 1 and hs[0].tag == "human:rec1.json" and hs[0].actions == s.actions
    ds = to.human_rows(d, gd=gd)
    assert [m["side"] for m in ds.matches] == [0, 1] and set(ds.y.tolist()) == {-1}
    # the side-1 view equals the labelled stream's rows (the same replay, the same observer)
    ref = to.rows([s], workers=0, gd=gd)
    assert np.array_equal(ds.x[ds.match == 1], ref.x)
    rep = to.evaluate(ds, _planted_fn(), human_labels={"human:rec1.json": "farmer"})
    assert rep["unknown"]["rows"] == ds.n and rep["unknown"]["human_agreement"]["labelled"] == 2
