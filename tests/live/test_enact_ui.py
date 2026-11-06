"""The UI-tree enactor (``bloonsim.live.enact_ui``, the enactment overhaul's A3; locators rebuilt by hud-derived).

* The field mapping from the match record's CMap rect of our slot, and its proof on the E10 traces: match 3 (slot 1,
  the right side) clicked every placement on the opponent's field; the right side's point is rect1's.
* The derived HUD table (``screens_spec.json`` ``derived_hud``, read from the 6.24 binary): its shape, its evidence,
  the enactor's tokens (:class:`UINames`) are exactly its rows'.
* A fake client (no game) whose UI trees are GENERATED FROM THE DERIVED TABLE (:func:`derived_tree`): every widget is
  an instance of a derived row (its class, literal name, sprite, extra fields; ``extra.derived`` / ``row`` /
  ``evidence``); only the rects are test geometry (:data:`GEOM`: run-time values the binary does not fix). Clicks are
  hit-tested on its widgets in game screen units through the letterbox window mapping of match 3's window; its
  frames carry the memory Observation and the engine events the memory predicates read. The retired hand-written
  ``fixtures/ui/hud_*.json`` are not used here.
* Every kind's happy path and its precondition refusals (no input sent), the panel guard (Escape first, the popups'
  derived close widgets), never-click widgets, a missing widget refused with the screen's dumped buttons, a disabled
  upgrade refused with the panel's state text, the wrong tower's panel not acted on, a moved window followed.
"""

from __future__ import annotations

import copy
import json
import math
import re
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from bloonsim.constants import BLOON_TYPE_FLAGS
from bloonsim.live.actuate import GuardResult
from bloonsim.live.enact_ui import (UI_KINDS, FieldMap, IncomeBoost, UIAbort, UIActionPlanner, UIEnactor, UINames,
                                    UIStep, bloon_of_set, click_point, derived_hud, derived_row, derived_rows,
                                    dump_buttons, evidence_of, row_matches, send_grid, send_pages, send_place,
                                    send_where, target_mode_of_text, texture_grey_only, ui_unsupported_reason,
                                    upgrade_grey_reason, upgrade_reason)
from bloonsim.live.ui_tree import Rect, RecordTree, snapshot_from_json, snapshot_from_record, window_to_game
from bloonsim.match.actions import (ActivatePower, CollectAt, PlaceTower, SandboxSpawn, SellTower, SendBloons,
                                    SetAimPoint, SetTargeting, UpgradeTower, UseAbility, WithdrawBank)
from bloonsim.match.events import Event, EventKind
from bloonsim.screen.actuator import Timing

FIX = Path(__file__).resolve().parent / "fixtures" / "ui"
OK_GUARD = GuardResult(True, "fake client (tests)", mode="Arena")
FAST = Timing(after_click=0.0, after_key=0.0, between_actions=0.0, verify_timeout=0.5, verify_poll=0.01)
#: the hand-written HUD fixtures ui-integrate invented: kept (marked retired) only where another test file reads them
#: as a generic tree; the rest are deleted
RETIRED = ("hud_left.json", "hud_right.json")
DELETED = ("hud_practice.json", "hud_overlays.json")


def _match(slot: int) -> dict:
    """A 512 x 384 arena match record (the E10 matches' CMap rects: rect0 (16, 256, 0, 320), rect1 (256, 496, 0,
    320)); ``local_slot`` = our slot."""
    m = {"local_slot": slot, "screen_w": 512, "screen_h": 384}
    for s, (a, b) in enumerate(((16.0, 256.0), (256.0, 496.0))):
        m.update({f"rect{s}_a": a, f"rect{s}_b": b, f"rect{s}_c": 0.0, f"rect{s}_d": 320.0})
    return m


#: the sides the fake client plays: our slot, the HUD (arena: the send panel; practice: the income boost panel)
SIDES = {"left": {"match": _match(0), "hud": "arena"}, "right": {"match": _match(1), "hud": "arena"},
         "practice": {"match": _match(0), "hud": "practice"}}
LOADOUT = ("MonkeyApprentice", "BananaFarm", "Bloonchipper", "MortarTower")
POWERS = ("TrackPower_MonkeyGlue", "EconomyPower_EcoBoost", "BloonPower_ImprovedBoost")
#: TEST power type flags (run-time values of the trace's CAT_POWERS table: the button is named "Power_<flag>")
POWER_FLAGS = {"TrackPower_MonkeyGlue": 77, "EconomyPower_EcoBoost": 18, "BloonPower_ImprovedBoost": 48}
POWER_BY_FLAG = {v: k for k, v in POWER_FLAGS.items()}
#: TowerIcons.json Items (the icon sprite of each shop card; ui_tree.TOWER_ICONS is the same file)
TOWER_ICONS = {"MonkeyApprentice": "apprentice_icon", "BananaFarm": "banana_farm_icon",
               "Bloonchipper": "bloonchipper_icon", "MortarTower": "mortar_icon", "DartMonkey": "dart_monkey_icon"}
#: AbilityIcons.json Items.MortarTower[0].Icon (PopAndAwe)
ABILITY_ICONS = {"MortarTower": ("artillery_icon",)}


def _rects(m: dict) -> list[tuple[float, float, float, float]]:
    return [tuple(float(m[f"rect{s}_{c}"]) for c in "abcd") for s in (0, 1)]


# ------------------------------------------------------------------------------------------------------------------
# the window mapping of the tests (A1 owns the real one): the game's 512 x 384 screen letterboxed into the content
# view under the title bar, scale = content height / 384
# ------------------------------------------------------------------------------------------------------------------
class Win:
    def __init__(self, content_w=1089.0, content_h=742.0, title_h=28.0, origin=(0.0, 0.0)):
        self.w, self.h, self.title, self.origin = content_w, content_h, title_h, origin

    @property
    def s(self) -> float:
        return self.h / 384.0

    def to_window(self, gx, gy):
        ox = (self.w - 512.0 * self.s) / 2.0
        return self.origin[0] + ox + self.s * gx, self.origin[1] + self.title + self.s * gy

    def to_game(self, wx, wy):
        ox = (self.w - 512.0 * self.s) / 2.0
        return (wx - self.origin[0] - ox) / self.s, (wy - self.origin[1] - self.title) / self.s


# ------------------------------------------------------------------------------------------------------------------
# 1. the field mapping and its proof on the traces
# ------------------------------------------------------------------------------------------------------------------
def test_field_map_from_the_match_record_of_either_slot():
    left, right = SIDES["left"]["match"], SIDES["right"]["match"]
    fl, fr = FieldMap.from_match(left), FieldMap.from_match(right)
    assert fl.slot == 0 and fl.rect == (16.0, 256.0, 0.0, 320.0)
    assert fr.slot == 1 and fr.rect == (256.0, 496.0, 0.0, 320.0)
    assert fl.to_game(22.0, 204.0) == (38.0, 204.0)  # match 1 / 2 audit: trace x = ours + 16 on the left
    assert fr.to_game(112.0, 214.0) == (368.0, 214.0)
    assert fr.to_local(368.0, 214.0) == (112.0, 214.0)
    assert fr.contains(368.0, 214.0) and not fr.contains(128.0, 214.0)
    ctx = SimpleNamespace(rects=_rects(right), local_slot=1)
    assert FieldMap.from_context(ctx) == fr
    # never guessed: a spectator slot, a degenerate rect or no record gives no map
    assert FieldMap.from_match(right, slot=-1) is None
    assert FieldMap.from_rects([(0, 0, 0, 0), (0, 0, 0, 0)], 0) is None
    assert FieldMap.from_match(None) is None and FieldMap.from_context(None) is None
    # a scaled rect (not a 512 x 384 client): side-local stays 240 x 320
    fs = FieldMap.from_rects([(0, 480, 0, 640), (480, 960, 0, 640)], 1)
    assert fs.to_game(120.0, 160.0) == (720.0, 320.0)


#: E10 match 3 (game_data/live_sessions/e10_match3): recorder.log input lines (window points) and the trace's
#: player.touch2 of slot 1 (game screen units) at the same input, read from
#: traces/validation/btdb_20261103_231025_concrete_alley_Arena_m1.btrace (the window: frame (271, 103, 1089, 770),
#: content 1089 x 742 under the 28 pt title bar, recorder.log line 9)
M3_TOUCHES = [  # (window point, touch, what)
    ((297.2, 442.1), (128.01, 214.29), "field: PlaceTower Bloonchipper (112, 214), input 18 / trace t377"),
    ((268.2, 244.8), (113.00, 112.21), "field: PlaceTower MonkeyApprentice (97, 112), input 34 / t945"),
    ((246.9, 241.0), (101.99, 110.21), "field: PlaceTower Bloonchipper (86, 110), input 54 / t1853"),
    ((246.9, 210.0), (101.99, 94.20), "field: PlaceTower Bloonchipper (86, 94), input 58 / t2094"),
    ((297.2, 260.3), (128.01, 120.22), "field: PlaceTower MonkeyApprentice (112, 120), input 85 / t3549"),
    ((326.0, 687.5), (142.91, 341.31), "shop card 2 (Bloonchipper)"),
    ((172.0, 687.5), (63.22, 341.31), "shop card 0 (MonkeyApprentice)"),
    ((701.0, 683.0), (337.00, 338.97), "send cell RedGroup1"),
    ((765.0, 683.0), (370.12, 338.97), "send cell BlueGroup1: landed 3 times (act.jsonl seq 24 / 27 / 29, "
                                       "send_queued event ticks 3540 / 3782 / 3843; touches at t3573 / t3816 / t3875)"),
]
#: the asked side-local points of the five field touches (act.jsonl / reading.md)
M3_ASKED = [(112.0, 214.0), (97.0, 112.0), (86.0, 110.0), (86.0, 94.0), (112.0, 120.0)]
#: the opponent's (slot 0, left) towers in match 3: first record positions (game units)
M3_OPP_TOWERS = [(99.85, 50.42), (90.27, 73.55)]
#: E10 match 2 (our slot 0, left): the opponent's (slot 1, right) towers and our own placements (touch == tower)
M2_OPP_TOWERS = [(370.76, 91.97), (415.75, 198.29), (471.48, 106.53), (471.48, 147.08), (418.49, 74.87)]
M2_OWN = [((37.94, 204.28), (37.94, 204.28), (22.0, 204.0)), ((101.99, 22.15), (101.99, 22.15), (86.0, 22.0))]


def test_match3_right_side_mapping_is_proved_on_the_trace():
    rec = SIDES["right"]["match"]
    ours, theirs = FieldMap.from_match(rec), FieldMap.from_match(rec, slot=0)
    win = Win()
    # the test's window mapping reproduces every recorded input point from its trace touch (field and HUD alike)
    for wp, touch, what in M3_TOUCHES:
        got = win.to_window(*touch)
        assert math.hypot(got[0] - wp[0], got[1] - wp[1]) < 0.1, (what, got, wp)
    # the old mapping's five field touches are the ASKED side-local points on rect0, the opponent's field (where the
    # opponent's towers stand); the right side's mapping puts each one on rect1, our field
    for (_wp, touch, what), asked in zip(M3_TOUCHES[:5], M3_ASKED):
        assert theirs.contains(*touch) and not ours.contains(*touch), what
        lx, ly = theirs.to_local(*touch)
        assert abs(lx - asked[0]) < 0.35 and abs(ly - asked[1]) < 0.35, (what, (lx, ly), asked)
        gx, gy = ours.to_game(*asked)
        assert ours.contains(gx, gy) and gx == asked[0] + 256.0 and gy == asked[1]
    for t in M3_OPP_TOWERS:
        assert theirs.contains(*t) and not ours.contains(*t)
    # match 2 (left): the right-side opponent's towers lie in rect1; our landed placements are touch == tower on rect0
    m2_ours, m2_theirs = FieldMap.from_match(SIDES["left"]["match"]), FieldMap.from_match(rec, slot=1)
    for t in M2_OPP_TOWERS:
        assert m2_theirs.contains(*t) and not m2_ours.contains(*t)
    for touch, tower, asked in M2_OWN:
        assert touch == tower
        lx, ly = m2_ours.to_local(*tower)
        assert abs(lx - asked[0]) < 0.35 and abs(ly - asked[1]) < 0.35
    # the window point the enactor clicks for match 3's first placement
    wx, wy = win.to_window(*ours.to_game(112.0, 214.0))
    assert abs(wx - 760.9) < 0.2 and abs(wy - 441.5) < 0.2


M3_TRACE = Path("game_data/live_sessions/e10_match3/traces/validation/btdb_20261103_231025_concrete_alley_Arena_m1.btrace")


def _m3_trace() -> Path | None:
    here = Path(__file__).resolve()
    for root in (here.parents[2], here.parents[4]):  # this checkout, then the main checkout above wt/<branch>
        if (root / M3_TRACE).is_file():
            return root / M3_TRACE
    return None


def test_field_mapping_replayed_on_the_match3_trace():
    """[ui-integrate] The run's ``--ui`` field mapping read from the match-3 trace itself (not transcribed): the match
    record gives slot 1 and rect1; the same rects as the importer's (``trace.diff._rects``: ``LiveContext.rects``,
    which ``FieldMap.from_context`` reads); every tower record of each slot lies in that slot's rect, and its
    side-local point is the importer's ``LiveContext.xy``. The trace has no R_UI records (recorded before
    ui-tree-dylib)."""
    path = _m3_trace()
    if path is None:
        pytest.skip(f"{M3_TRACE} not on disk (git-ignored)")
    from bloonsim.live.importer import LiveContext
    from bloonsim.live.ui_tree import iter_trace_snapshots
    from bloonsim.trace import diff as D
    from bloonsim.trace.reader import Trace

    tr = Trace(path)
    m = tr.match
    fm = FieldMap.from_match(m)
    assert fm.slot == 1 and fm.rect == (256.0, 496.0, 0.0, 320.0)
    assert D.rect_usable(m) and [tuple(map(float, r)) for r in D._rects(m)] == [FieldMap.from_match(m, slot=0).rect,
                                                                               fm.rect]
    assert FieldMap.from_context(SimpleNamespace(rects=D._rects(m), local_slot=m["local_slot"])) == fm
    ctx = LiveContext(gd=None, config=None, names=None, local_slot=1, rects=D._rects(m))
    seen = {0: 0, 1: 0}
    frames = {0: 0, 1: 0}
    for fr in tr.frames():
        frames[fr.slot] += 1
        side = FieldMap.from_match(m, slot=fr.slot)
        for t in fr.towers:
            x, y = float(t["x"]), float(t["y"])
            assert side.contains(x, y), (fr.slot, fr.tick, x, y)
            lx, ly = side.to_local(x, y)
            ix, iy = ctx.xy(fr.slot, x, y)
            assert abs(lx - ix) < 1e-3 and abs(ly - iy) < 1e-3
            gx, gy = side.to_game(lx, ly)
            assert abs(gx - x) < 1e-3 and abs(gy - y) < 1e-3
            seen[fr.slot] += 1
    # the opponent's (slot 0) towers all in rect0; ours: none in the whole match (the old mapping clicked our five
    # placements onto rect0, the opponent's field: test_match3_right_side_mapping_is_proved_on_the_trace)
    assert frames[0] > 0 and frames[1] > 0 and seen[0] > 0 and seen[1] == 0, (frames, seen)
    assert next(iter_trace_snapshots(path), None) is None  # no R_UI records in this trace


# ------------------------------------------------------------------------------------------------------------------
# 2. the derived HUD table
# ------------------------------------------------------------------------------------------------------------------
CONFIRMED_ROWS = {"send_cell", "prev_page", "next_page", "camo_toggle", "regen_toggle", "upgrade_button"}


def test_the_derived_table_has_every_hud_screen_with_evidence():
    d = derived_hud()
    assert d["binary"]["uuid"] == "6F1F6F1D-B5F9-3757-842F-A9EBAF662F59"
    rows = derived_rows()
    screens = {r["screen"] for r in rows}
    assert {"CGameHudScreen_Tablet", "CTowerSelectionScreen_Tablet", "CBloonSpawningScreen_Tablet",
            "CIncomeBoostScreen_Tablet", "CTowerUpgradeScreen_Tablet", "CManualTargetScreen", "CTowerPlacementScreen",
            "CCannedChatScreen", "CRuleSetPopup", "CConfirmationScreen", "CEndGameScreen", "CWinScreen",
            "CGameOverScreen", "CInGameBorders", "CTowerTargetScreen"} <= screens
    ids = [r["id"] for r in rows]
    assert len(ids) == len(set(ids)) and len(rows) >= 35
    for r in rows:
        assert r["evidence"] and all(isinstance(e, str) and (re.match(r"^0x1[0-9a-f]{8}\b", e) or "/" in e)
                                     for e in r["evidence"]), r["id"]
        assert (r["name"] is None) == bool(r.get("name_pattern")), r["id"]
        # E10 match 4's real in-match records confirm the send panel's rows and the upgrade buttons
        assert r["confirmed_in_tree"] is (r["id"] in CONFIRMED_ROWS), r["id"]
        if r["confirmed_in_tree"]:
            assert "tests/live/fixtures/ui/real_hud_" in r["tree_evidence"], r["id"]
            assert all((FIX / f).exists() for f in re.findall(r"real_hud_\w+\.json", r["tree_evidence"])), r["id"]
    # the rows the task names, with their binary literals
    want = {"shop_card": ("CTowerSelectionButtons", ""), "send_cell": ("CBloonButton", "BloonSet"),
            "upgrade_button": ("CSpriteButton", None), "sell_button": ("CSpriteButton", "Sell"),
            "target_box": ("CSpriteButton", ""), "next_target": ("CSpriteButton", "NextTargetMode"),
            "ability_button": ("CAbilityButton", "Ability"), "income_button": ("CIncomeBoostButton", "Income"),
            "power_button": ("CPowerButton", None), "rules_continue": ("CSpriteButton", "Continue"),
            "confirm_yes": ("CFlashingButton", "ConfirmYes"), "confirm_no": ("CFlashingButton", "ConfirmNo"),
            "end_home": ("CFlashingButton", "Home")}
    for rid, (cls, name) in want.items():
        r = derived_row(rid)
        assert (r["cls"], r["name"]) == (cls, name), rid
    assert derived_row("confirm_yes")["never_click"] and derived_row("quit_button")["never_click"]
    assert not derived_row("confirm_no")["never_click"] and not derived_row("rules_continue")["never_click"]
    assert re.search(derived_row("power_button")["name_pattern"], "Power_77")
    assert {re.search(derived_row("upgrade_button")["name_pattern"], n) is not None
            for n in ("FirstUpgrade", "SecondUpgrade", "Upgrade0")} == {True, False}
    rules = d["rules"]
    assert rules["upgrade_states"]["texts"]["1"] == "CAN'T\nAFFORD" and rules["target_text"]["prefix"] == "Target: "
    assert rules["popup_close"] == {"CRuleSetPopup": "Continue", "CConfirmationScreen": "ConfirmNo"}


def test_names_are_the_derived_tables():
    """Every token :class:`UINames` looks for is a derived row's literal: no invented name."""
    nm = UINames()
    rows = derived_rows()

    def has(cls=None, name=None, screen=None):
        return any((cls is None or r["cls"] == cls) and (screen is None or r["screen"] == screen)
                   and (name is None or r["name"] == name or (r["name"] is None and re.search(r["name_pattern"], name)))
                   for r in rows)
    assert has(nm.shop_card_cls, "", nm.shop_screen) and has(nm.cell_cls, nm.cell_name, nm.send_screen)
    for n in nm.upgrade[0] + nm.upgrade[1] + nm.sell + nm.target + nm.target_prev:
        assert has("CSpriteButton", n, nm.panel_screen), n
    for n in nm.next_page + nm.prev_page:
        assert has("CSpriteButton", n, nm.send_screen), n
    for n in nm.camo + nm.regrow:
        assert has(nm.toggle_cls, n, nm.send_screen), n
    assert has(nm.ability_cls, nm.ability[0], nm.shop_screen) and has(nm.boost_cls, nm.boost_name, nm.income_screen)
    assert has(nm.power_button_cls, nm.power_name_prefix + "18", nm.hud_screen)
    for popup, close in nm.close_by_popup:
        assert has(None, close, popup) and close in nm.close
    for n in nm.never_click:
        assert any(r["never_click"] and (r["name"] == n or (r["name"] is None and re.search(r["name_pattern"], n)))
                   for r in rows), n
    # row collect_balance: WithdrawBank's button (never_click lifted 2026-11-05, verified by the cash rise)
    assert has("CSpriteButton", nm.collect[0], nm.panel_screen) and nm.collect[0] not in nm.never_click
    assert not derived_row("collect_balance")["never_click"] and "cash rise" in derived_row("collect_balance")["note"]
    assert set(nm.end_screens) == set(derived_hud()["rules"]["end_screens"])
    assert derived_row("target_box")["sprites"] == [nm.target_box_sprite]
    assert nm.upgrade_holder_cls in derived_row("upgrade_button")["member"]


def test_the_send_grid_is_bloonsets_json():
    top, bottom = send_grid()
    from bloonsim.screen.layout import SEND_BOTTOM, SEND_TOP

    assert (top, bottom) == (tuple(SEND_TOP), tuple(SEND_BOTTOM))
    assert send_place("RedGroup1") == (0, 0) and send_place("BlueSpaced1") == (0, 1)
    assert send_place("RainbowSpaced1") == (6, 1) and send_place("RainbowGroup1") == (7, 1)
    assert send_place("ZOMGGroup1") == (12, 0) and send_place("NoSuchSet") is None
    assert bloon_of_set("ZOMGSpaced1") == "ZOMG" and bloon_of_set("NoSuchThing") is None


def test_target_texts():
    nm = UINames()
    assert target_mode_of_text("Target: Strong", nm) == "Strong"
    assert target_mode_of_text("Set Target", nm) == "ManualActive"
    assert target_mode_of_text("Follow Touch", nm) == "ManualPassive"
    assert target_mode_of_text("Strong", nm) is None and target_mode_of_text("", nm) is None


def test_the_hand_written_hud_fixtures_are_retired():
    """The synthetic hud_*.json (invented by ui-integrate) are not read by these tests any more; they say so."""
    src = Path(__file__).read_text(encoding="utf-8")
    for name in RETIRED:
        d = json.loads((FIX / name).read_text(encoding="utf-8"))
        assert "retired" in d and "derived_hud" in d["retired"], name
        assert f'FIX / "{name}"' not in src and f"rig_factory({name!r}" not in src and f'rig_factory("{name}"' not in src
    for name in DELETED:
        assert not (FIX / name).exists(), name


# ------------------------------------------------------------------------------------------------------------------
# 3. the fake client: UI trees generated from the derived table
# ------------------------------------------------------------------------------------------------------------------
#: TEST GEOMETRY (game units): rects are run-time values the binary does not fix; these are placed from the measured
#: tablet layout and match 2/3's trace touch points (shop card 2 centre (142.91, 341.31), send cells (337.00 /
#: 370.12 / 403.24 / 436.62, 338.97)). Nothing else in a generated tree is invented: classes, names, sprites, texts
#: and extra fields come from the derived rows.
GEOM = {
    "hud": (0.0, 0.0, 512.0, 60.0), "powers": [(209.9, 14.5, 30.0, 30.0), (241.3, 35.2, 30.0, 30.0),
                                             (273.6, 14.5, 30.0, 30.0)],
    "rules": (470.0, 5.0, 18.0, 18.0), "quit": (490.0, 5.0, 18.0, 18.0),
    "shop": (40.0, 318.0, 175.0, 66.0), "shop_scroller": (44.0, 320.0, 168.0, 64.0),
    "cards_x": (48.72, 88.05, 128.41, 168.26), "card_y": 323.31, "card_wh": (29.0, 36.0),
    "ability_scroller": (218.0, 280.0, 34.0, 34.0), "ability": (220.0, 282.0, 30.0, 30.0),
    "send": (298.0, 318.0, 214.0, 66.0), "send_scroller": (320.0, 322.0, 132.0, 60.0),
    "prev": (303.1, 339.7, 15.0, 27.0), "next": (453.5, 338.9, 15.0, 26.0),
    "camo": (472.5, 324.2, 32.0, 29.0), "regen": (472.5, 354.2, 32.0, 29.0),
    "cells_x": (337.0, 370.12, 403.24, 436.62), "pitch": 33.2, "cells_y": (338.97, 368.99), "cell_wh": (26.0, 27.0),
    "income": (298.0, 318.0, 214.0, 66.0), "boosts_x": (305.0, 355.0, 405.0, 455.0), "boost_y": 325.0,
    "boost_wh": (44.0, 44.0), "chat": (-20.0, 150.0, 18.0, 18.0),
    "panel": (-25.8, 316.0, 563.6, 68.0), "up": [(349.0, 329.0, 51.0, 50.0), (454.1, 329.0, 51.0, 50.0)],
    "sell": (132.5, 341.2, 69.0, 14.0), "target_box": (85.1, 359.2, 80.0, 16.0), "tprev": (65.1, 357.2, 18.0, 20.0),
    "tnext": (167.1, 357.2, 18.0, 20.0), "info": (10.0, 320.0, 12.0, 12.0),
    "continue": (236.0, 322.0, 40.0, 16.0), "dont_show": (150.0, 322.0, 24.0, 16.0),
    "yes": (180.0, 250.0, 60.0, 24.0), "no": (272.0, 250.0, 60.0, 24.0), "home": (230.0, 300.0, 52.0, 24.0),
    "trash": (480.0, 280.0, 24.0, 24.0),
}
TOWER_COST = {"MonkeyApprentice": 400.0, "BananaFarm": 250.0, "Bloonchipper": 600.0, "MortarTower": 750.0}
TOWER_FLAG = {"MonkeyApprentice": 32768, "BananaFarm": 8192, "Bloonchipper": 1048576, "MortarTower": 4096}
UPGRADES = ((100.0, 200.0, 300.0, 400.0), (150.0, 250.0, 350.0, 450.0))
POWER_MODE = {"TrackPower_MonkeyGlue": "Tower", "EconomyPower_EcoBoost": "InstantUse",
              "BloonPower_ImprovedBoost": "InstantUse"}
BOOSTS = ((50, 2), (300, 15), (1000, 70), (7500, 700))  # IncomeBoostButtons.json Buttons (Cost, Boost)
MODES = ["First", "Last", "Close", "Strong"]
#: the containers a selected tower's panel replaces in the fake (extra._id; a test behaviour of the fake client)
BOTTOM_PANELS = ("shop_panel", "send_panel", "income_panel")


def _w(row_id, rect, *, name=None, sprite=None, extra=None, text=None, children=(), visible=True, enabled=True,
       handle=None):
    """One widget of derived row ``row_id``: its class, literal name (or a name its pattern accepts), a sprite of
    the row's, the row's first evidence line; ``extra.derived`` marks it. ``handle``: the test's ``extra._id``."""
    r = derived_row(row_id)
    nm = r["name"] if name is None else name
    assert (nm == r["name"]) if r["name"] is not None else re.search(r["name_pattern"], nm), (row_id, nm)
    if sprite is not None:
        assert sprite in (r.get("sprites") or ()) or any(s.startswith("<") for s in r.get("sprites") or ()), sprite
    ex = {"derived": True, "row": row_id, "evidence": r["evidence"][0]}
    if sprite is not None:
        ex["sprite"] = sprite
    ex.update(extra or {})
    if handle is not None:
        ex["_id"] = handle
    d = {"cls": r["cls"], "name": nm, "rect": list(rect), "button": r["button"], "touch": r["touch"],
         "visible": visible, "enabled": enabled, "extra": ex, "children": list(children)}
    if text is not None:
        d["text"] = text
    return d


def _plain(cls, rect, *, text=None, touch=False, children=(), handle=None, visible=True):
    """A structural object of a derived row's screen (a container CSprite, a CDynamicScroller, a column item, a
    CTextObject carrying a derived text literal)."""
    d = {"cls": cls, "rect": list(rect), "button": False, "touch": touch, "visible": visible, "children": list(children),
         "extra": {"structural": True, **({"_id": handle} if handle else {})}}
    if text is not None:
        d["text"] = text
    return d


def _walk(ws):
    for w in ws:
        yield w
        yield from _walk(w.get("children") or ())


def _walk_screens(screens):
    for s in screens:
        yield s
        yield from _walk_screens(s.get("children") or ())


def _hid(w) -> str:
    """A widget's test handle: ``extra._id``, else its name."""
    return str((w.extra if hasattr(w, "extra") else w.get("extra") or {}).get("_id")
               or (w.name if hasattr(w, "name") else w.get("name")) or "")


def _inside(p, r):
    r = tuple(r)
    return r[0] <= p[0] <= r[0] + r[2] and r[1] <= p[1] <= r[1] + r[3]


def _centre(w):
    r = tuple(w.rect)
    return r[0] + r[2] / 2.0, r[1] + r[3] / 2.0


def fake_gd():
    def td(cost):
        return SimpleNamespace(base_cost=cost, upgrade_prices=UPGRADES, legal_combos=None, available_target_modes=(),
                               raw={})

    return SimpleNamespace(towers={k: td(v) for k, v in TOWER_COST.items()},
                           rules=SimpleNamespace(price_modifier=1.0, camo_unlock_round=12, regen_unlock_round=8,
                                                 disable_regen_bloons=False),
                           powers={k: SimpleNamespace(placement_mode=v, max_cooldown=60.0) for k, v in POWER_MODE.items()})


class FakeClient:
    """The game for the enactor: UI snapshots generated from the derived table (``snapshot``), the input backend
    (``click`` / ``move`` / ``key`` / ``sleep``, window points) and the memory frames (``frame``)."""

    def __init__(self, side="left", *, cash=5000.0, income=250.0, rnd=6, towers=(), win=None):
        self.side = SIDES[side]
        self.slot = int(self.side["match"]["local_slot"])
        self.rects = _rects(self.side["match"])
        self.arena = self.side["hud"] == "arena"
        self.win = win or Win()
        self.lock = threading.RLock()
        self.tick, self.round, self.cash, self.income = 100, rnd, float(cash), float(income)
        self.towers: dict[int, dict] = {}
        self.tower_ids: dict[int, dict[int, int]] = {0: {}, 1: {}}
        self._next = 1
        for t in towers:
            self.add_tower(*t)
        self.held = None
        self.selected = None
        self.scroll = 0  # the send scroller's first visible column (NextPage +4, PrevPage -4, clamped)
        self.toggles = {"camo": False, "regrow": False}
        self.rules_popup = False
        self.confirm_popup = False
        self.end_screen = False
        self.pending_power = None
        self.powers = {p: {"uses": 3, "ready_in": 0.0} for p in POWERS}
        top, bottom = send_grid()
        names = list(top) + list(bottom)
        self.send_menu = {bs: {"cost": 25.0 + 17.0 * i, "unlocked": True} for i, bs in enumerate(names)}
        self.disabled: set[str] = set()
        self.removed: set[str] = set()
        self.panel_identity = None  # (type, gid) the panel shows instead of the selected tower's
        self.panel_extra = None  # the panel screen's extra (default: tower_type / tower_id / tower_flag)
        self.upgrade_avail: dict[int, int] = {}  # path -> SetAvailability state planted
        self.place_selects = True
        self.collectables: list[dict] = []
        self.inputs: list[tuple] = []
        self._new: list[tuple] = []
        self.ghost: bool | None = None
        self.ghost_at: tuple[float, float] | None = None  # the ghost's ghost_pos (game units)
        #: the ghost ignores the first this many held moves (E10 match 5: it stayed at the card); 1e9 = never moves
        self.ghost_follows_after: float = 0
        self.moves_held = 0
        self.extra_over: dict[str, dict] = {}
        self.cover_over: str | None = None
        self.win_state: int = 0
        self.geo_over: dict = {}  # geometry fields overridden (an unknown mapping: input_scale 0)
        self.power_names = False  # extra.power published (the live run passes the trace's names); else the flag
        self.geom_over: dict = {}  # GEOM entries replaced (E10 match 4's real rects)
        #: E10 match 4's client: the send panel stays shown under a tower panel, and a touch reaches every screen's
        #: enabled button under the point (the panel's FirstUpgrade AND the PinkSpaced1 cell under it)
        self.real_dispatch = False
        self.sent: list[str] = []  # every send the client queued (stray ones included)

    # ---- state helpers ----
    def add_tower(self, type_name, x, y, p1=0, p2=0, targeting="First", ability=None):
        tid = self._next
        self._next += 1
        self.towers[tid] = {"type": type_name, "x": float(x), "y": float(y), "p1": p1, "p2": p2,
                            "targeting": targeting, "gid": 1000 + tid, "ability": ability}
        self.tower_ids[self.slot][1000 + tid] = tid
        return tid

    def _emit(self, kind, player, side, data):
        self._new.append((kind, player, side, data))

    def window_of(self, gx, gy):
        return tuple(round(v, 1) for v in self.win.to_window(gx, gy))

    def widget(self, handle):
        """A widget of the current tree by its test handle (``extra._id``, else its name)."""
        return next(w for w in self.snapshot().widgets if w.kind != "screen" and _hid(w) == handle)

    def clicks(self):
        return [(x, y) for k, *p in self.inputs if k == "click" for x, y in [p]]

    # ---- the derived tree ----
    def _ncols(self):
        top, bottom = send_grid()
        return max(4, len(top), len(bottom))

    def _hud(self):
        ws = []
        for i, p in enumerate(POWERS):
            st = self.powers[p]
            ex = {"power_flag": POWER_FLAGS[p], **({"power": p} if self.power_names else {})}
            ws.append(_w("power_button", GEOM["powers"][i], name=f"Power_{POWER_FLAGS[p]}", sprite="powers_button",
                         extra=ex, enabled=st["uses"] > 0 and st["ready_in"] <= 0.0, handle=p))
        ws.append(_w("rules_button", GEOM["rules"], sprite="round_button"))
        ws.append(_w("quit_button", GEOM["quit"], children=[_plain("CTextObject", GEOM["quit"], text="Quit?")]))
        return {"cls": "CGameHudScreen_Tablet", "name": "GameHud",
                "widgets": [_plain("CSprite", GEOM["hud"], children=ws)]}

    def _shop(self):
        cards = []
        w, h = GEOM["card_wh"]
        for i, t in enumerate(LOADOUT):  # the derived shop order: card i = the match's tower list element i
            avail = 0 if self.cash >= TOWER_COST[t] else 1
            icon = TOWER_ICONS[t]
            cards.append(_w("shop_card", (GEOM["cards_x"][i], GEOM["card_y"], w, h),
                            sprite=icon if avail == 0 else icon + "_greyed", handle=t,
                            extra={"tower": t, "tower_type": t, "icon": icon, "tower_flag": TOWER_FLAG[t],
                                   "availability": avail, "available": avail == 0, "grey": avail != 0}))
        ability = [t for t in self.towers.values() if t["type"] in ABILITY_ICONS]
        abil = [_w("ability_button", GEOM["ability"], sprite=ABILITY_ICONS["MortarTower"][0], handle="Ability",
                   visible=bool(ability))]
        return {"cls": "CTowerSelectionScreen_Tablet", "name": "TowerSelection", "widgets": [
            _plain("CSprite", GEOM["shop"], handle="shop_panel", children=[
                _plain("CDynamicScroller", GEOM["shop_scroller"], touch=True, children=cards)]),
            _plain("CDynamicScroller", GEOM["ability_scroller"], touch=True, children=abil)]}

    def _send(self):
        top, bottom = send_grid()
        G = {**GEOM, **self.geom_over}
        cw, ch = G["cell_wh"]
        items = []
        for c in range(self._ncols()):
            k = c - self.scroll
            on_page = 0 <= k < 4
            # E10 match 4's real tree: the column after the page is drawn under NextPage (visible) and every column
            # off the page is disabled; ``enabled`` is the page, the padlock (``locked``) is the unlock round
            seen = on_page or k == 4
            cx = G["cells_x"][k] if on_page else G["cells_x"][0] + G["pitch"] * k
            cells = []
            for row, names in enumerate((top, bottom)):
                if c >= len(names):
                    continue
                bs = names[c]
                bloon = bloon_of_set(bs)
                cy = G["cells_y"][row]
                r = (cx - cw / 2, cy - ch / 2, cw, ch)
                cells.append(_w("send_cell", r, sprite="tower_thumbs_box", handle=bs, visible=seen, enabled=on_page,
                                extra={"bloon": bloon, "bloon_flag": BLOON_TYPE_FLAGS[bloon],
                                       "locked": not self.send_menu[bs]["unlocked"]},
                                children=[_plain("CTextObject", (r[0], r[1] + 20, cw, 7),
                                                 text=f"${self.send_menu[bs]['cost']:g}", visible=seen)]))
            items.append(_plain("CBloonButtonScrollerItem", (cx - cw / 2, G["cells_y"][0] - ch / 2, cw, 2 * ch),
                                children=cells, visible=seen))
        tog = []
        for key, row_id, rect in (("camo", "camo_toggle", G["camo"]), ("regrow", "regen_toggle", G["regen"])):
            locked = (key == "camo" and self.round < 12) or (key == "regrow" and self.round < 8)
            tog.append(_w(row_id, rect, sprite="tower_thumbs_box", extra={"on": self.toggles[key], "locked": locked}))
        return {"cls": "CBloonSpawningScreen_Tablet", "name": "BloonSpawning", "widgets": [
            # the real tree's order (E10 match 4): the toggles, the scroller, then the chevrons (drawn over column 4)
            _plain("CSprite", G["send"], handle="send_panel", children=[
                *tog, _plain("CDynamicScroller", G["send_scroller"], touch=True, children=items),
                _w("prev_page", G["prev"], sprite="left_arrow"), _w("next_page", G["next"], sprite="right_arrow")])]}

    def _income(self):
        bw, bh = GEOM["boost_wh"]
        btns = []
        for i, (cost, boost) in enumerate(BOOSTS):
            r = (GEOM["boosts_x"][i], GEOM["boost_y"], bw, bh)
            btns.append(_w("income_button", r, sprite="income_button_yellow", handle=f"IncomeBoost{i}",
                           extra={"cost": cost, "boost": boost, "index": i},
                           children=[_plain("CTextObject", (r[0], r[1], bw, 10), text=f"+{boost}"),
                                     _plain("CTextObject", (r[0], r[1] + 30, bw, 10), text=f"${cost}")]))
        return {"cls": "CIncomeBoostScreen_Tablet", "name": "IncomeBoost", "widgets": [
            _plain("CSprite", GEOM["income"], handle="income_panel", children=btns)]}

    def _panel(self):
        t = self.towers[self.selected]
        typ, gid = self.panel_identity or (t["type"], t["gid"])
        holders = []
        for path, name in enumerate(("FirstUpgrade", "SecondUpgrade")):
            tier = (t["p1"], t["p2"])[path]
            state = self.upgrade_avail.get(path, 6 if tier >= 4 else (0 if self.cash >= UPGRADES[path][tier] else 1))
            texts = {1: "CAN'T\nAFFORD", 3: "UPGRADE\nPATH\nCLOSED", 4: "LOCKED", 5: "XP TO\nUNLOCK",
                     6: "MAX\nUPGRADES"}
            r = {**GEOM, **self.geom_over}["up"][path]
            kids = [_plain("CTextObject", (r[0], r[1], r[2], 10), text="Next upgrade" if state in (0, 1, 2) else ""),
                    _plain("CTextObject", (r[0], r[1] + 12, r[2], 10), text=texts.get(state, ""))]
            holders.append(_plain("CTowerUpgradeButtons_Tablet", r, children=[
                _w("upgrade_button", r, name=name, sprite="upgrade_box_red_greyscale", enabled=state == 0, handle=name,
                   children=kids)]))
        target = []
        if len(MODES) > 1:
            target = [_w("prev_target", GEOM["tprev"], sprite="arrow"), _w("next_target", GEOM["tnext"], sprite="arrow")]
        ex = self.panel_extra if self.panel_extra is not None else {"tower_type": typ, "tower_id": gid,
                                                                     "tower_flag": TOWER_FLAG.get(typ, 1)}
        return {"cls": "CTowerUpgradeScreen_Tablet", "name": "TowerUpgrade", "extra": dict(ex), "widgets": [
            _plain("CSprite", GEOM["panel"], children=[
                _w("info_button", GEOM["info"], sprite="info_icon"), *holders,
                _w("sell_button", GEOM["sell"], sprite="sell_box"),
                _plain("CTextObject", GEOM["sell"], text="$100"),
                _w("target_box", GEOM["target_box"], sprite="target_box", handle="target_box", children=[
                    _plain("CTextObject", GEOM["target_box"], text=f"Target: {t['targeting']}")]), *target])]}

    def tree(self) -> dict:
        panel = self.selected is not None
        game = {"cls": "CGameScreen", "name": "GameScreen", "top": True,
                "widgets": [_plain("CSprite", (0.0, 0.0, 512.0, 384.0))], "children": [
                    {"cls": "CInGameBorders", "name": "InGameBorders", "widgets": [
                        _w("borders", (-25.8, 0.0, 25.8, 384.0), sprite="in_game_edge_left"),
                        _w("borders", (512.0, 0.0, 25.8, 384.0), sprite="in_game_edge_right")]},
                    self._hud(), self._shop(), self._send() if self.arena else self._income(),
                    {"cls": "CCannedChatScreen", "name": "CannedChat",
                     "widgets": [_w("canned_chat", GEOM["chat"], name="")]}]}
        screens = [game]
        if panel:
            game["children"].append(self._panel())
        if self.ghost is not None and self.held is not None:
            gx = {"placement_valid": self.ghost}
            if self.ghost_at is not None:
                gx.update(ghost_pos=self.ghost_at, ghost_tower_id=1, ghost_tower_flag=TOWER_FLAG.get(self.held, 1))
            game["children"].append({"cls": "CTowerPlacementScreen", "extra": gx,
                                     "widgets": [_w("placement_trash", GEOM["trash"], sprite="bin")]})
        if self.cover_over is not None:  # the canned chat's choices drawn last, over that widget (a derived widget)
            r = next(w["rect"] for s in _walk_screens(screens) for w in _walk(s.get("widgets") or ())
                     if _hid(w) == self.cover_over)
            game["children"].append({"cls": "CCannedChatScreen", "name": "CannedChat2",
                                     "widgets": [_w("canned_chat", r, name="Set_Next")]})
        for flag, scr in ((self.rules_popup, {"cls": "CRuleSetPopup", "name": "RuleSetPopup", "popup": True, "z": -10.0,
                                              "widgets": [_plain("CSprite", (0.0, 0.0, 512.0, 384.0), children=[
                                                  _plain("CTextObject", (156.0, 90.0, 200.0, 20.0), text="RULES"),
                                                  _w("rules_dont_show", GEOM["dont_show"]),
                                                  _w("rules_continue", GEOM["continue"], sprite="club_room_close")])]}),
                          (self.confirm_popup, {"cls": "CConfirmationScreen", "name": "ConfirmationScreen",
                                                "popup": True, "z": -5.0,
                                                "widgets": [_plain("CSprite", (100.0, 100.0, 312.0, 200.0), children=[
                                                    _plain("CTextObject", (156.0, 120.0, 200.0, 20.0), text="SURRENDER?"),
                                                    _w("confirm_yes", GEOM["yes"]), _w("confirm_no", GEOM["no"])])]}),
                          (self.end_screen, {"cls": "CEndGameScreen", "name": "EndGameScreen",
                                             "widgets": [_w("end_home", GEOM["home"], text="HOME")]})):
            if flag:
                game["top"] = False
                screens.append(scr)
        for s in _walk_screens(screens):
            for w in _walk(s.get("widgets") or ()):
                ex = w.setdefault("extra", {})
                if panel and ex.get("_id") in BOTTOM_PANELS and not (self.real_dispatch and ex["_id"] == "send_panel"):
                    w["visible"] = False  # the fake: the tower panel replaces the shop and the send / income panel
                ex.update(self.extra_over.get(_hid(w) or "", {}))
            s["widgets"] = self._prune(s.get("widgets") or [])
        out = {"tick": self.tick, "screens": screens}
        if self.win_state or self.geo_over:
            out["geometry"] = {"input_scale": 2.0, "input_off_x": 0.0, "input_off_y": 0.0, "true_height": 742,
                               "win_x": 0.0, "win_y": 0.0, "win_w": 1089.0, "win_h": 770.0, "view_x": 0.0,
                               "view_y": 0.0, "view_w": 1089.0, "view_h": 742.0, "win_state": self.win_state,
                               **self.geo_over}
        return out

    def _prune(self, ws):
        out = []
        for w in ws:
            if _hid(w) in self.removed:
                continue
            if _hid(w) in self.disabled:
                w["enabled"] = False
            w["children"] = self._prune(w.get("children") or [])
            out.append(w)
        return out

    def snapshot(self):
        with self.lock:
            return snapshot_from_json(self.tree(), source="fake client (derived)")

    # ---- the input backend ----
    def move(self, x, y):
        with self.lock:
            self.inputs.append(("move", round(x, 1), round(y, 1)))
            gx, gy = self.win.to_game(x, y)
            self.moves_held += self.held is not None
            if self.held is not None and self.ghost_follows_after < self.moves_held:
                self.ghost_at = (round(gx, 2), round(gy, 2))  # the ghost follows the pointer
            a, b, c, d = self.rects[self.slot]
            lx, ly = gx - a, gy - c
            for p in list(self.collectables):
                if math.hypot(p["x"] - lx, p["y"] - ly) <= 20.0:
                    self.collectables.remove(p)
                    self.cash += p["value"]

    def key(self, name):
        with self.lock:
            self.inputs.append(("key", name))
            if name != "escape":
                return
            if self.rules_popup:
                self.rules_popup = False
            elif self.selected is not None:
                self.selected = None
            self.held = None
            self.pending_power = None

    def sleep(self, s):
        time.sleep(s)

    def click(self, x, y, button="left"):
        with self.lock:
            self.inputs.append(("click", round(x, 1), round(y, 1)))
            gp = self.win.to_game(x, y)
            snap = self.snapshot()
            for flag, cls in ((self.confirm_popup, "CConfirmationScreen"), (self.rules_popup, "CRuleSetPopup")):
                if flag:  # modal: only its own buttons take a click
                    for w in snap.widgets:
                        if w.screen == cls and w.button and _inside(gp, w.rect):
                            if w.name == "ConfirmYes":
                                self.end_screen = True  # surrendered
                            if cls == "CConfirmationScreen":
                                self.confirm_popup = False
                            elif w.name == "Continue":
                                self.rules_popup = False
                    return
            # the touch goes to the deepest touch target (an IInput widget) under the point; sprites take none
            hits = [w for w in snap.widgets if w.kind != "screen" and w.visible and (w.button or w.touch)
                    and _inside(gp, w.rect)]
            hit = max(hits, key=lambda w: w.depth) if hits else None
            if self.selected is not None:
                root = snap.screen_widget("CTowerUpgradeScreen_Tablet")
                on_panel = [w for w in hits if w.screen == "CTowerUpgradeScreen_Tablet"]
                if on_panel:
                    self._panel_click(max(on_panel, key=lambda w: w.depth))
                    if self.real_dispatch:  # the send screen's buttons under the point take the touch too
                        for w in hits:
                            if w.screen == "CBloonSpawningScreen_Tablet" and w.button:
                                self._hud_click(w, gp, snap)
                    return
                if root is not None and _inside(gp, root.rect):
                    return  # the panel covers the HUD under it
            if hit is not None:
                self._hud_click(hit, gp, snap)
                return
            self._field_click(gp)

    def _panel_click(self, w):
        tid = self.selected
        t = self.towers[tid]
        if not w.enabled:
            return
        if w.name in ("FirstUpgrade", "SecondUpgrade"):
            path = 0 if w.name == "FirstUpgrade" else 1
            tier = (t["p1"], t["p2"])[path]
            price = UPGRADES[path][tier]
            if self.cash >= price:
                self.cash -= price
                t["p1" if path == 0 else "p2"] += 1
                self._emit(EventKind.TOWER_UPGRADED, self.slot, self.slot,
                           {"tower_id": tid, "path": path, "tier": tier + 1, "cost": price})
        elif w.name == "Sell":
            del self.towers[tid]
            self.cash += 100.0
            self.selected = None
            self._emit(EventKind.TOWER_SOLD, self.slot, self.slot, {"tower_id": tid, "value": 100.0})
        elif w.name in ("NextTargetMode", "PrevTargetMode"):  # ChangeTargetMode(+-1), wrapping
            step = 1 if w.name == "NextTargetMode" else -1
            t["targeting"] = MODES[(MODES.index(t["targeting"]) + step) % len(MODES)]
            self._emit(EventKind.TARGETING_CHANGED, self.slot, self.slot, {"tower_id": tid, "mode": t["targeting"]})
        elif w.name == "Info":
            raise AssertionError("Info is never clicked")

    def _hud_click(self, w, gp, snap):
        screen = w.screen
        if w.cls == "CDynamicScroller" and screen == "CTowerSelectionScreen_Tablet":
            # the scroller takes the touch: ScrollerClickedItem on the card under the point (+0x1a0 must be 0)
            cards = [c for c in snap.widgets if c.cls == "CTowerSelectionButtons" and c.under(w) and c.visible
                     and _inside(gp, c.rect)]
            if cards and cards[0].extra.get("availability") == 0 and cards[0].enabled:
                self.held = cards[0].extra["tower"]
                self.ghost_at = (round(gp[0], 2), round(gp[1], 2))  # the ghost starts at the card (E10 match 5)
                self.moves_held = 0
            return
        if not w.enabled:
            return
        if w.name in UINames().never_click:
            raise AssertionError(f"never-click widget {w.name} clicked")
        if w.cls == "CAbilityButton":  # FireNextWeapon: the next ready weapon of that ability
            t = next((t for t in self.towers.values() if t["type"] in ABILITY_ICONS and t["ability"] is not None
                      and t["ability"] <= 0.0), None)
            if t is not None:
                t["ability"] = 30.0
        elif screen == "CBloonSpawningScreen_Tablet":
            if w.name == "NextPage":
                self.scroll = min(self.scroll + 4, self._ncols() - 4)
            elif w.name == "PrevPage":
                self.scroll = max(self.scroll - 4, 0)
            elif w.name in ("Camo", "Regen"):
                key = "camo" if w.name == "Camo" else "regrow"
                if not w.extra.get("locked"):
                    self.toggles[key] = not self.toggles[key]
            elif w.name == "BloonSet":
                bs = w.extra["_id"]
                cost = self.send_menu[bs]["cost"]
                if self.cash >= cost and not w.extra.get("locked"):
                    self.cash -= cost
                    self.sent.append(bs + ("+regrow" if self.toggles["regrow"] else ""))
                    self._emit(EventKind.SEND_QUEUED, self.slot, 1 - self.slot,
                               {"bloonset": bs, "camo": self.toggles["camo"], "regrow": self.toggles["regrow"]})
        elif w.cls == "CPowerButton":
            p = POWER_BY_FLAG[w.extra["power_flag"]]
            if POWER_MODE[p] == "InstantUse":
                self._use_power(p)
            else:
                self.pending_power = p
        elif w.cls == "CIncomeBoostButton":
            cost, boost = BOOSTS[w.extra["index"]]
            if self.cash >= cost:
                self.cash -= cost
                self.income += boost

    def _use_power(self, power, at=None):
        p = self.powers[power]
        p["uses"] -= 1
        p["ready_in"] = 30.0
        self._emit(EventKind.POWER_ACTIVATED, self.slot, self.slot, {"power": power, "at": at})

    def _field_click(self, gp):
        a, b, c, d = self.rects[self.slot]
        if not (a <= gp[0] <= b and c <= gp[1] <= d):
            self.held = None  # the opponent's field (E10 match 3): nothing placed
            return
        lx, ly = gp[0] - a, gp[1] - c
        if self.held is not None:
            tid = self.add_tower(self.held, lx, ly)
            self.cash -= TOWER_COST[self.held]
            self._emit(EventKind.TOWER_PLACED, self.slot, self.slot,
                       {"type": self.held, "x": lx, "y": ly, "tower_id": tid, "cost": TOWER_COST[self.held]})
            self.held = None
            self.selected = tid if self.place_selects else None  # E10 match 2: a placed tower stays selected
            return
        if self.pending_power is not None:
            self._use_power(self.pending_power, (lx, ly))
            self.pending_power = None
            return
        near = [(math.hypot(t["x"] - lx, t["y"] - ly), tid) for tid, t in self.towers.items()]
        near = [n for n in near if n[0] <= 8.0]
        self.selected = min(near)[1] if near else None

    # ---- the memory frames ----
    def frame(self):
        with self.lock:
            self.tick += 1
            new, self._new = self._new, []
            evs = tuple(Event(k, self.tick, p, s, d) for k, p, s, d in new)
            towers = tuple(SimpleNamespace(id=tid, type_name=t["type"], x=t["x"], y=t["y"], p1=t["p1"], p2=t["p2"],
                                           kind="tower", targeting=t["targeting"],
                                           ability_ready=(((0, t["ability"]),) if t["ability"] is not None else ()),
                                           sell_value=100) for tid, t in self.towers.items())
            pickups = tuple(SimpleNamespace(**p) for p in self.collectables)
            powers = tuple(SimpleNamespace(power=k, uses_left=v["uses"], ready_in=v["ready_in"])
                           for k, v in self.powers.items())
            menu = tuple(SimpleNamespace(bloonset=k, cost=v["cost"], camo_cost=None, regrow_cost=None,
                                         income_change=0.0, unlocked=v["unlocked"]) for k, v in self.send_menu.items())
            me = SimpleNamespace(cash=self.cash, income=self.income, lives=150, powers=powers, loadout_towers=LOADOUT)
            obs = SimpleNamespace(tick=self.tick, round=self.round, player=self.slot, events=evs, match_over=False,
                                  me=me, my_board=SimpleNamespace(map_side=("left", "right")[self.slot], towers=towers,
                                                                  collectables=pickups),
                                  send_menu=menu if self.arena else ())
            t = time.monotonic()
            return SimpleNamespace(seq=self.tick, observation=obs, estimate=SimpleNamespace(observation=obs),
                                   t_capture_start=t, t_capture_end=t, t_built=t, t_perceived=t, game_t=t)


def _names():
    return SimpleNamespace(power=lambda f: POWER_BY_FLAG.get(int(f), f"?{f}"))


class Rig:
    """The enactor on a fake client, with a frame thread at ~200 Hz."""

    def __init__(self, side="left", *, to_window=None, human=None, **kw):
        """``human``: the planner's gap tables / jitter RNG (``screen.actuator.HumanGaps``); None here (the exact
        click points and no waits the tests below pin), on in the human-timing tests at the end."""
        self.game = FakeClient(side, **kw)
        g = self.game
        imp = SimpleNamespace(ctx=SimpleNamespace(rects=g.rects, local_slot=g.slot, names=_names()),
                              tower_ids=g.tower_ids)
        self.results = []
        feed = SimpleNamespace(importer=imp, note_results=self.results.extend)
        self.enactor = UIEnactor(
            feed, g, to_window or g.win.to_window, g, fake_gd(), dry_run=False, guard=OK_GUARD, timing=FAST,
            planner_kw=dict(ui_wait_s=0.3, select_wait_s=0.3, place_panel_wait_s=0.1, ui_poll_s=0.002,
                            ability_icons=ABILITY_ICONS, human=human),
            executor_kw=dict(publish_slack=0.1),
            actuator_kw=dict(max_rate_s=None, max_actions=None,
                             verify_bounds={"SendBloons": 0.6, "PlaceTower": 0.6, "*": 0.6}))
        self.lock = threading.Lock()
        self._stop = threading.Event()
        self.enactor.observe(g.frame())
        self.thread = threading.Thread(target=self._frames, daemon=True)
        self.thread.start()

    def _frames(self):
        while not self._stop.is_set():
            with self.lock:
                self.enactor.observe(self.game.frame())
            time.sleep(0.005)

    def run(self, action, timeout=6.0, tag=None):
        """``tag`` ([live-urgency]): the decision side's urgency tag, handed to the enactor before the submit."""
        with self.lock:
            st = self.game.frame()
            self.enactor.observe(st)
            if tag is not None:
                self.enactor.tag(action, tag)
            t = self.enactor.submit(action, tick=int(st.observation.tick), decision=1)
        t_end = time.monotonic() + timeout
        got = []
        while time.monotonic() < t_end:
            got += self.enactor.poll()
            r = next((r for r in got if r.ticket.id == t.id), None)
            if r is not None:
                return r
            time.sleep(0.005)
        raise AssertionError(f"no result for {action!r} within {timeout} s")

    def close(self):
        self._stop.set()
        self.thread.join(2.0)
        self.enactor.close()


@pytest.fixture()
def rig_factory():
    rigs = []

    def make(side="left", **kw):
        r = Rig(side, **kw)
        rigs.append(r)
        return r

    yield make
    for r in rigs:
        r.close()


def _steps(r):
    return [e.get("step") for e in evidence_of(r) if "step" in e]


def _assert_refused(r, game, *, contains="", rejected=None, n0=0):
    """Refused with nothing sent: ``game`` has its ``n0`` inputs from before the action only."""
    assert r.status == "refused", (r.status, r.reason)
    assert contains in r.reason, r.reason
    if rejected is not None:
        assert r.detail.get("rejected") == rejected, r.detail
    assert len(game.inputs) == n0, game.inputs
    assert r.t_input is None


def test_every_generated_widget_is_a_derived_row():
    """The fake's trees hold only derived rows' widgets (and structural containers / texts): each carries its row,
    matches it (class + literal name / pattern), and every in-match row the enactor acts on appears."""
    g = FakeClient("left", towers=[("MortarTower", 60.0, 60.0, 0, 0, "First", 0.0)])
    g.selected, g.rules_popup, g.confirm_popup = 1, True, True
    seen = set()
    for side in ("left", "practice"):
        g.arena = side == "left"
        for w in g.snapshot().widgets:
            if w.kind == "screen":
                continue
            ex = w.extra
            assert ex.get("derived") or ex.get("structural"), (w.cls, w.name)
            if ex.get("derived"):
                r = derived_row(ex["row"])
                assert row_matches(r, w) and ex["evidence"] == r["evidence"][0], (w.cls, w.name, r["id"])
                seen.add(r["id"])
            else:
                assert not w.name, (w.cls, w.name)  # nothing named outside the table
    assert {"shop_card", "send_cell", "prev_page", "next_page", "camo_toggle", "regen_toggle", "power_button",
            "income_button", "upgrade_button", "sell_button", "target_box", "next_target", "ability_button",
            "rules_continue", "confirm_no", "confirm_yes", "quit_button"} <= seen


# ------------------------------------------------------------------------------------------------------------------
# 4. PlaceTower
# ------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("side", ["left", "right"])
def test_place_tower_clicks_the_card_then_our_field_then_escapes_the_panel(rig_factory, side):
    rig = rig_factory(side)
    g = rig.game
    r = rig.run(PlaceTower("Bloonchipper", 112.0, 214.0))
    assert r.status == "ok", (r.reason, evidence_of(r))
    card = g.widget("Bloonchipper")
    field_game = FieldMap.from_rects(g.rects, g.slot).to_game(112.0, 214.0)
    assert field_game == ((128.0 if g.slot == 0 else 368.0), 214.0)
    assert g.inputs[0] == ("click",) + g.window_of(*_centre(card))
    assert g.inputs[0][1:] == (326.0, 687.5)  # match 3's landed shop card 2 point
    assert ("move",) + g.window_of(*field_game) in g.inputs and ("click",) + g.window_of(*field_game) in g.inputs
    assert g.inputs[-1] == ("key", "escape"), "the placed tower's panel is closed"
    assert g.selected is None and [t["type"] for t in g.towers.values()] == ["Bloonchipper"]
    ev = evidence_of(r)
    click_card = next(e for e in ev if e.get("step") == "shop card Bloonchipper")
    # row shop_card: an unnamed CTowerSelectionButtons under the shop screen, told by its extra.tower (+0x158)
    assert "CTowerSelectionScreen_Tablet/" in click_card["widget"]["path"]
    assert click_card["widget"]["cls"] == "CTowerSelectionButtons" and click_card["widget"]["name"] == ""
    assert any(e.get("step") == "shop card Bloonchipper read back" for e in ev)
    place = next(e for e in ev if str(e.get("step", "")).startswith("place Bloonchipper"))
    assert place["slot"] == g.slot and place["game"] == list(field_game) and place["field"] == [112.0, 214.0]
    assert r.detail["effect"]["event"] == "tower_placed" and r.detail["effect"]["type"] == "Bloonchipper"


def test_right_side_placement_reproduces_match3s_click_on_our_field(rig_factory):
    """Match 3's first placement, Bloonchipper (112, 214): the old mapping clicked window (297.2, 442.1), the
    opponent's field; the UI enactor clicks rect1's point (761, 441.5) and the tower lands."""
    rig = rig_factory("right")
    r = rig.run(PlaceTower("Bloonchipper", 112.0, 214.0))
    assert r.status == "ok", r.reason
    field_clicks = [c for c in rig.game.clicks() if c[1] < 600.0]
    assert field_clicks == [(760.9, 441.5)], rig.game.inputs
    assert (297.2, 442.1) not in rig.game.clicks()


def test_the_shop_order_is_the_loadout_order(rig_factory):
    """Rule shop_order: CreateTowerScroller adds one card per element of the match's tower list, in order; a tree
    whose card i is another tower is refused (the cards would not be the ones the bot thinks)."""
    g = FakeClient("left")
    p = UIActionPlanner(None, fake_gd(), (), (), ui=g, to_window=g.win.to_window, ability_icons=ABILITY_ICONS)
    s = g.snapshot()
    assert [c.extra["tower"] for c in p.shop_cards(s)] == list(LOADOUT)
    assert p.card_order_problem(s, "Bloonchipper", LOADOUT) is None
    assert "is not the loadout order" in p.card_order_problem(s, "BananaFarm", ("BananaFarm", "MonkeyApprentice",
                                                                                "Bloonchipper", "MortarTower"))


def test_a_placement_with_a_tower_panel_open_presses_escape_first(rig_factory):
    rig = rig_factory(towers=[("BananaFarm", 60.0, 60.0)])
    g = rig.game
    g.selected = 1  # E10 match 2: the farm's panel covers the shop (shop card 2 sits under its Sell box)
    r = rig.run(PlaceTower("Bloonchipper", 112.0, 214.0))
    assert r.status == "ok", r.reason
    assert g.inputs[0] == ("key", "escape"), g.inputs
    assert 1 in g.towers, "the farm was not sold"
    assert any(e.get("step") == "escape" and "tower panel" in e.get("why", "") for e in evidence_of(r))


def test_the_rules_popup_is_closed_by_its_continue_first(rig_factory):
    rig = rig_factory()
    g = rig.game
    g.rules_popup = True  # E10 match 1: the match started under CRuleSetPopup
    close = g.widget("Continue")  # row rules_continue (DontShowCheck beside it is never clicked)
    assert close.screen == "CRuleSetPopup" and close.extra["row"] == "rules_continue"
    r = rig.run(PlaceTower("BananaFarm", 60.0, 100.0))
    assert r.status == "ok", r.reason
    assert g.inputs[0] == ("click",) + g.window_of(*_centre(close))
    assert ("key", "escape") not in g.inputs[:1]


def test_a_confirmation_popup_is_closed_by_confirm_no_never_yes(rig_factory):
    """Rule popup_close: CConfirmationScreen (the surrender question) closes with ConfirmNo; ConfirmYes (surrender:
    CGameHudScreen::Quit) is a never-click row."""
    rig = rig_factory()
    g = rig.game
    g.confirm_popup = True
    no, yes = g.widget("ConfirmNo"), g.widget("ConfirmYes")
    r = rig.run(PlaceTower("BananaFarm", 60.0, 100.0))
    assert r.status == "ok", r.reason
    assert g.inputs[0] == ("click",) + g.window_of(*_centre(no))
    assert ("click",) + g.window_of(*_centre(yes)) not in g.inputs and not g.end_screen


def test_an_end_screen_refuses_every_action(rig_factory):
    rig = rig_factory()
    g = rig.game
    g.end_screen = True
    r = rig.run(PlaceTower("BananaFarm", 60.0, 100.0))
    _assert_refused(r, g, contains="the match is over: end screen CEndGameScreen")


def test_a_popup_that_does_not_cover_the_target_is_left_alone(rig_factory):
    rig = rig_factory("right")  # CCannedChatScreen is in the tree at the left edge
    r = rig.run(PlaceTower("BananaFarm", 60.0, 100.0))
    assert r.status == "ok", r.reason
    assert not any(e.get("step") == "escape" for e in evidence_of(r)[:2])


@pytest.mark.parametrize("case", ["cash", "loadout", "illegal", "outside", "under_hud", "no_card", "card_disabled"])
def test_placement_preconditions_refuse_before_any_input(rig_factory, case):
    kw = {"cash": 100.0} if case == "cash" else {}
    rig = rig_factory(**kw)
    g = rig.game
    action = PlaceTower("Bloonchipper", 112.0, 214.0)
    want = {"cash": "insufficient_cash", "loadout": "not_in_loadout", "illegal": "invalid_placement",
            "outside": "invalid_placement", "under_hud": "invalid_placement", "no_card": None, "card_disabled": None}
    if case == "loadout":
        action = PlaceTower("DartMonkey", 112.0, 214.0)
    elif case == "illegal":
        rig.enactor.planner._placeable = lambda tower, est: (lambda x, y: False)
    elif case == "outside":
        action = PlaceTower("Bloonchipper", 250.0, 214.0)
    elif case == "under_hud":
        action = PlaceTower("Bloonchipper", 210.0, 20.0)  # game (226, 20): under the first power button
    elif case == "no_card":
        g.removed.add("Bloonchipper")
    elif case == "card_disabled":
        g.disabled.add("Bloonchipper")
    r = rig.run(action)
    _assert_refused(r, g, rejected=want[case],
                    contains={"no_card": "no shop card widget", "card_disabled": "disabled"}.get(case, ""))
    if case == "no_card":  # the refusal shows what the shop screen does hold
        assert "CTowerSelectionButtons" in r.reason and "'BananaFarm'" in r.reason, r.reason
        miss = next(e for e in evidence_of(r) if "missing" in e)
        assert miss["screen"] == "CTowerSelectionScreen_Tablet" and len(miss["buttons"]) >= 3
    assert g.towers == {}


def test_a_moved_window_is_followed(rig_factory):
    win = Win()
    rig = rig_factory(win=win)
    g = rig.game
    r1 = rig.run(PlaceTower("BananaFarm", 60.0, 100.0))
    win.origin = (37.0, -12.0)  # the window moved: the next clicks follow
    r2 = rig.run(PlaceTower("BananaFarm", 160.0, 100.0))
    assert r1.status == r2.status == "ok", (r1.reason, r2.reason)
    gp = FieldMap.from_rects(g.rects, 0).to_game(160.0, 100.0)
    assert ("click",) + g.window_of(*gp) in g.inputs
    assert ("click",) + tuple(round(v, 1) for v in Win().to_window(*gp)) not in g.inputs


def test_a_lost_window_ends_the_action(rig_factory):
    rig = rig_factory(to_window=lambda x, y: None)
    r = rig.run(PlaceTower("BananaFarm", 60.0, 100.0))
    assert r.status == "refused" and "no window" in r.reason, r.reason
    assert rig.game.inputs == []


def test_a_placement_the_client_ignores_fails_with_its_evidence(rig_factory):
    rig = rig_factory()
    g = rig.game
    g._field_click = lambda gp: None  # the click lands nowhere
    r = rig.run(PlaceTower("BananaFarm", 60.0, 100.0))
    assert r.status == "failed" and r.reason.startswith("verify failed"), r.reason
    assert "place BananaFarm at 60.0,100.0" in _steps(r) and r.t_input is not None


def test_a_red_placement_ghost_is_not_clicked_and_escaped(rig_factory):
    """placement-invalid-spot: after the hover the client's ghost is red: Escape, no field click, failed."""
    rig = rig_factory()
    g = rig.game
    g.ghost = False
    r = rig.run(PlaceTower("Bloonchipper", 112.0, 214.0))
    assert r.status == "failed" and "ghost is red" in r.reason, r.reason
    field = g.window_of(*FieldMap.from_rects(g.rects, g.slot).to_game(112.0, 214.0))
    assert ("click",) + field not in g.inputs and ("move",) + field in g.inputs
    assert g.inputs[-1] == ("key", "escape") and g.towers == {}
    assert next(e for e in evidence_of(r) if e.get("step") == "placement ghost")["valid"] is False
    g.ghost = True  # black: clicked
    r = rig.run(PlaceTower("Bloonchipper", 112.0, 214.0))
    assert r.status == "ok", r.reason
    assert next(e for e in evidence_of(r) if e.get("step") == "placement ghost")["valid"] is True


def test_a_red_ghost_still_at_the_card_is_not_a_refusal(rig_factory):
    """E10 match 5: the red verdict was read with the ghost at the shop card. The ghost never reaches the spot: no
    refusal, the move is re-sent once, the click goes after the wait, "ghost not at spot" is logged."""
    rig = rig_factory()
    g = rig.game
    g.ghost = False
    g.ghost_follows_after = 1e9  # stays at the card
    r = rig.run(PlaceTower("Bloonchipper", 112.0, 214.0))
    assert "ghost is red" not in (r.reason or ""), r.reason
    field = g.window_of(*FieldMap.from_rects(g.rects, g.slot).to_game(112.0, 214.0))
    assert g.inputs.count(("move",) + field) == 2 and ("click",) + field in g.inputs
    assert g.inputs.index(("click",) + field) > max(i for i, e in enumerate(g.inputs) if e == ("move",) + field)
    ev = evidence_of(r)
    pg = next(e for e in ev if e.get("step") == "placement ghost")
    assert pg["at_spot"] is False and pg["resent"] is True and pg["dist"] > 10.0
    assert pg["ghost_pos"] is not None and pg["target"] is not None and pg["wait_s"] >= 1.1
    assert any(e.get("step") == "ghost not at spot" for e in ev)


def test_a_late_ghost_after_the_resend_counts_and_red_at_the_spot_is_refused(rig_factory):
    """The ghost follows only the re-sent move: its red verdict AT the spot refuses (Escape, no click)."""
    rig = rig_factory()
    g = rig.game
    g.ghost = False
    g.ghost_follows_after = 1  # the first hover is dropped, the re-send lands
    r = rig.run(PlaceTower("Bloonchipper", 112.0, 214.0))
    assert r.status == "failed" and "ghost is red" in r.reason, r.reason
    field = g.window_of(*FieldMap.from_rects(g.rects, g.slot).to_game(112.0, 214.0))
    assert ("click",) + field not in g.inputs and g.inputs.count(("move",) + field) == 2
    pg = next(e for e in evidence_of(r) if e.get("step") == "placement ghost")
    assert pg["at_spot"] is True and pg["resent"] is True and pg["dist"] <= 10.0


def test_a_red_ghost_at_the_spot_is_refused_without_a_resend(rig_factory):
    rig = rig_factory()
    g = rig.game
    g.ghost = False
    r = rig.run(PlaceTower("Bloonchipper", 112.0, 214.0))
    assert r.status == "failed" and "ghost is red" in r.reason, r.reason
    field = g.window_of(*FieldMap.from_rects(g.rects, g.slot).to_game(112.0, 214.0))
    assert g.inputs.count(("move",) + field) == 1
    pg = next(e for e in evidence_of(r) if e.get("step") == "placement ghost")
    assert pg["at_spot"] is True and pg["resent"] is False and pg["dist"] <= 0.1


def test_a_shop_card_the_client_greys_is_refused_before_any_input(rig_factory):
    """cash-short-at-click: memory says the cash suffices, the card's +0x1a0 availability says no."""
    rig = rig_factory()
    g = rig.game
    g.extra_over["Bloonchipper"] = {"available": False, "availability": 1, "grey": True,
                                    "sprite": "bloonchipper_icon_greyed"}
    r = rig.run(PlaceTower("Bloonchipper", 112.0, 214.0))
    _assert_refused(r, g, contains="unavailable (availability 1")


def test_a_widget_drawn_over_the_target_is_not_clicked(rig_factory):
    """By draw order: a touch widget of a screen drawn above the shop card would take the click: refused."""
    rig = rig_factory()
    g = rig.game
    g.cover_over = "Bloonchipper"
    r = rig.run(PlaceTower("Bloonchipper", 112.0, 214.0))
    _assert_refused(r, g, contains="drawn over the target")
    g.cover_over = None
    assert rig.run(PlaceTower("Bloonchipper", 112.0, 214.0)).status == "ok"


def test_an_occluded_inactive_window_still_takes_input(rig_factory):
    """ui-no-focus-hold: the in-process ring needs no focus; bench_ui_1's state (occluded, not key / main, app
    inactive) and a minimised window are informational evidence, not a refusal."""
    from bloonsim.live.ui_tree import W_ACTIVE_SPACE, W_MINIATURIZED, W_ON_SCREEN, W_READ, W_VISIBLE

    rig = rig_factory()
    g = rig.game
    g.win_state = W_READ | W_VISIBLE | W_ON_SCREEN | W_ACTIVE_SPACE  # occluded, key / main / app_active False
    r = rig.run(PlaceTower("Bloonchipper", 112.0, 214.0))
    assert r.status == "ok", r.reason
    ev = [e for e in evidence_of(r) if e.get("step") == "window state"]
    assert ev and "occluded" in ev[0]["notes"] and "app inactive" in ev[0]["notes"]
    g.win_state = W_READ | W_MINIATURIZED | W_ON_SCREEN
    assert rig.run(PlaceTower("Bloonchipper", 112.0, 214.0)).status == "ok"


def test_an_unknown_geometry_refuses_before_any_input(rig_factory):
    rig = rig_factory()
    g = rig.game
    g.geo_over = {"input_scale": 0.0}
    r = rig.run(PlaceTower("Bloonchipper", 112.0, 214.0))
    _assert_refused(r, g, contains="window geometry is unknown (no input mapping")
    g.geo_over = {"win_w": 0.0, "win_h": 0.0}
    _assert_refused(rig.run(PlaceTower("Bloonchipper", 112.0, 214.0)), g, contains="(no window frame)")
    g.geo_over = {}
    assert rig.run(PlaceTower("Bloonchipper", 112.0, 214.0)).status == "ok"


# ------------------------------------------------------------------------------------------------------------------
# 5. tower panel actions
# ------------------------------------------------------------------------------------------------------------------
def _tower_rig(rig_factory, side="left", tower="BananaFarm", ability=None, **kw):
    rig = rig_factory(side, towers=[(tower, 60.0, 60.0, 0, 0, "First", ability)], **kw)
    return rig, rig.game, 1


def _up_pt(g, path):
    r = GEOM["up"][path]
    return g.window_of(r[0] + r[2] / 2, r[1] + r[3] / 2)


@pytest.mark.parametrize("side", ["left", "right"])
def test_upgrade_selects_the_tower_checks_its_panel_clicks_the_path_and_escapes(rig_factory, side):
    rig, g, tid = _tower_rig(rig_factory, side)
    r = rig.run(UpgradeTower(tid, 1))
    assert r.status == "ok", (r.reason, evidence_of(r))
    tower_pt = FieldMap.from_rects(g.rects, g.slot).to_game(60.0, 60.0)
    assert g.inputs[0] == ("click",) + g.window_of(*tower_pt)
    assert g.inputs[1] == ("click",) + _up_pt(g, 1)  # SecondUpgrade
    assert g.inputs[-1] == ("key", "escape") and g.selected is None
    assert g.towers[tid]["p2"] == 1
    panel = next(e for e in evidence_of(r) if e.get("step") == "panel")
    assert panel["is_ours"] is True and panel["identity"]["tower_type"] == "BananaFarm"
    assert r.detail["effect"]["event"] == "tower_upgraded"


def test_the_wrong_towers_panel_is_not_acted_on(rig_factory):
    rig, g, tid = _tower_rig(rig_factory)
    g.panel_identity = ("DartMonkey", 1999)
    r = rig.run(UpgradeTower(tid, 0))
    assert r.status == "failed" and "not acted on" in r.reason, r.reason
    assert _up_pt(g, 0) not in g.clicks(), "the upgrade button of another tower's panel was never clicked"
    assert ("key", "escape") in g.inputs and g.selected is None
    assert g.towers[tid]["p1"] == 0 and g.cash == 5000.0


def test_a_panel_identified_by_game_id_only_is_checked_against_the_importer_map(rig_factory):
    rig, g, tid = _tower_rig(rig_factory)
    g.panel_extra = {"tower_id": 1777}  # the panel screen's extra (+0x4f8 the tower): another game id
    r = rig.run(UpgradeTower(tid, 0))
    assert r.status == "failed" and "not acted on" in r.reason, r.reason
    g.panel_extra = {"tower_id": g.towers[tid]["gid"]}
    r = rig.run(UpgradeTower(tid, 0))
    assert r.status == "ok", r.reason


def test_targeting_reads_the_target_box_and_cycles_next(rig_factory):
    """Rows target_box / next_target: the mode is the unnamed target box's text ``Target: <mode>``; NextTargetMode
    is ChangeTargetMode(+1), clicked until the text names the wanted mode."""
    rig, g, tid = _tower_rig(rig_factory)
    r = rig.run(SetTargeting(tid, "Strong"))
    assert r.status == "ok", (r.reason, evidence_of(r))
    assert g.towers[tid]["targeting"] == "Strong"
    nxt = g.window_of(*(GEOM["tnext"][0] + GEOM["tnext"][2] / 2, GEOM["tnext"][1] + GEOM["tnext"][3] / 2))
    assert g.clicks().count(nxt) == 3 and g.inputs[-1] == ("key", "escape")
    read = next(e for e in evidence_of(r) if e.get("step") == "targeting Strong readout")
    assert (read["text"], read["mode"]) == ("Target: First", "First")
    n = len(g.inputs)
    r = rig.run(SetTargeting(tid, "Strong"))
    assert r.status == "ok" and nxt not in g.clicks()[n:], "already Strong: Next not clicked"


def test_targeting_without_a_target_box_text_escapes_and_fails(rig_factory):
    rig, g, tid = _tower_rig(rig_factory)
    g.removed.add("target_box")
    r = rig.run(SetTargeting(tid, "Strong"))
    assert r.status == "failed" and "no target box text" in r.reason, r.reason
    assert g.inputs[-1] == ("key", "escape") and g.towers[tid]["targeting"] == "First"


def test_sell(rig_factory):
    rig, g, tid = _tower_rig(rig_factory)
    r = rig.run(SellTower(tid))
    assert r.status == "ok", r.reason
    sell = g.window_of(GEOM["sell"][0] + GEOM["sell"][2] / 2, GEOM["sell"][1] + GEOM["sell"][3] / 2)
    assert sell in g.clicks() and tid not in g.towers and r.detail["effect"]["event"] == "tower_sold"


def test_ability_clicks_the_shop_screens_ability_button(rig_factory):
    """Row ability_button: CAbilityButton "Ability" of the shop screen, told by its icon sprite (AbilityIcons.json);
    no tower is selected (CAbilityButton::FireNextWeapon fires the next ready weapon of that ability)."""
    rig, g, tid = _tower_rig(rig_factory, tower="MortarTower", ability=0.0)
    r = rig.run(UseAbility(tid))
    assert r.status == "ok", (r.reason, evidence_of(r))
    assert g.clicks() == [g.window_of(*_centre(g.widget("Ability")))] and g.towers[tid]["ability"] == 30.0
    plan = next(e for e in evidence_of(r) if e.get("plan") == "UseAbility")
    assert plan["sprite"] == "artillery_icon" and "FireNextWeapon" in plan["note"]


def test_an_ability_without_its_button_is_refused_with_the_dump(rig_factory):
    rig, g, tid = _tower_rig(rig_factory, tower="BananaFarm", ability=0.0)  # no AbilityIcons entry in the test map
    r = rig.run(UseAbility(tid))
    _assert_refused(r, g, contains="CAbilityButton")
    assert "its buttons:" in r.reason


@pytest.mark.parametrize("case", ["max_tier", "cash", "no_tower", "bad_mode", "ability_cooling", "sell_no_tower"])
def test_tower_action_preconditions_refuse_before_any_input(rig_factory, case):
    tower = "MortarTower" if case == "ability_cooling" else "BananaFarm"
    rig = rig_factory(cash=50.0 if case == "cash" else 5000.0,
                      towers=[(tower, 60.0, 60.0, 4 if case == "max_tier" else 0, 0, "First",
                               12.0 if case == "ability_cooling" else 0.0)])
    action, want = {"max_tier": (UpgradeTower(1, 0), "max_tier"), "cash": (UpgradeTower(1, 0), "insufficient_cash"),
                    "no_tower": (UpgradeTower(9, 0), "no_such_tower"),
                    "bad_mode": (SetTargeting(1, "Elite"), "invalid_target_mode"),
                    "ability_cooling": (UseAbility(1), "ability_not_ready"),
                    "sell_no_tower": (SellTower(9), "no_such_tower")}[case]
    r = rig.run(action)
    _assert_refused(r, rig.game, rejected=want)


@pytest.mark.parametrize("state,why", [(1, "unaffordable"), (3, "path closed"), (4, "locked"), (5, "xp to unlock")])
def test_an_upgrade_the_panel_shows_unavailable_escapes_without_a_click(rig_factory, state, why):
    """CTowerUpgradeButtons_Tablet::SetAvailability: every state but 0 disables the button and writes its text;
    memory says the upgrade is fine (cash, tier), the panel says no: Escape, failed with the panel's text."""
    rig, g, tid = _tower_rig(rig_factory)
    g.upgrade_avail[0] = state
    r = rig.run(UpgradeTower(tid, 0))
    assert r.status == "failed" and f"(the panel shows {why})" in r.reason, r.reason
    assert _up_pt(g, 0) not in g.clicks()
    assert g.inputs[-1] == ("key", "escape") and g.towers[tid]["p1"] == 0
    del g.upgrade_avail[0]
    assert rig.run(UpgradeTower(tid, 0)).status == "ok"


def test_the_upgrade_buttons_own_greyscale_texture_is_not_a_grey_state(rig_factory):
    """bench_ui_3 row 3: FirstUpgrade visible, enabled, no state text, cash 250 >= 200 at tick 729, and the walker's
    grey flag set only because the Tablet button's texture is named upgrade_box_red_greyscale (the old ui_tree.GREY_SPRITE substring rule; ui_tree.grey_sprite
    no longer does so, and the enactor still holds if a grey flag comes with that texture):
    it was refused as "greyed". The derived row: enabled = SetAvailability state 0, so the button is clicked."""
    rig, g, tid = _tower_rig(rig_factory)
    g.extra_over["FirstUpgrade"] = {"grey": True}
    g.selected = tid  # the panel is in the tree only while the tower is selected
    w = g.widget("FirstUpgrade")
    assert w.extra["sprite"] == "upgrade_box_red_greyscale" and w.enabled and w.grey and texture_grey_only(w)
    g.selected = None
    r = rig.run(UpgradeTower(tid, 0))
    assert r.status == "ok", (r.reason, evidence_of(r))
    assert _up_pt(g, 0) in g.clicks() and g.towers[tid]["p1"] == 1
    tex = next(e for e in evidence_of(r) if e.get("step") == "upgrade path 1 texture")
    assert tex["sprite"] == "upgrade_box_red_greyscale" and tex["price"] == 100.0 and tex["cash"] >= 100.0
    # a grey flag from a sprite that is not the row's own texture still refuses, with the sprite in the reason
    g.extra_over["FirstUpgrade"] = {"grey": True, "sprite": "upgrade_box_grey"}
    g.selected = tid
    assert not texture_grey_only(g.widget("FirstUpgrade"))
    g.selected = None
    r = rig.run(UpgradeTower(tid, 0))
    assert r.status == "failed" and "(sprite upgrade_box_grey)" in r.reason, r.reason
    assert "upgrade path 1 unavailable with no derived reason" in r.reason and "cash 4900 >= 200" in r.reason


def test_a_grey_upgrade_box_reports_the_derived_reason_with_the_memory_cash(rig_factory):
    """The panel's CAN'T AFFORD with memory cash short (the executor's newest frame): ``upgrade path 1
    unaffordable: cash 60 < 100 (box upgrade_box_red_greyscale)``; the other states name their text."""
    rig, g, tid = _tower_rig(rig_factory)
    g.upgrade_avail[0] = 1
    rig.enactor.planner.latest = lambda: SimpleNamespace(observation=SimpleNamespace(
        tick=4242, me=SimpleNamespace(cash=60.0)))
    r = rig.run(UpgradeTower(tid, 0))
    assert r.status == "failed", r.reason
    assert "upgrade path 1 unaffordable: cash 60 < 100 (box upgrade_box_red_greyscale)" in r.reason, r.reason
    assert "(the panel shows unaffordable)" in r.reason and g.inputs[-1] == ("key", "escape")
    ref = next(e for e in evidence_of(r) if e.get("step") == "upgrade path 1 refused")
    assert (ref["cash"], ref["price"], ref["cash_tick"]) == (60.0, 100.0, 4242)
    rig.enactor.planner.latest = lambda: SimpleNamespace(observation=SimpleNamespace(
        tick=4243, me=SimpleNamespace(cash=5000.0)))
    g.upgrade_avail[0] = 4
    r = rig.run(UpgradeTower(tid, 0))
    assert "upgrade path 1 locked (cash 5000 >= 100) (box upgrade_box_red_greyscale)" in r.reason, r.reason
    g.upgrade_avail[0] = 1
    r = rig.run(UpgradeTower(tid, 0))
    assert "upgrade path 1 unaffordable by the panel (memory cash 5000 >= 100)" in r.reason, r.reason


def test_upgrade_grey_reason_texts():
    f = upgrade_grey_reason
    assert f("upgrade path 1", cash=100.0, price=200.0, sprite="") == "upgrade path 1 unaffordable: cash 100 < 200 (box grey)"
    assert f("upgrade path 2", panel="path closed", cash=900.0, price=300.0, sprite="upgrade_box_red_greyscale") == (
        "upgrade path 2 path closed (cash 900 >= 300) (box upgrade_box_red_greyscale)")
    assert f("upgrade path 1", box="locked") == "upgrade path 1 locked (box grey)"
    assert f("upgrade path 1", panel="max upgrades", cash=10.0, price=None).startswith("upgrade path 1 max upgrades")
    assert "price or cash unknown" in f("upgrade path 1")


def test_a_disabled_panel_button_escapes_and_fails(rig_factory):
    rig, g, tid = _tower_rig(rig_factory)
    g.disabled.add("Sell")
    r = rig.run(SellTower(tid))
    assert r.status == "failed" and "disabled" in r.reason, r.reason
    assert g.inputs[-1] == ("key", "escape") and tid in g.towers


def test_a_missing_panel_button_is_refused_with_the_panels_buttons(rig_factory):
    rig, g, tid = _tower_rig(rig_factory)
    g.removed.add("SecondUpgrade")
    r = rig.run(UpgradeTower(tid, 1))
    assert r.status == "failed" and "SecondUpgrade" in r.reason and "its buttons:" in r.reason, r.reason
    assert "FirstUpgrade" in r.reason and g.inputs[-1] == ("key", "escape")


def test_a_never_click_widget_is_never_clicked():
    """Rows with never_click (Quit = surrender, ConfirmYes, Rules, Info, ...): ``_click`` refuses them."""
    from bloonsim.live.enact_ui import UIAbort

    g = FakeClient("left")
    p = UIActionPlanner(None, fake_gd(), (), (), ui=g, to_window=g.win.to_window)
    s = g.snapshot()
    io = SimpleNamespace(click=lambda *a: (_ for _ in ()).throw(AssertionError("clicked")))
    for name in ("Quit", "Rules"):
        w = g.widget(name)
        with pytest.raises(UIAbort, match="never-click"):
            p._click(io, s, w, f"test {name}")


# ------------------------------------------------------------------------------------------------------------------
# 6. SendBloons
# ------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("side", ["left", "right"])
def test_send_clicks_the_cell_of_its_column_and_row(rig_factory, side):
    rig = rig_factory(side)
    g = rig.game
    cash0 = g.cash
    r = rig.run(SendBloons("BlueGroup1"))
    assert r.status == "ok", r.reason
    cell = g.widget("BlueGroup1")
    assert g.clicks() == [g.window_of(*_centre(cell))] == [(765.0, 683.0)]  # match 2/3's landed BlueGroup1 point
    assert g.cash == cash0 - g.send_menu["BlueGroup1"]["cost"]
    assert r.detail["effect"]["event"] == "send_queued" and r.detail["effect"]["bloonset"] == "BlueGroup1"


def test_send_pages_with_the_chevrons_and_sets_the_toggle(rig_factory):
    rig = rig_factory(rnd=13)  # camo unlocked
    g = rig.game
    r = rig.run(SendBloons("LeadGroup1", camo=True))  # column 8: two NextPage clicks (+4 columns each)
    assert r.status == "ok", (r.reason, evidence_of(r))
    steps = _steps(r)
    assert "camo toggle on" in steps
    assert steps.count("next page (for LeadGroup1)") == 2 and g.scroll == 8
    assert r.detail["effect"]["camo"] is True
    r = rig.run(SendBloons("RedGroup1"))  # back to column 0 with PrevPage, camo off again
    assert r.status == "ok", (r.reason, evidence_of(r))
    assert _steps(r).count("prev page (for RedGroup1)") == 2 and g.scroll == 0
    assert r.detail["effect"]["camo"] is False and "camo toggle off" in _steps(r)


def test_the_last_page_is_clamped_to_the_last_four_columns(rig_factory):
    rig = rig_factory()
    g = rig.game
    r = rig.run(SendBloons("ZOMGGroup1"))  # column 12: 0 -> 4 -> 8 -> 9 (clamped)
    assert r.status == "ok", (r.reason, evidence_of(r))
    assert _steps(r).count("next page (for ZOMGGroup1)") == 3 and g.scroll == 9


def test_a_send_whose_cell_is_disabled_is_refused_not_clicked(rig_factory):
    rig = rig_factory()
    rig.game.disabled.add("RedGroup1")
    r = rig.run(SendBloons("RedGroup1"))
    _assert_refused(r, rig.game, contains="disabled", rejected="send_locked")


@pytest.mark.parametrize("case", ["locked", "cash", "camo_locked", "unknown", "no_cell", "wrong_bloon"])
def test_send_preconditions_refuse_before_any_input(rig_factory, case):
    rig = rig_factory(cash=10.0 if case == "cash" else 5000.0)
    g = rig.game
    action = SendBloons("PinkGroup1", camo=(case == "camo_locked"))
    if case == "locked":
        g.send_menu["PinkGroup1"]["unlocked"] = False
    if case == "unknown":
        action = SendBloons("NoSuchGroup")
    if case == "no_cell":
        g.removed.add("PinkGroup1")
    if case == "wrong_bloon":  # the cell at PinkGroup1's column / row carries another bloon: not BloonSets.json's grid
        g.extra_over["PinkGroup1"] = {"bloon": "Red", "bloon_flag": BLOON_TYPE_FLAGS["Red"]}
    want = {"locked": "send_locked", "cash": "insufficient_cash", "camo_locked": "modifier_locked",
            "unknown": "unknown_send", "no_cell": None, "wrong_bloon": None}[case]
    r = rig.run(action)
    _assert_refused(r, g, rejected=want, contains="no send cell" if case in ("no_cell", "wrong_bloon") else "")
    if case == "no_cell":
        assert "BloonSet" in r.reason and "its buttons:" in r.reason


def test_a_send_with_a_tower_panel_open_presses_escape_first(rig_factory):
    """E10 match 2: the BlueGroup1 clicks bought the selected farm's upgrades (its path-1 box covers the cell)."""
    rig, g, tid = _tower_rig(rig_factory)
    g.selected = tid
    r = rig.run(SendBloons("BlueGroup1"))
    assert r.status == "ok", r.reason
    assert g.inputs[0] == ("key", "escape") and g.towers[tid]["p1"] == 0 and g.towers[tid]["p2"] == 0


def test_the_practice_hud_has_no_send_panel(rig_factory):
    rig = rig_factory("practice")
    g = rig.game
    g.arena = False
    r = rig.run(SendBloons("RedGroup1"))
    assert r.status == "refused" and g.inputs == [], r.reason


# ------------------------------------------------------------------------------------------------------------------
# 7. powers, income boosts, collecting
# ------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("names", [True, False])
def test_powers_instant_and_placed(rig_factory, names):
    """Row power_button: CPowerButton "Power_<flag>"; told by extra.power (the live run's trace names) or by the
    flag of its name / extra.power_flag through the importer's names."""
    rig = rig_factory("right")
    g = rig.game
    g.power_names = names
    r = rig.run(ActivatePower("EconomyPower_EcoBoost"))
    assert r.status == "ok", r.reason
    assert g.clicks() == [g.window_of(*_centre(g.widget("EconomyPower_EcoBoost")))]
    r = rig.run(ActivatePower("TrackPower_MonkeyGlue", x=120.0, y=150.0))
    assert r.status == "ok", r.reason
    assert g.clicks()[-1] == g.window_of(376.0, 150.0), "the glue goes on our (right) field"
    n0 = len(g.inputs)
    r = rig.run(ActivatePower("EconomyPower_EcoBoost"))
    _assert_refused(r, g, rejected="power_not_ready", n0=n0)


def test_a_power_button_disabled_in_the_tree_is_refused(rig_factory):
    rig = rig_factory()
    g = rig.game
    g.disabled.add("BloonPower_ImprovedBoost")
    r = rig.run(ActivatePower("BloonPower_ImprovedBoost"))
    _assert_refused(r, g, rejected="power_not_ready", contains="UI tree")


def test_income_boost_on_the_practice_hud(rig_factory):
    rig = rig_factory("practice")
    g = rig.game
    r = rig.run(IncomeBoost(1))
    assert r.status == "ok", r.reason
    assert g.income == 265.0 and g.clicks() == [g.window_of(*_centre(g.widget("IncomeBoost1")))]
    assert r.detail["effect"] == {"income_before": 250.0, "income_after": 265.0, "boost": 15.0}
    r = rig.run(IncomeBoost(3))
    _assert_refused(r, g, rejected="insufficient_cash", n0=1)


def test_income_boost_in_the_arena_is_refused(rig_factory):
    rig = rig_factory()
    r = rig.run(IncomeBoost(0))
    _assert_refused(r, rig.game, contains="no CIncomeBoostScreen_Tablet")


def test_collect_hovers_the_pickup_at_its_memory_position(rig_factory):
    rig = rig_factory("right")
    g = rig.game
    g.collectables.append({"id": 7, "x": 50.0, "y": 70.0, "value": 40.0, "expires_in": 9.0})
    r = rig.run(CollectAt(52.0, 71.0))
    assert r.status == "ok", r.reason
    assert ("move",) + g.window_of(306.0, 70.0) in g.inputs and not g.clicks()
    assert g.cash == 5040.0


# ------------------------------------------------------------------------------------------------------------------
# 8. kinds not enacted, evidence rows
# ------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("action", [SetAimPoint(1, 10.0, 10.0), SandboxSpawn("Red")])
def test_unsupported_kinds_are_refused_at_submit(rig_factory, action):
    rig = rig_factory()
    r = rig.run(action)
    _assert_refused(r, rig.game, contains=f"unsupported: {type(action).__name__}")
    assert type(action).__name__ not in rig.enactor.capabilities()
    assert ui_unsupported_reason(action) == r.reason


def test_capabilities_and_rows():
    assert UI_KINDS == {"PlaceTower", "UpgradeTower", "SellTower", "SetTargeting", "SendBloons", "ActivatePower",
                        "UseAbility", "CollectAt", "IncomeBoost", "WithdrawBank", "TowerCommand"}
    # TowerCommand: only flight_path is enacted (the Ace's path arrows); any other command is refused at plan
    # (tests/live/test_enact_flight_path.py)
    assert ui_unsupported_reason(SetAimPoint(1, 0.0, 0.0)).startswith("unsupported: SetAimPoint (owner rule")
    assert ui_unsupported_reason(WithdrawBank(1)) is None


def test_every_row_carries_its_evidence(rig_factory):
    rig = rig_factory()
    r = rig.run(SendBloons("RedGroup1"))
    assert r.status == "ok"
    rows = [row for row in rig.enactor.actuator.rows if row.get("seq") is not None]
    assert rows and all("evidence" in row for row in rows)
    ev = rows[-1]["evidence"]
    assert any(e.get("plan") == "SendBloons" for e in ev) and any(e.get("step") == "send cell RedGroup1" for e in ev)


# ------------------------------------------------------------------------------------------------------------------
# 9. the locators on generated trees
# ------------------------------------------------------------------------------------------------------------------
def _planner(g, **kw):
    kw.setdefault("human", None)
    return UIActionPlanner(None, fake_gd(), (), (), ui=g, to_window=g.win.to_window, ability_icons=ABILITY_ICONS, **kw)


def test_locators_on_the_generated_hud():
    g = FakeClient("left", towers=[("MortarTower", 60.0, 60.0, 0, 0, "First", 0.0)])
    p = _planner(g)
    s = g.snapshot()
    card = p.shop_card(s, "BananaFarm")
    assert (card.cls, card.name, card.extra["tower"]) == ("CTowerSelectionButtons", "", "BananaFarm")
    assert p.shop_card(s, "DartMonkey") is None
    # row send_cell: column c = Top[c] over Bottom[c] (BloonSets.json); the cell is told by column, row and bloon
    for bs in ("RedGroup1", "BlueGroup1", "BlueSpaced1", "RainbowSpaced1", "RainbowGroup1", "ZOMGGroup1",
               "ZOMGSpaced1"):
        c = p.send_cell(s, bs)
        assert c is not None and c.name == "BloonSet" and _hid(c) == bs, (bs, c)
    assert p._shown(s, p.send_cell(s, "RedGroup1")) and not p._shown(s, p.send_cell(s, "PinkGroup1"))
    assert (p.chevron(s, "next").name, p.chevron(s, "prev").name) == ("NextPage", "PrevPage")
    assert (p.toggle(s, "camo").name, p.toggle(s, "regrow").name) == ("Camo", "Regen")
    # a field point under a sprite of the HUD is not covered (sprites take no touch); under a power button it is
    assert p._hud_cover(s, (100.0, 40.0)) is None
    assert p._hud_cover(s, (225.0, 29.0)).cls == "CPowerButton"
    # the power buttons: Power_<flag>; without names the flag cannot be told (no invented index order)
    assert p.power_button(s, "TrackPower_MonkeyGlue") is None
    g.power_names = True
    s = g.snapshot()
    assert p.power_button(s, "EconomyPower_EcoBoost").name == "Power_18"
    assert p.ability_button(s, "MortarTower").name == "Ability" and p.ability_button(s, "BananaFarm") is None
    dump = dump_buttons(s, "CTowerSelectionScreen_Tablet")
    assert sum("CTowerSelectionButtons" in d for d in dump) == 4 and any("CAbilityButton 'Ability'" in d for d in dump)


def test_locators_on_the_generated_income_panel_and_popups():
    g = FakeClient("practice", towers=[("BananaFarm", 60.0, 60.0)])
    p = _planner(g)
    s = g.snapshot()
    b = p.boost_button(s, 2, 70.0)
    assert (b.name, b.extra["cost"], b.extra["index"]) == ("Income", 1000, 2)
    assert p.boost_button(s, 0, 2.0).extra["cost"] == 50
    g.selected = 1
    g.upgrade_avail[1] = 6
    s = g.snapshot()
    (pn,) = p._panels(s)
    assert pn.cls == "CTowerUpgradeScreen_Tablet" and pn.kind == "screen"
    assert p.panel_identity(s, pn)["tower_type"] == "BananaFarm"
    up0, up1 = p.in_panel(s, pn, p.names.upgrade[0]), p.in_panel(s, pn, p.names.upgrade[1])
    assert (up0.name, up1.name) == ("FirstUpgrade", "SecondUpgrade")
    assert upgrade_reason(s, up0) is None and upgrade_reason(s, up1) == "max upgrades" and not up1.enabled
    assert p.in_panel(s, pn, p.names.sell).name == "Sell"
    assert p.in_panel(s, pn, p.names.target).name == "NextTargetMode"
    rd, mode = p.target_readout(s, pn)
    assert (rd.cls, rd.text, mode) == ("CTextObject", "Target: First", "First")
    box = p.target_box(s, pn)
    assert (box.cls, box.name, box.extra["sprite"]) == ("CSpriteButton", "", "target_box") and rd.under(box)
    g.selected = None
    g.rules_popup = True
    s = g.snapshot()
    (pop,) = p._popups(s)
    assert pop.cls == "CRuleSetPopup" and p._close_widget(s, pop).name == "Continue"
    g.rules_popup, g.confirm_popup = False, True
    s = g.snapshot()
    (pop,) = p._popups(s)
    assert pop.cls == "CConfirmationScreen" and p._close_widget(s, pop).name == "ConfirmNo"


@pytest.mark.needs_game_data
def test_an_ok_ui_placement_releases_its_pending_purchase(rig_factory, gd):
    """[dec-reactions] The UI path feeds the engine results exactly as MemoryEnactor (``ScreenActuator._drain`` ->
    ``feed.note_results`` -> ``Observation.action_results``): an ok placement releases the player's pending cost at
    once instead of after the 600-tick pending timeout."""
    from dataclasses import replace

    from bloonsim.live.loop import make_search_player
    from bloonsim.live.memobs import memory_visibility
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match, match_info
    from bloonsim.match.observation import build_observation
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state
    from bloonsim.players.scripted import _Pending

    rig = rig_factory()
    a = PlaceTower("Bloonchipper", 112.0, 214.0)
    r = rig.run(a)
    assert r.status == "ok", r.reason
    eng = [x for x in rig.results if x.action == a]
    assert len(eng) == 1 and eng[0].accepted and "live" in eng[0].info and eng[0].player == 0
    cfg = MatchConfig(map_name="concrete_alley", seed=1, lottery_tower=True,
                      loadouts=(Loadout(("MonkeyApprentice", "BananaFarm", "Bloonchipper", "MortarTower")),
                                Loadout(("DartMonkey", "NinjaMonkey", "MonkeyApprentice"))))
    sc = Scenario(config=cfg, round=2, time_into_round=1.0,
                  players=(PlayerSpec(cash=3000.0, income=250.0, lives=150), PlayerSpec(cash=650.0, income=250.0,
                                                                                          lives=150)))
    m = Match.from_state(build_state(sc, gd), gd)
    lp = make_search_player(gd, 0, match_info(m.state, gd, 0), preset_name="default", workers=0,
                            overrides=dict(think_mode="inline", kill_finder=False, attack=False, defence=False,
                                           counter_rush=False), think_mode="inline", echo=None)
    try:
        p = lp.player
        p.enact.live = True
        tick = int(m.state.tick)
        p._pending[:] = [_Pending(a, tick, "place", cost=600.0)]
        obs = build_observation(m.state, gd, 0, memory_visibility(), max(0, tick - 1))
        p._ingest(replace(obs, action_results=tuple(eng)))
        assert p._pending == [], "the ok result released the pending placement"
    finally:
        if lp.forks is not None:
            lp.forks.close()


# ------------------------------------------------------------------------------------------------------------------
# 10. E10 match 4's real in-match tree (R_UI2 records of its trace: fixtures/ui/real_hud_*.json)
# ------------------------------------------------------------------------------------------------------------------
#: the sets match 4 tried to send (act.jsonl), with the cell path its evidence named (item #k = scroller column k-1,
#: BloonSet = the upper cell, BloonSet#2 the lower)
M4_SETS = {"RedGroup1": "CBloonButtonScrollerItem/BloonSet", "BlueGroup1": "CBloonButtonScrollerItem#2/BloonSet",
           "GreenGroup1": "CBloonButtonScrollerItem#3/BloonSet", "YellowGroup1": "CBloonButtonScrollerItem#4/BloonSet",
           "PinkGroup1": "CBloonButtonScrollerItem#5/BloonSet", "PinkSpaced1": "CBloonButtonScrollerItem#2/BloonSet#2",
           "ZebraSpaced1": "CBloonButtonScrollerItem#6/BloonSet#2",
           "MOABSpaced1": "CBloonButtonScrollerItem#10/BloonSet#2",
           "BFBSpaced1": "CBloonButtonScrollerItem#11/BloonSet#2", "MOABGroup1": "CBloonButtonScrollerItem#11/BloonSet",
           "BFBGroup1": "CBloonButtonScrollerItem#12/BloonSet"}
#: UnlockRound of the sets' .bloonset files (BloonSetDefinitions); the match's rules add BloonUnlockRoundOffset 2
#: (Pink group 8 + 2 = 10: its padlock went at tree tick 27326, the first PinkGroup1 attempt was round 10)
M4_UNLOCK_FILE = {"PinkGroup1": 8, "ZebraSpaced1": 9, "MOABSpaced1": 16, "MOABGroup1": 18, "BFBSpaced1": 18,
                  "BFBGroup1": 20}
PITCH = 33.25  # the real scroller's column pitch (321.875, 355.125, ...)


def _real(name):
    d = json.loads((FIX / name).read_text(encoding="utf-8"))
    return [snapshot_from_record(r, source=name) for r in (d["records"] if "records" in d else [d])]


def _m4_gd():
    from bloonsim.data.sends import BloonSetDef

    rules = SimpleNamespace(price_modifier=1.0, camo_unlock_round=12, regen_unlock_round=8, disable_regen_bloons=False,
                            bloon_unlock_round_offset=2, bloon_unlock_round_multiplier=1.0)
    return SimpleNamespace(rules=rules, towers={}, powers={},
                           send=lambda n: BloonSetDef(n, 0, bloon_of_set(n), 1, 1.0, 50.0, 0.0, M4_UNLOCK_FILE[n]))


def _real_planner(tree):
    return UIActionPlanner(None, _m4_gd(), (), (), timing=FAST, ui=tree, to_window=tree.to_window, ui_wait_s=0.05,
                           ui_poll_s=0.001, sleep=lambda s: None, human=None)


def _m4_est(rnd, *sets):
    menu = tuple(SimpleNamespace(bloonset=bs, cost=50.0, camo_cost=None, regrow_cost=None, income_change=0.0,
                                 unlocked=True) for bs in sets)
    obs = SimpleNamespace(tick=10564, round=rnd, send_menu=menu, me=SimpleNamespace(cash=2000.0))
    return SimpleNamespace(observation=obs, hud=None)


class _IO:
    """The input ring for the planner's steps: window points back to game units with the tree's geometry; a click
    may advance the tree (``on_click(game_point)``)."""

    def __init__(self, tree, on_click=None):
        self.tree, self.on_click, self.clicks, self.keys = tree, on_click, [], []

    def click(self, x, y, button="left"):
        gp = window_to_game(x, y, self.tree.snapshot().geometry)
        self.clicks.append(gp)
        if self.on_click is not None:
            self.on_click(gp)

    def key(self, name):
        self.keys.append(name)

    def move(self, x, y):
        pass


def _run_steps(steps, io):
    for s in steps:
        if isinstance(s, UIStep):
            s.run(io)


def _page_turned(snap):
    """The real record with the send page turned once as the derived rule says (NextPage: every column 4 to the left;
    the scroller enables the columns between the chevrons, shows the next one under NextPage): no frame of match 4
    shows page 1 (NextPage was never clicked)."""
    scr = snap.screen_widget("CBloonSpawningScreen_Tablet")
    scroller = next(w for w in snap.widgets if w.cls == "CDynamicScroller" and w.under(scr))
    prev = next(w for w in snap.widgets if w.name == "PrevPage" and w.under(scr))
    nxt = next(w for w in snap.widgets if w.name == "NextPage" and w.under(scr))
    for w in snap.widgets:
        if w.under(scroller):
            w.rect = Rect(w.rect.x - 4 * PITCH, w.rect.y, w.rect.w, w.rect.h)
    for w in snap.widgets:
        if w.name == "BloonSet" and w.under(scroller):
            cx = w.centre[0]
            w.enabled = prev.centre[0] < cx < nxt.centre[0]
            w.visible = w.enabled or nxt.rect.x <= w.rect.x < nxt.rect.x + 2.0
            w.extra["grey"] = bool(w.extra.get("locked")) or not w.enabled  # the walker's rule (ui_tree._rec_extra)
    snap.tick += 1
    snap._draw = None
    return snap


def test_real_send_cells_resolve_to_the_widgets_match4_named():
    """Every set match 4 tried resolves to the cell its evidence named (column = scroller item, row = y order), the
    cell carries the set's bloon type, and all 25 sets of BloonSets.json resolve to 25 distinct cells: BFBSpaced1
    (column 10, lower) and MOABGroup1 (column 10, upper) are two cells of one column, not one."""
    for snap in _real("real_hud_send_panel_p0.json") + _real("real_hud_send_panel_p1.json"):
        p = _real_planner(RecordTree([snap]))
        for bs, path in M4_SETS.items():
            c = p.send_cell(snap, bs)
            assert c is not None and "/".join(c.path[-2:]) == path, (bs, c and c.path)
            assert c.extra["bloon"] == bloon_of_set(bs), bs
        top, bottom = send_grid()
        cells = {bs: p.send_cell(snap, bs) for bs in top + bottom}
        assert all(cells.values()) and len({c.index for c in cells.values()}) == 25
        assert cells["BFBSpaced1"].index != cells["MOABGroup1"].index
        assert cells["BFBSpaced1"].parent == cells["MOABGroup1"].parent  # the same column item
        assert cells["BFBSpaced1"].rect.y > cells["MOABGroup1"].rect.y
    assert send_pages() == [0, 4, 8, 9]
    assert send_where("PinkGroup1")["text"] == "page 1, col 0, top"
    assert send_where("ZebraSpaced1")["text"] == "page 1, col 1, bottom"
    assert (send_where("MOABGroup1")["text"], send_where("BFBSpaced1")["text"]) == ("page 2, col 2, top",
                                                                                    "page 2, col 2, bottom")
    assert send_where("ZOMGGroup1")["text"] == "page 3, col 3, top"


def test_real_cell_enabled_is_the_page_and_the_padlock_is_the_lock():
    """The real tree: ``enabled`` = the column is on the page shown (columns 0-3; column 4 drawn under NextPage is
    visible and disabled; 5-12 hidden and disabled), whatever the padlock; ``locked`` = the padlock (the unlock round).
    Match 4 read ``enabled`` as the lock: PinkGroup1 was refused 148 times (round 10+, unlocked, one NextPage away)."""
    (p0,) = _real("real_hud_send_panel_p0.json")
    pink_try, moab_try = _real("real_hud_send_panel_p1.json")
    top, bottom = send_grid()
    for snap in (p0, pink_try, moab_try):
        p = _real_planner(RecordTree([snap]))
        for bs in top + bottom:
            c = p.send_cell(snap, bs)
            col = send_place(bs)[0]
            assert c.enabled == (col < 4), (snap.tick, bs)
            assert c.visible == (col <= 4), (snap.tick, bs)
            assert p._shown(snap, c) == (col < 4), (snap.tick, bs)
    padlocked = {s: [bs for bs in top + bottom if _real_planner(RecordTree([s])).send_cell(s, bs).extra["locked"]]
                 for s in (p0, pink_try, moab_try)}
    assert padlocked[p0][:3] == ["PinkGroup1", "WhiteGroup1", "BlackGroup1"] and "YellowGroup1" not in padlocked[p0]
    assert "PinkGroup1" not in padlocked[pink_try] and "LeadSpaced1" not in padlocked[pink_try]
    assert "WhiteGroup1" in padlocked[pink_try]
    assert set(padlocked[moab_try]) == {"BFBGroup1", "ZOMGGroup1", "ZOMGSpaced1"}


def test_real_send_preconditions_name_the_real_reason():
    """Plan time reads the padlock, never ``enabled``: a padlocked cell is refused with its page / column / row and
    the unlock round; an unlocked cell off the page is planned (the page is turned at run time)."""
    from bloonsim.live.actuate import GameRefusal

    (p0,) = _real("real_hud_send_panel_p0.json")
    p = _real_planner(RecordTree([p0]))
    with pytest.raises(GameRefusal) as e:
        p._plan_SendBloons(SendBloons("PinkGroup1"), _m4_est(9, "PinkGroup1"))
    assert e.value.reject.value == "send_locked"
    assert "cell for PinkGroup1 (page 1, col 0, top) is locked" in str(e.value) and "unlock round 10, round 9" in str(
        e.value), str(e.value)
    pink_try, moab_try = _real("real_hud_send_panel_p1.json")
    for snap, sets in ((pink_try, ("PinkGroup1",)),
                       (moab_try, ("PinkGroup1", "ZebraSpaced1", "MOABSpaced1", "BFBSpaced1", "MOABGroup1"))):
        p = _real_planner(RecordTree([snap]))
        for bs in sets:
            steps = p._plan_SendBloons(SendBloons(bs), _m4_est(23, bs))  # match 4: refused send_locked
            plan = next(x for x in p._evidence() if x.get("plan") == "SendBloons" and x["where"] == send_where(bs)["text"])
            assert plan["locked"] is False and plan["shown"] is False and plan["page_turn"] is True, bs
            assert any(isinstance(s, UIStep) and s.note == f"page to {bs}" for s in steps)
    p = _real_planner(RecordTree([moab_try]))
    with pytest.raises(GameRefusal, match=r"cell for BFBGroup1 \(page 2, col 3, top\) is locked .*unlock round 22"):
        p._plan_SendBloons(SendBloons("BFBGroup1"), _m4_est(21, "BFBGroup1"))


def test_real_pinkgroup1_is_sent_after_one_nextpage():
    """Round 10+: PinkGroup1 (column 4) unlocked and off the page: NextPage is clicked (inside it, clear of the
    column-4 cells it is drawn over), the page turns, the cell is shown and enabled, and it is clicked."""
    pink_try, _moab = _real("real_hud_send_panel_p1.json")
    after = _page_turned(_real("real_hud_send_panel_p1.json")[0])
    tree = RecordTree([pink_try, after])
    p = _real_planner(tree)
    nxt = next(w for w in pink_try.widgets if w.name == "NextPage")

    def turn(gp):
        if nxt.rect.contains(*gp):
            tree.seek(1)
    io = _IO(tree, turn)
    steps = p._plan_SendBloons(SendBloons("PinkGroup1"), _m4_est(10, "PinkGroup1"))
    _run_steps(steps, io)
    assert len(io.clicks) == 2, io.clicks
    assert nxt.rect.contains(*io.clicks[0])
    cell = p.send_cell(after, "PinkGroup1")
    assert cell.enabled and cell.visible and not cell.extra["locked"] and p._shown(after, cell)
    assert cell.rect.contains(*io.clicks[1]) and cell.rect.x == pytest.approx(321.875)
    assert [e["step"] for e in p._evidence() if "step" in e][-2:] == ["next page (for PinkGroup1)",
                                                                       "send cell PinkGroup1"]


def test_real_upgrade_buttons_are_clicked_clear_of_the_send_panel_under_them():
    """The tower panel record (match 4, act seq 17): FirstUpgrade's centre (374.75, 354.25) lies inside the enabled
    PinkSpaced1 cell (355.12, 354, 30.5, 30) of the send panel the panel is drawn over; the client gave the touch to
    both (the upgrade and a PinkSpaced1, 18 times). The click point keeps 0.75 units from every enabled button of the
    send panel; SecondUpgrade's keeps clear of Regen / Camo / NextPage (its centre flipped Regen at every path-2
    upgrade). The Ace's NextFlightMode lies inside an ability button: no free point (its click would fire it)."""
    (snap,) = _real("real_hud_tower_panel.json")
    pn = snap.screen_widget("CTowerUpgradeScreen_Tablet")
    assert pn.visible and pn.extra["tower_id"] == 607
    sends = [w for w in snap.widgets if w.screen == "CBloonSpawningScreen_Tablet" and w.button and w.visible]
    for name, inside_centre in (("FirstUpgrade", "BloonSet"), ("SecondUpgrade", "Regen")):
        b = next(w for w in snap.widgets if w.name == name and w.under(pn))
        over = [w for w in sends if w.enabled and w.rect.contains(*b.centre)]
        assert [w.name for w in over] == [inside_centre], (name, over)
        if name == "FirstUpgrade":
            assert over[0].extra["bloon"] == "Pink" and over[0].rect.y == 354.0 and b.centre[1] == 354.25
        pt, info = click_point(snap, b)
        assert pt is not None and info["moved"] and info["clearance"] >= 0.75, (name, info)
        assert b.rect.contains(*pt)
        assert not any(w.rect.contains(*pt) for w in sends if w.enabled), (name, pt)
        top = snap.top_at(*pt)
        assert top is b, (name, top)
    fm = next(w for w in snap.widgets if w.name == "NextFlightMode" and w.under(pn) and w.rect.w < 20)
    assert click_point(snap, fm)[0] is None
    # the panel button step itself: one click, at the free point, never at the centre
    tree = RecordTree([snap])
    p = _real_planner(tree)
    io = _IO(tree)
    assert p._run_panel_button(io, ("FirstUpgrade",), "upgrade path 1", upgrade=True)
    up = next(w for w in snap.widgets if w.name == "FirstUpgrade")
    assert len(io.clicks) == 1 and io.clicks[0] != pytest.approx(up.centre)
    assert not any(w.rect.contains(*io.clicks[0]) for w in sends if w.enabled)
    ev = next(e for e in p._evidence() if e.get("step") == "upgrade path 1")
    assert ev["click_point"]["centre"] == [374.75, 354.25] and any("BloonSet" in a for a in ev["click_point"]["avoided"])


def test_real_upgrade_click_refuses_when_the_hit_test_says_a_send_cell_is_on_top():
    """A panel button whose point the hit test gives to another widget (the panel not drawn yet over the HUD) is not
    clicked: Escape, failed with both widgets named."""
    (snap,) = _real("real_hud_tower_panel.json")
    cell = next(w for w in snap.widgets if w.name == "BloonSet" and w.extra.get("bloon") == "Pink"
                and w.rect.y == 354.0)
    snap.top_at = lambda x, y, touch_only=True: cell
    tree = RecordTree([snap])
    p = _real_planner(tree)
    io = _IO(tree)
    with pytest.raises(UIAbort, match=r"hit test at game .* is .*BloonSet.*not .*FirstUpgrade.*Escape pressed"):
        p._run_panel_button(io, ("FirstUpgrade",), "upgrade path 1", upgrade=True)
    assert io.clicks == [] and io.keys == ["escape"]


def test_withdraw_on_the_real_ace_panel_names_the_missing_button_and_latches_unsupported():
    """[WithdrawBank] The real panel record (match 4, a MonkeyAce: no CollectBalance in it): Escape, no click, the
    abort names the missing button; every later WithdrawBank is refused at plan as an unsupported action."""
    from bloonsim.screen.actuator import PlanError

    (snap,) = _real("real_hud_tower_panel.json")
    pn = snap.screen_widget("CTowerUpgradeScreen_Tablet")
    assert not any(w.name == "CollectBalance" for w in snap.widgets)
    tree = RecordTree([snap])
    p = _real_planner(tree)
    ident = p.panel_identity(snap, pn)
    tv = SimpleNamespace(id=1, type_name=ident.get("tower_type", "MonkeyAce"), p1=0, p2=3)
    io = _IO(tree)
    with pytest.raises(UIAbort, match=r"^WithdrawBank: no CollectBalance in the bank's panel: .*Escape pressed"):
        p._run_withdraw(io, tv)
    assert io.clicks == [] and io.keys == ["escape"]
    assert p.withdraw_missing.startswith("no CollectBalance in the bank's panel (tower 1")
    with pytest.raises(PlanError, match="unsupported action WithdrawBank: no CollectBalance"):
        p._plan_WithdrawBank(WithdrawBank(1), None)


def _bank_panel():
    """The real panel record turned into a bank's: its Sell button renamed CollectBalance, the panel a BananaFarm's."""
    (snap,) = _real("real_hud_tower_panel.json")
    pn = snap.screen_widget("CTowerUpgradeScreen_Tablet")
    pn.extra = {**pn.extra, "tower_type": "BananaFarm"}
    btn = next(w for w in snap.widgets if w.name == "Sell" and w.under(pn))
    btn.name = "CollectBalance"
    return snap, btn


def test_withdraw_clicks_collect_balance_once_in_a_bank_panel_and_verifies_by_the_cash_rise():
    snap, btn = _bank_panel()
    tree = RecordTree([snap])
    p = _real_planner(tree)
    io = _IO(tree)
    bank = SimpleNamespace(id=4, type_name="BananaFarm", p1=0, p2=3)
    assert p._run_withdraw(io, bank) is True
    assert io.clicks == [pytest.approx(btn.centre)] and io.keys == []
    assert p.withdraw_missing is None
    ev = next(e for e in p._evidence() if e.get("step") == "withdraw button")
    assert ev["widget"]["name"] == "CollectBalance" and ev["identity"]["tower_type"] == "BananaFarm"
    # another tower's panel: Escape, nothing clicked
    io2 = _IO(tree)
    with pytest.raises(UIAbort, match="not tower 9's.*not acted on"):
        p._run_withdraw(io2, SimpleNamespace(id=9, type_name="DartMonkey", p1=0, p2=0))
    assert io2.clicks == [] and io2.keys == ["escape"]
    # the memory predicate: our cash up by at least 1 from the plan's
    obs = SimpleNamespace(tick=500, me=SimpleNamespace(cash=1200.0))
    chk = p.memory_check(WithdrawBank(4), SimpleNamespace(observation=obs, hud=None))
    assert chk.kind == "cash"
    assert not chk(SimpleNamespace(observation=SimpleNamespace(tick=510, me=SimpleNamespace(cash=1200.5))))
    assert not chk(SimpleNamespace(observation=SimpleNamespace(tick=515, me=SimpleNamespace(cash=None))))
    assert chk(SimpleNamespace(observation=SimpleNamespace(tick=520, me=SimpleNamespace(cash=6200.0))))
    assert chk.frame_tick == 520 and chk.info["withdrawn_at_least"] == 5000.0


def test_real_toggle_state_round_trips():
    """The toggles record (match 4, act seq 135 'regrow toggle off' at tree tick 30619): Regen extra.on True (left on
    by the SecondUpgrade click at seq 124), the click, the read-back False; a toggle already in the wanted state is
    not clicked; Camo's padlock (extra.locked) is never clicked."""
    on, off, on_again = _real("real_hud_toggles.json")
    regen = [next(w for w in s.widgets if w.name == "Regen") for s in (on, off, on_again)]
    camo = [next(w for w in s.widgets if w.name == "Camo") for s in (on, off, on_again)]
    assert [w.extra["on"] for w in regen] == [True, False, True] and not any(w.extra["locked"] for w in regen)
    assert [w.extra["locked"] for w in camo] == [True, True, False] and not any(w.extra["on"] for w in camo)
    tree = RecordTree([on, off])
    p = _real_planner(tree)
    io = _IO(tree, lambda gp: tree.seek(1))
    assert p._run_toggle(io, "regrow", False, None) is True
    assert len(io.clicks) == 1 and regen[0].rect.contains(*io.clicks[0])
    steps = [e for e in p._evidence() if str(e.get("step", "")).startswith("regrow toggle off")]
    assert [e["step"] for e in steps] == ["regrow toggle off read", "regrow toggle off", "regrow toggle off read back"]
    assert steps[0]["on"] is True and steps[-1]["on"] is False
    io2 = _IO(tree)
    assert p._run_toggle(io2, "regrow", False, None) is False and io2.clicks == []
    with pytest.raises(UIAbort, match="padlock"):
        _real_planner(RecordTree([on]))._run_toggle(_IO(RecordTree([on])), "camo", True, None)


@pytest.mark.parametrize("path", [0, 1])
def test_upgrades_send_nothing_with_match4s_real_dispatch(rig_factory, path):
    """The fake client as match 4's: the send panel stays shown under the tower panel, a touch reaches every screen's
    button under the point, and the real rects (the upgrade buttons over the PinkSpaced1 cell / the Regen toggle). The
    centre click sends a PinkSpaced1 / flips Regen (the fake reproduces match 4); the enactor's upgrade sends nothing
    and leaves the toggles alone."""
    real = {"up": [(349.0, 329.0, 51.5, 50.5), (454.0, 329.0, 51.5, 50.5)],
            "cells_x": (337.125, 370.375, 403.625, 436.875), "pitch": PITCH, "cells_y": (339.0, 369.0),
            "cell_wh": (30.5, 30.0), "camo": (473.75, 324.0, 30.5, 30.0), "regen": (473.75, 354.0, 30.5, 30.0),
            "next": (454.0, 337.0, 14.5, 34.0), "prev": (304.0, 337.0, 14.0, 34.0)}
    rig, g, tid = _tower_rig(rig_factory, rnd=13)
    g.real_dispatch, g.geom_over = True, real
    # the fake reproduces match 4: a click at the button's centre also reaches the send panel
    g.selected = tid
    r = real["up"][path]
    g.click(*g.win.to_window(r[0] + r[2] / 2, r[1] + r[3] / 2))
    assert (g.sent, g.toggles["regrow"]) == ((["PinkSpaced1"], False) if path == 0 else ([], True))
    assert (g.towers[tid]["p1"], g.towers[tid]["p2"]) == ((1, 0) if path == 0 else (0, 1))
    g.selected, g.sent, g.toggles["regrow"], g.inputs = None, [], False, []
    for k in range(2):
        res = rig.run(UpgradeTower(tid, path))
        assert res.status == "ok", (res.reason, evidence_of(res))
    assert g.towers[tid]["p1" if path == 0 else "p2"] == 3
    assert g.sent == [] and g.toggles == {"camo": False, "regrow": False}
    ev = next(e for e in evidence_of(res) if e.get("step") == f"upgrade path {path + 1}")
    assert ev["click_point"]["clearance"] >= 0.75


# ------------------------------------------------------------------------------------------------------------------
# 11. human input timing and click jitter (branch live-human-timing; screen.actuator module docstring)
# ------------------------------------------------------------------------------------------------------------------
def _timed(g):
    """Record each input's monotonic time on the fake client (``g.timed``: (kind, t, x, y))."""
    g.timed = []
    for kind in ("click", "move"):
        orig = getattr(g, kind)

        def wrap(x, y, *a, _o=orig, _k=kind):
            g.timed.append((_k, time.monotonic(), x, y))
            return _o(x, y, *a)

        setattr(g, kind, wrap)
    key0 = g.key

    def key(name):
        g.timed.append(("key", time.monotonic(), None, None))
        return key0(name)

    g.key = key


def _run_many(rig, actions, timeout=15.0):
    """Submit ``actions`` at once (one decision), wait for every result."""
    with rig.lock:
        st = rig.game.frame()
        rig.enactor.observe(st)
        ts = [rig.enactor.submit(a, tick=int(st.observation.tick), decision=1) for a in actions]
    got, t_end = [], time.monotonic() + timeout
    while time.monotonic() < t_end and len(got) < len(ts):
        got += rig.enactor.poll()
        time.sleep(0.005)
    by = {r.ticket.id: r for r in got}
    assert len(by) == len(ts), f"{len(by)} of {len(ts)} results"
    return [by[t.id] for t in ts]


def test_a_nine_send_burst_is_paced_like_the_pros_and_logged(rig_factory):
    from bloonsim.screen.actuator import HumanGaps

    pro = json.loads((Path(__file__).resolve().parents[2] / "bloonsim" / "decision" / "human_timing.json")
                     .read_text())["send_bursts"]["nine_sends_s"]
    h = HumanGaps.load()
    rig = rig_factory(human=h)
    g = rig.game
    _timed(g)
    res = _run_many(rig, [SendBloons("RedGroup1") for _ in range(9)])
    assert all(r.status == "ok" for r in res), [(r.status, r.reason) for r in res]
    cell = g.widget("RedGroup1")
    clicks = [(t, x, y) for k, t, x, y in g.timed if k == "click"]
    assert len(clicks) == 9
    gaps = [b[0] - a[0] for a, b in zip(clicks, clicks[1:])]
    total = clicks[-1][0] - clicks[0][0]
    # the eight gaps are send_repeat draws (p5 .. p95) plus the rig's own latency: one burst sits in the pros'
    # nine-send range, never all in one tick, never a constant
    t = h.table("send_repeat")
    assert min(gaps) >= t.q[0] - 0.005 and len({round(x, 3) for x in gaps}) > 4, gaps
    assert pro["p5"] * 0.8 <= total <= pro["p95"] + 9 * 0.06, (total, pro)
    # every click lands inside the cell's inner 60 %, not at one point
    cx, cy, cw, ch = tuple(cell.rect)
    x0, y0 = g.win.to_window(cx + 0.2 * cw, cy + 0.2 * ch)
    x1, y1 = g.win.to_window(cx + 0.8 * cw, cy + 0.8 * ch)
    assert all(x0 - 1e-6 <= x <= x1 + 1e-6 and y0 - 1e-6 <= y <= y1 + 1e-6 for _, x, y in clicks), (clicks, x0, x1)
    assert len({(round(x, 2), round(y, 2)) for _, x, y in clicks}) == 9
    # the rows log the gaps: the between-actions gap of a repeat send is the send_repeat table's
    rows = [row for row in rig.enactor.actuator.rows if row.get("seq") is not None]
    later = [row for row in rows if row["gaps"] and row["gaps"][0].get("kind") == "send_repeat"]
    assert len(later) == 8, [row["gaps"][:1] for row in rows]
    assert all(t.q[0] - 1e-3 <= row["gaps"][0]["total_s"] <= t.q[-1] + 1e-3 for row in later)
    jit = [e["jitter"] for r in res for e in evidence_of(r) if e.get("step") == "send cell RedGroup1"]
    assert len(jit) == 9 and all(j.get("offset") for j in jit)


def test_a_ui_placement_samples_its_card_to_field_gap(rig_factory):
    """Two routine placements: each samples its card -> field gap, and the second waits the consecutive-placement
    pair gap from the first's last input ([live-urgency]: the routine rule; the pair table's p95 is 12.0 s, so the
    rig waits past it: on main this test timed out at 6 s on a long draw)."""
    from bloonsim.screen.actuator import HumanGaps

    h = HumanGaps.load()
    rig = rig_factory(human=h)
    g = rig.game
    _timed(g)
    seen = []
    last_prev = None
    for x in (60.0, 112.0):
        g.timed.clear()
        r = rig.run(PlaceTower("Bloonchipper", x, 214.0), timeout=h.table("placement").q[-1] + 8.0)
        assert r.status == "ok", (r.reason, evidence_of(r))
        row = next(e for e in r.detail["gaps"] if e.get("gap") == "hud_field")
        t = h.table("hud_field")
        assert t.q[0] - 1e-3 <= row["planned_s"] <= t.q[-1] + 1e-3
        (k0, t0, *_), (k1, t1, *_) = g.timed[0], g.timed[1]
        assert (k0, k1) == ("click", "move") and t1 - t0 >= row["planned_s"] - 0.01, (g.timed, row)
        seen.append(row["planned_s"])
        between = next(e for e in r.detail["gaps"] if e.get("gap") == "between")
        assert between["rule"] == "routine"
        if last_prev is not None:  # the second placement: the pair gap (less its lead) from the first's last input
            assert between["kind"] == "placement" and between["table"] == "placement"
            p = h.table("placement")
            assert p.q[0] - 1e-3 <= between["total_s"] <= p.q[-1] + 1e-3
            assert t0 - last_prev >= between["first_s"] - 0.02, (t0 - last_prev, between)
        last_prev = g.timed[-1][1]
    assert seen[0] != seen[1]


def test_an_urgent_placement_goes_on_the_reaction_rule_from_its_trigger(rig_factory):
    """[live-urgency] A placement tagged urgent with a trigger 4 s old (the reaction draw pinned at the pooled p50,
    3.52 s: already past) goes out with only its sub-step gaps: its first input within a tick or so of the order's
    start, the whole placement within one card -> field gap; the row names the urgent rule."""
    from bloonsim.screen.actuator import HumanGaps

    class Pinned(HumanGaps):
        def reaction(self, rush_class=None):
            t = self.reaction_table(rush_class)
            return t, t.quantile(0.5)

    h = Pinned.load()
    rig = rig_factory(human=h)
    g = rig.game
    _timed(g)
    r0 = rig.run(PlaceTower("Bloonchipper", 60.0, 214.0), timeout=h.table("placement").q[-1] + 8.0)
    assert r0.status == "ok", (r0.reason, evidence_of(r0))
    last_prev = g.timed[-1][1]
    g.timed.clear()
    tag = {"urgency": "urgent", "why": "fix:scan", "trigger_age_s": 4.0}
    t_sub = time.monotonic()
    r = rig.run(PlaceTower("Bloonchipper", 112.0, 214.0), tag=tag)
    assert r.status == "ok", (r.reason, evidence_of(r))
    row = next(e for e in r.detail["gaps"] if e.get("gap") == "between")
    assert row["rule"] == "urgent" and row["why"] == "fix:scan" and row["table"] == "reaction:all"
    assert row["late"] and row["lead_s"] == 0.0 and row["trigger_age_s"] >= 4.0 - 1e-3
    assert row["reaction_s"] == pytest.approx(h.reaction_table().q[9], abs=1e-6)
    hud = next(e for e in r.detail["gaps"] if e.get("gap") == "hud_field")
    first_t = g.timed[0][1]
    assert first_t - max(t_sub, last_prev) <= 0.25, (first_t - t_sub, first_t - last_prev)
    assert g.timed[-1][1] - first_t <= hud["planned_s"] + 0.35, (g.timed, hud)


def test_jittered_upgrade_clicks_keep_the_clearance_on_match4s_real_dispatch(rig_factory):
    """The click jitter on match 4's real rects (the upgrade buttons over the PinkSpaced1 cell / the Regen toggle):
    the random point keeps the clearance, so nothing is sent and no toggle flips, and the points differ."""
    from bloonsim.screen.actuator import HumanGaps

    real = {"up": [(349.0, 329.0, 51.5, 50.5), (454.0, 329.0, 51.5, 50.5)],
            "cells_x": (337.125, 370.375, 403.625, 436.875), "pitch": PITCH, "cells_y": (339.0, 369.0),
            "cell_wh": (30.5, 30.0), "camo": (473.75, 324.0, 30.5, 30.0), "regen": (473.75, 354.0, 30.5, 30.0),
            "next": (454.0, 337.0, 14.5, 34.0), "prev": (304.0, 337.0, 14.0, 34.0)}
    rig, g, tid = _tower_rig(rig_factory, rnd=13, human=HumanGaps.load())
    g.real_dispatch, g.geom_over = True, real
    pts = []
    for path in (0, 1, 0, 1):
        res = rig.run(UpgradeTower(tid, path))
        assert res.status == "ok", (res.reason, evidence_of(res))
        ev = next(e for e in evidence_of(res) if e.get("step") == f"upgrade path {path + 1}")
        pts.append(tuple(ev["game"]))
    assert g.sent == [] and g.toggles == {"camo": False, "regrow": False}
    # [live-caps-pro] the wide run's flaky failure: path 1's free band is narrow, all draws of the inner share could
    # miss it and two clicks fell back to click_point's one point; the fallback is now jittered within its spare
    # clearance, so the four clicks differ
    assert len(set(pts)) == 4, pts


def test_a_click_whose_inner_draws_all_miss_is_still_jittered_within_its_spare_clearance():
    """[live-caps-pro] A button whose free band lies outside the inner 60 % (an enabled button over x 0 .. 33 of a
    40 wide one): every inner draw misses, the click goes around click_point's point, never twice the same point,
    each keeping the clearance rule."""
    import random

    from bloonsim.live.enact_ui import CLICK_CLEARANCE, _rect_dist, click_point, jitter_click_point

    w = SimpleNamespace(rect=(0.0, 0.0, 40.0, 40.0), visible=True, enabled=True, button=True, path=("S", "w"))
    o = SimpleNamespace(rect=(0.0, 0.0, 33.0, 40.0), visible=True, enabled=True, button=True, path=("T", "o"))
    snap = SimpleNamespace(widgets=[w, o])
    gp, info = click_point(snap, w)
    assert gp == (36.5, 20.0) and info["clearance"] == pytest.approx(3.5)
    rng = random.Random(3)
    out = [jitter_click_point(snap, w, gp, info, rng) for _ in range(50)]
    pts = [p for p, _rec in out]
    assert all(rec.get("around") == "click_point" for _p, rec in out)
    assert len(set(pts)) == 50
    for x, y in pts:
        assert _rect_dist((x, y), o.rect) >= CLICK_CLEARANCE - 1e-9
        assert min(x, 40.0 - x, y, 40.0 - y) >= CLICK_CLEARANCE - 1e-9


def test_consecutive_upgrades_on_one_tower_reuse_its_open_panel(rig_factory):
    """[live-caps-pro] Pros click the next upgrade ~0.15 s later on the open panel: three orders on one tower in one
    decision (path 1, path 1, path 2): one select click, the panel kept open between them (no Escape), the later
    upgrades clicked as their order's first input after the between-actions gap (upgrade_repeat for the same path,
    button_to_button for the other), one Escape after the last."""
    from bloonsim.screen.actuator import HumanGaps

    h = HumanGaps.load()
    rig, g, tid = _tower_rig(rig_factory, human=h)
    _timed(g)
    res = _run_many(rig, [UpgradeTower(tid, 0), UpgradeTower(tid, 0), UpgradeTower(tid, 1)])
    assert all(r.status == "ok" for r in res), [(r.status, r.reason, evidence_of(r)) for r in res]
    assert (g.towers[tid]["p1"], g.towers[tid]["p2"]) == (2, 1)
    tower_pt = g.window_of(*FieldMap.from_rects(g.rects, g.slot).to_game(60.0, 60.0))
    assert g.clicks().count(tower_pt) == 1, g.inputs
    assert [i for i in g.inputs if i[0] == "key"] == [("key", "escape")] and g.inputs[-1] == ("key", "escape")
    ups = [t for k, t, x, y in g.timed if k == "click" and (round(x, 1), round(y, 1)) != tower_pt]
    assert len(ups) == 3, g.timed
    kept = [e for r in res[:2] for e in evidence_of(r) if str(e.get("did", "")).startswith("panel kept open")]
    assert len(kept) == 2
    skip = [e for r in res[1:] for e in evidence_of(r) if e.get("did") == "panel open: no select"]
    assert len(skip) == 2
    for r, kind, up0, up1 in ((res[1], "upgrade_repeat", ups[0], ups[1]), (res[2], "button_to_button", ups[1], ups[2])):
        row = next(x for x in r.detail["gaps"] if x.get("gap") == "between")
        assert row["kind"] == kind, r.detail["gaps"]
        assert any(x.get("gap") == "lead_dropped" for x in r.detail["gaps"]), "no select: the lead gap goes back"
        t = h.table(kind)
        assert t.q[0] - 1e-3 <= row["total_s"] <= t.q[-1] + 1e-3
        assert up1 - up0 >= row["total_s"] - 0.01, (up1 - up0, row)
        assert up1 - up0 < row["total_s"] + 0.25, ("no Escape, no select, no card-to-field lead in between",
                                                   up1 - up0, r.detail["gaps"])


# ------------------------------------------------------------------------------------------------------------------
# [enact-burst-prepage] a boosted kill burst turns its first send's page before the boost
# ------------------------------------------------------------------------------------------------------------------
BURST_LEAD_TICKS = 14
TICK_S = 1.0 / 60.0


def _submit_burst(rig, actions_gaps, timeout=15.0):
    """One decision's burst: each (action, gap_s) submitted at once, as ``LiveLoop._issue`` does."""
    with rig.lock:
        st = rig.game.frame()
        rig.enactor.observe(st)
        ts = [rig.enactor.submit(a, tick=int(st.observation.tick), decision=7, gap_s=gap) for a, gap in actions_gaps]
    got, t_end = [], time.monotonic() + timeout
    while time.monotonic() < t_end and len(got) < len(ts):
        got += rig.enactor.poll()
        time.sleep(0.005)
    by = {r.ticket.id: r for r in got}
    assert len(by) == len(ts), f"{len(by)} of {len(ts)} results"
    return [by[t.id] for t in ts]


def test_a_boosted_burst_turns_the_first_sends_page_before_the_boost(rig_factory):
    """E10 match 5: the only boosted kill burst lost 1.56 s between the boost and the BFB because the two NextPage
    clicks came after the boost. Now: NextPage, NextPage, boost, cell, the cell on the plan's lead (14 ticks) from the
    boost +- one tick."""
    from bloonsim.live.enact import is_bloon_boost
    from bloonsim.screen.actuator import HumanGaps

    assert is_bloon_boost("BloonPower_ImprovedBoost") and is_bloon_boost("BloonPower_Boost")
    assert not is_bloon_boost("EconomyPower_EcoBoost") and not is_bloon_boost("TrackPower_MonkeyGlue")
    assert send_where("BFBSpaced1")["page"] == 2
    rig = rig_factory(human=HumanGaps.load(), rnd=20)
    g = rig.game
    _timed(g)
    lead = BURST_LEAD_TICKS * TICK_S
    boost, send = _submit_burst(rig, [(ActivatePower("BloonPower_ImprovedBoost"), None),
                                      (SendBloons("BFBSpaced1"), lead)])
    assert boost.status == "ok" and send.status == "ok", [(r.status, r.reason, evidence_of(r)) for r in (boost, send)]
    assert _steps(boost) == ["next page (for BFBSpaced1)", "next page (for BFBSpaced1)",
                             "power BloonPower_ImprovedBoost"], _steps(boost)
    assert not any("page" in s for s in _steps(send)), ("the send's page step posts nothing: its page is shown",
                                                        _steps(send))
    assert _steps(send)[-1] == "send cell BFBSpaced1"
    assert g.scroll == 8 and "BFBSpaced1" in g.sent
    clicks = [t for k, t, _x, _y in g.timed if k == "click"]
    assert len(clicks) == 4, g.timed
    dt = clicks[3] - clicks[2]
    assert abs(dt - lead) <= TICK_S, (dt, lead, send.detail.get("gaps"))
    pre = [e for e in evidence_of(boost) if e.get("plan") == "burst prepage"]
    assert len(pre) == 1 and pre[0]["send"] == "BFBSpaced1" and pre[0]["shown"] is False


@pytest.mark.parametrize("case", ["locked", "no_chevron"])
def test_a_burst_whose_first_send_cannot_go_is_held_without_the_boost(rig_factory, case):
    """The first send's cell locked or its page unreachable: no boost, no input at all; the burst's sends go with it."""
    rig = rig_factory(rnd=20)
    g = rig.game
    if case == "locked":
        g.send_menu["BFBSpaced1"]["unlocked"] = False
    else:
        g.removed.add("NextPage")
    boost, send = _submit_burst(rig, [(ActivatePower("BloonPower_ImprovedBoost"), None),
                                      (SendBloons("BFBSpaced1"), BURST_LEAD_TICKS * TICK_S)])
    assert boost.status == "refused" and "burst held (no boost)" in boost.reason, (boost.status, boost.reason)
    assert send.status == "refused" and "burst held" in send.reason, (send.status, send.reason)
    assert g.inputs == [] and g.powers["BloonPower_ImprovedBoost"]["uses"] == 3


def test_a_boost_without_a_burst_send_behind_it_is_one_click(rig_factory):
    rig = rig_factory()
    g = rig.game
    r = rig.run(ActivatePower("BloonPower_ImprovedBoost"))
    assert r.status == "ok", r.reason
    assert _steps(r) == ["power BloonPower_ImprovedBoost"] and g.scroll == 0


class _Snap:
    """A minimal UI snapshot: ``widgets``, ``find(pred=)``, a fixed ``covered_by`` answer."""

    def __init__(self, widgets, cover=None):
        self.widgets, self.cover, self.tick = list(widgets), cover, 1

    def find(self, pred=None, cls=None):
        return [w for w in self.widgets if (pred is None or pred(w)) and (cls is None or w.cls == cls)]

    def covered_by(self, w):
        return self.cover


def _sw(cls, name, path, rect=(0.0, 0.0, 20.0, 20.0), kind="widget", **extra):
    return SimpleNamespace(cls=cls, name=name, path=tuple(path), rect=rect, visible=True, enabled=True, kind=kind,
                           button=True, touch=True, screen_index=0, extra=extra)


def test_ability_icon_under_a_child_widget_outside_the_shop_screen():
    """[E10 match 9b] all 15 MOAB Assassin uses were refused: the three CAbilityButtons' own sprite read
    tower_thumbs_box. The ability bar is searched anywhere in the tree and the icon read from a widget under the
    button; a box-only bar is still refused (no guessed button)."""
    p = _planner(FakeClient("left"))
    hud = _sw("CAbilityBar", "", ("CGameScreen", "bar"), kind="screen")
    other = _sw("CAbilityButton", "Ability", ("CGameScreen", "bar", "b0"), sprite="tower_thumbs_box")
    other_icon = _sw("CSprite", "", ("CGameScreen", "bar", "b0", "i"), sprite="farm_icon")
    mine = _sw("CAbilityButton", "Ability", ("CGameScreen", "bar", "b1"), sprite="tower_thumbs_box")
    mine_icon = _sw("CSprite", "", ("CGameScreen", "bar", "b1", "i"), sprite="artillery_icon")
    s = _Snap([hud, other, other_icon, mine, mine_icon])
    assert p.ability_button(s, "MortarTower") is mine
    assert p.ability_button(_Snap([hud, other, mine]), "MortarTower") is None


def test_a_page_chevron_over_an_off_page_send_cell_is_no_blocker_when_locating_it():
    """[E10 match 9b] 35 PinkGroup1 sends refused 'page to PinkGroup1: ...PrevPage drawn over the target: not
    clicked': the page turn only locates the cell, so a chevron drawn over it does not stop the paging; any other
    cover (and the cell click itself) still aborts."""
    p = _planner(FakeClient("left"))
    root = ("CGameScreen", "CGameHudScreen_Tablet", "CBloonSpawningScreen_Tablet")
    cell = _sw("CBloonButton", "BloonSet", root + ("c9",))
    prev = _sw("CSpriteButton", "PrevPage", root + ("PrevPage",))
    snap = _Snap([cell, prev], cover=prev)
    p._snap_run = lambda sent=False: snap
    p._settle = lambda what="": None
    p._window_check = lambda *a, **k: None
    assert p._clear(None, lambda s: cell, None, "page to PinkGroup1", page_cover_ok=True) == (snap, cell, False)
    with pytest.raises(UIAbort, match="PrevPage drawn over the target"):
        p._clear(None, lambda s: cell, None, "page to PinkGroup1")
    snap.cover = _sw("CSpriteButton", "Sell", ("CGameScreen", "x"))
    with pytest.raises(UIAbort, match="drawn over the target"):
        p._clear(None, lambda s: cell, None, "page to PinkGroup1", page_cover_ok=True)


# ------------------------------------------------------------------------------------------------------------------
# [enact-housekeep] e10_match11: CRuleSetPopup up until the first order at tick 1825 (the end of round 1)
# ------------------------------------------------------------------------------------------------------------------
def _hk_rig(rig_factory, **kw):
    """A rig whose worker never housekeeps on its own (the tests call ``housekeep`` themselves)."""
    rig = rig_factory(**kw)
    rig.enactor.executor.on_idle = None
    return rig


def _hk_rows(rig):
    return [r for r in rig.enactor.actuator.rows if r.get("kind") == "Housekeep"]


def test_housekeep_closes_a_visible_rules_popup_once_while_idle(rig_factory):
    rig = _hk_rig(rig_factory)
    g = rig.game
    g.rules_popup = True
    close = g.widget("Continue")
    did = rig.enactor.housekeep()
    assert did is not None and did["closed"] and did["popup"] == "CRuleSetPopup", did
    assert g.inputs == [("click",) + g.window_of(*_centre(close))], g.inputs
    assert not g.rules_popup
    rows = _hk_rows(rig)
    assert len(rows) == 1 and rows[0]["ok"] and "closed CRuleSetPopup at match start" in rows[0]["reason"]
    assert any(e.get("step") == "close CRuleSetPopup at match start" for e in rows[0]["evidence"])
    for _ in range(3):  # no popup any more: nothing clicked, nothing logged
        assert rig.enactor.housekeep() is None
    assert len(g.inputs) == 1 and len(_hk_rows(rig)) == 1


def test_housekeep_never_presses_escape_and_stops_after_its_tries(rig_factory):
    """A popup that does not go (a dry run's): its Continue at most ``housekeep_tries`` times, never Escape, never
    DontShowCheck."""
    rig = _hk_rig(rig_factory)
    g = rig.game
    g.rules_popup = True
    rig.enactor.planner.ui_wait_s = 0.02
    keep = g.click
    g.click = lambda x, y, button="left": g.inputs.append(("click", round(x, 1), round(y, 1)))  # the popup stays
    try:
        for _ in range(5):
            rig.enactor.housekeep()
    finally:
        g.click = keep
    close = g.widget("Continue")
    assert g.inputs == [("click",) + g.window_of(*_centre(close))] * 3, g.inputs
    assert all(not r["ok"] and "still up" in r["reason"] for r in _hk_rows(rig))


def test_housekeep_does_nothing_while_an_order_is_in_flight(rig_factory):
    rig = _hk_rig(rig_factory)
    g = rig.game
    g.rules_popup = True
    rig.enactor.planner.cur_ticket = object()  # an order being enacted: its own guard closes the popup
    try:
        assert rig.enactor.executor.busy()
        assert rig.enactor.housekeep() is None
    finally:
        rig.enactor.planner.cur_ticket = None
    assert g.inputs == [] and g.rules_popup and not _hk_rows(rig)
    r = rig.run(PlaceTower("BananaFarm", 60.0, 100.0))  # as before: the order closes it first
    assert r.status == "ok", r.reason
    assert any(str(e.get("step", "")).startswith("close CRuleSetPopup before") for e in evidence_of(r))
    assert not _hk_rows(rig)


def test_housekeep_does_nothing_on_the_end_screen_or_without_the_match_hud(rig_factory):
    rig = _hk_rig(rig_factory)
    g = rig.game
    g.rules_popup, g.end_screen = True, True
    assert rig.enactor.housekeep() is None
    g.end_screen = False

    def strip(node):
        if isinstance(node, dict):
            for k in ("children", "screens"):
                if isinstance(node.get(k), list):
                    node[k] = [strip(c) for c in node[k]
                               if not (isinstance(c, dict) and c.get("cls") == "CGameHudScreen_Tablet")]
        return node

    rig.enactor.planner.ui = SimpleNamespace(snapshot=lambda: snapshot_from_json(strip(g.tree()), source="no hud"))
    assert rig.enactor.housekeep() is None
    assert g.inputs == [] and g.rules_popup and not _hk_rows(rig)


def test_the_idle_worker_closes_the_rules_popup_on_its_own(rig_factory):
    """The executor's worker calls the housekeeping after ``idle_poll_s`` without an order: the popup goes with no
    action submitted."""
    rig = rig_factory()
    g = rig.game
    rig.enactor.executor.idle_poll_s = 0.05
    g.rules_popup = True
    close = g.widget("Continue")
    t_end = time.monotonic() + 3.0
    while g.rules_popup and time.monotonic() < t_end:
        time.sleep(0.01)
    assert not g.rules_popup
    time.sleep(0.2)
    assert g.inputs == [("click",) + g.window_of(*_centre(close))]
    assert len(_hk_rows(rig)) == 1
