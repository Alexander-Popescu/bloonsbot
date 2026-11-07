"""ScreenTransform: two fields side by side; map <-> screen round trip within +-0.5 px."""

from __future__ import annotations

import itertools

from bloonsim.ui.render import CANVAS_SCALE, SIDE_H, SIDE_W, Layout, ScreenTransform


def _transform() -> ScreenTransform:
    return Layout().transform()


def test_sides_are_side_by_side_and_disjoint():
    t = _transform()
    (lx, ly), (rx, ry) = t.side_origin_px
    assert ly == ry == 0
    assert rx >= lx + SIDE_W * t.scale  # right side starts after the left one ends (centre strip between)
    assert t.to_screen("left", 0, 0) == (lx, ly)
    assert t.to_screen("right", SIDE_W, SIDE_H) == (rx + int(SIDE_W * t.scale), int(SIDE_H * t.scale))


def test_map_to_screen_to_map_round_trip():
    t = _transform()
    for side in ("left", "right"):
        for x, y in itertools.product([0.0, 0.25, 13.7, 119.5, 120.0, 208.0, 239.4],
                                      [0.0, 0.3, 20.0, 160.25, 255.5, 319.6]):
            sx, sy = t.to_screen(side, x, y)
            hit = t.to_map(sx, sy)
            assert hit is not None and hit[0] == side
            # within half a screen pixel
            assert abs(hit[1] * t.scale - x * t.scale) <= 0.5 + 1e-9
            assert abs(hit[2] * t.scale - y * t.scale) <= 0.5 + 1e-9


def test_screen_to_map_to_screen_is_exact():
    t = _transform()
    lay = Layout()
    for rect, side in ((lay.left_field, "left"), (lay.right_field, "right")):
        x0, y0, w, h = rect
        for sx in range(x0, x0 + w, 37):
            for sy in range(y0, y0 + h, 41):
                hit = t.to_map(sx, sy)
                assert hit is not None and hit[0] == side
                assert t.to_screen(*hit) == (sx, sy)


def test_outside_the_fields_is_none():
    t = _transform()
    lay = Layout()
    cx = lay.centre[0] + lay.centre[2] // 2
    for p in [(5, 5), (cx, 100), (lay.right_panel[0] + 10, 10), (300, lay.lower[1] + 10), (-1, 0)]:
        assert t.to_map(*p) is None


def test_other_scales():
    t = ScreenTransform(1.5, ((10, 20), (400, 20)))
    for side in ("left", "right"):
        for x, y in [(0.0, 0.0), (100.3, 200.7), (239.9, 319.9)]:
            sx, sy = t.to_screen(side, x, y)
            s, mx, my = t.to_map(sx, sy)
            assert s == side and abs(mx - x) * 1.5 <= 0.5 + 1e-9 and abs(my - y) * 1.5 <= 0.5 + 1e-9
    assert CANVAS_SCALE == 2.0
