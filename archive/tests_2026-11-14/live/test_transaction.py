"""W8: the transactional enactor (``bloonsim.live.transaction``; SPEC §2.6): ordering, deadlines, cancel, no
supersede, no re-issue, ``gap_s`` on every submit, the verify predicates on synthetic Observations; the executor's
never-supersede / never-stale rule for decision-paced orders and the removed 3 s slip rule; the new budget windows."""

from __future__ import annotations

from types import SimpleNamespace as NS

from bloonsim.live.enact import ActionResult, Ticket
from bloonsim.live.transaction import (Runner, Step, Transaction, VirtualEnactor, transaction_of, verify_kind,
                                       verify_predicate)
from bloonsim.match.actions import ActivatePower, PlaceTower, SendBloons, SetTargeting, UpgradeTower


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


class Recorder:
    """An enactor that records every submit (with its ``gap_s``) and finishes tickets only when told."""

    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.submitted: list[tuple[Ticket, float | None]] = []
        self._done: list[ActionResult] = []

    def submit(self, action, *, tick, obs=None, decision=0, early=False, gap_s=None):
        t = Ticket(id=len(self.submitted) + 1, action=action, tick=int(tick), t_submit=self.clock(),
                   decision=int(decision), early=bool(early))
        self.submitted.append((t, gap_s))
        return t

    def finish(self, i: int, status: str = "ok", reason: str = "") -> None:
        t = self.submitted[i][0]
        self._done.append(ActionResult(ticket=t, action=t.action, status=status, reason=reason, t_submit=t.t_submit,
                                       t_input=self.clock(), t_effect=self.clock() if status == "ok" else None))

    def poll(self):
        out, self._done = self._done, []
        return out


def obs(tick: int = 0, towers=(), sends=(), powers=(), cash: float = 0.0):
    return NS(tick=tick, my_board=NS(towers=tuple(towers)), opponent_board=NS(incoming_sends=tuple(sends)),
              me=NS(powers=tuple(powers), cash=cash))


def tv(tid, typ="DartMonkey", x=10.0, y=10.0, p1=0, p2=0, targeting="First", ready=()):
    return NS(id=tid, type_name=typ, x=x, y=y, p1=p1, p2=p2, kind="tower", targeting=targeting, ability_ready=ready)


def tx_of(actions, tick=100, seq=1):
    return transaction_of(actions, tick, seq)


# ------------------------------------------------------------------------------------------------------------------
def test_steps_go_in_order_with_gap_s_on_every_submit():
    c = Clock()
    e = Recorder(c)
    r = Runner(e, c, window=1)
    acts = [PlaceTower("DartMonkey", 10.0, 10.0), UpgradeTower(5, 0), SendBloons("RedGroup1")]
    tx = tx_of(acts)
    assert [s.verify for s in tx.steps] == ["tower_placed", "tier", "send_queued"]
    assert all(s.offset_ticks <= s.deadline_ticks for s in tx.steps)
    r.start(tx, obs(100))
    assert len(e.submitted) == 1  # window 1: the next waits for the first to be final
    for i in range(3):
        c.t = 100.0  # every offset reached
        e.finish(i)
        r.on_frame(obs(101 + i))
    assert [type(t.action).__name__ for t, _g in e.submitted] == ["PlaceTower", "UpgradeTower", "SendBloons"]
    assert all(g is not None for _t, g in e.submitted)  # decision-paced: never superseded by the executor
    assert r.active() is None and not r.busy()
    assert [x.status for x in r.history()[tx.id]] == ["ok", "ok", "ok"]


def test_a_failed_step_is_never_reissued_and_cancels_the_dependent_rest():
    c = Clock()
    e = Recorder(c)
    r = Runner(e, c, window=1)
    tx = tx_of([PlaceTower("DartMonkey", 10.0, 10.0), UpgradeTower(5, 0)])
    r.start(tx, obs(100))
    e.finish(0, "failed", "verify failed")
    out = r.on_frame(obs(101))
    for k in range(5):
        c.t += 1.0
        out += r.on_frame(obs(102 + k))
    assert len(e.submitted) == 1  # no re-issue, the upgrade never went out
    assert [(x.index, x.status) for x in out] == [(0, "failed"), (1, "cancelled")]
    assert any("tx: cancel" in n and "failed" in n for n in r.notes)


def test_a_failed_send_does_not_stop_the_other_sends():
    c = Clock()
    e = Recorder(c)
    r = Runner(e, c, window=1)
    tx = tx_of([SendBloons("RedGroup1")] * 3)
    r.start(tx, obs(100))
    e.finish(0, "refused", "send panel")
    c.t = 10.0
    r.on_frame(obs(101))
    e.finish(1)
    r.on_frame(obs(102))
    e.finish(2)
    r.on_frame(obs(103))
    assert [x.status for x in r.history()[tx.id]] == ["failed", "ok", "ok"]


def test_cancel_leaves_the_step_in_flight_and_stops_the_rest():
    c = Clock()
    e = Recorder(c)
    r = Runner(e, c, window=1)
    tx = tx_of([SendBloons("RedGroup1"), SendBloons("RedGroup1"), SendBloons("RedGroup1")])
    r.start(tx, obs(100))
    assert r.cancel(tx.id, "p1_flip") is True
    assert r.cancel(tx.id, "again") is False
    c.t = 10.0
    e.finish(0)
    out = r.on_frame(obs(101)) + r.poll()
    assert len(e.submitted) == 1
    st = {x.index: x.status for x in r.history()[tx.id]}
    assert st == {0: "ok", 1: "cancelled", 2: "cancelled"}
    assert "tx: cancel t100d1 p1_flip" in r.notes
    assert not r.busy() and out


def test_deadline_miss_fails_the_step():
    c = Clock()
    e = Recorder(c)
    r = Runner(e, c, window=1)
    tx = tx_of([PlaceTower("DartMonkey", 10.0, 10.0)])
    r.start(tx, obs(100))
    out = r.on_frame(obs(100 + tx.steps[0].deadline_ticks + 1))
    assert [(x.status, x.reason.startswith("deadline")) for x in out] == [("failed", True)]
    e.finish(0)  # the enactor's late result changes nothing
    assert r.on_frame(obs(2000)) == []


def test_a_new_transaction_never_supersedes_the_running_one():
    c = Clock()
    e = Recorder(c)
    r = Runner(e, c, window=2)
    t1 = tx_of([SendBloons("RedGroup1"), SendBloons("BlueGroup1")], seq=1)
    t2 = tx_of([SendBloons("GreenGroup1")], seq=2)
    r.start(t1, obs(100))
    c.t = 10.0
    r.on_frame(obs(101))
    r.start(t2, obs(102))
    assert r.active().id == t1.id
    assert [t.action.bloonset for t, _g in e.submitted] == ["RedGroup1", "BlueGroup1"]
    e.finish(0)
    e.finish(1)
    r.on_frame(obs(103))
    r.on_frame(obs(104))
    assert [t.action.bloonset for t, _g in e.submitted] == ["RedGroup1", "BlueGroup1", "GreenGroup1"]
    assert all(x.status == "ok" for x in r.history()[t1.id])


def test_feed_verification_finishes_a_step_before_the_enactor_result():
    c = Clock()
    e = Recorder(c)
    r = Runner(e, c, window=1)
    tx = tx_of([PlaceTower("DartMonkey", 10.0, 10.0)])
    r.start(tx, obs(100))
    out = r.on_frame(obs(101, towers=[tv(1, x=10.5, y=10.0)]))
    assert [(x.status, x.via, x.sent) for x in out] == [("ok", "feed", True)]
    # [send-verify] a send is verified only by the enactor's anchored wave check (a rise of the set's count on his
    # queue may be an earlier send's wave); a send the enactor did not verify did not go out: reported not run
    unsent: list = []
    r2 = Runner(e, c, window=1, on_unsent=lambda t, why: unsent.append(t.id))
    tx2 = tx_of([SendBloons("RedGroup1")], seq=2)
    r2.start(tx2, obs(100))
    sv = NS(bloonset="RedGroup1", camo=False, regrow=False, queued_tick=101)
    assert r2.on_frame(obs(101, sends=(sv,))) == []
    e.finish(len(e.submitted) - 1, "failed", "verify failed: send_queued RedGroup1 (not sent: send queue full)")
    out = r2.on_frame(obs(102, sends=(sv,)))
    assert [(x.status, x.sent) for x in out] == [("failed", False)] and unsent == [tx2.id]


def test_predicates_on_synthetic_observations():
    place = Step(PlaceTower("DartMonkey", 10.0, 10.0), 0, 60, "tower_placed")
    assert verify_predicate(place, obs(), obs(towers=[tv(1, x=11.5, y=9.0)]))
    assert not verify_predicate(place, obs(), obs(towers=[tv(1, x=20.0, y=10.0)]))
    assert not verify_predicate(place, obs(towers=[tv(1)]), obs(towers=[tv(1)]))  # not new
    up = Step(UpgradeTower(1, 1), 0, 60, "tier")
    assert verify_predicate(up, obs(towers=[tv(1, p2=1)]), obs(towers=[tv(1, p2=2)]))
    assert not verify_predicate(up, obs(towers=[tv(1, p2=1)]), obs(towers=[tv(1, p1=1, p2=1)]))
    tgt = Step(SetTargeting(1, "Strong"), 0, 60, "targeting")
    assert verify_predicate(tgt, obs(), obs(towers=[tv(1, targeting="Strong")]))
    pw = Step(ActivatePower("TowerPower_Boost"), 0, 60, "power_used")
    p0, p1 = NS(power="TowerPower_Boost", uses_left=2, ready_in=0.0), NS(power="TowerPower_Boost", uses_left=1,
                                                                        ready_in=30.0)
    assert verify_predicate(pw, obs(powers=[p0]), obs(powers=[p1]))
    assert verify_kind(SendBloons("RedGroup1")) == "send_queued"


def test_burst_of_ten_sends_on_the_virtual_enactor_within_2_5_s():
    c = Clock()
    e = VirtualEnactor(c, input_s=0.05, work_s=0.1)
    r = Runner(e, c)
    tx = tx_of([SendBloons("PinkGroup1")] * 10)
    r.start(tx, None)
    while r.busy() and c.t < 30.0:
        e.advance(c.t)
        r.on_frame(None)
        c.t += 1.0 / 60.0
    res = r.history()[tx.id]
    assert [x.status for x in res] == ["ok"] * 10
    assert max(x.t_effect for x in res) - min(x.t_submit for x in res) <= 2.5
    assert all(g is not None for g in e.gaps)


def test_transaction_ids_and_the_cancel_rule():
    tx = tx_of([SendBloons("RedGroup1")], tick=900, seq=7)
    assert isinstance(tx, Transaction) and tx.id == "t900d7" and tx.cancel_on == ("p1_flip", "p3_flip")


# ------------------------------------------------------------------------------------------------------------------
# the executor side: decision-paced orders, the slip rule, the budget windows
# ------------------------------------------------------------------------------------------------------------------
def test_the_3s_slip_rule_is_removed_by_default():
    import math

    from bloonsim.live.actuate import KillBurstGuard

    assert math.isinf(KillBurstGuard().slip_s)
    assert KillBurstGuard(slip_s=3.0).slip_s == 3.0  # the old rule stays reachable explicitly


def test_budget_windows_for_the_root_and_the_transactions():
    from bloonsim.live.budgets import load_budgets

    b = load_budgets()
    assert "loop_act" not in b.ids
    assert (b.get("root_wall").metric, b.get("root_wall").max) == ("think_ms", 1500.0)
    assert (b.get("tx_submit_to_input").rows, b.get("tx_submit_to_input").max) == ("actuation", 1000.0)
    assert (b.get("tx_burst_10").rows, b.get("tx_burst_10").max) == ("bursts:10", 2500.0)
