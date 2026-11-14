"""Send catalogue and dispatch planning (``analysis.sends``) against the engine."""

from __future__ import annotations

import pytest

from bloonsim.analysis import affordable_rushes, catalogue, catalogue_for_round, dominant_variants, sender_view
from bloonsim.analysis.sends import find_variant, plan_dispatch, wave_ticks

pytestmark = pytest.mark.needs_game_data


def test_catalogue_round_2_and_modifiers(gd, scenario):
    ms = scenario()
    assert [v.key for v in catalogue(ms, 1, gd)] == ["RedGroup1", "BlueSpaced1"]
    cat = catalogue_for_round(gd, 14)
    zebra_cr = find_variant(cat, "ZebraGroup1+c+r")
    assert zebra_cr.cost == pytest.approx(220 * 2.2 * 1.8) and zebra_cr.eco == 6.0
    assert {"camo", "regrow", "immune:Explosive", "immune:Ice"} <= zebra_cr.tags
    assert all(not v.moab for v in cat)  # MOABs unlock at 18
    moab = find_variant(catalogue_for_round(gd, 20), "MOABSpaced1")
    assert moab.moab and moab.rbe == 616 and "moab" in moab.tags
    assert not any(v.key.startswith("MOAB") and (v.camo or v.regrow) for v in catalogue_for_round(gd, 20))


def test_dominant_set_is_a_small_front(gd):
    cat = catalogue_for_round(gd, 15)
    front = dominant_variants(cat)
    small = dominant_variants(cat, max_variants=10)
    assert len(small) == 10 and set(small) <= set(front) and len(front) < len(cat)
    # RedGroup1 is beaten by grouped pinks on every axis at round 15
    assert "RedGroup1" not in {v.key for v in front}


def test_wave_ticks_matches_engine_queue(gd):
    # 8 reds every 0.1 s: bloon k at about (k+1) x 0.1 s after becoming head
    assert wave_ticks(8, 0.1) in (54, 55)
    assert wave_ticks(1, 1.0) in (120, 121)


def test_greedy_dispatch_ticks_are_accepted_by_the_engine(gd, scenario):
    """Planned purchase ticks (cash + 5-slot queue + latency) are exactly when the engine accepts the sends."""
    from bloonsim.analysis._core import prepare_fork
    from bloonsim.match.actions import SendBloons
    from bloonsim.match.match import Match

    ms = scenario(cash1=200.0)
    view = sender_view(ms, 1, gd)
    v = find_variant(catalogue(ms, 1, gd), "RedGroup1")
    plan = plan_dispatch(view, [v] * 14, horizon_tick=ms.tick + 3000)
    assert plan.complete and plan.cash_waited  # 200$ buys 8, the rest wait for income or the queue
    m = Match.from_state(prepare_fork(ms), gd)
    by_tick: dict[int, int] = {}
    for t in plan.purchase_ticks:
        by_tick[t] = by_tick.get(t, 0) + 1
    early = sorted(by_tick)[1] - 1  # one tick before the second purchase batch
    while m.tick <= plan.purchase_ticks[-1]:
        if m.tick in by_tick:
            m.submit(1, [SendBloons("RedGroup1")] * by_tick[m.tick])
        if m.tick == early:
            m.submit(1, [SendBloons("RedGroup1")])  # must be refused (queue full or no cash)
        m.step()
    res = [r for r in m.state.action_results if r.player == 1]
    accepted = [r.tick for r in res if r.accepted]
    assert accepted == list(plan.purchase_ticks)
    assert [r.tick for r in res if not r.accepted] == [early]


def test_affordable_rushes_burst_vs_greedy(gd, scenario):
    ms = scenario(cash1=100.0)
    burst = affordable_rushes(ms, 1, 20.0, gd, timing="burst")
    greedy = affordable_rushes(ms, 1, 20.0, gd, timing="greedy")
    b = {o.variant: o for o in burst}
    g = {o.variant: o for o in greedy}
    assert set(b) == set(g) == {"RedGroup1", "BlueSpaced1"}
    for k in b:
        assert b[k].count <= g[k].count
        assert b[k].rush.start_s >= 0.0 and b[k].purchase_ticks[-1] <= ms.tick + 1200
    big = affordable_rushes(ms, 1, 20.0, gd, cash=1e6)
    assert {o.variant: o.count for o in big}["RedGroup1"] > g["RedGroup1"].count  # queue-limited, not cash-limited
