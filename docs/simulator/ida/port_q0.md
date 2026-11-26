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
