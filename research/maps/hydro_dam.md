# Hydro Dam (`hydro_dam`)

Source files: `game_data/Assets/JSON/LevelDefinitions/hydro_dam/hydro_dam_{left,right}.{map,path,mask,props}`, plus animation files: `dam_bg_water.json`, `dam_intake_pipe.json`, `dam_large_island_ripple.json`, `dam_large_ripple_01.json`, `dam_large_ripple_02.json`, `dam_large_ripple_03.json`, `dam_large_ripples.json`, `dam_outflow_ripples.json`, `dam_small_island_ripple.json`, `dam_upwelling_plume_01.json`, `dam_upwelling_plume_02.json`, `dam_upwelling_plume_03.json`, `dam_upwelling_plume_04.json`, `dam_upwelling_plume_05.json`, `dam_upwelling_plume_06.json`, `dam_upwelling_ripples_01.json`, `dam_upwelling_ripples_02.json`, `dam_upwelling_ripples_03.json`, `dam_upwelling_ripples_04.json`. Coordinates are per-side map pixels: origin top-left, x right (0–240), y down (0–320). See `_schema.md`.

## Metadata

| Field | Left | Right |
|---|---|---|
| .map `BloonSendPath` | 0 | 0 |
| .map `HasWater` | true | "(absent)" |
| .map `Music` | "main.mp3" | "main.mp3" |

tracklist.json row: `[0, "hydro_dam", "Hydro Dam", 0, 0, true]` → display name **Hydro Dam**, water flag (6th field, read as "track water state") = **True**. Fields 1, 4, 5 are 0 for every track (meaning UNKNOWN).

Mode map lists containing this map: WaterMaps (ruleset Wetlands).

## Paths

### Left side

| Node | Flags | Spawn? | Points | Start | End | Length | On-screen length |
|---|---|---|---|---|---|---|---|
| 0 | 1 | yes | 12 | (-65,237) | (203,33) | 379.3 | 314.3 |
| 1 | 0 | no | 2 | (203,33) | (204,102) | 69 | 69 |
| 2 | 0 | no | 2 | (204,126) | (204,366) | 240 | 194 |

Links (Start node end-point → End node start-point):

| Start | End | Flags | Gap length | End node points |
|---|---|---|---|---|
| 0 | 1 | 3 | 0 | 2 |
| 1 | 2 | 1 | 24 | 2 |

Spawn-flagged nodes: [0]. BloonSendPath = 0. Natural spawn: no pattern modifier → assumed first spawn-flagged node (UNKNOWN, see _index.md).

| Role | Route (nodes) | Path length | Link gaps | Total | On-screen | Red time (s) = total/47.25 | Spawn point | Exit point |
|---|---|---|---|---|---|---|---|---|
| natural | 0→1→2 | 688.3 | 24 | 712.3 | 601.3 | 15.08 | (-65,237) | (204,366) |
| sent | 0→1→2 | 688.3 | 24 | 712.3 | 601.3 | 15.08 | (-65,237) | (204,366) |

Path/mask agreement: 262/295 on-screen samples along the node polylines (every ~2 px) land on mask pixels with bit 1 (path) set (88.8%).

### Right side

| Node | Flags | Spawn? | Points | Start | End | Length | On-screen length |
|---|---|---|---|---|---|---|---|
| 0 | 1 | yes | 12 | (305,237) | (37,33) | 379.3 | 314.3 |
| 1 | 0 | no | 2 | (37,33) | (36,102) | 69 | 69 |
| 2 | 0 | no | 2 | (36,126) | (36,366) | 240 | 194 |

Links (Start node end-point → End node start-point):

| Start | End | Flags | Gap length | End node points |
|---|---|---|---|---|
| 0 | 1 | 3 | 0 | 2 |
| 1 | 2 | 1 | 24 | 2 |

Spawn-flagged nodes: [0]. BloonSendPath = 0. Natural spawn: no pattern modifier → assumed first spawn-flagged node (UNKNOWN, see _index.md).

| Role | Route (nodes) | Path length | Link gaps | Total | On-screen | Red time (s) = total/47.25 | Spawn point | Exit point |
|---|---|---|---|---|---|---|---|---|
| natural | 0→1→2 | 688.3 | 24 | 712.3 | 601.3 | 15.08 | (305,237) | (36,366) |
| sent | 0→1→2 | 688.3 | 24 | 712.3 | 601.3 | 15.08 | (305,237) | (36,366) |

Path/mask agreement: 260/295 on-screen samples along the node polylines (every ~2 px) land on mask pixels with bit 1 (path) set (88.1%).

## Symmetry (right side vs left side)

* Path node 0: mirror L-R (x→240−x), max point deviation 0
* Path node 1: mirror L-R (x→240−x), max point deviation 0
* Path node 2: mirror L-R (x→240−x), max point deviation 0
* Mask pixel agreement: identical 23.4%, mirror L-R (x→240−x) 98.9%, mirror T-B (y→320−y) 32.6%, rotate 180° 35.7% → best: **mirror L-R (x→240−x)**.

## Placement / water zones (from .mask)

Bit meanings (verified in the binary, see `placement.md`): bit0 (1) = Block Tower (non-path towers cannot overlap it), bit1 (2) = path / Path-Tower area, bit2 (4) = water, bit3 (8) = set on every painted pixel (no gameplay use found). Percentages are of the 240×320 = 76,800 px side and ignore tower footprint size. The lossless per-pixel grid is `masks/hydro_dam_left.png` / `masks/hydro_dam_right.png` (palette index = raw value; made by `tools/decode_mask.py`). The placement rule and per-map placeable-centre stats are in `placement.md`.

| Side | Raw value histogram (value: px) | Land-placeable (v=0) | Water-placeable (bit2 & !bit0) | Any water | Path (bit1) | Blocked land (bit0, no path/water) |
|---|---|---|---|---|---|---|
| left | 0x0:18617, 0x9:14664, 0xc:33463, 0xd:8068, 0xf:1988 | 18617 (24.2%) | 33463 (43.6%) | 43519 (56.7%) | 1988 (2.6%) | 14664 (19.1%) |
| right | 0x0:18617, 0x9:14664, 0xc:33463, 0xd:8071, 0xf:1985 | 18617 (24.2%) | 33463 (43.6%) | 43519 (56.7%) | 1985 (2.6%) | 14664 (19.1%) |

Thumbnails (1 char = 6×6 px; `=` path ≥25% of cell, `.` free land, `#` blocked land, `~` water (water towers allowed), `x` water with block bit, `?` other):

left:
```
............#~~~~~~~~~~~~~~~~~~~~~~~~~~~
..........##.~~~~~~~~~~~~~~~~~~~~~~~~~~~
.........#.~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
.........#~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
.........#~~~~~~~~~~~~~~~~~~~~~~xxx~~~~~
........#.~~~~~~~~~~~~~~~~~~~xxx==x~~~~~
........#~~~~~~~~~~~~~~~~~~xxx===xx~~~~~
........#~~~~~~~~~~~~~~~~xx===xx########
........#~~~~~~~~~~~~~~xx===x###########
.......#.~~~~~~~~~~~~xx===xx############
.....##~~~~~~~~~~~~~xx==x###############
######~~~~~~~~~~~~xx==x#################
~~~~~~~~~~~~~~~~~xx==###################
~~~~~~~~~~~~~~~~xx==#############....###
~~~~~~~~~~~~~~~xx=x#############.....###
~~~~~~~~~~~~~~xx=x#############......###
~~....#~~~~~~xx=x##############.......#~
~~....#~~~~~xx=xx##########.###......~~~
~~.....~~~~xx=xx#########............~~~
~~...##~~~~x=xx#########........~x~~~~~~
~~###~~~~~x==x#########.......~~xxx~~~~~
~~~~~~~~~xx=x##########.......~~x==x~~~~
~~~~~~~~~x=x###########.......~~x==x~~~~
~~~~~~~~xx=x###########.......~~x==x~~~~
~~~~~~~~x=x########.#~~~~~~~~~~~x==x~~~~
~~~~~~~x==########..#~~~~~~~~~~~x==x~~~~
~~~~~~~x=x#######...#~~~~~~~~~~~x==x~~~~
~~~~~~xx=#######....#~~~~~~~~~~~x==x~~~~
~~~~~~x=x#######....#~~~~~~~~~~~x==x~~~~
~~~~~xx=x######.....#~~~~~~~~~~~x==x~~~~
~~~~~x==#######.....#~~~~~~~~~~~x==x~~~~
~~~~~x=x######......#~~~~~~~~~~~x==x~~~~
~~~~~x=x######......#~~~~~~~~~~~x==x~~~~
~~~~xx=x#####.......#~~~~~~~~~~~x==x~~~~
~~~~x=x######.......#~~~~~~~~~~~x==x~~~~
~~~~x=x######.......#~~~~~~~~~~~x==x~~~~
~~~~x=x#####........#~~~~~~~~~~~x==x~~~~
~~~xx=x#####........#~~~~~~~~~~~x==x~~~~
xxxxx=x#####........#~~~~~~~~~~~x==x~~~~
======x#####........#~~~~~~~~~~~x==x~~~~
xxxxxx######........#~~~~~~~~~~~x==x~~~~
##x#########........#~~~~~~~~~~~x==x~~~~
############........#~~~~~~~~~~~x==x~~~~
###########.........#~~~~~~~~~~~x==x~~~~
###.................#~~~~~~~~~~~x==x~~~~
....................#~~~~~~~~~~~x==x~~~~
....................#~~~~~~~~~~~x==x~~~~
....................#~~~~~~~~~~~x==x~~~~
....................#.~~~~~~~~~~x==x~~~~
....................#.~~~~~~~~~~x==x~~~~
....................#~~~~~~~~~~~x==x~~~~
....................#~~~~~~~~~~~x==x~~~~
....................#~~~~~~~~~~~x==x~~~~
....................#~~~~~~~~~~~x==x~~~~
```
right:
```
~~~~~~~~~~~~~~~~~~~~~~~~~~~#............
~~~~~~~~~~~~~~~~~~~~~~~~~~~.##..........
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~.#.........
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~#.........
~~~~~xxx~~~~~~~~~~~~~~~~~~~~~~#.........
~~~~~x==xxx~~~~~~~~~~~~~~~~~~~.#........
~~~~~xx===xxx~~~~~~~~~~~~~~~~~~#........
########xx===xx~~~~~~~~~~~~~~~~#........
###########x===xx~~~~~~~~~~~~~~#........
############xx===xx~~~~~~~~~~~~.#.......
###############x==xx~~~~~~~~~~~~~##.....
#################x==xx~~~~~~~~~~~~######
###################==xx~~~~~~~~~~~~~~~~~
###....#############x=xx~~~~~~~~~~~~~~~~
###.....#############x==x~~~~~~~~~~~~~~~
###......#############x==x~~~~~~~~~~~~~~
~#.......##############x==x~~~~~~#....~~
~~~......###.##########xx==x~~~~~#....~~
~~~............#########xx=xx~~~~.....~~
~~~~~~x~........#########xx=x~~~~##...~~
~~~~~xxx~~.......#########x==x~~~~~###~~
~~~~x==x~~.......##########x=xx~~~~~~~~~
~~~~x==x~~.......###########x=x~~~~~~~~~
~~~~x==x~~.......###########x==x~~~~~~~~
~~~~x==x~~~~~~~~~~~#.########x=xx~~~~~~~
~~~~x==x~~~~~~~~~~~#..########==x~~~~~~~
~~~~x==x~~~~~~~~~~~#...#######x=x~~~~~~~
~~~~x==x~~~~~~~~~~~#....#######==x~~~~~~
~~~~x==x~~~~~~~~~~~#....#######x=x~~~~~~
~~~~x==x~~~~~~~~~~~#.....######x=xx~~~~~
~~~~x==x~~~~~~~~~~~#.....#######x=x~~~~~
~~~~x==x~~~~~~~~~~~#......######x=x~~~~~
~~~~x==x~~~~~~~~~~~#......######x=x~~~~~
~~~~x==x~~~~~~~~~~~#.......#####x==x~~~~
~~~~x==x~~~~~~~~~~~#.......######x=x~~~~
~~~~x==x~~~~~~~~~~~#.......######x=x~~~~
~~~~x==x~~~~~~~~~~~#........#####x=x~~~~
~~~~x==x~~~~~~~~~~~#........#####x=xx~~~
~~~~x==x~~~~~~~~~~~#........#####x==xxxx
~~~~x==x~~~~~~~~~~~#........#####xx=====
~~~~x==x~~~~~~~~~~~#........######xxxxxx
~~~~x==x~~~~~~~~~~~#........#########x##
~~~~x==x~~~~~~~~~~~#........############
~~~~x==x~~~~~~~~~~~#.........###########
~~~~x==x~~~~~~~~~~~#.................###
~~~~x==x~~~~~~~~~~~#....................
~~~~x==x~~~~~~~~~~~#....................
~~~~x==x~~~~~~~~~~~#....................
~~~~x==x~~~~~~~~~~.#....................
~~~~x==x~~~~~~~~~~.#....................
~~~~x==x~~~~~~~~~~~#....................
~~~~x==x~~~~~~~~~~~#....................
~~~~x==x~~~~~~~~~~~#....................
~~~~x==x~~~~~~~~~~~#....................
```

## Props (visual only)

* left: 67 actors (types {2: 64, 1: 3}), 0 with timeline animation; sprites: `dam_bg_water.json`, `dam_intake_pipe.json`, `dam_large_island_ripple.json`, `dam_outflow_ripples.json`, `dam_small_island_ripple.json`, `dam_tunnel_01`, `dam_tunnel_02`, `dam_upwelling_plume_01.json`, `dam_upwelling_plume_02.json`, `dam_upwelling_plume_03.json`, `dam_upwelling_plume_04.json`, `dam_upwelling_plume_05.json`, `dam_upwelling_plume_06.json`, `dam_upwelling_ripples_01.json`, `dam_upwelling_ripples_02.json`, `dam_upwelling_ripples_03.json`, `dam_upwelling_ripples_04.json`, `dam_wall`
* right: 67 actors (types {2: 64, 1: 3}), 0 with timeline animation; sprites: `dam_bg_water.json`, `dam_intake_pipe.json`, `dam_large_island_ripple.json`, `dam_outflow_ripples.json`, `dam_small_island_ripple.json`, `dam_tunnel_01`, `dam_tunnel_02`, `dam_upwelling_plume_01.json`, `dam_upwelling_plume_02.json`, `dam_upwelling_plume_03.json`, `dam_upwelling_plume_04.json`, `dam_upwelling_plume_05.json`, `dam_upwelling_plume_06.json`, `dam_upwelling_ripples_01.json`, `dam_upwelling_ripples_02.json`, `dam_upwelling_ripples_03.json`, `dam_upwelling_ripples_04.json`, `dam_wall`

No props field defines placement, collision or line-of-sight. Placement blocking comes only from the mask.

## Waypoints

left node 0 (12 pts, Flags 1):
```
(-65,237) (29,237) (34.5,206.7) (42.7,178.6) (53.5,152.7) (66.9,129) (83,107.5) (101.7,88.2) (123.1,71.1) (147.1,56.2) (173.7,43.5) (203,33)
```
left node 1 (2 pts, Flags 0):
```
(203,33) (204,102)
```
left node 2 (2 pts, Flags 0):
```
(204,126) (204,366)
```
right node 0 (12 pts, Flags 1):
```
(305,237) (211,237) (205.5,206.7) (197.3,178.6) (186.5,152.7) (173.1,129) (157,107.5) (138.3,88.2) (116.9,71.1) (92.9,56.2) (66.3,43.5) (37,33)
```
right node 1 (2 pts, Flags 0):
```
(37,33) (36,102)
```
right node 2 (2 pts, Flags 0):
```
(36,126) (36,366)
```
