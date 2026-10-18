"""The synthetic benchmark (docs/io/README.md numbers) as a regression guard: a real match with towers, upgrades
and sends on both sides (grouped and spaced, camo / regrow, Ceramic damage bands, MOAB-class), 1.3x scale,
noise 4, 30 frames at 1x then 10 at 2x, read by the full estimator."""

from __future__ import annotations

import os

import pytest

pytestmark = [pytest.mark.slow, pytest.mark.needs_game_data]


def test_bench_accuracy_and_latency(spg, gd):
    from bloonsim.screen.bench import run_bench

    r = run_bench(gd, frames=30, fast_frames=10, parallel="process")  # tower identification is async
    assert r["field_origin_err_units"] < 1.0
    assert r["hud_accuracy"]["cash"] >= 0.9 and r["hud_accuracy"]["round"] >= 0.9
    b = r["bloons"]  # headline protocol: bloons at least 65 % visible (frames are deterministic)
    assert b["recall"] >= 0.92 and b["precision"] >= 0.9 and b["type_acc"] >= 0.95, b
    assert r["bloons_by_speed"]["2x"]["recall"] >= 0.9, r["bloons_by_speed"]
    assert r["bloons_vis30"]["recall"] >= 0.83 and r["bloons_vis30"]["precision"] >= 0.95, r["bloons_vis30"]
    assert r["observation"]["recall"] >= 0.92, r["observation"]
    assert r["opp_towers"]["type_ok"] >= 2
    # time: CPU per frame is the machine-independent part (the slower side's detection runs beside the HUD read);
    # wall time is allowed to stretch with the machine's load (other jobs share the cores)
    assert r["cpu_ms"]["detect_mean"] < 150, r["cpu_ms"]
    load = max(1.0, r["loadavg"] / (os.cpu_count() or 1))
    assert r["latency_ms"]["mean"] < 150 * load, (r["latency_ms"], r["loadavg"])
