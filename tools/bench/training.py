"""Training-shaped measurements (tools/bench_sim.py ``training`` / ``suite``).  [perf]

Engines:
  py        ``Match`` with ``config.core="py"`` (the reference; run it in a process started with ``BLOONSIM_CORE=py``
            so ``f32`` / ``row_of`` are the pure-Python versions too, as ``suite`` does)
  cpp       ``Match`` with ``config.core="cpp"`` (the ``_ccore`` hot loops)
  cpp_full  the full-tick engine: ``Rollout`` for stepping without players / clone / fork rollouts / rushes, and
            ``Match(core="cpp_full")`` for stepping with players. Every tick the C++ engine cannot run falls back to
            the Python engine; rows record ``python_ticks`` and the ``bridge.check_supported`` reason.

Scenarios:
  meta_vs_meta  cached meta-vs-meta snapshots (tools.bench.snapshots) at round starts; phases
                ``step`` (no players), ``players`` (both scripted players deciding every 6 ticks), ``clone`` and
                ``rollout`` (fork + N ticks without players)
  rush          the round-13 snapshot plus a forced all-out (Bloon Boost + 5 grouped regrow zebras per player) and
                the round-22 snapshot plus BFB / ZOMG / MOAB sends with Bloon Boost, against the meta boards
                (both players get a cash bonus and a ready Bloon Boost); stepped without players
  dense         PERFORMANCE.md section 2: park meta towers of round 15 at natural round 28 plus 5 queued sends
  zoo           PERFORMANCE.md section 8: Dart / Tack / Super tier 2 (two each per field), park round 25, sends
  idle          PERFORMANCE.md section 8: no towers, park round 28, 5 queued sends and Bloon Boost per field

Every row carries the end-of-window ``state_digest``; the report checks the engines agree.
"""

from __future__ import annotations

import dataclasses
import hashlib
import pickle
import time
from pathlib import Path
from typing import Any, Callable

from tools.bench import snapshots as S

MAPS = ("park", "hydro_dam", "mine", "interchange", "swamp", "the_rift")
ROUNDS = (5, 12, 20, 30)
RUSH_ROUNDS = (13, 22)
ENGINES = ("py", "cpp", "cpp_full")
BOOST = "BloonPower_Boost"
#: (bloonset, camo, regrow) per player; the receiver's queue holds 5
RUSH_SENDS: dict[int, tuple[tuple[str, bool, bool], ...]] = {
    13: (("ZebraGroup1", False, True),) * 5,
    22: (("BFBGroup1", False, False), ("ZOMGSpaced1", False, False), ("BFBSpaced1", False, False),
         ("MOABGroup1", False, False), ("MOABGroup1", False, False)),
}
RUSH_CASH_BONUS = 25000.0
DENSE_SENDS = ("CeramicGroup1", "RainbowGroup1", "MOABSpaced1", "ZebraGroup1", "CeramicGroup1")
IDLE_SENDS = ("CeramicGroup1", "RainbowGroup1", "MOABSpaced1", "ZebraGroup1", "LeadGroup1")


@dataclasses.dataclass
class Params:
    ticks: int = 1800  # step without players, rush, dense, zoo, idle
    player_ticks: int = 1800  # step with players
    rollout_ticks: int = 600
    clone_reps: int = 20
    sample_every: int = 30  # field counts (peaks) every N ticks, excluded from the timing
    phases: bool = False  # extra per-phase timed pass (py / cpp) of the no-player window
    dense_round: int = 28
    zoo_round: int = 25
    zoo_towers: tuple[str, ...] = ("DartMonkey", "TackTower", "SuperMonkey")
    zoo_tiers: int = 2
    idle_round: int = 28
    stale_native_towers: bool = False  # also run the zoo with bridge.NATIVE_TOWERS forced on (stage-2a code)


# ------------------------------------------------------------------------------------------------------------------
# helpers
# ------------------------------------------------------------------------------------------------------------------

def engine_status() -> dict[str, Any]:
    from bloonsim import core, fast
    from bloonsim.fast import bridge

    return {"ccore_built": core.available(), "cfull_built": fast.available(),
            "pure_python_helpers": not core.PURE_FAST, "native_towers": bool(bridge.NATIVE_TOWERS)}


def with_core(ms: Any, engine: str) -> Any:
    ms.config = dataclasses.replace(ms.config, core=engine)
    return ms


class PhaseTimer:
    """Phase overrides that time every engine phase (``Match(phase_overrides=...)``)."""

    def __init__(self) -> None:
        self.t: dict[str, float] = {}

    def overrides(self) -> dict:
        from bloonsim.engine import phases as P

        out = {}
        for ph, dotted in P.PHASE_IMPL.items():
            fn = P.resolve(dotted)

            def wrap(ms, gd, ctx, _fn=fn, _name=ph.value, _t=self.t):  # noqa: ANN001, ANN202
                t0 = time.perf_counter()
                _fn(ms, gd, ctx)
                _t[_name] = _t.get(_name, 0.0) + time.perf_counter() - t0
            out[ph] = wrap
        return out


def _peaks(acc: dict[str, int], cur: dict[str, int]) -> None:
    for k, v in cur.items():
        if v > acc.get(k, -1):
            acc[k] = v


def _count_python_ticks(m: Any) -> list[int]:
    """Count the ``Match._step_one`` calls (the Python-engine ticks of a ``core="cpp_full"`` match)."""
    counter = [0]
    orig = m._step_one

    def counted() -> None:
        counter[0] += 1
        orig()
    m._step_one = counted
    return counter


def _step_match(m: Any, n: int, every: int, slots: Any = None) -> tuple[int, float, dict[str, int]]:
    """Step ``m`` ``n`` ticks (``drive`` with ``slots`` when given) -> (ticks run, wall s without sampling, peaks)."""
    from bloonsim.match.runner import drive

    peaks: dict[str, int] = {}
    _peaks(peaks, S.field_counts(m.state))
    done = 0
    wall = 0.0
    while done < n and m.result is None:
        k = min(every, n - done)
        t = m.tick
        t0 = time.perf_counter()
        if slots is not None:
            drive(m, slots, k)
        else:
            m.step(k)
        wall += time.perf_counter() - t0
        if m.tick == t:
            break
        done += m.tick - t
        _peaks(peaks, S.field_counts(m.state))
    return done, wall, peaks


def _row(scenario: str, map_name: str, rnd: int, engine: str, phase: str, **kw: Any) -> dict[str, Any]:
    r = {"scenario": scenario, "map": map_name, "round": rnd, "engine": engine, "phase": phase}
    r.update(kw)
    ticks, wall = r.get("ticks"), r.get("wall_s")
    if ticks and wall:
        r["tps"] = ticks / wall
        r["us_tick"] = 1e6 * wall / ticks
    return r


def _reason(ms: Any, gd: Any) -> str | None:
    from bloonsim.fast import available, bridge

    if not available():
        return "bloonsim._cfull not built"
    return bridge.check_supported(ms, gd)


# ------------------------------------------------------------------------------------------------------------------
# generic engine runs on a state factory
# ------------------------------------------------------------------------------------------------------------------

def step_rows(gd: Any, scenario: str, map_name: str, rnd: int, engine: str, make_state: Callable[[str], Any],
              p: Params, *, submit: Callable[[Any, bool], list] | None = None, phases: bool = False,
              clone: bool = True) -> list[dict[str, Any]]:
    """``step`` (``p.ticks`` without players), optional ``phases`` pass, and ``clone`` rows for one engine.
    ``submit(stepper, is_rollout)`` stamps actions before the window and returns their stamped actions."""
    from bloonsim.fast import Rollout, available
    from bloonsim.match.match import Match
    from bloonsim.match.snapshot import clone_state

    rows: list[dict[str, Any]] = []
    if engine == "cpp_full":
        if not available():
            return [_row(scenario, map_name, rnd, engine, "step", skipped="bloonsim._cfull not built")]
        ms = make_state(engine)
        reason = _reason(ms, gd)
        r = Rollout(ms, gd, copy=False)
        native_start = r.is_native
        stamped = submit(r, True) if submit else []
        t0 = time.perf_counter()
        done = r.step(p.ticks)
        wall = time.perf_counter() - t0
        results = r.poll_results()
        rows.append(_row(scenario, map_name, rnd, engine, "step", ticks=done, wall_s=wall,
                         python_ticks=r.python_ticks, native=r.python_ticks == 0, native_start=native_start,
                         native_end=r.is_native, reason=reason, digest=r.digest(),
                         actions=_action_summary(stamped, results)))
        if clone:
            r = Rollout(make_state(engine), gd, copy=False)
            n = max(1, p.clone_reps)
            t0 = time.perf_counter()
            for _ in range(n):
                r.clone()
            rows.append(_row(scenario, map_name, rnd, engine, "clone",
                             clone_ms=(time.perf_counter() - t0) / n * 1e3, native=r.is_native, reason=reason))
        return rows
    m = Match.from_state(make_state(engine), gd)
    stamped = submit(m, False) if submit else []
    done, wall, peaks = _step_match(m, p.ticks, p.sample_every)
    results = [(x.seq, x.accepted, x.reason.value if x.reason is not None else None)
               for x in m.state.action_results]
    rows.append(_row(scenario, map_name, rnd, engine, "step", ticks=done, wall_s=wall, peaks=peaks,
                     digest=m.digest(), actions=_action_summary(stamped, results)))
    if phases:
        pt = PhaseTimer()
        m = Match.from_state(make_state(engine), gd, phase_overrides=pt.overrides())
        if submit:
            submit(m, False)
        done2, wall2, _ = _step_match(m, p.ticks, p.sample_every)
        rows.append(_row(scenario, map_name, rnd, engine, "phases", ticks=done2, wall_s=wall2,
                         phases_us={k: 1e6 * v / max(done2, 1) for k, v in sorted(pt.t.items(), key=lambda kv: -kv[1])}))
    if clone:
        ms = make_state(engine)
        n = max(1, p.clone_reps)
        t0 = time.perf_counter()
        for _ in range(n):
            clone_state(ms)
        rows.append(_row(scenario, map_name, rnd, engine, "clone", clone_ms=(time.perf_counter() - t0) / n * 1e3))
    return rows


def _action_summary(stamped: list, results: list) -> dict[str, Any] | None:
    if not stamped:
        return None
    seqs = {sa.seq for sa in stamped}
    mine = [r for r in results if r[0] in seqs]
    rej: dict[str, int] = {}
    for _seq, acc, reason in mine:
        if not acc:
            rej[str(reason)] = rej.get(str(reason), 0) + 1
    return {"submitted": len(stamped), "accepted": sum(1 for r in mine if r[1]), "rejected": rej}


# ------------------------------------------------------------------------------------------------------------------
# meta vs meta snapshots
# ------------------------------------------------------------------------------------------------------------------

def meta_rows(gd: Any, snap: S.Snapshot, engine: str, p: Params) -> list[dict[str, Any]]:
    from bloonsim.fast import Rollout, available
    from bloonsim.match.match import Match

    mp, rnd = snap.key["map"], snap.key["round"]
    info = {"snap_tick": snap.meta["tick"], "snap_towers": snap.meta["towers"]}
    rows = [dict(r, **info) for r in step_rows(gd, "meta_vs_meta", mp, rnd, engine,
                                               lambda e: with_core(snap.state(), e), p, phases=p.phases)]
    # with players
    if engine != "cpp_full" or available():
        m = Match.from_state(with_core(snap.state(), engine), gd)
        slots = snap.players(gd, m)
        counter = _count_python_ticks(m) if engine == "cpp_full" else None
        done, wall, peaks = _step_match(m, p.player_ticks, p.sample_every, slots)
        extra: dict[str, Any] = {}
        if counter is not None:
            extra = {"python_ticks": counter[0], "native": counter[0] == 0}
        rows.append(dict(_row("meta_vs_meta", mp, rnd, engine, "players", ticks=done, wall_s=wall, peaks=peaks,
                              digest=m.digest(), **extra), **info))
    # fork rollout
    if engine == "cpp_full":
        if available():
            r = Rollout(with_core(snap.state(), engine), gd, copy=False)
            t0 = time.perf_counter()
            f = r.clone()
            done = f.step(p.rollout_ticks)
            wall = time.perf_counter() - t0
            rows.append(dict(_row("meta_vs_meta", mp, rnd, engine, "rollout", ticks=done, wall_s=wall,
                                  python_ticks=f.python_ticks, native=f.python_ticks == 0, digest=f.digest()), **info))
    else:
        m = Match.from_state(with_core(snap.state(), engine), gd)
        t0 = time.perf_counter()
        f = m.fork()
        f.digest_every = None
        f.step(p.rollout_ticks)
        wall = time.perf_counter() - t0
        rows.append(dict(_row("meta_vs_meta", mp, rnd, engine, "rollout", ticks=f.tick - m.tick, wall_s=wall,
                              digest=f.digest()), **info))
    return rows


# ------------------------------------------------------------------------------------------------------------------
# rushes
# ------------------------------------------------------------------------------------------------------------------

def rush_state(snap: S.Snapshot, engine: str) -> Any:
    from bloonsim.f32 import f32

    ms = with_core(snap.state(), engine)
    for pl in ms.players:
        pl.cash += RUSH_CASH_BONUS
        for t in pl.powers:
            if t.power == BOOST:
                t.elapsed = f32(1000.0)
    return ms


def rush_actions(rnd: int) -> list:
    from bloonsim.match.actions import ActivatePower, SendBloons

    return [ActivatePower(BOOST)] + [SendBloons(b, camo=c, regrow=g) for b, c, g in RUSH_SENDS[rnd]]


def _submit_rush(rnd: int) -> Callable[[Any, bool], list]:
    def submit(stepper: Any, is_rollout: bool) -> list:
        out = []
        for pl in (0, 1):
            acts = rush_actions(rnd)
            if is_rollout:
                out.extend(stepper.submit(pl, a) for a in acts)
            else:
                out.extend(stepper.submit(pl, acts))
        return out
    return submit


def rush_rows(gd: Any, snap: S.Snapshot, engine: str, p: Params) -> list[dict[str, Any]]:
    mp, rnd = snap.key["map"], snap.key["round"]
    name = {13: "r13_allout_regrow_zebras_boost", 22: "r22_bfb_zomg_moab_boost"}.get(rnd, f"r{rnd}")
    rows = step_rows(gd, "rush", mp, rnd, engine, lambda e: rush_state(snap, e), p, submit=_submit_rush(rnd),
                     clone=False)
    for r in rows:
        r["rush"] = name
    return rows


# ------------------------------------------------------------------------------------------------------------------
# dense / zoo / idle (the existing bench_sim scenarios)
# ------------------------------------------------------------------------------------------------------------------

def dense_state(gd: Any, dense_round: int, cache_dir: Path = S.DEFAULT_CACHE) -> Any:
    """bench_sim ``dense``: the towers of a park meta-vs-meta match at round 15 (``max_round=15``, played to its
    end), natural round ``dense_round`` plus 5 queued sends on both sides. Cached like the snapshots."""
    from bloonsim.match.runner import drive
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state

    key = S.cache_key(gd, "park", 15)
    tag = hashlib.sha256(repr((key, dense_round, DENSE_SENDS)).encode()).hexdigest()[:10]
    path = Path(cache_dir) / f"dense_{key['fingerprint'][:12]}_{tag}.pkl"
    if path.is_file():
        try:
            ms = pickle.loads(path.read_bytes())
            if S.config_is_current(ms):
                return ms
        except Exception:  # noqa: BLE001 - a stale pickle: regenerate
            pass
    m, slots = S.meta_match(gd, "park", 15, core="cpp")
    while m.result is None:
        drive(m, slots, 60)
    specs = []
    for side in m.state.sides:
        specs.append(tuple(TowerSpec(t.type_name, t.x, t.y, tuple(t.upgrade_seq), t.targeting)
                           for t in side.towers.values() if t.kind == "tower"))
    cfg = dataclasses.replace(m.state.config, seed=7, max_round=None, core=None)
    sc = Scenario(config=cfg, round=dense_round, time_into_round=0.0,
                  players=tuple(PlayerSpec(cash=0.0, income=250.0, lives=10**6, towers=specs[i]) for i in (0, 1)),
                  incoming_sends=(DENSE_SENDS, DENSE_SENDS), trust_positions=True)
    ms = build_state(sc, gd)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(pickle.dumps(ms, pickle.HIGHEST_PROTOCOL))
    return ms


def idle_state(gd: Any, engine: str, rnd: int, map_name: str = "park") -> Any:
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    lo = Loadout(("DartMonkey", "TackTower", "BombTower"))
    cfg = MatchConfig(map_name=map_name, loadouts=(lo, lo), seed=7, core=engine)
    sc = Scenario(config=cfg, round=rnd, time_into_round=0.0,
                  players=tuple(PlayerSpec(cash=0.0, income=250.0, lives=10**6,
                                           power_elapsed={BOOST: 1000.0}) for _ in (0, 1)),
                  incoming_sends=(IDLE_SENDS, IDLE_SENDS), trust_positions=True)
    return build_state(sc, gd)


def zoo_state(gd: Any, engine: str, p: Params, map_name: str = "park") -> Any:
    from tests.fast.helpers import zoo_state as _zoo

    return _zoo(gd, engine, tuple(p.zoo_towers), round_index=p.zoo_round, map_name=map_name, tiers=p.zoo_tiers)


def _submit_boost(stepper: Any, is_rollout: bool) -> list:
    from bloonsim.match.actions import ActivatePower

    if is_rollout:
        return [stepper.submit(pl, ActivatePower(BOOST)) for pl in (0, 1)]
    return [sa for pl in (0, 1) for sa in stepper.submit(pl, [ActivatePower(BOOST)])]


def field_rows(gd: Any, engine: str, p: Params, cache_dir: Path = S.DEFAULT_CACHE) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    dense = pickle.dumps(dense_state(gd, p.dense_round, cache_dir), pickle.HIGHEST_PROTOCOL)
    rows += step_rows(gd, "dense", "park", p.dense_round, engine, lambda e: with_core(pickle.loads(dense), e), p,
                      phases=p.phases)
    rows += step_rows(gd, "zoo", "park", p.zoo_round, engine, lambda e: zoo_state(gd, e, p), p, phases=p.phases)
    if engine == "cpp_full" and p.stale_native_towers:
        from bloonsim.fast import bridge

        old = bridge.NATIVE_TOWERS
        bridge.NATIVE_TOWERS = True
        try:
            st = step_rows(gd, "zoo", "park", p.zoo_round, engine, lambda e: zoo_state(gd, e, p), p)
        finally:
            bridge.NATIVE_TOWERS = old
        for r in st:
            r["engine"] = "cpp_full_stale"
            r["note"] = "bridge.NATIVE_TOWERS forced on: stage-2a tower code, predates the 2026-10-17 trace fixes"
        rows += st
    rows += step_rows(gd, "idle", "park", p.idle_round, engine, lambda e: idle_state(gd, e, p.idle_round), p,
                      submit=_submit_boost)
    return rows


# ------------------------------------------------------------------------------------------------------------------
# the whole training set
# ------------------------------------------------------------------------------------------------------------------

def run_training(gd: Any, engines: tuple[str, ...] = ENGINES, maps: tuple[str, ...] = MAPS,
                 rounds: tuple[int, ...] = ROUNDS, rush_rounds: tuple[int, ...] = RUSH_ROUNDS,
                 rush_maps: tuple[str, ...] | None = None, p: Params | None = None,
                 kinds: tuple[str, ...] = ("meta", "rush", "fields"), cache_dir: Path = S.DEFAULT_CACHE,
                 log: Callable[[str], None] = print) -> dict[str, Any]:
    p = p or Params()
    rush_maps = maps if rush_maps is None else rush_maps
    rows: list[dict[str, Any]] = []
    t_all = time.perf_counter()
    for mp in maps:
        want = (tuple(rounds) if "meta" in kinds else ()) + \
               (tuple(rush_rounds) if "rush" in kinds and mp in rush_maps else ())
        if not want:
            continue
        snaps = S.ensure(gd, mp, want, cache_dir=cache_dir, log=log)
        if "meta" in kinds:
            for rnd in rounds:
                snap = snaps[rnd]
                if not snap.reached:
                    rows.append(_row("meta_vs_meta", mp, rnd, "-", "unreached", meta=snap.meta))
                    continue
                for e in engines:
                    t0 = time.perf_counter()
                    rows += meta_rows(gd, snap, e, p)
                    log(f"  meta {mp} r{rnd} {e}: {time.perf_counter() - t0:.1f}s")
        if "rush" in kinds and mp in rush_maps:
            for rnd in rush_rounds:
                snap = snaps[rnd]
                if not snap.reached:
                    rows.append(_row("rush", mp, rnd, "-", "unreached", meta=snap.meta))
                    continue
                for e in engines:
                    t0 = time.perf_counter()
                    rows += rush_rows(gd, snap, e, p)
                    log(f"  rush {mp} r{rnd} {e}: {time.perf_counter() - t0:.1f}s")
    if "fields" in kinds:
        for e in engines:
            t0 = time.perf_counter()
            rows += field_rows(gd, e, p, cache_dir)
            log(f"  dense/zoo/idle {e}: {time.perf_counter() - t0:.1f}s")
    return {"env": engine_status(), "params": dataclasses.asdict(p), "engines": list(engines), "maps": list(maps),
            "rounds": list(rounds), "rush_rounds": list(rush_rounds), "wall_s": time.perf_counter() - t_all,
            "rows": rows}


# ------------------------------------------------------------------------------------------------------------------
# C++ wall-clock breakdown (the extension exposes no per-phase timers)
# ------------------------------------------------------------------------------------------------------------------

def cxx_breakdown(gd: Any, which: str, p: Params, reps: int = 20) -> dict[str, Any]:
    """Import / step / export / clone / digest times of the full-tick engine on the ``idle`` or ``zoo`` field
    (``zoo_stale``: the zoo with ``bridge.NATIVE_TOWERS`` forced on)."""
    from bloonsim.fast import available, bridge
    from bloonsim.match.match import Match
    from bloonsim.match.snapshot import state_digest

    if not available():
        return {"field": which, "supported": False, "reason": "bloonsim._cfull not built"}
    old = bridge.NATIVE_TOWERS
    if which == "zoo_stale":
        bridge.NATIVE_TOWERS = True
    try:
        def make() -> Any:
            if which == "idle":
                return idle_state(gd, "cpp_full", p.idle_round)
            return zoo_state(gd, "cpp_full", p)

        ms = make()
        reason = bridge.check_supported(ms, gd)
        out: dict[str, Any] = {"field": which, "ticks": p.ticks, "reason": reason, "supported": reason is None}
        if reason is not None:
            return out
        bridge.to_sim(ms, gd, check=False)  # warm-up: the static tables are compiled once per GameData
        t0 = time.perf_counter()
        for _ in range(reps):
            bridge.to_sim(ms, gd, check=False)
        out["import_ms"] = (time.perf_counter() - t0) / reps * 1e3
        t0 = time.perf_counter()
        for _ in range(reps):
            bridge.check_supported(ms, gd)
        out["check_supported_ms"] = (time.perf_counter() - t0) / reps * 1e3
        sim = bridge.to_sim(ms, gd, check=False)
        if which == "idle":
            from bloonsim.match.actions import ActivatePower, StampedAction

            for pl in (0, 1):
                sa = StampedAction(tick=sim.tick, player=pl, seq=sim.action_seq, action=ActivatePower(BOOST))
                sim.submit(*bridge.pending_pack(sa, gd))
                sim.action_seq = sa.seq + 1
        t0 = time.perf_counter()
        ran, code = sim.step(p.ticks)
        dt = time.perf_counter() - t0
        out.update(step_ticks=ran, step_code=code, step_us_tick=1e6 * dt / max(ran, 1),
                   step_tps=ran / max(dt, 1e-12))
        t0 = time.perf_counter()
        for _ in range(200):
            sim.clone()
        out["sim_clone_ms"] = (time.perf_counter() - t0) / 200 * 1e3
        t0 = time.perf_counter()
        bridge.export_into(sim, ms)
        out["export_ms"] = (time.perf_counter() - t0) * 1e3
        sim.clear_log()
        t0 = time.perf_counter()
        for _ in range(5):
            state_digest(ms)
        out["digest_ms"] = (time.perf_counter() - t0) / 5 * 1e3
        out["bloons_after"] = S.field_counts(ms)["bloons"]
        for every in (None, 60):
            m = Match.from_state(make(), gd, digest_every=every)
            k0 = m.tick
            t0 = time.perf_counter()
            m.step(p.ticks)
            dt = time.perf_counter() - t0
            out[f"match_cpp_full_tps_digest_{every or 'off'}"] = (m.tick - k0) / max(dt, 1e-12)
        return out
    finally:
        bridge.NATIVE_TOWERS = old
