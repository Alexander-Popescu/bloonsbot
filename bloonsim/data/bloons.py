"""Bloon definitions (``BloonDefinitions/*.bloon``; list from ``BloonDefinitions/CacheList.json``).  [WS1]

Research: research/bloons.md. Notes:
* ``MOAB.bloon`` is absent from CacheList.json but MOAB rounds exist; load it anyway (rounds.md OQ 7).
* ``TestBloon.bloon`` is not in CacheList and must not be loaded.
* RBE is the file value (already includes children); lives lost on leak = file RBE.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping


@dataclass(frozen=True, slots=True)
class BloonDef:
    name: str  # "Red" ... "ZOMG" (file stem)
    initial_health: float  # InitialHealth (HP of this layer)
    rbe: int  # RBE (file value; lives lost on leak)
    children: tuple[str, ...]  # ChildBloons, file stems in order
    base_speed: float  # BaseSpeed
    speed_multiplier: float  # SpeedMultiplier
    radius: float  # Radius (projectile collision); default Scale * 13 when absent (ES §0)
    hit_addon: float  # HitAddon: added to tower range and AoE radius (ES §4.3, §5.5); default 0
    damage_immunity: frozenset[str]  # DamageImmunity (membership tests only)
    status_immunity: frozenset[str]  # StatusImmunity
    is_moab_class: bool  # type flag >= constants.MOAB_CLASS_MIN_FLAG (MOAB/BFB/ZOMG)
    can_go_underground: bool  # CanGoUnderground (default true; MOAB-class false) (ES §0, §3.2)
    rotate_to_path_direction: bool | None
    draw_layer: str | None  # DrawLayer ("Air" for MOAB-class)
    scale: float | None  # Scale (visual)
    raw: Mapping[str, Any] = field(default_factory=dict)


def load_bloons(root: Path) -> tuple[dict[str, BloonDef], tuple[str, ...]]:
    """Return (defs by name, rank order Red..ZOMG).

    Rank order = ascending ``constants.BLOON_TYPE_FLAGS`` (CONFIRMED, ES §0): Red, Blue, Green, Yellow, Pink, Black,
    White, Lead, Zebra, Rainbow, Ceramic, MOAB, BFB, ZOMG.
    """
    raise NotImplementedError("WS1")
