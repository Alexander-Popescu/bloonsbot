"""Clone, digest, fork and determinism (ARCHITECTURE §6-7; WORK_BREAKDOWN §2 WS5 "Determinism")."""

from __future__ import annotations

import pickle

import numpy as np
import pytest

from bloonsim.match.actions import SendBloons
from bloonsim.match.snapshot import clone_state, from_bytes, state_digest, to_bytes

#: a fixed scripted action log: (tick, player, action)
#: (fake rounds: 1 at tick 360, 2 at 960, 3 at 1560, 4 at 2160; RedGroup1 unlocks in round 2, BlueGroup1 in 4)
SCRIPT = [(400, 0, SendBloons("RedGroup1")), (400, 1, SendBloons("BlueSpaced1")), (950, 0, SendBloons("RedGroup1")),
          (960, 1, SendBloons("RedGroup1")), (961, 1, SendBloons("RedGroup1")), (1000, 0, SendBloons("RedGroup1")),
          (1500, 0, SendBloons("BlueGroup1")), (1700, 0, SendBloons("RedGroup1")),
          (2200, 0, SendBloons("BlueGroup1")), (2200, 1, SendBloons("BlueGroup1"))]


def _run(new_match, ticks: int, every: int = 60):  # noqa: ANN001
    m = new_match(match_options={"digest_every": every})
    for t in range(ticks):
        for tick, player, action in SCRIPT:
            if tick == t:
                m.submit(player, [action])
        m.step()
    return m


def test_two_runs_equal_digests_every_60_ticks(new_match):
    a = _run(new_match, 2400)
    b = _run(new_match, 2400)
    assert len(a.digests) == 41 and a.digests == b.digests
    assert len(set(a.digests.values())) == len(a.digests)  # the state actually evolves
    assert a.state.players[0].stats["sends"] >= 2


def test_different_seed_or_actions_change_digest(new_match):
    a = new_match(seed=1)
    b = new_match(seed=2)
    assert a.digest() != b.digest()
    c = new_match(seed=1)
    c.submit(0, [SendBloons("RedGroup1")])
    assert c.digest() != a.digest()


def test_fork_stepped_alongside_original(new_match):
    m = _run(new_match, 1000, every=0)
    f = m.fork()
    assert f.state is not m.state and f.gd is m.gd and f.digest() == m.digest()
    for k in range(600):
        if k == 10:
            for x in (m, f):
                x.submit(1, [SendBloons("BlueGroup1")])
        m.step()
        f.step()
        if k % 60 == 0:
            assert f.digest() == m.digest()
    assert f.digest() == m.digest()


def test_fork_is_independent(new_match):
    m = _run(new_match, 500, every=0)
    f = m.fork()
    f.submit(0, [SendBloons("RedGroup1")])
    f.step(30)
    m.step(30)
    assert f.digest() != m.digest()


def test_clone_and_bytes_round_trip(new_match):
    m = _run(new_match, 700, every=0)
    ms = m.state
    c = clone_state(ms)
    assert c is not ms and state_digest(c) == state_digest(ms)
    b = from_bytes(to_bytes(ms))
    assert state_digest(b) == state_digest(ms)
    with pytest.raises(ValueError):
        from_bytes(pickle.dumps(ms))


def test_clone_never_mutates_the_original_under_a_concurrent_reader(new_match):
    """e10_match11: clone_state used to park config = None / empty logs on the ORIGINAL for the pickle's duration,
    and a thread packing the same shared belief state read None ('max_round'). A reader of the original must never
    see a placeholder while another thread clones it in a loop."""
    import threading
    import time

    from bloonsim.match.snapshot import clone_state_pickle

    m = _run(new_match, 700, every=0)
    ms = m.state
    cfg, ev, res = ms.config, ms.events, ms.action_results
    assert ev.events  # a non-empty log: the empty-log placeholder is distinguishable
    before = state_digest(ms)
    ref = state_digest(clone_state_pickle(ms))
    stop = threading.Event()
    bad: list[str] = []
    clones: list = []

    def cloner() -> None:
        while not stop.is_set():
            clones.append(clone_state(ms, drop_events=len(clones) % 2 == 1))

    def reader() -> None:
        while not stop.is_set():
            if ms.config is not cfg:
                bad.append(f"config {ms.config!r:.40}")
            if ms.events is not ev:
                bad.append("events swapped")
            if ms.action_results is not res:
                bad.append("action_results swapped")
            if bad:
                return

    ts = [threading.Thread(target=cloner), threading.Thread(target=reader)]
    for t in ts:
        t.start()
    time.sleep(0.5)
    stop.set()
    for t in ts:
        t.join()
    assert not bad, bad[:3]
    assert len(clones) >= 2
    assert state_digest(ms) == before == ref
    full, light = clones[0], clones[1]
    assert state_digest(full) == ref and full.config is cfg and full.events is not ev
    assert full.events.events == ev.events and full.action_results == res and full.action_results is not res
    assert light.events.events == [] and light.events.keep_all == ev.keep_all
    assert state_digest(light, events=False) == state_digest(ms, events=False)


def test_digest_canonical_types(new_match):
    m = new_match()
    d0 = m.digest()
    m.state.sides[0].bloons.health = np.array([1.0], dtype=np.float32)
    d1 = m.digest()
    m.state.sides[0].bloons.health = np.array([1.0], dtype=np.float64)
    d2 = m.digest()
    assert len({d0, d1, d2}) == 3
    m.state.reported["unknown"] = {"b", "a"}
    d3 = m.digest()
    m.state.reported["unknown"] = {"a", "b"}
    assert m.digest() == d3
    m.state.players[0].cash = -0.0
    d4 = m.digest()
    m.state.players[0].cash = 0.0
    assert m.digest() != d4  # float.hex distinguishes the sign of zero


def test_digest_rejects_unknown_objects(new_match):
    m = new_match()

    class Weird:
        __slots__ = ()

    m.state.sides[0].stats["x"] = Weird()
    m.digest()  # slotted objects without state are walked (empty)
    m.state.sides[0].stats["x"] = lambda: None
    with pytest.raises(TypeError):
        m.digest()


@pytest.mark.parametrize("ticks", [1300])
def test_digest_independent_of_observation(new_match, ticks):
    """Observing never mutates the state."""
    a = _run(new_match, ticks)
    m = new_match(match_options={"digest_every": 60})
    for t in range(ticks):
        for tick, player, action in SCRIPT:
            if tick == t:
                m.submit(player, [action])
        m.observe(0)
        m.observe(1)
        m.step()
    assert m.digests == a.digests
