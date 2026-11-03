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
