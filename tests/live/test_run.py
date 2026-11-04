"""The live CLI (``bloonsim.live.run``, docs/live/G3_PLAN_2026-10-21.md §3.9, branch ``live-inputs``).

Safety first: ``live --armed`` on a planted online header (and on every recorded non-Training trace) exits 3 and
never constructs an input backend (``InProcBackend`` and ``QuartzBackend`` monkeypatched to raise); a source scan
finds no ``QuartzBackend(...)`` call in ``bloonsim/live/`` and ``InProcBackend(...)`` only in ``run.py``
``_input_backend``, after ``OfflineGuard.check`` [live-aim-act: the armed backend is the in-process ring]; the typed
lines of ``--allow-private`` / ``--online``, the stop file, a calibration of another map and a resized window refuse
an armed run before any backend exists. Then the positive path on a planted offline Training trace with a fake
in-process backend (the guard runs before the backend is built, rows are armed rows, every event in window points),
the dry-run ``probe``, ``replay`` on the synthetic trace (0 plan errors; the rows read by ``live.budgets``) and
``ProbePlayer`` on a headless match.
"""

from __future__ import annotations

import ast
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from bloonsim.match.actions import SendBloons
from bloonsim.trace import format as F

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
ROOT = HERE.parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from tests.conftest import traces_root  # noqa: E402

LIVE = ROOT / "bloonsim" / "live"
TRAINING_RULES = ["Default/Default.mode", "Difficulty/Medium.mode", "Modes/Training.mode", "Modes/Assault.mode"]


class _NoQuartz:
    """An input backend replaced: constructing it fails the test."""

    def __init__(self, *a, **kw):
        raise AssertionError(f"input backend constructed: {a} {kw}")


@pytest.fixture()
def no_quartz(monkeypatch):
    import bloonsim.btv.inproc as I
    import bloonsim.live.run as R
    import bloonsim.screen.backends as B

    monkeypatch.setattr(R, "InProcBackend", _NoQuartz)
    monkeypatch.setattr(I, "InProcBackend", _NoQuartz)
    monkeypatch.setattr(B, "QuartzBackend", _NoQuartz)

    def no_window():
        raise AssertionError("the window was looked up for a refused run")

    monkeypatch.setattr(B, "find_game_window", no_window)
    return R


# ------------------------------------------------------------------------------------------------------------------
# the source scan
# ------------------------------------------------------------------------------------------------------------------
def _backend_calls(path: Path, backend: str) -> list[tuple[int, str | None]]:
    """(line, enclosing function) of every ``<backend>(...)`` call."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = []

    def visit(node, fn):
        for ch in ast.iter_child_nodes(node):
            f = ch.name if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef)) else fn
            if isinstance(ch, ast.Call):
                name = ch.func.attr if isinstance(ch.func, ast.Attribute) else getattr(ch.func, "id", None)
                if name == backend:
                    out.append((ch.lineno, fn))
            visit(ch, f)

    visit(tree, None)
    return out


def test_armed_backend_is_the_inproc_ring_only_in_run_after_the_guard():
    """[live-aim-act] the global-event backend is gone from ``bloonsim/live`` (owner rule 2026-10-26); the bot's
    in-process ring is built only in ``run._input_backend``, after the guard (the practice navigation's guarded one in
    ``practice.real_world``)."""
    assert not {p.name: c for p in sorted(LIVE.glob("*.py")) if (c := _backend_calls(p, "QuartzBackend"))}
    imported = {p.name for p in LIVE.glob("*.py") for n in ast.walk(ast.parse(p.read_text(encoding="utf-8")))
                if isinstance(n, ast.ImportFrom) and any(a.name == "QuartzBackend" for a in n.names)}
    assert not imported, f"the global-event backend imported in {imported}"
    found = {p.name: _backend_calls(p, "InProcBackend") for p in sorted(LIVE.glob("*.py"))}
    found = {k: v for k, v in found.items() if v}
    assert set(found) == {"run.py", "practice.py"}, found
    # [live-practice] the practice navigation's menu / lobby / Quit?-flag clicks: one ring backend, built in
    # real_world and only behind btv.session.GuardedBackend (stop file, pacing, click cap)
    assert [fn for _, fn in found["practice.py"]] == ["real_world"], found["practice.py"]
    psrc = (LIVE / "practice.py").read_text(encoding="utf-8")
    assert "GuardedBackend(InProcBackend(" in psrc
    calls = found["run.py"]
    assert [fn for _, fn in calls] == ["_input_backend"], calls
    src = (LIVE / "run.py").read_text(encoding="utf-8").splitlines()
    guard_line = next(i for i, s in enumerate(src, 1) if "OfflineGuard.check" in s and not s.lstrip().startswith(
        ("#", "*", "``")) and "(" in s and "def " not in s)
    assert guard_line < calls[0][0], (guard_line, calls)
    # the backend function refuses without a passed guard (it is the function, not only the text, that guards)
    from bloonsim.live.actuate import GuardResult
    from bloonsim.live.run import Refused, _input_backend

    for g in (None, GuardResult(False, "online")):
        with pytest.raises(Refused):
            _input_backend(True, g)
    from bloonsim.screen.actuator import DryRunBackend

    assert isinstance(_input_backend(False, None), DryRunBackend)


# ------------------------------------------------------------------------------------------------------------------
# refusals
# ------------------------------------------------------------------------------------------------------------------
def _planted_header(path, *, live_online=True, online_flag=1, mode="Assault", spectating=False, local_slot=0,
                    note="offline/local match"):
    from bloonsim.trace.writer import TraceWriter

    hdr = {"match": {"index": 1, "local_slot": local_slot, "spectating": spectating, "live_online": live_online}}
    with TraceWriter(path, header_extra=hdr) as w:
        w.record(F.R_MATCH, {"match_index": 1, "local_slot": local_slot, "spectating": int(spectating),
                             "online_flag": online_flag})
        w.record(F.R_NOTE, {"text": note})
        for s in (0, 1):
            w.record(F.R_SETUP, {"slot": s, "game_mode": F.GAME_MODES.index(mode), "map": "park",
                                 "rules": TRAINING_RULES, "towers": ["DartMonkey"], "powers": []})
    return path


def _planted_opener(path):
    from bloonsim.trace.reader import Trace

    hdr = Trace.open(path).header

    def opener(trace, **kw):
        imp = SimpleNamespace()  # the guard refuses before the importer is touched

        return SimpleNamespace(path=Path(path), header=hdr, close=lambda: None), imp, 0

    return opener


def _live_args(tmp_path, *extra):
    return ["live", "--calib", str(tmp_path / "calib.json"), "--trace-dir", str(tmp_path), "--workers", "0",
            "--actuation-log", str(tmp_path / "act.jsonl"), "--latency-log", str(tmp_path / "lat.jsonl"),
            "--summary", str(tmp_path / "sum.json"), *extra]


@pytest.mark.parametrize("kind", ["online", "online_record", "spectating", "sandbox"])
def test_armed_on_a_planted_refused_header_exits_3(no_quartz, tmp_path, kind):
    kw = {"online": {}, "online_record": dict(live_online=False), "spectating": dict(
        spectating=True, local_slot=-1, mode="Arena"), "sandbox": dict(live_online=False, online_flag=0,
                                                                       mode="Sandbox")}[kind]
    p = _planted_header(tmp_path / f"{kind}.btrace", **kw)
    lines = []
    rc = no_quartz.main(_live_args(tmp_path, "--armed"), opener=_planted_opener(p), out=lines.append)
    assert rc == 3, lines
    assert any("REFUSED" in s for s in lines) and any("refusing --armed" in s for s in lines), lines
    summ = json.loads((tmp_path / "sum.json").read_text())
    assert summ["ended"] == "refused" and not summ["guard"]["ok"]
    assert not (tmp_path / "act.jsonl").exists(), "no actuator was built"


def _recorded_refused():
    root = traces_root()
    if not root.is_dir():
        return []
    return [p for p in sorted(root.rglob("*.btrace")) if not (p.parent.name == "validation" and "_Training_" in p.name)]


@pytest.mark.parametrize("path", _recorded_refused(), ids=lambda p: p.name)
def test_armed_on_every_recorded_refused_trace_exits_3(no_quartz, tmp_path, path):
    """The real ``open_live`` on the recorded file (file channel): the guard refuses, exit 3, no backend."""
    lines = []
    rc = no_quartz.main(_live_args(tmp_path, "--armed", "--channel", "file", "--trace", str(path), "--wait-s", "1"),
                        out=lines.append)
    assert rc in (2, 3), lines  # 2: a v1 trace the importer cannot open (no setup records) never gets that far
    if rc == 3:
        assert any("REFUSED" in s for s in lines), lines


def test_allow_private_needs_the_typed_line(no_quartz, tmp_path):
    def opener(*a, **kw):
        raise AssertionError("the feed was opened before the confirmation")

    lines = []
    rc = no_quartz.main(_live_args(tmp_path, "--armed", "--allow-private"), opener=opener, out=lines.append,
                        confirm=lambda prompt: "yes")
    assert rc == 3 and any("confirmation" in s for s in lines), lines


def test_online_needs_the_typed_line(no_quartz, tmp_path):
    def opener(*a, **kw):
        raise AssertionError("the feed was opened before the confirmation")

    lines = []
    rc = no_quartz.main(_live_args(tmp_path, "--armed", "--online"), opener=opener, out=lines.append,
                        confirm=lambda prompt: "yes")
    assert rc == 3 and any("--online" in s and "confirmation" in s for s in lines), lines


@pytest.mark.parametrize("word", ["default", None])
def test_online_with_the_line_still_refuses_without_the_mode_file(no_quartz, tmp_path, monkeypatch, word):
    """The typed line alone is not enough: the planted online Arena header is refused when the dylib mode file is
    the default build's or missing (a temp file, not the checkout's build), exit 3, no backend."""
    import bloonsim.live.actuate as actuate
    from bloonsim.live.actuate import ONLINE_CONFIRM, read_mode_file

    mf = tmp_path / "btdb_recorder.mode"
    if word is not None:
        mf.write_text(word + "\n")
    monkeypatch.setattr(actuate, "DEFAULT_MODE_FILE", mf)
    assert read_mode_file() == word
    p = _planted_header(tmp_path / "arena.btrace", mode="Arena")
    lines = []
    rc = no_quartz.main(_live_args(tmp_path, "--armed", "--online"), opener=_planted_opener(p), out=lines.append,
                        confirm=lambda prompt: ONLINE_CONFIRM)
    assert rc == 3 and any("mode file" in s for s in lines), lines


def test_window_input_converts_screen_points_to_window_points():
    from bloonsim.live.run import WindowInput
    from bloonsim.screen.geometry import WindowInfo

    inner = FakeQuartz()
    w = WindowInput(inner, lambda: WindowInfo(100.0, 50.0, 800.0, 600.0, 2.0))
    w.move(150.0, 80.0)
    w.click(500.0, 400.0)
    w.down(101.0, 51.0)
    w.up(899.0, 649.0)
    w.key("escape")
    assert inner.events == [("move", 50.0, 30.0), ("click", 400.0, 350.0), ("down", 1.0, 1.0), ("up", 799.0, 599.0),
                            ("key", "escape")]
    with pytest.raises(ValueError):
        w.click(99.0, 60.0)  # outside the window: never sent
    assert len(inner.events) == 5


def test_a_present_stop_file_refuses_arming(no_quartz, tmp_path):
    (tmp_path / "STOP").write_text("")

    def opener(*a, **kw):
        raise AssertionError("opened")

    rc = no_quartz.main(_live_args(tmp_path, "--armed"), opener=opener, out=lambda s: None)
    assert rc == 3


def test_no_feed_exits_2(no_quartz, tmp_path):
    def opener(*a, **kw):
        raise TimeoutError("no .btrace")

    assert no_quartz.main(_live_args(tmp_path, "--armed"), opener=opener, out=lambda s: None) == 2


# ------------------------------------------------------------------------------------------------------------------
# the planted offline Training trace (the synthetic match of test_loop.py with Training setup records)
# ------------------------------------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def training(gd, tmp_path_factory):
    import test_loop as tl

    from bloonsim.trace.sim_export import SimExporter, install_dead_task_recorder
    from bloonsim.trace.writer import TraceWriter

    m = tl._match(gd)
    path = tmp_path_factory.mktemp("run") / "btdb_planted_park_Training_m1.btrace"
    ex = SimExporter(m.gd, dead=install_dead_task_recorder(m))
    hdr = {"match": {"index": 1, "local_slot": 0, "spectating": False, "live_online": False, "source": "bloonsim"}}
    with TraceWriter(path, header_extra=hdr, chunk_bytes=16384) as w:
        w.records(ex.header_records(m.state))
        for s in (0, 1):
            w.record(F.R_SETUP, {"slot": s, "game_mode": F.GAME_MODES.index("Training"), "map": "park",
                                 "rules": TRAINING_RULES, "towers": list(tl.META), "powers": []})
        for k in range(tl.TICKS):
            if k in tl.SENDS:
                m.submit(1, [SendBloons(tl.SENDS[k])], at_tick=m.state.tick)
            m.step()
            for slot in (0, 1):
                w.records(ex.frame_records(m.state, slot))
    return path, m.state.config, (ex.tower_names, ex.power_names)


class PacedReader:
    """A file reader that hands out one snapshot per ``period_s`` (a live feed's pace: 5x real time by default)."""

    channel = "file"

    def __init__(self, path, period_s=1 / 300):
        from bloonsim.live.feed import GrowingTraceReader

        self.inner = GrowingTraceReader(path)
        self.path = Path(path)
        self.clock = time.monotonic
        self.period_s = period_s
        self.next_t = 0.0
        self.buf = None

    @property
    def header(self):
        return self.inner.header

    def poll(self):
        if self.buf is None:
            self.buf = self.inner.poll()
        if self.clock() < self.next_t:
            return []
        self.next_t = self.clock() + self.period_s
        out, self.buf = self.buf[:1], self.buf[1:]
        for s in out:
            s.t_read = self.clock()
        return out


def _training_opener(gd, training, readers, rects=None):
    from bloonsim.live.importer import Importer, LiveContext
    from bloonsim.trace.view import Names

    path, config, (towers, powers) = training

    def opener(trace, **kw):
        ctx = LiveContext(gd=gd, config=config, names=Names(towers, powers, 0, 1), local_slot=0, offset=0, rects=rects,
                          path_index_is_route=True)
        r = PacedReader(path)
        readers.append(r)
        return r, Importer(ctx), 0

    return opener


def _save_calib(path, map_name="park", side="left", w=800.0, h=600.0):
    from bloonsim.screen.calibrate import Calibration
    from bloonsim.screen.geometry import WindowInfo, sim_ui_geometry
    from bloonsim.screen.layout import sim_ui_layout

    Calibration(sim_ui_geometry(window=WindowInfo(0.0, 0.0, w, h, 1.0, 1, "BTDB", "")), sim_ui_layout(), map_name,
                side).save(path)
    return path


WINDOW = {"x": 10.0, "y": 20.0, "w": 800.0, "h": 600.0, "id": 1, "owner": "BTDB", "title": ""}


def _small_preset():
    import test_loop as tl

    return "default," + ",".join(f"{k}={v}" for k, v in tl.SMALL.items())


@pytest.mark.needs_game_data
@pytest.mark.parametrize("why", ["map", "window"])
def test_armed_refused_on_a_calibration_that_does_not_fit(no_quartz, gd, training, tmp_path, why):
    if why == "map":
        _save_calib(tmp_path / "calib.json", map_name="mine")
        finder = lambda: dict(WINDOW)  # noqa: E731
    else:
        _save_calib(tmp_path / "calib.json")
        finder = lambda: dict(WINDOW, w=1024.0)  # noqa: E731
    lines = []
    rc = no_quartz.main(_live_args(tmp_path, "--armed"), opener=_training_opener(gd, training, []),
                        out=lines.append, window_finder=finder)
    assert rc == 3, lines
    assert any("OK" in s for s in lines if s.startswith("offline guard")), "the guard passed: the calibration refused"
    assert any(("map" if why == "map" else "recalibrate") in s for s in lines), lines


class FakeQuartz:
    """``InProcBackend`` stand-in for the positive path: records its construction and every event (window points),
    posts nothing; its segment is live."""

    made: list = []
    order: list = []
    last = None

    def __init__(self, *a, **kw):
        FakeQuartz.made.append(True)
        FakeQuartz.order.append("backend")
        FakeQuartz.last = self
        self.events = []

    def status(self):
        return True, ""

    def move(self, x, y):
        self.events.append(("move", x, y))

    def click(self, x, y, button="left"):
        self.events.append(("click", x, y))

    def down(self, x, y):
        self.events.append(("down", x, y))

    def up(self, x, y):
        self.events.append(("up", x, y))

    def key(self, name):
        self.events.append(("key", name))

    def sleep(self, s):
        pass


@pytest.mark.needs_game_data
def test_armed_on_an_offline_training_match_builds_the_backend_after_the_guard(monkeypatch, gd, training, tmp_path):
    import bloonsim.live.run as R

    FakeQuartz.made, FakeQuartz.order = [], []
    monkeypatch.setattr(R, "InProcBackend", FakeQuartz)
    inner_guard = R.guard_reader

    def guard(reader, **kw):
        FakeQuartz.order.append("guard")
        return inner_guard(reader, **kw)

    monkeypatch.setattr(R, "guard_reader", guard)
    _save_calib(tmp_path / "calib.json")
    lines = []
    rc = R.main(_live_args(tmp_path, "--armed", "--preset", _small_preset(), "--idle-s", "1", "--verify-timeout",
                           "0.2", "--max-rate", "0", "--quiet"),
                opener=_training_opener(gd, training, []), out=lines.append, window_finder=lambda: dict(WINDOW))
    assert rc == 0, lines
    assert FakeQuartz.order[:2] == ["guard", "backend"] and FakeQuartz.made == [True]
    summ = json.loads((tmp_path / "sum.json").read_text())
    assert summ["guard"]["ok"] and summ["armed"] and summ["actuator"]["dry_run"] is False
    assert summ["calibration_problems"] == [] and summ["ended"]
    assert summ["actuator"]["disarmed"], "the run disarms the actuator at its end"
    rows = [json.loads(x) for x in (tmp_path / "act.jsonl").read_text().splitlines()] if (
        tmp_path / "act.jsonl").exists() else []
    assert all(r["dry_run"] is False for r in rows)
    # the in-process ring gets window points: every event inside the 800 x 600 window (origin 10, 20 subtracted)
    ev = [e for e in FakeQuartz.last.events if e[0] != "key"]
    assert all(0.0 <= e[1] < 800.0 and 0.0 <= e[2] < 600.0 for e in ev), ev[:5]
    lat = [json.loads(x) for x in (tmp_path / "lat.jsonl").read_text().splitlines()]
    assert lat and summ["loop"]["decisions"] == len(lat)
    # [live-log-gaps] the loop block of the live / arena session (one path: _session -> _one_match): the line
    # pick, the scored-spot margin, the screen at the first PlaceTower when one was issued, the frame-span timing
    from bloonsim.players.scripted import SPOT_MARGIN_PX

    assert summ["loop"]["line"]["map"] == "park" and summ["loop"]["spot_margin"] == SPOT_MARGIN_PX
    if any(r.get("kind") == "PlaceTower" for r in rows):
        assert "state" in summ["loop"]["screen_at_first_place"]
    assert summ["loop"]["play_wall_s"] is not None and "behind_real_time_wall" in summ["loop"]
    print(f"\narmed planted run: {len(lat)} decisions, {len(rows)} actuation rows "
          f"({sum(1 for r in rows if r['ok'])} ok), ended {summ['ended']!r}, frames {summ['loop']['frames']}, "
          f"warm {summ['loop']['warm_up_ms']} ms, wall {summ['wall_s']} s, think {summ['loop']['think_ms']}, "
          f"{summ['actuator']['by_kind']}, reasons {sorted({r['reason'][:40] for r in rows})}")


UI_FIX = Path(__file__).resolve().parent / "fixtures" / "ui"
#: the planted match is a sim export (side-local coordinates): identity CMap rects keep its import unchanged
IDENTITY_RECTS = [(0.0, 240.0, 0.0, 320.0), (0.0, 240.0, 0.0, 320.0)]


@pytest.mark.needs_game_data
@pytest.mark.parametrize("screen", ["hud", "disconnect"])
def test_live_ui_dry_run_wires_the_ui_enactor_without_a_calibration(no_quartz, gd, training, tmp_path, screen):
    """``live --ui``: no --calib, no window finder; the UIEnactor on the injected tree (the synthetic HUD), the field
    mapping from the match record's rects, every actuation row dry with its evidence list; on a disconnect screen
    the stop hook holds every decision's actions (nothing submitted)."""
    from bloonsim.live.ui_tree import FakeUITree, snapshot_from_json

    if screen == "hud":
        tree = FakeUITree.load(UI_FIX / "hud_left.json")
    else:
        tree = FakeUITree([snapshot_from_json({"screens": [
            {"cls": "CGameScreen", "widgets": [], "children": [{"cls": "CGameHudScreen_Tablet", "widgets": []}]},
            {"cls": "CDisconnectScreen", "top": True, "widgets": [
                {"cls": "CTextObject", "text": "Your opponent has disconnected", "rect": [100, 100, 300, 40],
                 "button": False}]}]})], geometry=FakeUITree.DEFAULT_GEOMETRY)
    asked = []
    args = ["live", "--ui", "--trace-dir", str(tmp_path), "--workers", "0", "--actuation-log",
            str(tmp_path / "act.jsonl"), "--latency-log", str(tmp_path / "lat.jsonl"), "--summary",
            str(tmp_path / "sum.json"), "--preset", _small_preset(), "--idle-s", "1", "--verify-timeout", "0.2",
            "--max-rate", "0", "--quiet"]
    lines = []

    def no_window():
        raise AssertionError("--ui never lists windows")

    rc = no_quartz.main(args, opener=_training_opener(gd, training, [], rects=IDENTITY_RECTS), out=lines.append,
                        window_finder=no_window, ui_tree=lambda names=None: asked.append(names) or tree)
    assert rc == 0, lines
    assert len(asked) == 1 and asked[0] is not None  # the trace's name tables (power buttons by name)
    summ = json.loads((tmp_path / "sum.json").read_text())
    assert summ["calibration"] is None and summ["calibration_problems"] == [] and not summ["armed"]
    assert summ["ui"]["field_map"] == {"slot": 0, "rect": [0.0, 240.0, 0.0, 320.0]}
    assert summ["actuator"]["dry_run"] is True and summ["ended"]
    rows = [json.loads(x) for x in (tmp_path / "act.jsonl").read_text().splitlines()] if (
        tmp_path / "act.jsonl").exists() else []
    assert all(r["dry_run"] is True for r in rows)
    lat = [json.loads(x) for x in (tmp_path / "lat.jsonl").read_text().splitlines()]
    assert lat and summ["loop"]["decisions"] == len(lat)
    if screen == "hud":
        assert all("evidence" in r for r in rows if r.get("seq") is not None)
        assert summ["ui"]["stop_hook_hits"] == 0
    else:
        assert summ["ui"]["stop_hook_hits"] == 1  # one snapshot, classified once
        assert [r for r in rows if r.get("seq") is not None] == []  # nothing submitted
        stopped = {r["stopped"] for r in lat if r.get("stopped")}
        assert stopped <= {"stop hook: disconnect screen CDisconnectScreen"}, stopped
    print(f"\n--ui {screen}: {len(lat)} decisions, {len(rows)} rows, by kind {summ['actuator'].get('by_kind')}, "
          f"reasons {sorted({str(r.get('reason'))[:50] for r in rows})}")


@pytest.mark.needs_game_data
def test_live_without_calib_and_without_ui_is_an_argument_error(no_quartz, tmp_path):
    with pytest.raises(SystemExit) as e:
        no_quartz.main(["live", "--trace-dir", str(tmp_path)], out=lambda s: None)
    assert e.value.code == 2


@pytest.mark.needs_game_data
def test_probe_dry_run(no_quartz, gd, training, tmp_path):
    lines = []
    rc = no_quartz.main(["probe", "--calib", "synthetic", "--trace-dir", str(tmp_path), "--count", "3", "--actions",
                         "target", "--interval-s", "0.2", "--idle-s", "2", "--actuation-log",
                         str(tmp_path / "act.jsonl"), "--latency-log", str(tmp_path / "lat.jsonl"), "--summary",
                         str(tmp_path / "sum.json"), "--quiet"],
                        opener=_training_opener(gd, training, []), out=lines.append)
    assert rc == 0, lines
    rows = [json.loads(x) for x in (tmp_path / "act.jsonl").read_text().splitlines()]
    assert len(rows) == 3 and all(r["kind"] == "SetTargeting" and r["ok"] and r["dry_run"] for r in rows), rows
    assert all(r["t_frame_source"] is not None and r["frame_to_input_ms"] is not None for r in rows)
    ticks = [r["tick"] for r in rows]
    assert all(b - a >= 12 for a, b in zip(ticks, ticks[1:])), ticks
    summ = json.loads((tmp_path / "sum.json").read_text())
    assert summ["ended"] == "probe done" and len(summ["probe"]["issued"]) == 3


@pytest.mark.needs_game_data
def test_probe_player_cycle(gd):
    from test_actuate import World

    from bloonsim.live.run import ProbePlayer
    from bloonsim.match.actions import PlaceTower, SellTower, SetTargeting

    w = World(gd)
    pp = ProbePlayer(gd, 0, count=3, interval_ticks=6)

    def decide():
        return pp.decide(SimpleNamespace(obs=w.obs, fork=w.imp.fork()))[0]

    a = decide()
    assert len(a) == 1 and isinstance(a[0], PlaceTower)
    place = a[0]
    cheapest = min(w.obs.me.loadout_towers, key=lambda t: float(gd.towers[t].base_cost))
    assert place.tower == cheapest
    w.step(3)
    assert decide() == [], "the interval"
    w.step(4)
    assert decide() == [], "the placed tower is not on the board yet"
    w.step(a0=[place])
    w.step(2)
    t = decide()
    assert len(t) == 1 and isinstance(t[0], SetTargeting) and t[0].tower_id == pp.tower_id
    w.step(7)
    s = decide()
    assert len(s) == 1 and isinstance(s[0], SellTower) and s[0].tower_id == pp.tower_id
    assert pp.finished and decide() == []
    with pytest.raises(ValueError):
        ProbePlayer(gd, 0, kinds=("upgrade",))


# ------------------------------------------------------------------------------------------------------------------
# replay: the dry-run chain on a recorded trace
# ------------------------------------------------------------------------------------------------------------------
@pytest.mark.needs_game_data
def test_replay_on_the_synthetic_trace_plans_every_action(no_quartz, gd, tmp_path):
    import test_loop as tl

    from bloonsim.live.actuate import ACTUATION_FIELDS
    from bloonsim.live.budgets import check_logs
    from bloonsim.trace.sim_export import export_match

    m = tl._match(gd)
    k = [0]

    def before(match):
        if k[0] in tl.SENDS:
            match.submit(1, [SendBloons(tl.SENDS[k[0]])], at_tick=match.state.tick)
        k[0] += 1

    path = export_match(m, tmp_path / "synthetic.btrace", tl.TICKS, before_step=before)
    lines = []
    rc = no_quartz.main(["replay", str(path), "--calib", "synthetic", "--fast", "--workers", "0", "--preset",
                         _small_preset(), "--actuation-log", str(tmp_path / "act.jsonl"), "--latency-log",
                         str(tmp_path / "lat.jsonl"), "--decision-log", str(tmp_path / "dec.jsonl"), "--summary",
                         str(tmp_path / "sum.json")], out=lines.append)
    assert rc == 0, lines
    rep = json.loads((tmp_path / "sum.json").read_text())
    assert rep["plan_error_total"] == 0 and rep["actions"] > 0 and rep["planned"] == rep["actions"], rep
    assert not rep["guard"]["ok"], "a sim export has no setup record: the guard refuses it (reported only)"
    rows = [json.loads(x) for x in (tmp_path / "act.jsonl").read_text().splitlines()]
    assert len(rows) == rep["actions"] and all(set(ACTUATION_FIELDS) <= set(r) for r in rows)
    assert all(r["dry_run"] and r["ok"] for r in rows)
    bud = check_logs(tmp_path / "lat.jsonl", tmp_path / "dec.jsonl", tmp_path / "act.jsonl")
    assert bud.ok, bud.markdown()
    assert bud.inputs["actuation_rows"] == len(rows) and bud.inputs["latency_rows"] == rep["loop"]["decisions"]


def test_calibration_fallback_to_the_tablet_file(tmp_path):
    """E4 armed run 3: a ``{map}`` spec whose file is missing falls back to ``calib_tablet.json`` beside it, set to
    the match's map; our side differing from the calibrated one swaps the field origins (ours stays screen-left)."""
    from bloonsim.live.run import calib_fallback, check_calibration, load_calibration, retarget_calibration

    spec = str(tmp_path / "calib_{map}.json")
    assert calib_fallback(spec, str(tmp_path / "calib_marsh.json")) is None, "no tablet file: no fallback"
    _save_calib(tmp_path / "calib_tablet.json", map_name="mondrian")
    _save_calib(tmp_path / "calib_park.json")
    assert calib_fallback(spec, str(tmp_path / "calib_park.json")) is None, "the map's own file exists"
    assert calib_fallback(str(tmp_path / "calib_marsh.json"), str(tmp_path / "calib_marsh.json")) is None, "plain"
    fb = calib_fallback(spec, str(tmp_path / "calib_marsh.json"))
    assert fb == str(tmp_path / "calib_tablet.json")
    cal = load_calibration(fb, map_name="marsh", my_side="left")
    assert retarget_calibration(cal, map_name="marsh", my_side="left") == ["map mondrian -> marsh"]
    assert check_calibration(cal, map_name="marsh", my_side="left") == []
    fo = dict(cal.geometry.field_origin)
    notes = retarget_calibration(cal, map_name="marsh", my_side="right")
    assert len(notes) == 1 and "side left -> right" in notes[0]
    assert cal.geometry.field_origin["right"] == fo["left"] and cal.geometry.field_origin["left"] == fo["right"]
    assert check_calibration(cal, map_name="marsh", my_side="right") == []


@pytest.mark.needs_game_data
def test_a_missing_map_calibration_runs_on_the_tablet_fallback(no_quartz, gd, training, tmp_path):
    _save_calib(tmp_path / "calib_tablet.json", map_name="mondrian")
    args = _live_args(tmp_path, "--dry-run", "--preset", _small_preset(), "--seconds", "1", "--idle-s", "1",
                      "--quiet")
    args[args.index("--calib") + 1] = str(tmp_path / "calib_{map}.json")
    lines = []
    rc = no_quartz.main(args, opener=_training_opener(gd, training, []), out=lines.append,
                        window_finder=lambda: dict(WINDOW))
    assert rc == 0, lines
    summ = json.loads((tmp_path / "sum.json").read_text())
    assert summ["calibration"] == str(tmp_path / "calib_tablet.json") and summ["calibration_problems"] == []
    assert summ["calibration_fallback"]["changed"] == ["map mondrian -> park"]
    assert any("using" in s and "calib_tablet.json" in s for s in lines), lines


def test_load_calibration_overrides(tmp_path):
    from bloonsim.live.run import check_calibration, load_calibration

    c = load_calibration("synthetic", map_name="park", my_side="right", hotkeys="on", deselect="none")
    assert c.map_name == "park" and c.my_map_side == "right"
    assert c.layout.options["use_hotkeys"] is True and c.layout.options["deselect"] == "none"
    assert check_calibration(c, map_name="park", my_side="right") == []
    assert len(check_calibration(c, map_name="mine", my_side="left")) == 2
