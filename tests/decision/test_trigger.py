"""Reaction triggers per arming and the kill gate (DESIGN.md "Reaction triggers" and "Kill gate", branch
``dec-trigger``).

Boards: the B3 boards of ``test_vulnfinder`` (meta vs meta on Park at round 10, defender player 1) and a cheap-rush
board: the same match at round 6 with one of its three attack towers sold (a weak board), the opponent sending
6 x PinkSpaced1 (90 RBE, under the RBE gate of a lattice that judges a 240-RBE rush): 4 lives lost without a
reaction, held when Tower Boost goes out on the first pink wave.

Checked:

* every trigger kind ("rbe", "class", "price") fires the same armed set on the same tick in the fork and in the
  played match (a ``PolicyPlayer`` defender, a ``PlanSender`` attacker), on the cheap board and on the B3 boost board;
* the cheap rush is answered on the first decision after its first bloon with a class trigger, and not at all (or
  later) with the RBE gate;
* the kill gate runs a due kill think on the cheapest plan not known to fail and skips it with a logged reason when
  every affordable plan is known to fail (or none is affordable); the verdicts are dropped when the opponent changes;
* a ``kill_pending`` keeps a capped reserve and is dropped (logged) when the opponent board changes.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from bloonsim.decision.reactions import (Reaction, ReactionConfig, ReactionPolicy, ReactionView, Trigger,
                                         make_trigger, plan_classes, reaction_catalogue)

pytestmark = pytest.mark.needs_game_data

ME = 1
PERIOD = 6
_BOARDS: dict[str, object] = {}


# ------------------------------------------------------------------------------------------------------------------
# boards and plans
# ------------------------------------------------------------------------------------------------------------------

def cheap_board(gd):
    """meta vs meta on Park, snapshotted at round 6 (the defender is player 1), weakened: its newest attack tower
    (the second Monkey Apprentice) sold and no cash left, so 6 x PinkSpaced1 breaks it (4 lives) unless Tower Boost
    goes out on the first pink wave."""
    from bloonsim.match.snapshot import clone_state

    if "cheap" not in _BOARDS:
        from tests.decision._players import loadout_towers, make_player
        from bloonsim.match.config import Loadout, MatchConfig
        from bloonsim.match.match import Match
        from bloonsim.match.runner import PlayerSlot, drive, start_players

        ps = [make_player("meta", gd), make_player("meta", gd)]
        cfg = MatchConfig(map_name="park", seed=1, core="cpp_full",
                          loadouts=(Loadout(loadout_towers(ps[0])), Loadout(loadout_towers(ps[1]))))
        m = Match.new(cfg, gd)
        slots = tuple(PlayerSlot(player=p, decision_period_ticks=6) for p in ps)
        start_players(m, slots)
        while m.result is None and m.state.round.current < 6:
            drive(m, slots, 60)
        assert m.result is None
        from bloonsim.match.actions import SellTower

        ms = clone_state(m.state, drop_events=True)
        attack = sorted((t for t in ms.sides[ME].towers.values() if t.kind == "tower" and t.type_name != "BananaFarm"),
                        key=lambda t: t.id)
        assert len(attack) >= 2, [t.type_name for t in attack]
        m2 = Match.from_state(ms, gd)
        m2.submit(ME, [SellTower(attack[-1].id)])
        m2.step(1)
        ms = clone_state(m2.state, drop_events=True)
        ms.players[ME].cash = 0.0
        _BOARDS["cheap"] = ms
    return clone_state(_BOARDS["cheap"], drop_events=True)


def cheap_plan(gd, ms, *, count: int = 6, bloonset: str = "PinkSpaced1", spacing: str = "allout",
               cash: float = 1000.0):
    """``count`` x ``bloonset`` (plain) for the attacker (player 0) on ``ms`` as a ``RushPlan``."""
    from bloonsim.decision.rushes import SpacingOption, lattice_for_state

    lat = lattice_for_state(ms, 1 - ME, gd, cash=cash, spacing_options=spacing)
    v = next(x for x in lat.by_key.values() if x.bloonset == bloonset and not x.order.camo and not x.order.regrow)
    sp = SpacingOption.parse(spacing)
    plans = lat._build((v,), (count,), (1.0,), 1.0, 0, [(0, sp)], ["none"])
    assert plans, (bloonset, count, spacing)
    return plans[0]


def b3_board(gd, kind):
    from tests.fork import test_vulnfinder as tv

    return tv.board(gd, kind)


def _price_trigger(gd, ms, rbe, threshold=50.0):
    from bloonsim.analysis.sends import catalogue_for_round

    table = {v.bloonset: float(v.cost) for v in catalogue_for_round(gd, int(ms.round.current), monkey_town=False,
                                                                      include_locked=True,
                                                                      modifiers=((False, False),))}
    return make_trigger("price", rbe, price=threshold, prices=table)


# ------------------------------------------------------------------------------------------------------------------
# the policy rules (no forks)
# ------------------------------------------------------------------------------------------------------------------

def test_trigger_kinds_policy(gd):
    from bloonsim.match.actions import ActivatePower

    act = ActivatePower("TowerPower_Boost")
    boost = (Reaction("Boost", "power", (act,), 10.0, power="TowerPower_Boost"),)
    cfg = ReactionConfig(min_rbe=60.0, delay_ticks=0, on_leak=False)
    # rbe (the old rule): 15 RBE of pink is below the gate, nothing fires
    pol = ReactionPolicy(gd, ME, cfg)
    pol.arm(boost, 0, 120.0)
    assert pol.trigger == Trigger("rbe", 120.0) and pol.gate_rbe == 120.0
    assert pol.decide(ReactionView(6, 150, started=(15,), names=("PinkSpaced1",))) == []
    # class: the first pink wave fires it; a wave of another class does not
    pol = ReactionPolicy(gd, ME, cfg)
    pol.arm(boost, 0, make_trigger("class", 120.0, classes={"Pink", "White"}))
    assert pol.decide(ReactionView(6, 150, started=(12,), names=("BlueSpaced1",))) == []
    assert pol.decide(ReactionView(12, 150, started=(15,), names=("PinkSpaced1",))) == [act]
    assert pol.log[-2].what.startswith("trigger class=Pink")
    # price: fires once the window's plain price reaches the threshold
    pol = ReactionPolicy(gd, ME, cfg)
    pol.arm(boost, 0, make_trigger("price", 120.0, price=100.0, prices={"PinkSpaced1": 60.0}))
    assert pol.decide(ReactionView(6, 150, started=(15,), names=("PinkSpaced1",))) == []
    assert pol.decide(ReactionView(12, 150, started=(15,), names=("PinkSpaced1",))) == [act]
    # fallbacks: no class left after the eco exclusion, or no price table -> the RBE gate only
    assert make_trigger("class", 80.0, classes={"Pink"}, exclude={"Pink"}) == Trigger("rbe", 80.0)
    assert make_trigger("price", 80.0, price=100.0, prices=None) == Trigger("rbe", 80.0)
    with pytest.raises(ValueError):
        make_trigger("first", 1.0)
    # a fork copy arms the think's trigger with the set; until then the live trigger stays
    live = ReactionPolicy(gd, ME, cfg)
    live.arm(boost, 0, 200.0)
    trig = make_trigger("class", 120.0, classes={"Pink"})
    cp = live.fork_copy(boost, 30, trig)
    assert cp.trigger == live.trigger
    assert cp.decide(ReactionView(24, 150, started=(15,), names=("PinkSpaced1",))) == []  # live trigger: rbe 200
    assert cp.decide(ReactionView(30, 150)) == [act]  # armed at 30 with the class trigger: the pink in the window
    assert cp.trigger == trig
    # the floor applies to a trigger's RBE gate too; the live eco memory gives the recent classes
    low = ReactionPolicy(gd, ME, cfg)
    low.arm(boost, 0, Trigger("class", 1.0, classes=frozenset({"Pink"})))
    assert low.gate_rbe == 60.0 and low.trigger.classes == frozenset({"Pink"})
    low.seen = [(100, "Pink"), (500, "Blue"), (900, "Zebra")]
    assert low.recent_classes(1000, 600) == frozenset({"Blue", "Zebra"})
    assert low.recent_classes(1000, 600, until=900) == frozenset({"Blue"})


def test_plan_classes(gd):
    ms = cheap_board(gd)
    assert plan_classes(gd, [cheap_plan(gd, ms)]) == frozenset({"Pink"})


# ------------------------------------------------------------------------------------------------------------------
# fork == play for every trigger kind (planted boards)
# ------------------------------------------------------------------------------------------------------------------


def test_finder_records_the_trigger(gd):
    """find_vulnerabilities gives each fork its plan's class trigger and the live arming the classes of the plans it
    judged with a reaction set: a plan held without reactions adds nothing; an eco class is left out."""
    from bloonsim.fork.vulnfinder import VulnBudget, VulnForker, find_vulnerabilities

    ms = cheap_board(gd)
    plan = cheap_plan(gd, ms)  # breaks without a reaction: judged with reaction sets
    small = cheap_plan(gd, ms, count=1, bloonset="RedGroup1")  # held without reactions
    pol = ReactionPolicy(gd, ME, ReactionConfig(min_rbe=60.0, delay_ticks=0))
    queued = {pol.bloon_of(n) for _, n in VulnForker(ms, ME, gd)._pre if n}  # the fork point's waves (base)
    bud = VulnBudget(max_forks=8, max_ticks=None, baseline=False)
    kw = dict(gd=gd, opp_cash=plan.cost + 50.0, tolerance=0, next_decision=ms.tick, period=PERIOD, trigger="class")
    rep = find_vulnerabilities(ms, ME, [plan, small], pol, bud, **kw)
    by = {v.plan.key: v for v in rep.vulns}
    assert by[small.key].held_by == "none" and by[plan.key].held_by not in ("none", None), rep.as_dict()
    assert rep.trigger.kind == "class" and rep.trigger.classes == frozenset({"Pink"} | queued), (rep.trigger, queued)
    rep2 = find_vulnerabilities(ms, ME, [plan], pol, bud, trigger_exclude={"Pink"} | queued, **kw)
    assert rep2.trigger == Trigger("rbe", rep2.gate_rbe)  # the eco classes excluded: the RBE gate only


# ------------------------------------------------------------------------------------------------------------------
# the kill gate
# ------------------------------------------------------------------------------------------------------------------

class _Lat:
    def __init__(self, plans, avail):
        self._plans, self.avail = plans, avail

    def plans(self, n=256):
        return list(self._plans)[:n]


def _plan(key, cost, counts=4, family=("PinkSpaced1",)):
    return SimpleNamespace(key=key, cost=cost, family=(family, (1.0,), "allout", "none"), spacing="allout",
                           boost="none", composition=((family[0], counts),),
                           counts_le=lambda other, c=counts, f=family: (other.composition[0][0] == f[0]
                                                                        and c <= other.composition[0][1]))


def _obs(tick, cash, towers=(), lives=150, income=250.0, rnd=8):
    return SimpleNamespace(tick=tick, round=rnd, player=0,
                           me=SimpleNamespace(cash=cash, income=income, lives=150),
                           opponent=SimpleNamespace(lives=lives), opponent_board=SimpleNamespace(towers=towers))


