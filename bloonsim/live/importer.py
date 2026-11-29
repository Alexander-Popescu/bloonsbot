"""Import the client's memory snapshot into an engine ``MatchState``.  [IO]

One importer serves the Observation and the finders: :func:`bloonsim.live.memobs.build_observation_from_snapshot`
runs the engine's own ``match.observation.build_observation`` on the imported state, and :meth:`Importer.fork` hands
the finders a clone of the same state (the live fork base).

* :func:`state_from_frame` imports one snapshot into a fresh state (no history).
* :class:`Importer` imports a stream of snapshots into one persistent state (updated in place; towers are created
  once and upgraded as their tiers rise) and keeps what a single frame does not hold:

  - **tick numbering**: ``ms.tick = frame.tick - offset + 1`` (the engine's numbering: belief payouts,
    ``next_income_in`` and ``own_field_sends`` ticks line up with the headless engine); ``LiveContext.offset`` from
    the round-1 alignment of ``trace.diff`` for a recorded trace, else estimated live (:class:`TickAligner`);
  - **events**: the engine events a player would see, synthesised from the deltas between consecutive frames (see
    :meth:`Importer._events`); in particular **SEND_STARTED** for ``Observation.own_field_sends``: a sent wave
    (CRoundManager+0x48 queue, identified by its wave id) that becomes the queue head. Its ``starts_tick`` comes from
    its timer state: ``n`` = timer increments since the fresh ``-step`` (``observation._head_ticks`` / the fresh
    recurrence); ``n == 0`` (promoted, not ticked yet) -> ``starts_tick = T``, event tick ``T - 1`` (the step in
    which the previous head spawned its last bloon); ``n >= 1`` -> ``starts_tick = T - n``, event tick
    ``starts_tick`` for a wave that arrived into an empty queue, ``starts_tick - 1`` for one seen queued behind a
    head before. ``T`` = the frame's engine tick. SEND_QUEUED when a new wave id appears in a queue, TOWER_PLACED /
    UPGRADED / SOLD, TARGETING_CHANGED, POWER_ACTIVATED (tracker ``uses`` rising), ROUND_STARTED (round number
    rising), LIVES_LOST (lives falling on a field that is not a mirror: ``match.client.is_mirror``). Event tick = ``T - 1``, the step that produced the frame;
  - **upgrade order**: tiers rise one at a time between frames, so the purchase sequence is known (path 0 first for
    a tower first seen with tiers on both paths);
  - **send identity**: a wave's bloonset from its bloon type, its count when first seen and its spacing
    (``trace.inputs._find_send``);
  - **natural / sent bloons**, tracked from the spawns seen;
  - **the round's completion**: exact from the v6 frame's ``round_end`` (CGame+0xe17); on a v1-v5 trace approximated
    from the natural bloons tracked (:meth:`Importer._round_completion`);
  - **net ticks**: the opponent cash / income age per mirror slot, exact from the v6 ``nettick`` records (the
    recorder's ``HandleGameNetTick`` hook), else detected from the mirror's cash / income changes (an upper bound,
    :meth:`Importer._net_tick`); :meth:`Importer.mirror_latency_s` from the records' ``ping`` / sender clock. The
    Observation's opponent cash / income (``synced_opponent_*``, NET_SYNCED) are the last net tick's raw values
    (:attr:`Importer.net_synced`: the record's, or the mirror's in the frame of the detected net tick), not the
    mirror's current values: the decision layer adds the payouts since the value changed, which the mirror's own
    income timer already paid (counted twice otherwise).

  - **pickups** ([live-collect]): every ``CCollectableTask`` record of a field (class from the trace's class table,
    else :data:`PICKUP_VTABLES`) is an engine ``CollectableState`` in ``side.tasks`` (kind ``collectable``, so
    ``Observation.my_board / opponent_board.collectables`` are built by the engine's own ``_collectable_views``, the
    sim's contract): position side-local (``ctx.xy``), owner = the field's player, owner tower = the record's
    ``owner_tower_id`` through the tower map, one id per pickup for its whole life (:data:`PICKUP_ID_BASE` + n;
    a task pointer seen again after its record was dead or gone is a new pickup). The recorder reads neither the
    pickup's money (+0x1e8) nor its elapsed (+0x268): ``value`` is the expected value of the owner tower's
    Collectable task (``trunc(lerp(MoneyRange + round x MoneyRangeIncreasePerRound, 0.5) x CollectableIncomeMul)``,
    0 without a known owner), ``elapsed`` = ``(T - T_first) x DT`` from the first frame that listed it (exact for
    contiguous frames: a farm pickup is added during the TASKS pass and first processed next tick; a pickup already
    there at a cold start counts from then), ``duration`` = the task's ``Duration`` (the ctor's -1 without one;
    15 s when the owner tower is unknown). Dead records are not listed (the engine drops dead tasks at the end of
    the tick).

Everything the recorder does not capture is listed in ``memstate.FIELD_TABLE`` / ``RECORDER_GAPS``; the fork drops
the projectiles :meth:`Importer._projectiles` does not import (its docstring: the rule, what is and is not taken
from the record; a Bloonchipper grab: :meth:`Importer._put_grabs`), every other live task, the statuses :meth:`Importer._statuses` does
not list (it imports Camo / Regen, a popped bloon's MultiLayerDamage, ShredBloon, MoveOnCurve, Glue and Ice),
and collectables (the imported pickups carry no task-tree reference
for the fast core; a fork's player does not collect).
"""

from __future__ import annotations

import math
import statistics
from collections import deque
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Iterable

from bloonsim.constants import BLOON_TYPE_FLAGS, DT, REGROW_INTERVAL_S, STATUS_FLAGS, TARGET_MODE_FLAGS
from bloonsim.f32 import f32
from bloonsim.trace import format as F

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.live.memstate import LiveSnapshot
    from bloonsim.match.config import MatchConfig
    from bloonsim.match.state import MatchState
    from bloonsim.trace.reader import Frame
    from bloonsim.trace.view import Names

_BLOON_BY_FLAG = {v: k for k, v in BLOON_TYPE_FLAGS.items()}
_MODE_BY_FLAG = {v: k for k, v in TARGET_MODE_FLAGS.items()}
_CAMO = STATUS_FLAGS["Camo"]
_REGEN = STATUS_FLAGS["Regen"]
_MLD = STATUS_FLAGS["MultiLayerDamage"]
_DR = STATUS_FLAGS["DiminishingReturns"]
#: the Glue / Ice statuses Importer._statuses imports from the applying tower's task
_SLOW_BITS = frozenset(STATUS_FLAGS[n] for n in ("Glue", "StrongGlueTop", "StrongGlueBottom", "Ice", "Slow",
                                                 "Permafrost"))
#: distance along the route under which a new bloon counts as freshly spawned (natural or sent), not a child
SPAWN_DISTANCE = 30.0
#: track distance within which a new bloon of a child type of a bloon popped in the previous frame is its child
CHILD_DISTANCE = 15.0
#: :meth:`Importer.mirror_latency_s`: the median over this many most recent net-tick samples
LATENCY_SAMPLES = 8
#: [W2] the payout lags (ticks) :meth:`Importer.cash_estimate` chooses from, per match, by the summed error against
#: the net-tick values (each error capped at :data:`CASH_LAG_CAP` $ so one bank withdrawal does not decide it)
CASH_LAGS = (0, 30, 60, 90, 120, 150, 180)
CASH_LAG_CAP = 600.0
CASH_LAG_DECAY = 0.8
#: [live-collect] the unslid vtables of the pickup task classes in the 6.24 binary, as the recorder's class records
#: name them in every recorded trace (btdb_20261017_030424, btdb_20261021_120854, btdb_20261103_153445). The live
#: context's class table is read at match start, before the first pickup exists, and the recorder writes a class
#: record on first sight (``recorder.cpp`` ``ensure_class``), so a live importer may not know the name yet
PICKUP_TASK = "CCollectableTask"
PICKUP_VTABLES: dict[int, str] = {0x100C1E8E0: "16CCollectableTask", 0x100C1EB50: "23CCollectCollectableTask"}
#: first engine id of the imported pickups (above every client id: the Observation's id stays the pickup's for its
#: whole life, the decision layer tracks pickups between decisions by it)
PICKUP_ID_BASE = 1 << 32
#: a pickup's lifetime when its owner tower's Collectable task is not found (the farm's ``Duration``)
PICKUP_DURATION_S = 15.0


def _nan(v: Any) -> bool:
    return v is None or (isinstance(v, float) and v != v)


# ------------------------------------------------------------------------------------------------------------------
# context
# ------------------------------------------------------------------------------------------------------------------
@dataclass
class LiveContext:
    """What stays fixed during a match: game data, the engine config (map, sides, loadouts, mode, ruleset), which
    slot is ours, the name tables and the coordinate transform of the recorder, and the tick offset.

    ``local_slot``: our slot (``match.local_slot``); -1 for a spectator (both fields mirrors). ``offset``: frame tick
    ``t`` -> engine tick ``t - offset + 1`` (None: estimated by :class:`TickAligner`). ``rects``: the CMap rects
    ``(x0, x1, y0, y1)`` per slot (None or degenerate: coordinates are already side-local, e.g. a sim export).
    ``path_index_is_route``: the frames' ``bloon.path_index`` is the route's start node (sim exports) rather than the
    recorder's order of first sight (real traces). ``net_hook``: the recorder hooks ``HandleGameNetTick`` (format v6:
    every net tick is a ``nettick`` record), so a mirror's net ticks come from the records only and the importer's own
    detection (:meth:`Importer._net_tick`) is off from the first frame."""

    gd: "GameData"
    config: "MatchConfig"
    names: "Names"
    local_slot: int = -1
    offset: int | None = None
    rects: list[tuple[float, float, float, float]] | None = None
    path_index_is_route: bool = False
    notes: list[str] = field(default_factory=list)
    net_hook: bool = False

    @property
    def spectator(self) -> bool:
        return bool(self.config.spectator)

    def xy(self, slot: int, x: float, y: float) -> tuple[float, float]:
        """Recorder (screen) -> side-local, float32 (exact for the 1:1 rects of a 512x384 client)."""
        if self.rects is None:
            return f32(x), f32(y)
        a, b, c, d = self.rects[slot]
        if not (b > a and d > c):
            return f32(x), f32(y)
        sx, sy = 240.0 / (b - a), 320.0 / (d - c)
        lx = f32(f32(x) - f32(a)) if sx == 1.0 else f32((x - a) * sx)
        ly = f32(f32(y) - f32(c)) if sy == 1.0 else f32((y - c) * sy)
        return lx, ly

    @classmethod
    def from_trace_context(cls, tc: Any, *, local_slot: int | None = None) -> "LiveContext":
        """From :func:`bloonsim.trace.dataset.open_context` (the configuration ``trace.diff`` uses for the trace)."""
        from bloonsim.trace import diff as D
        from bloonsim.trace.view import Names

        tr = tc.trace
        m = tr.match or {}
        rects = D._rects(m) if D.rect_usable(m) else None
        ls = int(m.get("local_slot", -1)) if local_slot is None else int(local_slot)
        src = str((tr.header.get("match") or {}).get("source", ""))
        return cls(gd=tc.gd, config=tc.config, names=Names.of_trace(tr), local_slot=ls, offset=int(tc.offset),
                   rects=rects, path_index_is_route=(src == "bloonsim"), notes=list(tc.notes),
                   net_hook=int(getattr(tr, "version", 1)) >= 6)


class TickAligner:
    """Live tick offset (engine tick = frame tick - offset + 1) when no recorded alignment exists.

    Before round 1 the local slot's income timer (``CPlayerGameController+0x10``, f32 sum of dt since the match
    started; the first payout comes at about the round-1 start, ES §2.3) counts the ticks run: ``offset = t -
    round(timer / DT) + 1`` (``trace.diff.sandbox_offset``). Once round 1 is seen at frame ``t1``, the offset is
    ``t1 - s1`` with ``s1`` the engine's round-1 frame for the config (``trace.diff.sim_round_start_tick``), the
    alignment ``trace.diff`` uses; it is final from then on."""

    def __init__(self, config: "MatchConfig", gd: "GameData", local_slot: int) -> None:
        self.config, self.gd, self.local_slot = config, gd, local_slot
        self.offset: int | None = None
        self.final = False
        self._s1: int | None = None

    def feed(self, snap: "LiveSnapshot") -> int | None:
        if self.final:
            return self.offset
        slot = self.local_slot if self.local_slot in (0, 1) else 0
        fr = snap.frames.get(slot)
        if fr is None:
            return self.offset
        if fr.round is not None and int(fr.round.get("round", 0)) >= 1:
            if self._s1 is None:
                import dataclasses

                from bloonsim.trace.diff import sim_round_start_tick

                self._s1 = sim_round_start_tick(dataclasses.replace(self.config, spectator=False), self.gd)
            if self._s1 is not None:
                self.offset = int(fr.tick) - int(self._s1)
                self.final = True
                return self.offset
        it = (fr.player or {}).get("income_timer")
        if self.offset is None and not _nan(it):
            self.offset = int(fr.tick - round(float(it) / float(DT)) + 1)
        return self.offset


# ------------------------------------------------------------------------------------------------------------------
# routes
# ------------------------------------------------------------------------------------------------------------------
class RouteResolver:
    """Recorder ``path_index`` -> the side's route key (start node). The recorder numbers path objects in the order
    it first sees them, so a real trace's index is resolved by geometry: the route whose point at the bloon's
    distance is nearest to its position (kept once unique among the routes within 0.05 px)."""

    def __init__(self, ctx: LiveContext) -> None:
        from bloonsim.engine.paths import side_routes

        unk = ctx.config.unknowns
        self.routes = [side_routes(ctx.gd, ctx.config.map_name, ctx.config.map_sides[s], unk.link_flag_underground_bit,
                                   underground_span=unk.underground_span) for s in (0, 1)]
        self.direct = ctx.path_index_is_route
        self.cache: dict[tuple[int, int], int] = {}
        self.cands: dict[tuple[int, int], set[int]] = {}

    def resolve(self, slot: int, path_index: int, distance: float, x: float, y: float) -> int:
        rs = self.routes[slot]
        if self.direct and int(path_index) in rs:
            return int(path_index)
        key = (slot, int(path_index))
        hit = self.cache.get(key)
        if hit is not None:
            return hit
        errs = {}
        for k, r in rs.items():
            if distance > r.length + 1e-3:
                continue
            px, py = r.position_at(float(distance))
            errs[k] = math.hypot(px - x, py - y)
        if not errs:
            return next(iter(rs)) if rs else 0
        best = min(errs, key=lambda k: errs[k])
        near = {k for k, e in errs.items() if e <= errs[best] + 0.05}
        prev = self.cands.get(key)
        near = near & prev if prev else near
        if not near:
            near = {best}
        self.cands[key] = near
        if len(near) == 1:
            self.cache[key] = next(iter(near))
            return self.cache[key]
        return best if best in near else min(near)


# ------------------------------------------------------------------------------------------------------------------
# send waves
# ------------------------------------------------------------------------------------------------------------------
@dataclass
class _WaveTrack:
    key: tuple[str, int]
    bloonset: str
    quantity: int
    first_seen: int  # engine tick of the first frame holding it
    queued_tick: int
    was_behind: bool = False  # seen queued behind another wave
    started: bool = False


def wave_key(w: dict[str, Any]) -> tuple[str, int]:
    """[spec-waves] the wave id (the game reuses a finished wave's memory: the pointer is no identity)."""
    return ("id", int(w["id"])) if w.get("id") else ("ptr", int(w.get("ptr") or 0))


def fresh_increments(step: float, quantity: int, remaining: int, timer: float, raw_interval: float | None = None,
                     limit: int = 200_000, eps: float = 2e-6) -> int | None:
    """Timer increments since a fresh sent wave (the ``CBloonWave::Process`` recurrence without interval modifiers:
    ``timer += dt``; ``timer >= step`` spawns one bloon and subtracts ``step``); None when ``(remaining, timer)`` is
    not on it. The game starts the timer at ``-Interval`` (the raw SWaveInfo value, ES §8.3: -0.06 for 0.06) and the
    engine at ``-step`` (``step = (q x Interval) / q``, a float32 ulp away), so both starts are tried and the timer
    matches within ``eps``."""
    starts = [f32(-step)]
    if raw_interval is not None and f32(-raw_interval) != starts[0]:
        starts.insert(0, f32(-raw_interval))
    for t0 in starts:
        t, rem = t0, int(quantity)
        for k in range(limit):
            if rem == int(remaining) and abs(t - timer) <= eps:
                return k
            if rem < int(remaining) or rem <= 0:
                break
            t = f32(t + DT)
            if t >= step:
                t = f32(t - step)
                rem -= 1
    return None


# ------------------------------------------------------------------------------------------------------------------
# the importer
# ------------------------------------------------------------------------------------------------------------------
class Importer:
    """Incremental import of a snapshot stream into one persistent ``MatchState`` (see the module docstring).

    ``update(snap)`` returns the state (the same object, updated in place); ``fork()`` a clone for the finders.
    ``action_results`` (own results from the live executor) are appended with :meth:`note_results`."""

    def __init__(self, ctx: LiveContext, *, events: bool = True) -> None:
        from bloonsim.match.match import new_state

        self.ctx = ctx
        self.gd = ctx.gd
        self.ms = new_state(ctx.config, ctx.gd)
        self.ms.events.events.clear()
        self.synth_events = events
        self.routes = RouteResolver(ctx)
        self.aligner = None if ctx.offset is not None else TickAligner(ctx.config, ctx.gd, ctx.local_slot)
        self.tower_ids: list[dict[int, int]] = [{}, {}]  # game tower id -> engine tower id
        self.aircraft_ids: list[dict[int, int]] = [{}, {}]  # game aircraft id -> engine aircraft id (_aircraft)
        #: projectile record id -> [distance travelled, frames seen], None when first seen in flight (_track_projectiles)
        self.proj_track: list[dict[int, list[float] | None]] = [{}, {}]
        #: the last fork's projectile records per field: "imported" or the reason each was dropped (_projectiles)
        self.proj_counts: list[dict[str, int]] = [{}, {}]
        self.removed_ids: list[dict[int, int]] = [{}, {}]  # towers removed by the current frame (game -> engine id)
        #: [fork-subtowers] CreateTower sub-towers' TowerLifetime: engine id -> (seconds left, engine tick)
        self.sub_life: list[dict[int, tuple[float, int]]] = [{}, {}]
        #: [fork-subtowers] what Importer.fork dropped (side, engine tower id) -> reason, noted once each
        self.fork_dropped: dict[tuple[int, int], str] = {}
        self.waves: list[dict[tuple[str, int], _WaveTrack]] = [{}, {}]
        self.head: list[tuple[str, int] | None] = [None, None]
        self.prev: dict[int, "Frame"] = {}
        self.sent_ids: list[set[int]] = [set(), set()]
        #: per field: regrow bloon id -> (its Regen type history, ``BloonTable.regrow_history``; its regrow timer),
        #: tracked from the spawns seen (:meth:`_bloons`)
        self.regrow_ids: list[dict[int, tuple[tuple[int, ...], float]]] = [{}, {}]
        self.regrow_unknown = 0  # regrow bloons first seen with no spawn and no parent (no history: they never regrow)
        self.grabbed: list[set[int]] = [set(), set()]  # bloon ids seen with BloonChipperSuck (a chipper's store)
        self.grab_origin: list[dict[int, tuple[float, float]]] = [{}, {}]  # grab task id -> its first frame's px/py
        self.natural_ids: list[dict[int, int]] = [{}, {}]  # natural top-level bloon id -> type flag at spawn
        self.round_start_tick: dict[int, int] = {}
        self.completed: list[int] = [-1, -1]  # round whose completion was seen, per field
        self.net_seen: list[int | None] = [None, None]  # engine tick of the last detected net tick, per mirror slot
        #: v6 ``nettick`` records: per mirror slot the ``source`` of the last one applied (0 hook, 1 detected by the
        #: recorder; None: no record, the age is the importer's own detection), the count and the last record
        self.net_source: list[int | None] = [None, None]
        self.net_records: list[int] = [0, 0]
        self.net_last: list[dict[str, Any] | None] = [None, None]
        #: per mirror slot, ``(cash, income)`` of its last net tick: the raw ``CGameNetTickMessage`` values (the
        #: engine's ``PlayerState.synced_opponent_cash / income``, NET_SYNCED), from the record (v6) or the mirror's
        #: values in the frame of the detected net tick (v1-v5); None before the first one
        self.net_synced: list[tuple[float, float] | None] = [None, None]
        self._net_pending: list[dict[str, Any]] = []  # records attached before the frame that shows them
        self._lat_ping: deque[float] = deque(maxlen=LATENCY_SAMPLES)
        self._lat_clock: deque[float] = deque(maxlen=LATENCY_SAMPLES)
        self.skipped_towers: set[str] = set()
        #: [live-collect] per field: task pointer -> (the pickup's CollectableState, engine tick of its first frame)
        self.pickups: list[dict[int, tuple[Any, int]]] = [{}, {}]
        #: [W2] per field: (engine tick, expected value) of every pickup collected (gone before its duration)
        self.collected: list[list[tuple[int, float]]] = [[], []]
        #: [W2] per mirror slot: (engine tick, amount) of every payout of the mirror's income timer
        self.payouts: list[list[tuple[int, float]]] = [[], []]
        #: [W2] per mirror slot: the payout lag :meth:`cash_estimate` uses (ticks) and each candidate's summed error
        self.cash_lag: list[int] = [0, 0]
        from bloonsim.economy.ledger import BankLedger

        #: [W2 fix 4] per field: the bank balance model (:meth:`_banks`)
        self.banks: list[Any] = [BankLedger(), BankLedger()]
        self._lag_err: list[list[float]] = [[0.0] * len(CASH_LAGS), [0.0] * len(CASH_LAGS)]
        self._pickup_n = 0
        #: per field: waiting CRandomFireTask ptr -> (owner game id, owner RNG at its first frame, engine tick)
        self.rfires: list[dict[int, tuple[int, int | None, int]]] = [{}, {}]
        self._pickup_params: dict[tuple[str, tuple[int, ...]], dict[str, Any] | None] = {}
        self._ev_mark = 0  # index of this update's first event (_emit)
        self.n = 0
        self.tick: int | None = None

    # ---- public -------------------------------------------------------------------------------------------------
    @property
    def offset(self) -> int | None:
        return self.ctx.offset if self.ctx.offset is not None else (self.aligner.offset if self.aligner else None)

    def engine_tick(self, frame_tick: int) -> int:
        off = self.offset
        return int(frame_tick) - (0 if off is None else int(off)) + 1

    def note_results(self, results: Iterable[Any]) -> None:
        results = list(results)
        self.ms.action_results.extend(results)
        for r in results:  # [W2 fix 4] our own withdrawal empties the modelled balance
            a = getattr(r, "action", None)
            if type(a).__name__ == "WithdrawBank" and bool(getattr(r, "accepted", getattr(r, "status", "") == "ok")):
                p = getattr(r, "player", self.ctx.local_slot)
                if p in (0, 1):
                    self.banks[p].withdrawn(int(a.tower_id))

    def _banks(self, s: int) -> None:
        """[W2 belief fix 4] The bank balances of field ``s`` by model (the recorder reads no balance): the
        :class:`economy.ledger.BankLedger` over its x-3+ farms from their tiers and the round (deposits for every
        round a tower was a bank from its start, interest at each round start, both capped at MaxMoney; a lower
        bound: a withdrawal of the opponent is not visible, ours empties it, :meth:`note_results`), written to each
        bank's ``TowerState.bank`` (``balance`` / ``max_money`` / ``interest_multiplier``), so the fork base, the
        value features (``plan/value.py`` reads ``t.bank.balance``) and ``read_side`` see it."""
        from bloonsim.economy.ledger import bank_interest, bank_params
        from bloonsim.engine.collectables import BankState

        side = self.ms.sides[s]
        farms = [(t.id, t.type_name, t.p1, t.p2) for t in side.towers.values()
                 if t.kind == "tower" and t.type_name == "BananaFarm" and int(t.p2) >= 3]
        led = self.banks[s]
        if not farms and not led.balances:
            return
        try:
            led.update(self.gd, farms, int(side.round.round))
        except Exception:  # noqa: BLE001 - tier data the ledger cannot read: no balances
            return
        for tid, bal in led.balances.items():
            t = side.towers.get(tid)
            if t is None:
                continue
            if t.bank is None:
                t.bank = BankState()
            try:
                _dep, cap, _ic = bank_params(self.gd, t.type_name, int(t.p1), int(t.p2))
                t.bank.max_money = float(cap)
                t.bank.interest_multiplier = float(bank_interest(self.gd, t.type_name, int(t.p1), int(t.p2)))
            except Exception:  # noqa: BLE001
                pass
            t.bank.balance = float(bal)

    def update(self, snap: "LiveSnapshot") -> "MatchState":
        from bloonsim.engine.phases import StepContext

        if self.aligner is not None:
            before = self.aligner.offset
            self.aligner.feed(snap)
            if before is not None and self.aligner.offset != before:
                # the round-1 alignment replaced the income-timer estimate (Training delays round 1: 2 -> 552 on
                # btdb_20261017_163257; equal in a match whose round 1 starts on the standard timer)
                self.ctx.notes.append(f"tick offset {before} -> {self.aligner.offset} at frame {snap.tick}")
        ms = self.ms
        T = self.engine_tick(snap.tick)
        ms.tick = T
        ctx = StepContext(ms=ms, gd=self.gd, tick=T - 1)
        frames = snap.frames
        lag_pre = self._lag_candidates()
        self._net_records(frames, int(snap.tick))
        for s in (0, 1):
            fr = frames.get(s)
            if fr is None:
                continue
            self._player(s, fr)
        self._round(frames, T)
        for s in (0, 1):
            fr = frames.get(s)
            if fr is None:
                continue
            self._bloons(s, fr, T)  # first: the weapons' targets are this frame's bloons
            self._towers(s, fr, ctx, T)
            self._statuses(s, fr, ctx)  # after the towers: a chipper's held bloons and its store
            self._banks(s)
            self._queue(s, fr, ctx, T)
            self._round_completion(s, fr)
            self._pickups_of(s, fr, T)
            self._random_fires_of(s, fr)
            self._track_projectiles(s, fr)
        self._round_completed_at()
        self._synced()
        self._fit_cash_lag(lag_pre)
        if self.synth_events:
            self._ev_mark = len(ms.events.events)  # _emit never inserts before this update's first event
            self._events(frames, T)
        self._drop_transient_tasks()
        self._put_pickups()
        for s in (0, 1):
            if s in frames:
                self._put_grabs(s, frames[s], ctx)
        for s in (0, 1):
            if s in frames:
                self.prev[s] = frames[s]
        self.n += 1
        self.tick = T
        return ms

    def fork(self, *, drop_events: bool = True) -> "MatchState":
        """A clone of the imported state for the finders (the live fork base). ``drop_events``: the history never
        changes the future (``snapshot.clone_state``)."""
        from bloonsim.engine.phases import StepContext
        from bloonsim.engine.spawning import fast_forward_natural_waves, load_round
        from bloonsim.match.rounds import round_def
        from bloonsim.match.snapshot import clone_state

        fork = clone_state(self.ms, drop_events=drop_events)
        for side in fork.sides:  # [live-collect] the imported pickups stay out of the fork (module docstring)
            if any(getattr(t, "kind", None) == "collectable" for t in side.tasks.values()):
                side.tasks = {k: t for k, t in side.tasks.items() if getattr(t, "kind", None) != "collectable"}
        # natural waves of the current round (not recorded): rebuilt from the round file and advanced by the exact
        # recurrence for the ticks since the round started (unknown after a cold start mid-round: left empty)
        ctx = StepContext(ms=fork, gd=self.gd, tick=fork.tick - 1)
        for side in fork.sides:
            sr = side.round
            c = self.round_start_tick.get(sr.round)
            if sr.round < 1 or c is None:
                continue
            try:
                window = sr.spawn_window
                load_round(side, self.gd, ctx, round_def(fork, self.gd, sr.round))
                sr.spawn_window = window  # the recorded value stays authoritative
                fast_forward_natural_waves(side, self.gd, ctx, (fork.tick - c) * float(DT))
            except Exception as e:  # noqa: BLE001 - freeplay rounds need the round seed (recorder gap)
                side.spawner.natural_waves = []
                self.ctx.notes.append(f"fork: natural waves of round {sr.round} not rebuilt ({type(e).__name__})")
        self._power_modifiers(fork, ctx)
        self._random_fires(fork, ctx)
        self._projectiles(fork, ctx)
        self._drop_unforkable(fork)
        return fork

    def _random_fires_of(self, s: int, fr: "Frame") -> None:
        """Field ``s``'s waiting ``CRandomFireTask`` records (a farm's delayed banana) -> :attr:`rfires`: ptr ->
        (owner game tower id, the owner's recorded RNG in the record's first frame, engine tick of that frame). The
        record carries only ``owner_tower_id`` / ``ptr`` / ``dead``; the wait is the engine's own draw from that RNG
        (:meth:`_random_fires`)."""
        prev, cur = self.rfires[s], {}
        rng = {int(t["id"]): int(t["rng"]) for t in fr.towers}
        for k in getattr(fr, "tasks", None) or ():
            if k.get("dead") or not self._task_class(int(k.get("vtable") or 0)).endswith("CRandomFireTask"):
                continue
            ptr, own = int(k.get("ptr") or 0), int(k.get("owner_tower_id") or 0)
            old = prev.get(ptr)
            cur[ptr] = old if old is not None and old[0] == own else (own, rng.get(own), self.engine_tick(fr.tick))
        self.rfires[s] = cur

    def _random_fires(self, fork: "MatchState", ctx: Any) -> None:
        """The waiting RandomFires of :attr:`rfires` as the engine's ``randomfire`` live tasks on the fork: the seed is
        the owner's RNG right after its fire (``engine.tasks.core.random_fire``: one MINSTD step of the tower's RNG,
        the last draw of the farm in that tick), the wait ``lerp(WaitTimeRange, u)`` from it, less the ticks run since
        the record's first frame; origin and landing spot as the engine's (the landing spot is a Lehmer draw from the
        same seed)."""
        from bloonsim.engine.tasks import lookup_task
        from bloonsim.engine.tasks.core import RandomFireState, _lehmer_u, _lerp
        from bloonsim.engine.towers import spec, weapon_ref

        for s, side in enumerate(fork.sides):
            for own, seed, t0 in self.rfires[s].values():
                t = side.towers.get(self.tower_ids[s].get(own, -1))
                if t is None or seed is None:
                    continue
                found = None
                for j, w in enumerate(spec(self.gd, t).weapons):
                    stack = [((i,), x) for i, x in enumerate(w.tasks)] if w is not None else []
                    while stack and found is None:
                        at, task = stack.pop(0)
                        if task.type == "RandomFire":
                            found = (j, task, at)
                        stack.extend((at + (i,), x) for i, x in enumerate(task.children))
                    if found:
                        break
                if found is None:
                    continue
                j, task, at = found
                # the task by its tower reference, as the engine's own RandomFire holds it (the C++ engine runs a
                # referenced one; an embedded spec sends the fork to the Python engine until it has fired)
                ref = (weapon_ref(t, j), at)
                try:
                    if lookup_task(self.gd, *ref) != task:
                        ref = ((), ())
                except (KeyError, IndexError, LookupError, TypeError):
                    ref = ((), ())
                p = task.params
                rf = {"lehmer": seed + (1 if seed < 1 else 0), "path_only": bool(p.get("OnlyTargetPathLocations")),
                      "place_only": bool(p.get("OnlyTargetPlacementLocations")),
                      "full_range": bool(p.get("FireFullRange", False)), "target_bloon": None}
                w = p.get("WaitTimeRange") or (0.0, 0.0)
                wait = _lerp(float(w[0]), float(w[1]) if len(w) > 1 else 0.0, _lehmer_u(rf))
                if rf["full_range"] and rf["path_only"]:
                    rf["full_range"] = False
                for _ in range(max(0, int(fork.tick) - int(t0))):
                    if not f32(wait) > f32(0.0):
                        break
                    wait = f32(f32(wait) - f32(DT))
                st = RandomFireState(id=ctx.new_id(), owner_tower=t.id, owner_player=s, task_ref=ref,
                                     origin=(float(t.x), float(t.y)), rf=rf, wait=float(wait), weapon_slot=j,
                                     spec=None if ref[0] else task)
                side.tasks[st.id] = st

    def _power_modifiers(self, fork: "MatchState", ctx: Any) -> None:
        """[boost-import] A tower power (Tower / Range / Pop / ... Boost) cast before the fork and still running: its
        ``TowerModifier`` task (``Duration`` > 0, ``engine.modifiers.fire_tower_modifier``) is re-created on the
        caster's field with the elapsed time of the game's task.

        The recorder's ``task`` record of a non-projectile (``CApplyTowerModifierTask``) carries only its vtable and
        pointer, not its elapsed time; the power tracker's ``elapsed`` (``power`` record, reset to 0 by
        ``tracker.Use`` and counting dt while below the cooldown) is the time since the cast, so the task's elapsed
        is that value (exact while ``elapsed`` < cooldown, which a running boost always is: Tower Boost Duration
        12 s < its cooldown). E10 match 17 slot 0, fork at frame 16255 (Boost cast at 16158, tracker elapsed
        1.617 s): the plane's slots 0 / 4 fire on the game's ticks (49 / 85 boosted, 87 / 152 after the window,
        which ends on the game's tick 16879), the targeted slot 6 for its first 20 shots (3-tick cadence) and the fork keeps 58 lives to 17155 like the game (8 without the
        import). The towers placed after the cast are left out (the game applies the modifier to the towers
        existing at the cast, ModifyNewlySpawnedTowers false). A Bloon power (Bloon Boost) the same way: its
        ``ApplyBloonSpawnModifier`` on the opponent's field (``engine.tasks.powers``), remaining = its Duration less
        the tracker's elapsed, so the sent bloons that spawn in the fork before its end are boosted. Not covered: a
        re-cast while the previous window still runs (the tracker shows the last cast only), sabotage powers'
        tasks."""
        from bloonsim.engine.modifiers import fire_tower_modifier
        from bloonsim.engine.tasks import TaskContext
        from bloonsim.match.powers import POWER_CATEGORY_TOWER, cooldown_of, power_weapon

        from bloonsim.engine.tasks.powers import apply_bloon_spawn_modifier

        for s, p in enumerate(fork.players):
            side = fork.sides[s]
            for tr in p.powers:
                pd = self.gd.powers.get(tr.power)
                bloon = pd is not None and pd.category == "Bloon" and pd.targeting_side != "Self"
                if pd is None or not (pd.category == POWER_CATEGORY_TOWER or bloon) or int(tr.uses) < 1:
                    continue
                el = f32(float(tr.elapsed))
                if not el < f32(float(cooldown_of(fork, self.gd, s, tr.power))):
                    continue
                w = power_weapon(self.gd, pd)
                if bloon:  # Bloon Boost: its spawn modifier on his field, the window less the time since the cast
                    task = next((k for k in (w.walk() if w is not None else ()) if k.type == "ApplyBloonSpawnModifier"
                                 and el < f32(float(k.params.get("Duration", 0.0)))), None)
                    if task is None:
                        continue
                    other = fork.sides[1 - s]
                    m =apply_bloon_spawn_modifier(task, TaskContext(
                        side=other, gd=self.gd, ctx=ctx, owner_player=s, tower=None, weapon_slot=0, origin=(0.0, 0.0),
                        target_point=None, extra={"power": pd.type_name}))
                    if m is not None:
                        m.remaining = f32(f32(float(task.params["Duration"])) - el)
                        for wave in other.spawner.send_queue:
                            for x in wave.modifiers:
                                if x.modifier_id == m.id:
                                    x.remaining = m.remaining
                        self.ctx.notes.append(f"fork: {pd.type_name} of player {s} imported on field {1 - s}, "
                                              f"{float(m.remaining):.3f} s left")
                    continue
                stack = list(w.tasks) if w is not None else []
                while stack:
                    task = stack.pop(0)
                    stack.extend(task.children)
                    dur = task.params.get("Duration") if task.type == "TowerModifier" else None
                    if dur is None or not float(dur) > 0 or not el < f32(float(dur)):
                        continue
                    cast = int(fork.tick) - int(round(float(el) / float(DT)))
                    late = {t.id for t in side.towers.values() if int(getattr(t, "placed_tick", 0) or 0) > cast}
                    tctx = TaskContext(side=side, gd=self.gd, ctx=ctx, owner_player=s, tower=None, weapon_slot=0,
                                       origin=(0.0, 0.0), target_point=None, extra={"power": pd.type_name})
                    mt = fire_tower_modifier(task, tctx)
                    if mt is None:
                        continue
                    mt.elapsed = el
                    for tid, iid in [x for x in mt.targets if x[0] in late]:
                        t = side.towers.get(tid)
                        if t is not None:
                            t.modifiers = [m for m in t.modifiers if m.insertion_id != iid]
                    mt.targets = [x for x in mt.targets if x[0] not in late]
                    self.ctx.notes.append(f"fork: {pd.type_name} of player {s} imported, elapsed {float(el):.3f} s "
                                          f"of {float(dur):.3f} s on {len(mt.targets)} towers")

    def _boost_scale(self, sender: int) -> float | None:
        """The speed multiplier of player ``sender``'s Bloon power (its ``ApplyBloonSpawnModifier``
        SpeedMultiplier, f32); None: he holds none that speeds bloons."""
        from bloonsim.match.powers import power_weapon

        for tr in self.ms.players[int(sender)].powers:
            pd = self.gd.powers.get(tr.power)
            w = power_weapon(self.gd, pd) if pd is not None and pd.category == "Bloon" else None
            for k in (w.walk() if w is not None else ()):
                v = float(k.params.get("SpeedMultiplier", 1.0)) if k.type == "ApplyBloonSpawnModifier" else 1.0
                if v != 1.0:
                    return f32(v)
        return None

    def _drop_unforkable(self, fork: "MatchState") -> None:
        """[fork-subtowers] A CreateTower sub-tower (sentry) the C++ engine cannot run (``bridge._tower_reason``)
        leaves the fork, with one note per tower in ``ctx.notes`` and :attr:`fork_dropped`, instead of failing every
        think while it lives (a strict fork raises ``NativeRequired`` on it: E10 match 2 lost every think from round
        5 on to one sentry). A temporary sentry is a small part of the defence, so the fork without it is the
        conservative side. Placed towers are never dropped, nor a sub-tower whose type is outside the native set (the
        fork then runs on Python as a whole, sentries included)."""
        subs = [(side, t) for side in fork.sides for t in side.towers.values() if t.kind == "subtower"]
        if not subs:
            return
        from bloonsim.engine import towers as TW
        from bloonsim.engine.phases import StepContext
        from bloonsim.fast.bridge import _tower_reason

        ctx = None
        for side, t in subs:
            if t.id not in side.towers:
                continue
            try:
                why = _tower_reason(self.gd, side, t)
            except Exception as e:  # noqa: BLE001 - an object the bridge cannot even inspect: dropped as well
                why = f"{type(e).__name__}: {e}"
            if not why or getattr(why, "kind", None) == "tower_type":
                continue
            if ctx is None:
                ctx = StepContext(ms=fork, gd=self.gd, tick=fork.tick - 1)
            TW.remove_tower(side, ctx, t.id)
            key = (int(side.index), int(t.id))
            if key not in self.fork_dropped:
                label = getattr(why, "label", str(why))
                self.fork_dropped[key] = label
                self.ctx.notes.append(f"fork: sub-tower {t.id} ({t.type_name}) of field {side.index} dropped from the "
                                      f"forks: {label}")

    # ---- players --------------------------------------------------------------------------------------------------
    def _player(self, s: int, fr: "Frame") -> None:
        p = self.ms.players[s]
        pl = fr.player or {}
        if not pl:
            return
        self._net_tick(s, fr, pl)
        pv = self.prev.get(s)
        pp = (pv.player or {}) if pv is not None else {}
        if pp and s != self.ctx.local_slot:
            t0, t1 = pp.get("net_income_timer"), pl.get("net_income_timer")
            if not _nan(t0) and not _nan(t1) and float(t1) < float(t0):  # the mirror's income timer wrapped: a payout
                self.payouts[s].append((self.engine_tick(fr.tick) - 1,
                                        float(pp["income"]) * float(f32(pp["income_mult"]))))
        p.cash = float(pl["cash"])
        p.income = float(pl["income"])
        p.income_multiplier = float(f32(pl["income_mult"]))
        p.lives = int(pl["lives"])
        it = pl.get("income_timer")
        if _nan(it):
            it = pl.get("net_income_timer")
        if not _nan(it):
            p.income_timer = f32(float(it))
        p.global_power_lock = f32(float(pl.get("global_cd", 0.0) or 0.0))
        clock = fr.frame.get("clock")
        if not _nan(clock):
            p.game_time = float(clock)
        p.game_over = bool(fr.frame.get("over1") or fr.frame.get("over2"))
        names = self.ctx.names
        by_name = {t.power: t for t in p.powers}
        for rec in fr.powers:
            t = by_name.get(names.power(int(rec["key"])))
            if t is not None:
                t.elapsed = f32(float(rec["elapsed"]))
                t.uses = int(rec["uses"])

    def _net_records(self, frames: dict[int, "Frame"], snap_tick: int) -> None:
        """v6: apply the ``nettick`` records of this snapshot (``Frame.netticks`` of any slot: a record is attached
        to the next frame written after it, whatever its slot, and names the mirror slot it updated in ``slot``).

        ``mirror_tick`` is the tick the mirror slot's next frame carries at arrival, so the frame of that tick is
        the first one holding the handler's state: the record sets the slot's net tick to the step producing that
        frame (``engine_tick(mirror_tick) - 1``, the numbering of :meth:`_net_tick`), and :meth:`net_age` counts
        the frames since. A record attached before that frame (the message handled after the slot's frame of the
        previous tick) waits for it. Records naming our own (local) slot are ignored: the local profile gets no
        net tick. The latency samples (:meth:`mirror_latency_s`) are taken when a record is first seen, from the
        local frames around its arrival."""
        for s in sorted(frames):
            for r in getattr(frames[s], "netticks", None) or ():
                ms_ = int(r.get("slot", -1))
                if ms_ not in (0, 1) or ms_ == self.ctx.local_slot:
                    continue
                self._latency_sample(r, frames)
                self._net_pending.append(r)
        if not self._net_pending:
            return
        keep: list[dict[str, Any]] = []
        for r in self._net_pending:
            s = int(r["slot"])
            fr = frames.get(s)
            now = int(fr.tick) if fr is not None else int(snap_tick)
            if int(r["mirror_tick"]) > now:
                keep.append(r)
                continue
            self.net_seen[s] = self.engine_tick(int(r["mirror_tick"])) - 1
            self.net_source[s] = int(r.get("source", F.NETTICK_HOOK))
            self.net_records[s] += 1
            self.net_last[s] = r
            c, i = r.get("cash"), r.get("income")
            if not _nan(c) and not _nan(i):  # a decoded record always carries both (hand-built ones may not)
                self.net_synced[s] = (float(c), float(i))
        self._net_pending = keep

    def _latency_sample(self, r: dict[str, Any], frames: dict[int, "Frame"]) -> None:
        ping = r.get("ping")
        if not _nan(ping) and float(ping) > 0.0:  # 0: not measured (a real round trip is never 0 ms)
            self._lat_ping.append(float(ping))
        og = r.get("opp_game_time")
        if not _nan(og) and r.get("local_tick") is not None:
            # local_tick = the tick our slot's next frame carries: at arrival our clock is the end of the one before
            c = self._local_clock_at(int(r["local_tick"]) - 1, frames)
            if c is not None:
                self._lat_clock.append(c - float(og))

    def _local_clock_at(self, tick: int, frames: dict[int, "Frame"]) -> float | None:
        """Our profile clock (CGameProfile+0x28, the local frame's ``clock``) at the end of local frame tick
        ``tick``: from the nearest local frame of this snapshot or the previous one, plus ``DT`` per tick between
        (exact when that frame is the one of ``tick``). None for a spectator (no local slot)."""
        ls = self.ctx.local_slot
        if ls not in (0, 1):
            return None
        best: tuple[int, float] | None = None
        for fr in (frames.get(ls), self.prev.get(ls)):
            if fr is None:
                continue
            c = fr.frame.get("clock")
            if _nan(c):
                continue
            d = abs(int(tick) - int(fr.tick))
            if best is None or d < best[0]:
                best = (d, float(c) + (int(tick) - int(fr.tick)) * float(DT))
        return None if best is None else best[1]

    def mirror_latency_s(self) -> float | None:
        """How late the mirror shows the opponent (the belief's ``latency_s``), from the v6 ``nettick`` records:
        the median of the last :data:`LATENCY_SAMPLES` ``ping`` values (``float(msg+0x64) / 1000``, the sender's
        ping) when the records carry one; else the median of ``our profile clock at arrival - the sender's clock at
        send`` (``opp_game_time``, msg+0x58; it includes any offset between the two match clocks' starts), at least
        0; None without a record (a v1-v5 trace, Training)."""
        if self._lat_ping:
            return max(0.0, float(statistics.median(self._lat_ping)))
        if self._lat_clock:
            return max(0.0, float(statistics.median(self._lat_clock)))
        return None

    def net_exact(self, slot: int) -> bool:
        """The net-tick age of mirror ``slot`` is exact: its last net tick came from the recorder's hook (a v6
        ``nettick`` record with ``source`` 0); a detected one (``source`` 1, or the importer's own detection
        before any record) is an upper bound."""
        return self.net_seen[slot] is not None and self.net_source[slot] == F.NETTICK_HOOK

    def _net_tick(self, s: int, fr: "Frame", pl: dict[str, Any]) -> None:
        """Mirror slot without ``nettick`` records (v1-v5 traces, a recorder without the hook): a
        CGameNetTickMessage overwrote cash / income since the previous frame when income changed, or cash changed
        by anything but the mirror's own payout (its net income timer wrapping: + income x mult). A net tick that
        carries the values the mirror already holds is invisible, so the age is an upper bound. Off for a slot once
        a record was seen for it (:meth:`_net_records`: exact), and from the start on a trace whose recorder hooks the
        net tick (``LiveContext.net_hook``: v6).

        The synced value (:attr:`net_synced`) is the mirror's cash / income in the frame of the detected net tick:
        the net-tick values as the engine's NET_SYNCED holds them (not the mirror's later payouts); approximate only
        where a mirror payout falls in the same tick (the order of the two inside the tick is not recorded)."""
        if s == self.ctx.local_slot or self.net_records[s] or self.ctx.net_hook:
            return
        pv = self.prev.get(s)
        pp = (pv.player or {}) if pv is not None else {}
        if not pp:
            return
        dc = float(pl["cash"]) - float(pp["cash"])
        di = float(pl["income"]) - float(pp["income"])
        if di == 0.0:
            if dc == 0.0:
                return
            t0, t1 = pp.get("net_income_timer"), pl.get("net_income_timer")
            wrapped = not _nan(t0) and not _nan(t1) and float(t1) < float(t0)
            payout = float(pp["income"]) * float(f32(pp["income_mult"]))
            if wrapped and abs(dc - payout) < 1e-6:
                return
        self.net_seen[s] = self.engine_tick(fr.tick) - 1
        self.net_synced[s] = (float(pl["cash"]), float(pl["income"]))

    def net_age(self, slot: int) -> int | None:
        """Ticks since the last net tick on mirror ``slot`` (None: none seen yet): exact from a v6 hook record
        (:meth:`net_exact`), else since the last detected one (an upper bound)."""
        seen = self.net_seen[slot]
        return None if seen is None or self.tick is None else int(self.tick) - 1 - int(seen)

    def _lag_candidates(self) -> dict[int, tuple[int, list[float]]]:
        """Per mirror slot with a net tick: (its net tick, :meth:`cash_estimate` under each of :data:`CASH_LAGS`)
        before this update."""
        if self.tick is None:
            return {}
        return {s: (int(self.net_seen[s]), [self.cash_estimate(s, lag_ticks=L) for L in CASH_LAGS])
                for s in (0, 1) if s != self.ctx.local_slot and self.net_seen[s] is not None}

    def _fit_cash_lag(self, pre: dict[int, tuple[int, list[float]]]) -> None:
        """A new net tick of slot ``s``: each lag's estimate from before it against the new value (capped error);
        :attr:`cash_lag` = the lag of the least summed error (ties: the smaller lag)."""
        for s, (seen, ests) in pre.items():
            v = self.net_synced[s]
            if v is None or self.net_seen[s] == seen:
                continue
            err = self._lag_err[s]
            for i, e in enumerate(ests):  # recent net ticks weigh more: the offset drifts within a match (e10_match5)
                err[i] = CASH_LAG_DECAY * err[i] + min(abs(e - float(v[0])), CASH_LAG_CAP)
            self.cash_lag[s] = CASH_LAGS[min(range(len(err)), key=lambda i: (err[i], i))]

    def cash_estimate(self, slot: int, *, lag_ticks: int | None = None, collects: bool = False) -> float:
        """[W2 belief fix 3] ``slot``'s cash as of the newest message from him (the mirror's time: what his board
        shows too). Our local slot: the profile's cash (exact). A mirror slot: the mirror's cash (the last net tick's
        value plus the mirror's own payouts since; the mirror never deducts his purchases, :meth:`_net_tick`)

        * minus the mirror's payouts of the last ``lag_ticks`` (his own payout timer runs behind the mirror's by a
          per-match offset: 0 in e10_match17, about one net tick in e10_match5 / 8; default: :attr:`cash_lag`, fitted
          online at every net tick over :data:`CASH_LAGS`, :meth:`_fit_cash_lag`),
        * minus the prices of his ``tower_placed`` / ``tower_upgraded`` and his queued sends (``send_queued``, quoted
          for him) seen after that net tick, plus his ``tower_sold`` refunds since,
        * plus (``collects``) the expected value of his pickups collected since (off by default: over-credits on
          the farm-heavy e10_match15),

        never below 0. Before the first net tick the mirror's cash stands (the match-start cash)."""
        p = self.ms.players[slot]
        cash = float(p.cash)
        seen = self.net_seen[slot]
        if slot == self.ctx.local_slot or seen is None:
            return cash
        from bloonsim.match.sends import quote

        lag = self.cash_lag[slot] if lag_ticks is None else int(lag_ticks)
        if lag > 0 and self.tick is not None:
            for tk, v in reversed(self.payouts[slot]):
                if tk <= max(int(seen), int(self.tick) - 1 - lag):
                    break
                cash -= v
        if collects:
            for tk, v in reversed(self.collected[slot]):
                if tk <= int(seen):
                    break
                cash += v
        for e in self.ms.events.since(int(seen) + 1):
            if e.player != slot:
                continue
            kind = getattr(e.kind, "value", e.kind)
            d = e.data or {}
            if kind in ("tower_placed", "tower_upgraded"):
                cash -= float(d.get("cost") or 0.0)
            elif kind == "tower_sold":
                cash += float(d.get("value") or 0.0)
            elif kind == "send_queued" and d.get("bloonset") and not str(d["bloonset"]).startswith("?"):
                try:
                    cash -= float(quote(self.ms, self.gd, slot, str(d["bloonset"]), bool(d.get("camo")),
                                        bool(d.get("regrow"))).cost)
                except Exception:  # noqa: BLE001 - an unknown set: its price is not counted
                    pass
        return max(0.0, cash)

    def _synced(self) -> None:
        """What each player's mirror of the other holds: ``synced_opponent_cash / income`` = the last net tick's raw
        values (:attr:`net_synced`, the engine's NET_SYNCED meaning: the decision layer adds the payouts since, so
        the mirror's own payouts must not be in it; None before the first net tick, as in the engine), lives = the
        mirror's (event 9). For the opponent's view of our local slot (their mirror of us, not in our memory) our own
        values stand in."""
        for me in (0, 1):
            o = 1 - me
            op = self.ms.players[o]
            mp = self.ms.players[me]
            if o == self.ctx.local_slot:
                mp.synced_opponent_cash = float(op.cash)
                mp.synced_opponent_income = float(op.income)
            else:
                v = self.net_synced[o]
                mp.synced_opponent_cash = None if v is None else v[0]
                mp.synced_opponent_income = None if v is None else v[1]
            mp.synced_opponent_lives = int(op.lives)

    # ---- round ----------------------------------------------------------------------------------------------------
    def _round(self, frames: dict[int, "Frame"], T: int) -> None:
        from bloonsim.match.state import RoundTimer
        from bloonsim.rng import MinStdRand

        ms = self.ms
        cur = ms.round.current
        for s in (0, 1):
            fr = frames.get(s)
            if fr is None or fr.round is None:
                continue
            r = fr.round
            sr = ms.sides[s].round
            rnd = int(r["round"])
            if rnd != sr.round:
                sr.completed_at = None
                self.completed[s] = -1
            sr.round = rnd
            sr.active = bool(r["active"])
            sr.spawn_window = f32(float(r["window"]))
            cur = max(cur, rnd)
            if s == 0 or ms.round.round_rng is None:
                ms.round.round_rng = MinStdRand(state=int(r["rf_rng"]) or 1)
        if cur != ms.round.current:
            self.round_start_tick[cur] = T - 1
            ms.round.round_started_at = ms.time
        ms.round.current = cur
        f0 = frames.get(0)
        if f0 is not None:
            ms.round.timers = [RoundTimer(threshold=f32(float(t["threshold"])), elapsed=f32(float(t["elapsed"])),
                                          round=int(t["round"]), reason="recorded") for t in f0.timers]

    def _round_completed_at(self) -> None:
        """``RoundState.host_completed_at`` / ``guest_completed_at`` (what ``match.rounds.complete_round`` reads: a
        host completing after the guest adds the +2.0 s ``both_host_last`` timer) from the fields' ``completed_at``:
        the guest's completion counts as arrived once its field is completed (its message's transit, a few ticks, is
        not seen)."""
        host = int(self.ms.config.unknowns.host_slot)
        rs = self.ms.round
        rs.host_completed_at = self.ms.sides[host].round.completed_at
        rs.guest_completed_at = self.ms.sides[1 - host].round.completed_at

    def _round_completion(self, s: int, fr: "Frame") -> None:
        """``completed_at`` of field ``s`` (the engine's CGame+0xe17: set by the round-end event, cleared by the
        next round start; ``Observation.round_phase`` reads it).

        v6 frame (``round_end`` recorded): exact. The flag set -> ``completed_at`` = the match time of the frame
        it was first seen in (``ms.time``, slot 0's profile clock: the engine's ``complete_round`` stamps
        ``ms.time`` after that tick's PROFILE phase, the same value), kept while the flag stays set; cleared ->
        None. A match joined with the flag already set gets the first frame's time (the real one is earlier).

        v1-v5 frame (no flag): approximated: the round completed once its natural spawning is done
        (``round.spawning`` 0) and no natural top-level bloon is left; it stays completed until the next round."""
        sr = self.ms.sides[s].round
        sr.natural_alive = len(self.natural_ids[s])
        flag = fr.frame.get("round_end")
        if flag is not None:
            if int(flag):
                if sr.completed_at is None:
                    sr.completed_at = self.ms.time
                self.completed[s] = sr.round
            else:
                sr.completed_at = None
                self.completed[s] = -1
            return
        if sr.round <= 0 or not sr.active:
            return
        if self.completed[s] == sr.round:
            return
        spawning = bool((fr.round or {}).get("spawning", 0))
        if not spawning and not self.natural_ids[s] and self.round_start_tick.get(sr.round, -10) < self.ms.tick - 2:
            self.completed[s] = sr.round
            sr.completed_at = self.ms.time

    # ---- towers ---------------------------------------------------------------------------------------------------
    def _towers(self, s: int, fr: "Frame", ctx: Any, T: int) -> None:
        from bloonsim.engine import towers as TW

        gd, side = self.gd, self.ms.sides[s]
        names = self.ctx.names
        ids = self.tower_ids[s]
        live = [t for t in fr.towers if not t["removed"]]
        present = {int(t["id"]) for t in live}
        # [s-sentry] a CreateTower sub-tower whose parent was removed is listed one more frame with ``removed`` = 1
        # (its remove flag +0x184 set, CTowerManager::Process removes it after its next Process): the engine keeps it
        # in side.towers with flags["sold"] and the parent nulled until then (engine.towers.remove_tower), and its
        # Observation lists it, so the importer keeps it too (gate: wattle_resorts 030424, Engineer 648 sold at trace
        # tick 30703 with four sentries, listed removed in that frame and gone in 30704)
        dying = {int(t["id"]): t for t in fr.towers if t["removed"] and int(t["id"]) in ids
                 and getattr(side.towers.get(ids[int(t["id"])]), "kind", None) == "subtower"}
        self.removed_ids[s] = {}
        for gid in [g for g in ids if g not in present and g not in dying]:
            sid = ids.pop(gid)
            if side.towers.get(sid) is not None and side.towers[sid].kind != "subtower":
                self.removed_ids[s][gid] = sid  # a TOWER_SOLD candidate (sub-towers expire without one)
            if sid in side.towers:
                TW.remove_tower(side, ctx, sid)
            self.sub_life[s].pop(sid, None)
        for gid, rec in dying.items():
            t = side.towers[ids[gid]]
            t.flags["sold"] = True
            if t.parent_id is not None and t.parent_id not in side.towers:
                t.parent_id = None  # +0x320 nulled by the parent's CTowerRemovedEvent
            self._tower_runtime(s, t, rec)  # it ran its Process in this tick (weapons included)
        order: list[int] = []
        for rec in live:
            gid = int(rec["id"])
            tname = names.tower(int(rec["type"]))
            ul = (int(rec["ul0"]), int(rec["ul1"]))
            t = side.towers.get(ids.get(gid, -1))
            if t is None:
                if tname not in gd.towers:
                    self.skipped_towers.add(tname)
                    continue
                x, y = self.ctx.xy(s, float(rec["x"]), float(rec["y"]))
                try:
                    if self._is_subtower(tname, rec):
                        t = self._create_subtower(side, ctx, tname, x, y, s, ul, T)
                    else:
                        t = TW.create_tower(side, gd, ctx, tname, x, y, owner=s, price_paid=0.0)
                except Exception as e:  # noqa: BLE001 - a type the engine cannot build: reported, skipped
                    self.skipped_towers.add(f"{tname}: {type(e).__name__}")
                    continue
                t.placed_tick = T - 1
                ids[gid] = t.id
            if t.kind != "subtower":
                self._upgrade_to(side, ctx, t, ul)
            else:
                self._subtower_lifetime(s, t, T)
            self._tower_runtime(s, t, rec)
            order.append(t.id)
        # CTowerManager order (the game's draw-sorted vector); aircraft keep their slots (draw_sort_towers)
        items = list(side.towers.values())
        listed = [t for t in items if t.kind != "aircraft" and t.id in set(order)]
        if len(listed) == len(order):
            it = iter(side.towers[i] for i in order)
            new = [next(it) if (t.kind != "aircraft" and t.id in set(order)) else t for t in items]
            if [t.id for t in new] != [t.id for t in items]:
                side.towers.clear()
                for t in new:
                    side.towers[t.id] = t
        if fr.aircraft:
            self._aircraft(s, fr)

    def _is_subtower(self, tname: str, rec: dict[str, Any]) -> bool:
        """A tower made by a CreateTower task (Engineer sentry, ...), not placed (``trace.inputs._created_by_tower``)."""
        from bloonsim.trace.inputs import _created_by_tower

        return _created_by_tower(tname, rec, self.gd)

    def _create_subtower(self, side: Any, ctx: Any, tname: str, x: float, y: float, s: int,
                         ul: tuple[int, int], T: int) -> Any:
        """``CCreateTowerTask``: kind ``subtower``, the parent's tiers (UseParentTowerUpgradeLevel). The parent is the
        nearest placed tower that has a CreateTower task for ``tname`` at its tiers (the Engineer of a sentry), with
        matching tiers first; without one, the nearest placed tower whose tiers match (else the nearest).

        [fork-subtowers] The sentry joins the parent's ``children`` as ``engine.subtowers._create`` does (the engine
        keeps CreateTower sub-towers there and skips them wherever ``children`` stands for the game's +0x128 list:
        RNG copies, the reseed, ``_aircraft`` here), so the parent's removal flags it sold and the fast bridge sees
        a sub-tower of its parent (``bridge._tower_reason``). Before, the importer took it out of the list and every
        fork with a sentry raised ``NativeRequired: sub-tower of a non-tower parent``: E10 match 2, Engineer sentry
        508 from trace tick 4800 on, every think of the rest of the match. The recorder lists no lifetime: the
        task's ``TowerLifetime`` runs from this frame (:meth:`_subtower_lifetime`)."""
        from bloonsim.engine import towers as TW

        placed = [t for t in side.towers.values() if t.kind == "tower"]
        if not placed:
            return TW.create_tower(side, self.gd, ctx, tname, x, y, owner=s, price_paid=0.0, kind="subtower",
                                   upgrade_seq=(0,) * ul[0] + (1,) * ul[1])

        def d2(t: Any) -> float:
            return (float(t.x) - x) ** 2 + (float(t.y) - y) ** 2

        tasks = {t.id: _create_tower_task(self.gd, t, tname) for t in placed}
        makers = [t for t in placed if tasks[t.id] is not None] or placed
        match = [t for t in makers if (t.p1, t.p2) == ul] or makers
        par = min(match, key=d2)
        seq = par.upgrade_seq if (par.p1, par.p2) == ul else (0,) * ul[0] + (1,) * ul[1]
        t = TW.create_tower(side, self.gd, ctx, tname, x, y, owner=s, price_paid=0.0, kind="subtower",
                            parent_id=par.id, upgrade_seq=seq)
        if t.id not in par.children:
            par.children.append(t.id)
        task = tasks[par.id]
        life = task.params.get("TowerLifetime") if task is not None else None
        if life is not None:
            self.sub_life[s][t.id] = (float(life), int(T))  # (seconds left, engine tick of that value)
        return t

    def _subtower_lifetime(self, s: int, t: Any, T: int) -> None:
        """A sub-tower's round-time ``TowerLifetime`` left (``engine.subtowers.create_subtower`` sets it from the task;
        the recorder does not list it): the task's value minus the frame ticks since the frame that first listed it
        while a round is active (``towers._lifetime_runs``: outside Sandbox from round 1 on). Kept at one tick or more
        while the game still lists the tower (it expires in the fork's next step at the earliest)."""
        got = self.sub_life[s].get(t.id)
        if got is None:
            return
        left, last = got
        side = self.ms.sides[s]
        if bool(side.round.active) or bool(getattr(self.ms.config, "sandbox", False)):
            left -= max(0, int(T) - last) * float(DT)
        self.sub_life[s][t.id] = (left, int(T))
        t.round_lifetime_left = f32(max(left, float(DT)))

    def _upgrade_to(self, side: Any, ctx: Any, t: Any, ul: tuple[int, int]) -> None:
        from bloonsim.engine import towers as TW

        for path in (0, 1):
            while t.upgrade_seq.count(path) < ul[path]:
                tier = t.upgrade_seq.count(path) + 1
                tdef = self.gd.towers[t.type_name]
                if tier > len(tdef.upgrade_prices[path]):
                    return
                try:
                    TW.apply_upgrade(side, self.gd, ctx, t, path, 0.0, mirror=True, mirror_rng=None)
                except Exception as e:  # noqa: BLE001 - an illegal combination in our data: reported
                    self.skipped_towers.add(f"{t.type_name} upgrade {path}->{tier}: {type(e).__name__}")
                    return

    def _tower_runtime(self, s: int, t: Any, rec: dict[str, Any]) -> None:
        side = self.ms.sides[s]
        t.total_spent = float(rec["spent"])
        mode = _MODE_BY_FLAG.get(int(rec["target_mode"]))
        if mode is not None:
            t.targeting = mode
        t.rng_state = int(rec["rng"]) or 1
        for cid in t.children:
            c = side.towers.get(cid)
            if c is not None and c.kind != "subtower":
                c.rng_state = t.rng_state
        mx, my = rec.get("manual_x"), rec.get("manual_y")
        if not _nan(mx) and not _nan(my) and t.aim_point is not None:
            t.aim_point = self.ctx.xy(s, float(mx), float(my))
            t.flags["hand_aimed"] = True  # the aim read from the game is the player's own: no fork re-aims it
        ang = rec.get("angle")
        if not _nan(ang):
            # the game's +0xbc (RadToDeg(atan2 in [0, 2pi)) + 90) and the simulator heading (0 = up, clockwise) it
            # equals mod 360 (engine.weapons: rotation_deg / rot_game are set from the same direction)
            t.flags["rot_game"] = f32(float(ang))
            if float(ang) != 0.0 or "rotation_deg" in t.flags:
                t.flags["rotation_deg"] = f32(float(ang) % 360.0)
        self._weapon_runtime(side, t, rec)

    def _weapon_runtime(self, side: Any, t: Any, rec: dict[str, Any]) -> None:
        """The recorded weapon slots (phase / timer / target / ammo / shots) onto ``t`` (a tower or an aircraft)."""
        from bloonsim.engine.towers import WeaponPhase, spec

        rt = spec(self.gd, t)
        bl = side.bloons
        alive_ids = set(bl.id[: bl.n].tolist()) if bl.n else set()
        recorded = {int(w["slot"]) for w in rec.get("weapons", ())}
        if recorded:
            # a slot the game emptied (CWeaponSlot::RemoveWeapon: Temple sacrifice) has no weapon record: the engine
            # keeps it empty too (TowerState.flags["removed_slots"], engine.towers._sync_weapons)
            gone = [i for i, ws in enumerate(t.weapons) if ws is not None and i not in recorded]
            if gone:
                for i in gone:
                    t.weapons[i] = None
                t.flags["removed_slots"] = tuple(sorted(set(t.flags.get("removed_slots") or ()) | set(gone)))
        for w in rec.get("weapons", ()):
            slot = int(w["slot"])
            if slot >= len(t.weapons) or t.weapons[slot] is None:
                continue
            ws = t.weapons[slot]
            st = int(w["state"])
            if st in (0, 1, 2):
                ws.phase = WeaponPhase(st)
            ws.timer = f32(float(w["timer"]))
            tid = int(w["target_id"])
            ws.target = tid if tid and tid in alive_ids else None
            ws.enabled = bool(w["enabled"])
            if ws.ammo is not None and int(w["ammo_left"]) >= 0:
                ws.ammo = int(w["ammo_left"])
            ws.shots_this_round = int(w["shots"])
            p = rt.weapons[slot].params if slot < len(rt.weapons) and rt.weapons[slot] is not None else {}
            cd = w.get("cooldown")
            if p.get("AllowFiringOnlyOnRoundStart") and p.get("SpreadCooldownOverRound", True) and not _nan(cd) \
                    and float(cd) > 0:
                # a farm's cooldown is the current round's spawn window / MaxShots (engine.weapons.reset_for_round,
                # set at each round start): the game's value, not the one of the round the importer built the tower in
                ws.cooldown_override = f32(float(cd))

    def _aircraft(self, s: int, fr: "Frame") -> None:
        """v4: position and facing of the sim-created aircraft, matched by (parent, child index)."""
        side = self.ms.sides[s]
        ids = self.tower_ids[s]
        for a in fr.aircraft or ():
            if a["removed"]:
                continue
            par = side.towers.get(ids.get(int(a["parent_id"]), -1))
            ci = int(a["child_index"])
            if par is None:
                continue
            # the game's +0x128 list: CreateTower sub-towers are in ``children`` but not in it (_create_subtower)
            kids = [cid for cid in par.children if getattr(side.towers.get(cid), "kind", None) != "subtower"]
            if not (0 <= ci < len(kids)):
                continue
            c = side.towers.get(kids[ci])
            if c is None or c.kind != "aircraft":
                continue
            self.aircraft_ids[s][int(a["id"])] = c.id
            c.x, c.y = self.ctx.xy(s, float(a["x"]), float(a["y"]))
            if not _nan(a.get("angle")):
                c.flags["rotation_deg"] = f32(float(a["angle"]))
            # [m15-r26] the recorded flight state (mode / path / dist / vel): without it the engine's first
            # _on_path step jumps the plane to the path start and every scan fork flies the wrong half of the loop
            # (e10_match15_ceramic: the natural rounds 26-29 forecast "dead" with 0 real lives lost)
            if all(k in a for k in ("mode", "path_index", "on_path", "dist", "vel_x", "vel_y")):
                try:
                    from bloonsim.engine.aircraft import restore_flight

                    restore_flight(c, mode=int(a["mode"]), path_index=int(a["path_index"]),
                                   on_path=bool(a["on_path"]), dist=float(a["dist"]),
                                   vel=(float(a["vel_x"]), float(a["vel_y"])))
                except Exception:  # noqa: BLE001 - a record without a usable flight state keeps the position only
                    pass
            # [plane-audit] the plane's own weapons and tower RNG: the aircraft record carries its weapon records
            # (trace.reader FrameAssembler: weapon tower_id = the aircraft id) and its +rng; without them the fork's
            # plane starts every slot IDLE at timer 0 with the parent's RNG (e10_match17_ceramic slot 0 frame
            # 9231, Ace 616: real slots 0 / 4 / 6 COOLDOWN timers 1.333 / 0.15 / 0.0167, shots 35 / 2 / 281, rng
            # 470211272; the fork's IDLE 0.0, shots 0, rng 1144108930): every dart ring fired on the fork's first
            # tick, out of phase with the game's
            if a.get("weapons"):
                self._weapon_runtime(side, c, a)
            if int(a.get("rng") or 0):
                c.rng_state = int(a["rng"])

    # ---- bloons ---------------------------------------------------------------------------------------------------
    def _bloons(self, s: int, fr: "Frame", T: int) -> None:
        import numpy as np

        from bloonsim.engine.bloons import BloonTable

        gd = self.gd
        side = self.ms.sides[s]
        order = gd.bloon_order
        index = {n: i for i, n in enumerate(order)}
        prev_ids = {int(b["id"]) for b in self.prev[s].bloons} if s in self.prev else set()
        head_spawned = self._head_spawned(s, fr)
        rows = []
        routes = self.routes.routes[s]
        nat = self.natural_ids[s]
        alive_now: set[int] = set()
        spawning = bool((fr.round or {}).get("spawning", 0))
        # the bloons the previous frame listed as popped: their children appear in this frame at about their distance
        # (PopBloon), new ids within SPAWN_DISTANCE like a fresh spawn, never natural nor sent (engine.bloons._pop)
        from bloonsim.engine.bloons import tables
        kids = tables(gd).children
        parents = [[int(p["path_index"]), float(p["distance"]), list(kids[index[_BLOON_BY_FLAG[int(p["type"])]]])]
                   for p in (self.prev[s].bloons if s in self.prev else ())
                   if p["flags"][F.BLOON_FLAG_POPPED_BYTE] and not p["removed"]
                   and _BLOON_BY_FLAG.get(int(p["type"])) in index]
        # the frame has no sent mark and no parent id: a new bloon that is not a fresh spawn (a child of a pop, or the
        # new bloon of a regrow, UpgradeBloon) takes the sent mark of the nearest bloon of the previous frame on its
        # path that was popped or is gone in this one (engine.bloons._pop / _regrow copy ``sent`` the same way)
        now_ids = {int(b["id"]) for b in fr.bloons if not b["removed"]}
        gone = [(int(p["path_index"]), float(p["distance"]), int(p["id"]))
                for p in (self.prev[s].bloons if s in self.prev else ())
                if not p["removed"] and (p["flags"][F.BLOON_FLAG_POPPED_BYTE] or int(p["id"]) not in now_ids)]
        # the frame has no Regen type history and no regrow timer either (the Regen status record's duration and
        # remaining stay 2.0). A fresh spawn's history is its type and its timer starts at 0, then runs with the
        # frames; a new bloon that is
        # not a fresh spawn takes them from the nearest gone bloon on its path whose history can make its type: a
        # type of the history is a regrow (the history cut back to it, the timer at 0: engine.bloons._regrow), a
        # descendant of its last type is a child (the types down to it pushed; the parent's timer for its first
        # child listed, 0 for the others: engine.bloons._pop)
        from bloonsim.engine.status import _GLUE_MASK, _PAUSE_MASK

        rg = self.regrow_ids[s]
        desc = tables(gd).descendants
        timed: set[int] = set()  # gone bloons whose timer a child has taken

        def lineage(path: int, d: float, c: int) -> tuple[tuple[int, ...], float] | None:
            best = None
            for g in gone:
                h = rg.get(g[2])
                if g[0] != path or h is None or not (c in h[0] or c in desc[h[0][-1]]):
                    continue
                if best is None or abs(d - g[1]) < abs(d - best[1]):
                    best = g
            if best is None:
                return None
            h, t0 = rg[best[2]]
            if c in h:
                return h[:h.index(c) + 1], 0.0
            while h[-1] != c:  # the layers between (a pop through several layers within one frame)
                h += (next(k for k in kids[h[-1]] if k == c or c in desc[k]),)
            if best[2] in timed:
                return h, 0.0
            timed.add(best[2])
            return h, t0

        for b in fr.bloons:
            if b["removed"]:
                continue
            name = _BLOON_BY_FLAG.get(int(b["type"]))
            if name is None or name not in index:
                continue
            bid = int(b["id"])
            alive_now.add(bid)
            x, y = self.ctx.xy(s, float(b["x"]), float(b["y"]))
            dist = f32(float(b["distance"]))
            route = self.routes.resolve(s, int(b["path_index"]), float(dist), x, y)
            mask = int(b["status_mask"])
            if bid not in prev_ids:
                h = None
                if self.n > 0:
                    par = next((p for p in parents if p[0] == int(b["path_index"]) and index[name] in p[2]
                                and abs(float(dist) - p[1]) <= CHILD_DISTANCE), None) \
                        if float(dist) <= SPAWN_DISTANCE else None
                    if par is not None or float(dist) > SPAWN_DISTANCE:
                        if par is not None:
                            par[2].remove(index[name])
                        src = min((g for g in gone if g[0] == int(b["path_index"])),
                                  key=lambda g: abs(float(dist) - g[1]), default=None)
                        if src is not None and src[2] in self.sent_ids[s]:
                            self.sent_ids[s].add(bid)
                        h = lineage(int(b["path_index"]), float(dist), index[name])
                    else:
                        h = ((index[name],), 0.0)
                        if head_spawned and head_spawned[0] == name and head_spawned[1] > 0:
                            self.sent_ids[s].add(bid)
                            head_spawned = (name, head_spawned[1] - 1)
                        elif spawning:
                            nat[bid] = int(b["type"])
                if mask & _REGEN:
                    if h is not None:
                        rg[bid] = h
                    else:
                        self.regrow_unknown += 1
                        if self.regrow_unknown == 1:
                            self.ctx.notes.append(f"regrow bloon {bid} ({name}) of field {s} first seen at tick {T} "
                                                  "with no spawn and no parent: no regrow history (counted in "
                                                  "Importer.regrow_unknown)")
            elif bid in rg:
                # the timer of engine.bloons (status.regrow_rate: paused, also while a Bloonchipper's grab holds the
                # bloon, the engine's BF_LOCKED; half rate when glued)
                h, t = rg[bid]
                t += 0.0 if mask & (_PAUSE_MASK | STATUS_FLAGS["BloonChipperSuck"]) else \
                    float(DT) * (0.5 if mask & _GLUE_MASK else 1.0)
                rg[bid] = (h, t - REGROW_INTERVAL_S if t >= REGROW_INTERVAL_S else t)
            r = routes.get(route)
            ug = bool(r.underground_mask(np.array([dist], dtype=np.float32))[0]) if (r is not None and r.underground) \
                else False
            h = rg.get(bid) if mask & _REGEN else None
            rows.append({"id": bid, "alive": True, "popped": bool(b["flags"][F.BLOON_FLAG_POPPED_BYTE]),
                         "type_idx": index[name], "spawned_type_idx": h[0][0] if h else index[name],
                         "regrow_timer": f32(h[1]) if h else f32(0.0),
                         "health": f32(float(b["health"])),
                         "max_health": f32(float(b["max_health"])), "route": route, "distance": dist, "x": x, "y": y,
                         "camo": bool(mask & _CAMO), "regrow": bool(mask & _REGEN), "sent": bid in self.sent_ids[s],
                         "natural": bid in nat, "underground": ug, "spawn_round": side.round.round,
                         "freeplay": bool(mask & STATUS_FLAGS["Freeplay"])})
        # a natural top-level bloon leaves the natural list when it is popped (its type changes) or gone
        for bid in list(nat):
            if bid not in alive_now:
                del nat[bid]
        for b in fr.bloons:
            bid = int(b["id"])
            if bid in nat and int(b["type"]) != nat[bid]:
                del nat[bid]
        self.sent_ids[s] &= alive_now
        for bid in [k for k in rg if k not in alive_now]:
            del rg[bid]
        tb = BloonTable()
        tb.append_rows(rows)
        tb.regrow_history = {k: h[0] for k, h in rg.items()}
        side.bloons = tb
        if alive_now:  # engine-created bloons (a fork's next spawns) must sort after the client's ids
            self.ms.ids.next_id = max(self.ms.ids.next_id, max(alive_now) + 1)

    def _statuses(self, s: int, fr: "Frame", ctx: Any) -> None:
        """The bloon statuses the engine needs beyond the Camo / Regen row flags (records: type, class, duration,
        remaining, +0x68, expired; no source tower, no amounts).

        - MultiLayerDamage not expired (+0x58 = 0; the game's is on a popped bloon whose health is the overkill): the
          engine's carrying effect (``engine.status._apply_overkill``: permanent, overflow = -health), so the pop deals
          -health to the children. The record holds neither the Kill flag (+0x74) nor the hit's damage type: Kill is
          False and the children take typeless damage.
        - ShredBloon (a Bloonchipper's shredding bloon, at the tower's position): ``engine.status._new_shred`` from the
          user tower's ShredBloon task (the bloon store weapon of the field nearest the bloon), the per-type rate /
          amount of ``_shred_apply``, the record's remaining; the layers still to take = ceil((remaining - 0.0001) /
          rate) (0 when remaining <= 0.0001: the layer is taken, or a child copy), timer = layers x rate - remaining;
          engine flags no-move, and inactive unless MOAB-class. The accumulated distance (a MOAB's release) is 0.
        - MoveOnCurve (a released bloon on its way back): ``_new_curve`` with the record's remaining, elapsed = 0.8 -
          remaining, its distance already the path end (Apply ran in the game), the control points from
          :meth:`_curve_points` (none in the curve's first frame: the bloon keeps that position until it expires),
          engine flag no-move.
        - The store of each bloon-store weapon: its shredding bloons that were seen with BloonChipperSuck (the
          grabbed ones; a shredding bloon's children carry ShredBloon only).
        BloonChipperSuck (a grab in flight) is not imported: the grab projectile is not, so the bloon is free.
        - BloonSpeedBoost (a sent bloon spawned during the sender's Bloon Boost) not expired: the engine's speed
          status (``engine.tasks.powers_bloon.apply_at_spawn``) with the record's remaining, duration and layers and
          the speed of the sender's Bloon power (:meth:`_boost_scale`).
        - Glue / StrongGlueTop / StrongGlueBottom / Ice / Slow / Permafrost not expired: ``engine.status.apply_status``
          of a StatusEffect task of that type: of the field's towers (the first one in each tower's weapons) and of the
          weapons of the field's track powers used so far (Monkey Glue, no source tower), those whose NumPersists
          equals the record's layers (all when none does), the tower nearest the bloon before a power (speed scale,
          DoT rate, MOAB multipliers, source tower), then the record's
          remaining, duration and layers (+0x68: 1 or -1 for these); the DiminishingReturns the task adds gets the
          DiminishingReturns record's remaining and duration (its count of applications is 1). The DoT timer is the task's InitialTimer (the
          record holds none); a bloon immune to the status or without such a tower on the field keeps none."""
        import math

        from bloonsim.engine.status import (_CURVE, _CURVE_DURATION, _SHRED, _SPEED_BOOST, _SUCK, BF_INACTIVE,
                                            BF_NOMOVE, StatusInstance, _new_curve, _new_shred, apply_status,
                                            set_bloon_flags, status_type_bit)
        from bloonsim.engine.towers import spec

        side = self.ms.sides[s]
        tb = side.bloons
        grabbed = self.grabbed[s]
        alive = set()
        stores = []  # (tower, weapon, ShredBloon task params)
        appliers: dict[int, list[tuple[Any, Any]]] = {}  # Glue / Ice status bit -> [(tower, StatusEffect task)]
        for t in side.towers.values():
            seen_bits: set[int] = set()
            for j, w in enumerate(spec(self.gd, t).weapons):
                if w is None:
                    continue
                for k in w.walk():
                    bit = status_type_bit(k.params.get("Status") or "") if k.type == "StatusEffect" else None
                    if bit in _SLOW_BITS and bit not in seen_bits:
                        seen_bits.add(bit)
                        appliers.setdefault(bit, []).append((t, k))
                if not w.params.get("UseBloonStore") or j >= len(t.weapons) or t.weapons[j] is None:
                    continue
                task = next((k for k in w.walk() if k.params.get("Status") == "ShredBloon"), None)
                stores.append((t, t.weapons[j], task.params if task is not None else {}))
                t.weapons[j].private["bloon_store"] = []
        from bloonsim.match.powers import power_weapon

        for p in fr.powers:  # the field's track powers used so far (Monkey Glue): appliers without a tower
            pd = self.gd.powers.get(self.ctx.names.power(int(p["key"]))) if int(p["uses"]) > 0 else None
            w = power_weapon(self.gd, pd) if pd is not None and pd.category == "Track" else None
            for k in (w.walk() if w is not None else ()):
                bit = status_type_bit(k.params.get("Status") or "") if k.type == "StatusEffect" else None
                if bit in _SLOW_BITS:
                    appliers.setdefault(bit, []).append((None, k))

        prev_curve = {int(b["id"]): (b, f32(float(x["remaining"]))) for b in (self.prev[s].bloons if s in self.prev else ())
                      for x in b["statuses"] if int(x["type"]) == _CURVE and not x["expired"]}

        def nearest(x: float, y: float) -> Any:
            return min(stores, key=lambda e: (e[0].x - x) ** 2 + (e[0].y - y) ** 2) if stores else None

        boost = self._boost_scale(1 - s)
        for b in fr.bloons:
            if b["removed"]:
                continue
            bid = int(b["id"])
            alive.add(bid)
            r = tb.row_of(bid) if bid in tb.id[: tb.n] else None
            tb.statuses.get(bid, {}).pop(_SPEED_BOOST, None)  # set again below while the record holds it
            for st in b["statuses"]:
                typ, rem = int(st["type"]), f32(float(st["remaining"]))
                if typ == _SUCK:
                    grabbed.add(bid)
                if typ == _SPEED_BOOST and not st["expired"] and r is not None and boost is not None:
                    tb.statuses.setdefault(bid, {})[_SPEED_BOOST] = StatusInstance(
                        bit=_SPEED_BOOST, remaining=rem, layers_left=int(st["layers"]), speed_scale=boost,
                        source_player=1 - s, params={"source": "import"}, duration=f32(float(st["duration"])))
                    continue
                if typ == _MLD and not st["expired"] and float(b["health"]) <= 0.0:
                    tb.statuses.setdefault(bid, {})[_MLD] = StatusInstance(
                        bit=_MLD, remaining=-1.0, layers_left=1, permanent=True, params={"flag_0x74": False})
                    tb.overflow[bid] = -f32(float(b["health"]))
                if typ in appliers and not st["expired"] and r is not None:
                    bx, by = float(tb.x[r]), float(tb.y[r])
                    fit = [e for e in appliers[typ] if int(e[1].params.get("NumPersists", -1)) == int(st["layers"])]
                    tower, task = min(fit or appliers[typ], key=lambda e: math.inf if e[0] is None else
                                      (e[0].x - bx) ** 2 + (e[0].y - by) ** 2)
                    tb.statuses.get(bid, {}).pop(typ, None)
                    if apply_status(side, self.gd, ctx, r, task, source_tower=tower.id if tower is not None else None,
                                    source_player=s):
                        inst = tb.statuses[bid][typ]
                        inst.remaining = rem
                        inst.duration = f32(float(st["duration"]))
                        inst.layers_left = int(st["layers"])
                        dr = tb.statuses[bid].get(_DR)
                        rec = next((x for x in b["statuses"] if int(x["type"]) == _DR and not x["expired"]), None)
                        if dr is not None and rec is not None:  # the task's DiminishingReturns: the record's time
                            dr.remaining, dr.duration = f32(float(rec["remaining"])), f32(float(rec["duration"]))
                            dr.params["timers"][typ] = min(dr.params["timers"].get(typ, dr.remaining), dr.remaining)
                    continue
                if typ not in (_SHRED, _CURVE) or st["expired"] or r is None:
                    continue
                e = nearest(float(tb.x[r]), float(tb.y[r]))
                if e is None:
                    continue
                tower, ws, p = e
                name = _BLOON_BY_FLAG.get(int(b["type"]), "")
                moab = int(b["type"]) >= BLOON_TYPE_FLAGS["MOAB"]
                if typ == _CURVE:
                    inst = _new_curve(0.0, tower.id, s)
                    inst.remaining = rem
                    inst.params["elapsed"] = f32(_CURVE_DURATION - rem)
                    cp = self._curve_points(s, b, rem, prev_curve.get(bid))
                    if cp is not None:  # the status keeps its curve in world coordinates (engine.status._curve_apply)
                        from bloonsim.engine.targeting import field_origin

                        ox, oy = field_origin(side)
                        cp = tuple((f32(x + ox), f32(y + oy)) for x, y in cp)
                    inst.params["curve"] = cp
                    tb.statuses.setdefault(bid, {})[_CURVE] = inst
                    set_bloon_flags(side, bid, on=BF_NOMOVE)
                    continue
                rate0 = f32(float(p.get("DamageRate", 0.0)))
                inst = _new_shred(f32(float(st["duration"])), rate0, int(p.get("Amount", 1)),
                                  bool(p.get("ShredsMultipleLayers", False)), tower.id, s)
                rate = max(rate0, f32(0.4)) if moab else rate0
                layers = max(0, math.ceil((float(rem) - 0.0001) / float(rate))) if rate > 0 else 0
                inst.remaining = rem
                inst.params.update(rate=rate, layers=layers, timer=f32(f32(layers * rate) - rem),
                                   elapsed=f32(f32(layers * rate) - rem),
                                   amount={"Ceramic": 1, "MOAB": 100, "BFB": 65, "ZOMG": 65}.get(
                                       name, int(p.get("Amount", 1))))
                tb.statuses.setdefault(bid, {})[_SHRED] = inst
                set_bloon_flags(side, bid, on=BF_NOMOVE | (0 if moab else BF_INACTIVE))
                if bid in grabbed:
                    ws.private["bloon_store"].append(bid)
        grabbed &= alive

    def _curve_points(self, s: int, b: dict[str, Any], rem: float, prev: Any) -> Any:
        """A MoveOnCurve's control points (P0, P1, E, E) (``engine.status._curve_apply``; P0 and P1 come from tower
        RNG at Apply): E = the path position at the bloon's distance (already the end), P0 and P1 solved from the
        bloon's position on the curve in this frame and the previous one (B(t) = u^3 P0 + 3u^2 t P1 + (3u t^2 + t^3)
        E, u = 1 - t, t = elapsed / 0.8 = (0.8 - remaining) / 0.8). None (the bloon keeps its position) without a
        previous frame on the same curve."""
        from bloonsim.engine.status import _CURVE_DURATION

        if prev is None or prev[1] == rem:
            return None
        route = self.routes.routes[s].get(self.routes.resolve(s, int(b["path_index"]), float(b["distance"]),
                                                              *self.ctx.xy(s, float(b["x"]), float(b["y"]))))
        if route is None:
            return None
        ex, ey = (f32(v) for v in route.position_at(f32(float(b["distance"]))))
        rows = []
        for rec, r_ in ((prev[0], prev[1]), (b, rem)):
            t = float(f32(f32(_CURVE_DURATION - r_) / _CURVE_DURATION))
            u = 1.0 - t
            x, y = self.ctx.xy(s, float(rec["x"]), float(rec["y"]))
            k = 3.0 * u * t * t + t ** 3
            rows.append((u ** 3, 3.0 * u * u * t, x - k * ex, y - k * ey))
        (a1, b1, rx1, ry1), (a2, b2, rx2, ry2) = rows
        det = a1 * b2 - a2 * b1
        if abs(det) < 1e-9:
            return None
        p0 = (f32((rx1 * b2 - rx2 * b1) / det), f32((ry1 * b2 - ry2 * b1) / det))
        p1 = (f32((a1 * rx2 - a2 * rx1) / det), f32((a1 * ry2 - a2 * ry1) / det))
        return (p0, p1, (ex, ey), (ex, ey))

    def _put_grabs(self, s: int, fr: "Frame", ctx: Any) -> None:
        """A Bloonchipper grab in flight (a projectile record of a bloon-store weapon's tower whose target carries
        BloonChipperSuck): the weapon's first enabled root task is fired at that bloon as ``engine.weapons.fire``
        does (``spawn_projectile``: ReturnToSender locks the bloon, StartOnTarget runs the collision tasks, so the
        Suck status), then set to the record: position, previous position, elapsed, origin = the record's previous
        position in the first frame the importer saw it (the launch point when that is the grab's first frame:
        StartOnTarget writes the position only); the way back is ``_rts_return_to_origin`` from there. The bloon
        joins the weapon's store after its shredding bloons."""
        from bloonsim.engine.projectiles import _rts_return_to_origin, spawn_projectile
        from bloonsim.engine.tasks import TaskContext, take_snapshot
        from bloonsim.engine.targeting import heading_to
        from bloonsim.engine.towers import spec, weapon_ref
        from bloonsim.engine.weapons import disabled_root_tasks, weapon_camo

        side = self.ms.sides[s]
        tb = side.bloons
        sucked = {int(b["id"]) for b in fr.bloons if not b["removed"]
                  and any(int(x["type"]) == STATUS_FLAGS["BloonChipperSuck"] for x in b["statuses"])}
        origins, recs = self.grab_origin[s], {}
        for t in fr.tasks:
            if t["is_projectile"] and not t["dead"]:
                recs[int(t["id"])] = t
                origins.setdefault(int(t["id"]), (float(t["px"]), float(t["py"])))
        for k in [k for k in origins if k not in recs]:
            del origins[k]
        if not sucked:
            return
        for gid, t in recs.items():
            bid = int(t["target_id"])
            eid = self.tower_ids[s].get(int(t["owner_tower_id"]))
            tower = side.towers.get(eid) if eid is not None else None
            if bid not in sucked or tower is None or bid not in tb.id[: tb.n]:
                continue
            rt = spec(self.gd, tower)
            slot = next((j for j, w in enumerate(rt.weapons) if w is not None and w.params.get("UseBloonStore")
                         and j < len(tower.weapons) and tower.weapons[j] is not None), None)
            if slot is None:
                continue
            ws, w = tower.weapons[slot], rt.weapons[slot]
            off = set(disabled_root_tasks(ws, w))
            i = next((i for i, k in enumerate(w.tasks) if i not in off
                      and (k.params.get("Movement") or {}).get("Type") == "ReturnToSender"), None)
            if i is None:
                continue
            origin = self.ctx.xy(s, *origins[gid])
            r = tb.row_of(bid)
            tp = (float(tb.x[r]), float(tb.y[r]))
            tctx = TaskContext(side=side, gd=self.gd, ctx=ctx, owner_player=tower.owner, tower=tower,
                               weapon_slot=slot, origin=origin, target_bloon=bid, target_point=tp, hit_row=r,
                               modifier_snapshot=take_snapshot(tower), path=(i,), ref=weapon_ref(tower, slot),
                               heading=heading_to(origin[0], origin[1], *tp), can_hit_camo=weapon_camo(self.gd, tower, w))
            p = spawn_projectile(side, self.gd, ctx, w.tasks[i], tctx=tctx)
            p.x, p.y = (f32(v) for v in self.ctx.xy(s, float(t["x"]), float(t["y"])))
            p.prev_x, p.prev_y = (f32(v) for v in self.ctx.xy(s, float(t["px"]), float(t["py"])))
            p.elapsed = f32(float(t["elapsed"]))
            p.private["mv"]["origin"] = (f32(origin[0]), f32(origin[1]))
            _rts_return_to_origin(p)
            ws.private.setdefault("bloon_store", []).append(bid)

    def _track_projectiles(self, s: int, fr: "Frame") -> None:
        """:attr:`proj_track` of field ``s``: per live projectile record its distance travelled (the sum of its
        side-local steps |pos - previous pos| over the frames seen) and the frames seen, counted from the frame it
        was first seen at its launch point (pos == previous pos: the spawn frame, as ``spawn_projectile`` leaves a
        projectile); None for one first seen in flight, and for every projectile after a gap between frames."""
        pv = self.prev.get(s)
        gap = pv is None or int(fr.tick) != int(pv.tick) + 1
        old, new = self.proj_track[s], {}
        for t in fr.tasks:
            if not t["is_projectile"] or t["dead"]:
                continue
            k = int(t["id"])
            x, y = self.ctx.xy(s, float(t["x"]), float(t["y"]))
            px, py = self.ctx.xy(s, float(t["px"]), float(t["py"]))
            d = math.hypot(x - px, y - py)
            if k in old:
                v = old[k]
                new[k] = None if v is None or gap else [v[0] + d, v[1] + 1]
            else:
                new[k] = [0.0, 1] if d == 0.0 else None
        self.proj_track[s] = new

    def _projectile_tasks(self, tower: Any) -> list[tuple[int, tuple[int, ...], Any, Any]]:
        """(weapon slot, index path, task, weapon spec) of every Projectile / RBEProjectile task the tower's weapons
        can fire: root tasks not disabled by the weapon (``disabled_root_tasks``), then the children of every task
        (MultiFire, collision and terminate tasks) not in its ``DisabledTasks``."""
        from bloonsim.engine.towers import spec
        from bloonsim.engine.weapons import disabled_root_tasks

        out = []
        for j, w in enumerate(spec(self.gd, tower).weapons):
            if w is None or j >= len(tower.weapons) or tower.weapons[j] is None:
                continue
            off = set(disabled_root_tasks(tower.weapons[j], w))
            stack = [((i,), k) for i, k in enumerate(w.tasks) if i not in off]
            while stack:
                path, k = stack.pop()
                if k.type in ("Projectile", "RBEProjectile"):
                    out.append((j, path, k, w))
                dis = set(k.params.get("DisabledTasks") or ())
                stack.extend((path + (i,), c) for i, c in enumerate(k.children) if i not in dis)
        return out

    def _projectiles(self, fork: "MatchState", ctx: Any) -> None:
        """The projectiles in flight of the last frames on ``fork``; :attr:`proj_counts` counts per field the
        records imported and dropped by reason. A record is imported only when all of these hold:

        - its owner (tower or aircraft) is on the field;
        - it moved in its frame (pos != previous pos: the direction and the speed are known), or it did not move and
          its recorded elapsed is > 0 (not its spawn frame) and exactly one MotionCurve task of the collision type
          fits it: a projectile at rest past its curve's end (a Spike Factory pile), imported with the curve ended
          and landed, its recorded pierce and elapsed (the conditions on speed, movement and tracking below are for
          the moving ones);
        - exactly one projectile task of :meth:`_projectile_tasks` fits it: the record's collision type equals the
          task's CollisionType and its step |pos - previous pos| equals ``Mod.ProjectileSpeed(Speed) * DT`` (the
          owner's current modifiers) within 1e-3 relative; when several fit, those of a weapon slot with no shot this
          round (the record's ``shots``) are left out (an Apprentice's Fireball and its unfired slot-6 bolt);
        - the task's movement is Forward, or Target without ActivateCutOffFromSpotter;
        - :attr:`proj_track` has it from its spawn frame (its distance travelled and elapsed time are known);
        - a Once projectile (one that keeps a hit memory) has hit nothing yet: its pierce left equals the pierce
          ``spawn_projectile`` gives the task for that owner now (NumPersists, PoppingPower modifiers, ForcePersists),
          so its empty hit memory is exact. Unlimited pierce (-1) and CollisionType None keep no such condition.

        It is made by ``engine.projectiles.spawn_projectile`` from that task (the owner's RNG is restored after it),
        then set to the record: position and previous position, direction = the step's unit vector, pierce left,
        travelled = the tracked distance (the cut-off), elapsed = (frames seen - 1) x DT (the lifetime), a Target
        movement's target = the record's target when that bloon is on the field. The hit memory is empty (the trace
        holds no bloon's hit ring; the bloon record's ``immunity`` is not one): exact for a Once projectile by the
        pierce condition above; an unlimited-pierce Once projectile can hit a bloon it hit before the fork again.
        Not imported: a MarkIDForProjectiles burst's shared hit id, a projectile's MOAB
        hit list, the movements other than Forward / Target (the Bloonchipper grab: :meth:`_put_grabs`)."""
        from bloonsim.constants import COLLISION_TYPES
        from bloonsim.engine.projectiles import homing_set, spawn_projectile
        from bloonsim.engine.tasks import TaskContext, snap_value, take_snapshot
        from bloonsim.engine.towers import weapon_ref
        from bloonsim.engine.weapons import weapon_camo

        for s, side in enumerate(fork.sides):
            n: dict[str, int] = {}
            self.proj_counts[s] = n
            fr = self.prev.get(s)
            if fr is None:
                continue
            tb = side.bloons
            alive = set(tb.id[: tb.n].tolist()) if tb.n else set()
            tasks: dict[int, Any] = {}

            def drop(why: str) -> None:
                n[why] = n.get(why, 0) + 1

            for t in fr.tasks:
                if not t["is_projectile"] or t["dead"]:
                    continue
                gid = int(t["owner_tower_id"])
                eid = self.tower_ids[s].get(gid, self.aircraft_ids[s].get(gid))
                tower = side.towers.get(eid) if eid is not None else None
                if tower is None:
                    drop("owner not on the field")
                    continue
                x, y = self.ctx.xy(s, float(t["x"]), float(t["y"]))
                px, py = self.ctx.xy(s, float(t["px"]), float(t["py"]))
                dx, dy = f32(x - px), f32(y - py)
                step = math.hypot(dx, dy)
                # a record with no step after its spawn frame (elapsed > 0) is a MotionCurve projectile at rest past
                # its curve's end (a Spike Factory pile on the track): imported landed, at its recorded elapsed
                rest = step == 0.0
                if rest and not float(t["elapsed"]) > 0.0:
                    drop("no step in its frame")
                    continue
                if eid not in tasks:
                    tasks[eid] = self._projectile_tasks(tower)
                snap = take_snapshot(tower)
                fit = [c for c in tasks[eid]
                       if COLLISION_TYPES.get(c[2].params.get("CollisionType", "Once"), 1) == int(t["collision"])
                       and ((c[2].params.get("Movement") or {}).get("Type") == "MotionCurve" if rest else
                            abs(float(f32(snap_value(snap, "ProjectileSpeed", f32(float(
                                (c[2].params.get("Movement") or {}).get("Speed", 0.0)))))) * float(DT) - step)
                            <= 1e-3 * step)]
                if len(fit) > 1:  # a weapon slot that has not fired this round launched none of them
                    fit = [c for c in fit if tower.weapons[c[0]].shots_this_round > 0]
                if len(fit) != 1:
                    drop(("no step in its frame" if rest else "no task fits") if not fit else "several tasks fit")
                    continue
                j, path, task, w = fit[0]
                mv = task.params.get("Movement") or {}
                mtype = mv.get("Type")
                if not rest and (mtype not in ("Forward", "Target")
                                 or (mtype == "Target" and mv.get("ActivateCutOffFromSpotter"))):
                    drop(f"movement {mtype}")
                    continue
                trk = [0.0, 0] if rest else self.proj_track[s].get(int(t["id"]))
                if trk is None:
                    drop("first seen in flight")
                    continue
                if rest:
                    fx, fy = f32(0.0), f32(-1.0)
                else:
                    ln = f32(math.sqrt(f32(f32(dx * dx) + f32(dy * dy))))
                    fx, fy = f32(dx / ln), f32(dy / ln)
                hd = math.atan2(float(fx), -float(fy))
                rng = tower.rng_state
                tctx = TaskContext(side=side, gd=self.gd, ctx=ctx, owner_player=tower.owner, tower=tower,
                                   weapon_slot=j, origin=(x, y), modifier_snapshot=snap, path=path,
                                   ref=weapon_ref(tower, j), heading=hd, can_hit_camo=weapon_camo(self.gd, tower, w))
                p = spawn_projectile(side, self.gd, ctx, task, tctx=tctx, heading=hd)
                tower.rng_state = rng  # spread / random orientation draws are the launch's, not this import's
                if p.private["collision"] == COLLISION_TYPES["Once"] and int(t["pierce"]) != p.pierce_left:
                    del side.tasks[p.id]  # it has hit bloons: its hit memory (not recorded) is not empty
                    drop("Once with pierce used")
                    continue
                p.x, p.y, p.prev_x, p.prev_y, p.heading = x, y, px, py, hd
                p.pierce_left = int(t["pierce"])
                p.travelled = f32(trk[0])
                p.elapsed = f32(float(t["elapsed"])) if rest else f32((int(trk[1]) - 1) * float(DT))
                m = p.private["mv"]
                tgt = int(t["target_id"])
                if rest:
                    m["idx"], p.landed = len(m["curves"]), True
                elif mtype == "Forward":
                    m["fdir"] = (fx, fy, hd)
                else:
                    m["dir"], m["travelled"], m["target"] = (fx, fy), p.travelled, None
                    if tgt in alive:
                        homing_set(side, p, tgt)
                drop("imported")

    def _head_spawned(self, s: int, fr: "Frame") -> tuple[str, int] | None:
        """(bloon type, bloons) the sent head spawned since the previous frame of this field, or None."""
        prev = self.prev.get(s)
        if prev is None:
            return None
        ph = [w for w in prev.waves if w["queue"] == 0]
        if not ph:
            return None
        ph.sort(key=lambda w: w["index"])
        h = ph[0]
        k = wave_key(h)
        now = {wave_key(w): w for w in fr.waves if w["queue"] == 0}
        name = _BLOON_BY_FLAG.get(int(h["bloon_type"]), "")
        if k in now:
            d = int(h["count"]) - int(now[k]["count"])
        else:
            d = int(h["count"])
        return (name, d) if d > 0 else None

    # ---- the sent queue -------------------------------------------------------------------------------------------
    def _queue(self, s: int, fr: "Frame", ctx: Any, T: int) -> None:
        from bloonsim.engine.spawning import WaveRuntime, sent_wave_runtime
        from bloonsim.trace.inputs import _find_send

        gd = self.gd
        side = self.ms.sides[s]
        tracks = self.waves[s]
        q = sorted((w for w in fr.waves if w["queue"] == 0), key=lambda w: w["index"])
        out = []
        for i, w in enumerate(q):
            k = wave_key(w)
            tr = tracks.get(k)
            bname = _BLOON_BY_FLAG.get(int(w["bloon_type"]), "?")
            if tr is None:
                qty = int(w["count"])
                bs = _find_send(gd, bname, qty, float(w["interval"]))
                if bs.startswith("?"):  # first seen mid-wave: the closest send of that bloon and spacing
                    bs = _closest_send(gd, bname, qty, float(w["interval"]))
                    qty = int(gd.send(bs).quantity) if not bs.startswith("?") else qty
                tr = _WaveTrack(k, bs, qty, T, T - 1)
                tracks[k] = tr
            if i > 0:
                tr.was_behind = True
            if tr.bloonset.startswith("?"):
                rt = WaveRuntime(bloon=bname, remaining_count=int(w["count"]), interval=f32(float(w["interval"])),
                                 timer=f32(float(w["timer"])), camo=bool(w["camo"]), regrow=bool(w["regen"]),
                                 sent=True, bloonset=tr.bloonset, sender=1 - s)
            else:
                rt = sent_wave_runtime(gd, tr.bloonset, camo=bool(w["camo"]), regrow=bool(w["regen"]), sender=1 - s)
                rt.remaining_count = int(w["count"])
                rt.timer = f32(float(w["timer"]))
            rt.queued_tick = tr.queued_tick
            out.append(rt)
        side.spawner.send_queue = out
        present = {wave_key(w) for w in q}
        for k in [k for k in tracks if k not in present and tracks[k].first_seen < T - 1800]:
            del tracks[k]

    # ---- events ---------------------------------------------------------------------------------------------------
    def _emit(self, kind: str, tick: int, player: int | None, side: int | None, data: dict[str, Any]) -> None:
        """Add an event keeping the log in nondecreasing tick order, the engine's invariant that
        ``EventLog.since`` relies on (it scans back to the first older event). A frame's events mostly carry tick
        ``T - 1``, but a SEND_STARTED of a wave seen queued behind and promoted with one timer increment (or under an
        interval modifier) carries ``starts_tick - 1 = T - 2``, after the same frame's TOWER_PLACED / ... at ``T - 1``:
        appended last, it would hide them from ``since(T - 1)``. It is inserted after the last event with a tick <= its
        own (stable for equal ticks), never before this update's first event (``_ev_mark``: earlier updates' events
        stay where a reader by position, ``live.actuate``'s cursor, left them; with contiguous frames they carry ticks
        <= ``T - 2``, so the order holds; an older one is logged in ``ctx.notes``)."""
        from bloonsim.match.events import Event, EventKind

        e = Event(kind=EventKind(kind), tick=int(tick), player=player, side=side, data=data)
        ev = self.ms.events.events
        lo = min(int(self._ev_mark), len(ev))
        i = len(ev)
        while i > lo and ev[i - 1].tick > e.tick:
            i -= 1
        if i == len(ev):
            self.ms.events.append(e)
        else:
            ev.insert(i, e)
        if i == lo and lo > 0 and ev[lo - 1].tick > e.tick:
            self.ctx.notes.append(f"event {kind} at tick {e.tick} older than the previous frame's events "
                                  f"(tick {ev[lo - 1].tick}): the log is out of order there")

    def _events(self, frames: dict[int, "Frame"], T: int) -> None:
        """Engine events from the frame deltas (event tick = T - 1, the step that produced the frame)."""
        from bloonsim.match.client import is_mirror

        gd, names = self.gd, self.ctx.names
        et = T - 1
        first = self.n == 0
        nfile = len(getattr(gd, "rounds", ()) or ())
        # a match-level round start (both fields, CGameScreen::StartRound); [sandbox] per field (the HUD button)
        for s in ((0, 1) if self.ctx.config.sandbox else (0,)):
            fp = self.prev.get(s)
            if first or fp is None or fp.round is None or s not in frames or frames[s].round is None:
                continue
            r0, r1 = int(fp.round["round"]), int(frames[s].round["round"])
            if r1 > r0:
                data = {"round": r1, "generated": bool(nfile and r1 > nfile)}
                if self.ctx.config.sandbox:
                    self._emit("round_started", et, s, s, {**data, "sandbox": True})
                else:
                    self._emit("round_started", et, None, None, data)
        for s in (0, 1):
            fr = frames.get(s)
            pv = self.prev.get(s)
            if fr is None:
                continue
            ids = self.tower_ids[s]
            if pv is not None and not first:
                old = {int(t["id"]): t for t in pv.towers if not t["removed"]}
                new = {int(t["id"]): t for t in fr.towers if not t["removed"]}
                for gid, t in new.items():
                    sid = ids.get(gid)
                    if sid is None:
                        continue
                    tname = names.tower(int(t["type"]))
                    o = old.get(gid)
                    tw0 = self.ms.sides[s].towers.get(sid)
                    if tw0 is not None and tw0.kind == "subtower":
                        continue  # made by a CreateTower task: the engine emits no TOWER_PLACED for it
                    if o is None:
                        x, y = self.ctx.xy(s, float(t["x"]), float(t["y"]))
                        self._emit("tower_placed", et, s, s, {"tower_id": sid, "type": tname, "x": x, "y": y,
                                                              "cost": float(t["spent"])})
                        continue
                    tw = self.ms.sides[s].towers.get(sid)
                    for path, key in ((0, "ul0"), (1, "ul1")):
                        if int(t[key]) > int(o[key]):
                            self._emit("tower_upgraded", et, s, s, {
                                "tower_id": sid, "path": path, "tier": int(t[key]),
                                "cost": float(int(t["spent"]) - int(o["spent"])),
                                "upgrade_seq": tuple(tw.upgrade_seq) if tw is not None else ()})
                    if int(t["target_mode"]) != int(o["target_mode"]) and int(t["ul0"]) == int(o["ul0"]) \
                            and int(t["ul1"]) == int(o["ul1"]):
                        self._emit("targeting_changed", et, s, s, {"tower_id": sid,
                                                                   "mode": _MODE_BY_FLAG.get(int(t["target_mode"]))})
                for gid, o in old.items():
                    if gid not in new and gid in self.removed_ids[s]:
                        value = int(math.trunc(f32(f32(float(o["spent"])) * f32(float(gd.rules.sell_price_modifier)))))
                        self._emit("tower_sold", et, s, s, {"tower_id": self.removed_ids[s][gid],
                                                            "type": names.tower(int(o["type"])), "value": value})
                pu = {int(p["key"]): int(p["uses"]) for p in pv.powers}
                for p in fr.powers:
                    k = int(p["key"])
                    if k in pu and int(p["uses"]) > pu[k]:
                        pname = names.power(k)
                        pd = gd.powers.get(pname)
                        cat = getattr(pd, "category", "")
                        target = 1 - s if cat == "Bloon" else s
                        self._emit("power_activated", et, s, target, {"power": pname, "category": cat,
                                                                      "uses": int(p["uses"]), "x": None, "y": None})
                lp, ln = (pv.player or {}).get("lives"), (fr.player or {}).get("lives")
                # a mirror's lives come from SetLives (event 9): the engine emits no LIVES_LOST on a mirror field
                # (economy.lose_lives: CGame::ApplyPlayerDamage returns at once on type 1), i.e. on both fields of a
                # spectator and on the other field of a client config (MatchConfig.local_slot: session P's slot 0)
                if not is_mirror(self.ctx.config, s) and lp is not None and ln is not None and int(ln) < int(lp):
                    self._emit("lives_lost", et, s, s, {"amount": int(lp) - int(ln), "lives": int(ln)})
            self._send_events(s, fr, T)

    def _send_events(self, s: int, fr: "Frame", T: int) -> None:
        tracks = self.waves[s]
        q = sorted((w for w in fr.waves if w["queue"] == 0), key=lambda w: w["index"])
        sender = 1 - s
        for w in q:
            tr = tracks.get(wave_key(w))
            if tr is not None and tr.first_seen == T and self.n > 0:
                self._emit("send_queued", T - 1, sender, s, {"bloonset": tr.bloonset, "camo": bool(w["camo"]),
                                                             "regrow": bool(w["regen"]), "accepted": True,
                                                             "posted_tick": -1})
        if not q:
            self.head[s] = None
            return
        h = q[0]
        k = wave_key(h)
        if self.head[s] == k:
            return
        self.head[s] = k
        tr = tracks.get(k)
        if tr is None or tr.started:
            return
        tr.started = True
        if self.n == 0 and int(h["count"]) < tr.quantity:
            pass  # cold start mid-wave: its start is still derived below
        step = float(f32(float(h["interval"])))
        raw = None
        if not tr.bloonset.startswith("?"):
            raw = float(f32(float(self.gd.send(tr.bloonset).interval)))
        n = fresh_increments(step, tr.quantity, int(h["count"]), f32(float(h["timer"])), raw)
        if n is None:
            n = 0 if tr.first_seen == T else 1  # interval modifier: the start is the tick it was first seen as head
        if n == 0:
            starts, etick = T, T - 1
        else:
            starts = T - n
            etick = starts - 1 if tr.was_behind else starts
        self._emit("send_started", etick, sender, s, {"bloonset": tr.bloonset, "starts_tick": starts})

    # ---- tasks ----------------------------------------------------------------------------------------------------
    def _drop_transient_tasks(self) -> None:
        """Tasks the importer's tower creation fired (placement sequences) are not the client's: drop all but the
        persistent tower-modifier auras (``TowerModifier`` without duration, re-applied every tick by the engine)."""
        for side in self.ms.sides:
            if side.tasks:
                keep = {k: v for k, v in side.tasks.items()
                        if getattr(v, "kind", None) == "tower_modifier" and getattr(v, "duration", None) in (None, 0)}
                side.tasks = keep
            side.pending_tasks = []

    # ---- pickups ----------------------------------------------------------------------------------------------------
    def _task_class(self, vtable: int) -> str:
        classes = getattr(self.ctx.names, "classes", None) or {}
        return str(classes.get(int(vtable)) or PICKUP_VTABLES.get(int(vtable), ""))

    def _pickup_task(self, s: int, owner_gid: int) -> tuple[int, dict[str, Any] | None]:
        """(engine id of the owner tower or 0, the params of its Collectable task or None)."""
        sid = self.tower_ids[s].get(int(owner_gid)) if owner_gid else None
        t = self.ms.sides[s].towers.get(sid) if sid is not None else None
        if t is None:
            return 0, None
        key = (str(t.type_name), tuple(t.upgrade_seq))
        if key not in self._pickup_params:
            found: dict[str, Any] | None = None
            try:
                stack = [task for w in self.gd.resolved(*key).weapons if w is not None for task in w.tasks]
            except Exception:  # noqa: BLE001 - a type the data cannot resolve: the defaults
                stack = []
            while stack and found is None:
                task = stack.pop(0)
                if task.type == "Collectable" and not task.params.get("Bank"):
                    found = dict(task.params)
                stack.extend(task.children)
            self._pickup_params[key] = found
        return int(t.id), self._pickup_params[key]

    def _pickup_value(self, s: int, p: dict[str, Any] | None) -> float:
        """The expected money of a pickup of the Collectable task ``p`` (module docstring; 0 without ``p``)."""
        if not p:
            return 0.0
        rng = p.get("MoneyRange") or (0, 0)
        lo, hi = f32(float(rng[0])), f32(float(rng[1]))
        inc = p.get("MoneyRangeIncreasePerRound")
        if inc is not None:
            r = f32(float(int(self.ms.sides[s].round.round)))
            lo, hi = f32(f32(r * f32(float(inc[0]))) + lo), f32(f32(r * f32(float(inc[1]))) + hi)
        mul = f32(float(getattr(self.gd.rules, "collectable_income_mul", 1.0)))
        return float(math.trunc(f32(f32(lo + f32(f32(hi - lo) * f32(0.5))) * mul)))

    def _pickups_of(self, s: int, fr: "Frame", T: int) -> None:
        """Field ``s``'s ``CCollectableTask`` records -> :attr:`pickups` (module docstring)."""
        from bloonsim.engine.collectables import CollectableState

        prev = self.pickups[s]
        cur: dict[int, tuple[Any, int]] = {}
        for k in getattr(fr, "tasks", None) or ():
            if not self._task_class(int(k.get("vtable") or 0)).endswith(PICKUP_TASK):
                continue  # (a sim export's task records carry no vtable)
            ptr, dead = int(k.get("ptr") or 0), bool(k.get("dead"))
            old = prev.get(ptr)
            if old is not None and not old[0].alive:
                old = None  # a dead pickup's memory reused by a new one
            if old is None and dead:
                continue  # never seen alive: nothing to collect
            x, y = self.ctx.xy(s, float(k["x"]), float(k["y"]))
            if old is None:
                owner, found = self._pickup_task(s, int(k.get("owner_tower_id") or 0))
                p = found or {}
                self._pickup_n += 1
                c = CollectableState(
                    id=PICKUP_ID_BASE + self._pickup_n, owner_tower=owner, owner_player=s, x=x, y=y,
                    value=self._pickup_value(s, p), money_multiplier=float(p.get("MoneyMultiplier", 1.0)),
                    # the task's Duration (the ctor's -1 = never expires when it has none), else the farm's
                    duration=f32(float(p.get("Duration", -1.0) if found is not None else PICKUP_DURATION_S)),
                    collection_radius=f32(float(p.get("CollectionRadius", 0.0))),
                    bonus_manual=f32(float(p.get("BonusMultiplierForManualCollection", 0.0))),
                    click_only=bool(p.get("ClickOnly", False)), moving=False,
                    params={k2: v for k2, v in p.items() if k2 not in ("Tasks", "Movement")})
                old = (c, T)
            c, born = old
            c.x, c.y = x, y
            c.elapsed = f32(float(max(0, T - born)) * float(DT))
            if dead and c.alive:
                self._note_collect(s, c, T)
            c.alive = not dead
            cur[ptr] = (c, born)
        for ptr, (c, _born) in prev.items():
            if ptr not in cur and c.alive:
                self._note_collect(s, c, T)
        self.pickups[s] = cur

    def _note_collect(self, s: int, c: Any, T: int) -> None:
        """[W2 belief fix 3] A pickup of field ``s`` gone before its duration ran out was collected: its expected
        value goes to :attr:`collected` (``(engine tick, value)``), which :meth:`cash_estimate` credits."""
        dur = float(c.duration)
        if dur > 0 and float(c.elapsed) >= dur - 2.0 * float(DT):
            return  # expired
        if not c.owner_tower or c.owner_tower not in self.ms.sides[s].towers:
            return  # its farm was sold (the pickups go with it) or is unknown: not a collection
        self.collected[s].append((int(T) - 1, float(c.value) * float(c.money_multiplier or 1.0)))

    def _put_pickups(self) -> None:
        """The alive pickups into ``side.tasks`` after the kept tasks, in the frame's task order."""
        for s, side in enumerate(self.ms.sides):
            for c, _born in self.pickups[s].values():
                if c.alive:
                    side.tasks[c.id] = c


def _create_tower_task(gd: "GameData", tower: Any, sub_type: str) -> Any:
    """[fork-subtowers] ``tower``'s CreateTower task that builds ``sub_type`` at its current tiers (its weapons'
    task trees, children included), else None."""
    from bloonsim.engine.subtowers import tower_ref_name

    try:
        rt = gd.resolved(tower.type_name, tuple(tower.upgrade_seq))
    except Exception:  # noqa: BLE001 - an unknown type / sequence: no task
        return None
    stack = [tk for w in rt.weapons if w is not None for tk in w.tasks]
    while stack:
        tk = stack.pop()
        if tk.type == "CreateTower" and tower_ref_name(tk.params.get("TowerType", "")) == sub_type:
            return tk
        stack.extend(getattr(tk, "children", ()) or ())
    return None


def _closest_send(gd: "GameData", bloon: str, count: int, interval: float) -> str:
    best, err = None, 1e9
    sends = gd.sends.values() if isinstance(gd.sends, dict) else gd.sends
    for sd in sends:
        if sd.bloon == bloon and int(sd.quantity) >= int(count):
            e = abs(float(sd.interval) - float(interval)) * 1000 + (int(sd.quantity) - int(count))
            if e < err:
                best, err = sd.name, e
    return best if best is not None else f"?{bloon}x{count}@{interval:g}"


def state_from_frame(snap: "LiveSnapshot", ctx: LiveContext) -> "MatchState":
    """Import one snapshot into a fresh ``MatchState`` (no history: no events, path-0-first upgrade order, sends
    identified from their current count). The fork base when only one snapshot is available."""
    return Importer(ctx, events=False).update(snap)


def snapshots_of(frames: Iterable["Frame"], *, slots: tuple[int, ...] = (0, 1),
                 clock: Callable[[], float] | None = None) -> Iterable["LiveSnapshot"]:
    """Group a frame stream (file order) into per-tick snapshots (``trace.diff.group_ticks``)."""
    from bloonsim.live.memstate import LiveSnapshot
    from bloonsim.trace.diff import group_ticks

    for i, (t, by_slot) in enumerate(group_ticks(frames, slots=slots)):
        yield LiveSnapshot(tick=int(t), frames=dict(by_slot), t_read=clock() if clock else math.nan, seq=i)
