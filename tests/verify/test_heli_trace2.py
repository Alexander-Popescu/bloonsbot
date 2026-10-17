"""Heli Pilot aircraft vs the real game.  [VERIFY][tv2-heli]

Real-game values from ``btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace`` (Sandbox, wattle_resorts, local
slot 1 = right field, screen x - 256 = sim x). Tower 644 (aircraft 645): placed 26934, 4/0 at 27598, 4/2 at 27856,
sold 28654; tower 646 (aircraft 647): placed 28817, 0/4 at 29192, 2/4 at 29233, sold 29630. The aircraft is not in
the trace's tower list: its position is read from its MultiFire origins and machine-gun spawns.

Checked against the trace (scratch harness, isolated tower + the trace's bloons): dart / rocket / machine-gun spawn,
direction, speed, pierce, cut-off; weapon cadence through every upgrade; Downdraft cadence; tower RNG; FollowPlayer
motion after placement; Pursuit flight. No simulator change was needed; these tests pin the matched behaviour.
"""

from __future__ import annotations

import math

import pytest

from bloonsim.engine import aircraft as air
from bloonsim.engine.phases import StepContext
from bloonsim.engine.towers import WeaponPhase
from bloonsim.f32 import f32

pytestmark = pytest.mark.needs_game_data


@pytest.fixture(scope="module")
def sgd():
    from bloonsim.data.gamedata import load_game_data

    return load_game_data(None, "Sandbox", "ClassicRules")


def _scenario(gd, tower_xy, seq, bloons=()):
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state

    cfg = MatchConfig(map_name="wattle_resorts", loadouts=(Loadout(("DartMonkey",)), Loadout(("HeliPilot",))),
                      map_sides=("left", "right"), mode="Sandbox", ruleset=gd.rules.ruleset, sandbox=True)
    tw = TowerSpec("HeliPilot", tower_xy[0], tower_xy[1], tuple(seq))
    sc = Scenario(config=cfg, round=0, time_into_round=0.0,
                  players=(PlayerSpec(0.0, 0.0, 100), PlayerSpec(0.0, 0.0, 100, towers=(tw,))),
                  bloons=((), tuple(bloons)), natural_waves="none", trust_positions=True)
    ms = build_state(sc, gd)
    side = ms.sides[1]
    heli = next(t for t in side.towers.values() if t.kind == "tower")
    a = next(t for t in side.towers.values() if t.kind == "aircraft")
    return Match.from_state(ms, gd), side, heli, a


def test_placement_follow_player_bit_exact(sgd):
    """Tower 646 placed at tick 28817: the heli flies to pos + (0, -15) at 85 (step = min(|v|^2, speed) * dt * v/|v|).
    Its MultiFire origins at 28818 / 28840 are the positions after 1 / 23 motions (bit-exact)."""
    m, side, heli, a = _scenario(sgd, (206.21820068359375, 257.85455322265625), ())
    st = air.state(a)
    assert st.mode == air.FOLLOW_PLAYER and air.speed(sgd, a) == 85.0
    ctx = StepContext(ms=m.state, gd=sgd, tick=0, slot=1)
    seen = {}
    for n in range(1, 24):
        air.update_motion(side, sgd, ctx, a, st)
        seen[n] = (a.x, a.y)
    assert seen[1] == (f32(206.21820068359375), f32(256.4378967285156))
    assert seen[23] == (f32(206.21820068359375), f32(245.08509826660156))


def test_pursuit_follows_the_real_flight(sgd):
    """Aircraft 645 (4/2, Bigger Jets 120) in Pursuit from tick 28529 chasing the only bloon, ZOMG 3558."""
    from bloonsim.match.scenario import BloonSpec

    zomg = BloonSpec("ZOMG", 0, 229.4257354736328, health=1217.0)
    m, side, heli, a = _scenario(sgd, (203.3636474609375, 242.36135864257812), (0, 0, 0, 0, 1, 1), (zomg,))
    st = air.state(a)
    a.x, a.y = f32(52.368133544921875), f32(306.8350830078125)  # real position at the end of tick 28528
    assert air.PURSUIT in air.available_modes(sgd, a)
    air.set_flight_mode(a, st, air.PURSUIT)
    st.pursuit = air._pursuit_target(side, sgd, StepContext(ms=m.state, gd=sgd, tick=0, slot=1), a)
    for ws in a.weapons:  # flight only: no shots (they would not change the ZOMG's path in 125 ticks anyway)
        if ws is not None:
            ws.enabled = False
    real = {28557: (104.4415283203125, 286.23736572265625), 28593: (170.57244873046875, 257.7786865234375),
            28620: (218.76898193359375, 233.46595764160156), 28653: (228.722900390625, 225.56076049804688)}
    for t in range(28529, 28654):
        if t in real:
            assert math.hypot(a.x - real[t][0], a.y - real[t][1]) < 1e-3, t  # f32 world-vs-side rounding only
        m.step()


def test_apache_cuts_the_running_dart_cooldown(sgd):
    """Trace 644: darts every 22 ticks at 2/0 (CooldownTime 0.35); Apache bought at 27598, 19 ticks after the 27579
    volley -> next volley at 27599 (the shortened 0.1 s cooldown is already over), then every 7 ticks."""
    from bloonsim.match.actions import UpgradeTower
    from bloonsim.match.scenario import BloonSpec

    zomg = BloonSpec("ZOMG", 0, 229.4257354736328, health=1e7)
    m, side, heli, a = _scenario(sgd, (203.3636474609375, 242.36135864257812), (0, 0, 0), (zomg,))
    st = air.state(a)
    b = side.bloons
    a.x, a.y = f32(float(b.x[0]) + 30.0), f32(float(b.y[0]))
    air.set_flight_mode(a, st, air.LOCK_IN_PLACE)
    for i, ws in enumerate(a.weapons):
        if ws is not None and i != 0:
            ws.enabled = False
    ws0 = a.weapons[0]
    ws0.phase, ws0.timer = WeaponPhase.WINDUP, 0.0
    fires = []
    for n in range(60):
        st.move_target = (f32(float(b.x[0]) + 30.0), f32(float(b.y[0])))
        if n == 19:
            m.submit(1, [UpgradeTower(heli.id, 0)], at_tick=m.state.tick)
        shots = ws0.shots_this_round
        m.step()
        ws0 = a.weapons[0]
        if ws0.shots_this_round != shots:
            fires.append(n)
    assert fires[:4] == [0, 20, 27, 34]
