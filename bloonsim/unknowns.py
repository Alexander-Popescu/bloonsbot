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

    # ---- WS5 additions ----
    #: Precision of the send price product ``Cost * CamoCostMod * RegenCostMod`` (bloon_sends.md: "Costs are floats",
    #: e.g. camo BlueGroup1 = 92.4; float vs double arithmetic in CalculateSetCost not traced). "float64" | "float32".
    send_cost_arithmetic: str = "float64"  # [WS5]
    #: How "owns a Monkey Town" is detected for MonkeyTownIncomeMultiplier (bloon_sends.md rules table: Monkey
    #: Village path-1 tier-3; the binary's ownership test was not traced): (tower type, path index, min tier).
    monkey_town_upgrade: tuple[str, int, int] = ("MonkeyVillage", 0, 3)  # [WS5]
    #: Targeting options the UI offers when a tower defines no ``AvailableTargetModes`` (the key only appears on
    #: Sub upgrades, research/towers/_schema_group_a.md; the UI's default list is not in the data).
    default_target_modes: tuple[str, ...] = ("First", "Last", "Close", "Strong")  # [WS5]

    #: Free-form additions while a knob is being designed; the adder must document each key.
    extra: dict[str, Any] = field(default_factory=dict)

    # ---- [WS2] bloons / paths / rounds ----
    #: [WS2] Which stretch of a route counts as "on an underground link" (ES §3.2: "non-MOAB bloons on a link
    #: flagged underground"; the extent is not traced). "link_gap_and_node" = the gap before the entered node plus
    #: that node (every node entered through a Flags=3 link is a 2-point tunnel segment, research/maps/_index.md);
    #: alternatives "node_only", "link_gap_only".
    underground_span: str = "link_gap_and_node"
    #: [WS2] Does the regrow timer advance while the bloon is already at its spawned (maximum) type? ES §3.5 says
    #: the timer is carried over but not whether it runs at the top type. False = it only runs while the bloon is
    #: below its spawned type (WORK_BREAKDOWN WS2 "damaged to Green regrows after 181 ticks" assumes this).
    regrow_timer_runs_at_spawned_type: bool = False
    #: [WS2] "One layer up" when the regrow path is ambiguous (ES §3.5 only says "one layer toward the spawned
    #: type"). The candidates are the types whose ChildBloons contain the current type and from which the spawned
    #: type is reachable (e.g. a Pink under a spawned Zebra: Black or White). "lowest_flag" = the candidate with the
    #: lowest type flag; "highest_flag" the other way.
    regrow_parent_choice: str = "lowest_flag"
    #: [WS2] Is the Freeplay status (ES §3.6) copied to the children on pop? ES §3.3: surviving statuses are copied;
    #: CFreeplayStatusEffect's NumPersists was not read. True = it persists (every non-MOAB descendant of a freeplay
    #: bloon also pops into one child, Ceramic descendants get HP 38).
    freeplay_status_inherited: bool = True
    #: [WS2] Do *sent* bloons get the Freeplay status after TargetRound? ES §8.3 lists the Freeplay step inside
    #: CBloonWave::SpawnBloon (shared by natural and sent waves); ES §3.6 / research say "natural bloons".
    #: True follows the code path of ES §8.3.
    freeplay_status_on_sent: bool = True
    #: [WS2] How an RBEDamage overflow pool is spent across the children (ES §3.4 only says "spent across the
    #: children in order; if >= the children's RBE no children are created"). "child_rbe_in_order" = for each child
    #: in order, share = min(pool, child file RBE), pool -= share; share == RBE -> that child is not created;
    #: 0 < share < RBE -> the child is created and its health drops by share (marked popped at <= 0).
    rbe_damage_spend: str = "child_rbe_in_order"

    # ---- WS4: statuses, modifiers, collectables, bank, powers ----
    #: How a tower-RNG draw becomes the ``u`` of ``lerp(MoneyRange, u)`` (banana value, IncomeChange). ES §6.4 says
    #: ``u`` comes from the tower RNG; the scaling is not traced. "x_over_m" = state / (2^31 - 1); "x_over_2_31" =
    #: state * 4.656613e-10. Every 6.24 MoneyRange has min == max, so only the RNG step matters today.  [WS4]
    tower_rng_unit: str = "x_over_m"
    #: Initial heading of a collectable's Forward movement (ES §6.4 gives speed 250, decay 0.95, KeepOnScreen, but
    #: not the direction). "from_tower" = away from the owner tower (research: "drifts outward"); "none" = 0 rad.  [WS4]
    collectable_heading: str = "from_tower"
    #: Collectable expiry test after ``elapsed += dt`` (ES §6.4: "expires after 15 s"; comparator not traced).  [WS4]
    collectable_expiry_compare: str = ">="
    #: Bank deposits stop at MaxMoney (research/towers/banana_farm.md: the wiki says it "stops producing at the
    #: cap"); False = deposits beyond the cap are kept until the interest step.  [WS4]
    bank_deposits_capped: bool = True
    #: Rounding of the bank balance after interest: "none" (float64) | "trunc" (whole dollars). Not in ES.  [WS4]
    bank_interest_rounding: str = "none"
    #: TowerModifier ``ApplyToUserTower`` default when the key is absent. INFERRED False: every self-buff in the
    #: data (Range 0, strict d^2 < r^2) sets it true explicitly.  [WS4]
    apply_to_user_tower_default: bool = False
    #: CombineModifiers takes "the first aura that changes" a stat (ES §6.2). "key_present" = an aura whose Modifier
    #: lists the stat; "non_identity" = only pairs other than [1, 0].  [WS4]
    aura_changes_stat_rule: str = "key_present"
    #: StrongGlue on MOAB-class: speed scale x1.33 or x1.2 (ES §5.7 does not say which applies when). Per bloon
    #: type name; None -> report UNKNOWN and keep the data SpeedScale.  [WS4]
    strong_glue_moab_speed_mult: dict[str, float] | None = None
    #: Bloon Boost status on children (ES §9.3, UNKNOWN 14): "full_duration" = GetCopy resets the copy to the full
    #: original duration (copy semantics CONFIRMED, inheritance path INFERRED); "remaining" = keep the parent's
    #: remaining time.  [WS4]
    bloon_boost_child_copy: str = "full_duration"
    #: Track-power placement also runs DoesTowerOverlap against the player's towers (not traced, ES §9.4).  [WS4]
    track_power_checks_overlap: bool = False
    #: Diminishing returns on re-applied statuses (Ice: DiminishingReturnsDur/Mult/Max). ES §5.7 gives only
    #: ``duration * base^n``; how ``n`` is counted is not traced. None -> report UNKNOWN, apply the full duration;
    #: "ignore" -> apply the full duration silently.  [WS4]
    diminishing_returns: str | None = None

    # ---- upgrade resolution (data/upgrades.py; ES §6.1 says only "incremental"; the op semantics are research) ----
    #: [WS1] An upgrade ``Adjust`` naming a field the weapon/task/tower lacks. "insert" = treat it as 0 / empty and
    #: store the delta (group-B generator, research/towers/_schema_group_b.md §7; required for every Monkey Village
    #: upgrade, whose Modifier keys are absent from the base weapon); "noop" = skip it (group-A generator,
    #: _schema_group_a.md §4 "absent field ... no-op"). Not traced in CTowerFactory::ApplyUpgrade.
    adjust_absent_field: str = "insert"  # [WS1]
    #: [WS1] An ``Adjust`` carrying a string/bool/list on an existing field. "merge" = strings/bools overwrite,
    #: numeric pairs add element-wise, lists append new items (group-B generator); "ignore" = unchanged (group A).
    adjust_non_numeric: str = "merge"  # [WS1]
    #: [WS1] Counters ``RequiresMinUpgradeCounters`` is checked against under incremental application: "after"
    #: this purchase (upgrades.py docstring, INFERRED) or "before" it. See docs/simulator/upgrade_diff_report.md.
    rmuc_counters: str = "after"  # [WS1]
    #: [WS1] What a weapon-slot swap does to the effects of upgrades bought earlier (ES §6.1 says only
    #: "incremental at purchase" and "a swapped-in weapon is a new CWeapon", INFERRED). "none" = lost (the fresh
    #: weapon file replaces them; the WS0 model); "replay" = the earlier purchases' WeaponUpgrade entries are
    #: re-applied to the swapped slots; "rebuild" = every purchase rebuilds from the base tower with the owned
    #: upgrades in purchase order; "rebuild_file_order" = the research rebuild model (_schema_group_a.md §5) at
    #: every purchase (fits every wiki-checked number). The data is authored for carry-over
    #: (RingOfFire.weapon cooldown 1.3242857 = 0.2022857 + the path-1 cuts; Triple Darts centre pierce; bank 2/3 =
    #: 63): docs/simulator/upgrade_diff_report.md. Needs an lldb check (proposed ES dynamic check #29 extension).
    #: DEFAULT CHOSEN 2026-10-10 (user: "whatever is most likely the observed in-game behaviour"):
    #: "rebuild_file_order" is the only reading that reproduces every wiki-measured number; revisit after the
    #: ES dynamic check #29 extension.
    upgrade_swap_replay: str = "rebuild_file_order"  # [WS1]

    # ---- towers / weapons / projectiles (WS3; ES §4-§6) ----
    #: Grid scan order. ES §5.3 says cells are scanned "x-major"; read as x in the outer loop ("x_major").
    #: "y_major" = y outer. Only affects which of several overlapping bloons a low-pierce projectile hits.  # [WS3]
    #: [VERIFY] CONFIRMED "x_major": CBloonManager::HandleCollision(CProjectile*) 0x10010c845-0x10010c8de loops
    #: x (column) outside, y inside (cell = grid + x*0x100 + y*0x10), then the overflow list (+0x3088).
    grid_scan_order: str = "x_major"  # [WS3]
    #: Cells scanned around a projectile's *current* position for collision (ES §5.3: "the cells around the
    #: current position"; the neighbourhood size is UNKNOWN). 1 = the 3x3 block.  # [WS3]
    #: [VERIFY] Only used when a projectile has no radius: CONFIRMED (HandleCollision 0x10010c5c9-0x10010c77e) the
    #: game scans columns floor((x-r)/cw)-1 .. floor((x+r)/cw)+1 (rows likewise), clamped to the 24x16 grid.
    collision_cell_reach: int = 1  # [WS3]
    #: Collision radius of a projectile without a ``Radius`` field (Dart, Apprentice bolt, boomerang...).
    #: [VERIFY] CONFIRMED (ReadTask 0x1000b61d1-0x1000b6241, GetSpriteInfo 0x1008ea1f9, constant 5.0 @0x100b0e490):
    #: 0.5 x the InGame sprite height (trimmed frame px x 0.5 atlas scale) of the task's GraphicName, else 5.0;
    #: see bloonsim/data/sprite_sizes.py. None = that rule; a float overrides it for every such projectile.  # [WS3]
    projectile_default_radius: float | None = None  # [WS3]
    #: ``ForcePersists`` on a Projectile (Bomb, Fireball) is not explained by ES. "ignore_popping_power" = the
    #: projectile's pierce is NumPersists exactly (PoppingPower modifiers are not applied); "none" = no effect.  # [WS3]
    #: [VERIFY] CONFIRMED "ignore_popping_power": CProjectile::FireAt 0x10041a06c skips the PoppingPower modifier
    #: when ForcePersists is set.
    force_persists_meaning: str = "ignore_popping_power"  # [WS3]
    #: MotionCurve arc length: Bezier arc length is integrated with this many linear samples per curve (the
    #: engine's method is UNKNOWN).  # [WS3]
    #: [VERIFY] UNUSED now: CONFIRMED (CCubicBezier::UpdateCache @0x100705fae) the game samples 300 points
    #: t = i/300 and its "length" is the summed change of |point| (distance from the curve origin), not the arc
    #: length; see projectiles._move_curve.
    motion_curve_samples: int = 64  # [WS3]
    #: MotionCurve scaling: curves whose control points all lie within [-1.5, 1.5] (Spike Factory) are scaled
    #: by the distance to the target point ("auto"); larger curves (boomerang) are in map units. "absolute" =
    #: never scale. INFERRED from the data shapes.  # [WS3]
    #: [VERIFY] CONFIRMED "auto" = CMotionCurveMovement::OnWeaponFired @0x1003fcbdc: Scale(|fire direction|) unless
    #: ScaleCurvesByDirection is false (default true); the boomerang files set it false, the others leave it.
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
    #: [VERIFY] CONFIRMED False: CTargetMovement::FindTarget @0x100411f3c-0x100411f6c accepts a bloon when
    #: |GetAngleBetweenVectors(heading, bloon - pos)| (degrees, 0..180) <= SeekAngle: a half-angle.
    seek_angle_is_full_cone: bool = False  # [WS3]
    #: Centre of a collision-triggered AreaOfEffect: ES says sub-tasks are ``FireAt(bloon)``; "bloon" = the hit
    #: bloon's position (INFERRED), "projectile" = the projectile's position.  # [WS3]
    #: [VERIFY] CONFIRMED "projectile": CProjectile::OnCollision @0x10041a9e1-0x10041aa03 fires every collision
    #: sub-task with FireAt(projectile position, projectile direction, bloon), and CAreaOfEffectTask::FireAt
    #: @0x10039bab0 centres on that position (the bloon argument only becomes the children's target).
    aoe_center_on_hit: str = "projectile"  # [WS3]

    # ---- [WS4b] Bloonchipper, aircraft, sub-towers (ES §5.8) ----
    #: Capacity of a ``UseBloonStore`` weapon without ``BloonStoreCap`` (the base Bloonchipper weapons; the cap is
    #: the CBloonStore constructor default, not read; research/towers/bloonchipper.md OQ 1). ``CBloonStore::CanFire``
    #: counts Ceramic 3, other non-MOAB 1, and refuses while a MOAB-class bloon is stored (ES §5.8). The upgrades set
    #: 12 (Faster Shred) and 36 (Triple Barrel); 6 is a guess (half of the first upgrade).  # [WS4b]
    bloon_store_default_cap: int = 6  # [WS4b]
    #: Flag +0x74 of the MultiLayerDamage effect the shred adds with ShredsMultipleLayers
    #: (``CMultiLayerDamageEffect(false, 0, true)``; which constructor argument lands in +0x74 was not traced). True =
    #: no children when the overflow exceeds their RBE (ES §3.4).  # [WS4b]
    shred_multilayer_flag74: bool = False  # [WS4b]
    #: Tower rotation used by MoveOnCurve (the spit-out curve starts 30 units behind the chipper). The engine reads
    #: CBaseTower+0xbc, set by ``CWeapon::RotateToFaceTarget`` only while the store can fire; the sim does not model
    #: that field. "weapon_aim" = the first weapon slot's last aim direction (WS3 ``WeaponState.aim_angle``).  # [WS4b]
    move_on_curve_tower_rotation: str = "weapon_aim"  # [WS4b]
    #: A shredding bloon whose chipper was sold: CShredBloon::HandleEvent(CTowerRemovedEvent) expires it at once,
    #: and Remove() then reads the (deleted) tower. "stay_in_place" = no spit-out curve: the bloon stays where it is
    #: for the 0.8 s MoveOnCurve and then resumes from its path distance.  # [WS4b]
    chipper_release_without_tower: str = "stay_in_place"  # [WS4b]
    #: ``CReturnToSenderMovement`` target-reached radius (+0x78) and origin radius (+0x74, used when flag +0x71 is
    #: set). The data has no key for them (only Speed/ReturnSpeed/StartOnTarget/TargetShouldFaceWeapon), so the
    #: defaults are 0 / "dot test" (the projectile passed the point).  # [WS4b]
    return_to_sender_target_radius: float = 0.0  # [WS4b]
    #: Aircraft created by ``LaunchAircraft`` (Aircraft Carrier, Phoenix, Supply Drop) and by ``AircraftList`` (Ace,
    #: Heli): their flight (curves, Heli pursuit, carrier path) is not in ES. "stay" = they sit where they were created
    #: and fire with the global range; ``return_to_sender_movement`` stays reported for them.  # [WS4b]
    aircraft_motion: str = "stay"  # [WS4b]
    #: Does a ReturnToSender projectile (the chipper grab, no ``RemoveOnRoundEnd`` key) survive the round end? WS3
    #: removes projectiles at round end by default (INFERRED). A round can end while a *sent* bloon is being carried
    #: (sends do not count for completion), and a removed grab would leave that bloon locked (+0x2f8) forever and
    #: the chipper's store full (CBloonStore only drops a bloon on pop/escape/left-store), i.e. a dead chipper.
    #: CProjectile::HandleEvent(CRoundEndedEvent) was not traced. True = the grab finishes (most likely).  # [WS4b]
    return_to_sender_survives_round_end: bool = True  # [WS4b]


def require(cfg: UnknownsConfig, name: str, value: Any) -> Any:
    """Return ``value``. If it is ``None``: raise in strict mode, return None in lenient mode.

    Callers emit the ``UNKNOWN_FALLBACK`` event themselves (they own the event context).
    """
    if value is None and cfg.strict:
        raise UnknownBehaviourError(f"unresolved UNKNOWN reached: {name}")
    return value
