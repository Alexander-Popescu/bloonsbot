"""The Battles TV session loop (``bloonsim.btv.session`` / ``__main__``; design
docs/live/BATTLES_TV_AUTORECORD_2026-10-25.md sections 1d-1f, 2, 5, 7). No game, no capture, no click.

A fake world stands in for the client: ``FakeProc`` (``GameProcess``: pid / alive / quit), a ``FakeNav`` (the
navigator: a scripted screen state that the clicks move), a ``FakePicker`` (opens "row 0" of a T100 player) and the
recorder: ``recorder.log`` lines in the recorder's own format, a real ``RingWriter`` ring (``bloonsim/live/ring.py``)
and a growing ``.btrace`` file, both fed with the commits of the real Battles TV trace ``mine`` (its first chunks,
the last frame planted with ``over1 = 1``) at speed 50. The session reads them with the real ``FallbackReader``.

Pinned: one fake match is accepted end to end (pick -> recording -> over -> END_GAME -> ended, sidecar, the JSONL
log holds every event, the dataset build + ``--check`` run once); a stalled ring triggers the stall path (paused:
play once; disconnect: dismissed, counted); a dead process triggers one relaunch (and three in a row end the
session); the hard cap quits spectating and keeps the trace; a non-default ruleset (the real ``swamp``
Speed_Bananza trace) is aborted and its partial trace deleted; ``--hours`` and ``--matches`` end the loop; the stop
file ends the session before the next action and refuses a start; ``--armed`` is refused without an approved click
map (no backend, no launch); the competitive-match guard; ``dryrun --phase 0`` launches with ``recorder=False`` and
constructs no input backend and no navigator; ``dryrun --phase 1`` clicks only menu transitions.
"""

from __future__ import annotations

import ast
import itertools
import json
import os
import struct
import threading
import time
import zlib
from pathlib import Path
from typing import Callable

import pytest

from bloonsim.btv import session_recorder as S  # [archive 2026-11-07] was bloonsim.btv.session
from bloonsim.btv.__main__ import main as cli_main
from bloonsim.live import ring as R
from bloonsim.screen.actuator import DryRunBackend
from bloonsim.trace import format as F
from tests.conftest import game_data_path, require_trace, trace_path

MINE = trace_path("battles_tv/btdb_20261017_163720_mine_Arena_m1.btrace")
SWAMP = trace_path("battles_tv/btdb_20261017_164552_swamp_Arena_m1.btrace")
ROOT = Path(__file__).resolve().parents[2]
SPEED = 50.0

_counter = itertools.count()


# ------------------------------------------------------------------------------------------------------------------
# the recorded trace as commits (head chunks, the last complete tick planted with over1)
# ------------------------------------------------------------------------------------------------------------------
def _head(src: Path, n_chunks: int, tmp: Path) -> tuple[bytes, list[tuple[bytes, int, int]]]:
    with src.open("rb") as fh:
        head = fh.read(12)
        (n,) = struct.unpack_from("<I", head, 8)
        hdr = fh.read(n)
        body = bytearray()
        for _ in range(n_chunks):
            h = fh.read(12)
            assert h[:4] == b"CHNK"
            _raw, comp = struct.unpack_from("<II", h, 4)
            body += h + fh.read(comp)
    tmp.write_bytes(head + hdr + bytes(body))
    return hdr, list(R.iter_commits(tmp))


def _plant_over(hdr: bytes, commits: list[tuple[bytes, int, int]]) -> list[tuple[bytes, int, int]]:
    """Cut after the last commit that completes a tick (both slots); in it set ``over1`` in the frame record and
    ``lives = 0`` in the player record (that slot lost)."""
    schemas = F.schema_from_header(json.loads(hdr))
    planted = {F.R_FRAME: "over1", F.R_PLAYER: "lives"}
    sts = {t: (struct.Struct(schemas[t].fmt), list(schemas[t].fields).index(f)) for t, f in planted.items()}
    new_val = {F.R_FRAME: 1, F.R_PLAYER: 0}
    seen: dict[int, set[int]] = {}
    last = None
    for i, (_p, slot, tick) in enumerate(commits):
        if tick:
            seen.setdefault(tick, set()).add(slot)
            if seen[tick] == {0, 1}:
                last = i
    assert last is not None
    out = commits[:last + 1]
    pay, slot, tick = out[-1]
    buf = bytearray()
    off = 0
    while off + 8 <= len(pay):
        t, z, ln = struct.unpack_from("<HHI", pay, off)
        rec = pay[off + 8:off + 8 + ln]
        if t in sts:
            st, i = sts[t]
            vals = list(st.unpack(rec))
            vals[i] = new_val[t]
            rec = st.pack(*vals)
        buf += struct.pack("<HHI", t, z, len(rec)) + rec
        off += 8 + ln
    out[-1] = (bytes(buf), slot, tick)
    return out


@pytest.fixture(scope="module")
def mine(tmp_path_factory):
    hdr, commits = _head(require_trace(MINE), 10, tmp_path_factory.mktemp("heads") / "mine.btrace")
    return hdr, _plant_over(hdr, commits)


@pytest.fixture(scope="module")
def swamp(tmp_path_factory):
    return _head(require_trace(SWAMP), 3, tmp_path_factory.mktemp("heads") / "swamp.btrace")


# ------------------------------------------------------------------------------------------------------------------
# the fake world
# ------------------------------------------------------------------------------------------------------------------
class FakeProc:
    def __init__(self, world: "World") -> None:
        self.world = world
        self.pid = 70000 + len(world.procs)
        self.dead = False
        self.quits = 0

    def alive(self) -> bool:
        return not self.dead

    def quit(self, grace_s: float = 10.0) -> str:
        self.quits += 1
        if not self.dead:
            self.dead = True
            self.world.logline("recorder unloaded")
        return "term"


class World:
    """The client: screen state, recorder log, ring, trace files. ``scenarios``: one per opened replay, of
    ``finish | stall | disconnect | crash | hang | player | stop | rules``."""

    def __init__(self, tmp: Path, ring_name: str, mine, swamp, scenarios, *, write_loaded: bool = True) -> None:
        self.traces = tmp / "traces"
        (self.traces / "battles_tv").mkdir(parents=True)
        self.logpath = self.traces / "recorder.log"
        self.logpath.write_text("[2026-10-17 16:36:05] recorder unloaded\n")  # an older session's tail
        self.ring_name = ring_name
        self.mine, self.swamp = mine, swamp
        self.scenarios = list(scenarios)
        self.write_loaded = write_loaded
        self.state = S.MAIN_MENU
        self.start_state = S.MAIN_MENU  # the screen a launch shows first (NEWS: the panel over the menu)
        self.procs: list[FakeProc] = []
        self.launch_calls: list[bool] = []
        self.writer: R.RingWriter | None = None
        self.index = 0
        self.paused = threading.Event()
        self.left = threading.Event()
        self.shutdown = threading.Event()
        self.threads: list[threading.Thread] = []
        self.ff = False
        self.lock = threading.Lock()

    # recorder
    def logline(self, text: str) -> None:
        with self.lock, self.logpath.open("a") as fh:
            fh.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {text}\n")

    def launch(self, *, recorder: bool) -> FakeProc:
        self.launch_calls.append(recorder)
        p = FakeProc(self)
        self.procs.append(p)
        if self.writer is not None:  # the recorder recreates its ring on load
            self.writer.close(True)
        self.writer = R.RingWriter(self.ring_name, slot_bytes=64 * 1024, n_slots=256) if recorder else None
        if recorder and self.write_loaded:
            self.logline(f"recorder loaded into pid {p.pid} image /x/BTDB-Steam")
            self.logline(f"hooks armed: slide=0x1 every=1 zlevel=1 allow_online=0 dir={self.traces}")
            self.logline(f"ring {self.ring_name} armed (256 x 64 KiB)")
        self.state = self.start_state
        return p

    @property
    def proc(self) -> FakeProc:
        return self.procs[-1]

    def open_replay(self) -> None:
        scen = self.scenarios.pop(0) if self.scenarios else "finish"
        self.index += 1
        self.state = S.SPECTATE_WAIT
        self.left.clear()
        self.paused.clear()
        th = threading.Thread(target=self._play, args=(scen, self.index, self.proc), daemon=True)
        self.threads.append(th)
        th.start()

    def _play(self, scen: str, n: int, proc: FakeProc) -> None:
        if scen == "player":
            self.logline(f"match {n} detected: local_slot=0 spectating=0 online_flag=1 skip_connection=0 ghost=0")
            return
        self.logline(f"match {n} detected: local_slot=-1 spectating=1 online_flag=1 skip_connection=0 ghost=0")
        hdr, commits = self.swamp if scen == "rules" else self.mine
        h = json.loads(hdr)
        h["match"] = {**h["match"], "index": n}
        hb = json.dumps(h).encode()
        path = self.traces / "battles_tv" / f"btdb_20261025_1200{n:02d}_mine_Arena_m{n}.btrace"
        fh = path.open("wb")
        fh.write(b"BTDBTRC1" + struct.pack("<I", len(hb)) + hb)
        fh.flush()
        self.logline(f"recording match {n} to {path}")
        time.sleep(0.05)
        w = self.writer
        assert w is not None
        w.begin_match(hb, n)
        self.state = S.SPECTATING
        pending = bytearray()
        k_event = len(commits) // 2
        t0 = time.monotonic()
        k0 = None

        def flush() -> None:
            if pending:
                comp = zlib.compress(bytes(pending), 1)
                fh.write(b"CHNK" + struct.pack("<II", len(pending), len(comp)) + comp)
                fh.flush()
                pending.clear()

        for k, (pay, slot, tick) in enumerate(commits):
            if self.shutdown.is_set() or proc.dead or self.left.is_set():
                break
            if k == k_event and scen != "finish":
                flush()
                if scen == "crash":
                    proc.dead = True
                    fh.close()
                    return
                if scen == "stop":
                    (self.traces / "STOP").touch()
                if scen == "stall":
                    self.paused.set()
                    while self.paused.is_set() and not self.shutdown.is_set():
                        time.sleep(0.01)
                    t0, k0 = time.monotonic(), tick
                if scen in ("disconnect", "hang"):
                    if scen == "disconnect":
                        self.state = S.DISCONNECT
                    self.left.wait(30)
                    break
            if tick:
                if k0 is None:
                    k0 = tick
                due = t0 + (tick - k0) / (60.0 * SPEED)
                rest = due - time.monotonic()
                if rest > 0:
                    time.sleep(rest)
            w.commit(pay, slot, tick, R.uptime_ns())
            pending += pay
            if k % 40 == 39:
                flush()
        flush()
        fh.close()
        if scen in ("finish", "stall", "stop", "rules") and not self.left.is_set() and not proc.dead:
            time.sleep(0.1)
            if scen != "rules":
                self.state = S.END_GAME
            self.left.wait(30)

    def leave(self) -> None:
        if self.writer is not None and not self.left.is_set():
            self.writer.end_match()
            self.logline(f"match {self.index} ended (game objects changed) ticks=1,1 net_ticks=0 ring_commits=1 "
                         f"ring_overflows=0")
        self.left.set()
        self.state = S.MAIN_MENU

    def close(self) -> None:
        self.shutdown.set()
        self.left.set()
        for th in self.threads:
            th.join(10)
        if self.writer is not None:
            self.writer.close(True)
        R.unlink(self.ring_name)


class FakeNav:
    def __init__(self, world: World, shots: Path) -> None:
        self.world = world
        self.shots = shots
        self.clicks: list[tuple[str, str]] = []
        self.typed: list[str] = []
        self.backend = None
        self.detects = 0
        #: the first ``absent`` detections find no window (right after a launch)
        self.absent = 0
        #: True -> the window is gone: every detection raises the capture's RuntimeError (dry run 0, 2026-10-26)
        self.gone: Callable[[], bool] | None = None
        #: how many more times a click that leads to the main menu opens the news panel over it instead
        self.news_on_menu = 0

    def detect(self) -> str:
        self.detects += 1
        if self.absent > 0:
            self.absent -= 1
            raise RuntimeError("the game window is not on screen")
        if self.gone is not None and self.gone():
            raise RuntimeError("window 60723 is not on screen")
        return self.world.state

    def click(self, state: str, button: str) -> bool:
        w = self.world
        assert w.state == state, (w.state, state, button)
        self.clicks.append((state, button))
        nxt = {(S.MAIN_MENU, "battles_tv"): S.REPLAY_LIST, (S.MAIN_MENU, "leaderboards"): S.LEADERBOARD,
               (S.LEADERBOARD, "back"): S.MAIN_MENU, (S.REPLAY_LIST, "back"): S.MAIN_MENU,
               (S.LEADERBOARD, "row[0]"): S.PLAYER_STATS, (S.PLAYER_STATS, "back"): S.LEADERBOARD,
               (S.SPECTATING, "home"): S.POPUP, (S.NEWS, "back"): S.MAIN_MENU}.get((state, button))
        if nxt == S.MAIN_MENU and state != S.NEWS and self.news_on_menu > 0:
            self.news_on_menu -= 1
            nxt = S.NEWS
        if nxt is not None:
            w.state = nxt
        elif state == S.REPLAY_LIST and button.startswith("row["):
            w.open_replay()
        elif (state, button) in ((S.POPUP, "yes"), (S.END_GAME, "home"), (S.DISCONNECT, "ok")):
            w.leave()
        elif (state, button) == (S.SPECTATING, "play"):
            w.paused.clear()
        elif (state, button) == (S.SPECTATING, "fast_forward"):
            w.ff = True
        return True

    def back(self) -> None:
        self.clicks.append(("?", "escape"))

    def screenshot(self, tag: str) -> str:
        p = self.shots / f"{len(self.clicks):03d}_{tag}.png"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"png")
        return str(p)

    def type_text(self, text: str) -> None:
        self.typed.append(text)

    def key(self, name: str) -> None:
        self.typed.append(f"<{name}>")


class FakePicker:
    def __init__(self, picks: int = 99) -> None:
        self.picks = picks
        self.boards: list[str] = []
        self.marked: list[str] = []

    def refresh_board(self, nav, board):
        self.boards.append(board)
        nav.click(S.MAIN_MENU, "leaderboards")
        nav.click(S.LEADERBOARD, "back")
        return [{"rank": 1, "name": "ProOne"}, {"rank": 2, "name": "ProTwo"}]

    def pick(self, nav, route):
        if self.picks <= 0:
            return None
        self.picks -= 1
        nav.click(S.MAIN_MENU, "battles_tv")
        nav.click(S.REPLAY_LIST, "row[0]")
        return {"t100_player": "ProOne", "rank": 1, "board": "global", "board_date": "2026-10-25",
                "opponent": "Someone", "picked_via": "B2", "row_text": f"ProOne vs Someone {self.picks}",
                "replay_kind": "recorded"}

    def mark_recorded(self, pick, outcome):
        self.marked.append(outcome)


def _approved_map(path: Path, approved=True, by="approved after D2 by the user") -> Path:
    d = {"frame_size": [1024, 768], "states": {"MAIN_MENU": {"battles_tv": {"x": 10, "y": 10, "w": 40, "h": 20},
                                                           "leaderboards": {"x": 60, "y": 10, "w": 40, "h": 20},
                                                           "play_button": {"x": 500, "y": 500, "w": 100, "h": 50}}},
         "denylist": [{"x": 700, "y": 600, "w": 50, "h": 50}]}
    if approved is not None:
        d["approved"] = approved
    if by is not None:
        d["approved_by"] = by
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(d))
    return path


class Rig:
    def __init__(self, tmp: Path, mine, swamp, scenarios, **world_kw) -> None:
        self.ring = f"btvs_{os.getpid()}_{next(_counter)}"
        R.unlink(self.ring)
        self.world = World(tmp, self.ring, mine, swamp, scenarios, **world_kw)
        self.nav = FakeNav(self.world, tmp / "shots")
        self.picker = FakePicker()
        self.dataset_calls: list[list[str]] = []
        self.backends: list[object] = []
        self.navs_built = 0
        self.click_map = _approved_map(tmp / "calib" / "click_map.json")

    def comps(self, **kw) -> S.Components:
        def nav_factory(backend, log):
            self.navs_built += 1
            self.nav.backend = backend
            return self.nav

        def backend_factory(gate):
            assert gate.ok
            b = DryRunBackend()
            self.backends.append(b)
            return b

        def dataset(argv):
            self.dataset_calls.append(list(argv))
            return 0

        base = dict(launcher=self.world.launch, preconditions=lambda rec: [], navigator_factory=nav_factory,
                    picker=self.picker, feed_opener=S.default_feed_opener(self.ring), dataset=dataset,
                    backend_factory=backend_factory)
        base.update(kw)
        return S.Components(**base)

    def cfg(self, **kw) -> S.SessionConfig:
        c = S.SessionConfig(traces=self.world.traces, click_map=self.click_map, ring_name=self.ring, armed=True,
                            matches=1, min_round=1, poll_hz=20.0, stall_s=0.6, rules_abort_s=1.0, max_match_s=30.0,
                            end_screen_wait_s=5.0, ended_wait_s=5.0, complete_quiet_s=0.2, unloaded_wait_s=0.3,
                            crash_wait_s=0.05, recorder_wait_s=1.5, menu_wait_s=2.0, detect_every_s=0.05,
                            min_click_gap_s=0.0, click_jitter_s=0.0, log_path=self.world.traces.parent / "s.jsonl")
        for k, v in kw.items():
            setattr(c, k, v)
        return c

    def run(self, **kw) -> tuple[dict, S.Session]:
        comps_kw = kw.pop("comps", {})
        sess = S.Session(self.cfg(**kw), self.comps(**comps_kw))
        return sess.run(), sess


@pytest.fixture
def rig_factory(tmp_path, mine, swamp):
    rigs: list[Rig] = []

    def make(scenarios=("finish",), **world_kw) -> Rig:
        r = Rig(tmp_path / f"r{len(rigs)}", mine, swamp, scenarios, **world_kw)
        rigs.append(r)
        return r

    yield make
    for r in rigs:
        r.world.close()


def _kinds(sess: S.Session) -> list[str]:
    return [r["kind"] for r in sess.log.rows]


def _jsonl(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text().splitlines()]


# ------------------------------------------------------------------------------------------------------------------
# the happy path
# ------------------------------------------------------------------------------------------------------------------
def test_one_fake_match_is_accepted(rig_factory):
    rig = rig_factory(["finish"])
    summary, sess = rig.run()
    assert summary["exit"] == S.EXIT_OK and summary["useful"] == 1 and summary["matches"] == 1, summary
    assert summary["end"] == "1 useful matches"
    (m,) = sess.log.kinds("match")
    res = m["result"]
    assert res["outcome"] == "finished" and res["ended_by"] == "lives" and res["useful"], res
    assert res["winner"] in (0, 1) and min(res["lives"].values()) == 0
    assert res["posthoc"]["useful"] and res["posthoc"]["group"] == "Arena/Default", res["posthoc"]
    assert res["ruleset"] == "Default" and res["mode"] == "Arena" and res["tick_gaps"] == 0 and res["ticks"] > 500
    assert res["ring_ended"] and res["log_ended"] and res["complete"]
    # the picker's per-match row
    assert (m["t100_player"], m["rank"], m["board"], m["picked_via"]) == ("ProOne", 1, "global", "B2")
    # the clicks: board, list, row, the post-match home
    assert rig.nav.clicks == [(S.MAIN_MENU, "leaderboards"), (S.LEADERBOARD, "back"), (S.MAIN_MENU, "battles_tv"),
                              (S.REPLAY_LIST, "row[0]"), (S.END_GAME, "home")]
    # sidecar next to the trace
    trace = Path(res["trace"])
    side = json.loads(trace.with_suffix(".meta.json").read_text())
    assert (side["t100_player"], side["rank"], side["board"], side["picked_via"]) == ("ProOne", 1, "global", "B2")
    assert side["session_id"] == sess.session_id
    # one launch with the recorder, quit at the end, the dataset build and --check once each
    assert rig.world.launch_calls == [True] and rig.world.proc.quits == 1
    assert rig.dataset_calls == [[], ["--check"]]
    assert summary["recorder_unloaded"] is True and rig.picker.marked == ["finished"]
    # the JSONL log holds every event, in order
    rows = _jsonl(sess.cfg.log_path)
    kinds = [r["kind"] for r in rows]
    assert rows == json.loads(json.dumps(sess.log.rows, default=str))
    for k in ("session_start", "gate", "launch", "launched", "recorder", "state", "click", "board", "pick",
              "sidecar", "recording", "setup", "trace_complete", "match", "quit", "dataset", "summary"):
        assert k in kinds, k
    assert kinds.index("pick") < kinds.index("recording") < kinds.index("match") < kinds.index("dataset")
    events = [r["event"] for r in rows if r["kind"] == "recorder"]
    for e in ("loaded", "armed", "ring_armed", "match_detected", "recording", "ended", "unloaded"):
        assert e in events, (e, events)
    assert Path(sess.cfg.log_path).with_suffix(".summary.json").is_file()


def test_two_matches_end_on_matches(rig_factory):
    rig = rig_factory(["finish", "finish"])
    summary, sess = rig.run(matches=2)
    assert summary["useful"] == 2 and summary["end"] == "2 useful matches" and len(summary["traces"]) == 2
    assert rig.dataset_calls == [[], ["--check"]]


def test_min_round_rejects_a_short_match(rig_factory):
    rig = rig_factory(["finish"])
    summary, sess = rig.run(min_round=12, max_attempts=1)
    (m,) = sess.log.kinds("match")
    assert not m["result"]["useful"] and "final round" in m["result"]["verdict"]
    assert summary["useful"] == 0 and summary["end"].startswith("1 attempts")


def test_hours_end_the_loop(rig_factory):
    rig = rig_factory(["finish"])
    summary, sess = rig.run(matches=None, hours=1e-9)
    assert summary["end"] == "1e-09 h elapsed" and summary["matches"] == 0
    assert rig.dataset_calls == [[], ["--check"]] and rig.world.proc.quits == 1


def test_ff_trial_fast_forwards_the_second_match(rig_factory):
    rig = rig_factory(["finish", "finish"])
    summary, sess = rig.run(matches=2, ff_trial=True)
    ms = sess.log.kinds("match")
    assert [m["result"]["ff"] for m in ms] == [False, True] and summary["useful"] == 2
    assert (S.SPECTATING, "fast_forward") in rig.nav.clicks and rig.world.ff
    assert ms[1]["result"]["channel"] == "file" and ms[1]["result"]["tick_gaps"] == 0


# ------------------------------------------------------------------------------------------------------------------
# stall, disconnect, crash, hard cap, rules
# ------------------------------------------------------------------------------------------------------------------
def test_stalled_ring_paused_replay_is_played_once(rig_factory):
    rig = rig_factory(["stall"])
    summary, sess = rig.run()
    (m,) = sess.log.kinds("match")
    assert m["result"]["outcome"] == "finished" and m["result"]["stalls"] == 1 and m["result"]["play_clicks"] == 1
    assert rig.nav.clicks.count((S.SPECTATING, "play")) == 1 and summary["stalls"] == 1
    assert sess.log.kinds("stall")[0]["state"] == S.SPECTATING


def test_stall_on_disconnect_is_dismissed_and_counted(rig_factory):
    rig = rig_factory(["disconnect"])
    summary, sess = rig.run(max_attempts=1)
    (m,) = sess.log.kinds("match")
    assert m["result"]["outcome"] == "disconnected" and (S.DISCONNECT, "ok") in rig.nav.clicks
    assert summary["rejected"] == {"disconnected": 1} and summary["useful"] == 0


def test_dead_process_triggers_one_relaunch(rig_factory):
    rig = rig_factory(["crash", "finish"])
    summary, sess = rig.run()
    assert rig.world.launch_calls == [True, True] and summary["crashes"] == 1 and summary["relaunches"] == 1
    outcomes = [m["result"]["outcome"] for m in sess.log.kinds("match")]
    assert outcomes == ["crash", "finished"] and summary["useful"] == 1
    k = _kinds(sess)
    assert k.index("crash") < k.index("relaunch") and "relaunch" in k


def test_three_crashes_in_a_row_end_the_session(rig_factory):
    rig = rig_factory(["crash", "crash", "crash"])
    summary, sess = rig.run(matches=5)
    assert summary["end"] == "3 crashes in a row" and summary["crashes"] == 3
    assert len(rig.world.launch_calls) == 3  # the first launch and two relaunches
    assert rig.dataset_calls == [[], ["--check"]]


def test_hard_cap_quits_spectating_and_keeps_the_trace(rig_factory):
    rig = rig_factory(["hang"])
    summary, sess = rig.run(max_match_s=1.0, stall_s=100.0, max_attempts=1)
    (m,) = sess.log.kinds("match")
    assert m["result"]["outcome"] == "hard_cap" and Path(m["result"]["trace"]).is_file()
    assert rig.nav.clicks[-2:] == [(S.SPECTATING, "home"), (S.POPUP, "yes")]
    assert not m["result"]["deleted"]


def test_non_default_rules_abort_and_delete_the_partial_trace(rig_factory):
    rig = rig_factory(["rules"])
    summary, sess = rig.run(max_attempts=1)
    (m,) = sess.log.kinds("match")
    res = m["result"]
    assert res["outcome"] == "rules_abort" and res["ruleset"] == "Speed_Bananza" and res["deleted"]
    trace = Path(res["trace"])
    assert not trace.exists() and not trace.with_suffix(".meta.json").exists()
    assert (S.SPECTATING, "home") in rig.nav.clicks and (S.POPUP, "yes") in rig.nav.clicks


# ------------------------------------------------------------------------------------------------------------------
# safety: stop file, gates, the competitive-match guard, the recorder check
# ------------------------------------------------------------------------------------------------------------------
def test_stop_file_ends_the_session_before_the_next_action(rig_factory):
    rig = rig_factory(["stop"])
    summary, sess = rig.run()
    assert summary["end"].startswith("stopped") and summary["exit"] == S.EXIT_OK
    k = _kinds(sess)
    stop_at = k.index("stop")
    assert "click" not in k[stop_at:] and (S.END_GAME, "home") not in rig.nav.clicks
    assert rig.world.proc.quits == 1  # quit_on_stop
    assert rig.dataset_calls == [[], ["--check"]]


def test_stop_file_present_refuses_a_start(rig_factory):
    rig = rig_factory()
    (rig.world.traces / "STOP").touch()
    summary, sess = rig.run()
    assert summary["exit"] == S.EXIT_REFUSED and "stop file" in summary["end"]
    assert rig.world.launch_calls == [] and rig.backends == [] and rig.dataset_calls == []


@pytest.mark.parametrize("approved,by", [(None, None), (False, "x"), (True, None), (True, "  ")])
def test_armed_refused_without_an_approved_click_map(rig_factory, approved, by):
    rig = rig_factory()
    _approved_map(rig.click_map, approved=approved, by=by)
    summary, sess = rig.run()
    assert summary["exit"] == S.EXIT_REFUSED and "refusing --armed" in summary["end"]
    assert rig.backends == [] and rig.navs_built == 0 and rig.world.launch_calls == []


def test_missing_click_map_and_unarmed_run_are_refused(rig_factory):
    rig = rig_factory()
    rig.click_map.unlink()
    summary, _ = rig.run()
    assert summary["exit"] == S.EXIT_REFUSED and "no click map" in summary["end"]
    rig2 = rig_factory()
    summary2, _ = rig2.run(armed=False)
    assert summary2["exit"] == S.EXIT_REFUSED and "--armed is required" in summary2["end"]
    assert rig2.backends == [] and rig2.world.launch_calls == []


def test_player_slot_stops_everything(rig_factory):
    rig = rig_factory(["player"])
    summary, sess = rig.run()
    assert summary["exit"] == S.EXIT_SAFETY and "we would be a player" in summary["end"]
    assert rig.world.proc.quits == 1 and summary["matches"] == 0


def test_recorder_missing_quits_and_refuses(rig_factory):
    rig = rig_factory(write_loaded=False)
    summary, sess = rig.run(recorder_wait_s=0.3)
    assert summary["exit"] == S.EXIT_REFUSED and "recorder missing" in summary["end"]
    assert rig.world.proc.quits == 1


def test_click_policy():
    p0, p1, arm = S.ClickPolicy("phase0"), S.ClickPolicy("phase1"), S.ClickPolicy("armed")
    assert p0.refusal(S.MAIN_MENU, "battles_tv")
    assert p1.refusal(S.MAIN_MENU, "battles_tv") is None and p1.refusal(S.LEADERBOARD, "row[7]") is None
    for st, b in [(S.REPLAY_LIST, "row[0]"), (S.SPECTATING, "home"), (S.SPECTATING, "play"), (S.POPUP, "yes"),
                  (S.END_GAME, "home"), (S.MAIN_MENU, "play_button"), (S.MAIN_MENU, "quick_play_button"),
                  (S.MAIN_MENU, "play")]:
        assert p1.refusal(st, b), (st, b)
    assert arm.refusal(S.REPLAY_LIST, "row[3]") is None and arm.refusal(S.SPECTATING, "home") is None
    for st, b in [(S.MAIN_MENU, "quick_play_button"), (S.MAIN_MENU, "join_battle_button"), (S.POPUP, "buy"),
                  (S.MAIN_MENU, "arena_button_2"), (S.MAIN_MENU, "assault_mode_button"), (S.MAIN_MENU, "play"),
                  (S.POPUP, "watch_ad")]:
        assert arm.refusal(st, b), (st, b)
    with pytest.raises(S.ClickRefused):
        arm.check(S.POPUP, "purchase")


def test_guarded_backend(tmp_path):
    stop = S.StopSwitch(tmp_path / "STOP")
    inner = DryRunBackend()
    with pytest.raises(S.ClickRefused):
        S.GuardedBackend(inner, stop, phase="phase0").click(1, 1)
    with pytest.raises(S.ClickRefused):
        S.GuardedBackend(inner, stop, phase="phase0").key("a")
    slept: list[float] = []
    t = [100.0]
    g = S.GuardedBackend(inner, stop, phase="armed", deny_rects=[(10, 10, 20, 20)], min_gap_s=1.0, jitter_s=0.0,
                         max_clicks=2, sleep=lambda s: (slept.append(s), t.__setitem__(0, t[0] + s)),
                         clock=lambda: t[0])
    with pytest.raises(S.ClickRefused, match="denylisted"):
        g.click(15, 15)
    g.click(50, 50)
    g.click(60, 60)
    assert slept == [1.0] and inner.log == ["click left 50.0 50.0", "click left 60.0 60.0"]
    with pytest.raises(S.Disarmed):
        g.click(70, 70)
    with pytest.raises(S.Disarmed):
        g.move(1, 1)
    g2 = S.GuardedBackend(DryRunBackend(), stop, phase="armed", min_gap_s=0, jitter_s=0)
    with pytest.raises(S.ClickRefused):
        g2.key("cmd")
    (tmp_path / "STOP").touch()
    with pytest.raises(S.StopRequested):
        g2.click(1, 1)
    assert g2.inner.log == []


def test_deny_rects_from_the_click_map(tmp_path):
    p = _approved_map(tmp_path / "cm.json")
    rects = S.load_deny_rects(p)
    assert (700.0, 600.0, 50.0, 50.0) in rects and (500.0, 500.0, 100.0, 50.0) in rects and len(rects) == 2


def test_armed_backend_is_built_in_one_place_only():
    with pytest.raises(S.Refused):
        S.armed_backend(S.Gate("armed", False, "not approved"))
    with pytest.raises(S.Refused):
        S.armed_backend(None)  # type: ignore[arg-type]
    for name in ("session.py", "__main__.py"):
        src = (ROOT / "bloonsim" / "btv" / name).read_text()
        assert "QuartzBackend" not in src, name  # btv-inproc: no global-event backend in the auto-recorder at all
        tree = ast.parse(src)
        hits = []
        for fn in ast.walk(tree):
            if isinstance(fn, ast.FunctionDef):
                for node in ast.walk(fn):
                    if (isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", None))
                            == "InProcBackend"):
                        hits.append(fn.name)
        assert hits == (["armed_backend"] if name == "session.py" else []), (name, hits)
    src = (ROOT / "bloonsim" / "btv" / "session.py").read_text()
    body = src.split("def armed_backend", 1)[1].split("\ndef ", 1)[0]
    assert body.index("raise Refused") < body.index("InProcBackend()")
    from bloonsim.btv.inproc import InProcBackend

    b = S.armed_backend(S.Gate("phase1", True, "ok"))
    assert isinstance(b, InProcBackend) and b.coords == "window" and b.pid is None


def test_launch_postures_of_the_real_launcher(monkeypatch, tmp_path):
    """btv-inproc (design 1g): every launch loads the dylib; ``run`` with trace,ring,screen,input, the dry runs with
    screen,input (nothing recorded); the preconditions need the dylib and never Accessibility any more."""
    from bloonsim.btv import process as P
    from bloonsim.screen import backends as B

    seen = []
    monkeypatch.setattr(P, "launch", lambda **kw: seen.append(kw) or "proc")
    cfg = S.SessionConfig(traces=tmp_path / "t", ring_name="btdb_x")
    launch = S._real_launcher(cfg)
    assert launch(recorder=True) == "proc" and launch(recorder=False) == "proc"
    assert [(k["recorder"], k["features"]) for k in seen] == [(True, "trace,ring,screen,input"),
                                                               (True, "screen,input")]
    assert (S.ARMED_FEATURES, S.DRY_FEATURES) == (P.ARMED_FEATURES, P.DRY_FEATURES)
    calls = []
    monkeypatch.setattr(P, "preconditions", lambda rec, **kw: calls.append((rec, kw)) or [])
    monkeypatch.setattr(B, "screen_capture_allowed", lambda: True)
    monkeypatch.setattr(B, "accessibility_allowed", lambda: False)  # not needed any more: no problem reported
    assert S._real_preconditions(cfg)(False) == [] and S._real_preconditions(cfg)(True) == []
    assert [(r, kw["features"]) for r, kw in calls] == [(True, "screen,input"), (True, "trace,ring,screen,input")]
    monkeypatch.setattr(B, "screen_capture_allowed", lambda: False)
    assert S._real_preconditions(cfg)(False) == ["Screen Recording permission not granted (design 6 item 1)"]


class ReadyBackend(DryRunBackend):
    """A dry-run backend with the in-process backend's readiness check and pid binding."""

    coords = "window"

    def __init__(self, ready=(True, "")):
        super().__init__()
        self.ready = ready
        self.aimed: list[int] = []
        self.waits: list[float] = []

    def aim(self, pid):
        self.aimed.append(pid)
        return True

    def wait_ready(self, timeout_s, *, alive=None):
        self.waits.append(timeout_s)
        return self.ready


def test_wait_input_ready_maps_not_ready_and_dormant(tmp_path):
    log = S.SessionLog(tmp_path / "s.jsonl")
    proc = type("P", (), {"pid": 5, "alive": lambda self: True})()
    S.wait_input_ready(DryRunBackend(), proc, log, 1.0)  # no readiness check: passes, nothing logged
    g = S.GuardedBackend(DryRunBackend(), S.StopSwitch(tmp_path / "STOP"), phase="armed")
    S.wait_input_ready(g, proc, log, 1.0)  # a guarded fake: the same
    assert log.rows == []
    S.wait_input_ready(S.GuardedBackend(ReadyBackend(), g.stop, phase="armed"), proc, log, 1.0)
    assert log.rows[-1]["kind"] == "input_ready" and log.rows[-1]["ok"] is True and log.rows[-1]["pid"] == 5
    with pytest.raises(S.HumanNeeded, match="no input segment"):
        S.wait_input_ready(ReadyBackend((False, "no input segment /btdb_input")), proc, log, 1.0)
    with pytest.raises(S.Disarmed, match="dormant"):
        S.wait_input_ready(ReadyBackend((False, "input dormant (a live online match was detected)")), proc, log, 1)


def test_guarded_backend_turns_input_errors_into_session_stops(tmp_path):
    from bloonsim.btv import inproc as I

    class Failing(DryRunBackend):
        def __init__(self, exc):
            super().__init__()
            self.exc = exc

        def click(self, x, y, button="left"):
            raise self.exc

    log = S.SessionLog(tmp_path / "s.jsonl")
    stop = S.StopSwitch(tmp_path / "STOP")
    g = S.GuardedBackend(Failing(I.InputRefused(3, I.NO_WINDOW)), stop, phase="armed", min_gap_s=0, jitter_s=0,
                         log=log)
    with pytest.raises(S.HumanNeeded, match="no window"):
        g.click(1, 1)
    g = S.GuardedBackend(Failing(I.InputRefused(4, I.DORMANT)), stop, phase="armed", min_gap_s=0, jitter_s=0,
                         log=log)
    with pytest.raises(S.Disarmed, match="dormant"):
        g.click(1, 1)
    with pytest.raises(S.Disarmed):  # disarmed for good
        g.move(1, 1)
    assert [r["kind"] for r in log.rows] == ["input_refused", "input_refused"]
    assert [r["result"] for r in log.rows] == [I.NO_WINDOW, I.DORMANT]
    g = S.GuardedBackend(Failing(RuntimeError("something else")), stop, phase="armed", min_gap_s=0, jitter_s=0)
    with pytest.raises(RuntimeError, match="something else"):
        g.click(1, 1)


def test_run_aims_and_waits_for_the_input_segment(rig_factory):
    """Every launch binds the backend (and the capture) to the launched pid and waits for the input segment before
    the first command; a segment that never comes is a human item, a dormant one a safety end; nothing is clicked."""
    rig = rig_factory(["finish"])
    b = ReadyBackend()
    summary, sess = rig.run(comps={"backend_factory": lambda gate: b})
    assert summary["exit"] == S.EXIT_OK and b.aimed == [rig.world.procs[0].pid] and len(b.waits) == 1
    rows = sess.log.rows
    aim = [r for r in rows if r["kind"] == "aim"]
    assert aim and aim[0]["what"] == "input" and aim[0]["pid"] == rig.world.procs[0].pid
    assert [r["features"] for r in rows if r["kind"] == "launch"] == ["trace,ring,screen,input"]
    kinds = [r["kind"] for r in rows]
    assert kinds.index("input_ready") < kinds.index("click")
    for ready, exit_code, word in (((False, "no input segment /btdb_input"), S.EXIT_HUMAN, "not ready"),
                                   ((False, "input dormant"), S.EXIT_SAFETY, "dormant")):
        rig = rig_factory(["finish"])
        summary, sess = rig.run(comps={"backend_factory": lambda gate, r=ready: ReadyBackend(r)})
        assert summary["exit"] == exit_code and word in summary["end"], summary
        assert rig.nav.clicks == [] and rig.world.proc.quits == 1


def test_dryrun_phase1_waits_for_the_input_segment(rig_factory, tmp_path):
    rig = rig_factory()
    cm = tmp_path / "cm.json"
    cm.write_text(json.dumps({"MAIN_MENU": {"leaderboards": {"x": 1, "y": 1, "w": 2, "h": 2},
                                            "battles_tv": {"x": 5, "y": 1, "w": 2, "h": 2}}}))
    b = ReadyBackend((False, "no input segment /btdb_input"))

    def nav_factory(backend, log):
        rig.nav.backend = backend
        return rig.nav

    comps = rig.comps(backend_factory=lambda gate: b, navigator_factory=nav_factory)
    res = S.dryrun_phase1(rig.cfg(click_map=cm, dry_out=tmp_path / "d1"), comps, sleep=lambda s: None)
    assert res["exit"] == S.EXIT_HUMAN and "in-process input not ready" in res["end"]
    assert rig.world.launch_calls == [False] and b.aimed == [rig.world.procs[0].pid] and rig.nav.clicks == []


def test_quartz_screen_is_bound_to_the_launched_pid(monkeypatch):
    from bloonsim.screen import backends as B

    calls = []
    monkeypatch.setattr(B, "find_game_window", lambda hints=B.GAME_OWNER_HINTS, pid=None: calls.append(pid) or
                        {"id": 9})
    monkeypatch.setattr(B, "QuartzCapture", lambda wid: ("cap", wid))
    scr = S._QuartzScreen()
    assert scr.wait_window(1.0) and calls == [None]
    log = S.SessionLog(None)
    assert S.aim_capture(scr, type("P", (), {"pid": 77})(), log) and scr.cap is None and scr.pid == 77
    assert scr.wait_window(1.0) and calls == [None, 77] and scr.cap == ("cap", 9)
    assert log.rows[-1] == {**log.rows[-1], "kind": "aim", "what": "capture", "pid": 77}
    assert not S.aim_capture(scr, None) and not S.aim_capture(object(), type("P", (), {"pid": 1})())


def test_recorder_log_lines():
    for line, want in [
        ("[2026-10-17 16:37:20] match 1 detected: local_slot=-1 spectating=1 online_flag=1 skip_connection=0 ghost=0",
         {"kind": "match_detected", "index": 1, "local_slot": -1, "spectating": 1, "online_flag": 1}),
        ("[x] recording match 2 to /a b/btdb_x_m2.btrace", {"kind": "recording", "index": 2,
                                                            "path": "/a b/btdb_x_m2.btrace"}),
        ("[x] DORMANT: live online match, local_slot=1", {"kind": "dormant"}),
        ("[x] match 3 ended (game objects changed) ticks=1,2", {"kind": "ended", "index": 3}),
        ("[x] recorder unloaded", {"kind": "unloaded"}),
        ("[x] something else", None),
    ]:
        got = S.parse_recorder_line(line)
        if want is None:
            assert got is None
        else:
            assert got is not None and all(got[k] == v for k, v in want.items()), (line, got)
    sample = game_data_path("traces/recorder.log")
    if sample.is_file():
        # (the live log holds raw player names: not always valid UTF-8, and U+0085 is no line end; as RecorderLog.poll)
        text = sample.read_bytes().decode("utf-8", "replace")
        evs = [S.parse_recorder_line(x) for x in text.split("\n")]
        kinds = {e["kind"] for e in evs if e}
        assert {"loaded", "armed", "match_detected", "recording", "setup", "unloaded"} <= kinds
    assert S._R_SETUP == F.R_SETUP


def test_log_tail_starts_at_the_mark(tmp_path):
    p = tmp_path / "recorder.log"
    p.write_text("[a] recorder loaded into pid 1 image x\n")
    t = S.RecorderLogTail(p)
    t.mark()
    assert t.poll() == []
    with p.open("a") as fh:
        fh.write("[b] recorder loaded into pid 2 image x\n[c] hooks ar")
    assert [e["pid"] for e in t.poll()] == [2]
    with p.open("a") as fh:
        fh.write("med: slide=0x1\n")
    assert [e["kind"] for e in t.poll()] == ["armed"]


# ------------------------------------------------------------------------------------------------------------------
# dry runs
# ------------------------------------------------------------------------------------------------------------------
class FakeScreen:
    """``states``: one per grab (the last repeats); ``closed_at``: the grab (0-based) from which the window is gone
    and ``grab`` raises the capture's RuntimeError (``QuartzCapture.grab``, dry run 0 on 2026-10-26)."""

    def __init__(self, states, closed_at=None, error="window 60723 is not on screen"):
        self.states = list(states)
        self.k = 0
        self.closed_at = closed_at
        self.error = error

    def wait_window(self, timeout_s):
        return True

    def grab(self):
        if self.closed_at is not None and self.k >= self.closed_at:
            self.k += 1
            raise RuntimeError(self.error)
        s = self.states[min(self.k, len(self.states) - 1)]
        self.k += 1
        return s  # the "frame" is its state name; the fake detector returns it

    def save(self, frame, path):
        Path(path).write_bytes(b"png")


def test_dryrun_phase0_no_recorder_no_backend_no_click(rig_factory, tmp_path):
    rig = rig_factory()
    learned = []

    def discoverer(state, shot, frame):
        learned.append((state, Path(shot).name, frame))
        return {"MAIN_MENU": ["battles_tv", "leaderboards"]}

    def no_backend(gate):
        raise AssertionError("phase 0 must not construct an input backend")

    def no_nav(backend, log):
        raise AssertionError("phase 0 must not construct a navigator")

    comps = rig.comps(screen=FakeScreen([S.MAIN_MENU] * 5), detector=lambda f: f, discoverer=discoverer,
                      backend_factory=no_backend, navigator_factory=no_nav)
    out = tmp_path / "d0"
    rc = cli_main(["dryrun", "--phase", "0", "--out", str(out), "--traces", str(rig.world.traces), "--shots-s", "0.2",
                   "--every-s", "0.05", "--quiet"], components=comps)
    assert rc == S.EXIT_OK
    assert rig.world.launch_calls == [False] and rig.world.proc.quits == 1
    assert learned and learned[0][0] == S.MAIN_MENU and rig.backends == [] and rig.navs_built == 0
    (run_dir,) = [p for p in out.iterdir() if p.is_dir()]
    shots = sorted(p.name for p in run_dir.glob("*.png"))
    assert shots and all("MAIN_MENU" in s for s in shots)
    log = _jsonl(next(out.glob("*.jsonl")))
    assert "click" not in {r["kind"] for r in log} and log[0]["kind"] == "launch" and log[0]["recorder"] is False


def test_dryrun_phase0_login_first_is_a_human_item(rig_factory, tmp_path):
    rig = rig_factory()
    comps = rig.comps(screen=FakeScreen([S.LOGIN]), detector=lambda f: f, discoverer=None)
    cfg = rig.cfg(dry_out=tmp_path / "d0", shots_s=0.0)
    res = S.dryrun_phase0(cfg, comps, sleep=lambda s: None)
    assert res["exit"] == S.EXIT_HUMAN and "LOGIN" in res["end"] and rig.world.launch_calls == [False]


def test_dryrun_phase0_splash_then_menu_is_not_a_human_item(rig_factory, tmp_path):
    """Dry run 0 of 2026-10-26: the splash / loading frames are UNKNOWN before the menu on every start; the first
    *settled* screen is judged, so the run ends OK and discovers on the menu frames."""
    rig = rig_factory()
    learned = []
    comps = rig.comps(screen=FakeScreen([S.UNKNOWN, S.UNKNOWN, S.LOADING, S.MAIN_MENU, S.NEWS, S.MAIN_MENU]),
                      detector=lambda f: f, discoverer=lambda st, shot, fr: learned.append(st) or {})
    clock = iter(range(0, 100))
    cfg = rig.cfg(dry_out=tmp_path / "d0", shots_s=5.0)
    res = S.dryrun_phase0(cfg, comps, sleep=lambda s: None, clock=lambda: float(next(clock)))
    assert res["exit"] == S.EXIT_OK, res
    assert res["states"][:4] == [S.UNKNOWN, S.UNKNOWN, S.LOADING, S.MAIN_MENU] and S.MAIN_MENU in learned
    assert "human_needed" not in {r["kind"] for r in _jsonl(cfg.log_path)}


def test_dryrun_phase0_never_settling_is_a_human_item(rig_factory, tmp_path):
    rig = rig_factory()
    comps = rig.comps(screen=FakeScreen([S.UNKNOWN]), detector=lambda f: f, discoverer=None)
    cfg = rig.cfg(dry_out=tmp_path / "d0", shots_s=0.0)
    res = S.dryrun_phase0(cfg, comps, sleep=lambda s: None)
    assert res["exit"] == S.EXIT_HUMAN and "UNKNOWN" in res["end"]


def test_dryrun_phase1_clicks_menu_transitions_only(rig_factory, tmp_path):
    rig = rig_factory()
    _approved_map(rig.click_map, approved=None, by=None)  # phase 1 runs before the approval
    learned = []
    comps = rig.comps(discoverer=lambda st, shot, fr: learned.append(st) or {})
    cfg = rig.cfg(dry_out=tmp_path / "d1", armed=False)
    res = S.dryrun_phase1(cfg, comps, sleep=lambda s: None)
    assert res["exit"] == S.EXIT_OK, res
    assert rig.world.launch_calls == [False] and rig.world.proc.quits == 1 and rig.world.index == 0  # no replay
    p1 = S.ClickPolicy("phase1")
    assert rig.nav.clicks and all(p1.refusal(s, b) is None for s, b in rig.nav.clicks), rig.nav.clicks
    assert (S.LEADERBOARD, "row[0]") in rig.nav.clicks and (S.MAIN_MENU, "battles_tv") in rig.nav.clicks
    assert not any(b.startswith("row[") and s == S.REPLAY_LIST for s, b in rig.nav.clicks)
    assert rig.nav.typed[:2] == ["ProOne", "<return>"] and rig.nav.typed[2:] == ["<backspace>"] * 6
    assert set(learned) >= {S.MAIN_MENU, S.LEADERBOARD, S.PLAYER_STATS, S.REPLAY_LIST}
    assert rig.backends and res["planned"]  # the planned points printed on the dry-run backend first
    assert rig.dataset_calls == []


def test_dryrun_phase1_refuses_without_phase0_entries(rig_factory, tmp_path):
    rig = rig_factory()
    rig.click_map.write_text(json.dumps({"states": {"MAIN_MENU": {"battles_tv": {"x": 1, "y": 1, "w": 1, "h": 1}}}}))
    res = S.dryrun_phase1(rig.cfg(dry_out=tmp_path / "d1"), rig.comps(), sleep=lambda s: None)
    assert res["exit"] == S.EXIT_REFUSED and "leaderboards" in res["end"] and rig.world.launch_calls == []


def test_dryrun_phase1_a_replay_row_is_refused(rig_factory, tmp_path):
    """A picker that tries to open a replay during phase 1 is stopped by the policy before the navigator."""
    rig = rig_factory()

    class Greedy(FakePicker):
        def refresh_board(self, nav, board):
            nav.click(S.MAIN_MENU, "battles_tv")
            nav.click(S.REPLAY_LIST, "row[0]")
            return []

    rig.picker = Greedy()
    res = S.dryrun_phase1(rig.cfg(dry_out=tmp_path / "d1"), rig.comps(), sleep=lambda s: None)
    assert res["exit"] == S.EXIT_SAFETY and "refused click" in res["end"]
    assert (S.REPLAY_LIST, "row[0]") not in rig.nav.clicks and rig.world.index == 0


# ------------------------------------------------------------------------------------------------------------------
# the window closed under the run (dry run 0, 2026-10-26: `window 60723 is not on screen` crashed phase 0)
# ------------------------------------------------------------------------------------------------------------------
def test_dryrun_phase0_window_closed_keeps_the_captured_frames(rig_factory, tmp_path):
    """The shots of the real run: splash, menu, the news panel, the menu again, then the window closes. The
    discovery still runs on the frames captured (the main menu's and the news panel's), exit 4, a summary row."""
    rig = rig_factory()
    learned = []

    def discoverer(state, shot, frame):
        learned.append((state, Path(shot).name))
        return {state: ["x"]}

    states = [S.UNKNOWN, S.UNKNOWN, S.MAIN_MENU, S.NEWS, S.NEWS, S.MAIN_MENU, S.MAIN_MENU]
    comps = rig.comps(screen=FakeScreen(states, closed_at=len(states)), detector=lambda f: f, discoverer=discoverer)
    log = S.SessionLog(tmp_path / "d0.jsonl")
    res = S.dryrun_phase0(rig.cfg(dry_out=tmp_path / "d0", shots_s=600.0), comps, log=log, sleep=lambda s: None)
    assert res["exit"] == S.EXIT_HUMAN and res["end"] == S.WINDOW_CLOSED and "not on screen" in res["window_gone"]
    assert res["states"] == states
    assert learned == [(S.MAIN_MENU, "shot_06_MAIN_MENU.png"), (S.NEWS, "shot_04_NEWS.png")]
    kinds = [r["kind"] for r in _jsonl(tmp_path / "d0.jsonl")]
    assert kinds.count("window_gone") == 1 and kinds.count("discover") == 2 and kinds[-1] == "summary"
    assert kinds.index("window_gone") < kinds.index("discover")
    assert rig.world.proc.quits == 1  # the game is quit when it still runs


def test_dryrun_phase0_window_closed_before_the_first_shot(rig_factory, tmp_path):
    rig = rig_factory()
    comps = rig.comps(screen=FakeScreen([S.MAIN_MENU], closed_at=0), detector=lambda f: f,
                      discoverer=lambda *a: pytest.fail("nothing was captured"))
    log = S.SessionLog(tmp_path / "d0.jsonl")
    res = S.dryrun_phase0(rig.cfg(dry_out=tmp_path / "d0", shots_s=600.0), comps, log=log, sleep=lambda s: None)
    assert res["exit"] == S.EXIT_HUMAN and res["end"] == S.WINDOW_CLOSED and res["states"] == []
    assert [r["kind"] for r in log.rows][-1] == "summary" and rig.world.proc.quits == 1


def test_dryrun_phase0_other_capture_errors_still_raise(rig_factory, tmp_path):
    """Only the capture's "not on screen" means the window is gone; another RuntimeError is a fault to see."""
    rig = rig_factory()
    comps = rig.comps(screen=FakeScreen([S.MAIN_MENU], closed_at=1, error="unexpected pixel format"),
                      detector=lambda f: f, discoverer=None)
    with pytest.raises(RuntimeError, match="pixel format"):
        S.dryrun_phase0(rig.cfg(dry_out=tmp_path / "d0", shots_s=600.0), comps, sleep=lambda s: None)
    assert rig.world.proc.quits == 1
    assert not S.window_gone(S.ClickRefused("x is not on screen")) and S.window_gone(S.WindowGone("gone"))


def test_dryrun_phase1_window_closed(rig_factory, tmp_path):
    rig = rig_factory()
    _approved_map(rig.click_map, approved=None, by=None)
    rig.nav.gone = lambda: rig.nav.detects > 4
    log = S.SessionLog(tmp_path / "d1.jsonl")
    res = S.dryrun_phase1(rig.cfg(dry_out=tmp_path / "d1", armed=False), rig.comps(), log=log, sleep=lambda s: None)
    assert res["exit"] == S.EXIT_HUMAN and res["end"] == S.WINDOW_CLOSED, res
    kinds = [r["kind"] for r in log.rows]
    assert "window_gone" in kinds and kinds[-1] == "summary" and rig.world.proc.quits == 1


def test_dryrun_phase1_waits_for_the_window_after_the_launch(rig_factory, tmp_path):
    rig = rig_factory()
    _approved_map(rig.click_map, approved=None, by=None)
    rig.nav.absent = 3
    res = S.dryrun_phase1(rig.cfg(dry_out=tmp_path / "d1", armed=False), rig.comps(), sleep=lambda s: None)
    assert res["exit"] == S.EXIT_OK and res["end"] == "done", res


def test_session_window_closed_ends_for_the_user(rig_factory):
    """Like the game dying, but nothing to relaunch into: a human closed the window. No go-home, the game is quit,
    exit 4, the summary row."""
    rig = rig_factory()
    rig.nav.gone = lambda: rig.nav.detects > 1  # the menu was seen once, then the window closed
    summary, sess = rig.run()
    assert summary["exit"] == S.EXIT_HUMAN and summary["end"] == S.WINDOW_CLOSED, summary
    k = _kinds(sess)
    assert "window_gone" in k and k[-1] == "summary" and rig.world.proc.quits == 1
    assert "click" not in k[k.index("window_gone"):] and rig.world.launch_calls == [True]
    assert not sess.log.kinds("match")


def test_session_window_closed_while_watching_records_a_crash(rig_factory):
    rig = rig_factory(["stall"])
    rig.nav.gone = lambda: rig.world.paused.is_set()  # the stall's detection finds no window
    summary, sess = rig.run()
    assert summary["exit"] == S.EXIT_HUMAN and summary["end"] == S.WINDOW_CLOSED, summary
    (m,) = sess.log.kinds("match")
    assert m["result"]["outcome"] == "crash" and m["result"]["reason"] == S.WINDOW_CLOSED
    assert summary["crashes"] == 1 and rig.world.launch_calls == [True] and rig.world.proc.quits == 1


def test_session_waits_for_the_window_after_the_launch(rig_factory):
    rig = rig_factory()
    rig.nav.absent = 2
    summary, sess = rig.run()
    assert summary["exit"] == S.EXIT_OK and summary["useful"] == 1, summary


# ------------------------------------------------------------------------------------------------------------------
# the news panel (NEWS): opened by the client over the main menu, dismissed wherever it appears
# ------------------------------------------------------------------------------------------------------------------
def test_session_dismisses_the_news_panel(rig_factory):
    rig = rig_factory()
    rig.world.start_state = S.NEWS  # opened ~3 s after the menu appears
    rig.nav.news_on_menu = 1  # and once more when the board walk comes back to the menu
    summary, sess = rig.run()
    assert summary["exit"] == S.EXIT_OK and summary["useful"] == 1, summary
    assert rig.nav.clicks.count((S.NEWS, "back")) == 2
    assert rig.nav.clicks[0] == (S.NEWS, "back")


def test_dryrun_phase1_walk_tolerates_the_news_panel(rig_factory, tmp_path):
    rig = rig_factory()
    _approved_map(rig.click_map, approved=None, by=None)
    rig.world.start_state = S.NEWS
    rig.nav.news_on_menu = 3  # after the board read, after the walk's LEADERBOARD.back, after the last back
    res = S.dryrun_phase1(rig.cfg(dry_out=tmp_path / "d1", armed=False), rig.comps(), sleep=lambda s: None)
    assert res["exit"] == S.EXIT_OK, res
    assert not [w for w in res["walk"] if "skipped" in w], res["walk"]
    assert rig.nav.clicks[0] == (S.NEWS, "back") and rig.nav.clicks.count((S.NEWS, "back")) == 4
    p1 = S.ClickPolicy("phase1")
    assert all(p1.refusal(s, b) is None for s, b in rig.nav.clicks)
    assert S.ClickPolicy("phase0").refusal(S.NEWS, "back") is not None


# ------------------------------------------------------------------------------------------------------------------
# the picker's hooks (bloonsim.btv.picker)
# ------------------------------------------------------------------------------------------------------------------
def test_picker_pick_gets_the_pickers_sidecar_and_row(rig_factory):
    from bloonsim.btv import picker as PK

    rig = rig_factory(["finish"])

    class RealPick(FakePicker):
        def pick(self, nav, route):
            super().pick(nav, route)
            return PK.Pick("ProOne", 1, "global", "2026-10-25", "B1", "ProOne vs Two 5 min", opponent="Two",
                           replay_kind="recorded")

    rig.picker = RealPick()
    summary, sess = rig.run()
    (m,) = sess.log.kinds("match")
    for k in PK.Pick.REQUIRED:
        assert k in m, k
    assert m["session_id"] == sess.session_id and m["picked_via"] == "B1"
    trace = Path(m["result"]["trace"])
    side = json.loads(PK.sidecar_path(trace).read_text())
    assert side["schema"] == PK.SIDECAR_SCHEMA and side["t100_player"] == "ProOne"
    assert side["session_id"] == sess.session_id and side["trace"] == trace.name


def test_rules_check_is_the_pickers(mine, swamp):
    from bloonsim.live.feed import RecordStream

    def setups(hc):
        hdr, commits = hc
        rs = RecordStream(json.loads(hdr), wall_offset_s=0.0)
        for pay, _s, _t in commits[:5]:
            rs.feed(pay, 0.0)
        return [d for t, d in rs.records if t == F.R_SETUP]

    m, s = setups(mine), setups(swamp)
    assert len(m) == 2 and S.default_rules_check(m, "Default")[:3] == ("accept", "Arena", "Default")
    assert S.default_rules_check(s, "Default")[:3] == ("abort", "Arena", "Speed_Bananza")
    assert S.default_rules_check([], "Default")[0] == "wait"
    assert S.default_rules_check([m[0], s[1]], "Default")[0] == "abort"  # the slots disagree


def test_picker_adapter_has_the_navigator_execute_the_actions(tmp_path):
    from bloonsim.btv import picker as PK

    pick = PK.Pick("ProOne", 1, "global", "2026-10-25", "B1", "row")
    plans = [PK.SearchName("ProOne", 1), PK.NoneAvailable("done")]

    class StubPicker:
        def plan(self):
            return plans.pop(0)

        def choose(self, rows, after):
            assert isinstance(after, PK.SearchName) and rows == ["r0"]
            return PK.OpenRow(0, pick)

    class Raw:
        def __init__(self):
            self.done = []

        def execute(self, action, picker=None):
            assert picker is ad.picker  # the adapter hands the picker over (a failed OpenRow releases its pick)
            self.done.append(type(action).__name__)
            return ["r0"] if isinstance(action, PK.SearchName) else None

    raw = Raw()
    log = S.SessionLog(None)
    nav = S.GuardedNavigator(raw, S.ClickPolicy("armed"), S.StopSwitch(tmp_path / "STOP"), log)
    ad = S.PickerAdapter(S.SessionConfig())
    ad.picker = StubPicker()
    assert ad.pick(nav, "auto") is pick and raw.done == ["SearchName", "OpenRow"]
    assert ad.pick(nav, "auto") is None and log.kinds("none_available")[0]["reason"] == "done"
    (tmp_path / "STOP").touch()
    plans.append(PK.SearchName("ProOne", 1))
    with pytest.raises(S.StopRequested):
        ad.pick(nav, "auto")


def test_no_recording_releases_the_pick(tmp_path):
    """A row that opened but never recorded (watch outcome ``no_recording``) is released for a later visit."""
    from bloonsim.btv import picker as PK

    released = []

    class Rel:
        def release(self, pick, reason=""):
            released.append((pick.row_text, reason))

    ad = S.PickerAdapter(S.SessionConfig())
    ad.picker = Rel()
    sess = S.Session(S.SessionConfig(traces=tmp_path), S.Components(launcher=lambda **kw: None, picker=ad),
                     log=S.SessionLog(None))
    pick = PK.Pick("ProOne", 1, "global", "2026-10-25", "B1", "ProOne vs Two")
    sess._record(pick, S.MatchResult("finished"))
    assert released == []
    sess._record(pick, S.MatchResult("no_recording", reason="no recording within 60 s of the pick"))
    assert released == [("ProOne vs Two", "no recording within 60 s of the pick")]


def test_dryrun_phase1_untypeable_rank1_falls_back_to_the_next_name(rig_factory, tmp_path):
    """A rank-1 name with ``_`` (no key code) does not end D2 with an error: the next typeable name is searched and
    the session log says ``untypeable_name``."""
    rig = rig_factory()
    _approved_map(rig.click_map, approved=None, by=None)

    class Underscore(FakePicker):
        def refresh_board(self, nav, board):
            super().refresh_board(nav, board)
            return [{"rank": 1, "name": "Pro_One"}, {"rank": 2, "name": "Prö"}, {"rank": 3, "name": "ProThree"}]

    rig.picker = Underscore()
    log = S.SessionLog(None)
    res = S.dryrun_phase1(rig.cfg(dry_out=tmp_path / "d1", armed=False), rig.comps(), log=log, sleep=lambda s: None)
    assert res["exit"] == S.EXIT_OK, res
    assert res["rank1"] == "Pro_One" and res["search_name"] == "ProThree"
    assert rig.nav.typed[:2] == ["ProThree", "<return>"]
    assert [(r["name"], r["rank"]) for r in log.kinds("untypeable_name")] == [("Pro_One", 1), ("Prö", 2)]
    g = S.GuardedNavigator(rig.nav, S.ClickPolicy("phase1"), S.StopSwitch(tmp_path / "STOP"), log)
    with pytest.raises(S.ClickRefused):  # the guard's set is the navigator's: `_` is refused before any key
        g.type_text("Pro_One")


def test_real_detector_detects_each_frame_once(monkeypatch):
    from types import SimpleNamespace

    from bloonsim.btv import screenstate as SS

    calls = []

    class Counting:
        def detect(self, frame):
            calls.append(frame)
            return SimpleNamespace(state="MAIN_MENU")

    monkeypatch.setattr(SS, "Detector", Counting)
    det = S._real_detector()
    assert det("f1") == "MAIN_MENU" and det("f2") == "MAIN_MENU"
    assert calls == ["f1", "f2"]


def test_real_discoverer_passes_the_grabbed_window(monkeypatch, tmp_path):
    """Phase 0's first click map is stored in window points: the discovery gets the WindowInfo of the grab."""
    from types import SimpleNamespace

    from bloonsim.btv import screenstate as SS

    seen = []
    monkeypatch.setattr(SS, "discover", lambda frame, **kw: seen.append((frame, kw)) or {})
    win = SimpleNamespace(x=0.0, y=25.0, w=1024.0, h=768.0, scale=2.0)
    screen = S._QuartzScreen()
    screen.cap = SimpleNamespace(grab=lambda: ("FRAME", win))
    cfg = S.SessionConfig(click_map=tmp_path / "click_map.json")
    disc = S._real_discoverer(cfg, screen)
    disc(S.MAIN_MENU, None, screen.grab())
    assert seen[-1] == ("FRAME", {"state": S.MAIN_MENU, "click_map": cfg.click_map, "window": win})
    S._real_discoverer(cfg, S._QuartzScreen())(S.MAIN_MENU, None, "FRAME")  # nothing grabbed: the map's window
    assert "window" not in seen[-1][1]


# ------------------------------------------------------------------------------------------------------------------
# CLI
# ------------------------------------------------------------------------------------------------------------------
def test_cli_run_needs_a_limit_and_armed(rig_factory, capsys):
    rig = rig_factory()
    assert cli_main(["run", "--armed", "--quiet"], components=rig.comps()) == S.EXIT_USAGE
    rc = cli_main(["run", "--matches", "1", "--traces", str(rig.world.traces), "--click-map", str(rig.click_map),
                   "--log", str(rig.world.traces.parent / "c.jsonl"), "--quiet"], components=rig.comps())
    assert rc == S.EXIT_REFUSED and rig.world.launch_calls == []
    capsys.readouterr()


def test_cli_parses_the_coordinator_commands():
    from bloonsim.btv.__main__ import build_parser, config_from_args

    ap = build_parser()
    d3 = config_from_args(ap.parse_args(["run", "--matches", "2", "--discover", "--armed", "--ff-trial"]))
    assert (d3.matches, d3.discover, d3.armed, d3.ff_trial, d3.ff) == (2, True, True, True, False)
    s4 = config_from_args(ap.parse_args(["run", "--hours", "3", "--armed", "--board", "weekly", "--route", "B1"]))
    assert (s4.hours, s4.matches, s4.board, s4.route) == (3.0, None, "weekly", "B1")
    d1 = config_from_args(ap.parse_args(["dryrun", "--phase", "0", "--out", "screen_calibration/btv/dryrun0"]))
    assert str(d1.dry_out) == "screen_calibration/btv/dryrun0" and d1.stop_path() == Path(os.path.abspath(S.DEFAULT_TRACES)) / "STOP"


def test_replay_nav_compares_logged_states(tmp_path):
    (tmp_path / "001_a.png").write_bytes(b"MAIN_MENU")
    (tmp_path / "002_b.png").write_bytes(b"REPLAY_LIST")
    log = tmp_path / "s.jsonl"
    log.write_text("\n".join(json.dumps(r) for r in [
        {"kind": "state", "state": "MAIN_MENU"}, {"kind": "screenshot", "path": str(tmp_path / "001_a.png")},
        {"kind": "state", "state": "LEADERBOARD"}, {"kind": "screenshot", "path": str(tmp_path / "002_b.png")}]))
    res = S.replay_nav(tmp_path, lambda b: b.decode(), lambda p: Path(p).read_bytes(), log_path=log)
    assert res["shots"] == 2 and res["mismatches"] == [{"shot": "002_b.png", "logged": "LEADERBOARD",
                                                        "detected": "REPLAY_LIST"}]


def test_session_config_makes_the_trace_dir_absolute(tmp_path, monkeypatch):
    """[archive 2026-11-07] the session-config half of tests/btv/test_process.py's
    ``test_relative_trace_dir_is_made_absolute`` (bbeff39a), moved here with the recorder."""
    work = tmp_path / "repo"
    work.mkdir()
    monkeypatch.chdir(work)
    want = str(work / "game_data" / "traces")
    cfg = S.SessionConfig(traces=Path("game_data/traces"), stop_file=Path("STOP2"))
    assert cfg.traces == Path(want) and cfg.stop_path() == work / "STOP2"
    assert S.SessionConfig(traces=Path("game_data/traces")).stop_path() == Path(want) / S.STOP_NAME
