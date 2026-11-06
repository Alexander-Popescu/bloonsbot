"""[boost-import] e10_match17_ceramic (cards, slot 0), fork at frame 16255 inside a Tower Boost (cast 97 ticks
earlier, tracker elapsed 1.617 s of the 12 s window): the importer dropped the running power modifier, so the fork's
Ace plane fired at the base rate (slot 0 every 87 ticks against the game's 49, slot 4 every 152 against 85) and lost
50 lives by 17155 where the game lost none. With the boost's TowerModifier re-created at the tracker's elapsed time
the plane's slots 0 / 4 fire on the game's ticks through the window and after its end (16879), slot 6 for its
first 20 shots, and the lives match."""

from __future__ import annotations

import pytest

from tests.conftest import game_data_path

TRACE = (game_data_path("live_sessions") / "e10_match17_ceramic" / "traces" / "validation"
         / "btdb_20261105_180624_cards_Arena_m1.btrace")
T0, T1, SLOT, ACE = 16255, 17155, 0, 616


@pytest.mark.skipif(not TRACE.is_file(), reason="live session e10_match17_ceramic absent (git-ignored)")
def test_m17_round15_tower_boost_imported_into_the_fork():
    from bloonsim.fast.rollout import Rollout
    from bloonsim.trace.dataset import open_context
    from bloonsim.trace.position import position_at
    from bloonsim.trace.reader import Trace

    off = int(open_context(str(TRACE)).offset)
    frames = {}
    for fr in Trace.open(TRACE).frames(SLOT):
        if fr.tick > T1:
            break
        if fr.tick >= T0:
            frames[fr.tick] = fr
    pos = position_at(str(TRACE), T0 - off + 1)
    ms = pos.fork()
    mods = [t for t in ms.sides[SLOT].tasks.values()
            if getattr(t, "kind", None) == "tower_modifier" and t.power == "TowerPower_Boost"]
    assert len(mods) == 1 and mods[0].duration == pytest.approx(12.0) and mods[0].elapsed == pytest.approx(1.6167, 1e-3)
    pid = next(t.id for t in ms.sides[SLOT].towers.values() if t.type_name == "AcePlane")
    r = Rollout(ms, pos.gd, copy=False)
    sim: dict[int, list[int]] = {}
    real: dict[int, list[int]] = {}
    last_s: dict[int, int] = {}
    last_r: dict[int, int] = {}
    for et in range(T0 - off + 2, T1 - off + 2):
        r.step(1)
        ft = et + off - 1
        p = r.state.sides[SLOT].towers[pid]
        rec = next(a for a in frames[ft].aircraft if a["parent_id"] == ACE)
        for w in rec["weapons"]:
            sl = int(w["slot"])
            for got, last, out in ((int(w["shots"]), last_r, real), (int(p.weapons[sl].shots_this_round), last_s, sim)):
                if got != last.get(sl, got):
                    out.setdefault(sl, []).append(ft)
                last[sl] = got
    assert real[0][:2] == [16258, 16307] and sim[0] == real[0] and sim[4] == real[4]
    # slot 6 needs a target: its first 20 shots (the boosted 3-tick cadence) match; from 16392 the fork's bloons
    # differ (the in-flight projectiles the import drops), so its later shots do not
    assert sim[6][:20] == real[6][:20] and real[6][1] - real[6][0] == 3
    assert r.state.players[SLOT].lives == int(frames[T1].player["lives"]) == int(frames[T0].player["lives"])
