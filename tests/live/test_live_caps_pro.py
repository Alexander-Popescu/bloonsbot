"""Branch live-caps-pro: the actuator's caps from the pro data, the stale rule against long human gaps, the kill
burst's schedule consumed by the executor (``screen.actuator`` / ``live.actuate`` module docstrings).

* the caps: the 1 s / 5 s windows at the pro p99 of the most inputs of one player-match in that window x 1.25 (the
  1 s one at least the 8/s burst peak), ``max_actions`` the pro p99 of inputs per match; a pro-paced burst never
  trips them, a runaway does, and the reason names the pro figures; counted at an order's first input;
* the stale rule: an order whose sampled pair gap (5 s) is pending is paced, not stale (the old 3 s age rule dropped
  it); one held behind a slow order is stale; its decision's old frame is re-planned on the newest frame;
* the kill burst: ``burst_gaps`` maps ``SearchPlayer.burst_out`` to the actions' gaps, the loop hands them to the
  enactor, and the executor lands each order's commit on the schedule (boost +0, MOAB +0.2 s, Zebra +0.75 s, Zebra
  camo +1.3 s) within one client tick, a two-input order included.
"""

from __future__ import annotations

import json
import math
import threading
from types import SimpleNamespace

import pytest

from bloonsim.live.actuate import (PRO_BURST_PER_S, RATE_CAP_MARGIN, ScreenActuator, burst_gaps, cap_arg,
                                   pro_rate_caps)
from bloonsim.match.actions import ActivatePower, PlaceTower, SendBloons
from bloonsim.screen.actuator import (HUMAN_TIMING_FILE, TICK_S, AsyncExecutor, DryRunBackend, HumanGaps, Step,
                                      Timing)


class VClock:
    """A virtual clock shared by the test and the executor's worker; ``sleep`` advances it and runs ``on_sleep``."""

    def __init__(self) -> None:
        self.t = 1000.0
        self.lock = threading.Lock()
        self.on_sleep = None

    def __call__(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        with self.lock:
            self.t += max(0.0, float(s))
        if self.on_sleep is not None:
            self.on_sleep()


def _const(v: float, n: int = 500) -> dict:
    return {"q": [float(v)] * 19, "n": n, "source": "test"}


# ------------------------------------------------------------------------------------------------------------------
# 1. the caps
# ------------------------------------------------------------------------------------------------------------------
def test_the_caps_come_from_the_pro_tables():
    rc = json.loads(HUMAN_TIMING_FILE.read_text(encoding="utf-8"))["rate_caps"]
    caps, max_actions, why = pro_rate_caps()
    by = {c.window_s: c for c in caps}
    p1, p5 = rc["actions_in_1s"]["p99"], rc["actions_in_5s"]["p99"]
    assert by[1.0].max_n == max(PRO_BURST_PER_S, math.ceil(p1 * RATE_CAP_MARGIN))
    assert by[5.0].max_n == math.ceil(p5 * RATE_CAP_MARGIN)
    assert max_actions == math.ceil(rc["actions_per_match"]["p99"])
    # 2026-11-04 tables: 1 s p99 12.31 -> 16, 5 s p99 32 -> 40, inputs per match p99 2715.78 -> 2716
    assert (by[1.0].max_n, by[5.0].max_n, max_actions) == (16, 40, 2716)
    assert "pro p99 12.31" in by[1.0].why and "rate_caps.actions_in_1s" in by[1.0].why
    assert "pro p99 2715.78" in why
    # the pro send figures the caps sit above: p90 28.5 / p95 30 sends in 5 s, 9 sends in 1.33 s (p50)
    sb = json.loads(HUMAN_TIMING_FILE.read_text(encoding="utf-8"))["send_bursts"]
    assert by[5.0].max_n > sb["max_in_5s"]["p99"] and by[5.0].max_n > sb["max_in_5s"]["p95"]
    assert by[1.0].max_n >= 9 / sb["nine_sends_s"]["p50"]
    assert cap_arg("pro") == "pro" and cap_arg("4") == 4.0


def _cap_actuator(clock, **kw):
    ex = SimpleNamespace(backend=DryRunBackend(echo=False), planner=SimpleNamespace(), clock=clock, verify=False,
                         _current=None, submit=lambda *a, **k: None)
    return ScreenActuator(SimpleNamespace(), ex, dry_run=True, clock=clock, **kw), ex


def _go(act, ex, seq, action):
    ex._current = SimpleNamespace(seq=seq, action=action)
    return act.note_order_input()


def test_a_pro_paced_burst_never_trips_the_caps_and_a_runaway_does():
    clock = VClock()
    act, ex = _cap_actuator(clock)
    assert [c.max_n for c in act.rate_caps] == [16, 40] and act.max_actions == 2716
    seq = 0
    # the pros' fastest player-matches: 9 sends in 0.78 s (nine_sends_s p5), bursts back to back for 5 s: 36 orders
    for burst in range(4):
        for k in range(9):
            seq += 1
            assert _go(act, ex, seq, SendBloons("PinkGroup1")) is None, (burst, k)
            clock.sleep(0.78 / 8)
        clock.sleep(0.5)
    assert act.disarmed is None
    clock.sleep(10.0)
    # the old caps (4/s over 5 s) disarmed on the 21st order of one 5 s window
    old, oex = _cap_actuator(clock, max_rate_s=4.0, max_actions=400)
    hits = [_go(old, oex, i, SendBloons("PinkGroup1")) for i in range(1, 22) if not clock.sleep(0.2)]
    assert hits[-1] is not None and all(h is None for h in hits[:-1])
    # a runaway: 17 orders inside one second
    for k in range(17):
        seq += 1
        why = _go(act, ex, seq, SendBloons("RedGroup1"))
        clock.sleep(0.05)
    assert why is not None and act.disarmed == why
    assert why.startswith("rate cap: 17 orders in 1 s (cap 16: pro p99 12.31 of the most inputs of one player-match "
                          "in any 1 s window (max 25, n 570; human_timing.json rate_caps.actions_in_1s) x 1.25)"), why


def test_the_action_cap_and_the_exempt_kinds():
    from bloonsim.match.actions import CollectAt, SetAimPoint

    clock = VClock()
    act, ex = _cap_actuator(clock, max_rate_s=None)
    act.max_actions = 3
    for k in range(10):
        assert _go(act, ex, 100 + k, CollectAt(1.0, 1.0)) is None
        assert _go(act, ex, 200 + k, SetAimPoint(1, 1.0, 1.0)) is None
    assert act._counted == 0
    for k in range(3):
        assert _go(act, ex, k + 1, PlaceTower("DartMonkey", 1.0, 1.0)) is None
        assert _go(act, ex, k + 1, PlaceTower("DartMonkey", 1.0, 1.0)) is None  # its later inputs: same order
    why = _go(act, ex, 4, PlaceTower("DartMonkey", 1.0, 1.0))
    assert why is not None and why.startswith("action cap: order 4 of the match (cap 3")


# ------------------------------------------------------------------------------------------------------------------
# 2. the stale rule
# ------------------------------------------------------------------------------------------------------------------
class _Planner:
    """Fixed steps per action kind (one click each unless ``steps`` says otherwise); the given tables."""

    def __init__(self, human, steps=None):
        self.human = human
        self.timing = Timing()
        self.pacer = None
        self.steps = steps or {}
        self.plans: list[tuple[str, int]] = []

    def plan(self, action, est):
        self.plans.append((type(action).__name__, int(getattr(est, "seq", -1))))
        key = getattr(action, "bloonset", None) or getattr(action, "power", None) or type(action).__name__
        if getattr(action, "camo", False):
            key += "+c"
        return list(self.steps.get(key, [Step("click", (1.0, 1.0), note=str(key), gap="send_switch")]))

    def _deselect(self):
        return []


class _Clicks(DryRunBackend):
    def __init__(self, clock):
        super().__init__()
        self.clock = clock
        self.at: list[tuple[float, str]] = []

    def click(self, x, y, button="left"):
        self.at.append((self.clock(), f"{x:g},{y:g}"))


def _frames(ex, clock):
    n = [0]

    def publish():
        n[0] += 1
        ex.observe(SimpleNamespace(seq=n[0], estimate=SimpleNamespace(seq=n[0]), t_capture_start=clock(),
                                   t_built=clock()))
    return publish


def test_a_long_sampled_gap_is_pacing_not_age_and_the_old_frame_is_replanned():
    clock = VClock()
    # send_switch above the pair: the purchase-after-a-send-cell cap (e10_match13 fix 5) does not bind here
    h = HumanGaps({"distinct": _const(0.3), "send_switch": _const(6.0), "hud_field": _const(0.5),
                   "pair:SendBloons->PlaceTower": _const(5.0)}, rng=__import__("random").Random(1))
    steps = {"PlaceTower": [Step("click", (2.0, 2.0), note="card"), Step("move", (3.0, 3.0), gap="hud_field"),
                            Step("click", (3.0, 3.0), note="field", gap="hover")]}
    pl = _Planner(h, steps)
    b = _Clicks(clock)
    ex = AsyncExecutor(b, pl, verify=False, clock=clock, sleep=clock.sleep, max_age_s=3.0, start=False)
    publish = _frames(ex, clock)
    publish()
    clock.on_sleep = publish  # the feed goes on while the executor waits
    ex._thread.start()
    try:
        t0 = clock()
        ts = ex.submit(SendBloons("RedGroup1"), decision=1, t_decision=t0)
        # [e10_match11] a purchase goes in ahead of a queued routine send: the send is out first (no clock advance)
        assert ts.wait(5.0)
        tp = ex.submit(PlaceTower("DartMonkey", 3.0, 3.0), decision=1, t_decision=t0)
        assert tp.wait(5.0)
    finally:
        ex.close()
    assert ts.ok and tp.ok, (ts.result, tp.result)
    send_t, card_t = b.at[0][0], b.at[1][0]
    # send -> place: the whole 5 s pair gap (commit to commit, less the 0.5 s card -> field lead), not cut to 3 s
    assert card_t - send_t == pytest.approx(4.5, abs=1e-6)
    assert card_t - t0 > 3.0, "the old rule (decision older than 3 s) dropped this order"
    assert ex.dropped == {}
    # its decision's frame was 4.5 s old as it went out: planned again on the newest frame
    assert ex.replanned == 1 and any(r.get("gap") == "replan" for r in tp.gaps), tp.gaps
    assert pl.plans[-1][0] == "PlaceTower" and pl.plans[-1][1] > pl.plans[-2][1]


def test_an_order_held_behind_a_slow_one_is_stale():
    clock = VClock()
    h = HumanGaps({"distinct": _const(0.3), "send_switch": _const(0.2), "send_repeat": _const(0.2)})
    steps = {"RedGroup1": [Step("click", (1.0, 1.0), gap="send_switch"), Step("wait", seconds=4.0)]}
    b = _Clicks(clock)
    ex = AsyncExecutor(b, _Planner(h, steps), verify=False, clock=clock, sleep=clock.sleep, max_age_s=3.0,
                       start=False)
    publish = _frames(ex, clock)
    publish()
    ex._thread.start()
    try:
        t0 = clock()
        slow = ex.submit(SendBloons("RedGroup1"), decision=1, t_decision=t0)
        late = ex.submit(SendBloons("BlueGroup1"), decision=1, t_decision=t0)
        assert slow.wait(5.0) and late.wait(5.0)
    finally:
        ex.close()
    assert slow.ok and not late.ok
    assert late.result.reason.startswith("dropped: stale: 3.80 s behind its paced time"), late.result.reason
    assert len(b.at) == 1


# ------------------------------------------------------------------------------------------------------------------
# 3. the kill burst's schedule
# ------------------------------------------------------------------------------------------------------------------
BOOST = "BloonPower_ImprovedBoost"
#: (intended tick, kind, name) as ``SendPlanAction._emit_burst`` records them: boost +0, MOAB +0.2 s, Zebra +0.75 s,
#: Zebra camo +1.3 s
SCHEDULE = [(6000, "power", BOOST), (6012, "send", "MoabGroup1"), (6045, "send", "ZebraGroup1"),
            (6078, "send", "ZebraGroup1+c")]
ACTIONS = [ActivatePower(BOOST), SendBloons("MoabGroup1"), SendBloons("ZebraGroup1"),
           SendBloons("ZebraGroup1", camo=True)]


def test_burst_gaps_map_the_schedule_to_the_actions():
    assert burst_gaps(ACTIONS, SCHEDULE) == pytest.approx([None, 0.2, 0.55, 0.55])
    # other actions of the decision keep their sampled gap; an unmatched entry is skipped
    acts = [PlaceTower("DartMonkey", 1, 1)] + ACTIONS[:2] + [SendBloons("RedGroup1")]
    assert burst_gaps(acts, SCHEDULE[:2] + [(6020, "send", "Nothing")]) == [None, None, pytest.approx(0.2), None]
    assert burst_gaps(ACTIONS, None) == [None] * 4


def test_the_executor_issues_the_burst_at_its_offsets_within_one_tick():
    clock = VClock()
    h = HumanGaps.load()
    # the camo Zebra is two inputs (the toggle, then the cell): its commit (the cell) lands on the schedule
    steps = {"ZebraGroup1+c": [Step("click", (7.0, 7.0), note="camo toggle", gap="send_switch"),
                               Step("click", (8.0, 8.0), note="zebra cell", gap="send_switch")]}
    b = _Clicks(clock)
    ex = AsyncExecutor(b, _Planner(h, steps), verify=False, clock=clock, sleep=clock.sleep, max_age_s=3.0,
                       start=False)
    publish = _frames(ex, clock)
    publish()
    ex._thread.start()
    try:
        ex.submit(SendBloons("RedGroup1"), decision=1, t_decision=clock())  # an order before the burst
        gaps = burst_gaps(ACTIONS, SCHEDULE)
        ts = [ex.submit(a, decision=2, t_decision=clock(), gap_s=g) for a, g in zip(ACTIONS, gaps)]
        assert all(t.wait(5.0) for t in ts)
    finally:
        ex.close()
    assert all(t.ok for t in ts), [t.result for t in ts]
    commits = [t.t_last_input for t in ts]
    offsets = [c - commits[0] for c in commits]
    for got, want in zip(offsets, (0.0, 0.2, 0.75, 1.3)):
        assert abs(got - want) <= TICK_S, (offsets, want)
    # the camo Zebra's toggle went before its cell by a sampled send_switch gap (fitted under the decision's gap)
    tog = next(t for t, w in b.at if w == "7,7")
    assert commits[3] - tog >= h.table("send_switch").q[0] - 1e-9
    row = next(r for r in ts[3].gaps if r.get("gap") == "between")
    assert row["src"] == "decision" and row["fitted"] and len(row["inner_s"]) == 1
    # a burst order is never superseded by a newer decision's order of the same set
    assert ex.dropped == {}


def test_the_loop_hands_the_burst_gaps_to_the_enactor():
    from bloonsim.live.loop import LiveLoop, _takes_gap

    got = []

    class Enactor:
        def submit(self, action, *, tick, obs=None, decision=0, early=False, gap_s=None):
            got.append((action, gap_s))

    class Old:
        def submit(self, action, *, tick, obs=None, decision=0, early=False):
            got.append((action, "old"))

    assert _takes_gap(Enactor()) and not _takes_gap(Old())
    loop = LiveLoop.__new__(LiveLoop)
    loop._stop_reason = lambda obs: None
    loop._held_back = lambda a, seq: False
    loop.clock = lambda: 0.0
    loop.speed = 1.0
    req = SimpleNamespace(obs=SimpleNamespace(tick=6000), seq=7, issued=[], early=0, held=0)
    from bloonsim.decision.plan import invariants as inv

    inv.stamp(ACTIONS, inv.make_token(7, "send:burst", ACTIONS))  # the planner's (the loop's enactor guard)
    loop.enactor = Enactor()
    loop._issue(ACTIONS, req, False, burst=SCHEDULE)
    assert [g for _a, g in got] == pytest.approx([None, 0.2, 0.55, 0.55])
    got.clear()
    loop.enactor = Old()
    loop._issue(ACTIONS, req, False, burst=SCHEDULE)
    assert [g for _a, g in got] == ["old"] * 4
