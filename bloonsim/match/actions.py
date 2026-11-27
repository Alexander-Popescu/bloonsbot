"""The one action API shared by the human UI, the bot and scripted AIs.  [WS0 contract]

All coordinates are side-local map px of the acting player's own side (240x320). Actions are validated and applied
by ``match.match`` (WS5) in phase APPLY_ACTIONS of the tick they are stamped for. Invalid actions are rejected
with a :class:`RejectReason` and have no effect.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Any, Union


@dataclass(frozen=True, slots=True)
class PlaceTower:
    tower: str  # TypeName from the player's loadout
    x: float
    y: float
    #: [seeds] A mirror field only (``MatchConfig.spectator``, or [client] the other field of
    #: ``MatchConfig.local_slot``): the owner's tower RNG carried by the ``SOpponentBuiltATower`` message (network
    #: event 15, ``seed``): ``HandleEvent(15)`` @0x10021c3dc sets ``tower+0x330`` to it (mod 2^31-1, 0 -> 1); the
    #: sub-objects get the copy. None = the sim's own seed (``engine.towers.create_tower``). Replay extractor v6.
    #: Digested only when set (the ``UpgradeTower.rng_state`` precedent).
    rng_state: int | None = field(default=None, metadata={"digest": "unless_default"})


@dataclass(frozen=True, slots=True)
class UpgradeTower:
    tower_id: int
    path: int  # 0 = path 1, 1 = path 2
    #: [spectator] A mirror field only (``MatchConfig.spectator``, or [client] the other field of
    #: ``MatchConfig.local_slot``): the owner's tower RNG carried by the ``SOpponentUpgradedATower``
    #: message (network event 17, +0x14). A mirror does not step its RNG on an upgrade (``CGame::HandleEvent(
    #: CTowerUpgradedEvent)`` @0x100218911 returns on +0xe10 != 0); the event-17 handler sets ``tower+0x330`` to this
    #: value (mod 2^31-1, 0 -> 1) and copies it to the +0x128 sub-objects (0x10021ce6c-0x10021ced9). None = keep.
    #: Digested only when set (state digests / goldens of authoritative matches are unchanged).
    rng_state: int | None = field(default=None, metadata={"digest": "unless_default"})


@dataclass(frozen=True, slots=True)
class SellTower:
    tower_id: int


@dataclass(frozen=True, slots=True)
class SetTargeting:
    tower_id: int
    mode: str  # one of the tower's AvailableTargetModes / data modes


@dataclass(frozen=True, slots=True)
class SetAimPoint:
    """Ground target for ManualActive towers (Mortar) / pointer direction for ManualPassive (Dartling)."""

    tower_id: int
    x: float
    y: float


@dataclass(frozen=True, slots=True)
class UseAbility:
    tower_id: int
    slot: int | None = None  # None = the tower's first ability slot
    #: [WS9] target tower of a tower-targeted ability (Engineer Overclock: the TowerTargetScreen pick)
    target_tower_id: int | None = None


@dataclass(frozen=True, slots=True)
class TowerCommand:
    """Tower-specific UI commands (heli flight mode, redeploy, ...); ``command`` names are defined by WS4."""

    tower_id: int
    command: str
    args: tuple[Any, ...] = ()
    #: [redeploy] ``redeploy x y``: the tower the Chinook picks up (engine.subtowers.tower_command)
    target_tower_id: int | None = field(default=None, metadata={"digest": "unless_default"})


@dataclass(frozen=True, slots=True)
class SendBloons:
    bloonset: str  # BloonSetDef.name, e.g. "RedGroup1"
    camo: bool = False
    regrow: bool = False
    #: [send-split] A recorded send replayed (``players.pro`` rule (k)): the wave is bought in the tick the action is
    #: applied (the sender's click) and enters the receiver's queue in the NETWORK phase ``transit_ticks`` ticks later
    #: (>= 1: the record's arrival on the receiver's clock), instead of one ``UnknownsConfig.network_latency_s``
    #: later. The sender's queue test counts the receiver's queue as it will be at that arrival
    #: (``match.sends.queued_against``). None = the network latency (every live / bot send). Digested only when set.
    transit_ticks: int | None = field(default=None, metadata={"digest": "unless_default"})


@dataclass(frozen=True, slots=True)
class ActivatePower:
    power: str  # PowerDef.type_name from the loadout
    x: float | None = None  # placement position for PlacementMode "Tower" (e.g. Red Hot Spikes)
    y: float | None = None
    target_tower_id: int | None = None  # PlacementMode "TargetTower"
    #: [send-split] A recorded cross-field power replayed (``players.pro`` rule (k)): activated in the tick the action
    #: is applied (the sender's click); its message reaches the other field ``transit_ticks`` ticks later (the
    #: record's arrival on the receiver's clock) instead of one network latency later. None = the network latency.
    transit_ticks: int | None = field(default=None, metadata={"digest": "unless_default"})


@dataclass(frozen=True, slots=True)
class CollectAt:
    """Pointer collection of pickups (bananas) at a point on the player's own side."""

    x: float
    y: float


@dataclass(frozen=True, slots=True)
class CollectIds:
    """[collects] A recorded pickup event replayed (replay event 31, ``players.pro``): the player's own uncollected
    pickups with these sim ids are collected, as the game's listed collectables were. Not a UI input."""

    ids: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class HoverCollect:
    """[tv2-farm] The mouse cursor over the player's own field at (x, y) this tick (mouse input mode): one
    ``CCollectCollectableTask`` (``CGameHudScreen::CollectableInput`` @0x10056b846, input mode 1) claims the first
    uncollected pickup within 20, pulls it toward the cursor at 600/s and collects it on arrival
    (engine.collectables.hover_collect). The cursor of the player's running pulls moves to (x, y) too."""

    x: float
    y: float
    #: [exact] False: a cursor sample with no new pull (only the running pulls follow it): the trace derivation's
    #: pull-end samples (bottomless_pit trace 014307 t10200)
    claim: bool = field(default=True, metadata={"digest": "unless_default"})


@dataclass(frozen=True, slots=True)
class WithdrawBank:
    tower_id: int


@dataclass(frozen=True, slots=True)
class SandboxSpawn:
    """[sandbox] Sandbox only (``MatchConfig.sandbox``): one bloon of type ``bloon`` on the player's own track, free,
    as the Sandbox HUD's bloon buttons (``CSandboxHud::SendBloons`` @0x10035a4fa: Camo / Regen statuses when the
    toggles are on, then ``CBloonManager::Add(b, sent=true)``). Rejected (UNSUPPORTED) in normal matches."""

    bloon: str  # bloon TypeName, e.g. "Red", "MOAB"
    camo: bool = False
    regrow: bool = False


@dataclass(frozen=True, slots=True)
class SetCursor:
    """[verify2] The player's mouse cursor (side-local). ``CAircraftManager::Input`` @0x100101ebc runs every frame
    before the step: with a mouse as primary input, each of the player's aircraft in FollowPlayer (+0x340 == 4) gets
    ``SetMovementTarget(cursor)`` @0x10029fe76. The cursor stays until the next SetCursor."""

    x: float
    y: float


@dataclass(frozen=True, slots=True)
class SandboxStartRound:
    """[sandbox] The Sandbox HUD's start-round button (``CSandboxHud::StartSandboxRound`` @0x10035b988 ->
    ``CGameScreen::StartSandboxRound`` @0x1004de036 -> ``CRoundManager::StartRound(round)`` @0x100157070) on the
    player's own field only: the round's waves are loaded, the round is active with its spawn window and a
    CRoundStartedEvent is sent. Unlike a normal round start there is no fail-safe timer, no round reseed and no tower
    reseed, and a completed sandbox round never schedules the next one. ``round`` is the HUD's text field (1..99)."""

    round: int


@dataclass(frozen=True, slots=True)
class HostStartRound:
    """[spectator] ``MatchConfig.spectator`` only: round ``round`` starts on both fields in this tick's
    ROUND_START_TIMERS phase, as the spectator's own round timer (added by an ``SHostStartingARound``) firing:
    ``CGameScreen::StartRound`` @0x1004d2c58 runs ``CRoundManager::StartNextRound`` on both games and, with
    +0x1070 != 0, skips the fail-safe timer, the round seed and ReSeedTowers (0x1004d2ca1-0x1004d2cb4). The
    counterpart of :class:`SandboxStartRound` for a spectating trace (derived from the same round record). A start for
    a round that already started is a no-op (the earliest timer wins)."""

    round: int


@dataclass(frozen=True, slots=True)
class HostRoundScheduled:
    """[spectator] ``MatchConfig.spectator`` only: an ``SHostStartingARound`` (network event 13) arrives.
    ``CGameScreen::HandleHostStartingARound`` @0x1004dbd36 calls ``ReSeedTowers`` (@0x1004dbe0f, every arrival when
    +0x1070 != 0: both fields, one shared sequence, slot 0's towers first, ES §7.2), then adds a round timer
    (``AddTimer`` @0x1004d2ade keeps it only if it fires before an existing timer for that round). On a spectator the
    timer is not modelled (``threshold`` None): the round start comes from :class:`HostStartRound` and ``round`` is
    informational. [client] On a guest client (``MatchConfig.local_slot`` != the host slot) ``threshold`` is the
    recorded timer's threshold, ``max(0.0001, hostTime - myGameTime)`` as the guest converted it
    (``HandleHostStartingARound`` @0x1004dbe14): the sim adds that timer (``match.rounds.message_timer``) and the
    round starts when it fires, so the round-start ticks and the ``timers`` section are reproduced from the messages
    (session P: every one of the 17 round starts, ROADMAP A5)."""

    round: int = 0
    threshold: float | None = None
    #: [seeds] the message's round-factory seed (event 13 ``seed``, ``CRoundFactory::Seed``): on arrival the sim's
    #: ``RoundState.round_seed`` becomes it, so the next round (and its freeplay generation / bloon adjustments) is
    #: generated from the host's seed instead of the sim's own draw (a spectator's ``start_round(host=False)`` sets
    #: no seed of its own). None = keep. Replay extractor v6. Digested only when set.
    seed: int | None = field(default=None, metadata={"digest": "unless_default"})


@dataclass(frozen=True, slots=True)
class OpponentRoundComplete:
    """[client-rc] A host client only (``MatchConfig.local_slot`` == the host slot, with
    ``MatchConfig.recorded_opponent_rounds``): the guest's ``SOpponentRoundComplete`` for ``round`` arrives
    (``match.rounds.handle_round_complete``: +4.0 s timer, and the guest counts as done for the host's +2.0 s). The
    guest's own field is not the host's mirror of it (the mirror runs the guest's commands one transit late), so the
    arrival is read from the recorded timer list instead of the mirror's clear: riverside trace 172851, the guest's
    round-5 message arrives at 6350 while the host's mirror of that field clears only at 6412; frozen_river 003502,
    round 1: arrival 1148, mirror clear 1150. Played by the guest's player."""

    round: int


@dataclass(frozen=True, slots=True)
class SetLives:
    """[spectator] A mirror field only (``MatchConfig.spectator``, or [client] the other field of
    ``MatchConfig.local_slot``): network event 9 for the acting player's field
    (``CNetworkGameController::HandleEvent<9>`` @0x10021d242 sets profile+0xbc and +0xc4 to the value; no game-over
    check). A mirror's lives change only this way (``CGame::ApplyPlayerDamage`` returns at 0x100216e95 on type 1)."""

    lives: int


@dataclass(frozen=True, slots=True)
class GameOver:
    """[client] A mirror field only: the opponent's client ended the match (his lives reached 0 there, or he left) and
    its message set the game over on ours (frame ``over2``): the acting (mirror) player loses at once. Its mirror lives
    need not be 0 (bottomless_pit trace 014307: mirror lives 5 at t13044, ``over2`` at t13045)."""


@dataclass(frozen=True, slots=True)
class SameFrame:
    """[draw] A trace replay only: this tick runs in the same render frame (``CApp::DrawView``) as the previous one,
    so no ``CWeapon::Draw`` @0x10036d4ae runs between them and a weapon sprite keeps the angle of the last draw
    (``engine.weapons.draw_weapon_sprites``). Live, every tick is preceded by a draw."""


@dataclass(frozen=True, slots=True)
class SetCash:
    """[spectator] A mirror field only (``MatchConfig.spectator``, or [client] the other field of
    ``MatchConfig.local_slot``): the acting player's (mirror) cash, and income when given, are set to
    the values the trace recorded (a client's mirror: the 2 s ``CGameNetTickMessage`` copies, ES §1.3). A mirror's profile cash is a network copy: it is not debited when the
    owner's purchase arrives (Battles TV trace btdb_20261017_163720: Apprentice upgrade seen at tick 3368, cash
    1220 -> 20 only at 3390; the placement at 591 is debited at 611, the upgrade at 2183 already at 2182), so the
    sim's ledger is re-synchronised from the recording (``trace.inputs.derive_actions``)."""

    cash: float
    income: float | None = None


@dataclass(frozen=True, slots=True)
class RemoveBloon:
    """[spectator] MIRROR-ONLY (``MatchConfig.spectator``, or [client] the other field of ``MatchConfig.local_slot``):
    a bloon of type ``bloon`` at track distance
    ``distance`` (its value at the start of the tick) on the acting player's field is deleted without popping, no
    children, no leak: ``CGame::HandleDeclaredEmptyRegions`` @0x100218e9e (ES §1.3), the owner telling the mirror
    that a region of its track is empty. Not modelled as regions: a spectating trace shows the bloons that vanished
    (``trace.inputs.derive_actions``) and the sim removes the matching one (same type, nearest distance within
    :data:`REMOVE_BLOON_TOL`); rejected when none matches."""

    bloon: str
    distance: float


#: [spectator] RemoveBloon: largest |sim distance - recorded distance| of the bloon it removes
REMOVE_BLOON_TOL = 0.5


Action = Union[PlaceTower, UpgradeTower, SellTower, SetTargeting, SetAimPoint, UseAbility, TowerCommand,
               SendBloons, ActivatePower, CollectAt, HoverCollect, WithdrawBank, SandboxSpawn, SandboxStartRound,
               SetCursor, HostStartRound, HostRoundScheduled, SetLives, SetCash, RemoveBloon, CollectIds,
               OpponentRoundComplete, GameOver, SameFrame]

ACTION_TYPES: tuple[type, ...] = (PlaceTower, UpgradeTower, SellTower, SetTargeting, SetAimPoint, UseAbility,
                                  TowerCommand, SendBloons, ActivatePower, CollectAt, HoverCollect, WithdrawBank,
                                  SandboxSpawn, SandboxStartRound, SetCursor, HostStartRound, HostRoundScheduled,
                                  SetLives, SetCash, RemoveBloon, CollectIds, OpponentRoundComplete, GameOver,
                                  SameFrame)


class RejectReason(enum.Enum):
    INSUFFICIENT_CASH = "insufficient_cash"
    INVALID_PLACEMENT = "invalid_placement"
    NOT_IN_LOADOUT = "not_in_loadout"
    NO_SUCH_TOWER = "no_such_tower"
    NOT_OWNER = "not_owner"
    MAX_TIER = "max_tier"
    ILLEGAL_CROSSPATH = "illegal_crosspath"
    UPGRADE_LOCKED = "upgrade_locked"  # mode MaxUpgradePath / sabotage
    SELL_BLOCKED = "sell_blocked"  # Sell Freeze
    INVALID_TARGET_MODE = "invalid_target_mode"
    NO_ABILITY = "no_ability"
    ABILITY_NOT_READY = "ability_not_ready"
    ABILITIES_BLOCKED = "abilities_blocked"
    SEND_LOCKED = "send_locked"  # unlock round not reached
    MODIFIER_LOCKED = "modifier_locked"  # camo / regrow not unlocked yet (MOAB-class sends accept them, no effect)
    QUEUE_FULL = "queue_full"
    POWER_NO_USES = "power_no_uses"
    POWER_NOT_READY = "power_not_ready"
    POWER_LOCKED = "power_locked"  # global cooldown / Power Lock
    POWER_INVALID_TARGET = "power_invalid_target"
    MATCH_OVER = "match_over"
    UNSUPPORTED = "unsupported"  # recognized but not implemented yet
    UNKNOWN_SEND = "unknown_send"  # bloonset name not in GameData.sends  # [WS5]
    INVALID_ARGUMENT = "invalid_argument"  # malformed action (path index, past tick, ...)  # [WS5]
    LIMITED_TOWER = "limited_tower"  # [limited] no placement of a LimitedAmount tower left (PlayerState.limited)


@dataclass(frozen=True, slots=True)
class StampedAction:
    """An action scheduled for a tick. ``seq`` = submit order (tie-break within (tick, player))."""

    tick: int
    player: int
    seq: int
    action: Action


@dataclass(frozen=True, slots=True)
class ActionResult:
    tick: int
    player: int
    seq: int
    action: Action
    accepted: bool
    reason: RejectReason | None = None
    #: e.g. {"tower_id": 12} for PlaceTower, {"cost": 92.4} for SendBloons
    info: dict[str, Any] = field(default_factory=dict)
