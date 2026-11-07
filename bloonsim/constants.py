"""Hard-coded engine constants (not present in game_data).  [WS0]

Primary source: ``docs/simulator/engine_semantics.md`` (static analysis of the 6.24 binary; "ES §n" below).
Secondary: research/*.md. Every entry is tagged:
  CONFIRMED   read in the disassembly (address in ES or research).
  INFERRED    reasoned; the reasoning is cited.
  PROVISIONAL a value ES lists as UNKNOWN or as needing dynamic confirmation; see ``PROVISIONAL`` below.
Behaviour choices that are UNKNOWN live in ``bloonsim/unknowns.py`` instead.

Anything that *is* in game_data (costs, cooldowns, mode rules, ...) must NOT be copied here; read it via
``bloonsim.data``. Wave-2 agents may append constants (tag them ``# [WSn]``) but not rename or remove them.
"""

from __future__ import annotations

from typing import Final

from bloonsim.f32 import f32

# --------------------------------------------------------------------------------------------------
# Timestep and precision (ES §1.1, §10)
# --------------------------------------------------------------------------------------------------

#: CONFIRMED. Fixed step, float32 0.016666668 (CGameScreen+0x1120; constant @0x100b21bd0).
DT: Final[float] = f32(1.0 / 60.0)
TICK_RATE_HZ: Final[float] = 60.0
#: CONFIRMED. At most 6 ticks per rendered frame; excess frame time is dropped (constant 6.0 @0x100b112d0).
MAX_TICKS_PER_FRAME: Final[int] = 6
#: CONFIRMED. Accumulator remainders below this are zeroed after the tick loop (0x100b165c8). UI pacer only.
FRAME_REMAINDER_EPSILON: Final[float] = 0.001
#: CONFIRMED. float32: positions, path distances, speeds, ranges, radii, bloon health, every timer.
#: float64: cash, income, the match clock. int: lives, round, pierce, damage after modifiers.
FLOAT_MODE: Final[str] = "mixed_f32_timers_f64_money"

#: CONFIRMED. Player slots are processed in this order each tick: slot 0's whole CGame::Process + income, then
#: slot 1's (ES §1.1, §2.1). Slot 0 is the host (INFERRED; ES §7.2, UNKNOWN 13).
SLOT_ORDER: Final[tuple[int, ...]] = (0, 1)

# --------------------------------------------------------------------------------------------------
# Enumerations (ES §0, CONFIRMED). Bit flags; ascending bit order is significant (statuses process in it).
# --------------------------------------------------------------------------------------------------

BLOON_TYPE_FLAGS: Final[dict[str, int]] = {
    "TestBloon": 0x1, "Red": 0x2, "Blue": 0x4, "Green": 0x8, "Yellow": 0x10, "Pink": 0x20, "Black": 0x40,
    "White": 0x80, "Lead": 0x100, "Zebra": 0x200, "Rainbow": 0x400, "Ceramic": 0x800, "MOAB": 0x1000,
    "BFB": 0x2000, "ZOMG": 0x4000,
}
#: CONFIRMED. Types with flag >= this are MOAB-class.
MOAB_CLASS_MIN_FLAG: Final[int] = 0x1000

_STATUS_NAMES: Final[tuple[str, ...]] = (
    "Ice", "Glue", "GlueOnTrack", "Napalm", "MoveToPath", "TempestTornado", "Stun", "CrippleMOAB", "ViralFrost",
    "IceShards", "Regen", "Camo", "MultiLayerDamage", "Permafrost", "Slow", "Sabotage", "SignalFlare",
    "AbsoluteZero", "AbsoluteZeroPermafrost", "Foam", "BloonSpeedBoost", "BloonSpeedBoostEffect", "Freeplay",
    "ShredBloon", "MoveOnCurve", "DazeEffect", "VacStatus", "BloonChipperSuck", "DamageOverTime", "Misdirection",
    "DiminishingReturns", "RBEDamage", "HoldBloon", "DamageMultiplier", "MOABSlow", "MOABSpeedBoostEffect",
    "MOABHealthBoostEffect", "StrongGlueTop", "StrongGlueBottom",
)
STATUS_FLAGS: Final[dict[str, int]] = {name: 1 << i for i, name in enumerate(_STATUS_NAMES)}

DAMAGE_TYPE_FLAGS: Final[dict[str, int]] = {
    "Piercing": 0x1, "Fire": 0x2, "Explosive": 0x4, "Plasma": 0x8, "Juggernaut": 0x10, "MOABMauler": 0x20,
    "Ice": 0x40, "IceViral": 0x80, "Foam": 0x100,
}
#: CONFIRMED. Damage type 0 = typeless (DoT ticks); bypasses every immunity.
DAMAGE_TYPELESS: Final[int] = 0

TARGET_MODE_FLAGS: Final[dict[str, int]] = {
    "First": 0x1, "Last": 0x2, "Close": 0x4, "Strong": 0x8, "AnyInRange": 0x10, "Any": 0x20,
    "ManualActive": 0x40, "ManualPassive": 0x80, "Arc": 0x100, "None": 0x200, "Submerged": 0x400,
}
COLLISION_TYPES: Final[dict[str, int]] = {"Once": 1, "Continual": 2, "None": 4}

# --------------------------------------------------------------------------------------------------
# Map geometry
# --------------------------------------------------------------------------------------------------

#: CONFIRMED. Per-side mask/path frame in map px (research/maps/placement.md §1-2).
SIDE_WIDTH: Final[int] = 240
SIDE_HEIGHT: Final[int] = 320
MASK_BLOCK: Final[int] = 1
MASK_PATH: Final[int] = 2
MASK_WATER: Final[int] = 4
MASK_PAINTED: Final[int] = 8
#: CONFIRMED. Path link flag 0x4 = teleport (adds zero length) (ES §3.2). The underground bit is in unknowns.py.
LINK_FLAG_TELEPORT: Final[int] = 0x4
#: CONFIRMED structure / PROVISIONAL size. Spatial grid 24x16 cells; cell = (int)(screenW/24) x (int)(screenH/16),
#: INFERRED 20x20 on the 480x320 field (ES §5.3, UNKNOWN 8). [RE-BLOONS] formula CONFIRMED
#: (CBloonManager::RebuildGrid @0x10010c204-0x10010c247, CGlobalVariables+0 / +4); the Steam build's screen size
#: (widescreen layouts exist) is only known at run time, so the 20x20 value stays PROVISIONAL (dynamic check).
#: [verify1] World (screen-layout) origin of each field: the game's node points are ``f32(json) + side offset``
#: (CSparseGraphHelper::Load @0x1002349b2, offset from CMap::Load @0x100227c58-0x100227c88) and every position is
#: computed there. Values = the recorded CMap rects (x0, y0) of the 512x384 Steam layout: left (16, 0), right
#: (256, 0) (bloon-path fit of a real trace: right field exactly (256, 0)). The sim keeps side-local coordinates and
#: does the path arithmetic in world units (engine.paths), so float32 rounding matches the game.
FIELD_ORIGIN: Final[dict[str, tuple[float, float]]] = {"left": (16.0, 0.0), "right": (256.0, 0.0)}
GRID_COLS: Final[int] = 24
GRID_ROWS: Final[int] = 16
#: [verify1] CONFIRMED for the 512x384 Steam layout: every round record of a real trace has cell_w 21, cell_h 24
#: (= int(512 / 24), int(384 / 16)). Cells are taken on world coordinates (side-local + FIELD_ORIGIN).
GRID_CELL_PX: Final[tuple[float, float]] = (21.0, 24.0)

# --------------------------------------------------------------------------------------------------
# Rounds (ES §2.4; corrects research/economy_and_rules.md §6)
# --------------------------------------------------------------------------------------------------

#: CONFIRMED. Next-round timers (seconds), scheduled by the host:
NEXT_ROUND_AFTER_HOST_COMPLETE_S: Final[float] = 4.5  # 0x100b21230
NEXT_ROUND_AFTER_GUEST_COMPLETE_S: Final[float] = 4.0  # 0x100b14128 (when the guest's message reaches the host)
NEXT_ROUND_BOTH_COMPLETE_HOST_LAST_S: Final[float] = 2.0  # 0x100b0f114
NEXT_ROUND_GUEST_AFTER_HOST_S: Final[float] = 1.0  # needs CGameRules+2, never set -> dead (INFERRED)
#: CONFIRMED. Fail-safe at round start r: start + spawnWindow(r) + FAILSAFE_EXTRA_S + r.
FAILSAFE_EXTRA_S: Final[float] = 10.0
#: CONFIRMED. The guest converts the host start time with max(GUEST_MIN_START_DELAY_S, hostTime - myGameTime).
GUEST_MIN_START_DELAY_S: Final[float] = 0.0001

#: CONFIRMED. A wave Duration <= 0.1 is clamped to 0.1 before the time multipliers (rounds.md §2).
MIN_WAVE_DURATION_S: Final[float] = 0.1
#: CONFIRMED. At most one bloon spawns per wave per tick (CBloonWave::Process).
MAX_SPAWNS_PER_WAVE_PER_TICK: Final[int] = 1

#: CONFIRMED. Freeplay generator (CRoundFactory::ConstructFreeplayRound; rounds.md §6), x = round - FREEPLAY_BASE_ROUND.
FREEPLAY_BASE_ROUND: Final[int] = 43
FREEPLAY_GROUPS_PER_X: Final[float] = 0.2
FREEPLAY_GROUPS_BASE: Final[float] = 3.0
FREEPLAY_TYPE_WEIGHTS: Final[tuple[tuple[str, float, float], ...]] = (
    ("Rainbow", 11.0, 2.27272),
    ("Ceramic", 15.0, 1.66666),
    ("MOAB", 30.0, 0.83333),
    ("BFB", 45.0, 0.55555),
)
FREEPLAY_REMAINDER_TYPE: Final[str] = "ZOMG"
FREEPLAY_COUNT_LINEAR: Final[dict[str, tuple[int, int]]] = {"Rainbow": (4, 40), "Ceramic": (3, 20), "ZOMG": (0, 1)}
FREEPLAY_COUNT_MOAB: Final[tuple[int, int]] = (3, 3)  # 3 + (rng & 3)
FREEPLAY_COUNT_BFB: Final[tuple[int, int]] = (1, 1)  # 1 + (rng & 1)
FREEPLAY_INTERVAL: Final[dict[str, tuple[float, float]]] = {
    "Rainbow": (0.15, 0.02), "Ceramic": (0.3, 0.02), "MOAB": (1.3, 0.01), "BFB": (5.0, 0.02), "ZOMG": (0.8, 0.0),
}
#: CONFIRMED. Freeplay status (round > TargetRound): Ceramic health and max health = 38; non-MOAB pops into one child.
FREEPLAY_CERAMIC_HEALTH: Final[float] = 38.0

# --------------------------------------------------------------------------------------------------
# Bloons (ES §3)
# --------------------------------------------------------------------------------------------------

#: CONFIRMED. Sent MOAB-class top layer x0.5 while round < DifficultyMOABFullStrengthRound (bloons.md §4, ES §8.3).
SENT_MOAB_HEALTH_FACTOR: Final[float] = 0.5
#: CONFIRMED. ZOMG speed never below this fraction of its base speed.
ZOMG_MIN_SPEED_FRACTION: Final[float] = 0.5
#: CONFIRMED. Hidden late-freeplay speed factor in UpdateMotion: max(1, (round - A) / B * C).
LATE_SPEED_RAMP: Final[tuple[float, float, float]] = (85.0, 115.0, 6.6)
#: CONFIRMED. Child spacing cap: s = min(half sprite width, CHILD_SPACING_MAX_PX); per-type widths PROVISIONAL.
CHILD_SPACING_MAX_PX: Final[float] = 20.0
#: CONFIRMED. Hit-memory rings: projectile ids per bloon (20), MOAB-ancestor ids (16).
HIT_MEMORY_RING: Final[int] = 20
MOAB_ANCESTOR_RING: Final[int] = 16
#: CONFIRMED. Regrow: one layer every 3.0 s; half rate when glued; paused under these statuses (mask 0x25800001).
REGROW_INTERVAL_S: Final[float] = 3.0
REGROW_GLUED_RATE: Final[float] = 0.5
REGROW_PAUSE_STATUSES: Final[tuple[str, ...]] = ("Ice", "ShredBloon", "MoveOnCurve", "VacStatus", "Misdirection")
#: CONFIRMED. Napalm DoT threshold epsilon (rate - 0.0001).
NAPALM_RATE_EPSILON: Final[float] = 0.0001
#: CONFIRMED. CrippleMOAB duration multiplier on ZOMG.
CRIPPLE_ZOMG_DURATION_MULT: Final[float] = 0.35

# --------------------------------------------------------------------------------------------------
# Sends / economy / network (ES §1.3, §2.3, §8)
# --------------------------------------------------------------------------------------------------

#: CONFIRMED. Send queue capacity (CGameRules+0x3a4 = 5; the JSON key BloonSendQueueSize is never parsed).
SEND_QUEUE_SIZE: Final[int] = 5
#: CONFIRMED. Network cadences of the owner's authoritative game.
NET_TICK_INTERVAL_S: Final[float] = 2.0  # CGameNetTickMessage (cash, income, game time, ping, round)
NET_CASH_INCOME_INTERVAL_S: Final[float] = 0.5  # event 0x42 when changed
NET_COLLECTABLES_INTERVAL_S: Final[float] = 0.2  # event 0x1f
#: CONFIRMED. Clock sync: ahead > 0.05 -> processMul = max(0.1, 1 - 0.25 * min(ahead, 2)^2) (UI pacing only).
CLOCK_SYNC: Final[tuple[float, float, float, float]] = (0.05, 0.1, 0.25, 2.0)

# --------------------------------------------------------------------------------------------------
# Powers (ES §9)
# --------------------------------------------------------------------------------------------------

#: CONFIRMED. Initial elapsed = MaxCooldown x this when HasInitialCooldown (default true).
POWER_INITIAL_ELAPSED_FRACTION: Final[float] = 0.5
#: CONFIRMED. ``PowerCooldownMultiplier`` is never read by the binary (dead config).
POWER_COOLDOWN_MULTIPLIER_IS_READ: Final[bool] = False

# --------------------------------------------------------------------------------------------------
# RNG (ES §7)
# --------------------------------------------------------------------------------------------------

#: CONFIRMED. MINSTD (tower RNG, round RNG): x = x * 48271 mod (2^31 - 1).
MINSTD_MULTIPLIER: Final[int] = 48271
MINSTD_MODULUS: Final[int] = 2**31 - 1
#: CONFIRMED. Lehmer / minstd_rand0 (RandomFire points, ReSeedTowers): x = x * 16807 mod (2^31 - 1).
LEHMER16807_MULTIPLIER: Final[int] = 16807
#: CONFIRMED. RandomFire converts a draw to [0,1) with x * 4.656613e-10.
LEHMER_TO_UNIT: Final[float] = 4.656613e-10

# --------------------------------------------------------------------------------------------------
# Rulesets
# --------------------------------------------------------------------------------------------------

#: CONFIRMED (economy_and_rules.md §1, ES §9.1): Default.mode -> Difficulty/Medium.mode -> Modes/<mode>.mode ->
#: each Modes/<rule>.mode of the ruleset.
MODE_FILE_DEFAULT: Final[str] = "Default/Default.mode"
MODE_FILE_DIFFICULTY: Final[str] = "Difficulty/Medium.mode"
DEFAULT_MODE: Final[str] = "Assault"
#: Boosts Only arena; FreePowerups_BoostsOnly vs BoostsOnly alone is open (open question #4, doc removed 2026-11-06).
DEFAULT_RULESET: Final[str] = "FreePowerups_BoostsOnly"

# --------------------------------------------------------------------------------------------------
# Statuses, modifiers, spawn modifiers, collectables (ES §5.7, §6.2, §6.4, §8.1, §9)  [WS4]
# --------------------------------------------------------------------------------------------------

#: CONFIRMED (ES §3.1). Statuses that stop movement for the tick (CIceStatusEffect "stop" / Stun 0x40).  [WS4]
STATUS_STOP: Final[tuple[str, ...]] = ("Ice", "Stun")  # [WS4]
#: CONFIRMED (ES §3.5). Statuses that halve the regrow timer rate ("Glue or StrongGlue").  [WS4]
REGROW_GLUE_STATUSES: Final[tuple[str, ...]] = ("Glue", "StrongGlueTop", "StrongGlueBottom")  # [WS4]
#: CONFIRMED (ES §5.7). Freeze ORs this damage type into the bloon's immunity mask while active.  [WS4]
FREEZE_EXTRA_IMMUNITY: Final[str] = "Piercing"  # [WS4]
#: CONFIRMED (ES §5.7). StrongGlue on MOAB-class bloons: duration x this.  [WS4]
STRONG_GLUE_MOAB_DURATION_MULT: Final[float] = 0.5  # [WS4]
#: CONFIRMED (ES §3.4, §5.7). Statuses that carry the overkill of the hit into the pop (read by WS2 at pop).  [WS4]
OVERKILL_STATUSES: Final[tuple[str, ...]] = ("MultiLayerDamage", "RBEDamage")  # [WS4]

#: CONFIRMED (ES §6.2). Modifier stats truncated to int after each [a, b] step.  [WS4]
MODIFIER_INT_STATS: Final[frozenset[str]] = frozenset({"PoppingPower", "Damage", "FireCount", "CollectableMoney"})  # [WS4]
#: CONFIRMED (ES §6.2, CTowerManager::CombineModifiers). Only these stats carry over from village auras.  [WS4]
AURA_CARRY_STATS: Final[tuple[str, ...]] = (  # [WS4]
    "Cost", "TargetRange", "FireDelay", "Cooldown", "AbilityCooldown", "CashPerPop", "PoppingPower",
    "CanTargetCamo", "CanPopAllBloons",
)
#: CONFIRMED (ES §6.2). Village auras live on priority level 0.  [WS4]
AURA_PRIORITY_LEVEL: Final[int] = 0  # [WS4]

#: CONFIRMED (ES §8.1, §9.3). Spawn-modifier "Affects" flags ("PlayerSent" = flag 4).  [WS4]
SPAWN_MODIFIER_AFFECTS_FLAGS: Final[dict[str, int]] = {"PlayerSent": 4}  # [WS4]
#: CONFIRMED (ES §9.1). Power categories dispatched specially by CPowerButton::FirePower.  [WS4]
POWER_CATEGORY_TOWER: Final[str] = "Tower"  # [WS4] category 3: CGameScreen::ActivateTowerBoost (event 32)
POWER_CATEGORY_BLOON: Final[str] = "Bloon"  # [WS4] category 4: CGameScreen::ActivateBloonBoost (event 33)

# --------------------------------------------------------------------------------------------------
# Targeting (ES §4.2)  # [WS3]
# --------------------------------------------------------------------------------------------------

#: CONFIRMED (ES §4.2, CAircraft::FindTargetFromParentMode @0x10029de16): aircraft target with the parent tower's
#: mode through the global getters with this range.  # [WS3]
AIRCRAFT_GLOBAL_RANGE: Final[float] = 1000.0  # [WS3]

# --------------------------------------------------------------------------------------------------
# Registry of PROVISIONAL constants (ES UNKNOWN list / dynamic confirmation plan). It may only shrink.
# --------------------------------------------------------------------------------------------------
PROVISIONAL: Final[tuple[str, ...]] = (
    "SLOT_ORDER host=slot0",  # ES UNKNOWN 13
)
