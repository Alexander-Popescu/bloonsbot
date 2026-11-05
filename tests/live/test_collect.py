"""[live-collect-now] the collect lane of ``screen.actuator.AsyncExecutor`` (e10_match10b: "you let bananas despawn":
CollectAt waited p50 5.7 s in the FIFO behind paced sends / upgrades, 47 dropped stale, pickups live 15 s)."""
from __future__ import annotations

import math
from types import SimpleNamespace

from bloonsim.match.actions import CollectAt, SendBloons
from bloonsim.screen.actuator import AsyncExecutor, InputPacer


def _est(pickups, towers=()):
    board = SimpleNamespace(collectables=[SimpleNamespace(id=i, x=x, y=y, expires_in=e) for i, x, y, e in pickups],
                            towers=list(towers))
    return SimpleNamespace(observation=SimpleNamespace(my_board=board))


def _exe(est):
    clock = [100.0]
    ex = AsyncExecutor(SimpleNamespace(), SimpleNamespace(), start=False, clock=lambda: clock[0],
                       sleep=lambda s: None, max_age_s=3.0)
    ex._latest = SimpleNamespace(estimate=est, seq=1, t_capture_start=99.9, t_built=99.95)
    return ex, clock


def _queued(ex):
    return [t.action for t in list(ex._q.queue) if t is not None]


def test_collect_jumps_queued_paced_send():
    ex, _ = _exe(_est([(1, 100.0, 100.0, 10.0)]))
    send = SendBloons(bloonset="GreenGroup1")
    ex.submit(send, decision=1, t_decision=99.0)
    col = CollectAt(x=100.0, y=100.0)
    ex.submit(col, decision=1, t_decision=99.0)
    assert _queued(ex) == [col, send]
    assert ex._q.unfinished_tasks == 2


def test_collects_ordered_by_expiry():
    ex, _ = _exe(_est([(1, 100.0, 100.0, 9.0), (2, 300.0, 100.0, 2.0), (3, 200.0, 300.0, 5.0)]))
    send = SendBloons(bloonset="GreenGroup1")
    ex.submit(send, decision=1)
    a, b, c = CollectAt(x=100.0, y=100.0), CollectAt(x=300.0, y=100.0), CollectAt(x=200.0, y=300.0)
    for x in (a, b, c):
        ex.submit(x, decision=2)
    assert _queued(ex) == [b, c, a, send]


def test_collect_never_stale_nor_superseded():
    ex, clock = _exe(_est([(1, 100.0, 100.0, 10.0)]))
    t = ex.new_ticket(CollectAt(x=100.0, y=100.0), decision=1, t_decision=80.0)
    ex.pacer.due = 50.0  # 50 s behind its paced time
    clock[0] = 100.0
    assert ex.drop_reason(t, paced=True) is None


def test_pickup_past_margin_skipped_with_reason():
    ex, _ = _exe(_est([(1, 100.0, 100.0, 0.2)]))
    t = ex.new_ticket(CollectAt(x=100.0, y=100.0), decision=1)
    why = ex.collect_skip(t, ex._latest.estimate)
    assert why is not None and why.startswith("skipped: pickup expires in 0.20 s")
    ok = ex.new_ticket(CollectAt(x=100.0, y=100.0), decision=1)
    assert ex.collect_skip(ok, _est([(1, 100.0, 100.0, 3.0)])) is None
    assert ex.collect_skip(ok, _est([(1, 100.0, 100.0, 0.0)])) is None  # 0 = never expires
    gone = ex.collect_skip(ok, _est([(1, 300.0, 300.0, 3.0)]))
    assert gone is not None and gone.startswith("skipped: no own pickup")


def test_run_ticket_skips_expiring_pickup_without_input():
    ex, _ = _exe(_est([(1, 100.0, 100.0, 0.1)]))
    posted = []
    ex.planner = SimpleNamespace(plan=lambda a, e: posted.append(a) or [])
    t = ex.new_ticket(CollectAt(x=100.0, y=100.0), decision=1)
    ex._run_ticket(t)
    assert t.result is not None and not t.result.ok and t.result.reason.startswith("skipped:")
    assert posted == []


def test_pacer_collect_waits_only_the_floor():
    clock = [10.0]
    human = SimpleNamespace(floor_s=0.017, between=lambda p, a: "distinct",
                            sample=lambda k, hi=None: 3.0, lead=lambda a: None)
    p = InputPacer(lambda: human, lambda: None, lambda: clock[0], lambda s: None)
    p.last, p.prev = 9.9, SendBloons(bloonset="GreenGroup1")
    p.begin(CollectAt(x=1.0, y=2.0), t_ready=10.0)
    assert p.log[0]["rule"] == "collect"
    assert math.isclose(p.not_before, 9.9 + 0.017)
