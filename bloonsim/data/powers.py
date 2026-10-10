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
    requires_unlocked: str | None  # first prerequisite (the data lists at most one)
    raw: Mapping[str, Any] = field(default_factory=dict)
    #: every prerequisite in ``RequiresUnlocked`` (a list in the data)  [WS1]
    requires_unlocked_all: tuple[str, ...] = ()

    @property
    def is_assault_category(self) -> bool:
        """One of the five loadout categories (Card powers and ``BLANK`` are never usable in Assault)."""
        return self.category in ASSAULT_CATEGORIES


POWER_DIR = "PowerDefinitions"
#: Categories selectable in an Assault loadout (research/powers.md §1).
ASSAULT_CATEGORIES: tuple[str, ...] = ("Tower", "Bloon", "Economy", "Sabotage", "Track")


def _strip_ext(name: str, ext: str) -> str:
    return name[:-len(ext)] if name.endswith(ext) else name


def parse_power(raw: Mapping[str, Any], file_name: str) -> PowerDef:
    req = raw.get("RequiresUnlocked")
    if isinstance(req, str):
        req_all: tuple[str, ...] = (req,) if req else ()
    else:
        req_all = tuple(req or ())
    pos = raw.get("PlacementPosition")
    tower = raw.get("TowerType")
    weapon = raw.get("Weapon")
    return PowerDef(
        type_name=str(raw.get("TypeName", _strip_ext(file_name, ".power"))),
        category=str(raw.get("Category", "") or ""),
        count=int(raw.get("Count", 0) or 0),
        max_cooldown=float(raw.get("MaxCooldown", 0.0) or 0.0),
        min_cooldown=float(raw.get("MinCooldown", 0.0) or 0.0),
        placement_mode=str(raw.get("PlacementMode", "") or ""),
        targeting_side=str(raw.get("TargetingSide", "") or ""),
        tower_type=str(tower) if tower else None,
        weapon=str(weapon) if weapon else None,
        has_initial_cooldown=bool(raw.get("HasInitialCooldown", True)),
        placement_position=(float(pos[0]), float(pos[1])) if pos else None,
        requires_unlocked=req_all[0] if req_all else None,
        raw=raw,
        requires_unlocked_all=req_all,
    )


def load_powers(root: Path) -> dict[str, PowerDef]:
    """Every power in ``PowerDefinitions/CacheList.json`` (CacheList order), keyed by TypeName."""
    from bloonsim.data import jsonc

    d = Path(root) / POWER_DIR
    out: dict[str, PowerDef] = {}
    for f in jsonc.load(d / "CacheList.json")["Files"]:
        p = parse_power(jsonc.load(d / f), f)
        out[p.type_name] = p
    return out


def usable_powers(powers: Mapping[str, PowerDef], banned: tuple[str, ...] = ()) -> tuple[str, ...]:
    """Powers a loadout may hold in Assault: an Assault category and not banned. Pass
    ``RulesInfo.banned_powers`` of the mode that decides the loadout (Default.mode bans the two Mega Boosts)."""
    return tuple(n for n, p in powers.items() if p.is_assault_category and n not in banned)
