# Mirror scan (2026-11-24)

Command: `tools/mirror_scan.py` (writes `bloonsim/maps_ai/mirror.json`; `--spots <map>...` lists moved spots).
Code: `bloonsim/maps_ai/mirror.py`. The plan search reads the stored transform (`search.mirrored`); the spot mirror
(`placement._mirror`) moves a point by it (maps without one: the route-coordinate mirror).

Method, per map: four candidates `p_right = s * p_left + t`, `s` one of translate (1, 1), flip_x (-1, 1), flip_y
(1, -1), rot180 (-1, -1), `t` fitted on the two sent routes at equal fractions of length. Route distance: every route
of each side moved onto the other, compared at equal fractions with the best-matching route there, both directions;
largest and mean (px). Legality agreement: 4 px grid on the left side (4800 cells), `GameGeometry.allows` (the
engine's `can_place`, no towers) for BananaFarm and MonkeyApprentice, at the cell and at its moved point on the right
side; a cell agrees when the moved point or a point within 1 px of it gives the same answer (the engine's circle test
puts pixel i at x = i, and the 22 maps whose masks are pixel-exact flips (pixel i -> 239 - i) disagreed for the
wizard on 0.5 to 4 % of the cells without the 1 px tolerance). The table shows the best candidate.

Thresholds:

* route max <= 6.0 px: the best-candidate route max distances are a cluster from 0 to 5.08 px (53 maps), then a
  spread from 6.08 px up (6.08, 6.86, 7.23, 7.28, 7.98, 9.11, 9.92, 11.89, 12.83, 17.02, 20.95, 29.62, 31.12); the cut
  is in the gap after the cluster. Wrong transforms are 17 px and more (most above 100 px).
* lowest legality agreement >= 0.98: the maps with exactly equal routes (0.00 px) agree 0.988 and more; among the
  maps that pass the route test only temple (0.975) is below, the next is battle_park (0.983).

Classes: mirrored 52 (flip_x 41, rot180 6, translate 4, flip_y 1), route_only 1 (temple, flip_x), none 13.
`transform` is stored for mirrored and route_only maps (53): the search plans their left side and writes the right
side from it (`other_side`: moved point, then `equivalent_spot`).

Changed class against the old route test (`MIRROR_TOL_PX = 8`, deleted): battle_river (old mirrored, now none:
route max 9.11 px); temple (old mirrored, now route_only: still one plan, spots through `equivalent_spot`). The 12
maps the old test marked not mirrored are none here too.

| map | class | transform | offset (x, y) | route max px | route mean px | farm agree | wizard agree | old test |
|---|---|---|---|---|---|---|---|---|
| cards | none | rot180 | 247.5, 330.3 | 29.62 | 12.69 | 0.8771 | 0.7981 | no |
| jungle | none | rot180 | 241.6, 321.5 | 6.08 | 3.19 | 0.9965 | 0.9431 | no |
| mine | mirrored | rot180 | 240.0, 320.0 | 0.00 | 0.00 | 1.0000 | 1.0000 | yes |
| park | mirrored | rot180 | 240.0, 320.0 | 0.00 | 0.00 | 1.0000 | 1.0000 | yes |
| temple | route_only | flip_x | 240.2, 0.0 | 5.01 | 2.17 | 0.9944 | 0.9754 | yes |
| ying_yang | none | rot180 | 240.0, 338.3 | 20.95 | 6.07 | 0.9894 | 0.9727 | no |
| hydro_dam | mirrored | flip_x | 240.0, 0.0 | 0.00 | 0.00 | 1.0000 | 0.9973 | yes |
| battle_park | mirrored | flip_x | 240.6, -0.4 | 4.29 | 2.53 | 0.9950 | 0.9831 | yes |
| battle_river | none | flip_x | 240.3, -0.7 | 9.11 | 3.06 | 0.9969 | 0.9715 | yes |
| battle_sands | mirrored | flip_x | 239.8, 0.1 | 5.08 | 2.87 | 0.9965 | 0.9858 | yes |
| yellow_brick | none | flip_x | 241.4, -0.2 | 7.98 | 3.74 | 0.9746 | 0.9592 | no |
| swamp | none | rot180 | 238.7, 318.7 | 11.89 | 6.48 | 0.9844 | 0.9783 | no |
| patch | mirrored | rot180 | 240.0, 320.0 | 0.00 | 0.00 | 1.0000 | 0.9952 | yes |
| snowfall | none | rot180 | 240.6, 320.8 | 7.23 | 3.21 | 0.9363 | 0.9250 | no |
| water_hazard | mirrored | flip_x | 240.0, 0.0 | 0.00 | 0.00 | 1.0000 | 1.0000 | yes |
| indoor_pools | mirrored | flip_y | -1.8, 313.7 | 0.97 | 0.45 | 0.9950 | 0.9898 | yes |
| game | mirrored | flip_x | 240.0, 0.0 | 0.00 | 0.00 | 1.0000 | 1.0000 | yes |
| ice_flow | mirrored | rot180 | 240.0, 320.0 | 0.00 | 0.00 | 1.0000 | 0.9996 | yes |
| offside | mirrored | flip_x | 240.0, 0.0 | 0.00 | 0.00 | 1.0000 | 1.0000 | yes |
| snowy_castle | none | flip_x | 235.9, 0.1 | 17.02 | 6.58 | 0.9973 | 0.9450 | no |
| interchange | mirrored | translate | 0.0, 0.0 | 0.00 | 0.00 | 1.0000 | 1.0000 | yes |
| concrete_alley | none | flip_x | 238.2, -1.5 | 12.83 | 5.49 | 0.9969 | 0.9919 | no |
| swan_lake | none | flip_x | 238.7, 0.0 | 6.86 | 3.82 | 0.9992 | 0.9998 | no |
| mondrian | mirrored | flip_x | 240.1, 0.8 | 3.92 | 1.18 | 0.9998 | 0.9979 | yes |
| bloon_circles | mirrored | flip_x | 240.0, 0.0 | 0.00 | 0.00 | 1.0000 | 1.0000 | yes |
| ink_blot | mirrored | flip_x | 239.4, 0.2 | 4.55 | 2.47 | 0.9996 | 0.9983 | yes |
| blastapopoulos | mirrored | flip_x | 240.0, 0.0 | 0.00 | 0.00 | 1.0000 | 1.0000 | yes |
| bloonarius | mirrored | translate | 0.0, 0.0 | 0.00 | 0.00 | 1.0000 | 1.0000 | yes |
| dreadbloon | mirrored | translate | 0.0, 0.0 | 0.00 | 0.00 | 1.0000 | 1.0000 | yes |
| vortex | mirrored | flip_x | 240.0, 0.0 | 0.00 | 0.00 | 1.0000 | 1.0000 | yes |
| volcano | mirrored | flip_x | 240.0, 0.0 | 0.00 | 0.00 | 1.0000 | 1.0000 | yes |
| zen_garden | mirrored | flip_x | 240.0, 0.0 | 0.00 | 0.00 | 1.0000 | 1.0000 | yes |
| inlets | mirrored | flip_x | 240.4, 0.3 | 3.97 | 1.66 | 0.9990 | 0.9871 | yes |
| ghostly_coast | none | rot180 | 239.8, 332.5 | 31.12 | 19.15 | 0.9621 | 0.9494 | no |
| wizards_keep | mirrored | flip_x | 240.2, 0.1 | 2.63 | 0.84 | 1.0000 | 0.9983 | yes |
| supermonkey | mirrored | translate | 0.0, 0.0 | 0.00 | 0.00 | 1.0000 | 1.0000 | yes |
| wattle_resorts | mirrored | rot180 | 240.1, 319.8 | 2.93 | 2.03 | 0.9994 | 0.9946 | yes |
| airfield | mirrored | flip_x | 240.0, 0.0 | 0.00 | 0.00 | 1.0000 | 1.0000 | yes |
| roadblock | none | rot180 | 244.0, 321.9 | 7.28 | 4.14 | 0.9792 | 0.9481 | no |
| riverside | mirrored | flip_x | 240.2, -0.5 | 3.66 | 1.08 | 1.0000 | 0.9962 | yes |
| space_station | mirrored | rot180 | 240.4, 317.9 | 4.78 | 1.86 | 0.9985 | 0.9952 | yes |
| mountain_pass | mirrored | flip_x | 239.5, -0.2 | 3.78 | 1.49 | 1.0000 | 1.0000 | yes |
| industrial_zone | mirrored | flip_x | 239.8, 0.0 | 0.17 | 0.09 | 0.9990 | 0.9990 | yes |
| frozen_river | mirrored | flip_x | 240.0, 0.0 | 0.00 | 0.00 | 0.9998 | 0.9883 | yes |
| shallow_river | mirrored | flip_x | 240.0, 0.0 | 0.00 | 0.00 | 1.0000 | 0.9923 | yes |
| moon_landing | mirrored | flip_x | 240.0, 0.0 | 0.00 | 0.00 | 1.0000 | 0.9998 | yes |
| shapes | mirrored | flip_x | 240.0, 0.0 | 0.00 | 0.00 | 1.0000 | 1.0000 | yes |
| pinball_wizard | mirrored | flip_x | 240.0, 0.0 | 0.00 | 0.00 | 1.0000 | 0.9988 | yes |
| treasure_hunt | none | flip_x | 239.0, -3.0 | 9.92 | 6.07 | 0.9979 | 0.9794 | no |
| glacier | mirrored | flip_x | 240.0, 0.0 | 0.00 | 0.00 | 1.0000 | 0.9994 | yes |
| shipwreck | mirrored | flip_x | 240.0, 0.0 | 0.00 | 0.00 | 1.0000 | 0.9996 | yes |
| farmyard | mirrored | flip_x | 240.0, 0.0 | 0.00 | 0.00 | 1.0000 | 1.0000 | yes |
| shipyard | mirrored | flip_x | 240.0, 0.0 | 0.00 | 0.00 | 1.0000 | 1.0000 | yes |
| marsh | mirrored | flip_x | 239.0, 0.0 | 0.00 | 0.00 | 1.0000 | 1.0000 | yes |
| in_ruins | mirrored | flip_x | 240.0, 0.0 | 0.00 | 0.00 | 1.0000 | 1.0000 | yes |
| dungeon | mirrored | flip_x | 240.0, 0.0 | 0.00 | 0.00 | 1.0000 | 1.0000 | yes |
| celtic_knot | mirrored | flip_x | 240.5, -0.1 | 1.93 | 0.96 | 0.9996 | 0.9981 | yes |
| bottomless_pit | mirrored | flip_x | 240.0, 0.0 | 0.00 | 0.00 | 1.0000 | 1.0000 | yes |
| off_piste | mirrored | flip_x | 240.0, 0.0 | 0.00 | 0.00 | 1.0000 | 1.0000 | yes |
| sprinkler | mirrored | flip_x | 240.0, 0.0 | 0.00 | 0.00 | 1.0000 | 0.9977 | yes |
| baggage_claim | mirrored | flip_x | 240.0, 0.0 | 0.00 | 0.00 | 1.0000 | 1.0000 | yes |
| the_rift | mirrored | flip_x | 240.0, 0.0 | 0.00 | 0.00 | 1.0000 | 1.0000 | yes |
| mayan_temple | mirrored | flip_x | 240.0, 0.0 | 0.00 | 0.00 | 1.0000 | 1.0000 | yes |
| leaky_pipes | mirrored | flip_x | 240.0, 0.0 | 0.00 | 0.00 | 1.0000 | 1.0000 | yes |
| circuit_board | mirrored | flip_x | 240.0, 0.0 | 0.00 | 0.00 | 1.0000 | 1.0000 | yes |
| lily_pads | mirrored | flip_x | 240.1, 0.6 | 3.01 | 1.21 | 1.0000 | 0.9996 | yes |

## Spots moved (`tools/mirror_scan.py --spots`)

Left-side spots (SpotPlanner: farm policy for BananaFarm, coverage for the two defence towers), moved to the right
side by `placement._mirror`, the engine legality of the moved point, and `placement.equivalent_spot` there.

| map (class) | tower | left | moved right | legal | equivalent_spot | moved by |
|---|---|---|---|---|---|---|
| battle_sands (mirrored) | BananaFarm | 220.0, 76.0 | 19.8, 76.1 | no | 21.8, 76.1 | 2.0 px |
| battle_sands (mirrored) | Bloonchipper | 116.0, 140.0 | 123.8, 140.1 | yes | 103.8, 140.1 | 20.0 px |
| battle_sands (mirrored) | MonkeyApprentice | 140.0, 140.0 | 99.8, 140.1 | yes | 117.8, 134.1 | 19.0 px |
| farmyard (mirrored) | BananaFarm | 20.0, 220.0 | 220.0, 220.0 | yes | 220.0, 220.0 | 0.0 px |
| farmyard (mirrored) | Bloonchipper | 100.0, 132.0 | 140.0, 132.0 | yes | 140.0, 132.0 | 0.0 px |
| farmyard (mirrored) | MonkeyApprentice | 132.0, 124.0 | 108.0, 124.0 | no | 106.0, 126.0 | 2.8 px |
| temple (route_only) | BananaFarm | 20.0, 84.0 | 220.2, 84.0 | no | 218.2, 84.0 | 2.0 px |
| temple (route_only) | Bloonchipper | 108.0, 236.0 | 132.2, 236.0 | yes | 130.2, 238.0 | 2.8 px |
| temple (route_only) | MonkeyApprentice | 108.0, 236.0 | 132.2, 236.0 | yes | 132.2, 238.0 | 2.0 px |
| snowy_castle (none; route-coordinate mirror) | BananaFarm | 20.0, 20.0 | 212.9, 16.0 | no | 212.9, 20.0 | 4.0 px |
| snowy_castle (none; route-coordinate mirror) | Bloonchipper | 156.0, 180.0 | 61.9, 152.0 | yes | 75.9, 168.0 | 21.3 px |
| snowy_castle (none; route-coordinate mirror) | MonkeyApprentice | 156.0, 132.0 | 53.1, 154.9 | yes | 73.1, 142.9 | 23.3 px |

## Arena maps (`bloonsim/maps_ai/arena_maps.json`)

The plan search's default `--maps` is its `search` list: the tracks named on the ZOMG Superdome wiki page
(https://www.bloonswiki.com/ZOMG_Superdome_(Battles), read 2026-11-24; the page says 41 maps, 42 names were
extracted) matched by display name in `tracklist.json`, and the maps of the 98 recorded ZOMG-room matches. 43 tracks:
42 wiki names all matched a track (none unmatched); 34 are on both lists; 8 wiki only; 1 recorded only (in_ruins).
volcano is the wiki's Hot Tub. Wiki lists 42 names against the page's 41: the extra one is not identified.

| track | display name | wiki | recorded | mirror class |
|---|---|---|---|---|
| game | A Game | yes | yes | mirrored |
| baggage_claim | Baggage Claim | yes | yes | mirrored |
| battle_sands | Battle Sands | yes | yes | mirrored |
| bottomless_pit | Bottomless Pit | yes | yes | mirrored |
| cards | Cards | yes | yes | none |
| concrete_alley | Concrete Alley | yes | no | none |
| farmyard | Farmyard | yes | yes | mirrored |
| frozen_river | Frozen River | yes | yes | mirrored |
| ghostly_coast | Ghostly Coast | yes | no | none |
| volcano | Hot Tub | yes | yes | mirrored |
| hydro_dam | Hydro Dam | yes | yes | mirrored |
| indoor_pools | Indoor Pools | yes | yes | mirrored |
| industrial_zone | Industrial Zone | yes | yes | mirrored |
| ink_blot | Ink Blot | yes | yes | mirrored |
| interchange | Interchange | yes | yes | mirrored |
| mayan_temple | Mayan Temple | yes | no | mirrored |
| moon_landing | Moon Landing | yes | yes | mirrored |
| mountain_pass | Mountain Pass | yes | yes | mirrored |
| off_piste | Off Piste | yes | no | mirrored |
| offside | Offside | yes | yes | mirrored |
| park | Park | yes | yes | mirrored |
| pinball_wizard | Pinball Wizard | yes | yes | mirrored |
| riverside | Riverside | yes | yes | mirrored |
| roadblock | Roadblock | yes | no | none |
| shallow_river | Shallow River | yes | yes | mirrored |
| shapes | Shapes | yes | yes | mirrored |
| shipyard | Shipyard | yes | no | mirrored |
| snowfall | Snowfall | yes | yes | none |
| snowy_castle | Snowy Castle | yes | yes | none |
| space_station | Space Station | yes | no | mirrored |
| sprinkler | Sprinkler | yes | yes | mirrored |
| supermonkey | Super Monkey Lane | yes | yes | mirrored |
| swamp | Swamp | yes | yes | none |
| swan_lake | Swan Lake | yes | yes | none |
| temple | Temple | yes | yes | route_only |
| the_rift | The Rift | yes | yes | mirrored |
| water_hazard | Water Hazard | yes | yes | mirrored |
| wattle_resorts | Wattle Resorts | yes | yes | mirrored |
| wizards_keep | Wizard's Keep | yes | no | mirrored |
| yellow_brick | Yellow Brick Road | yes | yes | none |
| ying_yang | Yin Yang | yes | yes | none |
| zen_garden | Zen Garden | yes | yes | mirrored |
| in_ruins | In Ruins | no | yes | mirrored |

Search jobs at the default list: 43 maps, 10 of them class none (searched per side), so 53 side searches.
