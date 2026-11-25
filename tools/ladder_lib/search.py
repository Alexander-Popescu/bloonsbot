"""The plan search (``docs/league/SEARCH_V2.md``): one line of play per map, found with no opponent in it.

The game searched is the map with the bot's fixed loadout against a player who does nothing (his lives raised so the
round bloons do not end the match): the only bloons are the game's own rounds, on the simulator's round clock. A
line is a tuple of steps ``(round, ticks into the round, kind, tower, x, y, arg)``; kinds place / upgrade (arg the
path) / eco (arg ``[bloonset, n, the income after it]``) / power (arg the power: Red Hot Spikes). Never a sale, never
a boost. A step is played as the bot plays a plan step (:meth:`Game.apply`: the rule ``plan.due`` on the bot's
decision ticks, landing after its delay).

The value of a line is the mean, over the ends of the searched rounds, of the one score of its board there
(``plan.score``: survive first, then at least half the lives, then the economy ``plan.economy``; no prices):

* inside a round: the score of the line when nothing more is done and only the round bloons come, by simulating;
* for the lines the beam keeps at a round's end, the economy is read ``FORWARD_ROUNDS`` rounds later, the line
  played on by one fixed reinvestment rule (:meth:`Game.forward`), with the lives it has at the round's end;
* for the same lines, the rush test A on the board at the round's end (:meth:`Game.test`): the budget is the most
  cash and sales of the boards tested in the round (everything an opponent has); of its rushes the one that hurts
  the board most, forked with the bot's live reactions defending, the line as its plan, first with no Tower Boost
  use, then, if it dies, with the uses the line has left of the match's (``Game.boost_uses``; the uses a test
  needs are gone for the line's later tests). A line that dies is dead at that round end (the later the better);
  one that lives keeps its score. Nothing done in the test is a step of the line.

The defence requirement of round k (:meth:`Game.requirement`), computed before the search on the board of the
stored plan's rounds before k: the purchases with which that board, played to the start of round k+1 with nothing
bought and its cash 0 there, holds round k+1 (:meth:`Game.holds`, the live hold bar in two forks: the round's own
bloons with the towers alone; and, the peer being the stored plan played through its round k, of the rushes his
income at the start of round k+1 pays for over the income payouts of his round k+1 the one that takes most lives
from the towers alone, forked with the bot defending as live but placing no new tower, no power of ours, no
sale), chosen greedily by lives saved per dollar. Every line has them by the end of round k: they are offered at every layer of round k; at round k's end a
line that misses some buys them there, as steps of round k at the offset ``AT_END`` (played when round k is over),
both when it is valued (its cash short: the score of one life below half with the dollars missing as its economy)
and when it is kept (:meth:`Search.require`: not a line whose own board holds, judged as the requirement is, its
cash 0; of the others the lines with the fewest steps left unbought are kept, the rest dropped).

The search is a beam over the plan clock (layers ``D`` ticks apart inside each round). A node is expanded once a
round with every purchase, bought now or at the first layer of the round the cash allows; eco sends and Red Hot
Spikes are offered at every layer. A round at whose end every kept line is dead to its tests is searched once
more from the same round starts with the tests inside it: the lines that bought defence in the round come first
in the order, a line is tested (test A) when it is first kept after a purchase (its plan in that test ends at the purchase:
its later steps are not chosen yet) and one that dies is passed over for the next in the order
(``Search.select``); the lines that come out then get the round-end tests with their whole line, as in a first
search. A round costs at most its search twice plus 2 x ``WIDTH`` tests A a
selection of the second search. Round k's search plays the stored plan's rounds before k, searches rounds k to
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
#: the rounds a kept line is played on past a round's end before its economy is read, and the defence purchases
#: tried in one of them. At most WIDTH x 3 round ends x FORWARD_ROUNDS x (1 + DEF_TRIES) = 1536 rounds a search
FORWARD_ROUNDS, DEF_TRIES = 4, 3
#: the power the plan may spend: Red Hot Spikes, free (the owner: they cost nothing and are useless after a few
#: rounds). The boosts are never plan moves
PLAN_POWERS: tuple[str, ...] = ("TrackPower_RedHotSpikes",)
#: the offset of a requirement step in its round k: past every round's length, so ``plan.due`` plays it at once
#: when round k is over (the first decision tick of round k+1)
AT_END = 100_000
SIDES = ("left", "right")
ME, HIM = 0, 1
TOWER_BOOST = "TowerPower_Boost"


def _boosts(ms: Any) -> int:
    return sum(int(t.uses) for t in ms.players[ME].powers if str(t.power) == TOWER_BOOST)


def _towers(o: Any) -> list[Any]:
    return [t for t in (o.my_board.towers or ()) if str(t.kind) == "tower"]


def mirror(gd: Any, map_name: str, src: str, dst: str, x: float, y: float) -> tuple[float, float] | None:
    """The spot ``(x, y)`` of side ``src`` on side ``dst`` (``maps_ai.placement._mirror``, the one mirror of the
    repository: the map's stored transform)."""
    if src == dst:
        return float(x), float(y)
    from types import SimpleNamespace

    from bloonsim.maps_ai.placement import _mirror

    return _mirror(SimpleNamespace(gd=gd, map_name=map_name, side=dst), float(x), float(y), src)


def mirrored(map_name: str) -> bool:
    """Whether ``map_name`` has a stored side transform (``maps_ai/mirror.json``, ``tools/mirror_scan.py``): then the
    map has one plan, its spots moved to the other side."""
    from bloonsim.maps_ai.mirror import transform

    return transform(map_name) is not None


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

    def __init__(self, map_name: str, side: str, k: int, lp: Any) -> None:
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
        G.raise_lives(ms, HIM)  # no player object here: the forks of the search never try a kill
        self.root = Rollout(ms, gd, copy=False, require_native=False)
        #: the Tower Boost uses of a match: a line may need the boost in at most this many of its tests
        self.boost_uses = sum(int(t.max_uses) for t in ms.players[ME].powers if str(t.power) == TOWER_BOOST)
        #: the defence requirement of round k (:meth:`requirement`): (kind, tower, x, y, path, tier, cost) in order, the
        #: peer budget it holds against and the peer's length of round k+1 in ticks
        self.req: list[tuple] = []
        self.req_budget, self.req_ticks = 0.0, 0
        #: the searched rounds (round 1: with the time before it), and those whose end is valued: the plan's rounds
        #: up to k+1 are not the last ones searched, so a line cannot win by being weak in the round after it
        self.rounds = list(range(self.k if self.k > 1 else 0, self.k + 3))
        self.marks = [m for m in self.rounds if m >= 1]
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
    def value(self, r: Any, lives: int | None = None) -> float:
        """The one score of ``r``'s position (``plan.score``): its economy (``plan.economy``: cash and what the
        towers sell for, the income and the farms to the end round) and its lives (``lives``: those of the board
        ``r`` was played on from); dead, the tick (with ``lives``: no economy)."""
        from bloonsim.decision_core import plan as P

        if r.over or int(r.lives(ME)) <= 0:
            return P.score(0.0, lives or 0, int(r.tick))
        o = r.observe(ME, since_tick=int(r.tick))
        liq = float(o.me.cash or 0.0) + sum(float(t.sell_value or 0.0) for t in _towers(o))
        return P.score(P.economy(liq, float(o.me.income or 0.0), self.src.farm_rate(o), int(r.round), self.gd),
                       int(r.lives(ME)) if lives is None else lives)

    def invest(self, r: Any) -> None:
        """Play ``r`` to the end of its round by the fixed reinvestment rule. On every plan-clock tick, of the
        economy purchases (a farm at a free spot, the next farm upgrade on either path, an eco send) the one whose
        cost is earned back soonest, counting the wait until the cash flow covers it: (cost - cash) / (income and
        bananas a tick) + cost / (the income or bananas a tick it adds; ``ledger.farm_rate`` x ``FARM_COLLECT``
        over the round's length). It is bought when the cash covers it (a send: as many as the cash and
        ``SEND_QUEUE_LIMIT`` allow), else nothing is."""
        from bloonsim.constants import TICK_RATE_HZ
        from bloonsim.decision_core import plan as P
        from bloonsim.economy.ledger import farm_rate, round_ticks
        from bloonsim.match.actions import PlaceTower, SendBloons, UpgradeTower

        src, gd, rnd = self.src, self.gd, int(r.round)
        farm = P.FARM_COLLECT / round_ticks(gd, max(1, rnd))  # bananas a round -> cash a tick
        pay = float(gd.rules.give_cash_timer) * TICK_RATE_HZ
        while not r.over and r.round == rnd:
            o = r.observe(ME, since_tick=int(r.tick))
            cash, towers, pr = float(o.me.cash or 0.0), _towers(o), src._prices(o, r)
            opts = []  # (cost, cash a tick it adds, actions)
            for (typ, x, y), c in pr["place"].items():
                if typ in src.eco and c is not None and not src._overlaps(typ, (x, y), towers):
                    opts.append((c, farm_rate(gd, [(typ, 0, 0)]) * farm, (PlaceTower(typ, x, y),)))
            for tv in towers:
                typ, tiers = str(tv.type_name), (int(tv.p1), int(tv.p2))
                for path in (0, 1) if typ in src.eco else ():
                    c, up = pr["up"].get((int(tv.id), path)), (tiers[0] + (path == 0), tiers[1] + (path == 1))
                    if c is not None:
                        opts.append((c, (farm_rate(gd, [(typ, *up)]) - farm_rate(gd, [(typ, *tiers)])) * farm,
                                     (UpgradeTower(int(tv.id), path),)))
            for so in o.send_menu or ():
                if so.unlocked and float(so.cost) > 0.0:
                    n = max(1, min(int(cash // float(so.cost)), int(self.lp.SEND_QUEUE_LIMIT)))
                    opts.append((float(so.cost), float(so.income_change) / pay, (SendBloons(str(so.bloonset)),) * n))
            flow = float(o.me.income or 0.0) / pay + src.farm_rate(o) * farm
            c, _up, acts = min((x for x in opts if x[1] > 0.0), default=(0.0, 0.0, ()),
                               key=lambda x: max(0.0, x[0] - cash) / max(flow, 1e-9) + x[0] / x[1])
            for a in acts if c <= cash else ():
                r.submit(ME, a)
            t = int(r.tick)
            self.run(r, D, rnd + 1)
            if int(r.tick) == t:
                break

    def forward(self, r: Any) -> float:
        """The score of the board ``r`` (a round's end) with its economy read ``FORWARD_ROUNDS`` rounds later, the
        round bloons only, each round played by :meth:`invest`. A round that ends below half the lives (below
        half already: with a life lost) or dead is played again from its start with one more defence purchase,
        the first of ``react.answers`` the cash pays (no sale, no boost), at most ``DEF_TRIES`` times. The lives
        scored are ``r``'s; a line dead at the end scores no economy."""
        from bloonsim.decision_core import plan as P
        from bloonsim.decision_core import react as R
        from bloonsim.league.game import REACTION_DELAY_TICKS as DELAY

        c = r.clone()
        for _ in range(FORWARD_ROUNDS):
            for i in range(DEF_TRIES + 1):
                p = c.clone()
                self.invest(p)
                if not p.over and int(p.lives(ME)) >= min(int(c.lives(ME)), P.HALF_LIVES):
                    break
                a = next((a for a in R.answers(c.state, ME, self.gd, self.towers) if not a.sells and not a.short
                          and a.group != 3),
                         None) if i < DEF_TRIES else None
                if a is None:
                    break
                for x in a.actions:
                    c.submit(ME, x)
                self.run(c, DELAY + 1)
            c = p
            if c.over:
                break
        return self.value(c, int(r.lives(ME)))

    def playout(self, r: Any, known: Sequence[float] = ()) -> list[float]:
        """The score at every valued round end of the line that stops at ``r``, with the round bloons only; a round
        end ``r`` is past keeps its ``known`` value (the parent line's: later moves do not change it). At the end
        of round k the line buys the steps of the requirement it is missing (:meth:`missing`) as steps of round k
        at ``AT_END``, as :meth:`Search.require` does; when its cash there does not pay for them, its score there is
        that of one life below half with the dollars missing as its economy (``plan.score``)."""
        from bloonsim.decision_core import plan as P

        c, ws = r.clone(), []
        for i, m in enumerate(self.marks):
            if c.round > m:
                ws.append(known[i])
            else:
                self.run(c, rnd=m + 1)
                miss = self.missing(c) if m == self.k else []
                short = sum(p for _a, p in miss) - float(c.cash(ME))
                paid = all(self.apply(c, (m, AT_END) + a) for a, _p in miss)
                ws.append(self.value(c) if paid or c.over else
                          P.score(-max(0.0, short), min(int(c.lives(ME)), P.HALF_LIVES) - 1))
        return ws

    # ---- the defence requirement ----
    def payouts(self, ticks: int) -> int:
        """The income payouts in ``ticks`` ticks (``give_cash_timer``)."""
        from bloonsim.constants import TICK_RATE_HZ

        return int(ticks) // int(float(self.gd.rules.give_cash_timer) * TICK_RATE_HZ)

    def holds(self, ms: Any, steps: Sequence[Any] = ()) -> tuple[bool, str, int]:
        """Whether the board ``ms`` (at the start of round k+1) holds round k+1, by the live hold bar
        (``react.defend``: ``DEFEND_MARGIN`` times the lives a fork loses are at most ``plan.spare`` of the
        board's lives), in two forks, its cash 0 at the start and none of our powers left in both:

        * the round's own bloons, for the peer's length of the round (``req_ticks``), the towers standing alone
          (no think): live, a fork that does not hold makes the bot leave the plan;
        * a peer's rush: of ``react.rushes`` for the peer budget (``req_budget``) the one that takes most lives
          from the towers standing alone, forked with the bot defending as live but placing no new tower (``steps``
          its plan, the income the engine pays, no sale: the upgrades of the standing towers are its answers),
          until the rush is out and its bloons are gone (at most ``react.RUSH_TICKS``, as in :meth:`test`).

        (Whether it holds, the rush and the round bloons' loss in words, the larger loss of the two.)"""
        import math

        from bloonsim.decision_core import plan as P
        from bloonsim.decision_core import react as R
        from bloonsim.match.snapshot import clone_state

        ms, kw = clone_state(ms), dict(by=HIM, ticks=R.RUSH_TICKS)
        ms.players[HIM].cash, ms.players[ME].cash = self.req_budget, 0.0
        for t in ms.players[ME].powers:  # no use left: a line may spend its Red Hot Spikes as plan steps in round k
            t.uses = int(t.max_uses)
        alone = R.run(ms, ME, self.gd, steps=steps, ticks=self.req_ticks)[0]
        words, stream = max(((x[0], x[3]) for x in R.rushes(ms, HIM, self.gd, self.req_budget)),
                            default=("no send", []), key=lambda s: R.run(ms, ME, self.gd, stream=s[1], **kw)[0])
        lost = max(alone, R.run(ms, ME, self.gd, stream=stream, towers=(), steps=steps, sales=False, **kw)[0])
        return (math.ceil(lost * R.DEFEND_MARGIN) <= P.spare(int(ms.players[ME].lives)),
                f"{words} (the round bloons alone: {alone})", lost)

    def _put(self, ms: Any, act: Any) -> Any:
        """``ms`` with ``act`` played on it at once, its cash not counted (None: refused)."""
        from bloonsim.fast import Rollout
        from bloonsim.match.snapshot import clone_state

        s = clone_state(ms)
        cash, s.players[ME].cash = float(s.players[ME].cash), 1e9
        r = Rollout(s, self.gd, copy=False, require_native=False)
        seq = r.submit(ME, act, at_tick=int(r.tick)).seq
        r.step(1)
        ok = [ok for q, ok, _why in r.poll_results() if q == seq]
        if not (ok and ok[0]):
            return None
        out = clone_state(r.state)
        out.players[ME].cash = cash
        return out

    def requirement(self, r: Any, line: Sequence[tuple], peer: Sequence[tuple] = ()) -> list[tuple]:
        """The defence requirement of round k: the board ``r`` (of the steps ``line``) played to the start of
        round k+1 with nothing bought, its cash 0 there, must hold there (:meth:`holds`, ``line`` its plan); while
        it does not, of every next upgrade of a standing tower that is not a farm and every new tower that is not
        a farm at the search's spots for it (their cost not taken from the cash), the one that saves the most
        lives per dollar (each candidate's board judged by :meth:`holds`; an upgrade before a new tower within
        10% of it) is added, until it holds or nothing saves a life. The peer: ``r`` with ``peer`` played on it
        (the stored plan's steps of round k: round k of the line the last search kept as its best). The peer
        budget: his income at the start of round k+1 times the income payouts in his round k+1 with nothing more
        done. Its steps in order: (kind, tower, x, y, path, tier after it, cost)."""
        from bloonsim.decision_core import plan as P
        from bloonsim.decision_core import react as R
        from bloonsim.fast import Rollout
        from bloonsim.match.actions import PlaceTower, UpgradeTower
        from bloonsim.match.snapshot import clone_state

        t0, n0, rnd, src, steps = time.perf_counter(), R.FORKS[0], self.k + 1, self.src, steps_of(line)
        p = r.clone()
        for st in peer:
            self.apply(p, st)
        self.run(p, rnd=rnd)
        f = p.clone()
        self.run(f, rnd=rnd + 1)
        self.req_ticks = length = int(f.tick) - int(p.tick)
        self.req_budget = budget = float(p.income(ME)) * self.payouts(length)
        c = r.clone()
        self.run(c, rnd=rnd)
        ms = clone_state(c.state)
        ok, words, lost = self.holds(ms, steps)
        was, req, names, cost = lost, [], [], 0.0
        while not ok:
            rr = Rollout(clone_state(ms), self.gd, copy=False, require_native=False)
            o = rr.observe(ME, since_tick=int(rr.tick))
            towers, pr = _towers(o), src._prices(o, rr)
            cands = []  # (is an upgrade, step, action, cost, words)
            for tv in towers:
                typ, tiers = str(tv.type_name), (int(tv.p1), int(tv.p2))
                for path in () if typ in src.eco else (0, 1):
                    price = pr["up"].get((int(tv.id), path))
                    if price:
                        up = (tiers[0] + (path == 0), tiers[1] + (path == 1))
                        cands.append((True, ("upgrade", typ, float(tv.x), float(tv.y), path, up[path], float(price)),
                                      UpgradeTower(int(tv.id), path), float(price),
                                      f"{P.NAMES.get(typ, typ)} {up[0]}/{up[1]}"))
            for (typ, x, y), price in pr["place"].items():
                if typ not in src.eco and price and not src._overlaps(typ, (x, y), towers):
                    cands.append((False, ("place", typ, x, y, None, 0, float(price)), PlaceTower(typ, x, y),
                                  float(price), f"{P.NAMES.get(typ, typ)} at ({x:.0f},{y:.0f})"))
            scored = []  # (lives saved per dollar, is an upgrade, step, its board, its cost, words, its result)
            for up, st, act, price, w in cands:
                b = self._put(ms, act)
                if b is not None:
                    res = self.holds(b, steps)
                    if lost - res[2] >= 1:
                        scored.append(((lost - res[2]) / price, up, st, b, price, w, res))
            if not scored:
                names.append("cannot be held: nothing more saves a life")
                break
            best = max(scored, key=lambda x: x[0])
            ups = [x for x in scored if x[1]]
            if not best[1] and ups and max(x[0] for x in ups) >= 0.9 * best[0]:
                best = max(ups, key=lambda x: x[0])
            _g, _up, st, ms, price, w, (ok, words, lost) = best
            req.append(st)
            names.append(w)
            cost += price
        print(f"requirement r{rnd}: {', '.join(names) or 'nothing'}: worst row {words} loses {lost} (was {was}), "
              f"allowance {P.spare(int(ms.players[ME].lives))}, peer ({len(peer)} stored steps of round {self.k}): "
              f"income {float(p.income(ME)):.0f}, round {length} ticks, {self.payouts(length)} payouts, "
              f"budget {budget:.0f}; cost ${cost:,.0f}, {R.FORKS[0] - n0} forks, {time.perf_counter() - t0:.0f} s",
              flush=True)
        return req

    def missing(self, r: Any) -> list[tuple]:
        """The steps of the requirement the board ``r`` does not have, as (atom ``(kind, tower, x, y, arg)``, its
        cost) in order (a tower at a step's spot within ``plan.SPOT_PX``, its path tier at least the step's)."""
        import math

        from bloonsim.decision_core import plan as P

        towers = _towers(r.observe(ME, since_tick=int(r.tick))) if self.req else ()
        out = []
        for kind, typ, x, y, path, tier, cost in self.req:
            t = next((t for t in towers if str(t.type_name) == typ
                      and math.dist((float(t.x), float(t.y)), (x, y)) <= P.SPOT_PX), None)
            if t is None or (kind == "upgrade" and (int(t.p1), int(t.p2))[path] < tier):
                out.append(((kind, typ, x, y, path), cost))
        return out

    def test(self, ms: Any, budget: float, steps: Sequence[Any] = (), boosts: int = 0
             ) -> tuple[int | None, int, int, str]:
        """Defence capability: whether the board ``ms`` (ours to change) survives the rush ``budget`` pays for that
        hurts it most, with the lives it has: (None when it does, else the ticks to its death; the Tower Boost
        uses it needed; the lives lost; the rush in words). The rush: of ``react.rushes`` (the ``RUSH_N`` largest
        sets, plain, camo, regrow, camo regrow: at most 12 forks) the one that takes most lives from the board as
        it stands. It is then forked with the bot defending as live with ``steps`` (the line) as its plan
        (``react.defend`` on every think, landing after the live delay, in the order of ``react.answers``) until
        the rush is gone: first with no Tower Boost use left (it lives: no use is needed, the purchases and sales
        hold it), and when it dies so, once more with the ``boosts`` uses the line has left (the uses made in that
        fork are the ones needed). At most 14 forks."""
        from bloonsim.decision_core import react as R

        ms.players[HIM].cash = float(budget)
        kw = dict(by=HIM, ticks=R.RUSH_TICKS)
        words, stream = max(((x[0], x[3]) for x in R.rushes(ms, HIM, self.gd, budget)),
                            key=lambda s: R.run(ms, ME, self.gd, stream=s[1], **kw)[0], default=("no send", []))
        for left in (0, boosts) if boosts > 0 else (0,):
            for t in ms.players[ME].powers:
                if str(t.power) == TOWER_BOOST:
                    t.uses = max(0, int(t.max_uses) - left)
            b0 = _boosts(ms)
            lost, _his, ticks, c, _at = R.run(ms, ME, self.gd, stream=stream, towers=self.towers, steps=steps, **kw)
            if not c.over:
                break
        return (ticks if c.over else None), _boosts(c.state) - b0, lost, words


class Node:
    #: ``r0``: the line's position at the start of the round searched; ``boosts``: the rounds of the Tower Boost
    #: uses its tests needed (one entry a use); ``tested``: its last purchase (none in the round: its round end)
    #: was tested as it was kept (a round searched again)
    __slots__ = ("r", "obs", "line", "ws", "val", "t0", "fresh", "r0", "boosts", "tested")

    def __init__(self, r: Any, line: tuple, ws: list, t0: int, r0: Any = None, boosts: tuple = ()) -> None:
        self.r, self.line, self.ws, self.t0, self.fresh, self.r0, self.boosts = r, line, ws, t0, True, r0, boosts
        self.tested = False
        self.look()

    def look(self) -> None:
        self.obs = self.r.observe(ME, since_tick=int(self.r.tick))
        self.val = sum(self.ws) / len(self.ws)


class Search:
    def __init__(self, g: Game) -> None:
        self.g = g
        self.c: dict[str, float] = defaultdict(int)
        #: of the round being searched: the test rush's budget so far; whether lines are tested as they are kept
        self.budget, self.strict = 0.0, False

    def node(self, r: Any, line: tuple, t0: int, known: Sequence[float] = (), **kw: Any) -> Node:
        self.c["playouts"] += 1
        return Node(r, line, self.g.playout(r, known), t0, **kw)

    def child(self, n: Node, r: Any, atom: tuple, rnd: int, off: int) -> Node | None:
        step, c = (rnd, off) + atom[0], r.clone()
        if not self.g.apply(c, step):
            self.c[f"refused: {step[2]} {self.g.why}"] += 1
            return None
        if step[2] == "eco":
            step = step[:6] + ([*step[6], float(c.income(ME))],)
        return self.node(c, n.line + (step,), n.t0, n.ws, r0=n.r0, boosts=n.boosts)

    def judge(self, n: Node, rnd: int, ms: Any, tick: int) -> bool:
        """The rush test A (:meth:`Game.test`) of the line ``n`` in round ``rnd``, on its board ``ms`` (ours to
        change) at ``tick``, the line as its plan: whether it lives. The budget: the most cash and sales
        (``react.funds``) of the boards judged so far in the round. The Tower Boost uses the test needed are the
        line's from then on (a match has ``Game.boost_uses``; a later test gets what is left); a line that dies
        gets the dead score at that round end (the tick of its death) and no further test in the round; one that
        lives keeps its score."""
        from bloonsim.decision_core import plan as P
        from bloonsim.decision_core import react as R

        g, i, t0, n0 = self.g, self.g.marks.index(rnd), time.perf_counter(), R.FORKS[0]
        self.budget = max(self.budget, float(ms.players[ME].cash) + R.funds(ms, ME, g.gd)[-1][1])
        if P.dead(n.ws[i]):
            return False
        ticks, used, lost, words = g.test(ms, self.budget, steps_of(n.line), g.boost_uses - len(n.boosts))
        n.boosts += (rnd,) * used
        if ticks is not None:
            n.ws[i] = P.score(0.0, 0, tick + ticks)
            n.look()
        self.c["tests"] += 1
        self.c["test s"] += time.perf_counter() - t0
        print(f"  test A r{rnd}+{tick - n.t0}: budget {self.budget:.0f}, {words}, {lost} lives lost"
              + f", Tower Boost x{used}" * (used > 0) + ", dies" * (ticks is not None)
              + f", {R.FORKS[0] - n0} forks, {time.perf_counter() - t0:.1f} s", flush=True)
        return ticks is None

    def test(self, nodes: Sequence[Node], rnd: int) -> None:
        """The rush test A (:meth:`judge`) of round ``rnd`` of each line kept at its end, on its board there. The
        Tower Boost uses of the round are counted here (those of the tests made as the lines were kept in a round
        searched again are dropped first)."""
        from bloonsim.match.snapshot import clone_state

        self.budget = 0.0  # a round searched again: the budget grows with the tested boards afresh
        for n in nodes:
            n.boosts = tuple(b for b in n.boosts if b != rnd)  # a round searched again: its uses are counted here
            if not n.r.over:
                self.judge(n, rnd, clone_state(n.r.state), int(n.r.tick))

    def atoms(self, n: Node) -> tuple[list, list]:
        """(purchases, timed moves) of ``n``, each ``((kind, tower, x, y, arg), cost)``: towers and farms placed
        and upgraded; eco sends and Red Hot Spikes; in round k at every layer also the next step of the
        requirement the line is missing (:meth:`Game.missing`) when the cash pays it."""
        import math

        from bloonsim.decision_core import plan as P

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
        elif int(n.r.round) == self.g.k:
            for (kind, typ, x, y, path), _cost in self.g.missing(n.r)[:1]:
                pr = src._prices(o, n.r)
                c = pr["place"].get((typ, x, y)) if kind == "place" else next(
                    (pr["up"].get((int(t.id), path)) for t in towers if str(t.type_name) == typ
                     and math.dist((float(t.x), float(t.y)), (x, y)) <= P.SPOT_PX), None)
                if c is not None and float(c) <= cash:
                    timed.append(((kind, typ, x, y, path), float(c)))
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

    def select(self, nodes: Sequence[Node], rnd: int, end: bool = False) -> list[Node]:
        """Duplicates merged on the state hash; kept: up to ``WIDTH`` by value, every board's best before any
        board's second, at most ``GROUP`` of a board. In a round searched again (``strict``) the lines with a
        defence purchase in the round come before the others, and a line is tested
        (:meth:`judge`) before it is kept, on its board right after its purchase (the first time it is in the
        order after buying; one that bought nothing in the round: at the round's ``end``), and one that dies is
        passed over for the next in the order; after ``WIDTH`` deaths the rest is cut (at most 2 x ``WIDTH``
        tests a call)."""
        from bloonsim.match.snapshot import clone_state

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
        strict = self.strict and rnd in self.g.marks
        eco = self.g.src.eco  # in a round searched again the lines that bought defence in it come first
        bare = lambda n: strict and not any(s[0] == rnd and s[2] in ("place", "upgrade") and s[3] not in eco  # noqa: E731
                                            for s in n.line)
        ranked = sorted(((bare(n), i, -n.val, j, n) for j, g in enumerate(groups.values())
                         for i, n in enumerate(g[:GROUP])), key=lambda x: x[:4])
        self.c["cut"] += max(0, sum(len(g) for g in groups.values()) - min(WIDTH, len(ranked)))
        if not strict:
            return [x[-1] for x in ranked[:WIDTH]]
        out: list[Node] = []
        died = 0
        for *_key, n in ranked:
            if len(out) == WIDTH or died == WIDTH:
                break
            buys = [s for s in n.line if s[0] == rnd and s[2] in ("place", "upgrade")]
            if not n.tested and not n.r.over and (n.line[-1] is buys[-1] if buys else end):
                n.tested = True
                if not self.judge(n, rnd, clone_state(n.r.state), int(n.r.tick)):
                    died += 1
                    continue
            out.append(n)
        return out

    def round(self, nodes: list[Node], rnd: int, strict: bool = False) -> list[Node]:
        """The beam over round ``rnd`` from the lines ``nodes`` at its start: the lines kept at its end, with (a
        valued round) their economy read ahead (:meth:`Game.forward`) and their rush tests (:meth:`test`); with
        ``strict`` the lines are also tested as they are kept (:meth:`select`; only lines that live come out)."""
        g = self.g
        self.budget, self.strict = 0.0, strict
        buckets: dict[int, list[Node]] = {0: nodes}
        ends: list[Node] = []
        while buckets:
            off = min(buckets)
            done = self.select(buckets.pop(off), rnd)
            for n in list(done):  # a child made now waits with its parent and is expanded at the next layer
                for c, o in self.expand(n, rnd, off):
                    (done if o == off else buckets.setdefault(o, [])).append(c)
            for n in self.select(done, rnd):
                g.run(n.r, n.t0 + off + D - int(n.r.tick), rnd + 1)
                n.look()
                (ends if n.r.over or n.r.round > rnd else buckets.setdefault(off + D, [])).append(n)
        nodes = self.select(ends, rnd, True)  # the round is over on every line
        if rnd == g.k and g.req:
            nodes = self.require(nodes, rnd)
        if rnd in g.marks:
            t1 = time.perf_counter()
            for n in nodes:
                if not n.r.over:
                    n.ws[g.marks.index(rnd)] = g.forward(n.r)
            self.c["forward s"] += time.perf_counter() - t1
            self.test(nodes, rnd)
        return nodes

    def require(self, nodes: Sequence[Node], rnd: int) -> list[Node]:
        """The lines kept at the end of round k with the requirement, as :meth:`Game.playout` values them: at the
        round's end a line that has its steps, or whose own board holds the next round (:meth:`Game.holds` against
        the requirement's peer budget, the line its plan, its cash 0 as the requirement's board), is as it is; any
        other buys the steps it is missing there in order with the cash it has, as steps of round k at ``AT_END``,
        up to the first it cannot buy. The lines with the fewest steps left unbought are kept (none left when any
        line has or pays them all), the others dropped."""
        g, rows, k = self.g, [], defaultdict(int)  # (the line, its board and line with the steps, the steps left)
        own = []  # of the lines that hold by their own: the lives lost and the defence towers
        for n in nodes:
            miss = [] if n.r.over else g.missing(n.r)
            res = g.holds(n.r.state, steps_of(n.line)) if miss else None
            if not miss or res[0]:
                k["have it" if not miss else "hold by their own"] += 1
                if miss:
                    own.append(f"{res[2]} lost with " + (", ".join(
                        f"{t.type_name} {t.p1}/{t.p2}" for t in _towers(n.obs) if t.type_name not in g.src.eco) or "no tower"))
                rows.append((n, None, 0))
                continue
            c, line = n.r.clone(), n.line
            for a, _cost in miss:
                st = (rnd, AT_END) + a
                if not g.apply(c, st):
                    break
                line += (st,)
            left = len(n.line) + len(miss) - len(line)
            k["buy it" if not left else "cannot buy it"] += 1
            rows.append((n, (c, line), left))
        least = min((x[2] for x in rows), default=0)
        print(f"requirement r{rnd + 1}: {len(nodes)} kept lines, {dict(k)}" + f" ({'; '.join(own)})" * bool(own)
              + f"; no line pays all of it: the lines {least} steps short are kept" * (least > 0), flush=True)
        return [n if b is None else self.node(b[0], b[1], n.t0, n.ws, r0=n.r0, boosts=n.boosts)
                for n, b, left in rows if left == least]

    def run(self, prefix: Sequence[tuple] = (), boosts: tuple = (), peer: Sequence[tuple] = ()) -> Node:
        """The best line. ``prefix``: the stored plan's steps of the rounds before the searched ones; they are
        played (one :meth:`Game.apply` refuses is left out and printed), and every line starts with them
        (``boosts``: the rounds of the Tower Boost uses their tests needed); the requirement of round k
        (:meth:`Game.requirement`) is computed on their board, its peer the stored plan's steps of round k
        (``peer``). A round's layers count from the round's start
        (``plan.clock``), whatever was played since it. A valued round
        at whose end every kept line is dead to its tests is searched once more from the
        same round starts with the lines tested as they are kept (:meth:`round` with ``strict``); its lines replace
        the dead ones when any comes out."""
        from bloonsim.decision_core import plan as P

        g, t0 = self.g, time.perf_counter()
        r, line = g.root.clone(), ()
        for st in prefix:
            c = r.clone()
            if g.apply(c, st):
                r, line = c, line + (tuple(st),)
            else:
                print(f"prefix step {list(st)} is left out: {g.why}", flush=True)
        g.run(r, rnd=g.rounds[0])
        g.req = g.requirement(r, line, peer)
        nodes = [self.node(r, line, int(r.tick), boosts=tuple(boosts))]
        for rnd in g.rounds:
            for n in nodes:
                n.r0, n.fresh, n.tested = n.r.clone(), True, False
                n.t0 = int(n.r.tick) - P.clock(n.r.state)[1]  # the round's start: a step's offset is plan.clock's
            starts = [(n.r0, n.line, list(n.ws), n.t0, n.boosts) for n in nodes]
            nodes = self.round(nodes, rnd)
            alive = lambda: sum(not P.dead(n.ws[g.marks.index(rnd)]) for n in nodes) if rnd in g.marks else len(nodes)  # noqa: E731
            if not alive():
                self.c["rounds searched again"] += 1
                print(f"round {rnd}: every kept line is dead; searched again with the tests inside", flush=True)
                nodes = self.round([Node(s[0].clone(), s[1], list(s[2]), s[3], s[0], s[4]) for s in starts], rnd,
                                   True) or nodes
            for n in nodes:
                n.look()
            best = max(nodes, key=lambda n: n.val)
            print(f"round {rnd} over: {len(nodes)} lines, {alive()} alive after the rush tests, "
                  f"best {best.val:.0f} {[round(w) for w in best.ws]}, boosts {list(best.boosts)}, "
                  f"{counts(self.c)}, {time.perf_counter() - t0:.0f} s", flush=True)
        return best


def counts(c: dict) -> dict:
    return {k: round(v) for k, v in c.items()}


def plan_steps(line: Sequence[Sequence[Any]], g: Game) -> tuple[list[dict[str, Any]], int]:
    """A line's rounds up to k+1 as the steps of ``bloonsim/decision_core/plan.py`` for the game's side (kinds buy
    / upgrade / eco / power; ``round`` and ``offset`` the line's own; an eco step's ``income`` is the income after
    its sends), and the lives the plan alone keeps to the end of the searched rounds."""
    c = g.root.clone()
    line = [st for st in line if st[0] <= g.k + 1]  # without the round searched beyond the plan
    for st in line:
        g.apply(c, st)
    g.run(c, rnd=g.k + 3)
    return [s.to_dict() for s in steps_of(line)], max(0, int(c.lives(ME)))


def steps_of(line: Sequence[Sequence[Any]]) -> tuple:
    """A line as plan steps (``plan.Step``; :func:`line_step` is the other way)."""
    from bloonsim.decision_core import plan as P

    tiers: dict[tuple, int] = defaultdict(int)
    out = []
    for rnd, off, kind, typ, x, y, arg in line:
        up = kind == "upgrade"
        if up:
            tiers[(typ, x, y, arg)] += 1
        out.append(P.Step("buy" if kind == "place" else kind, rnd, off, typ, None if x is None else (x, y),
                          int(arg) if up else None, tiers[(typ, x, y, arg)] if up else None,
                          arg[0] if kind == "eco" else arg if kind in ("target", "power") else None,
                          float(arg[2]) if kind == "eco" else None))
    return tuple(out)


def line_step(s: Any) -> tuple:
    """A plan step (``plan.Step``) as a step of a line (an eco step ``[set, None, income]``: :meth:`Game.apply`
    plays it as the bot does)."""
    return (s.round, s.offset, "place" if s.kind == "buy" else s.kind, s.tower, *(s.spot or (None, None)),
            s.path if s.kind == "upgrade" else [s.what, None, s.income] if s.kind == "eco" else
            s.what if s.kind in ("target", "power") else None)


def stored_line(map_name: str, side: str) -> list[tuple]:
    """The stored plan of the map side as a line."""
    from bloonsim.decision_core import plan as P

    return [line_step(s) for s in P.load(map_name, side)]


def other_side(map_name: str, src: str, dst: str, steps: Sequence[dict]) -> tuple[list[dict], list[tuple]]:
    """The plan steps ``steps`` of side ``src`` of a mirrored map written for side ``dst``: their spots mirrored
    (:func:`mirror`; a step whose spot has no mirror is left out), then played in order on ``dst`` in the simulator
    (:meth:`Game.apply`); a placement's spot is the best equivalent there of its spot on ``src``
    (``maps_ai.placement.equivalent_spot``, against the towers standing when it is played), and its tower's later
    steps follow it. (The steps, the placements moved off their mirrored point: (step, tower, mirrored point,
    spot).) A placement with no legal spot is left out with its tower's later steps."""
    import math

    from bloonsim.decision_core import plan as P
    from bloonsim.maps_ai.placement import equivalent_spot

    from ladder_lib.params import LadderParams

    g = Game(map_name, dst, 1, LadderParams())
    c, out, moves, at = g.root.clone(), [], [], []  # at: (tower, its spot on src, its spot on dst or None)
    for d in steps:
        d = dict(d)
        if "spot" in d:
            o, typ = tuple(d["spot"]), d.get("tower")
            p = mirror(g.gd, g.map, src, dst, *o)
            q = next((q for t, s, q in reversed(at) if t == typ and math.dist(o, s) <= P.SPOT_PX), p)
            if d["kind"] == "buy":
                q = None if p is None else equivalent_spot(c.state.sides[ME], g.gd, str(typ), src, o, p)
                at.append((typ, o, q))
                if q is None:
                    print(f"{map_name} {dst}: {typ} of {o} has no legal spot; its steps are left out", flush=True)
                elif math.dist(q, p) > 0.0:
                    moves.append((len(out), typ, p, q))
            if q is None:
                continue
            d["spot"] = list(q)
        out.append(d)
        g.apply(c, line_step(P.step_from(d)))
    return out, moves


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

    ap = argparse.ArgumentParser(prog="tools/ladder.py search-one")
    ap.add_argument("--version", required=True, help="the ladder folder of the result")
    ap.add_argument("--round", type=int, required=True, dest="k", help="K: rounds K to K+2 are searched, the plan "
                                                                      "is kept to K+1")
    ap.add_argument("--map", required=True)
    ap.add_argument("--side", default=SIDES[0], choices=SIDES)
    a = ap.parse_args(list(argv) if argv is not None else None)
    t0 = time.perf_counter()
    g = Game(a.map, a.side, a.k, LadderParams())
    # the stored plan's rounds before k are played and kept (round 1 starts afresh)
    s = Search(g)
    out = _dir(a.version, a.k) / f"{safe(g.map)}_{safe(g.side)}.json"
    prev = _dir(a.version, a.k - 1) / out.name  # the plan's earlier rounds: their tests that needed Tower Boost
    boosts = json.loads(prev.read_text(encoding="utf-8")).get("boosts", []) if prev.is_file() else []
    # the prefix: the stored plan's rounds before k (the requirement bought at round k-1's end is a step of k-1);
    # its round k, searched as the round after the plan's last, is the requirement's peer
    stored = stored_line(g.map, g.side) if a.k > 1 else []
    best = s.run([st for st in stored if st[0] < a.k], tuple(b for b in boosts if b < a.k),
                 [st for st in stored if st[0] == a.k])
    steps, lives = plan_steps(best.line, g)
    by_side = {g.side: steps}
    if mirrored(g.map):
        for sd in SIDES:
            if sd != g.side:
                by_side[sd] = show_moves(g.map, sd, *other_side(g.map, g.side, sd, steps))
    res = {"schema": SCHEMA, "map": g.map, "side": g.side, "k": a.k, "towers": list(g.towers), "val": round(best.val, 1),
           "ws": [round(w, 1) for w in best.ws], "line": [list(st) for st in best.line], "steps": by_side,
           "lives": lives, "boosts": list(best.boosts), "counts": counts(s.c), "spots": g.src.spot_table(),
           "notes": list(g.src.notes),
           "python_ticks": int(g.root.python_ticks), "wall_s": round(time.perf_counter() - t0, 1)}
    write_json(out, res)
    print("\n".join(show_lines(res)))
    return 0


def main_search(argv: Sequence[str] | None = None) -> int:
    """``ladder.py search``: one ``search-one`` per map (per side of a map whose sides are not mirrored; ``--maps``
    narrows them, default the ZOMG arena's maps, ``maps_ai/arena_maps.json``), in child processes; then one plan file
    per map, ``bloonsim/decision_core/plans/<map>.json``."""
    from bloonsim import maps_ai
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
    root = Path(__file__).resolve().parents[2]
    od = _dir(a.version, a.k)
    jobs = []
    arena_maps = Path(maps_ai.__file__).with_name("arena_maps.json")
    for m in a.maps or json.loads(arena_maps.read_text(encoding="utf-8"))["search"]:
        for side in SIDES[:1] if mirrored(m) else SIDES:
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
    ap.add_argument("--maps", nargs="*", default=None, help="search these maps only (default: the arena's maps)")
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
            main_run(["--version", "worktree", "--out-version", a.version] + args
                     + (["--maps", *a.maps] if a.maps else []))
            vk = write_table(a.version, "own", k)[1]
        lw = [not w.get("fail") for w in (v.get("whole") or {} for v in vk) if w.get("counted")]
        line = (f"round {k}: {len(list(_dir(a.version, k).glob('*.json')))} plans, search {ts:.0f} s; ladder: "
                f"{sum(lw)} of {len(lw)} counted seats pass the verdict; wall {time.perf_counter() - t0:.0f} s")
        (od / "ROUND.txt").write_text(line + "\n", encoding="utf-8")
        print(line, flush=True)
    return 0


def show_moves(map_name: str, side: str, steps: list[dict], moves: Sequence[tuple]) -> list[dict]:
    """Print the placements :func:`other_side` moved off their mirrored point; ``steps``."""
    import math

    for i, typ, p, q in moves:
        print(f"{map_name} {side} step {i} {typ}: mirrored ({p[0]:.1f}, {p[1]:.1f}) -> ({q[0]:.1f}, {q[1]:.1f}), "
              f"{math.dist(p, q):.1f} px", flush=True)
    return steps


def main_plan_repair(argv: Sequence[str] | None = None) -> int:
    """``ladder.py plan-repair --maps <map>...``: the stored plan of each mirrored map gets its other side written
    again from its searched side (``left``) by :func:`other_side`."""
    from bloonsim.decision_core import plan as P

    ap = argparse.ArgumentParser(prog="tools/ladder.py plan-repair")
    ap.add_argument("--maps", nargs="+", required=True)
    a = ap.parse_args(list(argv) if argv is not None else None)
    for m in a.maps:
        doc = P._doc(m)
        if not doc.get(SIDES[0]) or not mirrored(m):
            print(f"{m}: no plan of side {SIDES[0]}, or its sides are not mirrored; nothing to repair")
            continue
        for sd in SIDES[1:]:
            steps = show_moves(m, sd, *other_side(m, SIDES[0], sd, doc[SIDES[0]]))
            print(f"{m} {sd}: {len(steps)} steps -> {P.save(m, sd, steps, (doc.get('lives') or {}).get(sd))}")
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
