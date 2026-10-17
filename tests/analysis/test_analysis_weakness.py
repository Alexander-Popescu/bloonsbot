"""Weakness search (``analysis.weakness``) and selective popping (``analysis.selective_pop``)."""

from __future__ import annotations

import pytest

from bloonsim.analysis import ForkJob, find_weakness, run_fork, should_avoid_popping
from bloonsim.analysis.coverage import rush_job

pytestmark = pytest.mark.needs_game_data


def test_weakness_finds_lethal_rush_on_idle_opponent(gd, scenario):
    ms = scenario()  # opponent (player 1): no towers, does nothing
    rep = find_weakness(ms, 0, horizon_s=20.0, gd=gd, workers=0)
    assert rep.lethal and rep.best is not None
    best = rep.best
    assert best.success and best.kill_tick is not None
    assert best.option.cost <= ms.players[0].cash + 250 * 4  # bought from our cash and income within 20 s
    assert best.timing_advice in ("send now",) or best.timing_advice.startswith("bank until")
    # independent replay of the chosen rush kills, and the opponent survives the same time without it
    job = rush_job(best.option, 1, gd, sim_s=30.0, stop="death")
    r = run_fork(ms, gd, job)
    assert r.dead[1]
    base = run_fork(ms, gd, ForkJob(defender=1, horizon_ticks=r.ticks_run, stop="horizon"))
    assert not base.dead[1]
    # it is the cheapest lethal option among the probes
    lethal_costs = [p.option.cost for p in rep.probes if p.success]
    assert best.option.cost == min(lethal_costs)


def test_weakness_reports_max_damage_when_nothing_kills(gd, scenario):
    ms = scenario(towers1=(), cash0=100.0)
    ms.players[1].lives = 10_000  # far too many lives to kill in 10 s
    rep = find_weakness(ms, 0, horizon_s=5.0, sim_s=20.0, gd=gd, workers=0)
    assert not rep.lethal and rep.best is rep.max_damage and rep.best.lives_lost > 0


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
