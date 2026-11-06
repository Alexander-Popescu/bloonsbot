"""The v2 planner's value V (bloonsim/decision/plan/value.py; docs/decision/OVERHAUL_V2_SPEC_2026-11-05.md §1)."""

from __future__ import annotations

import math
from dataclasses import replace
from pathlib import Path

import pytest

from bloonsim.decision import econ
from bloonsim.decision.plan import value as V
from bloonsim.decision.plan.types import Branch, BranchOutcome, Candidate, SideRead
from tests.decision._live_positions import position, requires

#: spec §1.1 row 3 (natural units; beta_D is minus the def-steps coefficient)
SPEC = {"beta_L": 0.00576, "beta_E": 5.42e-06, "beta_P": 0.026, "beta_D": 0.00671}

HOLD = Candidate(label="hold", kind="hold", actions=(), cost=0.0)
NONE = Branch(key="none", weight=0.6)
JOINT = Branch(key="joint", weight=0.4)
RUSH = Branch(key="rush", weight=0.0, plausible=True)


def side(lives: int = 150, cash: float = 1000.0, **kw: object) -> SideRead:
    base = dict(income=400.0, farm_rate=320.0, def_steps=8, powers_left=6, farms=2, farm_tiers=4, sell=600.0)
    base.update(kw)
    return SideRead(lives=lives, cash=cash, **base)  # type: ignore[arg-type]


def out(branch: Branch, ours: SideRead, his: SideRead) -> BranchOutcome:
    return BranchOutcome(branch=branch, ours=ours, his=his, end_tick=12000, ticks=600)


def test_fit_loads_and_matches_spec_row3():
    f = V.load_fit()
    assert f["schema"] == "value_fit/1" and f["n_rows"] > 10000 and f["manifest_sha"]
    for k, s in SPEC.items():
        assert abs(float(f[k]) - s) / s <= 0.05, (k, f[k], s)
    assert abs(float(f["coefficients"]["cash"]) - (-4.59e-06)) / 4.59e-06 <= 0.05
    assert set(f["cv_table"]) >= {"1", "2", "3", "4"}
    src = Path(V.__file__).read_text(encoding="utf-8")
    assert not any(lit in src for lit in ("0.00576", "5.42e-06", "0.026", "0.00671")), "no coefficient literal"


def test_economy_is_terminal_value(gd):
    r = side(cash=2500.0, uncollected=120.0, expired=30.0, bank=700.0, income=512.0, farm_rate=480.0, sell=900.0)
    r_rem, p_rem = V.remaining(14, gd)
    want = (2500.0 + 150.0 * 0.98 + 700.0 + 512.0 * p_rem + 480.0 * r_rem * 0.98 + 900.0)
    assert math.isclose(V.economy(r, 14, gd), want, rel_tol=1e-12)
    assert r_rem == econ.rem_rounds(14, 19, 3, econ.curve_rem_rounds(14))


def test_death_in_one_plausible_branch_is_zero(gd):
    his = side()
    dies = V.evaluate(Candidate("farm:place", "economy", ((0, None),), 400.0),
                      [out(NONE, side(cash=5000.0), his), out(RUSH, side(lives=0, dead=True), his)], 14, gd,
                      lives_now=150)
    hold = V.evaluate(HOLD, [out(NONE, side(lives=140), his), out(RUSH, side(lives=140), his)], 14, gd,
                      lives_now=150)
    assert dies.V == 0.0 and dies.dead_branches == ("rush",) and dies.lives_worst == 0
    assert hold.V > 0.0 and hold.lives_lost_worst == 10 and hold.lives_worst == 140


def test_rush_branch_in_lives_expectation_not_in_bound(gd):
    # A3's rush branch: weight = the pro rush probability of the round, plausible False
    rush = Branch(key="rush", weight=0.25, plausible=False)
    his = side()
    f = V.load_fit()
    a = V.evaluate(HOLD, [out(NONE, side(), his), out(rush, side(lives=100), his)], 14, gd, lives_now=150)
    b = V.evaluate(HOLD, [out(NONE, side(), his), out(rush, side(lives=100, cash=99999.0), his)], 14, gd)
    calm = V.evaluate(HOLD, [out(NONE, side(), his)], 14, gd)
    # not in the bound: lives_worst / lives_lost_worst over the plausible branch only
    assert a.lives_worst == 150 and a.lives_lost_worst == 0
    # in the lives expectation: (0.6 x 150 + 0.25 x 100) / 0.85 against his 150
    ev_l = (0.6 * 150 + 0.25 * 100) / 0.85
    from bloonsim.decision.plan.value import LIFE_VALUE_DOLLARS

    beta_l = f["beta_E"] * LIFE_VALUE_DOLLARS  # owner 2026-11-06: a life = $50 of forward economy (death: V 0)
    assert math.isclose(a.logit - calm.logit, beta_l * (ev_l - 150), rel_tol=1e-9)
    # not in the economy expectation
    assert math.isclose(a.logit, b.logit) and math.isclose(a.econ_ours_ev, b.econ_ours_ev)
    # a rush death (not plausible) lowers V but is no survival bound
    d = V.evaluate(HOLD, [out(NONE, side(), his), out(rush, side(lives=0, dead=True), his)], 14, gd)
    assert 0.0 < d.V < a.V and d.dead_branches == ("rush",)


def test_pressure_raises_value(gd):
    ours = side()
    his = side(cash=4000.0)
    pressed = side(cash=1000.0, lives=100)  # his economy -$3,000, his lives -50
    plain = V.evaluate(Candidate("send:x", "attack", ((0, None),), 800.0),
                       [out(NONE, ours, his), out(JOINT, ours, his)], 14, gd)
    send = V.evaluate(Candidate("send:x", "attack", ((0, None),), 800.0),
                      [out(NONE, ours, pressed), out(JOINT, ours, pressed)], 14, gd)
    f = V.load_fit()
    assert send.V > plain.V
    from bloonsim.decision.plan.value import LIFE_VALUE_DOLLARS

    beta_l = f["beta_E"] * LIFE_VALUE_DOLLARS  # owner 2026-11-06: a life = $50 of forward economy
    assert math.isclose(send.logit - plain.logit, beta_l * 50 + f["beta_E"] * 3000.0, rel_tol=1e-9)


def test_power_use_costs_beta_p(gd):
    his = side()
    keep = V.evaluate(HOLD, [out(NONE, side(), his)], 14, gd)
    used = V.evaluate(Candidate("power:MonkeyGlue", "power", ((0, None),), 0.0, power="MonkeyGlue"),
                      [out(NONE, side(powers_left=5), his)], 14, gd)
    assert math.isclose(keep.logit - used.logit, V.load_fit()["beta_P"], rel_tol=1e-9)


def test_cash_counts_at_the_forward_rate(gd):
    his = side()
    a = V.evaluate(HOLD, [out(NONE, side(cash=1000.0), his)], 14, gd)
    b = V.evaluate(HOLD, [out(NONE, side(cash=2000.0), his)], 14, gd)
    assert math.isclose(b.logit - a.logit, V.load_fit()["beta_E"] * 1000.0, rel_tol=1e-9)


def test_defence_steps_beyond_his_cost(gd):
    his = side()
    a = V.evaluate(HOLD, [out(NONE, side(def_steps=8), his)], 14, gd)
    b = V.evaluate(HOLD, [out(NONE, side(def_steps=10), his)], 14, gd)
    assert math.isclose(a.logit - b.logit, 2 * V.load_fit()["beta_D"], rel_tol=1e-9)


def test_selling_defence_does_not_beat_hold(gd):
    # sell a $600 defence tower (2 steps: the tower + one tier) at 80 % and lose no lives: no gain over hold
    his = side()
    now = (8, 8)
    hold = V.evaluate(HOLD, [out(NONE, side(def_steps=8), his)], 14, gd, d_now=now, sold_value=0.0)
    sell = Candidate("sell:77", "compound", ((0, None),), 0.0, sales=480.0, sold_ids=(77,))
    s = V.evaluate(sell, [out(NONE, side(def_steps=6, cash=1480.0), his)], 14, gd, d_now=now, sold_value=sell.sales)
    assert s.V <= hold.V
    assert V.rank([s, hold])[0].candidate.label == "hold"
    # the old gap form rewarded the sale (the replay proof's compounds)
    old = V.evaluate(sell, [out(NONE, side(def_steps=6, cash=1480.0), his)], 14, gd)
    assert old.V > V.evaluate(HOLD, [out(NONE, side(def_steps=8), his)], 14, gd).V


def test_his_added_defence_raises_our_value(gd):
    now = (8, 8)
    ours = side(def_steps=8)
    calm = V.evaluate(HOLD, [out(NONE, ours, side(def_steps=8))], 14, gd, d_now=now)
    built = V.evaluate(HOLD, [out(NONE, ours, side(def_steps=11))], 14, gd, d_now=now)
    assert built.V > calm.V
    assert math.isclose(built.logit - calm.logit, 3 * V.load_fit()["beta_D"], rel_tol=1e-9)
    # our added steps still cost beta_D each
    ours_up = V.evaluate(HOLD, [out(NONE, side(def_steps=10), side(def_steps=8))], 14, gd, d_now=now)
    assert math.isclose(calm.logit - ours_up.logit, 2 * V.load_fit()["beta_D"], rel_tol=1e-9)


def test_error_outcomes_dropped(gd):
    o = replace(out(NONE, side(), side()), error="NativeRequired")
    e = V.evaluate(HOLD, [o], 14, gd)
    assert e.V == 0.0 and e.logit == float("-inf")


def test_rank_ties():
    from bloonsim.decision.plan.types import Evaluation

    def ev(label, v, cost=0.0, n=1, kind="tier", sales=0.0):
        c = Candidate(label, kind, tuple((0, None) for _ in range(n)), cost, sales=sales)
        return Evaluation(candidate=c, outcomes=(), V=v, logit=0.0, lives_worst=150, lives_lost_worst=0,
                          dead_branches=(), his_lives_ev=150.0, econ_ours_ev=0.0, econ_his_ev=0.0, forks=1)

    hold = ev("hold", 0.60005, n=0, kind="hold")
    cheap = ev("cheap", 0.60000, cost=100.0)
    dear = ev("dear", 0.60008, cost=900.0)
    funded = ev("funded", 0.60001, cost=900.0, sales=850.0)  # net 50: cheaper than cheap
    two = ev("two", 0.60002, cost=50.0, n=2)
    best = ev("best", 0.61)
    order = [e.candidate.label for e in V.rank([dear, cheap, hold, two, funded, best])]
    assert order == ["best", "hold", "funded", "two", "cheap", "dear"]
    zero = [ev("a", 0.0, cost=500.0), ev("b", 0.0, cost=100.0), ev("hold", 0.0, n=0, kind="hold")]
    assert [e.candidate.label for e in V.rank(zero)] == ["hold", "b", "a"]
    free = [ev("aaa", 0.5, n=0), ev("hold", 0.5, n=0, kind="hold")]  # same cost, same actions: hold first
    assert [e.candidate.label for e in V.rank(free)] == ["hold", "aaa"]


@requires("m13:t13860")
def test_features_at_real_position():
    pos = position("m13:t13860")
    me = int(pos.player)
    read = V.features_at(pos.state, me, pos.gd)
    obs = pos.obs()
    assert read.farms == 3 and read.farm_tiers == 6
    assert read.def_steps > 0
    assert read.cash == pytest.approx(float(obs.me.cash))
    assert read.lives == int(obs.me.lives) and not read.dead
    assert read.farm_rate > 0 and read.sell > 0
    his = V.features_at(pos.state, 1 - me, pos.gd)
    assert his.lives > 0
