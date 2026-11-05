"""[boost-exit] Owner, 2026-11-05: "you have the bloon boost delay wrong, it should send the moab and then delay the
boost so the boost occurs right before the bloon exits, dynamically selected based on bloon delay". The Bloon Boost
is a spawn modifier (12 s from the cast, ``engine.tasks.powers_bloon``), so ``powers.boost_timing`` "exit" fires it
after the anchor send, ``margin`` ticks before that bloon comes out of the send queue (``burst.exit_boost_tick``)."""

from __future__ import annotations

import pytest

from bloonsim.decision import burst


@pytest.fixture
def exit_timing():
    burst.set_boost_timing("exit", 42)
    yield
    burst.set_boost_timing(None)


def test_exit_tick_is_spawn_minus_margin_clamped_after_the_anchor_send():
    # the MOAB waits in his queue: the boost 42 ticks before it comes out, after its send, before the next send
    assert burst.exit_boost_tick((100, 112, 400), 0, 300, 42) == 258
    # a short queue delay: never before the anchor send + 1
    assert burst.exit_boost_tick((100, 112, 400), 0, 120, 42) == 101
    # no room between the send and the spawn: no exit plan (the lead timing is the one right before the exit)
    assert burst.exit_boost_tick((100, 112, 400), 0, 101, 42) is None
    # no later send for today's executor to fire the boost with
    assert burst.exit_boost_tick((100,), 0, 300, 42) is None
    assert burst.exit_boost_tick((100, 112, 124), 0, 300, 42) is None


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


@pytest.mark.needs_game_data
def test_lattice_exit_plans_follow_the_anchor_queue_delay(gd, exit_timing):
    from tests.decision.test_dec_powers import PRO_LATTICE, _planted
    from bloonsim.decision.rushes import first_spawn_ticks, lattice_for_state

    m = _planted(gd)
    lat = lattice_for_state(m.state, 0, gd, cash=6000.0, **PRO_LATTICE)
    plans = [p for p in lat.plans(256) if p.spacing == "human" and p.boost in ("exit", "first")]
    ex = [p for p in plans if p.boost == "exit"]
    assert ex, sorted({p.boost for p in plans})
    for p in ex:
        moab = [i for i, s in enumerate(p.sends) if s.bloonset.startswith(("MOAB", "BFB", "ZOMG", "DDT"))]
        a = moab[0] if moab else 0
        keys = [k for k, c in p.composition for _ in range(c)]
        spawn = p.wave_starts[a] + first_spawn_ticks(lat.by_key[keys[a]])
        assert p.boost_tick == max(spawn - 42, p.purchase_ticks[a] + 1), p.key
        assert p.purchase_ticks[a] < p.boost_tick < spawn
        assert p.boost_tick <= p.purchase_ticks[-1]
        assert p.boost_index() is not None and p.purchase_ticks[p.boost_index()] >= p.boost_tick
    # every boosted human plan is either exit-timed or lead-timed (none fired before the anchor under exit)
    assert not [p for p in plans if p.boost not in ("exit", "first")]


@pytest.mark.needs_game_data
def test_exit_variant_plans_include_the_lead_twin(gd, exit_timing):
    from tests.decision.test_dec_powers import PRO_LATTICE, _planted
    from bloonsim.decision.rushes import lattice_for_state

    m = _planted(gd)
    lat = lattice_for_state(m.state, 0, gd, cash=6000.0, **PRO_LATTICE)
    ex = next(p for p in lat.plans(256) if p.boost == "exit")
    twin = ex.key.split("|boost:")[0] + "|boost:first"
    vs = lat.variant_plans(ex)
    lead = [q for q in vs if q.key == twin]
    assert lead and lead[0].boost_tick < lead[0].purchase_ticks[0] + 10 ** 6
    a = min(i for i, s in enumerate(lead[0].sends) if s.bloonset.startswith(("MOAB", "BFB", "ZOMG", "DDT"))) \
        if any(s.bloonset.startswith(("MOAB", "BFB", "ZOMG", "DDT")) for s in lead[0].sends) else 0
    assert lead[0].boost_tick < lead[0].purchase_ticks[a]  # the lead timing: before the anchor send


@pytest.mark.needs_game_data
def test_kill_order_emits_the_anchor_send_before_the_exit_boost(gd, exit_timing):
    from bloonsim.match.actions import ActivatePower, SendBloons
    from tests.decision.test_dec_powers import PRO_LATTICE, _planted, _pro_driver
    from bloonsim.decision.rushes import lattice_for_state

    m = _planted(gd)
    d = _pro_driver(gd, m)
    try:
        from bloonsim.decision.actions import Actuation, SendPlanAction
        from bloonsim.players.scripted import _Budget

        d.step()
        p = d.p
        p._pending = [q for q in p._pending if q.kind != "send"]
        p._decision_out = []
        p.burst_out = []
        obs = d.obs()
        lat = lattice_for_state(m.state, 0, gd, cash=6000.0, **PRO_LATTICE)
        plan = min((q for q in lat.plans(256) if q.boost == "exit" and q.boost_index() == 1),
                   key=lambda q: (len(q.sends), q.key), default=None)
        if plan is None:
            pytest.skip("no exit plan with the boost before the second send on this board")
        k = p._order_from_plan(plan, int(obs.tick), obs=obs)
        p._dec_period = 10 ** 4  # the whole burst in one decision
        acts = SendPlanAction.of(k).emit(obs, Actuation(p, _Budget(6000.0), []))
        kinds = [type(a).__name__ for a in acts if isinstance(a, (ActivatePower, SendBloons))]
        assert kinds[0] == "SendBloons" and kinds[1] == "ActivatePower", kinds
        out = p.burst_out
        assert out[0][1] == "send" and out[1][1] == "power" and out[0][0] < out[1][0], out
    finally:
        d.close()
