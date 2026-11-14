"""[client] ``MatchConfig.local_slot``: a recording player's own match (one authoritative field, the other a mirror),
the configuration ``bloonsim.trace.diff`` builds for a private / online trace (session P: wattle_resorts, local slot 1,
the host slot 0). Rules (ES §1.3, §2.4; ``bloonsim/match/client.py``):

* the local field is authoritative (cash-gated purchases, leaks cost lives, sends and powers computed); the other
  field is a mirror (SetCash / SetLives / RemoveBloon / mirror upgrade RNGs accepted, purchases never cash-gated,
  leaks cost nothing);
* a guest client (local slot != host slot) adds its own round-1 timer ``(1, 6.0)`` and schedules nothing else: every
  later round-start timer comes from the host's ``SHostStartingARound`` message (``HostRoundScheduled(round,
  threshold)``, AddTimer with ``max(0.0001, threshold)``); a host client keeps the sim's scheduler and rejects the
  message inputs;
* the local player's send enters the mirror's queue in the purchase tick (``SendBloonWave(sendNet=1)`` on the local
  mirror of the opponent), not after the network latency.
"""

from __future__ import annotations

import pytest

from bloonsim.match import actions as A
from bloonsim.match.actions import RejectReason

TOWERS = ("DartMonkey", "TackTower")


def _config(local_slot: int | None, spectator: bool = False):
    from bloonsim.match.config import Loadout, MatchConfig

    lo = Loadout(TOWERS)
    return MatchConfig(map_name="park", loadouts=(lo, lo), seed=3, spectator=spectator, local_slot=local_slot)


def _timers(m) -> list[tuple[int, float]]:
    return [(int(t.round), float(t.threshold)) for t in m.state.round.timers]


def _in_round_2(gd, local_slot: int | None):
    """A match 10 ticks into round 2 (the first round with a send unlocked: P's first Red is at 1551, round 2 from
    1496); a guest gets round 2 from the host's message, a lockstep match from its own scheduler."""
    from bloonsim.match.match import Match

    m = Match.new(_config(local_slot), gd)
    m.run_until(round_start=1)
    if local_slot is not None and local_slot != int(m.state.config.unknowns.host_slot):
        m.step(60)
        m.submit(m.state.config.local_slot, [A.HostRoundScheduled(2, 1.0)])
    m.run_until(round_start=2, max_ticks=60 * 120)
    assert m.state.sides[1].round.round == 2
    m.step(10)
    return m


def _first_send(gd, m, player: int) -> str:
    """The cheapest send ``player`` can buy in the match's current round (session P: Reds from round 2)."""
    from bloonsim.match.sends import quote

    qs = [quote(m.state, gd, player, s.name, False, False) for s in gd.sends]
    ok = [q for q in qs if q.unlocked]
    assert ok, f"no send unlocked in round {m.state.sides[player].round.round}"
    return min(ok, key=lambda q: (q.cost, q.bloonset)).bloonset


def test_client_helpers():
    from bloonsim.match import client as C

    cfg = _config(1)
    assert C.local_slot(cfg) == 1 and C.mirror_slot(cfg) == 0
    assert C.is_mirror(cfg, 0) and not C.is_mirror(cfg, 1)
    assert C.is_local(cfg, 1) and not C.is_local(cfg, 0)
    assert C.is_guest(cfg, 0) and not C.is_guest(cfg, 1)
    assert not C.schedules_rounds(cfg, 0) and C.schedules_rounds(cfg, 1)
    lock = _config(None)
    assert C.local_slot(lock) is None and not C.is_mirror(lock, 0) and not C.is_mirror(lock, 1)
    assert C.schedules_rounds(lock, 0)
    spec = _config(None, spectator=True)
    assert C.is_mirror(spec, 0) and C.is_mirror(spec, 1) and not C.schedules_rounds(spec, 0)


def test_guest_starts_round_1_with_its_own_timer_and_schedules_nothing_else(gd):
    """Session P (guest, local slot 1): the ``(1, 6.0)`` timer from frame 1, round 1 at 360, no fail-safe in the
    round-1 start frame; round 2 only from the host's message."""
    from bloonsim.match.match import Match

    m = Match.new(_config(1), gd)
    m.step()  # tick 0: StartGame's timer
    assert _timers(m) == [(1, 6.0)]
    m.run_until(round_start=1)
    t1 = m.tick
    assert m.state.sides[0].round.round == m.state.sides[1].round.round == 1
    assert _timers(m) == []  # no fail-safe (window + 10 + r), no reseed of its own
    m.step(60 * 40)  # long after both fields' round 1 would be complete in a lockstep match
    assert _timers(m) == [] and m.state.sides[1].round.round == 1
    ref = Match.new(_config(None), gd)
    ref.run_until(round_start=1)
    assert ref.tick == t1 and _timers(ref) != []  # the lockstep host adds the fail-safe in the start frame


def test_guest_round_timer_from_the_host_message(gd):
    """``HostRoundScheduled(2, 3.9667)`` (P frame 1258: the host's 4.0 s timer arrived 2 ticks late) -> the timer
    ``(2, 3.9667)`` in the list and round 2 ``ceil(3.9667 / dt)`` float32 updates later; the threshold floor is
    0.0001 (a message older than the local game time)."""
    from bloonsim.f32 import f32
    from bloonsim.match.match import Match

    m = Match.new(_config(1), gd)
    m.run_until(round_start=1)
    m.step(100)
    t0 = m.tick
    m.submit(1, [A.HostRoundScheduled(2, 3.9667)])
    m.step()
    assert [r.accepted for r in m.state.action_results] == [True]
    assert _timers(m) == [(2, float(f32(3.9667)))]
    m.run_until(round_start=2, max_ticks=400)
    assert m.state.sides[1].round.round == 2
    assert m.tick - t0 == 239  # 238 float32 updates reach 3.9667 (the 239th tick starts the round)
    m.submit(1, [A.HostRoundScheduled(3, -0.5)])
    m.step()  # threshold 0.0001: due in the tick it is added (elapsed dt), round 3 starts at once
    assert m.state.action_results[-1].accepted and m.state.action_results[-1].info.get("timer_kept") is True
    assert m.state.sides[1].round.round == 3 and _timers(m) == []


def test_host_client_keeps_the_scheduler_and_rejects_the_messages(gd):
    from bloonsim.match.match import Match

    m = Match.new(_config(0), gd)
    m.run_until(round_start=1)
    assert _timers(m) != []  # the fail-safe of the sim's own StartRound
    m.submit(0, [A.HostRoundScheduled(2, 1.0), A.HostStartRound(2)])
    m.step()
    assert [r.reason for r in m.state.action_results] == [RejectReason.UNSUPPORTED] * 2


def test_mirror_inputs_only_on_the_mirror_field(gd):
    """SetLives / SetCash are the opponent's network events (9 / net tick) on the mirror; on the local field they
    are not inputs."""
    from bloonsim.match.match import Match

    m = Match.new(_config(1), gd)
    start = int(gd.rules.start_lives)
    m.submit(0, [A.SetLives(start - 7), A.SetCash(1234.5)])
    m.submit(1, [A.SetLives(start - 7), A.SetCash(1234.5)])
    m.step()
    res = {(r.player, type(r.action).__name__): r.accepted for r in m.state.action_results}
    assert res == {(0, "SetLives"): True, (0, "SetCash"): True, (1, "SetLives"): False, (1, "SetCash"): False}
    assert m.state.players[0].lives == start - 7 and m.state.players[0].cash == 1234.5
    assert m.state.players[1].lives == start and m.state.players[1].cash != 1234.5


def test_mirror_leaks_cost_nothing_local_leaks_do(gd):
    from bloonsim.engine.phases import StepContext
    from bloonsim.match import economy
    from bloonsim.match.match import Match

    m = Match.new(_config(1), gd)
    ctx = StepContext(ms=m.state, gd=gd, tick=0)
    start = int(gd.rules.start_lives)
    economy.lose_lives(m.state, ctx, 0, 5)
    economy.lose_lives(m.state, ctx, 1, 5)
    assert m.state.players[0].lives == start and m.state.players[1].lives == start - 5
    assert not economy.cash_gated(m.state, 0) and economy.cash_gated(m.state, 1)


def test_local_send_enters_the_mirror_queue_in_the_purchase_tick(gd):
    """P: the local player's Red at 1551 is in the opponent mirror's queue in frame 1551 (``SendBloonWave`` with
    sendNet on the local CGame of the opponent) and the cash drops in that frame; in a lockstep match the receiver
    sees it after the network latency (1 tick)."""
    from bloonsim.match.match import Match
    from bloonsim.match.sends import quote

    out = {}
    for ls in (1, None):
        m = _in_round_2(gd, ls)
        name = _first_send(gd, m, 1)
        cash0 = m.state.players[1].cash
        m.submit(1, [A.SendBloons(name)])
        m.step()
        assert all(r.accepted for r in m.state.action_results), m.state.action_results
        cost = quote(m.state, gd, 1, name, False, False).cost
        assert m.state.players[1].cash == cash0 - cost
        out[ls] = len(m.state.sides[0].spawner.send_queue)
        m.step()
        out[(ls, "next")] = len(m.state.sides[0].spawner.send_queue)
    assert out[1] == 1 and out[(1, "next")] == 1
    assert out[None] == 0 and out[(None, "next")] == 1


def test_mirror_send_is_not_cash_gated(gd):
    """The opponent's sends arrive as network messages: the mirror's cash (a 2 s copy) never gates them."""
    from bloonsim.match.match import Match

    m = _in_round_2(gd, 1)
    name = _first_send(gd, m, 0)
    m.state.players[0].cash = 0.0
    m.submit(0, [A.SendBloons(name)])
    m.step(3)
    assert m.state.action_results[-1].accepted  # (the mirror's cash is a net-tick copy: SetCash overwrites it)
    assert len(m.state.sides[1].spawner.send_queue) == 1


def test_native_engine_falls_back_for_a_client_match(gd):
    from bloonsim.fast.bridge import config_reason
    from bloonsim.match.match import Match

    m = Match.new(_config(1), gd)
    assert not m._full_tick()
    r = config_reason(m.state.config, gd)
    assert r is not None and "local_slot" in str(r)
