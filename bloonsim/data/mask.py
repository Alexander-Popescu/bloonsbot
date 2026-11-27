"""``.mask`` decoding and the mask part of tower placement.  [WS1]

A port of ``tools/decode_mask.py``, which is the verified reference: research/maps/placement.md §2-3,
CMapMaskHelper::Load, CMap::CanPlaceTower, CMapMask::HitTest/ContainTest. Port it faithfully. That includes
the bounding-box bail-out, the corner-coordinate pixel test, trunc semantics, and the path / amphibious /
water / land branch order. Back it with numpy, because the bot calls placement checks in bulk.

Coordinates are side-local mask px (240x320, origin top-left).
"""

from __future__ import annotations

import struct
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
    leaves the mask (both tests then return False). @0x10022ab68 / @0x10022a722, all float32: box from the truncated
    centre, a pixel is in when f32(f32(dx^2) + f32(dy^2)) <= f32(r^2) with d from the untruncated centre."""
    F = np.float32
    fx, fy, fr = F(cx), F(cy), F(r)
    tx, ty = F(_trunc(fx)), F(_trunc(fy))
    x0, y0 = _trunc(F(tx - fr)), _trunc(F(ty - fr))
    if x0 < 0 or y0 < 0:
        return None
    x1, y1 = _trunc(F(fr + tx)), _trunc(F(fr + ty))
    if x1 >= m.width or y1 >= m.height:
        return None
    dx = np.arange(x0, x1 + 1, dtype=F) - fx
    dy = np.arange(y0, y1 + 1, dtype=F) - fy
    inside = (dx * dx)[None, :] + (dy * dy)[:, None] <= fr * fr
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


# ---- map mask modifiers (CMapMaskModifier: the RedeployTower drop areas, engine.aircraft) ----------------------------
# A modifier is ("circle", cx, cy, r, flags) (CCircleMapMaskModifier ctor @0x10022b23a: centre +0x8, flags +0x10,
# radius +0x30) or ("area", cx, cy, w, h, flags) (CAreaMapMaskModifier ctor @0x10022b4d8: size +0x30 / +0x34), in the
# side frame, in CMapMask's list order (AddModifier @0x10022a412 appends, RemoveModifier @0x10022b01a erases).

def _in_rect(px: float, py: float, r: tuple[float, float, float, float]) -> bool:
    """PointWithinRect @0x100853130 (rect = x0, x1, y0, y1; strict)."""
    return px > r[0] and r[1] > px and py > r[2] and r[3] > py


def _edges_cross(r: tuple[float, float, float, float], c: tuple[float, float], rad: float) -> bool:
    """The four LineCircleIntersection(segment) calls of the HitTests: top, left, right, bottom edge."""
    x0, x1, y0, y1 = r
    return any(segment_circle_intersects(p, q, c, rad) for p, q in (((x0, y0), (x1, y0)), ((x0, y0), (x0, y1)),
                                                                     ((x1, y0), (x1, y1)), ((x0, y1), (x1, y1))))


def _area_rect(m: tuple) -> tuple[float, float, float, float]:
    """CAreaMapMaskModifier::HitTest(CVec2, r) @0x10022b78e: x0 = cx - w * 0.5, y0 = cy - 0.5 * h, x1 = x0 + w,
    y1 = y0 + h (float32)."""
    _, cx, cy, w, h, _f_ = m
    x0, y0 = _f(cx - _f(w * 0.5)), _f(cy - _f(0.5 * h))
    return x0, _f(x0 + w), y0, _f(y0 + h)


def _sq(v: float) -> float:
    return _f(v * v)


def mod_hit(m: tuple, shape: tuple) -> bool:
    """The modifier's HitTest against a placement shape (("circle", x, y, r) or ("rect", x0, x1, y0, y1)):
    CCircleMapMaskModifier @0x10022b4a4 (circle: (r + R)^2 >= d^2) / @0x10022b324 (rect: centre inside or an edge
    crosses the circle); CAreaMapMaskModifier @0x10022b78e (circle: its centre inside or an edge crosses) /
    @0x10022b69a (rect: |centre difference| <= half sums on both axes)."""
    if m[0] == "circle":
        _, cx, cy, rad, _fl = m
        if shape[0] == "circle":
            _, x, y, r = shape
            return _sq(_f(r + rad)) >= _f(_sq(_f(x - cx)) + _sq(_f(y - cy)))
        rect = shape[1:]
        return _in_rect(cx, cy, rect) or _edges_cross(rect, (cx, cy), rad)
    _, cx, cy, w, h, _fl = m
    if shape[0] == "circle":
        _, x, y, r = shape
        ar = _area_rect(m)
        return _in_rect(x, y, ar) or _edges_cross(ar, (x, y), r)
    _, x0, x1, y0, y1 = shape
    if abs(_f(_f(_f(x0 + x1) * 0.5) - cx)) > _f(_f(_f(x1 - x0) * 0.5) + _f(w * 0.5)):
        return False
    return abs(_f(_f(_f(y0 + y1) * 0.5) - cy)) <= _f(_f(h * 0.5) + _f(_f(y1 - y0) * 0.5))


def mod_contain(m: tuple, shape: tuple) -> bool:
    """The modifier's ContainTest: CCircleMapMaskModifier @0x10022b2e2 (circle: r <= R and (R - r)^2 >= d^2) /
    @0x10022b268 (rect: every corner within R^2); CAreaMapMaskModifier @0x10022b5e8 (circle: r <= both half sizes,
    |dx| <= w/2 - r, |dy| <= h/2 - r) / @0x10022b508 (rect: not larger, |centre difference| <= half size
    differences)."""
    if m[0] == "circle":
        _, cx, cy, rad, _fl = m
        if shape[0] == "circle":
            _, x, y, r = shape
            return r <= rad and _sq(_f(rad - r)) >= _f(_sq(_f(x - cx)) + _sq(_f(y - cy)))
        _, x0, x1, y0, y1 = shape
        r2 = _sq(rad)
        ax, bx, ay, by = _sq(_f(x0 - cx)), _sq(_f(x1 - cx)), _sq(_f(y0 - cy)), _sq(_f(y1 - cy))
        return not (r2 < _f(ax + ay) or r2 < _f(ax + by) or r2 < _f(ay + bx) or r2 < _f(bx + by))
    _, cx, cy, w, h, _fl = m
    hw, hh = _f(w * 0.5), _f(0.5 * h)
    if shape[0] == "circle":
        _, x, y, r = shape
        if not (r <= hw and r <= hh):
            return False
        return abs(_f(x - cx)) <= _f(hw - r) and abs(_f(y - cy)) <= _f(hh - r)
    _, x0, x1, y0, y1 = shape
    rw, rh = _f(_f(x1 - x0) * 0.5), _f(_f(y1 - y0) * 0.5)
    if hw < rw or hh < rh:
        return False
    return abs(_f(_f(_f(x0 + x1) * 0.5) - cx)) <= _f(hw - rw) and abs(_f(_f(_f(y0 + y1) * 0.5) - cy)) <= _f(hh - rh)


def _mods_decide(mods: tuple, bits: int, shape: tuple, hit: bool) -> bool | None:
    """CMapMask::HitTestModifiers @0x10022ace4 (``hit``) / ContainTestModifiers @0x10022a89c: per modifier in order,
    one with ``bits`` among its flags that hits (contains) -> True; then one that contains (hits) the shape, whatever
    its flags -> False (the pixels are not read); none -> None (the pixels decide)."""
    for m in mods:
        if m[-1] & bits and (mod_hit(m, shape) if hit else mod_contain(m, shape)):
            return True
        if mod_contain(m, shape) if hit else mod_hit(m, shape):
            return False
    return None


def _test(vals: np.ndarray | None, bits: int, mods: tuple, shape: tuple, hit: bool) -> bool:
    """CMapMask::HitTest @0x10022ab68 / @0x10022a95e (``hit``) and ContainTest @0x10022a722 / @0x10022a524: False
    when the box leaves the mask, then the modifiers, then the pixels."""
    if vals is None:
        return False
    d = _mods_decide(mods, bits, shape, hit) if mods else None
    if d is not None:
        return d
    return _hit(vals, bits) if hit else _contain(vals, bits)


def footprint_shape(fp: Footprint, x: float, y: float) -> tuple:
    """('circle', r) or ('rect', left, right, top, bottom) (CBaseTower::GetPlacementRect: centred W x H)."""
    if fp.use_radius:
        return ("circle", fp.radius)
    return ("rect", x - fp.w / 2, x + fp.w / 2, y - fp.h / 2, y + fp.h / 2)


def mask_allows(mask: Mask, fp: Footprint, x: float, y: float,
                bounds: tuple[float, float, float, float] = (0.0, 240.0, 0.0, 320.0), mods: tuple = ()) -> bool:
    """CMap::CanPlaceTower mask part; ``bounds`` = side rect (left, right, top, bottom), ASSUMED = mask extent;
    ``mods`` = the side's map mask modifiers (``SideState.mask_mods``), consulted by every Hit / Contain test."""
    if fp.use_radius and fp.anywhere:
        return True
    shape = footprint_shape(fp, x, y)
    if shape[0] == "circle":
        r = shape[1]
        vals = _circle_region(mask, x, y, r)
        oob = (x + r >= bounds[1]) or (y + r >= bounds[3]) or (y - r < bounds[2]) or (x - r < bounds[0])
        sh = ("circle", _f(x), _f(y), _f(r))
    else:
        _, left, right, top, bottom = shape
        vals = _rect_region(mask, left, right, top, bottom)
        oob = (left < bounds[0]) or (top < bounds[2]) or (right >= bounds[1]) or (bottom >= bounds[3])
        bl, br, bt, bb = placement_aabb(fp, x, y)
        sh = ("rect", bl, br, bt, bb)

    def hit(bits: int) -> bool:
        return _test(vals, bits, mods, sh, True)

    if fp.on_path:  # path items: any PATH pixel under the footprint (no bounds / block test)
        return hit(PATH)
    if fp.on_land and fp.in_water:  # amphibious: no BLOCK pixel (no bounds test)
        return not hit(BLOCK)
    if oob:
        return False
    if fp.in_water:  # water only: every pixel WATER and none BLOCK
        return _test(vals, WATER, mods, sh, False) and not hit(BLOCK)
    if fp.on_land:  # land only: no WATER pixel and no BLOCK pixel
        return (not hit(WATER)) and not hit(BLOCK)
    return False


_F32 = struct.Struct("<f")


def _f(v: float) -> float:
    """Round to float32 (== bloonsim.f32.f32; kept local like the rest of this module)."""
    return _F32.unpack(_F32.pack(v))[0]


def _sqrtf(v: float) -> float:
    return _f(v ** 0.5) if v >= 0.0 else float("nan")  # MATHS::sqrtf (sqrtss; double sqrt then rounding is exact)


def placement_aabb(fp: Footprint, x: float, y: float) -> tuple[float, float, float, float]:
    """(left, right, top, bottom) in float32: CBaseTower::GetPlacementRect @0x1002b3f3c returns the SRect
    {x - W/2, y - H/2, W, H} (``pos + (W, H) * -0.5``), AABoundingBox2D(SRect) @0x1008bef78 adds right = left + W,
    bottom = top + H. (CModifierStack::CalculatePlacementWidth on W and H: no tower modifies them; ignored.)"""
    w, h = _f(fp.w), _f(fp.h)
    left = _f(x + _f(w * -0.5))
    top = _f(y + _f(h * -0.5))
    return left, _f(left + w), top, _f(top + h)


def segment_circle_intersects(p0: tuple[float, float], p1: tuple[float, float], c: tuple[float, float],
                              r: float) -> bool:
    """LineCircleIntersection(p0, p1, segment=true, c, r, out) @0x100852bab, float32: the quadratic
    a t^2 + b t + c0 = 0 of p0 + t (p1 - p0) on the circle; a root counts when 0 <= t <= 1. disc < 0: none; the root
    (-b + sqrt(disc)) / 2a is always tried, (-b - sqrt(disc)) / 2a only when disc > 0. A degenerate segment (a = 0)
    gives NaN roots: no intersection."""
    dx, dy = _f(p1[0] - p0[0]), _f(p1[1] - p0[1])
    fx, fy = _f(p0[0] - c[0]), _f(p0[1] - c[1])
    a = _f(_f(dx * dx) + _f(dy * dy))
    b = _f(_f(_f(fx * dx) + _f(fy * dy)) * 2.0)
    c0 = _f(_f(_f(fx * fx) + _f(fy * fy)) - _f(r * r))
    disc = _f(_f(b * b) + _f(_f(-4.0 * a) * c0))
    if disc < 0.0:
        return False
    s = _sqrtf(disc)
    a2 = _f(a + a)

    def in01(num: float) -> bool:
        if a2 == 0.0:
            return False  # num / 0 is +-inf or NaN in the game: never inside [0, 1]
        t = _f(num / a2)
        return 0.0 <= t <= 1.0

    if in01(_f(s - b)):
        return True
    return disc > 0.0 and in01(_f(-b - s))


def aabb_circle_collide(box: tuple[float, float, float, float], c: tuple[float, float], r: float) -> bool:
    """Collide(AABoundingBox2D const*, BoundingCircle2D const*) @0x100852933, float32. NOT the clamp test:
    d = |c - box centre|; d > max(W, H)/2 + r -> false (the early-out uses the half of the LONGER SIDE, not the
    half-diagonal: a circle off a corner is never tested against the box); min(W, H)/2 + r > d -> true; else true
    iff the circle crosses one of the four edges (LineCircleIntersection as a segment)."""
    left, right, top, bottom = box
    w, h = _f(right - left), _f(bottom - top)
    mx, my = _f(_f(w * 0.5) + left), _f(_f(h * 0.5) + top)
    ddx, ddy = _f(c[0] - mx), _f(c[1] - my)
    d = _sqrtf(_f(_f(ddx * ddx) + _f(ddy * ddy)))
    if d > _f(_f(max(w, h) * 0.5) + r):
        return False
    if _f(_f(min(w, h) * 0.5) + r) > d:
        return True
    tl, tr, bl, br = (left, top), (right, top), (left, bottom), (right, bottom)
    return any(segment_circle_intersects(p, q, c, r) for p, q in ((tl, tr), (tl, bl), (tr, br), (bl, br)))


def footprints_overlap(fp_new: Footprint, p_new: tuple[float, float],
                       fp_old: Footprint, p_old: tuple[float, float],
                       origin: tuple[float, float] = (0.0, 0.0)) -> bool:
    """CTowerManager::DoesTowerOverlap @0x10016cfa6 pairwise test, float32 (only the EXISTING tower's
    CanBeOverlapped, +0x215, matters). Both UseRadiusPlacement: CircleToCircleHitTest @0x100852f43 (``r1 + r2 >
    sqrtf(d^2)``: touching allowed). Both rect: AABoundingBox2D::Collision @0x1008bf3bc (strict on both axes:
    touching allowed). Mixed: the rect tower's placement AABB vs the radius tower's BoundingCircle2D(GetX, GetY,
    PlacementRadius) through :func:`aabb_circle_collide` (its early-out lets a circle sit off a box corner).
    The game works on world positions: ``origin`` is the field's world origin (side-local positions + origin)."""
    if fp_old.can_be_overlapped:
        return False
    nx, ny = _f(_f(p_new[0]) + origin[0]), _f(_f(p_new[1]) + origin[1])
    ox, oy = _f(_f(p_old[0]) + origin[0]), _f(_f(p_old[1]) + origin[1])
    if fp_new.use_radius and fp_old.use_radius:
        dx, dy = _f(ox - nx), _f(oy - ny)
        return _f(_f(fp_new.radius) + _f(fp_old.radius)) > _sqrtf(_f(_f(dx * dx) + _f(dy * dy)))
    if fp_new.use_radius:
        return aabb_circle_collide(placement_aabb(fp_old, ox, oy), (nx, ny), _f(fp_new.radius))
    if fp_old.use_radius:
        return aabb_circle_collide(placement_aabb(fp_new, nx, ny), (ox, oy), _f(fp_old.radius))
    a, b = placement_aabb(fp_new, nx, ny), placement_aabb(fp_old, ox, oy)
    return a[1] > b[0] and b[1] > a[0] and a[3] > b[2] and b[3] > a[2]


def overlap_grid(X: np.ndarray, Y: np.ndarray, fp_new: Footprint, fp_old: Footprint,
                 p_old: tuple[float, float], origin: tuple[float, float] = (0.0, 0.0)) -> np.ndarray:
    """:func:`footprints_overlap` for arrays of new centres (numpy float32, the same operations element-wise)."""
    F = np.float32
    if fp_old.can_be_overlapped:
        return np.zeros(np.shape(X), dtype=bool)
    nx = (np.asarray(X, dtype=F) + F(origin[0])).astype(F)
    ny = (np.asarray(Y, dtype=F) + F(origin[1])).astype(F)
    ox, oy = F(F(p_old[0]) + F(origin[0])), F(F(p_old[1]) + F(origin[1]))

    def box(fp, x, y):
        left = np.asarray(x + F(F(fp.w) * F(-0.5)), dtype=F)
        top = np.asarray(y + F(F(fp.h) * F(-0.5)), dtype=F)
        return left, left + F(fp.w), top, top + F(fp.h)

    if fp_new.use_radius and fp_old.use_radius:
        dx, dy = ox - nx, oy - ny
        return F(F(fp_new.radius) + F(fp_old.radius)) > np.sqrt(dx * dx + dy * dy)
    if not fp_new.use_radius and not fp_old.use_radius:
        a, b = box(fp_new, nx, ny), box(fp_old, ox, oy)
        return (a[1] > b[0]) & (b[1] > a[0]) & (a[3] > b[2]) & (b[3] > a[2])
    if fp_new.use_radius:
        bx, (cx, cy), r = box(fp_old, ox, oy), (nx, ny), F(fp_new.radius)
    else:
        bx, (cx, cy), r = box(fp_new, nx, ny), (ox, oy), F(fp_old.radius)
    left, right, top, bottom = (np.broadcast_to(np.asarray(v, dtype=F), np.shape(nx)) for v in bx)
    cx = np.broadcast_to(np.asarray(cx, dtype=F), np.shape(nx))
    cy = np.broadcast_to(np.asarray(cy, dtype=F), np.shape(nx))
    w, h = right - left, bottom - top
    mx, my = w * F(0.5) + left, h * F(0.5) + top
    ddx, ddy = cx - mx, cy - my
    d = np.sqrt(ddx * ddx + ddy * ddy)
    far = d > np.maximum(w, h) * F(0.5) + r
    near = (np.minimum(w, h) * F(0.5) + r) > d

    def seg(p0x, p0y, p1x, p1y):
        dx, dy = p1x - p0x, p1y - p0y
        fx, fy = p0x - cx, p0y - cy
        a = dx * dx + dy * dy
        b = (fx * dx + fy * dy) * F(2.0)
        c0 = (fx * fx + fy * fy) - r * r
        disc = b * b + (F(-4.0) * a) * c0
        with np.errstate(invalid="ignore", divide="ignore"):
            s = np.sqrt(disc)
            a2 = a + a
            t1 = (s - b) / a2
            t2 = (-b - s) / a2
        hit1 = (t1 >= F(0)) & (t1 <= F(1))
        hit2 = (disc > F(0)) & (t2 >= F(0)) & (t2 <= F(1))
        return ~(disc < F(0)) & (hit1 | hit2)

    edges = (seg(left, top, right, top) | seg(left, top, left, bottom) | seg(right, top, right, bottom)
             | seg(left, bottom, right, bottom))
    return ~far & (near | edges)
