"""Readers on synthetic frames: a hand-built scene drawn by the bloonsim UI with the real art, scaled, offset and
noised, then read back (calibration, HUD numbers / widgets, bloons, towers)."""

from __future__ import annotations

import numpy as np
import pytest

from bloonsim.screen.synth import SIM_UI_OCCLUDERS

pytestmark = pytest.mark.needs_game_data

MAP = "park"
BLOON_TYPES = ("Red", "Blue", "Green", "Yellow", "Pink", "Black", "White", "Zebra", "Lead", "Rainbow", "Ceramic")
OPP_TYPES = ("NinjaMonkey", "BombTower", "IceTower", "BananaFarm")


def _bloons_along_routes(sm, types, seed: int, start_id: int):
    """BloonViews spaced along the side's routes, on visible, un-occluded path points."""
    from bloonsim.match.observation import BloonView

    rng = np.random.default_rng(seed)
    out = []
    starts = sorted(sm.lookup.routes)
    k = 0
    for r_i, s in enumerate(starts):
        r = sm.lookup.routes[s]
        d = 30.0 + 7.0 * r_i
        while d < float(r.length) - 20 and k < len(types):
            xs, ys = r.positions_at(np.array([d], np.float32))
            x, y = float(xs[0]), float(ys[0])
            ok = 4 <= x < 236 and 4 <= y < 316 and not r.underground_mask(np.array([d], np.float32))[0]
            if ok:
                iy, ix = int(y), int(x)
                win = (slice(max(0, iy - 6), iy + 7), slice(max(0, ix - 6), ix + 7))
                ok = not sm.occluded[win].any() and not sm.extra_occluders[win].any()
            if ok and all((x - b.x) ** 2 + (y - b.y) ** 2 > 22 ** 2 for b in out):
                t = types[k]
                camo = bool(rng.random() < 0.3) and t != "Ceramic"
                out.append(BloonView(start_id + k, t, camo, False, x, y, s, d, float(r.length), None))
                k += 1
                d += 26.0
            else:
                d += 3.0
        if k >= len(types):
            break
    return out


@pytest.fixture(scope="module")
def models(gd, art):
    from bloonsim.screen.readers.field import FieldReader, SideModel, default_bloon_model

    bm = default_bloon_model()
    sms = {s: SideModel.build(gd, art, MAP, s, occluder_rects=SIM_UI_OCCLUDERS) for s in ("left", "right")}
    return {s: FieldReader(sms[s], bm) for s in sms}


@pytest.fixture(scope="module")
def scene(gd, art, renderer, models):
    from bloonsim.match.observation import PowerView
    from bloonsim.screen.synth import RotTower, free_spots, make_observation
    from bloonsim.ui.hud import UiState

    sm_l, sm_r = models["left"].model, models["right"].model
    avoid_l = sm_l.occluded | sm_l.path_mask
    avoid_r = sm_r.occluded | sm_r.path_mask
    (mx, my), = free_spots(gd, MAP, "left", "DartMonkey", 1, seed=4, avoid=avoid_l, avoid_radius=12)
    mine = (RotTower(7, "DartMonkey", mx, my, 2, 1, targeting="Strong", sell_value=345),)
    rng = np.random.default_rng(2)
    opp = []
    for k, (x, y) in enumerate(free_spots(gd, MAP, "right", "DartMonkey", len(OPP_TYPES), seed=11, avoid=avoid_r,
                                          avoid_radius=12, min_gap=40)):
        t = OPP_TYPES[k]
        combos = sorted(art.tower_states(t).keys())
        c = combos[int(rng.integers(len(combos)))]
        opp.append(RotTower(100 + k, t, x, y, int(c[0]), int(c[1]), targeting=None,
                            angle=float(rng.uniform(0, 360))))
    powers = (PowerView("TowerPower_Boost", 2, 12.0), PowerView("BloonPower_Boost", 0, 0.0),
              PowerView("TrackPower_RedHotSpikes", 3, 0.0))
    my_bloons = _bloons_along_routes(sm_l, BLOON_TYPES[::2], seed=1, start_id=1)
    opp_bloons = _bloons_along_routes(sm_r, BLOON_TYPES, seed=2, start_id=100)
    obs = make_observation(gd, cash=12345, lives=87, income=402, rnd=13, towers=mine, opp_towers=tuple(opp),
                           bloons=tuple(my_bloons), opp_bloons=tuple(opp_bloons), powers=powers)
    ui = UiState(selected_tower=7, camo_toggle=True)
    canvas = renderer.render(obs, ui)
    closed = renderer.render(obs, UiState())
    return obs, ui, canvas, closed


def _frame(canvas, scale=1.3, offset=(17, 33), noise=4.0, seed=1, jpeg=None):
    from bloonsim.screen.synth import Degrade, embed

    return embed(canvas, Degrade(scale, offset, (9, 9), noise=noise, seed=seed, jpeg_quality=jpeg))


def test_sim_ui_layout_mirrors_hud_buttons(scene, renderer):
    from bloonsim.screen.geometry import sim_ui_geometry
    from bloonsim.screen.layout import ResolvedLayout, sim_ui_layout
    from bloonsim.ui.hud import Hud
    from bloonsim.ui.render import Layout

    obs, ui, _c, _ = scene
    hud = Hud(renderer.assets, renderer.catalog, Layout())
    hud.observe(obs, ui)
    rl = ResolvedLayout(sim_ui_layout(), sim_ui_geometry())
    rename = {f"shop:{t}": f"shop:{i}" for i, t in enumerate(obs.me.loadout_towers)}
    rename.update({f"power:{p.power}": f"power:{i}" for i, p in enumerate(obs.me.powers)})
    checked = 0
    for b in hud.buttons(obs, ui):
        if b.key.startswith("speed:"):
            continue  # the simulator's speed buttons: no counterpart in the game
        key = rename.get(b.key, b.key)
        assert rl.button(key) == pytest.approx(tuple(float(v) for v in b.rect)), key
        checked += 1
    assert checked > 20


def test_calibration_recovers_geometry(scene):
    from bloonsim.screen.calibrate import Calibration, calibrate
    from bloonsim.screen.layout import sim_ui_layout

    frame, truth = _frame(scene[2])
    cal = calibrate(frame, MAP, sim_ui_layout(), my_map_side="left")
    assert cal.geometry.k == pytest.approx(truth.k, rel=0.01)
    for s in ("left", "right"):
        err = np.abs(np.subtract(cal.geometry.field_origin[s], truth.field_origin[s])).max() / 2.0
        assert err < 1.0, (s, err)  # side units
    assert cal.my_map_side == "left" and cal.opponent_map_side == "right"
    back = Calibration.from_json(cal.to_json())
    assert back.geometry.side_to_canon("right", 50, 60) == pytest.approx(cal.geometry.side_to_canon("right", 50, 60))


@pytest.mark.parametrize("scale,jpeg", [(1.0, None), (1.37, None), (0.8, 85)])
def test_hud_numbers(scene, scale, jpeg):
    from bloonsim.screen.calibrate import to_canon
    from bloonsim.screen.layout import ResolvedLayout, sim_ui_layout
    from bloonsim.screen.readers.hud import HudReader

    frame, geo = _frame(scene[2], scale=scale, noise=3.0, jpeg=jpeg)
    nums = HudReader(ResolvedLayout(sim_ui_layout(), geo)).numbers(to_canon(frame, geo))
    got = {k: v.value for k, v in nums.items()}
    assert got == {"cash": 12345, "lives": 87, "income": 402, "round": 13}


def test_hud_widgets(scene, gd):
    from bloonsim.screen.calibrate import to_canon
    from bloonsim.screen.layout import ResolvedLayout, sim_ui_layout
    from bloonsim.screen.readers.hud import HudReader

    frame, geo = _frame(scene[2])
    hr = HudReader(ResolvedLayout(sim_ui_layout(), geo))
    r = hr.read(to_canon(frame, geo), [s.name for s in gd.sends])
    assert r.upgrade is not None and r.upgrade.open and r.upgrade.tiers == (2, 1)
    assert r.upgrade.targeting == "Strong"
    p = {x.index: x for x in r.powers}
    assert p[0].cooldown_frac and p[0].cooldown_frac > 0.1 and p[0].enabled is False  # cooling down
    assert p[2].cooldown_frac == 0.0 and p[2].enabled
    assert r.toggles == {"camo": True, "regrow": False}
    state = {c.bloonset: c.state for c in r.sends}
    for d in gd.sends:
        if d.name in state and d.effective_unlock_round(gd.rules) > 13:
            assert state[d.name] == "locked", d.name
    assert sum(v == "live" for v in state.values()) >= 5
    frame2, geo2 = _frame(scene[3])
    u = HudReader(ResolvedLayout(sim_ui_layout(), geo2)).upgrade_panel(to_canon(frame2, geo2))
    assert u is not None and not u.open


def test_bloon_detection(scene, models):
    from bloonsim.screen.calibrate import to_canon
    from bloonsim.screen.evaluate import DetectionScore, score_bloons
    from bloonsim.screen.readers.field import field_crop_canon, field_crop_unit
    from bloonsim.screen.readers.towers import tower_body_mask

    obs = scene[0]
    # the unselected frame: a selected tower's translucent range disc floods the residual (docs/io/README.md)
    frame, geo = _frame(scene[3])
    canon = to_canon(frame, geo)
    total = DetectionScore()
    for board in (obs.my_board, obs.opponent_board):
        fr = models[board.map_side]
        cf = field_crop_canon(canon, geo.field_origin[board.map_side])
        dets = fr.detect_bloons(field_crop_unit(cf), cf, exclude=tower_body_mask(board.towers))
        total.add(score_bloons(board.bloons, dets))
        for d in dets:
            assert d.route in fr.model.lookup.routes and 0 <= d.distance <= max(fr.model.lookup.lengths)
    assert total.truth >= 14
    # regression guards a little below the measured values (recall .88, precision .83, type .87, 0.8 u)
    assert total.recall >= 0.8 and total.precision >= 0.75, total.summary()
    assert total.type_accuracy >= 0.8 and total.mean_pos_err < 2.0, total.summary()


def test_tower_identification(scene, models):
    from bloonsim.screen.calibrate import to_canon
    from bloonsim.screen.readers.field import field_crop_canon, field_crop_unit
    from bloonsim.screen.readers.towers import TowerReader

    obs = scene[0]
    frame, geo = _frame(scene[2])
    cf = field_crop_canon(to_canon(frame, geo), geo.field_origin["right"])
    cu = field_crop_unit(cf)
    fr = models["right"]
    dets = TowerReader().detect(cu, fr.residual(cu), cf, types=set(OPP_TYPES), exclude=fr.model.extra_occluders)
    ok = 0
    for tv in obs.opponent_board.towers:
        best = min(dets, key=lambda d: (d.x - tv.x) ** 2 + (d.y - tv.y) ** 2)
        if (best.x - tv.x) ** 2 + (best.y - tv.y) ** 2 < 36 and best.type_name == tv.type_name:
            ok += 1
    assert ok >= len(OPP_TYPES) - 1, [(d.type_name, round(d.x), round(d.y)) for d in dets]
