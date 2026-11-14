"""[T8] The proofs over the lab tables (``tools/proof.py`` ``tables-kill-truth`` / ``tables-safety-truth`` /
``tables-calibration``) and the labs' own calibration tables (``bloonsim/lab/calibration_tables.py``,
``lab_calibration/1``).

Pure parts (no game data): the calibration curve sums to its sample, the fit's fallback to the band's / the pooled
cell under 20 rushes, the adapter's probabilities stay in [0, 1], the tuple family maps to its dominant family, the
rescoring rules of ``OffenceLab.row_from``. With game data: three synthetic rushes on a scenario board (r13, his
light defence), forked through the real OffenceLab / DefenceLab paths (``kill_point`` / ``survive_point``), then every
report function on them."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "_test_proof_tables", Path(__file__).resolve().parents[2] / "tools" / "proof.py")
P = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(P)


# ------------------------------------------------------------------------------------------------------------------
# pure parts
# ------------------------------------------------------------------------------------------------------------------

def test_curve_sums_to_the_sample_and_pr():
    preds = [0.0, 0.05, 0.12, 0.33, 0.5, 0.5, 0.71, 0.99, 1.0, 0.95]
    labels = [False, False, True, False, True, False, True, True, True, False]
    cv = P.curve(preds, labels)
    assert len(cv) == 10 and sum(c["n"] for c in cv) == len(preds)
    assert cv[-1]["n"] == 3 and cv[-1]["real"] == pytest.approx(2 / 3, abs=1e-3)
    d = P.pr_at(preds, labels, 0.5)
    assert (d["tp"], d["fp"], d["fn"]) == (4, 2, 1)
    assert d["precision"] == pytest.approx(4 / 6, abs=1e-3) and d["recall"] == pytest.approx(0.8)


def test_real_family_maps_tuples_and_aliases():
    from bloonsim.lab.calibration_tables import real_family

    assert real_family("MOAB") == "Blimp" and real_family("YP") == "YP" and real_family(None) is None
    assert real_family((("GroupYellow+r", "SpacedZebra"), (0.25, 0.75), "allout", "none")) == "BWZ"
    assert real_family((("BFBGroup1",), (1.0,), "recorded", "none")) == "Blimp"
    assert real_family((("SpacedRed", "SpacedBlue"), (0.7,), "human", "exit")) == "RBG"
    assert real_family(()) is None and real_family(("recorded",)) is None


def _kill_row(mid, rid, rnd, fam, died, excesses):
    w = 1.0 / len(excesses)
    return {"match_id": mid, "id": rid, "round": rnd, "family": fam, "died": died,
            "branches": [{"key": f"b{i}", "weight": w, "weight_norm": w, "excess": ex, "error": ""}
                         for i, ex in enumerate(excesses)]}


def _synthetic_fit():
    from bloonsim.lab.calibration_tables import fit_tables

    ks, ss = [], []
    for i in range(30):  # r13 YP: 30 rushes (an own cell); every third kills
        died = i % 3 == 0
        ks.append(_kill_row(f"M{i % 7}", f"y{i}", 13, "YP", died, [30, 5, -15] if died else [-30, -15, 5]))
        ss.append({"match_id": f"M{i % 7}", "id": f"y{i}", "round": 13, "family": "YP", "fork": 10 + i, "real": i})
    for i in range(6):  # r13 BWZ: 6 rushes, below 20: the band's pooled cell
        ks.append(_kill_row(f"M{i}", f"z{i}", 12, "BWZ", True, [60, 60, 60]))
        ss.append({"match_id": f"M{i}", "id": f"z{i}", "round": 12, "family": "BWZ", "fork": 50, "real": 50})
    for i in range(4):  # r3: 4 rushes, the band itself below 20: the pooled row
        ks.append(_kill_row(f"M{i}", f"r{i}", 3, "RBG", False, [-50, -50]))
        ss.append({"match_id": f"M{i}", "id": f"r{i}", "round": 3, "family": "RBG", "fork": 0, "real": 0})
    return fit_tables(ks, ss, packaged=None)


def test_fit_falls_back_to_the_band_and_the_pooled_cell():
    from bloonsim.lab.calibration_tables import SCHEMA, LabCalibration
    from bloonsim.search.calibration import excess_bin

    doc = _synthetic_fit()
    assert doc["schema"] == SCHEMA and doc["n_kill_rushes"] == 40
    ex = doc["kill"]["excess"]
    assert ex["cells"]["11-15|YP"]["fallback"] is None and ex["cells"]["11-15|YP"]["n"] == 30
    assert ex["cells"]["11-15|BWZ"]["fallback"] == "band" and ex["cells"]["11-15|BWZ"]["n"] == 6
    assert ex["bands"]["1-5"]["fallback"] == "pooled" and ex["cells"]["1-5|RBG"]["fallback"] == "pooled"
    assert doc["fallbacks"]["kill.excess|11-15|BWZ"] == "band"
    assert doc["fallbacks"]["survive|11-15|BWZ"] == "band" and doc["fallbacks"]["survive|1-5"] == "pooled"
    cal = LabCalibration(doc)
    # BWZ at r12 reads the r11-15 band row, not its own (all-kill) cell; RBG at r3 the pooled row
    band = ex["bands"]["11-15"]["p"]
    assert cal.p_kill(12, 60, family="BWZ") == pytest.approx(band[excess_bin(60)])
    assert cal.kill_row_name("excess", 12, "BWZ") == "11-15" and cal.kill_row_name("excess", 13, "YP") == "11-15|YP"
    assert cal.kill_row_name("excess", 3, "RBG") == "pooled"
    assert cal.p_kill(3, -50, family="RBG") == pytest.approx(ex["pooled"]["p"][excess_bin(-50)])
    assert cal.survive_cell_name(12, "BWZ") == "survive|11-15" and cal.survive_cell_name(13, "YP") == \
        "survive|11-15|YP"
    assert cal.survive_cell_name(3, "RBG") == "survive"
    # the tuple family (what search.evaluate passes) reads the dominant family's cell in the lab table
    assert cal.survive_cell_name(13, (("GroupYellow",), (1.0,), "recorded", "none")) == "survive|11-15|YP"


def test_adapter_probabilities_in_unit_interval(tmp_path):
    from bloonsim.lab.calibration_tables import LabCalibration
    from bloonsim.lab.common import calibrated_kill, lab_calibration

    path = tmp_path / "calibration_tables.json"
    path.write_text(json.dumps(_synthetic_fit()), encoding="utf-8")
    cal = lab_calibration(path)
    assert isinstance(cal, LabCalibration) and not cal.identity
    for rnd in (1, 4, 9, 13, 18, 25, 40):
        for fam in ("RBG", "YP", "BWZ", "Blimp", "MOAB", None):
            for ex in (-200, -41, -15, -1, 0, 5, 30, 80, 5000):
                p = cal.p_kill(rnd, ex, his_lives=100, family=fam, defender_family="Bloonchipper")
                assert 0.0 <= p <= 1.0
                assert 0.0 <= calibrated_kill(cal, rnd, ex, family=fam)[0] <= 1.0
            for f in (0.0, 0.05, 0.5, 0.95, 1.0):
                assert 0.0 <= cal.p_kill_rush(rnd, f, fam) <= 1.0
            for leak in (0, 3, 30, 150):
                for need in (1, 20, 150):
                    assert 0.0 <= cal.p_real_ge("survive", rnd, fam, leak, need) <= 1.0
        pa = cal.p_kill_all(rnd, 12)
        assert pa is None or 0.0 <= pa <= 1.0
    missing = lab_calibration(tmp_path / "absent.json")
    assert missing.identity and missing.p_kill(13, 0) == 1.0 and missing.p_kill(13, -1) == 0.0


def test_rescore_kill_follows_the_lab_rules():
    from bloonsim.search.calibration import Calibration

    ident = Calibration(None)
    brs = [{"key": "a", "weight": 0.45, "weight_norm": 0.5, "excess": 10, "his_lives_lost": 100, "error": ""},
           {"key": "b", "weight": 0.45, "weight_norm": 0.5, "excess": -20, "his_lives_lost": 80, "error": ""},
           {"key": "none", "weight": 0.0, "weight_norm": 0.0, "excess": 50, "his_lives_lost": 100, "error": ""}]
    k = {"branches": brs, "round": 13, "his_lives": 100, "dfam": None, "hold_lost": 0}
    assert P.rescore_kill(k, ident, "YP") == (pytest.approx(0.5), pytest.approx(0.0))
    # no weighted branch drains a life beyond the hold: 0
    assert P.rescore_kill(dict(k, hold_lost=100), ident, "YP") == (0.0, 0.0)
    # every weighted branch kills: the kill_all row (the packaged table has one)
    pk = Calibration.load()
    brs2 = [dict(b, excess=12) for b in brs]
    got = P.rescore_kill(dict(k, branches=brs2), pk, "YP")
    want = pk.p_kill_all(13, 12, None)
    assert want is not None and got == (pytest.approx(want), pytest.approx(want))


# ------------------------------------------------------------------------------------------------------------------
# with game data: three synthetic rushes through the real lab paths, then the reports
# ------------------------------------------------------------------------------------------------------------------

US = ("BananaFarm", "DartMonkey", "TackTower")


def _state(gd, towers=((), ())):
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    cfg = MatchConfig(map_name="park", loadouts=(Loadout(US), Loadout(US)), seed=3)
    sc = Scenario(config=cfg, round=13, time_into_round=0.0,
                  players=(PlayerSpec(cash=4050.0, income=500.0, lives=150, towers=tuple(towers[0])),
                           PlayerSpec(cash=400.0, income=500.0, lives=150, towers=tuple(towers[1]))),
                  natural_waves="none")
    return build_state(sc, gd)


def _board(gd):
    from bloonsim.lab import answers as A
    from bloonsim.maps_ai.placement import best_spot, pro_spot
    from bloonsim.match.scenario import TowerSpec

    placed: list = []
    for typ, seq in (("DartMonkey", (0, 0, 1, 1)), ("TackTower", (0, 0, 1, 1))):
        env = A._spot_env(_state(gd, ((), tuple(placed))), 1, gd, US)
        p = pro_spot(env, typ) or best_spot(env, typ)
        assert p is not None, typ
        placed.append(TowerSpec(typ, float(p[0]), float(p[1]), upgrade_seq=seq))
    return _state(gd, ((), tuple(placed)))


_ROWS: dict = {}


def _synthetic_results(gd):
    """Three of our enumerated rushes at his light defence (the full-cash dump, a half dump, the cheapest plain
    rush), each forked by ``kill_point`` (attacker 0) and ``survive_point`` (defender 1), labelled by hand."""
    if _ROWS:
        return _ROWS["results"]
    from bloonsim.lab.calibration_tables import real_family
    from bloonsim.opponent.belief import Belief
    from bloonsim.opponent.types import load_types
    from bloonsim.rush.enumerate import enumerate_rushes, funding_from_state
    from bloonsim.search.calibration import Calibration

    st = _board(gd)
    specs = [s for s in enumerate_rushes(st, 0, gd, funding_from_state(st, 0, gd)) if s.funding_tier == "L0"
             and s.boost == "none" and not s.bait and s.spacing == "allout"]
    assert specs
    full = max(specs, key=lambda s: (s.cost, s.key))
    half = min((s for s in specs if s.fraction == 0.5), key=lambda s: abs(s.cost - full.cost / 2), default=full)
    cheap = min(specs, key=lambda s: (s.cost, s.key))
    calib = Calibration.load()
    rows = []
    for i, (s, died, real) in enumerate(((full, True, 150), (half, False, 40), (cheap, False, 0))):
        fam = real_family(s.family) or "RBG"
        end = int(st.tick) + 1800
        k = P.kill_point(st, gd, 0, s.plan, fam, end, Belief(load_types()), calib)
        sv = P.survive_point(st, gd, 1, s.plan, fam, end, calib)
        rows.append({"id": f"syn{i}", "tick": int(st.tick), "end_tick": end, "round": 13, "family": fam,
                     "died": died, "real": real, "fork_kill": k["branches"][-1]["his_lives_lost"],
                     "fork_survive": real, "attacker": 0, "defender": 1, "kill": k, "survive": sv})
    _ROWS["results"] = [{"match_id": "SYNTH", "rows": rows, "error": "", "points": 3, "skipped": 0}]
    return _ROWS["results"]


def _meta():
    return {"started": "test", "line": "synthetic", "wall_s": 0.0, "sampling": "synthetic", "skipped": 0,
            "reading": None}


@pytest.mark.needs_game_data
def test_kill_and_survive_points_read_the_lab_rows(gd):
    rows = _synthetic_results(gd)[0]["rows"]
    for r in rows:
        k, s = r["kill"], r["survive"]
        keys = [b["key"] for b in k["branches"]]
        assert "instant" in keys and "none" in keys and sum(x.startswith("type:") for x in keys) >= 3
        assert 0.0 <= k["p_kill_worst"] <= k["p_kill"] <= 1.0 and k["hold_known"]
        assert k["his_lives"] == 150 and k["round"] == 13 and k["sch_errors"] == 0
        assert s["fork_lost"] is not None and 0 <= s["fork_lost"] <= 150 and s["lives0"] == 150
        assert 0.0 <= s["lab_p_death"] <= 1.0 and s["need"] >= 1
        assert 0.0 <= k["e_his_lives_lost"] <= k["his_lives"]
        assert max(b["his_lives_lost"] for b in k["branches"] if not b["error"]) <= k["his_lives"]
    # the rows are the recorded sends at their own price: the dearest spec first, the cheapest last
    assert rows[0]["kill"]["cost"] >= rows[2]["kill"]["cost"]


@pytest.mark.needs_game_data
def test_reports_on_synthetic_rushes(gd, tmp_path):
    results = _synthetic_results(gd)
    calibs = P.table_calibs(with_lab=False)
    md, doc, _ok = P.report_tables_kill(results, _meta(), calibs)
    assert doc["n"] == 3 and doc["positives"] == 1 and doc["rescore_mismatch"] == 0
    for name in ("packaged", "packaged:worst", "identity", "identity:worst", "raw", "frozen"):
        m = doc["metrics"][name]
        assert [d["t"] for d in m["pr"]] == list(P.THRESHOLDS)
        assert len(m["curve"]) == 10 and sum(c["n"] for c in m["curve"]) == 3
    assert {"instant"} <= set(doc["branch_agreement"]) and len(doc["summary"]) <= 10
    assert md.startswith("# Proof 2 over tables") and "## Results" in md
    md, sdoc, _ok = P.report_tables_safety(results, _meta(), calibs)
    assert sdoc["n"] == 3 and sdoc["deaths"] == 1 and sdoc["rescore_mismatch"] == 0
    for name in ("packaged/evaluate", "packaged/send_model", "identity/send_model", "frozen", "oracle"):
        m = sdoc["metrics"][name]
        assert m["survived"] == 2 and m["died"] == 1 and sum(c["n"] for c in m["curve"]) == 3
        assert m["survived_pass"] <= 2 and m["died_flagged"] <= 1
    assert len(sdoc["summary"]) <= 10
    path = tmp_path / "calibration_tables.json"
    md, cdoc, _ok = P.report_tables_calibration(results, _meta(), fit=True, path=path)
    assert path.is_file() and cdoc["table"]["n_kill"] == 3 and cdoc["table"]["n_survive"] == 3
    with_lab = dict(calibs, lab=P.table_calibs(path)["lab"])
    _md, doc2, _ok = P.report_tables_kill(results, _meta(), with_lab)
    assert {"lab", "lab:worst", "lab:rush"} <= set(doc2["metrics"])
    assert all(0.0 <= p <= 1.0 for c in doc2["metrics"]["lab"]["curve"] for p in [c["mean_pred"] or 0.0])
    assert doc2["overlap_with_fit"] == 1
