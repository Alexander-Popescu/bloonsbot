"""[archived from tests/decision/test_boost_exit.py at bbeff39a] The tests of that file that drive
``decision.actions.SendPlanAction.emit`` (archived as archive/orphans/bloonsim/decision/actions.py) on a stub
player: an exit-timed boost after the last send, a boost not ready holding the send, the legacy emit, late bursts.
Revive: put ``actions.py`` back under bloonsim/decision/ and these tests back into tests/decision/test_boost_exit.py."""

from __future__ import annotations

import pytest

from bloonsim.decision import burst


@pytest.fixture
def exit_timing():
    burst.set_boost_timing("exit", 42)
    yield
    burst.set_boost_timing(None)


def _plan(boost_tick, purchases=(100, 112, 400)):
    from bloonsim.analysis._core import SendOrder
    from bloonsim.decision.rushes import RushPlan

    sends = (SendOrder("MOABSpaced1"), SendOrder("ZebraSpaced1"), SendOrder("ZebraSpaced1"))
    return RushPlan(sends=sends, purchase_ticks=tuple(purchases), wave_starts=(), wave_pops=(),
                    first_spawn_tick=purchases[0], boost_tick=boost_tick, composition=(("MOABSpaced1", 1),
                                                                                       ("ZebraSpaced1", 2)),
                    spacing="human", boost="exit", fraction=1.0, level=0, cost=0.0, eco=0.0, rbe=0, prior=0.0,
                    tick0=90)


# ------------------------------------------------------------------------------------------------------------------
# a boost after the last send: its own step at its own tick (stub player, no game data)
# ------------------------------------------------------------------------------------------------------------------
BOOST = "BloonPower_Boost"


def _single(boost_tick=258, purchase=100):
    from bloonsim.analysis._core import SendOrder
    from bloonsim.decision.rushes import RushPlan

    return RushPlan(sends=(SendOrder("MOABSpaced1"),), purchase_ticks=(purchase,), wave_starts=(), wave_pops=(),
                    first_spawn_tick=purchase, boost_tick=boost_tick, composition=(("MOABSpaced1", 1),),
                    spacing="human", boost="exit", fraction=1.0, level=0, cost=0.0, eco=0.0, rbe=0, prior=0.0,
                    tick0=90)


class _Stub:
    """The player helpers ``SendPlanAction.emit`` uses: every set open, 100 per send, the boost ready."""

    _dec_period = 10 ** 4

    def __init__(self, ready_in=0.0):
        from types import SimpleNamespace

        self.orders: list[str] = []
        self.burst_out: list = []
        self.ready_in = ready_in
        self.cfg = SimpleNamespace(power_names=SimpleNamespace(bloon_boost=BOOST))

    def _locked_sets(self):
        return frozenset()

    def _queue_capacity(self, obs):
        return 8

    def _send_cost(self, opt, camo, regrow):
        return 100.0, camo, regrow

    def _power_views(self, obs):
        from types import SimpleNamespace

        return {BOOST: SimpleNamespace(uses_left=1, ready_in=self.ready_in)}

    def _pending_kind(self, kind):
        return False

    def _power_lock_left(self, obs):
        return 0.0

    def _issue_send(self, obs, opt, camo, regrow, cost, out):
        from bloonsim.match.actions import SendBloons
        from bloonsim.players.scripted import _Pending

        out.append(_Pending(SendBloons(opt.bloonset, camo, regrow), int(obs.tick), "send", cost))


def _emit(plan, now, *, burst_mode="pro", stub=None, created=90):
    from types import SimpleNamespace

    from bloonsim.decision.actions import Actuation, SendPlanAction
    from bloonsim.players.scripted import _Budget

    stub = stub or _Stub()
    a = SendPlanAction.from_plan(plan, created, 900, burst=burst_mode, power=BOOST)
    menu = tuple(SimpleNamespace(bloonset=s.bloonset, unlocked=True) for s in plan.sends)
    obs = SimpleNamespace(tick=now, round=19, send_menu=menu)
    acts = a.emit(obs, Actuation(stub, _Budget(5000.0), []))
    return acts, a.order, stub


def test_single_moab_plan_is_send_then_boost_at_spawn_minus_margin(exit_timing):
    p = _single()
    assert p.burst(BOOST) == ((0, "send", "MOABSpaced1"), (158, "power", BOOST))
    assert p.boost_index() == 1  # after the only send
    acts, k, stub = _emit(p, 100)
    assert [type(x).__name__ for x in acts] == ["SendBloons", "ActivatePower"], acts
    assert k.boost_at == 1 and k.boosted and not k.sends and k.boost_spawn == 210
    assert stub.burst_out == [(100, "send", "MOABSpaced1"), (258, "power", BOOST)]
    from bloonsim.live.enact import burst_gaps

    gaps = burst_gaps(acts, stub.burst_out)
    assert gaps[0] is None and gaps[1] == pytest.approx(158 / 60.0)  # the power's gap: spawn - 42 - the send


def test_single_moab_boost_not_ready_holds_the_send(exit_timing):
    acts, k, _ = _emit(_single(), 100, stub=_Stub(ready_in=3.0))
    assert acts == [] and k.sends and not k.boosted and "not ready" in k.waiting


def test_legacy_emit_fires_a_boost_after_the_last_send(exit_timing):
    acts, k, _ = _emit(_single(), 100, burst_mode="")
    assert [type(x).__name__ for x in acts] == ["SendBloons", "ActivatePower"], acts
    assert k.boosted and not k.sends


def test_late_burst_keeps_the_boost_offset_after_the_first_send(exit_timing):
    # 30 ticks late: the send at 130, the boost 158 after it (288, still before the spawn 300)
    acts, k, stub = _emit(_single(), 130)
    assert stub.burst_out == [(130, "send", "MOABSpaced1"), (288, "power", BOOST)] and k.delay == 30
    assert not [s for s in stub.orders if "anchor's spawn" in s]
    # a multi-send exit plan: the delay from the first send, not from the boost (the boost before the third send)
    acts, k, stub = _emit(_plan(258), 120)
    assert stub.burst_out == [(120, "send", "MOABSpaced1"), (132, "send", "ZebraSpaced1"), (278, "power", BOOST),
                              (420, "send", "ZebraSpaced1")], stub.burst_out


def test_late_burst_past_the_spawn_fires_the_boost_with_the_first_send(exit_timing):
    # 60 ticks late: 258 + 60 >= the spawn 300 -> the boost at the first send's tick, one line
    acts, k, stub = _emit(_single(), 160)
    assert [type(x).__name__ for x in acts] == ["SendBloons", "ActivatePower"], acts
    assert stub.burst_out == [(160, "send", "MOABSpaced1"), (160, "power", BOOST)]
    assert len([s for s in stub.orders if "anchor's spawn t300" in s]) == 1, stub.orders
    acts, k, stub = _emit(_plan(258), 160)  # multi-send: right after the first send, never after the spawn
    assert [x[1] for x in stub.burst_out] == ["send", "power", "send", "send"], stub.burst_out
    assert stub.burst_out[1][0] == 160 and k.boosted
