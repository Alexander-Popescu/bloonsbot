"""Bloons on one field: storage, the BLOONS phase, spawning, popping, children, regrow, leaks.  [WS2]

Engine rules (docs/simulator/engine_semantics.md "ES" §2.1, §3; all CONFIRMED unless noted):

**BLOONS phase** (``CBloonManager::Process``):
1. Spawn-modifier upkeep: decrement ``SideState.spawn_modifiers[*].remaining``; remove at <= 0 ("> 0 before
   subtracting", so a modifier lives one tick past zero).
2. Free the bloons deleted last tick.
3. For each bloon in vector order (= ascending id):
   1. **Leak check** first: ``distance >= route length`` -> ``CBloonEscapedEvent``, lives -= file RBE
      (``match.economy.lose_lives``). This happens even if the bloon was marked popped.
   2. ``CBloon::Process``: statuses tick in ascending bit order (``engine.status.tick_statuses``, WS4 seam). Then
      the speed: ``s = BaseSpeed*(SpeedMultiplier + max(1, 1+(r-31)*0.2)*SpeedModifier)``, times each status's
      speed scale, then the ZOMG floor ``max(s, 0.5*base)``. No move if Ice/Stun or stopped. Then
      ``distance += max(1, (round-85)/115*6.6) * s * dt``. All of this is float32. The bloon moves even when it
      is marked popped.
   3. If marked popped: pop it (children, below). Else, if a regrow is due: upgrade it.
4. Children and regrown bloons are appended (they don't move this tick). Then the spatial grid is rebuilt
   (a derived cache in ``ctx.scratch``).

**Damage only marks** a bloon popped (``health <= 0``). The pop resolves in the next tick's BLOONS phase.

**Children**: ``n`` children (``ChildBloons`` order) at ``d - floor(n/2)*s + i*s`` with
``s = min(half sprite width, 20)`` (per-type widths: ``UnknownsConfig.child_spacing_px``). Children get the
round MOAB-health scaling but never pass through ``Add``: no spawn modifiers, no sent half-health. Under
Freeplay, a non-MOAB parent makes only one child. Children copy the parent's hit memory (20-entry projectile
ring and 16-entry MOAB-ancestor ring; a MOAB-class parent adds its own id first). Statuses lose one layer;
the survivors are copied to the children whose filter accepts them, and only the first child inherits the
regrow timer.

**Overkill** is discarded unless the parent carries MultiLayerDamage (every child takes the full overflow;
dead children pop recursively in the same tick) or RBEDamage (an overflow pool spent across the children in
order). If the overflow is >= the children's RBE, no children are created in those two cases.

**Regrow**: +1 layer every 3.0 s toward the spawned type. The timer runs at half rate when glued and pauses
under Ice/Shred/MoveOnCurve/Vac/Misdirection. The regrown bloon is a new full-health bloon appended at the same
distance, keeping hit memory and statuses.

**Natural list**: bloons added with ``sent = false`` count in ``SideState.round.natural_alive`` until popped or
leaked (children never count). Round completion depends on it (``match.rounds``).

**Freeplay** natural bloons (round > TargetRound) get the Freeplay status: Ceramic HP = 38, and a non-MOAB
parent pops into one child.

Columns other workstreams may READ: ``id, alive, popped, type_idx, health, x, y, distance, route, camo, regrow,
sent, natural``. WS4's status seam returns per-bloon speed factors and stop flags; it does not write columns.
Everything else is private to WS2. All float columns are float32.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.state import SideState
    from bloonsim.match.state import MatchState


def _f(n: int = 0) -> np.ndarray:
    return np.zeros(n, dtype=np.float32)


def _i(n: int = 0) -> np.ndarray:
    return np.zeros(n, dtype=np.int64)


def _b(n: int = 0) -> np.ndarray:
    return np.zeros(n, dtype=np.bool_)


@dataclass(slots=True)
class BloonTable:
    """Structure-of-arrays storage in **vector order** (creation order). No slot reuse: removal compacts stably
    at the start of the next BLOONS phase ("EmptyTrash"). All arrays have length ``n``."""

    n: int = 0
    id: np.ndarray = field(default_factory=_i)
    alive: np.ndarray = field(default_factory=_b)  # False once removed (compacted next tick)
    popped: np.ndarray = field(default_factory=_b)  # marked by damage; resolved next BLOONS phase
    type_idx: np.ndarray = field(default_factory=_i)  # index into GameData.bloon_order
    spawned_type_idx: np.ndarray = field(default_factory=_i)  # regrow target (type when Regen was applied)
    health: np.ndarray = field(default_factory=_f)  # float32 HP of the current layer
    max_health: np.ndarray = field(default_factory=_f)
    route: np.ndarray = field(default_factory=_i)  # start node index; see engine.paths.side_routes
    distance: np.ndarray = field(default_factory=_f)  # float32 distance along the route
    x: np.ndarray = field(default_factory=_f)
    y: np.ndarray = field(default_factory=_f)
    camo: np.ndarray = field(default_factory=_b)  # mirrors the Camo status, for fast filtering
    regrow: np.ndarray = field(default_factory=_b)  # mirrors the Regen status
    regrow_timer: np.ndarray = field(default_factory=_f)
    sent: np.ndarray = field(default_factory=_b)
    natural: np.ndarray = field(default_factory=_b)  # in the natural-bloon list (top-level natural, not yet popped)
    underground: np.ndarray = field(default_factory=_b)
    spawn_round: np.ndarray = field(default_factory=_i)
    #: sparse per-bloon data keyed by bloon id (never iterated for decisions without sorting by id)
    statuses: dict[int, dict[int, object]] = field(default_factory=dict)  # id -> {status bit: StatusInstance} (WS4)
    hit_ring: dict[int, list[int]] = field(default_factory=dict)  # id -> last <= 20 projectile ids
    moab_ancestors: dict[int, list[int]] = field(default_factory=dict)  # id -> last <= 16 MOAB-ancestor ids
    overflow: dict[int, float] = field(default_factory=dict)  # id -> overkill carried by MultiLayer/RBEDamage

    def append(self, **cols: object) -> int:
        """Append one bloon (all columns), return its row index."""
        raise NotImplementedError("WS2")

    def compact(self) -> None:
        """Stable removal of rows with ``alive == False`` (keeps vector order)."""
        raise NotImplementedError("WS2")

    def row_of(self, bloon_id: int) -> int:
        """Row of a bloon id (binary search: ids are ascending in vector order)."""
        raise NotImplementedError("WS2")


def bloon_speed(gd: "GameData", type_name: str, round_index: int) -> float:
    """``CBloon::GetBloonSpeed`` (float32): base speed before statuses, floor and late ramp."""
    raise NotImplementedError("WS2")


def late_speed_factor(round_index: int) -> float:
    """``max(1, (round - 85)/115 * 6.6)`` from UpdateMotion (1.0 up to round 102)."""
    raise NotImplementedError("WS2")


def initial_health(gd: "GameData", type_name: str, round_index: int, *, sent: bool, freeplay: bool) -> float:
    """HP of a new layer: MOAB-class round scaling x BloonInitialHealthModifier, x0.5 for sent MOAB-class while
    round < DifficultyMOABFullStrengthRound (``Add`` only, never children); Freeplay Ceramic = 38."""
    raise NotImplementedError("WS2")


def add_bloon(side: "SideState", gd: "GameData", ctx: "StepContext", type_name: str, *, sent: bool, camo: bool,
              regrow: bool) -> int:
    """``CBloonManager::Add``: spawn at distance 0 of the natural or send route (pattern rotation advances, sends
    included), apply the field's alive spawn modifiers to sent bloons (Bloon Boost speed status with
    ``duration = remaining``), half HP for sent MOAB-class, Camo/Regen statuses, Freeplay status. Natural bloons
    join the natural list. Returns the bloon id."""
    raise NotImplementedError("WS2")


def mark_damage(side: "SideState", row: int, new_health: float) -> None:
    """Set the float32 health; ``<= 0`` marks the bloon popped (called by engine.damage, WS3)."""
    raise NotImplementedError("WS2")


def remove_bloon(side: "SideState", row: int, *, counts_as_popped: bool) -> None:
    """Delete without children (Bloonchipper suck, Snipe, empty-region removal); leaves the natural list if
    ``counts_as_popped``."""
    raise NotImplementedError("WS2")


def remaining_rbe(gd: "GameData", side: "SideState", row: int) -> float:
    """RBE still represented by a bloon (current layer HP + children RBE), for analyzers and observations."""
    raise NotImplementedError("WS2")


def process_bloons(ms: "MatchState", gd: "GameData", ctx: "StepContext") -> None:
    """Phase BLOONS for field ``ctx.slot`` (see module doc for the exact order)."""
    raise NotImplementedError("WS2")
