"""[m15-r26] e10_match15_ceramic (LOSS r30): the survival scan called the NATURAL round 26 "loses 52 of 52 (dead)"
while the game lost 0 lives with the same board (Chippers 2-4 / 2-3 / 2-1 / 0-3 + Ace 2-3). The fork of the live
position at our round-26 start (slot 0, frame 36012) diverges in two ways, both reproduced here:

1. the Ace plane's flight state is not restored (``AirState`` fresh: ``dist`` 0 / ``vel`` 0 while the record says
   ``dist`` 2.34, path 0, mode 1): the first ``_on_path`` step jumps the plane to the path start and its dart rings
   cross the track at the wrong times (first diverging pop: the sim's darts never pop the round-25 tail Red at
   36033, Chipper 381 shreds it at 36041; then the darts hit the Ceramics 20 times by 36168 against the game's 9);
2. the game used Tower Boost at t36968 (act.jsonl seq 1198), which the no-action forecast lacks.

Forecast from the fork, 1,300 ticks: as-is dead at 37178 (round 27 spawned at 37130, the game's at 37251); plane
restored: dead at 37208; Boost only: 16 lives lost by 37300; plane restored + Boost: 0 lives lost, 170 / 186 / 65 /
22 bloons at 37000 / 37100 / 37200 / 37300 against the game's 170 / 203 / 80 / 24. The importer should call
:func:`bloonsim.engine.aircraft.restore_flight` from the aircraft record (``live/importer.py:_aircraft``)."""

from __future__ import annotations

import pytest

from tests.conftest import game_data_path

TRACE = (game_data_path("live_sessions") / "e10_match15_ceramic" / "traces" / "validation"
         / "btdb_20261105_155657_battle_sands_Arena_m1.btrace")
T0, SLOT, ACE, BOOST_TICK = 36012, 0, 613, 36968


def test_restore_flight_sets_the_recorded_path_state():
    from bloonsim.engine.aircraft import AirState, restore_flight
    from bloonsim.engine.towers import TowerState

    t = TowerState(id=1, type_name="AcePlane", x=0.0, y=0.0)
    assert restore_flight(t, mode=1, path_index=0, on_path=True, dist=2.34, vel=(-0.02, 1.0)) is None
    t.flags["air"] = AirState(centre=(117.6, 174.6))
    st = restore_flight(t, mode=1, path_index=0, on_path=True, dist=2.34, vel=(-0.02, 1.0))
    assert st is t.flags["air"] and st.mode == 1 and st.path_index == 0 and st.on_path
    assert st.dist == pytest.approx(2.34, abs=1e-6) and st.vel[1] == 1.0 and st.centre == (117.6, 174.6)


@pytest.mark.slow
@pytest.mark.skipif(not TRACE.is_file(), reason="live session e10_match15_ceramic absent (git-ignored)")
def test_m15_round26_holds_with_the_plane_restored_and_the_boost():
    from bloonsim.engine.aircraft import restore_flight
    from bloonsim.fast.rollout import Rollout
    from bloonsim.match.actions import ActivatePower
    from bloonsim.trace.dataset import open_context
    from bloonsim.trace.position import position_at
    from bloonsim.trace.reader import Trace

    off = int(open_context(str(TRACE)).offset)
    frames = {}
    for fr in Trace.open(TRACE).frames(SLOT):
        if T0 <= fr.tick <= T0 + 1300:
            frames[fr.tick] = fr
    air = next(a for a in frames[T0].aircraft if a["parent_id"] == ACE)
    pos = position_at(str(TRACE), T0 - off + 1)
    ms = pos.fork()
    plane = next(t for t in ms.sides[SLOT].towers.values() if t.type_name == "AcePlane")
    # the importer restores the recorded flight state itself now (importer._aircraft -> restore_flight): the fork's
    # plane starts at the recorded dist, not the fresh 0 that flew the wrong half of the loop
    assert abs(plane.flags["air"].dist - float(air["dist"])) < 1e-6
    restore_flight(plane, mode=air["mode"], path_index=air["path_index"], on_path=bool(air["on_path"]),
                   dist=air["dist"], vel=(air["vel_x"], air["vel_y"]))
    pid = plane.id
    r = Rollout(ms, pos.gd, copy=False)
    r.submit(SLOT, ActivatePower(power="TowerPower_Boost"), at_tick=BOOST_TICK - off + 1)
    xy = pos.importer.ctx.xy
    far = []
    for et in range(T0 - off + 2, T0 - off + 2 + 1300):
        r.step(1)
        ft = et + off - 1
        if ft <= T0 + 120 and ft % 30 == 0:  # the plane flies the recorded loop (not the path start)
            p = r.state.sides[SLOT].towers[pid]
            real = next(a for a in frames[ft].aircraft if a["parent_id"] == ACE)
            rx, ry = xy(SLOT, float(real["x"]), float(real["y"]))
            if abs(p.x - rx) > 6.0 or abs(p.y - ry) > 6.0:
                far.append((ft, (round(p.x, 1), round(p.y, 1)), (round(rx, 1), round(ry, 1))))
        if r.over:
            break
    assert far == []
    assert not r.over and r.state.players[SLOT].lives == frames[T0 + 1300].player["lives"] == 52
