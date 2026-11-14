"""WS3 targeting (ES §4): modes, HitAddon range, camo, filters, grid order."""

from __future__ import annotations

import math

import numpy as np

import ws3_fakes as F
from bloonsim.engine import targeting as TG
from bloonsim.engine import towers as T
from bloonsim.engine import weapons as W


def rows(sim, x=100.0, y=100.0, r=1000.0, camo_ok=False):
    ctx = sim.ctx()
    TG.build_grid(sim.side, sim.gd, ctx)
    return ctx, TG.rows_in_range(sim.side, sim.gd, ctx, x, y, r, camo_ok=camo_ok)


def test_first_least_dist_to_end_tie_higher_rbe(fgd):
    sim = F.Sim(fgd)
    a = F.add_bloon(sim.side, fgd, "Red", 100.0, 120.0, distance=500.0, ms=sim.ms)
    b = F.add_bloon(sim.side, fgd, "Blue", 100.0, 130.0, distance=600.0, ms=sim.ms)
    c = F.add_bloon(sim.side, fgd, "Green", 100.0, 140.0, distance=600.0, ms=sim.ms)
    ctx, rr = rows(sim)
    assert TG.find_target(sim.side, fgd, ctx, rr, "First", (100.0, 100.0)) == c  # tie on distance -> RBE 3 > 2
    assert TG.find_target(sim.side, fgd, ctx, rr, "Last", (100.0, 100.0)) == a
    assert b


def test_first_uses_each_bloons_own_route(fgd, monkeypatch):
    from types import SimpleNamespace

    from bloonsim.engine import paths

    monkeypatch.setattr(paths, "side_routes", lambda *a: {0: SimpleNamespace(length=1000.0),
                                                           1: SimpleNamespace(length=700.0)})
    sim = F.Sim(fgd)
    F.add_bloon(sim.side, fgd, "Red", 100.0, 120.0, distance=600.0, route=0, ms=sim.ms)  # 400 to go
    b = F.add_bloon(sim.side, fgd, "Red", 100.0, 130.0, distance=400.0, route=1, ms=sim.ms)  # 300 to go
    ctx, rr = rows(sim)
    assert TG.find_target(sim.side, fgd, ctx, rr, "First", (100.0, 100.0)) == b


def test_strong_uses_file_rbe_not_health(fgd):
    sim = F.Sim(fgd)
    cer = F.add_bloon(sim.side, fgd, "Ceramic", 100.0, 120.0, distance=100.0, health=1.0, ms=sim.ms)
    F.add_bloon(sim.side, fgd, "Rainbow", 100.0, 130.0, distance=900.0, ms=sim.ms)
    ctx, rr = rows(sim)
    assert TG.find_target(sim.side, fgd, ctx, rr, "Strong", (100.0, 100.0)) == cer


def test_strong_tie_closer_to_exit(fgd):
    sim = F.Sim(fgd)
    F.add_bloon(sim.side, fgd, "Red", 100.0, 120.0, distance=100.0, ms=sim.ms)
    b = F.add_bloon(sim.side, fgd, "Red", 100.0, 130.0, distance=200.0, ms=sim.ms)
    ctx, rr = rows(sim)
    assert TG.find_target(sim.side, fgd, ctx, rr, "Strong", (100.0, 100.0)) == b


def test_close_exact_tie_later_scanned_wins(fgd):
    sim = F.Sim(fgd)
    # same cell, same distance to the tower; scan order inside a cell = First comparator
    # x 105/95 around 100 (was 115/105 around 110): spatial grid 21x24 world cells (left field origin x 16), so
    # both bloons sit in world cell x 5 (105..126)
    a = F.add_bloon(sim.side, fgd, "Red", 105.0, 110.0, distance=500.0, ms=sim.ms)
    b = F.add_bloon(sim.side, fgd, "Red", 95.0, 110.0, distance=400.0, ms=sim.ms)
    ctx, rr = rows(sim, x=100.0, y=110.0)
    # a is first in scan order (less dist to end) -> b is scanned later and wins the exact tie
    assert [int(sim.side.bloons.id[r]) for r in rr] == [a, b]
    assert TG.find_target(sim.side, fgd, ctx, rr, "Close", (100.0, 110.0)) == b


def test_moab_hit_addon_range(fgd):
    sim = F.Sim(fgd)
    F.add_bloon(sim.side, fgd, "MOAB", 100.0, 240.0, ms=sim.ms)  # 140 away
    F.add_bloon(sim.side, fgd, "Red", 100.0, 205.0, ms=sim.ms)  # 105 away
    ctx, rr = rows(sim, r=100.0)
    names = [fgd.bloon_order[int(sim.side.bloons.type_idx[r])] for r in rr]
    assert names == ["MOAB"]  # 100 + 45 >= 140; the red at 105 is out
    ctx, rr = rows(sim, r=94.0)
    assert rr.size == 0  # 94 + 45 = 139 < 140


def test_range_inclusive(fgd):
    sim = F.Sim(fgd)
    F.add_bloon(sim.side, fgd, "Red", 100.0, 200.0, ms=sim.ms)
    _, rr = rows(sim, r=100.0)
    assert rr.size == 1


def test_popped_and_dead_not_targetable(fgd):
    sim = F.Sim(fgd)
    F.add_bloon(sim.side, fgd, "Red", 100.0, 120.0, ms=sim.ms)
    F.add_bloon(sim.side, fgd, "Red", 100.0, 130.0, ms=sim.ms)
    sim.side.bloons.popped[0] = True
    sim.side.bloons.alive[1] = False
    _, rr = rows(sim)
    assert rr.size == 0


def test_bloons_added_after_grid_build_not_visible(fgd):
    sim = F.Sim(fgd)
    ctx = sim.ctx()
    TG.build_grid(sim.side, fgd, ctx)
    F.add_bloon(sim.side, fgd, "Red", 100.0, 120.0, ms=sim.ms)
    assert TG.rows_in_range(sim.side, fgd, ctx, 100.0, 100.0, 100.0, camo_ok=False).size == 0


def test_camo_detection_dart_00_vs_enhanced_eyesight(fgd):
    dart = {"TargetRange": 100.0, "CooldownTime": 0.75, "FireDelayTime": 0.2, "Tasks": []}
    w = F.weapon_from_dict(dart)
    w2 = F.weapon_from_dict({**dart, "TargetRange": 150.0})
    fgd.add_tower({"TypeName": "DartMonkey", "CanTargetCamo": False, "TargetingMode": "First"}, {
        (): F.resolved("DartMonkey", (), [w], tower_fields={"CanTargetCamo": False, "TargetingMode": "First"}),
        (0,): F.resolved("DartMonkey", (0,), [w2], tower_fields={"CanTargetCamo": False}),
        (0, 0): F.resolved("DartMonkey", (0, 0), [w2], tower_fields={"CanTargetCamo": True}),
    })
    sim = F.Sim(fgd)
    tw = T.create_tower(sim.side, fgd, sim.ctx(), "DartMonkey", 100.0, 100.0, owner=0, price_paid=200.0)
    bid = F.add_bloon(sim.side, fgd, "Red", 100.0, 150.0, camo=True, ms=sim.ms)
    sim.step()
    assert tw.weapons[0].target is None
    T.apply_upgrade(sim.side, fgd, sim.ctx(), tw, 0, 90.0)
    sim.step()
    assert tw.weapons[0].target is None
    T.apply_upgrade(sim.side, fgd, sim.ctx(), tw, 0, 160.0)
    sim.step()
    assert tw.weapons[0].target == bid


def test_self_target_camo_overrides(fgd):
    F.simple_tower(fgd, "T", {"TargetRange": 100.0, "CooldownTime": 1.0, "FireDelayTime": 0.0,
                              "CanSelfTargetCamo": True, "Tasks": []})
    sim = F.Sim(fgd)
    tw = T.create_tower(sim.side, fgd, sim.ctx(), "T", 100.0, 100.0, owner=0, price_paid=0.0)
    bid = F.add_bloon(sim.side, fgd, "Red", 100.0, 150.0, camo=True, ms=sim.ms)
    sim.step()
    assert tw.weapons[0].target == bid


def test_targeting_filter_include_exclude(fgd):
    flt = {"Include": {"BloonType": ["Red", "Blue"]}, "Exclude": {"StatusEffect": ["Camo"]}}
    F.simple_tower(fgd, "T", {"TargetRange": 100.0, "CooldownTime": 1.0, "FireDelayTime": 0.0,
                              "CanSelfTargetCamo": True, "TargetingFilter": flt, "Tasks": []})
    sim = F.Sim(fgd)
    tw = T.create_tower(sim.side, fgd, sim.ctx(), "T", 100.0, 100.0, owner=0, price_paid=0.0)
    F.add_bloon(sim.side, fgd, "Ceramic", 100.0, 150.0, distance=900.0, ms=sim.ms)
    F.add_bloon(sim.side, fgd, "Red", 100.0, 160.0, distance=800.0, camo=True, ms=sim.ms)
    blue = F.add_bloon(sim.side, fgd, "Blue", 100.0, 170.0, distance=10.0, ms=sim.ms)
    sim.step()
    assert tw.weapons[0].target == blue


def test_global_modes_ignore_range(fgd):
    sim = F.Sim(fgd)
    far = F.add_bloon(sim.side, fgd, "Red", 230.0, 310.0, distance=900.0, ms=sim.ms)
    ctx = sim.ctx()
    TG.build_grid(sim.side, fgd, ctx)
    rr = TG.rows_in_range(sim.side, fgd, ctx, 0.0, 0.0, math.inf, camo_ok=False)
    assert TG.find_target(sim.side, fgd, ctx, rr, "Any", (0.0, 0.0)) == far
    assert TG.find_target(sim.side, fgd, ctx, rr, "None", (0.0, 0.0)) is None


def test_arc_mode(fgd):
    sim = F.Sim(fgd)
    F.add_bloon(sim.side, fgd, "Red", 100.0, 50.0, ms=sim.ms)  # straight up from (100,100): heading 0
    right = F.add_bloon(sim.side, fgd, "Red", 150.0, 100.0, ms=sim.ms)  # heading +pi/2
    ctx, rr = rows(sim)
    assert TG.find_target(sim.side, fgd, ctx, rr, "Arc", (100.0, 100.0), facing=math.pi / 2, arc=1.178) == right
    assert TG.find_target(sim.side, fgd, ctx, rr, "Arc", (100.0, 100.0), facing=math.pi, arc=1.178) is None


def test_grid_scan_order_x_major(fgd):
    sim = F.Sim(fgd)
    a = F.add_bloon(sim.side, fgd, "Red", 45.0, 5.0, ms=sim.ms)  # cell (2, 0)
    b = F.add_bloon(sim.side, fgd, "Red", 5.0, 45.0, ms=sim.ms)  # cell (0, 2)
    c = F.add_bloon(sim.side, fgd, "MOAB", 1.0, 1.0, ms=sim.ms)  # overflow list (radius > cell)
    _, rr = rows(sim, x=0.0, y=0.0, r=math.inf)
    assert [int(sim.side.bloons.id[r]) for r in rr] == [b, a, c]


def test_heading_convention():
    assert TG.heading_to(0, 0, 0, -10) == 0.0
    assert abs(TG.heading_to(0, 0, 10, 0) - math.pi / 2) < 1e-12
    dx, dy = TG.direction(math.pi / 2)
    assert abs(dx - 1) < 1e-12 and abs(dy) < 1e-12


def test_spotting_from_other_towers(fgd):
    F.simple_tower(fgd, "Sub", {"TargetRange": 30.0, "CooldownTime": 1.0, "FireDelayTime": 0.0,
                                "CanSpotFromOtherTowers": True, "Tasks": []})
    F.simple_tower(fgd, "Spot", {"TargetRange": 100.0, "CooldownTime": 1.0, "FireDelayTime": 0.0, "Tasks": []})
    F.simple_tower(fgd, "Farm", {"TargetRange": 500.0, "CooldownTime": 1.0, "FireDelayTime": 0.0, "Tasks": []},
                   fields={"CanSpotForTowers": False})
    sim = F.Sim(fgd)
    sub = T.create_tower(sim.side, fgd, sim.ctx(), "Sub", 20.0, 20.0, owner=0, price_paid=0.0)
    T.create_tower(sim.side, fgd, sim.ctx(), "Farm", 30.0, 30.0, owner=0, price_paid=0.0)
    bid = F.add_bloon(sim.side, fgd, "Red", 200.0, 200.0, ms=sim.ms)
    sim.step()
    assert sub.weapons[0].target is None  # only the farm sees it, and farms never spot
    T.create_tower(sim.side, fgd, sim.ctx(), "Spot", 150.0, 150.0, owner=0, price_paid=0.0)
    sim.step()
    assert sub.weapons[0].target == bid


def test_aim_angle_tracks_target(fgd):
    F.simple_tower(fgd, "T", {"TargetRange": 100.0, "CooldownTime": 1.0, "FireDelayTime": 0.0, "Tasks": []})
    sim = F.Sim(fgd)
    tw = T.create_tower(sim.side, fgd, sim.ctx(), "T", 100.0, 100.0, owner=0, price_paid=0.0)
    F.add_bloon(sim.side, fgd, "Red", 150.0, 100.0, ms=sim.ms)
    sim.step()
    assert abs(tw.weapons[0].aim_angle - math.pi / 2) < 1e-6
    assert W.weapon_mode(tw, fgd.resolved("T").weapons[0]) == "First"
    assert np.isfinite(tw.weapons[0].aim_angle)
