"""Verdicts robust to what the opponent controls (branch ``dec-robust``; DESIGN.md "Start offsets", "Defender model").

Threat side (``vulnfinder``): the opponent chooses when a rush starts, so a hold must hold at every start offset
(``SearchConfig.threat_start_offsets``, default 0 / 6 / 18 / 36 ticks):

* the offset rule: offset 0 holds, offset 18 breaks -> the report is unsafe, the plan's outcome is the offset-18 run;
  the offset-0 fork is still the played match (B3);
* complete semantics: offsets the budget leaves unforked make the plan unjudged (``[offsets]``, status unresolved);
* the budget rule: a plan broken at offset 0 gets no offset fork;
* determinism across 0 / 2 workers.

Kill side (``killfinder``): the defender's model (income with placements, lookahead), the fastest-delay rule (the
dataset's p10 reaction delay, reported in the verdict record), determinism across 0 / 2 workers.
"""

from __future__ import annotations

import pytest

from bloonsim.decision.vulnfinder import (DEFAULT_START_OFFSETS, VulnBudget, find_vulnerabilities, parse_offsets,
                                          shift_plan)

from tests.decision import test_vulnfinder as tv

pytestmark = pytest.mark.needs_game_data

ME = tv.ME
#: the SearchPlayer's offsets (``SearchConfig.threat_start_offsets``); ``find_vulnerabilities`` defaults to (0,)
OFFS = DEFAULT_START_OFFSETS


def test_defaults():
    from bloonsim.decision.config import SearchConfig

    assert parse_offsets(SearchConfig().threat_start_offsets) == OFFS == (0, 6, 18, 36)
    assert SearchConfig().kill_defender_forks == 3 and SearchConfig().kill_defender_delay_q == 0.1


def _strip(d):
    if isinstance(d, dict):
        return {k: _strip(v) for k, v in d.items() if k != "wall_s"}
    if isinstance(d, list):
        return [_strip(x) for x in d]
    return d


# ------------------------------------------------------------------------------------------------------------------
# start offsets (threat side)
# ------------------------------------------------------------------------------------------------------------------

def test_parse_and_shift(gd):
    assert parse_offsets("0,6,18,36") == (0, 6, 18, 36)
    assert parse_offsets("18;6") == (0, 6, 18)  # 0 always in, sorted
    assert parse_offsets((36, 36, 0)) == (0, 36)
    ms = tv.board(gd, "rhs")
    plan, _ = tv.plan_named(gd, ms, 1100.0, "6xWhiteSpaced1+r|allout")
    s = shift_plan(plan, 18)
    assert s.key == plan.key and s.cost == plan.cost
    assert s.purchase_ticks == tuple(t + 18 for t in plan.purchase_ticks)
    assert s.first_spawn_tick == plan.first_spawn_tick + 18 and s.wave_pops == tuple(t + 18 for t in plan.wave_pops)
    assert shift_plan(plan, 0) is plan


def _rhs_live(gd):
    """The rhs board, the live policy armed with Red Hot Spikes only (``live_armed``: no catalogue, no re-arming):
    6 x White+r is held at offset 0 and broken when started 18 ticks later (measured: 0 held, 6-24 broken, 36 held)."""
    ms, pol, vf, cat = tv.setup(gd, "rhs", 1100.0, track_fraction=tv.RHS_TRACK)
    plan, _ = tv.plan_named(gd, ms, 1100.0, "6xWhiteSpaced1+r|allout")
    pol.arm((cat["RedHotSpikes"],), ms.tick)
    kw = dict(gd=gd, opp_cash=1100.0, tolerance=0, next_decision=ms.tick, period=tv.PERIOD, gate_frac=0.0,
              live_armed=True)
    return ms, pol, vf, cat, plan, kw


def test_offset_rule_held_at_zero_broken_at_18_is_unsafe(gd):
    ms, pol, vf, cat, plan, kw = _rhs_live(gd)
    bud = VulnBudget(max_forks=20, max_ticks=None, baseline=False)
    one = find_vulnerabilities(ms, ME, [plan], pol, bud, start_offsets=(0,), **kw)
    assert one.safe and one.vulns[0].verdict == "held", one.as_dict()
    rep = find_vulnerabilities(ms, ME, [plan], pol, bud, start_offsets=(0, 18), **kw)
    v = rep.vulns[0]
    assert rep.status == "unsafe" and not rep.safe and rep.complete, rep.as_dict()
    assert v.verdict == "broken" and v.outcome.offset == 18, v.as_dict()
    assert [x[:2] for x in v.outcome.offsets] == [(0, "held"), (18, "broken")]
    assert [t["offset"] for t in rep.trace] == [0, 18] and rep.forks == 2
    # the plan's loss is the worst offset's
    assert v.outcome.lives_lost == max(x[2] for x in v.outcome.offsets) > 0
    # B3: the offset-0 fork is the played match (the live match plays the plan at its own schedule)
    o0 = tv.assert_fork_equals_play(gd, vf, pol, plan, (cat["RedHotSpikes"],))
    assert o0.held and (o0.lives_lost, o0.verdict) == (0, "held")
    # ... and so is the offset-18 fork against a sender started 18 ticks later
    o18 = tv.assert_fork_equals_play(gd, vf, pol, shift_plan(plan, 18), (cat["RedHotSpikes"],))
    assert not o18.held and o18.lives_lost == v.outcome.lives_lost


def test_broken_plan_gets_no_offset_fork(gd):
    """Budget rule: an offset fork runs only after the offset-0 fork held (a broken plan needs no more)."""
    ms, pol, vf, cat = tv.setup(gd, "rhs", 1100.0, track_fraction=tv.RHS_TRACK)
    plan, _ = tv.plan_named(gd, ms, 1100.0, "6xWhiteSpaced1+r|allout")  # broken without reactions at offset 0
    rep = find_vulnerabilities(ms, ME, [plan], pol, VulnBudget(max_forks=20, max_ticks=None, baseline=False),
                               gd=gd, opp_cash=1100.0, tolerance=0, next_decision=ms.tick, period=tv.PERIOD,
                               gate_frac=0.0, live_armed=True, start_offsets=OFFS)  # not armed: no reaction
    assert rep.forks == 1 and [t["offset"] for t in rep.trace] == [0], rep.trace
    assert rep.vulns[0].verdict == "broken" and rep.vulns[0].outcome.offsets == ()


def _held_everywhere(gd):
    """16 x Pink boosted against the round-10 base board: held at offsets 0 / 6 / 18 / 36 with no reaction."""
    from bloonsim.decision.reactions import ReactionConfig, ReactionPolicy
    from bloonsim.decision.vulnfinder import opponent_plans

    ms = tv.board(gd, "base")
    pol = ReactionPolicy(gd, ME, ReactionConfig())
    plans = [p for p in opponent_plans(ms, ME, gd, cash=200.0, income=500.0, max_plans=4)
             if p.key == "16xPinkSpaced1|allout|boost:first"]
    assert plans
    kw = dict(gd=gd, opp_cash=200.0, tolerance=15, live_armed=True, start_offsets=OFFS)
    return ms, pol, plans, kw


def test_unjudged_offsets_make_the_report_unresolved(gd):
    ms, pol, plans, kw = _held_everywhere(gd)
    cut = find_vulnerabilities(ms, ME, plans, pol, VulnBudget(max_forks=2, max_ticks=None, baseline=False), **kw)
    v = cut.vulns[0]
    assert v.verdict == "held" and v.outcome.unjudged_offsets == (18, 36), v.as_dict()
    assert cut.unjudged == [f"{plans[0].key} [offsets]"] and cut.exhausted
    assert not cut.complete and not cut.safe and cut.status == "unresolved"
    full = find_vulnerabilities(ms, ME, plans, pol, VulnBudget(max_forks=10, max_ticks=None, baseline=False), **kw)
    assert full.safe and full.complete and full.forks == 4, full.as_dict()
    assert [x[0] for x in full.vulns[0].outcome.offsets] == [0, 6, 18, 36]


def test_offset_forks_wait_for_later_plans_offset_zero(gd):
    """Phase 1 gives every plan its offset-0 fork before the offsets of earlier plans spend the budget (phase 1b)."""
    from bloonsim.decision.reactions import ReactionConfig, ReactionPolicy
    from bloonsim.decision.vulnfinder import opponent_plans

    ms = tv.board(gd, "base")
    pol = ReactionPolicy(gd, ME, ReactionConfig())
    plans = opponent_plans(ms, ME, gd, cash=200.0, income=500.0, max_plans=4)
    rep = find_vulnerabilities(ms, ME, plans, pol, VulnBudget(max_forks=len(plans), max_ticks=None, baseline=False),
                               gd=gd, opp_cash=200.0, tolerance=15, start_offsets=OFFS)
    assert len(rep.vulns) == len(plans)
    assert sorted(t["plan"] for t in rep.trace if t["offset"] == 0) == sorted(p.key for p in plans), rep.trace
    assert not rep.complete and all(u.endswith("[offsets]") for u in rep.unjudged)


def test_offsets_deterministic_across_workers(gd):
    from bloonsim.decision.forkpool import ForkPool, InProcessExecutor
    from bloonsim.decision.reactions import ReactionConfig, ReactionPolicy
    from bloonsim.decision.vulnfinder import opponent_plans

    ms = tv.board(gd, "base")
    plans = opponent_plans(ms, ME, gd, cash=1500.0, income=500.0, max_plans=6)
    out = []
    with ForkPool(gd, 2) as pool:
        for ex in (InProcessExecutor(), pool):
            pol = ReactionPolicy(gd, ME, ReactionConfig())
            rep = find_vulnerabilities(ms, ME, plans, pol, VulnBudget(max_forks=24), gd=gd, opp_cash=1500.0,
                                       tolerance=15, executor=ex, start_offsets=OFFS)
            out.append(_strip(rep.as_dict()) | {"trace": _strip(rep.trace)})
    assert out[0] == out[1]
    assert any(t["offset"] > 0 for t in out[0]["trace"])


# ------------------------------------------------------------------------------------------------------------------
# the defender model (kill side)
# ------------------------------------------------------------------------------------------------------------------

REACT = ("tower_boost", "red_hot_spikes", "sell_buy", "income")
BUD = dict(max_forks=50, refine_forks=0, stop_at_first_robust=False, prune_margin=None, cost_prune=False,
           report_reactions=False, baseline=True)


def _planted(gd):
    """Park round 22 meta board (tests/decision/test_killfinder.py), the defender funded with $3000 and a loadout
    whose cheapest useful tower is a Super Monkey ($1700): no upgrade of its board stops a lone boosted BFB, a Super
    Monkey placed while the BFB crosses does (the frozen-defender diagnosis: meta held a lone BFB by placing and
    upgrading with the income of the crossing)."""
    from bloonsim.decision.rushes import PowerAvail, lattice_for_state
    from bloonsim.match.snapshot import clone_state

    from tests.decision import test_killfinder as tk

    ms = clone_state(tk.boards(gd, "park")[22], drop_events=True)
    ms.players[1].cash = 3000.0
    lat = lattice_for_state(ms, 0, gd, cash=4000.0, powers=PowerAvail(0.0), max_variants=8, max_pairs=0)
    plan = [p for p in lat.plans(400) if p.key == "1xBFBGroup1|allout|boost:first"]
    assert plan
    return ms, plan[0]


def test_placements_make_the_lone_bfb_fragile(gd):
    from bloonsim.decision.killfinder import KillBudget, find_kill

    ms, plan = _planted(gd)
    kw = dict(gd=gd, attacker_cash=4000.0, reactions=REACT, reaction_delay=72,
              defender_towers=("SuperMonkey", "BananaFarm"))
    # the model before: cheapest upgrades only (no placement, no lookahead): "robust"
    frozen = find_kill(ms, 1, [plan], KillBudget(**BUD), places=False, defender_forks=0, **kw)
    assert frozen.verdict == "kill" and frozen.best.robust, frozen.as_dict()
    # placements, the cheaper rule (no lookahead): the Super Monkey is dearer than an upgrade, never placed
    cheap = find_kill(ms, 1, [plan], KillBudget(**BUD), places=True, defender_forks=0, **kw)
    assert cheap.verdict == "kill", cheap.as_dict()
    # the default model: the lookahead weighs cheap upgrades, the dearest upgrades and a Super Monkey
    res = find_kill(ms, 1, [plan], KillBudget(**BUD), **kw)
    v = res.evaluated[0]
    assert res.verdict == "fragile" and v.robust is False, res.as_dict()
    assert v.reactions["all"] == "kill"  # the joint set's sell-and-upgrade spends the cash on upgrades first ...
    assert v.reactions["tower_boost+red_hot_spikes+income"] == "held"  # ... building from income holds it
    look = [w for _, w in v.defender if w.startswith("lookahead")]
    # (the joint fork's lookahead comes first; the income fork's last): the Super Monkey holds with the fewest lives
    assert look and "place=(False" in look[-1] and look[-1].endswith("-> place"), v.defender
    assert any(w == "place:SuperMonkey" for _, w in v.defender), v.defender
    # the lookahead sub-forks are counted in the think's budget
    assert res.forks > frozen.forks


def test_lookahead_cap_and_cheaper_rule(gd):
    """Without lookahead forks the defender takes the cheaper option (an upgrade here) and the BFB stays a kill."""
    from bloonsim.decision.killfinder import KillBudget, find_kill

    ms, plan = _planted(gd)
    res = find_kill(ms, 1, [plan], KillBudget(**BUD), gd=gd, attacker_cash=4000.0, reactions=REACT,
                    reaction_delay=72, defender_towers=("SuperMonkey", "BananaFarm"), places=True, defender_forks=0)
    v = res.evaluated[0]
    assert not any(w.startswith("lookahead") for _, w in v.defender), v.defender


def test_fastest_reaction_delay_rule(gd):
    from types import SimpleNamespace

    from bloonsim.decision.config import preset
    from bloonsim.decision.killfinder import KillBudget, defender_delay, find_kill
    from bloonsim.decision.player import SearchPlayer

    assert defender_delay(None) == (72, "hand-set p10")
    assert defender_delay(None, 0.5) == (297, "hand-set p50")

    class Pri:
        def reaction_delay(self, q):
            return {0.1: 40.4, 0.5: 250.0}[q]

    assert defender_delay(Pri()) == (40, "dataset p10")
    # the player's kill finder reacts after the p10 delay (no dataset: 72 ticks), loadout from the Observation
    p = SearchPlayer(preset("default"), gd=gd)
    obs = SimpleNamespace(opponent=SimpleNamespace(loadout_towers=None),
                          opponent_board=SimpleNamespace(towers=(SimpleNamespace(type_name="DartMonkey"),
                                                                 SimpleNamespace(type_name="BananaFarm"))))
    m = p._defender_model(obs)
    assert m == dict(reaction_delay=72, places=True, defender_forks=3, defender_towers=("BananaFarm", "DartMonkey"))
    p.priors = Pri()
    assert p._defender_model(obs)["reaction_delay"] == 40
    # the verdict record reports the delay of its robustness forks
    ms, plan = _planted(gd)
    res = find_kill(ms, 1, [plan], KillBudget(**BUD), gd=gd, attacker_cash=4000.0, reactions=REACT,
                    reaction_delay=72, places=False)
    assert res.evaluated[0].reaction_delay == 72 and res.evaluated[0].as_dict()["reaction_delay"] == 72


def test_defender_model_deterministic_across_workers(gd):
    from bloonsim.decision.forkpool import ForkPool, InProcessExecutor
    from bloonsim.decision.killfinder import KillBudget, find_kill

    ms, plan = _planted(gd)
    out = []
    with ForkPool(gd, 2) as pool:
        for ex in (InProcessExecutor(), pool):
            res = find_kill(ms, 1, [plan], KillBudget(**BUD), gd=gd, attacker_cash=4000.0, reactions=REACT,
                            reaction_delay=72, defender_towers=("SuperMonkey", "BananaFarm"), executor=ex)
            out.append(_strip(res.as_dict()))
    assert out[0] == out[1]
