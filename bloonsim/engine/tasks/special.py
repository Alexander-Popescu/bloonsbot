"""Special-tower task handlers: buffs, sub-towers, economy, utility.  [WS4]

Parameters are documented per tower in research/towers/*.md. Many of these task types are implemented only
in the game binary; the data holds just their parameters (_schema_group_b.md §4: TrapBloon, Sacrifice,
BloonAdjustment, BoostReducer, PlayerDamage, TransferGame, OverclockTask, ...). Each handler's docstring must
cite its source. Behaviour not in research stays NotImplementedError or an UNKNOWN knob.

WS4: handlers whose behaviour is not documented report ``UNIMPLEMENTED`` once per match through
``StepContext.report_unimplemented`` (strict mode raises) instead of crashing the sim.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from bloonsim.engine import collectables as _collectables  # noqa: F401  (registers live kind "collectable")
from bloonsim.engine import modifiers as _modifiers
from bloonsim.engine.tasks import TaskContext, register, register_live

if TYPE_CHECKING:
    from bloonsim.data.towers import TaskSpec


@register("TowerModifier")
def tower_modifier(task: "TaskSpec", tctx: TaskContext) -> None:
    """Aura (level 0, recombined by engine.modifiers) or timed modifier (creates a live "tower_modifier" task)
    on towers in range; pairs [a, b] => x*a + b (ES §6.2)."""
    _modifiers.fire_tower_modifier(task, tctx)


@register_live("tower_modifier")
def live_tower_modifier(side, gd, ctx, task) -> None:  # noqa: ANN001 - LiveProcessor signature
    """``elapsed += dt``; at ``elapsed >= Duration`` remove its ModifierInstances from the towers (Tower Boost: 12 s,
    i.e. 721 ticks with float32 accumulation)."""
    _modifiers.process_tower_modifier_task(side, gd, ctx, task)


@register("LaunchAircraft")
def launch_aircraft(task: "TaskSpec", tctx: TaskContext) -> None:
    """``CLaunchAircraftTask`` (ES §6.3, §7.1): spawn the aircraft sub-tower (engine.subtowers)."""
    from bloonsim.engine.subtowers import launch_aircraft as _launch

    _launch(task, tctx)


@register("CreateTower")
def create_tower(task: "TaskSpec", tctx: TaskContext) -> None:
    """Temporary sub-tower (sentries; TowerLifetime; UseParentTowerUpgradeLevel)."""
    from bloonsim.engine.subtowers import create_subtower

    create_subtower(task, tctx)


@register("Collectable")
def collectable(task: "TaskSpec", tctx: TaskContext) -> None:
    """Banana/crate pickup or bank deposit (Bank: true) (engine.collectables)."""
    _collectables.fire_collectable(task, tctx)


@register("IncomeChange")
def income_change(task: "TaskSpec", tctx: TaskContext) -> None:
    """Owner income += MoneyRange (match.economy.update_income).

    ``CIncomeChangeTask`` draws ``u`` from the tower RNG (ES §7.1, @0x10062e376): ``delta = lerp(MoneyRange, u) *
    MoneyMultiplier``. Bank income (+30/+80, ``FiresOnRoundEnd``) fires at this field's ROUND START ([RE-ECO]
    CONFIRMED, ``engine.weapons._fire_on_round_start``); UpdateIncome @0x10024edd0 adds it (cumulative).
    ``UnknownsConfig.bank_income_change_cumulative`` False applies it once per tower."""
    from bloonsim.match.economy import update_income

    p = task.params
    ctx = tctx.ctx
    if p.get("CopyOpponentsEco") or p.get("MoneyPerRound") is not None:
        ctx.report_unimplemented("IncomeChange.eco_power")
        return
    tower = tctx.tower
    if tower is not None and not ctx.unknowns.bank_income_change_cumulative:
        if tower.flags.get("income_change_applied"):
            return
        tower.flags["income_change_applied"] = True
    u = _collectables.draw_unit(tower, ctx) if tower is not None else 0.0
    delta = float(_collectables.lerp_range(p.get("MoneyRange", [0, 0]), u)) * float(p.get("MoneyMultiplier", 1.0))
    update_income(ctx.ms, tctx.gd, ctx, tctx.owner_player, delta)


@register("CollectCollectables")
def collect_collectables(task: "TaskSpec", tctx: TaskContext) -> None:
    """Farmers / the chipper's unused slot: the pickup flight (Speed, CollectionDelay) is not in ES."""
    tctx.ctx.report_unimplemented("CollectCollectables")


@register("BloonSpawnedEvent")
def bloon_spawned_event(task: "TaskSpec", tctx: TaskContext) -> None:
    tctx.ctx.report_unimplemented("BloonSpawnedEvent")


@register("RestoreAmmo", "EnableWeaponSlot", "ChangeSubtaskEnabled")
def weapon_control(task: "TaskSpec", tctx: TaskContext) -> None:
    """``EnableWeaponSlot SlotIndex`` turns a slot on; ``RestoreAmmo SlotIndex Amount`` refills ammo
    (research/towers/_schema_group_b.md §3-4; INFERRED: adds ``Amount`` to the slot's ammo, Rocket Storm 6).
    ``ChangeSubtaskEnabled`` and the RoundRobin/Proxied RestoreAmmo of Glaive Lord are not documented."""
    tower = tctx.tower
    p = task.params
    if task.type == "ChangeSubtaskEnabled" or tower is None or "SlotIndex" not in p or p.get("RoundRobin"):
        tctx.ctx.report_unimplemented(task.type)
        return
    slot = int(p["SlotIndex"])
    ws = tower.weapons[slot] if 0 <= slot < len(tower.weapons) else None
    if ws is None:
        return
    if task.type == "EnableWeaponSlot":
        ws.enabled = True
    else:
        ws.ammo = int(ws.ammo or 0) + int(p.get("Amount", 0))


@register("RBEProjectile", "TrapBloon")
def rbe_capture(task: "TaskSpec", tctx: TaskContext) -> None:
    """Bloon Trap (MaxRBE) and similar RBE-absorbing items."""
    tctx.ctx.report_unimplemented(task.type)


@register("Sacrifice", "BloonAdjustment", "BoostReducer", "PlayerDamage", "TransferGame", "OverclockTask",
          "RedeployTower")
def binary_only(task: "TaskSpec", tctx: TaskContext) -> None:
    """Behaviour coded in the binary; implement each only from research (else keep raising)."""
    tctx.ctx.report_unimplemented(task.type)
