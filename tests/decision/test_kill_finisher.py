"""e10_match12 kill fixes (fast, no forks).

1. [kill.finisher] his 3 lives t16789-t20878 r15-r18: robust affordable kills ($648 4xLeadSpaced1+r at cash $850 at
   t16789, the kill scan's row) were held by the counter-rush race ("unresolved: survive check incomplete (16 of 17
   plans unjudged)") at 25+ decisions; the match ended at r19 by an eco leak. A kill whose RBE >= his lives that our
   free cash pays goes out regardless of the counter-rush / response state. [kill.gate] the decline is logged.
2. [kill.observed_profile cash] a reaction set whose fork purchases exceed his unspent cash + his payouts inside the
   rush (+ his sells) is dropped from the robust requirement even before min_windows.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from bloonsim.decision import killfinder
from bloonsim.decision.killfinder import KillFinder, recheck_order
from bloonsim.decision.player import SearchPlayer


# ---------------------------------------------------------------------------------------------------- 1. finisher
class _Plan:
    def __init__(self, key: str, cost: float, rbe: int) -> None:
        self.key, self.cost, self.rbe = key, cost, rbe

    def boost_index(self) -> None:
        return None


def _verdict(key: str, cost: float, rbe: int, taken: int, robust: bool = True) -> SimpleNamespace:
    return SimpleNamespace(plan=_Plan(key, cost, rbe), verdict="kill", robust=robust, lives_taken=taken, cost=cost)


def _m12_t16789() -> tuple[SimpleNamespace, SimpleNamespace]:
    """The m12 t16789 decision as its kill scan row logged it: his 3 lives, our free cash $850.3, the kill think
    at t16667 'lethal 4xLeadSpaced1+r|human $648' (verdict kill, 3/3); a dearer robust kill beside it."""
    best = _verdict("4xLeadSpaced1+r|human", 648.0, 92, 3)
    res = SimpleNamespace(tick=16667, kill=True, verdict="kill", best=best, lives=3,
                          evaluated=[_verdict("6xZebraSpaced1+8xLeadSpaced1|human", 1470.0, 400, 3), best,
                                     _verdict("1xLeadSpaced1+r+6xWhiteSpaced1+r|human", 600.0, 70, 3, robust=False)])
    obs = SimpleNamespace(tick=16789, round=15, player=0, opponent=SimpleNamespace(lives=3),
                          me=SimpleNamespace(cash=850.3))
    return res, obs


class _Stub:
    """The kill-rung state of the m12 decision: a counter-rush pending on the rush event t16585, the reaction
    policy responding, a danger pause."""

    _finisher = SearchPlayer._finisher
    _finish_now = SearchPlayer._finish_now
    _hold_kill = SearchPlayer._hold_kill
    _counter_step = SearchPlayer._counter_step
    _kill_gate_note = SearchPlayer._kill_gate_note

    def __init__(self, finisher: bool = True) -> None:
        self.behaviour = {"kill.finisher": finisher, "kill.gate": True}
        self._pending = []
        self._kill = None
        self._kill_last = None
        self._kill_pending = None
        self._kill_busy = False
        self._need = None
        self._danger_until = 10 ** 9
        self._field_verdict = (16585, False, 16740, 0)
        self.orders: list[str] = []
        self.spend_stats: dict = {}
        self.kill_gate_stats = {"sent": 0}
        self.scfg = SimpleNamespace(counter_rush_wait_s=3.0)
        self._counter = None
        self.made = []

    def _responding(self, now: int) -> bool:  # noqa: ARG002
        return True

    def _dt(self) -> float:
        return 1 / 60

    def _record_of(self, event) -> None:  # noqa: ANN001, ARG002
        return None

    def _order_from_plan(self, plan, tick, *, gate=None, obs=None, **kw):  # noqa: ANN001, ARG002
        self.made.append((plan.key, tick, gate.verdict if gate is not None else None))
        return SimpleNamespace(label=plan.key, plan=plan)


def test_m12_t16789_finisher_sent_through_the_counter_rush_wait() -> None:
    res, obs = _m12_t16789()
    p = _Stub()
    p._hold_kill(obs, res, SimpleNamespace(tick=16585, first_tick=16379))
    assert p.made == [("4xLeadSpaced1+r|human", 16789, "finisher")]  # the cheapest robust one, not the fragile $600
    assert p._counter is None and p._kill is not None
    assert any("kill.finisher: his 3 lives <= RBE 92" in o for o in p.orders)


def test_planted_one_red_group_at_his_3_lives_with_responding_set() -> None:
    red = _verdict("1xRedGroup1", 25.0, 10, 3)  # cash for one Red group, nothing else
    res = SimpleNamespace(tick=100, kill=True, verdict="kill", best=red, lives=3, evaluated=[red])
    obs = SimpleNamespace(tick=120, round=15, player=0, opponent=SimpleNamespace(lives=3), me=SimpleNamespace(cash=30.0))
    p = _Stub()
    assert p._responding(120) and p._danger_until >= 120
    p._counter = {"res": res, "event": SimpleNamespace(tick=90, first_tick=80), "expires": 10 ** 9, "verified": False,
                  "race_logged": "unresolved"}
    p._counter_step(obs)
    assert p.made == [("1xRedGroup1", 120, "finisher")]
    assert p._counter is None


def test_finisher_needs_his_lives_within_the_rbe_and_the_cash() -> None:
    res, obs = _m12_t16789()
    p = _Stub()
    obs.opponent.lives = 120  # not a finishing position: the counter-rush wait stands
    assert p._finisher(obs, res) is None
    obs.opponent.lives = 3
    obs.me.cash = 500.0  # nothing robust affordable
    assert p._finisher(obs, res) is None
    assert _Stub(finisher=False)._finisher(_m12_t16789()[1], _m12_t16789()[0]) is None


def test_kill_gate_line_names_the_counter_rush_holder() -> None:
    res, obs = _m12_t16789()
    p = _Stub(finisher=False)
    p._kill_last = res
    p._counter = {"res": res, "event": SimpleNamespace(tick=16585), "expires": 16969, "verified": False,
                  "race_logged": "unresolved"}
    p._kill_gate_note(obs)
    line = [o for o in p.orders if "kill.gate:" in o]
    assert line and "declined 4xLeadSpaced1+r|human $648" in line[0]
    assert "counter-rush wait for a survive verdict on the rush event t16585 (race unresolved)" in line[0]
    assert p.spend_stats["kill.gate"] == 1


# ----------------------------------------------------------------------------------------- 2. affordability seed
class _FakeKF(KillFinder):
    """The real robust_sets / unaffordable; ``run``: the income set holds by buying $600 of upgrades, the frozen
    fork and every other set kill. His board: income $100 per payout (6 s timer), fork bound cash $1,000."""

    def __init__(self, state, side, gd, **kw):  # noqa: ANN001, ARG002
        self.reactions = tuple(kw.get("reactions", ()))
        self.robust_mode = kw.get("robust_mode", "single")
        self.places = True
        self.defender_forks = 0
        self.pro_responses = {}
        self.side = side
        self.tick0 = 10000
        self.gd = SimpleNamespace(rules=SimpleNamespace(give_cash_timer=6.0))
        self._ms = SimpleNamespace(players=[None, SimpleNamespace(cash=1000.0, income=100.0, income_timer=6.0)])
        self.set_profile(kw.get("observed_profile"))

    def horizon_end(self, plan) -> int:  # noqa: ANN001, ARG002
        return self.tick0 + 600  # a 10 s rush: about one payout

    def run(self, plan, rs, leak_hint=None):  # noqa: ANN001, ARG002
        held = "income" in rs
        return SimpleNamespace(verdict="held" if held else "kill", lives_taken=0 if held else 120, lives_before=120,
                               leak_tick=10300, spent=600.0 if held else 0.0, sold=0.0)

    def close(self) -> None:
        pass


def _recheck(monkeypatch: pytest.MonkeyPatch, cash: float | None) -> tuple[bool, str, int, int]:
    monkeypatch.setattr(killfinder, "KillFinder", _FakeKF)
    prof = {"windows": 0, "min_windows": 2, "shown": []}  # before min_windows: the prior sets
    if cash is not None:
        prof["cash"] = cash
    st = SimpleNamespace(players=[SimpleNamespace(cash=5000.0), SimpleNamespace(cash=1000.0)])
    return recheck_order(st, 1, None, [("ZebraSpaced1", False, False)] * 3, [0, 12, 24], None, 10000,
                         reactions=("tower_boost", "sell_buy", "income"), robust_mode="single", observed_profile=prof)


def test_income_set_he_cannot_afford_is_dropped_robust(monkeypatch: pytest.MonkeyPatch) -> None:
    ok, why, taken, lives = _recheck(monkeypatch, 300.0)  # $300 + 1-2 payouts x $100 < $600
    assert ok and taken == 120
    assert "dropped as unaffordable" in why and "his cash $300" in why and "killfinder defender cash $1000" in why


@pytest.mark.needs_game_data
def test_real_fork_income_set_beyond_his_cash_is_dropped(gd) -> None:  # noqa: ANN001
    """The real forks (test_robust's planted lone BFB): the income set holds by placing a Super Monkey ($4,200 of
    purchases in the fork, read by KillFinder._defender_spend). Seeded with his cash $0 the set is still his: the
    BFB's ~86 s horizon brings ~14 payouts x $600 > $4,200 -> kept, the kill stays fragile (the rule never drops an
    answer his income pays for)."""
    from bloonsim.decision.killfinder import KillBudget, KillFinder, find_kill
    from tests.decision import test_robust as tr

    seen = []
    orig = KillFinder.run

    def run(self, plan, reactions=(), **kw):  # noqa: ANN001, ANN003
        f = orig(self, plan, reactions, **kw)
        if reactions:
            seen.append((tuple(reactions), f.verdict, f.spent, self.unaffordable(f, plan)))
        return f

    ms, plan = tr._planted(gd)
    kw = dict(gd=gd, attacker_cash=4000.0, reactions=tr.REACT, reaction_delay=72,
              defender_towers=("SuperMonkey", "BananaFarm"))
    import unittest.mock as um

    with um.patch.object(KillFinder, "run", run):
        res = find_kill(ms, 1, [plan], KillBudget(**tr.BUD), observed_profile={"windows": 0, "cash": 0.0}, **kw)
    held = [s for s in seen if s[1] == "held"]
    assert held and held[0][2] == pytest.approx(4200.0) and held[0][3] == "", seen
    assert res.verdict == "fragile", res.as_dict()


def test_affordable_or_unseeded_income_set_stays_fragile(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _recheck(monkeypatch, 700.0)[:2] == (False, "income")
    assert _recheck(monkeypatch, None)[:2] == (False, "income")  # no cash seed: the rule before
