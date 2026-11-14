"""[live-send-replay] A planted decision log of sends replayed through the live actuator chain on the tablet layout.

E10 match 1 (``game_data/live_sessions/e10_match1``) refused its 19 RedGroup1 sends as ``pending: send_panel``. The
arena send panel is measured now (``screen.layout.tablet_layout``: ``send:<set>`` cells on 4 pages, the chevrons,
the camo / regrow toggles). These tests replay planted actuation rows (tick, round, send) the way ``live.run
replay`` drives the actuator (``build_actuator``, synchronous, ``DryRunBackend``) and check the clicks: right
chevron x page, the set's cell, left chevron x page; and the toggle guard: a toggle still locked at the
Observation's round (camo 12, regrow 8) is never clicked, a send that wants it on is a game-rule rejection
(``modifier_locked``), and the tracker is not flipped by a locked toggle.

No game data, no calibration file: the reference geometry is rebuilt from the layout's constants."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from bloonsim.live.actuate import EventLog, MemoryActionPlanner, ToggleTracker
from bloonsim.live.run import build_actuator
from bloonsim.match.actions import SendBloons
from bloonsim.screen.actuator import DryRunBackend, Timing
from bloonsim.screen.calibrate import Calibration
from bloonsim.screen.geometry import FIELD_W_CANON, FrameGeometry, WindowInfo
from bloonsim.screen.layout import (SEND_CELL_X_PX, SEND_CELL_Y_PX, SEND_TOP, TABLET_REF_FIELD_PX, TABLET_REF_FRAME,
                                    TABLET_REF_PX_PER_CANON, send_page_table, tablet_layout)


def _calibration() -> Calibration:
    """The reference frame's calibration (window at the origin, Retina: window point = frame px / 2)."""
    k = 1.0 / TABLET_REF_PX_PER_CANON
    fx, fy = TABLET_REF_FIELD_PX
    w, h = TABLET_REF_FRAME
    right_x = w - fx - FIELD_W_CANON * TABLET_REF_PX_PER_CANON
    geo = FrameGeometry(k=k, field_origin={"left": (fx * k, fy * k), "right": (right_x * k, fy * k)},
                        frame_size=(w, h), window=WindowInfo(0.0, 0.0, w / 2.0, h / 2.0, 2.0))
    return Calibration(geo, tablet_layout(), "patch", "left")


def _unknown_send(name):
    raise KeyError(name)


#: the real rules' toggle unlock rounds (Rules.CamoUnlockRound / RegenUnlockRound, the arena badges 12 / 8)
GD = SimpleNamespace(rules=SimpleNamespace(camo_unlock_round=12, regen_unlock_round=8, disable_regen_bloons=False,
                                           price_modifier=1.0), send=_unknown_send)


def _obs(tick: int, rnd: int, cash: float = 5000.0):
    return SimpleNamespace(player=0, tick=tick, round=rnd, events=(), send_menu=(), match_over=False,
                           me=SimpleNamespace(cash=cash, powers=()),
                           my_board=SimpleNamespace(map_side="left", towers=()))


def _stamped(obs):
    t = obs.tick / 60.0
    return SimpleNamespace(seq=obs.tick, observation=obs, estimate=SimpleNamespace(observation=obs),
                           t_capture_start=t, t_capture_end=t, t_built=t, t_perceived=t, game_t=t)


def _replay(rows, tracker=None):
    """Plant ``rows`` (dicts: tick, round, bloonset, camo, regrow) as a decision log file, read it back and drive
    the actuator like ``live.run replay --fast``: one frame per row, the row's send submitted on it. Returns the
    actuator, the planner and the clicks per row (window points)."""
    cal = _calibration()
    tracker = tracker or ToggleTracker("off")
    planner = MemoryActionPlanner(cal, GD, ("DartMonkey", "BombTower", "TackTower", "IceTower"), (), Timing(),
                                  tracker=tracker)
    dry = DryRunBackend()
    feed = SimpleNamespace(importer=None, note_results=lambda r: None)
    clock = SimpleNamespace(t=0.0)
    act = build_actuator(feed, planner, dry, dry_run=True, guard=None, log_path=None, stop_file=None,
                         clock=lambda: clock.t, max_rate_s=None, max_actions=None, synchronous=True, verify=False,
                         sleep=lambda s: None)
    log = "\n".join(json.dumps(r) for r in rows)  # the planted log, one JSON row per decision
    per_row = []
    for k, line in enumerate(log.splitlines()):
        r = json.loads(line)
        clock.t = r["tick"] / 60.0
        act.observe(_stamped(_obs(r["tick"], r["round"])))
        n0 = len(dry.log)
        act.submit(SendBloons(r["bloonset"], camo=r.get("camo", False), regrow=r.get("regrow", False)),
                   decision=k, tick=r["tick"], early=False)
        clicks = []
        for ln in dry.log[n0:]:
            p = ln.split()
            if p[0] == "click":
                clicks.append((float(p[-2]), float(p[-1])))
        per_row.append(clicks)
    act.close()
    return act, planner, per_row


def _pt(planner, key):
    x, y = planner.button_pt(key)
    return float(f"{x:.1f}"), float(f"{y:.1f}")


def _cell_window_pt(bloonset):
    """The set's cell from the page table alone (row 0 = the upper row = BloonSets.json Top), in window points."""
    _page, row, col = send_page_table()[bloonset]
    return SEND_CELL_X_PX[col] / 2.0, SEND_CELL_Y_PX[row] / 2.0


# the sets on pages 0, 1 and 2, both rows
PAGED = (("RedGroup1", 0), ("WhiteSpaced1", 0), ("PinkGroup1", 1), ("ZebraSpaced1", 1), ("LeadGroup1", 2),
         ("CeramicSpaced1", 2))


def test_planted_sends_page_there_click_the_cell_and_page_back():
    assert all(send_page_table()[name][0] == page for name, page in PAGED)
    rows = [{"tick": 1000 + 60 * k, "round": 3, "bloonset": name} for k, (name, _p) in enumerate(PAGED)]
    act, planner, clicks = _replay(rows)
    right, left = _pt(planner, "send_page_right"), _pt(planner, "send_page_left")
    for (name, page), got in zip(PAGED, clicks):
        cell = _pt(planner, f"send:{name}")
        assert got == [right] * page + [cell] + [left] * page, name
        assert cell == pytest.approx(_cell_window_pt(name), abs=1.0), name
    # every row planned and "clicked" (dry run): nothing pending, no plan error, no rejection
    s = act.summary()
    assert s["pending"] == {} and s["plan_error_total"] == 0 and s["rejected_total"] == 0
    assert [r["ok"] for r in act.rows] == [True] * len(PAGED)


def test_match1_sends_are_one_click_on_the_upper_left_cell():
    """E10 match 1's 19 sends were all RedGroup1 without modifiers (rounds 2-3): page 0, Top[0] = the upper-left
    cell at window point (701, 683); no chevron, no toggle."""
    assert SEND_TOP[0] == "RedGroup1" and send_page_table()["RedGroup1"] == (0, 0, 0)
    rows = [{"tick": t, "round": 2 if t < 2900 else 3, "bloonset": "RedGroup1"}
            for t in (1679, 1740, 1801, 1861, 2348, 2410, 2470, 2591, 2958, 3019, 3080, 3202, 3570, 3632, 3693,
                      3816, 4184, 4244, 4305)]
    act, planner, clicks = _replay(rows)
    assert len(clicks) == 19 and all(c == [(701.0, 683.0)] for c in clicks)
    assert act.summary()["pending"] == {} and all(r["ok"] for r in act.rows)


def test_locked_toggles_are_never_clicked():
    # round 5: both toggles locked. The tracker (wrongly) believes camo on: a plain send must not click it off
    tracker = ToggleTracker({"camo": True, "regrow": True})
    act, planner, clicks = _replay([{"tick": 600, "round": 5, "bloonset": "RedGroup1"}], tracker)
    camo, regrow = _pt(planner, "toggle:camo"), _pt(planner, "toggle:regrow")
    assert clicks == [[_pt(planner, "send:RedGroup1")]]
    assert tracker.clicks == 0 and tracker.toggles() == {"camo": True, "regrow": True}
    steps = planner.plan(SendBloons("RedGroup1"), SimpleNamespace(observation=_obs(600, 5), hud=None))
    notes = [s.note for s in steps if s.kind == "wait" and "toggle not clicked" in (s.note or "")]
    assert notes == ["camo toggle not clicked: locked until round 12 (round 5)",
                     "regrow toggle not clicked: locked until round 8 (round 5)"]
    # round 8: regrow unlocked (clicked off, then on), camo still locked
    tracker = ToggleTracker("off")
    act, planner, clicks = _replay([{"tick": 900, "round": 8, "bloonset": "RedGroup1", "regrow": True},
                                    {"tick": 960, "round": 8, "bloonset": "PinkGroup1"}], tracker)
    cell_red, cell_pink = _pt(planner, "send:RedGroup1"), _pt(planner, "send:PinkGroup1")
    right, left = _pt(planner, "send_page_right"), _pt(planner, "send_page_left")
    assert clicks == [[regrow, cell_red], [regrow, right, cell_pink, left]]
    assert camo not in clicks[0] + clicks[1] and tracker.toggles() == {"camo": False, "regrow": False}
    # round 12: both unlocked
    act, planner, clicks = _replay([{"tick": 2000, "round": 12, "bloonset": "RedGroup1", "camo": True,
                                     "regrow": True}])
    assert clicks == [[camo, regrow, _pt(planner, "send:RedGroup1")]]


def test_a_send_wanting_a_locked_toggle_is_a_rejection_without_clicks():
    rows = [{"tick": 600, "round": 11, "bloonset": "RedGroup1", "camo": True},
            {"tick": 660, "round": 7, "bloonset": "PinkGroup1", "regrow": True},
            {"tick": 720, "round": 11, "bloonset": "RedGroup1"}]
    act, planner, clicks = _replay(rows)
    assert clicks[0] == [] and clicks[1] == [] and clicks[2] == [_pt(planner, "send:RedGroup1")]
    assert [r["rejected"] for r in act.rows] == ["modifier_locked", "modifier_locked", None]
    assert act.summary()["plan_error_total"] == 0 and "locked until round 12" in act.rows[0]["reason"]


def test_match2_landed_cells_are_the_layout_cells():
    """Arena match 2 (e10_match2: act.jsonl + recorder.log + the trace): the clicks that bought a set at its price
    (cash -25 / -42 / -60 at the click's tick, the wave on the opponent's field the same tick) were the window points
    (701, 683) RedGroup1 x 5, (765, 683) BlueGroup1 x 5, (829, 683) GreenGroup1 x 5: page 0's top row, columns 0-2.
    Page 1 (PinkGroup1 = the right chevron (940.5, 708), (701, 683), the left chevron (650, 710.5)) never met the send
    panel: a BananaFarm's upgrade panel covered it from t8585 on, so the chevron bought path-1 tiers. The planner
    clicks exactly those points."""
    landed = {"RedGroup1": (701.0, 683.0), "BlueGroup1": (765.0, 683.0), "GreenGroup1": (829.0, 683.0)}
    act, planner, clicks = _replay([{"tick": 4000 + 60 * k, "round": 8, "bloonset": n} for k, n in enumerate(landed)])
    assert [c for c in clicks] == [[pt] for pt in landed.values()]
    act, planner, clicks = _replay([{"tick": 11000, "round": 10, "bloonset": "PinkGroup1"}])
    assert clicks == [[(940.5, 708.0), (701.0, 683.0), (650.0, 710.5)]]
    # the overlap that made match 2's clicks buy upgrades: with a tower selected its panel (up:0 / up:1) lies under
    # the send panel's BlueGroup1 cell and the right chevron
    cal = planner.calib

    def inside(key, pt):
        x, y, w, h = cal.resolved.button(key)
        (x0, y0), (x1, y1) = cal.geometry.canon_to_screen(x, y), cal.geometry.canon_to_screen(x + w, y + h)
        return x0 <= pt[0] <= x1 and y0 <= pt[1] <= y1

    assert inside("up:0", landed["BlueGroup1"]) and inside("up:1", (940.5, 708.0))


def _send_check(bs: str, tick: int, cash: float, menu=()):
    log = EventLog()
    planner = MemoryActionPlanner(_calibration(), GD, (), (), Timing(), tracker=ToggleTracker("off"), events=log)
    obs = _obs(tick, 8, cash)
    obs.send_menu = menu
    return log, planner.memory_check(SendBloons(bs), SimpleNamespace(observation=obs, events=log, hud=None))


def _poll(chk, log, ticks):
    """Run the predicate on one frame per tick (the verify loop's frames); True when it passed."""
    return any(chk(SimpleNamespace(observation=SimpleNamespace(player=0, tick=t), events=log)) for t in ticks)


def test_send_predicate_on_planted_frames_shaped_like_match2():
    """The ring as the importer turns it into events, shaped like match 2's first landed send (t1602 plan, click at
    t1610: cash 210 -> 185 and RedGroup1's wave on the opponent's field both at t1611, event tick 1610) passes; a
    no-op click (match 2's 13 GreenGroup1 clicks at (829, 683) under the Engineer's panel: no event at all) fails
    within the window; a click that bought an upgrade instead (t4399: Engineer path 0 tier 1, $500) fails and says
    what memory saw."""
    from bloonsim.match.events import Event, EventKind

    menu = (SimpleNamespace(bloonset="RedGroup1", cost=25.0, camo_cost=None, regrow_cost=None),)
    log, chk = _send_check("RedGroup1", 1602, 210.0, menu)
    assert not _poll(chk, log, range(1602, 1611))  # before the click: nothing
    log.extend([Event(EventKind.SEND_QUEUED, 1610, 0, 1, {"bloonset": "RedGroup1", "camo": False, "regrow": False})])
    assert _poll(chk, log, (1611,))
    assert chk.info["event_tick"] == 1610 and chk.info["price"] == 25.0 and chk.info["cash_at_plan"] == 210.0
    assert chk.mismatch is None and chk.effect()["bloonset"] == "RedGroup1"
    # a wave of another set (a click on the wrong cell) does not verify it, and is named
    log, chk = _send_check("PinkGroup1", 10560, 2500.0)
    log.extend([Event(EventKind.SEND_QUEUED, 10571, 0, 1, {"bloonset": "RedGroup1", "camo": False, "regrow": False})])
    assert not _poll(chk, log, range(10560, 10632))
    assert chk.info["seen_meanwhile"] == ["t10571 send_queued RedGroup1"]
    # the opponent's own send to us is not ours
    log, chk = _send_check("RedGroup1", 2000, 500.0)
    log.extend([Event(EventKind.SEND_QUEUED, 2005, 1, 0, {"bloonset": "RedGroup1", "camo": False, "regrow": False})])
    assert not _poll(chk, log, range(2000, 2061)) and "seen_meanwhile" not in chk.info
    # no-op click: no event, a full second of frames
    log, chk = _send_check("GreenGroup1", 6560, 929.6)
    assert not _poll(chk, log, range(6560, 6634)) and "seen_meanwhile" not in chk.info
    # the send click bought the selected Engineer's upgrade
    log, chk = _send_check("BlueGroup1", 4385, 748.6)
    log.extend([Event(EventKind.TOWER_UPGRADED, 4398, 0, 0, {"tower_id": 445, "path": 0, "tier": 1, "cost": 500.0})])
    assert not _poll(chk, log, range(4385, 4460))
    assert chk.info["seen_meanwhile"] == ["t4398 tower_upgraded 445 path 0 tier 1 $500"]


MATCH2 = (Path(__file__).resolve().parents[2] / "game_data" / "live_sessions" / "e10_match2" / "traces" / "validation"
          / "btdb_20261103_153445_frozen_river_Arena_m1.btrace")
if not MATCH2.is_file():  # a worktree: the session data lives in the main checkout only
    MATCH2 = Path(__file__).resolve().parents[4] / MATCH2.relative_to(Path(__file__).resolve().parents[2])


def test_send_predicate_judged_by_the_match2_trace():
    """The real trace through the importer (events from the frames, as live): the predicate planned on the frame
    before each click and polled for one second of frames after it. Landed: RedGroup1 clicked at t1610 (decision
    t1602). Not landed: BlueGroup1 clicked at t4399 (decision t4385) bought the selected Engineer's path-0 tier;
    GreenGroup1 clicked at t6573 (decision t5956) did nothing; PinkGroup1's right chevron at t10571 (decision
    t10373) bought the selected BananaFarm's path-1 tier. Also the accidental GlueGunner sale (t3974, value 260):
    the shop:3 click at (403, 687.5) hit the selected GlueGunner's Sell."""
    if not MATCH2.is_file():
        pytest.skip(f"{MATCH2} not present (live session data is git-ignored)")
    from bloonsim.live.importer import Importer, LiveContext, snapshots_of
    from bloonsim.trace import dataset as DS

    tc = DS.open_context(MATCH2)
    imp = Importer(LiveContext.from_trace_context(tc))
    log = EventLog()
    cases = {1609: ("RedGroup1", 210.0, True), 4398: ("BlueGroup1", 748.6, False),
             6572: ("GreenGroup1", 929.6, False), 10570: ("PinkGroup1", 2502.5, False)}
    open_: list = []
    results = {}
    seen_events = 0
    for snap in snapshots_of(tc.trace.frames()):
        imp.update(snap)
        evs = imp.ms.events.events
        log.extend(evs[seen_events:])
        seen_events = len(evs)
        t = int(snap.tick)
        if t in cases:
            bs, cash, _want = cases[t]
            planner = MemoryActionPlanner(_calibration(), GD, (), (), Timing(), tracker=ToggleTracker("off"),
                                          events=log)
            open_.append((t, planner.memory_check(SendBloons(bs), SimpleNamespace(observation=_obs(t, 8, cash),
                                                                                   events=log, hud=None))))
        for t0, chk in list(open_):
            if chk(SimpleNamespace(observation=SimpleNamespace(player=0, tick=t), events=log)):
                results[t0] = chk
                open_.remove((t0, chk))
            elif t > t0 + 61:  # the 1 s window
                results[t0] = chk
                open_.remove((t0, chk))
        if t > 10640:
            break
    assert {t0: c.passed for t0, c in results.items()} == {t0: want for t0, (_b, _c, want) in cases.items()}
    assert results[1609].info["event_tick"] == 1610
    assert any("tower_upgraded" in s and "path 0 tier 1 $500" in s for s in results[4398].info["seen_meanwhile"])
    assert "seen_meanwhile" not in results[6572].info
    assert any("tower_upgraded" in s and "path 1 tier 1 $250" in s for s in results[10570].info["seen_meanwhile"])
    sold = [e for e in evs if getattr(e.kind, "value", e.kind) == "tower_sold" and int(e.tick) == 3974]
    assert len(sold) == 1 and sold[0].data["type"] == "GlueGunner" and sold[0].data["value"] == 260


# ---------------------------------------------------------------------------------------------------------------
# the tower-panel guard (planted memscreen states)
# ---------------------------------------------------------------------------------------------------------------
HUD = ("CGameScreen", "CGameHudScreen_Tablet", "CTowerSelectionScreen_Tablet", "CBloonSpawningScreen_Tablet",
       "CCannedChatScreen", "CInGameBorders")
PANEL = HUD[:4] + ("CTowerUpgradeScreen_Tablet",) + HUD[4:]


class _Client(DryRunBackend):
    """A dry-run backend that plays the client's panel: a field click selects (places / selects a tower: the panel
    opens), Escape closes it; ``classes()`` is the planted memscreen read (the top screen's subtree)."""

    def __init__(self, panel: bool = False, field_selects: bool = True) -> None:
        super().__init__()
        self.panel = panel
        self.field_selects = field_selects
        self.field_x = 640.0  # window points left of this are our field (the send panel starts at x 635)

    def click(self, x: float, y: float, button: str = "left") -> None:
        super().click(x, y, button)
        if self.field_selects and x < self.field_x and y < 640.0:
            self.panel = True

    def key(self, name: str) -> None:
        super().key(name)
        if name == "escape":
            self.panel = False

    def classes(self):
        return PANEL if self.panel else HUD


def _guarded(client, gd, layout_opts=None, towers=()):
    import threading

    cal = _calibration()
    if layout_opts:
        from dataclasses import replace

        cal.layout = replace(cal.layout, options={**cal.layout.options, **layout_opts})
    planner = MemoryActionPlanner(cal, gd, ("BananaFarm", "GlueGunner", "DartlingGun", "MonkeyEngineer"), (),
                                  Timing(), tracker=ToggleTracker("off"), screen_classes=client.classes,
                                  panel_poll_s=0.01, panel_wait_s=0.05)
    feed = SimpleNamespace(importer=None, note_results=lambda r: None)
    act = build_actuator(feed, planner, client, dry_run=True, guard=None, log_path=None, stop_file=None,
                         clock=__import__("time").monotonic, max_rate_s=None, max_actions=None, synchronous=False,
                         verify=False, sleep=lambda s: None)
    # the frame is stamped on the tick clock (83 s), the actuator runs on time.monotonic: the queue's stale-order
    # rule (decision older than max_order_age_s) would drop every order before planning
    act.executor.max_age_s = None
    obs = _obs(5000, 8)
    obs.my_board.towers = towers
    st = _stamped(obs)
    act.observe(st)

    def run(action):
        n0 = len(client.log)
        t = act.submit(action, decision=1, tick=5000, early=False)
        assert t.done.wait(5.0)
        act.observe(st)
        return client.log[n0:]

    return act, planner, run, threading


def _inputs(lines):
    return [ln for ln in lines if ln.startswith(("click", "key"))]


def test_guard_escape_before_a_send_when_a_tower_panel_is_up(gd):
    from bloonsim.match.actions import PlaceTower

    # the fixed planner: the placement itself ends with Escape (layout place_selects), the send needs no guard
    client = _Client()
    act, planner, run, _ = _guarded(client, gd)
    out = _inputs(run(PlaceTower("MonkeyEngineer", 182.0, 66.0)))
    assert out[-1] == "key escape" and not client.panel
    cell = "click left {:.1f} {:.1f}".format(*planner.button_pt("send:BlueGroup1"))
    assert _inputs(run(SendBloons("BlueGroup1"))) == [cell]
    assert not [r for r in act.rows if r["kind"] == "PanelGuard"]
    # match 2's planner (no deselect after a placement): the Engineer stays selected; the guard presses Escape
    # before the send cell, re-reads the panel gone, then clicks; a PanelGuard row says so
    client = _Client()
    act, planner, run, _ = _guarded(client, gd, {"place_selects": False})
    out = _inputs(run(PlaceTower("MonkeyEngineer", 182.0, 66.0)))
    assert "key escape" not in out and client.panel
    assert _inputs(run(SendBloons("BlueGroup1"))) == ["key escape", cell]
    g = [r for r in act.rows if r["kind"] == "PanelGuard"]
    assert len(g) == 1 and g[0]["ok"] and "CTowerUpgradeScreen_Tablet up before send:BlueGroup1" in g[0]["reason"]
    # a page-1 send: the guard fires on the first click (the right chevron) only
    client.panel = True
    right = "click left {:.1f} {:.1f}".format(*planner.button_pt("send_page_right"))
    out = _inputs(run(SendBloons("PinkGroup1")))
    assert out[:2] == ["key escape", right] and out.count("key escape") == 1 and len(out) == 4
    # a shop click with the panel up (match 2's GlueGunner sale): Escape before the shop card
    client.panel = True
    out = _inputs(run(PlaceTower("BananaFarm", 22.0, 162.0)))
    assert out[0] == "key escape" and out[1] == "click left {:.1f} {:.1f}".format(*planner.button_pt("shop:0"))


def test_guard_quiet_without_a_panel_and_off_without_a_source(gd):
    client = _Client(panel=False)
    act, planner, run, _ = _guarded(client, gd)
    assert _inputs(run(SendBloons("RedGroup1"))) == ["click left 701.0 683.0"]
    assert not [r for r in act.rows if r["kind"] == "PanelGuard"]
    # "auto" never reads the real segment behind a dry-run backend; None = no guard
    client.panel = True
    planner.screen_classes = "auto"
    assert _inputs(run(SendBloons("RedGroup1"))) == ["click left 701.0 683.0"]
    planner.screen_classes = None
    assert _inputs(run(SendBloons("RedGroup1"))) == ["click left 701.0 683.0"]


def test_guard_refuses_an_upgrade_without_the_panel(gd):
    from bloonsim.match.actions import UpgradeTower
    from bloonsim.match.observation import TowerView

    towers = (TowerView(7, "MonkeyEngineer", 182.0, 66.0, 0, 0, "tower", "First", (), 360),)
    # the select click opens the panel: select, up:0, Escape (no guard row)
    client = _Client()
    act, planner, run, _ = _guarded(client, gd, towers=towers)
    up0 = "click left {:.1f} {:.1f}".format(*planner.button_pt("up:0"))
    out = _inputs(run(UpgradeTower(7, 0)))
    assert out[1:] == [up0, "key escape"]
    # the select click missed (no panel): up:0 is refused with the reason, nothing clicked after the select
    client = _Client(field_selects=False)
    act, planner, run, _ = _guarded(client, gd, towers=towers)
    out = _inputs(run(UpgradeTower(7, 0)))
    assert len(out) == 1 and out[0].startswith("click") and up0 not in out
    row = [r for r in act.rows if r["kind"] == "UpgradeTower"][-1]
    assert not row["ok"] and "PanelGuardError" in row["reason"] and "no tower panel" in row["reason"]
    g = [r for r in act.rows if r["kind"] == "PanelGuard"]
    assert len(g) == 1 and not g[0]["ok"] and "before up:0" in g[0]["reason"]


def test_a_locked_toggle_keeps_its_believed_state_for_the_correction():
    """Our plain wave at round 5 came out without camo: the tracker that believed camo on is corrected to off
    (believed = the state before the send, nothing was clicked), not flipped to on."""
    from bloonsim.match.events import Event, EventKind

    log = EventLog()
    tracker = ToggleTracker({"camo": True, "regrow": False})
    planner = MemoryActionPlanner(_calibration(), GD, (), (), Timing(), tracker=tracker, events=log)
    est = SimpleNamespace(observation=_obs(600, 5), events=log, hud=SimpleNamespace(toggles=tracker.toggles()))
    chk = planner.memory_check(SendBloons("RedGroup1"), est)
    log.extend([Event(EventKind.SEND_QUEUED, 601, 0, 1, {"bloonset": "RedGroup1", "camo": False, "regrow": False})])
    assert chk(SimpleNamespace(observation=SimpleNamespace(player=0, tick=602), events=log))
    assert chk.info["believed"] == {"camo": True, "regrow": False}
    assert tracker.toggles() == {"camo": False, "regrow": False}
