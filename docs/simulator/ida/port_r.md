# Port R: the end of the ledger (2026-11-26)

Database `game_data/ida/portRb.i64` (`portR` broke after the first calls: "Database is empty"; its earlier outputs
were xrefs / decompiles only, re-checked where they decide a row). `tools/ledger_open.py` prints the open rows
(modelled-unverified, not-modelled) by class and the four status totals; `--apply FILE` sets rows.

## The list at the start (`tools/ledger_open.py` on main 757e7ce8)

| class | address | name | size | status |
|---|---|---|---:|---|
| (free functions) | 0x100853130 | PointWithinRect | 53 | not-modelled |
| CBasePositionableObject | 0x100079ef4 | SetScale(float, float) | 26 | modelled-unverified |
| CBasePositionableObject | 0x100079f10 | SetScaleX | 18 | modelled-unverified |
| CBasePositionableObject | 0x100079f38 | SetH | 33 | modelled-unverified |
| CBasePositionableObject | 0x100079f94 | GetW | 19 | modelled-unverified |
| CBasePositionableObject | 0x100079fa8 | GetH | 19 | modelled-unverified |
| CBasePositionableObject | 0x1000f3438 | SetScale(CVec2) | 17 | modelled-unverified |
| CBasePositionableObject | 0x1000f344c | SetScaleY | 18 | modelled-unverified |
| CBasePositionableObject | 0x1000f3460 | SetWH | 23 | modelled-unverified |
| CBasePositionableObject | 0x1000f3478 | SetW | 29 | modelled-unverified |
| CBasePositionableObject | 0x1000f34e4 | GetWH | 22 | modelled-unverified |
| CBasePositionableObject | 0x1000f6e40 | GetPosConcat | 81 | modelled-unverified |
| CBasePositionableObject | 0x1001d9990 | GetXYConcat | 75 | modelled-unverified |
| CBasePositionableObject | 0x10070c75e | GetRotConcat | 48 | modelled-unverified |
| CBasePositionableObject | 0x10073e2ee | UntransformPoint | 184 | modelled-unverified |
| CBasePositionableObject | 0x10073e3a6 | GetScaleConcat | 54 | modelled-unverified |
| CBasePositionableObject | 0x10073e4ce | Process_r | 65 | modelled-unverified |
| CBasePositionableObject | 0x10073e6f8 | GetAbsoluteXYZ | 59 | modelled-unverified |
| CBasePositionableObject | 0x10073e734 | GetRelativeXYZ(obj) | 167 | modelled-unverified |
| CBasePositionableObject | 0x10073e7dc | GetRelativeXYZ(v) | 77 | modelled-unverified |
| CCircleMapMaskModifier | 0x10022b23a | ctor | 46 | not-modelled |
| CCircleMapMaskModifier | 0x10022b268 | ContainTest(rect) | 121 | not-modelled |
| CCircleMapMaskModifier | 0x10022b2e2 | ContainTest(circle) | 65 | not-modelled |
| CCircleMapMaskModifier | 0x10022b324 | HitTest(rect) | 349 | not-modelled |
| CCircleMapMaskModifier | 0x10022b4a4 | HitTest(circle) | 52 | not-modelled |
| CGameRuleFactory | 0x100086656 | GetInfo | 891 | modelled-unverified |
| CIncomeTax | 0x10068a5c2 | ctor | 136 | not-modelled |
| CIncomeTax | 0x10068a666 | ctor forwarder | 10 | not-modelled |
| CMapMask | 0x10022a672 | ContainTestModifiers(rect) | 176 | modelled-unverified |
| CMapMask | 0x10022aab8 | HitTestModifiers(rect) | 176 | modelled-unverified |
| CPathManager | 0x1002428f2 | GetPathLengths | 364 | modelled-unverified |
| CTransferGameTask | 0x100615d2e / 0x100615d88 / 0x100615e38 / 0x10061611a / 0x1006164f4 / 0x100616640 | ctor, Clone, FireAt, Process, TransferGame, ReleaseBloon | 2288 | Misdirection (`wt/misdir`), left |
| ObjectManager<CBaseTower *> | 0x10016cb4a | Add | 238 | not-modelled |
| ObjectManager<CBaseTower *> | 0x10016d48c | Clear | 70 | not-modelled |
| WeaponTaskHierarchy::SNode | 0x1000c1500 | CalculateChildLocations | 455 | not-modelled |
| WeaponTaskHierarchy::SNode | 0x1000c1808 | Clone | 425 | not-modelled |
| WeaponTaskHierarchy::SNode | 0x1000c16e8 | GetChildByLocation | 171 | not-modelled |

Totals at the start: verified 1256 / 374182 bytes, modelled-unverified 26 / 2930, not-modelled 16 / 4190, not-gameplay
284 / 63378 (1582 / 444680).

Rows the P-series left open inside `verified` / `not-gameplay` rows (from the brief): the CApplyTowerModifierTask copy
ctor, CreateFilterTerms' StatusImmunity / DamageImmunity terms, `CTowerManager::_HitTestTower`, the upgrade screen's
test of +0x146 for a carried tower, the Ice + AbsoluteZero Piercing overlap, the lifetime-expiry phase,
WeaponTargetingArc in Arc mode, LimitedAmount of other towers, GetIncomeChangeUseTime; and the lobby packet's start
cash factor / start round.

## CBasePositionableObject

- GetXYConcat @0x1001d9990: callers (xrefs) are UI / battle-card screens and one gameplay function,
  CMoveOnCurveStatusEffect::Apply @0x10018610a, which reads it of `this+0x60` (the grabbing tower: its RNG +0x330 and
  angle +0xbc are read in the same function) for the two Bezier start points. A position's parent (+0x20) is written
  only by `_SetParent` @0x10073e82a (callers SetParent / SetParentFirstChild); the callers of SetParent and AddChild
  among game classes are CBloon::AddDecal / ApplyDamage (decal sprites as children of the bloon), CProjectile ctors /
  SetTexture (the projectile's sprite) and CAddChildSprite::FireAt (a sprite under a bloon); none gives a tower a
  parent. So the concat is the tower's own position: equal to the sim's tower x, y.
- GetPosConcat @0x1000f6e40: callers screens, editors, CGame::AddTowerBuildSparkles, CParticleEffectStatusEffect::
  Process, CLightning, CHealthBar (drawing). GetAbsoluteXYZ @0x10073e6f8: two tournament UI functions.
  GetRelativeXYZ(obj) @0x10073e734: CTournamentScreen_LiveArea. GetRelativeXYZ(v) @0x10073e7dc, UntransformPoint
  @0x10073e2ee: no caller. GetRotConcat @0x10070c75e: DailySpinPopup::Spin and the two (uncalled) transform helpers.
  GetScaleConcat @0x10073e3a6: CTextObject::Truncate / TruncateTo. Process_r @0x10073e4ce: screens' Process and
  vtables (the scene-graph walk); CBloon's slot +0x20 is CCompoundSprite::Process_r, and the game objects are stepped
  by CGame::ProcessGame (frame.md). Not gameplay.
- The size / scale accessors are virtual (CBloon vtable: SetScale +0xa8 / +0xb0, SetScaleX / Y +0xb8 / +0xc0, SetWH /
  SetW / SetH +0xd0..+0xe0 (CBloon's are CRenderableTextureObject's), GetWH / GetW / GetH +0x128..+0x138). The virtual
  calls at those slots in the ledger's functions (`out_ledger2` callees dump), less UI / drawing classes: CBloonFactory
  Create / Instantiate (+0xb0 sprite scale), CTowerFactory::Create (+0xa8), CNapalmStatusEffect::Apply (+0xb0 on its
  napalm sprite +0x78), CBaseTower::SetHovered (+0xb0), CBaseTower::SwitchHand @0x1002b452c (+0xb8: the tower sprite
  +0x158 flipped; the gameplay part negates +0x2d8 and recomputes the angle +0x2e0), CEffectTask::FireAt (the effect
  sprite), CSacrificeTask::EnableWeapons (+0xd8 on its filter sub-object, another class). No gameplay function calls
  a getter slot (+0x128..+0x138), so sizes and scales are never read back by gameplay: not gameplay.

## Map mask (Redeploy drop areas)

- CMapMask::HitTestModifiers(rect) @0x10022aab8 / ContainTestModifiers(rect) @0x10022a672 (read whole): per modifier
  in list order, `flags & bits` and the modifier's HitTest(rect) (vt +0x20) / ContainTest(rect) (vt +0x10) -> true
  (the modifier returned); else its ContainTest(rect) / HitTest(rect) -> false; no decision -> the pixels. The
  same structure as the circle forms; `data.mask._mods_decide` / `fs_actions.cpp mods_decide`: equal.
- CCircleMapMaskModifier (ctor, both HitTests, both ContainTests) and PointWithinRect @0x100853130 (strict on all four
  sides): ported by the Redeploy port (`redeploy.md`; `data.mask.mod_hit` / `mod_contain` / `_in_rect`,
  `fs_actions.cpp mod_hit` / `mod_contain` / `in_rect`); the rect HitTest's edge order (top, left, right, bottom)
  re-read: equal. The ledger rows still carried portQ0's "not-modelled".

## Network, memory, load-time structures

- CPathManager::GetPathLengths @0x1002428f2 (read whole): CPath::GetPathLength of each cached path in map order into a
  vector; one caller, CGame::LoadMap @0x100215b65, which builds the 64 region ends per path at CGame+0xe90 (a
  vector of float[64]). That table is read by CGame::HandleDeclaredEmptyRegions @0x100218e9e (the receiver: every
  bloon of the mirror in a segment declared empty, back-projected by the message age, gets +0x2fc / +0x390 = 1) and by
  the sender in CGame::ProcessGame (engine_semantics.md § 1.3). Both are the network repair of the opponent's mirror;
  the own field never reads the table. The sim's own field is authoritative and a replay takes the mirror's
  vanishings from the recording (`match/actions.py RemoveBloon`). Not gameplay (network).
- ObjectManager<CBaseTower *>::Add @0x10016cb4a: push_back (the tower order of CTowerManager); equal to the sim's
  append. Clear @0x10016d48c: deletes every tower, empties the vector (teardown): memory.
- WeaponTaskHierarchy::SNode: Clone @0x1000c1808 (new node, the task's Clone vt +0x180, location copied, children
  cloned in order): the sim's weapon dict copy, equal. GetChildByLocation @0x1000c16e8: pops the first index of the
  location and recurses into that child (no bounds test; an empty location returns the node); callers
  CWeaponFactory::ConstructSubTasks and ApplyTaskUpgrades (SelectByLocation). `data/upgrades._select_by_location`
  walks the same indices; every 6.24 `Location` is non-empty (`data_keys.py . Location`): equal.
  CalculateChildLocations @0x1000c1500: writes each task's SLocation (+0x150 / +0x158) recursively (child index
  appended); the only reader of a task's location is the EnabledSubtasks filter (EvilTemple only, not reachable:
  port_p7.md): not gameplay.
- CIncomeTax ctor @0x10068a5c2 / forwarder @0x10068a666: `Type IncomeTax` appears only in
  `WeaponDefinitions/Power/Tax.weapon` (`data_keys.py . Type=IncomeTax`), and Tax.power is Category Card
  (`data_keys.py . Category=Card`: Bounty, ChainLightning, CleansingBomb, Juggerlanche, Kidnap, MonkeyChill,
  OrbitalStrike, Purge, Tax, TestPower): Battle Cards only, not reachable in an arena match.
