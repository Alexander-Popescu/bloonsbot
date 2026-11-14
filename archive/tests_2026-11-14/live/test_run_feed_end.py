"""RunFeed's end conditions (bloonsim/live/run.py): a game-over frame ends the run at that frame (E10 match 1: the
recorder's ring never raised its ended flag online, the run waited 30 s for ``idle_s``); the ring's ended flag and the
idle backstop still end it as before."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from bloonsim.live.memstate import LiveSnapshot
from bloonsim.live.run import RunFeed
from bloonsim.trace.reader import Frame

DT = 1.0 / 60.0


class FakeClock:
    def __init__(self) -> None:
        self.t = 100.0

    def __call__(self) -> float:
        return self.t


def frame(slot: int, tick: int, lives: int, over2: int = 0, over1: int = 0) -> Frame:
    return Frame(slot=slot, tick=tick, frame={"slot": slot, "tick": tick, "over1": over1, "over2": over2},
                 player={"lives": lives, "cash": 650.0})


class FakeFeed:
    """Frames of both slots at 60 per second (the clock advances with each); ``step`` without a frame left waits its
    timeout on the fake clock and raises TimeoutError, as ``_FeedBase.step`` does."""

    def __init__(self, ticks: list[tuple[int, ...]], reader: Any = None) -> None:
        self.clock = FakeClock()
        self.rows = list(ticks)  # (tick, my lives, opponent lives, over2[, over1])
        self.reader = reader
        self.steps = 0

    def step(self, timeout: float = 5.0) -> Any:
        if not self.rows:
            self.clock.t += timeout
            raise TimeoutError("no new snapshot")
        tick, l0, l1, over, *rest = self.rows.pop(0)
        o1 = rest[0] if rest else 0
        self.clock.t += DT
        self.steps += 1
        snap = LiveSnapshot(tick, {0: frame(0, tick, l0, over, o1), 1: frame(1, tick, l1, over, o1)})
        return SimpleNamespace(estimate=SimpleNamespace(snapshot=snap))


class FakeActuator:
    def __init__(self) -> None:
        self.why: list[str] = []

    def disarm(self, why: str) -> None:
        self.why.append(why)


def drive(rf: RunFeed, timeout: float = 5.0) -> float:
    """LiveLoop.run's realtime branch; returns the clock when the run ended."""
    while not rf.done:
        try:
            rf.step(timeout=timeout)
        except TimeoutError:
            if rf.done:
                break
    return rf.feed.clock()


def test_lives_zero_ends_the_run_at_that_frame_not_after_idle() -> None:
    # E10 match 1 shape: lives fall to 0 at 4155 (over2 set), the client keeps stepping to 4358, then nothing
    rows = [(t, 150 if t < 4100 else 10, 150, 0) for t in range(4090, 4155)]
    rows += [(t, 0, 150, 1) for t in range(4155, 4359)]
    feed = FakeFeed(rows)
    act = FakeActuator()
    rf = RunFeed(feed, idle_s=30.0, actuator=act)
    t_end = drive(rf)
    assert rf.ended == "match ended"
    assert "tick 4155" in (rf.end_detail or "") and "slot 0 lives 0" in rf.end_detail
    # confirmed after 0.5 s of trace time (30 ticks) on >= 3 snapshots: the frame at 4185 is the last one taken
    assert feed.steps == 4185 - 4090 + 1 and "to tick 4185" in rf.end_detail
    assert t_end - rf.t_last < 2.0
    assert act.why and act.why[0].startswith("match ended (game over at tick 4155")


def test_lives_zero_without_the_over_flag_also_ends() -> None:
    rows = [(1, 150, 150, 0), (2, 150, 150, 0), (3, 150, 0, 0)] + [(t, 150, 0, 0) for t in range(4, 200)]
    feed = FakeFeed(rows)
    rf = RunFeed(feed, idle_s=30.0)
    t_end = drive(rf)
    assert rf.ended == "match ended" and "slot 1 lives 0" in (rf.end_detail or "")
    assert feed.steps == 33  # lives 0 from tick 3, confirmed 30 ticks later
    assert t_end - rf.t_last < 2.0


def test_lives_zero_before_any_positive_value_is_not_game_over() -> None:
    # a slot whose player record still reads 0 before its first real value is not a loss; idle stays the backstop
    rows = [(1, 0, 150, 0), (2, 150, 150, 0), (3, 150, 150, 0)]
    feed = FakeFeed(rows)
    rf = RunFeed(feed, idle_s=30.0)
    t_end = drive(rf)
    assert rf.ended == "no frame for 30 s"
    assert feed.steps == 3
    assert t_end - rf.t_last > 30.0


def test_over1_set_from_frame_1_with_lives_150_is_not_a_game_over() -> None:
    # park Training 2026-10-17 (the fork-config test trace): over1 = 1 on both slots for ticks 1-551, lives 150
    rows = [(t, 150, 150, 0, 1) for t in range(1, 552)] + [(t, 150, 150, 0, 0) for t in range(552, 600)]
    feed = FakeFeed(rows)
    rf = RunFeed(feed, idle_s=30.0)
    drive(rf)
    assert rf.ended == "no frame for 30 s" and rf.end_detail is None
    assert feed.steps == len(rows)


def test_over2_rising_with_lives_left_ends_the_run() -> None:
    # Battle School practice left by surrender (marsh 2026-11-02): over2 0 -> 1 at 485, both slots at 150 lives
    rows = [(t, 150, 150, 0) for t in range(1, 485)] + [(t, 150, 150, 1) for t in range(485, 772)]
    feed = FakeFeed(rows)
    rf = RunFeed(feed, idle_s=30.0)
    t_end = drive(rf)
    assert rf.ended == "match ended" and "tick 485" in (rf.end_detail or "")
    assert feed.steps == 515  # over2 from 485, confirmed 30 ticks later
    assert t_end - rf.t_last < 2.0


def _step_all(rf: RunFeed, n: int) -> None:
    """Take ``n`` frames the way the loop does, asserting the run stays open on each."""
    for _ in range(n):
        assert not rf.done
        rf.step()


def test_over1_pulse_mid_match_does_not_end_the_run() -> None:
    # E10 match 16 (riverside Arena, round 19): over1 1 on both slots at t21893 (lives 147 / 73, over2 0), 0 at
    # t21973; the run took it as the end, disarmed and left a live match
    rows = [(21700, 147, 73, 0, 0), (21893, 147, 73, 0, 1), (21973, 147, 73, 0, 0)]
    rows += [(t, 147, 73, 0, 0) for t in range(22000, 22400, 20)]
    feed = FakeFeed(rows)
    act = FakeActuator()
    rf = RunFeed(feed, idle_s=30.0, actuator=act)
    _step_all(rf, len(rows))
    assert rf.ended is None and act.why == []
    assert any(n.startswith("game-over flag pulse ignored at tick 21893: slot 0 over1 1 over2 0 lives 147")
               for n in rf.notes), rf.notes
    # over1 held for many frames (park Training kept it 551 ticks) never ends the run either
    feed2 = FakeFeed([(t, 150, 150, 0, 0) for t in range(1, 10)] + [(t, 150, 150, 0, 1) for t in range(10, 200)])
    act2 = FakeActuator()
    rf2 = RunFeed(feed2, idle_s=30.0, actuator=act2)
    _step_all(rf2, 199)
    assert rf2.ended is None and act2.why == []


def test_over2_one_frame_pulse_with_lives_left_does_not_end() -> None:
    rows = [(t, 147, 73, 1 if t == 50 else 0) for t in range(1, 120)]
    feed = FakeFeed(rows)
    act = FakeActuator()
    rf = RunFeed(feed, idle_s=30.0, actuator=act)
    _step_all(rf, len(rows))
    assert rf.ended is None and act.why == []
    assert any(n.startswith("game-over flag pulse ignored at tick 50: slot 0 over1 0 over2 1 lives 147")
               for n in rf.notes), rf.notes
    # a candidate that held 2 sparse snapshots (80 ticks apart) is still not confirmed: 3 are needed
    rows = [(100, 147, 73, 0), (200, 147, 73, 1), (280, 147, 73, 1), (360, 147, 73, 0), (440, 147, 73, 0)]
    feed = FakeFeed(rows)
    rf = RunFeed(feed, idle_s=30.0, actuator=act)
    _step_all(rf, len(rows))
    assert rf.ended is None and act.why == []


def test_over2_held_on_three_snapshots_with_lives_zero_ends_once() -> None:
    rows = [(100, 147, 73, 0), (200, 147, 73, 0), (300, 0, 73, 1), (380, 0, 73, 1), (460, 0, 73, 1),
            (540, 0, 73, 1), (620, 0, 73, 1)]
    feed = FakeFeed(rows)
    act = FakeActuator()
    rf = RunFeed(feed, idle_s=30.0, actuator=act)
    drive(rf)
    assert rf.ended == "match ended" and feed.steps == 5  # confirmed on the third snapshot (460)
    assert (rf.end_detail or "").startswith("game over at tick 300: slot 0 lives 0") and "to tick 460" in rf.end_detail
    assert len(act.why) == 1 and act.why[0].startswith("match ended (game over at tick 300")


E10_M16_TRACE = (Path(__file__).resolve().parents[2] / "game_data" / "live_sessions" / "e10_match16_ceramic" / "traces"
                 / "validation" / "btdb_20261105_172851_riverside_Arena_m1.btrace")


@pytest.mark.skipif(not E10_M16_TRACE.exists(), reason=f"trace not on this machine: {E10_M16_TRACE}")
def test_e10_match16_trace_t21700_t22100_does_not_end() -> None:
    """The real frames of E10 match 16 (ticks 21700-22100): over1 is 1 on both slots for t21893-21972 (80 ticks,
    1.3 s; the latency log saw one of them), lives 147 / 73, over2 0 throughout. ~3.5 s to read."""
    from bloonsim.trace.reader import Trace

    by_tick: dict[int, dict[int, Frame]] = {}
    for fr in Trace.open(E10_M16_TRACE).frames():
        if fr.tick < 21700:
            continue
        if fr.tick > 22100:
            break
        if fr.slot in (0, 1):
            by_tick.setdefault(int(fr.tick), {})[fr.slot] = fr
    ticks = sorted(by_tick)
    assert sum(1 for t in ticks if by_tick[t][0].frame.get("over1")) >= 1
    feed = FakeFeed([])
    act = FakeActuator()
    rf = RunFeed(feed, idle_s=30.0, actuator=act)
    for t in ticks:
        assert not rf.done
        feed.clock.t += DT
        st = SimpleNamespace(estimate=SimpleNamespace(snapshot=LiveSnapshot(t, by_tick[t])))
        feed.step = lambda timeout=5.0, st=st: st  # type: ignore[method-assign]
        rf.step()
    assert rf.ended is None and act.why == []
    assert any(n.startswith("game-over flag pulse ignored at tick 21893: slot 0 over1 1 over2 0 lives 147")
               for n in rf.notes), rf.notes


def test_ring_ended_flag_still_ends_the_run_as_before() -> None:
    reader = SimpleNamespace(ended=False, header={"match": {"index": 1, "local_slot": 0}})
    rows = [(t, 150, 150, 0) for t in range(1, 50)]
    feed = FakeFeed(rows, reader=reader)
    act = FakeActuator()
    rf = RunFeed(feed, idle_s=30.0, actuator=act)
    for _ in range(10):
        assert not rf.done
        rf.step()
    reader.ended = True
    t_end = drive(rf)
    assert rf.ended == "match ended" and rf.end_detail is None
    assert feed.steps == 10
    assert act.why == ["match ended"]
    assert t_end == rf.t_last


def test_idle_backstop_unchanged() -> None:
    feed = FakeFeed([(t, 150, 150, 0) for t in range(1, 20)])
    rf = RunFeed(feed, idle_s=30.0)
    drive(rf)
    assert rf.ended == "no frame for 30 s" and rf.end_detail is None


def test_idle_tail_does_not_make_the_loop_behind_real_time() -> None:
    """[live-log-gaps] E10 match 1's summary said ``behind_real_time: true``: wall 98 s for 4080 ticks (68 s), the
    wall clock running to the end of the 30 s idle wait. The loop's real-time check now runs from the first to the
    last frame received; the old comparison stays as ``behind_real_time_wall``, the tail as ``idle_tail_s``."""
    from bloonsim.live.loop import LiveLoop

    rows = [(t, 150, 150, 0) for t in range(1, 4082)]  # 4081 frames, one per tick: 4080 ticks of play, no game over
    feed = FakeFeed(rows)
    rf = RunFeed(feed, idle_s=30.0)
    loop = LiveLoop(rf, SimpleNamespace(), None, feed.clock, realtime=True, warm_up=False, screen_probe=False,
                    think_mode="inline")

    def on_frame(st: Any) -> None:  # the tick bookkeeping of LiveLoop.on_frame, nothing decided
        tick = int(st.estimate.snapshot.tick)
        loop.frames += 1
        if loop.first_tick is None:
            loop.first_tick = tick
        loop.last_tick = tick

    loop.on_frame = on_frame  # type: ignore[method-assign]
    s = loop.run()
    assert rf.ended == "no frame for 30 s" and s["frames"] == 4081 and s["ticks"] == 4080
    assert s["trace_s"] == 68.0 and s["wall_s"] > 98.0 and s["idle_tail_s"] > 30.0
    assert abs(s["play_wall_s"] - 68.0) < 0.05
    assert s["behind_real_time"] is False
    assert s["behind_real_time_wall"] is True  # the old number, kept
    # a loop that really falls behind still says so: frames 1.5x slower than the game
    feed2 = FakeFeed([(t, 150, 150, 0) for t in range(1, 601)])
    step = feed2.step

    def slow(timeout: float = 5.0) -> Any:
        st = step(timeout)
        feed2.clock.t += DT / 2
        return st

    feed2.step = slow  # type: ignore[method-assign]
    loop2 = LiveLoop(RunFeed(feed2, idle_s=30.0), SimpleNamespace(), None, feed2.clock, realtime=True, warm_up=False,
                     screen_probe=False, think_mode="inline")
    loop2.on_frame = lambda st: (setattr(loop2, "first_tick", loop2.first_tick or int(st.estimate.snapshot.tick)),
                                 setattr(loop2, "last_tick", int(st.estimate.snapshot.tick)))
    s2 = loop2.run()
    assert s2["ticks"] == 599 and s2["play_wall_s"] > s2["trace_s"] + 2.0 and s2["behind_real_time"] is True
