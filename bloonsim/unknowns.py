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
    #: [RE-ECO] CONFIRMED (not reproducible): CGame::HandleEvent(CTowerSpawnedEvent) 0x1002184b9-0x1002184e6 sets
    #: tower+0x330 = clock() mod (2^31-1), 0 -> 1 (libc ``_clock`` stub @0x1009bbc66; CPU time of the process). A tower
    #: added with +0x33c set (power towers, CTowerManager::Add @0x10016cafa) gets no CTowerSpawnedEvent. Only an lldb
    #: read can give real values; "stream" stays the sim stand-in.
    new_tower_seed: str = "stream"
    #: Seed the host sends with each round (freeplay generation). Its origin (host CRoundFactory+0xa8 state) is
    #: not modelled; "stream" = rng stream "host.round_seed".
    round_seed_source: str = "stream"
    #: libc rand() jitter in RandomFire.FireSubTasks (+-5 when no path point is found in 100 tries); "stream".
    #: [RE-ECO] CONFIRMED (not reproducible): libc ``rand()`` (stub @0x1009bc12e), seeded once per process with
    #: ``srand(time(NULL))`` (CApp::PreRenderInit 0x1007487a1-0x1007487aa, CBloonsTD5Game::LoadContent
    #: 0x10001d3c7-0x10001d3d0) and shared with every cosmetic rand() caller (particles, pops, SFX), so its state at a
    #: RandomFire fallback depends on wall-clock time and everything drawn before. "stream" stays the sim stand-in.
    libc_rand_source: str = "stream"
    #: Seed passed to CreatePowerTowerInstance for a placed track power (Red Hot Spikes spread). ES UNKNOWN 11.
    #: [RE-ECO] CONFIRMED 0: CPowerButton::HandleEvent(CTowerPlacementDone) passes r8d = 0 to FirePowerTasks
    #: (0x1004664a5), as does CPowerButton::FirePower (0x1004658a3). Red Hot Spikes (tower type 1<<37, PlacementMode
    #: Tower = 2) takes FirePowerTasks' tower-factory path (0x10012b77f): CTowerFactory::Instantiate leaves +0x330 = 1
    #: (CBaseTower ctor @0x1002b12a3) and, the seed being 0, one MINSTD step is taken (0x10012b7a6-0x10012b7d5):
    #: state 48271. A non-zero seed (only replayed copies) leaves the state at 1 on that path.
    track_power_seed: int | None = 0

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
    #: [RE-ECO] CONFIRMED "stack": CApplyTowerModifierTask::AddModifier @0x100398be8 clears the priority level only
    #: when ReplacesPriorityLevel (+0x3eb) is set or Stackable (+0x3ec) is clear (0x100398c24-0x100398ce3); ctor
    #: defaults +0x3eb = 0, +0x3ec = 1 (0x100398018/0x100398022, keys read at 0x100398885/0x1003988bd) and
    #: TowerPower_Boost.weapon sets neither. (With a 30 s cooldown and a 12 s boost it cannot overlap itself here.)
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
    #: [RE-ECO] CONFIRMED "fire_immediately": CWeapon::HandleEvent(CTowerSpawnedEvent) @0x10036cbd4 only resets the
    #: AllowFiringOnlyOnRoundStart weapon while a round is active (rm+0x40, 0x10036cbf9); otherwise the new weapon keeps
    #: its ctor state IDLE (+0x60 = 2 @0x10036c5c6), CWeapon::Process (frozen only for ManuallyFired/+0x188 weapons,
    #: 0x10036d00f-0x10036d02f) begins firing (RequiresTargetToFire false) and CWeapon::Fire @0x10036db8e fires while
    #: shots(+0x140) < MaxShots(+0x130): MaxShots shots, the data CooldownTime (1.0 s) + wind-up apart.
    farm_between_rounds: str = "fire_immediately"
    #: Sell value basis: trunc(SellPriceModifier x value); the composition of "value" is UNKNOWN.
    sell_value_basis: str = "total_spent"
    #: Bank IncomeChange (+30/+80) applied at every round end and cumulative (banana_farm.md OQ 1).
    #: [RE-ECO] CONFIRMED True, but at ROUND START: "FiresOnRoundEnd" (+0x160, CWeaponFactory::Create 0x1000adbbc)
    #: weapons fire from CWeapon::HandleEvent(CRoundStartedEvent) 0x10036ca53-0x10036caa3 (enabled, IDLE, counter
    #: +0x168 >= NumberOfRoundsBetweenShots +0x164, default 0); the CRoundEndedEvent handler @0x10036cbc8 is empty.
    #: CIncomeChangeTask::FireAt @0x10062e31e -> CGameProfile::UpdateIncome @0x10024edd0 adds (income += delta).
    bank_income_change_cumulative: bool = True
    #: Bank round order: "deposit_then_interest" (assumed in banana_farm.md).
    #: [RE-ECO] CONFIRMED "deposit_then_interest": the interest runs at the next ROUND START on the whole balance
    #: (CWeapon::HandleEvent(CRoundStartedEvent) 0x10036c9c6-0x10036ca43), after every deposit of the round
    #: (CWeapon::AddFunds @0x10036e1d8 during the round), then the MaxMoney cap.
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
    #: [RE-ECO] CONFIRMED None: LimitedAmount is stored at STowerInfo+0x4c/+0x54 (CTowerFactory::Create
    #: 0x10009b37b-0x10009b3e3) and nothing else in __text reads those offsets (only the STowerInfo ctor 0x1000a6a11).
    track_power_limited_amount_cap: int | None = None
    #: Whether the PlacementRadius 8 footprint is used for track-power placement (ES UNKNOWN 11).
    #: [RE-ECO] CONFIRMED True: the power tower is placed through CTowerPlacementScreen (BeginPlacingPowerTower
    #: @0x1004654ec) -> tower_placement::can_place @0x10053bc10 -> CMap::CanPlaceTower(CBaseTower*) @0x1002273ce:
    #: UseRadiusPlacement (+0x217) -> HitTest(PATH) over the +0x218 radius (0x100227402-0x10022752a).
    track_power_uses_placement_radius: bool = True
    #: Track-power tower BaseCost (1) charged in cash? (powers.md OQ 6)
    #: [RE-ECO] CONFIRMED False: BeginPlacingPowerTower sets the placement data's "pay with energy" byte (data+0x39 =
    #: 1, 0x100465547), copied to CTowerPlacementScreen+0x27b (Init 0x100539a25); CalculateTowerBaseCost @0x10053a000
    #: then returns PowerEnergyCost (CGameRules+0x2d0, 0 in FreePowerups) for tower types >= 1<<37, and buy_tower
    #: @0x10053d749 spends it as energy
    #: (SpendEnergy, 0x10053d887-0x10053d90d), never RemoveMoney. BaseCost is not charged.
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
    #: [RE-ECO] CONFIRMED "fire_direction": CCollectableTask::FireAt calls the movement's OnWeaponFired with its FireAt
    #: position and direction (0x1003b655a-0x1003b656c); CForwardMovement::OnWeaponFired @0x1003f4e76 uses the
    #: movement's Direction key if set, else the fire direction, normalised (zero stays zero = no movement), and puts
    #: the task at the FireAt POSITION (vtable +0x58). A banana's RandomFire passes (origin, random offset)
    #: (CRandomFireTask::FireSubTasks, no TargetIsWeaponTaskOrigin), so it starts at the tower and flies outward.
    #: "from_tower" = the old WS4 model (start at the random point, heading away from the tower).
    collectable_heading: str = "fire_direction"
    #: Collectable expiry test after ``elapsed += dt`` (ES §6.4: "expires after 15 s"; comparator not traced).  [WS4]
    collectable_expiry_compare: str = ">="
    #: Bank deposits stop at MaxMoney (research/towers/banana_farm.md: the wiki says it "stops producing at the
    #: cap"); False = deposits beyond the cap are kept until the interest step.  [WS4]
    bank_deposits_capped: bool = True
    #: Rounding of the bank balance after interest: "none" (float64) | "trunc" (whole dollars). Not in ES.  [WS4]
    #: [RE-ECO] CONFIRMED "trunc": the balance is a CCryptVar<unsigned> (+0x174); at round start
    #: ``balance = cvttss2si(f32(balance) * f32(InterestMultiplier +0x170))`` (0x10036c9e4-0x10036c9f1), then
    #: ``balance > MaxMoney (+0x16c) -> MaxMoney`` (unsigned compare, 0x10036ca23). "trunc" = that float32 product.
    bank_interest_rounding: str = "trunc"
    #: TowerModifier ``ApplyToUserTower`` default when the key is absent. INFERRED False: every self-buff in the
    #: data (Range 0, strict d^2 < r^2) sets it true explicitly.  [WS4]
    apply_to_user_tower_default: bool = False
    #: CombineModifiers takes "the first aura that changes" a stat (ES §6.2). "key_present" = an aura whose Modifier
    #: lists the stat; "non_identity" = only pairs other than [1, 0].  [WS4]
    aura_changes_stat_rule: str = "key_present"
    #: StrongGlue on MOAB-class: speed scale multiplier. CONFIRMED per status (CApplyStatusEffectTask::Apply):
    #: StrongGlueTop x1.33 (0x10039672c, @0x100b1e2a4), StrongGlueBottom x1.2 (0x10039623f, @0x100b0dfc0), for MOAB,
    #: BFB and ZOMG. None = that confirmed rule; a {bloon type: mult} dict overrides it (tests only).  [WS4]
    strong_glue_moab_speed_mult: dict[str, float] | None = None
    #: Bloon Boost status on children (ES §9.3, UNKNOWN 14): "full_duration" = GetCopy resets the copy to the full
    #: original duration (copy semantics CONFIRMED, inheritance path INFERRED); "remaining" = keep the parent's
    #: remaining time.  [WS4]
    #: [RE-ECO] CONFIRMED "full_duration": CBloonManager::PopBloon copies every surviving status to each child with
    #: GetCopy (vtable +0x10, 0x10010b7ce) + AddStatusEffect (0x10010b80c); CModifySpeedStatusEffect::GetCopy
    #: @0x1001e1c90 sets the copy's remaining (+0x18) to the original duration (+0x14) unless +0x84 is set, and the
    #: Bloon Boost status is built with +0x84 = 0 (CBloonManager::Add 0x10010980a). Process @0x1001e1d54 counts +0x18.
    bloon_boost_child_copy: str = "full_duration"
    #: Track-power placement also runs DoesTowerOverlap against the player's towers (not traced, ES §9.4).  [WS4]
    #: [RE-ECO] CONFIRMED True: CMap::CanPlaceTower(CBaseTower*) ends with !CTowerManager::DoesTowerOverlap
    #: (0x10022746a-0x10022747d) for every tower, power towers included (placement screen path, see above).
    track_power_checks_overlap: bool = True
    #: Diminishing returns on re-applied statuses (Ice: DiminishingReturnsDur/Mult/Max). CONFIRMED
    #: (CApplyStatusEffectTask::Apply 0x1003967b2-0x10039697e, CDiminishingReturnsStatusEffect 0x100677e0e-0x1006781b6;
    #: ES §5.9): n = applications within Dur of the last one, refused at n >= Max, duration x Mult^n, an existing
    #: effect with more time left wins. None / "confirmed" = that rule.  [WS4]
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


def require(cfg: UnknownsConfig, name: str, value: Any) -> Any:
    """Return ``value``. If it is ``None``: raise in strict mode, return None in lenient mode.

    Callers emit the ``UNKNOWN_FALLBACK`` event themselves (they own the event context).
    """
    if value is None and cfg.strict:
        raise UnknownBehaviourError(f"unresolved UNKNOWN reached: {name}")
    return value
