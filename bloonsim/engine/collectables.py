"""Pickups (bananas, crates) and the Monkey Bank.  [WS4]

Sources: ES §6.4 (wins on conflicts) and research/towers/banana_farm.md.
* Farm timing: at round start the farm weapon resets its shots and sets ``CooldownTime = spawn window / MaxShots``
  (``SpreadCooldownOverRound`` default true), then enters cooldown. Shots therefore land at about window/MaxShots
  intervals plus wind-up ticks (handled by engine.weapons, WS3). A farm placed mid-round does the same from its
  placement time. A farm placed between rounds: ``UnknownsConfig.farm_between_rounds``.
* Each shot: ``RandomFire`` (range 120, random 0-2 s delay) spawns a Collectable. Value =
  ``trunc(lerp(MoneyRange, u) * CollectableIncomeMul)`` with ``u`` from the tower RNG. Collection pays
  ``trunc(Mod.CollectableMoney(value) * MoneyMultiplier)``.
* Collectables are live tasks (kind "collectable"): they move Forward at 250 u/s with SpeedDecay 0.95 per tick
  and KeepOnScreen, and expire after 15 s of real time unless collected (cash lost unless
  ``GivesCashWhenExpired``). Manual collection is a touch within CollectionRadius 50 of the current position.
* Bank: deposits (``Bank: true``) go to the bank balance. Interest ``InterestMultiplier`` per round, capped at
  ``MaxMoney``. ``FiresOnRoundEnd`` IncomeChange (+30/+80) runs at this field's round completion. Order and
  cumulativeness: UnknownsConfig.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from bloonsim.engine.tasks import register_live

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.engine.phases import StepContext
    from bloonsim.match.state import MatchState


@dataclass(slots=True)
class CollectableState:
    id: int
    owner_tower: int
    owner_player: int
    x: float  # float32
    y: float
    value: float  # cash (or lives) granted on collection, before MoneyMultiplier
    money_multiplier: float = 1.0
    gives_lives: bool = False
    elapsed: float = 0.0
    duration: float = 15.0
    collection_radius: float = 50.0
    speed: float = 0.0
    heading: float = 0.0
    kind: str = "collectable"
    alive: bool = True
    params: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class BankState:
    balance: float = 0.0
    max_money: float = 0.0
    interest_multiplier: float = 1.0


@register_live("collectable")
def process_collectable(side, gd, ctx, c) -> None:  # noqa: ANN001 - LiveProcessor signature
    """Move, decay speed, expire."""
    raise NotImplementedError("WS4")


def collect_at(ms: "MatchState", gd: "GameData", ctx: "StepContext", player: int, x: float, y: float) -> float:
    """Collect the player's pickups within their CollectionRadius of the point; returns the cash gained."""
    raise NotImplementedError("WS4")


def withdraw_bank(ms: "MatchState", gd: "GameData", ctx: "StepContext", player: int, tower_id: int) -> float:
    raise NotImplementedError("WS4")


def on_round_end(ms: "MatchState", gd: "GameData", ctx: "StepContext") -> None:
    """Round-end hook for field ``ctx.slot``: bank interest (order per UnknownsConfig.bank_interest_order)."""
    raise NotImplementedError("WS4")
