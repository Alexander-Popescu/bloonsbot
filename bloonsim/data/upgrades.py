"""Upgrade application: (tower, purchase sequence) -> :class:`ResolvedTower`.  [WS1]

**Engine model (ES §6.1, CONFIRMED; it wins over research):** ``CTowerFactory::ApplyUpgrade`` applies each upgrade
**incrementally at purchase time**, in purchase order. The research "rebuild model" (research/towers/
_schema_group_a.md §5, _schema_group_b.md §7) is an approximation: where it differs, the incremental result is
the truth, and the difference must be reported (WS1 acceptance).

Per purchased upgrade, in order, against the tower's *current* state:
1. ``TowerUpgrade(s)``: ``Weapons`` (a slot swap loads a fresh copy of the weapon file; ``""`` empties the slot;
   the runtime gives a swapped slot a new idle weapon), then ``Replace`` / ``Adjust`` / ``EnableSlot``. With
   ``IsAircraftUpgrade``, these go to the aircraft (``AircraftList[0]``).
2. ``WeaponUpgrade(s)`` on the current slots: ``SlotIndex``/``SlotIndices`` (neither -> slot 0), ``Adjust`` (numbers
   add, nested dicts add per key, lists append), ``Replace`` (nested dicts: ``ResolutionPolicy.nested_replace``),
   ``TaskUpgrade`` op scripts. ``SelectByType`` = all matches at the shallowest depth (siblings policy:
   ``ResolutionPolicy.select_by_type_siblings``); ``SelectByLocation`` indexes ``Tasks``.
   ``RequiresMinUpgradeCounters [a, b]`` is checked against the counters **after this purchase** (INFERRED: the
   counters at purchase time; WS1 documents any case where the choice matters).
Empty selections and absent fields are no-ops (count them for the conformance report).

Combo cost = ``BaseCost + sum of the listed prices of the bought tiers`` at PriceModifier 1.0. The match applies
PriceModifier, village discounts and powers on top.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Mapping

from bloonsim.data.towers import WeaponSpec

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.unknowns import UnknownsConfig


@dataclass(frozen=True, slots=True)
class ResolutionPolicy:
    select_by_type_siblings: str = "all"  # UnknownsConfig.select_by_type_siblings
    nested_replace: str = "deep_merge"  # UnknownsConfig.nested_replace

    @classmethod
    def from_unknowns(cls, u: "UnknownsConfig") -> "ResolutionPolicy":
        return cls(select_by_type_siblings=u.select_by_type_siblings, nested_replace=u.nested_replace)


#: (tower type, purchase sequence of path indices), e.g. ("BananaFarm", (0, 0, 1)) = 2/1 bought p1, p1, p2.
ResolvedKey = tuple[str, tuple[int, ...]]


@dataclass(frozen=True, slots=True)
class ResolvedTower:
    key: ResolvedKey
    tiers: tuple[int, int]  # (path-1 tier, path-2 tier)
    tower_fields: Mapping[str, Any]  # .tower fields after TowerUpgrade Replace/Adjust (CanTargetCamo, ...)
    weapons: tuple[WeaponSpec | None, ...]  # by slot (None = empty slot)
    active_slots: tuple[bool, ...]  # after EnableSlot ops (slots past the list: True)
    swapped_slots_last: tuple[int, ...]  # slots whose weapon the *last* upgrade replaced (runtime: new idle weapon)
    aircraft: "ResolvedTower | None"  # resolved aircraft sub-tower with IsAircraftUpgrade ops
    combo_cost: float  # base + listed upgrade prices (PriceModifier 1.0)
    noop_ops: tuple[str, ...] = ()  # descriptions of ops that selected nothing (diagnostics)
    extra: Mapping[str, Any] = field(default_factory=dict)


def is_legal_combo(gd: "GameData", tower: str, p1: int, p2: int) -> bool:
    """True iff ``f"{p1}{p2}"`` is in the tower's sprite UpgradeLevels (21 combos for every player tower)."""
    raise NotImplementedError("WS1")


def is_legal_sequence(gd: "GameData", tower: str, seq: tuple[int, ...]) -> bool:
    """Every prefix of ``seq`` is a legal combo (tiers are bought in order within a path)."""
    raise NotImplementedError("WS1")


def combo_cost(gd: "GameData", tower: str, p1: int, p2: int) -> float:
    raise NotImplementedError("WS1")


def upgrade_price(gd: "GameData", tower: str, path: int, tier: int) -> float:
    """Price of buying ``tier`` (1..4) on ``path`` (0/1), before modifiers."""
    raise NotImplementedError("WS1")


def resolve_tower(gd: "GameData", tower: str, seq: tuple[int, ...],
                  policy: ResolutionPolicy = ResolutionPolicy()) -> ResolvedTower:
    """Apply the upgrades of ``seq`` incrementally, in purchase order. ``GameData.resolved`` memoizes it per
    (key, policy), building each result from its memoized prefix."""
    raise NotImplementedError("WS1")


def rebuild_model(gd: "GameData", tower: str, p1: int, p2: int,
                  policy: ResolutionPolicy = ResolutionPolicy()) -> ResolvedTower:
    """The research rebuild model (file order), kept **only** to diff against the incremental model."""
    raise NotImplementedError("WS1")
