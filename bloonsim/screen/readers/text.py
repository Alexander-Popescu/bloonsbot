"""Text on the HUD (cash, lives, round, income, prices, targeting) by template matching the game's bitmap fonts.  [IO]

Glyph templates come from ``assets_local/fonts/<font>.json`` + page PNG (the fonts the game itself draws with,
assets.md §1.3). Matching is masked NCC on luma (``templates.Correlator``), so a gold, green or white tint reads the
same. Decoding: per glyph, the best NCC per column; candidates above a threshold; greedy selection by score with
no horizontal overlap and a common baseline; left to right.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np

from bloonsim.screen.art import Art, FontArt, default_art
from bloonsim.screen.imaging import gray, resize
from bloonsim.screen.templates import Correlator

DIGITS = "0123456789"


@dataclass(frozen=True, slots=True)
class GlyphTemplate:
    ch: str
    lum: np.ndarray  # float32 luma
    mask: np.ndarray  # bool
    yoff: float  # top of the template relative to the line top (px)
    adv: float  # advance (px)
    core_w: float  # width used for the overlap test


@dataclass(frozen=True, slots=True)
class CharHit:
    ch: str
    x: float
    y: float
    score: float


@dataclass(frozen=True, slots=True)
class TextRead:
    text: str
    score: float  # mean NCC of the accepted glyphs (0 when empty)
    chars: tuple[CharHit, ...] = ()

    @property
    def ok(self) -> bool:
        return bool(self.text)


def _luma_rgba(rgba: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    return gray(rgba[..., :3]), rgba[..., 3] > 127


def render_text(font: FontArt, text: str) -> tuple[np.ndarray, int]:
    """Compose ``text`` like ``bloonsim.ui.assets.BitmapFont.render`` (RGBA, native size); returns (image, base)."""
    w = x = 0
    h = font.line_height
    for ch in text:
        g = font.glyphs.get(ch) or font.glyphs.get("?")
        if g is None:
            continue
        w = max(w, x + g.xoffset + g.rgba.shape[1])
        h = max(h, g.yoffset + g.rgba.shape[0])
        x += g.xadvance
    w = max(w, x, 1)
    out = np.zeros((h, w, 4), dtype=np.float32)
    x = 0
    for ch in text:
        g = font.glyphs.get(ch) or font.glyphs.get("?")
        if g is None:
            continue
        gh, gw = g.rgba.shape[:2]
        x0, y0 = x + g.xoffset, g.yoffset
        sx0, sy0 = max(0, -x0), max(0, -y0)
        dst = out[y0 + sy0:y0 + gh, x0 + sx0:x0 + gw]
        src = g.rgba[sy0:sy0 + dst.shape[0], sx0:sx0 + dst.shape[1]].astype(np.float32)
        a = src[..., 3:4] / 255.0
        dst[..., :3] = dst[..., :3] * (1 - a) + src[..., :3] * a
        dst[..., 3:4] = np.maximum(dst[..., 3:4], src[..., 3:4])
        x += g.xadvance
    return np.clip(out, 0, 255).astype(np.uint8), font.base


class GlyphSet:
    """Templates of ``charset`` in ``font`` scaled by ``size`` (canonical px per font px)."""

    def __init__(self, font: FontArt, size: float, charset: str) -> None:
        self.font = font
        self.size = float(size)
        self.charset = charset
        self.templates: list[GlyphTemplate] = []
        for ch in charset:
            g = font.glyphs.get(ch)
            if g is None or g.rgba.size == 0:
                continue
            h, w = g.rgba.shape[:2]
            sw, sh = max(2, int(round(w * size))), max(2, int(round(h * size)))
            rgba = resize(g.rgba, (sw, sh), "bilinear")
            lum, mask = _luma_rgba(rgba)
            if mask.sum() < 4:
                continue
            # trim to the opaque bbox (cheaper, sharper peaks)
            ys, xs = np.nonzero(mask)
            y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
            self.templates.append(GlyphTemplate(
                ch, lum[y0:y1, x0:x1].astype(np.float32), mask[y0:y1, x0:x1], g.yoffset * size + y0,
                g.xadvance * size, float(x1 - x0) * 0.8))
        self.max_shape = (max((t.lum.shape[0] for t in self.templates), default=1),
                          max((t.lum.shape[1] for t in self.templates), default=1))


@dataclass
class TextReader:
    """Reads one kind of text; caches glyph sets per (font, size, charset)."""

    art: Art = field(default_factory=default_art)
    threshold: float = 0.62
    baseline_tol: float = 3.5
    _sets: dict[tuple[str, float, str], GlyphSet] = field(default_factory=dict)

    def glyphs(self, font: str, size: float, charset: str) -> GlyphSet:
        key = (font, round(float(size), 4), charset)
        gs = self._sets.get(key)
        if gs is None:
            fa = self.art.font(font)
            if fa is None:
                raise FileNotFoundError(f"font {font!r} not in assets_local/fonts")
            gs = GlyphSet(fa, size, charset)
            self._sets[key] = gs
        return gs

    def read(self, roi: np.ndarray, font: str, size: float, charset: str = DIGITS,
             threshold: float | None = None) -> TextRead:
        gs = self.glyphs(font, size, charset)
        img = gray(roi) if roi.ndim == 3 else roi.astype(np.float32)
        H, W = img.shape
        if H < gs.max_shape[0] or W < 2:
            return TextRead("", 0.0)
        thr = self.threshold if threshold is None else threshold
        cor = Correlator(img, gs.max_shape, cache=True, single=True)  # ROI sizes repeat: glyph spectra reused
        cands: list[CharHit] = []
        cand_meta: list[tuple[float, float]] = []  # (core_w, baseline)
        for t in gs.templates:
            if t.lum.shape[0] > H or t.lum.shape[1] > W:
                continue
            sc = cor.ncc(t.lum, t.mask)
            if sc.size == 0:
                continue
            ys = sc.argmax(axis=0)
            col = sc[ys, np.arange(sc.shape[1])]
            for x in np.nonzero(col >= thr)[0]:
                v = col[x]
                if (x > 0 and col[x - 1] > v) or (x + 1 < len(col) and col[x + 1] >= v):
                    continue
                cands.append(CharHit(t.ch, float(x), float(ys[x]), float(v)))
                cand_meta.append((t.core_w, float(ys[x]) - t.yoff))
        if not cands:
            return TextRead("", 0.0)
        order = sorted(range(len(cands)), key=lambda i: -cands[i].score)
        base = cand_meta[order[0]][1]
        widths = sorted(t.core_w for t in gs.templates)
        wmed = widths[len(widths) // 2] if widths else 1.0
        taken: list[int] = []
        for i in order:
            c, (cw, b) = cands[i], cand_meta[i]
            if abs(b - base) > self.baseline_tol * max(1.0, gs.size):
                continue
            if cw < 0.6 * wmed and c.score < thr + 0.12:  # narrow glyphs ("1", ",") fit inside others' strokes
                continue
            ok = True
            for j in taken:
                o, (ow, _b) = cands[j], cand_meta[j]
                inter = min(c.x + cw, o.x + ow) - max(c.x, o.x)
                if inter > 0.3 * min(cw, ow):
                    ok = False
                    break
            if ok:
                taken.append(i)
        hits = tuple(sorted((cands[i] for i in taken), key=lambda c: c.x))
        return TextRead("".join(h.ch for h in hits), float(np.mean([h.score for h in hits])), hits)

    def best_size(self, roi: np.ndarray, font: str, sizes, charset: str = DIGITS) -> tuple[float, TextRead]:
        """Try several sizes (calibration); the one with the best mean score x glyph coverage wins."""
        best: tuple[float, TextRead] | None = None
        for s in sizes:
            r = self.read(roi, font, s, charset)
            key = r.score * min(1.0, len(r.text) / 2.0)
            if best is None or key > best[1].score * min(1.0, len(best[1].text) / 2.0):
                best = (float(s), r)
        assert best is not None
        return best

    def match_word(self, roi: np.ndarray, font: str, size: float, words) -> tuple[str | None, float]:
        """Which of ``words`` is written in ``roi`` (whole-word templates); (None, score) below threshold."""
        fa = self.art.font(font)
        if fa is None:
            return None, 0.0
        img = gray(roi) if roi.ndim == 3 else roi.astype(np.float32)
        best_w, best_s = None, -1.0
        for w in words:
            key = ("word", font, round(size, 4), w)
            tpl = self._sets.get(key)  # type: ignore[arg-type]
            if tpl is None:
                rgba, _ = render_text(fa, w)
                rgba = resize(rgba, (max(2, int(round(rgba.shape[1] * size))), max(2, int(round(rgba.shape[0] * size)))))
                tpl = _luma_rgba(rgba)
                self._sets[key] = tpl  # type: ignore[index]
            lum, mask = tpl
            if lum.shape[0] > img.shape[0] or lum.shape[1] > img.shape[1]:
                continue
            sc = Correlator(img, lum.shape).ncc(lum, mask)
            s = float(sc.max()) if sc.size else 0.0
            if s > best_s:
                best_w, best_s = w, s
        return (best_w, best_s) if best_s >= self.threshold else (None, best_s)


# ---- parsing ----

def parse_int(text: str) -> int | None:
    """Digits of ``text`` as an int ("$1,860" -> 1860), or None without digits."""
    d = re.sub(r"[^0-9]", "", text)
    return int(d) if d else None


def parse_signed(text: str) -> int | None:
    m = re.search(r"([+-]?)\s*([0-9][0-9,]*)", text)
    if not m:
        return None
    v = int(m.group(2).replace(",", ""))
    return -v if m.group(1) == "-" else v
