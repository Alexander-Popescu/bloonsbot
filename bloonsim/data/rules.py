"""Mode/ruleset layering -> :class:`RulesInfo`.  [WS1]

Load order (research/economy_and_rules.md §1, binary CLobbyScreen::EnterGame):
``Default/Default.mode`` -> ``Difficulty/Medium.mode`` -> ``Modes/<mode>.mode`` -> for each name in the ruleset's
``"rules"`` array ``Modes/<name>.mode`` (ruleset file: ``GameModeDefinitions/RuleSets/<ruleset>.ruleset``).
Each file overrides only the keys it contains (last writer wins, per key, inside ``Setup``/``Rules``/``LobbyRules``).
Unknown ruleset -> the game falls back to the default ruleset with a log line; we raise instead.

Every typed field carries ``metadata={"section": ..., "key": ...}``, the JSON key it is read from. The loader fills
fields generically from that metadata, so adding a field is a one-line change. All merged keys (typed or not)
stay available in ``raw``; ``sources`` records the file that last set each ``"Section.Key"``.

Exception: ``Setup.RoundFiles`` forms a hierarchy. CGameSetupFactory::Create @0x10008cc18 inserts each later file's
list at the front; only Default.rounds defines ``Rounds`` (Medium.mode lists itself but defines only ``_Rounds``), so
the first file defining it is the same file in either order.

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
    #: [tv-bananza] CGameRules::CGameRules 0x10029cadc-0x10029cb0c: GiveCashAmount (CGameRules+0x110, double)
    #: *= (double)GiveCashAmountModifier (SGameRulesInfo+0x1a8, float) at construction, so the modifier scales the
    #: starting income (``initial_income``), not the payout multiplier (profile+0x138 stays 1.0).
    give_cash_amount_modifier: float = _k("Rules", "GiveCashAmountModifier", 1.0)
    min_give_cash_amount: float = _k("Rules", "MinGiveCashAmount", 0.0)
    max_give_cash_amount: float = _k("Rules", "MaxGiveCashAmount", -1.0)
    can_earn_money: bool = _k("Rules", "CanEarnMoney", False)
    bloon_spawn_income_mul: float = _k("Rules", "BloonSpawnIncomeMul", 1.0)
    collectable_income_mul: float = _k("Rules", "CollectableIncomeMul", 1.0)
    #: [tv-bananza] SGameRulesInfo+0x64 (CGameRuleFactory::Create 0x100086e98), ctor default 1.0 (0x10008a25b),
    #: CGameRules+0xec: multiplies every CIncomeChangeTask delta (CIncomeChangeTask::FireAt 0x10062e45e-0x10062e476).
    #: Absent from Default.mode; Bananza.mode sets 2.0.
    bonus_income_mul: float = _k("Rules", "BonusIncomeMul", 1.0)
    monkey_town_income_multiplier: float = _k("Rules", "MonkeyTownIncomeMultiplier", 0.0)
    price_modifier: float = _k("Rules", "PriceModifier", 1.0)
    sell_price_modifier: float = _k("Rules", "SellPriceModifier", 0.0)
    round_price_modifier: float = _k("Rules", "RoundPriceModifier", 0.0)
    round_sell_price_modifier: float = _k("Rules", "RoundSellPriceModifier", 0.0)
    compound_round_price: bool = _k("Rules", "CompoundRoundPrice", False)
    compound_round_sell_price: bool = _k("Rules", "CompoundRoundSellPrice", False)
    opponent_initial_health: int = _k("Rules", "OpponentInitialHealth", 0)
    #: [WS9] SGameRulesInfo+0x1e4 (CGameRuleFactory::Create 0x100088073), ctor default 150 (0x10008a412); CGameRules
    #: +0x130 "GR_HLim": the cap of a LimitHealth lives gift (CGame::HandleEvent(CGiveLivesEvent) @0x100217dd0).
    health_limit: int = _k("Rules", "HealthLimit", 150)
    #: [WS9] SGameRulesInfo+0x218 (0x1000880b1), default false; CGameRules+0x3b4: true sets the profile's health gain
    #: (+0xcc "GP_HG", default 1.0) to 0 (CGame::LoadGameProfile 0x100215ee3-0x100215f16).
    use_single_life: bool = _k("Rules", "UseSingleLife", False)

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
    #: The lobby's random roll ("lottery"): one extra, randomly rolled tower slot on top of SelectableTowerCount
    #: (Default.mode true; FreePowerups / ClassicRules / Tournament true; DisableLotteryTower, ClassicNoPowers,
    #: RandomTrio, Tutorial false; BoostsOnly.mode does not touch it). Whether a match used it is
    #: ``MatchConfig.lottery_tower``.
    can_roll_lottery: bool = _k("LobbyRules", "CanRollLottery", False)
    #: The lobby lets a player bring Monkey Farmers (Default.mode true, CardBattle.mode false): the consumable
    #: ``MonkeyFarmer`` tower may be placed although it is not in the loadout (``match._do_place``, ES §6.4b).
    should_allow_monkey_farmer: bool = _k("LobbyRules", "ShouldAllowMonkeyFarmer", False)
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

    @property
    def initial_cash(self) -> float:
        """[tv-bananza] Starting cash: ``(double)(float(Money) * float(MoneyModifier))`` (CGameProfile::StartGame
        0x10024e177-0x10024e183, SGameSetup+0x4 * +0x8 in float32). 1300 in Bananza (trace 20261017_164552)."""
        from bloonsim.f32 import f32

        return float(f32(f32(self.start_cash) * f32(self.money_modifier)))

    @property
    def initial_income(self) -> float:
        """[tv-bananza] Starting income (profile+0x118, double): ``GiveCashAmount * (double)float(
        GiveCashAmountModifier)`` (CGameRules ctor 0x10029cae4, CGame::LoadGameProfile 0x100215ede SetIncome). 500 in
        Bananza, with the payout multiplier (profile+0x138) left at 1.0 (trace 20261017_164552)."""
        from bloonsim.f32 import f32

        return float(self.give_cash_amount) * float(f32(self.give_cash_amount_modifier))

    def source(self, field_name: str) -> str | None:
        """File (relative to ``GameModeDefinitions/``) that last set the JSON key behind a typed field."""
        meta = RulesInfo.__dataclass_fields__[field_name].metadata
        if "section" not in meta:
            return None
        return self.sources.get(f"{meta['section']}.{meta['key']}")


SECTIONS: tuple[str, ...] = ("Setup", "Rules", "LobbyRules")
MODE_DIR = "GameModeDefinitions"


class UnknownRuleset(ValueError):
    """The requested mode or ruleset file does not exist (the game would fall back; we raise)."""


def _defs_dir(root: Path) -> Path:
    """Accept either the JSON root or ``GameModeDefinitions`` itself."""
    root = Path(root)
    return root if root.name == MODE_DIR else root / MODE_DIR


def mode_file_stack(root: Path, mode: str, ruleset: str) -> tuple[str, ...]:
    """Return the ordered list of .mode files (relative to ``GameModeDefinitions/``) for (mode, ruleset)."""
    from bloonsim.constants import MODE_FILE_DEFAULT, MODE_FILE_DIFFICULTY
    from bloonsim.data import jsonc

    d = _defs_dir(root)
    rs_path = d / "RuleSets" / f"{ruleset}.ruleset"
    if not rs_path.is_file():
        raise UnknownRuleset(f"unknown ruleset {ruleset!r} ({rs_path})")
    rules = jsonc.load(rs_path).get("rules", [])
    files = [MODE_FILE_DEFAULT, MODE_FILE_DIFFICULTY, f"Modes/{mode}.mode"] + [f"Modes/{r}.mode" for r in rules]
    for f in files:
        if not (d / f).is_file():
            raise UnknownRuleset(f"mode file {f} missing for ({mode}, {ruleset})")
    return tuple(files)


def _coerce(value: Any, default: Any, is_tuple: bool, is_map: bool) -> Any:
    if is_tuple:
        return tuple(value) if isinstance(value, (list, tuple)) else (value,)
    if is_map:
        return dict(value) if isinstance(value, dict) else {}
    if isinstance(default, bool):
        return bool(value)
    if isinstance(default, int):
        return int(value)
    if isinstance(default, float):
        return float(value)
    return value


def compose_rules(root: Path, mode: str, ruleset: str) -> RulesInfo:
    """Load and merge the mode stack; fill typed fields from field metadata; keep raw + sources."""
    import dataclasses

    from bloonsim.data import jsonc

    d = _defs_dir(root)
    files = mode_file_stack(root, mode, ruleset)
    merged: dict[str, dict[str, Any]] = {s: {} for s in SECTIONS}
    sources: dict[str, str] = {}
    round_files: list[str] = []
    for f in files:
        data = jsonc.load(d / f)
        for section in SECTIONS:
            sec = data.get(section)
            if not isinstance(sec, dict):
                continue
            for key, value in sec.items():
                if section == "Setup" and key == "RoundFiles":
                    round_files.extend(value)  # hierarchy: appended (module docstring)
                    sources[f"{section}.{key}"] = f
                    continue
                merged[section][key] = value  # last writer wins, per key
                sources[f"{section}.{key}"] = f
    merged["Setup"]["RoundFiles"] = list(round_files)

    kwargs: dict[str, Any] = {}
    for fld in dataclasses.fields(RulesInfo):
        meta = fld.metadata
        if "section" not in meta:
            continue
        sec = merged.get(meta["section"], {})
        if meta["key"] not in sec:
            continue  # keep the placeholder default (absent from every file)
        is_tuple = fld.default_factory is tuple  # type: ignore[comparison-overlap]
        is_map = fld.default_factory is dict  # type: ignore[comparison-overlap]
        default = None if (is_tuple or is_map) else fld.default
        kwargs[fld.name] = _coerce(sec[meta["key"]], default, is_tuple, is_map)
    if kwargs.get("use_single_life"):
        kwargs["start_lives"] = 1  # CGame::LoadSetup @0x100215094: Health = 1 under CGameRules+0x3b4 (no tournament)
    return RulesInfo(mode=mode, ruleset=ruleset, files=files, raw=merged, sources=sources, **kwargs)
