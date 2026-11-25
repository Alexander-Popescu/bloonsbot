"""Diagnostic: the thinks of a game in a tick window, as facts.

``--plan NAME``: the search's value game of a named plan (``plan_vs_pros.named``, or ``OS9``) on snowy_castle left
r1, played to round K+2's start as ``search.Game.value`` plays it (the shared rounds, the stream game's first part);
per think of ours: tick, round, cash, lives, the plan's open steps, every row of ``react.defend`` and its pick; per
chunk the plan executor's next step (``plan.next``) when it changes; at the end our actions in the window.
``--game LADDER_JSON``: a ladder game's decision log: per record in the window its tick, state, rows and acts; our
lives per record; the pro's purchases to the window's end (``plan_vs_pros.pro_line``)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.append(str(HERE))


def value_game(name: str, t0: int, t1: int) -> None:
    from bloonsim.decision_core import plan as P
    from bloonsim.decision_core import react as R
    from bloonsim.decision_core.plan import Plan, Step

    import plan_vs_pros as PV
    from ladder_lib import search as S
    from ladder_lib.params import LadderParams

    g = S.Game("snowy_castle", "left", 1, LadderParams())
    g.setup()
    farm = "BananaFarm"
    plans = dict(PV.named(), OS9=Plan((Step("buy", farm, (116.0, 148.0)), Step("buy", farm, (220.0, 292.0)),
                                       Step("buy", farm, (20.0, 20.0)), Step("upgrade", farm, (20.0, 20.0), 0, 1),
                                       Step("eco", what=g.eco_set, income=260.0)), ()))
    plan = plans[name]
    depth, last = [0], [None]
    run0, defend0, next0 = R.run, R.defend, P.next

    def run(*a, **k):
        depth[0] += 1
        try:
            return run0(*a, **k)
        finally:
            depth[0] -= 1

    def mine(state, me) -> bool:
        return depth[0] == 1 and int(me) == S.ME and t0 <= int(state.tick) <= t1

    def defend(state, me, gd, towers, steps, sold, rows, *a, **k):
        pick = defend0(state, me, gd, towers, steps, sold, rows, *a, **k)
        if mine(state, me):
            pl = state.players[int(me)]
            opened = [P.words(steps, i) for i in P.open_steps(steps, state, me, sold)
                      + P.open_steps(steps, state, me, sold, defence=True)]
            print(f"think t{int(state.tick)} r{int(state.round.current or 0)} cash {float(pl.cash):.0f} lives "
                  f"{int(pl.lives)}; open steps {opened}; pick {None if pick is None else pick.label}", flush=True)
            for x in rows:
                print("    " + ", ".join(f"{key} {v}" for key, v in x.items()), flush=True)
        return pick

    def nxt(plan, state, me, gd, dropped):
        out = next0(plan, state, me, gd, dropped)
        if mine(state, me):
            w = None if out is None else (P.words(plan, out[0]), round(P.cost(out[1], state, me, gd)))
            key = (w, round(float(state.players[int(me)].cash)))
            if key != last[0]:
                last[0] = key
                print(f"  next t{int(state.tick)}: cash {key[1]}, plan.next {w}", flush=True)
        return out

    R.run, R.defend, P.next = run, defend, nxt
    r = g.play(g.start.clone(), 1, plan, True)
    for m in range(1, g.k + 2):
        start = int(r.tick) - P.clock(r.state)[1]
        print(f"round {m} starts t{start}", flush=True)
        r = g.play(r, m + 1, plan, True, start + g.peers[m]["ticks"] - S.CHUNK)
    print(f"round {g.k + 2} starts t{int(r.tick) - P.clock(r.state)[1]}; our actions in the window:")
    for x in r.state.action_results:
        if int(x.player) == S.ME and t0 <= int(x.tick) <= t1:
            what = getattr(x.action, "tower", None) or getattr(x.action, "bloonset", None) or \
                getattr(x.action, "tower_id", "")
            print(f"    t{int(x.tick)} {type(x.action).__name__} {what} accepted {x.accepted} {x.info or ''}")


def ladder_game(path: str, t0: int, t1: int) -> None:
    from bloonsim.live.declog import iter_log

    import plan_vs_pros as PV

    g = json.loads(Path(path).read_text(encoding="utf-8"))
    recs = [r for r in iter_log(g["log"]) if r.get("type") == "plan"]
    print(f"{len(recs)} plan records; keys of one: {sorted(recs[0]) if recs else '-'}")
    lv = [(int(r.get("tick") or 0), ((r.get("state") or {}).get("me") or {}).get("lives")) for r in recs]
    print("our lives by record (tick lives, where they change): "
          + " ".join(f"t{t} {v}" for (t, v), (_t, w) in zip(lv, [(None, None), *lv]) if v != w))
    for r in recs:
        if t0 <= int(r.get("tick") or 0) <= t1:
            print(json.dumps({k: v for k, v in r.items() if k != "type"}, default=str))
    print(f"the pro's purchases to t{t1}: {PV.pro_line(g, t1)}")
    print(f"his powers to t{t1}: {PV.his_powers(g, t1)}")
    from collections import Counter

    from ladder_lib.precord import load_record

    rec, _why = load_record(str(g.get("seat") or g["fid"]).split("/")[0])
    q = int(g.get("bot_slot") if g.get("bot_slot") is not None else -1)
    print("the pro's tower actions (all fields): " + "; ".join(
        json.dumps({k: v for k, v in a.items() if k != "p"}) for a in (rec or {}).get("actions") or ()
        if int(a.get("p", -1)) == q and int(a["tick"]) <= t1 and a.get("type") in ("PlaceTower", "UpgradeTower")))
    sends = [a for a in (rec or {}).get("actions") or () if a.get("type") == "SendBloons"
             and int(a.get("p", -1)) == 1 - q and int(a["tick"]) <= t1]
    print(f"his recorded sends at the bot, t{t0 - 1200}..t{t1}, by 120-tick window: " + "; ".join(
        f"t{w * 120}: " + ", ".join(f"{n}x {b}" for b, n in Counter(
            str(a.get("bloonset") or a.get("send")) + (" camo" if a.get("camo") else "") + (" regrow" if a.get("regrow")
                                                                                         else "")
            for a in sends if int(a["tick"]) // 120 == w).items())
        for w in sorted({int(a["tick"]) // 120 for a in sends if int(a["tick"]) >= t0 - 1200})))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--plan")
    ap.add_argument("--game")
    ap.add_argument("--from", dest="t0", type=int, default=0)
    ap.add_argument("--to", dest="t1", type=int, default=10 ** 9)
    a = ap.parse_args()
    if a.plan:
        value_game(a.plan, a.t0, a.t1)
    if a.game:
        ladder_game(a.game, a.t0, a.t1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
