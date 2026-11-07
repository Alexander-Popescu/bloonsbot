"""pro.json's ``power_policy.eco_stream_max_rbe`` is the pure-eco p95 window RBE of ``eco_stream.json`` rounded to 10
(``tools/eco_stream_stats.py``), and the stats file holds what the knob note claims."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATS = ROOT / "bloonsim" / "decision" / "eco_stream.json"
PRO = ROOT / "bloonsim" / "decision" / "behaviours" / "pro.json"


def _stats() -> dict:
    return json.loads(STATS.read_text(encoding="utf-8"))


def test_knob_is_pure_eco_p95_rounded_to_10():
    s = _stats()
    knob = json.loads(PRO.read_text(encoding="utf-8"))["power_policy"]["eco_stream_max_rbe"]
    assert knob == int(round(s["pure_eco"]["p95"] / 10.0)) * 10 or knob == int((s["pure_eco"]["p95"] + 5) // 10 * 10)
    assert abs(knob - s["pure_eco"]["p95"]) <= 5


def test_stats_shape():
    s = _stats()
    assert s["window_ticks"] == 480
    assert s["matches"] > 0 and s["pure_eco"]["n"] > 0 and s["other"]["n"] > 0
    for g in ("pure_eco", "other"):
        q = s[g]
        assert q["p50"] <= q["p90"] <= q["p95"] <= q["p99"] <= q["max"]
    assert "method" in s
