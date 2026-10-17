"""Simulator benchmark: ticks/s per round, per-phase timers, clone/fork time, optional cProfile.

Scenarios:
  match  scripted meta vs meta on --map through --rounds (players decide every 6 ticks, as in the goldens)
  dense  a late, dense field: the towers of a park meta-vs-meta match at round 15, natural round --dense-round
         plus queued sends on both sides, stepped without players

Usage (from the worktree root, through tools/venv_run.py):
  tools/bench_sim.py match --map park --rounds 15 [--phases] [--profile] [--core py|cpp]
  tools/bench_sim.py dense [--dense-round 28] [--ticks 1800] [--core py|cpp]
  tools/bench_sim.py idle [--map park] [--dense-round 28] [--ticks 1800]   [perf] py vs cpp vs cpp_full / Rollout
  tools/bench_sim.py zoo [--towers A,B,C] [--tiers 2] [--dense-round 28]   [perf] towers on the full-tick engine
"""

from __future__ import annotations

import argparse
import cProfile
import os
import pstats
import sys
import time


def _args() -> argparse.Namespace:
    ap = argparse.ArgumentParser()
    ap.add_argument("scenario", choices=("match", "dense", "idle", "zoo"))
    ap.add_argument("--towers", default="DartMonkey,TackTower,SuperMonkey")
    ap.add_argument("--tiers", type=int, default=2)
    ap.add_argument("--map", default="park")
    ap.add_argument("--rounds", type=int, default=15)
    ap.add_argument("--seed", type=int, default=13)
    ap.add_argument("--dense-round", type=int, default=28)
    ap.add_argument("--ticks", type=int, default=1800)
    ap.add_argument("--core", choices=("py", "cpp"), default=None)
    ap.add_argument("--phases", action="store_true")
    ap.add_argument("--profile", action="store_true")
    ap.add_argument("--top", type=int, default=40)
    ap.add_argument("--rollout", type=int, default=0,
                    help="match: at each round start, fork and step this many ticks without players (search use)")
    return ap.parse_args()


A = _args()
if A.core:
    os.environ["BLOONSIM_CORE"] = A.core

from bloonsim.data.gamedata import load_game_data  # noqa: E402
from bloonsim.engine import phases as P  # noqa: E402
from bloonsim.match.config import Loadout, MatchConfig  # noqa: E402
from bloonsim.match.match import Match  # noqa: E402
from bloonsim.match.runner import PlayerSlot, drive, start_players  # noqa: E402
from bloonsim.match.snapshot import clone_state  # noqa: E402
from bloonsim.players.scripted import ScriptedPlayer, load_strategy  # noqa: E402

GD = load_game_data()
TIMERS: dict[str, float] = {}


def phase_overrides() -> dict:
    if not A.phases:
        return {}
    out = {}
    for ph, dotted in P.PHASE_IMPL.items():
        fn = P.resolve(dotted)

        def wrap(ms, gd, ctx, _fn=fn, _name=ph.value):  # noqa: ANN001, ANN202
            t0 = time.perf_counter()
            _fn(ms, gd, ctx)
            TIMERS[_name] = TIMERS.get(_name, 0.0) + time.perf_counter() - t0
        out[ph] = wrap
    return out


def clone_ms(ms, n: int = 5) -> float:
    t0 = time.perf_counter()
    for _ in range(n):
        clone_state(ms)
    return (time.perf_counter() - t0) / n * 1000.0


def meta_match(map_name: str, rounds: int, seed: int, **opts) -> tuple[Match, tuple[PlayerSlot, PlayerSlot]]:
    strat = load_strategy("meta")
    lo = Loadout(tuple(strat.towers))
    cfg = MatchConfig(map_name=map_name, loadouts=(lo, lo), seed=seed, max_round=rounds)
    m = Match.new(cfg, GD, **opts)
    slots = (PlayerSlot(ScriptedPlayer(strat, gd=GD), decision_period_ticks=6),
             PlayerSlot(ScriptedPlayer(load_strategy("meta"), gd=GD), decision_period_ticks=6))
    start_players(m, slots)
    return m, slots


def run_match() -> None:
    m, slots = meta_match(A.map, A.rounds, A.seed, phase_overrides=phase_overrides())
    prof = cProfile.Profile() if A.profile else None
    rows, clones, rolls = [], [], []
    last, t0, k0 = m.state.round.current, time.perf_counter(), m.tick
    t_all = time.perf_counter()
    paused = 0.0
    if prof:
        prof.enable()
    while m.result is None:
        drive(m, slots, 60)
        r = m.state.round.current
        if r != last:
            now = time.perf_counter()
            rows.append((last, m.tick - k0, now - t0, sum(len(s.towers) for s in m.state.sides)))
            if not prof:
                clones.append((r, clone_ms(m.state)))
                if A.rollout:
                    f = m.fork()
                    f.digest_every = None
                    t1 = time.perf_counter()
                    f.step(A.rollout)
                    rolls.append((r, f.tick - m.tick, time.perf_counter() - t1))
            paused += time.perf_counter() - now
            last, t0, k0 = r, time.perf_counter(), m.tick
    if prof:
        prof.disable()
    total = time.perf_counter() - t_all - paused
    print(f"match map={A.map} rounds<={A.rounds} core={os.environ.get('BLOONSIM_CORE', 'default')} "
          f"ticks={m.tick} wall={total:.2f}s -> {m.tick / total:.0f} ticks/s (players included)")
    for rnd, n, s, nt in rows:
        print(f"  round {rnd:3d}: {n:5d} ticks {s:6.2f}s {n / max(s, 1e-9):8.0f} ticks/s  towers={nt}")
    for r, c in clones:
        print(f"  clone at start of round {r:3d}: {c:.3f} ms")
    for r, n, s in rolls:
        print(f"  rollout from start of round {r:3d}: {n} ticks, no players: {n / max(s, 1e-9):8.0f} ticks/s")
    report(total, m.tick, prof)


def dense_state():
    """Towers of a park meta-vs-meta match at round 15, natural round A.dense_round, sends queued on both sides."""
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state

    m, slots = meta_match("park", 15, 13)
    while m.result is None:
        drive(m, slots, 60)
    specs = []
    for side in m.state.sides:
        specs.append(tuple(TowerSpec(t.type_name, t.x, t.y, tuple(t.upgrade_seq), t.targeting)
                           for t in side.towers.values() if t.kind == "tower"))
    sends = ("CeramicGroup1", "RainbowGroup1", "MOABSpaced1", "ZebraGroup1", "CeramicGroup1")  # queue limit 5
    sc = Scenario(config=m.state.config.__class__(map_name="park", loadouts=m.state.config.loadouts, seed=7),
                  round=A.dense_round, time_into_round=0.0,
                  players=tuple(PlayerSpec(cash=0.0, income=250.0, lives=10**6, towers=specs[i]) for i in (0, 1)),
                  incoming_sends=(sends, sends), trust_positions=True)
    return build_state(sc, GD)


def run_dense() -> None:
    ms = dense_state()
    m = Match.from_state(ms, GD, phase_overrides=phase_overrides())
    prof = cProfile.Profile() if A.profile else None
    t0 = time.perf_counter()
    if prof:
        prof.enable()
    peak = 0
    done = 0
    while done < A.ticks and m.result is None:
        m.step(60)
        done += 60
        peak = max(peak, sum(int(s.bloons.n) for s in m.state.sides))
    if prof:
        prof.disable()
    total = time.perf_counter() - t0
    tasks = sum(len(s.tasks) for s in m.state.sides)
    print(f"dense round={A.dense_round} core={os.environ.get('BLOONSIM_CORE', 'default')} ticks={done} "
          f"wall={total:.2f}s -> {done / total:.0f} ticks/s  peak_bloons={peak} "
          f"towers={sum(len(s.towers) for s in m.state.sides)} live_tasks_now={tasks}")
    print(f"  clone now: {clone_ms(m.state):.3f} ms")
    report(total, done, prof)


def run_idle() -> None:
    """[perf] No towers: natural round A.dense_round plus queued sends (Bloon Boost on both fields), stepped by the
    three engines: Match(core=py), Match(core=cpp), and the full-tick C++ engine (Match(core=cpp_full) in chunks, and
    a Rollout); plus clone costs (clone_state vs Rollout.clone)."""
    from bloonsim.fast import Rollout, available
    from bloonsim.match.actions import ActivatePower
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    lo = Loadout(("DartMonkey", "TackTower", "BombTower"))
    sends = ("CeramicGroup1", "RainbowGroup1", "MOABSpaced1", "ZebraGroup1", "LeadGroup1")

    def state(core: str):
        cfg = MatchConfig(map_name=A.map, loadouts=(lo, lo), seed=7, core=core)
        sc = Scenario(config=cfg, round=A.dense_round, time_into_round=0.0,
                      players=tuple(PlayerSpec(cash=0.0, income=250.0, lives=10**6,
                                               power_elapsed={"BloonPower_Boost": 1000.0}) for _ in (0, 1)),
                      incoming_sends=(sends, sends), trust_positions=True)
        return build_state(sc, GD)

    rows = []
    digests = {}
    for core in ("py", "cpp", "cpp_full"):
        if core == "cpp_full" and not available():
            continue
        m = Match.from_state(state(core), GD)
        for p in (0, 1):
            m.submit(p, [ActivatePower("BloonPower_Boost")])
        t0 = time.perf_counter()
        m.step(A.ticks)
        dt = time.perf_counter() - t0
        rows.append((f"Match(core={core})", A.ticks, dt))
        digests[core] = m.digest()
    if available():
        ms = state("py")
        r = Rollout(ms, GD)
        for p in (0, 1):
            r.submit(p, ActivatePower("BloonPower_Boost"))
        t0 = time.perf_counter()
        r.step(A.ticks)
        dt = time.perf_counter() - t0
        rows.append(("Rollout (C++ state)", A.ticks, dt))
        digests["rollout"] = r.digest()
        n = 200
        t0 = time.perf_counter()
        for _ in range(n):
            r.clone()
        c_roll = (time.perf_counter() - t0) / n * 1000.0
        print(f"  clone: clone_state {clone_ms(r.state):.3f} ms, Rollout.clone {c_roll:.4f} ms")
    print(f"idle map={A.map} round={A.dense_round} ticks={A.ticks} (no towers, 5 sends queued per field, Bloon Boost)")
    for name, n, s in rows:
        print(f"  {name:24s} {n / max(s, 1e-9):10.0f} ticks/s  ({s:.3f}s)")
    print(f"  digests equal: {len(set(digests.values())) == 1}")


def run_zoo() -> None:
    """[perf] Towers the full-tick engine supports (A.towers, two copies each per field, A.tiers tiers), natural round
    A.dense_round plus queued sends: Match(py), Match(cpp), Rollout (C++), and the Rollout clone cost."""
    from pathlib import Path

    from bloonsim.fast import Rollout, available

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
    from fast.helpers import zoo_state  # noqa: E402

    towers = tuple(A.towers.split(","))
    rows = []
    digests = {}
    for core in ("py", "cpp"):
        m = Match.from_state(zoo_state(GD, core, towers, round_index=A.dense_round, map_name=A.map, tiers=A.tiers), GD)
        t0 = time.perf_counter()
        m.step(A.ticks)
        rows.append((f"Match(core={core})", A.ticks, time.perf_counter() - t0))
        digests[core] = m.digest()
    if available():
        r = Rollout(zoo_state(GD, "py", towers, round_index=A.dense_round, map_name=A.map, tiers=A.tiers), GD)
        native = r.is_native
        t0 = time.perf_counter()
        r.step(A.ticks)
        rows.append((f"Rollout ({'C++' if native else 'Python fallback'})", A.ticks, time.perf_counter() - t0))
        digests["rollout"] = r.digest()
        n = 200
        t0 = time.perf_counter()
        for _ in range(n):
            r.clone()
        print(f"  clone: clone_state {clone_ms(r.state):.3f} ms, Rollout.clone {(time.perf_counter() - t0) / n * 1e3:.4f} ms")
    print(f"zoo {towers} tiers={A.tiers} map={A.map} round={A.dense_round} ticks={A.ticks}")
    for name, k, s in rows:
        print(f"  {name:26s} {k / max(s, 1e-9):10.0f} ticks/s  ({s:.3f}s)")
    print(f"  digests equal: {len(set(digests.values())) == 1}")


def report(total: float, ticks: int, prof: cProfile.Profile | None) -> None:
    if TIMERS:
        print(f"  phases: {sum(TIMERS.values()):.2f}s of {total:.2f}s wall")
        for k, v in sorted(TIMERS.items(), key=lambda kv: -kv[1]):
            print(f"    {k:20s} {v:7.3f}s {100 * v / total:5.1f}%  {1e6 * v / max(ticks, 1):8.1f} us/tick")
    if prof:
        st = pstats.Stats(prof, stream=sys.stdout)
        st.sort_stats("tottime").print_stats(A.top)
        st.sort_stats("cumulative").print_stats(A.top)


if __name__ == "__main__":
    {"match": run_match, "dense": run_dense, "idle": run_idle, "zoo": run_zoo}[A.scenario]()
