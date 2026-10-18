"""Natural waves and the sent queue (WORK_BREAKDOWN §2 WS2 "Natural waves", "Sent waves"; ES §8.3; rounds.md §2)."""

from __future__ import annotations

import pytest

from . import _oracle as O
from ._support import bloon_ids, bloon_type, new_match, row_of, run, scenario_match, step_ctx

pytestmark = pytest.mark.conformance


class SpawnLog:
    """Tick index of every new bloon on a side (bloons created by spawning, not children)."""

    def __init__(self, gd, side, *, sent: bool | None = None):
        self.gd, self.side, self.sent = gd, side, sent
        self.seen = set(bloon_ids(side))
        self.ticks: list[int] = []
        self.types: list[str] = []

    def __call__(self, tick: int) -> None:
        for i in bloon_ids(self.side):
            if i in self.seen:
                continue
            self.seen.add(i)
            r = row_of(self.side, i)
            if self.sent is not None and bool(self.side.bloons.sent[r]) != self.sent:
                continue
            if self.sent is False and not bool(self.side.bloons.natural[r]):
                continue
            self.ticks.append(tick)
            self.types.append(bloon_type(self.gd, self.side, r))


def _round_start_index(m, r: int, max_ticks: int = 20000) -> int:
    for _ in range(max_ticks):
        t = m.tick
        m.step()
        if m.state.round.current >= r:
            return t
    raise AssertionError(f"round {r} never started")


def test_round1_natural_spawn_ticks(gd):
    """Bloon i of round 1 spawns at the first tick where the float32 wave timer reaches i x 0.58375 (±1 tick)."""
    m = new_match(gd)
    side = m.state.sides[0]
    start = _round_start_index(m, 1)
    log = SpawnLog(gd, side, sent=False)
    log(start)
    run(m, 800, log)
    expected = [start + n - 1 for n in O.natural_wave_offsets(20, 0.0, 17.5125, gd.rules.bloon_spawn_time_mul)]
    assert log.types == ["Red"] * 20
    assert len(log.ticks) == 20
    assert all(abs(a - b) <= 1 for a, b in zip(log.ticks, expected)), (log.ticks, expected)


def test_both_fields_get_the_same_natural_wave(gd):
    m = new_match(gd)
    _round_start_index(m, 1)
    l0, l1 = SpawnLog(gd, m.state.sides[0], sent=False), SpawnLog(gd, m.state.sides[1], sent=False)
    run(m, 800, lambda t: (l0(t), l1(t)))
    assert l0.ticks == l1.ticks and l0.types == l1.types


def _enqueue(m, side_idx: int, bloonset: str) -> bool:
    from bloonsim.engine.spawning import enqueue_sent_wave

    ctx = step_ctx(m, side_idx)
    return enqueue_sent_wave(m.state.sides[side_idx], m.gd, ctx, bloonset, camo=False, regrow=False,
                             sender=1 - side_idx)


def test_sent_wave_spawn_spacing(gd):
    """RedGroup1: bloon k about (k+1) x 0.1 s after the wave becomes head, each rounded up to a tick; no
    BloonSpawnTimeMul on sends (ES §8.1, §8.3)."""
    m = scenario_match(gd)
    side = m.state.sides[0]
    enq = m.tick
    assert _enqueue(m, 0, "RedGroup1")
    log = SpawnLog(gd, side, sent=True)
    run(m, 120, log)
    offs = O.sent_wave_offsets(8, 0.1)
    assert log.types == ["Red"] * 8
    rel = [t - log.ticks[0] for t in log.ticks]
    assert rel == [o - offs[0] for o in offs]  # the remainder carries: 6-tick spacing after the first
    assert log.ticks[0] - enq == offs[0] - 1  # the head ticks in the tick it was enqueued for (G4)
    assert log.ticks[-1] - log.ticks[0] < 0.75 * 60  # 0.7 s, not 0.7 x 0.666666 s


def test_sent_wave_head_ticks_in_its_arrival_tick(gd):
    """G4 (closed, ES §8.3): a send that arrives in an empty queue is processed by its arrival tick's
    ROUND_SPAWNING (phase NETWORK runs first). The wave is first seen with timer -Interval + dt and its first bloon
    comes offs[0] - 1 ticks after the arrival tick. Evidence: Battles TV trace btdb_20261017_164552_swamp_Arena_m1,
    field 1 frames 38 and 1239 (timer -0.0833333 for Interval 0.1; the frame before holds no wave)."""
    from bloonsim.match.actions import SendBloons

    m = scenario_match(gd, round=2, cash=(650.0, 650.0), income=(250.0, 250.0), natural_waves="none")
    rx = m.state.sides[1]
    m.submit(0, [SendBloons("RedGroup1")])
    log = SpawnLog(gd, rx, sent=True)
    arrival = None
    for _ in range(200):
        t = m.tick
        m.step()
        log(t)
        if arrival is None and rx.spawner.send_queue:
            arrival = t
            assert rx.spawner.send_queue[0].timer == pytest.approx(-0.0833333358168602, abs=1e-9)
        if len(log.ticks) == 8:
            break
    assert arrival is not None and len(log.ticks) == 8
    assert log.ticks[0] - arrival == O.sent_wave_offsets(8, 0.1)[0] - 1


def test_next_wave_becomes_head_after_last_spawn(gd):
    m = scenario_match(gd)
    assert _enqueue(m, 0, "RedGroup1") and _enqueue(m, 0, "BlueGroup1")
    log = SpawnLog(gd, m.state.sides[0], sent=True)
    run(m, 240, log)
    assert log.types == ["Red"] * 8 + ["Blue"] * 6
    last_red, first_blue = log.ticks[7], log.ticks[8]
    assert first_blue - last_red == O.sent_wave_offsets(6, 0.1)[0]  # head on the next tick, then (1+1)*Interval


def test_sixth_enqueue_is_accepted_by_the_receiver(gd):
    """ES §8.2 [fix-sends]: the receiver never tests the queue size (HandleSentBloonWave @0x1004dd1b3); only the
    sender's mirror check (§8.1) keeps a queue at 5."""
    from bloonsim.engine.spawning import is_send_queue_full

    m = scenario_match(gd)
    side = m.state.sides[0]
    assert [_enqueue(m, 0, "ZOMGGroup1") for _ in range(5)] == [True] * 5
    assert is_send_queue_full(side)
    assert _enqueue(m, 0, "RedGroup1") is True
    assert len(side.spawner.send_queue) == 6


def test_round_window_and_finished_spawning(gd):
    from bloonsim.engine.spawning import has_finished_spawning

    m = new_match(gd)
    _round_start_index(m, 1)
    side = m.state.sides[0]
    assert side.round.spawn_window == pytest.approx(11.675, abs=1e-3)
    assert not has_finished_spawning(side)
    run(m, 720)
    assert has_finished_spawning(side)


def test_sent_bloons_use_the_send_path(gd):
    m = scenario_match(gd)
    side = m.state.sides[0]
    assert _enqueue(m, 0, "RedGroup1")
    log = SpawnLog(gd, side, sent=True)
    run(m, 30, log)
    send_node = gd.map("park").sides["left"].bloon_send_path
    rows = [row_of(side, i) for i in bloon_ids(side) if bool(side.bloons.sent[row_of(side, i)])]
    assert rows and all(int(side.bloons.route[r]) == send_node for r in rows)
