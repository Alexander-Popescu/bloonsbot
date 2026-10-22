"""The input layer's power readiness is the engine's activation rule (branch ``live-powerready``).

The E4 readiness dry run (G3 plan §6.2 step 2) on ``battles_tv/btdb_20261017_163720_mine_Arena_m1`` had 2 plan errors,
both ``ActivatePower(TowerPower_Boost)`` "not ready (button greyed)", at decisions ``t20301`` and ``t20363``. The
reaction policy issued them (reaction set ``Boost+sell_buy``, triggers ``rbe=616`` / ``rbe=824``): the reaction
catalogue offers a power still cooling down when it is ready within ``ReactionConfig.ready_slack_s`` (5 s) and
relies on the engine's ``POWER_NOT_READY`` refusal and its retry (``RETRY_REASONS``). The recorded player had used
Tower Boost in frame 18570, so the tracker shows ``elapsed`` 28.8664 in frame 20301 (ready in 1.13 s) and 29.89972 in
20363 (0.10 s); the decision records show the same (``me.powers`` ``ready_in`` 1.13 / 0.1). The input layer's check
was right; the engine refuses both too. So the actuator now treats the engine's refusal as the engine does
(:func:`bloonsim.live.actuate.power_refusal`): no click, an actuation row with ``rejected`` = ``power_not_ready``
(not a plan error) and, armed, the rejected ``ActionResult`` noted to the feed so the policy retries.

The window here (frames 20296-20372 of that trace, imported through the live importer as the replay does) pins:
``power_refusal`` on the Observation of every tick equals the engine's verdict on a fork of the same state (an
``ActivatePower`` submitted for the next step: refused through frame 20369, ``elapsed`` 29.99971; accepted from 20370,
30.01638: the 901-update rule of ES §9.1 after a use, no off-by-one); the planner, the dry-run actuator and the armed
actuator (a recording backend, never an input backend) on the two ticks of the dry run.
"""

from __future__ import annotations

import dataclasses
from types import SimpleNamespace

import pytest

from tests.conftest import needs_trace, trace_path

TRACE = trace_path("battles_tv/btdb_20261017_163720_mine_Arena_m1.btrace")
TB = "TowerPower_Boost"
#: the two ActivatePower plan errors of the E4 readiness dry run (decision ticks)
DRY_RUN_TICKS = (20301, 20363)
#: the last refused and the first accepted tick of the use (the tracker reaches 30 s in frame 20370)
LAST_REFUSED, FIRST_READY = 20369, 20370
WINDOW = range(20296, 20373)

pytestmark = [pytest.mark.needs_game_data, needs_trace(TRACE)]


@pytest.fixture(scope="module")
def window():
    """{tick: (Observation of slot 0, the engine's verdict on ActivatePower(TB) submitted after it)} over WINDOW, and
    the importer (stopped at the window's end)."""
    from bloonsim.live.importer import Importer, LiveContext, snapshots_of
    from bloonsim.live.memobs import memory_visibility
    from bloonsim.match.actions import ActivatePower
    from bloonsim.match.match import Match
    from bloonsim.match.observation import build_observation
    from bloonsim.trace import dataset as DS

    tc = DS.open_context(str(TRACE))
    imp = Importer(LiveContext.from_trace_context(tc))
    out = {}
    for s in snapshots_of(tc.trace.frames()):
        imp.update(s)
        tick = int(imp.ms.tick)
        if tick < WINDOW[0]:
            continue
        if tick > WINDOW[-1]:
            break
        obs = build_observation(imp.ms, imp.gd, 0, memory_visibility(), tick - 1)
        fork = imp.fork()  # the replay's think forks: a TV trace is played as a match (LiveLoop fork_config)
        fork.config = dataclasses.replace(fork.config, spectator=False)
        m = Match.from_state(fork, imp.gd)
        at = m.tick
        m.submit(0, [ActivatePower(TB)])
        m.step()
        res = [r for r in m.state.action_results if r.tick == at and isinstance(r.action, ActivatePower)]
        assert len(res) == 1, (tick, res)
        out[tick] = (obs, res[0])
    assert sorted(out) == list(WINDOW)
    return out, imp


def test_power_refusal_is_the_engines_verdict_on_every_tick(window):
    from bloonsim.match.actions import RejectReason

    from bloonsim.live.actuate import power_refusal

    rows, _ = window
    for tick, (obs, res) in rows.items():
        why = power_refusal(obs, TB)
        assert why == (None if res.accepted else res.reason), (tick, why, res)
        assert (why is None) == (tick >= FIRST_READY), tick
    for tick in DRY_RUN_TICKS:
        obs, res = rows[tick]
        assert res.reason == RejectReason.POWER_NOT_READY, "the engine refuses the dry run's two activations too"
        pv = next(p for p in obs.me.powers if p.power == TB)
        assert pv.uses_left == 1 and pv.ready_in > 0.0
    assert next(p for p in rows[20301][0].me.powers if p.power == TB).ready_in == pytest.approx(1.1336, abs=1e-4)
    assert next(p for p in rows[20363][0].me.powers if p.power == TB).ready_in == pytest.approx(0.10028, abs=1e-4)
    assert rows[LAST_REFUSED][1].reason == RejectReason.POWER_NOT_READY and rows[FIRST_READY][1].accepted


def _planner(imp):
    from bloonsim.live.run import load_calibration, planner_for

    cal = load_calibration("synthetic", map_name=imp.ctx.config.map_name, my_side=imp.ms.sides[0].map_side)
    return planner_for(cal, imp.gd, imp, 0)


def _stamped(obs, t=0.0):
    est = SimpleNamespace(observation=obs)
    return SimpleNamespace(seq=int(obs.tick), estimate=est, observation=obs, t_capture_start=t, t_capture_end=t,
                           t_perceived=t, t_built=t, game_t=t)


def test_the_planner_refuses_by_the_engine_rule_and_the_hud_agrees(window):
    from bloonsim.live.actuate import GameRefusal, MemEstimateShim
    from bloonsim.match.actions import ActivatePower, RejectReason
    from bloonsim.screen.actuator import PlanError

    rows, imp = window
    pl = _planner(imp)
    for tick in DRY_RUN_TICKS + (LAST_REFUSED,):
        sh = MemEstimateShim(_stamped(rows[tick][0]), pl.tracker, gd=imp.gd)
        assert not next(p for p in sh.hud.powers if p.power == TB).enabled
        with pytest.raises(GameRefusal) as e:
            pl.plan(ActivatePower(TB), sh)
        assert isinstance(e.value, PlanError) and e.value.reject == RejectReason.POWER_NOT_READY
    sh = MemEstimateShim(_stamped(rows[FIRST_READY][0]), pl.tracker, gd=imp.gd)
    assert next(p for p in sh.hud.powers if p.power == TB).enabled
    steps = pl.plan(ActivatePower(TB), sh)
    assert [s for s in steps if s.kind == "verify"] and any(s.kind in ("key", "click") for s in steps)


class _Feed:
    def __init__(self, imp):
        self.importer = imp
        self.results = []

    def note_results(self, results):
        self.results.extend(results)


def _actuator(imp, backend, *, dry_run):
    from bloonsim.live.actuate import GuardResult, ScreenActuator
    from bloonsim.screen.actuator import AsyncExecutor

    ex = AsyncExecutor(backend, _planner(imp), retries=0, verify=False, start=False, sleep=lambda s: None)
    guard = None if dry_run else GuardResult(True, "test: a recording backend, no input", mode="Training")
    feed = _Feed(imp)
    return ScreenActuator(feed, ex, dry_run=dry_run, guard=guard, synchronous=True, max_rate_s=None,
                          max_actions=None), feed


def test_dry_run_rows_are_rejections_not_plan_errors(window):
    from bloonsim.match.actions import ActivatePower
    from bloonsim.screen.actuator import DryRunBackend

    rows, imp = window
    act, feed = _actuator(imp, DryRunBackend(), dry_run=True)
    for i, tick in enumerate(DRY_RUN_TICKS + (FIRST_READY,)):
        act.observe(_stamped(rows[tick][0], t=float(i)))
        act.submit(ActivatePower(TB), decision=i + 1, tick=tick, early=True)
    act.close()
    r1, r2, r3 = act.rows
    for r in (r1, r2):
        assert not r["ok"] and not r["plan_error"] and r["rejected"] == "power_not_ready", r
        assert r["reason"].startswith("refused by the game rule: power_not_ready"), r
        assert r["t_first_input"] is None, "nothing clicked"
    assert r3["ok"] and r3["rejected"] is None and r3["t_first_input"] is not None
    s = act.summary()
    assert s["plan_error_total"] == 0 and s["rejected"] == {"power_not_ready": 2} and s["rejected_total"] == 2
    assert feed.results == [], "a dry run notes no result"


def test_armed_rejection_is_noted_like_the_engines_and_retried(window):
    from bloonsim.decision.reactions import RETRY_REASONS
    from bloonsim.match.actions import ActivatePower, RejectReason

    rows, imp = window

    class Recorder:  # a recording stand-in: never an input backend
        def __init__(self):
            self.events = []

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

    rec = Recorder()
    act, feed = _actuator(imp, rec, dry_run=False)
    tick = DRY_RUN_TICKS[0]
    act.observe(_stamped(rows[tick][0]))
    act.submit(ActivatePower(TB), decision=1, tick=tick, early=True)
    act.close()
    assert rec.events == [], "a refused power posts no input"
    assert len(feed.results) == 1
    r = feed.results[0]
    assert not r.accepted and r.reason == RejectReason.POWER_NOT_READY and r.action == ActivatePower(TB)
    assert r.reason == rows[tick][1].reason, "the result the engine gives in a headless match"
    assert r.reason.value in RETRY_REASONS, "the reaction policy re-issues it at its next decision"
