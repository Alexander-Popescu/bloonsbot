"""How much the reaction's verdict moves with send timing: the bot's ladder games against the recorded seats of a
map played in this process (``ladder_lib.game.run_ladder_game``, the worktree version); at every think of the game
(``react.defend`` called by the player, not from a fork) where sent bloons are on our track, in our queue or on
their way to us, the base fork (``react.run`` as ``defend`` runs it: ``HOLD_TICKS``, the plan's defence, no economy,
the pending actions issued) is run again with the landing of every send on its way and of our queue's head moved
by each of :data:`SHIFTS` ticks, and started :data:`START` ticks earlier (the state of the player's previous call)
and later (the state stepped on with no input); the answer taken, when there is one, is forked the same way with
its actions (as ``defend`` forks it) at the shifts within 5 ticks. Per think one JSON line in ``--out``: tick,
round, lives, the bar's spare, the rush (cost of the sends on their way and in our queue at today's prices, RBE of
the sent bloons on our track), lives lost and verdict per fork, the answer and its fork per shift, the forks the
think ran. ``--summary`` prints the tables of one or more such files.

    PYTHONHASHSEED=0 python3 "<main>/tools/venv_run.py" "<worktree>" tools/fork_noise.py --map snowy_castle --round 7 --out F.jsonl
    PYTHONHASHSEED=0 python3 "<main>/tools/venv_run.py" "<worktree>" tools/fork_noise.py --summary F.jsonl [...]
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.append(str(HERE))

#: the landing shifts of the sends on their way and of our queue's head (ticks, + later)
SHIFTS = (-10, -5, 0, 5, 10)
#: the fork started this many ticks earlier / later
START = 6


def shifted(state, me, k):
    """A clone of ``state`` with every sent wave on its way to ``me`` delivered ``k`` ticks later and the head of
    ``me``'s send queue ``k`` ticks later (its timer moved back ``k`` ticks)."""
    from bloonsim.constants import DT
    from bloonsim.match.snapshot import clone_state
    from bloonsim.f32 import f32

    ms = clone_state(state)
    if k:
        ms.network = sorted((dataclasses.replace(m, deliver_at=m.deliver_at + k * DT)
                             if m.kind == "sent_wave" and int(m.sender) != int(me) else m for m in ms.network),
                            key=lambda m: (m.deliver_at, m.seq))
        q = ms.sides[int(me)].spawner.send_queue
        if q:
            q[0].timer = f32(q[0].timer - k * DT)
    return ms


def rush(state, me, gd):
    """(cost of the sends on their way to ``me`` and in ``me``'s queue at today's prices, RBE of the sent bloons
    alive on ``me``'s track)."""
    from bloonsim.decision_core.danger import bloon_rbe
    from bloonsim.match.sends import quote

    him, cost = 1 - int(me), 0.0
    qty = {s.name: int(s.quantity) for s in gd.sends}
    for m in state.network:
        if m.kind == "sent_wave" and int(m.sender) == him:
            p = m.payload
            cost += float(quote(state, gd, him, p["bloonset"], bool(p["camo"]), bool(p["regrow"])).cost)
    for w in state.sides[int(me)].spawner.send_queue:
        if w.bloonset:
            c = float(quote(state, gd, him, w.bloonset, bool(w.camo), bool(w.regrow)).cost)
            cost += c * int(w.remaining_count) / max(1, qty.get(w.bloonset, 1))
    b = state.sides[int(me)].bloons
    order = gd.bloon_order
    rbe = sum(float(bloon_rbe(order[int(b.type_idx[i])])[0]) for i in range(int(b.n)) if b.alive[i] and b.sent[i])
    return round(cost, 1), round(rbe, 1)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--map", default="snowy_castle")
    ap.add_argument("--round", type=int, default=7)
    ap.add_argument("--fids", nargs="*", help="these fixtures (default: every recorded seat of --map)")
    ap.add_argument("--out")
    ap.add_argument("--part", help="K/N: the K-th of N slices of the fixtures")
    ap.add_argument("--summary", nargs="+")
    a = ap.parse_args()
    if a.summary:
        return summary(a.summary)
    from bloonsim.decision_core import plan as P
    from bloonsim.decision_core import react as R
    from bloonsim.decision_core.player import PlanPlayer
    from bloonsim.fast.rollout import Rollout
    from bloonsim.league import game as G
    from bloonsim.match.snapshot import clone_state

    from ladder_lib import game as LG
    from ladder_lib.params import LADDER_TIER, core_arg

    hs = G.hash_seed_problem()
    if hs is not None:
        print(f"note: {hs}", flush=True)
    version = G.resolve_version("worktree", None, core_arg(None)[0])
    fids = a.fids or LG.survival_fids([a.map])
    if a.part:
        k, n = (int(x) for x in a.part.split("/"))
        fids = fids[k::n]
    out = open(a.out, "a")
    defend, fork_state = R.defend, PlanPlayer._fork_state
    hist, depth, game = {}, [0], {}

    def fs(self):
        st = fork_state(self)
        if st is not None and hist.get("cur", (None,))[0] != int(st.tick):
            hist["prev"], hist["cur"] = hist.get("cur"), (int(st.tick), clone_state(st))
        return st

    def defend2(state, me, gd, towers, steps, sold, rows, sales=True, pending=()):
        if depth[0]:
            return defend(state, me, gd, towers, steps, sold, rows, sales, pending)
        depth[0] += 1
        try:
            f0 = R.FORKS[0]
            ans = defend(state, me, gd, towers, steps, sold, rows, sales, pending)
            nf = R.FORKS[0] - f0
            me_ = int(me)
            sd = state.sides[me_]
            b = sd.bloons
            on = bool(int(b.n) and (b.sent[:int(b.n)] & b.alive[:int(b.n)]).any())
            way = any(m.kind == "sent_wave" and int(m.sender) != me_ for m in state.network)
            if not (on or way or sd.spawner.send_queue):
                return ans
            lives = int(state.players[me_].lives)
            bar = lambda lost: P.past(lost, lives, int(gd.rules.start_lives)) == 0  # noqa: E731

            def base(st, extra=0):
                lost = R.run(st, me, gd, steps=steps, sold=sold, ticks=R.HOLD_TICKS, issued=pending,
                             money=False)[0] + extra
                return [lost, bar(lost)]

            rec = {"fid": game.get("fid"), "tick": int(state.tick), "round": P.clock(state)[0], "lives": lives,
                   "spare": P.spare(lives), "rush": rush(state, me_, gd), "forks": nf,
                   "row0": rows[0]["lost"] if rows else None,
                   "shift": {str(k): base(shifted(state, me_, k)) for k in SHIFTS}}
            prev = hist.get("prev")
            if prev is not None and prev[0] < int(state.tick):
                rec["earlier"] = base(prev[1]) + [int(state.tick) - prev[0]]
            r = Rollout(clone_state(state), gd, copy=False, require_native=False)
            r.step(START)
            rec["later"] = base(r.state, lives - int(r.state.players[me_].lives))
            if ans is not None:
                pl, ours = steps, tuple(x for x in ans.actions if all(x != y for y, _t in pending))
                for x in ours:
                    pl = P.claim(pl, state, me_, x, sold)[0]
                row = next((x for x in rows if x.get("what") == ans.label), {})
                rec["answer"] = {"label": ans.label, "state": row.get("state"), "lost": row.get("lost"),
                                 "shift": {str(k): (lambda lost: [lost, bar(lost)])(
                                     R.run(shifted(state, me_, k), me, gd, ours=ours, steps=pl, sold=sold,
                                           ticks=R.HOLD_TICKS, issued=pending, money=False)[0])
                                           for k in SHIFTS if abs(k) <= 5}}
            out.write(json.dumps(rec) + "\n")
            out.flush()
            return ans
        finally:
            depth[0] -= 1

    R.defend, PlanPlayer._fork_state = defend2, fs
    od = Path(a.out).with_suffix("")
    for fid in fids:
        game["fid"] = fid
        hist.clear()
        res = LG.run_ladder_game(LG._fixture(fid), version, LADDER_TIER, a.round, od, "own", 1)
        print(fid, res.get("end"), "crash", (res.get("crash") or "")[-300:], "wall", res.get("wall_s"), flush=True)
    return 0


def summary(files) -> int:
    """The tables of ``--out`` files."""
    from collections import Counter

    rows = [json.loads(x) for f in files for x in Path(f).read_text().splitlines() if x.strip()]
    print(f"thinks with sends on the track, in the queue or on their way: {len(rows)} "
          f"(base fork at shift 0 equal to the think's own row: {sum(r['shift']['0'][0] == r['row0'] for r in rows)})")

    def band(r):
        return "r2-4" if r["round"] <= 4 else "r5-8" if r["round"] <= 8 else "r9+"

    def size(r):
        c = r["rush"][0]
        return "queue+way $0" if c <= 0 else "<$500" if c < 500 else "<$1500" if c < 1500 else ">=$1500"

    def track(r):
        c = r["rush"][1]
        return "track RBE 0" if c <= 0 else "track RBE <100" if c < 100 else "track RBE <300" if c < 300 \
            else "track RBE >=300"

    def spread(r, ks):
        v = [r["shift"][str(k)][0] for k in ks]
        return max(v) - min(v)

    def flips(r, ks, extra=()):
        v = {r["shift"][str(k)][1] for k in ks} | {x[1] for x in extra}
        return len(v) > 1

    for name, key in (("round band", band), ("rush size (queue + on the way)", size), ("sent RBE on the track", track)):
        by = {}
        for r in rows:
            by.setdefault(key(r), []).append(r)
        print(f"-- by {name}: thinks, (max - min) lives lost over shifts -10..+10: median / p90 / max; verdict flips "
              f"within +-5, within +-10, with the start +-{START}")
        for k in sorted(by):
            g = by[k]
            s = sorted(spread(r, SHIFTS) for r in g)
            print(f"  {k}: {len(g)}, spread {s[len(s) // 2]} / {s[int(len(s) * 0.9)]} / {s[-1]}; flips "
                  f"+-5 {sum(flips(r, (-5, 0, 5)) for r in g)}, +-10 {sum(flips(r, SHIFTS) for r in g)}, start "
                  f"{sum(flips(r, (0,), [x for x in (r.get('earlier'), r.get('later')) if x]) for r in g)}")
    c = Counter(spread(r, SHIFTS) for r in rows)
    print("spread histogram (lives: thinks):", dict(sorted(c.items())))
    held = [r for r in rows if r["shift"]["0"][1]]
    print(f"verdict at shift 0: holds {len(held)}, does not hold {len(rows) - len(held)}")
    ans = [r for r in rows if "answer" in r]
    print(f"answers taken: {len(ans)}; their fork's verdict flips within +-5: "
          f"{sum(len({v[1] for v in r['answer']['shift'].values()}) > 1 for r in ans)}; holds at 0 "
          f"{sum(r['answer']['shift']['0'][1] for r in ans)}")
    for r in ans:
        print(f"    {r['fid']} t{r['tick']} r{r['round']} {r['answer']['label']} ({r['answer']['state']}): "
              + " ".join(f"{k}:{v[0]}{'h' if v[1] else ''}" for k, v in r["answer"]["shift"].items()))
    f = sorted(r["forks"] for r in rows)
    print(f"forks per think (these thinks): median {f[len(f) // 2]}, mean {sum(f) / len(f):.1f}, max {f[-1]}; "
          f"worst of three (-5, 0, +5): +2 forks per think on the base fork only, +{2 * sum(f) / len(f):.1f} per "
          f"think on every fork")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
