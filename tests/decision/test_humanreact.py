"""The human reaction model of the kill finder's defender (``bloonsim/decision/humanreact.py``, ROADMAP B8): the fit
from synthetic match records, the model's quantiles / back-off / catalogue rule, and the robust rule on the planted
lone-BFB position of ``test_robust.py`` (the class delay decides; the pro build places and pumps)."""

from __future__ import annotations

import pytest

from bloonsim.decision import humanreact as HR


def _rec(mid, actions, *, family_bloon="MOAB", defender_powers=("TowerPower_Boost",), sends=None):
    """A minimal pro-room record: player 0 sends one rush cluster at player 1 at tick 1000 (cost 2000)."""
    sends = sends or [{"p": 0, "tick": 1000, "cost": 2000.0, "eco": 0.0, "income_before": 500.0,
                       "cash_before": 2500.0, "bloon": family_bloon, "bloonset": f"{family_bloon}Group1",
                       "camo": False, "regen": False, "r": 15, "dt": 100}]
    return {"match_id": mid, "map": "park", "kind": "battles_tv_replay", "mode": "Arena", "ruleset": "Default",
            "room": {"name": "ZOMG Superdome"}, "ticks": [0, 9000], "rules": [],
            "players": [{"powers": []}, {"powers": list(defender_powers)}],
            "sends": sends, "lives": {"0": [[0, 150]], "1": [[0, 150]]},
            "actions": [{"p": 1, **a} for a in actions]}


def test_rush_reactions_classifies_the_defenders_window():
    rec = _rec("M1", [
        {"tick": 1100, "type": "TowerCommand", "tower_type": "HeliPilot"},  # control input: not the delay
        {"tick": 1201, "type": "PlaceTower", "tower_type": "DartlingGun"},
        {"tick": 1220, "type": "UpgradeTower", "tower_type": "DartlingGun"},
        {"tick": 1300, "type": "SellTower", "tower_type": "BananaFarm"},
        {"tick": 1400, "type": "ActivatePower", "power": "TowerPower_Boost", "category": "Tower"},
        {"tick": 1500, "type": "ActivatePower", "power": "EconomyPower_EcoBoost", "category": "Economy"},
        {"tick": 1600, "type": "UseAbility", "tower_type": "MonkeyAce"},
        {"tick": 9000, "type": "PlaceTower", "tower_type": "SniperMonkey"},  # outside the window
    ])
    (r,) = HR.rush_reactions(rec)
    assert r["family"] == "Blimp" and r["delay"] == 200  # first spawn = the send tick + 1 (a replay record)
    assert r["kinds"] == ["ability", "command", "place", "power", "sell_eco", "upgrade"]
    assert r["powers"] == ["TowerPower_Boost"] and r["placed"] == ["DartlingGun"]
    assert r["spend_actions"] == 5 and r["powers_held"] == ["TowerPower_Boost"]


def test_fit_quantiles_backoff_and_catalogue():
    recs = [_rec(f"B{i}", [{"tick": 1001 + 10 * i, "type": "UpgradeTower", "tower_type": "DartMonkey"}]
                 + ([{"tick": 1500, "type": "ActivatePower", "power": "TowerPower_Boost", "category": "Tower"}]
                    if i % 3 == 0 else []))
            for i in range(1, 31)]
    recs.append(_rec("R1", [{"tick": 1500, "type": "PlaceTower", "tower_type": "TackTower"}], family_bloon="Red"))
    recs.append(_rec("X1", [{"tick": 1500, "type": "PlaceTower", "tower_type": "TackTower"}]) | {"room": {"name": "MOAB Pit"}})
    data = HR.fit(recs, holdout=["B30"])
    assert data["matches"] == 30 and data["rushes"] == 30  # MOAB Pit is not a pro room; B30 held out
    m = HR.HumanReactionModel(data)
    blimp = data["classes"]["Blimp"]
    assert blimp["n"] == 29 and blimp["delay_samples"] == sorted(blimp["delay_samples"])
    assert m.delay("Blimp", 0.5) == blimp["delay_samples"][14] and m.delay("Blimp", 0.0) == 10
    assert m.delay_rank("Blimp", m.delay("Blimp", 0.5)) == pytest.approx(15 / 29)
    # RBG has one rush (< MIN_N): its row is the pooled one
    assert m.row("RBG") is data["all"] and m.delay("RBG", 0.5) == m.delay(None, 0.5)
    # the catalogue rule: upgrades always (income), Tower Boost holders used it in 9 of 29 rushes
    assert blimp["power_given_held"] == pytest.approx(9 / 29, abs=1e-4)
    assert m.reactions("Blimp", 0.25) == ("tower_boost", "red_hot_spikes", "income", "powers")
    assert m.reactions("Blimp", 0.5) == ("income",)
    kw = HR.finder_kwargs(m, cls="Blimp", q=0.5, min_freq=0.5, loadout=("BananaFarm", "TackTower", "DartMonkey"))
    assert kw["reactions"] == ("income",) and kw["reaction_delay"] == m.delay("Blimp", 0.5)
    assert dict(kw["delay_by_class"])["Blimp"] == kw["reaction_delay"] and kw["focus"] and kw["places"]
    # placement: the pooled row places TackTower once (R1), DartMonkey never: Tack first, the farm is not a defence
    assert HR.placement_order(m, None, ("BananaFarm", "DartMonkey", "TackTower")) == ("TackTower", "DartMonkey")
    # the Blimp row placed nothing: the loadout order decides among the defences
    assert kw["defender_towers"] == ("TackTower",)


def test_committed_model_loads():
    m = HR.load_model()
    assert m.data["rushes"] > 1000 and set(m.data["classes"]) >= {"RBG", "YP", "Blimp"}
    assert 0 < m.delay("Blimp", 0.5) < m.delay("Blimp", 0.9)
    assert "income" in m.reactions("Blimp")


def test_threat_class(gd):
    from bloonsim.analysis._core import SendOrder

    assert HR.threat_class([SendOrder("RedGroup1")] * 3, gd) == "RBG"
    assert HR.threat_class([SendOrder("RedGroup1"), SendOrder("MOABGroup1")], gd) == "Blimp"
    assert HR.threat_class([], gd) is None


# ---- the robust rule on the planted lone-BFB position (native forks) ----

def _native():
    from bloonsim import fast

    if not fast.available():
        pytest.skip("bloonsim._cfull is not built")


def test_class_delay_decides_the_robust_verdict(gd):
    """The planted lone boosted BFB (park r22, defender $3000, loadout Super Monkey): a defender that reacts only
    after the rush (a class delay past the horizon) cannot hold it: a robust kill; the pro model's Blimp delay with
    the pro build (place the Super Monkey, pump it) holds it: fragile. Same plan, same reactions."""
    _native()
    from bloonsim.decision.killfinder import KillBudget, find_kill

    from tests.decision.test_robust import BUD, _planted

    ms, plan = _planted(gd)
    assert HR.threat_class(plan.sends, gd) == "Blimp"
    kw = dict(gd=gd, attacker_cash=4000.0, reactions=("income",), reaction_delay=0, places=True, focus=True,
              defender_towers=("SuperMonkey",), pro_responses=False, burst_window=None)  # the class delay alone
    late = find_kill(ms, 1, [plan], KillBudget(**BUD), delay_by_class=(("Blimp", 6000),), **kw)
    assert late.verdict == "kill" and late.best.robust and late.best.reaction_delay == 6000, late.as_dict()
    pro = find_kill(ms, 1, [plan], KillBudget(**BUD), delay_by_class=(("Blimp", 174), ("RBG", 9999)), **kw)
    v = pro.evaluated[0]
    assert pro.verdict == "fragile" and v.robust is False and v.reaction_delay == 174, pro.as_dict()
    assert any(w == "place:SuperMonkey" for _, w in v.defender), v.defender
    # deterministic: the same call gives the same record
    again = find_kill(ms, 1, [plan], KillBudget(**BUD), delay_by_class=(("Blimp", 174), ("RBG", 9999)), **kw)
    a, b = again.as_dict(), pro.as_dict()
    a.pop("wall_s"), b.pop("wall_s")
    assert a == b


def test_focus_pumps_the_placed_tower(gd):
    _native()
    from bloonsim.decision.killfinder import KillBudget, find_kill

    from tests.decision.test_robust import BUD, _planted

    from bloonsim.decision.killfinder import KillFinder, _upgrades_dearest_first

    ms, plan = _planted(gd)
    kf = KillFinder(ms, 1, gd, reactions=("income",), focus=True)
    assert kf._new_towers(kf._ms) == [] and kf._recipe.ctor_kwargs["focus"] is True  # nothing placed in a fork yet
    ids = sorted(t.id for t in ms.sides[1].towers.values() if t.kind == "tower" and t.type_name != "BananaFarm")
    one = _upgrades_dearest_first(ms, gd, 1, 1e6, only=[ids[0]])
    assert one and {u.tower_id for u in one} == {ids[0]}  # the focus option spends on that tower only
    every = _upgrades_dearest_first(ms, gd, 1, 1e6)
    assert {u.tower_id for u in every} >= {u.tower_id for u in one}
    # in a fork the defender places the model's tower (the lone BFB: held right after it, no pumping needed)
    res = find_kill(ms, 1, [plan], KillBudget(**BUD), gd=gd, attacker_cash=4000.0, reactions=("income",),
                    reaction_delay=0, places=True, defender_forks=0, focus=True,
                    defender_towers=("SuperMonkey",))
    assert "place:SuperMonkey" in [x for _, x in res.evaluated[0].defender]


def test_powers_and_abilities_availability(gd):
    """``powers`` needs a defensive power besides Tower Boost / Red Hot Spikes; ``abilities`` a tower ability, or
    the income reaction (a purchase may bring one). The legacy reaction set is untouched by them."""
    _native()
    from bloonsim.decision.killfinder import REACTIONS, KillFinder

    from tests.decision.test_robust import _planted

    ms, _ = _planted(gd)
    kf = KillFinder(ms, 1, gd, reactions=("tower_boost", "powers", "abilities"))
    assert "powers" not in kf.reactions or kf._power_actions(kf._ms)
    with_income = KillFinder(ms, 1, gd, reactions=("income", "abilities"))
    assert "abilities" in with_income.reactions
    assert REACTIONS == ("tower_boost", "red_hot_spikes", "sell_buy")
    assert "delay_by_class" not in kf._recipe.ctor_kwargs and "focus" not in kf._recipe.ctor_kwargs
    # [T2] the legacy catalogue alone keeps the rule before: no pro response sets, no drip window
    assert kf.pro_responses == {} and kf.burst_window is None and kf.pro_sets() == ()


# ---- [T2, OVERHAUL_PLAN_2026-11-05] the pro response set and the drip rule ----

TABLE = {"schema": HR.RESPONSE_SCHEMA, "burst_window_ticks": 1922, "classes": {
    "BWZ": [[500.0, ["Bloonchipper", "IceTower"], [[100, "upgrade", "Bloonchipper", 1, ""]], "m1", 0, False],
            [5000.0, ["Bloonchipper"], [[50, "place", "Bloonchipper", -1, ""]], "m2", 0, False],
            [600.0, ["Ninja"], [[80, "upgrade", "Ninja", 0, ""]], "m3", 0, False],
            [550.0, ["Bloonchipper"], [], "m4", 3, False]],
    "Blimp": [[700.0, ["DartMonkey"], [[10, "power", "", -1, "TowerPower_Boost"]], "m5", 0, False]]}}


def test_select_responses_nearest_cash_and_loadout_first_and_no_empty():
    got = HR.select_responses(TABLE, "BWZ", 520.0, ("Bloonchipper", "IceTower"), n=2)
    assert got == [[[100, "upgrade", "Bloonchipper", 1, ""]], [[80, "upgrade", "Ninja", 0, ""]]]
    # a class with fewer non-empty rows than n pools every class
    assert len(HR.select_responses(TABLE, "Blimp", 700.0, (), n=4)) == 4


def test_response_sets_per_class_and_pooled():
    rs = HR.response_sets(TABLE, 520.0, ("Bloonchipper",), n=2)
    assert set(rs) == {"BWZ", "Blimp", ""}
    assert all(len(v) == 2 for v in rs.values())
    assert HR.response_sets(None, 1.0) == {}


def test_response_entry_ops():
    assert HR.response_entry({"type": "UpgradeTower", "tick": 120, "tower_type": "Ninja", "path": 1}, 100) == \
        [20, "upgrade", "Ninja", 1, ""]
    assert HR.response_entry({"type": "SellTower", "tick": 100, "tower_type": "BananaFarm"}, 100)[1] == "sell_eco"
    assert HR.response_entry({"type": "SellTower", "tick": 100, "tower_type": "Ninja"}, 100) is None
    assert HR.response_entry({"type": "SetTargeting", "tick": 100}, 100) is None


def test_insert_event_keeps_the_pending_part_sorted():
    from bloonsim.decision.killfinder import _insert_event

    ev = [(5, 0, 0, None, "a"), (10, 1, 0, None, "b"), (30, 2, 0, None, "c")]
    _insert_event(ev, 1, (20, 9, 0, None, "x"))
    assert [e[4] for e in ev] == ["a", "b", "x", "c"]


def test_drip_rule_and_pro_sets_without_a_base():
    from types import SimpleNamespace

    from bloonsim.decision.killfinder import KillFinder

    kf = KillFinder.__new__(KillFinder)
    kf.burst_window = 1922
    kf.pro_responses = {"": ((("1",),),) * 4}
    kf.reactions = ("sell_buy", "income")
    assert kf.is_drip(SimpleNamespace(purchase_ticks=(0, 11, 2736)))
    assert not kf.is_drip(SimpleNamespace(purchase_ticks=(0, 130)))
    kf.burst_window = None
    assert not kf.is_drip(SimpleNamespace(purchase_ticks=(0, 99999)))
    assert kf.pro_sets() == tuple((f"pro:{i}", "income") for i in range(4))


def test_committed_response_table_loads():
    t = HR.load_responses()
    if t is None:
        pytest.skip("human_responses.json absent")
    assert t["schema"] == HR.RESPONSE_SCHEMA and t["burst_window_ticks"] > 0
    assert sum(len(v) for v in t["classes"].values()) > 1000


@pytest.mark.parametrize("name,key,drip", [("m6:t9804", "20xBlackSpaced1+4xWhiteSpaced1|human|boost:first", True),
                                           ("m6:t14576", "6xZebraSpaced1+c+r|human|boost:first", False)])
def test_m6_kill_orders_are_not_robust_against_the_pro_responses(name, key, drip):
    """E10 match 6: both kill orders were 'robust' against the catalogue reactions and took 0 lives. Against the
    recorded pro responses at least one of the 4 holds (t9804's plan is also a drip: 2736 ticks > 1922)."""
    _native()
    lp = pytest.importorskip("tests.decision._live_positions")
    try:
        pos = lp.position(name)
    except Exception as e:  # noqa: BLE001 - the session is absent on this machine
        pytest.skip(f"{name}: {e}")
    from bloonsim.analysis._core import get_gd
    from bloonsim.decision.killfinder import KillFinder
    from bloonsim.decision.rushes import lattice_for_state

    fork, gd = pos.state, (getattr(pos, "gd", None) or get_gd(None))  # the match's own game data (ruleset)
    cash, income = float(fork.players[0].cash), float(fork.players[0].income)
    plan = None
    for c in (cash, 1560, 2970):
        lat = lattice_for_state(fork, 0, gd, cash=c, income=income, spacing_options="human,allout,spaced:2",
                                horizon_s=6.0, max_pairs=8, order="pro", boost_variants=True)
        plan = next((p for p in lat.plans(4096) if p.key == key), None)
        if plan is None:
            plan = next((q for p0 in lat.plans(4096) for q in lat.siblings(p0) if q.key == key), None)
        if plan is not None:
            break
    if plan is None:
        pytest.skip(f"{key} not in the lattice")
    reacts = ("tower_boost", "red_hot_spikes", "sell_buy", "income", "powers", "abilities")
    kf = KillFinder(fork, 1, gd, sim_s=60.0, reactions=reacts, attacker_cash=cash, reaction_delay=72,
                    robust_mode="single")
    assert kf.is_drip(plan) is drip
    f0 = kf.run(plan, ())
    assert f0.verdict == "kill"
    verdicts = [kf.run(plan, rs, leak_hint=f0.leak_tick).verdict for rs in kf.pro_sets()]
    assert len(verdicts) >= 4 and any(v != "kill" for v in verdicts), verdicts
