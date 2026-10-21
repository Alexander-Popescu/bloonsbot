"""A Heli in Pursuit follows a pursued bloon that regrows (audit item 1 / R8).  [VERIFY][p-pursuit]

Binary: ``SPursuitInfo::HandleEvent(CBloonUpgradedEvent)`` @0x1002b07d4 moves the pursuit target (+0x40) to the new
bloon when the event names the old one; ``CBloonManager::UpgradeBloon`` sends it with the regrown bloon at +0x10.
Session P (``validation/btdb_20261021_163615_wattle_resorts_Assault_m1.btrace``, field 1, tick 16809): the pursued
regrow Yellow 4359 regrows into the Pink 4429 in the bloon phase and the Heli's step that tick, (0.1136, -1.9968), is
the Pursuit step toward 4429's new position (331.891, 29.514) from (367.4485, 296.2026): no step-0 re-pick. Before
the fix the sim dropped the target (``_live_row``: the old bloon is no longer alive), stood still that tick and
re-picked, 2 px behind the game from then on (lives 123 vs 119 at 17641).

A popped target is still dropped and re-picked with a zero step (audit item 1: 59 of 59 changes in the bloon_circles
v4 trace and 70 of 70 in session S); only the regrow redirects.

Synthetic check here (Python and the C++ full engine, no trace needed): a 2/0 Heli in Pursuit of a regrow Blue
(history Green -> Blue, regrow timer one tick short of 3 s) 250 px away. In the first tick the Blue regrows into a
Green with a new id; the pursuit is that id and the Heli flew toward it (a full-speed step). The two engines agree on
the digest after the tick and after 30 more.
"""

from __future__ import annotations

import math

import pytest

from bloonsim.engine import aircraft as air
from bloonsim.f32 import f32

pytestmark = pytest.mark.needs_game_data

HELI_XY = (120.0, 300.0)
BLOON_DISTANCE = 20.0


def _build(gd, core: str):
    from bloonsim.engine import bloons as eb
    from bloonsim.engine.phases import StepContext
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state

    cfg = MatchConfig(map_name="park", loadouts=(Loadout(("HeliPilot",)), Loadout(("HeliPilot",))), seed=0,
                      core=core)
    tw = TowerSpec("HeliPilot", HELI_XY[0], HELI_XY[1], (0, 0))  # 2/0: Pursuit available
    sc = Scenario(config=cfg, round=1, time_into_round=0.0,
                  players=(PlayerSpec(0.0, 0.0, 100, towers=(tw,)), PlayerSpec(0.0, 0.0, 100)),
                  natural_waves="none", trust_positions=True)
    ms = build_state(sc, gd)
    for p in ms.players:
        p.lives = 10 ** 6
    side = ms.sides[0]
    ctx = StepContext(ms=ms, gd=gd, tick=0, slot=0)
    bid = eb.add_bloon(side, gd, ctx, "Blue", sent=False, camo=False, regrow=True)
    b = side.bloons
    row = b.row_of(bid)
    order = list(gd.bloon_order)
    b.spawned_type_idx[row] = order.index("Green")
    b.regrow_history[bid] = (order.index("Green"), order.index("Blue"))
    b.distance[row] = f32(BLOON_DISTANCE)
    import numpy as np

    eb._update_positions(side, eb.field_routes(side, gd, ctx), np.array([row]), eb.tables(gd).can_go_underground)
    b.regrow_timer[row] = f32(2.995)
    a = next(t for t in side.towers.values() if t.kind == "aircraft")
    st = air.state(a)
    assert air.PURSUIT in air.available_modes(gd, a)
    air.set_flight_mode(a, st, air.PURSUIT)
    st.pursuit = bid
    for ws in a.weapons:  # flight only
        if ws is not None:
            ws.enabled = False
    return Match.from_state(ms, gd), side, a, bid


def _pursuit_step(ax: float, ay: float, bx: float, by: float, spd: float, dt: float) -> tuple[float, float]:
    """ES §6.3a Pursuit: ``v = bloon - pos + (m, m)``, ``m = f32(1 / clamp(40 - |v|, 0.1f, 0.5)) * 4.8f``; generic
    move ``s = min(|v|^2, speed)``, ``pos += s * dt * v / |v|`` (float32)."""
    vx, vy = f32(bx - ax), f32(by - ay)
    ln = f32(math.sqrt(f32(f32(vx * vx) + f32(vy * vy))))
    c = min(max(float(f32(air.PURSUIT_STANDOFF - ln)), air.PURSUIT_CLAMP_LO), air.PURSUIT_CLAMP_HI)
    m = f32(f32(1.0 / c) * air.PURSUIT_FACTOR)
    vx, vy = f32(m + vx), f32(m + vy)
    ln = f32(math.sqrt(f32(f32(vx * vx) + f32(vy * vy))))
    s = min(float(f32(ln * ln)), spd)
    return f32(ax + f32(f32(s * f32(dt * f32(vx / ln))))), f32(ay + f32(f32(s * f32(dt * f32(vy / ln)))))


def test_pursuit_follows_the_regrown_bloon(gd):
    from bloonsim.constants import DT

    m, side, a, old = _build(gd, "py")
    st = air.state(a)
    x0, y0 = a.x, a.y
    m.step()
    b = side.bloons
    live = [i for i in range(b.n) if b.alive[i]]
    assert len(live) == 1
    row = live[0]
    new = int(b.id[row])
    assert new != old and gd.bloon_order[int(b.type_idx[row])] == "Green"
    assert st.pursuit == new, "the pursuit target is the regrown bloon (CBloonUpgradedEvent), not dropped"
    assert (a.x, a.y) != (x0, y0), "no step-0 re-pick: the Heli flew in the regrow tick"
    # the step is the Pursuit step toward the regrown bloon's position (the bloon phase ran before the aircraft's)
    bx, by = float(b.x[row]), float(b.y[row])
    assert (a.x, a.y) == _pursuit_step(x0, y0, bx, by, air.speed(gd, a), f32(DT))


def test_popped_target_is_dropped_and_repicked_with_a_zero_step(gd):
    """The pop case stays as the traces show it: the target flagged popped is dropped before UpdateMotion and the
    re-pick does not move the Heli that tick."""
    from bloonsim.engine.phases import StepContext

    m, side, a, old = _build(gd, "py")
    st = air.state(a)
    b = side.bloons
    row = b.row_of(old)
    b.regrow_timer[row] = f32(0.0)  # no regrow this tick
    b.popped[row] = True
    x0, y0 = a.x, a.y
    ctx = StepContext(ms=m.state, gd=gd, tick=0, slot=0)
    air.update_motion(side, gd, ctx, a, st)
    assert st.pursuit is None and (a.x, a.y) == (x0, y0)


def test_cpp_full_engine_agrees(gd):
    from bloonsim import fast
    from bloonsim.match.snapshot import state_digest

    if not fast.available():
        pytest.skip("bloonsim._cfull is not built (python tools/build_core.py)")
    py, _, a_py, _ = _build(gd, "py")
    cf, _, _, _ = _build(gd, "cpp_full")
    assert cf._full_tick(), "the scenario must run natively (aircraft are a supported state)"
    py.step()
    cf.step()
    assert state_digest(py.state) == state_digest(cf.state)  # (the export refreshes the Python view of the state)
    a_cf = next(t for t in cf.state.sides[0].towers.values() if t.kind == "aircraft")
    live = [int(cf.state.sides[0].bloons.id[i]) for i in range(cf.state.sides[0].bloons.n)
            if cf.state.sides[0].bloons.alive[i]]
    assert air.state(a_cf).pursuit == air.state(a_py).pursuit == live[0]
    assert (a_cf.x, a_cf.y) == (a_py.x, a_py.y) != HELI_XY
    py.step(30)
    cf.step(30)
    assert state_digest(py.state) == state_digest(cf.state)
