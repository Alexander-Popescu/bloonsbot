"""Round flow, leaks, freeplay (WORK_BREAKDOWN §2 WS2 "Round flow", "Leaks", "Freeplay"; ES §2.4, §3.6, §7.2;
rounds.md §6). Tick convention: "tick N" = MatchState.tick == N right after it."""

from __future__ import annotations

import pytest

from bloonsim.match.events import EventKind
from bloonsim.rng import MinStdRand

from . import _oracle as O
from ._support import assert_confirmed, bloon_ids, new_match, pending, row_of, run, scenario_match

pytestmark = pytest.mark.conformance


def _start_ticks(m, rounds: int, max_ticks: int) -> dict[int, int]:
    """Executed-tick count (MatchState.tick after the step) at which each round started."""
    out: dict[int, int] = {}
    cur = m.state.round.current
    for _ in range(max_ticks):
        m.step()
        if m.state.round.current != cur:
            cur = m.state.round.current
            out[cur] = m.tick
            if cur >= rounds:
                break
        if m.result is not None:
            break
    return out


def _completion_ticks(m) -> dict[tuple[int, int], int]:
    """(side, round) -> executed-tick count of that field's ROUND_COMPLETED."""
    out = {}
    for e in m.state.events.events:
        if e.kind is EventKind.ROUND_COMPLETED:
            r = e.data.get("round", m.state.round.current)
            out[(e.side if e.side is not None else e.player, r)] = e.tick + 1
    return out


def test_round1_starts_on_tick_360(gd):
    m = new_match(gd)
    assert _start_ticks(m, 1, 400) == {1: 360}


def test_idle_round2_start_is_the_failsafe(gd):
    """Idle vs idle on Park: the last red of r1 spawns 11.68 s in and needs ~14.2 s to leak, so neither field
    completes before the fail-safe (window 11.675 + 10 + 1 = 22.675 s -> 1361 ticks; ES §2.4, UNKNOWN 9)."""
    m = new_match(gd)
    starts = _start_ticks(m, 2, 4000)
    window = gd.rounds[1].spawn_window(gd.rules)
    assert starts == {1: 360, 2: 360 + O.ticks_until(window + 10 + 1)}
    assert O.ticks_until(window + 10 + 1) == 1361
    assert _completion_ticks(m) == {}  # bloons of r1 are still on both tracks
    assert all(any(bool(s.bloons.natural[row_of(s, i)]) for i in bloon_ids(s)) for s in m.state.sides)


def _clear_both_until_round(m, target: int, max_ticks: int = 4000) -> None:
    from bloonsim.engine.bloons import remove_bloon

    for _ in range(max_ticks):
        for side in m.state.sides:
            for i in list(bloon_ids(side)):
                remove_bloon(side, row_of(side, i), counts_as_popped=True)
        m.step()
        if m.state.round.current >= target:
            return


def test_both_cleared_round2_start(gd):
    """Both fields complete r1 on the tick their last natural red spawns and is cleared (T). The guest's message
    reaches the host one tick later and starts its 4.0 s timer; the host's own +4.5 s timer races it (ES §2.4)."""
    m = new_match(gd)
    _clear_both_until_round(m, 2)
    start2 = m.tick
    comp = _completion_ticks(m)
    host, guest = comp[(0, 1)], comp[(1, 1)]
    expected = min(host + O.ticks_until(4.5), guest + O.ticks_until(4.0))
    if guest < host:
        expected = min(expected, host + O.ticks_until(2.0))
    assert abs(start2 - expected) <= 1, (host, guest, start2, expected)


def test_round_active_stays_set_after_a_round_end(gd):
    """[fix-farm] CRoundManager+0x40 (round.active) is cleared at a round end only in Sandbox
    (CGame::HandleEvent(CRoundEndedEvent) 0x100217994-0x1002179a0); the end is recorded by CGame+0xe17
    (completed_at), which keeps CGame::ProcessGame (0x100214828) from completing the round again. Between rounds the
    weapons therefore see a round in progress: a farm placed then takes the spawn reset (0x10036cbf9) with the last
    round's duration."""
    from bloonsim.engine import towers as T
    from bloonsim.engine.towers import WeaponPhase
    from bloonsim.f32 import f32

    from ._support import step_ctx

    m = new_match(gd)
    host = m.state.sides[0]
    from bloonsim.engine.bloons import remove_bloon

    for _ in range(4000):
        for i in list(bloon_ids(host)):
            remove_bloon(host, row_of(host, i), counts_as_popped=True)
        m.step()
        if host.round.completed_at is not None:
            break
    assert m.state.round.current == 1 and host.round.completed_at is not None and host.round.active
    run(m, 30)
    assert list(_completion_ticks(m)).count((0, 1)) == 1
    assert sum(1 for e in m.state.events.events if e.kind is EventKind.ROUND_COMPLETED and e.side == 0) == 1
    assert m.observe(0).round_phase == "BETWEEN"
    farm = T.create_tower(host, gd, step_ctx(m, 0), "BananaFarm", 60.0, 160.0, owner=0, price_paid=0.0)
    ws = farm.weapons[0]
    assert ws.phase == WeaponPhase.COOLDOWN and ws.cooldown_override == f32(f32(host.round.spawn_window) / 2)


def test_sandbox_round_end_clears_round_active(gd):
    from bloonsim.match import rounds

    from ._support import step_ctx

    m = new_match(gd, sandbox=True)
    rounds.sandbox_start_round(m.state, gd, step_ctx(m, None), 0, 1)
    assert m.state.sides[0].round.active
    rounds.complete_round(m.state, gd, step_ctx(m, 0), 0)
    assert not m.state.sides[0].round.active and m.state.sides[0].round.completed_at is not None


@pending("ES#7", "knob:host_slot", reason="which round timer wins and on which exact tick")
def test_both_cleared_round2_start_exact(gd):
    m = new_match(gd)
    _clear_both_until_round(m, 2)
    T = _completion_ticks(m)[(1, 1)]
    assert m.tick == T + O.ticks_until(4.0)
    assert_confirmed("ES#7", m.tick - T)


def test_host_only_clear_starts_after_4_5(gd):
    """A field cleared on the host only: round 2 starts at hostDone + 4.5 s (before the guest is done)."""
    from bloonsim.engine.bloons import remove_bloon

    m = new_match(gd)
    host = m.state.sides[0]
    for _ in range(4000):
        for i in list(bloon_ids(host)):
            remove_bloon(host, row_of(host, i), counts_as_popped=True)
        m.step()
        if m.state.round.current == 2:
            break
    start2 = m.tick
    host_done = _completion_ticks(m)[(0, 1)]
    assert (1, 1) not in _completion_ticks(m) or _completion_ticks(m)[(1, 1)] > host_done
    assert abs(start2 - (host_done + O.ticks_until(4.5))) <= 1


def test_failsafe_start(gd):
    """Neither field completes (a natural bloon is held at distance 0): round 2 starts on the fail-safe
    start + window(1) + 10 + 1 s."""
    m = new_match(gd)
    starts = _start_ticks(m, 1, 400)
    for _ in range(3000):
        for side in m.state.sides:
            for i in bloon_ids(side):
                r = row_of(side, i)
                if bool(side.bloons.natural[r]):
                    side.bloons.distance[r] = 0.0
        cur = m.state.round.current
        m.step()
        if m.state.round.current != cur:
            starts[m.state.round.current] = m.tick
            break
    window = gd.rounds[1].spawn_window(gd.rules)
    expected = starts[1] + O.ticks_until(window + 10 + 1)
    assert abs(starts[2] - expected) <= 1, (starts, expected)


def test_sent_bloons_never_hold_a_round_open(gd):
    from bloonsim.engine.spawning import enqueue_sent_wave

    from ._support import step_ctx

    from bloonsim.engine.bloons import remove_bloon

    m = new_match(gd)
    _start_ticks(m, 1, 400)  # MOABSpaced1's MOAB spawns ~10 s after this, before r1's last red (11.7 s)
    side = m.state.sides[0]
    assert enqueue_sent_wave(side, gd, step_ctx(m, 0), "MOABSpaced1", camo=False, regrow=False, sender=1)
    for _ in range(2000):  # clear the natural bloons only; the sent MOAB keeps walking
        for i in list(bloon_ids(side)):
            if bool(side.bloons.natural[row_of(side, i)]):
                remove_bloon(side, row_of(side, i), counts_as_popped=True)
        m.step()
        if (0, 1) in _completion_ticks(m):
            break
    assert (0, 1) in _completion_ticks(m) and m.state.round.current == 1
    assert any(bool(side.bloons.sent[row_of(side, i)]) for i in bloon_ids(side))  # the MOAB is still on track


def test_idle_lives_after_round_1(gd):
    """20 reds of r1 leak (RBE 20, rounds.md): 150 -> 130 once they are all through, before r2's first leak."""
    m = new_match(gd)
    run(m, 2500)
    assert m.state.round.current == 2
    assert [p.lives for p in m.state.players] == [130, 130]


@pytest.mark.slow
def test_idle_vs_idle_both_dead_in_round_4(gd):
    """Cumulative RBE 105 through r3 (45 lives left), 190 through r4 -> both players die in round 4."""
    m = new_match(gd)
    starts = _start_ticks(m, 4, 20000)
    assert 4 in starts
    run(m, 20000)
    assert m.result is not None
    assert (m.result.reason, m.result.round, m.result.winner) == ("both_dead", 4, None)


def test_idle_lives_after_round_3(gd):
    m = new_match(gd)
    starts = _start_ticks(m, 4, 20000)
    assert 4 in starts
    # BaseSpeed x9/14 at load (CBloonFactory::Create 0x100082bb3): round-3 bloons are still on the track when
    # round 4 starts, so wait until every bloon spawned in rounds <= 3 has leaked
    for _ in range(3000):
        if not any((s.bloons.alive[: s.bloons.n] & (s.bloons.spawn_round[: s.bloons.n] <= 3)).any()
                   for s in m.state.sides):
            break
        m.step()
    assert [p.lives for p in m.state.players] == [45, 45]


# ---------------------------------------------------------------------------------------------------------------
# Freeplay (rounds.md §6; ES §7.2)
# ---------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("r,n", [(44, 3), (53, 5), (73, 9)])
def test_freeplay_group_count(r, n):
    from bloonsim.engine.freeplay import group_count

    assert group_count(r) == n


@pytest.mark.parametrize("x", range(1, 31))
def test_freeplay_type_weights(x):
    from bloonsim.engine.freeplay import type_weights

    w = dict(type_weights(x))
    ref = O.freeplay_weights(x)
    assert [w[k] for k in ("Rainbow", "Ceramic", "MOAB", "BFB")] == [ref[k] for k in ("Rainbow", "Ceramic", "MOAB",
                                                                                       "BFB")]
    assert 100 - sum(w[k] for k in ("Rainbow", "Ceramic", "MOAB", "BFB")) == ref["ZOMG"]


def test_freeplay_type_weights_x1():
    from bloonsim.engine.freeplay import type_weights

    assert tuple(type_weights(1)) == (("Rainbow", 22), ("Ceramic", 23), ("MOAB", 24), ("BFB", 24))


@pytest.mark.parametrize("r", [44, 45, 50, 53, 60, 73])
@pytest.mark.parametrize("seed", [1, 7, 12345, 2**31 - 2])
def test_freeplay_round_matches_reference_generator(gd, r, seed):
    from bloonsim.engine.freeplay import construct_freeplay_round

    rnd = construct_freeplay_round(r, MinStdRand.seeded(seed), gd.rules)
    ref = O.freeplay_round(r, MinStdRand.seeded(seed).state)
    assert rnd.generated and rnd.index == r
    assert [(w.bloon, w.count) for w in rnd.waves] == [(k, c) for k, c, _ in ref]
    raw_start = 0.0
    for w, (_k, c, interval) in zip(rnd.waves, ref):
        assert w.start_time_raw == pytest.approx(raw_start, abs=1e-4)
        raw_start += c * interval
        assert not w.is_camo and not w.is_regen


def test_freeplay_rainbow_count_r44(gd):
    from bloonsim.engine.freeplay import construct_freeplay_round

    seen = {}
    for seed in range(1, 400):
        for w in construct_freeplay_round(44, MinStdRand.seeded(seed), gd.rules).waves:
            seen.setdefault(w.bloon, set()).add(w.count)
    assert seen["Rainbow"] == {44}
    assert seen["Ceramic"] == {23}
    assert seen["MOAB"] <= {3, 4, 5, 6} and seen["BFB"] <= {1, 2} and seen.get("ZOMG", {1}) == {1}


def test_freeplay_same_seed_same_round(gd):
    from bloonsim.engine.freeplay import construct_freeplay_round

    a = construct_freeplay_round(50, MinStdRand.seeded(99), gd.rules)
    b = construct_freeplay_round(50, MinStdRand.seeded(99), gd.rules)
    assert a == b


def test_freeplay_same_round_on_both_fields(gd):
    """Both clients seed both round factories with the host's seed (ES §7.2): r44 is identical on both fields."""
    m = scenario_match(gd, round=43, natural_waves="from_round")
    starts = _start_ticks(m, 44, 6000)
    assert 44 in starts
    w0 = [(w.bloon, w.remaining_count) for w in m.state.sides[0].spawner.natural_waves]
    w1 = [(w.bloon, w.remaining_count) for w in m.state.sides[1].spawner.natural_waves]
    assert w0 == w1 and len(w0) == 3
