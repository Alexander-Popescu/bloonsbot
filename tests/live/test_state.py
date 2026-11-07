"""The state contract (``bloonsim.live.state``): one ``GameState`` from memory or from the simulator.

* The field table names every Observation field exactly (``STATE_FIELDS``), the live-only / sim-only / differing
  sets are inside it.

The E10 match 1 conformance (memory vs simulator state at tick 2400, built through ``live.gate.run_gate``) and the
decision side on either state are archived with the gate: archive/orphans/tests/live/test_state.py.
"""

from __future__ import annotations

import pytest

from bloonsim.live import state as S

pytestmark = pytest.mark.needs_game_data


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
