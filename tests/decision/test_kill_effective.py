"""e10_match14_ceramic r20-r22 (LOSS r25): four BFB kill orders $2,500 each, 67 s apart, 0 lives, our income
542 -> 445 -> 372 -> 287 -> 150. [kill.effective_cost] the order line prices the income loss over the remaining
rounds; [kill.moab_retry_rounds] a second MOAB-class order after one held with 0 lives is declined (kill.gate)."""

from __future__ import annotations

from types import SimpleNamespace

from bloonsim.decision import econ
from bloonsim.decision.player import SearchPlayer


def _plan(key: str = "1xBFBGroup1|human", cost: float = 2500.0, eco: float = -100.0) -> SimpleNamespace:
    comp = (("BFBGroup1", 1),) if "BFB" in key else (("ZebraSpaced1", 6),)
    return SimpleNamespace(key=key, cost=cost, eco=eco, composition=comp, boost_index=lambda: None)


class _Stub:
    _start_kill = SearchPlayer._start_kill
    _kill_effective = SearchPlayer._kill_effective
    _moab_sent = SearchPlayer._moab_sent
    _spent_since = SearchPlayer._spent_since

    def __init__(self, gate: bool = False) -> None:
        self.behaviour = {"kill.effective_cost": True, "kill.effective_gate": gate, "kill.moab_retry_rounds": 2,
                          "econ.rem_from_curve": False}
        self._pending = []
        self._spend_log = []
        self._kill = None
        self._kill_sig = "sig"
        self.orders: list[str] = []
        self.spend_stats: dict = {}
        self.kill_gate_stats = {"sent": 0}
        self.scfg = SimpleNamespace(kill_pending_reserve=False)

    def _gd_(self) -> None:
        return None

    def _kill_unaffordable(self, obs, res) -> str:  # noqa: ANN001, ARG002
        return ""

    def _order_from_plan(self, plan, tick, **kw):  # noqa: ANN001, ARG002
        return SimpleNamespace(label=plan.key)


def _res(tick: int, plan: SimpleNamespace) -> SimpleNamespace:
    return SimpleNamespace(tick=tick, best=SimpleNamespace(plan=plan, cost=plan.cost),
                           funding={"avail_now": 9000.0})


def _obs(tick: int, rnd: int, lives: int, cash: float = 9000.0) -> SimpleNamespace:
    return SimpleNamespace(tick=tick, round=rnd, player=0, opponent=SimpleNamespace(lives=lives),
                           me=SimpleNamespace(cash=cash))


def test_send_penalty_prices_the_remaining_payouts() -> None:
    loss, r_rem, pen = econ.send_penalty(-100.0, 20, {"econ.rem_from_curve": False}, payouts=7.0)
    assert (loss, r_rem, pen) == (100.0, 3, 700.0)
    assert econ.send_penalty(40.0, 20, payouts=7.0)[2] == 0.0  # an eco send raises income: no penalty
    assert econ.moab_class((("BFBGroup1", 1),)) and not econ.moab_class((("ZebraSpaced1", 6),))


def test_bfb_r20_order_line_shows_the_effective_cost(monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setattr(econ, "rem_payouts", lambda gd, rnd, r: 7.0)
    p = _Stub()
    p._start_kill(_obs(24000, 20, 50), _res(23990, _plan()))
    assert p._kill is not None
    assert p.orders[-1] == "t24000 r20 kill 1xBFBGroup1|human $2500 + eco -100/payout x 3 rounds = $3200 effective"


def test_effective_gate_declines_over_free_cash(monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setattr(econ, "rem_payouts", lambda gd, rnd, r: 7.0)
    p = _Stub(gate=True)
    res = _res(23990, _plan())
    res.funding["avail_now"] = 3000.0
    p._start_kill(_obs(24000, 20, 50), res)
    assert p._kill is None
    assert "kill.gate: declined 1xBFBGroup1|human $2500" in p.orders[-1]
    assert "effective cost $3200 over free cash $3000" in p.orders[-1]


def test_second_bfb_after_a_zero_lives_hold_is_gated(monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setattr(econ, "rem_payouts", lambda gd, rnd, r: 7.0)
    p = _Stub()
    p._start_kill(_obs(24000, 20, 50), _res(23990, _plan()))
    p._kill = None  # the first order issued and ended
    p._start_kill(_obs(28020, 21, 50), _res(28010, _plan()))  # 67 s later, his lives unchanged
    assert p._kill is None
    assert p.orders[-1].startswith("t28020 r21 kill.gate: declined 1xBFBGroup1|human $2500")
    assert "took 0 lives (his 50); no re-send within 2 rounds" in p.orders[-1]
    # a non-MOAB kill still goes; a BFB after the first one took lives goes; past the window it goes
    p._start_kill(_obs(28030, 21, 50), _res(28025, _plan("6xZebraSpaced1|human", 900.0, 0.0)))
    assert p._kill is not None
    p._kill = None
    p._start_kill(_obs(28040, 21, 40), _res(28035, _plan()))
    assert p._kill is not None
    q = _Stub()
    q._start_kill(_obs(24000, 20, 50), _res(23990, _plan()))
    q._kill = None
    q._start_kill(_obs(40000, 23, 50), _res(39990, _plan()))
    assert q._kill is not None
