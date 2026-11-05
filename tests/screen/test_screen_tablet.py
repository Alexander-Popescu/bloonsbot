"""[live-layout] The real client's tablet HUD layout (``screen.layout.tablet_layout``) and its calibration.

The pure tests build the reference geometry from the layout's own constants (no PNG). The PNG tests read the
real-client screenshots of 2026-11-02 in the main checkout's ``screen_calibration/lobby/`` (git-ignored: skipped
when absent) and check what was measured: anchors, the field match, the calibration's JSON round trip, the Set
Target and shop card centres against the points the practice route clicked (take_lobby_shots runs 15-17). The
arena's send panel: the page table (data order + the binary's paging), the planner's send plans (paging there and
back, toggles), and on ``in_match_arena.png`` the cells / chevrons / toggles measured from the pixels and the reads.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from bloonsim.match.actions import PlaceTower, SellTower, SendBloons, SetAimPoint, SetTargeting, UpgradeTower
from bloonsim.match.observation import TowerView
from bloonsim.screen.actuator import ActionPlanner, PlanError
from bloonsim.screen.calibrate import Calibration
from bloonsim.screen.geometry import FIELD_W_CANON, FrameGeometry, WindowInfo
from bloonsim.screen.layout import (SEND_BOTTOM, SEND_TOP, TABLET_REF_FIELD_PX, TABLET_REF_FRAME,
                                    TABLET_REF_PX_PER_CANON, HudLayout, get_layout, is_pending, send_page_table,
                                    tablet_layout)

LOBBY = Path(__file__).resolve().parents[2] / "screen_calibration" / "lobby"
if not (LOBBY / "in_match.png").is_file():  # a worktree: the screenshots live in the main checkout only
    LOBBY = Path(__file__).resolve().parents[4] / "screen_calibration" / "lobby"
LOADOUT = ("DartMonkey", "MortarTower", "DartlingGun", "TackTower")
#: window points the practice route clicked (tools/take_lobby_shots.py SHOP_CARDS, MORTAR_SET_TARGET)
SHOP_PT = ((172.0, 689.0), (248.0, 689.0), (322.0, 689.0), (401.0, 689.0))
SET_TARGET_PT = (293.0, 738.0)
PLANNER_BUTTONS = ("shop:0", "shop:1", "shop:2", "shop:3", "up:0", "up:1", "sell", "target", "aim", "power:0",
                   "power:1", "power:2")
PLANNER_TEXTS = ("cash", "income", "lives", "round", "targeting", "sell_value")
SEND_BUTTONS = ("send_panel", "send_page_left", "send_page_right", "toggle:camo", "toggle:regrow") + tuple(
    f"send:{k}" for k in SEND_TOP + SEND_BOTTOM)
#: measured on in_match_arena.png (frame px): the send cells' centres per visible (row, column), the chevrons, the
#: toggles (window point = half)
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


# ---------------------------------------------------------------------------------------------------------------
# the layout itself
# ---------------------------------------------------------------------------------------------------------------
def test_tablet_layout_resolves_every_planner_key_inside_the_frame(tmp_path):
    lay = get_layout("tablet")
    assert lay.name == "tablet" and not lay.provisional
    assert lay.options["use_hotkeys"] is False and lay.options["deselect"] == "escape"
    cal = _ref_calibration(lay)
    W, H = TABLET_REF_FRAME
    for key in PLANNER_BUTTONS + SEND_BUTTONS + ("quit",) + tuple(f"income_boost:{i}" for i in range(4)):
        bx, by, bw, bh = cal.resolved.button(key)
        x0, y0 = cal.geometry.canon_to_frame(bx, by)
        x1, y1 = cal.geometry.canon_to_frame(bx + bw, by + bh)
        assert 0 <= x0 < x1 <= W and 0 <= y0 < y1 <= H, key
        assert not is_pending(lay, key), key
    for key in PLANNER_TEXTS + ("timer", "income_boost_title", "send_camo_label", "opp_lives"):
        _spec, (x, y, w, h) = cal.resolved.text(key)
        fx0, fy0 = cal.geometry.canon_to_frame(x, y)
        fx1, fy1 = cal.geometry.canon_to_frame(x + w, y + h)
        assert 0 <= fx0 < fx1 <= W and 0 <= fy0 < fy1 <= H, key
    keys, words = (s.split("|") for s in lay.upgrade_closed_probe)
    assert keys == ["income_boost_title", "send_camo_label"] and words == ["Income Boost", "Camo"]
    assert all(lay.texts[k].words == (w,) for k, w in zip(keys, words))
    for path in (0, 1):
        cells = cal.resolved.cells(path)
        assert len(cells) == 4 and all(c[0] < d[0] for c, d in zip(cells, cells[1:]))
    # the shop cards and the Set Target box sit where the practice route clicked (window points, 2 px each)
    for i, pt in enumerate(SHOP_PT):
        assert cal.geometry.canon_to_screen(*cal.resolved.button_centre(f"shop:{i}")) == pytest.approx(pt, abs=5.0)
    assert cal.geometry.canon_to_screen(*cal.resolved.button_centre("aim")) == pytest.approx(SET_TARGET_PT, abs=5.0)
    # the arena's send panel: every set has a cell on its page; only ability / withdraw are pending
    assert lay.options["send_panel_always_open"] is True
    assert set(lay.options["send_pages"]) == set(SEND_TOP) | set(SEND_BOTTOM)
    for key in ("ability", "withdraw"):
        assert is_pending(lay, key), key
    lay.save(tmp_path / "tablet.json")
    assert HudLayout.load(tmp_path / "tablet.json").to_json() == lay.to_json()


def _est(towers, cash=650.0):
    obs = SimpleNamespace(tick=100, player=0, me=SimpleNamespace(cash=cash, income=75.0, powers=()),
                          my_board=SimpleNamespace(towers=towers, map_side="left"), send_menu=())
    return SimpleNamespace(observation=obs, hud=None)


def _clicks(steps):
    return [(s.pt, s.note) for s in steps if s.kind == "click"]


def test_planner_plans_tower_actions_on_the_tablet_layout(gd):
    from bloonsim.live.actuate import MemoryActionPlanner
    from bloonsim.screen.layout import sim_ui_layout

    cal = _ref_calibration()
    g = cal.geometry
    towers = (TowerView(1, "DartMonkey", 60.0, 120.0, 0, 0, "tower", "First", (), 140),
              TowerView(2, "MortarTower", 120.0, 250.0, 0, 0, "tower", "ManualActive", (), 600))
    est = _est(towers)
    planner = ActionPlanner(cal, gd, LOADOUT, ())

    def pt(key):
        return g.canon_to_screen(*cal.resolved.button_centre(key))

    steps = planner.plan(PlaceTower("MortarTower", 100.0, 200.0), est)
    assert [p for p, _ in _clicks(steps)] == [pt("shop:1"), g.side_to_screen("left", 100.0, 200.0)]
    assert pt("shop:1") == pytest.approx(SHOP_PT[1], abs=5.0)
    # a placed tower stays selected (arena match 2): Escape right after the placement click, before the check
    kinds = [(s.kind, s.key) for s in steps if s.kind in ("click", "key", "verify")]
    assert kinds[1:] == [("click", None), ("key", "escape"), ("verify", None)]
    assert cal.layout.options["place_selects"] is True and planner.place_selects()
    # a tablet calibration saved before the option existed (the calib_*.json files of 2026-11-02) still deselects
    from dataclasses import replace

    old = Calibration(cal.geometry, replace(cal.layout, options={k: v for k, v in cal.layout.options.items()
                                                                 if k != "place_selects"}), "mondrian", "left")
    assert ActionPlanner(old, gd, LOADOUT, ()).place_selects()
    mem_steps = MemoryActionPlanner(old, gd, LOADOUT, ()).plan(PlaceTower("MortarTower", 100.0, 200.0), est)
    keys = [s.kind for s in mem_steps if s.kind in ("click", "key", "verify")]
    assert keys == ["click", "click", "key", "verify"] and "tower_placed" in mem_steps[-1].note
    # place_selects off: no Escape
    off = Calibration(cal.geometry, replace(cal.layout, options={**cal.layout.options, "place_selects": False}),
                      "mondrian", "left")
    assert not any(s.kind == "key" for s in ActionPlanner(off, gd, LOADOUT, ()).plan(
        PlaceTower("MortarTower", 100.0, 200.0), est))
    assert not ActionPlanner(Calibration(cal.geometry, sim_ui_layout(), "mondrian", "left"), gd, LOADOUT,
                             ()).place_selects()  # the sim's UI: unchanged
    steps = planner.plan(UpgradeTower(2, 1), est)
    assert [p for p, _ in _clicks(steps)] == [g.side_to_screen("left", 120.0, 250.0), pt("up:1")]
    # the input steps carry their gaps (live-human-timing): no wait step after the Escape
    assert steps[-1].kind == "key" and steps[-1].key == "escape" and steps[-1].gap == "key"
    steps = planner.plan(SellTower(1), est)
    assert [p for p, _ in _clicks(steps)] == [g.side_to_screen("left", 60.0, 120.0), pt("sell")]
    steps = planner.plan(SetTargeting(1, "Strong"), est)
    clicks = _clicks(steps)
    assert clicks[0][0] == g.side_to_screen("left", 60.0, 120.0) and len(clicks) >= 2
    assert all(p == pt("target") for p, _ in clicks[1:])
    # the Mortar's aim (the live planner): select, Set Target, the field point, Escape
    mem = MemoryActionPlanner(cal, gd, LOADOUT, ())
    assert mem.can_aim_mortar()
    steps = mem.plan(SetAimPoint(2, 150.0, 90.0), est)
    assert [p for p, _ in _clicks(steps)] == [g.side_to_screen("left", 120.0, 250.0), pt("aim"),
                                              g.side_to_screen("left", 150.0, 90.0)]
    assert pt("aim") == pytest.approx(SET_TARGET_PT, abs=5.0)
    assert any(s.kind == "key" and s.key == "escape" for s in steps)
    # ability / withdraw are still pending: refused, never clicked somewhere
    with pytest.raises(PlanError, match="pending"):
        planner._press("ability", None, "ability")


# ---------------------------------------------------------------------------------------------------------------
# the arena's send panel
# ---------------------------------------------------------------------------------------------------------------
def test_send_page_table_follows_the_data_and_the_binary_paging():
    from bloonsim.screen.layout import _send_rows

    top, bottom = _send_rows()
    if top or bottom:  # the game data's BloonSets.json (absent in a bare checkout)
        assert (top, bottom) == (SEND_TOP, SEND_BOTTOM)
    t = send_page_table()
    assert len(t) == 25
    # page 0: the four columns the pregame frame shows (unlock rounds 2 / 4 / 6 / 8 on both rows)
    assert {k for k, v in t.items() if v[0] == 0} == set(SEND_TOP[:4]) | set(SEND_BOTTOM[:4])
    assert t["RedGroup1"] == (0, 0, 0) and t["WhiteSpaced1"] == (0, 1, 3)
    assert t["PinkGroup1"] == (1, 0, 0) and t["RainbowGroup1"] == (1, 1, 3)
    assert t["LeadGroup1"] == (2, 0, 0) and t["ZOMGSpaced1"] == (2, 1, 3) and t["BFBGroup1"] == (2, 0, 3)
    # the last page is clamped to columns 9..12: only ZOMGGroup1 is new there, in the last column
    assert [k for k, v in t.items() if v[0] == 3] == ["ZOMGGroup1"] and t["ZOMGGroup1"] == (3, 0, 3)


def _send_est(toggles=None, send_menu=()):
    est = _est(())
    est.observation.send_menu = send_menu
    est.hud = None if toggles is None else SimpleNamespace(toggles=toggles)
    return est


def test_planner_plans_sends_with_paging_and_toggles(gd):
    from bloonsim.live.actuate import MemoryActionPlanner

    cal = _ref_calibration()
    g = cal.geometry
    planner = ActionPlanner(cal, gd, LOADOUT, ())

    def pt(key):
        return g.canon_to_screen(*cal.resolved.button_centre(key))

    # page 0: one click on the cell, no opener (the panel is part of the arena HUD)
    steps = planner.plan(SendBloons("RedGroup1"), _send_est())
    assert _clicks(steps) == [(pt("send:RedGroup1"), "send RedGroup1")]
    assert pt("send:RedGroup1") == pytest.approx((701.0, 683.0), abs=1.0)
    # page 1: next page, the cell, previous page; the cash check comes after the page-back click
    opt = SimpleNamespace(bloonset="PinkGroup1", cost=90.0, camo_cost=198.0, regrow_cost=162.0)
    steps = planner.plan(SendBloons("PinkGroup1"), _send_est(send_menu=(opt,)))
    assert [p for p, _ in _clicks(steps)] == [pt("send_page_right"), pt("send:PinkGroup1"), pt("send_page_left")]
    assert pt("send:PinkGroup1") == pt("send:RedGroup1")  # same cell, one page right
    kinds = [s.kind for s in steps]
    assert kinds.index("verify") > max(i for i, s in enumerate(steps) if s.kind == "click")
    # page 3 (the clamped last page): three clicks there, three back
    steps = planner.plan(SendBloons("ZOMGGroup1"), _send_est())
    assert [p for p, _ in _clicks(steps)] == ([pt("send_page_right")] * 3 + [pt("send:ZOMGGroup1")]
                                              + [pt("send_page_left")] * 3)
    # page 2, bottom row
    steps = planner.plan(SendBloons("CeramicSpaced1"), _send_est())
    assert [p for p, _ in _clicks(steps)] == [pt("send_page_right")] * 2 + [pt("send:CeramicSpaced1")] + [
        pt("send_page_left")] * 2
    assert pt("send:CeramicSpaced1") == pt("send:BlueSpaced1")
    # toggles: known off -> on before the cell; known on -> off; unknown and not wanted -> untouched
    steps = planner.plan(SendBloons("GreenGroup1", camo=True), _send_est({"camo": False, "regrow": False}))
    assert _clicks(steps) == [(pt("toggle:camo"), "camo on"), (pt("send:GreenGroup1"), "send GreenGroup1")]
    steps = planner.plan(SendBloons("PinkGroup1", regrow=True), _send_est({"camo": True, "regrow": False}))
    assert [n for _, n in _clicks(steps)] == ["camo off", "regrow on", "send menu next page", "send PinkGroup1",
                                              "send menu previous page"]
    steps = planner.plan(SendBloons("YellowGroup1"), _send_est({"camo": None, "regrow": None}))
    assert [n for _, n in _clicks(steps)] == ["send YellowGroup1"]
    assert pt("toggle:camo") == pytest.approx((994.0, 682.5), abs=1.0)
    assert pt("toggle:regrow") == pytest.approx((994.0, 740.5), abs=1.0)
    # the live planner: the memory check replaces the cash check, after the page-back click
    mem = MemoryActionPlanner(cal, gd, LOADOUT, ())
    steps = mem.plan(SendBloons("PinkGroup1"), _send_est(send_menu=(opt,)))
    assert [n for _, n in _clicks(steps)] == ["send menu next page", "send PinkGroup1", "send menu previous page"]
    assert steps[-1].kind == "verify" and "send_queued PinkGroup1" in steps[-1].note


# ---------------------------------------------------------------------------------------------------------------
# the real screenshots
# ---------------------------------------------------------------------------------------------------------------
def _png(name: str):
    p = LOBBY / name
    if not p.is_file():
        pytest.skip(f"{p} not present (real-client screenshots are git-ignored)")
    from bloonsim.screen.imaging import load_png

    return load_png(p)


@pytest.fixture(scope="module")
def real_cal(art):
    from bloonsim.screen.calibrate import calibrate

    frame = _png("in_match.png")
    h, w = frame.shape[:2]
    return calibrate(frame, "mondrian", tablet_layout(), my_map_side="left", art=art,
                     window=WindowInfo(0.0, 0.0, w / 2.0, h / 2.0, 2.0))


def test_real_frame_calibration_finds_the_field_and_the_anchors(real_cal, tmp_path):
    cal = real_cal
    assert cal.field_scores["left"] > 0.7 and cal.field_scores.get("right_mirrored") == 1.0
    assert cal.geometry.screen_left_side == "left" and cal.my_map_side == "left"
    fx, fy = cal.geometry.canon_to_frame(*cal.geometry.field_origin["left"])
    assert (fx, fy) == pytest.approx(TABLET_REF_FIELD_PX, abs=1.0)
    assert 1.0 / cal.geometry.k == pytest.approx(TABLET_REF_PX_PER_CANON, rel=2e-3)
    # the mirrored field abuts ours at the frame centre
    rx, _ry = cal.geometry.canon_to_frame(*cal.geometry.field_origin["right"])
    assert rx == pytest.approx(TABLET_REF_FRAME[0] / 2.0, abs=1.5)
    assert set(cal.anchor_pos) == set(cal.layout.anchors)
    assert min(cal.anchor_scores.values()) > 0.85
    for name, spec in cal.layout.anchors.items():
        assert cal.anchor_pos[name] == pytest.approx(spec.pos, abs=2.0), name
    # round trip through the JSON file live.run loads
    cal.save(tmp_path / "calib.json")
    back = Calibration.load(tmp_path / "calib.json")
    assert back.geometry.window.backing_scale == 2.0 and back.geometry.window.w_pt == 1089.0
    for key in PLANNER_BUTTONS:
        assert back.resolved.button_centre(key) == pytest.approx(cal.resolved.button_centre(key)), key
    for i, pt in enumerate(SHOP_PT):
        assert _frame_px(back, f"shop:{i}") == pytest.approx((2 * pt[0], 2 * pt[1]), abs=10.0)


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
