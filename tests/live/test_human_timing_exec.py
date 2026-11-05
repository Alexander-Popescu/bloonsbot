"""The executor's human input timing and the placement jitter (branch live-human-timing; ``screen.actuator`` module
docstring, ``live.actuate.MemoryActionPlanner.jitter_point``).

Owner 2026-11-04: "every input needs this treatment, bruh half a second between each send is not human at all thats
incredibly slow you literally have real data"; "placements should have minor spacing randomness compared to the
hardcoded placements, so it doesnt repeat identically each game and gets flagged serverside".

* the executor tables (``decision/human_timing.json`` key ``executor``, ``tools/timing_tables.py``) are there and are
  quantile grids; sampled gaps lie inside each table's p5 .. p95 and vary; two sessions draw different gaps;
* a nine-send burst through the pacer lasts what the pros' nine-send runs last (``send_bursts.nine_sends_s`` p50);
* an order's between-actions gap is the pair's table, less its pre-sampled lead sub-step; a decision's gap replaces
  the sample; a long pair gap is kept whole (live-caps-pro: no age cut, the stale rule measures from the paced time);
* the blocking executor and the async executor log every gap; the actuation rows carry them;
* the placement jitter: two sessions place one asked spot differently, every jittered point keeps the footprint's
  room, the radial offsets follow the measured pro scatter, an illegal neighbourhood falls back to the asked point.
"""

from __future__ import annotations

import json
import math
import random
import statistics
import time
from types import SimpleNamespace

import numpy as np
import pytest

from bloonsim.live.actuate import MemoryActionPlanner
from bloonsim.match.actions import PlaceTower, SendBloons, UpgradeTower
from bloonsim.screen.actuator import (GAP_GRID, HUMAN_TIMING_FILE, INPUT_FLOOR_S, AsyncExecutor, DryRunBackend,
                                      Executor, HumanGaps, InputPacer, Step, Timing, load_executor_tables)

KINDS = ("send_repeat", "send_switch", "upgrade_repeat", "button_to_button", "target_repeat", "hud_field",
         "placement", "other_tower", "distinct")


def _data() -> dict:
    return json.loads(HUMAN_TIMING_FILE.read_text(encoding="utf-8"))


class VClock:
    """A virtual clock: ``sleep`` advances it (the pacer's waits cost no wall time)."""

    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += max(0.0, float(s))


def _pacer(human: HumanGaps, clock: VClock) -> InputPacer:
    return InputPacer(lambda: human, lambda: Timing(), clock, clock.sleep)


# ------------------------------------------------------------------------------------------------------------------
def test_executor_tables_are_measured_quantile_grids():
    ex = load_executor_tables()
    for k in KINDS:
        row = ex[k]
        q = row["q"]
        assert len(q) == len(GAP_GRID) and all(b >= a for a, b in zip(q, q[1:])), k
        assert row["n"] >= 100 and row["source"], (k, row["n"])
    assert ex["place_jitter"]["small"]["sigma"] > 0 and ex["place_jitter"]["big"]["sigma"] > 0
    # the same-button send repeat is the fast hand: p50 under a quarter second (the owner's "half a second between
    # each send is not human")
    assert ex["send_repeat"]["q"][9] < 0.25


def test_sampled_gaps_lie_inside_the_tables_p5_p95_and_vary():
    h = HumanGaps.load()
    for k in KINDS:
        t = h.table(k)
        xs = [h.sample(k) for _ in range(600)]
        lo, hi = max(INPUT_FLOOR_S, t.q[0]), t.q[-1]
        assert all(lo - 1e-9 <= x <= hi + 1e-9 for x in xs), (k, min(xs), max(xs), lo, hi)
        assert len({round(x, 6) for x in xs}) > 300, k  # never a constant
        assert statistics.pstdev(xs) > 0.0
        # the samples' median sits on the table's p50 (the inverse CDF on [0.05, 0.95] keeps the median)
        assert abs(statistics.median(xs) - t.q[9]) <= 0.15 * (hi - lo) + 1e-3, k


def test_two_sessions_draw_different_gaps():
    a, b = HumanGaps.load(), HumanGaps.load()
    assert [round(a.sample("send_repeat"), 6) for _ in range(20)] != [round(b.sample("send_repeat"), 6)
                                                                       for _ in range(20)]


def test_between_kinds():
    s = SendBloons("RedGroup1")
    assert HumanGaps.between(s, SendBloons("RedGroup1")) == "send_repeat"
    assert HumanGaps.between(s, SendBloons("RedGroup1", camo=True)) == "send_switch"
    assert HumanGaps.between(UpgradeTower(1, 0), UpgradeTower(1, 0)) == "upgrade_repeat"
    assert HumanGaps.between(UpgradeTower(1, 0), UpgradeTower(1, 1)) == "button_to_button"
    assert HumanGaps.between(UpgradeTower(1, 0), UpgradeTower(2, 0)) == "other_tower"
    assert HumanGaps.between(PlaceTower("DartMonkey", 1, 1), PlaceTower("DartMonkey", 5, 5)) == "placement"
    k = HumanGaps.between(s, PlaceTower("DartMonkey", 1, 1))
    assert k == "pair:SendBloons->PlaceTower"
    h = HumanGaps.load()
    assert h.table(k).kind in (k, "distinct")
    assert h.table("pair:UpgradeTower->SellTower").kind == "distinct"  # a hotkey artifact pair: the pooled table


def _burst(pacer: InputPacer, clock: VClock, n: int = 9, bloonset: str = "PinkGroup1") -> list[float]:
    """``n`` one-click send orders through the pacer; the click times."""
    ts = []
    for _ in range(n):
        a = SendBloons(bloonset)
        pacer.begin(a)
        pacer.before("send_switch", "send cell")
        ts.append(clock())
        pacer.after()
        pacer.take_log()
    return ts


def test_a_nine_send_burst_lasts_what_the_pros_nine_sends_last():
    pro = _data()["send_bursts"]["nine_sends_s"]
    clock = VClock()
    h = HumanGaps.load()
    p = _pacer(h, clock)
    _burst(p, clock, 1)  # the order before the burst
    clock.sleep(10.0)
    durs = []
    for _ in range(300):
        ts = _burst(p, clock, 9)
        durs.append(ts[-1] - ts[0])
        clock.sleep(10.0)
    med = statistics.median(durs)
    assert abs(med - pro["p50"]) <= 0.15 * pro["p50"], (med, pro)
    assert pro["p5"] * 0.8 <= min(durs) and max(durs) <= pro["p95"] * 1.25, (min(durs), max(durs), pro)
    # never two sends in one tick, never all at once
    ts = _burst(p, clock, 9)
    assert min(b - a for a, b in zip(ts, ts[1:])) >= INPUT_FLOOR_S - 1e-9


def test_the_first_input_waits_the_pair_gap_less_the_lead_and_the_lead_is_used_once():
    clock = VClock()
    h = HumanGaps.load()
    p = _pacer(h, clock)
    p.begin(SendBloons("RedGroup1"))
    p.before(None)
    p.after()
    t0 = clock()
    p.begin(UpgradeTower(3, 0))
    row = p.log[0]
    assert row["gap"] == "between" and row["kind"] == "pair:SendBloons->UpgradeTower" and row["lead"] == "hud_field"
    assert row["first_s"] == pytest.approx(max(INPUT_FLOOR_S, row["total_s"] - row["lead_s"]), abs=2e-4)
    p.before("hud_field", "select")  # the order's first input: the between gap
    assert clock() - t0 == pytest.approx(row["first_s"], abs=2e-4)
    p.after()
    t1 = clock()
    p.before("hud_field", "upgrade button")  # the lead: the pre-sampled value
    assert clock() - t1 == pytest.approx(row["lead_s"], abs=2e-4)
    p.after()
    t2 = clock()
    p.before("key", "escape")  # a fresh sample of its own table
    g = clock() - t2
    t = h.table("key")
    assert t.q[0] - 1e-9 <= g <= t.q[-1] + 1e-9
    log = p.take_log()
    assert [r.get("gap") for r in log] == ["between", "first", "hud_field", "key"]
    assert all("waited_s" in r for r in log[1:])


def test_a_decision_gap_replaces_the_sample_and_a_long_pair_gap_is_kept_whole():
    clock = VClock()
    h = HumanGaps.load()
    p = _pacer(h, clock)
    p.begin(SendBloons("RedGroup1"))
    p.before(None)
    p.after()
    p.begin(SendBloons("RedGroup1"), gap_s=0.7)
    assert p.log[0]["src"] == "decision" and p.log[0]["total_s"] == pytest.approx(0.7)
    t0 = clock()
    p.before("send_switch")
    assert clock() - t0 == pytest.approx(0.7, abs=1e-6)
    p.after()
    # [live-caps-pro] a slow pair is never cut to an age budget (the stale rule measures from the paced time,
    # tests/live/test_live_caps_pro.py); [e10_match13 fix 5] but a purchase right after a send cell goes after that
    # cell: its gap is the pair sample or one send-cell sample, whichever is shorter
    t = h.table("pair:SendBloons->PlaceTower")
    cell = h.table("send_switch")
    tot = []
    for _ in range(200):
        p.prev = SendBloons("RedGroup1")
        p.begin(PlaceTower("DartMonkey", 10, 10))
        tot.append(p.log[0]["total_s"])
        if p.log[0].get("capped") == "send cell":
            assert p.log[0]["total_s"] == pytest.approx(max(h.floor_s, p.log[0]["cell_s"]), abs=1e-4)
    assert all(x <= t.q[-1] + 1e-6 for x in tot)
    assert statistics.median(tot) <= max(cell.q[-1], h.floor_s) + 1e-6


def test_an_urgent_order_waits_the_reaction_time_from_its_trigger_not_the_pair_gap():
    """[live-urgency] Urgent: the first input is due at trigger + the reaction draw (the rush class's table, else the
    pooled one); a trigger older than the draw goes at once (one floor after the previous input); a decision gap
    (a burst's later input) keeps its schedule; routine keeps the pair gap."""
    from bloonsim.screen.actuator import Urgency

    class Pinned(HumanGaps):
        def reaction(self, rush_class=None):
            t = self.reaction_table(rush_class)
            return t, t.quantile(0.5)

    clock = VClock()
    h = Pinned.load()
    p = _pacer(h, clock)
    p.begin(SendBloons("RedGroup1"))
    p.before(None)
    p.after()
    p50 = h.reaction_table().q[9]
    # a trigger 4 s old: past the pooled p50 (3.52 s): at once
    t0 = clock()
    p.begin(PlaceTower("DartMonkey", 1, 1), urgency=Urgency("urgent", "fix:scan", t0 - 4.0))
    row = p.log[0]
    assert row["rule"] == "urgent" and row["late"] and row["table"] == "reaction:all"
    p.before("hud_field", "card")
    assert clock() - t0 == pytest.approx(INPUT_FLOOR_S, abs=1e-6)
    p.after()
    # a trigger 1 s old: waits the rest of the draw; the rush class picks its table
    t1 = clock()
    p.begin(PlaceTower("DartMonkey", 2, 2), urgency=Urgency("urgent", "react", t1 - 1.0, "Blimp"))
    row = p.log[0]
    assert row["table"] == "reaction:Blimp" and not row["late"]
    p.before("hud_field", "card")
    assert clock() - t1 == pytest.approx(h.reaction_table("Blimp").q[9] - 1.0, abs=1e-6)
    p.after()
    assert h.reaction_table("NoSuchClass").kind == "reaction:all" and p50 > 3.0
    # a decision gap keeps its schedule even when urgent
    t2 = clock()
    p.begin(SendBloons("RedGroup1"), gap_s=0.4, urgency=Urgency("urgent", "kill:kill", t2 - 10.0))
    assert p.log[0]["rule"] == "decision"
    p.before("send_switch")
    assert clock() - t2 == pytest.approx(0.4, abs=1e-6)
    p.after()
    # routine: the pair gap
    p.begin(PlaceTower("DartMonkey", 3, 3), urgency=Urgency("routine", "place"))
    assert p.log[0]["rule"] == "routine" and p.log[0]["kind"] == "pair:SendBloons->PlaceTower"
    # the async executor: a mark reaches the ticket
    b = DryRunBackend()
    ex = AsyncExecutor(b, _Planner(h, [Step("click", (1.0, 1.0), note="x")]), verify=False, start=False)
    a = SendBloons("RedGroup1")
    ex.mark(a, {"urgency": "urgent", "why": "react", "trigger_age_s": 2.0, "rush_class": "BWZ"})
    t = ex.new_ticket(a)
    assert t.urgency.urgent and t.urgency.rush_class == "BWZ" and t.urgency.t_trigger <= ex.clock() - 2.0 + 1e-6
    assert ex.new_ticket(a).urgency is None  # a mark is used once


class _Planner:
    """The smallest planner an executor runs: fixed steps, the tables."""

    def __init__(self, human, steps):
        self.human = human
        self.timing = Timing()
        self.pacer = None
        self._steps = steps

    def plan(self, action, est):
        return list(self._steps)

    def _deselect(self):
        return []


def test_the_blocking_executor_paces_and_logs_every_input():
    clock = VClock()
    b = DryRunBackend()
    b.sleep = clock.sleep
    steps = [Step("click", (1.0, 1.0), note="card"), Step("move", (5.0, 5.0), gap="hud_field"),
             Step("click", (5.0, 5.0), note="field", gap="hover")]
    ex = Executor(b, _Planner(HumanGaps.load(), steps), clock=clock)
    for x in (10.0, 20.0, 30.0):
        assert ex.execute(PlaceTower("DartMonkey", x, 10.0), SimpleNamespace()).ok
    assert len(ex.gaps) == 3
    second = ex.gaps[1]
    assert second[0]["gap"] == "between" and second[0]["kind"] == "placement"
    kinds = [r.get("gap") for r in second[1:]]
    assert kinds == ["first", "hud_field", "hover"]
    hover = next(r for r in second if r.get("gap") == "hover")
    assert hover["planned_s"] == pytest.approx(INPUT_FLOOR_S, abs=1e-4)
    clicks = [r for r in ex.gaps[2] if r.get("gap") == "hud_field"]
    assert clicks and clicks[0]["planned_s"] != ex.gaps[1][2]["planned_s"]  # sampled per placement


def test_the_async_executor_logs_gaps_on_the_ticket():
    h = HumanGaps.load()
    b = DryRunBackend()
    steps = [Step("click", (1.0, 1.0), note="cell", gap="send_switch")]
    ex = AsyncExecutor(b, _Planner(h, steps), verify=False, start=True)
    try:
        ex.observe(SimpleNamespace(seq=1, estimate=SimpleNamespace(), t_capture_start=time.monotonic(),
                                   t_built=time.monotonic()))
        ts = [ex.submit(SendBloons("RedGroup1")) for _ in range(4)]
        for t in ts:
            assert t.wait(5.0)
        assert all(t.ok for t in ts)
        g = ts[2].gaps
        assert g[0]["gap"] == "between" and g[0]["kind"] == "send_repeat"
        first = next(r for r in g if r.get("gap") == "first")
        assert h.table("send_repeat").q[0] - 1e-3 <= first["planned_s"] <= h.table("send_repeat").q[-1] + 1e-3
    finally:
        ex.close()


# ------------------------------------------------------------------------------------------------------------------
# the placement jitter
# ------------------------------------------------------------------------------------------------------------------
def _jp(human=None, **kw) -> MemoryActionPlanner:
    p = MemoryActionPlanner(None, None, (), (), **({} if human is None else {"human": human}), **kw)
    return p


def _box(x0=0.0, y0=0.0, x1=240.0, y1=320.0):
    return lambda x, y: x0 <= x <= x1 and y0 <= y <= y1


def test_two_sessions_place_one_spot_differently():
    a, b = _jp(), _jp()
    act = PlaceTower("DartMonkey", 120.0, 160.0)
    ring = a.place_rings("DartMonkey")[0]
    pa = [a.jitter_point(act, (120.0, 160.0), _box(), ring) for _ in range(5)]
    pb = [b.jitter_point(act, (120.0, 160.0), _box(), ring) for _ in range(5)]
    assert pa != pb
    assert len(set(pa)) == 5 and all(p != (120.0, 160.0) for p in pa)
    rec = a.last_jitter
    assert rec["base"] == [120.0, 160.0] and rec["offset"] and rec["tries"] >= 1 and rec["size"] == "small"


def test_every_jittered_point_keeps_the_footprints_room():
    p = _jp()
    act = PlaceTower("DartMonkey", 2.5, 100.0)
    legal = _box(1.0, 0.0, 240.0, 320.0)  # the base (2.5, 100) keeps 1.5 units to the left edge
    ring = p.place_rings("DartMonkey")[0]
    assert legal(2.5, 100.0) and all(legal(2.5 + rx, 100.0 + ry) for rx, ry in ring)
    pts = [p.jitter_point(act, (2.5, 100.0), legal, ring) for _ in range(800)]
    for x, y in pts:
        assert legal(x, y) and all(legal(x + rx, y + ry) for rx, ry in ring), (x, y)
    assert len(set(pts)) > 400


def test_an_illegal_neighbourhood_falls_back_to_the_asked_point():
    p = _jp()
    act = PlaceTower("DartMonkey", 50.0, 50.0)
    only = lambda x, y: (x, y) == (50.0, 50.0)  # noqa: E731 - legal at the base point only
    assert p.jitter_point(act, (50.0, 50.0), only, []) == (50.0, 50.0)
    assert "unjittered" in p.last_jitter["why"] and p.last_jitter["tries"] == p.place_jitter_tries
    assert p.jitter_point(act, (50.0, 50.0), None, None) == (50.0, 50.0)  # no can_place: as asked
    assert "no can_place" in p.last_jitter["why"]
    off = _jp(place_jitter=False)
    assert off.jitter_point(act, (50.0, 50.0), _box(), []) == (50.0, 50.0)


def test_the_jitter_follows_the_measured_pro_scatter():
    sc = _data()["placement_scatter"]
    p = _jp(human=HumanGaps.load(rng=random.Random(7)))
    act = PlaceTower("DartMonkey", 120.0, 160.0)
    rs = []
    for _ in range(4000):
        x, y = p.jitter_point(act, (120.0, 160.0), _box(), [])
        rs.append(math.hypot(x - 120.0, y - 160.0))
    rs = np.asarray(rs)
    small = sc["small"]
    # a 2D Gaussian of the measured sigma, cut at its radial p95: the cut median is 1.135 sigma (1.177 uncut), the
    # cut p90 1.965 sigma (2.146 uncut)
    assert np.quantile(rs, 0.5) == pytest.approx(1.135 * small["sigma"], rel=0.08)
    assert np.quantile(rs, 0.9) == pytest.approx(1.965 * small["sigma"], rel=0.08)
    assert rs.max() <= small["radial_p95"] + 1e-9
    assert small["radial_p50"] == pytest.approx(1.1774 * small["sigma"], rel=1e-3)


def test_place_point_jitters_after_the_edge_move_and_logs_it():
    p = _jp()
    p._placeable = lambda tower, est: _box(1.0, 0.0, 240.0, 320.0)  # noqa: SLF001 - the importer's can_place
    clock = VClock()
    pacer = _pacer(p.human, clock)
    p.pacer = pacer
    act = PlaceTower("DartMonkey", 1.2, 100.0)  # too close to the edge: moved inward first, then jittered
    x, y = p.place_point(act, SimpleNamespace())
    assert (x, y) != (1.2, 100.0)
    rec = p.last_jitter
    assert rec["base"][0] > 1.2 and rec["point"] == [round(x, 3), round(y, 3)]
    assert any("place_jitter" in r for r in pacer.log)
