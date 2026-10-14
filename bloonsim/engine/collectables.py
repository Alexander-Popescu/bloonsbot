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
  ``MaxMoney``. [RE-ECO] CONFIRMED: both the interest and the ``FiresOnRoundEnd`` IncomeChange (+30/+80, cumulative)
  run at the field's ROUND START (``CWeapon::HandleEvent(CRoundStartedEvent)`` @0x10036c9b4, called from
  ``engine.weapons.on_round_start``); nothing happens at round end.

WS4 notes:
* The tower-RNG draw ``u`` (one MINSTD step of the owner tower) is scaled per ``UnknownsConfig.tower_rng_unit``.
* A bank deposit is valued like a banana (``trunc(lerp * CollectableIncomeMul)``) and enters the balance as
  ``trunc(Mod.CollectableMoney(value) * MoneyMultiplier)`` at once (INFERRED: research says Bank pickups go
  "straight into the bank"); it is capped at MaxMoney per ``UnknownsConfig.bank_deposits_capped``.
* Initial heading, expiry comparator and interest rounding are knobs (``collectable_heading``,
  ``collectable_expiry_compare``, ``bank_interest_rounding``), all settled by the binary ([RE-ECO], [WS9]).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from bloonsim.constants import LEHMER_TO_UNIT, MINSTD_MODULUS, SIDE_HEIGHT, SIDE_WIDTH
from bloonsim.engine.tasks import register_live
from bloonsim.f32 import f32
from bloonsim.rng import minstd_next

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.data.towers import TaskSpec
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.state import SideState
    from bloonsim.engine.tasks import TaskContext
    from bloonsim.engine.towers import TowerState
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
    speed_decay: float = 1.0  # [WS4] Movement.SpeedDecay, applied once per tick
    keep_on_screen: bool = False  # [WS4] Movement.KeepOnScreen: reflect off the side rect
    gives_cash_when_expired: bool = False  # [WS4] GivesCashWhenExpired (default false)


@dataclass(slots=True)
class BankState:
    balance: float = 0.0
    max_money: float = 0.0
    interest_multiplier: float = 1.0
    last_round_end_balance: float = 0.0  # [WS4] balance after the previous interest step (interest-order knob)


# ------------------------------------------------------------------------------------------------------------------
# Tower RNG helpers
# ------------------------------------------------------------------------------------------------------------------

def draw_unit(tower: "TowerState", ctx: "StepContext") -> float:
    """Advance the tower's MINSTD state one step (ES §7.1) and return ``u`` in [0, 1) as float32."""
    tower.rng_state = minstd_next(tower.rng_state)
    if ctx.unknowns.tower_rng_unit == "x_over_2_31":
        return f32(tower.rng_state * LEHMER_TO_UNIT)
    return f32(tower.rng_state / MINSTD_MODULUS)


def lerp_range(rng: Any, u: float) -> float:
    """``lerp(MoneyRange[0], MoneyRange[1], u)`` in float32."""
    lo, hi = float(rng[0]), float(rng[1])
    return f32(lo + f32(f32(hi - lo) * u))


def spread_cooldown(window: float, max_shots: int) -> float:
    """Farm round-start cooldown (ES §6.4, ``SpreadCooldownOverRound``): ``CooldownTime = window / MaxShots``,
    float32. For WS3's ``engine.weapons.on_round_start``."""
    return f32(f32(window) / max(1, int(max_shots)))


# ------------------------------------------------------------------------------------------------------------------
# Spawning (from the Collectable task handler in engine.tasks.special)
# ------------------------------------------------------------------------------------------------------------------

def _value_at_fire(task: "TaskSpec", tctx: "TaskContext") -> float:
    """``CCollectableTask::FireAt``: ``trunc(lerp(MoneyRange, u) * CollectableIncomeMul)``, ``u`` from the tower RNG."""
    p = task.params
    rng = p.get("MoneyRange", [0, 0])
    if tctx.tower is not None:
        u = draw_unit(tctx.tower, tctx.ctx)
    else:
        tctx.ctx.report_unimplemented("Collectable without tower")
        u = 0.0
    if p.get("MoneyRangeIncreasePerRound") is not None:
        tctx.ctx.report_unimplemented("Collectable.MoneyRangeIncreasePerRound")
    mul = float(getattr(tctx.gd.rules, "collectable_income_mul", 1.0))
    return float(math.trunc(f32(lerp_range(rng, u) * mul)))


def _collect_amount(tower: "TowerState | None", value: float, money_multiplier: float) -> float:
    """``CCollectableTask::Collect``: ``trunc(Mod.CollectableMoney(value) * MoneyMultiplier)``."""
    from bloonsim.engine.modifiers import effective_value

    v = effective_value(tower, "CollectableMoney", value) if tower is not None else value
    return float(math.trunc(f32(float(v) * float(money_multiplier))))


def _spawn_motion(tctx: "TaskContext", tower: "TowerState | None",
                  mv: dict[str, Any]) -> tuple[float, float, float, dict[str, Any]]:
    """Start position, heading and Movement of a pickup: ``(x, y, heading, movement)``.

    [RE-ECO] CONFIRMED ("fire_direction"): CCollectableTask::FireAt hands its FireAt position and direction to the
    movement (0x1003b655a-0x1003b656c). ``CForwardMovement::OnWeaponFired`` @0x1003f4e76: direction = the movement's
    ``Direction`` key if present (+0x2c), else the fire direction; normalised unless its length is 0 (then it stays
    zero and the pickup never moves); the task is put at the FireAt POSITION (vtable +0x58). The sim's FireAt
    direction is ``target_point - origin`` (RandomFire: origin = tower, target = the random point) or, without a
    target point, the context heading. A zero direction is returned as Speed 0."""
    mode = tctx.ctx.unknowns.collectable_heading
    if mode == "from_tower":  # old WS4 model: start at the target point, heading away from the tower
        x, y = tctx.target_point if tctx.target_point is not None else tctx.origin
        heading = 0.0
        if tower is not None:
            dx, dy = f32(x - tower.x), f32(y - tower.y)
            if dx != 0.0 or dy != 0.0:
                heading = f32(math.atan2(dy, dx))
        return x, y, heading, mv
    x, y = tctx.origin
    if mode == "none":
        return x, y, 0.0, mv
    if mode != "fire_direction":
        tctx.ctx.report_unknown("collectable_heading", f"{mode!r} -> fire_direction")
    if mv.get("Direction") is not None:
        dx, dy = f32(float(mv["Direction"][0])), f32(float(mv["Direction"][1]))
    elif tctx.target_point is not None:
        dx, dy = f32(f32(tctx.target_point[0]) - f32(x)), f32(f32(tctx.target_point[1]) - f32(y))
    else:
        h = float(tctx.heading or 0.0)
        dx, dy = f32(math.cos(h)), f32(math.sin(h))
    if dx == 0.0 and dy == 0.0:
        return x, y, 0.0, {**mv, "Speed": 0.0}
    return x, y, f32(math.atan2(dy, dx)), mv


def fire_collectable(task: "TaskSpec", tctx: "TaskContext") -> CollectableState | None:
    """Collectable task: a pickup live task, or a direct bank deposit when ``Bank`` is true."""
    from bloonsim.engine.modifiers import add_live_task
    from bloonsim.match.events import Event, EventKind

    p = task.params
    ctx = tctx.ctx
    side = tctx.side
    if p.get("LivesRange") is not None:
        ctx.report_unimplemented("Collectable.LivesRange")
    if p.get("BonusMultiplierForManualCollection") is not None:
        ctx.report_unimplemented("Collectable.BonusMultiplierForManualCollection")
    value = _value_at_fire(task, tctx)
    mm = float(p.get("MoneyMultiplier", 1.0))
    tower = tctx.tower
    if p.get("Bank"):
        if tower is None:
            ctx.report_unimplemented("Collectable.Bank without tower")
            return None
        deposit_to_bank(side, tctx.gd, ctx, tower, _collect_amount(tower, value, mm), weapon_slot=tctx.weapon_slot)
        return None
    x, y, heading, mv = _spawn_motion(tctx, tower, p.get("Movement") or {})
    c = CollectableState(
        id=ctx.new_id(), owner_tower=tower.id if tower is not None else 0, owner_player=tctx.owner_player,
        x=f32(x), y=f32(y), value=value, money_multiplier=mm,
        duration=f32(float(p.get("Duration", 15.0))), collection_radius=f32(float(p.get("CollectionRadius", 50.0))),
        speed=f32(float(mv.get("Speed", 0.0))) if mv.get("Type", "Forward") == "Forward" else 0.0,
        heading=heading, speed_decay=f32(float(mv.get("SpeedDecay", 1.0))),
        keep_on_screen=bool(mv.get("KeepOnScreen", False)),
        gives_cash_when_expired=bool(p.get("GivesCashWhenExpired", False)),
        params={k: v for k, v in p.items() if k not in ("Tasks", "Movement")},
    )
    add_live_task(side, ctx, c)
    ctx.emit(Event(kind=EventKind.COLLECTABLE_SPAWNED, tick=ctx.tick, player=c.owner_player, side=side.index,
                   data={"id": c.id, "value": value, "x": c.x, "y": c.y, "tower": c.owner_tower}))
    return c


# ------------------------------------------------------------------------------------------------------------------
# Live processing
# ------------------------------------------------------------------------------------------------------------------

def _reflect(v: float, d: float, hi: float) -> tuple[float, float]:
    """KeepOnScreen. [RE-ECO] CONFIRMED rule (CForwardMovement::Process 0x1003f4fae-0x1003f50fd): a coordinate
    outside ``[lo, hi]`` (strict compares) is CLAMPED to the bound and that direction component negated (no mirrored
    overshoot). The bounds are the field's map-area rect (CMap+0x68/+0x70, the RectStruct given to CMap::Load
    @0x100227955): x in [left, right] with the inner edge moved 10 toward the own side (+10 for slot 1, -10 for
    slot 0, @0x100b16c90), y in [top + 30 (@0x100b0f0f0), bottom]. The rect values are runtime layout (dynamic check);
    the sim uses its side rect [0, SIDE_WIDTH] x [0, SIDE_HEIGHT]."""
    if v < 0.0:
        return 0.0, -d
    if v > hi:
        return f32(hi), -d
    return v, d


@register_live("collectable")
def process_collectable(side, gd, ctx, c) -> None:  # noqa: ANN001 - LiveProcessor signature
    """Move, decay speed, expire."""
    if not c.alive:
        return
    if ctx.unknowns.assist_auto_collect:
        _collect(ctx.ms, gd, ctx, side, c)
        return
    if c.speed != 0.0:
        dx = f32(math.cos(c.heading))
        dy = f32(math.sin(c.heading))
        c.x = f32(c.x + f32(f32(dx * c.speed) * ctx.dt))
        c.y = f32(c.y + f32(f32(dy * c.speed) * ctx.dt))
        if c.keep_on_screen:
            c.x, dx2 = _reflect(c.x, dx, float(SIDE_WIDTH))
            c.y, dy2 = _reflect(c.y, dy, float(SIDE_HEIGHT))
            if dx2 != dx or dy2 != dy:
                c.heading = f32(math.atan2(dy2, dx2))
        c.speed = f32(c.speed * c.speed_decay)
    c.elapsed = f32(c.elapsed + ctx.dt)
    over = c.elapsed > c.duration if ctx.unknowns.collectable_expiry_compare == ">" else c.elapsed >= c.duration
    if over:
        c.alive = False
        from bloonsim.match.events import Event, EventKind

        if c.gives_cash_when_expired:
            _pay(ctx.ms, ctx, side, c)
        ctx.emit(Event(kind=EventKind.COLLECTABLE_EXPIRED, tick=ctx.tick, player=c.owner_player, side=side.index,
                       data={"id": c.id, "value": c.value}))


# ------------------------------------------------------------------------------------------------------------------
# Collection
# ------------------------------------------------------------------------------------------------------------------

def _pay(ms: "MatchState", ctx: "StepContext", side: "SideState", c: CollectableState) -> float:
    from bloonsim.match.economy import CashSource, add_cash

    tower = side.towers.get(c.owner_tower)
    amount = _collect_amount(tower, c.value, c.money_multiplier)
    if amount:
        add_cash(ms, ctx, c.owner_player, amount, CashSource.COLLECTABLE)
    return amount


def _collect(ms: "MatchState", gd: "GameData", ctx: "StepContext", side: "SideState", c: CollectableState) -> float:
    from bloonsim.match.events import Event, EventKind

    c.alive = False
    amount = _pay(ms, ctx, side, c)
    ctx.emit(Event(kind=EventKind.COLLECTED, tick=ctx.tick, player=c.owner_player, side=side.index,
                   data={"id": c.id, "amount": amount, "x": c.x, "y": c.y}))
    return amount


def collectables_of(side: "SideState", player: int | None = None) -> list[CollectableState]:
    """Alive pickups of the field in task order (optionally only ``player``'s)."""
    out = [t for t in side.tasks.values() if getattr(t, "kind", None) == "collectable" and t.alive]
    out.extend(t for t in side.pending_tasks if getattr(t, "kind", None) == "collectable" and t.alive)
    if player is not None:
        out = [c for c in out if c.owner_player == player]
    return out


def collect_at(ms: "MatchState", gd: "GameData", ctx: "StepContext", player: int, x: float, y: float) -> float:
    """Collect the player's pickups within their CollectionRadius of the point; returns the cash gained."""
    side = ms.sides[player]
    total = 0.0
    px, py = f32(x), f32(y)
    for c in collectables_of(side, player):
        dx, dy = f32(c.x - px), f32(c.y - py)
        r = c.collection_radius
        if f32(f32(dx * dx) + f32(dy * dy)) <= f32(r * r):
            total += _collect(ms, gd, ctx, side, c)
    return total


# ------------------------------------------------------------------------------------------------------------------
# Bank
# ------------------------------------------------------------------------------------------------------------------

def _bank_params(gd: "GameData", tower: "TowerState", weapon_slot: int | None = None) -> dict[str, Any] | None:
    """Root fields of the tower's bank weapon (the one with ``MaxMoney``) after its purchase sequence."""
    spec = gd.resolved(tower.type_name, tower.upgrade_seq)
    weapons = list(spec.weapons)
    order = ([weapon_slot] if weapon_slot is not None and weapon_slot < len(weapons) else []) + list(range(len(weapons)))
    for i in order:
        w = weapons[i]
        if w is not None and "MaxMoney" in w.params:
            return dict(w.params)
    return None


def _sync_bank(gd: "GameData", tower: "TowerState", weapon_slot: int | None = None) -> "BankState | None":
    params = _bank_params(gd, tower, weapon_slot)
    if params is None:
        return tower.bank
    if tower.bank is None:
        tower.bank = BankState()
    tower.bank.max_money = float(params.get("MaxMoney", 0.0))
    tower.bank.interest_multiplier = float(params.get("InterestMultiplier", 1.0))
    return tower.bank


def deposit_to_bank(side: "SideState", gd: "GameData", ctx: "StepContext", tower: "TowerState", amount: float,
                    *, weapon_slot: int | None = None) -> float:
    """Add a deposit to the tower's bank balance (capped per ``UnknownsConfig.bank_deposits_capped``)."""
    from bloonsim.match.events import Event, EventKind

    bank = _sync_bank(gd, tower, weapon_slot)
    if bank is None:
        ctx.report_unimplemented("Collectable.Bank without MaxMoney weapon")
        return 0.0
    before = bank.balance
    bank.balance = float(bank.balance + amount)
    if ctx.unknowns.bank_deposits_capped and bank.max_money > 0:
        bank.balance = min(bank.balance, bank.max_money)
    added = bank.balance - before
    ctx.emit(Event(kind=EventKind.BANK_DEPOSITED, tick=ctx.tick, player=tower.owner, side=side.index,
                   data={"tower": tower.id, "amount": added, "balance": bank.balance}))
    return added


def _interest(balance: float, mult: float, rounding: str) -> float:
    """[RE-ECO] "trunc" = ``cvttss2si(f32(balance) * f32(InterestMultiplier))`` (0x10036c9e4-0x10036c9f1)."""
    if rounding == "trunc":
        return float(math.trunc(f32(f32(float(balance)) * f32(float(mult)))))
    return balance * mult


def apply_bank_interest(side: "SideState", gd: "GameData", ctx: "StepContext", tower: "TowerState") -> None:
    """Interest of one bank (``InterestMultiplier``, cap ``MaxMoney``; order per
    ``UnknownsConfig.bank_interest_order``).

    [RE-ECO] CONFIRMED: ``CWeapon::HandleEvent(CRoundStartedEvent)`` @0x10036c9b4 at every ROUND START of the field
    (called from ``engine.weapons.on_round_start``): ``balance = trunc(f32(balance) * f32(InterestMultiplier))``
    (uint, +0x174 / +0x170), then ``balance > MaxMoney`` (+0x16c, unsigned) -> MaxMoney (0x10036ca23)."""
    from bloonsim.match.events import Event, EventKind

    bank = _sync_bank(gd, tower)
    if bank is None:
        return
    before = bank.balance
    cap = bank.max_money if bank.max_money > 0 else math.inf
    order = ctx.unknowns.bank_interest_order
    rounding = ctx.unknowns.bank_interest_rounding
    if order == "deposit_then_interest":
        new = min(_interest(bank.balance, bank.interest_multiplier, rounding), cap)
    elif order == "interest_then_deposit":
        deposits = bank.balance - bank.last_round_end_balance
        new = min(min(_interest(bank.last_round_end_balance, bank.interest_multiplier, rounding), cap) + deposits,
                  cap)
    else:
        ctx.report_unknown("bank_interest_order", order)
        new = min(_interest(bank.balance, bank.interest_multiplier, rounding), cap)
    bank.balance = float(new)
    bank.last_round_end_balance = bank.balance
    ctx.emit(Event(kind=EventKind.BANK_INTEREST, tick=ctx.tick, player=tower.owner, side=side.index,
                   data={"tower": tower.id, "before": before, "after": bank.balance}))


def withdraw_bank(ms: "MatchState", gd: "GameData", ctx: "StepContext", player: int, tower_id: int) -> float:
    """Move the tower's bank balance to the owner's cash (``CashSource.BANK``); returns the amount (0.0 when the
    tower has no bank or an empty one; WS5 maps that to a rejection)."""
    from bloonsim.match.economy import CashSource, add_cash
    from bloonsim.match.events import Event, EventKind

    side = ms.sides[player]
    tower = side.towers.get(tower_id)
    if tower is None or tower.owner != player or tower.bank is None or tower.bank.balance <= 0.0:
        return 0.0
    amount = tower.bank.balance
    tower.bank.balance = 0.0
    tower.bank.last_round_end_balance = 0.0
    add_cash(ms, ctx, player, amount, CashSource.BANK)
    ctx.emit(Event(kind=EventKind.BANK_WITHDRAWN, tick=ctx.tick, player=player, side=player,
                   data={"tower": tower_id, "amount": amount}))
    return amount
