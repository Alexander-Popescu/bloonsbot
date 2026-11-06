"""[overhaul v2, A4] The planner's absolute invariants (``bloonsim.decision.plan.invariants``; spec §5) and the plan
tokens of the enactor guard. Synthetic PlanContext / Candidate / Evaluation objects (one ``none`` branch outcome of
SideReads per evaluation), a stub board; no forks, no game data.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from bloonsim.decision.plan import invariants as inv
from bloonsim.decision.plan.types import Branch, BranchOutcome, Candidate, Evaluation, PlanContext, SideRead
from bloonsim.match.actions import ActivatePower, PlaceTower, SellTower, SendBloons, SetTargeting, UpgradeTower

TICK = 10_000
LIVES = 150


def tower(tid, typ, x=100.0, y=100.0, seq=()):
    return SimpleNamespace(id=tid, type_name=typ, x=x, y=y, upgrade_seq=tuple(seq), kind="tower")


def ctx(towers=(), *, rnd=9, free=5000.0, line_source="pro:patch", recent_sales=(), scan_trusted=True,
        behaviour=None):
    side = SimpleNamespace(towers={t.id: t for t in towers})
    state = SimpleNamespace(sides=[side, SimpleNamespace(towers={})])
    return PlanContext(state=state, obs=None, me=0, gd=None, tick=TICK, round=rnd, cash=free, free=free,
                       income=500.0, behaviour=behaviour, line_source=line_source,
                       recent_sales=tuple(recent_sales), scan_trusted=scan_trusted)


def cand(label, kind, actions=(), cost=0.0, **kw):
    acts = tuple((0, a) for a in actions)
    nt = tuple(str(a.tower) for a in actions if isinstance(a, PlaceTower) and a.tower not in ("BananaFarm", "MonkeyBank"))
    kw.setdefault("new_types", nt)
    kw.setdefault("sold_ids", tuple(a.tower_id for a in actions if isinstance(a, SellTower)))
    kw.setdefault("upgraded_ids", tuple(a.tower_id for a in actions if isinstance(a, UpgradeTower)))
    return Candidate(label=label, kind=kind, actions=acts, cost=cost, **kw)


def ev(c, *, V=0.5, lost=0, dead=False):
    ours = SideRead(lives=LIVES - lost, cash=0.0, income=0.0, dead=dead)
    his = SideRead(lives=LIVES, cash=0.0, income=0.0)
    out = BranchOutcome(branch=Branch(key="none", weight=1.0), ours=ours, his=his, end_tick=TICK + 720, ticks=720)
    return Evaluation(candidate=c, outcomes=(out,), V=0.0 if dead else V, logit=0.0, lives_worst=LIVES - lost,
                      lives_lost_worst=lost, dead_branches=("none",) if dead else (), his_lives_ev=float(LIVES),
                      econ_ours_ev=0.0, econ_his_ev=0.0, forks=1)


HOLD = cand("hold", "hold")


def evals(*es):
    return {e.candidate.label: e for e in es}


# ---- (a) farms first --------------------------------------------------------------------------------------------

def test_a_refuses_a_tower_below_the_farm_curve():
    F, T = inv.farm_curve_p50(9)
    assert (F, T) == (2.0, 4.0)  # spec §5 (a): r9 2 / 4
    c = ctx([tower(1, "BananaFarm")], rnd=9)
    new = cand("new:SniperMonkey", "new", [PlaceTower("SniperMonkey", 50.0, 50.0)], cost=350.0)
    hold = ev(HOLD, lost=0)
    r = inv.check(c, new, evals(hold, ev(new)), hold)
    assert r is not None and r.rule == "inv.a"
    assert r.line == "inv.a: refused new:SniperMonkey $350: farms 1/1 below pro p50 2/4 at r9, hold loses 0 <= 10"


def test_a_escape_when_hold_fails_in_a_trusted_forecast():
    new = cand("new:SniperMonkey", "new", [PlaceTower("SniperMonkey", 50.0, 50.0)], cost=350.0)
    hold = ev(HOLD, lost=25)
    assert inv.check(ctx([tower(1, "BananaFarm")]), new, evals(hold, ev(new)), hold) is None
    r = inv.check(ctx([tower(1, "BananaFarm")], scan_trusted=False), new, evals(hold, ev(new)), hold)
    assert r is not None and r.line.startswith("inv.a: refused new:SniperMonkey $350: farms 1/1 below pro p50 2/4")
    assert "(forecast untrusted)" in r.line


def test_a_counts_the_candidates_own_farm_first():
    farms = [tower(1, "BananaFarm", seq=(0, 0)), tower(2, "BananaFarm", x=10.0)]  # 2 farms, tiers 3 + 1 = 4
    new = cand("new:SniperMonkey", "new", [PlaceTower("SniperMonkey", 50.0, 50.0)], cost=350.0)
    hold = ev(HOLD)
    assert inv.check(ctx(farms), new, evals(hold), hold) is None
    sell_farm = cand("sell:2+new:SniperMonkey", "compound", [SellTower(2), PlaceTower("SniperMonkey", 50.0, 50.0)],
                     cost=350.0)
    r = inv.check(ctx(farms), sell_farm, evals(hold), hold)
    assert r is not None and r.line.startswith("inv.a: refused sell:2+new:SniperMonkey $350: farms 1/3")


# ---- (b) no churn ------------------------------------------------------------------------------------------------

def test_b_refuses_a_replacement_near_a_recent_sale():
    sold = (TICK - 100, "SniperMonkey", 100.0, 100.0)
    new = cand("new:SniperMonkey", "new", [PlaceTower("SniperMonkey", 130.0, 100.0)], cost=350.0)
    hold = ev(HOLD)
    r = inv.check(ctx(rnd=1, recent_sales=[sold]), new, evals(hold), hold)
    assert r is not None and r.rule == "inv.b"
    assert r.line == f"inv.b: refused new:SniperMonkey: SniperMonkey sold t{TICK - 100} (100 ticks ago < 600)"
    # outside 2 x CYCLE_MAX_SHIFT, an older sale, another type: no churn
    far = cand("new:SniperMonkey", "new", [PlaceTower("SniperMonkey", 190.0, 100.0)], cost=350.0)
    assert inv.check(ctx(rnd=1, recent_sales=[sold]), far, evals(hold), hold) is None
    old = (TICK - 700, "SniperMonkey", 100.0, 100.0)
    assert inv.check(ctx(rnd=1, recent_sales=[old]), new, evals(hold), hold) is None
    other = (TICK - 100, "BombTower", 100.0, 100.0)
    assert inv.check(ctx(rnd=1, recent_sales=[other]), new, evals(hold), hold) is None


def test_b_exempts_the_ability_cycle():
    sold = (TICK - 50, "MonkeyAce", 100.0, 100.0)
    cyc = cand("cycle:Ace", "cycle", [PlaceTower("MonkeyAce", 120.0, 100.0)], cost=800.0, is_cycle=True)
    hold = ev(HOLD)
    assert inv.check(ctx(rnd=1, recent_sales=[sold]), cyc, evals(hold), hold) is None


def test_b_refuses_a_tier_on_a_tower_the_same_candidate_sells():
    c = ctx([tower(7, "BombTower")], rnd=1)
    bad = cand("sell:7+up:7", "compound", [SellTower(7), UpgradeTower(7, 0)], cost=200.0)
    hold = ev(HOLD)
    r = inv.check(c, bad, evals(hold), hold)
    assert r is not None and r.line == f"inv.b: refused sell:7+up:7: BombTower sold t{TICK} (0 ticks ago < 600)"


# ---- (c) MOAB-class sends within the free cash --------------------------------------------------------------------

def test_c_moab_send_within_free_minus_the_survival_need():
    send = cand("send:1xMOABSpaced1|spaced", "attack", [SendBloons("MOABSpaced1")], cost=1000.0, penalty=200.0)
    hold = ev(HOLD)
    assert inv.check(ctx(rnd=1, free=1500.0), send, evals(hold), hold) is None
    r = inv.check(ctx(rnd=1, free=1100.0), send, evals(hold), hold)
    assert r is not None and r.line == "inv.c: refused send:1xMOABSpaced1|spaced $1000+200 eco > free $1100"
    # the hold fails: the cheapest holder ($500) is reserved first
    bad_hold = ev(HOLD, lost=30)
    up = cand("up:#3.0->1", "tier", [UpgradeTower(3, 0)], cost=500.0)
    r = inv.check(ctx(rnd=1, free=1500.0), send, evals(bad_hold, ev(up, lost=2)), bad_hold)
    assert r is not None and r.line.startswith("inv.c: refused send:1xMOABSpaced1|spaced $1000+200 eco > free $1000")
    # an eco send is not MOAB-class
    eco = cand("send:5xRedGroup1", "eco_send", [SendBloons("RedGroup1")], cost=5000.0)
    assert inv.check(ctx(rnd=1, free=100.0), eco, evals(hold), hold) is None


# ---- (d) powers --------------------------------------------------------------------------------------------------

def test_d_power_refused_when_a_purchase_within_the_pro_threshold_holds():
    thr = inv_threshold(12)
    power = cand("power:Glue", "power", [ActivatePower("TowerPower_Glue")], cost=0.0, power="TowerPower_Glue")
    up = cand("up:#3.0->2", "tier", [UpgradeTower(3, 0)], cost=thr - 1.0)
    hold = ev(HOLD, lost=30)
    es = evals(hold, ev(up, V=0.4, lost=3), ev(power, V=0.9))
    r = inv.check(ctx(rnd=12), power, es, hold)
    assert r is not None and r.rule == "inv.d"
    assert r.line == (f"inv.d: refused power TowerPower_Glue: up:#3.0->2 ${thr - 1.0:.0f} holds within the pro "
                      f"threshold ${thr:.0f}")


def test_d_power_refused_when_its_value_does_not_beat_the_power_free_best():
    thr = inv_threshold(12)
    power = cand("power:Glue", "power", [ActivatePower("TowerPower_Glue")], power="TowerPower_Glue")
    dear = cand("up:#3.0->4", "tier", [UpgradeTower(3, 0)], cost=thr + 5000.0)  # holds, but above the threshold
    hold = ev(HOLD, V=0.6)
    es = evals(hold, ev(dear, V=0.3), ev(power, V=0.5))
    r = inv.check(ctx(rnd=12), power, es, hold)
    assert r is not None and r.line == "inv.d: refused power TowerPower_Glue: V 0.5000 <= 0.6000 (hold)"
    es = evals(hold, ev(dear, V=0.3), ev(power, V=0.7))
    assert inv.check(ctx(rnd=12), power, es, hold) is None


def inv_threshold(rnd):
    from bloonsim.decision.power_use import purchase_threshold

    thr = purchase_threshold(rnd, "p75")
    assert thr is not None
    return float(thr)


# ---- (e) upgrades before new towers -------------------------------------------------------------------------------

def test_e_refused_when_an_upgrade_holds():
    c = ctx([tower(3, "BombTower")], rnd=1)
    new = cand("new:SniperMonkey", "new", [PlaceTower("SniperMonkey", 50.0, 50.0)], cost=350.0)
    up = cand("up:#3.0->1", "tier", [UpgradeTower(3, 0)], cost=250.0)
    hold = ev(HOLD, lost=20)
    r = inv.check(c, new, evals(hold, ev(up, lost=4), ev(new)), hold)
    assert r is not None and r.line == "inv.e: refused new:SniperMonkey $350: up:#3.0->1 holds (4 lives)"
    # the upgrade fails too: the new tower may go
    assert inv.check(c, new, evals(hold, ev(up, lost=40), ev(new)), hold) is None


def test_e_refused_past_the_pro_count():
    assert inv.pro_tower_count(1) == 1 and inv.pro_tower_count(30) == 14 and inv.pro_tower_count(45) == 14
    c = ctx([tower(3, "BombTower"), tower(4, "SpikeFactory", x=20.0), tower(5, "BananaFarm", x=30.0)], rnd=1)
    new = cand("new:SniperMonkey", "new", [PlaceTower("SniperMonkey", 50.0, 50.0)], cost=350.0)
    hold = ev(HOLD, lost=20)
    r = inv.check(c, new, evals(hold, ev(new)), hold)
    assert r is not None and r.line == "inv.e: refused new:SniperMonkey $350: count 2 >= pro p75 1+1 at r1"
    # a compound that sells one of them swaps within the count
    swap = cand("sell:4+new:SniperMonkey", "compound", [SellTower(4), PlaceTower("SniperMonkey", 50.0, 50.0)],
                cost=350.0)
    assert inv.check(c, swap, evals(hold, ev(swap)), hold) is None


# ---- (f) line source ---------------------------------------------------------------------------------------------

def test_f_refuses_every_purchase_off_a_strategy_line():
    c = ctx(rnd=1, line_source="meta")
    new = cand("new:SniperMonkey", "new", [PlaceTower("SniperMonkey", 50.0, 50.0)], cost=350.0)
    tgt = cand("tgt:#3->Strong", "targeting", [SetTargeting(3, "Strong")])
    hold = ev(HOLD)
    r = inv.check(c, new, evals(hold), hold)
    assert r is not None and r.rule == "inv.f" and r.line.startswith("inv.f: refused new:SniperMonkey: line source meta")
    assert inv.check(c, tgt, evals(hold), hold) is None  # no purchase
    for src in ("pro:patch", "pro:_pool", "none"):
        assert inv.check(ctx(rnd=1, line_source=src), new, evals(hold), hold) is None


def test_filter_keeps_the_hold_and_lists_the_refusals():
    c = ctx(rnd=1, line_source="meta")
    new = cand("new:SniperMonkey", "new", [PlaceTower("SniperMonkey", 50.0, 50.0)], cost=350.0)
    hold = ev(HOLD)
    kept, refusals = inv.filter_evaluations(c, [hold, ev(new)], hold)
    assert [e.candidate.label for e in kept] == ["hold"]
    assert [r.rule for r in refusals] == ["inv.f"]


def test_tolerance_from_the_behaviour():
    b = SimpleNamespace(get=lambda key, default=None: {"scan.max_loss": 3}.get(key, default))
    assert inv.tolerance(ctx(behaviour=b)) == 3
    assert inv.tolerance(ctx()) == 10


# ---- tokens ------------------------------------------------------------------------------------------------------

def test_tokens_round_trip_and_a_foreign_action_fails():
    a1, a2 = UpgradeTower(3, 0), PlaceTower("SniperMonkey", 50.0, 50.0)
    tok = inv.make_token(4, "up:#3.0->1", [a1, a2])
    assert len(tok) == 12 and tok == inv.make_token(4, "up:#3.0->1", [a1, a2])
    assert tok != inv.make_token(5, "up:#3.0->1", [a1, a2])
    out = inv.stamp([(0, a1), (48, a2)], tok)
    assert out == (a1, a2)
    assert inv.token_of(a1) == tok and inv.verify(a1, tok) and inv.verify(a2, tok)
    assert not inv.verify(a1, "0" * 12)
    twin = UpgradeTower(3, 0)  # equal by value, not the stamped object
    assert twin == a1 and inv.token_of(twin) is None and not inv.verify(twin, tok)
    inv.clear_tokens()
    assert inv.token_of(a1) is None


def test_is_farm_action():
    towers = {5: tower(5, "BananaFarm"), 6: tower(6, "BombTower")}
    assert inv.is_farm_action(PlaceTower("BananaFarm", 1.0, 1.0), None)
    assert not inv.is_farm_action(PlaceTower("BombTower", 1.0, 1.0), None)
    assert inv.is_farm_action(UpgradeTower(5, 1), None, towers)
    assert not inv.is_farm_action(UpgradeTower(6, 1), None, towers)


@pytest.mark.parametrize("rnd,expect", [(1, 1), (4, 2), (9, 5), (24, 8), (29, 12)])
def test_tower_count_table(rnd, expect):
    assert inv.pro_tower_count(rnd) == expect
