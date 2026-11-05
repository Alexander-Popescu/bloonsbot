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
        from bloonsim.decision.arena import loadout_towers, make_player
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
    import test_vulnfinder as tv

    return tv.board(gd, kind)


def fork_and_play(gd, ms, plan, rs, trigger, cfg):
    """(fork outcome, played (lives lost, first leak, issued)) of ``plan`` against ``rs`` armed with ``trigger``."""
    from bloonsim.decision.vulnfinder import VulnForker
    import test_vulnfinder as tv

    vf = VulnForker(ms, ME, gd, attacker_cash=max(plan.cost, 1.0) + 50.0, tolerance=0, next_decision=ms.tick,
                    period=PERIOD)
    pol = ReactionPolicy(gd, ME, cfg)
    o = vf.run_vuln(plan, pol.fork_copy(rs, vf.tick0, trigger), set_key="+".join(r.key for r in rs))
    assert o.verdict != "error", o.note
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players
    from bloonsim.match.snapshot import clone_state
    from bloonsim.decision.vulnfinder import PlanSender, PolicyPlayer

    st = clone_state(vf._ms)
    m = Match.from_state(st, gd)
    live = ReactionPolicy(gd, ME, cfg)
    live.arm(rs, st.tick, trigger)
    dp = PolicyPlayer(live)
    slots = (PlayerSlot(player=PlanSender(plan), decision_period_ticks=1),
             PlayerSlot(player=dp, decision_period_ticks=PERIOD))
    start_players(m, slots)
    lives0 = m.state.players[ME].lives
    first = None
    while m.state.tick < o.end_tick and m.result is None:
        drive(m, slots, 1)
        if first is None and m.state.players[ME].lives < lives0:
            first = m.state.tick - 1
    vf.close()
    del tv
    return o, (lives0 - m.state.players[ME].lives, first, tuple(dp.issued)), live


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

@pytest.mark.parametrize("kind", ["rbe", "class", "price"])
def test_fork_equals_play_each_trigger_cheap_board(gd, kind):
    ms = cheap_board(gd)
    plan = cheap_plan(gd, ms)
    cfg = ReactionConfig(min_rbe=60.0, delay_ticks=0)
    cat = {r.key: r for r in reaction_catalogue(ms, gd, ME, cfg)}
    rs = (cat["Boost"],) if "Boost" in cat else (next(iter(cat.values())),)
    rbe_gate = 120.0  # half a 240-RBE judged rush: the cheap rush stays below it
    trig = {"rbe": Trigger("rbe", rbe_gate), "class": make_trigger("class", rbe_gate, classes=plan_classes(gd, [plan])),
            "price": _price_trigger(gd, ms, rbe_gate, threshold=plan.cost * 0.5)}[kind]
    o, (lost, leak, issued), _ = fork_and_play(gd, ms, plan, rs, trig, cfg)
    assert (lost, leak) == (o.lives_lost, o.leak_tick), (kind, o.as_dict(), lost, leak)
    assert issued == o.reactions, (kind, issued, o.reactions)
    if kind == "class":
        # the first decision at or after the first pink bloon on our track
        assert o.reactions, o.as_dict()
        first = o.reactions[0][0]
        assert plan.first_spawn_tick <= first <= plan.first_spawn_tick + PERIOD + 1, (first, plan.first_spawn_tick)


def test_cheap_rush_reacts_on_first_spawn(gd):
    """The cheap rush under the RBE gate: the class trigger answers its first wave, the RBE gate only a leak."""
    ms = cheap_board(gd)
    plan = cheap_plan(gd, ms)
    cfg = ReactionConfig(min_rbe=60.0, delay_ticks=0, on_leak=True)
    cat = {r.key: r for r in reaction_catalogue(ms, gd, ME, cfg)}
    rs = (cat["Boost"],) if "Boost" in cat else (next(iter(cat.values())),)
    o_rbe, *_ = fork_and_play(gd, ms, plan, rs, Trigger("rbe", 120.0), cfg)
    o_cls, *_ = fork_and_play(gd, ms, plan, rs, make_trigger("class", 120.0, classes={"Pink"}), cfg)
    t_cls = o_cls.reactions[0][0]
    t_rbe = o_rbe.reactions[0][0] if o_rbe.reactions else None
    print(f"cheap rush {plan.key} r6: first spawn t{plan.first_spawn_tick}; class reacts t{t_cls}, "
          f"rbe {'t' + str(t_rbe) if t_rbe is not None else 'never'}; lives lost rbe {o_rbe.lives_lost} "
          f"class {o_cls.lives_lost}")
    assert t_cls <= plan.first_spawn_tick + PERIOD + 1
    assert t_rbe is None or t_rbe > t_cls
    # lethal for this board under the RBE gate (90 RBE < 120: nothing fires before the leak), held with the class
    assert not o_rbe.held and o_rbe.lives_lost > 0
    assert o_cls.held and o_cls.lives_lost == 0


def test_fork_equals_play_class_trigger_b3_boost_board(gd):
    """The B3 Tower Boost board (16 x PinkGroup1 boosted) with a class trigger: identical fork / play ticks, and the
    boost goes out no later than with the RBE gate."""
    import test_vulnfinder as tv

    ms = b3_board(gd, "base")
    plan, _ = tv.plan_named(gd, ms, 1500.0, "16xPinkGroup1|allout|boost:first")
    cfg = ReactionConfig(min_rbe=60.0, delay_ticks=0)
    cat = {r.key: r for r in reaction_catalogue(ms, gd, ME, cfg)}
    gate = 0.5 * plan.rbe
    o_cls, (lost, leak, issued), _ = fork_and_play(gd, ms, plan, (cat["Boost"],),
                                                  make_trigger("class", gate, classes=plan_classes(gd, [plan])), cfg)
    assert (lost, leak) == (o_cls.lives_lost, o_cls.leak_tick) and issued == o_cls.reactions
    o_rbe, *_ = fork_and_play(gd, ms, plan, (cat["Boost"],), Trigger("rbe", gate), cfg)
    assert o_cls.reactions[0][0] <= o_rbe.reactions[0][0]
    assert o_cls.held


def test_finder_records_the_trigger(gd):
    """find_vulnerabilities gives each fork its plan's class trigger and the live arming the classes of the plans it
    judged with a reaction set: a plan held without reactions adds nothing; an eco class is left out."""
    from bloonsim.decision.vulnfinder import VulnBudget, VulnForker, find_vulnerabilities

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


def test_kill_gate_cheapest_and_reuse():
    from bloonsim.decision.killfinder import KillGate, KillResult, PlanVerdict

    gate = KillGate(prune_margin=0.25)
    gate.observe(("r6", "board-a"))
    p4, p3, p6 = _plan("4x", 240.0, 4), _plan("3x", 180.0, 3), _plan("6x", 360.0, 6)
    # nothing affordable: skipped, "no_plan"
    chk = gate.check(lambda c: _Lat([], c), 50.0)
    assert not chk.run and chk.reason == "no_plan"
    # the cheapest affordable plan runs
    chk = gate.check(lambda c: _Lat([p4, p3], c), 250.0)
    assert chk.run and chk.reason == "run" and chk.cheapest == 180.0 and [p.key for p in chk.plans] == ["4x", "3x"]
    # a think found no kill: 4x held taking 10 of 100 lives -> 4x and its subset 3x are known to fail
    res = KillResult(verdict="none", best=None, evaluated=[PlanVerdict(plan=p4, verdict="held", lives_taken=10)],
                     tick=0, side=0, lives=100)
    gate.record(res)
    assert gate.known_fail(p4) and gate.known_fail(p3) and not gate.known_fail(p6)
    chk = gate.check(lambda c: _Lat([p4, p3], c), 250.0)
    assert not chk.run and chk.reason == "known_fail" and chk.known == 2
    # more cash: a larger plan is new -> runs on it alone
    chk = gate.check(lambda c: _Lat([p6, p4, p3], c), 400.0)
    assert chk.run and [p.key for p in chk.plans] == ["6x"]
    # eco sells: offered only when the cash alone has nothing new; the attacker cash includes them
    chk = gate.check(lambda c: _Lat([p6] if c >= 360 else [p4, p3], c), 250.0, sells=[(7, 80.0), (3, 60.0)])
    assert chk.run and chk.reason == "run_sell" and chk.attacker_cash == 390.0
    assert chk.funding["sells"] == [(3, 60.0), (7, 80.0)]
    # the opponent changed: the verdicts are dropped
    assert gate.observe(("r6", "board-b"))
    assert not gate.known_fail(p4)
    # a fragile kill counts as known to fail; an error does not
    gate.record(KillResult(verdict="fragile", best=None, tick=0, side=0, lives=100,
                           evaluated=[PlanVerdict(plan=p4, verdict="kill", robust=False, lives_taken=100),
                                      PlanVerdict(plan=p6, verdict="error")]))
    assert gate.known_fail(p4) and not gate.known_fail(p6)


def _player(gd, spec="default"):
    from bloonsim.decision.config import preset
    from bloonsim.decision.player import SearchPlayer

    p = SearchPlayer(preset(spec), gd=gd)
    p.model = None
    return p


def _obs(tick, cash, towers=(), lives=150, income=250.0, rnd=8):
    return SimpleNamespace(tick=tick, round=rnd, player=0,
                           me=SimpleNamespace(cash=cash, income=income, lives=150),
                           opponent=SimpleNamespace(lives=lives), opponent_board=SimpleNamespace(towers=towers))


def test_kill_pending_reserve_capped_and_released(gd):
    from bloonsim.decision.bounds import model_for

    p = _player(gd)
    p._cash_model = lambda: model_for("lenient")
    tw = (SimpleNamespace(type_name="DartMonkey", p1=2, p2=0),)
    obs = _obs(1000, 300.0, tw)
    plan = SimpleNamespace(key="20xPinkGroup1|allout", cost=1000.0)
    p._kill_pending = {"plan": plan, "cost": 1000.0, "shortfall": 200.0, "created": 1000, "payout_tick": 1300,
                       "sig": p._kill_pending_sig(obs), "expires": 2200}
    r = p._kill_pending_reserve(obs)
    cap = model_for("lenient").reserve_cap(1000.0, 250.0, 7.0)
    assert 0.0 < r <= cap + 1e-9 and cap < 1000.0, (r, cap)  # capped as the checkpoint reserve (bounds.json)
    # cash not there yet: kept
    p._kill_pending_step(obs)
    assert p._kill_pending is not None and p._kill is None
    # the opponent board changed: dropped and logged
    obs2 = _obs(1010, 300.0, tw + (SimpleNamespace(type_name="TackShooter", p1=0, p2=0),))
    p._kill_pending_step(obs2)
    assert p._kill_pending is None and any("kill_pending dropped" in o and "opponent board" in o for o in p.orders)
    assert p.kill_gate_stats["pending_dropped"] == 1
    assert p._kill_pending_reserve(obs2) == 0.0


def test_kill_pending_sent_when_cash_arrives(gd):
    from bloonsim.analysis._core import SendOrder
    from bloonsim.decision.killfinder import KillResult, PlanVerdict

    p = _player(gd)
    obs = _obs(1000, 300.0)
    plan = SimpleNamespace(key="4xPinkSpaced1|allout", cost=400.0, sends=tuple(SendOrder("PinkSpaced1") for _ in range(4)),
                           spacing="allout", purchase_ticks=(1000, 1001, 1002, 1003), tick0=1000,
                           offsets=lambda: (0, 1, 2, 3), boost_index=lambda: None, boost_tick=None)
    res = KillResult(verdict="kill", best=PlanVerdict(plan=plan, verdict="kill", robust=True), evaluated=[], tick=1000,
                     side=1, lives=100, funding={"avail_now": 300.0, "avail_payout": 550.0, "payout_tick": 1200,
                                                 "sells": []})
    p._start_kill(obs, res)
    assert p._kill is None and p._kill_pending is not None
    assert any(o.split()[2] == "kill_pending" and "short $100" in o for o in p.orders), p.orders
    p._kill_pending_step(_obs(1201, 450.0))
    assert p._kill is not None and p._kill_pending is None and p.kill_gate_stats["pending_sent"] == 1
    assert any("cash there" in o for o in p.orders)
    # a kill the cash pays now goes out at once; one beyond the payout sells eco towers first
    p2 = _player(gd)
    res.funding = {"avail_now": 500.0, "avail_payout": 550.0, "payout_tick": 1200, "sells": []}
    p2._start_kill(obs, res)
    assert p2._kill is not None and not p2._kill.sells
    p3 = _player(gd)
    res.funding = {"avail_now": 200.0, "avail_payout": 250.0, "payout_tick": 1200, "sells": [(5, 120.0), (9, 150.0)]}
    p3._start_kill(obs, res)
    assert p3._kill is not None and p3._kill.sells == [5, 9]


def test_kill_gate_in_match(gd):
    """A SearchPlayer vs meta on Park to round 6: with the cheapest gate the due kill thinks run whenever a plan not
    known to fail is affordable and every skip is counted by reason; with the cash gate they wait for kill_min_cash."""
    from bloonsim.decision.arena import loadout_towers, make_player
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players

    stats = {}
    for spec in ("default,defence=0", "default,defence=0,kill_gate=cash"):
        ps = [make_player(f"search:{spec}", gd), make_player("meta", gd)]
        cfg = MatchConfig(map_name="park", seed=1, core="cpp_full",
                          loadouts=(Loadout(loadout_towers(ps[0])), Loadout(loadout_towers(ps[1]))))
        m = Match.new(cfg, gd)
        ps[0].bind_match(m, 0)
        slots = tuple(PlayerSlot(player=p, decision_period_ticks=6) for p in ps)
        start_players(m, slots)
        while m.result is None and m.state.round.current < 6:
            drive(m, slots, 600)
        p = ps[0]
        assert not [o for o in p.orders if "error" in o], p.orders
        st = p.kill_gate_stats
        assert st["due"] == st["ran"] + sum(st["skipped"].values()), st
        assert st["ran"] == sum(1 for t in p.thinks if t.kind == "kill")
        stats[spec] = st
    new, old = stats["default,defence=0"], stats["default,defence=0,kill_gate=cash"]
    print(f"kill gate to r6: cheapest {new}; cash {old}")
    assert new["ran"] >= old["ran"]
    assert set(new["skipped"]) <= {"no_plan", "known_fail", "pending"}
    assert set(old["skipped"]) <= {"cash", "signature"}
