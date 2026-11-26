"""Tower modifier stack (ES §6.2, §9.2, CONFIRMED unless noted).  [WS4]

* Pairs ``[a, b]`` mean ``x -> x*a + b``. PoppingPower, Damage, FireCount and CollectableMoney are truncated to int
  after each step. Booleans (``[true, true]``) grant a flag.
* ``CModifierStack``: priority levels, each a map keyed by a global insertion id. Evaluation is ascending level,
  then insertion order, so several modifiers **multiply**.
* **Village auras** (level 0, ``RecombineTowerModifiers``): in range if centre d^2 <= Mod.TargetRange(Range)^2 (or the
  Area box). ``CombineModifiers`` takes, **per stat, the first aura that changes it**, so village buffs of the same
  stat do not stack. Only Cost, TargetRange, FireDelay, Cooldown, AbilityCooldown, CashPerPop, PoppingPower and
  the CanTargetCamo/CanPopAllBloons flags carry over. Aura order = task creation order (INFERRED).
* **Timed modifiers** (``CApplyTowerModifierTask``) are live tasks (kind "tower_modifier", processed in TASKS):
  ``elapsed += dt``; they end at ``elapsed >= Duration``, counting real time (between rounds too). On add: if
  ``ReplacesPriorityLevel`` is set or ``Stackable`` is false, the level is cleared first; ``Stackable`` defaults to
  true. Tower Boost: Range 100000 (strict ``d^2 < r^2``), level 1, the caster's towers existing at cast plus their
  aircraft ([RE-AIR] CONFIRMED, ``UnknownsConfig.boosts_affect_aircraft``); towers placed later are not boosted.
* The stack is re-evaluated every tick by the weapon state machine, so a running cooldown changes at once.
  Projectiles keep the stack snapshot taken at fire time. Abilities use only ``AbilityCooldown``.

**Seam contract:** WS3 calls ``effective_value`` / ``has_flag`` / ``recombine_if_dirty``. The wave-1 defaults are
identity / ``base`` / no-op for a tower with no modifiers.

Implementation notes (WS4):
* A ``TowerModifier`` task with no ``Duration`` on priority level 0 is an **aura**: a persistent live task that
  ``recombine_if_dirty`` reads (in task order). Without ``Duration`` on another level it is a permanent direct
  modifier (e.g. a Sub's submerge self-buff). With ``Duration`` it is a timed modifier.
* ``ModifierInstance`` objects are never mutated after creation, so ``snapshot(tower)`` (a tuple of references) is a
  faithful copy of the stack for projectiles (``CWeapon::Fire`` copies the stack, ES §6.2).
* Termination of tower-sourced modifiers (``TerminateOnUserUpgrade``, ``TerminateOnUserTargetChange``, source
  removed) is detected lazily, both in the live task and when auras are combined, so it needs no hook from WS3.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Iterable, Mapping

from bloonsim.constants import AURA_CARRY_STATS, AURA_PRIORITY_LEVEL, MODIFIER_INT_STATS
from bloonsim.f32 import f32

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.state import SideState
    from bloonsim.engine.tasks import TaskContext
    from bloonsim.engine.towers import TowerState
    from bloonsim.match.state import MatchState
    from bloonsim.data.towers import TaskSpec


@dataclass(slots=True)
class ModifierInstance:
    insertion_id: int  # global insertion id (ordering within a level)
    level: int  # PriorityLevel
    source: str  # e.g. "aura:tower17:slot2", "task:TowerPower_Boost:#88"
    values: dict[str, tuple[Any, Any]]  # stat -> (a, b)
    is_aura: bool = False
    terminate_on_upgrade: bool = False
    terminate_on_target_change: bool = False
    params: dict[str, Any] = field(default_factory=dict)
    task_id: int | None = None  # [WS4] live "tower_modifier" task that owns this instance (None = combined aura)


@dataclass(slots=True)
class TowerModifierTask:
    """Live task of kind "tower_modifier" (``CApplyTowerModifierTask``).  [WS4]

    ``duration is None`` -> permanent: an aura (``is_aura``, level 0, recombined per tower) or a permanent direct
    modifier. Otherwise ``elapsed += dt`` each TASKS phase and the task ends at ``elapsed >= duration``."""

    id: int
    owner_player: int
    source_name: str  # power TypeName or tower type name
    source_tower: int | None  # None for powers
    level: int
    values: dict[str, tuple[Any, Any]]
    range: float  # float32 task Range
    origin: tuple[float, float]
    duration: float | None = None  # float32 seconds; None = permanent
    elapsed: float = 0.0  # float32
    is_aura: bool = False
    use_range_modifier: bool = False
    replaces_level: bool = False
    stackable: bool = True
    terminate_on_upgrade: bool = False
    terminate_on_target_change: bool = False
    modify_new_towers: bool = False
    apply_to_user: bool = False
    tower_filter: dict[str, Any] = field(default_factory=dict)
    weapon_slot: int | None = None
    task_path: tuple[int, ...] = ()
    created_upgrades: int = 0  # len(source.upgrade_seq) at creation
    created_targeting: str = ""
    power: str | None = None
    targets: list[tuple[int, int]] = field(default_factory=list)  # (tower id, insertion id), in add order
    #: +0x3f0: the task's modified Range, Mod.TargetRange(Range) of its copy of the user tower's stack (FireAt, then
    #: every CTowerModifierApplied of the user tower: :func:`on_stack_changed`); IsInRange reads it
    range_now: float = 0.0
    #: ModifyMovingTowers (+0x24a, ctor default true @0x100397fa8): CTowerMovedEvent subscriber
    #: (:func:`on_tower_moved`). Digested only when set.
    modify_moving: bool = field(default=False, metadata={"digest": "unless_default"})
    #: [pw-sabotage] +0x3fc: the source tower's IsFunctionallyEnabled at the last Process (ctor 1)
    src_enabled: bool = field(default=True, metadata={"digest": "unless_default"})
    #: TargetIsWeaponTaskOrigin (+0x3e9): the task ends when its last modified tower is removed
    target_is_wto: bool = field(default=False, metadata={"digest": "unless_default"})
    #: NumPersists (+0x244, ctor -1 @0x100397ec6): AddModifier @0x100398be8 does nothing at 0 and counts down each add
    #: while > 0 (-1 = no limit)
    persists: int = field(default=-1, metadata={"digest": "unless_default"})
    kind: str = "tower_modifier"
    alive: bool = True


# ------------------------------------------------------------------------------------------------------------------
# Stack evaluation
# ------------------------------------------------------------------------------------------------------------------

def _is_flag_pair(pair: tuple[Any, Any]) -> bool:
    a, b = pair
    return isinstance(a, bool) or isinstance(b, bool)


is_flag_pair = _is_flag_pair  # public name (match.tower_price)


def apply_stack(mods: Iterable[ModifierInstance], stat: str, base: float) -> float:
    """Evaluate ``stat`` through ``mods`` (already in level, insertion order): ``x = x*a + b`` per modifier, float32
    after every operation; integer stats are truncated after each step (ES §5.4, §5.6, §6.2).
    ``CTowerStatModifier::Calculate*`` @0x1002b690c..0x1002b6cc8: a and b are the float32 fields ReadTowerModifier
    stored (``Read<float>``), so the JSON values are rounded to float32 first."""
    x = base
    is_int = stat in MODIFIER_INT_STATS
    for m in mods:
        pair = m.values.get(stat)
        if pair is None or _is_flag_pair(pair):
            continue
        a, b = f32(float(pair[0])), f32(float(pair[1]))
        if is_int:
            x = int(math.trunc(f32(f32(x * a) + b)))
        else:
            x = f32(f32(x * a) + b)
    return x


def apply_flag(mods: Iterable[ModifierInstance], flag: str, base: bool) -> bool:
    """Boolean stats: a pair ``[override, value]`` gives ``x = value if override else x`` per modifier
    (``CModifierStack::CalculateCanTargetCamo`` @0x1002b7bda, ``CalculateCanPopAllBloons`` @0x1002b7c88,
    ``CTowerStatModifier::CalculateCanTargetCamo`` @0x1002b6ab0)."""
    x = bool(base)
    for m in mods:
        pair = m.values.get(flag)
        if pair is None:
            continue
        if bool(pair[0]):
            x = bool(pair[1])
    return x


def effective_value(tower: "TowerState", stat: str, base: float) -> float:
    """Apply the tower's modifier stack to ``stat`` (float32; ints truncated per step for integer stats).
    Wave-1 seam default: identity when the tower has no modifiers."""
    if not tower.modifiers:
        return base
    return apply_stack(tower.modifiers, stat, base)


def has_flag(tower: "TowerState", flag: str, base: bool) -> bool:
    """Boolean modifiers such as CanTargetCamo / CanPopAllBloons. Wave-1 default: ``base`` when no modifiers."""
    if not tower.modifiers:
        return base
    return apply_flag(tower.modifiers, flag, base)


def snapshot(tower: "TowerState | None") -> tuple[ModifierInstance, ...]:
    """The stack as ``CWeapon::Fire`` copies it into each task (ES §6.2). Store it in ``TaskContext.modifier_snapshot``
    / ``ProjectileState.modifier_snapshot`` and evaluate it with :func:`value_from_snapshot`."""
    if tower is None or not tower.modifiers:
        return ()
    return tuple(tower.modifiers)


def value_from_snapshot(snap: tuple[Any, ...], stat: str, base: float) -> float:
    """``effective_value`` against a fire-time snapshot (identity for an empty snapshot)."""
    if not snap:
        return base
    return apply_stack(snap, stat, base)


def slot_enabled(tower: "TowerState", slot: int) -> bool:
    """``CModifierStack::CalculateWeaponSlotEnabled`` @0x1002b7f1a: x = the slot's active byte (+0x10,
    ``WeaponState.enabled``); per active modifier (level, id order) ``CTowerStatModifier::CalculateWeaponSlotEnabled``
    @0x1002b6b3e: no weapon in the slot -> false, else the first ``ActiveWeapon`` entry (+0xe8 vector of (slot, bool))
    naming the slot, else x. CBaseTower::Process stores the result in the weapon's +0x48 before each ProcessWeapon
    (0x1002b27bf / 0x1002b29ea); GetDrawTargetRange (0x1002b37ba) calls it directly."""
    ws = tower.weapons[slot] if 0 <= slot < len(tower.weapons) else None
    if ws is None:
        return False
    x = bool(ws.enabled)
    for m in tower.modifiers:
        pair = m.values.get("ActiveWeapon")
        if pair is None:
            continue
        for s, e in pair[0]:
            if int(s) == slot:
                x = bool(e)
                break
    return x


def flag_from_snapshot(snap: tuple[Any, ...], flag: str, base: bool) -> bool:
    if not snap:
        return base
    return apply_flag(snap, flag, base)


#: Modifier keys whose value is a list of entries, not an (a, b) pair (CTowerFactory::ReadTowerModifier @0x1000a064a)
LIST_KEYS = ("ActiveWeapon", "EnabledSubtasks")


def parse_modifier_values(raw: Mapping[str, Any] | None) -> dict[str, tuple[Any, Any]]:
    """``Modifier`` dict of a TowerModifier task -> {stat: (a, b)}; non-pair values (and :data:`LIST_KEYS`) are kept
    as (v, v)."""
    out: dict[str, tuple[Any, Any]] = {}
    for k, v in (raw or {}).items():
        if isinstance(v, (list, tuple)) and len(v) == 2 and k not in LIST_KEYS:
            out[k] = (v[0], v[1])
        else:
            out[k] = (v, v)
    return out


def _insert(tower: "TowerState", m: ModifierInstance) -> None:
    tower.modifiers.append(m)
    tower.modifiers.sort(key=lambda x: (x.level, x.insertion_id))


def _d2(ax: float, ay: float, bx: float, by: float) -> float:
    dx = f32(ax - bx)
    dy = f32(ay - by)
    return f32(f32(dx * dx) + f32(dy * dy))


# ------------------------------------------------------------------------------------------------------------------
# Live tasks: helpers
# ------------------------------------------------------------------------------------------------------------------

def add_live_task(side: "SideState", ctx: "StepContext", task: Any) -> None:
    """Insert a live task. During the TASKS pass (``ctx.scratch["in_tasks_pass"]``, proposed for WS3) it is queued in
    ``pending_tasks`` (it first runs next tick); otherwise it is appended to ``side.tasks`` directly, which places it
    after every existing task, exactly like the engine's vector."""
    if ctx.scratch.get("in_tasks_pass"):
        side.pending_tasks.append(task)
    else:
        side.tasks[task.id] = task


def _iter_live(side: "SideState", kind: str) -> list[Any]:
    out = [t for t in side.tasks.values() if getattr(t, "kind", None) == kind and t.alive]
    out.extend(t for t in side.pending_tasks if getattr(t, "kind", None) == kind and t.alive)
    return out


def _source_valid(side: "SideState", task: TowerModifierTask) -> bool:
    """A tower-sourced modifier ends when its tower is gone, upgraded (TerminateOnUserUpgrade) or retargeted
    (TerminateOnUserTargetChange)."""
    if task.source_tower is None:
        return True
    src = side.towers.get(task.source_tower)
    if src is None:
        return False
    if task.terminate_on_upgrade and len(src.upgrade_seq) != task.created_upgrades:
        return False
    if task.terminate_on_target_change and src.targeting != task.created_targeting:
        return False
    return True


def live_auras(side: "SideState") -> list[TowerModifierTask]:
    """Alive, valid aura tasks of the field in task (creation) order."""
    return [t for t in _iter_live(side, "tower_modifier") if t.is_aura and _source_valid(side, t)]


def mark_all_dirty(side: "SideState") -> None:
    for t in side.towers.values():
        t.modifiers_dirty = True


def min_path_mask(a: int, b: int) -> int:
    """``CreateUpgradeLevelMaskForMinUpgrades(uchar a, uchar b)`` @0x1002b649e: the bits ``1 << (j + 5 i)`` of every
    level pair i >= a, j >= b (both <= 4)."""
    a, b = int(a) & 0xFF, int(b) & 0xFF
    return sum(1 << (j + 5 * i) for i in range(a, 5) for j in range(b, 5))


def tower_levels(t: "TowerState") -> tuple[int, int]:
    """The path levels (+0x190, +0x1a0); a placement probe without ``upgrade_seq`` is 0 / 0."""
    seq = getattr(t, "upgrade_seq", ())
    return seq.count(0), seq.count(1)


def _tower_filter_ok(flt: Mapping[str, Any], type_name: str, levels: tuple[int, int] = (0, 0)) -> bool:
    """``CTargetingFilter::Filter`` @0x1001609ae on a CTowerTargetingFilter (GetFlags @0x100160810: term 1 the tower
    type, term 2 ``CreateUpgradeLevelMask(levels) = 1 << (l2 + 5 l1)``). Terms from ``CWeaponFactory::CreateFilterTerms``
    @0x1000af424: TowerType (term 1) and TowerMinPath (term 2, :func:`min_path_mask`); an Include term passes when
    ``flags & mask != 0``, an Exclude term when it is 0."""
    if not flt:
        return True
    bit = 1 << (int(levels[1]) + 5 * int(levels[0]))
    for key, include in (("Include", True), ("Exclude", False)):
        part = flt.get(key) or {}
        tt = part.get("TowerType")
        if tt is not None and (type_name in tt) != include:
            return False
        mp = part.get("TowerMinPath")
        if mp is not None:
            mask = min_path_mask(mp[0] if len(mp) > 0 else 0, mp[1] if len(mp) > 1 else 0)
            if bool(mask & bit) != include:
                return False
    return True


def end_modifier_task(side: "SideState", ctx: "StepContext", task: TowerModifierTask) -> None:
    """Remove the task's ModifierInstances from its towers and kill it (``elapsed >= Duration`` or termination)."""
    if not task.alive:
        return
    task.alive = False
    if task.is_aura:
        mark_all_dirty(side)
        src = side.towers.get(task.source_tower) if task.source_tower is not None else None
        if src is not None and not any(a.source_tower == src.id for a in live_auras(side)):
            src.flags.pop("has_aura", None)
        return
    # RemoveAllModifiers @0x100399182: per tower, its entries removed, then CTowerModifierApplied (on_stack_changed)
    for tid, iid in list(task.targets):
        t = side.towers.get(tid)
        if t is None:
            continue
        t.modifiers = [m for m in t.modifiers if m.insertion_id != iid]
        on_stack_changed(side, ctx, t)
    if task.power is not None:
        from bloonsim.match.events import Event, EventKind

        ctx.emit(Event(kind=EventKind.POWER_EXPIRED, tick=ctx.tick, player=task.owner_player, side=side.index,
                       data={"power": task.power, "task": task.id}))


# ------------------------------------------------------------------------------------------------------------------
# Firing a TowerModifier task (handler in engine.tasks.special)
# ------------------------------------------------------------------------------------------------------------------

def _candidate_towers(side: "SideState") -> list["TowerState"]:
    """Towers of the tower manager (aircraft live in CAircraftManager; power towers are transient)."""
    return [t for t in side.towers.values() if t.kind not in ("aircraft", "power")]


def _add_to_tower(side: "SideState", ctx: "StepContext", task: TowerModifierTask, tower: "TowerState",
                  flag: bool = True) -> None:
    """``CApplyTowerModifierTask::AddModifier`` @0x100398be8 (ES §6.2): clear the level first if ReplacesPriorityLevel
    or not Stackable; then add with a fresh global insertion id; the stack change sends CTowerModifierApplied
    (0x100398d5b, :func:`on_stack_changed`). Nothing when NumPersists (+0x244) is 0. Only with ``flag`` (FireAt and
    the spawned / modifier-applied handlers pass true; the moved handler passes the event's +0x10, which
    ``tower_placement::move_tower`` @0x10053a031 sets to 0): FireSubTasks, CTowerModifierApplied, then NumPersists
    counts down while > 0."""
    if task.persists == 0:
        return
    if task.replaces_level or not task.stackable:
        tower.modifiers = [m for m in tower.modifiers if m.level != task.level]
    elif task.power is not None and ctx.unknowns.power_reactivation != "stack":
        tower.modifiers = [m for m in tower.modifiers if not m.source.startswith(f"task:{task.power}:")]
    iid = ctx.new_id()
    _insert(tower, ModifierInstance(insertion_id=iid, level=task.level,
                                    source=f"task:{task.source_name}:#{task.id}", values=task.values,
                                    terminate_on_upgrade=task.terminate_on_upgrade,
                                    terminate_on_target_change=task.terminate_on_target_change,
                                    task_id=task.id))
    task.targets.append((tower.id, iid))
    if not flag:
        return
    on_stack_changed(side, ctx, tower)
    if task.persists > 0:
        task.persists -= 1


def _remove_from_tower(side: "SideState", ctx: "StepContext", task: TowerModifierTask,
                       tower: "TowerState") -> None:
    """``CApplyTowerModifierTask::RemoveModifiers`` @0x100399520: the task's entries leave the tower (and its map),
    then CTowerModifierApplied for the tower."""
    iids = {iid for tid, iid in task.targets if tid == tower.id}
    if not iids:
        return
    task.targets = [(tid, iid) for tid, iid in task.targets if tid != tower.id]
    tower.modifiers = [m for m in tower.modifiers if m.insertion_id not in iids]
    on_stack_changed(side, ctx, tower)


def _range_now(side: "SideState", task: TowerModifierTask) -> float:
    """The task's modified Range: ``Mod.TargetRange(Range)`` of the user tower's stack (the raw Range without one)."""
    src = side.towers.get(task.source_tower) if task.source_tower is not None else None
    r = f32(task.range)
    if task.use_range_modifier and src is not None:
        r = effective_value(src, "TargetRange", r)
    return r


def _is_in_range(task: TowerModifierTask, tower: "TowerState") -> bool:
    """``CApplyTowerModifierTask::IsInRange`` @0x1003993b4: the user tower with ApplyToUserTower is in range; else
    ``r * r >= d^2`` in float32 at the task's point with r = :attr:`TowerModifierTask.range_now` (no 6.24 TowerModifier
    has an Area rect)."""
    if task.apply_to_user and tower.id == task.source_tower:
        return True
    r = f32(task.range_now)
    return _d2(tower.x, tower.y, task.origin[0], task.origin[1]) <= f32(r * r)


def _user_enabled(side: "SideState", task: TowerModifierTask) -> bool:
    """The event handlers' gate: no user tower, or ``CalculateIsFunctionallyEnabled`` of its stack."""
    src = side.towers.get(task.source_tower) if task.source_tower is not None else None
    if src is None or not src.modifiers:
        return True
    from bloonsim.engine.tasks.powers_sabotage import functionally_enabled

    return functionally_enabled(src)


def on_tower_spawned(side: "SideState", ctx: "StepContext", tower: "TowerState") -> None:
    """``CApplyTowerModifierTask::HandleEvent(CTowerSpawnedEvent)`` @0x10039931e, sent by ``CTowerManager::Add``
    @0x10016c9da (towers, sentries, and aircraft through ``CAircraftManager::Add`` @0x100101dfe; never a power tower)
    to the tasks FireAt subscribed with ModifyNewlySpawnedTowers (+0x249): a task that is alive, whose user tower is
    not the new tower and is functionally enabled, range-tests the new tower (an aircraft at its parent tower +0x428)
    and filters the new tower itself; then RemoveModifiers + AddModifier. Village auras are recombined from the field
    (a new tower starts ``modifiers_dirty``)."""
    at = tower
    if tower.kind == "aircraft" and tower.parent_id is not None:
        at = side.towers.get(tower.parent_id) or tower
    for task in _iter_live(side, "tower_modifier"):
        if task.is_aura or not task.modify_new_towers or task.source_tower == tower.id:
            continue
        if not _user_enabled(side, task):
            continue
        if not _is_in_range(task, at) or not _tower_filter_ok(task.tower_filter, tower.type_name, tower_levels(tower)):
            continue
        _remove_from_tower(side, ctx, task, tower)
        _add_to_tower(side, ctx, task, tower)


def on_tower_moved(side: "SideState", ctx: "StepContext", tower: "TowerState") -> None:
    """``CApplyTowerModifierTask::HandleEvent(CTowerMovedEvent)`` @0x100399746 for the tasks with ModifyMovingTowers
    (+0x24a): a task that is alive with a functionally enabled (or no) user tower, the moved tower not its user tower:
    in range (IsInRange) and passing the filter -> AddModifier when the tower is not in its map yet; otherwise
    RemoveModifiers. The senders are ``tower_placement::move_tower`` @0x10053a031 (0x10053a149: every update of the
    tower being placed, which keeps its stack on completion: called once for the placed tower) and the RedeployTower
    drop of ``CAircraft::UpdateMotion`` (0x10029e8f9; RedeployTower is not modelled). Auras are recombined."""
    for task in _iter_live(side, "tower_modifier"):
        if task.is_aura or not task.modify_moving or task.source_tower == tower.id:
            continue
        if not _user_enabled(side, task):
            continue
        if _is_in_range(task, tower) and _tower_filter_ok(task.tower_filter, tower.type_name, tower_levels(tower)):
            if all(tid != tower.id for tid, _ in task.targets):
                _add_to_tower(side, ctx, task, tower, flag=False)  # move_tower's event flag 0
        else:
            _remove_from_tower(side, ctx, task, tower)


def on_tower_removed(side: "SideState", ctx: "StepContext", tower: "TowerState") -> None:
    """``CApplyTowerModifierTask::HandleEvent(CTowerRemovedEvent)`` @0x100399660 (every task subscribes at FireAt): the
    user tower removed -> RemoveAllModifiers + Terminate (TaskPersistsWithDuration +0x3ed keeps a timed task alive: in
    6.24 data only power tasks set it, and a power task has no user tower here); the removed tower leaves the map; an
    empty map with TargetIsWeaponTaskOrigin (+0x3e9: Overclock) -> RemoveAllModifiers + Terminate."""
    for task in _iter_live(side, "tower_modifier"):
        if task.source_tower == tower.id:
            end_modifier_task(side, ctx, task)
            continue
        if task.is_aura:
            continue
        had = bool(task.targets)
        task.targets = [(tid, iid) for tid, iid in task.targets if tid != tower.id]
        if had and not task.targets and task.target_is_wto:
            end_modifier_task(side, ctx, task)


def on_stack_changed(side: "SideState", ctx: "StepContext", tower: "TowerState") -> None:
    """``CApplyTowerModifierTask::HandleEvent(CTowerModifierApplied)`` @0x100399848, sent for ``tower`` when a stack
    (level > 0) modifier is added (AddModifier) or removed (RemoveModifiers / RemoveAllModifiers): every alive
    non-Area task whose user tower it is (and functionally enabled) re-reads its modified Range (+0x3f0). Larger ->
    ``CTowerManager::GetTowersInRange`` (tower manager only: no aircraft; strict ``d^2 < r^2``) at the task's point
    under the task's filter: each tower that is not the user tower and not in the map gets AddModifier. Smaller ->
    every tower in the map that IsInRange no longer holds (at its own position) gets RemoveModifiers."""
    for task in _iter_live(side, "tower_modifier"):
        if task.is_aura or task.source_tower != tower.id or not _user_enabled(side, task):
            continue
        old, new = f32(task.range_now), _range_now(side, task)
        task.range_now = new
        if new > old:
            have = {tid for tid, _ in task.targets}
            r2 = f32(new * new)
            for t in _candidate_towers(side):
                if t.id == tower.id or t.id in have or not _d2(t.x, t.y, task.origin[0], task.origin[1]) < r2:
                    continue
                if _tower_filter_ok(task.tower_filter, t.type_name, tower_levels(t)):
                    _add_to_tower(side, ctx, task, t)
        elif new < old:
            for tid in list(dict.fromkeys(tid for tid, _ in task.targets)):
                t = side.towers.get(tid)
                if t is not None and not _is_in_range(task, t):
                    _remove_from_tower(side, ctx, task, t)


def _targets_in_range(side: "SideState", ctx: "StepContext", task: TowerModifierTask) -> list["TowerState"]:
    """``CTowerManager::GetTowersInRange`` (strict ``d^2 < r^2``) plus each tower's ``+0x128`` aircraft.

    [RE-AIR] CONFIRMED ``CApplyTowerModifierTask::FireAt`` @0x100399e68: ApplyToUserTower adds the user tower alone
    (0x10039a065, not its aircraft); the candidate loop skips the user tower (0x10039a218); an accepted tower's
    +0x128 entries (``CAircraft`` only: AircraftList and launched planes, never sentries, which are tower-manager
    candidates of their own) get the modifier with no range or filter test (0x10039a22e-0x10039a26e). Aircraft are
    always reached (``UnknownsConfig.boosts_affect_aircraft``, CONFIRMED True; ModifyMovingTowers only subscribes to
    CTowerMovedEvent). FireAt stops the loop once NumPersists reaches 0 (after a tower and its aircraft): :func:`_add_to_tower` does
    nothing then."""
    src = side.towers.get(task.source_tower) if task.source_tower is not None else None
    r = _range_now(side, task)
    r2 = f32(r * r)
    ox, oy = task.origin
    out: list["TowerState"] = []
    chosen: set[int] = set()

    def take(t: "TowerState", filtered: bool = True) -> None:
        if t.id in chosen:
            return
        if filtered and not _tower_filter_ok(task.tower_filter, t.type_name, tower_levels(t)):
            return
        chosen.add(t.id)
        out.append(t)

    if src is not None and task.apply_to_user:
        take(src, filtered=False)
    for t in _candidate_towers(side):
        if src is not None and t.id == src.id:
            continue
        if not _d2(t.x, t.y, ox, oy) < r2 or not _tower_filter_ok(task.tower_filter, t.type_name, tower_levels(t)):
            continue
        take(t)
        for cid in t.children:
            c = side.towers.get(cid)
            if c is None or c.kind != "aircraft":
                continue
            if not ctx.unknowns.boosts_affect_aircraft:
                continue
            take(c, filtered=False)
    return out


def fire_tower_modifier(task: "TaskSpec", tctx: "TaskContext") -> TowerModifierTask | None:
    """``CApplyTowerModifierTask::FireAt``: create the aura / timed / permanent modifier task (ES §6.2, §9.2)."""
    p = task.params
    ctx = tctx.ctx
    side = tctx.side
    if "Area" in p:
        ctx.report_unimplemented("TowerModifier.Area")
    src = tctx.tower if (tctx.tower is not None and tctx.tower.kind != "power") else None
    power = tctx.extra.get("power")
    level = int(p.get("PriorityLevel", 0))
    raw_dur = p.get("Duration")
    duration = f32(float(raw_dur)) if raw_dur is not None and float(raw_dur) > 0 else None
    is_aura = duration is None and level == AURA_PRIORITY_LEVEL and src is not None
    origin = tctx.origin
    if p.get("TargetIsWeaponTaskOrigin") and tctx.target_point is not None:
        origin = tctx.target_point
    elif src is not None and tctx.origin == (0.0, 0.0):
        origin = (src.x, src.y)
    apply_to_user = p.get("ApplyToUserTower")
    if apply_to_user is None:
        apply_to_user = ctx.unknowns.apply_to_user_tower_default
    mt = TowerModifierTask(
        id=ctx.new_id(), owner_player=tctx.owner_player,
        source_name=power or (src.type_name if src is not None else "power"),
        source_tower=src.id if src is not None else None, level=level,
        values=parse_modifier_values(p.get("Modifier")), range=f32(float(p.get("Range", 0.0))), origin=origin,
        # [WS9] CApplyTowerModifierTask::FireAt 0x10039a1a8-0x10039a1c3 always scales Range by the task's
        # Mod.TargetRange (UseRangeModifier is not one of its keys: ReadJSON @0x1003984c2); only an Area rect
        # (+0x258) bypasses it.
        duration=duration, is_aura=is_aura, use_range_modifier=True,
        replaces_level=bool(p.get("ReplacesPriorityLevel", False)), stackable=bool(p.get("Stackable", True)),
        terminate_on_upgrade=bool(p.get("TerminateOnUserUpgrade", False)),
        terminate_on_target_change=bool(p.get("TerminateOnUserTargetChange", False)),
        # [WS9] ctor @0x100397f9f: ModifyNewlySpawnedTowers (+0x249) and ModifyMovingTowers (+0x24a) default true
        modify_new_towers=bool(p.get("ModifyNewlySpawnedTowers", True)), apply_to_user=bool(apply_to_user),
        modify_moving=bool(p.get("ModifyMovingTowers", True)),
        target_is_wto=bool(p.get("TargetIsWeaponTaskOrigin", False)), persists=int(p.get("NumPersists", -1)),
        tower_filter=dict(p.get("TargetingFilter") or {}), weapon_slot=tctx.weapon_slot, task_path=tctx.path,
        created_upgrades=len(src.upgrade_seq) if src is not None else 0,
        created_targeting=src.targeting if src is not None else "", power=power,
    )
    mt.range_now = _range_now(side, mt)  # FireAt +0x3f0 (0x10039a1a8)
    if is_aura:
        assert src is not None
        for old in live_auras(side):
            if old.source_tower == src.id and old.weapon_slot == mt.weapon_slot and old.task_path == mt.task_path:
                if old.created_upgrades == mt.created_upgrades and old.values == mt.values:
                    return old  # already active (the aura weapon fired again)
                end_modifier_task(side, ctx, old)
        add_live_task(side, ctx, mt)
        src.flags["has_aura"] = True
        mark_all_dirty(side)
        return mt
    # FireAt subscribes to every event before the AddModifier loop: an AddModifier's CTowerModifierApplied reaches it
    add_live_task(side, ctx, mt)
    for t in _targets_in_range(side, ctx, mt):
        _add_to_tower(side, ctx, mt, t)
    if p.get("RoundDuration") is not None:
        # [pw-eco] end round (CApplyTowerModifierTask +0x234): a companion live task (engine.tasks.powers_economy)
        from bloonsim.engine.tasks.powers_economy import attach_round_duration

        attach_round_duration(task, tctx, mt)
    return mt


def process_tower_modifier_task(side: "SideState", gd: "GameData", ctx: "StepContext",
                                task: TowerModifierTask) -> None:
    """Live processor body for kind "tower_modifier" (registered in engine.tasks.special)."""
    if not _source_valid(side, task):
        end_modifier_task(side, ctx, task)
        return
    if task.source_tower is not None:
        # [pw-sabotage] source IsFunctionallyEnabled transitions
        from bloonsim.engine.tasks.powers_sabotage import on_modifier_task_process

        on_modifier_task_process(side, ctx, task)
    if task.is_aura or task.duration is None:
        return
    task.elapsed = f32(task.elapsed + ctx.dt)
    if task.elapsed >= task.duration:
        end_modifier_task(side, ctx, task)


# ------------------------------------------------------------------------------------------------------------------
# Village auras
# ------------------------------------------------------------------------------------------------------------------

def _changes_stat(stat: str, pair: tuple[Any, Any]) -> bool:
    """[RE-UPG] CONFIRMED CTowerManager::CombineModifiers @0x10016d59c: a modifier "changes" a numeric stat when
    ``|f(100) - 100| > 0.01``, f = its own calc (``x*a + b``; PoppingPower as an int)."""
    a, b = f32(float(pair[0])), f32(float(pair[1]))  # the float32 fields (apply_stack)
    if stat in MODIFIER_INT_STATS:
        v = float(int(math.trunc(f32(f32(100 * a) + b))))
    else:
        v = f32(f32(100.0 * a) + b)
    return abs(v - 100.0) > 0.01


def combine_auras(side: "SideState", ctx: "StepContext | None", x: float, y: float, type_name: str | None,
                  exclude_source: int | None, levels: tuple[int, int] = (0, 0)) -> dict[str, tuple[Any, Any]]:
    """``CTowerManager::CombineModifiers`` for a point: per carried stat, the first aura (task order) in range that
    changes it (ES §6.2). Range: ``d^2 <= Mod.TargetRange(Range)^2`` with the source tower's stack when
    UseRangeModifier."""
    out: dict[str, tuple[Any, Any]] = {}
    auras = live_auras(side)
    if not auras:
        return out
    rule = ctx.unknowns.aura_changes_stat_rule if ctx is not None else "non_identity"
    for a in auras:
        src = side.towers.get(a.source_tower) if a.source_tower is not None else None
        if src is None:
            continue
        if exclude_source is not None and src.id == exclude_source and not a.apply_to_user:
            continue
        if src.modifiers:
            # [pw-sabotage] RecombineTowerModifiers 0x10016db5c: an aura whose source is not functionally enabled
            from bloonsim.engine.tasks.powers_sabotage import functionally_enabled

            if not functionally_enabled(src):
                continue
        if type_name is not None and not _tower_filter_ok(a.tower_filter, type_name, levels):
            continue
        r = f32(a.range)
        if a.use_range_modifier:
            r = effective_value(src, "TargetRange", r)
        if _d2(x, y, src.x, src.y) > f32(r * r):
            continue
        for stat in AURA_CARRY_STATS:
            if stat in out:
                continue
            pair = a.values.get(stat)
            if pair is None:
                continue
            if rule == "non_identity" and not _is_flag_pair(pair) and not _changes_stat(stat, pair):
                continue
            out[stat] = pair
    return out


def recombine_if_dirty(side: "SideState", gd: "GameData", ctx: "StepContext", tower: "TowerState") -> None:
    """Rebuild the tower's level-0 aura modifiers from the field's aura sources when ``modifiers_dirty``.
    Wave-1 seam default: clear the flag when no tower on the field has an aura weapon (WS4 replaces the check)."""
    if not tower.modifiers_dirty:
        return
    keep = [m for m in tower.modifiers if not m.is_aura]
    combined = combine_auras(side, ctx, tower.x, tower.y, tower.type_name, exclude_source=tower.id,
                             levels=tower_levels(tower))
    if combined:
        keep.append(ModifierInstance(insertion_id=0, level=AURA_PRIORITY_LEVEL, source="aura", values=combined,
                                     is_aura=True))
        keep.sort(key=lambda m: (m.level, m.insertion_id))
    tower.modifiers = keep
    tower.modifiers_dirty = False


def price_multiplier(ms: "MatchState", gd: "GameData", player: int, x: float, y: float, *,
                     tower_id: int | None = None, type_name: str | None = None) -> float:
    """Cost modifier at a position (village discount, Price Gouge). Wave-1 default: 1.0 when no tower has
    modifiers or auras. [merge] Purchases no longer use this: ``match.tower_price`` follows the binary (the buying
    tower's own stack, ``x*a + b`` in float32, then rounding to a multiple of 5).

    ``tower_id``: price an upgrade of that tower (its own auras excluded, its non-aura Cost modifiers included).
    Returns the product of the ``a`` factors; every Cost pair in 6.24 data has ``b == 0``."""
    side = ms.sides[player]
    tower = side.towers.get(tower_id) if tower_id is not None else None
    auras = live_auras(side)
    if not auras and (tower is None or not tower.modifiers):
        return 1.0
    mult = 1.0
    if auras:
        tn = type_name if type_name is not None else (tower.type_name if tower is not None else None)
        pair = combine_auras(side, None, x, y, tn, exclude_source=tower_id).get("Cost")
        if pair is not None:
            mult = f32(mult * float(pair[0]))
    if tower is not None:
        for m in tower.modifiers:
            if m.is_aura:
                continue
            pair = m.values.get("Cost")
            if pair is not None and not _is_flag_pair(pair):
                mult = f32(mult * float(pair[0]))
    return mult
