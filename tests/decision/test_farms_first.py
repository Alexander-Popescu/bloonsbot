"""Farms first / no pre-emptive buy / sell to defend (E10 match 10b, owner 2026-11-05). Stub players, no forks."""

from __future__ import annotations

from types import SimpleNamespace as NS

from bloonsim.decision import actions
from bloonsim.decision.player import SearchPlayer


class _Budget:
    def __init__(self, cash):
        self.cash, self.reserve = float(cash), 0.0

    @property
    def free(self):
        return self.cash - self.reserve

    def spend(self, c):
        self.cash -= float(c)


def _farm_player(towers, behaviour):
    k = NS(place_cost=lambda t: {"BananaFarm": 1000.0, "MonkeyAce": 900.0}.get(t, 500.0))
    p = NS(behaviour=behaviour, knowledge=k, _pending=[], spend_stats={}, cfg=NS(defence=NS(economy_towers=("BananaFarm",))),
           info=NS(my_towers=("BananaFarm", "Bloonchipper", "MonkeyAce")),  # the loadout farm_first checks
           _my_towers=lambda obs: towers, _farm_defended=lambda obs, eco: True,
           _enact_spot=lambda obs, t: (100.0, 100.0),
           _action_cost=lambda obs, a, tw: 300.0 if tw[a.tower_id].type_name == "BananaFarm" else 700.0)
    return p


def test_farm_bought_before_ace_line_step_and_upgrades_first():
    chipper = NS(id=1, type_name="Bloonchipper", p1=0, p2=0)
    p = _farm_player([chipper], {"farm.first": True})
    act = NS(out=[], budget=_Budget(1100.0), emit=lambda obs, a: None)
    line = NS(open=True, step_kind="place", tower="MonkeyAce")
    assert actions.farm_first(p, NS(round=1, tick=10), NS(line=line), act) == "place"
    assert type(act.out[0].action).__name__ == "PlaceTower" and act.out[0].action.tower == "BananaFarm"
    assert act.budget.free == 100.0  # the Ace step and eco see only what the farm left
    farm = NS(id=2, type_name="BananaFarm", p1=0, p2=0)
    p2 = _farm_player([chipper, farm], {"farm.first": True})
    for want in (1, 2):
        act = NS(out=[], budget=_Budget(1000.0), emit=lambda obs, a: None)
        assert actions.farm_first(p2, NS(round=2, tick=20), NS(line=line), act) == "upgrade"
        assert act.out[0].action.tower_id == 2 and act.out[0].action.path == 0
        farm.p1 = want
    act = NS(out=[], budget=_Budget(1000.0), emit=lambda obs, a: None)
    assert actions.farm_first(p2, NS(round=3, tick=30), NS(line=line), act) == ""  # 2-0: the rung is done
    off = _farm_player([chipper], {})
    assert actions.farm_first(off, NS(round=1, tick=10), NS(line=line), NS(out=[], budget=_Budget(1100.0))) == ""


def _stub_search(behaviour, verdict, leak_tick, cost=500.0):
    p = NS(behaviour=behaviour, model=None, spend_stats={}, orders=[], scfg=NS(fix_threats=1), _dt=lambda: 1 / 60)
    base = NS(leak_tick=leak_tick, offset=0)
    v = NS(verdict=verdict, base=base, plan=NS(cost=cost, key="1xMOAB", first_spawn_tick=1000))
    return p, NS(failing=[v])


def test_threat_fix_is_a_reserve_unless_lethal_and_too_late():
    b = {"threat.buy_preemptive": False}
    obs = NS(tick=900, round=4, opp=NS(cash=2000.0))
    cand = NS(label="new:Chipper", cost=650.0)
    p, rep = _stub_search(b, "broken", 1100)
    assert SearchPlayer._no_preempt(p, obs, rep, cand) is True  # not lethal: reserve
    assert p.spend_stats["preempt_blocked"] == 1
    p, rep = _stub_search(b, "dead", 5000)
    assert SearchPlayer._no_preempt(p, obs, rep, cand) is True  # lethal but the reaction lands in time
    p, rep = _stub_search(b, "dead", 1100)
    assert SearchPlayer._no_preempt(p, obs, rep, cand) is False  # lethal, affordable, 100 ticks of travel
    assert any("preempt (reactive too late by" in o for o in p.orders)
    p, rep = _stub_search(b, "dead", 1100, cost=9000.0)
    assert SearchPlayer._no_preempt(p, obs, rep, cand) is True  # he cannot afford it now
    p, rep = _stub_search({}, "broken", 1100)
    assert SearchPlayer._no_preempt(p, obs, rep, cand) is False  # knob off: the rule before


def test_fix_need_sells_then_buys():
    from bloonsim.match.actions import PlaceTower, SellTower

    cand = NS(kind="sell", label="sell:7+new:Ace", cost=200.0,
              actions=(SellTower(7), PlaceTower("MonkeyAce", 1.0, 2.0)))
    need = NS(cand=cand, done=0, spent=0.0, needed_by=0, source="scan", gate=None)
    ace = NS(id=7, type_name="BombTower", p1=2, p2=0)
    p = NS(_pending=[], _my_towers=lambda obs: [ace], _action_cost=lambda obs, a, tw: 900.0)
    fa = actions.FixAction(label=cand.label, total=200.0, needed_by=0, due=0, need=need, source="scan")
    act = NS(out=[], budget=_Budget(300.0), player=p, holds=[], hold=lambda h: None)
    fa.emit(NS(tick=5), act)
    assert [type(q.action).__name__ for q in act.out] == ["SellTower"] and need.done == 1
    act = NS(out=[], budget=_Budget(1100.0), player=p, holds=[], hold=lambda h: None)
    fa.emit(NS(tick=6), act)
    assert [type(q.action).__name__ for q in act.out] == ["PlaceTower"] and need.done == 2
