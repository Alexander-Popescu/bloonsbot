"""Budget cost and effect of the robust verdicts (branch ``dec-robust``; DESIGN.md "Start offsets", "Defender model").

``boards``: one threat think (``find_vulnerabilities``, the attacker's 12-plan lattice at 1500 $, tolerance 15, 24
forks / 60 000 ticks, and an exhaustive budget) on each B3 board, start offsets ``0`` (one start tick: the rule
before) vs the default ``0,6,18,36``: forks, simulated ticks, wall, status, failing plans, plans whose verdict
changed. ``match``: ``search:default`` vs ``meta`` on Park to ``--max-round`` (seed 1) with ``--workers``, offsets
``0`` vs the default (and ``--kill-before`` for the kill side's defender model before: no placements, reaction at
the first spawn): threat thinks (forks per think, wall latency p50 / p95 / max, offset forks, outcomes), kill thinks
and every sent kill checked against the played outcome (``test_sent_kills_match_the_played_outcome``).

    python tools/bench_robust.py boards match --workers 8 --out docs/decision/results/robust_offsets.json
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "tests" / "decision"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

B3 = ("base", "rhs", "farms")
AFTER = "default"
BEFORE_OFFSETS = "default,threat_start_offsets=0"
BEFORE_KILL = "default,kill_defender_places=0,kill_defender_delay_q=-1"


def _q(xs, f):
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(len(xs) * f))], 3) if xs else None


def run_boards(gd):
    import test_vulnfinder as tv

    from bloonsim.decision.reactions import ReactionConfig, ReactionPolicy
    from bloonsim.decision.rushes import lattice_for_state
    from bloonsim.decision.vulnfinder import VulnBudget, find_vulnerabilities

    out = {}
    for kind in B3:
        ms = tv.board(gd, kind)
        plans = lattice_for_state(ms, 0, gd, cash=1500.0, max_variants=6, max_pairs=4,
                                  spacing_options="allout").plans(12)
        row = {}
        for bname, bud in (("24", VulnBudget(max_forks=24, max_ticks=60000)),
                           ("exhaustive", VulnBudget(max_forks=10 ** 6, max_ticks=None))):
            reps = {}
            for oname, offs in (("one", (0,)), ("offsets", (0, 6, 18, 36))):
                pol = ReactionPolicy(gd, 1, ReactionConfig())
                t0 = time.perf_counter()
                rep = find_vulnerabilities(ms, 1, plans, pol, bud, gd=gd, opp_cash=1500.0, tolerance=15,
                                           start_offsets=offs)
                reps[oname] = (rep, time.perf_counter() - t0)
            one, off = reps["one"][0], reps["offsets"][0]
            v1 = {v.plan.key: v.verdict for v in one.vulns}
            v2 = {v.plan.key: v.verdict for v in off.vulns}
            row[bname] = {o: {"forks": r.forks, "ticks": r.ticks, "wall_s": round(w, 2), "status": r.status,
                              "armed": r.armed_key, "failing": len(r.failing), "unjudged": len(r.unjudged),
                              "offset_forks": sum(1 for t in r.trace if t.get("offset", 0) > 0)}
                          for o, (r, w) in reps.items()}
            row[bname]["changed"] = {k: [v1.get(k), v2.get(k)] for k in sorted(set(v1) | set(v2))
                                     if v1.get(k) != v2.get(k)}
            print(f"board {kind} budget {bname}: {json.dumps(row[bname])}", flush=True)
        out[kind] = row
    return out


def run_match(gd, preset_name, max_round, workers):
    from bloonsim.decision.arena import loadout_towers, make_player
    from bloonsim.decision.config import preset
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players

    ex = None
    if workers:
        from bloonsim.decision.forkpool import shared_pool

        ex = shared_pool(int(workers), gd)
    p = SearchPlayer(preset(preset_name), gd=gd, fork_executor=ex)
    q = make_player("meta", gd)
    cfg = MatchConfig(map_name="park", seed=1, max_round=max_round, core="cpp_full",
                      loadouts=(Loadout(loadout_towers(p)), Loadout(loadout_towers(q))))
    m = Match.new(cfg, gd)
    p.bind_match(m, 0)
    thinks: list = []
    real = p._kill_finder_think

    def spy(obs, belief, cash, gate=None):
        res = real(obs, belief, cash, gate)
        thinks.append((obs.tick, res))
        return res

    p._kill_finder_think = spy
    slots = (PlayerSlot(p, 6), PlayerSlot(q, 6))
    start_players(m, slots)
    lives: list[tuple[int, int]] = []
    t0 = time.perf_counter()
    while m.result is None:
        drive(m, slots, 6)
        lives.append((m.state.tick, int(m.state.players[1].lives)))
    wall = time.perf_counter() - t0
    end = m.state.tick
    sent = []
    for o in p.orders:  # every sent kill against the play (test_sent_kills_match_the_played_outcome)
        w = o.split()
        if w[2:3] != ["kill"] or w[3] in ("expired", "issued", "dropped"):
            continue
        tick, key = int(w[0][1:]), w[3]
        th = [(t, r) for t, r in thinks if t <= tick and r.best is not None and r.best.plan.key == key]
        if not th:
            continue
        t, r = th[-1]
        v = r.best
        due = v.death_tick + (tick - t) + 600
        after = [lv for tk, lv in lives if tick <= tk <= due]
        sent.append({"order": o, "plan": key, "delay": v.reaction_delay, "defender": v.defender[:4],
                     "checked": due <= end, "min_lives_after": min(after) if after else None,
                     "killed": bool(after) and min(after) <= 0})
    thr = [t for t in p.thinks if t.kind == "threat"]
    kil = [t for t in p.thinks if t.kind == "kill"]
    r = m.result
    out = {"preset": preset_name, "workers": workers, "wall_s": round(wall, 1),
           "result": {"winner": r.winner, "reason": r.reason, "round": r.round,
                      "lives": [x.lives for x in m.state.players]},
           "threat": {"thinks": len(thr), "forks_mean": round(sum(t.forks for t in thr) / max(1, len(thr)), 2),
                      "forks_max": max((t.forks for t in thr), default=0),
                      "ticks_mean": round(sum(t.ticks for t in thr) / max(1, len(thr))),
                      "wall_mean": round(sum(t.wall_s for t in thr) / max(1, len(thr)), 3),
                      "wall_p50": _q([t.wall_s for t in thr], 0.5), "wall_p95": _q([t.wall_s for t in thr], 0.95),
                      "wall_max": _q([t.wall_s for t in thr], 1.0),
                      "outcomes": _count(t.outcome.split()[0] for t in thr),
                      "offset_forks": sum(1 for t in p.vuln_trace if t.get("offset", 0) > 0),
                      "trace_forks": len(p.vuln_trace)},
           "kill": {"thinks": len(kil), "forks_mean": round(sum(t.forks for t in kil) / max(1, len(kil)), 2),
                    "wall_mean": round(sum(t.wall_s for t in kil) / max(1, len(kil)), 3),
                    "verdicts": _count(t.outcome.split()[0] for t in kil), "gate": p.kill_gate_stats},
           "sent_kills": sent,
           "orders": [o for o in p.orders if " kill" in o or "counter-rush" in o][:30]}
    print(f"match {preset_name} workers={workers}: {json.dumps({k: out[k] for k in ('wall_s', 'result', 'threat', 'kill')})}"
          f"\n  sent kills: {json.dumps(sent)}", flush=True)
    return out


def _count(xs):
    d: dict[str, int] = {}
    for x in xs:
        d[x] = d.get(x, 0) + 1
    return d


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("what", nargs="+", choices=("boards", "match"))
    ap.add_argument("--max-round", type=int, default=22)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--presets", default=f"{BEFORE_OFFSETS};{AFTER}",
                    help="';'-separated presets for the match (default: offsets 0, then the default)")
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    from bloonsim.data.gamedata import load_game_data

    gd = load_game_data()
    res: dict = {"date": time.strftime("%Y-%m-%d")}
    if "boards" in a.what:
        res["boards"] = run_boards(gd)
    if "match" in a.what:
        res["matches"] = [run_match(gd, pre, a.max_round, a.workers) for pre in a.presets.split(";") if pre]
    if a.out:
        Path(a.out).write_text(json.dumps(res, indent=1, default=str) + "\n")
        print(f"wrote {a.out}")


if __name__ == "__main__":
    main()
