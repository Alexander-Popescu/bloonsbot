# Level definition file schema (Bloons TD Battles, Steam/macOS 6.24)

Location: `game_data/Assets/JSON/LevelDefinitions/<map>/`. There are 66 map directories. Each has four files per side, `<map>_left.*` and `<map>_right.*`
(132 of each type), plus optional animation JSONs. The loader builds the paths as `Assets/JSON/LevelDefinitions/` + name + `.mask`/`.path`/`.map`
(strings at 0x100b6799c…0x100b679c8, `CMap::Load` 0x100227926). `_left` and `_right` are the two players' halves: each is loaded into its own `CMap` with
its own side rectangle (`eSide` argument).

All coordinates are **per-side map px, 240 × 320, origin top-left, x right, y down** (see `placement.md` §1 for the in-game transform).

## `<map>_<side>.map` (JSON object)

Read by `CMap::LoadMapFile` / `LoadModifiers` / `LoadEffects` / `LoadAudioTrackName` / `LoadOnNewGameData`. `TrackList.cpp` also reads `_left.map`.

| Key | Type | Files containing it | Meaning |
|---|---|---|---|
| `Music` | string | 132 | Audio track file (`main.mp3` default string in the binary). |
| `BloonSendPath` | int | 132 | **Node index** in `.path` where bloons *sent by the opponent* spawn. Verified as a node index (not a spawn-list index): Interchange 9, Shapes 6, Off Piste 0 (node 0 is not spawn-flagged). |
| `HasWater` | bool | 89 (mostly `_left` only) | Water flag. Consistent with the mask water bit and `tracklist.json`. |
| `Effects` | string[] | 16 | Visual weather: `"Snowfall"` (frozen_river, glacier, ice_flow, off_piste, snowfall, snowy_castle), `"Rainfall"` (vortex), `[]` (sprinkler). Gameplay effect: none found (assumed visual). |
| `Modifiers` | object[] | 10 | Path modifiers built by `CPathModifierFactory::Create`. The only type is `{"type":"pattern","pattern":[[i,j,…],…]}` → `CPatternedPathModifier`, which selects the natural-bloon spawn nodes. The outer array is advanced on round end (`OnRoundEnd`); the inner array lists spawn nodes (indices into the spawn-flagged node list; see `_index.md`). Used on battle_river, indoor_pools, shapes and supermonkey (both sides); interchange has `[]`. |
| `PathPointDistanceFromEnd` | int | 8 | Read in `TrackList.cpp` from `_left.map`. Purpose UNKNOWN. |
| `SentPathPointDistanceFromEnd` | int | 7 | Same, for the sent path. Purpose UNKNOWN. |

## `<map>_<side>.path` (JSON object)

```json
{ "Nodes": [ { "Points": [[x,y], ...], "Flags": 0|1 }, ... ],
  "Links": [ { "Start": nodeIndex, "End": nodeIndex, "Flags": 1|3 }, ... ] }
```

* **Nodes**: ordered polylines of float points. Bloons walk from `Points[0]` to `Points[-1]`. Start/end points usually lie just outside the 240×320 frame
  (off-screen entry/exit).
* **Node `Flags` bit0 = spawn node**. Editor string: *"Spawn Bloons – Allows bloons to spawn from the start of this node"*; `CPathManager::SetSpawnNode`:
  *"Node index %d is not a registered spawn node"*. Observed values are 0 and 1 only.
* **Links** chain nodes. When a bloon reaches the end of `Start`, it continues at the start of `End`. The editor offers two link options: *"Move Underground – Bloons
  move underground when they travel over this link"* and *"Teleport – Bloons teleport to the next node when they travel over this link"*. Observed `Flags`:
  1 (42 links) and 3 (34 links). Every node entered through a Flags=3 link is a 2-point straight segment (tunnels/bridges: Mine, Interchange, Hydro Dam,
  Shapes). Bit mapping hypothesis: bit1 = underground, bit0 = connect/teleport (UNKNOWN). There are gaps of 0–30 px between linked nodes.
* Maps without links have one independent polyline per node. Typically node 0 = natural route and node `BloonSendPath` = sent route, sometimes the reverse direction
  of the same track (e.g. Park).
* `PathManager` also has `CDepthFirstPathFinder`. No branching links occur in the data (every node has ≤ 1 outgoing link).

## `<map>_<side>.mask` (binary)

Fully specified in `placement.md` §2. Summary: `uint32 W=240, uint32 H=320`, then `uint16` RLE records (low byte run length, high byte value), producing
`W*H/2` bytes of packed 4-bit pixels (even x = low nibble). Bits: 1 BLOCK, 2 PATH, 4 WATER, 8 painted. Decoder: `tools/decode_mask.py`. Lossless PNG exports:
`research/maps/masks/`.

## `<map>_<side>.props` (JSON object, sprite scene)

| Key | Type | Notes |
|---|---|---|
| `actors` | object[] | 987 total. Keys: `uid`, `type` (1 = sprite ×594, 2 = animated compound ×393), `sprite`, `Position` [x,y], `Scale` [sx,sy], `Angle`, `Alpha`, `Colour` (ARGB uint32), `Flip`, `Shown`, `Alignment`. The first actor is normally the background sprite `<map>_<side>` at (0,0). |
| `timelines` | object[] | One per actor: `spriteuid`, `stage` (non-null for 143 animated actors). |
| `stageOptions` | object | `SpriteInfo` [{SpriteInfo, Texture}], `StageLength` (float), `Version`. |
| `customvariables` | object[] | `{VariableName:"Layers", ValueType:5, Value:[uid, layer, …]}` in 63 files. hydro_dam_right has `Scale` (ValueType 6, `[-1,1]`). battle_river_right uses the alternate keys `Name`/`Type`. |
| `Alignment`, `Point`, `labels` | null | Always null. |
| `events` | null | Present in 36 files, always null. |

No props key affects placement, pathing or line of sight (`placement.md` §6).

## Other files in map directories (`*.json`, 186 files)

Sprite animation definitions referenced by props: ripples, swans, sprinklers, carousel lines, dam plumes, the Area-52/Moon Landing/Ghostly Coast/Inlets/Rift/Water Hazard side
overlays (`<map>_left.json`/`_right.json`), and so on. Animation only; no gameplay keys found.

## `Assets/JSON/tracklist.json`

`{"Tracks": [[0, internalName, displayName, 0, 0, hasWater], …]}`: 66 rows, one per directory. Parsed by `CTrackList::ParseTrackFromListJson`
(errors "Failed to read track display name", "Failed to read track water state"). Fields 0, 3 and 4 are 0 for every track (meaning UNKNOWN). There is no
multiplayer/arena availability flag anywhere in the level data. Mode-specific pools are in `GameModeDefinitions/Modes/*Maps.mode`
(`LobbyRules.SelectableTrackList`).
