"""Engine/match hooks used by the analysis layer (no monkeypatching, no read-only stand-ins):

1. ``SideState.target_exclude_types`` / ``damage_exclude_types`` (targeting.apply_filter, damage.apply_damage);
2. ``match.sends.quote(..., round=)``;
3. ``snapshot.clone_state(drop_events=)``, ``state_digest(events=False)``, ``Match.fork(keep_alive=, cash_bonus=)``;
4. ``engine.spawning.wave_remaining_ticks`` (Bloon Boost interval multipliers);
5. ``match.parallel.run_what_ifs(mp_context=, state=, runner=)``.
"""

from __future__ import annotations

import multiprocessing as mp
from types import SimpleNamespace

import pytest

from bloonsim.match.match import KEEP_ALIVE_LIVES, Match
from bloonsim.match.snapshot import clone_state, state_digest

pytestmark = pytest.mark.needs_game_data


def _pops(ms, side: int) -> float:  # noqa: ANN001
    return sum(ms.sides[side].stats.get("pops_by_tower", {}).values())


def _run(ms, gd, ticks: int):  # noqa: ANN001, ANN202
    m = Match.from_state(ms, gd)
    for _ in range(ticks):
        m.step()
    return ms


# ------------------------------------------------------------------------------------------------------------------
# 1. target / damage exclusion
# ------------------------------------------------------------------------------------------------------------------

def test_exclusion_fields_are_digested_only_when_set(scenario):
    ms = scenario()
    d0 = state_digest(ms)
    ms.sides[0].target_exclude_types = ("Red",)
    d1 = state_digest(ms)
    ms.sides[0].target_exclude_types = ()
    ms.sides[0].damage_exclude_types = ("Red",)
    d2 = state_digest(ms)
    ms.sides[0].damage_exclude_types = ()
    assert len({d0, d1, d2}) == 3 and state_digest(ms) == d0
    assert state_digest(clone_state(ms)) == d0


@pytest.mark.parametrize("mode", ["target", "immune"])
def test_exclusion_stops_every_pop_on_that_field_only(gd, scenario, wizard_22, mode):
    ms = scenario(towers0=(wizard_22,))
    # 1400 ticks (was 900): BaseSpeed x9/14 at load (CBloonFactory::Create 0x100082bb3) -- bloons need longer to leak
    base = _run(clone_state(ms), gd, 1400)
    assert _pops(base, 0) > 0
    ex = clone_state(ms)
    every = tuple(gd.bloon_order)
    if mode == "target":
        ex.sides[0].target_exclude_types = every  # no weapon ever picks a target -> the wizard never fires
    else:
        ex.sides[0].damage_exclude_types = every  # hits do nothing
    _run(ex, gd, 1400)
    assert _pops(ex, 0) == 0
    assert ex.players[0].lives < base.players[0].lives
    assert ex.players[1].lives == base.players[1].lives  # the other field is untouched


def test_apply_filter_and_apply_damage_read_the_hook(gd, scenario, wizard_22):
    import numpy as np

    from bloonsim.engine import damage, targeting
    from bloonsim.engine.phases import StepContext

    ms = _run(scenario(towers0=(wizard_22,)), gd, 240)
    side = ms.sides[0]
    n = int(side.bloons.n)
    rows = np.flatnonzero(side.bloons.alive[:n]).astype(np.int64)
    assert rows.size
    names = {targeting.bloon_static(gd).names[int(side.bloons.type_idx[r])] for r in rows}
    assert targeting.apply_filter(side, gd, rows, None).size == rows.size
    side.target_exclude_types = tuple(names)
    assert targeting.apply_filter(side, gd, rows, None).size == 0
    side.target_exclude_types = ()
    ctx = StepContext(ms=ms, gd=gd, tick=ms.tick, slot=0)
    row = int(rows[0])
    h0 = float(side.bloons.health[row])
    side.damage_exclude_types = tuple(names)
    r = damage.apply_damage(side, gd, ctx, row, 1, "Sharp")
    assert (r.damaged, r.marked_popped, r.bounce) == (False, False, False) and float(side.bloons.health[row]) == h0
    side.damage_exclude_types = ()
    assert damage.apply_damage(side, gd, ctx, row, 1, "Sharp").damaged


def test_exclusion_routes_targeting_to_python(scenario):
    from bloonsim import core

    ms = scenario()
    ctx = SimpleNamespace(scratch={"core.cpp": True}, ms=ms)
    assert core.use_cpp_targeting(ctx, ms.sides[0]) is True
    ms.sides[0].target_exclude_types = ("Red",)
    assert core.use_cpp_targeting(ctx, ms.sides[0]) is False
    assert core.use_cpp_targeting(SimpleNamespace(scratch={"core.cpp": False}, ms=ms), ms.sides[1]) is False


def test_analysis_exclusion_never_touches_the_caller_state(gd, scenario, wizard_22):
    from bloonsim.analysis import ForkJob, run_fork

    ms = scenario(towers0=(wizard_22,))
    d0 = state_digest(ms)
    r = run_fork(ms, gd, ForkJob(defender=0, horizon_ticks=600, stop="horizon", exclude_types=("Red",),
                                 exclude_mode="immune", keep_attacker_alive=False))
    assert r.ticks_run == 600 and state_digest(ms) == d0
    with pytest.raises(ValueError):
        run_fork(ms, gd, ForkJob(defender=0, horizon_ticks=10, exclude_types=("NoSuchBloon",)))


# ------------------------------------------------------------------------------------------------------------------
# 2. quote at another round
# ------------------------------------------------------------------------------------------------------------------

def test_quote_at_another_round(gd, scenario):
    from bloonsim.analysis import catalogue
    from bloonsim.match.sends import quote

    ms = scenario()
    d0 = state_digest(ms)
    now = quote(ms, gd, 1, "ZebraGroup1", True, True)
    later = quote(ms, gd, 1, "ZebraGroup1", True, True, round=14)
    assert not now.unlocked and not now.modifiers_allowed
    assert later.unlocked and later.modifiers_allowed
    assert (later.cost, later.income_change) == (now.cost, now.income_change)
    assert quote(ms, gd, 1, "RedGroup1", False, False, round=ms.sides[1].round.round) == \
        quote(ms, gd, 1, "RedGroup1", False, False)
    assert state_digest(ms) == d0
    assert "ZebraGroup1+c+r" in {v.key for v in catalogue(ms, 1, gd, round=14)}


# ------------------------------------------------------------------------------------------------------------------
# 3. lighter forks
# ------------------------------------------------------------------------------------------------------------------

def test_clone_without_events_steps_identically(gd, scenario, wizard_22):
    ms = _run(scenario(towers0=(wizard_22,)), gd, 120)
    assert ms.events.events
    full, light = clone_state(ms), clone_state(ms, drop_events=True)
    assert light.events.events == [] and light.events.keep_all == ms.events.keep_all
    assert ms.events.events  # the original keeps its log
    assert state_digest(light, events=False) == state_digest(ms, events=False) == state_digest(full, events=False)
    assert state_digest(light) != state_digest(ms) == state_digest(full)
    # the old analysis key (event list swapped out) is the same digest
    saved, ms.events.events = ms.events.events, []
    try:
        old_key = state_digest(ms)
    finally:
        ms.events.events = saved
    assert old_key == state_digest(ms, events=False)
    _run(full, gd, 300)
    _run(light, gd, 300)
    assert state_digest(full, events=False) == state_digest(light, events=False)


def test_match_fork_options(gd, scenario):
    m = Match.from_state(scenario(), gd)
    d0 = state_digest(m.state)
    assert state_digest(m.fork().state) == d0
    f = m.fork(drop_events=True, keep_alive=(1,), cash_bonus={0: 100.0})
    assert f.state.players[1].lives == KEEP_ALIVE_LIVES and not f.state.players[1].game_over
    assert f.state.players[0].cash == m.state.players[0].cash + 100.0
    assert f.state.events.events == [] and state_digest(m.state) == d0


# ------------------------------------------------------------------------------------------------------------------
# 4. wave timing with Bloon Boost interval multipliers
# ------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("mult,remaining", [(1.0, 12.0), (0.5, 12.0), (0.5, 0.4), (2.0, 0.75)])
def test_wave_remaining_ticks_matches_the_engine(gd, scenario, mult, remaining):
    from bloonsim.analysis import sender_view
    from bloonsim.analysis.sends import wave_ticks
    from bloonsim.engine.spawning import sent_wave_runtime, wave_remaining_ticks
    from bloonsim.engine.state import SpawnModifierInstance

    ms = scenario()
    rx = ms.sides[1]
    boost = SpawnModifierInstance(id=9001, source="BloonPower_Boost", owner_player=0, remaining=remaining, affects=4,
                                  interval_multiplier=mult)
    for name in ("RedGroup1", "BlueSpaced1"):
        rx.spawner.send_queue.append(sent_wave_runtime(gd, name, camo=False, regrow=False, sender=0,
                                                       modifiers=[boost]))
    rx.spawner.head_starts_next_tick = False
    w0 = rx.spawner.send_queue[0]
    pred = wave_remaining_ticks(w0)
    assert wave_remaining_ticks(w0) == pred and len(w0.modifiers) == 1  # pure
    d = gd.send("RedGroup1")
    if mult == 1.0:
        assert pred == wave_ticks(int(d.quantity), float(d.interval))
    elif mult < 1.0:
        assert pred < wave_ticks(int(d.quantity), float(d.interval))
    view = sender_view(ms, 0, gd)
    m = Match.from_state(ms, gd)
    pops = []
    start = ms.tick
    while len(pops) < 2 and ms.tick < start + 3000:
        before = len(rx.spawner.send_queue)
        m.step()
        if len(rx.spawner.send_queue) < before:
            pops.append(ms.tick - 1)
    assert pops[0] - start + 1 == pred
    assert tuple(pops) == view.queue_pops[:2]  # the dispatch planner's queue model, boost included


# ------------------------------------------------------------------------------------------------------------------
# 5. run_what_ifs with a fork context, a shared state and a custom runner
# ------------------------------------------------------------------------------------------------------------------

def _ticks_runner(job, wctx):  # noqa: ANN001, ANN202
    ms = clone_state(wctx.state, drop_events=True)
    m = Match.from_state(ms, wctx.gd, **wctx.match_options)
    for _ in range(job):
        m.step()
    return state_digest(ms, events=False)


def test_run_what_ifs_shared_state_and_runner(gd, scenario):
    from bloonsim.match.parallel import WhatIfJob, run_what_ifs
    from bloonsim.match.snapshot import to_bytes

    ms = scenario()
    jobs = [WhatIfJob(horizon_ticks=60, tag="a"), WhatIfJob(state_bytes=to_bytes(ms), horizon_ticks=60, tag="b")]
    a, b = run_what_ifs(jobs, workers=0, gd=gd, state=ms)
    assert (a.digest, a.end_tick) == (b.digest, b.end_tick)
    with pytest.raises(ValueError):
        run_what_ifs([WhatIfJob(horizon_ticks=1)], workers=0, gd=gd)
    inline = run_what_ifs([30, 90], workers=0, gd=gd, state=ms, runner=_ticks_runner)
    assert inline[0] != inline[1]
    try:
        ctx = mp.get_context("fork")
    except ValueError:
        pytest.skip("no fork start method on this platform")
    pooled = run_what_ifs([30, 90], workers=2, gd=gd, state=ms, runner=_ticks_runner, mp_context=ctx)
    assert pooled == inline
    assert run_what_ifs(jobs, workers=2, gd=gd, state=ms, mp_context="fork") == [a, b]
