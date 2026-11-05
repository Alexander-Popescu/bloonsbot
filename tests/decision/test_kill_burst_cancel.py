"""T4 (docs/decision/OVERHAUL_PLAN_2026-11-05.md): the executor cancels a kill order whole when an input slips > 3 s
(``live.actuate.KillBurstGuard``); the player releases the order and the pending kill on the first ``burst
cancelled`` result and never re-sends that plan in the same round."""

from __future__ import annotations

from types import SimpleNamespace

from bloonsim.decision.actions import KillOrder
from bloonsim.decision.player import SearchPlayer

KEY = "2xMOABSpaced1|allout"


def _order(created: int, issued: int = 0) -> KillOrder:
    return KillOrder(sends=[("MOABSpaced1", False, False)] * 2, boost=False, created=created, expires=created + 900,
                     label=KEY, cost=2000.0, issued=issued)


def _stub() -> SimpleNamespace:
    p = SimpleNamespace(kill_gate_stats={}, orders=[], _kill=_order(100, issued=1),
                        _kill_pending={"plan": SimpleNamespace(key="1xZOMG|allout")}, _kill_cancelled={},
                        _kill_gate=SimpleNamespace(failed={}), _kill_sig=("sig",), _next_kill=99999,
                        _option_row=lambda *a, **k: None)

    def drop(obs, why):  # noqa: ANN001
        p._kill_pending = None

    p._drop_kill_pending = drop
    return p


def _result(tick: int) -> SimpleNamespace:
    return SimpleNamespace(status="dropped", reason="burst cancelled: input 3 of kill order 7 (kill) 4.10 s behind its "
                           "schedule (> 3 s): the order is cancelled whole", ticket=SimpleNamespace(tick=tick),
                           action=SimpleNamespace())


def test_burst_cancelled_releases_the_order_and_is_not_resent_this_round():
    p = _stub()
    obs = SimpleNamespace(tick=130, round=14)
    for r in (_result(120), _result(121)):  # the stream: every later send of the burst comes back dropped
        SearchPlayer._kill_burst_cancelled(p, obs, r)
    assert p._kill is None and p._kill_pending is None
    assert p._kill_cancelled == {14: {KEY, "1xZOMG|allout"}}
    assert KEY in p._kill_gate.failed  # the next kill scan's gate knows it
    assert p._next_kill == 130 and p._kill_sig is None
    assert p.kill_gate_stats == {"burst_cancel_results": 2, "burst_cancelled": 1}
    # the next decision's scan makes the same plan again: it is dropped before any send
    p._kill = _order(140)
    assert SearchPlayer._kill_orders(p, SimpleNamespace(tick=140, round=14), None) is False
    assert p._kill is None and p.kill_gate_stats["cancelled_resend"] == 1
    assert "cancelled this round" in p.orders[-1]


def test_a_late_cancel_result_does_not_end_a_newer_order():
    p = _stub()
    p._kill = _order(200)
    SearchPlayer._kill_burst_cancelled(p, SimpleNamespace(tick=210, round=15), _result(150))
    assert p._kill is not None and p._kill.created == 200  # made after the cancelled burst's ticket
