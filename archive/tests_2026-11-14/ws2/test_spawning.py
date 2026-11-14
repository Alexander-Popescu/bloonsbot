"""WS2: natural waves and the sent queue (ES §8.3, research/rounds.md §2)."""

from __future__ import annotations

import pytest

from bloonsim.constants import DT, SEND_QUEUE_SIZE
from bloonsim.engine import spawning
from bloonsim.f32 import f32
from bloonsim.match import rounds
from bloonsim.match.events import EventKind

pytestmark = pytest.mark.needs_game_data


def reference_spawn_ticks(interval: float, timer0: float, count: int) -> list[int]:
    """float32 CBloonWave model: increments numbered from 1 (the first tick the wave ticks)."""
    t, out, k = f32(timer0), [], 0
    while len(out) < count:
        k += 1
        t = f32(t + DT)
        if t >= interval:
            t = f32(t - interval)
            out.append(k)
    return out


def spawn_ticks(h, slot: int, steps: int) -> list[int]:
    """1-based ticks in which field ``slot`` spawned a bloon (one entry per bloon)."""
    out = []
    side = h.ms.sides[slot]
    for _ in range(steps):
        before = side.stats.get("spawned", 0)
        h.step()
        out.extend([h.ms.tick] * (side.stats.get("spawned", 0) - before))
    return out


def test_round_1_natural_spawn_ticks(harness):
    h = harness("park")
    h.step(359)  # round 1 starts in tick 360
    got = spawn_ticks(h, 0, 800)
    assert len(got) == 20
    w = h.ms.sides[0].spawner.natural_waves[0]
    interval = w.interval
    assert interval == pytest.approx(0.58375, abs=1e-4)
    ref = reference_spawn_ticks(interval, 0.0, 20)
    assert [g - 359 for g in got] == ref
    # first tick where the float32 wave timer reaches i * 0.58375 (+-1 tick)
    for i, g in enumerate(got, start=1):
        assert abs((g - 359) - (i * 0.58375) / DT) <= 1.0
    # both fields spawn alike; all natural, on the natural route (node 0)
    side = h.ms.sides[0]
    b = side.bloons
    alive_natural = int((b.natural[: b.n] & b.alive[: b.n]).sum())
    assert side.round.natural_alive == alive_natural == 20 - side.stats.get("leaks", 0)
    assert set(b.route[: b.n].tolist()) == {0}
    assert h.ms.sides[1].stats.get("spawned", 0) == 20


def test_new_bloons_do_not_move_on_spawn_tick(harness):
    h = harness("park")
    h.step(359)
    h.run_until(lambda hh: hh.ms.sides[0].bloons.n > 0)
    b = h.ms.sides[0].bloons
    assert b.distance[0] == 0.0 and (b.x[0], b.y[0]) == (208.0, -47.0)
    h.step()
    assert b.distance[0] > 0.0


def test_round_43_single_zomg(harness):
    h = harness("off_piste")
    ms = h.ms
    ms.round.current = 42
    rounds.start_round(ms, h.gd, h.ctx(), 43)
    waves = ms.sides[0].spawner.natural_waves
    assert len(waves) == 1 and waves[0].bloon == "ZOMG" and waves[0].remaining_count == 1
    assert ms.sides[0].round.spawn_window == pytest.approx(0.0667, abs=1e-3)
    h.run_until(lambda hh: hh.ms.sides[0].bloons.n > 0)
    b = ms.sides[0].bloons
    assert b.n == 1 and h.gd.bloon_order[b.type_idx[0]] == "ZOMG"
    assert b.health[0] == pytest.approx(23200, abs=0.01)
    assert not b.freeplay[0]


def test_sent_redgroup1_timing(harness):
    h = harness("park")
    ms = h.ms
    side = ms.sides[1]
    e = ms.tick  # enqueued during this tick's NETWORK phase
    assert spawning.enqueue_sent_wave(side, h.gd, h.ctx(), "RedGroup1", camo=False, regrow=False, sender=0)
    head = side.spawner.send_queue[0]
    assert head.interval == f32(0.1)  # Quantity*Interval / Quantity, no BloonSpawnTimeMul
    assert head.timer == -f32(0.1)
    got = spawn_ticks(h, 1, 120)
    assert len(got) == 8
    # head at once, ticked in the tick it was enqueued for (G4): increments start at 1-based tick e + 1
    rel = [g - e for g in got]
    assert rel == reference_spawn_ticks(f32(0.1), -f32(0.1), 8)
    # bloon k at about (k+1)*0.1 s, rounded up to a tick (float32 accumulation can add one tick: the first spawn
    # needs 13 increments because -0.1 + 12*dt stays just below 0.1 in float32)
    for k, r in enumerate(rel, start=1):
        assert -0.01 <= r - (k + 1) * 0.1 / DT <= 1.01
    assert rel[0] == 13 and rel[-1] in (54, 55)
    b = side.bloons
    assert b.sent[: b.n].all() and not b.natural[: b.n].any()
    assert set(b.route[: b.n].tolist()) == {1}  # park BloonSendPath
    assert side.round.natural_alive == 0
    assert not side.spawner.send_queue


def test_next_wave_becomes_head_after_last_spawn(harness):
    h = harness("park")
    side = h.ms.sides[1]
    e = h.ms.tick
    for _ in range(2):
        assert spawning.enqueue_sent_wave(side, h.gd, h.ctx(), "RedGroup1", camo=False, regrow=False, sender=0)
    got = spawn_ticks(h, 1, 200)
    assert len(got) == 16
    last_first = got[7]
    ref = reference_spawn_ticks(f32(0.1), -f32(0.1), 8)
    assert [g - last_first for g in got[8:]] == ref
    assert got[0] - e == ref[0]
    started = [ev for ev in h.events(EventKind.SEND_STARTED)]
    assert len(started) == 2
    assert started[0].data["starts_tick"] == e  # arrival tick (G4)
    assert started[1].data["starts_tick"] == started[1].tick + 1  # promoted: the tick after the head's last spawn


def test_queued_tick_recorded(harness):
    h = harness("park")
    h.step(7)
    side = h.ms.sides[0]
    assert spawning.enqueue_sent_wave(side, h.gd, h.ctx(), "RedGroup1", camo=False, regrow=False, sender=1)
    assert side.spawner.send_queue[0].queued_tick == 7


def test_fast_forward_natural_waves_matches_real_spawning(harness):
    """Skipping k ticks leaves the waves exactly where k real ticks of spawning would (minus the bloons)."""
    a, b = harness("shapes"), harness("shapes")
    for h in (a, b):
        h.ms.round.current = 13
        rounds.start_round(h.ms, h.gd, h.ctx(), 14)
    skipped = spawning.fast_forward_natural_waves(a.ms.sides[0], a.gd, a.ctx(0), 5.0)
    for _ in range(300):
        spawning.process_spawning(b.ms, b.gd, b.ctx(0))
    wa, wb = a.ms.sides[0].spawner.natural_waves, b.ms.sides[0].spawner.natural_waves
    assert [(w.remaining_count, w.timer) for w in wa] == [(w.remaining_count, w.timer) for w in wb]
    assert skipped == b.ms.sides[0].bloons.n > 0
    assert a.ms.sides[0].bloons.n == 0 and a.ms.sides[0].round.natural_alive == 0
    assert a.ms.sides[0].round.pattern_pos == b.ms.sides[0].round.pattern_pos


def test_receiver_queue_never_refuses_a_wave(harness):
    """[fix-sends] HandleSentBloonWave -> SendBloonWave(sendNet=0) has no queue test (only the sender's mirror check
    does): a sixth arriving wave is queued (swamp trace: 6 waves on field 0 in frame 3659)."""
    h = harness("park")
    side = h.ms.sides[0]
    ctx = h.ctx()
    for _ in range(SEND_QUEUE_SIZE):
        assert spawning.enqueue_sent_wave(side, h.gd, ctx, "BlueGroup1", camo=False, regrow=False, sender=1)
    assert spawning.is_send_queue_full(side)
    assert spawning.enqueue_sent_wave(side, h.gd, ctx, "BlueGroup1", camo=False, regrow=False, sender=1)
    assert len(side.spawner.send_queue) == SEND_QUEUE_SIZE + 1


def test_sent_camo_regrow_flags_and_moab_immunity(harness):
    h = harness("park")
    side = h.ms.sides[0]
    ctx = h.ctx()
    spawning.enqueue_sent_wave(side, h.gd, ctx, "BlueGroup1", camo=True, regrow=True, sender=1)
    spawning.enqueue_sent_wave(side, h.gd, ctx, "MOABGroup1", camo=True, regrow=True, sender=1)
    h.run_until(lambda hh: not hh.ms.sides[0].spawner.send_queue)
    b = side.bloons
    names = [h.gd.bloon_order[t] for t in b.type_idx[: b.n]]
    for i, n in enumerate(names):
        if n == "Blue":
            assert b.camo[i] and b.regrow[i]
        else:
            assert n == "MOAB" and not b.camo[i] and not b.regrow[i]  # StatusImmunity Camo/Regen


def test_spawn_window_and_wave_timing(wgd):
    rules = wgd.rules
    assert spawning.spawn_window(wgd.rounds[1], rules) == pytest.approx(11.675, abs=1e-3)
    assert spawning.spawn_window(wgd.rounds[23], rules) == pytest.approx(52.667, abs=1e-3)
    assert spawning.spawn_window(wgd.rounds[43], rules) == pytest.approx(0.0667, abs=1e-3)
    # Duration 0 is clamped to 0.1 before the multipliers
    s, d = spawning.wave_timing(wgd.rounds[43].waves[0], rules)
    assert s == 0.0 and d == f32(f32(f32(0.1) * f32(0.666666)) * f32(1.0))


def test_pattern_rotation_includes_sends(harness):
    """shapes: natural spawn nodes alternate per spawned bloon, and a send advances the rotation too."""
    h = harness("shapes")
    side = h.ms.sides[0]
    msd = h.gd.map("shapes").sides["left"]
    assert msd.spawn_pattern
    from bloonsim.engine import bloons

    ctx = h.ctx(0)
    inner = msd.spawn_pattern[0]
    nodes = [msd.spawn_nodes[i] for i in inner]
    ids = [bloons.add_bloon(side, h.gd, ctx, "Red", sent=False, camo=False, regrow=False) for _ in range(3)]
    b = side.bloons
    routes = [int(b.route[b.row_of(i)]) for i in ids]
    assert routes == [nodes[0], nodes[1 % len(nodes)], nodes[2 % len(nodes)]]
    bloons.add_bloon(side, h.gd, ctx, "Red", sent=True, camo=False, regrow=False)
    nxt = bloons.add_bloon(side, h.gd, ctx, "Red", sent=False, camo=False, regrow=False)
    assert int(b.route[b.row_of(nxt)]) == nodes[4 % len(nodes)]
