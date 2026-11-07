"""[archived from tests/live/test_netcash.py at bbeff39a] The test of that file that needs ``bloonsim.live.gate``
(archived as archive/orphans/bloonsim/live/gate.py): the gate compares the opponent's synced cash / income exactly on
the planted v6 export. Revive: put ``gate.py`` back under bloonsim/live/ and this test back into
tests/live/test_netcash.py (the ``run`` / ``export`` fixtures and ``EVERY`` live there)."""

from __future__ import annotations

import pytest

from tests.live.test_netcash import EVERY, export, run  # noqa: F401  (fixtures)

pytestmark = pytest.mark.needs_game_data


def test_gate_compares_the_opponent_cash_exactly(export):
    """``live.gate`` on the export: the observer whose opponent is a mirror with records (player 0) has
    ``opponent.cash`` / ``.income`` compared, 0 builder and 0 sim; the other observer (their view of our local slot,
    not in memory) stays documented; 0 builder overall."""
    from bloonsim.live.gate import run_gate

    seen = {"p0": 0}

    def on_tick(_t, imp, _ms):
        seen["p0"] += bool(imp.net_exact(1))

    rep = run_gate(export, every=EVERY, on_tick=on_tick)
    assert rep.round_end_flag and rep.first_sim_divergence is None, rep.format()
    assert rep.builder_mismatches == 0, rep.format()
    assert rep.net_records[0] == 0 and rep.net_records[1] >= 14  # slot 0 is local: its records are not a mirror's
    for name in ("opponent.cash", "opponent.income"):
        st = rep.fields.get(name)
        if st is None:
            continue
        assert (st.builder, st.sim) == (0, 0), (name, st)
        assert st.documented <= rep.observations // 2  # observer 1 only
    assert seen["p0"] > 1500
