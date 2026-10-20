"""[a0] The game's round-start timer list (ES §2.4, ``match.rounds``, ``UnknownsConfig.round_timer_list = "game"``) on
the C++ engine (``cpp/full/fs_round.cpp`` add_timer / process_round_start_timers / start_round): the default, run
natively, digest-equal to Python every tick through round starts where ``AddTimer`` drops a timer and where a non-due
timer for the round that starts stays listed for one tick. "legacy" stays selectable on the Python fallback."""

from __future__ import annotations

import pytest

from bloonsim.match.match import Match


@pytest.fixture(scope="session")
def cfull():
    from bloonsim import fast

    if not fast.available():
        pytest.skip("bloonsim._cfull is not built (python tools/build_core.py)")
    return fast.lib


def _match(gd, timer_list: str | None = None, latency: float | None = None) -> Match:
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.unknowns import UnknownsConfig

    kw: dict = {}
    if timer_list is not None:
        kw["round_timer_list"] = timer_list
    if latency is not None:
        kw["network_latency_s"] = latency
    unk = UnknownsConfig(**kw)
    lo = Loadout(("DartMonkey", "TackTower", "BombTower"))
    m = Match.new(MatchConfig(map_name="park", loadouts=(lo, lo), seed=7, max_round=40, unknowns=unk), gd,
                  digest_every=0)
    for p in m.state.players:
        p.lives = 10 ** 6
        p.cash = 100000.0
    return m


def _plan(gd) -> dict[int, list]:
    """Sends both ways (they never hold a round open; they keep the fields busy and the network non-empty)."""
    from bloonsim.match.actions import SendBloons

    plan: dict[int, list] = {}
    for k in range(40):
        plan.setdefault(400 + 150 * k, []).append((k // 10 % 2, SendBloons("RedGroup1" if k % 2 else "BlueGroup1")))
    return plan


def test_default_is_game_and_native(gd, cfull):
    from bloonsim.fast import bridge
    from bloonsim.unknowns import UnknownsConfig

    assert UnknownsConfig().round_timer_list == "game"
    assert bridge.config_reason(_match(gd).state.config, gd) is None
    why = bridge.config_reason(_match(gd, "legacy").state.config, gd)
    assert why is not None and why.kind == "config"


def test_game_timer_list_native_every_tick(gd, cfull):
    """The natural round flow (round 1 timer, fail-safes; idle fields never complete a round before their fail-safe)
    with sends both ways and 1.0 s latency: Python and C++ digest-equal every tick for 6000 ticks (rounds 1 to 4)."""
    from bloonsim.fast import Rollout

    m = _match(gd, latency=1.0)
    r = Rollout(m.state, gd, require_native=True)
    assert r.is_native
    plan = _plan(gd)
    for _ in range(6000):
        for p, a in plan.get(m.tick, []):
            m.submit(p, [a])
            r.submit(p, a)
        m.step(1)
        r.step(1)
        assert r.digest() == m.digest(), m.tick
    assert r.python_ticks == 0
    assert m.state.round.current >= 4


def test_addtimer_drop_and_stale_timer_native(gd, cfull, monkeypatch):
    """Both rules on the C++ engine, digest-equal every tick (the digest holds the timer list). Planted in round 1
    before the Rollout imports the state: a ``(2, 0.05)`` due in 3 ticks (starts round 2), a non-due ``(2, 30.0)`` and a
    ``(3, 5.0)``. At the round-2 start the fail-safe for round 3 (about 21 s left) has more time left than ``(3, 5.0)``
    and ``AddTimer`` drops it; ``(2, 30.0)`` stays listed (advanced) in the round-start tick and is erased one tick
    later. ``(3, 5.0)`` then starts round 3, whose fail-safe is kept."""
    from bloonsim.f32 import f32
    from bloonsim.fast import Rollout
    from bloonsim.match import rounds
    from bloonsim.match.state import RoundTimer

    drops: list[tuple[int, int, str]] = []
    real_add = rounds.add_timer

    def add(ms, timer):
        ok = real_add(ms, timer)
        if not ok:
            drops.append((ms.tick, timer.round, timer.reason))
        return ok

    monkeypatch.setattr(rounds, "add_timer", add)
    m = _match(gd)
    m.step(400)
    rs = m.state.round
    assert rs.current == 1
    rs.timers = [RoundTimer(threshold=f32(0.05), elapsed=0.0, round=2, reason="host_complete"),
                 RoundTimer(threshold=f32(30.0), elapsed=0.0, round=2, reason="failsafe"),
                 RoundTimer(threshold=f32(5.0), elapsed=0.0, round=3, reason="guest_complete")]
    r = Rollout(m.state, gd, require_native=True)
    assert r.is_native and r.digest() == m.digest()
    seen: dict[int, list[tuple[int, str]]] = {}
    for _ in range(600):
        m.step(1)
        r.step(1)
        assert r.digest() == m.digest(), m.tick
        seen[m.tick] = [(t.round, t.reason) for t in m.state.round.timers]
    assert r.python_ticks == 0
    assert m.state.round.current == 3
    start2 = next(t for t in sorted(seen) if (2, "failsafe") in seen[t] and (3, "guest_complete") in seen[t]
                  and t + 1 in seen and (2, "failsafe") not in seen[t + 1])
    assert seen[start2] == [(2, "failsafe"), (3, "guest_complete")]  # stale (2, 30.0), the fail-safe dropped
    assert seen[start2 + 1] == [(3, "guest_complete")]
    # dropped while running tick start2 - 1 (ms.tick during the step; m.tick is start2 after it)
    assert [(rd, why) for _, rd, why in drops] == [(3, "failsafe")] and drops[0][0] == start2 - 1
    assert any(v == [(4, "failsafe")] for v in seen.values())  # round 3's fail-safe kept


def test_legacy_falls_back_digest_equal(gd, cfull):
    from bloonsim.fast import Rollout

    m = _match(gd, "legacy")
    r = Rollout(m.state, gd)
    assert not r.is_native
    for _ in range(12):
        m.step(250)
        r.step(250)
        assert r.digest() == m.digest(), m.tick
    assert r.python_ticks == 3000 and m.state.round.current >= 1
