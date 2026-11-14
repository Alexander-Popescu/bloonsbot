"""Round flow: start timers, round start on both fields, per-field completion, host scheduling.  [WS2]

Engine rules (ES §2.4; they correct research/economy_and_rules.md §6), CONFIRMED unless noted:

* **Round 1**: at match start each client adds a timer of ``InitialRoundDelay`` (6 s) for round 1. With float32
  accumulation it fires on tick 360.
* **ROUND_START_TIMERS** (``UpdateRoundStartTimer``, before both fields): every timer ``elapsed += dt``. When
  ``elapsed >= threshold`` and ``round > current``, start that round. Timers for already-started rounds are
  discarded, and the earliest timer for a round wins.
* **Start of round r** (``CGameScreen::StartRound``):
  * ``StartNextRound`` on **both** fields' round managers: load the waves (``engine.spawning.load_round``), set
    ``SideState.round`` (active, spawn window), and run ``phases.ROUND_START_HOOKS`` for each field.
  * The host reseeds every tower (``engine.towers.reseed_all_towers``) and seeds both round factories with the
    round seed (``RoundState.round_rng``; freeplay via ``engine.freeplay``).
  * The host adds the fail-safe timer ``window(r) + 10 + r``.
* **ROUND_END_CHECK** (per field, end of its CGame::Process): the field completes its round when the round is
  active, every natural wave finished spawning, the game is not over, and (``PauseBetweenRounds`` true) the
  natural-bloon list is empty (``SideState.round.natural_alive == 0``). Sent bloons and children never hold a
  round open. On completion:
  * emit ROUND_COMPLETED and run ``phases.ROUND_END_HOOKS`` for this field (the bank pays here, per field);
  * pattern modifier reset.
* **Scheduling by the host** (``UnknownsConfig.host_slot``, INFERRED slot 0):
  * host completes: timer +4.5 s; if the guest had already completed (its message arrived), also +2.0 s;
  * the guest's completion travels as a ``round_complete`` message (``match.network``): on arrival the host adds
    +4.0 s;
  * the fail-safe from the round start.
  So ``start(r+1) = min(hostDone+4.5, guestMsg+4.0, hostDone+2.0 if guest already done, start(r)+window+10+r)``.

WS2 notes:
* Every timer is a float32 accumulator ``{threshold, elapsed, round}``. A timer added during tick t is first
  advanced in the ROUND_START_TIMERS phase of tick t (if added in PRE before it) or t+1 (if added later in t).
* [a0] With ``UnknownsConfig.round_timer_list`` "game" (the default, what ``trace.diff`` runs, and what the C++ engine
  ``cpp/full/fs_round.cpp`` runs natively since sim-a0-cpp) the timer list is the game's ``CGameScreen+0x1148`` vector,
  entry for entry (the trace's ``timer`` records, compared since ROADMAP A0). "legacy" (selectable, Python-only) appends
  every timer and drops all timers of a round when it starts, with the same round start ticks. CONFIRMED game rules:
  * ``AddTimer`` @0x1004d2ade (every add: StartGame's round 1, the fail-safe, the scheduling timers, a spectator's
    recorded start) **drops** the new timer when an existing timer for the same round has less time left:
    ``f32(new.threshold - new.elapsed) > f32(old.threshold - old.elapsed)`` (``ucomiss; ja`` 0x1004d2b49-0x1004d2b4c,
    strict: a tie is added); otherwise it is appended (:func:`add_timer`). The dropped timer could only have fired
    after the kept one, so round starts do not change.
  * ``UpdateRoundStartTimer`` @0x1004cc506 walks the vector once: ``elapsed += dt``; a due timer (``elapsed >=
    threshold``) for a round above the current one is erased in that pass and marks the round as fired; a timer for
    a round at or below the current one is erased (after its increment); ``StartRound`` runs after the loop
    (tail call 0x1004cc64b). So a non-due timer for the round that just started (typically the fail-safe after a
    completion timer fired) stays listed, advanced, in the round-start frame and is erased in the next tick's pass
    (Training trace btdb_20261017_163257 frames 2191 / 2192: ``(2, 22.675)`` listed at 2191 beside the new
    ``(3, 21.136, 0.0)``, gone at 2192). ``StartRound`` touches the vector only through ``AddTimer`` (0x1004d2d3d).
* Call order inside ``StartRound`` follows the addresses in ES §2.4 / §7.2: StartNextRound on both fields (slot
  order; each field's ROUND_START_HOOKS run right after its own load, the events being synchronous), then the
  fail-safe timer, then the round seed, then ReSeedTowers.
* Round seed: a round is generated from the seed held when it starts; the next seed is sent right after
  (``UnknownsConfig.round_seed_source``). [RE-BLOONS] CONFIRMED the sent value never changes within an app session
  (CRoundFactory+0xa8 = clock() at construction), so with the default "constant" every round reseeds the factory
  RNG with the same value. Both fields always get the same generated round (OPEN: on the host, StartRound
  @0x1004d2d8b reseeds only the opponent slot's factory; the local factory's reseed path was not traced).
* The sim keeps both fields in one state, so the guest starts each round at the host's start time (synced
  clocks). ``host_start_round`` messages are posted for observers and have no effect on arrival
  (:func:`handle_host_start_round`).
* Hooks owned by other workstreams that are still ``NotImplemented`` are reported (``UNIMPLEMENTED``) instead of
  aborting the round flow; ``reseed_all_towers`` is skipped when no field has towers (it is a no-op then).
* [spectator] ``MatchConfig.spectator`` (both fields mirrors, Battles TV): no round-1 timer and no scheduling;
  ``HostStartRound`` inputs add a timer that fires at once (:func:`spectator_round_timer`) and the start skips the
  host part (``start_round(host=False)``); ``HostRoundScheduled`` reseeds the towers (:func:`spectator_reseed`).
* [client] A guest client (``MatchConfig.local_slot`` != ``host_slot``; ``match.client``): its own round-1 timer
  (StartGame, ``(1, 6.0)`` from the first frame of the session P trace), no scheduling (its completion only sends
  SOpponentRoundComplete, 0x1004d7928; the mirror's completion schedules nothing), ``start_round(host=False)``
  (0x1004d2ca1-0x1004d2cb4: +0x1070 != 0), and every later timer from ``HostRoundScheduled(round, threshold)``:
  ``HandleHostStartingARound`` @0x1004dbd36 = ReSeedTowers (:func:`spectator_reseed`) + ``AddTimer`` of the
  converted threshold (:func:`message_timer`). Session P (wattle_resorts, guest): the 17 round starts and all 68
  timer-list changes are reproduced from the recorded messages (``tests/trace_real/test_private_wattle_session_p.py``,
  ``test_private_park_economy.py::test_guest_round_timers_are_the_host_messages``).
* :func:`handle_round_complete` / :func:`handle_host_start_round` are registered at import time with
  ``match.network.register_handler`` (WS5's delivery registry) for ``round_complete`` / ``host_start_round``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from bloonsim.constants import (
    FAILSAFE_EXTRA_S,
    NEXT_ROUND_AFTER_GUEST_COMPLETE_S,
    NEXT_ROUND_AFTER_HOST_COMPLETE_S,
    NEXT_ROUND_BOTH_COMPLETE_HOST_LAST_S,
    SLOT_ORDER,
)
from bloonsim.f32 import f32

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.data.rounds import RoundDef
    from bloonsim.engine.phases import StepContext
    from bloonsim.match.state import MatchState, NetMessage, RoundTimer


def round_def(ms: "MatchState", gd: "GameData", round_index: int) -> "RoundDef":
    """File round, or the generated freeplay round for ``round_index`` (consumes the round RNG)."""
    if 0 <= round_index < len(gd.rounds):
        return gd.rounds[round_index]
    from bloonsim.engine.freeplay import construct_freeplay_round

    return construct_freeplay_round(round_index, ms.round.round_rng, gd.rules)


def _host(ms: "MatchState") -> int:
    return int(ms.config.unknowns.host_slot)


def game_timer_list(ms: "MatchState") -> bool:
    """[a0] ``UnknownsConfig.round_timer_list == "game"``: the game's timer list (AddTimer drop, erase in the next
    pass; the default, ported to the C++ engine); "legacy" keeps the pre-A0 list (module notes)."""
    return ms.config.unknowns.round_timer_list == "game"


def add_timer(ms: "MatchState", timer: "RoundTimer") -> bool:
    """[a0] ``CGameScreen::AddTimer`` @0x1004d2ade: append ``timer`` unless an existing timer for the same round has
    less time left (``f32(new.threshold - new.elapsed) > f32(old.threshold - old.elapsed)``, strict; a NaN compares
    false and the timer is added). Returns whether it was added. With ``round_timer_list`` "legacy" every timer is
    appended."""
    if game_timer_list(ms):
        left = f32(f32(timer.threshold) - f32(timer.elapsed))
        for t in ms.round.timers:
            if t.round == timer.round and left > f32(f32(t.threshold) - f32(t.elapsed)):
                return False
    ms.round.timers.append(timer)
    return True


def schedule(ms: "MatchState", ctx: "StepContext", round_index: int, delay: float, reason: str) -> None:
    """Add a round-start timer (host side, through :func:`add_timer`) and post ``host_start_round`` to the guest
    (the message and the event do not depend on whether ``AddTimer`` kept the timer)."""
    from bloonsim.match import network
    from bloonsim.match.events import Event, EventKind
    from bloonsim.match.state import RoundTimer

    thr = f32(delay)
    add_timer(ms, RoundTimer(threshold=thr, elapsed=0.0, round=round_index, reason=reason))
    ctx.emit(Event(kind=EventKind.ROUND_SCHEDULED, tick=ctx.tick, player=_host(ms),
                   data={"round": round_index, "delay": thr, "reason": reason}))
    network.post(ms, ctx, _host(ms), "host_start_round",
                 {"round": round_index, "start_time": ms.time + thr, "reason": reason})


def _run_hooks(ms: "MatchState", gd: "GameData", ctx: "StepContext", slot: int, hooks: tuple[str, ...]) -> None:
    from bloonsim.engine.phases import resolve

    prev = ctx.slot
    ctx.slot = slot
    try:
        for dotted in hooks:
            fn = resolve(dotted)
            try:
                fn(ms, gd, ctx)
            except NotImplementedError:
                ctx.report_unimplemented(f"phase:hook:{dotted}")
    finally:
        ctx.slot = prev


def _next_round_seed(ms: "MatchState", ctx: "StepContext") -> int:
    """[RE-BLOONS] CONFIRMED: the seed sent with every SHostStartingARound is the global CRoundFactory+0xa8, set once
    to ``clock()`` in its constructor (@0x10009345c-0x100093461) and never written again (StartRound @0x1004d2d6d,
    HandleEvent(CRoundEndedEvent) @0x1004d7a1a). "constant": one draw per match (the clock value is not
    reproducible), reused every round; "stream": a fresh draw per round (old model)."""
    src = ctx.unknowns.round_seed_source
    if src == "constant":
        if not ms.round.round_seed:
            ms.round.round_seed = ms.rng.get("host.round_seed").minstd_seed()
        return ms.round.round_seed
    if src != "stream":
        ctx.report_unknown("round_seed_source", f"{src!r} not implemented; using the stream")
    return ms.rng.get("host.round_seed").minstd_seed()


def _spectator(ms: "MatchState") -> bool:
    return bool(getattr(ms.config, "spectator", False))


def _schedules(ms: "MatchState") -> bool:
    """[client] Whether this sim runs the host scheduler (``match.client.schedules_rounds``): not a spectator, not
    a guest client."""
    from bloonsim.match.client import schedules_rounds

    return schedules_rounds(ms.config, _host(ms))


def start_round(ms: "MatchState", gd: "GameData", ctx: "StepContext", round_index: int, *,
                host: bool = True) -> None:
    """``CGameScreen::StartRound`` @0x1004d2c58. ``host=False`` ([spectator], CGameScreen+0x1070 != 0 and +0x1074 == 0:
    0x1004d2ca1-0x1004d2cb4 jumps to 0x1004d2e26) runs only ``StartNextRound`` on both fields: no fail-safe timer, no
    new round seed, no ReSeedTowers."""
    from bloonsim.engine import phases
    from bloonsim.engine.spawning import load_round
    from bloonsim.match.events import Event, EventKind
    from bloonsim.rng import MinStdRand

    rs = ms.round
    rs.current = round_index
    rs.round_started_at = ms.time
    rs.host_completed_at = None
    rs.guest_completed_at = None
    if game_timer_list(ms):
        # [a0] the game's StartRound does not touch the timer list (only AddTimer below): a non-due timer for this
        # round stays until the next ROUND_START_TIMERS pass erases it. In the timer flow the list holds no earlier
        # round here; a direct call (scenario, tests) jumping rounds drops those
        rs.timers = [t for t in rs.timers if t.round >= round_index]
    else:
        rs.timers = [t for t in rs.timers if t.round > round_index]
    # the round is generated from the seed currently held by both round factories
    if ctx.unknowns.round_seed_source == "constant" and not rs.round_seed:
        rs.round_seed = _next_round_seed(ms, ctx)  # [RE-BLOONS] the app-session constant exists from the start
    rs.round_rng = MinStdRand.seeded(rs.round_seed)
    rnd = round_def(ms, gd, round_index)
    ctx.emit(Event(kind=EventKind.ROUND_STARTED, tick=ctx.tick,
                   data={"round": round_index, "generated": bool(rnd.generated)}))
    prev = ctx.slot
    for slot in SLOT_ORDER:
        side = ms.sides[slot]
        sr = side.round
        sr.round = round_index
        sr.active = True
        sr.completed_at = None
        ctx.slot = slot
        load_round(side, gd, ctx, rnd)
        ctx.slot = prev
        _run_hooks(ms, gd, ctx, slot, phases.ROUND_START_HOOKS)
    if not host:
        return
    # host: fail-safe timer start + window + 10 + r
    if not ctx.unknowns.failsafe_uses_spawn_window:
        ctx.report_unknown("failsafe_uses_spawn_window", "only the spawn window is implemented")
    window = ms.sides[_host(ms)].round.spawn_window
    schedule(ms, ctx, round_index + 1, f32(f32(window + FAILSAFE_EXTRA_S) + float(round_index)), "failsafe")
    # host: the next round seed, sent with SHostStartingARound to both round factories
    rs.round_seed = _next_round_seed(ms, ctx)
    rs.round_rng = MinStdRand.seeded(rs.round_seed)
    # host: ReSeedTowers (a no-op without towers)
    if any(s.towers for s in ms.sides):
        from bloonsim.engine import towers

        try:
            towers.reseed_all_towers(ms)
        except NotImplementedError:
            ctx.report_unimplemented("engine.towers.reseed_all_towers")


def sandbox_start_round(ms: "MatchState", gd: "GameData", ctx: "StepContext", slot: int, round_index: int) -> None:
    """[sandbox] ``CRoundManager::StartRound(round)`` @0x100157070 on field ``slot`` only (Sandbox HUD button): the
    round from the factory (freeplay from the current round RNG past the file rounds), round number, spawn window
    (+0x3c = CRound::GetDuration), active (+0x40), CRoundStartedEvent (this field's ROUND_START_HOOKS). Nothing else:
    no fail-safe timer, no round seed, no ReSeedTowers (those belong to CGameScreen::StartRound)."""
    from bloonsim.engine import phases
    from bloonsim.engine.spawning import load_round
    from bloonsim.match.events import Event, EventKind

    rs = ms.round
    rs.current = round_index
    rs.round_started_at = ms.time
    rnd = round_def(ms, gd, round_index)
    ctx.emit(Event(kind=EventKind.ROUND_STARTED, tick=ctx.tick, player=slot, side=slot,
                   data={"round": round_index, "generated": bool(rnd.generated), "sandbox": True}))
    side = ms.sides[slot]
    sr = side.round
    sr.round = round_index
    sr.active = True
    sr.completed_at = None
    prev = ctx.slot
    ctx.slot = slot
    try:
        load_round(side, gd, ctx, rnd)
    finally:
        ctx.slot = prev
    _run_hooks(ms, gd, ctx, slot, phases.ROUND_START_HOOKS)


def process_round_start_timers(ms: "MatchState", gd: "GameData", ctx: "StepContext") -> None:
    """Phase ROUND_START_TIMERS (match level). On tick 0 it also creates the round-1 timer."""
    from bloonsim.match.events import Event, EventKind
    from bloonsim.match.state import RoundTimer

    rs = ms.round
    # [sandbox] CGameScreen::Process never calls StartGame when SandboxGame == 1 (0x1004ce9b5-0x1004ce9c9): no round 1
    # [spectator] every round start (round 1 too) is a HostStartRound input from the recorded round record
    # [client] a guest sets its own StartGame timer (session P frame 1: (1, 6.0) on the guest, no host message)
    if (ctx.tick == 0 and rs.current == 0 and not ms.config.sandbox and not _spectator(ms)
            and not any(t.round == 1 for t in rs.timers)):
        thr = f32(gd.rules.initial_round_delay)
        add_timer(ms, RoundTimer(threshold=thr, elapsed=0.0, round=1, reason="initial"))
        ctx.emit(Event(kind=EventKind.ROUND_SCHEDULED, tick=ctx.tick,
                       data={"round": 1, "delay": thr, "reason": "initial"}))
    if not rs.timers:
        return
    dt = ctx.dt
    if any(t.reason in SPECTATOR_FIELD_REASON for t in rs.timers):
        # [spec-field] a spectator's per-field recorded starts: each due timer starts its own field (once per round)
        due: list[tuple[int, int]] = []
        keep_f = []
        for t in rs.timers:
            t.elapsed = f32(t.elapsed + dt)
            if t.reason in SPECTATOR_FIELD_REASON:
                if t.elapsed >= t.threshold:
                    due.append((SPECTATOR_FIELD_REASON.index(t.reason), int(t.round)))
                    continue
            keep_f.append(t)
        rs.timers = keep_f
        for slot in SLOT_ORDER:
            for s_, r_ in due:
                if s_ == slot and r_ > ms.sides[slot].round.round:
                    spectator_field_start(ms, gd, ctx, slot, r_)
        return
    if not game_timer_list(ms):
        # "legacy": the pre-A0 list (Python-only since the C++ engine runs "game", fs_round.cpp)
        fire_l: int | None = None
        for t in rs.timers:
            t.elapsed = f32(t.elapsed + dt)
            if fire_l is None and t.elapsed >= t.threshold and t.round > rs.current:
                fire_l = t.round
        if fire_l is not None:
            start_round(ms, gd, ctx, fire_l, host=_schedules(ms))
        rs.timers = [t for t in rs.timers if t.round > rs.current]
        return
    # [a0] UpdateRoundStartTimer @0x1004cc506 (module notes): one pass; due timers above the current round are erased
    # and mark the start, timers at or below it are erased after their increment, StartRound runs after the loop
    current = rs.current
    fire: int | None = None
    keep = []
    for t in rs.timers:
        t.elapsed = f32(t.elapsed + dt)
        if t.round <= current:
            continue
        if t.elapsed >= t.threshold:
            if fire is None:
                fire = t.round
            continue
        keep.append(t)
    rs.timers = keep
    if fire is not None:
        start_round(ms, gd, ctx, fire, host=_schedules(ms))


#: [spec-field] the reason of a spectator's recorded round-start timer for one field (``spectator_round_timer``)
SPECTATOR_FIELD_REASON = ("recorded_field0", "recorded_field1")


def spectator_field_start(ms: "MatchState", gd: "GameData", ctx: "StepContext", slot: int, round_index: int) -> None:
    """[spec-field] A spectator's round start on field ``slot`` only: ``StartNextRound`` of that field's round manager
    (the round generated from the seed held, as ``start_round(host=False)`` does for both fields), its
    ROUND_START_HOOKS, nothing of the host's. A Battles TV spectator starts each mirror on its own: baggage_claim trace
    btdb_20261027_231710, field 0 starts rounds 2-7 at 1720 / 2803 / 3825 / 6143 / 7181, field 1 at 1719 / 2799 /
    3824 / 6139 / 7179 (rounds 5 and 8 on the same frame); interchange 231523 round 3, supermonkey 231845, offside
    230748 alike. Both on one tick = ``start_round(host=False)`` (slot order)."""
    from bloonsim.engine import phases
    from bloonsim.engine.spawning import load_round
    from bloonsim.match.events import Event, EventKind
    from bloonsim.rng import MinStdRand

    rs = ms.round
    if round_index > rs.current:
        rs.current = round_index
        rs.round_started_at = ms.time
        rs.host_completed_at = None
        rs.guest_completed_at = None
    rs.round_rng = MinStdRand.seeded(rs.round_seed)
    rnd = round_def(ms, gd, round_index)
    ctx.emit(Event(kind=EventKind.ROUND_STARTED, tick=ctx.tick, player=slot, side=slot,
                   data={"round": round_index, "generated": bool(rnd.generated)}))
    side = ms.sides[slot]
    sr = side.round
    sr.round = round_index
    sr.active = True
    sr.completed_at = None
    prev = ctx.slot
    ctx.slot = slot
    try:
        load_round(side, gd, ctx, rnd)
    finally:
        ctx.slot = prev
    _run_hooks(ms, gd, ctx, slot, phases.ROUND_START_HOOKS)


def spectator_round_timer(ms: "MatchState", ctx: "StepContext", round_index: int, slot: int | None = None) -> None:
    """[spectator] ``HostStartRound``: a round-start timer that fires in this tick's ROUND_START_TIMERS phase
    (threshold 0: ``elapsed += dt`` makes it due at once), so the round starts where a timer start happens (after the
    tick's inputs and network deliveries, before both fields). The recorded round record gives the tick, not the
    host's ``hostTime - myGameTime`` arithmetic (``HandleHostStartingARound`` @0x1004dbe14). [spec-field] ``slot``
    given: the timer starts that field only (:func:`spectator_field_start`)."""
    from bloonsim.match.events import Event, EventKind
    from bloonsim.match.state import RoundTimer

    reason = "recorded" if slot is None else SPECTATOR_FIELD_REASON[int(slot)]
    if slot is not None:
        # [spec-field] one timer per field: AddTimer's same-round drop does not apply between the two fields' starts
        ms.round.timers.append(RoundTimer(threshold=0.0, elapsed=0.0, round=int(round_index), reason=reason))
    else:
        add_timer(ms, RoundTimer(threshold=0.0, elapsed=0.0, round=int(round_index), reason=reason))
    ctx.emit(Event(kind=EventKind.ROUND_SCHEDULED, tick=ctx.tick,
                   data={"round": int(round_index), "delay": 0.0, "reason": "recorded"}))


def spectator_reseed(ms: "MatchState", ctx: "StepContext") -> None:
    """[spectator] ``HostRoundScheduled``: ``HandleHostStartingARound`` @0x1004dbe0f -> ``ReSeedTowers`` on every
    arrival (CGameScreen+0x1070 != 0): both fields in one sequence, slot 0's towers first (ES §7.2)."""
    if any(s.towers for s in ms.sides):
        from bloonsim.engine import towers

        try:
            towers.reseed_all_towers(ms)
        except NotImplementedError:
            ctx.report_unimplemented("engine.towers.reseed_all_towers")


def message_timer(ms: "MatchState", ctx: "StepContext", round_index: int, threshold: float) -> bool:
    """[client] ``HostRoundScheduled(round, threshold)`` on a guest: ``HandleHostStartingARound`` @0x1004dbd36 adds the
    message's timer through ``AddTimer`` @0x1004d2ade with ``threshold = max(0.0001, hostTime - myGameTime)`` (the
    recorded value) and ``elapsed`` 0; this tick's ROUND_START_TIMERS pass then adds dt (the trace shows the new
    timer with ``elapsed`` = dt in its arrival frame). Returns whether ``AddTimer`` kept it."""
    from bloonsim.match.events import Event, EventKind
    from bloonsim.match.state import RoundTimer

    thr = f32(max(0.0001, float(threshold)))
    kept = add_timer(ms, RoundTimer(threshold=thr, elapsed=0.0, round=int(round_index), reason="recorded"))
    ctx.emit(Event(kind=EventKind.ROUND_SCHEDULED, tick=ctx.tick,
                   data={"round": int(round_index), "delay": thr, "reason": "recorded", "kept": kept}))
    return kept


def complete_round(ms: "MatchState", gd: "GameData", ctx: "StepContext", slot: int) -> None:
    """[WS2] ``CRoundEndedEvent`` for field ``slot``: hooks, pattern reset, host scheduling / guest message."""
    from bloonsim.engine import phases
    from bloonsim.engine.bloons import reset_pattern_on_round_end
    from bloonsim.match import network
    from bloonsim.match.events import Event, EventKind

    side = ms.sides[slot]
    sr = side.round
    if ms.config.sandbox:
        # [fix-farm] CGame::HandleEvent(CRoundEndedEvent) 0x100217994-0x1002179a0 clears CRoundManager+0x40 only when
        # SandboxGame (rules+0x3b8) == 1; CRoundManager::EndRound is called only by CSandboxHud::ClearBloons. Outside
        # Sandbox the flag (round.active, the weapons' round-in-progress gate) stays set from round 1 on (every Battles
        # TV trace); the completed state is ``completed_at`` (CGame+0xe17, process_round_end_check)
        sr.active = False
    sr.completed_at = ms.time
    ctx.emit(Event(kind=EventKind.ROUND_COMPLETED, tick=ctx.tick, player=slot, side=slot, data={"round": sr.round}))
    _run_hooks(ms, gd, ctx, slot, phases.ROUND_END_HOOKS)
    reset_pattern_on_round_end(side, gd)
    rs = ms.round
    if ms.config.sandbox:
        # [sandbox] CGameScreen::HandleEvent(CRoundEndedEvent) @0x1004d7914: the round-start timers are added by the
        # host only, and an offline Sandbox game has no opponent to answer: the next round waits for the HUD button
        return
    if _spectator(ms):
        # [spectator] the same handler on a spectator (+0x1070 == -1): no SOpponentRoundComplete (only slot 1 sends
        # it, 0x1004d7928), +0x1164 = 1, then returns (+0x1074 == 0 and +0x1070 != 0, 0x1004d79a3): no timer
        return
    if slot == _host(ms):
        if not _schedules(ms):
            # [client] a guest's mirror of the host field completes locally (the round-end check is not gated on the
            # simulation type) but schedules nothing: the host's own client does, and its timers arrive as messages
            return
        rs.host_completed_at = ms.time
        schedule(ms, ctx, sr.round + 1, NEXT_ROUND_AFTER_HOST_COMPLETE_S, "host_complete")
        if rs.guest_completed_at is not None:
            schedule(ms, ctx, sr.round + 1, NEXT_ROUND_BOTH_COMPLETE_HOST_LAST_S, "both_host_last")
    else:
        if getattr(ms.config, "recorded_opponent_rounds", False):
            from bloonsim.match.client import is_mirror

            if is_mirror(ms.config, slot):
                # [client-rc] a host client's mirror of the guest field: the guest's own completion arrives as an
                # input (actions.OpponentRoundComplete); the mirror's clear sends nothing
                return
        # [rc-transit] MatchConfig.round_complete_transit_ticks (0: the network latency)
        tt = int(getattr(ms.config, "round_complete_transit_ticks", 0) or 0)
        network.post(ms, ctx, slot, "round_complete", {"round": sr.round},
                     latency=network.transit_latency(tt) if tt > 0 else None)


def process_round_end_check(ms: "MatchState", gd: "GameData", ctx: "StepContext") -> None:
    """Phase ROUND_END_CHECK for field ``ctx.slot`` (``CGame::ProcessGame`` 0x1002147de-0x1002148c4). [fix-farm] The
    test of CGame+0xe17 (0x100214828; set by HandleEvent(CRoundEndedEvent) 0x10021795b, cleared by
    HandleEvent(CRoundStartedEvent) 0x1002178af) is ``completed_at is not None``: outside Sandbox ``active`` (+0x40)
    stays set after the round end."""
    from bloonsim.engine.spawning import has_finished_spawning

    assert ctx.slot is not None
    slot = ctx.slot
    side = ms.sides[slot]
    sr = side.round
    if sr.round < 0 or not sr.active or sr.completed_at is not None or ms.players[slot].game_over:
        return
    if not has_finished_spawning(side):
        return
    if gd.rules.pause_between_rounds and sr.natural_alive > 0:
        return
    complete_round(ms, gd, ctx, slot)


def handle_round_complete(ms: "MatchState", gd: "GameData", ctx: "StepContext", msg: "NetMessage") -> None:
    """[WS2] Delivery of the guest's ``round_complete`` at the host (``HandleRoundComplete``): +4.0 s.

    The +1.0 s branch (guest completes after the host, needs ``CGameRules+2``) is dead in this data
    (``constants.NEXT_ROUND_GUEST_AFTER_HOST_S``) and not modelled."""
    payload: dict[str, Any] = dict(msg.payload)
    r = int(payload.get("round", -1))
    if r != ms.round.current or not _schedules(ms):  # [client] a guest has no host to deliver it to
        return  # stale: that round is over
    ms.round.guest_completed_at = ms.time
    schedule(ms, ctx, r + 1, NEXT_ROUND_AFTER_GUEST_COMPLETE_S, "guest_complete")


def opponent_round_complete(ms: "MatchState", ctx: "StepContext", round_index: int) -> None:
    """[client-rc] ``actions.OpponentRoundComplete``: the guest's round-complete message arriving at a host client,
    handled as :func:`handle_round_complete` (stale rounds ignored)."""
    if int(round_index) != ms.round.current:
        return
    ms.round.guest_completed_at = ms.time
    schedule(ms, ctx, int(round_index) + 1, NEXT_ROUND_AFTER_GUEST_COMPLETE_S, "guest_complete")


def handle_host_start_round(ms: "MatchState", gd: "GameData", ctx: "StepContext", msg: "NetMessage") -> None:
    """[WS2] Delivery of ``host_start_round`` at the guest. No effect in the sim: both fields start on the host's
    timer (synced clocks; ES §2.4 ``max(0.0001, hostTime - myGameTime)``)."""
    return None


def _register_network_handlers() -> None:
    """Register the round messages with WS5's delivery registry (``match.network.register_handler``). Before WS5 is
    merged the registry does not exist and the caller dispatches to the handlers above itself."""
    from bloonsim.match import network

    reg = getattr(network, "register_handler", None)
    if reg is None:
        return
    reg("round_complete", replace=True)(handle_round_complete)
    reg("host_start_round", replace=True)(handle_host_start_round)


_register_network_handlers()
