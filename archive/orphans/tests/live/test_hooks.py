"""[archived from tests/live/test_hooks.py at bbeff39a] The tests of that file that need ``bloonsim.live.gate``
(archived as archive/orphans/bloonsim/live/gate.py): the v6 export gating ``round_phase`` exactly and a recorded v5
trace gating as before. Revive: put ``gate.py`` back under bloonsim/live/ and these tests back into
tests/live/test_hooks.py (the ``run`` / ``export`` fixtures and ``EXPORT_TICKS`` live there)."""

from __future__ import annotations

import pytest

from tests.conftest import require_trace, trace_path
from tests.live.test_hooks import EXPORT_TICKS, export, run  # noqa: F401  (fixtures)

pytestmark = pytest.mark.needs_game_data

TRAINING = trace_path("validation/btdb_20261017_163257_park_Training_m1.btrace")


def test_v6_export_gates_round_phase_exactly(run, export):
    """live.gate on the v6 export: 0 builder and 0 documented (and 0 sim) mismatches on round_phase and
    next_round_in, 0 builder overall; at every tick the imported completed_at equals the engine's (value too), and
    the comparison covers both phases (round ends and a round start)."""
    from bloonsim.live.gate import run_gate

    _m, _h, _rows, completed = run
    seen: list[tuple[int, list]] = []

    def on_tick(t, imp, ms):
        got = [sd.round.completed_at for sd in imp.ms.sides]
        assert got == [sd.round.completed_at for sd in ms.sides] == completed[t], t
        seen.append((t, got))

    rep = run_gate(export, every=6, on_tick=on_tick)
    assert rep.round_end_flag and rep.offset == 0 and rep.first_sim_divergence is None
    assert rep.ticks == EXPORT_TICKS and rep.builder_mismatches == 0, rep.format()
    for name in ("round_phase", "next_round_in"):
        st = rep.fields[name]
        assert st.compared == rep.observations > 400
        assert (st.builder, st.documented, st.sim) == (0, 0, 0), (name, st)
    # the window holds both phases on both fields: completed (BETWEEN) and running rounds 1 and 2 (ROUND)
    states = {(imp_round_done is not None) for _t, c in seen for imp_round_done in c}
    assert states == {True, False}
    rises = sum(1 for (_a, x), (_b, y) in zip(seen, seen[1:]) for i in (0, 1) if x[i] is None and y[i] is not None)
    falls = sum(1 for (_a, x), (_b, y) in zip(seen, seen[1:]) for i in (0, 1) if x[i] is not None and y[i] is None)
    assert rises == 4 and falls == 2  # rounds 1 and 2 end on both fields; round 2 starts on both


def test_v5_training_trace_gates_as_before():
    """A recorded v5 trace: no flag, no record; round_phase stays documented (the approximation), 0 builder."""
    from bloonsim.live.gate import run_gate

    require_trace(TRAINING)
    rep = run_gate(TRAINING, every=6)
    assert not rep.round_end_flag and rep.net_records == [0, 0] and rep.net_exact_ages == 0
    assert rep.builder_mismatches == 0, rep.format()
    st = rep.fields["round_phase"]
    assert st.documented > 0 and st.builder == 0
