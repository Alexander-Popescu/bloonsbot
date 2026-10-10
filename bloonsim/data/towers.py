"""Tower, upgrade and weapon definitions.  [WS1]

Files (research/towers/_schema_group_a.md §1-6, _schema_group_b.md §1-4):
* ``TowerDefinitions/<TypeName>.tower`` (list: ``TowerDefinitions/CacheList.json``; also aircraft/sub-towers and
  power "towers" such as ``TrackPower_RedHotSpikes.tower``; ``TestTower`` is excluded from play).
* ``UpgradeDefinitions/<TypeName>.upgrades`` (8 entries: path 1 t1..t4 then path 2 t1..t4).
* ``WeaponDefinitions/<TypeName>/<file>.weapon`` (folder = TypeName of the tower that owns the weapon).
* ``TowerSpriteUpgradeDefinitions/<SpriteUpgradeDefinition>``: ``UpgradeLevels`` keys = the legal combos.

Weapons are exposed as a generic tree: :class:`WeaponSpec` (root fields) with :class:`TaskSpec` children
(``type`` + every other field in ``params`` + ``children`` from the nested ``Tasks``). The engine dispatches on
``TaskSpec.type`` through ``bloonsim.engine.tasks``; unknown types never break loading.

Read-only convention: ``params``/``raw`` are plain dicts (picklable) and must never be mutated after loading.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping


@dataclass(frozen=True, slots=True)
class TaskSpec:
    """One node of a weapon task tree."""

    type: str  # task "Type" (Projectile, MultiFire, AreaOfEffect, Damage, StatusEffect, ...)
    params: Mapping[str, Any]  # every field except "Type" and "Tasks" (Movement stays a nested dict)
    children: tuple["TaskSpec", ...] = ()


@dataclass(frozen=True, slots=True)
class WeaponSpec:
    """A weapon after upgrade resolution (or as loaded, for base weapons)."""

    file: str  # e.g. "DartMonkey.weapon"
    folder: str  # WeaponDefinitions/<folder>
    params: Mapping[str, Any]  # root fields except "Tasks" (TargetRange, CooldownTime, FireDelayTime, ...)
    tasks: tuple[TaskSpec, ...]

    def nominal_interval(self) -> float:
        """``CooldownTime*CooldownTimeMultiplier + FireDelayTime*FireDelayTimeMultiplier`` (multipliers default 1).
        Nominal seconds only. The engine rounds each phase up to whole ticks (ES §6.1, ``engine.weapons``)."""
        raise NotImplementedError("WS1")


@dataclass(frozen=True, slots=True)
class TowerDef:
    type_name: str
    base_cost: float
    # placement (research/maps/placement.md §3, §5)
    can_be_placed_on_land: bool
    can_be_placed_in_water: bool
    can_be_placed_on_path: bool
    can_be_placed_anywhere: bool
    can_be_overlapped: bool
    use_radius_placement: bool
    placement_radius: float
    placement_w: float
    placement_h: float
    # targeting / weapons
    can_target_camo: bool
    targeting_mode: str
    available_target_modes: tuple[str, ...]
    default_weapons: tuple[str, ...]  # slot -> file ("" = empty)
    active_weapon_slots: tuple[bool, ...]
    fires_weapons_in_sequence: bool
    firing_sequence: tuple[tuple[int, ...], ...]
    placement_firing_sequence: tuple[int, ...]
    aircraft_list: tuple[str, ...]
    duration: float | None  # temporary towers (PhoenixPlane 23 s)
    # upgrades
    upgrade_names: tuple[tuple[str, ...], tuple[str, ...]]  # [path][tier-1]
    upgrade_prices: tuple[tuple[float, ...], tuple[float, ...]]  # [path][tier-1], per tier (not cumulative)
    legal_combos: frozenset[tuple[int, int]]  # from TowerSpriteUpgradeDefinitions UpgradeLevels
    sprite_upgrade_definition: str | None
    raw: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class UpgradeDef:
    """One entry of ``<TypeName>.upgrades`` (kept raw; resolution lives in ``data/upgrades.py``)."""

    tower: str
    path: int  # 0 or 1
    tier: int  # 1..4
    name: str
    is_aircraft_upgrade: bool
    tower_upgrades: tuple[Mapping[str, Any], ...]  # TowerUpgrade / TowerUpgrades
    weapon_upgrades: tuple[Mapping[str, Any], ...]  # WeaponUpgrade / WeaponUpgrades
    raw: Mapping[str, Any] = field(default_factory=dict)


def parse_task(node: Mapping[str, Any]) -> TaskSpec:
    """Convert one raw task dict (with nested ``Tasks``) into a :class:`TaskSpec`."""
    raise NotImplementedError("WS1")


def load_weapon(root: Path, folder: str, file: str) -> WeaponSpec:
    raise NotImplementedError("WS1")


def load_towers(root: Path) -> dict[str, TowerDef]:
    """Every .tower listed in CacheList.json plus aircraft/sub-tower/power towers referenced by others."""
    raise NotImplementedError("WS1")


def load_upgrades(root: Path, towers: Mapping[str, TowerDef]) -> dict[tuple[str, int, int], UpgradeDef]:
    """Key: (tower type, path 0/1, tier 1..4)."""
    raise NotImplementedError("WS1")
