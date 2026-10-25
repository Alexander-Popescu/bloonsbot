"""Battles TV screen states, click map and scene index (branch ``btv-screenstate``; design
``docs/live/BATTLES_TV_AUTORECORD_2026-10-25.md`` section 4).

Every screenshot here is synthetic: a textured background with the game's own sprites from ``assets_local/``
alpha-composited at a planted position and scale, plus noise. Nothing captures the screen, clicks or launches the
game. Today only the gameplay atlases are extracted (``assets_local/hud``); the menu atlases (``lobby_screen``,
``shared_sheet``, ``main_menu``) appear after the coordinator's D0 dump. Tests that need those sprites skip without
them; the ``stand_in`` tests run the same menu-state logic with distinct real hud sprites standing in for the
missing menu art (the real sprite is used as soon as it is extracted).
"""

from __future__ import annotations

import json

import numpy as np
import pytest

from bloonsim.btv import clickmap as cmod
from bloonsim.btv import screenstate as ss
from bloonsim.btv import templates_index as ti
from bloonsim.btv.clickmap import ClickEntry, ClickMap, ClickMapError, DenyRegion, WindowSize
from bloonsim.btv.templates_index import ForbiddenTemplate, TemplateRef
from bloonsim.screen.geometry import WindowInfo
from bloonsim.screen.imaging import add_noise, alpha_blit, resize

SCALES = (0.8, 1.0, 1.25)
W0, H0 = 960, 640  # canonical logical screen

# distinct real hud sprites standing in for menu art that only the D0 dump extracts
STAND_INS = {
    "lobby_screen/battles_tv_icon": "supply_drop_icon",
    "lobby_screen/play_icon": "towers_icon",
    "lobby_screen/weekly_icon": "hourglass_icon",
    "lobby_screen/back_icon": "info_icon",
    "leaderboard_global_icon": "cloud_icon_small",
    "leaderboard_friends_icon": "link_icon",
    "leaderboard_local_icon": "lives_icon",
    "shared_sheet/loading_spinner_shared": "signal_full",
    "lobby_screen/join_battle_icon": "sabotage_icon",
    "lobby_screen/create_battle_icon": "phoenix_icon",
    "main_menu/icon_championship": "battlescore_icon",
    "lobby_screen/assault_icon": "bads_icon",
    "lobby_screen/ready_icon": "in_game_pop_ups/ready_icon",
}


# ------------------------------------------------------------------------------------------------------------------
# fixtures and helpers
# ------------------------------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def art():
    from bloonsim.screen.art import default_art

    a = default_art()
    if not a.available:
        pytest.skip("assets_local/ not extracted")
    return a


@pytest.fixture(scope="module")
def real(art):
    return ss.ArtTemplates(art)


class StandIns:
    """Real art where it is extracted, else the stand-in hud sprite of :data:`STAND_INS`."""

    def __init__(self, real: ss.ArtTemplates) -> None:
        self.real = real

    def get(self, ref: TemplateRef):
        v = self.real.get(ref)
        if v is not None:
            return v
        alt = STAND_INS.get(TemplateRef(ref.name, ref.atlas, ref.font).key)
        return None if alt is None else self.real.get(TemplateRef.parse(alt))


@pytest.fixture(scope="module")
def stand(real):
    return StandIns(real)


@pytest.fixture(scope="module")
def det_real(real):
    return ss.Detector(templates=real)


@pytest.fixture(scope="module")
def det_stand(stand):
    return ss.Detector(templates=stand)


def background(w: int, h: int, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    base = np.stack([60 + 50 * xx / w, 70 + 40 * yy / h, 110 + 25 * np.sin(xx / 41.0) * np.cos(yy / 53.0)], -1)
    for _ in range(7):
        x0, y0 = int(rng.integers(0, w - 60)), int(rng.integers(0, h - 60))
        ww, hh = int(rng.integers(40, w // 3)), int(rng.integers(30, h // 3))
        base[y0:y0 + hh, x0:x0 + ww] += rng.normal(0, 16, 3).astype(np.float32)
    return np.clip(base, 0, 255).astype(np.uint8)


def compose(src, placements, s: float, *, seed: int = 0, noise: float = 5.0, size=None, sprite_scale=None):
    """Frame of ``size`` (default the canonical screen times ``s``) with each ``(key, cx, cy)`` sprite (canonical
    centre) drawn at ``sprite_scale`` (default ``s``). Returns (frame, {key: planted rect in frame px})."""
    ss_ = s if sprite_scale is None else sprite_scale
    W, H = size or (int(round(W0 * s)), int(round(H0 * s)))
    frame = background(W, H, seed)
    rects = {}
    for key, cx, cy in placements:
        ref = TemplateRef.parse(key)
        rgba = src.get(ref)
        assert rgba is not None, key
        tw, th = int(round(rgba.shape[1] * ref.sx * ss_)), int(round(rgba.shape[0] * ref.sy * ss_))
        t = resize(rgba, (tw, th), "bilinear")
        x, y = int(round(cx * s - tw / 2)), int(round(cy * s - th / 2))  # layout follows the frame
        alpha_blit(frame, t, x, y)
        rects.setdefault(key, []).append((x, y, tw, th))
    return add_noise(frame, noise, np.random.default_rng(seed + 1)), rects


def centre(r):
    return r[0] + r[2] / 2.0, r[1] + r[3] / 2.0


HUD = [("in_game_hud/blue_hud_bg", 480, 90), ("in_game_hud/pause_icon", 330, 590),
       ("in_game_hud/home_icon", 420, 590), ("in_game_hud/ff_icon", 510, 590)]
WF = ss.WORD_FONT
LAYOUTS = {
    ss.SPECTATING: HUD,
    ss.END_GAME: HUD + [("in_game_pop_ups/winner_banner", 480, 250), ("in_game_pop_ups/loser_banner", 480, 350),
                        ("in_game_pop_ups/home_icon", 480, 450)],
    ss.POPUP: HUD + [("in_game_hud/close_button", 720, 220), ("in_game_pop_ups/ready_icon", 480, 420)],
    ss.DISCONNECT: [("in_game_hud/connection_broken_icon", 480, 280), ("in_game_pop_ups/ready_icon", 480, 460)],
    ss.MAIN_MENU: [("lobby_screen/battles_tv_icon", 150, 300), ("lobby_screen/play_icon", 150, 420),
                   ("lobby_screen/weekly_icon", 150, 540), ("lobby_screen/join_battle_icon", 800, 300),
                   ("lobby_screen/create_battle_icon", 800, 420)],
    ss.LEADERBOARD: [("leaderboard_global_icon", 300, 80), ("leaderboard_friends_icon", 420, 80),
                     ("leaderboard_local_icon", 540, 80), ("lobby_screen/back_icon", 70, 590)],
    ss.SPECTATE_WAIT: [("lobby_screen/back_icon", 70, 590), ("shared_sheet/loading_spinner_shared", 480, 320)],
    ss.LOADING: [("shared_sheet/loading_spinner_shared", 480, 320)],
    ss.PLAYER_STATS: [("lobby_screen/back_icon", 70, 590), (f"word:{WF}:Matches", 700, 560)],
    ss.REPLAY_LIST: [("lobby_screen/back_icon", 70, 590), (f"word:{WF}:Popular", 300, 70),
                     (f"word:{WF}:Recent", 520, 70)],
    ss.LOGIN: [(f"word:{WF}:Sign In", 480, 300)],
}
HUD_STATES = (ss.SPECTATING, ss.END_GAME, ss.POPUP, ss.DISCONNECT)
MENU_STATES = (ss.MAIN_MENU, ss.LEADERBOARD, ss.PLAYER_STATS, ss.REPLAY_LIST, ss.SPECTATE_WAIT, ss.LOADING, ss.LOGIN)


def need(src, keys):
    for k in keys:
        if src.get(TemplateRef.parse(k)) is None:
            pytest.skip(f"{k} not extracted (assets_local; menu atlases come with the D0 dump)")


# ------------------------------------------------------------------------------------------------------------------
# templates_index: scene JSON -> sprites, and the no-medal rule
# ------------------------------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def uilayout():
    r = ti.find_uilayout_root()
    if r is None:
        pytest.skip("game_data/Assets/JSON/UILayout absent")
    return r


def test_scene_index_main_menu_and_battles_tv(uilayout):
    idx = ti.build_index(uilayout, ("Main Menu", "Battles TV"))
    b = idx["Main Menu/battles_tv_button"]
    assert (b.key.name, b.key.atlas) == ("battles_tv_icon", "lobby_screen")
    assert (b.body.name, b.body.atlas) == ("large_button_tab_left", "lobby_screen")
    assert b.key.offset_px == (-184.0, -4.0)
    assert "yellow_button_flash" not in b.templates and "button_tab_shine" not in b.templates
    assert b.templates[0] == "battles_tv_icon"
    pp = idx["Battles TV/play_pause_button"]
    assert pp.key.name == "pause_icon"  # play_icon is hidden at rest
    ff = idx["Battles TV/fast_forward_button"]
    assert ff.body.name == "round_button" and abs(ff.body.sx - 0.7) < 1e-6 and ff.key.name == "ff_icon"
    assert "Main Menu/_helicopter" not in idx  # animation parts are not buttons
    assert idx["Main Menu/back_button"].key_ref == TemplateRef("back_icon", "lobby_screen")


def test_scene_index_never_holds_medal_badge_prestige_or_flag_art(uilayout):
    idx = ti.build_index(uilayout, ti.DEFAULT_FOLDERS)
    names = ti.all_template_names(idx)
    assert names and not [n for n in names if ti.is_forbidden(n)]
    assert not [s for b in idx.values() for s in b.sprites if ti.is_forbidden(s.name, s.atlas)]
    assert "Leaderboards/gold_prestige" not in idx and "Leaderboards/local_gold_flag" not in idx
    assert not [k for k in idx if ti.is_forbidden(k.split("/", 1)[1])]  # prestige_header_image: neutral sprites
    assert ti.button("Leaderboards/prestige_header_image", uilayout) is None
    assert "Leaderboards/global_button" in idx
    # every scene of the whole UILayout tree: the filter holds everywhere
    folders = sorted(p.name for p in uilayout.iterdir() if p.is_dir())
    every = ti.build_index(uilayout, folders)
    assert not [n for n in ti.all_template_names(every) if ti.is_forbidden(n)]


@pytest.mark.parametrize("name,atlas", [("badge_gold_prestige", "reward_badges"), ("medal_icon_small", None),
                                        ("flag_argentina", "championship_flags"), ("whatever", "large_badges"),
                                        ("prestige_banner", None), ("quit_flag", "in_game_hud")])
def test_template_ref_refuses_forbidden_art(name, atlas):
    with pytest.raises(ForbiddenTemplate):
        TemplateRef(name, atlas)


def test_no_default_table_names_forbidden_art():
    refs = [r for sp in ss.DEFAULT_STATES.values() for r in sp.refs()]
    refs += [r for st in ss.DEFAULT_BUTTONS.values() for b in st.values() for r in b.templates]
    refs += [d.template for d in ss.DENY]
    assert refs and not [r for r in refs if not r.is_word and ti.is_forbidden(r.name, r.atlas)]


def test_static_tables_match_the_scene_files(uilayout):
    idx = ti.build_index(uilayout, ti.DEFAULT_FOLDERS)
    for st, bs in ss.DEFAULT_BUTTONS.items():
        for name, spec in bs.items():
            if spec.scene:
                assert idx[spec.scene].key_ref == spec.templates[0], (st, name)
    for d in ss.DENY:
        assert idx[d.scene].key_ref == d.template, d.scene
    expected = {"play_button", "quick_play_button", "join_battle_button", "create_battle_button", "arena_button",
                "arena_button_left", "arena_button_right", "assault_mode_button", "assault_mode_button_flip"}
    assert {d.scene.split("/", 1)[1] for d in ss.DENY} == expected


@pytest.mark.parametrize("s", ["in_game_hud/play_icon", "play_icon", "in_game_hud/round_button@0.7",
                               "lobby_screen/leaderboard_header@43.5x1", f"word:{WF}:Sign In"])
def test_template_ref_round_trip(s):
    assert TemplateRef.parse(s).key == s
    assert TemplateRef.parse(TemplateRef.parse(s).key) == TemplateRef.parse(s)


def test_spec_tables_round_trip_json():
    d = json.loads(json.dumps(ss.specs_to_json()))
    states, buttons = ss.specs_from_json(d)
    assert states == ss.DEFAULT_STATES
    assert buttons == ss.DEFAULT_BUTTONS


# ------------------------------------------------------------------------------------------------------------------
# detector
# ------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("s", SCALES)
@pytest.mark.parametrize("state", HUD_STATES)
def test_hud_states_classified_at_all_scales(det_real, real, state, s):
    lay = LAYOUTS[state]
    need(real, [k for k, _x, _y in lay])
    frame, _ = compose(real, lay, s, seed=10 * HUD_STATES.index(state) + SCALES.index(s))
    d = det_real.detect(frame)
    assert d.state == state, (d.reason, d.candidates, sorted(d.found))
    json.dumps(d.to_json())


@pytest.mark.parametrize("s", SCALES)
@pytest.mark.parametrize("state", MENU_STATES)
def test_menu_states_classified_with_real_art(det_real, real, state, s):
    lay = LAYOUTS[state]
    need(real, [k for k, _x, _y in lay])
    frame, _ = compose(real, lay, s, seed=7)
    d = det_real.detect(frame)
    assert d.state == state, (d.reason, d.candidates, sorted(d.found))


@pytest.mark.parametrize("s", SCALES)
@pytest.mark.parametrize("state", MENU_STATES)
def test_menu_states_classified_stand_in(det_stand, stand, state, s):
    lay = LAYOUTS[state]
    need(stand, [k for k, _x, _y in lay])
    frame, _ = compose(stand, lay, s, seed=11)
    d = det_stand.detect(frame)
    assert d.state == state, (d.reason, d.candidates, sorted(d.found))


@pytest.mark.parametrize("sprite_scale", [0.86, 1.18])
def test_sprites_off_the_guessed_ui_scale_are_found(det_real, real, sprite_scale):
    lay = LAYOUTS[ss.SPECTATING]
    need(real, [k for k, _x, _y in lay])
    frame, _ = compose(real, lay, 1.0, sprite_scale=sprite_scale, size=(W0, H0), seed=3)
    assert det_real.detect(frame).state == ss.SPECTATING


def test_frame_without_known_sprites_is_unknown(det_stand, real):
    frame = add_noise(background(W0, H0, 5), 5.0, np.random.default_rng(5))
    d = det_stand.detect(frame)
    assert d.state == ss.UNKNOWN and not d.candidates
    other, _ = compose(real, [("tack_shooter_icon", 480, 320), ("cash_icon", 200, 200)], 1.0, seed=6)
    assert det_stand.detect(other).state == ss.UNKNOWN


def test_two_complete_states_tie_to_unknown(det_stand, stand):
    lay = LAYOUTS[ss.MAIN_MENU] + [("leaderboard_global_icon", 480, 100), ("lobby_screen/back_icon", 480, 590)]
    need(stand, [k for k, _x, _y in lay])
    frame, _ = compose(stand, lay, 1.0, seed=8)
    d = det_stand.detect(frame)
    assert d.state == ss.UNKNOWN and d.reason.startswith("tie") and set(d.candidates) >= {ss.MAIN_MENU,
                                                                                         ss.LEADERBOARD}


def test_shared_back_icon_alone_is_no_list_screen(det_stand, stand):
    lay = [("lobby_screen/back_icon", 70, 590)]
    need(stand, [k for k, _x, _y in lay])
    frame, _ = compose(stand, lay, 1.0, seed=9)
    d = det_stand.detect(frame)
    assert d.state == ss.UNKNOWN  # REPLAY_LIST / PLAYER_STATS need their words, SPECTATE_WAIT its spinner


def test_specs_are_data(det_real, real):
    """A corrected table (D2) is a JSON change: here SPECTATING redefined to need the home icon too."""
    lay = [k for k in LAYOUTS[ss.SPECTATING] if k[0] != "in_game_hud/home_icon"]
    need(real, [k for k, _x, _y in lay])
    frame, _ = compose(real, lay, 1.0, seed=12)
    d = json.loads(json.dumps(ss.specs_to_json()))
    d["states"][ss.SPECTATING]["groups"].append(["in_game_hud/home_icon"])
    states, _b = ss.specs_from_json(d)
    assert ss.Detector(states, real).detect(frame).state == ss.UNKNOWN
    assert det_real.detect(frame).state == ss.SPECTATING


def test_spectating_locates_both_fields(art, real):
    if art.map_side("park", "left") is None:
        pytest.skip("map art absent")
    W, H = 1000, 760
    frame = background(W, H, 13)
    for side, x in (("left", 12), ("right", 508)):
        frame[20:660, x:x + 480] = art.map_side("park", side)
    for key, cx, cy in [("in_game_hud/blue_hud_bg", 500, 90), ("in_game_hud/pause_icon", 470, 712)]:
        rgba = real.get(TemplateRef.parse(key))
        alpha_blit(frame, rgba, int(cx - rgba.shape[1] / 2), int(cy - rgba.shape[0] / 2))
    frame = add_noise(frame, 3.0, np.random.default_rng(13))
    d = ss.Detector(templates=real).detect(frame, map_name="park")
    assert d.state == ss.SPECTATING, (d.reason, sorted(d.found))
    assert d.fields is not None, d.fields_error
    assert abs(d.fields.field_origin["left"][0] - 12) < 3 and abs(d.fields.field_origin["right"][0] - 508) < 3


# ------------------------------------------------------------------------------------------------------------------
# discovery
# ------------------------------------------------------------------------------------------------------------------

def _win(frame, bs=2.0, x=100.0, y=50.0):
    return WindowInfo(x, y, frame.shape[1] / bs, frame.shape[0] / bs, bs, 42, "BTDB-Steam", "Bloons TD Battles")


@pytest.mark.parametrize("s", [0.8, 1.25])
def test_discovery_main_menu_click_map_and_denylist(stand, s, tmp_path):
    lay = LAYOUTS[ss.MAIN_MENU] + [("lobby_screen/play_icon", 150, 180)]  # play + quick play: two matches
    need(stand, [k for k, _x, _y in lay])
    shots = []
    for seed in (21, 22):
        frame, rects = compose(stand, lay, s, seed=seed)
        shots.append((frame, _win(frame)))
    det = ss.Detector(templates=stand)
    disc = ss.discover(shots, detector=det, scenes={})
    assert [d.state for d in disc.detections] == [ss.MAIN_MENU, ss.MAIN_MENU]
    cm = disc.click_map
    for button, key in (("battles_tv", "lobby_screen/battles_tv_icon"), ("leaderboards", "lobby_screen/weekly_icon")):
        e = cm.get(ss.MAIN_MENU, button)
        assert e is not None and e.template == key and e.score >= 0.6
        (px, py), (qx, qy) = e.centre_px(), centre(rects[key][0])
        assert abs(px - qx) <= 2.0 and abs(py - qy) <= 2.0, (button, (px, py), (qx, qy))
        assert e.frame_size == (shots[0][0].shape[1], shots[0][0].shape[0]) and e.window.backing_scale == 2.0
        assert abs(e.x - e.rect_px()[0] / 2.0) < 1e-9  # window points = frame px / backing scale
    assert ss.MAIN_MENU not in disc.missing
    # every matchmaking button is denylisted, both play icons included
    by_tpl: dict[str, list[DenyRegion]] = {}
    for r in cm.denylist:
        by_tpl.setdefault(r.template, []).append(r)
    assert len(by_tpl["lobby_screen/play_icon"]) == 2
    assert "lobby_screen/join_battle_icon" in by_tpl and "lobby_screen/create_battle_icon" in by_tpl
    for key in ("lobby_screen/play_icon", "lobby_screen/join_battle_icon", "lobby_screen/create_battle_icon"):
        for r in rects[key]:
            cx, cy = centre(r)
            assert cm.denied(cx / 2.0, cy / 2.0, state=ss.MAIN_MENU) is not None, key
    assert cm.target(ss.MAIN_MENU, "battles_tv") is cm.get(ss.MAIN_MENU, "battles_tv")
    assert not cm.approved
    # the saved map loads back for this window and is refused for another size
    p = cm.save(tmp_path / "click_map.json")
    fs = shots[0][0].shape[1], shots[0][0].shape[0]
    back = cmod.load(p, frame_size=fs, window=shots[0][1])
    assert back.get(ss.MAIN_MENU, "battles_tv") == cm.get(ss.MAIN_MENU, "battles_tv")
    with pytest.raises(ClickMapError):
        cmod.load(p, frame_size=(fs[0] + 10, fs[1]))


@pytest.mark.parametrize("s", [0.8, 1.0])
def test_discovery_spectator_hud(real, s):
    lay = LAYOUTS[ss.SPECTATING]
    need(real, [k for k, _x, _y in lay])
    frame, rects = compose(real, lay, s, seed=31)
    disc = ss.discover([(frame, _win(frame, bs=1.0))], detector=ss.Detector(templates=real), scenes={})
    cm = disc.click_map
    for button, key in (("home", "in_game_hud/home_icon"), ("fast_forward", "in_game_hud/ff_icon"),
                        ("pause", "in_game_hud/pause_icon")):
        e = cm.get(ss.SPECTATING, button)
        assert e is not None, (button, disc.missing)
        (px, py), (qx, qy) = e.centre_px(), centre(rects[key][0])
        assert abs(px - qx) <= 2.0 and abs(py - qy) <= 2.0, (button, (px, py), (qx, qy))
    assert disc.missing.get(ss.SPECTATING) == ["play"]  # not on screen (the replay is running)


@pytest.mark.parametrize("s", [0.8, 1.25])
def test_flat_silhouette_buttons_popup_ok_and_no(real, s):
    """``ready_icon`` / ``quit_icon`` are one-colour silhouettes (no luma structure inside the alpha): they are
    matched by shape against their button. A confirmation popup with only these two buttons is a POPUP, and both
    buttons are discovered on their bodies (scene offsets of ``ingame_ok_button`` / ``ingame_no_button``)."""
    lay = HUD + [("button_tab_right", 560, 430), ("in_game_pop_ups/ready_icon", 560 + 76, 430 - 4),
                 ("button_tab_left", 360, 430), ("in_game_pop_ups/quit_icon", 360 - 84, 430 - 4)]
    need(real, [k for k, _x, _y in lay])
    frame, rects = compose(real, lay, s, seed=35)
    det = ss.Detector(templates=real)
    assert det.detect(frame).state == ss.POPUP
    disc = ss.discover([frame], detector=det, scenes={})
    for button, key in (("ok", "in_game_pop_ups/ready_icon"), ("no", "in_game_pop_ups/quit_icon")):
        e = disc.click_map.get(ss.POPUP, button)
        assert e is not None, (button, disc.missing)
        (px, py), (qx, qy) = e.centre_px(), centre(rects[key][0])
        assert abs(px - qx) <= 2.0 and abs(py - qy) <= 2.0, (button, (px, py), (qx, qy))


def test_session_call_forms(real, tmp_path):
    """``bloonsim/btv/session.py`` calls ``Detector().detect(frame).state`` and, in D3 ``--discover``,
    ``discover(frame, state=<state>, click_map=<path>)``, expecting the file to be created / extended."""
    lay = LAYOUTS[ss.SPECTATING]
    need(real, [k for k, _x, _y in lay])
    frame, rects = compose(real, lay, 1.0, seed=33)
    assert ss.Detector().detect(frame).state == ss.SPECTATING
    p = tmp_path / "btv" / "click_map.json"
    # an approved map from D2 with the window's backing scale; D3 adds the spectator buttons to it
    cm = ClickMap(approved_flag=True, approved_by="approved after D2")
    fs = (frame.shape[1], frame.shape[0])
    cm.set(ss.MAIN_MENU, "battles_tv", ClickEntry(10, 10, 20, 20, "lobby_screen/battles_tv_icon", 0.9, fs,
                                                  WindowSize(fs[0] / 2, fs[1] / 2, 2.0)))
    cm.save(p)
    disc = ss.discover(frame, state=ss.SPECTATING, click_map=p, detector=ss.Detector(templates=real))
    back = cmod.load(p, frame_size=fs)
    e = back.get(ss.SPECTATING, "home")
    assert e is not None and e.window.backing_scale == 2.0  # the window came from the existing map
    (px, py), (qx, qy) = e.centre_px(), centre(rects["in_game_hud/home_icon"][0])
    assert abs(px - qx) <= 2.0 and abs(py - qy) <= 2.0
    assert back.approved and "SPECTATING.home" in back.added_after_approval
    assert disc.detections[0].state == ss.SPECTATING
    # a fresh path is created
    p2 = tmp_path / "new" / "click_map.json"
    ss.discover(frame, state=ss.UNKNOWN, click_map=p2, detector=ss.Detector(templates=real))
    assert cmod.load(p2).get(ss.SPECTATING, "pause") is not None and not cmod.load(p2).approved


def test_deny_region_covers_the_button_body(real, stand):
    """With the body's art, the deny region is the whole button: the scene's body placed around the found icon."""
    body = real.get(TemplateRef.parse("in_game_pop_ups/button_tab_left"))
    if body is None:
        pytest.skip("button_tab_left absent")
    src = ss.DictTemplates({"lobby_screen/large_button_tab_left": body}, fallback=stand)
    need(src, ["lobby_screen/play_icon"])
    key = ti.SceneSprite("play_icon", "lobby_screen", -40.0, -2.0)
    bod = ti.SceneSprite("large_button_tab_left", "lobby_screen", 0.0, 0.0)
    scenes = {"Main Menu/play_button": ti.SceneButton("Main Menu/play_button", (bod, key), key, bod)}
    frame, rects = compose(src, [("lobby_screen/large_button_tab_left", 480, 320),
                                 ("lobby_screen/play_icon", 480 - 80, 320 - 4)], 1.0, seed=41)
    deny = (ss.DenySpec("Main Menu/play_button", TemplateRef("play_icon", "lobby_screen")),)
    disc = ss.discover([frame], detector=ss.Detector(templates=src), deny=deny, scenes=scenes,
                       buttons={})
    regs = [r for r in disc.click_map.denylist if r.template == "lobby_screen/play_icon"]
    assert regs
    bx, by, bw, bh = rects["lobby_screen/large_button_tab_left"][0]
    r = max(regs, key=lambda r: r.score)
    assert r.x <= bx + 3 and r.y <= by + 3 and r.x + r.w >= bx + bw - 3 and r.y + r.h >= by + bh - 3


def test_discovery_refuses_mixed_sizes(stand):
    a = background(W0, H0, 1)
    b = background(W0 + 4, H0, 1)
    with pytest.raises(ClickMapError):
        ss.discover([a, b], detector=ss.Detector(templates=stand), scenes={})


def test_overlay(stand, tmp_path):
    lay = LAYOUTS[ss.MAIN_MENU]
    need(stand, [k for k, _x, _y in lay])
    frame, _ = compose(stand, lay, 1.0, seed=51)
    det = ss.Detector(templates=stand)
    disc = ss.discover([frame], detector=det, scenes={})
    img = ss.draw_overlay(frame, disc.detections[0], disc.click_map)
    assert img.shape == frame.shape and not np.array_equal(img, frame)
    assert ss.write_overlay(tmp_path / "o" / "overlay.png", frame, disc.detections[0], disc.click_map).is_file()


# ------------------------------------------------------------------------------------------------------------------
# rows (list screens)
# ------------------------------------------------------------------------------------------------------------------

def _list_panel(n=8, pitch=60, top=110, left=100, width=600, seed=61):
    rng = np.random.default_rng(seed)
    frame = background(900, 700, seed)
    planted = []
    for i in range(n):
        y = top + i * pitch
        frame[y:y + pitch, left:left + width] = (150, 150, 160) if i % 2 else (165, 160, 170)
        for _ in range(4):  # "text" blobs inside the row
            bx = int(rng.integers(left + 10, left + width - 60))
            by = int(rng.integers(y + 12, y + pitch - 22))
            frame[by:by + 10, bx:bx + int(rng.integers(15, 50))] = (40, 40, 40)
        planted.append((left, y, width, pitch))
    for i in range(n + 1):
        y = top + i * pitch
        frame[y:y + 3, left:left + width] = (20, 20, 30)
    return add_noise(frame, 4.0, rng), planted


def test_rows_found_from_band_structure():
    frame, planted = _list_panel()
    rows = ss.find_rows(frame, (90, 90, 620, 560))
    assert len(rows) == len(planted)
    for (x, y, w, h), (_px, py, _pw, ph) in zip(rows, planted):
        assert abs(y - py) <= 4 and abs(h - ph) <= 3


def test_discover_rows_writes_row_entries():
    frame, planted = _list_panel()
    cm = ClickMap()
    out = ss.discover_rows(frame, ss.LEADERBOARD, window=WindowInfo(0, 0, 450, 350, 2.0),
                           region=(90, 90, 620, 560), click_map=cm)
    rows = cm.rows(ss.LEADERBOARD)
    assert len(rows) == len(planted) and "scroll_down" in out
    assert abs(rows[0].centre_px()[1] - (planted[0][1] + planted[0][3] / 2)) <= 4
    assert ss.find_rows(background(900, 700, 3)) == []


# ------------------------------------------------------------------------------------------------------------------
# click map
# ------------------------------------------------------------------------------------------------------------------

def _entry(x=10.0, y=20.0, fs=(1920, 1280), bs=2.0, **kw):
    return ClickEntry(x, y, 30.0, 20.0, "lobby_screen/back_icon", 0.9, fs, WindowSize(fs[0] / bs, fs[1] / bs, bs),
                      **kw)


def test_click_map_round_trip_and_window_check(tmp_path):
    cm = ClickMap()
    cm.set(ss.MAIN_MENU, "battles_tv", _entry())
    cm.set(ss.LEADERBOARD, "row[1]", _entry(y=80))
    cm.set(ss.LEADERBOARD, "row[0]", _entry(y=40))
    cm.add_deny([DenyRegion(100, 100, 50, 40, "lobby_screen/play_icon", 0.9, ss.MAIN_MENU)])
    p = cm.save(tmp_path / "btv" / "click_map.json")
    d = json.loads(p.read_text())
    assert d["approved"] is False and d["MAIN_MENU"]["battles_tv"]["frame_size"] == [1920, 1280]
    assert set(d["MAIN_MENU"]["battles_tv"]) >= {"x", "y", "w", "h", "template", "score", "frame_size", "window"}
    back = cmod.load(p, frame_size=(1920, 1280), window=WindowInfo(5, 5, 960, 640, 2.0))
    assert back.to_json() == cm.to_json()
    assert [e.y for e in back.rows(ss.LEADERBOARD)] == [40, 80]
    with pytest.raises(ClickMapError):
        cmod.load(p, frame_size=(1280, 800))
    with pytest.raises(ClickMapError):
        cmod.load(p, window=WindowInfo(0, 0, 900, 640, 2.0))
    assert back.get(ss.MAIN_MENU, "battles_tv").to_screen(WindowInfo(300, 200, 960, 640, 2.0)) == (325.0, 230.0)


def test_approval_is_the_users_line(tmp_path):
    cm = ClickMap()
    cm.set(ss.MAIN_MENU, "battles_tv", _entry())
    p = cm.save(tmp_path / "cm.json")
    with pytest.raises(ClickMapError):
        cmod.load(p, require_approved=True)
    d = json.loads(p.read_text())
    d["approved"] = True
    p.write_text(json.dumps(d))
    assert not cmod.load(p).approved  # no approved_by line
    with pytest.raises(ClickMapError):
        cmod.load(p, require_approved=True)
    d["approved_by"] = "approved 2026-10-26 after reviewing dryrun1"
    p.write_text(json.dumps(d))
    assert cmod.load(p, require_approved=True).approved
    d["approved"] = "yes"  # only the JSON literal true counts
    p.write_text(json.dumps(d))
    assert not cmod.load(p).approved


def test_merge_after_approval():
    cm = ClickMap(approved_flag=True, approved_by="ok")
    cm.set(ss.MAIN_MENU, "battles_tv", _entry())
    res = cm.merge({ss.SPECTATING: {"home": _entry(x=200)}, ss.MAIN_MENU: {"battles_tv": _entry(x=10.5)}})
    assert res["added"] == ["SPECTATING.home"] and cm.added_after_approval == ["SPECTATING.home"] and cm.approved
    res = cm.merge({ss.MAIN_MENU: {"battles_tv": _entry(x=60)}})
    assert res["conflicts"] == ["MAIN_MENU.battles_tv"] and cm.get(ss.MAIN_MENU, "battles_tv").x == 10.0
    res = cm.merge({ss.MAIN_MENU: {"battles_tv": _entry(x=60)}}, overwrite=True)
    assert res["updated"] == ["MAIN_MENU.battles_tv"] and not cm.approved and cm.notes
    with pytest.raises(ClickMapError):
        cm.merge({ss.POPUP: {"ok": _entry(fs=(1280, 800))}})


def test_click_map_schema_errors_and_hand_entries(tmp_path):
    p = tmp_path / "cm.json"
    good = _entry().to_json()
    hand = {"x": 1, "y": 2, "w": 3, "h": 4, "template": "", "source": "hand"}
    p.write_text(json.dumps({"MAIN_MENU": {"battles_tv": good}, "POPUP": {"ok": hand}}))
    cm = cmod.load(p, frame_size=(1920, 1280))
    assert cm.get(ss.POPUP, "ok").frame_size == (1920, 1280) and cm.get(ss.POPUP, "ok").source == "hand"
    p.write_text(json.dumps({"MAIN_MENU": {"battles_tv": good}, "POPUP": {"ok": _entry(fs=(100, 100)).to_json()}}))
    with pytest.raises(ClickMapError):
        cmod.load(p)
    p.write_text(json.dumps({"main_menu": {}}))
    with pytest.raises(ClickMapError):
        cmod.load(p)
    p.write_text(json.dumps({"MAIN_MENU": {"x": {"y": 1}}}))
    with pytest.raises(ClickMapError):
        cmod.load(p)


def test_denied_respects_state_tags():
    cm = ClickMap()
    cm.add_deny([DenyRegion(0, 0, 10, 10, "lobby_screen/play_icon", 0.9, ss.MAIN_MENU),
                 DenyRegion(50, 50, 10, 10, "lobby_screen/play_icon", 0.8, None)])
    assert cm.denied(5, 5) is not None and cm.denied(5, 5, state=ss.MAIN_MENU) is not None
    assert cm.denied(5, 5, state=ss.SPECTATING) is None  # the spectator play button is not the lobby's
    assert cm.denied(55, 55, state=ss.SPECTATING) is not None  # seen on no known state: counts everywhere
    cm.set(ss.MAIN_MENU, "battles_tv", ClickEntry(0, 0, 8, 8, "t", 0.9, (100, 100)))
    with pytest.raises(ClickMapError):
        cm.target(ss.MAIN_MENU, "battles_tv")
    with pytest.raises(ClickMapError):
        cm.target(ss.MAIN_MENU, "leaderboards")
    assert cm.add_deny([DenyRegion(1, 1, 10, 10, "lobby_screen/play_icon", 0.95, ss.MAIN_MENU)]) == 0


def test_ui_scale_of_click_map():
    cm = ClickMap()
    for i, s in enumerate((1.0, 1.2, 1.1)):
        cm.set(ss.MAIN_MENU, f"b{i}", ClickEntry(0, 0, 1, 1, "t", 0.9, (10, 10), scale=s))
    assert ss.ui_scale_of(cm) == 1.1 and ss.ui_scale_of(ClickMap()) is None
