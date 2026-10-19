"""Power scarcity (docs/decision/DESIGN.md "Power scarcity", branch ``dec-powers``; DIAG_BR_2026-10-19 fix 1).

Tower Boost and Red Hot Spikes have 3 uses per match; before this branch the reaction policy spent them on the
opponent's eco send streams in rounds 2-14. Checked:

* the trigger's power gate: an armed set's non-power reactions go out on the arming's trigger, its powers wait for
  the judged rush (a wave of a rush class, or the window's plain price at the power threshold); waiting powers do not
  keep the response (the eco pause) open; a power condition alone triggers too; an ungated trigger fires everything;
* ``rush_classes``: MOAB-class bloons first, else the bloon type carrying most of the plan's RBE;
* the catalogue: the scarcity price puts every power behind the targeting / ability / buy reactions, and before the
  reserve round the last ``reserve_uses`` uses are flagged ``reserved``; ``reaction_sets(power_last=True)`` tries
  every set without a power use (except selling the eco) first;
* the finder offers a reserved power use only against a lethal plan (the no-reaction fork dies), not against one
  merely over the tolerance (B3 boost board: 16 x PinkGroup1 boosted, held only with Tower Boost);
* the policy parameters come from ``bounds.json`` ``power_policy`` through ``ReactionConfig.from_script``.
"""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from bloonsim.decision.reactions import (Reaction, ReactionConfig, ReactionPolicy, ReactionView, make_trigger,
                                         power_policy, reaction_catalogue, rush_classes)

pytestmark = pytest.mark.needs_game_data

ME = 1
PERIOD = 6


def _acts():
    from bloonsim.match.actions import ActivatePower, SetTargeting

    boost_act = ActivatePower("TowerPower_Boost")
    tgt_act = SetTargeting(1, "Strong")
    boost = Reaction("Boost", "power", (boost_act,), 45.0, power="TowerPower_Boost")
    tgt = Reaction("target:Strong", "target", (tgt_act,), 1.0)
    return boost, boost_act, tgt, tgt_act


def test_power_gate_policy(gd):
    boost, boost_act, tgt, tgt_act = _acts()
    cfg = ReactionConfig(min_rbe=60.0, delay_ticks=0, on_leak=False, window_s=8.0)
    prices = {"GreenGroup1": 60.0, "MOABSpaced1": 1500.0, "ZebraSpaced1": 125.0}
    trig = replace(make_trigger("class", 60.0, classes={"Zebra", "MOAB"}), power_price=1000.0,
                   power_classes=frozenset({"MOAB"}), prices=prices)
    assert trig.powers_gated and "powers:price>=1000,class:MOAB" in trig.describe()
    pol = ReactionPolicy(gd, ME, cfg)
    pol.arm((tgt, boost), 0, trig)
    # an eco wave over the RBE gate: the targeting change goes out, Tower Boost waits for the rush
    assert pol.decide(ReactionView(6, 150, started=(110,), names=("GreenGroup1",))) == [tgt_act]
    assert pol.power_wait == (boost,) and not pol.idle
    assert pol.decide(ReactionView(12, 150, results=((tgt_act, True, None),))) == []
    # waiting powers keep the policy deciding (not idle) but do not hold the response (eco pause) open
    assert pol.responding_at(12) and not pol.responding_at(6 + 9 * 60)
    # more eco and the rush's lead Zebra (a plan class, not its rush class, $125 < 1000): still waiting
    assert pol.decide(ReactionView(60, 150, started=(110,), names=("GreenGroup1",))) == []
    assert pol.decide(ReactionView(120, 150, started=(47,), names=("ZebraSpaced1",))) == []
    # the MOAB: Tower Boost on its first decision
    assert pol.decide(ReactionView(720, 150, started=(616,), names=("MOABSpaced1",))) == [boost_act]
    assert pol.power_wait == () and "Boost" in pol.fired_keys
    assert any(e.what.startswith("powers Boost on power class=MOAB") for e in pol.log), [e.what for e in pol.log]
    # the price route: eco waves summing to the power price fire the powers (no class needed)
    pol = ReactionPolicy(gd, ME, cfg)
    pol.arm((boost,), 0, replace(trig, power_classes=frozenset(), power_price=150.0))
    assert pol.decide(ReactionView(6, 150, started=(110,), names=("GreenGroup1",))) == []  # $60 < 150
    assert pol.decide(ReactionView(12, 150, started=(110,), names=("GreenGroup1",))) == []  # $120 < 150
    assert pol.decide(ReactionView(18, 150, started=(110,), names=("GreenGroup1",))) == [boost_act]  # $180
    # a power condition alone triggers (the class / RBE conditions of the main trigger unmet)
    pol = ReactionPolicy(gd, ME, cfg)
    pol.arm((boost,), 0, replace(make_trigger("rbe", 1e6), power_classes=frozenset({"MOAB"}), prices=prices))
    assert pol.decide(ReactionView(6, 150, started=(616,), names=("MOABSpaced1",))) == [boost_act]
    # an ungated trigger (the rules before this branch): everything on the trigger
    pol = ReactionPolicy(gd, ME, cfg)
    pol.arm((tgt, boost), 0, make_trigger("class", 60.0, classes={"Zebra"}))
    assert pol.decide(ReactionView(6, 150, started=(110,), names=("GreenGroup1",))) == [tgt_act, boost_act]
    # a fork copy carries the waiting powers
    pol = ReactionPolicy(gd, ME, cfg)
    pol.arm((tgt, boost), 0, trig)
    pol.decide(ReactionView(6, 150, started=(110,), names=("GreenGroup1",)))
    cp = pol.fork_copy()
    assert cp.power_wait == (boost,)
    assert cp.decide(ReactionView(12, 150, started=(616,), names=("MOABSpaced1",))) == [boost_act]
    assert pol.power_wait == (boost,)  # the original is untouched


def test_rush_classes(gd):
    from bloonsim.analysis._core import SendOrder

    def plan(*sends):
        return SimpleNamespace(sends=tuple(SendOrder(b, False, False) for b in sends))

    assert rush_classes(gd, plan("ZebraSpaced1", "MOABSpaced1")) == frozenset({"MOAB"})
    assert rush_classes(gd, plan(*["LeadSpaced1"] * 40)) == frozenset({"Lead"})
    assert rush_classes(gd, plan("BFBSpaced1", "MOABSpaced1", "RedGroup1")) == frozenset({"BFB", "MOAB"})
    assert rush_classes(gd, plan()) == frozenset()


def _board(gd, boost_left=3, rhs_left=None):
    import test_vulnfinder as tv
    from bloonsim.match.snapshot import clone_state

    ms = clone_state(tv.board(gd, "base"), drop_events=True)
    for t in ms.players[ME].powers:
        if t.power == "TowerPower_Boost":
            t.uses = t.max_uses - boost_left
        elif t.power == "TrackPower_RedHotSpikes" and rhs_left is not None:
            t.uses = t.max_uses - rhs_left
    return ms


def test_catalogue_reserve_and_scarcity_order(gd):
    from bloonsim.decision.vulnfinder import reaction_sets

    ms = _board(gd, boost_left=3, rhs_left=2)
    assert int(ms.round.current) < 17
    plain = {r.key: r for r in reaction_catalogue(ms, gd, ME, ReactionConfig())}
    cfg = ReactionConfig(power_scarcity=35.0, reserve_round=17, reserve_uses=2)
    cat = reaction_catalogue(ms, gd, ME, cfg)
    by = {r.key: r for r in cat}
    assert by["Boost"].price == plain["Boost"].price + 35.0 and not by["Boost"].reserved  # 3 uses left
    assert by["RedHotSpikes"].reserved and "reserved" in by["RedHotSpikes"].note  # 2 left before round 17
    assert not any(r.reserved for r in plain.values())
    assert [r.price for r in cat] == sorted(r.price for r in cat)
    first_power = min(i for i, r in enumerate(cat) if r.kind == "power")
    assert all(r.kind in ("target", "ability", "buy") for r in cat[:first_power])
    # from the reserve round on nothing is reserved
    ms2 = _board(gd, boost_left=3, rhs_left=2)
    late = reaction_catalogue(ms2, gd, ME, replace(cfg, reserve_round=int(ms2.round.current)))
    assert not any(r.reserved for r in late)
    sets, joint, rescue = reaction_sets(cat, 3, power_last=True)
    kinds = [any(r.kind == "power" for r in s) or any(r.kind == "sell_buy" for r in s) for s in sets]
    assert kinds == sorted(kinds), [[r.key for r in s] for s in sets]  # every cheap set before any power set


def test_reserved_power_only_against_lethal_plan(gd):
    """16 x PinkGroup1 boosted breaks the round-10 board unless Tower Boost goes out (B3). With two Tower Boost
    uses left before round 17 the use is reserved: not armed for a plan merely over the tolerance, armed when the
    plan kills us (here: one life left)."""
    import test_vulnfinder as tv
    from bloonsim.decision.vulnfinder import VulnBudget, find_vulnerabilities

    ms = _board(gd, boost_left=2, rhs_left=0)
    plan, _ = tv.plan_named(gd, ms, 1500.0, "16xPinkGroup1|allout|boost:first")
    kw = dict(gd=gd, opp_cash=1500.0, tolerance=0, next_decision=ms.tick, period=PERIOD, gate_frac=0.0)
    bud = VulnBudget(max_forks=40, max_ticks=None, baseline=False)
    base = ReactionConfig(min_rbe=60.0, delay_ticks=0, power_scarcity=35.0, reserve_round=17)
    free = find_vulnerabilities(ms, ME, [plan], ReactionPolicy(gd, ME, replace(base, reserve_uses=1)), bud, **kw)
    assert "Boost" in free.armed_key and free.vulns[0].held, free.as_dict()
    kept = find_vulnerabilities(ms, ME, [plan], ReactionPolicy(gd, ME, replace(base, reserve_uses=2)), bud, **kw)
    assert "Boost[reserved]" in kept.catalogue, kept.catalogue
    v = kept.vulns[0]
    assert v.base is not None and v.base.verdict == "broken" and "lethal check" in v.base.note, v.as_dict()
    assert "Boost" not in kept.armed_key and not v.held, kept.as_dict()
    assert not any("Boost" in t["set"] for t in kept.trace), [t["set"] for t in kept.trace]
    # lethal: one life left, the no-reaction fork dies; the reserved use is offered and armed
    ms1 = _board(gd, boost_left=2, rhs_left=0)
    ms1.players[ME].lives = 1
    leth = find_vulnerabilities(ms1, ME, [plan], ReactionPolicy(gd, ME, replace(base, reserve_uses=2)), bud, **kw)
    v1 = leth.vulns[0]
    assert v1.base is not None and v1.base.verdict == "dead", v1.as_dict()
    assert "Boost" in leth.armed_key and v1.held, leth.as_dict()


def test_power_policy_from_bounds(gd):
    from bloonsim.decision.arena import strategy_config

    pp = power_policy()
    assert pp["power_gate"] is True and pp["reserve_round"] == 17 and pp["reserve_uses"] == 2
    assert pp["power_scarcity"] > 0 and 0 < pp["power_price_frac"] <= 1
    rc = ReactionConfig.from_script(strategy_config("meta"), live_policy=True)
    assert rc.power_gate and rc.reserve_round == 17 and rc.reserve_uses == 2 and rc.reserves
    assert not ReactionConfig().power_gate and ReactionConfig().power_scarcity == 0.0  # bare config: rules off
    off = ReactionConfig.from_script(strategy_config("meta"))  # the planner's judge: rules off
    assert not off.power_gate and off.reserve_round == 0 and off.power_scarcity == 0.0 and off.reserves
    assert not ReactionConfig.from_script(strategy_config("meta"), live_policy=True, power_gate=False).power_gate
