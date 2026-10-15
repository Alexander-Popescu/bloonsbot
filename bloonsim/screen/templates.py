"""Normalized cross-correlation (NCC) template matching, optionally masked, FFT based.  [IO]

``NCC(x, y) = sum_M (I - mean_M I)(T - mean_M T) / sqrt(sum_M (I - mean_M I)^2 * sum_M (T - mean_M T)^2)`` over the
template's mask ``M`` placed with its top-left at (x, y) ("valid" positions only). Masking lets a glyph or a sprite
be matched without its transparent background, and NCC is invariant to brightness/contrast (a gold, green or white
digit matches the same template).

:class:`Correlator` precomputes the FFTs of one image so that many templates (all glyphs of a font, all sprite
states) are matched against it cheaply.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy import fft as sfft

from bloonsim.screen.imaging import rescale

_EPS = 1e-6


@dataclass(frozen=True, slots=True)
class Match:
    x: float  # top-left of the template, sub-pixel
    y: float
    score: float
    scale: float = 1.0


def _next_fast(n: int) -> int:
    return sfft.next_fast_len(n, real=True)


def _pow2(n: int) -> int:
    return 1 << max(4, int(np.ceil(np.log2(max(1, n)))))


#: template FFTs per (id(template), id(mask), fft shape); templates are long-lived arrays owned by models
_TPL_FFT: dict[tuple[int, int, tuple[int, int]], tuple[np.ndarray, np.ndarray, np.ndarray, float, float, object]] = {}


class Correlator:
    """FFT-correlates a fixed float image with any number of (template, mask) pairs.

    ``pow2=True`` rounds the FFT size up to powers of two so that template spectra can be cached across images
    (many small regions, few distinct sizes)."""

    def __init__(self, image: np.ndarray, max_template: tuple[int, int] | None = None, pow2: bool = False,
                 cache: bool | None = None, single: bool = False) -> None:
        """``cache``: keep template spectra (default: with ``pow2``); only for long-lived template arrays.
        ``single``: float32 FFTs (about 2x faster; the image is mean-centred first to keep precision)."""
        self.dtype = np.float32 if single else np.float64
        img = np.asarray(image, dtype=np.float64)
        img = (img - img.mean()).astype(self.dtype)  # NCC is invariant to an offset
        self.image = img
        H, W = img.shape
        th, tw = max_template or (H, W)
        self.pow2 = pow2
        self.cache = pow2 if cache is None else cache
        self.shape = (_pow2(H + th), _pow2(W + tw)) if pow2 else (_next_fast(H + th), _next_fast(W + tw))
        self._fi = sfft.rfft2(img, self.shape)
        self._fi2 = sfft.rfft2(img * img, self.shape)
        self._mask_cache: dict[int, tuple[np.ndarray, np.ndarray]] = {}

    def _spectra(self, T: np.ndarray, mask: np.ndarray | None) -> tuple[np.ndarray, np.ndarray, np.ndarray, float, float]:
        key = (id(T), id(mask), self.shape, self.dtype)
        hit = _TPL_FFT.get(key) if self.cache else None
        if hit is not None and hit[5] is T:
            return hit[0], hit[1], hit[2], hit[3], hit[4]
        Tf = np.asarray(T, dtype=np.float64)
        M = np.ones_like(Tf) if mask is None else (np.asarray(mask) > 0).astype(np.float64)
        n = float(M.sum())
        Tm = (Tf - (Tf * M).sum() / max(n, 1.0)) * M
        tt = float((Tm * Tm).sum())
        ft = sfft.rfft2(Tm[::-1, ::-1].astype(self.dtype), self.shape)
        fm = sfft.rfft2(M[::-1, ::-1].astype(self.dtype), self.shape)
        if self.cache:
            if len(_TPL_FFT) > 4000:
                _TPL_FFT.clear()
            _TPL_FFT[key] = (ft, fm, M, n, tt, T)
        return ft, fm, M, n, tt

    def ncc(self, template: np.ndarray, mask: np.ndarray | None = None) -> np.ndarray:
        """NCC map of shape (H - h + 1, W - w + 1); 0 where the image window is flat."""
        h, w = template.shape
        H, W = self.image.shape
        if h > H or w > W:
            return np.zeros((0, 0), dtype=np.float32)
        if h + H > self.shape[0] or w + W > self.shape[1]:
            raise ValueError("template larger than the Correlator was prepared for")
        ft, fm, _M, n, tt = self._spectra(template, mask)
        if n < 2 or tt < _EPS:
            return np.zeros((H - h + 1, W - w + 1), dtype=np.float32)
        s = self.shape
        # correlation = convolution with the flipped kernel; full result index (h-1, w-1) is the first valid one
        sit = sfft.irfft2(self._fi * ft, s)[h - 1:H, w - 1:W]
        mk = id(mask) if mask is not None else -h * 100000 - w
        cached = self._mask_cache.get(mk)
        if cached is None or cached[0].shape != (H - h + 1, W - w + 1):
            si = sfft.irfft2(self._fi * fm, s)[h - 1:H, w - 1:W]
            sii = sfft.irfft2(self._fi2 * fm, s)[h - 1:H, w - 1:W]
            self._mask_cache[mk] = (si, sii)
        else:
            si, sii = cached
        var = sii - si * si / n
        good = var > (max(_EPS, 1e-4 * n) if self.dtype == np.float64 else 0.05 * n)
        out = np.zeros(var.shape, dtype=np.float32)
        out[good] = sit[good] / np.sqrt(var[good] * tt)
        return np.clip(out, -1.0, 1.0)


def ncc_at(image: np.ndarray, template: np.ndarray, mask: np.ndarray, x: int, y: int) -> float:
    """Masked NCC of one placement (top-left (x, y)), computed directly; -1 when out of bounds or flat."""
    h, w = template.shape
    if x < 0 or y < 0 or y + h > image.shape[0] or x + w > image.shape[1]:
        return -1.0
    if mask.dtype != bool:
        mask = mask > 0
    patch = image[y:y + h, x:x + w][mask].astype(np.float64)
    t = template[mask].astype(np.float64)
    if patch.size < 2:
        return -1.0
    pc = patch - patch.mean()
    tc = t - t.mean()
    den = float(np.sqrt((pc * pc).sum() * (tc * tc).sum()))
    return float((pc * tc).sum() / den) if den > _EPS else -1.0


def ncc_local(image: np.ndarray, template: np.ndarray, mask: np.ndarray, x: int, y: int,
              r: int = 1) -> tuple[int, int, float]:
    """Best masked NCC over top-lefts (x+dx, y+dy), |dx|, |dy| <= r, vectorized: (x', y', score)."""
    h, w = template.shape
    x0, y0 = x - r, y - r
    if x0 < 0 or y0 < 0 or y0 + h + 2 * r > image.shape[0] or x0 + w + 2 * r > image.shape[1]:
        best = (x, y, -1.0)
        for dy in range(-r, r + 1):
            for dx in range(-r, r + 1):
                v = ncc_at(image, template, mask, x + dx, y + dy)
                if v > best[2]:
                    best = (x + dx, y + dy, v)
        return best
    patch = image[y0:y0 + h + 2 * r, x0:x0 + w + 2 * r].astype(np.float32)
    win = np.lib.stride_tricks.sliding_window_view(patch, (h, w))  # (2r+1, 2r+1, h, w)
    m = mask.astype(np.float32)
    n = float(m.sum())
    t = template.astype(np.float32)
    tc = (t - (t * m).sum() / n) * m
    tt = float((tc * tc).sum())
    s1 = np.einsum("abij,ij->ab", win, m)
    s2 = np.einsum("abij,ij->ab", win * win, m)
    st = np.einsum("abij,ij->ab", win, tc)
    var = s2 - s1 * s1 / n
    sc = np.where(var > 1e-6, st / np.sqrt(np.maximum(var, 1e-6) * max(tt, 1e-6)), -1.0)
    i = int(np.argmax(sc))
    dy, dx = divmod(i, sc.shape[1])
    return x0 + dx, y0 + dy, float(sc[dy, dx])


def ncc_map(image: np.ndarray, template: np.ndarray, mask: np.ndarray | None = None) -> np.ndarray:
    return Correlator(image, template.shape).ncc(template, mask)


def subpixel_peak(score: np.ndarray, y: int, x: int) -> tuple[float, float]:
    """Parabolic refinement of an integer peak."""
    def off(a: float, b: float, c: float) -> float:
        d = a - 2 * b + c
        return 0.0 if abs(d) < 1e-9 else max(-0.5, min(0.5, 0.5 * (a - c) / d))

    H, W = score.shape
    dx = off(score[y, x - 1], score[y, x], score[y, x + 1]) if 0 < x < W - 1 else 0.0
    dy = off(score[y - 1, x], score[y, x], score[y + 1, x]) if 0 < y < H - 1 else 0.0
    return x + dx, y + dy


def best(score: np.ndarray) -> Match | None:
    if score.size == 0:
        return None
    i = int(np.argmax(score))
    y, x = divmod(i, score.shape[1])
    fx, fy = subpixel_peak(score, y, x)
    return Match(fx, fy, float(score[y, x]))


def locate(image: np.ndarray, template: np.ndarray, mask: np.ndarray | None = None) -> Match | None:
    return best(ncc_map(image, template, mask))


def locate_multiscale(image: np.ndarray, template: np.ndarray, scales, mask: np.ndarray | None = None) -> Match | None:
    """Best match of ``template`` resized by each of ``scales`` (template px -> image px)."""
    out: Match | None = None
    for s in scales:
        t = rescale(template.astype(np.float32), s)
        m = None if mask is None else rescale(mask.astype(np.float32), s) > 0.5
        if t.shape[0] < 4 or t.shape[1] < 4 or t.shape[0] > image.shape[0] or t.shape[1] > image.shape[1]:
            continue
        b = locate(image, t, m)
        if b is not None and (out is None or b.score > out.score):
            out = Match(b.x, b.y, b.score, float(s))
    return out


def peaks(score: np.ndarray, threshold: float, min_dist: int) -> list[tuple[int, int, float]]:
    """Local maxima ``(x, y, score)`` above ``threshold``, greedy non-maximum suppression within ``min_dist``."""
    from scipy.ndimage import maximum_filter

    if score.size == 0:
        return []
    ys, xs = np.nonzero(score >= threshold)
    if len(ys) == 0:
        return []
    # 3x3 local maxima, checked only at the above-threshold pixels
    H, W = score.shape
    v = score[ys, xs]
    keep = np.ones(len(ys), bool)
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dy == 0 and dx == 0:
                continue
            yy = np.clip(ys + dy, 0, H - 1)
            xx = np.clip(xs + dx, 0, W - 1)
            keep &= v >= score[yy, xx]
    ys, xs, v = ys[keep], xs[keep], v[keep]
    order = np.argsort(-v)[:400]
    out: list[tuple[int, int, float]] = []
    md2 = min_dist * min_dist
    px = np.empty(len(order), np.int64)
    py = np.empty(len(order), np.int64)
    n = 0
    for i in order:
        x, y = int(xs[i]), int(ys[i])
        if n and (((px[:n] - x) ** 2 + (py[:n] - y) ** 2) <= md2).any():
            continue
        px[n], py[n] = x, y
        n += 1
        out.append((x, y, float(v[i])))
    return out
