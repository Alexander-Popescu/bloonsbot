"""The live overlay (``bloonsim/live/overlay.py``): read-only feeds -> model -> frame -> PNG. No window is opened."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from bloonsim.btv import inproc
from bloonsim.live import overlay as O

NS = 1_000_000_000


# ------------------------------------------------------------------------------------------------------------------
# fakes
# ------------------------------------------------------------------------------------------------------------------
def _ring(pid: int = 4242) -> tuple[inproc.InputDrain, inproc.InputSeg]:
    drain = inproc.InputDrain(pid=pid)
    return drain, inproc.InputSeg(drain.buf)


def _decision(tick: int, **kw) -> dict:
    rec = {"type": "decision", "ids": {"decision_id": f"t{tick}", "tick": tick},
           "state": {"tick": tick, "round": 9, "phase": "ROUND", "next_round_in": 12.0,
                     "me": {"cash": 1500.0, "income": 420.0, "lives": 150, "powers": [["TowerPower_Boost", 1, 0.0]]},
                     "them": {"cash": 2300.0, "income": 510.0, "lives": 140,
                              "cash_est": {"cash": 2650.0, "lo": 2300.0, "hi": 2900.0, "income": 510.0,
                                           "regime": "eco", "source": "net", "preset": "p50"}},
                     "own_field_sends": [[tick - 30, "PinkGroup1", "Pink", 10, 10, True]]},
           "thinks": [], "candidates": [], "options": [], "events": [], "orders": [], "latency": {},
           "choices": {"emitted": [{"kind": "line", "key": "place:Dart", "cost": 200.0, "actions": ["PlaceTower"],
                                    "gate": {"kind": "threat", "query_id": f"threat@t{tick}", "verdict": "held"}}],
                       "holds": [], "eco_held": "", "held": []},
           "status": {"threat_status": "unsafe", "danger_until": tick + 600, "armed": "none", "need": None},
           "spend": {"bought": ["place:Dart"], "tick": tick}}
    for k, v in kw.items():
        if k in ("status",):
            rec["status"].update(v)
        else:
            rec[k] = v
    return rec


def _vuln_fork(tick: int, plan: str, verdict: str, leak: int | None, **extra) -> dict:
    mode = "class" if extra else "periodic"  # a class row (player._threat_think) carries no verdict
    return {"type": "fork", "kind": "vuln", "ids": {"role": "threat"}, "context": {"tick": tick, "mode": mode},
            "question": {"plan": {"key": plan, "cost": 900.0}},
            "answer": {} if extra else {"verdict": verdict, "leak_tick": leak, "death_tick": None, "lives_lost": 12},
            "extra": dict(extra)}


def _act_row(tick: int, kind: str, action: str, *, ok: bool = True, t0: float | None = None,
             t1: float | None = None, reason: str = "", dry_run: bool = False) -> dict:
    return {"seq": 1, "decision": 1, "decision_id": f"t{tick}", "tick": tick, "early": False, "kind": kind,
            "action": action, "t_submit": t0, "t_first_input": t0, "t_last_input": t1, "t_verified": None,
            "verify_tick": None, "verify_source_t": None, "ok": ok, "reason": reason, "attempts": 1,
            "dry_run": dry_run, "plan_error": reason.startswith("plan:"), "rejected": None,
            "frame_to_input_ms": 12.0, "frame_to_verified_ms": None}


class Clock:
    def __init__(self, t: float = 100.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


# ------------------------------------------------------------------------------------------------------------------
# the input ring -> cursor and clicks
# ------------------------------------------------------------------------------------------------------------------
def test_input_tap_reads_finished_commands_once():
    drain, seg = _ring()
    tap = O.InputTap(buf=drain.buf, offset_s=0.0)
    seg.issue(inproc.MOVE, 10, 20, now_ns=1 * NS)
    drain.tick(1 * NS)
    st, evs = tap.poll(now_ns=1 * NS)
    assert evs == [] and [(e.kind, e.x, e.y) for e in tap.backlog] == [("move", 10.0, 20.0)]  # attach: cursor only
    assert st["pid"] == 4242 and st["active"] and st["heartbeat_age_s"] == 0.0
    seg.issue(inproc.MOVE, 30, 40, now_ns=2 * NS)
    seg.issue(inproc.CLICK, 50, 60, now_ns=2 * NS)
    seg.issue(inproc.KEY, keycode=inproc.KEYCODES["escape"], chars="\x1b", now_ns=2 * NS)
    drain.tick(2 * NS)  # the move, the click's down half (its up half waits for hold_ms = 0: next tick)
    drain.tick(2 * NS + 1)
    drain.tick(2 * NS + 2)
    st, evs = tap.poll(now_ns=2 * NS)
    assert [(e.kind, e.x, e.y, e.result) for e in evs[:2]] == [("move", 30.0, 40.0, "ok"), ("click", 50.0, 60.0, "ok")]
    assert evs[2].kind == "key" and evs[2].key == "escape" and evs[2].t == pytest.approx(2.0)
    assert tap.poll(now_ns=2 * NS)[1] == []  # each once


def test_input_tap_refused_command_and_new_launch():
    drain, seg = _ring()
    tap = O.InputTap(buf=drain.buf, offset_s=0.0)
    tap.poll(now_ns=0)
    seg.issue(inproc.CLICK, 5, 5, now_ns=1 * NS)
    drain.tick(5 * NS)  # 4 s late: stale
    st, evs = tap.poll(now_ns=5 * NS)
    assert evs[0].result == "stale" and st["last_error"] == "stale"
    m = O.OverlayModel(clock=Clock(5.0))
    m.on_input(st, evs)
    assert any("refused: stale" in e.text for e in m.timeline)
    # a relaunch (another pid): the tap starts over from the new segment's state
    drain2, seg2 = _ring(pid=99)
    tap.buf = drain2.buf
    st, evs = tap.poll(now_ns=5 * NS)
    assert st["pid"] == 99 and evs == []


def test_input_tap_lapped_ring_skips_overwritten_slots():
    drain, seg = _ring()
    tap = O.InputTap(buf=drain.buf, offset_s=0.0)
    tap.poll(now_ns=0)
    for k in range(inproc.N_SLOTS + 15):
        seg.issue(inproc.MOVE, k, k, now_ns=1 * NS)
        drain.tick(1 * NS)
    _st, evs = tap.poll(now_ns=1 * NS)
    assert len(evs) == inproc.N_SLOTS and evs[-1].x == inproc.N_SLOTS + 14


def test_input_tap_maps_the_segment_read_only():
    name = "btdb_input_overlay_test"
    drain = inproc.InputDrain.create(name, pid=7)
    try:
        tap = O.InputTap(name, offset_s=0.0)
        st, _ = tap.poll(now_ns=0)
        assert st["attached"] and st["pid"] == 7
        with pytest.raises(TypeError):
            tap.buf[0:8] = b"XXXXXXXX"  # PROT_READ: the overlay cannot write the game's ring
        tap.close()
    finally:
        drain.close()
    assert O.InputTap("btdb_input_overlay_absent").poll()[0]["attached"] is False


def test_clicks_get_their_action_label_from_the_actuation_row():
    clk = Clock(10.0)
    m = O.OverlayModel(clock=clk)
    evs = [O.InputEvent(1, "move", 100, 200, 0, "", 9.90, "ok"), O.InputEvent(2, "click", 120, 210, 0, "", 9.95, "ok"),
           O.InputEvent(3, "click", 300, 500, 0, "", 9.99, "ok")]
    m.on_input({"ready": True, "heartbeat_age_s": 0.01}, evs)
    assert m.cursor == (300, 500) and [c.label for c in m.clicks] == ["", ""]
    m.on_actuation(_act_row(600, "PlaceTower", "PlaceTower(tower='DartMonkey', x=10.0, y=20.0)", t0=9.94, t1=9.96))
    m.on_actuation(_act_row(600, "SellTower", "SellTower(tower_id=3)", ok=False, t0=9.98, t1=10.0,
                            reason="verify failed: no sale"))
    assert [(c.label, c.ok) for c in m.clicks] == [("place", True), ("sell", False)]
    m.on_window(O.WindowGeom(0, 0, 1089, 770))
    lay = O.layout(m.window)
    fr = m.frame(lay, 10.0)
    assert [r[3] for r in fr.rings] == ["place", "sell FAILED"] and fr.cursor == (300.0, 500.0)
    assert len(fr.trail) == 3
    assert fr.badge == ("ARMED: real input", "go")
    tl = [t for t, _l in fr.timeline]
    assert any("place DartMonkey 10 20: ok" in t for t in tl) and any("sell 3: FAILED" in t for t in tl)
    later = m.frame(lay, 10.0 + O.RING_S + 0.1)
    assert later.rings == [] and later.trail == []


def test_stale_input_ring_draws_no_cursor():
    m = O.OverlayModel(clock=Clock(10.0))
    m.on_input({"ready": True, "pid": 5, "heartbeat_age_s": 2000.0}, [O.InputEvent(1, "click", 5, 5, 0, "", 9.9, "ok")])
    m.on_window(O.WindowGeom(0, 0, 1089, 770))
    fr = m.frame(O.layout(O.WindowGeom(0, 0, 1089, 770)), 10.0)
    assert fr.cursor is None and fr.rings == []
    assert any("game not running" in t for t, _l in m.state_panel(10.0).lines)


# ------------------------------------------------------------------------------------------------------------------
# the logs
# ------------------------------------------------------------------------------------------------------------------
def test_jsonl_tail_partial_lines_and_restart(tmp_path):
    p = tmp_path / "x.jsonl"
    t = O.JsonlTail(p)
    assert t.poll() == []
    p.write_bytes(b'{"a": 1}\n{"a": 2')
    assert t.poll() == [{"a": 1}]
    with p.open("ab") as fh:
        fh.write(b'}\nnot json\n{"a": 3}\n')
    assert t.poll() == [{"a": 2}, {"a": 3}]
    p.write_bytes(b'{"b": 1}\n')  # a new run rewrote it
    assert t.poll() == [{"b": 1}] and t.restarted


def test_session_files_pick_the_newest_logs(tmp_path):
    import os

    (tmp_path / "old_latency.jsonl").write_text('{"seq": 1}\n')
    (tmp_path / "new_latency.jsonl").write_text('{"seq": 2}\n')
    os.utime(tmp_path / "old_latency.jsonl", (1, 1))
    (tmp_path / "decision.jsonl").write_text('{"type": "header"}\n')
    (tmp_path / "summary.json").write_text('{"ended": "match ended"}')
    sf = O.SessionFiles(tmp_path, actuation=str(tmp_path / "elsewhere.jsonl"))
    assert sorted(sf.resolve()) == ["actuation", "decision", "latency"]
    got = sf.poll()
    assert got["latency"] == [{"seq": 2}] and got["decision"] == [{"type": "header"}] and got["actuation"] == []
    assert sf.summary() == {"ended": "match ended"}
    assert sf.resolve() == []


def test_decision_records_fill_the_decision_and_rush_panels():
    clk = Clock(50.0)
    m = O.OverlayModel(clock=clk)
    m.on_decision_record({"type": "header", "compute": {"checkpoint_reserve": False}, "player": "search:default"})
    m.on_latency({"seq": 7, "kind": "event", "tick": 6000, "think_ms": 140.0, "frame_age_ms": 20.0,
                  "send_tick": 5990, "send_waves": [[5990, "RainbowGroup1"]],
                  "thinks_finished": [["event@t5990", "event", 5990, 5996, 6002, 6, 300.0, 1.0, 40, 900, False,
                                       False]]})
    m.on_decision_record(_vuln_fork(5990, "rainbow_rush", "broken", 6600))
    m.on_decision_record(_vuln_fork(5990, "pink_spam", "held", None))
    m.on_decision_record(_vuln_fork(5990, "rainbow_rush", "broken", 6600, **{"class": "must", "action": "react",
                                                                             "window": 90, "affordable_at": None}))
    ev = {"tick": 5995, "first_tick": 5990, "waves": ["RainbowGroup1", "RainbowGroup1"], "cost": 1500.0,
          "threshold": 500.0, "rbe": 400, "reason": "rush", "round": 9, "armed": "none", "reaction_tick": 5996,
          "reaction": "ActivatePower"}
    need = {"label": "Dart 2-0", "cost": 1800.0, "needed_by": 6300, "state": "hold", "source": "threat",
            "plans": ["rainbow_rush"], "spent": 0.0}
    m.on_decision_record(_decision(6000, events=[ev], status={"need": need, "kill_order": {
        "label": "zebra x6", "cost": 900.0, "issued": 2, "remaining": 4, "expires": 6400, "boosted": False}},
        options=[{"event": "start", "kind": "fix", "key": "fix:Dart 2-0", "tick": 6000, "outcome": ""}]))
    lines = [t for t, _l in m.decision_panel(50.0).lines]
    assert lines[0].startswith("d7 event t6000: act 140 ms (p95 140 / 1500 budget); frame age 20 ms; think event")
    assert "late 6 t (budget 6)" in lines[0]
    assert any(t.startswith("decision: bought place:Dart") for t in lines)
    assert any(t.startswith("threat: unsafe") for t in lines)
    rush = [t for t, _l in m.rush_panel(50.0).lines]
    assert rush[0] == "recent waves on our track (t6000): PinkGroup1"
    assert rush[1].startswith("RUSH t5995 (0s ago) r9: $1,500 rbe 400 (rush, threshold $500), 2 waves")
    assert rush[2] == "  reaction ActivatePower at t5996; armed none"
    assert rush[3] == "breaks us: rainbow_rush broken -12 lives, leak t6600 (in 10s)"
    assert rush[4] == "  class must/react rainbow_rush window 90 t"
    assert rush[5] == "fix Dart 2-0 $1,800 by t6300 (in 5s) [hold]; affordable: no, short $300"
    assert any(t.startswith("danger until t6600") for t in rush)
    assert any(t.startswith("OUR SEND zebra x6 $900: 2 sent, 4 left") for t in rush)
    tl = [e.text for e in m.timeline]
    assert any(t.startswith("opponent send on our track: RainbowGroup1") for t in tl)
    assert any(t.startswith("RUSH 2 waves") for t in tl) and any(t.startswith("start fix:Dart 2-0") for t in tl)
    # the fix ends: its outcome replaces the need
    m.on_decision_record(_decision(6100, status={"need": None},
                                   options=[{"event": "end", "kind": "fix", "key": "fix:Dart 2-0", "tick": 6100,
                                             "outcome": "bought at t6100"}]))
    rush = [t for t, _l in m.rush_panel(50.0).lines]
    assert "fix Dart 2-0: bought at t6100" in rush and not any(t.startswith("fix Dart 2-0 $") for t in rush)


def test_state_panel_memory_values_with_the_net_tick_age():
    clk = Clock(20.0)
    m = O.OverlayModel(clock=clk)
    o = SimpleNamespace(tick=1200, round=4, round_phase="ROUND", next_round_in=None,
                        me=SimpleNamespace(cash=640.0, income=275.0, lives=150),
                        opponent=SimpleNamespace(cash=410.0, income=300.0, lives=147),
                        my_board=SimpleNamespace(incoming_sends=(SimpleNamespace(bloonset="BlueGroup1", camo=True,
                                                                                  regrow=False),)),
                        own_field_sends=((1150, "RedGroup1", "Red", 10, 10, True),))
    st = SimpleNamespace(observation=o, estimate=SimpleNamespace(
        ages=SimpleNamespace(opponent_cash_age_ticks=90, opponent_cash_exact=True), age_ticks=1))
    state = O.obs_state(st)
    state["t"] = 19.5
    m.on_state(state, "ring (ring)")
    m.on_decision_record(_decision(1180))
    lines = [t for t, _l in m.state_panel(20.0).lines]
    assert lines[0] == "round 4 ROUND  tick 1200"
    assert lines[1] == "us   $640  +$275  lives 150"
    assert lines[2] == "them $410  +$300  lives 147  (net tick 1.5s ago)"
    assert lines[3] == "memory ring, read 0.5s ago, frame 1 t old"
    assert lines[4] == "  bot projection at t1180: $2,650 [$2,300-$2,900] +$510"
    assert not any("belief" in t for t in lines)
    rush = [t for t, _l in m.rush_panel(20.0).lines]
    assert rush[0] == "on our track: RedGroup1; queued vs us: 1 (BlueGroup1c)"
    assert m.now_tick(20.0) == 1230


def test_banners_disarmed_stop_file_window_lost_dormant(tmp_path):
    stop = tmp_path / "STOP"
    m = O.OverlayModel(clock=Clock(5.0), stop_file=stop)
    m.window = O.WindowGeom(0, 0, 1089, 770)
    assert m.banners(5.0) == []
    m.on_actuation(_act_row(10, "SendBloons", "SendBloons(bloonset='RedGroup1')", ok=False,
                            reason="disarmed: rate cap: 30 actions in 5 s", dry_run=True))
    stop.write_text("")
    m.on_window(None, "not on screen")
    m.on_input({"ready": True, "dormant": True}, [])
    b = [t for t, _l in m.banners(5.0)]
    assert b[0] == "ACTUATOR DISARMED: rate cap: 30 actions in 5 s"
    assert b[1].startswith("STOP FILE STOP present")
    assert b[2] == "GAME WINDOW LOST: not on screen"
    assert b[3].startswith("INPUT DORMANT")
    assert m.badge() == ("DRY RUN: no input reaches the game", "warn")
    assert m.frame(O.layout(O.WindowGeom(0, 0, 1089, 770)), 5.0).window_lost


def test_timeline_newest_first_by_game_time():
    clk = Clock(0.0)
    m = O.OverlayModel(clock=clk)
    m.on_latency({"seq": 1, "kind": "periodic", "tick": 1000})
    m.on_actuation(_act_row(400, "PlaceTower", "PlaceTower(tower='Dart', x=1.0, y=2.0)"))  # 10 s before
    m.on_actuation(_act_row(940, "SendBloons", "SendBloons(bloonset='RedGroup1', camo=True, regrow=False)"))
    m.on_actuation(_act_row(-200, "SellTower", "SellTower(tower_id=1)"))  # 20 s: out of the window
    tl = m.timeline_lines(0.0)
    assert [t for t, _l in tl] == [" 1.0s ago  send RedGroup1 camo: ok 12 ms", "10.0s ago  place Dart 1 2: ok 12 ms"]
    assert tl[1][1] == "dim"


def test_short_action():
    assert O._short_action("PlaceTower(tower='DartMonkey', x=120.4, y=88.5)") == "DartMonkey 120 88"
    assert O._short_action("SendBloons(bloonset='PinkGroup1', camo=False, regrow=True)") == "PinkGroup1 regrow"
    assert O.label_of_kind("SetAimPoint") == "aim" and O.label_of_kind("ActivatePower") == "power"


# ------------------------------------------------------------------------------------------------------------------
# geometry
# ------------------------------------------------------------------------------------------------------------------
def test_layout_over_the_window_is_window_points():
    win = O.WindowGeom(200.0, 100.0, 1089.0, 770.0, 2.0)
    lay = O.layout(win)
    # the overlay spans the window plus the text strip right of it (owner 2026-11-05: no text over the game)
    assert lay.rect == (200.0, 100.0, 1089.0 + O.BESIDE_GAP + O.BESIDE_W, 770.0) \
        and lay.to_overlay(312.5, 400.0) == (312.5, 400.0) and lay.strip[0] >= 1089.0
    x0, y0, x1, y1 = lay.strip
    assert x0 > 1089 and x1 <= lay.rect[2] and 0 < y0 < y1 < 770  # the strip is outside the game window
    moved = O.layout(O.WindowGeom(350.0, 40.0, 1089.0, 770.0, 2.0))  # the window moved: the overlay follows
    assert moved.rect[:2] == (350.0, 40.0) and moved.strip == lay.strip
    assert O.appkit_frame(lay.rect, 1117.0) == (200.0, 1117.0 - 100.0 - 770.0, lay.rect[2], 770.0)
    # no room on the right: the strip goes left of the window and the game view shifts right of it
    left = O.layout(O.WindowGeom(1300.0, 50.0, 1089.0, 770.0, 2.0), screen=(0.0, 0.0, 2400.0, 1117.0))
    assert left.rect[0] == 1300.0 - O.BESIDE_GAP - O.BESIDE_W and left.view[0] == O.BESIDE_W + O.BESIDE_GAP \
        and left.strip[2] < left.view[0]


def test_layout_beside_the_window_with_a_mini_view():
    win = O.WindowGeom(100.0, 50.0, 1089.0, 770.0, 2.0)
    lay = O.layout(win, beside=True, screen=(0.0, 0.0, 1728.0, 1117.0))
    assert lay.rect == (100.0 + 1089.0 + O.BESIDE_GAP, 50.0, O.BESIDE_W, 770.0)
    ox, oy, k = lay.view
    assert lay.to_overlay(1089.0, 770.0) == pytest.approx((ox + k * 1089.0, oy + k * 770.0))
    assert ox + k * 1089.0 <= O.BESIDE_W and lay.strip[1] > oy + k * 770.0
    right = O.layout(O.WindowGeom(1300.0, 50.0, 1089.0 / 3, 770.0, 2.0), beside=True,
                     screen=(0.0, 0.0, 1728.0, 1117.0))
    assert right.rect[0] == 1300.0 - O.BESIDE_GAP - O.BESIDE_W  # no room on the right: left of the window


def test_window_geom_from_find_game_window():
    assert O.WindowGeom.of(None) is None and O.WindowGeom.of({"x": 0, "y": 0, "w": 0, "h": 0}) is None
    g = O.WindowGeom.of({"x": 10, "y": 20, "w": 1089, "h": 770, "id": 5}, 2.0)
    assert (g.x, g.y, g.w, g.h, g.id) == (10.0, 20.0, 1089.0, 770.0, 5)


@pytest.mark.skipif(sys.platform != "darwin", reason="AppKit")
def test_window_stays_on_its_own_space():
    from bloonsim.live import overlay_mac as M

    assert not M.COLLECTION & (1 << 0)  # never canJoinAllSpaces (owner 2026-11-02: it showed on every Space)
    assert not M.COLLECTION & (1 << 1)  # never moveToActiveSpace
    assert M.COLLECTION & (1 << 2)  # managed: the Space it was created on
    assert M.COLLECTION == M.MANAGED | M.FULL_SCREEN_AUXILIARY
    assert M.FLOATING_LEVEL == 3


# ------------------------------------------------------------------------------------------------------------------
# rendering
# ------------------------------------------------------------------------------------------------------------------
def _full_model() -> O.OverlayModel:
    m = O.OverlayModel(clock=Clock(10.0))
    m.on_input({"ready": True, "active": True, "pid": 1, "cmd_seq": 2, "heartbeat_age_s": 0.01},
               [O.InputEvent(1, "move", 100, 300, 0, "", 9.7, "ok"), O.InputEvent(2, "click", 200, 350, 0, "", 9.9,
                                                                                 "ok")])
    m.on_actuation(_act_row(600, "PlaceTower", "PlaceTower(tower='Dart', x=1.0, y=2.0)", t0=9.89, t1=9.95))
    m.on_decision_record(_decision(600))
    m.window = O.WindowGeom(0, 0, 1089, 770, 2.0)
    return m


def test_render_draws_the_strip_cursor_and_rings_on_a_transparent_frame():
    m = _full_model()
    lay = O.layout(m.window)
    img = O.render(m.frame(lay, 10.0), scale=2.0)
    assert img.size == (3070, 1540) and img.mode == "RGBA"
    x0, y0, x1, y1 = (int(v * 2) for v in lay.strip)
    assert img.getpixel((x0 + 20, y1 - 30))[3] > 150  # the strip's panel
    assert img.getpixel((50, 1500))[3] == 0  # our field stays clear
    assert img.getpixel((200 * 2, 350 * 2))[3] > 0  # the cursor at the click point (window point x 2)
    ring = [img.getpixel((200 * 2 + dx, 350 * 2)) for dx in range(20, 70)]
    assert any(p[3] > 0 for p in ring)
    beside = O.layout(m.window, beside=True)
    img2 = O.render(m.frame(beside, 10.0), scale=2.0)
    assert img2.size == (int(O.BESIDE_W * 2), 1540)


def test_render_cli_writes_a_png_from_a_session(tmp_path):
    from PIL import Image

    s = tmp_path / "session"
    s.mkdir()
    (s / "latency.jsonl").write_text(json.dumps({"seq": 1, "kind": "periodic", "tick": 600, "think_ms": 3.0}) + "\n")
    (s / "decision.jsonl").write_text("\n".join(json.dumps(r) for r in (
        {"type": "header", "compute": {}}, _decision(600))) + "\n")
    (s / "actuation.jsonl").write_text(json.dumps(_act_row(600, "PlaceTower", "PlaceTower(tower='Dart', x=1, y=2)",
                                                           dry_run=True)) + "\n")
    bg = tmp_path / "bg.png"
    Image.new("RGB", (2178, 1540), (40, 120, 40)).save(bg)
    out = tmp_path / "frame.png"
    printed: list[str] = []
    rc = O.main(["--session", str(s), "--state", "logs", "--input-name", "off", "--screen-name", "off",
                 "--render", str(out), "--background", str(bg)], out=printed.append)
    assert rc == 0 and out.is_file()
    info = json.loads(printed[-1])
    assert info["size"] == [3070, 1540] and info["panels"]["decision"] >= 5 and info["timeline"] >= 1
    with Image.open(out) as im:
        assert im.size == (3070, 1540) and im.getpixel((20, 1500))[:3] == (40, 120, 40)


# ------------------------------------------------------------------------------------------------------------------
# the arena run's session folder (live.run arena --session-dir)
# ------------------------------------------------------------------------------------------------------------------
E10_SESSION = "game_data/live_sessions/e10_match1"
EMPTY_BOARD = ("armed none; break:9xBlueSpaced1|allout:broken (10 failing) -> fix new:TackShooter $280 held=False "
               "[empty-board: no tower pops Blue (no tower)] [classes hold_by:2 preempt:8]")
READING_MD = """<!-- written by `bloonsim.live.run arena` at the end of session s1, 2026-11-03 01:00:00Z -->

> Automatic reading of session folder `x` with the trace `m.btrace` (the newest in traces/validation/).

## 6. Classification

The fatal moment: **leak00** (round 1, 0:26, lost 150, died). Class: **actuation**.

* PlaceTower failed

**First fix:** PlaceTower failed: verify failed: tower_placed BombTower at 126.0,210.0: find why.
"""


def _line_rec() -> dict:
    return {"type": "line", "map": "Yellow Stadium", "loadout": ["BombTower", "DartMonkey", "TackShooter"],
            "followed": True, "line": "bomb_dart_tack_yellow", "source": "prolines:pro", "file": "lines/x.json",
            "towers": ["BombTower", "DartMonkey"], "steps": ["0:place:BombTower"]}


def _think(tick: int, answer: str, role: str = "threat") -> dict:
    return {"answer": answer, "kind": "threat", "role": role, "tick": tick, "query_id": f"{role}@{tick}"}


def test_session_dir_names_first_and_explicit_paths_override(tmp_path):
    import os

    for name in ("lat.jsonl", "act.jsonl", "summary.json", "newer_latency.jsonl", "other_actuation.jsonl"):
        (tmp_path / name).write_text('{"seq": 1}\n' if name.endswith("jsonl") else '{"ended": "x"}')
    os.utime(tmp_path / "lat.jsonl", (1, 1))  # older than the glob match: the exact name still wins
    from bloonsim.decision.declog import JsonlWriter

    with JsonlWriter(tmp_path / "dec.jsonl.gz") as w:
        w.write({"type": "header", "compute": {}})
    sf = O.SessionFiles(tmp_path, actuation=str(tmp_path / "other_actuation.jsonl"))
    assert sf.path("latency") == tmp_path / "lat.jsonl" and sf.path("decision") == tmp_path / "dec.jsonl.gz"
    assert sf.path("actuation") == tmp_path / "other_actuation.jsonl"  # the explicit argument
    assert sf.path("summary") == tmp_path / "summary.json" and sf.path("reading") is None
    assert sorted(sf.resolve()) == ["actuation", "decision", "latency"]
    got = sf.poll()
    assert got["latency"] == [{"seq": 1}] and got["decision"][0]["type"] == "header"
    a = O.build_parser().parse_args(["--session", str(tmp_path), "--decision-log", str(tmp_path / "d.jsonl")])
    assert a.session == str(tmp_path) and a.decision_log == str(tmp_path / "d.jsonl")


def test_gzip_decision_log_is_tailed_while_the_run_writes_it(tmp_path):
    from bloonsim.decision.declog import JsonlWriter

    p = tmp_path / "dec.jsonl.gz"
    t = O.JsonlTail(p)
    w = JsonlWriter(p)
    w.write({"type": "header", "compute": {}})
    w.write(_line_rec())  # no flush of its own: rides along with the next decision
    assert [r["type"] for r in t.poll()] == ["header"]
    w.write(_decision(600))
    assert [r["type"] for r in t.poll()] == ["line", "decision"]
    assert t.poll() == []
    w.write(_decision(700))
    got = t.poll()
    assert [r["ids"]["tick"] for r in got] == [700]
    w.close()
    w2 = JsonlWriter(p, append=True)  # an appended run: a second gzip member
    w2.write(_decision(800))
    w2.close()
    assert [r["ids"]["tick"] for r in t.poll()] == [800] and not t.restarted
    w3 = JsonlWriter(p)  # a new run rewrote it
    w3.write({"type": "header", "compute": {}})
    w3.close()
    assert [r["type"] for r in t.poll()] == ["header"] and t.restarted


def test_line_pick_and_threat_verdict_in_the_decision_panel():
    m = O.OverlayModel(clock=Clock(50.0))
    m.on_decision_record({"type": "header", "compute": {}})
    m.on_decision_record(_decision(600))
    lines = [t for t, _l in m.decision_panel(50.0).lines]
    assert not any(t.startswith(("line: ", "verdict ")) for t in lines)  # no line record, no think: no rows
    assert any(t.startswith("bought: place:Dart") for t in lines)  # the table's own line row
    m.on_decision_record(_line_rec())
    m.on_decision_record(_decision(1922, thinks=[_think(1922, "armed none; break:13xBlueSpaced1|allout:broken (8 "
                                                              "failing) -> fix new:BombTowe $550 held=False "
                                                              "[classes preempt:8]")]))
    p = m.decision_panel(50.0, width_chars=200)
    lines = [t for t, _l in p.lines]
    assert "line: bomb_dart_tack_yellow (prolines:pro)" in lines
    v = next((t, lvl) for t, lvl in p.lines if t.startswith("verdict "))
    assert v == ("verdict threat@1922: fix new:BombTowe $550 held=False | break:13xBlueSpaced1|allout:broken "
                 "(8 failing) [classes preempt:8]", "alert")
    # the newest threat / event think wins; an empty-board buy is visible first, cut to the panel width
    m.on_decision_record(_decision(2700, thinks=[_think(2652, EMPTY_BOARD), _think(2410, "armed none; safe")]))
    lay = O.layout(O.WindowGeom(0, 0, 1089, 770))
    n = O.panel_chars(lay)
    v, lvl = next(x for x in m.decision_panel(50.0, width_chars=n).lines if x[0].startswith("verdict "))
    assert v.startswith("verdict threat@2652: EMPTY-BOARD BUY new:TackShooter $280 (no tower pops Blue (no tower)) | "
                        "break:9xBlue") and lvl == "alert"
    assert len(v) <= 2 * n and 55 <= n <= 75  # two strip lines at most
    assert O.render(m.frame(lay, 50.0, live=False)).size == (3070, 1540)
    assert any(e.text == "empty-board buy (threat@2652)" and e.level == "alert" for e in m.timeline)
    m.on_decision_record(_decision(2900, thinks=[_think(2896, "armed buy:new:BombTowe; safe", role="event")]))
    assert ("verdict event@2896: safe; armed buy:new:BombTowe", "ok") in m.decision_panel(50.0).lines
    fr = m.frame(lay, 50.0, live=False)
    assert any(t.startswith("verdict event@2896") for t, _l in fr.panels[1].lines)
    m.on_decision_record({"type": "header", "compute": {}})  # a new match: both cleared
    assert m.line_pick is None and m.verdict is None


def test_compact_verdict_puts_the_fix_first():
    assert O.compact_verdict("armed none; break:9xBlueSpaced1|allout:broken (10 failing) -> no fix [rush event t2896]"
                             " [classes field:1 preempt:8]") == (
        "no fix [rush event t2896] | break:9xBlueSpaced1|allout:broken (10 failing) [classes field:1 preempt:8]",
        "alert")
    assert O.compact_verdict("armed none; unresolved (3 of 9 plans unjudged: budget)")[1] == "warn"


def test_reading_md_class_and_first_fix_in_the_state_panel(tmp_path):
    a = O.build_parser().parse_args(["--session", str(tmp_path), "--state", "logs", "--input-name", "off",
                                     "--screen-name", "off", "--trace-dir", str(tmp_path)])
    clk = Clock(0.0)
    ov = O.Overlay(a, clock=clk)
    ov.poll(0.0)
    assert ov.model.reading is None and not any(t.startswith("reading") for t, _l in ov.model.state_panel(0.0).lines)
    (tmp_path / "reading.md").write_text(READING_MD)
    clk.t = 1.5
    ov.poll(1.5)
    lines = ov.model.state_panel(1.5).lines
    assert lines[0] == ("reading: class actuation", "alert")
    assert lines[1] == ("first fix: PlaceTower failed: verify failed: tower_placed BombTower at 126.0,210.0: find "
                        "why", "warn")
    assert any(e.text == "reading.md written: class actuation" for e in ov.model.timeline)
    ov.close()
    assert O.parse_reading("> The reading failed: ValueError: no trace\n")["error"] == "ValueError: no trace"
    m = O.OverlayModel(clock=Clock(0.0))
    m.on_reading({**O.parse_reading("## 6. Classification\n\nNothing to classify: no life lost.\n"), "path": "r"})
    assert m.state_panel(0.0).lines[0] == ("reading: no life lost (nothing to classify)", "ok")


def _e10_session() -> Path | None:
    here = Path(O.__file__).resolve().parents[2]
    for root in (here, *here.parents[:2]):  # the checkout, or the main repo above wt/<branch>
        d = root / E10_SESSION
        if (d / "dec.jsonl.gz").is_file():
            return d
    return None


@pytest.mark.skipif(_e10_session() is None, reason="the E10 match 1 session folder is not on this machine")
def test_render_the_e10_match1_session_folder(tmp_path):
    from PIL import Image

    s = _e10_session()
    out = tmp_path / "e10.png"
    printed: list[str] = []
    rc = O.main(["--session", str(s), "--state", "logs", "--input-name", "off", "--screen-name", "off",
                 "--trace-dir", str(tmp_path), "--render", str(out)], out=printed.append)
    assert rc == 0 and out.is_file()
    info = json.loads(printed[-1])
    assert {k: Path(v).name for k, v in info["logs"].items()} == {"latency": "lat.jsonl", "decision": "dec.jsonl.gz",
                                                                  "actuation": "act.jsonl"}
    assert info["decisions"] > 0 and info["actions"] > 0 and info["verdict"]
    assert info["reading"] == "actuation"
    with Image.open(out) as im:
        assert im.size == (3070, 1540)


def test_overlay_poll_feeds_the_model_from_all_sources(tmp_path):
    drain, seg = _ring()
    a = O.build_parser().parse_args(["--session", str(tmp_path), "--state", "logs", "--input-name", "off",
                                     "--screen-name", "off", "--trace-dir", str(tmp_path)])
    clk = Clock(0.0)
    ov = O.Overlay(a, clock=clk, window_finder=lambda: {"x": 5, "y": 6, "w": 1089, "h": 770, "id": 3})
    ov.input = O.InputTap(buf=drain.buf, offset_s=0.0)
    ov.poll(0.0)
    (tmp_path / "latency.jsonl").write_text(json.dumps({"seq": 1, "kind": "periodic", "tick": 60}) + "\n")
    seg.issue(inproc.MOVE, 300, 300, now_ns=1 * NS)
    drain.tick(1 * NS)
    clk.t = 1.5
    ov.poll(1.5)
    m = ov.model
    assert m.window.x == 5 and m.latency_n == 1 and m.cursor == (300.0, 300.0)
    ov.close()
