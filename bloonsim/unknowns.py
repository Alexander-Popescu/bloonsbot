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
    #: INFERRED slot 0. [RE-BLOONS] the host branch of CGameScreen::StartRound @0x1004d2ca1 runs when the local
    #: slot (+0x1070) is 0 (or +0x1074 is set, written 1 in ResetGame @0x1004c8fef); which lobby player gets local
    #: slot 0 is decided by the matchmaking layer (OPEN, dynamic only). Default 0 kept.
    host_slot: int = 0
    #: How the opponent's field is observed. The real client shows a *mirror* that lags by the latency and drifts
    #: slightly (corrected by empty-region sync). "authoritative" = observe the true field (sim convention).
    observe_opponent_field: str = "authoritative"
    #: The sender checks queue-full against its mirror of the receiver's queue (ES §8.1). [RE-BLOONS] CONFIRMED
    #: semantic: CBloonSpawningScreen::SendBloons @0x1004b4c06 calls IsBloonSendQueueFull @0x100157302 (size(rm+0x48)
    #: >= 5) on the CGame passed in (the local mirror of the opponent's field), which holds each send from its
    #: purchase (SendBloonWave sendNet=1 @0x1004b4da2); the receiver enqueues without any test (HandleSentBloonWave
    #: @0x1004dd1b3). [fix-sends] SETTLED "mirror"; [send-mirror] each of the sender's waves runs on its mirror from
    #: its purchase (finish = max(purchase, previous finish + 1) + duration - 1, kept as the lag behind the receiver's
    #: copy, ``PlayerState.mirror_lag``), counted at the purchase tick; [send-head] the spawning head is not counted,
    #: only the waves behind it (``match.sends.queued_against``: DUDOLAO 7869 / 8015 / 12838).
    #: Evidence: btdb_20261017_164552_swamp tick 1457, field 1: a BlueGroup1 accepted while the receiver held 5 waves
    #: (head 1 bloon left); field 0 holds 6 waves in frame 3659. A spectator never runs the check
    #: (``MatchConfig.spectator``). "queue_plus_in_flight" = the old approximation (no head subtraction).
    sender_queue_check: str = "mirror"

    # ---- RNG (ES §7) ----
    #: Seed of a tower placed mid-round: the game uses clock() (not reproducible) until the next round-start
    #: reseed. "stream" = draw it from rng stream "side<i>.clock_seed".
    #: [RE-ECO] CONFIRMED (not reproducible): CGame::HandleEvent(CTowerSpawnedEvent) 0x1002184b9-0x1002184e6 sets
    #: tower+0x330 = clock() mod (2^31-1), 0 -> 1 (libc ``_clock`` stub @0x1009bbc66; CPU time of the process). A tower
    #: added with +0x33c set (power towers, CTowerManager::Add @0x10016cafa) gets no CTowerSpawnedEvent. Only an lldb
    #: read can give real values; "stream" stays the sim stand-in.
    new_tower_seed: str = "stream"
    #: Seed the host sends with each round (freeplay generation). [RE-BLOONS] CONFIRMED origin: the global
    #: CRoundFactory (CBloonsTD5Game::LoadContent @0x10001d84c) stores ``clock()`` in +0xa8 in its constructor
    #: (@0x10009345c-0x100093461) and nothing writes it again, so every SHostStartingARound (StartRound
    #: @0x1004d2d6d, HandleEvent(CRoundEndedEvent) @0x1004d7a1a/0x1004d7b37) carries the **same** value for the whole
    #: app session; CRoundFactory::Seed @0x1000945c8 resets the factory RNG (+0xa4) to it each time. The value
    #: itself (process CPU time at load) is not reproducible. "constant" (default) = one draw from rng stream
    #: "host.round_seed" per match, reused every round; "stream" = a fresh draw per round (old behaviour).
    round_seed_source: str = "constant"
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
    #: Child spacing per parent type, px. ES UNKNOWN 1. [RE-BLOONS] CONFIRMED rule (PopBloon
    #: @0x10010b2a5-0x10010b310): ``s = 0.5 * (GetMaxXY - GetMinXY).x`` of the parent (0.5 @0x100b0daa8), replaced by
    #: 20 (@0x100b0dfcc) when ``20 <= s``. The bounds are the prototype's CalculateBounds(false) x the .bloon Scale,
    #: copied into the instance and scaled again (CBloonFactory::Create @0x100082d9d, Instantiate
    #: @0x100083e02-0x100083ec4): width = Scale^2 x scene width (``engine.bloons.sprite_bounds``). None (default) =
    #: that rule; a dict {type: px} overrides it per type (tests / experiments).
    child_spacing_px: dict[str, float] | None = None
    #: Path segment lengths are Euclidean. [RE-BLOONS] CONFIRMED True: float32 sqrtf per segment
    #: (CSparseGraph::AddNode @0x1002335c3, AddLink @0x100233755, CPath::Setup @0x100240d32; engine.paths).
    path_lengths_euclidean: bool = True
    #: Path link flag bit meaning "underground". [RE-BLOONS] CONFIRMED 2: CBloon::IsUnderground @0x100173460 =
    #: type < 0x1000 and (moveFlags & 2) and not (moveFlags & 0x200).
    link_flag_underground_bit: int = 2
    #: Natural spawn node when a map has no pattern modifier. [RE-BLOONS] CONFIRMED "first_spawn_flagged":
    #: CPathManager::Load @0x100242551-0x100242569 calls GeneratePath(0) on the spawn-flag list (+0x68).
    natural_spawn_without_pattern: str = "first_spawn_flagged"
    #: How CanTargetUnderground interacts with targeting (ES UNKNOWN 3). [RE-BLOONS] CONFIRMED "weapon_flag_only":
    #: CWeaponFactory::Create @0x1000ae1d1-0x1000ae201 adds exclude term 0x40 (IsUnderground, via
    #: CBloonTargetingFilter::GetFlags @0x1001607bc) when CanTargetUnderground (+0x199) is false; collision
    #: (@0x10010c934), RayIntersect and the other bloon getters always skip underground bloons. +0x2f8/+0x2f9 are the
    #: locked / inactive flags (WS4b), unrelated.
    can_target_underground: str = "weapon_flag_only"

    # ---- statuses / combat (ES §5) ----
    #: PercentageChance for statuses other than MoveToPath/TempestTornado (ES UNKNOWN 4). CONFIRMED "ignore":
    #: +0x214 is read only in the 0x10 / 0x20 branches of CApplyStatusEffectTask::Apply @0x100395b16 (ES §5.9).
    percentage_chance_other_statuses: str = "ignore"
    #: ReturnToSender / MoveToTouch movement (ES UNKNOWN 5). [RE-AIR] SETTLED "binary": ReturnToSender is CONFIRMED
    #: (ES §5.8); CMoveToTouchMovement (Process @0x1003fdb98, RefreshTargetPosition @0x1003fdc98, ReadMovement
    #: 0x1000ba0ed: only Speed) flies at Speed toward the touch point, which with no touch stays at the constructor's
    #: screen centre (@0x1003fd9c0), snaps on overshoot and never terminates; no 6.24 data uses it (ES §5.2).
    #: Aircraft flight is ``aircraft_motion``. None = report MoveToTouch as UNKNOWN (old behaviour).
    return_to_sender_movement: str | None = "binary"
    #: Does Tower Boost reach aircraft? [RE-AIR] CONFIRMED True: CApplyTowerModifierTask::FireAt @0x100399e68 adds the
    #: modifier to every in-range tower and to each entry of its +0x128 aircraft vector (0x10039a22e-0x10039a26e, no
    #: range or filter test); ModifyMovingTowers (+0x24a, ReadJSON 0x1003987b8) only subscribes to CTowerMovedEvent
    #: (FireAt 0x10039a00e, HandleEvent @0x100399746) and is never tested against aircraft (ES §9.2). False = tests.
    boosts_affect_aircraft: bool = True
    #: Re-activating a power while its effect runs: timed modifiers are Stackable by default (ES §6.2), so a
    #: second Tower Boost adds a second modifier ("stack"). INFERRED.
    #: [RE-ECO] CONFIRMED "stack": CApplyTowerModifierTask::AddModifier @0x100398be8 clears the priority level only
    #: when ReplacesPriorityLevel (+0x3eb) is set or Stackable (+0x3ec) is clear (0x100398c24-0x100398ce3); ctor
    #: defaults +0x3eb = 0, +0x3ec = 1 (0x100398018/0x100398022, keys read at 0x100398885/0x1003988bd) and
    #: TowerPower_Boost.weapon sets neither. (With a 30 s cooldown and a 12 s boost it cannot overlap itself here.)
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
    #: [RE-ECO] CONFIRMED "fire_immediately": CWeapon::HandleEvent(CTowerSpawnedEvent) @0x10036cbd4 only resets the
    #: AllowFiringOnlyOnRoundStart weapon while a round is active (rm+0x40, 0x10036cbf9); otherwise the new weapon keeps
    #: its ctor state IDLE (+0x60 = 2 @0x10036c5c6), CWeapon::Process (frozen only for ManuallyFired/+0x188 weapons,
    #: 0x10036d00f-0x10036d02f) begins firing (RequiresTargetToFire false) and CWeapon::Fire @0x10036db8e fires while
    #: shots(+0x140) < MaxShots(+0x130): MaxShots shots, the data CooldownTime (1.0 s) + wind-up apart.
    #: [fix-farm] Real trace btdb_20261017_164552_swamp_Arena_m1 field 0: farm 799 placed at tick 134 (round 0) fires at
    #: 135 and 197 (62 ticks apart), its Fire is refused at 259; a between-round 1/0 (MaxShots 3) keeps shots 2 (the
    #: CTowerUpgradedEvent rescale runs only during a round, engine.weapons.on_tower_upgraded) and fires again at 321.
    #: Outside Sandbox "between rounds" here means before round 1 only: CRoundManager+0x40 (round.active) is never
    #: cleared at a round end (CGame::HandleEvent(CRoundEndedEvent) 0x100217994-0x1002179a0, ES §2.4), so a farm placed
    #: between later rounds takes the mid-round reset.
    farm_between_rounds: str = "fire_immediately"
    #: Sell value basis: trunc(SellPriceModifier x value).
    #: [RE-UPG] CONFIRMED "total_spent": CGameRules::CalculateTowerSellPrice @0x10029d020 reads tower +0x1b4
    #: (f32(uint) x f32 SellPriceModifier), = the charged buy price (tower_placement::buy_tower @0x10053d836) plus
    #: every charged upgrade price (CTowerManager::UpgradeTower adds CalculateUpgradePrice).
    sell_value_basis: str = "total_spent"
    #: Bank IncomeChange (+30/+80) applied at every round end and cumulative (banana_farm.md OQ 1).
    #: [RE-ECO] CONFIRMED True, but at ROUND START: "FiresOnRoundEnd" (+0x160, CWeaponFactory::Create 0x1000adbbc)
    #: weapons fire from CWeapon::HandleEvent(CRoundStartedEvent) 0x10036ca53-0x10036caa3 (enabled, IDLE, counter
    #: +0x168 >= NumberOfRoundsBetweenShots +0x164, default 0); the CRoundEndedEvent handler @0x10036cbc8 is empty.
    #: CIncomeChangeTask::FireAt @0x10062e31e -> CGameProfile::UpdateIncome @0x10024edd0 adds (income += delta).
    bank_income_change_cumulative: bool = True
    #: A ``FiresOnRoundEnd`` weapon created on a round-start tick (the input that swapped it in runs before the
    #: round-start event): "skip_creation_tick" = it does not fire at that round start (it fires from the next one);
    #: "fire" = it fires like any IDLE one. The round-start reset (shots, spread cooldown) still applies to every
    #: weapon created that tick. [sim-audit r9] INFERRED "skip_creation_tick" from the one trace case:
    #: btdb_20261027_231523_interchange slot 1, farm 676 bought Monkey Bank (1/2 -> 1/3) on the round-15 start tick
    #: 14931: the bank weapon (slot 1) shows COOLDOWN timer 1/60 shots 0 (the round-start reset ran after the swap:
    #: a mid-round swap shows WINDUP and deposits the next tick, swamp 132955 farm 611 at 11996), while
    #: MonkeyBankIncome (slot 2) stays IDLE shots 0 and the tower RNG takes one step only (the upgrade's), not the
    #: IncomeChange draw. Binary not read; a plausible cause is the fresh CWeapon's slot active byte
    #: (CTowerFactory::AddWeapon @0x10009fe7c) gating the enabled check of the round-start fire.
    fresh_round_end_weapon: str = "skip_creation_tick"
    #: Bank round order: "deposit_then_interest" (assumed in banana_farm.md).
    #: [RE-ECO] CONFIRMED "deposit_then_interest": the interest runs at the next ROUND START on the whole balance
    #: (CWeapon::HandleEvent(CRoundStartedEvent) 0x10036c9c6-0x10036ca43), after every deposit of the round
    #: (CWeapon::AddFunds @0x10036e1d8 during the round), then the MaxMoney cap.
    bank_interest_order: str = "deposit_then_interest"
    #: Non-faithful convenience: collect pickups automatically (off for faithful play).
    assist_auto_collect: bool = False

    # ---- sends / rounds ----
    #: Do CamoUnlockRound / RegenUnlockRound also get BloonUnlockRoundOffset (+2)? (bloon_sends.md OQ 2)
    #: [RE-BLOONS] CONFIRMED False: the camo / regen toggles are created with the raw rules values +0x32c / +0x33c
    #: (InitLayout @0x100674ec2 / 0x10067519a; CToggleButton+0x258 @0x1004b2830) and unlock when round >= value
    #: (UpdateAvailability @0x1004b33e6-0x1004b33f9); no offset or multiplier.
    camo_regrow_unlock_offset_applies: bool = False
    #: The fail-safe timer uses CRoundManager+0x3c = CRound::GetDuration() at round start (ES UNKNOWN 9).
    #: [RE-BLOONS] CONFIRMED True: CRoundManager::StartRound @0x100157179-0x100157182 stores GetDuration() in +0x3c;
    #: CGameScreen::StartRound @0x1004d2cc9-0x1004d2d3d adds f32(f32(+0x3c + 10.0 @0x100b0f0e0) + float(round)).
    failsafe_uses_spawn_window: bool = True

    # ---- powers (ES §9.4) ----
    #: Red Hot Spikes "LimitedAmount 3": None = no extra cap beyond Count (meaning UNKNOWN, ES UNKNOWN 11).
    #: LimitedAmount is STowerInfo+0x4c ("TI_LA", ctor @0x1000a69ce; CTowerFactory::Create 0x10009b37b-0x10009b3e3).
    #: CGame::LoadSetup @0x100215094 makes a tower of the setup list with LimitedAmount > 0 a limited tower;
    #: tower_placement::can_place_another_tower @0x10053d410 refuses one with none left, buy_tower uses one. Red Hot
    #: Spikes: LimitedAmount 3 = Count 3, so the use count already gives the same cap (docs/simulator/ida/port_p6.md).
    track_power_limited_amount_cap: int | None = None
    #: Whether the PlacementRadius 8 footprint is used for track-power placement (ES UNKNOWN 11).
    #: [RE-ECO] CONFIRMED True: the power tower is placed through CTowerPlacementScreen (BeginPlacingPowerTower
    #: @0x1004654ec) -> tower_placement::can_place @0x10053bc10 -> CMap::CanPlaceTower(CBaseTower*) @0x1002273ce:
    #: UseRadiusPlacement (+0x217) -> HitTest(PATH) over the +0x218 radius (0x100227402-0x10022752a).
    track_power_uses_placement_radius: bool = True
    #: A path track power (CanBePlacedOnPath) may also go on a point within this many px of one of the side's path
    #: node polylines (engine.placement.track_power_mask_ok; None = the mask test only). INFERRED from the records,
    #: not traced in the binary: of the 1045 placed-power uses in real_matches_v8, 181 lie within 1e-4 px of a polyline
    #: and none between 1e-4 and 1e-3 px, i.e. the game apparently puts the power on the path line when the drop point
    #: is not valid; that covers every recorded placement the mask test refuses (44: the 11 on shipyard, whose masks
    #: hold no PATH pixel, and 33 whose circle leaves the mask at its edge). How far a drop point may be moved onto
    #: the line is not known; the simulator does not move a point (tools/track_power_audit.py). Digested only when
    #: changed (state digests stay as before).
    track_power_route_eps: float | None = field(default=1e-3, metadata={"digest": "unless_default"})
    #: Track-power tower BaseCost (1) charged in cash? (powers.md OQ 6)
    #: [RE-ECO] CONFIRMED False: BeginPlacingPowerTower sets the placement data's "pay with energy" byte (data+0x39 =
    #: 1, 0x100465547), copied to CTowerPlacementScreen+0x27b (Init 0x100539a25); CalculateTowerBaseCost @0x10053a000
    #: then returns PowerEnergyCost (CGameRules+0x2d0, 0 in FreePowerups) for tower types >= 1<<37, and buy_tower
    #: @0x10053d749 spends it as energy
    #: (SpendEnergy, 0x10053d887-0x10053d90d), never RemoveMoney. BaseCost is not charged.
    track_power_charges_base_cost: bool = False

    # ---- match / lobby ----
    #: Player 0's map side in the sim; which .map side is local in the real game is UNKNOWN (placement.md §9).
    #: [RE-BLOONS] still OPEN: each field's side offset is the map rect centre minus half the mask size
    #: (CMap::Load @0x100227c58-0x100227c88), which depends on the screen layout, and slot -> side is chosen by the
    #: lobby; dynamic check only.
    player0_side: str = "left"
    #: Order of actions from different players stamped for the same tick (sim convention: real input is applied
    #: between frames, outside the fixed-step loop). [RE-BLOONS] still OPEN: the two clients apply their own input
    #: between frames and the opponent's on network delivery, so there is no in-game order to recover statically.
    action_order_within_tick: str = "player_index"
    #: Extra random-roll ("lottery") tower allowed in the arena loadout (10_open_questions.md #4).
    #: SETTLED by the data (LobbyRules.SelectableTowerCount 3 + one rolled slot when LobbyRules.CanRollLottery):
    #: use ``MatchConfig.lottery_tower``. Kept for compatibility; added to it, and also rejected unless
    #: ``RulesInfo.can_roll_lottery``.
    extra_lottery_towers: int = 0

    # ---- WS5 additions ----
    #: Precision of the send price product ``Cost * CamoCostMod * RegenCostMod``. [RE-BLOONS] CONFIRMED "float32"
    #: (CBloonSendPanel::CalculateSetCost @0x1004b43b0): m = 1.0 x each spawn-modifier cost mult, then (type <= 0xfff
    #: only) m = f32(m * CamoCostMod) if camo, m = f32(m * RegenCostMod) if regen, cost = f32(m * Cost); the charge
    #: is RemoveMoney(double(cost)) after cash >= cost (@0x1004b4c25 / 0x1004b4c9b). "float64" = old approximation.
    send_cost_arithmetic: str = "float32"  # [WS5]
    #: How "owns a Monkey Town" is detected for MonkeyTownIncomeMultiplier: (tower type, path index, min tier).
    #: [RE-BLOONS] CONFIRMED ("MonkeyVillage", 0, 3): CBloonSendPanel::CalculateIncomeChange calls
    #: GetNumberOfUpgradedTowers(0x2000 = MonkeyVillage, (3, 0)) @0x10016eb5a: towers with type 0x2000, path0 >= 3.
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
    #: [WS2] Which stretch of a route counts as "on an underground link". [RE-BLOONS] CONFIRMED "node_only" with
    #: ``(cum[first], cum[last]]`` bounds: CPath::Move @0x1002405fa / LocatePositionOnPath @0x10024040a give the
    #: flags of the link entering node k while ``cum[last(k-1)] < d <= cum[last(k)]`` and add 0x200 when the two
    #: bracketing points lie on different nodes (the gap, including d == cum[first(k)]); IsUnderground
    #: @0x100173460 is false under 0x200. Alternatives (old fallbacks, ``[lo, hi)``): "link_gap_and_node",
    #: "link_gap_only".
    underground_span: str = "node_only"
    #: [WS2] Does the regrow timer advance while the bloon is already at its spawned (maximum) type?
    #: [RE-BLOONS] CONFIRMED True: CRegenStatusEffect::Process (@0x1001eaa5e..0x1001eac93) always adds
    #: dt (x0.5 when glued, mask 0x6000000002; paused under mask 0x25800001) and at >= 3.0 (+0xb0) subtracts 3.0 and
    #: calls UpgradeBloon, which does nothing when the type history has one entry.
    regrow_timer_runs_at_spawned_type: bool = True
    #: [WS2] "One layer up" for a regrow. [RE-BLOONS] CONFIRMED "lineage": CRegenStatusEffect keeps a deque of the
    #: bloon's own type history (Apply pushes the current type when it differs from the back; GetCopy copies it to
    #: the children); a regrow pops the back and grows into the new back (+0x288), i.e. the type the bloon actually
    #: popped from. "lowest_flag" / "highest_flag" = the old graph-based guesses (used only for bloons without a
    #: recorded history).
    regrow_parent_choice: str = "lineage"
    #: [WS2] Is the Freeplay status (ES §3.6) copied to the children on pop? [RE-BLOONS] CONFIRMED True: the
    #: CFreeplayStatusEffect constructor @0x1001c7603 passes layers -1 and an empty filter.
    freeplay_status_inherited: bool = True
    #: [WS2] Do *sent* bloons get the Freeplay status after TargetRound? [RE-BLOONS] CONFIRMED True:
    #: CBloonWave::SpawnBloon @0x10034adeb-0x10034ae37 tests only round > rules+0x2c, sent or not.
    freeplay_status_on_sent: bool = True
    #: [WS2] How an RBEDamage overflow pool is spent across the children. [RE-BLOONS] CONFIRMED "true_rbe_pool"
    #: (PopBloon @0x10010b69f-0x10010b6fe): every child is created; pool = -parentHealth; for each child in order
    #: while pool > 0: ApplyDamage(child, pool, parent's last damage type); popped -> pool = f32(pool -
    #: GetTrueRBE(child)), else pool = 0. Dead children pop at once (RecursivePop, breadth-first). No children at
    #: all when -health >= f32(TrueRBE(parent) - maxHealth) (@0x10010b178-0x10010b219). "child_rbe_in_order" = the
    #: old WS2 guess (shares of the file RBE, fully consumed children not created).
    rbe_damage_spend: str = "true_rbe_pool"

    # ---- WS4: statuses, modifiers, collectables, bank, powers ----
    #: How a tower-RNG draw becomes the ``u`` of ``lerp(MoneyRange, u)`` (banana value, IncomeChange). ES §6.4 says
    #: ``u`` comes from the tower RNG; the scaling is not traced. "x_over_m" = state / (2^31 - 1); "x_over_2_31" =
    #: state * 4.656613e-10. Every 6.24 MoneyRange has min == max, so only the RNG step matters today.  [WS4]
    #: [WS9] SETTLED "x_over_2_31": cvtsi2ss(state) * 4.656612873077393e-10f at every tower-RNG use
    #: (CCollectableTask::FireAt 0x1003b6331, CIncomeChangeTask::FireAt 0x10062e3a3, CLaunchAircraftTask 0x1003e5130).
    tower_rng_unit: str = "x_over_2_31"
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
    #: [WS9] SETTLED ">=": CCollectableTask::Process 0x1003b6823-0x1003b683b (``elapsed += dt; elapsed >= Duration``,
    #: only when Duration > 0; ctor default Duration -1 = never, 0x1003b5859).
    collectable_expiry_compare: str = ">="
    #: Bank deposits stop at MaxMoney (research/towers/banana_farm.md: the wiki says it "stops producing at the
    #: cap"); False = deposits beyond the cap are kept until the interest step.  [WS4]
    #: [WS9] SETTLED True: CWeapon::AddFunds @0x10036e1d8 (balance +0x174 += n; > MaxMoney +0x16c -> MaxMoney).
    bank_deposits_capped: bool = True
    #: Rounding of the bank balance after interest: "none" (float64) | "trunc" (whole dollars). Not in ES.  [WS4]
    #: [RE-ECO] CONFIRMED "trunc": the balance is a CCryptVar<unsigned> (+0x174); at round start
    #: ``balance = cvttss2si(f32(balance) * f32(InterestMultiplier +0x170))`` (0x10036c9e4-0x10036c9f1), then
    #: ``balance > MaxMoney (+0x16c) -> MaxMoney`` (unsigned compare, 0x10036ca23). "trunc" = that float32 product.
    bank_interest_rounding: str = "trunc"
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
    #: @0x1003a17e0, ES §5.6c). None or "binary" = that rule (including the 4 ProduceNoise MINSTD draws, and Attack's
    #: candidates under the CWeapon filter: underground excluded unless CanTargetUnderground, weapon TargetingFilter,
    #: camo term [fix-chain]); any other value is reported UNIMPLEMENTED.  # [WS3]
    chain_tasks_model: str | None = None  # [WS3]
    #: DamageSpread: CONFIRMED (``CDamageSpreadTask::FireAt`` @0x1006eb370 / ``ApplyDamageWave`` @0x1006eb594,
    #: ES §5.6b). None or "binary" = that rule.  # [WS3]
    damage_spread_model: str | None = None  # [WS3]
    #: RayIntersect: geometry CONFIRMED (TargetRange-long segment from the fire point, GetBloonsInRange, no camo
    #: filter, underground skipped, every hit). [RE-BLOONS] radius CONFIRMED: ``(GetMaxXY - GetMinXY).y`` of the
    #: bloon (vtable +0x1a8 / +0x1a0, CRayIntersectionTask::FireAt @0x10042e2fd-0x10042e3bb) plus -20
    #: (@0x100b0e48c, type >= 0x1000) or -3 (@0x100b0f0e8); Intersects @0x10042e65e is the quadratic segment-circle
    #: test with that r (engine.bloons.ray_radius). None or "binary_geometry" = that rule; "segment_to_edge" = the old
    #: WS3 fallback.  # [WS3]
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
    #: Heli). [RE-AIR] SETTLED "binary" (ES §6.3a, bloonsim/engine/aircraft.py): CAircraft::UpdateMotion
    #: @0x10029e2dc (FollowPath curves / CPath, FollowPlayer / LockInPlace / Patrol / Pursuit generic move,
    #: AvoidOtherAircraft, UpdateRotationToTarget), CLaunchAircraftTask::FireAt @0x1003e49d8 / InitialiseAircraft
    #: @0x1003e4b90. "stay" = the old approximation: aircraft sit where they were created (reported).  # [WS4b]
    aircraft_motion: str = "binary"  # [WS4b]
    #: Position of a launched plane (carrier, Phoenix, Supply Drop) before its first UpdateMotion (its weapons run first
    #: on the launch tick). INFERRED "world_origin": neither CLaunchAircraftTask::FireAt nor InitialiseAircraft sets
    #: it, so it keeps the constructor default (0, 0) of the logical frame (side frame offset INFERRED,
    #: research/maps/placement.md §1); "parent" = at the launching tower. Dynamic check: the plane's GetXY when
    #: InitialiseAircraft returns (lldb after @0x1003e4d18).  # [RE-AIR]
    aircraft_launch_position: str = "world_origin"  # [RE-AIR]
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

    # ---- [pw-eco] Economy powers (engine.tasks.powers_economy, docs/simulator/powers/economy.md) ----
    #: Round a ``RoundDuration`` (Better Soil 3, Fertile Soil 2, Dual Eco Boost 3) counts from. The binary computes
    #: the end round in ``CApplyTowerModifierTask::ReadJSON`` (0x10039896d-0x1003989b1: round + RoundDuration) and the
    #: fired task is a ``Clone()`` of the cached prototype, which copies it (copy ctor @0x10039a679). Prototypes are
    #: built on the first ``CBaseFactory::GetInfo`` of the weapon file (@0x10003861d), in factory data that
    #: ``CWeaponFactory::Clone(sys, false)`` shares (@0x1000bc920); when that first load happens is UNKNOWN
    #: (docs/simulator/powers/economy.md).
    #: "cast" = each cast counts from its own round (the documented intent); "first_cast" = every cast of a power
    #: reuses the round of that player's first cast of it in the match. lldb: after a mid-match Better Soil, read
    #: ``CCryptVar<int>`` +0x234 of the new CApplyTowerModifierTask (break at 0x10039a3c4).
    eco_round_duration_anchor: str = field(default="cast", metadata={"digest": "unless_default"})
    #: Copy Eco reads ``GetBaseIncome`` of the opponent's profile held by the caster's game screen
    #: (``screen+0x1050[1 - player]``, CIncomeChangeTask::FireAt 0x10062e57f-0x10062e5b1), i.e. the mirror. INFERRED
    #: that the mirror's income is the last net-tick value (``PlayerState.synced_opponent_income``; the start income
    #: before the first one): "synced". "true" = the opponent's real income. lldb: at 0x10062e5b6 compare xmm0 with
    #: the opponent client's own profile+0x118.
    copy_eco_opponent_income: str = field(default="synced", metadata={"digest": "unless_default"})

    # ---- [pw-tower] Tower powers (docs/simulator/powers/tower.md) ----
    #: Tower Mega Boost (``Modes/MegaBoosts.mode``, banned elsewhere): the u32 seed of the per-tower coin flip that
    #: picks the path of a tower whose two paths are level (``TowerBoostUpgradePath -2``). CONFIRMED origin: the
    #: activating client passes ``CApp::m_gameTime+0x18`` (ActivateTowerBoost 0x1004d4704-0x1004d4716, the temple
    #: dialog buttons 0x1004cfc92 / 0x1004cfcde) and sends it to the opponent (SOpponentActivatedTowerMegaBoost,
    #: UpgradeTowersFromBoostActivation 0x1004cfecd). Its value is a wall-clock frame counter, not reproducible.
    #: "stream" = one ``minstd_seed()`` draw from rng stream ``player<i>.mega_boost_seed`` per activation; an int =
    #: that u32 value. lldb: ``x/wx 0x100d73088`` (m_gameTime+0x18) at 0x1004d4704.
    mega_boost_seed: str | int = field(default="stream", metadata={"digest": "unless_default"})
    #: Tower Mega Boost with a Super Monkey at path-1 tier 3 selected (``ConfirmLevel4FirstUpgrade``): the activating
    #: player answers the "Temple Sacrifice" dialog (ActivateTowerMegaBoost 0x1004d41de). A player decision, not
    #: data: "decline" (CGameScreen::ButtonPressed 0x1004cfc8b: UpgradeTowersFromBoostActivation(flag 0), the
    #: tier-3 Super Monkeys are skipped, every other tower is upgraded) or "accept" (0x1004cfcd7: flag 1, they become
    #: Temples). The dialog time is not modelled (applied in the action's tick).
    mega_boost_temple_choice: str = field(default="decline", metadata={"digest": "unless_default"})

    # ---- [pw-track] track powers (docs/simulator/powers/track.md) ----
    #: Juggerlanche: ``std::random_shuffle(..., TowerRNG&)`` in ``CScreenWipeTask::FireAt`` (@0x10060c842, inlined
    #: functor) swaps a[k] with a[k + 1 + (state mod (n - k))], so it reads and writes a[n], one past the 15 offsets:
    #: the never-written 16th slot of the vector's capacity (libc++ push_back growth 1, 2, 4, 8, 16). Its content is
    #: heap garbage (whatever the 64-byte block held before), and it is swapped in with probability 1 - 1/15.
    #: Default 0.0: a stale pointer half or a small integer reads as a float32 denormal, and start + denormal rounds to
    #: the start point (the field's centre line) exactly. lldb: break at 0x10060c81c and ``x/16f`` the vector
    #: (``*(float**)($rbx+0x200)``) before the shuffle. Digested only when changed (state digests stay as before).
    screen_wipe_oob_slot_value: float = field(default=0.0, metadata={"digest": "unless_default"})  # [pw-track]

    # ---- [a0] round-start timer list (match.rounds, ES §2.4) ----
    #: Which round-start timers the sim keeps listed (``RoundState.timers``, the trace's ``timer`` records). Round
    #: start ticks are the same either way; only the list differs. "game" (CONFIRMED from the binary and the Training
    #: trace btdb_20261017_163257 frames 2070 / 2191 / 2192): ``AddTimer`` @0x1004d2ade drops a timer that has more time
    #: left than an existing one for its round, and ``UpdateRoundStartTimer`` @0x1004cc506 erases a non-due timer for
    #: the round that just started in the next tick's pass (default; also ported to the C++ engine,
    #: ``cpp/full/fs_round.cpp`` add_timer / process_round_start_timers, so it runs natively). "legacy": every timer is
    #: appended and a round start removes every timer for that round at once (the pre-A0 model, kept selectable;
    #: Python-only, a non-default UnknownsConfig makes ``fast.bridge.config_reason`` fall back to Python).
    #: ``trace.diff`` runs with "game" (the trace's timers are compared since ROADMAP A0; Training trace test
    #: ``tests/trace_real/test_training_park_economy.py``). Digested only when changed.
    round_timer_list: str = field(default="game", metadata={"digest": "unless_default"})

    # ---- [sim-audit r10] named open exceptions (the traces show them; the binary rule has not explained them) ----
    #: Forward-movement cut-off: the sim applies ``CForwardMovement::Process`` @0x1003f4f3e as read (travelled +=
    #: f32 |f32(f32(speed * dir) * dt)| per move on the world grid, ``travelled >= CutOffDistance`` -> OnCutOffEnd +
    #: Terminate; ``engine.projectiles._move_forward`` / ``_cutoff``, ``cpp/full`` likewise): "binary_read" (the only
    #: value implemented). It is exact for every Forward dart on the traces except four MonkeyEngineerSentry darts,
    #: two of which the game ends one move before the sim: btdb_20261027_231845_supermonkey (dart real id 2184, slot
    #: 0, tick 5476) and btdb_20261104_224338_glacier (dart real id 4213, slot 1, tick 13262); and two it keeps one
    #: move past the sim's cut-off move: btdb_20261106_220220_game (dart real id 1584, slot 0, tick 4783) and
    #: btdb_20261103_153445_frozen_river (dart real id 1850, slot 0, tick 6377; found in round 10). In the last two the
    #: dart's f32 step is 8.385417938 (one ulp above the usual 8.385416984) and twelve steps sum to exactly 100.62503
    #: against the cut-off 100.625 (the game keeps the dart to move 13); |d*(speed*dt)| or speed*dt would not reach
    #: the cut-off at move 12 and match the game there, but in the same frozen_river trace three darts with the same
    #: step and sum (spawned 5618, 5774, 6268) die at move 12 in the game as in the sim (the scan's first difference
    #: is 6377), so no step formula alone explains both. Formulas tried (tools/_scratch_sentrycut.py, sim-audit r9 /
    #: r10): |(s*d)*dt|, |d*(s*dt)|, s*dt, double hypot, double sum, n * step, f32 sums of local / world deltas, f32
    #: distance from the launch point (world or local). Not settled: the cause may be a Sentry-specific movement field
    #: or the order against the sentry's own expiry; lldb: break at 0x1003f513c for the dart's CForwardMovement and log
    #: +travelled / cut-off on the last three moves.
    forward_cutoff_rule: str = field(default="binary_read", metadata={"digest": "unless_default"})
    #: ``CTargetMovement`` turn when the wanted heading lies exactly behind the current one: the sim computes diff =
    #: WrapAngle(want - cur) in float32 and clamps it to +-limit (``engine.projectiles`` CTargetMovement::Process
    #: @0x10041195c, ``WrapAngle`` @0x100412320): "binary_read" (the only value implemented). One known exception:
    #: btdb_20261105_155657_battle_sands tick 19256 (homing dart; first divergence 19257): diff evaluates to
    #: -3.1415944 by every float32 / float64 / operand-order variant tried (tools/_scratch_homing.py,
    #: tools/_scratch_turncalc.py), which the sim wraps so the dart turns +; the game turned -. Not settled; lldb:
    #: break in CTargetMovement::Process after WrapAngle on that dart and read xmm0.
    target_turn_at_behind: str = field(default="binary_read", metadata={"digest": "unless_default"})


def require(cfg: UnknownsConfig, name: str, value: Any) -> Any:
    """Return ``value``. If it is ``None``: raise in strict mode, return None in lenient mode.

    Callers emit the ``UNKNOWN_FALLBACK`` event themselves (they own the event context).
    """
    if value is None and cfg.strict:
        raise UnknownBehaviourError(f"unresolved UNKNOWN reached: {name}")
    return value
