"""[live-layout] The real client's tablet HUD layout: the HUD reads on the real-client screenshots.

[archived at bbeff39a] The two tests of tests/screen/test_screen_tablet.py that read the HUD with the archived
``screen.readers.hud.HudReader``, verbatim (with the module constants and helpers they use). Their calibration /
layout-geometry parts stay in tests/screen/test_screen_tablet.py.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from bloonsim.screen.calibrate import Calibration
from bloonsim.screen.geometry import FIELD_W_CANON, FrameGeometry, WindowInfo
from bloonsim.screen.layout import (TABLET_REF_FIELD_PX, TABLET_REF_FRAME, TABLET_REF_PX_PER_CANON, HudLayout,
                                    send_page_table, tablet_layout)

LOBBY = Path(__file__).resolve().parents[2] / "screen_calibration" / "lobby"
if not (LOBBY / "in_match.png").is_file():  # a worktree: the screenshots live in the main checkout only
    LOBBY = Path(__file__).resolve().parents[4] / "screen_calibration" / "lobby"
SET_TARGET_PT = (293.0, 738.0)
ARENA_CELL_PX = {(r, c): (x, y) for r, y in enumerate((1366.0, 1482.0))
                 for c, x in enumerate((1402.0, 1530.0, 1658.0, 1787.0))}
ARENA_PX = {"send_page_left": (1300.0, 1421.0), "send_page_right": (1881.0, 1416.0),
            "toggle:camo": (1988.0, 1365.0), "toggle:regrow": (1988.0, 1481.0)}


def _ref_calibration(layout: HudLayout | None = None) -> Calibration:
    """The reference frame's calibration rebuilt from the layout constants (window at the origin, Retina)."""
    k = 1.0 / TABLET_REF_PX_PER_CANON
    fx, fy = TABLET_REF_FIELD_PX
    w, h = TABLET_REF_FRAME
    right_x = w - fx - FIELD_W_CANON * TABLET_REF_PX_PER_CANON  # the mirrored opponent field
    geo = FrameGeometry(k=k, field_origin={"left": (fx * k, fy * k), "right": (right_x * k, fy * k)},
                        frame_size=(w, h), window=WindowInfo(0.0, 0.0, w / 2.0, h / 2.0, 2.0))
    return Calibration(geo, layout or tablet_layout(), "mondrian", "left")


def _frame_px(cal: Calibration, key: str) -> tuple[float, float]:
    return cal.geometry.canon_to_frame(*cal.resolved.button_centre(key))


def _png(name: str):
    p = LOBBY / name
    if not p.is_file():
        pytest.skip(f"{p} not present (real-client screenshots are git-ignored)")
    from bloonsim.screen.imaging import load_png

    return load_png(p)


def test_real_mortar_panel_set_target_and_hud_reads(art):
    from bloonsim.screen.calibrate import calibrate, to_canon
    from bloonsim.screen.readers.hud import HudReader

    frame = _png("in_match_mortar_target.png")
    h, w = frame.shape[:2]
    cal = calibrate(frame, "mondrian", tablet_layout(), my_map_side="left", art=art,
                    window=WindowInfo(0.0, 0.0, w / 2.0, h / 2.0, 2.0))
    assert set(cal.anchor_pos) == set(cal.layout.anchors)
    assert _frame_px(cal, "aim") == pytest.approx((2 * SET_TARGET_PT[0], 2 * SET_TARGET_PT[1]), abs=10.0)
    canon = to_canon(frame, cal.geometry)
    hud = HudReader(cal.resolved)
    nums = {k: v.value for k, v in hud.numbers(canon).items()}
    assert nums == {"cash": 800, "income": 75, "lives": 86, "round": 4}
    up = hud.upgrade_panel(canon)
    assert up.open and up.tiers == (0, 0) and up.sell_value == 600 and up.targeting == "Set Target"
    # nothing selected (in_match.png): the Income Boost title says the panel is closed
    frame0 = _png("in_match.png")
    canon0 = to_canon(frame0, cal.geometry)
    assert not hud.upgrade_panel(canon0).open
    assert {k: v.value for k, v in hud.numbers(canon0).items()} == {"cash": 650, "income": 75, "lives": 150,
                                                                    "round": None}


def _bbox_centre(mask: np.ndarray, x0: int, y0: int, x1: int, y1: int, frac: float = 0.0) -> tuple[float, float]:
    """Centre of the bounding box of ``mask`` inside the frame-px window (rows / columns above ``frac`` filled)."""
    sub = mask[y0:y1, x0:x1]
    cols = np.nonzero(sub.mean(axis=0) > frac)[0]
    rows = np.nonzero(sub.mean(axis=1) > frac)[0]
    assert len(cols) and len(rows), (x0, y0, x1, y1)
    return x0 + (cols.min() + cols.max()) / 2.0, y0 + (rows.min() + rows.max()) / 2.0


def test_real_arena_send_panel_cells_chevrons_toggles_and_reads(art):
    """in_match_arena.png: arena match 2's first HUD frame (frozen_river, round 1, 00:06 on the timer, the rules popup
    already closed; every send cell still locked: padlocks 2 / 4 / 6 / 8 on both rows). It replaced match 1's dimmed
    pregame frame the layout was first measured on; the panel sits within 2 px of that measurement. The practice
    frame's geometry is used (same window, same HUD) and the centre panel's anchors must be where they were in
    practice. Every element is measured again here from the pixels: the cells' light grey boxes, the chevrons' blue,
    the toggles' green labels over their badges. A frame without the send panel (another screen saved under the
    name) is skipped with the reason."""
    from bloonsim.screen.calibrate import find_anchors, to_canon
    from bloonsim.screen.readers.hud import HudReader

    frame = _png("in_match_arena.png")
    assert frame.shape[:2] == (TABLET_REF_FRAME[1], TABLET_REF_FRAME[0])
    base = _ref_calibration()
    canon = to_canon(frame, base.geometry)
    pos, scores = find_anchors(canon, base.layout, base.geometry, art=art)
    a = frame[..., :3].astype(np.int32)
    # the locked cells' boxes: a warm light grey (205, 180, 171) on the undimmed HUD
    grey = np.abs(a - np.array([205, 180, 171])).max(axis=2) < 25
    blue = (a[..., 2] > a[..., 0] + 40) & (a[..., 2] > 90)
    hud0 = HudReader(Calibration(base.geometry, base.layout, "patch", "left", {}, pos, scores).resolved)
    if hud0.word(canon, "send_camo_label")[0] != "Camo" or grey[1318:1416, 1352:1452].mean() < 0.3:
        pytest.skip("in_match_arena.png does not show the arena's send panel (no Camo label / no cell box at the "
                    "top-left cell): not the frame this test measures")
    for name in ("hourglass", "cash_icon", "quit_flag"):
        assert scores[name] > 0.85 and pos[name] == pytest.approx(base.layout.anchors[name].pos, abs=2.0), name
    cal = Calibration(base.geometry, base.layout, "patch", "left", {}, pos, scores)
    green = (a[..., 1] > a[..., 0] + 40) & (a[..., 1] > a[..., 2] + 40) & (a[..., 1] > 90)
    t = send_page_table()
    for name, (page, row, col) in t.items():
        assert _frame_px(cal, f"send:{name}") == pytest.approx(ARENA_CELL_PX[(row, col)], abs=1.0), name
    for (row, col), (cx, cy) in ARENA_CELL_PX.items():
        x0, y0 = int(cx) - 64, int(cy) - 58
        sub = grey[y0:y0 + 116, x0:x0 + 128]
        cols = np.nonzero(sub.mean(axis=0) > 0.25)[0]
        rows = np.nonzero(sub.mean(axis=1) > 0.25)[0]
        # the box's top-left corner + half its size (100 x 100 px): paint splashes cover parts of bottom columns 1
        # and 2 (both frames)
        got = (x0 + cols.min() + 49.5, y0 + rows.min() + 49.5)
        assert got == pytest.approx((cx, cy), abs=8.0), (row, col, got)
    measured = {"send_page_left": _bbox_centre(blue, 1250, 1300, 1345, 1540),
                "send_page_right": _bbox_centre(blue, 1840, 1300, 1920, 1540)}
    for key, (y0, y1) in (("toggle:camo", (1300, 1360)), ("toggle:regrow", (1415, 1480))):
        lx, ly = _bbox_centre(green, 1880, y0, 2120, y1)  # the label; the badge below it
        _bx, by = _bbox_centre(grey, 1940, y1, 2035, y1 + 75)
        top = y0 + int(np.nonzero(green[y0:y1, 1880:2120].any(axis=1))[0].min())
        bottom = y1 + int(np.nonzero(grey[y1:y1 + 75, 1940:2035].any(axis=1))[0].max())
        measured[key] = (lx, (top + bottom) / 2.0)
    for key, xy in measured.items():
        assert xy == pytest.approx(ARENA_PX[key], abs=8.0), (key, xy)
        assert _frame_px(cal, key) == pytest.approx(ARENA_PX[key], abs=1.5), key
    # the reads: our HUD and the opponent's lives; nothing selected: the camo label says the tower panel is closed
    hud = HudReader(cal.resolved)
    nums = {k: v.value for k, v in hud.numbers(canon, ("cash", "income", "lives", "opp_lives")).items()}
    assert nums == {"cash": 900, "income": 250, "lives": 150, "opp_lives": 150}
    assert hud.word(canon, "send_camo_label")[0] == "Camo"
    assert not hud.upgrade_panel(canon).open
