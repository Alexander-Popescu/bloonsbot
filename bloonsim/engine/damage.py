"""Damage application (ES §5.6, §3.4, CONFIRMED).  [WS3]

* ``CApplyDamageTask::FireAt``: ``dmg = Mod.Damage(Amount)``: for each modifier ``trunc(d*a + b)`` (integer);
  then ``CBloon::ApplyDamage(dmg, type, canPopAll)``.
* ``ApplyDamage``:
  1. If immune (``type & immunity``) and not ``canPopAll``: nothing.
  2. DamageMultiplier status: ``d*m + a`` (float).
  3. ``health -= d`` (float32).
  4. ``health <= 0``: mark popped (``engine.bloons.mark_damage``). The pop and the children resolve in the
     next BLOONS phase. The overflow is used only with MultiLayerDamage / RBEDamage.
* Freeze ORs Piercing into the immunity mask while it lasts (WS4 status; read the effective mask here).
* Damage type 0 (typeless, DoT ticks) bypasses every immunity.
* Immunity masks come from ``BloonDef.damage_immunity`` mapped with ``constants.DAMAGE_TYPE_FLAGS``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.state import SideState


@dataclass(frozen=True, slots=True)
class HitResult:
    damaged: bool  # False if immune
    marked_popped: bool  # health reached <= 0 (resolves next tick)
    bounce: bool  # Lead/frozen immune to a non-Juggernaut type -> the projectile's pierce becomes 0


def immunity_mask(side: "SideState", gd: "GameData", row: int) -> int:
    """Type immunity mask plus status-granted bits (Freeze -> Piercing)."""
    raise NotImplementedError("WS3")


def apply_damage(side: "SideState", gd: "GameData", ctx: "StepContext", row: int, amount: int,
                 damage_type: str, *, can_pop_all: bool = False, source_tower: int | None = None) -> HitResult:
    raise NotImplementedError("WS3")
