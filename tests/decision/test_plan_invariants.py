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
        behaviour=None, rush=False, farm=True, scan_forecast=None):
    towers = list(towers)
    if farm and not any(t.type_name in ("BananaFarm", "MonkeyBank") for t in towers):
        towers.append(tower(99, "BananaFarm", x=200.0, y=300.0))  # the r1 farm floor (a) stands
    side = SimpleNamespace(towers={t.id: t for t in towers})
    if rush:  # a wave of his queued toward our field (opponent_branches.his_rush_on_our_field)
        side.spawner = SimpleNamespace(send_queue=[SimpleNamespace(remaining_count=6, sender=1)], natural_waves=[])
    state = SimpleNamespace(sides=[side, SimpleNamespace(towers={})])
    obs = SimpleNamespace(me=SimpleNamespace(lives=LIVES))
    return PlanContext(state=state, obs=obs, me=0, gd=None, tick=TICK, round=rnd, cash=free, free=free,
                       income=500.0, behaviour=behaviour, line_source=line_source,
                       recent_sales=tuple(recent_sales), scan_trusted=scan_trusted, scan_forecast=scan_forecast)


def cand(label, kind, actions=(), cost=0.0, **kw):
    acts = tuple((0, a) for a in actions)
    nt = tuple(str(a.tower) for a in actions if isinstance(a, PlaceTower) and a.tower not in ("BananaFarm", "MonkeyBank"))
    kw.setdefault("new_types", nt)
    kw.setdefault("sold_ids", tuple(a.tower_id for a in actions if isinstance(a, SellTower)))
    kw.setdefault("upgraded_ids", tuple(a.tower_id for a in actions if isinstance(a, UpgradeTower)))
    return Candidate(label=label, kind=kind, actions=acts, cost=cost, **kw)


def ev(c, *, V=0.5, lost=0, dead=False, rush_lost=None, rush_dead=False, none=True):
    """One ``none`` (real-field) outcome losing ``lost``; ``rush_lost`` / ``rush_dead`` add his hypothetical rush
    branch (it enters the worst case only); ``none=False`` drops the real-field outcome."""
    his = SideRead(lives=LIVES, cash=0.0, income=0.0)
    outs = []
    if none:
        ours = SideRead(lives=LIVES - lost, cash=0.0, income=0.0, dead=dead)
        outs.append(BranchOutcome(branch=Branch(key="none", weight=1.0), ours=ours, his=his, end_tick=TICK + 720,
                                  ticks=720))
    dead_b = ["none"] if dead and none else []
    worst = lost if none else 0
    if rush_lost is not None or rush_dead:
        rl = LIVES if rush_dead else int(rush_lost)
        ours = SideRead(lives=LIVES - rl, cash=0.0, income=0.0, dead=rush_dead)
        outs.append(BranchOutcome(branch=Branch(key="rush", weight=0.0), ours=ours, his=his, end_tick=TICK + 720,
                                  ticks=720))
        worst = max(worst, rl)
        if rush_dead:
            dead_b.append("rush")
    return Evaluation(candidate=c, outcomes=tuple(outs), V=0.0 if dead_b else V, logit=0.0, lives_worst=LIVES - worst,
                      lives_lost_worst=worst, dead_branches=tuple(dead_b), his_lives_ev=float(LIVES),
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


def test_a_escape_reads_the_real_field_outcome_only():
    """m21 replay r2: his hypothetical rush branch (worst case) opened the escape; only the ``none`` outcome may."""
    new = cand("new:SniperMonkey", "new", [PlaceTower("SniperMonkey", 50.0, 50.0)], cost=350.0)
    c = ctx([tower(1, "BananaFarm")])
    hyp = ev(HOLD, lost=0, rush_lost=40)
    r = inv.check(c, new, evals(hyp), hyp)
    assert r is not None and r.rule == "inv.a" and r.line.endswith("hold loses 0 <= 10")
    real = ev(HOLD, lost=25, rush_lost=40)
    assert inv.check(c, new, evals(real), real) is None
    no_none = ev(HOLD, none=False, rush_lost=40)
    r = inv.check(c, new, evals(no_none), no_none)
    assert r is not None and r.rule == "inv.a" and "(no real-field hold)" in r.line


def test_a_farm_floor_from_round_1():
    assert inv.farm_curve_p50(1)[0] == 0.0
    new = cand("new:SniperMonkey", "new", [PlaceTower("SniperMonkey", 50.0, 50.0)], cost=350.0)
    hold = ev(HOLD)
    r = inv.check(ctx(rnd=1, farm=False), new, evals(hold), hold)
    assert r is not None and r.line == ("inv.a: refused new:SniperMonkey $350: farms 0/0 below pro p50 0 (floor 1)/0 "
                                        "at r1, hold loses 0 <= 10")
    assert inv.check(ctx(rnd=1), new, evals(hold), hold) is None  # the first farm stands
    farm_and_tower = cand("farm:place+new:SniperMonkey", "compound",
                          [PlaceTower("BananaFarm", 10.0, 10.0), PlaceTower("SniperMonkey", 50.0, 50.0)], cost=600.0)
    assert inv.check(ctx(rnd=1, farm=False), farm_and_tower, evals(hold), hold) is None


def test_a_counts_the_candidates_own_farm_first():
    farms = [tower(1, "BananaFarm", seq=(0, 0)), tower(2, "BananaFarm", x=10.0)]  # 2 farms, tiers 3 + 1 = 4
    new = cand("new:SniperMonkey", "new", [PlaceTower("SniperMonkey", 50.0, 50.0)], cost=350.0)
    hold = ev(HOLD)
    assert inv.check(ctx(farms), new, evals(hold), hold) is None
    sell_farm = cand("sell:2+new:SniperMonkey", "compound", [SellTower(2), PlaceTower("SniperMonkey", 50.0, 50.0)],
                     cost=350.0)
    r = inv.check(ctx(farms, rush=True), sell_farm, evals(hold), hold)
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
    c = ctx([tower(7, "BombTower")], rnd=1, rush=True)
    bad = cand("sell:7+up:7", "compound", [SellTower(7), UpgradeTower(7, 0)], cost=200.0)
    hold = ev(HOLD)
    r = inv.check(c, bad, evals(hold), hold)
    assert r is not None and r.line == f"inv.b: refused sell:7+up:7: BombTower sold t{TICK} (0 ticks ago < 600)"


# ---- (c) MOAB-class sends within the free cash --------------------------------------------------------------------

def test_c_moab_send_within_free_minus_the_survival_need():
    send = cand("send:1xMOABSpaced1|spaced", "attack", [SendBloons("MOABSpaced1")], cost=1000.0, penalty=200.0)
    hold = ev(HOLD)
    assert inv.check(ctx(rnd=1, free=1500.0), send, evals(hold), hold) is None
    # the price alone counts (V prices the penalty): $1,000 + $200 penalty within $1,100 free goes
    assert inv.check(ctx(rnd=1, free=1100.0), send, evals(hold), hold) is None
    r = inv.check(ctx(rnd=1, free=900.0), send, evals(hold), hold)
    assert r is not None and r.line == "inv.c: refused send:1xMOABSpaced1|spaced $1000+200 eco > free $900"
    # the hold fails: the cheapest holder ($500) is reserved first
    bad_hold = ev(HOLD, lost=30)
    up = cand("up:#3.0->1", "tier", [UpgradeTower(3, 0)], cost=500.0)
    assert inv.check(ctx(rnd=1, free=1500.0), send, evals(bad_hold, ev(up, lost=2)), bad_hold) is None
    r = inv.check(ctx(rnd=1, free=1400.0), send, evals(bad_hold, ev(up, lost=2)), bad_hold)
    assert r is not None and r.line.startswith("inv.c: refused send:1xMOABSpaced1|spaced $1000+200 eco > free $900")


def test_c_m15_r26_robust_zomg_goes():
    """m15 r26: the robust ZOMG $9,000 with a $14,539 send penalty against $14,264 free was refused when (c)
    counted the penalty; the price alone fits."""
    send = cand("send:1xZOMGSpaced1|spaced", "attack", [SendBloons("ZOMGSpaced1")], cost=9000.0, penalty=14539.0)
    hold = ev(HOLD)
    assert inv.check(ctx(rnd=26, free=14264.0), send, evals(hold), hold) is None


# ---- (g) sell only when a rush is on the field ---------------------------------------------------------------------

def test_g_refuses_a_sale_with_no_rush_on_our_field():
    c = ctx([tower(4, "SpikeFactory"), tower(3, "BombTower", x=20.0)], rnd=1)
    sell = cand("sell:4+up:#3.0->1", "compound", [SellTower(4), UpgradeTower(3, 0)], cost=250.0)
    hold = ev(HOLD, lost=6)  # within the tolerance (10): the field holds, no sale
    r = inv.check(c, sell, evals(hold), hold)
    assert r is not None and r.rule == "inv.g"
    assert r.line == "inv.g: refused sell:4+up:#3.0->1: sells 4 with no rush on our field (hold loses 6)"
    # a rush of his queued toward us: the sale may go
    c_rush = ctx([tower(4, "SpikeFactory"), tower(3, "BombTower", x=20.0)], rnd=1, rush=True)
    assert inv.check(c_rush, sell, evals(hold), hold) is None


def test_g_opens_on_a_lethal_real_field_whatever_the_bloonset():
    """Live arena_20261106T040549Z t1743: his RedGroup1 eco stream on our field, the scan forecast 43 of 143 lives
    lost, every defending sale refused "no rush on our field". A real field losing more than the tolerance opens
    (g); the untrusted forecast does not; the scan's forecast stands in for an errored hold."""
    towers = [tower(4, "SpikeFactory"), tower(3, "BombTower", x=20.0)]
    sell = cand("sell:4+up:#3.0->1", "compound", [SellTower(4), UpgradeTower(3, 0)], cost=250.0)
    leak = ev(HOLD, lost=12)
    assert inv.check(ctx(towers, rnd=1), sell, evals(leak), leak) is None
    r = inv.check(ctx(towers, rnd=1, scan_trusted=False), sell, evals(leak), leak)
    assert r is not None and r.rule == "inv.g"
    # no real-field hold outcome (its forks errored): the scan's forecast decides
    blind = ev(HOLD, none=False)
    assert inv.check(ctx(towers, rnd=1, scan_forecast=(43, 143, False)), sell, evals(blind), blind) is None
    r = inv.check(ctx(towers, rnd=1, scan_forecast=(4, 143, False)), sell, evals(blind), blind)
    assert r is not None and r.rule == "inv.g"


def test_g_exemptions_dead_hold_cycle_and_farm_sell_fund():
    towers = [tower(4, "SpikeFactory"), tower(5, "BananaFarm", x=30.0), tower(6, "BananaFarm", x=60.0, seq=(1,))]
    sell = cand("sell:4+up:#3.0->1", "compound", [SellTower(4), UpgradeTower(3, 0)], cost=250.0)
    dead = ev(HOLD, lost=LIVES, dead=True)
    assert inv.check(ctx(towers, rnd=1), sell, evals(dead), dead) is None
    r = inv.check(ctx(towers, rnd=1, scan_trusted=False), sell, evals(dead), dead)
    assert r is not None and r.line.endswith("(hold loses dead)")
    # dead only in his hypothetical rush branch: no escape (the m21 r2 farm sale)
    hyp = ev(HOLD, lost=0, rush_dead=True)
    r = inv.check(ctx(towers, rnd=1), sell, evals(hyp), hyp)
    assert r is not None and r.rule == "inv.g" and r.line.endswith("(hold loses 0)")
    hold = ev(HOLD)
    cyc = cand("cycle:Spike", "cycle", [SellTower(4), PlaceTower("SpikeFactory", 60.0, 100.0)], is_cycle=True)
    assert inv.check(ctx(towers, rnd=1), cyc, evals(hold), hold) is None
    fund = cand("farm:up:6:0", "economy", [SellTower(5), UpgradeTower(6, 0)], cost=300.0)
    assert inv.check(ctx(towers, rnd=1), fund, evals(hold), hold) is None
    # an economy move selling a non-farm is not a sell_fund move
    bad = cand("farm:up:6:0", "economy", [SellTower(4), UpgradeTower(6, 0)], cost=300.0)
    r = inv.check(ctx(towers, rnd=1), bad, evals(hold), hold)
    assert r is not None and r.rule == "inv.g"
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


def test_d_counts_only_allowed_candidates_as_the_cheaper_holder():
    """Live arena_20261106T040549Z t1743: inv.d refused both powers for "sell:66+new:Apprentice holds", a candidate
    inv.g had already refused. A refused candidate is never the reason to refuse another."""
    thr = inv_threshold(12)
    towers = [tower(4, "SpikeFactory"), tower(3, "BombTower", x=20.0)]
    power = cand("power:Glue", "power", [ActivatePower("TowerPower_Glue")], cost=0.0, power="TowerPower_Glue")
    seller = cand("sell:4+up:#3.0->2", "compound", [SellTower(4), UpgradeTower(3, 0)], cost=thr - 1.0)
    hold = ev(HOLD, lost=6)  # within the tolerance: inv.g refuses the sale
    es = [hold, ev(seller, V=0.4, lost=3), ev(power, V=0.9)]
    kept, refusals = inv.filter_evaluations(ctx(towers, rnd=12), es, hold)
    assert [r.rule for r in refusals] == ["inv.g"] and refusals[0].label == seller.label
    assert [e.candidate.label for e in kept] == ["hold", "power:Glue"]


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
    c_rush = ctx([tower(3, "BombTower"), tower(4, "SpikeFactory", x=20.0), tower(5, "BananaFarm", x=30.0)], rnd=1,
                 rush=True)
    assert inv.check(c_rush, swap, evals(hold, ev(swap)), hold) is None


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
