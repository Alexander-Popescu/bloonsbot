"""Send inference: which sends the opponent bought, recovered from the bloons that appear on our own track.

A player does not see the opponent's send menu or queue (``VisibilityConfig.opponent_send_queue`` HIDDEN). It sees
bloons appear at the start of its own track, and it knows the natural round schedule. This module turns that into
**inferred waves**, each with the set of bloonsets that could have produced it and the resulting price / eco
interval. Only the :class:`~bloonsim.match.observation.Observation` is read (``my_board.bloons``, ``events``
``round_started``); the natural schedule comes from the round files.

Engine facts used (``engine.spawning``, ``engine.bloons.add_bloon``):

* a sent wave spawns one bloon every ``step = (Quantity x Interval) / Quantity`` (float32) from the queue head; its
  timer starts at ``-step``, so its first bloon comes ``ceil(2 step / dt)`` ticks after it became head
  (:func:`first_delay_ticks`); only the head spawns, so **waves never interleave** and a different
  (bloon, camo, regrow) signature always starts a new wave;
* when the head finishes, the next queued wave becomes head on the next tick: back to back, the gap between the last
  bloon of a wave and the first of the next is ``1 + first delay`` ticks, about twice the within-wave step, which is
  what separates two consecutive waves of the same send;
* a new bloon is created at distance 0 and does not move in its spawn tick, and it cannot be targeted in that tick:
  with an observation every tick (``decision_period_ticks = 1``) **every** spawned bloon is seen at distance 0
  exactly once (with coarser observations its spawn tick is estimated from its distance and engine speed and a
  bloon popped between two observations can be missed: the bounds then hold only for what was seen);
* natural spawns land on the same entrance on most maps, so the expected natural spawns of the tick (exact float32
  recurrence of ``natural_wave_runtime``/``tick_wave`` from the visible ``round_started`` tick) are removed first;
  generated (freeplay) rounds and an opponent Cobra (whose BloonAdjustment changes natural bloons) make the leftover
  spawns *uncertain*: they count for the lower cash bound only;
* Bloon Boost (Boosts Only) changes only the speed of sent bloons (``SpeedMultiplier`` 1.2), not the spawn spacing.

Inference per wave: the candidates are the bloonsets of that bloon type whose step matches every within-wave gap
(+-``tol`` ticks) and whose quantity equals the bloon count once the wave is closed; a one-bloon wave keeps every
one-bloon set of its type unless it came back to back, when the gap identifies its step. A wave that matches nothing
falls back to "k waves of one set" decompositions, else to a per-bloon price range. Price and eco per candidate:
``analysis.sends.catalogue_for_round`` (Monkey Town from the visible board, camo/regrow from the bloons).
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache
from typing import TYPE_CHECKING, Any, Iterable

from bloonsim.constants import DT
from bloonsim.f32 import f32

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.observation import BloonView, Observation


# ------------------------------------------------------------------------------------------------------------------
# send timing (float32 recurrences of engine.spawning)
# ------------------------------------------------------------------------------------------------------------------

@lru_cache(maxsize=None)
def send_step(quantity: int, interval: float) -> float:
    """``sent_wave_runtime``: ``step = f32(f32(q x Interval) / q)``."""
    iv = f32(interval)
    dur = f32(float(quantity) * iv)
    return f32(dur / float(quantity)) if quantity > 0 else 0.0


@lru_cache(maxsize=None)
def spawn_offsets(quantity: int, interval: float) -> tuple[int, ...]:
    """Tick offsets (0 = the first tick the wave is head) at which each bloon of a fresh sent wave spawns."""
    step = send_step(quantity, interval)
    t = f32(-f32(interval))  # [p-wave] the timer starts at the raw -Interval
    out: list[int] = []
    k = 0
    while len(out) < quantity and k < 1_000_000:
        t = f32(t + DT)
        if t >= step:
            t = f32(t - step)
            out.append(k)
        k += 1
    return tuple(out)


def first_delay_ticks(quantity: int, interval: float) -> int:
    """Ticks from the wave becoming head (tick 0) to its first spawn tick."""
    offs = spawn_offsets(quantity, interval)
    return offs[0] if offs else 0


def gaps(quantity: int, interval: float) -> tuple[int, ...]:
    offs = spawn_offsets(quantity, interval)
    return tuple(b - a for a, b in zip(offs, offs[1:]))


# ------------------------------------------------------------------------------------------------------------------
# the natural schedule
# ------------------------------------------------------------------------------------------------------------------

def natural_spawn_ticks(gd: "GameData", round_index: int, start_tick: int) -> list[tuple[int, str, bool, bool]] | None:
    """(tick, bloon, camo, regrow) of every natural spawn of ``round_index`` started at ``start_tick`` (its waves
    tick in the start tick: the round starts in ROUND_START_TIMERS, before ROUND_SPAWNING). None for a generated
    (freeplay) round: its waves come from the round RNG."""
    from bloonsim.engine.spawning import natural_wave_runtime

    if not 0 <= round_index < len(gd.rounds):
        return None
    rnd = gd.rounds[round_index]
    waves = [natural_wave_runtime(w, gd.rules, generated=rnd.generated) for w in rnd.waves]
    out: list[tuple[int, str, bool, bool]] = []
    k = 0
    live = [w for w in waves if w.remaining_count > 0]
    while live and k < 2_000_000:
        for w in live:
            w.timer = f32(w.timer + DT)
            if w.timer >= w.interval:
                w.timer = f32(w.timer - w.interval)
                w.remaining_count -= 1
                out.append((start_tick + k, w.bloon, bool(w.camo), bool(w.regrow)))
        live = [w for w in live if w.remaining_count > 0]
        k += 1
    return out


# ------------------------------------------------------------------------------------------------------------------
# results
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class WaveCandidate:
    bloonset: str
    waves: int  # how many waves of this set explain the bloons (1 unless a fallback decomposition)
    cost: float  # total
    eco: float  # total income change


@dataclass(slots=True)
class InferredWave:
    """One sent wave (or an ambiguous group of bloons) seen on our track."""

    index: int
    bloon: str
    camo: bool
    regrow: bool
    ticks: list[int]  # spawn ticks of the bloons seen
    certain: bool = True  # False: could be natural (freeplay / Cobra) or children: lower cash bound only
    boosted: bool = False  # an opponent Bloon Boost was active (speed only; kept for reports)
    gap_before: int | None = None  # ticks since the previous wave's last spawn (None: first wave)
    back_to_back: bool = False  # it became head right after the previous wave (it was queued)
    closed: bool = False
    candidates: list[WaveCandidate] = field(default_factory=list)
    fallback: str = ""  # "" | "decomposed" | "per_bloon"
    #: purchase tick bounds (inclusive)
    buy_lo: int = 0
    buy_hi: int = 0

    @property
    def first_tick(self) -> int:
        return self.ticks[0]

    @property
    def last_tick(self) -> int:
        return self.ticks[-1]

    @property
    def count(self) -> int:
        return len(self.ticks)

    @property
    def cost_lo(self) -> float:
        return min((c.cost for c in self.candidates), default=0.0)

    @property
    def cost_hi(self) -> float:
        return max((c.cost for c in self.candidates), default=0.0)

    @property
    def eco_lo(self) -> float:
        return min((c.eco for c in self.candidates), default=0.0)

    @property
    def eco_hi(self) -> float:
        return max((c.eco for c in self.candidates), default=0.0)

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(sorted({c.bloonset for c in self.candidates}))

    def describe(self) -> str:
        mods = ("+c" if self.camo else "") + ("+r" if self.regrow else "")
        cands = "|".join(f"{c.waves}x{c.bloonset}" for c in self.candidates) or "?"
        return (f"#{self.index} {self.count}x{self.bloon}{mods} t{self.first_tick}-{self.last_tick} [{cands}] "
                f"${self.cost_lo:.0f}-{self.cost_hi:.0f} eco {self.eco_lo:+.1f}..{self.eco_hi:+.1f}"
                + ("" if self.certain else " (uncertain)") + (" open" if not self.closed else ""))


# ------------------------------------------------------------------------------------------------------------------
# the tracker
# ------------------------------------------------------------------------------------------------------------------

@dataclass(slots=True)
class _Spawn:
    tick: int
    bloon: str
    camo: bool
    regrow: bool
    certain: bool


class SendInference:
    """Feed every Observation to :meth:`update`; read :attr:`waves` (closed and open, in order).

    ``latency_ticks``: the network delay from a purchase to the wave entering our queue (0 in the simulator today;
    ``UnknownsConfig.network_latency_s``), used for the purchase windows."""

    TOL = 2  # ticks of slack on every spacing comparison (float32 carry, observation timing)

    def __init__(self, gd: "GameData", me: int, *, map_name: str | None = None, map_side: str | None = None,
                 latency_ticks: int = 0, queue_size: int | None = None) -> None:
        from bloonsim.constants import SEND_QUEUE_SIZE

        self.gd = gd
        self.me = me
        self._tol = self.TOL  # widened by the observation period (spawn ticks estimated from distances)
        self.latency_ticks = int(latency_ticks)
        self.queue_size = int(queue_size or SEND_QUEUE_SIZE)
        self.send_node: int | None = None
        if map_name and map_side:
            try:
                self.send_node = int(gd.map(map_name).sides[map_side].bloon_send_path)
            except Exception:  # noqa: BLE001 - unknown map: no route filter
                self.send_node = None
        self.waves: list[InferredWave] = []
        self._known: dict[int, tuple[str, int, float]] = {}  # id -> (type, route, distance) at the last observation
        self._last_tick: int | None = None
        self._natural: Counter = Counter()  # (tick, bloon, camo, regrow) -> expected natural spawns
        self._natural_unknown_from: int | None = None  # tick from which natural spawns are unknown (freeplay)
        self._round = 0
        self._boost_until = -1
        self._cobra = False
        self._monkey_town = False
        self._by_bloon: dict[str, list[Any]] = {}
        self._cat_round = -1
        self.round_starts: dict[int, int] = {}  # round -> tick
        self.unexplained: list[_Spawn] = []

    # ------------------------------------------------------------------ catalogue
    def _variants(self, bloon: str, camo: bool, regrow: bool) -> list[Any]:
        """Send variants of ``bloon`` with these modifiers (MOAB-class: unmodified), every set unlocked by now."""
        from bloonsim.analysis.sends import catalogue_for_round

        if self._cat_round != self._round:
            self._by_bloon = {}
            for v in catalogue_for_round(self.gd, max(self._round, 0), monkey_town=self._monkey_town,
                                         include_locked=True):
                if v.unlock_round > max(self._round, 0):
                    continue  # bloonset locked for an opponent without unlock reducers
                self._by_bloon.setdefault(v.bloon, []).append(v)
            self._cat_round = self._round
        vs = self._by_bloon.get(bloon, [])
        out = [v for v in vs if (v.moab or (v.camo == camo and v.regrow == regrow))]
        if not out:  # modifiers unexplained (e.g. locked camo): price the plain set, flagged by the caller
            out = [v for v in vs if not v.camo and not v.regrow]
        return out

    # ------------------------------------------------------------------ main entry
    def update(self, obs: "Observation") -> list[InferredWave]:
        """Ingest one observation; returns the waves whose state changed (new, grown or closed)."""
        touched: dict[int, InferredWave] = {}
        self._round = int(obs.round)
        period = obs.tick - self._last_tick if self._last_tick is not None else 1
        self._tol = self.TOL + max(0, period - 1)
        self._scan_events(obs)
        self._scan_board(obs)
        spawns = self._new_spawns(obs)
        for s in spawns:
            w = self._add_spawn(s)
            touched[w.index] = w
        # close the open wave when no continuation is possible any more
        if self.waves and not self.waves[-1].closed:
            w = self.waves[-1]
            if obs.tick - 1 - w.last_tick > self._max_step(w) + self._tol:
                self._close(w)
                touched[w.index] = w
        self._last_tick = obs.tick
        return list(touched.values())

    def _scan_events(self, obs: "Observation") -> None:
        opp = 1 - self.me
        for e in obs.events:
            k = e.kind.value
            if k == "round_started":
                r = int(e.data.get("round", -1))
                if r < 0 or r in self.round_starts:
                    continue
                self.round_starts[r] = int(e.tick)
                sched = natural_spawn_ticks(self.gd, r, int(e.tick))
                if sched is None:
                    self._natural_unknown_from = int(e.tick)
                else:
                    self._natural_unknown_from = None
                    for t, b, c, g in sched:
                        self._natural[(t, b, c, g)] += 1
            elif k == "power_activated" and e.player == opp:
                pw = str(e.data.get("power", ""))
                pd = self.gd.powers.get(pw)
                if pd is not None and getattr(pd, "category", "") == "Bloon":
                    self._boost_until = max(self._boost_until, int(e.tick) + int(math.ceil(12.0 / DT)) + 60)

    def _scan_board(self, obs: "Observation") -> None:
        towers = obs.opponent_board.towers or ()
        tt, path, tier = _monkey_town_upgrade()
        self._cobra = any(t.type_name == "CobraMonkey" for t in towers)
        mt = any(t.type_name == tt and (t.p1 if path == 0 else t.p2) >= tier for t in towers)
        if mt != self._monkey_town:
            self._monkey_town = mt
            self._cat_round = -1

    def _new_spawns(self, obs: "Observation") -> list[_Spawn]:
        """Bloons that appeared at our entrance since the previous observation, natural spawns removed."""
        from bloonsim.engine.bloons import bloon_speed, late_speed_factor

        bloons = obs.my_board.bloons or ()
        prev_tick = self._last_tick
        period = (obs.tick - prev_tick) if prev_tick is not None else 1
        cur: dict[int, tuple[str, int, float]] = {}
        fresh: list[tuple[int, "BloonView"]] = []
        off_route: list[tuple[int, "BloonView"]] = []
        for b in bloons:
            cur[b.id] = (b.type_name, b.route, b.distance)
            if b.id in self._known:
                continue
            if period <= 1:
                if b.distance != 0.0:
                    continue  # a child or a bloon that moved: not a fresh spawn
                tick = obs.tick - 1
            else:
                try:
                    v = float(bloon_speed(self.gd, b.type_name, max(self._round, 1))) * \
                        float(late_speed_factor(max(self._round, 1))) * float(DT)
                except Exception:  # noqa: BLE001
                    v = 0.0
                if v <= 0.0:
                    continue
                age = int(round(b.distance / v)) if b.distance > 0 else 0
                if age > period + 1:
                    continue
                tick = obs.tick - 1 - age  # it does not move in its spawn tick
            if self.send_node is not None and b.route != self.send_node:
                off_route.append((tick, b))  # a natural spawn on another entrance
            else:
                fresh.append((tick, b))
        self._known = cur
        # spawns on another entrance are natural: they consume their expectations first, so that a send spawning
        # in the same tick on the send entrance is not taken for that natural bloon
        for tick, b in off_route:
            self._take_natural(tick, (b.type_name, bool(b.camo), bool(b.regrow)), period, any_type=True)
        if not fresh:
            return []
        fresh.sort(key=lambda x: (x[0], x[1].id))
        out: list[_Spawn] = []
        for tick, b in fresh:
            sig = (b.type_name, bool(b.camo), bool(b.regrow))
            if self._take_natural(tick, sig, period):
                continue
            certain = True
            if self._natural_unknown_from is not None and tick >= self._natural_unknown_from:
                certain = False
            if self._cobra and self._natural_left_near(tick, period):
                certain = False
            out.append(_Spawn(tick, b.type_name, sig[1], sig[2], certain))
        # forget natural expectations that are long past
        if obs.tick % 600 == 0:
            for key in [k for k in self._natural if k[0] < obs.tick - 600]:
                del self._natural[key]
        return out

    def _take_natural(self, tick: int, sig: tuple[str, bool, bool], period: int, *, any_type: bool = False) -> bool:
        # the natural schedule is exact (float32 recurrence from the round start tick): with an observation every
        # tick a natural spawn is matched in its own tick only
        win = range(tick, tick + 1) if period <= 1 else range(tick - period, tick + 2)
        for t in win:  # exact signature first
            key = (t, sig[0], sig[1], sig[2])
            if self._natural.get(key, 0) > 0:
                self._natural[key] -= 1
                return True
        for t in win:  # natural statuses can differ (immunities, Cobra adjustments): same type
            for key, n in self._natural.items():
                if n > 0 and key[0] == t and key[1] == sig[0]:
                    self._natural[key] -= 1
                    return True
        if self._cobra or any_type:  # a Cobra can rank natural bloons up: any natural spawn of the window
            for t in win:
                for key, n in self._natural.items():
                    if n > 0 and key[0] == t:
                        self._natural[key] -= 1
                        return True
        return False

    def _natural_left_near(self, tick: int, period: int) -> bool:
        lo, hi = tick - max(1, period) - 60, tick + 60
        return any(n > 0 and lo <= k[0] <= hi for k, n in self._natural.items())

    # ------------------------------------------------------------------ waves
    def _max_step(self, w: InferredWave) -> int:
        steps = [g for c in w.candidates for g in gaps(*self._qi(c.bloonset))] or [0]
        return max(steps)

    def _qi(self, bloonset: str) -> tuple[int, float]:
        d = self.gd.send(bloonset)
        return int(d.quantity), float(d.interval)

    def _add_spawn(self, s: _Spawn) -> InferredWave:
        w = self.waves[-1] if self.waves else None
        if w is not None and not w.closed and (w.bloon, w.camo, w.regrow) == (s.bloon, s.camo, s.regrow) \
                and self._continues(w, s.tick):
            w.ticks.append(s.tick)
            w.certain = w.certain and s.certain
            self._refine(w)
            return w
        if w is not None and not w.closed:
            self._close(w)
        prev = self.waves[-1] if self.waves else None
        nw = InferredWave(index=len(self.waves), bloon=s.bloon, camo=s.camo, regrow=s.regrow, ticks=[s.tick],
                          certain=s.certain, boosted=s.tick <= self._boost_until,
                          gap_before=(s.tick - prev.last_tick) if prev is not None and prev.certain else None)
        self.waves.append(nw)
        self._refine(nw)
        return nw

    def _continues(self, w: InferredWave, tick: int) -> bool:
        g = tick - w.last_tick
        k = w.count  # index of the gap this spawn would close (0-based)
        for c in w.candidates:
            q, iv = self._qi(c.bloonset)
            if c.waves != 1 or k >= q:
                continue
            gs = gaps(q, iv)
            if abs(gs[k - 1] - g) <= self._tol:
                return True
        return False

    def _refine(self, w: InferredWave) -> None:
        """Candidates consistent with the bloons seen so far (open) or exactly (closed)."""
        vs = self._variants(w.bloon, w.camo, w.regrow)
        gs_seen = [b - a for a, b in zip(w.ticks, w.ticks[1:])]
        cands: list[WaveCandidate] = []
        for v in vs:
            q = v.quantity
            if w.count > q or (w.closed and w.count != q):
                continue
            g = gaps(q, v.interval)
            if any(abs(g[i] - x) > self._tol for i, x in enumerate(gs_seen)):
                continue
            # the wave became head at the earliest the tick after the previous wave's last spawn, so its first
            # bloon is at least 1 + first delay later (equal when it was queued: back to back)
            if w.gap_before is not None and w.gap_before < 1 + first_delay_ticks(q, v.interval) - self._tol:
                continue
            cands.append(WaveCandidate(v.bloonset, 1, float(v.cost), float(v.eco)))
        if not cands and w.closed:
            cands = self._fallback(w, vs)
        w.candidates = cands
        self._window(w)

    def _fallback(self, w: InferredWave, vs: list[Any]) -> list[WaveCandidate]:
        out = []
        for v in vs:
            q = v.quantity
            if q > 0 and w.count % q == 0 and w.count > q:
                k = w.count // q
                out.append(WaveCandidate(v.bloonset, k, float(v.cost) * k, float(v.eco) * k))
        if out:
            w.fallback = "decomposed"
            return out
        w.fallback = "per_bloon"
        w.certain = False
        if not vs:
            return [WaveCandidate("?", 0, 0.0, 0.0)]
        lo = min(vs, key=lambda v: v.cost / max(v.quantity, 1))
        hi = max(vs, key=lambda v: v.cost)
        n_lo = int(math.ceil(w.count / max(lo.quantity, 1)))
        return [WaveCandidate(lo.bloonset, n_lo, float(lo.cost) * n_lo, float(lo.eco) * n_lo),
                WaveCandidate(hi.bloonset, w.count, float(hi.cost) * w.count, float(hi.eco) * w.count)]

    def _close(self, w: InferredWave) -> None:
        w.closed = True
        self._refine(w)

    def _window(self, w: InferredWave) -> None:
        """Purchase tick bounds: bought before it became head (``start``), and only once the receiver's queue had
        a free slot, i.e. after the wave ``queue_size`` places earlier left the queue (its last spawn)."""
        delays = [first_delay_ticks(*self._qi(c.bloonset)) for c in w.candidates if c.bloonset != "?"] or [0]
        start_lo = w.first_tick - max(delays) - self._tol
        start_hi = w.first_tick - min(delays) + self._tol
        prev = self.waves[w.index - 1] if w.index > 0 else None
        w.back_to_back = prev is not None and prev.certain and start_lo <= prev.last_tick + 1
        lat = self.latency_ticks
        hi = start_hi - lat
        if w.back_to_back and prev is not None:
            hi = min(hi, prev.last_tick + 1 - lat)
        # earliest: the wave queue_size places earlier had left the receiver's queue (the sender's mirror); only
        # certain waves count (an uncertain one may be natural)
        before = [x for x in self.waves[:w.index] if x.certain]
        j = len(before) - self.queue_size
        lo_q = (before[j].last_tick - lat - self._tol) if j >= 0 else 0
        lo = lo_q if w.back_to_back else max(lo_q, start_lo - lat - self._tol)
        w.buy_lo = max(0, min(lo, hi))
        w.buy_hi = max(w.buy_lo, hi)

    # ------------------------------------------------------------------ hidden sends
    def hidden_capacity(self) -> int:
        """At most this many bought sends are not visible yet (queued behind the spawning head, or in flight)."""
        open_head = bool(self.waves) and not self.waves[-1].closed and self.waves[-1].certain
        return max(0, self.queue_size - (1 if open_head else 0))

    def earliest_hidden_buy(self) -> int:
        """Earliest purchase tick of a send not seen yet: the queue had room, so the wave ``queue_size - 1``
        places before the last seen one had left it."""
        seen = [x for x in self.waves if x.certain]
        j = len(seen) - self.queue_size
        return max(0, seen[j].last_tick - self.latency_ticks - self._tol) if j >= 0 and seen else 0


@lru_cache(maxsize=1)
def _monkey_town_upgrade() -> tuple[str, int, int]:
    from bloonsim.unknowns import UnknownsConfig

    return tuple(UnknownsConfig().monkey_town_upgrade)  # type: ignore[return-value]


def summarize(waves: Iterable[InferredWave]) -> list[str]:
    return [w.describe() for w in waves]
