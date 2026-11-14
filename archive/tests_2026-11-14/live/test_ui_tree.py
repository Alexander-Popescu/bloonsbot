"""bloonsim.live.ui_tree: the /btdb_ui segment layout (planted buffers and the C++ walker bench's own segment), the
trace records, the window mapping, the fixtures, and the static inventory's coverage of the screens seen live."""

from __future__ import annotations

import glob
import json
import re
import shutil
import struct
import subprocess
import zlib
from pathlib import Path

import pytest

from bloonsim.live import ui_tree as U
from bloonsim.live.screens import Catalogue, tower_of

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "live" / "fixtures" / "ui"
INDEX = FIX / "screen_definitions_index.json"
UI_FIXTURES = ("ui_main_menu", "ui_room_select", "ui_lobby_picker", "ui_hud_left", "ui_hud_right", "ui_tower_panel",
               "ui_send_panel", "ui_end_screen", "ui_rules_popup")


# ======================================================================================================================
# a Python writer of the segment (mirror of ui_walk.h's Walker::publish) for planted buffers
# ======================================================================================================================
def pack_screen(cls: int, *, depth: int = 0, flags: int = U.S_DRAWN, parent: int = U.NO_PARENT, name: str = "",
                first: int = 0, n: int = 0, xval: int = 0, xid: int = 0, xkind: int = 0, ptr: int = 0x1000,
                z: float = 1.0, xstate: int = 0, xf: tuple[float, float] = (0.0, 0.0), xaux: int = 0,
                order: int = 0) -> bytes:
    return U.SCREEN.pack(ptr, cls, depth, flags, 2, 0, z, first, n, 1, parent, name.encode()[:31], xval, xid, xkind,
                         xstate, xf[0], xf[1], xaux, order)


def pack_rec(cls: int, rect: tuple[float, float, float, float], *, parent: int = U.NO_PARENT, depth: int = 0,
             screen: int = 0, flags: int = U.F_VISIBLE | U.F_SHOWN | U.F_ENABLED, name: str = "", text: str = "",
             extra: str = "", extra2: str = "", xval: int = 0, xkind: int = 0, obj: int = 0x2000, xstate: int = 0,
             vflags: int = 0, colour: int = 0, sprite: str = "") -> bytes:
    x, y, w, h = rect
    return U.REC.pack(parent, depth, screen, cls, flags, x, y, w, h, x, y, obj, 0, 0, 0, 0, 0, 0, 1, w, h, 1.0, 1.0,
                      name.encode()[:47], text.encode()[:47], extra.encode()[:31], extra2.encode()[:31], xval, xkind,
                      xstate, vflags, colour, sprite.encode()[:31])


def pack_long(rec: int, text: str) -> bytes:
    b = text.encode()
    return U.LONG.pack(rec, len(b), 0, b[:U.LONG_LEN - 1])


class SegWriter:
    def __init__(self, classes: list[str]) -> None:
        self.buf = bytearray(U.SEG_BYTES)
        self.k = 0
        for i, c in enumerate(classes):
            off = U.CLASSES_OFF + i * U.CLASS_LEN
            self.buf[off:off + len(c)] = c.encode()
        U.SEG_HDR.pack_into(self.buf, 0, b"\0" * 8, U.VERSION, U.SEG_BYTES, U.N_SLOTS, U.SLOT_BYTES, U.MAX_RECS,
                            U.REC.size, U.MAX_SCREENS, U.SCREEN.size, U.MAX_CLASSES, U.CLASS_LEN, 0, 0, 0,
                            U.HDR_ACTIVE, len(classes), U.CLASSES_OFF, U.SLOTS_OFF, 0, 0, 0)
        self.buf[0:8] = U.MAGIC

    def geometry(self, g: U.Geometry, seq: int = 2) -> None:
        U.GEOM.pack_into(self.buf, U.GEOM_OFF, seq, 0, g.input_scale, g.input_off_x, g.input_off_y, g.true_height,
                         g.win_x, g.win_y, g.win_w, g.win_h, g.view_x, g.view_y, g.view_w, g.view_h,
                         g.backing_scale, int(g.retina_fix), g.window_number, 1, g.win_state, g.overlay,
                         g.overlay_events)

    def publish(self, screens: list[bytes], recs: list[bytes], *, frame: int = 1, top: int = 0, flags: int = 0,
                dropped: int = 0, torn: bool = False, longs: list[bytes] = (), cut: dict | None = None) -> None:
        k = self.k
        base = U.SLOTS_OFF + (k % U.N_SLOTS) * U.SLOT_BYTES
        cv = [int((cut or {}).get(key, 0)) for key in U.CUT_KEYS]
        U.SLOT_HDR.pack_into(self.buf, base, 2 * k + 1, frame, 123, len(recs), len(screens), flags, 5000, 1, top,
                             dropped, 0, len(longs), 0, *cv)
        for i, s in enumerate(screens):
            o = base + U.SCREENS_OFF + i * U.SCREEN.size
            self.buf[o:o + U.SCREEN.size] = s
        for i, r in enumerate(recs):
            o = base + U.RECS_OFF + i * U.REC.size
            self.buf[o:o + U.REC.size] = r
        for i, ln in enumerate(longs):
            o = base + U.LONG_OFF + i * U.LONG.size
            self.buf[o:o + U.LONG.size] = ln
        if not torn:
            struct.pack_into("<Q", self.buf, base, 2 * k + 2)
        self.k = k + 1
        struct.pack_into("<Q", self.buf, 48, self.k)


CLASSES = ["15CMainMenuScreen", "12CLobbyScreen", "13CRuleSetPopup", "7CSprite", "15CFlashingButton",
           "11CTextObject", "12CTowerButton", "22CTowerSelectionButtons", "13CToggleButton", "18CIncomeBoostButton",
           "12CPowerButton", "26CTowerUpgradeScreen_Tablet", "12CBloonButton", "N7Replays19CReplaySelectScreenE",
           "21CTowerPlacementScreen", "11CGameScreen", "20CLobbyModule_Loadout", "12CAlertScreen", "13CSpriteButton",
           "16CSomeNewPopupXyz"]
C = {demangle: i for i, demangle in enumerate(U.demangle(c) for c in CLASSES)}


def planted() -> SegWriter:
    w = SegWriter(CLASSES)
    screens = [pack_screen(C["CMainMenuScreen"], name="MainMenu", first=0, n=8),
               pack_screen(C["CLobbyScreen"], depth=1, parent=0, name="Lobby", first=8, n=7),
               pack_screen(C["CTowerUpgradeScreen_Tablet"], name="TowerUpgrade", first=15, n=0, xval=0x2000, xid=9,
                           xkind=U.X_TOWER_PANEL),
               pack_screen(C["CRuleSetPopup"], flags=U.S_DRAWN | U.S_TOP, name="RuleSetPopup", first=15, n=2)]
    btn = U.F_VISIBLE | U.F_SHOWN | U.F_ENABLED | U.F_BUTTON | U.F_TOUCH
    recs = [
        # main menu (records 0..7)
        pack_rec(C["CSprite"], (0, 0, 512, 384)),
        pack_rec(C["CFlashingButton"], (181, 150, 150, 60), parent=0, depth=1, flags=btn, name=""),
        pack_rec(C["CTextObject"], (200, 170, 110, 20), parent=1, depth=2, text="QUICK PLAY",
                 flags=U.F_VISIBLE | U.F_SHOWN | U.F_ENABLED | U.F_TEXT),
        pack_rec(C["CFlashingButton"], (20, 320, 60, 50), parent=0, depth=1, flags=btn, name="Store"),
        pack_rec(C["CSprite"], (0, 0, 10, 10), parent=0, depth=1),
        pack_rec(C["CSprite"], (10, 0, 10, 10), parent=0, depth=1),
        pack_rec(C["CFlashingButton"], (90, 320, 60, 50), parent=0, depth=1, flags=btn & ~U.F_ENABLED | U.F_PRESSED,
                 name="Guilds"),
        pack_rec(C["CSprite"], (600, 0, 10, 10), parent=0, depth=1),  # off the view (with geometry: not visible)
        # lobby (8..14)
        pack_rec(C["CSprite"], (0, 0, 512, 384), screen=1),
        pack_rec(C["CTowerButton"], (50, 185, 35, 45), parent=8, depth=1, screen=1, extra2="banana_farm_icon",
                 xval=0x2000, xkind=U.X_TOWER_BUTTON),
        pack_rec(C["CTowerButton"], (376, 205, 47, 47), parent=8, depth=1, screen=1,
                 extra2="bonus_tower_question_mark", xval=0, xkind=U.X_TOWER_BUTTON),
        pack_rec(C["CTowerSelectionButtons"], (48, 323, 29, 36), parent=8, depth=1, screen=1, extra="DartlingGun",
                 extra2="dartling_gun_icon", xval=0x20000, xkind=U.X_SHOP_CARD),
        pack_rec(C["CToggleButton"], (472, 324, 32, 29), parent=8, depth=1, screen=1, flags=btn, name="Camo",
                 xval=1 | 2, xkind=U.X_TOGGLE),
        pack_rec(C["CIncomeBoostButton"], (300, 260, 48, 48), parent=8, depth=1, screen=1, flags=btn, name="Income",
                 xval=1000 | (70 << 32), xkind=U.X_INCOME_BOOST),
        pack_rec(C["CBloonButton"], (337, 339, 26, 27), parent=8, depth=1, screen=1, flags=btn, name="BloonSet",
                 xval=0x40, xkind=U.X_BLOON_BUTTON),
        # rules popup (15..16)
        pack_rec(C["CSprite"], (106, 72, 300, 240), screen=3),
        pack_rec(C["CFlashingButton"], (196, 260, 120, 36), parent=15, depth=1, screen=3, flags=btn,
                 name="Continue"),
    ]
    w.publish(screens, recs, frame=77, top=3)
    return w


# ======================================================================================================================
# layout and parsing
# ======================================================================================================================
def test_layout_sizes_match_the_walker():
    h = (ROOT / "tools" / "trace" / "ui_walk.h").read_text(encoding="utf-8")
    assert "sizeof(UiRec) == 272" in h and "sizeof(UiScreen) == 96" in h and "sizeof(UiSlotHdr) == 128" in h
    assert "sizeof(UiGeom) == 128" in h and "sizeof(UiSegHdr) == 256" in h and "sizeof(UiLongText) == 512" in h
    assert "kSlotBytes == 569344 && kSegBytes == 4591616" in h and f'kMagic[9] = "{U.MAGIC.decode()}"' in h
    assert U.REC.size == 272 and U.SCREEN.size == 96 and U.SLOT_HDR.size == 128 and U.GEOM.size == 128
    assert U.SLOT_BYTES == 569344 and U.SEG_BYTES == 4591616
    # layout 3: the slot header's cut counts in UiSlotHdr order, the folded flag, the exploded-text kind
    body = h[h.index("struct UiSlotHdr"):h.index("struct UiLongText")]
    fields = re.findall(r"uint32_t (\w+);", body)
    assert fields[-8:] == ["walked", "cut_button", "cut_text", "cut_sprite", "cut_other", "cut_unwalked",
                           "folded_recs", "folded"]
    assert [f.replace("cut_", "") for f in fields[-8:]] == list(U.CUT_KEYS)
    assert re.search(r"constexpr uint16_t kFFolded = 1u << (\d+);", h).group(1) == str(U.F_FOLDED.bit_length() - 1)
    assert int(re.search(r"constexpr uint8_t kXExplodedText = (\d+);", h).group(1)) == U.X_EXPLODED_TEXT
    assert int(re.search(r"constexpr uint32_t kMaxWalk = (\d+);", h).group(1)) >= U.MAX_RECS
    for name, val in (("kMaxRecs", U.MAX_RECS), ("kMaxScreens", U.MAX_SCREENS), ("kMaxClasses", U.MAX_CLASSES),
                      ("kStrLen", U.STR_LEN), ("kExtraLen", U.EXTRA_LEN), ("kClassLen", U.CLASS_LEN),
                      ("kSlots", U.N_SLOTS), ("kMaxLong", U.MAX_LONG), ("kLongLen", U.LONG_LEN),
                      ("kVersion", U.VERSION)):
        m = re.search(rf"constexpr uint32_t {name} = (\d+);", h)
        assert m and int(m.group(1)) == val, name
    for name, val in (("kSPopup", U.S_POPUP), ("kSCut", U.S_CUT), ("kVSprite", U.V_SPRITE), ("kVLong", U.V_LONG),
                      ("kXPlacement", U.X_PLACEMENT), ("kXLobby", U.X_LOBBY), ("kPlaceOk", U.PLACE_OK),
                      ("kPlaceBad", U.PLACE_BAD)):
        m = re.search(rf"constexpr uint8_t {name} = (?:1u << )?(\d+)", h)
        assert m, name
        got = int(m.group(1))
        assert (1 << got if "1u <<" in m.group(0) else got) == val, name
    for name, val in (("kWMiniaturized", U.W_MINIATURIZED), ("kWOccVisible", U.W_OCC_VISIBLE),
                      ("kWOnScreen", U.W_ON_SCREEN), ("kWAppActive", U.W_APP_ACTIVE), ("kWRead", U.W_READ)):
        m = re.search(rf"constexpr uint32_t {name} = 1u << (\d+);", h)
        assert m and 1 << int(m.group(1)) == val, name
    lay = json.loads((ROOT / "tools" / "trace" / "btdb_layout.json").read_text(encoding="utf-8"))["layout"]["UI"]
    assert (lay["RGBA_PLACE_OK"], lay["RGBA_PLACE_BAD"], lay["RGBA_NEVER_MOVED"]) == (
        U.RGBA_PLACE_OK, U.RGBA_PLACE_BAD, U.RGBA_NEVER_MOVED)
    rc = (ROOT / "tools" / "trace" / "recorder.cpp").read_text(encoding="utf-8")
    assert re.search(r"R_UI = 25,", rc) and re.search(r"R_UICLASS = 26,", rc) and re.search(r"R_UI2 = 27,", rc)
    assert "put(R_UI2, r.b)" in rc and "put(R_UI, r.b)" not in rc


def test_no_snapshot_before_the_first_frame():
    assert U.UITree.from_buffer(bytearray(U.SEG_BYTES)).snapshot() is None  # no magic yet
    w = SegWriter(CLASSES)
    t = U.UITree.from_buffer(w.buf)
    assert t.ready() and t.snapshot() is None  # magic, no snapshot published
    assert t.to_window(10, 10) is None  # no geometry yet
    w.publish([pack_screen(0)], [], torn=True)  # a writer inside the slot: never a torn read
    assert t.snapshot(retries=3) is None


def test_planted_segment_parses():
    w = planted()
    s = U.UITree.from_buffer(w.buf).snapshot()
    assert s is not None and s.tick == 77 and s.seq == 1
    assert s.top_screen() == "CRuleSetPopup"
    assert s.screens == ("CMainMenuScreen", "CLobbyScreen", "CTowerUpgradeScreen_Tablet", "CRuleSetPopup")
    assert [p.cls for p in s.popups()] == ["CRuleSetPopup"]
    menu = s.screen_widget("CMainMenuScreen")
    lobby = s.screen_widget("CLobbyScreen")
    assert menu.path == ("CMainMenuScreen",) and lobby.path == ("CMainMenuScreen", "CLobbyScreen")
    assert lobby.under(menu) and menu.kind == "screen" and lobby.depth == 1
    # every child's path starts with its parent's; a screen's subtree by path prefix
    for x in s.widgets:
        if x.parent is not None:
            p = s.widgets[x.parent]
            assert x.path[:len(p.path)] == p.path and len(x.path) == len(p.path) + 1
            assert x.index in p.children
    play = s.find(text="^quick play$")[0]
    assert s.widgets[play.parent].cls == "CFlashingButton" and play.path[-2] == "CFlashingButton"
    store = s.first(name="^Store$")
    assert store.rect == U.Rect(20, 320, 60, 50) and store.button and store.touch and store.enabled
    guilds = s.first(name="Guilds")
    assert not guilds.enabled and guilds.pressed
    sprites = [x for x in s.subtree(menu) if x.cls == "CSprite" and x.screen == "CMainMenuScreen"]
    assert [x.path[-1] for x in sprites] == ["CSprite", "CSprite", "CSprite#2", "CSprite#3"]
    assert all(x.screen == "CMainMenuScreen" for x in s.subtree(menu) if x.kind == "widget" and not x.under(lobby))
    # class-specific fields
    card = s.first(cls="CTowerButton", pred=lambda x: x.extra.get("tower_flag"))
    assert card.extra["tower"] == "BananaFarm" and card.extra["icon"] == "banana_farm_icon" and tower_of(card) == "BananaFarm"
    slot = s.first(cls="CTowerButton", pred=lambda x: x.extra.get("empty"))
    assert "tower" not in slot.extra and tower_of(slot) is None
    shop = s.first(cls="CTowerSelectionButtons")
    assert shop.extra["tower"] == "DartlingGun" and shop.extra["tower_flag"] == 0x20000
    camo = s.first(name="Camo")
    assert camo.extra["on"] is True and camo.extra["locked"] is True
    inc = s.first(cls="CIncomeBoostButton")
    assert (inc.extra["cost"], inc.extra["boost"], inc.extra["index"]) == (1000, 70, 2)
    cell = s.first(cls="CBloonButton")
    assert cell.extra["bloon_flag"] == 0x40 and cell.extra["bloon"] == "Black"
    panel = s.screen_widget("CTowerUpgradeScreen_Tablet")
    assert panel.extra["tower_id"] == 9 and panel.extra["tower_flag"] == 0x2000
    cont = s.first(name="Continue")
    assert cont.under(s.popups()[0]) and cont.visible
    # the screen widget's rect = the union of its shown widgets
    pop = s.popups()[0]
    assert pop.rect == U.Rect(106, 72, 300, 240)
    # the same object while nothing new was published; a newer one after
    t = U.UITree.from_buffer(w.buf)
    a = t.snapshot()
    assert t.snapshot() is a
    w.publish([pack_screen(C["CMainMenuScreen"], flags=U.S_DRAWN | U.S_TOP)], [], frame=78)
    b = t.snapshot()
    assert b is not a and b.tick == 78 and b.top_screen() == "CMainMenuScreen" and b.popups() == []


def test_undrawn_screens_and_nested_class_names():
    w = SegWriter(CLASSES)
    w.publish([pack_screen(C["Replays::CReplaySelectScreen"], flags=U.S_TOP, first=0, n=1),
               pack_screen(C["CRuleSetPopup"], flags=0, first=1, n=1)],
              [pack_rec(C["CSprite"], (0, 0, 5, 5)),
               pack_rec(C["CFlashingButton"], (1, 1, 2, 2), screen=1, name="Continue",
                        flags=U.F_VISIBLE | U.F_ENABLED)], top=0)
    s = U.UITree.from_buffer(w.buf).snapshot()
    assert s.top_screen() == "Replays::CReplaySelectScreen"
    assert not s.drawn_known and s.screens == s.all_screens  # nothing reads as drawn: every screen listed
    assert s.popups() == []  # a popup that is not drawn is not up
    assert not s.first(name="Continue").visible


def test_records_cap_flags():
    w = SegWriter(CLASSES)
    w.publish([pack_screen(0, flags=U.S_DRAWN | U.S_TOP, n=1)], [pack_rec(3, (0, 0, 1, 1))],
              flags=U.SLOT_TRUNCATED, dropped=40)
    s = U.UITree.from_buffer(w.buf).snapshot()
    assert s.truncated and s.dropped == 40


def test_layout_mismatch_is_loud():
    w = planted()
    struct.pack_into("<I", w.buf, 28, 160)  # rec_size of another build
    with pytest.raises(ValueError, match="layout mismatch"):
        U.UITree.from_buffer(w.buf).snapshot()
    old = planted()
    old.buf[0:8] = b"BTDBUI02"  # a layout-2 recorder still installed: loud, not "no snapshot yet"
    with pytest.raises(ValueError, match="BTDBUI02"):
        U.UITree.from_buffer(old.buf).snapshot()


def test_cut_counts_and_the_folded_text_in_the_segment():
    title = "Powers do not cost energy"
    glyphs = sum(1 for c in title if c != " ")
    w = SegWriter(CLASSES)
    cut = {"walked": 2400, "button": 0, "text": 0, "sprite": 352, "other": 0, "unwalked": 0, "folded_recs": 1,
           "folded": 1 + 2 * glyphs}
    w.publish([pack_screen(C["CMainMenuScreen"], flags=U.S_DRAWN | U.S_TOP | U.S_CUT, n=2)],
              [pack_rec(C["CSprite"], (0, 0, 512, 384)),
               pack_rec(C["CTextObject"], (100, 70, 90, 20), parent=0, depth=1, text=title, xkind=U.X_EXPLODED_TEXT,
                        xval=(1 + 2 * glyphs) | (glyphs << 32),
                        flags=U.F_VISIBLE | U.F_SHOWN | U.F_ENABLED | U.F_TEXT | U.F_FOLDED | U.F_CHILDREN_CUT)],
              flags=U.SLOT_TRUNCATED, dropped=352, cut=cut)
    s = U.UITree.from_buffer(w.buf).snapshot()
    assert s.cut == cut and s.cut_buttons == 0 and s.truncated and s.truncated_screens == ("CMainMenuScreen",)
    assert s.raw["cut"] == cut
    t = s.first(text="^Powers do not cost energy$")
    assert s.exploded_texts() == [t] and t.extra["exploded"] and t.extra["glyphs"] == glyphs
    assert t.extra["folded"] == 1 + 2 * glyphs and "folded" in U.flag_names(t.extra["flags"])
    d = U.dump_dict(U.UITree.from_buffer(w.buf))
    assert d["snapshot"]["cut"] == cut and d["snapshot"]["exploded_texts"][0]["text"] == title
    text = U.format_dump(d)
    assert "cut: walked 2400" in text and "sprite 352" in text and repr(title) in text
    # a real record keeps the counts (raw.cut) and decodes them again; a layout-2 record has none
    rec = U.record_json(s, session="x")
    assert rec["raw"]["cut"] == cut and U.snapshot_from_record(rec).cut == cut
    old = U.load_record(FIX / "real_main_menu.json")
    assert old.cut == {} and "cut" not in U.record_json(old)["raw"]


def test_ability_button_icon_and_ready():
    """ability-icon: a CAbilityButton record (xkind X_ABILITY) carries the +0x258 icon CSprite's name in extra2, the
    ready flag (+0x270 != 0) in xstate and count | cooldown-icon shown << 32 in xval; its own sprite stays the box."""
    h = (ROOT / "tools" / "trace" / "ui_walk.h").read_text()
    assert int(re.search(r"constexpr uint8_t kXAbility = (\d+);", h).group(1)) == U.X_ABILITY
    classes = CLASSES + ["14CAbilityButton"]
    ab = len(CLASSES)
    w = SegWriter(classes)
    bf = U.F_VISIBLE | U.F_SHOWN | U.F_ENABLED | U.F_BUTTON | U.F_TOUCH
    w.publish([pack_screen(C["CGameScreen"], flags=U.S_DRAWN | U.S_TOP, n=2)],
              [pack_rec(ab, (170, 358, 25, 24), name="Ability", flags=bf, xkind=U.X_ABILITY, xstate=1, xval=2,
                        extra2="moab_assassin_icon", vflags=U.V_SPRITE, sprite="tower_thumbs_box", obj=0x3000),
               pack_rec(ab, (200, 358, 25, 24), name="Ability", flags=bf, xkind=U.X_ABILITY, xstate=0,
                        xval=1 << 32, extra2="ace_icon", vflags=U.V_SPRITE, sprite="tower_thumbs_box", obj=0x3100)])
    s = U.UITree.from_buffer(w.buf).snapshot()
    a, b = s.find(name="^Ability$")
    assert a.extra["icon"] == "moab_assassin_icon" and a.extra["sprite"] == "tower_thumbs_box"
    assert a.extra["ability_ready"] is True and a.extra["ability_count"] == 2 and a.extra["ability_cooling"] is False
    assert b.extra["icon"] == "ace_icon" and b.extra["ability_ready"] is False and b.extra["ability_count"] == 0
    assert b.extra["ability_cooling"] is True


# ======================================================================================================================
# the window mapping
# ======================================================================================================================
G = U.Geometry(input_scale=2.0, input_off_x=0.0, input_off_y=0.0, true_height=768, win_x=100, win_y=80, win_w=1024,
               win_h=796, view_x=0, view_y=0, view_w=1024, view_h=768)


def test_game_to_window_plain():
    assert U.game_to_window(0, 0, G) == (0.0, 28.0)  # the content's top-left, under the 28 pt title bar
    assert U.game_to_window(256, 192, G) == (512.0, 412.0)
    assert U.game_to_window(512, 384, G) == (1024.0, 796.0)
    assert U.game_to_window(1, 1, None) is None
    assert U.game_bounds(G) == (0.0, 0.0, 512.0, 384.0)


@pytest.mark.parametrize("retina", [False, True])
@pytest.mark.parametrize("off", [(0.0, 0.0), (37.5, 12.0)])
def test_mapping_round_trip(retina, off):
    g = U.Geometry(input_scale=1.93, input_off_x=off[0], input_off_y=off[1], true_height=1484, win_x=0, win_y=0,
                   win_w=1089, win_h=770, view_x=3, view_y=5, view_w=1083, view_h=742, backing_scale=2.0,
                   retina_fix=retina)
    for gx, gy in ((0, 0), (16, 256), (368, 214), (511.5, 383.0)):
        wx, wy = U.game_to_window(gx, gy, g)
        back = U.window_to_game(wx, wy, g)
        assert back == pytest.approx((gx, gy), abs=1e-9)


def test_tree_to_window_reads_the_live_geometry():
    w = planted()
    t = U.UITree.from_buffer(w.buf)
    assert t.to_window(256, 192) is None
    w.geometry(G)
    assert t.to_window(256, 192) == (512.0, 412.0)
    w.geometry(G, seq=3)  # the geometry timer is writing: no torn value
    assert t.geometry(retries=2) is None and t.to_window(1, 1) is None
    w.geometry(G, seq=4)
    s = U.UITree.from_buffer(w.buf).snapshot()
    assert s.to_window(0, 0) == (0.0, 28.0)
    off = s.first(cls="CSprite", pred=lambda x: x.rect.x == 600)
    assert off.extra["onscreen"] is False and not off.visible


# ======================================================================================================================
# the trace records
# ======================================================================================================================
def write_trace(path: Path, records: list[tuple[int, bytes]]) -> None:
    from bloonsim.trace import format as F

    hdr = json.dumps({"format": F.FORMAT_NAME, "version": F.VERSION, "records": []}).encode()
    raw = b"".join(struct.pack("<HHI", t, 0, len(p)) + p for t, p in records)
    comp = zlib.compress(raw)
    path.write_bytes(F.MAGIC + struct.pack("<I", len(hdr)) + hdr + F.CHUNK_MAGIC +
                     struct.pack("<II", len(raw), len(comp)) + comp)


def test_trace_records(tmp_path):
    recs = [(U.R_UICLASS, struct.pack("<HH", i, len(c)) + c.encode()) for i, c in enumerate(CLASSES)]
    geom = bytearray(128)
    U.GEOM.pack_into(geom, 0, 2, 9, 2.0, 0.0, 0.0, 768, 0, 0, 1024, 796, 0, 0, 1024, 768, 2.0, 0, 1, 1,
                     U.W_READ | U.W_VISIBLE | U.W_OCC_VISIBLE | U.W_ON_SCREEN, U.OVERLAY_INACTIVE, 1)
    msg = "Session Expired. Your session has expired, please sign in again to keep playing."
    for frame, name in ((10, "Store"), (11, "Settings")):
        scr = pack_screen(C["CMainMenuScreen"], flags=U.S_DRAWN | U.S_TOP, n=3)
        rr = (pack_rec(C["CSprite"], (0, 0, 512, 384)) +
              pack_rec(C["CFlashingButton"], (20, 320, 60, 50), parent=0, depth=1, name=name) +
              pack_rec(C["CTextObject"], (100, 100, 300, 40), parent=0, depth=1, text=msg,
                       flags=U.F_VISIBLE | U.F_SHOWN | U.F_ENABLED | U.F_TEXT | U.F_TEXT_CUT, vflags=U.V_LONG))
        longs = struct.pack("<I", 1) + pack_long(2, msg)
        # layout 3 appends the cut counts (the second record); a layout-2 record ends after the long texts
        trailer = struct.pack("<9I", 8, 3, 0, 0, 0, 0, 0, 1, 5) if frame == 11 else b""
        recs.append((U.R_UI2, U.UI_META.pack(frame, 1000 * frame, 3, 1, 0, 0, 900, 0) + bytes(geom) + scr + rr +
                     longs + trailer))
    recs.insert(3, (99, b"\x00" * 3))  # some other record type between: skipped
    recs.insert(4, (U.R_UI, b"\x00" * 64))  # a layout-1 record: skipped
    p = tmp_path / "m.btrace"
    write_trace(p, recs)
    snaps = list(U.iter_trace_snapshots(p))
    assert [s.tick for s in snaps] == [10, 11]
    assert snaps[0].cut == {} and snaps[1].cut == dict(zip(U.CUT_KEYS, (3, 0, 0, 0, 0, 0, 1, 5)))
    assert snaps[1].first(name="Settings") is not None and snaps[0].top_screen() == "CMainMenuScreen"
    whole = snaps[0].first(cls="CTextObject")
    assert whole.text == msg and whole.extra["text_whole"] and whole.extra["text_len"] == len(msg)
    assert snaps[0].find(text="please sign in again") and snaps[0].texts() == [msg]
    g = snaps[0].geometry
    assert g.on_screen is True and g.minimised is False and g.occluded is False and g.overlay_active is False
    assert g.usable()
    t = U.TraceUITree(p)
    assert len(t) == 2 and t.snapshot().tick == 11
    assert t.at_wall(10500).tick == 10 and t.to_window(0, 0) == (0.0, 28.0)


# ======================================================================================================================
# the walker bench (C++ walker over a planted fake tree) -> its segment parses here
# ======================================================================================================================
@pytest.mark.skipif(shutil.which("xcrun") is None, reason="needs xcrun clang++")
def test_walker_bench_segment(tmp_path):
    exe = tmp_path / "ui_walk_bench"
    src = ROOT / "tools" / "trace" / "tests" / "ui_walk_bench.cpp"
    cc = subprocess.run(["xcrun", "clang++", "-arch", "x86_64", "-std=c++17", "-O2", "-I", str(ROOT / "tools" / "trace"),
                         str(src), "-o", str(exe)], capture_output=True, text=True, timeout=300)
    if cc.returncode != 0:
        pytest.skip(f"cannot build the bench: {cc.stderr[-400:]}")
    seg = tmp_path / "seg.bin"
    rseg = tmp_path / "rtti_seg.bin"
    cseg = tmp_path / "cap_seg.bin"
    run = subprocess.run([str(exe), str(seg), "50", "20", str(rseg), str(cseg)], capture_output=True, text=True,
                         timeout=120)
    out = json.loads(run.stdout.strip().splitlines()[-1])
    assert run.returncode == 0 and out["failures"] == 0, run.stdout + run.stderr
    # ui-walk-fix: real C++ classes of the game's hierarchy, classified from their RTTI (CSpriteButton's CSprite part
    # at +0x108, a CFlashingButton, a virtual / private / repeated base, an unclassifiable child walked uncertain)
    rs = U.UITree.from_file(rseg).snapshot()
    assert rs is not None and out["rtti_widgets"] == 9
    rplay = rs.first(name="^PlayButton$")
    assert rplay is not None and rplay.cls == "CSpriteButton" and rplay.button and rplay.touch
    assert rplay.extra["sprite"] == "main_menu_play" and rplay.rect == U.Rect(206, 180, 100, 40)
    assert not rplay.extra["flags"] & U.F_UNCERTAIN
    assert rs.first(name="^QuickPlay$").cls == "CFlashingButton"
    assert rs.first(text="^BLOONS TD BATTLES$").cls == "CTextObject"
    odd = [w for w in rs.widgets if w.kind == "widget" and w.extra["flags"] & U.F_UNCERTAIN]
    assert len(odd) == 1 and odd[0].rect == U.Rect(85, 85, 10, 10)
    d = U.dump_dict(U.UITree.from_file(rseg))
    assert d["snapshot"]["per_class"]["CSpriteButton"] == {"records": 1, "name": 1, "text": 0, "sprite": 1, "bad": 0,
                                                           "uncertain": 0}
    assert [b["name"] for b in d["snapshot"]["top_buttons"]] == ["PlayButton", "QuickPlay"]
    assert "PlayButton" in U.format_dump(d)
    assert out["p95_us"] < 1000.0 and out["cap_p95_us"] < 1000.0  # well under 1 ms a frame, also at the record cap
    assert out["cap_widgets"] == U.MAX_RECS and out["cap_dropped"] > 0
    # ui-walk-text: 3000 sprites + a 40-glyph exploded text under the bottom screen: only sprites cut, the text one
    # widget with its whole string, the button walked after the sprites kept with its label and sprite
    assert (out["cap_cut_button"], out["cap_cut_text"], out["cap_cut_other"]) == (0, 0, 0)
    assert out["cap_cut_sprite"] == out["cap_dropped"] and out["cap_walked"] == out["cap_widgets"] + out["cap_dropped"]
    assert (out["folded_recs"], out["folded"]) == (1, 81)
    cs = U.UITree.from_file(cseg).snapshot()
    assert cs.truncated and cs.truncated_screens == ("CMainMenuScreen",) and cs.cut_buttons == 0
    assert cs.cut["sprite"] == out["cap_dropped"] and cs.cut["folded"] == 81
    ex = cs.exploded_texts()
    assert len(ex) == 1 and ex[0].text == "Powers do not cost energy in Yellow Stadium room"
    assert ex[0].extra["glyphs"] == 40 and ex[0].extra["folded"] == 81 and ex[0].extra["text_whole"]
    assert ex[0].children == [] and not cs.find(cls="CPoppingObject") and cs.find(text="^Yellow Stadium$") == []
    late = cs.first(name="^LateButton$")
    assert late is not None and late.extra["sprite"] == "blue_close_icon"
    assert [cs.widgets[c].text for c in late.children] == ["Entry Cost"]
    assert cs.first(name="^PlayButton$") is not None and cs.first(text="opponent has disconnected") is not None
    s = U.UITree.from_file(seg).snapshot()
    assert s is not None and len([w for w in s.widgets if w.kind == "widget"]) == out["widgets"]
    assert s.top_screen() == "CAlertScreen"
    assert s.all_screens == ("CMainMenuScreen", "CLobbyScreen", "CRuleSetPopup", "CTowerUpgradeScreen_Tablet",
                             "CTowerPlacementScreen", "CAlertScreen")
    assert [p.cls for p in s.popups()] == ["CAlertScreen"]  # the rules popup is not drawn
    play = s.first(name="^PlayButton$")
    assert play.rect == U.Rect(412, 560, 200, 80) and play.visible and play.touch
    assert not s.first(name="^CloseButton$").visible and not s.first(name="ReadyButton").visible
    assert s.first(cls="CTowerButton", pred=lambda w: w.extra["tower_flag"]).extra["tower"] == "BananaFarm"
    assert s.first(cls="CTowerSelectionButtons").extra["tower"] == "DartlingGun"
    assert s.first(name="^Camo$").extra["on"] is True
    assert s.first(name="^Power$").extra["power_flag"] == 77
    assert s.screen_widget("CTowerUpgradeScreen_Tablet").extra["tower_id"] == 7
    lb = s.first(name="^AVeryLong")
    assert len(lb.name) == 47 and lb.extra["flags"] & U.F_NAME_CUT
    # ui-tree-2: sprites, greyed / locked / unavailable, the ghost, the lobby stage, the alert's whole text, order
    assert play.extra["sprite"] == "play_button" and play.extra["rgba"] == (255, 255, 255, 255) and not play.grey
    assert lb.extra["sprite"] == "upgrade_box_grey" and lb.extra["upgrade_state"] == "locked" and lb.grey
    assert lb.extra["rgba"] == (0x80, 0x80, 0x80, 0xFF)
    shop = s.first(cls="CTowerSelectionButtons")
    assert shop.extra["available"] is False and shop.extra["availability"] == 1 and shop.grey
    slot = s.first(cls="CTowerButton", pred=lambda w: w.extra.get("empty"))
    assert slot.extra["disabled"] and not slot.enabled and slot.grey
    cell = s.first(cls="CBloonButton")
    assert cell.extra["locked"] is True and cell.grey and cell.extra["sprite"] == "bloon_set_bg"
    assert s.placement_valid is False
    pl = s.placement()
    assert pl.extra["ghost_tower_id"] == 11 and pl.extra["ghost_pos"] == (123.0, 77.0)
    assert pl.extra["placement_rgba"] == U.RGBA_PLACE_BAD
    assert s.lobby_stage() == "CLobbyModule_TowerSelect"
    lob = s.screen_widget("CLobbyScreen")
    assert (lob.extra["lobby_phase"], lob.extra["lobby_state"], lob.extra["lobby_next"]) == (2, 5, -1)
    cd = s.first(text="^0:15$")
    assert cd is not None and cd.under(lob) and cd.screen == "CLobbyScreen"
    alert = s.popups()[0]
    msg = s.first(text="opponent has disconnected")
    assert msg.under(alert) and msg.extra["text_whole"] and msg.text.endswith("well played!") and len(msg.text) > 47
    assert alert.extra["popup"] and alert.extra["walk_order"] == 0 and alert.extra["z"] == -10.0
    assert s.truncated is False and s.truncated_screens == ()
    # the alert (z -10, the manager's last child) is drawn last: it covers the play button below it (a modal)
    assert s.covered_by(play) is alert and s.screen_rank(msg) == max(s._srank.values())


# ======================================================================================================================
# ui-tree-2: placement ghost, lobby stage, greyed states, z order / hit test, truncation, window state
# ======================================================================================================================
BTN = U.F_VISIBLE | U.F_SHOWN | U.F_ENABLED | U.F_BUTTON | U.F_TOUCH


def _one(screens: list[bytes], recs: list[bytes] = (), **kw) -> U.Snapshot:
    w = SegWriter(CLASSES)
    w.publish(screens, list(recs), **kw)
    return U.UITree.from_buffer(w.buf).snapshot()


@pytest.mark.parametrize("xstate, rgba, want", [(U.PLACE_OK, U.RGBA_PLACE_OK, True),
                                                 (U.PLACE_BAD, U.RGBA_PLACE_BAD, False),
                                                 (U.PLACE_UNKNOWN, U.RGBA_NEVER_MOVED, None)])
def test_placement_validity(xstate, rgba, want):
    s = _one([pack_screen(C["CGameScreen"], first=0, n=0),
              pack_screen(C["CTowerPlacementScreen"], parent=0, depth=1, z=-1.0, xkind=U.X_PLACEMENT, xstate=xstate,
                          xaux=rgba, xid=12, xval=0x4, xf=(140.0, 200.0), flags=U.S_DRAWN | U.S_TOP)])
    assert s.placement_valid is want
    p = s.placement()
    assert p.extra["placement_rgba"] == rgba and p.extra["ghost_pos"] == (140.0, 200.0)
    assert p.extra["ghost_tower_id"] == 12 and p.extra["ghost_tower_flag"] == 4
    assert _one([pack_screen(C["CGameScreen"], flags=U.S_DRAWN | U.S_TOP)]).placement_valid is None  # no ghost


def test_lobby_stage():
    s = _one([pack_screen(C["CMainMenuScreen"]),
              pack_screen(C["CLobbyScreen"], parent=0, depth=1, xkind=U.X_LOBBY, xval=C["CLobbyModule_Loadout"] + 1,
                          xid=6, xstate=2, xaux=0xFFFFFFFF, flags=U.S_DRAWN | U.S_TOP)])
    assert s.lobby_stage() == "CLobbyModule_Loadout"
    lob = s.screen_widget("CLobbyScreen")
    assert (lob.extra["lobby_state"], lob.extra["lobby_phase"], lob.extra["lobby_next"]) == (6, 2, -1)
    s = _one([pack_screen(C["CLobbyScreen"], xkind=U.X_LOBBY, xval=0, flags=U.S_DRAWN | U.S_TOP)])
    assert s.lobby_stage() is None
    assert _one([pack_screen(C["CMainMenuScreen"], flags=U.S_DRAWN | U.S_TOP)]).lobby_stage() is None


def test_grey_states():
    spr = U.V_SPRITE | U.V_COLOUR
    recs = [pack_rec(C["CSprite"], (0, 0, 512, 384)),
            pack_rec(C["CSpriteButton"], (10, 10, 40, 20), parent=0, depth=1, flags=BTN & ~U.F_ENABLED, name="Off"),
            pack_rec(C["CSpriteButton"], (60, 10, 40, 20), parent=0, depth=1, flags=BTN, name="First",
                     vflags=spr, sprite="upgrade_box_red", colour=0xFFFFFFFF),
            pack_rec(C["CSpriteButton"], (110, 10, 40, 20), parent=0, depth=1, flags=BTN, name="Second",
                     vflags=spr, sprite="upgrade_box_grey", colour=0xFFFFFFFF),
            pack_rec(C["CSpriteButton"], (160, 10, 40, 20), parent=0, depth=1, flags=BTN, name="Ready",
                     vflags=spr, sprite="ready_button_disabled", colour=0xFF808080),
            pack_rec(C["CSprite"], (210, 10, 40, 20), parent=0, depth=1, vflags=spr, sprite="grey_panel_bg",
                     colour=0xFFFFFFFF),
            pack_rec(C["CTowerSelectionButtons"], (260, 10, 30, 30), parent=0, depth=1, extra="SuperMonkey",
                     xval=0x8, xkind=U.X_SHOP_CARD, xstate=1),
            pack_rec(C["CTowerSelectionButtons"], (300, 10, 30, 30), parent=0, depth=1, extra="DartMonkey",
                     xval=0x1, xkind=U.X_SHOP_CARD, xstate=0),
            pack_rec(C["CBloonButton"], (340, 10, 30, 30), parent=0, depth=1, flags=BTN, name="BloonSet", xval=0x40,
                     xkind=U.X_BLOON_BUTTON, xstate=1),
            pack_rec(C["CTowerButton"], (380, 10, 30, 30), parent=0, depth=1, flags=U.F_VISIBLE | U.F_SHOWN,
                     extra2="bonus_tower_question_mark", xkind=U.X_TOWER_BUTTON, xstate=1)]
    s = _one([pack_screen(C["CGameScreen"], n=len(recs), flags=U.S_DRAWN | U.S_TOP)], recs)
    g = {w.name or w.extra.get("tower") or w.cls: w for w in s.widgets if w.kind == "widget"}
    assert g["Off"].grey and not g["Off"].enabled
    assert g["First"].extra["upgrade_state"] == "unaffordable" and not g["First"].grey  # red = short of cash
    assert g["Second"].extra["upgrade_state"] == "locked" and g["Second"].grey
    assert g["Ready"].grey and g["Ready"].extra["rgba"] == (0x80, 0x80, 0x80, 0xFF)
    deco = s.first(pred=lambda w: w.extra.get("sprite") == "grey_panel_bg")
    assert not deco.grey  # a decoration's texture name does not grey it (not a touch target)
    assert g["SuperMonkey"].grey and g["SuperMonkey"].extra["available"] is False
    assert not g["DartMonkey"].grey and g["DartMonkey"].extra["available"] is True
    assert g["BloonSet"].extra["locked"] and g["BloonSet"].grey
    assert g["CTowerButton"].extra["disabled"] and g["CTowerButton"].grey


@pytest.mark.parametrize("sprite,grey", [
    ("upgrade_box_red_greyscale", False), ("upgrade_box_greyscale", False), ("upgrade_box_red", False),
    ("dart_monkey_icon", False), ("upgrade_path_green_cell", False), ("unlock_button", False),
    ("dart_monkey_icon_greyed", True), ("round_button_greyed", True), ("upgrade_box_grey", True),
    ("ready_button_disabled", True), ("button_tab_right_disabled", True), ("edit_deck_button_locked_mid", True),
    ("bloon_padlock", True), ("tab_inactive", True), ("Ready_Icon_Greyed2", True)])
def test_grey_sprite_matches_whole_greyed_variant_tokens_never_greyscale(sprite, grey):
    assert U.grey_sprite(sprite) is grey


def test_the_tablet_upgrade_buttons_greyscale_texture_is_not_grey():
    """bench_ui_3 row 3: FirstUpgrade (CSpriteButton, enabled) on its own texture upgrade_box_red_greyscale was marked
    grey by the old substring rule; the greyed variants still are."""
    spr = U.V_SPRITE | U.V_COLOUR
    recs = [pack_rec(C["CSprite"], (0, 0, 512, 384)),
            pack_rec(C["CSpriteButton"], (60, 10, 40, 20), parent=0, depth=1, flags=BTN, name="FirstUpgrade",
                     vflags=spr, sprite="upgrade_box_red_greyscale", colour=0xFFFFFFFF),
            pack_rec(C["CSpriteButton"], (110, 10, 40, 20), parent=0, depth=1, flags=BTN, name="Card",
                     vflags=spr, sprite="dart_monkey_icon_greyed", colour=0xFFFFFFFF),
            pack_rec(C["CSpriteButton"], (160, 10, 40, 20), parent=0, depth=1, flags=BTN, name="Box",
                     vflags=spr, sprite="upgrade_box_grey", colour=0xFFFFFFFF)]
    s = _one([pack_screen(C["CGameScreen"], n=len(recs), flags=U.S_DRAWN | U.S_TOP)], recs)
    g = {w.name: w for w in s.widgets if w.kind == "widget" and w.name}
    assert g["FirstUpgrade"].enabled and g["FirstUpgrade"].grey is False
    assert g["FirstUpgrade"].extra["grey"] is False and "upgrade_state" not in g["FirstUpgrade"].extra
    assert g["Card"].grey is True and g["Box"].grey is True


def test_draw_order_and_hit_test():
    # game (z 0) -> [behind (z 0.5: drawn before the game), panel (z -1: over the game)]; an alert popup on top
    screens = [pack_screen(C["CGameScreen"], first=0, n=2, z=0.0),
               pack_screen(C["CSprite"], parent=0, depth=1, first=2, n=1, z=0.5, name="Behind"),
               pack_screen(C["CTowerUpgradeScreen_Tablet"], parent=0, depth=1, first=3, n=2, z=-1.0),
               pack_screen(C["CAlertScreen"], first=5, n=2, z=-10.0, flags=U.S_DRAWN | U.S_TOP | U.S_POPUP)]
    recs = [pack_rec(C["CSprite"], (0, 0, 512, 384)),
            pack_rec(C["CSpriteButton"], (100, 100, 50, 50), parent=0, depth=1, flags=BTN, name="Field"),
            pack_rec(C["CSpriteButton"], (300, 100, 40, 40), screen=1, flags=BTN, name="Under"),
            pack_rec(C["CSprite"], (80, 80, 100, 100), screen=2),
            pack_rec(C["CSpriteButton"], (110, 130, 40, 20), parent=3, depth=1, screen=2, flags=BTN, name="Sell"),
            pack_rec(C["CSprite"], (106, 92, 300, 200), screen=3),
            pack_rec(C["CSpriteButton"], (206, 230, 100, 40), parent=5, depth=1, screen=3, flags=BTN, name="OK")]
    s = _one(screens, recs, top=3)
    names = [w.name or w.cls for w in s.draw_order()]
    assert names == ["Under", "CSprite", "Field", "CSprite", "Sell", "CSprite", "OK"]
    assert s.top_at(320, 120).name == "Under"  # the only touch target there (the game's sprite is not one)
    assert s.top_at(320, 120, touch_only=False).cls == "CSprite" and s.top_at(320, 120, touch_only=False).screen \
        == "CAlertScreen"
    assert s.top_at(125, 140).name == "Sell" and s.top_at(256, 250).name == "OK" and s.top_at(5, 5) is None
    field, ok = s.first(name="^Field$"), s.first(name="^OK$")
    assert s.covered_by(field).cls == "CAlertScreen"  # a drawn popup above: modal
    assert s.covered_by(ok) is None
    assert s.screen_rank(ok) > s.screen_rank(field) > s.screen_rank(s.first(name="^Under$"))
    # the same without the popup: the panel's Sell button covers a point of the field button, its centre is free
    s = _one(screens[:3], recs[:5], top=0)
    field = s.first(name="^Field$")
    assert s.covered_by(field) is None and s.covered_by(field, at=(125, 140)).name == "Sell"
    assert not s.covered(s.first(name="^Sell$"))


def test_rtti_popup_flag_and_truncated_screens():
    s = _one([pack_screen(C["CMainMenuScreen"], flags=U.S_DRAWN | U.S_CUT, n=1),
              pack_screen(C["CSomeNewPopupXyz"], flags=U.S_DRAWN | U.S_TOP | U.S_POPUP, first=1, n=1)],
             [pack_rec(C["CSprite"], (0, 0, 10, 10)), pack_rec(C["CSprite"], (0, 0, 10, 10), screen=1)],
             flags=U.SLOT_TRUNCATED, dropped=5)
    assert "CSomeNewPopupXyz" not in U.POPUP_CLASSES and [p.cls for p in s.popups()] == ["CSomeNewPopupXyz"]
    assert s.truncated and s.truncated_screens == ("CMainMenuScreen",)


def test_long_texts_in_the_segment():
    msg = "Try Again! We could not reach the Ninja Kiwi servers. Check your connection and try again."
    s = _one([pack_screen(C["CAlertScreen"], n=1, flags=U.S_DRAWN | U.S_TOP | U.S_POPUP)],
             [pack_rec(C["CTextObject"], (10, 10, 200, 40), text=msg, vflags=U.V_LONG,
                       flags=U.F_VISIBLE | U.F_SHOWN | U.F_ENABLED | U.F_TEXT | U.F_TEXT_CUT)],
             longs=[pack_long(0, msg)])
    t = s.first(cls="CTextObject")
    assert t.text == msg and t.extra["text_whole"] and s.find(text="Try Again!") == [t]


def test_window_state_bits():
    base = dict(input_scale=2.0, input_off_x=0.0, input_off_y=0.0, true_height=768, win_x=0, win_y=0, win_w=1024,
                win_h=796, view_x=0, view_y=0, view_w=1024, view_h=768)
    ok = (U.W_READ | U.W_VISIBLE | U.W_OCC_VISIBLE | U.W_ON_SCREEN | U.W_FULLY_ON_SCREEN | U.W_KEY | U.W_APP_ACTIVE
          | U.W_MAIN | U.W_ACTIVE_SPACE)
    g = U.Geometry(**base, win_state=ok)
    assert g.usable() and g.minimised is False and g.occluded is False and g.on_screen and g.key_window
    assert g.overlay_active is None and g.window_notes() == [] and g.unusable_reason() is None
    # ui-no-focus-hold: the window state is informational; input goes through the in-process ring (no focus needed)
    mini = U.Geometry(**base, win_state=ok | U.W_MINIATURIZED)
    assert mini.usable() and "minimised" in mini.window_notes()
    occ = U.Geometry(**base, win_state=ok & ~U.W_OCC_VISIBLE)  # covered / another Space
    assert occ.usable() and occ.window_notes() == ["occluded"]
    off = U.Geometry(**base, win_state=ok & ~(U.W_ON_SCREEN | U.W_FULLY_ON_SCREEN))
    assert off.usable() and off.window_notes() == ["off screen"]
    assert U.Geometry(**base, win_state=ok, overlay=U.OVERLAY_ACTIVE).usable()  # the Steam overlay is open
    # bench_ui_1's state: occluded, not key / main, app inactive, on screen, on the active Space
    bench = U.Geometry(**base, win_state=U.W_READ | U.W_VISIBLE | U.W_ON_SCREEN | U.W_ACTIVE_SPACE)
    assert bench.usable() and bench.window_notes() == ["occluded", "not key", "not main", "app inactive"]
    unk = U.Geometry(**base)  # bits not read: unknown, not a refusal
    assert unk.minimised is None and unk.occluded is None and unk.usable() and unk.window_notes() == []
    # only an unknown mapping refuses, with its reason
    assert U.Geometry(**dict(base, input_scale=0.0), win_state=ok).unusable_reason().startswith("no input mapping")
    assert U.Geometry(**base, valid=False).unusable_reason() == "geometry not valid"
    nofr = U.Geometry(**dict(base, win_w=0.0, win_h=0.0), win_state=ok)
    assert not nofr.usable() and nofr.unusable_reason() == "no window frame"
    w = SegWriter(CLASSES)
    w.publish([pack_screen(C["CMainMenuScreen"], flags=U.S_DRAWN | U.S_TOP)], [])
    w.geometry(U.Geometry(**base, win_state=ok | U.W_MINIATURIZED, overlay=U.OVERLAY_INACTIVE, overlay_events=3))
    s = U.UITree.from_buffer(w.buf).snapshot()
    st = s.window_state()
    assert st["minimised"] is True and st["overlay"] is False and st["on_screen"] is True
    assert s.geometry.overlay_events == 3


def test_placement_popup_fixture():
    t = U.FakeUITree.load(FIX / "ui_placement_popup.json")
    assert t.synthetic and "SYNTHETIC" in t.notes and len(t.snapshots) == 3
    s0, s1, s2 = t.snapshots
    assert s0.placement_valid is True and s1.placement_valid is False and s2.placement_valid is None
    card = s0.first(cls="CTowerSelectionButtons", pred=lambda w: w.extra.get("tower") == "DartlingGun")
    assert s0.top_at(*card.centre) is card and s0.covered_by(card) is None
    assert s0.first(pred=lambda w: w.extra.get("tower") == "SuperMonkey").grey
    card1 = s1.first(cls="CTowerSelectionButtons")
    assert s1.covered_by(card1).cls == "CAlertScreen"  # the alert is modal over the HUD
    assert [p.cls for p in s1.popups()] == ["CAlertScreen"]
    ok = s1.first(name="^OK$")
    assert s1.top_at(*ok.centre) is ok and s1.covered_by(ok) is None
    assert s1.top_at(65, 310).name == "FirstUpgrade"  # the tower panel covers that field point
    assert s1.first(name="^SecondUpgrade$").grey and not s1.first(name="^FirstUpgrade$").grey
    assert s1.first(text="opponent has disconnected").text.endswith("well played!")
    assert "$1,250" in s1.texts(under=s1.screen_widget("CTowerUpgradeScreen_Tablet"))
    assert s2.lobby_stage() == "CLobbyModule_Loadout" and s2.first(name="^Ready$").grey
    assert s2.first(text=r"^0:12$").under(s2.screen_widget("CLobbyScreen"))
    assert s0.geometry.on_screen and s0.geometry.usable()


# ======================================================================================================================
# fixtures
# ======================================================================================================================
@pytest.mark.parametrize("name", UI_FIXTURES)
def test_fixtures_load(name):
    t = U.FakeUITree.load(FIX / f"{name}.json")
    assert t.synthetic and "SYNTHETIC" in t.notes
    assert t.snapshots and all(s.top_screen() for s in t.snapshots)
    for s in t.snapshots:
        for w in s.widgets:
            if w.parent is not None:
                assert w.path[:len(s.widgets[w.parent].path)] == s.widgets[w.parent].path
    assert t.to_window(0, 0) == (0.0, 28.0)


ROLES = {"ui_main_menu": ["menu", "popup_news"], "ui_room_select": ["room_select"], "ui_lobby_picker": ["lobby"],
         "ui_hud_left": ["game"], "ui_hud_right": ["game"], "ui_tower_panel": ["game"],
         "ui_send_panel": ["game", "game"], "ui_end_screen": ["end"], "ui_rules_popup": ["popup_rules"]}


@pytest.mark.parametrize("name", UI_FIXTURES)
def test_fixtures_classify(name):
    cat = Catalogue.load()  # the spec (the starter alone is classification of the logged core only)
    t = U.FakeUITree.load(FIX / f"{name}.json")
    assert [cat.classify(s).role for s in t.snapshots] == ROLES[name]


def test_lobby_fixture_cards():
    s = U.FakeUITree.load(FIX / "ui_lobby_picker.json").snapshot()
    lobby = s.screen_widget("CLobbyScreen")
    cards = [w for w in s.find(cls="CTowerButton") if w.under(lobby)]
    picker = [w for w in cards if w.children and s.widgets[w.children[0]].name == "Tower"]
    assert len(picker) == 10 and sum(w.visible for w in picker) == 8  # two scrolled out of the view
    assert {tower_of(w) for w in picker if w.visible} >= {"BananaFarm", "MonkeyApprentice"}
    slots = [w for w in cards if s.widgets[w.children[0]].name == "TowerLoadout"]
    assert [tower_of(w) for w in slots] == ["BananaFarm", "MonkeyApprentice", None, None]
    cat = Catalogue.load()  # the widget keys are derived rows of the spec
    ws = cat.scope(s, "CLobbyScreen")
    ready, _ = cat.find(ws, cat.locs("ready"))
    assert ready is not None and (ready.name == "Ready" or ready.text == "READY!")
    quit_, _ = cat.find(ws, cat.locs("quit_flag"))
    assert quit_ is not None


def test_hud_fixture_enactor_names():
    from bloonsim.live.enact_ui import UINames

    nm = UINames()
    s = U.FakeUITree.load(FIX / "ui_hud_right.json").snapshot()
    shop = s.screen_widget(nm.shop_screen)
    cards = [w for w in s.subtree(shop) if w.extra.get("tower")]
    assert [w.extra["tower"] for w in cards] == ["MonkeyApprentice", "BananaFarm", "Bloonchipper", "MortarTower"]
    send = s.screen_widget(nm.send_screen)
    names = {w.name for w in s.subtree(send)}
    assert set(nm.next_page) <= names and set(nm.prev_page) <= names and "Camo" in names and "Regen" in names
    assert s.first(name="^Camo$").extra["on"] is False
    rules = U.FakeUITree.load(FIX / "ui_rules_popup.json").snapshot()
    pop = rules.popups()[0]
    assert pop.cls == nm.rules_popup
    close = [w for w in rules.subtree(pop) if w.name in nm.close]
    assert [w.name for w in close] == ["Continue"]
    panel = U.FakeUITree.load(FIX / "ui_tower_panel.json").snapshot().screen_widget("CTowerUpgradeScreen_Tablet")
    assert panel.extra["tower_id"] == 3 and re.search(nm.panel_classes, panel.cls)


def test_a3_flat_fixture_loads():
    s = U.FakeUITree.load(FIX / "hud_right.json").snapshot()
    assert s.first(cls="CBloonSpawningScreen_Tablet") is not None
    assert s.first(name="^Camo$").under(s.first(cls="CBloonSpawningScreen_Tablet"))


# ======================================================================================================================
# the static inventory
# ======================================================================================================================
def _index() -> dict:
    return json.loads(INDEX.read_text(encoding="utf-8"))


def test_index_shape():
    d = _index()
    assert len(d["screen_definitions"]) == 5  # the whole ScreenDefinitions folder
    assert {"ScreenDefinitions/IncomeBoostButtons.json",
            "ScreenDefinitions/BloonSpawningScreen/BloonSets.json"} <= set(d["screen_definitions"])
    inc = d["screen_definitions"]["ScreenDefinitions/IncomeBoostButtons.json"]["widgets"]
    assert [(w["data"]["Cost"], w["data"]["Boost"]) for w in inc] == list(U.INCOME_BOOSTS)
    icons = d["screen_definitions"]["ScreenDefinitions/TowerSelectionScreen/TowerIcons.json"]["widgets"]
    assert {w["name"]: w["data"] for w in icons if not w["name"].startswith("TrackPower")} == U.TOWER_ICONS
    sc = d["screens"]
    assert len(sc) > 100 and "CBaseScreen" in sc
    names = {w["name"] for w in sc["CBloonSpawningScreen_Tablet"]["widgets"]}
    assert {"BloonSet", "PrevPage", "NextPage", "Camo", "Regen"} <= names
    assert {"Continue", "DontShowCheck"} <= {w["name"] for w in sc["CRuleSetPopup"]["widgets"]}
    assert {"Ready", "Quit"} <= {w["name"] for w in d["components"]["CLobbyModule_Loadout"]}


def test_popup_classes_are_the_rtti_popups():
    sc = _index()["screens"]

    def derives(c: str, seen: tuple = ()) -> bool:
        return c == "CPopupScreenBase" or any(derives(b, seen + (c,)) for b in sc.get(c, {}).get("bases", [])
                                              if b not in seen)
    assert U.POPUP_CLASSES == {c for c in sc if c != "CPopupScreenBase" and derives(c)}


def test_index_covers_the_screens_seen_live():
    d = _index()
    logs = glob.glob(str(ROOT / "game_data" / "live_sessions" / "*" / "nav" / "nav.jsonl"))
    if not logs:
        logs = glob.glob(str(ROOT.parents[1] / "game_data" / "live_sessions" / "*" / "nav" / "nav.jsonl"))
    if not logs:
        pytest.skip("no session nav logs in this checkout")
    seen: set[str] = set()
    for p in logs:
        for line in open(p, encoding="utf-8", errors="replace"):
            for m in re.finditer(r'"classes": \[([^\]]*)\]', line):
                seen.update(re.findall(r'"([^"]+)"', m.group(1)))
    assert seen, "the nav logs list screen classes"
    missing = sorted(c for c in seen if c not in d["screens"])
    assert missing == sorted(set(d["missing"]) & seen), f"seen live, not in the index: {missing}"
    assert set(d["seen"]) >= seen


# ======================================================================================================================
# ui-walk-fix: the dump CLI, the geometry method, the uncertain flag
# ======================================================================================================================
def test_dump_cli_on_a_saved_segment(tmp_path, capsys):
    w = planted()
    w.geometry(U.FakeUITree.DEFAULT_GEOMETRY)
    seg = tmp_path / "seg.bin"
    seg.write_bytes(bytes(w.buf))
    out = tmp_path / "dump.json"
    assert U.main(["dump", "--file", str(seg), "--json", str(out)]) == 0
    text = capsys.readouterr().out
    assert "geometry (ivars): inputScale 2.0000" in text and "per class" in text and "Continue" in text
    d = json.loads(out.read_text(encoding="utf-8"))
    s = d["snapshot"]
    assert s["top"] == "CRuleSetPopup" and s["n_widgets"] == 17
    assert s["per_class"]["CFlashingButton"]["records"] == 4 and s["per_class"]["CFlashingButton"]["name"] == 3
    assert [b["name"] for b in s["top_buttons"]] == ["Continue"]
    assert s["top_buttons"][0]["window"] is not None  # mapped with the segment's geometry
    assert d["classes"][:2] == ["CMainMenuScreen", "CLobbyScreen"]


def test_geometry_method_frames_only_has_no_mapping():
    w = SegWriter(CLASSES)
    g = U.FakeUITree.DEFAULT_GEOMETRY
    U.GEOM.pack_into(w.buf, U.GEOM_OFF, 2, 0, 0.0, 0.0, 0.0, 0, g.win_x, g.win_y, g.win_w, g.win_h, g.view_x,
                     g.view_y, g.view_w, g.view_h, 2.0, 0, 7, U.GEOM_FRAMES, U.W_READ, 0, 0)
    t = U.UITree.from_buffer(w.buf)
    geo = t.geometry()
    assert geo is not None and geo.method == U.GEOM_FRAMES and geo.method_name == "frames only"
    assert geo.win_w == g.win_w and t.to_window(10, 10) is None and not geo.usable()
    w.geometry(g)  # valid = 1: the ivars
    assert t.geometry().method == U.GEOM_IVARS and t.to_window(10, 10) is not None


def test_uncertain_flag_named_in_the_dump():
    w = SegWriter(CLASSES)
    w.publish([pack_screen(C["CMainMenuScreen"], first=0, n=2, flags=U.S_DRAWN | U.S_TOP)],
              [pack_rec(C["CSprite"], (0, 0, 10, 10)),
               pack_rec(U.NO_CLASS, (5, 5, 1, 1), parent=0, depth=1,
                        flags=U.F_VISIBLE | U.F_SHOWN | U.F_ENABLED | U.F_UNCERTAIN)])
    d = U.dump_dict(U.UITree.from_buffer(w.buf))
    unc = [x for x in d["snapshot"]["widgets"] if "uncertain" in x["flag_names"]]
    assert len(unc) == 1 and unc[0]["cls"] == "?class65535"
    assert d["snapshot"]["per_class"]["?class65535"]["uncertain"] == 1
