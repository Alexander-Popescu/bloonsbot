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

## Ice and AbsoluteZero (ported into both engines)

- CIceStatusEffect::Apply @0x1001daffa (also AbsoluteZero's: port_b.md): `+0x1b9 = bloon+0x2a0 & 1` (the Piercing
  bit of the bloon's damage immunity mask), then the bit set. Remove @0x1001db20a: the bit cleared unless +0x1b9;
  a ViralFrost marked expired. So the bit is set while the Ice-class status that found it clear is on the bloon;
  with Ice and AbsoluteZero overlapping, the first one applied owns it, and when the owner goes first the other one
  leaves the bloon without Piercing immunity.
- CProjectile::TaskCanDamageBloon @0x10041ab04 (read whole): flag 1 for type 0x100 (Lead), flag 2 for `bloon+0x290
  & 1` (the status type mask: Ice = 1; AbsoluteZero's GetType is 0x20000), each with `damage type != 0x10` and
  `type & +0x2a0`. So an AbsoluteZero-frozen bloon (no Ice) does not bounce a sharp projectile: the damage is refused
  by the immunity, the pierce goes down by one.
- Sim before: Piercing immunity while Ice or AbsoluteZero is present, and both counted as frozen for the bounce.
  Now `engine/status.py` BF_PIERCE_ICE / BF_PIERCE_ABSZERO (engine flags 0x8 / 0x10: which status owns the bit),
  set in `_run_apply` when neither is set, cleared by that status's `_run_remove`; `_ice_piercing` (the flag with its
  status present) for `extra_immunity` and `tick_statuses`; `is_frozen` = Ice only. C++ `fs_decl.h` BF_PIERCE_*,
  `fs_status.cpp run_apply` / `run_remove` / `tick_statuses`, `fs_tasks.cpp ice_piercing` / `is_frozen` /
  `immunity_mask`. A pop or regrow copies the survivors to the child in ascending type with Apply on insertion
  (`status.on_pop` / `on_regrow`), so a child with both gets the Ice as the owner, as the game.
- `tests/conformance/test_engine_towers.py::test_frozen_bloon_gains_piercing_immunity` injected an Ice status
  without its Apply; it now also sets the flag the Apply sets.

## CreateTower lifetimes (ported into both engines)

- CCreateTowerTask::Process @0x1003b8db4 counts TowerLifetime down whether its tower is enabled or not;
  CBaseTower::Process @0x1002b2658 does nothing while the tower is disabled (port_q2.md, redeploy.md), and
  CTowerManager::Process removes a flagged tower after its Process either way. Sim before: `process_tower` returned
  before `tick_lifetime` for a disabled tower, so a sentry carried by a Chinook never expired while carried. Now
  `engine/towers.py tick_round_lifetime` (called also for a disabled tower) and `fs_subtowers.cpp
  sub_tick_round_lifetime` (`fs_towers.cpp process_tower`).
- Left: the game sets +0x184 in the TASKS phase (the task), the sim in TOWERS; a task processed after the CreateTower
  task in the same TASKS pass that tests a tower's +0x184 sees it one phase earlier in the game. No such reader was
  traced (an xref search on a field offset is not available to `ida_run.py`).

## The rest of the P-series items

- CApplyTowerModifierTask copy ctor @0x10039a59e: verified by port_p7.md (NumPersists copied). CTowerManager::
  _HitTestTower @0x10016cce2 and CGameProfile::GetIncomeChangeUseTime @0x10024f1f8: not-gameplay rows of port_q0.md
  (a point on a tower for the UI; the income-boost screen).
- CWeaponFactory::CreateFilterTerms @0x1000af424, terms StatusImmunity (4) / DamageImmunity (8): those keys appear in
  6.24 data only as bloon-definition keys (`data_keys.py . StatusImmunity DamageImmunity`: BloonDefinitions only),
  never inside a TargetingFilter; the StatusEffect term (Bloonchipper, GlueGunner, IceTower, ...) is the sim's
  `_filter_ok`. Not reachable.
- The upgrade screen and +0x146: CTowerUpgradeScreen_Tablet::ButtonPressed @0x1006cab1e, RefreshUpgradeButtons
  @0x1006ca9dc and CheckUpgradeAvailability @0x1006cd994 (read whole) do not read +0x146 (they test +0x101, the path
  levels, GetMaxTowerPathUpgrade, the unlocks and the cost). So a carried tower can be upgraded from the screen:
  the sim's UpgradeTower (no +0x146 test) is equal.
- WeaponTargetingArc in Arc mode: no 6.24 file sets `WeaponTargetingArc` (`data_keys.py . WeaponTargetingArc`: no
  file); `TargetingArc` only in AcePlane/MonkeyAceStrafe.weapon (port_p7.md). Not reachable.
- LimitedAmount (STowerInfo +0x4c): CGame::LoadSetup @0x100215094 walks the setup tower list +0x70, copied from
  CGame+0xe40 +0x2d8 (the player packet's tower names), and makes every tower with LimitedAmount > 0 a limited tower.
  6.24 values (`data_keys.py . LimitedAmount`): RoadSpikes 10 and the TrackPower_* towers. The track power towers
  are not loadout towers; their limit comes from ResetGame's category-2 power entry (Count - remaining, port_p6.md),
  the sim's use count. RoadSpikes is a loadout tower (`live/ui_tree.py` icon) and no recorded pro seat places one
  (`tools/tower_use.py`, 35 records). Open: a RoadSpikes loadout is limited to 10 placements per game in the game
  (`tower_placement::can_place_another_tower` @0x10053d410, UseLimitedTower on buy_tower and event 15); the sim has no
  per-player limited-tower count. It needs a count in both engines' player state (and the bridge); not done in
  this pass.

## The start cash and start round (the lobby packet)

- SGameScreenPacket ctor @0x1002192a0: +0x398 is CCryptVar<int> "SP_SR" = 1, +0x3a8 is CCryptVar<float> "SP_SM" =
  650.0 (0x44228000). So +0x3a8 is the start money, and SGameSetup +0x8 (the mode file's MoneyModifier) is the
  factor: CGameProfile::StartGame cash = f32(+0x4 * +0x8) (port_p6.md).
- Written by CLobbyScreen::EnterGame @0x100554e82 (the online match; the other creators are the spectator, ghost and
  local games): +0x398 / +0x3a0 = CLobbyRules +0x158 and +0x3a8 / +0x3b0 = CLobbyRules +0x168 (lobby screen +0x2c0).
  CLobbyRules(SLobbyRulesInfo) @0x1003378fe copies them from SLobbyRulesInfo +0x150 / +0x160, which
  CLobbyRuleFactory::Create @0x1001e3a42 reads from the mode JSON keys `StartingRound` (int) and `StartingMoney`
  (float), with the defaults of SLobbyRulesInfo() @0x1001e7950: 1 and 650.0. CLobbyRuleFactory::GetInfo @0x1001e3440
  reads `GameModeDefinitions/*.mode` (MapSkipTimeLimit, read in the same function, is a Default.mode / RandomTrio.mode
  key) or, by name, the server's `settings.gameRules` entry (the same map as CGameRuleFactory::GetInfo, port_q1.md).
- No 6.24 file sets `StartingRound` or `StartingMoney` (`data_keys.py . StartingRound StartingMoney`: no file). So an
  arena match gets start money 650.0 and start round 1 (unless the server's gameRules replaces the mode; the same
  open as CGameRuleFactory::GetInfo), and its cash is f32(650 * MoneyModifier): 650 (Default.mode MoneyModifier 1),
  1300 in Bananza (MoneyModifier 2). The mode file's Setup.Money (650.0 in Default.mode, 9999999 in Sandbox.mode) and
  Setup.StartRound (0) are overwritten by the packet. The sim's `RulesInfo.initial_cash` = f32(Setup.Money *
  MoneyModifier) = the same 650 / 1300 for every mode but Sandbox (not an arena mode; the C++ bridge refuses a
  Sandbox match), and its first round is 1: both follow.

## Still open

- CGameRuleFactory::GetInfo @0x100086656 (and CLobbyRuleFactory::GetInfo): the server's `settings.gameRules` can
  replace a mode by name; the downloaded skusettings is outside the repository (port_q1.md). Open: not checkable
  offline.
- CTransferGameTask (6 rows): COBRA Misdirection, ported by another agent (`misdirection.md`, merged from main;
  its TRANSFER_STRIP runs every Ice-class Remove before the move, so the BF_PIERCE_* flags do not travel).
- The TASKS-phase residual of the CreateTower lifetime (above). The RoadSpikes LimitedAmount is ported in both
  engines (`limited.md`).

Totals at the end (`tools/ledger_open.py` after `git merge main`): verified 1273 / 378362 bytes, modelled-unverified
1 / 891 (CGameRuleFactory::GetInfo), not-modelled 0, not-gameplay 308 / 65427 (1582 / 444680).
