"""Natural waves and the sent-wave queue of one field: the ROUND_SPAWNING phase.  [WS2]

Engine rules (ES §2.1 step 4, §8.3; research/rounds.md §2), all CONFIRMED:
* ``CRoundManager::Process``: ``CRound::Process``, then every natural wave of the current round (in parallel),
  then the **head** of the sent queue only. New bloons go to the back of the bloon vector. They do not move,
  and cannot be targeted, until the next tick.
* ``CBloonWave``: ``interval = duration / count``. Each tick: ``timer += dt``; ``mult`` = product of the
  wave's modifier ``IntervalMult``s. A modifier whose remaining time is < 0 is dropped, otherwise its
  remaining time drops by dt. ``if timer >= interval*mult``: spawn ONE bloon and ``timer -= interval*mult``.
  All float32.
  * Natural waves: ``timer = -eff_start``, ``duration = max(Duration, 0.1) * BloonSpawnTimeMul * BloonSpawnGapMul``
    (multipliers applied at parse time) -> bloon i at ``eff_start + i*interval``.
  * Sent waves: ``timer = -Interval``, ``duration = Quantity*Interval``, **no** time multipliers -> bloon k
    (1-based) at about ``(k+1)*Interval`` after the wave becomes head. When the head finishes, it is deleted;
    the next wave becomes head and starts ticking on the **next** tick. A wave that arrives in an empty queue
    is head at once and ticks in its arrival tick (G4, ES §8.3: the network message is applied before that
    tick's ``CRoundManager::Process``; observed on Battles TV mirrors).
* ``SpawnBloon``: decrement the count, build the bloon, add Camo/Regen if flagged, add the Freeplay status when
  round > TargetRound, then ``engine.bloons.add_bloon(sent=...)``.
* ``IsBloonSendQueueFull`` (size >= ``SEND_QUEUE_SIZE`` = 5) is only tested by the *sender* on its mirror
  (``match.sends``); the receiving field enqueues every arriving wave, so its queue may exceed 5.

WS2 notes:
* The parse-time multipliers are applied here in float32, one rounding per operation (``CRoundFactory::Create``
  keeps them in float crypt-vars), from the raw ``WaveDef`` fields. Generated (freeplay) rounds skip the 0.1 s
  duration clamp (``ConstructFreeplayRound`` scales ``count * interval`` directly, research/rounds.md §6), so a
  non-positive interval spawns one bloon per tick.
* ``CRoundFactory::ModifyWave`` (natural waves only): ``BloonsForcedCamo`` sets camo; its ``DisableRegenBloons``
  regen clear is overwritten by the IsRegen read that follows it in ``Create``; ``BloonLevelOffsets`` is reported as
  unimplemented when non-empty (empty in every Assault rule file).
* A wave enqueued into an empty queue is head at once; phase NETWORK (which enqueues it) runs before
  ROUND_SPAWNING, so it ticks in its arrival tick (G4 closed; the old WORK_BREAKDOWN WS2 one-tick wait is gone).
* The sent queue is processed every tick, between rounds too (``CRoundManager::Process`` is not gated on the
  round being active).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from typing import TYPE_CHECKING

from bloonsim.constants import DT, MIN_WAVE_DURATION_S, SEND_QUEUE_SIZE
from bloonsim.f32 import f32

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.data.rounds import RoundDef, WaveDef
    from bloonsim.data.rules import RulesInfo
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.state import SideState, SpawnModifierInstance
    from bloonsim.match.state import MatchState

#: SBloonSpawnModifier "Affects" flag for player-sent bloons (ES §8.1, §9.3)
AFFECTS_PLAYER_SENT = 4


@dataclass(slots=True)
class WaveModifier:
    """(IntervalMult, RemainingTime, id) copied from a spawn modifier into a sent wave (ES §8.1, §9.3)."""

    modifier_id: int
    interval_multiplier: float
    remaining: float  # float32


@dataclass(slots=True)
class WaveRuntime:
    bloon: str
    remaining_count: int
    interval: float  # float32 duration / count
    timer: float  # float32; starts at -eff_start (natural) or -Interval (sent)
    camo: bool = False
    regrow: bool = False
    sent: bool = False
    modifiers: list[WaveModifier] = field(default_factory=list)
    #: sent waves: the bloonset name and attacker, for events/observations
    bloonset: str = ""
    sender: int | None = None
    #: [WS2] tick in which a sent wave entered the receiver's queue (-1 for natural waves); read by observations
    queued_tick: int = -1

    @property
    def finished(self) -> bool:
        return self.remaining_count <= 0


@dataclass(slots=True)
class SideSpawnerState:
    natural_waves: list[WaveRuntime] = field(default_factory=list)  # current round
    #: Sent queue (``rm+0x48``). Index 0 is the head: it is spawning, or starts ticking next tick if just promoted.
    send_queue: list[WaveRuntime] = field(default_factory=list)
    #: [pwf] the field owner's own sends under ``BloonSpawnSendToSelf`` (Play With Fire): the game's second sent queue
    #: (trace wave records ``queue`` 1; Battles TV interchange 230913 field 0 from tick 1701: player 0's BlueSpaced1
    #: sends, five at once, the head spawning on its own timer beside queue 0). Index 0 is the head, as ``send_queue``.
    self_queue: list[WaveRuntime] = field(default_factory=list, metadata={"digest": "unless_default"})
    #: [WS9] CBloonManager+0x3148: natural spawns so far (match-cumulative; IncreaseSpawnCounter @0x10010d488)
    spawn_counter: int = 0


def wave_timing(wave: "WaveDef", rules: "RulesInfo", *, generated: bool = False) -> tuple[float, float]:
    """[WS2] (eff_start, eff_duration) in float32, as ``CRoundFactory::Create`` @0x1000938ea /
    ``ConstructFreeplayRound`` @0x100093680: ``(start, duration) *= (TimeMul, f32(GapMul * TimeMul))`` (one mulps;
    the file round clamps ``duration <= 0.1`` to 0.1 first)."""
    tm = f32(rules.bloon_spawn_time_mul)
    gm = f32(rules.bloon_spawn_gap_mul)
    start = f32(f32(wave.start_time_raw) * tm)
    d = f32(wave.duration_raw)
    if not generated:
        d = d if d > MIN_WAVE_DURATION_S else f32(MIN_WAVE_DURATION_S)
    dur = f32(d * f32(gm * tm))
    return start, dur


def spawn_window(rnd: "RoundDef", rules: "RulesInfo") -> float:
    """[WS2] ``CRound::GetDuration``: max(eff_start + eff_duration) over the waves (float32), 0 for no waves."""
    w = 0.0
    for wave in rnd.waves:
        s, d = wave_timing(wave, rules, generated=rnd.generated)
        w = max(w, f32(s + d))
    return w


def natural_wave_runtime(wave: "WaveDef", rules: "RulesInfo", *, generated: bool = False,
                         ctx: "StepContext | None" = None) -> WaveRuntime:
    """[WS2] A natural ``CBloonWave`` after ``ModifyWave``."""
    start, dur = wave_timing(wave, rules, generated=generated)
    count = int(wave.count)
    interval = f32(dur / float(count)) if count > 0 else 0.0
    camo = bool(wave.is_camo) or (wave.bloon in tuple(rules.bloons_forced_camo))
    # CRoundFactory::Create @0x1000938ea reads IsRegen after ModifyWave, so DisableRegenBloons (ModifyWave's regen
    # clear, rules +0x18c) does not reach a file wave; generated waves are never regen
    regrow = bool(wave.is_regen)
    if rules.bloon_level_offsets and ctx is not None:
        ctx.report_unimplemented("rules.BloonLevelOffsets")
    return WaveRuntime(bloon=wave.bloon, remaining_count=count, interval=interval, timer=f32(-start), camo=camo,
                       regrow=regrow, sent=False)


def load_round(side: "SideState", gd: "GameData", ctx: "StepContext", rnd: "RoundDef") -> None:
    """Start-of-round: build the natural WaveRuntimes (parse-time multipliers) and set the round's spawn window."""
    rules = gd.rules
    side.spawner.natural_waves = [natural_wave_runtime(w, rules, generated=rnd.generated, ctx=ctx)
                                  for w in rnd.waves]
    side.round.spawn_window = spawn_window(rnd, rules)


def has_finished_spawning(side: "SideState") -> bool:
    """``CRoundManager::HasRoundFinishedSpawning``: every natural wave spawned all its bloons."""
    return all(w.finished for w in side.spawner.natural_waves)


def is_send_queue_full(side: "SideState") -> bool:
    return len(side.spawner.send_queue) >= SEND_QUEUE_SIZE


def sent_wave_runtime(gd: "GameData", bloonset: str, *, camo: bool, regrow: bool, sender: int | None,
                      modifiers: list["SpawnModifierInstance"] | None = None) -> WaveRuntime:
    """[WS2] ``SWaveInfo`` of a send: no time multipliers; ``interval = (Quantity*Interval)/Quantity``.

    [p-wave] The timer starts at the raw ``-Interval`` (``SWaveInfo+0xc``), not at ``-interval``: the two differ by a
    float32 ulp when the round trip through the duration rounds (YellowGroup1: Quantity 5, Interval 0.06 ->
    interval 0.059999995). Session P frame 14507: the local YellowGroup1 on the opponent mirror's queue shows
    ``interval`` 0.059999994933605194 and ``timer`` -0.05999999865889549 (= -f32(0.06)). The spawn ticks do not change
    (only that set rounds, and its ticks are the same either way); the carried remainder does by an ulp."""
    sd = gd.send(bloonset)
    q = int(sd.quantity)
    iv = f32(sd.interval)
    dur = f32(float(q) * iv)
    interval = f32(dur / float(q)) if q > 0 else 0.0
    mods = [WaveModifier(m.id, m.interval_multiplier, f32(m.remaining))
            for m in (modifiers or ()) if m.affects & AFFECTS_PLAYER_SENT]
    return WaveRuntime(bloon=sd.bloon, remaining_count=q, interval=interval, timer=f32(-iv), camo=camo,
                       regrow=regrow, sent=True, modifiers=mods, bloonset=bloonset, sender=sender)


def enqueue_sent_wave(side: "SideState", gd: "GameData", ctx: "StepContext", bloonset: str, *, camo: bool,
                      regrow: bool, sender: int) -> bool:
    """``SendBloonWave`` on the receiving field (called when the network message arrives). Copies the field's
    alive PlayerSent spawn modifiers as WaveModifiers. Always returns True: the receiver never refuses a wave.

    [fix-sends] CONFIRMED: ``CGameScreen::HandleSentBloonWave`` @0x1004dcf4e calls ``SendBloonWave(..., sendNet=0)``
    (@0x1004dd1b3) with no queue test, and ``SendBloonWave`` @0x1001567ae has none either; the only callers of
    ``IsBloonSendQueueFull`` are the sender's ``CBloonSpawningScreen::SendBloons`` (@0x1004b4c06, on its mirror) and
    ``battle_cards::can_use_bloon_card`` (@0x10012ef63). So a queue can exceed ``SEND_QUEUE_SIZE`` when the sender's
    mirror runs ahead (the swamp Battles TV trace holds 6 waves on field 0 in frame 3659).

    The SEND_QUEUED event is emitted by the caller (WS5's ``sent_wave`` network handler, with ``accepted``)."""
    w = sent_wave_runtime(gd, bloonset, camo=camo, regrow=regrow, sender=sender, modifiers=side.spawn_modifiers)
    w.queued_tick = ctx.tick
    sp = side.spawner
    was_empty = not sp.send_queue
    sp.send_queue.append(w)
    if was_empty:
        # G4: head at once, ticked by this tick's ROUND_SPAWNING (NETWORK runs before it)
        _emit_started(side, ctx, w, starts_tick=ctx.tick)
    return True


def enqueue_self_wave(side: "SideState", gd: "GameData", ctx: "StepContext", bloonset: str, *, camo: bool,
                      regrow: bool, sender: int) -> None:
    """[pwf] ``BloonSpawnSendToSelf`` (``Modes/PlayWithFire.mode``): the send also enters its sender's own field, in
    the second sent queue, in the same tick as the receiver's copy (Battles TV interchange 230913: wave id 123 first
    listed in frame 1701 on both fields, timer -Interval + dt on each). Same wave info and modifiers as a received
    send."""
    w = sent_wave_runtime(gd, bloonset, camo=camo, regrow=regrow, sender=sender, modifiers=side.spawn_modifiers)
    w.queued_tick = ctx.tick
    if getattr(side.spawner, "self_queue", None) is None:
        side.spawner.self_queue = []
    side.spawner.self_queue.append(w)


def apply_modifier_to_waves(side: "SideState", mod: "SpawnModifierInstance") -> None:
    """[WS2] ``CRoundManager::ApplyModifierToWaves``: a new PlayerSent spawn modifier is copied into every queued
    sent wave (called by WS4 when a Bloon Boost arrives)."""
    if not (mod.affects & AFFECTS_PLAYER_SENT):
        return
    for w in side.spawner.send_queue:
        w.modifiers.append(WaveModifier(mod.id, mod.interval_multiplier, f32(mod.remaining)))


def _emit_started(side: "SideState", ctx: "StepContext", w: WaveRuntime, *, starts_tick: int) -> None:
    from bloonsim.match.events import Event, EventKind

    ctx.emit(Event(kind=EventKind.SEND_STARTED, tick=ctx.tick, player=w.sender, side=side.index,
                   data={"bloonset": w.bloonset, "starts_tick": starts_tick}))


def tick_wave(side: "SideState", gd: "GameData", ctx: "StepContext", w: WaveRuntime) -> int | None:
    """[WS2] ``CBloonWave::Process`` for one tick; returns the id of the bloon spawned, if any (at most one)."""
    from bloonsim.engine.bloons import add_bloon

    dt = ctx.dt
    w.timer = f32(w.timer + dt)
    mult = 1.0
    if w.modifiers:
        keep = []
        for m in w.modifiers:
            if m.remaining < 0:
                continue
            mult = f32(mult * f32(m.interval_multiplier))
            m.remaining = f32(m.remaining - dt)
            keep.append(m)
        w.modifiers = keep
    thr = f32(w.interval * mult)
    if w.timer >= thr:
        w.timer = f32(w.timer - thr)
        w.remaining_count -= 1
        bloon, camo, regrow = w.bloon, w.camo, w.regrow
        if not w.sent:
            # [WS9] CBloonWave::SpawnBloon 0x10034acbb-0x10034acce: natural spawns only, on a copy of the wave info
            sp = side.spawner
            sp.spawn_counter = (sp.spawn_counter + 1) & 0xFFFFFFFF
            cnt = adjustment_count(ctx.ms, side.index)
            if cnt:
                bloon, camo, regrow = apply_bloon_adjustments(sp.spawn_counter, cnt, _adjust_seed(ctx), bloon, camo,
                                                              regrow)
        return add_bloon(side, gd, ctx, bloon, sent=w.sent, camo=camo, regrow=regrow)
    return None


def wave_remaining_ticks(w: WaveRuntime, dt: float = DT) -> int:
    """[hooks] Ticks of :func:`tick_wave` this wave still needs to spawn its ``remaining_count`` bloons, counted
    from its next tick as head: the exact float32 recurrence, Bloon Boost ``IntervalMult`` wave modifiers
    included (their own remaining time and expiry; a modifier only counts down while its wave ticks). Pure: the
    wave is not modified. A queued wave behind the head starts on the tick after the head's last spawn; the
    caller adds that."""
    left = w.remaining_count
    if left <= 0:
        return 0
    # interval/timer/remaining are stored float32 already (sent_wave_runtime, tick_wave)
    mods = tuple((f32(m.interval_multiplier), m.remaining) for m in w.modifiers) if w.modifiers else ()
    return _remaining_ticks(w.interval, w.timer, left, mods, dt if dt is DT else f32(dt))


@lru_cache(maxsize=8192)
def _remaining_ticks(interval: float, timer: float, left: int, mods: tuple[tuple[float, float], ...],
                     dt: float) -> int:
    t = timer
    rem = [r for _, r in mods]
    mults = [m for m, _ in mods]
    live = list(range(len(mods)))
    ticks = 0
    while left > 0:
        ticks += 1
        t = f32(t + dt)
        mult = 1.0
        if live:
            keep = []
            for i in live:
                if rem[i] < 0:
                    continue
                mult = f32(mult * mults[i])
                rem[i] = f32(rem[i] - dt)
                keep.append(i)
            live = keep
        thr = f32(interval * mult)
        if t >= thr:
            t = f32(t - thr)
            left -= 1
        if ticks > 50_000_000:  # pragma: no cover - defensive (interval far beyond any data)
            raise ValueError("wave_remaining_ticks: wave never finishes")
    return ticks


#: ``apply_rank_increase`` table @0x100b12210 (10 entries)
RANK_UP: dict[str, str] = {"Red": "Blue", "Blue": "Green", "Green": "Yellow", "Yellow": "Pink", "Pink": "Black",
                           "Black": "Zebra", "White": "Zebra", "Lead": "Rainbow", "Zebra": "Rainbow",
                           "Rainbow": "Ceramic"}


def adjustment_count(ms: "Any", field_index: int) -> int:
    """``CBloonManager+0x314c`` of a field: the opponent's live Cobra BloonAdjustment tasks (engine.tasks.special)."""
    if ms is None or len(ms.sides) < 2:
        return 0
    other = ms.sides[1 - field_index]
    return sum(int(t.flags.get("bloon_adjustment", 0)) for t in other.towers.values())


def _adjust_seed(ctx: "StepContext") -> int:
    if ctx.unknowns.bloon_adjustment_seed != "current":
        ctx.report_unknown("bloon_adjustment_seed", ctx.unknowns.bloon_adjustment_seed)
    return int(ctx.ms.round.round_seed)


def apply_bloon_adjustments(counter: int, count: int, seed: int, bloon: str, camo: bool,
                            regrow: bool) -> tuple[str, bool, bool]:
    """[WS9] ``CBloonManager::ApplyBloonAdjustments`` @0x10010d2ea (CONFIRMED, ES §6.1d): ``m = counter % 5``; for
    each ``k < count`` with ``m == ((5 - k) mod 2^32) % 5``: MINSTD seeded with ``(counter + seed) mod 2^32`` (0 ->
    1), then ``k // 5 + 1`` draws; ``state % 3`` picks camo / (Red ? rank-up : regen) / rank-up (table
    @0x100b12210)."""
    from bloonsim.rng import MinStdRand, minstd_next

    m = counter % 5
    for k in range(count):
        if m != ((5 - k) & 0xFFFFFFFF) % 5:
            continue
        s = MinStdRand.seeded((counter + seed) & 0xFFFFFFFF).state
        for _ in range(k // 5 + 1):
            s = minstd_next(s)
            pick = s % 3
            if pick == 0:
                camo = True
            elif pick == 1 and bloon != "Red":
                regrow = True
            else:
                bloon = RANK_UP.get(bloon, bloon)
    return bloon, camo, regrow


def fast_forward_natural_waves(side: "SideState", gd: "GameData", ctx: "StepContext", seconds: float) -> int:
    """[WS2] Advance this field's natural waves by ``seconds`` of ROUND_SPAWNING ticks without creating the bloons
    (for ``match.scenario`` ``time_into_round``: the scenario lists the bloons already on the track itself).

    Runs the exact float32 ``CBloonWave`` recurrence for ``round(seconds / dt)`` ticks; every spawn it skips
    decrements the wave count and advances the spawn-pattern rotation, as a real spawn would. Skipped bloons never
    join the natural list. Returns the number of bloons skipped."""
    from bloonsim.engine.bloons import _advance_pattern

    n_ticks = max(0, int(round(float(seconds) / float(ctx.dt))))
    dt = ctx.dt
    skipped = 0
    for _ in range(n_ticks):
        for w in side.spawner.natural_waves:
            if w.finished:
                continue
            w.timer = f32(w.timer + dt)
            if w.timer >= w.interval:
                w.timer = f32(w.timer - w.interval)
                w.remaining_count -= 1
                skipped += 1
                _advance_pattern(side, gd)
    return skipped


def process_spawning(ms: "MatchState", gd: "GameData", ctx: "StepContext") -> None:
    """Phase ROUND_SPAWNING for field ``ctx.slot``."""
    assert ctx.slot is not None
    side = ms.sides[ctx.slot]
    sp = side.spawner
    for w in sp.natural_waves:
        if not w.finished:
            tick_wave(side, gd, ctx, w)
    if sp.send_queue:
        head = sp.send_queue[0]
        if not head.finished:
            tick_wave(side, gd, ctx, head)
        if head.finished:
            sp.send_queue.pop(0)
            if sp.send_queue:
                _emit_started(side, ctx, sp.send_queue[0], starts_tick=ctx.tick + 1)
    if getattr(sp, "self_queue", None):  # (a state pickled before [pwf] has no self_queue)
        # [pwf] the second queue runs beside the first, head only, in the same way
        head = sp.self_queue[0]
        if not head.finished:
            tick_wave(side, gd, ctx, head)
        if head.finished:
            sp.self_queue.pop(0)
