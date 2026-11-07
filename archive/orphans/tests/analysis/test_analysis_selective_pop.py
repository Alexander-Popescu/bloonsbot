"""[archived from tests/analysis/test_analysis_weakness.py at bbeff39a] Selective popping
(``analysis.selective_pop``, archived as archive/orphans/bloonsim/analysis/selective_pop.py). Revive: put
``selective_pop.py`` back under bloonsim/analysis/, its re-export (``SelectivePopReport``, ``should_avoid_popping``)
back into bloonsim/analysis/__init__.py and this test back into tests/analysis/test_analysis_weakness.py (the
``scenario`` / ``wizard_22`` fixtures are tests/analysis/conftest.py's)."""

from __future__ import annotations

import pytest

from bloonsim.analysis.selective_pop import should_avoid_popping

pytestmark = pytest.mark.needs_game_data


def test_selective_pop_immune_reds_leak_more(gd, scenario, wizard_22):
    ms = scenario(towers0=(wizard_22,))
    from bloonsim.analysis import Rush

    # horizon 32 s (was 20): BaseSpeed x9/14 at load (CBloonFactory::Create 0x100082bb3) -- reds reach the exit later
    rep = should_avoid_popping(ms, 0, "Red", gd, horizon_s=32.0, mode="immune",
                               rush=Rush.homogeneous("RedGroup1", 3), workers=0)
    assert rep.excluded.our_lives_lost > rep.normal.our_lives_lost
    assert rep.avoid is False and rep.normal.score > rep.excluded.score
    # targeting-only exclusion is a different (weaker) experiment; the caller's state never carries the hook
    rep2 = should_avoid_popping(ms, 0, "Red", gd, horizon_s=20.0, mode="target", workers=0)
    assert rep2.normal.result.lives_end[0] >= rep2.excluded.result.lives_end[0]
    assert all(not s.target_exclude_types and not s.damage_exclude_types for s in ms.sides)
