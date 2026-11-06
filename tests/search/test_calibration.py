"""Calibration tables (bloonsim.search.calibration, SPEC §2.4) on a toy set of calib rows: the fit, the lookup
(monotone in L and in the fork leak, pooled fallback for a thin cell, intervals, bias) and the JSON round trip."""

from __future__ import annotations

import json

import pytest

from bloonsim.search import calibration as CAL


def _rows() -> list[dict]:
    """A deterministic toy set: in round band 11-15 Lead rushes the kill fork over-kills by about 10 lives; natural
    rounds leak nothing; one thin cell (band 1-5 Rainbow, 3 samples)."""
    rows = []
    k = 0
    for m in range(40):
        for j in range(3):
            fork = (m * 7 + j * 13) % 60
            real = max(0, fork - 10 + (m + j) % 5 - 2)
            rows.append({"type": "calib", "match_id": f"M{m:03d}", "kind": "rush", "id": f"rush{j:02d}",
                         "round": 13, "family": "Lead", "fork_kill": fork, "fork_survive": real, "real": real,
                         "fidelity_ok": True})
            k += 1
        rows.append({"type": "calib", "match_id": f"M{m:03d}", "kind": "natural", "id": f"natural05p{m % 2}",
                     "round": 5, "family": "natural", "fork_kill": 0, "fork_survive": 0, "real": 0,
                     "fidelity_ok": True})
    for j in range(3):
        rows.append({"type": "calib", "match_id": "THIN", "kind": "rush", "id": f"rush9{j}", "round": 3,
                     "family": "Rainbow", "fork_kill": 50, "fork_survive": 50, "real": 0, "fidelity_ok": True})
    rows.append({"type": "calib", "match_id": "LOW", "kind": "rush", "id": "rush99", "round": 13, "family": "Lead",
                 "fork_kill": 100, "fork_survive": 100, "real": 0, "fidelity_ok": False})  # low fidelity: left out
    return rows


@pytest.fixture(scope="module")
def calib():
    return CAL.Calibration(CAL.fit(_rows(), manifest_sha="toy"))


def test_document_schema(calib):
    d = calib.doc
    assert d["schema"] == CAL.SCHEMA and d["positions_version"] == 6 and d["manifest_sha"] == "toy"
    assert d["n_rushes"] == 40 * 3 + 3 + 1 and d["n_low_fidelity"] == 1
    c = d["cells"]["kill|11-15|Lead"]
    assert c["n"] == 120 and c["bins"] == list(CAL.FORK_BINS)
    assert set(c["p_ge"]) == {str(L) for L in CAL.L_GRID}
    assert all(len(v) == len(CAL.FORK_BINS) for v in c["p_ge"].values())
    assert 8.0 <= c["bias"] <= 12.0  # the toy over-kill
    assert c["cover80"] is not None and 0.0 <= c["cover80"] <= 1.0


def test_lookup_monotone_in_L_and_fork_leak(calib):
    for side in CAL.SIDES:
        for fork in (0, 2, 5, 10, 20, 40, 80, 150):
            ps = [calib.p_real_ge(side, 13, "Lead", fork, L) for L in range(0, 152, 3)]
            assert all(a >= b - 1e-12 for a, b in zip(ps, ps[1:]))
        for L in (1, 5, 20, 50):
            ps = [calib.p_real_ge(side, 13, "Lead", f, L) for f in range(0, 160, 4)]
            assert all(a <= b + 1e-12 for a, b in zip(ps, ps[1:]))
    assert calib.p_real_ge("kill", 13, "Lead", 0, 0) == 1.0


def test_lookup_reads_the_overkill(calib):
    # a fork that took 45 lives in band 11-15 Lead: the real leak is about 35 (the toy's -10 bias)
    lo, hi = calib.interval("kill", 13, "Lead", 45)
    assert lo <= 35 <= hi and hi < 60
    assert calib.p_real_ge("kill", 13, "Lead", 45, 50) < 0.5
    assert calib.bias("kill", 13, "Lead") > 5
    info = CAL.lookup(calib, "kill", 13, "Lead", 45)
    assert info["cell"] == "kill|11-15|Lead" and info["n"] == 120 and info["q10"] == lo


def test_thin_cell_reads_the_pooled_row(calib):
    thin = calib.doc["cells"]["kill|1-5|Rainbow"]
    assert thin["n"] == 3 < CAL.MIN_CELL
    assert calib.cell("kill", 3, "Rainbow") is calib.doc["pooled"]["kill"]
    assert calib.cell("kill", 5, "natural") is calib.doc["cells"]["kill|1-5|natural"]  # n 40
    # a family never seen: the pooled row too
    assert calib.cell("survive", 27, "Ceramic") is calib.doc["pooled"]["survive"]
    with pytest.raises(ValueError):
        calib.cell("other", 3, "Lead")


def test_natural_rounds_predict_no_leak(calib):
    assert calib.p_real_ge("survive", 5, "natural", 0, 1) == 0.0
    assert calib.interval("kill", 5, None, 0) == (0, 0)


def test_fit_calibration_writes_json_and_report(tmp_path):
    out = tmp_path / "calibration.json"
    doc = CAL.fit_calibration(tmp_path, _rows(), out=out, report=tmp_path / "report.md")
    loaded = CAL.Calibration.load(out)
    assert loaded.doc == json.loads(json.dumps(doc))
    md = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert "kill" in md and "survive" in md and "cover80" in md
    with pytest.raises(ValueError):
        CAL.Calibration({"schema": "nope"})
