# Port Q2: the second quarter of the unverified ledger rows, against the decompile

Decompiles: `tools/ida_run.py --db portQ2 decomp <addr>...` (`game_data/ida/out_portQ2/`). Data evidence:
`tools/data_keys.py <folder> KEY...`. "Equal" = the sim produces the same game state for every value the 6.24 data
holds.

## Scope

The distinct class names of the `modelled-unverified` / `not-modelled` rows of `ledger.tsv` at the start (149: class
names, and for rows of `(free functions)` their function name), sorted, numbered from 0; this quarter takes those whose
number mod 4 is 2: 37 classes, 200 rows, 27888 bytes.

CApplyBloonAdjustmentTask, CBaseFactory<SBloonInfo,CBloon>, CBaseFactory<STowerInfo,CBaseTower>,
CBasePositionableObject, CBloonFactory, CBloonTargetingFilter, CChangeSubtaskEnabledTask, CCreateTowerTask,
CDamageSpreadTask, CEffectStatusEffect, CFireOverTimeTask, CFreeplayStatusEffect, CGameRules, CGlueStatusEffect,
CIncomeTax, CMapMask, CMoveToPathStatusEffect, CObserver<CBloonMisdirectedEvent>, CObserver<CCashBonusGiven>,
CObserver<CTowerModifierApplied>, CObserver<CTowerUpgradedEvent>, CPathManager, CPowerFactory,
CRemoveStatusEffectTask, CSacrificeTask, CSparseGraphHelper, CStunStatusEffect, CThickLines, CTrackList,
CVacStatusEffect, CWeaponStatusEffect, CompoundTask, ObjectManager<CBloon *>,
RemoveFromVector<CCryptVar<float,CCryptStoreXORStaticRandKey<float>>>, SPursuitInfo, TryParse, _NKAssert

## CPowerFactory

- CPowerFactory::CPowerFactory @0x1000397c8: base factory, definitions folder `Assets/JSON/PowerDefinitions/`, then
  eight CFlagStringConvertor categories, all index mode (LoadCategory mode 1): 0 = the 78 power type names
  (`TestPower` .. `BLANK`), 1 = their display names, 2 = TargetingSide `Invalid, Self, Opponent`, 3 = PlacementMode
  `Card, InstantUse, Tower, TargetTower`, 4 = power category `Unknown, Card, Track, Tower, Bloon, Sabotage, Economy`,
  5 = category display names, 6 / 7 = button images. Sim: `replay/format.py POWER_TYPES` is category 0 in the same
  order; the data's TargetingSide / PlacementMode / category strings are compared as strings
  (`data/powers.py`, `fast/powers.py`); 1, 5, 6, 7 are UI. Equal.

## CCreateTowerTask (ported into both engines)

ReadTask case (CWeaponFactory::ReadTask @0x1000b0c72, 0x1000b1fa4): TowerType (flag, +0x1e8), TowerColour (RGBA,
+0x204), TowerLifetime (ReadIfExists float +0x1fc; present -> +0x1f8 = 1), HasParentTower (+0x200),
UseParentTowerUpgradeLevel (+0x201). Ctor @0x1003b87cc (forwarder @0x1003b8882): created tower +0x1f0 = 0, +0x1f8 = 0,
+0x200 / +0x201 = 0, colour white. Clone @0x1003b8f0c copies +0x1e0 .. +0x202 and the colour. Sim defaults: no
lifetime, HasParentTower / UseParentTowerUpgradeLevel false. Equal.

- FireAt @0x1003b8980: with HasParentTower and the user tower's remove flag +0x184 set -> Terminate (no tower, no
  sub-tasks). Else Construct(TowerType); tower id +0x110 += 10000; colour; SetXY(position + direction); HasParentTower
  -> SetParentTower(user tower); UseParentTowerUpgradeLevel (and a user tower) -> UpgradeTower(path 0) level-0 times,
  then path 1 level-1 times; tower +0x146 = 0, +0x240 = 1, +0x210 = 1 (recombine); with a lifetime tower +0x328 = 1,
  +0x32c = TowerLifetime; subscribe to CTowerRemovedEvent; the manager's pending add (+0xa8 = 1); the sub-tasks are
  constructed and fired at the new position; no lifetime -> Terminate.
- Process @0x1003b8db4: with a lifetime and CRoundManager+0x40 set, +0x1fc -= dt; <= 0 -> tower +0x184 = 1,
  FireSubTasks @0x1003b8e32 (the sub-tasks again, at the tower's position), Terminate. HandleEvent(CTowerRemovedEvent)
  @0x1003b8d70: its own tower removed -> Terminate.
- CBaseTower::Process @0x1002b2658 (read for this): with +0x328, while the round flag or SandboxGame is set, +0x32c -=
  dt, <= 0 sets +0x184 and the Process goes on (weapons run); CTowerManager::Process removes the tower after it.

Sim before:
1. HasParentTower was not read: an Engineer sold while its 0.45 s spawn Effect ran still got its sentry; the Shadow
   Double (no HasParentTower) was a child of its Ninja and was removed with it. Now `engine/subtowers.py
   create_subtower` (the sold test, and no parent link without HasParentTower) and `cpp/full/fs_subtowers.cpp
   create_subtower` (`SubNode.has_parent`, node pack `sub.has_parent` from `fast/static.py`).
2. TowerLifetime expiry removed the tower before its Process. Both countdowns start the tick after the creation (the
   task runs from the next TASKS pass, the tower from the next TOWERS pass) and only set +0x184, so the tower runs
   its Process in the expiry tick and leaves after it. Now `engine/towers.py tick_lifetime` / `fs_subtowers.cpp
   sub_tick_lifetime` set `flags["sold"]` (removed by `process_towers` after the Process). The task's countdown runs
   while the tower is disabled too and the tower's only while it is enabled; the task's is the earlier, and both run
   in the same ticks outside Sandbox. Residual: the flag is set in TOWERS, the game sets it in TASKS, so a task
   processed between them in that tick that tests +0x184 of a tower sees it one phase later.
3. +0x146 = 0: Tower Mega Boost upgraded a Shadow Double. Now `engine/tasks/powers_tower.py _can_upgrade_flag`
   (false for kind "subtower") and `fs_powers.cpp mega_plan`. (CGameScreen::ActivateTowerMegaBoost @0x1004d3dde drops
   the two sentry types by type flag before UpgradeTowersFromBoostActivation @0x1004cfea0, which draws for every
   selected tower; UpgradeTowerFromTowerBoostActivation @0x1004d3cc2 tests +0x146.)

Not state: id +10000 (the ids are the sim's own), colour, range indicator, +0x240 (CWeapon::RegisterSpecialAbility's
test), the sub-tasks (6.24: an Effect without tasks in both files, MonkeyEngineer/SpawnTurret.weapon and
NinjaMonkey/ShadowDouble.weapon).
