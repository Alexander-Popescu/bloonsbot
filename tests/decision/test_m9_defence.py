"""E10 match 9b defence / eco rules (fix 8, 1, 5, 2): unit checks on stubs."""
from __future__ import annotations

from types import SimpleNamespace as NS

from bloonsim.decision import actions
from bloonsim.decision.search import DEATH_PENALTY, FixReport
from bloonsim.decision.thinks import lethal_fewest


class _B(dict):
    def get(self, k, d=None):  # noqa: D401 - the behaviour's dotted get
        return dict.get(self, k, d)


def test_lethal_fewest_buys_least_bad():
    cands = [NS(label="a", cost=500.0), NS(label="b", cost=3600.0), NS(label="c", cost=900.0)]
    base = 129 + DEATH_PENALTY
    fix = FixReport(choice=None, held_all=False, lives_lost=base, baseline_lost=base,
                    table=[("a", 500.0, False, base), ("b", 3600.0, False, base), ("c", 900.0, False, 60)])
    got = lethal_fewest(fix, cands)
    assert got.choice.label == "c"
    tie = FixReport(choice=None, held_all=False, lives_lost=base, baseline_lost=base,
                    table=[("a", 500.0, False, base), ("b", 3600.0, False, base)])
    assert lethal_fewest(tie, cands).choice.label == "b"  # a death tie: the dearer defence
    alive = FixReport(choice=None, held_all=False, lives_lost=10, baseline_lost=10, table=[("a", 500.0, False, 10)])
    assert lethal_fewest(alive, cands).choice is None  # not lethal: unchanged


def _player(behaviour, due=()):
    return NS(behaviour=_B(behaviour), _due=list(due), spend_stats={},
              _farm_defended=lambda obs, eco: True, knowledge=NS(place_cost=lambda t: 1100.0))


def test_farm_step_reserve_every_eco_rung():
    line = NS(open=True, step_kind="place", tower="BananaFarm")
    c = NS(line=line)
    assert actions.farm_step_reserve(_player({"farm.reserve_eco": True}), NS(), c) == 1100.0
    assert actions.farm_step_reserve(_player({}), NS(), c) == 0.0
    assert actions.farm_step_reserve(_player({"farm.reserve_eco": True}), NS(),
                                     NS(line=NS(open=True, step_kind="place", tower="BombTower"))) == 0.0


def test_kill_due_reserve():
    res = NS(kill=True, best=NS(cost=1350.0))
    due = [NS(kind="kill", payload=res), NS(kind="threat", payload=None)]
    assert actions.kill_due_reserve(_player({"eco.kill_due_reserve": True}, due)) == 1350.0
    assert actions.kill_due_reserve(_player({}, due)) == 0.0


def test_eco_spend_held_reserves_budget():
    p = _player({"farm.reserve_eco": True, "eco.kill_due_reserve": True},
                [NS(kind="kill", payload=NS(kill=True, best=NS(cost=500.0)))])
    p.threat_reserve = None
    act = NS(player=p, budget=NS(reserve=0.0), holds=[])
    c = NS(line=NS(open=True, step_kind="place", tower="BananaFarm"))
    with actions.eco_spend_held(NS(tick=0, round=2), act, c) as amt:
        assert amt == 1600.0 and act.budget.reserve == 1600.0
    assert act.budget.reserve == 0.0
    assert {h.reason for h in act.holds} == {"farm", "kill_due"}


def test_pro_json_knobs():
    from bloonsim.decision.behaviour import load_behaviour

    b = load_behaviour("pro")
    assert b.get("threat.lethal_fewest") and b.get("farm.reserve_eco") and b.get("eco.kill_due_reserve")
    assert int(b.get("farm.min_farms")) == 2
