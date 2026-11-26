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

## CPropManager

- ctor @0x1002450d4, Load @0x10024578a, LoadMap @0x10024588a, ExtractPropInfo @0x100245a00 (Layers, Scale of the
  prop compound sprite), Process @0x100245fec (the sprite's Process): map decoration sprites and their animations.
  Not gameplay (drawing).
