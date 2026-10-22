"""Generate research/maps/<map>.md, research/maps/_index.md and a stats dump used for _schema.md."""
import json, glob, os, math, struct, collections

ROOT = "/Users/alex/Documents/Programming Projects/bloonsBot"
J = ROOT + "/game_data/Assets/JSON"
LD = J + "/LevelDefinitions"
OUTD = ROOT + "/research/maps"
STATS = "/private/tmp/claude-501/-Users-alex-Documents-Programming-Projects-bloonsBot/d68e67f9-07b1-46f2-9a94-ff41cec74d00/scratchpad/maps_stats.txt"

W, H = 240, 320
red = json.load(open(J + "/BloonDefinitions/Red.bloon"))
# [H9] the engine speed (bloonsim/engine/bloons.py bloon_speed, rounds <= 31): BaseSpeed x f32(9/14) x (SpeedMultiplier
# + SpeedModifier 0.05) = 45 x 1.05 = 47.25 px/s, not BaseSpeed x SpeedMultiplier = 70 (research/bloons.md §2)
RED_BASE = 45.0  # f32(70 x 9/14), CBloonFactory::Create @0x100082bb3
RED_SPEED = RED_BASE * (red["SpeedMultiplier"] + 0.05)

# ---------- tracklist / mode lists ----------
tracks = json.load(open(J + "/tracklist.json"))["Tracks"]
TL = {t[1]: t for t in tracks}
TL_ORDER = [t[1] for t in tracks]
modelists = {}
for m in ["WaterMaps", "NoWaterMaps", "ChocolateBoxMaps", "SpringMeadowsMaps", "Tutorial", "NewPlayerGame"]:
    d = json.load(open(f"{J}/GameModeDefinitions/Modes/{m}.mode"))
    modelists[m] = d["LobbyRules"]["SelectableTrackList"]
RULESET_FOR = {"WaterMaps": "Wetlands", "NoWaterMaps": "Drylands", "ChocolateBoxMaps": "ChocolateBox", "SpringMeadowsMaps": "SpringMeadows"}


def fmt(x, nd=1):
    s = f"{x:.{nd}f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def decode_mask(path):
    b = open(path, "rb").read()
    w, h = struct.unpack_from("<II", b, 0)
    data = bytearray()
    for i in range(8, len(b) - 1, 2):
        data += bytes([b[i + 1]]) * b[i]
    px = bytearray(w * h)
    for i in range(w * h):
        byte = data[i >> 1]
        px[i] = (byte & 0xF) if (i & 1) == 0 else (byte >> 4)
    return w, h, px, len(data), len(b)


def plen(pts):
    return sum(math.dist(pts[k], pts[k + 1]) for k in range(len(pts) - 1))


def clip_len(p, q):
    """length of segment p-q inside [0,W]x[0,H] (Liang-Barsky)."""
    x0, y0 = p; x1, y1 = q
    dx, dy = x1 - x0, y1 - y0
    t0, t1 = 0.0, 1.0
    for pp, qq in ((-dx, x0), (dx, W - x0), (-dy, y0), (dy, H - y0)):
        if pp == 0:
            if qq < 0:
                return 0.0
        else:
            t = qq / pp
            if pp < 0:
                t0 = max(t0, t)
            else:
                t1 = min(t1, t)
    if t1 <= t0:
        return 0.0
    return (t1 - t0) * math.hypot(dx, dy)


def onscreen(pts):
    return sum(clip_len(pts[k], pts[k + 1]) for k in range(len(pts) - 1))


def routes_from(start, nodes, links):
    """Follow links from node `start`. Returns list of (node_seq, link_seq)."""
    out = []

    def dfs(n, seq, lseq):
        nxt = [l for l in links if l["Start"] == n]
        if not nxt or n in seq:
            out.append((seq + [n], lseq))
            return
        for l in nxt:
            dfs(l["End"], seq + [n], lseq + [l])
    dfs(start, [], [])
    return out


def route_metrics(seq, lseq, nodes):
    Ln = sum(plen(nodes[i]["Points"]) for i in seq)
    on = sum(onscreen(nodes[i]["Points"]) for i in seq)
    gaps = 0.0
    for l in lseq:
        a = nodes[l["Start"]]["Points"][-1]; b = nodes[l["End"]]["Points"][0]
        gaps += math.dist(a, b)
        on += clip_len(a, b)
    return Ln, gaps, on


def sample_path_mask(nodes, px):
    hit = tot = 0
    for n in nodes:
        pts = n["Points"]
        for k in range(len(pts) - 1):
            (x0, y0), (x1, y1) = pts[k], pts[k + 1]
            L = math.dist(pts[k], pts[k + 1])
            steps = max(1, int(L / 2))
            for s in range(steps + 1):
                x = x0 + (x1 - x0) * s / steps; y = y0 + (y1 - y0) * s / steps
                xi, yi = int(x), int(y)
                if 0 <= xi < W and 0 <= yi < H:
                    tot += 1
                    if px[yi * W + xi] & 2:
                        hit += 1
    return hit, tot


TRANSFORMS = {
    "identical": lambda x, y: (x, y),
    "mirror L-R (x→240−x)": lambda x, y: (W - x, y),
    "mirror T-B (y→320−y)": lambda x, y: (x, H - y),
    "rotate 180°": lambda x, y: (W - x, H - y),
}


def path_sym(lp, rp):
    res = []
    for i, (a, b) in enumerate(zip(lp["Nodes"], rp["Nodes"])):
        A, B = a["Points"], b["Points"]
        best = None
        if len(A) == len(B):
            for name, f in TRANSFORMS.items():
                for rev in (False, True):
                    BB = B[::-1] if rev else B
                    d = max(math.dist(f(*p), q) for p, q in zip(A, BB))
                    if best is None or d < best[0]:
                        best = (d, name + (" (reversed)" if rev else ""))
            res.append(f"node {i}: {best[1]}, max point deviation {fmt(best[0],2)}")
        else:
            # compare endpoints only
            best = None
            for name, f in TRANSFORMS.items():
                d = max(math.dist(f(*A[0]), B[0]), math.dist(f(*A[-1]), B[-1]))
                if best is None or d < best[0]:
                    best = (d, name)
            res.append(f"node {i}: point counts differ ({len(A)} vs {len(B)}); endpoints best match {best[1]} (max dev {fmt(best[0],2)})")
    if len(lp["Nodes"]) != len(rp["Nodes"]):
        res.append(f"node counts differ: left {len(lp['Nodes'])}, right {len(rp['Nodes'])}")
    return res


def mask_sym(pl, pr):
    out = {}
    for name, f in TRANSFORMS.items():
        same = 0
        for y in range(H):
            for x in range(W):
                tx, ty = f(x, y)
                tx = int(tx) if name in ("identical", "mirror T-B (y→320−y)") else W - 1 - x
                ty = y if name in ("identical", "mirror L-R (x→240−x)") else H - 1 - y
                if pl[y * W + x] == pr[ty * W + tx]:
                    same += 1
        out[name] = same / (W * H) * 100
    return out


def cats(px):
    c = collections.Counter(px)
    tot = W * H
    land = c[0]
    water_ok = sum(v for k, v in c.items() if k & 4 and not k & 1)
    water_any = sum(v for k, v in c.items() if k & 4)
    path = sum(v for k, v in c.items() if k & 2)
    blocked_land = sum(v for k, v in c.items() if k & 1 and not k & 2 and not k & 4)
    return dict(hist=dict(sorted(c.items())), land=land, water_ok=water_ok, water_any=water_any, path=path,
                blocked=blocked_land, tot=tot)


def thumb(px, cell=6):
    rows = []
    for cy in range(0, H, cell):
        line = []
        for cx in range(0, W, cell):
            cnt = collections.Counter()
            n = 0
            for y in range(cy, min(H, cy + cell)):
                for x in range(cx, min(W, cx + cell)):
                    v = px[y * W + x]; n += 1
                    if v & 2:
                        cnt["="] += 1
                    elif v & 4:
                        cnt["x" if v & 1 else "~"] += 1
                    elif v & 1:
                        cnt["#"] += 1
                    elif v == 0:
                        cnt["."] += 1
                    else:
                        cnt["?"] += 1
            if cnt["="] >= 0.25 * n:
                line.append("=")
            else:
                line.append(cnt.most_common(1)[0][0])
        rows.append("".join(line))
    return rows


def pts_str(pts):
    return " ".join(f"({fmt(x)},{fmt(y)})" for x, y in pts)


# ---------- main loop ----------
dirs = sorted(d for d in os.listdir(LD) if os.path.isdir(os.path.join(LD, d)))
index_rows = []
stats = []
all_link_flags = collections.Counter()
flag3_targets = []
pathhit_all = [0, 0]
water_corr = []

for m in dirs:
    side = {}
    for s in ("left", "right"):
        base = f"{LD}/{m}/{m}_{s}"
        mp = json.load(open(base + ".map"))
        pa = json.load(open(base + ".path"))
        w_, h_, px, declen, flen = decode_mask(base + ".mask")
        assert (w_, h_) == (W, H)
        pr = json.load(open(base + ".props"))
        side[s] = dict(map=mp, path=pa, px=px, props=pr, masklen=flen)
    extras = sorted(os.path.basename(p) for p in glob.glob(f"{LD}/{m}/*.json"))
    tl = TL.get(m)
    disp = tl[2] if tl else "UNKNOWN (not in tracklist.json)"

    L = []
    w = L.append
    w(f"# {disp} (`{m}`)")
    w("")
    w(f"Source files: `game_data/Assets/JSON/LevelDefinitions/{m}/{m}_{{left,right}}.{{map,path,mask,props}}`"
      + (f", plus animation files: {', '.join('`'+e+'`' for e in extras)}" if extras else "") + ". "
      "Coordinates are per-side map pixels: origin top-left, x right (0–240), y down (0–320). See `_schema.md`.")
    w("")
    w("## Metadata")
    w("")
    w("| Field | Left | Right |")
    w("|---|---|---|")
    keys = sorted(set(side["left"]["map"]) | set(side["right"]["map"]))
    for k in keys:
        w(f"| .map `{k}` | {json.dumps(side['left']['map'].get(k, '(absent)'))} | {json.dumps(side['right']['map'].get(k, '(absent)'))} |")
    w("")
    if tl:
        w(f"tracklist.json row: `{json.dumps(tl)}` → display name **{tl[2]}**, water flag (6th field, read as \"track water state\") = **{tl[5]}**. "
          f"Fields 1, 4, 5 are 0 for every track (meaning UNKNOWN).")
    else:
        w("**Not listed in tracklist.json.**")
    mem = [f"{k} (ruleset {RULESET_FOR.get(k, '—')})" for k, v in modelists.items() if m in v]
    w("")
    w("Mode map lists containing this map: " + (", ".join(mem) if mem else "none") + ".")
    w("")

    # ---- paths ----
    w("## Paths")
    w("")
    for s in ("left", "right"):
        pa = side[s]["path"]; nodes = pa["Nodes"]; links = pa["Links"]
        send = side[s]["map"].get("BloonSendPath")
        mods = side[s]["map"].get("Modifiers") or []
        spawn = [i for i, n in enumerate(nodes) if n["Flags"] & 1]
        w(f"### {s.capitalize()} side")
        w("")
        w("| Node | Flags | Spawn? | Points | Start | End | Length | On-screen length |")
        w("|---|---|---|---|---|---|---|---|")
        for i, n in enumerate(nodes):
            P = n["Points"]
            w(f"| {i} | {n['Flags']} | {'yes' if n['Flags'] & 1 else 'no'} | {len(P)} | ({fmt(P[0][0])},{fmt(P[0][1])}) | ({fmt(P[-1][0])},{fmt(P[-1][1])}) | {fmt(plen(P))} | {fmt(onscreen(P))} |")
        w("")
        if links:
            w("Links (Start node end-point → End node start-point):")
            w("")
            w("| Start | End | Flags | Gap length | End node points |")
            w("|---|---|---|---|---|")
            for l in links:
                gap = math.dist(nodes[l["Start"]]["Points"][-1], nodes[l["End"]]["Points"][0])
                w(f"| {l['Start']} | {l['End']} | {l['Flags']} | {fmt(gap)} | {len(nodes[l['End']]['Points'])} |")
                all_link_flags[l["Flags"]] += 1
                if l["Flags"] == 3:
                    flag3_targets.append((m, s, l["End"], len(nodes[l["End"]]["Points"])))
            w("")
        # natural routes
        pat_nodes = None
        for md in mods:
            if md.get("type") == "pattern":
                pat_nodes = [[spawn[i] if i < len(spawn) else None for i in step] for step in md["pattern"]]
        if pat_nodes:
            nat = sorted({n for step in pat_nodes for n in step if n is not None})
            natnote = f"pattern modifier {json.dumps(mods)} → spawn-list indices map to nodes {pat_nodes}"
        else:
            nat = spawn[:1]
            natnote = "no pattern modifier → assumed first spawn-flagged node (UNKNOWN, see _index.md)"
        w(f"Spawn-flagged nodes: {spawn}. BloonSendPath = {send}. Natural spawn: {natnote}.")
        w("")
        w(f"| Role | Route (nodes) | Path length | Link gaps | Total | On-screen | Red time (s) = total/{fmt(RED_SPEED, 2)} | Spawn point | Exit point |")
        w("|---|---|---|---|---|---|---|---|---|")
        rinfo = []
        for role, st in [("natural", n) for n in nat] + [("sent", send)]:
            if st is None or st >= len(nodes):
                w(f"| {role} | node {st} missing | | | | | | | |")
                continue
            for seq, lseq in routes_from(st, nodes, links):
                Ln, gaps, on = route_metrics(seq, lseq, nodes)
                sp = nodes[seq[0]]["Points"][0]; ex = nodes[seq[-1]]["Points"][-1]
                w(f"| {role} | {'→'.join(map(str, seq))} | {fmt(Ln)} | {fmt(gaps)} | {fmt(Ln+gaps)} | {fmt(on)} | {fmt((Ln+gaps)/RED_SPEED,2)} | ({fmt(sp[0])},{fmt(sp[1])}) | ({fmt(ex[0])},{fmt(ex[1])}) |")
                rinfo.append((role, seq, Ln + gaps, on))
        side[s]["routes"] = rinfo
        side[s]["spawn"] = spawn
        side[s]["send"] = send
        side[s]["pattern"] = pat_nodes
        w("")
        hit, tot = sample_path_mask(nodes, side[s]["px"])
        pathhit_all[0] += hit; pathhit_all[1] += tot
        side[s]["pathhit"] = (hit, tot)
        w(f"Path/mask agreement: {hit}/{tot} on-screen samples along the node polylines (every ~2 px) land on mask pixels with bit 1 (path) set "
          f"({fmt(100*hit/max(1,tot),1)}%).")
        w("")

    # ---- symmetry ----
    w("## Symmetry (right side vs left side)")
    w("")
    for line in path_sym(side["left"]["path"], side["right"]["path"]):
        w(f"* Path {line}")
    ms = mask_sym(side["left"]["px"], side["right"]["px"])
    best = max(ms, key=ms.get)
    w("* Mask pixel agreement: " + ", ".join(f"{k} {fmt(v,1)}%" for k, v in ms.items()) + f" → best: **{best}**.")
    w("")
    side["sym"] = best, ms[best]

    # ---- mask ----
    w("## Placement / water zones (from .mask)")
    w("")
    w("Bit meanings (verified in the binary, see `placement.md`): bit0 (1) = Block Tower (non-path towers cannot overlap it), bit1 (2) = path / "
      "Path-Tower area, bit2 (4) = water, bit3 (8) = set on every painted pixel (no gameplay use found). Percentages are of the 240×320 = 76,800 px side "
      f"and ignore tower footprint size. The lossless per-pixel grid is `masks/{m}_left.png` / `masks/{m}_right.png` (palette index = raw value; made by `tools/decode_mask.py`). "
      "The placement rule and per-map placeable-centre stats are in `placement.md`.")
    w("")
    w("| Side | Raw value histogram (value: px) | Land-placeable (v=0) | Water-placeable (bit2 & !bit0) | Any water | Path (bit1) | Blocked land (bit0, no path/water) |")
    w("|---|---|---|---|---|---|---|")
    for s in ("left", "right"):
        c = cats(side[s]["px"]); side[s]["cats"] = c
        hist = ", ".join(f"{k:#x}:{v}" for k, v in c["hist"].items())
        pct = lambda v: f"{v} ({fmt(100*v/c['tot'],1)}%)"
        w(f"| {s} | {hist} | {pct(c['land'])} | {pct(c['water_ok'])} | {pct(c['water_any'])} | {pct(c['path'])} | {pct(c['blocked'])} |")
    w("")
    w("Thumbnails (1 char = 6×6 px; `=` path ≥25% of cell, `.` free land, `#` blocked land, `~` water (water towers allowed), "
      "`x` water with block bit, `?` other):")
    w("")
    for s in ("left", "right"):
        w(f"{s}:")
        w("```")
        L.extend(thumb(side[s]["px"]))
        w("```")
    w("")
    # ---- props ----
    w("## Props (visual only)")
    w("")
    for s in ("left", "right"):
        pr = side[s]["props"]
        acts = pr.get("actors") or []
        spr = sorted({a.get("sprite") for a in acts})
        anim = sum(1 for t in (pr.get("timelines") or []) if t.get("stage") is not None)
        w(f"* {s}: {len(acts)} actors (types {dict(collections.Counter(a.get('type') for a in acts))}), {anim} with timeline animation; sprites: "
          + ", ".join(f"`{x}`" for x in spr))
    w("")
    w("No props field defines placement, collision or line-of-sight. Placement blocking comes only from the mask.")
    w("")
    # ---- waypoints ----
    w("## Waypoints")
    w("")
    for s in ("left", "right"):
        for i, n in enumerate(side[s]["path"]["Nodes"]):
            w(f"{s} node {i} ({len(n['Points'])} pts, Flags {n['Flags']}):")
            w("```")
            w(pts_str(n["Points"]))
            w("```")
    open(f"{OUTD}/{m}.md", "w").write("\n".join(L) + "\n")

    # index row data
    lf = side["left"]
    water_mask = lf["cats"]["water_any"] > 0 or side["right"]["cats"]["water_any"] > 0
    water_corr.append((m, tl[5] if tl else None, lf["map"].get("HasWater"), side["right"]["map"].get("HasWater"),
                       lf["cats"]["water_any"], side["right"]["cats"]["water_any"]))
    index_rows.append(dict(m=m, disp=disp, tl=tl, side=side, extras=extras, mem=mem))

# ---------- index ----------
I = []
w = I.append
w("# Maps index: Bloons TD Battles (Steam/macOS 6.24)")
w("")
w("One row per `LevelDefinitions/<map>/` directory (" + str(len(dirs)) + " directories, two sides each). "
  "Per-map details, waypoints and mask thumbnails are in `research/maps/<map>.md`; the file formats are in `_schema.md`.")
w("")
w("## Conventions and how they were determined")
w("")
w("* **Coordinates**: each side (`_left` = player 1 / left half, `_right` = opponent / right half) has its own frame of "
  "**240 × 320 map px**, origin top-left, x to the right, y downward. Evidence: every `.mask` header is `240, 320`. Path "
  "polylines land on mask path pixels (bit 1) in **" + f"{fmt(100*pathhit_all[0]/pathhit_all[1],1)}%" + "** of on-screen samples "
  "(all maps, both sides). Path spawn/exit points lie just outside 0…240 / 0…320 (e.g. Park left starts at (208,−47)). The right "
  "side is drawn in its own frame, usually a mirror of the left (x→240−x).")
w(f"* **Path length** = Σ Euclidean polyline lengths of the nodes on the route + straight-line gaps between linked nodes. "
  f"**Red travel time** `t = L / v`, v = BaseSpeed × 9/14 × (SpeedMultiplier + 0.05) = {fmt(RED_BASE)} × "
  f"({red['SpeedMultiplier']} + 0.05) = {fmt(RED_SPEED, 2)} px/s for rounds ≤ 31 (`bloonsim/engine/bloons.py` `bloon_speed`; "
  "derivation in `bloons.md` §2). Times include the off-screen lead-in/out; the per-map files also give on-screen length.")
w("* **Natural vs sent route**: `.map BloonSendPath` = node index where *sent* bloons spawn (confirmed as a node index: Interchange 9 and "
  "Shapes 6 are node indices, Off Piste's send node 0 is not even spawn-flagged). Natural bloons spawn from \"registered spawn nodes\" "
  "(node `Flags & 1`, editor label *\"Spawn Bloons – Allows bloons to spawn from the start of this node\"*). When a `.map` has a "
  "`Modifiers: [{type: pattern}]` entry, `CPatternedPathModifier` picks natural spawn nodes. Its indices are read here as indices into the "
  "spawn-flagged node list; that is the only reading valid for Shapes, where node 1 is not a spawn node, and it is identical to the node-index reading on the other 3 maps. "
  "**Without a pattern, natural bloons are assumed to use the first spawn-flagged node** (UNKNOWN; supporting evidence: Super Monkey Lane "
  "needs a pattern `[[1,0]]` to use both of its spawn nodes).")
w("* **Water**: mask bit 2. It agrees with the `tracklist.json` water flag on every map; see the correlation table below. `.map HasWater` is usually "
  "present only on the `_left` file.")
w("* **Line-of-sight blockers**: **none defined anywhere in the level data**. `.map`, `.path`, `.mask` and `.props` have no LOS field. The props are sprites "
  "only, and a binary string search for `LineOfSight|Obstruct|Blocker|BlockSight|SightBlock` found nothing. The \"Obstacles\" column therefore "
  "reports placement-blocked land (mask bit 0 without path/water), which includes the path margins.")
w("* **Multiplayer/arena availability**: the map files contain **no availability flag**. The only map-pool data is `tracklist.json` "
  f"({len(tracks)} entries, all of which have a directory; the column is \"Listed\") and the per-mode lists in `GameModeDefinitions/Modes/*Maps.mode` (WaterMaps→Wetlands ruleset, "
  "NoWaterMaps→Drylands, ChocolateBoxMaps, SpringMeadowsMaps), `Tutorial.mode` (park) and `NewPlayerGame.mode` (patch). `Default.mode`/`ClassicRules.mode`/`Arena.mode` "
  "set no `SelectableTrackList` (Default's is `[]`). The actual ClassicRules/Arena map rotation is therefore UNKNOWN (likely server-side room data, `CRoomDataList`).")
w("")
w("## Table")
w("")
w("Lengths: left side (right side shown after `/` when it differs by > 1 px). `Nat.` = natural route(s), `Sent` = BloonSendPath route. "
  "`Land%`/`Water%` = placeable share of the side for land / water towers (left side; footprint not applied).")
w("")
w("| Internal | Display | Listed | Nat. routes | Nat. length (px) | Nat. red time (s) | Sent length (px) | Sent red time (s) | Water | Obstacles (blocked land %) | Land% | Water% | Map-specific rules | Mode lists | Symmetry R vs L |")
w("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")


def lens(side, role):
    return [r[2] for r in side["routes"] if r[0] == role]


def both(a, b, tol=1.0):
    sa = "/".join(fmt(x) for x in a)
    sb = "/".join(fmt(x) for x in b)
    if len(a) == len(b) and all(abs(x - y) <= tol for x, y in zip(a, b)):
        return sa
    return f"{sa} / {sb}"


for r in index_rows:
    m, side = r["m"], r["side"]
    lf, rt = side["left"], side["right"]
    nl, nr = lens(lf, "natural"), lens(rt, "natural")
    sl, sr = lens(lf, "sent"), lens(rt, "sent")
    tn = both([x / RED_SPEED for x in nl], [x / RED_SPEED for x in nr], 1 / RED_SPEED)
    ts = both([x / RED_SPEED for x in sl], [x / RED_SPEED for x in sr], 1 / RED_SPEED)
    c = lf["cats"]
    water = "yes" if (c["water_any"] or rt["cats"]["water_any"]) else "no"
    rules = []
    send = lf["send"]
    natset = sorted({n for r_ in lf["routes"] if r_[0] == "natural" for n in r_[1][:1]})
    if send in natset and len(natset) == 1:
        rules.append("sends share natural path")
    else:
        rules.append(f"sends on node {send}")
    if lf["pattern"]:
        rules.append(f"pattern spawn nodes {lf['pattern']}")
    if lf["path"]["Links"]:
        fl = collections.Counter(l["Flags"] for l in lf["path"]["Links"])
        rules.append("links " + ", ".join(f"{k}×{v}" for k, v in sorted(fl.items())) + (" (incl. underground/tunnel-type flag 3)" if 3 in fl else ""))
    eff = lf["map"].get("Effects")
    if eff:
        rules.append("Effects " + "/".join(eff))
    for k in ("PathPointDistanceFromEnd", "SentPathPointDistanceFromEnd"):
        if k in lf["map"]:
            rules.append(f"{k}={lf['map'][k]}")
    listed = "yes" if r["tl"] else "**no**"
    mem = ", ".join(x.split(" ")[0].replace("Maps", "") for x in r["mem"]) or "—"
    sym = side["sym"]
    w(f"| [{m}]({m}.md) | {r['disp']} | {listed} | {len(nl)} | {both(nl, nr)} | {tn} | {both(sl, sr)} | {ts} | {water} | "
      f"{fmt(100*c['blocked']/c['tot'],1)} | {fmt(100*c['land']/c['tot'],1)} | {fmt(100*c['water_ok']/c['tot'],1)} | {'; '.join(rules)} | {mem} | {sym[0]} ({fmt(sym[1],1)}%) |")
w("")
w("## Water flag correlation")
w("")
w("| Map | tracklist water | left .map HasWater | right .map HasWater | mask water px L | mask water px R | consistent? |")
w("|---|---|---|---|---|---|---|")
for (m, t, hl, hr, wl, wr) in water_corr:
    mask_w = (wl > 0) or (wr > 0)
    cons = "yes" if (t is None or t == mask_w) else "**NO**"
    w(f"| {m} | {t} | {hl} | {hr} | {wl} | {wr} | {cons} |")
w("")
notin = [d for d in dirs if d not in TL]
missing = [t for t in TL_ORDER if t not in dirs]
mode_missing = sorted({x for v in modelists.values() for x in v if x not in dirs})
w("## Data-consistency notes")
w("")
w(f"* Directories not in tracklist.json: {notin or 'none'}. tracklist entries without a directory: {missing or 'none'}.")
w(f"* Mode track lists naming non-existent maps: {mode_missing or 'none'} (WaterMaps lists `circles`; the directory is `bloon_circles`).")
w(f"* Link flag values observed: {dict(all_link_flags)}. Every node entered through a Flags=3 link is a 2-point straight segment: "
  f"{sorted(set(p for *_, p in flag3_targets))} points. This fits the editor's link option *\"Move Underground – Bloons move underground when they travel over "
  "this link\"* (tunnels/bridges in Mine, Interchange, Hydro Dam, Shapes). The other editor link option is *\"Teleport – Bloons teleport to the next node\"*. "
  "The exact bit→option mapping is UNKNOWN (hypothesis: bit1 = underground, bit0 = connect/teleport).")
w("")
w("## Open questions")
w("")
w("1. Which spawn node natural bloons use when a map has several spawn-flagged nodes and no pattern modifier (assumed: the first).")
w("2. Exact semantics of `Modifiers.pattern` (outer array = per-round steps advanced in `CPatternedPathModifier::OnRoundEnd`; inner array = "
  "nodes alternated per spawned bloon. This is inferred from the PathManager observing `CRoundSetEvent`/`CBloonSpawnedEvent`), and whether indices are "
  "spawn-list or node indices.")
w("3. Link flag bit meanings (underground vs teleport), and whether bloons traverse link gaps (counted in the lengths above) or jump across them.")
w("4. `PathPointDistanceFromEnd` / `SentPathPointDistanceFromEnd` (read in `TrackList.cpp` from `_left.map`): purpose UNKNOWN; possibly a UI "
  "progress marker or the point where bloons count as leaked.")
w("5. `Effects` (Snowfall/Rainfall) are assumed to be visual only.")
w("6. Map pool for ClassicRules/Arena matchmaking: not in local data.")
w("7. Tower footprint vs mask: how the game tests placement against the mask (centre pixel vs radius) belongs to the tower research. Placeable % here is raw pixel share.")
w("8. bit3 (value 8) of the mask: set on every non-zero pixel. It is probably the painted/alpha flag from `CMapMask::SetDataFromRGBAImage`; no gameplay meaning found.")
w("9. Mask values 0xa (path without block bit) and 0xe (water+path without block bit) appear on a few maps (Bloon Circles, Mine, Mondrian, Shapes, "
  "Inlets, Wizard's Keep, Sprinkler, Super Monkey Lane, Swan Lake). By the verified rule in `placement.md`, land towers may cover 0xa and water towers 0xe "
  "(only bit0 blocks). It is UNKNOWN whether this is intended (e.g. tunnels/bridges) or painting noise.")
open(f"{OUTD}/_index.md", "w").write("\n".join(I) + "\n")

open(STATS, "w").write(f"pathhit {pathhit_all}\nlinkflags {dict(all_link_flags)}\nflag3 {flag3_targets}\nnotin {notin}\nmissing {missing}\nmode_missing {mode_missing}\n")
print("done", len(dirs))
