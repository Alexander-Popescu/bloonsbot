"""[E10 match 19] The farms kept together (owner: "keep your banana farms closer together"). e10_match19_moab: farms
#2 and #3 (t6496, t10027) went to (190, 150) and (54, 122), 151 / 139 px from farm #1 at (216.9, 297.4): the
eco tower's spot took the "coverage" policy, which for a range-0 tower ranks by closeness to the track. Now an
eco tower takes the SpotPlanner's "farm" policy anchored on our last placed one of its type. Stub planner."""

from __future__ import annotations

from types import SimpleNamespace as NS

from bloonsim.decision.player import SearchPlayer


class Planner:
    def __init__(self):
        self.calls = []

    def choose(self, tower, policy, rng, occupied=(), blacklist=(), anchor=None):
        self.calls.append((tower, policy, anchor))
        return (100.0, 100.0)


class P:
    _enact_spot = SearchPlayer._enact_spot

    def __init__(self, towers, spots=None):
        self.planner = Planner()
        self.knowledge = NS(tower_range={"BananaFarm": 0.0, "Bloonchipper": 90.0})
        self.cfg = NS(defence=NS(economy_towers=("BananaFarm",)))
        self.enact = NS(spots=spots or {}, near_failed=lambda t, p: False)
        self._blacklist = {}
        self._towers = towers

    def _occupied(self, obs):
        return []

    def _my_towers(self, obs):
        return self._towers


def _t(tid, kind, x, y):
    return NS(id=tid, type_name=kind, x=x, y=y, p1=0, p2=0, kind="tower")


def test_farm_anchored_on_last_farm():
    p = P([_t(131, "BananaFarm", 216.9, 297.4), _t(200, "Bloonchipper", 50.0, 50.0),
           _t(518, "BananaFarm", 200.0, 280.0)])
    assert p._enact_spot(NS(tick=6496), "BananaFarm") == (100.0, 100.0)
    assert p.planner.calls == [("BananaFarm", "farm", (200.0, 280.0))]


def test_farm_loop_branch_and_no_anchor():
    p = P([], spots={"BananaFarm": [(1.0, 1.0)]})
    p._enact_spot(NS(tick=770), "BananaFarm")
    assert p.planner.calls == [("BananaFarm", "farm", None)]


def test_defence_tower_keeps_coverage():
    p = P([_t(131, "BananaFarm", 216.9, 297.4)])
    p._enact_spot(NS(tick=10027), "Bloonchipper")
    q = P([_t(131, "BananaFarm", 216.9, 297.4)], spots={"Bloonchipper": [(1.0, 1.0)]})
    q._enact_spot(NS(tick=10027), "Bloonchipper")
    assert p.planner.calls == q.planner.calls == [("Bloonchipper", "coverage", None)]
