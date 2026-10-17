"""Boomerang Thrower measured behaviour.  [VERIFY]

Binary: CMotionCurveMovement::OnWeaponFired @0x1003fcbdc / ::Process @0x1003fcd82, CCubicBezier::UpdateCache
@0x100705fae (300 samples, "length" = summed change of |point|). Data: BoomerangThrower.weapon, curves
[(0,0),(0,0),(71.68,35.2),(83.84,-17.28)] + [(83.84,-17.28),(96.64,-69.76),(28.8,-101.76),(-8.32,-7.04)],
Speed 360 (read x 0.625 = 225 world units/s, ES §1.5), AngleOffset -0.13 rad, ScaleCurvesByDirection false,
TerminateAtEndOfCurve.
"""

from __future__ import annotations

import math

import pytest
import vharness as V

from bloonsim.engine.projectiles import _bez_len
from bloonsim.rng import minstd_next


def test_curve_lengths_are_radial_change_not_arc_length():
    c1 = ((0, 0), (0, 0), (71.68, 35.2), (83.84, -17.28))
    c2 = ((83.84, -17.28), (96.64, -69.76), (28.8, -101.76), (-8.32, -7.04))
    assert _bez_len(c1) == pytest.approx(85.377, abs=1e-3)
    assert _bez_len(c2) == pytest.approx(93.249, abs=1e-3)


def test_flight_and_rng(vsim):
    s = vsim()
    tw = s.place("BoomerangThrower", 100.0, 160.0, ())
    rng0 = tw.rng_state
    s.bloon("Red", 160.0, 160.0, health=1000.0)
    track: dict[int, list[tuple[float, float]]] = {}
    for _ in range(200):
        s.step()
        for p in s.projectiles():
            if p.alive:
                track.setdefault(p.id, []).append((p.x, p.y))
    ticks = s.fire_ticks()
    assert ticks[:3] == [13, 99, 185] and V.intervals(ticks[:3]) == {86}
    p = s.new_projectiles(ticks[0])[0]
    tr = track[p.id]
    # 3.75 per tick: 22 moves on curve 1, a skipped tick, 24 moves on curve 2, a skipped tick, the end tick
    assert len(tr) == 49
    # [verify1] the throw starts at the sprite FirePosition launch point (CBaseTower::GetLaunchPosition @0x1002b25ac),
    # so the curve is measured from the spawn point tr[0]
    ox, oy = tr[0]
    assert max(math.hypot(x - ox, y - oy) for x, y in tr) == pytest.approx(95.05, abs=0.01)
    assert math.hypot(tr[-1][0] - ox, tr[-1][1] - oy) == pytest.approx(18.19, abs=0.01)
    # one tower-RNG draw per throw (RandomDelay delay, drawn even when RandomDelay is absent)
    r = rng0
    for _ in range(3):
        r = minstd_next(r)
    assert tw.rng_state == r
