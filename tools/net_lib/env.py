"""What the network sees (:meth:`Env.obs`) and does (:meth:`Env.moves`, :meth:`Env.mask`, :meth:`Env.act`), and the
player that plays it (:class:`NetPlayer`).

One :class:`Env` per player and game (it keeps his cash of the last seconds and the all-in under way). It reads a
``MatchState``: the simulator's (``Rollout.state``) or the live importer's (``live.importer.Importer.ms``).

**Observation** (float32, about 0..1; ``Env.layout`` names the index ranges): round / :data:`ROUND_CAP` (at most
1.5); seconds into it / 60;
our cash, income, lives, his cash as it was :data:`HIS_CASH_LAG` ticks ago, his income, lives (cash and income
``log1p(x) / 10``, lives / 150); for each tower type a loadout can hold (``gd.player_towers``), for us then for him:
count / 10, path-1 tiers / 20, path-2 tiers / 20, ``log1p(total cost) / 12``; the RBE of the live bloons on each of
:data:`STRETCHES` equal stretches of our track (by distance / route length, ``log1p(rbe) / 10``); camo, lead,
regrow, MOAB-class among them; room in our send queue (``plan._room`` / queue size); each of our powers ready
(``BOT_POWERS``); the all-in under way; track length / 4000; for each of our tower types (``BOT_TOWERS``) the share
of the track within its range from the spot its placement would take now.

**Moves** (:meth:`Env.moves`, fixed by the game data): wait; place each ``BOT_TOWERS`` type at its next spot
(:meth:`Env.spot`: the map plan's next spot of its type, else ``league.script.place_action``'s); one tier on path 0 / 1 of the strongest and of the weakest (most /
least total cost) of each type; sell the cheapest farm (``react._farm_sales``' first); send each set of the menu
(plain); all-in plain / camo / regrow (``league.script.all_in``: the whole cash, continued at every decision until the
budget pays no set); each ``BOT_POWERS`` power (a track power at ``opponent.instant.track_point``). A move the engine
would refuse now (cash, tier, cooldown, no spot, set not on sale, queue full, an all-in under way; a power while
another of ours is on its way, under a ruleset with a global power cooldown) is masked.

**NetPlayer**: the ``Player`` protocol (``bind_match``, ``reset``, ``act``) for ``league.game.make_player``'s spec
``{"kind": "net", "name", "weights": path | null}``: a decision every :data:`DECIDE_TICKS` picks moves one after
another, each counted as on its way (:meth:`Env.note`: cash, queue room, powers, spot) before the next pick, until
it picks "wait" or :data:`MAX_PICKS` moves; its orders land one after another (:meth:`NetPlayer.decide`:
:data:`LAG_TICKS`, :data:`STEP_TICKS`; ``random.Random(seed)``); one banana click at most a decision, a fifth of them
lost (:func:`banana`). Every placement is legal and outside the HUD (``league.script.place_action`` ends in
``placement.nearest_legal``; a track power's point under the HUD is masked). :attr:`Env.sig` is the signature
weights, data, gate folders and self-play state carry, the freeze's hash in it (``net_lib.freeze``).
``weights`` null: a randomly initialised network is run and the move is drawn uniformly from the unmasked ones;
else the network's most probable unmasked move is played, or with ``"sample": true`` a move drawn from its
probabilities, each pick kept as a step (``stats()["steps"]``: observation, mask, move, its log-probability, the
decision's number, our and his lives then, capped at :data:`LIVES_CAP`; ``net_lib.ppo``'s episodes).
"""

from __future__ import annotations

import json
import math
import random
import time
from typing import Any

import numpy as np

from bloonsim.league.game import BOT_POWERS, BOT_TOWERS

#: the env's version in the signature (:attr:`Env.sig`): bumped when what the network sees or does, or when its
#: moves land, changes
ENV_VERSION = 2
#: a decision every this many ticks
DECIDE_TICKS = 60
#: a decision's first order lands this many ticks after it: (share, low, high), uniform in the row (live:
#: frame-to-effect p50 about 1.0 s, p90 2-3 s, rare 4-9 s)
LAG_TICKS = ((0.6, 40, 70), (0.3, 70, 150), (0.1, 150, 300))
#: each further order lands this many ticks after the one before it (uniform, inclusive; live about 0.85 s): orders
#: are enacted one after another, a new decision's behind those still on their way
STEP_TICKS = (45, 60)
#: self-play and net-against-net games end at the start of the round after this one (a draw there); the round input
#: is round / ROUND_CAP, at most 1.5
ROUND_CAP = 45
#: bananas: one click a decision at most; a click is lost (never made, that pickup never clicked) with this chance
BANANA_LOST = 0.2
#: his cash is seen this many ticks late
HIS_CASH_LAG = 120
#: a decision picks moves until it picks "wait" or this many
MAX_PICKS = 6
STRETCHES = 8
ALL_IN = ("plain", "camo", "regrow")
#: lives are seen up to this many (the passive opponent has 100,000 more)
LIVES_CAP = 150
#: the observation's lives columns (ours, his)
LIVES = (4, 7)


def _lg(x: float, d: float = 10.0) -> float:
    return math.log1p(max(0.0, float(x))) / d


class Env:
    """One player's observation, moves, mask and actions (module docstring)."""

    def __init__(self, gd: Any) -> None:
        from bloonsim.decision_core.danger import bloon_rbe

        self.gd = gd
        self.types = tuple(gd.player_towers)
        self.tidx = {t: i for i, t in enumerate(self.types)}
        self.sends = tuple(s.name for s in gd.sends)
        rm = [bloon_rbe(n) for n in gd.bloon_order]
        self.rbe = np.array([r for r, _m in rm], dtype=np.float64)
        self.moab = np.array([m for _r, m in rm], dtype=bool)
        self.lead = np.array([str(n).lower().startswith("lead") for n in gd.bloon_order], dtype=bool)
        self.moves = self._moves()
        self.index = {m: i for i, m in enumerate(self.moves)}
        n_t = len(self.types)
        parts = [("round, seconds", 2), ("our cash, income, lives; his cash (late), income, lives", 6),
                 ("our towers by type: count, tiers 1, tiers 2, cost", 4 * n_t),
                 ("his towers by type: count, tiers 1, tiers 2, cost", 4 * n_t),
                 (f"RBE on {STRETCHES} stretches of our track", STRETCHES), ("camo, lead, regrow, MOAB-class", 4),
                 ("queue room", 1), ("powers ready " + ", ".join(BOT_POWERS), len(BOT_POWERS)), ("all-in under way", 1),
                 ("track length", 1), ("coverage of the next spot " + ", ".join(BOT_TOWERS), len(BOT_TOWERS))]
        self.layout, k = [], 0
        for name, n in parts:
            self.layout.append((k, k + n, name))
            k += n
        self.n_obs = k
        self.i_room = next(a for a, _b, name in self.layout if name == "queue room")
        #: what weights, data shards, gate folders and self-play state are made for (checked on every load); with
        #: the freeze they were made under (``net_lib.freeze.tag``)
        from net_lib.freeze import tag

        self.sig = json.dumps({"env": ENV_VERSION, "moves": [self.name(j) for j in range(len(self.moves))],
                               "layout": [name for _a, _b, name in self.layout], "towers": list(BOT_TOWERS),
                               "powers": list(BOT_POWERS), "freeze": tag()}, sort_keys=True)
        #: None: the bloons are read from the state; else ``bloons(me)`` gives our alive bloons' (type_idx, route,
        #: distance, camo, regrow) (``net_lib.play``: ``Rollout.alive_bloons`` beside a state exported without them)
        self.bloons: Any = None
        self._maps: dict[tuple, tuple] = {}  # (map, side) -> (track length, sample points, route lengths)
        self._cov: dict[tuple, float] = {}
        self.reset()

    def reset(self) -> None:
        self.hist: list[tuple[int, float]] = []  # (tick, his cash) at each obs
        self.rush: dict[str, Any] | None = None
        self.flight: list[tuple[int, float, Any]] = []  # (landing tick, cost, action) of :meth:`note`
        self._base: tuple | None = None  # ((id(state), tick), the state's part of :meth:`obs`)
        self._mbase: tuple | None = None  # ((id(state), tick), the state's part of :meth:`mask`)
        self._prices: dict[tuple, float | None] = {}  # :meth:`_price`
        self._spot: dict[tuple, Any] = {}  # (type, our board) -> PlaceTower | None
        self._board: tuple = (None, ())  # ((id(state), tick, me), our board in :meth:`spot`'s key)
        self._ready: tuple = (None, {})  # ((id(state), tick, me), {power: power_refused_now is None})
        self._q: dict[tuple, dict] = {}  # (our round) -> {(set, camo, regrow) / send or all-in move: cost | None}
        self.t = {"obs": 0.0, "mask": 0.0, "act": 0.0}

    # ---- moves ----
    def _moves(self) -> tuple[tuple, ...]:
        out: list[tuple] = [("wait",)]
        out += [("place", t) for t in BOT_TOWERS]
        out += [("up", t, w, p) for t in BOT_TOWERS for w in ("strong", "weak") for p in (0, 1)]
        out += [("sell_farm",)]
        out += [("send", s) for s in self.sends]
        out += [("all_in", k) for k in ALL_IN]
        out += [("power", p) for p in BOT_POWERS]
        return tuple(out)

    # ---- the map ----
    def _map(self, st: Any, me: int) -> tuple:
        from bloonsim.engine import paths

        sd = st.sides[me]
        key = (str(sd.map_name), str(sd.map_side))
        if key not in self._maps:
            routes = paths.side_routes(self.gd, sd.map_name, sd.map_side, st.config.unknowns.link_flag_underground_bit)
            lens = {int(k): float(r.length) for k, r in routes.items()}
            pts = []
            for r in routes.values():
                x, y = r.positions_at(np.arange(0.0, float(r.length), 8.0, dtype=np.float32))
                pts.append(np.stack([x, y], axis=1))
            rl = np.zeros(max(lens, default=0) + 1)
            for k, v in lens.items():
                rl[k] = v
            self._maps[key] = (max(lens.values(), default=0.0), np.concatenate(pts) if pts else np.zeros((0, 2)), rl)
        return self._maps[key]

    def coverage(self, st: Any, me: int, a: Any) -> float:
        """The share of our track's sample points within range of the placement ``a`` (0: none)."""
        from bloonsim.maps_ai.placement import _tower_range

        if a is None:
            return 0.0
        sd = st.sides[me]
        key = (str(sd.map_name), str(sd.map_side), a.tower, round(float(a.x)), round(float(a.y)))
        if key not in self._cov:
            pts = self._map(st, me)[1]
            r = float(_tower_range(self.gd, a.tower) or 0.0)
            d2 = ((pts - np.array([float(a.x), float(a.y)])) ** 2).sum(axis=1)
            self._cov[key] = float((d2 <= r * r).mean()) if len(pts) else 0.0
        return self._cov[key]

    def spot(self, st: Any, me: int, t: str) -> Any:
        """The ``PlaceTower`` of a new ``t`` now (None: no legal spot), kept while our board's towers stay the same:
        with n of ``t`` standing, the map plan's (n+1)-th spot of ``t`` (where today's bot places it), past the
        plan's spots ``league.script.place_action``'s."""
        from bloonsim.league.script import place_action

        sd = st.sides[me]
        tk = (id(st), int(st.tick), int(me))
        if self._board[0] != tk:
            self._board = (tk, tuple((i, x.type_name, round(float(x.x)), round(float(x.y)))
                                     for i, x in sorted(sd.towers.items())))
        key = (str(sd.map_name), str(sd.map_side), t, self._board[1])
        if key not in self._spot:
            from bloonsim.decision_core import plan as P

            spots = [s.spot for s in P.load(str(sd.map_name), str(sd.map_side)).all if s.kind == "buy" and s.tower == t]
            n = sum(x.type_name == t for x in sd.towers.values())
            try:
                self._spot[key] = place_action(st, self.gd, me, t, spots[n] if n < len(spots) else None)
            except ValueError:  # a map side with no measured spots
                self._spot[key] = None
        return self._spot[key]

    # ---- the observation ----
    def obs(self, st: Any, me: int) -> np.ndarray:
        """The observation of ``st`` with our actions on their way (:meth:`note`) counted as done: their cost off
        the cash, their towers and tiers in our tower numbers, their sends off the queue room, their powers not
        ready. The state's part is computed once per tick."""
        from bloonsim.constants import SEND_QUEUE_SIZE

        t0 = time.perf_counter()
        if self._base is None or self._base[0] != (id(st), int(st.tick)):
            self._base = ((id(st), int(st.tick)), self._obs(st, me))
        x = self._base[1].copy()
        if self.flight:
            free, room, used = self._free(st, me)
            x[2] = _lg(free)
            x[self.i_room] = room / float(SEND_QUEUE_SIZE)
            for i, p in enumerate(BOT_POWERS):
                if p in used:
                    x[self.i_room + 1 + i] = 0.0
            tw = st.sides[me].towers
            for _t, c, a in self.flight:
                k = type(a).__name__
                t = a.tower if k == "PlaceTower" else getattr(tw.get(int(getattr(a, "tower_id", -1))), "type_name", None)
                j = self.tidx.get(t)
                if j is None or k not in ("PlaceTower", "UpgradeTower"):
                    continue
                b = 8 + 4 * j
                if k == "PlaceTower":
                    x[b] += 0.1
                else:
                    x[b + 1 + int(a.path)] += 0.05
                cost = math.expm1(float(x[b + 3]) * 12.0) + c
                x[b + 3] = math.log1p(max(0.0, cost)) / 12.0
        self.t["obs"] += time.perf_counter() - t0
        return x

    def ready(self, st: Any, me: int, p: str) -> bool:
        """``lab.answers.power_refused_now`` of power ``p`` is None (kept for the state's tick)."""
        from bloonsim.lab.answers import power_refused_now

        tk = (id(st), int(st.tick), int(me))
        if self._ready[0] != tk:
            self._ready = (tk, {})
        d = self._ready[1]
        if p not in d:
            d[p] = power_refused_now(st, self.gd, me, p) is None
        return d[p]

    def _obs(self, st: Any, me: int) -> np.ndarray:
        from bloonsim.decision_core import plan as P
        from bloonsim.constants import SEND_QUEUE_SIZE

        x = np.zeros(self.n_obs, dtype=np.float32)
        tick, he = int(st.tick), 1 - int(me)
        rnd, dt = P.clock(st)
        pm, ph = st.players[me], st.players[he]
        self.hist = [h for h in self.hist if h[0] > tick - 4 * HIS_CASH_LAG] + [(tick, float(ph.cash))]
        late = next((c for t, c in reversed(self.hist) if t <= tick - HIS_CASH_LAG), self.hist[0][1])
        x[0], x[1] = min(1.5, rnd / ROUND_CAP), min(2.0, dt / 3600.0)
        x[2:8] = (_lg(pm.cash), _lg(pm.income), min(int(pm.lives), LIVES_CAP) / 150.0, _lg(late), _lg(ph.income),
                  min(int(ph.lives), LIVES_CAP) / 150.0)
        n_t, k = len(self.types), 8
        for p in (me, he):
            rows = [[0.0, 0.0, 0.0, 0.0] for _ in range(n_t)]
            for tw in st.sides[p].towers.values():
                j = self.tidx.get(tw.type_name)
                if j is None or getattr(tw, "kind", "tower") != "tower":
                    continue
                seq, r = tuple(tw.upgrade_seq), rows[j]
                r[0] += 1.0
                r[1] += seq.count(0)
                r[2] += seq.count(1)
                r[3] += float(tw.total_spent)
            v = np.array(rows)
            v[:, 0] /= 10.0
            v[:, 1:3] /= 20.0
            v[:, 3] = np.log1p(v[:, 3]) / 12.0
            x[k:k + 4 * n_t] = v.ravel()
            k += 4 * n_t
        length, _pts, rl = self._map(st, me)
        if self.bloons is None:
            b = st.sides[me].bloons
            n = int(b.n)
            al = b.alive[:n]
            ti, route, dist, camo, regrow = (getattr(b, c)[:n][al] for c in
                                             ("type_idx", "route", "distance", "camo", "regrow"))
        else:
            ti, route, dist, camo, regrow = self.bloons(me)
        if len(ti):
            ln = rl[np.clip(route, 0, len(rl) - 1)]
            fr = np.where(ln > 0, dist / np.maximum(ln, 1e-9), 0.0)
            bins = np.clip((fr * STRETCHES).astype(np.int64), 0, STRETCHES - 1)
            x[k:k + STRETCHES] = np.log1p(np.bincount(bins, self.rbe[ti], STRETCHES)) / 10.0
            x[k + STRETCHES:k + STRETCHES + 4] = (camo.any(), self.lead[ti].any(), regrow.any(), self.moab[ti].any())
        k += STRETCHES + 4
        x[k] = P._room(st, me) / float(SEND_QUEUE_SIZE)
        k += 1
        for p in BOT_POWERS:
            x[k] = self.ready(st, me, p)
            k += 1
        x[k], x[k + 1] = self.rush is not None, length / 4000.0
        k += 2
        for t in BOT_TOWERS:
            x[k] = self.coverage(st, me, self.spot(st, me, t))
            k += 1
        return x

    # ---- the mask ----
    def _quotes(self, st: Any, me: int) -> dict:
        """{(set, camo, regrow): its price, None when not on sale} for our round (prices do not depend on it); each
        send and all-in move: the price of its set, of the cheapest set of its modifiers."""
        from bloonsim.match.sends import quote

        key = int(st.sides[me].round.round)
        if key not in self._q:
            out = {}
            for s in self.sends:
                for c, g in ((False, False), (True, False), (False, True)):
                    q = quote(st, self.gd, me, s, c, g)
                    out[(s, c, g)] = float(q.cost) if q.unlocked and q.modifiers_allowed and float(q.cost) > 0 else None
                out[("send", s)] = out[(s, False, False)]
            for k in ALL_IN:
                f = (k == "camo", k == "regrow")
                out[("all_in", k)] = min((v for (s, *g), v in out.items() if len(g) == 2 and tuple(g) == f
                                          and v is not None), default=None)
            self._q = {key: out}
        return self._q[key]

    def _tower(self, st: Any, me: int, t: str, which: str) -> Any:
        tw = sorted(((float(x.total_spent), i) for i, x in st.sides[me].towers.items()
                     if x.type_name == t and getattr(x, "kind", "tower") == "tower"))
        if not tw:
            return None
        return tw[-1][1] if which == "strong" else tw[0][1]

    def mask(self, st: Any, me: int) -> np.ndarray:
        """Per move: True when the engine would take it now (module docstring), with the cash, queue room and powers
        our actions on their way leave."""
        from bloonsim.decision_core import react as R
        from bloonsim.lab.answers import price_actions
        from bloonsim.match.actions import UpgradeTower

        t0 = time.perf_counter()
        if self._mbase is None or self._mbase[0] != (id(st), int(st.tick)):
            # per move, what the state alone says: its price (None: impossible) and the action it would issue (an
            # upgrade: the tower's id)
            q, base = self._quotes(st, me), []
            farms = R._farm_sales(st, me, self.gd)
            for mv in self.moves:
                k, c, a = mv[0], 0.0, None
                if k == "place":
                    a = self.spot(st, me, mv[1])
                    c = None if a is None else self._price(st, me, (a.tower, a.x, a.y), a)
                elif k == "up":
                    a = tid = self._tower(st, me, mv[1], mv[2])
                    tw = st.sides[me].towers.get(tid)
                    c = None if tid is None else self._price(st, me, (tid, tuple(tw.upgrade_seq), mv[3]),
                                                             UpgradeTower(tid, mv[3]))
                elif k == "sell_farm":
                    c, a = (0.0, tuple(f[0] for f in farms)) if farms else (None, None)
                elif k in ("send", "all_in"):
                    c = q[mv]
                elif k == "power":
                    ok = self.ready(st, me, mv[1]) and self._power(st, me, mv[1]) is not None
                    c = 0.0 if ok else None
                base.append((c, a))
            self._mbase = ((id(st), int(st.tick)), base)
        cash, room, used = self._free(st, me)
        # a power on its way sets the game's global power lock where it lands (match.powers: PowerGlobalCooldown,
        # 0 in Boosts Only): every other power is refused while it runs; the state's lock is power_refused_now's
        lock = bool(used) and float(self.gd.rules.power_global_cooldown) > 0.0
        fl = [a for _t, _c, a in self.flight]
        sold = {int(a.tower_id) for a in fl if type(a).__name__ == "SellTower"}
        m = np.zeros(len(self.moves), dtype=bool)
        for i, (mv, (c, a)) in enumerate(zip(self.moves, self._mbase[1])):
            k = mv[0]
            if k == "wait":
                m[i] = True
                continue
            ok = c is not None and c <= cash
            if k == "place":  # not where a placement of ours is on its way
                ok = ok and not any(type(b).__name__ == "PlaceTower" and b == a for b in fl)
            elif k == "up":  # not a tower whose sale is on its way; after its upgrades on their way: the next tier
                tid = a
                ok = ok and tid not in sold
                prev = [b for b in fl if type(b).__name__ == "UpgradeTower" and int(b.tower_id) == tid]
                if ok and prev:
                    p0, p1 = (price_actions(st, me, self.gd, prev + x) for x in ([], [UpgradeTower(tid, mv[3])]))
                    ok = p0 is not None and p1 is not None and p1 - p0 <= cash
            elif k == "sell_farm":  # a farm not already being sold
                ok = ok and self._farm(a) is not None
            elif k in ("send", "all_in"):
                ok = ok and room > 0 and (k == "send" or self.rush is None)
            elif k == "power":
                ok = ok and mv[1] not in used and not lock
            m[i] = ok
        self.t["mask"] += time.perf_counter() - t0
        return m

    def _price(self, st: Any, me: int, key: tuple, a: Any) -> float | None:
        """``lab.answers.price_actions`` of ``a``, kept per game by ``key`` (a placement's type and spot; a tower's
        id, its tiers and the path)."""
        from bloonsim.lab.answers import price_actions

        if key not in self._prices:
            self._prices[key] = price_actions(st, me, self.gd, (a,))
        return self._prices[key]

    def _farm(self, ids: Any) -> int | None:
        """The first of the farm ids ``ids`` (cheapest first) no sale of ours on its way is for."""
        sold = {int(a.tower_id) for _t, _c, a in self.flight if type(a).__name__ == "SellTower"}
        return next((i for i in ids or () if i not in sold), None)

    def _free(self, st: Any, me: int) -> tuple[float, int, set]:
        """(the cash, the queue room, the powers) our actions still on their way (:meth:`note`) leave."""
        from bloonsim.decision_core import plan as P

        self.flight = [x for x in self.flight if x[0] >= int(st.tick)]
        return (float(st.players[me].cash) - sum(c for _t, c, _a in self.flight),
                P._room(st, me) - sum(type(a).__name__ == "SendBloons" for _t, _c, a in self.flight),
                {a.power for _t, _c, a in self.flight if type(a).__name__ == "ActivatePower"})

    def note(self, st: Any, me: int, land: int, acts: Any) -> None:
        """Our actions ``acts`` land at tick ``land``: until then their cost, queue room and power count as used."""
        from bloonsim.decision_core import plan as P

        from bloonsim.decision_core import react as R

        for a in acts:
            k = type(a).__name__
            c = P.cost([a], st, me, self.gd) if k in ("PlaceTower", "UpgradeTower", "SendBloons") else 0.0
            if k == "SellTower":  # a farm's sale pays: its value counts as cash already
                c = -next((v for i, v, _w in R._farm_sales(st, me, self.gd) if i == int(a.tower_id)), 0.0)
            self.flight.append((int(land), c if c < math.inf else 0.0, a))

    def _power(self, st: Any, me: int, name: str) -> Any:
        from bloonsim.match.actions import ActivatePower
        from bloonsim.opponent.instant import track_point

        pd = self.gd.powers.get(name)
        if pd is None:
            return None
        if pd.placement_mode != "Tower":
            return ActivatePower(name)
        from bloonsim.maps_ai.placement import under_hud

        sd = st.sides[me]
        xy = track_point(self.gd, sd.map_name, sd.map_side, name)
        if xy is None or under_hud(sd.map_side, float(xy[0]), float(xy[1])):
            return None
        return ActivatePower(name, float(xy[0]), float(xy[1]))

    def move_of(self, st: Any, me: int, a: Any) -> int | str | None:
        """The move (its index in :attr:`moves`) an engine action ``a`` decided on ``st`` is, by kind and tower type;
        ``unmapped <why>`` when none is; None for a banana click. A camo / regrow send is the all-in of that
        modifier (the only moves that send one)."""
        from bloonsim.decision_core import react as R

        k = type(a).__name__
        mv: tuple | None = None
        if k in ("CollectAt", "HoverCollect"):
            return None
        if k == "PlaceTower":
            mv = ("place", a.tower)
        elif k == "UpgradeTower":
            tw = st.sides[me].towers.get(int(a.tower_id))
            t = None if tw is None else tw.type_name
            w = next((w for w in ("strong", "weak") if t is not None and self._tower(st, me, t, w) == int(a.tower_id)),
                     None)
            mv = ("up", t, w, int(a.path)) if w else None
            k += " of a tower neither strongest nor weakest of its type" if tw is not None else " of no standing tower"
        elif k == "SellTower":
            i = self._farm([f[0] for f in R._farm_sales(st, me, self.gd)])
            mv = ("sell_farm",) if i == int(a.tower_id) else None
            k += " (not the cheapest farm not being sold)"
        elif k == "SendBloons":
            mv = ("all_in", "camo") if a.camo else ("all_in", "regrow") if a.regrow else ("send", a.bloonset)
        elif k == "ActivatePower":
            mv = ("power", a.power)
        if mv is None or mv not in self.index:
            return f"unmapped {k}" + ("" if mv is None else f" {mv}")
        return self.index[mv]

    def name(self, j: int) -> str:
        """Move ``j``'s name: its parts joined by ``_``."""
        return "_".join(str(v) for v in self.moves[int(j)])

    # ---- the actions ----
    def act(self, st: Any, me: int, move: int) -> list[Any]:
        """The engine actions of move ``move`` (an index of :attr:`moves`) now, after the sends of an all-in under
        way."""
        from bloonsim.decision_core import plan as P
        from bloonsim.decision_core import react as R
        from bloonsim.league.script import all_in, rush_sends
        from bloonsim.match.actions import SellTower, SendBloons, UpgradeTower

        t0 = time.perf_counter()
        mv, out = self.moves[int(move)], []
        k = mv[0]
        free, room, _used = self._free(st, me)
        if k == "place":
            a = self.spot(st, me, mv[1])
            out = [a] if a is not None else []
        elif k == "up":
            tid = self._tower(st, me, mv[1], mv[2])
            out = [] if tid is None else [UpgradeTower(tid, mv[3])]
        elif k == "sell_farm":
            i = self._farm([f[0] for f in R._farm_sales(st, me, self.gd)])
            out = [] if i is None else [SellTower(i)]
        elif k == "send":
            out = [SendBloons(mv[1])]
        elif k == "all_in":
            self.rush = all_in(st, self.gd, me, max(0.0, free), mv[1] == "camo", mv[1] == "regrow")
        elif k == "power":
            a = self._power(st, me, mv[1])
            out = [a] if a is not None else []
        if self.rush is not None:  # the all-in's sends first, from the cash the move leaves
            cost = lambda a: P.cost([a], st, me, self.gd)  # noqa: E731
            cash = free - sum(cost(a) for a in out if type(a).__name__ in ("PlaceTower", "UpgradeTower", "SendBloons"))
            sends, _c, _r = rush_sends(self.rush, cost, cash, room - int(k == "send"))
            out = sends + out
            if all(cost(a) > self.rush["left"] for a in self.rush["order"]):
                self.rush = None
        self.t["act"] += time.perf_counter() - t0
        return out


def banana(st: Any, me: int, lost: set, rng: random.Random) -> list[Any]:
    """One decision's banana click: at our first pickup not lost yet; with the chance :data:`BANANA_LOST` that
    pickup is lost instead (kept in ``lost``, never clicked; a click at a neighbour within the game's radius still
    takes it)."""
    from bloonsim.engine.collectables import collectables_of
    from bloonsim.match.actions import CollectAt

    c = next((c for c in collectables_of(st.sides[me], me) if int(c.id) not in lost), None)
    if c is None:
        return []
    if rng.random() < BANANA_LOST:
        lost.add(int(c.id))
        return []
    return [CollectAt(float(c.x), float(c.y))]


class NetPlayer:
    """Module docstring."""

    name = "net"

    def __init__(self, gd: Any, spec: dict, seed: int) -> None:
        from net_lib.mlp import MLP

        self.gd, self.spec, self.seed = gd, dict(spec), int(seed)
        self.env = Env(gd)
        w = self.spec.get("weights")
        self.uniform = w is None
        self.sample = bool(self.spec.get("sample"))
        self.net = MLP.random(self.env.n_obs, len(self.env.moves), self.seed) if w is None else \
            MLP.load(w, self.env.sig)
        self.view: Any = None
        self.index = 0
        self.reset(None)

    def bind_match(self, view: Any, index: int) -> None:
        self.view, self.index = view, int(index)

    def reset(self, info: Any) -> None:
        self.env.reset()
        self.rng = random.Random(self.seed)
        self.next = 0
        self.busy = -(10 ** 9)  # the landing tick of our last order
        self.lost: set[int] = set()  # the pickups whose click was lost (:func:`banana`)
        self.orders: list[tuple[int, int]] = []  # (decision tick, landing tick) of each order
        self.clicks = 0
        self.held: list[tuple[int, Any]] = []  # (the tick it is issued, action): the arena's act
        self.t_forward = 0.0
        self.decisions = 0
        self.chosen: dict[str, int] = {}
        self.log: list[tuple[int, int, str, int]] = []  # (tick, round, move, cash) of each move but wait
        self.steps: list[tuple] = []  # (x, mask, move, log p, decision, our lives, his lives) of each sampled pick

    def decide(self, st: Any, tick: int) -> list[tuple[int, Any]]:
        """One decision on ``st``: ``(lag in ticks, action)`` of every action it takes (the banana click: the
        panel-free delay ``react.delay``; the moves' orders: the first at a lag drawn from :data:`LAG_TICKS`, or
        :data:`STEP_TICKS` after the last order still on its way when that is later, each further one
        :data:`STEP_TICKS` after the one before)."""
        from bloonsim.decision_core.react import delay

        from bloonsim.decision_core.plan import clock

        me, env = self.index, self.env
        self.decisions += 1
        u = self.rng.random()
        for share, lo, hi in LAG_TICKS:  # the row the draw falls in (the last when the shares fall short)
            if u < share:
                break
            u -= share
        land = max(int(tick) + self.rng.randint(lo, hi), self.busy + self.rng.randint(*STEP_TICKS))
        out = [(delay(a), a) for a in banana(st, me, self.lost, self.rng)]
        self.clicks += len(out)
        lv = tuple(min(max(int(st.players[i].lives), 0), LIVES_CAP) for i in (me, 1 - me))
        for _ in range(MAX_PICKS):  # picks on the numbers the earlier picks leave, until "wait"
            x = env.obs(st, me)
            m = env.mask(st, me)
            t0 = time.perf_counter()
            p, _v = self.net.forward(x, m)
            if self.uniform:
                ok = np.flatnonzero(m)
                j = int(ok[self.rng.randrange(len(ok))])
            elif self.sample:  # the first move whose cumulative probability reaches the draw (never a masked one)
                c = np.cumsum(p, dtype=np.float64)
                j = min(int(np.searchsorted(c, self.rng.random() * c[-1])), len(p) - 1)
                self.steps.append((x, m, j, math.log(max(float(p[j]), 1e-30)), self.decisions, *lv))
            else:
                j = int(p.argmax())
            self.t_forward += time.perf_counter() - t0
            mv = env.name(j)
            self.chosen[mv] = self.chosen.get(mv, 0) + 1
            if not j:
                break
            self.log.append((int(tick), clock(st)[0], mv, round(float(st.players[me].cash))))
            for a in env.act(st, me, j):  # one order after another
                env.note(st, me, land, [a])
                out.append((land - int(tick), a))
                self.orders.append((int(tick), land))
                self.busy, land = land, land + self.rng.randint(*STEP_TICKS)
        return out

    def act(self, obs: Any) -> list[Any]:
        """The arena's call (every few ticks): a decision every :data:`DECIDE_TICKS`; each action is issued so that
        it lands its lag after the decision (the arena adds ``react.delay``)."""
        from bloonsim.decision_core.react import delay

        tick = int(obs.tick)
        if tick >= self.next and not bool(getattr(obs, "match_over", False)):
            self.next = tick + DECIDE_TICKS
            self.held += [(tick + max(0, lag - delay(a)), a) for lag, a in self.decide(self.view.state, tick)]
        out = [a for t, a in self.held if t <= tick]
        self.held = [(t, a) for t, a in self.held if t > tick]
        return out

    def stats(self) -> dict[str, Any]:
        out = {"decisions": self.decisions, "chosen": dict(sorted(self.chosen.items(), key=lambda kv: -kv[1])),
               "moves": list(self.log), "orders": list(self.orders), "clicks": self.clicks, "lost": len(self.lost)}
        if self.sample:
            s, n = self.steps, len(self.env.moves)
            out["steps"] = {"x": np.array([r[0] for r in s], np.float32).reshape(-1, self.env.n_obs),
                            "m": np.array([r[1] for r in s], bool).reshape(-1, n),
                            "a": np.array([r[2] for r in s], np.int16), "lp": np.array([r[3] for r in s], np.float32),
                            "d": np.array([r[4] for r in s], np.int32),
                            "lives": np.array([r[5:7] for r in s], np.int16).reshape(-1, 2)}
        return out


__all__ = ["ALL_IN", "DECIDE_TICKS", "ENV_VERSION", "Env", "LAG_TICKS", "NetPlayer", "ROUND_CAP", "STEP_TICKS",
           "banana"]
