"""[kill-truth-gid] e10_match9b t38485: positions of one pass keep their own importer view (tower ids, last frame) at
their own tick, so tools/kill_truth diffs his recorded inputs against his board at the gate, not at a later tick."""

from __future__ import annotations

import pytest

from tests.conftest import game_data_path

TRACE = (game_data_path("live_sessions") / "e10_match9b" / "traces" / "validation"
         / "btdb_20261105_005539_park_Arena_m1.btrace")


@pytest.mark.skipif(not TRACE.is_file(), reason="live session e10_match9b absent (git-ignored)")
def test_t38485_view_frozen_at_its_tick() -> None:
    from bloonsim.trace.position import positions_at

    poss = positions_at(TRACE, (38485, 38700))
    p = poss[38485]
    imp = p.importer
    him = p.opponent
    held = {int(t.id) for t in p.state.sides[him].towers.values() if t.kind == "tower"}
    # every game id the view maps lands on a tower the fork base holds, and every held tower is mapped
    assert {s for s in imp.tower_ids[him].values() if s in held} == held
    assert all(s in held for s in imp.tower_ids[him].values())
    assert imp.engine_tick(int(imp.prev[him].tick)) <= 38485
    names = sorted(t.type_name for t in p.state.sides[him].towers.values() if t.kind == "tower")
    assert names.count("SniperMonkey") == 3 and len(names) == 6
    # ours: 8 placed towers as in the trace (the 3 AcePlanes are aircraft, not towers)
    ours = [t for t in p.state.sides[p.player].towers.values() if t.kind == "tower"]
    assert len(ours) == 8
