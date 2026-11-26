# Port P5: towers, weapons and tasks against the decompile (continues `port_p3.md`)

Decompiles: `tools/ida_run.py --db portP5 decomp <addr>...` (`game_data/ida/out_portP5/`, `out_portP5b/` after the
first copy broke); CWeaponFactory::ReadTask @0x1000b0c72 from `out_portA/0x10009f5e0.c` (case per task type). Data
evidence: `tools/data_keys.py <folder> KEY...`. "Equal" = the sim produces the same game state for every value the
6.24 data holds. Read = the key is required (`JSON_PropertyReader::Read`), IfExists = optional (the ctor value stays).

## The bot towers' task classes

- CMultiFireTask: ctor @0x1004179e0 (InitialOffset +0x1d8 = 0, AngleIncrement +0x1dc = 0, FireCount +0x1e0 = 0,
  ShotDelay +0x1e4 = -1.0, AimAtTarget +0x1e8 = 1, AcquireTarget +0x1e9 = 0, MarkIDForProjectiles +0x1ea = 0, offset
  vectors +0x208 / +0x220 empty, AimOffsetsAtTarget +0x238 = 0, picked set +0x240 empty); ReadTask case 1: AngleIncrement,
  InitialOffset, FireCount Read, the rest IfExists. Every MultiFire in the 6.24 data (38 files) sets the three Read keys,
  so the sim defaults (FireCount 1) are never used; ShotDelay -1 and the sim's 0 both mean "no delay" (`delay > 0`).
  Copy ctor @0x100418638 and Clone @0x100417bba (copy, movement cloned; the picked set starts empty),
  GetTargetPointer @0x10041862a (+0x1f8). FindTarget @0x100418342: a CBloonTargetingFilter copied from the weapon's
  filter (weapon +0x1a8: TargetingFilter terms and the 0x40 IsUnderground exclude) plus one term per bloon already in the
  picked set; `GetClosestBloon(task position, Mod.TargetRange(weapon +0x18c))` under it. Sim
  `engine/tasks/core.py _acquire` / `fs_tasks.cpp acquire_target`: rows_in_range (camo, underground) + Close, picked
  ids removed. The only AcquireTarget user is DartlingGun/RocketStormRockets.weapon (no TargetingFilter, no Offsets).
  Equal.
- CChainWeaponTask: ctors @0x1003a0aee / @0x1003a0b96 (NumPersists +0x208, NumJumps +0x20c, CutOffDistance +0x210 = 0;
  +0x228 = 0.5, state +0x22c = 0); ReadTask case 0xC: NumPersists, NumJumps Read int, CutOffDistance Read float with the
  0.625 scale (`data/units.py` TASK_SCALED_KEYS ChainTasks). The four ChainTasks files set all three. Copy ctor
  @0x1003a1a64 (node and line lists, lit vector, sub-task vector copied), Clone @0x1003a19a0 (+0x22c = 0: a new chain
  starts in state 0, sim `ChainState.state = 0`), LitListContains @0x1003a0d7e (bloon id +0x1d8 in the lit vector +0x238:
  sim `bid in st.lit`), Terminate @0x1003a18e6 (+0xf0 = 1: `st.alive = False`). Equal.
- CApplyStatusEffectTask: ctor @0x10039594e (forwards to @0x1003957c4), copy ctor @0x100397412 (field copy, filter
  vectors copied), Clone @0x100396d52. FireAt @0x100395984: time +0x1e8 `<= 0` -> Duration +0x1f8; ApplyOnSpawn
  (+0x2a8) subscribes to CBloonSpawnedEvent; TargetAll (+0x2a9): GetBloonsInRange(point, Mod.TargetRange(weapon
  +0x18c)) under the task filter +0x260, else Apply(bloon); neither ApplyForDuration (+0x2aa) nor ApplyOnSpawn ->
  Terminate. Process @0x100395958: `time <= 0` -> Terminate, else `time -= dt`. HandleEvent(CBloonSpawnedEvent)
  @0x100396bac: filter, then a sent bloon needs +0x299 (ApplyToPlayerSent), a natural one +0x298 (ApplyToNatural).
  TimeRemaining @0x100396b94: sets the time only with +0x1fc. Sim `engine/tasks/powers_tower.py` fire_status_effect /
  live kind / `_on_spawn`, `special.py` TimeRemaining note, `fs_powers.cpp` TT_PW_STATUS. Equal.
- CTimerFireTask: ctor @0x1004976d4 (TimeDelay +0x1f0 = 1.0, InitialTime +0x1f4 = 0, target +0x200, NumLoops +0x21c =
  0, loop count +0x220 = 0, Loops +0x218 = 0) and @0x1004977c0; ReadTask case 7: TimeDelay Read; InitialTime IfExists,
  absent -> = TimeDelay; Loops, NumLoops IfExists (present -> the count +0x220 = NumLoops); SpriteList /
  CompoundSprite visual. Copy ctor @0x1004977ca / @0x10049798c (TimeDelay and the countdown +0x1f4 copied, the
  direction and target zeroed, sprite rebuilt), Clone @0x100497e0c (Loops, NumLoops and the count = NumLoops),
  FireAt @0x100497a58 (SetXY, direction +0x1f8, then Process with dt 0), GetTargetPointer @0x100497e6a (+0x200). Sim
  `engine/tasks/core.py timer_fire` / `_timerfire_step`, `fs_tasks.cpp timerfire_step`: remaining = InitialTime or
  TimeDelay, Process(0) at FireAt, loops = NumLoops when Loops. Equal.
- CCollectableTask: ctors @0x1003b5906 / @0x1003b5c56 (forwarders), @0x1003b5c60 (copy with a compound sprite) and
  @0x1003b5e0e / @0x1003b5f90 (copy): every crypt field, Bank, LimitHealth, AutoCollect, the uncollected byte +0x274,
  GivesCashWhenExpired, BonusMultiplierForManualCollection, ClickOnly copied, LoopAnimation +0x27c = 0; Clone
  @0x1003b6116 (+0x275, +0x278, +0x27c from the source, movement cloned). ReadTask case 0xD: MoneyRange,
  MoneyRangeIncreasePerRound, LivesRange, MoneyMultiplier, LivesMultiplier, Duration, CollectionRadius, Bank,
  LimitHealth, AutoCollect, ClickOnly, GivesCashWhenExpired, BonusMultiplierForManualCollection, LoopAnimation, all
  IfExists. GetLives @0x1003b69ba: `f32(f32((float)lives * LivesMultiplier) * rules +0xcc)` (sim
  `collectables.collected_lives`, `fs_collectables.cpp` CGiveLivesEvent). Equal.
  CheckForCollection @0x1003b68a6 (touch within CollectionRadius and +0x274 -> Collect): no caller (`xrefs` empty, not a
  vtable entry of CCollectableTask, Process @0x1003b67f8 calls only Collect): not reachable.
- CCollectCollectableTask: Clone @0x1003b7846 (field copy, movement cloned), Terminate @0x1003b7f6a (+0xf0 = 1, target
  +0x1d8 = 0). Sim `collectables.HoverCollectState` / `process_hover_collect`. Equal.
- CRandomFireTask: ctor @0x10041be56 (Range +0x1f4 = 10.0, MinimumRange +0x1f8 = 0, wait range +0x1fc / +0x200 = 0,
  +0x210 = 1), Clone @0x10041c608 (fields +0x1d8..+0x224 copied), GetTargetPointer @0x10041c69a (+0x1d8). ReadTask
  case 6: Range Read with the 0.625 scale (TASK_SCALED_KEYS RandomFire). Equal.
- CIncomeChangeTask: ctor @0x10062defa / @0x10062dfcc (MoneyRange (0, 0), MoneyMultiplier 1.0, MoneyPerRound 0, +0x210
  = 0, CopyCap 10000.0), Clone @0x10062e7d2 (copies), CalculateIncomeChange @0x10062e2f6: `x * rules +0xec`
  (BonusIncomeMul; sim `special.income_change`, `powers_economy`). Equal.
- CLaunchAircraftTask: ctor @0x1003e4772 (MaxAircraft +0x224 = -1), Clone @0x1003e48a4 (Aircraft name, flags, path
  ranges copied), GeneratePathNode @0x1003e509e: per Path entry two user-tower MINSTD draws, `u = f32(state) *
  4.6566129e-10`, `x = lerp(x0, x1, u1)`, `y = lerp(y0, y1, u2)`, then `f32(f32(x * (xmax - xmin)) + xmin)` (rect
  +0x68..+0x74 of game +0x1e0); sim `engine/aircraft.launch` (`fs_aircraft.cpp` the Path loop). FireSubTasks
  @0x1003e4fba (ConstructSubTasks, each fired at FireAt's point): no LaunchAircraft in the 6.24 data has sub-tasks
  (SummonPhoenix, MonkeyBuccaneerAircraft, SupplyDrop). Equal.
- CTextEffectTask: not gameplay (text drawing; `COSMETIC_TYPES`): ctors @0x100489336 / @0x100489386 / @0x10048950a,
  Clone @0x1004895f0, Load @0x1004897e6, ParseString @0x100489646, UpdateText @0x100489a24 (string, sprite text),
  FireAt @0x100489774 (SetXY, the movement's OnWeaponFired), Process @0x100489916 (the movement only),
  TimeRemaining @0x1004897bc (the shown number); no sub-tasks, no field another object reads.
