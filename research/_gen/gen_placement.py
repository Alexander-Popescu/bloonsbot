import sys, os, json, math
ROOT = "/Users/alex/Documents/Programming Projects/bloonsBot"
sys.path.insert(0, ROOT + "/tools")
import decode_mask as dm  # noqa: E402

OUT = ROOT + "/research/maps/placement.md"
TRACK = {t[1]: t[2] for t in json.load(open(ROOT + "/game_data/Assets/JSON/tracklist.json"))["Tracks"]}


def valid_centres(m, r, kind):
    """Integer centres where a circle tower of radius r passes the mask test (fast, same rule as dm.mask_allows)."""
    W, H = m.w, m.h
    if kind == "land":
        bad = [1 if (v & (dm.BLOCK | dm.WATER)) else 0 for v in m.px]
    else:
        bad = [1 if ((v & dm.BLOCK) or not (v & dm.WATER)) else 0 for v in m.px]
    pre = []
    for y in range(H):
        row = [0]
        s = 0
        for x in range(W):
            s += bad[y * W + x]
            row.append(s)
        pre.append(row)
    spans = []
    ri = int(r)
    for dy in range(-ri, ri + 1):
        rem = r * r - dy * dy
        if rem < 0:
            continue
        spans.append((dy, int(math.floor(math.sqrt(rem) + 1e-9))))
    ok = bytearray(W * H)
    for cy in range(H):
        if cy - r < 0 or cy + r >= H:
            continue
        for cx in range(W):
            if cx - r < 0 or cx + r >= W:
                continue
            good = True
            for dy, hw in spans:
                row = pre[cy + dy]
                if row[cx + hw + 1] - row[cx - hw]:
                    good = False
                    break
            if good:
                ok[cy * W + cx] = 1
    return ok


def edt_to(m, bits):
    """Exact Euclidean distance (px) from each pixel to nearest pixel having `bits` (Felzenszwalb 1D x2)."""
    W, H = m.w, m.h
    INF = 1e12

    def d1(f):
        n = len(f)
        v = [0] * n; z = [0.0] * (n + 1); d = [0.0] * n
        k = 0; v[0] = 0; z[0] = -INF; z[1] = INF
        for q in range(1, n):
            while True:
                s = ((f[q] + q * q) - (f[v[k]] + v[k] * v[k])) / (2 * q - 2 * v[k])
                if s <= z[k]:
                    k -= 1
                else:
                    break
            k += 1; v[k] = q; z[k] = s; z[k + 1] = INF
        k = 0
        for q in range(n):
            while z[k + 1] < q:
                k += 1
            d[q] = (q - v[k]) ** 2 + f[v[k]]
        return d
    g = [[0.0 if (m.px[y * W + x] & bits) else INF for x in range(W)] for y in range(H)]
    cols = []
    for x in range(W):
        cols.append(d1([g[y][x] for y in range(H)]))
    out = [0.0] * (W * H)
    for y in range(H):
        row = d1([cols[x][y] for x in range(W)])
        for x in range(W):
            out[y * W + x] = math.sqrt(row[x])
    return out


rows = []
for name in sorted(os.listdir(dm.LEVEL_DIR)):
    if not os.path.isdir(os.path.join(dm.LEVEL_DIR, name)):
        continue
    for side in ("left", "right"):
        m = dm.load(name, side)
        land8 = valid_centres(m, 8.0, "land")
        land12 = valid_centres(m, 12.0, "land")
        wat10 = valid_centres(m, 10.0, "water")
        dist = edt_to(m, dm.PATH)
        ds = [dist[i] for i in range(m.w * m.h) if land8[i]]
        n = m.w * m.h
        rows.append((name, side, 100 * sum(land8) / n, 100 * sum(land12) / n, 100 * sum(wat10) / n,
                     min(ds) if ds else None))
        # spot-check fast rule against the reference implementation
        t = {"in_water": False, "on_land": True, "on_path": False, "anywhere": False, "can_be_overlapped": False,
             "use_radius": True, "radius": 8.0, "w": 0, "h": 0}
        for (x, y) in [(40, 40), (120, 160), (200, 280), (9, 9), (231, 311)]:
            assert bool(land8[y * m.w + x]) == dm.mask_allows(m, t, x, y), (name, side, x, y)

L = []
w = L.append
w("# Tower placement rules (Bloons TD Battles, Steam/macOS 6.24)")
w("")
w("Everything below was read from the game data and the game binary (`BTDB-Steam`, x86_64, read-only `objdump`/`nm`; addresses given). "
  "`tools/decode_mask.py` implements the mask format and the mask/overlap rules exactly as described; it is the reference implementation for the bot. "
  "Anything not confirmed in code is marked **UNKNOWN**.")
w("")
w("## 1. Coordinate system and scaling")
w("")
w("* Each player side has its own **240 × 320 frame** (mask px): origin top-left, x right, y down. The `.mask` (header 240×320) and the `.path` waypoints "
  "share it: `CPathManager::Load` is given the same origin as the mask (`CMap::Load` 0x100227c58–0x100227d69).")
w("* `CMap::Load(name, flag, RectStruct sideRect, eSide, …)` (0x100227926) stores `sideRect` as the map bounds (`CMap+0x68`, layout "
  "{left, right, top, bottom}). It places the mask at **origin = ((left+right)/2, bottom/2) − (W/2, H/2)**, i.e. centred in the side rect "
  "(constants 0.5 @0x100b0da70, −0.5 @0x100b10500). Mask px = logical position − origin.")
w("* Before any mask test `CMap::CanPlaceTower` **divides the tower position and radius by `CGlobalVariables::Instance()+0x2c`** (0x1002274b5–0x1002274f7). "
  "This is a runtime scale factor whose value is UNKNOWN (it is not in the data). The same divisor appears in `CMap::CalculateMapVisibleSize`.")
w("* Inference (not verified): the logical playfield is two 240×320 sides side by side (480×320, the original iPhone resolution), with the left side's origin "
  "at (0,0) and the right side's at (240,0). **For the bot: calibrate screen↔mask with two known path waypoints per side**; "
  "the per-map waypoints are in `research/maps/<map>.md`.")
w("")
w("## 2. Mask file format (verified)")
w("")
w("`CMapMaskHelper::Load` (0x10022e970):")
w("1. `uint32 LE width`, `uint32 LE height`. They are 240 and 320 in all 132 files.")
w("2. Then a stream of `uint16 LE` records: **low byte = run length, high byte = value**. The value byte is appended `run` times, until "
  "`width*height/2` bytes exist. All 132 files decode to exactly 38,400 bytes and end exactly at EOF; `decode_mask.py` asserts this.")
w("3. Two 4-bit pixels per byte, row-major: `i = y*W + x`, `byte = buf[i>>1]`, `value = (byte >> ((i*4)&4)) & 0xF`, so **even x = low nibble, "
  "odd x = high nibble** (addressing in `CMapMask::ContainTest`/`HitTest`, e.g. 0x10022a858–0x10022a87b).")
w("")
w("| Bit | eMask | Meaning (evidence) |")
w("|---|---|---|")
w("| 0 | 1 | **BLOCK**. Map-editor tool \"Block Tower – Mark areas where non-path towers can't be placed\" (`CMapMaskEditor::AddTowerBlockedMask` uses channel 0). "
  "`CanPlaceTower` rejects land/water/amphibious towers if any covered pixel has it. Present around every path and on scenery. |")
w("| 1 | 2 | **PATH** (path-tower area). \"Path Tower – Mark area where path towers can be placed\" (channel 1). `CanPlaceTower` requires it for "
  "`CanBePlacedOnPath` items. Path polylines fall on bit-1 pixels in 97.9% of samples (`_index.md`). |")
w("| 2 | 4 | **WATER**. \"Create areas of water\" (channel 2). Water towers need it on every covered pixel; land towers need it on none. Present only on maps "
  "whose `tracklist.json` water flag is true (all 66 maps consistent). |")
w("| 3 | 8 | Set on every non-zero pixel (it looks like the alpha channel of the editor's RGBA image: `CMapMask::SetDataFromRGBAImage`). No placement code tests it. |")
w("")
w("Observed values: `0x0` free land, `0x9` blocked land, `0xB` path (blocked for normal towers), `0xC` open water, `0xD` water + block, `0xF` water + path + block "
  "(e.g. river paths), and rarely `0xA` (path, no block) and `0xE` (water + path, no block). **There is no out-of-bounds value**: everything outside the "
  "240×320 grid is out of bounds (see §3). Exports: `research/maps/masks/<map>_<side>.png` (8-bit indexed, palette index = raw value, lossless) "
  "and `masks/index.json` (histograms).")
w("")
w("## 3. Full placement validity chain (verified)")
w("")
w("`tower_placement::can_place(gsp, tower, map, deadZones, price, skipCost)` (0x10053bc10):")
w("")
w("1. **UI dead zones**: invalid if the tower position is inside any `RectStruct` in `deadZones` (`PointWithinRect`; zones added at runtime by "
  "`PlacementScreen::AddDeadZone`, presumably HUD buttons; their rects are UNKNOWN).")
w("2. **Cost**: the player's cash must be ≥ `CGameRules::CalculateTowerBuyPrice` (skipped when the last bool is set).")
w("3. **`CMap::CanPlaceTower(tower)`** (0x1002273ce):")
w("   * If `UseRadiusPlacement` and `CanBePlacedAnywhere`: skip the mask test.")
w("   * Else if `UseRadiusPlacement`: circle test with `PlacementRadius` (`CanPlaceTower(CVec2,r,…)` 0x10022748e).")
w("   * Else: rect test with `CBaseTower::GetPlacementRect` = centred `PlacementW × PlacementH` (origin = pos − (W/2,H/2); W/H pass through "
  "`CModifierStack::CalculatePlacementWidth`, so upgrades/modifiers could change them) (`CanPlaceTower(RectStruct,…)` 0x10022761a).")
w("   * Then the result is ANDed with **`!CTowerManager::DoesTowerOverlap(tower)`**.")
w("")
w("Mask test logic, identical for the circle and rect variants (flags = the tower's JSON fields, read in `CTowerFactory::Create` "
  "at 0x10009c315… into tower +0x211 InWater, +0x212 OnLand, +0x213 OnPath, +0x214 Anywhere, +0x215 CanBeOverlapped, +0x217 UseRadiusPlacement, +0x218 PlacementRadius, "
  "+0x21c/+0x220 PlacementW/H):")
w("")
w("```")
w("if OnPath:                 valid = HitTest(footprint, PATH)            # any covered pixel has bit1; no BLOCK/bounds test")
w("elif OnLand and InWater:   valid = not HitTest(footprint, BLOCK)       # amphibious; no bounds test")
w("elif footprint outside side bounds: invalid    # circle: x+r>=right or y+r>=bottom or y-r<top or x-r<left")
w("elif InWater:              valid = ContainTest(footprint, WATER) and not HitTest(footprint, BLOCK)")
w("elif OnLand:               valid = not HitTest(footprint, WATER) and not HitTest(footprint, BLOCK)")
w("else:                      invalid")
w("```")
w("")
w("Pixel coverage (`CMapMask::HitTest/ContainTest`, circle form 0x10022ab68 / 0x10022a722):")
w("* With p = position − origin (float) and t = trunc(p): x runs over `trunc(t.x − r) … trunc(t.x + r)` inclusive, and y likewise. Integer pixel (x,y) "
  "is covered iff `(x − p.x)² + (y − p.y)² ≤ r²`. The pixel's *corner* coordinate is used, with no +0.5.")
w("* **If that bounding box leaves the mask** (min < 0 or max ≥ 240/320), both tests return **false** without looking at pixels. The consequence: a circle "
  "touching the mask edge can never satisfy a PATH or WATER requirement, while the amphibious test `!HitTest(BLOCK)` would pass.")
w("* Rect form: covered pixels are `trunc(left)…trunc(right)` × `trunc(top)…trunc(bottom)`, inclusive, with the same bounding-box bail-out.")
w("* Runtime **mask modifiers** (`CCircleMapMaskModifier`, `CAreaMapMaskModifier`, added via `CMap::AddMaskModifier`) are tested *before* the pixels. If one "
  "matches, the test returns true. Which game features add them is UNKNOWN (likely powers or cards).")
w("")
w("## 4. Tower-to-tower overlap (verified)")
w("")
w("`CTowerManager::DoesTowerOverlap(new)` (0x10016cfa6) loops over the towers in the **placing player's own** tower manager. It skips any existing tower whose "
  "`CanBeOverlapped` is true (only Monkey Engineer Sentry sets it). The new tower's own flag is not consulted.")
w("* circle vs circle: overlap iff `r₁ + r₂ > distance` (`CircleToCircleHitTest`, `seta`), so **touching is allowed**.")
w("* rect vs rect: overlap iff the AABBs intersect strictly on both axes (`AABoundingBox2D::Collision`); touching edges are allowed.")
w("* rect vs circle: the rect tower's `GetPlacementRect` box (SRect `{pos − (W,H)/2, W, H}` @0x1002b3f3c) against `BoundingCircle2D(GetX, GetY, PlacementRadius)` "
  "through `Collide(AABoundingBox2D, BoundingCircle2D)` @0x100852933, which is **not** the nearest-point test: d = |circle centre − box centre|; "
  "`d > max(W,H)/2 + r` → no overlap (the half of the longer side, not the half-diagonal, so a circle off a box corner is never blocked); "
  "`min(W,H)/2 + r > d` → overlap; otherwise overlap iff one of the four edges crosses the circle (`LineCircleIntersection` @0x100852bab as a segment: "
  "a root t of the quadratic in [0, 1]; a tangent edge counts). For a square box (farms, Heli) this is just `d < W/2 + r`. "
  "Real trace swamp m1 (2026-10-17): four placements a nearest-point test rejects were accepted.")
w("* Overlap uses world positions and the unscaled radii/sizes, in float32.")
w("")
w("## 5. Placement footprints by tower (TowerDefinitions/*.tower)")
w("")
w("| Tower file | Water | Land | Path | Anywhere | CanBeOverlapped | Footprint |")
w("|---|---|---|---|---|---|---|")
for fn in sorted(os.listdir(dm.TOWER_DIR)):
    if not fn.endswith(".tower"):
        continue
    d = json.load(open(os.path.join(dm.TOWER_DIR, fn)))
    if "CanBePlacedOnLand" not in d:
        w(f"| {fn} | — | — | — | — | — | no placement fields (not player-placed) |")
        continue
    t = dm.tower_info(fn[:-6])
    fp = f"circle r={t['radius']:g}" if t["use_radius"] else f"rect {t['w']:g}×{t['h']:g}"
    yn = lambda b: "yes" if b else ""
    w(f"| {fn} | {yn(t['in_water'])} | {yn(t['on_land'])} | {yn(t['on_path'])} | {yn(t['anywhere'])} | {yn(t['can_be_overlapped'])} | {fp} |")
w("")
w("Notes: `PlacementRadius` is ignored when `UseRadiusPlacement` is false (e.g. Banana Farm r=20 is unused; the 39.9×39.9 rect applies). "
  "`PlacementW/H` are ignored when it is true. Power/track-power entries apply to power targeting, not tower building.")
w("")
w("## 6. Distance from the path, land vs water, sides, props, line of sight")
w("")
w("* **Distance from path**: there is **no explicit distance rule**. The block band (bit0) painted around each track in the mask enforces clearance. "
  "Column `min dist` below = the smallest distance from a valid radius-8 land-tower centre to the nearest PATH pixel.")
w("* **Land vs water**: per the flags in §5. Only Monkey Buccaneer and Monkey Sub are water-only. No player tower is amphibious.")
w("* **Which half each player owns**: each player has a separate `CMap` loaded from `<map>_left` or `<map>_right` with its own side rect (`eSide`). The bounds "
  "test (§3) rejects footprints that leave the own side, and overlap is checked only against the player's own towers. Which file is the *local* player's "
  "side is UNKNOWN from code. Calibrate from the screen: your map is the one whose path you defend.")
w("* **Props/obstacles**: `.props` files only position sprites/animations (keys `actors`, `timelines`, `stageOptions`, a `Layers` variable). No placement code "
  "reads them. Obstacles such as trees and rocks are only blocking because they are painted with bit0 in the mask.")
w("* **Line of sight**: no LOS data in any level file and no LOS-related code symbols (string search `LineOfSight|Obstruct|Blocker|BlockSight|SightBlock`: none). "
  "Towers target purely by range (and camo/other filters). **No LOS blockers exist in this game version** as far as data and binary show.")
w("")
w("## 7. Per-map placeable area (computed with the rule above)")
w("")
w("Share of the 76,800 integer centre positions per side that pass the **mask** test (overlap and dead zones not applied; bounds = mask extent assumed). "
  "r=8 covers Dart/Tack/Ninja/Sniper/Glue/Ice/Apprentice/etc., r=12 covers Dartling/Spike Factory/Super Monkey, and water r=10 covers Buccaneer/Sub.")
w("")
w("| Map | Display | Side | Land r=8 % | Land r=12 % | Water r=10 % | min dist r=8 centre → path px |")
w("|---|---|---|---|---|---|---|")
for (name, side, a, b, c, d) in rows:
    w(f"| [{name}]({name}.md) | {TRACK.get(name, '?')} | {side} | {a:.1f} | {b:.1f} | {c:.1f} | {('%.1f' % d) if d is not None else '—'} |")
w("")
w("## 8. Using the tool")
w("")
w("```")
w("python3 -I tools/decode_mask.py export                         # regenerate research/maps/masks/*.png + index.json")
w("python3 -I tools/decode_mask.py check park left DartMonkey 120 200")
w("# in code: import decode_mask as dm; m = dm.load('park','left'); dm.mask_allows(m, dm.tower_info('DartMonkey'), x, y)")
w("#          dm.overlaps(t_new, (x,y), t_old, (x2,y2))")
w("```")
w("Verification: spot checks of the fast table generator against `mask_allows` passed on every side. Park left: Buccaneer at (215,170) in the pond → allowed; "
  "Dart at (208,20) on the track → rejected; Road Spikes at (208,20) → allowed.")
w("")
w("## 9. Open questions / UNKNOWN")
w("")
w("1. Runtime scale `CGlobalVariables+0x2c` and the side rects passed to `CMap::Load`: the screen↔mask transform must be calibrated empirically.")
w("2. Which side (`_left`/`_right`) the local player gets.")
w("3. UI dead-zone rectangles (`PlacementScreen::AddDeadZone`).")
w("4. Which features add runtime mask modifiers (`CCircleMapMaskModifier`/`CAreaMapMaskModifier`).")
w("5. Rect bounds-test strictness (circle form verified: reject if x+r ≥ right, x−r < left). (Rect-vs-circle overlap: resolved, §4.)")
w("6. Whether `CModifierStack::CalculatePlacementWidth` changes W/H for any upgrade (rect towers only).")
w("7. Mask values `0xA`/`0xE` (path without block bit) let land/water towers sit on those path pixels per the rule. Intent UNKNOWN.")
open(OUT, "w").write("\n".join(L) + "\n")
print("rows", len(rows))
