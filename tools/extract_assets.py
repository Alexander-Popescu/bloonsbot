#!/usr/bin/env python3
"""Extract Bloons TD Battles (Steam/macOS 6.24) gameplay art into plain PNGs plus a manifest.

Everything is discovered by scanning the install and the decrypted JSON, so the tool can be re-run after a
game update. Formats and the sprite-assembly rules are documented in docs/simulator/assets.md.

Usage (pillow is the only dependency; tools/decode_mask.py is imported for the debug overlays):
    python tools/extract_assets.py [extract] [--game DIR] [--json DIR] [--out DIR] [--clean] [--all-atlases]
    python tools/extract_assets.py debug park hydro_dam interchange   # path + mask overlays -> <out>/debug/
    python tools/extract_assets.py jpng <file.jpng> <out.png>          # decode a single .jpng

Defaults: --game = the Steam install's Contents/Resources/Assets, --json = <repo>/game_data/Assets/JSON,
--out = <repo>/assets_local, where <repo> is the first parent directory of this file containing game_data/.
The game install and game_data/ are only read, never written.

Source formats (verified by decoding every file; see assets.md section 1):
  * .jpng  = JPEG (RGB) bytes, then PNG (8-bit grey or 1-bit) alpha bytes, then a 16-byte footer
             <u32 jpeg_len, u32 png_len, u32 0x00010010, 4-byte tag 'GNPJ' or 'GEPJ'> (little-endian).
             RGBA = JPEG RGB + PNG grey as alpha (LoadJPNGTexture @0x1008e5418 reads only the two lengths).
  * atlas .xml = <SpriteInformation><FrameInformation name texw texh type=png|jpng|jpg>
             [<Animation name>] <Cell name x y w h [ax ay aw ah]/> ... ; (x,y,w,h) = trimmed rect in the
             texture, (ax,ay) = its offset inside the untrimmed aw x ah frame. No rotation attribute exists.
  * sprite scenes (TowerSprites/, BloonSprites/, WeaponSprites/, LevelDefinitions/<map>/*.json|*.props) =
             actors (type 1 = atlas frame, type 2 = nested scene file) + keyframe timelines.
"""
import argparse
import hashlib
import io
import json
import math
import os
import plistlib
import re
import shutil
import struct
import sys
import xml.etree.ElementTree as ET

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_GAME = os.path.expanduser("~/Library/Application Support/Steam/steamapps/common/Bloons TD Battles/"
                                  "BTDB-Steam.app/Contents/Resources/Assets")

# High-resolution textures carry 2 texture px per logical unit (a map side is 240x320 logical units and its
# background cell is 480x640 px; see assets.md section 4).
PX_PER_UNIT = 2.0
SIDE_W, SIDE_H = 240, 320
GRAPHIC_TIME_STEP = 0.05          # float constant @0x100b1080c used by CBloon::GetGraphicTime/ChangeGraphicBase
BLOON_GRAPHIC_BASES = {0: "normal", 1: "camo", 2: "regrow", 3: "camo_regrow"}

GAMEPLAY_ATLASES = ["InGame", "InGame_Moabs", "in_game_hud", "in_game_pop_ups",
                    "upgrade_icons", "powers_icons", "shop_towers"]
HUD_ATLASES = {"in_game_hud", "in_game_pop_ups"}
ICON_ATLASES = {"upgrade_icons", "powers_icons", "shop_towers"}
CATEGORY_PRIORITY = ["bloons", "towers", "projectiles", "effects", "icons", "hud", "misc"]
OUTPUT_DIRS = ["maps", "towers", "bloons", "projectiles", "effects", "hud", "icons", "fonts", "misc", "other"]


# ------------------------------------------------------------------------------------------------ helpers
def find_repo():
    d = HERE
    while True:
        if os.path.isdir(os.path.join(d, "game_data", "Assets", "JSON")):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            return os.path.dirname(HERE)
        d = parent


def load_json(path):
    """The game's JSON is lenient (BOM, trailing commas)."""
    with open(path, encoding="utf-8-sig", errors="replace") as f:
        text = f.read()
    text = re.sub(r",\s*([\]}])", r"\1", text)
    return json.loads(text)


def sha1_file(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def rel(out, path):
    return os.path.relpath(path, out).replace(os.sep, "/")


def safe_name(name):
    return re.sub(r"[^A-Za-z0-9_.@+-]", "_", name.strip())


# ------------------------------------------------------------------------------------------------ .jpng
JPNG_FOOTER = struct.Struct("<III4s")


def decode_jpng(data):
    """Return (RGBA image, info). Layout: JPEG | PNG(alpha) | u32 jpeg_len | u32 png_len | u32 flags | tag."""
    if len(data) < 16:
        raise ValueError("file too short for a JPNG footer")
    jlen, plen, flags, tag = JPNG_FOOTER.unpack_from(data, len(data) - 16)
    if jlen + plen + 16 != len(data):
        raise ValueError(f"JPNG lengths {jlen}+{plen}+16 != file size {len(data)}")
    if data[:2] != b"\xff\xd8":
        raise ValueError("JPNG colour part is not a JPEG")
    rgb = Image.open(io.BytesIO(data[:jlen]))
    rgb.load()
    rgb = rgb.convert("RGB")
    info = {"jpeg_bytes": jlen, "png_bytes": plen, "flags": f"0x{flags:08x}", "tag": tag.decode("latin-1")}
    if plen:
        alpha = Image.open(io.BytesIO(data[jlen:jlen + plen]))
        alpha.load()
        info["alpha_mode"] = alpha.mode
        alpha = alpha.convert("L")
        if alpha.size != rgb.size:
            raise ValueError(f"JPNG alpha size {alpha.size} != colour size {rgb.size}")
    else:
        alpha = Image.new("L", rgb.size, 255)
    rgb.putalpha(alpha)
    return rgb, info


# ------------------------------------------------------------------------------------------------ atlases
class Cell:
    __slots__ = ("name", "x", "y", "w", "h", "ax", "ay", "aw", "ah", "animation")

    def __init__(self, el, animation=None):
        self.name = el.get("name")
        self.x, self.y, self.w, self.h = (int(el.get(k)) for k in ("x", "y", "w", "h"))
        if el.get("aw") is not None:
            self.ax, self.ay = int(el.get("ax", 0)), int(el.get("ay", 0))
            self.aw, self.ah = int(el.get("aw")), int(el.get("ah"))
        else:                                   # untrimmed cell
            self.ax = self.ay = 0
            self.aw, self.ah = self.w, self.h
        # a few UI cells carry aw=ah=0; never let the frame be smaller than the trimmed rect
        self.aw = max(self.aw, self.ax + self.w)
        self.ah = max(self.ah, self.ay + self.h)
        self.animation = animation

    def as_dict(self):
        d = {"rect": [self.x, self.y, self.w, self.h], "offset": [self.ax, self.ay], "size": [self.aw, self.ah]}
        if self.animation:
            d["animation"] = self.animation
        return d


class Atlas:
    def __init__(self, xml_path):
        self.xml_path = xml_path
        root = ET.parse(xml_path).getroot()
        fi = root.find("FrameInformation")
        self.name = fi.get("name")
        self.type = fi.get("type")
        self.texw, self.texh = int(fi.get("texw")), int(fi.get("texh"))
        self.cells = {}
        for el in fi:
            if el.tag == "Cell":
                c = Cell(el)
                self.cells[c.name] = c
            elif el.tag == "Animation":
                for sub in el.iter("Cell"):
                    c = Cell(sub, el.get("name"))
                    self.cells[c.name] = c
        base = os.path.splitext(xml_path)[0]
        ext = {"png": ".png", "jpng": ".jpng", "jpg": ".jpg"}.get(self.type, "." + str(self.type))
        self.image_path = base + ext
        self._image = None
        self.image_info = {}
        self._frames = {}

    def image(self):
        if self._image is None:
            if self.type == "jpng":
                with open(self.image_path, "rb") as f:
                    self._image, self.image_info = decode_jpng(f.read())
            else:
                im = Image.open(self.image_path)
                im.load()
                self._image = im.convert("RGBA")
            self.image_info["size"] = list(self._image.size)
        return self._image

    def frame(self, name):
        """Untrimmed RGBA frame (aw x ah) with the trimmed pixels placed at (ax, ay)."""
        if name in self._frames:
            return self._frames[name]
        c = self.cells[name]
        im = self.image()
        sx, sy = im.size[0] / self.texw, im.size[1] / self.texh    # 1.0 except the 'error' atlas
        crop = im.crop((round(c.x * sx), round(c.y * sy), round((c.x + c.w) * sx), round((c.y + c.h) * sy)))
        if (sx, sy) != (1.0, 1.0):
            crop = crop.resize((c.w, c.h), Image.LANCZOS)
        out = Image.new("RGBA", (c.aw, c.ah), (0, 0, 0, 0))
        out.paste(crop, (c.ax, c.ay))
        self._frames[name] = out
        return out

    def release(self):
        self._image = None
        self._frames = {}


class AtlasSet:
    def __init__(self, tex_dir):
        self.tex_dir = tex_dir
        self.atlases = {}
        for fn in sorted(os.listdir(tex_dir)):
            if fn.endswith(".xml"):
                try:
                    a = Atlas(os.path.join(tex_dir, fn))
                except ET.ParseError as e:
                    print(f"warning: cannot parse {fn}: {e}", file=sys.stderr)
                    continue
                if os.path.exists(a.image_path):
                    self.atlases[a.name] = a
        self.index = {}
        for a in self.atlases.values():
            for n in a.cells:
                self.index.setdefault(n, []).append(a.name)

    def resolve(self, frame, hint=None):
        """Atlas name holding `frame`: the scene's declared texture first, then gameplay atlases, then any."""
        owners = self.index.get(frame)
        if not owners:
            return None
        if hint in owners:
            return hint
        for a in GAMEPLAY_ATLASES:
            if a in owners:
                return a
        return owners[0]


# ------------------------------------------------------------------------------------------------ 2D affine
def mmul(m, n):
    a, b, c, d, e, f = m
    g, h, i, j, k, l = n
    return (a * g + b * j, a * h + b * k, a * i + b * l + c, d * g + e * j, d * h + e * k, d * i + e * l + f)


def mtrans(x, y):
    return (1.0, 0.0, x, 0.0, 1.0, y)


def mscale(sx, sy):
    return (sx, 0.0, 0.0, 0.0, sy, 0.0)


def mrot(deg):
    # GetCenterXY @0x10083142a: rad = deg/180*pi, offset' = (x cos - y sin, x sin + y cos) in y-down space
    # => positive angles turn clockwise on screen.
    r = math.radians(deg)
    c, s = math.cos(r), math.sin(r)
    return (c, -s, 0.0, s, c, 0.0)


def mapply(m, x, y):
    return (m[0] * x + m[1] * y + m[2], m[3] * x + m[4] * y + m[5])


def minv(m):
    a, b, c, d, e, f = m
    det = a * e - b * d
    if abs(det) < 1e-12:
        return None
    ia, ib, id_, ie = e / det, -b / det, -d / det, a / det
    return (ia, ib, -(ia * c + ib * f), id_, ie, -(id_ * c + ie * f))


# ------------------------------------------------------------------------------------------------ sprite scenes
def abgr_to_rgba(v):
    """Actor 'Colour' is a uint32 laid out 0xAABBGGRR (blue_bloon 0xFFFFA800 = rgb(0,168,255))."""
    if v is None:
        return (1.0, 1.0, 1.0, 1.0)
    v = int(v) & 0xFFFFFFFF
    return ((v & 0xFF) / 255.0, ((v >> 8) & 0xFF) / 255.0, ((v >> 16) & 0xFF) / 255.0, ((v >> 24) & 0xFF) / 255.0)


def _lerp(a, b, t):
    if isinstance(a, (list, tuple)):
        return [x + (y - x) * t for x, y in zip(a, b)]
    return a + (b - a) * t


def actor_state(actor, stage, t):
    """Actor properties at time t, following CAnimationSystem::UpdateSpriteLocation @0x1007224ca:
    scan the keys in order; every key with Time <= t becomes `prev`; the first key with Time >= t becomes
    `next` and ends the scan. prev == next or no next -> that key; no prev -> next; otherwise
    SObjectSnapshot::Lerp: Position/Scale/Angle/Colour linear, Shown (and alignment) taken from prev.
    Consequence: with duplicate keys at Time 0, t = 0 uses the FIRST one, any t > 0 the LAST one."""
    st = {k: actor.get(k) for k in ("Position", "Scale", "Angle", "Alpha", "Shown", "Flip", "Alignment", "Colour")}
    if not stage:
        return st
    eps = 1e-6
    prev = nxt = None
    for k in stage:                     # file order (the game sorts by Time; small arrays keep file order)
        kt = k.get("Time", 0.0)
        if t >= kt - eps:
            prev = k
        if kt >= t - eps:
            nxt = k
            break
    if prev is None and nxt is None:
        return st
    if prev is None or nxt is None or prev is nxt:
        key, other, f = (prev or nxt), None, 0.0
    else:
        key, other = prev, nxt
        span = nxt.get("Time", 0.0) - prev.get("Time", 0.0)
        f = 0.0 if span <= 0 else max(0.0, min(1.0, (t - prev.get("Time", 0.0)) / span))
    for k in ("Shown", "Flip", "Alignment", "Colour", "Position", "Scale", "Angle", "Alpha"):
        if k not in key:
            continue
        v = key[k]
        if other is not None and other.get(k) is not None and v is not None:
            if k in ("Position", "Scale", "Angle", "Alpha"):
                v = _lerp(key[k], other[k], f)
            elif k == "Colour":                 # per-byte lerp, truncated (SObjectSnapshot::Lerp)
                a, b = int(v) & 0xFFFFFFFF, int(other[k]) & 0xFFFFFFFF
                v = sum(int(((a >> s) & 0xFF) + (((b >> s) & 0xFF) - ((a >> s) & 0xFF)) * f) << s
                        for s in (0, 8, 16, 24))
        st[k] = v
    return st


def alignment_offset(al, w, h):
    """SPRITE_ALIGNMENT from CRenderableTextureObject::SetVerts @0x10083118e (jump tables @0x1008313a0/b8):
    x: 0 centre, 1 shift +w/2 (anchor = left edge), 2 shift -w/2 (anchor = right edge);
    y: 0 centre, 3 shift +h/2 (anchor = top edge), 4 shift -h/2 (anchor = bottom edge); 5 = custom (UNKNOWN)."""
    ax, ay = (list(al or [0, 0]) + [0, 0])[:2]
    ox = {1: w / 2.0, 2: -w / 2.0}.get(ax, 0.0)
    oy = {3: h / 2.0, 4: -h / 2.0}.get(ay, 0.0)
    return ox, oy


class Scene:
    def __init__(self, path):
        self.path = path
        self.name = os.path.basename(path)
        d = load_json(path)
        self.actors = d.get("actors") or []
        so = d.get("stageOptions") or {}
        self.textures = {s.get("SpriteInfo"): s.get("Texture") for s in (so.get("SpriteInfo") or [])}
        self.stage_length = so.get("StageLength")
        self.timelines = {tl.get("spriteuid"): tl.get("stage") for tl in (d.get("timelines") or [])}
        self.vars = {}
        for cv in d.get("customvariables") or []:
            n = cv.get("VariableName") or cv.get("Name")
            if n:
                self.vars[n] = cv.get("Value")
        layers = self.vars.get("Layers") or []
        self.layers = {layers[i]: layers[i + 1] for i in range(0, len(layers) - 1, 2)}


class SceneLib:
    def __init__(self, json_dir, atlases):
        self.json_dir = json_dir
        self.atlases = atlases
        self.cache = {}
        self.search_dirs = [os.path.join(json_dir, d) for d in ("TowerSprites", "WeaponSprites", "BloonSprites")]
        self.missing_frames = {}
        self.missing_scenes = {}

    def find(self, name, near=None):
        """Resolve a scene file name. `near` (a directory, e.g. WeaponSprites for weapon references or the
        parent scene's directory for nested scenes) is searched first; some names exist in several dirs."""
        fn = name if name.endswith(".json") or name.endswith(".props") else name + ".json"
        dirs = ([near] if near else []) + self.search_dirs
        for d in dirs:
            p = os.path.join(d, fn)
            if os.path.exists(p):
                return p
        return None

    def load(self, path):
        if path not in self.cache:
            self.cache[path] = Scene(path)
        return self.cache[path]

    def collect(self, scene, t, parent_m, parent_col, ops, layer_filter=None, depth=0, frames_used=None):
        """Append draw ops (atlas, frame, matrix frame-px -> logical units, rgba tint).
        t=None draws the 'rest pose' (actor properties only, timelines not applied); a number evaluates the
        timelines at that time. Nested scenes get the same mode (time 0 when t is a number)."""
        if depth > 12:
            return
        for actor in scene.actors:
            if layer_filter is not None and depth == 0 and not layer_filter(scene.layers.get(actor.get("uid"), 0)):
                continue
            st = actor_state(actor, scene.timelines.get(actor.get("uid")) if t is not None else None, t or 0.0)
            if not st.get("Shown", True):
                continue
            pos = st.get("Position") or [0, 0]
            sc = st.get("Scale") or [1, 1]
            flip = int(st.get("Flip") or 0)
            fx = -1.0 if flip & 1 else 1.0          # 1 = mirror horizontally, 2 = vertically, 3 = both
            fy = -1.0 if flip & 2 else 1.0
            m = mmul(parent_m, mmul(mtrans(pos[0], pos[1]),
                                    mmul(mrot(st.get("Angle") or 0.0), mscale(sc[0] * fx, sc[1] * fy))))
            col = abgr_to_rgba(st.get("Colour"))
            alpha = st.get("Alpha")
            alpha = 1.0 if alpha is None else float(alpha)
            col = (col[0] * parent_col[0], col[1] * parent_col[1], col[2] * parent_col[2],
                   col[3] * parent_col[3] * alpha)
            sprite = actor.get("sprite") or ""
            if actor.get("type") == 2:
                p = self.find(sprite, os.path.dirname(scene.path))
                if not p:
                    self.missing_scenes.setdefault(sprite, set()).add(scene.name)
                    continue
                self.collect(self.load(p), None if t is None else 0.0, m, col, ops, None, depth + 1, frames_used)
                continue
            hint = scene.textures.get(sprite)
            aname = self.atlases.resolve(sprite, hint)
            if aname is None:
                self.missing_frames.setdefault(sprite, set()).add(scene.name)
                continue
            atlas = self.atlases.atlases[aname]
            cell = atlas.cells[sprite]
            w, h = cell.aw / PX_PER_UNIT, cell.ah / PX_PER_UNIT
            ox, oy = alignment_offset(st.get("Alignment"), w, h)
            local = mmul(mtrans(ox - w / 2.0, oy - h / 2.0), mscale(1.0 / PX_PER_UNIT, 1.0 / PX_PER_UNIT))
            ops.append((atlas, sprite, mmul(m, local), col))
            if frames_used is not None:
                frames_used.add((aname, sprite))

    def frames_of(self, scene_path, seen=None):
        """All (atlas, frame) pairs a scene can show at any time (including nested scenes)."""
        seen = set() if seen is None else seen
        out = set()
        if scene_path in seen:
            return out
        seen.add(scene_path)
        sc = self.load(scene_path)
        for a in sc.actors:
            s = a.get("sprite") or ""
            if a.get("type") == 2:
                p = self.find(s, os.path.dirname(scene_path))
                if p:
                    out |= self.frames_of(p, seen)
                else:
                    self.missing_scenes.setdefault(s, set()).add(sc.name)
            else:
                an = self.atlases.resolve(s, sc.textures.get(s))
                if an:
                    out.add((an, s))
                else:
                    self.missing_frames.setdefault(s, set()).add(sc.name)
        return out

    def children_of(self, scene_path, seen=None):
        seen = set() if seen is None else seen
        sc = self.load(scene_path)
        for a in sc.actors:
            if a.get("type") == 2:
                p = self.find(a.get("sprite") or "", os.path.dirname(scene_path))
                if p and p not in seen:
                    seen.add(p)
                    self.children_of(p, seen)
        return seen


def tint(img, col):
    if all(abs(c - 1.0) < 1e-6 for c in col):
        return img
    r, g, b, a = img.split()
    r = r.point(lambda v, k=col[0]: int(v * k + 0.5))
    g = g.point(lambda v, k=col[1]: int(v * k + 0.5))
    b = b.point(lambda v, k=col[2]: int(v * k + 0.5))
    a = a.point(lambda v, k=col[3]: int(v * k + 0.5))
    return Image.merge("RGBA", (r, g, b, a))


def op_corners(op):
    atlas, frame, m, _ = op
    c = atlas.cells[frame]
    return [mapply(m, x, y) for x, y in ((0, 0), (c.aw, 0), (0, c.ah), (c.aw, c.ah))]


def render_ops(ops, canvas, out_m):
    """Draw ops onto RGBA `canvas`; out_m maps logical units -> canvas px."""
    W, H = canvas.size
    for op in ops:
        atlas, frame, m, col = op
        img = tint(atlas.frame(frame), col)
        f = mmul(out_m, m)                          # frame px -> canvas px
        if (abs(f[0] - 1) < 1e-6 and abs(f[4] - 1) < 1e-6 and abs(f[1]) < 1e-6 and abs(f[3]) < 1e-6
                and abs(f[2] - round(f[2])) < 1e-3 and abs(f[5] - round(f[5])) < 1e-3):
            x, y = int(round(f[2])), int(round(f[5]))
            x0, y0, x1, y1 = max(x, 0), max(y, 0), min(x + img.size[0], W), min(y + img.size[1], H)
            if x1 > x0 and y1 > y0:
                canvas.alpha_composite(img.crop((x0 - x, y0 - y, x1 - x, y1 - y)), (x0, y0))
            continue
        pts = [mapply(f, x, y) for x, y in ((0, 0), (img.size[0], 0), (0, img.size[1]), img.size)]
        x0 = max(int(math.floor(min(p[0] for p in pts))), 0)
        y0 = max(int(math.floor(min(p[1] for p in pts))), 0)
        x1 = min(int(math.ceil(max(p[0] for p in pts))), W)
        y1 = min(int(math.ceil(max(p[1] for p in pts))), H)
        if x1 <= x0 or y1 <= y0:
            continue
        g = minv(mmul(mtrans(-x0, -y0), f))
        if g is None:
            continue
        layer = img.convert("RGBa").transform((x1 - x0, y1 - y0), Image.AFFINE, g, resample=Image.BILINEAR)
        canvas.alpha_composite(layer.convert("RGBA"), (x0, y0))
    return canvas


def render_scene_fit(lib, scene, t=0.0, scale=PX_PER_UNIT, pad=2):
    """Render a scene onto a tight canvas. Returns (image, origin_px) where origin_px is where the scene's
    logical (0,0) lies in the image. Empty scenes return (None, None)."""
    ops = []
    lib.collect(scene, t, mscale(1, 1), (1, 1, 1, 1), ops)
    if not ops:
        return None, None
    pts = [p for op in ops for p in op_corners(op)]
    minx, miny = min(p[0] for p in pts) * scale, min(p[1] for p in pts) * scale
    maxx, maxy = max(p[0] for p in pts) * scale, max(p[1] for p in pts) * scale
    ox, oy = -math.floor(minx) + pad, -math.floor(miny) + pad
    W, H = int(math.ceil(maxx)) + ox + pad, int(math.ceil(maxy)) + oy + pad
    canvas = Image.new("RGBA", (max(W, 1), max(H, 1)), (0, 0, 0, 0))
    render_ops(ops, canvas, mmul(mtrans(ox, oy), mscale(scale, scale)))
    return canvas, [ox, oy]


def render_map_side(lib, scene, layer_filter=None, scale=PX_PER_UNIT):
    """Side props scene -> (240*scale) x (320*scale) image; logical (0,0) = side centre = mask (120,160)."""
    W, H = int(SIDE_W * scale), int(SIDE_H * scale)
    root = mscale(1, 1)
    sv = scene.vars.get("Scale")                     # hydro_dam_right: [-1, 1] mirrors the whole scene
    if isinstance(sv, list) and len(sv) == 2:
        root = mscale(float(sv[0]), float(sv[1]))
    ops = []
    lib.collect(scene, 0.0, root, (1, 1, 1, 1), ops, layer_filter)
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    render_ops(ops, canvas, mmul(mtrans(W / 2.0, H / 2.0), mscale(scale, scale)))
    return canvas, len(ops)


# ------------------------------------------------------------------------------------------------ references
REF_FRAME_KEYS = {"GraphicName", "ProjectileGraphic"}
REF_FRAME_LIST_KEYS = {"SpriteList"}
REF_SCENE_KEYS = {"SpriteFile", "CompoundSprite", "SpriteName", "DefaultSprite", "ParticleEffect",
                  "CompoundEffect", "BonusHealthEffect"}


def walk_refs(obj, out, path="", task_type=None):
    """Collect sprite references from weapon/upgrade JSON: (json path, enclosing task Type, key, value)."""
    if isinstance(obj, dict):
        tt = obj.get("Type") if isinstance(obj.get("Type"), str) else task_type
        for k, v in obj.items():
            p = f"{path}.{k}" if path else k
            if k in REF_FRAME_KEYS and isinstance(v, str) and v:
                out.append({"path": p, "task": tt, "key": k, "frame": v})
            elif k in REF_FRAME_LIST_KEYS and isinstance(v, list):
                for s in v:
                    if isinstance(s, str) and s:
                        out.append({"path": p, "task": tt, "key": k, "frame": s})
            elif k in REF_SCENE_KEYS and isinstance(v, str) and v:
                out.append({"path": p, "task": tt, "key": k, "scene": v})
            else:
                walk_refs(v, out, p, tt)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            walk_refs(v, out, f"{path}[{i}]", task_type)
    return out


# ------------------------------------------------------------------------------------------------ extraction
class Extractor:
    def __init__(self, game, json_dir, out, all_atlases=False):
        self.game, self.json_dir, self.out = game, json_dir, out
        self.all_atlases = all_atlases
        self.tex_dir = os.path.join(game, "Textures", "High")
        self.atlases = AtlasSet(self.tex_dir)
        self.lib = SceneLib(json_dir, self.atlases)
        self.manifest = {}
        self.frame_files = {}         # (atlas, frame) -> relative output path
        self.frame_cats = {}          # (atlas, frame) -> set(categories)
        self.frame_refs = {}          # (atlas, frame) -> set(referrers)

    # --- bookkeeping
    def claim(self, key, cat, ref):
        self.frame_cats.setdefault(key, set()).add(cat)
        self.frame_refs.setdefault(key, set()).add(ref)

    def p(self, *parts):
        path = os.path.join(self.out, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        return path

    def save(self, img, *parts):
        path = self.p(*parts)
        img.save(path, optimize=False)
        return rel(self.out, path)

    # --- steps
    def run(self):
        self.manifest = {
            "generator": "tools/extract_assets.py",
            "game_version": self.game_version(),
            "sources": {"game_assets": self.game, "json": self.json_dir, "textures": self.tex_dir},
            "units": {
                "logical_side_size": [SIDE_W, SIDE_H],
                "texture_px_per_logical_unit": PX_PER_UNIT,
                "note": "Sprite frames are stored at High-texture resolution (2 px per logical unit). Draw them at "
                        "0.5 x to work in logical units. Composite origins give the px where logical (0,0) lies.",
            },
        }
        self.scan_references()
        self.export_frames()
        self.export_towers()
        self.export_bloons()
        self.export_weapon_scenes()
        self.export_maps()
        self.export_fonts()
        self.manifest["atlases"] = {
            n: {"xml": rel(self.game, a.xml_path), "image": rel(self.game, a.image_path), "type": a.type,
                "texw": a.texw, "texh": a.texh, "cells": len(a.cells), "sha1": sha1_file(a.image_path)}
            for n, a in sorted(self.atlases.atlases.items())}
        tablet = os.path.join(self.game, "Textures", "Tablet")
        if os.path.isdir(tablet):
            self.manifest["tablet_atlases_not_extracted"] = sorted(
                fn[:-4] for fn in os.listdir(tablet) if fn.endswith(".xml"))
        self.manifest["missing"] = {
            "frames": {k: sorted(v) for k, v in sorted(self.lib.missing_frames.items())},
            "scenes": {k: sorted(v) for k, v in sorted(self.lib.missing_scenes.items())},
        }
        with open(self.p("manifest.json"), "w") as f:
            json.dump(self.manifest, f, indent=1, sort_keys=False)
        print(f"wrote {os.path.join(self.out, 'manifest.json')}: {len(self.frame_files)} frames, "
              f"{len(self.manifest.get('composites', {}))} composites, {len(self.manifest.get('maps', {}))} maps")

    def game_version(self):
        plist = os.path.join(os.path.dirname(os.path.dirname(self.game)), "Info.plist")
        try:
            with open(plist, "rb") as f:
                d = plistlib.load(f)
            return {"CFBundleShortVersionString": d.get("CFBundleShortVersionString"),
                    "CFBundleVersion": d.get("CFBundleVersion")}
        except Exception:
            return None

    def scan_references(self):
        J = self.json_dir
        lib = self.lib
        # tower definitions -> sprite upgrade definitions -> TowerSprites scenes; icons
        self.towers = {}
        tdir = os.path.join(J, "TowerDefinitions")
        for fn in sorted(os.listdir(tdir)):
            if not fn.endswith(".tower"):
                continue
            d = load_json(os.path.join(tdir, fn))
            name = d.get("TypeName") or fn[:-6]
            entry = {"file": fn}
            for k in ("Icon", "UpgradeIcons", "UpgradeAvatars", "DefaultSprite", "SpriteUpgradeDefinition",
                      "DefaultWeapons", "RotatesToTarget"):
                if k in d:
                    entry[k] = d[k]
            sud = d.get("SpriteUpgradeDefinition")
            if sud:
                p = os.path.join(J, "TowerSpriteUpgradeDefinitions", sud)
                if os.path.exists(p):
                    u = load_json(p)
                    sprites = u.get("Sprites") or {}
                    levels = u.get("UpgradeLevels") or {}
                    entry["sprite_by_upgrade"] = {lv: sprites.get(str(idx)) for lv, idx in sorted(levels.items())}
                    entry["sprites"] = sprites
                else:
                    entry["sprite_upgrade_definition_missing"] = True
            icons = [d.get("Icon")] + [x for row in (d.get("UpgradeIcons") or []) for x in row] + \
                    [x for row in (d.get("UpgradeAvatars") or []) for x in row]
            for ic in icons:
                if ic:
                    an = self.atlases.resolve(ic)
                    if an:
                        self.claim((an, ic), "icons", f"TowerDefinitions/{fn}")
            self.towers[name] = entry
        # tower sprite scenes
        for fn in sorted(os.listdir(os.path.join(J, "TowerSprites"))):
            if fn.endswith(".json") and fn not in ("CacheList.json", "SubCompoundList.json"):
                for key in lib.frames_of(os.path.join(J, "TowerSprites", fn)):
                    self.claim(key, "towers", f"TowerSprites/{fn}")
        # bloons
        for fn in sorted(os.listdir(os.path.join(J, "BloonSprites"))):
            if fn.endswith(".json") and fn != "CacheList.json":
                for key in lib.frames_of(os.path.join(J, "BloonSprites", fn)):
                    self.claim(key, "bloons", f"BloonSprites/{fn}")
        # weapons and upgrades
        self.weapon_refs = {}
        self.projectile_scenes, self.effect_scenes = set(), set()
        for sub, ext in (("WeaponDefinitions", ".weapon"), ("UpgradeDefinitions", ".upgrades")):
            base = os.path.join(J, sub)
            for root, _, files in os.walk(base):
                for fn in sorted(files):
                    if not fn.endswith(ext):
                        continue
                    relp = rel(base, os.path.join(root, fn))
                    refs = walk_refs(load_json(os.path.join(root, fn)), [])
                    for r in refs:
                        if "frame" in r:
                            an = self.atlases.resolve(r["frame"])
                            r["atlas"] = an
                            if an:
                                self.claim((an, r["frame"]), "projectiles", f"{sub}/{relp}")
                            else:
                                lib.missing_frames.setdefault(r["frame"], set()).add(f"{sub}/{relp}")
                        else:
                            sc = r["scene"]
                            if "{" in sc:          # templated names, e.g. armour_overlay_{type}.json
                                r["template"] = True
                                continue
                            p = lib.find(sc, os.path.join(J, "WeaponSprites"))
                            r["resolved"] = rel(J, p) if p else None
                            if p:
                                (self.projectile_scenes if r["task"] == "Projectile" or r["key"] == "CompoundSprite"
                                 else self.effect_scenes).add(p)
                            else:
                                lib.missing_scenes.setdefault(sc, set()).add(f"{sub}/{relp}")
                    if refs:
                        self.weapon_refs[f"{sub}/{relp}"] = refs
        # WeaponSprites scenes not referenced by a projectile task are treated as effects
        ws = os.path.join(J, "WeaponSprites")
        for fn in sorted(os.listdir(ws)):
            if fn.endswith(".json") and fn not in ("CacheList.json", "SubCompoundList.json"):
                p = os.path.join(ws, fn)
                if p not in self.projectile_scenes:
                    self.effect_scenes.add(p)
        for p in sorted(self.projectile_scenes):
            for key in lib.frames_of(p):
                self.claim(key, "projectiles", rel(J, p))
        for p in sorted(self.effect_scenes - self.projectile_scenes):
            for key in lib.frames_of(p):
                self.claim(key, "effects", rel(J, p))
        # atlas-wide categories
        for an in GAMEPLAY_ATLASES:
            a = self.atlases.atlases.get(an)
            if not a:
                continue
            cat = "hud" if an in HUD_ATLASES else "icons" if an in ICON_ATLASES else "misc"
            for n in a.cells:
                if (an, n) not in self.frame_cats:
                    self.claim((an, n), cat, f"atlas:{an}")

    def export_frames(self):
        used_paths = {}
        by_atlas = {}
        for key in self.frame_cats:
            by_atlas.setdefault(key[0], []).append(key)
        frames_out = {}
        for an in sorted(by_atlas):
            atlas = self.atlases.atlases[an]
            for key in sorted(by_atlas[an]):
                cats = self.frame_cats[key]
                cat = next(c for c in CATEGORY_PRIORITY if c in cats)
                fname = safe_name(key[1])
                relp = f"{cat}/{fname}.png"
                if relp in used_paths and used_paths[relp] != key:
                    relp = f"{cat}/{fname}@{an}.png"
                used_paths[relp] = key
                self.save(atlas.frame(key[1]), relp)
                self.frame_files[key] = relp
                c = atlas.cells[key[1]]
                frames_out[f"{an}/{key[1]}"] = dict(c.as_dict(), file=relp, categories=sorted(cats),
                                                    referenced_by=sorted(self.frame_refs.get(key, []))[:12])
            if an not in GAMEPLAY_ATLASES:
                atlas.release()
        if self.all_atlases:
            for an, atlas in sorted(self.atlases.atlases.items()):
                if an in GAMEPLAY_ATLASES or self.is_map_atlas(an):
                    continue
                for n in atlas.cells:
                    if (an, n) in self.frame_files:
                        continue
                    relp = f"other/{safe_name(an)}/{safe_name(n)}.png"
                    self.save(atlas.frame(n), relp)
                    self.frame_files[(an, n)] = relp
                    frames_out[f"{an}/{n}"] = dict(atlas.cells[n].as_dict(), file=relp, categories=["other"])
                atlas.release()
        self.manifest["frames"] = frames_out
        index = {}
        for (an, n), relp in sorted(self.frame_files.items(), key=lambda kv: (GAMEPLAY_ATLASES.index(kv[0][0])
                                                                               if kv[0][0] in GAMEPLAY_ATLASES else 99)):
            index.setdefault(n, f"{an}/{n}")
        self.manifest["frame_index"] = dict(sorted(index.items()))

    def is_map_atlas(self, an):
        return os.path.isdir(os.path.join(self.json_dir, "LevelDefinitions", an))

    def composite(self, scene_path, relp, t=0.0, fallback=True):
        """Render a scene at time t. Scenes that show nothing at t (e.g. effects that start hidden) are rendered
        at the first keyframe time where something is shown; the time used is recorded."""
        sc = self.lib.load(scene_path)
        img, origin = render_scene_fit(self.lib, sc, t)
        used = t
        if img is None and fallback:
            t0 = -1.0 if t is None else t
            times = sorted({k.get("Time", 0.0) for st in sc.timelines.values() for k in (st or [])
                            if k.get("Shown") and k.get("Time", 0.0) > t0})
            for tt in times:
                img, origin = render_scene_fit(self.lib, sc, tt)
                if img is not None:
                    used = tt
                    break
        if img is None:
            return {"file": None, "empty": True, "stage_length": sc.stage_length}
        return {"file": self.save(img, relp), "origin_px": origin, "t": used, "stage_length": sc.stage_length}

    def export_towers(self):
        J = self.json_dir
        comps = self.manifest.setdefault("composites", {})
        tdir = os.path.join(J, "TowerSprites")
        for fn in sorted(os.listdir(tdir)):
            if fn.endswith(".json") and fn not in ("CacheList.json", "SubCompoundList.json"):
                sc = self.lib.load(os.path.join(tdir, fn))
                entry = self.composite(sc.path, f"towers/composed/{safe_name(fn[:-5])}.png", t=0.0)
                fp = sc.vars.get("FirePosition")
                if fp:
                    entry["fire_position"] = fp
                comps[f"TowerSprites/{fn}"] = entry
        for name, e in self.towers.items():
            if "sprite_by_upgrade" in e:
                e["composed_by_upgrade"] = {
                    lv: (comps.get(f"TowerSprites/{s}.json") or {}).get("file") for lv, s in e["sprite_by_upgrade"].items()}
            if e.get("DefaultSprite"):
                p = self.lib.find(e["DefaultSprite"])
                e["default_sprite_resolved"] = rel(J, p) if p else None
        self.manifest["towers"] = self.towers

    def export_bloons(self):
        J = self.json_dir
        comps = self.manifest.setdefault("composites", {})
        bdir = os.path.join(J, "BloonSprites")
        for fn in sorted(os.listdir(bdir)):
            if fn.endswith(".json") and fn != "CacheList.json":
                comps[f"BloonSprites/{fn}"] = self.composite(os.path.join(bdir, fn),
                                                             f"bloons/composed/_scenes/{safe_name(fn[:-5])}.png")
        bloons = {}
        ddir = os.path.join(J, "BloonDefinitions")
        for fn in sorted(os.listdir(ddir)):
            if not fn.endswith(".bloon"):
                continue
            d = load_json(os.path.join(ddir, fn))
            typ = d.get("Type") or fn[:-6]
            e = {"file": fn, "scale": d.get("Scale", 1.0), "radius": d.get("Radius"),
                 "initial_health": d.get("InitialHealth"), "draw_layer": d.get("DrawLayer"),
                 "rotate_to_path_direction": d.get("RotateToPathDirection", False)}
            states = {}
            if d.get("SpriteFile"):
                p = self.lib.find(d["SpriteFile"], bdir)
                e["sprite_file"] = rel(J, p) if p else None
                levels = d.get("GraphicsAtDamageLevels") or []
                n = max(1, len(levels))
                e["graphics_at_damage_levels"] = levels
                if p:
                    for base, bname in BLOON_GRAPHIC_BASES.items():
                        for time_, thr in (levels or [[0.0, None]]):
                            t = float(time_) + n * base * GRAPHIC_TIME_STEP
                            key = bname if thr is None else f"{bname}_hp{thr}"
                            c = self.composite(p, f"bloons/composed/{safe_name(typ)}/{key}.png", t, fallback=False)
                            c["health_threshold"] = thr
                            states[key] = c
            for k in ("SpriteFilesAtDamageLevels", "GlueFilesAtDamageLevels", "CorrosiveGlueFilesAtDamageLevels"):
                if d.get(k):
                    e[k] = d[k]
            for scene, thr in d.get("SpriteFilesAtDamageLevels") or []:
                p = self.lib.find(scene, bdir)
                if p:
                    c = self.composite(p, f"bloons/composed/{safe_name(typ)}/hp{thr}.png")
                    c["scene"] = scene
                    c["health_threshold"] = thr
                    states[f"hp{thr}"] = c
            e["states"] = states
            bloons[typ] = e
        self.manifest["bloons"] = bloons

    def export_weapon_scenes(self):
        J = self.json_dir
        comps = self.manifest.setdefault("composites", {})
        ws = os.path.join(J, "WeaponSprites")
        for fn in sorted(os.listdir(ws)):
            if fn.endswith(".json") and fn not in ("CacheList.json", "SubCompoundList.json"):
                p = os.path.join(ws, fn)
                cat = "projectiles" if p in self.projectile_scenes else "effects"
                comps[f"WeaponSprites/{fn}"] = dict(self.composite(p, f"{cat}/composed/{safe_name(fn[:-5])}.png"),
                                                    category=cat)
        for refs in self.weapon_refs.values():
            for r in refs:
                if "frame" in r and r.get("atlas"):
                    r["file"] = self.frame_files.get((r["atlas"], r["frame"]))
                elif r.get("resolved"):
                    r["composed"] = (comps.get(r["resolved"]) or {}).get("file")
        self.manifest["weapons"] = self.weapon_refs

    def export_maps(self):
        J = self.json_dir
        ldir = os.path.join(J, "LevelDefinitions")
        tracks = {}
        try:
            for row in load_json(os.path.join(J, "tracklist.json")).get("Tracks", []):
                tracks[row[1]] = {"display_name": row[2], "has_water": bool(row[5])}
        except Exception:
            pass
        maps = {}
        for m in sorted(os.listdir(ldir)):
            mdir = os.path.join(ldir, m)
            if not os.path.isdir(mdir):
                continue
            entry = dict(tracks.get(m, {}), sides={})
            atlas = self.atlases.atlases.get(m)
            if atlas is not None:
                entry["atlas"] = m
                frames = {}
                for n in sorted(atlas.cells):
                    frames[n] = self.save(atlas.frame(n), "maps", m, "frames", safe_name(n) + ".png")
                entry["frames"] = frames
            for side in ("left", "right"):
                pp = os.path.join(mdir, f"{m}_{side}.props")
                if not os.path.exists(pp):
                    continue
                sc = self.lib.load(pp)
                img, nops = render_map_side(self.lib, sc)
                s = {"background": self.save(img, "maps", m, f"{side}.png"), "size_px": list(img.size),
                     "drawn_actors": nops}
                layer_vals = sorted(set(sc.layers.get(a.get("uid"), 0) for a in sc.actors))
                s["layer_values"] = layer_vals
                if len(layer_vals) > 1:
                    layers = {}
                    for lv in layer_vals:
                        limg, n = render_map_side(self.lib, sc, lambda v, lv=lv: v == lv)
                        if n:
                            layers[str(lv)] = self.save(limg, "maps", m, f"{side}_layer{lv}.png")
                    s["layers"] = layers
                if sc.vars.get("Scale"):
                    s["scene_scale"] = sc.vars["Scale"]
                entry["sides"][side] = s
            if len(entry["sides"]) == 2:
                l = Image.open(os.path.join(self.out, entry["sides"]["left"]["background"]))
                r = Image.open(os.path.join(self.out, entry["sides"]["right"]["background"]))
                both = Image.new("RGBA", (l.size[0] + r.size[0], max(l.size[1], r.size[1])), (0, 0, 0, 0))
                both.paste(l, (0, 0))
                both.paste(r, (l.size[0], 0))
                entry["both_sides"] = self.save(both, "maps", m, "both.png")
            maps[m] = entry
            if atlas is not None:
                atlas.release()
        self.manifest["maps"] = maps
        self.manifest["map_transform"] = {
            "side_image_px": "bg_px = mask_px * 2 (each side image is 480x640 for the 240x320 mask/path frame)",
            "side_logical_origin": "props scene (0,0) = side centre = mask/path (120,160)",
            "both_sides_image": "left side at x in [0,480), right side at [480,960): layout of the two sides "
                                "in-game is UNKNOWN; this is a convenience image",
        }

    def export_fonts(self):
        fdir = os.path.join(self.game, "Fonts", "High")
        fonts = {}
        if not os.path.isdir(fdir):
            self.manifest["fonts"] = fonts
            return
        for fn in sorted(os.listdir(fdir)):
            if not fn.endswith(".fnt"):
                continue
            src = os.path.join(fdir, fn)
            dst = self.p("fonts", fn)
            shutil.copyfile(src, dst)
            entry = {"fnt": rel(self.out, dst), "pages": []}
            try:
                root = ET.parse(src).getroot()
                common = root.find("common")
                common = common.attrib if common is not None else {}
                entry["line_height"] = int(float(common.get("lineHeight") or 0))
                entry["base"] = int(float(common.get("base") or 0))
                for pg in root.iter("page"):
                    pf = os.path.join(fdir, pg.get("file"))
                    if os.path.exists(pf):
                        shutil.copyfile(pf, self.p("fonts", pg.get("file")))
                        entry["pages"].append("fonts/" + pg.get("file"))
                chars = {}
                for ch in root.iter("char"):
                    chars[ch.get("id")] = {k: int(float(ch.get(k) or 0)) for k in
                                           ("x", "y", "width", "height", "xoffset", "yoffset", "xadvance", "page")}
                kern = [[int(float(k.get(a) or 0)) for a in ("first", "second", "amount")]
                        for k in root.iter("kerning")]
                with open(self.p("fonts", fn[:-4] + ".json"), "w") as f:
                    json.dump({"line_height": entry["line_height"], "base": entry["base"], "pages": entry["pages"],
                               "chars": chars, "kernings": kern}, f, indent=0)
                entry["json"] = f"fonts/{fn[:-4]}.json"
            except ET.ParseError as e:
                entry["error"] = str(e)
            fonts[fn[:-4]] = entry
        self.manifest["fonts"] = fonts


# ------------------------------------------------------------------------------------------------ debug overlays
MASK_COLOURS = {1: (255, 40, 40), 2: (255, 170, 0), 4: (40, 120, 255)}
NODE_COLOURS = [(255, 0, 255), (0, 255, 255), (255, 255, 0), (0, 255, 0), (255, 128, 0), (255, 255, 255),
                (128, 0, 255), (0, 128, 255), (255, 0, 128), (128, 255, 0)]


def debug_maps(game, json_dir, out, maps):
    sys.path.insert(0, HERE)
    import decode_mask  # noqa: E402  (tools/decode_mask.py)
    atlases = AtlasSet(os.path.join(game, "Textures", "High"))
    lib = SceneLib(json_dir, atlases)
    os.makedirs(os.path.join(out, "debug"), exist_ok=True)
    s = PX_PER_UNIT
    for m in maps:
        panels = []
        for side in ("left", "right"):
            base = os.path.join(json_dir, "LevelDefinitions", m, f"{m}_{side}")
            bg, _ = render_map_side(lib, lib.load(base + ".props"))
            bg = Image.alpha_composite(Image.new("RGBA", bg.size, (0, 0, 0, 255)), bg)
            mask = decode_mask.decode(base + ".mask")
            ov = Image.new("RGBA", (mask.w, mask.h), (0, 0, 0, 0))
            px = ov.load()
            for y in range(mask.h):
                for x in range(mask.w):
                    v = mask.at(x, y)
                    if v & 2:
                        px[x, y] = MASK_COLOURS[2] + (170,)
                    elif v & 4:
                        px[x, y] = MASK_COLOURS[4] + (170,)
                    elif v & 1:
                        px[x, y] = MASK_COLOURS[1] + (120,)
            ov = ov.resize((int(mask.w * s), int(mask.h * s)), Image.NEAREST)
            path = load_json(base + ".path")
            mp = load_json(base + ".map")
            send = mp.get("BloonSendPath")
            for with_mask in (False, True):
                img = Image.alpha_composite(bg, ov) if with_mask else bg.copy()
                draw_paths(img, path, send, s)
                d = ImageDraw.Draw(img)
                d.rectangle((0, 0, img.size[0] - 1, img.size[1] - 1), outline=(255, 255, 255, 255))
                d.rectangle((0, img.size[1] - 16, img.size[0], img.size[1]), fill=(0, 0, 0, 200))
                label = "mask: red=block orange=path blue=water" if with_mask else "S=spawn node, *=BloonSendPath"
                d.text((4, img.size[1] - 14), f"{m}_{side}  bg_px=2*mask_px  {label}", fill=(255, 255, 255, 255))
                panels.append(img)
        W = sum(p.size[0] for p in panels) + 8 * (len(panels) - 1)
        sheet = Image.new("RGBA", (W, max(p.size[1] for p in panels)), (40, 40, 40, 255))
        x = 0
        for p in panels:
            sheet.paste(p, (x, 0))
            x += p.size[0] + 8
        dst = os.path.join(out, "debug", f"{m}_debug.png")
        sheet.convert("RGB").save(dst)
        print("wrote", dst)


def draw_paths(img, path, send, s):
    """Path nodes (mask px * s) as coloured polylines; label = node index, S = spawn flag, * = BloonSendPath."""
    d = ImageDraw.Draw(img)
    for i, node in enumerate(path.get("Nodes", [])):
        pts = [(x * s, y * s) for x, y in node.get("Points", [])]
        col = NODE_COLOURS[i % len(NODE_COLOURS)]
        if len(pts) > 1:
            d.line(pts, fill=col + (255,), width=5 if i == send else 2)
        for (x, y) in pts:
            d.ellipse((x - 2, y - 2, x + 2, y + 2), fill=col + (255,))
        if pts:
            x, y = pts[0]
            x, y = min(max(x, 4), img.size[0] - 40), min(max(y, 4), img.size[1] - 30)
            tag = f"n{i}" + ("S" if node.get("Flags", 0) & 1 else "") + ("*" if i == send else "")
            d.rectangle((x, y, x + 8 * len(tag) + 4, y + 12), fill=(0, 0, 0, 200))
            d.text((x + 2, y), tag, fill=col + (255,))
    for link in path.get("Links", []):          # dashed white segment from the end of Start to the start of End
        try:
            a = path["Nodes"][link["Start"]]["Points"][-1]
            b = path["Nodes"][link["End"]]["Points"][0]
        except (IndexError, KeyError):
            continue
        d.line([(a[0] * s, a[1] * s), (b[0] * s, b[1] * s)], fill=(255, 255, 255, 255), width=1)


# ------------------------------------------------------------------------------------------------ CLI
def main(argv):
    repo = find_repo()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", nargs="?", default="extract", choices=["extract", "debug", "jpng"])
    ap.add_argument("args", nargs="*")
    ap.add_argument("--game", default=DEFAULT_GAME, help="game Contents/Resources/Assets directory (read-only)")
    ap.add_argument("--json", default=os.path.join(repo, "game_data", "Assets", "JSON"),
                    help="decrypted Assets/JSON directory (read-only)")
    ap.add_argument("--out", default=os.path.join(repo, "assets_local"), help="output directory")
    ap.add_argument("--clean", action="store_true", help="delete previous extractor output dirs under --out first")
    ap.add_argument("--all-atlases", action="store_true", help="also dump every frame of non-gameplay atlases")
    a = ap.parse_args(argv)
    out = os.path.abspath(a.out)
    for src in (a.game, a.json):
        if os.path.commonpath([out, os.path.abspath(src)]) == os.path.abspath(src):
            sys.exit("refusing to write inside a source directory")
    if a.command == "jpng":
        with open(a.args[0], "rb") as f:
            img, info = decode_jpng(f.read())
        img.save(a.args[1])
        print(json.dumps(info))
        return
    if a.command == "debug":
        debug_maps(a.game, a.json, out, a.args or ["park", "hydro_dam", "interchange"])
        return
    if a.clean:
        for d in OUTPUT_DIRS:
            p = os.path.join(out, d)
            if os.path.isdir(p):
                shutil.rmtree(p)
    os.makedirs(out, exist_ok=True)
    Extractor(a.game, a.json, out, a.all_atlases).run()


if __name__ == "__main__":
    main(sys.argv[1:])
