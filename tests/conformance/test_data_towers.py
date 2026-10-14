"""Towers, upgrades, incremental resolution: WORK_BREAKDOWN §2 WS1 "Towers", "Incremental resolution", "Diff
report"; ES §6.1 (incremental ApplyUpgrade); research/towers/*.md; ARCHITECTURE §8."""

from __future__ import annotations

import pytest

from . import _oracle
from ._support import all_sequences, assert_confirmed, find_tasks, pending
from .research_tables import TOWER_BASE_COST, TOWER_COMBOS

pytestmark = pytest.mark.conformance

PLAYER_TOWERS = tuple(sorted(TOWER_BASE_COST))
COMBOS = tuple(f"{a}/{b}" for a in range(5) for b in range(3)) + ("0/3", "0/4", "1/3", "1/4", "2/3", "2/4")
SELL = 0.8


def _combo(key: str) -> tuple[int, int]:
    a, b = key.split("/")
    return int(a), int(b)


# ---------------------------------------------------------------------------------------------------------------
# research vs raw data
# ---------------------------------------------------------------------------------------------------------------


def test_raw_player_tower_set(raw):
    files = {f.removesuffix(".tower") for f in raw("TowerDefinitions/CacheList.json")["Files"]}
    assert len(PLAYER_TOWERS) == 22
    assert set(PLAYER_TOWERS) <= files


@pytest.mark.parametrize("tower", PLAYER_TOWERS)
def test_raw_tower_costs_and_combos(raw, tower):
    d = raw(f"TowerDefinitions/{tower}.tower")
    assert d["BaseCost"] == TOWER_BASE_COST[tower]
    sprite = d.get("SpriteUpgradeDefinition")
    if sprite is None:  # HeliPilot / MonkeyAce: the legal combos live on the aircraft's sprite definition
        sprite = raw(f"TowerDefinitions/{d['AircraftList'][0]}").get("SpriteUpgradeDefinition")
    levels = raw(f"TowerSpriteUpgradeDefinitions/{sprite}")["UpgradeLevels"]
    legal = {f"{k[0]}/{k[1]}" for k in levels}
    assert legal == set(COMBOS) == set(TOWER_COMBOS[tower])
    prices = d["UpgradePrices"]
    for key, (cost, sell) in TOWER_COMBOS[tower].items():
        a, b = _combo(key)
        assert d["BaseCost"] + sum(prices[0][:a]) + sum(prices[1][:b]) == cost, key
        assert int(cost * SELL) == sell


def test_raw_bank_deposit_counts(raw):
    """banana_farm.md: Monkey Bank 45 deposits of $15 (= $675); More Bananas +4 and Plantation +14 on slot 1."""
    bank = raw("WeaponDefinitions/BananaFarm/MonkeyBank.weapon")
    assert (bank["MaxShots"], bank["MaxMoney"], bank["InterestMultiplier"]) == (45, 5000, 1.1)
    assert _oracle.find_values(bank, "MoneyRange") == [[15, 15]]
    assert 45 * 15 == 675
    ups = raw("UpgradeDefinitions/BananaFarm.upgrades")["Upgrades"]
    slot1 = [u2["Adjust"]["MaxShots"] for u in ups[:2] for u2 in u["WeaponUpgrades"] if u2["SlotIndex"] == 1]
    assert slot1 == [4, 14] and 45 + 4 + 14 == 63


# ---------------------------------------------------------------------------------------------------------------
# WS1: TowerDef / combos
# ---------------------------------------------------------------------------------------------------------------


def test_dart_monkey_def(gd):
    t = gd.towers["DartMonkey"]
    assert t.base_cost == 200
    assert t.use_radius_placement and t.placement_radius == 8
    assert not t.can_target_camo
    r = gd.resolved("DartMonkey", ())
    w0 = r.weapons[0]
    assert w0.params["TargetRange"] == 100 * 0.625  # file 100, read x 0.625 (ES §1.5)
    assert w0.nominal_interval() == pytest.approx(0.95)


def test_banana_farm_def(gd):
    t = gd.towers["BananaFarm"]
    assert t.base_cost == 1100
    assert not t.use_radius_placement
    assert (t.placement_w, t.placement_h) == (pytest.approx(39.9), pytest.approx(39.9))


@pytest.mark.parametrize("tower", PLAYER_TOWERS)
def test_tower_base_cost_and_legal_combos(gd, tower):
    from bloonsim.data.upgrades import combo_cost, is_legal_combo

    t = gd.towers[tower]
    assert t.base_cost == TOWER_BASE_COST[tower]
    assert len(t.legal_combos) == 21
    assert {f"{a}/{b}" for a, b in t.legal_combos} == set(COMBOS)
    assert not is_legal_combo(gd, tower, 3, 3)
    assert not is_legal_combo(gd, tower, 4, 3)
    for key, (cost, _sell) in TOWER_COMBOS[tower].items():
        a, b = _combo(key)
        assert is_legal_combo(gd, tower, a, b)
        assert combo_cost(gd, tower, a, b) == cost, key


def test_banana_farm_combo_costs(gd):
    from bloonsim.data.upgrades import combo_cost, upgrade_price

    assert combo_cost(gd, "BananaFarm", 0, 3) == 7650
    assert combo_cost(gd, "BananaFarm", 4, 0) == 18700
    assert upgrade_price(gd, "BananaFarm", 1, 3) == 2800  # Monkey Bank
    assert upgrade_price(gd, "BananaFarm", 0, 4) == 12500


def test_legal_sequences(gd):
    from bloonsim.data.upgrades import is_legal_sequence

    assert is_legal_sequence(gd, "DartMonkey", (0, 0, 0, 0, 1, 1))
    assert is_legal_sequence(gd, "DartMonkey", (1, 1, 1, 0, 0))
    assert not is_legal_sequence(gd, "DartMonkey", (0, 0, 0, 1, 1, 1))
    assert not is_legal_sequence(gd, "DartMonkey", (0, 0, 0, 0, 0))


# ---------------------------------------------------------------------------------------------------------------
# WS1: incremental resolution (ES §6.1)
# ---------------------------------------------------------------------------------------------------------------


def _first_projectile(weapon):
    ps = find_tasks(weapon.tasks, "Projectile")
    assert ps, weapon.file
    return ps[0]


def test_dart_incremental_breakdown(gd):
    assert gd.resolved("DartMonkey", (0,)).weapons[0].params["TargetRange"] == 125 * 0.625  # ES §1.5
    r = gd.resolved("DartMonkey", (0, 0, 0))
    assert r.weapons[0].file == "SpikeOPult.weapon"
    assert _first_projectile(r.weapons[0]).params["NumPersists"] == 50
    assert 0 in r.swapped_slots_last
    assert r.tower_fields.get("CanTargetCamo") is True  # Enhanced Eyesight (0,0)
    assert r.tiers == (3, 0)


def _collectable(r):
    cs = find_tasks(r.weapons[0].tasks, "Collectable")
    assert len(cs) == 1
    return cs[0]


def test_banana_farm_incremental_breakdown(gd):
    r = gd.resolved("BananaFarm", (0, 0))
    assert r.weapons[0].params["MaxShots"] == 7
    r = gd.resolved("BananaFarm", (0, 0, 0, 0))
    assert r.weapons[0].params["MaxShots"] == 6
    assert list(_collectable(r).params["MoneyRange"]) == [600, 600]
    r = gd.resolved("BananaFarm", (1, 1))
    c = _collectable(r)
    assert c.params["MoneyMultiplier"] == 1.5
    assert c.params["Duration"] == 25


@pytest.mark.parametrize("seq,deposits", [((1, 1, 1), 45), ((1, 1, 1, 0), 49), ((1, 1, 1, 0, 0), 63),
                                          ((1, 1, 1, 1), 100), ((1, 1, 1, 1, 0, 0), 118)])
def test_bank_deposits_when_path1_follows_the_bank(gd, seq, deposits):
    r = gd.resolved("BananaFarm", seq)
    assert r.weapons[0] is None  # Monkey Bank empties slot 0
    assert r.weapons[1].file == "MonkeyBank.weapon"
    assert r.weapons[1].params["MaxShots"] == deposits


def _policy(**kw):
    """A ``ResolutionPolicy`` with the given fields; skip on a checkout whose WS1 has no such field yet."""
    try:
        from bloonsim.data.upgrades import ResolutionPolicy
    except ImportError:
        pytest.skip("WS1 ResolutionPolicy not landed")
    missing = [k for k in kw if k not in ResolutionPolicy.__dataclass_fields__]
    if missing:
        pytest.skip(f"ResolutionPolicy lacks {missing}")
    return ResolutionPolicy(**kw)


def test_bank_deposits_pure_incremental_when_path1_first(gd):
    """Under the pure incremental reading (``upgrade_swap_replay = "none"``) More Bananas/Plantation bought *before*
    Monkey Bank find no slot 1 (upgrade_diff_report.md §0, row "order 11222")."""
    pol = _policy(swap_replay="none")
    assert gd.resolved("BananaFarm", (0, 0, 1, 1, 1), pol).weapons[1].params["MaxShots"] == 45
    assert gd.resolved("BananaFarm", (1, 1, 1, 0, 0), pol).weapons[1].params["MaxShots"] == 63


# Wiki numbers that hold only under a swap reading other than pure incremental (upgrade_diff_report.md §0). They
# stay pending on the ES dynamic check #29 extension (lldb: Ring of Fire CooldownTime after Tack 1,1,1,1; bank
# MaxShots after Banana Farm 1,1,2,2,2), whatever the current default of the knob is.


@pending("ES#29", "knob:upgrade_swap_replay",
         reason="wiki 45 -> 49 -> 63 deposits for 2/3 in every purchase order; pure incremental gives 45 path-1-first")
@pytest.mark.parametrize("seq", all_sequences(2, 3))
def test_bank_2_3_deposits_every_order(gd, seq):
    deposits = gd.resolved("BananaFarm", seq).weapons[1].params["MaxShots"]
    assert deposits == 63
    assert_confirmed("ES#29", deposits)


@pending("ES#29", "knob:upgrade_swap_replay", reason="wiki Ring of Fire 0.202 s; RingOfFire.weapon 1.3242857")
def test_ring_of_fire_cooldown_wiki(gd):
    cd = gd.resolved("TackTower", (0, 0, 0, 0)).weapons[0].params["CooldownTime"]
    assert cd == pytest.approx(0.2022857, abs=1e-4)
    assert_confirmed("ES#29", round(cd, 4))


@pending("ES#29", "knob:upgrade_swap_replay", reason="wiki Triple Darts centre pierce 5 (1 + 1 + 3), file has 1")
def test_triple_darts_centre_pierce_wiki(gd):
    centre = _first_projectile(gd.resolved("DartMonkey", (1, 1, 1)).weapons[0]).params["NumPersists"]
    assert centre == 5
    assert_confirmed("ES#29", centre)


@pending("ES#29", "knob:upgrade_swap_replay",
         reason="research Dart 3/0 range 150 (Long Range Darts and Enhanced Eyesight kept); fresh file has 100")
def test_spike_o_pult_keeps_path1_range(gd):
    rng = gd.resolved("DartMonkey", (0, 0, 0)).weapons[0].params["TargetRange"]
    assert rng == 150
    assert_confirmed("ES#29", rng)


@pytest.mark.parametrize("tower", PLAYER_TOWERS)
def test_every_purchase_order_resolves(gd, tower):
    from bloonsim.data.upgrades import resolve_tower

    for key, (cost, _sell) in TOWER_COMBOS[tower].items():
        a, b = _combo(key)
        for seq in all_sequences(a, b):
            r = gd.resolved(tower, seq)
            assert r.tiers == (a, b)
            assert r.combo_cost == cost
            assert r.key == (tower, seq)
            assert gd.resolved(tower, seq) is r  # memoized
            assert resolve_tower(gd, tower, seq) == r


def _same(a, b) -> bool:
    return (tuple(a.weapons) == tuple(b.weapons) and dict(a.tower_fields) == dict(b.tower_fields)
            and tuple(a.active_slots) == tuple(b.active_slots))


def test_diff_report_detects_the_known_case(gd):
    """The incremental-vs-rebuild diff must flag BananaFarm 2/3 bought path-1-first (WORK_BREAKDOWN §2 WS1)."""
    from bloonsim.data.upgrades import rebuild_model

    pol = _policy(swap_replay="none")
    rb = rebuild_model(gd, "BananaFarm", 2, 3)
    assert rb.weapons[1].params["MaxShots"] == 63
    assert not _same(gd.resolved("BananaFarm", (0, 0, 1, 1, 1), pol), rb)
    assert _same(gd.resolved("BananaFarm", (1, 1, 1, 0, 0), pol), rb)


@pending("ES#29", "knob:upgrade_swap_replay",
         reason="research/wiki stats are the rebuild model; pure incremental differs even for single-path combos "
                "(Ring of Fire, Spike-o-pult, Triple Darts)")
def test_rebuild_model_matches_resolution_for_single_path_combos(gd):
    """With one path only there is a single purchase order. The research tables (rebuild model) and the
    simulator must agree there unless a weapon swap drops earlier tiers (the open swap question)."""
    from bloonsim.data.upgrades import rebuild_model

    bad = []
    for tower in PLAYER_TOWERS:
        for a, b in [(n, 0) for n in range(5)] + [(0, n) for n in range(1, 5)]:
            seq = (0,) * a + (1,) * b
            if not _same(gd.resolved(tower, seq), rebuild_model(gd, tower, a, b)):
                bad.append((tower, a, b))
    assert bad == []
    assert_confirmed("ES#29", "rebuild")
