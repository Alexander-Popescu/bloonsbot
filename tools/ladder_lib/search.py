"""The plan search (``docs/league/SEARCH_V2.md``): one line of play per map, found with no opponent in it.

The game searched is the map with the bot's fixed loadout against a player who does nothing (his lives raised so the
round bloons do not end the match): the only bloons are the game's own rounds, on the simulator's round clock. His
field has the peer's defence towers from tick 0 (:meth:`Game.arm`), so a round ends when his round bloons clear as
in a real match. A line is a tuple of steps ``(round, ticks into the round, kind, tower, x, y, arg)``; kinds place / upgrade (arg the
path) / eco (arg ``[bloonset, n, the income after it]``) / power (arg the power: Red Hot Spikes). Never a sale, never
a boost. A step is played as the bot plays a plan step (:meth:`Game.apply`: the rule ``plan.due`` on the bot's
decision ticks, landing after its delay).

The value of a line is the mean, over the ends of the searched rounds, of the one score of its board there
(``plan.score``: survive first, then at least half the lives, then the economy ``plan.economy``; no prices):

* inside a round: the score of the line when nothing more is done and only the round bloons come, by simulating;
* for the lines valued at a round m's end (:meth:`Game.futures`): the mean of the score over three futures of
  round m, each forked from the line's board at the round's start and played to its end with the bot playing as
  live (``react.run`` with the loadout: the line its plan, its round-m steps played by the live rules, the answers
  of ``react.defend`` on every think, farm sales as live, no power: a plan does not rest on a limited power):
  his eco stream is the round's eco set of the shortest payback, one each tick the queue takes it, as long as his
  income of the round pays (:meth:`Game.peer`, :meth:`Game.stream`), the same for every line; one queue, so he ecos
  or rushes: the eco stream runs the whole round in (a), not at all in (b), until the rush's start in (c);
  (a) the round's own bloons and that eco only; (b) the peer's rush on top, issued inside round m from its start; (c) the same rush
  issued from half the round on (what is still on the track at the round's end: the lives it takes counted).
  Every step is so valued against a rush in its own round. The rush: of ``react.rushes`` for the peer budget of
  round m the row that takes most lives from the towers standing at the round's start alone. Each future's end is
  scored by ``plan.score`` there (:meth:`Game.value`: ``plan.economy``, the lives by the live hold bar): a rescue
  (a farm sold, a tower bought) is worth what it cost.

The peer budget of round m (:meth:`Game.peer`, one number a round, computed before the search): the peer is the
stored plan's board at the start of the searched rounds, playing round k by the stored plan's round k (round 1: the
empty board), then each later round by the reinvestment rule (:meth:`Game.invest`); his budget is his cash at the
round's start plus his income then times the income payouts of his round.

The search is a beam over the plan clock (layers ``D`` ticks apart inside each round). A node is expanded once a
round with every purchase, bought now or at the first layer of the round the cash allows; eco sends at every
layer, Red Hot Spikes when the line's playout loses lives by the next valued round end. Inside a round the lines are kept in groups by the set of defence purchases
(non-farm towers placed and upgraded) they made in the round and their Red Hot Spikes steps, every group's best
before any group's second, up to
``WIDTH`` (:meth:`Search.select`). At a valued round's end the best ``END_N`` lines of each group, up to
``WIDTH``, are valued by their futures and go on in the order of that value (:meth:`Search.end`). Round k's search plays the stored
plan's rounds before k, searches rounds k to k+2 and stores the line's rounds up to k+1 (``ladder.py rounds`` does
this round after round).
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Sequence

SCHEMA = "plan-search/2"
#: the plan clock's grid in ticks
D = 60
#: lines kept per layer (and valued by their futures at a round's end); of each group (defence purchases of the
#: round) valued there
WIDTH, END_N = 24, 2
#: coverage spots per tower type besides the map book's spots
N_COVER = 4
#: the power the plan may spend: Red Hot Spikes, free (the owner: they cost nothing and are useless after a few
#: rounds). The boosts are never plan moves
SPIKES = "TrackPower_RedHotSpikes"
PLAN_POWERS: tuple[str, ...] = (SPIKES,)
SIDES = ("left", "right")
ME, HIM = 0, 1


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
        #: the peer budget of each round after a valued round end (:meth:`peer`)
        self.budget: dict[int, float] = {}
        #: the peer's eco sends in each such round (:meth:`peer`): (ticks into the round, bloon set)
        self.eco: dict[int, list[tuple[int, str]]] = {}
        #: the searched rounds (round 1: with the time before it), and those whose end is valued: the plan's rounds
        #: up to k+1 are not the last ones searched, so a line cannot win by being weak in the round after it
        self.rounds = list(range(self.k if self.k > 1 else 0, self.k + 3))
        self.marks = [m for m in self.rounds if m >= 1]
        self.src = AtomSource.build(self.root.state, ME, gd, self.towers, 1,
                                    dataclasses.replace(lp, N_COVER=N_COVER, TARGETING_ATOMS=False))
        self.why: str | None = None

    def arm(self, r: Any) -> None:
        """His field plays what the peer has (the round's end, ``match.rounds``, then waits for his clear as in a
        real match, not for his round bloons walking a bare track to the fail-safe): ``root`` becomes the root
        with, on his field from tick 0, every non-farm tower standing on ``r`` (the stored plan's board at the start
        of the searched rounds; the first search: one Monkey Apprentice 0/0), its type and tiers, at his spot of
        the same rank in the same type's spot list of an ``AtomSource`` of his side, bought with cash he does not
        keep. Printed: his towers, and any the engine refuses."""
        import math

        from bloonsim.fast import Rollout
        from bloonsim.match.actions import PlaceTower, UpgradeTower
        from bloonsim.match.snapshot import clone_state

        from ladder_lib.atoms import AtomSource

        s = clone_state(self.root.state)
        cash, s.players[HIM].cash = float(s.players[HIM].cash), 1e9
        h = Rollout(s, self.gd, copy=False, require_native=False)
        his = AtomSource.build(h.state, HIM, self.gd, self.towers, 1,
                               dataclasses.replace(self.lp, N_COVER=N_COVER, TARGETING_ATOMS=False)).spots
        want = []  # (type, his spot, tiers)
        for tv in _towers(r.observe(ME, since_tick=int(r.tick))):
            typ, ours = str(tv.type_name), self.src.spots.get(str(tv.type_name)) or []
            if typ not in self.src.eco and ours and his.get(typ):
                i = min(range(len(ours)), key=lambda j: math.dist(ours[j][:2], (float(tv.x), float(tv.y))))
                want.append((typ, his[typ][min(i, len(his[typ]) - 1)][:2], (int(tv.p1), int(tv.p2))))
        if self.k == 1 and his.get("MonkeyApprentice"):
            want.append(("MonkeyApprentice", his["MonkeyApprentice"][0][:2], (0, 0)))
        seqs = {h.submit(HIM, PlaceTower(typ, *p), at_tick=int(h.tick)).seq: (typ, p, tiers) for typ, p, tiers in want}
        h.step(1)
        bad = [seqs[q] for q, ok, _w in h.poll_results() if q in seqs and not ok]
        placed = [w for w in seqs.values() if w not in bad]
        for _ in range(8):  # one tier a tick per tower: path 0 to its tier, then path 1
            now = _towers(h.observe(HIM, since_tick=int(h.tick)))
            for tv, (_typ, _p, tiers) in zip(now, placed):
                path = 0 if int(tv.p1) < tiers[0] else 1 if int(tv.p2) < tiers[1] else None
                if path is not None:
                    h.submit(HIM, UpgradeTower(int(tv.id), path), at_tick=int(h.tick))
            h.step(1)
        s = clone_state(h.state)
        s.players[HIM].cash = cash
        self.root = Rollout(s, self.gd, copy=False, require_native=False)
        print("his field: " + (", ".join(f"{t.type_name} {t.p1}/{t.p2} at ({t.x:.0f},{t.y:.0f})"
                                         for t in _towers(self.root.observe(HIM, since_tick=int(self.root.tick))))
                               or "bare") + (f"; refused: {bad}" if bad else "")
              + f"; root at tick {int(self.root.tick)}", flush=True)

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

    def terms(self, r: Any) -> str:
        """The economy terms of ``r`` in words: the tick, cash, what the towers sell for, income, farm output."""
        o = r.observe(ME, since_tick=int(r.tick))
        return (f"t{int(r.tick)} r{int(r.round)} cash {float(o.me.cash or 0):.0f} sell "
                f"{sum(float(t.sell_value or 0) for t in _towers(o)):.0f} income {float(o.me.income or 0):.0f} "
                f"farms {self.src.farm_rate(o):.0f}")

    def playout(self, r: Any, known: Sequence[float] = ()) -> tuple[list[float], int]:
        """The score at every valued round end of the line that stops at ``r``, with the round bloons only; a round
        end ``r`` is past keeps its ``known`` value (the parent line's: later moves do not change it). With the
        lives it loses by the next valued round end."""
        c, ws, lost = r.clone(), [], None
        for i, m in enumerate(self.marks):
            if c.round > m:
                ws.append(known[i])
            else:
                self.run(c, rnd=m + 1)
                ws.append(self.value(c))
                lost = int(r.lives(ME)) - int(c.lives(ME)) if lost is None else lost
        return ws, lost or 0

    # ---- the futures ----
    def payouts(self, timer: float, ticks: int) -> int:
        """The income payouts in ``ticks`` ticks from a player whose income timer stands at ``timer`` seconds: the
        fires of the ``give_cash_timer`` in the window (``match.economy.process_income``)."""
        from bloonsim.constants import DT

        return int((float(timer) + int(ticks) * DT) // float(self.gd.rules.give_cash_timer))

    def peer(self, r: Any, steps: Sequence[tuple]) -> None:
        """The peer budget of each valued round m (``budget``) and his eco sends in it (``eco``: ticks into the
        round, bloon set): the peer is ``r`` (the start of the searched rounds) playing round k by ``steps`` (the
        stored plan's steps of round k), then each later round by :meth:`invest`; his budget of a round is his cash
        at its start plus his income at its start times the income payouts in it; his eco sends of a round are
        :meth:`stream` from its start for its length, paid by that income times those payouts."""
        from bloonsim.decision_core import plan as P

        p = r.clone()
        self.run(p, rnd=self.k)
        words = []
        for m in self.marks:
            t, cash, inc = int(p.tick), float(p.cash(ME)), float(p.income(ME))
            timer, start = float(p.state.players[ME].income_timer), t - P.clock(p.state)[1]
            q = p.clone()
            if m == self.k:
                for st in steps:
                    self.apply(p, st)
                self.run(p, rnd=m + 1)
            else:
                self.invest(p)
            n = self.payouts(timer, int(p.tick) - t)
            self.budget[m] = cash + inc * n
            self.eco[m] = self.stream(q, int(p.tick) - t, inc * n, start)
            words.append(f"r{m} cash {cash:.0f} + income {inc:.0f} x {n} = {self.budget[m]:.0f}, "
                         f"{len(self.eco[m])} eco sends {self.eco[m][0][1] if self.eco[m] else ''}")
        print(f"peer ({len(steps)} stored steps of round {self.k}): " + "; ".join(words), flush=True)

    @staticmethod
    def stream(q: Any, ticks: int, money: float, start: int) -> list[tuple[int, str]]:
        """His eco sends of the round ``q`` starts (ticks into the round from ``start``, bloon set): the unlocked
        send of the round's send menu with an income change above 0 and the shortest payback (cost over income
        change), one sent each tick the queue takes it, for ``ticks`` ticks, as long as ``money`` pays for them."""
        from bloonsim.match.actions import SendBloons

        menu = [s for s in q.observe(ME, since_tick=int(q.tick)).send_menu or ()
                if s.unlocked and float(s.income_change) > 0.0 and float(s.cost) > 0.0]
        if not menu:
            return []
        so = min(menu, key=lambda s: float(s.cost) / float(s.income_change))
        what, cost, out = str(so.bloonset), float(so.cost), []
        for _ in range(int(ticks)):
            if (len(out) + 1) * cost > money:
                break
            q.state.players[ME].cash = cost
            seq = q.submit(ME, SendBloons(what), at_tick=int(q.tick)).seq
            q.step(1)
            if any(s == seq and ok for s, ok, _w in q.poll_results()):
                out.append((int(q.tick) - 1 - start, what))
        return out

    def futures(self, r0: Any, r: Any, line: Sequence[tuple]) -> tuple[float, str]:
        """The value at the end of round m of the line ``line``, its board ``r0`` at the round's start and ``r``
        at its end: the mean score of three futures of round m, each forked from ``r0`` with the bot playing as
        live (``react.run`` with the loadout: ``line`` its plan, its round-m steps played by the live rules, the
        answers of ``react.defend`` on every think, farm sales as live, every use of every power of ours set as
        spent, the plan's own Red Hot Spikes steps included) for the round's length (the line's, ``r0`` to ``r``;
        what is left of the round after it: the towers alone), its end scored by ``plan.score`` there
        (:meth:`value`). His eco stream of round m (``eco``, from :meth:`peer`, the same for every line) is
        sent at us at its ticks of the round, paid on top of his budget; one queue, so he ecos or he rushes. (a) The
        round's own bloons and the eco stream for the whole round; (b) the peer's rush (of ``react.rushes`` for
        ``budget[m]`` the row that takes most lives from the towers standing at the round's start alone) issued
        from the round's start, the sends the queue takes inside the round, no eco stream; (c) the eco stream until
        half the round's length, then the same rush. The lives the sent bloons still on the track or in the queue at the round's end take
        from the towers alone (``react.run`` until they are gone) are taken from the lives scored. The live hold
        bar: the lives by which ``react.DEFEND_MARGIN`` times those lost in the fork and carried pass
        ``plan.spare`` of the lives at the round's start are scored as lives below half (``plan.score``: fewer past
        the bar first, then the economy). (The value, the futures in words: lives lost, carried, farms sold, Red
        Hot Spikes uses of the reaction, what the fork bought, the economy terms at the fork's end, score.)"""
        import math

        from bloonsim.decision_core import plan as P
        from bloonsim.decision_core import react as R
        from bloonsim.economy.sells import ECO_TOWERS
        from bloonsim.fast import Rollout
        from bloonsim.match.actions import SendBloons
        from bloonsim.match.sends import quote
        from bloonsim.match.snapshot import clone_state

        m, steps, length = int(r0.round), steps_of(line), int(r.tick) - int(r0.tick)
        # the peer's own eco sends of round m (Game.peer), at their ticks of the round, sent at us (paid on top of
        # his budget): the same stream for every line
        start = int(r0.tick) - P.clock(r0.state)[1]
        eco = [(max(int(r0.tick), start + off), what) for off, what in self.eco.get(m, ())]
        budget = self.budget[m]

        def fork(cut: int) -> Any:
            """``r0`` with his eco sends before tick ``cut`` submitted, his cash the budget plus their price, every
            power of ours spent (a plan does not rest on a limited power: the live bot's margin)."""
            x = Rollout(clone_state(r0.state), self.gd, copy=False, require_native=False)
            mine = [(t, w) for t, w in eco if t < cut]
            for t, what in mine:
                x.submit(HIM, SendBloons(what), at_tick=t)
            s = clone_state(x.state)
            s.players[HIM].cash = budget + sum(float(quote(s, self.gd, HIM, w, False, False).cost) for _t, w in mine)
            for t in s.players[ME].powers:
                t.uses = int(t.max_uses)
            return s

        bare = fork(int(r0.tick))
        spikes = lambda s: sum(int(t.uses) for t in s.players[ME].powers if str(t.power) == SPIKES)  # noqa: E731
        kw = dict(by=HIM, ticks=R.RUSH_TICKS)
        words, stream = max(((x[0], x[3]) for x in R.rushes(bare, HIM, self.gd, budget)),
                            default=("no send", []), key=lambda s: R.run(bare, ME, self.gd, stream=s[1], **kw)[0])
        farms = lambda s: {i for i, t in s.sides[ME].towers.items() if t.type_name in ECO_TOWERS}  # noqa: E731
        ws, said = [], []
        # one queue: he ecos or he rushes; the bloons future has his eco stream for the whole round, the rush none,
        # the late rush his eco stream until the rush's start
        for name, cut, kw in (("bloons", 1 << 30, dict(ticks=length)),
                              ("rush", int(r0.tick), dict(stream=stream, by=HIM, ticks=length, whole=True)),
                              ("rush late", int(r0.tick) + length // 2,
                               dict(stream=stream, by=HIM, lag=length // 2, ticks=length, whole=True))):
            if not stream and name != "bloons":
                continue
            ms = fork(cut)
            lost, _his, _n, f, _at = R.run(ms, ME, self.gd, towers=self.towers, steps=steps, **kw)
            buys = [f"+{int(x.tick) - int(r0.tick)} {type(x.action).__name__} "
                    + str(getattr(x.action, "tower", None) or getattr(x.action, "tower_id", ""))
                    + (f" ${float(x.info['cost']):.0f}" if "cost" in (x.info or {}) else "")
                    for x in f.state.action_results[len(ms.action_results):] if int(x.player) == ME and x.accepted
                    and type(x.action).__name__ in ("PlaceTower", "UpgradeTower", "SellTower")]
            got = Counter(str(x.action.bloonset) for x in f.state.action_results if int(x.player) == HIM
                          and x.accepted and type(x.action).__name__ == "SendBloons" and int(x.tick) >= int(r0.tick))
            self.run(f, rnd=m + 1)
            # the sent bloons still on the track or in the queue at the round's end: the lives they take from the
            # towers alone until they are gone count in this future's lives
            carried = R.run(f.state, ME, self.gd, by=HIM, ticks=R.RUSH_TICKS)[0] if not f.over and (
                f.sent_alive(ME) or f.queue_len(ME) or f.inflight_sends(HIM)) else 0
            # the live hold bar: the lives past plan.spare of the round's start (DEFEND_MARGIN times those lost in
            # the fork and carried) are scored as lives below half
            left, past = int(f.lives(ME)) - carried, max(0, math.ceil((lost + carried) * R.DEFEND_MARGIN)
                                                         - P.spare(int(ms.players[ME].lives)))
            scored = max(1, min(left, P.HALF_LIVES) - past) if past and left > 0 else left
            w = self.value(f) if f.over else self.value(f, scored) if scored > 0 else P.score(0.0, 0, int(f.tick))
            ws.append(w)
            said.append(f"{name} {lost} lost (+{carried} carried, {past} past the bar), his sends the queue took "
                        f"{dict(got)}, "
                        f"{len(farms(ms) - farms(f.state))} farms sold, "
                        f"{spikes(f.state) - spikes(ms)} spikes, bought [{', '.join(buys)}], "
                        f"ends r{f.round}+{P.clock(f.state)[1]} ({self.terms(f)}), {w:.0f}")
        return sum(ws) / len(ws), (f"r{m} rush {words} (budget {budget:.0f}), his eco {len(eco)} sends: "
                                   + "; ".join(said))


class Node:
    #: ``lost``: the lives its playout loses by the next valued round end; ``said``: its futures in words at the
    #: last valued round end
    __slots__ = ("r", "obs", "line", "ws", "val", "t0", "fresh", "lost", "said", "r0")

    def __init__(self, r: Any, line: tuple, ws: list, t0: int, lost: int = 0, r0: Any = None) -> None:
        self.r, self.line, self.ws, self.t0, self.fresh, self.lost, self.said = r, line, ws, t0, True, lost, ""
        self.r0 = r0  # its board at the start of the round searched
        self.look()

    def look(self) -> None:
        self.obs = self.r.observe(ME, since_tick=int(self.r.tick))
        self.val = sum(self.ws) / len(self.ws)


class Search:
    def __init__(self, g: Game) -> None:
        self.g = g
        self.c: dict[str, float] = defaultdict(int)

    def node(self, r: Any, line: tuple, t0: int, known: Sequence[float] = (), r0: Any = None) -> Node:
        self.c["playouts"] += 1
        ws, lost = self.g.playout(r, known)
        return Node(r, line, ws, t0, lost, r0)

    def child(self, n: Node, r: Any, atom: tuple, rnd: int, off: int) -> Node | None:
        step, c = (rnd, off) + atom[0], r.clone()
        if not self.g.apply(c, step):
            self.c[f"refused: {step[2]} {self.g.why}"] += 1
            return None
        if step[2] == "eco":
            step = step[:6] + ([*step[6], float(c.income(ME))],)
        return self.node(c, n.line + (step,), n.t0, n.ws, n.r0)

    def atoms(self, n: Node) -> tuple[list, list]:
        """(purchases, timed moves) of ``n``, each ``((kind, tower, x, y, arg), cost)``: towers and farms placed
        and upgraded; eco sends; Red Hot Spikes when the line's playout loses lives by the next valued round end."""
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
        for pw in o.me.powers or () if n.lost > 0 else ():  # a spike only against a leak before the next valued end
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

    def select(self, nodes: Sequence[Node], rnd: int, per: int = WIDTH) -> list[Node]:
        """Duplicates merged on the state hash; kept: up to ``WIDTH`` by value, in groups by the set of defence
        purchases (non-farm towers placed and upgraded) of the line in round ``rnd`` and its Red Hot Spikes steps,
        every group's best before any group's second, at most ``per`` of a group."""
        seen: set = set()
        groups: dict[tuple, list[Node]] = defaultdict(list)
        eco = self.g.src.eco
        for n in sorted(nodes, key=lambda n: (-n.val, n.fresh)):
            h = n.r.state_hash()
            if h in seen:
                self.c["merged"] += 1
                continue
            seen.add(h)
            groups[(tuple(sorted(s[2:] for s in n.line if s[0] == rnd and s[2] in ("place", "upgrade")
                                 and s[3] not in eco)), sum(s[2] == "power" for s in n.line))].append(n)
        ranked = sorted(((i, -n.val, j, n) for j, g in enumerate(groups.values()) for i, n in enumerate(g[:per])),
                        key=lambda x: x[:3])
        self.c["cut"] += max(0, sum(len(g) for g in groups.values()) - min(WIDTH, len(ranked)))
        return [x[-1] for x in ranked[:WIDTH]]

    def end(self, nodes: Sequence[Node], rnd: int) -> list[Node]:
        """The lines kept at the end of the valued round ``rnd``: of each group (:meth:`select`) the best
        ``END_N``, up to ``WIDTH`` lines, get their value there from their futures (:meth:`Game.futures`), and
        are kept in the order of that value."""
        from bloonsim.decision_core import react as R

        g, i, t0, n0 = self.g, self.g.marks.index(rnd), time.perf_counter(), R.FORKS[0]
        nodes = self.select(nodes, rnd, END_N)
        for n in nodes:
            if not n.r.over:
                n.ws[i], n.said = g.futures(n.r0, n.r, n.line)
                n.look()
        self.c["futures"] += sum(not n.r.over for n in nodes)
        self.c["future forks"] += R.FORKS[0] - n0
        self.c["future s"] += time.perf_counter() - t0
        return sorted(nodes, key=lambda n: -n.val)

    def round(self, nodes: list[Node], rnd: int) -> list[Node]:
        """The beam over round ``rnd`` from the lines ``nodes`` at its start: the lines kept at its end (a valued
        round: by their futures, :meth:`end`)."""
        g = self.g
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
        return self.end(ends, rnd) if rnd in g.marks else self.select(ends, rnd)  # the round is over on every line

    def run(self, prefix: Sequence[tuple] = (), peer: Sequence[tuple] = ()) -> Node:
        """The best line. ``prefix``: the stored plan's steps of the rounds before the searched ones; they are
        played (one :meth:`Game.apply` refuses is left out and printed) on the root his field gets from their board
        (:meth:`Game.arm`), and every line starts with them; the peer
        budgets (:meth:`Game.peer`) are computed on their board, the peer's round k the stored plan's steps of
        round k (``peer``). A round's layers count from the round's start (``plan.clock``), whatever was played
        since it."""
        from bloonsim.decision_core import plan as P

        g, t0 = self.g, time.perf_counter()

        def played() -> tuple[Any, tuple]:
            r, line = g.root.clone(), ()
            for st in prefix:
                c = r.clone()
                if g.apply(c, st):
                    r, line = c, line + (tuple(st),)
                else:
                    print(f"prefix step {list(st)} is left out: {g.why}", flush=True)
            g.run(r, rnd=g.rounds[0])
            return r, line

        g.arm(played()[0])  # his field plays what the peer has, then the prefix is played again on it
        r, line = played()
        g.peer(r, peer)
        nodes = [self.node(r, line, int(r.tick))]
        for rnd in g.rounds:
            for n in nodes:
                n.fresh, n.r0 = True, n.r.clone()
                n.t0 = int(n.r.tick) - P.clock(n.r.state)[1]  # the round's start: a step's offset is plan.clock's
            nodes = self.round(nodes, rnd)
            best = max(nodes, key=lambda n: n.val)
            print(f"round {rnd} over: {len(nodes)} lines, {sum(not P.dead(n.val) for n in nodes)} alive, "
                  f"best {best.val:.0f} {[round(w) for w in best.ws]}"
                  + f"; its futures: {best.said}" * (rnd in g.marks)
                  + f", {counts(self.c)}, {time.perf_counter() - t0:.0f} s", flush=True)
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


def code() -> dict[str, Any]:
    """The code this process runs: the worktree's head ``commit``, ``dirty`` (its uncommitted changes to tracked
    files, ``git status --porcelain`` lines), ``argv``, ``date``, ``worktree``."""
    import sys

    from bloonsim.league import version as V

    root = Path(__file__).resolve().parents[2]
    return {"commit": V.git_head(root), "dirty": V.git_changes(root), "argv": list(sys.argv),
            "date": time.strftime("%Y-%m-%d %H:%M:%S"), "worktree": str(root)}


def made_here(f: Path, here: dict[str, Any]) -> bool:
    """``f`` (a result or a ``MANIFEST.json``) names ``here``'s commit and uncommitted changes; else False and one
    line ``made at <commit>, searched again``."""
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    if d.get("commit") == here["commit"] and d.get("dirty") == here["dirty"]:
        return True
    print(f"{f}: made at {d.get('commit')}{' (dirty)' if d.get('dirty') else ''}, searched again", flush=True)
    return False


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
    from bloonsim.decision_core import plan as P

    t0 = time.perf_counter()
    stored: list[tuple] = []
    if a.k > 1:  # the prefix: the steps of this version's round k-1 result of the map side (round 1 starts afresh)
        prev = _dir(a.version, a.k - 1) / f"{safe(a.map)}_{safe(a.side)}.json"
        if not prev.is_file():
            print(f"search-one {a.map} {a.side} r{a.k}: no round {a.k - 1} result {prev}", flush=True)
            return 2
        stored = [line_step(P.step_from(d)) for d in json.loads(prev.read_text(encoding="utf-8"))["steps"][a.side]]
    g = Game(a.map, a.side, a.k, LadderParams())
    s = Search(g)
    out = _dir(a.version, a.k) / f"{safe(g.map)}_{safe(g.side)}.json"
    # its rounds before k are played and kept; its round k, searched as the round after the plan's last, is the
    # peer's round k
    best = s.run([st for st in stored if st[0] < a.k], [st for st in stored if st[0] == a.k])
    steps, lives = plan_steps(best.line, g)
    by_side = {g.side: steps}
    if mirrored(g.map):
        for sd in SIDES:
            if sd != g.side:
                by_side[sd] = show_moves(g.map, sd, *other_side(g.map, g.side, sd, steps))
    res = {"schema": SCHEMA, "map": g.map, "side": g.side, "k": a.k, "towers": list(g.towers), "val": round(best.val, 1),
           "ws": [round(w, 1) for w in best.ws], "line": [list(st) for st in best.line], "steps": by_side,
           "lives": lives, "counts": counts(s.c), "spots": g.src.spot_table(),
           "notes": list(g.src.notes),
           "python_ticks": int(g.root.python_ticks), "wall_s": round(time.perf_counter() - t0, 1), **code()}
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
    keys = [(m, side) for m in a.maps or json.loads(arena_maps.read_text(encoding="utf-8"))["search"]
            for side in (SIDES[:1] if mirrored(m) else SIDES)]
    here = code()
    for m, side in keys:
        f = od / f"{safe(m)}_{safe(side)}.json"
        if a.rerun or not f.is_file() or not made_here(f, here):  # a result is reused at the same code only
            jobs.append(((m, side), V.game_cmd(root, str(script_path()), "search-one", "--version", a.version,
                                               "--round", str(a.k), "--map", m, "--side", side),
                         od / "_proc" / f"{safe(m)}_{safe(side)}.log"))
    print(f"search {a.version} r{a.k}: {len(jobs)} plans to search, {a.procs} at a time", flush=True)
    t0 = time.perf_counter()
    run_procs(jobs, a.procs, 7200.0, lambda key, rc, log: print(f"{key[0]} {key[1]}: rc {rc}", flush=True))
    for m, side in keys:  # this call's maps and sides only: another map's result in the folder is not saved
        f = od / f"{safe(m)}_{safe(side)}.json"
        if not f.is_file():
            print(f"{m} {side}: no result, no plan saved", flush=True)
            continue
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
    the wall time. A round whose line is on disk (``ladder/<version>/own/r<K>/ROUND.txt``) made at the running
    code (``MANIFEST.json`` beside it: commit, uncommitted changes, argv, date, worktree) is not done again without
    ``--rerun``; a round that was stopped goes on from the plans and games it has. What the search and the games
    print goes to ``rounds.log`` beside it."""
    import contextlib

    from ladder_lib.game import main_run
    from ladder_lib.params import out_dir
    from ladder_lib.table import write_table

    ap = argparse.ArgumentParser(prog="tools/ladder.py rounds")
    ap.add_argument("--from", type=int, required=True, dest="a")
    ap.add_argument("--to", type=int, required=True, dest="b")
    ap.add_argument("--procs", type=int, default=6)
    ap.add_argument("--maps", nargs="*", default=None, help="search these maps only (default: the arena's maps)")
    ap.add_argument("--version", required=True, help="the ladder folder of the results")
    ap.add_argument("--rerun", action="store_true", help="search and play again the rounds that are done")
    a = ap.parse_args(list(argv) if argv is not None else None)
    here = code()
    for k in range(a.a, a.b + 1):
        od = out_dir(a.version, "own", k)
        # a round on disk is reused at the same code only (its MANIFEST.json: commit and uncommitted changes)
        if not a.rerun and (od / "ROUND.txt").is_file() and made_here(od / "MANIFEST.json", here):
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
        (od / "MANIFEST.json").write_text(json.dumps(here, indent=1) + "\n", encoding="utf-8")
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
    from bloonsim.decision_core import plan as P

    out = [f"{res['map']} {res['side']} r{res['k']}: value {res['val']} (round ends {res['ws']}), the plan alone "
           f"keeps {res['lives']} lives, spare {P.spare(150)}, {res['wall_s']} s, {res['counts']}, python ticks {res.get('python_ticks')}"]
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
