"""Rush-event cadence of the SearchPlayer (docs/decision/DESIGN.md "Rush events and reaction cadence").

For every rush event (``SearchPlayer.rush_events``) the latency from the event wave's first spawn to the event
decision, to the first reaction action and to the re-check's / kill think's verdicts, in ticks (simulated: what the
decisions depend on) and wall milliseconds (reporting: the deciding process), in-process and on the fork pool.

Scenarios:

* ``boards``: the B3 boards (meta vs meta on Park at round 10, the defender is player 1; ``base``: a Tower
  Boost-dependent 16 x PinkGroup1 boosted rush, ``rhs``: Tower Boost used up, 6 x WhiteSpaced1+r, ``farms``: four
  farms, every power used, no cash, 18 x BlackSpaced1 boosted), each rush starting 4 s after the snapshot; the
  SearchPlayer (default preset) starts at the snapshot (its belief starts there);
* ``match``: ``search:<preset>`` vs ``meta`` on Park from the start to round ``--max-round`` (the meta opponent's
  scheduled rushes: 4 x ZebraGroup1+r boosted at round 13, a MOAB at 18, BFB + 2 x MOAB boosted at 22).

Usage::

    python tools/bench_rush.py boards match --workers 0 8 --max-round 23 --out docs/decision/results/rush_latency.json
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PERIOD = 6
B3 = {"base": ("16xPinkGroup1|allout|boost:first", 1500.0), "rhs": ("6xWhiteSpaced1+r|allout", 1100.0),
      "farms": ("18xBlackSpaced1|allout|boost:first", 1100.0)}


def _executor(gd, workers):
    if not workers:
        return None
    from bloonsim.decision.forkpool import shared_pool

    return shared_pool(int(workers), gd)


def _b3_board(gd, kind):
    sys.path.insert(0, str(ROOT / "tests" / "decision"))
    import test_vulnfinder as tv  # the B3 boards

    return tv.board(gd, kind)


def _plan(gd, ms, key, cash, delay_s=4):
    from bloonsim.decision.rushes import lattice_for_state

    want = key.replace("|allout", f"|delay:{delay_s}")
    plans = lattice_for_state(ms, 0, gd, cash=cash, max_variants=6, max_pairs=2,
                              spacing_options=f"allout,delay:{delay_s}").plans(64)
    hit = [p for p in plans if p.key == want] or [p for p in plans if p.key == key]
    if not hit:
        raise SystemExit(f"plan {want} not in the lattice: {[p.key for p in plans][:20]}")
    return hit[0]


def run_board(gd, kind, preset_name, workers, seconds=20.0):
    from bloonsim.decision.config import preset
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.decision.vulnfinder import PlanSender
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players
    from bloonsim.match.snapshot import clone_state

    ms = _b3_board(gd, kind)
    key, cash = B3[kind]
    plan = _plan(gd, ms, key, cash)
    m = Match.from_state(clone_state(ms), gd)
    p = SearchPlayer(preset(preset_name), gd=gd, fork_executor=_executor(gd, workers))
    p.bind_match(m, 1)
    slots = (PlayerSlot(player=PlanSender(plan), decision_period_ticks=1),
             PlayerSlot(player=p, decision_period_ticks=PERIOD))
    start_players(m, slots)
    end = plan.first_spawn_tick + int(seconds * 60)
    t0 = time.perf_counter()
    while m.result is None and m.state.tick < end:
        drive(m, slots, 60)
    return {"scenario": f"board:{kind}", "plan": plan.key, "workers": workers, "wall_s": time.perf_counter() - t0,
            "events": p.rush_events, "orders": [o for o in p.orders if "rush" in o or "counter" in o],
            "lives_lost": int(ms.players[1].lives) - int(m.state.players[1].lives)}


def run_match(gd, preset_name, workers, max_round):
    from bloonsim.decision.arena import loadout_towers, make_player
    from bloonsim.decision.config import preset
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players

    p = SearchPlayer(preset(preset_name), gd=gd, fork_executor=_executor(gd, workers))
    q = make_player("meta", gd)
    cfg = MatchConfig(map_name="park", seed=1, max_round=max_round, core="cpp_full",
                      loadouts=(Loadout(loadout_towers(p)), Loadout(loadout_towers(q))))
    m = Match.new(cfg, gd)
    p.bind_match(m, 0)
    slots = (PlayerSlot(p, PERIOD), PlayerSlot(q, PERIOD))
    start_players(m, slots)
    t0 = time.perf_counter()
    while m.result is None:
        drive(m, slots, 600)
    r = m.result
    return {"scenario": f"match:park:r{max_round}", "workers": workers, "wall_s": time.perf_counter() - t0,
            "events": p.rush_events, "orders": [o for o in p.orders if "rush" in o or "counter" in o],
            "result": {"winner": r.winner, "reason": r.reason, "round": r.round,
                       "lives": [x.lives for x in m.state.players]}}


def _dist(xs):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return "-"
    def q(f):
        return xs[min(len(xs) - 1, int(f * len(xs)))]
    fmt = (lambda v: f"{v:.0f}") if all(float(x).is_integer() for x in xs) else (lambda v: f"{v:.0f}")
    return f"{fmt(xs[0])} / {fmt(q(0.5))} / {fmt(q(0.9))} / {fmt(xs[-1])} (n={len(xs)})"


def summarize(run):
    """Distributions per event kind: "rush" (the cluster's price crossed the threshold: latencies from the crossing
    wave's first spawn) and "trigger" (the policy's RBE gate or a leak fired first: latencies from the event)."""
    def first_vuln(r):
        return (r.get("vuln") or [{}])[0]
    out = {}
    for reason in ("rush", "trigger", "any"):
        ev = [r for r in run["events"] if r["reason"] == reason]
        if not ev:
            continue
        ref = (lambda r: r["wave_tick"]) if reason != "trigger" else (lambda r: r["tick"])
        reacted = [r for r in ev if r.get("reaction_tick") is not None]
        rows = {
            "events": str(len(ev)),
            "detect ticks (event decision - wave first spawn)": _dist([r["tick"] - r["wave_tick"] for r in ev])
            if reason != "trigger" else "-",
            "reaction vs event decision (before / same decision / after: ticks after)":
                f"{sum(1 for r in reacted if r['reaction_tick'] < r['tick'])} / "
                f"{sum(1 for r in reacted if r['reaction_tick'] == r['tick'])} / "
                f"{_dist([r['reaction_tick'] - r['tick'] for r in reacted if r['reaction_tick'] > r['tick']])}"
                f" (no reaction: {len(ev) - len(reacted)})",
            "first reaction ticks (from ref, reactions at or after the event)": _dist(
                [r["reaction_tick"] - ref(r) for r in reacted if r["reaction_tick"] >= r["tick"]]),
            "re-check verdict applies (ticks from ref)": _dist(
                [first_vuln(r).get("applied", first_vuln(r).get("ready")) - ref(r) for r in ev if first_vuln(r)]),
            "kill verdict applies (ticks from ref)": _dist([r["kill_ready"] - ref(r) for r in ev
                                                           if r.get("kill_ready") is not None]),
            "reaction wall ms (act start -> reaction decided)": _dist([r.get("react_wall_ms") for r in ev]),
            "re-check think wall ms": _dist([first_vuln(r).get("wall_ms") for r in ev]),
            "kill think wall ms": _dist([r.get("kill_wall_ms") for r in ev]),
            "event act wall ms (reaction + both thinks)": _dist([r.get("act_wall_ms") for r in ev]),
        }
        out[reason] = rows
    return out


def _print(run, summary):
    for reason, rows in summary.items():
        print(f"\n== {run['scenario']} workers={run['workers']} {reason} events (min / p50 / p90 / max)")
        for k, v in rows.items():
            print(f"  {k}: {v}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("what", nargs="*", choices=("boards", "match"))
    ap.add_argument("--summarize", default="", help="print the summary of a results file and exit")
    ap.add_argument("--workers", type=int, nargs="+", default=[0, 8])
    ap.add_argument("--preset", default="default")
    ap.add_argument("--max-round", type=int, default=23)
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    if a.summarize:  # re-summarize a results file (with --out: write the summaries back)
        data = json.loads(Path(a.summarize).read_text())
        for run in data["runs"]:
            run["summary"] = summarize(run)
            _print(run, run["summary"])
        if a.out:
            Path(a.out).write_text(json.dumps(data, indent=1) + "\n")
        return
    from bloonsim.data.gamedata import load_game_data

    gd = load_game_data()
    runs = []
    for w in a.workers:
        if "boards" in a.what:
            for kind in B3:
                runs.append(run_board(gd, kind, a.preset, w))
                print(f"board:{kind} workers={w} events={len(runs[-1]['events'])} wall={runs[-1]['wall_s']:.1f}s",
                      flush=True)
        if "match" in a.what:
            runs.append(run_match(gd, a.preset, w, a.max_round))
            print(f"match workers={w} events={len(runs[-1]['events'])} wall={runs[-1]['wall_s']:.1f}s "
                  f"{runs[-1]['result']}", flush=True)
    for run in runs:
        run["summary"] = summarize(run)
        _print(run, run["summary"])
    if a.out:
        Path(a.out).write_text(json.dumps({"date": time.strftime("%Y-%m-%d"), "runs": runs}, indent=1) + "\n")
        print(f"\nwrote {a.out}")


if __name__ == "__main__":
    main()
