"""Fork executor measurements (decision/forkpool.py; DESIGN.md "Fork executor and budgets").

    python tools/bench_forkpool.py boards [workers,...]   # forks per 0.1 s and per think, transfer cost
    python tools/bench_forkpool.py match  [workers] [max_round] [map]   # SearchPlayer vs meta, pool off vs on

``boards``: meta-vs-meta boards at rounds 13 and 22 on park and offside (attacker player 0, defender player 1).
Per board and worker count (0 = in-process): a saturating batch of no-reaction kill forks (forks per 0.1 s at full
load), a kill think (``find_kill``, 24 forks / 60000 ticks, the player's budget) and a threat think
(``find_vulnerabilities``, 24 forks / 60000 ticks) with their wall time, and the base transfer (pickle size and
time in the parent, unpickle + strict Rollout in a worker). Results must be identical across worker counts (checked).

``match``: the same SearchPlayer (default preset) vs meta match to ``max_round`` with ``fork_workers=0`` and with
``fork_workers=N``: think latency as the player sees it (``ThinkRecord.wall_s``), and the decisions compared (orders,
kill and vulnerability traces, think outcomes).
"""

from __future__ import annotations

import json
import os
import statistics
import sys
import time
from typing import Any

OUT = os.path.join("docs", "decision", "results")


def boards(gd: Any, map_name: str, rounds: tuple[int, ...] = (13, 22)) -> dict[int, Any]:
    from bloonsim.decision.arena import loadout_towers, make_player
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players
    from bloonsim.match.snapshot import clone_state

    ps = [make_player("meta", gd), make_player("meta", gd)]
    cfg = MatchConfig(map_name=map_name, seed=1, core="cpp_full",
                      loadouts=(Loadout(loadout_towers(ps[0])), Loadout(loadout_towers(ps[1]))))
    m = Match.new(cfg, gd)
    slots = tuple(PlayerSlot(player=p, decision_period_ticks=6) for p in ps)
    start_players(m, slots)
    snaps: dict[int, Any] = {}
    while m.result is None and len(snaps) < len(rounds):
        drive(m, slots, 60)
        for r in rounds:
            if r not in snaps and m.state.round.current >= r:
                snaps[r] = clone_state(m.state, drop_events=True)
    return snaps


def _strip(d: Any) -> Any:
    if isinstance(d, dict):
        return {k: _strip(v) for k, v in d.items() if k not in ("wall_s",)}
    if isinstance(d, list):
        return [_strip(x) for x in d]
    return d


def bench_board(gd: Any, ms: Any, ex: Any, *, batch: int) -> dict[str, Any]:
    from bloonsim.decision import forkpool
    from bloonsim.decision.killfinder import KillBudget, KillFinder, find_kill
    from bloonsim.decision.reactions import ReactionConfig, ReactionPolicy
    from bloonsim.decision.rushes import lattice_for_state
    from bloonsim.decision.vulnfinder import VulnBudget, find_vulnerabilities, opponent_plans

    out: dict[str, Any] = {}
    cash = max(2000.0, float(ms.players[0].cash))
    lat = lattice_for_state(ms, 0, gd, cash=cash, spacing_options="allout,spaced:2", horizon_s=2.0, max_pairs=8)
    plans = lat.plans(256)
    # 1. saturating batch: `batch` no-reaction forks at once
    kf = KillFinder(ms, 1, gd, sim_s=30.0, executor=ex)
    jobs = [kf.kill_job(p) for p in plans[:batch]]
    t0 = time.perf_counter()
    s = kf.session()
    recs = s.results(jobs) if hasattr(s, "results") else [s.result(j) for j in jobs]
    wall = time.perf_counter() - t0
    kf.close()
    ticks = sum(r.ticks for r in recs)
    out["batch"] = {"forks": len(recs), "wall_s": round(wall, 3), "forks_per_100ms": round(len(recs) / wall * 0.1, 2),
                    "ticks": ticks, "mean_fork_ticks": round(ticks / max(1, len(recs))),
                    "verdicts": [r.verdict for r in recs]}
    # 2. a kill think as the player runs it
    bud = KillBudget(max_forks=24, max_ticks=60000, refine_forks=6)
    t0 = time.perf_counter()
    res = find_kill(ms, 1, plans, bud, gd=gd, sim_s=30.0, expand=lat.siblings, executor=ex, escalate=2.0,
                    attacker_cash=cash)
    out["kill_think"] = {"wall_s": round(time.perf_counter() - t0, 3), "forks": res.forks, "ticks": res.ticks,
                         "verdict": res.verdict, "best": res.best.plan.key if res.best else None,
                         "escalated": sum(1 for v in res.evaluated if v.escalated),
                         "forks_per_100ms": round(res.forks / max(1e-9, time.perf_counter() - t0) * 0.1, 2)}
    out["_kill"] = _strip(res.as_dict())
    # 3. a threat think as the player runs it (defender = player 1's board, opponent = player 0)
    me = 1
    pol = ReactionPolicy(gd, me, ReactionConfig())
    opp_cash = max(2000.0, float(ms.players[0].cash))
    vplans = opponent_plans(ms, me, gd, cash=opp_cash, max_plans=12)
    tol = int(int(ms.players[me].lives) * 0.10)
    t0 = time.perf_counter()
    rep = find_vulnerabilities(ms, me, vplans, pol, VulnBudget(max_forks=24, max_ticks=60000), gd=gd,
                               opp_cash=opp_cash, tolerance=tol, sim_s=15.0, executor=ex, escalate=2.0)
    w = time.perf_counter() - t0
    out["threat_think"] = {"wall_s": round(w, 3), "forks": rep.forks, "ticks": rep.ticks, "safe": rep.safe,
                           "armed": rep.armed_key, "forks_per_100ms": round(rep.forks / max(1e-9, w) * 0.1, 2),
                           "escalated": sum(1 for t in rep.trace if t.get("escalated"))}
    out["_vuln"] = _strip(rep.as_dict()) | {"trace": _strip(rep.trace)}
    # 4. transfer cost of the base
    blob_t0 = time.perf_counter()
    blob = forkpool.forker_spec(kf)
    pk = time.perf_counter() - blob_t0
    t0 = time.perf_counter()
    forkpool.forker_from_spec(blob, gd)
    up = time.perf_counter() - t0
    out["transfer"] = {"bytes": len(blob), "pickle_ms": round(pk * 1000, 2), "unpickle_rollout_ms": round(up * 1000, 2)}
    return out


def cmd_boards(argv: list[str]) -> None:
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision.forkpool import ForkPool, InProcessExecutor

    workers = [int(x) for x in (argv[0].split(",") if argv else ["0", "1", "4", "8", "16"])]
    gd = load_game_data()
    bds = {m: boards(gd, m) for m in ("park", "offside")}
    table: dict[str, Any] = {}
    ref: dict[str, Any] = {}
    for n in workers:
        t0 = time.perf_counter()
        ex = InProcessExecutor() if n == 0 else ForkPool(gd, n)
        start = time.perf_counter() - t0
        try:
            for m, snaps in bds.items():
                for r, ms in snaps.items():
                    key = f"{m} r{r}"
                    res = bench_board(gd, ms, ex, batch=48)
                    det = (res.pop("_kill"), res.pop("_vuln"), res["batch"]["verdicts"])
                    if key in ref:
                        res["identical_to_first"] = det == ref[key]
                    else:
                        ref[key] = det
                    res["batch"].pop("verdicts")
                    table.setdefault(key, {})[str(n)] = res
                    print(n, key, json.dumps(res), flush=True)
            if n:
                table.setdefault("_pool", {})[str(n)] = {"start_s": round(start, 2), **ex.stats.as_dict()}
        finally:
            ex.close()
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "forkpool_boards.json"), "w", encoding="utf-8") as f:
        json.dump(table, f, indent=1)


def play(gd: Any, workers: int, max_round: int, map_name: str) -> Any:
    from bloonsim.decision.arena import loadout_towers, make_player
    from bloonsim.decision.config import preset
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players

    me = SearchPlayer(preset(f"default,fork_workers={workers}"), gd=gd)
    opp = make_player("meta", gd)
    cfg = MatchConfig(map_name=map_name, seed=1, max_round=max_round, core="cpp_full",
                      loadouts=(Loadout(loadout_towers(me)), Loadout(loadout_towers(opp))))
    m = Match.new(cfg, gd)
    me.bind_match(m, 0)
    slots = (PlayerSlot(me, 6), PlayerSlot(opp, 6))
    start_players(m, slots)  # type: ignore[arg-type]
    t0 = time.perf_counter()
    while m.result is None:
        drive(m, slots, 600)  # type: ignore[arg-type]
    return me, m, time.perf_counter() - t0


def _lat(xs: list[float]) -> dict[str, Any]:
    if not xs:
        return {}
    s = sorted(xs)
    return {"n": len(s), "mean_s": round(statistics.mean(s), 3), "p50_s": round(s[len(s) // 2], 3),
            "p95_s": round(s[int(len(s) * 0.95)], 3), "max_s": round(s[-1], 3)}


def cmd_match(argv: list[str]) -> None:
    from bloonsim.data.gamedata import load_game_data

    n = int(argv[0]) if argv else 15
    max_round = int(argv[1]) if len(argv) > 1 else 20
    map_name = argv[2] if len(argv) > 2 else "park"
    gd = load_game_data()
    runs = {}
    for w in (0, n):
        p, m, wall = play(gd, w, max_round, map_name)
        runs[w] = (p, m, wall)
        print(f"workers {w}: result {m.result} wall {wall:.1f} s", flush=True)
    out: dict[str, Any] = {"map": map_name, "max_round": max_round, "workers": n}
    for w, (p, m, wall) in runs.items():
        th = p.thinks
        out[str(w)] = {"result": str(m.result), "match_wall_s": round(wall, 1),
                       "kill": _lat([t.wall_s for t in th if t.kind == "kill"]),
                       "threat": _lat([t.wall_s for t in th if t.kind == "threat"]),
                       "forks": sum(t.forks for t in th), "ticks": sum(t.ticks for t in th),
                       "orders": len(p.orders), "kill_trace": len(p.kill_trace), "vuln_trace": len(p.vuln_trace),
                       "escalated": sum(1 for r in p.kill_trace if r.get("escalated"))
                       + sum(1 for r in p.vuln_trace if r.get("escalated"))}
    a, b = runs[0][0], runs[n][0]
    out["identical"] = {
        "orders": a.orders == b.orders,
        "kill_trace": [_strip(x) for x in a.kill_trace] == [_strip(x) for x in b.kill_trace],
        "vuln_trace": [_strip(x) for x in a.vuln_trace] == [_strip(x) for x in b.vuln_trace],
        "thinks": [(t.kind, t.tick, t.forks, t.ticks, t.outcome) for t in a.thinks]
        == [(t.kind, t.tick, t.forks, t.ticks, t.outcome) for t in b.thinks],
        "result": str(runs[0][1].result) == str(runs[n][1].result),
        "final_tick": runs[0][1].state.tick == runs[n][1].state.tick}
    if not out["identical"]["orders"]:
        diff = next((i for i, (x, y) in enumerate(zip(a.orders, b.orders)) if x != y), min(len(a.orders), len(b.orders)))
        out["first_order_diff"] = {"index": diff, "off": a.orders[diff:diff + 3], "on": b.orders[diff:diff + 3]}
    print(json.dumps(out, indent=1))
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, f"forkpool_match_{map_name}_r{max_round}.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1)


def main() -> None:
    a = sys.argv[1:]
    if not a or a[0] not in ("boards", "match"):
        sys.exit(__doc__)
    {"boards": cmd_boards, "match": cmd_match}[a[0]](a[1:])


if __name__ == "__main__":
    main()
