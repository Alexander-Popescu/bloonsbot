"""What holds a search value game's rounds open: the search's own stream game, sampled every think period.

    round_clock_facts.py [--map snowy_castle] [--side left] [--apps 182,148 161,171] [--value] [--ids]

Per Apprentice spot: the plan [farm 20,20, farm 1/0, farm 2/0, farm 120,153, eco to 260] [Apprentice at the spot by
round 3] played as ``search.Game.value``'s stream game (``Game(map, side, 1)``, ``setup``; rounds 1-2 with the peer's
eco sends of the round, round 3 with round 3's; round 4 with no sends), stepped by ``Game.fwd`` 60 ticks at a time
from round 1's start (the search jumps to its estimate in one step first; here every step is 60 ticks). After each
step, per field (0 ours, 1 his): the round's own top-level bloons (``natural_alive``), its own bloons with children
(alive, not sent), sent bloons alive, the send queue, whether every natural wave finished spawning, ``completed_at``;
and the round-start timers (reason, time left). Per round: the first sampled tick of each fact, the field contents
at the round start + the recorded all-maps median length, and the timer the next round started from (the one with
least time left at the last sample). ``--value``: ``Game.value`` of each plan (its three games: round lengths, lives,
eco, terms). ``--ids``: the record ids of the map.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]

MEDIAN = {1: 1077, 2: 1060, 3: 1069, 4: 1467}  # recorded all-maps medians (SPOT_AND_ROUND_FACTS_2026-11-25)


def field(st, s):
    sd = st.sides[s]
    b, n = sd.bloons, int(sd.bloons.n)
    own = sum(1 for i in range(n) if b.alive[i] and not b.sent[i])
    sent = sum(1 for i in range(n) if b.alive[i] and b.sent[i])
    far = max((float(b.distance[i]) for i in range(n) if b.alive[i] and b.natural[i]), default=None)
    return {"nat": int(sd.round.natural_alive), "own": own, "sent": sent, "queue": len(sd.spawner.send_queue),
            "spawned": all(w.finished for w in sd.spawner.natural_waves), "done": sd.round.completed_at is not None,
            "nat_far_px": None if far is None else round(far), "lives": int(st.players[s].lives)}


def towers(st, s):
    return [f"{t.type_name} {t.p1}/{t.p2} {t.targeting or '-'}" for _i, t in sorted(st.sides[s].towers.items())
            if getattr(t, "kind", "tower") == "tower"]


def play(g, plan, rounds=3):
    from bloonsim.decision_core import plan as P
    from bloonsim.decision_core.plan import Plan

    from ladder_lib.search import HIM

    r = g.start.clone()
    while int(r.round) < 1:
        r = g.fwd(r, 60, steps=plan, rival=(Plan(), True))
    out = {}
    for m in range(1, rounds + 1):
        st = r.state
        start = int(r.tick) - P.clock(st)[1]
        kw = dict(steps=plan, rival=(Plan(g.eco_step(r, HIM), ()), True))  # the value games' stream: he live
        first, at_med, last_timers = {}, None, []
        while not r.over and int(r.round) == m:
            r = g.fwd(r, 60, **kw)
            st = r.state
            if int(r.round) != m:
                break
            t = int(r.tick) - start
            last_timers = sorted((round(float(x.threshold) - float(x.elapsed), 2), str(x.reason), int(x.round))
                                 for x in st.round.timers if int(x.round) == m + 1)
            for s in (0, 1):
                f = field(st, s)
                sp = f["spawned"]
                for k, ok in (("spawned", sp), ("nat0", sp and f["nat"] == 0), ("own0", sp and f["own"] == 0),
                              ("empty", sp and f["own"] == 0 and f["sent"] == 0 and f["queue"] == 0),
                              ("done", f["done"])):
                    if ok:
                        first.setdefault((s, k), t)
            if at_med is None and t >= MEDIAN[m]:
                at_med = (t, field(st, 0), field(st, 1), towers(st, 0), towers(st, 1))
            last = (t, field(st, 0), field(st, 1))
        out[m] = {"len": int(r.tick) - start - P.clock(r.state)[1], "first": first, "at_med": at_med,
                  "by": last_timers[0] if last_timers else None, "lives": int(r.lives(0)), "last": last}
    return out


def main() -> int:
    from bloonsim.decision_core.plan import Plan, Step

    from ladder_lib import search as S
    from ladder_lib.params import LadderParams

    ap = argparse.ArgumentParser()
    ap.add_argument("--map", default="snowy_castle")
    ap.add_argument("--side", default="left")
    ap.add_argument("--plans", nargs="*", default=["P2", "OS14"], help="plan_vs_pros' named plans")
    ap.add_argument("--value", action="store_true")
    ap.add_argument("--ids", action="store_true")
    ap.add_argument("--records", action="store_true")
    a = ap.parse_args()
    if a.records:  # per record of the map: each round's length and the eco sends each seat made in it
        import statistics

        from bloonsim.league import paths

        rows = []
        with open(paths.records_dir() / "matches.jsonl") as f:
            for line in f:
                rec = json.loads(line)
                if rec.get("map") != a.map:
                    continue
                st = {int(x["round"]): int(x["start"][0] if x["start"][0] is not None else x["start"][1])
                      for x in rec.get("rounds") or () if (x["start"][0], x["start"][1]) != (None, None)}
                eco = {(int(x["r"]), int(x["p"])): 0 for x in rec.get("sends") or ()}
                for x in rec.get("sends") or ():
                    if x.get("eco"):
                        eco[(int(x["r"]), int(x["p"]))] += 1
                for r in range(1, 5):
                    if r in st and r + 1 in st:
                        n0, n1 = eco.get((r, 0), 0), eco.get((r, 1), 0)
                        rows.append((r, st[r + 1] - st[r], n0, n1))
                        print(f"{rec['match_id']} r{r}: {st[r + 1] - st[r]} ticks, eco sends seat 0 {n0}, seat 1 {n1}")
        for r in range(1, 5):
            for name, keep in (("eco sent in it", lambda x: x[2] + x[3] > 0), ("no eco", lambda x: x[2] + x[3] == 0)):
                ls = [x[1] for x in rows if x[0] == r and keep(x)]
                print(f"r{r} {name}: n {len(ls)}, median {statistics.median(ls) if ls else '-'}, {sorted(ls)}")
        return 0
    if a.ids:
        from bloonsim.league import paths

        with open(paths.records_dir() / "matches.jsonl") as f:
            for line in f:
                rec = json.loads(line)
                if rec.get("map") == a.map:
                    print(rec["match_id"], rec.get("map"), [x.get("map_side") for x in rec.get("seats") or ()])
        return 0
    with contextlib.redirect_stdout(io.StringIO()):
        g = S.Game(a.map, a.side, 1, LadderParams())
        g.setup()
    from plan_vs_pros import named

    sides = g.root.state.config.map_sides
    print("route lengths px (sent route): " + ", ".join(
        f"f{s} {sd} {g.gd.map(a.map).sides[sd].sent_route().length:.0f}" for s, sd in enumerate(sides)), flush=True)
    for name in a.plans:
        plan = named()[name]
        print(f"\n## {name}", flush=True)
        res = play(g, plan)
        for m, v in res.items():
            fs = "; ".join(f"f{s} " + " ".join(f"{k} {v['first'].get((s, k), '-')}"
                                               for k in ("spawned", "nat0", "own0", "empty", "done")) for s in (0, 1))
            med = v["at_med"]
            ms = "-" if med is None else f"t{med[0]}: f0 {med[1]} {med[3]} f1 {med[2]} {med[4]}"
            print(f"r{m}: length {v['len']}, next round by {v['by']}, lives {v['lives']}; first tick: {fs}; "
                  f"at the median: {ms}; last sample: t{v['last'][0]} f0 {v['last'][1]} f1 {v['last'][2]}", flush=True)
        if a.value:
            val, games = g.value(plan)
            print(f"value {val}", flush=True)
            for x in games:
                print(f"    {x['name']}: rounds {x['rounds']}, lives {x['lives']}, lost {x['lost']}, eco {x['eco']}, "
                      f"{x['terms']}, his {x['his']}, bought {x['bought']}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
