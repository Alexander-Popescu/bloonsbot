"""Live-loop plumbing offline: timestamped observations and the reaction-delay hook, the asynchronous executor
(never blocks its caller), and the real-time synthetic loop -- a ``SimGameWindow`` running on the wall clock,
captured on its own thread, read by the estimator at 10 Hz while 20 actions are executed and verified.
Nothing touches the real screen or input."""

from __future__ import annotations

import dataclasses
import json
import time
from types import SimpleNamespace

import pytest

from bloonsim.screen.synth import SIM_UI_OCCLUDERS


def _stamped(seq, t0, cap=0.02, wait=0.0, perceive=0.05, build=0.01, estimate=None):
    from bloonsim.screen.live import StampedObservation

    t1 = t0 + cap
    tq = t1 + wait
    return StampedObservation(seq, estimate, t0, t1, tq + perceive, tq + perceive + build, t0, tq)


def test_stamped_stages_and_reaction_delay_hook(tmp_path):
    from bloonsim.match.runner import PlayerSlot
    from bloonsim.screen.live import FreshnessLog, reaction_delay_ticks

    s = _stamped(1, 10.0, cap=0.02, wait=0.01, perceive=0.06, build=0.01)
    st = s.stages_ms()
    assert st["capture"] == pytest.approx(20) and st["wait"] == pytest.approx(10)
    assert st["perceive"] == pytest.approx(60) and st["build"] == pytest.approx(10)
    assert st["total"] == pytest.approx(100) and s.latency_s == pytest.approx(0.1)

    assert reaction_delay_ticks(0.1) == 6 and reaction_delay_ticks(0.101) == 7
    assert reaction_delay_ticks(0.1, decide_s=0.05, actuate_s=0.05) == 12

    path = tmp_path / "lat.jsonl"
    log = FreshnessLog(path=str(path), quantile=0.5, every=0)
    seen = []
    log.subscribe(seen.append)
    for i in range(20):
        log.record(_stamped(i, 10.0 + i * 0.1, perceive=0.05 if i < 10 else 0.15))
    log.close()
    rows = [json.loads(x) for x in path.read_text().splitlines()]
    assert len(rows) == 20 and {"capture", "perceive", "build", "total"} <= rows[0].keys()
    sm = log.summary()
    assert sm["total"]["max"] == pytest.approx(180, abs=0.1)
    ticks = log.reaction_delay_ticks()
    assert ticks == reaction_delay_ticks(log.latency_s())
    assert seen and seen[-1] == ticks and len(seen) >= 2  # notified on every change
    # the hook drops into the decision layer's config without this module importing it
    slot = dataclasses.replace(PlayerSlot(None), **log.slot_kwargs())
    assert slot.reaction_delay_ticks == ticks


class _SlowBackend:
    """Every input takes 0.15 s (a slow client); records what it got."""

    def __init__(self):
        self.events = []

    def _w(self, *e):
        time.sleep(0.15)
        self.events.append((time.monotonic(), *e))

    def move(self, x, y):
        self._w("move", x, y)

    def click(self, x, y, button="left"):
        self._w("click", x, y)

    def down(self, x, y):
        self._w("down", x, y)

    def up(self, x, y):
        self._w("up", x, y)

    def key(self, name):
        self._w("key", name)

    def sleep(self, s):
        time.sleep(s)


class _Planner:
    """Two clicks then a verification that the published estimate says ``done``."""

    timing = SimpleNamespace(between_actions=0.0)

    def plan(self, action, est):
        from bloonsim.screen.actuator import PlanError, Step

        if action == "bad":
            raise PlanError("no")
        return [Step("click", (1.0, 2.0)), Step("click", (3.0, 4.0)),
                Step("verify", note="done", timeout=1.0, check=lambda e, a=action: a in e.done)]

    def _deselect(self):
        return []


def test_async_executor_never_blocks_and_verifies_on_later_frames():
    from bloonsim.screen.actuator import AsyncExecutor

    be = _SlowBackend()
    ex = AsyncExecutor(be, _Planner())
    try:
        done: set = set()
        t0 = time.monotonic()
        ex.observe(_stamped(0, t0, estimate=SimpleNamespace(done=set(done))))
        tickets = [ex.submit(a) for a in ("a", "b", "bad")]
        assert time.monotonic() - t0 < 0.05  # three actions, 0.9 s of input: submit returns at once
        worst = 0.0
        seq = 1
        finished = []
        while len(finished) < 3 and time.monotonic() - t0 < 5.0:
            t = time.monotonic()
            # the "game": an action shows on screen once both its clicks went in
            clicks = [e for e in be.events if e[1] == "click"]
            done = {"a"} if len(clicks) >= 2 else set()
            done |= {"b"} if len(clicks) >= 4 else set()
            c0 = time.monotonic()
            finished += ex.observe(_stamped(seq, t, estimate=SimpleNamespace(done=done)))
            worst = max(worst, time.monotonic() - c0)
            seq += 1
            time.sleep(0.03)
        assert worst < 0.005  # observe() never waits for the worker
        a, b, bad = tickets
        assert a.ok and b.ok and not bad.ok and bad.result.reason.startswith("plan")
        assert {t.seq for t in finished} == {a.seq, b.seq, bad.seq}
        for t in (a, b):  # verified by a frame captured after the last click
            assert t.t_effect_capture >= t.t_input and t.click_to_screen_s >= 0
            assert t.click_to_verified_s >= t.click_to_screen_s
        assert ex.latency_summary()["ok"] == 2
    finally:
        ex.close()


@pytest.mark.slow
@pytest.mark.needs_game_data
def test_estimator_keeps_10hz_while_20_actions_execute(spg, gd):
    """The estimator loop at 10 Hz on a real-time synthetic game while the executor runs 20 actions, each verified
    on later frames, decided in three waves from what the loop booked (place 3 towers + 2 sends; upgrades,
    targeting and a send on the new tower ids; more targeting, a sale, 3 sends). The loop must never be held up by
    the actuator (its calls stay far under a millisecond) and keep its rate: 10 Hz, or -- on a machine too loaded
    to reach 10 Hz at all -- the rate the same loop reaches with no actions. The game must end up exactly as the
    20 actions say (each landed once)."""
    from bloonsim.match.actions import PlaceTower, SellTower, SendBloons, SetTargeting, UpgradeTower
    from bloonsim.screen.actuator import ActionPlanner, AsyncExecutor
    from bloonsim.screen.calibrate import calibrate
    from bloonsim.screen.estimator import StateEstimator
    from bloonsim.screen.layout import sim_ui_layout
    from bloonsim.screen.live import FreshnessLog, LiveLoop, ObservationPipeline, ThreadedCapture
    from bloonsim.screen.simgame import RealtimeSimGame, SimGameWindow
    from bloonsim.screen.synth import free_spots

    win = SimGameWindow(gd, noise_bank=4)
    win.advance(40.0)  # sends unlock in round 2; cash for the towers
    frame, w = win.grab()
    cal = calibrate(frame, "park", sim_ui_layout(), my_map_side="left", window=w)
    est = StateEstimator(gd, cal, win.loadouts[0], start_t=win.now(), field_occluders=SIM_UI_OCCLUDERS,
                         parallel="process")
    game = RealtimeSimGame(win)
    cap = ThreadedCapture(game, hz=15.0)
    pipe = ObservationPipeline(cap, est, game_time=game.now, freshness=FreshnessLog(every=0))
    ex = AsyncExecutor(game, ActionPlanner(cal, gd, win.loadouts[0], est.powers))
    try:
        LiveLoop(pipe, ex).run(seconds=1.0)  # warm up
        idle = LiveLoop(pipe, ex).run(seconds=3.0)
        sm = est.sides["left"]
        spots = free_spots(gd, "park", "left", "TackTower", 3, seed=5, avoid=sm.occluded | sm.path_mask,
                           avoid_radius=10)
        player = win.match.state.players[0]
        income0 = player.income
        red = SendBloons("RedGroup1")
        first = [ex.submit(a) for a in (PlaceTower("DartMonkey", *spots[0]), PlaceTower("DartMonkey", *spots[1]),
                                        PlaceTower("TackTower", *spots[2]), red, red)]
        wave = {"n": 1}

        def decide(s):  # the decision layer: acts on what was booked, on the loop thread
            if wave["n"] == 1 and all(t in loop.booked for t in first[:3]):
                wave["ids"] = da, db, tk = tuple(t.result.tower_id for t in first[:3])
                wave["n"] = 2
                return [UpgradeTower(da, 0), UpgradeTower(da, 1), SetTargeting(da, "Strong"), UpgradeTower(db, 0),
                        SetTargeting(db, "Last"), UpgradeTower(tk, 0), UpgradeTower(tk, 1), red]
            if wave["n"] == 2 and ex.idle():
                da, db, tk = wave["ids"]
                wave["n"] = 3
                return [SetTargeting(da, "First"), SetTargeting(db, "Strong"), SellTower(tk), red, red, red,
                        SetTargeting(da, "Last")]
            return ()

        loop = LiveLoop(pipe, ex, hz=10.0, decide=decide)
        busy = loop.run(seconds=120.0, until=lambda: wave["n"] == 3 and ex.idle() and len(loop.booked) >= 20)
        lat = ex.latency_summary()
        info = {"idle": idle.summary(), "busy": busy.summary(), "actions": lat,
                "freshness": pipe.freshness.summary()["total"], "ticks": pipe.freshness.reaction_delay_ticks()}
        print(json.dumps(info))
        assert len(ex.history) == 20 and all(t.ok for t in ex.history), \
            [(t.action, t.result.reason) for t in ex.history if not t.ok]
        # the game: two darts left (tiers 1-1 targeting Last, 1-0 targeting Strong), the tack sold, six sends
        towers = sorted(((len(t.upgrade_seq), t.targeting) for t in win.match.state.sides[0].towers.values()),
                        reverse=True)
        assert towers == [(2, "Last"), (1, "Strong")], towers
        assert player.income == income0 + 6
        # booked on the loop thread, same story
        assert sorted((len(o.upgrades), o.targeting) for o in est.own.values()) == sorted(towers)
        assert busy.summary()["actuator_ms_max"] < 5.0
        assert busy.hz >= min(9.5, 0.85 * idle.hz), info
        assert lat["click_to_screen"]["n"] == 20 and 0.0 <= lat["click_to_screen"]["mean_ms"] < 1000
        assert lat["click_to_verified"]["mean_ms"] >= lat["click_to_screen"]["mean_ms"]
        assert pipe.freshness.reaction_delay_ticks() >= 1
    finally:
        ex.close()
        cap.close()
        est.close()
