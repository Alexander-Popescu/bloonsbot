# Port Q0: ledger rows of the classes numbered 0 mod 4

Share: the distinct class names of the ledger rows that were modelled-unverified or not-modelled on 2026-11-26
(free functions by their function name), sorted by byte order, numbered from 0; this pass owns the numbers 0 mod 4.
Decompiles: `tools/ida_run.py --db portQ0 decomp <addr>` (`game_data/ida/out_portQ0/`).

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
