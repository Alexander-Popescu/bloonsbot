#!/usr/bin/env python3
"""Decode Bloons TD Battles (Steam/macOS 6.24) LevelDefinitions/<map>/<map>_<side>.mask files
and reproduce the game's tower-placement mask test.

Format (verified against CMapMaskHelper::Load @0x10022e970 in BTDB-Steam):
    uint32 LE width, uint32 LE height                      (always 240, 320)
    then uint16 LE records until width*height/2 bytes have been produced:
        low byte  = run length (0 => record ignored)
        high byte = byte value repeated `run length` times
    The decoded buffer packs two 4-bit pixels per byte, row-major:
        pixel index i = y*width + x ; byte = buf[i >> 1]
        value = (byte >> ((i*4) & 4)) & 0xF   -> even x: low nibble, odd x: high nibble
        (CMapMask::ContainTest/HitTest @0x10022a524.. use exactly this addressing)

Pixel bits (eMask values used by CMap::CanPlaceTower @0x10022748e / @0x10022761a,
semantics from the map-editor strings and CMapMaskEditor::Add*Mask channel ids):
    1 = BLOCK  "Block Tower: mark areas where non-path towers can't be placed"
    2 = PATH   "Path Tower: mark area where path towers can be placed"
    4 = WATER  "Create areas of water"
    8 = set on every painted pixel (alpha of the editor RGBA image); not used by placement.

Coordinates: one side = 240x320 mask px, origin top-left, x right, y down; identical to the
.path waypoint frame.  In-game the map is placed at origin = sideRectCentre - (120,160)
(CMap::Load @0x100227c58) and tower positions are divided by CGlobalVariables+0x2c before
the test (runtime scale factor, UNKNOWN value).  All functions here take side-local mask px.

Usage (stdlib only):
    python3 -I tools/decode_mask.py export            # all maps -> research/maps/masks/*.png + index.json
    python3 -I tools/decode_mask.py info park left    # histogram
    python3 -I tools/decode_mask.py check park left DartMonkey 120 200
"""
import json
import os
import struct
import sys
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JSON_DIR = os.path.join(ROOT, "game_data", "Assets", "JSON")
LEVEL_DIR = os.path.join(JSON_DIR, "LevelDefinitions")
TOWER_DIR = os.path.join(JSON_DIR, "TowerDefinitions")
OUT_DIR = os.path.join(ROOT, "research", "maps", "masks")

BLOCK, PATH, WATER, PAINTED = 1, 2, 4, 8


class Mask:
    def __init__(self, width, height, px):
        self.w, self.h, self.px = width, height, px  # px: bytearray of 4-bit values, row-major

    def at(self, x, y):
        return self.px[y * self.w + x]


def decode(path):
    data = open(path, "rb").read()
    w, h = struct.unpack_from("<II", data, 0)
    need = (w * h) // 2
    buf = bytearray()
    i = 8
    while len(buf) < need:
        if i + 2 > len(data):
            raise ValueError(f"{path}: truncated RLE stream ({len(buf)}/{need} bytes)")
        count, value = data[i], data[i + 1]
        buf += bytes([value]) * count
        i += 2
    if len(buf) != need or i != len(data):
        raise ValueError(f"{path}: RLE overrun/trailing data (decoded {len(buf)}, consumed {i}/{len(data)})")
    px = bytearray(w * h)
    for k in range(w * h):
        b = buf[k >> 1]
        px[k] = (b & 0xF) if (k & 1) == 0 else (b >> 4)
    return Mask(w, h, px)


def load(map_name, side):
    return decode(os.path.join(LEVEL_DIR, map_name, f"{map_name}_{side}.mask"))


# ---------------------------------------------------------------- game-faithful tests
def _trunc(v):
    return int(v)  # C cvttss2si: truncation toward zero


def _circle_pixels(m, cx, cy, r):
    """Pixels examined by CMapMask::{Hit,Contain}Test(CVec2,r). Returns None when the game bails out
    (bounding box leaves the mask) -> both tests then return False."""
    tx, ty = float(_trunc(cx)), float(_trunc(cy))
    x0, y0 = _trunc(tx - r), _trunc(ty - r)
    if x0 < 0 or y0 < 0:
        return None
    x1, y1 = _trunc(r + tx), _trunc(r + ty)
    if x1 >= m.w or y1 >= m.h:
        return None
    r2 = r * r
    out = []
    for y in range(y0, y1 + 1):
        dy2 = (y - cy) ** 2
        for x in range(x0, x1 + 1):
            if (x - cx) ** 2 + dy2 <= r2:
                out.append((x, y))
    return out


def _rect_pixels(m, left, right, top, bottom):
    x0, y0 = _trunc(float(_trunc(left))), _trunc(float(_trunc(top)))
    if x0 < 0 or y0 < 0:
        return None
    x1, y1 = _trunc(float(_trunc(right))), _trunc(float(_trunc(bottom)))
    if x1 >= m.w or y1 >= m.h:
        return None
    return [(x, y) for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)]


def hit_test(m, pixels, bits):
    return pixels is not None and any(m.at(x, y) & bits for x, y in pixels)


def contain_test(m, pixels, bits):
    return pixels is not None and all(m.at(x, y) & bits for x, y in pixels)


def tower_info(name):
    d = json.load(open(os.path.join(TOWER_DIR, f"{name}.tower")))
    return {
        "in_water": bool(d.get("CanBePlacedInWater", False)),
        "on_land": bool(d.get("CanBePlacedOnLand", False)),
        "on_path": bool(d.get("CanBePlacedOnPath", False)),
        "anywhere": bool(d.get("CanBePlacedAnywhere", False)),
        "can_be_overlapped": bool(d.get("CanBeOverlapped", False)),
        "use_radius": bool(d.get("UseRadiusPlacement", False)),
        "radius": float(d.get("PlacementRadius", 0) or 0),
        "w": float(d.get("PlacementW", 0) or 0),
        "h": float(d.get("PlacementH", 0) or 0),
    }


def footprint(t, x, y):
    """('circle', r) or ('rect', left,right,top,bottom) in mask px (CBaseTower::GetPlacementRect:
    origin = pos - (W/2, H/2), size W x H; modifier stack may change W/H: ignored here)."""
    if t["use_radius"]:
        return ("circle", t["radius"])
    return ("rect", x - t["w"] / 2, x + t["w"] / 2, y - t["h"] / 2, y + t["h"] / 2)


def mask_allows(m, t, x, y, bounds=(0.0, 240.0, 0.0, 320.0)):
    """CMap::CanPlaceTower(...) mask part. bounds = side rect (left,right,top,bottom) in the same frame;
    ASSUMED equal to the mask extent (runtime value UNKNOWN)."""
    if t["use_radius"] and t["anywhere"]:
        return True
    fp = footprint(t, x, y)
    if fp[0] == "circle":
        r = fp[1]
        pix = _circle_pixels(m, x, y, r)
        oob = (x + r >= bounds[1]) or (y + r >= bounds[3]) or (y - r < bounds[2]) or (x - r < bounds[0])
    else:
        _, l, rr, tp, bt = fp
        pix = _rect_pixels(m, l, rr, tp, bt)
        oob = (l < bounds[0]) or (tp < bounds[2]) or (rr >= bounds[1]) or (bt >= bounds[3])  # strictness UNKNOWN
    if t["on_path"]:                       # path items: any PATH pixel under the footprint (no bounds/block test)
        return hit_test(m, pix, PATH)
    if t["on_land"] and t["in_water"]:     # amphibious: just no BLOCK pixel (no bounds test)
        return not hit_test(m, pix, BLOCK)
    if oob:
        return False
    if t["in_water"]:                      # water only: every pixel WATER and none BLOCK
        return contain_test(m, pix, WATER) and not hit_test(m, pix, BLOCK)
    if t["on_land"]:                       # land only: no WATER pixel and no BLOCK pixel
        return (not hit_test(m, pix, WATER)) and not hit_test(m, pix, BLOCK)
    return False


def overlaps(t_new, p_new, t_old, p_old):
    """CTowerManager::DoesTowerOverlap pairwise test (only the EXISTING tower's CanBeOverlapped matters)."""
    if t_old["can_be_overlapped"]:
        return False
    a, b = footprint(t_new, *p_new), footprint(t_old, *p_old)
    if a[0] == "circle" and b[0] == "circle":
        d = ((p_new[0] - p_old[0]) ** 2 + (p_new[1] - p_old[1]) ** 2) ** 0.5
        return a[1] + b[1] > d             # CircleToCircleHitTest: touching is allowed
    if a[0] == "rect" and b[0] == "rect":
        return a[2] > b[1] and b[2] > a[1] and a[4] > b[3] and b[4] > a[3]
    rect, circ, c = (b, a, p_new) if a[0] == "circle" else (a, b, p_old)
    nx = min(max(c[0], rect[1]), rect[2]); ny = min(max(c[1], rect[3]), rect[4])
    return (c[0] - nx) ** 2 + (c[1] - ny) ** 2 < circ[1] ** 2   # Collide(AABB,circle): strictness UNKNOWN


# ---------------------------------------------------------------- PNG export (stdlib)
PALETTE = {0x0: (120, 200, 90), 0x9: (110, 110, 110), 0xB: (150, 100, 50), 0xA: (240, 160, 40),
           0xC: (60, 120, 230), 0xD: (20, 50, 140), 0xE: (60, 220, 230), 0xF: (150, 60, 200)}


def write_png(path, m):
    """8-bit indexed PNG; palette index == raw mask value (lossless)."""
    raw = b"".join(b"\x00" + bytes(m.px[y * m.w:(y + 1) * m.w]) for y in range(m.h))
    pal = b"".join(bytes(PALETTE.get(i, (255, 0, 255))) for i in range(16))

    def chunk(t, d):
        c = struct.pack(">I", len(d)) + t + d
        return c + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", m.w, m.h, 8, 3, 0, 0, 0)) \
        + chunk(b"PLTE", pal) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")
    open(path, "wb").write(png)


def read_png_values(path):
    """Inverse of write_png for consumers: returns Mask with raw values."""
    d = open(path, "rb").read()
    i, idat, w, h = 8, b"", 0, 0
    while i < len(d):
        n = struct.unpack(">I", d[i:i + 4])[0]; t = d[i + 4:i + 8]; body = d[i + 8:i + 8 + n]
        if t == b"IHDR":
            w, h = struct.unpack(">II", body[:8])
        elif t == b"IDAT":
            idat += body
        i += 12 + n
    raw = zlib.decompress(idat)
    px = bytearray()
    for y in range(h):
        px += raw[y * (w + 1) + 1:(y + 1) * (w + 1)]
    return Mask(w, h, px)


def export_all():
    os.makedirs(OUT_DIR, exist_ok=True)
    index = {}
    for name in sorted(os.listdir(LEVEL_DIR)):
        if not os.path.isdir(os.path.join(LEVEL_DIR, name)):
            continue
        for side in ("left", "right"):
            m = load(name, side)
            write_png(os.path.join(OUT_DIR, f"{name}_{side}.png"), m)
            assert read_png_values(os.path.join(OUT_DIR, f"{name}_{side}.png")).px == m.px
            hist = {}
            for v in m.px:
                hist[v] = hist.get(v, 0) + 1
            index[f"{name}_{side}"] = {"w": m.w, "h": m.h, "hist": {f"0x{k:x}": c for k, c in sorted(hist.items())}}
    json.dump({"format": "8-bit indexed PNG, palette index = raw 4-bit mask value; bits: 1 block, 2 path, 4 water, 8 painted",
               "masks": index}, open(os.path.join(OUT_DIR, "index.json"), "w"), indent=1)
    print(f"exported {len(index)} masks to {OUT_DIR}")


def main(argv):
    if not argv or argv[0] == "export":
        export_all()
    elif argv[0] == "info":
        m = load(argv[1], argv[2])
        hist = {}
        for v in m.px:
            hist[v] = hist.get(v, 0) + 1
        print(m.w, m.h, {f"0x{k:x}": c for k, c in sorted(hist.items())})
    elif argv[0] == "check":
        m = load(argv[1], argv[2])
        t = tower_info(argv[3])
        x, y = float(argv[4]), float(argv[5])
        print(json.dumps({"tower": argv[3], "info": t, "pos": [x, y], "pixel": f"0x{m.at(int(x), int(y)):x}",
                          "mask_allows": mask_allows(m, t, x, y)}))
    else:
        print(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
