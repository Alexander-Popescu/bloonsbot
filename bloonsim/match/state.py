"""The complete, cloneable state of a two-player match.  [WS0 contract]

Engine model (ES §1.3): there is **no lockstep**. Each client runs its own field authoritatively plus a *mirror* of
the opponent's, and applies the opponent's commands when they arrive. The sim keeps the two **authoritative**
fields: ``sides[i]`` is player i's own field (engine slot i), and ``players[i]`` is its ``CGameProfile`` (cash,
income, lives, power trackers, match clock). Cross-field effects (sends, Bloon Boost, round messages, cash/income
sync for observations) travel as :class:`NetMessage`\\s with ``UnknownsConfig.network_latency_s`` delay. The
mirrors themselves are not simulated (``UnknownsConfig.observe_opponent_field``).

Precision (ES §10): cash, income and game_time are float64; all timers are float32 (``bloonsim.f32``). Plain data
only (ARCHITECTURE §3, §6-7). Wave-2 agents may append fields with defaults, tagged ``# [WSn]``.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Any

from bloonsim.engine.state import IdAllocator, SideState
from bloonsim.match.actions import ActionResult, StampedAction
from bloonsim.match.config import Loadout, MatchConfig
from bloonsim.match.events import EventLog
from bloonsim.rng import MinStdRand, RngStreams


@dataclass(slots=True)
class PowerTrackerState:
    """``PowerUseTracker`` (ES §9.1): ``Update: if elapsed < duration: elapsed += dt``; ready iff
    ``elapsed >= max(MaxCooldown - sum(reducers), MinCooldown)`` and ``uses < max_uses``; ``Use``: uses += 1,
    elapsed = 0. Initial ``elapsed = MaxCooldown * 0.5`` when HasInitialCooldown."""

    power: str
    max_uses: int
    uses: int = 0
    elapsed: float = 0.0  # float32


@dataclass(slots=True)
class PlayerState:
    """One player's ``CGameProfile`` (+ controller income timer)."""

    index: int
    loadout: Loadout
    cash: float  # float64
    income: float  # float64
    lives: int
    income_timer: float = 0.0  # float32 (CPlayerGameController+0x10); pays when >= GiveCashTimer, remainder carried
    #: profile+0x138 (float, ctor 1.0; only CGameProfile::SetIncomeMultiplier writes it). NOT GiveCashAmountModifier:
    #: that one scales the starting income (RulesInfo.initial_income; Battles TV trace 20261017_164552: 500 x 1.0)
    income_multiplier: float = 1.0
    game_time: float = 0.0  # float64 match clock (CGameProfile+0x28), advanced in PROFILE
    powers: list[PowerTrackerState] = field(default_factory=list)  # loadout order (hotkeys 5/6/7)
    global_power_lock: float = 0.0  # float32 profile+0x240 (= PowerGlobalCooldown on use; 0 in Boosts Only)
    send_unlock_reducers: int = 0  # the "N" list in CheckAvailability (bloon_sends.md); 0 normally
    game_over: bool = False
    #: last values received in a CGameNetTickMessage from the opponent (what this client's mirror knows; ES §1.3)
    synced_opponent_cash: float | None = None
    synced_opponent_income: float | None = None
    stats: dict[str, Any] = field(default_factory=dict)  # spent, sent eco, sends, pops, leaks ...
    #: float32 accumulator of the 2.0 s CGameNetTickMessage cadence (sender side; ES §1.3)  # [WS5]
    net_tick_timer: float = 0.0  # [WS5]
    #: last lives value received from the opponent (network event 9, ES §1.3); None before the first one  # [WS5]
    synced_opponent_lives: int | None = None  # [WS5]
    #: [verify2] last SetCursor position (side-local); CAircraftManager::Input applies it every frame to FollowPlayer
    #: aircraft (match.match.apply_cursor). None = no mouse input known
    cursor: tuple[float, float] | None = None
    #: [send-mirror] this player's sends on its own mirror of the opponent's field (``match.sends.queued_against``):
    #: per wave, in purchase order, how many ticks later its last bloon spawns on the receiver than on the mirror
    #: (the mirror runs it from its purchase, the receiver from its arrival; fixed at the purchase); trimmed to the
    #: waves the receiver still holds
    mirror_lag: list[int] = field(default_factory=list, metadata={"digest": "unless_default"})
    #: [limited] CGameProfile limited-tower map (+0x170): loadout tower -> placements left, from the tower files'
    #: LimitedAmount (STowerInfo +0x4c; CGame::LoadSetup @0x100215094); a placement uses one (UseLimitedTower
    #: @0x10024f07e), nothing gives one back (docs/simulator/ida/limited.md)
    limited: dict[str, int] = field(default_factory=dict, metadata={"digest": "unless_default"})

    #: a state pickled before a field was added gets that field's default (SideState.__setstate__)
    __setstate__ = SideState.__setstate__


@dataclass(slots=True)
class RoundTimer:
    """A ``CGameScreen`` round-start timer {threshold, elapsed, round} (ES §2.4). ``elapsed += dt`` each tick (float32);
    it fires when ``elapsed >= threshold and round > current``. The earliest timer for a round wins."""

    threshold: float
    elapsed: float
    round: int
    reason: str  # "initial" | "host_complete" | "guest_complete" | "both_host_last" | "failsafe"


@dataclass(slots=True)
class RoundState:
    """Round scheduling, done by the host (``UnknownsConfig.host_slot``). Per-field round status lives in
    ``SideState.round``."""

    current: int = 0  # round started most recently (both fields)
    timers: list[RoundTimer] = field(default_factory=list)
    round_seed: int = 0  # seed sent with SHostStartingARound (freeplay); origin per UnknownsConfig.round_seed_source
    round_rng: MinStdRand = field(default_factory=MinStdRand)  # CRoundFactory MINSTD (both fields seeded alike)
    host_completed_at: float | None = None
    guest_completed_at: float | None = None  # when the guest's completion message reached the host
    round_started_at: float = 0.0


@dataclass(frozen=True, slots=True)
class NetMessage:
    """A cross-client message in flight. ``deliver_at`` is in match time; delivered in phase NETWORK."""

    deliver_at: float
    seq: int  # send order (tie-break)
    sender: int
    kind: str  # "sent_wave" | "bloon_boost" | "round_complete" | "net_tick" | ...
    payload: dict[str, Any] = field(default_factory=dict)
    #: tick during which it was posted; a message is never delivered in its posting tick  # [WS5]
    posted_tick: int = -1  # [WS5]


@dataclass(frozen=True, slots=True)
class MatchResult:
    winner: int | None  # None = draw / limit without a loser
    reason: str  # "lives" | "limit" | "both_dead" | "aborted"
    tick: int
    round: int


@dataclass(slots=True)
class MatchState:
    config: MatchConfig
    players: list[PlayerState]
    sides: list[SideState]
    rng: RngStreams
    tick: int = 0
    round: RoundState = field(default_factory=RoundState)
    ids: IdAllocator = field(default_factory=IdAllocator)
    pending_actions: list[StampedAction] = field(default_factory=list)  # sorted by (tick, player, seq)
    action_seq: int = 0
    action_results: list[ActionResult] = field(default_factory=list)  # since the last observation per player
    network: list[NetMessage] = field(default_factory=list)  # in flight, sorted by (deliver_at, seq)
    net_seq: int = 0
    events: EventLog = field(default_factory=EventLog)
    result: MatchResult | None = None
    #: once-per-match reporting memory: {"unknown": {...}, "unimplemented": {...}} (sets: membership only)
    reported: dict[str, set[str]] = field(default_factory=dict)
    #: data fingerprint the state was built with (snapshots refuse a different GameData)
    data_fingerprint: str = ""

    def opponent(self, player: int) -> int:
        return 1 - player

    @property
    def time(self) -> float:
        """Match time in seconds (host profile clock; both clocks advance identically in the sim)."""
        return self.players[0].game_time
