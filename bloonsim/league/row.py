"""The league's game row (``docs/league/DESIGN.md`` §3): one JSON line per game in ``games/<version id>/<tier>.jsonl``.

* :class:`Sampler`: called every 60 ticks by the game loop (and once at the end) with the exported ``MatchState``;
  reads the events since its previous call and keeps one per-round row per round (the last sample of the round wins)
  plus the event counts of the row's ``counts``.
* :class:`ForecastSink`: the bot's decision-log sink. It writes the full log to a file (kept by the game for a loss
  or a crash) and keeps one ``fc`` row per ``tables/1`` record.
* :func:`build_row`: the row; :func:`append_row` (one ``O_APPEND`` write per row, so concurrent games never interleave
  lines); :func:`read_rows`.

Per-round row (both seats, ``b_`` the bot, ``o_`` the opponent): ``r``, ``tick``, ``<s>lives``, ``<s>cash``,
``<s>income``, ``<s>farms`` (BananaFarm count), ``<s>farm_tiers`` (their tier sum), ``<s>def_value``
(``reference.board_value``: game-data prices of the non-eco towers), ``<s>towers``, ``<s>upgrades`` (tiers bought over
all towers), ``<s>sent`` (cash paid for sends this round, ``SEND_PURCHASED``), ``<s>eco_sent`` (the part with an
income change above 0: nearly every send; the dataset's eco / other split is ``<s>eco_part`` / ``<s>rush_part``),
``<s>lost`` (lives lost this round, ``LIVES_LOST``), ``<s>banks`` (towers holding a bank),
``<s>withdrawn`` (cash withdrawn from banks this round, ``BANK_WITHDRAWN``). Towers are
``trace.diff.listed_sim_towers`` of kind ``tower`` (sub-towers and placed powers left out). An event's round is the
round of the last ``ROUND_STARTED`` before it.

Event payloads read (``match/events.py`` emitters): ``SEND_PURCHASED`` (player = sender; ``cost``,
``income_change``), ``LIVES_LOST`` (``amount``), ``BANK_WITHDRAWN`` (``amount``), ``TOWER_PLACED`` (``tower_id``,
``type``, ``x``, ``y``), ``TOWER_SOLD`` (``tower_id``, ``type``, ``value``; ``sacrificed`` for a sacrifice, not a
sale), ``COLLECTED`` (player = the pickup's owner), ``COLLECTABLE_EXPIRED`` (``value``), ``ROUND_STARTED``
(``round``; player None).

``league-game/2`` (``docs/league/DESIGN_OPPONENT.md`` §4) adds ``opp_kind`` from the fixture, ``score_kind`` ("win" /
"survival"), ``raw_score`` (the result score; ``score`` stays equal to it until ``scoring.py`` writes final scores),
``kill`` (``{round, tick, band, trusted, confirmed}`` when the bot won by his lives, else null; trust and
confirmation are the runner's), ``confirm`` (null here: the runner's confirm game), ``survival`` (``pro_recorded``:
``{alive, lives_lost, econ_share, score}``, the last two left to ``scoring.py``), ``opp_react`` (the reacting seat's
``{type, type_source, triggers, bursts, held_eco, sold, forks, ...}``) and ``opp_dead_tick``. A seat whose lives
carry an offset (``Sampler(real_lives=...)``) has its real lives read from its ``LIVES_LOST`` / ``LIVES_GAINED``
events (a gain only when positive: a clamp of the raised total is not a gain). :func:`read_rows` reads both schemas
(a ``league-game/1`` row gets the new fields with their defaults).

M1 fields (``docs/league/DESIGN.md`` §7 / §10 M1-B, the loss reading's §5), additive within ``league-game/2`` (a row
without them predates M1; the scorecard and the loss reader say "field missing"):

* per round, both seats: ``<s>farm_rate`` (``economy.ledger.farm_rate`` of the seat's eco towers: bananas $ per round,
  the reference's ``farm_rate.me``), ``<s>main`` (``[type, p1, p2]`` of the most invested non-eco tower), ``<s>earned``
  (cash earned so far: cash + place / upgrade / send spend - sell proceeds, the reference's ``cash_earned``),
  ``<s>eco_part`` / ``<s>rush_part`` (sends at or above / below :data:`ECO_SEND_MIN_RATIO` income per dollar, the
  reference's eco-send test, so ``sent = eco_part + rush_part``), ``<s>eco_gain`` (income bought by the eco part),
  ``<s>lost_sent`` (lives lost to sent bloons, ``BLOON_LEAKED`` with ``sent``), ``<s>farm_sales`` / ``<s>farm_rebuys``
  (a farm placed within :data:`REBUY_PX` of a farm the seat sold earlier), ``<s>payback`` (mean over the round's
  farm purchases of price / the rise of ``farm_rate`` it bought), ``<s>bananas_collected`` / ``<s>bananas_missed``;
* ``board``: the bot's towers at the last sample, ``[type, p1, p2, pops]`` (``pops``: the engine's
  ``pops_by_tower`` statistic for the tower plus, once each, its aircraft and sub-towers that lay no Bloon Trap;
  0 when the field has spawned bloons and the engine has credited no pop yet; None without engine statistics);
* ``rushes``: send clusters (``dataset_tables.rush_events``' rule: gaps of at most :data:`RUSH_GAP_TICKS`, cost at
  least max(:data:`RUSH_MIN_COST`, income before)) of both seats, ``{by: "b"|"o", tick, round, cost, eco, sends,
  income_before, top, window_end, lost, died, spend_before, spend_after, boosted}``: ``lost`` / ``died`` the
  defender's lives lost / death from the first send to ``window_end`` (last send + :data:`RUSH_WINDOW_TICKS`),
  ``spend_*`` the defender's tower spend in the :data:`RUSH_BEFORE_TICKS` before the first send / from it to the
  window end, ``boosted`` a ``BloonPower_`` of the sender in that window;
* ``fatal``: the facts of the bot's last rounds (its death, else the game's end): ``{died, tick, round, leaks: [{r,
  lives, sent, natural, by_type}] (that round and the one before, from ``BLOON_LEAKED``: lives per bloon type),
  opp_spend: {eco, rush (by the fatal round), eco_round, rush_round, eco_prev, rush_prev}, rush_on_field (the
  opponent's rush whose window holds the death tick, or null), decisions (the last :data:`FATAL_DECISIONS`
  defence-relevant decisions before it: an ``answer``, or a hold under R2's "lethal"; tick, round, how, id, cost,
  cash, held, hold P(death) now / expected, reason)}``.

Lives are reported clamped at 0 (issue 43: a survival seat's real lives go below 0); ``scoring.py`` reads only
whether they are at or below 0, which the clamp keeps.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

# the dataset's send and rush rules, so the row and the reference agree
from bloonsim.trace.dataset_tables import (ECO_SEND_MIN_RATIO, RUSH_GAP_TICKS, RUSH_INCOME_MULT, RUSH_MIN_COST,
                                           RUSH_WINDOW_TICKS)

SCHEMA = "league-game/2"
#: the schemas :func:`read_rows` reads
SCHEMAS = ("league-game/1", "league-game/2")
#: a re-buy: a placement within this many px of a tower of the same type sold earlier in the game
REBUY_PX = 30.0
FARM = "BananaFarm"
ECO_TOWERS = ("BananaFarm", "MonkeyBank")
#: the defender's spend "before a rush" (``reference.RUSH_BEFORE_TICKS``)
RUSH_BEFORE_TICKS = 600
#: ``fatal.decisions`` keeps this many defence-relevant decisions; the sink keeps a few more
FATAL_DECISIONS = 5
_SINK_DECISIONS = 40
#: a decision's reason text is cut to this many characters
REASON_CHARS = 300
#: the per-round fields of each seat (prefixed ``b_`` / ``o_``)
SEAT_FIELDS = ("lives", "cash", "income", "farms", "farm_tiers", "def_value", "towers", "upgrades", "sent",
               "eco_sent", "lost", "banks", "withdrawn",
               # M1
               "farm_rate", "main", "earned", "eco_part", "rush_part", "eco_gain", "lost_sent", "farm_sales",
               "farm_rebuys", "payback", "bananas_collected", "bananas_missed")
#: the per-round event accumulators of each seat
_ACC = ("sent", "eco_sent", "eco_part", "rush_part", "eco_gain", "lost", "lost_sent", "withdrawn", "farm_sales",
        "farm_rebuys", "bananas_collected", "bananas_missed")
#: the ``fc`` row's fields, in order
FC_FIELDS = ("tick", "round", "lives_bot", "lives_opp", "cash", "p_death_now", "p_death_1", "p_death_2", "kind",
             "how", "id", "held", "p_kill", "kill_frac", "cost")


def _kind(e: Any) -> str:
    k = getattr(e, "kind", "")
    return str(getattr(k, "value", k))


def _r(x: Any, nd: int = 2) -> Any:
    if x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return round(v, nd) if math.isfinite(v) else None


_TRAPS: dict[tuple[str, tuple[int, ...]], bool] = {}


def _lays_traps(gd: Any, t: Any) -> bool:
    """A tower whose weapons (at its upgrades) hold a ``TrapBloon`` task that removes the bloon (memoized per type and
    upgrade sequence; unknown: False)."""
    key = (str(t.type_name), tuple(int(x) for x in (getattr(t, "upgrade_seq", ()) or ())))
    if key not in _TRAPS:
        found = False
        try:
            for w in gd.resolved(key[0], key[1]).weapons:
                if w is not None and any(x.type == "TrapBloon" and x.params.get("RemovesBloon") for x in w.walk()):
                    found = True
                    break
        except Exception:  # noqa: BLE001 - a type without tower data lays no traps here
            found = False
        _TRAPS[key] = found
    return _TRAPS[key]


class Sampler:
    """Per-round rows and event counts of one game (module docstring). ``bot``: the bot's slot; ``gd``: the game's
    GameData (defence value prices); ``real_lives``: ``{slot: starting lives}`` of a seat whose engine lives carry an
    offset (its lives are then read from its events)."""

    def __init__(self, gd: Any, bot: int, real_lives: Mapping[int, int] | None = None) -> None:
        self.gd = gd
        self.bot = int(bot)
        #: slot -> real lives (start - losses + positive gains) of a seat with a lives offset
        self._real: dict[int, int] = {int(s): int(v) for s, v in (real_lives or {}).items()}
        self._dead: dict[int, int] = {}
        self._ev_i = 0
        self._round = 0
        #: round -> slot -> accumulated event fields of that round
        self._acc: dict[int, list[dict[str, float]]] = {}
        #: round -> the state part of its last sample
        self._rows: dict[int, dict[str, Any]] = {}
        self.samples = 0
        # bot event counts
        self._placed: dict[int, tuple[str, float, float]] = {}
        self._sold: list[tuple[str, float, float]] = []
        self.sells = 0
        self.rebuys = 0
        self.bananas_collected = 0
        self.bananas_missed = 0
        self.banana_value_missed = 0.0
        # M1 (module docstring), per slot
        #: round -> its ROUND_STARTED tick
        self._round_tick: dict[int, int] = {}
        #: the seat's income after its last INCOME_CHANGED (None: none seen; the sampled income is used)
        self._income: list[float | None] = [None, None]
        self._sampled_income: list[float] = [0.0, 0.0]
        #: (tick, round, cost, eco, bloonset, income_before) of every send
        self._sends: list[list[tuple[int, int, float, bool, str, float]]] = [[], []]
        #: (tick, cost) of every tower placement and upgrade
        self._tspend: list[list[tuple[int, float]]] = [[], []]
        #: (tick, lives lost so far)
        self._lost_series: list[list[tuple[int, int]]] = [[], []]
        self._lost_total = [0, 0]
        #: tick of the event that took the seat's lives to 0 (its real lives for a seat with an offset)
        self._zero: dict[int, int] = {}
        #: (tick, power) of every power activation
        self._powers: list[list[tuple[int, str]]] = [[], []]
        #: tower id -> [type, x, y, upgrade_seq] (every seat), and the (type, x, y) of the seat's sold towers
        self._towers: list[dict[int, list[Any]]] = [{}, {}]
        self._sold_xy: list[list[tuple[str, float, float]]] = [[], []]
        #: spend on towers and sends, and sell proceeds (cash earned = cash + spent - sold)
        self._spent = [0.0, 0.0]
        self._sold_val = [0.0, 0.0]
        #: round -> slot -> bloon type -> [lives to sent bloons, lives to natural ones]
        self._leaks: dict[int, list[dict[str, list[int]]]] = {}
        #: round -> slot -> paybacks of the round's farm purchases
        self._payback: dict[int, list[list[float]]] = {}
        #: the bot's board at the last sample: [type, p1, p2, pops]
        self.board: list[list[Any]] = []

    # ---- events ----
    def _bucket(self, slot: int) -> dict[str, float]:
        per = self._acc.get(self._round)
        if per is None:
            per = self._acc[self._round] = [{k: 0.0 for k in _ACC} for _ in (0, 1)]
        return per[slot]

    def _farm_rate(self, typ: str, seq: Sequence[int]) -> float:
        from bloonsim.economy.ledger import farm_rate

        return float(farm_rate(self.gd, [(typ, list(seq).count(0), list(seq).count(1))]))

    def _payback_of(self, slot: int, typ: str, before: Sequence[int] | None, after: Sequence[int], cost: Any) -> None:
        """A farm purchase: its price over the rise of ``farm_rate`` it bought (``before`` None: a placement)."""
        if typ != FARM or cost is None:
            return
        try:
            rise = self._farm_rate(typ, after) - (self._farm_rate(typ, before) if before is not None else 0.0)
        except Exception:  # noqa: BLE001 - no farm data: no payback
            return
        if rise > 0:
            per = self._payback.setdefault(self._round, [[], []])
            per[slot].append(float(cost) / rise)

    def _event(self, e: Any) -> None:
        k = _kind(e)
        d = getattr(e, "data", None) or {}
        p = getattr(e, "player", None)
        tick = int(getattr(e, "tick", 0) or 0)
        if k == "round_started":
            if p is None and d.get("round") is not None:
                self._round = int(d["round"])
                self._round_tick.setdefault(self._round, tick)
            return
        if p not in (0, 1):
            return
        p = int(p)
        if k == "send_purchased":
            cost = float(d.get("cost") or 0.0)
            inc = float(d.get("income_change") or 0.0)
            eco = cost > 0 and inc / cost >= ECO_SEND_MIN_RATIO
            b = self._bucket(p)
            b["sent"] += cost
            if inc > 0:
                b["eco_sent"] += cost  # the field's meaning since league-game/1
            if eco:
                b["eco_part"] += cost
                b["eco_gain"] += inc
            else:
                b["rush_part"] += cost
            self._spent[p] += cost
            now = self._income[p] if self._income[p] is not None else self._sampled_income[p]
            # INCOME_CHANGED of this send comes before SEND_PURCHASED: the income before it is now - its change
            before = now - inc if self._income[p] is not None else now
            self._sends[p].append((tick, self._round, cost, eco, str(d.get("bloonset") or "?"), float(before)))
        elif k == "income_changed":
            if d.get("income") is not None:
                self._income[p] = float(d["income"])
        elif k == "bloon_leaked":
            per = self._leaks.setdefault(self._round, [{}, {}])
            v = per[p].setdefault(str(d.get("type") or "?"), [0, 0])
            rbe = int(d.get("rbe") or 0)
            if d.get("sent"):
                v[0] += rbe
                self._bucket(p)["lost_sent"] += rbe
            else:
                v[1] += rbe
        elif k == "lives_lost":
            amt = int(d.get("amount") or 0)
            self._bucket(p)["lost"] += float(amt)
            self._lost_total[p] += amt
            self._lost_series[p].append((tick, self._lost_total[p]))
            if p in self._real:
                self._real[p] -= amt
                if self._real[p] <= 0 and p not in self._dead:
                    self._dead[p] = tick
                    self._zero.setdefault(p, tick)
            elif d.get("lives") is not None and int(d["lives"]) <= 0:
                self._zero.setdefault(p, tick)
        elif k == "lives_gained":
            if p in self._real and int(d.get("amount") or 0) > 0:
                self._real[p] += int(d.get("amount") or 0)
        elif k == "bank_withdrawn":
            self._bucket(p)["withdrawn"] += float(d.get("amount") or 0.0)
        elif k == "power_activated":
            self._powers[p].append((tick, str(d.get("power") or "")))
        elif k == "collected":
            self._bucket(p)["bananas_collected"] += 1
        elif k == "collectable_expired":
            self._bucket(p)["bananas_missed"] += 1
        if k == "tower_placed":
            typ, x, y = str(d.get("type")), d.get("x"), d.get("y")
            cost = d.get("cost")
            if cost is not None:
                self._spent[p] += float(cost)
                self._tspend[p].append((tick, float(cost)))
            if x is not None and y is not None:
                fx, fy = float(x), float(y)
                if typ == FARM and any(t == typ and math.hypot(fx - sx, fy - sy) <= REBUY_PX
                                       for t, sx, sy in self._sold_xy[p]):
                    self._bucket(p)["farm_rebuys"] += 1
                if d.get("tower_id") is not None:
                    self._towers[p][int(d["tower_id"])] = [typ, fx, fy, ()]
            self._payback_of(p, typ, None, (), cost)
        elif k == "tower_upgraded":
            cost = d.get("cost")
            if cost is not None:
                self._spent[p] += float(cost)
                self._tspend[p].append((tick, float(cost)))
            tid = d.get("tower_id")
            t = self._towers[p].get(int(tid)) if tid is not None else None
            if t is not None:
                before = tuple(t[3])
                seq = d.get("upgrade_seq")
                after = tuple(int(x) for x in seq) if seq is not None else before + (int(d.get("path") or 0),)
                t[3] = after
                self._payback_of(p, str(t[0]), before, after, cost)
        elif k == "tower_sold" and not d.get("sacrificed"):
            self._sold_val[p] += float(d.get("value") or 0.0)
            tid = d.get("tower_id")
            t = self._towers[p].get(int(tid)) if tid is not None else None
            typ = str(d.get("type") or (t[0] if t else ""))
            if typ == FARM:
                self._bucket(p)["farm_sales"] += 1
            if t is not None:
                self._sold_xy[p].append((str(t[0]), float(t[1]), float(t[2])))
        if p != self.bot:
            return
        if k == "tower_placed":
            typ, x, y = str(d.get("type")), d.get("x"), d.get("y")
            if x is not None and y is not None:
                x, y = float(x), float(y)
                if any(t == typ and math.hypot(x - sx, y - sy) <= REBUY_PX for t, sx, sy in self._sold):
                    self.rebuys += 1
                if d.get("tower_id") is not None:
                    self._placed[int(d["tower_id"])] = (typ, x, y)
        elif k == "tower_sold":
            if d.get("sacrificed"):
                return
            self.sells += 1
            tid = d.get("tower_id")
            spot = self._placed.get(int(tid)) if tid is not None else None
            if spot is not None:
                self._sold.append(spot)
        elif k == "collected":
            self.bananas_collected += 1
        elif k == "collectable_expired":
            self.bananas_missed += 1
            self.banana_value_missed += float(d.get("value") or 0.0)

    # ---- state ----
    def _seat(self, ms: Any, slot: int) -> dict[str, Any]:
        from bloonsim.league.reference import board_value
        from bloonsim.trace.diff import listed_sim_towers

        from bloonsim.economy.ledger import farm_rate
        from bloonsim.league.reference import tower_value

        pl = ms.players[slot]
        towers = [t for t in listed_sim_towers(ms.sides[slot]) if getattr(t, "kind", "tower") == "tower"]
        farms = [t for t in towers if t.type_name == FARM]
        lives = self._real[slot] if slot in self._real else int(pl.lives)
        try:
            fr = _r(farm_rate(self.gd, [(t.type_name, t.p1, t.p2) for t in towers if t.type_name in ECO_TOWERS]), 1)
        except Exception:  # noqa: BLE001 - no farm data: no rate
            fr = None
        vals = [(tower_value(self.gd, t.type_name, t.p1, t.p2), t.type_name, int(t.p1), int(t.p2)) for t in towers
                if t.type_name not in ECO_TOWERS]
        main = list(max(vals)[1:]) if vals else None
        cash = float(pl.cash)
        if slot == self.bot:
            st = getattr(ms.sides[slot], "stats", None) or {}
            pops = st.get("pops_by_tower")
            if not isinstance(pops, Mapping):
                # the engine adds the map at the field's first pop credited to a tower: a field that has spawned
                # bloons and has no map has popped none (no stats at all: unknown)
                pops = {} if st.get("spawned") else None

            side_towers = getattr(ms.sides[slot], "towers", None) or {}
            top = {int(t.id) for t in towers}
            seen: set[int] = set()

            def _get(i: int) -> int:
                v = pops.get(i, pops.get(str(i)))  # type: ignore[union-attr]
                return int(v) if v is not None else 0

            def _pops(t: Any) -> Any:
                """The tower's pops plus, once each, its children's (a Heli's aircraft and sub-towers are credited
                under their own ids). A child that lays Bloon Traps is not added: a trap credits its tower's parent
                as well (``CTrapBloonTask::FireAt``, IncPopCount parent first), so it is in the parent's count."""
                if pops is None:
                    return None
                n = _get(int(t.id))
                stack = [int(c) for c in (getattr(t, "children", None) or ())]
                while stack:
                    i = stack.pop()
                    if i in seen or i in top:
                        continue
                    seen.add(i)
                    c = side_towers.get(i)
                    if c is not None and _lays_traps(self.gd, c):
                        continue
                    n += _get(i)
                    if c is not None:
                        stack.extend(int(x) for x in (getattr(c, "children", None) or ()))
                return n

            self.board = [[t.type_name, int(t.p1), int(t.p2), _pops(t)] for t in towers]
        return {"lives": max(0, int(lives)), "cash": _r(cash, 1), "income": _r(pl.income, 1), "farms": len(farms),
                "farm_tiers": sum(len(t.upgrade_seq) for t in farms),
                "def_value": _r(board_value(self.gd, [(t.type_name, t.p1, t.p2) for t in towers]), 1),
                "towers": len(towers), "upgrades": sum(len(t.upgrade_seq) for t in towers),
                "banks": sum(1 for t in towers if getattr(t, "bank", None) is not None),
                "farm_rate": fr, "main": main, "earned": _r(cash + self._spent[slot] - self._sold_val[slot], 1)}

    def sample(self, ms: Any) -> None:
        """Read the events since the previous call and take the state of both seats as the current round's row."""
        evs = ms.events.events
        for e in evs[self._ev_i:]:
            self._event(e)
        self._ev_i = len(evs)
        rnd = int(ms.round.current or 0)
        self._rows[rnd] = {"tick": int(ms.tick), "seats": [self._seat(ms, 0), self._seat(ms, 1)]}
        for s in (0, 1):
            try:
                self._sampled_income[s] = float(ms.players[s].income)
            except (AttributeError, IndexError, TypeError, ValueError):
                pass
        self.samples += 1

    def rounds(self) -> list[dict[str, Any]]:
        """The per-round rows (rounds with a sample), in round order."""
        out = []
        b, o = self.bot, 1 - self.bot
        zero = {k: 0.0 for k in _ACC}
        for rnd in sorted(self._rows):
            st = self._rows[rnd]
            acc = self._acc.get(rnd) or [zero, zero]
            pb = self._payback.get(rnd) or [[], []]
            row: dict[str, Any] = {"r": rnd, "tick": st["tick"]}
            for pre, slot in (("b_", b), ("o_", o)):
                seat = dict(st["seats"][slot])
                seat.update({k: _r(v, 1) for k, v in acc[slot].items()})
                for k in ("lost", "lost_sent", "farm_sales", "farm_rebuys", "bananas_collected", "bananas_missed"):
                    seat[k] = int(acc[slot][k])
                seat["payback"] = _r(sum(pb[slot]) / len(pb[slot]), 1) if pb[slot] else None
                for f in SEAT_FIELDS:
                    row[pre + f] = seat.get(f)
            out.append(row)
        return out

    # ---- M1: rushes, the fatal facts ----
    def round_of(self, tick: int) -> int:
        """The round of a tick (the last ROUND_STARTED at or before it; 0 before round 1)."""
        best = 0
        for r, t in self._round_tick.items():
            if t <= tick and r > best:
                best = r
        return best

    def _lost_by(self, slot: int, tick: int) -> int:
        """The seat's lives lost at or before ``tick``."""
        v = 0
        for t, n in self._lost_series[slot]:
            if t > tick:
                break
            v = n
        return v

    def rushes(self, end_tick: int | None = None) -> list[dict[str, Any]]:
        """Both seats' rushes (module docstring), in tick order."""
        out: list[dict[str, Any]] = []
        b = self.bot
        for s in (0, 1):
            d = 1 - s
            clusters: list[list[tuple[int, int, float, bool, str, float]]] = []
            for x in self._sends[s]:
                if clusters and x[0] - clusters[-1][-1][0] <= RUSH_GAP_TICKS:
                    clusters[-1].append(x)
                else:
                    clusters.append([x])
            for c in clusters:
                cost = sum(x[2] for x in c)
                inc = c[0][5]
                if cost < max(RUSH_MIN_COST, RUSH_INCOME_MULT * float(inc or 0.0)):
                    continue
                t0, t1 = c[0][0], c[-1][0]
                w1 = t1 + 1 + RUSH_WINDOW_TICKS
                if end_tick is not None:
                    w1 = min(w1, int(end_tick))
                by: dict[str, float] = {}
                for x in c:
                    by[x[4]] = by.get(x[4], 0.0) + x[2]
                top = sorted(by.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
                z = self._zero.get(d)
                out.append({
                    "by": "b" if s == b else "o", "tick": t0, "round": c[0][1], "cost": _r(cost, 1),
                    "eco": _r(sum(x[2] for x in c if x[3]), 1), "sends": len(c), "income_before": _r(inc, 1),
                    "top": top, "window_end": w1, "lost": self._lost_by(d, w1) - self._lost_by(d, t0 - 1),
                    "died": z is not None and t0 <= z <= w1,
                    "spend_before": _r(sum(v for t, v in self._tspend[d] if t0 - RUSH_BEFORE_TICKS <= t < t0), 1),
                    "spend_after": _r(sum(v for t, v in self._tspend[d] if t0 <= t <= w1), 1),
                    "boosted": any(t0 <= t <= w1 and p.startswith("BloonPower_") for t, p in self._powers[s])})
        out.sort(key=lambda e: (e["tick"], e["by"]))
        return out

    def fatal(self, decisions: Sequence[Mapping[str, Any]] = (), end_tick: int | None = None,
              rushes: Sequence[Mapping[str, Any]] | None = None) -> dict[str, Any]:
        """The bot's fatal facts (module docstring): at its death tick, else at ``end_tick`` (else the last sample)."""
        b, o = self.bot, 1 - self.bot
        z = self._zero.get(b)
        last_sample = max((st["tick"] for st in self._rows.values()), default=0)
        t = int(z if z is not None else (end_tick if end_tick is not None else last_sample))
        rnd = self.round_of(t)
        leaks = []
        for r in (rnd - 1, rnd):
            if r < 0:
                continue
            per = (self._leaks.get(r) or [{}, {}])[b]
            sent = sum(v[0] for v in per.values())
            nat = sum(v[1] for v in per.values())
            leaks.append({"r": r, "lives": sent + nat, "sent": sent, "natural": nat,
                          "by_type": {k: v[0] + v[1] for k, v in sorted(per.items(), key=lambda kv: -sum(kv[1]))}})

        def spend(r0: int, r1: int, eco: bool) -> float:
            return _r(sum(x[2] for x in self._sends[o] if r0 <= x[1] <= r1 and bool(x[3]) == eco), 1)

        on_field = None
        for e in (rushes if rushes is not None else self.rushes(end_tick)):
            if e.get("by") == "o" and int(e["tick"]) <= t <= int(e["window_end"]):
                on_field = {k: e.get(k) for k in ("tick", "round", "cost", "eco", "sends", "income_before", "top",
                                                  "lost", "boosted")}
        decs = [dict(x) for x in decisions if x.get("tick") is None or int(x["tick"]) <= t][-FATAL_DECISIONS:]
        return {"died": z is not None, "tick": t, "round": rnd, "leaks": leaks,
                "opp_spend": {"eco": spend(0, rnd, True), "rush": spend(0, rnd, False),
                              "eco_round": spend(rnd, rnd, True), "rush_round": spend(rnd, rnd, False),
                              "eco_prev": spend(rnd - 1, rnd - 1, True), "rush_prev": spend(rnd - 1, rnd - 1, False)},
                "rush_on_field": on_field, "decisions": decs}

    def real_lives(self, slot: int) -> int | None:
        """The real lives of a seat with a lives offset (None for a seat without one)."""
        return self._real.get(int(slot))

    def dead_tick(self, slot: int) -> int | None:
        """The tick of the event that took a seat with a lives offset to 0 or below (None: never)."""
        return self._dead.get(int(slot))

    def counts(self) -> dict[str, Any]:
        """The bot's event counts of the row's ``counts``."""
        return {"sells": self.sells, "rebuys": self.rebuys, "bananas_collected": self.bananas_collected,
                "bananas_missed": self.bananas_missed, "banana_value_missed": _r(self.banana_value_missed, 1)}


# ------------------------------------------------------------------------------------------------------------------
def _horizon(hold: Mapping[str, Any] | None, h: str) -> Any:
    if not hold:
        return None
    by = hold.get("p_death_by_horizon") or {}
    return _r(by.get(h), 4)


def fc_row(rec: Mapping[str, Any]) -> list[Any]:
    """One ``fc`` row of a ``tables/1`` record (:data:`FC_FIELDS`)."""
    lives = list(rec.get("lives") or [None, None]) + [None, None]
    hold = rec.get("hold") or None
    d = rec.get("decision") or {}
    p3 = d.get("p3") or {}
    fr = p3.get("kill_fracs")
    kill_frac = _r(min(fr), 3) if isinstance(fr, list) and fr else None
    return [rec.get("tick"), rec.get("round"), lives[0], lives[1], _r(rec.get("cash"), 1),
            _horizon(hold, "now"), _horizon(hold, "+1"), _horizon(hold, "+2"),
            d.get("kind"), d.get("how"), d.get("id"), rec.get("held_back"),
            _r(p3.get("p_kill"), 4) if "p_kill" in p3 else None, kill_frac,
            _r(d.get("cost"), 1) if d else None]


def defence_decision(rec: Mapping[str, Any]) -> dict[str, Any] | None:
    """A ``tables/1`` record's decision when it is defence-relevant (an ``answer``, or a hold chosen by R2's
    "lethal": the hold forecast failed and nothing passed), else None: ``{tick, round, kind, how, id, cost, cash, held,
    p_death_now, p_death_expected, reason}`` (``reason`` cut to :data:`REASON_CHARS`)."""
    d = rec.get("decision") or {}
    if not (d.get("kind") == "answer" or d.get("how") == "lethal"):
        return None
    hold = rec.get("hold") or None
    return {"tick": rec.get("tick"), "round": rec.get("round"), "kind": d.get("kind"), "how": d.get("how"),
            "id": d.get("id"), "cost": _r(d.get("cost"), 1), "cash": _r(rec.get("cash"), 1),
            "held": rec.get("held_back"), "p_death_now": _horizon(hold, "now"),
            "p_death_expected": _r((hold or {}).get("p_death_expected"), 4),
            "reason": str(d.get("reason") or "")[:REASON_CHARS]}


class ForecastSink:
    """The bot's decision-log sink (module docstring): every record to ``path`` (``.jsonl`` / ``.jsonl.gz``; None:
    no file), and an ``fc`` row per ``tables/1`` record in :attr:`fc`. ``close`` is idempotent."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = None if path is None else Path(path)
        self.fc: list[list[Any]] = []
        #: the last defence-relevant decisions (:func:`defence_decision`), for the row's ``fatal.decisions``
        self.defence: list[dict[str, Any]] = []
        self.records = 0
        self.errors = 0
        self._w: Any = None
        if self.path is not None:
            from bloonsim.live.declog import JsonlWriter

            self._w = JsonlWriter(self.path)

    def write(self, record: dict[str, Any]) -> None:
        self.records += 1
        if record.get("type") == "tables":
            try:
                self.fc.append(fc_row(record))
                dd = defence_decision(record)
                if dd is not None:
                    self.defence.append(dd)
                    del self.defence[:-_SINK_DECISIONS]
            except Exception:  # noqa: BLE001 - a malformed record never stops the game
                self.errors += 1
        if self._w is not None:
            self._w.write(record)

    def close(self) -> None:
        w, self._w = self._w, None
        if w is not None:
            w.close()

    def discard(self) -> None:
        """Close and remove the log file (a won or drawn game keeps no log)."""
        self.close()
        if self.path is not None:
            try:
                self.path.unlink()
            except OSError:
                pass


# ------------------------------------------------------------------------------------------------------------------
#: the row's fields, in order (design §3)
ROW_FIELDS = ("schema", "version", "commit", "params_sha256", "bot", "fid", "seat", "opp_kind", "map", "bot_side",
              "bot_slot", "mode", "ruleset", "seed", "tier", "bot_towers", "opp_towers", "result", "score",
              "score_kind", "raw_score", "adjudicated", "reason", "end_round", "end_tick", "lives", "digest", "kill",
              "confirm", "survival", "opp_dead_tick", "rounds", "actions", "counts", "fc", "opp_stats", "opp_react",
              "forks", "wall_s", "log", "crash",
              # M1
              "board", "rushes", "fatal")
#: the ``opp_kind`` of a fixture that names none (``DESIGN_OPPONENT.md`` §4)
DEFAULT_OPP_KIND = "pro_reacting"


def result_of(score: float) -> str:
    return "win" if score > 0.5 else "loss" if score < 0.5 else "draw"


#: the suffix of a survival fixture id ``"<match>/<slot>~s"`` (a reacting one is ``"<match>/<slot>#<k>"``)
SURVIVAL_SUFFIX = "~s"


def seat_of_fid(fid: Any) -> str:
    """The seat ``"<match>/<slot>"`` of a fixture id in either form (``#<k>`` or ``~s``); an id in neither form as
    it is."""
    s = str(fid)
    if s.endswith(SURVIVAL_SUFFIX):
        return s[: -len(SURVIVAL_SUFFIX)]
    head, sep, _k = s.rpartition("#")
    return head if sep else s


def opp_kind_of_fixture(fixture: Mapping[str, Any]) -> str:
    """The fixture's ``opp_kind``; without one, ``pro_recorded`` for a ``~s`` id, else :data:`DEFAULT_OPP_KIND`."""
    k = fixture.get("opp_kind")
    if k:
        return str(k)
    return "pro_recorded" if str(fixture.get("fid") or "").endswith(SURVIVAL_SUFFIX) else DEFAULT_OPP_KIND


def score_kind_of(opp_kind: str | None) -> str:
    """"survival" for a recorded seat, else "win"."""
    return "survival" if opp_kind == "pro_recorded" else "win"


def build_row(*, version: Mapping[str, Any], fixture: Mapping[str, Any], tier: str, game: Mapping[str, Any] | None = None,
              score: float | None = None, adjudicated: bool = False, reason: str | None = None,
              end_round: int | None = None, end_tick: int | None = None, lives: Sequence[int] | None = None,
              digest: str | None = None, sampler: Sampler | None = None, actions: Sequence[Sequence[Any]] = (),
              counts: Mapping[str, Any] | None = None, fc: Sequence[Sequence[Any]] = (),
              opp_stats: Mapping[str, Any] | None = None, forks: int | None = None, wall_s: float | None = None,
              log: str | None = None, crash: str | None = None, opp_react: Mapping[str, Any] | None = None,
              kill: Mapping[str, Any] | None = None, confirm: Mapping[str, Any] | None = None,
              survival: Mapping[str, Any] | None = None, opp_dead_tick: int | None = None,
              decisions: Sequence[Mapping[str, Any]] = ()) -> dict[str, Any]:
    """The ``league-game/2`` row (design §3, ``DESIGN_OPPONENT.md`` §4, the M1 fields of the module docstring).
    ``game``: the configuration facts (``map``, ``bot_side``, ``bot_slot``, ``mode``, ``ruleset``, ``seed``,
    ``bot_towers``, ``opp_towers``; missing ones are None); ``opp_kind`` from the fixture (:func:`opp_kind_of_fixture`),
    ``seat`` from the fixture or its id (:func:`seat_of_fid`). A ``crash`` is a loss (score 0) whatever ``score``
    says. ``score`` and ``raw_score`` are both the result score here. ``lives`` are clamped at 0 (issue 43);
    ``decisions``: the sink's defence-relevant decisions (``ForecastSink.defence``) for ``fatal``."""
    g = dict(game or {})
    if crash is not None:
        score, adjudicated = 0.0, False
    sc = 0.0 if score is None else float(score)
    kind = opp_kind_of_fixture(fixture)
    seat = fixture.get("seat") or (seat_of_fid(fixture["fid"]) if fixture.get("fid") else None)
    board = rushes = fatal = None
    if sampler is not None:
        try:
            board = [list(t) for t in sampler.board]
            rushes = sampler.rushes(end_tick)
            fatal = sampler.fatal(decisions, end_tick, rushes)
        except Exception as e:  # noqa: BLE001 - the M1 facts never cost the game its row; the error is kept
            fatal = {"error": f"{type(e).__name__}: {e}"[:300]}
    row: dict[str, Any] = {
        "schema": SCHEMA, "version": version.get("id"), "commit": version.get("commit"),
        "params_sha256": version.get("params_sha256"), "bot": version.get("bot"),
        "fid": fixture.get("fid"), "seat": seat, "opp_kind": kind,
        "score_kind": score_kind_of(kind), "raw_score": sc,
        "kill": dict(kill) if kill else None, "confirm": dict(confirm) if confirm else None,
        "survival": dict(survival) if survival else None, "opp_dead_tick": opp_dead_tick,
        "opp_react": dict(opp_react) if opp_react else None,
        "map": g.get("map"), "bot_side": g.get("bot_side"), "bot_slot": g.get("bot_slot"), "mode": g.get("mode"),
        "ruleset": g.get("ruleset"), "seed": g.get("seed", fixture.get("seed")), "tier": tier,
        "bot_towers": list(g.get("bot_towers") or []), "opp_towers": list(g.get("opp_towers") or []),
        "result": result_of(sc), "score": sc, "adjudicated": bool(adjudicated), "reason": reason,
        "end_round": end_round, "end_tick": end_tick,
        "lives": None if lives is None else [max(0, int(x)) for x in lives],
        "digest": digest, "rounds": sampler.rounds() if sampler is not None else [],
        "actions": [list(a) for a in actions], "counts": dict(counts or {}), "fc": [list(r) for r in fc],
        "opp_stats": dict(opp_stats or {}), "forks": forks, "wall_s": _r(wall_s, 2), "log": log, "crash": crash,
        "board": board, "rushes": rushes, "fatal": fatal,
    }
    return {k: row[k] for k in ROW_FIELDS}


def append_row(path: str | Path, row: Mapping[str, Any]) -> None:
    """Append ``row`` as one JSON line (a single ``O_APPEND`` write)."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(row, separators=(",", ":"), default=str) + "\n").encode("utf-8")
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)


def upgrade_row(r: dict[str, Any]) -> dict[str, Any]:
    """A ``league-game/1`` row with the ``league-game/2`` fields at their defaults (its seat played open loop with
    its real lives: ``opp_kind`` as written, ``score_kind`` "win", ``raw_score`` = ``score``); other rows as they
    are."""
    if r.get("schema") != "league-game/1":
        return _interim(r)
    out = dict(r)
    out.setdefault("score_kind", "win")
    out.setdefault("raw_score", r.get("score"))
    for k in ("kill", "confirm", "survival", "opp_dead_tick", "opp_react"):
        out.setdefault(k, None)
    return out


def _interim(r: dict[str, Any]) -> dict[str, Any]:
    """A scratch row written by the first M1-B build (``<s>rush_sent`` present; ``<s>eco_sent`` then held the eco part):
    its split moved to ``<s>eco_part`` / ``<s>rush_part`` and ``<s>eco_sent`` set to None (its old meaning was not
    recorded). Other rows as they are."""
    rounds = r.get("rounds") or []
    if not (rounds and isinstance(rounds[0], dict) and "b_rush_sent" in rounds[0]):
        return r
    out = dict(r)
    new = []
    for x in rounds:
        y = dict(x)
        for pre in ("b_", "o_"):
            y[pre + "eco_part"] = y.get(pre + "eco_sent")
            y[pre + "rush_part"] = y.pop(pre + "rush_sent", None)
            y[pre + "eco_sent"] = None
        new.append(y)
    out["rounds"] = new
    return out


def read_rows(path: str | Path) -> list[dict[str, Any]]:
    """The rows of a games file ([] when it does not exist; unreadable lines skipped); both schemas of
    :data:`SCHEMAS` (a ``league-game/1`` row through :func:`upgrade_row`)."""
    p = Path(path)
    if not p.is_file():
        return []
    out = []
    with open(p, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(r, dict):
                out.append(upgrade_row(r))
    return out


def iter_rows(paths: Iterable[str | Path]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for p in paths:
        out += read_rows(p)
    return out


__all__ = ["DEFAULT_OPP_KIND", "FC_FIELDS", "ForecastSink", "REBUY_PX", "ROW_FIELDS", "SCHEMA", "SCHEMAS", "Sampler",
           "SURVIVAL_SUFFIX", "append_row", "build_row", "defence_decision", "fc_row", "opp_kind_of_fixture",
           "read_rows", "result_of", "score_kind_of", "seat_of_fid", "upgrade_row"]
