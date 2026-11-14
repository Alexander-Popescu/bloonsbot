"""Coverage (``analysis.coverage``) on the exact forked engine."""

from __future__ import annotations

import pytest

from bloonsim.analysis import Rush, clear_caches, coverage_table, holds
from bloonsim.match.snapshot import state_digest

pytestmark = pytest.mark.needs_game_data


def test_empty_board_does_not_hold_round2_reds(gd, scenario):
    ms = scenario()
    before = state_digest(ms)
    held, lives_lost, first_leak = holds(ms, 0, Rush.homogeneous("RedGroup1", 5), gd, react=False)
    assert held is False and lives_lost > 0 and first_leak is not None and first_leak > ms.tick
    assert state_digest(ms) == before  # the caller's state is never touched


def test_empty_board_leaks_the_whole_rush(gd, scenario):
    """Counting mode with a no-rush baseline: exactly the rush's RBE (8 Reds) is attributable to the rush."""
    ms = scenario()
    rep = holds(ms, 0, Rush.homogeneous("RedGroup1", 1), gd, react=False, stop="death", baseline=True)
    assert not rep.held and rep.reason == "cleared" and rep.sends_bought == 1
    assert rep.rush_lives_lost == 8


def test_wizard_2_2_holds_grouped_red_rush(gd, scenario, wizard_22):
    ms = scenario(towers0=(wizard_22,))
    rep = holds(ms, 0, Rush.homogeneous("RedGroup1", 10), gd, react=False)
    held, lives_lost, first_leak = rep
    assert held is True and lives_lost == 0 and first_leak is None
    assert rep.decided and rep.reason == "cleared" and rep.sends_bought == 10
    # the same rush leaks on the empty board
    assert not holds(scenario(), 0, Rush.homogeneous("RedGroup1", 10), gd, react=False).held


def test_holds_is_memoised_by_state_digest(gd, scenario, wizard_22):
    clear_caches()
    ms = scenario(towers0=(wizard_22,))
    a = holds(ms, 0, Rush.homogeneous("RedGroup1", 3), gd, react=False)
    b = holds(ms, 0, Rush.homogeneous("RedGroup1", 3), gd, react=False)
    assert b.fork is a.fork  # second call served from the cache
    assert tuple(a) == tuple(b)


def test_coverage_table_pool_equals_inline_and_is_sorted_worst_first(gd, scenario, wizard_22):
    ms = scenario(towers0=(wizard_22,), cash1=2000.0)
    rushes = [Rush.homogeneous("RedGroup1", 3), Rush.homogeneous("BlueSpaced1", 4),
              Rush.homogeneous("RedGroup1", 30)]
    inline = coverage_table(ms, 0, rushes, gd, workers=0, cache=False, react=False)
    pooled = coverage_table(ms, 0, rushes, gd, workers=2, cache=False, react=False)
    assert inline.summary() == pooled.summary()
    keys = [(r.report.held, -r.report.lives_lost) for r in inline.rows]
    assert keys == sorted(keys)
    assert inline.stats.ticks > 0 and pooled.stats.workers == 2


def test_default_rushes_come_from_the_opponent_catalogue(gd, scenario):
    ms = scenario()
    tab = coverage_table(ms, 0, gd=gd, horizon_s=10.0, workers=0)
    assert tab.rows and not tab.all_held
    assert {r.option.variant for r in tab.rows} <= {"RedGroup1", "BlueSpaced1"}
