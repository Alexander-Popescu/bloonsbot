"""Bloon status effects (ES §5.7, §3.1, §3.5, CONFIRMED unless noted).  [WS4]

* **One effect per type** (status bit, ``constants.STATUS_FLAGS``), stored per bloon as {bit: StatusInstance}
  and processed in **ascending bit order**. Re-applying the same type: if ``AllowTimeRemainingOverride`` the
  remaining time is reset to the new duration (it can shorten); otherwise the new effect is discarded.
  Statuses never stack.
* Application (``CApplyStatusEffectTask::Apply``): Duration and SpeedScale pass through the modifier stack;
  ``force = (CanPopAllBloons and non-MOAB) or IgnoreImmunity``; diminishing returns ``duration * base^n``.
  ``PercentageChance`` is rolled (tower RNG) only for MoveToPath/TempestTornado; for the other statuses see
  ``UnknownsConfig.percentage_chance_other_statuses``.
* Speed: ``s = status.CalculateBloonSpeed(s)`` per status; different slows multiply; ZOMG floor applied by WS2.
  Ice (stop), Stun -> no movement this tick. Expired statuses are removed after contributing to this tick.
* Freeze: ORs Piercing into the bloon's immunity mask while active. Glue/DoT/Napalm: 1 typeless damage per
  ``DamageRate`` (timer carried; at most one tick of damage per frame; DoT removed beyond RangeFromTower;
  Napalm threshold ``rate - 0.0001``). CrippleMOAB lasts x0.35 on a ZOMG. StrongGlue on MOAB-class: duration
  x0.5, speed scale x1.33 / x1.2.
* On pop (``ClearStatusEffects``): every status loses one layer (NumPersists; -1 never). The survivors are copied
  to the children whose filter accepts them (the child's immunities apply). Bloon Boost speed copies get the
  full original duration back (``GetCopy``; INFERRED inheritance path).
* Regrow (Regen 0x400): see ``constants.REGROW_*``; implemented by WS2 using :func:`regrow_rate`.

**Seam contract with WS2:** ``engine.bloons.process_bloons`` calls :func:`tick_statuses` once per tick for every
bloon row that is processed, before moving it. The wave-1 default returns "no effect" when the bloon has no
statuses.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.data.towers import TaskSpec
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.state import SideState


@dataclass(slots=True)
class StatusInstance:
    bit: int  # constants.STATUS_FLAGS value
    remaining: float  # float32 seconds; -1 = permanent
    layers_left: int  # NumPersists (-1 = all layers)
    speed_scale: float = 1.0
    damage_rate: float = -1.0  # seconds between DoT ticks; -1 = none
    dot_timer: float = 0.0
    source_tower: int | None = None
    source_player: int | None = None
    params: dict[str, Any] = field(default_factory=dict)  # remaining task fields verbatim


@dataclass(frozen=True, slots=True)
class StatusTick:
    speed_factor: float = 1.0  # product of the statuses' speed scales
    stop: bool = False  # Ice / Stun / stop flags: no movement this tick
    extra_immunity: int = 0  # e.g. Piercing while frozen


NO_EFFECT = StatusTick()


def tick_statuses(side: "SideState", gd: "GameData", ctx: "StepContext", row: int) -> StatusTick:
    """Advance the statuses of one bloon (ascending bit), apply their DoT, expire them.

    Wave-1 seam default: ``NO_EFFECT`` when the bloon has no statuses."""
    bid = int(side.bloons.id[row])
    if not side.bloons.statuses.get(bid):
        return NO_EFFECT
    raise NotImplementedError("WS4")


def regrow_rate(side: "SideState", row: int) -> float:
    """Regrow timer rate: 1.0, 0.5 when glued, 0.0 when paused (Ice/Shred/MoveOnCurve/Vac/Misdirection).
    Wave-1 default 1.0 when the bloon has no statuses."""
    bid = int(side.bloons.id[row])
    if not side.bloons.statuses.get(bid):
        return 1.0
    raise NotImplementedError("WS4")


def apply_status(side: "SideState", gd: "GameData", ctx: "StepContext", row: int, task: "TaskSpec",
                 *, source_tower: int | None, source_player: int, modifier_snapshot: tuple[Any, ...] = ()) -> bool:
    """Apply a StatusEffect task to one bloon; returns False if immune, discarded or the chance roll failed."""
    raise NotImplementedError("WS4")


def on_pop(side: "SideState", parent_id: int, child_ids: list[int]) -> None:
    """ClearStatusEffects + copy the survivors to the children (called by engine.bloons, WS2).
    Wave-1 seam default: nothing to do when the parent had no statuses."""
    if not side.bloons.statuses.get(parent_id):
        return
    raise NotImplementedError("WS4")
