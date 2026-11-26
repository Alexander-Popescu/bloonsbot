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
  ``GivesCashWhenExpired``). Manual collection (``collect_at``) is a click/tap: every pickup within 50 of it
  ([tv2-farm] constant radius; the mouse-hover pull is not modelled, see ``collect_at``).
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
    heading: float = 0.0  # atan2 of (dir_x, dir_y), kept for readers; the movement uses the vector
    kind: str = "collectable"
    alive: bool = True
    params: dict[str, Any] = field(default_factory=dict)
    speed_decay: float = 1.0  # [WS4] Movement.SpeedDecay, applied once per tick
    keep_on_screen: bool = False  # [WS4] Movement.KeepOnScreen: reflect off the side rect
    gives_cash_when_expired: bool = False  # [WS4] GivesCashWhenExpired (default false)
    # ---- [WS9] CCollectableTask fields (ReadTask 0x1000b6d7d-0x1000b70e1, ctor 0x1003b576c) ----
    lives: int = 0  # +0x238: trunc(lerp(LivesRange, u2)) at FireAt
    lives_multiplier: float = 1.0  # +0x260 LivesMultiplier (ctor 1.0)
    limit_health: bool = False  # +0x271 LimitHealth
    bonus_manual: float = 0.0  # +0x278 BonusMultiplierForManualCollection
    click_only: bool = False  # +0x27d ClickOnly (only read by collection UI paths)
    ref: tuple[Any, ...] = ()  # task-tree reference of this Collectable task (CreateSubTasks)
    path: tuple[int, ...] = ()
    weapon_slot: int | None = None
    children: tuple[Any, ...] = ()  # only when there is no ref (tower-less fire)
    # [tv2-farm] CForwardMovement +0x24/+0x28: the normalised fire direction (OnWeaponFired @0x1003f4ec0-0x1003f4eef)
    dir_x: float = 0.0
    dir_y: float = 0.0
    # [tv2-farm] +0x274 "not collected / not claimed" (a cursor pull clears it on claim) and +0x273 "own movement
    # runs" (cleared by the pull, CCollectCollectableTask::Process 0x1003b7b95)
    uncollected: bool = True
    moving: bool = True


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
    """Advance the tower's MINSTD state one step (ES §7.1) and return ``u`` in [0, 1) as float32.

    [WS9] CONFIRMED "x_over_2_31": ``cvtsi2ss(state) * 4.656612873077393e-10f`` (CCollectableTask::FireAt
    0x1003b6331-0x1003b6335, CIncomeChangeTask::FireAt 0x10062e3a3-0x10062e3a7; constant @0x100b15710)."""
    tower.rng_state = minstd_next(tower.rng_state)
    if ctx.unknowns.tower_rng_unit == "x_over_2_31":
        return f32(f32(float(tower.rng_state)) * f32(LEHMER_TO_UNIT))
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

def _values_at_fire(task: "TaskSpec", tctx: "TaskContext") -> tuple[float, int]:
    """[WS9] ``CCollectableTask::FireAt`` @0x1003b6218 (CONFIRMED). Two tower-RNG draws, always both:

    * money (+0x1e8) = ``trunc(f32(lerp(lo, hi, u1) * CollectableIncomeMul))`` with ``lo/hi = MoneyRange +
      round * MoneyRangeIncreasePerRound`` (0x1003b6283-0x1003b62e7; round = profile+0x148, the CRoundManager+0x28
      value copied at each CRoundStartedEvent, CGame::HandleEvent @0x1002178db);
    * lives (+0x238) = ``trunc(lerp(LivesRange, u2))`` (0x1003b63c5-0x1003b641f).

    An RBE projectile's terminate sets MoneyRange to ``[cur, cur]`` before FireAt (``tctx.extra["rbe_money"]``)."""
    p = task.params
    rng = p.get("MoneyRange", [0, 0])
    if "rbe_money" in tctx.extra:
        m = float(tctx.extra["rbe_money"])
        rng = [m, m]
    lo, hi = f32(float(rng[0])), f32(float(rng[1]))
    inc = p.get("MoneyRangeIncreasePerRound")
    if inc is not None:
        r = f32(float(int(tctx.side.round.round)))
        lo = f32(f32(r * f32(float(inc[0]))) + lo)
        hi = f32(f32(r * f32(float(inc[1]))) + hi)
    if tctx.tower is not None:
        u1 = draw_unit(tctx.tower, tctx.ctx)
        u2 = draw_unit(tctx.tower, tctx.ctx)
    else:
        tctx.ctx.report_unimplemented("Collectable without tower")
        u1 = u2 = 0.0
    mul = f32(float(getattr(tctx.gd.rules, "collectable_income_mul", 1.0)))
    money = float(math.trunc(f32(lerp_range((lo, hi), u1) * mul)))
    lr = p.get("LivesRange") or (0, 0)
    if "lives_range_override" in tctx.extra:  # CApplyPlayerDamageTask sets +0x248/+0x254 = (a, a) first
        lr = tctx.extra["lives_range_override"]
    lives = int(math.trunc(lerp_range((f32(float(lr[0])), f32(float(lr[1]))), u2)))
    return money, max(lives, 0)


def _value_at_fire(task: "TaskSpec", tctx: "TaskContext") -> float:
    """Money part of :func:`_values_at_fire` (kept for callers/tests)."""
    return _values_at_fire(task, tctx)[0]


def _collect_amount(tower: "TowerState | None", value: float, money_multiplier: float) -> float:
    """``CCollectableTask::Collect``: ``trunc(Mod.CollectableMoney(value) * MoneyMultiplier)``."""
    from bloonsim.engine.modifiers import effective_value

    v = effective_value(tower, "CollectableMoney", value) if tower is not None else value
    return float(math.trunc(f32(float(v) * float(money_multiplier))))


def _unit(dx: float, dy: float) -> tuple[float, float]:
    """``CForwardMovement::OnWeaponFired`` 0x1003f4ec0-0x1003f4eef: ``len = sqrtf(dx*dx + dy*dy)`` (float32), and
    ``dir / len`` (divps) unless ``len == 0`` (then the zero vector is kept)."""
    dx, dy = f32(dx), f32(dy)
    ln = f32(math.sqrt(f32(f32(dx * dx) + f32(dy * dy))))
    if ln == 0.0:
        return dx, dy
    return f32(dx / ln), f32(dy / ln)


def _spawn_motion(tctx: "TaskContext", tower: "TowerState | None",
                  mv: dict[str, Any]) -> tuple[float, float, tuple[float, float], dict[str, Any]]:
    """Start position, unit direction and Movement of a pickup: ``(x, y, (ux, uy), movement)``.

    [RE-ECO] CONFIRMED ("fire_direction"): CCollectableTask::FireAt hands its FireAt position and direction to the
    movement (0x1003b655a-0x1003b656c). ``CForwardMovement::OnWeaponFired`` @0x1003f4e76: direction = the movement's
    ``Direction`` key if present (+0x2c), else the fire direction; normalised unless its length is 0 (then it stays
    zero and the pickup never moves); the task is put at the FireAt POSITION (vtable +0x58). [tv2-farm] The fire
    direction is the exact vector the parent passed (``projectiles.fire_direction``: RandomFire's random offset,
    CRandomFireTask::FireSubTasks 0x10041c4be; a weapon's target - launch position), else ``target_point - origin``,
    else the context heading. A zero direction is returned as Speed 0."""
    mode = tctx.ctx.unknowns.collectable_heading
    if mode == "from_tower":  # old WS4 model: start at the target point, heading away from the tower
        x, y = tctx.target_point if tctx.target_point is not None else tctx.origin
        d = (0.0, 0.0)
        if tower is not None:
            dx, dy = f32(x - tower.x), f32(y - tower.y)
            h = f32(math.atan2(dy, dx)) if (dx != 0.0 or dy != 0.0) else 0.0
            d = (f32(math.cos(h)), f32(math.sin(h)))
        return x, y, d, mv
    x, y = tctx.origin
    if mode == "none":
        return x, y, (1.0, 0.0), mv
    if mode != "fire_direction":
        tctx.ctx.report_unknown("collectable_heading", f"{mode!r} -> fire_direction")
    d = tctx.extra.get("dir") if tctx.extra else None
    if mv.get("Direction") is not None:
        dx, dy = f32(float(mv["Direction"][0])), f32(float(mv["Direction"][1]))
    elif d is not None and tctx.heading is not None and abs(float(d[2]) - float(tctx.heading)) < 1e-12:
        dx, dy = f32(float(d[0])), f32(float(d[1]))
    elif tctx.target_point is not None:
        dx, dy = f32(f32(tctx.target_point[0]) - f32(x)), f32(f32(tctx.target_point[1]) - f32(y))
    else:
        h = float(tctx.heading or 0.0)
        dx, dy = f32(math.cos(h)), f32(math.sin(h))
    if dx == 0.0 and dy == 0.0:
        return x, y, (0.0, 0.0), {**mv, "Speed": 0.0}
    return x, y, _unit(dx, dy), mv


def fire_collectable(task: "TaskSpec", tctx: "TaskContext") -> CollectableState | None:
    """Collectable task: a pickup live task, or a direct bank deposit when ``Bank`` is true."""
    from bloonsim.engine.modifiers import add_live_task
    from bloonsim.match.events import Event, EventKind

    p = task.params
    ctx = tctx.ctx
    side = tctx.side
    value, lives = _values_at_fire(task, tctx)
    mm = float(p.get("MoneyMultiplier", 1.0))
    tower = tctx.tower
    if p.get("Bank"):
        # [WS9] FireAt 0x1003b644c-0x1003b6497: AddFunds(Mod.CollectableMoney(money)) (no MoneyMultiplier), Terminate.
        if tower is None:
            ctx.report_unimplemented("Collectable.Bank without tower")
            return None
        deposit_to_bank(side, tctx.gd, ctx, tower, _collect_amount(tower, value, 1.0), weapon_slot=tctx.weapon_slot)
        return None
    x, y, (ux, uy), mv = _spawn_motion(tctx, tower, p.get("Movement") or {})
    heading = f32(math.atan2(uy, ux)) if (ux != 0.0 or uy != 0.0) else 0.0
    c = CollectableState(
        id=ctx.new_id(), owner_tower=tower.id if tower is not None else 0, owner_player=tctx.owner_player,
        x=f32(x), y=f32(y), value=value, money_multiplier=mm,
        # [WS9] ctor defaults: Duration -1 (never expires), CollectionRadius 0 (0x1003b5851-0x1003b5869)
        duration=f32(float(p.get("Duration", -1.0))), collection_radius=f32(float(p.get("CollectionRadius", 0.0))),
        speed=f32(float(mv.get("Speed", 0.0))) if mv.get("Type", "Forward") == "Forward" else 0.0,
        heading=heading, speed_decay=f32(float(mv.get("SpeedDecay", 1.0))),
        keep_on_screen=bool(mv.get("KeepOnScreen", False)),
        gives_cash_when_expired=bool(p.get("GivesCashWhenExpired", False)),
        params={k: v for k, v in p.items() if k not in ("Tasks", "Movement")},
        lives=lives, lives_multiplier=f32(float(p.get("LivesMultiplier", 1.0))),
        limit_health=bool(p.get("LimitHealth", False)),
        bonus_manual=f32(float(p.get("BonusMultiplierForManualCollection", 0.0))),
        click_only=bool(p.get("ClickOnly", False)),
        ref=tuple(tctx.ref), path=tuple(tctx.path), weapon_slot=tctx.weapon_slot,
        children=() if tctx.ref else tuple(task.children),
        dir_x=ux, dir_y=uy,
    )
    add_live_task(side, ctx, c)
    ctx.emit(Event(kind=EventKind.COLLECTABLE_SPAWNED, tick=ctx.tick, player=c.owner_player, side=side.index,
                   data={"id": c.id, "value": value, "lives": lives, "x": c.x, "y": c.y, "tower": c.owner_tower}))
    if p.get("AutoCollect"):
        # [WS9] FireAt 0x1003b65d6-0x1003b6605: AutoCollect (+0x272) -> Collect() at once (the not-collected flag
        # +0x274 is still set). Without it, RemovePendingCollectable only matters for network-collected mirrors.
        _collect(ctx.ms, tctx.gd, ctx, side, c)
    return c


# ------------------------------------------------------------------------------------------------------------------
# Live processing
# ------------------------------------------------------------------------------------------------------------------

def _reflect(v: float, d: float, hi: float, lo: float = 0.0) -> tuple[float, float]:
    """KeepOnScreen. [RE-ECO] CONFIRMED rule (CForwardMovement::Process 0x1003f4fae-0x1003f50fd): a coordinate
    outside ``[lo, hi]`` (strict compares) is CLAMPED to the bound and that direction component negated (no mirrored
    overshoot). Bounds: :func:`screen_bounds`."""
    if v < lo:
        return f32(lo), -d
    if v > hi:
        return f32(hi), -d
    return v, d


#: [tv2-farm] CForwardMovement::Process 0x1003f4fd8 / 0x1003f501b: top + 30 (@0x100b0f0f0); inner x edge moved by
#: +10 (left edge, field 1) / -10 (right edge, field 0) (@0x100b16c90 = {10, -10}, indexed by ``slot == 0``).
_KEEP_TOP = 30.0
_KEEP_INNER = 10.0


def screen_bounds(side_index: int) -> tuple[float, float, float, float]:
    """KeepOnScreen rect ``(xmin, xmax, ymin, ymax)`` in the side frame. [tv2-farm] CONFIRMED
    (CForwardMovement::Process 0x1003f4fb8-0x1003f503c): the field's map-area rect (CMap+0x68 {left, right}, +0x70
    {top, bottom}; the trace header's rect0/rect1 = [16, 256] / [256, 496] x [0, 320], i.e. the side frame
    [0, SIDE_WIDTH] x [0, SIDE_HEIGHT]) with ``top + 30`` and the inner edge (toward the other field) moved 10 inward:
    field 1 x in [10, 240], field 0 x in [0, 230]. Trace btdb_20261017_030424 (field 1): a banana clamps at
    x = 240.0 exactly."""
    w, h = float(SIDE_WIDTH), float(SIDE_HEIGHT)
    if side_index == 0:
        return 0.0, w - _KEEP_INNER, _KEEP_TOP, h
    return _KEEP_INNER, w, _KEEP_TOP, h


@register_live("collectable")
def process_collectable(side, gd, ctx, c) -> None:  # noqa: ANN001 - LiveProcessor signature
    """[WS9] ``CCollectableTask::Process`` @0x1003b67f8: with Duration > 0, ``elapsed += dt`` and at ``elapsed >=
    Duration`` Collect() (GivesCashWhenExpired, +0x275) or Terminate, without moving; otherwise the movement runs
    (move, decay speed)."""
    if not c.alive:
        return
    if ctx.unknowns.assist_auto_collect:
        _collect(ctx.ms, gd, ctx, side, c)
        return
    if c.duration > 0.0:
        c.elapsed = f32(c.elapsed + ctx.dt)
        over = c.elapsed > c.duration if ctx.unknowns.collectable_expiry_compare == ">" else c.elapsed >= c.duration
        if over:
            from bloonsim.match.events import Event, EventKind

            if c.gives_cash_when_expired and c.uncollected:  # 0x1003b6877-0x1003b6887: +0x275 and +0x274
                _collect(ctx.ms, gd, ctx, side, c)
            else:
                c.alive = False
            ctx.emit(Event(kind=EventKind.COLLECTABLE_EXPIRED, tick=ctx.tick, player=c.owner_player,
                           side=side.index, data={"id": c.id, "value": c.value}))
            return
    if c.speed != 0.0 and c.moving:  # [tv2-farm] the movement runs only while +0x273 is set (0x1003b6849)
        # [tv2-farm] CForwardMovement::Process 0x1003f4f7e-0x1003f4faa: pos += dt * (speed * dir), dir = the stored
        # unit vector (+0x24/+0x28; a component is negated when KeepOnScreen clamps it)
        if c.dir_x == 0.0 and c.dir_y == 0.0:  # built from a heading only (a zero fire direction has Speed 0)
            c.dir_x, c.dir_y = f32(math.cos(c.heading)), f32(math.sin(c.heading))
        dx, dy = c.dir_x, c.dir_y
        c.x = f32(c.x + f32(f32(dx * c.speed) * ctx.dt))
        c.y = f32(c.y + f32(f32(dy * c.speed) * ctx.dt))
        if c.keep_on_screen:
            x0, x1, y0, y1 = screen_bounds(side.index)
            c.x, dx2 = _reflect(c.x, dx, x1, x0)
            c.y, dy2 = _reflect(c.y, dy, y1, y0)
            if dx2 != dx or dy2 != dy:
                c.dir_x, c.dir_y = dx2, dy2
                c.heading = f32(math.atan2(dy2, dx2))
        c.speed = f32(c.speed * c.speed_decay)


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


def collected_lives(gd: "GameData", c: CollectableState) -> int:
    """``GetLives`` as Collect() sends it (0x1003b675c-0x1003b6799): ``trunc(f32(f32(LivesMultiplier * lives) *
    health_gain))``; health gain = profile+0xcc ("GP_HG", 1.0; 0 under UseSingleLife, CGame::LoadGameProfile
    0x100215f0c; CGame::DisableHealthGain from ProcessSuddenDeath is not modelled, CONFORMANCE G7)."""
    gain = f32(0.0) if getattr(gd.rules, "use_single_life", False) else f32(1.0)
    return int(math.trunc(f32(f32(c.lives_multiplier * f32(float(c.lives))) * gain)))


def _run_subtasks(gd: "GameData", ctx: "StepContext", side: "SideState", c: CollectableState) -> None:
    """``CCollectableTask::CreateSubTasks`` @0x1003b6a08: every child (no subtask filter: ConstructSubTasks(.., null)),
    each fired with ``FireAt(nullptr, position, direction)`` in list order (TextEffect text is visual only)."""
    from bloonsim.engine.tasks import TaskContext, lookup_task, run_tasks

    children: tuple[Any, ...] = c.children
    if c.ref:
        try:
            from bloonsim.engine.towers import ctx_policy

            children = tuple(lookup_task(gd, c.ref, c.path, ctx_policy(ctx)).children)
        except (KeyError, IndexError):
            return
    if not children:
        return
    tower = side.towers.get(c.owner_tower)
    tctx = TaskContext(side=side, gd=gd, ctx=ctx, owner_player=c.owner_player, tower=tower,
                       weapon_slot=c.weapon_slot, origin=(c.x, c.y), target_point=(c.x, c.y),
                       path=c.path, ref=c.ref)
    run_tasks(children, tctx)


def _collect(ms: "MatchState", gd: "GameData", ctx: "StepContext", side: "SideState", c: CollectableState) -> float:
    """[WS9] ``CCollectableTask::Collect`` @0x1003b6650 (CONFIRMED): BonusMultiplierForManualCollection (+0x278) > 0
    and not ``Duration < elapsed`` -> MoneyMultiplier += bonus (0x1003b6676-0x1003b66a5); money event
    (``trunc(Mod.CollectableMoney(money) * MoneyMultiplier)``); lives event if lives != 0 (``CGiveLivesEvent`` with
    LimitHealth, :func:`match.economy.give_lives`); CreateSubTasks; Terminate."""
    from bloonsim.match.economy import give_lives
    from bloonsim.match.events import Event, EventKind

    if not c.alive:
        return 0.0
    c.alive = False
    if c.bonus_manual > 0.0 and not (c.duration < c.elapsed):
        c.money_multiplier = f32(f32(c.money_multiplier) + c.bonus_manual)
    amount = _pay(ms, ctx, side, c)
    if c.lives != 0:
        give_lives(ms, gd, ctx, c.owner_player, collected_lives(gd, c), c.limit_health)
    ctx.emit(Event(kind=EventKind.COLLECTED, tick=ctx.tick, player=c.owner_player, side=side.index,
                   data={"id": c.id, "amount": amount, "x": c.x, "y": c.y}))
    _run_subtasks(gd, ctx, side, c)
    return amount


def collectables_of(side: "SideState", player: int | None = None) -> list[CollectableState]:
    """Alive pickups of the field in task order (optionally only ``player``'s)."""
    out = [t for t in side.tasks.values() if getattr(t, "kind", None) == "collectable" and t.alive]
    out.extend(t for t in side.pending_tasks if getattr(t, "kind", None) == "collectable" and t.alive)
    if player is not None:
        out = [c for c in out if c.owner_player == player]
    return out


#: [tv2-farm] Click/tap collection radius: CGameHudScreen::CollectableInput 0x10056b96e loads 50.0 (@0x100b0e494) for
#: FindTasksInRange(collectables, touch position, 50); the pickups' own CollectionRadius is not used on that path.
CLICK_COLLECT_RADIUS = 50.0


def collect_at(ms: "MatchState", gd: "GameData", ctx: "StepContext", player: int, x: float, y: float) -> float:
    """A click/tap at the point: collect the player's pickups within 50 of it at once; returns the cash gained.

    [tv2-farm] CONFIRMED ``CGameHudScreen::CollectableInput`` @0x10056b846 (touch path, 0x10056b91f-0x10056b9cf):
    ``CWeaponTaskManager::FindTasksInRange`` @0x1001716a6 keeps tasks with ``(dx*dx + dy*dy) <= 50*50`` (float32,
    dx = task - point) in task order, and each still-uncollected one (+0x274) is ``Collect()``ed.
    The mouse-hover path of the same function is :func:`hover_collect` (action ``HoverCollect``)."""
    side = ms.sides[player]
    total = 0.0
    px, py = f32(x), f32(y)
    r2 = f32(CLICK_COLLECT_RADIUS * CLICK_COLLECT_RADIUS)
    for c in collectables_of(side, player):
        if not c.uncollected:  # claimed by a cursor pull (+0x274 test, 0x10056b9bd)
            continue
        dx, dy = f32(c.x - px), f32(c.y - py)
        if f32(f32(dx * dx) + f32(dy * dy)) <= r2:
            total += _collect(ms, gd, ctx, side, c)
    return total


def collect_ids(ms: "MatchState", gd: "GameData", ctx: "StepContext", player: int, ids: tuple[int, ...]) -> float:
    """[collects] A recorded pickup event (replay event 31) replayed: the player's own uncollected pickups whose id is
    listed are ``Collect()``ed, in task order (``fs_collectables.cpp`` col_collect_ids); returns the cash gained."""
    side = ms.sides[player]
    want = set(int(i) for i in ids)
    total = 0.0
    for c in collectables_of(side, player):
        if c.uncollected and int(c.id) in want:
            total += _collect(ms, gd, ctx, side, c)
    return total


# ------------------------------------------------------------------------------------------------------------------
# Cursor (mouse-hover) collection: CCollectCollectableTask
# ------------------------------------------------------------------------------------------------------------------

#: [tv2-farm] CGameHudScreen::CollectableInput 0x10056b892 stores the pair @0x100b23de0 = (600, 20) at +0x1e8/+0x1ec:
#: pull speed (MoveTarget 0x1003b7c4e) and claim range (FindTarget: Mod.TargetRange(+0x1ec), 0x1003b7a53)
HOVER_PULL_SPEED = 600.0
HOVER_CLAIM_RANGE = 20.0
#: MoveTarget 0x1003b7cb1: arrival when (cursor - pos)^2 <= 4.0 (@0x100b14128)
_HOVER_ARRIVE_D2 = 4.0


@dataclass(slots=True)
class HoverCollectState:
    """A ``CCollectCollectableTask`` (ctor @0x1003b7742) made by a cursor sample: +0x1d8 target pickup, +0x1e0
    cursor, +0x20c delay (0), +0x210 elapsed. Follows the player's cursor (+0x214 set by the HUD)."""

    id: int
    owner_player: int
    target: int
    cx: float
    cy: float
    elapsed: float = 0.0
    delay: float = 0.0
    owner_tower: int = 0
    kind: str = "hover_collect"
    alive: bool = True
    remove_on_round_end: bool = False
    #: +0x1e8 pull speed: 600 for the cursor (HUD), the task's ``Speed`` for a farmer (ReadTask 0x1000b22af)
    speed: float = HOVER_PULL_SPEED
    #: +0x214 "cursor task": Process re-reads the cursor every tick; False for a weapon-fired (farmer) task, whose
    #: point is the farmer's position
    follows_cursor: bool = True


def hover_collect(ms: "MatchState", gd: "GameData", ctx: "StepContext", player: int, x: float, y: float,
                  claim: bool = True) -> bool:
    """The cursor at (x, y): ``CGameHudScreen::CollectableInput`` @0x10056b846, mouse input mode ([input+0x54] == 1):
    a new ``CCollectCollectableTask`` whose ``FireAt`` @0x1003b7936 takes the cursor as its position and runs
    ``FindTarget`` @0x1003b7a0c: ``FindTasksInRange(collectables, cursor, Mod.TargetRange(20))`` (task order,
    ``dx*dx + dy*dy <= r*r``), the first pickup that is alive and uncollected (+0x274) -- ClickOnly (+0x27d) pickups
    pass too, the task being a cursor one (+0x214). Claimed -> its +0x274 is cleared and the task is added (it runs in
    this tick's task pass, after the pickup's own Process); none -> the task terminates at once. The player's other
    running pulls follow the cursor (Process 0x1003b7b0b re-reads it every tick). Returns whether a pickup was claimed.
    ``claim`` False: the cursor moves, no new task (``actions.HoverCollect.claim``)."""
    from bloonsim.engine.modifiers import add_live_task

    side = ms.sides[player]
    px, py = f32(x), f32(y)
    for t in list(side.tasks.values()) + list(side.pending_tasks):
        if getattr(t, "kind", None) == "hover_collect" and t.alive and t.owner_player == player and t.follows_cursor:
            t.cx, t.cy = px, py
    if not claim:
        return False
    r2 = f32(f32(HOVER_CLAIM_RANGE) * f32(HOVER_CLAIM_RANGE))
    for c in [t for t in side.tasks.values() if getattr(t, "kind", None) == "collectable"]:
        if not c.alive or not c.uncollected or c.owner_player != player:
            continue
        dx, dy = f32(c.x - px), f32(c.y - py)
        if f32(f32(dx * dx) + f32(dy * dy)) <= r2:
            c.uncollected = False
            add_live_task(side, ctx, HoverCollectState(id=ctx.new_id(), owner_player=player, target=c.id, cx=px, cy=py))
            return True
    return False


def fire_collect_collectables(task: "TaskSpec", tctx: "TaskContext") -> bool:
    """Weapon task ``CollectCollectables`` (Monkey Farmer, Robo Farmer; the Bloonchipper's inactive slot): one
    ``CCollectCollectableTask`` per weapon fire. ES §6.4b, CONFIRMED from the binary:

    * ReadTask 0x1000b2256-0x1000b2386: ``Range`` -> +0x1ec, ``Speed`` -> +0x1e8, ``CollectionDelay`` -> +0x20c
      (optional), ``AnimateOnCollection`` -> +0x208 (visual); all read raw (no 0.625 scale, ``data.units``). The
      ctor (@0x1003b7742) zeroes everything, so +0x214 "cursor task" is 0.
    * ``FireAt`` @0x1003b7936 with +0x214 clear: the point +0x1e0 = ``CWeapon::GetUserTower()->GetPosition()`` (the
      farmer itself, not the launch point), the task moves there, then ``FindTarget`` @0x1003b7a0c:
      ``FindTasksInRange(collectables, position, Mod.TargetRange(Range))`` (the task's modifier stack +0x180, the
      fire-time snapshot) and the first pickup in task order that is alive (+0xf0 clear), uncollected (+0x274) and
      not ClickOnly (+0x27d; only cursor tasks take those). Claimed -> its +0x274 is cleared and the task lives;
      none -> Terminate at once.
    * Process / MoveTarget / Collect as the cursor pull (:func:`process_hover_collect`) with delay CollectionDelay,
      speed Speed and the farmer's position as the fixed end point.

    Returns whether a pickup was claimed. Trace btdb_20261017_164552 (field 1): the farmer placed at tick 250 fires
    every 2 ticks from 251; a claimed pull is listed alive, the others are listed once, already dead."""
    from bloonsim.engine.tasks import add_live_task, snap_value

    side, ctx = tctx.side, tctx.ctx
    tower = tctx.tower
    if tower is None:
        ctx.report_unimplemented("CollectCollectables without tower")
        return False
    p = task.params
    px, py = f32(tower.x), f32(tower.y)
    rng = f32(float(snap_value(tctx.modifier_snapshot, "TargetRange", f32(float(p.get("Range", 0.0))))))
    r2 = f32(rng * rng)
    for c in collectables_of(side):
        if not c.uncollected or c.click_only:
            continue
        dx, dy = f32(c.x - px), f32(c.y - py)
        if f32(f32(dx * dx) + f32(dy * dy)) <= r2:
            c.uncollected = False
            add_live_task(side, ctx, HoverCollectState(
                id=ctx.new_id(), owner_player=tctx.owner_player, target=c.id, cx=px, cy=py,
                delay=f32(float(p.get("CollectionDelay", 0.0))), owner_tower=tower.id,
                speed=f32(float(p.get("Speed", 0.0))), follows_cursor=False))
            return True
    return False


def _move_target(st: HoverCollectState, c: CollectableState, dt: float) -> bool:
    """``CCollectCollectableTask::MoveTarget`` @0x1003b7bbe (float32): ``d = cursor - pos``, ``dir = d / sqrtf(dx*dx +
    dy*dy)`` (divisor 1 when 0, @0x100b0da40); ``pos += dt * (speed * dir)`` (+0x1e8: 600 cursor, Speed farmer); then ``e = cursor - pos``: arrived when
    ``e.x*e.x + e.y*e.y <= 4`` or ``e.x*dir.x + dir.y*e.y < 0`` (passed the cursor) -> pos = cursor."""
    dx, dy = f32(st.cx - c.x), f32(st.cy - c.y)
    ln = f32(math.sqrt(f32(f32(dx * dx) + f32(dy * dy))))
    if ln == 0.0:
        ln = f32(1.0)
    ux, uy = f32(dx / ln), f32(dy / ln)
    sp = f32(st.speed)
    c.x = f32(c.x + f32(f32(dt) * f32(sp * ux)))
    c.y = f32(c.y + f32(f32(dt) * f32(sp * uy)))
    ex, ey = f32(st.cx - c.x), f32(st.cy - c.y)
    if f32(_HOVER_ARRIVE_D2) >= f32(f32(ex * ex) + f32(ey * ey)) or f32(f32(ex * ux) + f32(uy * ey)) < 0.0:
        c.x, c.y = f32(st.cx), f32(st.cy)
        return True
    return False


@register_live("hover_collect")
def process_hover_collect(side, gd, ctx, st) -> None:  # noqa: ANN001 - LiveProcessor signature
    """``CCollectCollectableTask::Process`` @0x1003b7afa: target gone or dead -> Terminate; ``elapsed += dt``; once
    ``elapsed >= delay``: the pickup's own movement stops (+0x273 = 0), MoveTarget, and on arrival
    ``CCollectCollectableTask::Collect`` @0x1003b7cfe (``CCollectableTask::Collect`` + the network event) and
    Terminate."""
    if not st.alive:
        return
    c = side.tasks.get(st.target)
    if c is None or not getattr(c, "alive", False):
        st.alive = False
        return
    st.elapsed = f32(st.elapsed + ctx.dt)
    if st.elapsed < st.delay:
        return
    c.moving = False
    if _move_target(st, c, ctx.dt):
        _collect(ctx.ms, gd, ctx, side, c)
        st.alive = False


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
