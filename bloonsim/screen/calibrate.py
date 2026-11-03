"""Calibration: find both fields (and the scale) in a frame by matching the map art, then the HUD anchors.  [IO]

Field geometry is layout-independent: each map side's composed background (``assets_local/maps/<map>/<side>.png``,
480x640 = 240x320 units at 2 px/unit) is located in the frame by multi-scale NCC on luma, coarse to fine. Towers,
bloons and HUD overlays cover only part of the field, so the art still dominates the correlation. The result is
``FrameGeometry`` (``k`` = canonical px per frame px, both field origins). HUD anchors are then searched in the
canonical image (``layout.AnchorSpec``).
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping

import numpy as np

from bloonsim.screen.art import Art, default_art
from bloonsim.screen.geometry import (CANON_PX_PER_UNIT, FIELD_H_CANON, FIELD_W_CANON, SIDES, FrameGeometry,
                                      WindowInfo)
from bloonsim.screen.imaging import gray, rescale, resize
from bloonsim.screen.layout import HudLayout, ResolvedLayout
from bloonsim.screen.templates import Correlator, best


class CalibrationError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class FieldMatch:
    side: str
    x: float  # frame px of the field's top-left
    y: float
    px_per_canon: float  # frame px per canonical px (= 1 / k)
    score: float


@dataclass
class Calibration:
    geometry: FrameGeometry
    layout: HudLayout
    map_name: str
    my_map_side: str
    field_scores: dict[str, float] = field(default_factory=dict)
    anchor_pos: dict[str, tuple[float, float]] = field(default_factory=dict)
    anchor_scores: dict[str, float] = field(default_factory=dict)

    @property
    def resolved(self) -> ResolvedLayout:
        return ResolvedLayout(self.layout, self.geometry, self.anchor_pos)

    @property
    def opponent_map_side(self) -> str:
        return "right" if self.my_map_side == "left" else "left"

    def to_json(self) -> dict:
        return {"geometry": self.geometry.to_json(), "layout": self.layout.to_json(), "map_name": self.map_name,
                "my_map_side": self.my_map_side, "field_scores": self.field_scores,
                "anchor_pos": {k: list(v) for k, v in self.anchor_pos.items()}, "anchor_scores": self.anchor_scores}

    @classmethod
    def from_json(cls, d: Mapping) -> "Calibration":
        return cls(FrameGeometry.from_json(d["geometry"]), HudLayout.from_json(d["layout"]), d["map_name"],
                   d["my_map_side"], dict(d.get("field_scores") or {}),
                   {k: (float(v[0]), float(v[1])) for k, v in (d.get("anchor_pos") or {}).items()},
                   dict(d.get("anchor_scores") or {}))

    def save(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps(self.to_json(), indent=1), encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path) -> "Calibration":
        return cls.from_json(json.loads(Path(path).read_text(encoding="utf-8")))


def _side_template(art: Art, map_name: str, side: str) -> np.ndarray:
    img = art.map_side(map_name, side)
    if img is None:
        raise CalibrationError(f"no art for map {map_name!r} side {side!r} (assets_local missing?)")
    return gray(img)


def locate_field(frame_gray: np.ndarray, tmpl_gray: np.ndarray, *, min_frac: float = 0.25,
                 max_frac: float = 1.02, coarse_width: int = 360, step: float = 1.035,
                 exclude: tuple[float, float, float, float] | None = None) -> FieldMatch | None:
    """Find a 480x640 side template in the frame: (top-left, frame px per canonical px, score).

    Coarse: frame reduced to ``coarse_width`` px, template heights from ``min_frac`` to ``max_frac`` of the frame
    height in geometric steps. Fine: +-4 % scale in 0.4 % steps on a crop at about 1 px per game unit."""
    H, W = frame_gray.shape
    d = min(1.0, coarse_width / float(W))
    small = rescale(frame_gray, d, "box") if d < 1.0 else frame_gray
    if exclude is not None:
        ex, ey, ew, eh = (v * d for v in exclude)
        small = small.copy()
        small[int(ey):int(ey + eh), int(ex):int(ex + ew)] = small.mean()
    cor = Correlator(small)
    th0 = tmpl_gray.shape[0]
    s_lo = min_frac * H / th0
    s_hi = max_frac * H / th0
    n = max(1, int(math.ceil(math.log(s_hi / s_lo) / math.log(step))))
    cand: tuple[float, float, float, float] | None = None  # score, x, y, s (frame px per tmpl px)
    for i in range(n + 1):
        s = s_lo * step ** i
        tw, th = int(round(tmpl_gray.shape[1] * s * d)), int(round(th0 * s * d))
        if th < 12 or tw < 9 or th > small.shape[0] or tw > small.shape[1]:
            continue
        t = resize(tmpl_gray.astype(np.float32), (tw, th), "box")
        m = best(cor.ncc(t))
        if m is not None and (cand is None or m.score > cand[0]):
            cand = (m.score, m.x / d, m.y / d, tw / d / tmpl_gray.shape[1])
    if cand is None:
        return None
    _sc, cx, cy, cs = cand
    # fine: ~1 px per unit, +-4 % scale; then canonical resolution (2 px per unit), +-0.6 %
    st = _refine(frame_gray, tmpl_gray, cx, cy, cs, 0.5, np.arange(0.96, 1.0401, 0.004), 0.06 * 480 * cs + 4 / d)
    if st is None:
        return None
    st2 = _refine(frame_gray, tmpl_gray, st[1], st[2], st[3], 1.0, np.arange(0.994, 1.00601, 0.001),
                  0.012 * 480 * st[3] + 3)
    score, fx, fy, fs = st2 if st2 is not None else st
    return FieldMatch("", float(fx), float(fy), float(fs), float(score))


def _refine(frame_gray: np.ndarray, tmpl_gray: np.ndarray, cx: float, cy: float, cs: float, res: float,
            factors, pad: float) -> tuple[float, float, float, float] | None:
    """Best (score, x, y, frame px per template px) around a guess, matching at ``res`` template px per px."""
    H, W = frame_gray.shape
    th0, tw0 = tmpl_gray.shape
    r = min(res / cs, 2.0)  # frame resample factor
    x0, y0 = max(0, int(cx - pad)), max(0, int(cy - pad))
    x1 = min(W, int(math.ceil(cx + tw0 * cs * factors[-1] + pad)))
    y1 = min(H, int(math.ceil(cy + th0 * cs * factors[-1] + pad)))
    crop = frame_gray[y0:y1, x0:x1]
    crop_r = rescale(crop, r, "box" if r < 1 else "bilinear")
    rx = crop_r.shape[1] / float(crop.shape[1])
    ry = crop_r.shape[0] / float(crop.shape[0])
    cor = Correlator(crop_r)
    out: tuple[float, float, float, float] | None = None
    for f in factors:
        s = cs * float(f)
        tw, th = int(round(tw0 * s * rx)), int(round(th0 * s * ry))
        if th > crop_r.shape[0] or tw > crop_r.shape[1] or th < 8:
            continue
        t = resize(tmpl_gray.astype(np.float32), (tw, th), "box" if s * rx < 1 else "bilinear")
        m = best(cor.ncc(t))
        if m is not None and (out is None or m.score > out[0]):
            out = (m.score, x0 + m.x / rx, y0 + m.y / ry, (tw / rx) / tw0)  # scale after integer rounding
    return out


def calibrate_fields(frame: np.ndarray, map_name: str, *, art: Art | None = None,
                     window: WindowInfo | None = None, min_score: float = 0.5,
                     mirror_missing: bool = False) -> tuple[FrameGeometry, dict[str, float]]:
    """Locate both map sides; returns the geometry and the per-side NCC scores.

    ``mirror_missing``: when exactly one side is found, the other is placed at its mirror image about the frame's
    vertical centre line (same y and scale). The real client's practice match covers the opponent's field with
    DO NOT CROSS tape and a dark overlay (the tablet HUD, ``screen_calibration/lobby/in_match.png``: our field's
    right edge lies on the frame centre to 0.4 px, so the two fields abut there). A mirrored side is flagged
    ``"<side>_mirrored": 1.0`` in the scores (its own best, failed NCC stays under ``"<side>"``)."""
    art = art or default_art()
    fg = gray(frame)
    found: dict[str, FieldMatch] = {}
    low: dict[str, float] = {}
    for side in SIDES:
        tm = _side_template(art, map_name, side)
        other = found.get("left")
        exclude = (other.x, other.y, FIELD_W_CANON * other.px_per_canon, FIELD_H_CANON * other.px_per_canon) \
            if other is not None else None
        m = locate_field(fg, tm, exclude=exclude)
        if m is None or m.score < min_score:
            if not mirror_missing:
                raise CalibrationError(f"{map_name}/{side}: field not found (score {None if m is None else m.score:.3})")
            low[side] = 0.0 if m is None else float(m.score)
            continue
        found[side] = FieldMatch(side, m.x, m.y, m.px_per_canon, m.score)
    if low:
        if len(found) != 1:
            raise CalibrationError(f"{map_name}: no field found (scores {low})")
        (have,) = found.values()
        for side in low:
            w = FIELD_W_CANON * have.px_per_canon
            found[side] = FieldMatch(side, frame.shape[1] - have.x - w, have.y, have.px_per_canon, low[side])
    scores_extra = {f"{s}_mirrored": 1.0 for s in low}
    scales = [found[s].px_per_canon for s in SIDES]
    if abs(scales[0] - scales[1]) > 0.02 * max(scales):
        raise CalibrationError(f"the two fields have different scales {scales}")
    px_per_canon = float(np.mean(scales))
    k = 1.0 / px_per_canon
    origin = {s: (found[s].x * k, found[s].y * k) for s in SIDES}
    geo = FrameGeometry(k=k, field_origin=origin, frame_size=(frame.shape[1], frame.shape[0]),
                        window=window or WindowInfo())
    return geo, {**{s: found[s].score for s in SIDES}, **scores_extra}


def to_canon(frame: np.ndarray, geo: FrameGeometry) -> np.ndarray:
    """The frame resampled to canonical px (2 px per unit)."""
    if abs(geo.k - 1.0) < 1e-6:
        return frame
    return rescale(frame, geo.k, "box" if geo.k < 1.0 else "bilinear")


def find_anchors(canon: np.ndarray, layout: HudLayout, geo: FrameGeometry, *, art: Art | None = None,
                 scales: tuple[float, ...] = (1.0,)) -> tuple[dict[str, tuple[float, float]], dict[str, float]]:
    """Search every anchor of ``layout``; returns found top-lefts (layout coords) and scores (all anchors)."""
    art = art or default_art()
    ref = geo.field_origin[geo.screen_left_side]
    g = gray(canon)
    pos: dict[str, tuple[float, float]] = {}
    scores: dict[str, float] = {}
    for name, spec in layout.anchors.items():
        rgba = art.frame(spec.template)
        if rgba is None:
            scores[name] = 0.0
            continue
        bestm = None
        for s in scales:
            sc = spec.scale * s
            t = rescale(rgba, sc) if abs(sc - 1.0) > 1e-6 else rgba
            lum, mask = gray(t), t[..., 3] > 127
            if spec.search > 0:
                ex, ey = ref[0] + spec.pos[0], ref[1] + spec.pos[1]
                x0, y0 = int(max(0, ex - spec.search)), int(max(0, ey - spec.search))
                x1 = int(min(g.shape[1], ex + lum.shape[1] + spec.search))
                y1 = int(min(g.shape[0], ey + lum.shape[0] + spec.search))
            else:
                x0, y0, x1, y1 = 0, 0, g.shape[1], g.shape[0]
            region = g[y0:y1, x0:x1]
            if region.shape[0] < lum.shape[0] or region.shape[1] < lum.shape[1]:
                continue
            m = best(Correlator(region, lum.shape).ncc(lum, mask))
            if m is not None and (bestm is None or m.score > bestm[0]):
                bestm = (m.score, x0 + m.x - ref[0], y0 + m.y - ref[1])
        if bestm is None:
            scores[name] = 0.0
            continue
        scores[name] = float(bestm[0])
        if bestm[0] >= spec.min_score:
            pos[name] = (float(bestm[1]), float(bestm[2]))
    return pos, scores


def calibrate(frame: np.ndarray, map_name: str, layout: HudLayout, *, my_map_side: str | None = None,
              art: Art | None = None, window: WindowInfo | None = None,
              anchor_scales: tuple[float, ...] = (1.0,), mirror_missing: bool | None = None) -> Calibration:
    """Full calibration from one frame of a running match.

    ``my_map_side``: the map side the bot plays. ``None`` = the side drawn on the screen-left (an assumption; the
    estimator re-checks it at the first placement, docs/io/LIVE_CALIBRATION.md). ``mirror_missing``: see
    :func:`calibrate_fields`; ``None`` = the layout's option ``mirror_missing_field``."""
    art = art or default_art()
    if mirror_missing is None:
        mirror_missing = bool(layout.options.get("mirror_missing_field", False))
    geo, fscores = calibrate_fields(frame, map_name, art=art, window=window, mirror_missing=mirror_missing)
    canon = to_canon(frame, geo)
    pos, ascores = find_anchors(canon, layout, geo, art=art, scales=anchor_scales)
    side = my_map_side or geo.screen_left_side
    return Calibration(geo, layout, map_name, side, fscores, pos, ascores)


def canon_px_per_unit() -> float:
    return CANON_PX_PER_UNIT
