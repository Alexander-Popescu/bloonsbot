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
              defender_towers=("SuperMonkey",))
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
