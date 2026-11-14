"""WS2: round flow (ES §2.4), leaks, natural list."""

from __future__ import annotations

import pytest

from bloonsim.constants import DT
from bloonsim.engine import bloons
from bloonsim.f32 import f32
from bloonsim.match import rounds
from bloonsim.match.events import EventKind

pytestmark = pytest.mark.needs_game_data


def ticks_until(threshold: float, start: float = 0.0) -> int:
    t, n = f32(start), 0
    while not t >= f32(threshold):
        t, n = f32(t + DT), n + 1
    return n


def started_tick(h, r: int) -> int:
    """1-based tick (number of steps run) in which round r started."""
    ev = [e for e in h.events(EventKind.ROUND_STARTED) if e.data["round"] == r]
    assert ev, f"round {r} has not started"
    return ev[0].tick + 1


def completed_tick(h, r: int, slot: int) -> int:
    ev = [e for e in h.events(EventKind.ROUND_COMPLETED) if e.data["round"] == r and e.player == slot]
    assert ev, f"round {r} not completed on field {slot}"
    return ev[0].tick + 1


def test_round_1_starts_on_tick_360(harness):
    h = harness("park")
    h.step(359)
    assert h.ms.round.current == 0 and not h.ms.sides[0].round.active
    h.step(1)
    assert h.ms.round.current == 1 and started_tick(h, 1) == 360 == ticks_until(6.0)
    for side in h.ms.sides:
        assert side.round.round == 1 and side.round.active
        assert side.round.spawn_window == pytest.approx(11.675, abs=1e-3)
    sched = [e.data for e in h.events(EventKind.ROUND_SCHEDULED)]
    assert sched[0]["reason"] == "initial" and sched[1]["reason"] == "failsafe"
    assert sched[1]["delay"] == pytest.approx(11.675 + 10 + 1, abs=1e-3)


def test_idle_vs_idle_park_failsafe_and_lives(harness):
    """Park is long: the last red of round 1 leaks ~25.9 s after the round start, after the fail-safe
    (start + 11.675 + 10 + 1 = 22.675 s). So round 2 starts on the fail-safe, before round 1 completes, and the
    field's round-1 completion never fires separately (ES §2.4)."""
    from bloonsim.engine.spawning import spawn_window

    h = harness("park")
    h.run_until(lambda hh: hh.ms.round.current == 2)
    s1, s2 = started_tick(h, 1), started_tick(h, 2)
    w1 = spawn_window(h.gd.rounds[1], h.gd.rules)
    assert w1 == pytest.approx(11.675, abs=1e-3)
    # the fail-safe timer is added after this tick's increments, so it first advances in the next tick
    assert s2 - s1 == ticks_until(f32(f32(w1 + 10.0) + 1.0))
    assert not h.events(EventKind.ROUND_COMPLETED)
    # every round-1 red still leaks: lives 150 -> 130
    h.run_until(lambda hh: hh.ms.sides[0].stats.get("leaks", 0) >= 20 and hh.ms.sides[1].stats.get("leaks", 0) >= 20)
    assert [p.lives for p in h.ms.players] == [130, 130]


@pytest.mark.pending
@pytest.mark.xfail(strict=True, reason="UnknownsConfig.failsafe_uses_spawn_window (ES UNKNOWN 9): with the fail-safe "
                                      "= start + window + 10 + r, park's round 2 starts on the fail-safe before the "
                                      "last round-1 red leaks; WORK_BREAKDOWN expects completion at T then T + 4.0 s")
def test_wb_park_round_2_after_completion(harness):
    h = harness("park")
    h.run_until(lambda hh: hh.ms.round.current == 2)
    t0 = completed_tick(h, 1, 0)
    assert started_tick(h, 2) == t0 + ticks_until(4.0)


def test_idle_vs_idle_short_map_completion_and_guest_message(harness):
    """off_piste (natural 454.4 px): each field completes round 1 on the tick its last natural red leaks (T). The
    host's +4.5 s timer and the guest's message (arriving at T + 1 tick, +4.0 s) race: round 2 starts 4.0 s + 1 tick
    after T, before the fail-safe (22.675 s)."""
    h = harness("off_piste")
    h.run_until(lambda hh: hh.ms.round.current == 2)
    t0 = completed_tick(h, 1, 0)
    t1 = completed_tick(h, 1, 1)
    assert t0 == t1
    leaks = [e for e in h.events(EventKind.BLOON_LEAKED) if e.side == 0]
    assert len(leaks) == 20 and leaks[-1].tick + 1 == t0
    assert [p.lives for p in h.ms.players] == [130, 130]
    s2 = started_tick(h, 2)
    # the message arrives in tick t0+1 (NETWORK, before ROUND_START_TIMERS), so its timer gets its first dt in
    # that same tick: start = (t0 + 1) + ticks_until(4.0) - 1
    assert s2 == t0 + ticks_until(4.0)
    reasons = [e.data["reason"] for e in h.events(EventKind.ROUND_SCHEDULED) if e.data["round"] == 2]
    assert reasons == ["failsafe", "host_complete", "guest_complete"]
    assert s2 - started_tick(h, 1) < 22.675 * 60


def _kill_naturals(slot_filter):
    """TASKS stand-in: mark every natural bloon of the chosen field(s) popped as soon as it exists."""

    def fn(h, ctx, slot):
        if slot not in slot_filter:
            return
        side = h.ms.sides[slot]
        b = side.bloons
        for i in range(b.n):
            if b.alive[i] and b.natural[i] and not b.popped[i]:
                bloons.mark_damage(side, i, 0.0)

    return fn


def test_host_only_clear_starts_at_host_done_plus_4_5(harness):
    h = harness("off_piste")
    h.tasks.append(_kill_naturals({0}))
    h.run_until(lambda hh: hh.ms.round.current == 2)
    hd = completed_tick(h, 1, 0)
    assert not [e for e in h.events(EventKind.ROUND_COMPLETED) if e.player == 1]
    assert started_tick(h, 2) == hd + ticks_until(4.5)
    assert h.ms.players[0].lives == 150 and h.ms.players[1].lives < 150


def test_failsafe_when_nobody_completes(harness):
    from bloonsim.engine.spawning import spawn_window

    h = harness("park")
    h.run_until(lambda hh: hh.ms.round.current == 3)
    s2, s3 = started_tick(h, 2), started_tick(h, 3)
    w2 = spawn_window(h.gd.rounds[2], h.gd.rules)
    assert w2 == pytest.approx(9.136, abs=1e-3)
    assert s3 - s2 == ticks_until(f32(f32(w2 + 10.0) + 2.0))


def test_both_complete_host_last_schedules_2_s(harness):
    h = harness("off_piste")
    h.step(360)
    ms = h.ms
    ctx = h.ctx(0)
    ms.round.guest_completed_at = ms.time
    for side in ms.sides:
        side.spawner.natural_waves.clear()
        side.round.natural_alive = 0
    rounds.process_round_end_check(ms, h.gd, ctx)
    reasons = {t.reason: t.threshold for t in ms.round.timers if t.round == 2}
    assert reasons["host_complete"] == 4.5 and reasons["both_host_last"] == 2.0


def test_round_messages_registered_with_network():
    from bloonsim.match import network

    if not hasattr(network, "HANDLERS"):
        pytest.skip("WS5 network registry not merged in this branch")
    assert network.HANDLERS["round_complete"] is rounds.handle_round_complete
    assert network.HANDLERS["host_start_round"] is rounds.handle_host_start_round


def test_stale_guest_message_is_ignored(harness):
    from bloonsim.match.state import NetMessage

    h = harness("park")
    h.step(360)
    n = len(h.ms.round.timers)
    rounds.handle_round_complete(h.ms, h.gd, h.ctx(), NetMessage(0.0, 1, 1, "round_complete", {"round": 0}))
    assert len(h.ms.round.timers) == n


def test_sent_bloons_never_hold_a_round_open(harness):
    from bloonsim.engine import spawning

    h = harness("off_piste")
    h.step(360)
    ctx = h.ctx()
    assert spawning.enqueue_sent_wave(h.ms.sides[0], h.gd, ctx, "ZOMGGroup1", camo=False, regrow=False, sender=1)
    h.tasks.append(_kill_naturals({0, 1}))
    side = h.ms.sides[0]
    h.run_until(lambda hh: any(e.player == 0 for e in hh.events(EventKind.ROUND_COMPLETED)))
    b = side.bloons
    sent_alive = [i for i in range(b.n) if b.alive[i] and b.sent[i]]
    assert sent_alive and side.stats.get("leaks", 0) == 0  # the ZOMG is still on the track
    # [fix-farm] the round is over (completed_at, CGame+0xe17); round.active (CRoundManager+0x40) stays set outside
    # Sandbox (CGame::HandleEvent(CRoundEndedEvent) 0x100217994-0x1002179a0)
    assert side.round.natural_alive == 0 and side.round.completed_at is not None and side.round.active


def test_determinism_and_plain_state(harness):
    import pickle

    a, b = harness("shapes", seed=3), harness("shapes", seed=3)
    a.step(2500)
    b.step(1200)
    c = pickle.loads(pickle.dumps(b.ms))
    b.step(1300)
    from .harness import Harness

    hc = Harness(gd=b.gd, ms=c)
    hc.step(1300)
    for x in (b.ms, c):
        for s in (0, 1):
            ta, tx = a.ms.sides[s].bloons, x.sides[s].bloons
            assert ta.n == tx.n and ta.n > 0
            for col in ("id", "type_idx", "distance", "x", "y", "health", "route"):
                assert (getattr(ta, col)[: ta.n] == getattr(tx, col)[: tx.n]).all(), col
        assert [p.lives for p in a.ms.players] == [p.lives for p in x.players]
        assert a.ms.round.current == x.round.current


def test_idle_vs_idle_both_dead_in_round_4(harness):
    """Cumulative natural RBE 105 through round 3 and 190 through round 4: both players reach 0 lives in round 4."""
    h = harness("park")
    h.run_until(lambda hh: hh.ms.players[0].game_over and hh.ms.players[1].game_over, limit=20_000)
    dead = [e for e in h.events(EventKind.LIVES_LOST) if e.data["lives"] <= 0]
    assert len(dead) == 2
    assert h.ms.round.current == 4
