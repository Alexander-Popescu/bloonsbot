"""Natural waves and the sent-wave queue of one field: the ROUND_SPAWNING phase.  [WS2]

Engine rules (ES §2.1 step 4, §8.3; research/rounds.md §2), all CONFIRMED:
* ``CRoundManager::Process``: ``CRound::Process``, then every natural wave of the current round (in parallel),
  then the **head** of the sent queue only. New bloons go to the back of the bloon vector. They do not move,
  and cannot be targeted, until the next tick.
* ``CBloonWave``: ``interval = duration / count``. Each tick: ``timer += dt``; ``mult`` = product of the
  wave's modifier ``IntervalMult``s. A modifier whose remaining time is < 0 is dropped, otherwise its
  remaining time drops by dt. ``if timer >= interval*mult``: spawn ONE bloon and ``timer -= interval*mult``.
  All float32.
  * Natural waves: ``timer = -eff_start``, ``duration = max(Duration, 0.1) * BloonSpawnTimeMul * BloonSpawnGapMul``
    (multipliers applied at parse time) -> bloon i at ``eff_start + i*interval``.
  * Sent waves: ``timer = -Interval``, ``duration = Quantity*Interval``, **no** time multipliers -> bloon k
    (1-based) at about ``(k+1)*Interval`` after the wave becomes head. When the head finishes, it is deleted;
    the next wave becomes head and starts ticking on the **next** tick.
* ``SpawnBloon``: decrement the count, build the bloon, add Camo/Regen if flagged, add the Freeplay status when
  round > TargetRound, then ``engine.bloons.add_bloon(sent=...)``.
* A field holds at most ``SEND_QUEUE_SIZE`` (5) waiting sent waves (``IsBloonSendQueueFull``).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.data.rounds import RoundDef
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.state import SideState
    from bloonsim.match.state import MatchState


@dataclass(slots=True)
class WaveModifier:
    """(IntervalMult, RemainingTime, id) copied from a spawn modifier into a sent wave (ES §8.1, §9.3)."""

    modifier_id: int
    interval_multiplier: float
    remaining: float  # float32


@dataclass(slots=True)
class WaveRuntime:
    bloon: str
    remaining_count: int
    interval: float  # float32 duration / count
    timer: float  # float32; starts at -eff_start (natural) or -Interval (sent)
    camo: bool = False
    regrow: bool = False
    sent: bool = False
    modifiers: list[WaveModifier] = field(default_factory=list)
    #: sent waves: the bloonset name and attacker, for events/observations
    bloonset: str = ""
    sender: int | None = None

    @property
    def finished(self) -> bool:
        return self.remaining_count <= 0


@dataclass(slots=True)
class SideSpawnerState:
    natural_waves: list[WaveRuntime] = field(default_factory=list)  # current round
    #: Sent queue (``rm+0x48``). Index 0 is the head: it is spawning, or starts ticking next tick if just promoted.
    send_queue: list[WaveRuntime] = field(default_factory=list)
    head_starts_next_tick: bool = False


def load_round(side: "SideState", gd: "GameData", ctx: "StepContext", rnd: "RoundDef") -> None:
    """Start-of-round: build the natural WaveRuntimes (parse-time multipliers) and set the round's spawn window."""
    raise NotImplementedError("WS2")


def has_finished_spawning(side: "SideState") -> bool:
    """``CRoundManager::HasRoundFinishedSpawning``: every natural wave spawned all its bloons."""
    raise NotImplementedError("WS2")


def is_send_queue_full(side: "SideState") -> bool:
    raise NotImplementedError("WS2")


def enqueue_sent_wave(side: "SideState", gd: "GameData", ctx: "StepContext", bloonset: str, *, camo: bool,
                      regrow: bool, sender: int) -> bool:
    """``SendBloonWave`` on the receiving field (called when the network message arrives). Copies the field's
    alive PlayerSent spawn modifiers as WaveModifiers. Returns False if the queue is full."""
    raise NotImplementedError("WS2")


def process_spawning(ms: "MatchState", gd: "GameData", ctx: "StepContext") -> None:
    """Phase ROUND_SPAWNING for field ``ctx.slot``."""
    raise NotImplementedError("WS2")
