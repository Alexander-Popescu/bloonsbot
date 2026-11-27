# Port Q3: share 3 of the open ledger rows against the decompile

Share: the distinct class names of the `modelled-unverified` / `not-modelled` rows of `ledger.tsv` at main 61284801
(a `(free functions)` row by its function name), sorted, numbered from 0; this share is every number with n mod 4 = 3:
37 names, 146 rows, 28916 bytes.

CApplyBloonSpawnModifierTask, CBaseFactory<SGameRulesInfo,CGameRules>, CBaseFactory<SWeaponInfo,CWeapon>, CBaseTower,
CBloonManager, CBloonWaveTargetingFilter, CChangeTerrainTask, CCrippleMOABEffect, CDazeStatusEffect,
CEnableNextWeaponSlotTask, CFlagStringConvertor, CGame, CGameSetupFactory, CGrantCashPerPopTask, CInput,
CMapMaskHelper, CNapalmStatusEffect, CObserver<CBloonPoppedEvent>, CObserver<CRoundEndedEvent>,
CObserver<CTowerMovedEvent>, CObserver<CWeaponTasksTerminatedEvent>, CPathModifierFactory, CPropManager,
CResetCooldownWeaponTask, CShredBloon, CSpatialHashing, CTargetAllBloonsInRangeTask, CTowerFactory, CTransferGameTask,
CViralFrostStatusEffect, CWeaponTask, GetAngleFromVector2, ObjectManager<CWeaponTask *>, SBloonSpawnModifier, STrack,
UploadCallback, apply_rank_increase_to_bloon.

Decompiles: `tools/ida_run.py --db portQ3 decomp <addr>...` (`game_data/ida/out_portQ3/`, a batch file is named after
its first address). Data evidence: `tools/data_keys.py <folder> KEY...`. "Equal" = the sim produces the same game state
for every value the 6.24 data holds.

## Game setup (CGameSetupFactory, CGame)

- CGameSetupFactory::Create @0x10008cc18: starts from a copy of the previous file's setup (+0x80, copied when +0x88 is
  set) or the defaults Health 150, Money 650.0, MoneyModifier 1.0, StartRound 10; reads `Setup` {Health (+0x0),
  Money (+0x4), MoneyModifier (+0x8), StartRound (+0xc), Inventory [{Type, Amount}] -> (tower flag, max(Amount, 0))
  at +0x28, Towers [{Type, Position, Upgrades}] at +0xa0, RoundFiles inserted at the front of +0x10}. Default.mode
  sets Health 150, Money 650, MoneyModifier 1, StartRound 0 and `Inventory []`; no file sets Towers, Amount, Position
  or Upgrades; only Default.rounds defines `Rounds`, so the front insert of RoundFiles picks the same rounds file as
  the sim's append (`data/rules.py compose_rules`, `data/rounds.load_rounds`). Equal.
- CGameSetupFactory::GetInfo @0x10008c616: the name after the last `/` without `.mode`, looked up in the preloaded
  mode map (CGameSystemPointers +0x168 +0xa0), else read from the file; ctor @0x10008c3e4 / @0x10008c60a (base 0,
  copy flag 1, `Assets/JSON/GameModeDefinitions/`); Instantiate @0x10008df00 (copy of the info). File lookup: equal
  (the sim reads the same files in the same order, `data/rules.mode_file_stack`).
- CGameSetupFactory::GetAgentXP @0x10008deee (0 / 1): agent XP, not gameplay (profile). UploadCallback ctor
  @0x100097666: not gameplay (network).
- CGame::LoadSetup @0x100215094 (re-read after `port_p6.md`): the packet's mode files through GetInfo, each the base
  of the next; Health = packet +0x11c in a tournament, else 1 when CGameRules +0x3b4 (UseSingleLife) is set. Ported:
  `data/rules.compose_rules` sets `start_lives = 1` when UseSingleLife (Modes/SuddenDeath.mode, in 23 rulesets;
  `match.new_state` gives every player `start_lives`; the C++ engine takes the lives from that state). Before, the
  sim started SuddenDeath matches with 150 lives. Money (+0x4) = packet +0x3a8 and StartRound (+0xc) = packet +0x398
  (`port_p6.md`; the lobby's values, not traced further); the limited-tower list +0x40, the list +0x58 (packet +0x390
  tower -> 4, others -> CGameRules +0x300 when non-zero), AddRoundHierarchy per RoundFiles entry, the setup Towers
  (none in 6.24 data) placed and upgraded.
- CGame::LoadMap @0x100215a92: CMap::Load, then per path 64 cumulative region ends (`k^2/100 + 44.8`, k 63..0,
  scaled to the path length) at CGame +0xe90 for the empty-region network sync (`engine_semantics.md` § sync: a
  receiver removes the mirror bloons of a segment declared empty). Both sim fields are computed in full; a replay
  removes recorded vanishings through RemoveBloon inputs. Equal for the fields the sim computes.
- CGame::GetMapArea @0x100218cae: CMap +0x68 (double rect). Equal (`engine/tasks/powers_track.py` map rect).

## CBloonManager (re-read after `port_b.md`)

- ctor @0x10010714c / @0x10010745c, Clear @0x10010accc, ForceNullifyTarget @0x10010cba0, Add(CBloon*) @0x100109604,
  GetBloonSpawnModifiers @0x1001095fa: as `port_b.md`. Equal.
- IncreaseSpawnCounter @0x10010d488 (+0x3148 += 1): `engine/spawning.py` natural-spawn counter (CBloonWave::SpawnBloon
  is its caller). IncreaseBloonAdjustmentCounter @0x10010d494 / DecreaseBloonAdjustmentCounter @0x10010d4a0 (+0x314c):
  `spawning.adjustment_count`, the live Cobra BloonAdjustment tasks (FireAt +1, Terminate on tower removal -1). Equal.

## Path modifiers (CPathModifierFactory)

- ctor @0x100243848 / @0x100243e08: registers `pattern` -> CreatePatternedPathModifier. Create @0x100243e22: the
  `type` string's creator, else null. CreatePatternedPathModifier @0x1002438e2: `pattern` must be an array; each
  element an int array -> that row, a bare int -> a one-entry row, other types -> an error and an empty row;
  CPatternedPathModifier (+0x8 rows, +0x20 index 0). 6.24 data: `pattern` in 8 files, every row an int array
  ([[0, 1]], [[1, 0]], [[1, 2]]); `data/maps.py` reads `type == "pattern"` rows the same. Equal.

## SBloonSpawnModifier, CApplyBloonSpawnModifierTask

- SBloonSpawnModifier copy ctor @0x10010dba4: every field copied (the disassembly shows the int CCryptVar copy ctor
  `C2ERKS2_` with rsi = the source at +0x0 Persists and +0x128 UpgradeBloon; the decompile drops that argument);
  move assign @0x10010e534 the same; ctor thunk @0x100107142. CApplyBloonSpawnModifierTask copy ctor @0x10018f144:
  copies +0x1d8..+0x1e4, both filters, +0x258..+0x27f and the three effect strings. The sim's modifier and task are
  copied whole (`engine/spawning.WaveModifier`, `engine/tasks/powers.apply_bloon_spawn_modifier`). Equal.

## CTowerFactory

- GetTowerInfo @0x100029db0 (FlagToString(type) + `.tower` -> GetInfo), GetInfo @0x10009a964 (CBaseFactory
  GetInfo), ApplyTowerUpgrades @0x1000a55c0 / ApplyWeaponUpgrades @0x1000a542a (ApplyTowerUpgrade /
  ApplyWeaponUpgrade for each entry of the upgrade's +0x30 / +0x48 list in order; callers CTowerFactory::ApplyUpgrade
  @0x1000a270a): equal (`data/upgrades.py` apply_upgrade: TowerUpgrade / WeaponUpgrade entries in file order).
- No code reference (xrefs empty, not in the CTowerFactory vtable): CheckUpgradeIsValid @0x1000a2ad8, RemoveWeaponFromSlot
  @0x1000a5018, GetAllTowers @0x1000a5d0a. Not reachable.
- Not gameplay: BeginASyncCacheBuild @0x1000a21cc, BuildCacheThreaded @0x1000a225a, StopCacheThread @0x10009a8c4,
  BeginThread @0x1000a26ee, EndThread @0x1000a26fc, ValidateState @0x1000a6668, Clone @0x1000a652c (the prebuilt tower
  cache and its thread; the factory copy for another CGameSystemPointers); ApplySkin @0x1000a5e76, ClearSkins
  @0x1000a6404 (sprites); GetUpgradeDescription @0x1000a2b28, GetShortUpgradeDescription @0x1000a2bc0,
  GetUpgradeName @0x1000a2cb4 / @0x1000a2d70, GetUpgradeAvatar @0x1000a2e72 (UI text and icons); GetNewTowers
  @0x1000a5b86, ContainsNewTower @0x1000a5b04 (profile lock badges); GetUpgradeProgress @0x1000a2efe (returns 0.0).

## Statuses (CDazeStatusEffect, CCrippleMOABEffect, CViralFrostStatusEffect, CNapalmStatusEffect, CShredBloon)

The `portQ3` database copy showed shifted constants (Daze speed 17.5) and then "Database is empty"; everything from
here on is from `portQ3b`, and the batch-A gameplay addresses (0x10008cc18, 0x100215094, 0x100215a92, 0x1002438e2,
0x10010dba4, 0x10010d488..0x10010d4a0) were re-read there with the same constants (150, 650.0, 1.0, 10, 44.8).

- CDazeStatusEffect (DazeEffect 0x2000000; Bloonchipper.weapon, BloonchipperLead / Moab / Zomg.weapon, the bot's
  tower): ctor @0x1001844b4 / @0x100184546 = CModifySpeedStatusEffect(0x2000000, speed 0.5 (asm: the constant at
  0x100b0daa8), duration, layers, filter), +0x14 = +0x18 = duration; GetCopy @0x100184802 (layers copied, remaining =
  duration); Process @0x100184868 (remaining -= dt, expired at <= 0); Apply @0x10018460c / Remove @0x1001848d4: the
  `confused_status.json` sprite. As `port_b.md` ported: `engine/status.py` `_DAZE_SPEED`, `_MODIFY_SPEED_COPY_RESET`;
  `fs_status.cpp` (speed 0.5, copy reset ST_DAZE). Equal.
- CCrippleMOABEffect ctor @0x1001d693e / @0x1001d69fa: CStatusEffect(layers -1, empty filter), duration = remaining.
  The sim has it (`status.py` CrippleMOAB caps, `fs_status.cpp`); no 6.24 weapon applies `Status` CrippleMOAB
  (`data_keys.py WeaponDefinitions --values Status`): not reachable.
- CViralFrostStatusEffect ctor @0x1001f8206 / @0x1001f8316 (CWeaponStatusEffect(0x100, FireMode 8, delay -1 ->
  ApplyDelay 0, MaxReapplies -1), depth +0x98, duration = remaining; the global filter: exclude ViralFrost immunity);
  Apply @0x1001f8350 (WSE Apply, RemoveStatusEffect(Camo 0x800)); GetCopy @0x1001f8372 (weapon clone, duration,
  depth, layers +0x68); Process @0x1001f83e2 (remaining -= dt; depth 0 -> expired, else unless expired the WSE
  Process); FireWeapon @0x1001f8410 (depth != 0: GetLastBloon(pos, 8) under the filter; strictly behind (+0x340);
  target without ViralFrost (+0x291 bit 0) -> fire, its Ice remaining = this remaining, its ViralFrost depth - 1 and
  this remaining; depth = 0 whenever the target was behind). Equal to `status._viral_fire` / `_wse_*` and
  `fs_status.cpp viral_fire` (the sim also clears its own Ice `permanent` marker).
- CNapalmStatusEffect ctor @0x1001e9bae / @0x1001e9cca (layers -1, empty filter, rate +0x228, timer +0x22c = 0,
  duration = remaining, +0x70 = 1), GetType @0x1001ea002 (8), Apply @0x1001e9d80 / Remove @0x1001ea0c4 (the
  `napalm_status.json` sprite, scaled on MOAB-class). Equal (`status.py` Napalm: 1 damage per rate, timer 0).
- CShredBloon GetType @0x1001be27e (0x800000), ctor thunk @0x1001bdc94. Equal (`STATUS_FLAGS`).

## Economy and bloon tasks

- CGrantCashPerPopTask (Rubber to Gold, Bounty.weapon): ctor @0x10034722a / @0x100347314 (Amount `WT_GCPP_CR` 0,
  given `WT_GCPP_TE` 0, cap `WT_GCPP_MR` 50000.0f, Duration / elapsed 0, capped 0); FireAt @0x10034731e (given = 0,
  capped = 0, CBloonPoppedEvent observer, pop-text bounty, CHighlightCashGain(true)); Process @0x1003473f2 (elapsed >=
  Duration or given >= cap -> unsubscribe and Terminate, tested before elapsed += dt); Terminate @0x100347480 (pop text,
  CHighlightCashGain(false)); FireSubTasks @0x1003474f2 (each sub-task at the stored target and position); Clone
  @0x100347744 (every field). Equal to `engine/tasks/powers_economy.py` CashPerPopState / grant_cash_per_pop /
  live_cash_per_pop and `fs_powers.cpp` TT_PW_CPP / TK_PW_CPP (sub-tasks only in Python, `fast/static.py` refuses them
  natively).
- apply_rank_increase_to_bloon @0x100106da3: cur = max(+0x288, type); below the max: n steps through the 13 (from, to)
  pairs (2-4, 4-8, 8-16, 16-32, 32-64, 64-512, 128-512, 256-1024, 512-1024, 1024-2048, 2048-4096, 4096-8192,
  8192-16384), then min(result, max); a changed type is stored at +0x288 and a Regen status loses its type history.
  Equal (`powers_bloon.rank_increase`, `RANK_INCREASES`; C++ `fs_powers.cpp rank_next`).
- CBloonWaveTargetingFilter::GetFlags @0x100160728 (term 1 wave type flags, 2 / 4 / 8 bytes +4 / +5 / +0x14): read only
  for a TargetingFilter of Type BloonWave; no 6.24 file has one (`data_keys.py WeaponDefinitions Type=BloonWave`): not
  reachable.
- STrack ctor @0x1003fa474 (CTrackList::GetTrack / ParseTrackFromListJson): PathPointDistanceFromEnd and
  SentPathPointDistanceFromEnd default 80.0. Equal (`powers_track.SHIELD_DISTANCE_DEFAULT`, the shield points passed to
  C++ by `fast/static.py`).
- CTransferGameTask (Cobra Misdirection): under "Not done" at the end.
- GetAngleFromVector2 @0x1008d7138: `f32(atan2f(y, x) * 180) / pi`. Equal up to the float/double atan2 rounding
  (`projectiles.py` spread, `fs_projectiles.cpp`).
- CInput::GetPosition @0x100850a92: touch position (slot <= 5). Not gameplay (input).

## Tasks not reachable in 6.24 data

Task type names from CWeaponFactory ctor @0x1000bd0a8 (category 2: Projectile 0 ... ChangeTerrain 19,
EnableNextWeaponSlot 22, ResetCooldown 24, TransferGame 37, GrantCashPerPop 41, `TargetAlLBloonsInRange` 43);
ReadTask @0x1000b0c72 cases 0x13 / 0x16 / 0x18 / 0x2b build the classes below.

- CChangeTerrainTask (`ChangeTerrain`: no file): ctor @0x1003b4880, Clone @0x1003b4a48, FireAt @0x1003b4b08,
  ApplyModifier @0x1003b4b7e (a circle or area CMapMaskModifier added to the map), HandleEvent(CTowerRemovedEvent)
  @0x1003b4c26, HandleEvent(CTowerSpawnedEvent) @0x1003b4cf8, FireSubTasks @0x1003b4d3a, Process @0x1003b4e48,
  Terminate @0x1003b4e8c, RemoveModifier @0x1003b4eae. Not reachable.
- CEnableNextWeaponSlotTask (`EnableNextWeaponSlot`: no file): ctor @0x1003c6a5c, Clone @0x1003c6af0, FireAt
  @0x1003c6b54 (the next slot after the firing weapon's, optionally wrapping, enabled; optionally the own disabled).
  Not reachable.
- CResetCooldownWeaponTask (`ResetCooldown`: no file): ctor @0x100475e2a, Clone @0x100475f84, FireAt @0x100475ff6,
  HandleEvent(CTowerRemovedEvent) @0x100476040 (that tower removed -> EnterCooldown, Terminate). Not reachable.
- CTargetAllBloonsInRangeTask (`TargetAlLBloonsInRange`: only `Power/Purge.weapon`, the Purge power of Category
  Card, Battle Cards only): ctor @0x1001ef370 / @0x1001ef3d6, FireAt @0x1001ef3e0, FireSubTasks @0x1001ef4d6, Clone
  @0x1001ef698. Not reachable in arena.

## Task, tower and factory plumbing

- CWeaponTask copy ctor @0x1004988f8: filters, +0x130..+0x150, index list +0x158, +0x170, modifier pointers +0x190 /
  +0x1a0, snapshot +0x1a8, +0x1c0, camo +0x1c8 and +0x1c9 copied; parent +0x1d0 = 0; weapon +0xd8 and +0xe0 = weapon
  +0x64; user tower. PrepareSubtask @0x100498dcc: the child takes the parent's +0x190 / +0x1a0, snapshot, +0x1c0,
  weapon, user tower, camo = CalculateCanTargetCamo(child stack, parent camo) (the stack is the parent's snapshot, so
  the same flag). SetParentTask @0x100498c50 (+0x1d0 and the CWeaponTasksTerminatedEvent observer). HandleEvent
  @0x100498e9a: with +0x1c9 (Effect `TerminateWithParent`) set, Terminate when the parent is in the terminated list;
  the three files that set it (SabotagePower KnockOut / PriceGouge / TeamTowerStun) put it on a leaf Effect (sprite
  only). Equal (`engine/tasks/core.py` children inherit the context and `can_hit_camo`).
- CBaseTower::HandleEvent(CTowerMovedEvent) @0x1002b20e4: event tower == this and +0x10 set -> every aircraft
  GeneratePath(tower position); tower_placement::move_tower sends +0x10 = 0 (`port_p7.md`). SetAircraftPosition
  @0x1002b219c (SetXY on every aircraft; callers set_tower_position @0x10053b5d0 and the network event 15).
  SetPreviousTargetPosition @0x1002b2510 (+0x26c; callers CWeapon::Fire @0x10036e07a for a 0x8000 tower in First /
  Last / Close / Strong, and CRandomFireTask::FireSubTasks @0x10041c10a, whose no-path fallback is its only reader
  found): `flags["prev_target_pos"]` in `engine/tasks/core.py` / `fs_tasks.cpp`. Equal for the RandomFire towers.
- ObjectManager<CWeaponTask *> Add @0x1001712ea (append), Remove @0x10017153a (erase keeping order), Clear
  @0x100170e7e (delete all): the task list order the sim keeps (insertion order, removal by id).
- CObserver Subscribe / Unsubscribe (CBloonPoppedEvent @0x10058362c / @0x1002a019c, CRoundEndedEvent @0x100213d2c /
  @0x100219e78, CTowerMovedEvent @0x1002b1ed2 / @0x1002b4754, CWeaponTasksTerminatedEvent @0x10039a386 /
  @0x10039af46): register / unregister with the CEventManager (a re-subscribe unsubscribes first). Equal (the sim's
  observers are its live-task lists).
- CSpatialHashing ctor @0x1006eaa2c / @0x1006ead10: a quadtree over the screen size (CGlobalVariables +0 / +4), 4
  per node, depth from the argument (1 for the bloon manager). The range queries over it are the verified
  CBloonManager ones (`frame.md` § 3). Equal.
- CBaseFactory<SWeaponInfo,CWeapon> ctor @0x100038404, Construct @0x1000a5658, GetCacheContents @0x1000bc540;
  CBaseFactory<SGameRulesInfo,CGameRules> ctor @0x1000864b6, GetInfo @0x100086a70 / @0x100086b28: a name-keyed info
  cache over Create(file). Equal (the sim reads each file once, `data/gamedata.py`).
- CFlagStringConvertor LoadCategory @0x100037104 (name list per category, bit or index mode), GetCategoryPtr
  @0x100084928, StringToFlag @0x100029c08 (exact, case-sensitive; index or 1 << index; unknown -> 0), FlagToString
  @0x100094b0c (`INVALID` out of range), ValidateState @0x1000bcbe4 (asserts no empty category). Equal (the sim's
  name tables, e.g. `STATUS_FLAGS`, `replay/format.py`; an empty `Status` string is the no-op case).
- CMapMaskHelper::Load @0x10022e970: u32 width, u32 height, then (count, value) byte pairs until w * h / 2 bytes (two
  cells per byte). Equal (`data/mask.decode_bytes`).

## CPropManager

- ctor @0x1002450d4, Load @0x10024578a, LoadMap @0x10024588a, ExtractPropInfo @0x100245a00 (Layers, Scale of the
  prop compound sprite), Process @0x100245fec (the sprite's Process): map decoration sprites and their animations.
  Not gameplay (drawing).

## Not done

- (Ported after this read: `misdirection.md`; the rest of this item is the state at the time.) Cobra Misdirection (`CobraMonkey/CobraMonkeyMisdirection.weapon`, Type TransferGame; reachable in arena) is not
  implemented in either engine (`engine/tasks/special.binary_only`, `fs_tasks.cpp` report). Rows left open: ctor
  0x100615d2e (map +0x1d8 empty, the rest 0), Clone 0x100615d88 (CooldownTimes map, +0x1f0..+0x21f and +0x220
  copied), ReleaseBloon 0x100616640 (bloon +0x2f9 = 1, +0x2fa = 0, RemoveStatusEffect(~0xc00), +0x220 = 0); and
  FireAt 0x100615e38, Process 0x10061611a, TransferGame 0x1006164f4, which carried `verified` from an earlier build
  citing `engine_semantics.md` § 6.1f (headed NOT IMPLEMENTED), set back to not-modelled. Re-read here (portQ3b),
  adding to § 6.1f: the field edges are the own map's
  CMap +0x68 / +0x6c (local player index 1: target x = min(start x, +0x68), transfer once x <= +0x68; index 0: target
  x = max(start x, +0x6c), transfer once x >= +0x6c), where start = the other game's natural path start
  (CPath::GetStartPosition of its CBloonManager +0x30d8 path); flight `f32(dt * 315)` along the normalised remaining
  vector ((1, 1) divisor when the length is 0); TransferGame keeps the bloon's position unchanged when it moves to
  the other CBloonManager (Add vt+0x10), so both games share one screen frame; then distance +0x340 = 0 and the
  arrival point = the start of the bloon's path +0x338; arrival when the remaining vector's dot with the direction is
  < 0: position = arrival point, +0x2f9 = 1 / +0x2fa = 0, RemoveStatusEffect(~0xc00), Terminate. FireAt also sends
  CBloonMisdirectedEvent, adds the Misdirection Effect status (0x20000000, duration -1), sets the weapon's +0x194
  (CooldownTime) to CooldownTimes[the bloon's type flag] when that key exists (lower_bound, then equal) and the word
  +0x2f9 = 0x100. Implementing it needs the mapping between the sim's per-field local coordinates and that shared
  frame for both map sides, and a cross-field bloon move in both engines: a design decision, not taken here.
