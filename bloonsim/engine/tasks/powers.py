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

if TYPE_CHECKING:
    from bloonsim.data.towers import TaskSpec


@register("ApplyBloonSpawnModifier")
def apply_bloon_spawn_modifier(task: "TaskSpec", tctx: TaskContext) -> None:
    """Add the SpawnModifierInstance to the field given by ``tctx.side`` (the caller picks the opponent's field)."""
    raise NotImplementedError("WS4")


@register("CreateAtPathPoint", "ScreenWipe", "FireOverTime")
def other_power_tasks(task: "TaskSpec", tctx: TaskContext) -> None:
    """Shield / Juggerlanche / Lightning Bolts: not needed for Boosts Only."""
    raise NotImplementedError("WS4 (not required for Boosts Only)")
