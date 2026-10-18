"""Heli Pilot flight vs the first real v4 (aircraft) trace.  [VERIFY][fix-air]

``validation/btdb_20261017_213437_bloon_circles_Sandbox_m1.btrace``: Sandbox, bloon_circles, local slot 1 (right
field), one HeliPilot (tower 605, aircraft 606) placed at frame 461. The aircraft record (format v4) gives its
rotation +0xbc, flight mode +0x340 and movement target +0x380 every tick.

* Facing angle: ``tower_placement::make_tower`` 0x100539fcb calls ``CBaseTower::SetAircraftAngle(90)`` @0x1002b21e2
  on every placement (the remote one too, ``CNetworkGameController::HandleEvent<15>`` 0x10021c57f): the Heli starts
  at 90 and keeps it until ``UpdateRotationToTarget`` @0x10029fa6a first turns it (goal d^2 >= 7000, 4.25 rad/s =
  4.05845 degrees per tick; trace ticks 695-738).
* Flight-mode inputs (``trace.inputs._AircraftCommands``): ChangeFlightMode @0x1006cc6a4 at frame 3041
  (LockInPlace) and 3478 (Pursuit), the AircraftPathScreen lock point at 3169.
* Pursuit target: ``CBloonManager::GetStrongestBloon()`` @0x100109400 (``targeting.scan_strength_grid``).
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


def test_pursuit_takes_the_strongest_bloon_ahead_in_its_cell(sgd):
    """``GetStrongestBloon()`` @0x100109400: a Yellow 2 px ahead of a Pink in the same grid cell loses to the Pink
    (strength order within the cell, BloonCompare_DistanceThenStrength across cells), unlike the global First."""
    import numpy as np

    from bloonsim.engine import targeting as T
    from bloonsim.engine.phases import StepContext
    from bloonsim.match.scenario import BloonSpec, PlayerSpec, Scenario, build_state
    from bloonsim.match.config import Loadout, MatchConfig

    cfg = MatchConfig(map_name="bloon_circles", loadouts=(Loadout(("DartMonkey",)), Loadout(("HeliPilot",))),
                      map_sides=("left", "right"), mode="Sandbox", ruleset="Sandbox", sandbox=True)
    for d in range(60, 400, 7):
        sc = Scenario(config=cfg, round=0, time_into_round=0.0,
                      players=(PlayerSpec(0.0, 0.0, 100), PlayerSpec(0.0, 0.0, 100)),
                      bloons=((), (BloonSpec("Pink", 0, float(d)), BloonSpec("Yellow", 0, float(d + 2)))),
                      natural_waves="none", trust_positions=True)
        ms = build_state(sc, sgd)
        side = ms.sides[1]
        ctx = StepContext(ms=ms, gd=sgd, tick=0, slot=1)
        g = T.build_grid(side, sgd, ctx)
        if g.rows.size == 2 and g.keys[0] == g.keys[1]:
            break
    else:
        pytest.fail("no spot with both bloons in one cell")
    b = side.bloons
    pink, yellow = (int(b.id[r]) for r in (0, 1))
    ok = np.ones(g.n, dtype=np.bool_)
    assert int(b.id[T.scan_strength_grid(side, sgd, ctx, g, ok)]) == pink
    assert T.find_target(side, sgd, ctx, g.rows, "First", (0.0, 0.0)) == yellow
    ok[0] = False  # the Pink not eligible (popped / camo ...): the Yellow
    assert int(b.id[T.scan_strength_grid(side, sgd, ctx, g, ok)]) == yellow


# ---- the real trace ---------------------------------------------------------------------------------------------------
def _run(max_ticks: int | None, ignore=()):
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
def whole():
    return _run(None)


def test_flight_commands_derived_from_the_recorded_flight_state(whole):
    """LockInPlace clicked at frame 3041 (patrol := the position at the end of 3040), its lock point set by the
    AircraftPathScreen release at 3169 (the recorded target), Pursuit at 3478; stamps = frame - offset 1."""
    from bloonsim.match.actions import TowerCommand
    from bloonsim.trace.inputs import ordinal_ref

    _, acts, notes = whole
    cmds = [(a.tick, a.player, a.action) for a in acts if isinstance(a.action, TowerCommand)]
    heli = ordinal_ref(0)
    assert cmds == [(3040, 1, TowerCommand(heli, "flight_mode", ("LockInPlace",))),
                    (3168, 1, TowerCommand(heli, "move_target", (391.1454772949219 - 256.0, 164.69544982910156))),
                    (3477, 1, TowerCommand(heli, "flight_mode", ("Pursuit",)))]
    assert any("TowerCommand from the recorded flight state: 2 flight_mode, 1 move_target" in n for n in notes)


def test_whole_trace_matches(whole):
    """All 4703 ticks at tol 0: FollowPlayer (1122 cursor moves; the angle from 90 at placement), LockInPlace (flies
    to the clicked point and holds), Pursuit (GetStrongestBloon's strength-grid pick at 3635 / 3771 / 3772 ...),
    every weapon, bloon and pop. What remains are 1-ulp projectile positions: Heli darts flown past world x 128 (the
    side frame cannot hold the world value) and Quad Dart spawn y (unexplained float32 rounding)."""
    import numpy as np

    rep, _, _ = whole
    assert rep.last_tick == 4703 and not rep.rejected
    bad = []
    for e in rep.scan.values():
        d = e.first
        if d.generic.split(".")[0] == "projectiles" and d.generic.rsplit(".", 1)[-1] in ("x", "y", "px", "py"):
            ulp32 = float(np.spacing(np.float32(abs(float(d.real)))))
            if abs(float(d.real) - float(d.sim)) <= ulp32 * 1.01:
                continue
        bad.append(f"{e.tick}: {d}")
    assert bad == []
