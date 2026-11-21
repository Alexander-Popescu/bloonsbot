"""The plan search (``docs/league/SEARCH_V2.md``): one line of play per map, the best by the ladder's verdict over
the recorded seats of both its sides (a map whose sides are not one track mirrored, :func:`mirrored`: per side).

A line is a tuple of steps ``(round, ticks into the round, kind, tower, x, y, arg)``; kinds place / upgrade (arg the
path) / sell / target (arg the mode) / eco (arg ``[bloonset, n]``) / power (arg the power). A step names its tower by
type and spot (in the coordinates of the first seat's side, mirrored on the other: :meth:`Seat.loc`), so one line
plays on every seat, each on its record's round clock with the recorded opponent's inputs: the ladder's game.
Round k's search plays the stored plan's rounds before k, searches rounds k to k+2 and stores the line's rounds up
to k+1 (``ladder.py rounds`` does this round after round). A step is played as the bot plays a plan step there (:meth:`Seat.apply`: the rule
``plan.due`` on the bot's decision ticks, landing after its delay), so a plan scores on the ladder what it scored
here; bananas are the one difference (collected here every ``D`` ticks, by the bot as they settle).

The search is a beam over the plan clock (layers ``D`` ticks apart inside each round). A node is a line played on
every seat up to its layer; its value is the mean over the seats of ``W = FW near + plan.lives_worth(lives)`` at
the verdict ticks when nothing more is done (``table._fw`` with the ladder's parameters), found by simulating. A node is
expanded once with every purchase, bought now or at the first layer the cash allows; sells, eco sends and powers are
offered at every layer. Seeds (each seat's pro, each seat's ladder game of the bot) enter every layer as prefixes.
The best line and the seeds are judged per seat by ``table.judge_whole`` itself.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Sequence

SCHEMA = "plan-search/1"
#: the plan clock's grid in ticks
D = 60
#: lines kept per layer; of one board (tower types and tiers)
WIDTH, GROUP = 32, 4
#: coverage spots per tower type besides the pros' spots
N_COVER = 4
#: the powers the plan may spend: Red Hot Spikes only (Tower Boost and Bloon Boost are weighed only in a rush, by
#: the bot's reactions). A planned use is charged ``react.POWER_USE_PRICE`` in a line's value (:meth:`Seat.value`):
#: a use is worth what it would be worth later; uncharged, the search spent every one in round 1
PLAN_POWERS: tuple[str, ...] = ("TrackPower_RedHotSpikes",)


def _towers(o: Any) -> list[Any]:
    return [t for t in (o.my_board.towers or ()) if str(t.kind) == "tower"]


def _tower_at(o: Any, typ: str, x: float, y: float) -> Any:
    return next((t for t in _towers(o) if t.type_name == typ and abs(t.x - x) < 1.0 and abs(t.y - y) < 1.0), None)


SIDES = ("left", "right")
#: a map's two sides are one track mirrored when points at equal fractions of their routes keep their distances to
#: one another within this many pixels (the sides are drawn by hand: battle_sands differs by 1 to 2)
MIRROR_TOL_PX = 8.0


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


class _OwnTowers:
    """The recorded player, his placements of towers outside ``towers`` dropped (the bot cannot place them)."""

    def __init__(self, player: Any, towers: Sequence[str]) -> None:
        self.player, self.towers = player, frozenset(towers)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.player, name)

    def act(self, obs: Any) -> list[Any]:
        return [a for a in self.player.act(obs) or ()
                if type(a).__name__ != "PlaceTower" or str(a.tower) in self.towers]


def record_rows(root: Any, gd: Any, slot: int, to_round: int, dataset: str, mid: str,
                towers: Sequence[str]) -> list[tuple[int, Any]]:
    """The record's ``slot`` played on a clone of ``root`` until round ``to_round`` starts: ``[(tick, action)]``."""
    from bloonsim.league import game as G
    from bloonsim.league import validity as VV
    from bloonsim.match.match import match_info
    from bloonsim.match.runner import PlayerSlot
    from bloonsim.players.pro import load_records

    from ladder_lib.game import Driver

    rec = load_records(dataset)[mid]
    _cfg, seats = VV.record_match_config(rec, gd)
    fx = {"fid": f"{mid}/{slot}#0", "seat": f"{mid}/{slot}", "seed": VV.seat_seed(mid, slot),
          "opp_kind": "pro_recorded", "withhold": True, "seat_row": {**seats[slot], "match_id": mid}}
    player = _OwnTowers(G.make_opponent(fx, gd, slot, dataset), towers)
    c = root.clone()
    slots = [PlayerSlot(player, decision_period_ticks=1, reaction_delay_ticks=0) for _ in (0, 1)]
    slots[1 - slot] = PlayerSlot(None, decision_period_ticks=1 << 30, next_decision_tick=1 << 40)  # type: ignore
    bind = getattr(player, "bind_match", None)
    if bind is not None:
        bind(c, slot)
    player.reset(match_info(c.state, gd, slot))
    slots[slot].next_decision_tick = slots[slot].last_observed_tick = int(c.tick)
    log: list[tuple] = []
    Driver(c, slots, slot, log, [], None, int(c.tick) + 20000).to_round(int(to_round))
    return [(int(x[0]), x[4]) for x in log]


class Seat:
    """One recorded seat: the root on the record's clock with the opponent's inputs, the verdict's numbers, the
    seeds, and how a step is played here."""

    def __init__(self, fid: str, vid: str, loadout: str, k: int, ctx: Any, lp: Any) -> None:
        from bloonsim.data.gamedata import load_game_data
        from bloonsim.fast import Rollout
        from bloonsim.league import game as G
        from bloonsim.league import paths
        from bloonsim.league.pool import record_towers
        from bloonsim.match.match import new_state
        from bloonsim.players.pro import load_records
        from bloonsim.trace.dataset import default_dataset_dir

        from ladder_lib.clock import clocked, record_clock
        from ladder_lib.game import _fixture, safe
        from ladder_lib.loadout import apply_loadout
        from ladder_lib.params import out_dir
        from ladder_lib.ref import load_ref

        fx = _fixture(fid)
        row = fx["seat_row"]
        self.fid, self.seat, self.k, self.ctx, self.lp = fid, str(fx["seat"]), int(k), ctx, lp
        self.gd = gd = load_game_data(None, str(row["mode"]), str(row["ruleset"]))
        cfg, game = G.match_config(fx, gd)
        cfg, _ = apply_loadout(cfg, game, fx, gd, loadout)
        self.me = me = int(game["bot_slot"])
        self.towers = tuple(cfg.loadouts[me].towers)
        self.powers = tuple(cfg.loadouts[me].powers)
        ms = new_state(cfg, gd)
        ms.players[1 - me].lives = int(ms.players[1 - me].lives) + G.LIVES_OFFSET
        self.map, self.side = str(ms.sides[me].map_name), str(ms.sides[me].map_side)
        #: the side whose coordinates a line's spots are in (the first seat's), and the spots of it on this side
        self.home, self._loc = self.side, {}
        mid = self.mid = str(row["match_id"])
        ds = str(paths.records_dataset(fx.get("dataset") or str(default_dataset_dir()), mid))
        rec = load_records(ds)[mid]
        starts, seeds = record_clock(rec)
        self.starts = {int(r): int(t) for r, t in starts.items()}
        #: False: the record ends before round k's verdict tick; the seat is not searched
        self.ok = self.k + 2 in self.starts
        if not self.ok:
            return
        #: the verdict tick of round k, T(k+2); the search plays one round further, to T2 = T(k+3), round k+1's
        #: verdict tick, and a line's value is the mean of its W at every verdict tick the searched rounds (k on;
        #: round 1: all) reach (``marks``): the plan's rounds up to k+1 are not the last ones searched, so a line
        #: cannot win at T by stripping what the next round needs, nor at T2 by giving up T
        self.T = self.starts[self.k + 2]
        self.T2 = self.starts.get(self.k + 3, self.T)
        self.rounds = self.k + (2 if self.T2 > self.T else 1)
        self.root = clocked(Rollout(ms, gd, copy=False, require_native=False), starts, seeds)
        for t, a in record_rows(self.root, gd, 1 - me, self.k + 3, ds, mid, record_towers(rec, 1 - me)):
            if t <= self.T2:
                self.root.submit(1 - me, a, at_tick=t)
        self.pro = [(t, a, None) for t, a in record_rows(self.root, gd, me, self.k + 3, ds, mid, self.towers)
                    if t <= self.T2]
        # per judged round r: (its verdict tick, near horizon, end horizon), table.judge_whole's numbers
        self.marks = [(self.starts[r + 2], ctx.near(r + 1, lp.NEAR_ROUNDS, gd), ctx.end(r + 1, self.starts[r + 2], gd))
                      for r in range(max(1, self.k - 1), self.rounds)]
        self.collect = float(lp.FARM_COLLECT)
        self.uses = {str(p.power): int(p.uses_left) for p in self.root.observe(me, since_tick=int(self.root.tick)).me.powers or ()}
        self.ref = load_ref(mid)
        self._rate: dict[tuple, float] = {}
        # the bot's ladder game of this seat: its verdict, and its moves on this clock (round offsets kept)
        self.ladder, self.bot = None, None
        f = out_dir(vid, "own", self.k) / f"{safe(fid)}.ladder.json"
        if f.is_file():
            g = json.loads(f.read_text(encoding="utf-8"))
            self.ladder = self.brief(self._judge(g))
            tg = {int(r): int(t) for r, t in (g.get("round_ticks") or {}).items()}
            self.bot = []
            for t, rnd, name, what, a, b, ok in g.get("bot_actions") or ():
                act = _row_action(name, what, a, b)
                if act is None or ok is False:
                    continue
                if int(rnd) in tg and int(rnd) in self.starts:
                    t = min(self.starts[int(rnd)] + int(t) - tg[int(rnd)], self.starts.get(int(rnd) + 1, 1 << 30) - 1)
                if t <= self.T:
                    self.bot.append((max(0, int(t)), act, what if name != "PlaceTower" else None))
            self.bot.sort(key=lambda x: x[0])

    # ---- the line's spots on this side ----
    def loc(self, x: float, y: float) -> tuple[float, float] | None:
        """A line's spot (the home side's coordinates) on this seat's side."""
        if self.side == self.home:
            return x, y
        if (x, y) not in self._loc:
            self._loc[(x, y)] = mirror(self.gd, self.map, self.home, self.side, x, y)
        return self._loc[(x, y)]

    def home_xy(self, x: float, y: float) -> tuple[float, float] | None:
        """A spot of this seat's side (a recorded move's) in the line's coordinates. Every spot is played through
        :meth:`loc`, the mapping the plan file's other side is written with, so a line is one line everywhere."""
        return mirror(self.gd, self.map, self.side, self.home, x, y)

    # ---- the plan clock ----
    def tick_of(self, rnd: int, off: int) -> int:
        return min((self.starts[rnd] if rnd else 0) + off, self.starts.get(rnd + 1, 1 << 30) - 1)

    def time_of(self, tick: int) -> tuple[int, int]:
        rnd = max((r for r, t in self.starts.items() if t <= tick), default=0)
        return rnd, tick - (self.starts[rnd] if rnd else 0)

    # ---- playing ----
    def run_to(self, r: Any, to: int) -> None:
        """Step ``r`` to tick ``to``; bananas are collected one tick before every grid tick."""
        from bloonsim.match.actions import CollectAt

        while r.tick < to and not r.over:
            t = int(r.tick)
            if t % D == D - 1:
                for c in r.observe(self.me, since_tick=t).my_board.collectables or ():
                    r.submit(self.me, CollectAt(float(c.x), float(c.y)), at_tick=t)
                nxt = t + 1
            else:
                nxt = t - t % D + D - 1
            if not r.step(min(to, nxt) - t):
                break

    def apply(self, r: Any, step: tuple, until: int = 1 << 30) -> bool:
        """Play ``step`` on ``r`` as the bot plays a plan step on the ladder: decided at the first of the bot's
        decision ticks (every ``BOT_PERIOD_TICKS``) at which it is due (``plan.clock``: its ticks into its round, at
        once when the round is over), landing ``REACTION_DELAY_TICKS`` later; ``r`` ends past the landing, where the
        bot can decide again. False when it would land after ``until`` (not played), the tower is not there, the
        cash does not cover it or the engine refuses."""
        from bloonsim.decision_core import plan as P
        from bloonsim.league.game import BOT_PERIOD_TICKS as PERIOD, REACTION_DELAY_TICKS as DELAY
        from bloonsim.match.actions import SendBloons

        rnd, off, kind, typ, x, y, arg = step
        if x is not None:
            p = self.loc(x, y)
            if p is None:
                self.why = "no tower"
                return False
            x, y = p
        t = max(self.tick_of(rnd, off) - PERIOD, int(r.tick))
        t += -t % PERIOD
        while True:
            if t + DELAY > until:
                self.why = "late"
                return False
            self.run_to(r, t)
            if r.over or int(r.tick) < t:  # the game ended (a rollout that no longer steps: the bot is dead)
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
                             ms, self.me, self.gd)
        if not acts or P.cost(acts, ms, self.me, self.gd) > float(ms.players[self.me].cash) + 1e-6:
            self.why = "no tower" if not acts else "cash"
            return False
        seqs = {r.submit(self.me, a, at_tick=t + DELAY).seq for a in acts}
        self.run_to(r, t + DELAY + 1)
        self.why = next((why for s, ok, why in r.poll_results() if s in seqs and not ok), None)
        return self.why is None

    def steps_of(self, rows: Sequence[tuple]) -> list[tuple]:
        """Recorded moves ``[(tick, action, tower type or None)]`` as steps: replayed here, each tower id read as
        the type and spot of the tower standing there (a wrong id: the only tower of the row's type)."""
        c, out = self.root.clone(), []
        for t, a, typ in rows:
            t = max(int(t), int(c.tick))
            self.run_to(c, t)
            name, tid = type(a).__name__, getattr(a, "tower_id", None)
            rnd, off = self.time_of(t)
            if name == "PlaceTower":
                st = (rnd, off, "place", str(a.tower), float(a.x), float(a.y), None)
            elif name == "SendBloons":
                st = (rnd, off, "eco", None, None, None, [str(a.bloonset), 1])
            elif name == "ActivatePower" and str(a.power) in PLAN_POWERS:
                st = (rnd, off, "power", None, a.x, a.y, str(a.power))
            elif name in ("UpgradeTower", "SellTower", "SetTargeting") and tid is not None:
                tw = _towers(c.observe(self.me, since_tick=t))
                tv = next((v for v in tw if int(v.id) == int(tid) and (typ is None or v.type_name == typ)), None)
                if tv is None:
                    alt = [v for v in tw if v.type_name == typ]
                    if len(alt) != 1:
                        continue
                    tv, a = alt[0], dataclasses.replace(a, tower_id=int(alt[0].id))
                kind = {"UpgradeTower": "upgrade", "SellTower": "sell", "SetTargeting": "target"}[name]
                st = (rnd, off, kind, str(tv.type_name), float(tv.x), float(tv.y),
                      int(a.path) if kind == "upgrade" else str(a.mode) if kind == "target" else None)
            else:
                continue
            c.submit(self.me, a, at_tick=t)
            p = None if st[4] is None else self.home_xy(st[4], st[5])
            if st[4] is None or p is not None:
                out.append(st if p is None else st[:4] + p + st[6:])
        return out

    # ---- the verdict ----
    def farm_rate(self, o: Any) -> float:
        from bloonsim.economy.ledger import farm_rate
        from bloonsim.economy.sells import ECO_TOWERS

        key = tuple(sorted((str(t.type_name), int(t.p1), int(t.p2)) for t in _towers(o) if t.type_name in ECO_TOWERS))
        if key not in self._rate:
            self._rate[key] = float(farm_rate(self.gd, list(key))) if key else 0.0
        return self._rate[key]

    def value(self, r: Any, mark: tuple) -> float:
        """W near of ``r``'s position at ``mark``'s verdict tick, less the charge of the planned power uses (the bot
        dead: ``lives_worth`` puts it below every live line, and the position it died in still orders the lines a
        recorded rush kills)."""
        from bloonsim.decision_core.plan import lives_worth
        from bloonsim.decision_core.react import POWER_USE_PRICE

        from ladder_lib.table import _fw

        o = r.observe(self.me, since_tick=int(r.tick))
        liq = float(o.me.cash or 0.0) + sum(float(t.sell_value or 0.0) for t in _towers(o))
        spent = sum(self.uses[str(p.power)] - int(p.uses_left) for p in o.me.powers or ()
                    if str(p.power) in PLAN_POWERS)
        return _fw(liq, float(o.me.income or 0.0), self.farm_rate(o), mark[1][0], mark[1][1], self.collect) + \
            lives_worth(int(r.lives(self.me))) - POWER_USE_PRICE * spent

    def playout(self, r: Any, known: Sequence[float] = ()) -> list[float]:
        """W near at every verdict tick of the line that stops at ``r``; a tick ``r`` is already past keeps its
        ``known`` value (the parent line's: later moves do not change it)."""
        c, ws = r.clone(), []
        for m, mark in enumerate(self.marks):
            if int(c.tick) > mark[0] + 1:
                ws.append(known[m])
            else:
                self.run_to(c, mark[0] + 1)
                ws.append(self.value(c, mark))
        return ws

    def _judge(self, game: dict) -> dict:
        from ladder_lib.table import judge_whole

        return judge_whole(game, self.ref, self.ctx, self.lp, self.k)

    def judge(self, r: Any) -> dict:
        """``table.judge_whole`` of ``r``'s position at the verdict tick, as a ladder game's."""
        from ladder_lib.game import snapshot

        j = self.k + 1
        if int(r.lives(self.me)) <= 0:
            return self._judge({"fid": self.fid, "seat": self.seat, "bot_slot": self.me, "snaps": {},
                                "end": {"bot_dead": True}})
        return self._judge({"fid": self.fid, "seat": self.seat, "bot_slot": self.me,
                            "snaps": {str(j): {"bot": snapshot(r.state, self.me, self.gd)}},
                            "round_ticks": {str(j + 1): self.T}})

    @staticmethod
    def brief(w: dict) -> dict:
        B, P, g = w.get("B") or {}, w.get("P") or {}, w.get("gap") or {}
        return {"pass": bool(w.get("counted")) and not w.get("fail"), "counted": w.get("counted"),
                "failed": w.get("failed"), "why": w.get("why"), "lives": B.get("lives"), "fw_near": B.get("fw_near"),
                "W_near": B.get("W_near"), "W_end": B.get("W_end"), "P_lives": P.get("lives"),
                "P_W_near": P.get("W_near"), "P_W_end": P.get("W_end"), "d_W_near": g.get("W_near"),
                "d_W_end": g.get("W_end")}

    def play(self, line: Sequence[tuple]) -> dict:
        """``line`` played here from the start: the ladder's verdict of round k on the plan (the line's steps of
        rounds up to k+1) as far as it has landed by T (with the search's own W there, the same number); the lives
        the plan alone keeps to T2; and the whole line's value."""
        plan = [st for st in line if st[0] <= self.k + 1]
        c = self.root.clone()
        for st in plan:
            if not self.apply(c, st, self.T) and self.why == "late":
                break
        self.run_to(c, self.T + 1)
        out = {**self.brief(self.judge(c)),
               "W_search": round(self.value(c, next(m for m in self.marks if m[0] == self.T)), 1)}
        for steps, key in ((plan, "lives_T2"), (line, "W_T2")):
            c = self.root.clone()
            for st in steps:
                self.apply(c, st)
            self.run_to(c, self.T2 + 1)
            out[key] = max(0, int(c.lives(self.me))) if key == "lives_T2" else round(self.value(c, self.marks[-1]), 1)
        return out

    def bound(self) -> float:
        """The mean over the verdict ticks of :meth:`bound_at`."""
        return sum(self.bound_at(*m) for m in self.marks) / len(self.marks)

    def bound_at(self, T: int, near: tuple, _end: tuple) -> float:
        """A true upper bound on W near at the verdict tick ``T``: lives cannot rise; cash arrives only as the start
        cash and the income payouts; ``V[i]``, the most a dollar in hand at payout i is worth at the tick, is the
        best of holding it (1), an eco send (its income at the best rate of the sends unlocked by the tick: the
        forward payouts, and each payout inside the window worth ``V`` then) and a farm tier (resale at most the
        price, the forward bananas, and its bananas of every round it touches worth at most ``V[i]``)."""
        from bloonsim.economy.ledger import farm_rate
        from bloonsim.economy.sells import ECO_TOWERS
        from bloonsim.lab.answers import NEW_TOWER, price_actions
        from bloonsim.league.takeover import payout_ticks
        from bloonsim.match.actions import PlaceTower, UpgradeTower

        o = self.root.observe(self.me, since_tick=int(self.root.tick))
        per = float(payout_ticks(self.gd))
        end = self.root.clone()
        self.run_to(end, T)
        menu = end.observe(self.me, since_tick=T).send_menu
        eco = max([float(s.income_change) / float(s.cost) for s in menu if s.unlocked and float(s.cost) > 0] + [0.0])
        ms, farm = self.root.state, 0.0
        for typ in (t for t in self.towers if t in ECO_TOWERS):  # bananas per round per dollar, the best tier set
            for a in range(5):
                for b in range(5):
                    acts = (PlaceTower(typ, 0.0, 0.0),) + tuple(UpgradeTower(NEW_TOWER, p) for p in [0] * a + [1] * b)
                    c = price_actions(ms, self.me, self.gd, acts)
                    if c:
                        farm = max(farm, float(farm_rate(self.gd, [(typ, a, b)])) / float(c))
        times = [float(self.root.tick)]  # the start cash, then every payout up to the tick
        t = float(self.root.tick) + float(o.next_income_in) * 60.0
        while t <= T:
            times.append(t)
            t += per
        n = len(times)
        V = [1.0] * n
        for i in range(n - 1, -1, -1):  # the later payouts first
            # a farm's bananas of a round come after the round's start and after the purchase: worth V then
            at = [max(i, max(j for j in range(n) if times[j] <= max(times[i], s))) for r, s in self.starts.items()
                  if s < T and self.starts.get(r + 1, 1 << 30) > times[i]]
            by_farm = (1.0 + farm * near[1] * self.collect + farm * sum(V[j] for j in at if j > i)) / \
                max(1e-9, 1.0 - farm * sum(1 for j in at if j == i))
            V[i] = max(1.0, eco * (near[0] + sum(V[i + 1:])), by_farm)
        inc = float(o.me.income or 0.0)
        self.bound_parts = {"eco_rate": round(eco, 4), "farm_rate": round(farm, 4), "V": [round(v, 2) for v in V],
                            "menu": [[s.bloonset, s.cost, s.income_change] for s in menu if s.unlocked]}
        from bloonsim.decision_core.plan import lives_worth

        return lives_worth(int(self.root.lives(self.me))) + inc * near[0] + \
            float(o.me.cash or 0.0) * V[0] + inc * sum(V[1:])


def _row_action(name: str, what: Any, a: Any, b: Any) -> Any:
    """A stored ladder-game row (``league.game.action_row``) back as its action (None: not a move of a line)."""
    from bloonsim.match import actions as A

    if name == "PlaceTower":
        return A.PlaceTower(str(what), float(a), float(b))
    if name == "UpgradeTower":
        return A.UpgradeTower(int(a), int(b))
    if name == "SellTower":
        return A.SellTower(int(a))
    if name == "SendBloons":
        return A.SendBloons(str(what), bool(a), bool(b))
    if name == "ActivatePower":
        return A.ActivatePower(str(what), a, b)
    if name == "SetTargeting":
        return A.SetTargeting(int(a), str(b))
    return None


class Node:
    __slots__ = ("rs", "obs", "line", "li", "ws", "val", "fresh", "keep")

    def __init__(self, rs: list, obs: list, line: tuple, li: int, ws: list, fresh: bool, keep: bool = False) -> None:
        self.rs, self.obs, self.line, self.li, self.ws, self.fresh, self.keep = rs, obs, line, li, ws, fresh, keep
        flat = [w for s in ws for w in s]  # per seat, per verdict tick
        self.val = sum(flat) / len(flat)


class Search:
    def __init__(self, seats: Sequence[Seat]) -> None:
        from ladder_lib.atoms import AtomSource

        self.seats = list(seats)
        s0 = self.seats[0]
        lp = dataclasses.replace(s0.lp, N_COVER=N_COVER, TARGETING_ATOMS=True)
        places = []  # the pros' spots, in the line's coordinates
        for s in self.seats:
            for _t, a, _ in s.pro:
                p = s.home_xy(a.x, a.y) if type(a).__name__ == "PlaceTower" else None
                if p is not None:
                    places.append(dataclasses.replace(a, x=p[0], y=p[1]))
        self.src = AtomSource.build(s0.root.state, s0.me, s0.gd, s0.towers, 1, lp, places)
        # the searched rounds: k (round 1: with the time before it) to the last one played
        self.layers = []
        for rnd in range(s0.k if s0.k > 1 else 0, min(s.rounds for s in seats) + 1):
            self.layers += [(rnd, o) for o in range(0, max(s.starts[rnd + 1] - s.starts.get(rnd, 0) for s in seats), D)]
        self.c: dict[str, int] = defaultdict(int)
        self.best: Node | None = None

    # ---- nodes ----
    def node(self, rs: list, line: tuple, li: int, known: Sequence = (), keep: bool = False) -> Node:
        ws = [s.playout(r, known[i] if known else ()) for i, (s, r) in enumerate(zip(self.seats, rs))]
        self.c["playouts"] += len(rs)
        n = Node(rs, [r.observe(s.me, since_tick=int(r.tick)) for s, r in zip(self.seats, rs)], line, li, ws, True,
                 keep)
        if self.best is None or n.val > self.best.val:
            self.best = n
        return n

    def act(self, rs: list, step: tuple) -> list | None:
        out = []
        for s, r in zip(self.seats, rs):
            c = r.clone()
            if not s.apply(c, step):
                return None
            out.append(c)
        return out

    def child(self, n: Node, rs: list, atom: tuple, li: int) -> Node | None:
        step = self.layers[li] + atom[0]
        rs2 = self.act(rs, step)
        if rs2 is None:
            self.c[f"refused: {step[2]} {next((s.why for s in self.seats if getattr(s, 'why', None)), 'no tower')}"] += 1
            return None
        return self.node(rs2, n.line + (step,), li, n.ws)

    def atoms(self, n: Node) -> tuple[list, list]:
        """(purchases, timed moves) of ``n``, each ``((kind, tower, x, y, arg), cost, is a farm)``; read on the
        first seat, the cash the least of the seats'."""
        src, o, s0 = self.src, n.obs[0], self.seats[0]
        cash = min(float(x.me.cash or 0.0) for x in n.obs)
        towers = _towers(o)
        buy, timed = [], []
        if n.fresh:
            pr = src._prices(o, n.rs[0])
            for (typ, x, y), c in pr["place"].items():
                if c is not None and not src._overlaps(typ, (x, y), towers):
                    buy.append((("place", typ, x, y, None), float(c), typ in src.eco))
            for tv in towers:
                for path in (0, 1):
                    c = pr["up"].get((int(tv.id), path))
                    if c is not None:
                        buy.append((("upgrade", str(tv.type_name), float(tv.x), float(tv.y), path), float(c),
                                    tv.type_name in src.eco))
            last = n.line[-1] if n.line else None
            if last is not None and last[2] == "place":  # the targeting of a tower, once, when it is placed
                tv = _tower_at(o, last[3], last[4], last[5])
                for m in (pr["modes"].get(int(tv.id), ()) if tv is not None else ()):
                    if tv.targeting is None or m != str(tv.targeting):
                        buy.append((("target", last[3], last[4], last[5], m), 0.0, False))
        for so in o.send_menu or ():
            c = float(so.cost)
            if so.unlocked and float(so.income_change) > 0.0 and 0.0 < c <= cash:
                timed.append((("eco", None, None, None, [str(so.bloonset), 1]), c, False))
                m = min(int(cash // c), int(s0.lp.SEND_QUEUE_LIMIT))
                if m >= 2:
                    timed.append((("eco", None, None, None, [str(so.bloonset), m]), c * m, False))
        for tv in towers:
            if float(tv.sell_value or 0.0) > 0.0:
                timed.append((("sell", str(tv.type_name), float(tv.x), float(tv.y), None), 0.0, False))
        for pw in o.me.powers or ():
            a = src._power_action(str(pw.power)) if str(pw.power) in PLAN_POWERS else None
            if a is not None and int(pw.uses_left) > 0 and float(pw.ready_in) <= 0.0:
                timed.append((("power", None, a.x, a.y, str(pw.power)), 0.0, False))
        return buy, timed

    def expand(self, n: Node) -> list[Node]:
        """The children of ``n``: every move it can make now, and (once) every purchase it cannot pay yet, bought at
        the first layer the cash of every seat allows when nothing else is done."""
        buy, timed = self.atoms(n)
        n.fresh = False
        cash = min(float(x.me.cash or 0.0) for x in n.obs)
        out = [self.child(n, n.rs, a, n.li) for a in timed + [a for a in buy if a[1] <= cash]]
        later = [a for a in buy if a[1] > cash]
        if later:
            ws = [r.clone() for r in n.rs]
            for lj in range(n.li + 1, len(self.layers)):
                for s, w in zip(self.seats, ws):
                    s.run_to(w, s.tick_of(*self.layers[lj]))
                cash = min(float(w.cash(s.me)) for s, w in zip(self.seats, ws))
                out += [self.child(n, ws, a, lj) for a in later if a[1] <= cash]
                later = [a for a in later if a[1] > cash]
                if not later:
                    break
        return [c for c in out if c is not None]

    def select(self, nodes: Sequence[Node]) -> list[Node]:
        """Duplicates merged on the state hashes; kept: the protected nodes, then up to ``WIDTH`` by value, every
        board's best before any board's second, at most ``GROUP`` of a board."""
        seen: set = set()
        groups: dict[tuple, list[Node]] = defaultdict(list)
        keep: list[Node] = []
        for n in sorted(nodes, key=lambda n: (not n.keep, -n.val, n.fresh)):
            h = tuple(r.state_hash() for r in n.rs)
            if h in seen:
                self.c["merged"] += 1
                continue
            seen.add(h)
            if n.keep:
                keep.append(n)
            else:
                o = n.obs[0]
                groups[(tuple(sorted((str(t.type_name), int(t.p1), int(t.p2)) for t in _towers(o))),
                        tuple(int(p.uses_left) for p in o.me.powers or ()))].append(n)
        ranked = sorted(((i, -n.val, j, n) for j, g in enumerate(groups.values()) for i, n in enumerate(g[:GROUP])),
                        key=lambda x: x[:3])
        self.c["cut"] += max(0, sum(len(g) for g in groups.values()) - min(WIDTH, len(ranked)))
        return keep + [x[3] for x in ranked[:WIDTH]]

    def wait(self, n: Node, li: int) -> Node:
        rs = [r.clone() for r in n.rs]
        for s, r in zip(self.seats, rs):
            s.run_to(r, s.tick_of(*self.layers[li]))
        return Node(rs, [r.observe(s.me, since_tick=int(r.tick)) for s, r in zip(self.seats, rs)], n.line, li, n.ws,
                    n.fresh, n.keep)

    def run(self, seeds: dict[str, list[tuple]], prefix: Sequence[tuple] = ()) -> dict[str, Any]:
        """``prefix``: the stored plan's steps of the rounds before the searched ones; they are played, and every
        line starts with them."""
        t0 = time.perf_counter()
        buckets: dict[int, list[Node]] = defaultdict(list)
        rs, line = [s.root.clone() for s in self.seats], ()
        for st in prefix:
            done = self.act(rs, st)
            if done is not None:
                rs, line = done, line + (tuple(st),)
        root = self.wait(self.node(rs, line, 0, keep=True), 0)
        buckets[0].append(root)
        follow = {name: {"n": root, "i": 0} for name in seeds}  # each seed's line so far, as a node

        def advance(f: dict, st: tuple, li: int) -> None:
            rs = self.act(f["n"].rs, st)
            f["i"] += 1
            if rs is not None:
                f["n"] = self.node(rs, f["n"].line + (st,), li, f["n"].ws, keep=True)

        for li, tl in enumerate(self.layers):
            for name, f in follow.items():  # the seed's moves before this layer, as a protected node
                n0 = f["n"]
                while f["i"] < len(seeds[name]) and seeds[name][f["i"]][:2] < tl:
                    advance(f, seeds[name][f["i"]], li)
                if f["n"] is not n0:
                    buckets[li].append(self.wait(f["n"], li))
            done = self.select(buckets.pop(li, []))
            for n in list(done):  # a child made now waits with its parent and is expanded at the next layer
                for c in self.expand(n):
                    (done if c.li == li else buckets[c.li]).append(c)
            if li + 1 < len(self.layers):
                buckets[li + 1] += [self.wait(n, li + 1) for n in self.select(done)]
            if li < 3 or li % 10 == 0:
                from bloonsim.fast.rollout import FALLBACK_TICKS

                r0 = done[0].rs[0] if done else None
                print(f"layer {li}/{len(self.layers)} {tl}: best {self.best.val:.0f}, {self.c['playouts']} playouts, "
                      f"{time.perf_counter() - t0:.0f} s, {len(done)} nodes, python ticks {dict(FALLBACK_TICKS)}, "
                      f"observation fallbacks {dict(getattr(r0, 'obs_fallbacks', None) or {})}", flush=True)
        out_seeds = {}
        for name, f in follow.items():  # the seeds' whole lines (nodes too: the best is never below one)
            for st in seeds[name][f["i"]:]:
                advance(f, st, len(self.layers) - 1)
            out_seeds[name] = f["n"]
        best = self.best
        source = next((name for name, n in out_seeds.items() if n.line == best.line), "search")
        bound = sum(s.bound() for s in self.seats) / len(self.seats)
        return {"best": {"source": source, "val": round(best.val, 1), "line": [list(st) for st in best.line],
                         "seats": {s.fid: s.play(best.line) for s in self.seats}},
                "seeds": {name: {"val": round(n.val, 1), "seats": {s.fid: s.play(n.line) for s in self.seats}}
                          for name, n in out_seeds.items()},
                "bound": round(bound, 1), "bound_parts": self.seats[0].bound_parts, "gap": round(bound - best.val, 1), "exhausted": self.c["cut"] == 0,
                "counts": dict(self.c), "layers": len(self.layers), "wall_s": round(time.perf_counter() - t0, 1)}


def plan_steps(line: Sequence[Sequence[Any]], seat: Seat, side: str) -> list[dict[str, Any]]:
    """A line as the steps of ``bloonsim/decision_core/plan.py`` for ``side`` (kinds buy / upgrade / sell / target /
    eco / power; ``round`` and ``offset`` the line's own; the spots mirrored from the line's side; an eco step's
    ``income`` is the income after its sends on ``seat``)."""
    tiers: dict[tuple, list[int]] = {}
    out = []
    c = seat.root.clone()
    for st in line:
        rnd, off, kind, typ, x, y, arg = st
        if rnd > seat.k + 1:  # the round searched beyond the plan
            break
        seat.apply(c, st)
        d: dict[str, Any] = {"kind": "buy" if kind == "place" else kind, "round": rnd, "offset": off}
        if typ is not None:
            d["tower"] = typ
        if x is not None:
            p = mirror(seat.gd, seat.map, seat.home, side, x, y)
            if p is None:
                continue
            d["spot"] = list(p)
        if kind == "upgrade":
            t = tiers.setdefault((typ, x, y), [0, 0])
            t[int(arg)] += 1
            d.update(path=int(arg), tier=t[int(arg)])
        elif kind in ("target", "power"):
            d["what"] = arg
        elif kind == "eco":
            d.update(what=arg[0], income=float(c.income(seat.me)))
        out.append(d)
    return out


def stored_line(map_name: str, side: str) -> list[tuple]:
    """The stored plan of the map side as a line (an eco step ``[set, None, income]``: :meth:`Seat.apply` plays it
    as the bot does)."""
    from bloonsim.decision_core import plan as P

    return [(s.round, s.offset, "place" if s.kind == "buy" else s.kind, s.tower, *(s.spot or (None, None)),
             s.path if s.kind == "upgrade" else [s.what, None, s.income] if s.kind == "eco" else
             s.what if s.kind in ("target", "power") else None) for s in P.load(map_name, side)]


# ------------------------------------------------------------------------------------------------------------------
# command lines
# ------------------------------------------------------------------------------------------------------------------
def _dir(vid: str, loadout: str, k: int) -> Path:
    from ladder_lib.params import out_dir

    return out_dir(vid, loadout, k) / "search"


def main_search_one(argv: Sequence[str] | None = None) -> int:
    """``ladder.py search-one``: the plan of one map side from its seats (``--fids``), written to
    ``ladder/<version>/<loadout>/r<K>/search/<map>_<side>.json``."""
    from ladder_lib.game import safe, write_json
    from ladder_lib.params import LadderParams
    from ladder_lib.ref import pool_refs
    from ladder_lib.table import Context

    ap = argparse.ArgumentParser(prog="tools/ladder.py search-one")
    ap.add_argument("--version", required=True, help="the ladder folder: the bot's games are read from it")
    ap.add_argument("--round", type=int, required=True, dest="k", help="K: the window is rounds 1..K+1, judged at T(K+2)")
    ap.add_argument("--fids", nargs="+", required=True)
    ap.add_argument("--loadout", default="own")
    a = ap.parse_args(list(argv) if argv is not None else None)
    t0 = time.perf_counter()
    ctx, lp = Context(pool_refs()), LadderParams()
    seats = []
    for fid in a.fids:
        s = Seat(fid, a.version, a.loadout, a.k, ctx, lp)
        print(f"seat {fid}: {s.map} {s.side}, " + (f"T {s.T}" if s.ok else f"its record ends before round {a.k + 2}")
              + f", {time.perf_counter() - t0:.0f} s", flush=True)
        seats += [s] if s.ok else []
    if not seats:
        return 0
    s0 = seats[0]
    sides = SIDES if mirrored(s0.gd, s0.map) else (s0.side,)
    if any(s.map != s0.map or s.side not in sides for s in seats):
        print("search-one: the seats are not of one map (or of one side of a map whose sides are not mirrored)",
              file=sys.stderr)
        return 2
    for s in seats:
        s.home = s0.side
    # the stored plan: its rounds before k are played and kept (round 1 starts afresh), the rest is a seed
    stored = stored_line(s0.map, s0.side)
    prefix = [st for st in stored if a.k > 1 and st[0] < a.k]
    seeds = {"plan": stored[len(prefix):]}
    for s in seats:
        seeds[f"pro:{s.fid}"] = [st for st in s.steps_of(s.pro) if st[0] >= a.k or a.k == 1]
        if s.bot is not None:
            seeds[f"bot:{s.fid}"] = [st for st in s.steps_of(s.bot) if st[0] >= a.k or a.k == 1]
    res = Search(seats).run(seeds, prefix)
    res.update({"schema": SCHEMA, "map": s0.map, "side": s0.side, "k": a.k, "loadout": a.loadout,
                "towers": list(s0.towers), "powers": list(s0.powers), "fids": [s.fid for s in seats],
                "asked": list(a.fids), "ladder": {s.fid: s.ladder for s in seats},
                "steps": {sd: plan_steps(res["best"]["line"], s0, sd) for sd in sides},
                "lives": min(v["lives_T2"] for v in res["best"]["seats"].values()),
                "python_ticks": [int(s.root.python_ticks) for s in seats],
                "wall_s": round(time.perf_counter() - t0, 1)})
    write_json(_dir(a.version, a.loadout, a.k) / f"{safe(s0.map)}_{safe(s0.side)}.json", res)
    print("\n".join(show_lines(res)))
    return 0


def main_search(argv: Sequence[str] | None = None) -> int:
    """``ladder.py search``: one ``search-one`` per map side of the ladder's seats (``--maps`` / ``--fids`` narrow
    them), in child processes; then one plan file per map, ``ladder/<version>/plans/<map>.json``."""
    from bloonsim.league import version as V
    from bloonsim.league.row import seat_of_fid
    from bloonsim.league.takeover import run_procs

    from ladder_lib.game import safe, script_path, survival_fids
    from ladder_lib.table import seat_row

    ap = argparse.ArgumentParser(prog="tools/ladder.py search")
    ap.add_argument("--version", required=True)
    ap.add_argument("--round", type=int, required=True, dest="k")
    ap.add_argument("--maps", nargs="*", default=None)
    ap.add_argument("--fids", nargs="*", default=None)
    ap.add_argument("--loadout", default="own")
    ap.add_argument("--procs", type=int, default=3)
    ap.add_argument("--rerun", action="store_true", help="search again the map sides whose result is on disk")
    a = ap.parse_args(list(argv) if argv is not None else None)
    from bloonsim.data.gamedata import load_game_data

    groups: dict[tuple, list[str]] = defaultdict(list)
    one: dict[str, bool] = {}  # per map: its sides are one track mirrored, so it has one plan
    for fid in a.fids or survival_fids():
        row = seat_row(seat_of_fid(fid))
        m = str(row.get("map"))
        if not a.maps or m in a.maps:
            if m not in one:
                one[m] = mirrored(load_game_data(None, str(row.get("mode") or "Arena"),
                                                 str(row.get("ruleset") or "Default")), m)
            groups[(m, "both" if one[m] else str(row.get("side")))].append(fid)
    print(f"maps whose sides are not mirrored (a plan per side): {sorted(m for m, v in one.items() if not v)}")
    root = Path(__file__).resolve().parents[2]
    od = _dir(a.version, a.loadout, a.k)
    jobs = [(key, V.game_cmd(root, str(script_path()), "search-one", "--version", a.version, "--round", str(a.k),
                             "--loadout", a.loadout, "--fids", *fids),
             od / "_proc" / f"{safe(key[0])}_{safe(key[1])}.log") for key, fids in sorted(groups.items())
            if a.rerun or not any(json.loads(f.read_text(encoding="utf-8")).get("asked") == fids
                                  for f in od.glob(f"{safe(key[0])}_*.json"))]
    print(f"search {a.version} r{a.k} {a.loadout}: {len(jobs)} of {len(groups)} plans to search, "
          f"{sum(map(len, groups.values()))} seats, {a.procs} at a time", flush=True)
    t0 = time.perf_counter()
    run_procs(jobs, a.procs, 7200.0, lambda key, rc, log: print(f"{key[0]} {key[1]}: rc {rc}", flush=True))
    # the files of bloonsim/decision_core/plan.py; a side with no seat keeps what the file holds
    from bloonsim.decision_core import plan as P

    for f in sorted(od.glob("*.json")):
        r = json.loads(f.read_text(encoding="utf-8"))
        for side, steps in r["steps"].items():
            P.save(r["map"], side, steps, r["lives"])
    print(f"search: wall {time.perf_counter() - t0:.0f} s, plans -> {P.PLANS_DIR}")
    print("\n".join(table_lines(od)))
    return 0


def main_rounds(argv: Sequence[str] | None = None) -> int:
    """``ladder.py rounds --from A --to B --procs N``: for each round in turn the search (it starts from the stored
    plans and writes the longer ones back), then the ladder games of the recorded seats to that round with those
    plans, then one line: the seats passing the verdict in the search and on the ladder, the wall time. A round
    whose line is on disk (``ladder/<version>/own/r<K>/ROUND.txt``) is not done again without ``--rerun``; a round
    that was stopped goes on from the plans and games it has. What the search and the games print goes to
    ``rounds.log`` beside it."""
    import contextlib

    from ladder_lib.game import main_run
    from ladder_lib.params import out_dir
    from ladder_lib.table import write_table

    ap = argparse.ArgumentParser(prog="tools/ladder.py rounds")
    ap.add_argument("--from", type=int, required=True, dest="a")
    ap.add_argument("--to", type=int, required=True, dest="b")
    ap.add_argument("--procs", type=int, default=6)
    ap.add_argument("--version", default="rounds", help="the ladder folder of the results")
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
            main_search(["--version", a.version] + args)
            main_run(["--version", "worktree", "--out-version", a.version] + args)
            vk = write_table(a.version, "own", k)[1]
        res = [json.loads(f.read_text(encoding="utf-8")) for f in sorted(_dir(a.version, "own", k).glob("*.json"))]
        sp = [bool(v.get("pass")) for r in res for v in r["best"]["seats"].values()]
        lw = [not w.get("fail") for w in (v.get("whole") or {} for v in vk) if w.get("counted")]
        line = (f"round {k}: {len(res)} plans; passing the verdict: search {sum(sp)} of {len(sp)} seats, ladder "
                f"{sum(lw)} of {len(lw)} counted; wall {time.perf_counter() - t0:.0f} s")
        (od / "ROUND.txt").write_text(line + "\n", encoding="utf-8")
        print(line, flush=True)
    return 0


def _fmt(v: Any) -> str:
    return "-" if v is None else f"{v:.0f}" if isinstance(v, float) else str(v)


def show_lines(res: dict) -> list[str]:
    out = [f"{res['map']} {res['side']} r{res['k']} {res['loadout']}: best {res['best']['val']} ({res['best']['source']})"
           f", bound {res['bound']}, gap {res['gap']}, exhausted {res['exhausted']}, {res['wall_s']} s, "
           f"{res['counts']}, python ticks {res.get('python_ticks')}"]
    out.append(f"  bound parts: {res.get('bound_parts')}")
    for st in res["steps"][res["side"]]:
        out.append(f"  r{st['round']}+{st['offset']}: " + " ".join(
            f"{st[x]}" for x in ("kind", "tower", "what", "spot", "path", "tier", "income") if x in st))
    out += ["", "| seat | line | pass | lives | W near | d W near | d W end | P lives | P W near |", "|---|" * 1 + "---|" * 8]
    for fid in res["fids"]:
        rows = [("plan", res["best"]["seats"][fid]), ("bot's ladder game", res["ladder"].get(fid))]
        rows += [(name, sd["seats"][fid]) for name, sd in res["seeds"].items() if name.endswith(fid)]
        for label, v in rows:
            v = v or {}
            out.append(f"| {fid} | {label} | {v.get('pass')} | {_fmt(v.get('lives'))} | {_fmt(v.get('W_near'))} | "
                       f"{_fmt(v.get('d_W_near'))} | {_fmt(v.get('d_W_end'))} | {_fmt(v.get('P_lives'))} | "
                       f"{_fmt(v.get('P_W_near'))} |")
    return out


def table_lines(od: Path) -> list[str]:
    """Every seat of the results in ``od``: the plan against the pro (the verdict) and against the bot's game."""
    out = ["| map side | seat | plan passes | plan d W near | bot's game passes | plan - bot W near | plan - best seed "
           "(mean W) | source | gap | s |", "|---|---|---|---|---|---|---|---|---|---|"]
    n = passed = bot_passed = above = with_bot = 0
    wall = 0.0
    for f in sorted(od.glob("*.json")):
        r = json.loads(f.read_text(encoding="utf-8"))
        wall += float(r["wall_s"])
        seed = max((sd["val"] for sd in r["seeds"].values()), default=r["best"]["val"])
        for fid in r["fids"]:
            v, b = r["best"]["seats"][fid], r["ladder"].get(fid) or {}
            n += 1
            passed += bool(v.get("pass"))
            bot_passed += bool(b.get("pass"))
            d = None if b.get("W_near") is None or v.get("W_near") is None else v["W_near"] - b["W_near"]
            with_bot += d is not None
            above += d is not None and d > 0
            out.append(f"| {r['map']} {r['side']} | {fid} | {v.get('pass')} | {_fmt(v.get('d_W_near'))} | "
                       f"{b.get('pass')} | {_fmt(d)} | {_fmt(r['best']['val'] - seed)} | {r['best']['source']} | "
                       f"{'exhausted' if r['exhausted'] else _fmt(r['gap'])} | {_fmt(r['wall_s'])} |")
    out += ["", f"{n} seats: the plan passes the verdict on {passed}, the bot's ladder game on {bot_passed}; the plan "
                f"is above the bot's game (W near) on {above} of {with_bot}; search time {wall:.0f} s in all."]
    return out


def main_search_show(argv: Sequence[str] | None = None) -> int:
    """``ladder.py search-show``: one map side's result (``--map --side``), or with neither the table of all."""
    from ladder_lib.game import safe

    ap = argparse.ArgumentParser(prog="tools/ladder.py search-show")
    ap.add_argument("--version", required=True)
    ap.add_argument("--round", type=int, required=True, dest="k")
    ap.add_argument("--loadout", default="own")
    ap.add_argument("--map", default=None)
    ap.add_argument("--side", default=None)
    a = ap.parse_args(list(argv) if argv is not None else None)
    od = _dir(a.version, a.loadout, a.k)
    if a.map is None:
        print("\n".join(table_lines(od)))
        return 0
    for f in sorted(od.glob(f"{safe(a.map)}_{safe(a.side or '*')}.json")):
        print("\n".join(show_lines(json.loads(f.read_text(encoding="utf-8")))))
    return 0
