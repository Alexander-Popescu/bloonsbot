"""Per-tower first-volley measurements for the towers whose main weapon is a plain projectile.  [VERIFY]

For each: the fire interval equals the data's CooldownTime + FireDelayTime evaluated with the engine's float32
timer (vharness.expected_interval, ES 6.1); projectile count, pierce, collision radius (Radius, else the
CONFIRMED sprite rule: InGame frame height / 4, or 5.0) and speed. Tack, Dart, Bomb, Boomerang, Buccaneer have
their own files. Aircraft (Heli, Ace), Cobra, Bloonchipper and the RandomFire towers (Mortar, Farm) are covered by
other workstreams' tests.
"""

from __future__ import annotations

import pytest
import vharness as V

CASES = [
    # tower, seq, n, pierce, radius, speed
    ("NinjaMonkey", (), 1, 2, 4.0, 630.0),
    ("NinjaMonkey", (0, 0, 0), 2, 4, 4.0, 630.0),
    ("NinjaMonkey", (0, 0, 0, 0), 5, 4, 4.0, 630.0),
    ("SuperMonkey", (), 1, 1, 10.0, 700.0),
    ("SuperMonkey", (0, 0, 0), 3, 15, 15.0, 875.0),
    ("MonkeyApprentice", (), 1, 3, 5.0, 560.0),
    ("MonkeySub", (), 1, 2, 5.0, 420.0),
    ("DartlingGun", (), 1, 1, 10.0, 875.0),
    ("GlueGunner", (), 1, 2, 12.5, 630.0),
    ("MonkeyEngineer", (), 1, 3, 4.75, 1050.0),
]


@pytest.mark.parametrize("tower,seq,n,pierce,radius,speed", CASES)
def test_first_volley(vsim, gd, tower, seq, n, pierce, radius, speed):
    s, ticks, first = V.volley(vsim, tower, seq, target=(40.0, 0.0), steps=600)
    assert len(first) == n
    assert {s.spawn_state[p.id][3] for p in first} == {pierce}
    assert {p.private["radius"] for p in first} == {radius}
    assert {p.speed for p in first} == {speed * 0.625}  # file Speed, read x 0.625 (ES §1.5)
    slot = first[0].private["weapon_slot"]
    if tower != "GlueGunner":  # the Glue Gunner does not re-target a glued bloon
        assert min(V.intervals(ticks)) == V.weapon_interval(gd, tower, seq, slot)


def test_dartling_spread_within_23_degrees(vsim):
    s, ticks, _first = V.volley(vsim, "DartlingGun", (), target=(40.0, 0.0), steps=300)
    heads = [V.heading_deg(p) for t in ticks for p in s.new_projectiles(t)]
    assert len(heads) > 10
    assert all(78.5 <= h <= 101.5 for h in heads)  # aim 90 +- SpreadAngle/2
