"""Where one batch-fork job's time goes, in process (docs/simulator/C10_PLAN_2026-10-21.md §1.4 / Appendix B).  [perf]

The in-process equivalent of ``tools/batch_forks.py bench --n 16 --workers 1`` at a few rounds: per round R, meta-vs-
meta matches on Park are recorded (``record_streams``), ``--n`` positions at round R are sampled (both sides) and
replayed, then ``run_forks(..., workers=0)`` labels them with the default kill and vulnerability specs
(``KillSpec(levels=("cash",), max_plans=8, sets=("none", "joint", "single"), sets_when="kill")`` + ``VulnSpec(same)``)
under exclusive timers (a stack: a child's time is subtracted from its parent) around the native ``Rollout.step``,
``Rollout.clone``, the ``Rollout.state`` export, ``bridge.export_into``, the fork loops, the reaction policy, the kill-
side helpers and the unit set-up. Prints per round: ms per fork (wall and thread CPU), each bucket's share, the state
exports per fork (by fork kind), native step calls per fork, ticks per call, native ticks/s, and ``os.getloadavg()``.

``--head`` [c10-forks C10-7] chooses how the vulnerability fork reads the head wave of the defender's send queue:
``native`` (``Rollout.queue_head``, the default), ``export`` (the same tuple read from the exported state: one export
per read, as before C10-7), ``ab`` (alternate export / native ``--reps`` times per round under the same load and
compare the records field by field outside the volatile fields). On a tree without ``Rollout.queue_head`` (the branch
base) the mode is ``base`` whatever is asked.

``--shadow`` [c10-forks C10-1b]: ``run_forks(shadow=)`` off (default), on, or ``both`` (each repetition runs off then
on: same load; the records are compared field by field). With the shadow on it also prints the forks that asked for
a shadow, the valid ones (%), the fallbacks by reason (``PoolStats.shadow_fallbacks``) and the ticks run shadowed.
Every mode runs once per ``--reps`` repetition, alternating.

Usage (from the worktree root, through tools/venv_run.py; plain build; seconds-long):
  tools/prof_forks.py [--rounds 13,26] [--n 8] [--head native|export|ab] [--shadow off|on|both] [--reps 1]
                      [--cprofile] [--json out.json]
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

T: collections.defaultdict = collections.defaultdict(float)  # exclusive seconds per bucket
C: collections.Counter = collections.Counter()
STACK: list[str] = []

#: buckets that run inside a fork (the "inside forks" sum); the unit set-up / records buckets are outside
INSIDE = ("native_step", "clone", "state_export(r.state)", "bridge.export_into", "bridge.template_from_spec",
          "poll_results", "policy.decide", "policy.fork_copy", "queue_head", "kill:sell_buy_actions",
          "kill:placement_candidates", "kill:_upgrades_dearest_first", "kill:_cheapest_upgrade",
          "kill_fork_python", "vuln_fork_python")


def _args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rounds", default="13,26")
    ap.add_argument("--n", type=int, default=8, help="positions per round")
    ap.add_argument("--map", default="park")
    ap.add_argument("--head", default="native", choices=("native", "export", "ab"))
    ap.add_argument("--shadow", default="off", choices=("off", "on", "both"),
                    help="[C10-1b] run_forks(shadow=): off, on, or both (alternated, records compared)")
    ap.add_argument("--reps", type=int, default=1, help="run_forks repetitions per round (and per mode with ab)")
    ap.add_argument("--cprofile", action="store_true", help="a cProfile pass of the last round (after the timers)")
    ap.add_argument("--json", default=None)
    return ap.parse_args()


def _timed(name: str, fn):  # noqa: ANN001, ANN202
    def w(*a, **k):  # noqa: ANN002, ANN003, ANN202
        t0 = time.perf_counter()
        STACK.append(name)
        try:
            return fn(*a, **k)
        finally:
            STACK.pop()
            dt = time.perf_counter() - t0
            T[name] += dt
            C[name] += 1
            if STACK:  # make the parent exclusive
                T[STACK[-1]] -= dt
    return w


def _install(head: str) -> str:
    """Wrap the timed functions; returns the head mode in effect."""
    from bloonsim.decision import killfinder as KF
    from bloonsim.decision import reactions as RX
    from bloonsim.decision import vulnfinder as VF
    from bloonsim.fast import bridge
    from bloonsim.fast import rollout as RO
    from bloonsim.match import forks as FK

    Rollout = RO.Rollout
    _step = Rollout.step

    def step(self, n=1, *, stop=None):  # noqa: ANN001, ANN202
        t0 = time.perf_counter()
        STACK.append("native_step")
        try:
            done = _step(self, n, stop=stop)
        finally:
            STACK.pop()
        dt = time.perf_counter() - t0
        T["native_step"] += dt
        C["native_step"] += 1
        C["ticks_stepped"] += done
        if STACK:
            T[STACK[-1]] -= dt
        return done

    _export = bridge.export_into

    def export_into(*a, **k):  # noqa: ANN002, ANN003, ANN202
        kind = "vuln" if "vuln_fork_python" in STACK else "kill" if "kill_fork_python" in STACK else "other"
        C[f"exports:{kind}"] += 1
        return _export(*a, **k)

    from bloonsim.decision import forkpool as FP

    _note = getattr(FP.PoolStats, "note_shadow", None)
    if _note is not None:  # [C10-1b] valid shadowed ticks vs the discarded attempts' ticks
        def note_shadow(self, rec):  # noqa: ANN001, ANN202
            s = str(getattr(rec, "shadow", "") or "")
            if s == "on":
                C["shadow_valid_ticks"] += int(rec.shadow_ticks)
            elif s.startswith("fallback:"):
                C["shadow_wasted_ticks"] += int(rec.shadow_ticks)
            return _note(self, rec)
        FP.PoolStats.note_shadow = note_shadow

    Rollout.step = step
    Rollout.clone = _timed("clone", Rollout.clone)
    Rollout.state = property(_timed("state_export(r.state)", Rollout.state.fget))
    bridge.export_into = _timed("bridge.export_into", export_into)
    bridge.template_from_spec = _timed("bridge.template_from_spec", bridge.template_from_spec)
    Rollout.poll_results = _timed("poll_results", Rollout.poll_results)
    mode = "base"
    if hasattr(Rollout, "queue_head"):
        mode = head
        if head == "export":
            Rollout.queue_head = _EXPORT_HEAD
        Rollout.queue_head = _timed("queue_head", Rollout.queue_head)
    KF.KillFinder.run = _timed("kill_fork_python", KF.KillFinder.run)
    VF.VulnForker.run_vuln = _timed("vuln_fork_python", VF.VulnForker.run_vuln)
    RX.ReactionPolicy.decide = _timed("policy.decide", RX.ReactionPolicy.decide)
    RX.ReactionPolicy.fork_copy = _timed("policy.fork_copy", RX.ReactionPolicy.fork_copy)
    KF.sell_buy_actions = _timed("kill:sell_buy_actions", KF.sell_buy_actions)
    KF.placement_candidates = _timed("kill:placement_candidates", KF.placement_candidates)
    KF._upgrades_dearest_first = _timed("kill:_upgrades_dearest_first", KF._upgrades_dearest_first)
    KF._cheapest_upgrade = _timed("kill:_cheapest_upgrade", KF._cheapest_upgrade)
    FK._KillUnit.start = _timed("unit_start(kill: forker + lattice)", FK._KillUnit.start)
    FK._VulnUnit.start = _timed("unit_start(vuln: forker + plans + catalogue)", FK._VulnUnit.start)
    FK._KillUnit.records = _timed("unit_records", FK._KillUnit.records)
    FK._VulnUnit.records = _timed("unit_records", FK._VulnUnit.records)
    FK._KillUnit.step = _timed("unit_step", FK._KillUnit.step)
    FK._VulnUnit.step = _timed("unit_step", FK._VulnUnit.step)
    return mode


_NATIVE_HEAD = None
_EXPORT_HEAD = None


def _head_impls() -> None:
    global _NATIVE_HEAD, _EXPORT_HEAD
    from bloonsim.fast import rollout as RO

    _NATIVE_HEAD = getattr(RO.Rollout, "queue_head", None)
    if _NATIVE_HEAD is not None:
        def export_head(self, side):  # noqa: ANN001, ANN202
            return RO.queue_head_of(self.state, side, self.gd)  # one export per read (the pre-C10-7 cost)
        _EXPORT_HEAD = export_head


def _set_head(mode: str) -> None:
    """[ab] switch the head implementation under the installed timer."""
    from bloonsim.fast import rollout as RO

    RO.Rollout.queue_head = _timed("queue_head", _EXPORT_HEAD if mode == "export" else _NATIVE_HEAD)


def _prepare(gd, rounds: list[int], n: int, map_name: str) -> dict:  # noqa: ANN001
    from bloonsim.decision.positions import record_streams, replay_positions, sample_positions
    from bloonsim.match.pool import meta_jobs

    sets = {}
    for R in rounds:
        t0 = time.perf_counter()
        streams = record_streams(meta_jobs(max(1, n // 4), maps=(map_name,), max_round=R + 1, seed=1), workers=1,
                                 gd=gd)
        pos = sample_positions(streams, buckets=(R,), per_bucket=2, sides=(0, 1), seed=1, workers=0, gd=gd)[:n]
        pairs = list(replay_positions(pos, streams, workers=0, gd=gd))
        sets[R] = (pos, pairs)
        print(f"round {R}: {len(streams)} matches, {len(pos)} positions, prepared in {time.perf_counter() - t0:.1f} s",
              flush=True)
    return sets


def _specs() -> list:
    from bloonsim.match.forks import KillSpec, VulnSpec

    return [KillSpec(levels=("cash",), max_plans=8, sets=("none", "joint", "single"), sets_when="kill"),
            VulnSpec(levels=("cash",), max_plans=8, sets=("none", "joint", "single"))]


def _run(gd, pos, pairs, shadow: bool | None = False) -> tuple:  # noqa: ANN001
    """One timed run_forks: (stats, wall s, thread CPU s, records outside the volatile fields, load, timers,
    counters). ``shadow`` None: the branch base's ``run_forks`` (no such argument)."""
    from bloonsim.decision.declog import MemorySink
    from bloonsim.match.forks import run_forks

    T.clear()
    C.clear()
    sink = MemorySink(volatile=False)
    load = os.getloadavg()
    kw = {} if shadow is None else {"shadow": bool(shadow)}
    c0 = time.thread_time()
    t0 = time.perf_counter()
    st = run_forks(pos, _specs(), workers=0, gd=gd, states=pairs, sink=sink, **kw)
    wall = time.perf_counter() - t0
    cpu = time.thread_time() - c0
    recs = [r for r in sink.records if r.get("type") not in ("header", "summary")]
    return st, wall, cpu, recs, load, dict(T), collections.Counter(C)


def _report(R: int, mode: str, st, wall: float, cpu: float, load, t: dict, c: collections.Counter) -> dict:  # noqa: ANN001
    nf = max(1, st.forks)
    inside = sum(v for k, v in t.items() if k in INSIDE)
    exports = {k.split(":", 1)[1]: v for k, v in c.items() if k.startswith("exports:")}
    n_exp = sum(exports.values())
    tps = c["ticks_stepped"] / max(1e-9, t.get("native_step", 0.0))
    print(f"\n== round {R} [{mode}] load {tuple(round(x, 2) for x in load)}: {st.forks} forks, {st.ticks} ticks "
          f"({st.ticks / nf:.0f} per fork), wall {wall:.2f} s = {1e3 * wall / nf:.2f} ms per fork, thread CPU "
          f"{1e3 * cpu / nf:.2f} ms per fork, inside forks {1e3 * inside / nf:.2f} ms per fork; verdicts {st.by_verdict}")
    for k, v in sorted(t.items(), key=lambda kv: -kv[1]):
        print(f"  {k:48s} {v:8.3f} s  {100 * v / wall:5.1f} %  {1e3 * v / nf:7.3f} ms/fork  calls {c[k]}")
    print(f"  {'state exports per fork (total; by fork kind)':48s} {n_exp / nf:8.2f}  ({n_exp}; "
          + ", ".join(f"{k} {v}" for k, v in sorted(exports.items())) + ")")
    print(f"  {'native step calls per fork; ticks per call':48s} {c['native_step'] / nf:8.1f}; "
          f"{c['ticks_stepped'] / max(1, c['native_step']):.1f}")
    print(f"  {'native ticks/s inside forks':48s} {tps:8.0f}")
    print(f"  {'kill forks / vuln forks':48s} {c['kill_fork_python']} / {c['vuln_fork_python']}")
    pool = st.pool or {}
    fb = dict(pool.get("shadow_fallbacks") or {})
    asked = int(pool.get("shadow_forks", 0) or 0) + sum(fb.values())
    sh = {}
    if asked:
        sh = dict(asked=asked, valid=int(pool.get("shadow_forks", 0)),
                  valid_pct=round(100.0 * int(pool.get("shadow_forks", 0)) / asked, 1), fallbacks=fb,
                  shadow_ticks=int(pool.get("shadow_ticks", 0)), valid_ticks=int(c["shadow_valid_ticks"]),
                  wasted_ticks=int(c["shadow_wasted_ticks"]),
                  valid_tick_share_pct=round(100.0 * int(c["shadow_valid_ticks"]) / max(1, st.ticks), 1))
        print(f"  {'shadow: asked / valid (%), fallbacks by reason':48s} {asked} / {sh['valid']} "
              f"({sh['valid_pct']} %), {fb}")
        print(f"  {'shadow ticks: valid (share of records) / wasted':48s} {sh['valid_ticks']} "
              f"({sh['valid_tick_share_pct']} %) / {sh['wasted_ticks']} (discarded attempts)")
    return dict(round=R, head=mode, load=list(load), forks=st.forks, ticks=st.ticks, wall_s=round(wall, 4), shadow=sh,
                cpu_s=round(cpu, 4), ms_per_fork=round(1e3 * wall / nf, 3), cpu_ms_per_fork=round(1e3 * cpu / nf, 3),
                exports_per_fork=round(n_exp / nf, 3), exports=exports, verdicts=dict(st.by_verdict),
                buckets_ms_per_fork={k: round(1e3 * v / nf, 4) for k, v in t.items()},
                native_step_share=round(t.get("native_step", 0.0) / max(wall, 1e-9), 4), native_tps=round(tps))


def main() -> None:
    a = _args()
    from bloonsim.data.gamedata import load_game_data

    rounds = [int(x) for x in a.rounds.split(",") if x]
    gd = load_game_data()
    _head_impls()
    mode = _install("native" if a.head == "ab" else a.head)
    if mode == "base":
        print("Rollout.queue_head absent (branch base): the head wave is read from the exported state")
    print(f"load {os.getloadavg()} cpus {os.cpu_count()}", flush=True)
    sets = _prepare(gd, rounds, a.n, a.map)
    heads = ["export", "native"] if (a.head == "ab" and mode != "base") else [mode]
    shadows = {"off": [False], "on": [True], "both": [False, True]}[a.shadow]
    if mode == "base" and a.shadow != "off":
        print("(the branch base has no shadow wiring: --shadow ignored)")
        shadows = [False]
    combos = [(h, s) for h in heads for s in shadows]
    out = []
    for R in rounds:
        pos, pairs = sets[R]
        recs_by_mode: dict[str, list] = {}
        for _rep in range(max(1, a.reps)):  # alternating: every mode once per repetition (same load)
            for h, s in combos:
                m = f"{h}/shadow {'on' if s else 'off'}"
                if len(heads) > 1:
                    _set_head(h)
                st, wall, cpu, recs, load, t, c = _run(gd, pos, pairs, s if mode != "base" else None)
                out.append(_report(R, m, st, wall, cpu, load, t, c))
                prev = recs_by_mode.setdefault(m, recs)
                if prev != recs:
                    print(f"  !! round {R} [{m}]: records differ between repetitions")
        if len(recs_by_mode) > 1:
            names = list(recs_by_mode)
            a_ = recs_by_mode[names[0]]
            for nm in names[1:]:
                b_ = recs_by_mode[nm]
                same = a_ == b_
                ndiff = sum(1 for x, y in zip(a_, b_) if x != y) + abs(len(a_) - len(b_))
                print(f"\n  round {R}: records [{names[0]}] == [{nm}]: {same} ({len(a_)} records, {ndiff} differ)")
                out.append(dict(round=R, records_equal=same, records=len(a_), differ=ndiff, a=names[0], b=nm))
        if len(combos) > 1 or a.reps > 1:
            for m in recs_by_mode:
                rows = [o for o in out if o.get("round") == R and o.get("head") == m]
                print(f"  round {R} [{m}] best of {len(rows)}: wall {min(o['ms_per_fork'] for o in rows):.2f} "
                      f"ms per fork, thread CPU {min(o['cpu_ms_per_fork'] for o in rows):.2f} ms per fork, "
                      f"exports per fork {rows[0]['exports_per_fork']:.2f}, shadow valid "
                      f"{rows[0]['shadow'].get('valid_pct')} % fallbacks {rows[0]['shadow'].get('fallbacks')}")
    if a.cprofile:
        import cProfile
        import io
        import pstats

        R = rounds[-1]
        pos, pairs = sets[R]
        pr = cProfile.Profile()
        pr.enable()
        st, wall, *_ = _run(gd, pos, pairs, (a.shadow == "on") if mode != "base" else None)
        pr.disable()
        print(f"\n== cProfile round {R}: {st.forks} forks in {wall:.2f} s (profiled)")
        s = io.StringIO()
        pstats.Stats(pr, stream=s).sort_stats("tottime").print_stats(30)
        print(s.getvalue()[:9000])
    print(f"\nload after {os.getloadavg()}")
    if a.json:
        Path(a.json).write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
