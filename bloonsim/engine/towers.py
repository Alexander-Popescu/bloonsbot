"""Tower runtime state and the TOWERS phase.  [WS3]

Engine rules (ES §4, §6, §7.2), CONFIRMED unless noted:
* TOWERS phase (``CTowerManager::Process``): towers in placement order. Per tower: recombine modifiers if dirty
  (``engine.modifiers.recombine_if_dirty``, WS4 seam). Then, per weapon slot: ``FindTarget`` every tick (no
  sticky target), then the weapon state machine (``engine.weapons``). A stunned or disabled tower does not
  process at all, so its timers freeze. ``FiresWeaponsInSequence``: only the current slot of each sequence group
  runs, plus ManuallyFired slots outside the sequence. Other non-sequenced slots never fire.
* **Upgrades apply incrementally at purchase** (``CTowerFactory::ApplyUpgrade``), in purchase order. The rebuild
  model of research/towers/_schema_group_a.md §5 is only an approximation. The static definition of a tower is
  therefore ``GameData.resolved(type, upgrade_seq)``, where ``upgrade_seq`` is the purchase sequence of path
  indices. A swapped-in weapon is a new CWeapon, idle and ready (INFERRED, ``UnknownsConfig.weapon_on_swap``);
  in-place edits keep the timer.
* **RNG**: ``rng_state`` is the tower's MINSTD state, copied to its sub-objects. It is reseeded at every round start
  by ``rng.tower_reseed_states`` (global order: slot 0's towers, then slot 1's). A tower placed mid-round is
  seeded from ``clock()`` (``UnknownsConfig.new_tower_seed``). Buying an upgrade advances it one MINSTD step and
  copies it to the sub-objects.
* Lifetimes: a real-time ``Duration`` always runs. A round-time ``TowerLifetime`` (sentries) counts down only
  while a round is active.

Fields other workstreams may READ: everything below. WS4 WRITES ``modifiers``/``modifiers_dirty``/``bank``/``store``.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.data.upgrades import ResolvedTower
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.state import SideState
    from bloonsim.match.state import MatchState


class WeaponPhase(enum.IntEnum):
    """``CWeapon+0x60`` (ES §6.1)."""

    WINDUP = 0
    COOLDOWN = 1
    IDLE = 2


@dataclass(slots=True)
class WeaponState:
    slot: int
    phase: WeaponPhase = WeaponPhase.IDLE  # constructor state = idle
    timer: float = 0.0  # float32; reset to 0 on every transition (overshoot discarded)
    target: int | None = None  # bloon id found this tick (weapon+0xc8)
    aim_angle: float = 0.0  # last aim direction (used when the wind-up commits without a target)
    enabled: bool = True  # ActiveWeaponSlots / EnableWeaponSlot / DisabledOnTargetModes
    ammo: int | None = None  # TotalAmmo-gated weapons
    shots_this_round: int = 0  # MaxShots + AllowFiringOnlyOnRoundStart (farms, bank deposits)
    cooldown_override: float | None = None  # farms: CooldownTime = window / MaxShots at round start (SpreadCooldownOverRound)
    sequence_pos: int = 0  # position inside a FiringSequence group
    private: dict[str, Any] = field(default_factory=dict)  # owner-defined scratch (keys documented by WS3)


@dataclass(slots=True)
class TowerState:
    id: int
    type_name: str
    x: float  # float32
    y: float  # float32
    upgrade_seq: tuple[int, ...] = ()  # purchase order of paths (0/1), e.g. (0, 0, 1)
    kind: str = "tower"  # "tower" | "aircraft" | "subtower" | "power"
    parent_id: int | None = None
    children: list[int] = field(default_factory=list)  # +0x128 list: aircraft and sub-tower ids, in order
    owner: int = 0  # player index (== field index)
    placed_tick: int = 0
    total_spent: float = 0.0  # float64 cash actually paid (sell basis; UnknownsConfig.sell_value_basis)
    targeting: str = ""  # current target mode
    aim_point: tuple[float, float] | None = None  # ManualActive / ManualPassive towers
    rng_state: int = 1  # MINSTD state (CBaseTower+0x330)
    weapons: list[WeaponState | None] = field(default_factory=list)  # by slot
    modifiers: list[Any] = field(default_factory=list)  # engine.modifiers.ModifierInstance (WS4)
    modifiers_dirty: bool = True
    enabled: bool = True  # CalculateIsEnabled (stun / knock-out)
    bank: Any = None  # engine.collectables.BankState | None (WS4)
    store: Any = None  # tower-specific store, e.g. Bloonchipper bloon store (WS4)
    lifetime_left: float | None = None  # real-time Duration (always runs)
    round_lifetime_left: float | None = None  # TowerLifetime (counts only while a round is active)
    flags: dict[str, Any] = field(default_factory=dict)  # misc toggles (flight mode, submerged, ...)

    @property
    def p1(self) -> int:
        return self.upgrade_seq.count(0)

    @property
    def p2(self) -> int:
        return self.upgrade_seq.count(1)

    @property
    def spec_key(self) -> tuple[str, tuple[int, ...]]:
        return (self.type_name, self.upgrade_seq)


def spec(gd: "GameData", tower: TowerState) -> "ResolvedTower":
    """The resolved definition of the tower's current purchase sequence (memoized in GameData)."""
    raise NotImplementedError("WS3")


def create_tower(side: "SideState", gd: "GameData", ctx: "StepContext", type_name: str, x: float, y: float,
                 *, owner: int, price_paid: float, kind: str = "tower", parent_id: int | None = None) -> TowerState:
    """Insert a tower (the caller validates and pays). Seeds ``rng_state`` per ``UnknownsConfig.new_tower_seed``,
    fires ``PlacementFiringSequence``, and emits the tower-spawned event."""
    raise NotImplementedError("WS3")


def apply_upgrade(side: "SideState", gd: "GameData", ctx: "StepContext", tower: TowerState, path: int,
                  price_paid: float) -> None:
    """Append ``path`` to ``upgrade_seq`` and apply that one upgrade incrementally. Swapped slots get new idle
    weapons; edited slots keep their state. Advance ``rng_state`` one MINSTD step and copy it to the children."""
    raise NotImplementedError("WS3")


def remove_tower(side: "SideState", ctx: "StepContext", tower_id: int) -> TowerState:
    """Remove a tower and its dependants (children, and live tasks with TerminateOnTowerRemoved)."""
    raise NotImplementedError("WS3")


def sell_value(tower: TowerState, gd: "GameData", round_index: int) -> int:
    """``trunc(value * SellPriceModifier)`` with the round term (``RoundSellPriceModifier`` = 0 here)."""
    raise NotImplementedError("WS3")


def reseed_all_towers(ms: "MatchState") -> None:
    """``ReSeedTowers`` at round start: ``rng.tower_reseed_states`` over slot 0's towers, then slot 1's (placement
    order; sub-objects from ``children``). Run by the round start (host StartRound / guest HandleHostStartingARound)."""
    raise NotImplementedError("WS3")


def process_towers(ms: "MatchState", gd: "GameData", ctx: "StepContext") -> None:
    """Phase TOWERS for field ``ctx.slot``."""
    raise NotImplementedError("WS3")
