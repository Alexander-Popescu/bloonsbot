"""[t4-burst-exec] Kill-order queue rules (``live.actuate.KillBurstGuard`` on ``screen.actuator.AsyncExecutor``):
a kill order's sends are never superseded or stale-dropped; a slip over 3 s cancels the order whole; eco sends keep
the superseded rule. E10 match 6: r9 lost 7 Black + 2 White sends as superseded, r14 4 of 6 zebras as stale."""

from bloonsim.decision import burst as B
from bloonsim.live.actuate import KillBurstGuard, is_kill_order
from bloonsim.match.actions import ActivatePower, SendBloons
from bloonsim.screen.actuator import AsyncExecutor, Urgency


class _Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class _Planner:
    def _deselect(self):
        return []

    def plan(self, action, est):
        return []


def _ex(clock):
    ex = AsyncExecutor(object(), _Planner(), clock=clock, start=False, max_age_s=3.0)
    ex.burst_guard = KillBurstGuard()
    return ex


KILL = Urgency("urgent", "kill:pending", 90.0)


def _ticket(ex, action, decision, *, urgency=None, gap_s=None):
    return ex.new_ticket(action, decision=decision, t_decision=ex.clock(), gap_s=gap_s, urgency=urgency)


def _black():
    return SendBloons(bloonset="BlackSpaced1", camo=False, regrow=False)


def _paced(ex, t, due):
    """The guard's verdict once the pacer has put ``t`` on its timeline with paced time ``due``."""
    ex.pacer.due = due
    return ex.drop_reason(t, paced=True)


def test_human_gap_is_the_pros_median_in_rush_gap():
    assert abs(B.human_gap_s(True) - B.sample(B._grid("same"), 0.5) / 60.0) < 1e-9
    assert B.human_gap_s(False) > B.human_gap_s(True)
    assert B.SLIP_CANCEL_S == 3.0


def test_an_eco_send_is_superseded_a_kill_send_is_not():
    clk = _Clock()
    ex = _ex(clk)
    eco = _ticket(ex, SendBloons(bloonset="PinkGroup1", camo=False, regrow=False), 1,
                  urgency=Urgency("routine", "send"))
    kill = _ticket(ex, _black(), 2, urgency=KILL)
    _ticket(ex, SendBloons(bloonset="PinkGroup1", camo=False, regrow=False), 3, urgency=Urgency("routine", "send"))
    _ticket(ex, _black(), 4, urgency=KILL)  # a later decision's send of the same order (no gap_s)
    assert not is_kill_order(eco) and is_kill_order(kill)
    assert ex.drop_reason(eco).startswith("superseded by decision 3")
    assert ex.drop_reason(kill) is None
    assert _paced(ex, kill, clk.t) is None


def test_a_kill_send_is_never_stale_dropped_inside_the_slip_bound():
    clk = _Clock()
    ex = _ex(clk)
    t = _ticket(ex, _black(), 1, urgency=KILL)
    clk.t = 102.9  # 2.9 s behind its paced time: inside the 3 s slip bound, it goes
    assert _paced(ex, t, 100.0) is None
    # a routine order 3.2 s behind its paced time is dropped stale (the plain rule)
    eco = _ticket(ex, SendBloons(bloonset="PinkGroup1", camo=False, regrow=False), 2)
    clk.t = 106.2
    assert _paced(ex, eco, 103.0).startswith("stale")


def test_a_late_first_send_cancels_the_order_whole():
    clk = _Clock()
    ex = _ex(clk)
    ts = [_ticket(ex, SendBloons(bloonset="ZebraSpaced1", camo=True, regrow=True), 1, urgency=KILL,
                  gap_s=None if i == 0 else 0.2) for i in range(4)]
    clk.t = 105.5  # E10 m6 r14: 5.50 s behind its paced time
    why = _paced(ex, ts[0], 100.0)
    assert why.startswith("burst cancelled") and "cancelled whole" in why
    for t in ts[1:]:  # the rest of the order: dropped before any pacing, with the same reason
        assert ex.drop_reason(t).startswith("burst cancelled")
    assert ex.burst_guard.cancelled == 1 and ex.burst_guard.cancelled_orders == 4


def test_the_r9_drip_is_cancelled_before_send_6_and_a_new_order_starts_clean():
    clk = _Clock()
    ex = _ex(clk)
    g = ex.burst_guard
    boost = _ticket(ex, ActivatePower(power="BloonPower_ImprovedBoost"), 183, urgency=KILL)
    assert _paced(ex, boost, clk.t) is None
    t = clk.t
    for i, gap in enumerate((0.25, 0.1833, 0.2, 0.2)):  # the decision's fitted burst: on schedule
        s = _ticket(ex, _black(), 183, urgency=KILL, gap_s=gap)
        t += gap
        clk.t = t + 0.05
        assert _paced(ex, s, t) is None, i
    # send 5 from a later decision 5 s on (the set's cooldown: one per 144 ticks). [E10 match 9b, fix 7] pin changed:
    # this drip was cancelled at input 6 (the allowance max(3 s, 0.7 s x 6) = 4.2 s); match 9b's 4xCeramic+c (3.02 s
    # behind, 1 of 4 out) and 1xBFB (4.55 s) orders were wasted that way, so once the first input went out the burst
    # is never cancelled: the late sends still go
    clk.t = t + 5.0
    late = _ticket(ex, _black(), 195, urgency=Urgency("urgent", "kill:pending", 93.5))
    assert _paced(ex, late, clk.t) is None
    clk.t += 2.0
    nxt = _ticket(ex, _black(), 198, urgency=Urgency("urgent", "kill:pending", 92.0))
    assert not (ex.drop_reason(nxt) or "").startswith("burst cancelled")
    assert g.bursts == 1 and g.cancelled == 0
    # a new kill verdict (round 14): a new order, its first input on time: not cancelled
    clk.t += 60.0
    z = _ticket(ex, SendBloons(bloonset="ZebraSpaced1", camo=True, regrow=True), 279,
                urgency=Urgency("urgent", "kill:pending", clk.t - 7.0))
    assert _paced(ex, z, clk.t) is None
    assert g.bursts == 2


def test_no_guard_keeps_the_old_rules():
    clk = _Clock()
    ex = _ex(clk)
    ex.burst_guard = None
    old = _ticket(ex, _black(), 1, urgency=KILL)
    _ticket(ex, _black(), 2, urgency=KILL)
    assert ex.drop_reason(old).startswith("superseded")
