"""Reaction triggers per arming and the kill gate, before / after (docs/decision/DESIGN.md "Reaction triggers",
"Kill gate"; branch ``dec-trigger``).

Scenarios:

* ``forks``: the B3 boards (``base``: 16 x PinkGroup1 boosted vs Tower Boost, ``rhs``: 6 x WhiteSpaced1+r vs Red Hot
  Spikes at 0.7 of the route, ``farms``: 18 x BlackSpaced1 boosted vs sell-and-upgrade) and the cheap-rush board
  (``cheap``: meta vs meta at round 6 with one attack tower sold, 6 x PinkSpaced1 vs Tower Boost:
  ``test_trigger.cheap_board``), each forked with the board's reaction set
  armed under every trigger kind (RBE gate = half the plan's RBE, as one judged plan gives it) and played with the
  same policy live: the first reaction tick after the rush's first spawn, lives lost, fork == play;
* ``boards``: the SearchPlayer (``--before`` / ``--after`` presets) on the same boards, the rush starting 4 s after
  the snapshot: first reaction tick after the first spawn, rush events, lives lost;
* ``match``: ``search:<preset>`` vs ``meta`` on Park to ``--max-round``: kill thinks due / run / skipped by reason,
  kills found / sent / pending, reaction triggers by kind, rush events.

Usage::

    python tools/bench_trigger.py forks boards match --max-round 22 --out docs/decision/results/trigger_gate.json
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

PERIOD = 6
BEFORE = "default,react_trigger=rbe,kill_gate=cash,kill_pending_reserve=0"
AFTER = "default"
B3 = {"base": ("16xPinkGroup1|allout|boost:first", 1500.0, "Boost"),
      "rhs": ("6xWhiteSpaced1+r|allout", 1100.0, "RedHotSpikes"),
      "farms": ("18xBlackSpaced1|allout|boost:first", 1100.0, "sell_buy")}


def _board(gd, kind):
    import test_trigger as tt
    import test_vulnfinder as tv

    if kind == "cheap":
        return tt.cheap_board(gd)
    return tv.board(gd, kind)


def _plan(gd, ms, kind, spacing="allout"):
    import test_trigger as tt

    if kind == "cheap":
        return tt.cheap_plan(gd, ms, spacing=spacing)
    from bloonsim.decision.rushes import lattice_for_state

    key, cash, _ = B3[kind]
    want = key if spacing == "allout" else key.replace("|allout", f"|{spacing}")
    plans = lattice_for_state(ms, 0, gd, cash=cash, max_variants=6, max_pairs=2,
                              spacing_options=spacing).plans(64)
    hit = [p for p in plans if p.key == want]
    if not hit:
        raise SystemExit(f"plan {want} not in the lattice: {[p.key for p in plans][:20]}")
    return hit[0]


def run_forks(gd):
    import test_trigger as tt
    from bloonsim.decision.reactions import ReactionConfig, Trigger, make_trigger, plan_classes, reaction_catalogue

    rows = []
    for kind in ("base", "rhs", "farms", "cheap"):
        ms = _board(gd, kind)
        plan = _plan(gd, ms, kind)
        cfg = ReactionConfig(min_rbe=60.0, delay_ticks=0, track_fraction=0.7 if kind == "rhs" else 0.85)
        cat = {r.key: r for r in reaction_catalogue(ms, gd, 1, cfg)}
        rkey = B3[kind][2] if kind in B3 else ("Boost" if "Boost" in cat else next(iter(cat)))
        rs = (cat[rkey],)
        gate = max(60.0, 0.5 * (240.0 if kind == "cheap" else plan.rbe))
        trigs = {"rbe": Trigger("rbe", gate),
                 "class": make_trigger("class", gate, classes=plan_classes(gd, [plan])),
                 "price": tt._price_trigger(gd, ms, gate, threshold=max(50.0, 0.5 * plan.cost))}
        for tk, trig in trigs.items():
            t0 = time.perf_counter()
            o, (lost, leak, issued), _ = tt.fork_and_play(gd, ms, plan, rs, trig, cfg)
            first = o.reactions[0][0] if o.reactions else None
            rows.append({"board": kind, "plan": plan.key, "set": rkey, "trigger": trig.describe(),
                         "first_spawn": plan.first_spawn_tick,
                         "reaction_after_first_spawn": None if first is None else first - plan.first_spawn_tick,
                         "verdict": o.verdict, "lives_lost": o.lives_lost, "fork_equals_play":
                         (lost, leak, issued) == (o.lives_lost, o.leak_tick, o.reactions),
                         "wall_s": round(time.perf_counter() - t0, 2)})
            print(rows[-1], flush=True)
    return rows


def run_board(gd, kind, preset_name, seconds=20.0):
    from bloonsim.decision.config import preset
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.decision.vulnfinder import PlanSender
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players
    from bloonsim.match.snapshot import clone_state

    ms = _board(gd, kind)
    plan = _plan(gd, ms, kind, spacing="delay:4")
    m = Match.from_state(clone_state(ms), gd)
    p = SearchPlayer(preset(preset_name), gd=gd)
    p.bind_match(m, 1)
    slots = (PlayerSlot(player=PlanSender(plan), decision_period_ticks=1),
             PlayerSlot(player=p, decision_period_ticks=PERIOD))
    start_players(m, slots)
    end = plan.first_spawn_tick + int(seconds * 60)
    while m.result is None and m.state.tick < end:
        drive(m, slots, 60)
    issues = [e.tick for e in p.reactions.log if e.what.startswith("issue") and e.tick >= plan.first_spawn_tick]
    trig = [e.what for e in p.reactions.log if e.what.startswith("trigger") and e.tick >= plan.first_spawn_tick]
    return {"scenario": f"board:{kind}", "preset": preset_name, "plan": plan.key,
            "first_spawn": plan.first_spawn_tick,
            "reaction_after_first_spawn": issues[0] - plan.first_spawn_tick if issues else None,
            "triggers": trig[:4], "events": len(p.rush_events),
            "lives_lost": int(ms.players[1].lives) - int(m.state.players[1].lives),
            "orders": [o for o in p.orders if " react " in o or "rush-event" in o][:12]}


def run_match(gd, preset_name, max_round, workers=0):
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
    slots = (PlayerSlot(p, PERIOD), PlayerSlot(q, PERIOD))
    start_players(m, slots)
    t0 = time.perf_counter()
    while m.result is None:
        drive(m, slots, 600)
    r = m.result
    kills = [t for t in p.thinks if t.kind == "kill"]
    trig: dict[str, int] = {}
    for e in p.reactions.log if p.reactions is not None else ():
        if e.what.startswith("trigger"):
            k = e.what.split()[1].split("=")[0]
            if "leak=True" in e.what and k == "rbe":
                k = "leak"
            trig[k] = trig.get(k, 0) + 1
    return {"scenario": f"match:park:r{max_round}", "preset": preset_name, "wall_s": round(time.perf_counter() - t0, 1),
            "result": {"winner": r.winner, "reason": r.reason, "round": r.round,
                       "lives": [x.lives for x in m.state.players]},
            "kill_gate": p.kill_gate_stats, "kill_thinks": len(kills),
            "kill_thinks_on_events": sum(1 for e in p.rush_events if e.get("kill_think_tick") is not None),
            "kill_verdicts": {v: sum(1 for t in kills if t.outcome.startswith(v))
                              for v in ("lethal", "none", "fragile", "already")},
            "kill_forks": sum(t.forks for t in kills), "kill_wall_s": round(sum(t.wall_s for t in kills), 1),
            "rush_events": len(p.rush_events),
            "reactions_issued": sum(1 for e in (p.reactions.log if p.reactions else ()) if e.what.startswith("issue")),
            "triggers": trig,
            "kill_orders": [o for o in p.orders if " kill" in o or "counter-rush" in o][:20],
            "react_orders": [o for o in p.orders if " react trigger" in o][:20]}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("what", nargs="+", choices=("forks", "boards", "match"))
    ap.add_argument("--before", default=BEFORE)
    ap.add_argument("--after", default=AFTER)
    ap.add_argument("--only", default="", help="before | after (boards / match): run one preset")
    ap.add_argument("--max-round", type=int, default=22)
    ap.add_argument("--workers", type=int, default=0)
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    from bloonsim.data.gamedata import load_game_data

    gd = load_game_data()
    out: dict = {"date": time.strftime("%Y-%m-%d"), "before": a.before, "after": a.after}
    presets = [("before", a.before), ("after", a.after)]
    if a.only:
        presets = [x for x in presets if x[0] == a.only]
    if "forks" in a.what:
        out["forks"] = run_forks(gd)
    if "boards" in a.what:
        out["boards"] = []
        for kind in ("base", "rhs", "farms", "cheap"):
            for label, pre in presets:
                row = run_board(gd, kind, pre)
                row["label"] = label
                out["boards"].append(row)
                print({k: row[k] for k in ("scenario", "label", "reaction_after_first_spawn", "events",
                                           "lives_lost", "triggers")}, flush=True)
    if "match" in a.what:
        out["match"] = []
        for label, pre in presets:
            row = run_match(gd, pre, a.max_round, a.workers)
            row["label"] = label
            out["match"].append(row)
            print(json.dumps({k: row[k] for k in row if k not in ("kill_orders", "react_orders")}), flush=True)
            print("\n".join(row["kill_orders"]), flush=True)
    if a.out:
        Path(a.out).write_text(json.dumps(out, indent=1) + "\n")
        print(f"wrote {a.out}")


if __name__ == "__main__":
    main()
