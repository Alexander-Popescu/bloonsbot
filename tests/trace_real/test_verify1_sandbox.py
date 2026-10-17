"""Regression tests for the fixes found by diffing the real Sandbox trace (branch verify1).

Most tests pin numbers read from the trace and do not need it; the end-to-end check skips when the (git-ignored)
trace file is absent."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from bloonsim.f32 import f32

TRACE = Path("/Users/alex/Documents/Programming Projects/bloonsBot/game_data/traces/"
             "btdb_20261017_001524_p99111_m1.btrace")


@pytest.fixture(scope="module")
def gd_sandbox():
    from bloonsim.data.gamedata import load_game_data

    return load_game_data(None, "Sandbox", "Sandbox")


def _sandbox_match(gd, towers=("SuperMonkey", "BoomerangThrower", "MonkeyBuccaneer", "BombTower")):
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match

    cfg = MatchConfig(map_name="snowy_castle", loadouts=(Loadout(("DartMonkey",)), Loadout(tuple(towers))),
                      mode="Sandbox", ruleset="Sandbox", sandbox=True)
    return Match.new(cfg, gd)


# ---- bloon BaseSpeed scale (CBloonFactory::Create @0x100082bb3) ----------------------------------------------------
def test_bloon_base_speed_is_scaled_by_9_14(gd_sandbox):
    from bloonsim.data.units import BLOON_SPEED_SCALE

    assert BLOON_SPEED_SCALE == f32(9.0 / 14.0)  # 0x3f249249
    assert gd_sandbox.bloons["Red"].base_speed == 45.0
    assert gd_sandbox.bloons["Red"].speed_multiplier == 1.0


@pytest.mark.parametrize("bloon,first_tick", [
    ("Red", 0.7874999642372131),  # real trace tick 207, first frame of a Sandbox Red (45 x 1.05 / 60)
])
def test_first_tick_distance_matches_the_trace(gd_sandbox, bloon, first_tick):
    from bloonsim.trace.inputs import sandbox_first_step

    assert sandbox_first_step(gd_sandbox, bloon) == pytest.approx(first_tick, rel=1e-6)


# ---- MatchConfig.sandbox ----------------------------------------------------------------------------------------------
def test_sandbox_allows_four_tower_types_and_no_rounds(gd_sandbox):
    m = _sandbox_match(gd_sandbox)
    m.step(60 * 10)
    assert m.state.sides[1].round.round == 0 and m.state.round.current == 0
    assert not m.state.round.timers


def test_sandbox_spawn_moves_in_its_first_tick_and_lives_stop_at_zero(gd_sandbox):
    from bloonsim.match import actions as A

    m = _sandbox_match(gd_sandbox)
    m.submit(1, [A.SandboxSpawn("Red", camo=True)])
    m.step()
    b = m.state.sides[1].bloons
    assert b.n == 1 and bool(b.sent[0]) and bool(b.camo[0])
    assert float(b.distance[0]) == pytest.approx(0.7874999642372131, rel=1e-6)
    m.state.players[1].lives = 1
    m.submit(1, [A.SandboxSpawn("ZOMG")])
    m.step(60 * 120)
    assert m.state.players[1].lives == 0 and not m.state.players[1].game_over and m.result is None


def test_sandbox_spawn_rejected_outside_sandbox():
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.match import actions as A
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match

    gd = load_game_data()
    m = Match.new(MatchConfig(map_name="snowy_castle", loadouts=(Loadout(("DartMonkey",)), Loadout(("DartMonkey",)))),
                  gd)
    m.submit(1, [A.SandboxSpawn("Red")])
    m.step()
    assert m.state.sides[1].bloons.n == 0
    assert not m.state.action_results[-1].accepted


def test_sandbox_never_blocks_on_cash(gd_sandbox):
    from bloonsim.match import actions as A

    m = _sandbox_match(gd_sandbox)
    m.state.players[1].cash = 0.0
    m.submit(1, [A.PlaceTower("SuperMonkey", 168.81817626953125, 206.61363220214844)])
    m.step()
    assert m.state.action_results[-1].accepted
    assert m.state.players[1].cash < 0


# ---- launch position (CBaseTower::GetLaunchPosition @0x1002b25ac) ------------------------------------------------------
def test_super_monkey_fire_position(gd_sandbox):
    from bloonsim.data.fire_position import fire_position

    assert fire_position(gd_sandbox.root, "SuperMonkey", 0, 0) == (9.0, -6.0)
    assert fire_position(gd_sandbox.root, "BombTower", 0, 0, "BombTower.json") == (0.0, -18.0)


def test_launch_position_rotates_the_offset(gd_sandbox):
    from bloonsim.engine.towers import TowerState
    from bloonsim.engine.weapons import launch_position

    t = TowerState(id=1, type_name="SuperMonkey", x=100.0, y=100.0, owner=1)
    t.flags["rot_game"] = 0.0
    x, y = launch_position(gd_sandbox, t)
    assert (x, y) == pytest.approx((109.0, 94.0), abs=1e-4)
    t.flags["rot_game"] = 90.0  # a = 90 deg + atan2(-6, 9): (6, 9) after rotation
    x, y = launch_position(gd_sandbox, t)
    assert (x, y) == pytest.approx((106.0, 109.0), abs=1e-4)
    assert math.hypot(x - 100.0, y - 100.0) == pytest.approx(math.hypot(9, 6), rel=1e-6)


# ---- end to end -------------------------------------------------------------------------------------------------------
@pytest.mark.slow
@pytest.mark.skipif(not TRACE.exists(), reason="real Sandbox trace not present (git-ignored)")
def test_real_sandbox_trace_matches_up_to_the_aircraft_carrier():
    """Ticks 1..2553 match (projectiles ignored from 2554: the Buccaneer 4/0 carrier's aircraft is tower-specific
    work); 2554..2574 match apart from projectiles."""
    from bloonsim.trace import diff

    args = [str(TRACE), "--mode", "Sandbox", "--ruleset", "Sandbox", "--max-ticks", "2553"]
    assert diff.main(args) == 0
