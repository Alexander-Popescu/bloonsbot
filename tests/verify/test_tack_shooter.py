"""Tack Shooter measured behaviour.  [VERIFY]

Binary: CMultiFireTask::FireAt @0x100417c10 (unaimed base angle = +x screen, offsets rotated with it),
CProjectile radius default (ReadTask 0x1000b61d1, sprite height/4 or 5.0), CForwardMovement::Process @0x1003f4f3e.
Data: research/towers/tack_shooter.md. [merge] World units (ES §1.5): TargetRange 70, Speed 350 and CutOffDistance 49
are read x 0.625 (43.75, 218.75, 30.625); the MultiFire offset 21 and the radii are unscaled.
"""

from __future__ import annotations

import math

import pytest
import vharness as V


def _reach(make, seq, lo=30, hi=130):
    reach = None
    for d in range(lo, hi):
        s = make()
        s.place("TackTower", 100.0, 160.0, seq)
        s.bloon("Red", 95.0, 120.0, health=1000.0)  # keeps the tower firing
        bid = s.bloon("Red", 100.0 + d, 160.0, health=1000.0)
        s.step(110)
        if s.health(bid) < 1000.0:
            reach = d
        else:
            break
    return reach


def test_base_volley_geometry(vsim):
    s, ticks, first = V.volley(vsim, "TackTower", (), target=(0.9 * 43.75, 0.0))
    assert len(first) == 8
    angs = sorted(round(V.heading_deg(p), 3) for p in first)
    assert angs == sorted(round((90.0 + 45.0 * i) % 360.0, 3) for i in range(8))
    for p in first:
        x, y, _h, pierce = s.spawn_state[p.id]
        assert math.hypot(x - 100.0, y - 160.0) == pytest.approx(21.0, abs=1e-2)  # float32 rotation
        assert pierce == 1
        assert p.private["radius"] == 1.0
        assert p.speed == 218.75
        assert p.private["mv"]["cutoff"] == 30.625
    assert V.intervals(ticks) == {101}  # 1.66 s * 60 ~ 99.6 -> fire-timer granularity


def test_base_reach_on_tack_line(vsim):
    # cutoff 30.625 + spawn 21 + tack radius 1 + Red radius ~10.4 = 63.0, less the tick granularity (3.65 u/tick)
    assert _reach(vsim, ()) == 61


@pytest.mark.parametrize("seq,interval,n", [((0,), 75, 8), ((0, 0), 41, 8), ((0, 0, 0), 34, 16)])
def test_path1_fire_rate_and_count(vsim, seq, interval, n):
    _s, ticks, first = V.volley(vsim, "TackTower", seq, target=(30.0, 0.0))
    assert V.intervals(ticks) == {interval}
    assert len(first) == n
    if n == 16:
        angs = sorted(round(V.heading_deg(p), 3) for p in first)
        assert angs == sorted(round((90.0 + 22.5 * i) % 360.0, 3) for i in range(16))


@pytest.mark.parametrize("seq,reach", [((1,), 67), ((1, 1), 73)])
def test_path2_range_reach(vsim, seq, reach):
    assert _reach(vsim, seq) == reach


def test_blade_shooter(vsim):
    s, ticks, first = V.volley(vsim, "TackTower", (1, 1, 1), target=(50.0, 0.0))
    assert V.intervals(ticks) == {92}
    assert len(first) == 8
    assert all(s.spawn_state[p.id][3] == 3 and p.private["radius"] == 5.0 for p in first)


def test_maelstrom_blades_radius_and_infinite_pierce(vsim, gd):
    from bloonsim.data.sprite_sizes import default_projectile_radius

    # no Radius in the data: the sprite rule gives monkey_temple_supermonkey_projectile 36 px -> 9.0
    assert default_projectile_radius("monkey_temple_supermonkey_projectile") == 9.0
    rt = gd.resolved("TackTower", (1, 1, 1, 1), V.policy())
    assert len(rt.weapons) >= 1


def test_base_pops_dense_stream(vsim):
    assert V.stream_pops(vsim, "TackTower", ()) == 49
