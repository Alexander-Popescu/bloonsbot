"""Power-weapon task handlers.  [WS4]

Boosts Only needs three powers (ES §9, ARCHITECTURE §12):
* Tower Boost: a ``TowerModifier`` (Range 100000, level 1, Duration 12, Cooldown/FireDelay x0.55556) on the caster's
  towers existing at cast (special.tower_modifier + live "tower_modifier").
* Bloon Boost: ``ApplyBloonSpawnModifier`` (SpeedMultiplier 1.2, Duration 12, Affects PlayerSent = flag 4,
  AffectsChildren true, Persists -1). It adds a ``SpawnModifierInstance`` to the **opponent's field** when the
  activation message arrives (``match.network``), and copies its IntervalMult (1.0) into the queued sent waves.
  Sent bloons that *spawn* while it is alive get a BloonSpeedBoost speed status x1.2 lasting the window's
  remaining time.
* Red Hot Spikes: a placed power tower (FireWeaponAndDestroy) whose weapon spawns a ``Continual`` 20-pierce
  Plasma projectile (core). The spread comes from the power tower's RNG (``UnknownsConfig.track_power_seed``).
  It never expires (``RemoveAfterRoundStart`` is never read).
Other power task types are registered so they report cleanly; they raise until implemented.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from bloonsim.engine.tasks import TaskContext, register
from bloonsim.f32 import f32

if TYPE_CHECKING:
    from bloonsim.data.towers import TaskSpec
    from bloonsim.engine.state import SpawnModifierInstance


@register("ApplyBloonSpawnModifier")
def apply_bloon_spawn_modifier(task: "TaskSpec", tctx: TaskContext) -> "SpawnModifierInstance | None":
    """Add the SpawnModifierInstance to the field given by ``tctx.side`` (the caller picks the opponent's field).

    ``CApplyBloonSpawnModifierTask::Apply`` (ES §9.3): ``CBloonManager::AddBloonSpawnModifier``, then
    ``CRoundManager::ApplyModifierToWaves`` copies (IntervalMult, RemainingTime, id) into the queued sent waves
    (PlayerSent modifiers only touch the sent queue)."""
    from bloonsim.engine.spawning import WaveModifier
    from bloonsim.engine.state import SpawnModifierInstance
    from bloonsim.engine.status import affects_flag

    p = task.params
    ctx = tctx.ctx
    side = tctx.side
    affects_name = p.get("Affects", "PlayerSent")
    affects = affects_flag(affects_name)
    if affects == 0:
        ctx.report_unimplemented(f"ApplyBloonSpawnModifier.Affects:{affects_name}")
        return None
    # [pw-bloon] UpgradeBloon(Max), TargetingFilter, Persists and the Bloon/Camo/Regrow cost multipliers are applied
    # by engine.tasks.powers_bloon (spawn, upkeep, send price); CompoundEffect / BonusHealthEffect are visual only.
    # [pw-eco] IncomeNegativeMultiplier / IncomePositiveMultiplier are read from ``side.spawn_modifiers[*].params``
    # by match.sends.quote (the sender's own bloon manager, ES §8.1). Nothing is left unimplemented here.
    m = SpawnModifierInstance(
        id=ctx.new_id(), source=str(tctx.extra.get("power", "")), owner_player=tctx.owner_player,
        remaining=f32(float(p.get("Duration", 0.0))), affects=affects,
        speed_multiplier=float(p.get("SpeedMultiplier", 1.0)),
        interval_multiplier=float(p.get("IntervalMultiplier", 1.0)),
        health_multiplier=float(p.get("HealthMultiplier", 1.0)),
        affects_children=bool(p.get("AffectsChildren", True)), persists=int(p.get("Persists", -1)),
        params={k: v for k, v in p.items() if k != "Tasks"},
    )
    side.spawn_modifiers.append(m)
    for wave in side.spawner.send_queue:
        wave.modifiers.append(WaveModifier(modifier_id=m.id, interval_multiplier=m.interval_multiplier,
                                           remaining=m.remaining))
    return m


@register("CreateAtPathPoint", "ScreenWipe", "FireOverTime")
def other_power_tasks(task: "TaskSpec", tctx: TaskContext) -> None:
    """Shield / Juggerlanche / Lightning Bolts: not needed for Boosts Only."""
    tctx.ctx.report_unimplemented(task.type)
