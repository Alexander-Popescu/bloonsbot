"""The detector and discovery on shot 0004 of the phase-1 dry run (2026-10-27): the game's "Quit Bloons TD Battles?
NO / YES" prompt over the main menu is ``POPUP``, and discovery learns ``POPUP.no`` on the prompt's NO button (the
crossed-hammers ``in_game_pop_ups/quit_icon``), not on the main menu's identical icon top-left that scores higher
(0.91 vs 0.79) dimmed behind the prompt (dry run 1 learned it there). Fixtures: ``fixtures/dryrun1/build.py``; the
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

FIX = Path(__file__).resolve().parent / "fixtures" / "dryrun1"
META = json.loads((FIX / "crops.json").read_text(encoding="utf-8"))
W, H = META["frame_size"]
#: the NO button's crossed-hammers icon in frame px (x0, y0, x1, y1) and the menu's look-alike top-left
NO_ICON = (470, 1000, 590, 1115)
MENU_ICON = (20, 200, 140, 320)


@pytest.fixture(scope="module")
def det():
    from bloonsim.screen.art import default_art

    art = default_art()
    if not art.available:
        pytest.skip("assets_local/ not extracted")
    templates = ss.ArtTemplates(art)
    for key in ("in_game_pop_ups/quit_icon", "in_game_pop_ups/ready_icon"):
        if templates.get(ti.TemplateRef.parse(key)) is None:
            pytest.skip(f"{key} not extracted (assets_local)")
    return ss.Detector(templates=templates)


def canvas(*names: str) -> np.ndarray:
    frame = np.zeros((H, W, 3), np.uint8)
    for n in names:
        c = META["crops"][n]
        img = np.asarray(Image.open(FIX / f"{n}.png").convert("RGB"))
        frame[c["y"]:c["y"] + c["h"], c["x"]:c["x"] + c["w"]] = img
    return frame


def inside(p, box) -> bool:
    return box[0] <= p[0] <= box[2] and box[1] <= p[1] <= box[3]


ALL = ("popup_no", "popup_yes", "menu_hammers")


def test_fixtures_are_small_crops():
    for n in META["crops"]:
        p = FIX / f"{n}.png"
        assert p.stat().st_size < 150_000, p
        c = META["crops"][n]
        assert Image.open(p).size == (c["w"], c["h"])
    for n, f in META["frames"].items():
        assert Image.open(FIX / f"{n}.jpg").size == tuple(f["size"]) == (1089, 770)


def test_quit_prompt_is_popup(det):
    d = det.detect(canvas(*ALL))
    assert d.state == ss.POPUP, (d.reason, d.candidates, sorted(d.found))


def test_the_menu_icon_is_the_better_match_anywhere(det):
    """Why the region exists: over the whole frame the dimmed menu icon beats the prompt's NO icon."""
    h = det.locate(canvas(*ALL), "in_game_pop_ups/quit_icon")
    assert h is not None and inside(h.centre, MENU_ICON), h


def test_discovery_learns_popup_no_on_the_prompt(det):
    frame = canvas(*ALL)
    win = WindowInfo(0.0, 0.0, W / 2.0, H / 2.0, 2.0)
    disc = ss.discover([(frame, win)], detector=det, scenes={})
    assert [d.state for d in disc.detections] == [ss.POPUP]
    e = disc.click_map.get(ss.POPUP, "no")
    assert e is not None and e.template == "in_game_pop_ups/quit_icon" and e.score >= 0.75, e
    assert inside(e.centre_px(), NO_ICON), e.centre_px()
    y = disc.click_map.get(ss.POPUP, "yes")
    assert y is not None and y.template == "in_game_pop_ups/ready_icon" and y.centre_px()[0] > W / 2
    assert "close" in disc.missing.get(ss.POPUP, [])  # the HUD's close_button is not on the prompt


def test_whole_frame_at_backing_scale_1(det):
    frame = np.asarray(Image.open(FIX / "frame_popup.jpg").convert("RGB")).copy()
    d = det.detect(frame)
    assert d.state == ss.POPUP, (d.reason, d.candidates, sorted(d.found))


def test_popup_buttons_carry_the_region():
    spec = ss.DEFAULT_BUTTONS[ss.POPUP]
    assert all(b.region == ss.POPUP_REGION for b in spec.values())
    assert spec["no"].templates[0] == ti.TemplateRef("quit_icon", "in_game_pop_ups")
    assert ss.ButtonSpec.from_json(json.loads(json.dumps(spec["no"].to_json()))) == spec["no"]
    assert ss.DEFAULT_BUTTONS[ss.END_GAME]["continue"].region is None  # only the popup's buttons are confined
