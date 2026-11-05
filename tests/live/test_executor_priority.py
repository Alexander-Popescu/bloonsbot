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


class _Table:
    kind = "reaction:all"

    def quantile(self, u):
        return 2.0 + 8.0 * u  # p75 = 8.0


class _Human:
    floor_s = 0.0167

    def reaction(self, rush_class=None):
        return _Table(), 17.0

    def between(self, prev, action):
        return "distinct"

    def sample(self, kind, hi=None):
        return 1.5

    def table(self, kind):
        return SimpleNamespace(kind=kind)

    def lead(self, action):
        return None


def _pacer():
    from bloonsim.screen.actuator import InputPacer

    clock = [100.0]
    p = InputPacer(lambda: _Human(), lambda: Timing(), lambda: clock[0], lambda s: None)
    p.last, p.prev = 99.0, SendBloons(bloonset="RedGroup1")
    return p, clock


def test_urgent_17s_sample_with_4s_deadline_goes_within_3_3s():
    from bloonsim.screen.actuator import Urgency

    p, clock = _pacer()
    u = Urgency.coerce({"urgency": "urgent", "why": "fix:threat", "trigger_age_s": 0.0, "deadline_in_s": 4.0},
                       clock[0])
    p.begin(UpgradeTower(tower_id=1, path=0), t_ready=clock[0], urgency=u)
    assert p.not_before - clock[0] <= 3.3 + 1e-9
    row = p.log[0]
    assert row["capped"].startswith("deadline 4.00") and row["sample_s"] == 17.0 and row["cap_s"] == 3.3


def test_urgent_without_deadline_capped_at_p75():
    from bloonsim.screen.actuator import Urgency

    p, clock = _pacer()
    u = Urgency.coerce({"urgency": "urgent", "why": "react", "trigger_age_s": 1.0}, clock[0])
    p.begin(UpgradeTower(tower_id=1, path=0), t_ready=clock[0], urgency=u)
    assert abs(p.not_before - (99.0 + 8.0)) < 1e-9  # trigger 99.0 + p75 8.0
    assert p.log[0]["capped"] == "p75" and p.log[0]["sample_s"] == 17.0


def test_routine_order_pacing_unchanged_by_the_caps():
    p, clock = _pacer()
    p.begin(UpgradeTower(tower_id=1, path=0), t_ready=clock[0],
            urgency=AsyncExecutor and __import__("bloonsim.screen.actuator", fromlist=["Urgency"]).Urgency(
                "routine", "upgrade", None, None, 200.0))
    row = p.log[0]
    assert row["rule"] == "routine" and "capped" not in row
    assert abs(p.not_before - (99.0 + 1.5)) < 1e-9


def test_loop_mark_carries_the_deadline():
    from bloonsim.live.loop import _urgency_mark

    m = _urgency_mark({"urgency": "urgent", "why": "fix:threat", "trigger_tick": 100, "deadline_tick": 340},
                      obs_tick=200, ticks_per_s=60.0, frame_age_s=0.1)
    assert abs(m["deadline_in_s"] - (140 / 60.0 - 0.1)) < 1e-6
    assert "deadline_in_s" not in _urgency_mark({"urgency": "routine", "deadline_tick": 5}, 0, 60.0, 0.0)


def test_collects_still_go_first():
    ex, _ = _exe()
    send = SendBloons(bloonset="GreenGroup1")
    ex.submit(send, decision=1)
    up = UpgradeTower(tower_id=7, path=0)
    ex.submit(up, decision=2, urgency=URGENT)
    col = CollectAt(x=100.0, y=100.0)
    ex.submit(col, decision=3)
    assert _queued(ex) == [col, up, send]
