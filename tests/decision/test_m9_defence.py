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


def test_lethal_fewest_later_death_first():
    cands = [NS(label="a", cost=500.0), NS(label="b", cost=3600.0), NS(label="c", cost=900.0)]
    base = 129 + DEATH_PENALTY
    fix = FixReport(choice=None, held_all=False, lives_lost=base, baseline_lost=base,
                    table=[("a", 500.0, False, base), ("b", 3600.0, False, base), ("c", 900.0, False, base)],
                    deaths={"-": 100, "a": 300, "b": 200, "c": 100})
    assert lethal_fewest(fix, cands).choice.label == "a"  # the latest death, not the dearest
    fix.deaths.pop("b")  # b alive (its loss is the death's lives): alive before dead
    fix.table[1] = ("b", 3600.0, False, 129)
    assert lethal_fewest(fix, cands).choice.label == "b"


class _Budget:
    def __init__(self, free):
        self.free, self.reserve = free, 0.0

    def spend(self, c):
        self.free -= c


def _board_player(behaviour, towers, rnd_cash=2000.0):
    p = _player(behaviour)
    p.cfg = NS(defence=NS(economy_towers=("BananaFarm",)))
    p._pending = []
    p.threat_reserve = None
    p._my_towers = lambda obs: towers
    p._enact_spot = lambda obs, tower: (100.0, 200.0)
    p.knowledge = NS(place_cost=lambda t: 1100.0, upgrade_cost=lambda name, path, tier: 3600.0 if tier == 3 else 500.0)
    p._action_cost = lambda obs, a, tw: p.knowledge.upgrade_cost(tw[a.tower_id].type_name, a.path,
                                                                 tw[a.tower_id].p1 if a.path == 0 else tw[a.tower_id].p2)
    return p


def test_policy_farm_second_farm():
    farm = NS(id=1, type_name="BananaFarm", p1=2, p2=0)
    p = _board_player({"farm.policy_farms": True}, [farm, NS(id=2, type_name="BombTower", p1=2, p2=0)])
    act = NS(player=p, budget=_Budget(1200.0), holds=[], out=[])
    assert actions.policy_farm(p, NS(round=6, tick=0), NS(line=None), act)
    assert act.out[0].kind == "place" and act.budget.free == 100.0
    farm.p1 = 1  # #1 below tier 2: no #2
    act = NS(player=p, budget=_Budget(1200.0), holds=[], out=[])
    assert not actions.policy_farm(p, NS(round=6, tick=0), NS(line=None), act)


def test_idle_cash_buys_tier4_after_a_round():
    bomb = NS(id=2, type_name="BombTower", p1=3, p2=2)
    p = _board_player({"eco.idle_cash": True, "eco.idle_cash_min": 1000, "eco.idle_rounds": 1},
                      [NS(id=1, type_name="BananaFarm", p1=2, p2=0), bomb])
    for rnd, bought in ((21, False), (22, False), (23, True)):
        act = NS(player=p, budget=_Budget(4000.0), holds=[], out=[])
        assert actions.idle_cash(p, NS(round=rnd, tick=rnd), act) is bought
    a = act.out[0].action
    assert (a.tower_id, a.path) == (2, 0) and act.budget.free == 400.0  # Bomb 3-2 -> 4-2 $3,600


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
