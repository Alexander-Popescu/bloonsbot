"""Branch btv-memscreen: the /btdb_screen segment (Python writer mirror <-> reader, layout pinned against
recorder.cpp), the memory / screen vote merge, the v7 ``players`` trace record, and the static evidence the recorder's
new reads rest on. Offline: no game, no lldb; the one shared-memory test creates and unlinks its own segment."""

from __future__ import annotations

import json
import os
import re
import struct
from pathlib import Path

import pytest

from bloonsim.btv import memscreen as M
from bloonsim.trace import format as F
from bloonsim.trace.reader import Trace
from bloonsim.trace.writer import TraceWriter
from tests.conftest import game_data_path, needs_trace, trace_path

ROOT = Path(__file__).resolve().parents[2]
RECORDER = ROOT / "tools" / "trace" / "recorder.cpp"
LAYOUT_JSON = ROOT / "tools" / "trace" / "btdb_layout.json"
LAYOUT_H = ROOT / "tools" / "trace" / "btdb_layout.h"
BINARY = game_data_path("bin/BTDB-Steam")
BTV_TRACE = "battles_tv/btdb_20261017_164552_swamp_Arena_m1.btrace"

MENU = [(0, "MainMenuScreen", "CMainMenuScreen"), (1, "MenuBar", "CMenuBarScreen")]
LIST = [(0, "MainMenuScreen", "CMainMenuScreen"), (0, "ReplaySelectScreen", "Replays::CReplaySelectScreen")]


def _src() -> str:
    return RECORDER.read_text(encoding="utf-8")


# ---- layout: Python == recorder.cpp ------------------------------------------------------------------------------
def test_segment_layout_matches_recorder_static_asserts():
    src = _src()
    offs = {m.group(1): int(m.group(2)) for m in re.finditer(r"offsetof\(ScrSeg, (\w+)\) == (\d+)", src)}
    want = {"seq": M.OFF_SEQ, "frames": M.OFF_FRAMES, "frame_wall_ns": M.OFF_FRAME_WALL_NS,
            "change_wall_ns": M.OFF_CHANGE_WALL_NS, "changes": M.OFF_CHANGES, "flags": M.OFF_FLAGS,
            "n_children": M.OFF_N_CHILDREN, "n_entries": M.OFF_N_ENTRIES, "top_index": M.OFF_TOP_INDEX,
            "top_ptr": M.OFF_TOP_PTR, "top_name": M.OFF_TOP_NAME, "top_class": M.OFF_TOP_CLASS,
            "entries": M.OFF_ENTRIES}
    assert offs == want
    assert re.search(r"sizeof\(ScrSeg\) == (\d+)", src).group(1) == str(M.SNAPSHOT_END)
    assert re.search(r"sizeof\(ScrEntry\) == (\d+)", src).group(1) == str(M.ENTRY_SIZE)
    consts = dict(re.findall(r"constexpr \w+ (kScr[\w\[\]]+) = ([^;]+);", src))
    assert consts["kScrMagic[9]"] == '"BTDBSCR1"' and M.MAGIC == b"BTDBSCR1"
    assert int(consts["kScrVersion"]) == M.VERSION and int(consts["kScrSize"]) == M.SIZE
    assert int(consts["kScrMaxEntries"]) == M.MAX_ENTRIES and int(consts["kScrMaxDepth"]) == M.MAX_DEPTH
    bits = {k: 1 << int(v.split("<<")[1]) for k, v in consts.items() if "<<" in v}
    assert (bits["kScrFlagActive"], bits["kScrFlagDormant"], bits["kScrFlagNoManager"], bits["kScrFlagTruncated"]) == \
        (M.FLAG_ACTIVE, M.FLAG_DORMANT, M.FLAG_NO_MANAGER, M.FLAG_TRUNCATED)
    assert (bits["kScrEntNameCut"], bits["kScrEntClassCut"], bits["kScrEntDepthCut"]) == \
        (M.ENT_NAME_CUT, M.ENT_CLASS_CUT, M.ENT_DEPTH_CUT)
    assert re.search(r"char name\[(\d+)\];", src).group(1) == str(M.NAME_LEN)
    assert re.search(r"char cls\[(\d+)\];", src).group(1) == str(M.CLASS_LEN)
    assert '"btdb_screen"' in src and M.DEFAULT_NAME == "btdb_screen"


# ---- writer mirror <-> reader ------------------------------------------------------------------------------------
def test_names_round_trip_through_a_real_segment():
    name = f"btdb_scr_t{os.getpid() % 100000}"
    w = M.ScreenWriter.create(name)
    try:
        assert w.frame(LIST, wall_ns=1_000)
        with M.ScreenReader.attach(name) as r:
            s = r.read()
            assert s is not None and s.active and s.has_manager and not s.dormant
            assert [(e.depth, e.name, e.class_name) for e in s.entries] == [
                (0, "MainMenuScreen", "CMainMenuScreen"), (0, "ReplaySelectScreen", "Replays::CReplaySelectScreen")]
            assert s.entries[1].cls == "N7Replays19CReplaySelectScreenE"  # the typeinfo name the recorder copies
            assert (s.top_index, s.top_name, s.top_class_name, s.n_children) == (1, "ReplaySelectScreen",
                                                                                  "Replays::CReplaySelectScreen", 2)
            assert s.state() == "REPLAY_LIST" and (s.frames, s.changes, s.seq) == (1, 1, 2)
            assert w.frame(MENU, wall_ns=2_000)  # back to the main menu: a second snapshot
            s2 = r.read()
            assert (s2.state(), s2.changes, s2.seq, s2.frames, s2.change_wall_ns) == ("MAIN_MENU", 2, 4, 2, 2_000)
    finally:
        w.close()
    assert not M.unlink(name)  # close() removed it


def test_unchanged_tree_moves_only_the_heartbeat_and_a_torn_write_is_rejected():
    w = M.ScreenWriter()
    r = M.ScreenReader(w.buf)
    assert r.read() is not None and r.read().changes == 0  # initialised, no snapshot yet
    assert w.frame(MENU, wall_ns=10) and not w.frame(MENU, wall_ns=20) and not w.frame(MENU, wall_ns=30)
    s = r.read()
    assert (s.frames, s.frame_wall_ns, s.changes, s.change_wall_ns) == (3, 30, 1, 10)
    struct.pack_into("<Q", w.buf, M.OFF_SEQ, 2 * w.snapshots + 1)  # the writer is mid-publish
    assert r.read(retries=3) is None
    struct.pack_into("<Q", w.buf, M.OFF_SEQ, 2 * w.snapshots)
    assert r.read() is not None
    w.buf[0:8] = b"\0" * 8  # not initialised (no magic yet)
    assert r.read() is None and not r.ready()


def test_truncation_flags_and_no_manager():
    long_name = "X" * 80
    w = M.ScreenWriter()
    w.frame([(0, long_name, "C" + "Y" * 90)])
    s = M.ScreenReader(w.buf).read()
    e = s.entries[0]
    assert len(e.name) == M.NAME_LEN - 1 and e.flags & M.ENT_NAME_CUT and e.flags & M.ENT_CLASS_CUT
    w.frame([(0, f"S{i}", "CAlertScreen") for i in range(30)])
    s = M.ScreenReader(w.buf).read()
    assert s.truncated and len(s.entries) == M.MAX_ENTRIES
    w.frame([], flags=M.FLAG_ACTIVE | M.FLAG_NO_MANAGER)
    s = M.ScreenReader(w.buf).read()
    assert not s.has_manager and s.state() == M.UNKNOWN and M.memory_vote(s, now_ns=s.frame_wall_ns)[0] == M.UNKNOWN


# ---- classification ----------------------------------------------------------------------------------------------
def test_demangle_and_class_table():
    assert M.demangle_class("15CMainMenuScreen") == "CMainMenuScreen"
    assert M.demangle_class("N7Replays19CReplaySelectScreenE") == "Replays::CReplaySelectScreen"
    assert M.demangle_class("St9exception") == "St9exception"  # not a plain / nested class name: unchanged
    for cls in M.CLASS_STATES:
        assert M.demangle_class(M.mangle_class(cls)) == cls
        assert M.class_state(M.mangle_class(cls)) == M.CLASS_STATES[cls]
    assert M.class_state("11CGameScreen") == "GAME"
    assert M.class_state("19CSomethingNewScreen") == M.UNKNOWN
    assert set(M.CLASS_STATES.values()) <= set(M.STATE_PRIORITY)
    assert M.STATE_PRIORITY[-1] == "GAME"  # the host of every in-match overlay: any other state of the subtree wins


@pytest.mark.skipif(not BINARY.exists(), reason="binary copy game_data/bin/BTDB-Steam not present")
def test_every_class_of_the_table_has_a_typeinfo_name_in_the_binary():
    data = BINARY.read_bytes()
    # NUL-terminated (the linker tail-merges strings, so the name may end a longer string: no leading NUL check)
    missing = [c for c in M.CLASS_STATES if M.mangle_class(c).encode() + b"\0" not in data]
    assert missing == []


def test_overlay_in_the_top_subtree_wins_and_only_the_top_subtree_counts():
    w = M.ScreenWriter()
    # a popup child of the replay list (top) beats the list; the main menu below it (not top) does not count
    w.frame([(0, "MainMenuScreen", "CMainMenuScreen"), (1, "Alert", "CAlertScreen"),
             (0, "ReplaySelectScreen", "Replays::CReplaySelectScreen"), (1, "Confirm", "CConfirmationScreen")])
    s = M.ScreenReader(w.buf).read()
    assert [e.name for e in s.top_subtree()] == ["ReplaySelectScreen", "Confirm"] and s.state() == "POPUP"
    w.frame([(0, "Game", "CGameScreen"), (1, "Hud", "CSpectatorHudScreen")])
    assert M.ScreenReader(w.buf).read().state() == "SPECTATING"
    w.frame([(0, "Game", "CGameScreen"), (1, "Hud", "CSpectatorHudScreen"), (1, "End", "CEndGameScreen")])
    assert M.ScreenReader(w.buf).read().state() == "END_GAME"


def test_own_match_classes_seen_on_the_real_client():
    """Practice / arena runs 2026-11-02: our match is CGameScreen with the tablet HUD children (GAME, so the vote no
    longer says "top screen not in the table"); its popups, end screen and transition outrank it."""
    hud = [(0, "Game", "CGameScreen"), (1, "Hud", "CGameHudScreen_Tablet"), (2, "Sel", "CTowerSelectionScreen_Tablet"),
           (2, "Inc", "CIncomeBoostScreen_Tablet"), (2, "Upg", "CTowerUpgradeScreen_Tablet"),
           (2, "Aim", "CManualTargetScreen"), (1, "Borders", "CInGameBorders")]
    w = M.ScreenWriter()
    w.frame(hud, wall_ns=1_000)
    s = M.ScreenReader(w.buf).read()
    assert s.state() == "GAME" and M.memory_vote(s, now_ns=1_000) == ("GAME", "")
    for cls, want in (("CConfirmationScreen", "POPUP"), ("CEndGameScreen", "END_GAME"),
                      ("CTransitionScreen", "LOADING"), ("CSpectatorHudScreen", "SPECTATING")):
        w.frame(hud + [(1, "X", cls)])
        assert M.ScreenReader(w.buf).read().state() == want, cls
    w.frame([(0, "Game", "CGameScreen")])  # the bare host, before its HUD is pushed
    assert M.ScreenReader(w.buf).read().state() == "GAME"


# ---- vote merge (design 1b.3: screen wins, memory-only never clicks) ---------------------------------------------
def test_merge_votes():
    v = M.merge_votes("REPLAY_LIST", "REPLAY_LIST")
    assert (v.state, v.clickable, v.source, v.conflict) == ("REPLAY_LIST", True, "agree", False)
    v = M.merge_votes("MAIN_MENU", "REPLAY_LIST")
    assert (v.state, v.clickable, v.source, v.conflict) == ("REPLAY_LIST", True, "screen", True)
    assert "screen wins" in v.note
    v = M.merge_votes("POPUP", M.UNKNOWN)
    assert (v.state, v.clickable, v.source) == ("POPUP", False, "memory")
    v = M.merge_votes(None, "MAIN_MENU")
    assert (v.state, v.clickable, v.source) == ("MAIN_MENU", True, "screen")
    v = M.merge_votes(M.UNKNOWN, None)
    assert (v.state, v.clickable, v.source) == (M.UNKNOWN, False, "none")


def test_memory_vote_refuses_absent_dormant_unarmed_and_stale_segments():
    assert M.memory_vote(None) == (M.UNKNOWN, "no screen segment")
    w = M.ScreenWriter()
    w.frame(MENU, wall_ns=5_000_000_000)
    s = M.ScreenReader(w.buf).read()
    assert M.memory_vote(s, now_ns=5_500_000_000) == ("MAIN_MENU", "")
    st, why = M.memory_vote(s, now_ns=9_000_000_000)
    assert st == M.UNKNOWN and "heartbeat" in why
    w.frame(MENU, wall_ns=6_000_000_000, flags=M.FLAG_DORMANT)
    assert M.memory_vote(M.ScreenReader(w.buf).read(), now_ns=6_000_000_000) == (M.UNKNOWN, "recorder dormant")
    w.frame(MENU, wall_ns=7_000_000_000, flags=0)
    assert M.memory_vote(M.ScreenReader(w.buf).read(), now_ns=7_000_000_000) == (M.UNKNOWN, "screen hook not armed")


# ---- players record (v7 addition; header version unchanged) ------------------------------------------------------
def _frame(slot: int, tick: int) -> list[tuple[int, dict]]:
    return [(F.R_FRAME, {"slot": slot, "tick": tick, "recorded_every": 1}), (F.R_PLAYER, {"cash": 650.0, "lives": 150}),
            (F.R_FRAME_END, {"slot": slot, "tick": tick})]


def test_players_record_schema_and_recorder_in_sync():
    s = F.SCHEMAS[F.R_PLAYERS]
    assert (F.R_PLAYERS, s.name, s.fmt, s.fields) == (24, "players", "<BBH", ("slot", "n_players", "pad"))
    src = _src()
    assert re.search(r"R_PLAYERS = 24,", src) and '{R_PLAYERS, "players", "<BBH",' in src
    # v7 was additive (header version 6); v8 (data-ingest2) appends the room fields to this record
    assert F.VERSION == 8 and re.search(r'\\"version\\":8', src)
    body = src[src.index("void send_setup("):src.index("uint32_t bloon_id(")]
    assert body.index("emit(R_SETUP, r);") < body.index("send_players(slot, game);")  # right after each setup
    sp = src[src.index("void send_players("):src.index("void send_setup(")]
    assert "game + GAME_PACKET + SMETA_IN_PACKET" in sp
    assert "SMETA_PLAYERS + SMETA_PLAYER_STRIDE * i + SMETA_PLAYER_NAME" in sp


def test_players_round_trip_and_old_traces_have_none(tmp_path):
    p = tmp_path / "v7.btrace"
    with TraceWriter(p) as w:
        w.record(F.R_SETUP, {"slot": 0, "map": "swamp", "game_mode": 2, "rules": ["Default"]})
        w._buf += F.encode_players(0, ["Alice", "Bób"])
        w.records(_frame(0, 0))
        w.record(F.R_SETUP, {"slot": 1, "map": "swamp", "game_mode": 2, "side": 1})
        w._buf += F.encode_players(1, ["Alice", "Bób"])
        w.records(_frame(1, 0) + _frame(0, 1))
    tr = Trace.open(p)
    assert tr.has_players and tr.version == F.VERSION
    assert tr.player_names() == ["Alice", "Bób"] and tr.player_names(1) == ["Alice", "Bób"]
    assert tr.room() is None  # a v7 record (names only): no room fields
    assert sorted(tr.players) == [0, 1] and tr.players[0][0]["n_players"] == 2
    assert [(f.slot, f.tick, f.player["cash"]) for f in tr.frames()] == [(0, 0, 650.0), (1, 0, 650.0), (0, 1, 650.0)]
    assert tr.setup(0)["map"] == "swamp"
    # a header written before the record existed: no players schema, nothing to read
    q = tmp_path / "v6.btrace"
    with TraceWriter(q) as w:
        w.records(_frame(0, 0))
    raw = q.read_bytes()
    (n,) = struct.unpack_from("<I", raw, 8)
    hdr = json.loads(raw[12:12 + n])
    hdr["records"] = [r for r in hdr["records"] if r["type"] != F.R_PLAYERS]
    js = json.dumps(hdr).encode()
    q.write_bytes(raw[:8] + struct.pack("<I", len(js)) + js + raw[12 + n:])
    old = Trace.open(q)
    assert not old.has_players and old.player_names() is None and old.players == {}
    assert len(list(old.frames())) == 1


def test_players_names_are_cut_like_the_recorder():
    rec = F.encode_players(0, ["n" * 300, ""])
    t, _z, ln = struct.unpack_from("<HHI", rec, 0)
    from bloonsim.trace.reader import decode_record

    d = decode_record(t, rec[8:8 + ln])
    assert d["names"] == ["n" * 255, ""] and d["slot"] == 0 and d["n_players"] == 2
    assert (d["has_room"], d["room_name"], d["room_crc"], d["room_icon"]) == (False, "", 0, "")


# ---- v8: the arena room in the players record ---------------------------------------------------------------------
def test_v8_room_fields_recorder_and_layout_in_sync():
    """send_players appends name / crc / icon from the same SMatchMetadata copy, at the statically checked offsets
    (gen_layout.py meta.room_* / meta.copy_room_*: SMatchMetadata(json) @0x100179014, operator= @0x1004c2768)."""
    src = _src()
    sp = src[src.index("void send_players("):src.index("void send_setup(")]
    assert "read_string(meta + SMETA_ROOM_NAME)" in sp and "read_string(meta + SMETA_ROOM_ICON)" in sp
    assert "rd<uint64_t>(meta, SMETA_ROOM_CRC)" in sp
    order = [sp.index(k) for k in ("SMETA_PLAYER_NAME", "r.u16(static_cast<uint16_t>(room.size()))", "r.u64(crc)",
                                   "r.u16(static_cast<uint16_t>(icon.size()))", "emit(R_PLAYERS, r)")]
    assert order == sorted(order)
    root = Path(__file__).resolve().parents[2]
    hdr = (root / "tools" / "trace" / "btdb_layout.h").read_text(encoding="utf-8")
    assert "SMETA_ROOM_NAME = 0x68;" in hdr and "SMETA_ROOM_CRC = 0x80;" in hdr and "SMETA_ROOM_ICON = 0x88;" in hdr
    lay = json.loads((root / "tools" / "trace" / "btdb_layout.json").read_text(encoding="utf-8"))
    ev = {e["name"]: e for e in lay["evidence"]}
    assert ev["meta.room_crc_dst"]["address"] == "0x10017926b"  # lea rsi, [r13 + 0x80]
    assert ev["meta.room_name_ptr"]["address"] == "0x10017904c"  # lea rax, [rdi + 0x68]
    assert ev["meta.room_icon_ptr"]["address"] == "0x100179067"  # lea rax, [rdi + 0x88]
    assert lay["strings"]["0x100b60271"] == "match_room_name"


def test_v8_room_round_trip_and_older_records(tmp_path):
    p = tmp_path / "v8.btrace"
    with TraceWriter(p) as w:
        w.record(F.R_SETUP, {"slot": 0, "map": "swamp", "game_mode": 2, "rules": ["Default"]})
        w._buf += F.encode_players(0, ["Alice", "Bob"], room=("ZOMG Superdome", 0xDEADBEEF12345678, "room_zomg"))
        w.records(_frame(0, 0))
        w.record(F.R_SETUP, {"slot": 1, "map": "swamp", "game_mode": 2, "side": 1})
        w._buf += F.encode_players(1, ["Alice", "Bob"], room=("", 0, ""))  # keys absent: empty / 0
        w.records(_frame(1, 0))
    tr = Trace.open(p)
    assert tr.version == 8 and tr.player_names() == ["Alice", "Bob"]
    assert tr.room() == {"name": "ZOMG Superdome", "crc": 0xDEADBEEF12345678, "icon": "room_zomg"}
    assert tr.room(1) == {"name": "", "crc": 0, "icon": ""}
    assert [(f.slot, f.tick) for f in tr.frames()] == [(0, 0), (1, 0)]
    # a v6 header reading a v8 record: the fixed part and the names are unchanged
    from bloonsim.trace.reader import decode_record

    rec = F.encode_players(0, ["A", "B"], room=("X" * 300, 7, "i"))
    t, _z, ln = struct.unpack_from("<HHI", rec, 0)
    d = decode_record(t, rec[8:8 + ln])
    assert d["names"] == ["A", "B"] and d["room_name"] == "X" * 255 and d["room_crc"] == 7 and d["room_icon"] == "i"
    # a cut tail: the icon bytes only (read, icon cut) / the icon length too (not read)
    d = decode_record(t, rec[8:8 + ln - 1])
    assert d["has_room"] and d["room_crc"] == 7 and d["room_icon"] == ""
    d = decode_record(t, rec[8:8 + ln - 3])
    assert d["names"] == ["A", "B"] and not d["has_room"] and d["room_crc"] == 0


@needs_trace(trace_path(BTV_TRACE))
def test_real_battles_tv_trace_still_reads_and_has_no_players():
    tr = Trace.open(trace_path(BTV_TRACE))
    assert not tr.has_players and tr.player_names() is None
    assert tr.match["spectating"] == 1 and tr.setup(0)["map"]


# ---- static evidence and generated layout ------------------------------------------------------------------------
def test_generated_layout_carries_the_new_offsets_and_evidence():
    lay = json.loads(LAYOUT_JSON.read_text(encoding="utf-8"))
    L = lay["layout"]
    # btv-headless: harvest.app_gsp_store; btv-hide: hide.http_store / hide.frame_count
    assert L["APP"] == {"SCREEN_MANAGER": 0x38, "GSP": 0x298, "HTTP": 0xA0, "FRAMES": 0xFC}
    assert L["SCREEN"] == {"CHILDREN": 0xE0, "CHILDREN_NEXT": 0xE8, "N_CHILDREN": 0xF0, "NAME": 0x118}
    assert L["LNODE"] == {"NEXT": 0x8, "VALUE": 0x10}
    assert L["SMETA"] == {"IN_PACKET": 0xAF8, "PLAYERS": 0x160, "PLAYER_STRIDE": 0x68, "PLAYER_NAME": 0x0,
                          "N_PLAYERS": 2, "ROOM_NAME": 0x68, "ROOM_CRC": 0x80, "ROOM_ICON": 0x88,  # v8 room
                          "MAP": 0x0,  # replay-dump: the map name (meta.map_*)
                          "MODE": 0x18, "VIEWS": 0x110, "LIKES": 0x118, "DURATION": 0x158}  # btv-headless
    assert L["GAME"]["PACKET"] == 0xE8 and L["PACKET"]["MAP_NAME"] == 0x350  # unchanged; the names share the copy
    ev = {e["name"]: e["address"] for e in lay["evidence"]}
    for k, a in {"app.drawview_vcall": "0x1008b8abc", "app.screen_manager_read": "0x100748311",
                 "app.tick_call": "0x10074831c", "app.screen_manager_store": "0x100748b01",
                 "sm.top_last": "0x100930be1", "sm.top_name": "0x100930bec", "screen.ctor_name": "0x10074be94",
                 "spectate.meta_dst": "0x1004c20bd", "packet.meta_off": "0x100213cc7", "meta.players": "0x10017913d",
                 "meta.copy_count": "0x1004c295d", "player.name_read": "0x1001786b1"}.items():
        assert ev[k] == a, k
    hooks = {h["name"]: (h["entry"], h["function"]) for h in lay["vtable_hooks"]}
    assert hooks["CBloonsTD5Game::DrawView"] == (0x100BE9500, 0x100021B2E)
    assert lay["functions"]["CScreenManager::Tick(SGameTime const&)"] == 0x100930AA6
    assert lay["functions"]["CScreenManager::GetTopScreenName()"] == 0x100930BCE
    assert lay["strings"]["0x100b506fb"] == "name"
    h = LAYOUT_H.read_text(encoding="utf-8")
    assert "VT_CBloonsTD5Game__DrawView = 0x100be9500ULL;" in h and "FN_CBloonsTD5Game__DrawView = 0x100021b2eULL;" in h
    assert "SMETA_IN_PACKET = 0xaf8;" in h and "SCREEN_NAME = 0x118;" in h and "APP_SCREEN_MANAGER = 0x38;" in h


def test_tick_is_not_in_the_screen_manager_vtable_so_drawview_is_hooked():
    """The design's condition (c) fails as stated (CScreenManager::Tick is not virtual), so the hook is on Tick's only
    caller's virtual slot; the table rows say why."""
    src = (ROOT / "tools" / "trace" / "gen_layout.py").read_text(encoding="utf-8")
    assert "CScreenManager::Tick is NOT virtual" in src
    lay = json.loads(LAYOUT_JSON.read_text(encoding="utf-8"))
    assert all(h["function"] != 0x100930AA6 for h in lay["vtable_hooks"])


# ---- recorder safety pins (read-only, dormant rule untouched) ----------------------------------------------------
def test_dormant_rule_is_untouched_and_restores_the_screen_hook():
    src = _src()
    assert "bool live_online = !spectating && online && !skip;" in src
    assert "if (live_online && !g_allow_online) {" in src
    gd = src[src.index("void go_dormant("):src.index("void end_match(")]
    for step in ("remove_fixed_hooks();", "write_ptr(VT_CGameScreen__Process, slid(FN_CGameScreen__Process));",
                 "remove_screen_hook();", "screen_mark(kScrFlagDormant, kScrFlagActive);", "g_dormant = true;"):
        assert step in gd, step
    assert gd.index("remove_screen_hook();") < gd.index("g_dormant = true;")
    on = src[src.index("void on_screen("):src.index("void screen_mark(")]
    assert "if (!d || g_dormant) return;" in on
    hk = src[src.index("void hk_drawview("):src.index("void install_screen_hook(")]
    assert hk.index("orig(app);") < hk.index("on_screen(")  # the original frame runs first, unchanged
    # the only memory the recorder writes in the game image is vtable entries (write_ptr), never game objects
    assert set(re.findall(r"write_ptr\((\w+)", src)) == {"h", "g_fixed_hooks", "g_net_hook", "VT_CGameScreen__Process",
                                                         "n", "uint64_t", "g_scr_hook", "g_replay_hook",
                                                         "VT_CCallback_GameOverlayActivated__Run"}
    # replay-dump: the DownloadedReplay callback slot is restored by go_dormant too, before g_dormant is set
    assert gd.index("remove_replay_hook();") < gd.index("g_dormant = true;")
