"""Bloon detection by greedy colour-template pursuit along the routes.  [IO]

The field reader's default bloon detector (``FieldReader.detect_bloons``; the older grey-NCC detector stays as
``method="ncc"`` for comparison). It uses three exact pieces of knowledge:

1. **Background.** The side's static art is known (``SideModel.background``), so for a sprite hypothesis the
   evidence at a pixel is ``|frame - background|^2 - |frame - sprite|^2``: positive where the sprite explains the
   pixel better than the empty map.
2. **Sprites.** Every bloon state's art (colour, silhouette, scale, damage stages) is the game's own
   (``assets_local``), resampled to 1 px per game unit. Small bloons share one silhouette per (normal | regrow), so
   the type is decided by **colour**, which grey NCC could not see.
3. **Routes.** Bloons move exactly on the route polylines (sim positions are within 0.13 units of them), so a bloon
   centre is only accepted within ``band`` units of a visible route point. This removes almost every false
   position and makes the search one-dimensional in practice.

Templates are grouped in **families** (type + camo); a family's members differ by silhouette (regrow heart) or
damage stage (Ceramic, MOAB-class). Per frame and side:

* Colour gating: the families whose colours are plausible on enough foreground pixels (a colour model per family
  from its sprites) are tried; the rest are skipped.
* Rounds (``max_rounds``): the summed evidence of each family's representative (undamaged, non-regrow) at every
  placement is computed by FFT over the pixels not yet explained (``u``), one inverse FFT per family (linearity:
  five spectra products summed). Peaks on the route band are visited best first; each is refined over the family's
  members (+-1 px for the other silhouette) and **checked pixel by pixel** on the still unexplained pixels: enough
  discriminative pixels must match the sprite, and few may show the bare background where the sprite should be. An
  accepted bloon explains its matching pixels; bloons it covers become visible to the next round. Drawing order is
  inferred, not assumed: the topmost bloon has the most evidence and is taken first.
* MOAB-class bloons (drawn above the others, rotated to the path heading) are searched first, per foreground blob,
  with their templates rotated to the route heading at the blob (+-10 degrees).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

import numpy as np
from scipy import fft as sfft
from scipy import ndimage

from bloonsim.screen.art import Art, default_art
from bloonsim.screen.readers.field import GAME_BLOONS, BloonDetection, SideModel, quantize, sprite_resampled

#: summed squared RGB error (0..3*255^2) under which a pixel "matches"; ~ 34 per channel RMS (noise, resampling)
TAU2 = 3.0 * 34.0 ** 2
#: |sprite - background|^2 above which a pixel can tell the sprite from the empty map
DISC2 = 3.0 * 22.0 ** 2


@dataclass(frozen=True, slots=True, eq=False)
class ColourTemplate:
    type_name: str
    state: str
    camo: bool
    regrow: bool
    rgb: np.ndarray  # (h, w, 3) float32, 0 outside the mask
    mask: np.ndarray  # (h, w) bool
    origin: tuple[float, float]  # bloon position in template px (1 px per unit) from the top-left
    area: int
    heading: int = 0
    family: str = ""  # type + camo: the states that differ by silhouette (regrow) or damage stage only

    @property
    def shape(self) -> tuple[int, int]:
        return self.mask.shape


def _family(type_name: str, state: str) -> str:
    return f"{type_name}:{'camo' if state.startswith('camo') else 'plain'}"


class TemplateBank:
    """Colour templates of every bloon state at 1 px per unit (rotating types per 10-degree heading bucket), grouped
    in families (type + camo) with one colour model each for gating."""

    def __init__(self, art: Art | None = None, types: Sequence[str] | None = None) -> None:
        from bloonsim.screen.readers.field import _hist, _smooth

        self.art = art = art or default_art()
        self.types = [t for t in (types or GAME_BLOONS) if art.bloon_states(t)]
        self.rotates = {t: bool(art.bloon_info(t).get("rotate_to_path_direction")) for t in self.types}
        self.scale = {t: art.bloon_scale(t) for t in self.types}
        self._tpl: dict[tuple[str, int], list[ColourTemplate]] = {}
        # per-family colour plausibility: log p(bin | family) above the family's own 15th percentile
        self.families: list[str] = []
        self.family_type: dict[str, str] = {}
        logps, thr, area = [], [], []
        for t in self.types:
            groups: dict[str, list[ColourTemplate]] = {}
            for tp in self.templates(t, 0):
                groups.setdefault(tp.family, []).append(tp)
            for fam, members in groups.items():
                h = np.zeros(1 << 12)
                for tp in members:
                    h += _hist(np.clip(tp.rgb, 0, 255).astype(np.uint8), tp.mask.astype(np.float64)) / tp.area
                h = _smooth(h, 0.6) + 1e-5
                lp = np.log(h / h.sum()).astype(np.float32)
                own = np.concatenate([lp[quantize(np.clip(tp.rgb, 0, 255).astype(np.uint8))[tp.mask]]
                                      for tp in members])
                self.families.append(fam)
                self.family_type[fam] = t
                logps.append(lp)
                thr.append(float(np.percentile(own, 15)))
                area.append(float(np.median([tp.area for tp in members])))
        self.family_logp = np.stack(logps)
        self.family_thr = np.array(thr, np.float32)
        self.family_area = np.array(area, np.float32)

    def templates(self, type_name: str, heading_deg: float = 0.0, res: float = 1.0) -> list[ColourTemplate]:
        """Every state of a type at ``res`` px per unit (1: the field crop; 0.5: the coarse search grid)."""
        a = int(round(heading_deg / 10.0)) * 10 % 360 if self.rotates.get(type_name) else 0
        key = (type_name, a, res)
        hit = self._tpl.get(key)
        if hit is not None:
            return hit
        out = []
        if a:  # rotate the resampled upright templates (fast; the art itself is rotated only once, upright)
            from bloonsim.screen.readers.field import _rotate_small

            for tp in self.templates(type_name, 0.0, res):
                rgb, al, o = _rotate_small(tp.rgb, tp.mask.astype(np.float32), tp.origin, float(a))
                m = al > 0.5
                if m.sum() < 6:
                    continue
                ys, xs = np.nonzero(m)
                y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
                mk = m[y0:y1, x0:x1]
                col = rgb[y0:y1, x0:x1].astype(np.float32) * mk[..., None]
                out.append(ColourTemplate(type_name, tp.state, tp.camo, tp.regrow, col, mk,
                                          (float(o[0] - x0), float(o[1] - y0)), int(mk.sum()), a, tp.family))
            self._tpl[key] = out
            return out
        for k, sp in self.art.bloon_states(type_name).items():
            rgb, al, o = sprite_resampled(sp, 0.5 * res * self.scale[type_name], float(a))
            m = al > 0.5
            if m.sum() < (6 if res >= 1 else 2):
                continue
            ys, xs = np.nonzero(m)
            y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
            mk = m[y0:y1, x0:x1]
            col = rgb[y0:y1, x0:x1].astype(np.float32) * mk[..., None]
            out.append(ColourTemplate(type_name, k, k.startswith("camo"), "regrow" in k, col, mk,
                                      (float(o[0] - x0), float(o[1] - y0)), int(mk.sum()), a, _family(type_name, k)))
        self._tpl[key] = out
        return out

    def family(self, fam: str, heading_deg: float = 0.0, allow_regrow: bool = True) -> list[ColourTemplate]:
        """The members of a family; the first is the undamaged non-regrow state (art order)."""
        t = self.family_type[fam]
        out = [tp for tp in self.templates(t, heading_deg) if tp.family == fam and (allow_regrow or not tp.regrow)]
        out.sort(key=lambda tp: tp.regrow)  # stable: art order within each silhouette
        return out

    def searches(self, fam: str, heading_deg: float = 0.0, allow_regrow: bool = True
                 ) -> list[tuple[ColourTemplate, ColourTemplate, list[ColourTemplate]]]:
        """(coarse representative, representative, damage stages) per silhouette of the family: the undamaged state
        of each silhouette is searched at 0.5 px per unit; a peak is refined at 1 px per unit over its stages."""
        members = self.family(fam, heading_deg, allow_regrow)
        coarse = {tp.state: tp for tp in self.templates(self.family_type[fam], heading_deg, 0.5)}
        stages: dict[bool, list[ColourTemplate]] = {}
        for tp in members:
            stages.setdefault(tp.regrow, []).append(tp)
        return [(coarse[st[0].state], st[0], st) for st in stages.values() if st[0].state in coarse]


_BANK: TemplateBank | None = None


def default_bank() -> TemplateBank:
    global _BANK
    if _BANK is None:
        _BANK = TemplateBank()
    return _BANK


def _next_fast(n: int) -> int:
    return sfft.next_fast_len(n, real=True)


def _spec_dot(isp: np.ndarray, tsp: np.ndarray) -> np.ndarray:
    acc = isp[0] * tsp[0]
    for k in range(1, isp.shape[0]):
        acc += isp[k] * tsp[k]
    return acc


class _Frame:
    """Per-frame working arrays, padded by ``P`` px so that placements near the field edge need no clipping (flat
    views for gathers)."""

    def __init__(self, f: np.ndarray, db: np.ndarray, u: np.ndarray, fg: np.ndarray, P: int,
                 bins: np.ndarray | None = None) -> None:
        self.binsf = np.pad(bins, P).reshape(-1) if bins is not None else None
        self.P = P
        self.fp = np.pad(f, ((P, P), (P, P), (0, 0)))
        self.dbp = np.pad(db, P)
        self.up = np.pad(u, P)  # 0 outside the field: nothing to explain there
        H, W = u.shape
        self.u = self.up[P:P + H, P:P + W]  # view: the unexplained, visible pixels
        self.fpf = self.fp.reshape(-1, 3)
        self.dbpf = self.dbp.reshape(-1)
        self.upf = self.up.reshape(-1)
        self.fgpf = np.pad(fg, P).reshape(-1)
        self.tab: np.ndarray | None = None  # (n_px, 8): frame rgb, background rgb, |f - b|^2, fg (one gather)


class PursuitDetector:
    """Bloons on one map side (see the module docstring)."""

    def __init__(self, side: SideModel, bank: TemplateBank | None = None, *, band: float = 2.0,
                 residual_threshold: float = 40.0, gate_threshold: float = 24.0, max_rounds: int = 4,
                 min_frac: float = 0.12, min_px: int = 14, bg_ratio: float = 0.6, search_radius: int = 1, top_k: int = 3) -> None:
        self.top_k = top_k  # families tried per coarse peak
        self.along = 4  # search +-this many units along the route around a coarse peak
        self.place_mode = "fit"
        self.place_lambda = 0.5
        self.restrict_changed = True
        self.share = 0.4  # weight an explained px keeps (a same-colour bloon partly behind may own it too)
        self.min_sep = 4.5  # units between two detections of one type
        self.min_fresh = 0.0  # matching px nothing explained yet, / area (with ``share`` > 0: no re-use only)
        self.search_sub = 3  # placement search on 1 px in 3
        self.side = side
        self.bank = bank or default_bank()
        self.band_units = band
        self.residual_threshold = residual_threshold
        self.gate_threshold = gate_threshold
        self.max_rounds = max_rounds
        self.min_frac = min_frac  # matching px / template area to accept
        self.min_px = min_px
        self.bg_ratio = bg_ratio  # max (background-showing px) / (matching px)
        self.search_radius = search_radius  # full-resolution search around a coarse peak (px)
        lk = side.lookup
        off = lk.off.min(axis=0)
        self.band = off <= band
        self.near_band = ndimage.binary_dilation(self.band, iterations=1)
        self.bg = side.background.astype(np.float32)
        self.bb = (self.bg * self.bg).sum(axis=2)
        # background envelope over 3x3: foreground is what lies outside it (a frame registered a fraction of a px
        # off, or resampled differently, leaves edges of the art itself otherwise)
        self.bg_lo = ndimage.minimum_filter(self.bg, size=(3, 3, 1))
        self.bg_hi = ndimage.maximum_filter(self.bg, size=(3, 3, 1))
        valid = ~side.occluded
        if side.extra_occluders is not None:
            valid &= ~side.extra_occluders
        self.static_valid = valid
        H, W = self.bg.shape[:2]
        self.H2, self.W2 = H // 2, W // 2
        self.band2 = self._pool(self.band.astype(np.float32)) > 0
        small = [t for t in self.bank.types if not self.bank.rotates.get(t)]
        tps = [tp for t in small for tp in self.bank.templates(t)]
        mh = max(tp.shape[0] for tp in tps)
        mw = max(tp.shape[1] for tp in tps)
        self.P = max(mh, mw) + search_radius + 4
        self.bgp = np.pad(self.bg, ((self.P, self.P), (self.P, self.P), (0, 0)))
        self.bgpf = self.bgp.reshape(-1, 3)
        self.Wp = W + 2 * self.P
        self._offs = {r: np.array([dy * self.Wp + dx for dy in range(-r, r + 1) for dx in range(-r, r + 1)])
                      for r in range(0, 4)}
        # disc of radius 6 units (the body of the smallest bloon) for the colour ranking of the families
        self._disc = np.array([dy * self.Wp + dx for dy in range(-6, 7) for dx in range(-6, 7)
                               if dx * dx + dy * dy <= 36])
        # coarse grid (0.5 px per unit): the cells the visible routes pass through (bloon centres lie on them)
        H2, W2 = self.H2, self.W2
        route2 = np.zeros((H2, W2), bool)
        for r in lk.routes.values():
            L = float(r.length)
            ds = np.linspace(0.0, L, max(2, int(L * 4) + 1))
            xs, ys = r.positions_at(ds)
            keep = ~np.asarray(r.underground_mask(ds), bool)
            xi = np.floor(np.asarray(xs, np.float64)[keep] / 2.0).astype(int)
            yi = np.floor(np.asarray(ys, np.float64)[keep] / 2.0).astype(int)
            ok = (xi >= 0) & (xi < W2) & (yi >= 0) & (yi < H2)
            route2[yi[ok], xi[ok]] = True
        self.route2 = route2
        # coarse patch: every coarse template placed with floor(origin) on the patch centre fits in (D, D)
        R2 = 1
        for t in small:
            for tp in self.bank.templates(t, 0.0, 0.5):
                oxi, oyi = int(math.floor(tp.origin[0])), int(math.floor(tp.origin[1]))
                h, w = tp.shape
                R2 = max(R2, oyi, h - 1 - oyi, oxi, w - 1 - oxi)
        self.R2 = R2
        self._tvec: dict[int, tuple[ColourTemplate, np.ndarray]] = {}
        self._tidx_cache: dict[int, tuple[ColourTemplate, np.ndarray, np.ndarray]] = {}
        self._rim: dict[int, np.ndarray] = {}
        self._pad_cache: dict[int, tuple] = {}
        self.nmax = max(int(tp.mask.sum()) for tp in tps)
        self._spec: dict[tuple, tuple[ColourTemplate, np.ndarray]] = {}
        self.last_stats: dict[str, float] = {}
        self.debug: list | None = None  # set to a list to log (round, coarse gain per px, accepted) per peak

    def _coarse_vector(self, tp: ColourTemplate) -> np.ndarray:
        """The coarse template as a (5 * D * D,) vector matching the patch channels (u f_r, u f_g, u f_b, u, u G):
        patch . vector = sum over the template of u (2 f.s - |s|^2 - G) = the gain."""
        hit = self._tvec.get(id(tp))
        if hit is not None and hit[0] is tp:
            return hit[1]
        R = self.R2
        D = 2 * R + 1
        can = np.zeros((5, D, D), np.float32)
        h, w = tp.shape
        oxi, oyi = int(math.floor(tp.origin[0])), int(math.floor(tp.origin[1]))
        sl = (slice(R - oyi, R - oyi + h), slice(R - oxi, R - oxi + w))
        s = tp.rgb
        can[0][sl] = 2.0 * s[..., 0]
        can[1][sl] = 2.0 * s[..., 1]
        can[2][sl] = 2.0 * s[..., 2]
        can[3][sl] = -(s * s).sum(axis=2)
        can[4][sl] = -tp.mask.astype(np.float32)
        vec = can.reshape(-1)
        self._tvec[id(tp)] = (tp, vec)
        return vec

    def _tidx(self, tp: ColourTemplate) -> tuple[np.ndarray, np.ndarray]:
        """Flat offsets (in the padded frame) of the template's mask px from its top-left, and their colours."""
        hit = self._tidx_cache.get(id(tp))
        if hit is not None and hit[0] is tp:
            return hit[1], hit[2]
        ys, xs = np.nonzero(tp.mask)
        idx = ys * self.Wp + xs
        S = tp.rgb[ys, xs]
        # the 1-px rim just outside the silhouette (anti-aliased edge px, part sprite part background)
        big = np.zeros((tp.shape[0] + 2, tp.shape[1] + 2), bool)
        big[1:-1, 1:-1] = tp.mask
        ry, rx = np.nonzero(ndimage.binary_dilation(big) & ~big)
        self._rim[id(tp)] = (ry - 1) * self.Wp + (rx - 1)
        self._tidx_cache[id(tp)] = (tp, idx, S)
        return idx, S

    def _pool(self, a: np.ndarray) -> np.ndarray:
        """2x2 block mean (1 -> 0.5 px per unit)."""
        H2, W2 = self.H2, self.W2
        a = a[:2 * H2, :2 * W2]
        return (a[0::2, 0::2] + a[1::2, 0::2] + a[0::2, 1::2] + a[1::2, 1::2]) * 0.25

    # ---- spectra ----
    def _template_spectra(self, tp: ColourTemplate, shape: tuple[int, int]) -> np.ndarray:
        key = (id(tp), shape)
        hit = self._spec.get(key)
        if hit is not None and hit[0] is tp:
            return hit[1]
        m = tp.mask.astype(np.float32)
        s = tp.rgb
        ker = np.stack([(s * s).sum(axis=2), s[..., 0], s[..., 1], s[..., 2], m])[:, ::-1, ::-1]
        spec = sfft.rfft2(np.ascontiguousarray(ker), shape, axes=(1, 2))
        if len(self._spec) > 400:
            self._spec.clear()
        self._spec[key] = (tp, spec)
        return spec

    @staticmethod
    def _image_spectra(u: np.ndarray, uf: np.ndarray, uG: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
        """``u``: unexplained weight; ``uf`` = u * frame; ``uG`` = u * G (all already weighted)."""
        img = np.stack([u, -2.0 * uf[..., 0], -2.0 * uf[..., 1], -2.0 * uf[..., 2], uG])
        return sfft.rfft2(img.astype(np.float32), shape, axes=(1, 2))

    @staticmethod
    def _gain_map(isp: np.ndarray, tsp: np.ndarray, tp: ColourTemplate, shape: tuple[int, int], H: int, W: int
                  ) -> np.ndarray:
        """Gain of ``tp`` placed with its floor(origin) on every pixel of an (H, W) grid."""
        h, w = tp.shape
        oxi, oyi = int(math.floor(tp.origin[0])), int(math.floor(tp.origin[1]))
        full = sfft.irfft2(_spec_dot(isp, tsp), shape)
        # full[n] = sum_p K(p) I(n - (h-1) + p): top-left anchor a = n - (h-1); centre px = a + floor(origin)
        return -full[h - 1 - oyi:h - 1 - oyi + H, w - 1 - oxi:w - 1 - oxi + W]

    # ---- gating ----
    def _plausible(self, bins: np.ndarray, fg: np.ndarray, lab: np.ndarray | None = None, nlab: int = 0
                   ) -> tuple[list[str], list[str]]:
        """(small families, MOAB-class families) whose colours cover enough foreground (MOAB-class: in one blob)."""
        bank = self.bank
        fb = bins[fg]
        if fb.size == 0:
            return [], []
        p = bank.family_logp[:, fb] >= bank.family_thr[:, None]  # (F, n)
        cnt = p.sum(axis=1)
        small, air = [], []
        for i, fam in enumerate(bank.families):
            area = float(bank.family_area[i])
            if bank.rotates.get(bank.family_type[fam]):
                # 15 %: a MOAB-class bloon entering or leaving the field shows half of itself or less
                if lab is not None and nlab and cnt[i] >= 0.15 * area:
                    per = np.bincount(lab[fg][p[i]], minlength=nlab + 1)[1:]
                    if per.max(initial=0) >= 0.15 * area:
                        air.append(fam)
            elif cnt[i] >= max(8.0, 0.08 * area):
                small.append(fam)
        return small, air

    # ---- per-placement checks ----
    def _need(self, tp: ColourTemplate) -> float:
        return max(self.min_px, self.min_frac * tp.area)

    def _accept(self, tp: ColourTemplate, ng: int, nb: int) -> bool:
        return ng >= self._need(tp) and nb <= self.bg_ratio * ng

    def _scan(self, fr: _Frame, tp: ColourTemplate, ax: int, ay: int, r: int) -> tuple | None:
        """Evaluate the top-lefts (ax+dx, ay+dy), |dx|, |dy| <= r, at once. Per placement, on the visible
        unexplained discriminative px (|sprite - background| large): ``ng`` px match the sprite (and not the
        background), ``nb`` px show the background where the sprite should be, ``sse`` the clipped error. Returns
        (key, ax', ay', ng, nb) of the best placement, key = (ng - 2 nb, -sse)."""
        P = fr.P
        h, w = tp.shape
        Hp, Wp = fr.up.shape
        if ay - r + P < 0 or ax - r + P < 0 or ay + h + r + P > Hp or ax + w + r + P > Wp:
            return None
        idx, S = self._tidx(tp)
        I = ((ay + P) * Wp + (ax + P)) + self._offs[r][:, None] + idx[None, :]  # (K, n)
        F = fr.fpf[I]
        ds = ((F - S) ** 2).sum(axis=2)
        dsb = ((self.bgpf[I] - S) ** 2).sum(axis=2)
        dbv = fr.dbpf[I]
        disc = (fr.upf[I] > 0) & (dsb > DISC2)
        good = disc & (ds < TAU2) & (ds < 0.5 * dbv)
        bgs = disc & (dbv < TAU2) & (dbv < ds)
        ng = good.sum(axis=1)
        nb = bgs.sum(axis=1)
        sse = np.where(disc, np.minimum(ds, 4.0 * TAU2), 0.0).sum(axis=1)
        score = (ng - 2 * nb).astype(np.float64) * 1e9 - sse
        i = int(np.argmax(score))
        dy, dx = divmod(i, 2 * r + 1)
        return ((int(ng[i] - 2 * nb[i]), -float(sse[i])), ax + dx - r, ay + dy - r, int(ng[i]), int(nb[i]))

    def _explain(self, fr: _Frame, tp: ColourTemplate, ax: int, ay: int, whole: bool = False) -> None:
        """Mark the pixels the accepted placement explains (``whole``: its entire silhouette, for MOAB-class)."""
        P = fr.P
        h, w = tp.shape
        Hp, Wp = fr.up.shape
        y0, x0 = ay + P, ax + P
        if not whole and y0 >= 1 and x0 >= 1 and y0 + h < Hp and x0 + w < Wp:
            idx, S = self._tidx(tp)
            I = y0 * Wp + x0 + idx
            ds = ((fr.fpf[I] - S) ** 2).sum(axis=1)
            # matching px, looser at the edge, and the anti-aliased rim; px of other bloons drawn on top stay.
            # ``share`` > 0 keeps a part of the weight: a same-coloured bloon partly behind this one may own them
            fr.upf[I[ds < 2.5 * TAU2]] *= self.share
            fr.upf[y0 * Wp + x0 + self._rim[id(tp)]] *= self.share
            return
        ty0, tx0 = max(0, -y0), max(0, -x0)
        y0c, x0c = max(0, y0), max(0, x0)
        y1, x1 = min(Hp, y0 + h), min(Wp, x0 + w)
        if y1 <= y0c or x1 <= x0c:
            return
        tm = tp.mask[ty0:ty0 + (y1 - y0c), tx0:tx0 + (x1 - x0c)]
        if whole:
            fr.up[y0c:y1, x0c:x1][tm] = 0.0
            return
        S = tp.rgb[ty0:ty0 + (y1 - y0c), tx0:tx0 + (x1 - x0c)]
        ds = ((fr.fp[y0c:y1, x0c:x1] - S) ** 2).sum(axis=2)
        fr.up[y0c:y1, x0c:x1][tm & (ds < TAU2)] = 0.0

    def _snap_many(self, cx: np.ndarray, cy: np.ndarray, shift: float = 0.0) -> tuple[np.ndarray, np.ndarray]:
        """The nearest route point of each estimate (bloon centres lie on the routes), moved ``shift`` units along
        the route; estimates farther than 3 units from every route stay where they are."""
        lk = self.side.lookup
        H, W = self.bg.shape[:2]
        ix = np.clip(cx.astype(np.int64), 0, W - 1)
        iy = np.clip(cy.astype(np.int64), 0, H - 1)
        offs = lk.off[:, iy, ix]
        k = offs.argmin(axis=0)
        n = np.arange(len(cx))
        ok = offs[k, n] < 3.0
        along = lk.along[k, iy, ix] + shift
        sx, sy = cx.astype(np.float64).copy(), cy.astype(np.float64).copy()
        for ri, start in enumerate(lk.starts):
            sel = ok & (k == ri)
            rt = lk.routes.get(start)
            if rt is None or not sel.any():
                continue
            a = np.clip(along[sel], 0.0, float(rt.length))
            px, py = rt.positions_at(a)
            sx[sel] = px
            sy[sel] = py
        return sx, sy

    def _place_key(self, ng: np.ndarray, nb: np.ndarray, nd: np.ndarray, loss: np.ndarray) -> np.ndarray:
        """Score of a placement along the route (higher is better)."""
        if self.place_mode == "rgain":
            return -loss
        mism = nd - ng - nb  # discriminative px showing neither the sprite nor the map: something else
        return (ng - 2.0 * nb - self.place_lambda * mism).astype(np.float64) - 1e-9 * loss

    def _padded(self, tp: ColourTemplate, sub: int = 1) -> tuple[np.ndarray, np.ndarray, int]:
        """The template's flat mask offsets and colours (every px, or 1 in ``sub`` on a diagonal lattice) padded to
        the longest such list (cached). Padding entries point at flat index 0 (padding, weight 0)."""
        key = (id(tp), sub)
        hit = self._pad_cache.get(key)
        if hit is not None and hit[0] is tp:
            return hit[1], hit[2], hit[3]
        idx, S = self._tidx(tp)
        if sub > 1:
            ys, xs = np.divmod(idx, self.Wp)
            keep = (ys + xs) % sub == 0
            idx, S = idx[keep], S[keep]
        n = len(idx)
        nmax = self.nmax if sub == 1 else self.nmax // sub + self.nmax % sub + 8
        I = np.zeros(nmax, np.int64)
        I[:n] = idx
        Sp = np.zeros((nmax, 3), np.float32)
        Sp[:n] = S
        self._pad_cache[key] = (tp, I, Sp, n)
        return I, Sp, n

    def _batch(self, fr: _Frame, tps: Sequence[ColourTemplate], cx: np.ndarray, cy: np.ndarray, sub: int = 1
               ) -> tuple[np.ndarray, ...]:
        """Evaluate each template ``tps[i]`` with its bloon centre at (cx[i], cy[i]) on the still unexplained px, all
        at once: (ng, nb, -rgain, free, ax, ay) -- matching px, background-showing px, minus the robust likelihood
        ratio, unexplained foreground px under the silhouette, top-left (``sub`` > 1: on 1 px in ``sub``, counts
        scaled back up; for searching placements)."""
        P, Wp = fr.P, self.Wp
        n = len(tps)
        ox = np.array([tp.origin[0] for tp in tps])
        oy = np.array([tp.origin[1] for tp in tps])
        ax = np.rint(cx - ox).astype(np.int64)
        ay = np.rint(cy - oy).astype(np.int64)
        pads = [self._padded(tp, sub) for tp in tps]
        L = np.array([p[2] for p in pads])
        lm = int(L.max())  # pad only to the longest template of this batch
        IDX = np.stack([p[0][:lm] for p in pads])
        S = np.stack([p[1][:lm] for p in pads])
        live_px = np.arange(IDX.shape[1])[None, :] < L[:, None]
        base = (ay + P) * Wp + (ax + P)
        I = np.where(live_px, base[:, None] + IDX, 0)  # flat index 0 is padding: u = 0, nothing counts there
        np.clip(I, 0, fr.upf.size - 1, out=I)
        if fr.tab is None:
            fr.tab = np.concatenate([fr.fpf, self.bgpf, fr.dbpf[:, None], fr.fgpf[:, None]], axis=1)
        T = fr.tab[I]  # (n, L, 8)
        dF = T[..., 0:3] - S
        dB = T[..., 3:6] - S
        ds = (dF * dF).sum(axis=2)
        dsb = (dB * dB).sum(axis=2)
        dbv = T[..., 6]
        fgv = T[..., 7]
        wts = fr.upf[I]  # 1: unexplained; ``share``^k: explained k times (a same-colour bloon behind may share it)
        disc = (wts > 0) & (dsb > DISC2)
        good = disc & (ds < TAU2) & (ds < 0.5 * dbv)
        bgs = disc & (dbv < TAU2) & (dbv < ds)
        ng = (good * wts).sum(axis=1)
        nb = (bgs * wts).sum(axis=1)
        # robust log-likelihood ratio (sprite vs empty map) over the visible unexplained silhouette: the model
        # selection score between candidates (types, camo, silhouettes, damage stages)
        cap = 4.0 * TAU2
        rgain = (wts * (np.minimum(dbv, cap) - np.minimum(ds, cap))).sum(axis=1)
        free = (wts * fgv).sum(axis=1)
        self._last_nd = (disc * wts).sum(axis=1)
        self._last_fresh = (good & (wts > 0.99)).sum(axis=1)  # matching px nothing explained yet
        if sub > 1:
            ng, nb, rgain, free = ng * sub, nb * sub, rgain * sub, free * sub
            self._last_nd = self._last_nd * sub
            self._last_fresh = self._last_fresh * sub
        del n
        return ng, nb, -rgain, free, ax, ay

    # ---- detection ----
    def detect(self, crop_u: np.ndarray, *, exclude: np.ndarray | None = None, allow_regrow: bool = True,
               avoid: np.ndarray | None = None) -> list[BloonDetection]:
        f = crop_u.astype(np.float32)
        bg = self.bg
        diff = f - bg
        db = (diff * diff).sum(axis=2)
        res = np.maximum(self.bg_lo - f, f - self.bg_hi).max(axis=2)
        fg = res > self.residual_threshold
        valid = self.static_valid if exclude is None else self.static_valid & ~exclude
        fgv = fg & valid
        # colour gating counts fainter foreground too (a White bloon on a white path differs by ~25 levels)
        gate = (res > self.gate_threshold) & valid
        out: list[BloonDetection] = []
        stats = {"families": 0, "rounds": 0, "peaks": 0, "candidates": 0, "conflicts": 0, "templates": 0}
        self.last_stats = stats
        if fgv.sum() < self.min_px:
            return out
        bins = quantize(crop_u)
        fr = _Frame(f, db, valid.astype(np.float32), gate, self.P, bins)
        G = 2.0 * (bg * f).sum(axis=2) - self.bb
        lab, nlab = ndimage.label(fgv, structure=np.ones((3, 3), bool))
        small, air = self._plausible(bins, gate, lab, nlab)
        stats["families"] = len(small) + len(air)
        if air:
            self._detect_air(air, fr, G, fgv, lab, out, stats)
        changed = None
        for rnd in range(self.max_rounds):
            if rnd:  # only the colours still unexplained
                small, _air = self._plausible(bins, gate & (fr.u > 0.5))
            got, changed = self._round(fr, f, G, fgv, small, allow_regrow, changed, out, stats, rnd)
            if not got:
                break
        return out

    def _round(self, fr: _Frame, f: np.ndarray, G: np.ndarray, fgv: np.ndarray, small: list[str],
               allow_regrow: bool, changed: np.ndarray | None, out: list[BloonDetection], stats: dict, rnd: int
               ) -> tuple[int, np.ndarray | None]:
        """One round: coarse peaks, candidate (family, silhouette, centre) per peak, batch checks, greedy
        acceptance (a candidate whose px were explained earlier in the round is re-checked on its own)."""
        u = fr.u
        H, W = self.bg.shape[:2]
        H2, W2 = self.H2, self.W2
        todo = fgv & (u > 0.5)
        if todo.sum() < self.min_px:
            return 0, None
        srch = [s for fam in small for s in self.bank.searches(fam, 0.0, allow_regrow)]
        if not srch:
            return 0, None
        stats["rounds"] = rnd + 1
        # coarse search (0.5 px per unit) on the route cells near unexplained foreground: the gain of every
        # representative at every such centre is one matrix product (patches x templates)
        todo2 = self._pool(todo.astype(np.float32)) > 0
        near = ndimage.binary_dilation(todo2, iterations=2) & self.route2
        if changed is not None and self.restrict_changed:  # elsewhere nothing changed since the last round
            near &= changed
        ys, xs = np.nonzero(near)
        if len(ys) == 0:
            return 0, None
        R = self.R2
        D = 2 * R + 1
        stack = np.zeros((5, H2 + 2 * R, W2 + 2 * R), np.float32)
        uf2 = self._pool(u[..., None] * f)
        stack[:, R:R + H2, R:R + W2] = np.stack([uf2[..., 0], uf2[..., 1], uf2[..., 2], self._pool(u),
                                                 self._pool(u * G)])
        win = np.lib.stride_tricks.sliding_window_view(stack, (D, D), axis=(1, 2))  # (5, H2, W2, D, D)
        patches = np.ascontiguousarray(win[:, ys, xs].transpose(1, 0, 2, 3)).reshape(len(ys), -1)
        tmat = np.stack([self._coarse_vector(rep2) for rep2, _r, _m in srch], axis=1)
        gains = patches @ tmat  # (N, T)
        k_best = np.argmax(gains, axis=1)
        g_best = gains[np.arange(len(ys)), k_best]
        best = np.full((H2, W2), -np.inf, np.float32)
        best[ys, xs] = g_best
        rows = np.nonzero((g_best > 0) & (g_best >= ndimage.maximum_filter(best, size=3)[ys, xs]))[0]
        if len(rows) == 0:
            return 0, None
        rows = rows[np.argsort(-g_best[rows])]
        Np = len(rows)
        stats["peaks"] += Np
        rowmap = np.full((H2 + 4, W2 + 4), -1, np.int64)
        rowmap[ys + 2, xs + 2] = np.arange(len(ys))
        # 1. which families? colour likelihood of the unexplained foreground within 6 units of each peak's centre
        rep0 = [srch[int(k)][0] for k in k_best[rows]]
        cx0 = 2.0 * (xs[rows] - np.array([math.floor(t.origin[0]) for t in rep0]) + np.array([t.origin[0] for t in rep0]))
        cy0 = 2.0 * (ys[rows] - np.array([math.floor(t.origin[1]) for t in rep0]) + np.array([t.origin[1] for t in rep0]))
        I = ((cy0.astype(np.int64) + fr.P) * self.Wp + cx0.astype(np.int64) + fr.P)[:, None] + self._disc[None, :]
        w = ((fr.upf[I] > 0) & fr.fgpf[I]).astype(np.float32)  # (Np, nd)
        gidx = np.array([self.bank.families.index(fam) for fam in small])
        lp = self.bank.family_logp[gidx][:, fr.binsf[I]]  # (F, Np, nd)
        ll = (lp * w[None]).sum(axis=2) / np.maximum(w.sum(axis=1), 1.0)[None]  # (F, Np)
        topf = np.argsort(-ll, axis=0)[:self.top_k].T  # (Np, top_k) family positions in ``small``
        enough = w.sum(axis=1) >= 8
        # 2. per (peak, family): the silhouette and cell (within +-2 cells) with the best coarse gain
        by_fam: dict[int, list[int]] = {}
        for k, (_r2, rep, _st) in enumerate(srch):
            by_fam.setdefault(small.index(rep.family), []).append(k)
        dy, dx = np.mgrid[-2:3, -2:3]
        nb_rows = rowmap[(ys[rows] + 2)[:, None] + dy.ravel()[None, :], (xs[rows] + 2)[:, None] + dx.ravel()[None, :]]
        cand_p, cand_k, cand_row = [], [], []
        for j in range(topf.shape[1]):
            for p in np.nonzero(enough)[0]:
                fi = int(topf[p, j])
                nbr = nb_rows[p][nb_rows[p] >= 0]
                if len(nbr) == 0:
                    continue
                ks = by_fam.get(fi, ())
                if not ks:
                    continue
                sub = gains[np.ix_(nbr, ks)]
                a = int(np.argmax(sub))
                if sub.flat[a] <= 0:
                    continue
                cand_p.append(int(p))
                cand_k.append(ks[a % len(ks)])
                cand_row.append(int(nbr[a // len(ks)]))
        if not cand_p:
            return 0, None
        cand_p = np.array(cand_p)
        cand_k = np.array(cand_k)
        cand_row = np.array(cand_row)
        stats["candidates"] += len(cand_p)
        reps2 = [srch[k][0] for k in cand_k]
        reps = [srch[k][1] for k in cand_k]
        ccx = 2.0 * (xs[cand_row] - np.array([math.floor(t.origin[0]) for t in reps2]) +
                     np.array([t.origin[0] for t in reps2]))
        ccy = 2.0 * (ys[cand_row] - np.array([math.floor(t.origin[1]) for t in reps2]) +
                     np.array([t.origin[1] for t in reps2]))
        # 3. batch checks on the route, from the estimate to +-``along`` units along it (the coarse cell is 2
        # units; stacked bloons of one send are a few units apart)
        need = np.array([self._need(t) for t in reps])
        nc = len(cand_p)
        ar = np.arange(nc)
        best_key = np.full(nc, -np.inf)
        best_cx, best_cy = ccx.copy(), ccy.copy()
        best_sh = np.zeros(nc)
        coarse = np.arange(-self.along, self.along + 1, 2, dtype=np.float64)  # every 2 units, then +-1 around
        for stage in (0, 1):
            if stage == 0:
                sh_list = [np.full(nc, s) for s in coarse]
            else:
                sh_list = [best_sh - 1.0, best_sh + 1.0]
            k = len(sh_list)
            sx_all, sy_all = self._snap_many(np.tile(ccx, k), np.tile(ccy, k), np.concatenate(sh_list))
            ng, nb, loss, free, _ax, _ay = self._batch(fr, reps * k, sx_all, sy_all, sub=self.search_sub)
            key = np.where((free >= 0.5 * np.tile(need, k)) & (ng >= 0.3 * np.tile(need, k)),
                           self._place_key(ng, nb, self._last_nd, loss), -np.inf).reshape(k, nc)
            bi = np.argmax(key, axis=0)
            kb = key[bi, ar]
            upd = kb > best_key
            best_key[upd] = kb[upd]
            best_cx[upd] = sx_all.reshape(k, nc)[bi, ar][upd]
            best_cy[upd] = sy_all.reshape(k, nc)[bi, ar][upd]
            best_sh[upd] = np.stack(sh_list)[bi, ar][upd]
        shifts = np.arange(-2, 3, dtype=np.float64)  # for re-placing a stale candidate in step 5
        # 4. per peak: the best candidate; then its damage stages and the other silhouette
        order: list[tuple[int, ColourTemplate, float, float]] = []
        for p in range(Np):
            ci = np.nonzero(cand_p == p)[0]
            if len(ci) == 0:
                continue
            c = int(ci[np.argmax(best_key[ci])])
            if not np.isfinite(best_key[c]):
                continue
            order.append((p, srch[int(cand_k[c])], float(best_cx[c]), float(best_cy[c])))
        # every state of the chosen type at that centre (camo or not, regrow or not, damage stage), in one batch
        alt_t, alt_i, alt_x, alt_y = [], [], [], []
        for oi, (_p, (rep2, rep, stages), bx, by) in enumerate(order):
            for tp in self.bank.templates(rep.type_name):
                if tp.regrow and not allow_regrow:
                    continue
                alt_t.append(tp)
                alt_i.append(oi)
                alt_x.append(bx)
                alt_y.append(by)
        # template, x, y, ng, nb, fit, fresh
        chosen: list[list] = [[o[1][1], o[2], o[3], 0, 0, 0.0, 0] for o in order]
        if alt_t:
            ng, nb, loss, _free, _ax, _ay = self._batch(fr, alt_t, np.array(alt_x), np.array(alt_y))
            nd = self._last_nd
            fresh = self._last_fresh
            # within one silhouette (camo or not, damage stage: the same support) the likelihood ratio decides;
            # between silhouettes (regrow heart or not) the matching-px count, which a larger silhouette cannot
            # inflate as easily with neighbouring bloons of the same colour
            per: dict[tuple[int, bool], tuple[float, int]] = {}
            for j, oi in enumerate(alt_i):
                sk = (oi, alt_t[j].regrow)
                if sk not in per or -loss[j] > per[sk][0]:
                    per[sk] = (-loss[j], j)
            bestk = np.full(len(order), -np.inf)
            for (oi, _rg), (_g, j) in per.items():
                k2 = float(ng[j] - 2 * nb[j])
                if k2 > bestk[oi]:
                    bestk[oi] = k2
                    chosen[oi] = [alt_t[j], alt_x[j], alt_y[j], float(ng[j]), float(nb[j]),
                                  float(ng[j]) / max(1.0, float(nd[j])), int(fresh[j])]
        # 5. greedy acceptance, best fitting first (the fraction of its visible discriminative px that match: a
        # bloon drawn above the others fits completely, one partly hidden fits only where it shows), so that what
        # covers a bloon is explained before it is placed; a candidate whose px were explained earlier in this
        # round is placed again on what is left (its batch numbers are stale)
        chosen.sort(key=lambda c: (-round(c[5], 2), -c[3]))
        accepted = 0
        wave = np.zeros(fr.upf.size, bool)
        changed_next = np.zeros((H2, W2), bool)
        for tp, bx, by, ng, nb, _fit, fresh in chosen:
            idx, _S = self._tidx(tp)
            ax = int(round(bx - tp.origin[0]))
            ay = int(round(by - tp.origin[1]))
            I1 = (ay + fr.P) * self.Wp + ax + fr.P + idx
            if wave[I1].any():
                # stale: a bloon accepted earlier in this round (usually one drawn above it) took px; search the
                # placement along the route again on what is left
                stats["conflicts"] += 1
                sx, sy = self._snap_many(np.full(len(shifts), bx), np.full(len(shifts), by), shifts)
                r1 = self._batch(fr, [tp] * len(sx), sx, sy)
                j = int(np.argmax(self._place_key(r1[0], r1[1], self._last_nd, r1[2])))
                fresh = int(self._last_fresh[j])
                ng, nb, bx, by = float(r1[0][j]), float(r1[1][j]), float(sx[j]), float(sy[j])
                ax, ay = int(r1[4][j]), int(r1[5][j])
                I1 = (ay + fr.P) * self.Wp + ax + fr.P + idx
            ok = self._accept(tp, ng, nb) and fresh >= self.min_fresh * tp.area
            if self.debug is not None:
                self.debug.append((rnd, tp.type_name, tp.state, round(bx, 1), round(by, 1), ng, nb, round(_fit, 2), ok))
            if not ok:
                continue
            ix, iy = int(bx), int(by)
            if not (0 <= ix < W and 0 <= iy < H and self.near_band[iy, ix]):
                continue
            if any(d.type_name == tp.type_name and (d.x - bx) ** 2 + (d.y - by) ** 2 < self.min_sep ** 2
                   for d in out):
                continue  # the same bloon again (its px keep a share of their weight)
            self._explain(fr, tp, ax, ay)
            wave[I1] = True
            h_, w_ = tp.shape
            changed_next[max(0, ay // 2 - 2):(ay + h_) // 2 + 3, max(0, ax // 2 - 2):(ax + w_) // 2 + 3] = True
            out.append(self._located(tp, bx, by, ng / max(1, tp.area)))
            accepted += 1
        return accepted, changed_next

    def _detect_air(self, fams_air: list[str], fr: _Frame, G: np.ndarray, fgv: np.ndarray, lab: np.ndarray,
                    out: list[BloonDetection], stats: dict) -> None:
        """MOAB-class: per blob big enough, templates rotated to the route heading there (+-10 deg); FFT over the
        blob's region at 1 px per unit; greedy like the small bloons (they are drawn above them)."""
        lk = self.side.lookup
        u = fr.u
        f = fr.fp[fr.P:-fr.P, fr.P:-fr.P]
        H, W = self.bg.shape[:2]
        bank = self.bank
        min_area = min(float(bank.family_area[bank.families.index(fm)]) for fm in fams_air)
        for k, sl in enumerate(ndimage.find_objects(lab), start=1):
            if sl is None or (lab[sl] == k).sum() < 0.25 * min_area:
                continue
            for _ in range(3):  # several MOABs in one blob
                ys, xs = np.nonzero((lab == k) & (u > 0.5) & fgv)
                if len(xs) < 0.25 * min_area:
                    break
                cx, cy = float(xs.mean()) + 0.5, float(ys.mean()) + 0.5
                routes = lk.project(cx, cy)
                r0 = min(routes, key=lambda q: routes[q][1]) if routes else -1
                heading = lk.heading_deg(r0, routes[r0][0]) if r0 >= 0 else 0.0
                cands = [bank.family(fm, a) for fm in fams_air for a in (heading, heading + 10.0, heading - 10.0)]
                cands = [c for c in cands if c]
                if not cands:
                    break
                mh = max(c[0].shape[0] for c in cands)
                mw = max(c[0].shape[1] for c in cands)
                x0, x1 = max(0, int(xs.min()) - mw // 2), min(W, int(xs.max()) + mw // 2 + 1)
                y0, y1 = max(0, int(ys.min()) - mh // 2), min(H, int(ys.max()) + mh // 2 + 1)
                rh, rw = y1 - y0, x1 - x0
                shape = (_next_fast(rh + mh), _next_fast(rw + mw))
                uu = u[y0:y1, x0:x1]
                isp = self._image_spectra(uu, uu[..., None] * f[y0:y1, x0:x1], uu * G[y0:y1, x0:x1], shape)
                band = self.band[y0:y1, x0:x1]
                best: tuple = (-np.inf, None, 0.0, 0.0)
                for fam in cands:
                    tp = fam[0]
                    g = np.where(band, self._gain_map(isp, self._template_spectra(tp, shape), tp, shape, rh, rw),
                                 -np.inf)
                    i = int(np.argmax(g))
                    gy, gx = divmod(i, rw)
                    stats["templates"] += 1
                    if g[gy, gx] > best[0]:
                        best = (float(g[gy, gx]), fam, x0 + gx - math.floor(tp.origin[0]) + tp.origin[0],
                                y0 + gy - math.floor(tp.origin[1]) + tp.origin[1])
                gain, fam, bcx, bcy = best
                if fam is None or not gain > 0:
                    break
                hit = self._refine_clipped(fam, bcx, bcy, f, fr)
                if hit is None:
                    break
                tp, ax, ay, ng, nb = hit
                if not self._accept(tp, ng, nb):
                    break
                # what a MOAB covers is hidden from the bloons below it: its whole silhouette is explained
                self._explain(fr, tp, ax, ay, whole=True)
                out.append(self._located(tp, ax + tp.origin[0], ay + tp.origin[1], ng / max(1, tp.area)))

    def _refine_clipped(self, family: Sequence[ColourTemplate], cx: float, cy: float, f: np.ndarray, fr: _Frame
                        ) -> tuple | None:
        """MOAB-class refinement (large templates, may stick out of the field): every damage stage at the found
        placement, with clipping instead of padding."""
        H, W = self.bg.shape[:2]
        db = fr.dbp[fr.P:-fr.P, fr.P:-fr.P]
        best = None
        for tp in family:
            ax, ay = int(round(cx - tp.origin[0])), int(round(cy - tp.origin[1]))
            h, w = tp.shape
            x0, y0, x1, y1 = max(0, ax), max(0, ay), min(W, ax + w), min(H, ay + h)
            if x1 <= x0 or y1 <= y0:
                continue
            tsl = (slice(y0 - ay, y1 - ay), slice(x0 - ax, x1 - ax))
            m = tp.mask[tsl] & (fr.u[y0:y1, x0:x1] > 0)
            S = tp.rgb[tsl]
            ds = ((f[y0:y1, x0:x1] - S) ** 2).sum(axis=2)
            dsb = ((self.bg[y0:y1, x0:x1] - S) ** 2).sum(axis=2)
            dbw = db[y0:y1, x0:x1]
            disc = m & (dsb > DISC2)
            ng = int((disc & (ds < TAU2) & (ds < 0.5 * dbw)).sum())
            nb = int((disc & (dbw < TAU2) & (dbw < ds)).sum())
            key = (ng - 2 * nb, -float(np.minimum(ds[disc], 4.0 * TAU2).sum()))
            if best is None or key > best[0]:
                best = (key, tp, ax, ay, ng, nb)
        return None if best is None else best[1:]

    def _located(self, tp: ColourTemplate, x: float, y: float, score: float) -> BloonDetection:
        routes = self.side.lookup.project(x, y)
        r = min(routes, key=lambda s: routes[s][1]) if routes else -1
        return BloonDetection(tp.type_name, tp.camo, tp.regrow, tp.state, x, y, score, routes, r,
                              routes[r][0] if r >= 0 else 0.0, False)
