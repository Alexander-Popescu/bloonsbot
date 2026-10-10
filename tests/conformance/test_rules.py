"""Rules for (Assault, FreePowerups_BoostsOnly): WORK_BREAKDOWN §2 WS1 "Rules", economy_and_rules.md §1-2, ES §9.1."""

from __future__ import annotations

import dataclasses

import pytest

from ._support import assert_confirmed, pending

pytestmark = pytest.mark.conformance

FILES = ("Default/Default.mode", "Difficulty/Medium.mode", "Modes/Assault.mode", "Modes/FreePowerups.mode",
         "Modes/BoostsOnly.mode")

# field -> expected merged value (WORK_BREAKDOWN §2 WS1 + economy_and_rules.md §2)
EXPECTED = {
    # economy
    "start_cash": 650, "start_lives": 150, "give_cash_amount": 250, "give_cash_timer": 6.0,
    "min_give_cash_amount": 0, "max_give_cash_amount": -1, "sell_price_modifier": 0.8,
    "money_modifier": 1.0, "give_cash_amount_modifier": 1.0, "can_earn_money": False, "bloon_spawn_income_mul": 1.0,
    "collectable_income_mul": 1.0, "monkey_town_income_multiplier": 0.2, "price_modifier": 1.0,
    "round_price_modifier": 0.0, "round_sell_price_modifier": 0.0, "compound_round_price": False,
    "compound_round_sell_price": False, "opponent_initial_health": 150, "start_round": 0,
    # rounds / bloons
    "initial_round_delay": 6, "pause_between_rounds": True, "bloon_spawn_time_mul": 0.666666,
    "bloon_spawn_gap_mul": 1.0, "target_round": 43, "speed_modifier": 0.05, "difficulty_bloon_speed_round": 31,
    "difficulty_bloon_speed_increase_per_round": 0.2, "difficulty_moab_health_round": 31,
    "difficulty_moab_health_increase_per_round": 0.4, "difficulty_moab_full_strength_round": 30,
    "disable_regen_bloons": False,
    # sends
    "bloon_unlock_round_offset": 2, "bloon_unlock_round_multiplier": 1.0, "camo_unlock_round": 12,
    "camo_cost_mod": 2.2, "regen_unlock_round": 8, "regen_cost_mod": 1.8, "can_send_bloons": True,
    "bloon_spawn_send_to_self": False,
    # towers
    "can_sell_any_towers": True, "can_upgrade_towers": True, "max_upgrade_path1": -1, "max_upgrade_path2": -1,
    # powers
    "power_energy_cost": 0, "power_global_cooldown": 0.0, "maximum_powers": 3,
    "forced_powers": ("TowerPower_Boost", "BloonPower_Boost", "TrackPower_RedHotSpikes"), "banned_powers": (),
    "power_cooldown_multiplier": 0.5555555556,  # merged raw value; never read by the binary (ES §9.1)
    "selectable_tower_count": 3, "should_show_opponents_towers": False,
}

SOURCES = {
    "Rules.PowerGlobalCooldown": "Modes/BoostsOnly.mode",
    "Rules.PowerEnergyCost": "Modes/FreePowerups.mode",
    "Rules.TargetRound": "Difficulty/Medium.mode",
    "Rules.SpeedModifier": "Difficulty/Medium.mode",
    "Rules.GiveCashAmount": "Modes/Assault.mode",
    "Rules.MinGiveCashAmount": "Modes/Assault.mode",
    "LobbyRules.ForcedPowers": "Modes/BoostsOnly.mode",
    "LobbyRules.BannedPowers": "Modes/BoostsOnly.mode",
    "Setup.Health": "Difficulty/Medium.mode",
}

#: Keys present in the JSON that the 6.24 binary never reads (economy_and_rules.md §1, ES §8.1): not typed.
UNREAD_KEYS = {"BloonSendQueueSize", "TowerBoostLimit", "BloonBoostLimit", "RedHotSpikesLimit"}


def _rules_fields():
    from bloonsim.data.rules import RulesInfo

    return dataclasses.fields(RulesInfo)


# ---------------------------------------------------------------------------------------------------------------
# contract checks that hold without the data layer
# ---------------------------------------------------------------------------------------------------------------


def test_every_typed_rule_names_its_json_key():
    for f in _rules_fields():
        if f.name in ("mode", "ruleset", "files", "raw", "sources"):
            continue
        assert f.metadata.get("section") in ("Setup", "Rules", "LobbyRules"), f.name
        assert f.metadata.get("key"), f.name


def test_unread_json_keys_are_not_typed():
    typed = {f.metadata.get("key") for f in _rules_fields()}
    assert not (typed & UNREAD_KEYS)


# ---------------------------------------------------------------------------------------------------------------
# research vs raw data (independent reader): pins the data version the expectations were written for
# ---------------------------------------------------------------------------------------------------------------


def test_raw_layering_gives_research_values(raw):
    merged, sources, files = raw.merged_rules()
    assert tuple(files) == FILES
    r, s, lr = merged["Rules"], merged["Setup"], merged["LobbyRules"]
    assert (s["Money"], s["Health"], r["GiveCashAmount"], r["GiveCashTimer"]) == (650.0, 150, 250, 6.0)
    assert (r["MinGiveCashAmount"], r["MaxGiveCashAmount"], r["SellPriceModifier"]) == (0, -1, 0.8)
    assert (r["InitialRoundDelay"], r["PauseBetweenRounds"], r["BloonSpawnTimeMul"]) == (6, True, 0.666666)
    assert (r["BloonUnlockRoundOffset"], r["CamoUnlockRound"], r["CamoCostMod"]) == (2, 12, 2.2)
    assert (r["RegenUnlockRound"], r["RegenCostMod"]) == (8, 1.8)
    assert (r["PowerEnergyCost"], r["PowerGlobalCooldown"], lr["MaximumPowers"]) == (0, 0.0, 3)
    assert lr["ForcedPowers"] == ["TowerPower_Boost", "BloonPower_Boost", "TrackPower_RedHotSpikes"]
    assert lr["BannedPowers"] == []
    assert (r["TargetRound"], r["SpeedModifier"]) == (43, 0.05)
    for key, src in SOURCES.items():
        assert sources[key] == src, key


#: Rule keys with gameplay effect that RulesInfo does not type. They must keep their neutral Default.mode
#: values in this arena, otherwise the simulator (which ignores them) would differ from the game.
NEUTRAL_UNTYPED = {
    "TowerBoostIgnoreDefaultBehaviour": False, "TowerBoostUpgradeTower": False, "TowerBoostUpgradeTowerCount": -1,
    "TowerBoostUpgradePath": -1, "BloonBoostIgnoreDefaultBehaviour": False, "BloonBoostUpgradeSendBloons": False,
    "BloonBoostUpgradeWaveBloons": False, "LoseLivesGracePeriod": -1, "LoseLivesTimer": -1, "LoseLivesAmount": -1,
    "ConsumeMostExpensiveTowerRounds": -1, "MaxNumberOfEachTower": -1, "MaxNumberOfTotalTowers": -1,
    "TowersAutoUpgrade": False, "UseCards": False, "LockedTowers": [], "LockedUpgrades": [],
    "BlockedPremiumUpgrades": [], "BlockedSpecialties": [], "BlockedLabUpgrades": [], "UnlockAllRanksTo": 0,
}


@pytest.mark.parametrize("key", sorted(NEUTRAL_UNTYPED))
def test_untyped_behaviour_keys_are_neutral_in_this_arena(raw, key):
    merged, _, _ = raw.merged_rules()
    assert merged["Rules"].get(key) == NEUTRAL_UNTYPED[key]


def test_no_sudden_death_round_in_this_arena(raw):
    """ES §1.1 runs CGameScreen::ProcessSuddenDeath every tick; no layered file sets SuddenDeathRound here."""
    merged, _, _ = raw.merged_rules()
    assert "SuddenDeathRound" not in merged["Rules"]


# ---------------------------------------------------------------------------------------------------------------
# WS1: RulesInfo
# ---------------------------------------------------------------------------------------------------------------


def test_rules_files(gd):
    assert tuple(gd.rules.files) == FILES
    assert (gd.rules.mode, gd.rules.ruleset) == ("Assault", "FreePowerups_BoostsOnly")


def test_mode_file_stack(game_data_root):
    from bloonsim.data.rules import mode_file_stack

    assert tuple(mode_file_stack(game_data_root, "Assault", "FreePowerups_BoostsOnly")) == FILES


@pytest.mark.parametrize("field", sorted(EXPECTED))
def test_rules_value(gd, field):
    v = getattr(gd.rules, field)
    exp = EXPECTED[field]
    if isinstance(exp, tuple):
        assert tuple(v) == exp
    elif isinstance(exp, float):
        assert v == pytest.approx(exp, abs=1e-9)
    else:
        assert v == exp


@pytest.mark.parametrize("key", sorted(SOURCES))
def test_rules_sources(gd, key):
    assert gd.rules.sources[key] == SOURCES[key]


def test_round_files_are_appended(gd):
    """Setup.RoundFiles is a hierarchy (appended): Default.rounds stays first, Medium.mode adds itself."""
    rf = tuple(gd.rules.round_files)
    assert rf[0] == "Default/Default.rounds"
    assert "Difficulty/Medium.mode" in rf


def test_raw_keeps_unread_keys(gd):
    assert gd.rules.raw["Rules"]["BloonSendQueueSize"] == 5
    assert gd.rules.raw["Rules"]["TowerBoostLimit"] == 3


def test_unknown_ruleset_raises(game_data_root):
    from bloonsim.data.rules import compose_rules

    try:
        compose_rules(game_data_root, "Assault", "NoSuchRuleset_WS8")
    except NotImplementedError:
        raise
    except Exception:  # noqa: BLE001 - any error is fine; the game would silently fall back, we must not
        return
    pytest.fail("an unknown ruleset must raise (rules.py: 'we raise instead')")


@pending("ARCH§14.1", "rule:speed_modifier", reason="SpeedModifier 0.05 (Medium.mode) vs 0 in research")
def test_speed_modifier_is_game_confirmed(gd):
    assert_confirmed("ARCH§14.1", gd.rules.speed_modifier)
