"""Task registries: fire-time task handlers and live-task processors.  [WS3]

The engine has two kinds of task code:
* **Fire-time handlers** (``HANDLERS``, ``@register("Type")``). A weapon's (or a power's) task tree runs when it
  fires, dispatched on ``TaskSpec.type``. Some handlers create **live tasks**.
* **Live-task processors** (``LIVE_PROCESSORS``, ``@register_live("kind")``). ``CWeaponTaskManager::Process``
  (phase TASKS) runs every live task of the field once per tick, in insertion order. Examples: projectiles,
  AoEs with ``Duration > 0`` (they fire again every tick), timers, timed tower modifiers (Tower Boost's 12 s),
  collectables. Tasks created during the pass go to ``side.pending_tasks`` and are appended after it, so they
  first run next tick (ES §2.1).

Handlers live in ``core.py`` (WS3), ``special.py`` and ``powers.py`` (WS4). A type or kind with no handler is
reported once per match through ``StepContext.report_unimplemented`` and then skipped (in strict mode it
raises). A data update that adds task types therefore never crashes the sim. ``COSMETIC_TYPES`` are no-ops.

The dispatchers and the TASKS-phase loop are implemented in wave 1 because every workstream depends on them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Iterable

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.data.towers import TaskSpec
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.state import SideState
    from bloonsim.engine.towers import TowerState
    from bloonsim.match.state import MatchState


@dataclass(slots=True)
class TaskContext:
    """Everything a fire-time handler may need. Created by weapons/projectiles/powers; short-lived."""

    side: "SideState"
    gd: "GameData"
    ctx: "StepContext"
    owner_player: int
    tower: "TowerState | None" = None  # None for power agents without a tower
    weapon_slot: int | None = None
    origin: tuple[float, float] = (0.0, 0.0)
    target_bloon: int | None = None  # bloon id aimed at (if any)
    target_point: tuple[float, float] | None = None
    hit_row: int | None = None  # bloon row being hit (on-collision / AoE child execution)
    projectile_id: int | None = None
    modifier_snapshot: tuple[Any, ...] = ()  # tower modifier stack at fire time (ES §6.2)
    path: tuple[int, ...] = ()  # index path of this task inside the weapon tree
    extra: dict[str, Any] = field(default_factory=dict)


TaskHandler = Callable[["TaskSpec", TaskContext], None]
LiveProcessor = Callable[["SideState", "GameData", "StepContext", Any], None]

HANDLERS: dict[str, TaskHandler] = {}
LIVE_PROCESSORS: dict[str, LiveProcessor] = {}

#: Visual/audio-only task types (research/towers/_schema_group_a.md §6, _schema_group_b.md §4).
COSMETIC_TYPES: frozenset[str] = frozenset({"Effect", "TextEffect", "AddChildSprite"})


def register(*types: str) -> Callable[[TaskHandler], TaskHandler]:
    """Decorator: register a fire-time handler for each task type. Duplicate registration is an error."""

    def deco(fn: TaskHandler) -> TaskHandler:
        for t in types:
            if t in HANDLERS:
                raise ValueError(f"task type {t!r} already handled by {HANDLERS[t].__module__}")
            HANDLERS[t] = fn
        return fn

    return deco


def register_live(kind: str) -> Callable[[LiveProcessor], LiveProcessor]:
    """Decorator: register the per-tick processor of a live-task kind."""

    def deco(fn: LiveProcessor) -> LiveProcessor:
        if kind in LIVE_PROCESSORS:
            raise ValueError(f"live kind {kind!r} already handled by {LIVE_PROCESSORS[kind].__module__}")
        LIVE_PROCESSORS[kind] = fn
        return fn

    return deco


def run_task(task: "TaskSpec", tctx: TaskContext) -> None:
    if task.type in COSMETIC_TYPES:
        return
    handler = HANDLERS.get(task.type)
    if handler is None:
        tctx.ctx.report_unimplemented(task.type)
        return
    handler(task, tctx)


def run_tasks(tasks: Iterable["TaskSpec"], tctx: TaskContext) -> None:
    """Run tasks in list order."""
    for task in tasks:
        run_task(task, tctx)


def process_live_tasks(ms: "MatchState", gd: "GameData", ctx: "StepContext") -> None:
    """Phase TASKS for field ``ctx.slot``: each alive task once, in insertion order; then append the pending ones.

    Dead tasks stay in the dict until :func:`clean_targets` drops them (end of the slot's pass).
    """
    assert ctx.slot is not None
    side = ms.sides[ctx.slot]
    for task in list(side.tasks.values()):
        if not task.alive:
            continue
        proc = LIVE_PROCESSORS.get(task.kind)
        if proc is None:
            ctx.report_unimplemented(f"live:{task.kind}")
            continue
        proc(side, gd, ctx, task)
    if side.pending_tasks:
        for task in side.pending_tasks:
            side.tasks[task.id] = task
        side.pending_tasks.clear()


def clean_targets(ms: "MatchState", gd: "GameData", ctx: "StepContext") -> None:
    """Phase CLEAN_TARGETS (``CWeaponTaskManager::CleanTargets``) for field ``ctx.slot``: drop dead live tasks
    (keeping order) and clear task targets that point at removed bloons. Wave-1 default: drop dead tasks only;
    WS3 adds the target clean-up."""
    assert ctx.slot is not None
    side = ms.sides[ctx.slot]
    dead = [tid for tid, t in side.tasks.items() if not t.alive]
    for tid in dead:
        del side.tasks[tid]


def on_round_end(ms: "MatchState", gd: "GameData", ctx: "StepContext") -> None:
    """Round-end hook for field ``ctx.slot``: terminate live tasks with ``RemoveOnRoundEnd``. (``RemoveAfterRoundStart``
    is never read by the binary, so Red Hot Spikes persist; ES §9.4.)"""
    raise NotImplementedError("WS3")


def handled_types() -> tuple[str, ...]:
    return tuple(sorted(HANDLERS))


# Register handlers (import for side effects; keep at the bottom).
from bloonsim.engine.tasks import core as _core  # noqa: E402,F401
from bloonsim.engine.tasks import powers as _powers  # noqa: E402,F401
from bloonsim.engine.tasks import special as _special  # noqa: E402,F401
