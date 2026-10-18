"""Heli Pilot flight vs the first real v4 (aircraft) trace.  [VERIFY][fix-air]

``validation/btdb_20261017_213437_bloon_circles_Sandbox_m1.btrace``: Sandbox, bloon_circles, local slot 1 (right
field), one HeliPilot (tower 605, aircraft 606) placed at frame 461. The aircraft record (format v4) gives its
rotation +0xbc, flight mode +0x340 and movement target +0x380 every tick.

* Facing angle: ``tower_placement::make_tower`` 0x100539fcb calls ``CBaseTower::SetAircraftAngle(90)`` @0x1002b21e2
  on every placement (the remote one too, ``CNetworkGameController::HandleEvent<15>`` 0x10021c57f): the Heli starts
  at 90 and keeps it until ``UpdateRotationToTarget`` @0x10029fa6a first turns it (goal d^2 >= 7000, 4.25 rad/s =
  4.05845 degrees per tick; trace ticks 695-738).
"""

from __future__ import annotations

import math

import pytest

from bloonsim.engine import aircraft as air
from bloonsim.f32 import f32
from tests.conftest import require_trace, trace_path

pytestmark = pytest.mark.needs_game_data

TRACE = trace_path("validation/btdb_20261017_213437_bloon_circles_Sandbox_m1.btrace")


@pytest.fixture(scope="module")
def sgd():
    from bloonsim.data.gamedata import load_game_data

    return load_game_data(None, "Sandbox", "Sandbox")


def _placed_heli(gd):
    from bloonsim.match.actions import PlaceTower
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match

    cfg = MatchConfig(map_name="bloon_circles", loadouts=(Loadout(("DartMonkey",)), Loadout(("HeliPilot",))),
                      map_sides=("left", "right"), mode="Sandbox", ruleset="Sandbox", sandbox=True)
    m = Match.new(cfg, gd)
    m.submit(1, [PlaceTower("HeliPilot", 132.19769287109375, 78.38106536865234)])  # the trace's spot (world - 256)
    m.step()
    side = m.state.sides[1]
    a = next(t for t in side.towers.values() if t.kind == "aircraft")
    return m, side, a


def test_placed_aircraft_starts_at_90_degrees(sgd):
    m, side, a = _placed_heli(sgd)
    assert m.state.action_results[-1].accepted
    assert a.flags["rotation_deg"] == 90.0 and air.PLACED_AIRCRAFT_ANGLE == 90.0
    # facing (simulator heading) follows the game angle: DegToRad(90 - 90) = +x -> heading pi/2
    assert math.isclose(a.flags["facing"], math.pi / 2.0)


def test_rotation_holds_near_the_goal_and_turns_4_25_rad_per_s_far_away(sgd):
    """d^2 < 7000: no turn (the Heli flies 15 up to pos + (0, -15) at 90 degrees, trace 462-507); far goal: one
    capped step of 4.25 * dt rad towards it per tick (trace 695: 90 -> 85.94155)."""
    from bloonsim.engine.phases import StepContext

    m, side, a = _placed_heli(sgd)
    st = air.state(a)
    ctx = StepContext(ms=m.state, gd=sgd, tick=0, slot=1)
    for _ in range(30):
        air.update_motion(side, sgd, ctx, a, st)
    assert a.flags["rotation_deg"] == 90.0
    st.move_target = (f32(a.x - 60.0), f32(a.y - 80.0))  # d^2 = 10000, goal direction up-left
    air.update_motion(side, sgd, ctx, a, st)
    step = air._rad_to_deg(f32(f32(ctx.dt) * air.TURN_RATE))
    assert math.isclose(90.0 - a.flags["rotation_deg"], step, abs_tol=1e-4)
    assert math.isclose(90.0 - a.flags["rotation_deg"], 4.05845, abs_tol=1e-4)


# ---- the real trace ---------------------------------------------------------------------------------------------------
def _run(max_ticks: int, ignore=()):
    import bloonsim.trace.diff as D  # the setup of ``-m bloonsim.trace.diff`` (main), tol 0
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.trace import inputs as I
    from bloonsim.trace.reader import Trace
    from bloonsim.trace.setup import trace_setup
    from bloonsim.trace.view import Names

    tr = Trace.open(require_trace(TRACE))
    st = trace_setup(tr, load_game_data(), fit_map=False)
    gd = load_game_data(None, st.mode, st.ruleset)
    los = tuple(Loadout(tuple(st.towers[i] or ["DartMonkey"]), tuple(D._rules_powers(list(st.powers[i]), gd, i, [])))
                for i in (0, 1))
    cfg = MatchConfig(map_name=st.map_name, loadouts=los, map_sides=st.map_sides, mode=st.mode, ruleset=st.ruleset,
                      sandbox=True)
    xform = D.rect_xform(tr.match)
    offset = D.sandbox_offset(tr.frames())
    acts, notes = I.derive_actions(tr.frames(), lambda: Names.of_trace(tr), gd, tick_offset=offset,
                                   loadouts=(los[0].towers, los[1].towers), sandbox=True, xform=xform,
                                   classes=lambda: tr.classes, local_slot=tr.match.get("local_slot"))
    rep = D.run_diff(tr.frames(), lambda: Names.of_trace(tr), gd, cfg, acts, offset=offset, tol=0.0,
                     ignore=list(D.SANDBOX_IGNORE) + list(ignore), max_ticks=max_ticks,
                     sim_xform=D.rect_inverse_xform(tr.match), scan=True)
    return rep, acts, notes


@pytest.fixture(scope="module")
def follow_phase():
    return _run(3040)


def test_follow_player_phase_aircraft_bit_exact(follow_phase):
    """Ticks 1-3040 (FollowPlayer, 1122 cursor moves): every aircraft field, the angle included, matches exactly
    (tol 0). Only the 1-ulp dart spawn positions listed below differ (projectiles, not the aircraft)."""
    rep, _, _ = follow_phase
    assert rep.last_tick == 3040
    bad = [e for e in rep.scan.values() if not e.first.generic.startswith("projectiles.")]
    assert bad == [], [f"{e.tick}: {e.first}" for e in bad]
