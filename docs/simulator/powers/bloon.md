# Bloon powers in the simulator (category `Bloon`)

Status of every Bloon power in the Python engine, with the binary evidence (BTD Battles 1, Steam/macOS 6.24,
`game_data/bin/BTDB-Steam`). Data: `PowerDefinitions/BloonPower_*.power`, `WeaponDefinitions/BloonPower/*.weapon`,
`TowerDefinitions/BloonPower.tower` (an agent tower with no weapons). Code: `bloonsim/engine/tasks/powers.py`
(`ApplyBloonSpawnModifier` handler), `bloonsim/engine/tasks/powers_bloon.py` (everything the modifier does afterwards),
`bloonsim/match/powers.py` (activation / arrival). Tests: `tests/powers/test_bloon_powers.py`.

Research background: `research/powers/bloon.md`. Bloon Boost itself: `engine_semantics.md` §9.3.

## Common mechanics (CONFIRMED)

| Step | What happens | Evidence |
|---|---|---|
| Activation | Category 4 → `CGameScreen::ActivateBloonBoost`. `TargetingSide` 2 (Opponent) fires the weapon on the opponent's field, 1 (Self) on the caster's own field. In the sim Opponent powers travel as a `bloon_boost` NetMessage (window starts on arrival; under `MatchConfig.spectator` they fire at once, ES §9.3); Self powers fire at once on the caster's field (the authoritative one). `SandboxGame == 1` (GameRules+0x3b8) sends everything to self (not in Assault). | @0x1004d4eaa, TargetingSide switch 0x1004d5194-0x1004d523b |
| Parse | `ApplyBloonSpawnModifier` keys: Persists (-1), Duration (12), Affects ("Player"→4, "Natural"→2), AffectsChildren (true), TargetingFilter, Bloon/Camo/Regrow cost, Interval, IncomeNegative/Positive, Speed, Health multipliers (1.0), UpgradeBloon (0), UpgradeBloonMax (ZOMG), ParticleEffect / CompoundEffect / BonusHealthEffect. | `CWeaponFactory::ReadTask` 0x1000b4050-0x1000b4600; task ctor @0x10018ea5a |
| Apply | `SBloonSpawnModifier` (remaining = Duration) → `CBloonManager::AddBloonSpawnModifier`, then `CRoundManager::ApplyModifierToWaves` copies (IntervalMult, remaining, id) into every queued sent wave. A wave enqueued later copies the live modifiers too (`SendBloonWave`). | @0x10018ebd8, @0x100156df2, ES §8.1 |
| At spawn | Per modifier, in insertion order: Affects test (sent: 4, natural: 2) → TargetingFilter on the current type (failing bloons do **not** use up Persists) → Persists (skip at ≤ 0, else −1) → UpgradeBloon rank-up → HealthMultiplier (health = max health = f32(HM × max health)) → SpeedMultiplier: `BloonSpeedBoost` status ×SM, duration = remaining, layers = AffectsChildren ? −1 : 1, carrying the modifier's filter. A second speed modifier's status is discarded (`AddStatusEffect` refresh = 0): **the oldest wins**. Then the sent-MOAB ×0.5 health on the final type. | `CBloonManager::Add` 0x100109656-0x100109d6b, 0x100109de7; `AddStatusEffect` 0x100172c24 |
| Children | `PopBloon` copies a status only to children its filter accepts: a MOAB-only boost reaches a BFB's MOABs, not a MOAB's Ceramics. Copies get the full original duration back (ES §9.3). | 0x10010b7bb |
| Upkeep | `persists == 0` → removed at once; else `remaining > 0` → −dt; else removed. Removal also deletes the copies in the sent queue (`CRoundManager::RemoveModifier`). | `CBloonManager::Process` 0x10010b910-0x10010b9d5; @0x100156ff6 |
| Send price | `m = Π BloonCostMult`; for types ≤ 0xfff: ×(CamoCostMod × Π CamoCostMult) if camo, ×(RegenCostMod × Π RegrowCostMult) if regrow; cost = f32(m × Cost). All modifiers of the sender's own field, regardless of Affects or remaining (float32). | `CalculateSetCost` @0x1004b43b0 |
| Visuals | [fix-sends] Simulated as no-op statuses (they are in the bloon's status mask): ParticleEffect (any modifier that sets it) → BloonSpeedBoostEffect 0x200000 (remaining, layers and filter of the speed status; expires at remaining < 0; a child copy keeps the parent's *remaining*); CompoundEffect on MOAB/BFB/ZOMG → MOABSpeedBoostEffect 1<<35 (one layer, expires at remaining <= 0). BonusHealthEffect → MOABHealthBoostEffect 1<<36 is **not** emitted: it ends on the armour sprite's animation (ES §9.3). | `CBloonManager::Add` 0x10010983d-0x100109d2b; `CParticleEffectStatusEffect` Process @0x1001fa93a, GetCopy @0x1001fa830; `CVisualStatusEffect::Process` @0x10059fb2c |

## Per power

Values are read from the data at run time; the table repeats them for reference.

| Power | Status | Task tree | Effect as implemented | Notes / evidence |
|---|---|---|---|---|
| BloonPower_Boost | done (earlier, ES §9.3) | Effect, ApplyBloonSpawnModifier | sent bloons spawning in the 12 s window: speed ×1.2 | C++ native |
| BloonPower_CrowdedBloons | done | Effect, ApplyBloonSpawnModifier | 15 s: IntervalMult 0.66667 on the sent queue: head wave threshold `f32(interval × f32(0.66667))` while the modifier lives; copies removed at expiry | Python only |
| BloonPower_JamPacked | done | Effect, ApplyBloonSpawnModifier | 12 s: IntervalMult 0.5 + speed ×1.15; Count 2 | description says 10 s, data 12 s (data wins) |
| BloonPower_UpgradeBloons | done | Effect, ApplyBloonSpawnModifier | 20 s window, the next 15 sent bloons of Red..Zebra each +1 rank (max Rainbow). Only the type changes; health stays; an upgraded regrow bloon's history is emptied (its lineage never regrows back to it) | rank table @0x100b12260; `apply_rank_increase_to_bloon` @0x100106da3 (unchanged when type ≥ max; n steps; min(type, max)); Regen deque cleared 0x100106e97 |
| BloonPower_CamoRegrowEfficiency | done | Effect, ApplyBloonSpawnModifier (TargetingSide Self) | 15 s on the caster's own field: camo multiplier `f32(CamoCostMod × 0.6)`, regrow `f32(RegenCostMod × 0.6)` in the caster's send prices; MOAB-class prices unchanged | INFERRED: the spawning screen's game (+0x1c8) is the own field (Self cost powers would otherwise do nothing; Budget Bloons is Self too) |
| BloonPower_ImprovedBoost | done | Effect, ApplyBloonSpawnModifier | 12 s, speed ×1.4 | C++ native |
| BloonPower_QuickShot | done | Effect, ApplyBloonSpawnModifier | 20 s window, the next 8 non-MOAB sent bloons speed ×2.0 (MOAB-class neither boosted nor counted) | Persists counted per bloon after the filter |
| BloonPower_LongBoost | done | Effect, ApplyBloonSpawnModifier | 20 s, speed ×1.25 | C++ native |
| BloonPower_SuperBoost | done | Effect, ApplyBloonSpawnModifier | 10 s, speed ×1.5 | C++ native |
| BloonPower_MoabBoost | done | Effect, ApplyBloonSpawnModifier | 15 s, MOAB/BFB/ZOMG speed ×1.5; BFB → MOAB children keep it, MOAB → Ceramics do not | filter on the status |
| BloonPower_BeefyMoabs | done | Effect, ApplyBloonSpawnModifier | 20 s, MOAB-class health ×1.5 (SpeedMultiplier 1.0: no status) | armour overlay visual only |
| BloonPower_TurboMoabs | done | Effect, ApplyBloonSpawnModifier | 20 s window, the next 2 MOAB-class sends speed ×1.75, AffectsChildren (filtered as above) | |
| BloonPower_EmpoweredMoabs | done | Effect, ApplyBloonSpawnModifier | 15 s, MOAB-class health ×1.35 and speed ×1.35 | |
| BloonPower_MegaBoost | done (banned in Default.mode) | Effect only | hard-coded modifier on the target field: 10 s, UpgradeBloon 1, max ZOMG, Affects 6 (natural **and** sent), no filter, Persists −1. A Rainbow becomes a 1-HP Ceramic, a Ceramic a 10-HP MOAB (halved when sent) | `ActivateBloonBoost` 0x1004d4f36-0x1004d50e4 special-cases power index 0x17 (24th name of the `CPowerFactory` list = `BloonPower_MegaBoost`). `BloonBoostUpgradeSendBloons` / `WaveBloons` (GameRules+0xa9/+0xaa) have no reader (full scan) |

## C++ full engine

[pkg8] `bloonsim/cpp/full` applies every Bloon power: `fs_powers.cpp:pw_apply_at_spawn` is `apply_at_spawn` (the
first speed status wins, filters, persists, rank-ups, health, the visual statuses, the sent MOAB halving),
`fs_bloons.cpp` has the upkeep (persists 0, `RemoveModifier`) and the empty Regen history after a rank-up,
`fs_match.cpp:bloon_boost_arrival` adds Mega Boost's hard-coded modifier, and Camo Regrow Efficiency takes the
generic Self branch. `bloonsim/fast/powers.py:bloon_power_reason` / `spawn_modifier_reason` only refuse param shapes
the C++ reader cannot evaluate (a TargetingFilter that is not Include / Exclude lists of names, an unknown
UpgradeBloonMax, non-numeric cost factors). `powers_bloon.native_bloon_power` (the old speed-boost-only routing) is no
longer used by the bridge.

## Deliberate deviations / open points

* Expired copies with IntervalMult exactly 1.0 are left in the sent waves (they cannot change a spawn time); the game
  deletes them. Kept so Bloon Boost states stay digest-identical to the C++ engine.
* Visual statuses (0x200000, 1<<35, 1<<36) are not simulated.
* The Misdirection check before a rank-up is not modelled (Cobra Misdirection is not implemented; a fresh spawn never
  has the status in the sim).
* `TargetingFilter` with `Type: "BloonWave"` (the wave filter at task +0x220) does not occur in the data and is not
  modelled; StatusEffect filter terms are not evaluated at spawn (none in the data).
* IncomeNegative/PositiveMultiplier (Budget Bloons) belong to the Economy powers.
