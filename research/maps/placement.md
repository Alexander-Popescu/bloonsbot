# Tower placement rules (Bloons TD Battles, Steam/macOS 6.24)

Everything below was read from the game data and the game binary (`BTDB-Steam`, x86_64, read-only `objdump`/`nm`; addresses given). `tools/decode_mask.py` implements the mask format and the mask/overlap rules exactly as described; it is the reference implementation for the bot. Anything not confirmed in code is marked **UNKNOWN**.

## 1. Coordinate system and scaling

* Each player side has its own **240 × 320 frame** (mask px): origin top-left, x right, y down. The `.mask` (header 240×320) and the `.path` waypoints share it: `CPathManager::Load` is given the same origin as the mask (`CMap::Load` 0x100227c58–0x100227d69).
* `CMap::Load(name, flag, RectStruct sideRect, eSide, …)` (0x100227926) stores `sideRect` as the map bounds (`CMap+0x68`, layout {left, right, top, bottom}). It places the mask at **origin = ((left+right)/2, bottom/2) − (W/2, H/2)**, i.e. centred in the side rect (constants 0.5 @0x100b0da70, −0.5 @0x100b10500). Mask px = logical position − origin.
* Before any mask test `CMap::CanPlaceTower` **divides the tower position and radius by `CGlobalVariables::Instance()+0x2c`** (0x1002274b5–0x1002274f7). This is a runtime scale factor whose value is UNKNOWN (it is not in the data). The same divisor appears in `CMap::CalculateMapVisibleSize`.
* Inference (not verified): the logical playfield is two 240×320 sides side by side (480×320, the original iPhone resolution), with the left side's origin at (0,0) and the right side's at (240,0). **For the bot: calibrate screen↔mask with two known path waypoints per side**; the per-map waypoints are in `research/maps/<map>.md`.

## 2. Mask file format (verified)

`CMapMaskHelper::Load` (0x10022e970):
1. `uint32 LE width`, `uint32 LE height`. They are 240 and 320 in all 132 files.
2. Then a stream of `uint16 LE` records: **low byte = run length, high byte = value**. The value byte is appended `run` times, until `width*height/2` bytes exist. All 132 files decode to exactly 38,400 bytes and end exactly at EOF; `decode_mask.py` asserts this.
3. Two 4-bit pixels per byte, row-major: `i = y*W + x`, `byte = buf[i>>1]`, `value = (byte >> ((i*4)&4)) & 0xF`, so **even x = low nibble, odd x = high nibble** (addressing in `CMapMask::ContainTest`/`HitTest`, e.g. 0x10022a858–0x10022a87b).

| Bit | eMask | Meaning (evidence) |
|---|---|---|
| 0 | 1 | **BLOCK**. Map-editor tool "Block Tower – Mark areas where non-path towers can't be placed" (`CMapMaskEditor::AddTowerBlockedMask` uses channel 0). `CanPlaceTower` rejects land/water/amphibious towers if any covered pixel has it. Present around every path and on scenery. |
| 1 | 2 | **PATH** (path-tower area). "Path Tower – Mark area where path towers can be placed" (channel 1). `CanPlaceTower` requires it for `CanBePlacedOnPath` items. Path polylines fall on bit-1 pixels in 97.9% of samples (`_index.md`). |
| 2 | 4 | **WATER**. "Create areas of water" (channel 2). Water towers need it on every covered pixel; land towers need it on none. Present only on maps whose `tracklist.json` water flag is true (all 66 maps consistent). |
| 3 | 8 | Set on every non-zero pixel (it looks like the alpha channel of the editor's RGBA image: `CMapMask::SetDataFromRGBAImage`). No placement code tests it. |

Observed values: `0x0` free land, `0x9` blocked land, `0xB` path (blocked for normal towers), `0xC` open water, `0xD` water + block, `0xF` water + path + block (e.g. river paths), and rarely `0xA` (path, no block) and `0xE` (water + path, no block). **There is no out-of-bounds value**: everything outside the 240×320 grid is out of bounds (see §3). Exports: `research/maps/masks/<map>_<side>.png` (8-bit indexed, palette index = raw value, lossless) and `masks/index.json` (histograms).

## 3. Full placement validity chain (verified)

`tower_placement::can_place(gsp, tower, map, deadZones, price, skipCost)` (0x10053bc10):

1. **UI dead zones**: invalid if the tower position is inside any `RectStruct` in `deadZones` (`PointWithinRect`; zones added at runtime by `PlacementScreen::AddDeadZone`, presumably HUD buttons; their rects are UNKNOWN).
2. **Cost**: the player's cash must be ≥ `CGameRules::CalculateTowerBuyPrice` (skipped when the last bool is set).
3. **`CMap::CanPlaceTower(tower)`** (0x1002273ce):
   * If `UseRadiusPlacement` and `CanBePlacedAnywhere`: skip the mask test.
   * Else if `UseRadiusPlacement`: circle test with `PlacementRadius` (`CanPlaceTower(CVec2,r,…)` 0x10022748e).
   * Else: rect test with `CBaseTower::GetPlacementRect` = centred `PlacementW × PlacementH` (origin = pos − (W/2,H/2); W/H pass through `CModifierStack::CalculatePlacementWidth`, so upgrades/modifiers could change them) (`CanPlaceTower(RectStruct,…)` 0x10022761a).
   * Then the result is ANDed with **`!CTowerManager::DoesTowerOverlap(tower)`**.

Mask test logic, identical for the circle and rect variants (flags = the tower's JSON fields, read in `CTowerFactory::Create` at 0x10009c315… into tower +0x211 InWater, +0x212 OnLand, +0x213 OnPath, +0x214 Anywhere, +0x215 CanBeOverlapped, +0x217 UseRadiusPlacement, +0x218 PlacementRadius, +0x21c/+0x220 PlacementW/H):

```
if OnPath:                 valid = HitTest(footprint, PATH)            # any covered pixel has bit1; no BLOCK/bounds test
elif OnLand and InWater:   valid = not HitTest(footprint, BLOCK)       # amphibious; no bounds test
elif footprint outside side bounds: invalid    # circle: x+r>=right or y+r>=bottom or y-r<top or x-r<left
elif InWater:              valid = ContainTest(footprint, WATER) and not HitTest(footprint, BLOCK)
elif OnLand:               valid = not HitTest(footprint, WATER) and not HitTest(footprint, BLOCK)
else:                      invalid
```

Pixel coverage (`CMapMask::HitTest/ContainTest`, circle form 0x10022ab68 / 0x10022a722):
* With p = position − origin (float) and t = trunc(p): x runs over `trunc(t.x − r) … trunc(t.x + r)` inclusive, and y likewise. Integer pixel (x,y) is covered iff `(x − p.x)² + (y − p.y)² ≤ r²`. The pixel's *corner* coordinate is used, with no +0.5.
* **If that bounding box leaves the mask** (min < 0 or max ≥ 240/320), both tests return **false** without looking at pixels. The consequence: a circle touching the mask edge can never satisfy a PATH or WATER requirement, while the amphibious test `!HitTest(BLOCK)` would pass.
* Rect form: covered pixels are `trunc(left)…trunc(right)` × `trunc(top)…trunc(bottom)`, inclusive, with the same bounding-box bail-out.
* Runtime **mask modifiers** (`CCircleMapMaskModifier`, `CAreaMapMaskModifier`, added via `CMap::AddMaskModifier`) are tested *before* the pixels. If one matches, the test returns true. Which game features add them is UNKNOWN (likely powers or cards).

## 4. Tower-to-tower overlap (verified)

`CTowerManager::DoesTowerOverlap(new)` (0x10016cfa6) loops over the towers in the **placing player's own** tower manager. It skips any existing tower whose `CanBeOverlapped` is true (only Monkey Engineer Sentry sets it). The new tower's own flag is not consulted.
* circle vs circle: overlap iff `r₁ + r₂ > distance` (`CircleToCircleHitTest`, `seta`), so **touching is allowed**.
* rect vs rect: overlap iff the AABBs intersect strictly on both axes (`AABoundingBox2D::Collision`); touching edges are allowed.
* rect vs circle: the rect tower's `GetPlacementRect` box (SRect `{pos − (W,H)/2, W, H}` @0x1002b3f3c) against `BoundingCircle2D(GetX, GetY, PlacementRadius)` through `Collide(AABoundingBox2D, BoundingCircle2D)` @0x100852933, which is **not** the nearest-point test: d = |circle centre − box centre|; `d > max(W,H)/2 + r` → no overlap (the half of the longer side, not the half-diagonal, so a circle off a box corner is never blocked); `min(W,H)/2 + r > d` → overlap; otherwise overlap iff one of the four edges crosses the circle (`LineCircleIntersection` @0x100852bab as a segment: a root t of the quadratic in [0, 1]; a tangent edge counts). For a square box (farms, Heli) this is just `d < W/2 + r`. Real trace swamp m1 (2026-10-17): four placements a nearest-point test rejects were accepted.
* Overlap uses world positions and the unscaled radii/sizes, in float32.

## 5. Placement footprints by tower (TowerDefinitions/*.tower)

| Tower file | Water | Land | Path | Anywhere | CanBeOverlapped | Footprint |
|---|---|---|---|---|---|---|
| AcePlane.tower | — | — | — | — | — | no placement fields (not player-placed) |
| AircraftCarrier.tower |  | yes |  |  |  | circle r=8 |
| BananaFarm.tower |  | yes |  |  |  | rect 39.9×39.9 |
| BloonPower.tower | yes | yes | yes |  |  | rect 40×20 |
| Bloonchipper.tower |  | yes |  |  |  | circle r=8 |
| BombTower.tower |  | yes |  |  |  | circle r=10 |
| BoomerangThrower.tower |  | yes |  |  |  | circle r=10 |
| CobraMonkey.tower |  | yes |  |  |  | circle r=8 |
| DartMonkey.tower |  | yes |  |  |  | circle r=8 |
| DartlingGun.tower |  | yes |  |  |  | circle r=12 |
| EconomyPower.tower | yes | yes | yes |  |  | rect 40×20 |
| ExplodingPineapple.tower |  |  | yes |  |  | circle r=8 |
| GlueGunner.tower |  | yes |  |  |  | circle r=8 |
| HeliPilot.tower |  | yes |  |  |  | rect 38×38 |
| HeliPilotAircraft.tower | — | — | — | — | — | no placement fields (not player-placed) |
| IceTower.tower |  | yes |  |  |  | circle r=8 |
| MonkeyAce.tower |  | yes |  |  |  | rect 41×17 |
| MonkeyApprentice.tower |  | yes |  |  |  | circle r=8 |
| MonkeyBuccaneer.tower | yes |  |  |  |  | circle r=10 |
| MonkeyEngineer.tower |  | yes |  |  |  | circle r=10 |
| MonkeyEngineerSentry.tower |  | yes |  |  | yes | circle r=8 |
| MonkeyEngineerSentryTier4.tower |  | yes |  |  |  | circle r=12 |
| MonkeyFarmer.tower |  | yes |  |  |  | circle r=10 |
| MonkeySub.tower | yes |  |  |  |  | circle r=10 |
| MonkeyVillage.tower |  | yes |  |  |  | circle r=13 |
| MortarTower.tower |  | yes |  |  |  | rect 40×20 |
| NinjaMonkey.tower |  | yes |  |  |  | circle r=8 |
| PhoenixPlane.tower |  | yes |  |  |  | rect 0×0 |
| Power.tower | yes | yes | yes |  |  | rect 40×20 |
| RoadSpikes.tower |  |  | yes |  |  | circle r=8 |
| RoboFarmer.tower |  | yes |  |  |  | circle r=10 |
| SabotagePower.tower | yes | yes | yes |  |  | rect 40×20 |
| SniperMonkey.tower |  | yes |  |  |  | circle r=8 |
| SpikeFactory.tower |  | yes |  |  |  | circle r=12 |
| SuperMonkey.tower |  | yes |  |  |  | circle r=12 |
| SupplyDropPlane.tower |  | yes |  |  |  | rect 0×0 |
| TackTower.tower |  | yes |  |  |  | circle r=8 |
| TestTower.tower |  | yes |  |  |  | rect 20×20 |
| TowerPower.tower | yes | yes | yes |  |  | rect 40×20 |
| TrackPower_BestBundles.tower |  |  | yes |  |  | circle r=8 |
| TrackPower_BetterBundles.tower |  |  | yes |  |  | circle r=8 |
| TrackPower_EvenBetterBundles.tower |  |  | yes |  |  | circle r=8 |
| TrackPower_ExplodingMegaPineapples.tower | yes | yes | yes | yes |  | circle r=8 |
| TrackPower_GlueStorm.tower |  |  | yes |  |  | circle r=0 |
| TrackPower_Juggerlanche.tower | yes | yes | yes |  |  | circle r=0 |
| TrackPower_LightningBolts.tower |  | yes |  | yes |  | circle r=0 |
| TrackPower_LotsOfGlue.tower |  |  | yes |  |  | circle r=8 |
| TrackPower_MonkeyAcid.tower |  |  | yes |  |  | circle r=8 |
| TrackPower_MonkeyGlue.tower |  |  | yes |  |  | circle r=8 |
| TrackPower_RedHotSpikes.tower |  |  | yes |  |  | circle r=8 |
| TrackPower_Shield.tower |  |  | yes |  |  | circle r=0 |
| TrackPower_SpikeStorm.tower | yes | yes | yes | yes |  | circle r=0 |

Notes: `PlacementRadius` is ignored when `UseRadiusPlacement` is false (e.g. Banana Farm r=20 is unused; the 39.9×39.9 rect applies). `PlacementW/H` are ignored when it is true. Power/track-power entries apply to power targeting, not tower building.

## 6. Distance from the path, land vs water, sides, props, line of sight

* **Distance from path**: there is **no explicit distance rule**. The block band (bit0) painted around each track in the mask enforces clearance. Column `min dist` below = the smallest distance from a valid radius-8 land-tower centre to the nearest PATH pixel.
* **Land vs water**: per the flags in §5. Only Monkey Buccaneer and Monkey Sub are water-only. No player tower is amphibious.
* **Which half each player owns**: each player has a separate `CMap` loaded from `<map>_left` or `<map>_right` with its own side rect (`eSide`). The bounds test (§3) rejects footprints that leave the own side, and overlap is checked only against the player's own towers. Which file is the *local* player's side is UNKNOWN from code. Calibrate from the screen: your map is the one whose path you defend.
* **Props/obstacles**: `.props` files only position sprites/animations (keys `actors`, `timelines`, `stageOptions`, a `Layers` variable). No placement code reads them. Obstacles such as trees and rocks are only blocking because they are painted with bit0 in the mask.
* **Line of sight**: no LOS data in any level file and no LOS-related code symbols (string search `LineOfSight|Obstruct|Blocker|BlockSight|SightBlock`: none). Towers target purely by range (and camo/other filters). **No LOS blockers exist in this game version** as far as data and binary show.

## 7. Per-map placeable area (computed with the rule above)

Share of the 76,800 integer centre positions per side that pass the **mask** test (overlap and dead zones not applied; bounds = mask extent assumed). r=8 covers Dart/Tack/Ninja/Sniper/Glue/Ice/Apprentice/etc., r=12 covers Dartling/Spike Factory/Super Monkey, and water r=10 covers Buccaneer/Sub.

| Map | Display | Side | Land r=8 % | Land r=12 % | Water r=10 % | min dist r=8 centre → path px |
|---|---|---|---|---|---|---|
| [airfield](airfield.md) | Area 52 | left | 55.1 | 44.4 | 0.3 | 11.2 |
| [airfield](airfield.md) | Area 52 | right | 55.1 | 44.4 | 0.3 | 11.2 |
| [baggage_claim](baggage_claim.md) | Baggage Claim | left | 48.8 | 38.2 | 5.3 | 15.8 |
| [baggage_claim](baggage_claim.md) | Baggage Claim | right | 48.8 | 38.2 | 5.3 | 15.8 |
| [battle_park](battle_park.md) | Battle Park | left | 33.4 | 21.9 | 1.3 | 9.8 |
| [battle_park](battle_park.md) | Battle Park | right | 32.2 | 20.6 | 1.2 | 9.8 |
| [battle_river](battle_river.md) | Battle River | left | 27.3 | 15.7 | 1.1 | 9.8 |
| [battle_river](battle_river.md) | Battle River | right | 27.3 | 15.8 | 1.0 | 12.4 |
| [battle_sands](battle_sands.md) | Battle Sands | left | 48.3 | 34.6 | 2.2 | 10.2 |
| [battle_sands](battle_sands.md) | Battle Sands | right | 49.8 | 35.9 | 1.5 | 12.6 |
| [blastapopoulos](blastapopoulos.md) | Blastapopoulos | left | 43.5 | 35.2 | 1.4 | 9.8 |
| [blastapopoulos](blastapopoulos.md) | Blastapopoulos | right | 43.5 | 35.2 | 1.4 | 10.8 |
| [bloon_circles](bloon_circles.md) | Bloon Circles | left | 47.1 | 34.9 | 0.4 | 5.8 |
| [bloon_circles](bloon_circles.md) | Bloon Circles | right | 47.1 | 34.9 | 0.4 | 5.4 |
| [bloonarius](bloonarius.md) | Bloonarius | left | 46.6 | 34.4 | 9.3 | 9.2 |
| [bloonarius](bloonarius.md) | Bloonarius | right | 46.6 | 34.4 | 9.3 | 9.2 |
| [bottomless_pit](bottomless_pit.md) | Bottomless Pit | left | 40.2 | 28.9 | 2.7 | 13.0 |
| [bottomless_pit](bottomless_pit.md) | Bottomless Pit | right | 40.2 | 28.9 | 2.7 | 13.0 |
| [cards](cards.md) | Cards | left | 59.3 | 47.6 | 0.0 | 12.6 |
| [cards](cards.md) | Cards | right | 57.5 | 45.3 | 0.0 | 12.6 |
| [celtic_knot](celtic_knot.md) | Celtic Knot | left | 32.5 | 19.8 | 0.0 | 15.8 |
| [celtic_knot](celtic_knot.md) | Celtic Knot | right | 32.5 | 19.8 | 0.0 | 15.7 |
| [circuit_board](circuit_board.md) | Circuit Board | left | 53.8 | 40.4 | 0.0 | 10.8 |
| [circuit_board](circuit_board.md) | Circuit Board | right | 53.8 | 40.4 | 0.0 | 10.8 |
| [concrete_alley](concrete_alley.md) | Concrete Alley | left | 23.8 | 16.1 | 1.7 | 15.0 |
| [concrete_alley](concrete_alley.md) | Concrete Alley | right | 23.6 | 16.4 | 1.7 | 14.1 |
| [dreadbloon](dreadbloon.md) | Dreadbloon | left | 56.7 | 43.3 | 0.0 | 12.6 |
| [dreadbloon](dreadbloon.md) | Dreadbloon | right | 56.7 | 43.3 | 0.0 | 12.6 |
| [dungeon](dungeon.md) | Dungeon | left | 43.9 | 32.1 | 0.0 | 16.0 |
| [dungeon](dungeon.md) | Dungeon | right | 43.9 | 32.1 | 0.0 | 16.0 |
| [farmyard](farmyard.md) | Farmyard | left | 27.7 | 17.9 | 1.6 | 12.6 |
| [farmyard](farmyard.md) | Farmyard | right | 27.7 | 17.9 | 1.6 | 12.6 |
| [frozen_river](frozen_river.md) | Frozen River | left | 31.8 | 20.1 | 1.3 | 10.8 |
| [frozen_river](frozen_river.md) | Frozen River | right | 33.3 | 21.1 | 1.5 | 10.8 |
| [game](game.md) | A Game | left | 46.2 | 34.0 | 0.0 | 11.7 |
| [game](game.md) | A Game | right | 46.2 | 34.0 | 0.0 | 12.6 |
| [ghostly_coast](ghostly_coast.md) | Ghostly Coast | left | 30.9 | 26.2 | 34.6 | 11.2 |
| [ghostly_coast](ghostly_coast.md) | Ghostly Coast | right | 31.1 | 26.4 | 33.3 | 10.8 |
| [glacier](glacier.md) | Glacier Melt | left | 48.7 | 42.5 | 7.0 | 15.7 |
| [glacier](glacier.md) | Glacier Melt | right | 48.7 | 42.5 | 7.0 | 14.8 |
| [hydro_dam](hydro_dam.md) | Hydro Dam | left | 12.6 | 8.7 | 19.8 | 19.0 |
| [hydro_dam](hydro_dam.md) | Hydro Dam | right | 12.6 | 8.7 | 19.8 | 18.7 |
| [ice_flow](ice_flow.md) | Ice Flow | left | 8.6 | 5.1 | 35.4 | 9.4 |
| [ice_flow](ice_flow.md) | Ice Flow | right | 8.6 | 5.1 | 35.4 | 9.4 |
| [in_ruins](in_ruins.md) | In Ruins | left | 20.2 | 10.2 | 3.1 | 16.0 |
| [in_ruins](in_ruins.md) | In Ruins | right | 20.2 | 10.2 | 3.1 | 16.0 |
| [indoor_pools](indoor_pools.md) | Indoor Pools | left | 37.4 | 24.7 | 8.6 | 10.8 |
| [indoor_pools](indoor_pools.md) | Indoor Pools | right | 38.1 | 25.2 | 8.4 | 10.8 |
| [industrial_zone](industrial_zone.md) | Industrial Zone | left | 54.7 | 43.7 | 1.0 | 12.6 |
| [industrial_zone](industrial_zone.md) | Industrial Zone | right | 54.6 | 43.8 | 1.2 | 12.6 |
| [ink_blot](ink_blot.md) | Ink Blot | left | 35.4 | 27.2 | 3.8 | 12.6 |
| [ink_blot](ink_blot.md) | Ink Blot | right | 35.1 | 26.9 | 4.0 | 12.6 |
| [inlets](inlets.md) | Inlets | left | 17.7 | 11.2 | 9.0 | 8.5 |
| [inlets](inlets.md) | Inlets | right | 17.3 | 11.0 | 8.8 | 9.1 |
| [interchange](interchange.md) | Interchange | left | 40.0 | 30.0 | 0.0 | 13.0 |
| [interchange](interchange.md) | Interchange | right | 40.0 | 30.0 | 0.0 | 13.0 |
| [jungle](jungle.md) | Race Track | left | 25.8 | 14.9 | 4.5 | 12.4 |
| [jungle](jungle.md) | Race Track | right | 26.2 | 15.5 | 4.3 | 14.9 |
| [leaky_pipes](leaky_pipes.md) | Leaky Pipes | left | 45.2 | 34.8 | 5.8 | 13.0 |
| [leaky_pipes](leaky_pipes.md) | Leaky Pipes | right | 45.2 | 34.8 | 5.8 | 13.0 |
| [lily_pads](lily_pads.md) | Lily Pads | left | 23.4 | 14.1 | 4.6 | 13.0 |
| [lily_pads](lily_pads.md) | Lily Pads | right | 23.4 | 14.1 | 4.6 | 13.0 |
| [marsh](marsh.md) | Marsh | left | 27.0 | 17.9 | 6.6 | 13.0 |
| [marsh](marsh.md) | Marsh | right | 27.0 | 17.9 | 6.6 | 13.0 |
| [mayan_temple](mayan_temple.md) | Mayan Temple | left | 32.3 | 20.6 | 5.5 | 13.0 |
| [mayan_temple](mayan_temple.md) | Mayan Temple | right | 32.3 | 20.6 | 5.5 | 13.0 |
| [mine](mine.md) | Mine | left | 44.4 | 31.4 | 0.0 | 9.8 |
| [mine](mine.md) | Mine | right | 44.4 | 31.4 | 0.0 | 9.8 |
| [mondrian](mondrian.md) | Mondrian | left | 39.7 | 26.3 | 0.0 | 12.6 |
| [mondrian](mondrian.md) | Mondrian | right | 39.8 | 26.3 | 0.0 | 0.0 |
| [moon_landing](moon_landing.md) | Moon Landing | left | 43.7 | 33.7 | 0.0 | 12.6 |
| [moon_landing](moon_landing.md) | Moon Landing | right | 43.7 | 33.7 | 0.0 | 12.5 |
| [mountain_pass](mountain_pass.md) | Mountain Pass | left | 16.0 | 9.4 | 0.0 | 14.1 |
| [mountain_pass](mountain_pass.md) | Mountain Pass | right | 16.0 | 9.4 | 0.0 | 14.1 |
| [off_piste](off_piste.md) | Off Piste | left | 34.1 | 22.6 | 3.0 | 12.6 |
| [off_piste](off_piste.md) | Off Piste | right | 34.1 | 22.6 | 3.0 | 12.6 |
| [offside](offside.md) | Offside | left | 64.4 | 53.3 | 0.0 | 12.6 |
| [offside](offside.md) | Offside | right | 64.4 | 53.3 | 0.0 | 11.7 |
| [park](park.md) | Park | left | 47.2 | 33.3 | 2.8 | 10.0 |
| [park](park.md) | Park | right | 47.2 | 33.3 | 2.8 | 8.9 |
| [patch](patch.md) | Patch | left | 28.9 | 15.1 | 0.5 | 12.0 |
| [patch](patch.md) | Patch | right | 28.9 | 15.1 | 0.5 | 12.0 |
| [pinball_wizard](pinball_wizard.md) | Pinball Wizard | left | 36.4 | 23.6 | 0.0 | 15.8 |
| [pinball_wizard](pinball_wizard.md) | Pinball Wizard | right | 36.2 | 23.5 | 0.0 | 15.8 |
| [riverside](riverside.md) | Riverside | left | 28.7 | 19.2 | 7.4 | 15.7 |
| [riverside](riverside.md) | Riverside | right | 29.3 | 19.7 | 7.6 | 14.1 |
| [roadblock](roadblock.md) | Roadblock | left | 51.9 | 41.4 | 0.0 | 11.3 |
| [roadblock](roadblock.md) | Roadblock | right | 52.4 | 41.9 | 0.0 | 9.9 |
| [shallow_river](shallow_river.md) | Shallow River | left | 33.1 | 22.3 | 1.1 | 15.8 |
| [shallow_river](shallow_river.md) | Shallow River | right | 33.1 | 22.3 | 1.1 | 15.8 |
| [shapes](shapes.md) | Shapes | left | 49.2 | 33.6 | 0.0 | 8.0 |
| [shapes](shapes.md) | Shapes | right | 49.2 | 33.6 | 0.0 | 8.0 |
| [shipwreck](shipwreck.md) | Shipwreck | left | 6.7 | 3.5 | 15.0 | 15.5 |
| [shipwreck](shipwreck.md) | Shipwreck | right | 6.6 | 3.5 | 15.0 | 15.0 |
| [shipyard](shipyard.md) | Shipyard | left | 34.0 | 22.2 | 3.0 | 1000000.0 |
| [shipyard](shipyard.md) | Shipyard | right | 34.0 | 22.2 | 3.0 | 1000000.0 |
| [snowfall](snowfall.md) | Snowfall | left | 43.8 | 31.5 | 0.5 | 12.1 |
| [snowfall](snowfall.md) | Snowfall | right | 43.5 | 31.5 | 0.6 | 12.6 |
| [snowy_castle](snowy_castle.md) | Snowy Castle | left | 27.0 | 13.3 | 7.8 | 10.8 |
| [snowy_castle](snowy_castle.md) | Snowy Castle | right | 27.0 | 13.3 | 7.8 | 10.8 |
| [space_station](space_station.md) | Space Station | left | 21.6 | 16.2 | 0.0 | 11.2 |
| [space_station](space_station.md) | Space Station | right | 21.9 | 16.5 | 0.0 | 11.2 |
| [sprinkler](sprinkler.md) | Sprinkler | left | 52.2 | 41.4 | 3.8 | 8.0 |
| [sprinkler](sprinkler.md) | Sprinkler | right | 52.2 | 41.4 | 3.8 | 8.0 |
| [supermonkey](supermonkey.md) | Super Monkey Lane | left | 35.1 | 24.2 | 0.9 | 12.6 |
| [supermonkey](supermonkey.md) | Super Monkey Lane | right | 35.1 | 24.2 | 0.9 | 12.6 |
| [swamp](swamp.md) | Swamp | left | 35.8 | 23.1 | 0.3 | 15.5 |
| [swamp](swamp.md) | Swamp | right | 37.7 | 25.1 | 0.3 | 11.4 |
| [swan_lake](swan_lake.md) | Swan Lake | left | 31.1 | 23.0 | 7.4 | 10.8 |
| [swan_lake](swan_lake.md) | Swan Lake | right | 31.1 | 23.0 | 7.6 | 10.8 |
| [temple](temple.md) | Temple | left | 45.8 | 33.0 | 0.0 | 9.8 |
| [temple](temple.md) | Temple | right | 46.5 | 33.7 | 0.0 | 8.1 |
| [the_rift](the_rift.md) | The Rift | left | 60.6 | 49.2 | 1.7 | 9.2 |
| [the_rift](the_rift.md) | The Rift | right | 60.6 | 49.2 | 1.7 | 9.2 |
| [treasure_hunt](treasure_hunt.md) | Treasure Hunt | left | 10.6 | 5.6 | 10.3 | 11.4 |
| [treasure_hunt](treasure_hunt.md) | Treasure Hunt | right | 10.4 | 5.8 | 10.6 | 12.0 |
| [volcano](volcano.md) | Hot Tub | left | 40.6 | 31.0 | 0.6 | 10.6 |
| [volcano](volcano.md) | Hot Tub | right | 40.6 | 31.0 | 0.6 | 10.8 |
| [vortex](vortex.md) | Vortex | left | 38.4 | 26.7 | 2.0 | 13.9 |
| [vortex](vortex.md) | Vortex | right | 38.4 | 26.7 | 2.0 | 13.0 |
| [water_hazard](water_hazard.md) | Water Hazard | left | 39.6 | 31.7 | 12.6 | 12.4 |
| [water_hazard](water_hazard.md) | Water Hazard | right | 39.6 | 31.7 | 12.6 | 11.7 |
| [wattle_resorts](wattle_resorts.md) | Wattle Resorts | left | 43.7 | 31.3 | 1.3 | 12.6 |
| [wattle_resorts](wattle_resorts.md) | Wattle Resorts | right | 43.4 | 30.9 | 1.3 | 10.8 |
| [wizards_keep](wizards_keep.md) | Wizard's Keep | left | 13.2 | 8.6 | 25.4 | 5.8 |
| [wizards_keep](wizards_keep.md) | Wizard's Keep | right | 13.4 | 8.6 | 25.0 | 5.0 |
| [yellow_brick](yellow_brick.md) | Yellow Brick Road | left | 50.7 | 40.1 | 0.0 | 15.8 |
| [yellow_brick](yellow_brick.md) | Yellow Brick Road | right | 53.1 | 42.6 | 0.0 | 15.8 |
| [ying_yang](ying_yang.md) | Yin Yang | left | 30.6 | 24.7 | 13.2 | 12.1 |
| [ying_yang](ying_yang.md) | Yin Yang | right | 30.9 | 24.7 | 13.3 | 12.2 |
| [zen_garden](zen_garden.md) | Zen Garden | left | 43.1 | 31.9 | 3.3 | 11.7 |
| [zen_garden](zen_garden.md) | Zen Garden | right | 43.1 | 31.9 | 3.3 | 12.6 |

## 8. Using the tool

```
python3 -I tools/decode_mask.py export                         # regenerate research/maps/masks/*.png + index.json
python3 -I tools/decode_mask.py check park left DartMonkey 120 200
# in code: import decode_mask as dm; m = dm.load('park','left'); dm.mask_allows(m, dm.tower_info('DartMonkey'), x, y)
#          dm.overlaps(t_new, (x,y), t_old, (x2,y2))
```
Verification: spot checks of the fast table generator against `mask_allows` passed on every side. Park left: Buccaneer at (215,170) in the pond → allowed; Dart at (208,20) on the track → rejected; Road Spikes at (208,20) → allowed.

## 9. Open questions / UNKNOWN

1. Runtime scale `CGlobalVariables+0x2c` and the side rects passed to `CMap::Load`: the screen↔mask transform must be calibrated empirically.
2. Which side (`_left`/`_right`) the local player gets.
3. UI dead-zone rectangles (`PlacementScreen::AddDeadZone`).
4. Which features add runtime mask modifiers (`CCircleMapMaskModifier`/`CAreaMapMaskModifier`).
5. Rect bounds-test strictness (circle form verified: reject if x+r ≥ right, x−r < left). (Rect-vs-circle overlap: resolved, §4.)
6. Whether `CModifierStack::CalculatePlacementWidth` changes W/H for any upgrade (rect towers only).
7. Mask values `0xA`/`0xE` (path without block bit) let land/water towers sit on those path pixels per the rule. Intent UNKNOWN.
