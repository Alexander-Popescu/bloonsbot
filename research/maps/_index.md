# Maps index: Bloons TD Battles (Steam/macOS 6.24)

One row per `LevelDefinitions/<map>/` directory (66 directories, two sides each). Per-map details, waypoints and mask thumbnails are in `research/maps/<map>.md`; the file formats are in `_schema.md`.

## Conventions and how they were determined

* **Coordinates**: each side (`_left` = player 1 / left half, `_right` = opponent / right half) has its own frame of **240 × 320 map px**, origin top-left, x to the right, y downward. Evidence: every `.mask` header is `240, 320`. Path polylines land on mask path pixels (bit 1) in **97.9%** of on-screen samples (all maps, both sides). Path spawn/exit points lie just outside 0…240 / 0…320 (e.g. Park left starts at (208,−47)). The right side is drawn in its own frame, usually a mirror of the left (x→240−x).
* **Path length** = Σ Euclidean polyline lengths of the nodes on the route + straight-line gaps between linked nodes. These lengths equal the engine's route lengths (`bloonsim/engine/paths.py` `side_routes(...)[start node].length`) within 0.05 px on all 272 routes of the 66 maps.
* **Red travel time** `t = L / v` s with **v = 47.25 px/s**, the verified engine speed of a Red (ROADMAP H9; the column was `L / 70` until 2026-10-21, 48% too fast). Derivation, `bloonsim/engine/bloons.py` `bloon_speed` = `CBloon::GetBloonSpeed` @0x1001729ea in float32: `v = base × (SpeedMultiplier + max(1, 1 + (r − 31) × 0.2) × 0.05)`, where `base` = the file `BaseSpeed` 70 × f32(9/14) = **45** (`CBloonFactory::Create` @0x100082bb3 reads BaseSpeed with the scale 0x3f249249; `bloonsim/data/units.py` `scale_bloon_speed`, `bloonsim/data/bloons.py` `parse_bloon`), `SpeedMultiplier` = 1 (`BloonDefinitions/Red.bloon`), and the rules `DifficultyBloonSpeedRound` 31, `DifficultyBloonSpeedIncreasePerRound` 0.2, `SpeedModifier` 0.05 (`gd.rules`, Assault + Boosts Only). For round index r ≤ 31: v = 45 × (1 + 0.05) = 47.25 px/s (verified, `[verify1]`: a fresh Sandbox Red moves 45 × 1.05 / 60 = 0.7875 px in its first tick; the real-trace diffs in `docs/simulator/CONFORMANCE.md` compare bloon distances every tick at this speed). Units are map px per second; the late factor `late_speed_factor` is 1 up to round 102. The engine moves a bloon `v / 60` px per tick, so it needs ⌈L / (v/60)⌉ ticks, at most 1/60 s more than `L / v`. After round 31 the ramp adds 0.01 × 45 = 0.45 px/s per round (round 40: 51.3 px/s). Times include the off-screen lead-in/out; the per-map files also give on-screen length. Regenerated from the engine's numbers (`t = side_routes length / (bloon_speed("Red", 1) × late_speed_factor(1))`, 2 decimals per map, 1 decimal here).
* **Other bloons**: multiply the red time by 47.25 / v(bloon), with v = 45 × (SpeedMultiplier + 0.05) for r ≤ 31: Blue 65.25 (×0.724), Green / Black / Zebra 83.25 (×0.568), Yellow 146.25 (×0.323), Pink 159.75 (×0.296), White 92.25 (×0.512), Lead 56.25 (×0.84), Rainbow 101.25 (×0.467), Ceramic 114.75 (×0.412), MOAB 47.25 (×1), BFB 13.5 (×3.5), ZOMG 10.35 (×4.565). Example, Park's 1046 px sent route: Red / MOAB 22.1 s, BFB 77.5 s, ZOMG 101.1 s. (The 26 / 87 / 113 s quoted for Park in `docs/decision/DESIGN.md` §1 are the fork horizon tails, crossing × 1.1 + 2 s, `bloonsim/analysis/coverage.py` `rush_tail_s`, not travel times.)
* **Natural vs sent route**: `.map BloonSendPath` = node index where *sent* bloons spawn (confirmed as a node index: Interchange 9 and Shapes 6 are node indices, Off Piste's send node 0 is not even spawn-flagged). Natural bloons spawn from "registered spawn nodes" (node `Flags & 1`, editor label *"Spawn Bloons – Allows bloons to spawn from the start of this node"*). When a `.map` has a `Modifiers: [{type: pattern}]` entry, `CPatternedPathModifier` picks natural spawn nodes. Its indices are read here as indices into the spawn-flagged node list; that is the only reading valid for Shapes, where node 1 is not a spawn node, and it is identical to the node-index reading on the other 3 maps. **Without a pattern, natural bloons are assumed to use the first spawn-flagged node** (UNKNOWN; supporting evidence: Super Monkey Lane needs a pattern `[[1,0]]` to use both of its spawn nodes).
* **Water**: mask bit 2. It agrees with the `tracklist.json` water flag on every map; see the correlation table below. `.map HasWater` is usually present only on the `_left` file.
* **Line-of-sight blockers**: **none defined anywhere in the level data**. `.map`, `.path`, `.mask` and `.props` have no LOS field. The props are sprites only, and a binary string search for `LineOfSight|Obstruct|Blocker|BlockSight|SightBlock` found nothing. The "Obstacles" column therefore reports placement-blocked land (mask bit 0 without path/water), which includes the path margins.
* **Multiplayer/arena availability**: the map files contain **no availability flag**. The only map-pool data is `tracklist.json` (66 entries, all of which have a directory; the column is "Listed") and the per-mode lists in `GameModeDefinitions/Modes/*Maps.mode` (WaterMaps→Wetlands ruleset, NoWaterMaps→Drylands, ChocolateBoxMaps, SpringMeadowsMaps), `Tutorial.mode` (park) and `NewPlayerGame.mode` (patch). `Default.mode`/`ClassicRules.mode`/`Arena.mode` set no `SelectableTrackList` (Default's is `[]`). The actual ClassicRules/Arena map rotation is therefore UNKNOWN (likely server-side room data, `CRoomDataList`).

## Table

Lengths: left side (right side shown after `/` when it differs by > 1 px). `Nat.` = natural route(s), `Sent` = BloonSendPath route. `Land%`/`Water%` = placeable share of the side for land / water towers (left side; footprint not applied).

| Internal | Display | Listed | Nat. routes | Nat. length (px) | Nat. red time (s) | Sent length (px) | Sent red time (s) | Water | Obstacles (blocked land %) | Land% | Water% | Map-specific rules | Mode lists | Symmetry R vs L |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| [airfield](airfield.md) | Area 52 | yes | 1 | 883.9 | 18.7 | 910.4 | 19.3 | yes | 13.9 | 79 | 1.8 | sends on node 1 | Water | mirror L-R (x→240−x) (100%) |
| [baggage_claim](baggage_claim.md) | Baggage Claim | yes | 1 | 657.7 | 13.9 | 657.7 | 13.9 | yes | 14.7 | 72.7 | 9.4 | sends share natural path | Water | mirror L-R (x→240−x) (100%) |
| [battle_park](battle_park.md) | Battle Park | yes | 1 | 1395.4 / 1388 | 29.5 / 29.4 | 1241.4 / 1236 | 26.3 / 26.2 | yes | 20.9 | 67.1 | 4 | sends on node 1 | Water, ChocolateBox | mirror L-R (x→240−x) (90.3%) |
| [battle_river](battle_river.md) | Battle River | yes | 2 | 1213.6/1183.2 / 1219.3/1181.5 | 25.7/25 / 25.8/25 | 1167.7 | 24.7 | yes | 6.2 | 60 | 12.2 | sends on node 2; pattern spawn nodes [[0, 1]] | Water, ChocolateBox | mirror L-R (x→240−x) (80.1%) |
| [battle_sands](battle_sands.md) | Battle Sands | yes | 1 | 833.1 | 17.6 | 833.1 / 834.1 | 17.6 / 17.7 | yes | 11.3 | 79.2 | 5.8 | sends on node 1 | Water | mirror L-R (x→240−x) (95.9%) |
| [blastapopoulos](blastapopoulos.md) | Blastapopoulos | yes | 1 | 998.8 | 21.1 | 974.4 | 20.6 | yes | 28.8 | 62.2 | 3.5 | sends on node 1 | — | mirror L-R (x→240−x) (98.5%) |
| [bloon_circles](bloon_circles.md) | Bloon Circles | yes | 1 | 1633.9 | 34.6 | 1633.9 | 34.6 | yes | 16 | 74.8 | 3.2 | sends share natural path; PathPointDistanceFromEnd=62 | Water | mirror L-R (x→240−x) (98.4%) |
| [bloonarius](bloonarius.md) | Bloonarius | yes | 1 | 1132 | 24 | 1137.3 | 24.1 | yes | 6.2 | 73.1 | 13.8 | sends on node 1 | — | identical (100%) |
| [bottomless_pit](bottomless_pit.md) | Bottomless Pit | yes | 1 | 1154.6 | 24.4 | 1151.6 | 24.4 | yes | 22.6 | 66.3 | 5.9 | sends on node 1 | Water | mirror L-R (x→240−x) (100%) |
| [cards](cards.md) | Cards | yes | 1 | 753 / 784.7 | 15.9 / 16.6 | 775.6 / 833.3 | 16.4 / 17.6 | no | 10.5 | 85.3 | 0 | sends on node 1 | NoWater | rotate 180° (80.2%) |
| [celtic_knot](celtic_knot.md) | Celtic Knot | yes | 1 | 826.9 | 17.5 | 829.3 | 17.6 | no | 28.7 | 63.7 | 0 | sends on node 1 | NoWater | mirror L-R (x→240−x) (95.1%) |
| [circuit_board](circuit_board.md) | Circuit Board | yes | 1 | 967.3 | 20.5 | 967.3 | 20.5 | no | 10.7 | 84.9 | 0 | sends share natural path | NoWater | mirror L-R (x→240−x) (100%) |
| [concrete_alley](concrete_alley.md) | Concrete Alley | yes | 1 | 1052 / 1040.5 | 22.3 / 22 | 1053 / 1040.5 | 22.3 / 22 | yes | 43.7 | 46.9 | 4.4 | sends on node 1 | — | mirror L-R (x→240−x) (90.6%) |
| [dreadbloon](dreadbloon.md) | Dreadbloon | yes | 1 | 949.8 | 20.1 | 949.8 | 20.1 | no | 11.2 | 84.5 | 0 | sends share natural path | — | identical (100%) |
| [dungeon](dungeon.md) | Dungeon | yes | 1 | 1045.8 | 22.1 | 1045.8 | 22.1 | no | 21.1 | 73.9 | 0 | sends on node 1 | NoWater | mirror L-R (x→240−x) (100%) |
| [farmyard](farmyard.md) | Farmyard | yes | 1 | 1060.7 | 22.4 | 1060.8 | 22.5 | yes | 34 | 57 | 3.7 | sends on node 1; PathPointDistanceFromEnd=48; SentPathPointDistanceFromEnd=57 | Water | mirror L-R (x→240−x) (100%) |
| [frozen_river](frozen_river.md) | Frozen River | yes | 1 | 696.7 | 14.7 | 988.7 | 20.9 | yes | 24.7 | 63.8 | 6.2 | sends on node 1; Effects Snowfall | Water | mirror L-R (x→240−x) (93.9%) |
| [game](game.md) | A Game | yes | 1 | 795.1 | 16.8 | 1017.1 | 21.5 | no | 16.4 | 76.9 | 0 | sends on node 1 | NoWater | mirror L-R (x→240−x) (97.3%) |
| [ghostly_coast](ghostly_coast.md) | Ghostly Coast | yes | 1 | 593.8 / 595.6 | 12.6 / 12.6 | 593.8 / 595.6 | 12.6 / 12.6 | yes | 5.7 | 43.1 | 47.8 | sends share natural path; PathPointDistanceFromEnd=34; SentPathPointDistanceFromEnd=34 | Water | rotate 180° (91.8%) |
| [glacier](glacier.md) | Glacier Melt | yes | 1 | 594.6 | 12.6 | 601.8 | 12.7 | yes | 11.1 | 63.9 | 18.9 | sends on node 1; Effects Snowfall | Water | mirror L-R (x→240−x) (98.2%) |
| [hydro_dam](hydro_dam.md) | Hydro Dam | yes | 1 | 712.3 | 15.1 | 712.3 | 15.1 | yes | 19.1 | 24.2 | 43.6 | sends share natural path; links 1×1, 3×1 (incl. underground/tunnel-type flag 3) | Water | mirror L-R (x→240−x) (98.9%) |
| [ice_flow](ice_flow.md) | Ice Flow | yes | 1 | 808.9 | 17.1 | 810.4 | 17.2 | yes | 0.1 | 20.7 | 70.1 | sends on node 1; Effects Snowfall | Water | rotate 180° (100%) |
| [in_ruins](in_ruins.md) | In Ruins | yes | 1 | 1055.4 | 22.3 | 1055.4 | 22.3 | yes | 41.3 | 47 | 6.6 | sends on node 1 | Water | mirror L-R (x→240−x) (100%) |
| [indoor_pools](indoor_pools.md) | Indoor Pools | yes | 2 | 420.5/428.6 | 8.9/9.1 | 549.7 | 11.6 | yes | 9.7 | 70.6 | 13.6 | sends on node 0; pattern spawn nodes [[1, 2]]; PathPointDistanceFromEnd=64; SentPathPointDistanceFromEnd=64 | Water | mirror T-B (y→320−y) (84.5%) |
| [industrial_zone](industrial_zone.md) | Industrial Zone | yes | 1 | 641 | 13.6 | 550.1 | 11.6 | yes | 11.2 | 80.5 | 4 | sends on node 1 | Water | mirror L-R (x→240−x) (96.8%) |
| [ink_blot](ink_blot.md) | Ink Blot | yes | 1 | 887.7 / 890.5 | 18.8 / 18.8 | 545.6 / 549.3 | 11.5 / 11.6 | yes | 12.4 | 63 | 17.3 | sends on node 1 | Water | mirror L-R (x→240−x) (94%) |
| [inlets](inlets.md) | Inlets | yes | 1 | 906 / 900.1 | 19.2 / 19.1 | 906 / 900.1 | 19.2 / 19.1 | yes | 39.7 | 35 | 19.9 | sends share natural path | Water | mirror L-R (x→240−x) (91.7%) |
| [interchange](interchange.md) | Interchange | yes | 1 | 972.1 | 20.6 | 972.1 | 20.6 | no | 26.2 | 65.3 | 0 | sends on node 9; links 1×8, 3×8 (incl. underground/tunnel-type flag 3); PathPointDistanceFromEnd=26; SentPathPointDistanceFromEnd=45 | — | identical (99.4%) |
| [jungle](jungle.md) | Race Track | yes | 1 | 1155.4 / 1142.6 | 24.5 / 24.2 | 1156.3 / 1141.8 | 24.5 / 24.2 | yes | 27.8 | 57.2 | 9.4 | sends on node 1 | Water | rotate 180° (86.2%) |
| [leaky_pipes](leaky_pipes.md) | Leaky Pipes | yes | 1 | 606 | 12.8 | 503.5 | 10.7 | yes | 14.3 | 68.8 | 12.8 | sends on node 1 | Water | mirror L-R (x→240−x) (100%) |
| [lily_pads](lily_pads.md) | Lily Pads | yes | 1 | 924.5 | 19.6 | 927.1 / 930.6 | 19.6 / 19.7 | yes | 15.6 | 48.6 | 19.3 | sends on node 1 | Water | mirror L-R (x→240−x) (100%) |
| [marsh](marsh.md) | Marsh | yes | 1 | 1095.5 | 23.2 | 1095.5 | 23.2 | yes | 15.9 | 49.7 | 28.3 | sends share natural path | Water | mirror L-R (x→240−x) (100%) |
| [mayan_temple](mayan_temple.md) | Mayan Temple | yes | 1 | 806.8 | 17.1 | 1145.1 | 24.2 | yes | 16.1 | 65.6 | 12.4 | sends on node 1; PathPointDistanceFromEnd=50; SentPathPointDistanceFromEnd=60 | Water | mirror L-R (x→240−x) (100%) |
| [mine](mine.md) | Mine | yes | 1 | 1581.5 | 33.5 | 1497.8 | 31.7 | no | 6.3 | 78.4 | 0 | sends on node 1; links 1×7, 3×5 (incl. underground/tunnel-type flag 3) | NoWater | rotate 180° (100%) |
| [mondrian](mondrian.md) | Mondrian | yes | 1 | 1287.5 | 27.2 | 1285 / 1284 | 27.2 / 27.2 | no | 18.2 | 74.1 | 0 | sends on node 1; PathPointDistanceFromEnd=70; SentPathPointDistanceFromEnd=70 | NoWater | mirror L-R (x→240−x) (93.6%) |
| [moon_landing](moon_landing.md) | Moon Landing | yes | 1 | 1029.3 | 21.8 | 1024.3 | 21.7 | no | 25.2 | 70.5 | 0 | sends on node 1 | NoWater | mirror L-R (x→240−x) (98.4%) |
| [mountain_pass](mountain_pass.md) | Mountain Pass | yes | 1 | 523 / 521.7 | 11.1 / 11 | 500.5 / 490.9 | 10.6 / 10.4 | no | 59.5 | 37.1 | 0 | sends on node 1 | — | mirror L-R (x→240−x) (100%) |
| [off_piste](off_piste.md) | Off Piste | yes | 1 | 454.4 | 9.6 | 925.5 | 19.6 | yes | 21.3 | 66.8 | 5.8 | sends on node 0; Effects Snowfall | Water | mirror L-R (x→240−x) (100%) |
| [offside](offside.md) | Offside | yes | 1 | 816.8 | 17.3 | 816.5 | 17.3 | no | 8.8 | 87.7 | 0 | sends on node 1 | NoWater | mirror L-R (x→240−x) (98.6%) |
| [park](park.md) | Park | yes | 1 | 1044.7 | 22.1 | 1046 | 22.1 | yes | 11.7 | 77.6 | 5.9 | sends on node 1 | Water, SpringMeadows, Tutorial | rotate 180° (97.9%) |
| [patch](patch.md) | Patch | yes | 1 | 1171.8 | 24.8 | 946.3 | 20 | yes | 29.5 | 62.7 | 1.8 | sends on node 1; links 1×2 | Water, NewPlayerGame | rotate 180° (100%) |
| [pinball_wizard](pinball_wizard.md) | Pinball Wizard | yes | 1 | 949.7 | 20.1 | 789.8 | 16.7 | no | 25 | 67.3 | 0 | sends on node 1 | NoWater | mirror L-R (x→240−x) (94.8%) |
| [riverside](riverside.md) | Riverside | yes | 1 | 1003.9 / 996.1 | 21.2 / 21.1 | 1004.4 / 997.8 | 21.3 / 21.1 | yes | 27.8 | 51 | 16.2 | sends on node 1 | Water | mirror L-R (x→240−x) (93.9%) |
| [roadblock](roadblock.md) | Roadblock | yes | 1 | 957 / 951.2 | 20.3 / 20.1 | 957 / 951.2 | 20.3 / 20.1 | no | 19.3 | 76.1 | 0 | sends share natural path | — | rotate 180° (89.3%) |
| [shallow_river](shallow_river.md) | Shallow River | yes | 1 | 703 | 14.9 | 887.8 | 18.8 | yes | 30.5 | 59 | 3.9 | sends on node 1 | Water | mirror L-R (x→240−x) (100%) |
| [shapes](shapes.md) | Shapes | yes | 2 | 1389.7/1389.2 | 29.4/29.4 | 791.9 | 16.8 | no | 5.3 | 87.8 | 0 | sends on node 6; pattern spawn nodes [[0, 3]]; links 1×3, 3×3 (incl. underground/tunnel-type flag 3) | — | mirror L-R (x→240−x) (100%) |
| [shipwreck](shipwreck.md) | Shipwreck | yes | 1 | 978.6 | 20.7 | 983.2 | 20.8 | yes | 24.3 | 18.1 | 51.6 | sends on node 1 | Water | mirror L-R (x→240−x) (98.5%) |
| [shipyard](shipyard.md) | Shipyard | yes | 1 | 602.2 | 12.7 | 601.2 | 12.7 | yes | 29.8 | 64.1 | 6.1 | sends on node 1 | Water | mirror L-R (x→240−x) (100%) |
| [snowfall](snowfall.md) | Snowfall | yes | 1 | 969.7 / 961.4 | 20.5 / 20.3 | 968.3 / 963.5 | 20.5 / 20.4 | yes | 18.8 | 74.5 | 2.1 | sends on node 1; Effects Snowfall | Water | rotate 180° (85.9%) |
| [snowy_castle](snowy_castle.md) | Snowy Castle | yes | 1 | 871.3 / 894 | 18.4 / 18.9 | 871.3 / 894 | 18.4 / 18.9 | yes | 7.7 | 60.2 | 25.7 | sends share natural path; Effects Snowfall | Water | mirror L-R (x→240−x) (100%) |
| [space_station](space_station.md) | Space Station | yes | 1 | 699 / 691.8 | 14.8 / 14.6 | 700 / 691.7 | 14.8 / 14.6 | no | 61.8 | 34.9 | 0 | sends on node 1 | — | rotate 180° (97%) |
| [sprinkler](sprinkler.md) | Sprinkler | yes | 1 | 825 | 17.5 | 825 | 17.5 | yes | 10.3 | 76.6 | 9.2 | sends share natural path | Water | mirror L-R (x→240−x) (100%) |
| [supermonkey](supermonkey.md) | Super Monkey Lane | yes | 2 | 757/707.7 | 16/15 | 757 | 16 | yes | 25.8 | 62.8 | 6.6 | sends on node 0; pattern spawn nodes [[1, 0]] | — | identical (100%) |
| [swamp](swamp.md) | Swamp | yes | 1 | 1064.3 / 1048.2 | 22.5 / 22.2 | 1064.3 / 1048.2 | 22.5 / 22.2 | yes | 24.9 | 67.1 | 2.9 | sends share natural path | Water | rotate 180° (92.6%) |
| [swan_lake](swan_lake.md) | Swan Lake | yes | 1 | 789.1 / 793.7 | 16.7 / 16.8 | 789.4 / 796.1 | 16.7 / 16.8 | yes | 14.2 | 60.3 | 20.4 | sends on node 1 | — | mirror L-R (x→240−x) (98.9%) |
| [temple](temple.md) | Temple | yes | 1 | 871 / 862.1 | 18.4 / 18.2 | 719 / 713.1 | 15.2 / 15.1 | no | 16.6 | 77.7 | 0 | sends on node 1 | NoWater, SpringMeadows | mirror L-R (x→240−x) (91.9%) |
| [the_rift](the_rift.md) | The Rift | yes | 1 | 723.4 | 15.3 | 723.4 | 15.3 | yes | 5.7 | 86.8 | 4.2 | sends share natural path | Water | mirror L-R (x→240−x) (100%) |
| [treasure_hunt](treasure_hunt.md) | Treasure Hunt | yes | 1 | 1057.9 / 1055.8 | 22.4 / 22.3 | 1059.2 / 1060.9 | 22.4 / 22.5 | yes | 10.4 | 28.5 | 44.9 | sends on node 1 | Water | mirror L-R (x→240−x) (88.4%) |
| [volcano](volcano.md) | Hot Tub | yes | 1 | 911.1 | 19.3 | 796.6 | 16.9 | yes | 28.9 | 63.6 | 2 | sends on node 1 | — | mirror L-R (x→240−x) (98.4%) |
| [vortex](vortex.md) | Vortex | yes | 1 | 1400.4 | 29.6 | 1402.7 | 29.7 | yes | 20.1 | 67 | 5.3 | sends on node 1; Effects Rainfall | — | mirror L-R (x→240−x) (98.3%) |
| [water_hazard](water_hazard.md) | Water Hazard | yes | 1 | 1008.6 | 21.3 | 1006.6 | 21.3 | yes | 10.1 | 56.3 | 27.1 | sends on node 1 | Water, SpringMeadows | mirror L-R (x→240−x) (98%) |
| [wattle_resorts](wattle_resorts.md) | Wattle Resorts | yes | 1 | 817.3 / 818.8 | 17.3 / 17.3 | 817.3 / 818.8 | 17.3 / 17.3 | yes | 19 | 73.4 | 3.7 | sends share natural path | Water | rotate 180° (95.6%) |
| [wizards_keep](wizards_keep.md) | Wizard's Keep | yes | 1 | 747.9 / 744.6 | 15.8 / 15.8 | 747.9 / 744.6 | 15.8 / 15.8 | yes | 18 | 31.8 | 46.5 | sends share natural path | Water | mirror L-R (x→240−x) (94.6%) |
| [yellow_brick](yellow_brick.md) | Yellow Brick Road | yes | 1 | 755.1 / 766 | 16 / 16.2 | 755.1 / 766 | 16 / 16.2 | no | 20.5 | 76 | 0 | sends on node 1 | NoWater, ChocolateBox | mirror L-R (x→240−x) (91.6%) |
| [ying_yang](ying_yang.md) | Yin Yang | yes | 1 | 1028.6 / 1038.8 | 21.8 / 22 | 1029.9 / 1038.8 | 21.8 / 22 | yes | 13 | 50.4 | 30.6 | sends on node 1 | Water | rotate 180° (67.5%) |
| [zen_garden](zen_garden.md) | Zen Garden | yes | 1 | 592.8 | 12.5 | 560.9 | 11.9 | yes | 12.3 | 72.8 | 10.1 | sends on node 1 | Water | mirror L-R (x→240−x) (98.5%) |

## Water flag correlation

| Map | tracklist water | left .map HasWater | right .map HasWater | mask water px L | mask water px R | consistent? |
|---|---|---|---|---|---|---|
| airfield | True | True | None | 1397 | 1397 | yes |
| baggage_claim | True | True | True | 7229 | 7229 | yes |
| battle_park | True | True | None | 3043 | 3011 | yes |
| battle_river | True | True | None | 25902 | 26665 | yes |
| battle_sands | True | True | None | 4436 | 3474 | yes |
| blastapopoulos | True | True | None | 2858 | 2858 | yes |
| bloon_circles | True | True | None | 2937 | 2937 | yes |
| bloonarius | True | True | None | 11464 | 11464 | yes |
| bottomless_pit | True | True | True | 4551 | 4551 | yes |
| cards | False | False | None | 0 | 0 | yes |
| celtic_knot | False | False | None | 0 | 0 | yes |
| circuit_board | False | False | False | 0 | 0 | yes |
| concrete_alley | True | True | None | 3375 | 3416 | yes |
| dreadbloon | False | False | None | 0 | 0 | yes |
| dungeon | False | False | None | 0 | 0 | yes |
| farmyard | True | True | True | 2866 | 2866 | yes |
| frozen_river | True | True | True | 4746 | 4632 | yes |
| game | False | False | None | 0 | 0 | yes |
| ghostly_coast | True | True | None | 37115 | 36041 | yes |
| glacier | True | True | True | 15289 | 15289 | yes |
| hydro_dam | True | True | None | 43519 | 43519 | yes |
| ice_flow | True | True | None | 60858 | 60858 | yes |
| in_ruins | True | True | None | 5096 | 5096 | yes |
| indoor_pools | True | True | None | 10414 | 10225 | yes |
| industrial_zone | True | True | True | 3129 | 3459 | yes |
| ink_blot | True | True | None | 14352 | 14461 | yes |
| inlets | True | True | None | 15971 | 16052 | yes |
| interchange | False | False | None | 0 | 0 | yes |
| jungle | True | True | None | 7216 | 7127 | yes |
| leaky_pipes | True | True | True | 9904 | 9904 | yes |
| lily_pads | True | True | True | 26975 | 26975 | yes |
| marsh | True | True | None | 22422 | 22422 | yes |
| mayan_temple | True | True | True | 9503 | 9503 | yes |
| mine | False | False | None | 0 | 0 | yes |
| mondrian | False | False | None | 0 | 0 | yes |
| moon_landing | False | False | False | 0 | 0 | yes |
| mountain_pass | False | False | None | 0 | 0 | yes |
| off_piste | True | True | True | 4467 | 4467 | yes |
| offside | False | False | None | 0 | 0 | yes |
| park | True | True | None | 4551 | 4551 | yes |
| patch | True | True | None | 1412 | 1412 | yes |
| pinball_wizard | False | False | False | 0 | 0 | yes |
| riverside | True | True | None | 13181 | 12923 | yes |
| roadblock | False | False | None | 0 | 0 | yes |
| shallow_river | True | True | None | 3272 | 3272 | yes |
| shapes | False | False | None | 0 | 0 | yes |
| shipwreck | True | True | True | 40127 | 40160 | yes |
| shipyard | True | True | True | 4698 | 4698 | yes |
| snowfall | True | True | True | 1617 | 1634 | yes |
| snowy_castle | True | True | None | 21508 | 21508 | yes |
| space_station | False | False | None | 0 | 0 | yes |
| sprinkler | True | True | True | 7418 | 7418 | yes |
| supermonkey | True | True | True | 5376 | 5376 | yes |
| swamp | True | True | None | 2209 | 2183 | yes |
| swan_lake | True | True | None | 16660 | 16660 | yes |
| temple | False | False | None | 0 | 0 | yes |
| the_rift | True | True | True | 3210 | 3210 | yes |
| treasure_hunt | True | True | True | 45460 | 45612 | yes |
| volcano | True | True | None | 1556 | 1556 | yes |
| vortex | True | True | None | 5078 | 5078 | yes |
| water_hazard | True | True | True | 22138 | 22138 | yes |
| wattle_resorts | True | True | True | 2861 | 2857 | yes |
| wizards_keep | True | True | None | 35941 | 35678 | yes |
| yellow_brick | False | False | False | 0 | 0 | yes |
| ying_yang | True | True | None | 24475 | 24053 | yes |
| zen_garden | True | True | None | 7783 | 7783 | yes |

## Data-consistency notes

* Directories not in tracklist.json: none. tracklist entries without a directory: none.
* Mode track lists naming non-existent maps: ['circles'] (WaterMaps lists `circles`; the directory is `bloon_circles`).
* Link flag values observed: {3: 34, 1: 42}. Every node entered through a Flags=3 link is a 2-point straight segment: [2] points. This fits the editor's link option *"Move Underground – Bloons move underground when they travel over this link"* (tunnels/bridges in Mine, Interchange, Hydro Dam, Shapes). The other editor link option is *"Teleport – Bloons teleport to the next node"*. The exact bit→option mapping is UNKNOWN (hypothesis: bit1 = underground, bit0 = connect/teleport).

## Open questions

1. Which spawn node natural bloons use when a map has several spawn-flagged nodes and no pattern modifier (assumed: the first).
2. Exact semantics of `Modifiers.pattern` (outer array = per-round steps advanced in `CPatternedPathModifier::OnRoundEnd`; inner array = nodes alternated per spawned bloon. This is inferred from the PathManager observing `CRoundSetEvent`/`CBloonSpawnedEvent`), and whether indices are spawn-list or node indices.
3. Link flag bit meanings (underground vs teleport), and whether bloons traverse link gaps (counted in the lengths above) or jump across them.
4. `PathPointDistanceFromEnd` / `SentPathPointDistanceFromEnd` (read in `TrackList.cpp` from `_left.map`): purpose UNKNOWN; possibly a UI progress marker or the point where bloons count as leaked.
5. `Effects` (Snowfall/Rainfall) are assumed to be visual only.
6. Map pool for Boosts Only arena matchmaking: not in local data.
7. Tower footprint vs mask: how the game tests placement against the mask (centre pixel vs radius) belongs to the tower research. Placeable % here is raw pixel share.
8. bit3 (value 8) of the mask: set on every non-zero pixel. It is probably the painted/alpha flag from `CMapMask::SetDataFromRGBAImage`; no gameplay meaning found.
9. Mask values 0xa (path without block bit) and 0xe (water+path without block bit) appear on a few maps (Bloon Circles, Mine, Mondrian, Shapes, Inlets, Wizard's Keep, Sprinkler, Super Monkey Lane, Swan Lake). By the verified rule in `placement.md`, land towers may cover 0xa and water towers 0xe (only bit0 blocks). It is UNKNOWN whether this is intended (e.g. tunnels/bridges) or painting noise.
