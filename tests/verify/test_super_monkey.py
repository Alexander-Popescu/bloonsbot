"""Super Monkey measured behaviour.  [VERIFY][tv-super]

Robo Monkey / Technological Terror arms (RoboMonkeyLeft/Right.weapon, TechTerrorLeft/Right.weapon: ``DefaultSprite``
+ ``TargetsIndependently``):

* ``CWeapon::SetSprite`` @0x10036e2e4 reads the arm sprite's ``FirePosition`` (TowerSprites/SuperMonkeyRoboMonkeyLeftArm
  [-15, -17], ...); ``CWeapon::Fire`` 0x10036df1d fires from ``CWeapon::GetLaunchPosition`` @0x10036da86 = tower +
  FirePosition rotated by the arm sprite's angle, aiming at the target from there;
* the arm angle is set by ``CWeapon::Draw`` @0x10036d4ae from the last fire direction (+0xd0, ctor (0, -1)) + 90;
* ``CBaseTower::ProcessWeapon`` 0x1002b2f48: the arm searches from tower + 0.1 * (arm launch point - tower).

Real-game values from btdb_20261017_001524_p99111_m1.btrace (Sandbox, tower 605 at 0/3 then 0/4, ticks 5046-5058).
"""

from __future__ import annotations

import math
from pathlib import Path

import pytest
import vharness as V

from bloonsim.engine.aircraft import angle_from_dir
from bloonsim.engine.towers import WeaponState, spec
from bloonsim.engine.weapons import weapon_fire_position, weapon_launch_position
from bloonsim.f32 import f32

TRACE = Path(__file__).resolve().parents[2] / "game_data" / "traces" / "btdb_20261017_001524_p99111_m1.btrace"
if not TRACE.exists():  # the worktree sits two levels below the repo root
    TRACE = Path(__file__).resolve().parents[4] / "game_data" / "traces" / TRACE.name


def _first_two_volleys(s, slots):
    ticks = [t for t in s.fire_ticks() if any(p.private.get("weapon_slot") in slots for p in s.new_projectiles(t))]
    return [{p.private["weapon_slot"]: p for p in s.new_projectiles(t)} for t in ticks[:2]]


def test_robo_arms_fire_from_their_sprite_fire_position(vsim):
    s = vsim()
    tw = s.place("SuperMonkey", 100.0, 160.0, (1, 1, 1))
    s.bloon("Red", 100.0, 100.0, health=1e6)
    s.step(30)
    v1, v2 = _first_two_volleys(s, (2, 3))
    # first shot: a new arm sprite has angle 0 (+0xd0 = (0, -1) -> 270 + 90 = 360 degrees)
    for slot, (fx, fy) in ((2, (-15.0, -17.0)), (3, (15.0, -17.0))):
        x, y, h, _ = s.spawn_state[v1[slot].id]
        assert abs(x - (100.0 + fx)) < 1e-4 and abs(y - (160.0 + fy)) < 1e-4
        # aimed at the target from the arm, not from the tower (heading 0 = up, clockwise)
        exp = math.atan2(100.0 - x, -(100.0 - y))
        assert abs(((h - exp + math.pi) % (2 * math.pi)) - math.pi) < 1e-5
    # second shot: the arm faces its first fire direction
    for slot in (2, 3):
        x1, y1, _, _ = s.spawn_state[v1[slot].id]
        x2, y2, _, _ = s.spawn_state[v2[slot].id]
        ws = WeaponState(slot=slot)
        ws.private["sprite_rot"] = angle_from_dir(f32(100.0 - x1), f32(100.0 - y1))
        w = spec(s.gd, tw).weapons[slot]
        ex, ey = weapon_launch_position(tw, ws, weapon_fire_position(s.gd, w))
        assert abs(x2 - ex) < 1e-4 and abs(y2 - ey) < 1e-4
        assert (x2, y2) != (x1, y1)


def test_arm_launch_points_match_the_real_game(gd):
    """Second arm volleys rebuilt from the first volleys' real directions (trace tower 605)."""
    tw = V.T.TowerState(id=1, type_name="SuperMonkey", x=f32(424.81817626953125), y=f32(206.61363220214844),
                        upgrade_seq=(1, 1, 1))
    cases = [  # (seq, slot, first spawn, first spawn + 1 tick, real second spawn)
        ((1, 1, 1), 2, (409.81817626953125, 189.61361694335938), (402.44146728515625, 188.25933837890625),
         (405.3890686035156, 218.29739379882812)),
        ((1, 1, 1), 3, (439.81817626953125, 189.61363220214844), (432.39208984375, 188.56321716308594),
         (410.0865783691406, 189.38052368164062)),
        ((1, 1, 1, 1), 4, (402.81817626953125, 189.61363220214844), (397.7041015625, 188.627197265625),
         (403.95916748046875, 224.9957275390625)),
        ((1, 1, 1, 1), 5, (446.81817626953125, 189.6136474609375), (441.65472412109375, 188.93130493164062),
         (410.846923828125, 182.57608032226562)),
    ]
    for seq, slot, a, b, real in cases:
        tw.upgrade_seq = seq
        w = gd.resolved("SuperMonkey", seq).weapons[slot]
        fp = weapon_fire_position(gd, w)
        ws = WeaponState(slot=slot)
        assert weapon_launch_position(tw, ws, fp) == pytest.approx(a, abs=1e-3)  # unrotated first shot
        ws.private["sprite_rot"] = angle_from_dir(f32(b[0] - a[0]), f32(b[1] - a[1]))
        assert weapon_launch_position(tw, ws, fp) == pytest.approx(real, abs=2e-3)


def test_tech_terror_arm_searches_from_its_shifted_point(vsim):
    """A BFB just outside range + HitAddon from the tower centre, inside it from tower + 0.1 * (arm launch - tower)."""
    s = vsim()
    s.place("SuperMonkey", 100.0, 160.0, (1, 1, 1, 1))
    fx, fy = -22.0, -17.0  # TechTerrorLeftArm FirePosition (unrotated at first)
    n = math.hypot(fx, fy)
    reach = 131.25 + 40.625  # TargetRange + BFB HitAddon (65 * 0.625)
    d = reach + 1.0
    bid = s.bloon("BFB", 100.0 + fx / n * d, 160.0 + fy / n * d, health=1e6)
    s.step(1)
    tw = next(iter(s.side.towers.values()))
    assert tw.weapons[4].target == bid  # left arm: shifted 2.78 towards the bloon
    assert tw.weapons[5].target is None  # right arm: shifted away


@pytest.mark.slow
@pytest.mark.skipif(not TRACE.exists(), reason="real trace not available")
def test_trace_first_robo_volley_offsets():
    from bloonsim.trace.reader import Trace

    tr = Trace.open(TRACE)
    for fr in tr.frames(1):
        if fr.tick == 5046:
            tower = next(t for t in fr.towers if t["id"] == 605)
            shots = [k for k in fr.tasks if k["owner_tower_id"] == 605 and k["is_projectile"] and k["px"] == k["x"]]
            rel = sorted((round(k["x"] - tower["x"], 3), round(k["y"] - tower["y"], 3)) for k in shots)
            assert rel == [(-15.0, -17.0), (15.0, -17.0)]
            return
    pytest.fail("tick 5046 not found")
