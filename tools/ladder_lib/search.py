"""The plan search (``docs/league/SEARCH_V2.md``): one build order per map side, found with no opponent in it.

The game searched is the map with the bot's fixed loadout against a player whose field has the peer's defence towers
from tick 0 (:meth:`Game.arm`), so a round ends when his round bloons clear as in a real match; his lives are raised
so the round bloons do not end the match. A plan is two ordered lists, ``(economy, defence)`` of ``plan.Step``:
``economy`` (a farm at a spot, a farm tier, an eco send to an income target), bought in list order, each at the
first decision the cash covers it; ``defence`` (a tower at a spot, a tower tier): an item with a ``round`` r stands
by the start of round r (bought from the start of round r-1, before economy), an item without one is bought by the
reaction when its hold fork fails, list items first. Never a sale, a boost or a power.

The value of a plan for the search of round K (:meth:`Game.value`): three continuous games from the match's start
to the end of round K+2, the plan executed by ``react.run`` (the live rules, and the live reaction on every think;
every power of ours set as spent), each scored once at its end by ``plan.score`` (``plan.economy`` there plus the
end credit of :meth:`Game.credit`, the cash in hand counted pro rata toward the plan's first open economy item at
what buying it adds, and the lives left from the game's starting lives: dead below everything, every life past
``plan.spare`` of them before any economy). A game
ends when round K+2 is over
and his sent bloons are gone or have leaked, the bot reacting to the last tick. In each round K to K+2 his eco
stream (:meth:`Game.peer`: our seat playing the round K-1 result in round K, then :meth:`Game.invest`;
:meth:`Game.stream`) is sent at us from the round's start; in round
K+2 the games part: (1) the stream; (2) a rush at the round's start; (3) a rush at half the round (the peer's
length of it), no eco in round K+2 in either. The rush: of ``react.rushes`` for the cash of the saver at the rush
tick (the peer from round K's start with no plan and no eco, his reaction holding the eco stream: his cash at
round K+2's start, plus the income paid by the rush tick), chosen per plan and rush game on the plan's own board
at the rush tick (:meth:`Game.rush`): the set whose whole stream, as the queue takes it, takes most lives from
the towers standing then alone. His actions in each game are submitted at the ticks his queue takes them
(:meth:`Game.queue`, on the game's own board at the round's start); games with the same schedule are played once.
The plan's value: the fewest lives left of the three games (``plan.score``'s order), then the mean of their
economies; dead in one: dead.

The search (:func:`search`). Fixed are the round K-1 result's items bought by round K's start in its value game
(first in their list, in order); every other item is free. (1) Enumerated plans (:func:`candidates`): after the fixed
items, every economy of ``N_MOVES`` moves, each the next farm at its first free spot, the next path-0 tier of the
first farm of the list that has one, or an eco item (merged into an eco item it follows), a sequence with an
impossible move left out; each with every defence opening (none, or a tower of each defence type at its first free
spot by round K+1 or by round K+2: due from round K's or round K+1's start). They and the round K-1 result (fixed
items first) are valued. The spot pass (:func:`search`) on the best of them: each free defence tower in turn
valued at each of its first ``N_SPOTS`` spots (:func:`spots`), the best kept; each winning spot is then its tower
type's first spot (``Game.pref``), and the enumeration's best ``N_TOP`` are valued again with their towers there.
(2) A best-first beam from the best ``WIDTH`` of all these and the best of each defence opening not among them;
after that a layer keeps the best ``WIDTH`` and the best of each defence timing (the round of the first defence
item with a round, or none) not among them. A node's children insert one item at any place after the fixed items
of its list (a tier: after its tower's items) or remove one free item (an eco item, or a tower's last item): in
``economy`` the next farm at the first free farm spot, each open farm tier, eco of the round's eco set to
``ECO_STEP`` more income (merged into a free eco item it follows); in ``defence`` each tower type at its first free
spot and each open tier of a tower of the list, each without a round, by round K+1 and by round K+2. It stops at
the first layer whose best does not beat the best valued before it, or when no node has fewer than ``MAX_ITEMS``
items; the spot pass then runs once more on the best plan. Two plans with the same lists are one node. A node
costs three games
from the match's start (no state is cached).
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
#: the income an eco item adds; the economy moves of an enumerated plan; the spots the spot pass tries per tower;
#: the enumerated plans valued again with the spot pass's spots
ECO_STEP, N_MOVES, N_SPOTS, N_TOP = 10.0, 4, 5, 10
#: the ticks a value game runs at a time past an estimate (the live think period)
CHUNK = 60
#: coverage spots per tower type besides the map book's spots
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
        #: the valued rounds K to K+2
        self.marks = [self.k, self.k + 1, self.k + 2]
        #: the peer in each valued round (:meth:`peer`): cash, income and income timer at its start, its ticks, his
        #: eco sends (ticks into the round, bloon set) and one send's price
        self.peers: dict[int, dict[str, Any]] = {}
        self.src = AtomSource.build(self.root.state, ME, gd, self.towers, 1,
                                    dataclasses.replace(lp, N_COVER=N_COVER, TARGETING_ATOMS=False))
        self.start: Any = None
        #: his eco set (the first valued round's with sends) and our income at the start, for the eco items
        self.eco_set: str | None = None
        self.income0 = float(self.root.income(ME))

    def setup(self) -> None:
        """His field armed from the prefix's board at round K's start, the peer, the value games' root (his cash
        1e9: the rows and the stream are paid by the peer budget; every power of ours spent)."""
        from bloonsim.fast import Rollout
        from bloonsim.match.snapshot import clone_state

        kw = dict(steps=self.prefix)
        self.arm(self.go(self.root.clone(), self.k, kw))
        self.peer(self.go(self.root.clone(), self.k, kw))
        s = clone_state(self.root.state)
        s.players[HIM].cash = 1e9
        for t in s.players[ME].powers:
            t.uses = int(t.max_uses)
        self.start = Rollout(s, self.gd, copy=False, require_native=False)
        self.eco_set = next((p["eco"][0][1].bloonset for p in self.peers.values() if p["eco"]), None)
        # the prefix's items bought by round K's start in the value game: fixed, in order, first in their list
        from bloonsim.decision_core import plan as P

        r, pl = self.go(self.start.clone(), self.k, kw), self.prefix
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

    def arm(self, r: Any) -> None:
        """His field plays what the peer has (the round's end, ``match.rounds``, then waits for his clear as in a
        real match, not for his round bloons walking a bare track to the fail-safe): ``root`` becomes the root
        with, on his field from tick 0, every non-farm tower standing on ``r`` (the prefix's board at the start
        of the searched rounds; the first search: one Monkey Apprentice 0/0), its type and tiers, at his spot of
        the same rank in the same type's spot list of an ``AtomSource`` of his side, bought with cash he does not
        keep. Printed: his towers, and any the engine refuses."""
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
        every ``CHUNK`` tick (the peer's reinvestment rule only)."""
        from bloonsim.fast.rollout import StopWhen
        from bloonsim.match.actions import CollectAt

        stop = None if rnd is None else StopWhen(round_reached=int(rnd))
        end = int(r.tick) + int(ticks)
        while r.tick < end and not r.over and (rnd is None or r.round < rnd):
            t = int(r.tick)
            if t % CHUNK == CHUNK - 1:
                for c in r.observe(ME, since_tick=t).my_board.collectables or ():
                    r.submit(ME, CollectAt(float(c.x), float(c.y)), at_tick=t)
                nxt = t + 1
            else:
                nxt = t - t % CHUNK + CHUNK - 1
            if not r.step(min(end, nxt) - t, stop=stop):
                break

    def fwd(self, r: Any, ticks: int, **kw: Any) -> Any:
        """``r`` played ``ticks`` ticks by ``react.run`` (the plan of ``kw`` by the live rules, the live reaction)."""
        from bloonsim.decision_core import react as R

        return R.run(r.state, ME, self.gd, ticks=max(1, int(ticks)), towers=self.towers, **kw)[3]

    def go(self, r: Any, m: int, kw: dict, est: int = 0) -> Any:
        """``r`` played by :meth:`fwd` to the start of round ``m``: to tick ``est`` at once, then ``CHUNK`` ticks
        at a time."""
        if est > int(r.tick):
            r = self.fwd(r, est - int(r.tick), **kw)
        while not r.over and r.round < m:
            r = self.fwd(r, CHUNK, **kw)
        return r

    # ---- what a board is worth ----
    def credit(self, r: Any, plan: Plan) -> tuple[float, str]:
        """The value game's end credit (the search's value only; ``plan.economy`` and the ladder do not use it): the
        cash in hand counted toward the plan's first open economy item, pro rata. Its gain is :meth:`eco` of the
        position with the item bought now and its price added to the cash, less :meth:`eco` of the position as it
        is, both played the ticks the item takes to land; the credit is min(1, spendable cash / its price) x the
        gain, spendable cash being the cash less what our actions on their way take (``react.owed``). Nothing when
        the plan has no open economy item, the engine has no price for it, or the gain is not positive.
        (credit, words)."""
        from bloonsim.decision_core import plan as P
        from bloonsim.decision_core import react as R
        from bloonsim.fast import Rollout
        from bloonsim.match.snapshot import clone_state

        st, gd = r.state, self.gd
        plan = P.fit(plan, st, ME, gd)[0]  # a buy step's spot as the live player would place it
        i = next(iter(P.open_steps(plan, st, ME)), None)
        acts = () if i is None else P.actions(plan.all[i], st, ME, gd)
        price = P.cost(acts, st, ME, gd) if acts else math.inf
        if not 0.0 < price < math.inf:
            return 0.0, "no open economy item with a price"
        mine = [(a.action, int(a.tick)) for a in st.pending_actions if int(a.player) == ME]
        spend = max(0.0, float(st.players[ME].cash) - R.owed(mine, st, ME, gd))
        ticks = max(map(R.delay, acts)) + 1
        paid = clone_state(st)
        paid.players[ME].cash += price
        now, buy = (Rollout(s, gd, copy=False, require_native=False) for s in (clone_state(st), paid))
        for a in acts:
            buy.submit(ME, a)
        now.step(ticks)
        buy.step(ticks)
        gain = self.eco(buy) - self.eco(now)
        got = min(1.0, spend / price) * gain if gain > 0.0 else 0.0
        return got, f"credit {got:.0f}: {P.words(plan, i)} ${price:.0f}, cash {spend:.0f}, gain {gain:.0f}"

    def eco(self, r: Any) -> float:
        """The economy of ``r``'s position (``plan.economy``: cash and what the towers sell for, the income and the
        farms to the end round, counted from the ticks into its round)."""
        from bloonsim.decision_core import plan as P

        o = r.observe(ME, since_tick=int(r.tick))
        liq = float(o.me.cash or 0.0) + sum(float(t.sell_value or 0.0) for t in _towers(o))
        return P.economy(liq, float(o.me.income or 0.0), self.src.farm_rate(o), int(r.round), self.gd,
                         P.clock(r.state)[1])

    def invest(self, r: Any) -> None:
        """Play ``r`` to the end of its round by the fixed reinvestment rule. On every ``CHUNK`` tick, of the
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
            self.run(r, CHUNK, rnd + 1)
            if int(r.tick) == t:
                break

    def terms(self, r: Any) -> str:
        """The economy terms of ``r`` in words: the tick, cash, what the towers sell for, income, farm output."""
        o = r.observe(ME, since_tick=int(r.tick))
        return (f"t{int(r.tick)} r{int(r.round)} cash {float(o.me.cash or 0):.0f} sell "
                f"{sum(float(t.sell_value or 0) for t in _towers(o)):.0f} income {float(o.me.income or 0):.0f} "
                f"farms {self.src.farm_rate(o):.0f}")

    # ---- the test opponent ----
    def payouts(self, timer: float, ticks: int) -> int:
        """The income payouts in ``ticks`` ticks from a player whose income timer stands at ``timer`` seconds: the
        fires of the ``give_cash_timer`` in the window (``match.economy.process_income``)."""
        from bloonsim.constants import DT

        return int((float(timer) + int(ticks) * DT) // float(self.gd.rules.give_cash_timer))

    def peer(self, p: Any) -> None:
        """The peer in each valued round m (``peers``): the peer is ``p`` (the start of round K) playing round K by
        the prefix plan, then each later round by :meth:`invest`; per round its ticks and his eco sends in it
        (:meth:`stream` from its start for its length, paid by his income at its start times the income payouts in
        it). The saver (``saver``): cash, income and income timer at round K+2's start."""
        from bloonsim.decision_core import plan as P

        words, s = [], p.clone()
        for m in self.marks:
            t, cash, inc = int(p.tick), float(p.cash(ME)), float(p.income(ME))
            timer, start = float(p.state.players[ME].income_timer), t - P.clock(p.state)[1]
            q = p.clone()
            if m == self.k:
                p = self.go(p, m + 1, dict(steps=self.prefix))
            else:
                self.invest(p)
            ticks = int(p.tick) - t
            n = self.payouts(timer, ticks)
            eco = self.stream(q, ticks, inc * n, start)
            self.peers[m] = dict(ticks=ticks, eco=eco)
            words.append(f"r{m} cash {cash:.0f}, income {inc:.0f} x {n}, {ticks} ticks, "
                         f"{len(eco)} eco sends {eco[0][1].bloonset if eco else ''}")
        # the saver of the rush games: the peer from round K's start with no plan and no eco, his reaction holding
        # our eco stream (the peer's, sent at him) to round K+2's start
        s.state.players[HIM].cash = 1e9
        for m in self.marks[:-1]:
            s = self.go(s, m, {})
            self.send(s, self.peers[m]["eco"])
            s = self.go(s, m + 1, {})
        self.saver = dict(cash=float(s.cash(ME)), inc=float(s.income(ME)),
                          timer=float(s.state.players[ME].income_timer))
        print(f"peer: " + "; ".join(words) + f"; the saver at r{self.marks[-1]}: cash {self.saver['cash']:.0f}, "
              f"income {self.saver['inc']:.0f}", flush=True)

    @staticmethod
    def queue(q: Any, acts: Sequence[tuple[int, Any]], ticks: int, start: int, who: int = ME) -> list[tuple[int, Any]]:
        """The ticks into the round (from ``start``) at which player ``who``'s actions ``acts`` ((not before this
        tick into the round, action), in order) are taken on ``q``, up to ``ticks`` ticks into the round: each
        submitted every tick from its time until the engine takes it (a send: when the queue takes it); (tick,
        action)."""
        q = q.clone()
        out, acts = [], list(acts)
        while acts and not q.over and int(q.tick) - start < ticks:
            q.state.players[who].cash = 1e12
            if int(q.tick) - start >= acts[0][0]:
                seq = q.submit(who, acts[0][1], at_tick=int(q.tick)).seq
                q.step(1)
                if any(s == seq and ok for s, ok, _w in q.poll_results()):
                    out.append((int(q.tick) - 1 - start, acts.pop(0)[1]))
            else:
                q.step(acts[0][0] - (int(q.tick) - start))
        return out

    @classmethod
    def stream(cls, q: Any, ticks: int, money: float, start: int) -> list[tuple[int, Any]]:
        """His eco sends of the round ``q`` starts (:meth:`queue`): the unlocked send of the round's send menu with
        an income change above 0 and the shortest payback (cost over income change), as many as ``money`` pays,
        each from the tick the queue takes it, for ``ticks`` ticks."""
        from bloonsim.match.actions import SendBloons

        menu = [s for s in q.observe(ME, since_tick=int(q.tick)).send_menu or ()
                if s.unlocked and float(s.income_change) > 0.0 and float(s.cost) > 0.0]
        if not menu:
            return []
        so = min(menu, key=lambda s: float(s.cost) / float(s.income_change))
        return cls.queue(q, [(0, SendBloons(str(so.bloonset)))] * int(money // float(so.cost)), ticks, start)

    def send(self, r: Any, acts: Sequence[tuple[int, Any]]) -> None:
        """His actions ``acts`` submitted on ``r`` at their ticks into ``r``'s round (one in the past: now)."""
        from bloonsim.decision_core import plan as P

        start = int(r.tick) - P.clock(r.state)[1]
        for off, a in acts:
            r.submit(HIM, a, at_tick=max(int(r.tick), start + off))

    def rush(self, b: Any, budget: float) -> tuple[str, list]:
        """The rush on ``b`` (the plan's own board at the rush tick, its towers standing then): of the sets of
        ``react.rushes``' rows (each set, camo / regrow as the game sells it), as many as ``budget`` pays, the one
        whose stream, taken by the queue from now to the round's end (:meth:`queue`), takes most lives from the
        towers standing on ``b`` alone to the stream's end (ties: most sends taken), its Bloon Boost after: (words,
        every candidate in them: set, bought, taken, lives; the schedule, ticks into the round)."""
        from bloonsim.decision_core import plan as P
        from bloonsim.decision_core import react as R
        from bloonsim.match.sends import quote

        ticks = self.peers[self.k + 2]["ticks"]
        start = int(b.tick) - P.clock(b.state)[1]
        best, said = (-1, -1, "no send", []), []
        rows = {x[3][0]: [y for y in x[3] if type(y).__name__ != "SendBloons"]
                for x in R.rushes(b.state, HIM, self.gd, budget)}
        for a, boost in rows.items():
            q = quote(b.state, self.gd, HIM, a.bloonset, a.camo, a.regrow)
            n = int(budget // float(q.cost))
            sched = self.queue(b, [(0, x) for x in [a] * n + boost], ticks, start, HIM)
            g = b.clone()
            self.send(g, sched)
            lost = R.run(g.state, ME, self.gd, by=HIM, whole=True, ticks=ticks + R.RUSH_TICKS)[0]
            took = sum(type(x).__name__ == "SendBloons" for _o, x in sched)
            w = f"{n}x {a.bloonset}{' camo' * a.camo}{' regrow' * a.regrow} ${n * float(q.cost):.0f}"
            said.append(f"{w}: taken {took}, {lost} lives")
            best = max(best, (lost, took, w, sched), key=lambda x: x[:2])
        return f"{best[2]} (budget {budget:.0f}; candidates: {'; '.join(said)})", best[3]

    def value(self, plan: Plan) -> tuple[float, list[dict]]:
        """(the value of ``plan`` (module docstring), its three games' ends)."""
        from bloonsim.decision_core import plan as P

        kw, last = dict(steps=plan), self.k + 2
        r = self.start.clone()
        lives0 = int(r.lives(ME))
        starts, lives = [], []  # the tick each round started, our lives at its end
        for m in range(1, last):
            r = self.go(r, m, kw)
            starts.append(int(r.tick) - P.clock(r.state)[1])
            a, pm = int(r.lives(ME)), self.peers.get(m)
            if pm:
                self.send(r, pm["eco"])
            r = self.go(r, m + 1, kw, int(r.tick) - P.clock(r.state)[1] + pm["ticks"] - CHUNK if pm else 0)
            lives.append(int(r.lives(ME)))
        base = self.go(r, last, kw)
        pm, sv = self.peers[last], self.saver
        start = int(base.tick) - P.clock(base.state)[1]
        games, done = [], {}
        for name, at in (("stream", 0), ("rush", 0), ("rush late", pm["ticks"] // 2)):
            g = base.clone()
            if at:
                g = self.fwd(g, start + at - int(g.tick), **kw)
            said, sched = ("", pm["eco"]) if name == "stream" else \
                self.rush(g, sv["cash"] + sv["inc"] * self.payouts(sv["timer"], at))
            key = (at, tuple((o, repr(x)) for o, x in sched))  # a schedule is played once
            if key not in done:
                self.send(g, sched)
                g = self.go(g, last + 1, kw, start + pm["ticks"] - CHUNK)
                ends = [*starts, start, int(g.tick) - P.clock(g.state)[1]]
                while not g.over and (g.sent_alive(ME) or g.queue_len(ME) or g.inflight_sends(HIM)):
                    g = self.fwd(g, CHUNK, **kw)
                done[key] = {**self.end(g, name, said, lives0, plan), "lives": [*lives, int(g.lives(ME))],
                             "rounds": [y - x for x, y in zip(ends, ends[1:])]}
            games.append({**done[key], "name": name, "rush": said})
        if any(x["dead"] for x in games):
            return P.score(0.0, 0, lives0, min(x["tick"] for x in games)), games
        return P.score(sum(x["eco"] for x in games) / 3, min(x["scored"] for x in games), lives0), games

    def end(self, g: Any, name: str, said: str, lives0: int, plan: Plan) -> dict:
        """A value game's end: lives lost, the lives left, what we bought, his sends the queue took, the economy
        (:meth:`eco` and :meth:`credit`) and its terms."""
        left = int(g.lives(ME))
        bought = [f"t{int(x.tick)} {type(x.action).__name__[:-5]} "
                  + str(getattr(x.action, "tower", None) or getattr(x.action, "tower_id", ""))
                  + (f" ${float(x.info['cost']):.0f}" if "cost" in (x.info or {}) else "")
                  for x in g.state.action_results if int(x.player) == ME and x.accepted
                  and type(x.action).__name__ in ("PlaceTower", "UpgradeTower", "SellTower")]
        his = Counter(str(x.action.bloonset) for x in g.state.action_results if int(x.player) == HIM
                      and x.accepted and type(x.action).__name__ == "SendBloons")
        dead = bool(g.over) or left <= 0
        got, words = (0.0, "dead") if dead else self.credit(g, plan)
        return dict(name=name, rush=said, lost=lives0 - left, dead=dead, tick=int(g.tick), scored=left,
                    eco=0.0 if dead else round(self.eco(g) + got, 1), terms=f"{self.terms(g)}; {words}",
                    bought=bought, his=dict(his))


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


def eco_item(g: Game, eco: tuple, j: int) -> tuple:
    """``eco`` with an eco item of ``ECO_STEP`` more income than the items before place ``j`` at ``j`` (merged into
    a free eco item right before it: the summed target)."""
    merge = j > g.frozen[0] and eco[j - 1].kind == "eco"
    base = max((float(s.income) for s in eco[:j] if s.kind == "eco"), default=g.income0)
    return (*eco[:j - merge], Step("eco", what=g.eco_set, income=base + ECO_STEP), *eco[j:])


def candidates(g: Game) -> list[Plan]:
    """The enumerated plans (module docstring): after the fixed items, every economy of ``N_MOVES`` moves F (the
    next farm at its first free spot), T (the next path-0 tier of the first farm of the list that has one), E (an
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
                nxt = None if g.eco_set is None else eco_item(g, eco, len(eco))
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
    es += [eco_item(g, eco, j) for j in range(ne, len(eco) + 1)] if g.eco_set is not None else []
    rounds = (None, g.k + 1, g.k + 2)
    for typ in src.place_types:
        p = None if typ in src.eco else free(g, plan, typ)
        for rnd in rounds if p is not None else ():
            ds += into(dfc, nd, Step("buy", typ, p, round=rnd))
    for s in ups(dfc, rounds):
        ds += into(dfc, nd, s)
    return [Plan(e, dfc) for e in es] + [Plan(eco, d) for d in ds]


def words(plan: Plan) -> str:
    from bloonsim.decision_core import plan as P

    def one(s: Any) -> str:
        n = P.NAMES.get(str(s.tower or s.what), str(s.tower or s.what))
        r = f" by r{s.round}" if s.round else ""
        if s.kind == "eco":
            return f"eco {n} to {s.income:.0f}"
        if s.kind == "buy":
            return f"{n} at {s.spot[0]:.0f},{s.spot[1]:.0f}{r}"
        return f"{n} p{s.path}t{s.tier}{r}"

    return "[" + ", ".join(map(one, plan.economy)) + "] [" + ", ".join(map(one, plan.defence)) + "]"


def search(g: Game, pool: Any) -> tuple[Plan, dict]:
    """The best plan and every plan's (value, games, seconds, forks)."""
    vals: dict[Plan, tuple] = {}
    t0 = time.perf_counter()
    nd = g.frozen[1]
    opening = lambda p: tuple((s.tower, s.round) for s in p.defence[nd:])  # noqa: E731 - an enumerated plan's

    def value(plans: list[Plan]) -> None:
        new = [p for p in dict.fromkeys(plans) if p not in vals]
        for p, v in zip(new, pool.map(_value, new, chunksize=1)):
            vals[p] = v
            print(f"{v[0]:.0f} {words(p)}: " + "; ".join(f"{x['name']} {x['lost']} lost {x['eco']:.0f}"
                                                         for x in v[1]) + f" ({v[2]} s, {v[3]} forks)", flush=True)

    def spot_pass(p: Plan) -> Plan:
        """Each free defence tower of ``p`` in turn at each of its first ``N_SPOTS`` spots, the best kept; the
        winning spot becomes its type's first spot (``g.pref``)."""
        for i in [i for i in range(nd, len(p.defence)) if p.defence[i].kind == "buy"]:
            s = p.defence[i]  # moves keep the items' places: the tower of place i, where it stands now
            tries = [(c, move(p, (s.tower, s.spot), c)) for c in spots(g, p, s.tower, (s.tower, s.spot))[:N_SPOTS]]
            value([q for _c, q in tries])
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

    first = [*candidates(g), g.prev]
    value(first)
    ranked = sorted(dict.fromkeys(first), key=lambda c: -vals[c][0])
    print(f"enumerated: {len(ranked)} plans valued, best {vals[ranked[0]][0]:.0f}, {time.perf_counter() - t0:.0f} s",
          flush=True)
    n0 = len(vals)
    spot_pass(ranked[0])
    again = [relocate(p) for p in ranked[:N_TOP]]
    value(again)
    ranked = sorted(vals, key=lambda c: -vals[c][0])
    print(f"spot pass and the top {N_TOP} again: {len(vals) - n0} plans valued, best {vals[ranked[0]][0]:.0f}, "
          f"{time.perf_counter() - t0:.0f} s; first spots {g.pref}", flush=True)
    beam = ranked[:WIDTH] + [c for c in {opening(c): c for c in reversed(ranked)}.values() if c not in ranked[:WIDTH]]
    while beam:
        kids = list(dict.fromkeys(c for p in beam if len(p.all) < MAX_ITEMS for c in children(g, p) if c not in vals))
        if not kids:
            break
        top = max(v[0] for v in vals.values())
        value(kids)
        best = max(vals[c][0] for c in kids)
        print(f"layer: {len(kids)} plans valued, best {best:.0f}, {time.perf_counter() - t0:.0f} s", flush=True)
        if best <= top:
            break
        ranked = sorted(kids, key=lambda c: -vals[c][0])
        # besides the best WIDTH, the best of each defence timing (the round of the first defence item with one)
        timing = lambda p: next((s.round for s in p.defence if s.round), None)  # noqa: E731
        beam = ranked[:WIDTH] + [c for c in {timing(c): c for c in reversed(ranked)}.values() if c not in ranked[:WIDTH]]
    n0 = len(vals)
    win = spot_pass(max(vals, key=lambda p: vals[p][0]))
    print(f"spot pass on the best: {len(vals) - n0} plans valued, {time.perf_counter() - t0:.0f} s", flush=True)
    return win, vals


def pool(g: Game) -> Any:
    """``WORKERS`` daemon processes, each with ``g``'s game (``multiprocessing.Pool``: a worker exits when the task
    pipe closes, so a stopped parent leaves none)."""
    import multiprocessing

    return multiprocessing.get_context("spawn").Pool(WORKERS, _init, (g.map, g.side, g.k, g.prefix))


def plan_dict(plan: Plan) -> dict[str, list[dict]]:
    return {"economy": [s.to_dict() for s in plan.economy], "defence": [s.to_dict() for s in plan.defence]}


def plan_of(d: dict) -> Plan:
    from bloonsim.decision_core.plan import step_from

    return Plan(*(tuple(map(step_from, d[k])) for k in ("economy", "defence")))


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
    a = ap.parse_args(list(argv) if argv is not None else None)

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
    with pool(g) as ex:
        best, vals = search(g, ex)
    out = _dir(a.version, a.k) / f"{safe(g.map)}_{safe(g.side)}.json"
    by_side = {g.side: plan_dict(best)}
    if mirrored(g.map):
        for sd in SIDES:
            if sd != g.side:
                p, moves = other_side(g.map, g.side, sd, best)
                by_side[sd] = plan_dict(show_moves(g.map, sd, p, moves))
    v = vals[best]
    res = {"schema": SCHEMA, "map": g.map, "side": g.side, "k": a.k, "towers": list(g.towers), "val": round(v[0], 1),
           "games": v[1], "prev": round(vals[g.prev][0], 1),
           "fixed": list(g.frozen), "nodes": len(vals), "width": WIDTH, "steps": by_side,
           # the best plan with a defence item standing by round 1 or 2 (a tower before the farm)
           "early": next(({"val": round(vals[p][0], 1), "plan": words(p), "games": vals[p][1]}
                          for p in sorted(vals, key=lambda p: -vals[p][0])
                          if any(s.round in (1, 2) for s in p.defence)), None),
           "spots": g.src.spot_table(), "notes": list(g.src.notes), "wall_s": round(time.perf_counter() - t0, 1),
           **code()}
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
