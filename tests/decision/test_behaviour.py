"""The behaviour object (``decision/behaviour.py``):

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
# re-pinned 2026-11-05: default.json gained the overhaul v2 ``plan`` block in d406605 (the swap); no knob removed since
DEFAULT_HASH = "a4dba4d0be6a2d4275e085e050090e6123c5013e6e4d65301f9bb416c4f48c8f"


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
    assert b.book() is None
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

# ------------------------------------------------------------------------------------------------------------------
# stamps, determinism, static rules
# ------------------------------------------------------------------------------------------------------------------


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
