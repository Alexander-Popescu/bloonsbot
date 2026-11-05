"""E10 match 14 r25 (analysis section 4): a lethal forecast that no purchase within cash + income holds runs the sell
stage (farms included, the two dearest sales together) before any "still dies" buy, every sell fork logged; with
nothing holding the cash is held (no buy). Planted, stub forker: no engine."""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace

import bloonsim.analysis.eco as eco
from bloonsim.decision import vulnfinder as V
from bloonsim.decision.search import DefenceCandidate


@dataclass(frozen=True)
class _Buy:
    name: str
    cost: float
    tower_id: int = 99


class _Forker:
    lookahead = False

    def __init__(self, label_holds):
        self.label_holds = label_holds

    def vuln_job(self, plan, policy, *, set_key="", end_tick=0):
        return set_key

    def fork(self, job):
        if self.label_holds(job):
            return V.ForkOutcome(verdict="held", set_key=job, lives_before=103, lives_lost=0, end_tick=1, ticks=1)
        return V.ForkOutcome(verdict="dead", set_key=job, lives_before=103, lives_lost=103, death_tick=500,
                             end_tick=500, ticks=1)

    def close(self):
        pass


def _setup(monkeypatch, holds):
    monkeypatch.setattr(V, "_scan_forker", lambda *a, **k: _Forker(holds))
    monkeypatch.setattr(V, "_granted", lambda st, me, short: st)
    monkeypatch.setattr(eco, "step_cost", lambda st, me, acts, gd: sum(float(getattr(a, "cost", 0.0)) for a in acts))
    state = SimpleNamespace(tick=33129, sides=[SimpleNamespace(towers={})])
    base = V.FieldScan(tick=33129, lives=103, lost=103, dead=True, death_tick=34871, leak_tick=34800, horizon=3600,
                       max_loss=10)
    return state, base


def _cand(name, cost):
    return DefenceCandidate(actions=(_Buy(name, cost),), cost=cost, kind="extra", label=name)


def test_lethal_sells_two_farms_for_the_buy_that_holds(monkeypatch):
    state, base = _setup(monkeypatch, lambda key: "Chipper24" in key)
    cands = [_cand("Ice", 300.0), _cand("Chipper24", 5000.0)]
    sells = [(1, 2800.0, True), (2, 2100.0, True)]  # two farms: one alone does not pay the Chipper 2-4
    res = V.scan_fix(state, 0, None, cands, horizon=3600, max_loss=10, cash=600.0, base=base, budget=600.0,
                     max_forks=0, sells=sells)
    assert res.choice is not None and res.choice.label == "sell:1+2+Chipper24"
    assert type(res.choice.actions[0]).__name__ == "SellTower" and not res.choice_dead
    assert any(n.startswith("scan.sell_to_defend: forked sell:1+2+Chipper24 -> 0 lives") for n in res.notes)


def test_lethal_nothing_holds_cash_held(monkeypatch):
    state, base = _setup(monkeypatch, lambda key: False)
    res = V.scan_fix(state, 0, None, [_cand("Ice", 300.0), _cand("Chipper10", 250.0)], horizon=3600, max_loss=10,
                     cash=600.0, base=base, budget=600.0, max_forks=40)
    assert res.choice is None
    assert any("lethal, nothing holds: cash held" in n for n in res.notes)
