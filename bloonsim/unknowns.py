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


def require(cfg: UnknownsConfig, name: str, value: Any) -> Any:
    """Return ``value``. If it is ``None``: raise in strict mode, return None in lenient mode.

    Callers emit the ``UNKNOWN_FALLBACK`` event themselves (they own the event context).
    """
    if value is None and cfg.strict:
        raise UnknownBehaviourError(f"unresolved UNKNOWN reached: {name}")
    return value
