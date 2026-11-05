"""The behaviour object (``decision/behaviour.py``, branch ``act-behaviour``; ``docs/ACTION_SPACE_SCOPING_2026-10-19.md``
§2.1 / §2.3 / §2.4, DESIGN.md "Behaviour"):

* the default behaviour's hash is pinned and reproduces main: its params equal the ``SearchConfig`` alias defaults,
  its power policy / prices equal the ``ReactionConfig`` defaults of main, ``bounds.json`` keeps only the opponent
  model while ``load_bounds`` still serves the moved blocks; the default ``PlanPrior`` is the lattice formula;
* ``preset("default,kill_save_payouts=0")`` / ``--ablate`` and ``b:<param>=<v>`` overrides reach the behaviour;
* the second behaviour ``test_alt`` (+ ``test_alt.npz``) changes plan order, threat order, reaction prices, eco
  choice, fix candidate order and spot picks (+ targeting) on the planted boards with no verdict change: the kill
  verdict, the threat verdicts and the spend gates hold;
* the hash and the hooks are identical in a second process; the behaviour code has no nondeterministic imports;
* the records stamp the behaviour hash (queries, declog).
"""

from __future__ import annotations

import ast
import json
import pathlib
import subprocess
import sys
from dataclasses import replace
from types import SimpleNamespace

import pytest

from bloonsim.decision.behaviour import (ALIASES, HOOKS, POLICY_BLOCKS, Behaviour, CheapPrior, PlanPrior,
                                         apply_behaviour, available, behaviour_for, load_behaviour,
                                         rank_eco_options)
from bloonsim.decision.config import SearchConfig, preset

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

REPO = pathlib.Path(__file__).resolve().parents[2]
#: sha256 of decision/behaviours/default.json (doc / note keys dropped; no weights): today's decisions
DEFAULT_HASH = "d67d84f9a3677718eea0cbe8299d9dcdb61f5db0be40f42047767eeae0555989"


def _spend_helpers():
    import importlib.util

    path = pathlib.Path(__file__).with_name("test_spend.py")
    spec = importlib.util.spec_from_file_location("_test_spend_helpers_b", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ------------------------------------------------------------------------------------------------------------------
# the default behaviour reproduces main
# ------------------------------------------------------------------------------------------------------------------

def test_default_hash_pinned_and_shape():
    b = load_behaviour("default")
    assert isinstance(b, Behaviour) and b.name == "default" and b.version == 1
    assert b.hash == DEFAULT_HASH, b.hash
    assert not b.fns and b.weights == b""
    assert {"default", "test_alt"} <= set(available())
    assert load_behaviour("default") is b  # cached per path
    assert isinstance(b.hooks, CheapPrior) and b.plan_prior == PlanPrior(0.25, 1.15)
    for hook in HOOKS:
        assert hasattr(b.hooks, hook), hook
    assert b.arbiter().name == "priority" and b.book() is None
    # the policy blocks in their old shape
    blocks = b.policy_blocks()
    assert set(blocks) == set(POLICY_BLOCKS)
    assert blocks["spend_policy"] == {"early_defence_round": 15, "counter_rush_race_margin_ticks": 60}
    assert blocks["lattice_policy"] == {"cheap_kills": 4}
    assert blocks["leak_tolerance"] == {"lives": "0:35,10:15,13:5,22:0", "max": 1000}
    assert blocks["power_policy"]["power_scarcity_price"] == 35 and blocks["power_policy"]["power_gate"] is True
    assert b.describe()["hash"] == DEFAULT_HASH


def test_aliases_agree_with_search_config_defaults():
    b = load_behaviour("default")
    sc = SearchConfig()
    for fld, key in ALIASES.items():
        assert key in b.params, key
        v = getattr(sc, fld)
        if v is not None:
            assert v == b.params[key], (fld, v, b.params[key])
    assert apply_behaviour(sc, b) == sc  # the default behaviour leaves the config equal to itself (None stays None)
    assert behaviour_for(sc) is b  # nothing overridden: the file's object
    alt3 = b.with_params({"spend.kill_save_payouts": 3, "spend.early_defence_round": 9})
    applied = apply_behaviour(sc, alt3)
    assert applied.kill_save_payouts == 3 and applied.early_defence_round is None  # resolved at the read site
    assert apply_behaviour(replace(sc, early_defence_round=0), alt3).early_defence_round == 9


def test_bounds_json_keeps_only_the_opponent_model():
    from bloonsim.decision.bounds import BOUNDS_PATH, load_bounds, tolerance_table
    from bloonsim.decision.reactions import ReactionConfig, power_policy

    raw = json.loads(BOUNDS_PATH.read_text())
    assert not (set(POLICY_BLOCKS) & set(raw)) and {"presets", "fit", "default_preset"} <= set(raw)
    served = load_bounds()
    b = load_behaviour("default")
    for k in POLICY_BLOCKS:
        assert served[k] == b.policy_blocks()[k], k
    assert tolerance_table()["lives"] == "0:35,10:15,13:5,22:0"
    # the power policy and the prices of main
    pp = power_policy()
    assert pp == power_policy(b) == power_policy("default")
    rc = ReactionConfig(**pp)
    bare = ReactionConfig()
    for f in ("price_power", "price_power_ranks", "price_target", "price_ability", "price_sell_buy",
              "price_sell_buy_per_sell", "price_buy", "price_buy_cost_div", "price_buy_per_sell", "target_modes"):
        assert getattr(rc, f) == getattr(bare, f), f
    assert rc.power_gate and rc.power_scarcity == 35.0 and rc.reserve_round == 17 and rc.eco_min_ratio == 0.035


def test_rank_eco_default_is_the_rule_of_main():
    """``rank_eco_options`` without a behaviour = the inline ranking ``_eco_sends`` had (throughput, menu position;
    the ``list`` choice by the prefer order)."""
    def opt(name, cost, inc, unlocked=True):
        return SimpleNamespace(bloonset=name, cost=cost, income_change=inc, unlocked=unlocked)

    menu = [opt("Red", 25.0, 1.0), opt("Blue", 40.0, 1.5), opt("White", 90.0, 3.0), opt("Lead", 90.0, 2.0),
            opt("Zebra", 150.0, 6.0, unlocked=False), opt("Pink", 60.0, 2.5)]
    obs = SimpleNamespace(send_menu=menu)
    know = SimpleNamespace(send_occupancy_s={"Red": 1.0, "Blue": 1.0, "White": 1.0, "Lead": 2.0, "Pink": 0.5})
    pol = SimpleNamespace(choice="throughput", prefer=(), min_eco_per_dollar=0.035, max_sends_per_decision=5)
    options = [o for o in menu if o.unlocked and o.cost > 0 and o.income_change > 0
               and o.income_change / o.cost >= pol.min_eco_per_dollar]
    pos = {o.bloonset: i for i, o in enumerate(menu)}
    want = sorted(options, key=lambda o: (-(o.income_change / know.send_occupancy_s[o.bloonset]), pos[o.bloonset]))
    assert [o.bloonset for o in rank_eco_options(obs, pol, know)] == [o.bloonset for o in want] == \
        ["Pink", "Blue", "Red"]  # White (3 / 90 = 0.033) is under the 0.035 ratio; Blue's throughput beats Red's
    lst = SimpleNamespace(choice="list", prefer=("Blue", "Red"), min_eco_per_dollar=0.035, max_sends_per_decision=5)
    assert [o.bloonset for o in rank_eco_options(obs, lst, know)] == ["Blue", "Red"]
    alt = load_behaviour("test_alt")  # cheapest first, ratio 0.03 lets Lead (0.022) stay out, White in
    assert [o.bloonset for o in rank_eco_options(obs, pol, know, behaviour=alt)] == ["Red", "Blue", "Pink", "White"]
    assert alt.hooks.eco_limit(pol) == 3 and load_behaviour("default").hooks.eco_limit(pol) == 5


# ------------------------------------------------------------------------------------------------------------------
# presets, ablations, overrides, validation
# ------------------------------------------------------------------------------------------------------------------

def test_preset_overrides_and_b_params_reach_the_behaviour():
    from bloonsim.eval.harness import variant_spec

    d = load_behaviour("default")
    cfg = preset("default,kill_save_payouts=0")
    b = behaviour_for(cfg)
    assert b.params["spend.kill_save_payouts"] == 0 and b.hash != d.hash and "kill_save_payouts=0" in b.name
    assert apply_behaviour(cfg, b).kill_save_payouts == 0
    # the harness ablation goes through preset(): the same path
    assert variant_spec("search:default", "kill_save_payouts=0") == "search:default,kill_save_payouts=0"
    bb = behaviour_for(preset(variant_spec("search:default", "kill_save_payouts=0").split(":", 1)[1]))
    assert bb.hash == b.hash
    # a behaviour parameter without an alias
    cfg2 = preset("default,b:plan_prior.speed_w=0.5,b:eco_choice.choice=cheapest")
    assert cfg2.behaviour_overrides == (("plan_prior.speed_w", "0.5"), ("eco_choice.choice", "cheapest"))
    b2 = behaviour_for(cfg2)
    assert b2.params["plan_prior.speed_w"] == 0.5 and b2.plan_prior == PlanPrior(0.5, 1.15)
    assert b2.params["eco_choice.choice"] == "cheapest" and b2.hash not in (d.hash, b.hash)
    assert behaviour_for(preset("default,b:plan_prior.speed_w=0.5,b:eco_choice.choice=cheapest")).hash == b2.hash
    with pytest.raises(KeyError):
        behaviour_for(preset("default,b:no_such.param=1"))
    # a named behaviour and the compute split
    cfg3 = preset("default,behaviour=test_alt")
    assert behaviour_for(cfg3).hash == load_behaviour("test_alt").hash
    assert preset("pool").rng_samples == 5 and preset("default").rng_samples == 1
    with pytest.raises(FileNotFoundError):
        load_behaviour("no_such_behaviour")


def test_load_refuses_a_tolerance_above_zero_from_round_22(tmp_path):
    d = load_behaviour("default")
    data = json.loads(json.dumps(d.data))
    data["leak_tolerance"]["lives"] = "0:35,10:15,13:5,22:3"
    p = tmp_path / "bad.json"
    p.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="round 22"):
        load_behaviour(p)
    data["leak_tolerance"]["lives"] = "0:35,10:15,13:5,22:0"
    data["spend"]["kill_save_payouts"] = 3
    q = tmp_path / "ok.json"
    q.write_text(json.dumps(data))
    ok = load_behaviour(q)
    assert ok.params["spend.kill_save_payouts"] == 3 and ok.hash != d.hash and ok.name == "default"
    # with_params on an unknown key is still coerced by spelling (None like)
    assert ok.with_params({"eco_choice.min_eco_per_dollar": "0.05"}).params["eco_choice.min_eco_per_dollar"] == 0.05


def test_hash_covers_params_and_weights_not_notes():
    d = load_behaviour("default")
    assert d.with_params({"plan_prior.note": "x"}).hash == d.hash  # a note is not behaviour
    assert d.with_params({"plan_prior.speed_w": 0.25}).hash == d.hash  # the same value: the same hash
    assert d.with_params({"plan_prior.speed_w": 0.3}).hash != d.hash
    alt = load_behaviour("test_alt")
    assert alt.weights and "plan_prior" in alt.fns and len(alt.fns["plan_prior"].model_hash) == 16
    assert alt.plan_prior.fn is alt.fns["plan_prior"] and alt.plan_prior.fn_hash == alt.fns["plan_prior"].model_hash


# ------------------------------------------------------------------------------------------------------------------
# the hooks on the planted boards: the alt behaviour changes orders, prices, choices, spots; never a verdict
# ------------------------------------------------------------------------------------------------------------------

@pytest.mark.needs_game_data
def test_default_prior_is_the_lattice_formula_and_alt_reorders_the_same_plans(gd):
    import test_killfinder as tk

    from bloonsim.decision.rushes import _score, lattice_for_state

    ms = tk.boards(gd, "park")[22]
    d, alt = load_behaviour("default"), load_behaviour("test_alt")
    plain = lattice_for_state(ms, 0, gd, cash=4000.0, max_variants=4, max_pairs=2).plans(10000)
    same = lattice_for_state(ms, 0, gd, cash=4000.0, max_variants=4, max_pairs=2, prior=d.plan_prior).plans(10000)
    assert [(p.key, p.prior) for p in plain] == [(p.key, p.prior) for p in same]
    # the formula is the one of main (rushes._score delegates to the default PlanPrior)
    lat_d = lattice_for_state(ms, 0, gd, cash=4000.0, max_variants=4, max_pairs=2, prior=d.plan_prior)
    v = next(iter(lat_d.by_key.values()))
    assert _score([(v, 2)], "none") == d.plan_prior.score([(v, 2)], "none") == PlanPrior().score([(v, 2)], "none")
    assert _score([(v, 2)], "first") == pytest.approx(_score([(v, 2)], "none") * 1.15)
    other = lattice_for_state(ms, 0, gd, cash=4000.0, max_variants=4, max_pairs=2, prior=alt.plan_prior).plans(10000)
    assert {p.key for p in other} == {p.key for p in plain}  # the lattice stays complete
    assert [p.key for p in other] != [p.key for p in plain]  # the order is the behaviour's
    by_key = {p.key: p for p in plain}
    assert sum(1 for p in other if p.prior != by_key[p.key].prior) > len(other) // 2
    # a plain float: the fn's float32 score, deterministic
    assert isinstance(other[0].prior, float)


@pytest.mark.needs_game_data
def test_alt_plan_order_changes_fork_order_not_the_kill_verdict(gd):
    import test_killfinder as tk

    from bloonsim.decision.queries import Budget, Query, QuerySpec
    from bloonsim.decision.rushes import lattice_for_state

    ms = tk.boards(gd, "park")[22]
    d, alt = load_behaviour("default"), load_behaviour("test_alt")
    out = {}
    for name, b in (("default", d), ("alt", alt)):
        lat = lattice_for_state(ms, 0, gd, cash=4000.0, max_variants=4, max_pairs=2, prior=b.plan_prior)
        plans = lat.plans(16)
        kw = dict(side=1, plans=plans, attacker_cash=4000.0, expand=lat.siblings,
                  reactions=("tower_boost", "red_hot_spikes", "sell_buy", "income"), reaction_delay=72, places=True,
                  defender_forks=3, refine_forks=0)
        q = Query.run(ms, QuerySpec("KILL", kw, Budget(24, 60000), query_id=f"KILL@{ms.tick}"), gd=gd, behaviour=b)
        out[name] = ([p.key for p in plans], q, plans)
        assert all(r.versions["behaviour_hash"] == b.hash for r in q.fork_records)
    assert out["default"][0] != out["alt"][0] and set(out["default"][0]) != set()
    assert out["default"][1].answer.verdict == out["alt"][1].answer.verdict
    # the fork order follows the plan order: the first forked plan (the baseline fork has none) is the first of
    # each list that is not pruned as a drip (T2: sends spanning longer than the pros' burst window are never
    # forked; the alt order puts 40xPinkSpaced1 first, a drip)
    from bloonsim.decision.humanreact import load_responses

    window = int((load_responses() or {}).get("burst_window_ticks") or 0)

    def rush(p):
        return window <= 0 or len(p.purchase_ticks) < 2 or \
            int(p.purchase_ticks[-1]) - int(p.purchase_ticks[0]) <= window

    first = {k: next(r.question["plan"]["key"] for r in v[1].fork_records if r.question.get("plan"))
             for k, v in out.items()}
    expected = {k: next(p.key for p in v[2] if rush(p)) for k, v in out.items()}
    assert first == expected


@pytest.mark.needs_game_data
def test_alt_threat_order_keeps_every_threat_verdict(gd):
    import test_vulnfinder as tv

    from bloonsim.decision.queries import Budget, Query, QuerySpec
    from bloonsim.decision.reactions import ReactionConfig, ReactionPolicy
    from bloonsim.decision.rushes import lattice_for_state

    ms = tv.board(gd, "base")
    me = 1
    d, alt = load_behaviour("default"), load_behaviour("test_alt")
    kw_lat = dict(cash=1500.0, max_variants=6, max_pairs=4, spacing_options="allout")
    base_plans = lattice_for_state(ms, 1 - me, gd, prior=d.plan_prior, **kw_lat).plans(12)
    # the same 12 plans in the alt prior's order (the 12-plan cut of the alt lattice would be another subset: the
    # truncation follows the order, which is the point of a prior; the verdict question is per plan)
    alt_rank = {p.key: i for i, p in enumerate(lattice_for_state(ms, 1 - me, gd, prior=alt.plan_prior,
                                                                 **kw_lat).plans(10000))}
    lists = {"default": base_plans, "alt": sorted(base_plans, key=lambda p: alt_rank[p.key])}
    reps = {}
    for name, b in (("default", d), ("alt", alt)):
        plans = lists[name]
        pol = ReactionPolicy(gd, me, ReactionConfig())
        kw = dict(me=me, plans=plans, policy=pol, opp_cash=1500.0, tolerance=15, sim_s=15.0,
                  next_decision=ms.tick + 6, period=6, stamp_delay=0, strip_attacker=False, escalate=2.0,
                  start_offsets="0", max_pairs=3)
        q = Query.run(ms, QuerySpec("THREAT", kw, Budget(400, None)), gd=gd, behaviour=b)
        assert q.complete, name
        reps[name] = ([p.key for p in plans], {v.plan.key: v.verdict for v in q.answer.vulns}, q.answer.safe)
    assert set(reps["default"][0]) == set(reps["alt"][0]) and reps["default"][0] != reps["alt"][0]
    assert reps["default"][1] == reps["alt"][1] and reps["default"][2] == reps["alt"][2]


@pytest.mark.needs_game_data
def test_alt_changes_reaction_prices_eco_choice_fix_order_and_spots_but_not_the_spend_gates(gd):
    from bloonsim.decision.actions import eco_options
    from bloonsim.decision.arena import strategy_config
    from bloonsim.decision.reactions import ReactionConfig, reaction_catalogue
    from bloonsim.decision.search import DefenceCandidate
    from bloonsim.maps_ai.book import BOOK_SIM_PATH, assign_targeting, load_book, side_spots
    from bloonsim.match.actions import PlaceTower

    H = _spend_helpers()
    d, alt = load_behaviour("default"), load_behaviour("test_alt")
    p0, ms0, obs0 = H._setup(gd, 18, 2000.0)
    p1, ms1, obs1 = H._setup(gd, 18, 2000.0, spec="default,behaviour=test_alt")
    assert p0.behaviour is d and p1.behaviour.hash == alt.hash and p1.name == "search:default@test_alt"
    assert p0.scfg == preset("default") and p0.scfg.kill_save_payouts == p1.scfg.kill_save_payouts == 2
    assert p0._spend_policy("early_defence_round") == p1._spend_policy("early_defence_round") == 15
    assert p0._tolerance(obs0) == p1._tolerance(obs1) == 5  # round 18: the table's 13:5 bucket, both behaviours
    # reaction prices: same catalogue keys, different prices
    meta = strategy_config("meta")
    c0 = reaction_catalogue(ms0, gd, 0, ReactionConfig.from_script(meta, live_policy=True, behaviour=d))
    c1 = reaction_catalogue(ms1, gd, 0, ReactionConfig.from_script(meta, live_policy=True, behaviour=alt))
    assert c0 and {r.key for r in c0} == {r.key for r in c1}
    assert {r.key: r.price for r in c0} != {r.key: r.price for r in c1}
    assert all(r.price == d.hooks.reaction_price(r.kind, power=r.power) for r in c0 if r.kind == "power")
    assert all(r.price == alt.hooks.reaction_price(r.kind, power=r.power) for r in c1 if r.kind == "power")
    # eco choice: the alt ranks cheapest first with its own ratio
    o0 = eco_options(obs0, p0.cfg.eco, p0.knowledge, behaviour=d)
    o1 = eco_options(obs1, p1.cfg.eco, p1.knowledge, behaviour=alt)
    assert o0[0] and o1[0] and o0[1] and o0[1] != o1[1] and set(o1[1]) >= set(o0[1])
    assert o0 == eco_options(obs0, p0.cfg.eco, p0.knowledge)  # the default = the policy's own ranking
    # fix candidate order: plan prefixes first under the alt, (cost, label) under the default
    cands = [DefenceCandidate(actions=(PlaceTower("Bloonchipper", 1.0, 1.0),), cost=300.0, label="new:a"),
             DefenceCandidate(actions=(PlaceTower("Bloonchipper", 2.0, 2.0),), cost=900.0, label="plan:1",
                              kind="plan", steps=(1,)),
             DefenceCandidate(actions=(PlaceTower("Bloonchipper", 3.0, 3.0),), cost=100.0, label="up:b")]
    assert [c.label for c in d.hooks.fix_rank(cands)] == ["up:b", "new:a", "plan:1"]
    assert [c.label for c in alt.hooks.fix_rank(cands)] == ["plan:1", "up:b", "new:a"]
    # spots: the alt plays book_sim.json's picks (and their targeting); the default the book
    side = p0.info.my_map_side
    chip = next(s for s in p0.cfg.build if s.kind == "place" and s.tower == "Bloonchipper")
    book_xy = side_spots(load_book(), "park", side)["Bloonchipper"][0]
    sim_xy = side_spots(load_book(BOOK_SIM_PATH), "park", side)["Bloonchipper"][0]
    assert book_xy != sim_xy
    assert p0._choose_spot(obs0, chip) == book_xy and p1._choose_spot(obs1, chip) == sim_xy
    picks = load_book(BOOK_SIM_PATH)["simscore"]["picks"]["park"][side]
    assert p0._book_targeting == {} and p1._book_targeting == assign_targeting(load_book(BOOK_SIM_PATH), "park", side,
                                                                                 p1.cfg.build)
    assert p1._book_targeting[chip.ref] == picks[0]["targeting"]
    # the spend gates hold: the planted BFB threat buys the same fix at the same tick under both
    price = p0.knowledge.place_cost("Bloonchipper")
    outs = {}
    for name, spec in (("default", "default"), ("alt", "default,behaviour=test_alt")):
        p, _, obs = H._setup(gd, 18, price + 50.0, spec=spec)
        cand, _ = H._bfb_threat(gd, p, obs, buy_in=212)
        held = p._spend(obs, [], [])
        due = p._need.needed_by - p.scfg.fix_lead_ticks
        bought = p._spend(replace(obs, tick=due), [], [])
        outs[name] = (H._kinds(held), H._kinds(bought)[:1], bought[0].action if bought else None, p._need)
    assert outs["default"] == outs["alt"]
    assert outs["alt"][1] == [("place", "PlaceTower")] and outs["alt"][3] is None


@pytest.mark.needs_game_data
def test_pro_book_switch_places_the_pro_spot(gd, tmp_path, monkeypatch):
    """[pro-book] ``spot_rank.book = "pro"`` reads ``book_pro.json`` (``maps_ai/probook.py``): a pro book built
    from two top-100 placements of the first Chipper on a spot off ``book.json`` makes ``_choose_spot`` return it;
    the default keeps the book; a missing pro book is an error."""
    from bloonsim.maps_ai import book as B
    from bloonsim.maps_ai.probook import GameGeometry, build_pro_book

    H = _spend_helpers()
    p0, _, obs0 = H._setup(gd, 18, 2000.0)
    side = p0.info.my_map_side
    chip = next(s for s in p0.cfg.build if s.kind == "place" and s.tower == "Bloonchipper")
    book_xy = B.side_spots(B.load_book(), "park", side)["Bloonchipper"][0]
    sx, sy = B.side_spots(B.load_book(B.BOOK_SIM_PATH), "park", side)["Bloonchipper"][0]  # legal, off the book
    rows = [{"match_id": m, "slot": 0, "map": "park", "side": side, "tower": "Bloonchipper", "ordinal": 0,
             "x": sx + dx, "y": sy, "r": 2, "dt": 0, "rank": 7, "weight": 1.0, "kept": True, "final_tiers": [2, 0],
             "targeting_modes": ["Strong"]} for m, dx in (("a", -1.0), ("b", 1.0))]
    pro = build_pro_book(rows, B.load_book(B.BOOK_SIM_PATH), GameGeometry(gd), maps=["park"])
    path = tmp_path / "book_pro.json"
    monkeypatch.setattr(B, "BOOK_PRO_PATH", path)
    with pytest.raises(FileNotFoundError):
        H._setup(gd, 18, 2000.0, spec="default,b:spot_rank.book=pro")
    B.save_book(pro, path)
    pro_xy = B.side_spots(B.load_book(path), "park", side)["Bloonchipper"][0]
    assert pro_xy == (sx, sy) and pro_xy != book_xy
    assert pro["pro"]["clusters"]["park"][side]["Bloonchipper"][0]["side_source"] == "data"
    p1, _, obs1 = H._setup(gd, 18, 2000.0, spec="default,b:spot_rank.book=pro")
    assert p1.behaviour.book() is B.load_book(path) and p0.behaviour.book() is None
    assert p0._choose_spot(obs0, chip) == book_xy and p1._choose_spot(obs1, chip) == pro_xy
    with pytest.raises(ValueError, match="spot_rank.book"):
        load_behaviour("default").with_params({"spot_rank.book": "bogus"})


@pytest.mark.needs_game_data
def test_book_targeting_follow_up_sets_the_pick_mode_once(gd):
    from bloonsim.maps_ai.book import BOOK_SIM_PATH, load_book
    from bloonsim.match.actions import SetTargeting
    from bloonsim.match.match import match_info
    from bloonsim.match.observation import build_observation
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.match.config import Loadout, MatchConfig

    META = ("Bloonchipper", "BananaFarm", "MonkeyApprentice")
    cfg = MatchConfig(map_name="park", loadouts=(Loadout(META), Loadout(META)), seed=1)
    p = SearchPlayer(preset("default,behaviour=test_alt"), gd=gd)
    side = match_info(build_state(Scenario(config=cfg, round=5, time_into_round=0.0, players=(
        PlayerSpec(cash=0.0, income=300.0, lives=150), PlayerSpec(cash=0.0, income=300.0, lives=150)),
        natural_waves="none"), gd), gd, 0).my_map_side
    pick = load_book(BOOK_SIM_PATH)["simscore"]["picks"]["park"][side][0]
    x, y = pick["spot"]
    sc = Scenario(config=cfg, round=5, time_into_round=0.0, players=(
        PlayerSpec(cash=0.0, income=300.0, lives=150, towers=(TowerSpec("Bloonchipper", x, y),)),
        PlayerSpec(cash=0.0, income=300.0, lives=150)), natural_waves="none")
    ms = build_state(sc, gd)
    p.reset(match_info(ms, gd, 0))
    obs = build_observation(ms, gd, 0, ms.config.visibility[0], ms.tick)
    tid = next(t.id for t in obs.my_board.towers if t.type_name == "Bloonchipper")
    p._refs[pick["ref"]] = tid
    assert p._book_targeting[pick["ref"]] == pick["targeting"]
    out = p._book_targeting_pending(obs)
    tv = p._tower_view(obs, pick["ref"])
    if tv.targeting == pick["targeting"]:
        assert out == []
    else:
        assert len(out) == 1 and out[0].kind == "target" and out[0].action == SetTargeting(tid, pick["targeting"])
    assert p._book_targeting_pending(obs) == []  # once
    # a default player never does this
    q = SearchPlayer(preset("default"), gd=gd)
    q.reset(match_info(ms, gd, 0))
    assert q._book_targeting == {} and q._book_targeting_pending(obs) == []


# ------------------------------------------------------------------------------------------------------------------
# stamps, determinism, static rules
# ------------------------------------------------------------------------------------------------------------------

@pytest.mark.needs_game_data
def test_records_stamp_the_behaviour_hash(gd):
    from bloonsim.decision.declog import MemorySink, versions
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.match.match import match_info
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state
    from bloonsim.match.config import Loadout, MatchConfig

    d = load_behaviour("default")
    plain = versions(preset("default"))
    assert len(plain["behaviour_hash"]) == 16  # the placeholder of a bare config (declog)
    assert versions(preset("default"), behaviour=d)["behaviour_hash"] == DEFAULT_HASH
    assert versions(preset("default"), behaviour=d)["compute_hash"] == plain["compute_hash"]
    META = ("Bloonchipper", "BananaFarm", "MonkeyApprentice")
    cfg = MatchConfig(map_name="park", loadouts=(Loadout(META), Loadout(META)), seed=1)
    ms = build_state(Scenario(config=cfg, round=5, time_into_round=0.0,
                              players=(PlayerSpec(cash=0.0, income=300.0, lives=150),
                                       PlayerSpec(cash=0.0, income=300.0, lives=150)), natural_waves="none"), gd)
    p = SearchPlayer(preset("default,behaviour=test_alt"), gd=gd)
    p.log_sink = MemorySink()
    p.reset(match_info(ms, gd, 0))
    assert p.log is not None and p.log.versions["behaviour_hash"] == load_behaviour("test_alt").hash
    assert p.log.versions["behaviour_hash"] != DEFAULT_HASH


def test_same_hash_and_hooks_in_a_second_process():
    code = (
        "import json, sys\n"
        "from types import SimpleNamespace as N\n"
        "from bloonsim.decision.behaviour import load_behaviour, rank_eco_options\n"
        "from bloonsim.decision.reactions import power_policy\n"
        "d, a = load_behaviour('default'), load_behaviour('test_alt')\n"
        "menu = [N(bloonset='Red', cost=25.0, income_change=1.0, unlocked=True),"
        " N(bloonset='Blue', cost=40.0, income_change=1.5, unlocked=True),"
        " N(bloonset='Pink', cost=60.0, income_change=2.5, unlocked=True)]\n"
        "pol = N(choice='throughput', prefer=(), min_eco_per_dollar=0.035, max_sends_per_decision=5)\n"
        "eco = [o.bloonset for o in rank_eco_options(N(send_menu=menu), pol, None, behaviour=a)]\n"
        "print(json.dumps({'d': d.hash, 'a': a.hash, 'fn': a.fns['plan_prior'].model_hash,"
        " 'pp': sorted((k, str(v)) for k, v in power_policy(a).items()), 'eco': eco,"
        " 'prior': a.plan_prior.score([(N(rbe=100, cost=50.0, speed=1.2, camo=False, regrow=False), 3)], 'first')}))\n")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=str(REPO), timeout=120)
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout.strip().splitlines()[-1])
    from bloonsim.decision.reactions import power_policy

    a = load_behaviour("test_alt")
    menu = [SimpleNamespace(bloonset="Red", cost=25.0, income_change=1.0, unlocked=True),
            SimpleNamespace(bloonset="Blue", cost=40.0, income_change=1.5, unlocked=True),
            SimpleNamespace(bloonset="Pink", cost=60.0, income_change=2.5, unlocked=True)]
    pol = SimpleNamespace(choice="throughput", prefer=(), min_eco_per_dollar=0.035, max_sends_per_decision=5)
    here = {"d": DEFAULT_HASH, "a": a.hash, "fn": a.fns["plan_prior"].model_hash,
            "pp": [list(x) for x in sorted((k, str(v)) for k, v in power_policy(a).items())],
            "eco": [o.bloonset for o in rank_eco_options(SimpleNamespace(send_menu=menu), pol, None, behaviour=a)],
            "prior": a.plan_prior.score([(SimpleNamespace(rbe=100, cost=50.0, speed=1.2, camo=False, regrow=False),
                                          3)], "first")}
    assert got == here


def test_behaviour_code_has_no_nondeterministic_imports_or_hash_calls():
    """The static rule of ``tests/conformance/test_registries.py`` (which scans this file too) spelled out for the
    behaviour code: no ``random`` / ``time`` / ``uuid`` / ``datetime`` / ``secrets``, no ``numpy.random``, no
    builtin ``hash()`` (salted per process)."""
    src = REPO / "bloonsim" / "decision" / "behaviour.py"
    tree = ast.parse(src.read_text())
    bad = []
    for node in ast.walk(tree):
        names = []
        if isinstance(node, ast.Import):
            names = [a.name.split(".")[0] for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names = [node.module.split(".")[0]]
        bad += [n for n in names if n in {"random", "time", "uuid", "datetime", "secrets"}]
        if isinstance(node, ast.Attribute) and node.attr == "random" and isinstance(node.value, ast.Name) \
                and node.value.id in ("np", "numpy"):
            bad.append("numpy.random")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "hash":
            bad.append("hash()")
    assert bad == []
    # the behaviour files are plain JSON with sorted, finite scalars; the weights are float32
    for name in available():
        b = load_behaviour(name)
        assert all(isinstance(v, (int, float, str, bool, tuple)) or v is None for v in b.params.values()), name
        for fn in b.fns.values():
            # a linear score function has `w`; a net bundle (train-value's margin_v1, train-optype's classify)
            # holds nets of layers
            if hasattr(fn, "w"):
                ws = [fn.w]
            else:
                nets = fn.nets.values() if hasattr(fn, "nets") else [fn.net]
                ws = [layer.w for n in nets for layer in n.layers]
            assert ws and all(w.dtype.name == "float32" for w in ws), name


def test_plain_keys_are_documented_and_absent_from_champion_0():
    """[dec-eco-target] Every plain key of the eco rungs is a row of the module doc's plain-key table, and champion
    0 (``default.json``) has none of them (its digest pins hold)."""
    import bloonsim.decision.behaviour as B

    doc = B.__doc__ or ""
    table = doc.split("**Plain keys**", 1)[1].split("**Aliases.**", 1)[0]
    keys = ("eco.above_fix_hold", "eco.in_danger", "eco.floor", "eco.target")
    for k in keys:
        assert f"| ``{k}`` |" in table, k
    d = load_behaviour("default")
    assert all(d.get(k) is None for k in keys)
    raw = json.loads((B.BEHAVIOURS_DIR / "default.json").read_text())
    assert "target" not in (raw.get("eco") or {}) and "eco.target" not in raw
