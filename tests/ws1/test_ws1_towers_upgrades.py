"""WS1: towers, legal combos, prices, incremental resolution (WORK_BREAKDOWN §2 WS1 "Towers", "Incremental")."""

from __future__ import annotations

import dataclasses
import pickle

import pytest

from bloonsim.data.towers import TaskSpec, WeaponSpec
from bloonsim.data.upgrades import (ResolutionPolicy, combo_cost, is_legal_combo, is_legal_sequence,
                                    legal_sequences, rebuild_model, resolve_tower, upgrade_price)
from bloonsim.unknowns import UnknownsConfig

PLAYER_TOWERS = {"BananaFarm", "Bloonchipper", "BombTower", "BoomerangThrower", "CobraMonkey", "DartlingGun",
                 "DartMonkey", "GlueGunner", "HeliPilot", "IceTower", "MonkeyAce", "MonkeyApprentice",
                 "MonkeyBuccaneer", "MonkeyEngineer", "MonkeySub", "MonkeyVillage", "MortarTower", "NinjaMonkey",
                 "SniperMonkey", "SpikeFactory", "SuperMonkey", "TackTower"}
LEGAL = {(a, b) for a in range(5) for b in range(5) if min(a, b) <= 2}


def _task(w: WeaponSpec, *path: int) -> TaskSpec:
    t = w.tasks[path[0]]
    for i in path[1:]:
        t = t.children[i]
    return t


@pytest.mark.conformance
def test_dart_monkey_base(gd):
    t = gd.towers["DartMonkey"]
    assert t.base_cost == 200
    assert t.use_radius_placement and t.placement_radius == 8 and t.can_be_placed_on_land
    w = gd.weapons[("DartMonkey", "DartMonkey.weapon")]
    assert w.params["TargetRange"] == 100
    assert w.nominal_interval() == pytest.approx(0.95)
    assert t.default_weapons == ("DartMonkey.weapon", "FanClubDart.weapon")
    assert t.active_weapon_slots == (True, False)


@pytest.mark.conformance
def test_banana_farm_base(gd):
    t = gd.towers["BananaFarm"]
    assert t.base_cost == 1100
    assert not t.use_radius_placement and (t.placement_w, t.placement_h) == (39.9, 39.9)


def test_player_towers_and_combos(gd):
    assert set(gd.player_towers) == PLAYER_TOWERS
    for name in gd.player_towers:
        t = gd.towers[name]
        assert t.legal_combos == LEGAL, name
        assert is_legal_combo(gd, name, 2, 4) and not is_legal_combo(gd, name, 3, 3)
    # MonkeyAce / HeliPilot have no sprite definition of their own: the aircraft's is used
    assert gd.towers["MonkeyAce"].sprite_upgrade_definition == "AcePlane.json"
    assert gd.towers["HeliPilot"].sprite_upgrade_definition == "HeliPilotAircraft.json"
    assert "TestTower" in gd.towers and "TestTower" not in gd.player_towers
    assert "TrackPower_RedHotSpikes" in gd.towers  # power towers load too


def test_legal_sequences(gd):
    seqs = legal_sequences(gd, "DartMonkey")
    assert len(seqs) == 91 and seqs[0] == () and len(set(seqs)) == 91
    assert is_legal_sequence(gd, "DartMonkey", (0, 0, 0, 1, 1))
    assert not is_legal_sequence(gd, "DartMonkey", (0, 0, 0, 1, 1, 1))
    assert not is_legal_sequence(gd, "DartMonkey", (2,))
    with pytest.raises(ValueError):
        resolve_tower(gd, "DartMonkey", (0, 0, 0, 1, 1, 1))


@pytest.mark.conformance
def test_prices(gd):
    assert combo_cost(gd, "BananaFarm", 0, 3) == 7650
    assert combo_cost(gd, "BananaFarm", 4, 0) == 18700
    assert upgrade_price(gd, "BananaFarm", 1, 3) == 2800
    assert gd.resolved("BananaFarm", (1, 1, 1)).combo_cost == 7650


def test_upgrade_table(gd):
    u = gd.upgrades[("DartMonkey", 0, 3)]
    assert u.name == "Spike-O-Pult" and u.tower_upgrades[0]["Weapons"] == {"0": "SpikeOPult.weapon"}
    assert all(gd.upgrades[("MonkeyAce", p, t)].is_aircraft_upgrade for p in (0, 1) for t in range(1, 5))
    assert len([k for k in gd.upgrades if k[0] == "Bloonchipper"]) == 8  # missing from UpgradeDefinitions CacheList


@pytest.mark.conformance
def test_incremental_dart(gd):
    r = gd.resolved("DartMonkey", (0,))
    assert r.weapons[0].params["TargetRange"] == 125
    fan = gd.weapons[("DartMonkey", "FanClubDart.weapon")].params["TargetRange"]
    assert r.weapons[1].params["TargetRange"] == fan + 25  # SlotIndices [0, 1]
    r = gd.resolved("DartMonkey", (0, 0, 0))
    assert r.slot_files[0] == "SpikeOPult.weapon"
    assert r.weapons[0].file == "SpikeOPult.weapon" and r.weapons[0].folder == "DartMonkey"
    assert _task(r.weapons[0], 0).type == "Projectile" and _task(r.weapons[0], 0).params["NumPersists"] == 50
    assert r.swapped_slots_last == (0,)
    assert gd.resolved("DartMonkey", (0, 0)).can_target_camo and not gd.resolved("DartMonkey", (0,)).can_target_camo


@pytest.mark.conformance
def test_incremental_banana_farm(gd):
    def coll(w: WeaponSpec) -> TaskSpec:
        return next(t for t in w.walk() if t.type == "Collectable")

    assert gd.resolved("BananaFarm", (0, 0)).weapons[0].params["MaxShots"] == 7
    r = gd.resolved("BananaFarm", (0, 0, 0, 0))
    assert r.weapons[0].params["MaxShots"] == 6
    assert coll(r.weapons[0]).params["MoneyRange"] == [600, 600]
    r = gd.resolved("BananaFarm", (1, 1))
    assert coll(r.weapons[0]).params["MoneyMultiplier"] == 1.5
    assert coll(r.weapons[0]).params["Duration"] == 25


def test_bank_order_dependence_under_incremental_model(gd):
    """The documented diff-report case (docs/simulator/upgrade_diff_report.md §1.1): no conditional re-apply in
    the data, so More Bananas / Plantation bought before Monkey Bank find no slot 1."""
    first = gd.resolved("BananaFarm", (0, 0, 1, 1, 1))
    last = gd.resolved("BananaFarm", (1, 1, 1, 0, 0))
    assert first.slot_files == ("", "MonkeyBank.weapon", "MonkeyBankIncome.weapon") == last.slot_files
    assert first.weapons[0] is None
    assert first.weapons[1].params["MaxShots"] == 45
    assert last.weapons[1].params["MaxShots"] == 63
    assert rebuild_model(gd, "BananaFarm", 2, 3).weapons[1].params["MaxShots"] == 63
    assert any("slot 1 is empty" in m for m in first.noop_ops)


@pytest.mark.pending
@pytest.mark.xfail(strict=True, reason="UnknownsConfig.upgrade_swap_replay (default 'none'); ES dynamic check #29")
def test_bank_2_3_is_63_in_every_order(gd):
    assert gd.resolved("BananaFarm", (0, 0, 1, 1, 1)).weapons[1].params["MaxShots"] == 63


@pytest.mark.pending
@pytest.mark.xfail(strict=True, reason="UnknownsConfig.upgrade_swap_replay (default 'none'); ES dynamic check #29")
def test_ring_of_fire_cooldown_wiki(gd):
    assert gd.resolved("TackTower", (0, 0, 0, 0)).weapons[0].params["CooldownTime"] == pytest.approx(0.2023, abs=1e-3)


@pytest.mark.pending
@pytest.mark.xfail(strict=True, reason="UnknownsConfig.upgrade_swap_replay (default 'none'); ES dynamic check #29")
def test_triple_darts_centre_pierce_wiki(gd):
    assert _task(gd.resolved("DartMonkey", (1, 1, 1)).weapons[0], 0).params["NumPersists"] == 5


@pytest.mark.parametrize("reading", ["replay", "rebuild", "rebuild_file_order"])
def test_swap_readings_reproduce_designed_values(gd, reading):
    pol = ResolutionPolicy(swap_replay=reading)
    assert gd.resolved("BananaFarm", (0, 0, 1, 1, 1), pol).weapons[1].params["MaxShots"] == 63
    assert gd.resolved("TackTower", (0, 0, 0, 0), pol).weapons[0].params["CooldownTime"] == pytest.approx(0.2023, abs=1e-3)
    assert _task(gd.resolved("DartMonkey", (1, 1, 1), pol).weapons[0], 0).params["NumPersists"] == 5
    assert gd.resolved("DartMonkey", (0, 0, 0), pol).swapped_slots_last == (0,)


def test_rebuild_file_order_equals_rebuild_model(gd):
    from bloonsim.data.upgrade_diff import diff_flat, flatten_resolved

    pol = ResolutionPolicy(swap_replay="rebuild_file_order")
    for seq in [(1, 1, 0), (0, 1, 0, 1, 1), (1, 1, 1, 0, 0)]:
        for t in ("MonkeySub", "BananaFarm", "TackTower"):
            a = flatten_resolved(gd.resolved(t, seq, pol))
            b = flatten_resolved(rebuild_model(gd, t, sum(1 for p in seq if p == 0), sum(1 for p in seq if p == 1)))
            assert diff_flat(a, b) == [], (t, seq)


def test_policy_from_unknowns():
    u = UnknownsConfig()
    assert ResolutionPolicy.from_unknowns(u) == ResolutionPolicy()
    alt = dataclasses.replace(u, upgrade_swap_replay="replay", rmuc_counters="before", adjust_absent_field="noop")
    p = ResolutionPolicy.from_unknowns(alt)
    assert (p.swap_replay, p.rmuc_counters, p.adjust_absent) == ("replay", "before", "noop")
    with pytest.raises(ValueError):
        ResolutionPolicy(swap_replay="replay_typo")


def test_village_modifier_adjust_inserts_absent_keys(gd):
    """Default adjust_absent_field = insert: Monkey Beacon adds TargetRange to a Modifier that only has Cost."""
    r = gd.resolved("MonkeyVillage", (0,))
    mod = next(t for t in r.weapons[0].walk() if t.type == "TowerModifier").params["Modifier"]
    assert mod["TargetRange"] == [1.15, 0] and mod["Cost"] == [0.9, 0]
    base = next(t for t in gd.weapons[("MonkeyVillage", "MonkeyVillage.weapon")].walk() if t.type == "TowerModifier")
    assert "TargetRange" not in base.params["Modifier"]  # GameData untouched
    noop = gd.resolved("MonkeyVillage", (0,), ResolutionPolicy(adjust_absent="noop"))
    mod = next(t for t in noop.weapons[0].walk() if t.type == "TowerModifier").params["Modifier"]
    assert "TargetRange" not in mod


def test_aircraft_upgrades(gd):
    r = gd.resolved("MonkeyAce", (0, 0, 0))
    assert r.weapons == () and r.aircraft is not None
    assert r.aircraft.key == ("AcePlane", (0, 0, 0))
    assert any(w is not None for w in r.aircraft.weapons)
    assert gd.resolved("HeliPilot", ()).aircraft.key[0] == "HeliPilotAircraft"


def test_memoization_and_prefix_sharing(gd):
    a = gd.resolved("TackTower", (0, 1, 0))
    assert gd.resolved("TackTower", (0, 1, 0)) is a
    assert gd.resolved("TackTower", [0, 1, 0]) is a  # list input normalised
    assert gd.resolved("TackTower", (0, 1)).weapons[0] != a.weapons[0]  # p1t2 adjusts slot 0
    # a slot the last purchase does not touch is carried over from the prefix unchanged
    assert gd.resolved("DartMonkey", (0, 0, 0)).weapons[1] == gd.resolved("DartMonkey", (0, 0)).weapons[1]
    # the prefix result is not altered by building on it
    before = gd.resolved("DartMonkey", (0, 0)).weapons[0]
    gd.resolved("DartMonkey", (0, 0, 1, 1))
    assert gd.resolved("DartMonkey", (0, 0)).weapons[0] == before
    assert before.params["TargetRange"] == 150


def test_resolution_never_mutates_game_data(gd):
    before = gd.digest()
    for seq in legal_sequences(gd, "BoomerangThrower"):
        gd.resolved("BoomerangThrower", seq, ResolutionPolicy(swap_replay="replay"))
        gd.resolved("BoomerangThrower", seq)
    rebuild_model(gd, "BoomerangThrower", 2, 4)
    assert gd.digest() == before


def test_resolved_is_picklable(gd):
    r = gd.resolved("SuperMonkey", (0, 0, 1, 1))
    r2 = pickle.loads(pickle.dumps(r))
    assert r2.key == r.key and r2.weapons == r.weapons


def test_missing_weapon_file_is_reported_not_fatal(gd):
    """Every weapon referenced by DefaultWeapons/TowerUpgrade exists in 6.24; a missing one becomes an empty
    slot plus a diagnostic (contract: unknown data never crashes)."""
    import bloonsim.data.upgrades as up

    for name in gd.player_towers:
        assert not any("missing" in m for m in gd.resolved(name, ()).noop_ops), name
    st = up._State(up._Body("X", "DartMonkey", {}, [], [], []), None)
    ctx = up._Ctx(ResolutionPolicy(), (0, 0), st, "test")
    up._apply_tower_upgrade(gd, st.body, {"Weapons": {"0": "NoSuch.weapon"}}, ctx, [])
    assert st.body.slots == [None] and any("missing" in m for m in st.noop)
