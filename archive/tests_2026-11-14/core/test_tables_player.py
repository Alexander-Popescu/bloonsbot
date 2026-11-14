"""[T9] The table player (``bloonsim/decision_core/player.py``) and the runner's incremental mode
(``decision_core/runner.py``).

* The runner in incremental mode on the T5 synthetic round-13 Park board (``tests/lab/test_offence.py``) with a
  2-worker pool and the scheduler's thread: after the first refresh ``on_state`` returns in under 100 ms (an
  unchanged state, a minor change of ours that re-bases the OffenceLab, a minor change of his that waits for the
  DefenceLab's generation) and never restarts the labs on an unchanged board.
* The player with the in-process executor on the same board: every decision stays within its lab budget (plus one
  job's overrun), a decision is made once the hold row lands, and the ``tables/1`` rows (after a ``tables/1``
  header) go to the sink.
* The hold-back rule on a stub runner and core: no hold row or a hold row older than 600 ticks holds back; falling
  lives lift the staleness limit and the freshest rows decide.
"""

from __future__ import annotations

import time
import warnings
from dataclasses import dataclass, field
from types import SimpleNamespace

import pytest

LOADOUT = ("DartMonkey", "TackTower", "BananaFarm")
OFFENCE = {"latency_draws": ((0.5, 1.0),), "include_no_reaction": False, "max_rows": 60}
DEFENCE = {"horizons": ("now", "+1"), "max_threats": 6, "max_answers": 40}
LIGHT = {"offence_kw": OFFENCE, "defence_kw": DEFENCE}


def _belief():
    from bloonsim.opponent.belief import Belief
    from bloonsim.opponent.types import load_types

    return Belief(tuple(load_types()))


# ------------------------------------------------------------------------------------------------------------------
# the runner's incremental on_state
# ------------------------------------------------------------------------------------------------------------------

@pytest.mark.needs_game_data
def test_incremental_on_state_returns_at_once_with_two_workers(gd):
    from bloonsim.decision_core.runner import LabRunner
    from tests.lab.test_offence import board

    st = board(gd, "weak")
    tick = int(st.tick)
    belief = _belief()
    runner = LabRunner(gd, workers=2, loadout=LOADOUT, incremental=True, reserve_core_workers=0, **LIGHT)

    def applied(t0):
        while runner.pending():
            assert time.perf_counter() - t0 < 30.0, runner.stats()
            time.sleep(0.005)

    try:
        t0 = time.perf_counter()
        runner.on_state(st, 0, tick, belief)
        first = time.perf_counter() - t0
        assert runner.pending() == ("defence", "offence") and runner.rebases == {"offence": 0, "defence": 0}
        runner.start()
        applied(t0)
        assert runner.rebases == {"offence": 1, "defence": 1}
        while runner.latest().row("answer", "hold") is None:
            assert time.perf_counter() - t0 < 90.0, runner.stats()
            time.sleep(0.01)
        t_hold = time.perf_counter() - t0
        walls = {}
        # 1. the same board a second later: nothing re-based
        s1 = board(gd, "weak")
        a = time.perf_counter()
        runner.on_state(s1, 0, tick + 60, belief)
        walls["unchanged"] = time.perf_counter() - a
        assert runner.pending() == () and runner.rebases == {"offence": 1, "defence": 1}, runner.last
        # 2. our cash up $150 (a minor change of the OffenceLab's funding): the OffenceLab is re-based (on the thread)
        s2 = board(gd, "weak")
        s2.players[0].cash = float(s2.players[0].cash) + 150.0
        a = time.perf_counter()
        runner.on_state(s2, 0, tick + 120, belief)
        walls["offence_minor"] = time.perf_counter() - a
        applied(a)
        split = {k: runner.last["offence"].get(k) for k in ("base_s", "enumerate_s", "submit_s")}
        assert runner.last["offence"]["rebased"] == "minor" and runner.rebases["offence"] == 2
        # 3. his cash up $300 (a minor change of the DefenceLab): it waits for the running generation
        s3 = board(gd, "weak")
        s3.players[0].cash = float(s2.players[0].cash)
        s3.players[1].cash = float(s3.players[1].cash) + 300.0
        done = runner.defence.stats().get("done")
        n_def = runner.rebases["defence"]
        a = time.perf_counter()
        runner.on_state(s3, 0, tick + 180, belief)
        walls["defence_minor"] = time.perf_counter() - a
        applied(a)
        assert runner.rebases["defence"] == n_def + int(bool(done))
        # 4. a major change (we lost a life) re-bases the DefenceLab whatever its generation
        s4 = board(gd, "weak")
        s4.players[0].cash = float(s3.players[0].cash)
        s4.players[1].cash = float(s3.players[1].cash)
        s4.players[0].lives = int(s4.players[0].lives) - 1
        n_def = runner.rebases["defence"]
        a = time.perf_counter()
        runner.on_state(s4, 0, tick + 200, belief)
        walls["defence_major"] = time.perf_counter() - a
        applied(a)
        assert runner.rebases["defence"] == n_def + 1 and runner.last["defence"]["rebased"] == "major"
        time.sleep(0.5)
        st_ = runner.stats()
        assert st_["scheduler"]["errors"] == 0, st_["scheduler"]["last_error"]
        assert st_["thread_errors"] == 0, st_["thread_last_error"]
    finally:
        runner.close()
    warnings.warn(f"incremental on_state (2 workers, r13 weak board): first {first * 1000:.0f} ms, hold row after "
                  f"{t_hold:.2f} s, then " + ", ".join(f"{k} {v * 1000:.1f} ms" for k, v in walls.items())
                  + f"; defence generation done at step 3: {done}; timings {st_['timings']}; offence split {split}")
    for k, v in walls.items():
        assert v < 0.1, (k, v, st_["timings"])


# ------------------------------------------------------------------------------------------------------------------
# the player on a real board, in process
# ------------------------------------------------------------------------------------------------------------------

@pytest.mark.needs_game_data
def test_player_decides_within_the_budget_and_writes_tables_records(gd):
    from bloonsim.decision_core.player import TablesPlayer
    from bloonsim.decision_core.record import SCHEMA
    from bloonsim.fork.pool import InProcessExecutor
    from bloonsim.live.declog import MemorySink
    from bloonsim.match.match import Match
    from tests.lab.test_offence import board

    m = Match.from_state(board(gd, "weak"), gd)
    sink = MemorySink()
    budget = 1.0
    p = TablesPlayer(gd, executor=InProcessExecutor(strict=False), log_sink=sink, towers=LOADOUT,
                     lab_budget_s=budget, runner_kw=LIGHT)
    p.bind_match(m, 0)
    p.reset(m.info(0))
    walls = []
    try:
        for _ in range(12):
            obs = m.observe(0)
            p._next = 0  # every call decides (the test drives the period)
            t0 = time.perf_counter()
            p.act(obs)
            walls.append(time.perf_counter() - t0)
            if p.decisions:
                break
            m.step(60)
    finally:
        p.close()
    rows = sink.records
    assert rows[0]["type"] == "header" and rows[0]["schema"] == SCHEMA and rows[0]["player"] == "tables"
    recs = [r for r in rows if r.get("type") == "tables"]
    assert recs and all(r["schema"] == SCHEMA for r in recs)
    assert p.decisions >= 1, [r["held_back"] for r in recs]
    last = recs[-1]
    assert last["decision"] is not None and last["held_back"] is None and last["hold"]["key"] == "hold"
    assert last["hold_age_ticks"] is not None and last["hold_age_ticks"] <= 600
    assert rows[-1]["type"] == "summary"
    one_job = 2.5  # an in-process job runs its forks in the collect: one job may overrun the budget
    for r in recs:
        assert r["timings"]["decide_wall_s"] <= budget + one_job, r["timings"]
    warnings.warn(f"TablesPlayer in process (r13 weak board, budget {budget} s): {len(recs)} records, first "
                  f"decision {last['decision']['id']} ({last['decision']['how']}) after {len(recs)} calls; decide "
                  f"walls {[round(w, 2) for w in walls]} s; held back {[r['held_back'] for r in recs[:-1]]}; "
                  f"forks {last['lab']['scheduler']['forks_run']}")


# ------------------------------------------------------------------------------------------------------------------
# the hold-back rule, on a stub runner and core
# ------------------------------------------------------------------------------------------------------------------

def _snap(hold_tick):
    from bloonsim.lab.store import TableStore

    store = TableStore()
    if hold_tick is not None:
        store.publish(lambda d: d.put("answer", {"key": "hold", "kind": "answer", "base_tick": int(hold_tick),
                                                 "confidence": {"forks": 3}, "p_death_expected": 0.0}),
                      tick=int(hold_tick))
    return store.latest()


class _StubRunner:
    def __init__(self, snap):
        self.snap = snap
        self.timings = {}
        self.economy_moves = []
        self.bad_spots = ()
        self.states = []
        self.steps = []
        self.invalidated = []
        self.running = False

    def on_state(self, state, me, tick, belief=None):
        self.states.append(int(tick))
        return self.snap

    def step(self, budget_s):
        self.steps.append(budget_s)
        return {"steps": 0, "wall_s": 0.0, "idle": True, "rows": 0}

    def latest(self):
        return self.snap

    def context(self, *, seq=0, cash=None):
        from bloonsim.decision_core.interface import CoreContext

        return CoreContext(seq=seq)

    def stats(self):
        return {"scheduler": {"forks_run": 0}}

    def invalidate(self, labs=("offence", "defence")):
        self.invalidated.append(len(self.states))

    def close(self):
        pass


@dataclass
class _StubCore:
    max_staleness_ticks: int = 600
    p_floor: float = 0.02
    calls: list = field(default_factory=list)
    act: bool = False

    def decide(self, tables, *, eco, belief, obs, state, me, tick, ctx):
        from bloonsim.decision_core.interface import Decision
        from bloonsim.match.actions import SendBloons

        self.calls.append(self.max_staleness_ticks)
        if self.act:
            return Decision(tick=int(tick), round=1, kind="economy", how="p2", keys={"economy": "eco:x"},
                            actions=((0, SendBloons("RedGroup1")),), cost=25.0, sells=(), reason="stub", p1={},
                            p3={}, table_versions={}, tables_version=0, token="tok")
        return Decision(tick=int(tick), round=1, kind="hold", how="hold", keys={}, actions=(), cost=0.0, sells=(),
                        reason="stub", p1={}, p3={}, table_versions={}, tables_version=0)


def _stub_player(snap):
    from bloonsim.decision_core.player import TablesPlayer
    from bloonsim.live.declog import MemorySink

    core = _StubCore()
    p = TablesPlayer(None, log_sink=MemorySink(), core=core, lab_budget_s=0.5)
    p.info = SimpleNamespace(player=0, map_name="park")
    p.index = 0
    p.log = None
    p.runner = _StubRunner(snap)
    st = SimpleNamespace(players=[SimpleNamespace(lives=150), SimpleNamespace(lives=150)])
    p.bind_match(SimpleNamespace(state=st), 0)
    return p, core


def _obs(tick, lives=150):
    return SimpleNamespace(tick=int(tick), round=10, player=0, me=SimpleNamespace(lives=int(lives), cash=500.0))


def test_no_hold_row_holds_back():
    p, core = _stub_player(_snap(None))
    assert p._decide(_obs(1000), busy=False) == []
    assert p.held_back == 1 and p.decisions == 0 and core.calls == []
    assert p.last_record["held_back"] == "no hold row" and p.last_record["decision"] is None
    assert p.runner.steps == [pytest.approx(0.5, abs=0.05)]  # the headless budget, stepped inside the decision


def test_stale_hold_row_holds_back_unless_lives_fall():
    p, core = _stub_player(_snap(100))
    p._decide(_obs(500), busy=False)  # 400 ticks old: decides
    assert p.decisions == 1 and core.calls == [600] and p.last_record["hold_age_ticks"] == 400
    p._decide(_obs(800), busy=False)  # 700 ticks old, lives steady: held back
    assert p.decisions == 1 and p.held_back == 1 and core.calls == [600]
    assert p.last_record["held_back"].startswith("hold row 700 ticks old")
    p._decide(_obs(860, lives=140), busy=False)  # lives fell within 300 ticks: the freshest rows decide
    assert p.decisions == 2 and core.calls[-1] > 10 ** 6
    assert "stale_rows_lives_falling" in p.last_record["decision"]["flags"] and p.last_record["lives_falling"]
    p._decide(_obs(1300, lives=140), busy=False)  # no loss in the last 300 ticks: held back again
    assert p.held_back == 2 and p.decisions == 2


def test_after_an_action_the_next_decision_waits_for_rows_that_know_it():
    p, core = _stub_player(_snap(100))
    core.act = True
    p._decide(_obs(160), busy=False)  # acts: queued (the harness issue), both labs re-based on the next state
    assert p.decisions == 1 and p._queue and p.transaction is not None
    assert p.runner.invalidated == [1] and p._acted_tick == 160
    p._queue = []
    p._decide(_obs(220), busy=False)  # the hold row (t100) predates the action at t160: held back, re-base asked
    assert p.decisions == 1 and p.held_back == 1 and p.last_record["held_back"].startswith("tables predate")
    assert p.runner.invalidated == [1, 1]
    p.runner.snap = _snap(220)  # the re-based hold row
    p._decide(_obs(280), busy=False)
    assert p.decisions == 2 and p.last_record["held_back"] is None
