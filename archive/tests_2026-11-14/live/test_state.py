"""The state contract (``bloonsim.live.state``): one ``GameState`` from memory or from the simulator.

* The field table names every Observation field exactly (``STATE_FIELDS``), the live-only / sim-only / differing
  sets are inside it.
* Conformance on the recorded E10 match 1 trace (live online Arena, patch, our slot 0): the state the importer
  builds from the memory frames at tick 2400 and the state of the simulator replaying the same trace's inputs at that
  tick (``live.gate.run_gate``) have the same field set and presence, and equal cash / income / lives of both players,
  round, tick, both boards' towers (type, tiers, position), loadouts, powers, the queue on our field; the sim-only
  fields are empty live.
* The decision side runs on either state without knowing which: one ``LivePlayer`` act on each.
"""

from __future__ import annotations

import math

import pytest

from bloonsim.live import state as S
from tests.conftest import game_data_path, require_trace

pytestmark = pytest.mark.needs_game_data

E10 = game_data_path("live_sessions/e10_match1/traces/validation/btdb_20261102_231815_patch_Arena_m1.btrace")
#: a position with the opponent's two towers placed (an Apprentice, a 2-0 Glue Gunner), both alive, round 2
TICK = 2400
SINCE = TICK - 60


def test_the_field_table_names_every_observation_field(gd):
    from tests.live.test_loop import _match

    m = _match(gd)  # park, round 8, a Bloonchipper and an Apprentice on each board
    st = S.state_from_sim(m.state, gd, 0, 0)
    assert len(st.obs.my_board.towers) == 2
    assert set(S.field_paths(st.obs)) == set(S.STATE_FIELDS)
    assert S.LIVE_ONLY | S.SIM_ONLY | S.DIFFERS <= set(S.STATE_FIELDS)
    assert S.fields_from_sim() == set(S.STATE_FIELDS)
    assert S.fields_from_memory() == set(S.STATE_FIELDS) - S.SIM_ONLY
    assert not S.SIM_ONLY & S.fields_equal_by_source() and not S.DIFFERS & S.fields_equal_by_source()
    assert st.base is not None and st.base is not m.state and st.base.tick == m.state.tick
    assert not hasattr(st, "source"), "the decision side is not told which source built the state"


@pytest.fixture(scope="module")
def e10_states():
    """(memory GameState, sim GameState, the gate report) at :data:`TICK` for our slot 0."""
    from bloonsim.live.gate import run_gate

    require_trace(E10)
    got = {}

    def on_tick(t, imp, ms):
        if t == TICK:
            got["mem"] = S.state_from_importer(imp, 0, SINCE)
            got["sim"] = S.state_from_sim(ms, imp.gd, 0, SINCE)
            got["local"] = imp.ctx.local_slot

    rep = run_gate(E10, max_ticks=TICK, every=600, on_tick=on_tick)
    assert "mem" in got, rep.notes
    return got["mem"], got["sim"], got["local"]


def _towers(board):
    return [(t.type_name, t.p1, t.p2, t.x, t.y) for t in board.towers]


def _close(a, b, tol=1e-3):
    return len(a) == len(b) and all(x[:3] == y[:3] and math.isclose(x[3], y[3], abs_tol=tol)
                                    and math.isclose(x[4], y[4], abs_tol=tol) for x, y in zip(a, b))


def test_memory_and_sim_states_conform_on_e10(e10_states):
    mem, sim, local = e10_states
    assert local == 0 and mem.obs.player == sim.obs.player == 0
    a, b = mem.obs, sim.obs
    assert type(a) is type(b) and S.field_paths(a) == S.field_paths(b), "the same field set"
    assert S.field_presence(a) == S.field_presence(b), "the same fields known (None on neither / both)"
    # [W2 fix 3] opponent.cash differs by design: the memory reading is the importer's cash estimate (the net tick's
    # value corrected by what he bought / sent / sold since), the sim's the plain net-synced value
    assert a.opponent.cash is not None and b.opponent.cash is not None
    for p in ("tick", "round", "me.cash", "me.income", "me.lives", "opponent.lives",
              "opponent.income", "me.loadout_towers", "opponent.loadout_towers", "me.powers", "opponent.powers",
              "my_board.map_side", "opponent_board.map_side", "my_board.incoming_sends", "own_field_sends"):
        assert S.get_path(a, p) == S.get_path(b, p), (p, S.get_path(a, p), S.get_path(b, p))
    assert a.tick == TICK and a.round == 2 and a.me.cash == 2150.0 and a.me.income == 250.0 and a.me.lives == 135
    assert _close(_towers(a.my_board), _towers(b.my_board))
    theirs = _towers(a.opponent_board)
    assert _close(theirs, _towers(b.opponent_board))
    assert [t[:3] for t in theirs] == [("MonkeyApprentice", 0, 0), ("GlueGunner", 2, 0)]
    # the sim-only fields are empty live (not imported / no MatchResult); the sim fills them
    assert a.my_board.collectables == () and a.opponent_board.collectables == ()
    assert a.match_over is False and a.winner is None
    # both fork bases are plain matches at the decision's tick
    for st in (mem, sim):
        assert st.base is not None and st.base.tick == TICK
        assert not S.fork_overrides(st.base.config), "client-only config fields cleared"


def test_the_decision_side_runs_on_either_state(gd, e10_states):
    """One ``LivePlayer`` act per state, the same code path, no source flag: both return actions and a record."""
    from bloonsim.live.loop import DecisionRequest, make_search_player
    from bloonsim.match.match import match_info

    small = dict(vuln_forks=4, vuln_plans=4, threat_offset_budget=1.0, kill_finder_forks=4, kill_finder_plans=8,
                 vuln_fix_forks=2, threat_start_offsets="0", kill_finder_refine=1)
    mem, sim, _local = e10_states
    out = []
    for st in (mem, sim):
        lp = make_search_player(gd, 0, match_info(st.base, gd, 0), workers=0, overrides=small, think_mode="inline",
                                echo=None)
        try:
            req = DecisionRequest(seq=1, kind="periodic", obs=st.obs, fork=st.base, since=SINCE, deadline=None,
                                  t_frame_source=0.0, t_frame_built=0.0, t_dispatch=0.0, dispatch_ms=0.0)
            assert req.state == st
            acts, info = lp.decide(req)
            out.append((list(acts), info["decision_id"]))
        finally:
            lp.forks.close()
    assert out[0][1] == out[1][1] == f"t{TICK}"
