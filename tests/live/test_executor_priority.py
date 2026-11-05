"""[live-priority] the queue lanes of ``screen.actuator.AsyncExecutor`` (e10_match10b verdict 8: urgent upgrades
frame-to-input p50 3.5 s / p95 13.9 s behind FIFO eco sends and their sampled gaps; 87 eco sends dropped superseded
or stale only after blocking the queue). Fake clock, fake sleep, no worker thread, no client."""
from __future__ import annotations

from types import SimpleNamespace

from bloonsim.match.actions import CollectAt, SendBloons, UpgradeTower
from bloonsim.screen.actuator import AsyncExecutor, Timing

URGENT = {"urgency": "urgent", "why": "fix:threat", "trigger_age_s": 0.0}


def _exe(on_sleep=None):
    clock = [100.0]

    def sleep(s):
        clock[0] += s
        if on_sleep is not None:
            on_sleep()

    planner = SimpleNamespace(plan=lambda a, e: [], timing=Timing(), human=None)
    ex = AsyncExecutor(SimpleNamespace(), planner, start=False, clock=lambda: clock[0], sleep=sleep,
                       max_age_s=None, max_frame_age_s=None)
    board = SimpleNamespace(collectables=[SimpleNamespace(id=1, x=100.0, y=100.0, expires_in=9.0)], towers=[])
    ex._latest = SimpleNamespace(estimate=SimpleNamespace(observation=SimpleNamespace(my_board=board)), seq=1,
                                 t_capture_start=99.9, t_built=99.95)
    return ex, clock


def _queued(ex):
    return [t.action for t in list(ex._q.queue) if t is not None]


def test_urgent_upgrade_goes_ahead_of_six_paced_eco_sends():
    ex, _ = _exe()
    sends = [SendBloons(bloonset=f"GreenGroup{i}") for i in range(1, 7)]
    for i, s in enumerate(sends):
        ex.submit(s, decision=i + 1, t_decision=99.0, urgency={"urgency": "routine", "why": "eco"})
    up = UpgradeTower(tower_id=7, path=0)
    ex.submit(up, decision=7, t_decision=99.5, urgency=URGENT)
    assert _queued(ex) == [up] + sends
    up2 = UpgradeTower(tower_id=8, path=1)
    ex.submit(up2, decision=8, urgency={"urgency": "urgent", "why": "react"})
    assert _queued(ex)[:2] == [up, up2]  # one lane keeps its order
    assert ex._q.unfinished_tasks == 8


def test_routine_gap_yields_to_an_urgent_order_queued_meanwhile():
    box = {}

    def on_sleep():
        if "up" not in box:
            box["up"] = UpgradeTower(tower_id=3, path=0)
            ex.submit(box["up"], decision=9, urgency=URGENT)

    ex, _ = _exe(on_sleep)
    ex.pacer.last, ex.pacer.prev = 100.0, SendBloons(bloonset="RedGroup1")
    send = SendBloons(bloonset="GreenGroup1")
    ex.submit(send, decision=1)
    t = ex._q.get()
    ex._run_ticket(t)
    assert t.result is None and t.yielded == 1  # not finished, no input
    assert ex.pacer.prev.bloonset == "RedGroup1"
    assert _queued(ex) == [box["up"], send]


def test_settle_past_its_gap_is_not_interrupted():
    ex, clock = _exe()
    ex.pacer._first, ex.pacer.not_before = True, clock[0] - 0.5  # gap already over: the inputs go now
    ex.pacer.settle("paced", interrupt=lambda: True)
    assert ex.pacer.interrupted is False
    ex.pacer._first, ex.pacer.not_before = True, clock[0] + 2.0
    ex.pacer.settle("paced", interrupt=lambda: True)
    assert ex.pacer.interrupted is True


def test_decision_paced_and_urgent_orders_never_yield():
    hits = []
    ex, _ = _exe(lambda: hits.append(1))
    ex.pacer.last, ex.pacer.prev = 100.0, SendBloons(bloonset="RedGroup1")
    ex.submit(UpgradeTower(tower_id=4, path=0), decision=1, urgency={"urgency": "urgent", "why": "kill:x"})
    ex.submit(SendBloons(bloonset="PinkGroup1"), decision=2, gap_s=0.5)
    ex.submit(UpgradeTower(tower_id=5, path=0), decision=3, urgency=URGENT)
    t = ex._q.get()
    assert isinstance(t.action, UpgradeTower)
    ex.pacer.settle("paced", interrupt=None)
    assert AsyncExecutor.lane(t) == 1


def test_superseded_eco_send_never_enters_the_queue():
    ex, _ = _exe()
    old = SendBloons(bloonset="GreenGroup1")
    t_old = ex.submit(old, decision=1)
    new = SendBloons(bloonset="GreenGroup1")
    ex.submit(new, decision=2)
    assert _queued(ex) == [new]
    assert t_old.result is not None and "superseded" in t_old.result.reason and "at submit" in t_old.result.reason
    late = ex.submit(SendBloons(bloonset="GreenGroup1"), decision=1)  # an older decision's order, after the newer
    assert late.result is not None and "superseded" in late.result.reason
    assert _queued(ex) == [new]
    assert ex.dropped.get("superseded") == 2
    assert ex._q.unfinished_tasks == 1


def test_collects_still_go_first():
    ex, _ = _exe()
    send = SendBloons(bloonset="GreenGroup1")
    ex.submit(send, decision=1)
    up = UpgradeTower(tower_id=7, path=0)
    ex.submit(up, decision=2, urgency=URGENT)
    col = CollectAt(x=100.0, y=100.0)
    ex.submit(col, decision=3)
    assert _queued(ex) == [col, up, send]
