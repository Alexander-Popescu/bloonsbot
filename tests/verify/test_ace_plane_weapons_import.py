"""[plane-audit] e10_match17_ceramic (cards, slot 0), fork at the round-8 start (frame 9231, Ace 616 1-1 -> 2-1):
the importer restored the plane's position and flight state (m15-r26) but not its own weapons or tower RNG, so the
fork's plane started every slot IDLE at timer 0 with the parent's RNG (1144108930 vs the record's 470211272) and
fired every dart ring on its first tick (frame 9232: shots 0 / 0 / 0 against the game's 35 / 2 / 281, timers 0
against 1.35 / 0.1667 / 0.0333). With the aircraft record's weapons imported the fork's three slots fire on the
game's ticks for the first 240 frames and the plane stays within 6 units of the recorded loop."""

from __future__ import annotations

import pytest

from tests.conftest import game_data_path

TRACE = (game_data_path("live_sessions") / "e10_match17_ceramic" / "traces" / "validation"
         / "btdb_20261105_180624_cards_Arena_m1.btrace")
T0, SLOT, ACE, N = 9231, 0, 616, 240


@pytest.mark.skipif(not TRACE.is_file(), reason="live session e10_match17_ceramic absent (git-ignored)")
def test_m17_round8_plane_weapons_fire_on_the_game_ticks():
    from bloonsim.fast.rollout import Rollout
    from bloonsim.trace.dataset import open_context
    from bloonsim.trace.position import position_at
    from bloonsim.trace.reader import Trace

    off = int(open_context(str(TRACE)).offset)
    frames = {}
    for fr in Trace.open(TRACE).frames(SLOT):
        if fr.tick > T0 + N + 1:
            break
        if fr.tick >= T0:
            frames[fr.tick] = fr
    pos = position_at(str(TRACE), T0 - off + 1)
    ms = pos.fork()
    plane = next(t for t in ms.sides[SLOT].towers.values() if t.type_name == "AcePlane")
    rec = next(a for a in frames[T0].aircraft if a["parent_id"] == ACE)
    assert plane.rng_state == int(rec["rng"])
    for w in rec["weapons"]:
        ws = plane.weapons[w["slot"]]
        assert int(ws.phase) == int(w["state"]) and ws.shots_this_round == int(w["shots"])
        assert ws.timer == pytest.approx(float(w["timer"]), abs=1e-5)
    pid = plane.id
    r = Rollout(ms, pos.gd, copy=False)
    xy = pos.importer.ctx.xy
    bad = []
    for et in range(T0 - off + 2, T0 - off + 2 + N):
        r.step(1)
        ft = et + off - 1
        p = r.state.sides[SLOT].towers[pid]
        real = next(a for a in frames[ft].aircraft if a["parent_id"] == ACE)
        rx, ry = xy(SLOT, float(real["x"]), float(real["y"]))
        if abs(p.x - rx) > 6.0 or abs(p.y - ry) > 6.0:
            bad.append((ft, "pos", (round(p.x, 1), round(p.y, 1)), (round(rx, 1), round(ry, 1))))
        for w in real["weapons"]:
            if p.weapons[w["slot"]].shots_this_round != int(w["shots"]):
                bad.append((ft, "slot", w["slot"], p.weapons[w["slot"]].shots_this_round, int(w["shots"])))
        if bad:
            break
    assert bad == []
