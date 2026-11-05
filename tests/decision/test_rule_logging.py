"""[rule logging] Each of today's behaviour rules writes one ``orders`` line ``t<tick> r<round> <knob>: ...`` and a
``spend_stats[<knob>]`` counter when it acts (quiet per-decision rules: one line per round). Stub players, no forks."""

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


def _player(towers, behaviour, **kw):
    k = NS(place_cost=lambda t: {"BananaFarm": 1000.0}.get(t, 500.0))
    p = NS(behaviour=behaviour, knowledge=k, _pending=[], spend_stats={}, orders=[],
           cfg=NS(defence=NS(economy_towers=("BananaFarm",))), _my_towers=lambda obs: towers,
           _farm_defended=lambda obs, eco: True, _enact_spot=lambda obs, t: (100.0, 100.0),
           _action_cost=lambda obs, a, tw: 300.0 if tw[a.tower_id].type_name == "BananaFarm" else 700.0)
    for a, v in kw.items():
        setattr(p, a, v)
    return p


def _lines(p, knob):
    return [o for o in p.orders if f" {knob}: " in o]


def test_farm_before_eco_once_per_round():
    p = _player([], {"farm.before_eco": True})
    line = NS(open=True, step_kind="place", tower="BananaFarm")
    obs = NS(tick=10, round=1, me=NS(cash=400.0))
    assert actions.farm_step_waits(p, obs, NS(line=line)) is True
    assert actions.farm_step_waits(p, NS(tick=20, round=1, me=NS(cash=400.0)), NS(line=line)) is True
    assert p.spend_stats["farm.before_eco"] == 2 and len(_lines(p, "farm.before_eco")) == 1
    assert p.orders[0].startswith("t10 r1 farm.before_eco: ")


def test_reserve_eco_and_kill_due_reserve():
    due = [NS(kind="kill", payload=NS(kill=True, best=NS(cost=800.0)))]
    p = _player([], {"farm.reserve_eco": True, "eco.kill_due_reserve": True}, _due=due)
    line = NS(open=True, step_kind="place", tower="BananaFarm")
    act = NS(player=p, holds=[], budget=_Budget(3000.0))
    with actions.eco_spend_held(NS(tick=30, round=2), act, NS(line=line)) as held:
        assert held == 1800.0
    assert p.spend_stats["farm.reserve_eco"] == 1 and _lines(p, "farm.reserve_eco")
    assert p.spend_stats["eco.kill_due_reserve"] == 1 and _lines(p, "eco.kill_due_reserve")


def test_farm_first_each_purchase():
    farm = NS(id=2, type_name="BananaFarm", p1=0, p2=0)
    p = _player([farm], {"farm.first": True})
    act = NS(out=[], budget=_Budget(1000.0), emit=lambda obs, a: None)
    assert actions.farm_first(p, NS(round=2, tick=20), NS(line=None), act) == "upgrade"
    assert p.spend_stats["farm.first"] == 1 and _lines(p, "farm.first")[0].startswith("t20 r2 farm.first: upgrade")


def test_policy_farm_each_placement():
    farm = NS(id=2, type_name="BananaFarm", p1=2, p2=0)
    p = _player([farm], {"farm.policy_farms": True})
    act = NS(out=[], budget=_Budget(2000.0))
    assert actions.policy_farm(p, NS(round=5, tick=50), NS(line=None), act) is True
    assert p.spend_stats["farm.policy_farms"] == 1 and "place BananaFarm #2" in _lines(p, "farm.policy_farms")[0]


def test_idle_cash_each_purchase():
    chipper = NS(id=1, type_name="Bloonchipper", p1=0, p2=0)
    p = _player([chipper], {"eco.idle_cash": True, "eco.idle_cash_min": 1000.0, "eco.idle_rounds": 1},
                _idle_since=1, threat_reserve=None)
    act = NS(out=[], budget=_Budget(3000.0))
    assert actions.idle_cash(p, NS(round=5, tick=60), act) is True
    assert p.spend_stats["eco.idle_cash"] == 1 and "upgrade Bloonchipper#1" in _lines(p, "eco.idle_cash")[0]


def test_scan_max_loss_by_round_once_per_round():
    params = {"max_loss_by_round": "0:20,7:5", "max_loss": 10}
    p = NS(spend_stats={}, orders=[], _spend_tick=70, _scan_param=lambda k, d: params.get(k, d))
    assert SearchPlayer._scan_max_loss(p, 3) == 20
    assert SearchPlayer._scan_max_loss(p, 3) == 20
    assert SearchPlayer._scan_max_loss(p, 8) == 5
    ls = _lines(p, "scan.max_loss_by_round")
    assert len(ls) == 2 and ls[0].startswith("t70 r3 ") and "tolerance 5" in ls[1]
    assert p.spend_stats["scan.max_loss_by_round"] == 3


def test_finish_scan_copies_notes():
    notes = ["scan.prefer_line: chose new:Ace (line tower MonkeyAce)", "scan.sell_to_defend: chose sell:3+x $100",
             "scan.targeting_candidates: chose tgt:Sniper#4->Strong"]
    res = NS(table=[], choice=None, lost=0, dead=False, forks=0, ticks=0, horizon=0, notes=notes)
    p = NS(spend_stats={}, orders=[], thinks=[], _scan=None, _scan_busy=True)
    inp = NS(fin={"t0": 0.0, "n": 0, "cash": 0.0}, tick=90, round=4)
    SearchPlayer._finish_scan(p, NS(tick=95, round=4), inp, NS(answer=res), None)
    for knob in ("scan.prefer_line", "scan.sell_to_defend", "scan.targeting_candidates"):
        assert p.spend_stats[knob] == 1 and _lines(p, knob)[0].startswith("t95 r4 ")


def test_fieldscan_has_notes():
    from bloonsim.decision.vulnfinder import FieldScan

    fs = FieldScan(tick=0, lives=150, lost=0, dead=False, death_tick=None, leak_tick=None, horizon=0, max_loss=0)
    assert fs.notes == []
