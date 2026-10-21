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

Sim conventions (not engine facts; the real sender runs in the per-frame ``CPlayerGameController::Process``, so it
is not tick-exact in the game either):
* the net-tick timer is a float32 accumulator advanced in the INCOME phase, after the income payout of the same
  tick, so a net tick on a payout tick carries the post-payout cash;
* every lives change of the owner's field is posted as a ``lives`` message (network event 9).
"""

from __future__ import annotations

import enum
from typing import TYPE_CHECKING

from bloonsim.constants import NET_TICK_INTERVAL_S
from bloonsim.f32 import f32

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.engine.phases import StepContext
    from bloonsim.match.state import MatchState


class CashSource(enum.Enum):
    INCOME = "income"  # source 4 in CGameProfile::AddMoney
    SELL = "sell"
    COLLECTABLE = "collectable"
    BANK = "bank"
    POWER = "power"  # [pw-eco] eMoneySource 8 "Task" (CMoneyChangeTask, Cash Injection)
    POP = "pop"  # [pw-eco] eMoneySource 32 "PerPop" (CGrantCashPerPopTask, Rubber to Gold)
    OTHER = "other"
    PER_LEAK = "per_leak"  # [pw-eco] eMoneySource 64 "PerLeak" (CGiveCashForLeaksTask, Salted Wounds)


def _bump(stats: dict, key: str, amount: float) -> None:
    stats[key] = stats.get(key, 0) + amount


def add_cash(ms: "MatchState", ctx: "StepContext", player: int, amount: float, source: CashSource) -> float:
    """Add cash (float64, after per-source multipliers from active effects); return the amount added.

    Boosts Only has no power that scales a cash source (the sabotage/eco powers that do are not in the arena), so
    the multiplier is 1. A WS4 power that needs one adds it here."""
    from bloonsim.match.events import Event, EventKind

    p = ms.players[player]
    amount = float(amount)
    # [pw-sabotage] CGameProfile::AddMoney @0x10024e97e: amount * (double)GetMoneyMult(source) (Eco Nerf / Eco Choke)
    from bloonsim.engine.tasks.powers_sabotage import money_multiplier

    mult = money_multiplier(ms, player, source)
    if mult != 1.0:
        amount = amount * float(mult)
    p.cash += amount
    _bump(p.stats, f"cash_{source.value}", amount)
    if source is CashSource.INCOME:
        ctx.emit(Event(kind=EventKind.INCOME_PAID, tick=ctx.tick, player=player,
                       data={"amount": amount, "cash": p.cash}))
    else:
        ctx.emit(Event(kind=EventKind.CASH_CHANGED, tick=ctx.tick, player=player,
                       data={"amount": amount, "cash": p.cash, "source": source.value}))
    return amount


def cash_gated(ms: "MatchState", player: int | None = None) -> bool:
    """Whether purchases are refused for insufficient cash. Not in [sandbox] (the HUD tops cash up) nor on a mirror
    field ([spectator]: both fields; [client]: the other field of ``MatchConfig.local_slot``, given ``player``):
    mirrors apply the owner's purchases as they arrive over the network (the owner's client already checked its own
    cash), and a mirror's cash is a network copy that may be debited before the purchase message arrives (trace
    btdb_20261017_163720 tick 2182/2183) or long after it (3368/3390); the sim still debits, and ``SetCash``
    re-synchronises it from the recording."""
    from bloonsim.match.client import is_mirror

    if ms.config.sandbox or getattr(ms.config, "spectator", False):
        return False
    return player is None or not is_mirror(ms.config, player)


def spend(ms: "MatchState", ctx: "StepContext", player: int, amount: float) -> bool:
    """Deduct ``amount`` if ``amount <= cash``; False otherwise. [sandbox] / [spectator] / a [client] mirror: always
    deducts (cash may go negative; :func:`cash_gated`)."""
    p = ms.players[player]
    amount = float(amount)
    if not amount <= p.cash and cash_gated(ms, player):
        return False
    p.cash -= amount
    _bump(p.stats, "spent", amount)
    return True


def clamp_income(gd: "GameData", income: float) -> float:
    """``CGameProfile::UpdateIncome`` clamp: ``>= MinGiveCashAmount``; ``<= MaxGiveCashAmount`` only if it is > 0."""
    r = gd.rules
    income = max(income, float(r.min_give_cash_amount))
    if r.max_give_cash_amount > 0:
        income = min(income, float(r.max_give_cash_amount))
    return income


def update_income(ms: "MatchState", gd: "GameData", ctx: "StepContext", player: int, delta: float) -> None:
    from bloonsim.match.events import Event, EventKind

    p = ms.players[player]
    before = p.income
    p.income = clamp_income(gd, p.income + float(delta))
    _bump(p.stats, "income_delta", p.income - before)
    ctx.emit(Event(kind=EventKind.INCOME_CHANGED, tick=ctx.tick, player=player,
                   data={"delta": float(delta), "income": p.income}))


def lose_lives(ms: "MatchState", ctx: "StepContext", player: int, amount: int) -> None:
    """The owner of a field loses ``amount`` lives (``CGameProfile::AddHealth(-RBE)``). At <= 0 the player's game is
    over (``game_over``; END_CHECK builds the MatchResult). The new total is posted to the opponent (event 9)."""
    from bloonsim.match.events import Event, EventKind
    from bloonsim.match import network
    from bloonsim.match.client import is_mirror

    if is_mirror(ms.config, player):
        # [spectator] CGame::ApplyPlayerDamage @0x100216e76 returns at once on a mirror (type 1, 0x100216e95): no lives
        # lost, no game over, no event 9; a mirror's lives come from SetLives (event 9 of the owner's client).
        # [client] session P: the mirror's (slot 0) lives drop only at the owner's events (149 at 14071, ...)
        return
    p = ms.players[player]
    p.lives -= int(amount)
    _bump(p.stats, "lives_lost", int(amount))
    if p.lives <= 0:
        p.lives = 0  # [WS9] CGame::ApplyPlayerDamage 0x100216f87-0x100216fd3 sets lives to 0 at <= 0
        # [sandbox] no CLostGameEvent when CGameRules SandboxGame (+0x3b8) == 1 (0x100216fe5-0x100216ff9)
        p.game_over = not ms.config.sandbox
    ctx.emit(Event(kind=EventKind.LIVES_LOST, tick=ctx.tick, player=player, side=player,
                   data={"amount": int(amount), "lives": p.lives}))
    network.post(ms, ctx, player, "lives", {"lives": p.lives})


def give_lives(ms: "MatchState", gd: "GameData", ctx: "StepContext", player: int, amount: int, limit: bool) -> int:
    """[WS9] ``CGame::HandleEvent(CGiveLivesEvent*)`` @0x100217dd0 (CONFIRMED). Nothing once the game is over
    (+0xe16) or on a mirror (+0xe10 != 0). With the event's limit flag (Collectable ``LimitHealth``) and
    ``lives + n > HealthLimit`` (unsigned compare, 0x100217e3f) ``n = HealthLimit - lives``: may be negative when the
    player is already above the limit. ``CGameProfile::AddHealth`` @0x100247fa4 turns ``n >= 1001`` into -2
    (anti-cheat). Then network event 9 with the new total. Returns the lives added."""
    from bloonsim.match.events import Event, EventKind
    from bloonsim.match import network
    from bloonsim.match.client import is_mirror

    p = ms.players[player]
    if p.game_over or is_mirror(ms.config, player):  # a mirror field (+0xe10 != 0, 0x100217df1)
        return 0
    n = int(amount)
    if limit:
        cap = int(gd.rules.health_limit) & 0xFFFFFFFF
        if ((int(p.lives) + n) & 0xFFFFFFFF) > cap:
            n = cap - int(p.lives)
    if n >= 0x3E9:
        n = -2
    p.lives += n
    ctx.emit(Event(kind=EventKind.LIVES_GAINED, tick=ctx.tick, player=player, side=player,
                   data={"amount": n, "lives": p.lives}))
    network.post(ms, ctx, player, "lives", {"lives": p.lives})
    return n


def process_income(ms: "MatchState", gd: "GameData", ctx: "StepContext") -> None:
    """Phase INCOME for player ``ctx.slot`` (also posts the 2.0 s ``net_tick``)."""
    from bloonsim.match import network

    assert ctx.slot is not None
    p = ms.players[ctx.slot]
    if p.game_over:  # FixedProcess stops at game over (+0xe15/+0xe16)
        return
    period = f32(gd.rules.give_cash_timer)
    p.income_timer = f32(p.income_timer + ctx.dt)
    if p.income_timer >= period:
        p.income_timer = f32(p.income_timer - period)
        # CGameProfile::CalculateIncome = income (double) x float multiplier (profile+0x138)
        add_cash(ms, ctx, ctx.slot, p.income * p.income_multiplier, CashSource.INCOME)
        # [pw-eco] then CCashBonusGiven (FixedProcess 0x100223374-0x100223395): Eco Amplifier's CIncomeOverTimeTask
        from bloonsim.engine.tasks.powers_economy import on_cash_bonus_given

        on_cash_bonus_given(ms, gd, ctx, ctx.slot)
    p.net_tick_timer = f32(p.net_tick_timer + ctx.dt)
    if p.net_tick_timer >= f32(NET_TICK_INTERVAL_S):
        p.net_tick_timer = f32(p.net_tick_timer - f32(NET_TICK_INTERVAL_S))
        network.post(ms, ctx, ctx.slot, "net_tick",
                     {"cash": p.cash, "income": p.income, "game_time": p.game_time, "round": ms.round.current})
