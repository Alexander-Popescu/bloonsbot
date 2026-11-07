"""Tower reader: find towers on a field and name them (type + the set of upgrade tiers their sprite allows).  [IO]

Towers turn to face their target, so identification is rotation invariant first and orientation-aware second:

1. **Candidates.** Residual blobs (``FieldReader.residual``) that are not bloon pixels, at least a fraction of the
   smallest tower body. With a tracker (``TowerTracker``) only *persistent* blobs count, which also drops
   projectiles and pops.
2. **Ring signature.** For each candidate centre (+-3 units around the blob centroid): per ring (0-3, 3-6, ... 20
   units) a coarse colour histogram of the foreground pixels. Compared (Hellinger) with the same signature of every
   tower sprite state of the game (``TowerSprites`` scenes at 2 px/unit, alpha > 0.5). Rotation does not change it.
3. **Orientation check.** The best few states are matched by masked NCC at canonical resolution, rotated in 15-degree
   steps about the tower origin; the best (state, angle, centre) wins.

A sprite state stands for every upgrade pair that uses it (``TowerSpriteUpgradeDefinitions``: e.g. Dart Monkey
"10", "11" and "01" share ``DartMonkeyGreenBandana``), so the reader reports ``combos``; the estimator picks the
tiers that agree with what it already knows.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Iterable, Sequence

import numpy as np
from scipy import ndimage

from bloonsim.screen.art import Art, default_art
from bloonsim.screen.imaging import crop, gray
from bloonsim.screen.readers.field import _rotate_small, sprite_resampled
from bloonsim.screen.templates import Correlator, ncc_local

RING_EDGES = (0.0, 3.0, 6.0, 9.0, 12.0, 16.0, 20.0, 25.0)
CBITS = 2  # colour bins per channel for signatures (4x4x4)
NC = 1 << (3 * CBITS)


def _cbins(rgb: np.ndarray) -> np.ndarray:
    q = (rgb >> (8 - CBITS)).astype(np.int32)
    return (q[..., 0] << (2 * CBITS)) | (q[..., 1] << CBITS) | q[..., 2]


def ring_signature(bins: np.ndarray, weight: np.ndarray, cx: float, cy: float) -> np.ndarray:
    """(rings, NC) histogram, each ring normalised to sum 1 (zeros when empty), plus coverage in the last column.

    ``bins``/``weight`` are images at 1 px/unit; (cx, cy) the centre in units."""
    R = RING_EDGES[-1]
    h, w = weight.shape
    x0, x1 = max(0, int(cx - R)), min(w, int(cx + R) + 1)
    y0, y1 = max(0, int(cy - R)), min(h, int(cy + R) + 1)
    yy, xx = np.mgrid[y0:y1, x0:x1]
    d = np.hypot(xx + 0.5 - cx, yy + 0.5 - cy)
    ring = np.searchsorted(RING_EDGES, d, side="right") - 1
    wt = weight[y0:y1, x0:x1]
    ok = (ring >= 0) & (ring < len(RING_EDGES) - 1)
    nr = len(RING_EDGES) - 1
    idx = ring[ok] * NC + bins[y0:y1, x0:x1][ok]
    hist = np.bincount(idx, weights=wt[ok], minlength=nr * NC).reshape(nr, NC)
    area = np.bincount(ring[ok], minlength=nr).astype(np.float64)
    tot = hist.sum(axis=1)
    out = np.zeros((nr, NC + 1))
    nz = tot > 1e-9
    out[nz, :NC] = hist[nz] / tot[nz, None]
    out[:, NC] = tot / np.maximum(area, 1.0)  # coverage
    return out


def signature_distance(a: np.ndarray, b: np.ndarray) -> np.ndarray | float:
    """Coverage-weighted Hellinger distance over rings + coverage mismatch. ``b`` may be a stack (S, rings, NC+1);
    the result is then one distance per state."""
    ca, cb = a[:, -1], b[..., -1]
    w = np.minimum(ca, cb)
    hell = 1.0 - np.sqrt(a[:, :-1] * b[..., :-1]).sum(axis=-1)
    d = (w * hell).sum(axis=-1) / np.maximum(w.sum(axis=-1), 1e-6) + 0.7 * np.abs(ca - cb).mean(axis=-1)
    return d if np.ndim(d) else float(d)


@dataclass(frozen=True, slots=True)
class TowerArtState:
    type_name: str
    scene: str
    combos: tuple[tuple[int, int], ...]  # (p1, p2) pairs drawn with this scene
    sig: np.ndarray  # ring signature at angle 0 (rotation invariant anyway)
    rgb_c: np.ndarray  # canonical-res sprite (uint8 rgb)
    alpha_c: np.ndarray
    origin_c: tuple[float, float]
    area_u: float
    radius_u: float  # 90 % of the opaque pixels lie within this radius of the origin
    rmax_c: float  # farthest opaque pixel from the origin, canonical px (any rotation fits in 2 * rmax_c)


class TowerModel:
    def __init__(self, art: Art | None = None, types: Sequence[str] | None = None) -> None:
        self.art = art = art or default_art()
        if types is None:
            types = [t for t in art.tower_types() if not _non_player(t)]
        self.states: list[TowerArtState] = []
        for t in types:
            by_scene: dict[str, list[tuple[int, int]]] = {}
            for key, scene in art.tower_states(t).items():
                if len(key) == 2 and key.isdigit():
                    by_scene.setdefault(scene, []).append((int(key[0]), int(key[1])))
            for scene, combos in by_scene.items():
                sp = art.tower_scene(scene)
                if sp is None:
                    continue
                rgb_u, al_u, o_u = sprite_resampled(sp, 0.5)
                m = al_u > 0.5
                if m.sum() < 20:
                    continue
                sig = ring_signature(_cbins(rgb_u), m.astype(np.float64), o_u[0], o_u[1])
                ys, xs = np.nonzero(m)
                rr = np.hypot(xs + 0.5 - o_u[0], ys + 0.5 - o_u[1])
                rgb_c, al_c, o_c = sprite_resampled(sp, 1.0)
                yc, xc = np.nonzero(al_c > 0.5)
                rmax = float(np.hypot(xc + 0.5 - o_c[0], yc + 0.5 - o_c[1]).max())
                self.states.append(TowerArtState(t, scene, tuple(sorted(combos)), sig, rgb_c, al_c, o_c,
                                                 float(m.sum()), float(np.quantile(rr, 0.9)), rmax))
        self.min_area_u = min((s.area_u for s in self.states), default=100.0)
        self.sig_stack = np.stack([s.sig for s in self.states]) if self.states else np.zeros((0, 1, 1))
        self.radius_by_scene = {s.scene: s.radius_u for s in self.states}
        self.index_of_scene = {(s.type_name, s.scene): i for i, s in enumerate(self.states)}
        self._rot: dict[tuple[int, int], tuple[np.ndarray, np.ndarray, tuple[float, float]]] = {}

    def rotated(self, i: int, angle: int) -> tuple[np.ndarray, np.ndarray, tuple[float, float]]:
        """(luma, mask, origin) of state ``i`` rotated clockwise by ``angle`` degrees, canonical res, trimmed."""
        key = (i, angle)
        hit = self._rot.get(key)
        if hit is None:
            s = self.states[i]
            rgb, al, o = (s.rgb_c, s.alpha_c, s.origin_c) if angle == 0 else \
                _rotate_small(s.rgb_c, s.alpha_c, s.origin_c, float(angle))
            m = al > 0.85  # semi-transparent parts (shadows, glows) blend with the ground: leave them out
            ys, xs = np.nonzero(m)
            y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
            hit = (gray(rgb)[y0:y1, x0:x1].astype(np.float32), m[y0:y1, x0:x1], (o[0] - x0, o[1] - y0))
            if len(self._rot) > 20000:
                self._rot.clear()
            self._rot[key] = hit
        return hit


def _non_player(t: str) -> bool:
    """Aircraft and helper "towers" that move or are not placed by the player."""
    return any(k in t for k in ("Plane", "Aircraft", "Sentry", "TestTower", "Power", "Pineapple", "Spikes",
                                "Farmer", "Bloontrap", "BloonTrap"))


_MODEL: TowerModel | None = None


def default_tower_model() -> TowerModel:
    global _MODEL
    if _MODEL is None:
        _MODEL = TowerModel()
    return _MODEL


@dataclass(frozen=True, slots=True)
class TowerDetection:
    type_name: str
    combos: tuple[tuple[int, int], ...]
    scene: str
    x: float  # side-local units
    y: float
    angle: float  # degrees clockwise from up
    score: float  # orientation NCC (higher is better)
    sig_dist: float
    alternatives: tuple[tuple[str, str, float], ...] = ()  # (type, scene, score) runners-up


@dataclass
class TowerReader:
    model: TowerModel = field(default_factory=default_tower_model)
    min_blob: float = 0.35  # x smallest tower body
    top_k: int = 5
    angle_step: int = 15
    search: int = 6  # units around a candidate centre

    def candidate_blobs(self, fg: np.ndarray, exclude: np.ndarray | None = None) -> list[tuple[np.ndarray, np.ndarray]]:
        m = fg.copy()
        if exclude is not None:
            m &= ~exclude
        m = ndimage.binary_opening(m, structure=np.ones((2, 2), bool))
        lab, n = ndimage.label(m, structure=np.ones((3, 3), bool))
        out = []
        for k, sl in enumerate(ndimage.find_objects(lab), start=1):
            if sl is None:
                continue
            sub = lab[sl] == k
            if sub.sum() < self.min_blob * self.model.min_area_u:
                continue
            ys, xs = np.nonzero(sub)
            out.append((xs + sl[1].start, ys + sl[0].start))
        return out

    def identify(self, crop_u: np.ndarray, fg: np.ndarray, canon_g: np.ndarray, cx: float, cy: float, *,
                 types: Iterable[str] | None = None) -> TowerDetection | None:
        """Name the tower whose body is near (cx, cy) (units)."""
        model = self.model
        tset = set(types) if types is not None else None
        cand = np.array([i for i, s in enumerate(model.states) if tset is None or s.type_name in tset], dtype=int)
        if len(cand) == 0:
            return None
        bins = _cbins(crop_u)
        wt = fg.astype(np.float64)
        # rotation-invariant ranking over a small grid of centres (all states at once)
        stack = model.sig_stack[cand]
        best_d = np.full(len(cand), np.inf)
        best_c = np.zeros((len(cand), 2))
        for dy in range(-self.search, self.search + 1):
            for dx in range(-self.search, self.search + 1):
                d = signature_distance(ring_signature(bins, wt, cx + dx, cy + dy), stack)
                better = d < best_d
                best_d[better] = d[better]
                best_c[better] = (cx + dx, cy + dy)
        order = np.argsort(best_d)[:self.top_k]
        ranked = [(int(cand[j]), (float(best_d[j]), float(best_c[j, 0]), float(best_c[j, 1]))) for j in order]
        # orientation-aware confirmation at canonical resolution: FFT NCC of every rotation in a window around
        # the candidate centre (the sprite origin need not be the blob's centre)
        win = 2 * (self.search + 4)  # canonical px around (cx, cy)
        results = []
        for i, (d, _ux, _uy) in ranked:
            st = model.states[i]
            half = int(math.ceil(st.rmax_c)) + 3
            rx0, ry0 = int(round(cx * 2)) - win - half, int(round(cy * 2)) - win - half
            size = 2 * (win + half)
            region = crop(canon_g, (rx0, ry0, size, size))
            cor = None
            bestv = (-2.0, 0, cx, cy)
            for a in range(0, 360, 2 * self.angle_step):  # coarse angles by FFT, then the neighbours locally
                lum, mask, o = model.rotated(i, a)
                if lum.shape[0] > region.shape[0] or lum.shape[1] > region.shape[1]:
                    continue
                if cor is None:
                    cor = Correlator(region, (2 * half + 2, 2 * half + 2), single=True)
                sc = cor.ncc(lum, mask)
                if sc.size == 0:
                    continue
                # only placements whose origin stays within the window
                yy, xx = np.mgrid[0:sc.shape[0], 0:sc.shape[1]]
                ox_c = rx0 + xx + o[0] - cx * 2
                oy_c = ry0 + yy + o[1] - cy * 2
                sc = np.where((np.abs(ox_c) <= win) & (np.abs(oy_c) <= win), sc, -1.0)
                k = int(np.argmax(sc))
                py, px = divmod(k, sc.shape[1])
                v = float(sc[py, px])
                if v > bestv[0]:
                    bestv = (v, a, (rx0 + px + o[0]) / 2.0, (ry0 + py + o[1]) / 2.0)
            if bestv[0] > -2.0:  # refine angle (5-degree steps within +-1 coarse step) and position (+-1 px)
                a0 = bestv[1]
                fine = sorted({(a0 + s) % 360 for s in range(-2 * self.angle_step + 5, 2 * self.angle_step, 5)},
                              key=lambda a: abs(((a - a0 + 180) % 360) - 180))
                for a in fine:
                    lum, mask, o = model.rotated(i, a)
                    tx, ty, v = ncc_local(canon_g, lum, mask, int(round(bestv[2] * 2 - o[0])),
                                          int(round(bestv[3] * 2 - o[1])), 1)
                    if v >= bestv[0]:
                        bestv = (v, a, (tx + o[0]) / 2.0, (ty + o[1]) / 2.0)
            results.append((bestv[0] - 0.3 * d, i, bestv, d))
        results.sort(key=lambda r: -r[0])
        _s, i, (v, a, ux, uy), d = results[0]
        st = model.states[i]
        alts = tuple((model.states[j].type_name, model.states[j].scene, float(s2)) for s2, j, _b, _d in results[1:])
        return TowerDetection(st.type_name, st.combos, st.scene, float(ux), float(uy), float(a), float(v), float(d),
                              alts)

    def centres(self, xs: np.ndarray, ys: np.ndarray, min_sep: float = 12.0, min_depth: float = 3.0
                ) -> list[tuple[float, float]]:
        """Candidate tower centres in one blob: maxima of the distance transform (adjacent towers merge)."""
        x0, y0 = int(xs.min()), int(ys.min())
        m = np.zeros((int(ys.max()) - y0 + 3, int(xs.max()) - x0 + 3), bool)
        m[ys - y0 + 1, xs - x0 + 1] = True
        dt = ndimage.distance_transform_edt(m)
        mx = ndimage.maximum_filter(dt, size=5)
        py, px = np.nonzero((dt >= mx) & (dt >= min_depth))
        order = np.argsort(-dt[py, px])
        out: list[tuple[float, float]] = []
        for i in order:
            cx, cy = px[i] + x0 - 1 + 0.5, py[i] + y0 - 1 + 0.5
            if all((cx - a) ** 2 + (cy - b) ** 2 >= min_sep ** 2 for a, b in out):
                out.append((float(cx), float(cy)))
        return out or [(float(xs.mean()) + 0.5, float(ys.mean()) + 0.5)]

    def detect(self, crop_u: np.ndarray, fg: np.ndarray, canon_field: np.ndarray, *,
               exclude: np.ndarray | None = None, types: Iterable[str] | None = None,
               min_score: float = 0.45, budget: int | None = None) -> list[TowerDetection]:
        """Every tower on a field in a single frame. ``exclude``: bloon pixels etc. ``budget``: at most this many
        identifications (largest blobs first; the rest wait for a later frame)."""
        canon_g = gray(canon_field)
        found: list[TowerDetection] = []
        blobs = sorted(self.candidate_blobs(fg, exclude), key=lambda b: -len(b[0]))
        cents = [c for xs, ys in blobs for c in self.centres(xs, ys)]
        # sprites with transparent gaps split into several blobs: also try the joint centre of close blob pairs
        cm = [(float(xs.mean()) + 0.5, float(ys.mean()) + 0.5, len(xs)) for xs, ys in blobs]
        for i in range(len(cm)):
            for j in range(i + 1, len(cm)):
                (x1, y1, n1), (x2, y2, n2) = cm[i], cm[j]
                if (x1 - x2) ** 2 + (y1 - y2) ** 2 < 28.0 ** 2:
                    cents.append(((x1 * n1 + x2 * n2) / (n1 + n2), (y1 * n1 + y2 * n2) / (n1 + n2)))
        if budget is not None:
            cents = cents[:budget]
        for cx, cy in cents:
            det = self.identify(crop_u, fg, canon_g, cx, cy, types=types)
            if det is not None and det.score >= min_score and 0 <= det.x < 240 and 0 <= det.y < 320:
                found.append(det)
        found.sort(key=lambda d: -d.score)
        out: list[TowerDetection] = []
        claimed = np.zeros(fg.shape, bool)
        for d in found:  # one detection per tower: no centre on the body of an accepted (better) tower
            ix, iy = int(d.x), int(d.y)
            if claimed[min(max(iy, 0), fg.shape[0] - 1), min(max(ix, 0), fg.shape[1] - 1)]:
                continue
            out.append(d)
            claimed |= self.body_mask(d, fg.shape)
        return out

    def body_mask(self, d: TowerDetection, shape: tuple[int, int]) -> np.ndarray:
        """Pixels (1 px/unit) covered by a detected tower's sprite at its pose."""
        i = self.model.index_of_scene.get((d.type_name, d.scene))
        m = np.zeros(shape, bool)
        if i is None:
            return m
        _lum, mask, o = self.model.rotated(i, int(round(d.angle)) % 360)
        mu = ndimage.zoom(mask.astype(np.float32), 0.5, order=1) > 0.3
        x0, y0 = int(round(d.x - o[0] / 2.0)), int(round(d.y - o[1] / 2.0))
        h, w = mu.shape
        sx0, sy0 = max(0, -x0), max(0, -y0)
        ex, ey = min(w, shape[1] - x0), min(h, shape[0] - y0)
        if ex > sx0 and ey > sy0:
            m[y0 + sy0:y0 + ey, x0 + sx0:x0 + ex] = mu[sy0:ey, sx0:ex]
        return ndimage.binary_dilation(m, iterations=2)


def tower_body_mask(towers: Iterable, shape: tuple[int, int] = (320, 240), model: TowerModel | None = None,
                    frac: float = 1.0) -> np.ndarray:
    """Discs over known tower bodies (side-local units) -- excluded from bloon detection."""
    model = model or default_tower_model()
    radius = {}
    for s in model.states:
        radius[s.type_name] = max(radius.get(s.type_name, 0.0), s.radius_u)
    m = np.zeros(shape, bool)
    yy, xx = np.mgrid[0:shape[0], 0:shape[1]]
    for t in towers:
        r = radius.get(t.type_name, 10.0) * frac
        x0, x1 = max(0, int(t.x - r)), min(shape[1], int(t.x + r) + 1)
        y0, y1 = max(0, int(t.y - r)), min(shape[0], int(t.y + r) + 1)
        sub = (xx[y0:y1, x0:x1] + 0.5 - t.x) ** 2 + (yy[y0:y1, x0:x1] + 0.5 - t.y) ** 2 <= r * r
        m[y0:y1, x0:x1] |= sub
    return m


def angle_of(dx: float, dy: float) -> float:
    return math.degrees(math.atan2(dx, -dy)) % 360.0
