"""Projectiles as live tasks: collide first, then move (ES §5.1-5.4, CONFIRMED unless noted).  [WS3]

Per tick (``CProjectile::Process``, run from the TASKS phase):
1. Drop the target if it is popped.
2. **Collide** at the current position, plus the swept segment back to ``prev`` (``CBloonManager::HandleCollision``).
3. ``prev = pos``. 4. Move (movement type). 5. Spin (cosmetic).
6. ``elapsed += dt``; ``elapsed > Mod.ProjectileLifetime(LimitedDuration)`` -> terminate (strict ``>``).
A new projectile's ``prev`` is its spawn point, so its first test (next tick) is a zero-length sweep there.

Collision:
* Broad phase: 24x16 grid, cells x-major, distance-sorted lists, MOAB overflow list last. The scan stops when
  the projectile is dead or out of pierce.
* Rejections: CollisionType None; popped/inactive/underground bloons; camo without ``CanHitCamo``;
  ``CollidesOnlyWithTarget`` with a different target; a matching ignore-status mask.
* The test: ``d^2 <= (rProj + rBloon)^2``, else segment-vs-circle with the bloon radius only (HitAddon unused).
* Once: a non-MOAB bloon keeps the projectile id in its 20-entry ring; for MOAB-class bloons the projectile keeps
  them in its own hit list; ancestors are checked too. Continual: no memory, so a bloon is hit every tick.
  Every clone (e.g. each MultiFire dart) gets a fresh id.
* On a hit: return if pierce == 0, or if ``OnlyCollidePastCutOff`` and the projectile has not landed. Run the
  collision sub-tasks immediately (damage now, pop next tick). Then ``pierce -= 1`` (unless -1), **even if the
  hit did nothing**. If the bloon is Lead or frozen and immune to a non-Juggernaut damage type: ``pierce = 0``.
  pierce <= 0 -> terminate if ``TerminateOnZeroPersists`` (default true).
* Pierce at fire time: ``trunc(p*a + b)`` per modifier, then ``max(p, 1)``.
* Movement: Forward (``SpeedDecay`` once per tick; KeepOnScreen reflects), Target (homing; TurnSpeed*dt
  degrees), GoToTarget (nearest next bloon within ``NextTargetRange``, strict <), MotionCurve (each loop gets a
  new id), RotateAroundTower. ReturnToSender/MoveToTouch: ``UnknownsConfig.return_to_sender_movement``.
* Spread: ``angle += r*Spread/2^31 - Spread/2``, with ``r`` from the firing tower's RNG.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.data.towers import TaskSpec
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.state import SideState


@dataclass(slots=True)
class ProjectileState:
    id: int  # projectile id (fresh per clone / per motion-curve loop)
    owner_tower: int  # tower id (0 for untied power projectiles)
    owner_player: int
    task_ref: tuple[Any, ...]  # (resolved tower key or power, weapon slot, task index path) -> TaskSpec
    x: float  # float32
    y: float
    prev_x: float
    prev_y: float
    heading: float  # radians
    speed: float
    kind: str = "projectile"
    alive: bool = True
    travelled: float = 0.0
    elapsed: float = 0.0
    pierce_left: int = 1  # -1 = infinite
    landed: bool = False  # OnlyCollidePastCutOff
    target_bloon: int | None = None
    can_hit_camo: bool = False
    hit_moabs: list[int] = field(default_factory=list)  # MOAB-class bloons hit (Once)
    modifier_snapshot: tuple[Any, ...] = ()  # the tower's modifier stack at fire time
    private: dict[str, Any] = field(default_factory=dict)  # movement-specific state (curve t, bounce count ...)


def spawn_projectile(side: "SideState", gd: "GameData", ctx: "StepContext", task: "TaskSpec",
                     **kw: Any) -> ProjectileState:
    """Create a projectile from a ``Projectile``/``Harpoon`` task; it goes to ``side.pending_tasks``."""
    raise NotImplementedError("WS3")


def process_projectile(side: "SideState", gd: "GameData", ctx: "StepContext", p: ProjectileState) -> None:
    """Live-task processor for kind "projectile" (registered in engine.tasks)."""
    raise NotImplementedError("WS3")
