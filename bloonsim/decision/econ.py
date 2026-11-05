"""The economy planner: farm investment futures (docs/decision/ECONOMY_PLANNER_2026-11-05.md).

Owner, E10 matches 12 / 13: "are you not simulating futures with banana farm investments? there are optimal play
methods for banana farms". Among the economy moves affordable now or within one round, which one leaves us the most
money at a horizon, given that the board survives the field and the reserves stand? For each candidate move m:

    V(m) = cash_H + (uncollected_H + expired_H) x collect_rate + bank_H + income_H x P_rem
           + farm_rate_H x R_rem x collect_rate + sell_H

``sell_H`` (``econ.sell_value``, owner 2026-11-05): the eco towers' sell-back at H, the engine's rule
(``engine.towers.sell_value``: trunc(total spent x SellPriceModifier), CGameRules::CalculateTowerSellPrice; the kill
finder's sells and ``scan.sell_to_defend`` use the same): a farm tier is an asset the bot can sell, so its downside is
the sell loss, not its price.

read at the horizon tick H (the second round start after the purchase, capped at ``econ.horizon_max_ticks``) from a
fork of the real engine on the decision's belief (``VulnForker.run_econ``) with the move's purchase applied at
``t + latency``. The fork does not collect: its bananas are the alive ones at H plus the ones that expired on the way
(§6 (a): the real collector picks them up, ``collect_rate``). ``P_rem`` / ``R_rem``: the income payouts / rounds from
H to the pro p50 game length (``econ.game_len_round``, at least ``econ.min_rem_rounds``); ``farm_rate``: MaxShots x
MoneyRange x MoneyMultiplier of every farm from the game data (``opponent._farm_value_per_round``).

Candidates (``econ.moves``): ``hold`` (the baseline fork), ``eco`` (the eco rung's chain valued analytically: an eco
send changes the economy, not the field: ``E(n) = n x (income_change x (P(t_send -> H) + P_rem) - cost)``), ``farm``
(farm #k placed, the next main-path tier of each farm level; forked, the leftover's eco chain added) and ``wait``
(the cheapest farm move not affordable now that the baseline's cash reaches within ``econ.wait_rounds`` round: bought
at that payout in its fork, eco held until then). Survival is a constraint, never a value: a move's leftover must
cover the reserves (threat + kill due) and its fork must lose at most ``max_loss`` lives and not die.

Pure functions (values, candidates, choice) are separated from :func:`plan` (the forks) so the rule tests need no
engine.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Sequence

#: the knobs (``econ.*`` in pro.json; these are the fallbacks when a knob is absent, the pro.json notes cite sources)
DEFAULTS: dict[str, Any] = {
    "on": False, "moves": ("hold", "eco", "farm", "wait"), "max_moves": 4, "max_farms": 3, "bank": False,
    "wait_rounds": 1, "horizon_max_ticks": 4800, "period_ticks": 600, "max_age_ticks": 900, "margin": 50.0,
    "enact_ticks": 48, "collect_ticks": 48, "collect_rate": 0.98, "expired_warn": 0.1, "game_len_round": 19,
    "min_rem_rounds": 3, "rem_from_curve": True, "sell_value": True, "match_his_farms": True, "farm_cap": 9,
}


def knob(b: Any, name: str) -> Any:
    """``econ.<name>`` from the behaviour (``Behaviour.get``), else :data:`DEFAULTS`."""
    d = DEFAULTS[name]
    if b is None:
        return d
    try:
        v = b.get(f"econ.{name}", d)
    except Exception:  # noqa: BLE001 - a stub behaviour
        return d
    return d if v is None else v


@dataclass(frozen=True, slots=True)
class EconMove:
    """One candidate. ``kind``: hold / eco / farm / wait; ``key``: ``hold``, ``eco``, ``farm:place``,
    ``farm:up:<id>:<path>``, ``wait:<farm key>``; ``action``: the farm purchase (None for hold / eco); ``after``:
    the farm's (type, p1, p2) once bought (None for a placement's new farm: ``(type, 0, 0)``); ``n_eco``: the eco
    sends the move's leftover pays (eco: the chain itself)."""

    kind: str
    key: str
    cost: float = 0.0
    action: Any = None
    label: str = ""
    before: tuple[str, int, int] | None = None
    after: tuple[str, int, int] | None = None
    n_eco: int = 0
    afford_tick: int | None = None


@dataclass(slots=True)
class MoveValue:
    move: EconMove
    value: float
    outcome: Any = None  # the move's EconOutcome (hold / farm / wait), None for eco (analytic)
    eco: float = 0.0  # E(n) added
    ok: bool = True  # the survival / reserve constraints hold
    why: str = ""
    cached: bool = False

    def as_dict(self) -> dict[str, Any]:
        o = self.outcome
        return {"move": self.move.key, "cost": round(self.move.cost, 2), "value": round(self.value, 1),
                "eco": round(self.eco, 1), "n_eco": self.move.n_eco, "ok": self.ok, "why": self.why,
                "cash_H": round(o.cash, 2) if o is not None else None,
                "income_H": round(o.income, 2) if o is not None else None,
                "uncollected": round(o.uncollected, 2) if o is not None else None,
                "expired": round(o.expired, 2) if o is not None else None,
                "bank": round(o.bank, 2) if o is not None else None,
                "sell": round(float(getattr(o, "sell", 0.0)), 2) if o is not None else None,
                "lives_lost": o.lives_lost if o is not None else None,
                "afford_tick": self.move.afford_tick, "cached": self.cached}


@dataclass(slots=True)
class EconVerdict:
    tick: int
    round: int
    best: EconMove
    values: list[MoveValue] = field(default_factory=list)
    horizon_tick: int = 0
    forks: int = 0
    ticks: int = 0
    cash: float = 0.0
    free: float = 0.0
    reserves: float = 0.0
    income: float = 0.0
    sig: Any = None
    notes: list[str] = field(default_factory=list)
    wall_s: float = 0.0
    rate_ours: float | None = None  # economy_rate: income + farms + bank per round (ours / his visible board)
    rate_his: float | None = None
    eco_send: str = ""
    eco_quota: int = 0

    def value_of(self, key: str) -> float | None:
        return next((v.value for v in self.values if v.move.key == key), None)

    def answer(self) -> str:
        best = self.value_of(self.best.key)
        rows = " | ".join(f"{v.move.key} {v.value:.0f}{'' if v.ok else ' x'}" for v in self.values)
        return f"{self.best.key} {best if best is None else round(best)} | {rows}"


def econ_key(move_key: str) -> tuple[str, str]:
    return ("econ", str(move_key))


# ------------------------------------------------------------------------------------------------------------------
# the values (pure)
# ------------------------------------------------------------------------------------------------------------------

def payouts_between(pays: Iterable[int], t0: int, t1: int) -> int:
    """Income payouts in ``[t0, t1)`` (a purchase in APPLY_ACTIONS of tick t counts for the payout of tick t)."""
    return sum(1 for p in pays if int(t0) <= int(p) < int(t1))


def eco_value(n: int, *, cost: float, income_change: float, payouts: float, p_rem: float) -> float:
    """``E(n) = n x (income_change x (P(t_send -> H) + P_rem) - cost)`` (exact: the income rule is a timer)."""
    return float(max(0, int(n))) * (float(income_change) * (float(payouts) + float(p_rem)) - float(cost))


def eco_chain(free: float, reserves: float, cost: float, quota: int) -> int:
    """The eco sends the cash above the reserves pays, at most ``quota`` (the window quota / target licence)."""
    if cost <= 0 or quota <= 0:
        return 0
    return max(0, min(int(quota), int(math.floor((float(free) - float(reserves)) / float(cost) + 1e-9))))


def round_ticks(gd: Any, rnd: int) -> int:
    """A round's length in ticks: its spawn window + the both-complete gap (``checkpoints.round_windows``)."""
    from bloonsim.constants import DT, NEXT_ROUND_BOTH_COMPLETE_HOST_LAST_S
    from bloonsim.decision.checkpoints import round_windows

    return int(math.ceil((round_windows(gd, int(rnd)) + NEXT_ROUND_BOTH_COMPLETE_HOST_LAST_S) / DT))


def rem_rounds(round_h: int, game_len_round: int, min_rem: int, curve_rem: float | None = None) -> int:
    """Rounds from H to the pro p50 game length, at least ``min_rem`` (a match past r19 continues) and at least the
    p50 remaining rounds of the pro matches that reached ``round_h`` (``curve_rem``: farm_curve.json ``rem_rounds``;
    r13: 7, r16: 5, r22: 5; ``econ.rem_from_curve``)."""
    r = max(int(min_rem), int(game_len_round) - int(round_h))
    return max(r, int(curve_rem)) if curve_rem is not None else r


FARM_CURVE = None


def load_farm_curve() -> dict[str, Any]:
    """``bloonsim/decision/farm_curve.json`` (``tools/farm_timing_stats.py``), cached; {} when absent."""
    global FARM_CURVE
    if FARM_CURVE is None:
        import json
        from pathlib import Path

        p = Path(__file__).with_name("farm_curve.json")
        try:
            FARM_CURVE = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            FARM_CURVE = {}
    return FARM_CURVE


def curve_rem_rounds(round_h: int) -> float | None:
    """The p50 remaining rounds of the pro matches that reached ``round_h`` (None: no row)."""
    rows = load_farm_curve().get("rounds") or {}
    row = rows.get(str(int(round_h)))
    if row is None and rows:
        row = rows.get(str(max(int(k) for k in rows)))
    try:
        return float(row["rem_rounds"]["p50"]) if row else None
    except (KeyError, TypeError, ValueError):
        return None


def rem_payouts(gd: Any, round_h: int, r_rem: int, period_s: float = 6.0) -> float:
    """Income payouts in the ``r_rem`` rounds from ``round_h`` (the rounds table's lengths / the payout period)."""
    from bloonsim.constants import DT

    ticks = sum(round_ticks(gd, int(round_h) + k) for k in range(max(0, int(r_rem))))
    return float(ticks) / (float(period_s) / float(DT))


MOAB_CLASS = ("MOAB", "BFB", "ZOMG", "DDT")


def moab_class(composition: Iterable[tuple[str, int]]) -> bool:
    """A plan composition with a MOAB-class send (MOAB / BFB / ZOMG / DDT group)."""
    return any(any(m in str(k).upper() for m in MOAB_CLASS) for k, _ in composition)


def send_penalty(eco: float, rnd: int, b: Any = None, gd: Any = None, payouts: float | None = None
                 ) -> tuple[float, int, float]:
    """[kill.effective_cost] The income a rush costs over the rest of the match: ``(loss per payout, remaining
    rounds, total)``. ``eco`` is the plan's income delta (``RushPlan.eco`` = the send catalogue's per-send income
    change summed; negative for MOAB-class sends: the engine's ``update_income`` on a send); the remaining rounds are
    the planner's (:func:`rem_rounds`, ``econ.game_len_round`` / ``min_rem_rounds`` / farm_curve.json), the payouts
    in them :func:`rem_payouts` (``payouts`` overrides). A plan that raises income costs nothing more."""
    loss = max(0.0, -float(eco or 0.0))
    r_rem = rem_rounds(int(rnd), int(knob(b, "game_len_round")), int(knob(b, "min_rem_rounds")),
                       curve_rem_rounds(int(rnd)) if knob(b, "rem_from_curve") else None)
    if loss <= 0:
        return 0.0, r_rem, 0.0
    if payouts is None:
        try:
            payouts = rem_payouts(gd, int(rnd), r_rem)
        except Exception:  # noqa: BLE001 - no rounds table (no game data): no penalty priced
            payouts = 0.0
    return loss, r_rem, loss * float(payouts)


def farm_rate(gd: Any, farms: Iterable[tuple[str, int, int]]) -> float:
    """Bananas per round of ``farms`` ((type, p1, p2)): MaxShots x MoneyRange x MoneyMultiplier from the game data."""
    from bloonsim.decision.opponent import _farm_value_per_round

    return sum(_farm_value_per_round(id(gd), gd, str(t), int(a), int(b)) for t, a, b in farms)


def economy_parts(board: Iterable[Any] | None, income: float | None, gd: Any, rnd: int | None = None
                  ) -> dict[str, float]:
    """One side's economy per round (owner 2026-11-05: "are you bundling farm income with eco to give an overall eco
    score to both players to compare"): ``income`` = the game's income x the payouts in round ``rnd`` (its length
    from the rounds table / ``give_cash_timer``), ``farms`` = every eco tower's bananas per round from the tier data
    (:func:`farm_rate`, the planner's rate; a bank's deposits are its Collectables), ``bank`` = the banks' interest
    per round where the board carries balances (``TowerState.bank``: balance x (InterestMultiplier - 1), capped at
    MaxMoney; a view without balances counts 0). ``board``: towers with ``type_name`` / ``p1`` / ``p2`` (an
    Observation's ``TowerView`` or the engine's ``TowerState``); None (hidden) counts no towers."""
    from bloonsim.constants import DT
    from bloonsim.decision.reactions import ECO_TOWERS

    eco = {t for t in ECO_TOWERS if t in gd.towers}
    towers = [t for t in (board or ()) if getattr(t, "type_name", "") in eco
              and getattr(t, "kind", "tower") in ("tower", None)]
    r = int(rnd) if rnd is not None and int(rnd) >= 1 else 10
    period = float(getattr(gd.rules, "give_cash_timer", 6.0) or 6.0)
    pays = float(round_ticks(gd, r)) / (period / float(DT))
    inc = float(income or 0.0) * pays
    farms = farm_rate(gd, [(str(t.type_name), int(t.p1), int(t.p2)) for t in towers])
    bank = 0.0
    for t in towers:
        b = getattr(t, "bank", None)
        if b is None:
            continue
        bal = float(getattr(b, "balance", 0.0) or 0.0)
        cap = float(getattr(b, "max_money", 0.0) or 0.0)
        grown = bal * float(getattr(b, "interest_multiplier", 1.0) or 1.0)
        bank += max(0.0, (min(grown, cap) if cap > 0 else grown) - bal)
    return {"income": inc, "farms": farms, "bank": bank, "total": inc + farms + bank, "farm_count": float(len(towers))}


def economy_rate(board: Iterable[Any] | None, income: float | None, gd: Any, rnd: int | None = None) -> float:
    """One side's economy in $ per round: income + farms + bank interest (:func:`economy_parts`)."""
    return economy_parts(board, income, gd, rnd)["total"]


def max_farms_for(k: dict[str, Any], ours: float | None, his: float | None, his_farms: int) -> int:
    """The farm count the candidates may place up to: ``econ.max_farms`` (the pro p90 of farms held), and with
    ``econ.match_his_farms`` while his economy rate exceeds ours, his visible farm count (match 13: his nine farms at
    2-4 vs our three, his income 3,930 vs our 1,287 at r27), never above ``econ.farm_cap``."""
    n = int(k.get("max_farms", DEFAULTS["max_farms"]))
    if (k.get("match_his_farms", DEFAULTS["match_his_farms"]) and ours is not None and his is not None
            and float(his) > float(ours)):
        n = max(n, int(his_farms))
    return min(n, int(k.get("farm_cap", DEFAULTS["farm_cap"])))


def terminal_value(o: Any, *, rate: float, r_rem: float, p_rem: float, collect_rate: float,
                   income_mult: float = 1.0, sell: bool = False) -> float:
    """V's fork part: ``cash_H + (uncollected + expired) x collect_rate + bank_H + income_H x P_rem + farm_rate x
    R_rem x collect_rate`` (+ ``sell_H``, the farms' sell-back at H, with ``sell``: ``econ.sell_value``)."""
    v = (float(o.cash) + (float(o.uncollected) + float(o.expired)) * float(collect_rate) + float(o.bank)
         + float(o.income) * float(income_mult) * float(p_rem) + float(rate) * float(r_rem) * float(collect_rate))
    return v + (float(getattr(o, "sell", 0.0) or 0.0) if sell else 0.0)


def farms_after(farms: Sequence[tuple[str, int, int]], move: EconMove) -> list[tuple[str, int, int]]:
    """The farm levels once ``move`` is bought (a placement adds ``after``; an upgrade turns one ``before`` into
    ``after``)."""
    out = list(farms)
    if move.kind not in ("farm", "wait") or move.after is None:
        return out
    if move.before is not None and move.before in out:
        out.remove(move.before)
    out.append(move.after)
    return out


def next_tier(p1: int, p2: int, bank: bool = False) -> list[tuple[int, int, int]]:
    """(path, p1', p2') of the farm's next tiers: the main path (``actions._next_tier``: one path to 4, the other to
    2) and, with ``bank``, the bank path 2-3 / 2-4 of a 2-x farm (path 1 to 3 / 4 on a path-0 tier-2 farm)."""
    out = []
    path = 0 if p1 >= p2 else 1
    tier, other = (p1, p2) if path == 0 else (p2, p1)
    if not (tier >= 4 or (tier + 1 > 2 and other > 2)):
        out.append((path, p1 + (path == 0), p2 + (path == 1)))
    if bank and p1 == 2 and p2 < 4 and p2 >= 2:
        out.append((1, p1, p2 + 1))
    return out


def candidates(farms: Sequence[tuple[int, str, int, int]], *, cost_of: Callable[[Any], float | None],
               place: tuple[str, float, Any] | None, max_farms: int, max_moves: int, bank: bool = False
               ) -> list[EconMove]:
    """The farm moves (affordable or not; :func:`split_moves` sorts them): ``farm:place`` (``place`` = (tower, cost,
    action) when fewer than ``max_farms`` farms stand) and the next tier of each farm level (one per (type, p1, p2):
    three 2-0 farms give one 3-0, the lowest id), cheapest first, at most ``max_moves``. ``cost_of(action)`` prices an
    upgrade (None: not priced, skipped)."""
    from bloonsim.match.actions import UpgradeTower

    moves: list[EconMove] = []
    if place is not None and len(farms) < int(max_farms):
        tower, cost, act = place
        moves.append(EconMove("farm", "farm:place", float(cost), act, f"place {tower} #{len(farms) + 1}",
                              before=None, after=(str(tower), 0, 0)))
    seen: set[tuple[str, int, int, int]] = set()
    for tid, typ, p1, p2 in sorted(farms, key=lambda f: (f[2] + f[3], f[0])):
        for path, a, b in next_tier(int(p1), int(p2), bank):
            k = (typ, p1, p2, path)
            if k in seen:
                continue
            seen.add(k)
            act = UpgradeTower(int(tid), int(path))
            c = cost_of(act)
            if c is None:
                continue
            moves.append(EconMove("farm", f"farm:up:{int(tid)}:{path}", float(c), act,
                                  f"{typ}#{int(tid)} {a}-{b}", before=(str(typ), int(p1), int(p2)),
                                  after=(str(typ), int(a), int(b))))
    moves.sort(key=lambda m: (m.cost, m.key))
    return moves[: max(0, int(max_moves))]


def split_moves(moves: Sequence[EconMove], free: float, reserves: float) -> tuple[list[EconMove], list[EconMove]]:
    """(affordable now above the reserves, not affordable now)."""
    now = [m for m in moves if float(free) - m.cost >= float(reserves) - 1e-9]
    later = [m for m in moves if m not in now]
    return now, later


def afford_tick(move: EconMove, *, pays: Sequence[int], cash_at: Sequence[float], cash0: float, free: float,
                reserves: float, limit: int) -> int | None:
    """The first tick after a payout (``p + 1``) at which the baseline's cash covers ``move`` above the reserves
    (the free cash grows as the baseline's cash), before ``limit``; None when it does not within it."""
    for p, c in zip(pays, cash_at):
        t = int(p) + 1
        if t >= int(limit):
            return None
        if float(free) + (float(c) - float(cash0)) - move.cost >= float(reserves) - 1e-9:
            return t
    return None


def choose(values: Sequence[MoveValue], margin: float) -> MoveValue:
    """The best valid move by V; ``hold`` wins over ``eco`` only by more than ``margin`` (the fork says eco loses
    money now). Order on ties: farm, wait, eco, hold."""
    rank = {"farm": 0, "wait": 1, "eco": 2, "hold": 3}
    ok = [v for v in values if v.ok] or [v for v in values if v.move.kind == "hold"] or list(values)
    best = max(ok, key=lambda v: (round(v.value, 6), -rank.get(v.move.kind, 9)))
    if best.move.kind == "hold":
        eco = next((v for v in ok if v.move.kind == "eco"), None)
        if eco is not None and best.value - eco.value <= float(margin):
            return eco
    return best


# ------------------------------------------------------------------------------------------------------------------
# the forks
# ------------------------------------------------------------------------------------------------------------------

@dataclass(slots=True)
class EconInput:
    """What :func:`plan` needs from the player (built by ``SearchPlayer._prep_econ``)."""

    tick: int
    round: int
    me: int
    cash: float  # our cash now (the belief's)
    free: float  # cash minus pending costs
    reserves: float  # threat reserve + kill due
    income: float
    income_mult: float
    farms: tuple[tuple[int, str, int, int], ...]  # (id, type, p1, p2)
    moves: tuple[EconMove, ...]  # the farm moves (candidates())
    eco: tuple[str, float, float] | None = None  # (bloonset, cost, income change) of the eco rung's send
    eco_quota: int = 0
    max_loss: int = 0
    knobs: dict[str, Any] = field(default_factory=dict)
    latency: int = 48
    cached: dict[str, Any] = field(default_factory=dict)  # move key -> EconOutcome read from the speculation
    rate_ours: float | None = None  # economy_rate of our board / his visible board (the verdict's line)
    rate_his: float | None = None


def fork_plan(move: EconMove, tick: int, latency: int) -> tuple[tuple[int, Any], ...]:
    """The fork's buy schedule of ``move``: its action at ``t + latency`` (a ``wait``: at its afford tick)."""
    if move.action is None:
        return ()
    t = int(move.afford_tick) if move.kind == "wait" and move.afford_tick is not None else int(tick) + int(latency)
    return ((t, move.action),)


def plan(state: Any, gd: Any, inp: EconInput, *, executor: Any = None, strip_attacker: bool = False) -> EconVerdict:
    """Fork the baseline (to the cap: the round starts and the cash trajectory), then the hold / farm / wait forks
    to H at once, and value every move (module docstring)."""
    from bloonsim.decision.vulnfinder import _scan_forker

    w0 = time.perf_counter()
    k = {**DEFAULTS, **inp.knobs}
    t = int(inp.tick)
    lat = int(inp.latency)
    cap = int(k["horizon_max_ticks"])
    cr = float(k["collect_rate"])
    vf = _scan_forker(state, inp.me, gd, cap, strip_attacker=strip_attacker, executor=executor)
    notes: list[str] = []
    forks = ticks = 0
    try:
        probe = vf.fork(vf.econ_job((), t + cap, "econ:probe"))
        forks, ticks = forks + 1, ticks + int(probe.ticks)
        starts = [s for s in probe.round_starts if s > t + lat]
        H = int(starts[1]) if len(starts) >= 2 else t + cap
        H = min(H, t + cap)
        limit = int(starts[int(k["wait_rounds"])]) if len(starts) > int(k["wait_rounds"]) else H
        now, later = split_moves(inp.moves, inp.free, inp.reserves)
        waits: list[EconMove] = []
        if "wait" in k["moves"]:
            for m in sorted(later, key=lambda m: (m.cost, m.key)):
                at = afford_tick(m, pays=probe.payouts, cash_at=probe.cash_at_payouts, cash0=inp.cash,
                                 free=inp.free, reserves=inp.reserves, limit=min(limit, H))
                if at is not None:
                    waits.append(EconMove("wait", "wait:" + m.key, m.cost, m.action, m.label, before=m.before,
                                          after=m.after, afford_tick=at))
                    break
        farm_moves = now if "farm" in k["moves"] else []
        jobs = [("hold", ())] + [(m.key, fork_plan(m, t, lat)) for m in farm_moves + waits]
        outs: dict[str, Any] = {}
        todo = []
        for key, buys in jobs:
            hit = inp.cached.get(key)
            if hit is not None and int(getattr(hit, "end_tick", -1)) == H:
                outs[key] = hit
            else:
                todo.append((key, vf.econ_job(buys, H, "econ:" + key)))
        vf.prefetch([j for _, j in todo])
        for key, job in todo:
            o = vf.fork(job)
            outs[key] = o
            forks, ticks = forks + 1, ticks + int(o.ticks)
    finally:
        vf.close()
    rnd_h = int(inp.round) + len([s for s in probe.round_starts if s <= H])
    r_rem = rem_rounds(rnd_h, int(k["game_len_round"]), int(k["min_rem_rounds"]),
                       curve_rem_rounds(rnd_h) if k.get("rem_from_curve", True) else None)
    p_rem = rem_payouts(gd, rnd_h, r_rem, float(getattr(gd.rules, "give_cash_timer", 6.0)))
    farms0 = [(typ, int(a), int(b)) for _, typ, a, b in inp.farms]
    vals: list[MoveValue] = []
    eco_n_pays = payouts_between(probe.payouts, t + lat, H)

    def e_of(n: int) -> float:
        if inp.eco is None or n <= 0:
            return 0.0
        return eco_value(n, cost=inp.eco[1], income_change=inp.eco[2] * inp.income_mult, payouts=eco_n_pays,
                         p_rem=p_rem)

    def survive(o: Any) -> tuple[bool, str]:
        if o.verdict == "error":
            return False, o.note or "error"
        if o.dead:
            return False, f"dies t{o.death_tick}"
        hold_lost = int(outs["hold"].lives_lost)
        if int(o.lives_lost) > max(int(inp.max_loss), hold_lost):
            return False, f"loses {o.lives_lost} lives"
        return True, ""

    hold_o = outs["hold"]
    sv = bool(k.get("sell_value", True))
    v_hold = terminal_value(hold_o, rate=farm_rate(gd, farms0), r_rem=r_rem, p_rem=p_rem, collect_rate=cr,
                            income_mult=inp.income_mult, sell=sv)
    vals.append(MoveValue(EconMove("hold", "hold"), v_hold, hold_o, cached="hold" in inp.cached))
    eco_cost = inp.eco[1] if inp.eco is not None else 0.0
    if "eco" in k["moves"] and inp.eco is not None:
        n = eco_chain(inp.free, inp.reserves, eco_cost, inp.eco_quota)
        if n > 0:
            e = e_of(n)
            vals.append(MoveValue(EconMove("eco", "eco", n * eco_cost, label=f"{inp.eco[0]} x{n}", n_eco=n),
                                  v_hold + e, None, eco=e))
    for m in farm_moves + waits:
        o = outs[m.key]
        n_left = 0 if m.kind == "wait" else eco_chain(inp.free - m.cost, inp.reserves, eco_cost, inp.eco_quota)
        e = e_of(n_left) if "eco" in k["moves"] else 0.0
        v = terminal_value(o, rate=farm_rate(gd, farms_after(farms0, m)), r_rem=r_rem, p_rem=p_rem,
                           collect_rate=cr, income_mult=inp.income_mult, sell=sv) + e
        ok, why = survive(o)
        if ok and o.rejected:
            ok, why = False, "rejected " + ",".join(o.rejected)
        mv = EconMove(m.kind, m.key, m.cost, m.action, m.label, m.before, m.after, n_left, m.afford_tick)
        vals.append(MoveValue(mv, v, o, eco=e, ok=ok, why=why, cached=m.key in inp.cached))
        # (§6 (a): the fork never collects, so ``expired`` is the bananas the real collector picks up, valued at
        # collect_rate above; ``econ.expired_warn`` waits for a fork that collects)
    best = choose(vals, float(k["margin"]))
    return EconVerdict(tick=t, round=int(inp.round), best=best.move, values=vals, horizon_tick=H, forks=forks,
                       ticks=ticks, cash=inp.cash, free=inp.free, reserves=inp.reserves, income=inp.income,
                       notes=notes, wall_s=time.perf_counter() - w0, rate_ours=inp.rate_ours, rate_his=inp.rate_his,
                       eco_send=inp.eco[0] if inp.eco is not None else "", eco_quota=int(inp.eco_quota))
