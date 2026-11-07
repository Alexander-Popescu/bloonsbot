"""[boost-exit] Owner, 2026-11-05: "you have the bloon boost delay wrong, it should send the moab and then delay the
boost so the boost occurs right before the bloon exits, dynamically selected based on bloon delay". The Bloon Boost
is a spawn modifier (12 s from the cast, ``engine.tasks.powers_bloon``), so ``powers.boost_timing`` "exit" fires it
after the anchor send, ``margin`` ticks before that bloon comes out of the send queue (``burst.exit_boost_tick``).

The tests that drove ``decision.actions.SendPlanAction.emit`` on a stub player are archived with that module:
archive/orphans/tests/decision/test_boost_exit.py."""

from __future__ import annotations

import pytest

from bloonsim.decision import burst


def test_exit_tick_is_spawn_minus_margin_clamped_after_the_anchor_send():
    # the MOAB waits in his queue: the boost 42 ticks before it comes out, after its send, before the next send
    assert burst.exit_boost_tick((100, 112, 400), 0, 300, 42) == 258
    # a short queue delay: never before the anchor send + 1
    assert burst.exit_boost_tick((100, 112, 400), 0, 120, 42) == 101
    # no room between the send and the spawn: no exit plan (the lead timing is the one right before the exit)
    assert burst.exit_boost_tick((100, 112, 400), 0, 101, 42) is None
    # after the last send: the boost is its own step (a single MOAB send, then the boost as it leaves his queue)
    assert burst.exit_boost_tick((100,), 0, 300, 42) == 258
    assert burst.exit_boost_tick((100, 112, 124), 0, 300, 42) == 258


def test_pro_json_sets_exit_and_the_override_restores_it():
    burst.set_boost_timing(None)
    assert burst.boost_cfg() == ("exit", 42)
    burst.set_boost_timing("first")
    try:
        assert burst.boost_timing() == "first"
    finally:
        burst.set_boost_timing(None)
    with pytest.raises(ValueError):
        burst.set_boost_timing("mid")


def _plan(boost_tick, purchases=(100, 112, 400)):
    from bloonsim.analysis._core import SendOrder
    from bloonsim.decision.rushes import RushPlan

    sends = (SendOrder("MOABSpaced1"), SendOrder("ZebraSpaced1"), SendOrder("ZebraSpaced1"))
    return RushPlan(sends=sends, purchase_ticks=tuple(purchases), wave_starts=(), wave_pops=(),
                    first_spawn_tick=purchases[0], boost_tick=boost_tick, composition=(("MOABSpaced1", 1),
                                                                                       ("ZebraSpaced1", 2)),
                    spacing="human", boost="exit", fraction=1.0, level=0, cost=0.0, eco=0.0, rbe=0, prior=0.0,
                    tick0=90)


def test_exit_plan_burst_is_sends_then_power():
    p = _plan(258)
    assert [k for _, k, _ in p.burst()] == ["send", "send", "power", "send"]
    assert p.burst()[0][0] == 0 and p.burst()[2][0] == 158
    assert p.boost_index() == 2  # the executor fires it just before the send after it, after the anchor send
