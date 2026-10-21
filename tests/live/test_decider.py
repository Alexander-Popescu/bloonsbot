"""One Decider for the harness and the live loop (``bloonsim/decision/decider.py``, branch ``act-live``;
docs/decision/DESIGN.md "One Decider for harness and live", docs/ACTION_SPACE_SCOPING_2026-10-19.md §5).

The synthetic trace of ``test_loop.py`` (a headless match exported every tick, replayed through ``ReplayFeed``) is
played twice with the same recorded frames:

* through the live loop (``make_search_player`` -> ``LiveLoop`` in the "as fast as possible" mode: ``DeadlineForks``,
  the decider thread, ``early_submit``, ``warm_up`` before the clock), its player logging to a ``MemorySink``;
* through the harness path (``eval.players.player`` -> ``Recorder(build_inner(spec))`` with a ``log_dir``), the
  player driven frame by frame as the match runner drives one (``act`` on the importer's state at the loop's own
  decision ticks, the same ``since`` tick, ``urgent`` on the loop's event decisions).

The two decision logs must hold equal ``DecisionRecord`` / ``ForkRecord`` lines after ``strip_volatile``
(``declog.diff_records``), the live latency rows carry the records' ``decision_id`` and the loop warms the player up
before its clock starts. ``make_search_player`` / ``build_inner`` are asserted to construct through the Decider with
the same hashes; the behaviour argument is opaque (``.hash``) until ``act-behaviour`` lands.
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from bloonsim.match.actions import SendBloons

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import test_loop as tl  # noqa: E402  (the synthetic trace, the feed, the small budgets)

pytestmark = pytest.mark.needs_game_data

OVERRIDES = dict(tl.SMALL, react_stamp_ticks=11)
MATCH_ID = "synthetic"
SEED = 7


@pytest.fixture(scope="module")
def export(gd, tmp_path_factory):
    """The synthetic trace of ``test_loop.py`` (its ``export`` fixture, rebuilt here: fixtures do not cross modules)."""
    from bloonsim.trace.sim_export import SimExporter, install_dead_task_recorder
    from bloonsim.trace.writer import TraceWriter

    m = tl._match(gd)
    path = tmp_path_factory.mktemp("decider") / "synthetic.btrace"
    ex = SimExporter(m.gd, dead=install_dead_task_recorder(m))
    with TraceWriter(path, header_extra={"match": {"index": 0, "local_slot": 0, "spectating": False,
                                                   "source": "bloonsim"}}, chunk_bytes=16384) as w:
        w.records(ex.header_records(m.state))
        for k in range(tl.TICKS):
            if k in tl.SENDS:
                m.submit(1, [SendBloons(tl.SENDS[k])], at_tick=m.state.tick)
            m.step()
            for slot in (0, 1):
                w.records(ex.frame_records(m.state, slot))
    return path, m.state.config, (ex.tower_names, ex.power_names)


# ------------------------------------------------------------------------------------------------------------------
# the two paths
# ------------------------------------------------------------------------------------------------------------------

def _loop_run(gd, export, think_mode="inline"):
    """The live path: (latency rows, summary, LivePlayer, decision records, warm-up calls (t_start, frames))."""
    from bloonsim.decision.declog import MemorySink
    from bloonsim.live.loop import DryRunActuator, LiveLoop, make_search_player
    from bloonsim.match.match import match_info

    feed, clock = tl._feed(gd, export, fast=True)
    sink = MemorySink()
    lp = make_search_player(gd, 0, match_info(feed.importer.ms, gd, 0), workers=0, clock=clock, overrides=OVERRIDES,
                            log_sink=sink, match_id=MATCH_ID, seed=SEED, think_mode=think_mode)
    act = DryRunActuator(clock)
    loop = LiveLoop(feed, lp, act, clock, realtime=False)
    warm_calls = []
    inner_warm = lp.player.warm_up

    def warm(obs):
        warm_calls.append((loop.t_start, loop.frames, lp.view.state is not None))
        inner_warm(obs)

    lp.player.warm_up = warm
    try:
        summary = loop.run()
    finally:
        lp.forks.close()
    lp.player.log.close()
    return loop.log.rows, summary, lp, sink.records, warm_calls


def _harness_run(gd, export, rows, log_dir, think_mode="inline"):
    """The harness path: the pool factory's player (``Recorder`` around ``build_inner``) driven at the loop's
    decision ticks on the same frames; returns (records, Recorder)."""
    from bloonsim.decision.declog import read_log
    from bloonsim.eval.harness import parse_spec, player_spec
    from bloonsim.eval.players import player
    from bloonsim.live.memobs import memory_visibility
    from bloonsim.match.match import match_info
    from bloonsim.match.observation import build_observation

    ov = dict(OVERRIDES, think_mode=think_mode) if think_mode != "inline" else OVERRIDES
    preset_text = "default," + ",".join(f"{k}={v}" for k, v in ov.items())
    params = parse_spec(f"search:{preset_text}")[0][1]
    spec = player_spec(params, 6, 0, 0, log=(str(log_dir), MATCH_ID, SEED))
    rec = player(spec, gd)
    feed, clock = tl._feed(gd, export, fast=True)
    imp = feed.importer
    view = SimpleNamespace(state=None)
    rec.bind_match(view, 0)
    rec.reset(match_info(imp.ms, gd, 0))
    sched = {int(r["tick"]): r for r in rows}
    seen = []
    while True:
        due = feed.next_due()
        if due is None:
            break
        clock.advance_to(due)
        st = feed.step(timeout=1.0)
        r = sched.get(int(st.observation.tick))
        if r is None:
            continue
        obs = build_observation(imp.ms, gd, 0, memory_visibility(), int(r["since"]))
        view.state = imp.fork()
        try:
            if r["kind"] == "event":
                rec.inner.act(obs, urgent=True)  # the loop's event decision: decide on this frame
            else:
                rec.act(obs)
        finally:
            view.state = None
        seen.append(int(obs.tick))
    assert seen == [int(r["tick"]) for r in rows], "every loop decision was replayed, in order"
    rep = rec.eval_report()  # closes the log with the summary record
    return read_log(rep["decision_log"]), rec


@pytest.fixture(scope="module")
def both(gd, export, tmp_path_factory):
    rows, summary, lp, live_records, warm_calls = _loop_run(gd, export)
    harness_records, rec = _harness_run(gd, export, rows, tmp_path_factory.mktemp("harnesslog"))
    return rows, summary, lp, live_records, warm_calls, harness_records, rec


def test_deferred_loop_equals_deferred_harness(gd, export, tmp_path_factory):
    """Branch ``live-async`` (G3 plan §3.1 test 5): ``think_mode="deferred"`` on both paths, the loop in lockstep
    with its ``ThreadRunner`` (the thinks on the think thread, each act waiting for the thinks due by its tick) and
    the harness with ``InlineRunner(deferred=True)``: equal records, equal ``decider_hash``."""
    from bloonsim.decision.declog import diff_records, typed
    from bloonsim.decision.thinks import InlineRunner
    from bloonsim.live.thinker import ThreadRunner

    rows, summary, lp, live, _warm = _loop_run(gd, export, think_mode="deferred")
    harness, rec = _harness_run(gd, export, rows, tmp_path_factory.mktemp("harnesslog_deferred"),
                                think_mode="deferred")
    assert summary["errors"] == 0, summary.get("first_errors")
    assert isinstance(lp.player.think_runner, ThreadRunner) and isinstance(rec.inner.think_runner, InlineRunner)
    assert lp.player.scfg.think_mode == rec.inner.scfg.think_mode == "deferred"
    live_t = typed(live)
    assert live_t["forks"] and [d for d in live_t["decisions"] if d.thinks_launched], "the feed exercises the thinks"
    diffs = diff_records(live, harness)
    assert not diffs, diffs[:20]
    assert lp.decider.hashes == rec.inner.decider.hashes
    assert lp.decider.hashes["compute_hash"] != tl_inline_hash(gd)
    assert all(r["think_mode"] == "deferred" and r["deadline_ms"] is None for r in rows)
    fin = [e for r in rows for e in r["thinks_finished"] if not e[11]]
    assert fin and all(e[5] == 0 for e in fin), "lockstep: every think on time"
    print(f"\ndeferred: {len(rows)} decisions, {len(live_t['decisions'])} records, {len(live_t['forks'])} fork "
          f"records, {len(fin)} thinks finished, 0 differences")


def tl_inline_hash(gd):
    from bloonsim.decision.decider import Decider

    return Decider.from_preset("default", overrides=dict(OVERRIDES, think_mode="inline")).hashes["compute_hash"]


# ------------------------------------------------------------------------------------------------------------------
# tests
# ------------------------------------------------------------------------------------------------------------------

def test_same_decision_records_on_the_loop_and_the_harness(both):
    from bloonsim.decision.declog import diff_records, strip_volatile, typed

    rows, summary, lp, live, harness, _rec = both[0], both[1], both[2], both[3], both[5], both[6]
    assert summary["errors"] == 0, summary.get("first_errors")
    assert summary["thinks"] >= 2 and summary["event"] >= 2, summary
    live_t, harness_t = typed(live), typed(harness)
    assert live_t["decisions"] and live_t["forks"], "the feed exercises the finders"
    diffs = diff_records(live, harness)
    assert not diffs, diffs[:20]
    # per frame: the same decision ids in the same order, equal records after strip_volatile
    ids_live = [d.ids["decision_id"] for d in live_t["decisions"]]
    ids_harness = [d.ids["decision_id"] for d in harness_t["decisions"]]
    assert ids_live == ids_harness
    for a, b in zip(live, harness):
        assert strip_volatile(a, versions=True) == strip_volatile(b, versions=True)
    print(f"\nframes compared: {len(rows)} decisions, {len(ids_live)} decision records, "
          f"{len(live_t['forks'])} fork records, 0 differences")


def test_latency_rows_reference_decision_ids(both):
    from bloonsim.decision.declog import typed
    from bloonsim.live.loop import LATENCY_FIELDS

    rows, _summary, _lp, live = both[0], both[1], both[2], both[3]
    assert {"decision_id", "decision_logged"} <= set(LATENCY_FIELDS)
    assert all(r["decision_id"] == f"t{r['tick']}" for r in rows)
    logged = {d.ids["decision_id"] for d in typed(live)["decisions"]}
    assert logged, "no decision record"
    assert logged <= {r["decision_id"] for r in rows}
    assert {r["decision_id"] for r in rows if r["decision_logged"]} == logged
    assert all(r["decision_logged"] in (True, False) for r in rows)


def test_warm_up_runs_before_the_clock(both):
    _rows, summary, lp, _live, warm_calls = both[0], both[1], both[2], both[3], both[4]
    assert len(warm_calls) == 1, warm_calls
    t_start, frames, bound = warm_calls[0]
    assert t_start is None and frames == 0 and bound, "warm_up before t_start, before any frame, on a fork"
    assert summary["warm_up_error"] is None and summary["warm_up_ms"] is not None
    assert not [n for n in lp.player.notes if n.startswith("warm_up")], lp.player.notes  # no failure noted


def test_both_paths_construct_through_the_same_decider(both, gd):
    from bloonsim.decision.decider import Decider
    from bloonsim.decision.forkpool import InProcessExecutor
    from bloonsim.live.loop import DeadlineForks

    _rows, summary, lp, live, _warm, harness, rec = both
    d_live, d_harness = lp.decider, rec.inner.decider
    assert isinstance(d_live, Decider) and isinstance(d_harness, Decider)
    assert d_live.compute == d_harness.compute and d_live.hashes == d_harness.hashes
    assert summary["decider"]["decider_hash"] == d_live.hashes["decider_hash"]
    # the live executor: an owned in-process executor behind DeadlineForks; the harness: the player's own default
    assert isinstance(lp.forks, DeadlineForks) and isinstance(lp.forks.inner, InProcessExecutor)
    assert lp.player._forks is lp.forks and d_live.executor.describe() == {"kind": "inproc", "workers": 0}
    assert d_harness.executor.describe() == {"kind": "default", "workers": None}
    # the hashes are in the header and in every record of both logs
    for recs in (live, harness):
        head = recs[0]
        assert head["type"] == "header" and head["versions"]["decider_hash"] == d_live.hashes["decider_hash"]
        for r in recs[1:-1]:
            assert r["versions"]["decider_hash"] == d_live.hashes["decider_hash"]
            assert r["versions"]["behaviour_hash"] == d_live.hashes["behaviour_hash"]


def test_build_inner_and_make_search_player_use_the_decider(gd):
    from bloonsim.decision.config import preset
    from bloonsim.decision.decider import Decider, Executor, OpponentModel
    from bloonsim.decision.declog import versions
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.eval.harness import parse_spec, player_spec
    from bloonsim.eval.players import build_inner

    sp = build_inner(player_spec(parse_spec("search:default,kill_finder_forks=8")[0][1], 6, 0, 0), gd)
    assert isinstance(sp, SearchPlayer) and isinstance(sp.decider, Decider)
    assert sp.scfg == preset("default,kill_finder_forks=8") and sp._forks is None  # resolved at reset, as before
    assert sp.name == "search:default" and sp.priors is None
    # act-behaviour: the Decider resolves the real Behaviour (SearchConfig.behaviour, "default") and stamps its hash
    from bloonsim.decision.behaviour import Behaviour, load_behaviour

    assert isinstance(sp.decider.behaviour, Behaviour) and sp.behaviour is sp.decider.behaviour
    v = versions(sp.scfg, behaviour=sp.behaviour)
    assert sp.log_versions["behaviour_hash"] == v["behaviour_hash"] == load_behaviour("default").hash
    assert sp.log_versions["compute_hash"] == v["compute_hash"]
    assert sp.log_versions["opponent_model_hash"] == v["opponent_model_hash"]
    alt = Decider.from_preset("default", behaviour="test_alt").build(gd)
    assert alt.behaviour.name == "test_alt" and alt.decider.compute.behaviour == "test_alt"
    assert alt.log_versions["behaviour_hash"] == load_behaviour("test_alt").hash != v["behaviour_hash"]
    assert Decider.from_preset("default,behaviour=test_alt").hashes == alt.decider.hashes
    # the opponent model names the cash preset; the opaque behaviour's hash replaces the placeholder
    d = Decider(behaviour=SimpleNamespace(hash="beh0123456789abcd", name="x"), compute=preset("default"),
                opponent_model=OpponentModel(cash_bound="worst_case"), executor=Executor(workers=0))
    assert d.compute.cash_bound == "worst_case" and d.hashes["behaviour_hash"] == "beh0123456789abcd"
    assert d.hashes["decider_hash"] != sp.decider.hashes["decider_hash"]
    p2 = d.build(gd)
    assert p2.behaviour is d.behaviour and p2.scfg.cash_bound == "worst_case"
    assert type(p2._forks).__name__ == "InProcessExecutor"
    assert Decider(compute=preset("default")).hashes["behaviour_hash"] == v["behaviour_hash"]
    assert Decider(compute=preset("default")).behaviour is load_behaviour("default")
    assert d.describe()["executor"] == {"kind": "inproc", "workers": 0} and d.describe()["behaviour"] == "x"
    # from_preset carries overrides and the given pool object
    pool = SimpleNamespace(workers=3)
    d3 = Decider.from_preset("default", overrides={"kill_finder_forks": 5}, pool=pool, priors={"a": 1})
    assert d3.compute.kill_finder_forks == 5 and d3.executor.resolve(gd, d3.compute) is pool
    assert d3.hashes["opponent_model_hash"] != d.hashes["opponent_model_hash"]
