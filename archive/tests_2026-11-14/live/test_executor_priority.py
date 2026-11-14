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


def _react_begin(tag):
    """A react order's tag (player._urgency_tag + the scan's first leak) through the loop's mark into the pacer."""
    from bloonsim.live.loop import _urgency_mark
    from bloonsim.screen.actuator import Urgency

    p, clock = _pacer()
    m = _urgency_mark(tag, obs_tick=14703, ticks_per_s=60.0, frame_age_s=0.0)
    p.begin(UpgradeTower(tower_id=4066, path=0), t_ready=clock[0], urgency=Urgency.coerce(m, clock[0]))
    return p, clock, m


def test_react_order_with_a_3s_deadline_first_input_within_2_3s():
    # e10_match11 seq 334 / 340: react upgrades on 14.4-14.6 s samples, capped only at the p75 7.53 s
    p, clock, m = _react_begin({"urgency": "urgent", "why": "react", "trigger_tick": 14703,
                                "deadline_tick": 14703 + 180})
    assert abs(m["deadline_in_s"] - 3.0) < 1e-6
    assert p.not_before - clock[0] <= 2.3 + 1e-9
    assert p.log[0]["capped"].startswith("deadline 3.00") and p.log[0]["sample_s"] == 17.0


def test_react_order_without_a_deadline_keeps_the_p75_cap():
    p, clock, m = _react_begin({"urgency": "urgent", "why": "react", "trigger_tick": 14703})
    assert "deadline_in_s" not in m
    assert abs(p.not_before - (clock[0] + 8.0)) < 1e-9  # trigger now + p75 8.0
    assert p.log[0]["capped"] == "p75"


ECO = {"urgency": "routine", "why": "eco"}


def test_place_tower_runs_before_twelve_queued_routine_sends():
    """e10_match11 actions 217 / 228: a farm queued behind the eco send chain waited past the stale cap."""
    from bloonsim.match.actions import PlaceTower

    ex, _ = _exe()
    sends = [SendBloons(bloonset=f"GreenGroup{i}") for i in range(1, 13)]
    for i, s in enumerate(sends):
        ex.submit(s, decision=i + 1, t_decision=99.0, urgency=ECO)
    farm = PlaceTower(tower="BananaFarm", x=132.0, y=250.0)
    tf = ex.submit(farm, decision=13, t_decision=99.5, urgency={"urgency": "routine", "why": "farm"})
    assert _queued(ex) == [farm] + sends and tf.jumped == 12
    up = UpgradeTower(tower_id=3, path=0)  # a second purchase keeps its order behind the first one
    assert ex.submit(up, decision=14).jumped == 12
    assert _queued(ex) == [farm, up] + sends
    t = ex._q.get()
    ex._run_ticket(t)
    assert t is tf and t.ok
    assert {"gap": "jumped", "sends": 12} == {k: t.gaps[1][k] for k in ("gap", "sends")}
    assert t.gaps[0]["gap"] == "between"  # the between row stays first (tools/match_reading.py)


def test_routine_send_waiting_its_gap_yields_to_a_purchase():
    from bloonsim.match.actions import PlaceTower

    box = {}

    def on_sleep():
        if "farm" not in box:
            box["farm"] = PlaceTower(tower="BananaFarm", x=70.0, y=98.0)
            ex.submit(box["farm"], decision=9)

    ex, _ = _exe(on_sleep)
    ex.pacer.last, ex.pacer.prev = 100.0, SendBloons(bloonset="RedGroup1")
    send, send2 = SendBloons(bloonset="GreenGroup1"), SendBloons(bloonset="GreenGroup2")
    ex.submit(send, decision=1)
    ex.submit(send2, decision=2)
    t = ex._q.get()
    ex._run_ticket(t)
    assert t.result is None and t.yielded == 1
    assert _queued(ex) == [box["farm"], send, send2]  # the yielded send back behind the purchase, ahead of send2


def test_old_purchase_is_not_stale_but_an_old_send_is():
    from bloonsim.match.actions import ActivatePower, PlaceTower

    ex, clock = _exe()
    ex.max_age_s = 3.0
    farm = PlaceTower(tower="BananaFarm", x=154.0, y=98.0)
    tf = ex.submit(farm, decision=1, t_decision=clock[0])
    boost = ActivatePower(power="EcoBoost")
    tb = ex.submit(boost, decision=1, t_decision=clock[0])
    ts = ex.submit(SendBloons(bloonset="GreenGroup1"), decision=1, t_decision=clock[0])
    clock[0] += 6.0  # all three 6 s behind their paced time (submit), none superseded
    for _ in range(3):
        ex._run_ticket(ex._q.get())
    assert tf.ok and tb.ok
    assert not ts.ok and ts.result.reason.startswith("dropped: stale: 6.00 s")
    assert ex.dropped == {"stale": 1}
    # a superseded purchase is still dropped
    old = ex.submit(PlaceTower(tower="DartMonkey", x=1.0, y=1.0), decision=2)
    ex.submit(PlaceTower(tower="DartMonkey", x=2.0, y=2.0), decision=3)
    assert old.result is not None and "superseded" in old.result.reason


def test_kill_burst_sends_stay_ahead_of_a_routine_purchase():
    from bloonsim.live.actuate import KillBurstGuard
    from bloonsim.match.actions import PlaceTower

    ex, _ = _exe()
    ex.burst_guard = KillBurstGuard()
    kill = {"urgency": "urgent", "why": "kill:r9", "trigger_age_s": 0.0}
    early = PlaceTower(tower="BananaFarm", x=10.0, y=10.0)
    ex.submit(early, decision=1)
    burst = [SendBloons(bloonset=f"BlackGroup{i}") for i in range(1, 4)]
    for i, s in enumerate(burst):
        ex.submit(s, decision=2, gap_s=None if i == 0 else 0.4, urgency=kill)
    eco = SendBloons(bloonset="GreenGroup1")
    ex.submit(eco, decision=2, urgency=ECO)
    late = PlaceTower(tower="DartMonkey", x=20.0, y=20.0)
    tl = ex.submit(late, decision=3)
    assert _queued(ex) == burst + [early, late, eco]
    assert tl.jumped == 1


def test_urgent_fix_still_goes_ahead_of_a_purchase():
    from bloonsim.match.actions import PlaceTower

    ex, _ = _exe()
    sends = [SendBloons(bloonset=f"GreenGroup{i}") for i in range(1, 4)]
    for i, s in enumerate(sends):
        ex.submit(s, decision=i + 1, urgency=ECO)
    farm = PlaceTower(tower="BananaFarm", x=132.0, y=250.0)
    ex.submit(farm, decision=4)
    fix = UpgradeTower(tower_id=7, path=0)
    ex.submit(fix, decision=5, urgency=URGENT)
    col = CollectAt(x=100.0, y=100.0)
    ex.submit(col, decision=6)
    assert _queued(ex) == [col, fix, farm] + sends


def test_collects_still_go_first():
    ex, _ = _exe()
    send = SendBloons(bloonset="GreenGroup1")
    ex.submit(send, decision=1)
    up = UpgradeTower(tower_id=7, path=0)
    ex.submit(up, decision=2, urgency=URGENT)
    col = CollectAt(x=100.0, y=100.0)
    ex.submit(col, decision=3)
    assert _queued(ex) == [col, up, send]


REACT = {"urgency": "urgent", "why": "react", "trigger_age_s": 0.0}
SCAN = {"urgency": "urgent", "why": "fix:scan", "trigger_age_s": 0.0}


def test_scan_fix_goes_ahead_of_the_react_chain_and_keeps_its_copy():
    """e10_match12 t16563 / t16627: the react chain's Ace 44 path-2 copy was dropped as superseded by the fix's
    (decision 504), the fix's copy then waited behind eight Chipper tiers and was itself superseded."""
    ex, _ = _exe()
    chain = [UpgradeTower(844, 0), UpgradeTower(44, 1), UpgradeTower(1435, 0)]
    for a in chain:
        ex.submit(a, decision=501, urgency=REACT)
    fix = UpgradeTower(44, 1)
    tf = ex.submit(fix, decision=504, urgency=SCAN)
    assert _queued(ex) == [fix, chain[0], chain[2]]  # the react copy of 44/1 dropped, the fix ahead of the chain
    late = ex.submit(UpgradeTower(44, 1), decision=541, urgency=REACT)  # a later react copy while the fix is queued
    assert late.result is not None and "superseded by fix:scan" in late.result.reason
    assert ex.drop_reason(tf) is None  # a newer react decision never supersedes the fix
    newer = ex.submit(UpgradeTower(44, 1), decision=524, urgency=SCAN)  # the fix's own re-issue still does
    assert "superseded" in (tf.result.reason if tf.result else ex.drop_reason(tf) or "")
    assert newer.result is None


def test_kill_order_stays_ahead_of_a_scan_fix():
    ex, _ = _exe()
    k = UpgradeTower(5, 0)
    ex.submit(k, decision=1, urgency={"urgency": "urgent", "why": "kill:x", "trigger_age_s": 0.0})
    r = UpgradeTower(6, 0)
    ex.submit(r, decision=1, urgency=REACT)
    f = UpgradeTower(7, 0)
    ex.submit(f, decision=2, urgency=SCAN)
    assert _queued(ex) == [k, f, r]


class _CellHuman(_Human):
    def sample(self, kind, hi=None):
        return {"send_switch": 0.3, "send_repeat": 0.25}.get(kind, 6.41)  # m13 t3603: pair sample 6.41 s

    def between(self, prev, action):
        from bloonsim.screen.actuator import HumanGaps

        return HumanGaps.between(prev, action)


def test_purchase_behind_twelve_queued_sends_goes_after_the_current_cell():
    """e10_match13 fix 5: farm #1 (t3603) waited 4.26 s of a 6.41 s `pair:SendBloons->PlaceTower` sample after the
    current send; farm #3 (t11171) 3.10 s of `pair:CollectAt->PlaceTower`. A purchase goes after the current cell."""
    from bloonsim.match.actions import PlaceTower
    from bloonsim.screen.actuator import InputPacer

    ex, clock = _exe()
    ex.pacer = InputPacer(lambda: _CellHuman(), lambda: Timing(), lambda: clock[0], lambda s: None)
    sends = [SendBloons(bloonset="PinkGroup1") for _ in range(12)]
    for i, s in enumerate(sends):
        ex.submit(s, decision=1, t_decision=99.0, urgency=ECO)  # the live eco cells: routine, sampled gaps
    ex.pacer.last, ex.pacer.prev = clock[0], sends[0]  # the current cell's last input just went
    farm = PlaceTower(tower="BananaFarm", x=54.0, y=246.0)
    tf = ex.submit(farm, decision=13, t_decision=clock[0], urgency={"urgency": "routine", "why": "farm"})
    assert _queued(ex)[0] is farm
    ex.pacer.begin(farm, t_ready=clock[0], urgency=tf.urgency)
    assert ex.pacer.not_before - clock[0] <= 0.3 + 1e-9  # within one send gap
    row = ex.pacer.log[0]
    assert row["capped"] == "send cell" and row["kind"] == "pair:SendBloons->PlaceTower"
    ex.pacer.prev = CollectAt(x=1.0, y=1.0)
    ex.pacer.begin(farm, t_ready=clock[0], urgency=tf.urgency)
    assert ex.pacer.not_before - clock[0] <= 0.3 + 1e-9
    ex.pacer.prev = UpgradeTower(3, 0)  # not after a send cell: the pair gap stands
    ex.pacer.begin(farm, t_ready=clock[0], urgency=tf.urgency)
    assert abs(ex.pacer.not_before - clock[0] - 6.41) < 1e-9
