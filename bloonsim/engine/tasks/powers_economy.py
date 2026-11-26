"""Economy power task handlers (power category ``Economy``).  [pw-eco]

Data: ``PowerDefinitions/EconomyPower_*.power`` (all ``InstantUse``; ``TargetingSide: Self`` except Salted Wounds,
``Opponent``) and ``WeaponDefinitions/EconomyPower/*.weapon``. Every weapon starts with a cosmetic full-screen
``Effect``. Semantics come from the macOS 6.24 binary (``game_data/bin/BTDB-Steam``); addresses below. Per-power
table: docs/simulator/powers/economy.md.

Task types (the system pointers ``task+0x170`` are the caster's game for Self powers: round = ``CRoundManager+0x28``
(``SideState.round.round``), profile = ``PlayerState``):

* ``IncomeChange`` with ``MoneyPerRound`` / ``CopyOpponentsEco`` (Eco Boost family, Dual Eco Boost, Copy Eco):
  :func:`eco_income_change`, called from ``engine.tasks.special.income_change``.
* ``MoneyChange`` (Cash Injection): :func:`money_change`.
* ``IncomeOverTime`` (Eco Amplifier): :func:`income_over_time` + live kind ``income_over_time`` + the
  ``CCashBonusGiven`` hook :func:`on_cash_bonus_given` (``match.economy.process_income``).
* ``GrantCashPerPop`` (Rubber to Gold): :func:`grant_cash_per_pop` + live kind ``cash_per_pop`` + the
  ``CBloonPoppedEvent`` hook :func:`on_bloon_popped` (``engine.bloons._pop``).
* ``GiveCashForLeaks`` (Salted Wounds): :func:`give_cash_for_leaks` + live kind ``cash_for_leaks`` + the
  ``CBloonEscapedEvent`` hook :func:`on_bloon_escaped` (``engine.bloons._leak``) + net kind ``opponent_bloon_leaks``
  (network event 63, ``SOpponentBloonLeaks``).
* ``TowerModifier.RoundDuration`` (Better Soil, Fertile Soil, Dual Eco Boost): :func:`attach_round_duration` (called
  by ``engine.modifiers.fire_tower_modifier``) + live kind ``tower_modifier_round_duration``.
* ``WeaponBurstFire`` (Genetically Enhanced Crops): :func:`weapon_burst_fire`.
* ``ApplyBloonSpawnModifier`` ``BloonCostMultiplier`` / ``IncomeNegativeMultiplier`` (Budget Bloons): the modifier
  lands in the caster's own bloon manager (``engine.tasks.powers``); ``match.sends.quote`` reads it (ES §8.1).

Cash sources (``eMoneySource`` bit, ``ToString`` @0x10024709c over the strings at 0x100b4986b: 1 Debug, 2 SellTower,
4 IncomeTick, 8 Task, 16 Tax, 32 PerPop, 64 PerLeak, 128 FarmCollectable, 256 PerRound, 512 Tutorial):
MoneyChange pays source 8 (``CashSource.POWER``), GrantCashPerPop 32 (``CashSource.POP``), GiveCashForLeaks 64
(``CashSource.PER_LEAK``). ``CGameProfile::AddMoney`` @0x10024e97e multiplies by ``GetMoneyMult(source)`` (the
sabotage ``AddCashMult`` entries; not part of this module).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from bloonsim.engine.tasks import TaskContext, add_live_task, register, register_live
from bloonsim.f32 import f32

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.data.towers import TaskSpec
    from bloonsim.engine.modifiers import TowerModifierTask
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.state import SideState
    from bloonsim.match.state import MatchState, NetMessage

#: ``CGrantCashPerPopTask`` ctor @0x1003472b3: cash cap +0x208 = 50000.0f (0x47435000); no data key sets it (the
#: "$50k per use" of the description).
GRANT_CASH_PER_POP_CAP = 50000.0
#: ``CIncomeChangeTask`` ctor @0x10062df8c: CopyCap +0x218 default 10000.0 (double 0x40c3880000000000).
COPY_CAP_DEFAULT = 10000.0
#: ``CWeaponBurstFireTask::FireAt`` @0x1003b2044: ``GetTowersInRange(fire point, 10000.0f)`` (@0x100b1e70c).
BURST_FIRE_RANGE = 10000.0
#: ``CGiveCashForLeaksTask`` ctor @0x100102b96: leak-report timer +0x2dc = 1.0f, elapsed +0x2e0 = 0.
LEAK_REPORT_PERIOD = 1.0
#: Network event 63 (``SOpponentBloonLeaks``, ``CGiveCashForLeaksTask::Process`` @0x10010322b).
LEAK_MESSAGE = "opponent_bloon_leaks"


# ------------------------------------------------------------------------------------------------------------------
# helpers
# ------------------------------------------------------------------------------------------------------------------

def _round(side: "SideState") -> int:
    """``CRoundManager+0x28`` of the task's game (``SideState.round.round``)."""
    return int(side.round.round)


def _round_factor(side: "SideState") -> float:
    """``round > 0 ? (float)round : 1.0f`` (``CIncomeChangeTask::FireAt`` 0x10062e404-0x10062e43f,
    ``CMoneyChangeTask::FireAt`` 0x1005975d9-0x100597614; 1.0 @0x100b0dfb0)."""
    r = _round(side)
    return f32(float(r)) if r > 0 else 1.0


def _unit(tctx: TaskContext) -> float:
    """The one tower-RNG draw of IncomeChange / MoneyChange FireAt (``task+0xe8`` user tower, 0x10062e369 /
    0x100597542). An InstantUse power's transient tower is not modelled (``tower is None``): the draw only scales
    ``MoneyRange``, which is (0, 0) in every power weapon, so it never changes the result."""
    from bloonsim.engine.collectables import draw_unit

    return draw_unit(tctx.tower, tctx.ctx) if tctx.tower is not None else 0.0


def _lerp_money(p: dict[str, Any], u: float) -> float:
    from bloonsim.engine.collectables import lerp_range

    return float(lerp_range(p.get("MoneyRange", [0, 0]), u))


def anchor_round(tctx: TaskContext, key: str) -> int:
    """Round that a ``RoundDuration`` / ``DurationRound`` is counted from.

    The binary adds it in ``ReadJSON`` (CApplyTowerModifierTask 0x10039896d-0x1003989b1, CIncomeOverTimeTask
    0x10036f494-0x10036f4dc, CGiveCashForLeaksTask 0x100102edf-0x100102f27: ``end = CRoundManager+0x28 + N``), and
    the fired task is a ``Clone()`` of the cached prototype (copy ctor @0x10039a679 copies +0x234;
    ``CWeaponFactory::ConstructSubTasks`` @0x1000aff2e). Prototypes are built lazily on the first
    ``CBaseFactory::GetInfo`` of the weapon file (@0x10003861d) in a factory whose data a shallow
    ``CWeaponFactory::Clone`` shares (@0x1000bc920). When that first load happens was not settled statically:
    ``UnknownsConfig.eco_round_duration_anchor`` ("cast" = the round at each cast; "first_cast" = the round of
    the first cast of this power by this player in the match)."""
    ctx = tctx.ctx
    side = tctx.side
    mode = ctx.unknowns.eco_round_duration_anchor
    if mode == "first_cast":
        st = side.stats
        k = f"proto_round:{tctx.extra.get('power', '')}:{key}"
        if k not in st:
            st[k] = _round(side)
        return int(st[k])
    if mode != "cast":
        ctx.report_unknown("eco_round_duration_anchor", f"{mode!r} -> cast")
    return _round(side)


def _observe(side: "SideState", key: str, delta: int) -> None:
    """Live observer count gating the ``engine.bloons`` pop / leak hooks (no work per pop when it is absent)."""
    n = int(side.stats.get(key, 0)) + delta
    if n > 0:
        side.stats[key] = n
    else:
        side.stats.pop(key, None)


def _live(side: "SideState", kind: str) -> list[Any]:
    out = [t for t in side.tasks.values() if getattr(t, "kind", None) == kind and t.alive]
    out.extend(t for t in side.pending_tasks if getattr(t, "kind", None) == kind and t.alive)
    return out


def _set_income(ms: "MatchState", ctx: "StepContext", player: int, value: float, why: str) -> None:
    """A direct write of the base income (``CGameProfile::SetIncome`` @0x10024ed42 / ``+0x118 +=``): no clamp."""
    from bloonsim.match.events import Event, EventKind

    p = ms.players[player]
    before = p.income
    p.income = float(value)
    p.stats["income_delta"] = p.stats.get("income_delta", 0) + (p.income - before)
    ctx.emit(Event(kind=EventKind.INCOME_CHANGED, tick=ctx.tick, player=player,
                   data={"delta": p.income - before, "income": p.income, "source": why}))


def _set_income_multiplier(ms: "MatchState", player: int, value: float) -> None:
    """``CGameProfile::SetIncomeMultiplier`` @0x10024eea2: stores the float only when ``> 0`` (else an NKAssert)."""
    v = f32(value)
    if v > 0.0:
        ms.players[player].income_multiplier = v


# ------------------------------------------------------------------------------------------------------------------
# IncomeChange (Eco Boost, Improved / Super Eco Boost, Dual Eco Boost, Copy Eco)
# ------------------------------------------------------------------------------------------------------------------

def eco_income_change(task: "TaskSpec", tctx: TaskContext) -> None:
    """``CIncomeChangeTask::FireAt`` @0x10062e31e in full (keys: ReadJSON @0x10062dfd6; ctor @0x10062defa).

    1. ``d = f32(lerp(MoneyRange +0x1d8, u) * MoneyMultiplier +0x1f0)`` (default 1.0);
    2. ``MoneyPerRound`` (+0x200, default 0) ``> 0``: ``d = f32(d + f32(MoneyPerRound * roundf))`` with
       ``roundf = round > 0 ? round : 1`` (0x10062e3e0-0x10062e459);
    3. ``d = f32(BonusIncomeMul * d)`` (CGameRules+0xec, 0x10062e45e-0x10062e476); ``d > 300000`` only raises a
       hack-detected event (0x10062e47b) and is still applied;
    4. ``CGameProfile::UpdateIncome((double)d)`` (adds, then clamps, ES §2.3);
    5. ``CopyOpponentsEco`` (+0x210): ``b = GetBaseIncome()`` of the opponent's profile as this client's game screen
       holds it (``screen+0x1050[1 - player]``, 0x10062e57f-0x10062e5b1; :func:`_mirror_income`); ``new = CopyCap``
       (+0x218, double, default 10000) when ``(double)MoneyMultiplier * b > CopyCap``, else ``b * MoneyMultiplier``;
       with ``NeverReduce`` (+0x211) the own income is kept when ``own > new`` (strict, 0x10062e639); else
       ``SetIncome(new)`` (no clamp).

    Eco Boost / Improved / Super / Dual: income += 4 / 5 / 6 / 3 x round. Copy Eco: income := min(opponent's, 550)
    unless already higher."""
    from bloonsim.match.economy import update_income

    p = task.params
    ctx = tctx.ctx
    ms = ctx.ms
    owner = tctx.owner_player
    u = _unit(tctx)
    d = f32(_lerp_money(p, u) * f32(float(p.get("MoneyMultiplier", 1.0))))
    mpr = f32(float(p.get("MoneyPerRound", 0.0)))
    if mpr > 0.0:
        d = f32(d + f32(mpr * _round_factor(tctx.side)))
    d = f32(f32(float(tctx.gd.rules.bonus_income_mul)) * d)
    update_income(ms, tctx.gd, ctx, owner, float(d))
    if not p.get("CopyOpponentsEco"):
        return
    base = _mirror_income(ms, ctx, owner)
    mm = float(f32(float(p.get("MoneyMultiplier", 1.0))))
    cap = float(p.get("CopyCap", COPY_CAP_DEFAULT))
    new = cap if mm * base > cap else base * mm
    own = ms.players[owner].income
    if p.get("NeverReduce") and own > new:
        return
    _set_income(ms, ctx, owner, new, "copy_eco")


def _mirror_income(ms: "MatchState", ctx: "StepContext", player: int) -> float:
    """The opponent's base income as ``player``'s client knows it: its mirror profile, refreshed by the 2 s net
    ticks (``PlayerState.synced_opponent_income``). Before the first net tick the mirror holds the income it was
    created with, the opponent's own (taken as the opponent's current income: in a match nothing changes it in the
    first 2 s; a scenario-built state has no net tick yet). INFERRED that the mirror profile's income is the
    net-tick value: ``UnknownsConfig.copy_eco_opponent_income`` ("synced"; "true" = the opponent's real income)."""
    mode = ctx.unknowns.copy_eco_opponent_income
    opp = ms.players[1 - player]
    if mode == "true":
        return float(opp.income)
    if mode != "synced":
        ctx.report_unknown("copy_eco_opponent_income", f"{mode!r} -> synced")
    seen = ms.players[player].synced_opponent_income
    return float(opp.income) if seen is None else float(seen)


# ------------------------------------------------------------------------------------------------------------------
# MoneyChange (Cash Injection)
# ------------------------------------------------------------------------------------------------------------------

@register("MoneyChange")
def money_change(task: "TaskSpec", tctx: TaskContext) -> None:
    """``CMoneyChangeTask::FireAt`` @0x1005974fc (keys ReadJSON @0x1005971d2: MoneyRange +0x1d8, MoneyMultiplier
    +0x1f0 default 1.0, MaxMoney +0x200 default -1.0, MoneyPerRound +0x210 default 0, MoneyEcoMult +0x220 default 0):

    ``v = f32(lerp(MoneyRange, u) * MoneyMultiplier)``; ``MoneyPerRound != 0``: ``v = f32(v + f32(MoneyPerRound *
    roundf))``; ``MoneyEcoMult != 0``: ``v = (float)((double)v + base income * MoneyEcoMult)``; ``MaxMoney > 0``
    and not ``MaxMoney > v``: ``v = MaxMoney``; ``AddMoney((double)v, Task = 8)`` (0x100597779). No BonusIncomeMul.
    Cash Injection: ``min(50 x round, 1000)`` cash, at once."""
    from bloonsim.match.economy import CashSource, add_cash

    p = task.params
    ctx = tctx.ctx
    ms = ctx.ms
    owner = tctx.owner_player
    u = _unit(tctx)
    v = f32(_lerp_money(p, u) * f32(float(p.get("MoneyMultiplier", 1.0))))
    mpr = f32(float(p.get("MoneyPerRound", 0.0)))
    if mpr != 0.0:
        v = f32(v + f32(mpr * _round_factor(tctx.side)))
    eco = f32(float(p.get("MoneyEcoMult", 0.0)))
    if eco != 0.0:
        v = f32(ms.players[owner].income * float(eco) + float(v))
    mx = f32(float(p.get("MaxMoney", -1.0)))
    if mx > 0.0 and not mx > v:
        v = mx
    add_cash(ms, ctx, owner, float(v), CashSource.POWER)


# ------------------------------------------------------------------------------------------------------------------
# IncomeOverTime (Eco Amplifier)
# ------------------------------------------------------------------------------------------------------------------

@dataclass(slots=True)
class IncomeOverTimeState:
    """Live ``CIncomeOverTimeTask`` (ctor @0x10036f186): NumPersists +0x1e8, DurationRound +0x1f8 (end round +0x218),
    DurationTime +0x208, elapsed +0x228, IncomeMultiplier +0x238 (default 1.0), profile's game +0x250."""

    id: int
    owner_player: int
    num_persists: int
    duration_time: float
    end_round: int
    multiplier: float
    power: str = ""
    elapsed: float = 0.0
    kind: str = "income_over_time"
    alive: bool = True
    remove_on_round_end: bool = False


@register("IncomeOverTime")
def income_over_time(task: "TaskSpec", tctx: TaskContext) -> None:
    """``CIncomeOverTimeTask::FireAt`` @0x10036f534: the own profile (``screen+0x1050[profile+0x9c]``) gets
    ``SetIncomeMultiplier(GetIncomeMultiplier() * IncomeMultiplier)`` (float32) and the task subscribes to
    ``CCashBonusGiven``, which ``CPlayerGameController::FixedProcess`` sends right **after** each income payout
    (0x100223374-0x100223395). So the next payout is ``income x 2``; then NumPersists 1 -> 0 terminates the task
    (``HandleEvent`` @0x10036f72a) and ``RestoreIncome`` @0x10036f7d2 divides the multiplier back. The base income is
    unchanged. ReadJSON @0x10036f2ec: end round = round + DurationRound when > 0 (:func:`anchor_round`)."""
    p = task.params
    ctx = tctx.ctx
    owner = tctx.owner_player
    dr = int(p.get("DurationRound", 0))
    st = IncomeOverTimeState(
        id=ctx.new_id(), owner_player=owner, num_persists=int(p.get("NumPersists", 0)),
        duration_time=f32(float(p.get("DurationTime", 0.0))),
        end_round=anchor_round(tctx, "IncomeOverTime") + dr if dr > 0 else 0,
        multiplier=f32(float(p.get("IncomeMultiplier", 1.0))), power=str(tctx.extra.get("power", "")))
    pl = ctx.ms.players[owner]
    _set_income_multiplier(ctx.ms, owner, f32(st.multiplier * f32(pl.income_multiplier)))
    add_live_task(tctx.side, ctx, st)


def _end_income_over_time(ms: "MatchState", st: IncomeOverTimeState) -> None:
    """``Terminate`` @0x10036f7b6 -> ``RestoreIncome``: ``SetIncomeMultiplier(GetIncomeMultiplier() / mult)``."""
    if not st.alive:
        return
    st.alive = False
    pl = ms.players[st.owner_player]
    _set_income_multiplier(ms, st.owner_player, f32(f32(pl.income_multiplier) / st.multiplier))


@register_live("income_over_time")
def live_income_over_time(side, gd, ctx, st) -> None:  # noqa: ANN001 - LiveProcessor signature
    """``CIncomeOverTimeTask::Process`` @0x10036f662: ``elapsed += dt``; ``DurationTime > 0`` and ``elapsed >=
    DurationTime`` -> Terminate; end round > 0 and ``round == end round`` -> Terminate."""
    st.elapsed = f32(st.elapsed + ctx.dt)
    if st.duration_time > 0.0 and st.elapsed >= st.duration_time:
        _end_income_over_time(ctx.ms, st)
    if st.end_round > 0 and _round(side) == st.end_round:
        _end_income_over_time(ctx.ms, st)


def on_cash_bonus_given(ms: "MatchState", gd: "GameData", ctx: "StepContext", player: int) -> None:
    """``CCashBonusGiven`` after player ``player``'s income payout: ``CIncomeOverTimeTask::HandleEvent`` @0x10036f72a
    for each live task of that game (subscription order): NumPersists > 0 -> ``-= 1``; at 0 -> Terminate."""
    side = ms.sides[player]
    for st in _live(side, "income_over_time"):
        if st.num_persists <= 0:
            continue
        st.num_persists -= 1
        if st.num_persists == 0:
            _end_income_over_time(ms, st)


# ------------------------------------------------------------------------------------------------------------------
# GrantCashPerPop (Rubber to Gold)
# ------------------------------------------------------------------------------------------------------------------

@dataclass(slots=True)
class CashPerPopState:
    """Live ``CGrantCashPerPopTask`` (ctor @0x10034722a): Amount +0x1e8, given +0x1f8, cap +0x208 (50000), Duration
    +0x218, elapsed +0x21c, capped +0x224, fire position +0x228 / direction +0x230."""

    id: int
    owner_player: int
    amount: float
    duration: float
    cap: float = GRANT_CASH_PER_POP_CAP
    given: float = 0.0
    elapsed: float = 0.0
    capped: bool = False
    power: str = ""
    origin: tuple = (0.0, 0.0)
    children: tuple = ()
    kind: str = "cash_per_pop"
    alive: bool = True
    remove_on_round_end: bool = False


@register("GrantCashPerPop")
def grant_cash_per_pop(task: "TaskSpec", tctx: TaskContext) -> None:
    """``CGrantCashPerPopTask::FireAt`` @0x10034731e: given = 0, not capped, subscribe to ``CBloonPoppedEvent`` of
    the task's game (``sys+0xc8``), ``CPopManager::ChangeBountyAmount`` (pop text only). Keys (CWeaponFactory::ReadTask
    0x1000b2152-0x1000b2209): Amount -> +0x1e8, Duration -> +0x218."""
    p = task.params
    ctx = tctx.ctx
    st = CashPerPopState(id=ctx.new_id(), owner_player=tctx.owner_player, amount=f32(float(p.get("Amount", 0.0))),
                         duration=f32(float(p.get("Duration", 0.0))), power=str(tctx.extra.get("power", "")),
                         origin=tuple(tctx.origin), children=tuple(task.children))
    _observe(tctx.side, "pop_observers", 1)
    add_live_task(tctx.side, ctx, st)


@register_live("cash_per_pop")
def live_cash_per_pop(side, gd, ctx, st) -> None:  # noqa: ANN001 - LiveProcessor signature
    """``CGrantCashPerPopTask::Process`` @0x1003473f2: ``elapsed >= Duration`` or ``given >= cap`` -> unsubscribe and
    Terminate (tested **before** ``elapsed += dt``, so the window is the first Process with elapsed >= Duration)."""
    if st.elapsed >= st.duration or st.given >= st.cap:
        st.alive = False
        _observe(side, "pop_observers", -1)
    st.elapsed = f32(st.elapsed + ctx.dt)


def on_bloon_popped(side: "SideState", gd: "GameData", ctx: "StepContext", bloon_id: int) -> None:
    """``CBloonPoppedEvent`` (``PopBloon`` 0x10010b287, one per popped bloon, natural or sent, children included):
    ``CGrantCashPerPopTask::HandleEvent`` @0x1003475c8 for each live task of the field: unless capped, ``a = Amount``;
    ``f32(given + Amount) > cap`` -> ``a = f32(cap - given)`` and capped; ``AddMoney((double)a, PerPop = 32)``;
    ``given = f32(given + a)``; then the sub-tasks (``FireSubTasks`` @0x1003474f2)."""
    from bloonsim.match.economy import CashSource, add_cash

    for st in _live(side, "cash_per_pop"):
        if st.capped:
            continue
        a = st.amount
        if f32(st.given + st.amount) > st.cap:
            a = f32(st.cap - st.given)
            st.capped = True
        add_cash(ctx.ms, ctx, st.owner_player, float(a), CashSource.POP)
        st.given = f32(st.given + a)
        if st.children:
            from bloonsim.engine.tasks import run_tasks

            run_tasks(st.children, TaskContext(side=side, gd=gd, ctx=ctx, owner_player=st.owner_player,
                                               origin=st.origin, extra={"power": st.power}))


# ------------------------------------------------------------------------------------------------------------------
# GiveCashForLeaks (Salted Wounds)
# ------------------------------------------------------------------------------------------------------------------

@dataclass(slots=True)
class CashForLeaksState:
    """Live ``CGiveCashForLeaksTask`` (ctor @0x1001029b6; keys ReadJSON @0x100102c8a): DurationLeaks +0x1f8,
    DurationTime +0x208 (default 1.0), DurationRound +0x218 (end round +0x2e4), MoneyPerLeak +0x228, MoneyPerRBE
    +0x238, MoneyCap +0x248, money given +0x258, IncomePerLeak +0x268, IncomePerRBE +0x278, IncomeCap +0x288, income
    given +0x298, reporter flag +0x2b8, batch leaks +0x2bc, batch RBE +0x2cc, report timer +0x2dc, elapsed +0x2e0,
    total leaks +0x2f4.

    ``reporter`` = the copy in the victim's own game (``screen+0x308 == profile+0x9c``, FireAt 0x1001030e8-0x100103118):
    it counts the victim's leaks and reports them; the copy in the caster's mirror of the victim pays the caster."""

    id: int
    owner_player: int  # the caster (paid)
    reporter: bool
    duration_leaks: int
    duration_time: float
    end_round: int
    money_per_leak: float
    money_per_rbe: float
    money_cap: float
    income_per_leak: float
    income_per_rbe: float
    income_cap: float
    power: str = ""
    money_given: float = 0.0
    income_given: float = 0.0
    batch_leaks: int = 0
    batch_rbe: int = 0
    timer: float = LEAK_REPORT_PERIOD
    elapsed: float = 0.0
    total_leaks: int = 0
    kind: str = "cash_for_leaks"
    alive: bool = True
    remove_on_round_end: bool = False


@register("GiveCashForLeaks")
def give_cash_for_leaks(task: "TaskSpec", tctx: TaskContext) -> None:
    """``CGiveCashForLeaksTask::FireAt`` @0x100103078. Salted Wounds targets the opponent, so its tasks run in the
    victim's game on both clients (ES §9.1 dispatch, event 51):

    * victim's client (``power_effect`` arrival, ``match.powers.on_message``): reporter, subscribed to
      ``CBloonEscapedEvent`` of its own game;
    * caster's client (at activation, ``match.powers.MIRROR_TASK_TYPES``, ``tctx.extra["mirror"]``): payer,
      subscribed to network event 63 on the caster's own game. It lives in the caster's field here."""
    p = task.params
    ctx = tctx.ctx
    mirror = bool(tctx.extra.get("mirror"))
    dr = int(p.get("DurationRound", 0))
    st = CashForLeaksState(
        id=ctx.new_id(), owner_player=tctx.owner_player, reporter=not mirror,
        duration_leaks=int(p.get("DurationLeaks", 0)), duration_time=f32(float(p.get("DurationTime", 1.0))),
        end_round=anchor_round(tctx, "GiveCashForLeaks") + dr if dr > 0 else 0,
        money_per_leak=f32(float(p.get("MoneyPerLeak", 0.0))), money_per_rbe=f32(float(p.get("MoneyPerRBE", 0.0))),
        money_cap=f32(float(p.get("MoneyCap", 0.0))), income_per_leak=f32(float(p.get("IncomePerLeak", 0.0))),
        income_per_rbe=f32(float(p.get("IncomePerRBE", 0.0))), income_cap=f32(float(p.get("IncomeCap", 0.0))),
        power=str(tctx.extra.get("power", "")))
    if st.reporter:
        _observe(tctx.side, "leak_observers", 1)
    add_live_task(tctx.side, ctx, st)


def _cash_for_leaks_try_terminate(side: "SideState", st: CashForLeaksState) -> None:
    """``TryTerminate`` @0x1001032c8: DurationLeaks > 0 and total >= it; DurationTime > 0 and elapsed >= it; end
    round > 0 and round == end round."""
    end = (st.duration_leaks > 0 and (st.total_leaks & 0xFFFFFFFF) >= st.duration_leaks) or \
          (st.duration_time > 0.0 and st.elapsed >= st.duration_time) or \
          (st.end_round > 0 and _round(side) == st.end_round)
    if end and st.alive:
        st.alive = False
        if st.reporter:
            _observe(side, "leak_observers", -1)


@register_live("cash_for_leaks")
def live_cash_for_leaks(side, gd, ctx, st) -> None:  # noqa: ANN001 - LiveProcessor signature
    """``CGiveCashForLeaksTask::Process`` @0x1001031b4: ``elapsed += dt``; the payer stops here (it only ends in
    :func:`_on_leak_message`). The reporter: ``timer -= dt``; ``0 > timer`` -> timer = 1.0, network event 63 with
    (batch leaks, batch RBE) (even when both are 0), batch = 0, TryTerminate."""
    from bloonsim.match import network

    st.elapsed = f32(st.elapsed + ctx.dt)
    if not st.reporter:
        return
    st.timer = f32(st.timer - ctx.dt)
    if not 0.0 > st.timer:
        return
    st.timer = LEAK_REPORT_PERIOD
    network.post(ctx.ms, ctx, side.index, LEAK_MESSAGE, {"leaks": int(st.batch_leaks), "rbe": int(st.batch_rbe)})
    st.batch_leaks = 0
    st.batch_rbe = 0
    _cash_for_leaks_try_terminate(side, st)


def on_bloon_escaped(side: "SideState", gd: "GameData", ctx: "StepContext", row: int) -> None:
    """``CGiveCashForLeaksTask::HandleEvent(CBloonEscapedEvent)`` @0x100103626 for each reporter on the field:
    total += 1, batch leaks += 1, batch RBE += ``GetTrueRBE`` (u32)."""
    from bloonsim.engine.bloons import tables, true_rbe

    b = side.bloons
    rbe = true_rbe(gd, tables(gd).order[int(b.type_idx[row])], float(b.max_health[row]))
    for st in _live(side, "cash_for_leaks"):
        if not st.reporter:
            continue
        st.total_leaks = (st.total_leaks + 1) & 0xFFFFFFFF
        st.batch_leaks = (st.batch_leaks + 1) & 0xFFFFFFFF
        st.batch_rbe = (st.batch_rbe + rbe) & 0xFFFFFFFF


def _on_leak_message(ms: "MatchState", gd: "GameData", ctx: "StepContext", msg: "NetMessage") -> None:
    """``CGiveCashForLeaksTask::HandleEvent(CGameNetworkEvent<63>)`` @0x1001033ae on every payer of the receiving
    client (the caster):

    * ``money = f32(MoneyPerLeak * leaks) + 0.0 + f32(MoneyPerRBE * rbe)`` (double); ``MoneyCap > 0`` and
      ``given + money > MoneyCap`` -> ``money = f32(MoneyCap - given)``;
    * ``inc = f32(IncomePerLeak * leaks) + 0.0 + f32(IncomePerRBE * rbe)``; ``IncomeCap > 0`` and ``given + inc >
      IncomeCap`` -> ``inc = f32(IncomeCap - given)``;
    * ``AddMoney(money, PerLeak = 64)``; base income ``+= inc`` directly (``CCryptVar::operator+=`` on profile+0x118,
      0x1001035be: **no** UpdateIncome clamp); ``given += f32(...)``; TryTerminate.

    Salted Wounds: +10 income per leaked RBE, at most +100 per use."""
    from bloonsim.match.economy import CashSource, add_cash

    leaks = float(int(msg.payload.get("leaks", 0)) & 0xFFFFFFFF)
    rbe = float(int(msg.payload.get("rbe", 0)) & 0xFFFFFFFF)
    side = ms.sides[1 - msg.sender]
    for st in _live(side, "cash_for_leaks"):
        if st.reporter:
            continue
        money = float(f32(st.money_per_leak * f32(leaks))) + 0.0 + float(f32(st.money_per_rbe * f32(rbe)))
        if st.money_cap > 0.0 and float(st.money_given) + money > float(st.money_cap):
            money = float(f32(st.money_cap - st.money_given))
        inc = float(f32(st.income_per_leak * f32(leaks))) + 0.0 + float(f32(st.income_per_rbe * f32(rbe)))
        if st.income_cap > 0.0 and float(st.income_given) + inc > float(st.income_cap):
            inc = float(f32(st.income_cap - st.income_given))
        if money != 0.0:
            add_cash(ms, ctx, st.owner_player, money, CashSource.PER_LEAK)
        if inc != 0.0:
            _set_income(ms, ctx, st.owner_player, ms.players[st.owner_player].income + inc, "per_leak")
        st.money_given = f32(st.money_given + f32(money))
        st.income_given = f32(st.income_given + f32(inc))
        _cash_for_leaks_try_terminate(side, st)


def _register_net_handlers() -> None:
    from bloonsim.match.network import register_handler

    register_handler(LEAK_MESSAGE, replace=True)(_on_leak_message)


_register_net_handlers()


# ------------------------------------------------------------------------------------------------------------------
# TowerModifier.RoundDuration (Better Soil, Fertile Soil, Dual Eco Boost)
# ------------------------------------------------------------------------------------------------------------------

@dataclass(slots=True)
class RoundDurationState:
    """The end-round half of a ``CApplyTowerModifierTask`` with ``RoundDuration`` (+0x230; end round +0x234), kept
    as a companion live task right after its "tower_modifier" task (``engine.modifiers`` owns the modifier)."""

    id: int
    modifier_task: int
    end_round: int
    power: str = ""
    kind: str = "tower_modifier_round_duration"
    alive: bool = True
    remove_on_round_end: bool = False


def attach_round_duration(task: "TaskSpec", tctx: TaskContext, mt: "TowerModifierTask") -> None:
    """``RoundDuration > 0``: end round = :func:`anchor_round` + RoundDuration (ReadJSON 0x100398966-0x1003989b1).
    Better Soil cast in round r keeps the x1.3 ``CollectableMoney`` modifier until round r + 3 starts (the first
    Process with ``round >= r + 3``). The modifier itself: PriorityLevel 7, ``Stackable`` false (a re-cast replaces
    the level-7 entry of each farm), ``ModifyNewlySpawnedTowers`` (farms bought later get it), no ``Duration``."""
    rd = int(task.params.get("RoundDuration", 0))
    if rd <= 0:
        return
    ctx = tctx.ctx
    st = RoundDurationState(id=ctx.new_id(), modifier_task=mt.id, end_round=anchor_round(tctx, "TowerModifier") + rd,
                            power=str(tctx.extra.get("power", "")))
    add_live_task(tctx.side, ctx, st)


@register_live("tower_modifier_round_duration")
def live_round_duration(side, gd, ctx, st) -> None:  # noqa: ANN001 - LiveProcessor signature
    """``CApplyTowerModifierTask::Process`` @0x10039a40e-0x10039a456: end round > 0 and ``round >= end round`` ->
    RemoveAllModifiers and Terminate."""
    from bloonsim.engine.modifiers import end_modifier_task

    mt = side.tasks.get(st.modifier_task)
    if mt is None:
        mt = next((t for t in side.pending_tasks if t.id == st.modifier_task), None)
    if mt is None or not mt.alive:
        st.alive = False
        return
    if st.end_round > 0 and _round(side) >= st.end_round:
        end_modifier_task(side, ctx, mt)
        st.alive = False


# ------------------------------------------------------------------------------------------------------------------
# WeaponBurstFire (Genetically Enhanced Crops)
# ------------------------------------------------------------------------------------------------------------------

@register("WeaponBurstFire")
def weapon_burst_fire(task: "TaskSpec", tctx: TaskContext) -> None:
    """``CWeaponBurstFireTask::FireAt`` @0x1003b1f8a (keys ReadJSON @0x1003b1cde: MaxShotsMult +0x1d8 required,
    TargetingFilter +0x1e8): the tower manager's filter takes the task's terms; ``GetTowersInRange(fire point,
    10000)`` (strict d^2 < r^2, manager order); for each tower, for each weapon slot with a weapon: ``saved =
    shots (+0x140)``; ``n = trunc(MaxShotsMult * (float)MaxShots (+0x130, u32))``; n times ``shots = 0;
    CWeapon::Fire()`` (vtable +0x70 = @0x10036db8e); ``shots = saved``. ``Process`` @0x1003b21ca terminates.

    Genetically Enhanced Crops: every Banana Farm fires its whole weapon 2 x MaxShots times at once (a farm 4 banana
    bunches, a Monkey Bank 90 deposits); the regular round-start shots and their timer are untouched."""
    from bloonsim.engine.modifiers import _candidate_towers, _d2, _tower_filter_ok, tower_levels
    from bloonsim.engine.towers import ctx_policy, spec as tower_spec
    from bloonsim.engine.weapons import fire

    p = task.params
    ctx = tctx.ctx
    side = tctx.side
    gd = tctx.gd
    mult = f32(float(p.get("MaxShotsMult", 1.0)))
    flt = p.get("TargetingFilter") or {}
    r = f32(BURST_FIRE_RANGE)
    r2 = f32(r * r)
    ox, oy = tctx.origin
    for t in _candidate_towers(side):
        if t.id not in side.towers or not _tower_filter_ok(flt, t.type_name, tower_levels(t)):
            continue
        if not _d2(t.x, t.y, ox, oy) < r2:
            continue
        specs = tower_spec(gd, t, ctx_policy(ctx)).weapons
        for slot, ws in enumerate(t.weapons):
            if ws is None or slot >= len(specs) or specs[slot] is None:
                continue
            spec = specs[slot]
            max_shots = int(spec.params.get("MaxShots", 0) or 0) & 0xFFFFFFFF
            n = math.trunc(f32(mult * f32(float(max_shots))))
            saved = ws.shots_this_round
            for _ in range(n):
                ws.shots_this_round = 0
                fire(side, gd, ctx, t, ws, spec)
            ws.shots_this_round = saved


__all__ = ["eco_income_change", "attach_round_duration", "on_bloon_popped", "on_bloon_escaped",
           "on_cash_bonus_given"]
