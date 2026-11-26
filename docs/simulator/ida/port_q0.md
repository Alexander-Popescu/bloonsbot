# Port Q0: ledger rows of the classes numbered 0 mod 4

Share: the distinct class names of the ledger rows that were modelled-unverified or not-modelled on 2026-11-26
(free functions by their function name), sorted by byte order, numbered from 0; this pass owns the numbers 0 mod 4.
Decompiles: `tools/ida_run.py --db portQ0 decomp <addr>` (`game_data/ida/out_portQ0/`).

Shares q1..q3 numbered the classes without the free functions and the free-function names separately; under
that numbering share 0 also holds SGameSetup (copy ctor) and ClosestPointOnLine, which no share had taken: both
are done below (section "Rows outside the first list"). MATHS, SGameRulesInfo, SWeaponInfo, SLocation,
PointWithinCircle and force_sell_tower_analytics fall to other shares under that numbering; their rows here agree
with theirs (verified / not-gameplay).

38 classes, 179 rows:

| # | class | rows |
|---:|---|---:|
| 0 | BoundingCircle2D | 1 |
| 4 | CApplyPlayerDamageTask | 5 |
| 8 | CBaseFactory<SGameSetup,SGameSetup> | 3 |
| 12 | CBaseFactory<std::map<string,SUpgradeInfo>,...> | 1 |
| 16 | CBloon | 6 |
| 20 | CBloonSpawnedEventWeaponTask | 7 |
| 24 | CBoostReducerTask | 4 |
| 28 | CCircleMapMaskModifier | 5 |
| 32 | CDamageMultiplierStatusEffect | 8 |
| 36 | CDepthFirstPathFinder | 3 |
| 40 | CEnableWeaponSlotTask | 2 |
| 44 | CFoamStatusEffect | 7 |
| 48 | CGameProfile | 12 |
| 52 | CGameSystemPointers | 5 |
| 56 | CHoldBloonStatusEffect | 6 |
| 60 | CManualWeaponManager | 1 |
| 64 | CModifySpeedStatusEffect | 4 |
| 68 | CObserver<CBloonEscapedEvent> | 2 |
| 72 | CObserver<CBloonSpawnedEvent> | 2 |
| 76 | CObserver<CRoundSetEvent> | 2 |
| 80 | CObserver<CTowerRemovedEvent> | 2 |
| 84 | COverclockTowerTask | 2 |
| 88 | CPatternedPathModifier | 1 |
| 92 | CRedeployTowerTask | 4 |
| 96 | CResetPopCountTask | 3 |
| 100 | CSignalFlareStatusEffect | 7 |
| 104 | CStateObject | 2 |
| 108 | CTargetingFilter | 4 |
| 112 | CTowerManager | 3 |
| 116 | CTrapBloonTask | 2 |
| 120 | CWeaponBurstFireTask | 5 |
| 124 | CWeaponTaskManager | 4 |
| 128 | MATHS | 49 |
| 132 | PointWithinCircle (free) | 1 |
| 136 | SGameRulesInfo | 1 |
| 140 | SWeaponInfo | 1 |
| 144 | WeaponTaskHierarchy::SLocation | 1 |
| 148 | force_sell_tower_analytics (free) | 1 |

## Rows done

### CGameProfile

- Save @0x10024ab2c: builds the profile JSON (Level, Mode, Difficulty, GameType, towers, ...) and writes `Game.save`
  through CJSONWrapper::Write, returns 1; it writes no game state. not-gameplay.
- RemoveMoney @0x10024ea50: `amount <= cash` -> `cash -= amount`, else both cash copies (+0xe0, +0xf0) = 0. Its
  callers are local purchases that check the cash first (port_b.md); `economy.spend` debits when `amount <= cash`.
  equal.
- GetIncomeChangeUseTime @0x10024f1f8: map +0x270 lookup, -9999999.0 when absent. Readers: CIncomeBoostButton::Draw
  and IsReady only (CIncomeBoostScreen::ButtonPressed: RemoveMoney + UpdateIncome on an "Income" button), a screen
  made by GetScreenForParadigm; the arena eco comes from bloon sends (CBloonSpawningScreen). not reachable in arena.
- Battle-card hand: ReplaceHandCard @0x10024f712, ChooseNextCard @0x10024f48c, GetHandCardLockedTimeRemaining
  @0x10024f3da, FillCardHand @0x10024f676, LockHandCard @0x10024f6e2, CanUnlockHandCard @0x10024f468, ShuffleDeck
  @0x10024f54a, IsHandCardLocked @0x10024f44e, UnlockHandCard @0x10024f84e. The deck (+0x280 SBattleCardInfo
  vector) is filled by CGameScreen::ResetGame @0x1004c8ea2 only when rules byte +0x388 is set, then
  DrawHandFromDeck; ReplaceHandCard's callers are BattleCardPlacementScreen TrashCard / SelectNextCard.
  `tools/data_keys.py GameModeDefinitions UseCards`: True only in Modes/CardBattle.mode (Default false). not
  reachable in arena.

### CGameSystemPointers, CManualWeaponManager

- UpdatePointers @0x1000c3e68 (back pointers of the managers), Nullify @0x1000c45b4 (zeroes the table), UnloadGame
  @0x1000c467c (managers' vfunc +0x20, CRoundManager / CPathManager / CManualWeaponManager Clear, CleanTargets at
  game end), Load @0x1000c4706 (CBloonManager::Load), ctor @0x1000c3faa (stores the pointers);
  CManualWeaponManager::Clear @0x100357e0e (empties the weapon map). Wiring and teardown, no game rule; the sim builds
  one state per game. equal.

### CBloon

- SetToBeDeleted @0x10010cac6: bytes +0x2fc, +0x2fe = 1, unlinks the three list nodes +0x1a8 / +0x1b8 / +0x1c8; only
  caller CBloonManager::DeleteBloon (verified, `status.on_delete` and the row removal). equal.
- GetType @0x100172980 (SBloonInfo+0x30), IsStatusEffectPresent @0x100172ade (exact key in the status map; callers
  CBloonManager::Add and GetBloonsBetweenDistancesSecondsAgo, both verified). equal.
- CBloon @0x1001725f4: thunk to the ctor. MarkStatusEffectsForRemoval @0x100172c44: no caller (xrefs empty).
- CalculatePopReward @0x10017348e (asm): float +0x310 = Mod.CashPerPop((float)(u32)+0x30c) (CModifierStack slot
  +0x80); caller CApplyDamageTask::FireAt. `tools/data_keys.py . CashPerPop`: only UpgradeDefinitions/
  MonkeyVillage.upgrades `[1.0, 0]` (x1), so +0x310 = +0x30c for every 6.24 value. equal.

### CApplyPlayerDamageTask (data type PlayerDamage)

- ctor @0x1006975fe / @0x100697682: Amount +0x1d8 = 0, MinHealth +0x1e8 = 0 (`special.player_damage` defaults 0 / 0).
  Clone @0x10069768c copies both. ConstructTaskAtIndex @0x100697716 builds sub-task i through ConstructSubTasks with
  an enabled-subtask filter term (1, `1 << i`, include) from CreateSubtaskFilterFromIndex @0x1006978b4; the sim runs
  `task.children[idx]`. equal.

### CBaseFactory<SGameSetup,SGameSetup>, CBaseFactory<map<string,SUpgradeInfo>>

- ctors @0x10008c4b6 / @0x10003b394 (empty name cache), GetInfo @0x10008cae8 / @0x10008ca30 (name lookup in the
  cache, create through vfunc +0x28 on a miss, error log on NULL): data loading, no game rule. equal.

### CBloonSpawnedEventWeaponTask (Sabotage Supply Lines, Purge)

- ctor @0x10039fd8e / @0x10039fe4e: active +0x1e8 = 0, remaining +0x1ec = 0, count +0x1f0 = -1, filter empty. Clone
  @0x10039ffde copies Duration +0x1ec, the filter terms and the weapon; active / count stay the ctor's. FireAt
  @0x1003a00f4: once, active, subscribe, ConstructSubTasks into +0x238. Process @0x1003a0286: active ->
  `remaining -= dt`, `<= 0` -> Terminate. HandleEvent @0x1003a0154: skipped when terminated (+0xf0); active ->
  count -= 1, a bloon without +0x2fc that passes the filter gets each sub-task (Clone, vfunc +0x1d0, added to the task
  manager, TimeRemaining(+0x1ec), FireAt(bloon, bloon position, 0)); count 0 -> Terminate. GetTargetPointer
  @0x1003a02bc: +0x1f8. `special.bloon_spawned_event` / `live_spawn_event` / `on_bloon_spawned` and fs_tasks.cpp
  `do_spawn_event` / `live_spawn_event` / `on_bloon_spawned` do the same. equal.

### CBoostReducerTask

- ctor @0x100348110: +0x1e0 = 0, Boost +0x1e8 = 1 (Tower), Amount +0x1ec = 0 (sim defaults "Tower", 0.0). Clone
  @0x100348162 copies them. Process @0x100348296: empty. HandleEvent(CTowerRemovedEvent) @0x100348330: the user tower
  (+0xe8) -> Terminate (verified, `towers.remove_tower`). equal.

### CRedeployTowerTask, CCircleMapMaskModifier (Heli Pilot Redeploy)

- CRedeployTowerTask ctor @0x1004445c8, Clone @0x10044472e (no own fields), Process @0x1004446fa (Terminate),
  FireAt @0x1004445f6: loads the manual target screen with the user tower (UI only; no game state). The sim's
  `special.binary_only` reports RedeployTower unimplemented; the redeploy itself is CAircraft::UpdateMotion flight
  mode 0x10 (0x10029e8f9..0x10029eb3c: within 20 of the tower, CanPlaceTower at the drop point, then a
  CCircleMapMaskModifier (tower +0x217 set: radius +0x218) or a CAreaMapMaskModifier (PlacementWidth / Height)
  reserving the drop, AddMaskModifier; within 20 of the drop: RemoveMaskModifier, move the tower, CTowerMovedEvent)
  started by message 29. Not modelled in either engine (`aircraft.py` REDEPLOY reports `aircraft:RedeployTower`). open:
  CAircraft is another share's class, and message 29's payload is not traced.
- CCircleMapMaskModifier: ctor @0x10022b23a (pos +0x8, flags +0x10, radius +0x30), ContainTest(circle)
  @0x10022b2e2 (`a <= r` and `(r - a)^2 >= d^2`), HitTest(circle) @0x10022b4a4 (`(a + r)^2 >= d^2`),
  ContainTest(rect) @0x10022b268 (all four corners within r^2), HitTest(rect) @0x10022b324 (centre in the rect, else
  any edge meets the circle: LineCircleIntersection x4). Constructed only by the Redeploy drop above and by
  CChangeTerrainTask::ApplyModifier (`Type=ChangeTerrain`: no file). not-modelled, open with the Redeploy.

### Status effects: DamageMultiplier, Foam, SignalFlare, HoldBloon, ModifySpeed (re-read; port_b.md had them)

- CDamageMultiplierStatusEffect: ctor @0x100496c9e / @0x100496d92 (type +0x78, duration +0x14 = remaining +0x18,
  layers, mult +0x80, add +0x84, empty filter), GetCopy @0x100496dce (new(type, remaining, layers, mult, add), then
  layers +0x68/+0x6c, remaining and mult copied: the child's duration is the parent's remaining), CopyTo @0x100496e4c
  (layers, layers left, remaining, mult; no direct caller), Process @0x100496e80 (`remaining -= dt`, `<= 0` expired),
  GetType @0x100496ea6 (+0x78), Apply @0x100496dc2 / Remove @0x100496ea0 (empty). equal
  (`powers_tower._apply_damage_multiplier`, the generic copy and Process).
- CFoamStatusEffect: ctor @0x1001bd1c4 / @0x1001bd26c (layers -1, empty filter, remaining the CStatusEffect 2.0),
  Apply @0x1001bd29c (RemoveStatusEffect Camo 0x800, then Regen 0x400), GetCopy @0x1001bd2da (layers only), GetType
  @0x1001bd31c (0x10000), Process @0x1001bd328 / Remove @0x1001bd32e (empty). CSignalFlareStatusEffect: ctor
  @0x1001f2584 / @0x1001f262c, Apply @0x1001f265c (RemoveStatusEffect Camo), GetCopy @0x1001f2676, GetType @0x1001f26b8
  (0x10000), Process @0x1001f26c4 / Remove @0x1001f26ca (empty). equal (`status.STATUS_TYPE_BITS` Foam -> SignalFlare,
  the Foam / flare branches of `status.py`, `fs_status.cpp is_foam`).
- CHoldBloonStatusEffect: ctor @0x1001248b0 / @0x10012497c (type +0x78, duration +0x14, layers, empty filter),
  GetCopy @0x1001249d0, CopyTo @0x100124a20 (layers, layers left), GetType @0x100124a54, Process @0x100124a3a (empty:
  never expires). equal (Hold permanent).
- CModifySpeedStatusEffect: ctor @0x1001e1bea (type +0x78, scale +0x80, keep flag +0x84, duration = remaining,
  layers, the task's filter), GetType @0x1001848e8, Apply @0x1001e1c76 / Remove @0x1001e1d7e (empty). equal
  (`status.scale_speed`, the GetCopy reset of `_copy_for_child`).

### Small tasks

- CEnableWeaponSlotTask ctor @0x1003c70da (Enable +0x1d8 = true, SlotIndex +0x1dc = 0), Clone @0x1003c7176 (copies
  both): `special.enable_weapon_slot` defaults True / 0. equal.
- COverclockTowerTask ctor @0x10038cab4 (+0x1d8 = 0, picked point +0x1dc = 0; no data keys), Clone @0x10038cdf2.
  equal.
- CTrapBloonTask ctor @0x10037e70e (RemovesBloon +0x1d8 = false), Clone @0x10037e7f8: `special.trap_bloon` default
  False. equal.
- CResetPopCountTask ctor @0x1004768e0, Clone @0x10047696c, FireAt @0x1004769c2 (user tower +0x140 = 0, Terminate):
  `tools/data_keys.py . Type=ResetPopCount`: no file. not reachable.

### Paths: CDepthFirstPathFinder, CPatternedPathModifier::GetIncludedNodes

- FindPath @0x10024491c: start in range, end in [-1, nodes); DFS @0x100244b6e marks the node; reached the end -> true;
  end -1: a node without links (or whose first link points to itself) -> true; else each link with flag bit 0 to an
  unvisited node, recursively, recording the parent; the node chain from the start goes to CPath::Setup. ctor
  @0x1002448f8 stores the graph. `maps.build_route` follows the first outgoing link until a node without one; 6.24
  links have flags 1 or 3 (bit 0 set) and no node has two outgoing links (`maps.py`), so both build the same node
  chain. equal for 6.24 data.
- GetIncludedNodes @0x100244078: the pattern rows flattened into one list (`MapSideDef.spawn_pattern` holds the
  rows). equal.

### CWeaponBurstFireTask (Genetically Enhanced Crops)

- ctor @0x1003b1c50 / @0x1003b1cd4 (MaxShotsMult +0x1d8 = 1.0, an empty tower filter +0x1e8), Clone @0x1003b22bc,
  Process @0x1003b21ca (Terminate), FireAt @0x1003b1f8a (with a weapon: the tower manager's filter takes the task's
  terms, GetTowersInRange(.., 10000), filter Reset; per tower, per slot with a weapon: saved = +0x140, n =
  `(int)(MSM * (float)MaxShots)`, n times `+0x140 = 0; Fire()`, then +0x140 = saved). equal
  (`powers_economy.weapon_burst_fire`, fs_powers.cpp `burst_fire`).

### CWeaponTaskManager pending collectables (changed)

- CNetworkGameController::HandleEvent<31> @0x10021dad2: per uid of the message, the mirror's collectable task with
  that uid (+0x280) is collected when still uncollected (+0x274); a uid not found goes to AddPendingCollectable
  @0x100171984. CCollectableTask::FireAt (ES §6) collects a new pickup whose uid RemovePendingCollectable
  @0x100171a72 finds. PrunePendingCollectables @0x10017126e, called by every CWeaponTaskManager::Process, drops the
  uids whose round (u16 at bits 16..31: `tower << 32 | round << 16 | index`, `replay.record.collect_events`) is below
  profile round (+0x148) - 2. The sim keeps this list in `players.pro` (n) (`_replay_collects`: a listed pickup not
  dropped yet is collected in the tick it appears); it gave up at `round > r + 1`, one round before the game.
  changed: `bloonsim/players/pro.py` `_replay_collects` gives up at `round > r + 2` (both the tower and the orphan
  case).
- ForceCleanTargets @0x100171620: only caller CSandboxHud::ClearBloons. not reachable in arena.

### CTargetingFilter, CTowerManager

- CTargetingFilter ctor @0x100160882 (two empty term lists, reserve 5), Reset @0x100160a50 (both lists emptied),
  AddFilterTerm @0x100160b24 (append to list 0 or 1), RemoveFilterTerm @0x100160a66 (erase the first equal term
  {type, flags, mode}): container operations; the sim's filters are the parsed dicts. equal.
- CTowerManager ctor @0x10016c5a0 / @0x10016c90c: empty tower lists, a tower filter, +0xb8 = -1, the SKU setting
  `settings.network.manual_targeting_sync_interval` (default 0.2) at +0xcc (network). No game rule. equal.
  _HitTestTower @0x10016cce2: a point on a tower (circle footprint radius `a * r + b`, or the placement rect and
  four LineCircleIntersection); callers HitTestTouch, Input, SetManualTargetPositions (HitTestTower has no caller).
  Input selection: not-gameplay.

### Copies and small helpers

- SGameRulesInfo copy ctor @0x10008a6bc: member-wise (bytes +0x0..+0x10, +0x10, the string +0x18, memcpy
  +0x30..+0x104, three string vectors, a byte vector, two maps, +0x198..+0x1fb, the string +0x200, +0x218); the gaps
  are padding. No field dropped. equal.
- SWeaponInfo::Clone @0x1000bc6de: weapon (vfunc +0x30), task hierarchy SNode::Clone, filter terms, the 5x5 upgrade
  node table, both JSON vectors. No field dropped. equal.
- WeaponTaskHierarchy::SLocation ctor @0x1000bcda6, BoundingCircle2D ctor @0x1008c7a52 (x, y, r): equal.
- PointWithinCircle @0x100852f97 (`r^2 > d^2`): callers CardHandHolder, BattleCardPlacementScreen,
  CTowerManager::_HitTestTower, CTowerPlacementScreen::Input. not-gameplay. force_sell_tower_analytics @0x100157c4d:
  DGAnalytics event. not-gameplay. CStateObject AddStateAfter @0x1008003b4 / AddStateBefore @0x1007ffff8: sprite
  state lists (card screens, CEffectTask::FireAt's effect sprite). not-gameplay.
- CObserver<T> Subscribe / Unsubscribe for CBloonEscapedEvent @0x100213cec / @0x100219e14, CBloonSpawnedEvent
  @0x100395ad8 / @0x100397630, CRoundSetEvent @0x1002425ec / @0x100242cb0, CTowerRemovedEvent @0x10035a104 /
  @0x100220158: one template (unsubscribe a previous manager, CEventManager::Subscribe by typeinfo, store the
  manager; Unsubscribe asserts the same manager and clears it). equal (the sim's event dispatch).

### MATHS (49 rows)

- lerp @0x1007db145: `f32(f32(b - a) * t) + a`; the CVec2 / CVec3 / CVec4 forms @0x1008d678c / @0x1008d67a7 /
  @0x1008d67d8 per lane; the (CVec2, CVec2, float) form @0x1001286bb per member; bezier @0x100566105 =
  `lerp(lerp(a, b, t), lerp(b, c, t), t)`. The sim's `status._lerp`, `tasks.core._lerp`, `aircraft._lerp`,
  `collectables.lerp_range` compute the same f32 steps. equal.
- RadToDeg @0x1007db119 (`f32(r * 180) / pi`, `aircraft._rad_to_deg`), clampf @0x1007daf28 (`fminf(fmaxf(x, lo),
  hi)`), clamp @0x1007db0b2 (double), clampi @0x1007db196, sign @0x1007db07b / signf @0x1007daef3 (`x < 0 ? -1 : 1`),
  abs @0x1007daf74 / fabs @0x1007dae48 (sign mask), fmax @0x1007daf66, fmod @0x1007db133, pow @0x1007daf85, powf
  @0x1007dae59, atan2 @0x1007db069, log2 @0x1007daff0 (asm: `log(x) / const`), FindNearestPowerOf2 @0x1007db15f,
  log2i @0x1007db1c3, and the libm wrappers acos @0x1007db04d, acosf @0x1007daed7, asin @0x1007db03f, asinf
  @0x1007daec9, atan @0x1007db05b, atanf @0x1007daee5, cos @0x1007db023, cosf @0x1007daead, exp @0x1007db007, expf
  @0x1007dae91, log @0x1007dafd4, log10 @0x1007dafe2, log10f @0x1007dae83, logf @0x1007dae75, sin @0x1007db015, sinf
  @0x1007dae9f, tan @0x1007db031, tanf @0x1007daebb, ceil @0x1007db09a / ceilf @0x1007daf10 (round mode 10), floor
  @0x1007db0a6 / floorf @0x1007daf1c (mode 9), sqrt @0x1007daf97, sqrtf @0x1007dae6b (sqrtss). equal.
- round @0x1007db0c4: `frac > 0.5 ? ceil : floor` with `frac = x - (int)x`; callers CConfirmationScreen::Init and
  CNotificationManager. not-gameplay. frand @0x1007db1ac (`rand() * 2^-31`): only caller
  CBattleCardAnimator::ApplyDrift. not-gameplay. invsqrt @0x1007dafa1 (0x5f3759df, one Newton step): only caller
  BoundingCircle2D::IntersectWithRay, a vtable entry; CTowerManager::DoesTowerOverlap uses Collide and
  CircleToCircleHitTest. not-gameplay.

### Rows outside the first list (changed)

- ClosestPointOnLine @0x10085346c (clamp true from CPath::GetNearestPointOnPath @0x10023fd7c; other callers
  CGraphEditor): `u = (b - a) / sqrtf(|b - a|^2)` ((1, 1) for a zero length), `proj = (p - a).u`; `proj < 0` -> a,
  `proj <= |b - a|` -> `a + u * proj`, else b, all float32. The sim projected with `t = (p - a).(b - a) / |b - a|^2`
  clamped to [0, 1] and `a + (b - a) * t`: other float32 roundings, and `a + (b - a)` instead of b at the far end.
  GetNearestPointOnPath then takes `|c - a|` from products (mulss); `core._find_nearest_path` / fs_tasks.cpp used
  the numpy float32 power (powf, one ulp off for some inputs). changed: `bloonsim/engine/paths.py
  closest_point_on_line`, `bloonsim/cpp/full/fs.h closest_point_on_line`, used by `aircraft.FlightPath.
  nearest_distance`, `engine/tasks/core.py _find_nearest_path` (and `qx * qx`), `fs_aircraft.cpp
  path_nearest_distance`, `fs_tasks.cpp find_nearest_path` (`qx * qx`; `np_square_pow` deleted).
- SGameSetup copy ctor @0x10008dfce: +0x0..+0x10 and the seven vectors (strings, (u64, u64) pairs x2, (u64, u32)
  pairs, strings x2, STowerSetup). No field dropped. equal.

## Open

- Heli Pilot Redeploy (CAircraft::UpdateMotion mode 0x10, message 29, the drop reservation by
  CCircleMapMaskModifier / CAreaMapMaskModifier, CMap mask modifiers): not modelled in either engine; the five
  CCircleMapMaskModifier rows stay not-modelled. Needs a decision on the message 29 action (payload not traced) and
  touches CAircraft / CMap / CMapMask rows of other shares.
- `tests/conformance/test_registries.py::test_no_nondeterministic_imports` fails on main's
  `decision_core/net_player.py` (`import random`, `import time`); not touched here.
