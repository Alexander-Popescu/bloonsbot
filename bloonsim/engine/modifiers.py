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
  children (``UnknownsConfig.boosts_affect_aircraft``); towers placed later are not boosted.
* The stack is re-evaluated every tick by the weapon state machine, so a running cooldown changes at once.
  Projectiles keep the stack snapshot taken at fire time. Abilities use only ``AbilityCooldown``.

**Seam contract:** WS3 calls ``effective_value`` / ``has_flag`` / ``recombine_if_dirty``. The wave-1 defaults are
identity / ``base`` / no-op for a tower with no modifiers.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.state import SideState
    from bloonsim.engine.towers import TowerState
    from bloonsim.match.state import MatchState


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


def effective_value(tower: "TowerState", stat: str, base: float) -> float:
    """Apply the tower's modifier stack to ``stat`` (float32; ints truncated per step for integer stats).
    Wave-1 seam default: identity when the tower has no modifiers."""
    if not tower.modifiers:
        return base
    raise NotImplementedError("WS4")


def has_flag(tower: "TowerState", flag: str, base: bool) -> bool:
    """Boolean modifiers such as CanTargetCamo / CanPopAllBloons. Wave-1 default: ``base`` when no modifiers."""
    if not tower.modifiers:
        return base
    raise NotImplementedError("WS4")


def recombine_if_dirty(side: "SideState", gd: "GameData", ctx: "StepContext", tower: "TowerState") -> None:
    """Rebuild the tower's level-0 aura modifiers from the field's aura sources when ``modifiers_dirty``.
    Wave-1 seam default: clear the flag when no tower on the field has an aura weapon (WS4 replaces the check)."""
    if not tower.modifiers and not any(t.flags.get("has_aura") for t in side.towers.values()):
        tower.modifiers_dirty = False
        return
    raise NotImplementedError("WS4")


def price_multiplier(ms: "MatchState", gd: "GameData", player: int, x: float, y: float) -> float:
    """Cost modifier at a position (village discount, Price Gouge). Wave-1 default: 1.0 when no tower has
    modifiers or auras."""
    side = ms.sides[player]
    if not any(t.modifiers or t.flags.get("has_aura") for t in side.towers.values()):
        return 1.0
    raise NotImplementedError("WS4")
