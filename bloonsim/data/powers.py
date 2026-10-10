"""Power definitions (``PowerDefinitions/*.power``, list from its CacheList.json).  [WS1]

Research: research/powers.md, research/powers/*.md, economy_and_rules.md §9. Effects are implemented by each
power's ``TowerType`` + ``Weapon`` (``TowerDefinitions/<TowerType>.tower``, ``WeaponDefinitions/<TowerType>/...``),
run through the engine task registry. ``Category: Card`` and ``BLANK`` powers are loaded but never usable in Assault.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping


@dataclass(frozen=True, slots=True)
class PowerDef:
    type_name: str  # e.g. "TowerPower_Boost"
    category: str  # Tower / Bloon / Economy / Sabotage / Track / Card / ""
    count: int  # uses per match
    max_cooldown: float  # MaxCooldown (s)
    min_cooldown: float  # MinCooldown (s, floor for reducers)
    placement_mode: str  # InstantUse / Tower / TargetTower
    targeting_side: str  # Self / Opponent
    tower_type: str | None  # agent tower
    weapon: str | None  # agent weapon file
    has_initial_cooldown: bool  # absent -> True (only TrackPower_Shield sets False)
    placement_position: tuple[float, float] | None  # Spike Storm [120, 160]
    requires_unlocked: str | None
    raw: Mapping[str, Any] = field(default_factory=dict)


def load_powers(root: Path) -> dict[str, PowerDef]:
    raise NotImplementedError("WS1")
