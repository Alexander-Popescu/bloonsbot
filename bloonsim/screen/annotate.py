"""Calibration overlay: draw what the screen layer believes onto a frame (fields, routes, HUD rects, anchors,
detections), so a human can check a live calibration at a glance.  [IO]"""

from __future__ import annotations

from typing import Any, Iterable

import numpy as np

from bloonsim.screen.calibrate import Calibration


def annotate(frame: np.ndarray, calib: Calibration, gd: Any = None, detections: Iterable = (),
             towers: Iterable = ()) -> np.ndarray:
    from PIL import Image, ImageDraw

    img = Image.fromarray(frame.copy())
    dr = ImageDraw.Draw(img)
    geo = calib.geometry
    k = geo.k

    def fr(rect):  # canonical rect -> frame rect corners
        x, y, w, h = rect
        return [x / k, y / k, (x + w) / k, (y + h) / k]

    for side in ("left", "right"):
        dr.rectangle(fr(geo.field_rect_canon(side)), outline=(255, 255, 0), width=2)
        x, y = geo.side_to_frame(side, 4, 4)
        dr.text((x, y), f"{side}{' (me)' if side == calib.my_map_side else ''}", fill=(255, 255, 0))
        if gd is not None:
            try:
                from bloonsim.engine.paths import side_routes
                from bloonsim.unknowns import UnknownsConfig

                for start, r in side_routes(gd, calib.map_name, side, UnknownsConfig().link_flag_underground_bit).items():
                    ds = np.linspace(0, float(r.length), 200)
                    xs, ys = r.positions_at(ds.astype(np.float32))
                    pts = [geo.side_to_frame(side, float(a), float(b)) for a, b in zip(xs, ys)]
                    dr.line(pts, fill=(0, 255, 255), width=1)
            except Exception:  # noqa: BLE001 - overlay only
                pass
    rl = calib.resolved
    for key in calib.layout.texts:
        t = rl.text(key)
        if t is not None:
            dr.rectangle(fr(t[1]), outline=(255, 120, 0), width=1)
            dr.text((t[1][0] / k, t[1][1] / k - 10), key, fill=(255, 120, 0))
    for key in calib.layout.buttons:
        r = rl.button(key)
        if r is not None:
            dr.rectangle(fr(r), outline=(80, 160, 255), width=1)
    for name, spec in calib.layout.anchors.items():
        found = name in calib.anchor_pos
        pos = calib.anchor_pos.get(name, spec.pos)
        ref = rl.ref
        x, y = (ref[0] + pos[0]) / k, (ref[1] + pos[1]) / k
        col = (0, 255, 0) if found else (255, 0, 0)
        dr.rectangle([x - 3, y - 3, x + 3, y + 3], outline=col, width=2)
        dr.text((x + 5, y - 5), f"{name} {calib.anchor_scores.get(name, 0):.2f}", fill=col)
    for d in detections:
        side = getattr(d, "side", calib.opponent_map_side)
        x, y = geo.side_to_frame(side, d.x, d.y)
        dr.ellipse([x - 5, y - 5, x + 5, y + 5], outline=(255, 0, 255), width=2)
    for side, t in towers:
        x, y = geo.side_to_frame(side, t.x, t.y)
        dr.rectangle([x - 8, y - 8, x + 8, y + 8], outline=(255, 255, 255), width=2)
        dr.text((x + 9, y - 6), f"{t.type_name} {t.p1}{t.p2}", fill=(255, 255, 255))
    return np.asarray(img)
