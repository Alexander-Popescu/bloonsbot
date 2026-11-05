"""e10_match15_ceramic r29 t41226-t42012 (LOSS r30, $25k unspent): 1xZOMGSpaced1 $9,000 robust and affordable was
declined 45 decisions / 786 ticks with "a kill think in flight"; kill@40377 ran 11.9 s, late 642 ticks, "[yielded for
scan]". [kill.resend] the finished robust verdict goes out with a think in flight; [kill.late_cancel] a think late by
more than one kill period is cancelled and relaunched."""

from __future__ import annotations

from types import SimpleNamespace

from bloonsim.decision import econ
from bloonsim.decision.player import SearchPlayer
from bloonsim.decision.thinks import ticket

POS = (("Apprentice", "2-3"), 73)


def _zomg() -> SimpleNamespace:
    return SimpleNamespace(key="1xZOMGSpaced1|human|boost:exit", cost=9000.0, eco=-400.0,
                           composition=(("ZOMGSpaced1", 1),), boost_index=lambda: None)


class _Stub:
    _kill_resend = SearchPlayer._kill_resend
    _start_kill = SearchPlayer._start_kill
    _kill_effective = SearchPlayer._kill_effective
    _moab_sent = SearchPlayer._moab_sent
    _spent_since = SearchPlayer._spent_since
    _kill_late_cancel = SearchPlayer._kill_late_cancel

    def __init__(self) -> None:
        self.behaviour = {"kill.resend": True, "kill.late_cancel": True, "kill.effective_cost": False}
        self._pending = []
        self._spend_log = []
        self._kill = None
        self._kill_sig = "sig"
        self._kill_busy = True  # kill@40377 in flight
        plan = _zomg()
        best = SimpleNamespace(plan=plan, cost=plan.cost, robust=True, verdict="kill")
        self._kill_last = SimpleNamespace(tick=41110, kill=True, best=best, funding={"avail_now": 14118.0})
        self._kill_last_pos = POS
        self._counter = None
        self._kill_pending = None
        self._need = None
        self._danger_until = -1
        self.orders: list[str] = []
        self.spend_stats: dict = {}
        self.kill_gate_stats = {"sent": 0}
        self.scfg = SimpleNamespace(kill_pending_reserve=False)
        self._deferred = True
        self._think_pending: dict = {}
        self.cancelled: list = []
        self._next_kill = 0

    def _responding(self, tick: int) -> bool:  # noqa: ARG002
        return False

    def _unheld_event(self, obs):  # noqa: ANN001, ARG002
        return None

    def _kill_pos(self, obs):  # noqa: ANN001
        return obs.pos

    def _gd_(self) -> None:
        return None

    def _kill_unaffordable(self, obs, res) -> str:  # noqa: ANN001, ARG002
        return ""

    def _order_from_plan(self, plan, tick, **kw):  # noqa: ANN001, ARG002
        return SimpleNamespace(label=plan.key, issued=0)

    def _kill_period_s(self) -> float:
        return 2.0

    def _dt(self) -> float:
        return 1.0 / 60.0

    def _cancel_thinks(self, kinds: set) -> None:
        self.cancelled.append(set(kinds))
        self._think_pending = {q: e for q, e in self._think_pending.items() if e[0].kind not in kinds}


def _obs(tick: int, cash: float, pos: tuple = POS) -> SimpleNamespace:
    return SimpleNamespace(tick=tick, round=29, player=0, opponent=SimpleNamespace(lives=73),
                           me=SimpleNamespace(cash=cash), pos=pos)


def test_robust_affordable_verdict_goes_out_with_a_think_in_flight(monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setattr(econ, "rem_payouts", lambda gd, rnd, r: 3.0)
    p = _Stub()
    assert p._kill_resend(_obs(41226, 13398.0)) is True
    assert p._kill is not None and p._kill.label == "1xZOMGSpaced1|human|boost:exit"
    assert any("kill.resend: 1xZOMGSpaced1|human|boost:exit $9000 (robust at t41110" in x for x in p.orders)
    assert p.orders[-1] == "t41226 r29 kill 1xZOMGSpaced1|human|boost:exit $9000"
    p._kill = None  # dropped (the re-check): the same verdict is not re-sent every decision
    assert p._kill_resend(_obs(41240, 13398.0)) is False


def test_resend_waits_for_a_changed_position_or_short_cash(monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setattr(econ, "rem_payouts", lambda gd, rnd, r: 3.0)
    p = _Stub()
    assert p._kill_resend(_obs(41226, 8000.0)) is False  # our cash does not pay it
    assert p._kill_resend(_obs(41226, 13398.0, (("Apprentice", "2-4"), 73))) is False  # his board changed
    p._kill_busy = False  # no think in flight: the normal verdict path
    assert p._kill_resend(_obs(41226, 13398.0)) is False
    assert p._kill is None


def test_kill_think_late_by_more_than_a_period_is_cancelled() -> None:
    p = _Stub()
    tk = ticket("kill", 40377, 40397)
    p._think_pending = {tk.query_id: (tk, None, None)}
    assert p._kill_late_cancel(_obs(40397 + 120, 9000.0)) is False  # late 120 ticks = the period: waited on
    assert p._kill_late_cancel(_obs(40397 + 642, 9000.0)) is True
    assert p.cancelled == [{"kill"}] and p._kill_busy is False and p._next_kill == 41039
    assert p.kill_gate_stats["late_cancelled"] == 1
    assert p.orders[-1] == ("t41039 r29 kill.late_cancel: kill@40377 cancelled, late 642 ticks > the kill period "
                            "120: relaunched on the current position")
