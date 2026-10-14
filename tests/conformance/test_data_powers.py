"""Power definitions and the Boosts Only power weapons: WORK_BREAKDOWN §2 WS1 "Powers"; research/powers.md §1, §6;
economy_and_rules.md §9; ES §9.1-9.4."""

from __future__ import annotations

import pytest

from ._support import find_tasks
from .research_tables import POWERS

pytestmark = pytest.mark.conformance

REGULAR = ("Tower", "Bloon", "Economy", "Sabotage", "Track")


def _usable(cat: str, name: str) -> bool:
    return cat in REGULAR and not name.endswith("MegaBoost")


# ---------------------------------------------------------------------------------------------------------------
# research vs raw data
# ---------------------------------------------------------------------------------------------------------------


def test_raw_power_inventory(raw):
    files = raw("PowerDefinitions/CacheList.json")["Files"]
    assert len(files) == 78
    cats = {f: raw(f"PowerDefinitions/{f}").get("Category", "") for f in files}
    usable = [f for f, c in cats.items() if _usable(c, f.removesuffix(".power"))]
    assert len(usable) == 65
    assert len(POWERS) == 65
    assert {p[0] for p in POWERS} == {f.removesuffix(".power") for f in usable}


@pytest.mark.parametrize("row", POWERS, ids=[p[0] for p in POWERS])
def test_raw_power_matches_research(raw, row):
    name, count, mn, mx = row
    d = raw(f"PowerDefinitions/{name}.power")
    assert (d["Count"], d["MinCooldown"], d["MaxCooldown"]) == (count, mn, mx)
    assert d.get("HasInitialCooldown", True) is (name != "TrackPower_Shield")


def test_raw_boost_weapons(raw):
    tb = raw("WeaponDefinitions/TowerPower/TowerPower_Boost.weapon")["Tasks"][0]
    assert (tb["Type"], tb["Range"], tb["PriorityLevel"], tb["Duration"]) == ("TowerModifier", 100000, 1, 12)
    assert (tb["ModifyNewlySpawnedTowers"], tb["ModifyMovingTowers"], tb["NumPersists"]) == (False, False, -1)
    assert tb["Modifier"] == {"Cooldown": [0.55556, 0], "FireDelay": [0.55556, 0]}
    bb = [t for t in raw("WeaponDefinitions/BloonPower/BloonPower_Boost.weapon")["Tasks"]
          if t["Type"] == "ApplyBloonSpawnModifier"][0]
    assert (bb["Duration"], bb["SpeedMultiplier"], bb["Affects"]) == (12, 1.2, "PlayerSent")
    assert "AffectsChildren" not in bb and "Persists" not in bb  # defaults true / -1 (ES §9.3)
    rhs_t = raw("TowerDefinitions/TrackPower_RedHotSpikes.tower")
    assert (rhs_t["LimitedAmount"], rhs_t["CanBePlacedOnPath"], rhs_t["PlacementRadius"]) == (3, True, 8)
    assert rhs_t["FireWeaponAndDestroy"] is True
    p = raw("WeaponDefinitions/TrackPower_RedHotSpikes/TrackPower_RedHotSpikes.weapon")["Tasks"][0]
    assert (p["Type"], p["NumPersists"], p["CollisionType"], p["RemoveOnRoundEnd"]) == \
        ("Projectile", 20, "Continual", False)
    assert p["Tasks"] == [{"Type": "Damage", "DamageType": "Plasma", "Amount": 1}]


# ---------------------------------------------------------------------------------------------------------------
# WS1: PowerDef
# ---------------------------------------------------------------------------------------------------------------


def test_power_inventory(gd):
    usable = [p for p in gd.powers.values() if _usable(p.category, p.type_name)]
    assert len(usable) == 65


@pytest.mark.parametrize("row", POWERS, ids=[p[0] for p in POWERS])
def test_power_def(gd, row):
    name, count, mn, mx = row
    p = gd.powers[name]
    assert (p.count, p.min_cooldown, p.max_cooldown) == (count, mn, mx)


def test_boosts_only_powers(gd):
    tb, bb, rhs = gd.powers["TowerPower_Boost"], gd.powers["BloonPower_Boost"], gd.powers["TrackPower_RedHotSpikes"]
    assert (tb.count, tb.max_cooldown, tb.min_cooldown) == (3, 30, 15)
    assert bb.min_cooldown == 10 and bb.max_cooldown == 30 and bb.count == 3
    assert (rhs.max_cooldown, rhs.min_cooldown, rhs.count) == (0, 0, 3)
    assert (tb.targeting_side, bb.targeting_side, rhs.targeting_side) == ("Self", "Opponent", "Self")
    assert (tb.placement_mode, rhs.placement_mode) == ("InstantUse", "Tower")
    assert rhs.tower_type == "TrackPower_RedHotSpikes"
    assert (tb.tower_type, tb.weapon) == ("TowerPower", "TowerPower_Boost.weapon")


def test_only_shield_has_no_initial_cooldown(gd):
    assert [n for n, p in sorted(gd.powers.items()) if not p.has_initial_cooldown] == ["TrackPower_Shield"]


def test_boost_weapon_specs(gd):
    tw = gd.weapons[("TowerPower", "TowerPower_Boost.weapon")]
    tm = find_tasks(tw.tasks, "TowerModifier")[0]
    # Range 100000 in the file; TowerModifier Range is read x 0.625 (ES §1.5)
    assert (tm.params["Range"], tm.params["PriorityLevel"], tm.params["Duration"]) == (62500, 1, 12)
    assert [list(v) for v in (tm.params["Modifier"]["Cooldown"], tm.params["Modifier"]["FireDelay"])] == \
        [[0.55556, 0], [0.55556, 0]]
    bw = gd.weapons[("BloonPower", "BloonPower_Boost.weapon")]
    sm = find_tasks(bw.tasks, "ApplyBloonSpawnModifier")[0]
    assert (sm.params["Duration"], sm.params["SpeedMultiplier"], sm.params["Affects"]) == (12, 1.2, "PlayerSent")
    rw = gd.weapons[("TrackPower_RedHotSpikes", "TrackPower_RedHotSpikes.weapon")]
    pr = find_tasks(rw.tasks, "Projectile")[0]
    assert (pr.params["NumPersists"], pr.params["CollisionType"], pr.params["RemoveOnRoundEnd"]) == \
        (20, "Continual", False)
    dm = find_tasks(pr.children, "Damage")[0]
    assert (dm.params["DamageType"], dm.params["Amount"]) == ("Plasma", 1)


def test_rhs_power_tower(gd):
    t = gd.towers["TrackPower_RedHotSpikes"]
    assert t.can_be_placed_on_path and not t.can_be_placed_on_land
    assert t.placement_radius == 8
    assert t.raw["LimitedAmount"] == 3
