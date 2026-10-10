"""Buying sends (ES §8.1-8.2; research/bloon_sends.md).  [WS5]

``CBloonSpawningScreen::SendBloons`` on the sender's client:
1. Refuse if the target's queue is full. The real client checks its *mirror* of the opponent's queue; the sim
   approximates it per ``UnknownsConfig.sender_queue_check``.
2. Require ``cost <= cash``.
3. ``RemoveMoney(cost)`` and ``UpdateIncome(eco)`` on the sender, immediately.
4. Post a ``sent_wave`` message (``match.network``). It enters the receiver's authoritative queue one network
   latency later (``engine.spawning.enqueue_sent_wave``). No ``BloonSpawnTimeMul``/``GapMul`` is applied to sends.

* cost = ``Cost * prod(general cost factors) * (camo ? CamoCostMod * prod(camo factors) : 1)
  * (regrow ? RegenCostMod * prod(regrow factors) : 1)``. Camo/regrow are not offered for MOAB-class. Costs are
  floats (camo BlueGroup1 = 92.4).
* eco = ``IncomeChange * BloonSpawnIncomeMul * (MonkeyTown: x(1 + m) if > 0 else x(1 - m)) * power factors``;
  camo/regrow don't change it.
* unlocked iff ``round >= max(0, trunc((UnlockRound + offset) * mult) - N)``. Camo needs CamoUnlockRound and regrow
  needs RegenUnlockRound (offset: ``UnknownsConfig.camo_regrow_unlock_offset_applies``).
* Bloon Boost does **not** attach to the purchase. It acts on the receiving field when the bloons spawn
  (``engine.bloons.add_bloon``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.engine.phases import StepContext
    from bloonsim.match.actions import ActionResult, SendBloons
    from bloonsim.match.state import MatchState


@dataclass(frozen=True, slots=True)
class SendQuote:
    bloonset: str
    camo: bool
    regrow: bool
    cost: float
    income_change: float
    unlocked: bool
    modifiers_allowed: bool  # camo/regrow allowed for this send at this round


def quote(ms: "MatchState", gd: "GameData", player: int, bloonset: str, camo: bool, regrow: bool) -> SendQuote:
    """Price/eco/unlock of a send for ``player`` right now (also used by observations and the UI)."""
    raise NotImplementedError("WS5")


def buy_send(ms: "MatchState", gd: "GameData", ctx: "StepContext", player: int, action: "SendBloons",
             seq: int) -> "ActionResult":
    """Validate, charge, change income, post the ``sent_wave`` message to the opponent."""
    raise NotImplementedError("WS5")
