"""Per-decision Python overhead of the SearchPlayer on moving boards (branch ``act-fast``; scoping doc §2.2 / §3;
DESIGN.md "Per-decision overhead").

Each board is played as a short live match from its snapshot: the B3 boards of ``tests/decision/test_vulnfinder.py``
(meta vs meta on Park at round 10, the SearchPlayer defends as player 1 against a ``PlanSender`` playing the board's
rush, as ``tools/bench_verdicts.py boards`` does) and the Park round-22 board of ``test_killfinder.py`` (the
SearchPlayer as player 1 against a ``PlanSender`` playing one MOAB-class plan), ``--seconds`` of game time after the
rush's first spawn, with both players' cash raised to at least ``--cash`` so a kill lattice exists. Every ``act`` is
classified from the player's own records:

* ``plain``: no query ran (the decision without a think: the §2.2 target is <= 5 / 10 ms p50 / p95 at Park r22);
* ``loop``: only the anytime loop's ANYTIME query ran (preset ``anytime``; target: inside 0.1 s p50 on 8 workers);
* ``think``: a finder think ran (KILL, THREAT, FIX, ...): its *Python overhead* is the act wall minus the time inside
  the forks (in-process: ``forkpool.run_job``; pool: the parent's blocked wait ``PoolStats.wait_s``) minus the
  forkers' construction (``KillFinder.__init__``: the fork set-up, reported on its own); target <= 8 ms.

Per decision the §3 items are timed through wrappers (exclusive of nothing: the sums overlap the categories above):
belief states built (``belief.build_belief``), lattice enumerations (``rushes.Lattice.plans`` misses of the per-lattice
memo, plus ``minimal_plans`` / ``cheap_plans`` / ``siblings``), reaction catalogues built (``reactions.reaction_catalogue``),
signatures (``_kill_gate_sig``, ``_skip_threat``, ``_kill_signature``, ``_verdict_sigs``), defence candidates, and on
the pool the transfer per think decision (branch ``live-resident``): ``bases`` (full forker bases shipped,
``PoolStats.base_sends``; 0 on the recipe path), ``belief_pickles`` / ``belief_sends`` (root states pickled / shipped)
and ``recipes`` (forker recipes shipped, ``PoolStats.recipe_sends``). Measurement only: no
evaluation, no match result is read (docs/AGENT_RULES.md §1). Best of ``--reps`` (the rep with the lowest think
overhead p50) is reported per board, preset and worker count; the load average is printed before and after.

    python tools/bench_decision.py --workers 0 8 --reps 3 --out docs/decision/results/bench_decision.json
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT, ROOT / "tests" / "decision", ROOT / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

PERIOD = 6
ME = 1
BOARDS = ("base", "rhs", "farms", "park_r22")
PRESETS = ("default", "anytime")
ITEMS = ("belief", "lattice", "catalogue", "sigs", "cands", "setup", "finders")
TARGETS = {"plain": "<= 5 / 10", "think": "<= 8 (p50)", "loop": "<= 100 (p50, 8 workers)"}
#: per-decision transfer counters: row key -> PoolStats field
TRANSFER = {"bases": "base_sends", "belief_pickles": "belief_pickles", "belief_sends": "belief_sends",
            "recipes": "recipe_sends", "recipe_fallbacks": "recipe_fallbacks"}


# ------------------------------------------------------------------------------------------------------------------
# boards
# ------------------------------------------------------------------------------------------------------------------

def board_state(gd: Any, name: str, cash: float) -> Any:
    from bloonsim.match.snapshot import clone_state

    if name == "park_r22":
        import test_killfinder as tk

        ms = clone_state(tk.boards(gd, "park")[22], drop_events=True)
    else:
        import test_vulnfinder as tv

        ms = tv.board(gd, name)
    for p in ms.players:
        p.cash = max(float(p.cash), float(cash))
    return ms


def opponent_plan(gd: Any, name: str, ms: Any) -> Any:
    """The rush the planted opponent plays (the B3 rushes 4 s after the snapshot; a MOAB-class plan at r22)."""
    from bloonsim.decision.rushes import lattice_for_state

    if name != "park_r22":
        import bench_verdicts as bv

        key, cash = bv.B3[name]
        return bv._plan(gd, ms, key, cash)
    plans = lattice_for_state(ms, 1 - ME, gd, cash=max(float(ms.players[1 - ME].cash), 3000.0), max_variants=6,
                              max_pairs=2, spacing_options="delay:4").plans(64)
    moab = [p for p in plans if any(k.startswith("MOAB") for k, _ in p.composition)]
    return (moab or plans)[0]


# ------------------------------------------------------------------------------------------------------------------
# instrumentation
# ------------------------------------------------------------------------------------------------------------------

class Probe:
    """Cumulative (count, seconds) per item, reset per act; the wrappers add to the current item."""

    def __init__(self) -> None:
        self.n: dict[str, int] = {}
        self.s: dict[str, float] = {}
        self.reset()

    def reset(self) -> None:
        for k in ITEMS + ("forks",):
            self.n[k] = 0
            self.s[k] = 0.0

    def wrap(self, item: str, fn: Any, count: Any = None) -> Any:
        def w(*a: Any, **k: Any) -> Any:
            n = 1 if count is None else int(count(a))  # before the call: a memo filled by the call is not a hit
            t0 = time.perf_counter()
            try:
                return fn(*a, **k)
            finally:
                self.s[item] += time.perf_counter() - t0
                self.n[item] += n
        w.__wrapped__ = fn  # type: ignore[attr-defined]
        return w


def _lattice_miss(args: tuple) -> int:
    """``Lattice.plans`` counts as an enumeration only on a miss of its per-lattice memo."""
    lat = args[0]
    try:
        max_plans = args[1] if len(args) > 1 else 256
        return 0 if any(k[0] == int(max_plans) for k in lat._plans_memo) else 1
    except Exception:  # noqa: BLE001
        return 1


def instrument(probe: Probe) -> list[tuple[Any, str, Any]]:
    """Install the wrappers; returns what to restore."""
    from bloonsim.analysis import _core
    from bloonsim.decision import belief, forkpool, killfinder, player, reactions, rushes, vulnfinder

    saved: list[tuple[Any, str, Any]] = []

    def patch(mod: Any, name: str, item: str, count: Any = None) -> None:
        orig = getattr(mod, name)
        saved.append((mod, name, orig))
        setattr(mod, name, probe.wrap(item, orig, count))

    patch(belief, "build_belief", "belief")
    patch(rushes.Lattice, "plans", "lattice", _lattice_miss)
    patch(rushes.Lattice, "minimal_plans", "lattice", lambda a: 0)
    patch(rushes.Lattice, "cheap_plans", "lattice", lambda a: 0)
    patch(rushes.Lattice, "siblings", "lattice", lambda a: 0)
    patch(rushes.Lattice, "__init__", "lattice", lambda a: 0)
    patch(reactions, "reaction_catalogue", "catalogue")
    patch(vulnfinder, "reaction_catalogue", "catalogue")
    for name in ("_kill_gate_sig", "_skip_threat", "_kill_signature", "_verdict_sigs"):
        patch(player.SearchPlayer, name, "sigs")
    patch(player.SearchPlayer, "_defence_candidates", "cands")
    patch(killfinder.KillFinder, "__init__", "setup")
    patch(killfinder, "find_kill", "finders")
    patch(vulnfinder, "find_vulnerabilities", "finders")
    patch(vulnfinder, "fix_with_reactions", "finders")
    patch(forkpool, "run_job", "forks")
    _ = _core
    return saved


def restore(saved: list[tuple[Any, str, Any]]) -> None:
    for mod, name, orig in reversed(saved):
        setattr(mod, name, orig)


# ------------------------------------------------------------------------------------------------------------------
# one run
# ------------------------------------------------------------------------------------------------------------------

def run_board(gd: Any, name: str, ms: Any, plan: Any, preset_name: str, workers: int, seconds: float,
              dump: bool = False) -> dict[str, Any]:
    from bloonsim.decision import reactions, rushes
    from bloonsim.decision.config import preset
    from bloonsim.decision.forkpool import executor_for, resolve_executor
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.decision.vulnfinder import PlanSender
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players
    from bloonsim.match.snapshot import clone_state

    rushes.clear_caches()  # per-run counters (the exact caches refill in the first decisions, as in a match)
    reactions.clear_catalogue_cache()
    probe = Probe()
    m = Match.from_state(clone_state(ms), gd)
    ex = executor_for(workers, gd)
    p = SearchPlayer(preset(preset_name), gd=gd, fork_executor=ex)
    p.bind_match(m, ME)
    pool = resolve_executor(ex)
    stats = getattr(pool, "stats", None)
    rows: list[dict[str, Any]] = []
    orig_act = SearchPlayer.act

    def act(self: Any, obs: Any) -> Any:
        probe.reset()
        nq, nt = len(self.queries), len(self.thinks)
        wait0 = float(getattr(stats, "wait_s", 0.0) or 0.0)
        tr0 = {k: int(getattr(stats, f, 0) or 0) for k, f in TRANSFER.items()}
        t0 = time.perf_counter()
        out = orig_act(self, obs)
        wall = time.perf_counter() - t0
        kinds = [q["kind"] for q in self.queries[nq:]]
        thought = len(self.thinks) > nt or bool(set(kinds) - {"LATTICE", "CASH_PROJECTION", "ANYTIME"})
        cls = "think" if thought else "loop" if "ANYTIME" in kinds else "plain"
        inside = probe.s["forks"] if not workers else float(getattr(stats, "wait_s", 0.0) or 0.0) - wait0
        row = {"tick": int(obs.tick), "cls": cls, "wall": wall, "inside": inside, "n_thinks": len(self.thinks) - nt,
               "overhead": wall - inside - probe.s["setup"],
               # the finders' own Python: their wall minus the forks and the forkers' construction inside them
               "finder_py": max(0.0, probe.s["finders"] - inside - probe.s["setup"]),
               **{k: int(getattr(stats, f, 0) or 0) - tr0[k] for k, f in TRANSFER.items()},
               **{f"{k}_n": probe.n[k] for k in ITEMS}, **{f"{k}_s": probe.s[k] for k in ITEMS}}
        rows.append(row)
        if dump and cls != "plain":
            print(f"    t{obs.tick} {cls} wall {1000 * wall:.1f} inside {1000 * inside:.1f} overhead "
                  f"{1000 * row['overhead']:.1f} ms; queries {kinds}; thinks {[t.kind for t in self.thinks[nt:]]}; "
                  + "; ".join(f"{k} {probe.n[k]}/{1000 * probe.s[k]:.2f}ms" for k in ITEMS), flush=True)
        return out

    saved = instrument(probe)
    SearchPlayer.act = act  # type: ignore[method-assign]
    slots = (PlayerSlot(player=PlanSender(plan), decision_period_ticks=1),
             PlayerSlot(player=p, decision_period_ticks=PERIOD))
    t0 = time.perf_counter()
    try:
        start_players(m, slots)
        end = int(plan.first_spawn_tick) + int(seconds * 60)
        while m.result is None and m.state.tick < end:
            drive(m, slots, 60)
    finally:
        SearchPlayer.act = orig_act  # type: ignore[method-assign]
        restore(saved)
    by_kind: dict[str, int] = {}
    for t in p.thinks:
        by_kind[t.kind] = by_kind.get(t.kind, 0) + 1
    return {"rows": rows, "wall_s": round(time.perf_counter() - t0, 1), "orders": len(p.orders),
            "errors": [o for o in p.orders if "error" in o][:3], "thinks_by_kind": by_kind,
            "kill_gate": {k: v for k, v in p.kill_gate_stats.items() if k in ("due", "ran", "skipped", "found")},
            "lattice_stats": dict(rushes.LATTICE_STATS), "catalogue_stats": dict(reactions.CATALOGUE_STATS),
            "pool": stats.as_dict() if stats is not None else None}


# ------------------------------------------------------------------------------------------------------------------
# summaries
# ------------------------------------------------------------------------------------------------------------------

def _q(xs: list[float], f: float) -> float:
    if not xs:
        return float("nan")
    s = sorted(xs)
    return s[min(len(s) - 1, int(f * len(s)))]


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {"n": len(rows)}
    for cls in ("plain", "loop", "think"):
        xs = [r for r in rows if r["cls"] == cls]
        key = "overhead" if cls == "think" else "wall"
        ms = [1000.0 * r[key] for r in xs]
        out[cls] = {"n": len(xs), "p50": round(_q(ms, 0.5), 2), "p95": round(_q(ms, 0.95), 2),
                    "wall_p50": round(_q([1000.0 * r["wall"] for r in xs], 0.5), 1)}
        if xs:  # per-item medians over the class's decisions (the first think's one-off table builds stay out)
            out[cls]["items"] = {k: {"n": round(statistics.mean(r[f"{k}_n"] for r in xs), 2),
                                     "ms": round(1000.0 * statistics.median(r[f"{k}_s"] for r in xs), 2)}
                                 for k in ITEMS}
            out[cls]["finder_py"] = round(1000.0 * statistics.median(r["finder_py"] for r in xs), 2)
            for k in TRANSFER:  # per decision of the class, mean (the transfer of the pool; 0 in-process)
                out[cls][k] = round(statistics.mean(r[k] for r in xs), 2)
            out[cls]["belief_pickles_max"] = max(r["belief_pickles"] for r in xs)
            nth = sum(r["n_thinks"] for r in xs)
            out[cls]["thinks"] = nth  # ThinkRecords (a think decision may run two thinks)
            out[cls]["belief_pickles_per_think"] = round(sum(r["belief_pickles"] for r in xs) / nth, 2) if nth else 0
    return out


def best_rep(reps: list[dict[str, Any]]) -> dict[str, Any]:
    def key(r: dict[str, Any]) -> tuple:
        s = r["summary"]
        t = s["think"]["p50"] if s["think"]["n"] else float("inf")
        return (t, s["plain"]["p50"])
    return min(reps, key=key)


def table(res: dict[str, Any]) -> str:
    L = ["| board | preset | workers | decisions | plain p50 / p95 ms | anytime step p50 / p95 ms | "
         "think overhead p50 / p95 ms (n) | finders' Python ms | belief n / ms | lattice n / ms | catalogue n / ms | "
         "sigs ms | cands ms | set-up ms | bases per think | belief pickles / sends per think decision | "
         "recipes per think decision |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for b, by_preset in res["boards"].items():
        for pr, by_w in by_preset.items():
            for w, rep in by_w.items():
                s = rep["summary"]
                th = s["think"]
                it = th.get("items") or {k: {"n": 0, "ms": 0.0} for k in ITEMS}
                L.append(f"| {b} | {pr} | {w} | {s['n']} | {s['plain']['p50']} / {s['plain']['p95']} | "
                         + (f"{s['loop']['p50']} / {s['loop']['p95']}" if s["loop"]["n"] else "-")
                         + f" | {th['p50']} / {th['p95']} ({th['n']}) | {th.get('finder_py', 0)} | "
                         f"{it['belief']['n']} / {it['belief']['ms']} | "
                         f"{it['lattice']['n']} / {it['lattice']['ms']} | {it['catalogue']['n']} / "
                         f"{it['catalogue']['ms']} | {it['sigs']['ms']} | {it['cands']['ms']} | {it['setup']['ms']} | "
                         f"{th.get('bases', 0)} | {th.get('belief_pickles', 0)} / {th.get('belief_sends', 0)} | "
                         f"{th.get('recipes', 0)} |")
    L.append("")
    L.append(f"Targets: plain {TARGETS['plain']}, think {TARGETS['think']}, anytime step {TARGETS['loop']}. "
             f"Best of {res['reps']} reps, {res['seconds']} s of game per run, commit {res['commit']}, {res['date']}, "
             f"load average {res['load_before']} -> {res['load_after']}, total wall {res['wall_s']} s.")
    return "\n".join(L) + "\n"


def _commit() -> str:
    import subprocess

    try:
        return subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"], capture_output=True,
                              text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "local"


def _load() -> str:
    try:
        return "%.1f / %.1f" % os.getloadavg()[:2]
    except (OSError, AttributeError):
        return "-"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--workers", type=int, nargs="+", default=[0, 8])
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--boards", default=",".join(BOARDS))
    ap.add_argument("--presets", default=",".join(PRESETS))
    ap.add_argument("--seconds", type=float, default=12.0, help="game seconds after the rush's first spawn")
    ap.add_argument("--cash", type=float, default=2000.0, help="both players' cash is raised to at least this")
    ap.add_argument("--out", default="", help="write the JSON here (and the table next to it as .md)")
    ap.add_argument("--dump", action="store_true", help="print every think / loop decision's row as it happens")
    a = ap.parse_args()
    from bloonsim.data.gamedata import load_game_data

    gd = load_game_data()
    load0 = _load()
    t0 = time.perf_counter()
    res: dict[str, Any] = {"date": time.strftime("%Y-%m-%d"), "commit": _commit(), "workers": a.workers,
                           "reps": a.reps, "seconds": a.seconds, "cash": a.cash, "load_before": load0, "boards": {}}
    for name in [b for b in a.boards.split(",") if b]:
        ms = board_state(gd, name, a.cash)
        plan = opponent_plan(gd, name, ms)
        res["boards"][name] = {}
        for pr in [x for x in a.presets.split(",") if x]:
            res["boards"][name][pr] = {}
            for w in a.workers:
                reps = []
                for _ in range(a.reps):
                    r = run_board(gd, name, ms, plan, pr, w, a.seconds, dump=a.dump)
                    r["summary"] = summarize(r.pop("rows"))
                    reps.append(r)
                best = best_rep(reps)
                res["boards"][name][pr][str(w)] = best
                s = best["summary"]
                print(f"{name} {pr} workers={w}: n={s['n']} plain {s['plain']['p50']}/{s['plain']['p95']} ms, "
                      f"loop {s['loop']['p50']}/{s['loop']['p95']} ms, think overhead {s['think']['p50']}/"
                      f"{s['think']['p95']} ms ({s['think']['n']}), bases/think {s['think'].get('bases', 0)}, "
                      f"belief pickles/sends {s['think'].get('belief_pickles', 0)}/"
                      f"{s['think'].get('belief_sends', 0)} (max {s['think'].get('belief_pickles_max', 0)}, "
                      f"{s['think'].get('belief_pickles_per_think', 0)} per think), "
                      f"recipes {s['think'].get('recipes', 0)}, fallbacks {s['think'].get('recipe_fallbacks', 0)}, "
                      f"thinks {best['thinks_by_kind']}, gate {best['kill_gate']}, lattice {best['lattice_stats']}, "
                      f"wall {best['wall_s']} s" + (f", errors {best['errors']}" if best["errors"] else ""),
                      flush=True)
    res["load_after"] = _load()
    res["wall_s"] = round(time.perf_counter() - t0, 1)
    md = table(res)
    print("\n" + md)
    if a.out:
        out = Path(a.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(res, indent=1) + "\n")
        out.with_suffix(".md").write_text(md)
        print(f"wrote {out} / {out.with_suffix('.md')}")


if __name__ == "__main__":
    main()
