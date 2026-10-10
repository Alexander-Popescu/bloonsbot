"""Cash, income, lives.  [WS5]

Engine rules (ES §2.3, §1.3, §10; research/economy_and_rules.md §3-5):
* INCOME phase (``CPlayerGameController::FixedProcess``), after that slot's ``CGame::Process``, every tick from
  match start until game over: ``timer(float32) += dt``; if ``timer >= GiveCashTimer``: ``timer -= GiveCashTimer``
  (the remainder carries) and ``AddMoney(income * multiplier, source 4)``. Cash and income are float64. With
  float32 accumulation the payouts fall on ticks 360, 720, 1080, ...
* ``update_income(delta)``: ``income += delta``; clamp to ``>= MinGiveCashAmount`` and, only when
  ``MaxGiveCashAmount > 0``, to ``<=`` it. No decay. No cash per pop in Assault (``CanEarnMoney`` false).
* Lives (int) belong to the field's owner. A leak on the owner's authoritative field costs the file RBE; the
  game ends for that player at <= 0 (``CLostGameEvent``, synchronous).
* Network: every ``NET_TICK_INTERVAL_S`` (2.0 s) each player's cash and income are posted as ``net_tick``, which
  feeds the opponent's ``synced_opponent_cash/income`` (what the opponent's mirror knows).
* Cash sources are tagged (``CashSource``) because sabotage powers act per source.
"""

from __future__ import annotations

import enum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.engine.phases import StepContext
    from bloonsim.match.state import MatchState


class CashSource(enum.Enum):
    INCOME = "income"  # source 4 in CGameProfile::AddMoney
    SELL = "sell"
    COLLECTABLE = "collectable"
    BANK = "bank"
    POWER = "power"
    POP = "pop"
    OTHER = "other"


def add_cash(ms: "MatchState", ctx: "StepContext", player: int, amount: float, source: CashSource) -> float:
    """Add cash (float64, after per-source multipliers from active effects); return the amount added."""
    raise NotImplementedError("WS5")


def spend(ms: "MatchState", ctx: "StepContext", player: int, amount: float) -> bool:
    """Deduct ``amount`` if ``amount <= cash``; False otherwise."""
    raise NotImplementedError("WS5")


def update_income(ms: "MatchState", gd: "GameData", ctx: "StepContext", player: int, delta: float) -> None:
    raise NotImplementedError("WS5")


def lose_lives(ms: "MatchState", ctx: "StepContext", player: int, amount: int) -> None:
    """The owner of a field loses ``amount`` lives (``CGameProfile::AddHealth(-RBE)``). At <= 0 the player's game is
    over (``game_over``; END_CHECK builds the MatchResult).

    Wave-1 seam default (so WS2 can test leaks): subtract, set game_over at <= 0, and emit LIVES_LOST."""
    from bloonsim.match.events import Event, EventKind

    p = ms.players[player]
    p.lives -= amount
    if p.lives <= 0:
        p.game_over = True
    ctx.emit(Event(kind=EventKind.LIVES_LOST, tick=ctx.tick, player=player, side=player,
                   data={"amount": amount, "lives": p.lives}))


def process_income(ms: "MatchState", gd: "GameData", ctx: "StepContext") -> None:
    """Phase INCOME for player ``ctx.slot`` (also posts the 2.0 s ``net_tick``)."""
    raise NotImplementedError("WS5")
