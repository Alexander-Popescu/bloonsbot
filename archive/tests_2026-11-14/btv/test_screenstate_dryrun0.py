"""The detector on the first real phase-0 dry run (2026-10-26): the "BATTLES NEWS" panel the client opens by itself
over the main menu is ``NEWS`` (it was ``UNKNOWN``), the main menu stays ``MAIN_MENU``, an empty frame is ``UNKNOWN``.

The screenshots are git-ignored and too big for the repo; ``fixtures/dryrun0/build.py`` keeps full-resolution crops of
the regions that decide (pasted back onto an empty 2178x1540 canvas at their original place, ``crops.json``) and one
menu frame and one news frame downscaled to the window's 1089x770 points (backing scale 1 instead of 2). The real
templates come from ``assets_local/`` (skipped when it is not extracted).
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from bloonsim.btv import screenstate as ss
from bloonsim.btv import templates_index as ti
from bloonsim.screen.geometry import WindowInfo

FIX = Path(__file__).resolve().parent / "fixtures" / "dryrun0"
META = json.loads((FIX / "crops.json").read_text(encoding="utf-8"))
W, H = META["frame_size"]
MENU = ("menu_battles_tv", "menu_quick_play", "menu_news_banner_leaving")  # shot 07: the panel sliding out
NEWS = ("news_banner", "news_back")  # shot 04


@pytest.fixture(scope="module")
def det():
    from bloonsim.screen.art import default_art

    art = default_art()
    if not art.available:
        pytest.skip("assets_local/ not extracted")
    templates = ss.ArtTemplates(art)
    for key in ("lobby_screen/news_title_banner_end", "lobby_screen/back_icon", "lobby_screen/battles_tv_icon"):
        if templates.get(ti.TemplateRef.parse(key)) is None:
            pytest.skip(f"{key} not extracted (assets_local, D0 dump)")
    if art.font(ss.NEWS_FONT) is None:
        pytest.skip(f"font {ss.NEWS_FONT} not extracted")
    return ss.Detector(templates=templates)


def canvas(*names: str) -> np.ndarray:
    """An empty 2178x1540 frame with the named crops pasted back where they were."""
    frame = np.zeros((H, W, 3), np.uint8)
    for n in names:
        c = META["crops"][n]
        img = np.asarray(Image.open(FIX / f"{n}.png").convert("RGB"))
        frame[c["y"]:c["y"] + c["h"], c["x"]:c["x"] + c["w"]] = img
    return frame


def jpeg(name: str) -> np.ndarray:
    return np.asarray(Image.open(FIX / f"{name}.jpg").convert("RGB")).copy()


def test_fixtures_are_small_crops():
    for n in META["crops"]:
        p = FIX / f"{n}.png"
        assert p.stat().st_size < 150_000, p
        c = META["crops"][n]
        assert Image.open(p).size == (c["w"], c["h"])
    for n, f in META["frames"].items():
        assert Image.open(FIX / f"{n}.jpg").size == tuple(f["size"]) == (1089, 770)


def test_main_menu_with_the_news_banner_leaving_is_main_menu(det):
    """shot 07: the menu is back, the panel's banner still slides out under it (no BACK button): MAIN_MENU."""
    d = det.detect(canvas(*MENU))
    assert d.state == ss.MAIN_MENU, (d.reason, d.candidates, sorted(d.found))
    assert ss.NEWS not in d.candidates


def test_news_panel_is_news(det):
    d = det.detect(canvas(*NEWS))
    assert d.state == ss.NEWS, (d.reason, d.candidates, sorted(d.found))
    assert d.score(f"word:{ss.NEWS_FONT}:BATTLES NEWS") >= ss.OVERLAY_SCORE


def test_news_wins_over_a_main_menu_that_still_matches_underneath(det):
    d = det.detect(canvas(*MENU, *NEWS))
    assert set(d.candidates) >= {ss.MAIN_MENU, ss.NEWS} and d.state == ss.NEWS, (d.reason, d.candidates)


@pytest.mark.parametrize("value", [0, 255])
def test_empty_frame_is_unknown(det, value):
    d = det.detect(np.full((H, W, 3), value, np.uint8))
    assert d.state == ss.UNKNOWN and not d.candidates


def test_back_icon_alone_is_not_news(det):
    """The BACK button is on every list screen: without the banner title it is not the news panel."""
    d = det.detect(canvas("news_back"))
    assert d.state != ss.NEWS and ss.NEWS not in d.candidates


@pytest.mark.parametrize("name,state", [("frame_menu", ss.MAIN_MENU), ("frame_news", ss.NEWS)])
def test_whole_frames_at_backing_scale_1(det, name, state):
    """The window at 1089x770 points, one pixel per point (the screenshots are 2 px per point): the detector's
    multi-scale band covers both."""
    d = det.detect(jpeg(name))
    assert d.state == state, (d.reason, d.candidates, sorted(d.found))


def test_discovery_learns_the_news_back_button(det):
    """Phase 0 discovers NEWS.back on the news frames (the big BACK button bottom-left), in window points."""
    frame = canvas(*NEWS)
    win = WindowInfo(0.0, 0.0, W / 2.0, H / 2.0, 2.0)
    disc = ss.discover([(frame, win)], detector=det, scenes={})
    assert [d.state for d in disc.detections] == [ss.NEWS] and not disc.missing
    e = disc.click_map.get(ss.NEWS, "back")
    assert e is not None and e.template == "lobby_screen/back_icon" and e.score >= 0.75
    cx, cy = e.centre_px()
    assert abs(cx - 138) <= 4 and abs(cy - 1408) <= 4, (cx, cy)  # the green arrow of shot 04
    assert e.window.backing_scale == 2.0 and abs(e.centre[0] - cx / 2) < 1e-6


def test_news_entries_are_approved_like_the_others():
    """``NEWS.back`` is one more entry under the user's approval: added after it, it is listed for review; moved on
    a rediscovery, it revokes the approval."""
    from bloonsim.btv.clickmap import ClickEntry, ClickMap, WindowSize

    def entry(x):
        return ClickEntry(x, 680.0, 41.5, 41.5, "lobby_screen/back_icon", 0.96, (W, H), WindowSize(W / 2, H / 2, 2.0))

    cm = ClickMap(approved_flag=True, approved_by="approved after D2 by the user")
    cm.set(ss.MAIN_MENU, "battles_tv", ClickEntry(700.0, 560.0, 56.0, 52.0, "lobby_screen/battles_tv_icon", 0.9,
                                                  (W, H), WindowSize(W / 2, H / 2, 2.0)))
    assert cm.merge({ss.NEWS: {"back": entry(48.4)}})["added"] == ["NEWS.back"]
    assert cm.approved and cm.added_after_approval == ["NEWS.back"]
    assert ClickMap.from_json(json.loads(json.dumps(cm.to_json()))).get(ss.NEWS, "back") == entry(48.4)
    assert cm.merge({ss.NEWS: {"back": entry(90.0)}}, overwrite=True)["updated"] == ["NEWS.back"]
    assert not cm.approved


def test_news_spec_matches_the_banner_scene():
    """The NEWS templates are the sprites of ``UILayout/Notifications/notification_title`` (indexed)."""
    if ti.find_uilayout_root() is None:
        pytest.skip("game_data/Assets/JSON/UILayout absent")
    assert "Notifications" in ti.DEFAULT_FOLDERS
    sc = ti.build_index(folders=ti.DEFAULT_FOLDERS)[ss.NEWS_SCENE]
    names = {(s.name, s.atlas) for s in sc.sprites}
    spec = ss.DEFAULT_STATES[ss.NEWS]
    banner = {(r.name, r.atlas) for r in spec.groups[0]}
    assert banner == names == {("news_title_banner_mid", "lobby_screen"), ("news_title_banner_end", "lobby_screen")}
    assert spec.priority == ss.DEFAULT_STATES[ss.POPUP].priority > ss.DEFAULT_STATES[ss.MAIN_MENU].priority
    assert ss.DEFAULT_BUTTONS[ss.NEWS]["back"].templates[0] == ti.TemplateRef("back_icon", "lobby_screen")
