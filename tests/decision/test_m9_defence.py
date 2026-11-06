"""E10 match 9b defence rules (fix 8): unit checks on stubs."""
from __future__ import annotations

from types import SimpleNamespace as NS

from bloonsim.decision.search import DEATH_PENALTY, FixReport
from bloonsim.decision.thinks import lethal_fewest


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
