"""Per-tick update order and the step context.  [WS0 contract]

Source: docs/simulator/engine_semantics.md ("ES") §1.1, §2.1-2.4 (CONFIRMED). One tick is:

1. ``PRE_ORDER`` (match level): apply the players' actions, deliver network messages, then
   ``UpdateRoundStartTimer`` (``CGameScreen::Process`` runs it before both games).
2. For each slot in ``constants.SLOT_ORDER`` (slot 0 fully, then slot 1): ``SLOT_ORDER_PHASES``, which is
   ``CGame::Process`` followed by that slot's income ``FixedProcess``.
3. ``POST_ORDER`` (match level): end-of-match check, then the late actions (tower abilities: the real game
   handles the ability button after the fixed-step loop; verified against the real trace).

Phase functions all have the signature ``fn(ms: MatchState, gd: GameData, ctx: StepContext) -> None``. For slot
phases ``ctx.slot`` is the slot being processed (its field is ``ms.sides[slot]``, its profile ``ms.players[slot]``);
for match-level phases it is ``None``. ``PHASE_IMPL`` binds phases by dotted path (no import cycles).

Round hooks: ``ROUND_START_HOOKS`` run for each slot when its round manager starts a round (``CRoundStartedEvent``).
``ROUND_END_HOOKS`` run for one slot when *that slot's* round completes (``CRoundEndedEvent``; ES §2.4: per player).
Events are synchronous in the engine, so hooks run inside the raising phase.

Sim conventions (not engine facts): ``APPLY_ACTIONS`` and ``NETWORK`` sit at tick start. Real input and network
events are handled between frames, and a frame may hold up to 6 ticks.
"""

from __future__ import annotations

import enum
import importlib
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable

from bloonsim.constants import DT

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.data.rules import RulesInfo
    from bloonsim.match.events import Event
    from bloonsim.match.state import MatchState
    from bloonsim.unknowns import UnknownsConfig


class Phase(enum.Enum):
    # ---- match level, before the slots ----
    APPLY_ACTIONS = "apply_actions"
    NETWORK = "network"  # deliver in-flight cross-client messages (sends, Bloon Boost, round messages)
    ROUND_START_TIMERS = "round_start_timers"  # CGameScreen::UpdateRoundStartTimer
    # ---- per slot: CGame::Process (ES §2.1), then income ----
    BLOONS = "bloons"  # CBloonManager::Process: spawn-modifier upkeep, trash, per bloon leak->statuses+move->pop/regrow, grid
    TASKS = "tasks"  # CWeaponTaskManager::Process: live tasks (projectiles, AoE, timers, tower modifiers) in insertion order
    TOWERS = "towers"  # CTowerManager::Process: placement order; recombine modifiers; per slot FindTarget + state machine
    ROUND_SPAWNING = "round_spawning"  # CRoundManager::Process: CRound, natural waves, sent-wave queue head
    AIRCRAFT = "aircraft"  # CAircraftManager: aircraft weapons, then motion
    CLEAN_TARGETS = "clean_targets"  # CWeaponTaskManager::CleanTargets
    PROFILE = "profile"  # CGameProfile::Process: power trackers Update(dt), match clock += dt
    ROUND_END_CHECK = "round_end_check"  # per-slot round completion -> CRoundEndedEvent -> host scheduling
    INCOME = "income"  # CPlayerGameController::FixedProcess
    # ---- match level, after both slots ----
    END_CHECK = "end_check"


PRE_ORDER: tuple[Phase, ...] = (Phase.APPLY_ACTIONS, Phase.NETWORK, Phase.ROUND_START_TIMERS)

#: CONFIRMED (ES §2.1): the order inside one slot.
SLOT_PHASE_ORDER: tuple[Phase, ...] = (
    Phase.BLOONS,
    Phase.TASKS,
    Phase.TOWERS,
    Phase.ROUND_SPAWNING,
    Phase.AIRCRAFT,
    Phase.CLEAN_TARGETS,
    Phase.PROFILE,
    Phase.ROUND_END_CHECK,
    Phase.INCOME,
)

POST_ORDER: tuple[Phase, ...] = (Phase.END_CHECK,)

#: Full order, kept for the smoke test and for documentation.
UPDATE_ORDER: tuple[Phase, ...] = PRE_ORDER + SLOT_PHASE_ORDER + POST_ORDER

#: Phase -> "module:function". The owning workstream is the module's owner.
PHASE_IMPL: dict[Phase, str] = {
    Phase.APPLY_ACTIONS: "bloonsim.match.match:apply_pending_actions",  # WS5
    Phase.NETWORK: "bloonsim.match.network:deliver_messages",  # WS5
    Phase.ROUND_START_TIMERS: "bloonsim.match.rounds:process_round_start_timers",  # WS2
    Phase.BLOONS: "bloonsim.engine.bloons:process_bloons",  # WS2 (calls engine.status seams, WS4)
    Phase.TASKS: "bloonsim.engine.tasks:process_live_tasks",  # WS3 (dispatches live-task kinds incl. WS4's)
    Phase.TOWERS: "bloonsim.engine.towers:process_towers",  # WS3
    Phase.ROUND_SPAWNING: "bloonsim.engine.spawning:process_spawning",  # WS2
    Phase.AIRCRAFT: "bloonsim.engine.subtowers:process_aircraft",  # WS4
    Phase.CLEAN_TARGETS: "bloonsim.engine.tasks:clean_targets",  # WS3
    Phase.PROFILE: "bloonsim.match.powers:process_profile",  # WS4 (power trackers) + match clock
    Phase.ROUND_END_CHECK: "bloonsim.match.rounds:process_round_end_check",  # WS2
    Phase.INCOME: "bloonsim.match.economy:process_income",  # WS5
    Phase.END_CHECK: "bloonsim.match.match:check_match_end",  # WS5
}

#: Run for one slot when its round manager starts a round (CRoundStartedEvent), in this order (order INFERRED).
ROUND_START_HOOKS: tuple[str, ...] = (
    # WS3: clear targets; farms: shot count, CooldownTime = window/MaxShots. [RE-ECO] also bank interest and the
    # FiresOnRoundEnd weapons (bank IncomeChange): CWeapon::HandleEvent(CRoundStartedEvent) @0x10036c9b4.
    "bloonsim.engine.weapons:on_round_start",
    "bloonsim.match.powers:on_round_start",  # WS4: round-scoped power effects (none in Boosts Only)
)

#: Run for one slot when that slot's round completes (CRoundEndedEvent), in this order (order INFERRED).
#: [RE-ECO] CWeapon::HandleEvent(CRoundEndedEvent) @0x10036cbc8 is empty: no weapon or bank work at round end.
ROUND_END_HOOKS: tuple[str, ...] = (
    "bloonsim.engine.tasks:on_round_end",  # WS3: RemoveOnRoundEnd live tasks
)

PhaseFn = Callable[["MatchState", "GameData", "StepContext"], None]


def resolve(dotted: str) -> PhaseFn:
    """Import ``"module:function"`` and return the function."""
    mod, _, fn = dotted.partition(":")
    return getattr(importlib.import_module(mod), fn)


def resolve_phase_table(order: tuple[Phase, ...] = UPDATE_ORDER) -> tuple[tuple[Phase, PhaseFn], ...]:
    """Bind phases to functions once (the match caches the result)."""
    return tuple((p, resolve(PHASE_IMPL[p])) for p in order)


@dataclass(slots=True)
class StepContext:
    """Per-tick services. Not part of the state: rebuilt each tick and never stored."""

    ms: "MatchState"
    gd: "GameData"
    tick: int
    dt: float = DT  # float32 1/60
    slot: int | None = None  # slot being processed (None for match-level phases)
    #: WeaponState objects created this tick (placement / upgrade swap), for UnknownsConfig.fresh_round_end_weapon
    fresh_weapons: list | None = None
    #: [draw] set by actions.SameFrame: no CWeapon::Draw before this tick (engine.weapons.draw_weapon_sprites)
    same_frame: bool = False

    @property
    def now(self) -> float:
        """Match time (float64 profile clock of the host; see MatchState.time)."""
        return self.ms.time

    @property
    def rules(self) -> "RulesInfo":
        return self.gd.rules

    @property
    def unknowns(self) -> "UnknownsConfig":
        return self.ms.config.unknowns

    def new_id(self) -> int:
        return self.ms.ids.new()

    def emit(self, event: "Event") -> None:
        self.ms.events.append(event)

    def report_unimplemented(self, what: str) -> None:
        """A task type / feature with no implementation was reached (reported once per match per name)."""
        from bloonsim.match.events import Event, EventKind
        from bloonsim.unknowns import UnknownBehaviourError

        if self.unknowns.strict:
            raise UnknownBehaviourError(f"unimplemented: {what}")
        seen: set[str] = self.ms.reported.setdefault("unimplemented", set())  # membership only
        if what not in seen:
            seen.add(what)
            self.emit(Event(kind=EventKind.UNIMPLEMENTED, tick=self.tick, data={"what": what}))

    def report_unknown(self, knob: str, detail: str = "") -> None:
        """An UNKNOWN fallback was used (reported once per match per knob); strict mode raises."""
        from bloonsim.match.events import Event, EventKind
        from bloonsim.unknowns import UnknownBehaviourError

        if self.unknowns.strict:
            raise UnknownBehaviourError(f"UNKNOWN reached: {knob} {detail}".strip())
        seen: set[str] = self.ms.reported.setdefault("unknown", set())
        if knob not in seen:
            seen.add(knob)
            self.emit(Event(kind=EventKind.UNKNOWN_FALLBACK, tick=self.tick, data={"knob": knob, "detail": detail}))

    scratch: dict[str, Any] = field(default_factory=dict)  # per-tick derived caches (e.g. the spatial grid)
