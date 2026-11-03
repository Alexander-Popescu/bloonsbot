"""[live-layout] The real client's tablet HUD layout (``screen.layout.tablet_layout``) and its calibration.

The pure tests build the reference geometry from the layout's own constants (no PNG). The PNG tests read the
real-client screenshots of 2026-11-02 in the main checkout's ``screen_calibration/lobby/`` (git-ignored: skipped
when absent) and check what was measured: anchors, the field match, the calibration's JSON round trip, the Set
Target and shop card centres against the points the practice route clicked (take_lobby_shots runs 15-17).
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from bloonsim.match.actions import PlaceTower, SellTower, SendBloons, SetAimPoint, SetTargeting, UpgradeTower
from bloonsim.match.observation import TowerView
from bloonsim.screen.actuator import ActionPlanner, PlanError
from bloonsim.screen.calibrate import Calibration
from bloonsim.screen.geometry import FIELD_W_CANON, FrameGeometry, WindowInfo
from bloonsim.screen.layout import (TABLET_REF_FIELD_PX, TABLET_REF_FRAME, TABLET_REF_PX_PER_CANON, HudLayout,
                                    get_layout, is_pending, tablet_layout)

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
    for key in PLANNER_BUTTONS + ("quit",) + tuple(f"income_boost:{i}" for i in range(4)):
        bx, by, bw, bh = cal.resolved.button(key)
        x0, y0 = cal.geometry.canon_to_frame(bx, by)
        x1, y1 = cal.geometry.canon_to_frame(bx + bw, by + bh)
        assert 0 <= x0 < x1 <= W and 0 <= y0 < y1 <= H, key
        assert not is_pending(lay, key), key
    for key in PLANNER_TEXTS + ("timer", "income_boost_title"):
        _spec, (x, y, w, h) = cal.resolved.text(key)
        fx0, fy0 = cal.geometry.canon_to_frame(x, y)
        fx1, fy1 = cal.geometry.canon_to_frame(x + w, y + h)
        assert 0 <= fx0 < fx1 <= W and 0 <= fy0 < fy1 <= H, key
    assert lay.upgrade_closed_probe[0] in lay.texts
    for path in (0, 1):
        cells = cal.resolved.cells(path)
        assert len(cells) == 4 and all(c[0] < d[0] for c, d in zip(cells, cells[1:]))
    # the shop cards and the Set Target box sit where the practice route clicked (window points, 2 px each)
    for i, pt in enumerate(SHOP_PT):
        assert cal.geometry.canon_to_screen(*cal.resolved.button_centre(f"shop:{i}")) == pytest.approx(pt, abs=5.0)
    assert cal.geometry.canon_to_screen(*cal.resolved.button_centre("aim")) == pytest.approx(SET_TARGET_PT, abs=5.0)
    # the send panel, its toggles and every send cell are pending; JSON round trip
    for key in ("send_panel", "send:RedGroup1", "toggle:camo", "toggle:regrow", "ability"):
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
    steps = planner.plan(UpgradeTower(2, 1), est)
    assert [p for p, _ in _clicks(steps)] == [g.side_to_screen("left", 120.0, 250.0), pt("up:1")]
    assert steps[-2].kind == "key" and steps[-2].key == "escape"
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
    # the arena's send panel is not measured: a send is refused, never clicked somewhere
    with pytest.raises(PlanError, match="pending"):
        planner.plan(SendBloons("RedGroup1"), est)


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
