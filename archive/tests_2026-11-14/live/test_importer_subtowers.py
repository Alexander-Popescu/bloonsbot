"""CreateTower sub-towers (Engineer sentries) in the live fork base (branch ``fork-subtowers``).

E10 match 2 (``game_data/live_sessions/e10_match2``): from the first sentry of the lottery Engineer (sentry 508, trace
tick ~4790, round 5) every fork raised ``NativeRequired: tower_state: sub-tower of a non-tower parent``: the importer
took the sentry out of its Engineer's ``children`` while the engine (``engine.subtowers._create``) and the fast bridge
(``bridge._tower_reason``) keep it there. Live, 92 of the 190 decisions from tick 4990 on errored and no think
finished for the rest of the match; the dry chain on the trace logged 1961 decision errors.

* a planted Engineer + sentry: the sentry joins its Engineer (the tower with the CreateTower task, not the nearest
  tower), the fork passes the bridge and runs natively, its tower list is right, the TowerLifetime runs;
* a sub-tower the bridge refuses leaves the fork with one note (never the importer's state), not every think;
* the match-2 trace, ticks 4800-5400: every fork is native, the sentries' lifetimes end in the frame the game last
  lists them, and the dry chain replays the window with decisions and no error.
"""

from __future__ import annotations

import json

import pytest

from tests.conftest import game_data_path, require_trace
from tests.live.test_gate_fixes import _frame, _importer, _tower

pytestmark = pytest.mark.needs_game_data

MATCH2 = game_data_path("live_sessions/e10_match2/traces/validation/btdb_20261103_153445_frozen_river_Arena_m1.btrace")


def _native():
    pytest.importorskip("bloonsim._cfull")


def _planted(gd, *, dart_xy=(205.0, 240.0)):
    """Frame 0: an Engineer and a Dart (nearer the sentry spot); frame 1: the Engineer's sentry appears."""
    from bloonsim.live.memstate import LiveSnapshot

    imp, ex = _importer(gd)
    eng = _tower(ex, 648, "MonkeyEngineer", 49.9, 233.6)
    dart = _tower(ex, 649, "DartMonkey", *dart_xy)
    sentry = _tower(ex, 10650, "MonkeyEngineerSentry", 201.9, 239.3)
    for t, tw in enumerate([[eng, dart], [eng, dart, sentry]]):
        imp.update(LiveSnapshot(tick=t, frames={0: _frame(0, t, tw), 1: _frame(1, t)}, seq=t))
    return imp, ex


def _by_type(side):
    return {t.type_name: t for t in side.towers.values()}


def test_sentry_joins_its_engineer_and_the_fork_runs_natively(gd):
    _native()
    from bloonsim.fast.bridge import _tower_reason, check_supported
    from bloonsim.fast.rollout import Rollout
    from bloonsim.live.loop import fork_base

    imp, _ex = _planted(gd)
    side = imp.ms.sides[0]
    tw = _by_type(side)
    eng, dart, sentry = tw["MonkeyEngineer"], tw["DartMonkey"], tw["MonkeyEngineerSentry"]
    assert sentry.kind == "subtower" and sentry.parent_id == eng.id, "the CreateTower owner, not the nearest tower"
    assert eng.children == [sentry.id] and dart.children == []
    assert sentry.round_lifetime_left == pytest.approx(25.0), "MonkeyEngineerSentry's TowerLifetime"
    fork = fork_base(imp)
    assert [(t.type_name, t.kind, t.parent_id) for t in fork.sides[0].towers.values()] == [
        ("MonkeyEngineer", "tower", None), ("DartMonkey", "tower", None),
        ("MonkeyEngineerSentry", "subtower", eng.id)]
    assert all(_tower_reason(gd, s, t) is None for s in fork.sides for t in s.towers.values())
    assert check_supported(fork, gd) is None
    r = Rollout(fork, gd, require_native=True)
    r.step(30)
    assert r.native and r.python_ticks == 0
    assert not imp.fork_dropped


def test_sentry_lifetime_runs_while_a_round_is_active(gd):
    from bloonsim.live.memstate import LiveSnapshot

    imp, ex = _importer(gd)
    imp.ms.sides[0].round.active = True  # (the planted frames carry no round record: the importer keeps the flag)
    eng = _tower(ex, 648, "MonkeyEngineer", 49.9, 233.6)
    sentry = _tower(ex, 10650, "MonkeyEngineerSentry", 101.9, 239.3)
    for t in (0, 1, 60, 1200, 1500):
        imp.update(LiveSnapshot(tick=t, frames={0: _frame(0, t, [eng, sentry]), 1: _frame(1, t)}, seq=t))
        st = _by_type(imp.ms.sides[0])["MonkeyEngineerSentry"]
        if t == 60:
            assert st.round_lifetime_left == pytest.approx(24.0, abs=1e-5)
        if t == 1200:
            assert st.round_lifetime_left == pytest.approx(5.0, abs=1e-5)
    # the game lists a sentry for 1500 ticks (match 2: every sentry); in its last frame the fork expires it next step
    assert st.round_lifetime_left == pytest.approx(1 / 60, abs=1e-6)
    imp.update(LiveSnapshot(tick=1601, frames={0: _frame(0, 1601, [eng]), 1: _frame(1, 1601)}, seq=1601))
    assert list(_by_type(imp.ms.sides[0])) == ["MonkeyEngineer"] and not imp.sub_life[0]
    assert imp.ms.sides[0].towers[_by_type(imp.ms.sides[0])["MonkeyEngineer"].id].children == []


def test_selling_the_engineer_flags_its_sentry(gd):
    """With the sentry in ``children`` the engine's own removal flags it sold and nulls its parent."""
    from bloonsim.live.memstate import LiveSnapshot

    imp, ex = _planted(gd)
    dart = _tower(ex, 649, "DartMonkey", 205.0, 240.0)
    sentry = _tower(ex, 10650, "MonkeyEngineerSentry", 201.9, 239.3)
    imp.update(LiveSnapshot(tick=2, frames={0: _frame(0, 2, [dart, sentry]), 1: _frame(1, 2)}, seq=2))
    st = _by_type(imp.ms.sides[0])["MonkeyEngineerSentry"]
    assert st.flags.get("sold") and st.parent_id is None


def test_a_sub_tower_the_bridge_refuses_is_dropped_from_the_fork_with_one_note(gd):
    _native()
    from bloonsim.fast.bridge import _tower_reason
    from bloonsim.live.loop import fork_base

    imp, _ex = _planted(gd)
    sentry = _by_type(imp.ms.sides[0])["MonkeyEngineerSentry"]
    sentry.flags["mystery"] = 1  # an object the C++ engine does not carry
    assert _tower_reason(gd, imp.ms.sides[0], sentry) is not None
    for _ in range(3):
        fork = fork_base(imp)
        assert [t.type_name for t in fork.sides[0].towers.values()] == ["MonkeyEngineer", "DartMonkey"]
        assert all(not t.children for t in fork.sides[0].towers.values())
        assert all(_tower_reason(gd, s, t) is None for s in fork.sides for t in s.towers.values())
    assert list(imp.fork_dropped) == [(0, sentry.id)] and "tower flags" in imp.fork_dropped[(0, sentry.id)]
    assert sum("dropped from the forks" in n for n in imp.ctx.notes) == 1
    assert sentry.id in imp.ms.sides[0].towers, "the importer's own state (the Observation's) keeps it"


def test_match2_forks_with_sentries_are_native():
    """Trace ticks 4700-5400 of E10 match 2 (sentries 508, 549, 613 of Engineer 445): every fork passes the bridge,
    each sentry is its Engineer's child, and sentry 508's lifetime runs from its first frame."""
    _native()
    from bloonsim.fast.bridge import check_supported
    from bloonsim.live.importer import Importer, LiveContext, snapshots_of
    from bloonsim.live.loop import fork_base
    from bloonsim.trace import dataset as DS

    tc = DS.open_context(str(require_trace(MATCH2)))
    imp = Importer(LiveContext.from_trace_context(tc))
    seen: set[int] = set()
    first: dict[int, int] = {}
    for s in snapshots_of(tc.trace.frames()):
        imp.update(s)
        for t in imp.ms.sides[0].towers.values():
            if t.kind == "subtower":
                first.setdefault(t.id, s.tick)
        if s.tick >= 4700 and s.tick % 60 == 0:
            fork = fork_base(imp)
            assert check_supported(fork, imp.gd) is None, s.tick
            for t in fork.sides[0].towers.values():
                if t.kind == "subtower":
                    par = fork.sides[0].towers[t.parent_id]
                    assert par.type_name == "MonkeyEngineer" and t.id in par.children
                    left = 25.0 - (s.tick - first[t.id]) / 60.0
                    assert t.round_lifetime_left == pytest.approx(left, abs=1e-3), (s.tick, t.id)
                    seen.add(t.id)
        if s.tick >= 5400:
            break
    assert {508, 549, 613} <= seen
    assert not imp.fork_dropped


def test_match2_replay_window_decides_without_errors(tmp_path):
    """The dry chain from trace tick 4800 for 600 ticks (it raised on every decision before): decisions, thinks,
    no error."""
    _native()
    from bloonsim.live.run import main

    trace = require_trace(MATCH2)
    lat, summ = tmp_path / "lat.jsonl", tmp_path / "sum.json"
    main(["replay", str(trace), "--calib", "synthetic", "--fast", "--preset", "default,behaviour=pro", "--think-mode",
          "inline", "--workers", "2", "--skip-ticks", "4800", "--max-ticks", "600", "--latency-log", str(lat),
          "--summary", str(summ)], out=lambda s: None)
    loop = json.loads(summ.read_text())["loop"]
    assert loop["warm_up_error"] is None, loop["warm_up_error"]
    assert loop["errors"] == 0, loop.get("first_errors")
    assert loop["decisions"] >= 10  # [W10] the root decides every 60 ticks (and on events): ~10 in 600 ticks
    rows = [json.loads(x) for x in lat.read_text().splitlines()]
    assert rows and not any(r.get("error") for r in rows)
