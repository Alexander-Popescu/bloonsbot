"""[D] The native observation path: ``Sim.observation`` (fs_obs.cpp) through ``Rollout.observe`` equals the Python
``build_observation`` on the exported state, field by field (the gate), plus ``Sim.outcome`` and the pool wiring.

Each test runs two identical Rollouts (one a clone of the other at the start, the same actions submitted to both):
the native one is only ever observed natively (never exported, so its events / results stay in the Sim), the other
is exported at every comparison and observed with the Python builder. Visibilities: the default, everything EXACT,
NET_SYNCED where it exists, everything HIDDEN; ``since_tick`` the previous decision and 0 (the whole log, which
also reads the Python mirror's part of the logs).
"""

from __future__ import annotations

import dataclasses
import random
from typing import Any

import pytest

from .zoos import FIXED, get_zoo, zoo_actions, zoo_state


@pytest.fixture(scope="module")
def cfull():
    from bloonsim import fast

    if not fast.available():
        pytest.skip("bloonsim._cfull is not built (python tools/build_core.py)")
    from bloonsim.fast import obs

    why = obs.ensure_registered()
    assert why is None, why
    return fast.lib


def _visibilities() -> list[Any]:
    from bloonsim.match.config import Visibility, VisibilityConfig

    names = [f.name for f in dataclasses.fields(VisibilityConfig)]
    synced = {"opponent_cash", "opponent_income", "opponent_lives"}
    return [VisibilityConfig(),
            VisibilityConfig(**{n: Visibility.EXACT for n in names}),
            VisibilityConfig(**{n: (Visibility.NET_SYNCED if n in synced else Visibility.EXACT) for n in names}),
            VisibilityConfig(**{n: Visibility.HIDDEN for n in names})]


VIS = None


def diff(a: Any, b: Any, path: str = "obs") -> str | None:
    """The first field where ``a`` and ``b`` differ (type included: an int is not a float), or None."""
    if type(a) is not type(b):
        return f"{path}: type {type(a).__name__} != {type(b).__name__} ({a!r} / {b!r})"
    if dataclasses.is_dataclass(a):
        for f in dataclasses.fields(a):
            d = diff(getattr(a, f.name), getattr(b, f.name), f"{path}.{f.name}")
            if d:
                return d
        return None
    if isinstance(a, (tuple, list)):
        if len(a) != len(b):
            return f"{path}: length {len(a)} != {len(b)}"
        for i, (x, y) in enumerate(zip(a, b)):
            d = diff(x, y, f"{path}[{i}]")
            if d:
                return d
        return None
    if isinstance(a, dict):
        if list(a) != list(b):
            return f"{path}: keys {list(a)} != {list(b)}"
        for k in a:
            d = diff(a[k], b[k], f"{path}[{k!r}]")
            if d:
                return d
        return None
    if isinstance(a, float):
        same = a == b or (a != a and b != b)
        return None if same and str(a) == str(b) else f"{path}: {a!r} != {b!r}"
    return None if a == b else f"{path}: {a!r} != {b!r}"


class Twin:
    """A native Rollout (observed natively, never exported) and its clone (exported, Python builder)."""

    def __init__(self, state: Any, gd: Any) -> None:
        from bloonsim.fast import Rollout

        self.gd = gd
        self.n = Rollout(state, gd, copy=False, require_native=False)
        self.p = self.n.clone()
        self.compared = 0
        self.native = 0

    def submit(self, player: int, action: Any, at_tick: int) -> None:
        self.n.submit(player, action, at_tick=at_tick)
        self.p.submit(player, action, at_tick=at_tick)

    def step(self, k: int) -> None:
        self.n.step(k)
        self.p.step(k)
        assert self.n.tick == self.p.tick

    def compare(self, player: int, vis: Any, since: int) -> Any:
        from bloonsim.match.observation import build_observation

        was_native = self.n.is_native
        before = sum(self.n.obs_fallbacks.values())
        a = self.n.observe(player, vis, since)
        b = build_observation(self.p.state, self.gd, player, vis, since)
        d = diff(a, b)
        assert d is None, f"tick {self.n.tick} player {player} since {since}: {d}"
        assert a == b
        self.compared += 1
        if was_native:
            assert sum(self.n.obs_fallbacks.values()) == before, dict(self.n.obs_fallbacks)
            self.native += 1
        return a

    def compare_all(self, since: tuple[int, int]) -> list[Any]:
        out = []
        for p in (0, 1):
            for v in VIS:
                for s in sorted({since[p], 0}):
                    out.append(self.compare(p, v, s))
        return out


@pytest.fixture(scope="module", autouse=True)
def _vis(cfull):
    global VIS
    VIS = _visibilities()


def _meta_twin(gd: Any, map_name: str, seed: int, rounds: int) -> tuple[Twin, list[Any]]:
    from bloonsim.match.match import match_info, new_state
    from bloonsim.match.pool import _slots, meta_jobs

    job = meta_jobs(1, maps=(map_name,), max_round=rounds, seed=seed, tower_powers=True)[0]
    tw = Twin(new_state(job.config, gd), gd)
    slots = _slots(job, gd)
    for i, s in enumerate(slots):
        s.player.reset(match_info(tw.n.state, gd, i))
        s.last_observed_tick = tw.n.tick
    return tw, slots


@pytest.mark.parametrize("map_name,seed", [("park", 3), ("mine", 4)])
def test_meta_match_every_decision(gd, cfull, map_name, seed):
    """Pooled meta mirror for 5 rounds: every decision tick, both players, four visibilities, two since ticks; the
    players act on the native observation."""
    tw, slots = _meta_twin(gd, map_name, seed, 5)
    decisions = 0
    k = 0
    while not tw.n.over:
        t = tw.n.tick
        if any(t >= s.next_decision_tick for s in slots):
            since = (slots[0].last_observed_tick, slots[1].last_observed_tick)
            if k % 4 == 0:  # the other visibilities / since ticks every 4th decision tick (the players' every one)
                tw.compare_all(since)
            k += 1
            for i, s in enumerate(slots):
                if t < s.next_decision_tick:
                    continue
                obs = tw.compare(i, tw.n.config.visibility[i], s.last_observed_tick)
                s.last_observed_tick = t
                for a in s.player.act(obs) or ():
                    tw.submit(i, a, t + max(0, s.reaction_delay_ticks))
                s.next_decision_tick = t + max(1, s.decision_period_ticks)
                decisions += 1
        nxt = min(s.next_decision_tick for s in slots)
        tw.step(max(1, nxt - t))
    tw.compare_all((0, 0))
    assert decisions > 500 and tw.native == tw.compared  # the meta boards are native all the way
    out_n, out_p = tw.n.outcome(), tw.p.outcome()
    assert out_n == out_p and out_n.over and out_n.round >= 5


ZOOS = sorted(FIXED) + ["meta"]


@pytest.mark.parametrize("name", ZOOS)
def test_zoo_observations(gd, cfull, name):
    """Every zoo (towers of every native kind, statuses, collectables, aircraft, powers, sends): compared every 30
    ticks for the zoo's length (at most 600 ticks)."""
    zoo = get_zoo(gd, name)
    st = zoo_state(gd, zoo, core="cpp_full")
    tw = Twin(st, gd)
    if not tw.n.is_native:
        pytest.skip(f"zoo {name} starts on Python: {tw.n.fallback_reason}")
    t0 = tw.n.tick
    for tick, sa in zoo_actions(zoo, t0, gd):
        tw.submit(sa.player, sa.action, tick)
    last = t0
    end = t0 + min(600, getattr(zoo, "ticks", 600) or 600)
    while tw.n.tick < end and not tw.n.over:
        tw.compare_all((last, last))
        last = tw.n.tick
        tw.step(30)
    tw.compare_all((last, last))
    assert tw.native > 0


class _View:
    """What RandomActionPlayer reads (``m.state``): the exported twin."""

    def __init__(self, r: Any) -> None:
        self.r = r

    @property
    def state(self) -> Any:
        return self.r.state


@pytest.mark.parametrize("map_name,seed", [("park", 3), ("the_rift", 5), ("mine", 7)])
def test_random_stream_observations(gd, cfull, map_name, seed):
    """A random action stream (tools/diff_streams.py RandomActionPlayer: every action kind, rejects, Python fallback
    ticks): compared at every decision. Python ticks export the native Rollout too, so its later observations read
    the Python mirror's logs together with the Sim's."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
    try:
        from diff_streams import RandomActionPlayer, random_loadout
    finally:
        sys.path.pop(0)
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import new_state

    rng = random.Random(seed)
    lo = (random_loadout(gd, rng), random_loadout(gd, rng))
    cfg = MatchConfig(map_name=map_name, loadouts=(Loadout(lo[0]), Loadout(lo[1])), seed=seed, core="cpp_full")
    st = new_state(cfg, gd)
    for p in st.players:
        p.lives = 10 ** 6
        p.cash = 12000.0
    tw = Twin(st, gd)
    view = _View(tw.p)
    players = (RandomActionPlayer(view, 0, gd, seed, 0.6, 1500), RandomActionPlayer(view, 1, gd, seed, 0.6, 1500))
    last = [0, 0]
    while tw.n.tick < 2400 and not tw.n.over:
        t = tw.n.tick
        for i, pl in enumerate(players):
            obs = tw.compare(i, tw.n.config.visibility[i], last[i])
            if t % 30 == 0:
                for v in VIS:
                    tw.compare(i, v, 0)
            last[i] = t
            for a in pl.act(obs):
                tw.submit(i, a, t)
        tw.step(6)
    assert tw.native > 0


def test_since_tick_and_mirror_merge(gd, cfull):
    """Exporting the native Rollout moves its logs into the Python mirror: the next native observations merge the
    mirror's part (since_tick before the export) with the Sim's."""
    from bloonsim.match.actions import SendBloons

    tw, slots = _meta_twin(gd, "park", 9, 3)
    tw.submit(0, SendBloons(tw.gd.sends[0].name), 1)
    tw.step(600)
    tw.compare_all((0, 300))
    _ = tw.n.state  # export: the Sim's logs go to the mirror
    tw.step(240)
    tw.compare_all((0, 500))
    tw.compare_all((tw.n.tick, tw.n.tick))


def test_native_objects_are_ordinary_dataclasses(gd, cfull):
    """The natively built objects pickle, deep-copy, replace and compare like Python-built ones, and building /
    dropping them leaks no references (shared members, interned strings, the action objects)."""
    import copy
    import gc
    import pickle
    import sys

    from bloonsim.match.events import EventKind
    from bloonsim.match.observation import Observation, TowerView

    tw, slots = _meta_twin(gd, "park", 2, 3)
    for k in range(40):
        t = tw.n.tick
        for i, s in enumerate(slots):
            obs = tw.n.observe(i, None, s.last_observed_tick)
            s.last_observed_tick = t
            for a in s.player.act(obs) or ():
                tw.submit(i, a, t)
        tw.step(60)
    obs = tw.n.observe(0, None, 0)
    assert type(obs) is Observation and obs.events and obs.my_board.towers
    assert pickle.loads(pickle.dumps(obs)) == obs and copy.deepcopy(obs) == obs
    t0 = obs.my_board.towers[0]
    assert type(t0) is TowerView and dataclasses.replace(t0, x=t0.x + 1.0).x == t0.x + 1.0
    with pytest.raises(dataclasses.FrozenInstanceError):
        t0.x = 0.0  # type: ignore[misc]
    assert repr(t0).startswith("TowerView(")
    kind = obs.events[0].kind
    act = obs.action_results[0].action if obs.action_results else None
    del obs, t0
    gc.collect()
    def refs() -> tuple:
        return tuple(sys.getrefcount(x) for x in (kind, EventKind, act, Observation, TowerView))

    before = refs()
    for _ in range(300):
        o = tw.n.observe(0, None, 0)
        o = tw.n.observe(1, None, 0)
    del o
    gc.collect()
    assert refs() == before


def test_outcome_and_strict_fallback(gd, cfull):
    from bloonsim.fast import NativeRequired, Rollout
    from bloonsim.match.match import new_state
    from bloonsim.match.pool import meta_jobs

    job = meta_jobs(1, maps=("park",), max_round=2, seed=5)[0]
    r = Rollout(new_state(job.config, gd), gd, copy=False, require_native=True)
    r.step(900)
    o = r.outcome()
    ms = r.clone().state
    assert (o.tick, o.round, o.lives, o.cash, o.income) == (ms.tick, ms.round.current,
                                                            (ms.players[0].lives, ms.players[1].lives),
                                                            (ms.players[0].cash, ms.players[1].cash),
                                                            (ms.players[0].income, ms.players[1].income))
    assert not o.over and o.winner is None and o.rejected == 0
    # a Python-only Rollout: the observation is the Python builder's (strict raises, lenient counts the reason)
    rp = Rollout(new_state(job.config, gd), gd, copy=False, native=False, require_native=False)
    rp.observe(0)
    assert sum(rp.obs_fallbacks.values()) == 1 and next(iter(rp.obs_fallbacks)).kind == "disabled"
    rs = Rollout(new_state(job.config, gd), gd, copy=False, native=False, require_native=True)
    with pytest.raises(NativeRequired):
        rs.observe(0)
    assert rs.observe(0, native=False).player == 0  # the Python builder on request


def test_drive_rollout_matches_python_reference(gd, cfull, monkeypatch):
    """runner.drive_rollout (native observations, no export per decision) reaches the state of
    run_headless_match(core="py") with the same players (digest-equal), and exports only when asked."""
    from bloonsim.fast import Rollout, bridge
    from bloonsim.match.match import new_state
    from bloonsim.match.pool import _slots, meta_jobs
    from bloonsim.match.runner import drive_rollout, run_headless_match, start_players
    from bloonsim.match.snapshot import state_digest

    job = meta_jobs(1, maps=("park",), max_round=3, seed=17)[0]
    r = Rollout(new_state(job.config, gd), gd, copy=False, require_native=True)
    slots = tuple(_slots(job, gd))
    start_players(r, slots)
    exports = []
    real = bridge.export_into
    monkeypatch.setattr(bridge, "export_into", lambda *a, **k: (exports.append(1), real(*a, **k))[1])
    while not r.over:
        drive_rollout(r, slots, 600)
    assert not exports and not r.obs_fallbacks
    ref = run_headless_match(dataclasses.replace(job.config, core="py"), tuple(_slots(job, gd)), gd)
    assert r.tick == ref.state.tick and state_digest(r.state) == state_digest(ref.state)
    assert len(exports) == 1


def test_pool_native_and_python_observations_agree(gd, cfull):
    """The pool's match loop with native observations reaches the same outcomes as with the Python builder."""
    from bloonsim.match.pool import meta_jobs, run_matches

    jobs = meta_jobs(2, maps=("park", "mine"), max_round=3, seed=21)
    a = run_matches(jobs, workers=0, gd=gd)
    b = run_matches([dataclasses.replace(j, native_obs=False) for j in jobs], workers=0, gd=gd)

    def key(o: Any) -> tuple:
        return (o.end_tick, o.end_round, o.winner, o.reason, o.lives, o.cash, o.income, o.actions, o.rejected,
                o.state_hash)

    assert [key(o) for o in a] == [key(o) for o in b]
