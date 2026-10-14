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
    #: PercentageChance for statuses other than MoveToPath/TempestTornado (ES UNKNOWN 4). CONFIRMED "ignore":
    #: +0x214 is read only in the 0x10 / 0x20 branches of CApplyStatusEffectTask::Apply @0x100395b16 (ES §5.9).
    percentage_chance_other_statuses: str = "ignore"
    #: ReturnToSender / MoveToTouch movement and aircraft motion beyond ES §6.3 (ES UNKNOWN 5): None = unimplemented.
    return_to_sender_movement: str | None = None
    #: Does Tower Boost reach aircraft? ES §9.2 says the modifier is also added to each tower's +0x128 children
    #: (aircraft and sub-towers); ES UNKNOWN 6 keeps ModifyMovingTowers=false open. Default follows §9.2.
    boosts_affect_aircraft: bool = True
    #: Re-activating a power while its effect runs: timed modifiers are Stackable by default (ES §6.2), so a
    #: second Tower Boost adds a second modifier ("stack"). INFERRED.
    power_reactivation: str = "stack"
    #: Upgrading: a swapped-in weapon is a new CWeapon (idle = ready); in-place edits keep the timer.
    #: "new_weapon_idle" | "keep_all".
    #: [RE-UPG] CONFIRMED "new_weapon_idle": CTowerFactory::AddWeapon @0x10009fd0e builds a fresh CWeapon
    #: (CBaseFactory::Construct, call @0x10009fdff), resets the slot's active byte (@0x10009fe7c) and SetWeapon;
    #: weapons not named in "Weapons" are edited in place (CWeaponFactory::ApplyUpgrade @0x1000bb2bc).
    weapon_on_swap: str = "new_weapon_idle"
    #: SelectByType: "dfs_first" = the first task of that Type in depth-first pre-order; legacy readings "all" /
    #: "first" = every / the first match at the shallowest depth (_schema_group_b §7).
    #: [RE-UPG] CONFIRMED "dfs_first": ApplyTaskUpgrades @0x1000b04b0 -> SNode::GetFirstChildByTaskType @0x1000c17b0.
    select_by_type_siblings: str = "dfs_first"
    #: Replace with a nested dict: "deep_merge" (group A) or "replace" (group B).
    #: [RE-UPG] CONFIRMED "deep_merge" for Movement (ReadTask @0x1000b0c72: the op's Movement is the primary map,
    #: per-key overwrite on the existing movement; a different Movement Type builds a fresh movement,
    #: ReadMovement @0x1000b9d86). TowerModifier Modifier is replaced whole (reset @0x100398911).
    nested_replace: str = "deep_merge"

    # ---- economy / farms (banana_farm.md, ES §6.4) ----
    #: Banana Farm placed between rounds: INFERRED it fires its shots at once, 1 s apart (ES UNKNOWN 7).
    farm_between_rounds: str = "fire_immediately"
    #: Sell value basis: trunc(SellPriceModifier x value).
    #: [RE-UPG] CONFIRMED "total_spent": CGameRules::CalculateTowerSellPrice @0x10029d020 reads tower +0x1b4
    #: (f32(uint) x f32 SellPriceModifier), = the charged buy price (tower_placement::buy_tower @0x10053d836) plus
    #: every charged upgrade price (CTowerManager::UpgradeTower adds CalculateUpgradePrice).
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
    #: Targeting options of a tower whose upgrades added no target modes and whose base TargetingMode is one of
    #: First/Last/Close/Strong (or absent). Any other base mode offers only itself.
    #: [RE-UPG] CONFIRMED: CTowerFactory::Create (0x10009cfaf-0x10009d0ef) fills STowerInfo +0x1b0 with
    #: First, Last, Close, Strong when TargetingMode is in that set (bitmask 0x116), else [TargetingMode];
    #: CTowerUpgradeScreen_Tablet::ChangeTargetMode @0x1006cc2b2 uses tower +0x248 (upgrade-added) if non-empty.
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
    #: [WS9] SETTLED "x_over_2_31": cvtsi2ss(state) * 4.656612873077393e-10f at every tower-RNG use
    #: (CCollectableTask::FireAt 0x1003b6331, CIncomeChangeTask::FireAt 0x10062e3a3, CLaunchAircraftTask 0x1003e5130).
    tower_rng_unit: str = "x_over_2_31"
    #: Initial heading of a collectable's Forward movement (ES §6.4 gives speed 250, decay 0.95, KeepOnScreen, but
    #: not the direction). "from_tower" = away from the owner tower (research: "drifts outward"); "none" = 0 rad.  [WS4]
    collectable_heading: str = "from_tower"
    #: Collectable expiry test after ``elapsed += dt`` (ES §6.4: "expires after 15 s"; comparator not traced).  [WS4]
    #: [WS9] SETTLED ">=": CCollectableTask::Process 0x1003b6823-0x1003b683b (``elapsed += dt; elapsed >= Duration``,
    #: only when Duration > 0; ctor default Duration -1 = never, 0x1003b5859).
    collectable_expiry_compare: str = ">="
    #: Bank deposits stop at MaxMoney (research/towers/banana_farm.md: the wiki says it "stops producing at the
    #: cap"); False = deposits beyond the cap are kept until the interest step.  [WS4]
    #: [WS9] SETTLED True: CWeapon::AddFunds @0x10036e1d8 (balance +0x174 += n; > MaxMoney +0x16c -> MaxMoney).
    bank_deposits_capped: bool = True
    #: Rounding of the bank balance after interest: "none" (float64) | "trunc" (whole dollars). Not in ES.  [WS4]
    bank_interest_rounding: str = "none"
    #: TowerModifier ``ApplyToUserTower`` default when the key is absent.  [WS4]
    #: [RE-UPG] CONFIRMED False: CApplyTowerModifierTask ctor @0x100397ec6 (movw $0x100, +0x248 @0x100397f9f:
    #: ApplyToUserTower=false, ModifyNewlySpawnedTowers=true).
    apply_to_user_tower_default: bool = False
    #: CombineModifiers takes "the first aura that changes" a stat (ES §6.2). "non_identity" = an aura whose
    #: |f(100) - 100| > 0.01 for that stat (f = the modifier's own calc); "key_present" = whose Modifier lists it.
    #: [RE-UPG] CONFIRMED "non_identity": CTowerManager::CombineModifiers @0x10016d59c compares |f(100) - 100|
    #: against 0.01 per stat (A first, then B, else the default); flag stats: the first modifier with the flag set.
    aura_changes_stat_rule: str = "non_identity"
    #: StrongGlue on MOAB-class: speed scale multiplier. CONFIRMED per status (CApplyStatusEffectTask::Apply):
    #: StrongGlueTop x1.33 (0x10039672c, @0x100b1e2a4), StrongGlueBottom x1.2 (0x10039623f, @0x100b0dfc0), for MOAB,
    #: BFB and ZOMG. None = that confirmed rule; a {bloon type: mult} dict overrides it (tests only).  [WS4]
    strong_glue_moab_speed_mult: dict[str, float] | None = None
    #: Bloon Boost status on children (ES §9.3, UNKNOWN 14): "full_duration" = GetCopy resets the copy to the full
    #: original duration (copy semantics CONFIRMED, inheritance path INFERRED); "remaining" = keep the parent's
    #: remaining time.  [WS4]
    bloon_boost_child_copy: str = "full_duration"
    #: Track-power placement also runs DoesTowerOverlap against the player's towers (not traced, ES §9.4).  [WS4]
    track_power_checks_overlap: bool = False
    #: Diminishing returns on re-applied statuses (Ice: DiminishingReturnsDur/Mult/Max). CONFIRMED
    #: (CApplyStatusEffectTask::Apply 0x1003967b2-0x10039697e, CDiminishingReturnsStatusEffect 0x100677e0e-0x1006781b6;
    #: ES §5.9): n = applications within Dur of the last one, refused at n >= Max, duration x Mult^n, an existing
    #: effect with more time left wins. None / "confirmed" = that rule.  [WS4]
    diminishing_returns: str | None = None

    # ---- upgrade resolution (data/upgrades.py; ES §6.1 says only "incremental"; the op semantics are research) ----
    #: [WS1] An upgrade ``Adjust`` naming a field the weapon/task/tower lacks. "insert" = treat it as 0 / empty and
    #: store the delta; "noop" = skip it (group-A generator, _schema_group_a.md §4).
    #: [RE-UPG] CONFIRMED "insert": the binary re-reads the existing C++ object with the op as the adjust map
    #: (JSON_PropertyReader: value = current + adjust, ReadFromObject<double> @0x10008b75c), so an absent field adds
    #: onto the constructor default (taken as 0); a TowerModifier Modifier stat absent from the map is inserted
    #: (Adjust<map> @0x1008068b6). The C++ ctor defaults of the few absent task fields were not all read.
    adjust_absent_field: str = "insert"  # [WS1]
    #: [WS1] An ``Adjust`` carrying a string/bool/list. "binary" = bools OR, strings append, arrays append (all
    #: items), TowerModifier Modifier pairs overwrite, Movement Type is a type check; "merge" = strings/bools
    #: overwrite, numeric pairs add, lists append new items (group-B generator); "ignore" = unchanged (group A).
    #: [RE-UPG] CONFIRMED "binary": Read<bool> @0x100081cdc ORs, Read<string> @0x100085588 appends, Adjust<JV>
    #: @0x100806988 (jump table @0x100806c70), TasksToProcessOnCollision append @0x1000b67e3, ReadTowerModifier
    #: @0x1000a064a sets each pair, ReadMovement @0x1000b9d86 keeps the movement when Type matches.
    adjust_non_numeric: str = "binary"  # [WS1]
    #: [WS1] Counters ``RequiresMinUpgradeCounters`` is checked against: "before" this purchase or "after" it.
    #: [RE-UPG] CONFIRMED "before" for TowerUpgrade / WeaponUpgrade checks: CTowerManager::UpgradeTower calls
    #: ApplyUpgrade @0x10016e7ae before IncrementUpgradeLevel @0x10016e7c4. TaskUpgrade-op checks (swap_replay
    #: "binary") use the weapon's own TaskUpgrade counters (CWeapon +0xe0/+0xe4, compare @0x1000b067a).
    rmuc_counters: str = "before"  # [WS1]
    #: [WS1] How upgrades are applied (data/upgrades.py). "binary" = the 6.24 engine: incremental at purchase;
    #: a slot swap loads a fresh weapon and replays the WeaponUpgrade(s) of every owned upgrade (path 0 tiers,
    #: then path 1; counters before the purchase) on that slot; only whitelisted weapon fields are read; task
    #: trees are rebuilt from the weapon's TaskUpgrade counters in file order. Legacy readings: "none" (no
    #: replay), "replay" (purchase-order replay), "rebuild" / "rebuild_file_order" (research rebuild model).
    #: [RE-UPG] CONFIRMED "binary": CTowerFactory::ApplyUpgrade @0x1000a270a, ApplyTowerUpgrade @0x1000a2f08 (replay
    #: loop 0x1000a32cc-0x1000a364d), ApplyWeaponUpgrade @0x1000a50ce, CWeaponFactory::ApplyUpgrade @0x1000bb2bc,
    #: ConstructSubTasks @0x1000afd52, BuildUpgradedTowers @0x1000a246e. See docs/simulator/upgrade_diff_report.md.
    upgrade_swap_replay: str = "binary"  # [WS1]

    # ---- towers / weapons / projectiles (WS3; ES §4-§6) ----
    #: Grid scan order. CONFIRMED "x_major" ([VERIFY] + [WS9]): ``CBloonManager::HandleCollision(CProjectile*)``
    #: 0x10010c845-0x10010c8de loops x (column) outside, y inside (cell = grid + x*0x100 + y*0x10), then the overflow
    #: list (+0x3088); ``GetBloonsInRange`` @0x100108af6 likewise (ES §5.3). "y_major" = y outer (experiments).  # [WS3]
    grid_scan_order: str = "x_major"  # [WS3]
    #: Extra cells scanned on each side of the projectile's circle. CONFIRMED 1 (HandleCollision 0x10010c5c9-
    #: 0x10010c77e: columns clamp(floorf((x - r)/cw) + (-1.0 @0x100b0da80)) .. floor((x + r)/cw) + 1, rows likewise,
    #: clamped to the 24x16 grid). The engine hard-codes the binary's 1 when the projectile radius is known; this
    #: knob is only read by radius-less callers (ES §5.3).  # [WS3]
    collision_cell_reach: int = 1  # [WS3]
    #: Collision radius of a projectile without a ``Radius`` field (Dart, Apprentice bolt, boomerang...).
    #: [VERIFY][merge] CONFIRMED (CWeaponFactory::ReadTask 0x1000b61d1-0x1000b6241; constants 0.5 @0x100b0daa8,
    #: 5.0 @0x100b0e490): 0.5 * SSpriteInfo+0x2c of the task's GraphicName in the weapon file that created it, else
    #: 5.0. +0x2c = |ah * atlas scale| with ah the **untrimmed** frame height: GetSpriteInfo first stores the trimmed
    #: |h * scale| (@0x1008ea216, where the VERIFY pass stopped) but its single exit path overwrites +0x28/+0x2c with
    #: |(aw, ah) * scale| (@0x1008eae87; aw/ah default to w/h in CreateSpriteInfoFromElement @0x10091c08b), as WS9
    #: read it. Only bomb_tower_bomb_01 differs (ah 51 vs h 41 px). See bloonsim/data/sprite_sizes.py (ES §5.3a).
    #: None = that rule; a float overrides it for every Radius-less projectile (tests only).  # [WS3]
    projectile_default_radius: float | None = None  # [WS3]
    #: ``ForcePersists`` on a Projectile (Bomb, Fireball). CONFIRMED "ignore_popping_power" ([VERIFY] + [WS9]:
    #: ``CProjectile::FireAt`` @0x10041a06c skips CalculatePoppingPower when +0x2f0 is set: pierce = NumPersists
    #: verbatim, no PoppingPower modifier and no max(p, 1)); "none" = no effect.  # [WS3]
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
    #: ChainTasks: CONFIRMED (``CChainWeaponTask`` @0x1003a1632 / Path @0x1003a124a / Attack @0x1003a0dcc / Process
    #: @0x1003a17e0, ES §5.6c). None or "binary" = that rule (including the 4 ProduceNoise MINSTD draws); any other
    #: value is reported UNIMPLEMENTED.  # [WS3]
    chain_tasks_model: str | None = None  # [WS3]
    #: DamageSpread: CONFIRMED (``CDamageSpreadTask::FireAt`` @0x1006eb370 / ``ApplyDamageWave`` @0x1006eb594,
    #: ES §5.6b). None or "binary" = that rule.  # [WS3]
    damage_spread_model: str | None = None  # [WS3]
    #: RayIntersect: geometry CONFIRMED (TargetRange-long segment from the fire point, GetBloonsInRange, no camo
    #: filter, underground skipped, every hit); the bloon circle radius (sprite bounds height x scale - 20 MOAB-class /
    #: - 3) is OPEN (dynamic check: lldb at 0x10042e3b7, print the radius per bloon type). None -> reported UNKNOWN,
    #: runs "binary_geometry" with the file Radius; "segment_to_edge" = the old WS3 fallback.  # [WS3]
    ray_intersect_model: str | None = None  # [WS3]
    #: RandomFire: CONFIRMED (``CRandomFireTask`` FireAt @0x10041bfe8 / GenerateRandomPoint @0x10041beca /
    #: FireSubTasks @0x10041c10a / Process @0x10041c562, ES §5.6d). None or "binary" = that rule.  # [WS3]
    random_fire_model: str | None = None  # [WS3]
    #: Target movement ``SeekAngle``. CONFIRMED False = the half-angle ([VERIFY] + [WS9]: CTargetMovement::FindTarget
    #: @0x100411f3c-0x100411f6c accepts a bloon when |GetAngleBetweenVectors(heading, bloon - pos)| = acos(clamp(dot
    #: of the unit vectors)) * 180/pi (0..180) <= SeekAngle; ES §5.6).  # [WS3]
    seek_angle_is_full_cone: bool = False  # [WS3]
    #: Centre of a collision-triggered sub-task. CONFIRMED "projectile" ([VERIFY] + [WS9]: CProjectile::OnCollision
    #: @0x10041a9e1-0x10041aa03 fires every collision sub-task with FireAt(bloon, projectile GetXY, direction), and
    #: CAreaOfEffectTask::FireAt @0x10039bab0 centres on that position; the bloon only becomes the children's
    #: target; ES §5.4). "bloon" = the hit bloon's position.  # [WS3]
    aoe_center_on_hit: str = "projectile"  # [WS3]

    # ---- [WS4b] Bloonchipper, aircraft, sub-towers (ES §5.8) ----
    #: Capacity of a ``UseBloonStore`` weapon without ``BloonStoreCap`` (the base Bloonchipper weapons).
    #: CONFIRMED 10: the CBloonStore constructor sets +0x1f8 = 10 (@0x100355791); only CWeaponFactory::ApplyUpgrade
    #: (@0x1000bbc7f) reads ``BloonStoreCap``. ``CBloonStore::CanFire`` counts Ceramic 3, other non-MOAB 1, refuses
    #: while a MOAB-class bloon is stored (ES §5.8).  # [WS4b]
    bloon_store_default_cap: int = 10  # [WS4b]
    #: Flag +0x74 of the MultiLayerDamage effect the shred adds with ShredsMultipleLayers
    #: (``CMultiLayerDamageEffect(false, 0, true)``). CONFIRMED False: the constructor @0x1006eb8bc stores its first
    #: argument (Kill) in +0x74 and the third (RemoveOnPop) in +0x75 (ES §5.9).  # [WS4b]
    shred_multilayer_flag74: bool = False  # [WS4b]
    #: Tower rotation used by MoveOnCurve (the spit-out curve starts 30 units behind the chipper): CBaseTower+0xbc.
    #: CONFIRMED "face_target": written by ``CWeapon::RotateToFaceTarget`` @0x10036cee6 (direction to the live target
    #: in degrees + 90) at BeginFiring and on every wind-up tick while tower+0x261 (= ``CBloonStore::CanFire``, set
    #: each tick by CBloonStore::Process @0x100355e1d) is set and the mode is not ManualActive; kept in
    #: ``TowerState.flags["rotation_deg"]``. "weapon_aim" = the old approximation (first slot's last aim).  # [WS4b]
    move_on_curve_tower_rotation: str = "face_target"  # [WS4b]
    #: A shredding bloon whose chipper was sold. CONFIRMED "curve_from_sold_tower": the shred expires
    #: (HandleEvent(CTowerRemovedEvent) @0x1001be4e8) but keeps its reference, which keeps the tower object alive
    #: (@0x1001f33dc, freed only when unreferenced @0x10016d408); Remove @0x1001be532 then adds the normal MoveOnCurve
    #: from the sold tower's last position, rotation and RNG. "stay_in_place" = the old approximation.  # [WS4b]
    chipper_release_without_tower: str = "curve_from_sold_tower"  # [WS4b]
    #: ``CReturnToSenderMovement`` target-reached radius (+0x78). CONFIRMED 10.0: set by the constructor
    #: (@0x100403550); the data has no key for it.  # [WS4b]
    return_to_sender_target_radius: float = 10.0  # [WS4b]
    #: Aircraft created by ``LaunchAircraft`` (Aircraft Carrier, Phoenix, Supply Drop) and by ``AircraftList`` (Ace,
    #: Heli): their flight (curves, Heli pursuit, carrier path) is not in ES. "stay" = they sit where they were created
    #: and fire with the global range; ``return_to_sender_movement`` stays reported for them.  # [WS4b]
    aircraft_motion: str = "stay"  # [WS4b]
    #: Does a ReturnToSender projectile (the chipper grab, no ``RemoveOnRoundEnd`` key) survive the round end?
    #: [merge] SETTLED, UNUSED: every CProjectile constructor stores the word 1 at +0x298, so RemoveOnRoundEnd
    #: (+0x299) = false (@0x1004191b1 / @0x100419433 / @0x1004196dd), and ReadTask only overwrites it when the key
    #: exists (ReadIfExists @0x1000b6294). A projectile without the key never listens for CRoundEndedEvent
    #: (FireAt @0x10041a0bd), so the grab finishes (ES §5.1a).  # [WS4b]
    return_to_sender_survives_round_end: bool = True  # [WS4b]

    # ---- [WS9] binary-only task handlers (ES §5.6g, §6.1b-§6.1e) ----
    #: ``CTrapBloonTask::FireAt`` @0x10037e742 also clears bloon +0x2fd before the kill; what reads it is not traced.
    #: "ignore" = no effect. lldb: break at 0x10037e78a, ``watchpoint set expression -w read -- $rdi+0x2fd`` and list the
    #: readers during the following PopBloon.
    trap_bloon_flag_2fd: str = "ignore"
    #: Overclock: the tap enters cooldown at once (0x1004a1d83) but ``COverclockTowerTask::Process`` fires the
    #: modifiers in the task's next Process (0x10038cd06). "action" = applied in the action's tick. lldb: log the tick
    #: at 0x1004a1d83 and at 0x10038cd06.
    overclock_apply_tick: str = "action"
    #: Cobra Attrition: the attacker's client only makes the lives box; the victim loses lives when *its mirror* of
    #: the Cobra fires (own timer, offset by the build/upgrade latency). "network" = the loss arrives one
    #: network_latency_s after the attacker's fire; "immediate" = at fire time. lldb: tick at 0x1006978f0 on the
    #: attacker's client vs 0x100697b0c (ApplyPlayerDamage call) on the victim's client.
    player_damage_victim_timing: str = "network"
    #: Value of ``CBloonManager+0x3150`` used by ``ApplyBloonAdjustments`` (written at StartRound, round end, host
    #: round start and round complete). "current" = ``RoundState.round_seed`` at spawn time. lldb: ``x/wx
    #: $rdi+0x3150`` at 0x10010d2ea and compare with the round seed sent in SHostStartingARound.
    bloon_adjustment_seed: str = "current"
    #: Temple sacrifice: ``CSacrificeTask::Process`` @0x100484bca calls EnableWeapons when the spawn animation's
    #: ``PlayTill(length - 0.005)`` ends (CAnimationSystem::Process state 4 @0x100721e76: ``time += dt * 1.0`` until
    #: ``time >= till``). "animation" = length 1.5 s (SuperMonkeyTempleSpawn.json StageLength; that CAnimationSystem+0x0
    #: holds StageLength is INFERRED), advanced by the fixed dt each TASKS pass; "immediate" = at FireAt. lldb: ticks
    #: between 0x100484556 (FireAt) and 0x10048499c (EnableWeapons).
    sacrifice_enable_delay: str = "animation"
    #: Temple sacrifice candidates: ``CTowerManager::GetTowersInRange`` @0x10016e580 walks the manager's list with
    #: an empty filter (ctor @0x10016c5f0). Whether aircraft and power towers are in that list is not settled.
    #: Default: kinds "tower" and "subtower". lldb: at 0x10048464c dump the vector at $rbp-0x60 with a Heli in range.
    sacrifice_candidate_kinds: tuple[str, ...] = ("tower", "subtower")


def require(cfg: UnknownsConfig, name: str, value: Any) -> Any:
    """Return ``value``. If it is ``None``: raise in strict mode, return None in lenient mode.

    Callers emit the ``UNKNOWN_FALLBACK`` event themselves (they own the event context).
    """
    if value is None and cfg.strict:
        raise UnknownBehaviourError(f"unresolved UNKNOWN reached: {name}")
    return value
