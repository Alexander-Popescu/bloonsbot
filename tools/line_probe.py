"""The plan search's value (``ladder_lib.search``, :meth:`Game.value`) of fixed plans on one map side, round 1
(the horizon: round 3's end): (P2) [farm at (20,20), farm 1/0, farm 2/0, eco to 270] [Apprentice at (182,148) by
round 2]; (P2e) [farm at (20,20), farm 1/0, farm 2/0, farm at (120,153), eco to 260] [Apprentice at (182,148) by
round 2]; (os11) that with the Apprentice by round 3; (os13) [farm at (20,20), eco to 260, farm 1/0, farm at
(120,153), its 1/0, eco to 280] [Apprentice at (182,148) by round 3]; (os9) [farm at (120,153), farm at (220,300),
farm at (20,20), farm 1/0, eco to 260] []. Each printed with its three games, his purchases and sends in them.

    python3 -I "<main>/tools/venv_run.py" "<worktree>" tools/line_probe.py --map M --side S
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.append(str(HERE))


def rush(g, plan, budget) -> int:
    """``plan``'s value-game board at round 3's start (he the eco peer before it), then rushes of ``budget`` paid
    on top of his cash, his reaction and ours on (``Game.value``'s rush games): (a) the test's chooser
    (``Game.rush``); (b) RedGroup1, as many as the budget pays, each when the queue takes it; (c) (b) with 5
    RedGroup1 sent 300 ticks before round 3's start (the queue full at the round's start). Per rush: sends taken,
    dollars landed, our lives lost from round 3's start to the end."""
    from bloonsim.decision_core import plan as P
    from bloonsim.match.actions import SendBloons

    from ladder_lib.search import HIM, ME

    r = g.play(g.start.clone(), 2, plan, True)
    s2 = int(r.tick) - P.clock(r.state)[1]
    base = g.play(r.clone(), 3, plan, True)
    pre = g.fwd(r, int(base.tick) - P.clock(base.state)[1] - 300 - int(r.tick), steps=plan,
                rival=(P.Plan(g.eco_step(r, HIM), ()), True))  # 300 ticks before round 3's start
    start, ticks = int(base.tick) - P.clock(base.state)[1], g.peers[3]["ticks"]
    red = SendBloons("RedGroup1")

    def play(b, sched, early=0):
        b = b.clone()
        g.fund(b, HIM, budget)
        for _ in range(early):
            b.submit(HIM, red)
        lives = None
        if early:
            b = g.play(b, 3, plan, True)
        lives = int(b.lives(ME))
        g.send(b, sched)
        kl = dict(steps=plan, rival=(P.Plan(), True))
        b = g.go(b, 4, kl, start + ticks - 60)
        while not b.over and (b.sent_alive(ME) or b.queue_len(ME) or b.inflight_sends(HIM)):
            b = g.fwd(b, 60, **kl)
        took = [x for x in b.state.action_results if int(x.player) == HIM and x.accepted
                and type(x.action).__name__ == "SendBloons" and int(x.tick) >= start - 300]
        return len(took), sum(float(x.info.get("cost", 0)) for x in took), lives - int(b.lives(ME))

    said, sched = g.rush(base, budget)
    n = int(budget // 25)
    for name, b, sc, early in (("chooser " + said.split(" (")[0], base, sched, 0),
                               (f"{n}x RedGroup1 from the round's start", base,
                                g.queue(base, [(0, red)] * n, ticks, start, HIM), 0),
                               (f"5x RedGroup1 300 ticks before + {n - 5}x RedGroup1", pre,
                                None, 5)):
        if sc is None:
            mid = g.play(b.clone(), 3, plan, True)
            sc = g.queue(mid, [(0, red)] * (n - 5), ticks, start, HIM)
        took, dollars, lost = play(b, sc, early)
        print(f"{name}: scheduled {len(sc) + early}, taken {took}, ${dollars:,.0f} landed, our lives lost {lost}",
              flush=True)
    return 0


def main() -> int:
    from bloonsim.decision_core.plan import Plan, Step

    from ladder_lib import search as S
    from ladder_lib.params import LadderParams

    ap = argparse.ArgumentParser()
    ap.add_argument("--map", default="snowy_castle")
    ap.add_argument("--side", default="left")
    ap.add_argument("--rush", type=float, default=0.0, help="P2's round-3 rushes of this budget (rush())")
    a = ap.parse_args()
    g = S.Game(a.map, a.side, 1, LadderParams())
    g.setup()
    farm, app = "BananaFarm", "MonkeyApprentice"
    print("spot table: " + "; ".join(f"{t} " + " ".join(f"{s[0]:.0f},{s[1]:.0f}" for s in v)
                                     for t, v in g.src.spots.items()), flush=True)
    eco = (Step("buy", farm, (20.0, 20.0)), Step("upgrade", farm, (20.0, 20.0), 0, 1),
           Step("upgrade", farm, (20.0, 20.0), 0, 2), Step("eco", what=g.eco_set, income=270.0))
    win = (*eco[:3], Step("buy", farm, (116.0, 148.0)), Step("eco", what=g.eco_set, income=260.0))
    plans = {}
    for name, e, rnd in (("P2", eco, 2), ("P2e", win, 2), ("os11", win, 3)):
        plans[name] = Plan(e, (Step("buy", app, (182.0, 148.0), round=rnd),))
    plans["os13"] = Plan((Step("buy", farm, (20.0, 20.0)), Step("eco", what=g.eco_set, income=260.0),
                          Step("upgrade", farm, (20.0, 20.0), 0, 1), Step("buy", farm, (116.0, 148.0)),
                          Step("upgrade", farm, (116.0, 148.0), 0, 1), Step("eco", what=g.eco_set, income=280.0)),
                         (Step("buy", app, (182.0, 148.0), round=3),))
    plans["os14"] = Plan((Step("buy", farm, (20.0, 20.0)), Step("eco", what=g.eco_set, income=270.0),
                          Step("upgrade", farm, (20.0, 20.0), 0, 1), Step("buy", farm, (116.0, 148.0)),
                          Step("upgrade", farm, (116.0, 148.0), 0, 1), Step("eco", what=g.eco_set, income=280.0)),
                         (Step("buy", app, (164.0, 196.0)), Step("upgrade", app, (164.0, 196.0), 1, 1, round=2)))
    plans["os15"] = Plan((*plans["os14"].economy[:-1], Step("eco", what=g.eco_set, income=300.0)),
                         plans["os14"].defence)
    plans["os9"] = Plan((Step("buy", farm, (116.0, 148.0)), Step("buy", farm, (220.0, 292.0)),
                         Step("buy", farm, (20.0, 20.0)), Step("upgrade", farm, (20.0, 20.0), 0, 1),
                         Step("eco", what=g.eco_set, income=260.0)))
    if a.rush:
        return rush(g, plans["P2"], a.rush)
    with S.pool(g) as ex:
        for (name, p), v in zip(plans.items(), ex.map(S._value, plans.values())):
            print(f"({name}) {v[0]:.0f} {S.words(p)}; {v[2]} s, {v[3]} forks", flush=True)
            for x in v[1]:
                print(f"    {x['name']} {x['rush']}: rounds {x['rounds']}, {x['lost']} lost, lives at round ends "
                      f"{x['lives']}, eco mean "
                      f"{x['eco']} (first {x['eco_first']}, last {x['eco_last']}), {x['terms']}, bought {x['bought']}"
                      f"\n      he: bought {x['his_bought']}, sends {x['his']} at {x['his_sends']}, lives lost "
                      f"{x['his_lost']}; the saver {x['saver']}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
