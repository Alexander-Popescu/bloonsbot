"""The plan search (``docs/league/SEARCH_V2.md``): one line of play per map, found with no opponent in it.

The game searched is the map with the bot's fixed loadout against a player who does nothing (his lives raised so the
round bloons do not end the match): the only bloons are the game's own rounds, on the simulator's round clock. A
line is a tuple of steps ``(round, ticks into the round, kind, tower, x, y, arg)``; kinds place / upgrade (arg the
path) / eco (arg ``[bloonset, n]``) / power (arg the power: Red Hot Spikes). Never a sale, never a boost. A step is
played as the bot plays a plan step (:meth:`Game.apply`: the rule ``plan.due`` on the bot's decision ticks, landing
after its delay).

The value of a line is the mean, over the ends of the searched rounds, of what its board is worth there:

* between round ends (to order the beam): ``W = FW near + plan.lives_worth(lives) - the power uses`` of the line
  when nothing more is done (``table._fw`` with the ladder's parameters), found by simulating;
* at a round's end, for the lines the beam keeps: the board is forked against the strongest rush an opponent could
  pay for then (:meth:`Game.test`), defended by the bot's live reactions, and W is read when the rush is over.

The search is a beam over the plan clock (layers ``D`` ticks apart inside each round). A node is expanded once a
round with every purchase, bought now or at the first layer of the round the cash allows; eco sends and Red Hot
Spikes are offered at every layer. Round k's search plays the stored plan's rounds before k, searches rounds k to
k+2 and stores the line's rounds up to k+1 (``ladder.py rounds`` does this round after round).
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Sequence

SCHEMA = "plan-search/2"
#: the plan clock's grid in ticks
D = 60
#: lines kept per layer (and tested at a round's end); of one board (tower types and tiers)
WIDTH, GROUP = 32, 4
#: coverage spots per tower type besides the map book's spots
N_COVER = 4
#: the power the plan may spend: Red Hot Spikes, free (the owner: they cost nothing and are useless after a few
#: rounds). The boosts are never plan moves; a boost used in the test rush is charged ``react.POWER_USE_PRICE``
#: in a board's worth (:meth:`Game.value`)
PLAN_POWERS: tuple[str, ...] = ("TrackPower_RedHotSpikes",)
SIDES = ("left", "right")
#: a map's two sides are one track mirrored when points at equal fractions of their routes keep their distances to
#: one another within this many pixels (the sides are drawn by hand: battle_sands differs by 1 to 2)
MIRROR_TOL_PX = 8.0
ME, HIM = 0, 1


def _towers(o: Any) -> list[Any]:
    return [t for t in (o.my_board.towers or ()) if str(t.kind) == "tower"]


def mirror(gd: Any, map_name: str, src: str, dst: str, x: float, y: float) -> tuple[float, float] | None:
    """The spot ``(x, y)`` of side ``src`` on side ``dst``: the same fraction along the route and offset from it
    (``maps_ai.placement._mirror``, the one mirror of the repository)."""
    if src == dst:
        return float(x), float(y)
    from types import SimpleNamespace

    from bloonsim.maps_ai.placement import _mirror

    return _mirror(SimpleNamespace(gd=gd, map_name=map_name, side=dst), float(x), float(y), src)


def mirrored(gd: Any, map_name: str) -> bool:
    """Whether the two sides of ``map_name`` are one track mirrored (:data:`MIRROR_TOL_PX`): then the map has one
    plan, its spots mirrored for the other side."""
    import math

    from bloonsim.maps_ai.probook import GameGeometry, _pick_route, route_point

    geo = GameGeometry(gd)
    for kind in ("sent", "natural"):
        pts = []
        for side in SIDES:
            rt = _pick_route(geo.routes(map_name, side), kind)
            pts.append([None if rt is None else route_point(rt, i / 16.0, 0.0) for i in range(17)])
        if any(p is None for p in pts[0] + pts[1]) or any(
                abs(math.dist(pts[0][i], pts[0][j]) - math.dist(pts[1][i], pts[1][j])) > MIRROR_TOL_PX
                for i in range(17) for j in range(i)):
            return False
    return True


def arena() -> tuple[Any, str, str]:
    """(game data, mode, ruleset) of the arena the bot plays: the rules of the pool's first ladder seat."""
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.league.row import seat_of_fid

    from ladder_lib.game import survival_fids
    from ladder_lib.table import seat_row

    row = seat_row(seat_of_fid(survival_fids()[0]))
    mode, ruleset = str(row["mode"]), str(row["ruleset"])
    return load_game_data(None, mode, ruleset), mode, ruleset


class Game:
    """One map side with the bot's loadout and nobody playing the other side: the root, how a step is played, what
    a board is worth."""

    def __init__(self, map_name: str, side: str, k: int, ctx: Any, lp: Any) -> None:
        from bloonsim.fast import Rollout
        from bloonsim.league import game as G
        from bloonsim.match.config import Loadout, MatchConfig, visibility_preset
        from bloonsim.match.match import new_state

        from ladder_lib.atoms import AtomSource

        self.gd, mode, ruleset = arena()
        gd = self.gd
        self.map, self.side, self.k, self.lp = str(map_name), str(side), int(k), lp
        self.towers = tuple(G.BOT_TOWERS)
        lo = Loadout(self.towers, G.bot_powers_for(gd))  # his loadout only gives the test rush its Bloon Boost
        cfg = MatchConfig(map_name=self.map, loadouts=(lo, lo), seed=1, mode=mode, ruleset=ruleset,
                          map_sides=(self.side, SIDES[1 - SIDES.index(self.side)]),
                          visibility=visibility_preset("memory"), core="cpp_full",
                          round_complete_transit_ticks=G.rc_transit())
        ms = new_state(cfg, gd)
        ms.players[HIM].lives = int(ms.players[HIM].lives) + G.LIVES_OFFSET
        self.root = Rollout(ms, gd, copy=False, require_native=False)
        #: the searched rounds (round 1: with the time before it), and those whose end is valued: the plan's rounds
        #: up to k+1 are not the last ones searched, so a line cannot win by being weak in the round after it
        self.rounds = list(range(self.k if self.k > 1 else 0, self.k + 3))
        self.marks = [m for m in self.rounds if m >= 1]
        #: the verdict's near horizon (payouts, rounds) after each round
        self.near = {m: ctx.near(m, lp.NEAR_ROUNDS, gd) for m in range(self.marks[0], self.marks[-1] + 2)}
        self.uses = {str(p.power): int(p.uses_left) for p in self.root.observe(ME, since_tick=0).me.powers or ()}
        self.src = AtomSource.build(self.root.state, ME, gd, self.towers, 1,
                                    dataclasses.replace(lp, N_COVER=N_COVER, TARGETING_ATOMS=False))
        self.why: str | None = None

    # ---- playing ----
    def run(self, r: Any, ticks: int = 1 << 30, rnd: int | None = None) -> None:
        """Step ``r`` ``ticks`` ticks, at most to the start of round ``rnd``; bananas are collected one tick before
        every grid tick."""
        from bloonsim.fast.rollout import StopWhen
        from bloonsim.match.actions import CollectAt

        stop = None if rnd is None else StopWhen(round_reached=int(rnd))
        end = int(r.tick) + int(ticks)
        while r.tick < end and not r.over and (rnd is None or r.round < rnd):
            t = int(r.tick)
            if t % D == D - 1:
                for c in r.observe(ME, since_tick=t).my_board.collectables or ():
                    r.submit(ME, CollectAt(float(c.x), float(c.y)), at_tick=t)
                nxt = t + 1
            else:
                nxt = t - t % D + D - 1
            if not r.step(min(end, nxt) - t, stop=stop):
                break

    def apply(self, r: Any, step: tuple) -> bool:
        """Play ``step`` on ``r`` as the bot plays a plan step: decided at the first of the bot's decision ticks
        (every ``BOT_PERIOD_TICKS``) at which it is due (``plan.clock``: its ticks into its round, at once when the
        round is over), landing ``REACTION_DELAY_TICKS`` later; ``r`` ends past the landing. False (``why``) when
        the game is over, the tower is not there, the cash does not cover it or the engine refuses."""
        from bloonsim.decision_core import plan as P
        from bloonsim.league.game import BOT_PERIOD_TICKS as PERIOD, REACTION_DELAY_TICKS as DELAY
        from bloonsim.match.actions import SendBloons

        rnd, off, kind, typ, x, y, arg = step
        self.run(r, rnd=rnd)
        c = P.clock(r.state)
        if c < (rnd, off):
            self.run(r, off - c[1] - PERIOD, rnd + 1)
        t = int(r.tick) + -int(r.tick) % PERIOD
        while True:
            self.run(r, t - int(r.tick))
            if r.over or int(r.tick) < t:
                self.why = "over"
                return False
            ms = r.state
            if P.clock(ms) >= (rnd, off):
                break
            t += PERIOD
        eco = kind == "eco"
        if eco and arg[1] is not None:
            acts = tuple(SendBloons(arg[0]) for _ in range(int(arg[1])))
        else:  # an eco step of the stored plan ([set, None, income]): the sends its income needs, as the bot plays it
            acts = P.actions(P.Step("buy" if kind == "place" else kind, tower=typ, spot=None if x is None else (x, y),
                                    path=arg if kind == "upgrade" else None, income=arg[2] if eco else None,
                                    what=arg[0] if eco else arg if kind in ("target", "power") else None),
                             ms, ME, self.gd)
        if not acts or P.cost(acts, ms, ME, self.gd) > float(ms.players[ME].cash) + 1e-6:
            self.why = "no tower" if not acts else "cash"
            return False
        seqs = {r.submit(ME, a, at_tick=t + DELAY).seq for a in acts}
        self.run(r, DELAY + 1)
        self.why = next((why for s, ok, why in r.poll_results() if s in seqs and not ok), None)
        return self.why is None

    # ---- what a board is worth ----
    def value(self, r: Any, m: int) -> float:
        """W near of ``r``'s position as the end of round ``m``: forward economy (cash and what the towers sell
        for, the income and the farms over the verdict's horizon), what the lives are worth, less the charge of the
        power uses."""
        from bloonsim.decision_core.plan import lives_worth
        from bloonsim.decision_core.react import POWER_USE_PRICE

        from ladder_lib.table import _fw

        o = r.observe(ME, since_tick=int(r.tick))
        liq = float(o.me.cash or 0.0) + sum(float(t.sell_value or 0.0) for t in _towers(o))
        spent = sum(self.uses[str(p.power)] - int(p.uses_left) for p in o.me.powers or ()
                    if str(p.power) not in PLAN_POWERS)
        return _fw(liq, float(o.me.income or 0.0), self.src.farm_rate(o), *self.near[m], float(self.lp.FARM_COLLECT)) \
            + lives_worth(int(r.lives(ME))) - POWER_USE_PRICE * spent

    def playout(self, r: Any, known: Sequence[float] = ()) -> list[float]:
        """W at every valued round end of the line that stops at ``r``, with the round bloons only; a round end
        ``r`` is past keeps its ``known`` value (the parent line's: later moves do not change it)."""
        c, ws = r.clone(), []
        for i, m in enumerate(self.marks):
            if c.round > m:
                ws.append(known[i])
            else:
                self.run(c, rnd=m + 1)
                ws.append(self.value(c, m))
        return ws

    def test(self, ms: Any, m: int, budget: float) -> float:
        """Defence capability: what the board ``ms`` (round ``m`` just over; ours to change) is worth after the
        strongest rush ``budget`` pays for. The rush: of ``react.rushes`` (as many of one unlocked bloon set as the
        money buys, then Bloon Boost; the ``RUSH_N`` largest by RBE) the one that takes most lives from the board
        as it stands. It is then forked with the bot defending as live (``react.defend`` on every think: towers,
        upgrades, Tower Boost, Red Hot Spikes, farm sales) until the rush is gone and round ``m + 2`` starts, and W
        is read there: what the defence cost and sold is in it. Dead: below every board that lives, the later the
        better."""
        from bloonsim.decision_core import plan as P
        from bloonsim.decision_core import react as R

        ms.players[HIM].cash = float(budget)
        kw = dict(by=HIM, ticks=R.RUSH_TICKS)
        stream = max((x[3] for x in R.rushes(ms, HIM, self.gd, budget)),
                     key=lambda s: R.run(ms, ME, self.gd, stream=s, **kw)[0], default=[])
        _lost, _his, ticks, c = R.run(ms, ME, self.gd, stream=stream, towers=self.towers, to_round=m + 2, **kw)
        return P.lives_worth(0) + ticks if c.over else self.value(c, m + 1)


class Node:
    __slots__ = ("r", "obs", "line", "ws", "val", "t0", "fresh")

    def __init__(self, r: Any, line: tuple, ws: list, t0: int) -> None:
        self.r, self.line, self.ws, self.t0, self.fresh = r, line, ws, t0, True
        self.look()

    def look(self) -> None:
        self.obs = self.r.observe(ME, since_tick=int(self.r.tick))
        self.val = sum(self.ws) / len(self.ws)


class Search:
    def __init__(self, g: Game) -> None:
        self.g = g
        self.c: dict[str, int] = defaultdict(int)

    def node(self, r: Any, line: tuple, t0: int, known: Sequence[float] = ()) -> Node:
        self.c["playouts"] += 1
        return Node(r, line, self.g.playout(r, known), t0)

    def child(self, n: Node, r: Any, atom: tuple, rnd: int, off: int) -> Node | None:
        step, c = (rnd, off) + atom[0], r.clone()
        if not self.g.apply(c, step):
            self.c[f"refused: {step[2]} {self.g.why}"] += 1
            return None
        return self.node(c, n.line + (step,), n.t0, n.ws)

    def atoms(self, n: Node) -> tuple[list, list]:
        """(purchases, timed moves) of ``n``, each ``((kind, tower, x, y, arg), cost)``: towers and farms placed
        and upgraded; eco sends and Red Hot Spikes."""
        src, o = self.g.src, n.obs
        cash, towers = float(o.me.cash or 0.0), _towers(o)
        buy, timed = [], []
        if n.fresh:
            pr = src._prices(o, n.r)
            for (typ, x, y), c in pr["place"].items():
                if c is not None and not src._overlaps(typ, (x, y), towers):
                    buy.append((("place", typ, x, y, None), float(c)))
            for tv in towers:
                for path in (0, 1):
                    c = pr["up"].get((int(tv.id), path))
                    if c is not None:
                        buy.append((("upgrade", str(tv.type_name), float(tv.x), float(tv.y), path), float(c)))
        for so in o.send_menu or ():
            c = float(so.cost)
            if so.unlocked and float(so.income_change) > 0.0 and 0.0 < c <= cash:
                timed.append((("eco", None, None, None, [str(so.bloonset), 1]), c))
                m = min(int(cash // c), int(self.g.lp.SEND_QUEUE_LIMIT))
                if m >= 2:
                    timed.append((("eco", None, None, None, [str(so.bloonset), m]), c * m))
        for pw in o.me.powers or ():
            a = src._power_action(str(pw.power)) if str(pw.power) in PLAN_POWERS else None
            if a is not None and int(pw.uses_left) > 0 and float(pw.ready_in) <= 0.0:
                timed.append((("power", None, a.x, a.y, str(pw.power)), 0.0))
        return buy, timed

    def expand(self, n: Node, rnd: int, off: int) -> list[tuple[Node, int]]:
        """The children of ``n`` with their layers: every move it can make now, and (once a round) every purchase
        it cannot pay yet, bought at the first layer of the round the cash allows when nothing else is done."""
        buy, timed = self.atoms(n)
        n.fresh = False
        cash = float(n.obs.me.cash or 0.0)
        out = [(self.child(n, n.r, a, rnd, off), off) for a in timed + [a for a in buy if a[1] <= cash]]
        later = [a for a in buy if a[1] > cash]
        w = n.r.clone() if later else None
        while later:
            off += D
            self.g.run(w, n.t0 + off - int(w.tick), rnd + 1)
            if w.over or w.round > rnd:
                break
            cash = float(w.cash(ME))
            out += [(self.child(n, w, a, rnd, off), off) for a in later if a[1] <= cash]
            later = [a for a in later if a[1] > cash]
        return [x for x in out if x[0] is not None]

    def select(self, nodes: Sequence[Node]) -> list[Node]:
        """Duplicates merged on the state hash; kept: up to ``WIDTH`` by value, every board's best before any
        board's second, at most ``GROUP`` of a board."""
        seen: set = set()
        groups: dict[tuple, list[Node]] = defaultdict(list)
        for n in sorted(nodes, key=lambda n: (-n.val, n.fresh)):
            h = n.r.state_hash()
            if h in seen:
                self.c["merged"] += 1
                continue
            seen.add(h)
            groups[(tuple(sorted((str(t.type_name), int(t.p1), int(t.p2)) for t in _towers(n.obs))),
                    tuple(int(p.uses_left) for p in n.obs.me.powers or ()))].append(n)
        ranked = sorted(((i, -n.val, j, n) for j, g in enumerate(groups.values()) for i, n in enumerate(g[:GROUP])),
                        key=lambda x: x[:3])
        self.c["cut"] += max(0, sum(len(g) for g in groups.values()) - min(WIDTH, len(ranked)))
        return [x[3] for x in ranked[:WIDTH]]

    def run(self, prefix: Sequence[tuple] = ()) -> Node:
        """The best line. ``prefix``: the stored plan's steps of the rounds before the searched ones; they are
        played, and every line starts with them."""
        from bloonsim.decision_core import react as R
        from bloonsim.match.snapshot import clone_state

        g, t0 = self.g, time.perf_counter()
        r, line = g.root.clone(), ()
        for st in prefix:
            c = r.clone()
            if g.apply(c, st):
                r, line = c, line + (tuple(st),)
        g.run(r, rnd=g.rounds[0])
        nodes = [self.node(r, line, int(r.tick))]
        for rnd in g.rounds:
            buckets, ends = {0: nodes}, []
            while buckets:
                off = min(buckets)
                done = self.select(buckets.pop(off))
                for n in list(done):  # a child made now waits with its parent and is expanded at the next layer
                    for c, o in self.expand(n, rnd, off):
                        (done if o == off else buckets.setdefault(o, [])).append(c)
                for n in self.select(done):
                    g.run(n.r, n.t0 + off + D - int(n.r.tick), rnd + 1)
                    n.look()
                    (ends if n.r.over or n.r.round > rnd else buckets.setdefault(off + D, [])).append(n)
            nodes, budget = self.select(ends), 0.0  # the round is over on every line
            if rnd in g.marks:  # the rush test: one budget for all, the richest line's cash and sales
                live = [(n, clone_state(n.r.state)) for n in nodes if not n.r.over]
                budget = max((float(ms.players[ME].cash) + R.funds(ms, ME, g.gd)[-1][1] for _n, ms in live), default=0.0)
                for n, ms in live:
                    n.ws[g.marks.index(rnd)] = g.test(ms, rnd, budget)
                    self.c["tests"] += 1
            for n in nodes:
                n.t0, n.fresh = int(n.r.tick), True
                n.look()
            best = max(nodes, key=lambda n: n.val)
            print(f"round {rnd} over: {len(nodes)} lines, rush budget {budget:.0f}, "
                  f"{sum(n.ws[g.marks.index(rnd)] < 0 for n in nodes) if rnd in g.marks else 0} die to it, "
                  f"best {best.val:.0f} {[round(w) for w in best.ws]}, "
                  f"{dict(self.c)}, {time.perf_counter() - t0:.0f} s", flush=True)
        return best


def plan_steps(line: Sequence[Sequence[Any]], g: Game) -> tuple[list[dict[str, Any]], int]:
    """A line's rounds up to k+1 as the steps of ``bloonsim/decision_core/plan.py`` for the game's side (kinds buy
    / upgrade / eco / power; ``round`` and ``offset`` the line's own; an eco step's ``income`` is the income after
    its sends), and the lives the plan alone keeps to the end of the searched rounds."""
    tiers: dict[tuple, list[int]] = {}
    out = []
    c = g.root.clone()
    for st in line:
        rnd, off, kind, typ, x, y, arg = st
        if rnd > g.k + 1:  # the round searched beyond the plan
            break
        g.apply(c, st)
        d: dict[str, Any] = {"kind": "buy" if kind == "place" else kind, "round": rnd, "offset": off}
        if typ is not None:
            d["tower"] = typ
        if x is not None:
            d["spot"] = [x, y]
        if kind == "upgrade":
            t = tiers.setdefault((typ, x, y), [0, 0])
            t[int(arg)] += 1
            d.update(path=int(arg), tier=t[int(arg)])
        elif kind in ("target", "power"):
            d["what"] = arg
        elif kind == "eco":
            d.update(what=arg[0], income=float(c.income(ME)))
        out.append(d)
    g.run(c, rnd=g.k + 3)
    return out, max(0, int(c.lives(ME)))


def stored_line(map_name: str, side: str) -> list[tuple]:
    """The stored plan of the map side as a line (an eco step ``[set, None, income]``: :meth:`Game.apply` plays it
    as the bot does)."""
    from bloonsim.decision_core import plan as P

    return [(s.round, s.offset, "place" if s.kind == "buy" else s.kind, s.tower, *(s.spot or (None, None)),
             s.path if s.kind == "upgrade" else [s.what, None, s.income] if s.kind == "eco" else
             s.what if s.kind in ("target", "power") else None) for s in P.load(map_name, side)]


# ------------------------------------------------------------------------------------------------------------------
# command lines
# ------------------------------------------------------------------------------------------------------------------
def _dir(vid: str, k: int) -> Path:
    from ladder_lib.params import out_dir

    return out_dir(vid, "own", k) / "search"


def main_search_one(argv: Sequence[str] | None = None) -> int:
    """``ladder.py search-one``: the plan of one map (``--side``: the side searched; a mirrored map's other side
    gets the same steps with mirrored spots), written to ``ladder/<version>/own/r<K>/search/<map>_<side>.json``."""
    from ladder_lib.game import safe, write_json
    from ladder_lib.params import LadderParams
    from ladder_lib.ref import pool_refs
    from ladder_lib.table import Context

    ap = argparse.ArgumentParser(prog="tools/ladder.py search-one")
    ap.add_argument("--version", required=True, help="the ladder folder of the result")
    ap.add_argument("--round", type=int, required=True, dest="k", help="K: rounds K to K+2 are searched, the plan "
                                                                      "is kept to K+1")
    ap.add_argument("--map", required=True)
    ap.add_argument("--side", default=SIDES[0], choices=SIDES)
    a = ap.parse_args(list(argv) if argv is not None else None)
    t0 = time.perf_counter()
    g = Game(a.map, a.side, a.k, Context(pool_refs()), LadderParams())
    # the stored plan's rounds before k are played and kept (round 1 starts afresh)
    s = Search(g)
    best = s.run([st for st in stored_line(g.map, g.side) if a.k > 1 and st[0] < a.k])
    steps, lives = plan_steps(best.line, g)
    by_side = {g.side: steps}
    if mirrored(g.gd, g.map):
        spots = {sd: [None if "spot" not in d else mirror(g.gd, g.map, g.side, sd, *d["spot"]) for d in steps]
                 for sd in SIDES if sd != g.side}
        by_side.update({sd: [d if p is None else {**d, "spot": list(p)} for d, p in zip(steps, ps)
                             if "spot" not in d or p is not None] for sd, ps in spots.items()})
    res = {"schema": SCHEMA, "map": g.map, "side": g.side, "k": a.k, "towers": list(g.towers), "val": round(best.val, 1),
           "ws": [round(w, 1) for w in best.ws], "line": [list(st) for st in best.line], "steps": by_side,
           "lives": lives, "counts": dict(s.c), "spots": g.src.spot_table(), "notes": list(g.src.notes),
           "python_ticks": int(g.root.python_ticks), "wall_s": round(time.perf_counter() - t0, 1)}
    write_json(_dir(a.version, a.k) / f"{safe(g.map)}_{safe(g.side)}.json", res)
    print("\n".join(show_lines(res)))
    return 0


def main_search(argv: Sequence[str] | None = None) -> int:
    """``ladder.py search``: one ``search-one`` per map (per side of a map whose sides are not mirrored; ``--maps``
    narrows them, default every map of the game), in child processes; then one plan file per map,
    ``bloonsim/decision_core/plans/<map>.json``."""
    from bloonsim.decision_core import plan as P
    from bloonsim.league import version as V
    from bloonsim.league.takeover import run_procs

    from ladder_lib.game import safe, script_path

    ap = argparse.ArgumentParser(prog="tools/ladder.py search")
    ap.add_argument("--version", required=True)
    ap.add_argument("--round", type=int, required=True, dest="k")
    ap.add_argument("--maps", nargs="*", default=None)
    ap.add_argument("--procs", type=int, default=6)
    ap.add_argument("--rerun", action="store_true", help="search again the maps whose result is on disk")
    a = ap.parse_args(list(argv) if argv is not None else None)
    gd = arena()[0]
    root = Path(__file__).resolve().parents[2]
    od = _dir(a.version, a.k)
    jobs = []
    for m in a.maps or [row[0] for row in gd.map_list]:
        for side in SIDES[:1] if mirrored(gd, m) else SIDES:
            if a.rerun or not (od / f"{safe(m)}_{safe(side)}.json").is_file():
                jobs.append(((m, side), V.game_cmd(root, str(script_path()), "search-one", "--version", a.version,
                                                   "--round", str(a.k), "--map", m, "--side", side),
                             od / "_proc" / f"{safe(m)}_{safe(side)}.log"))
    print(f"search {a.version} r{a.k}: {len(jobs)} plans to search, {a.procs} at a time", flush=True)
    t0 = time.perf_counter()
    run_procs(jobs, a.procs, 7200.0, lambda key, rc, log: print(f"{key[0]} {key[1]}: rc {rc}", flush=True))
    for f in sorted(od.glob("*.json")):
        r = json.loads(f.read_text(encoding="utf-8"))
        for side, steps in r["steps"].items():
            P.save(r["map"], side, steps)  # no ``lives`` floor: live, as in the test, every leak is weighed
        print(f"{r['map']} {r['side']}: value {r['val']}, lives {r['lives']}, {len(r['steps'][r['side']])} steps, "
              f"{r['wall_s']} s")
    print(f"search: wall {time.perf_counter() - t0:.0f} s, plans -> {P.PLANS_DIR}")
    return 0


def main_rounds(argv: Sequence[str] | None = None) -> int:
    """``ladder.py rounds --from A --to B --procs N``: for each round in turn the search (it starts from the stored
    plans and writes the longer ones back), then, as the comparison afterwards, the ladder games of the recorded
    seats to that round with those plans, then one line: the plans, the seats passing the verdict on the ladder,
    the wall time. A round whose line is on disk (``ladder/<version>/own/r<K>/ROUND.txt``) is not done again
    without ``--rerun``; a round that was stopped goes on from the plans and games it has. What the search and the
    games print goes to ``rounds.log`` beside it."""
    import contextlib

    from ladder_lib.game import main_run
    from ladder_lib.params import out_dir
    from ladder_lib.table import write_table

    ap = argparse.ArgumentParser(prog="tools/ladder.py rounds")
    ap.add_argument("--from", type=int, required=True, dest="a")
    ap.add_argument("--to", type=int, required=True, dest="b")
    ap.add_argument("--procs", type=int, default=6)
    ap.add_argument("--maps", nargs="*", default=None, help="search these maps only (default: every map)")
    ap.add_argument("--version", default="solo", help="the ladder folder of the results")
    ap.add_argument("--rerun", action="store_true", help="search and play again the rounds that are done")
    a = ap.parse_args(list(argv) if argv is not None else None)
    for k in range(a.a, a.b + 1):
        od = out_dir(a.version, "own", k)
        if not a.rerun and (od / "ROUND.txt").is_file():
            print((od / "ROUND.txt").read_text(encoding="utf-8").strip() + " (on disk)", flush=True)
            continue
        t0 = time.perf_counter()
        od.mkdir(parents=True, exist_ok=True)
        args = ["--round", str(k), "--procs", str(a.procs)] + (["--rerun"] if a.rerun else [])
        with open(od / "rounds.log", "a", encoding="utf-8") as log, contextlib.redirect_stdout(log):
            main_search(["--version", a.version] + args + (["--maps", *a.maps] if a.maps else []))
            ts = time.perf_counter() - t0
            main_run(["--version", "worktree", "--out-version", a.version] + args)
            vk = write_table(a.version, "own", k)[1]
        lw = [not w.get("fail") for w in (v.get("whole") or {} for v in vk) if w.get("counted")]
        line = (f"round {k}: {len(list(_dir(a.version, k).glob('*.json')))} plans, search {ts:.0f} s; ladder: "
                f"{sum(lw)} of {len(lw)} counted seats pass the verdict; wall {time.perf_counter() - t0:.0f} s")
        (od / "ROUND.txt").write_text(line + "\n", encoding="utf-8")
        print(line, flush=True)
    return 0


def show_lines(res: dict) -> list[str]:
    out = [f"{res['map']} {res['side']} r{res['k']}: value {res['val']} (round ends {res['ws']}), the plan alone "
           f"keeps {res['lives']} lives, {res['wall_s']} s, {res['counts']}, python ticks {res.get('python_ticks')}"]
    for st in res["steps"][res["side"]]:
        out.append(f"  r{st['round']}+{st['offset']}: " + " ".join(
            f"{st[x]}" for x in ("kind", "tower", "what", "spot", "path", "tier", "income") if x in st))
    return out + ["  beyond the plan: " + "; ".join(f"r{s[0]}+{s[1]} {s[2]} {s[3] or s[6]}" for s in res["line"]
                                                    if s[0] > res["k"] + 1)]


def main_search_show(argv: Sequence[str] | None = None) -> int:
    """``ladder.py search-show``: the results of a round, or of one map (``--map``)."""
    from ladder_lib.game import safe

    ap = argparse.ArgumentParser(prog="tools/ladder.py search-show")
    ap.add_argument("--version", required=True)
    ap.add_argument("--round", type=int, required=True, dest="k")
    ap.add_argument("--map", default=None)
    a = ap.parse_args(list(argv) if argv is not None else None)
    for f in sorted(_dir(a.version, a.k).glob(f"{safe(a.map) if a.map else '*'}_*.json")):
        print("\n".join(show_lines(json.loads(f.read_text(encoding="utf-8")))))
    return 0
