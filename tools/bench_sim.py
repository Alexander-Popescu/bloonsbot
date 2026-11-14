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

Training-shaped suite (tools/bench/, archive/docs/simulator/PERFORMANCE.md section 10):
  tools/bench_sim.py suite [--json out.json] [--md out.md] [--phases] [--maps a,b] [--rounds 5,12,20,30]
        snapshots (cached in scratch/bench_cache/), then one child process per engine group: `py` under
        BLOONSIM_CORE=py (pure reference), `cpp,cpp_full`; merges the rows, checks digests, prints markdown
  tools/bench_sim.py training --engines py|cpp|cpp_full,... [--json part.json]   one group in this process
  tools/bench_sim.py snapprofile [--map park] [--round 20] [--ticks 1800] [--top 20] [--players] [--core py]
        cProfile of one cached meta snapshot window
  tools/bench_sim.py cbreak [--ticks 6000]   wall-clock breakdown of the full-tick engine (idle, zoo, zoo forced)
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
    ap.add_argument("scenario", choices=("match", "dense", "idle", "zoo", "training", "suite", "snapprofile",
                                         "cbreak"))
    # training-shaped suite
    ap.add_argument("--engines", default="py,cpp,cpp_full")
    ap.add_argument("--maps", default="park,hydro_dam,mine,interchange,swamp,the_rift")
    ap.add_argument("--rounds-list", "--snap-rounds", dest="snap_rounds", default="5,12,20,30")
    ap.add_argument("--rush-rounds", default="13,22")
    ap.add_argument("--rush-maps", default=None, help="default: --maps")
    ap.add_argument("--kinds", default="meta,rush,fields")
    ap.add_argument("--player-ticks", type=int, default=1800)
    ap.add_argument("--rollout-ticks", type=int, default=600)
    ap.add_argument("--clone-reps", type=int, default=20)
    ap.add_argument("--zoo-round", type=int, default=25)
    ap.add_argument("--stale-native-towers", action="store_true",
                    help="also run the zoo with bridge.NATIVE_TOWERS forced on (stage-2a tower code, not exact)")
    ap.add_argument("--cache-dir", default=None)
    ap.add_argument("--json", default=None)
    ap.add_argument("--md", default=None)
    ap.add_argument("--round", type=int, default=20, help="snapprofile: snapshot round")
    ap.add_argument("--players", action="store_true", help="snapprofile: step with both scripted players")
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


# ------------------------------------------------------------------------------------------------------------------
# training-shaped suite (tools/bench/)
# ------------------------------------------------------------------------------------------------------------------

def _csv(s: str | None) -> tuple[str, ...]:
    return tuple(x.strip() for x in (s or "").split(",") if x.strip())


def _params():  # noqa: ANN202
    from tools.bench.training import Params

    return Params(ticks=A.ticks, player_ticks=A.player_ticks, rollout_ticks=A.rollout_ticks, clone_reps=A.clone_reps,
                  phases=A.phases, dense_round=A.dense_round, zoo_round=A.zoo_round, zoo_towers=_csv(A.towers),
                  zoo_tiers=A.tiers, idle_round=A.dense_round, stale_native_towers=A.stale_native_towers)


def _cache_dir():  # noqa: ANN202
    from pathlib import Path

    from tools.bench.snapshots import DEFAULT_CACHE

    return Path(A.cache_dir) if A.cache_dir else DEFAULT_CACHE


def _git_head() -> str:
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    try:
        git = root / ".git"
        if git.is_file():  # a worktree: "gitdir: <path>"
            git = Path(git.read_text().split(":", 1)[1].strip())
        head = (git / "HEAD").read_text().strip()
        if head.startswith("ref:"):
            ref = head.split(" ", 1)[1]
            for base in (git, git.parent.parent if git.parent.name == "worktrees" else git):
                p = base / ref
                if p.is_file():
                    return p.read_text().strip()
            packed = (git.parent.parent / "packed-refs") if git.parent.name == "worktrees" else git / "packed-refs"
            for line in packed.read_text().splitlines() if packed.is_file() else ():
                if line.endswith(" " + ref):
                    return line.split()[0]
            return ref
        return head
    except OSError:
        return "unknown"


def _machine() -> dict:
    import platform

    import numpy as np

    return {"platform": platform.platform(), "machine": platform.machine(), "processor": platform.processor(),
            "python": platform.python_version(), "numpy": np.__version__, "cpus": os.cpu_count()}


def run_training() -> None:
    import json

    from tools.bench.report import markdown, merge
    from tools.bench.training import run_training as _run

    res = _run(GD, engines=_csv(A.engines), maps=_csv(A.maps), rounds=tuple(int(x) for x in _csv(A.snap_rounds)),
               rush_rounds=tuple(int(x) for x in _csv(A.rush_rounds)),
               rush_maps=_csv(A.rush_maps) if A.rush_maps else None, p=_params(), kinds=_csv(A.kinds),
               cache_dir=_cache_dir(), log=lambda s: print(s, flush=True))
    res["env"]["bloonsim_core_env"] = os.environ.get("BLOONSIM_CORE", "")
    if A.json:
        with open(A.json, "w", encoding="utf-8") as fh:
            json.dump(res, fh, indent=1, default=str)
    md = markdown(merge([res]))
    if A.md:
        with open(A.md, "w", encoding="utf-8") as fh:
            fh.write(md)
    print(md)


def run_suite() -> None:
    """Snapshots first (this process), then the `py` group under BLOONSIM_CORE=py and the native group, each in a
    child process; merged rows -> --json / --md / stdout."""
    import json
    import subprocess
    from pathlib import Path

    from tools.bench import snapshots
    from tools.bench.report import markdown, merge

    root = Path(__file__).resolve().parents[1]
    cache = _cache_dir()
    maps, rush_maps = _csv(A.maps), _csv(A.rush_maps) if A.rush_maps else _csv(A.maps)
    kinds = _csv(A.kinds)
    t0 = time.perf_counter()
    for mp in maps:
        want = (tuple(int(x) for x in _csv(A.snap_rounds)) if "meta" in kinds else ()) + \
               (tuple(int(x) for x in _csv(A.rush_rounds)) if "rush" in kinds and mp in rush_maps else ())
        if want:
            snapshots.ensure(GD, mp, want, cache_dir=cache, log=lambda s: print(s, flush=True))
    print(f"snapshots ready ({time.perf_counter() - t0:.1f}s)", flush=True)
    groups = []
    engines = _csv(A.engines)
    if "py" in engines:
        groups.append(("py", ("py",)))
    native = tuple(e for e in engines if e != "py")
    if native:
        groups.append(("native", native))
    parts_dir = cache / "parts"
    parts_dir.mkdir(parents=True, exist_ok=True)
    fwd = ["--maps", A.maps, "--snap-rounds", A.snap_rounds, "--rush-rounds", A.rush_rounds, "--kinds", A.kinds,
           "--ticks", str(A.ticks), "--player-ticks", str(A.player_ticks), "--rollout-ticks", str(A.rollout_ticks),
           "--clone-reps", str(A.clone_reps), "--dense-round", str(A.dense_round), "--zoo-round", str(A.zoo_round),
           "--towers", A.towers, "--tiers", str(A.tiers), "--cache-dir", str(cache)]
    if A.rush_maps:
        fwd += ["--rush-maps", A.rush_maps]
    if A.phases:
        fwd.append("--phases")
    if A.stale_native_towers:
        fwd.append("--stale-native-towers")
    results = []
    for name, engs in groups:
        part = parts_dir / f"part_{name}.json"
        cmd = [sys.executable, "-I", str(root / "tools" / "venv_run.py"), str(root), "tools/bench_sim.py", "training",
               "--engines", ",".join(engs), "--json", str(part), "--md", str(parts_dir / f"part_{name}.md"), *fwd]
        if name == "py":
            cmd += ["--core", "py"]
        print(f"== engine group {name}: {','.join(engs)}", flush=True)
        t1 = time.perf_counter()
        subprocess.run(cmd, check=True)
        print(f"== group {name} done ({time.perf_counter() - t1:.1f}s)", flush=True)
        with open(part, encoding="utf-8") as fh:
            results.append(json.load(fh))
    res = merge(results)
    res["commit"] = _git_head()
    res["machine"] = _machine()
    res["wall_s"] = time.perf_counter() - t0
    md = f"commit {res['commit']}, machine {res['machine']}, suite wall {res['wall_s']:.0f}s\n\n" + markdown(res)
    if A.json:
        with open(A.json, "w", encoding="utf-8") as fh:
            json.dump(res, fh, indent=1, default=str)
    if A.md:
        with open(A.md, "w", encoding="utf-8") as fh:
            fh.write(md)
    print(md)


def run_snapprofile() -> None:
    from bloonsim.match.match import Match
    from tools.bench import snapshots
    from tools.bench.training import with_core

    snap = snapshots.ensure(GD, A.map, (A.round,), cache_dir=_cache_dir())[A.round]
    if not snap.reached:
        sys.exit(f"{A.map} round {A.round}: not reached ({snap.meta})")
    core = os.environ.get("BLOONSIM_CORE") or "cpp"
    m = Match.from_state(with_core(snap.state(), core), GD)
    slots = snap.players(GD, m) if A.players else None
    prof = cProfile.Profile()
    k0 = m.tick
    t0 = time.perf_counter()
    prof.enable()
    if slots:
        drive(m, slots, A.ticks)
    else:
        m.step(A.ticks)
    prof.disable()
    wall = time.perf_counter() - t0
    n = m.tick - k0
    print(f"snapprofile {A.map} round {A.round} core={core} players={A.players} ticks={n} wall={wall:.2f}s "
          f"(profiled) -> {n / wall:.0f} ticks/s; snapshot {snap.meta.get('towers')} towers")
    st = pstats.Stats(prof, stream=sys.stdout)
    st.sort_stats("cumulative").print_stats(A.top)
    st.sort_stats("tottime").print_stats(A.top)


def run_cbreak() -> None:
    import json

    from tools.bench.training import cxx_breakdown

    for which in ("idle", "zoo", "zoo_stale"):
        out = cxx_breakdown(GD, which, _params())
        print(json.dumps(out, default=str))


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
    {"match": run_match, "dense": run_dense, "idle": run_idle, "zoo": run_zoo, "training": run_training,
     "suite": run_suite, "snapprofile": run_snapprofile, "cbreak": run_cbreak}[A.scenario]()
