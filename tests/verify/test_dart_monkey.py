"""Dart Monkey measured behaviour.  [VERIFY]

Data: DartMonkey.weapon (CD 0.75 + FD 0.2, dart v805 cut-off 161 (x 0.625 in world units, ES §1.5), no Radius ->
sprite rule: dart_monkey_dart 40 px tall -> 10.0). Triple Darts: MultiFire InitialOffset -15, AngleIncrement 30, FireCount 2 (aimed) beside the
centre dart. Binary: CWeapon::Process timers (ES 6.1), ReadTask radius default (ES 5.3a, 5.10).
"""

from __future__ import annotations

import pytest
import vharness as V


def test_base_dart(vsim):
    s, ticks, first = V.volley(vsim, "DartMonkey", (), target=(60.0, 0.0))
    assert V.intervals(ticks) == {58}  # 45 + 12 ticks with the float32 accumulator (+1 from the f32 sum)
    assert len(first) == 1
    p = first[0]
    assert round(V.heading_deg(p), 3) == 90.0
    # Speed 805 is read x 0.625 (world units, ES §1.5)
    assert p.speed == 805.0 * 0.625 and p.private["radius"] == 10.0 and s.spawn_state[p.id][3] == 1


def test_triple_darts_spread(vsim):
    s, _ticks, first = V.volley(vsim, "DartMonkey", (1, 1, 1), target=(60.0, 0.0))
    heads = sorted(round(V.heading_deg(p), 3) for p in first)
    assert heads == [75.0, 90.0, 105.0]
    assert sorted(s.spawn_state[p.id][3] for p in first) == [4, 4, 5]


@pytest.mark.parametrize("seq,pierce,radius", [((0, 0, 0), 50, 5.0), ((0, 0, 0, 0), 100, 23.0)])
def test_spike_o_pult_and_juggernaut(vsim, seq, pierce, radius):
    s, _ticks, first = V.volley(vsim, "DartMonkey", seq, target=(60.0, 0.0))
    assert len(first) == 1
    assert s.spawn_state[first[0].id][3] == pierce and first[0].private["radius"] == radius
