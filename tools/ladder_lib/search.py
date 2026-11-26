"""The plan search (``docs/league/SEARCH_V2.md``): one build order per map side, found with no opponent in it.

The game searched is the map with the bot's fixed loadout against the test opponent playing live (:meth:`Game.play`:
from the game's starting cash, his own thinks holding only when a fork loses no lives, against what is on his track,
our eco included), so a round ends when his round bloons clear as in a real match; his lives are raised so the
round bloons do not end the match. A plan is two ordered lists, ``(economy, defence)`` of ``plan.Step``:
``economy`` (a farm at a spot, a farm tier, an eco send to an income target), bought in list order, each at the
first decision the cash covers it; ``defence`` (a tower at a spot, a tower tier): an item with a ``round`` r stands
by the start of round r (bought from the start of round r-1, before economy), an item without one is bought by the
reaction when its hold fork fails, list items first. Never a sale, a boost or a power.

The value of a plan for the search of round K (:meth:`Game.value`): three continuous games to the end of round
K+2, the plan executed by ``react.run`` (the live rules, and the live reaction on every think; every power of ours
set as spent), from one common start (:meth:`Game.lead`: the plan played to round K+2's start; round K = 1 from the
match's start, round K > 1 from a copy of ``Game.lead0``, the prefix played once to round K's start in
:meth:`Game.setup`), each scored by ``plan.score``: its economy ``plan.economy`` (the cash at the horizon if
nothing more is bought) plus the credit for the plan's first open economy item (:meth:`Game.credit`), both read at
one match tick T (``Game.T``, set in :meth:`Game.setup`: the tick round K+2 ends at by the rounds table, round K+3's
``plan.table_start`` plus the match's round-1 start tick; the same for every plan at round K), its lives and levels
(dead below everything, every life past ``plan.spare`` of the game's starting lives before any economy) those of its
end. A game ends when round K+2 is over, his sent bloons are gone or have leaked and T is passed, the bot reacting
to the last tick (:meth:`Game.finish`): a game whose bloons are gone before T is played on to T (nothing new sent
at us, our plan and reaction playing), one whose rush is not over by T runs on for its lives with its economy the
reading at T; a rush game whose rush tick is after T is read at its rush tick. In each round he is the eco
peer (each round's :meth:`Game.eco_step`, what his defence leaves); in round K+2 the games part: (1) the stream;
(2) a rush at the round's start; (3) a rush at half the round (the peer's length of it, :meth:`Game.peer`), no eco
of his in round K+2 in either. The rush budget: the saver's cash at round K+2's start plus his income paid by the
rush tick (:meth:`Game.saver`: he in a game of his own against the plan, no eco, his real lives under the bot's
own lives rule; round K > 1 from a copy of ``Game.saver0``, played once in :meth:`Game.setup`), added to his cash at
the rush. The rush is chosen per plan and rush game on the plan's own board at the rush tick (:meth:`Game.rush`):
per row of ``react.rushes`` (one set a row) as many sends of its set as the budget pays, then the row's Bloon
Boost, scheduled by :meth:`Game.queue` on a copy of that board (each action submitted every tick until the engine
takes it, to the peer's round K+2 length into the round) and forked on the towers standing then alone. Two
candidates: A, the row whose stream takes most lives in its fork (ties: most sends taken); B, the row whose taken
sends cost most (ties: most RBE taken), only when it is not A's row. Each is played from the rush tick, its actions
submitted at their scheduled ticks into the round, and the game that ends worse for us by ``plan.score`` counts; a
(rush tick, schedule) is played once in a value. The plan's value: the fewest lives left of the three games
(``plan.score``'s order), then the mean of their economies; dead in one: dead.

The search (:func:`search`). Fixed are the round K-1 result's items bought by round K's start in its value game
(first in their list, in order); every other item is free. (1) Enumerated plans (:func:`candidates`): after the fixed
items, every economy of ``N_MOVES`` moves, each the next farm at its first free spot, the next path-0 tier of the
first farm of the list whose path 0 is under 4 and whose lower path after the tier is at most 2, or an eco item
(merged into a free eco item it follows), a sequence with an impossible move left out; each with every defence opening (none, or a tower of each defence type at its first free
spot by round K+1 or by round K+2: due from round K's or round K+1's start). They and the round K-1 result (fixed
items first) are valued; with ``search-one --seed``, in place of the enumeration, another map side's result
moved here (:func:`seeded`, after the fixed items: :func:`after_base`). The spot pass (:func:`search`) on the best of them: each free defence tower in turn
valued at each of its first ``N_SPOTS`` spots (:func:`spots`), the best kept; each winning spot is then its tower
type's first spot (``Game.pref``), and the enumeration's best ``N_TOP`` are valued again with their towers there.
(2) A best-first beam from the best ``WIDTH`` of all these and the best of each defence opening not among them;
after that a layer keeps the best ``WIDTH`` and the best of each defence timing (the round of the first free
defence item with a round, or none) not among them. A node's children insert one item at any place after the fixed items
of its list (a tier: after its tower's items) or remove one free item (an eco item, or a tower's last item): in
``economy`` the next farm at the first free farm spot, each open farm tier (a path's next tier when after it the
higher path is at most 4 and the lower at most 2), eco to each of ``ECO_STEPS`` more income than the highest eco
target before it (merged into a free eco item it follows); in ``defence`` each tower type at its first free spot
and each open tier of a tower of the list, each without a round, by round K+1 and by round K+2. An economy child
with an eco item whose target is at or below the highest eco target before it in its list (the fixed items
counted) is dropped. A child that appends an economy item to a beam plan whose games all ended with an economy item
not done is not valued: it gets that plan's value and no beam place. It stops at the first layer whose best beats
the best valued before it by less than ``MIN_GAIN``, or when no node has fewer than ``MAX_ITEMS`` items; the spot
pass then runs once more on the best plan. (3) The last stage: the best ``N_NOISE`` valued plans of the run, each
also valued with its first free defence tower (none: its first free farm) moved by each of ``NUDGES``
(:func:`nudges`); the result is the plan with the best mean of ``plan.score`` over its own value and its variants'
(the levels in the score, so a variant past the spare or dead pulls the mean below every plan without one). Two plans with the same lists are one node. A node costs the common start from round K's start to round K+2's
(K = 1: from the match's start), the saver's game over the same rounds and the three games (a rush game twice when
its candidates differ).
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import math
import time
from collections import Counter
from pathlib import Path
from typing import Any, Sequence

from bloonsim.decision_core.plan import Plan, Step

SCHEMA = "plan-search/3"
#: plans kept a layer; items a plan may have; processes valuing plans beside the search's own
WIDTH, MAX_ITEMS, WORKERS = 3, 16, 12
#: the incomes an eco child adds (an enumerated eco item: the first); the economy moves of an enumerated plan; the
#: spots the spot pass tries per tower; the enumerated plans valued again with the spot pass's spots
ECO_STEPS, N_MOVES, N_SPOTS, N_TOP = (10.0, 30.0, 60.0), 4, 5, 10
#: the least gain of a layer's best over the best before it for the refine to go on (dollars)
MIN_GAIN = 100.0
#: the last stage: the best plans valued again with their first free tower moved by each of these (x, y) pixels
N_NOISE, NUDGES = 5, ((2.0, 0.0), (-2.0, 0.0), (0.0, 2.0), (0.0, -2.0))
#: the ticks a value game runs at a time past an estimate (the live think period)
CHUNK = 60
#: coverage spots per tower type besides the map book's spots (the geometry spots ``spot_strength.json`` measures)
N_COVER = 12
SIDES = ("left", "right")
ME, HIM = 0, 1
EMPTY = Plan()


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
    """One map side with the bot's loadout and the peer's towers on the other side: the root, the peer, the value
    of a plan."""

    def __init__(self, map_name: str, side: str, k: int, lp: Any, prefix: Plan = EMPTY) -> None:
        from bloonsim.fast import Rollout
        from bloonsim.league import game as G
        from bloonsim.match.config import Loadout, MatchConfig, visibility_preset
        from bloonsim.match.match import new_state

        from ladder_lib.atoms import AtomSource

        self.gd, mode, ruleset = arena()
        gd = self.gd
        self.map, self.side, self.k, self.lp, self.prefix = str(map_name), str(side), int(k), lp, prefix
        self.towers = tuple(G.BOT_TOWERS)
        lo = Loadout(self.towers, G.bot_powers_for(gd))  # his loadout only gives the test rush its Bloon Boost
        cfg = MatchConfig(map_name=self.map, loadouts=(lo, lo), seed=1, mode=mode, ruleset=ruleset,
                          map_sides=(self.side, SIDES[1 - SIDES.index(self.side)]),
                          visibility=visibility_preset("memory"), core="cpp_full",
                          round_complete_transit_ticks=G.rc_transit())
        ms = new_state(cfg, gd)
        G.raise_lives(ms, HIM)  # no player object here: the games of the search never try a kill
        self.root = Rollout(ms, gd, copy=False, require_native=False)
        #: the eco peer in each round 1 to K+2 (:meth:`peer`): its ticks
        self.peers: dict[int, dict[str, Any]] = {}
        self.src = AtomSource.build(self.root.state, ME, gd, self.towers, 1,
                                    dataclasses.replace(lp, N_COVER=N_COVER, TARGETING_ATOMS=False))
        self.his_spots = AtomSource.build(self.root.state, HIM, gd, self.towers, 1,
                                          dataclasses.replace(lp, N_COVER=N_COVER, TARGETING_ATOMS=False)).spots
        self.start: Any = None
        #: our income at the start, for the eco items
        self.income0 = float(self.root.income(ME))

    def setup(self) -> None:
        """The test opponent's rounds (:meth:`peer`), the value games' root (every power of ours spent)."""
        from bloonsim.fast import Rollout
        from bloonsim.match.snapshot import clone_state

        from bloonsim.decision_core import plan as P

        self.peer()
        #: the tick every value game's economy is read at: round K+2's end by the rounds table (round K+3's start,
        #: ``plan.table_start``, round 1 at tick 0) moved to the match's round-1 start (``t1``, :meth:`peer`)
        self.T = P.table_start(self.gd, self.k + 3) + self.t1
        print(f"T {self.T} (table round {self.k + 3} start {P.table_start(self.gd, self.k + 3)} + round-1 start "
              f"{self.t1})", flush=True)
        s = clone_state(self.root.state)
        for t in s.players[ME].powers:
            t.uses = int(t.max_uses)
        self.start = Rollout(s, self.gd, copy=False, require_native=False)
        # the prefix's items bought by round K's start in the value game: fixed, in order, first in their list
        #: round K > 1: the value games' common start and the saver's game played with the prefix to round K's
        #: start, once (:meth:`lead`, :meth:`saver`); every valuation goes on from copies. K = 1: None (the match's start)
        self.lead0 = self.lead(self.prefix, self.k) if self.k > 1 else None
        self.saver0 = self.saver(self.prefix, self.k) if self.k > 1 else None
        r, pl = (self.lead0[0] if self.lead0 else self.play(self.start.clone(), self.k, self.prefix, True)), self.prefix
        got = {i for i in range(len(pl.all)) if P.done(pl, i, r.state, ME)}
        n = len(pl.economy)
        lists = [[(i + o in got, s) for i, s in enumerate(lst)] for o, lst in ((0, pl.economy), (n, pl.defence))]
        bought = [tuple(s for b, s in lst if b) for lst in lists]
        self.frozen = tuple(map(len, bought))
        #: per defence tower type, the spot the spot pass chose (tried first, :func:`spots`)
        self.pref: dict[str, tuple[float, float]] = {}
        #: the prefix with its bought items first (a candidate), and its bought items alone (the enumeration's start)
        self.prev = Plan(*(b + tuple(s for x, s in lst if not x) for b, lst in zip(bought, lists)))
        self.base = Plan(*bought)

    # ---- his field ----
    def board(self, r: Any) -> list[tuple[str, tuple[float, float], tuple]]:
        """Our non-farm towers on ``r`` as his: (type, his spot of the same rank in the type's spot list of an
        ``AtomSource`` of his side, upgrade sequence)."""
        out = []
        for _i, t in sorted(r.state.sides[ME].towers.items()):
            typ = str(t.type_name)
            ours, his = self.src.spots.get(typ) or [], self.his_spots.get(typ) or []
            if getattr(t, "kind", "tower") == "tower" and typ not in self.src.eco and ours and his:
                i = min(range(len(ours)), key=lambda j: math.dist(ours[j][:2], (float(t.x), float(t.y))))
                out.append((typ, tuple(his[min(i, len(his) - 1)][:2]), tuple(t.upgrade_seq)))
        return out

    @staticmethod
    def sync(r: Any, want: Sequence[tuple[str, tuple[float, float], tuple]]) -> None:
        """His field on ``r`` toward ``want`` ((type, spot, upgrade sequence)): a missing tower placed, else its next
        tier bought, one action a tower (his cash is the game's 1e9)."""
        from bloonsim.decision_core import plan as P
        from bloonsim.match.actions import PlaceTower, UpgradeTower

        for typ, spot, seq in want:
            t = P.tower_at(r.state, HIM, typ, spot)
            if t is None:
                r.submit(HIM, PlaceTower(typ, *spot))
            elif len(t.upgrade_seq) < len(seq):
                r.submit(HIM, UpgradeTower(int(t.id), int(seq[len(t.upgrade_seq)])))

    def eco_step(self, r: Any, who: int) -> tuple:
        """The test opponent's plan for the round ``r`` is in: one eco step (of the set the executor sends,
        ``plan.eco_set``, as many sends as ``who``'s income now times the income payouts in the round's length,
        ``ledger.round_ticks``, pays, to the income they add); (): no such set."""
        from bloonsim.decision_core import plan as P
        from bloonsim.economy.ledger import round_ticks
        from bloonsim.match.sends import quote

        name = P.eco_set(r.state, who, self.gd)
        if name is None:
            return ()
        q = quote(r.state, self.gd, int(who), name, False, False)
        inc = float(r.income(who))
        n = P.payouts(self.gd, float(r.state.players[who].income_timer), round_ticks(self.gd, max(1, int(r.round))))
        return (Step("eco", income=inc + (inc * n // float(q.cost)) * float(q.income_change)),)

    def play(self, r: Any, m: int, plan: Plan, eco: bool, est: int = 0, **kw: Any) -> Any:
        """``r`` played by :meth:`go` to the start of round ``m``, ``plan`` ours, he live (``react.run``'s
        ``rival``: his own thinks, from his own cash and income) with, if ``eco``, each round's :meth:`eco_step` as
        his plan, his thinks holding only when a fork loses no lives (the eco peer); else no plan and the bot's own
        lives rule (``react.defend``: the saver)."""
        while not r.over and r.round < m:
            rnd = int(r.round)
            r = self.go(r, rnd + 1, dict(kw, steps=plan, rival=(Plan(self.eco_step(r, HIM) if eco else (), ()), eco)),
                        est)
            est = 0
        return r

    # ---- playing ----
    def fwd(self, r: Any, ticks: int, line: dict | None = None, **kw: Any) -> Any:
        """``r`` played ``ticks`` ticks by ``react.run`` (the plan of ``kw`` by the live rules, the live reaction).
        ``line``: the game's ``{"dropped": set, "hush": -1}``, the state the live player carries from call to call
        (``react.run``'s ``line``)."""
        from bloonsim.decision_core import react as R

        return R.run(r.state, ME, self.gd, ticks=max(1, int(ticks)), towers=self.towers, line=line, **kw)[3]

    def go(self, r: Any, m: int, kw: dict, est: int = 0) -> Any:
        """``r`` played by :meth:`fwd` to the start of round ``m``: to tick ``est`` at once, then ``CHUNK`` ticks
        at a time, every call ending at the first ``react.run`` chunk in round ``m`` (``until_round``)."""
        kw = dict(kw, until_round=m)
        if est > int(r.tick):
            r = self.fwd(r, est - int(r.tick), **kw)
        while not r.over and r.round < m:
            r = self.fwd(r, CHUNK, **kw)
        return r

    # ---- what a board is worth ----
    def eco(self, r: Any) -> float:
        """The economy of ``r``'s position (``plan.economy`` as the reaction reads it, ``react.economy_of``: the
        cash at the horizon if nothing more is bought)."""
        from bloonsim.decision_core.react import economy_of

        return economy_of(r.state, ME, self.gd)

    def terms(self, r: Any) -> str:
        """The economy terms of ``r`` in words: the tick, cash, what the towers sell for, income, farm output."""
        o = r.observe(ME, since_tick=int(r.tick))
        return (f"t{int(r.tick)} r{int(r.round)} cash {float(o.me.cash or 0):.0f} sell "
                f"{sum(float(t.sell_value or 0) for t in _towers(o)):.0f} income {float(o.me.income or 0):.0f} "
                f"farms {self.src.farm_rate(o):.0f}")

    # ---- the test opponent ----
    def peer(self) -> None:
        """The test opponent, played in our seat from the match's start with the game's starting cash and no free
        tower, no plan, his reaction on every think holding only when its fork loses no lives (``react.run``'s
        ``zero``), buying from the bot's loadout; the other seat's field is his own (:meth:`board`, :meth:`sync`),
        so both fields clear alike; in each round his plan is :meth:`eco_step`, played by the live executor after
        his defence (``react.money_step``): the eco peer. Per round 1 to K+2 (``peers``) its ticks. The policy has no input from our
        plan: it is played from round 1 in every search; in the value games he plays it live (:meth:`play`)."""
        from bloonsim.decision_core import plan as P
        from bloonsim.fast import Rollout
        from bloonsim.match.snapshot import clone_state

        s = clone_state(self.root.state)
        s.players[HIM].cash = 1e9
        p, words = Rollout(s, self.gd, copy=False, require_native=False), []
        kz = dict(zero=True, answer=lambda r, _n: self.sync(r, self.board(r)))
        p = self.go(p, 1, dict(kz, steps=EMPTY))
        #: the match tick round 1 starts at
        self.t1 = int(p.tick) - P.clock(p.state)[1]
        for m in range(1, self.k + 3):
            t, cash, inc, eco = int(p.tick), float(p.cash(ME)), float(p.income(ME)), self.eco_step(p, ME)
            p = self.go(p, m + 1, dict(kz, steps=Plan(eco, ())))
            self.peers[m] = dict(ticks=int(p.tick) - t)
            words.append(f"r{m} cash {cash:.0f}, income {inc:.0f}, {int(p.tick) - t} ticks, eco "
                         + (f"to {eco[0].income:.0f}" if eco else "none"))
        print(f"peer: " + "; ".join(words) + f"; lives lost {int(self.root.lives(ME)) - int(p.lives(ME))}", flush=True)

    @staticmethod
    def fund(r: Any, who: int, cash: float) -> None:
        """``cash`` added to player ``who``'s on ``r``: written to the state and the engine copy rebuilt from it
        (``Rollout.invalidate``; a state write alone is lost at the next export)."""
        r.state.players[who].cash += cash
        r.invalidate()

    @staticmethod
    def queue(q: Any, acts: Sequence[tuple[int, Any]], ticks: int, start: int, who: int = ME) -> list[tuple[int, Any]]:
        """The ticks into the round (from ``start``) at which player ``who``'s actions ``acts`` ((not before this
        tick into the round, action), in order) are taken on ``q``, up to ``ticks`` ticks into the round: each
        submitted every tick from its time until the engine takes it (a send: when the queue takes it); (tick,
        action)."""
        q = q.clone()
        Game.fund(q, who, 1e12)
        out, acts = [], list(acts)
        while acts and not q.over and int(q.tick) - start < ticks:
            if int(q.tick) - start >= acts[0][0]:
                seq = q.submit(who, acts[0][1], at_tick=int(q.tick)).seq
                q.step(1)
                if any(s == seq and ok for s, ok, _w in q.poll_results()):
                    out.append((int(q.tick) - 1 - start, acts.pop(0)[1]))
            else:
                q.step(acts[0][0] - (int(q.tick) - start))
        return out

    def send(self, r: Any, acts: Sequence[tuple[int, Any]]) -> None:
        """His actions ``acts`` submitted on ``r`` at their ticks into ``r``'s round (one in the past: now)."""
        from bloonsim.decision_core import plan as P

        start = int(r.tick) - P.clock(r.state)[1]
        for off, a in acts:
            r.submit(HIM, a, at_tick=max(int(r.tick), start + off))

    def rush(self, b: Any, budget: float) -> tuple[str, list[dict]]:
        """The rushes on ``b`` (the plan's own board at the rush tick, its towers standing then): of the sets of
        ``react.rushes``' rows (each set, camo / regrow as the game sells it), as many as ``budget`` pays, each
        stream taken by the queue from now to the round's end (:meth:`queue`), its Bloon Boost after. Candidate A:
        the stream that takes most lives from the towers standing on ``b`` alone to its end (ties: most sends
        taken); candidate B: the stream whose sends the queue takes for most dollars (ties: most RBE). (words,
        every candidate in them; A, and B unless it is A's row: tag, schedule (ticks into the round), words, sends
        taken, dollars taken, lives on the standing board.)"""
        from bloonsim.decision_core import plan as P
        from bloonsim.decision_core import react as R
        from bloonsim.match.sends import quote

        ticks = self.peers[self.k + 2]["ticks"]
        start = int(b.tick) - P.clock(b.state)[1]
        cands, said = [], []
        for x in R.rushes(b.state, HIM, self.gd, budget):
            a, boost = x[3][0], [y for y in x[3] if type(y).__name__ != "SendBloons"]
            rbe = float(x[1]) / max(1, sum(type(y).__name__ == "SendBloons" for y in x[3]))  # one send's RBE
            q = quote(b.state, self.gd, HIM, a.bloonset, a.camo, a.regrow)
            n = int(budget // float(q.cost))
            sched = self.queue(b, [(0, y) for y in [a] * n + boost], ticks, start, HIM)
            g = b.clone()
            self.fund(g, HIM, budget)
            self.send(g, sched)
            lost = R.run(g.state, ME, self.gd, by=HIM, whole=True, ticks=ticks + R.RUSH_TICKS)[0]
            took = sum(type(y).__name__ == "SendBloons" for _o, y in sched)
            w = f"{n}x {a.bloonset}{' camo' * a.camo}{' regrow' * a.regrow} ${n * float(q.cost):.0f}"
            said.append(f"{w}: taken {took} (${took * float(q.cost):.0f}), {lost} lives")
            cands.append(dict(sched=sched, words=w, taken=took, dollars=took * float(q.cost), lives=lost,
                              rbe=took * rbe))
        if not cands:
            return f"no send (budget {budget:.0f})", [dict(tag="A", sched=[], words="no send", taken=0, dollars=0.0,
                                                           lives=0)]
        a = max(cands, key=lambda c: (c["lives"], c["taken"]))
        b_ = max(cands, key=lambda c: (c["dollars"], c["rbe"]))
        out = [dict(a, tag="A")] + ([] if b_ is a else [dict(b_, tag="B")])
        return f"A {a['words']}, B {b_['words']} (budget {budget:.0f}; candidates: {'; '.join(said)})", out

    def lead(self, plan: Plan, upto: int, frm: tuple | None = None) -> tuple:
        """The value games' common start: ``plan`` played from the match's start (``frm`` None) or from a copy of
        ``frm`` (a :meth:`lead` result played with the prefix) to the start of round ``upto``, he the eco peer:
        (rollout, the tick each round started, our lives at each round's end, the game's ``line``; :meth:`fwd`).
        From a copy the line is :meth:`carried`."""
        from bloonsim.decision_core import plan as P

        if frm is None:
            r, starts, lives, line = self.start.clone(), [], [], dict(dropped=set(), hush=-1)
            r = self.play(r, 1, plan, True, line=line)
        else:
            r, starts, lives, line = frm[0].clone(), list(frm[1]), list(frm[2]), self.carried(frm[3], plan)
        for m in range(len(starts) + 1, upto):
            starts.append(int(r.tick) - P.clock(r.state)[1])
            r = self.play(r, m + 1, plan, True, starts[-1] + self.peers[m]["ticks"] - CHUNK, line=line)
            lives.append(int(r.lives(ME)))
        return r, starts, lives, line

    def saver(self, plan: Plan, upto: int, frm: tuple | None = None) -> tuple:
        """The saver's game: he from the match's start (``frm`` None) or a copy of ``frm`` (a :meth:`saver` result)
        with no eco to round ``upto``'s start, against ``plan``, with his real lives (the bot's lives rule judges
        them): (rollout, its ``line``, as :meth:`lead`'s)."""
        from bloonsim.league.game import LIVES_OFFSET

        if frm is None:
            s, line = self.start.clone(), dict(dropped=set(), hush=-1)
            s.state.players[HIM].lives -= LIVES_OFFSET
            s.invalidate()
        else:
            s, line = frm[0].clone(), self.carried(frm[1], plan)
        return self.play(s, upto, plan, False, line=line), line

    def carried(self, line: dict, plan: Plan) -> dict:
        """A line played with the prefix, for ``plan``: its ``hush``; each dropped step of the prefix dropped in
        ``plan`` (the first equal step of the same list not already dropped; none: nothing)."""
        src, out = self.prefix, set()
        for i in sorted(line["dropped"]):
            lst, off = (plan.economy, 0) if i < len(src.economy) else (plan.defence, len(plan.economy))
            j = next((j + off for j, s in enumerate(lst) if s == src.all[i] and j + off not in out), None)
            if j is not None:
                out.add(j)
        return dict(dropped=out, hush=line["hush"])

    def value(self, plan: Plan) -> tuple[float, list[dict]]:
        """(the value of ``plan`` (module docstring), its three games' ends). Round K > 1: from the position at round
        K's start the prefix reached (``lead0``, ``saver0``): what ``plan`` would have played differently before it
        is not played."""
        from bloonsim.decision_core import plan as P

        last = self.k + 2
        lives0 = int(self.start.lives(ME))
        # the tick each round started, our lives at its end; the common start's line (each game goes on from a copy)
        r, starts, lives, line = self.lead(plan, last, self.lead0)
        base = r
        s = self.saver(plan, last, self.saver0)[0]
        sv = dict(cash=float(s.cash(HIM)), inc=float(s.income(HIM)), timer=float(s.state.players[HIM].income_timer),
                  lives=int(s.lives(HIM)), bought=self.end(s, "", "", 0, 0.0)["his_bought"])
        # his cash and income timer at round K+2's start: the payouts in the ticks the sample is into it taken back
        from bloonsim.constants import DT

        into, period = P.clock(s.state)[1], float(self.gd.rules.give_cash_timer)
        x = into * DT - sv["timer"]
        n = math.ceil(x / period - 1e-6) if x > 1e-6 else 0
        sv["cash"] -= sv["inc"] * n
        sv["timer"] += n * period - into * DT
        sv["into"] = f"sampled +{into} ticks, {n} payouts taken back"
        pm = self.peers[last]
        start = int(base.tick) - P.clock(base.state)[1]
        games, done = [], {}

        def kw_of(ln: dict, rival: tuple) -> dict:
            """A game's ``react.run`` keywords: the plan, the game's ``line`` and his plan."""
            return dict(steps=plan, line=ln, rival=(Plan(rival, ()), True))

        def rank(x: dict) -> float:  # a game's ``plan.score``: the worse rush for us counts
            return P.score(0.0, 0, lives0, x["tick"]) if x["dead"] else P.score(x["eco"], x["scored"], lives0)

        for name, at in (("stream", 0), ("rush", 0), ("rush late", pm["ticks"] // 2)):
            g = base.clone()
            ln = dict(dropped=set(line["dropped"]), hush=line["hush"])
            # the stream: he plays the eco peer on; a rush: no eco of his, the rush paid by the saver's budget
            rival = self.eco_step(g, HIM) if name == "stream" else ()
            if at:
                g = self.fwd(g, start + at - int(g.tick), **kw_of(ln, rival))
            budget = sv["cash"] + sv["inc"] * P.payouts(self.gd, sv["timer"], at)
            said, cands = ("", [dict(tag="", sched=[])]) if name == "stream" else self.rush(g, budget)
            outs = []
            for c in cands:  # each rush candidate's game from the rush tick, the worse for us counts
                key = (at, tuple((o, repr(x)) for o, x in c["sched"]))  # a schedule is played once
                if key not in done:
                    h = g.clone()
                    kl = kw_of(dict(dropped=set(ln["dropped"]), hush=ln["hush"]), rival)
                    if c["sched"]:
                        self.fund(h, HIM, budget)
                    self.send(h, c["sched"])
                    h, at, eco, r3 = self.finish(h, plan, kl, start + pm["ticks"] - CHUNK)
                    ends = [*starts, start, r3]
                    done[key] = {**self.end(h, name, said, lives0, eco, at), "lives": [*lives, int(h.lives(ME))],
                                 # the items of each list not done at the game's end (economy, defence)
                                 "open": [len(P.open_steps(plan, h.state, ME, kl["line"]["dropped"], d))
                                          for d in (False, True)],
                                 "rounds": [y - x for x, y in zip(ends, ends[1:])],
                                 "saver": f"cash {sv['cash']:.0f}, income {sv['inc']:.0f}, lives {sv['lives']} at "
                                          f"r{last}'s start ({sv['into']}), bought {sv['bought']}"}
                outs.append((c, done[key]))
            c, x = min(outs, key=lambda o: rank(o[1]))
            if c["tag"]:
                said += "; " + "; ".join(f"{d['tag']} {d['words']}: taken {d['taken']} (${d['dollars']:.0f}), "
                                         f"{d['lives']} lives on the board, game: {y['lost']} lost, eco {y['eco']}"
                                         for d, y in outs) + f"; counted {c['tag']}"
            games.append({**x, "name": name, "rush": said, "counted": c["tag"],
                          "cands": [dict(tag=d["tag"], words=d.get("words", ""), taken=d.get("taken", 0),
                                         dollars=d.get("dollars", 0.0), board=d.get("lives", 0), lost=y["lost"],
                                         eco=y["eco"], dead=y["dead"]) for d, y in outs]})
        if any(x["dead"] for x in games):
            return P.score(0.0, 0, lives0, min(x["tick"] for x in games)), games
        return P.score(sum(x["eco"] for x in games) / 3, min(x["scored"] for x in games), lives0), games

    def finish(self, h: Any, plan: Plan, kl: dict, est: int) -> tuple:
        """A value game ``h`` played on from its rush tick by :meth:`fwd` (to tick ``est`` at once, then ``CHUNK``
        ticks at a time) until it is in round K+3, his sent bloons are gone or have leaked and tick ``T`` is passed:
        (its end, the position at ``T``: a copy of the game at its last chunk at or before ``T`` stepped on to ``T``,
        its economy :meth:`eco` + :meth:`credit` (the line's dropped steps at ``T``), round K+3's start tick). Dead
        before ``T``: the end is the position, its economy 0. ``h`` already past ``T`` (a rush tick after ``T``):
        the position is ``h`` itself, read at its rush tick."""
        from bloonsim.decision_core import plan as P
        from bloonsim.decision_core.react import CHUNK_TICKS

        at, eco, r3, n = None, 0.0, None, est - int(h.tick)
        while not h.over:
            tick = int(h.tick)
            if r3 is None and int(h.round) > self.k + 2:
                r3 = tick - P.clock(h.state)[1]
            if at is None and self.T - tick < CHUNK_TICKS:
                at = h.clone()
                at.step(max(0, self.T - tick))
                eco = self.eco(at) + self.credit(at, plan, kl["line"]["dropped"])
            if at is not None and r3 is not None and not (h.sent_alive(ME) or h.queue_len(ME) or h.inflight_sends(HIM)):
                break
            n = n if n > 0 else CHUNK
            if at is None:  # no chunk crosses T
                n = min(n, (self.T - tick) // CHUNK_TICKS * CHUNK_TICKS)
            h, n = self.fwd(h, n, **kl), 0
        return h, h if at is None else at, eco, int(h.tick) - P.clock(h.state)[1] if r3 is None else r3

    def credit(self, r: Any, plan: Plan, dropped: set) -> float:
        """A value game's end credit (:meth:`value` only; not in ``plan.economy``, not in the reaction): for
        ``plan``'s first open economy item on ``r`` (``plan.open_steps``, the game's dropped steps), min(1, cash / its
        cost) x (the economy the board would have with that item bought now minus the economy now, both by
        ``plan.economy``; for an eco item, the same with its sends bought), never negative. The bought board: a copy
        of ``r`` given the cash it is short of the cost, the item's actions (``plan.actions``) submitted, one tick
        stepped, that cash taken back. So the figure is continuous across the purchase: at cash = cost the credit
        equals what the purchase adds. 0 with no open economy item or no price for it."""
        from bloonsim.decision_core import plan as P

        st = r.state
        op = P.open_steps(plan, st, ME, dropped)
        acts = P.actions(plan.all[op[0]], st, ME, self.gd) if op else ()
        cost = P.cost(acts, st, ME, self.gd) if acts else math.inf
        if not 0 < cost < math.inf:
            return 0.0
        cash = float(r.cash(ME))
        short = max(0.0, cost - cash)
        q = r.clone()
        if short:
            self.fund(q, ME, short)
        for a in acts:
            q.submit(ME, a)
        q.step(1)
        return min(1.0, cash / cost) * max(0.0, self.eco(q) - short - self.eco(r))

    def end(self, g: Any, name: str, said: str, lives0: int, eco: float, at: Any = None) -> dict:
        """A value game's end: lives lost, the lives left, what we bought, his sends the queue took, the economy
        ``eco`` (:meth:`finish`: read at ``T``) and the terms of ``at`` (the position at ``T``; None: the end)."""
        left = int(g.lives(ME))
        bought = lambda who: [f"t{int(x.tick)} {type(x.action).__name__[:-5]} "  # noqa: E731
                              + str(getattr(x.action, "tower", None) or getattr(x.action, "tower_id", ""))
                              + (f" ${float(x.info['cost']):.0f}" if "cost" in (x.info or {}) else "")
                              for x in g.state.action_results if int(x.player) == who and x.accepted
                              and type(x.action).__name__ in ("PlaceTower", "UpgradeTower", "SellTower")]
        sends = [(int(x.tick), str(x.action.bloonset)) for x in g.state.action_results if int(x.player) == HIM
                 and x.accepted and type(x.action).__name__ == "SendBloons"]
        dead = bool(g.over) or left <= 0
        return dict(name=name, rush=said, lost=lives0 - left, dead=dead, tick=int(g.tick), scored=left,
                    eco=0.0 if dead else round(float(eco), 1), terms=self.terms(g if at is None else at),
                    bought=bought(ME),
                    his=dict(Counter(b for _t, b in sends)), his_bought=bought(HIM),
                    his_sends=" ".join(f"t{t}" for t, _b in sends), his_lost=int(self.root.lives(HIM)) - int(g.lives(HIM)))


# ------------------------------------------------------------------------------------------------------------------
# the search
# ------------------------------------------------------------------------------------------------------------------
_G: Game | None = None


def _init(map_name: str, side: str, k: int, prefix: Plan) -> None:
    """A worker's game (built as the search's own)."""
    import contextlib
    import io

    from ladder_lib.params import LadderParams

    global _G
    with contextlib.redirect_stdout(io.StringIO()):
        _G = Game(map_name, side, k, LadderParams(), prefix)
        _G.setup()


def _value(plan: Plan) -> tuple:
    from bloonsim.decision_core import react as R

    t, n = time.perf_counter(), R.FORKS[0]
    return (*_G.value(plan), round(time.perf_counter() - t, 1), R.FORKS[0] - n)


def stands(plan: Plan, skip: tuple | None = None) -> list[Any]:
    """The towers ``plan`` buys (but the one ``skip`` = (tower, spot)), as ``AtomSource._overlaps`` reads them."""
    from types import SimpleNamespace

    return [SimpleNamespace(type_name=s.tower, x=s.spot[0], y=s.spot[1]) for s in plan.all
            if s.kind == "buy" and (s.tower, s.spot) != skip]


def spots(g: Game, plan: Plan, typ: str, skip: tuple | None = None) -> list[tuple[float, float]]:
    """The spots of ``typ`` that no tower of ``plan`` (but ``skip``) overlaps: the spot pass's winner of ``typ``
    (``Game.pref``) first, then the spot table's order."""
    stand = stands(plan, skip)
    order = ([g.pref[typ]] if typ in g.pref else []) + [(x, y) for x, y, _w in g.src.spots.get(typ, ())]
    return [p for p in dict.fromkeys(order) if not g.src._overlaps(typ, p, stand)]


def free(g: Game, plan: Plan, typ: str) -> tuple[float, float] | None:
    """The first of :func:`spots`."""
    return next(iter(spots(g, plan, typ)), None)


def move(plan: Plan, tower: tuple, to: tuple[float, float]) -> Plan:
    """``plan`` with every item of ``tower`` = (type, spot) at ``to``."""
    f = lambda s: dataclasses.replace(s, spot=tuple(to)) if (s.tower, s.spot) == tower else s  # noqa: E731
    return Plan(tuple(map(f, plan.economy)), tuple(map(f, plan.defence)))


def eco_item(g: Game, eco: tuple, j: int, step: float = ECO_STEPS[0]) -> tuple:
    """``eco`` with an eco item of ``step`` more income than the items before place ``j`` at ``j`` (merged into
    a free eco item right before it: the summed target)."""
    merge = j > g.frozen[0] and eco[j - 1].kind == "eco"
    base = max((float(s.income) for s in eco[:j] if s.kind == "eco"), default=g.income0)
    return (*eco[:j - merge], Step("eco", income=base + step), *eco[j:])


def candidates(g: Game) -> list[Plan]:
    """The enumerated plans (module docstring): after the fixed items, every economy of ``N_MOVES`` moves F (the
    next farm at its first free spot), T (the next path-0 tier of the first farm of the list whose path 0 is under 4
    and whose lower path after the tier is at most 2), E (an
    eco item, :func:`eco_item`), a sequence with an impossible move left out; each with every defence opening: none,
    or a tower of each defence type at its first free spot by round K+1 or by round K+2."""
    import itertools

    farm = next(t for t in g.src.place_types if t in g.src.eco)
    out = []
    for moves in itertools.product("FTE", repeat=N_MOVES):
        eco = g.base.economy
        for m in moves:
            farms = [s.spot for s in eco if s.kind == "buy" and s.tower == farm]
            tier = {f: [sum(s.kind == "upgrade" and s.spot == f and s.path == p for s in eco) for p in (0, 1)]
                    for f in farms}
            if m == "F":
                spot = free(g, Plan(eco, g.base.defence), farm)
                nxt = None if spot is None else (*eco, Step("buy", farm, spot))
            elif m == "T":  # the tier limits of ``children``'s: at most 4, and the other path at most 2 then
                f = next((f for f in farms if tier[f][0] < 4 and min(tier[f][0] + 1, tier[f][1]) <= 2), None)
                nxt = None if f is None else (*eco, Step("upgrade", farm, f, 0, tier[f][0] + 1))
            else:
                nxt = eco_item(g, eco, len(eco))
            if nxt is None:
                break
            eco = nxt
        else:
            bare = Plan(eco, g.base.defence)
            out.append(bare)
            for typ in (t for t in g.src.place_types if t not in g.src.eco):
                spot = free(g, bare, typ)
                out += [] if spot is None else [Plan(eco, (*g.base.defence, Step("buy", typ, spot, round=r)))
                                                for r in (g.k + 1, g.k + 2)]
    return list(dict.fromkeys(out))


def children(g: Game, plan: Plan) -> list[Plan]:
    """The plans one change from ``plan`` (module docstring), every change after the fixed items of each list."""
    eco, dfc = plan.economy, plan.defence
    src, (ne, nd) = g.src, g.frozen
    tower = lambda s: (s.tower, s.spot)  # noqa: E731

    def ups(lst: Sequence[Any], rounds: Sequence[int | None]) -> list[Any]:
        tiers: dict[tuple, list[int]] = {}
        for s in lst:
            if s.kind == "buy":
                tiers[tower(s)] = [0, 0]
            elif s.kind == "upgrade":
                tiers[tower(s)][s.path] += 1
        out = []
        for (typ, spot), ab in tiers.items():
            for p in (0, 1):
                n = list(ab)
                n[p] += 1
                if max(n) <= 4 and min(n) <= 2:
                    out += [Step("upgrade", typ, spot, p, n[p], round=rnd) for rnd in rounds]
        return out

    def into(lst: tuple, n0: int, s: Any) -> list[tuple]:
        """``lst`` with ``s`` at each place from ``n0`` on (a tier: after its tower's items)."""
        lo = max([n0] + [j + 1 for j, x in enumerate(lst) if s.kind == "upgrade" and tower(x) == tower(s)])
        return [(*lst[:j], s, *lst[j:]) for j in range(lo, len(lst) + 1)]

    def cut(lst: tuple, n0: int) -> list[tuple]:
        """``lst`` without one of its items from ``n0`` on: an eco item, or a tower's last item."""
        return [lst[:j] + lst[j + 1:] for j in range(n0, len(lst))
                if lst[j].kind == "eco" or not any(tower(x) == tower(lst[j]) for x in lst[j + 1:])]

    es, ds = cut(eco, ne), cut(dfc, nd)
    farm = next(t for t in src.place_types if t in src.eco)
    f = free(g, plan, farm)
    for s in ([Step("buy", farm, f)] if f else []) + ups(eco, (None,)):
        es += into(eco, ne, s)
    es += [eco_item(g, eco, j, d) for j in range(ne, len(eco) + 1) for d in ECO_STEPS]
    rounds = (None, g.k + 1, g.k + 2)
    for typ in src.place_types:
        p = None if typ in src.eco else free(g, plan, typ)
        for rnd in rounds if p is not None else ():
            ds += into(dfc, nd, Step("buy", typ, p, round=rnd))
    for s in ups(dfc, rounds):
        ds += into(dfc, nd, s)

    def live(e: tuple) -> bool:
        """Every eco item above the highest eco target before it (one at or below it sends nothing)."""
        tops = [float(s.income) for s in e if s.kind == "eco"]
        return all(b > max(tops[:i], default=-math.inf) for i, b in enumerate(tops))

    return [Plan(e, dfc) for e in es if live(e)] + [Plan(eco, d) for d in ds]


def words(plan: Plan) -> str:
    from bloonsim.decision_core import plan as P

    def one(s: Any) -> str:
        if s.kind == "eco":
            return f"eco to {s.income:.0f}"
        n = P.NAMES.get(str(s.tower), str(s.tower))
        r = f" by r{s.round}" if s.round else ""
        if s.kind == "buy":
            return f"{n} at {s.spot[0]:.0f},{s.spot[1]:.0f}{r}"
        return f"{n} p{s.path}t{s.tier}{r}"

    return "[" + ", ".join(map(one, plan.economy)) + "] [" + ", ".join(map(one, plan.defence)) + "]"


class Capped(Exception):
    """The time cap of :func:`search` passed in a stage: (the stage and how many of its plans were valued, every
    plan's value so far)."""


def search(g: Game, pool: Any, save: Any, seed: Plan | None = None, until: float | None = None) -> tuple:
    """The best plan (the best mean of the last stage), every plan's (value, games, seconds, forks) and the last
    stage's rows; ``save(best, vals, False)`` after the spot
    pass and after every layer (the best so far: a stopped run leaves a result). ``seed``: the first stage values
    it and ``prev`` in place of the enumeration (:func:`candidates`). ``until``: a ``time.perf_counter()`` time;
    past it a stage takes the results already finished (at least one) and raises :class:`Capped`."""
    import multiprocessing

    vals: dict[Plan, tuple] = {}
    skipped: set[Plan] = set()  # the children given their parent's value (not valued)
    t0 = time.perf_counter()
    nd = g.frozen[1]
    opening = lambda p: tuple((s.tower, s.round) for s in p.defence[nd:])  # noqa: E731 - the free items' only

    def value(plans: list[Plan], stage: str) -> None:
        new = [p for p in dict.fromkeys(plans) if p not in vals]
        it = pool.imap(_value, new, chunksize=1)
        for n, p in enumerate(new):
            late = n > 0 and until is not None and time.perf_counter() > until
            try:
                v = it.next(0 if late else None)
            except multiprocessing.TimeoutError:
                raise Capped(f"{stage}: {n} of {len(new)} plans valued", vals) from None
            vals[p] = v
            print(f"{v[0]:.0f} {words(p)}: " + "; ".join(f"{x['name']} {x['lost']} lost {x['eco']:.0f}"
                                                         for x in v[1]) + f" ({v[2]} s, {v[3]} forks)", flush=True)

    def spot_pass(p: Plan, stage: str) -> Plan:
        """Each free defence tower of ``p`` in turn at each of its first ``N_SPOTS`` spots, the best kept; the
        winning spot becomes its type's first spot (``g.pref``)."""
        for i in [i for i in range(nd, len(p.defence)) if p.defence[i].kind == "buy"]:
            s = p.defence[i]  # moves keep the items' places: the tower of place i, where it stands now
            tries = [(c, move(p, (s.tower, s.spot), c)) for c in spots(g, p, s.tower, (s.tower, s.spot))[:N_SPOTS]]
            value([q for _c, q in tries], f"{stage}, {s.tower} at place {i}")
            for c, q in tries:
                print(f"spot pass: {s.tower} at {c[0]:.0f},{c[1]:.0f}: {vals[q][0]:.0f}", flush=True)
            c, p = max([(s.spot, p), *tries], key=lambda x: vals[x[1]][0])
            g.pref[s.tower] = tuple(c)
        return p

    def relocate(p: Plan) -> Plan:
        """``p`` with each free defence tower of a type the spot pass placed at that spot where no other overlaps."""
        for s in [s for s in p.defence[nd:] if s.kind == "buy" and s.tower in g.pref]:
            if g.pref[s.tower] in spots(g, p, s.tower, (s.tower, s.spot)):
                p = move(p, (s.tower, s.spot), g.pref[s.tower])
        return p

    first = [*(candidates(g) if seed is None else [seed]), g.prev]
    value(first, "enumerated" if seed is None else "seeded")
    ranked = sorted(dict.fromkeys(first), key=lambda c: -vals[c][0])
    print(f"{'enumerated' if seed is None else 'seeded'}: {len(ranked)} plans valued, best {vals[ranked[0]][0]:.0f}, {time.perf_counter() - t0:.0f} s",
          flush=True)
    n0 = len(vals)
    spot_pass(ranked[0], "spot pass")
    again = [relocate(p) for p in ranked[:N_TOP]]
    value(again, f"the top {N_TOP} again")
    ranked = sorted(vals, key=lambda c: -vals[c][0])
    print(f"spot pass and the top {N_TOP} again: {len(vals) - n0} plans valued, best {vals[ranked[0]][0]:.0f}, "
          f"{time.perf_counter() - t0:.0f} s; first spots {g.pref}", flush=True)
    save(ranked[0], vals, False)
    beam =ranked[:WIDTH] + [c for c in {opening(c): c for c in reversed(ranked)}.values() if c not in ranked[:WIDTH]]
    layer = 0
    while beam:
        kids = list(dict.fromkeys(c for p in beam if len(p.all) < MAX_ITEMS for c in children(g, p) if c not in vals))
        # an economy item appended behind an economy item its parent left undone in every game is never bought
        # (``plan.next`` plays the first open economy item first): the child gets the parent's value, no beam place
        behind = {c: p for p in beam for c in kids if c.defence == p.defence and c.economy[:-1] == p.economy
                  and all(x["open"][0] for x in vals[p][1])}
        for c, p in behind.items():
            vals[c] = vals[p]
            skipped.add(c)
            print(f"behind: {words(c)} valued as {words(p)}", flush=True)
        kids = [c for c in kids if c not in behind]
        if not kids:
            break
        top = max(v[0] for v in vals.values())
        layer += 1
        value(kids, f"layer {layer}")
        best = max(vals[c][0] for c in kids)
        print(f"layer: {len(kids)} plans valued, best {best:.0f}, {time.perf_counter() - t0:.0f} s", flush=True)
        save(max(vals, key=lambda p: vals[p][0]), vals, False)
        if best - top < MIN_GAIN:
            break
        ranked = sorted(kids, key=lambda c: -vals[c][0])
        # besides the best WIDTH, the best of each defence timing (the round of the first free defence item with one)
        timing = lambda p: next((s.round for s in p.defence[nd:] if s.round), None)  # noqa: E731
        beam = ranked[:WIDTH] + [c for c in {timing(c): c for c in reversed(ranked)}.values() if c not in ranked[:WIDTH]]
    n0 = len(vals)
    spot_pass(max(vals, key=lambda p: vals[p][0]), "spot pass on the best")
    print(f"spot pass on the best: {len(vals) - n0} plans valued, {time.perf_counter() - t0:.0f} s", flush=True)
    # the last stage: the best N_NOISE plans valued (not skipped) each with its NUDGES variants; the best mean wins
    tops = sorted((p for p in vals if p not in skipped), key=lambda p: -vals[p][0])[:N_NOISE]
    var = {p: nudges(g, p) for p in tops}
    value([q for p in tops for q in var[p]], "noise")
    noise = []
    for p in tops:
        vs = [vals[p][0]] + [vals[q][0] for q in var[p]]
        noise.append(dict(plan=words(p), own=round(vs[0], 1), mean=round(sum(vs) / len(vs), 1),
                          range=round(max(vs) - min(vs), 1), variants=[round(v, 1) for v in vs[1:]]))
        print(f"noise: mean {sum(vs) / len(vs):.0f}, range {max(vs) - min(vs):.0f}, own {vs[0]:.0f}, variants "
              f"{', '.join(f'{v:.0f}' for v in vs[1:])}: {words(p)}", flush=True)
    win = tops[max(range(len(tops)), key=lambda i: noise[i]["mean"])]
    print(f"noise: {len(tops)} plans with {sum(map(len, var.values()))} variants, {time.perf_counter() - t0:.0f} s; "
          f"best mean {words(win)}", flush=True)
    return win, vals, noise


def nudges(g: Game, plan: Plan) -> list[Plan]:
    """``plan`` with its first free defence tower (none: its first free farm) moved by each of ``NUDGES`` pixels,
    its upgrades with it; [] with neither."""
    s = next((s for s in (*plan.defence[g.frozen[1]:], *plan.economy[g.frozen[0]:]) if s.kind == "buy"), None)
    return [] if s is None else [move(plan, (s.tower, s.spot), (s.spot[0] + dx, s.spot[1] + dy)) for dx, dy in NUDGES]


def pool(g: Game, n: int = WORKERS) -> Any:
    """``n`` daemon processes, each with ``g``'s game (``multiprocessing.Pool``: a worker exits when the task
    pipe closes, so a stopped parent leaves none)."""
    import multiprocessing

    return multiprocessing.get_context("spawn").Pool(n, _init, (g.map, g.side, g.k, g.prefix))


def plan_dict(plan: Plan) -> dict[str, list[dict]]:
    return {"economy": [s.to_dict() for s in plan.economy], "defence": [s.to_dict() for s in plan.defence]}


def plan_of(d: dict) -> Plan:
    from bloonsim.decision_core.plan import step_from

    return Plan(*(tuple(map(step_from, d[k])) for k in ("economy", "defence")))


def seeded(g: Game, d: dict) -> Plan:
    """The plan of search result ``d`` (another map side's) on ``g``'s side: the n-th tower of a type it buys (in its
    order, economy then defence) at index n of this side's spot table of that type (``src.spots``: a farm, the farm
    chain); upgrades follow their tower; a tower past the table is dropped with its upgrades (printed); eco items
    copied."""
    import collections

    src, n, to = plan_of(d["steps"][d["side"]]), collections.Counter(), {}
    for s in (s for s in src.all if s.kind == "buy"):
        table, i = g.src.spots.get(s.tower) or [], n[s.tower]
        n[s.tower] += 1
        to[(s.tower, s.spot)] = tuple(table[i][:2]) if i < len(table) else None
        if i >= len(table):
            print(f"seed {g.map} {g.side}: {s.tower} number {i + 1}, past this side's {len(table)} spots: dropped "
                  f"with its upgrades", flush=True)
    return Plan(*(tuple(s if s.spot is None else dataclasses.replace(s, spot=to[(s.tower, s.spot)])
                        for s in lst if s.spot is None or to.get((s.tower, s.spot)) is not None)
                  for lst in (src.economy, src.defence)))


def after_base(g: Game, seed: Plan) -> Plan:
    """``seed`` (:func:`seeded`) after the items this side's prefix has bought (``g.base``, fixed first, as every
    candidate): the seed's n-th tower of a type is the base's n-th of that type when the base has one (its
    upgrades with it); then each seed item in its order but one the base holds: a buy or upgrade equal to a base
    item in kind, tower, spot, path and tier, an eco item of no more income than the base's highest."""
    import collections

    have: dict[str, list] = {}
    for s in (s for s in g.base.all if s.kind == "buy"):
        have.setdefault(s.tower, []).append(s.spot)
    n, at = collections.Counter(), {}
    for s in (s for s in seed.all if s.kind == "buy"):
        hs = have.get(s.tower, [])
        at[(s.tower, s.spot)] = hs[n[s.tower]] if n[s.tower] < len(hs) else s.spot
        n[s.tower] += 1
    key = lambda s: (s.kind, s.tower, s.spot, s.path, s.tier)  # noqa: E731
    held = {key(s) for s in g.base.all}
    top = max((float(s.income) for s in g.base.economy if s.kind == "eco"), default=-math.inf)
    mv = lambda s: s if s.spot is None else dataclasses.replace(s, spot=at[(s.tower, s.spot)])  # noqa: E731
    rest = [tuple(x for x in map(mv, lst) if not (float(x.income) <= top if x.kind == "eco" else key(x) in held))
            for lst in (seed.economy, seed.defence)]
    return Plan(g.base.economy + rest[0], g.base.defence + rest[1])


def other_side(map_name: str, src: str, dst: str, plan: Plan) -> tuple[Plan, list[tuple]]:
    """The plan of side ``src`` of a mirrored map written for side ``dst``: each spot mirrored (:func:`mirror`); a
    tower's spot the best equivalent there of its spot on ``src`` (``maps_ai.placement.equivalent_spot`` on the
    empty board), its later items with it; an item whose spot has no mirror or no legal spot is left out. (The plan,
    the placements moved off their mirrored point: (item, tower, mirrored point, spot).)"""
    from bloonsim.maps_ai.placement import equivalent_spot

    from ladder_lib.params import LadderParams

    g = Game(map_name, dst, 1, LadderParams())
    to: dict[tuple, Any] = {}
    moves = []
    for i, s in enumerate(plan.all):
        if s.kind == "buy":
            p = mirror(g.gd, g.map, src, dst, *s.spot)
            q = None if p is None else equivalent_spot(g.root.state.sides[ME], g.gd, str(s.tower), src, s.spot, p)
            to[(s.tower, s.spot)] = q
            if q is None:
                print(f"{map_name} {dst}: {s.tower} of {s.spot} has no legal spot; its items are left out", flush=True)
            elif math.dist(q, p) > 0.0:
                moves.append((i, s.tower, p, q))
    return Plan(*(tuple(s if s.spot is None else dataclasses.replace(s, spot=tuple(to[(s.tower, s.spot)]))
                        for s in lst if s.spot is None or to.get((s.tower, s.spot)) is not None)
                  for lst in (plan.economy, plan.defence))), moves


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
    gets the same plan with mirrored spots), written to ``ladder/<version>/own/r<K>/search/<map>_<side>.json``."""
    from ladder_lib.game import safe, write_json
    from ladder_lib.params import LadderParams

    ap = argparse.ArgumentParser(prog="tools/ladder.py search-one")
    ap.add_argument("--version", required=True, help="the ladder folder of the result")
    ap.add_argument("--round", type=int, required=True, dest="k", help="K: the plan is valued to the end of K+2")
    ap.add_argument("--map", required=True)
    ap.add_argument("--side", default=SIDES[0], choices=SIDES)
    ap.add_argument("--seed", default=None, metavar="FILE", help="another map side's result (this round's), moved "
                    "here (seeded, after_base): the first stage values it and prev, no enumeration")
    ap.add_argument("--workers", type=int, default=WORKERS, help="processes valuing plans")
    ap.add_argument("--log", default=None, metavar="FILE", help="the stage output written to this file instead")
    ap.add_argument("--seconds", type=float, default=None, help="the time cap: past N seconds from the start the "
                    "stage in progress takes the results already finished, the best so far is saved (done false, "
                    "capped: the stage and its plans valued) and the run exits 0")
    a = ap.parse_args(list(argv) if argv is not None else None)
    if a.log:
        import sys

        sys.stdout = open(a.log, "w", buffering=1, encoding="utf-8")  # noqa: SIM115 - the run's whole output

    t0 = time.perf_counter()
    prefix = EMPTY
    if a.k > 1:  # the prefix: this version's round k-1 result of the map side (round 1 starts afresh)
        prev = _dir(a.version, a.k - 1) / f"{safe(a.map)}_{safe(a.side)}.json"
        if not prev.is_file():
            print(f"search-one {a.map} {a.side} r{a.k}: no round {a.k - 1} result {prev}", flush=True)
            return 2
        prefix = plan_of(json.loads(prev.read_text(encoding="utf-8"))["steps"][a.side])
    g = Game(a.map, a.side, a.k, LadderParams(), prefix)
    g.setup()
    out = _dir(a.version, a.k) / f"{safe(g.map)}_{safe(g.side)}.json"

    def save(best: Plan, vals: dict, done: bool, capped: str | None = None, noise: list | None = None) -> dict:
        """The result file of ``best`` (``done`` False: the best so far, written after a layer; ``capped``: the
        stage the time cap stopped and how many of its plans were valued; ``noise``: the last stage's plans, each
        with its own value, its variants', their mean and range)."""
        by_side = {g.side: plan_dict(best)}
        if mirrored(g.map):
            for sd in SIDES:
                if sd != g.side:
                    p, moves = other_side(g.map, g.side, sd, best)
                    by_side[sd] = plan_dict(show_moves(g.map, sd, p, moves))
        v = vals[best]
        res = {"schema": SCHEMA, "map": g.map, "side": g.side, "k": a.k, "towers": list(g.towers),
               "val": round(v[0], 1), "games": v[1], "prev": round(vals[g.prev][0], 1) if g.prev in vals else None,
               "done": done, "capped": capped, "noise": noise,
               "fixed": list(g.frozen), "nodes": len(vals), "width": WIDTH, "steps": by_side,
               # the best plan with a defence item standing by round 1 or 2 (a tower before the farm)
               "early": next(({"val": round(vals[p][0], 1), "plan": words(p), "games": vals[p][1]}
                              for p in sorted(vals, key=lambda p: -vals[p][0])
                              if any(s.round in (1, 2) for s in p.defence)), None),
               "spots": g.src.spot_table(), "notes": list(g.src.notes), "wall_s": round(time.perf_counter() - t0, 1),
               **code()}
        write_json(out, res)
        return res

    seed = None if a.seed is None else after_base(g, seeded(g, json.loads(Path(a.seed).read_text(encoding="utf-8"))))
    try:
        with pool(g, a.workers) as ex:
            best, vals, noise = search(g, ex, save, seed, None if a.seconds is None else t0 + a.seconds)
    except Capped as c:  # the best so far saved, not done
        stage, vals = c.args
        print(f"capped at {a.seconds} s in {stage}", flush=True)
        print("\n".join(show_lines(save(max(vals, key=lambda p: vals[p][0]), vals, False, stage))))
        return 0
    print("\n".join(show_lines(save(best, vals, True, noise=noise))))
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
    ap.add_argument("--procs", type=int, default=1, help="searches at a time (each uses 1 + WORKERS processes)")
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
            P.save(r["map"], side, plan_of(steps))
        print(f"{r['map']} {r['side']}: value {r['val']} (previous plan {r.get('prev')}), {r['nodes']} plans valued, "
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
        args = ["--round", str(k)] + (["--rerun"] if a.rerun else [])
        with open(od / "rounds.log", "a", encoding="utf-8") as log, contextlib.redirect_stdout(log):
            main_search(["--version", a.version] + args + (["--maps", *a.maps] if a.maps else []))
            ts = time.perf_counter() - t0
            main_run(["--version", "worktree", "--out-version", a.version, "--procs", str(a.procs)] + args
                     + (["--maps", *a.maps] if a.maps else []))
            vk = write_table(a.version, "own", k)[1]
        lw = [not w.get("fail") for w in (v.get("whole") or {} for v in vk) if w.get("counted")]
        line = (f"round {k}: {len(list(_dir(a.version, k).glob('*.json')))} plans, search {ts:.0f} s; ladder: "
                f"{sum(lw)} of {len(lw)} counted seats pass the verdict; wall {time.perf_counter() - t0:.0f} s")
        (od / "ROUND.txt").write_text(line + "\n", encoding="utf-8")
        (od / "MANIFEST.json").write_text(json.dumps(here, indent=1) + "\n", encoding="utf-8")
        print(line, flush=True)
    return 0


def show_moves(map_name: str, side: str, plan: Plan, moves: Sequence[tuple]) -> Plan:
    """Print the placements :func:`other_side` moved off their mirrored point; ``plan``."""
    for i, typ, p, q in moves:
        print(f"{map_name} {side} item {i} {typ}: mirrored ({p[0]:.1f}, {p[1]:.1f}) -> ({q[0]:.1f}, {q[1]:.1f}), "
              f"{math.dist(p, q):.1f} px", flush=True)
    return plan


def main_plan_repair(argv: Sequence[str] | None = None) -> int:
    """``ladder.py plan-repair --maps <map>...``: the stored plan of each mirrored map gets its other side written
    again from its searched side (``left``) by :func:`other_side`."""
    from bloonsim.decision_core import plan as P

    ap = argparse.ArgumentParser(prog="tools/ladder.py plan-repair")
    ap.add_argument("--maps", nargs="+", required=True)
    a = ap.parse_args(list(argv) if argv is not None else None)
    for m in a.maps:
        plan = P.load(m, SIDES[0])
        if not plan.all or not mirrored(m):
            print(f"{m}: no plan of side {SIDES[0]}, or its sides are not mirrored; nothing to repair")
            continue
        for sd in SIDES[1:]:
            print(f"{m} {sd}: -> {P.save(m, sd, show_moves(m, sd, *other_side(m, SIDES[0], sd, plan)))}")
    return 0


def show_lines(res: dict) -> list[str]:
    plan = plan_of(res["steps"][res["side"]])
    out = [f"{res['map']} {res['side']} r{res['k']}: value {res['val']} (previous plan {res.get('prev')}, fixed items "
           f"{res.get('fixed')}), "
           f"{res['nodes']} plans valued, {res['wall_s']} s, width {res.get('width')}", "  " + words(plan)]

    def games(gs: list[dict]) -> list[str]:
        return [f"  {x['name']} {x['rush']}: {x['lost']} lost, lives at each "
                f"round's end {x['lives']}, round ticks {x['rounds']}, eco {x['eco']}, {x['terms']}, "
                f"his {x['his']}, bought {x['bought']}" for x in gs]

    out += games(res["games"])
    e = res.get("early")
    return out + ([f"  best with a defence item by round 1 or 2: {e['val']} {e['plan']}"] + games(e["games"]) if e else [])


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
