"""The pro income curve (``decision/income_curve.json``; ``docs/decision/ECO_INCOME_TARGET_2026-11-01.md``): the
checked-in table, the flat tail, the builder."""

from __future__ import annotations

import numpy as np
import pytest


def _curve():
    from bloonsim.decision.income_curve import load_income_curve

    return load_income_curve()


def _by_round():
    return {int(r["round"]): r for r in _curve()["rounds"]}


# ------------------------------------------------------------------------------------------------- the curve file

def test_checked_in_curve_matches_the_design_table():
    from bloonsim.decision.income_curve import eco_send

    c = _curve()
    by = _by_round()
    assert sorted(by) == list(range(1, 31))
    assert [round(by[r]["p50"]) for r in (5, 10, 15, 20)] == [276, 394, 531, 824]
    assert by[1]["n"] == 639 and c["meta"]["matches"] == 320
    # the n >= 200 rule: round 21 has 244 slots alive, round 22 198, so the curve is flat from round 22
    assert c["meta"]["min_slots"] == 200 and c["meta"]["flat_from_round"] == 22
    assert by[21]["n"] >= 200 > by[22]["n"]
    assert [eco_send(c, r) for r in (2, 8, 15)] == ["RedGroup1", "YellowGroup1", "PinkGroup1"]
    assert c["meta"]["dataset"]["manifest_sha256"]
    for row in c["rounds"]:
        qs = [row[k] for k in ("p10", "p25", "p50", "p75", "p90")]
        assert qs == sorted(qs)


def test_target_income_is_flat_from_the_cut_off_round():
    from bloonsim.decision.income_curve import target_income

    c = _curve()
    by = _by_round()
    flat = int(c["meta"]["flat_from_round"])
    for r in (flat, flat + 1, 23, 30, 45):
        assert target_income(c, "p50", r) == pytest.approx(by[flat - 1]["p50"])
    assert target_income(c, "p25", 10) == pytest.approx(by[10]["p25"])
    assert target_income(c, "p75", 0) == pytest.approx(by[1]["p75"])
    with pytest.raises(ValueError):
        target_income(c, "p40", 5)


def test_builder_quantiles_alive_slots_and_modal_send():
    """Synthetic records: the sample at or before the round's start tick, a dead slot and a record without the
    round left out, numpy-linear quantiles, the modal send per round, the flat round from ``min_slots``."""
    from bloonsim.decision.income_curve import build_income_curve, eco_send, target_income

    recs = [
        {"rounds": [{"round": 1, "start": [100, 100]}, {"round": 2, "start": [200, 200]}],
         "series": {"0": [[50, 0, 250, 150], [150, 0, 260, 150], [250, 0, 300, 150]],
                    "1": [[50, 0, 250, 150], [150, 0, 280, 0]]},
         "sends": [{"r": 1, "bloonset": "RedGroup1"}, {"r": 1, "bloonset": "RedGroup1"},
                   {"r": 1, "bloonset": "BlueGroup1"}, {"r": 2, "bloonset": "BlueGroup1"}]},
        {"rounds": [{"round": 1, "start": [100, 100]}],
         "series": {"0": [[120, 0, 999, 150]], "1": [[0, 0, 270, 150]]}, "sends": []},
    ]
    c = build_income_curve(recs, min_slots=2, rounds=2, dataset={"dir": "x"})
    r1, r2 = c["rounds"]
    assert r1["n"] == 3 and r2["n"] == 1
    for q, k in ((0.1, "p10"), (0.25, "p25"), (0.5, "p50"), (0.75, "p75"), (0.9, "p90")):
        assert r1[k] == pytest.approx(float(np.quantile([250.0, 250.0, 270.0], q)), abs=0.005)
    assert r2["p50"] == 260.0
    assert c["meta"]["flat_from_round"] == 2 and c["meta"]["slots"] == 4 and c["meta"]["matches"] == 2
    assert target_income(c, "p50", 2) == r1["p50"]
    assert eco_send(c, 1) == "RedGroup1" and r1["eco_send_share"] == pytest.approx(2 / 3, abs=1e-4)
    assert eco_send(c, 2) == "BlueGroup1"
