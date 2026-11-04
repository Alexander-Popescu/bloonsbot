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
from bloonsim.live.screens import STARTER, Catalogue, tower_of

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "live" / "fixtures" / "ui"
INDEX = FIX / "screen_definitions_index.json"
UI_FIXTURES = ("ui_main_menu", "ui_room_select", "ui_lobby_picker", "ui_hud_left", "ui_hud_right", "ui_tower_panel",
               "ui_send_panel", "ui_end_screen", "ui_rules_popup")


# ======================================================================================================================
# a Python writer of the segment (mirror of ui_walk.h's Walker::publish) for planted buffers
# ======================================================================================================================
def pack_screen(cls: int, *, depth: int = 0, flags: int = U.S_DRAWN, parent: int = U.NO_PARENT, name: str = "",
                first: int = 0, n: int = 0, xval: int = 0, xid: int = 0, xkind: int = 0, ptr: int = 0x1000) -> bytes:
    return U.SCREEN.pack(ptr, cls, depth, flags, 2, 0, 1.0, first, n, 1, parent, name.encode()[:31], xval, xid, xkind)


def pack_rec(cls: int, rect: tuple[float, float, float, float], *, parent: int = U.NO_PARENT, depth: int = 0,
             screen: int = 0, flags: int = U.F_VISIBLE | U.F_SHOWN | U.F_ENABLED, name: str = "", text: str = "",
             extra: str = "", extra2: str = "", xval: int = 0, xkind: int = 0, obj: int = 0x2000) -> bytes:
    x, y, w, h = rect
    return U.REC.pack(parent, depth, screen, cls, flags, x, y, w, h, x, y, obj, 0, 0, 0, 0, 0, 0, 1, w, h, 1.0, 1.0,
                      name.encode()[:47], text.encode()[:47], extra.encode()[:31], extra2.encode()[:31], xval, xkind)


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
                         g.backing_scale, int(g.retina_fix), g.window_number, 1, 0, 0)

    def publish(self, screens: list[bytes], recs: list[bytes], *, frame: int = 1, top: int = 0, flags: int = 0,
                dropped: int = 0, torn: bool = False) -> None:
        k = self.k
        base = U.SLOTS_OFF + (k % U.N_SLOTS) * U.SLOT_BYTES
        U.SLOT_HDR.pack_into(self.buf, base, 2 * k + 1, frame, 123, len(recs), len(screens), flags, 5000, 1, top,
                             dropped, 0, 0)
        for i, s in enumerate(screens):
            o = base + U.SCREENS_OFF + i * U.SCREEN.size
            self.buf[o:o + U.SCREEN.size] = s
        for i, r in enumerate(recs):
            o = base + U.RECS_OFF + i * U.REC.size
            self.buf[o:o + U.REC.size] = r
        if not torn:
            struct.pack_into("<Q", self.buf, base, 2 * k + 2)
        self.k = k + 1
        struct.pack_into("<Q", self.buf, 48, self.k)


CLASSES = ["15CMainMenuScreen", "12CLobbyScreen", "13CRuleSetPopup", "7CSprite", "15CFlashingButton",
           "11CTextObject", "12CTowerButton", "22CTowerSelectionButtons", "13CToggleButton", "18CIncomeBoostButton",
           "12CPowerButton", "26CTowerUpgradeScreen_Tablet", "12CBloonButton", "N7Replays19CReplaySelectScreenE"]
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
    assert "sizeof(UiRec) == 240" in h and "sizeof(UiScreen) == 80" in h and "sizeof(UiSlotHdr) == 64" in h
    assert "sizeof(UiGeom) == 128" in h and "sizeof(UiSegHdr) == 256" in h
    assert U.REC.size == 240 and U.SCREEN.size == 80 and U.SLOT_HDR.size == 64 and U.GEOM.size == 128
    assert U.SLOT_BYTES == 126976 and U.SEG_BYTES == 1052672
    for name, val in (("kMaxRecs", U.MAX_RECS), ("kMaxScreens", U.MAX_SCREENS), ("kMaxClasses", U.MAX_CLASSES),
                      ("kStrLen", U.STR_LEN), ("kExtraLen", U.EXTRA_LEN), ("kClassLen", U.CLASS_LEN),
                      ("kSlots", U.N_SLOTS)):
        m = re.search(rf"constexpr uint32_t {name} = (\d+);", h)
        assert m and int(m.group(1)) == val, name
    rc = (ROOT / "tools" / "trace" / "recorder.cpp").read_text(encoding="utf-8")
    assert re.search(r"R_UI = 25,", rc) and re.search(r"R_UICLASS = 26,", rc)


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
    U.GEOM.pack_into(geom, 0, 2, 9, 2.0, 0.0, 0.0, 768, 0, 0, 1024, 796, 0, 0, 1024, 768, 2.0, 0, 1, 1, 0, 0)
    for frame, name in ((10, "Store"), (11, "Settings")):
        scr = pack_screen(C["CMainMenuScreen"], flags=U.S_DRAWN | U.S_TOP, n=2)
        rr = pack_rec(C["CSprite"], (0, 0, 512, 384)) + pack_rec(C["CFlashingButton"], (20, 320, 60, 50), parent=0,
                                                              depth=1, name=name)
        recs.append((U.R_UI, U.UI_META.pack(frame, 1000 * frame, 2, 1, 0, 0, 900, 0) + bytes(geom) + scr + rr))
    recs.insert(3, (99, b"\x00" * 3))  # some other record type between: skipped
    p = tmp_path / "m.btrace"
    write_trace(p, recs)
    snaps = list(U.iter_trace_snapshots(p))
    assert [s.tick for s in snaps] == [10, 11]
    assert snaps[1].first(name="Settings") is not None and snaps[0].top_screen() == "CMainMenuScreen"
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
    run = subprocess.run([str(exe), str(seg), "50", "20"], capture_output=True, text=True, timeout=120)
    out = json.loads(run.stdout.strip().splitlines()[-1])
    assert run.returncode == 0 and out["failures"] == 0, run.stdout + run.stderr
    assert out["p95_us"] < 1000.0  # well under 1 ms a frame
    s = U.UITree.from_file(seg).snapshot()
    assert s is not None and len([w for w in s.widgets if w.kind == "widget"]) == out["widgets"]
    assert s.top_screen() == "CRuleSetPopup"
    assert s.all_screens == ("CMainMenuScreen", "CLobbyScreen", "CRuleSetPopup", "CTowerUpgradeScreen_Tablet")
    assert s.popups() == []  # the bench's popup is not drawn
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
    cat = Catalogue.from_dict(STARTER)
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
    cat = Catalogue.from_dict(STARTER)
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
