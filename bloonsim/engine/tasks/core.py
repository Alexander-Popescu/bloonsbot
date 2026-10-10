"""Core attack task handlers and live-task processors.  [WS3]

Semantics: docs/simulator/engine_semantics.md §5 (wins on conflicts), research/towers/_schema_group_a.md §6,
_schema_group_b.md §4. ``StatusEffect`` here only *dispatches* to ``engine.status.apply_status`` (WS4 owns status
behaviour). In AoE (ES §5.5), inclusion is ``dist <= Range + HitAddon`` (inclusive). Camo is excluded unless
``CanHitCamo``. Lead is excluded only when ``CanHitLead`` is false. Bloons are taken in grid order (optionally
sorted by strength, then distance; the sort is not stable) up to MaxTargets. AoE ignores hit memory and pierce.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from bloonsim.engine.projectiles import process_projectile
from bloonsim.engine.tasks import TaskContext, register, register_live

if TYPE_CHECKING:
    from bloonsim.data.towers import TaskSpec

register_live("projectile")(process_projectile)


@register_live("aoe")
def live_aoe(side, gd, ctx, task) -> None:  # noqa: ANN001 - LiveProcessor signature
    """AreaOfEffect with Duration > 0: fires again every tick until its duration ends (ES §5.5)."""
    raise NotImplementedError("WS3")


@register_live("timer")
def live_timer(side, gd, ctx, task) -> None:  # noqa: ANN001
    """TimerFire: run the children when TimeDelay elapses (float32 timer)."""
    raise NotImplementedError("WS3")


@register("Projectile", "Harpoon")
def projectile(task: "TaskSpec", tctx: TaskContext) -> None:
    """Spawn a projectile (engine.projectiles.spawn_projectile); children run on collision/terminate."""
    raise NotImplementedError("WS3")


@register("MultiFire")
def multi_fire(task: "TaskSpec", tctx: TaskContext) -> None:
    """Run the child FireCount times with InitialOffset/AngleIncrement/Offsets/AimAtTarget/ShotDelay."""
    raise NotImplementedError("WS3")


@register("AreaOfEffect")
def area_of_effect(task: "TaskSpec", tctx: TaskContext) -> None:
    """Apply children to up to MaxTargets bloons within Range of the current point (deterministic order)."""
    raise NotImplementedError("WS3")


@register("Damage")
def damage(task: "TaskSpec", tctx: TaskContext) -> None:
    """engine.damage.apply_damage on ``tctx.hit_row`` with Mod.Damage(Amount)/DamageType."""
    raise NotImplementedError("WS3")


@register("DamageSpread")
def damage_spread(task: "TaskSpec", tctx: TaskContext) -> None:
    raise NotImplementedError("WS3")


@register("StatusEffect")
def status_effect(task: "TaskSpec", tctx: TaskContext) -> None:
    """Dispatch to engine.status.apply_status (WS4); ``MultiLayerDamage`` is read by ``damage`` instead."""
    raise NotImplementedError("WS3")


@register("RemoveStatusEffect")
def remove_status_effect(task: "TaskSpec", tctx: TaskContext) -> None:
    """Strip Camo / Regen from the hit bloon (and other statuses via engine.status)."""
    raise NotImplementedError("WS3")


@register("ChainTasks")
def chain_tasks(task: "TaskSpec", tctx: TaskContext) -> None:
    raise NotImplementedError("WS3")


@register("TimerFire")
def timer_fire(task: "TaskSpec", tctx: TaskContext) -> None:
    """Create a live "timer" task that runs the children after TimeDelay."""
    raise NotImplementedError("WS3")


@register("RandomFire")
def random_fire(task: "TaskSpec", tctx: TaskContext) -> None:
    """Pick a random point (path-only / placement-only options): a Lehmer-16807 RNG seeded from the tower RNG
    draws an angle and a radius (``x * 4.656613e-10``); the +-5 libc jitter uses ``UnknownsConfig.libc_rand_source``."""
    raise NotImplementedError("WS3")


@register("RayIntersect")
def ray_intersect(task: "TaskSpec", tctx: TaskContext) -> None:
    raise NotImplementedError("WS3")
