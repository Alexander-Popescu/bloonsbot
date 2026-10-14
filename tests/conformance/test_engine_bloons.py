"""Bloon engine: speed, health, pop timing, children, regrow (WORK_BREAKDOWN §2 WS2 "Speed", "HP", "Pop timing",
"Children", "Regrow"; ES §3.1-3.6, §8.3)."""

from __future__ import annotations

import pytest

from bloonsim.constants import DT, STATUS_FLAGS
from bloonsim.f32 import f32
from bloonsim.unknowns import UnknownsConfig

from . import _oracle as O
from ._support import assert_confirmed, bloon_ids, bloon_type, pending, row_of, run, scenario_match

pytestmark = pytest.mark.conformance

ORDER = ("Red", "Blue", "Green", "Yellow", "Pink", "Black", "White", "Lead", "Zebra", "Rainbow", "Ceramic", "MOAB",
         "BFB", "ZOMG")


def _spec(type_name, distance, route=0, **kw):
    from bloonsim.match.scenario import BloonSpec

    return BloonSpec(type_name=type_name, route=route, distance=distance, **kw)


def _one_bloon(gd, type_name, distance, *, round=20, route=0, unknowns=None, **kw):
    m = scenario_match(gd, round=round, bloons=((_spec(type_name, distance, route, **kw),), ()), unknowns=unknowns)
    side = m.state.sides[0]
    ids = bloon_ids(side)
    assert len(ids) == 1
    return m, side, ids[0]


def _status(name, **kw):
    from ._support import make_status

    return make_status(name, **kw)


def _new_children(side, before: set[int]):
    return [i for i in bloon_ids(side) if i not in before]


# ---------------------------------------------------------------------------------------------------------------
# Speed (ES §3.1)
# ---------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ORDER)
@pytest.mark.parametrize("r", [1, 20, 31, 32, 40])
def test_bloon_speed_formula(gd, name, r):
    from bloonsim.engine.bloons import bloon_speed

    b = gd.bloons[name]
    exp = O.bloon_speed(b.base_speed, b.speed_multiplier, gd.rules.speed_modifier, r,
                        gd.rules.difficulty_bloon_speed_round, gd.rules.difficulty_bloon_speed_increase_per_round)
    assert bloon_speed(gd, name, r) == pytest.approx(exp, rel=1e-6)


@pending("ARCH§14.1", "rule:speed_modifier", reason="73.5 assumes SpeedModifier 0.05 is what the game uses")
def test_red_speed_is_73_5_up_to_round_31(gd):
    from bloonsim.engine.bloons import bloon_speed

    assert [bloon_speed(gd, "Red", r) for r in (1, 15, 31)] == [pytest.approx(73.5, abs=1e-4)] * 3
    assert_confirmed("ARCH§14.1", gd.rules.speed_modifier)


@pytest.mark.parametrize("r,factor", [(1, 1.0), (85, 1.0), (102, 1.0), (120, 35 / 115 * 6.6)])
def test_late_speed_factor(r, factor):
    from bloonsim.engine.bloons import late_speed_factor

    assert late_speed_factor(r) == pytest.approx(factor, abs=1e-4)
    assert late_speed_factor(120) == pytest.approx(2.009, abs=1e-3)


def test_move_is_one_euler_step(gd):
    from bloonsim.engine.bloons import bloon_speed

    m, side, bid = _one_bloon(gd, "Red", 100.0)
    d0 = float(side.bloons.distance[row_of(side, bid)])
    run(m, 1)
    d1 = float(side.bloons.distance[row_of(side, bid)])
    assert d1 - d0 == pytest.approx(f32(bloon_speed(gd, "Red", 20) * DT), rel=1e-5)


def test_zomg_floor_half_base_speed(gd):
    """A ZOMG slowed to x0.25 still moves at 0.5 x base (ES §3.1 step 5)."""
    from bloonsim.engine.bloons import bloon_speed

    m, side, bid = _one_bloon(gd, "ZOMG", 100.0)
    side.bloons.statuses[bid] = {STATUS_FLAGS["MOABSlow"]: _status("MOABSlow", speed_scale=0.25, remaining=30.0)}
    d0 = float(side.bloons.distance[row_of(side, bid)])
    run(m, 1)
    d1 = float(side.bloons.distance[row_of(side, bid)])
    assert d1 - d0 == pytest.approx(0.5 * bloon_speed(gd, "ZOMG", 20) * DT, rel=1e-4)


# ---------------------------------------------------------------------------------------------------------------
# Health (ES §3.3, §3.6, §8.3; bloons.md §4)
# ---------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name,r,sent,freeplay,hp", [
    ("MOAB", 40, False, False, 920), ("ZOMG", 43, False, False, 23200), ("MOAB", 20, True, False, 100),
    ("BFB", 29, True, False, 350), ("ZOMG", 29, True, False, 2000), ("MOAB", 30, True, False, 200),
    ("Ceramic", 44, False, True, 38), ("Ceramic", 20, False, False, 10), ("Rainbow", 44, False, True, 1),
    ("BFB", 35, False, False, 1820)])
def test_initial_health(gd, name, r, sent, freeplay, hp):
    from bloonsim.engine.bloons import initial_health

    assert initial_health(gd, name, r, sent=sent, freeplay=freeplay) == pytest.approx(hp)


def test_sent_bfb_children_full_health(gd):
    """Children never pass through Add: a sent BFB at r20 has 350 HP; its 4 MOABs have 200 each."""
    from bloonsim.engine.bloons import mark_damage

    m, side, bid = _one_bloon(gd, "BFB", 300.0, route=1, sent=True)
    assert float(side.bloons.health[row_of(side, bid)]) == pytest.approx(350)
    before = set(bloon_ids(side))
    mark_damage(side, row_of(side, bid), 0.0)
    run(m, 1)
    kids = _new_children(side, before)
    assert [bloon_type(gd, side, row_of(side, k)) for k in kids] == ["MOAB"] * 4
    assert [float(side.bloons.health[row_of(side, k)]) for k in kids] == [pytest.approx(200)] * 4


def test_freeplay_ceramic(gd):
    """r44+: natural Ceramic has 38 HP and pops into one Rainbow (ES §3.3, §3.6)."""
    from bloonsim.engine.bloons import mark_damage

    m, side, bid = _one_bloon(gd, "Ceramic", 300.0, round=44)
    assert float(side.bloons.health[row_of(side, bid)]) == pytest.approx(38)
    before = set(bloon_ids(side))
    mark_damage(side, row_of(side, bid), 0.0)
    run(m, 1)
    kids = _new_children(side, before)
    assert [bloon_type(gd, side, row_of(side, k)) for k in kids] == ["Rainbow"]


# ---------------------------------------------------------------------------------------------------------------
# Pop timing (ES §2.2)
# ---------------------------------------------------------------------------------------------------------------


def test_pop_resolves_next_tick_after_one_more_move(gd):
    from bloonsim.engine.bloons import bloon_speed, mark_damage

    m, side, bid = _one_bloon(gd, "Ceramic", 300.0)
    run(m, 1)
    row = row_of(side, bid)
    d0 = float(side.bloons.distance[row])
    mark_damage(side, row, 0.0)  # damage at the end of tick N: marked only
    assert bool(side.bloons.popped[row]) and row_of(side, bid) is not None
    before = set(bloon_ids(side))
    run(m, 1)  # tick N+1: moves once, then pops
    assert row_of(side, bid) is None
    kids = _new_children(side, before)
    assert [bloon_type(gd, side, row_of(side, k)) for k in kids] == ["Rainbow", "Rainbow"]
    moved = f32(d0 + f32(bloon_speed(gd, "Ceramic", 20) * DT))
    dists = sorted(float(side.bloons.distance[row_of(side, k)]) for k in kids)
    assert dists[-1] == pytest.approx(moved, abs=1e-3)  # children at {d - s, d}: the last one at d
    run(m, 1)  # children move from the next tick on
    assert sorted(float(side.bloons.distance[row_of(side, k)]) for k in kids)[-1] > dists[-1]


def test_marked_bloon_at_path_end_leaks_first(gd):
    from bloonsim.engine.bloons import mark_damage
    from bloonsim.engine.paths import side_routes

    length = side_routes(gd, "park", "left", UnknownsConfig().link_flag_underground_bit)[0].length
    m, side, bid = _one_bloon(gd, "Ceramic", float(length) - 0.01)
    run(m, 1)  # leak check first (not yet at the end), then moves past the end
    lives0 = m.state.players[0].lives
    before = set(bloon_ids(side))
    mark_damage(side, row_of(side, bid), 0.0)
    run(m, 1)
    assert m.state.players[0].lives == lives0 - 104  # file RBE, although it was popped
    assert _new_children(side, before) == []


def test_natural_list_counts_top_level_only(gd):
    from bloonsim.engine.bloons import mark_damage

    m, side, bid = _one_bloon(gd, "Blue", 300.0)
    assert side.round.natural_alive == 1 and bool(side.bloons.natural[row_of(side, bid)])
    before = set(bloon_ids(side))
    mark_damage(side, row_of(side, bid), 0.0)
    run(m, 1)
    kid = _new_children(side, before)[0]
    assert not bool(side.bloons.natural[row_of(side, kid)])
    assert side.round.natural_alive == 0


# ---------------------------------------------------------------------------------------------------------------
# Children (ES §3.3)
# ---------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("parent,spacing,offsets", [("Ceramic", 10.0, (-10.0, 0.0)),
                                                    ("MOAB", 20.0, (-40.0, -20.0, 0.0, 20.0)),
                                                    ("Zebra", 6.0, (-6.0, 0.0))])
def test_children_positions_with_explicit_spacing(gd, parent, spacing, offsets):
    """d - floor(n/2)*s + i*s, in ChildBloons order, on the parent's path."""
    from bloonsim.engine.bloons import mark_damage

    u = UnknownsConfig(child_spacing_px={parent: spacing})
    m, side, bid = _one_bloon(gd, parent, 400.0, unknowns=u)
    run(m, 1)
    before = set(bloon_ids(side))
    mark_damage(side, row_of(side, bid), 0.0)
    run(m, 1)
    kids = _new_children(side, before)
    d = max(float(side.bloons.distance[row_of(side, k)]) for k in kids) - offsets[-1]
    got = [float(side.bloons.distance[row_of(side, k)]) - d for k in kids]
    assert got == [pytest.approx(o, abs=1e-3) for o in offsets]
    assert [bloon_type(gd, side, row_of(side, k)) for k in kids] == list(gd.bloons[parent].children)


@pytest.mark.parametrize("parent,expect", [("Ceramic", 15.0), ("MOAB", 20.0), ("Zebra", 12.15), ("Rainbow", 15.0)])
def test_children_default_spacing_is_game_confirmed(gd, parent, expect):
    # [RE-BLOONS] was pending on ES#20 (lldb); CONFIRMED statically: half the Scale^2-scaled compound-sprite width,
    # capped at 20 (PopBloon @0x10010b2a5-0x10010b310)
    from bloonsim.engine.bloons import mark_damage

    m, side, bid = _one_bloon(gd, parent, 400.0)
    run(m, 1)
    before = set(bloon_ids(side))
    mark_damage(side, row_of(side, bid), 0.0)
    run(m, 1)
    ds = sorted(float(side.bloons.distance[row_of(side, k)]) for k in _new_children(side, before))
    assert ds[1] - ds[0] == pytest.approx(expect, abs=1e-3)


def test_children_inherit_hit_memory(gd):
    from bloonsim.engine.bloons import mark_damage

    m, side, bid = _one_bloon(gd, "MOAB", 400.0)
    side.bloons.hit_ring[bid] = [987654]
    before = set(bloon_ids(side))
    mark_damage(side, row_of(side, bid), 0.0)
    run(m, 1)
    for k in _new_children(side, before):
        assert 987654 in side.bloons.hit_ring.get(k, [])
        assert bid in side.bloons.moab_ancestors.get(k, [])  # a MOAB-class parent adds its own id


# ---------------------------------------------------------------------------------------------------------------
# Regrow (ES §3.5)
# ---------------------------------------------------------------------------------------------------------------


def _regrow_ticks(gd, status: str | None, max_ticks: int = 900) -> int | None:
    from bloonsim.engine.bloons import mark_damage

    m, side, bid = _one_bloon(gd, "Yellow", 5.0, regrow=True)
    before = set(bloon_ids(side))
    mark_damage(side, row_of(side, bid), 0.0)
    pop_tick = m.tick
    run(m, 1)
    green = _new_children(side, before)
    assert [bloon_type(gd, side, row_of(side, g)) for g in green] == ["Green"]
    gid = green[0]
    if status:
        side.bloons.statuses.setdefault(gid, {})[STATUS_FLAGS[status]] = _status(status, speed_scale=0.0)
    for _ in range(max_ticks):
        t = m.tick
        run(m, 1)
        yellows = [i for i in bloon_ids(side) if i not in before and bloon_type(gd, side, row_of(side, i)) == "Yellow"
                   and int(side.bloons.spawn_round[row_of(side, i)]) == 20]
        if yellows:
            return t - pop_tick
        if not bloon_ids(side):
            return None
    return None


def test_regrow_three_seconds(gd):
    n = _regrow_ticks(gd, None)
    assert n is not None and abs(n - O.ticks_until(3.0)) <= 1


@pending("ES#22", "const:REGROW_INTERVAL_S", reason="exact tick of the first regrow after a pop")
def test_regrow_exact_181(gd):
    n = _regrow_ticks(gd, None)
    assert n == 181
    assert_confirmed("ES#22", n)


def test_regrow_glued_takes_twice_as_long(gd):
    # [RE-BLOONS] the regen timer also runs at the spawned type and while marked popped (CRegenStatusEffect::Process,
    # CONFIRMED), so the Green inherits one full-rate tick (= two glued ticks) from the popped Yellow
    n = _regrow_ticks(gd, "Glue")
    assert n is not None and abs(n - (2 * O.ticks_until(3.0) - 4)) <= 2


def test_regrow_paused_while_frozen(gd):
    assert _regrow_ticks(gd, "Ice", max_ticks=500) is None


def test_regrow_never_above_spawned_type(gd):
    m, side, bid = _one_bloon(gd, "Green", 5.0, regrow=True)
    run(m, 400)
    # the scenario's next round (21) starts after its timer; its bloons are not part of this check
    mine = [i for i in bloon_ids(side) if int(side.bloons.spawn_round[row_of(side, i)]) == 20]
    assert {bloon_type(gd, side, row_of(side, i)) for i in mine} == {"Green"}
