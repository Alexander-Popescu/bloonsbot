"""[archived from tests/live/test_memobs_trace.py at bbeff39a] The tests of that file that need ``bloonsim.live.gate``
(archived as archive/orphans/bloonsim/live/gate.py): the imported Observation against the engine's field by field
(``gate.compare_observations``) and the equality gate on the recorded Battles TV traces (``gate.run_gate``).
Revive: put ``gate.py`` back under bloonsim/live/ and these tests back into tests/live/test_memobs_trace.py (the
helpers ``_match`` / ``_sim_importer`` live there)."""

from __future__ import annotations

import pytest

from tests.conftest import require_trace, trace_path
from tests.live.test_memobs_trace import _match, _sim_importer

pytestmark = pytest.mark.needs_game_data

MINE = trace_path("battles_tv/btdb_20261017_163720_mine_Arena_m1.btrace")
PARK = trace_path("battles_tv/btdb_20261017_170603_park_Arena_m1.btrace")


#: fields the sim-sourced snapshot cannot reproduce by construction (see live.gate.DOCUMENTED)
SIM_DOCUMENTED = ("opponent.cash", "opponent.income", "action_results", "my_board.collectables",
                  "opponent_board.collectables", "opponent_board.incoming_sends", "round_phase", "time",
                  "my_board.towers[*].angle", "opponent_board.towers[*].angle")  # the sim export writes no angle


def test_sim_snapshots_reproduce_the_engine_observation(gd):
    from bloonsim.live.gate import compare_observations
    from bloonsim.live.memobs import build_observation_from_snapshot, memory_visibility
    from bloonsim.live.memstate import LiveSnapshot
    from bloonsim.match.actions import SendBloons, SetTargeting, UpgradeTower
    from bloonsim.match.observation import build_observation
    from bloonsim.trace.sim_export import sim_frames

    m = _match(gd)
    ex, imp = _sim_importer(gd, m)
    ms = m.state
    t0 = ms.tick
    plan = {t0 + 30: (1, SendBloons("PinkGroup1")), t0 + 31: (1, SendBloons("CeramicGroup1")),
            t0 + 32: (1, SendBloons("RedGroup1", regrow=True)), t0 + 200: (0, SendBloons("BlueGroup1", camo=True)),
            t0 + 400: (1, SendBloons("YellowGroup1")), t0 + 401: (1, SendBloons("RedGroup1"))}
    tower0 = next(iter(ms.sides[0].towers.values())).id
    plan[t0 + 90] = (0, UpgradeTower(tower0, 1))
    plan[t0 + 150] = (0, SetTargeting(tower0, "Strong"))
    vis = memory_visibility()
    since = {0: ms.tick + 1, 1: ms.tick + 1}  # the scenario's own start events precede the first snapshot
    seen_new = 0
    events_seen = 0
    for k in range(900):
        if ms.tick in plan:
            p, a = plan[ms.tick]
            m.submit(p, [a], at_tick=ms.tick)
        m.step()
        frames = {f.slot: f for f in sim_frames(ex, ms)}
        snap = LiveSnapshot(tick=ms.tick - 1, frames=frames, seq=k)
        if k % 6 != 5:
            imp.update(snap)
            continue
        for p in (0, 1):
            live = build_observation_from_snapshot(snap, p, since[p], importer=imp)
            eng = build_observation(ms, gd, p, vis, since[p])
            assert live.tick == eng.tick
            diffs = [d for d in compare_observations(live, eng) if not d[0].startswith(SIM_DOCUMENTED)]
            assert not diffs, (ms.tick, p, diffs[:5])
            assert live.own_field_sends == eng.own_field_sends
            seen_new += sum(1 for e in live.own_field_sends if e[5])
            events_seen += sum(1 for e in live.events if e.kind.value in ("send_started", "tower_upgraded"))
            since[p] = live.tick
    accepted = [r for r in ms.action_results if r.accepted and type(r.action).__name__ == "SendBloons"]
    assert seen_new >= 3 and len(accepted) >= 3  # sends listed new (once each, equal to the engine's)
    assert events_seen >= 4


# ------------------------------------------------------------------------------------------------------------------
# the gate on recorded traces
# ------------------------------------------------------------------------------------------------------------------
def test_gate_mine_first_3000_ticks():
    from bloonsim.live.gate import run_gate

    require_trace(MINE)
    forks: list = []
    rep = run_gate(MINE, max_ticks=3000, every=6, fork_ticks=(600, 2400), fork_out=forks)
    assert rep.builder_mismatches == 0, rep.format()
    assert rep.observations >= 2 * 490
    assert len(forks) == 2
    for fc in forks:
        for s, v in fc["slots"].items():
            assert v["n_fork_vs_trace"] == 0, (fc["tick"], s, v["fork_vs_trace"])
            assert v["n_fork_vs_replay_unexplained"] == 0, (fc["tick"], s, v["fork_vs_replay_unexplained"])
            assert v["digest_fork"] == v["digest_replay"], (fc["tick"], s, v["masked"])


@pytest.mark.slow
@pytest.mark.parametrize("path", [MINE, PARK], ids=["mine", "park"])
def test_gate_full_battles_tv_traces(path):
    from bloonsim.live.gate import run_gate

    require_trace(path)
    rep = run_gate(path, every=6)
    assert rep.builder_mismatches == 0, rep.format()
