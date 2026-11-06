"""The v2 planner's candidate generator (``bloonsim/decision/plan/candidates.py``; spec
docs/decision/OVERHAUL_V2_SPEC_2026-11-05.md §3, §6).

Real positions (git-ignored sessions, skipped when absent): m21 t26570 (r22, 2xBFBGroup1 on our field, the bot's
event think said "no fix" and 141 lives were lost) must list the farm-funded Dragon's Breath compounds; m19 t8704
(r7, the bot sold Chipper #492 for a new Ace over ``up:Bloonc#534 0->10`` + targeting) must list the Chipper tier,
a targeting row for #684 and a new Ace row (invariant (e) refuses that one later, not the generator). A synthetic
round-1 empty board lists the opening set. Pure tests pin the sale-set builder S(P).
"""

from __future__ import annotations

import pytest

from bloonsim.decision.plan import candidates as C
from bloonsim.decision.plan.types import KINDS, PlanContext
from tests.decision._live_positions import position, requires


def _ctx(pos) -> PlanContext:
    o = pos.obs()
    cash = float(o.me.cash)
    return PlanContext(state=pos.state, obs=o, me=pos.player, gd=pos.gd, tick=int(o.tick), round=int(o.round),
                       cash=cash, free=cash, income=float(o.me.income or 0.0),
                       loadout=tuple(o.me.loadout_towers or ()), map_name=pos.state.config.map_name,
                       side=pos.state.sides[pos.player].map_side)


def _all_affordable(ctx: PlanContext, cands) -> None:
    env = C.make_env(ctx)
    bad = [c.label for c in cands if not C.affordable(env, c)]
    assert not bad, bad


def _apprentice_db(ctx: PlanContext, c) -> set[int]:
    """The Apprentice ids ``c`` tiers to path index 1 tier 3 (Dragon's Breath, ``MonkeyApprentice`` upgrade_prices
    [1][2] = $2,600)."""
    towers = ctx.state.sides[ctx.me].towers
    n: dict[int, int] = {}
    for _o, a in c.actions:
        if type(a).__name__ == "UpgradeTower" and int(a.path) == 1:
            n[int(a.tower_id)] = n.get(int(a.tower_id), 0) + 1
    out = set()
    for tid, k in n.items():
        t = towers.get(tid)
        if t is not None and t.type_name == "MonkeyApprentice" and t.upgrade_seq.count(1) + k == 3:
            out.add(tid)
    return out


def _farms_sold(ctx: PlanContext, c) -> int:
    towers = ctx.state.sides[ctx.me].towers
    return sum(1 for t in c.sold_ids if towers[t].type_name == "BananaFarm")


@requires("m21:t26570")
def test_m21_t26570_dragons_breath_compounds():
    """The real board: #140 already stands at 2-3 (its Dragon's Breath is bought); #523 / #1286 / #1741 are 2-1
    (2-3 = $500 + $2,600); farms 2-0 sell at $2,400 (engine.towers.sell_value), cash $1,798. Both DB compounds of the
    spec's acceptance row are listed and survive the pruning."""
    pos = position("m21:t26570")
    ctx = _ctx(pos)
    cands = C.generate(ctx, hold_fails=True)
    assert cands[0].label == "hold"
    _all_affordable(ctx, cands)
    one = [c for c in cands if c.kind == "compound" and _farms_sold(ctx, c) >= 1 and len(_apprentice_db(ctx, c)) == 1
           and len(c.sold_ids) == _farms_sold(ctx, c)]
    two = [c for c in cands if c.kind == "compound" and _farms_sold(ctx, c) >= 2 and len(_apprentice_db(ctx, c)) == 2]
    assert one and two
    assert any(len(c.sold_ids) > len(o.sold_ids) for c in two for o in one)
    # no compound sells a tower it tiers; every sale lands before the purchases
    for c in cands:
        if c.kind == "compound":
            assert not set(c.sold_ids) & set(c.upgraded_ids), c.label
            first_buy = min((o for o, a in c.actions if type(a).__name__ != "SellTower"), default=0)
            assert all(o <= first_buy for o, a in c.actions if type(a).__name__ == "SellTower"), c.label
    kept = C.prune(cands, ctx, hold_fails=True)
    assert len(kept) <= C.CAP
    assert kept[0].label == "hold"
    _all_affordable(ctx, kept)
    labels = {c.label for c in kept}
    assert {c.label for c in one} & labels and {c.label for c in two} & labels
    assert [k for k in KINDS if any(c.kind == k for c in kept)] == [k for k in KINDS if any(c.kind == k for c in cands)]
    sig = C.signature(ctx)
    assert sig[:6] == (22, sig[1], 215.0, 124, sig[4], pytest.approx(1798.0, abs=0.01)) and sig[6] == 141


@requires("m19:t8704")
def test_m19_t8704_tier_targeting_and_new_ace():
    pos = position("m19:t8704")
    ctx = _ctx(pos)
    cands = C.generate(ctx, hold_fails=True)
    _all_affordable(ctx, cands)
    labels = [c.label for c in cands]
    up = [c for c in cands if c.kind == "tier" and len(c.actions) == 1 and c.upgraded_ids == (534,)
          and int(c.actions[0][1].path) == 0]
    assert up and up[0].cost == 250.0 and up[0].actions[0][0] == 0, labels
    tgt = [c for c in cands if c.kind == "targeting" and int(c.actions[0][1].tower_id) == 684]
    assert tgt, labels
    assert sum(1 for c in cands if c.kind == "targeting") <= C.MAX_TARGETING
    assert any("MonkeyAce" in c.new_types for c in cands), labels
    # the e10_match19 t2686 rule: no sale funds a placement of the sold type (the cycle is exempt)
    towers = ctx.state.sides[ctx.me].towers
    for c in cands:
        if not c.is_cycle:
            assert not ({towers[t].type_name for t in c.sold_ids} & set(c.new_types)), c.label
    # the spec row's pair: up:Bloonc#534 0->10 + a targeting change of #684, in one tier candidate
    pair = [c for c in cands if c.kind == "tier" and c.upgraded_ids == (534,) and len(c.actions) == 2
            and type(c.actions[1][1]).__name__ == "SetTargeting" and int(c.actions[1][1].tower_id) == 684]
    assert pair and pair[0].cost == 250.0, labels
    assert sum(1 for c in cands if c.origin == "path_chains+targeting") <= C.TIER_TGT_MAX
    kept = C.prune(cands, ctx, hold_fails=True)
    assert len(kept) <= C.CAP and kept[0].label == "hold"
    assert pair[0].label in {c.label for c in kept}
    assert sum(1 for c in kept if c.kind == "targeting") == sum(1 for c in cands if c.kind == "targeting")
    hold_ok = C.prune(C.generate(ctx, hold_fails=False), ctx, hold_fails=False)
    assert not any(c.kind == "compound" for c in hold_ok)
    assert not any(c.kind == "targeting" for c in hold_ok)  # dominated by hold when the hold holds
    assert isinstance(hash(C.signature(ctx)), int)


def _empty_round1(gd, cash: float):
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.observation import build_observation
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    us = ("BananaFarm", "Bloonchipper", "MonkeyAce")  # plans/pro/park/BananaFarm+Bloonchipper+MonkeyAce.json
    cfg = MatchConfig(map_name="park", loadouts=(Loadout(us), Loadout(("BananaFarm", "Bloonchipper", "MonkeyAce"))),
                      seed=1)
    sc = Scenario(config=cfg, round=1, time_into_round=0.0,
                  players=(PlayerSpec(cash=cash, income=250.0, lives=150), PlayerSpec(cash=cash, income=250.0,
                                                                                     lives=150)),
                  natural_waves="none")
    ms = build_state(sc, gd)
    obs = build_observation(ms, gd, 0, ms.config.visibility[0], ms.tick)
    return PlanContext(state=ms, obs=obs, me=0, gd=gd, tick=int(ms.tick), round=1, cash=cash, free=cash,
                       income=250.0, loadout=us, map_name="park", side=ms.sides[0].map_side)


def test_round1_opening_set(gd):
    ctx = _empty_round1(gd, 1200.0)
    cands = C.generate(ctx)
    opening = [c for c in cands if c.origin == "opening"]
    placed = [c.actions[0][1].tower for c in opening]
    assert sorted(placed) == ["BananaFarm", "Bloonchipper", "MonkeyAce"]
    assert all(len(c.actions) == 1 and type(c.actions[0][1]).__name__ == "PlaceTower" for c in opening)
    assert all(c.kind == "economy" for c in opening)
    assert [c.new_types for c in opening if c.actions[0][1].tower == "BananaFarm"] == [()]
    _all_affordable(ctx, cands)


# ------------------------------------------------------------------------------------------------------------------
# the sale-set builder (pure)
# ------------------------------------------------------------------------------------------------------------------

R = C.SaleRow
ROWS = [R(1, "BananaFarm", 2, 880.0, True), R(2, "BananaFarm", 3, 1500.0, True), R(3, "Bloonchipper", 1, 300.0, False),
        R(4, "MonkeyApprentice", 3, 1720.0, False), R(5, "MonkeyApprentice", 5, 4200.0, False),
        R(6, "BananaFarm", 2, 900.0, True)]


def test_sale_order_farms_first_and_last():
    assert [r.tid for r in C.sale_order(ROWS, farms_first=True)] == [1, 6, 2, 3, 4, 5]
    assert [r.tid for r in C.sale_order(ROWS, farms_first=False)] == [3, 4, 5, 1, 6, 2]


def test_sale_set_stops_when_covered_and_caps_at_four():
    assert [r.tid for r in C.sale_set(ROWS, 1500.0, farms_first=True)] == [1, 6]
    assert [r.tid for r in C.sale_set(ROWS, 300.0, farms_first=False)] == [3]
    assert C.sale_set(ROWS, 0.0, farms_first=True) == ()
    # 1, 6, 2, 3 = $3,580 within 4 sales; $3,600 needs a fifth: none
    assert [r.tid for r in C.sale_set(ROWS, 3580.0, farms_first=True)] == [1, 6, 2, 3]
    assert C.sale_set(ROWS, 3600.0, farms_first=True) is None
    assert C.sale_set(ROWS, 3600.0, farms_first=True, max_sales=5) is not None


def test_allowed_sales_same_type_and_tiered_rule():
    rows = C.allowed_sales(ROWS, tiered=[4], placed=["Bloonchipper"])
    assert [r.tid for r in rows] == [1, 2, 5, 6]
    assert [r.tid for r in C.dearest_sale(rows, 4000.0)] == [5]
    assert C.dearest_sale(rows, 5000.0) is None
    assert C.allowed_sales([R(9, "BananaFarm", 0, 0.0, True)]) == []
