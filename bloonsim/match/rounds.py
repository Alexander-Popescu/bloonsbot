"""Round flow: start timers, round start on both fields, per-field completion, host scheduling.  [WS2]

Engine rules (ES §2.4; they correct research/economy_and_rules.md §6), CONFIRMED unless noted:

* **Round 1**: at match start each client adds a timer of ``InitialRoundDelay`` (6 s) for round 1. With float32
  accumulation it fires on tick 360.
* **ROUND_START_TIMERS** (``UpdateRoundStartTimer``, before both fields): every timer ``elapsed += dt``. When
  ``elapsed >= threshold`` and ``round > current``, start that round. Timers for already-started rounds are
  discarded, and the earliest timer for a round wins.
* **Start of round r** (``CGameScreen::StartRound``):
  * ``StartNextRound`` on **both** fields' round managers: load the waves (``engine.spawning.load_round``), set
    ``SideState.round`` (active, spawn window), and run ``phases.ROUND_START_HOOKS`` for each field.
  * The host reseeds every tower (``engine.towers.reseed_all_towers``) and seeds both round factories with the
    round seed (``RoundState.round_rng``; freeplay via ``engine.freeplay``).
  * The host adds the fail-safe timer ``window(r) + 10 + r``.
* **ROUND_END_CHECK** (per field, end of its CGame::Process): the field completes its round when the round is
  active, every natural wave finished spawning, the game is not over, and (``PauseBetweenRounds`` true) the
  natural-bloon list is empty (``SideState.round.natural_alive == 0``). Sent bloons and children never hold a
  round open. On completion:
  * emit ROUND_COMPLETED and run ``phases.ROUND_END_HOOKS`` for this field (the bank pays here, per field);
  * pattern modifier reset.
* **Scheduling by the host** (``UnknownsConfig.host_slot``, INFERRED slot 0):
  * host completes: timer +4.5 s; if the guest had already completed (its message arrived), also +2.0 s;
  * the guest's completion travels as a ``round_complete`` message (``match.network``): on arrival the host adds
    +4.0 s;
  * the fail-safe from the round start.
  So ``start(r+1) = min(hostDone+4.5, guestMsg+4.0, hostDone+2.0 if guest already done, start(r)+window+10+r)``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.data.rounds import RoundDef
    from bloonsim.engine.phases import StepContext
    from bloonsim.match.state import MatchState


def round_def(ms: "MatchState", gd: "GameData", round_index: int) -> "RoundDef":
    """File round, or the generated freeplay round for ``round_index`` (consumes the round RNG)."""
    raise NotImplementedError("WS2")


def schedule(ms: "MatchState", ctx: "StepContext", round_index: int, delay: float, reason: str) -> None:
    """Add a round-start timer (host side) and post ``host_start_round`` to the guest."""
    raise NotImplementedError("WS2")


def start_round(ms: "MatchState", gd: "GameData", ctx: "StepContext", round_index: int) -> None:
    raise NotImplementedError("WS2")


def process_round_start_timers(ms: "MatchState", gd: "GameData", ctx: "StepContext") -> None:
    """Phase ROUND_START_TIMERS (match level). On tick 0 it also creates the round-1 timer."""
    raise NotImplementedError("WS2")


def process_round_end_check(ms: "MatchState", gd: "GameData", ctx: "StepContext") -> None:
    """Phase ROUND_END_CHECK for field ``ctx.slot``."""
    raise NotImplementedError("WS2")
