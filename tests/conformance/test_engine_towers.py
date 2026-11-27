"""Towers, weapons, projectiles, damage, targeting, placement (WORK_BREAKDOWN §2 WS3; ES §4, §5, §6.1, §7.2)."""

from __future__ import annotations

import math

import numpy as np
import pytest

from bloonsim.constants import DT, STATUS_FLAGS
from bloonsim.rng import minstd_next, tower_reseed_states

from . import _oracle as O
from ._support import (ShotLog, assert_confirmed, bloon_ids, bloon_type, diffs, only_tower, pending, point_at,
                       projectiles, route_def, row_of, run, scenario_match, step_ctx)
from .test_data_json_bloons import DAMAGE_IMMUNITY, ORDER

pytestmark = pytest.mark.conformance

D_TOWER = 300.0  # distance along park-left route 0 where test towers sit (on the path; trust_positions)


def _tower_spec(type_name, x, y, seq=(), **kw):
    from bloonsim.match.scenario import TowerSpec

    return TowerSpec(type_name=type_name, x=x, y=y, upgrade_seq=tuple(seq), **kw)


def _bloon_spec(type_name, distance, route=0, **kw):
    from bloonsim.match.scenario import BloonSpec

    return BloonSpec(type_name=type_name, route=route, distance=distance, **kw)


def _route_xy(gd, distance, node=0):
    return point_at(route_def(gd, "park", "left", node).points, distance)


def _tower_with_target(gd, tower="DartMonkey", seq=(), target="ZOMG", target_offset=-60.0, health=1e6, **kw):
    x, y = _route_xy(gd, D_TOWER)
    m = scenario_match(gd, towers=((_tower_spec(tower, x, y, seq),), ()),
                       bloons=((_bloon_spec(target, D_TOWER + target_offset, health=health, **kw),), ()))
    side = m.state.sides[0]
    return m, side, only_tower(side, tower)


def _status(name, **kw):
    from ._support import make_status

    return make_status(name, **kw)


# ---------------------------------------------------------------------------------------------------------------
# Weapon timing (ES §6.1)
# ---------------------------------------------------------------------------------------------------------------


def test_dart_attack_interval_58_and_first_shot_after_12(gd):
    m, side, dart = _tower_with_target(gd)
    start = m.tick
    log = ShotLog(side, dart.id)
    run(m, 400, log)
    assert log.ticks[0] - start == 12  # idle weapon: wind-up of ceil(0.2/dt) ticks after acquiring
    assert set(diffs(log.ticks)) == {58}  # 46 cooldown + 12 wind-up


def test_sniper_attack_interval_110(gd):
    """Sniper fires instantly (no projectile): count shots through the target's damage."""
    m, side, sniper = _tower_with_target(gd, "SniperMonkey", target="ZOMG", target_offset=0.0)
    bid = bloon_ids(side)[0]
    hp = [float(side.bloons.health[row_of(side, bid)])]
    hits = []

    def after(t):
        h = float(side.bloons.health[row_of(side, bid)])
        if h < hp[0]:
            hits.append(t)
        hp[0] = h

    run(m, 500, after)
    assert len(hits) >= 3 and set(diffs(hits)) == {110}


def test_glue_gunner_attack_interval_61(gd):
    """GlueGunner 0/0 (CD 0.8, FD 0.2) = 49 + 12 ticks; the target is stunned and un-glued every tick so it stays
    a valid target (TargetingFilter excludes glued bloons)."""
    m, side, glue = _tower_with_target(gd, "GlueGunner", target="Ceramic", target_offset=0.0)
    bid = bloon_ids(side)[0]
    log = ShotLog(side, glue.id)

    for _ in range(400):
        st = side.bloons.statuses.setdefault(bid, {})
        st.pop(STATUS_FLAGS["Glue"], None)
        st[STATUS_FLAGS["Stun"]] = _status("Stun")
        t = m.tick
        m.step()
        log(t)
    assert len(log.ticks) >= 4 and set(diffs(log.ticks)) == {61}


@pending("ES#10", "const:DT", reason="weapon intervals measured in-game")
def test_dart_interval_game_confirmed(gd):
    m, side, dart = _tower_with_target(gd)
    log = ShotLog(side, dart.id)
    run(m, 200, log)
    assert_confirmed("ES#10", diffs(log.ticks)[0])


def test_projectile_collides_next_tick_and_pop_resolves_after(gd):
    """A dart fired in tick N first tests collision in N+1 at its spawn point; a bloon hit in N+1 pops in N+2."""
    from bloonsim.engine.bloons import bloon_speed

    step = bloon_speed(gd, "Red", 20) * DT
    m, side, dart = _tower_with_target(gd, target="Red", target_offset=-14 * step, health=None)
    bid = bloon_ids(side)[0]
    start = m.tick
    log = ShotLog(side, dart.id)
    run(m, 12, log)  # ticks start .. start+11: wind-up
    assert log.ticks == [] and not bool(side.bloons.popped[row_of(side, bid)])
    run(m, 1, log)  # tick N = start+12: fired, nothing hit yet
    assert log.ticks == [start + 12]
    assert not bool(side.bloons.popped[row_of(side, bid)])
    run(m, 1)  # N+1: collides at the spawn point -> marked
    assert row_of(side, bid) is not None and bool(side.bloons.popped[row_of(side, bid)])
    run(m, 1)  # N+2: pops
    assert row_of(side, bid) is None


# ---------------------------------------------------------------------------------------------------------------
# Damage and pierce (ES §5.4, §5.6)
# ---------------------------------------------------------------------------------------------------------------

DAMAGE_TYPES = ("Piercing", "Fire", "Explosive", "Plasma", "Juggernaut", "MOABMauler", "Ice", "IceViral", "Foam")


@pytest.fixture
def zoo(gd):
    """One bloon of every type on park-left route 0, spaced 30 apart, plus a step context for slot 0."""
    bloons = tuple(_bloon_spec(b, 50.0 + 30 * i) for i, b in enumerate(ORDER))
    m = scenario_match(gd, bloons=(bloons, ()))
    side = m.state.sides[0]
    rows = {bloon_type(gd, side, row_of(side, i)): row_of(side, i) for i in bloon_ids(side)}
    return m, side, rows, step_ctx(m, 0)


@pytest.mark.parametrize("bloon", ORDER)
def test_damage_immunity_matrix(gd, zoo, bloon):
    """research/bloons.md §3 immunities; ES §5.6: immune and not canPopAll -> nothing."""
    from bloonsim.engine.damage import apply_damage

    m, side, rows, ctx = zoo
    for dtype in DAMAGE_TYPES:
        before = float(side.bloons.health[rows[bloon]])
        res = apply_damage(side, gd, ctx, rows[bloon], 0, dtype)  # 0 damage: tests eligibility only
        assert res.damaged == (dtype not in DAMAGE_IMMUNITY[bloon]), (bloon, dtype)
        assert float(side.bloons.health[rows[bloon]]) == before


def test_explosive_on_black_does_nothing(gd, zoo):
    from bloonsim.engine.damage import apply_damage

    m, side, rows, ctx = zoo
    r = apply_damage(side, gd, ctx, rows["Black"], 1, "Explosive")
    assert (r.damaged, r.marked_popped, r.bounce) == (False, False, False)
    assert not bool(side.bloons.popped[rows["Black"]])


@pytest.mark.parametrize("dtype,bounce", [("Piercing", True), ("Fire", True), ("Juggernaut", False),
                                          ("Plasma", False)])
def test_lead_bounce(gd, zoo, dtype, bounce):
    """ES §5.4: Lead/frozen + immune + not Juggernaut -> the projectile's pierce becomes 0."""
    from bloonsim.engine.damage import apply_damage

    m, side, rows, ctx = zoo
    assert apply_damage(side, gd, ctx, rows["Lead"], 1, dtype).bounce is bounce


def test_frozen_bloon_gains_piercing_immunity(gd, zoo):
    from bloonsim.engine.damage import apply_damage, immunity_mask

    m, side, rows, ctx = zoo
    bid = int(side.bloons.id[rows["Red"]])
    side.bloons.statuses[bid] = {STATUS_FLAGS["Ice"]: _status("Ice", remaining=5.0)}
    side.bloons.engine_flags[bid] = 0x8  # status.BF_PIERCE_ICE: what CIceStatusEffect::Apply sets
    assert immunity_mask(side, gd, rows["Red"]) & 0x1
    r = apply_damage(side, gd, ctx, rows["Red"], 1, "Piercing")
    assert (r.damaged, r.bounce) == (False, True)
    assert apply_damage(side, gd, ctx, rows["Red"], 1, "Fire").damaged


def test_can_pop_all_overrides_immunity(gd, zoo):
    from bloonsim.engine.damage import apply_damage

    m, side, rows, ctx = zoo
    assert apply_damage(side, gd, ctx, rows["Lead"], 1, "Piercing", can_pop_all=True).marked_popped


def test_damage_marks_only(gd, zoo):
    from bloonsim.engine.damage import apply_damage

    m, side, rows, ctx = zoo
    r = apply_damage(side, gd, ctx, rows["Ceramic"], 4, "Plasma")
    assert (r.damaged, r.marked_popped) == (True, False)
    assert float(side.bloons.health[rows["Ceramic"]]) == pytest.approx(6.0)
    r = apply_damage(side, gd, ctx, rows["Ceramic"], 6, "Plasma")
    assert r.marked_popped and bool(side.bloons.popped[rows["Ceramic"]])
    assert row_of(side, int(side.bloons.id[rows["Ceramic"]])) is not None  # still there until next tick


def _spike_o_pult_vs(gd, bloons):
    from bloonsim.engine.bloons import bloon_speed

    x, y = _route_xy(gd, D_TOWER)
    m = scenario_match(gd, towers=((_tower_spec("DartMonkey", x, y, (0, 0, 0)),), ()),
                       bloons=(tuple(bloons(bloon_speed)), ()))
    side = m.state.sides[0]
    return m, side, only_tower(side, "DartMonkey")


def test_spike_o_pult_damages_at_most_50_distinct(gd):
    def bloons(speed):
        return [_bloon_spec("Red", D_TOWER - 14 * speed(gd, "Red", 20) * DT) for _ in range(80)]

    m, side, dart = _spike_o_pult_vs(gd, bloons)
    log = ShotLog(side, dart.id)
    n0 = len(bloon_ids(side))
    run(m, 30, log)
    assert len(log.ticks) == 1
    popped = n0 - len(bloon_ids(side)) + sum(bool(side.bloons.popped[row_of(side, i)]) for i in bloon_ids(side))
    assert popped == 50


def test_piercing_ball_dies_on_lead(gd):
    def bloons(speed):
        return [_bloon_spec("Lead", D_TOWER - 14 * speed(gd, "Lead", 20) * DT)]

    m, side, dart = _spike_o_pult_vs(gd, bloons)
    log = ShotLog(side, dart.id)
    run(m, 13, log)
    assert len(log.ticks) == 1
    lead = bloon_ids(side)[0]
    run(m, 3)
    assert projectiles(side, dart.id) == [] or all(not p.alive or p.pierce_left == 0
                                                  for p in projectiles(side, dart.id))
    assert float(side.bloons.health[row_of(side, lead)]) == pytest.approx(1.0)


def test_once_projectile_never_hits_descendants(gd):
    """A Spike-O-Pult ball (pierce 50, Once) pops a Black; the two Pinks it leaves cannot be hit by that ball."""
    def bloons(speed):
        return [_bloon_spec("Black", D_TOWER - 14 * speed(gd, "Black", 20) * DT)]

    m, side, dart = _spike_o_pult_vs(gd, bloons)
    log = ShotLog(side, dart.id)
    run(m, 40, log)
    assert len(log.ticks) == 1
    assert sorted(bloon_type(gd, side, row_of(side, i)) for i in bloon_ids(side)) == ["Pink", "Pink"]


# ---------------------------------------------------------------------------------------------------------------
# Targeting (ES §4)
# ---------------------------------------------------------------------------------------------------------------


def _targeting_fixture(gd, specs):
    from bloonsim.engine.targeting import build_grid

    m = scenario_match(gd, bloons=(tuple(specs), ()))
    side = m.state.sides[0]
    ctx = step_ctx(m, 0)
    build_grid(side, gd, ctx)
    return m, side, ctx


def _find(gd, side, ctx, mode, origin):
    from bloonsim.engine.targeting import find_target

    rows = np.array([row_of(side, i) for i in bloon_ids(side)], dtype=np.int64)
    bid = find_target(side, gd, ctx, rows, mode, origin)
    return None if bid is None else bloon_type(gd, side, row_of(side, bid))


def test_first_least_remaining_distance_ties_to_rbe(gd):
    m, side, ctx = _targeting_fixture(gd, [_bloon_spec("Red", 300.0), _bloon_spec("Pink", 300.0),
                                           _bloon_spec("Rainbow", 250.0)])
    origin = _route_xy(gd, 300.0)
    assert _find(gd, side, ctx, "First", origin) == "Pink"
    assert _find(gd, side, ctx, "Last", origin) == "Rainbow"


def test_strong_uses_file_rbe_not_hp(gd):
    m, side, ctx = _targeting_fixture(gd, [_bloon_spec("Ceramic", 280.0, health=1.0), _bloon_spec("Rainbow", 300.0)])
    assert _find(gd, side, ctx, "Strong", _route_xy(gd, 290.0)) == "Ceramic"


def test_close_picks_smallest_distance(gd):
    m, side, ctx = _targeting_fixture(gd, [_bloon_spec("Red", 150.0), _bloon_spec("Blue", 320.0)])
    origin = _route_xy(gd, 318.0)
    d = {bloon_type(gd, side, r): math.hypot(float(side.bloons.x[r]) - origin[0], float(side.bloons.y[r]) - origin[1])
         for r in range(side.bloons.n)}
    assert d["Blue"] < d["Red"]
    assert _find(gd, side, ctx, "Close", origin) == "Blue"


@pytest.mark.parametrize("bloon,offset,inside", [("MOAB", 125.0, True), ("MOAB", 128.125, True),
                                                 ("MOAB", 128.5, False), ("Ceramic", 100.0, True),
                                                 ("Ceramic", 100.5, False), ("ZOMG", 140.625, True),
                                                 ("BFB", 141.0, False)])
def test_range_includes_hit_addon(gd, bloon, offset, inside):
    """d^2 <= (range + HitAddon)^2 from the bloon centre (inclusive; radius unused): a MOAB 125 from range 100 is in
    range. [merge] HitAddon is world units (MOAB 45 x 0.625 = 28.125, BFB/ZOMG 65 x 0.625 = 40.625; ES §1.5)."""
    from bloonsim.engine.targeting import rows_in_range

    m, side, ctx = _targeting_fixture(gd, [_bloon_spec(bloon, 300.0)])
    bx, by = float(side.bloons.x[0]), float(side.bloons.y[0])
    rows = rows_in_range(side, gd, ctx, bx + offset, by, 100.0, camo_ok=True)
    assert (len(rows) == 1) is inside


def test_camo_detection(gd):
    """Dart 0/0 ignores camo; DartMonkey (0, 0) (Enhanced Eyesight) targets it."""
    for seq, fires in [((), False), ((0, 0), True)]:
        m, side, dart = _tower_with_target(gd, seq=seq, target="Ceramic", target_offset=-20.0, camo=True)
        log = ShotLog(side, dart.id)
        run(m, 30, log)
        assert bool(log.ticks) is fires, seq


# ---------------------------------------------------------------------------------------------------------------
# Upgrades, RNG, placement, sell (ES §6.1, §7.2; placement.md §4; economy_and_rules.md §5)
# ---------------------------------------------------------------------------------------------------------------


def test_upgrade_advances_rng_one_minstd_step(gd):
    from bloonsim.engine.towers import apply_upgrade

    m, side, dart = _tower_with_target(gd)
    s0 = dart.rng_state
    apply_upgrade(side, gd, step_ctx(m, 0), dart, 0, 90.0)
    assert dart.rng_state == minstd_next(s0)
    assert dart.upgrade_seq == (0,)


def test_swapped_in_weapon_is_idle(gd):
    from bloonsim.engine.towers import WeaponPhase, apply_upgrade

    m, side, dart = _tower_with_target(gd, seq=(0, 0))
    run(m, 20)  # fired at least once: the slot is cooling down
    assert dart.weapons[0].phase is not WeaponPhase.IDLE
    apply_upgrade(side, gd, step_ctx(m, 0), dart, 0, 500.0)  # Spike-O-Pult swaps slot 0
    assert dart.weapons[0].phase is WeaponPhase.IDLE and dart.weapons[0].timer == 0.0


def test_reseed_global_order_host_first(gd):
    from bloonsim.engine.towers import reseed_all_towers

    x, y = _route_xy(gd, D_TOWER)
    t0 = tuple(_tower_spec("DartMonkey", x + 20 * i, y) for i in range(2))
    t1 = tuple(_tower_spec("DartMonkey", x + 20 * i, y) for i in range(3))
    m = scenario_match(gd, towers=(t0, t1))
    reseed_all_towers(m.state)
    order = [t for t in m.state.sides[0].towers.values() if t.kind == "tower"] + \
            [t for t in m.state.sides[1].towers.values() if t.kind == "tower"]
    expected = [s for s, _ in tower_reseed_states([0] * 5)]
    assert expected[:2] == [16807, 282475249]
    assert [t.rng_state for t in order] == expected


def test_reseed_happens_at_round_start(gd):
    x, y = _route_xy(gd, D_TOWER)
    m = scenario_match(gd, round=1, towers=((_tower_spec("DartMonkey", x, y),), (_tower_spec("DartMonkey", x, y),)))
    for t in m.state.sides[0].towers.values():
        t.rng_state = 5
    cur = m.state.round.current
    for _ in range(4000):
        m.step()
        if m.state.round.current != cur:
            break
    assert m.state.round.current == cur + 1
    states = [t.rng_state for s in m.state.sides for t in s.towers.values() if t.kind == "tower"]
    assert states == [16807, 282475249]


def _land_spot(gd, mask, fp, dx):
    from bloonsim.data.mask import mask_allows

    for y in range(20, 300, 2):
        for x in range(20, 200, 2):
            if all(mask_allows(mask, fp, float(x + d), float(y)) for d in (0.0, 15.9, dx)):
                return float(x), float(y)
    raise AssertionError("no free land spot found")


@pytest.mark.parametrize("dx,ok", [(16.0, True), (15.9, False)])
def test_dart_overlap(gd, dx, ok):
    from bloonsim.engine.placement import can_place, footprint_of

    side_def = gd.map("park").sides["left"]
    x, y = _land_spot(gd, side_def.mask, footprint_of(gd, "DartMonkey"), 16.0)
    m = scenario_match(gd, towers=((_tower_spec("DartMonkey", x, y),), ()), trust_positions=False)
    res = can_place(m.state.sides[0], gd, "park", "DartMonkey", x + dx, y)
    assert res.ok is ok
    if not ok:
        assert res.reason == "overlap"


def test_sell_value(gd):
    from bloonsim.engine.towers import sell_value

    m, side, dart = _tower_with_target(gd)
    dart.total_spent = 200.0
    assert sell_value(dart, gd, 20) == 160


def test_unknown_task_type_reports_once(gd):
    from bloonsim.data.towers import TaskSpec
    from bloonsim.engine import tasks
    from bloonsim.match.events import EventKind

    m, side, dart = _tower_with_target(gd)
    ctx = step_ctx(m, 0)
    tctx = tasks.TaskContext(side=side, gd=gd, ctx=ctx, owner_player=0, tower=dart)
    for _ in range(3):
        tasks.run_task(TaskSpec(type="WS8_NoSuchTask", params={}), tctx)
    evs = [e for e in m.state.events.events if e.kind is EventKind.UNIMPLEMENTED and e.data["what"] == "WS8_NoSuchTask"]
    assert len(evs) == 1
    run(m, 5)


TOP_TIERS = [(t, seq) for t in ("BananaFarm", "Bloonchipper", "BombTower", "BoomerangThrower", "CobraMonkey",
                                "DartMonkey", "DartlingGun", "GlueGunner", "HeliPilot", "IceTower", "MonkeyAce",
                                "MonkeyApprentice", "MonkeyBuccaneer", "MonkeyEngineer", "MonkeySub",
                                "MonkeyVillage", "MortarTower", "NinjaMonkey", "SniperMonkey", "SpikeFactory",
                                "SuperMonkey", "TackTower")
             for seq in ((0, 0, 0, 0, 1, 1), (1, 1, 1, 1, 0, 0))]


@pytest.mark.parametrize("tower,seq", TOP_TIERS, ids=[f"{t}-{''.join(str(p + 1) for p in s)}" for t, s in TOP_TIERS])
def test_top_tier_tower_runs_against_a_bloon_column(gd, tower, seq):
    """Every 4/2 and 2/4 tower runs 240 ticks next to a mixed column of bloons without crashing (unimplemented
    behaviour must be reported through UNIMPLEMENTED / UNKNOWN_FALLBACK, never raise)."""
    x, y = _route_xy(gd, D_TOWER)
    col = [_bloon_spec(b, D_TOWER - 40.0 - 18.0 * i, camo=c, regrow=g)
           for i, (b, c, g) in enumerate((("Red", False, False), ("Lead", False, False), ("Zebra", True, True),
                                          ("Ceramic", True, True), ("MOAB", False, False), ("BFB", False, False)))]
    m = scenario_match(gd, towers=((_tower_spec(tower, x + 20.0, y, seq),), ()), bloons=(tuple(col), ()))
    run(m, 240)
    assert m.tick == 240
