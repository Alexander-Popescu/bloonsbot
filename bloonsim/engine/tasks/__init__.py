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

WS3 additions:
* A handler or live processor that raises ``NotImplementedError`` (a seam another workstream has not filled
  yet) is reported as UNIMPLEMENTED (once per match) and skipped instead of crashing the match.
* :func:`add_live_task` is the one way to create a live task: during the TASKS pass it goes to
  ``side.pending_tasks`` (runs next tick); from any other phase it goes straight into ``side.tasks``, so a
  projectile fired in the TOWERS phase of tick N is first processed in tick N+1 (ES §2.2).
* Live tasks refer to their static definition by **reference**, never by holding GameData objects:
  ``ref + path`` -> :func:`lookup_task`. Reference kinds: ``("tower", type, seq, slot)``,
  ``("aircraft", parent_type, seq, slot)`` and ``("weapon", folder, file)`` (powers and anything else).
* :func:`snap_value` / :func:`snap_flag` evaluate a modifier-stack snapshot (ES §6.2) through the WS4 seam.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Iterable

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.data.towers import TaskSpec, WeaponSpec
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
    # ---- WS3 additions ----
    ref: tuple[Any, ...] = ()  # root reference of the task tree (see module doc)
    heading: float | None = None  # launch heading (radians, 0 = up, clockwise) for projectiles
    can_hit_camo: bool = False  # camo detection copied onto the tasks fired (ES §4.3)
    projectile: Any = None  # ProjectileState whose collision/termination runs these tasks


TaskHandler = Callable[["TaskSpec", TaskContext], None]
LiveProcessor = Callable[["SideState", "GameData", "StepContext", Any], None]

HANDLERS: dict[str, TaskHandler] = {}
LIVE_PROCESSORS: dict[str, LiveProcessor] = {}

#: Visual/audio-only task types (research/towers/_schema_group_a.md §6, _schema_group_b.md §4).
COSMETIC_TYPES: frozenset[str] = frozenset({"Effect", "TextEffect", "AddChildSprite", "ParticleEffect"})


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
    if task.type in COSMETIC_TYPES and not (task.children and task.type in HANDLERS):
        return  # [tv2-engineer] an Effect with sub-tasks is not cosmetic (engine.tasks.core.effect_with_tasks)
    handler = HANDLERS.get(task.type)
    if handler is None:
        tctx.ctx.report_unimplemented(task.type)
        return
    try:
        handler(task, tctx)
    except NotImplementedError:
        tctx.ctx.report_unimplemented(task.type)


def run_tasks(tasks: Iterable["TaskSpec"], tctx: TaskContext) -> None:
    """Run tasks in list order. When ``tctx.ref`` is set, ``tctx.path`` is the path of the parent (``()`` for a
    weapon's root list) and task i runs with ``path + (i,)`` so live tasks can find their spec again; without a
    reference the context is passed unchanged (live tasks then embed their TaskSpec)."""
    import dataclasses

    for i, task in enumerate(tasks):
        if tctx.ref:
            run_task(task, dataclasses.replace(tctx, path=tctx.path + (i,), extra=dict(tctx.extra)))
        else:
            run_task(task, tctx)


def add_live_task(side: "SideState", ctx: "StepContext", task: Any) -> None:
    """Insert a live task: pending during the TASKS pass (it runs next tick), else directly (ES §2.1-2.2).
    The pass sets ``ctx.scratch[("in_tasks", slot)]`` and, for WS4's helper, ``ctx.scratch["in_tasks_pass"]``."""
    if ctx.scratch.get(("in_tasks", side.index)) or ctx.scratch.get("in_tasks_pass"):
        side.pending_tasks.append(task)
    else:
        side.tasks[task.id] = task


def process_live_tasks(ms: "MatchState", gd: "GameData", ctx: "StepContext") -> None:
    """Phase TASKS for field ``ctx.slot``: each alive task once, in insertion order; then append the pending ones.

    Dead tasks stay in the dict until :func:`clean_targets` drops them (end of the slot's pass).
    """
    assert ctx.slot is not None
    side = ms.sides[ctx.slot]
    ctx.scratch[("in_tasks", side.index)] = True
    ctx.scratch["in_tasks_pass"] = True
    try:
        for task in list(side.tasks.values()):
            if not task.alive:
                continue
            proc = LIVE_PROCESSORS.get(task.kind)
            if proc is None:
                ctx.report_unimplemented(f"live:{task.kind}")
                continue
            try:
                proc(side, gd, ctx, task)
            except NotImplementedError:
                ctx.report_unimplemented(f"live:{task.kind}")
    finally:
        ctx.scratch[("in_tasks", side.index)] = False
        ctx.scratch["in_tasks_pass"] = False
    if side.pending_tasks:
        for task in side.pending_tasks:
            side.tasks[task.id] = task
        side.pending_tasks.clear()


def clean_targets(ms: "MatchState", gd: "GameData", ctx: "StepContext") -> None:
    """Phase CLEAN_TARGETS (``CWeaponTaskManager::CleanTargets``) for field ``ctx.slot``: drop dead live tasks
    (keeping order) and clear task targets that point at removed bloons."""
    assert ctx.slot is not None
    side = ms.sides[ctx.slot]
    dead = [tid for tid, t in side.tasks.items() if not t.alive]
    for tid in dead:
        del side.tasks[tid]
    from bloonsim.engine.targeting import row_of

    b = side.bloons
    lut = None
    for t in side.tasks.values():
        tb = getattr(t, "target_bloon", None)
        if tb is None:
            continue
        r = row_of(side, tb)
        if r is None or not bool(b.alive[r]) or bool(b.popped[r]):
            # [verify1] CBloonManager::NullifyTargetIfInvalid @0x10010cb50 also drops a target marked popped
            # (+0x2fc) or at its path end (IsAtPathEnd), not only a removed one (real trace: every projectile aimed
            # at a BFB loses its target in the tick the BFB is popped)
            t.target_bloon = None
            continue
        if lut is None:
            from bloonsim.engine.bloons import _route_lut

            lut = _route_lut(side, gd, ctx)
        rt = int(b.route[r])
        if 0 <= rt < len(lut) and float(b.distance[r]) >= float(lut[rt]):
            t.target_bloon = None


def on_round_end(ms: "MatchState", gd: "GameData", ctx: "StepContext") -> None:
    """Round-end hook for field ``ctx.slot``: terminate live tasks with ``RemoveOnRoundEnd``. (``RemoveAfterRoundStart``
    is never read by the binary, so Red Hot Spikes persist; ES §9.4.)

    [WS9] Projectiles follow ``CProjectile::HandleEvent(CRoundEndedEvent)`` @0x100419f20 (``projectiles.on_round_ended``,
    CONFIRMED): ``RemoveOnRoundEnd`` defaults to **false** (both ctors; ``ReadIfExists`` @0x1000b6294), and removal is
    ``Terminate`` (runs the terminate tasks). Live tasks of other kinds opt in with a ``remove_on_round_end``
    attribute or ``private``/``params`` key (silent removal, INFERRED).
    """
    assert ctx.slot is not None
    side = ms.sides[ctx.slot]
    for t in list(side.tasks.values()) + list(side.pending_tasks):
        if not t.alive:
            continue
        if getattr(t, "kind", None) == "projectile":
            from bloonsim.engine.projectiles import on_round_ended

            on_round_ended(side, gd, ctx, t)  # [WS9] CProjectile::HandleEvent(CRoundEndedEvent), CONFIRMED
            continue
        flag = getattr(t, "remove_on_round_end", None)
        if flag is None:
            priv = getattr(t, "private", None)
            if isinstance(priv, dict):
                flag = priv.get("remove_on_round_end")
        if flag is None:
            params = getattr(t, "params", None)
            if isinstance(params, dict):
                flag = params.get("RemoveOnRoundEnd")
        if flag:
            t.alive = False


def handled_types() -> tuple[str, ...]:
    return tuple(sorted(HANDLERS))


# ----------------------------------------------------------------------------------------------------------
# Task references (live tasks never hold GameData objects)
# ----------------------------------------------------------------------------------------------------------

_LOOKUP_CACHE: dict[tuple[Any, ...], Any] = {}


def weapon_of_ref(gd: "GameData", ref: tuple[Any, ...], policy: Any = None) -> "WeaponSpec | None":
    """The WeaponSpec a reference points at (None if the slot is empty)."""
    from bloonsim.data.upgrades import ResolutionPolicy

    pol = policy if policy is not None else ResolutionPolicy()
    kind = ref[0]
    if kind == "tower":
        _, type_name, seq, slot = ref
        rt = gd.resolved(type_name, tuple(seq), pol)
        return rt.weapons[slot] if slot < len(rt.weapons) else None
    if kind == "aircraft":
        _, parent_type, seq, slot = ref
        rt = gd.resolved(parent_type, tuple(seq), pol).aircraft
        if rt is None:
            return None
        return rt.weapons[slot] if slot < len(rt.weapons) else None
    if kind == "weapon":
        _, folder, file = ref
        return gd.weapons[(folder, file)]
    raise KeyError(f"unknown task reference kind {kind!r}")


def lookup_task(gd: "GameData", ref: tuple[Any, ...], path: tuple[int, ...], policy: Any = None) -> "TaskSpec":
    """``ref`` + index ``path`` -> TaskSpec (``path[0]`` indexes the weapon's root tasks, then ``children``)."""
    w = weapon_of_ref(gd, ref, policy)  # memoized by GameData; the cache below is keyed on the weapon object
    if w is None:
        raise KeyError(f"empty weapon slot for {ref!r}")
    key = (id(w), path)
    hit = _LOOKUP_CACHE.get(key)
    if hit is not None and hit[0] is w:
        return hit[1]
    node: Any = None
    tasks = w.tasks
    for i in path:
        node = tasks[i]
        tasks = node.children
    _LOOKUP_CACHE[key] = (w, node)
    return node


# ----------------------------------------------------------------------------------------------------------
# Modifier snapshots (ES §6.2): evaluated through the WS4 seam on a stand-in object carrying ``modifiers``
# ----------------------------------------------------------------------------------------------------------


class _SnapshotHolder:
    __slots__ = ("modifiers", "modifiers_dirty", "flags")

    def __init__(self, snapshot: tuple[Any, ...]) -> None:
        self.modifiers = list(snapshot)
        self.modifiers_dirty = False
        self.flags: dict[str, Any] = {}


def take_snapshot(tower: Any) -> tuple[Any, ...]:
    """``CWeapon::Fire``'s copy of the tower's modifier stack (WS4 ``modifiers.snapshot`` when available)."""
    if tower is None or not tower.modifiers:
        return ()
    from bloonsim.engine import modifiers

    fn = getattr(modifiers, "snapshot", None)
    if fn is not None:
        return fn(tower)
    import copy

    return tuple(copy.deepcopy(m) for m in tower.modifiers)


def snap_value(snapshot: tuple[Any, ...], stat: str, base: float) -> float:
    """``Mod.<stat>(base)`` evaluated on a fire-time modifier snapshot (identity for an empty snapshot)."""
    if not snapshot:
        return base
    from bloonsim.engine import modifiers

    fn = getattr(modifiers, "value_from_snapshot", None)
    if fn is not None:
        return fn(snapshot, stat, base)
    return modifiers.effective_value(_SnapshotHolder(snapshot), stat, base)  # type: ignore[arg-type]


def snap_flag(snapshot: tuple[Any, ...], flag: str, base: bool) -> bool:
    if not snapshot:
        return base
    from bloonsim.engine import modifiers

    fn = getattr(modifiers, "flag_from_snapshot", None)
    if fn is not None:
        return fn(snapshot, flag, base)
    return modifiers.has_flag(_SnapshotHolder(snapshot), flag, base)  # type: ignore[arg-type]


# Register handlers (import for side effects; keep at the bottom).
from bloonsim.engine.tasks import core as _core  # noqa: E402,F401
from bloonsim.engine.tasks import powers as _powers  # noqa: E402,F401
from bloonsim.engine.tasks import powers_sabotage as _powers_sabotage  # noqa: E402,F401  # [pw-sabotage]
from bloonsim.engine.tasks import powers_tower as _powers_tower  # noqa: E402,F401  # [pw-tower]
from bloonsim.engine.tasks import powers_track as _powers_track  # noqa: E402,F401  # [pw-track]
from bloonsim.engine.tasks import special as _special  # noqa: E402,F401
from bloonsim.engine.tasks import powers_economy as _powers_economy  # noqa: E402,F401  # [pw-eco]
