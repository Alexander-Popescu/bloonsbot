"""Every behaviour that is still UNKNOWN, as a named, documented knob.  [WS0]

Sources: ``docs/simulator/engine_semantics.md`` ("ES"; its UNKNOWN list and INFERRED items) and the research
open questions. Behaviours ES CONFIRMED are not knobs; they are implemented directly or live in ``constants.py``.

Rule: an engine module that reaches one of these behaviours reads the knob here and never guesses inline. If
the knob's value is ``None``, the behaviour has no usable fallback. In strict mode :func:`require` /
``StepContext.report_unknown`` then raise :class:`UnknownBehaviourError`. Otherwise the caller uses its
documented fallback and emits one ``UNKNOWN_FALLBACK`` event per knob per match.

When a measurement settles a knob, change its default, cite the evidence, and pin it with a conformance test.
Wave-2 agents may append knobs (tag ``# [WSn]``), never rename them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class UnknownBehaviourError(RuntimeError):
    """Raised in strict mode when the simulation reaches an unresolved UNKNOWN."""


@dataclass(frozen=True, slots=True)
class UnknownsConfig:
    """Explicit choices for unresolved behaviours. The defaults are the documented fallbacks."""

    #: Raise instead of falling back when an UNKNOWN without a usable value is reached.
    strict: bool = False

    # ---- network / two-client model (ES §1.3, §8.2, §9.3) ----
    #: One-way latency (s) between the clients. The opponent's commands (sends, Bloon Boost, round-complete
    #: messages) reach the receiving field this much later. The real value depends on the connection; the sim
    #: parameter defaults to 0. Applied at the next tick boundary after arrival.
    network_latency_s: float = 0.0
    #: Which player slot is the host (schedules rounds; its towers come first in ReSeedTowers). ES UNKNOWN 13:
    #: INFERRED slot 0.
    host_slot: int = 0
    #: How the opponent's field is observed. The real client shows a *mirror* that lags by the latency and drifts
    #: slightly (corrected by empty-region sync). "authoritative" = observe the true field (sim convention).
    observe_opponent_field: str = "authoritative"
    #: The sender checks queue-full against its mirror of the receiver's queue (ES §8.1). The sim approximates the
    #: mirror as the receiver's queue plus sends still in flight to it.
    sender_queue_check: str = "queue_plus_in_flight"

    # ---- RNG (ES §7) ----
    #: Seed of a tower placed mid-round: the game uses clock() (not reproducible) until the next round-start
    #: reseed. "stream" = draw it from rng stream "side<i>.clock_seed".
    new_tower_seed: str = "stream"
    #: Seed the host sends with each round (freeplay generation). Its origin (host CRoundFactory+0xa8 state) is
    #: not modelled; "stream" = rng stream "host.round_seed".
    round_seed_source: str = "stream"
    #: libc rand() jitter in RandomFire.FireSubTasks (+-5 when no path point is found in 100 tries); "stream".
    libc_rand_source: str = "stream"
    #: Seed passed to CreatePowerTowerInstance for a placed track power (Red Hot Spikes spread). ES UNKNOWN 11.
    #: None -> lenient: seed 0 path (one MINSTD step from state 1).
    track_power_seed: int | None = None

    # ---- bloons / paths (ES §3) ----
    #: Child spacing per parent type, px (half the compound-sprite width, capped at 20). ES UNKNOWN 1.
    #: None -> WS2 derives it from BloonSprites JSON if possible, else reports UNKNOWN and uses 0.
    child_spacing_px: dict[str, float] | None = None
    #: Path segment lengths are Euclidean (ES UNKNOWN 2, INFERRED yes).
    path_lengths_euclidean: bool = True
    #: Path link flag bit meaning "underground" (data has link flags 1 and 3). Hypothesis: bit value 2.
    link_flag_underground_bit: int = 2
    #: Natural spawn node when a map has no pattern modifier ("first_spawn_flagged"; maps/_index.md).
    natural_spawn_without_pattern: str = "first_spawn_flagged"
    #: How CanTargetUnderground interacts with the bloon flags +0x2f8/+0x2f9 (ES UNKNOWN 3).
    #: "weapon_flag_only" = underground bloons are targetable iff the weapon has CanTargetUnderground.
    can_target_underground: str = "weapon_flag_only"

    # ---- statuses / combat (ES §5) ----
    #: PercentageChance for statuses other than MoveToPath/TempestTornado (ES UNKNOWN 4). "ignore" = no roll.
    percentage_chance_other_statuses: str = "ignore"
    #: ReturnToSender / MoveToTouch movement and aircraft motion beyond ES §6.3 (ES UNKNOWN 5): None = unimplemented.
    return_to_sender_movement: str | None = None
    #: Does Tower Boost reach aircraft? ES §9.2 says the modifier is also added to each tower's +0x128 children
    #: (aircraft and sub-towers); ES UNKNOWN 6 keeps ModifyMovingTowers=false open. Default follows §9.2.
    boosts_affect_aircraft: bool = True
    #: Re-activating a power while its effect runs: timed modifiers are Stackable by default (ES §6.2), so a
    #: second Tower Boost adds a second modifier ("stack"). INFERRED.
    power_reactivation: str = "stack"
    #: Upgrading: a swapped-in weapon is a new CWeapon (idle = ready); in-place edits keep the timer (ES §6.1,
    #: INFERRED). "new_weapon_idle" | "keep_all".
    weapon_on_swap: str = "new_weapon_idle"
    #: SelectByType with several matching siblings at the shallowest depth: "all" or "first" (_schema_group_b §7).
    select_by_type_siblings: str = "all"
    #: Replace with a nested dict: "deep_merge" (group A) or "replace" (group B).
    nested_replace: str = "deep_merge"

    # ---- economy / farms (banana_farm.md, ES §6.4) ----
    #: Banana Farm placed between rounds: INFERRED it fires its shots at once, 1 s apart (ES UNKNOWN 7).
    farm_between_rounds: str = "fire_immediately"
    #: Sell value basis: trunc(SellPriceModifier x value); the composition of "value" is UNKNOWN.
    sell_value_basis: str = "total_spent"
    #: Bank IncomeChange (+30/+80) applied at every round end and cumulative (banana_farm.md OQ 1).
    bank_income_change_cumulative: bool = True
    #: Bank round order: "deposit_then_interest" (assumed in banana_farm.md).
    bank_interest_order: str = "deposit_then_interest"
    #: Non-faithful convenience: collect pickups automatically (off for faithful play).
    assist_auto_collect: bool = False

    # ---- sends / rounds ----
    #: Do CamoUnlockRound / RegenUnlockRound also get BloonUnlockRoundOffset (+2)? (bloon_sends.md OQ 2)
    camo_regrow_unlock_offset_applies: bool = False
    #: The fail-safe timer uses CRoundManager+0x3c = CRound::GetDuration() at round start (ES UNKNOWN 9, believed yes).
    failsafe_uses_spawn_window: bool = True

    # ---- powers (ES §9.4) ----
    #: Red Hot Spikes "LimitedAmount 3": None = no extra cap beyond Count (meaning UNKNOWN, ES UNKNOWN 11).
    track_power_limited_amount_cap: int | None = None
    #: Whether the PlacementRadius 8 footprint is used for track-power placement (ES UNKNOWN 11).
    track_power_uses_placement_radius: bool = True
    #: Track-power tower BaseCost (1) charged in cash? (powers.md OQ 6)
    track_power_charges_base_cost: bool = False

    # ---- match / lobby ----
    #: Player 0's map side in the sim; which .map side is local in the real game is UNKNOWN (placement.md §9).
    player0_side: str = "left"
    #: Order of actions from different players stamped for the same tick (sim convention: real input is applied
    #: between frames, outside the fixed-step loop).
    action_order_within_tick: str = "player_index"
    #: Extra random-roll ("lottery") tower allowed in the arena loadout (10_open_questions.md #4).
    extra_lottery_towers: int = 0

    #: Free-form additions while a knob is being designed; the adder must document each key.
    extra: dict[str, Any] = field(default_factory=dict)

    # ---- towers / weapons / projectiles (WS3; ES §4-§6) ----
    #: Grid scan order. ES §5.3 says cells are scanned "x-major"; read as x in the outer loop ("x_major").
    #: "y_major" = y outer. Only affects which of several overlapping bloons a low-pierce projectile hits.  # [WS3]
    grid_scan_order: str = "x_major"  # [WS3]
    #: Cells scanned around a projectile's *current* position for collision (ES §5.3: "the cells around the
    #: current position"; the neighbourhood size is UNKNOWN). 1 = the 3x3 block.  # [WS3]
    collision_cell_reach: int = 1  # [WS3]
    #: Collision radius of a projectile without a ``Radius`` field (Dart, Apprentice bolt, boomerang...). The
    #: engine default is UNKNOWN. None -> lenient fallback 0.0 (point projectile; the bloon radius alone decides).  # [WS3]
    projectile_default_radius: float | None = None  # [WS3]
    #: ``ForcePersists`` on a Projectile (Bomb, Fireball) is not explained by ES. "ignore_popping_power" = the
    #: projectile's pierce is NumPersists exactly (PoppingPower modifiers are not applied); "none" = no effect.  # [WS3]
    force_persists_meaning: str = "ignore_popping_power"  # [WS3]
    #: MotionCurve arc length: Bezier arc length is integrated with this many linear samples per curve (the
    #: engine's method is UNKNOWN).  # [WS3]
    motion_curve_samples: int = 64  # [WS3]
    #: MotionCurve scaling: curves whose control points all lie within [-1.5, 1.5] (Spike Factory) are scaled
    #: by the distance to the target point ("auto"); larger curves (boomerang) are in map units. "absolute" =
    #: never scale. INFERRED from the data shapes.  # [WS3]
    motion_curve_scale: str = "auto"  # [WS3]
    #: ChainTasks (Lightning Bolt, Energy Beacon) semantics, UNKNOWN (monkey_apprentice.md OQ). None -> fallback
    #: "nearest_unhit": the target, then up to NumJumps jumps to the nearest not-yet-hit bloon within
    #: CutOffDistance of the last one, at most NumPersists bloons. The visual-noise RNG draws are not modelled.  # [WS3]
    chain_tasks_model: str | None = None  # [WS3]
    #: DamageSpread (First Strike) semantics, UNKNOWN. None -> fallback "pool_in_scan_order": bloons within
    #: Range+HitAddon of the hit point, scan order, each takes min(pool, health) until the pool is spent.  # [WS3]
    damage_spread_model: str | None = None  # [WS3]
    #: RayIntersect (Ray of Doom) geometry, UNKNOWN. None -> fallback "segment_to_edge": the segment from the
    #: tower through the target to the field edge, tested against each bloon circle.  # [WS3]
    ray_intersect_model: str | None = None  # [WS3]
    #: RandomFire point generation details (GenerateRandomPoint): ES gives "an angle and a radius" from a
    #: Lehmer-16807 RNG seeded from the tower RNG. None -> fallback "angle_radius": seed = one tower-RNG step,
    #: angle = u1 * 2pi, radius = u2 * Range (FireFullRange) or u2 * (Range - MinimumRange) + MinimumRange;
    #: path/placement-only options retry up to 100 times. The WaitTimeRange delay draws u3 from the same RNG.  # [WS3]
    random_fire_model: str | None = None  # [WS3]
    #: Target movement ``SeekAngle``: the full cone width (a bloon qualifies within SeekAngle/2 of the heading)
    #: or the half-angle. UNKNOWN.  # [WS3]
    seek_angle_is_full_cone: bool = True  # [WS3]
    #: Centre of a collision-triggered AreaOfEffect: ES says sub-tasks are ``FireAt(bloon)``; "bloon" = the hit
    #: bloon's position (INFERRED), "projectile" = the projectile's position.  # [WS3]
    aoe_center_on_hit: str = "bloon"  # [WS3]


def require(cfg: UnknownsConfig, name: str, value: Any) -> Any:
    """Return ``value``. If it is ``None``: raise in strict mode, return None in lenient mode.

    Callers emit the ``UNKNOWN_FALLBACK`` event themselves (they own the event context).
    """
    if value is None and cfg.strict:
        raise UnknownBehaviourError(f"unresolved UNKNOWN reached: {name}")
    return value
