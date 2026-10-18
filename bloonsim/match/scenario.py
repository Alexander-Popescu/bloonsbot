"""Build a ``MatchState`` from a position description (no game history).  [WS5]

Used by the bot's analyzers (turn a World Model, including estimated opponent cash bounds, into a simulatable
state), by tests (one tower vs one bloon), and by the conformance suite. A scenario never bypasses rules that
matter for the outcome: towers are created with ``engine.towers.create_tower`` and placements are checked
unless ``trust_positions`` is set.

Construction order (WS5):
1. ``match.new_state(config)`` (validates the config).
2. Players: cash, income, lives, income timer; power trackers (``uses``; ``elapsed`` = seconds since the last use,
   or since the match start for an unused power, as float32).
3. Towers per side in the given order (= placement order): ``create_tower`` at ``(x, y)`` (placement checked
   unless ``trust_positions``), then ``apply_upgrade`` for each path of ``upgrade_seq`` in purchase order.
   ``total_spent`` defaults to base cost + listed upgrade prices x PriceModifier. ``targeting`` is set if given.
4. Round: with ``round > 0`` the round is started on both fields through ``match.rounds.start_round`` (load the
   waves, round hooks, reseed every tower in global order) when ``natural_waves == "from_round"``; with
   ``"none"`` only the round counters are set and no natural wave is loaded. A tower's explicit ``rng_state``
   is applied after the round start.
   ``time_into_round > 0`` needs ``engine.spawning.fast_forward_natural_waves(side, gd, ctx, seconds)`` (WS2,
   proposed): until it exists it is reported as UNIMPLEMENTED and the waves start from the round start. The
   match clock is set to ``time_into_round`` (the absolute time of a scenario is not meaningful).
5. Incoming sends: ``engine.spawning.enqueue_sent_wave`` on the receiving side, in order (sender = the other
   player).
6. Extra bloons: ``engine.bloons.add_bloon``, then distance/route/health are overwritten from the spec.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from bloonsim.match.config import MatchConfig

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.state import MatchState


@dataclass(frozen=True, slots=True)
class TowerSpec:
    type_name: str
    x: float
    y: float
    upgrade_seq: tuple[int, ...] = ()  # purchase order of paths (incremental upgrade model, ES §6.1)
    targeting: str | None = None
    total_spent: float | None = None  # None = combo cost
    rng_state: int | None = None  # None = assign by the round-start reseed order


@dataclass(frozen=True, slots=True)
class BloonSpec:
    type_name: str
    route: int  # start node
    distance: float
    camo: bool = False
    regrow: bool = False
    sent: bool = False
    health: float | None = None  # None = fresh layer HP


@dataclass(frozen=True, slots=True)
class PlayerSpec:
    cash: float
    income: float
    lives: int
    towers: tuple[TowerSpec, ...] = ()
    power_uses: dict[str, int] = field(default_factory=dict)  # power -> uses already spent
    power_elapsed: dict[str, float] = field(default_factory=dict)  # power -> seconds since last use
    income_timer: float = 0.0


@dataclass(frozen=True, slots=True)
class Scenario:
    config: MatchConfig
    round: int
    time_into_round: float  # seconds since the round started (natural waves fast-forwarded to this point)
    players: tuple[PlayerSpec, PlayerSpec]
    bloons: tuple[tuple[BloonSpec, ...], tuple[BloonSpec, ...]] = ((), ())  # per side, extra bloons
    incoming_sends: tuple[tuple[str, ...], tuple[str, ...]] = ((), ())  # per side, queued bloonsets
    natural_waves: str = "from_round"  # "from_round" | "none" (isolate a test)
    trust_positions: bool = False


def default_total_spent(gd: "GameData", type_name: str, seq: tuple[int, ...]) -> float:
    """Base cost plus the listed price of every bought tier, times PriceModifier (no village discount)."""
    tdef = gd.towers[type_name]
    total = float(tdef.base_cost)
    counts = [0, 0]
    for path in seq:
        counts[path] += 1
        total += float(tdef.upgrade_prices[path][counts[path] - 1])
    return total * float(gd.rules.price_modifier)


def build_state(scenario: Scenario, gd: "GameData") -> "MatchState":
    import numpy as np

    from bloonsim.engine import bloons as eb
    from bloonsim.engine import placement, spawning, towers
    from bloonsim.engine.phases import StepContext
    from bloonsim.f32 import f32
    from bloonsim.match import rounds
    from bloonsim.match.match import new_state

    if scenario.natural_waves not in ("from_round", "none"):
        raise ValueError(f"natural_waves must be 'from_round' or 'none', got {scenario.natural_waves!r}")
    ms = new_state(scenario.config, gd)
    ctx = StepContext(ms=ms, gd=gd, tick=0)

    # 2. players
    for i, ps in enumerate(scenario.players):
        p = ms.players[i]
        p.cash, p.income, p.lives = float(ps.cash), float(ps.income), int(ps.lives)
        p.income_timer = f32(ps.income_timer)
        names = {t.power for t in p.powers}
        for name in list(ps.power_uses) + list(ps.power_elapsed):
            if name not in names:
                raise ValueError(f"player {i}: power {name!r} is not in the effective loadout")
        for t in p.powers:
            if t.power in ps.power_uses:
                t.uses = int(ps.power_uses[t.power])
            if t.power in ps.power_elapsed:
                t.elapsed = f32(ps.power_elapsed[t.power])

    # 3. towers
    rng_overrides: list[tuple[int, int, int]] = []
    for i, ps in enumerate(scenario.players):
        side = ms.sides[i]
        for spec in ps.towers:
            if spec.type_name not in ms.config.loadouts[i].towers:
                raise ValueError(f"player {i}: tower {spec.type_name!r} is not in the loadout")
            x, y = f32(spec.x), f32(spec.y)
            if not scenario.trust_positions:
                chk = placement.can_place(side, gd, ms.config.map_name, spec.type_name, x, y)
                if not chk.ok:
                    raise ValueError(f"player {i}: cannot place {spec.type_name} at ({spec.x}, {spec.y}): "
                                     f"{chk.reason}")
            tdef = gd.towers[spec.type_name]
            base = float(tdef.base_cost) * float(gd.rules.price_modifier)
            t = towers.create_tower(side, gd, ctx, spec.type_name, x, y, owner=i, price_paid=base)
            counts = [0, 0]
            for path in spec.upgrade_seq:
                counts[path] += 1
                price = float(tdef.upgrade_prices[path][counts[path] - 1]) * float(gd.rules.price_modifier)
                towers.apply_upgrade(side, gd, ctx, t, path, price)
            t.total_spent = float(spec.total_spent) if spec.total_spent is not None else \
                default_total_spent(gd, spec.type_name, tuple(spec.upgrade_seq))
            if spec.targeting is not None:
                t.targeting = spec.targeting
            if spec.rng_state is not None:
                rng_overrides.append((i, t.id, int(spec.rng_state)))

    # 4. round
    if scenario.round > 0:
        if scenario.natural_waves == "from_round":
            rounds.start_round(ms, gd, ctx, scenario.round)
            if scenario.time_into_round > 0:
                ff = getattr(spawning, "fast_forward_natural_waves", None)
                if ff is None:
                    ctx.report_unimplemented("scenario.time_into_round (engine.spawning.fast_forward_natural_waves)")
                else:
                    for side in ms.sides:
                        ff(side, gd, ctx, float(scenario.time_into_round))
        else:
            ms.round.current = scenario.round
            for side in ms.sides:
                side.round.round = scenario.round
                side.round.active = True
    for i, tid, state in rng_overrides:
        tw = ms.sides[i].towers[tid]
        tw.rng_state = state
    for p in ms.players:
        p.game_time = float(scenario.time_into_round)
    ms.round.round_started_at = 0.0

    # 5. incoming sends
    for i, names in enumerate(scenario.incoming_sends):
        for name in names:
            # the receiver never refuses a wave (ES §8.2); a scenario stays within what a sender's check allows
            if spawning.is_send_queue_full(ms.sides[i]):
                raise ValueError(f"side {i}: send queue full while adding {name!r}")
            spawning.enqueue_sent_wave(ms.sides[i], gd, ctx, name, camo=False, regrow=False, sender=1 - i)

    # 6. extra bloons
    for i, specs in enumerate(scenario.bloons):
        side = ms.sides[i]
        for bs in specs:
            bid = eb.add_bloon(side, gd, ctx, bs.type_name, sent=bs.sent, camo=bs.camo, regrow=bs.regrow)
            row = side.bloons.row_of(bid)
            side.bloons.route[row] = int(bs.route)
            side.bloons.distance[row] = f32(bs.distance)
            eb._update_positions(side, eb.field_routes(side, gd, ctx), np.array([row]),  # x, y, underground
                                 eb.tables(gd).can_go_underground)
            if bs.health is not None:
                side.bloons.health[row] = f32(bs.health)
    return ms
