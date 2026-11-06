"""The opponent model (``bloonsim/opponent``, SPEC §2.2): the type fit on a synthetic rush set, the shipped
``defender_types.json`` round trip, the belief's update rules, the fork policy (plain data, acts after its latency,
in a toy Park fork on his field through ``VulnForker.run_plan``) and ``affordable_rushes`` on a planted position."""

from __future__ import annotations

import math
import pickle
from types import SimpleNamespace

import pytest

from bloonsim.opponent import belief as B
from bloonsim.opponent.fit import RULE_OF, fit_types, nearest, rule_label
from bloonsim.opponent.policy import OpponentPolicy, stream
from bloonsim.opponent.types import FAMILY_PREFS, DefenderType, Latency, Menu, load_types

TOWERS = ("DartMonkey", "BananaFarm", "TackTower")


# ------------------------------------------------------------------------------------------------------------------
# the fit on synthetic rushes
# ------------------------------------------------------------------------------------------------------------------

def _synthetic_rows(n_per: int = 60) -> list[dict]:
    """Six archetypes with distinct first acts and delays (ticks): their clusters must come back named after them."""
    rng = stream(3, "test.synthetic")
    spec = {"upgrade": 150, "new_tower": 300, "sell_farm": 200, "ability": 600, "boost": 400, "none": None}
    rows = []
    for fam, d in spec.items():
        for i in range(n_per):
            jitter = 0.7 + 0.6 * rng.random()
            delay = None if d is None else int(d * jitter)
            used = [] if fam == "none" else [fam] + (["upgrade"] if fam in ("sell_farm", "boost") else [])
            rows.append({"key": f"m{fam}:{i}", "round": 8 + i % 10, "cls": ("YP", "Lead", "Blimp")[i % 3],
                         "delay": delay, "window": 2400, "first": fam,
                         "spend_frac": 0.0 if fam in ("none", "ability", "boost") else 0.3 + 0.4 * rng.random(),
                         "sold": fam == "sell_farm", "tboost": fam == "boost", "ability": fam == "ability",
                         "used": used, "room": "zomg", "ruleset": "Default"})
    return rows


def test_type_fit_on_synthetic_rushes():
    rows = _synthetic_rows()
    types, model = fit_types(rows, k=6, seed=1)
    names = {t.name for t in types}
    assert names == set(RULE_OF.values())
    # every row's cluster is its archetype; the nearest centroid agrees with the fit's own labels
    assert all(model["labels"][r["key"]] == rule_label(r) for r in rows)
    assert all(nearest(model, r) == model["labels"][r["key"]] for r in rows[::7])
    t = {x.name: x for x in types}
    assert t["no_reaction"].family == ("none",) and t["no_reaction"].spend_draw(0.9) == 0.0
    assert t["upgrades_in_place"].family[0] == "upgrade" and t["sell_farms"].sells
    assert t["boost_first"].boosts and t["ability_first"].abilities
    # latency: the fast type is fast; every (band, class) cell resolves (pooled back-off) and is monotone in q
    up, ab = t["upgrades_in_place"], t["ability_first"]
    assert up.latency_q(1, "YP", 0.5) < ab.latency_q(1, "YP", 0.5)
    assert 100 <= up.latency_q(2, "Lead", 0.5) <= 220
    assert up.latency_q(5, "Rainbow", 0.25) < up.latency_q(5, "Rainbow", 0.75)
    assert abs(sum(x.prior for x in types) - 1.0) < 1e-5
    # deterministic
    types2, model2 = fit_types(rows, k=6, seed=1)
    assert types2 == types and model2["labels"] == model["labels"]


def test_types_roundtrip():
    types = load_types()
    assert 4 <= len(types) <= 8
    assert abs(sum(t.prior for t in types) - 1.0) < 1e-3
    for t in types:
        assert DefenderType.from_dict(t.to_dict()) == t
        assert set(t.family) <= set(FAMILY_PREFS)
        assert t.latency_q(0, "YP", 0.25) <= t.latency_q(0, "YP", 0.5) <= t.latency_q(0, "YP", 0.75)


# ------------------------------------------------------------------------------------------------------------------
# the belief
# ------------------------------------------------------------------------------------------------------------------

def _toy_types() -> tuple[DefenderType, ...]:
    def mk(name, fam, mu_s, prior):
        lat = {"*": Latency(mu=math.log(mu_s * 60.0), sigma=0.6, n=100)}
        cen = {f"first_{f}": (1.0 if i == 0 else 0.0) for i, f in enumerate(fam)} if fam != ("none",) else {}
        return DefenderType(name=name, prior=prior, latency=lat, spend_fraction=Latency(-0.5, 0.3, 100),
                            family=fam, sells=fam[0] == "sell_farm", boosts=fam[0] == "boost",
                            abilities=fam[0] == "ability", spikes=False, centroid=cen)

    return (mk("upgrades_in_place", ("upgrade", "new_tower"), 3.0, 0.4), mk("sell_farms", ("sell_farm", "upgrade"), 4.0, 0.2),
            mk("boost_first", ("boost",), 2.0, 0.1), mk("no_reaction", ("none",), 60.0, 0.3))


def test_belief_update_never_collapses():
    types = load_types()
    b = B.Belief(types)
    prior = dict(b.prior)
    for k in range(6):  # one strong act per window, then a long silence in another
        b.update(B.ObservedEvent(tick=1000 * k + 90, kind="purchase", family="upgrade", delay_ticks=90, round=10))
    b.update(B.ObservedEvent(tick=50_000, kind="silence", delay_ticks=6000, round=10))
    assert all(b.p[n] >= B.PRIOR_MIX * prior[n] - 1e-12 for n in prior)
    assert abs(sum(b.p.values()) - 1.0) < 1e-9
    sup = b.support()
    assert 1 <= len(sup) <= B.SUPPORT_MAX and abs(sum(w for _, w in sup) - 1.0) < 1e-9
    row = b.to_log(50_000)
    assert row["n_events"] == b.n_events and set(row["p"]) == set(prior)


def test_belief_update_monotone():
    types = _toy_types()
    b = B.Belief(types)
    p0 = dict(b.p)
    # a fast upgrade in our rush window: upgrades_in_place rises, no_reaction falls
    b.update(B.ObservedEvent(tick=180, kind="purchase", family="upgrade", delay_ticks=180, round=10))
    assert b.p["upgrades_in_place"] > p0["upgrades_in_place"] and b.p["no_reaction"] < p0["no_reaction"]
    assert b.top() == "upgrades_in_place"
    # a second act in the same window carries the family only (no second latency term)
    n = b.n_events
    b.update(B.ObservedEvent(tick=240, kind="sell", family="sell_farm", delay_ticks=240, round=10))
    assert b.n_events == n + 1
    # silence in successive rush windows: no_reaction rises monotonically
    last = b.p["no_reaction"]
    for k in range(1, 5):
        start = 10_000 * k
        b.update(B.ObservedEvent(tick=start + 4000, kind="silence", delay_ticks=4000, round=12))
        assert b.p["no_reaction"] > last
        last = b.p["no_reaction"]
    assert b.top() == "no_reaction"
    # a short silence (before the median type's p75) and a purchase outside a window say nothing
    p1 = dict(b.p)
    b.update(B.ObservedEvent(tick=99_000, kind="silence", delay_ticks=30, round=12))
    b.update(B.ObservedEvent(tick=99_500, kind="purchase", family="upgrade", delay_ticks=None, round=12))
    assert b.p == p1
    # a boost outside a window updates by family
    b.update(B.ObservedEvent(tick=99_900, kind="boost", family="boost", delay_ticks=None, round=12))
    assert b.p["boost_first"] > p1["boost_first"]


def test_events_from_fake_observation():
    E = SimpleNamespace
    obs = SimpleNamespace(
        player=0, tick=1300, round=12, opponent=SimpleNamespace(index=1),
        opponent_board=SimpleNamespace(towers=(SimpleNamespace(id=5, type_name="DartMonkey"),
                                               SimpleNamespace(id=6, type_name="BananaFarm"))),
        events=(E(kind=E(value="tower_upgraded"), tick=1210, player=1, data={"tower_id": 5, "cost": 300}),
                E(kind=E(value="tower_upgraded"), tick=1215, player=1, data={"tower_id": 6, "cost": 300}),
                E(kind=E(value="tower_sold"), tick=1220, player=1, data={"tower_id": 6, "value": 900}),
                E(kind=E(value="power_activated"), tick=1230, player=1,
                  data={"power": "TowerPower_Boost", "category": "Tower"}),
                E(kind=E(value="tower_placed"), tick=1240, player=0, data={"type": "TackTower", "cost": 300})),
        own_field_sends=((1250, "LeadGroup1", "Lead", 1, 6, True), (1100, "RedGroup1", "Red", 10, 10, True)))
    evs = B.events_from(None, obs, rush_first_spawn=1200, gd=None)
    kinds = [(e.kind, e.family, e.delay_ticks) for e in evs]
    assert ("purchase", "upgrade", 10) in kinds and ("sell", "sell_farm", 20) in kinds
    assert ("boost", "boost", 30) in kinds
    assert not any(e.kind == "purchase" and e.tick == 1215 for e in evs)  # the farm tier is economy
    assert not any(e.tick == 1240 for e in evs)  # our own act
    assert [e.family for e in evs if e.kind == "rush"] == ["Lead"]  # the eco Reds are no rush
    quiet = SimpleNamespace(**{**vars(obs), "events": ()})
    assert [e.kind for e in B.events_from(None, quiet, rush_first_spawn=1200, gd=None)] == ["silence", "rush"]


# ------------------------------------------------------------------------------------------------------------------
# the policy (pure)
# ------------------------------------------------------------------------------------------------------------------

def _menu():
    from bloonsim.match.actions import ActivatePower, PlaceTower, SellTower, UpgradeTower

    return Menu(upgrades=((0, 200.0, UpgradeTower(3, 0)), (0, 400.0, UpgradeTower(3, 0)), (1, 150.0, UpgradeTower(4, 1))),
                new_towers=((350.0, PlaceTower("TackTower", 50.0, 60.0)),),
                sells=((500.0, SellTower(9)), (700.0, SellTower(10))),
                boost=ActivatePower("TowerPower_Boost"))


def _view(tick, *, started=(), names=(), results=(), cash=300.0):
    from bloonsim.decision.reactions import ReactionView

    return ReactionView(tick=tick, lives=150, started=list(started), results=list(results), names=list(names),
                        cash=cash)


def test_policy_is_plain_data():
    t = _toy_types()[1]
    pol = OpponentPolicy(t, _menu(), band=2, latency_ticks=120, spend_fraction=0.8, cash_now=300.0, sellable=1200.0,
                         tick0=1000, name="sell_farms@120")
    blob = pickle.dumps(pol)
    assert b"MatchState" not in blob and b"GameData" not in blob
    back = pickle.loads(blob)
    assert back.key == pol.key == "type:sell_farms@l120s0.800" and pol.set_key("c|b") == "c|b|" + pol.key
    c = pol.fork_copy()
    c.decide(_view(1100, started=[40], names=["LeadGroup1"]))
    assert pol.trigger is None and c.trigger == 1100  # copies are independent


def test_policy_acts_after_latency():
    from bloonsim.match.actions import SellTower, UpgradeTower

    t = _toy_types()[1]  # sell_farms: sells to fund upgrades
    pol = OpponentPolicy(t, _menu(), band=2, latency_ticks=120, spend_fraction=0.8, cash_now=300.0, sellable=1200.0,
                         tick0=1000, name="x")
    assert not pol.idle
    assert pol.decide(_view(1006, started=[10], names=["RedGroup1"])) == []  # a pure eco wave: no trigger
    assert pol.trigger is None
    assert pol.decide(_view(1012, started=[40], names=["LeadGroup1"])) == [] and pol.trigger == 1012
    assert pol.decide(_view(1126)) == []  # 114 ticks in: before the latency
    acts = pol.decide(_view(1132, cash=300.0))
    # budget 0.8 x (300 + 1200) = 1200; the type's purchase family is upgrades only: both Dart tiers (600) + the
    # other tower (150) = 750, funded by the cash and one farm sell (300 + 500 >= 750): sells only as far as needed
    ups = [a for a in acts if isinstance(a, UpgradeTower)]
    sells = [a for a in acts if isinstance(a, SellTower)]
    assert ups == [UpgradeTower(3, 0), UpgradeTower(3, 0), UpgradeTower(4, 1)]
    assert sells == [SellTower(9)] and acts.index(SellTower(9)) < acts.index(UpgradeTower(3, 0))
    assert pol.fired and not pol.idle
    refused = [(UpgradeTower(4, 1), False, "insufficient_cash")]
    assert pol.decide(_view(1138, results=refused)) == [UpgradeTower(4, 1)]  # retried once
    assert pol.idle and pol.decide(_view(1144, results=refused)) == []


def test_policy_rebursts_and_new_tower_chain():
    """[overkill MODEL] a type with rebursts spends again after its gap (the menu items it bought are not bought
    twice) and a new tower it placed gets its chain once the view shows its id."""
    import dataclasses

    from bloonsim.match.actions import PlaceTower, UpgradeTower

    from bloonsim.decision.reactions import ReactionView

    t = dataclasses.replace(_toy_types()[0], rebursts=1, reburst_ticks=300, new_tiers=2)
    m = dataclasses.replace(_menu(), new_chains=(("TackTower", ((100.0, 0), (150.0, 0), (400.0, 1))),),
                            base_ids=frozenset({3, 4, 9, 10}))
    pol = OpponentPolicy(t, m, band=2, latency_ticks=10, spend_fraction=1.0, cash_now=200.0, sellable=0.0,
                         tick0=0, name="x", rush_tick=0)
    first = pol.decide(_view(12, cash=200.0))
    assert first == [UpgradeTower(3, 0)]  # 200 of cash: the first Dart tier only
    assert not pol.idle and not pol.wants_towers
    assert pol.decide(_view(18, cash=100.0)) == []  # before the gap
    second = pol.decide(_view(312, cash=1000.0))
    assert UpgradeTower(3, 0) in second and UpgradeTower(4, 1) in second
    assert PlaceTower("TackTower", 50.0, 60.0) in second and pol.wants_towers
    v = ReactionView(tick=318, lives=150, cash=300.0, towers=frozenset({3, 4, 9, 10, 77}))
    assert pol.decide(v) == [UpgradeTower(77, 0), UpgradeTower(77, 0)]  # new_tiers 2 of the chain
    assert not pol.wants_towers
    pol.decide(_view(324))
    assert pol.idle


def test_policy_no_reaction_is_idle():
    t = _toy_types()[3]
    pol = OpponentPolicy(t, _menu(), band=2, latency_ticks=10, spend_fraction=0.0, cash_now=300.0, sellable=0.0,
                         tick0=0, name="none")
    assert pol.idle and pol.decide(_view(100, started=[50], names=["LeadGroup1"])) == []


# ------------------------------------------------------------------------------------------------------------------
# the fork (Park, his field) and affordable_rushes
# ------------------------------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def park_match(gd):
    """A Park match driven to round 3: one Dart on both boards (as tests/decision/test_plan_planner.py)."""
    from bloonsim.decision.reactions import placement_candidates
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match

    cfg = MatchConfig(map_name="park", seed=7, core="cpp_full", loadouts=(Loadout(TOWERS), Loadout(TOWERS)))
    m = Match.new(cfg, gd)
    for p in (0, 1):
        c = placement_candidates(m.state, gd, p, ("DartMonkey",))
        assert c, "no Dart spot on Park"
        m.submit(p, [c[0][1]])
    m.run_until(round_start=3)
    return m


def _our_plan(state, gd, me=0):
    from bloonsim.decision.rushes import lattice_for_state

    lat = lattice_for_state(state, me, gd, cash=float(state.players[me].cash))
    plans = sorted(lat.plans(fractions=(1.0,)), key=lambda p: (float(p.cost), str(p.key)))
    return plans[0] if plans else None  # the cheapest: a rush that leaks but does not kill (no death-tick paths)


@pytest.mark.needs_game_data
def test_policy_in_fork_on_his_field(gd, park_match):
    """Our attack on his field (forker side = him, ``me`` = us): the no-reaction policy's fork equals the fork with
    ``his_reactions=()``; an upgrading type acts after its latency (his board gains tiers); one whose latency is past
    the horizon equals the no-reaction fork."""
    from bloonsim.decision.vulnfinder import VulnForker
    from bloonsim.opponent.policy import make_policy, menu_for

    park = park_match.state
    me, him, t = 0, 1, int(park.tick)
    plan = _our_plan(park, gd, me)
    if plan is None:
        pytest.skip("no affordable plan of ours on the park position")
    vf = VulnForker(park, him, gd, sim_s=20.0, require_native=False)  # a worktree may lack the built _cfull
    vf.plan_lives = tuple(int(p.lives) for p in park.players)
    end = t + 600
    bare = vf.run_plan((), plan, (), end, set_key="bare", me=me)
    assert not bare.error, bare.error
    types = {x.name: x for x in load_types()}
    menu = menu_for(park, him, gd, loadout=TOWERS)
    assert menu.upgrades, "his Dart has a next tier"
    kw = dict(band=0, cls=None, u_spend=0.99, tick0=t, loadout=TOWERS, rush_tick=int(plan.first_spawn_tick), menu=menu)
    none = make_policy(types["no_reaction"], park, him, gd, u_latency=0.5, **kw)
    o_none = vf.run_plan((), plan, (), end, set_key=none.set_key("none"), me=me, policy=none)
    assert not o_none.error, o_none.error
    # his side reads as the his_reactions=() fork (the two code paths, run_vuln vs KillFinder.run, differ only after a
    # death on this weak toy board: his death tick by ~11 ticks and so our cash at the end)
    assert (o_none.ours.lives, o_none.his.lives, o_none.his.def_steps) == (bare.ours.lives, bare.his.lives,
                                                                           bare.his.def_steps)
    assert abs(o_none.his.cash - bare.his.cash) < 1e-6
    up = types["upgrades_in_place"]
    fast = make_policy(up, park, him, gd, u_latency=0.5, **kw)
    fast.latency_ticks = 30
    o_fast = vf.run_plan((), plan, (), end, set_key=fast.set_key("fast"), me=me, policy=fast)
    assert not o_fast.error, o_fast.error
    assert o_fast.his.def_steps > bare.his.def_steps and o_fast.his.cash < bare.his.cash
    assert o_fast.his.lives >= bare.his.lives
    late = make_policy(up, park, him, gd, u_latency=0.5, **kw)
    late.latency_ticks = 10 ** 7
    o_late = vf.run_plan((), plan, (), end, set_key=late.set_key("late"), me=me, policy=late)
    assert (o_late.ours, o_late.his, o_late.end_tick, o_late.ticks) == (o_none.ours, o_none.his, o_none.end_tick,
                                                                        o_none.ticks)  # a no-op policy: same record
    assert fast.set_key("c") != late.set_key("c")  # set_key carries type + draw


@pytest.mark.needs_game_data
def test_affordable_rushes_on_planted_observation(gd, park_match):
    from bloonsim.opponent.sends import affordable_rushes, templates

    park = park_match.state
    obs = park_match.observe(0)
    him = 1
    rnd = int(obs.round)
    model = {"schema": "send_model/1", "templates": {str(rnd): [
        {"family": "RBG", "sends": [["GreenGroup1", 4, False, False]], "boost": "none", "cost_p50": 300,
         "share": 0.5}]}}
    tm = templates(rnd, model)
    assert tm and tm[0].family == "RBG" and len(tm[0].sends) == 4
    small = affordable_rushes(obs, park, gd, him=him, cash_hi=300.0, income=float(park.players[him].income),
                              boost_ready=False, send_model=model, max_plans=8)
    big = affordable_rushes(obs, park, gd, him=him, cash_hi=3000.0, income=float(park.players[him].income),
                            boost_ready=False, send_model=model, max_plans=8)
    assert small and big
    for rows, cash in ((small, 300.0), (big, 3000.0)):
        assert all(p.boost == "none" for p in rows)
        assert [p.rbe for p in rows] == sorted((p.rbe for p in rows), reverse=True)
        assert all(float(p.cost) <= cash + 6.0 * float(park.players[him].income) + 1e-6 for p in rows)
    assert max(p.rbe for p in big) > max(p.rbe for p in small)
    # the shipped send model loads and has templates for the early rounds
    assert templates(4) and all(t.sends for t in templates(4))
