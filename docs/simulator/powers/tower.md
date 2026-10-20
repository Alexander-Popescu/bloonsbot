# Tower powers (category `Tower`) in the simulator

Branch `pw-tower`. Code: `bloonsim/engine/tasks/powers_tower.py` (activation, broadcast statuses, Bloon Snipe target,
Mega Boost), `bloonsim/engine/modifiers.py` (TowerModifier, unchanged). Tests: `tests/powers/test_tower_powers.py`.
Data: `PowerDefinitions/TowerPower_*.power`, `WeaponDefinitions/TowerPower/TowerPower_*.weapon`,
`TowerDefinitions/TowerPower.tower`. Binary: `game_data/bin/BTDB-Steam` 6.24 (addresses below).

Status words: **CONFIRMED** (data + binary read), **INFERRED** (stated reason), **knob** (`bloonsim/unknowns.py`).

## 1. Common to every tower power

### 1.1 Activation (CONFIRMED)

`match.powers.activate_power` (button, tracker, global lock: ES §9.1) calls `powers_tower.activate_tower_power` for
category `Tower`. That function is `CGameScreen::ActivateTowerBoost(info, player, ...)` @0x1004d44a8:

1. Power type id 0x25 (0x1004d46f1) = `TowerPower_MegaBoost` (38th name registered by the CPowerFactory ctor,
   string load @0x100039bec): `ActivateTowerMegaBoost` (§3.14).
2. Rule `TowerBoostIgnoreDefaultBehaviour` (SGameRulesInfo+0x8b read @0x1000874f8; tested as CGameRules+0x9b at
   0x1004d4783-0x1004d4791) set: stop. It is true only in `Modes/MegaBoosts.mode`, so there a normal tower power would
   do nothing either.
3. `CPowerFactory::FirePowerTasks(type, (W - W*player, H/2), player, player, 0, false)` @0x10012b5aa (call
   0x1004d480e): the transient TowerPower agent (`TowerPower.tower`: TargetingMode Strong, CanTargetCamo) gets the
   power weapon; `weapon+0xc8 = CBloonManager::GetStrongestBloon(position, Mod.TargetRange(weapon TargetRange))`
   (0x10012b9ab-0x10012b9de; the jump table at 0x10012b850 picks GetFirst/Last/Closest/Strongest from the agent's
   TargetingMode); then `CWeapon::Fire` (vtable+0x70 = @0x10036db8e). Fire does not test `RequiresTargetToFire`.

The weapon's task tree runs on the caster's field with `tower=None`, origin (0, 0) and no task reference (the
TaskContext `match.powers._fire_power_tasks` builds), so Tower Boost runs exactly as before (golden digests
unchanged). The target is computed only when a root task can read it (`_uses_target`: Bloon Snipe).

### 1.2 Uses and cooldown (CONFIRMED, ES §9.1)

`Count` uses; cooldown `max(MaxCooldown - reducers, MinCooldown)`; first charge at `MaxCooldown * 0.5`
(HasInitialCooldown); `PowerGlobalCooldown` 4 s outside Boosts Only. Values per power in §2.

### 1.3 The TowerModifier (CONFIRMED, ES §6.2, §9.2)

Every power but Bloon Snipe and Mega Boost has `TowerModifier { Range 100000 (62500 world), PriorityLevel 1,
Duration D, ModifyNewlySpawnedTowers false, ModifyMovingTowers false, TaskPersistsWithDuration true }`.

* Targets: the caster's towers existing at the cast, plus their aircraft (`boosts_affect_aircraft`, CONFIRMED).
  Towers placed during the window get nothing.
* Stack: level 1, `x*a + b` per pair in float32, ints truncated (PoppingPower, Damage); several level-1 modifiers
  multiply (re-cast stacks: `power_reactivation = "stack"`, CONFIRMED).
* Window: `elapsed += dt` (float32) from the cast tick; removed when `elapsed >= D` (Tower Boost: 721 ticks).
* `TaskPersistsWithDuration` (+0x3ed, ReadJSON 0x1003988ef) is read only by `HandleEvent(CTowerRemovedEvent)`
  @0x100399660: with a positive Duration the task survives the removal of its user tower. Powers have no user tower
  in the sim, so it has no effect here.
* The `Effect` child (`tower_boost_effect.json`) is visual.

### 1.4 Broadcast statuses (CONFIRMED)

Camo Shred, Damage Boost and the three Big Bloon powers carry `StatusEffect` tasks with `TargetAll`,
`ApplyOnSpawn`, `ApplyForDuration`, `ApplyToNatural`, `ApplyToPlayerSent` true. Before this branch the engine
ignored them (no bloon was hit). `engine.tasks.core.status_effect` now hands any StatusEffect with one of
TargetAll / ApplyOnSpawn / ApplyForDuration to `powers_tower.fire_status_effect`.

Keys (CWeaponFactory::ReadTask): ApplyOnSpawn +0x2a8 @0x1000b2fc4, ApplyForDuration +0x2aa @0x1000b3002,
ApplyToNatural +0x298 @0x1000b3040, ApplyToPlayerSent +0x299 @0x1000b307e, TargetAll +0x2a9 @0x1000b30bc, RemoveOnPop
+0x2ab @0x1000b30fa, DamageRate +0x200 @0x1000b2b57, Amount +0x254 (u32) @0x1000b2d09, Kill +0x21c @0x1000b2ccb.
Ctor @0x1003957c4 defaults: DamageRate -1.0, Amount 0, NumPersists 0, ApplyToPlayerSent true, RemoveOnPop true, the
others false.

| Step | Binary | Sim |
|---|---|---|
| FireAt | `CApplyStatusEffectTask::FireAt` @0x100395984: `0 >= time` -> `time = Duration`; ApplyOnSpawn -> subscribe CBloonSpawnedEvent; TargetAll -> `GetBloonsInRange(pos, Mod.TargetRange(weapon TargetRange))` @0x100108af6 with the task filter on the manager (+0x48), `Apply` each; else `Apply(bloon)`; neither ApplyForDuration nor ApplyOnSpawn -> Terminate | `fire_status_effect`: grid rows (`rows_in_range`, camo and underground allowed: GetBloonsInRange tests only popped / locked / active / range / filter), filter, `apply_power_status`; live task kind `status_on_spawn` (`StatusTaskState`) |
| Process | @0x100395958: `time > 0` -> `time -= dt`, else Terminate | `live_status_task` |
| Spawn | `HandleEvent(CBloonSpawnedEvent)` @0x100396bac: filter, then sent (event+0x10) needs ApplyToPlayerSent, natural needs ApplyToNatural; `Apply` | `status_task_on_spawn`, called from `special.on_bloon_spawned` in subscription (task) order together with the Ninja BloonSpawnedEvent tasks |
| Apply | @0x100395b16: re-tests the filter; the status duration is `Mod.StatusDuration(time)` (+0x1e8), the **remaining task time** | `apply_power_status(remaining)` |

Consequences: a bloon spawned (natural or sent) 5 s into a 20 s window gets a 15 s status; bloons created by pops
are not spawns (`PopBloon` @0x10010b13c does not call `CBloonManager::Add`) and get only the parent's copies.

Status classes:

| Status | Binary | Sim |
|---|---|---|
| DamageMultiplier | `CDamageMultiplierStatusEffect(dur, layers, m = DamageRate, a = (float)Amount)` (Apply 0x1003965b0-0x1003965eb, ctor @0x100496c9e with an **empty** filter). `CBloon::ApplyDamage` @0x100173696: `d = d*m + a` (0x100173704-0x10017370c) before `health -= d`. Process @0x100496e80: `remaining -= dt`, expired at `<= 0`. GetCopy @0x100496dce: the child gets the parent's remaining time | built in `_apply_damage_multiplier` as `params["Multiplier"/"Add"]` (read by `status.damage_multiplier`); no DoT, no filter kept, so pop copies reach every child |
| MultiLayerDamage with Duration | `CMultiLayerDamageEffect(Kill, dur, RemoveOnPop)` (0x100396630). Apply @0x1001e92aa expires it only if `health >= 0 and 0 >= remaining`; Process @0x1001e92da counts a positive remaining down; GetCopy @0x1001e932c keeps the remaining time | `_apply_timed_multilayer`: a live instance (`flag_0x74` = Kill, RemoveOnPop false); `status._overkill_copy_apply` keeps a copy with remaining > 0 live |
| MOABSlow | `CModifySpeedStatusEffect(dur, Mod.StatusSpeedScale(SpeedScale), 0x400000000, layers, task filter, keep=0)` (0x100395f21-0x100395f57) | `status.apply_status` with Duration = remaining (copies reset to the full duration, filter kept) |
| HoldBloon | `CHoldBloonStatusEffect` (0x1003960db); Process is empty | `status.apply_status` (existing: inactive + no movement until removed) |

`NumPersists` 0 (the ctor default) never drops an effect: `CBloon::ClearStatusEffects` @0x10017270c drops it only
when the decremented counter reaches 0.

## 2. Per power

Uses / cooldowns from the `.power` files; values from the `.weapon` files. "Tasks" = the root tasks of the weapon.

### 2.1 Tower Boost (`TowerPower_Boost`): implemented, CONFIRMED (ES §9.2)

| Field | Value |
|---|---|
| Uses / MaxCooldown / MinCooldown | 3 / 30 / 15 |
| Tasks | TowerModifier (D 12, Cooldown/FireDelay x0.55556) + visual Effect |
| Effect | attack rate x1.8 on towers existing at the cast: 720 boosted TOWERS phases (721 modifier updates; the modifier dies in the frame its timer reaches 12.0, before the towers run). Verified on the mine trace, window 10817-11537 (ROADMAP A6, `tests/trace_real/test_tower_boost_window_mine.py`) |

### 2.2 Range Boost (`TowerPower_RangeBoost`): implemented, CONFIRMED

| Field | Value |
|---|---|
| Uses / Max / Min | 3 / 30 / 15 |
| Tasks | TowerModifier (D 20: Cooldown, FireDelay x0.66666667; TargetRange, ProjectileLifetime, ProjectileCutOff x1.6) + Effect |
| Effect | TargetRange read by `weapons.weapon_range` / targeting / aura range; ProjectileLifetime and ProjectileCutOff by `projectiles` on the fire-time snapshot |

### 2.3 Camo Shred (`TowerPower_CamoShred`): implemented, CONFIRMED

| Field | Value |
|---|---|
| Uses / Max / Min | 3 / 30 / 15 |
| Tasks | TowerModifier (D 20: Cooldown/FireDelay x0.833333, CanTargetCamo [true, true]); StatusEffect DamageMultiplier (DamageRate 1.0, Amount 1, D 20, filter Include StatusEffect Camo, broadcast); StatusEffect MultiLayerDamage (Kill, RemoveOnPop false, D 20, same filter, broadcast); Effect |
| Effect | existing towers see camo for 20 s; every camo bloon on the field (and every camo bloon spawned in the window) takes `d*1 + 1` per hit and pops through layers (live MultiLayerDamage with Kill) for the rest of the window; children of a popped camo bloon keep both effects (empty filters, remaining time kept) |

### 2.4 Pop Boost (`TowerPower_PopBoost`): implemented, CONFIRMED

| Field | Value |
|---|---|
| Uses / Max / Min | 3 / 30 / 15 |
| Tasks | TowerModifier (D 20: Cooldown/FireDelay x0.833333, PoppingPower x2) + Effect |
| Effect | pierce `trunc(n*2)` on projectiles fired in the window (snapshot) |

### 2.5 Damage Boost (`TowerPower_DamageBoost`): implemented, CONFIRMED

| Field | Value |
|---|---|
| Uses / Max / Min | 3 / 30 / **18** |
| Tasks | TowerModifier (D 13: Cooldown/FireDelay x0.833333, Damage [1, 1]); StatusEffect MultiLayerDamage (Kill, RemoveOnPop false, D 13, filter Exclude BloonType MOAB/BFB/ZOMG, broadcast); Effect |
| Effect | `Damage` tasks deal `trunc(d*1 + 1)` (DoT statuses do not read Mod.Damage); non-MOAB-class bloons pop through layers for the rest of the window |

### 2.6 Improved Towers Boost (`TowerPower_ImprovedBoost`): implemented, CONFIRMED

3 / 30 / 15. TowerModifier D 10, Cooldown/FireDelay x0.5. Attack rate x2.

### 2.7 Long Tower Boost (`TowerPower_LongBoost`): implemented, CONFIRMED

3 / 30 / 15. TowerModifier D 20, Cooldown/FireDelay x0.625.

### 2.8 Intense Tower Boost (`TowerPower_IntenseBoost`): implemented, CONFIRMED

3 / 30 / 15. TowerModifier D 9, Cooldown/FireDelay x0.476190476190476.

### 2.9 Empowered Towers (`TowerPower_Empowered`): implemented, CONFIRMED

3 / 30 / 15. TowerModifier D 16, Cooldown/FireDelay x0.540540540540541, TargetRange x1.2 (no ProjectileLifetime).

### 2.10 Big Bloon Beatdown (`TowerPower_BigBloonBeatdown`): implemented, CONFIRMED

| Field | Value |
|---|---|
| Uses / Max / Min | **4** / 30 / 15 |
| Tasks | TowerModifier (D 22, no Modifier: visual only); StatusEffect DamageMultiplier (DamageRate 2.0, D 22, filter Include BloonType MOAB/BFB/ZOMG, broadcast); Effect |
| Effect | MOAB-class bloons on the field and those spawned in the window take `d*2`; the Ceramics of a MOAB popped in the window inherit `x2` for its remaining time (empty status filter) |

### 2.11 Big Bloon Buster (`TowerPower_BigBloonBuster`): implemented, CONFIRMED

3 / 30 / 15. As Beatdown with DamageRate 3.0 and D 18.

### 2.12 Big Bloon Slow (`TowerPower_BigBloonSlow`): implemented, CONFIRMED

| Field | Value |
|---|---|
| Uses / Max / Min | 3 / 30 / 15 |
| Tasks | TowerModifier (D 15, visual); StatusEffect MOABSlow (SpeedScale 0.25, D 15, filter Include BloonType MOAB/BFB/ZOMG, broadcast); Effect |
| Effect | MOAB-class speed x0.25 (the data value; the description's "60% slower" is not what runs) for the rest of the window; a BFB's MOABs (and a ZOMG's BFBs) popped in the window get a copy with the full remaining-at-application duration (CModifySpeedStatusEffect GetCopy reset, ES §5.7) |

### 2.13 Bloon Snipe (`TowerPower_Snipe`): implemented, CONFIRMED

| Field | Value |
|---|---|
| Uses / Max / Min | **5** / **10** / **5** |
| Tasks | Effect (`bloon_snipe.json`, Duration 0.3, ApplyToTarget, FollowTarget; children Damage Plasma 1000000000, StatusEffect MultiLayerDamage Kill); StatusEffect HoldBloon (NumPersists 1, Duration 1.0) |
| Target | `GetStrongestBloon` @0x100107fbe (`powers_tower.get_strongest_bloon`): eligible = not popped (+0x2fc), not locked (+0x2f8), active (+0x2f9), in range with HitAddon, manager filter; **no camo test**. It walks the strength-sorted grid (`RebuildGrid` @0x10010c1f0 keeps a second hook per bloon, cell lists +0x1888 and overflow +0x3098 stable-sorted by `BloonCompare_StrengthThenDistance` @0x100109525 at 0x10010c51a-0x10010c580): overflow list first (its first eligible = starting best), then cells x-major taking the first eligible bloon that strictly beats the best. Result: highest file RBE, ties -> smaller distance to the path end, exact ties -> first in scan order |
| Effect | at the cast the target gets HoldBloon (inactive: untargetable, no collision/AoE, no movement); `CEffectTask::FireAt` @0x1003baabc stores the bloon (+0x268); after the 0.3 s countdown (the sprite's 0.885 s animation is longer) the children hit it: 1e9 Plasma then MultiLayerDamage Kill, so it dies with no children. With no eligible bloon the use is spent and nothing happens (no target test in `CPowerButton::ButtonPressed` @0x100464ee2, `FirePower` @0x100465736, `CWeapon::Fire`) |

### 2.14 Tower Mega Boost (`TowerPower_MegaBoost`): implemented, CONFIRMED + 2 knobs

Banned by `Default.mode` (`LobbyRules.BannedPowers`); forced in `Modes/MegaBoosts.mode` with
`TowerBoostUpgradePath -2`, `TowerBoostIgnoreDefaultBehaviour true`. Uses / Max / Min 3 / 30 / 15. The weapon is one
visual Effect; the behaviour is code (`powers_tower.mega_boost`, `mega_path`):

1. `ActivateTowerMegaBoost(player, seed, flag)` @0x1004d3dde. Selection: the player's tower-manager list
   (`side.towers` without aircraft and power agents). With `TowerBoostUpgradeTowerCount` (rules+0xa0, -1 in every
   mode) in `1 .. n-1`, libc `rand() % size` picks that many upgradable towers (0x1004d3eaa-0x1004d4041; the sim uses
   the `libc_rand_source` stand-in stream); else all. Engineer sentries (type bits 30/31,
   0x1004d406d-0x1004d4089) are dropped.
2. A selected tower with `ConfirmLevel4FirstUpgrade` (STowerInfo+0x1c8, CTowerFactory::Create 0x10009caa8; the
   Super Monkey) at path-1 tier 3 opens the "Temple Sacrifice" dialog for the activating player (0x1004d41de). The
   answer is the `flag`: **knob `mega_boost_temple_choice`** ("decline" default: ButtonPressed 0x1004cfc8b calls
   with flag 0; "accept": 0x1004cfcd7, flag 1).
3. `UpgradeTowersFromBoostActivation(selection, flag, seed, isLocal)` @0x1004cfea0: sends
   SOpponentActivatedTowerMegaBoost (event 0x31, flag, seed) to the opponent; with flag, the temple candidates' sell
   flag (+0x145) is cleared during the pass (so one new Temple does not sacrifice another candidate; **not modelled**:
   the sim's Sacrifice has no sell flag); `state = seed mod (2^31-1)`, 0 -> 1; per tower (a temple candidate without
   flag is skipped before the draw): `state = MINSTD(state)`, `fallback = state & 1`,
   `UpgradeTowerFromTowerBoostActivation(tower, TowerBoostUpgradePath, fallback)` @0x1004d3cc2.
   **Seed: knob `mega_boost_seed`** (the client passes `CApp::m_gameTime+0x18`, a wall-clock counter: 0x1004d4704,
   0x1004cfc92; "stream" draws a stand-in from rng stream `player<i>.mega_boost_seed`).
4. `GetTowerUpgradePathForTowerBoostActivation(tower, rule, fallback)` @0x1004d3b8e (levels a, b of the two
   paths): rule >= 0 -> rule; a or b = 4 -> `a > b ? 1 : 0`; 3/2 -> path 1; 2/3 -> path 2; rule -1 or a = b ->
   fallback; rule -2 -> the higher path; other negative -> `a >= b ? 1 : 0`; then -1 when that level is above 3 or
   at least 2 while the other is at least 3. The tower must also have its +0x146 flag (**INFERRED**: a type with
   upgrade levels) and the upgrade must exist (`CTowerFactory::ApplyUpgrade`: a legal combo in the sim).
5. `CTowerManager::UpgradeTower(tower, path, 0, 0, 1)` @0x10016e70e: free (no cash), total spent (+0x1b4)
   unchanged (only raised with the third argument, 0x10016e7d7), CTowerUpgradedEvent, special abilities, placement
   sequence (a Temple sacrifices at once). The sim emits TOWER_UPGRADED with `cost 0`, `mega_boost: True`.
6. FirePowerTasks of the player's Tower power (visual only, 0x1004d41d4); `IgnoreDefault` skips the normal one.

Not modelled: the dialog time (applied in the action's tick); `TowerBoostUpgradeTower` (+0x9c) is not read on these
paths; MaxUpgradePath caps are not tested by the binary path either.

## 3. Shared-file edits (merge by hand)

| File | Edit |
|---|---|
| `bloonsim/engine/tasks/__init__.py` | one import line for `powers_tower` |
| `bloonsim/match/powers.py` | Tower branch of `activate_power` calls `powers_tower.activate_tower_power` |
| `bloonsim/engine/tasks/core.py` | `status_effect`: TargetAll / ApplyOnSpawn / ApplyForDuration -> `powers_tower.fire_status_effect` |
| `bloonsim/engine/tasks/special.py` | `on_bloon_spawned` also dispatches live tasks of kind `status_on_spawn` (same scan, subscription order) |
| `bloonsim/engine/status.py` | `_overkill_copy_apply`: a MultiLayerDamage copy with remaining > 0 stays live |
| `bloonsim/unknowns.py` | knobs `mega_boost_seed`, `mega_boost_temple_choice` (digested only when not default) |

## 4. Open points

* **Grid freshness** (INFERRED): a power fires in the sim's APPLY_ACTIONS phase; the target search and TargetAll build
  a grid from the current rows (and drop it again). The game's grid is the one of the last `RebuildGrid`, so a bloon
  spawned after it (previous frame's CRoundManager) may be missing in the game but present in the sim.
* Power position: the agent fires from `(W - W*player, H/2)`; with the 62500 range every bloon and tower is in
  range, so the sim keeps origin (0, 0).
* Mega Boost: seed and temple answer are knobs; the temple sell-flag protection is not modelled.
