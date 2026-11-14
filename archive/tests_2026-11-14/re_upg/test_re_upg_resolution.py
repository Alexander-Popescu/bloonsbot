"""[RE-UPG] The binary upgrade model (CTowerFactory::ApplyUpgrade @0x1000a270a and friends, traced statically in
BTDB-Steam 6.24) and the settled knobs. Stat values are pinned from the 6.24 data under the default policy."""

from __future__ import annotations

import pytest

from bloonsim.data.upgrades import ResolutionPolicy, resolve_tower
from bloonsim.unknowns import UnknownsConfig

BIN = ResolutionPolicy()


def _r(gd, tower, p1, p2, seq=None):
    return resolve_tower(gd, tower, seq if seq is not None else (0,) * p1 + (1,) * p2, BIN)


def _w(r, file):
    return next(w for w in r.weapons if w is not None and w.file == file)


def _tasks(w, typ):
    return [t for t in w.walk() if t.type == typ]


# ---------------------------------------------------------------- knob defaults


def test_defaults_are_the_confirmed_values():
    u = UnknownsConfig()
    assert u.upgrade_swap_replay == "binary"
    assert u.rmuc_counters == "before"
    assert u.select_by_type_siblings == "dfs_first"
    assert u.adjust_non_numeric == "binary"
    assert u.adjust_absent_field == "insert"
    assert u.nested_replace == "deep_merge"
    assert u.weapon_on_swap == "new_weapon_idle"
    assert u.aura_changes_stat_rule == "non_identity"
    assert u.apply_to_user_tower_default is False
    assert u.sell_value_basis == "total_spent"
    assert ResolutionPolicy.from_unknowns(u) == BIN


# ---------------------------------------------------------------- mechanics


def test_multipliers_baked_into_the_stat(gd):
    """CooldownTime *= CooldownTimeMultiplier at upgrade time; the key itself is not kept (Create never reads it)."""
    w = _w(_r(gd, "Bloonchipper", 0, 3), "Bloonchipper.weapon")
    assert "CooldownTimeMultiplier" not in w.params and "FireDelayTimeMultiplier" not in w.params
    assert w.params["CooldownTime"] == pytest.approx(0.27 * 0.33)
    assert w.params["FireDelayTime"] == pytest.approx(0.03 * 0.33)


def test_multipliers_compound_across_a_swap(gd):
    """Bloonchipper 1/3: Suckier x0.75 is replayed onto the fresh weapon, then the p2t3 x0.33 multiplies again."""
    w = _w(_r(gd, "Bloonchipper", 1, 3), "Bloonchipper.weapon")
    assert w.params["CooldownTime"] == pytest.approx(0.27 * 0.75 * 0.33)


def test_swap_replays_owned_upgrades_in_file_order(gd):
    """Ring of Fire (Tack p1t4) gets the three earlier path-1 cooldown cuts replayed: 1.3242857 -> 0.2022857."""
    w = _w(_r(gd, "TackTower", 4, 0), "RingOfFire.weapon")
    assert w.params["CooldownTime"] == pytest.approx(0.2022857, abs=1e-6)
    assert w.params["TargetRange"] == 80 * 0.625  # world units (ES §1.5)


@pytest.mark.parametrize("seq", [(0, 0, 0, 0, 1), (0, 1, 0, 0, 0), (1, 0, 0, 0, 0)])
def test_task_rmuc_uses_weapon_taskupgrade_counters(gd, seq):
    """RoF's AoE range fix-up [0,1] is checked at tree build against the weapon's own TaskUpgrade counters, so it
    holds in every order (90 = 80 + Extra Range)."""
    w = _w(resolve_tower(gd, "TackTower", seq, BIN), "RingOfFire.weapon")
    assert _tasks(w, "AreaOfEffect")[0].params["Range"] == 90 * 0.625  # ES §1.5


def test_select_by_type_is_dfs_first(gd):
    """Enhanced Freeze adjusts only the first StatusEffect (the Ice status), not its siblings."""
    w = _w(_r(gd, "IceTower", 1, 0), "IceTower.weapon")
    st = _tasks(w, "StatusEffect")
    assert st[0].params["Status"] == "Ice" and st[0].params["Duration"] == pytest.approx(2.0)
    assert "Duration" not in st[1].params
    assert st[2].params["Duration"] == pytest.approx(1.428)


def test_rmuc_before_purchase_is_order_dependent_for_cobra(gd):
    """Bloon Adjustment (p1t2) has a TowerUpgrade needing path 2 >= 1 *before* the purchase."""
    a = resolve_tower(gd, "CobraMonkey", (1, 0, 0), BIN)
    b = resolve_tower(gd, "CobraMonkey", (0, 0), BIN)
    msg = "TowerUpgrade RequiresMinUpgradeCounters [0, 1] not met"
    assert any(msg in m for m in b.noop_ops)
    assert not any(msg in m for m in a.noop_ops)


def test_tower_targetrange_adjust_is_ignored(gd):
    """ApplyTowerUpgrade never reads TargetRange (Monkey Town / MIB)."""
    r = _r(gd, "MonkeyVillage", 3, 0)
    assert "TargetRange" not in r.tower_fields
    assert any("TargetRange is not read" in m for m in r.noop_ops)


def test_targeting_mode_appends_available_modes(gd):
    """Reactor (TargetingMode Submerged) appends First, Last, Close, Strong, Submerged to the list Submerge and
    Support already appended (AddAvailableTargetMode @0x1000a54b8 is a plain push_back)."""
    r = _r(gd, "MonkeySub", 4, 0)
    modes = ["First", "Last", "Close", "Strong", "Submerged"]
    assert list(r.tower_fields["AvailableTargetModes"]) == modes + modes
    assert r.tower_fields["TargetingMode"] == "Submerged"


def test_village_modifier_pairs_inserted(gd):
    mod = _tasks(_r(gd, "MonkeyVillage", 1, 0).weapons[0], "TowerModifier")[0].params["Modifier"]
    assert mod["TargetRange"] == [1.15, 0]


def test_bank_deposits_63_in_every_order(gd):
    for seq in [(0, 0, 1, 1, 1), (1, 1, 1, 0, 0), (0, 1, 1, 1, 0)]:
        assert _w(resolve_tower(gd, "BananaFarm", seq, BIN), "MonkeyBank.weapon").params["MaxShots"] == 63


def test_aura_changes_stat_threshold():
    """CombineModifiers @0x10016d59c: |f(100) - 100| > 0.01."""
    from bloonsim.engine.modifiers import _changes_stat

    assert not _changes_stat("TargetRange", (1.0, 0))
    assert not _changes_stat("TargetRange", (1.0, 0.005))
    assert _changes_stat("TargetRange", (1.15, 0))
    assert _changes_stat("PoppingPower", (1, 1))


def test_allowed_target_modes_base_list(gd):
    from types import SimpleNamespace

    from bloonsim.match.match import allowed_target_modes

    ms = SimpleNamespace(config=SimpleNamespace(unknowns=UnknownsConfig()))

    def modes(t, seq=()):
        return allowed_target_modes(ms, gd, SimpleNamespace(type_name=t, upgrade_seq=seq))

    assert modes("DartMonkey") == ("First", "Last", "Close", "Strong")
    assert modes("TackTower") == ("AnyInRange",)  # Create: [TargetingMode] when not one of the four
    assert "Submerged" in modes("MonkeySub", (0, 0, 0))


def test_sell_value_is_f32_total_spent(gd):
    from types import SimpleNamespace

    from bloonsim.engine.towers import sell_value

    v = sell_value(SimpleNamespace(total_spent=1234.0), gd, 1, unknowns=UnknownsConfig())
    assert v == int(1234 * float(gd.rules.sell_price_modifier))


# ---------------------------------------------------------------- tier 3/4 stats (natural order)


def test_bloonchipper_tier34(gd):
    w = _w(_r(gd, "Bloonchipper", 4, 0), "BloonchipperZomg.weapon")
    assert w.params["CooldownTime"] == pytest.approx(0.2025) and w.params["TargetRange"] == 110 * 0.625
    assert _tasks(w, "StatusEffect")[0].params["Amount"] == 3
    w = _w(_r(gd, "Bloonchipper", 0, 4), "BloonchipperSupaVac.weapon")
    assert w.params["CooldownTime"] == 40.0


def test_apprentice_tier34(gd):
    r = _r(gd, "MonkeyApprentice", 4, 0)
    w = _w(r, "Whirlwind.weapon")
    assert w.params["CooldownTime"] == pytest.approx(1.55)
    assert _tasks(w, "Projectile")[0].params["NumPersists"] == 70
    assert _w(r, "MonkeyApprentice.weapon").params["CooldownTime"] == pytest.approx(0.885714, abs=1e-6)
    w = _w(_r(gd, "MonkeyApprentice", 0, 3), "Fireball.weapon")
    assert _tasks(w, "AreaOfEffect")[0].params["Range"] == 72 * 0.625  # ES §1.5


def test_banana_farm_tier34(gd):
    assert _r(gd, "BananaFarm", 3, 0).weapons[0].params["MaxShots"] == 15
    assert _r(gd, "BananaFarm", 4, 0).weapons[0].params["MaxShots"] == 6
    bank = _w(_r(gd, "BananaFarm", 0, 4), "MonkeyBank.weapon")
    assert (bank.params["MaxShots"], bank.params["MaxMoney"]) == (100, 20000)
    assert bank.params["InterestMultiplier"] == pytest.approx(1.2)


def test_dartling_tier34(gd):
    w = _w(_r(gd, "DartlingGun", 4, 0), "RayOfDoom.weapon")
    assert w.params["CooldownTime"] == pytest.approx(0.033333, abs=1e-6)
    w = _w(_r(gd, "DartlingGun", 3, 0), "DartlingGun.weapon")
    assert w.params["CooldownTime"] == pytest.approx(0.086)
    assert _tasks(w, "Projectile")[0].params["NumPersists"] == 13
    w = _w(_r(gd, "DartlingGun", 0, 4), "RocketStormRockets.weapon")
    assert _tasks(w, "MultiFire")[0].params["FireCount"] == 100


def test_super_monkey_tier34(gd):
    w = _w(_r(gd, "SuperMonkey", 3, 0), "SunGod.weapon")
    assert w.params["TargetRange"] == 140.0 * 0.625 and w.params["CooldownTime"] == pytest.approx(0.068)
    assert _tasks(w, "Projectile")[0].params["NumPersists"] == 15
    w = _w(_r(gd, "SuperMonkey", 0, 4), "TechTerrorLeft.weapon")
    assert w.params["CooldownTime"] == pytest.approx(0.017)
    assert _tasks(w, "Projectile")[0].params["NumPersists"] == 6


def test_ninja_tier34(gd):
    w = _w(_r(gd, "NinjaMonkey", 4, 0), "DoubleShot.weapon")
    assert w.params["CooldownTime"] == pytest.approx(0.375)
    assert _tasks(w, "MultiFire")[0].params["FireCount"] == 5
    w = _w(_r(gd, "NinjaMonkey", 0, 4), "FlashBomb.weapon")
    assert _tasks(w, "AreaOfEffect")[0].params["MaxTargets"] == 150
    assert _tasks(w, "StatusEffect")[0].params["Duration"] == pytest.approx(1.8)


def test_ice_tier34(gd):
    w = _w(_r(gd, "IceTower", 4, 0), "IceTower.weapon")
    assert w.params["TargetRange"] == 105.0 * 0.625  # ES §1.5
    assert _tasks(w, "AreaOfEffect")[0].params["MaxTargets"] == 750
    assert _tasks(w, "StatusEffect")[0].params["Duration"] == pytest.approx(2.0)
    w = _w(_r(gd, "IceTower", 0, 3), "IceTower.weapon")
    assert _tasks(w, "StatusEffect")[1].params["Status"] == "Permafrost"


def test_glue_tier34(gd):
    w = _w(_r(gd, "GlueGunner", 4, 0), "GlueGunnerStrongTop.weapon")
    aoe = _tasks(w, "AreaOfEffect")[0]
    assert (aoe.params["Range"], aoe.params["MaxTargets"]) == (82.5 * 0.625, 9)
    w = _w(_r(gd, "GlueGunner", 0, 3), "GlueGunnerStrongBottom.weapon")
    assert w.params["CooldownTime"] == pytest.approx(0.085714, abs=1e-6)
    assert _tasks(w, "StatusEffect")[0].params["Duration"] == pytest.approx(22.856)


def test_tack_tier34(gd):
    w = _w(_r(gd, "TackTower", 3, 0), "TackTower.weapon")
    assert w.params["CooldownTime"] == pytest.approx(0.538)
    assert _tasks(w, "MultiFire")[0].params["FireCount"] == 16
    w = _w(_r(gd, "TackTower", 0, 3), "TackTower.weapon")
    assert w.params["TargetRange"] == 88.0 * 0.625  # ES §1.5
    assert _tasks(w, "Projectile")[0].params["NumPersists"] == 3


def test_bomb_tier34(gd):
    w = _w(_r(gd, "BombTower", 4, 0), "ClusterBombs.weapon")
    assert _tasks(w, "AreaOfEffect")[0].params["MaxTargets"] == 60
    assert _tasks(w, "Damage")[0].params["DamageType"] == "Plasma"
    w = _w(_r(gd, "BombTower", 0, 3), "MOABMauler.weapon")
    assert w.params["CooldownTime"] == pytest.approx(0.737143, abs=1e-6)
    assert _tasks(w, "Damage")[1].params["Amount"] == 9
