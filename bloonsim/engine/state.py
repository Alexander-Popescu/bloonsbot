"""Per-field world state and small shared engine types.  [WS0 contract]

A ``SideState`` is one player's field: in engine terms, that player's authoritative ``CGame`` (bloons, tasks,
towers, round manager). ``players[i]`` (the ``CGameProfile``) owns ``sides[i]``. ``SideState`` composes stores
owned by the workstreams (BloonTable: WS2; towers and projectiles: WS3; collectables: WS4; spawner: WS2).
Everything here is plain data: it pickles, clones and digests (ARCHITECTURE §3, §7). Derived per-tick caches,
such as the 24x16 spatial grid, live in ``StepContext.scratch``, never here.

Container orders are CONFIRMED (ES §10): bloons = creation order (children and regrows appended); tasks =
insertion order, with tasks created during the TASKS pass appended after it (``pending_tasks``); towers =
placement order; statuses = ascending bit; modifiers = priority level, then insertion id.

Wave-2 agents may only append fields with defaults, tagged ``# [WSn]``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from bloonsim.engine.bloons import BloonTable
from bloonsim.engine.spawning import SideSpawnerState
from bloonsim.engine.towers import TowerState


@dataclass(slots=True)
class IdAllocator:
    """One monotonically increasing id counter per match (entities never reuse ids). Bloon ids therefore follow
    the engine's vector order: creation order, with children and regrows appended."""

    next_id: int = 1

    def new(self) -> int:
        i = self.next_id
        self.next_id += 1
        return i


@dataclass(slots=True)
class SpawnModifierInstance:
    """``SBloonSpawnModifier`` on a field's bloon manager (ES §8.3, §9.3), added by bloon powers (WS4) on the
    *receiving* field when the power's network event arrives. Applied by spawning (WS2) to bloons that spawn
    while it is alive.

    ``remaining`` is decremented in the BLOONS phase; the modifier is removed when it reaches <= 0. The test is
    "> 0 before subtracting", so it lives one tick past zero.
    """

    id: int
    source: str  # power TypeName, e.g. "BloonPower_Boost"
    owner_player: int  # caster
    remaining: float  # float32 seconds
    affects: int  # flag 4 = PlayerSent
    speed_multiplier: float = 1.0  # -> CModifySpeedStatusEffect(BloonSpeedBoost) at spawn
    interval_multiplier: float = 1.0  # copied into queued sent waves (ApplyModifierToWaves)
    health_multiplier: float = 1.0
    affects_children: bool = True
    persists: int = -1  # number of bloons it may affect (-1 = unlimited)
    params: dict[str, Any] = field(default_factory=dict)  # the other weapon fields, verbatim


@dataclass(slots=True)
class RoundSlotState:
    """One field's round-manager status (ES §2.4)."""

    round: int = 0  # this field's round counter (equal on both fields in practice)
    active: bool = False  # CRoundManager+0x40
    natural_alive: int = 0  # size of the natural-bloon intrusive list (top-level natural bloons not yet popped/leaked)
    completed_at: float | None = None  # match time when this field's current round completed
    spawn_window: float = 0.0  # CRound::GetDuration() of the current round (fail-safe timer)
    pattern_round: int = 0  # CPatternedPathModifier outer index; reset on round end to (round+1) % n
    pattern_pos: int = 0  # rotation position; advanced on every spawned bloon (sends too)


@dataclass(slots=True)
class SideState:
    index: int  # == index of the owning/defending player (== engine slot)
    map_name: str
    map_side: str  # "left" | "right"
    bloons: BloonTable = field(default_factory=BloonTable)
    towers: dict[int, TowerState] = field(default_factory=dict)  # insertion order = placement order
    #: Live tasks in insertion order: ProjectileState (WS3), CollectableState (WS4), timed tower-modifier tasks
    #: (WS4), AoE-with-duration / timer tasks (WS3), ... Each value has ``id``, ``kind`` and ``alive``; it is
    #: processed by ``engine.tasks.LIVE_PROCESSORS[kind]``.
    tasks: dict[int, Any] = field(default_factory=dict)
    #: Tasks created during the TASKS pass; appended to ``tasks`` after it (they first run next tick).
    pending_tasks: list[Any] = field(default_factory=list)
    spawner: SideSpawnerState = field(default_factory=SideSpawnerState)
    spawn_modifiers: list[SpawnModifierInstance] = field(default_factory=list)
    round: RoundSlotState = field(default_factory=RoundSlotState)
    #: per-field statistics (pops per tower id, leaks, RBE leaked ...) for analyzers and tests
    stats: dict[str, Any] = field(default_factory=dict)
    #: [WS9] bloon id -> ids of Target-movement projectiles whose movement target (+0x48) it is: the observers of
    #: CBloonPopped/Upgraded/EscapedEvent (CTargetMovement::HandleEvent @0x100411656 / 0x100411686 / 0x1004116b6).
    homing: dict[int, list[int]] = field(default_factory=dict)
    #: [hooks] Analysis experiments (selective popping, ``bloonsim.analysis``), never set in a real match. Bloon type
    #: names this field's weapons never pick as a target (``targeting.apply_filter``; projectiles, AoE and DoT can
    #: still hit them), and type names that take no damage at all on this field (``damage.apply_damage``). They
    #: change the future, so they are digested, but only when non-empty: a default state's digest is unchanged.
    target_exclude_types: tuple[str, ...] = field(default=(), metadata={"digest": "unless_default"})
    damage_exclude_types: tuple[str, ...] = field(default=(), metadata={"digest": "unless_default"})
    #: [redeploy] CMap+0x60 CMapMask modifier list (AddMaskModifier / RemoveMaskModifier): the RedeployTower drop
    #: areas (``data.mask`` modifier tuples, list order), consulted by every placement mask test of this field
    mask_mods: tuple[tuple, ...] = field(default=(), metadata={"digest": "unless_default"})

    def __setstate__(self, state: Any) -> None:
        """Unpickle / copy (a slotted object's state is ``(None, {slot: value})``); a state pickled before a field was
        added (e.g. [redeploy] ``mask_mods``: the bench snapshot cache) gets that field's default."""
        from dataclasses import MISSING, fields

        if isinstance(state, tuple) and len(state) == 2:
            vals = dict(state[0] or {})
            vals.update(state[1] or {})
        else:
            vals = dict(state)
        for f in fields(self):
            if f.name in vals:
                v = vals[f.name]
            elif f.default_factory is not MISSING:  # type: ignore[misc]
                v = f.default_factory()  # type: ignore[misc]
            else:
                v = f.default
            object.__setattr__(self, f.name, v)
