"""The four consumers of the opponent-type posterior (branch ``train-optype-hooks``;
``docs/training/G4_STAGES45_PLAN_2026-10-23.md`` §3.5, §4.5, §4.6; ``docs/training/OPTYPE.md`` "Hooks"; DESIGN §9.5):
the typed cash estimate's invariants, the typed threat order under the coverage floor, the ``s2`` features, the typed
kill compute above ``optype.act_floor``, the planted behaviour through ``load_behaviour`` and a headless position whose
decision records carry the posterior, and ``tools/optype_audit.py`` on a planted log. Every hook off = today's play:
``default.json`` has no ``optype`` key and the byte-equal fixtures / digests are the existing tests' (unchanged)."""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import math
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures"
FIXTURE = FIXTURE_DIR / "optype_test.json"
FIXTURE_OVERRIDES = {"optype.enabled": True, "optype.bounds": True, "optype.order": True, "optype.compute": True,
                     "optype.features": False}
#: ln(45) / 2: two farms of theirs (feature ``farms`` = 0.5, the hidden unit = 2) put the farmer logit ln(45) above
#: the others: softmax = 45 / 50 = 0.9
FARMER_GAIN = math.log(45.0) / 2.0


def planted_arrays() -> dict[str, np.ndarray]:
    """The planted ``optype`` hook (plan §3.5 "Behaviour files"): ``Linear(36, 2) ReLU Linear(2, 6)``, hidden unit 0
    = relu(4 x farms) (their farm count), the farmer logit = ``FARMER_GAIN`` x that; uniform base rates; per-type
    tables (p_rush, cost over income, rush families) for the s2 tail and the typed order."""
    from bloonsim.decision.nets import encode_spec
    from bloonsim.decision.optype import FEATURE_INDEX, K, T, TYPES

    w0 = np.zeros((T, 2), dtype=np.float32)
    w0[FEATURE_INDEX["farms"], 0] = 4.0
    b0 = np.zeros(2, dtype=np.float32)
    w1 = np.zeros((2, K), dtype=np.float32)
    w1[0, TYPES.index("farmer")] = np.float32(FARMER_GAIN)
    b1 = np.zeros(K, dtype=np.float32)
    # families of the round-10 b3 threat lattice (``BlackSpaced+LeadSpaced|boost``, ``PinkSpaced|boost``) so the typed
    # order moves real plans there, and later families
    fams = {"farmer": {"BFBGroup|boost": 0.6, "MOABGroup": 0.4}, "banker": {"BlackSpaced+LeadSpaced|boost": 1.0},
            "early_rusher": {"PinkSpaced|boost": 1.0}, "trigger_rusher": {"CeramicGroup": 1.0},
            "eco_rusher": {"RainbowGroup": 1.0}, "heavy_rusher": {"MOABGroup|boost": 1.0}}
    tables = {"schema": 1, "types": {t: {"all": {"rushes": 3, "p_rush": {"1": 0.1, "3": 0.2 + 0.1 * i, "6": 0.9},
                                                 "cost_over_income": {"p50": 1.0 + i, "p75": 2.0 + i},
                                                 "families": fams[t]}, "matches": 2}
                                     for i, t in enumerate(TYPES)}}
    spec = {"kind": "classify", "nets": {"main": {"act": "relu", "out_act": None}}, "features": "t1",
            "types": list(TYPES), "base_rates": [1.0 / K] * K, "tables": tables, "trained": {"planted": True}}
    return {"optype/main/l0.w": w0, "optype/main/l0.b": b0, "optype/main/l1.w": w1, "optype/main/l1.b": b1,
            "optype/__spec__": encode_spec(spec)}


def _p(**kw: float):
    """A posterior vector over TYPES: the named types' probabilities, the rest shared equally."""
    from bloonsim.decision.optype import K, TYPES

    rest = (1.0 - sum(kw.values())) / max(1, K - len(kw))
    return tuple(float(kw.get(t, rest)) for t in TYPES)


def _fixture():
    from bloonsim.decision.behaviour import load_behaviour

    return load_behaviour(FIXTURE)


# ------------------------------------------------------------------------------------------------------------------
# the hook and the behaviour
# ------------------------------------------------------------------------------------------------------------------

def test_default_play_reads_no_optype_param():
    from bloonsim.decision.behaviour import HOOKS, load_behaviour

    assert HOOKS[-2:] == ("line_proposal", "optype")
    raw = json.loads((ROOT / "bloonsim" / "decision" / "behaviours" / "default.json").read_text())
    assert "optype" not in raw
    b = load_behaviour("default")
    h = b.hooks
    assert h.optype("park") is None and not any(h.optype_on(k) for k in ("bounds", "order", "features"))
    assert h.optype_compute_table() == {} and h.typed_prior(object()) is None and h.optype_view(object()) is None
    assert not any(k.startswith("optype") for k in b.params)


def test_planted_behaviour_loads_through_load_behaviour():
    from bloonsim.decision.nets import decode_spec
    from bloonsim.decision.optype import FEATURE_INDEX, T, ClassifyFn, TypePosterior

    b = _fixture()
    fn = b.fns["optype"]
    assert isinstance(fn, ClassifyFn) and fn.w.dtype == np.float32 and fn.net.in_dim == T
    # the committed npz holds exactly planted_arrays() (regenerate: the scratch writer of the branch report)
    with np.load(FIXTURE.with_suffix(".npz"), allow_pickle=False) as z:
        got = {k: np.asarray(z[k]) for k in z.files}
    want = planted_arrays()
    assert sorted(got) == sorted(want)
    for k in want:
        if k.endswith("__spec__"):
            assert decode_spec(got[k]) == decode_spec(want[k])
        else:
            assert got[k].dtype == np.float32 and got[k].tobytes() == want[k].tobytes(), k
    for k, v in json.loads(FIXTURE.read_text())["optype"].items():
        assert FIXTURE_OVERRIDES[f"optype.{k}"] == v
    # a board with two of their farms -> p(farmer) 0.9; none -> uniform; the posterior smooths toward it
    farm = np.zeros(T, dtype=np.float32)
    farm[FEATURE_INDEX["farms"]] = 0.5
    assert float(np.exp(fn.score(farm[None])[0])[0] / np.exp(fn.score(farm[None])[0]).sum()) == pytest.approx(0.9,
                                                                                                             abs=1e-5)
    post = b.hooks.optype("park")
    assert isinstance(post, TypePosterior) and post.alpha == pytest.approx(0.3)
    for _ in range(40):
        post.update(farm)
    assert post.type() == "farmer" and float(post.p[0]) == pytest.approx(0.9, abs=2e-3)
    flat = TypePosterior(fn)
    assert np.allclose(flat.update(np.zeros(T, dtype=np.float32)), 1.0 / 6.0, atol=1e-6)


# ------------------------------------------------------------------------------------------------------------------
# (a) the typed cash estimate
# ------------------------------------------------------------------------------------------------------------------

def test_bounds_by_type_block_keeps_the_preset_hashes():
    from bloonsim.decision import champions as ch
    from bloonsim.decision.bounds import BOUNDS_PATH, by_type, load_bounds
    from bloonsim.decision.optype import TYPES

    raw = json.loads(BOUNDS_PATH.read_text())
    assert raw["version"] == 4 and "by_type" not in raw["presets"]["lenient"]
    t = by_type("lenient")
    assert tuple(sorted(t)) == tuple(sorted(TYPES)) and t["eco_rusher"] == {}
    # the fitted values of 2026-10-25 (stage5_tables.json): bank_k keeps the hand threshold, the realised bank
    # duration lands in bank_k_full (bounds.json by_type note)
    assert t["farmer"] == {"rush_income_mult": 2.70319, "bank_frac": 0.049127, "bank_k": 3.0, "bank_k_full": 51.0}
    assert by_type("lenient:slack_frac=0.3") == t and by_type("worst_case") == {} and by_type("exact_now") == {}
    # the presets' hashes are version 3's: champion 0's registry entry still matches this checkout's bounds
    zero = next(e for e in ch.champions() if int(e["id"]) == 0)
    assert ch.bounds_hashes() == zero["bounds"]
    assert load_bounds()["presets"]["lenient"]["bank_frac"] == 0.6


def _beliefs(gd):
    """(round, measured belief, hidden-cash belief) at rounds 4, 8, 13, 18 of the park line vs meta
    (``test_bounds.snapshots``): the measured one shows their true cash at the belief's tick (memory visibility,
    the design of record), the hidden one has no shown cash (the interval side)."""
    import test_bounds as tb

    out = []
    for rnd, b, true_cash in tb.snapshots(gd, "park"):
        m = copy.deepcopy(b)
        m.cash_seen = float(true_cash)
        m.cash_seen_tick = int(m.last_tick)
        h = copy.deepcopy(b)
        h.cash_seen = None
        h.cash_seen_tick = None
        out.append((rnd, m, h))
    return out


POSTERIORS = (_p(), _p(farmer=0.9), _p(banker=0.9), _p(heavy_rusher=0.9), _p(early_rusher=0.5, farmer=0.3),
              _p(eco_rusher=0.9), _p(trigger_rusher=0.3, banker=0.3, farmer=0.3))


@pytest.mark.needs_game_data
def test_typed_estimate_invariants(gd):
    from bloonsim.decision.bounds import OpponentCashModel
    from bloonsim.decision.optype_hooks import TypeView

    _native_or_skip()
    cm = OpponentCashModel.preset("lenient")
    seen_lower = seen_higher = 0
    for rnd, mb, hb in _beliefs(gd):
        for b in (mb, hb):
            measured = b.cash_seen is not None
            # "now" (the live finders' cash) and the projection two rounds ahead (the checkpoint schedule)
            for ahead in (False, True):
                def est(tp=None, _b=b, _a=ahead):
                    return (cm.estimate_at_round(_b, int(_b.round) + 2, type_posterior=tp) if _a
                            else cm.estimate(_b, type_posterior=tp))

                today = est()
                assert est(None) == today
                for p in POSTERIORS:
                    for floor in (0.15, 0.0):
                        e = est(TypeView.of(p, floor))
                        assert e.lo - 1e-6 <= e.cash <= e.hi + 1e-6, (rnd, ahead, p, e.describe())
                        assert e.hi == today.hi and e.lo == today.lo
                        assert e.cash >= max(0.0, float(b.cash().lo)) - 1e-6
                        if measured:
                            assert e.cash >= float(b.measured_cash().hi) - 1e-6
                            assert e.cash <= today.cash + 1e-6  # every typed measured projection <= today's
                            if not ahead:
                                assert e == today  # "now" is the shown value: never moved
                        if e.cash != today.cash:
                            assert e.type and dict(e.parts)["type_floor"] == floor
                        else:
                            assert e == today  # today's object, untagged
                # a uniform posterior and floor 0 on the measured path: today's exactly
                if measured:
                    for v in (TypeView.of(_p(), 0.15), TypeView.of(_p(farmer=0.9), 0.0)):
                        assert est(v) == today
                # p(farmer) = 0.9 lowers the measured projection ahead; p(banker) = 0.9 never lowers the hidden one
                ef = est(TypeView.of(_p(farmer=0.9)))
                eb = est(TypeView.of(_p(banker=0.9)))
                if not measured:
                    assert eb.cash >= today.cash - 1e-6 and eb.cash <= eb.hi + 1e-6
                    seen_higher += eb.cash > today.cash
                if measured and ahead:
                    assert ef.cash < today.cash and ef.type == "farmer"
                    seen_lower += 1
                    # the measured fast path equals the full estimate with the farmer's banked share
                    from bloonsim.decision.checkpoints import round_start_ticks

                    r0 = max(int(b.round), 0)
                    starts = round_start_ticks(b.gd, b.last_tick, r0, b.sends.round_starts.get(r0), r0 + 2)
                    from bloonsim.decision.bounds import by_type

                    ref = cm._estimate(b, starts[r0 + 2][1], starts,
                                       measured_frac=by_type("lenient")["farmer"]["bank_frac"])
                    assert ef.cash == ref.cash and dict(ef.parts)["projected"] == dict(ref.parts)["projected"]
    assert seen_lower >= 2, "p(farmer) = 0.9 lowers the measured projection ahead"
    assert seen_higher >= 1, "p(banker) = 0.9 raises the hidden-cash estimate (to at most the worst case)"


@pytest.mark.needs_game_data
def test_typed_estimate_equals_today_when_every_entry_is_todays(gd, monkeypatch):
    import bloonsim.decision.bounds as bd
    from bloonsim.decision.optype_hooks import TypeView

    _native_or_skip()
    cm = bd.OpponentCashModel.preset("lenient")
    monkeypatch.setattr(bd, "by_type", lambda preset=None, path=None: {t: {} for t in
                                                                        ("farmer", "banker", "eco_rusher")})
    for rnd, mb, hb in _beliefs(gd):
        for b in (mb, hb):
            for p in POSTERIORS:
                assert cm.estimate_at_round(b, rnd + 2, type_posterior=TypeView.of(p)) == cm.estimate_at_round(
                    b, rnd + 2)


def test_type_view_plausible_set():
    from bloonsim.decision.optype_hooks import TypeView

    assert TypeView.of(_p()).plausible() == ("farmer", "banker", "early_rusher", "trigger_rusher", "eco_rusher",
                                             "heavy_rusher")
    assert TypeView.of(_p(farmer=0.9)).plausible() == ("farmer",)
    # the plausible types hold < 1 - floor: today's preset (eco_rusher) joins them
    assert TypeView.of(_p(farmer=0.3, banker=0.2)).plausible() == ("farmer", "banker", "eco_rusher")
    assert TypeView.of(_p(farmer=0.3), 0.6).plausible() == ("farmer", "eco_rusher")  # none above: the top type
    assert TypeView.of(_p(farmer=0.5), 0.6).plausible() == ("farmer",)
    assert len(TypeView.of(_p(farmer=0.9), 0.0).plausible()) == 6


@pytest.mark.needs_game_data
def test_live_estimate_and_checkpoint_model_read_the_view(gd):
    from bloonsim.decision.bounds import (OpponentCashModel, TypedCashModel, live_cash, live_estimate,
                                          live_regime)
    from bloonsim.decision.config import preset
    from bloonsim.decision.optype_hooks import TypeView

    _native_or_skip()
    cfg = preset("default")
    rnd, _, hb = _beliefs(gd)[-1]
    b = copy.deepcopy(hb)
    today = live_estimate(b, cfg)
    regime = live_regime(b, cfg)
    v = TypeView.of(_p(banker=0.9))
    b.type_view = v
    typed = live_estimate(b, cfg)
    assert typed == OpponentCashModel.preset("lenient").estimate(b, type_posterior=v)
    assert live_cash(b, cfg) == typed.cash and live_regime(b, cfg) == regime  # the regime string is untouched
    del b.type_view
    assert live_estimate(b, cfg) == today
    cm = OpponentCashModel.preset("lenient")
    tm = TypedCashModel(cm, v)
    assert tm.name == "lenient" and tm.reserve_cap_frac == cm.reserve_cap_frac and tm.powers == cm.powers
    assert tm.estimate_at_round(hb, rnd + 2) == cm.estimate_at_round(hb, rnd + 2, type_posterior=v)


# ------------------------------------------------------------------------------------------------------------------
# (b) the typed threat order
# ------------------------------------------------------------------------------------------------------------------

def test_family_key_mirrors_the_trainer():
    from bloonsim.decision.optype_hooks import family_key
    from bloonsim.train.optype import family_key as train_key

    for s in ("ZebraGroup+c+CeramicGroup|allout|boost", "MOABGroup|spaced", "BFBGroup|allout|boost",
              "RedGroup+r|allout", "ZebraGroup+ZebraGroup|allout"):
        assert family_key(s) == train_key(s)


@pytest.mark.needs_game_data
def test_typed_order_keeps_the_set_and_the_floor(gd):
    from bloonsim.decision.behaviour import PlanPrior
    from bloonsim.decision.counters import plan_family
    from bloonsim.decision.forkprior import floor_slots
    from bloonsim.decision.optype import TypePosterior
    from bloonsim.decision.optype_hooks import family_key
    from bloonsim.decision.vulnfinder import opponent_plans

    _native_or_skip()
    _, b, _ = _beliefs(gd)[-1]
    state = _snapshot_state(gd)
    kw = dict(cash=4000.0, income=float(b.income().hi), belief=b, spacing_options="allout,spaced:0.5",
              max_plans=12, max_variants=6, max_pairs=4, horizon_s=6.0, boost="earliest")
    base = opponent_plans(state, 0, gd, **kw)
    assert len(base) >= 6
    floor = set(floor_slots(base, "tags"))
    # a planted family table: the posterior's farmer loves the family of the last non-floor plan
    last = max(i for i in range(len(base)) if i not in floor)
    fk = family_key(plan_family(base[last]))
    tables = {"types": {"farmer": {"all": {"rushes": 1, "families": {fk: 1.0}}}}}
    post = TypePosterior(None, base_rates=_p(farmer=0.9), tables=tables)
    beh = _fixture()
    tp = beh.hooks.typed_prior(post)
    assert isinstance(tp, PlanPrior) and tp.mode == "typed" and tp.bind((1.0,) * 24) is tp
    assert tp.ctx[0] == 0.0 and tp.ctx[1] == 0.9
    typed = opponent_plans(state, 0, gd, prior=tp, **kw)
    assert sorted(p.key for p in typed) == sorted(p.key for p in base)  # the set: unchanged
    for i in floor:
        assert typed[i].key == base[i].key  # the floor slots: kept
    first_free = min(i for i in range(len(base)) if i not in floor)
    assert family_key(plan_family(typed[first_free])) == fk  # the type's family is forked first after the floor
    assert any(p.prior == 0.9 for p in typed) and typed != base
    # off: a behaviour without optype.order gives no typed prior (the threat lattice's default order)
    assert beh.with_params({"optype.order": False}).hooks.typed_prior(post) is None
    # a uniform zero table: the cheap order
    flat = beh.hooks.typed_prior(TypePosterior(None, tables={}))
    assert [p.key for p in opponent_plans(state, 0, gd, prior=flat, **kw)] == [p.key for p in base]


def _snapshot_state(gd):
    """A belief state for the threat lattice: the round-18 scenario board of ``test_spend`` (park, meta loadouts)."""
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    meta = ("Bloonchipper", "BananaFarm", "MonkeyApprentice")
    cfg = MatchConfig(map_name="park", loadouts=(Loadout(meta), Loadout(meta)), seed=1)
    sc = Scenario(config=cfg, round=18, time_into_round=0.0,
                  players=(PlayerSpec(cash=2000.0, income=600.0, lives=150),
                           PlayerSpec(cash=4000.0, income=600.0, lives=150)), natural_waves="none")
    return build_state(sc, gd)


# ------------------------------------------------------------------------------------------------------------------
# (c) s2
# ------------------------------------------------------------------------------------------------------------------

def test_s2_names_pinned_and_s1_prefix_unchanged():
    from bloonsim.decision import features as fe
    from bloonsim.decision.optype import TYPES, TypePosterior

    assert (fe.FEATURES_VERSION, fe.FEATURES_VERSION_S2, fe.F, fe.F2) == ("s1", "s2", 206, 214)
    assert fe.STATE_FEATURE_NAMES_S2[:fe.F] == fe.STATE_FEATURE_NAMES
    assert fe.S2_EXTRA_NAMES == tuple(f"optype_p_{t}" for t in TYPES) + ("optype_p_rush3", "optype_rush_cost_income")
    sha = hashlib.sha256(",".join(fe.STATE_FEATURE_NAMES_S2).encode()).hexdigest()[:16]
    assert sha == S2_NAMES_SHA, sha
    fn = _fixture().fns["optype"]
    post = TypePosterior(fn)
    tail = fe.type_extension(post)
    assert tail.dtype == np.float32 and tail.shape == (8,)
    assert np.allclose(tail[:6], 1.0 / 6.0) and tail[6] == pytest.approx(post.p_rush(3), rel=1e-6)
    assert tail[7] == pytest.approx(post.expected_rush_cost_over_income() / 4.0, rel=1e-6)
    x = np.arange(fe.F, dtype=np.float32) / 100.0
    up = fe.upgrade_s1(x, post.base, post.p_rush(3), post.expected_rush_cost_over_income())
    assert up.shape == (fe.F2,) and up.dtype == np.float32 and np.array_equal(up[fe.F:], tail)
    assert fe.downgrade_s2(up).tobytes() == x.tobytes()
    rows = np.stack([x, x * 2])
    assert fe.downgrade_s2(fe.upgrade_s1(rows, post.base)).tobytes() == rows.tobytes()
    with pytest.raises(ValueError):
        fe.upgrade_s1(x[:-1], post.base)


#: s1 + the s2 tail's names; a change is a new FEATURES_VERSION_S2
S2_NAMES_SHA = "6395e7c4962bf3e8"


# ------------------------------------------------------------------------------------------------------------------
# (d) the typed compute
# ------------------------------------------------------------------------------------------------------------------

def _spend_setup(gd, rnd, cash, behaviour):
    from bloonsim.decision.config import preset
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.match.match import match_info
    from bloonsim.match.observation import build_observation
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state
    from bloonsim.match.config import Loadout, MatchConfig

    meta = ("Bloonchipper", "BananaFarm", "MonkeyApprentice")
    cfg = MatchConfig(map_name="park", loadouts=(Loadout(meta), Loadout(meta)), seed=1)
    sc = Scenario(config=cfg, round=rnd, time_into_round=0.0,
                  players=(PlayerSpec(cash=cash, income=300.0, lives=150),
                           PlayerSpec(cash=500.0, income=300.0, lives=150)), natural_waves="none")
    ms = build_state(sc, gd)
    p = SearchPlayer(preset("default"), gd=gd, behaviour=behaviour)
    p.reset(match_info(ms, gd, 0))
    p.model = None
    obs = build_observation(ms, gd, 0, ms.config.visibility[0], ms.tick)
    return p, ms, obs


def _fake_curve(monkeypatch, seen):
    import bloonsim.decision.killfinder as kf

    def fake(state, side, plans, budget=None, **kw):
        seen.append((list(plans), kw.get("attacker_cash"), budget))
        pv = kf.PlanVerdict(plan=plans[0], verdict="kill", robust=True, lives_taken=150)
        return kf.KillResult(verdict="kill", best=pv, evaluated=[pv], tick=int(state.tick), side=side, lives=150,
                             forks=3, plans_total=len(plans))

    monkeypatch.setattr(kf, "find_kill", fake)


@pytest.mark.needs_game_data
@pytest.mark.parametrize("p_farmer,levels", [(0.9, 4), (0.5, 2)])
def test_typed_compute_only_above_the_act_floor(gd, monkeypatch, p_farmer, levels):
    from bloonsim.decision.forkpool import CycleBudget
    from bloonsim.decision.killfinder import KillGate
    from bloonsim.decision.optype import TypePosterior

    _native_or_skip()
    p, ms, obs = _spend_setup(gd, 18, 300.0, _fixture())
    assert p.optype is not None and p._optype_tracker is not None  # optype.enabled: the posterior exists
    p.optype = TypePosterior(None, base_rates=_p(farmer=p_farmer))
    p._threat_status = "safe"
    p._cycle = CycleBudget()
    p._kill_gate = KillGate(0.25)
    seen: list = []
    _fake_curve(monkeypatch, seen)
    cash, income = 300.0, float(obs.me.income)
    p._kill_curve_step(obs, ms, cash)
    rec = p.kill_curve[-1]
    assert [lv["payouts"] for lv in rec["levels"]] == list(range(1, levels + 1))
    _, attacker, _ = seen[0]
    assert attacker == pytest.approx(cash + levels * income)
    # the kill think's grant and period
    inp = p._prep_kill_query(obs, ms, cash)
    forks = p.scfg.kill_finder_forks * (2 if levels == 4 else 1)
    assert inp.budget.forks == forks and p._optype_grant["forks"] == forks
    assert p._kill_period_s() == pytest.approx(p.scfg.kill_period_s * (0.5 if levels == 4 else 1.0))
    row = p._optype_record()
    if levels == 4:
        assert rec["optype"]["type"] == "farmer" and row["overrides"] == {
            "type": "farmer", "kill_save_payouts": 4.0, "kill_finder_forks_mult": 2.0, "kill_period_s_mult": 0.5}
    else:
        assert "optype" not in rec and row["overrides"] == {}
    assert row["kill_grant"]["forks"] == forks and abs(sum(row["p"]) - 1.0) < 1e-3


def test_compute_overrides_only_add_compute():
    from bloonsim.decision.optype_hooks import DEFAULT_COMPUTE, compute_overrides, compute_table

    assert compute_table(True, None) == DEFAULT_COMPUTE and compute_table(False, {"farmer": {}}) == {}
    assert compute_overrides(DEFAULT_COMPUTE, _p(farmer=0.59)) == (None, {})
    assert compute_overrides(DEFAULT_COMPUTE, _p(banker=0.7)) == ("banker", {"kill_save_payouts": 3.0})
    assert compute_overrides(DEFAULT_COMPUTE, _p(heavy_rusher=0.9)) == (None, {})
    t, o = compute_overrides({"farmer": {"kill_finder_forks_mult": 0.5, "kill_period_s_mult": 3.0}},
                             _p(farmer=0.9))
    assert o == {"kill_finder_forks_mult": 1.0, "kill_period_s_mult": 1.0}  # never fewer forks, never slower
    with pytest.raises(ValueError):
        compute_table(None, {"farmr": {"kill_save_payouts": 4}})


# ------------------------------------------------------------------------------------------------------------------
# the posterior in play: a headless position, the decision log
# ------------------------------------------------------------------------------------------------------------------

def _rd():
    spec = importlib.util.spec_from_file_location("replay_decisions_oh", ROOT / "tools" / "replay_decisions.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def typed_b3(gd):
    """``b3:base`` played with the planted behaviour (records) and with the default (records)."""
    rd = _rd()
    return rd.record("b3:base", gd, behaviour=str(FIXTURE)), rd.record("b3:base", gd)


@pytest.mark.needs_game_data
def test_headless_position_feeds_the_tracker_and_logs_the_posterior(typed_b3):
    _native_or_skip()
    typed, default = typed_b3
    decs = [r for r in typed if r.get("type") == "decision"]
    assert decs and all("optype" not in r for r in default if r.get("type") == "decision")
    rows = [r["optype"] for r in decs if r.get("optype")]
    assert rows, "every decision record of an optype behaviour carries the group"
    assert max(r["updates"] for r in rows) >= 1  # the threat thinks updated the posterior
    for r in rows:
        assert len(r["p"]) == 6 and abs(sum(r["p"]) - 1.0) < 1e-3 and r["floor_types"]
        assert r["consumers"] == {"bounds": True, "order": True, "features": False}
        assert r["model_hash"] and set(r) >= {"type", "overrides", "kill_grant", "cash"}
    # the typed estimate is in the group whenever the view exists: typed <= the worst case, >= 0
    cashes = [r["cash"] for r in rows if r["cash"]]
    assert cashes and all(c["typed"] >= 0.0 and c["untyped"] >= 0.0 for c in cashes)


@pytest.mark.needs_game_data
def test_order_only_changes_no_verdict_before_divergence(gd, tmp_path):
    """The typed order alone (bounds and compute off) reorders the threat lattice's forks on the three B3 boards:
    every verdict both plays judged before they diverge is equal (``replay_decisions.compare_behaviours``)."""
    from bloonsim.train.behaviours import write_behaviour

    _native_or_skip()
    rd = _rd()
    path = write_behaviour("optype_order_only", base=str(FIXTURE), out_dir=tmp_path,
                           overrides={"optype.bounds": False, "optype.compute": False},
                           doc="test: the typed order alone")
    cmp = rd.compare_behaviours("default", str(path), ["b3:base", "b3:farms", "b3:rhs"], gd)
    assert cmp["counts"]["verdicts"] == 0, rd.format_comparison(cmp)  # the verdicts before the plays diverge
    assert cmp["hashes"]["a"] != cmp["hashes"]["b"]
    assert cmp["counts"]["fork_order"] > 0, rd.format_comparison(cmp)  # the typed order did reorder the forks


# ------------------------------------------------------------------------------------------------------------------
# tools/optype_audit.py
# ------------------------------------------------------------------------------------------------------------------

def _audit():
    spec = importlib.util.spec_from_file_location("optype_audit", ROOT / "tools" / "optype_audit.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _dec(rnd, cash, income, emitted=(), ot=None):
    r = {"type": "decision", "state": {"round": rnd, "me": {"cash": cash, "income": income}},
         "choices": {"emitted": [dict(kind=k, key=key, cost=c) for k, key, c in emitted]}}
    if ot is not None:
        r["optype"] = {"type": ot}
    return r


def test_optype_audit_on_a_planted_log(tmp_path, capsys):
    audit = _audit()
    logs = tmp_path / "logs"
    logs.mkdir()
    games = {  # (index, arm tag) -> records
        (0, ""): [_dec(10, 500, 200, [("fix", "fix:new:Bloonchi", 300.0), ("eco_send", "eco:x", 50.0)]),
                  _dec(12, 600, 250, [("line_step", "line:3", 500.0)]),
                  _dec(13, 1000, 300), _dec(15, 800, 300, [("reaction", "buy:Tack", 200.0)]),
                  _dec(20, 900, 350, [("send_plan", "kill:1xMOAB", 1500.0)]), _dec(22, 2000, 400)],
        (0, "v1"): [_dec(8, 400, 200, [("fix", "fix:new:Bloonchi", 100.0)], "farmer"),
                    _dec(13, 2000, 400, ot="farmer"), _dec(18, 900, 400, [("build", "build:x", 50.0)], "banker"),
                    _dec(22, 3000, 500, [("send_plan", "kill:2xBFB", 3000.0)], "farmer")],
        (1, ""): [_dec(13, 100, 100, [("fix", "fix:a", 400.0)]), _dec(22, 100, 100)],
        (1, "v1"): [_dec(13, 300, 100, [("fix", "fix:a", 200.0)], "banker"), _dec(22, 500, 100, ot="banker")],
    }
    for (i, tag), recs in games.items():
        name = f"g{i}_park_bot0" + (f"_{tag}" if tag else "")
        (logs / f"{name}.decisions.jsonl").write_text("".join(json.dumps(r) + "\n" for r in recs))
    rec = [{"index": 0, "map": "park", "bot_side": 0, "opponent": "greedy_farm", "score": 1.0, "reason": "lives"},
           {"index": 1, "map": "park", "bot_side": 0, "opponent": "greedy_farm", "score": 1.0, "reason": "lives"}]
    summary = {"config": {"bot": "search", "opponent": "mixture:s5"}, "records": rec,
               "ablations": [{"flag": "behaviour=t1", "records": [dict(r) for r in rec]}]}
    out = audit.audit(summary, logs, seed=1, boot=200)
    g0 = out["arms"]["base"]["games"][0]
    assert (g0["spend_r13"], g0["spend_r18"], g0["spend_r22"]) == (300.0, 500.0, 500.0)
    assert g0["eco_r13"] == 1000 + 20 * 300 and g0["eco_r22"] == 2000 + 20 * 400 and g0["kills"] == 1
    v0 = out["arms"]["v1:behaviour=t1"]["games"][0]
    assert (v0["spend_r13"], v0["spend_r18"], v0["spend_r22"]) == (100.0, 150.0, 150.0)
    assert (v0["type_r8"], v0["type_r13"], v0["type_r18"]) == ("farmer", "farmer", "banker") and v0["label"] == "farmer"
    assert v0["type_ok_r13"] is True and v0["type_ok_r18"] is False
    pa = out["arms"]["v1:behaviour=t1"]["paired"]["all"]
    # spend r18: game 0 150 - 500, game 1 200 - 400: mean -275; eco r13: 10000 - 7000 and 2300 - 2100: mean 1600
    assert pa["games"] == 2 and pa["spend_r18"]["mean"] == -275.0 and pa["eco_r13"]["mean"] == 1600.0
    assert pa["spend_r18"]["lo"] <= -275.0 <= pa["spend_r18"]["hi"] and pa["kills"]["mean"] == 0.0
    assert out["arms"]["v1:behaviour=t1"]["paired"]["type:farmer"]["games"] == 2
    assert pa["type_acc_r13"] == 0.5 and pa["held_deaths"] == {"base": 0, "variant": 0}
    assert audit.audit(summary, logs, seed=1, boot=200) == out  # deterministic
    md = tmp_path / "a.md"
    assert audit.main(["--eval", str(_write(tmp_path / "e.json", summary)), "--logs", str(logs), "--out", str(md),
                       "--boot", "200"]) == 0
    assert "spend r18" in md.read_text() and json.loads(md.with_suffix(".json").read_text())["schema"] == 1
    capsys.readouterr()


def _write(path, obj):
    path.write_text(json.dumps(obj))
    return path


def _native_or_skip():
    from bloonsim import fast

    if fast.extension_problem() is not None:
        pytest.skip("C++ extension not built")


del replace
