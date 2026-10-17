"""Determinism, forking, pacing, what-ifs, replays, GameData immutability and golden digests on the real data
(WORK_BREAKDOWN §2 WS5 "Determinism", "Pacing", "Parallel", "Replay"; ARCHITECTURE §6-7; ES §1.1).

Golden digests: ``golden_digests.json`` stores, for three scripted matches, the state digest every 600 ticks
together with the GameData fingerprint and the set of UNIMPLEMENTED features the run reached. A golden entry is
only compared when both match the current run (a workstream landing changes the set, so its run gets new goldens
instead of a false failure). Regenerate with ``BLOONSIM_REGEN_GOLDEN=1`` (prints new / unchanged / changed per key)
and commit the result on its own, as ``tests/conformance/README.md`` describes.
"""

from __future__ import annotations

import json
import os
import pickle
import time
from pathlib import Path

import pytest

from bloonsim.constants import DT
from bloonsim.match.actions import SendBloons

from ._support import match_config

pytestmark = pytest.mark.conformance

GOLDEN = Path(__file__).with_name("golden_digests.json")

#: (tick, player, action) on the real round flow (round 2 starts at tick 1721 for idle players)
SCRIPT = [(1730, 0, SendBloons("RedGroup1")), (1730, 1, SendBloons("RedGroup1")), (1800, 0, SendBloons("RedGroup1")),
          (1850, 1, SendBloons("BlueSpaced1")), (2000, 0, SendBloons("RedGroup1")), (2001, 1, SendBloons("RedGroup1"))]


def _match(gd, seed: int = 1, digest_every: int = 60, **cfg_kw):
    from bloonsim.match.match import Match

    return Match.new(match_config(seed=seed, **cfg_kw), gd, digest_every=digest_every)


def _scripted_run(gd, ticks: int, seed: int = 1, every: int = 60, observe: bool = False):
    m = _match(gd, seed=seed, digest_every=every)
    for t in range(ticks):
        for tick, player, action in SCRIPT:
            if tick == t:
                m.submit(player, [action])
        if observe:
            m.observe(0)
            m.observe(1)
        m.step()
    return m


# ---------------------------------------------------------------------------------------------------------------
# Same seed + same actions -> same digests (ARCHITECTURE §6)
# ---------------------------------------------------------------------------------------------------------------


def test_two_runs_equal_digests_every_60_ticks(gd):
    a = _scripted_run(gd, 2400)
    b = _scripted_run(gd, 2400)
    assert len(a.digests) >= 40 and a.digests == b.digests
    assert len(set(a.digests.values())) == len(a.digests)  # the state evolves every second
    assert sum(p.stats.get("sends", 0) for p in a.state.players) >= 4


def test_observing_never_changes_the_state(gd):
    assert _scripted_run(gd, 2100, observe=True).digests == _scripted_run(gd, 2100).digests


def test_seed_changes_the_digest(gd):
    assert _match(gd, seed=1).digest() != _match(gd, seed=2).digest()


def test_fork_runs_in_lockstep_for_600_ticks(gd):
    m = _scripted_run(gd, 1750, every=0)
    f = m.fork()
    assert f.digest() == m.digest()
    for k in range(600):
        if k == 10:
            for x in (m, f):
                x.submit(1, [SendBloons("RedGroup1")])
        m.step()
        f.step()
        if k % 60 == 0:
            assert f.digest() == m.digest(), k
    assert f.digest() == m.digest()


def test_fork_is_independent(gd):
    m = _scripted_run(gd, 1750, every=0)
    f = m.fork()
    f.submit(0, [SendBloons("RedGroup1")])
    f.step(30)
    m.step(30)
    assert f.digest() != m.digest()


def test_clone_and_bytes_round_trip(gd):
    from bloonsim.match.snapshot import clone_state, from_bytes, state_digest, to_bytes

    m = _scripted_run(gd, 1900, every=0)
    assert state_digest(clone_state(m.state)) == state_digest(m.state)
    assert state_digest(from_bytes(to_bytes(m.state))) == state_digest(m.state)


def test_restored_state_continues_identically(gd):
    from bloonsim.match.match import Match
    from bloonsim.match.snapshot import from_bytes, to_bytes

    m = _scripted_run(gd, 1900, every=0)
    r = Match.from_state(from_bytes(to_bytes(m.state)), gd)
    m.step(400)
    r.step(400)
    assert r.digest() == m.digest()


# ---------------------------------------------------------------------------------------------------------------
# Pacing (ES §1.1: acc += frameDt; acc = min(acc, 6 dt); whole ticks; remainder < 0.001 -> 0)
# ---------------------------------------------------------------------------------------------------------------


def test_pacer_caps_at_six_ticks_per_frame():
    from bloonsim.match.runner import RealtimePacer

    p = RealtimePacer(dt=DT)
    assert p.ticks_due(0.25) == 6
    for wall in (0.001, 0.0166, 0.1, 0.5, 3.0):
        assert 0 <= p.ticks_due(wall) <= 6


def test_pacer_60fps_is_one_tick_per_frame():
    from bloonsim.match.runner import RealtimePacer

    p = RealtimePacer(dt=DT)
    n = sum(p.ticks_due(1 / 60) for _ in range(600))
    assert 595 <= n <= 600


def _paced(gd, speed: float, until: int):
    from bloonsim.match.runner import PlayerSlot, RealtimePacer, drive, start_players
    from bloonsim.players.idle import IdlePlayer

    m = _match(gd, seed=4, digest_every=0)
    slots = (PlayerSlot(IdlePlayer()), PlayerSlot(IdlePlayer()))
    start_players(m, slots)
    pacer = RealtimePacer(dt=DT, speed=speed)
    while m.tick < until:
        drive(m, slots, min(pacer.ticks_due(1 / 60), until - m.tick))
    return m


def test_speed_1_and_8_reach_the_same_digest(gd):
    a, b = _paced(gd, 1.0, 1500), _paced(gd, 8.0, 1500)
    assert a.tick == b.tick == 1500 and a.digest() == b.digest()


# ---------------------------------------------------------------------------------------------------------------
# What-ifs and replays
# ---------------------------------------------------------------------------------------------------------------


def _jobs(gd):
    from bloonsim.match.actions import StampedAction
    from bloonsim.match.parallel import WhatIfJob
    from bloonsim.match.snapshot import to_bytes

    m = _scripted_run(gd, 1750, every=0)
    base, t = to_bytes(m.state), m.tick
    return [WhatIfJob(state_bytes=base, horizon_ticks=150 + 50 * k, tag=f"j{k}",
                      actions=tuple(StampedAction(tick=t + 5 * j, player=k % 2, seq=10_000 + j,
                                                  action=SendBloons("RedGroup1")) for j in range(k + 1)))
            for k in range(3)]


def test_what_ifs_inline_are_deterministic(gd):
    from bloonsim.match.parallel import run_what_ifs

    jobs = _jobs(gd)
    assert run_what_ifs(jobs, workers=0, gd=gd) == run_what_ifs(jobs, workers=0, gd=gd)


@pytest.mark.slow
def test_what_ifs_workers_2_equal_inline(gd):
    from bloonsim.match.parallel import run_what_ifs

    jobs = _jobs(gd)
    assert run_what_ifs(jobs, workers=2, gd=gd) == run_what_ifs(jobs, workers=0, gd=gd)


def test_replay_reproduces_every_digest(gd, tmp_path):
    from bloonsim.match.runner import PlayerSlot, run_headless_match
    from bloonsim.players.idle import IdlePlayer
    from bloonsim.players.replay import ReplayLog, play_back

    class Scripted(IdlePlayer):
        def act(self, obs):  # noqa: ANN001, ANN201
            return [SendBloons("RedGroup1")] if obs.tick in (1730, 1800, 1900) else ()

    cfg = match_config(seed=9, max_ticks=2400)
    m = run_headless_match(cfg, (PlayerSlot(Scripted()), PlayerSlot(IdlePlayer())), gd, digest_every=60)
    log = ReplayLog.from_match(m)
    path = tmp_path / "replay.json"
    log.save(path)
    back = play_back(ReplayLog.load(path), gd)
    assert back.tick == m.tick and back.digests == m.digests and back.digest() == m.digest()


# ---------------------------------------------------------------------------------------------------------------
# GameData is read-only (ARCHITECTURE §6 rule 4)
# ---------------------------------------------------------------------------------------------------------------


def _gd_bytes(gd) -> bytes:
    return pickle.dumps((gd.rules, gd.bloons, gd.rounds, gd.sends, gd.fingerprint), pickle.HIGHEST_PROTOCOL)


def test_gamedata_unchanged_by_a_match(gd):
    before = _gd_bytes(gd)
    _scripted_run(gd, 2400)
    assert _gd_bytes(gd) == before


# ---------------------------------------------------------------------------------------------------------------
# Golden digests of three scripted matches (WS7 ScriptedPlayer)
# ---------------------------------------------------------------------------------------------------------------

GOLDEN_MATCHES = {
    "meta_vs_idle": ("meta", None, 11, 3600),
    "easy_vs_meta": ("easy", "meta", 12, 3600),
    "meta_vs_meta": ("meta", "meta", 13, 3600),
}


def _player(gd, strategy):
    from bloonsim.players.idle import IdlePlayer

    if strategy is None:
        return IdlePlayer()
    from bloonsim.players.scripted import ScriptedPlayer, load_strategy

    return ScriptedPlayer(load_strategy(strategy), gd=gd)


def run_golden(gd, name: str):
    """Run one golden match; returns (digests every 600 ticks, sorted UNIMPLEMENTED features)."""
    from bloonsim.match.config import Loadout
    from bloonsim.match.events import EventKind
    from bloonsim.match.runner import PlayerSlot, run_headless_match
    from bloonsim.players.scripted import load_strategy

    s0, s1, seed, ticks = GOLDEN_MATCHES[name]
    los = tuple(Loadout(tuple(load_strategy(s).towers)) if s else Loadout(("DartMonkey", "BananaFarm",
                                                                             "MonkeyVillage")) for s in (s0, s1))
    from bloonsim.match.config import MatchConfig, VisibilityConfig
    from bloonsim.unknowns import UnknownsConfig

    cfg = MatchConfig(map_name="park", loadouts=los, seed=seed, unknowns=UnknownsConfig(),
                      visibility=(VisibilityConfig(), VisibilityConfig()), max_ticks=ticks)
    slots = (PlayerSlot(_player(gd, s0), decision_period_ticks=6), PlayerSlot(_player(gd, s1), decision_period_ticks=6))
    m = run_headless_match(cfg, slots, gd, digest_every=600)
    unimpl = sorted({str(e.data.get("what")) for e in m.state.events.events if e.kind is EventKind.UNIMPLEMENTED})
    return {str(k): v for k, v in sorted(m.digests.items())}, unimpl


def _load_golden() -> dict:
    try:
        return json.loads(GOLDEN.read_text())
    except (OSError, ValueError):
        return {}


def golden_change(old: dict | None, new: dict) -> str:
    """One line for a regenerated golden: ``new``, ``unchanged`` or ``changed`` (with the first differing tick)."""
    if old is None:
        return "new"
    if old == new:
        return "unchanged"
    diff = sorted((k for k in set(old) | set(new) if old.get(k) != new.get(k)), key=int)
    return f"changed ({len(diff)}/{len(set(old) | set(new))} digests differ, first at tick {diff[0]})"


def test_golden_change_report():
    assert golden_change(None, {"0": "a"}) == "new"
    assert golden_change({"0": "a", "600": "b"}, {"0": "a", "600": "b"}) == "unchanged"
    assert golden_change({"0": "a", "600": "b", "1200": "c"}, {"0": "a", "600": "x", "1200": "y"}) == \
        "changed (2/3 digests differ, first at tick 600)"


@pytest.mark.parametrize("name", sorted(GOLDEN_MATCHES))
def test_golden_digest(gd, name, capsys):
    digests, unimpl = run_golden(gd, name)
    again, _ = run_golden(gd, name)
    assert digests == again  # deterministic regardless of the stored goldens
    data = _load_golden()
    key = f"{name}|{gd.fingerprint}|{'+'.join(unimpl) or 'complete'}"
    if os.environ.get("BLOONSIM_REGEN_GOLDEN") == "1":
        # A regeneration is its own reviewed commit listing these lines (tests/conformance/README.md).
        status = golden_change(data.get(key), digests)
        others = sorted(k for k in data if k.split("|", 1)[0] == name and k != key)
        with capsys.disabled():
            print(f"\n[golden] {key}: {status}"
                  + (f" (other stored keys for {name}: {', '.join(others)})" if status == "new" and others else ""))
        data[key] = digests
        GOLDEN.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")
        return
    if key not in data:
        pytest.skip(f"no golden for {key!r} (implementation set changed); regenerate with BLOONSIM_REGEN_GOLDEN=1")
    assert digests == data[key]


# ---------------------------------------------------------------------------------------------------------------
# Performance (slow)
# ---------------------------------------------------------------------------------------------------------------


@pytest.mark.slow
def test_idle_match_runs_faster_than_10x_realtime(gd):
    m = _match(gd, digest_every=0)
    t0 = time.perf_counter()
    m.step(3600)
    elapsed = time.perf_counter() - t0
    assert 3600 / elapsed >= 600, f"{3600 / elapsed:.0f} ticks/s"
