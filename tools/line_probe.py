"""The plan search's value (``ladder_lib.search``, :meth:`Game.value`) of fixed plans on map sides, round 1 (the
horizon: round 3's end): (P2) [farm at (20,20), farm 1/0, farm 2/0, eco to 270] [Apprentice at (182,148) by
round 2]; (P2e) [farm at (20,20), farm 1/0, farm 2/0, farm at (116,148), eco to 260] [Apprentice at (182,148) by
round 2]; (os11) that with the Apprentice by round 3; (os13) [farm at (20,20), eco to 260, farm 1/0, farm at
(116,148), its 1/0, eco to 280] [Apprentice at (182,148) by round 3]; (os14) [farm at (20,20), eco to 270, farm 1/0,
farm at (116,148), its 1/0, eco to 280] [Apprentice at (164,196), its 0/1 by round 2]; (os9) [farm at (116,148),
farm at (220,292), farm at (20,20), farm 1/0, eco to 260] []. ``--shape``: only the plan ``plan_vs_pros.shape``
builds for the side (S1, the Apprentice spot ``--apprentice``); ``--shape both``: S1 and the fixed plans. Each
printed with the side's spot table, its three games, his purchases and sends in them; the map sides run ``--procs``
at a time (one process each). Then per side one table row and the flags: an exception, a round at the fail-safe
(``spot_facts.recorded_rounds``), a round more than 15% from the map's recorded median (all records of the map), his
lives lost, a rush budget under $800 or over $2,500, our side dead, a value over 8 s. ``--profile``: cProfile of the
valuations and the ticks every Rollout steps per plan; ``--dump``: per side and plan the value, forks and games as
JSON (no times). ``--rush B``: on the first map side, P2's round-3 rushes of budget B (:func:`rush`).
``--k K`` (> 1): the value of round K (horizon: round K+2's end) of S1 (with ``--shape``), with ``both`` also P2,
and with ``--prefix FILE`` (a search result, or a plan file of ``decision_core/plans``: its plan of the side;
without it S1 is the prefix) the prefix, each with two economy items (:func:`plus2`), and the prefix's items
bought by round K's start with its next two (:func:`next2`, named prefix next2); ``--seed FILE``: also another map side's result moved here as ``search-one --seed``
values it (named seed); ``--jitter``: in place of those plans, at K = 1 the ``--prefix`` plan (named win) and P2,
at K > 1 prefix+2, each with its variants (:func:`jitter`: spots moved 1-2 px, eco targets one step up and down) and
their spread (:func:`spread`: value, each game's economy, dollars per tick of round length); ``--plans FILE ...``
(K = 1): also each search result's plan, named by its ladder version; ``--flat``: each game's end board stepped on
1,200 ticks with no action, its economy every 60 ticks (range, the terms at its lowest and highest);
per rush game also the sends taken from the rush round's start and their dollars against what BlueGroup1 would
land (:func:`traced`), flagged against the recorded median (:func:`rush_refs`, its table printed first). ``--why``: the first plan only, each round's last seen fields.

    PYTHONHASHSEED=0 python3 "<main>/tools/venv_run.py" "<worktree>" tools/line_probe.py [--map M ...] [--side S ...]
        [--shape [both] --apprentice measured|first] [--procs 3] [--profile] [--dump FILE] [--rush B]
        [--k K [--prefix FILE] [--why]] [--seed FILE]

Without ``--map``: every map of the ladder seats; without ``--side``: both; a side with no recorded seat
(``plan_vs_pros.seats``) is skipped.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import re
import statistics
import sys
import time
import traceback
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

    said, cands = g.rush(base, budget)
    sched = cands[0]["sched"]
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


def fixed(g) -> dict:
    from bloonsim.decision_core.plan import Plan, Step

    farm, app = "BananaFarm", "MonkeyApprentice"
    eco = (Step("buy", farm, (20.0, 20.0)), Step("upgrade", farm, (20.0, 20.0), 0, 1),
           Step("upgrade", farm, (20.0, 20.0), 0, 2), Step("eco", income=270.0))
    win = (*eco[:3], Step("buy", farm, (116.0, 148.0)), Step("eco", income=260.0))
    plans = {}
    for name, e, rnd in (("P2", eco, 2), ("P2e", win, 2), ("os11", win, 3)):
        plans[name] = Plan(e, (Step("buy", app, (182.0, 148.0), round=rnd),))
    plans["os13"] = Plan((Step("buy", farm, (20.0, 20.0)), Step("eco", income=260.0),
                          Step("upgrade", farm, (20.0, 20.0), 0, 1), Step("buy", farm, (116.0, 148.0)),
                          Step("upgrade", farm, (116.0, 148.0), 0, 1), Step("eco", income=280.0)),
                         (Step("buy", app, (182.0, 148.0), round=3),))
    plans["os14"] = Plan((Step("buy", farm, (20.0, 20.0)), Step("eco", income=270.0),
                          Step("upgrade", farm, (20.0, 20.0), 0, 1), Step("buy", farm, (116.0, 148.0)),
                          Step("upgrade", farm, (116.0, 148.0), 0, 1), Step("eco", income=280.0)),
                         (Step("buy", app, (164.0, 196.0)), Step("upgrade", app, (164.0, 196.0), 1, 1, round=2)))
    plans["os15"] = Plan((*plans["os14"].economy[:-1], Step("eco", income=300.0)),
                         plans["os14"].defence)
    plans["os9"] = Plan((Step("buy", farm, (116.0, 148.0)), Step("buy", farm, (220.0, 292.0)),
                         Step("buy", farm, (20.0, 20.0)), Step("upgrade", farm, (20.0, 20.0), 0, 1),
                         Step("eco", income=260.0)))
    a164 = Step("buy", app, (164.0, 196.0), round=2)
    plans["os16"] = Plan((Step("buy", farm, (20.0, 20.0)), Step("eco", income=260.0),
                          Step("upgrade", farm, (20.0, 20.0), 0, 1), Step("buy", farm, (220.0, 292.0)),
                          Step("eco", income=270.0), Step("upgrade", farm, (220.0, 292.0), 0, 1),
                          Step("eco", income=290.0)),
                         (Step("buy", app, (164.0, 196.0), round=3), Step("upgrade", app, (164.0, 196.0), 1, 1, round=2)))
    plans["os17"] = Plan((Step("buy", farm, (20.0, 20.0)), Step("eco", income=260.0),
                          Step("upgrade", farm, (20.0, 20.0), 0, 1), Step("upgrade", farm, (20.0, 20.0), 0, 2),
                          Step("eco", income=310.0), Step("buy", farm, (220.0, 292.0))),
                         (a164, Step("upgrade", app, (164.0, 196.0), 1, 1)))
    plans["os18"] = Plan((*plans["os17"].economy[:4], Step("eco", income=320.0)), plans["os17"].defence)
    return plans


_REFS: dict = {}


def rush_refs() -> dict:
    """The recorded sender-rounds of $1,000 or more of sends per round 3-20 (``pressure_facts.refs``), once a
    process."""
    if not _REFS:
        import pressure_facts as PF

        _REFS.update(PF.refs())
    return _REFS


def game(mp: str, side: str, k: int = 1, prefix=None):
    from bloonsim.decision_core.plan import Plan

    from ladder_lib import search as S
    from ladder_lib.params import LadderParams

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        g = S.Game(mp, side, k, LadderParams(), prefix or Plan())
        g.setup()
    g.said = out.getvalue().strip()
    return g


def plus2(g, plan):
    """``plan`` with two economy items after its own: a farm at its first free spot (``search.free``), an eco item
    (``search.eco_item``)."""
    from bloonsim.decision_core.plan import Plan, Step

    from ladder_lib import search as S

    farm = next(t for t in g.src.place_types if t in g.src.eco)
    spot = S.free(g, plan, farm)
    eco = (*plan.economy, *(() if spot is None else (Step("buy", farm, spot),)))
    return Plan(S.eco_item(g, eco, len(eco)), plan.defence)


def mirrored(g, d):
    """(the seed ``d`` moved to the left side (``search.seeded`` on the left's table) passed through
    ``search.other_side`` to ``g``'s side, the lines: whether the map has a stored transform; per tower its left
    spot and table index, its mirrored point, its spot here and how far ``other_side`` moved it, the index of this
    side's table spot nearest the mirrored point and its distance; the items left out)."""
    import math

    from ladder_lib import search as S
    from ladder_lib.params import LadderParams

    with contextlib.redirect_stdout(io.StringIO()):
        gl = S.Game(g.map, "left", 1, LadderParams())
    left = S.seeded(gl, d)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        plan, _moves = S.other_side(g.map, "left", g.side, left)
    lines = [f"mirror: stored transform {S.mirrored(g.map)}"]
    here = [s for s in plan.all if s.kind == "buy"]
    buys = [s for s in left.all if s.kind == "buy"]
    n: dict = {}
    for b, s in enumerate(buys):
        i = n.setdefault(s.tower, 0)
        n[s.tower] += 1
        p = S.mirror(g.gd, g.map, "left", g.side, *s.spot)
        # other_side keeps the order: the b-th buy here when none is left out, else the nearest of its type
        q = here[b].spot if len(here) == len(buys) else next(
            (x.spot for x in here if x.tower == s.tower and p is not None and math.dist(x.spot, p) < 60), None)
        tab = [tuple(r[:2]) for r in g.src.spots.get(s.tower) or ()]
        j = min(range(len(tab)), key=lambda j: math.dist(tab[j], p)) if tab and p is not None else None
        lines.append(f"  {s.tower} left {s.spot[0]:.0f},{s.spot[1]:.0f} (left table index {i}) -> mirrored "
                     + ("none" if p is None else f"{p[0]:.1f},{p[1]:.1f}") + " -> here "
                     + ("left out" if q is None else f"{q[0]:.1f},{q[1]:.1f} (moved {math.dist(p, q):.1f} px)")
                     + ("" if j is None else f"; this side's table: nearest index {j} at {math.dist(tab[j], p):.1f} px"
                        f" ({'the same index' if j == i else 'another index'})"))
    left_out = len(left.all) - len(plan.all)
    lines.append(f"  items left out: {left_out}" + (f" ({buf.getvalue().strip()})" if buf.getvalue().strip() else ""))
    return plan, "\n".join(lines)


def jitter(g, plans: dict) -> dict:
    """``--jitter``: each plan, then its variants: each jittered tower (K = 1: the first buy of each list; K > 1:
    the buys not in the prefix, ``g.prev``) moved by 1 and 2 pixels in each direction (its upgrades with it), and
    the jittered eco items (K = 1: all; K > 1: those not in the prefix) one ``ECO_STEP`` up and down."""
    import dataclasses

    from bloonsim.decision_core.plan import Plan

    from ladder_lib import search as S

    out = {}
    for name, p in plans.items():
        out[name] = p
        new = [s for s in p.all if g.k == 1 or s not in g.prev.all]
        buys = [next(s for s in lst if s.kind == "buy") for lst in (p.economy, p.defence)
                if any(s.kind == "buy" for s in lst)] if g.k == 1 else [s for s in new if s.kind == "buy"]
        for b in buys:
            for dx, dy in ((1, 0), (2, 0), (-1, 0), (-2, 0), (0, 1), (0, 2), (0, -1), (0, -2)):
                out[f"{name} {b.tower[:6]} {dx:+d},{dy:+d}"] = S.move(p, (b.tower, b.spot),
                                                                         (b.spot[0] + dx, b.spot[1] + dy))
        for d in (S.ECO_STEP, -S.ECO_STEP):
            f = lambda s: dataclasses.replace(s, income=s.income + d) if s.kind == "eco" and s in new else s  # noqa: E731
            out[f"{name} eco {d:+.0f}"] = Plan(tuple(map(f, p.economy)), p.defence)
    return out


def spread(plans: list, k: int) -> str:
    """``--jitter``'s summary per plan and its variants: per variant the value and per game its economy, lives lost
    and round lengths; the spread (min, max, standard deviation) of the value and each game's economy (variants
    with a life past the spare or dead left out); per game the economy against the ticks to round K+2's end
    and to the game's end (dollars per tick, correlation)."""
    def st(xs):
        return f"min {min(xs):.0f} max {max(xs):.0f} range {max(xs) - min(xs):.0f} sd {statistics.pstdev(xs):.0f}" \
            if xs else "-"

    by: dict = {}
    for name, v, _w, _s, _f, games in plans:
        by.setdefault(name.split(" ")[0], []).append((name, v, games))
    out = []
    for base, rows in by.items():
        out += [f"\n### {base} and {len(rows) - 1} variants (K={k})",
                "| plan | value | " + " | ".join(f"{x['name']}: eco, lost, rounds" for x in rows[0][2]) + " |",
                "|---|---|" + "---|" * len(rows[0][2])]
        out += [f"| {n} | {v:.0f} | " + " | ".join(f"{x['eco']:.0f}, {x['lost']}, {'/'.join(map(str, x['rounds']))}"
                                                  for x in gs) + " |" for n, v, gs in rows]
        out.append(f"value ({sum(v > -1e6 for _n, v, _g in rows)} of {len(rows)} within the spare): "
                   f"{st([v for _n, v, _g in rows if v > -1e6])}")
        ok = [(n, v, gs) for n, v, gs in rows if not any(x["dead"] for x in gs)]  # the games' stats: alive
        out.append(f"mean of the three games' economy ({len(ok)} alive): "
                   f"{st([statistics.mean(x['eco'] for x in gs) for _n, _v, gs in ok])}")
        for j, x0 in enumerate(rows[0][2]):
            ecos, ticks = [gs[j]["eco"] for _n, _v, gs in ok], [sum(gs[j]["rounds"]) for _n, _v, gs in ok]
            ends = [gs[j]["tick"] for _n, _v, gs in ok]
            line = f"{x0['name']}: eco {st(ecos)}; ticks to r{k + 2}'s end {st(ticks)}"
            for what, xs in ((f"r{k + 2}'s end", ticks), ("the game's end tick", ends)):
                if len(set(xs)) > 1:
                    sl = statistics.linear_regression(xs, ecos).slope
                    line += f"; ${sl:.2f} per tick of {what} (r {statistics.correlation(xs, ecos):.2f})"
            out.append(line + f"; the game's end tick {st(ends)}")
    return "\n".join(out)


def next2(g):
    """The prefix's items bought by round K's start (``g.frozen``) and its next two (economy, then defence); fewer
    than two left: those and :func:`plus2`'s two."""
    from bloonsim.decision_core.plan import Plan

    (ne, nd), pe, pd = g.frozen, g.prev.economy, g.prev.defence
    take = ([(0, s) for s in pe[ne:]] + [(1, s) for s in pd[nd:]])[:2]
    p = Plan(pe[:ne] + tuple(s for w, s in take if w == 0), pd[:nd] + tuple(s for w, s in take if w == 1))
    return p if len(take) == 2 else plus2(g, p)


def parted(S, R) -> None:
    """``--parts``: ``Game.value``, ``Game.credit``, ``Game.end`` and ``react.defend`` wrapped. Each value game's end
    also carries ``parts``: ``plan.economy``'s terms at the end (cash, sale values, bananas on the ground, income x
    the payouts to the horizon tick H, ``FARM_COLLECT`` x (drops left this round + their rate x the whole rounds
    before the horizon round)), the credit (the first open economy item, its cost, the cash, the share, the credit),
    and our accepted purchases, sales and eco sends with their ticks, each marked ``R`` when an outermost
    ``react.defend`` call of ours in the last 120 ticks returned an answer holding that action (its label beside it),
    else ``P`` (the plan's executor)."""
    from collections import Counter

    from bloonsim.decision_core import plan as P
    from bloonsim.economy.ledger import farm_left, farm_rate
    from bloonsim.economy.sells import ECO_TOWERS
    from bloonsim.engine.collectables import collectables_of

    value0, credit0, end0, defend0 = S.Game.value, S.Game.credit, S.Game.end, R.defend
    recs, depth = [], [0]

    def defend(state, me, *a, **kw):
        depth[0] += 1
        try:
            x = defend0(state, me, *a, **kw)
        finally:
            depth[0] -= 1
        if x is not None and depth[0] == 0 and int(me) == S.ME:
            recs.append((int(round(float(state.time) * 60.0)), x.label, tuple(x.actions)))
        return x

    def value(self, plan):
        del recs[:]
        return value0(self, plan)

    def credit(self, r, plan, dropped):
        rows = []
        c = credit0(self, r, plan, dropped, rows)
        self._credit = dict(item=" + ".join(f"[{P.words(plan, i)} ${cost:.0f} t_i {t} x {f:.3f} of gain {g:.0f}"
                                            f" = {max(0.0, g * f):.0f}]" for i, cost, t, _h, f, g in rows) or None,
                            cost=round(sum(x[1] for x in rows), 1), ccash=round(float(r.cash(S.ME)), 1),
                            share=f"H {rows[0][3]}" if rows else "-", credit=round(c, 1))
        return c

    def end(self, g, name, *a):
        d = end0(self, g, name, *a)
        if not name:  # the saver's game
            return d
        ms, gd, me = g.state, self.gd, S.ME
        pl = ms.players[me]
        tw = [t for t in ms.sides[me].towers.values() if getattr(t, "kind", "tower") == "tower"]
        eco = [t for t in tw if t.type_name in ECO_TOWERS]
        farms = [(str(t.type_name), tuple(t.upgrade_seq).count(0), tuple(t.upgrade_seq).count(1)) for t in eco]
        rnd = max(1, P.clock(ms)[0])
        e = max(P.END_ROUND, rnd + P.MIN_ROUNDS_LEFT)
        tick = int(round(float(ms.time) * 60.0))
        n = P.payouts(gd, float(pl.income_timer), max(0, P.horizon(gd, rnd) - tick))
        left, rate = farm_left(gd, eco), farm_rate(gd, farms)
        pt = dict(cash=round(float(pl.cash), 1), sale=round(sum(R._sale(t, ms, me, gd) for t in tw), 1),
                  ground=round(sum(float(c.value) * float(c.money_multiplier) for c in collectables_of(ms.sides[me], me)), 1),
                  income=float(pl.income), payouts=n, income_term=round(float(pl.income) * n, 1),
                  farm_left=round(left, 1), farm_rate=round(rate, 1), farm_rounds=e - 1 - rnd,
                  farm_term=round(P.FARM_COLLECT * (left + rate * (e - 1 - rnd)), 1),
                  reading=round(self.eco(g), 1), **getattr(self, "_credit", {}))
        ids, buys = {}, []
        for x in ms.action_results:
            if int(x.player) != me or not x.accepted:
                continue
            k = type(x.action).__name__
            if k == "PlaceTower":
                ids[(x.info or {}).get("tower_id")] = (x.action.tower, x.action.x, x.action.y)
                w = f"{P.NAMES.get(x.action.tower, x.action.tower)} at {x.action.x:.1f},{x.action.y:.1f}"
            elif k == "UpgradeTower":
                ty, tx, tyy = ids.get(x.action.tower_id, ("?", 0, 0))
                w = f"{P.NAMES.get(ty, ty)} {tx:.0f},{tyy:.0f} p{x.action.path}"
            elif k == "SellTower":
                ty, tx, tyy = ids.get(x.action.tower_id, ("?", 0, 0))
                w = f"SELL {P.NAMES.get(ty, ty)} {tx:.0f},{tyy:.0f}"
            elif k == "SendBloons":
                w = f"eco {x.action.bloonset}"
            elif k == "ActivatePower":
                w = f"POWER {x.action.power}"
            else:
                continue
            why = next((lab for t, lab, acts in reversed(recs) if t <= int(x.tick) <= t + 120 and x.action in acts), None)
            line = f"t{int(x.tick)} {'R' if why is not None or k == 'SellTower' else 'P'} {w}" \
                + (f" [{why}]" if why else "")
            if buys and buys[-1][0] == line:  # the sends of one tick as one entry
                buys[-1][1] += 1
            else:
                buys.append([line, 1])
        d["parts"] = dict(pt, buys=[w + (f" x{n}" if n > 1 else "") for w, n in buys],
                          his=dict(Counter(s for _t, s, _c in d.get("his_sent", ()))))
        return d

    S.Game.value, S.Game.credit, S.Game.end, R.defend = value, credit, end, defend


def traced(S, info: list, flat: bool = False) -> None:
    """``Game.end`` and ``Game.rush`` wrapped: a game's end also carries his income and every send of his taken
    (tick, set, cost), and with ``flat`` its end board stepped on 1,200 ticks with no action of either player (no
    think, no purchase), its economy every 60 ticks ((tick, economy, terms) in ``flat``); a rush also records the rush round's start tick, the budget and its candidates (tag, words,
    sends the queue takes, their dollars, lives on the standing board) (in ``info``, in call order)."""
    from bloonsim.decision_core import plan as P

    end0, rush0 = S.Game.end, S.Game.rush

    def end(self, g, name, *a):
        d = end0(self, g, name, *a)
        if flat and name:  # the end board stepped on, our bananas collected each tick, no other action
            from bloonsim.decision_core.react import bananas
            from bloonsim.match.actions import CollectAt

            h, d["flat"] = g.clone(), []
            for i in range(1201):
                if i % 60 == 0:
                    d["flat"].append((int(h.tick), round(self.eco(h), 1), self.terms(h)))
                for x, y in bananas(h.state, S.ME):
                    h.submit(S.ME, CollectAt(x, y))
                h.step(1)
        d["his_inc"] = float(g.income(S.HIM))
        d["his_sent"] = [(int(x.tick), str(x.action.bloonset), float((x.info or {}).get("cost", 0)))
                         for x in g.state.action_results if int(x.player) == S.HIM and x.accepted
                         and type(x.action).__name__ == "SendBloons"]
        return d

    def rush(self, b, budget):
        said, cands = rush0(self, b, budget)
        info.append(dict(start=int(b.tick) - P.clock(b.state)[1], budget=budget,
                         cands=[(c["tag"], c["words"], c["taken"], c["dollars"], c["lives"]) for c in cands]))
        return said, cands

    S.Game.end, S.Game.rush = end, rush


def clocked(S, seen: dict) -> None:
    """``--why``: ``Game.fwd`` wrapped. (a) Until the first chunk that goes back in time (the value game's common
    start played), after every ``react.run`` chunk (its ``answer``, so a call that crosses a round is seen inside
    it), a line whenever the round flow changes: tick (ticks into the round), per field (natural waves all spawned,
    natural bloons alive, completed at +ticks), the host's completion and the guest message's arrival (+ticks), the
    round timers (round, reason, 30-tick periods left), the round messages in flight (kind, deliver tick)
    (``seen["log"]``). (b) Every call that ends in a later round than it began: (round before, ticks asked, ticks
    into the new round at its end) (``seen["cross"]``)."""
    from bloonsim.decision_core import plan as P

    fwd0 = S.Game.fwd
    seen.update(log=[], cross=[], last=None, t=-1, stop=False)

    def tk(st, x):
        return None if x is None else int(round(float(x) * 60)) - int(round(float(st.round.round_started_at) * 60))

    def rec(q, _n):
        st, t = q.state, int(q.tick)
        if seen["stop"] or t < seen["t"]:
            seen["stop"] = True
            return
        seen["t"] = t
        row = (int(st.round.current or 0),
               tuple((all(w.finished for w in sd.spawner.natural_waves), int(sd.round.natural_alive) > 0,
                      tk(st, sd.round.completed_at)) for sd in st.sides),
               tk(st, st.round.host_completed_at), tk(st, st.round.guest_completed_at),
               tuple(sorted((int(x.round), str(x.reason)) for x in st.round.timers)),
               tuple(sorted((str(m.kind), m.deliver_at, m.posted_tick) for m in st.network if "round" in str(m.kind))))
        if row != seen["last"]:
            seen["last"] = row
            alive = [int(sd.round.natural_alive) for sd in st.sides]
            left = [(int(x.round), str(x.reason), round((float(x.threshold) - float(x.elapsed)) * 60))
                    for x in st.round.timers]
            seen["log"].append(f"t{t} (+{P.clock(st)[1]}) r{row[0]} fields (spawned, alive, completed) "
                               f"{[(a, n, c) for (a, _b, c), n in zip(row[1], alive)]} host done {row[2]} "
                               f"guest msg {row[3]} timers (round, reason, ticks left) {left} msgs {row[5]}")

    def fwd(self, r, ticks, **kw):
        r0 = int(r.round)
        if not seen["stop"]:
            a0 = kw.get("answer")
            kw = dict(kw, answer=(lambda q, n: (rec(q, n), a0(q, n))) if a0 else rec)
        out = fwd0(self, r, ticks, **kw)
        if int(out.round) > r0:
            seen["cross"].append((r0, int(ticks), P.clock(out.state)[1]))
        return out

    S.Game.fwd = fwd


def bled(S, R, seen: dict) -> None:
    """``--bleed``: the first plan's common start (``Game.lead``) and stream game recorded (the peer's rounds, the
    saver's game and the rush games are not): after every ``react.run`` chunk of ``Game.fwd`` (tick, round, our
    lives, cash, the bloons that leaked on our side in it (type, RBE, sent), our accepted actions in it)
    (``seen["chunks"]``); every ``react.defend`` think of ours (tick, round, lives, cash, our towers, its rows, the
    answer) (``seen["thinks"]``)."""
    from bloonsim.decision_core import plan as P

    seen.update(phase=None, chunks=[], thinks=[], t=-1, done=False, ids=set())
    me = S.ME
    fwd0, lead0, saver0, rush0, value0, peer0, defend0 = (S.Game.fwd, S.Game.lead, S.Game.saver, S.Game.rush,
                                                          S.Game.value, S.Game.peer, R.defend)

    def on() -> bool:
        return not seen["done"] and seen["phase"] in ("lead", "stream")

    def towers(st) -> list:
        return [f"{t.type_name} {'/'.join(str(tuple(t.upgrade_seq).count(p)) for p in (0, 1))} at {float(t.x):.0f},"
                f"{float(t.y):.0f}" for _i, t in sorted(st.sides[me].towers.items())
                if getattr(t, "kind", "tower") == "tower"]

    def chunk(q, _n) -> None:
        st, t = q.state, int(q.tick)
        if t <= seen["t"]:
            return
        leaks, acts = [], []
        for e in reversed(st.events.events):
            if int(getattr(e, "tick", 0) or 0) < seen["t"] - 60:  # a margin: events need not be in tick order
                break
            k, d = getattr(e, "kind", ""), getattr(e, "data", None) or {}
            key = (int(e.tick), d.get("id"))
            if str(getattr(k, "value", k)) == "bloon_leaked" and getattr(e, "side", None) == me and key not in seen["ids"]:
                seen["ids"].add(key)
                leaks.append((int(e.tick), str(d.get("type")), int(d.get("rbe") or 0), bool(d.get("sent"))))
        for x in reversed(st.action_results):
            if int(x.tick) <= seen["t"]:
                break
            if int(x.player) == me and x.accepted and type(x.action).__name__ != "CollectAt":
                a = x.action
                acts.append(f"t{int(x.tick)} {type(a).__name__} "
                            + str(getattr(a, "tower", None) or getattr(a, "bloonset", None) or getattr(a, "tower_id", ""))
                            + (f" path {a.path}" if hasattr(a, "path") else "")
                            + (f" ${float(x.info['cost']):.0f}" if "cost" in (x.info or {}) else ""))
        seen["t"] = t
        seen["chunks"].append(dict(phase=seen["phase"], tick=t, round=int(q.round), into=P.clock(st)[1],
                                   lives=int(st.players[me].lives), cash=round(float(st.players[me].cash)),
                                   leaks=sorted(leaks), acts=acts[::-1]))

    def fwd(self, r, ticks, **kw):
        if on():
            a0 = kw.get("answer")
            kw = dict(kw, answer=(lambda q, n: (chunk(q, n), a0(q, n))) if a0 else chunk)
        return fwd0(self, r, ticks, **kw)

    def phased(f, name, after=None):
        def g(self, *a, **kw):
            was = seen["phase"]
            seen["phase"] = name
            try:
                return f(self, *a, **kw)
            finally:
                seen["phase"] = was if after is None else after
        return g

    def value(self, plan):
        try:
            return value0(self, plan)
        finally:
            seen["done"] = True

    def defend(state, me_, gd, tw, steps, sold, rows, *a, **kw):
        out = defend0(state, me_, gd, tw, steps, sold, rows, *a, **kw)
        if on() and int(me_) == me:
            seen["thinks"].append(dict(phase=seen["phase"], tick=int(state.tick), round=P.clock(state)[0],
                                       into=P.clock(state)[1], lives=int(state.players[me].lives),
                                       cash=round(float(state.players[me].cash)), towers=towers(state),
                                       rows=[dict(r) for r in rows], answer=None if out is None else out.label,
                                       hush=kw.get("hush")))
        return out

    S.Game.fwd, S.Game.lead, S.Game.peer, R.defend = fwd, phased(lead0, "lead"), phased(peer0, "peer"), defend
    S.Game.saver = phased(saver0, "saver", "stream")  # the value games go on after the saver: the stream first
    S.Game.rush, S.Game.value = phased(rush0, "rush", "rush"), value


def bleed_report(seen: dict) -> list[str]:
    """``--bleed``'s events: lives falls of the recorded chunks grouped within 120 ticks; per event its round,
    ticks, lives before / after, what leaked (type x RBE, sent or natural), cash at its start and 300 ticks
    before, our towers, our actions in the 900 ticks before it; then every think from 900 ticks before it to its
    end that did not find the position holding with no lives lost (base fork lost and state, each answer row,
    the answer taken)."""
    ch, th = seen["chunks"], seen["thinks"]
    evs, prev = [], None
    for i, c in enumerate(ch):
        before = ch[i - 1]["lives"] if i else c["lives"]
        if c["lives"] < before:
            if prev is not None and c["tick"] - evs[-1]["end"] <= 120:
                evs[-1].update(end=c["tick"], after=c["lives"], leaks=evs[-1]["leaks"] + c["leaks"])
            else:
                evs.append(dict(start=ch[i - 1]["tick"], end=c["tick"], before=before, after=c["lives"],
                                leaks=list(c["leaks"]), round=c["round"], phase=c["phase"], into=c["into"]))
            prev = c
    out = [f"chunks {len(ch)}, thinks {len(th)}; lives at round starts "
           + ", ".join(f"r{c['round']} {c['lives']}" for i, c in enumerate(ch) if i and c["round"] != ch[i - 1]["round"])]
    for e in evs:
        at = lambda t: min(ch, key=lambda c: abs(c["tick"] - t))  # noqa: E731
        kinds: dict = {}
        for _t, typ, rbe, sent in e["leaks"]:
            k = f"{typ}{' (sent)' if sent else ''}"
            kinds[k] = (kinds.get(k, (0, 0))[0] + 1, kinds.get(k, (0, 0))[1] + rbe)
        acts = [a for c in ch if e["start"] - 900 < c["tick"] <= e["end"] for a in c["acts"]]
        tw = [t for t in th if t["tick"] <= e["start"]]
        out.append(f"\n### {e['phase']} r{e['round']} t{e['start']}-{e['end']} (+{e['into']}): lives {e['before']} -> "
                   f"{e['after']} (-{e['before'] - e['after']}); leaked "
                   + (", ".join(f"{k} x{n} (RBE {r})" for k, (n, r) in kinds.items()) or "no leak event read")
                   + f"; cash {at(e['start'])['cash']} (300 ticks before: {at(e['start'] - 300)['cash']}); towers "
                   + ("; ".join(tw[-1]["towers"]) if tw else "-") + "\n  our actions from 900 ticks before: "
                   + ("; ".join(acts) or "none"))
        for t in th:
            if e["start"] - 900 <= t["tick"] <= e["end"] and not (t["rows"] and t["rows"][0].get("lost") == 0):
                out.append(f"  think t{t['tick']} r{t['round']}+{t['into']} lives {t['lives']} cash {t['cash']} -> "
                           f"{t['answer']}: " + " | ".join(
                               f"{r.get('what')}: lost {r.get('lost', '-')} {r.get('state')}"
                               + (f" ${r['cost']:.0f}" if r.get("cost") is not None else "") for r in t["rows"]))
    return out


def streamed(g, plan, upto: int) -> dict:
    """``--stream-to R``: ``plan`` in one stream game from the match's start to round ``upto``'s end (the start of
    round ``upto`` + 1): our plan and the reaction as in the value games (``Game.fwd``), he the eco peer every round
    (``Game.eco_step`` his plan, his own defence; no rush). Its ``plan.economy`` there (no credit), the tick, our
    lives lost, each economy item done with the tick it was first seen done (checked after every ``CHUNK`` call)."""
    from bloonsim.decision_core import plan as P

    from ladder_lib import search as S

    lives0, line = int(g.start.lives(S.ME)), dict(dropped=set(), hush=-1)
    r, seen = g.play(g.start.clone(), 1, plan, True, line=line), {}
    while not r.over and int(r.round) <= upto:
        m = int(r.round) + 1
        kw = dict(steps=plan, line=line, rival=(P.Plan(g.eco_step(r, S.HIM), ()), True), until_round=m)
        while not r.over and int(r.round) < m:
            r = g.fwd(r, S.CHUNK, **kw)
            for i in range(len(plan.economy)):
                if i not in seen and P.done(plan, i, r.state, S.ME, line["dropped"]):
                    seen[i] = int(r.tick)
    return dict(eco=round(g.eco(r), 1), tick=int(r.tick), round=int(r.round), lost=lives0 - int(r.lives(S.ME)),
                dead=bool(r.over), bought=[(P.words(plan, i), t) for i, t in sorted(seen.items(), key=lambda x: x[1])],
                items=len(plan.economy), terms=g.terms(r))


def task(job: tuple) -> dict:
    """One map side: its plans' values, (name, value, plan words, seconds, forks, games) each, or the exception."""
    from bloonsim.decision_core import react as R

    import plan_vs_pros as PV
    from ladder_lib import search as S

    mp, side, shape, where, profile, k, prefix, why, seed, mirror, bleed, jit, files, flat, pt, st = job
    out = {"map": mp, "side": side, "k": k, "plans": []}
    try:
        t0 = time.perf_counter()
        if bleed:  # before the game: its setup plays the common start to round K
            out["bleed"] = {}
            bled(S, R, out["bleed"])
        pre = None
        if prefix:
            import json

            d = json.loads(Path(prefix).read_text(encoding="utf-8"))
            pre = S.plan_of(d["steps"][side] if "steps" in d else d[side])
        # round K > 1 with no prefix given: S1's, so the value games' saved start is S1's position at round K
        g = game(mp, side, k, pre if pre is not None or k == 1 else PV.shape(mp, side, 1, where, {}))
        out["peer"] = g.said
        out["spots"] = "; ".join(f"{t} " + " ".join(f"{s[0]:.0f},{s[1]:.0f}" for s in v)
                                 for t, v in g.src.spots.items())
        if k == 1:
            plans = {f"S1-{where}": PV.shape(mp, side, 1, where, {})} if shape else {} if seed else fixed(g)
            if shape == "both":
                plans.update(fixed(g))
        else:  # round K: each plan with two economy items (plus2)
            plans = {"S1+2": plus2(g, PV.shape(mp, side, 1, where, {}))} if shape else {}
            if shape == "both":
                plans["P2+2"] = plus2(g, fixed(g)["P2"])
            if pre is not None:
                plans["prefix"] = g.prev
                plans["prefix+2"] = plus2(g, g.prev)
                plans["prefix next2"] = next2(g)
                plans["prefix"] = g.prev
        if seed:  # as search-one --seed's first stage values it
            import json

            d = json.loads(Path(seed).read_text(encoding="utf-8"))
            plans["seed"] = S.after_base(g, S.seeded(g, d))
            if mirror and side != "left":
                plans["mirrored"], out["mirror"] = mirrored(g, d)
        if k == 1 and files:  # each a search result: its plan of the side, named by its ladder version
            import json

            for f in files:
                parts = Path(f).parts
                name = parts[parts.index("ladder") + 1] if "ladder" in parts else Path(f).stem
                plans[name] = S.plan_of(json.loads(Path(f).read_text(encoding="utf-8"))["steps"][side])
        if jit:  # K = 1: the prefix (named win) and P2; K > 1: prefix+2; each with its variants
            plans = jitter(g, {"prefix+2": plans["prefix+2"]} if k > 1 else
                           {**({"win": pre} if pre is not None else {}), "P2": fixed(g)["P2"]})
        if pt or st:  # P2e, P2 (not with st), S1 (--shape) and each --plans plan, each with the search's nudges
            base = {"P2e": fixed(g)["P2e"], **({} if st else {"P2": fixed(g)["P2"]}),
                    **{n: p for n, p in plans.items() if n not in fixed(g)}}
            plans = {f"{n}{w}": q for n, p in base.items()
                     for w, q in zip(("", "+2x", "-2x", "+2y", "-2y"), [p, *S.nudges(g, p)])}
        if st:  # one stream game per plan to round st's end, no value games
            out["stream"] = []
            for name, p in plans.items():
                t = time.perf_counter()
                out["stream"].append(dict(name=name, words=S.words(p), **streamed(g, p, st),
                                          s=round(time.perf_counter() - t, 1)))
                print(f"STREAM {name} {out['stream'][-1]['eco']:.0f} ({out['stream'][-1]['s']} s)", file=sys.stderr,
                      flush=True)
            return out
        info: list = []
        traced(S, info, flat)
        if pt:
            parted(S, R)
        if why:
            seen: dict = {}
            clocked(S, seen)
            out["why"] = seen
        out["setup_s"] = round(time.perf_counter() - t0, 1)
        prof = ticks = None
        if profile:
            import cProfile

            from bloonsim.fast.rollout import Rollout

            prof, ticks, step = cProfile.Profile(), [0], Rollout.step

            def counted(self, n=1, **kw):  # the ticks every Rollout steps
                done = step(self, n, **kw)
                ticks[0] += done
                return done

            Rollout.step = counted
        for name, p in list(plans.items())[:1] if bleed else plans.items():
            t, n, n0 = time.perf_counter(), R.FORKS[0], ticks[0] if ticks else 0
            if prof:
                prof.enable()
            del info[:]
            v, games = g.value(p)
            if prof:
                prof.disable()
            for x, i in zip(games[1:], info):
                x["rinfo"] = i
            if why:
                out.setdefault("cross", []).append((name, list(seen["cross"])))
                del seen["cross"][:]
            out["plans"].append((name, v, S.words(p), round(time.perf_counter() - t, 1), R.FORKS[0] - n, games))
            if ticks:
                out.setdefault("ticks", []).append((name, ticks[0] - n0))
        if prof:
            import pstats

            for key in ("cumulative", "tottime"):
                s = io.StringIO()
                pstats.Stats(prof, stream=s).sort_stats(key).print_stats(25)
                out.setdefault("profile", []).append(s.getvalue())
    except Exception:  # noqa: BLE001 - reported per side
        out["error"] = traceback.format_exc()
    return out


_SHARE: dict = {}


def trace(job: tuple) -> tuple:
    """``--share``: plan ``i`` of the search's enumerated list on its map side valued with every ``Game.fwd`` call
    (the value games' 60-tick steps, the saver's included) recorded: (the engine state hash at the call's start,
    the hash of the plan's steps not done on that state (economy, defence), the ticks every Rollout stepped in the
    call, forks included); (i, value, forks, calls, the ticks stepped in all)."""
    from bloonsim.decision_core import plan as P
    from bloonsim.decision_core import react as R
    from bloonsim.fast.rollout import Rollout

    from ladder_lib import search as S

    mp, side, i = job
    if not _SHARE:
        g = game(mp, side)
        _SHARE["g"], _SHARE["plans"], _SHARE["ticks"] = g, [*S.candidates(g), g.prev], [0]
        step = Rollout.step

        def counted(self, n=1, **kw):
            done = step(self, n, **kw)
            _SHARE["ticks"][0] += done
            return done

        Rollout.step = counted
        fwd = S.Game.fwd

        def fwd_traced(self, r, ticks, **kw):
            st, pl = r.state, kw.get("steps") or P.Plan()
            rest = tuple(tuple(repr(pl.all[j]) for j in range(a, b) if not P.done(pl, j, st, S.ME))
                         for a, b in ((0, len(pl.economy)), (len(pl.economy), len(pl.all))))
            t0, h = _SHARE["ticks"][0], int(r.state_hash())
            out = fwd(self, r, ticks, **kw)
            _SHARE["calls"].append((h, rest, _SHARE["ticks"][0] - t0))
            return out

        S.Game.fwd = fwd_traced
    g, plan = _SHARE["g"], _SHARE["plans"][i]
    _SHARE["calls"], t0, n = [], _SHARE["ticks"][0], R.FORKS[0]
    v, _games = g.value(plan)
    return i, v, R.FORKS[0] - n, _SHARE["calls"], _SHARE["ticks"][0] - t0


def share(mp: str, side: str, n: int, procs: int) -> int:
    """``--share N``: the first ``N`` plans the search values on the map side (``search.candidates`` and the
    previous result, in the search's order), each traced (:func:`trace`); per plan, against the plans before it:
    the first call whose key is new, as a share of the plan's stepped ticks, and the ticks of the calls whose key
    was seen (a cache at the calls' starts would skip them), for two keys: (state hash) alone (an upper bound:
    a cache must also know the plan's later reads agree) and (state hash, the plan's steps not done)."""
    import multiprocessing

    from ladder_lib import search as S

    t0 = time.perf_counter()
    with multiprocessing.get_context("spawn").Pool(procs) as ex:
        n = min(n, len([*S.candidates(game(mp, side)), 0]))
        res = sorted(ex.imap_unordered(trace, [(mp, side, i) for i in range(n)]))
    print(f"{n} plans traced in {time.perf_counter() - t0:.0f} s", flush=True)
    for name, key in (("state", lambda c: c[0]), ("state + open steps", lambda c: (c[0], c[1]))):
        seen, firsts, saved, total, dup = set(), [], 0, 0, 0
        for _i, _v, _f, calls, ticks in res:
            ks = [key(c) for c in calls]
            new = next((j for j, k in enumerate(ks) if k not in seen), None)
            firsts.append(1.0 if new is None else sum(c[2] for c in calls[:new]) / max(1, ticks))
            saved += sum(c[2] for c, k in zip(calls, ks) if k in seen)
            total += ticks
            dup += new is None
            seen.update(ks)
        q = statistics.quantiles(firsts, n=10) if len(firsts) > 1 else firsts
        print(f"key {name}: saved {saved:,} of {total:,} ticks ({saved / max(1, total):.1%}); plans whose every call "
              f"was seen: {dup} of {len(res)}; the first new call at (share of the plan's ticks) deciles "
              + " ".join(f"{x:.2f}" for x in q) + f", mean {statistics.mean(firsts):.2f}", flush=True)
    return 0


def landed(x: dict) -> float:
    """The dollars of his sends taken in a rush game from the rush round's start."""
    i = x.get("rinfo")
    return 0.0 if i is None else sum(c for t, _s, c in x.get("his_sent", ()) if t >= i["start"])


def flags(res: dict, med: dict, fail: dict) -> list[str]:
    out = [f"exception: {res['error'].strip().splitlines()[-1]}"] if res.get("error") else []
    last = res["k"] + 2
    for name, _v, _w, secs, _f, games in res["plans"]:
        if secs > 10:
            out.append(f"{name}: value {secs} s")
        for x in games:
            i = x.get("rinfo")
            if i is None:
                continue
            rm, most = (rush_refs().get(last) or {}).get("median"), max(c[3] for c in i["cands"])
            if rm and most < 0.5 * min(rm, i["budget"]):
                out.append(f"{name} {x['name']}: the most dollars a candidate's queue takes ${most:,.0f}, under half "
                           f"the recorded r{last} median ${rm:,.0f} with ${i['budget']:,.0f} to spend")
        for i, x in enumerate(games):
            tag = f"{name} {x['name']}"
            for r, n in enumerate(x["rounds"], 1):
                if i and r < len(x["rounds"]):  # the rounds before the last are the games' common start
                    continue
                tag = f"{name} {x['name'] if r == len(x['rounds']) else 'every game'}"
                if r in fail and n >= fail[r] - 1:
                    out.append(f"{tag}: r{r} {n} ticks at the fail-safe {fail[r]}")
                if med.get(r) and abs(n - med[r]) > 0.15 * med[r]:
                    out.append(f"{tag}: r{r} {n} ticks vs the recorded median {med[r]:.0f} "
                               f"({(n - med[r]) / med[r]:+.0%})")
            if x["his_lost"]:
                out.append(f"{tag}: he lost {x['his_lost']} lives")
            m = re.search(r"budget (\d+)", x["rush"] or "")
            if m and res["k"] == 1 and not 800 <= int(m.group(1)) <= 2500:
                out.append(f"{tag}: rush budget ${m.group(1)}")
            if x["dead"]:
                out.append(f"{tag}: our side dead at t{x['tick']}")
    return out


def main() -> int:
    import multiprocessing

    from bloonsim.league import pool as P

    import plan_vs_pros as PV
    import spot_facts as SF

    ap = argparse.ArgumentParser()
    ap.add_argument("--map", nargs="*", default=None, help="default: every map of the ladder seats")
    ap.add_argument("--side", nargs="*", default=["left", "right"], choices=("left", "right"))
    ap.add_argument("--shape", nargs="?", const="only", default=None, choices=("only", "both"),
                    help="the S1 plan of plan_vs_pros.shape (only; both: and the fixed plans)")
    ap.add_argument("--apprentice", default="measured", choices=("measured", "first"))
    ap.add_argument("--profile", action="store_true", help="cProfile of the valuations, the ticks stepped per plan")
    ap.add_argument("--procs", type=int, default=3)
    ap.add_argument("--dump", default=None, help="per side and plan the value, forks and games as JSON (no times)")
    ap.add_argument("--rush", type=float, default=0.0, help="P2's round-3 rushes of this budget (rush())")
    ap.add_argument("--share", type=int, default=0, help="the first N plans the search values: shared work (share())")
    ap.add_argument("--k", type=int, default=1, help="the round valued (the horizon: round K+2's end); K > 1: "
                    "S1 (both: and P2, and the prefix) with two economy items (plus2)")
    ap.add_argument("--prefix", default=None, help="a search result JSON: its plan of the side is the prefix")
    ap.add_argument("--seed", default=None, help="a search result JSON of another map side: also its plan moved here "
                    "(search.seeded, after_base), named seed")
    ap.add_argument("--mirror", action="store_true", help="with --seed, on a side but left: also the seed moved to "
                    "the left side passed through search.other_side (named mirrored), its spots printed")
    ap.add_argument("--why", action="store_true", help="the first plan only, with each round's last fields (clocked)")
    ap.add_argument("--bleed", action="store_true", help="the first plan only: its common start and stream game's "
                    "lives falls with the thinks before each (bled, bleed_report)")
    ap.add_argument("--jitter", action="store_true", help="K = 1: the --prefix plan (win) and P2, K > 1: prefix+2, "
                    "each with spots moved 1-2 px and eco targets one step up and down (jitter()), and the spread")
    ap.add_argument("--plans", nargs="*", default=(), help="K = 1: also each search result's plan of the side, named "
                    "by its ladder version (the path part after ladder/)")
    ap.add_argument("--flat", action="store_true", help="each game's end board stepped on 1,200 ticks with no action, "
                    "its economy every 60 ticks (traced())")
    ap.add_argument("--parts", action="store_true", help="K = 1: P2e, P2, S1 (with --shape) and each --plans plan with the search's 4 "
                    "nudged variants; per game the economy reading in its terms, the credit, our purchases and "
                    "sends marked plan (P) or reaction (R), his sends (parted())")
    ap.add_argument("--stream-to", type=int, default=0, metavar="R", help="K = 1: P2e, S1 (with --shape) and each "
                    "--plans plan with the 4 nudged variants, each valued by ONE stream game to round R's end "
                    "(streamed()): plan.economy there, no credit, no rush game")
    ap.add_argument("--out", default=None, help="also write everything printed (and errors) to this file")
    a = ap.parse_args()
    if a.out:
        log = open(a.out, "w", encoding="utf-8")  # noqa: SIM115 - open for the run

        class Tee:
            def __init__(self, s):
                self.s = s

            def write(self, x):
                log.write(x)
                return self.s.write(x)

            def flush(self):
                log.flush()
                self.s.flush()

        sys.stdout, sys.stderr = Tee(sys.stdout), Tee(sys.stderr)
    maps = a.map or sorted({str(s["map"]) for s in P.ladder_seats(P.load_pool())})
    if a.share:
        return share(maps[0], a.side[0], a.share, a.procs)
    if a.rush:
        g = game(maps[0], a.side[0])
        return rush(g, fixed(g)["P2"], a.rush)
    dump = []
    jobs = [(m, s, a.shape, a.apprentice, a.profile, a.k, a.prefix, a.why, a.seed, a.mirror, a.bleed, a.jitter,
             a.plans, a.flat, a.parts, a.stream_to)
            for m in maps for s in a.side if PV.seats(m, s)]
    by, _nrec, fail = SF.recorded_rounds()
    print(f"{len(jobs)} map sides: " + " ".join(f"{m}:{s}" for m, s, *_ in jobs), flush=True)
    import pressure_facts as PF

    print("recorded sender-rounds of $1,000 or more of sends (pressure_facts.refs)\n\n" + PF.refs_table(rush_refs())
          + "\n", flush=True)
    rows = ["| map side | plan | value | s | forks | rounds (median) | his income, buys (stream) | his lost | saver "
            "| rush: candidates (set, sends queued, $ queued, our lives lost in its game) -> counted | our lost "
            "| dead | our sales |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    last = a.k + 2
    flagged = []
    with multiprocessing.get_context("spawn").Pool(a.procs) as ex:
        for res in ex.imap(task, jobs):
            mp, side = res["map"], res["side"]
            med = {r: statistics.median(v[0]) for r, v in by[mp].items() if v[0]}
            print(f"\n## {mp} {side} (setup {res.get('setup_s', '-')} s)\n{res.get('peer', '')}\nspot table: "
                  f"{res.get('spots', '-')}" + (f"\n{res['mirror']}" if res.get("mirror") else ""), flush=True)
            if res.get("error"):
                print(res["error"], flush=True)
                rows.append(f"| {mp} {side} | - | ERROR | - | - | - | - | - | - | - | - | - | - |")
            st = res.get("stream") or []
            for x in st:
                print(f"STREAM ({x['name']}) {x['eco']:.0f} at t{x['tick']} r{x['round']}, {x['lost']} lost"
                      f"{' DEAD' if x['dead'] else ''}, {len(x['bought'])} of {x['items']} economy items done "
                      f"{x['bought']}; {x['terms']}; {x['s']} s; {x['words']}", flush=True)
            groups: dict = {}
            for x in st:
                groups.setdefault(re.sub(r"[+-]2[xy]$", "", x["name"]), []).append(x["eco"])
            for n, vs in groups.items():
                print(f"STREAM {n}: own {vs[0]:.0f}, variants {', '.join(f'{v:.0f}' for v in vs[1:])}, mean "
                      f"{sum(vs) / len(vs):.0f}, range {max(vs) - min(vs):.0f}", flush=True)
            for name, v, words, secs, forks, games in res["plans"]:
                dump.append({"side": f"{mp} {side}", "plan": name, "value": v, "forks": forks, "games": games})
                print(f"({name}) {v:.0f} {words}; {secs} s, {forks} forks", flush=True)
                for x in games:
                    i = x.get("rinfo")
                    print(f"    {x['name']} {x['rush']}: rounds {x['rounds']}, {x['lost']} lost, lives at round ends "
                          f"{x['lives']}, eco {x['eco']}, "
                          f"{x['terms']}, bought {x['bought']}\n      he: income {x['his_inc']:.0f}, bought "
                          f"{x['his_bought']}, sends {x['his']} at {x['his_sends']}, lives lost {x['his_lost']}; "
                          f"the saver {x['saver']}" + ("" if i is None else
                          f"\n      rush: from t{i['start']}, budget {i['budget']:.0f}, counted {x['counted']}, "
                          f"${landed(x):,.0f} landed in the counted game"), flush=True)
                    if x.get("parts"):
                        q = x["parts"]
                        print(f"PARTS {name} {x['name']}: end t{x['tick']}, rounds {x['rounds']}, lost {x['lost']}, "
                              f"counted {x['counted'] or '-'} ("
                              + "; ".join(f"{c['tag']} {c['words']} lost {c['lost']} eco {c['eco']}" for c in x["cands"]
                                          if c["tag"]) + f"); eco {x['eco']} = reading {q['reading']} (cash "
                              f"{q['cash']} + sale {q['sale']} + ground {q['ground']} + income {q['income']:.0f} x "
                              f"{q['payouts']} = {q['income_term']} + farms 0.98 x ({q['farm_left']} + {q['farm_rate']}"
                              f" x {q['farm_rounds']}) = {q['farm_term']}) + credit {q.get('credit')} ({q.get('item')}, "
                              f"summed cost {q.get('cost')}, cash {q.get('ccash')}, {q.get('share')}); his {q['his']}\n"
                              f"PARTS {name} {x['name']} buys: " + "; ".join(q["buys"]), flush=True)
                    if x.get("flat"):
                        f = x["flat"]
                        lo, hi = min(f, key=lambda y: y[1]), max(f, key=lambda y: y[1])
                        sell = lambda y: re.search(r"sell (\d+)", y[2]).group(1)  # noqa: E731
                        same = [y[1] for y in f if sell(y) == sell(f[-1])]  # since the last tower change
                        print(f"      flat t{f[0][0]}-t{f[-1][0]}: economy {f[0][1]:.0f} -> {f[-1][1]:.0f}, range "
                              f"{hi[1] - lo[1]:.0f}, range on the last board ({len(same)} samples) "
                              f"{max(same) - min(same):.0f}; lowest {lo[1]:.0f} ({lo[2]}), highest {hi[1]:.0f} ({hi[2]}); "
                              f"every 60 ticks {[round(y[1]) for y in f]}", flush=True)
                rush_w = "; ".join(f"{x['name']}: " + ", ".join(
                    f"{c['tag']} {c['words'].split(' $')[0]} {c['taken']} sent ${c['dollars']:,.0f} lost {c['lost']}"
                    for c in x["cands"]) + f" -> {x['counted']}" for x in games[1:] if x.get("cands"))
                sales = "; ".join(f"{x['name']}: " + (", ".join(b for b in x["bought"] if " Sell " in b) or "-")
                                  for x in games[1:])
                rows.append(f"| {mp} {side} | {name} | {v:.0f} | {secs} | {forks} | {games[0]['rounds']}"
                            + "".join(f" {x['name']} {x['rounds'][-1]}" for x in games[1:])
                            + f" ({', '.join(f'{med.get(r, 0):.0f}' for r in range(1, last + 1))}) | "
                            + f"{games[0]['his_inc']:.0f}, {', '.join(games[0]['his_bought']) or '-'}"
                            + f" | {'/'.join(str(x['his_lost']) for x in games)} | "
                            + games[0]["saver"].split(", lives")[0] + f" | {rush_w} | "
                            + "/".join(str(x["lost"]) for x in games) + " | "
                            + "/".join("yes" if x["dead"] else "no" for x in games) + f" | {sales} |")
            for name, n in res.get("ticks") or ():
                ends = [x["tick"] for p in res["plans"] if p[0] == name for x in p[5]]
                print(f"({name}) ticks stepped {n:,}; the three games' ends {ends}; ratio {n / max(ends):.1f}",
                      flush=True)
            if res.get("bleed"):
                print("\n".join(bleed_report(res["bleed"])), flush=True)
            for line in (res.get("why") or {}).get("log", ()):
                print("  flow " + line, flush=True)
            for name, cr in res.get("cross") or ():
                print(f"({name}) jumps into the next round (round before, ticks asked, ticks into the new round): {cr}",
                      flush=True)
            for s in res.get("profile") or ():
                print(s, flush=True)
            if a.jitter:
                print(spread(res["plans"], a.k), flush=True)
            fl = flags(res, med, fail)
            flagged += [f"{mp} {side}: {f}" for f in fl]
            print("flags: " + ("; ".join(fl) or "none"), flush=True)
    if a.dump:
        import json

        Path(a.dump).write_text(json.dumps(dump, indent=1, default=str), encoding="utf-8")
    print("\n" + "\n".join(rows))
    print("\n## Flags\n\n" + ("\n".join(f"- {f}" for f in flagged) or "none"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
