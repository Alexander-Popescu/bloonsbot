"""Field reader: bloons on one map side, plus the foreground mask the tower reader uses.  [IO]

Two resolutions: candidate search at 1 px per game unit on the field crop (240x320; pixel (i, j) covers units
[j, j+1) x [i, i+1)), template confirmation at canonical resolution (2 px per unit, the art's own resolution).

1. **Background model.** The side's static art is known exactly (``assets_local/maps/<map>/<side>.png`` and its
   props layers, assets.md §4.2), so ``residual = |frame - art|`` isolates everything drawn on top. Over-bloon
   props layers (>= 4: tunnel mouths, trees) hide bloons; those pixels are excluded, as are HUD overlays on the
   field (layout) and known tower bodies.
2. **Candidates.** Residual pixels near a route (the path geometry the sim moves bloons on), whose colour is more
   bloon-like than tower-like (likelihoods built from every bloon and tower sprite of the game), grouped into
   connected blobs.
3. **Type.** Multinomial log-likelihood of the blob's colour histogram per bloon type (all its states pooled).
4. **Instances.** Masked NCC of the top types' state sprites (normal / camo / regrow / camo+regrow, Ceramic damage
   bands, MOAB-class damage stages rotated to the path heading) inside the blob; greedy peaks give one bloon each,
   with its state (camo / regrow) and a sub-unit position. A blob with no confident peak falls back to an area
   count (grouped sends overlap heavily).
5. **Route distance.** A precomputed nearest-route lookup per pixel (route start node -> distance along it).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Iterable, Sequence

import numpy as np
from scipy import ndimage

from bloonsim.screen.art import Art, SpriteArt, default_art
from bloonsim.screen.imaging import crop, gray, resize
from bloonsim.screen.templates import Correlator, ncc_at, ncc_local, peaks

GAME_BLOONS = ("Red", "Blue", "Green", "Yellow", "Pink", "Black", "White", "Lead", "Zebra", "Rainbow", "Ceramic",
               "MOAB", "BFB", "ZOMG")
QBITS = 4  # colour quantisation: 16 levels per channel
NQ = 1 << QBITS
NBINS = NQ ** 3


def quantize(rgb: np.ndarray) -> np.ndarray:
    q = (rgb >> (8 - QBITS)).astype(np.int32)
    return (q[..., 0] << (2 * QBITS)) | (q[..., 1] << QBITS) | q[..., 2]


def sprite_resampled(sp: SpriteArt, f: float, angle_deg: float = 0.0) -> tuple[np.ndarray, np.ndarray, tuple[float, float]]:
    """Sprite resampled by ``f`` (premultiplied) and optionally rotated clockwise about its origin:
    (rgb uint8, alpha float 0..1, origin px)."""
    from PIL import Image

    rgba = sp.rgba
    ox, oy = sp.origin
    if abs(angle_deg) > 1e-6:
        # pad so that the origin is the centre, then rotate about the centre (PIL: counter-clockwise positive)
        h, w = rgba.shape[:2]
        half_w = int(math.ceil(max(ox, w - ox))) + 1
        half_h = int(math.ceil(max(oy, h - oy))) + 1
        r = int(math.ceil(math.hypot(half_w, half_h)))
        big = np.zeros((2 * r, 2 * r, 4), np.uint8)
        x0, y0 = int(round(r - ox)), int(round(r - oy))
        big[y0:y0 + h, x0:x0 + w] = rgba
        rgba = np.asarray(Image.fromarray(big).rotate(-angle_deg, resample=Image.BILINEAR))
        ox, oy = float(r), float(r)
    a = rgba[..., 3:4].astype(np.float32) / 255.0
    pm = np.concatenate([rgba[..., :3].astype(np.float32) * a, a * 255.0], axis=2)
    w, h = max(1, int(round(pm.shape[1] * f))), max(1, int(round(pm.shape[0] * f)))
    rr = resize(pm, (w, h), "box" if f <= 1 else "bilinear") if (w, h) != (pm.shape[1], pm.shape[0]) else pm
    al = np.clip(rr[..., 3] / 255.0, 0.0, 1.0)
    rgb = np.where(al[..., None] > 1e-3, rr[..., :3] / np.maximum(al[..., None], 1e-3), 0.0)
    return (np.clip(rgb, 0, 255).astype(np.uint8), al.astype(np.float32),
            (ox * w / pm.shape[1], oy * h / pm.shape[0]))


def _rotate_small(rgb: np.ndarray, al: np.ndarray, origin: tuple[float, float],
                  angle_deg: float) -> tuple[np.ndarray, np.ndarray, tuple[float, float]]:
    """Rotate an already resampled sprite clockwise about its origin (premultiplied, bilinear)."""
    from PIL import Image

    h, w = al.shape
    ox, oy = origin
    r = int(math.ceil(math.hypot(max(ox, w - ox), max(oy, h - oy)))) + 2
    big = np.zeros((2 * r, 2 * r, 4), np.float32)
    x0, y0 = int(round(r - ox)), int(round(r - oy))
    big[y0:y0 + h, x0:x0 + w, :3] = rgb.astype(np.float32) * al[..., None]
    big[y0:y0 + h, x0:x0 + w, 3] = al * 255.0
    chans = [np.asarray(Image.fromarray(big[..., c], mode="F").rotate(-angle_deg, resample=Image.BILINEAR))
             for c in range(4)]
    rot = np.stack(chans, axis=2)
    a2 = np.clip(rot[..., 3] / 255.0, 0, 1)
    rgb2 = np.where(a2[..., None] > 1e-3, rot[..., :3] / np.maximum(a2[..., None], 1e-3), 0)
    # PIL rotates about the image centre (r, r); the origin sits within half a px of it
    c = float(r)
    px, py = x0 + ox - c, y0 + oy - c
    t = math.radians(angle_deg)
    nx = c + px * math.cos(t) - py * math.sin(t)
    ny = c + px * math.sin(t) + py * math.cos(t)
    return np.clip(rgb2, 0, 255).astype(np.uint8), a2.astype(np.float32), (nx, ny)


def _hist(rgb: np.ndarray, weight: np.ndarray) -> np.ndarray:
    return np.bincount(quantize(rgb).ravel(), weights=weight.ravel(), minlength=NBINS).astype(np.float64)


def _smooth(h: np.ndarray, sigma: float = 0.8) -> np.ndarray:
    return ndimage.gaussian_filter(h.reshape(NQ, NQ, NQ), sigma, mode="nearest").ravel()


@dataclass(frozen=True, slots=True)
class BloonState:
    type_name: str
    state: str  # normal / camo / regrow / camo_regrow (+ damage suffix)
    camo: bool
    regrow: bool
    lum: np.ndarray  # canonical-res luma template
    mask: np.ndarray  # bool
    origin: tuple[float, float]  # canonical px of the bloon position in the template
    area_u: float  # opaque px at 1 px/unit


class BloonModel:
    """Everything the bloon detector knows about bloon art (built once from assets_local)."""

    def __init__(self, art: Art | None = None, types: Sequence[str] | None = None) -> None:
        self.art = art = art or default_art()
        self.types = [t for t in (types or GAME_BLOONS) if art.bloon_states(t)]
        self.sprites: dict[str, list[tuple[str, SpriteArt]]] = {}
        self.rotates: dict[str, bool] = {}
        self.scale: dict[str, float] = {}
        type_h = []
        bloon_mix = np.zeros(NBINS)
        areas = []
        self.type_area: dict[str, float] = {}
        for t in self.types:
            st = list(art.bloon_states(t).items())
            self.sprites[t] = st
            self.rotates[t] = bool(art.bloon_info(t).get("rotate_to_path_direction"))
            self.scale[t] = art.bloon_scale(t)
            ht = np.zeros(NBINS)
            ta = []
            for _key, sp in st:
                rgb, al, _o = sprite_resampled(sp, 0.5 * self.scale[t])
                w = (al > 0.6).astype(np.float64)
                if w.sum() < 4:
                    continue
                h = _hist(rgb, w)
                ht += h / h.sum()
                ta.append(float((al > 0.5).sum()))
            ht = _smooth(ht) + 1e-4
            ht /= ht.sum()
            type_h.append(np.log(ht))
            bloon_mix += ht
            self.type_area[t] = float(np.median(ta)) if ta else 100.0
            areas.extend(ta)
        self.type_logp = np.stack(type_h).astype(np.float32)
        other = np.zeros(NBINS)
        for tt in art.tower_types():
            seen = set()
            for scene in art.tower_states(tt).values():
                if scene in seen:
                    continue
                seen.add(scene)
                sp = art.tower_scene(scene)
                if sp is None:
                    continue
                rgb, al, _o = sprite_resampled(sp, 0.5)
                hh = _hist(rgb, (al > 0.6).astype(np.float64))
                if hh.sum() > 0:
                    other += hh / hh.sum()
        bloon_mix = bloon_mix / max(bloon_mix.sum(), 1e-9)
        other = _smooth(other) + 1e-9
        other = other / other.sum()
        u = 1.0 / NBINS
        self.log_lr = (np.log(bloon_mix * 0.9 + u * 0.1) - np.log(other * 0.9 + u * 0.1)).astype(np.float32)
        self.min_area_u = float(min(areas)) if areas else 100.0
        self._tpl: dict[tuple, list[BloonState]] = {}
        self._base: dict[tuple, tuple[np.ndarray, np.ndarray, tuple[float, float]]] = {}

    def rank_types(self, bins: np.ndarray) -> list[tuple[str, float]]:
        counts = np.bincount(bins, minlength=NBINS).astype(np.float32)
        nz = np.nonzero(counts)[0]
        ll = (self.type_logp[:, nz] @ counts[nz]) / max(1.0, float(counts.sum()))
        order = np.argsort(-ll)
        return [(self.types[i], float(ll[i])) for i in order]

    def templates(self, type_name: str, heading_deg: float = 0.0, res: int = 2) -> list[BloonState]:
        """State templates at ``res`` px per unit (2 = canonical); rotating types are rotated to ``heading_deg``
        (clockwise from up, 10-degree buckets)."""
        a = int(round(heading_deg / 10.0)) * 10 % 360 if self.rotates.get(type_name) else 0
        key = (type_name, a, res)
        hit = self._tpl.get(key)
        if hit is not None:
            return hit
        out = []
        masks: dict[bytes, np.ndarray] = {}
        for k, sp in self.sprites.get(type_name, ()):
            bkey = (type_name, k, res)
            base = self._base.get(bkey)
            if base is None:
                base = sprite_resampled(sp, self.scale[type_name] * res / 2.0, 0.0)
                self._base[bkey] = base
            rgb, al, o = _rotate_small(*base, float(a)) if a else base
            m = al > 0.5
            if m.sum() < 6:
                continue
            ys, xs = np.nonzero(m)
            y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
            lum = gray(rgb)[y0:y1, x0:x1].astype(np.float32)
            mk = m[y0:y1, x0:x1]
            mk = masks.setdefault(mk.tobytes() + bytes(str(mk.shape), "ascii"), mk)  # shared masks: shared sums
            out.append(BloonState(type_name, k, k.startswith("camo"), "regrow" in k, lum, mk,
                                  (o[0] - x0, o[1] - y0), float(m.sum()) / (res * res)))
        self._tpl[key] = out
        return out

    def detectors(self, type_name: str, heading_deg: float = 0.0, res: int = 1) -> list[BloonState]:
        """The few templates used to *find* bloons of a type: one per silhouette (plain / regrow), the undamaged
        plain state; the exact state is decided afterwards at canonical resolution."""
        out: dict[bool, BloonState] = {}
        for st in self.templates(type_name, heading_deg, res):  # art order: undamaged first, plain before camo
            if st.regrow not in out and not st.camo:
                out[st.regrow] = st
        return list(out.values())


_MODEL: BloonModel | None = None


def default_bloon_model() -> BloonModel:
    global _MODEL
    if _MODEL is None:
        _MODEL = BloonModel()
    return _MODEL


@dataclass(frozen=True, slots=True)
class RouteLookup:
    """Nearest visible point of each route for every field pixel centre: distance along it and off it."""

    starts: tuple[int, ...]
    along: np.ndarray  # (R, H, W) float32
    off: np.ndarray  # (R, H, W) float32
    lengths: tuple[float, ...]
    routes: dict = field(default_factory=dict, compare=False)

    def project(self, x: float, y: float) -> dict[int, tuple[float, float]]:
        j = int(min(max(x, 0), self.along.shape[2] - 1))
        i = int(min(max(y, 0), self.along.shape[1] - 1))
        return {s: (float(self.along[k, i, j]), float(self.off[k, i, j])) for k, s in enumerate(self.starts)}

    def heading_deg(self, route: int, distance: float) -> float:
        """Direction of travel, degrees clockwise from up (the sprite convention, assets.md §2.3)."""
        r = self.routes.get(route)
        if r is None:
            return 0.0
        ang = r.heading_at(distance)  # radians, atan2(dy, dx) in y-down space
        return (math.degrees(ang) + 90.0) % 360.0


def build_route_lookup(routes: dict, w: int = 240, h: int = 320, step: float = 0.5) -> RouteLookup:
    from scipy.spatial import cKDTree

    gy, gx = np.mgrid[0:h, 0:w].astype(np.float32) + 0.5
    pts = np.stack([gx.ravel(), gy.ravel()], axis=1)
    starts = tuple(sorted(routes))
    along = np.zeros((len(starts), h, w), np.float32)
    off = np.zeros((len(starts), h, w), np.float32)
    lengths = []
    for k, s in enumerate(starts):
        r = routes[s]
        n = max(2, int(float(r.length) / step) + 1)
        ds = np.linspace(0.0, float(r.length), n, dtype=np.float32)
        xs, ys = r.positions_at(ds)
        keep = ~r.underground_mask(ds)  # underground stretches are invisible: never project onto them
        if not keep.any():
            keep[:] = True
        tree = cKDTree(np.stack([xs[keep], ys[keep]], axis=1))
        dist, idx = tree.query(pts)
        along[k] = ds[keep][idx].reshape(h, w)
        off[k] = dist.reshape(h, w)
        lengths.append(float(r.length))
    return RouteLookup(starts, along, off, tuple(lengths), dict(routes))


@dataclass(frozen=True, slots=True)
class BloonDetection:
    type_name: str
    camo: bool
    regrow: bool
    state: str
    x: float  # side-local units
    y: float
    score: float  # template NCC (or colour log-likelihood per px for area fallbacks, negative)
    routes: dict  # start node -> (distance along, distance off) at (x, y)
    route: int  # nearest route start node (-1: none)
    distance: float  # along ``route``
    from_area: bool = False  # True: a member of an unresolved overlapping group (position along the blob)


@dataclass
class SideModel:
    """Static knowledge of one map side for the field reader."""

    map_name: str
    side: str
    background: np.ndarray  # (320, 240, 3) float32 at 1 px/unit: art incl. all props layers
    occluded: np.ndarray  # bool: drawn over bloons (props layers >= 4)
    corridor: np.ndarray  # bool: within ``corridor_units`` of a visible route point
    path_mask: np.ndarray  # bool: mask PATH bit
    lookup: RouteLookup
    extra_occluders: np.ndarray | None = None  # bool: HUD overlays on the field (layout)

    @classmethod
    def build(cls, gd, art: Art, map_name: str, side: str, *, corridor_units: float = 16.0,
              occluder_rects: Iterable[tuple[float, float, float, float]] = ()) -> "SideModel":
        from bloonsim.constants import MASK_PATH
        from bloonsim.engine.paths import side_routes
        from bloonsim.unknowns import UnknownsConfig

        layers = art.map_layers(map_name, side)
        base = art.map_side(map_name, side)
        if base is None:
            raise FileNotFoundError(f"no art for {map_name}/{side}")
        bg = base.astype(np.float32)
        occ_full = np.zeros(base.shape[:2], np.float32)
        if layers:
            canvas = np.zeros(base.shape, np.float32)
            for v in sorted(layers):
                L = layers[v].astype(np.float32)
                a = L[..., 3:4] / 255.0
                canvas = canvas * (1 - a) + L[..., :3] * a
                if v >= 4:
                    occ_full = np.maximum(occ_full, L[..., 3] / 255.0)
            bg = canvas
        bg_u = resize(bg, (240, 320), "box")
        occ = resize(occ_full, (240, 320), "box") > 0.5
        routes = side_routes(gd, map_name, side, UnknownsConfig().link_flag_underground_bit)
        lookup = build_route_lookup(routes)
        corridor = lookup.off.min(axis=0) <= corridor_units
        mask = gd.map(map_name).sides[side].mask
        path_mask = (np.asarray(mask.px)[:320, :240] & MASK_PATH) > 0
        extra = None
        rects = list(occluder_rects)
        if rects:
            extra = np.zeros((320, 240), bool)
            for x, y, w, h in rects:  # units
                extra[max(0, int(y)):int(np.ceil(y + h)), max(0, int(x)):int(np.ceil(x + w))] = True
        return cls(map_name, side, bg_u.astype(np.float32), occ, corridor, path_mask, lookup, extra)


@dataclass
class FieldReader:
    model: SideModel
    bloons: BloonModel = field(default_factory=default_bloon_model)
    residual_threshold: float = 40.0  # max channel |frame - art|
    lr_threshold: float = -1.5  # colour log-likelihood ratio bloon vs tower (lenient: greys are shared)
    min_blob: float = 0.2  # x smallest bloon area
    ncc_threshold: float = 0.5  # detection (1 px/unit)
    refine_threshold: float = 0.55  # best state at canonical resolution
    max_types: int = 3
    type_margin: float = 1.5  # log-likelihood per px behind the best type still tried
    last_residual: np.ndarray | None = None
    #: "pursuit" (colour-template pursuit along the routes, ``readers/pursuit.py``; default) or "ncc" (the earlier
    #: grey-NCC + colour-histogram detector below, kept for comparison)
    method: str = "pursuit"
    _pursuit: object = None

    def residual(self, crop_u: np.ndarray) -> np.ndarray:
        """Foreground mask of a 1 px/unit field crop (320, 240, 3)."""
        d = np.abs(crop_u.astype(np.float32) - self.model.background).max(axis=2)
        fg = d > self.residual_threshold
        self.last_residual = fg
        return fg

    def candidates(self, crop_u: np.ndarray, exclude: np.ndarray | None = None,
                   fg: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
        m = self.model
        fg = self.residual(crop_u) if fg is None else fg
        bins = quantize(crop_u)
        cand = fg & m.corridor & ~m.occluded & (self.bloons.log_lr[bins] > self.lr_threshold)
        if m.extra_occluders is not None:
            cand &= ~m.extra_occluders
        if exclude is not None:
            cand &= ~exclude
        cand = ndimage.binary_opening(cand, structure=np.ones((2, 2), bool))
        return cand, bins

    def detect_bloons(self, crop_u: np.ndarray, canon_field: np.ndarray, *, exclude: np.ndarray | None = None,
                      fg: np.ndarray | None = None, allow_regrow: bool = True,
                      avoid: np.ndarray | None = None) -> list[BloonDetection]:
        """``crop_u``: (320, 240, 3) 1 px/unit; ``canon_field``: (640, 480, 3) canonical crop of the same field.

        Detection runs once per candidate type over the whole field at 1 px/unit (one FFT correlator per side);
        each peak is then refined at canonical resolution against every state of its type. ``allow_regrow=False``
        (no regrow bloon can exist yet: early rounds) skips the regrow silhouettes."""
        if self.method == "pursuit":
            if self._pursuit is None:
                from bloonsim.screen.readers.pursuit import PursuitDetector

                self._pursuit = PursuitDetector(self.model)
            return self._pursuit.detect(crop_u, exclude=exclude, allow_regrow=allow_regrow, avoid=avoid)
        bm = self.bloons
        cand, bins = self.candidates(crop_u, exclude, fg)
        lab, n = ndimage.label(cand, structure=np.ones((3, 3), bool))
        if n == 0:
            return []
        min_area = self.min_blob * bm.min_area_u
        blobs: dict[int, tuple[np.ndarray, np.ndarray]] = {}
        allowed: dict[int, set[str]] = {}
        best_type: dict[int, tuple[str, float]] = {}
        for k, sl in enumerate(ndimage.find_objects(lab), start=1):
            if sl is None:
                continue
            sub = lab[sl] == k
            if sub.sum() < min_area:
                lab[sl][sub] = 0
                continue
            ys, xs = np.nonzero(sub)
            ys, xs = ys + sl[0].start, xs + sl[1].start
            bb = bins[ys, xs]
            ranks = bm.rank_types(bb)
            top = [ranks[0]] + [r for r in ranks[1:self.max_types] if r[1] >= ranks[0][1] - self.type_margin]
            # plus every type that is the per-pixel favourite over a good part of one bloon (mixed groups)
            votes = np.bincount(np.argmax(bm.type_logp[:, bb], axis=0), minlength=len(bm.types))
            extra = {bm.types[i] for i in np.nonzero(votes)[0]
                     if votes[i] >= 0.3 * bm.type_area.get(bm.types[i], 100.0)}
            blobs[k] = (xs, ys)
            # a blob smaller than a good part of one bloon of a type cannot be that type (MOAB-class colours
            # overlap the small bloons')
            big_enough = {t for t in bm.types if len(xs) >= 0.3 * bm.type_area.get(t, 100.0)}
            allowed[k] = ({t for t, _ in top} | extra) & big_enough or {ranks[0][0]}
            best_type[k] = ranks[0]
        if not blobs:
            return []
        lab_d = ndimage.grey_dilation(lab, size=(5, 5))  # centre may sit just off the candidate pixels
        g_u = gray(crop_u)
        canon_g = gray(canon_field)
        hits: list[tuple[float, float, float, BloonState, int]] = []  # score, x, y (units), state, blob
        static_types = sorted({t for s in allowed.values() for t in s if not bm.rotates.get(t)})
        full: Correlator | None = None
        H, W = g_u.shape
        for t in static_types:
            ds = [d for d in bm.detectors(t, 0.0, 1) if allow_regrow or not d.regrow]
            if not ds:
                continue
            mh = max(d.lum.shape[0] for d in ds)
            mw = max(d.lum.shape[1] for d in ds)
            # correlate only around the blobs that may hold this type
            ks = [k for k, s in allowed.items() if t in s]
            x0 = max(0, min(int(blobs[k][0].min()) for k in ks) - mw)
            y0 = max(0, min(int(blobs[k][1].min()) for k in ks) - mh)
            x1 = min(W, max(int(blobs[k][0].max()) for k in ks) + mw + 1)
            y1 = min(H, max(int(blobs[k][1].max()) for k in ks) + mh + 1)
            if (x1 - x0) * (y1 - y0) > 0.4 * H * W:
                if full is None:
                    full = Correlator(g_u, (48, 48), cache=True, single=True)  # fixed size: spectra reused
                cor, ox, oy = full, 0, 0
            else:
                if y1 - y0 < mh or x1 - x0 < mw:
                    continue
                cor, ox, oy = Correlator(g_u[y0:y1, x0:x1], (mh, mw), pow2=True, single=True), x0, y0
            for st in ds:
                self._peaks_into(hits, cor.ncc(st.lum, st.mask), st, ox, oy, lab_d, allowed, canon_g, t, 0.0)
        for k, s in allowed.items():  # MOAB-class: per blob, rotated to the path heading
            rot = [t for t in s if bm.rotates.get(t)]
            if not rot:
                continue
            xs, ys = blobs[k]
            cx, cy = float(xs.mean()) + 0.5, float(ys.mean()) + 0.5
            routes = self.model.lookup.project(cx, cy)
            r0 = min(routes, key=lambda q: routes[q][1]) if routes else -1
            heading = self.model.lookup.heading_deg(r0, routes[r0][0]) if r0 >= 0 else 0.0
            for t in rot:
                for a in (heading, heading + 20.0, heading - 20.0):
                    ds = bm.detectors(t, a, 1)
                    mh = max(d.lum.shape[0] for d in ds)
                    mw = max(d.lum.shape[1] for d in ds)
                    x0, y0 = int(xs.min()) - mw // 2 - 2, int(ys.min()) - mh // 2 - 2
                    x1, y1 = int(xs.max()) + mw // 2 + 3, int(ys.max()) + mh // 2 + 3
                    region = crop(g_u, (x0, y0, x1 - x0, y1 - y0))
                    if region.shape[0] < mh or region.shape[1] < mw:
                        continue
                    cor = Correlator(region, (mh, mw), pow2=True)
                    for st in ds:
                        self._peaks_into(hits, cor.ncc(st.lum, st.mask), st, x0, y0, lab_d, {k: {t}}, canon_g, t, a)
        hits.sort(key=lambda h: -h[0])
        taken: list[tuple[float, float, float, BloonState, int]] = []
        for h in hits:
            _v, ux, uy, st, _k = h
            rad = 0.22 * min(st.lum.shape) / 2.0 + 1.0  # canonical template px -> units
            if all((ux - o[1]) ** 2 + (uy - o[2]) ** 2 > (rad + 0.22 * min(o[3].lum.shape) / 2.0) ** 2
                   for o in taken):
                taken.append(h)
        out = [self._located(st.type_name, st, ux, uy, v) for v, ux, uy, st, _k in taken]
        by_blob: dict[int, list] = {}
        for h in taken:
            by_blob.setdefault(h[4], []).append(h)
        for k, (xs, ys) in blobs.items():
            if avoid is not None and avoid[ys, xs].any():
                continue  # touches a tower body: no guessing from area there
            hs = by_blob.get(k)
            if not hs:  # no confident instance: colour type + area count
                out.extend(self._area_fallback(xs, ys, best_type[k]))
                continue
            # grouped sends overlap: pixels no instance explains become extra members of the main type
            covered = np.zeros(len(xs), bool)
            for _v, ux, uy, st, _k in hs:
                r = 0.5 * math.sqrt(st.area_u / math.pi) * 1.15 + 1.0
                covered |= (xs + 0.5 - ux) ** 2 + (ys + 0.5 - uy) ** 2 <= r * r
            t_main = max(set(h[3].type_name for h in hs), key=lambda tn: sum(h[3].type_name == tn for h in hs))
            area_t = bm.type_area.get(t_main, 100.0)
            rest = ~covered
            n_extra = int(rest.sum() // (0.6 * area_t))
            if n_extra > 0:
                out.extend(self._area_fallback(xs[rest], ys[rest], (t_main, 0.0), n_extra))
        return out

    def _peaks_into(self, hits: list, sc: np.ndarray, st: BloonState, ox: int, oy: int, lab_d: np.ndarray,
                    allowed: dict[int, set[str]], canon_g: np.ndarray, type_name: str, angle: float) -> None:
        if sc.size == 0:
            return
        md = max(2, int(min(st.lum.shape) * 0.3))
        states = self.bloons.templates(type_name, angle, 2)
        for px, py, v in peaks(sc, self.ncc_threshold, md):
            ux, uy = ox + px + st.origin[0], oy + py + st.origin[1]  # units (1 px/unit)
            ix, iy = int(ux), int(uy)
            if not (0 <= iy < lab_d.shape[0] and 0 <= ix < lab_d.shape[1]):
                continue
            k = int(lab_d[iy, ix])
            if k == 0 or type_name not in allowed.get(k, ()):
                continue
            # refine at canonical resolution: position with the plain state (+-1 px), then every state there
            cxp, cyp = ux * 2.0, uy * 2.0
            same = [s2 for s2 in states if s2.regrow == st.regrow]
            if not same:
                continue
            s0 = same[0]
            tx, ty, bv = ncc_local(canon_g, s0.lum, s0.mask, int(round(cxp - s0.origin[0])),
                                   int(round(cyp - s0.origin[1])), 1)
            bx, by = tx + s0.origin[0], ty + s0.origin[1]
            bst = s0
            for s2 in same[1:]:
                v2 = ncc_at(canon_g, s2.lum, s2.mask, int(round(bx - s2.origin[0])), int(round(by - s2.origin[1])))
                if v2 > bv:
                    bv, bst = v2, s2
            if bv < self.refine_threshold:
                continue
            hits.append((float(v), bx / 2.0, by / 2.0, bst, k))

    def _area_fallback(self, xs: np.ndarray, ys: np.ndarray, best: tuple[str, float],
                       count: int | None = None) -> list[BloonDetection]:
        t, ll = best
        bm = self.bloons
        cx, cy = float(xs.mean()) + 0.5, float(ys.mean()) + 0.5
        if count is None:
            if len(xs) < 0.45 * bm.type_area.get(t, 100.0):
                return []  # too small for this type: a fragment, a projectile, a pop
            count = max(1, int(round(len(xs) / max(bm.type_area.get(t, 100.0), 1.0) + 0.15)))
        lk = self.model.lookup
        routes = lk.project(cx, cy)
        r0 = min(routes, key=lambda s: routes[s][1]) if routes else -1
        if r0 < 0 or count == 1:
            return [self._located(t, None, cx, cy, ll, True)]
        kk = lk.starts.index(r0)
        d = np.sort(lk.along[kk, ys, xs])
        out = []
        for dq in np.quantile(d, (np.arange(count) + 0.5) / count):
            x, y = lk.routes[r0].position_at(float(dq)) if r0 in lk.routes else (cx, cy)
            out.append(self._located(t, None, float(x), float(y), ll, True))
        return out

    def _located(self, type_name: str, st: BloonState | None, x: float, y: float, score: float,
                 from_area: bool = False) -> BloonDetection:
        routes = self.model.lookup.project(x, y)
        r = min(routes, key=lambda s: routes[s][1]) if routes else -1
        return BloonDetection(type_name, bool(st and st.camo), bool(st and st.regrow), st.state if st else "normal",
                              x, y, score, routes, r, routes[r][0] if r >= 0 else 0.0, from_area)

def field_crop_canon(canon: np.ndarray, origin: tuple[float, float]) -> np.ndarray:
    ox, oy = int(round(origin[0])), int(round(origin[1]))
    return crop(canon, (ox, oy, 480, 640))


def field_crop_unit(canon_field: np.ndarray) -> np.ndarray:
    """A 480x640 canonical field crop -> 240x320 at 1 px/unit (box filter)."""
    return resize(canon_field, (240, 320), "box")
