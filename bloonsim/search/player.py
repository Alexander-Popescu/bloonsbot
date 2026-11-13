"""The root as a player (docs/SPEC.md §2.9, PLAN §3E-F, W10): the live loop's and the harness's decision player.

:class:`RootPlayer` decides through :func:`bloonsim.search.root.decide` every decision period (``period_ticks``, 60 =
1 s) and on any event (a new send of his on our field, a new send of ours on his, a purchase of his, a power of
either side). Between decisions it only collects bananas and issues the steps of the running candidate that are due.

* The belief (``opponent.Belief`` over ``defender_types.json``) lives here and is updated from every Observation
  (``opponent.belief.events_from``: his acts with their delay since our rush's first spawn on his field, the
  silences, his rushes on our field).
* The fork base is the bound match view's ``state`` (:meth:`bind_match`: the harness's Match / Rollout, the live
  loop's importer fork); without one nothing can be forked and the player holds.
* The chosen candidate becomes ``Decision.transaction`` (``live.transaction.build``): :attr:`transaction` for the live
  loop (``LivePlayer.decide`` hands it to the loop's ``transaction.Runner``). In the harness (``own_schedule``) the
  player issues the candidate's ``(offset, action)`` rows itself at their ticks. A running candidate is never
  superseded; a later decision cancels it only when its P1 / P3 verdict flipped (``how`` ``lethal`` / ``p3``), with
  the reason in :attr:`tx_cancel`.
* Every decision writes its ``search/1`` row (``search.record``) to ``log_sink`` and its ``search:`` lines to
  ``echo`` (and :attr:`lines`).
"""

from __future__ import annotations

import math
from types import SimpleNamespace
from typing import Any, Callable, Sequence

from bloonsim.search.evaluate import Budget

#: the decision period (SPEC §2.9: 1 s)
PERIOD_TICKS = 60
#: proof_fixes2 C: from this round the decision period is LATE_PERIOD_TICKS (2 s; humans react at p50 3.4 s), the
#: budget unchanged
LATE_ROUND = 25
LATE_PERIOD_TICKS = 120
#: our rush's window on his field: the belief reads his acts as reactions this long after its first spawn
RUSH_WINDOW_TICKS = 1800
#: banana collection (``players.scripted.BananaPolicy``'s rule: settled or about to expire)
SETTLE_PX = 1.5
EXPIRY_MARGIN_S = 2.0
RECLICK_TICKS = 30
CLICK_RADIUS = 12.0
#: a scheduled row the match would refuse (cash, a full send queue) waits at most this long past its tick (10 s)
STALL_TICKS = 600
#: a non-eco wave of his on our track keeps the decision's threat on (``rush_on_field``) this many ticks (10 s)
FIELD_RUSH_TICKS = 600
#: an issued row's cost leaves the cash reserve when its result arrives, at the latest this many ticks later
INFLIGHT_TICKS = 120
#: the rows that name one of our towers (held while the id is not on the board)
_ID_ROWS = ("UpgradeTower", "SellTower", "UseAbility", "SetTargeting")
_HIS_ACTS = ("tower_placed", "tower_upgraded", "tower_sold", "power_activated", "ability_used")

#: his ongoing stream (2026-11-07, g1 interchange: one BlackSpaced1 every 144 ticks): the same set seen at least
#: STREAM_MIN_SENDS times on our track within STREAM_WINDOW_TICKS (30 s) at a p50 gap below STREAM_GAP_TICKS, the last
#: one within two gaps; the no-rush forks continue it (``evaluate.stream_plan``)
STREAM_WINDOW_TICKS = 1800
STREAM_GAP_TICKS = 300
STREAM_MIN_SENDS = 3


def his_stream(rows: Sequence[tuple[int, str]], tick: int) -> tuple[str, int, int, int] | None:
    """(bloonset, p50 gap ticks, last tick, first tick in the window) of his periodic stream among ``rows`` ((tick,
    bloonset) of his waves on our track), the set with the most sends first; None without one."""
    by: dict[str, list[int]] = {}
    for t, s in rows:
        if int(tick) - int(t) <= STREAM_WINDOW_TICKS:
            by.setdefault(str(s), []).append(int(t))
    for s, ts in sorted(by.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        ts = sorted(set(ts))
        if len(ts) < STREAM_MIN_SENDS:
            continue
        gaps = sorted(b - a for a, b in zip(ts, ts[1:]))
        g = gaps[len(gaps) // 2]
        if 0 < g < STREAM_GAP_TICKS and int(tick) - ts[-1] <= 2 * g:
            return s, int(g), int(ts[-1]), int(ts[0])
    return None


_SHARED: dict[str, Any] = {}


def _shared(key: str, fn: Callable[[], Any]) -> Any:
    """Tables loaded once per process (types, calibration, priors)."""
    if key not in _SHARED:
        _SHARED[key] = fn()
    return _SHARED[key]


def _kind(ev: Any) -> str:
    k = getattr(ev, "kind", "")
    return str(getattr(k, "value", k))


class _SinkLog:
    """``player.log`` for the owners that close it (``eval.players.Recorder``, ``live.run._close_player``)."""

    def __init__(self, sink: Any) -> None:
        self.sink = sink
        self.n_decisions = 0
        self._closed = False

    def close(self) -> None:
        """The log's ``summary`` row (the decision count), then the sink is closed. Idempotent."""
        if self._closed:
            return
        self._closed = True
        try:
            self.sink.write({"type": "summary", "decisions": int(self.n_decisions)})
        except Exception:  # noqa: BLE001 - a closed / failing sink: nothing more to write
            pass
        close = getattr(self.sink, "close", None)
        if callable(close):
            close()


class RootPlayer:
    """The ``Player`` protocol (``players/base.py``) plus the ``LivePlayer`` hooks (``bind_match``, ``warm_up``,
    ``act(obs, urgent=)``); module docstring."""

    name = "root"

    def __init__(self, gd: Any = None, *, workers: int = 0, pool: Any = None, log_sink: Any = None, seed: int = 1,
                 echo: Callable[[str], None] | None = None, budget: Budget | None = None,
                 period_ticks: int = PERIOD_TICKS, towers: Sequence[str] = (), own_schedule: bool = True) -> None:
        self.gd = gd
        self.workers = int(workers)
        self.pool = pool
        self.log_sink = log_sink
        self.log = None  # eval.players.Recorder closes ``log`` when set, else the sink
        self.log_match_id: str | None = None
        self.log_seed: int | None = None
        self.seed = int(seed)
        self.echo = echo
        self.budget = budget or Budget()
        self.period_ticks = max(1, int(period_ticks))
        self.own_schedule = bool(own_schedule)
        #: ``eval.players.loadout`` reads ``cfg.towers`` (the harness's default loadout of this player)
        self.cfg = SimpleNamespace(towers=tuple(towers))
        self.view: Any = None
        self.index: int | None = None
        self.info: Any = None
        self._reset_match()

    # ---- lifecycle ----
    def _reset_match(self) -> None:
        from bloonsim.search.root import RootState

        self.state = RootState.new(self.seed)
        self.belief: Any = None
        self.types: tuple = ()
        self.cache: dict = {}
        self.transaction: Any = None
        self.tx_cancel: str | None = None
        self.last_decision: Any = None
        self.decisions = 0
        self.lines: tuple[str, ...] = ()
        self.notes: list[str] = []
        self._queue: list[tuple[int, Any]] = []  # (absolute tick, action) of the running candidate (own_schedule)
        self._running: Any = None  # the Evaluation whose steps are queued
        #: (cost, is a send) of the actions this player returned that the match has not applied yet (own_schedule)
        self._inflight: list[tuple[float, bool, Any, int]] = []  # (cost, is a send, the action, issue tick)
        #: (tower id, slot) of an ability we used or the match refused: not used again until the observation shows
        #: it cooling down (seconds left > 0), then ready again (``ability_block`` in the cache for ``moves``)
        self._ab_block: set[tuple[int, int]] = set()
        #: (tower, x, y) of placements the game refused as invalid this match (``bad_spots`` in the cache)
        self._bad_spots: set[tuple[str, float, float]] = set()
        #: one record per rush of his opening on our field (the live loop's ``rush_events`` count)
        self.rush_events: list[dict] = []
        #: (first tick, bloonset) of his last non-eco wave seen on our track (``rush_on_field``)
        self._field_rush: tuple[int, str] | None = None
        #: (first tick, bloonset) of his waves on our track within STREAM_WINDOW_TICKS (``his_stream``)
        self._his_sends: list[tuple[int, str]] = []
        self._next = 0
        self._rush_tick: int | None = None
        self._seen_field: set[tuple] = set()
        self._seen_his: set[tuple] = set()
        self._prev_obs: Any = None
        self._collect_prev: dict[int, tuple[float, float]] = {}
        self._clicked: dict[int, int] = {}

    def bind_match(self, view: Any, index: int) -> None:
        """The fork base: ``view.state`` (a Match / Rollout in the harness, the loop's importer fork live)."""
        self.view = view
        self.index = int(index)

    def follow_loadout(self, towers: Sequence[str]) -> None:
        """The harness's ``loadout=map``: the generator reads the match's loadout from the Observation anyway."""
        self.cfg = SimpleNamespace(towers=tuple(towers))

    def _tables(self) -> tuple[Any, Any, Any]:
        from bloonsim.search.calibration import Calibration
        from bloonsim.search.candidates import Priors
        from bloonsim.search.opponent_api import load_types

        types = _shared("types", load_types)
        calib = _shared("calib", Calibration.load)
        priors = _shared("priors", Priors.load)
        return types, calib, priors

    def reset(self, info: Any) -> None:
        from bloonsim.search.opponent_api import Belief

        self.info = info
        self._reset_match()
        self.log = _SinkLog(self.log_sink) if self.log_sink is not None else None
        if self.log_sink is not None:  # the log's header: the match ids its readers key on (``live.budgets``: map)
            from bloonsim.search.record import SCHEMA

            try:
                self.log_sink.write({"type": "header", "schema": SCHEMA, "player": self.name,
                                     "match": {"match_id": self.log_match_id, "side": getattr(info, "player", None),
                                               "map": getattr(info, "map_name", None), "seed": self.seed}})
            except Exception as e:  # noqa: BLE001 - a log failure never stops the match
                self._note(f"log header: {type(e).__name__}: {e}")
        if self.gd is None:
            from bloonsim.data.gamedata import load_game_data

            self.gd = load_game_data()
        if self.pool is None and self.workers > 0:
            from bloonsim.fork.pool import executor_for

            self.pool = executor_for(self.workers, self.gd)
        self.types, _calib, _priors = self._tables()
        self.belief = Belief(tuple(self.types))
        if not self.cfg.towers and getattr(info, "my_towers", None):
            self.cfg = SimpleNamespace(towers=tuple(info.my_towers))

    def warm_up(self, obs: Any) -> None:
        """Before the live clock starts: the tables (types, calibration, priors) loaded; no fork, no decision."""
        self._tables()

    # ---- the act ----
    def _fork_state(self) -> Any:
        st = getattr(self.view, "state", None)
        if st is None:
            return None
        return st() if callable(st) else st

    def _events(self, obs: Any) -> bool:
        """Belief update from ``obs`` and whether it holds a decision event."""
        from bloonsim.search.opponent_api import events_from

        me = int(getattr(obs, "player", self.index or 0))
        him = 1 - me
        tick = int(obs.tick)
        if self._rush_tick is not None and tick - self._rush_tick > RUSH_WINDOW_TICKS:
            self._rush_tick = None
        if self.belief is not None:
            try:
                self.belief.update_all(events_from(self._prev_obs, obs, rush_first_spawn=self._rush_tick, gd=self.gd))
            except Exception as e:  # noqa: BLE001 - a belief update never stops the decision (logged)
                self._note(f"t{tick} belief: {type(e).__name__}: {e}")
        event = False
        from bloonsim.economy.sells import ECO_GROUP_SETS

        for row in getattr(obs, "own_field_sends", None) or ():
            key = (int(row[0]), str(row[1]))
            if key not in self._seen_field:
                self._seen_field.add(key)
                self._his_sends.append(key)
                event = True
                if str(row[1]) not in ECO_GROUP_SETS:  # a rush wave of his on our track (not an eco send)
                    # 2026-11-07 (arena_20261107T030143Z: rush_events 0 all match): a new rush opens a rush-event
                    # record (the live loop counts ``player.rush_events``; the search player never appended one)
                    if self._field_rush is None or tick - int(self._field_rush[0]) > FIELD_RUSH_TICKS:
                        self.rush_events.append({"tick": int(row[0]), "bloonset": str(row[1]), "seen": int(tick)})
                    self._field_rush = (int(row[0]), str(row[1]))
        fr = self._field_rush
        self.cache["rush_on_field"] = (f"{fr[1]} at t{fr[0]}" if fr is not None
                                       and tick - int(fr[0]) <= FIELD_RUSH_TICKS else None)
        self._his_sends = [x for x in self._his_sends if tick - x[0] <= STREAM_WINDOW_TICKS]
        self.cache["his_stream"] = his_stream(self._his_sends, tick)
        for s in getattr(getattr(obs, "opponent_board", None), "incoming_sends", None) or ():
            key = (str(getattr(s, "bloonset", "")), int(getattr(s, "queued_tick", 0) or 0))
            if key not in self._seen_his:
                self._seen_his.add(key)
                event = True
        for e in getattr(obs, "events", None) or ():
            k = _kind(e)
            if k == "power_activated" or (k in _HIS_ACTS and getattr(e, "player", None) == him):
                event = True
        self._prev_obs = obs
        return event

    def _bananas(self, obs: Any) -> list[Any]:
        from bloonsim.match.actions import CollectAt

        cols = getattr(getattr(obs, "my_board", None), "collectables", None) or ()
        seen: dict[int, tuple[float, float]] = {}
        clicks: list[tuple[float, float]] = []
        for c in sorted(cols, key=lambda c: (c.expires_in, c.id)):
            seen[c.id] = (c.x, c.y)
            p = self._collect_prev.get(c.id)
            settled = p is not None and math.hypot(c.x - p[0], c.y - p[1]) <= SETTLE_PX
            if not (settled or c.expires_in <= EXPIRY_MARGIN_S):
                continue
            last = self._clicked.get(c.id)
            if last is not None and int(obs.tick) - last < RECLICK_TICKS:
                continue
            self._clicked[c.id] = int(obs.tick)
            if any(math.hypot(c.x - x, c.y - y) <= CLICK_RADIUS for x, y in clicks):
                continue
            clicks.append((c.x, c.y))
        self._collect_prev = seen
        self._clicked = {cid: t for cid, t in self._clicked.items() if cid in seen}
        return [CollectAt(x, y) for x, y in clicks]

    def _step_cost(self, a: Any, prior: Sequence[Any] = ()) -> float:
        """The cash ``a`` takes now (a place / upgrade at the board's price after the ``prior`` places / upgrades
        not on the board yet: a second tier of one tower costs the next tier's price, not the first's again; a send
        at its list price), 0 when it cannot be priced."""
        name = type(a).__name__
        try:
            if name in ("PlaceTower", "UpgradeTower"):
                from bloonsim.analysis.eco import step_cost

                st = self._fork_state()
                if st is None:
                    return 0.0
                me = int(self.index or 0)
                pre = tuple(x for x in prior if type(x).__name__ in ("PlaceTower", "UpgradeTower"))
                if not pre or (name == "UpgradeTower" and not any(
                        type(x).__name__ == "UpgradeTower" and x.tower_id == a.tower_id for x in pre)):
                    return float(step_cost(st, me, (a,), self.gd))
                return float(step_cost(st, me, pre + (a,), self.gd)) - float(step_cost(st, me, pre, self.gd))
            if name == "SendBloons":
                return float(self.gd.send(a.bloonset).cost) * float(self.gd.rules.price_modifier)
        except Exception:  # noqa: BLE001 - an id gone from the board: the match decides
            return 0.0
        return 0.0

    def _due(self, obs: Any) -> list[Any]:
        """The running candidate's rows due at ``obs.tick``, in order; a row the match would refuse now (a send into
        a full queue, a purchase above our cash) holds it and every later row until it fits, at most
        :data:`STALL_TICKS` past its tick (then the rest is dropped and the next decision is free)."""
        from bloonsim.constants import SEND_QUEUE_SIZE

        tick = int(obs.tick)
        # rows submitted but not yet applied (the harness's reaction delay): one result per applied action, in order
        # matched by the result's action (a count-based pop drifted: a row whose result never reached this player's
        # observation kept a cost here for good, and every later purchase read as unaffordable: the defence:tier
        # choices that never landed); a row older than INFLIGHT_TICKS is applied by then
        for r in getattr(obs, "action_results", None) or ():
            a = getattr(r, "action", None)
            j = next((i for i, x in enumerate(self._inflight) if x[2] == a), None)
            if j is not None:
                self._inflight.pop(j)
        self._inflight = [x for x in self._inflight if tick - int(x[3]) <= INFLIGHT_TICKS]
        known = self._known_ids()
        selling = {int(x[2].tower_id) for x in self._inflight if type(x[2]).__name__ == "SellTower"}
        placing = any(type(x[2]).__name__ == "PlaceTower" for x in self._inflight)
        queued = len(getattr(getattr(obs, "opponent_board", None), "incoming_sends", None) or ()) \
            + sum(1 for x in self._inflight if x[1])
        cash = float(getattr(obs.me, "cash", 0.0) or 0.0) - sum(float(x[0]) for x in self._inflight)
        out: list[Any] = []
        issued: list[tuple[float, bool, Any, int]] = []
        rest = list(self._queue)
        placed = False
        while rest and rest[0][0] <= tick:
            t, a = rest[0]
            name = type(a).__name__
            if name == "UseAbility" and ((int(a.tower_id), int(a.slot if a.slot is not None else -1)) in self._ab_block
                                         or not self._ability_usable(a)):
                rest.pop(0)  # used / refused and not yet seen cooling down, or not IDLE: the match would refuse it
                self._dropped([a], "ability not usable")
                continue
            if name in _ID_ROWS and int(getattr(a, "tower_id", -1)) in selling:
                self._note(f"t{tick} tx: dropped {name} of tower {a.tower_id}: its sale is in flight")
                rest.pop(0)
                self._dropped([a], "its tower's sale is in flight")
                continue
            if name in _ID_ROWS and known is not None and int(getattr(a, "tower_id", -1)) not in known:
                # a tower id not on our board: a placement still in flight (the row waits for the board, at most
                # STALL_TICKS; the native pool refuses an unknown id, and an upgrade of one in a tick with a
                # placement aborts the pool) or a tower gone (no placement pending: dropped now)
                if (placed or placing) and tick - t <= STALL_TICKS:
                    break
                self._note(f"t{tick} tx: dropped {name} of tower {getattr(a, 'tower_id', '?')}: not on the board")
                rest.pop(0)
                self._dropped([a], "its tower is not on the board")
                continue
            send = name == "SendBloons"
            # priced after the places / upgrades in flight and the ones issued above (a second tier of one tower:
            # its own price; the first tier's price again let the match refuse it, INSUFFICIENT_CASH)
            cost = self._step_cost(a, [x[2] for x in self._inflight] + out)
            if (send and queued >= SEND_QUEUE_SIZE) or cost > cash + 1e-6:
                if tick - t > STALL_TICKS:
                    self._note(f"t{tick} tx: dropped {len(rest)} rows of "
                               f"{getattr(getattr(self._running, 'candidate', None), 'id', '?')} "
                               f"({type(a).__name__} unaffordable or the send queue full for {tick - t} ticks)")
                    self._dropped([x for _t, x in rest], f"stalled {tick - t} ticks")
                    rest = []
                break
            rest.pop(0)
            out.append(a)
            issued.append((cost, send, a, tick))
            cash -= cost
            queued += int(send)
            placed = placed or name == "PlaceTower"
            if name == "UseAbility":
                self._ab_block.add((int(a.tower_id), int(a.slot if a.slot is not None else -1)))
            if name == "SellTower":
                selling.add(int(a.tower_id))
        self._queue = rest
        if not self._queue:
            self._running = None
        self._inflight += issued
        return out

    def _dropped(self, actions: Sequence[Any], why: str) -> None:
        """Queued rows :meth:`_due` dropped without issuing them (they never run). The root player keeps no memory
        of its actions, so nothing to undo here; ``decision_core.player.TablesPlayer`` tells its core."""

    def _ability_usable(self, a: Any) -> bool:
        from bloonsim.search.moves import ability_usable

        st = self._fork_state()
        return st is None or a.slot is None or ability_usable(st, int(self.index or 0), int(a.tower_id), int(a.slot))

    def _known_ids(self) -> set[int] | None:
        """Our tower ids on the match board now (None: no board to read: nothing is held on it)."""
        st = self._fork_state()
        if st is None:
            return None
        try:
            return {int(i) for i in st.sides[int(self.index or 0)].towers}
        except Exception:  # noqa: BLE001 - a stand-in state
            return None

    def _placements_seen(self, obs: Any) -> None:
        """A placement the game refused as invalid (a spot under the HUD, off the map's grid) marks its spot bad for
        the match (``bad_spots`` in the cache: ``moves.can_place`` skips it, the generators take the next spot)."""
        me = int(getattr(obs, "player", self.index or 0))
        for r in getattr(obs, "action_results", None) or ():
            a = getattr(r, "action", None)
            if type(a).__name__ != "PlaceTower" or bool(getattr(r, "accepted", True)) \
                    or int(getattr(r, "player", me)) != me:
                continue
            why = str(getattr(r, "reason", "") or "")
            if "cash" in why:  # an unaffordable placement is no bad spot
                continue
            self._bad_spots.add((str(a.tower), round(float(a.x), 1), round(float(a.y), 1)))
        self.cache["bad_spots"] = frozenset(self._bad_spots)

    def _abilities_seen(self, obs: Any) -> None:
        """Refused abilities join the block; a blocked ability leaves it once the observation shows it cooling
        down (it really fired: ready again later) or its tower is gone."""
        me = int(getattr(obs, "player", self.index or 0))
        for r in getattr(obs, "action_results", None) or ():
            a = getattr(r, "action", None)
            if type(a).__name__ == "UseAbility" and not bool(getattr(r, "accepted", True)) \
                    and int(getattr(r, "player", me)) == me:
                self._ab_block.add((int(a.tower_id), int(a.slot if a.slot is not None else -1)))
        if self._ab_block:
            views = {int(t.id): t for t in (getattr(getattr(obs, "my_board", None), "towers", None) or ())}
            for tid, slot in list(self._ab_block):
                tv = views.get(tid)
                rows = () if tv is None else (getattr(tv, "ability_ready", ()) or ())
                if tv is None or any(float(left) > 0.0 for s, left in rows if slot < 0 or int(s) == slot):
                    self._ab_block.discard((tid, slot))
        self.cache["ability_block"] = frozenset(self._ab_block)

    def _queued_cost(self) -> float:
        from bloonsim.analysis.eco import step_cost

        acts = [a for _t, a in self._queue if type(a).__name__ in ("PlaceTower", "UpgradeTower")]
        sends = [a for _t, a in self._queue if type(a).__name__ == "SendBloons"]
        cost = 0.0
        st = self._fork_state()
        if acts and st is not None:
            try:
                cost += float(step_cost(st, int(self.index or 0), tuple(acts), self.gd))
            except Exception:  # noqa: BLE001 - an id gone from the board: not counted
                pass
        for s in sends:
            try:
                cost += float(self.gd.send(s.bloonset).cost) * float(self.gd.rules.price_modifier)
            except Exception:  # noqa: BLE001
                pass
        return cost

    def act(self, obs: Any, urgent: bool = False) -> Sequence[Any]:
        if self.info is None:
            raise RuntimeError("RootPlayer.act called before reset")
        tick = int(obs.tick)
        self.transaction = None
        self.tx_cancel = None
        out: list[Any] = self._bananas(obs)
        event = self._events(obs) or bool(urgent)
        if bool(getattr(obs, "match_over", False)):
            return out
        self._abilities_seen(obs)
        self._placements_seen(obs)
        busy = bool(self._queue)
        if tick >= self._next or event:
            out += self._decide(obs, busy=busy)
        if self.own_schedule:
            out += self._due(obs)  # its rows join ``_inflight`` with the cost they were checked at
        return out

    def _decide(self, obs: Any, *, busy: bool) -> list[Any]:
        from bloonsim.search import root
        from bloonsim.search.candidates import SearchContext

        tick = int(obs.tick)
        late = int(getattr(obs, "round", 0) or 0) >= LATE_ROUND
        self._next = tick + (max(self.period_ticks, LATE_PERIOD_TICKS) if late else self.period_ticks)
        state = self._fork_state()
        if state is None:
            self._note(f"t{tick} search: no fork base (unbound player): hold")
            return []
        me = int(getattr(obs, "player", self.index or 0))
        types, calib, priors = self._tables()
        # 2026-11-09: the decision reads every dollar even while a transaction runs: under a threat it pre-empts the
        # running one (below), otherwise its choice waits behind it as before (the queued rows keep their cash)
        free = float(obs.me.cash or 0.0)
        ctx = SearchContext.from_obs(obs, state, self.gd, me, seed=self.seed, free=max(0.0, free),
                                     budget_forks=int(self.budget.forks), wall_s=float(self.budget.wall_s),
                                     cache=self.cache)
        try:
            d = root.decide(ctx, self.belief, self.pool, state=self.state, types=types, calib=calib, priors=priors,
                            budget=self.budget)
        except Exception as e:  # noqa: BLE001 - a failed decision holds (logged); the match goes on
            self._note(f"t{tick} search: error {type(e).__name__}: {e}")
            return []
        self.decisions += 1
        self.last_decision = d
        self.lines = tuple(d.lines)
        self._log(d)
        c = d.chosen.candidate if d.chosen is not None else None
        threat = (d.record or {}).get("threat") or {}
        if busy and self.own_schedule and threat.get("on") and d.how not in ("lethal", "p3"):
            # 2026-11-09: a threat pre-empts the running transaction (its cash goes to the answer this decision
            # chose; a hold frees it for the next)
            prev = getattr(getattr(self._running, "candidate", None), "id", "?")
            self._note(f"t{tick} tx: cancel {prev} threat ({threat.get('why')}) for "
                       f"{c.id if c is not None else 'hold'}")
            self.tx_cancel = "threat"
            self._queue, self._running, busy = [], None, False
        if c is None or c.kind == "hold" or d.transaction is None:
            return []
        if not self.own_schedule:  # live: the loop's Runner holds it behind a running one, or cancels on a flip
            self.transaction = d.transaction
            if d.how in ("lethal", "p3"):
                self.tx_cancel = "p1_flip" if d.how == "lethal" else "p3_flip"
            elif threat.get("on"):
                self.tx_cancel = "threat"
            if c.plan is not None and getattr(c.plan, "first_spawn_tick", None) is not None:
                self._rush_tick = int(c.plan.first_spawn_tick)
            return [a for _o, a in d.commit]
        if busy:
            prev = getattr(getattr(self._running, "candidate", None), "id", "?")
            if d.how in ("lethal", "p3"):
                self.tx_cancel = "p1_flip" if d.how == "lethal" else "p3_flip"
                self._note(f"t{tick} tx: cancel {prev} {self.tx_cancel} for {c.id}")
                self._queue = []
            else:
                self._note(f"t{tick} tx: held {d.transaction.id} behind running {prev}")
                return []
        self.transaction = d.transaction
        if c.plan is not None and getattr(c.plan, "first_spawn_tick", None) is not None:
            self._rush_tick = int(c.plan.first_spawn_tick)
        self._running = d.chosen
        # arena_20261107T000608Z: only the committed rows (root.committed); the later ones are the next decision's
        self._queue = sorted(((tick + int(o), a) for o, a in d.commit), key=lambda x: x[0])
        return []

    # ---- logs ----
    def _note(self, msg: str) -> None:
        if len(self.notes) < 500:
            self.notes.append(msg)

    def _log(self, d: Any) -> None:
        if self.log_sink is not None:
            try:
                self.log_sink.write(dict(d.record))
                if self.log is not None:
                    self.log.n_decisions += 1
            except Exception as e:  # noqa: BLE001 - a log failure never stops the match
                self._note(f"log: {type(e).__name__}: {e}")
        if self.echo is not None:
            for line in d.lines:
                self.echo(line)

    def report(self) -> dict[str, Any]:
        d = self.last_decision
        return {"decisions": int(self.decisions), "last": None if d is None else d.record.get("chosen"),
                "notes": list(self.notes[-20:])}

    def eval_report(self) -> dict[str, Any]:
        return {"search": self.report()}


# ------------------------------------------------------------------------------------------------------------------
# factories
# ------------------------------------------------------------------------------------------------------------------

def make_root_player(gd: Any, index: int, info: Any, *, workers: int = 8, clock: Any = None, pool: Any = None,
                     log_sink: Any = None, match_id: str | None = None, seed: int | None = None,
                     echo: Callable[[str], None] | None = print, budget: Budget | None = None) -> Any:
    """The live loop's player: a :class:`RootPlayer` (forks on ``pool``, else ``workers`` spawn workers; 0 =
    in-process; the root's transaction goes to the loop's Runner, ``own_schedule`` off) wrapped in a
    ``live.loop.LivePlayer`` bound to the loop's match view and reset with ``info``."""
    import time

    from bloonsim.live.loop import DeadlineForks, LivePlayer

    if pool is None:
        from bloonsim.fork.pool import executor_for

        pool = executor_for(int(workers), gd)
    forks = DeadlineForks(pool, clock or time.monotonic)
    p = RootPlayer(gd, workers=int(workers), pool=forks, log_sink=log_sink, seed=int(seed or 1), echo=echo,
                   budget=budget, own_schedule=False)
    p.log_match_id = match_id
    lp = LivePlayer(p, index, forks)
    lp.echo = echo
    lp.reset(info)
    return lp


def factory(spec: Any, gd: Any) -> RootPlayer:
    """``match.pool.PlayerSpec.factory = "bloonsim.search.player:factory"``: ``spec.params`` ``workers``, ``seed``,
    ``forks`` / ``wall_s`` (the decision budget), ``period`` (decision period ticks)."""
    p = dict(getattr(spec, "params", ()) or ())
    b = Budget(forks=int(p.get("forks", Budget.forks)), wall_s=float(p.get("wall_s", Budget.wall_s)))
    towers = tuple(str(p["towers"]).split("+")) if p.get("towers") else ()
    return RootPlayer(gd, workers=int(p.get("workers", 0)), seed=int(p.get("seed", 1)), budget=b,
                      period_ticks=int(p.get("period", PERIOD_TICKS)), towers=towers)


__all__ = ["PERIOD_TICKS", "RootPlayer", "factory", "make_root_player"]
