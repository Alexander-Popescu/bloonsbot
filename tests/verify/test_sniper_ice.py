"""Sniper Monkey and Ice Tower measured behaviour (root Damage / root AoE weapons).  [VERIFY]

Sniper: root Damage 2 (+ MultiLayerDamage on non-MOABs) fired at the target; the interval is the data's
CD 1.618 + FD 0.2 with the float32 timer. Ice: root AoE Range 60 (x 0.625 = 37.5, ES §1.5; UseRangeModifier) centred on the tower
(CWeapon::Fire passes the launch position, @0x10036de45), inclusive dist <= Range + HitAddon (ES 5.5).
"""

from __future__ import annotations

import vharness as V

from bloonsim.engine.targeting import bloon_has_status


def _hit_ticks(s, bid, n):
    out, last = [], s.health(bid)
    for _ in range(n):
        s.step()
        h = s.health(bid)
        if h != last:
            out.append(s.ms.tick)
            last = h
    return out


def test_sniper_interval_and_damage(vsim, gd):
    s = vsim()
    s.place("SniperMonkey", 100.0, 160.0)
    bid = s.bloon("Ceramic", 400.0, 160.0, health=1000.0)  # far: unlimited range
    hits = _hit_ticks(s, bid, 600)
    assert len(hits) >= 5
    assert V.intervals(hits) == {V.weapon_interval(gd, "SniperMonkey")}
    assert s.health(bid) == 1000.0 - 2.0 * len(hits)


def test_ice_freezes_inside_range_only(vsim):
    s = vsim()
    s.place("IceTower", 100.0, 160.0)
    near = s.bloon("Red", 137.0, 160.0, health=1000.0)  # 37 < 37.5
    far = s.bloon("Red", 100.0, 120.0, health=1000.0)  # 40 > 37.5 + HitAddon 0
    frozen = set()
    for _ in range(40):
        s.step()
        b = s.side.bloons
        ids = b.id.tolist()
        for bid in (near, far):
            if bloon_has_status(s.side, ids.index(bid), "Ice"):
                frozen.add(bid)
    assert frozen == {near}
