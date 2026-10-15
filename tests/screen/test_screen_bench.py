"""The synthetic benchmark (docs/io/README.md numbers) as a regression guard: a real match with towers, upgrades
and sends on both sides, 1.3x scale, noise 4, read by the full estimator."""

from __future__ import annotations

import pytest

pytestmark = [pytest.mark.slow, pytest.mark.needs_game_data]


def test_bench_accuracy_and_latency(spg, gd):
    from bloonsim.screen.bench import run_bench

    r = run_bench(gd, frames=30, parallel="process")  # tower identification is async: needs a few seconds
    assert r["field_origin_err_units"] < 1.0
    assert r["hud_accuracy"]["cash"] >= 0.9 and r["hud_accuracy"]["round"] >= 0.9
    b = r["bloons"]
    assert b["recall"] >= 0.6 and b["precision"] >= 0.8 and b["type_acc"] >= 0.8, b
    assert r["opp_towers"]["type_ok"] >= 2
    assert r["latency_ms"]["mean"] < 150  # 10 Hz with margin for a loaded machine
