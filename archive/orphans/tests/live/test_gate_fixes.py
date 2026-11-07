"""[archived from tests/live/test_gate_fixes.py at bbeff39a] The tests of that file that need ``bloonsim.live.gate``
(archived as archive/orphans/bloonsim/live/gate.py): the gate's multi-leak rule (``gate._multi_leak``) and 0 builder
mismatches on the two recorded traces the importer fixes were made for. Revive: put ``gate.py`` back under
bloonsim/live/ and these tests back into tests/live/test_gate_fixes.py."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from tests.conftest import require_trace, trace_path

pytestmark = pytest.mark.needs_game_data

SANDBOX = trace_path("validation/btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace")
GUEST = trace_path("validation/btdb_20261021_163615_wattle_resorts_Assault_m1.btrace")


def test_multi_leak_is_documented_only_when_the_tick_totals_agree():
    from bloonsim.live.gate import _multi_leak
    from bloonsim.match.events import Event, EventKind

    def obs(*leaks):
        return SimpleNamespace(events=[Event(kind=EventKind.LIVES_LOST, tick=t, player=1, side=1,
                                             data={"amount": a, "lives": lv}) for t, a, lv in leaks])

    live = obs((17769, 8, 100))
    eng = obs((17769, 5, 103), (17769, 3, 100))
    key = ("lives_lost", 17769, 1, 1, 3, 100)
    assert _multi_leak((key, 0), (key, 1), live, eng)
    assert not _multi_leak((key, 0), (key, 1), live, obs((17769, 5, 103), (17769, 4, 99)))  # totals differ
    assert not _multi_leak((key, 0), (key, 1), obs(), eng)  # the importer saw no leak at all


@pytest.mark.slow
@pytest.mark.parametrize("path", [SANDBOX, GUEST], ids=["wattle_sandbox", "guest_P"])
def test_gate_has_no_builder_mismatch(path):
    from bloonsim.live.gate import run_gate

    require_trace(path)
    rep = run_gate(path, every=6)
    assert rep.builder_mismatches == 0, rep.format()
