# Game art: formats, sprite assembly, and map coordinates (BTD Battles Steam/macOS 6.24)

This document covers how the game stores its art, how it assembles towers, bloons and projectiles from that art, and how a
map background lines up with the 240×320 masks and the path waypoints. Everything here was checked against the installed
files, the decrypted JSON in `game_data/Assets/JSON/`, and the game binary (`Contents/MacOS/BTDB-Steam`, x86_64; addresses
are given so each claim can be checked). Anything not confirmed is marked **UNKNOWN** or **inferred**.

Tools:
* `tools/extract_assets.py` decodes the art into `assets_local/`, writes `assets_local/manifest.json`, and renders the debug
  overlays. It only reads the game install and `game_data/`.
* `tools/decode_mask.py` (existing) decodes `.mask` files. See `research/maps/placement.md`.

```
python tools/extract_assets.py --clean                         # full extraction (about 1 min)
python tools/extract_assets.py debug park hydro_dam interchange # -> assets_local/debug/<map>_debug.png
python tools/extract_assets.py jpng <in.jpng> <out.png>         # decode one .jpng
```
Options: `--game <.../Contents/Resources/Assets>`, `--json <game_data/Assets/JSON>`, `--out <dir>`, `--all-atlases` (also
dumps lobby/menu atlases into `other/`). Defaults are found automatically: `<repo>` is the first parent directory of
`tools/` that contains `game_data/`. The tool needs only Pillow. Everything is found by scanning the install, so re-running
it after a game update picks up new or changed files. `manifest.json` records the bundle version (`6.24`/`12171`) and the
SHA-1 of every atlas image.

---

## 1. File formats

### 1.1 `.jpng` (JPEG colour + PNG alpha)

The layout is verified on all 121 `.jpng` files (95 in `Textures/High`, 26 in `Textures/Tablet`) and in
`LoadJPNGTexture` @0x1008e5418:

```
offset 0              : JPEG stream (FF D8 ... FF D9), RGB, baseline
offset jpeg_len       : PNG stream, 8-bit greyscale (or 1-bit) = alpha channel, same width/height as the JPEG
offset jpeg_len+png_len (16-byte footer, little-endian):
    u32 jpeg_len
    u32 png_len
    u32 0x00010010          (constant in every file; ignored by the loader)
    4 bytes tag 'GNPJ' or 'GEPJ'   ('JPNG'/'JPEG' reversed; 90 vs 31 files; ignored by the loader)
```
The loader reads the whole file. It takes `jpeg_len = u32 at end-16` and `png_len = u32 at end-12`, decodes the PNG at
offset `jpeg_len` with `load_png_memory`, decodes the JPEG from offset 0 with `LoadJPEGTexture`, then expands RGB to RGBA
and writes the PNG's grey value into A. `jpeg_len + png_len + 16 == file size` holds for every file. Alpha is straight
(not premultiplied); the loader does no colour math. What the `GNPJ`/`GEPJ` tag means is **UNKNOWN**, and it makes no
difference to decoding.

### 1.2 Atlas `.xml`

```xml
<SpriteInformation>
  <FrameInformation name="InGame" texw="1912" texh="1836" type="png|jpng|jpg">
    <Animation name="dart_monkey_arm">               <!-- optional grouping, 104 in total -->
      <Cell name="dart_monkey_arm_01" x="1661" y="1678" w="12" h="32" ax="38" ay="0" aw="62" ah="58"/>
    </Animation>
    <Cell name="dart_monkey_body" x="1652" y="809" w="55" h="57" ax="0" ay="1" aw="62" ah="58"/>
  </FrameInformation>
</SpriteInformation>
```
* `x,y,w,h` is the trimmed rectangle inside the texture image (`<name>.<type>`, in the same folder).
* `aw×ah` is the untrimmed frame size and `(ax,ay)` is where the trimmed rectangle sits inside it. Across `High/` and
  `Tablet/`, 134 of the 6353 cells have no `ax/ay/aw/ah` and are untrimmed. In `map_editor_ui` the cells have `aw=ah=0`; treat their size as `max(aw, ax+w)`.
* There is **no rotation attribute** in any atlas. Attributes seen: only `name x y w h ax ay aw ah`.
* `texw/texh` equal the image size, except `error.png`, which is twice as large.
* `Textures/SpriteInfo.xml` lists the atlases the game loads. `Textures/Tablet/` holds alternative versions of 30 HUD,
  icon and championship atlases. The extractor uses `High/` throughout and lists the Tablet names in the manifest.
* Frame names are unique within an atlas but not across atlases (407 names occur in more than one, e.g. `snowflake`), so
  a lookup must use the texture named by the scene (§2.1).

Each extracted frame is saved as an **untrimmed** `aw×ah` PNG with the trimmed pixels pasted at `(ax,ay)`. All parts of
one tower share the same canvas, so stacking them centred lines them up. `manifest.frames["<atlas>/<frame>"]` keeps `rect`,
`offset` and `size`.

### 1.3 Fonts

`Assets/Fonts/High/*.fnt` are Glyph Designer / BMFont **XML** files (`<info> <common lineHeight base scaleW scaleH>`,
`<pages><page file=…png>`, `<chars><char id x y width height xoffset yoffset xadvance page>`, optional `<kernings>`).
They are copied to `assets_local/fonts/` together with their page PNGs and a `<font>.json` conversion. `Fonts/Low/` holds
the same fonts at lower resolution and is not extracted.

### 1.4 Units

The `High` textures have **2 texture px per logical unit**. A map side is 240×320 logical units (the mask/path frame), and
its background cell `<map>_left`/`<map>_right` is 480×640 px. The bloon sizes agree: `stock_bloon` is 40×54 px = 20×27
units, and `Pink.bloon` has `Radius 13`. All sprite-scene coordinates (`Position`, `FirePosition`, props) are logical
units. To draw at logical scale, draw every frame at 0.5×. The game's runtime pixel scale (`CGlobalVariables+0x2c/+0x30`)
is **UNKNOWN**; a pygame client can pick its own.

---

## 2. Sprite scenes ("compound sprites")

Towers, bloons, projectiles, effects and map props all use one JSON format. It is loaded by `CStageLoader::LoadVersion0/1`
(@0x10090ea90/@0x10090c9b8) into `CCompoundSprite` and animated by `CAnimationSystem`.

```json
{ "actors": [ { "uid": 3, "type": 1, "sprite": "dart_monkey_arm_01",
                "Position": [1,3], "Scale": [1,1], "Angle": 0, "Alpha": 1, "Colour": 4294967295,
                "Flip": 0, "Alignment": [0,0], "Shown": true }, ... ],
  "timelines": [ { "spriteuid": 3, "stage": [ {"Time": 0.0, "Shown": true, "Position": [1,3], ...}, ... ] } ],
  "stageOptions": { "SpriteInfo": [ {"SpriteInfo": "dart_monkey_arm_01", "Texture": "InGame"} ], "StageLength": 0.2 },
  "customvariables": [ {"VariableName": "FirePosition", "ValueType": 4, "Value": [7.0, -11.0]} ] }
```

### 2.1 Drawing one actor (verified)

* **type 1**: an atlas frame. Its atlas is the `Texture` entry for that sprite name in `stageOptions.SpriteInfo`
  (`InGame`, `InGame_Moabs`, `in_game_hud`, or the map atlas). Each referenced name resolves in its declared atlas, except
  6 broken references listed in `manifest.missing`.
* **type 2**: a nested scene file (`"sprite": "Propellor.json"`). It is looked up in the parent's folder first, then in
  `TowerSprites/`, `WeaponSprites/` and `BloonSprites/`. Some names exist in more than one folder (`shield.json`,
  `snow_falling.json`, `ROFcompoundsprite.json`, …), so the parent folder takes priority. For weapon references the
  extractor searches `WeaponSprites/` first.
* **Draw order** is the order of the `actors` array (the first actor is drawn at the back).
* **Transform**, in logical units relative to the scene origin:
  `parent · T(Position) · R(Angle) · S(Scale.x·fx, Scale.y·fy) · T(alignment offset) · (frame centred on 0, size aw/2 × ah/2)`.
  * `Angle` is in degrees. `GetCenterXY` @0x10083142a computes rad = deg/180·π and applies the matrix
    `[[cos,−sin],[sin,cos]]` in y-down space, so **positive angles rotate clockwise on screen**.
  * `Alignment [x,y]` is `SPRITE_ALIGNMENT`. In `CRenderableTextureObject::SetVerts` @0x10083118e (jump tables at
    0x1008313a0/0x1008313b8): x `0` = centred, `1` = vertices shifted +w/2 (the anchor is the **left** edge), `2` = shifted
    −w/2 (the anchor is the **right** edge); y `0` = centred, `3` = +h/2 (anchor at the **top** edge), `4` = −h/2 (anchor at
    the **bottom** edge). Value `5` uses a stored custom offset (**UNKNOWN**; unused in this data). Any other value logs an
    error (one stray x=20 exists in a timeline).
  * `Flip`: bit 0 mirrors horizontally, bit 1 mirrors vertically (3 = both). The mirror is about the actor anchor and is
    applied **after** the alignment offset. This was verified visually: every MOAB-class body is a half-sprite drawn twice
    with `Alignment [2,0]`, the second copy with `Flip 1`, and only this order produces a closed, symmetric blimp. The
    code (`SpriteInformation::FlipAroundVerticalAxis` @0x1008ec285) was not traced further.
  * `Colour` is a uint32 laid out **0xAABBGGRR** and multiplies the frame. Example: `blue_bloon` `stock_bloon`
    0xFFFFA800 = rgb(0,168,255); pink 0xFFA678FF = rgb(255,120,166). `Alpha` multiplies alpha. The extractor also
    multiplies a parent's tint into its children.
* Custom variables: `FirePosition` (in 263 tower scenes) is the projectile spawn offset in tower-local logical units.
  This is **inferred** from the name and from the values: they lie in front of the barrel at negative y. `Layers` and
  `Scale` occur in map props (§4.3).

### 2.2 Timelines (verified)

`CAnimationSystem::UpdateSpriteLocation` @0x1007224ca resolves each actor's timeline at time `t` as follows. It scans the
keys in order. Every key with `Time ≤ t` becomes `prev`, and the first key with `Time ≥ t` becomes `next` and ends the scan.
* If `prev == next`, or there is no `next`, the actor uses `prev`. If there is no `prev`, it uses `next`.
* Otherwise `SObjectSnapshot::Lerp` @0x100722724 interpolates Position, Scale and Angle linearly, and Colour linearly per
  byte. `Shown` and alignment are taken from `prev`.
* If a key's change flags are only `0x20` (visibility), only `Shown` is stepped.
* Keys are sorted by `Time` at load (`std::sort`, `SKeyframeSort`). Many files repeat keys at `Time 0`. Because of the scan
  rule, **t = 0 uses the first duplicate and any t > 0 uses the last**. Example: `MonkeyVillage.json` has two keys at 0 that
  move the two hut halves ±10. At t=0 the halves touch; at any t>0 there would be a gap.

The extractor renders every composite with this rule. Towers, projectiles and effects use t = 0. Bloons use the times in
§3.2. Map props use t = 0. Exactly when a tower's stage plays (presumably once per shot; `StageLength` is 0.2 s for the
Dart Monkey) is **UNKNOWN**. The static look is t = 0.

### 2.3 Orientation

Every tower, bloon and projectile is drawn **facing up (−y) at Angle 0**. The evidence: `FirePosition` values have negative
y, MOAB noses are at negative y, and `dart_monkey_dart` is a 12×40 vertical frame. To face a direction `(dx,dy)` in y-down
screen space, use `Angle = atan2(dx, −dy)` in degrees, which is clockwise from up. This orientation is **inferred** from the
art. The game's own target-angle code was not traced.

---

## 3. Entity → sprite mapping

### 3.1 Towers (verified data chain)

```
TowerDefinitions/<T>.tower
   "SpriteUpgradeDefinition": "<U>.json"   ->  TowerSpriteUpgradeDefinitions/<U>.json
        "Sprites":       { "0": "DartMonkey", "1": "DartMonkeyGreenBandana", ... }
        "UpgradeLevels": { "00": 0, "01": 1, "02": 2, "03": 5, "10": 1, ..., "42": 4 }
   key "XY": X = upgrades bought on path 1 (Upgrades[0]), Y = on path 2 (Upgrades[1]), 0-4 each.
   scene = TowerSprites/<Sprites[str(UpgradeLevels["XY"])]>.json
   "DefaultSprite": "<scene>.json"         (used when there is no SpriteUpgradeDefinition: MonkeyAce runway,
                                             HeliPilot helipad, MonkeyFarmer, RoboFarmer, powers, pineapple, ...)
```
The keys present are exactly the reachable states (only one path may go past tier 2: `30,31,32,40,41,42,03,13,23,04,14,24`
plus all `≤22`). The full table is in Appendix A. `manifest.towers[<T>].sprite_by_upgrade` and `composed_by_upgrade` map
each key straight to a scene and to its rendered PNG (`towers/composed/<scene>.png`, origin in
`manifest.composites["TowerSprites/<scene>.json"].origin_px`).

Extra pieces, all from data:
* Aircraft towers. `MonkeyAce` and `HeliPilot` place a runway or helipad (`DefaultSprite`). The plane or heli is a separate
  tower (`AcePlane`, `HeliPilotAircraft`, `PhoenixPlane`, `SupplyDropPlane`) with its own SpriteUpgradeDefinition.
* Weapon-mounted sprites. A weapon can carry a `DefaultSprite` that is drawn on the tower: sub barrels
  (`SubmarineBarrel*.json`), Robo/Tech Terror arms, Cobra left/right arms. Upgrades swap these with
  `WeaponUpgrades[].Replace.DefaultSprite` (Appendix C). `AddChildSprite` tasks attach `SpriteName` scenes such as the
  sentry tripod (`engineer_sentry_tripod_compoundsprite.json`) and `DartlingGun_tripod.json`. Where on the tower these are
  attached is **UNKNOWN**; they are presumably anchored at the tower origin.
* Skins. `TowerSkinDefinitions/*.json` (`TowerMap`: `DartMonkey.json -> Medieval_DartMonkey.json`, …) and
  `ProjectileSkinDefinitions` (Gold_/Silver_ prefixes) are cosmetic swaps. The extractor exports their scenes but always
  uses the default ones.
* Icons. The `.tower` keys `Icon`, `UpgradeIcons[path][tier]` and `UpgradeAvatars[path][tier]` are frame names. Each is
  looked up in the gameplay atlases first (`manifest.frame_index` gives the atlas found) and exported to `icons/`.
* The upgradeable towers' tables have keys only for reachable states. Single-state towers such as `MonkeyEngineerSentry`
  have only `00`.

### 3.2 Bloons (verified data chain + verified time formula)

Small bloons: `BloonDefinitions/<B>.bloon "SpriteFile": "red_bloon"` → `BloonSprites/red_bloon.json`. The bloon's state
is not stored as separate files. It is a **time** within that one scene, set by `CBloon::ChangeGraphicBase(base)`
@0x100173ab8 / `GetGraphicTime` @0x1001739b0:

```
t = GetGraphicForDamageAmount((int)health) + max(1, len(GraphicsAtDamageLevels)) * base * 0.05
```
* `0.05` is the float at 0x100b1080c.
* `(int)health` is the float field `CBloon+0x300` passed in by ChangeGraphicBase. That this field is the current health is
  **inferred** from the data.
* `GetGraphicForDamageAmount(h)` @0x100172da8 searches the `GraphicsAtDamageLevels` map `{threshold → time}`. It returns
  the time of the **largest threshold ≤ h**, or the time of the smallest threshold if none is ≤ h. With no table it
  returns 0.
* `base` selects the variant. The values below are **inferred** from what each scene shows at those times. The code that
  calls ChangeGraphicBase with each value was not traced.

| base | variant | what the scenes show at that slot |
|---|---|---|
| 0 | normal | `stock_bloon` tinted by Colour + `stock_bloon_highlight` (or `lead`, `zebra`, `rainbow`, `ceramic_0N`) |
| 1 | camo | same + `camo_overlay` (at y −1) |
| 2 | regrow | `stock_regen_bloon` (heart shape) + `stock_regen_bloon_highlight` / `lead_regen`, `zebra_regen`, `rainbow_regen`, `ceramic_regen_0N` |
| 3 | camo + regrow | regrow frames + `camo_regen_overlay` |

Small bloons: t = 0, 0.05, 0.10, 0.15. For Ceramic (`GraphicsAtDamageLevels [[0,8],[0.05,6],[0.1,4],[0.15,2],[0.2,0]]`,
health 10, `[time, threshold]` pairs), t = damage time + 0.25·base:

| health h | damage frame | normal t | camo t | regrow t | camo+regrow t |
|---|---|---|---|---|---|
| ≥ 8 | `ceramic_01` / `ceramic_regen_01` | 0.00 | 0.25 | 0.50 | 0.75 |
| 6–7 | `ceramic_02` | 0.05 | 0.30 | 0.55 | 0.80 |
| 4–5 | `ceramic_03` | 0.10 | 0.35 | 0.60 | 0.85 |
| 2–3 | `ceramic_04` | 0.15 | 0.40 | 0.65 | 0.90 |
| 0–1 | `ceramic_05` | 0.20 | 0.45 | 0.70 | 0.95 |

Tints (`Colour` 0xAABBGGRR on `stock_bloon` and `stock_regen_bloon`; the frame itself is white):

| Bloon | Colour | RGB |
|---|---|---|
| Red | 0xFF1A1AFF | (255,26,26) |
| Blue | 0xFFFFA800 | (0,168,255) |
| Green | 0xFF00D43D | (61,212,0) |
| Yellow | 0xFF00E8FF | (255,232,0) |
| Pink | 0xFFA678FF | (255,120,166) |
| Black | 0xFF2B2B2A | (42,43,43) |
| White | 0xFFFFFFFF | (255,255,255) |

Lead, Zebra, Rainbow and Ceramic have dedicated frames. Each `.bloon` also has a `Scale` (Red 0.8, Blue 0.85, Green 0.9, Yellow 0.95, White/Black 0.75,
Lead/Zebra 0.9; Pink/Rainbow/Ceramic none = 1) with `Radius = 13 · Scale`. That the sprite is drawn at this scale is
**inferred**: it is consistent with the radius but was not traced in code. All `bloons/composed/<Type>/<state>.png` are
rendered at scale 1. Apply `manifest.bloons[<Type>].scale` when drawing.

MOAB-class (MOAB, BFB, ZOMG) use whole scenes per damage band. `GetSpriteFileForDamageAmount` @0x100172e0e uses the same
"largest threshold ≤ health, else smallest" rule:

| Bloon (health) | `SpriteFilesAtDamageLevels` (threshold → scene) | glue overlay | corrosive glue |
|---|---|---|---|
| MOAB (200) | 160 `Moab01`, 120 `Moab02`, 80 `Moab03`, 40 `Moab04` | `glue_moab` | `glue_moab_green` |
| BFB (700) | 560 `Bfb01`, 420 `Bfb02`, 280 `Bfb03`, 140 `Bfb04` | `glue_bfb` | `glue_bfb_green` |
| ZOMG (4000) | 3200 `Zomg01`, 2400 `Zomg02`, 1600 `Zomg03`, 800 `Zomg04` | `glue_zomg_01…04` per band | `glue_zomg_0N_green` |

So MOAB health 200–160 shows `Moab01` (undamaged), 159–120 `Moab02` (`blimp_damage_01` decal), and so on; health below 40
still shows `Moab04`. The scenes nest `Propellor.json`, `Smokecompoundsprite.json` and the broken-engine compounds.
`DrawLayer: "Air"` and `RotateToPathDirection: true` are in the `.bloon`. Weapon data adds `armour_overlay_{type}.json`
(BonusHealthEffect, "Beefy/Empowered MOABs") and `{type}_trail.json` (boost), where `{type}` is moab/bfb/zomg. The code
plays `moab_destruction.json`, `bfb_destruction.json` and `zomg_destruction.json` (names found in the binary's strings)
when a blimp pops.

Status visuals. The following names are hard-coded in the binary (found as strings, not in the data), so their usage is
**inferred from the names**:
* `glue_effect_01/02` and `glue_effect_regen_01/02` (glue on small and regrow bloons), `ice_effect` and
  `ice_effect_regen` (frozen);
* `napalm_status.json`, `confused_status.json`, `misdirection_status.json`, `bloon_boost_status.json`;
* `pop` (pop burst), `sparkle_shared`, `bounty_white*`.

These frames are in `misc/` or `bloons/`.

### 3.3 Projectiles and effects (verified data chain)

A tower's weapons are `.tower "DefaultWeapons"` (slot list; `""` = empty slot) → `WeaponDefinitions/<T>/<W>.weapon`.
Upgrades change slots with `UpgradeDefinitions/<T>.upgrades → Upgrades[i].TowerUpgrade.Weapons {"slot": "file"}`, where
`""` removes a weapon. They also patch tasks with `WeaponUpgrade.TaskUpgrade` (`Replace`/`Adjust` of `GraphicName` /
`SpriteFile`). `Upgrades[i]` is matched to the `.tower` `Upgrades[path][tier]` by `Name`.

The graphic comes from the task tree inside the weapon:

| key (in a task of `Type`) | meaning | resolves to |
|---|---|---|
| `GraphicName` (Projectile, Collectable, Harpoon) | one atlas frame | `InGame` frame, e.g. `dart_monkey_dart`, `tack_shooter_tack`, `boomerang`, `glaive`, `ninja_throwing_star`, `frag_shrapnel`, `bananas` |
| `ProjectileGraphic` | one atlas frame | (test tower only) |
| `SpriteFile` (Projectile, RBEProjectile) | projectile scene | `WeaponSprites/<f>`, e.g. `BombProjectile.json`, `JuggernautProjectile.json`, `HotTacks.json` |
| `SpriteFile` (Effect) | one-shot effect scene played at the hit/fire point (`Scale` key on the task) | `WeaponSprites/<f>`, e.g. `Explosion.json`, `GeneralShockwave.json` |
| `CompoundSprite` + `SpriteList` (TimerFire) | timed object | `PineappleCountdown.json` / frame `pineapple` |
| `SpriteName` (AddChildSprite), `DefaultSprite` | sprite attached to the tower | TowerSprites scene |
| `ParticleEffect`, `CompoundEffect`, `BonusHealthEffect` | bloon-attached effects (powers) | BloonSprites scene, `{type}` = moab/bfb/zomg |

Frames are exported to `projectiles/<frame>.png`. Scenes are rendered to `projectiles/composed/` or
`effects/composed/<scene>.png`. Appendix B lists every weapon file, Appendix C every upgrade that swaps a weapon or
graphic, and Appendix D the default weapons. `manifest.weapons` holds the same data with resolved file paths.

The following weapons have **no graphic key in the data**: `SniperMonkey.weapon`, the `MortarTower.weapon` shell (only its
`Explosion.json` effect is in the data), `MonkeyVillage.weapon`, `CrowsNest`, `ChainLightning` (the binary names
`monkey_apprentice_lightning` and `chain_lightning_rod.json`), `RayOfDoom` (the string `RayOfDoom` is in the binary;
`WeaponSprites/DartlingGunRayOfDoom.json` and `DoomRay*compoundsprite.json` exist), and the Bloonchipper, Heli, Ice and
Glue status weapons. How they are drawn is **UNKNOWN**: either instant hits with no projectile sprite, or code-chosen
scenes.

---

## 4. Maps: background ↔ mask ↔ path transform

### 4.1 The transform (verified on park, hydro_dam, interchange)

Per side, three frames coincide:

| frame | origin | units | range |
|---|---|---|---|
| mask (`.mask`, 240×320 cells) | top-left of the side | 1 cell | x 0…239, y 0…319 |
| path (`.path` `Nodes[].Points`) | same as mask | logical unit | ≈ 0…240 × 0…320; entry/exit points lie just outside |
| props scene (`.props`, background + decorations) | **centre of the side** | logical unit | ±120 × ±160 |
| side image (`maps/<map>/<side>.png`, High art) | top-left | 2 px per unit | 480 × 640 px |

```
mask_x = path_x = props_x + 120          bg_px_x = 2 * mask_x = 2 * props_x + 240
mask_y = path_y = props_y + 160          bg_px_y = 2 * mask_y = 2 * props_y + 320
```
Why: the side background is the props actor `<map>_<side>` at Position (0,0). It is a 480×640 px cell, drawn at
0.5 units/px and centred, so it covers props ±120 × ±160. `CMap::Load` @0x100227926 places the mask so that its centre is
the centre of the side rectangle (`placement.md` §1), which is the same point. The path shares the mask origin
(`CPathManager::Load`).

The proof is in `assets_local/debug/{park,hydro_dam,interchange}_debug.png`. Each sheet has 4 panels: left side, left side
with the mask, right side, right side with the mask. Path nodes are drawn as polylines at `2·point`; the label `nN` marks
node N, `S` = spawn flag, `*` = `BloonSendPath`, and white lines are `Links`. In all three maps:
* the polylines run down the middle of the drawn tracks, the dam spillway and the bridges;
* the PATH bit (orange) covers exactly the drawn track;
* the WATER bit (blue) covers the drawn water: the park pond, and the hydro_dam reservoir and spillway channel.
* the BLOCK bit (red) outlines the dam wall, the islands, the pond rim and the trees.

Interchange is the multi-route check: 18 nodes, `Links` with Flags 1/3, bridges on props layer 2. Hydro_dam is the water
check, and its right side uses the mirror scale below.

### 4.2 Building a side background (verified)

Render `LevelDefinitions/<map>/<map>_<side>.props` with the rules of §2 at t=0, with origin at (240,320) px on a 480×640
canvas and 2 px/unit. Many maps do not use one flat image:
* battle_river uses `battle_river_left_water_bg` + ripple compounds + `battle_river_left_grass`;
* hydro_dam is built from `dam_bg_water.json`, `dam_wall` and the tunnels;
* nested `*.json` animations come from the map folder.

`hydro_dam_right.props` has `customvariables Scale = [-1, 1]`, which mirrors the whole scene horizontally (the masks and
paths are already in right-side coordinates). Outputs:
* `maps/<map>/{left,right}.png`;
* per-layer images `maps/<map>/<side>_layer<N>.png`;
* `maps/<map>/both.png` (left | right, 960×640);
* every map-atlas frame in `maps/<map>/frames/`.

### 4.3 Props layers (partly UNKNOWN)

`customvariables "Layers": [uid, layer, uid, layer, …]` gives some actors a layer value. Unlisted actors are layer 0. The
values seen and what they hold:

| layer | content |
|---|---|
| 0 / 1 | ground: side backgrounds, water, ripples, lights, lilypads |
| 2 | bridges and tunnels that bloons pass under (`interchange_bridge` ×8, `mine_*_tunnel*`, `snowy_castle_castle`) |
| 4 | tunnel mouths and covers (`dam_tunnel`, `shapes_tunnel`, `mine_*_minitunnel*`, `offside_goal_*`, swans, stumps) |
| 8 | trees, canopies, signs, shadows, mist (`*_tree*`, `park_tree*`, `jungle_palm*`, `interchange_sign`, `swamp_mist`) |
| 32 | `moon_landing_left/right` |

The content suggests ascending draw order, with layers 2/4 above bloons on underground links and 8 above all bloons and
towers. That is **inferred**: the render-layer code was not traced. The extractor writes each layer separately so a client
can choose.

### 4.4 Two sides on screen (UNKNOWN)

Each player's side is its own `CMap` with its own side rectangle. For battle_river, swamp and yellow_brick the art
continues across the seam when left is placed at x 0–240 and right at 240–480 (`both.png`). That suggests the two sides
are adjacent, which matches `placement.md`'s inference. The actual on-screen side rectangles, the runtime scale, and which
side the local player gets are **UNKNOWN**.

---

## 5. Output layout (`assets_local/`, git-ignored)

| path | content |
|---|---|
| `manifest.json` | everything below with source references; `frame_index[name] -> "<atlas>/<name>"` |
| `maps/<map>/` | `left.png`, `right.png`, `both.png`, `<side>_layer<N>.png`, `frames/*.png` (66 maps) |
| `towers/` | 1036 frames used by TowerSprites; `composed/<scene>.png` for all 807 TowerSprites scenes (224 WeaponSprites and 65 BloonSprites scenes are composed under their own folders) |
| `bloons/` | 111 frames; `composed/<Type>/<state>.png` (`normal`, `camo`, `regrow`, `camo_regrow`, `_hp<threshold>` for Ceramic; `hp<threshold>` for MOAB-class); `composed/_scenes/` |
| `projectiles/` | 66 frames named by weapons or projectile scenes; `composed/<scene>.png` |
| `effects/` | 171 frames used by effect scenes; `composed/<scene>.png` |
| `icons/` | 542 frames from `upgrade_icons`, `powers_icons`, `shop_towers` and tower icon/avatar references |
| `hud/` | 289 frames from `in_game_hud`, `in_game_pop_ups` |
| `misc/` | 87 in-game frames that no data file references (code-referenced, gold/silver skins, unused) |
| `fonts/` | `.fnt` + page PNG + `.json` for 16 fonts |
| `debug/` | `<map>_debug.png` overlays |

A frame is stored once, under the first matching category in the order bloons, towers, projectiles, effects, icons, hud,
misc. `manifest.frames[...].categories` lists all of its categories.

Composite convention: `manifest.composites["<Dir>/<scene>.json"] = {file, origin_px, t, stage_length}`. Logical (0,0)
of the scene is at `origin_px` in the PNG, which is at 2 px/unit. To draw an entity at logical position P with angle A:
rotate the image by A about `origin_px` (clockwise positive), scale by `0.5 × world_scale`, and place `origin_px` at P.

Not covered by the extractor (cosmetic or UI): tower/projectile skins (their scenes are exported, but no mapping is
applied), the lobby/menu atlases (use `--all-atlases`), the `Tablet/` atlases, and `Fonts/Low`.

---

## 6. UNKNOWN / inferred (summary)

1. Meaning of the `.jpng` tag `GNPJ` vs `GEPJ` and of the constant `0x00010010`. The loader ignores both.
2. `SPRITE_ALIGNMENT` 5 (custom offset), and how a nested scene's own `Alignment` is applied. The extractor ignores it.
   Only 3 nested actors have a non-zero alignment: 2 in WeaponSprites `[0,4]` and 1 in BloonSprites `[0,3]`.
3. That `base` 1/2/3 means camo/regrow/camo+regrow is inferred from scene content. The `(int)CBloon+0x300` argument being
   the current health is inferred.
4. Whether `.bloon` `Scale` scales the sprite (inferred from `Radius = 13·Scale`).
5. The `Flip` mirror order was verified visually only. Which code triggers tower-stage playback is unknown.
6. Tower/projectile orientation (up = Angle 0, clockwise positive) is inferred from the art. Where weapon-mounted
   sprites attach is unknown.
7. The render order of props layers relative to bloons and towers.
8. The on-screen arrangement and scale of the two sides, and which side the local player gets.
9. How weapons without graphic keys are drawn (Sniper, Mortar shell, Ray of Doom, Lightning, Village, …).
10. The exact usage of the code-referenced frames (`glue_effect*`, `ice_effect*`, `pop`, `sparkle_shared`, `bounty_*`).
11. Broken references in the game data. Missing frames: `present`, `present_juggernaut`, `wrapped_juggernaaut`
    (Christmas skin), `splodey_darts_flash`, `splodey_darts_ring`, and the test tower's `spike_ball`. Missing scenes:
    `_navy_radar.json`, and `sparkle_shared`, which is used as a scene name but exists only as a frame. All are listed
    in `manifest.missing`; the game presumably skips them.

---

## Appendices (generated from the data by the extractor's manifest)

Generated from `game_data/Assets/JSON` (TowerDefinitions, TowerSpriteUpgradeDefinitions, WeaponDefinitions, UpgradeDefinitions). The same data, with output file paths, is in `assets_local/manifest.json` (`towers`, `weapons`).

### Appendix A. Tower sprite by upgrade state (TowerSpriteUpgradeDefinitions)

Key `XY` = X upgrades bought on path 1, Y on path 2. Value = `TowerSprites/<name>.json`. Keys not listed do not exist in the file (unreachable states).

| Tower (.tower) | SpriteUpgradeDefinition | 00 | upgrade key -> sprite scene (only entries that differ from 00) |
|---|---|---|---|
| AcePlane | `AcePlane.json` | `MonkeyAce` | 01:`MonkeyAceRedStripes`, 02:`MonkeyAceBlackPlaneRedStripes`, 03:`MonkeyAceODS`, 04:`MonkeyAceGroundZero`, 10:`MonkeyAceRedStripes`, 11:`MonkeyAceRedStripes`, 12:`MonkeyAceBlackPlaneRedStripes`, 13:`MonkeyAceODS`, 14:`MonkeyAceGroundZero`, 20:`MonkeyAceBlackPlaneRedStripes`, 21:`MonkeyAceBlackPlaneRedStripes`, 22:`MonkeyAceBlackPlaneRedStripes`, 23:`MonkeyAceODS`, 24:`MonkeyAceGroundZero`, 30:`MonkeyAceTargeting`, 31:`MonkeyAceTargeting`, 32:`MonkeyAceTargeting`, 40:`MonkeyAceSpectre`, 41:`MonkeyAceSpectre`, 42:`MonkeyAceSpectre` |
| AircraftCarrier | (none) DefaultSprite `MonkeyBuccaneerAircraftCarrierAce.json` | `MonkeyBuccaneerAircraftCarrierAce` | - |
| BananaFarm | `BananaFarm.json` | `BananaFarm` | 03:`BananaFarmBank`, 04:`BananaFarmInvestments`, 10:`BananaFarmMoreBananas`, 11:`BananaFarmMoreBananas`, 12:`BananaFarmMoreBananas`, 13:`BananaFarmBank`, 14:`BananaFarmInvestments`, 20:`BananaFarmPlantation`, 21:`BananaFarmPlantation`, 22:`BananaFarmPlantation`, 23:`BananaFarmBank`, 24:`BananaFarmInvestments`, 30:`BananaFarmRepublic`, 31:`BananaFarmRepublic`, 32:`BananaFarmRepublic`, 40:`BananaFarmBRF`, 41:`BananaFarmBRF`, 42:`BananaFarmBRF` |
| BloonPower | (none) DefaultSprite `RoadSpikes.json` | `RoadSpikes` | - |
| Bloonchipper | `Bloonchipper.json` | `bloonchipper_blue_complete` | 01:`bloonchipper_yellow_greenstripes_complete`, 02:`bloonchipper_green_greenstripes_complete`, 03:`bloonchipper_purple_yellowstripes_complete`, 04:`bloonchipper_purple_yellowstripes_blueexhausts_complete`, 10:`bloonchipper_yellow_orangestripes_complete`, 11:`bloonchipper_yellow_bluestripes_complete`, 12:`bloonchipper_green_orangestripes_complete`, 13:`bloonchipper_purple_yellowstripes_complete`, 14:`bloonchipper_purple_yellowstripes_blueexhausts_complete`, 20:`bloonchipper_orange_complete`, 21:`bloonchipper_orange_complete`, 22:`bloonchipper_green_orangestripes_complete`, 23:`bloonchipper_purple_orangestripes_complete`, 24:`bloonchipper_purple_orangestripes_blueexhausts_complete`, 30:`bloonchipper_red_yellowstripes_complete`, 31:`bloonchipper_red_yellowstripes_complete`, 32:`bloonchipper_red_greenstripes_complete`, 40:`bloonchipper_redwide_yellowstripes_complete`, 41:`bloonchipper_redwide_yellowstripes_complete`, 42:`bloonchipper_redwide_greenstripes_complete` |
| BombTower | `BombTower.json` | `BombTower` | 01:`BombTowerRedCircle`, 02:`BombTowerMissileGreyBase`, 03:`BombTowerMauler`, 04:`BombTowerAssassin`, 10:`BombTowerRedCircle`, 11:`BombTowerRedCircle`, 12:`BombTowerMissileGreyBase`, 13:`BombTowerMauler`, 14:`BombTowerAssassin`, 20:`BombTowerRedStar`, 21:`BombTowerRedStar`, 22:`BombTowerMissileGreyBase`, 23:`BombTowerMauler`, 24:`BombTowerAssassin`, 30:`BombTowerClusterBomb`, 31:`BombTowerClusterBomb`, 32:`BombTowerMissileGreenBase`, 40:`BombTowerBloonImpact`, 41:`BombTowerBloonImpact`, 42:`BombTowerMissileBlackBase` |
| BoomerangThrower | `BoomerangTower.json` | `BoomerangTower` | 01:`BoomerangTowerCurvedArrow`, 02:`BoomerangTowerCross`, 03:`BoomerangTowerBionicBoomerRedBoomerang`, 04:`BoomerangTowerBionicBoomerTurboRedBoomerang`, 10:`BoomerangTowerThreeArrows`, 11:`BoomerangTowerThreeCurvedArrows`, 12:`BoomerangTowerCross`, 13:`BoomerangTowerBionicBoomerRedBoomerang`, 14:`BoomerangTowerBionicBoomerTurboRedBoomerang`, 20:`BoomerangTowerGlaiveThrower`, 21:`BoomerangTowerGlaiveThrower`, 22:`BoomerangTowerGlaiveTowerRedWeapon`, 23:`BoomerangTowerBionicBoomerGlaiveRed`, 24:`BoomerangTowerBionicBoomerTurboGlaiveRed`, 30:`BoomerangTowerGlaiveRiccochet`, 31:`BoomerangTowerGlaiveRiccochet`, 32:`BoomerangTowerGlaiveRiccochetRedWeapon`, 40:`BoomerangTowerGlaiveLord`, 41:`BoomerangTowerGlaiveLord`, 42:`BoomerangTowerGlaiveLordRedWeapon` |
| CobraMonkey | `CobraMonkey.json` | `CobraMonkey` | 01:`CobraMonkey_DoubleTap`, 02:`CobraMonkey_Attrition`, 03:`CobraMonkey_FinishHim`, 04:`CobraMonkey_Misdirection`, 10:`CobraMonkey_WiredFunds`, 11:`CobraMonkey_DoubleTap_WiredFunds`, 12:`CobraMonkey_WiredFunds_Attrition`, 13:`CobraMonkey_WiredFunds_FinishHim`, 14:`CobraMonkey_Misdirection`, 20:`CobraMonkey_BloonAdjustment`, 21:`CobraMonkey_DoubleTap_BloonAdjustment`, 22:`CobraMonkey_DoubleTap_BloonAdjustment`, 23:`CobraMonkey_WiredFunds_FinishHim`, 24:`CobraMonkey_Misdirection`, 30:`CobraMonkey_MonkeyStim`, 31:`CobraMonkey_DoubleTap_MonkeyStim`, 32:`CobraMonkey_DoubleTap_MonkeyStim`, 40:`CobraMonkey_OffensivePush`, 41:`CobraMonkey_OffensivePush`, 42:`CobraMonkey_OffensivePush` |
| DartMonkey | `DartMonkey.json` | `DartMonkey` | 01:`DartMonkeyGreenBandana`, 02:`DartMonkeyRedBandana`, 03:`DartMonkeyQuiver`, 04:`DartMonkeySupermonkeyFanclub`, 10:`DartMonkeyGreenBandana`, 11:`DartMonkeyGreenBandana`, 12:`DartMonkeyRedBandana`, 13:`DartMonkeyQuiver`, 14:`DartMonkeySupermonkeyFanclub`, 20:`DartMonkeyRedBandana`, 21:`DartMonkeyRedBandana`, 22:`DartMonkeyRedBandana`, 23:`DartMonkeyQuiver`, 24:`DartMonkeySupermonkeyFanclub`, 30:`DartMonkeySpikeopultNew`, 31:`DartMonkeySpikeopultNew`, 32:`DartMonkeySpikeopultNew`, 40:`DartMonkeyJuggernautNew`, 41:`DartMonkeyJuggernautNew`, 42:`DartMonkeyJuggernautNew` |
| DartlingGun | `DartlingGun.json` | `DartlingGun` | 01:`DartlingGunRedCircle`, 02:`DartlingGunPurple`, 03:`DartlingGunHydraRockets`, 04:`DartlingGunBADS`, 10:`DartlingGunRedCircle`, 11:`DartlingGunRedCircle`, 12:`DartlingGunPurple`, 13:`DartlingGunHydraRockets`, 14:`DartlingGunBADS`, 20:`DartlingGunBlue`, 21:`DartlingGunBlue`, 22:`DartlingGunPurple`, 23:`DartlingGunHydraRockets`, 24:`DartlingGunBADS`, 30:`DartlingGunLaserCannon`, 31:`DartlingGunLaserCannon`, 32:`DartlingGunLaserCannon`, 40:`DartlingGunDoomRay`, 41:`DartlingGunDoomRay`, 42:`DartlingGunDoomRay` |
| EconomyPower | (none) DefaultSprite `RoadSpikes.json` | `RoadSpikes` | - |
| ExplodingPineapple | (none) DefaultSprite `PineappleCountdown.json` | `PineappleCountdown` | - |
| GlueGunner | `GlueGunner.json` | `GlueGunner` | 01:`GlueGunnerGreyTank`, 02:`GlueGunnerSplatter`, 03:`GlueGunnerHose`, 04:`GlueGunnerStriker`, 10:`GlueGunnerGreyTank`, 11:`GlueGunnerGreyTank`, 12:`GlueGunnerSplatter`, 13:`GlueGunnerHose`, 14:`GlueGunnerStriker`, 20:`GlueGunnerCorrosiveGlue`, 21:`GlueGunnerCorrosiveGlue`, 22:`GlueGunnerCorrosiveGlue`, 23:`GlueGunnerHose`, 24:`GlueGunnerStriker`, 30:`GlueGunnerBloonDissolver`, 31:`GlueGunnerBloonDissolver`, 32:`GlueGunnerBloonDissolver`, 40:`GlueGunnerBloonLiquefier`, 41:`GlueGunnerBloonLiquefier`, 42:`GlueGunnerBloonLiquefier` |
| HeliPilot | (none) DefaultSprite `helicopter_helipad.json` | `helicopter_helipad` | - |
| HeliPilotAircraft | `HeliPilotAircraft.json` | `helicopter_green_basic` | 01:`helicopter_green_yellow`, 02:`helicopter_grey_yellow`, 03:`helicopter_grey_blue`, 04:`helicopter_chinook__01`, 10:`helicopter_green_green`, 11:`helicopter_green_yellow_stripes`, 12:`helicopter_grey_yellow_stripes`, 13:`helicopter_grey_blue_stripes`, 14:`helicopter_chinook__02`, 20:`helicopter_grey_grey`, 21:`helicopter_grey_grey`, 22:`helicopter_grey_yellow_stripes`, 23:`helicopter_grey_blue_stripes`, 24:`helicopter_chinook__02`, 30:`helicopter_grey_red_redrotors`, 31:`helicopter_grey_red_redrotors`, 32:`helicopter_grey_grey_redrotors`, 40:`helicopter_apache_red`, 41:`helicopter_apache_red`, 42:`helicopter_apache_black` |
| IceTower | `IceTower.json` | `IceTower` | 01:`IceTowerBlueBase`, 02:`IceTowerBlueBaseStar`, 03:`IceTowerIceShards`, 04:`IceTowerAbsoluteZero`, 10:`IceTowerBlueBase`, 11:`IceTowerBlueBase`, 12:`IceTowerBlueBaseStar`, 13:`IceTowerIceShards`, 14:`IceTowerAbsoluteZero`, 20:`IceTowerBlueBaseStar`, 21:`IceTowerBlueBaseStar`, 22:`IceTowerBlueBaseStar`, 23:`IceTowerIceShards`, 24:`IceTowerAbsoluteZero`, 30:`IceTowerArcticWind`, 31:`IceTowerArcticWind`, 32:`IceTowerArcticWind`, 40:`IceTowerViralFreeze`, 41:`IceTowerViralFreeze`, 42:`IceTowerViralFreeze` |
| MonkeyAce | (none) DefaultSprite `MonkeyAce_Runway.json` | `MonkeyAce_Runway` | - |
| MonkeyApprentice | `MonkeyApprentice.json` | `MonkeyApprentice` | 01:`MonkeyApprenticeGlasses`, 02:`MonkeyApprenticeGreyHatBrim`, 03:`MonkeyApprenticeDragonBreath`, 04:`MonkeyApprenticeSummonPhoenix`, 10:`MonkeyApprenticeGlasses`, 11:`MonkeyApprenticeGlasses`, 12:`MonkeyApprenticeGreyHatBrim`, 13:`MonkeyApprenticeDragonBreath`, 14:`MonkeyApprenticeSummonPhoenix`, 20:`MonkeyApprenticeGreyHatBrim`, 21:`MonkeyApprenticeGreyHatBrim`, 22:`MonkeyApprenticeGreyHatBrim`, 23:`MonkeyApprenticeDragonBreath`, 24:`MonkeyApprenticeSummonPhoenix`, 30:`MonkeyApprenticeSummonWhirlwind`, 31:`MonkeyApprenticeSummonWhirlwind`, 32:`MonkeyApprenticeSummonWhirlwind`, 40:`MonkeyApprenticeTempestTornado`, 41:`MonkeyApprenticeTempestTornado`, 42:`MonkeyApprenticeTempestTornado` |
| MonkeyBuccaneer | `MonkeyBuccaneer.json` | `MonkeyBuccaneer` | 01:`MonkeyBuccaneerGrapes`, 02:`MonkeyBuccaneerSingleSailCrowsNest`, 03:`MonkeyBuccaneerCannonShip`, 04:`MonkeyBuccaneerPirates`, 10:`MonkeyBuccaneerJollyRoger`, 11:`MonkeyBuccaneerJollyRogerGrapes`, 12:`MonkeyBuccaneerSingleSailCrowsNest`, 13:`MonkeyBuccaneerCannonShip`, 14:`MonkeyBuccaneerPirates`, 20:`MonkeyBuccaneerSingleSail`, 21:`MonkeyBuccaneerSingleSail`, 22:`MonkeyBuccaneerSingleSailCrowsNest`, 23:`MonkeyBuccaneerCannonShip`, 24:`MonkeyBuccaneerPirates`, 30:`MonkeyBuccaneerDestroyer`, 31:`MonkeyBuccaneerDestroyer`, 32:`MonkeyBuccaneerDestroyerAnimated`, 40:`MonkeyBuccaneerAircraftCarrier`, 41:`MonkeyBuccaneerAircraftCarrier`, 42:`MonkeyBuccaneerAircraftCarrierAnimated` |
| MonkeyEngineer | `MonkeyEngineer.json` | `engineer_yellow_hat` | 01:`engineer_orange_hat`, 02:`engineer_grey_hat_yellow`, 03:`engineer_red_hat`, 04:`engineer_grey_hat_red`, 10:`engineer_green_hat`, 11:`engineer_orange_hat`, 12:`engineer_grey_hat_yellow`, 13:`engineer_red_hat`, 14:`engineer_grey_hat_red`, 20:`engineer_blue_hat`, 21:`engineer_blue_hat`, 22:`engineer_blue_hat`, 23:`engineer_red_hat`, 24:`engineer_grey_hat_red`, 30:`engineer_white_hat_yellow`, 31:`engineer_white_hat_yellow`, 32:`engineer_white_hat_yellow`, 40:`engineer_white_hat_red`, 41:`engineer_white_hat_red`, 42:`engineer_white_hat_red` |
| MonkeyEngineerSentry | `MonkeyEngineerSentry.json` | `engineer_sentry_turret` |  |
| MonkeyEngineerSentryTier4 | `MonkeyEngineerSentryTier4.json` | `engineer_sentry_turret_red` |  |
| MonkeyFarmer | (none) DefaultSprite `MonkeyFarmer.json` | `MonkeyFarmer` | - |
| MonkeySub | `MonkeySub.json` | `Sub00_Base` | 01:`Sub01_YellowTwin`, 02:`Sub02_BlueAirburst`, 03:`Sub03_Ballistic`, 04:`Sub04_FirstStrike`, 10:`Sub10_RedStripesBarbed`, 11:`Sub11_RedStripesBarbedTwin`, 12:`Sub12_BlueAirburstRed`, 13:`Sub13_BallisticRange`, 14:`Sub04_FirstStrike`, 20:`Sub20_GreenStripesRange`, 21:`Sub21_GreenStripesRangeTwin`, 22:`Sub22_BlueAirburstGreen`, 23:`Sub13_BallisticRange`, 24:`Sub04_FirstStrike`, 30:`Sub30_Periscope`, 31:`Sub30_Periscope`, 32:`Sub30_Periscope`, 40:`Sub40_BloontoniumReactor`, 41:`Sub40_BloontoniumReactor`, 42:`Sub40_BloontoniumReactor` |
| MonkeyVillage | `MonkeyVillage.json` | `MonkeyVillage` | 01:`MonkeyVillageFort`, 02:`MonkeyVillageRadar`, 03:`MonkeyVillageGreyBuilding`, 04:`MonkeyVillageGreyBuilding`, 10:`MonkeyVillageMonkeyBeacon`, 11:`MonkeyVillageMonkeyBeaconFort`, 12:`MonkeyVillageRadarBeacon`, 13:`MonkeyVillageGreyBuildingBeacon`, 14:`MonkeyVillageGreyBuildingBeacon`, 20:`MonkeyVillageJungleDrums`, 21:`MonkeyVillageMonkeyBeaconDrumsFort`, 22:`MonkeyVillageRadarBeaconDrums`, 23:`MonkeyVillageGreyBuildingBeaconMusic`, 24:`MonkeyVillageGreyBuildingBeaconMusic`, 30:`MonkeyVillageMonkeyTown`, 31:`MonkeyVillageMonkeyTownFort`, 32:`MonkeyVillageMonkeyTownFortRadar`, 40:`MonkeyVillageEnergyBeacon`, 41:`MonkeyVillageEnergyBeaconFort`, 42:`MonkeyVillageEnergyBeaconFortRadar` |
| MortarTower | `MortarTower.json` | `MortarTower` | 01:`MortarRedCircle`, 02:`MortarFlames`, 03:`MortarFlamesTwoStripesStar`, 04:`MortarArtilleryBattery`, 10:`MortarRedCircle`, 11:`MortarRedCircle`, 12:`MortarFlames`, 13:`MortarFlamesTwoStripesStar`, 14:`MortarArtilleryBattery`, 20:`MortarFlames`, 21:`MortarFlames`, 22:`MortarFlames`, 23:`MortarFlamesTwoStripesStar`, 24:`MortarArtilleryBattery`, 30:`MortarBloonbuster`, 31:`MortarBloonbuster`, 32:`MortarBloonbuster`, 40:`MortarTheBigOne`, 41:`MortarTheBigOne`, 42:`MortarTheBigOne` |
| NinjaMonkey | `NinjaMonkey.json` | `NinjaMonkey` | 01:`NinjaBlackWhiteBandana`, 02:`NinjaBlackBlueBandana`, 03:`NinjaBlackRedBandana`, 04:`NinjaSabotageSupplyLines`, 10:`NinjaWhiteBlackBandana`, 11:`NinjaBlackWhiteBandana`, 12:`NinjaBlackBlueBandana`, 13:`NinjaBlackRedBandana`, 14:`NinjaSabotageSupplyLines`, 20:`NinjaWhitePurpleBandana`, 21:`NinjaWhitePurpleBandana`, 22:`NinjaWhitePurpleBandana`, 23:`NinjaBlackRedBandana`, 24:`NinjaSabotageSupplyLines`, 30:`NinjaWhiteRedBandana`, 31:`NinjaWhiteRedBandana`, 32:`NinjaWhiteRedBandana`, 40:`NinjaBloonjitsu`, 41:`NinjaBloonjitsu`, 42:`NinjaBloonjitsu` |
| PhoenixPlane | `PhoenixPlane.json` | `MonkeyApprenticeSummonPhoenixEffect` |  |
| RoadSpikes | (none) DefaultSprite `HotTacks.json` | `HotTacks` | - |
| RoboFarmer | (none) DefaultSprite `RoboFarmer.json` | `RoboFarmer` | - |
| SabotagePower | (none) DefaultSprite `RoadSpikes.json` | `RoadSpikes` | - |
| SniperMonkey | `SniperMonkey.json` | `SniperMonkey` | 01:`SniperBlueHat`, 02:`SniperBlueNVG`, 03:`SniperHelmet`, 04:`SniperSupplyDrop`, 10:`SniperRedHat`, 11:`SniperBlueHat`, 12:`SniperBlueNVG`, 13:`SniperHelmet`, 14:`SniperSupplyDrop`, 20:`SniperPurpleHat`, 21:`SniperPurpleHat`, 22:`SniperPurpleNVG`, 23:`SniperHelmet`, 24:`SniperSupplyDrop`, 30:`SniperBlackHatLaser`, 31:`SniperBlackHatLaser`, 32:`SniperBlackHatGogglesLaser`, 40:`SniperCrippleMoab`, 41:`SniperCrippleMoab`, 42:`SniperCrippleMoabGoggles` |
| SpikeFactory | `SpikeFactory.json` | `SpikeFactory` | 01:`SpikeFactoryBlueFeet`, 02:`SpikeFactoryBlueBaseDoubleCogs`, 03:`SpikeFactoryBlueBaseDoorsDoubleCogs`, 04:`SpikeFactoryBlueBaseTackDoorsQuadCogs`, 10:`SpikeFactoryRedFeet`, 11:`SpikeFactoryPurpleFeet`, 12:`SpikeFactoryBlueBaseDoubleCogs`, 13:`SpikeFactoryBlueBaseDoorsDoubleCogs`, 14:`SpikeFactoryBlueBaseTackDoorsQuadCogs`, 20:`SpikeFactoryRedBaseBlackFeet`, 21:`SpikeFactoryPurpleFeet`, 22:`SpikeFactoryPurpleBaseBlackFeetDoubleCogs`, 23:`SpikeFactoryGreenBaseDoorsDoubleCogs`, 24:`SpikeFactoryGreenBaseTackDoorsQuadCogs`, 30:`SpikeFactoryRedBaseIris`, 31:`SpikeFactoryRedBaseIris`, 32:`SpikeFactoryOrangeBaseIrisDoubleCogs`, 40:`SpikeFactoryRedBaseSkullDoors`, 41:`SpikeFactoryRedBaseSkullDoors`, 42:`SpikeFactoryOrangeBaseSkullDoors` |
| SuperMonkey | `SuperMonkey.json` | `SuperMonkey` | 02:`SuperMonkeyGreenCapeGoggles`, 03:`SuperMonkeyRoboMonkey`, 04:`SuperMonkeyTechTerror`, 10:`SuperMonkeyLaserVision`, 11:`SuperMonkeyLaserVision`, 12:`SuperMonkeyLaserVision`, 13:`SuperMonkeyRoboMonkey`, 14:`SuperMonkeyTechTerror`, 20:`SupermonkeyPlasmaVision`, 21:`SupermonkeyPlasmaVision`, 22:`SupermonkeyPlasmaVision`, 23:`SuperMonkeyRoboMonkey`, 24:`SuperMonkeyTechTerror`, 30:`SunGod`, 31:`SunGod`, 32:`SunGod`, 40:`SuperMonkeyTempleHead`, 41:`SuperMonkeyTempleHead`, 42:`SuperMonkeyTempleHead` |
| SupplyDropPlane | `SupplyDropPlane.json` | `supply_drop_plane` |  |
| TackTower | `TackTower.json` | `TackTower` | 01:`TackTowerLargerCannons`, 02:`TackTowerTripleTackLogo`, 03:`TackTowerBladeShooter`, 04:`TackTowerMaelstrom`, 10:`TackTowerLargerCannons`, 11:`TackTowerLargerCannons`, 12:`TackTowerTripleTackLogo`, 13:`TackTowerBladeShooter`, 14:`TackTowerMaelstrom`, 20:`TackTowerTripleTackLogo`, 21:`TackTowerTripleTackLogo`, 22:`TackTowerTripleTackLogo`, 23:`TackTowerBladeShooter`, 24:`TackTowerMaelstrom`, 30:`TackTowerSprayer`, 31:`TackTowerSprayer`, 32:`TackTowerSprayer`, 40:`TackTowerROF`, 41:`TackTowerROF`, 42:`TackTowerROF` |
| TestTower | (none) DefaultSprite `Test.json` | `Test` | - |
| TowerPower | (none) DefaultSprite `RoadSpikes.json` | `RoadSpikes` | - |
| TrackPower_BestBundles | (none) DefaultSprite `BestBundles.json` | `BestBundles` | - |
| TrackPower_BetterBundles | (none) DefaultSprite `BetterBundles.json` | `BetterBundles` | - |
| TrackPower_EvenBetterBundles | (none) DefaultSprite `EvenBetterBundles.json` | `EvenBetterBundles` | - |
| TrackPower_ExplodingMegaPineapples | (none) DefaultSprite `PineappleCountdown.json` | `PineappleCountdown` | - |
| TrackPower_GlueStorm | (none) DefaultSprite `glue_storm.json` | `glue_storm` | - |
| TrackPower_Juggerlanche | (none) DefaultSprite `juggerlanche.json` | `juggerlanche` | - |
| TrackPower_LightningBolts | (none) DefaultSprite `lightning_rod.json` | `lightning_rod` | - |
| TrackPower_LotsOfGlue | (none) DefaultSprite `lots_of_glue.json` | `lots_of_glue` | - |
| TrackPower_MonkeyAcid | (none) DefaultSprite `monkey_acid.json` | `monkey_acid` | - |
| TrackPower_MonkeyGlue | (none) DefaultSprite `monkey_glue.json` | `monkey_glue` | - |
| TrackPower_RedHotSpikes | (none) DefaultSprite `HotTacks.json` | `HotTacks` | - |
| TrackPower_Shield | (none) DefaultSprite `shield.json` | `shield` | - |
| TrackPower_SpikeStorm | (none) DefaultSprite `spike_storm.json` | `spike_storm` | - |

### Appendix B. Projectile / effect graphics per weapon file (WeaponDefinitions)

`frame` = atlas frame drawn directly (GraphicName / ProjectileGraphic / SpriteList); `scene` = sprite scene (SpriteFile / CompoundSprite / ...), resolved in WeaponSprites/ first. Task = `Type` of the enclosing task.

| Weapon file | Task | Key | Value |
|---|---|---|---|
| AcePlane/AircraftCarrier.weapon | Projectile | GraphicName | frame `dart_monkey_dart` |
| AcePlane/DartStorm.weapon | Projectile | GraphicName | frame `dart_monkey_dart` |
| AcePlane/GroundZero.weapon | Effect | SpriteFile | scene `GroundZeroAbility.json` |
| AcePlane/MonkeyAce.weapon | Projectile | GraphicName | frame `dart_monkey_dart` |
| AcePlane/MonkeyAceStrafe.weapon | Projectile | GraphicName | frame `dart_monkey_dart` |
| AcePlane/PineapplePresent.weapon | TimerFire | CompoundSprite | scene `PineappleCountdown.json` |
| AcePlane/PineapplePresent.weapon | TimerFire | SpriteList | frame `pineapple` |
| AcePlane/PineapplePresent.weapon | Effect | SpriteFile | scene `Explosion.json` |
| AcePlane/SpectreBomb.weapon | Projectile | GraphicName | frame `spectre_mortar_bomb` |
| AcePlane/SpectreBomb.weapon | Effect | SpriteFile | scene `Explosion.json` |
| AcePlane/SpectreDart.weapon | Projectile | GraphicName | frame `dart_monkey_dart` |
| AircraftCarrier/AircraftCarrier.weapon | Projectile | GraphicName | frame `dart_monkey_dart` |
| AircraftCarrier/AircraftCarrierStrafe.weapon | Projectile | GraphicName | frame `dart_monkey_dart` |
| BananaFarm/BananaFarm.weapon | Collectable | GraphicName | frame `bananas` |
| BananaFarm/MonkeyBank.weapon | Collectable | GraphicName | frame `bananas` |
| BloonPower/BloonPower_BeefyMoabs.weapon | Effect | SpriteFile | scene `BloonBoostAbility.json` |
| BloonPower/BloonPower_BeefyMoabs.weapon | ApplyBloonSpawnModifier | BonusHealthEffect | scene `armour_overlay_{type}.json` |
| BloonPower/BloonPower_Boost.weapon | Effect | SpriteFile | scene `BloonBoostAbility.json` |
| BloonPower/BloonPower_Boost.weapon | ApplyBloonSpawnModifier | ParticleEffect | scene `bloon_boost_status.json` |
| BloonPower/BloonPower_CamoRegrowEfficiency.weapon | Effect | SpriteFile | scene `BloonBoostAbility.json` |
| BloonPower/BloonPower_CamoRegrowEfficiency.weapon | ApplyBloonSpawnModifier | ParticleEffect | scene `bloon_boost_status.json` |
| BloonPower/BloonPower_CrowdedBloons.weapon | Effect | SpriteFile | scene `BloonBoostAbility.json` |
| BloonPower/BloonPower_CrowdedBloons.weapon | ApplyBloonSpawnModifier | ParticleEffect | scene `bloon_boost_status.json` |
| BloonPower/BloonPower_EmpoweredMoabs.weapon | Effect | SpriteFile | scene `BloonBoostAbility.json` |
| BloonPower/BloonPower_EmpoweredMoabs.weapon | ApplyBloonSpawnModifier | ParticleEffect | scene `bloon_boost_status.json` |
| BloonPower/BloonPower_EmpoweredMoabs.weapon | ApplyBloonSpawnModifier | CompoundEffect | scene `{type}_trail.json` |
| BloonPower/BloonPower_EmpoweredMoabs.weapon | ApplyBloonSpawnModifier | BonusHealthEffect | scene `armour_overlay_{type}.json` |
| BloonPower/BloonPower_ImprovedBoost.weapon | Effect | SpriteFile | scene `BloonBoostAbility.json` |
| BloonPower/BloonPower_ImprovedBoost.weapon | ApplyBloonSpawnModifier | ParticleEffect | scene `bloon_boost_status.json` |
| BloonPower/BloonPower_JamPacked.weapon | Effect | SpriteFile | scene `BloonBoostAbility.json` |
| BloonPower/BloonPower_JamPacked.weapon | ApplyBloonSpawnModifier | ParticleEffect | scene `bloon_boost_status.json` |
| BloonPower/BloonPower_LongBoost.weapon | Effect | SpriteFile | scene `BloonBoostAbility.json` |
| BloonPower/BloonPower_LongBoost.weapon | ApplyBloonSpawnModifier | ParticleEffect | scene `bloon_boost_status.json` |
| BloonPower/BloonPower_MegaBoost.weapon | Effect | SpriteFile | scene `BloonBoostAbility.json` |
| BloonPower/BloonPower_MoabBoost.weapon | Effect | SpriteFile | scene `BloonBoostAbility.json` |
| BloonPower/BloonPower_MoabBoost.weapon | ApplyBloonSpawnModifier | ParticleEffect | scene `bloon_boost_status.json` |
| BloonPower/BloonPower_MoabBoost.weapon | ApplyBloonSpawnModifier | CompoundEffect | scene `{type}_trail.json` |
| BloonPower/BloonPower_QuickShot.weapon | Effect | SpriteFile | scene `BloonBoostAbility.json` |
| BloonPower/BloonPower_QuickShot.weapon | ApplyBloonSpawnModifier | ParticleEffect | scene `bloon_boost_status.json` |
| BloonPower/BloonPower_SuperBoost.weapon | Effect | SpriteFile | scene `BloonBoostAbility.json` |
| BloonPower/BloonPower_SuperBoost.weapon | ApplyBloonSpawnModifier | ParticleEffect | scene `bloon_boost_status.json` |
| BloonPower/BloonPower_TurboMoabs.weapon | Effect | SpriteFile | scene `BloonBoostAbility.json` |
| BloonPower/BloonPower_TurboMoabs.weapon | ApplyBloonSpawnModifier | ParticleEffect | scene `bloon_boost_status.json` |
| BloonPower/BloonPower_TurboMoabs.weapon | ApplyBloonSpawnModifier | CompoundEffect | scene `{type}_trail.json` |
| BloonPower/BloonPower_UpgradeBloons.weapon | Effect | SpriteFile | scene `BloonBoostAbility.json` |
| BloonPower/BloonPower_UpgradeBloons.weapon | ApplyBloonSpawnModifier | ParticleEffect | scene `bloon_boost_status.json` |
| Bloonchipper/BloonchipperSupaVac.weapon | Effect | SpriteFile | scene `SuperVacAbility.json` |
| BombTower/BombTower.weapon | Projectile | SpriteFile | scene `BombProjectile.json` |
| BombTower/BombTower.weapon | Projectile | GraphicName | frame `frag_shrapnel` |
| BombTower/BombTower.weapon | Effect | SpriteFile | scene `Explosion.json` |
| BombTower/ClusterBombs.weapon | Projectile | SpriteFile | scene `BombProjectile.json` |
| BombTower/ClusterBombs.weapon | Projectile | SpriteFile | scene `BombProjectileSmall.json` |
| BombTower/ClusterBombs.weapon | Effect | SpriteFile | scene `Explosion.json` |
| BombTower/DoubleRange.weapon | Effect | SpriteFile | scene `GeneralShockwave.json` |
| BombTower/MOABAssassin.weapon | Projectile | SpriteFile | scene `BombTowerGreenAssassin.json` |
| BombTower/MOABAssassin.weapon | Effect | SpriteFile | scene `Explosion.json` |
| BombTower/MOABAssassin.weapon | Effect | SpriteFile | scene `GeneralShockwave.json` |
| BombTower/MOABMauler.weapon | Projectile | SpriteFile | scene `BombTowerMaulerProjectile.json` |
| BombTower/MOABMauler.weapon | Projectile | GraphicName | frame `frag_shrapnel` |
| BombTower/MOABMauler.weapon | Effect | SpriteFile | scene `Explosion.json` |
| BoomerangThrower/BoomerangThrower.weapon | Projectile | GraphicName | frame `boomerang` |
| BoomerangThrower/GlaiveLord.weapon | Projectile | GraphicName | frame `glaive` |
| BoomerangThrower/GlaiveRiccochet.weapon | Projectile | GraphicName | frame `boomerang` |
| BoomerangThrower/GlaiveRiccochet.weapon | Projectile | GraphicName | frame `glaive` |
| BoomerangThrower/TurboCharge.weapon | Effect | SpriteFile | scene `GeneralShockwave.json` |
| CobraMonkey/CobraMonkeyLifeVampire.weapon | Collectable | GraphicName | frame `banana_box` |
| CobraMonkey/CobraMonkeyLifeVampire.weapon | Collectable | GraphicName | frame `bananas` |
| CobraMonkey/CobraMonkeyMisdirection.weapon | Effect | SpriteFile | scene `black_smoke.json` |
| CobraMonkey/CobraMonkeyMisdirection.weapon | Effect | SpriteFile | scene `SupplyDropAbility.json` |
| CobraMonkey/CobraMonkeyWiredFunds.weapon | Collectable | GraphicName | frame `bananas` |
| DartMonkey/DartMonkey.weapon | Projectile | GraphicName | frame `dart_monkey_dart` |
| DartMonkey/DartMonkey.weapon | Effect | SpriteFile | scene `Explosion.json` |
| DartMonkey/FanClubDart.weapon | Projectile | GraphicName | frame `dart_monkey_dart` |
| DartMonkey/Juggernaut.weapon | Projectile | SpriteFile | scene `JuggernautProjectile.json` |
| DartMonkey/SpikeOPult.weapon | Projectile | GraphicName | frame `spikeopult_ball` |
| DartMonkey/SuperMonkeyFanClub.weapon | Effect | SpriteFile | scene `GeneralShockwave.json` |
| DartMonkey/SuperMonkeyFanClub.weapon | Effect | SpriteFile | scene `SuperMonkeyFanclubSmallLightning.json` |
| DartMonkey/SuperMonkeyFanClub.weapon | Effect | SpriteFile | scene `SuperMonkeyFanclubLargeLightning.json` |
| DartMonkey/TripleDarts.weapon | Projectile | GraphicName | frame `dart_monkey_dart` |
| DartMonkey/TripleDarts.weapon | Effect | SpriteFile | scene `Explosion.json` |
| DartlingGun/BloonAreaDenialSystem.weapon | Projectile | GraphicName | frame `dartling_gun_rocket` |
| DartlingGun/BloonAreaDenialSystem.weapon | Effect | SpriteFile | scene `Explosion.json` |
| DartlingGun/DartlingGun.weapon | Projectile | GraphicName | frame `dart_monkey_dart` |
| DartlingGun/HydraRocketPods.weapon | Projectile | GraphicName | frame `dartling_gun_rocket` |
| DartlingGun/HydraRocketPods.weapon | Effect | SpriteFile | scene `Explosion.json` |
| DartlingGun/RocketStormRockets.weapon | Projectile | GraphicName | frame `dartling_gun_rocket` |
| DartlingGun/RocketStormRockets.weapon | Effect | SpriteFile | scene `Explosion.json` |
| DartlingGun/Tripod.weapon | AddChildSprite | SpriteName | scene `DartlingGun_tripod.json` |
| EconomyPower/EconomyPower_BetterSoil.weapon | Effect | SpriteFile | scene `EcoBoostAbility.json` |
| EconomyPower/EconomyPower_BetterSoil.weapon | Effect | SpriteFile | scene `tower_boost_effect.json` |
| EconomyPower/EconomyPower_BudgetBloons.weapon | Effect | SpriteFile | scene `EcoBoostAbility.json` |
| EconomyPower/EconomyPower_CashInjection.weapon | Effect | SpriteFile | scene `EcoBoostAbility.json` |
| EconomyPower/EconomyPower_CopyEco.weapon | Effect | SpriteFile | scene `EcoBoostAbility.json` |
| EconomyPower/EconomyPower_DualEcoBoost.weapon | Effect | SpriteFile | scene `EcoBoostAbility.json` |
| EconomyPower/EconomyPower_DualEcoBoost.weapon | Effect | SpriteFile | scene `tower_boost_effect.json` |
| EconomyPower/EconomyPower_EcoAmplifier.weapon | Effect | SpriteFile | scene `EcoBoostAbility.json` |
| EconomyPower/EconomyPower_EcoBoost.weapon | Effect | SpriteFile | scene `EcoBoostAbility.json` |
| EconomyPower/EconomyPower_FertileSoil.weapon | Effect | SpriteFile | scene `EcoBoostAbility.json` |
| EconomyPower/EconomyPower_FertileSoil.weapon | Effect | SpriteFile | scene `tower_boost_effect.json` |
| EconomyPower/EconomyPower_GeneticallyEnhancedCrops.weapon | Effect | SpriteFile | scene `EcoBoostAbility.json` |
| EconomyPower/EconomyPower_ImprovedEcoBoost.weapon | Effect | SpriteFile | scene `EcoBoostAbility.json` |
| EconomyPower/EconomyPower_RubberToGold.weapon | Effect | SpriteFile | scene `EcoBoostAbility.json` |
| EconomyPower/EconomyPower_SaltedWounds.weapon | Effect | SpriteFile | scene `EcoBoostAbility.json` |
| EconomyPower/EconomyPower_SuperEcoBoost.weapon | Effect | SpriteFile | scene `EcoBoostAbility.json` |
| ExplodingPineapple/ExplodingPineapple.weapon | TimerFire | CompoundSprite | scene `PineappleCountdown.json` |
| ExplodingPineapple/ExplodingPineapple.weapon | TimerFire | SpriteList | frame `pineapple` |
| ExplodingPineapple/ExplodingPineapple.weapon | Effect | SpriteFile | scene `Explosion.json` |
| GlueGunner/GlueGunner.weapon | Projectile | GraphicName | frame `glue_gunner_glue_yellow` |
| GlueGunner/GlueGunner.weapon | Effect | SpriteFile | scene `GlueSplatterEffect.json` |
| GlueGunner/GlueGunnerStrong.weapon | Projectile | GraphicName | frame `glue_gunner_glue_yellow` |
| GlueGunner/GlueGunnerStrong.weapon | Effect | SpriteFile | scene `GlueSplatterEffect.json` |
| GlueGunner/GlueGunnerStrongBottom.weapon | Projectile | GraphicName | frame `glue_gunner_glue_yellow` |
| GlueGunner/GlueGunnerStrongBottom.weapon | Effect | SpriteFile | scene `GlueSplatterEffect.json` |
| GlueGunner/GlueGunnerStrongTop.weapon | Projectile | GraphicName | frame `glue_gunner_glue_yellow` |
| GlueGunner/GlueGunnerStrongTop.weapon | Effect | SpriteFile | scene `GlueSplatterEffect.json` |
| GlueGunner/GlueOnTrack.weapon | Projectile | GraphicName | frame `track_glue` |
| GlueGunner/GlueStrike.weapon | Effect | SpriteFile | scene `GlueStrikeAbility.json` |
| HeliPilotAircraft/HeliPilot.weapon | Projectile | GraphicName | frame `dart_monkey_dart` |
| HeliPilotAircraft/MachineGun.weapon | Projectile | GraphicName | frame `dart_monkey_dart` |
| HeliPilotAircraft/RocketArrayClosest.weapon | Projectile | GraphicName | frame `dartling_gun_rocket` |
| HeliPilotAircraft/RocketArrayClosest.weapon | Effect | SpriteFile | scene `Explosion.json` |
| HeliPilotAircraft/RocketArrayFirst.weapon | Projectile | GraphicName | frame `dartling_gun_rocket` |
| HeliPilotAircraft/RocketArrayFirst.weapon | Effect | SpriteFile | scene `Explosion.json` |
| HeliPilotAircraft/RocketArrayLast.weapon | Projectile | GraphicName | frame `dartling_gun_rocket` |
| HeliPilotAircraft/RocketArrayLast.weapon | Effect | SpriteFile | scene `Explosion.json` |
| HeliPilotAircraft/RocketArrayStrongest.weapon | Projectile | GraphicName | frame `dartling_gun_rocket` |
| HeliPilotAircraft/RocketArrayStrongest.weapon | Effect | SpriteFile | scene `Explosion.json` |
| HeliPilotAircraft/VitalSupplies.weapon | Collectable | GraphicName | frame `banana_box` |
| HeliPilotAircraft/VitalSupplies.weapon | Effect | SpriteFile | scene `SupplyDropAbility.json` |
| IceTower/AbsoluteZero.weapon | Effect | SpriteFile | scene `AbsoluteZeroAbility.json` |
| IceTower/IceShards.weapon | Projectile | GraphicName | frame `ice_shard` |
| IceTower/IceTower.weapon | Effect | SpriteFile | scene `ice_shockwave.json` |
| MonkeyApprentice/Dragonbreath.weapon | Projectile | GraphicName | frame `monkey_apprentice_dragon_breath_01` |
| MonkeyApprentice/Dragonbreath.weapon | Effect | SpriteFile | scene `apprentice_dragon_breath.json` |
| MonkeyApprentice/Fireball.weapon | Projectile | SpriteFile | scene `MonkeyApprenticeFireballProjectile.json` |
| MonkeyApprentice/Fireball.weapon | Effect | SpriteFile | scene `Explosion.json` |
| MonkeyApprentice/MonkeyApprentice.weapon | Projectile | SpriteFile | scene `apprentice_projectile.json` |
| MonkeyApprentice/SeekingBolt.weapon | Projectile | SpriteFile | scene `apprentice_seeking_bolt.json` |
| MonkeyApprentice/SummonPhoenix.weapon | Effect | SpriteFile | scene `ROFEffect.json` |
| MonkeyApprentice/SummonPhoenix.weapon | Effect | SpriteFile | scene `GeneralShockwave.json` |
| MonkeyApprentice/Whirlwind.weapon | Projectile | SpriteFile | scene `WhirlwindProjectile.json` |
| MonkeyBuccaneer/CannonShip.weapon | Projectile | GraphicName | frame `bomb_tower_bomb_01` |
| MonkeyBuccaneer/CannonShip.weapon | Effect | SpriteFile | scene `Explosion.json` |
| MonkeyBuccaneer/GrapeShot.weapon | Projectile | GraphicName | frame `grape` |
| MonkeyBuccaneer/MOABTakedown.weapon | Harpoon | GraphicName | frame `buccaneer_monkey_pirates_harpoon` |
| MonkeyBuccaneer/MOABTakedown.weapon | Effect | SpriteFile | scene `MOABTakedownAbility.json` |
| MonkeyBuccaneer/MOABTakedown.weapon | Effect | SpriteFile | scene `GeneralShockwave.json` |
| MonkeyBuccaneer/MonkeyBuccaneer.weapon | Projectile | GraphicName | frame `dart_monkey_dart` |
| MonkeyBuccaneer/MonkeyBuccaneer.weapon | Projectile | SpriteFile | scene `MonkeyApprenticeFireballProjectile.json` |
| MonkeyEngineer/BloonTrap.weapon | Effect | SpriteFile | scene `engineer_trap_spawn.json` |
| MonkeyEngineer/BloonTrap.weapon | RBEProjectile | SpriteFile | scene `engineer_trap_compoundsprite.json` |
| MonkeyEngineer/BloonTrap.weapon | Effect | SpriteFile | scene `engineer_trap_pulsing_glow_compoundsprite.json` |
| MonkeyEngineer/BloonTrap.weapon | Effect | SpriteFile | scene `engineer_trap_open.json` |
| MonkeyEngineer/BloonTrap.weapon | Collectable | SpriteFile | scene `engineer_trap_full_compoundsprite.json` |
| MonkeyEngineer/BloonTrap.weapon | Effect | SpriteFile | scene `Explosion.json` |
| MonkeyEngineer/CleansingFoam.weapon | Projectile | SpriteFile | scene `engineer_foam_projectile.json` |
| MonkeyEngineer/CleansingFoam.weapon | Effect | SpriteFile | scene `engineer_foam_puddle_spawn.json` |
| MonkeyEngineer/CleansingFoam.weapon | Projectile | SpriteFile | scene `engineer_foam_puddle_static.json` |
| MonkeyEngineer/NailGun.weapon | Projectile | GraphicName | frame `engineer_nail` |
| MonkeyEngineer/Overclock.weapon | Effect | SpriteFile | scene `overclocked_tower.json` |
| MonkeyEngineer/SpawnTurret.weapon | Effect | SpriteFile | scene `engineer_sentry_spawn.json` |
| MonkeyEngineer/SpawnTurret.weapon | Effect | SpriteFile | scene `engineer_sentry_destruct.json` |
| MonkeyEngineer/SpawnTurret.weapon | Effect | SpriteFile | scene `engineer_sentry_spawn_red.json` |
| MonkeyEngineer/SpawnTurret.weapon | Effect | SpriteFile | scene `engineer_sentry_destruct_red.json` |
| MonkeyEngineerSentry/SentryGun.weapon | Projectile | GraphicName | frame `engineer_nail` |
| MonkeyEngineerSentry/SentryLegs.weapon | AddChildSprite | SpriteName | scene `engineer_sentry_tripod_compoundsprite.json` |
| MonkeyEngineerSentryTier4/SentryGunTier4.weapon | Projectile | GraphicName | frame `engineer_nail` |
| MonkeyEngineerSentryTier4/SentryLegs.weapon | AddChildSprite | SpriteName | scene `engineer_sentry_tripod_compoundsprite.json` |
| MonkeySub/MonkeySub.weapon | MonkeySub | DefaultSprite | scene `SubmarineBarrel.json` |
| MonkeySub/MonkeySub.weapon | Projectile | SpriteFile | scene `submarine_dart.json` |
| MonkeySub/MonkeySub.weapon | Projectile | SpriteFile | scene `submarineAirBurst.json` |
| MonkeySub/MonkeySubBallistic.weapon | MonkeySubBallistic | DefaultSprite | scene `SubmarineBallisticMissileFire.json` |
| MonkeySub/MonkeySubBallistic.weapon | Projectile | SpriteFile | scene `SubmarineBallisticMissile.json` |
| MonkeySub/MonkeySubBallistic.weapon | Effect | SpriteFile | scene `Explosion.json` |
| MonkeySub/MonkeySubFirstStrike.weapon | Projectile | SpriteFile | scene `SubmarineFirstStrikeMissile.json` |
| MonkeySub/MonkeySubFirstStrike.weapon | Effect | SpriteFile | scene `Explosion.json` |
| MonkeySub/MonkeySubFirstStrike.weapon | Effect | SpriteFile | scene `GeneralShockwave.json` |
| MonkeySub/MonkeySubPulse.weapon | Effect | SpriteFile | scene `SubmarineRadar.json` |
| MonkeyVillage/CallToArms.weapon | Effect | SpriteFile | scene `SupplyDropAbility.json` |
| MortarTower/MortarTower.weapon | Effect | SpriteFile | scene `Explosion.json` |
| MortarTower/PopAndAwe.weapon | Effect | SpriteFile | scene `PopAndAweAbility.json` |
| NinjaMonkey/DoubleShot.weapon | Projectile | GraphicName | frame `ninja_throwing_star` |
| NinjaMonkey/FlashBomb.weapon | Projectile | GraphicName | frame `bomb_tower_bomb_01` |
| NinjaMonkey/FlashBomb.weapon | Effect | SpriteFile | scene `Explosion.json` |
| NinjaMonkey/NinjaMonkey.weapon | Projectile | GraphicName | frame `ninja_throwing_star` |
| NinjaMonkey/ShadowDouble.weapon | Effect | SpriteFile | scene `black_smoke.json` |
| PhoenixPlane/PhoenixPlane.weapon | Projectile | GraphicName | frame `monkey_apprentice_dragon_breath_01` |
| PhoenixPlane/PhoenixPlane.weapon | Effect | SpriteFile | scene `apprentice_dragon_breath.json` |
| Power/ChainLightning2.weapon | Effect | SpriteFile | scene `chain_lightning_rod.json` |
| Power/CleansingBomb.weapon | Projectile | SpriteFile | scene `engineer_foam_projectile.json` |
| Power/CleansingBomb.weapon | Effect | SpriteFile | scene `engineer_foam_puddle_spawn.json` |
| Power/CleansingBomb.weapon | Projectile | SpriteFile | scene `engineer_foam_puddle_static.json` |
| Power/CleansingBomb.weapon | Effect | SpriteFile | scene `GlueStrikeAbility.json` |
| Power/Juggerlanche.weapon | Projectile | SpriteFile | scene `JuggernautProjectile.json` |
| Power/Kidnap.weapon | Effect | SpriteFile | scene `kidnap_smoke.json` |
| Power/MonkeyChill.weapon | Effect | SpriteFile | scene `snow_falling.json` |
| Power/MonkeyChill.weapon | Effect | SpriteFile | scene `AbsoluteZeroAbility.json` |
| Power/OrbitalStrike.weapon | Effect | SpriteFile | scene `Explosion.json` |
| Power/Purge.weapon | Effect | SpriteFile | scene `purge_wave_animation.json` |
| Power/TestWeapon.weapon | Effect | SpriteFile | scene `Explosion.json` |
| RoadSpikes/RoadSpikes.weapon | Projectile | SpriteFile | scene `HotTacks.json` |
| SabotagePower/SabotagePower_Cripple.weapon | Effect | SpriteFile | scene `SabotageBoostAbility.json` |
| SabotagePower/SabotagePower_Cripple.weapon | Effect | SpriteFile | scene `sabotage_boost_effect.json` |
| SabotagePower/SabotagePower_DeactivatedAbilities.weapon | Effect | SpriteFile | scene `SabotageBoostAbility.json` |
| SabotagePower/SabotagePower_DeactivatedAbilities.weapon | Effect | SpriteFile | scene `sabotage_map_edge_glow.json` |
| SabotagePower/SabotagePower_EcoChoke.weapon | Effect | SpriteFile | scene `SabotageBoostAbility.json` |
| SabotagePower/SabotagePower_EcoChoke.weapon | Effect | SpriteFile | scene `sabotage_map_edge_glow.json` |
| SabotagePower/SabotagePower_EcoNerf.weapon | Effect | SpriteFile | scene `SabotageBoostAbility.json` |
| SabotagePower/SabotagePower_EcoNerf.weapon | Effect | SpriteFile | scene `sabotage_map_edge_glow.json` |
| SabotagePower/SabotagePower_ExtraSlow.weapon | Effect | SpriteFile | scene `SabotageBoostAbility.json` |
| SabotagePower/SabotagePower_ExtraSlow.weapon | Effect | SpriteFile | scene `sabotage_boost_effect.json` |
| SabotagePower/SabotagePower_KnockOut.weapon | Effect | SpriteFile | scene `SabotageBoostAbility.json` |
| SabotagePower/SabotagePower_KnockOut.weapon | Effect | SpriteFile | scene `sabotage_boost_effect.json` |
| SabotagePower/SabotagePower_LongSlow.weapon | Effect | SpriteFile | scene `SabotageBoostAbility.json` |
| SabotagePower/SabotagePower_LongSlow.weapon | Effect | SpriteFile | scene `sabotage_boost_effect.json` |
| SabotagePower/SabotagePower_PowerLock.weapon | Effect | SpriteFile | scene `SabotageBoostAbility.json` |
| SabotagePower/SabotagePower_PowerLock.weapon | Effect | SpriteFile | scene `sabotage_map_edge_glow.json` |
| SabotagePower/SabotagePower_PriceGouge.weapon | Effect | SpriteFile | scene `SabotageBoostAbility.json` |
| SabotagePower/SabotagePower_PriceGouge.weapon | Effect | SpriteFile | scene `sabotage_map_edge_glow.json` |
| SabotagePower/SabotagePower_PriceGouge.weapon | Effect | SpriteFile | scene `sabotage_boost_effect.json` |
| SabotagePower/SabotagePower_SellFreeze.weapon | Effect | SpriteFile | scene `SabotageBoostAbility.json` |
| SabotagePower/SabotagePower_SellFreeze.weapon | Effect | SpriteFile | scene `sabotage_map_edge_glow.json` |
| SabotagePower/SabotagePower_Slow.weapon | Effect | SpriteFile | scene `SabotageBoostAbility.json` |
| SabotagePower/SabotagePower_Slow.weapon | Effect | SpriteFile | scene `sabotage_boost_effect.json` |
| SabotagePower/SabotagePower_TeamTowerStun.weapon | Effect | SpriteFile | scene `SabotageBoostAbility.json` |
| SabotagePower/SabotagePower_TeamTowerStun.weapon | Effect | SpriteFile | scene `sabotage_boost_effect.json` |
| SabotagePower/SabotagePower_TowerBlindness.weapon | Effect | SpriteFile | scene `SabotageBoostAbility.json` |
| SabotagePower/SabotagePower_TowerBlindness.weapon | Effect | SpriteFile | scene `sabotage_boost_effect.json` |
| SniperMonkey/SupplyDrop.weapon | Effect | SpriteFile | scene `SupplyDropAbility.json` |
| SpikeFactory/MOABSHREDR.weapon | Projectile | SpriteFile | scene `RoadTacks.json` |
| SpikeFactory/SpikeBall.weapon | Projectile | SpriteFile | scene `SpikedBalls.json` |
| SpikeFactory/SpikeFactory.weapon | Projectile | SpriteFile | scene `RoadTacks.json` |
| SpikeFactory/SpikeMines.weapon | Projectile | SpriteFile | scene `SpikedMines.json` |
| SpikeFactory/SpikeMines.weapon | Effect | SpriteFile | scene `Explosion.json` |
| SpikeFactory/SpikeStorm.weapon | Projectile | SpriteFile | scene `RoadTacks.json` |
| SpikeFactory/SpikeStorm.weapon | Effect | SpriteFile | scene `GeneralShockwave.json` |
| SuperMonkey/BloonAnnihilation.weapon | Effect | SpriteFile | scene `BloonAnnihilationAbility.json` |
| SuperMonkey/EvilTemple.weapon | Effect | SpriteFile | scene `SuperMonkeyFanclubLargeLightning.json` |
| SuperMonkey/EvilTemple.weapon | Effect | SpriteFile | scene `EvilMonkeyTempleAbility.json` |
| SuperMonkey/EvilTemple.weapon | Effect | SpriteFile | scene `GeneralShockwave.json` |
| SuperMonkey/RoboMonkey.weapon | Projectile | GraphicName | frame `dart_monkey_dart` |
| SuperMonkey/RoboMonkeyLeft.weapon | RoboMonkeyLeft | DefaultSprite | scene `SuperMonkeyRoboMonkeyLeftArm.json` |
| SuperMonkey/RoboMonkeyLeft.weapon | Projectile | GraphicName | frame `dart_monkey_dart` |
| SuperMonkey/RoboMonkeyRight.weapon | RoboMonkeyRight | DefaultSprite | scene `SuperMonkeyRoboMonkeyRightArm.json` |
| SuperMonkey/RoboMonkeyRight.weapon | Projectile | GraphicName | frame `dart_monkey_dart` |
| SuperMonkey/SunGod.weapon | Projectile | GraphicName | frame `supermonkey_sun_god_projectile` |
| SuperMonkey/SuperMonkey.weapon | Projectile | GraphicName | frame `dart_monkey_dart` |
| SuperMonkey/TechTerrorLeft.weapon | TechTerrorLeft | DefaultSprite | scene `SuperMonkeyTechTerrorLeftArm.json` |
| SuperMonkey/TechTerrorLeft.weapon | Projectile | GraphicName | frame `dart_monkey_dart` |
| SuperMonkey/TechTerrorRight.weapon | TechTerrorRight | DefaultSprite | scene `SuperMonkeyTechTerrorRightArm.json` |
| SuperMonkey/TechTerrorRight.weapon | Projectile | GraphicName | frame `dart_monkey_dart` |
| SuperMonkey/Temple.weapon | Projectile | SpriteFile | scene `temple_projectile.json` |
| SuperMonkey/Temple.weapon | Projectile | SpriteFile | scene `evil_temple_projectile.json` |
| SuperMonkey/TempleSacrifice.weapon | Sacrifice | SpriteFile | scene `SuperMonkeyTempleSpawn.json` |
| SuperMonkey/TempleSacrifice.weapon | Effect | SpriteFile | scene `GeneralShockwave.json` |
| SuperMonkey/TempleSacrifice.weapon | Effect | SpriteFile | scene `SuperMonkeyFanclubSmallLightning.json` |
| SuperMonkey/TempleSacrifice.weapon | AddChildSprite | SpriteName | scene `SuperMonkeyTemple.json` |
| SuperMonkey/templeExplosion1.weapon | Projectile | GraphicName | frame `monkey_temple_bomb_tower_projectile` |
| SuperMonkey/templeExplosion1.weapon | Effect | SpriteFile | scene `Explosion.json` |
| SuperMonkey/templeExplosion1.weapon | Effect | SpriteFile | scene `GeneralShockwave.json` |
| SuperMonkey/templeExplosion2.weapon | Projectile | GraphicName | frame `monkey_temple_bomb_tower_projectile` |
| SuperMonkey/templeExplosion2.weapon | Effect | SpriteFile | scene `Explosion.json` |
| SuperMonkey/templeExplosion2.weapon | Effect | SpriteFile | scene `GeneralShockwave.json` |
| SuperMonkey/templeExplosion3.weapon | Projectile | GraphicName | frame `monkey_temple_bomb_tower_projectile` |
| SuperMonkey/templeExplosion3.weapon | Effect | SpriteFile | scene `Explosion.json` |
| SuperMonkey/templeExplosion3.weapon | Effect | SpriteFile | scene `GeneralShockwave.json` |
| SuperMonkey/templeExplosion4.weapon | Projectile | GraphicName | frame `monkey_temple_bomb_tower_projectile` |
| SuperMonkey/templeExplosion4.weapon | Effect | SpriteFile | scene `Explosion.json` |
| SuperMonkey/templeExplosion4.weapon | Effect | SpriteFile | scene `GeneralShockwave.json` |
| SuperMonkey/templeExplosion5.weapon | Projectile | GraphicName | frame `monkey_temple_bomb_tower_projectile` |
| SuperMonkey/templeExplosion5.weapon | Effect | SpriteFile | scene `Explosion.json` |
| SuperMonkey/templeExplosion5.weapon | Effect | SpriteFile | scene `GeneralShockwave.json` |
| SuperMonkey/templeFreeze1.weapon | Projectile | GraphicName | frame `monkey_temple_ice_tower_projectile` |
| SuperMonkey/templeFreeze1.weapon | Effect | SpriteFile | scene `ice_explosion.json` |
| SuperMonkey/templeFreeze2.weapon | Projectile | GraphicName | frame `monkey_temple_ice_tower_projectile` |
| SuperMonkey/templeFreeze2.weapon | Effect | SpriteFile | scene `ice_explosion.json` |
| SuperMonkey/templeFreeze3.weapon | Projectile | GraphicName | frame `monkey_temple_ice_tower_projectile` |
| SuperMonkey/templeFreeze3.weapon | Effect | SpriteFile | scene `ice_explosion.json` |
| SuperMonkey/templeFreeze4.weapon | Projectile | GraphicName | frame `monkey_temple_ice_tower_projectile` |
| SuperMonkey/templeFreeze4.weapon | Effect | SpriteFile | scene `ice_explosion.json` |
| SuperMonkey/templeFreeze4.weapon | Effect | SpriteFile | scene `GeneralShockwave.json` |
| SuperMonkey/templeGlue1.weapon | Projectile | GraphicName | frame `monkey_temple_glue_tower_projectile` |
| SuperMonkey/templeGlue1.weapon | Effect | SpriteFile | scene `GlueSplatterEffect.json` |
| SuperMonkey/templeGlue2.weapon | Projectile | GraphicName | frame `monkey_temple_glue_tower_projectile` |
| SuperMonkey/templeGlue2.weapon | Effect | SpriteFile | scene `GlueSplatterEffect.json` |
| SuperMonkey/templeGlue3.weapon | Projectile | GraphicName | frame `monkey_temple_glue_tower_projectile` |
| SuperMonkey/templeGlue3.weapon | Effect | SpriteFile | scene `GlueSplatterEffect.json` |
| SuperMonkey/templeGlue4.weapon | Projectile | GraphicName | frame `monkey_temple_glue_tower_projectile` |
| SuperMonkey/templeGlue4.weapon | Effect | SpriteFile | scene `GlueSplatterEffect.json` |
| SuperMonkey/templeGlue5.weapon | Projectile | GraphicName | frame `monkey_temple_glue_tower_projectile` |
| SuperMonkey/templeGlue5.weapon | Effect | SpriteFile | scene `GlueSplatterEffect.json` |
| SuperMonkey/templeSharp1.weapon | Projectile | GraphicName | frame `monkey_temple_supermonkey_projectile` |
| SuperMonkey/templeSharp2.weapon | Projectile | GraphicName | frame `monkey_temple_supermonkey_projectile` |
| SuperMonkey/templeSharp3.weapon | Projectile | GraphicName | frame `monkey_temple_supermonkey_projectile` |
| SuperMonkey/templeSharp4.weapon | Projectile | GraphicName | frame `monkey_temple_supermonkey_projectile` |
| SuperMonkey/templeSharp5.weapon | Projectile | GraphicName | frame `monkey_temple_supermonkey_projectile` |
| SuperMonkey/templeWind1.weapon | Projectile | SpriteFile | scene `WhirlwindProjectile.json` |
| SuperMonkey/templeWind2.weapon | Projectile | SpriteFile | scene `WhirlwindProjectile.json` |
| SuperMonkey/templeWind3.weapon | Projectile | SpriteFile | scene `WhirlwindProjectile.json` |
| SuperMonkey/templeWind4.weapon | Projectile | SpriteFile | scene `WhirlwindProjectile.json` |
| SuperMonkey/templeWind5.weapon | Projectile | SpriteFile | scene `WhirlwindProjectile.json` |
| SupplyDropPlane/SupplyDropPlane.weapon | Collectable | GraphicName | frame `banana_box` |
| TackTower/BladeMaelstrom.weapon | Projectile | GraphicName | frame `monkey_temple_supermonkey_projectile` |
| TackTower/BladeMaelstrom.weapon | Effect | SpriteFile | scene `MaelstromAbility.json` |
| TackTower/RingOfFire.weapon | Effect | SpriteFile | scene `ROFEffect.json` |
| TackTower/TackTower.weapon | Projectile | GraphicName | frame `tack_shooter_tack` |
| TestAircraft/MonkeyAce.weapon | Projectile | GraphicName | frame `dart_monkey_dart` |
| TestAircraft/TestAircraft.weapon | Projectile | GraphicName | frame `spikeopult_ball` |
| TestTower/TestWeapon.weapon | TestWeapon | ProjectileGraphic | frame `spike_ball` |
| TowerPower/TowerPower_BigBloonBeatdown.weapon | Effect | SpriteFile | scene `tower_boost_effect.json` |
| TowerPower/TowerPower_BigBloonBeatdown.weapon | Effect | SpriteFile | scene `TowerBoostAbility.json` |
| TowerPower/TowerPower_BigBloonBuster.weapon | Effect | SpriteFile | scene `tower_boost_effect.json` |
| TowerPower/TowerPower_BigBloonBuster.weapon | Effect | SpriteFile | scene `TowerBoostAbility.json` |
| TowerPower/TowerPower_BigBloonSlow.weapon | Effect | SpriteFile | scene `tower_boost_effect.json` |
| TowerPower/TowerPower_BigBloonSlow.weapon | Effect | SpriteFile | scene `TowerBoostAbility.json` |
| TowerPower/TowerPower_Boost.weapon | Effect | SpriteFile | scene `tower_boost_effect.json` |
| TowerPower/TowerPower_Boost.weapon | Effect | SpriteFile | scene `TowerBoostAbility.json` |
| TowerPower/TowerPower_CamoShred.weapon | Effect | SpriteFile | scene `tower_boost_effect.json` |
| TowerPower/TowerPower_CamoShred.weapon | Effect | SpriteFile | scene `TowerBoostAbility.json` |
| TowerPower/TowerPower_DamageBoost.weapon | Effect | SpriteFile | scene `tower_boost_effect.json` |
| TowerPower/TowerPower_DamageBoost.weapon | Effect | SpriteFile | scene `TowerBoostAbility.json` |
| TowerPower/TowerPower_Empowered.weapon | Effect | SpriteFile | scene `tower_boost_effect.json` |
| TowerPower/TowerPower_Empowered.weapon | Effect | SpriteFile | scene `TowerBoostAbility.json` |
| TowerPower/TowerPower_ImprovedBoost.weapon | Effect | SpriteFile | scene `tower_boost_effect.json` |
| TowerPower/TowerPower_ImprovedBoost.weapon | Effect | SpriteFile | scene `TowerBoostAbility.json` |
| TowerPower/TowerPower_IntenseBoost.weapon | Effect | SpriteFile | scene `tower_boost_effect.json` |
| TowerPower/TowerPower_IntenseBoost.weapon | Effect | SpriteFile | scene `TowerBoostAbility.json` |
| TowerPower/TowerPower_LongBoost.weapon | Effect | SpriteFile | scene `tower_boost_effect.json` |
| TowerPower/TowerPower_LongBoost.weapon | Effect | SpriteFile | scene `TowerBoostAbility.json` |
| TowerPower/TowerPower_MegaBoost.weapon | Effect | SpriteFile | scene `TowerBoostAbility.json` |
| TowerPower/TowerPower_PopBoost.weapon | Effect | SpriteFile | scene `tower_boost_effect.json` |
| TowerPower/TowerPower_PopBoost.weapon | Effect | SpriteFile | scene `TowerBoostAbility.json` |
| TowerPower/TowerPower_RangeBoost.weapon | Effect | SpriteFile | scene `tower_boost_effect.json` |
| TowerPower/TowerPower_RangeBoost.weapon | Effect | SpriteFile | scene `TowerBoostAbility.json` |
| TowerPower/TowerPower_Snipe.weapon | Effect | SpriteFile | scene `bloon_snipe.json` |
| TrackPower_BestBundles/TrackPower_BestBundles.weapon | Projectile | SpriteFile | scene `BestBundles.json` |
| TrackPower_BetterBundles/TrackPower_BetterBundles.weapon | Projectile | SpriteFile | scene `BetterBundles.json` |
| TrackPower_EvenBetterBundles/TrackPower_EvenBetterBundles.weapon | Projectile | SpriteFile | scene `EvenBetterBundles.json` |
| TrackPower_ExplodingMegaPineapples/TrackPower_ExplodingMegaPineapples.weapon | TimerFire | CompoundSprite | scene `PineappleArmed.json` |
| TrackPower_ExplodingMegaPineapples/TrackPower_ExplodingMegaPineapples.weapon | TimerFire | SpriteList | frame `pineapple` |
| TrackPower_ExplodingMegaPineapples/TrackPower_ExplodingMegaPineapples.weapon | Effect | SpriteFile | scene `Explosion.json` |
| TrackPower_GlueStorm/TrackPower_GlueStorm.weapon | Effect | SpriteFile | scene `TrackBoostAbility.json` |
| TrackPower_GlueStorm/TrackPower_GlueStorm.weapon | Effect | SpriteFile | scene `GlueStrikeAbility.json` |
| TrackPower_Juggerlanche/TrackPower_Juggerlanche.weapon | Projectile | SpriteFile | scene `JuggernautProjectile.json` |
| TrackPower_Juggerlanche/TrackPower_Juggerlanche.weapon | Effect | SpriteFile | scene `TrackBoostAbility.json` |
| TrackPower_LightningBolts/TrackPower_LightningBolts.weapon | Effect | SpriteFile | scene `chain_lightning_rod.json` |
| TrackPower_LotsOfGlue/TrackPower_LotsOfGlue.weapon | Projectile | GraphicName | frame `track_glue` |
| TrackPower_MonkeyAcid/TrackPower_MonkeyAcid.weapon | Projectile | GraphicName | frame `glue_splat_green` |
| TrackPower_MonkeyGlue/TrackPower_MonkeyGlue.weapon | Projectile | GraphicName | frame `glue_splat` |
| TrackPower_RedHotSpikes/TrackPower_RedHotSpikes.weapon | Projectile | SpriteFile | scene `HotTacks.json` |
| TrackPower_Shield/TrackPower_Shield.weapon | ParticleEffect | SpriteFile | scene `sparkle_shared` |
| TrackPower_Shield/TrackPower_Shield.weapon | Effect | SpriteFile | scene `TrackBoostAbility.json` |
| TrackPower_Shield/TrackPower_Shield.weapon | RBEProjectile | SpriteFile | scene `shield.json` |
| TrackPower_Shield/TrackPower_Shield.weapon | Effect | SpriteFile | scene `shield_break.json` |
| TrackPower_SpikeStorm/TrackPower_SpikeStorm.weapon | Effect | SpriteFile | scene `TrackBoostAbility.json` |
| TrackPower_SpikeStorm/TrackPower_SpikeStorm.weapon | Projectile | SpriteFile | scene `HotTacks.json` |
| TrackPower_SpikeStorm/TrackPower_SpikeStorm.weapon | Effect | SpriteFile | scene `GeneralShockwave.json` |

### Appendix C. Upgrades that change weapons or graphics (UpgradeDefinitions)

| Tower | Upgrade | Weapon slot swaps (`TowerUpgrade.Weapons`) | Graphic changes in `WeaponUpgrade` |
|---|---|---|---|
| BananaFarm | Banana Research Facility |  | GraphicName=`banana_box` |
| BananaFarm | Monkey Bank | slot 0 -> ``, slot 1 -> `MonkeyBank.weapon`, slot 2 -> `MonkeyBankIncome.weapon` |  |
| Bloonchipper | Heavy Duty Suction | slot 0 -> `BloonchipperLead.weapon` |  |
| Bloonchipper | Super Wide Funnel | slot 0 -> `BloonchipperMoab.weapon` |  |
| Bloonchipper | Omni-Shredder | slot 0 -> `BloonchipperZomg.weapon` |  |
| Bloonchipper | Supa-Vac | slot 2 -> `BloonchipperSupaVac.weapon` |  |
| BombTower | Cluster Bombs | slot 0 -> `ClusterBombs.weapon` |  |
| BombTower | Missile Launcher |  | SpriteFile=`BombTowerMissile.json` |
| BombTower | MOAB Mauler | slot 0 -> `MOABMauler.weapon` | SpriteFile=`BombTowerMaulerProjectile.json` |
| BombTower | MOAB Assassin | slot 1 -> `MOABAssassin.weapon` | SpriteFile=`BombTowerAssassinProjectile.json` |
| BoomerangThrower | Glaive Thrower |  | GraphicName=`glaive` |
| BoomerangThrower | Glaive Riccochet | slot 0 -> `GlaiveRiccochet.weapon` | GraphicName=`glaive_red` |
| BoomerangThrower | Glaive Lord | slot 1 -> `GlaiveLord.weapon` |  |
| BoomerangThrower | Red Hot Rangs |  | GraphicName=`boomerang_red`, GraphicName=`glaive_red` |
| BoomerangThrower | Turbo Charge | slot 2 -> `TurboCharge.weapon` |  |
| CobraMonkey | Wired Funds | slot 2 -> `CobraMonkeyWiredFunds.weapon` | DefaultSprite=`Cobra_Attrition_Right.json`, DefaultSprite=`Cobra_Attrition_Left.json` |
| CobraMonkey | Bloon Adjustment |  | DefaultSprite=`Cobra_DoubleTap_BloonAdjustment_Right.json`, DefaultSprite=`Cobra_DoubleTap_BloonAdjustment_Left.json`, DefaultSprite=`` |
| CobraMonkey | Monkey Stim | slot 3 -> `CobraMonkeyBoostReducer.weapon` | DefaultSprite=`Cobra_DoubleTap_MonkeyStim_Right.json`, DefaultSprite=`Cobra_DoubleTap_MonkeyStim_Left.json` |
| CobraMonkey | Offensive Push | slot 1 -> `CobraMonkey.weapon`, slot 4 -> `CobraMonkeyBloonRoundReducer.weapon` | DefaultSprite=`Cobra_OffensivePush_Right.json`, DefaultSprite=`Cobra_OffensivePush_Left.json` |
| CobraMonkey | Double Tap |  | DefaultSprite=`Cobra_DoubleTap_Right.json`, DefaultSprite=`Cobra_DoubleTap_Left.json`, DefaultSprite=`Cobra_DoubleTap_BloonAdjustment_Right.json`, DefaultSprite=`Cobra_DoubleTap_BloonAdjustment_Left.json`, DefaultSprite=`Cobra_DoubleTap_MonkeyStim_Right.json`, DefaultSprite=`Cobra_DoubleTap_MonkeyStim_Left.json`, DefaultSprite=`Cobra_OffensivePush_Right.json`, DefaultSprite=`Cobra_OffensivePush_Left.json` |
| CobraMonkey | Attrition | slot 5 -> `CobraMonkeyLifeVampire.weapon` | DefaultSprite=`Cobra_Attrition_Right.json`, DefaultSprite=`Cobra_Attrition_Left.json`, DefaultSprite=`Cobra_DoubleTap_BloonAdjustment_Right.json`, DefaultSprite=`Cobra_DoubleTap_BloonAdjustment_Left.json` |
| CobraMonkey | Finish Him! | slot 1 -> ``, slot 3 -> `CobraMonkeyBoostReducer.weapon` | DefaultSprite=`` |
| CobraMonkey | Misdirection | slot 7 -> `CobraMonkeyMisdirection.weapon` |  |
| DartMonkey | Spike-O-Pult | slot 0 -> `SpikeOPult.weapon` |  |
| DartMonkey | Juggernaut | slot 0 -> `Juggernaut.weapon` |  |
| DartMonkey | Triple Darts | slot 0 -> `TripleDarts.weapon` |  |
| DartMonkey | Super Monkey Fan Club | slot 2 -> `SuperMonkeyFanClub.weapon` |  |
| DartlingGun | Laser Cannon |  | GraphicName=`dartling_gun_laser` |
| DartlingGun | Ray Of Doom | slot 0 -> `RayOfDoom.weapon` |  |
| DartlingGun | Hydra Rocket Pods | slot 0 -> `HydraRocketPods.weapon` |  |
| DartlingGun | Bloon Area Denial System | slot 0 -> `BloonAreaDenialSystem.weapon`, slot 2 -> `RocketStorm.weapon`, slot 3 -> `RocketStormRockets.weapon` |  |
| GlueGunner | Bloon Dissolver | slot 0 -> `GlueGunnerStrongTop.weapon` | GraphicName=`glue_gunner_glue_green`, SpriteFile=`GreenGlueSplatterEffect.json` |
| GlueGunner | Glue Hose | slot 0 -> `GlueGunnerStrongBottom.weapon` |  |
| GlueGunner | Glue Striker | slot 1 -> `GlueStrike.weapon` |  |
| HeliPilot | Razor Rotors | slot 1 -> `RazorRotors.weapon` |  |
| HeliPilot | Apache Dartship | slot 2 -> `RocketArrayFirst.weapon`, slot 3 -> `RocketArrayLast.weapon`, slot 4 -> `RocketArrayClosest.weapon`, slot 5 -> `RocketArrayStrongest.weapon`, slot 6 -> `MachineGun.weapon` |  |
| HeliPilot | Downdraft | slot 6 -> `Downdraft.weapon` |  |
| HeliPilot | Support Chinook | slot 7 -> `Redeploy.weapon`, slot 8 -> `VitalSupplies.weapon` |  |
| IceTower | Arctic Wind | slot 1 -> `ArcticWind.weapon` |  |
| IceTower | Absolute Zero | slot 2 -> `AbsoluteZero.weapon` |  |
| MonkeyAce | Spectre | slot 0 -> ``, slot 1 -> ``, slot 2 -> `SpectreDart.weapon`, slot 3 -> `SpectreBomb.weapon` |  |
| MonkeyAce | Pineapple Present | slot 4 -> `PineapplePresent.weapon` |  |
| MonkeyAce | Operation: Dart Storm | slot 0 -> ``, slot 1 -> `DartStorm.weapon` |  |
| MonkeyAce | Ground Zero | slot 5 -> `GroundZero.weapon` |  |
| MonkeyApprentice | Intense Magic |  | SpriteFile=`MonkeyApprenticeIntenseMagicProjectile.json` |
| MonkeyApprentice | Lightning Bolt | slot 1 -> `ChainLightning.weapon` |  |
| MonkeyApprentice | Summon Whirlwind | slot 2 -> `Whirlwind.weapon` |  |
| MonkeyApprentice | Tempest Tornado |  | SpriteFile=`TempestTornadoProjectile.json` |
| MonkeyApprentice | Fireball | slot 3 -> `Fireball.weapon` |  |
| MonkeyApprentice | Dragon's Breath | slot 4 -> `Dragonbreath.weapon` |  |
| MonkeyApprentice | Summon Phoenix | slot 5 -> `SummonPhoenix.weapon` |  |
| MonkeyBuccaneer | Aircraft Carrier | slot 0 -> ``, slot 5 -> `MonkeyBuccaneerAircraft.weapon` |  |
| MonkeyBuccaneer | Grape Shot | slot 1 -> `GrapeShot.weapon` |  |
| MonkeyBuccaneer | Crows Nest | slot 4 -> `CrowsNest.weapon` |  |
| MonkeyBuccaneer | Cannon Ship | slot 2 -> `CannonShip.weapon` |  |
| MonkeyBuccaneer | Monkey Pirates | slot 3 -> `MOABTakedown.weapon` |  |
| MonkeyEngineer | Cleansing Foam | slot 2 -> `CleansingFoam.weapon` |  |
| MonkeyEngineer | Bloon Trap | slot 3 -> `BloonTrap.weapon` |  |
| MonkeyEngineer | Overclock | slot 4 -> `Overclock.weapon` |  |
| MonkeySub | Barbed Darts |  | SpriteFile=`barbed_dart.json` |
| MonkeySub | Submerge and Support | slot 4 -> `MonkeySubPulse.weapon`, slot 7 -> `MonkeySubSubmerge.weapon` | DefaultSprite=`SubmarineNoBarrelA.json`, DefaultSprite=`SubmarineNoBarrelB.json` |
| MonkeySub | Reactor | slot 5 -> `MonkeySubSupport.weapon`, slot 6 -> `MonkeySubRadioactive.weapon` |  |
| MonkeySub | Twin Guns | slot 1 -> `MonkeySub.weapon` | DefaultSprite=`SubmarineBarrelA.json`, DefaultSprite=`SubmarineBarrelB.json`, DefaultSprite=`SubmarineNoBarrelA.json`, DefaultSprite=`SubmarineNoBarrelB.json` |
| MonkeySub | Airburst Darts |  | SpriteFile=`` |
| MonkeySub | Ballistic Missile | slot 2 -> `MonkeySubBallistic.weapon` | DefaultSprite=`SubmarineBallisticGunA.json`, DefaultSprite=`SubmarineBallisticGunB.json` |
| MonkeySub | First Strike Capability | slot 3 -> `MonkeySubFirstStrike.weapon` | DefaultSprite=`SubmarineNoBarrelA.json`, DefaultSprite=`SubmarineNoBarrelB.json`, DefaultSprite=`SubmarineFirstStrikeBallisticMissileFire.json` |
| MonkeyVillage | Energy Beacon | slot 1 -> `EnergyBeacon.weapon` |  |
| MonkeyVillage | MIB Call To Arms | slot 2 -> `CallToArms.weapon` |  |
| MortarTower | Artillery Battery | slot 1 -> `PopAndAwe.weapon` |  |
| NinjaMonkey | Double Shot | slot 0 -> `DoubleShot.weapon` |  |
| NinjaMonkey | Flash Bomb | slot 1 -> `FlashBomb.weapon` |  |
| NinjaMonkey | Sabotage Supply Lines | slot 2 -> `SabotageSupplyLines.weapon` |  |
| SniperMonkey | Supply Drop | slot 1 -> `SupplyDrop.weapon` |  |
| SpikeFactory | White Hot Spikes |  | SpriteFile=`HotTacks.json` |
| SpikeFactory | Spiked Ball Factory | slot 0 -> `SpikeBall.weapon` | SpriteFile=`SpikedBalls.json` |
| SpikeFactory | Spiked Mines | slot 0 -> ``, slot 2 -> `SpikeMines.weapon` | SpriteFile=`SpikedMines.json` |
| SpikeFactory | MOAB-SHREDR Spikes | slot 0 -> ``, slot 1 -> `MOABSHREDR.weapon` |  |
| SpikeFactory | Spike Storm | slot 3 -> `SpikeStorm.weapon` |  |
| SuperMonkey | Laser Blasts |  | GraphicName=`supermonkey_laser_vision_projectile_single` |
| SuperMonkey | Plasma Blasts |  | GraphicName=`supermonkey_plasma_vision_projectile` |
| SuperMonkey | Sun God | slot 0 -> ``, slot 1 -> `SunGod.weapon` | GraphicName=`supermonkey_sun_god_projectile` |
| SuperMonkey | Temple Of The Monkey God | slot 1 -> ``, slot 7 -> `Temple.weapon`, slot 8 -> `EvilTemple.weapon`, slot 9 -> `TempleSacrifice.weapon`, slot 10 -> `templeExplosion1.weapon`, slot 11 -> `templeExplosion2.weapon`, slot 12 -> `templeExplosion3.weapon`, slot 13 -> `templeExplosion4.weapon`, slot 14 -> `templeExplosion5.weapon`, slot 15 -> `templeFreeze1.weapon`, slot 16 -> `templeFreeze2.weapon`, slot 17 -> `templeFreeze3.weapon`, slot 18 -> `templeFreeze4.weapon`, slot 19 -> `templeFreeze5.weapon`, slot 20 -> `templeGlue1.weapon`, slot 21 -> `templeGlue2.weapon`, slot 22 -> `templeGlue3.weapon`, slot 23 -> `templeGlue4.weapon`, slot 24 -> `templeGlue5.weapon`, slot 25 -> `templeSharp1.weapon`, slot 26 -> `templeSharp2.weapon`, slot 27 -> `templeSharp3.weapon`, slot 28 -> `templeSharp4.weapon`, slot 29 -> `templeSharp5.weapon`, slot 30 -> `templeWind1.weapon`, slot 31 -> `templeWind2.weapon`, slot 32 -> `templeWind3.weapon`, slot 33 -> `templeWind4.weapon`, slot 34 -> `templeWind5.weapon` |  |
| SuperMonkey | Robo Monkey | slot 0 -> ``, slot 2 -> `RoboMonkeyLeft.weapon`, slot 3 -> `RoboMonkeyRight.weapon` |  |
| SuperMonkey | Technological Terror | slot 2 -> ``, slot 3 -> ``, slot 4 -> `TechTerrorLeft.weapon`, slot 5 -> `TechTerrorRight.weapon`, slot 6 -> `BloonAnnihilation.weapon` | GraphicName=`supermonkey_tech_terror_projectile` |
| TackTower | Ring Of Fire | slot 0 -> `RingOfFire.weapon` |  |
| TackTower | Blade Shooter |  | GraphicName=`monkey_temple_supermonkey_projectile` |
| TackTower | Blade Maelstrom | slot 1 -> `BladeMaelstrom.weapon` |  |

### Appendix D. Default weapons per tower (TowerDefinitions `DefaultWeapons`)

| Tower | DefaultWeapons |
|---|---|
| AcePlane | `MonkeyAce.weapon`, ``, ``, ``, ``, ``, `MonkeyAceStrafe.weapon` |
| AircraftCarrier | `AircraftCarrier.weapon`, `AircraftCarrierStrafe.weapon` |
| BananaFarm | `BananaFarm.weapon` |
| Bloonchipper | `Bloonchipper.weapon`, `BloonchipperCollect.weapon` |
| BombTower | `BombTower.weapon`, ``, `DoubleRange.weapon` |
| BoomerangThrower | `BoomerangThrower.weapon` |
| CobraMonkey | `CobraMonkey.weapon` |
| DartMonkey | `DartMonkey.weapon`, `FanClubDart.weapon` |
| DartlingGun | `DartlingGun.weapon`, `Tripod.weapon` |
| ExplodingPineapple | `ExplodingPineapple.weapon` |
| GlueGunner | `GlueGunner.weapon`, ``, `GlueOnTrack.weapon` |
| HeliPilotAircraft | `HeliPilot.weapon` |
| IceTower | `IceTower.weapon`, ``, ``, `IceShards.weapon`, `ViralFrost.weapon` |
| MonkeyApprentice | `MonkeyApprentice.weapon`, ``, ``, ``, ``, ``, `SeekingBolt.weapon` |
| MonkeyBuccaneer | `MonkeyBuccaneer.weapon` |
| MonkeyEngineer | `SpawnTurret.weapon`, `NailGun.weapon` |
| MonkeyEngineerSentry | `SentryGun.weapon`, `SentryLegs.weapon` |
| MonkeyEngineerSentryTier4 | `SentryGunTier4.weapon`, `SentryLegs.weapon` |
| MonkeyFarmer | `MonkeyFarmer.weapon`, `MonkeyFarmer.weapon` |
| MonkeySub | `MonkeySub.weapon` |
| MonkeyVillage | `MonkeyVillage.weapon` |
| MortarTower | `MortarTower.weapon` |
| NinjaMonkey | `NinjaMonkey.weapon`, ``, ``, ``, `ShadowDouble.weapon` |
| PhoenixPlane | `PhoenixPlane.weapon` |
| RoadSpikes | `RoadSpikes.weapon` |
| RoboFarmer | `RoboFarmer.weapon`, `RoboFarmer.weapon` |
| SniperMonkey | `SniperMonkey.weapon` |
| SpikeFactory | `SpikeFactory.weapon` |
| SuperMonkey | `SuperMonkey.weapon` |
| SupplyDropPlane | `SupplyDropPlane.weapon` |
| TackTower | `TackTower.weapon` |
| TestTower | `TestWeapon.weapon` |
| TrackPower_BestBundles | `TrackPower_BestBundles.weapon` |
| TrackPower_BetterBundles | `TrackPower_BetterBundles.weapon` |
| TrackPower_EvenBetterBundles | `TrackPower_EvenBetterBundles.weapon` |
| TrackPower_ExplodingMegaPineapples | `TrackPower_ExplodingMegaPineapples.weapon` |
| TrackPower_GlueStorm | `TrackPower_GlueStorm.weapon` |
| TrackPower_Juggerlanche | `TrackPower_Juggerlanche.weapon` |
| TrackPower_LightningBolts | `TrackPower_LightningBolts.weapon` |
| TrackPower_LotsOfGlue | `TrackPower_LotsOfGlue.weapon` |
| TrackPower_MonkeyAcid | `TrackPower_MonkeyAcid.weapon` |
| TrackPower_MonkeyGlue | `TrackPower_MonkeyGlue.weapon` |
| TrackPower_RedHotSpikes | `TrackPower_RedHotSpikes.weapon` |
| TrackPower_Shield | `TrackPower_Shield.weapon` |
| TrackPower_SpikeStorm | `TrackPower_SpikeStorm.weapon` |
