"""Special-tower task handlers: buffs, sub-towers, economy, utility.  [WS4]

Parameters are documented per tower in research/towers/*.md. Many of these task types are implemented only
in the game binary; the data holds just their parameters (_schema_group_b.md §4: TrapBloon, Sacrifice,
BloonAdjustment, BoostReducer, PlayerDamage, TransferGame, OverclockTask, ...). Each handler's docstring must
cite its source. Behaviour not in research stays NotImplementedError or an UNKNOWN knob.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from bloonsim.engine import collectables as _collectables  # noqa: F401  (registers live kind "collectable")
from bloonsim.engine.tasks import TaskContext, register, register_live

if TYPE_CHECKING:
    from bloonsim.data.towers import TaskSpec


@register("TowerModifier")
def tower_modifier(task: "TaskSpec", tctx: TaskContext) -> None:
    """Aura (level 0, recombined by engine.modifiers) or timed modifier (creates a live "tower_modifier" task)
    on towers in range; pairs [a, b] => x*a + b (ES §6.2)."""
    raise NotImplementedError("WS4")


@register_live("tower_modifier")
def live_tower_modifier(side, gd, ctx, task) -> None:  # noqa: ANN001 - LiveProcessor signature
    """``elapsed += dt``; at ``elapsed >= Duration`` remove its ModifierInstances from the towers (Tower Boost: 12 s,
    i.e. 721 ticks with float32 accumulation)."""
    raise NotImplementedError("WS4")


@register("LaunchAircraft")
def launch_aircraft(task: "TaskSpec", tctx: TaskContext) -> None:
    raise NotImplementedError("WS4")


@register("CreateTower")
def create_tower(task: "TaskSpec", tctx: TaskContext) -> None:
    """Temporary sub-tower (sentries; TowerLifetime; UseParentTowerUpgradeLevel)."""
    raise NotImplementedError("WS4")


@register("Collectable")
def collectable(task: "TaskSpec", tctx: TaskContext) -> None:
    """Banana/crate pickup or bank deposit (Bank: true) (engine.collectables)."""
    raise NotImplementedError("WS4")


@register("IncomeChange")
def income_change(task: "TaskSpec", tctx: TaskContext) -> None:
    """Owner income += MoneyRange (match.economy.update_income)."""
    raise NotImplementedError("WS4")


@register("CollectCollectables")
def collect_collectables(task: "TaskSpec", tctx: TaskContext) -> None:
    raise NotImplementedError("WS4")


@register("BloonSpawnedEvent")
def bloon_spawned_event(task: "TaskSpec", tctx: TaskContext) -> None:
    raise NotImplementedError("WS4")


@register("RestoreAmmo", "EnableWeaponSlot", "ChangeSubtaskEnabled")
def weapon_control(task: "TaskSpec", tctx: TaskContext) -> None:
    raise NotImplementedError("WS4")


@register("RBEProjectile", "TrapBloon")
def rbe_capture(task: "TaskSpec", tctx: TaskContext) -> None:
    """Bloon Trap (MaxRBE) and similar RBE-absorbing items."""
    raise NotImplementedError("WS4")


@register("Sacrifice", "BloonAdjustment", "BoostReducer", "PlayerDamage", "TransferGame", "OverclockTask",
          "RedeployTower")
def binary_only(task: "TaskSpec", tctx: TaskContext) -> None:
    """Behaviour coded in the binary; implement each only from research (else keep raising)."""
    raise NotImplementedError("WS4")
