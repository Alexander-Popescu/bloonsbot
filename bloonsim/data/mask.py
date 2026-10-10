"""``.mask`` decoding and the mask part of tower placement.  [WS1]

A port of ``tools/decode_mask.py``, which is the verified reference: research/maps/placement.md §2-3,
CMapMaskHelper::Load, CMap::CanPlaceTower, CMapMask::HitTest/ContainTest. Port it faithfully. That includes
the bounding-box bail-out, the corner-coordinate pixel test, trunc semantics, and the path / amphibious /
water / land branch order. Back it with numpy, because the bot calls placement checks in bulk.

Coordinates are side-local mask px (240x320, origin top-left).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np


@dataclass(frozen=True, slots=True)
class Footprint:
    """Placement footprint of a tower type (from TowerDef fields)."""

    in_water: bool
    on_land: bool
    on_path: bool
    anywhere: bool
    can_be_overlapped: bool
    use_radius: bool
    radius: float
    w: float
    h: float


@dataclass(frozen=True, slots=True)
class Mask:
    width: int
    height: int
    px: np.ndarray  # uint8, shape (height, width), raw 4-bit values (bits: constants.MASK_*)

    def at(self, x: int, y: int) -> int:
        return int(self.px[y, x])


BLOCK, PATH, WATER, PAINTED = 1, 2, 4, 8  # == constants.MASK_* (kept local: this module mirrors decode_mask.py)

_HEADER = np.dtype("<u4")


def decode_bytes(data: bytes, name: str = "<mask>") -> Mask:
    """Decode the bytes of one ``.mask`` file (see :func:`decode_mask`)."""
    if len(data) < 8:
        raise ValueError(f"{name}: truncated header")
    w, h = (int(v) for v in np.frombuffer(data, dtype=_HEADER, count=2))
    need = (w * h) // 2
    body = np.frombuffer(data, dtype=np.uint8, offset=8, count=((len(data) - 8) // 2) * 2).reshape(-1, 2)
    counts = body[:, 0].astype(np.int64)
    total = np.cumsum(counts)
    hit = np.nonzero(total >= need)[0]
    if need > 0 and hit.size == 0:
        raise ValueError(f"{name}: truncated RLE stream ({int(total[-1]) if total.size else 0}/{need} bytes)")
    k = int(hit[0]) if need > 0 else -1  # last record consumed (decode_mask.py stops as soon as it has `need`)
    produced = int(total[k]) if k >= 0 else 0
    consumed = 8 + 2 * (k + 1)
    if produced != need or consumed != len(data):
        raise ValueError(f"{name}: RLE overrun/trailing data (decoded {produced}, consumed {consumed}/{len(data)})")
    buf = np.repeat(body[:k + 1, 1], counts[:k + 1])
    px = np.empty(w * h, dtype=np.uint8)
    px[0::2] = buf & 0xF  # even pixel index: low nibble
    px[1::2] = buf >> 4  # odd pixel index: high nibble
    px.setflags(write=False)
    return Mask(width=w, height=h, px=px.reshape(h, w))


def decode_mask(path: Path) -> Mask:
    """Decode one ``.mask`` file; raise ValueError on truncation/overrun (all 132 files decode to 38,400 bytes)."""
    p = Path(path)
    return decode_bytes(p.read_bytes(), str(p))


def _trunc(v: float) -> int:
    return int(v)  # C cvttss2si: truncation toward zero


def _circle_region(m: Mask, cx: float, cy: float, r: float) -> np.ndarray | None:
    """Values of the pixels examined by CMapMask::{Hit,Contain}Test(CVec2, r), or None when the bounding box
    leaves the mask (both tests then return False). Same arithmetic as decode_mask._circle_pixels."""
    tx, ty = float(_trunc(cx)), float(_trunc(cy))
    x0, y0 = _trunc(tx - r), _trunc(ty - r)
    if x0 < 0 or y0 < 0:
        return None
    x1, y1 = _trunc(r + tx), _trunc(r + ty)
    if x1 >= m.width or y1 >= m.height:
        return None
    xs = np.arange(x0, x1 + 1, dtype=np.float64)
    ys = np.arange(y0, y1 + 1, dtype=np.float64)
    inside = ((xs - cx) ** 2)[None, :] + ((ys - cy) ** 2)[:, None] <= r * r
    return m.px[y0:y1 + 1, x0:x1 + 1][inside]


def _rect_region(m: Mask, left: float, right: float, top: float, bottom: float) -> np.ndarray | None:
    x0, y0 = _trunc(float(_trunc(left))), _trunc(float(_trunc(top)))
    if x0 < 0 or y0 < 0:
        return None
    x1, y1 = _trunc(float(_trunc(right))), _trunc(float(_trunc(bottom)))
    if x1 >= m.width or y1 >= m.height:
        return None
    return m.px[y0:y1 + 1, x0:x1 + 1].ravel()


def _hit(vals: np.ndarray | None, bits: int) -> bool:
    return vals is not None and bool(np.any(vals & bits))


def _contain(vals: np.ndarray | None, bits: int) -> bool:
    return vals is not None and bool(np.all(vals & bits))


def footprint_shape(fp: Footprint, x: float, y: float) -> tuple:
    """('circle', r) or ('rect', left, right, top, bottom) (CBaseTower::GetPlacementRect: centred W x H)."""
    if fp.use_radius:
        return ("circle", fp.radius)
    return ("rect", x - fp.w / 2, x + fp.w / 2, y - fp.h / 2, y + fp.h / 2)


def mask_allows(mask: Mask, fp: Footprint, x: float, y: float,
                bounds: tuple[float, float, float, float] = (0.0, 240.0, 0.0, 320.0)) -> bool:
    """CMap::CanPlaceTower mask part; ``bounds`` = side rect (left, right, top, bottom), ASSUMED = mask extent."""
    if fp.use_radius and fp.anywhere:
        return True
    shape = footprint_shape(fp, x, y)
    if shape[0] == "circle":
        r = shape[1]
        vals = _circle_region(mask, x, y, r)
        oob = (x + r >= bounds[1]) or (y + r >= bounds[3]) or (y - r < bounds[2]) or (x - r < bounds[0])
    else:
        _, left, right, top, bottom = shape
        vals = _rect_region(mask, left, right, top, bottom)
        oob = (left < bounds[0]) or (top < bounds[2]) or (right >= bounds[1]) or (bottom >= bounds[3])
    if fp.on_path:  # path items: any PATH pixel under the footprint (no bounds / block test)
        return _hit(vals, PATH)
    if fp.on_land and fp.in_water:  # amphibious: no BLOCK pixel (no bounds test)
        return not _hit(vals, BLOCK)
    if oob:
        return False
    if fp.in_water:  # water only: every pixel WATER and none BLOCK
        return _contain(vals, WATER) and not _hit(vals, BLOCK)
    if fp.on_land:  # land only: no WATER pixel and no BLOCK pixel
        return (not _hit(vals, WATER)) and not _hit(vals, BLOCK)
    return False


def footprints_overlap(fp_new: Footprint, p_new: tuple[float, float],
                       fp_old: Footprint, p_old: tuple[float, float]) -> bool:
    """CTowerManager::DoesTowerOverlap pairwise test (only the EXISTING tower's CanBeOverlapped matters;
    circle-circle touching allowed; rect-circle strictness UNKNOWN, strict ``<`` as in decode_mask.py)."""
    if fp_old.can_be_overlapped:
        return False
    a, b = footprint_shape(fp_new, *p_new), footprint_shape(fp_old, *p_old)
    if a[0] == "circle" and b[0] == "circle":
        d = ((p_new[0] - p_old[0]) ** 2 + (p_new[1] - p_old[1]) ** 2) ** 0.5
        return a[1] + b[1] > d  # CircleToCircleHitTest: touching is allowed
    if a[0] == "rect" and b[0] == "rect":
        return a[2] > b[1] and b[2] > a[1] and a[4] > b[3] and b[4] > a[3]
    rect, circ, c = (b, a, p_new) if a[0] == "circle" else (a, b, p_old)
    nx = min(max(c[0], rect[1]), rect[2])
    ny = min(max(c[1], rect[3]), rect[4])
    return (c[0] - nx) ** 2 + (c[1] - ny) ** 2 < circ[1] ** 2  # Collide(AABB, circle): strictness UNKNOWN
