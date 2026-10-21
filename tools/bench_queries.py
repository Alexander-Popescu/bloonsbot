"""Wall time per query kind on planted boards (decision/queries.py; DESIGN.md "Queries"; scoping doc §2.2).

The default SearchPlayer is bound to each board (the B3 boards of ``tests/decision/test_vulnfinder.py``: meta vs meta
on Park at round 10, defender player 1; and the Park round-22 board of ``test_killfinder.py``; both players' cash
raised to at least ``--cash`` so a kill lattice exists) and its think group is run as the player runs it, so every
query carries the player's own parameters: the periodic threat think (CASH_PROJECTION, LATTICE, THREAT, FIX), the
kill gate and the kill think or the kill curve (LATTICE, KILL / KILL_CURVE), the rush-event re-check and the survive
re-check against a planted event (THREAT_EVENT, SURVIVE), the checkpoint schedule (CHECKPOINT) and one tick of the
anytime loop (ANYTIME); plus two whole decisions: an ``act`` with the anytime step and an ``act`` without a think.
Per worker count (0 = in-process; N = the shared spawn pool) and kind: wall p50 / p95 over boards x ``--reps``.
RACE needs a pending counter-rush and SPOT_SCORE / LINE_EVAL are offline tools: not measured here.

Budgets, forks and verdicts do not depend on the worker count (checked: the forks per kind are compared across
worker counts). Measurement only: no evaluation, no match (docs/AGENT_RULES.md §1).

    python tools/bench_queries.py --workers 0 8 --reps 3 --out docs/decision/results/bench_queries.json
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT, ROOT / "tests" / "decision"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

PERIOD = 6
ME = 1
#: board -> the planted rush event's bloonset (the B3 rushes; a MOAB on the round-22 board)
EVENT_WAVE = {"base": "PinkGroup1", "rhs": "WhiteSpaced1", "farms": "BlackSpaced1", "park_r22": "MOABSpaced1"}
KINDS = ("LATTICE", "CASH_PROJECTION", "KILL", "KILL_CURVE", "THREAT", "THREAT_EVENT", "SURVIVE", "FIX", "CHECKPOINT",
         "ANYTIME", "act: anytime step", "act: no think")
#: the latency targets of the scoping doc §2.2 (8 workers; wall ms p50 / p95)
TARGETS = {"LATTICE": "<= 1 / 3", "CASH_PROJECTION": "<= 0.1", "KILL": "150 / 400", "THREAT": "300 / 1000",
           "THREAT_EVENT": "40 / 150", "act: anytime step": "<= 50 / 100", "act: no think": "<= 5 / 10"}


def board(gd: Any, name: str, cash: float) -> Any:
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


def bound_player(gd: Any, ms: Any, workers: int, preset_name: str) -> tuple[Any, Any, Any]:
    from bloonsim.decision.config import preset
    from bloonsim.decision.forkpool import CycleBudget, executor_for
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.match.match import Match, match_info
    from bloonsim.match.observation import build_observation
    from bloonsim.match.snapshot import clone_state

    m = Match.from_state(clone_state(ms), gd)
    p = SearchPlayer(preset(preset_name), gd=gd, fork_executor=executor_for(workers, gd))
    p.bind_match(m, ME)
    p.reset(match_info(m.state, gd, ME))
    obs = build_observation(m.state, gd, ME, m.state.config.visibility[ME], m.state.tick)
    p.model.update(obs)
    p.reactions.observe(obs)
    p._cycle = CycleBudget()
    return p, m, obs


def planted_event(gd: Any, ms: Any, obs: Any, bloonset: str, n: int = 3) -> Any:
    from bloonsim.decision.reactions import RushEvent, send_rbe
    from bloonsim.decision.vulnfinder import plain_prices

    price = plain_prices(ms, 1 - ME, gd).get(bloonset, 100.0)
    return RushEvent(tick=int(obs.tick), first_tick=int(obs.tick) - PERIOD, wave_tick=int(obs.tick) - PERIOD,
                     waves=(bloonset,) * n, cost=float(price) * n, threshold=250.0, rbe=int(send_rbe(gd, bloonset)) * n,
                     reason="rush", round=int(obs.round))


def run_board(gd: Any, name: str, ms: Any, workers: int, reps: int, preset_name: str) -> dict[str, Any]:
    """{kind: [wall ms per rep]} and the forks per kind of one board and worker count."""
    from bloonsim.decision.forkpool import CycleBudget

    p, m, obs = bound_player(gd, ms, workers, preset_name)
    event = planted_event(gd, ms, obs, EVENT_WAVE.get(name, "PinkGroup1"))
    walls: dict[str, list[float]] = {k: [] for k in KINDS}
    forks: dict[str, list[int]] = {}
    for _ in range(reps):
        start = len(p.queries)
        p._cycle = CycleBudget()
        p._kill_gate = None
        p._kill_sig = None
        p._threat_sig = None
        p._kill_hold = None
        p._kill = None
        p._counter = None
        p._kill_pending = None
        # the periodic threat think (CASH_PROJECTION, LATTICE, THREAT, FIX)
        p._vuln_think(obs)
        # the kill gate and the kill think (or the kill curve)
        cash = float(obs.me.cash or 0.0) - sum(x.cost for x in p._pending)
        belief = p._belief("kill")
        gate = p._kill_gate_check(obs, belief, cash)
        if gate.run:
            p._kill_finder_think(obs, belief, cash, gate)
        else:
            p._kill_curve_step(obs, belief, cash)
        # the rush-event re-check and the survive re-check against the planted event
        p._cycle = CycleBudget()
        p._vuln_think(obs, event)
        p._cycle = CycleBudget()
        p._vuln_think(obs, event, survive=True)
        # the checkpoint schedule and one tick of the anytime loop
        p._cycle = CycleBudget()
        p._next_cp = 0
        p._checkpoint_think(obs)
        p._cycle = CycleBudget()
        p._verdict_step(obs)
        for q in p.queries[start:]:
            walls.setdefault(q["kind"], []).append(float(q["wall_ms"]))
            forks.setdefault(q["kind"], []).append(int(q["forks"]))
        # whole decisions: with the anytime step (verdict cache on), then without any think
        p._due = []
        p._next_threat = p._next_kill = p._next_cp = 10 ** 9
        for key, cache in (("act: anytime step", p.verdicts), ("act: no think", None)):
            saved = p.verdicts
            p.verdicts = cache
            try:
                for _ in range(3):
                    p._next_think = int(obs.tick)
                    t0 = time.perf_counter()
                    p.act(obs)
                    walls[key].append((time.perf_counter() - t0) * 1000.0)
            finally:
                p.verdicts = saved
    return {"walls": {k: v for k, v in walls.items() if v}, "forks": {k: sorted(set(v)) for k, v in forks.items()},
            "orders": len(p.orders)}


def _q(xs: list[float], f: float) -> float:
    s = sorted(xs)
    return s[min(len(s) - 1, int(f * len(s)))]


def table(res: dict[str, Any]) -> str:
    workers = res["workers"]
    L = [f"| Query | " + " | ".join(f"{w} workers p50 / p95 ms (n)" for w in workers) + " | target 8 workers |",
         "|---|" + "---|" * len(workers) + "---|"]
    for kind in KINDS:
        cells = []
        for w in workers:
            xs = [x for b in res["boards"].values() for x in b[str(w)]["walls"].get(kind, [])]
            cells.append(f"{_q(xs, 0.5):.1f} / {_q(xs, 0.95):.1f} ({len(xs)})" if xs else "-")
        L.append(f"| {kind} | " + " | ".join(cells) + f" | {TARGETS.get(kind, '-')} |")
    L.append("")
    L.append("Per board (p50 ms, " + " / ".join(f"{w} workers" for w in workers) + "):")
    L.append("")
    L.append("| board | " + " | ".join(k for k in KINDS if k not in ("CASH_PROJECTION",)) + " |")
    L.append("|---|" + "---|" * (len(KINDS) - 1))
    for name, b in res["boards"].items():
        cells = []
        for kind in KINDS:
            if kind == "CASH_PROJECTION":
                continue
            vals = []
            for w in workers:
                xs = b[str(w)]["walls"].get(kind, [])
                vals.append(f"{_q(xs, 0.5):.0f}" if xs else "-")
            cells.append(" / ".join(vals))
        L.append(f"| {name} | " + " | ".join(cells) + " |")
    same = res.get("identical_forks")
    L.append("")
    L.append(f"Forks per kind identical across worker counts: {same}. Reps {res['reps']}, commit {res['commit']}, "
             f"{res['date']}, total wall {res['wall_s']} s.")
    return "\n".join(L) + "\n"


def _commit() -> str:
    import subprocess

    try:
        return subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"], capture_output=True,
                              text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "local"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--workers", type=int, nargs="+", default=[0, 8])
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--boards", default="base,rhs,farms,park_r22")
    ap.add_argument("--cash", type=float, default=2000.0, help="both players' cash is raised to at least this")
    ap.add_argument("--preset", default="anytime,checkpoint_reserve=1")
    ap.add_argument("--out", default="", help="write the JSON here (and the table next to it as .md)")
    a = ap.parse_args()
    from bloonsim.data.gamedata import load_game_data

    gd = load_game_data()
    t0 = time.perf_counter()
    names = [b for b in a.boards.split(",") if b]
    boards = {n: board(gd, n, a.cash) for n in names}
    res: dict[str, Any] = {"date": time.strftime("%Y-%m-%d"), "commit": _commit(), "workers": a.workers,
                           "reps": a.reps, "preset": a.preset, "boards": {}}
    for name, ms in boards.items():
        res["boards"][name] = {}
        for w in a.workers:
            r = run_board(gd, name, ms, w, a.reps, a.preset)
            res["boards"][name][str(w)] = r
            print(f"{name} workers={w}: " + " ".join(
                f"{k}={statistics.median(v):.0f}ms" for k, v in r["walls"].items()), flush=True)
    same = all(len({json.dumps(b[str(w)]["forks"], sort_keys=True) for w in a.workers}) == 1
               for b in res["boards"].values())
    res["identical_forks"] = same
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
