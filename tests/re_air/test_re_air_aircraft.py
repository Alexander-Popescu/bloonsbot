"""[RE-AIR] Aircraft flight (ES §6.3a), Tower Boost reaching aircraft (ES §9.2) and MoveToTouch (ES §5.2).

Values were read from the 6.24 binary (addresses in bloonsim/engine/aircraft.py)."""

from __future__ import annotations

import math
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

_TESTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_TESTS))
sys.path.insert(0, str(_TESTS / "ws4"))

from conformance._support import point_at, route_def, run, scenario_match, step_ctx  # noqa: E402

from bloonsim.constants import DT  # noqa: E402
from bloonsim.engine import aircraft as air  # noqa: E402
from bloonsim.engine import subtowers  # noqa: E402
from bloonsim.f32 import f32  # noqa: E402
from bloonsim.match.actions import RejectReason  # noqa: E402
from bloonsim.unknowns import UnknownsConfig  # noqa: E402


# ---- pure geometry (no game data) ----------------------------------------------------------------------------------

def test_unit_flight_paths():
    p = air.unit_paths()
    assert [len(x.pts) for x in p] == [402, 402, 201]
    # node 0: vertical figure-8 through the centre (upper loop first), node 1: horizontal, node 2: circle r 0.75
    assert p[0].pts[0] == pytest.approx((0.0, 0.0), abs=1e-6)
    assert min(y for _, y in p[0].pts) == pytest.approx(-1.0, abs=1e-6)
    assert max(abs(x) for x, _ in p[0].pts) == pytest.approx(0.5, abs=1e-6)
    assert max(abs(x) for x, _ in p[1].pts) == pytest.approx(1.0, abs=1e-6)
    assert p[2].pts[0] == pytest.approx((0.75, 0.0), abs=1e-6)
    assert [x.length for x in p] == pytest.approx([6.2829266, 6.2829385, 4.7121897], abs=2e-5)


def test_cpath_move_semantics():
    fp = air.FlightPath.from_points([(0.0, 0.0), (2.0, 0.0), (2.0, 2.0)])
    assert fp.cum == (0.0, 2.0, 4.0)
    assert fp.move(0.0) == ((0.0, 0.0), (0.0, 0.0))  # at the start: no direction
    assert fp.move(1.0) == ((2.0, 0.0), (1.0, 0.0))  # raw (unnormalised) segment direction
    assert fp.move(2.0) == ((2.0, 0.0), (2.0, 0.0))  # hi = first cum >= d
    assert fp.move(3.0) == ((0.0, 2.0), (2.0, 1.0))
    assert fp.move(5.0) == ((0.0, 0.0), (2.0, 2.0))  # past the end


def test_forward_firing_heading_follows_rotation():
    # rotation (deg) = game direction angle + 90; simulator heading 0 = up, clockwise
    assert air.heading_from_rotation(90.0) == pytest.approx(math.pi / 2)  # flying +x
    assert air.heading_from_rotation(0.0) == pytest.approx(0.0, abs=1e-7)  # flying up (-y)
    assert air.heading_from_rotation(180.0) == pytest.approx(math.pi)
    assert air.angle_from_dir(1.0, 0.0) == 90.0 and air.angle_from_dir(0.0, -1.0) == pytest.approx(360.0)


def test_avoid_other_aircraft_push():
    a = SimpleNamespace(kind="aircraft", x=0.0, y=0.0)
    o = SimpleNamespace(kind="aircraft", x=10.0, y=0.0)
    far = SimpleNamespace(kind="aircraft", x=0.0, y=90.0)  # d^2 = 8100 >= 7000: ignored
    side = SimpleNamespace(towers={1: a, 2: o, 3: far})
    air.avoid_other_aircraft(side, a, f32(DT))
    assert a.x == f32(f32(DT) * f32(-10.0 * 35.0)) and a.y == 0.0


def test_move_to_touch_flies_to_target_and_snaps():
    from bloonsim.engine.projectiles import _move_mtt

    p = SimpleNamespace(x=0.0, y=0.0, heading=0.0, private={"mv": {"mtt_target": (3.0, 4.0)}})
    ctx = SimpleNamespace(dt=f32(DT))
    _move_mtt(ctx, p, {"Speed": 60.0})
    assert (p.x, p.y) == pytest.approx((0.6, 0.8), abs=1e-6)
    assert p.heading == pytest.approx(math.atan2(0.6, -0.8))
    for _ in range(10):
        _move_mtt(ctx, p, {"Speed": 60.0})
    assert (p.x, p.y) == (3.0, 4.0)  # overshoot snaps to the target, never terminates


def test_settled_knob_defaults():
    u = UnknownsConfig()
    assert u.aircraft_motion == "binary" and u.return_to_sender_movement == "binary"
    assert u.boosts_affect_aircraft is True and u.aircraft_launch_position == "world_origin"


# ---- real towers -------------------------------------------------------------------------------------------------------

def _setup(gd, tower, seq=(), bloons=()):
    from bloonsim.match.scenario import BloonSpec, TowerSpec

    x, y = point_at(route_def(gd, "park", "left", 0).points, 300.0)
    col = tuple(BloonSpec(type_name=t, route=0, distance=260.0 - 25.0 * i) for i, t in enumerate(bloons))
    m = scenario_match(gd, towers=((TowerSpec(type_name=tower, x=x + 20.0, y=y, upgrade_seq=tuple(seq)),), ()),
                       bloons=(col, ()))
    side = m.state.sides[0]
    t = next(t for t in side.towers.values() if t.type_name == tower)
    plane = next((a for a in side.towers.values() if a.kind == "aircraft"), None)
    return m, side, t, plane


def _cmd(m, gd, t, name, *args):
    return subtowers.tower_command(m.state, gd, step_ctx(m, 0), 0, t.id, name, tuple(args))


@pytest.mark.needs_game_data
def test_ace_flies_figure_eight_around_runway(gd):
    m, side, ace, a = _setup(gd, "MonkeyAce")
    st = air.state(a)
    assert st.mode == air.FOLLOW_PATH and st.path_index == 0 and st.centre == (ace.x, ace.y)
    r, spd = air.radius(gd, a), air.speed(gd, a)
    assert (r, spd) == (120.0, 85.0)
    m.step()
    # path distance advances by speed / radius * dt (path units), position = centre + r * point
    assert st.dist == f32(f32(f32(spd / r) * f32(DT)) + 0.0)
    assert math.hypot(a.x - ace.x, a.y - ace.y) == pytest.approx(spd * DT, rel=1e-3)
    loop = math.ceil(air.unit_paths()[0].length * r / spd / DT)
    xs, ys = [], []
    run(m, loop - 1, lambda _t: (xs.append(a.x - ace.x), ys.append(a.y - ace.y)))
    assert max(map(abs, xs)) <= 0.5 * r + 1e-3 and max(map(abs, ys)) <= r + 1e-3
    assert min(ys) < -0.99 * r and max(ys) > 0.99 * r  # both loops
    assert math.hypot(a.x - ace.x, a.y - ace.y) < spd * DT * 1.5  # back at the runway after one loop


@pytest.mark.needs_game_data
def test_ace_path_change_flies_off_path_then_rejoins(gd):
    m, side, ace, a = _setup(gd, "MonkeyAce")
    st = air.state(a)
    run(m, 30)
    assert _cmd(m, gd, ace, "flight_path", 1) is None
    assert st.path_index == 1 and not st.on_path
    spd = air.speed(gd, a)
    p0 = (a.x, a.y)
    m.step()
    assert math.hypot(a.x - p0[0], a.y - p0[1]) == pytest.approx(spd * DT, rel=1e-3)  # same speed off the path
    for _ in range(1200):
        m.step()
        if st.on_path:
            break
    assert st.on_path
    assert _cmd(m, gd, ace, "flight_mode", "Pursuit") is RejectReason.INVALID_ARGUMENT  # not available


@pytest.mark.needs_game_data
def test_heli_follow_player_moves_to_target(gd):
    m, side, heli, a = _setup(gd, "HeliPilot")
    st = air.state(a)
    assert st.mode == air.FOLLOW_PLAYER and st.move_target == (heli.x, f32(heli.y - 15.0))
    y0 = a.y
    m.step()
    # |v|^2 = 225 > speed 85: step = 85 * (dt * dir)
    assert a.x == heli.x and a.y == f32(y0 + f32(85.0 * f32(f32(DT) * -1.0)))
    tgt = (heli.x - 80.0, heli.y - 60.0)
    assert _cmd(m, gd, heli, "move_target", *tgt) is None
    run(m, 400)
    assert math.hypot(a.x - tgt[0], a.y - tgt[1]) < 1.0
    assert _cmd(m, gd, heli, "move_target") is RejectReason.INVALID_ARGUMENT
    assert _cmd(m, gd, heli, "redeploy") is RejectReason.UNSUPPORTED


@pytest.mark.needs_game_data
def test_heli_patrol_switches_within_20(gd):
    m, side, heli, a = _setup(gd, "HeliPilot")
    st = air.state(a)
    pa, pb = (heli.x - 60.0, heli.y), (heli.x + 10.0, heli.y - 100.0)
    assert _cmd(m, gd, heli, "patrol", *pa, *pb) is None
    assert st.mode == air.PATROL and st.patrol_idx == 0
    seen = []
    run(m, 600, lambda _t: seen.append(st.patrol_idx))
    assert 1 in seen and seen.count(0) > 0
    first = seen.index(1)
    assert first > 0


@pytest.mark.needs_game_data
def test_heli_pursuit_needs_upgrade_and_chases_first_bloon(gd):
    m, side, heli, a = _setup(gd, "HeliPilot", bloons=["Red"] * 3)
    assert _cmd(m, gd, heli, "flight_mode", "Pursuit") is RejectReason.INVALID_ARGUMENT
    m, side, heli, a = _setup(gd, "HeliPilot", seq=(0, 0, 0), bloons=["Ceramic"] * 3)
    st = air.state(a)
    assert air.PURSUIT in air.available_modes(gd, a) and st.mode == air.FOLLOW_PLAYER  # upgrade does not switch
    assert _cmd(m, gd, heli, "flight_mode", "Pursuit") is None
    m.step()  # no target yet: GetStrongestBloon (First comparator, global)
    assert st.pursuit is not None
    r = side.bloons.row_of(st.pursuit)
    d0 = math.hypot(float(side.bloons.x[r]) - a.x, float(side.bloons.y[r]) - a.y)
    run(m, 20)
    assert st.pursuit is not None
    r = side.bloons.row_of(st.pursuit)
    assert r is not None
    assert math.hypot(float(side.bloons.x[r]) - a.x, float(side.bloons.y[r]) - a.y) < d0


@pytest.mark.needs_game_data
def test_carrier_planes_fly_curves_from_the_buccaneer(gd):
    m, side, buc, _ = _setup(gd, "MonkeyBuccaneer", seq=(0, 0, 0, 0, 1, 1), bloons=["Red"] * 3)
    rng0 = buc.rng_state
    for _ in range(400):
        m.step()
        planes = [t for t in side.towers.values() if t.type_name == "AircraftCarrier"]
        if planes:
            break
    a = planes[0]
    st = air.state(a)
    assert st.use_target_path and len(st.curves) == 2 and buc.rng_state != rng0
    assert st.curves[0][0][0] == (buc.x, buc.y)  # C1 starts at the launching tower
    assert a.rng_state != 0 and a.flags.get("rotates_to_target") is not None
    run(m, 400)
    assert 1 <= len([t for t in side.towers.values() if t.type_name == "AircraftCarrier"]) <= 3  # MaxAircraft 3


# ---- Tower Boost reaches aircraft --------------------------------------------------------------------------------------

@pytest.mark.needs_game_data
def test_tower_boost_reaches_aircraft_by_default(game_data_root):
    from ws4_helpers import FakeGD, add_tower, ctx_for, make_state

    from bloonsim.match import powers as mp
    from bloonsim.match.actions import ActivatePower

    fgd = FakeGD(game_data_root)
    ms = make_state(fgd)
    for p in ms.players:
        for t in p.powers:
            t.elapsed = 30.0
    heli = add_tower(ms.sides[0], 1, "HeliPilot", 100, 100)
    plane = add_tower(ms.sides[0], 2, "HeliPilotAircraft", 5000, 5000, kind="aircraft")  # no range test
    plane.parent_id = heli.id
    heli.children.append(plane.id)
    r = mp.activate_power(ms, fgd, ctx_for(ms, fgd, slot=None), 0, ActivatePower("TowerPower_Boost"), 1)
    assert r.accepted
    assert heli.modifiers and plane.modifiers
