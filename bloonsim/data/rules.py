"""Mode/ruleset layering -> :class:`RulesInfo`.  [WS1]

Load order (research/economy_and_rules.md §1, binary CLobbyScreen::EnterGame):
``Default/Default.mode`` -> ``Difficulty/Medium.mode`` -> ``Modes/<mode>.mode`` -> for each name in the ruleset's
``"rules"`` array ``Modes/<name>.mode`` (ruleset file: ``GameModeDefinitions/RuleSets/<ruleset>.ruleset``).
Each file overrides only the keys it contains (last writer wins, per key, inside ``Setup``/``Rules``/``LobbyRules``).
Unknown ruleset -> the game falls back to the default ruleset with a log line; we raise instead.

Every typed field carries ``metadata={"section": ..., "key": ...}``, the JSON key it is read from. The loader fills
fields generically from that metadata, so adding a field is a one-line change. All merged keys (typed or not)
stay available in ``raw``; ``sources`` records the file that last set each ``"Section.Key"``.

Exception: ``Setup.RoundFiles`` forms a hierarchy. It is *appended* across files (inferred, economy_and_rules.md
§1: Medium.mode lists itself but defines only ``_Rounds``, so rounds fall back to Default.rounds).

Note: ``BloonSendQueueSize``, ``TowerBoostLimit``, ``BloonBoostLimit``, ``RedHotSpikesLimit`` are present in JSON but
never read by the 6.24 binary (economy_and_rules.md §1); they are deliberately not typed here.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping


def _k(section: str, key: str, default: Any) -> Any:
    return field(default=default, metadata={"section": section, "key": key})


def _kf(section: str, key: str, factory: Any) -> Any:
    return field(default_factory=factory, metadata={"section": section, "key": key})


@dataclass(frozen=True, slots=True)
class RulesInfo:
    """Merged rules for one (mode, ruleset). Defaults are placeholders only; the loader sets every field."""

    # ---- Setup ----
    start_cash: float = _k("Setup", "Money", 0.0)
    money_modifier: float = _k("Setup", "MoneyModifier", 1.0)
    start_lives: int = _k("Setup", "Health", 0)
    start_round: int = _k("Setup", "StartRound", 0)
    round_files: tuple[str, ...] = _kf("Setup", "RoundFiles", tuple)

    # ---- Rules: economy ----
    give_cash_amount: float = _k("Rules", "GiveCashAmount", 0.0)
    give_cash_timer: float = _k("Rules", "GiveCashTimer", 0.0)
    give_cash_amount_modifier: float = _k("Rules", "GiveCashAmountModifier", 1.0)
    min_give_cash_amount: float = _k("Rules", "MinGiveCashAmount", 0.0)
    max_give_cash_amount: float = _k("Rules", "MaxGiveCashAmount", -1.0)
    can_earn_money: bool = _k("Rules", "CanEarnMoney", False)
    bloon_spawn_income_mul: float = _k("Rules", "BloonSpawnIncomeMul", 1.0)
    collectable_income_mul: float = _k("Rules", "CollectableIncomeMul", 1.0)
    monkey_town_income_multiplier: float = _k("Rules", "MonkeyTownIncomeMultiplier", 0.0)
    price_modifier: float = _k("Rules", "PriceModifier", 1.0)
    sell_price_modifier: float = _k("Rules", "SellPriceModifier", 0.0)
    round_price_modifier: float = _k("Rules", "RoundPriceModifier", 0.0)
    round_sell_price_modifier: float = _k("Rules", "RoundSellPriceModifier", 0.0)
    compound_round_price: bool = _k("Rules", "CompoundRoundPrice", False)
    compound_round_sell_price: bool = _k("Rules", "CompoundRoundSellPrice", False)
    opponent_initial_health: int = _k("Rules", "OpponentInitialHealth", 0)

    # ---- Rules: rounds / bloons ----
    initial_round_delay: float = _k("Rules", "InitialRoundDelay", 0.0)
    pause_between_rounds: bool = _k("Rules", "PauseBetweenRounds", True)
    target_round: int = _k("Rules", "TargetRound", 0)
    bloon_spawn_time_mul: float = _k("Rules", "BloonSpawnTimeMul", 1.0)
    bloon_spawn_gap_mul: float = _k("Rules", "BloonSpawnGapMul", 1.0)
    speed_modifier: float = _k("Rules", "SpeedModifier", 0.0)
    difficulty_bloon_speed_round: int = _k("Rules", "DifficultyBloonSpeedRound", 0)
    difficulty_bloon_speed_increase_per_round: float = _k("Rules", "DifficultyBloonSpeedIncreasePerRound", 0.0)
    difficulty_moab_health_round: int = _k("Rules", "DifficultyMOABHealthRound", 0)
    difficulty_moab_health_increase_per_round: float = _k("Rules", "DifficultyMOABHealthIncreasePerRound", 0.0)
    difficulty_moab_full_strength_round: int = _k("Rules", "DifficultyMOABFullStrengthRound", 0)
    bloon_initial_health_modifier: Mapping[str, float] = _kf("Rules", "BloonInitialHealthModifier", dict)
    bloon_level_offsets: tuple[Any, ...] = _kf("Rules", "BloonLevelOffsets", tuple)
    bloons_forced_camo: tuple[str, ...] = _kf("Rules", "BloonsForcedCamo", tuple)
    disable_regen_bloons: bool = _k("Rules", "DisableRegenBloons", False)

    # ---- Rules: sends ----
    can_send_bloons: bool = _k("Rules", "CanSendBloons", True)
    bloon_spawn_send_to_self: bool = _k("Rules", "BloonSpawnSendToSelf", False)
    bloon_unlock_round_offset: int = _k("Rules", "BloonUnlockRoundOffset", 0)
    bloon_unlock_round_multiplier: float = _k("Rules", "BloonUnlockRoundMultiplier", 1.0)
    camo_unlock_round: int = _k("Rules", "CamoUnlockRound", 0)
    regen_unlock_round: int = _k("Rules", "RegenUnlockRound", 0)
    camo_cost_mod: float = _k("Rules", "CamoCostMod", 1.0)
    regen_cost_mod: float = _k("Rules", "RegenCostMod", 1.0)

    # ---- Rules: towers ----
    can_sell_any_towers: bool = _k("Rules", "CanSellAnyTowers", True)
    can_upgrade_towers: bool = _k("Rules", "CanUpgradeTowers", True)
    max_upgrade_path1: int = _k("Rules", "MaxUpgradePath1", -1)
    max_upgrade_path2: int = _k("Rules", "MaxUpgradePath2", -1)
    tower_lifespan: float = _k("Rules", "TowerLifespan", -1.0)

    # ---- Rules: powers ----
    power_energy_cost: float = _k("Rules", "PowerEnergyCost", 0.0)
    power_cooldown_multiplier: float = _k("Rules", "PowerCooldownMultiplier", 1.0)
    power_global_cooldown: float = _k("Rules", "PowerGlobalCooldown", 0.0)

    # ---- LobbyRules ----
    maximum_powers: int = _k("LobbyRules", "MaximumPowers", 0)
    banned_powers: tuple[str, ...] = _kf("LobbyRules", "BannedPowers", tuple)
    forced_powers: tuple[str, ...] = _kf("LobbyRules", "ForcedPowers", tuple)
    selectable_tower_count: int = _k("LobbyRules", "SelectableTowerCount", 0)
    should_show_opponents_towers: bool = _k("LobbyRules", "ShouldShowOpponentsTowers", False)

    # ---- provenance ----
    #: mode name and ruleset name this was built for
    mode: str = ""
    ruleset: str = ""
    #: files in load order (relative to GameModeDefinitions/)
    files: tuple[str, ...] = ()
    #: merged raw sections {"Setup": {...}, "Rules": {...}, "LobbyRules": {...}}
    raw: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    #: "Section.Key" -> file that last set it
    sources: Mapping[str, str] = field(default_factory=dict)


def mode_file_stack(root: Path, mode: str, ruleset: str) -> tuple[str, ...]:
    """Return the ordered list of .mode files (relative to ``GameModeDefinitions/``) for (mode, ruleset)."""
    raise NotImplementedError("WS1: Default/Default.mode, Difficulty/Medium.mode, Modes/<mode>.mode, ruleset rules")


def compose_rules(root: Path, mode: str, ruleset: str) -> RulesInfo:
    """Load and merge the mode stack; fill typed fields from field metadata; keep raw + sources."""
    raise NotImplementedError("WS1")
