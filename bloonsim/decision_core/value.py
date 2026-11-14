"""The evaluation of ``docs/league/DECISION_DESIGN_2026-11-13.md`` §2: one number for a fork's end state, read by every
step of the migration (M1: the line rows of every round; later the scenarios, the bound, the sends) and by the ladder
(the one life price, :func:`life_price`).

For an end state ``x`` (both sides read at the horizon tick)::

    FW_side(x) = cash + bananas on the ground + bank balances
               + the eco towers' sell value + sell_modifier x the other towers' invested dollars
               + (income per payout x multiplier x payouts per round + farm rate x COLLECT_RATE) x N_r
               + uses left of the powers x use_worth_r                                      (forward_wealth)
    LV(L, r)   = life_price_r x 150 x ln(1 + L)                                              (lives_value)
    W_side(x)  = FW_side(x) + LV(lives_side, r)                                              (side_wealth)
    D(x)       = W_me(x) - W_him(x)                                                          (margin)
    P(x)       = 0 if we are dead, 1 if he is dead and we are not, else 1 / (1 + exp(-D / s_r))   (win_prob)

``V`` of one row (:func:`row_value`): ``P`` when ``s_r`` (``win_scale_by_round``) is set, else the dollar margin ``D``
(the starting state: no scale fitted yet). A row in which we die: ``P = death_delay_eps x (death tick - root tick) /
(horizon - root tick)`` (a later death is worth a little: the one ordering term, named); in the dollar form our ``W``
is that same fraction of our ``W`` at the root (``death_as_dollars``), so a dead row is below every live one. A row in
which he dies and we do not: ``P = 1``; in the dollar form his ``W`` is 0.

M3: a line's value over its scenarios (:func:`line_scen_value`): ``V(o) = sum_s w_s x V(row s)``, the weights from the
send model's masses per horizon (:func:`scenario_weights`, ``threat_timing``), a scenario not forked for the option
at wait's row of it plus the option's closed-form ``dFW`` (design §3.3 [A-STAGE]).

Parameters (:class:`ValueParams`, each a ``RuleCoreV2`` field so the version's params file reaches it): the life price,
the income tail, the win scale, a power use's worth, by round (``(round, value)`` pairs, the last entry whose round <=
the round applies); ``death_delay_eps``; ``death_floor`` (the hard floor kept as a named switch: None = off; a number
= a line whose rows die with weight above it is never chosen, ``line_allowed``).

Units: ticks are engine ticks; the payout period is the game data's ``give_cash_timer`` x the tick rate
(:func:`payout_ticks`, the one definition; ``league.takeover.payout_ticks`` reads it); payouts per round come from the
round clock the caller measured (the fork's own rounds, :func:`payouts_per_round`).

Inputs are read by name from a mapping or an object: a ``search.value.SideRead`` (``cash``, ``uncollected``,
``bank``, ``sell``, ``def_value``, ``income``, ``income_multiplier``, ``farm_rate``, ``powers_left``, ``lives``,
``dead``, ``death_tick``) or a ladder snapshot (``liquid`` = cash + every tower's sell value, read in place of the
first five; ``income``, ``farm_rate``, ``lives``).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

#: bananas collected of those a farm drops (``economy.moves.COLLECT_RATE``; the ladder's ``FARM_COLLECT``)
COLLECT_RATE = 0.98
#: the lives the life price is quoted at (a life at 150 lives costs ``life_price``)
LIFE_PRICE_LIVES = 150.0


@dataclass(frozen=True)
class ValueParams:
    """The evaluation's parameters (design §4.1) at their starting values (design §6 M1)."""

    #: dollars per life at 150 lives, by round (the ladder's ``LIFE_PRICE_BY_ROUND``)
    life_price_by_round: tuple = ((1, 20.0),)
    #: rounds of income counted past the fork's end, by round (the ladder's near horizon)
    fw_tail_rounds_by_round: tuple = ((1, 5.0),)
    #: dollars of margin per logit of winning, by round; () = not fitted: the value is the dollar margin
    win_scale_by_round: tuple = ()
    #: dollars a power use left is worth, by round; () = not fitted: 0
    use_worth_by_round: tuple = ()
    #: the ordering of rows that all die: a later death is worth this x the share of the horizon lived
    death_delay_eps: float = 0.01
    #: the hard death floor as a named switch: None = off (design note (c)); a weight = a line whose rows die with
    #: more weight than this is never chosen
    death_floor: float | None = None
    #: round 4 item 8: the share of his forward wealth (``W_him - LV(his lives)``) an eco send's bound counts as cut by
    #: his reaction to our bloons (a delayed farm, a forced buy); 1 = admissible (his whole remaining wealth but the
    #: lives the send cannot take), lower = a tighter bound the ladder can tune (not admissible)
    send_his_plan: float = 1.0
    #: round 8 item 2: the round length a row's income per round is counted on: "ledger" = the game data's length of
    #: the root's round (``economy.ledger.round_ticks``: one clock for every row of a root, as the ladder judge's
    #: fixed round lengths), "fork" = the fork's own measured round (before round 8: a line that pops faster ends its
    #: round sooner and its income tail, and his, counted fewer payouts)
    round_clock: str = "ledger"
    #: round 8 item 3: a dying row's W_him is his wealth at the root (one figure for every dying row of a root: they are
    #: ordered by the time we live); False = his wealth at our death (a later death read lower)
    dead_his_at_root: bool = True
    #: round 9 item 2 (death continuity): the spread of the forecast's lives (lives, by round). A row survives with
    #: ``P_s = Phi((L_min - 0.5) / sigma_r)`` (``L_min``: its lowest forecast lives over the horizon, its end lives
    #: alive, 0 when it dies in the fork) and is worth ``P_s x V_alive + (1 - P_s) x V_dead`` (``V_alive``: the alive
    #: formula, a dying row at its death with 0 lives; ``V_dead``: the dead value, ``death_delay_eps`` dormant in it;
    #: ``death_floor`` stays off). A placeholder: the fit sets it from the parity data (the fork's lives against the
    #: live game's at the horizon). () = off: the hard death of round 8
    lives_sigma_by_round: tuple = ((1, 5.0),)
    #: round 10 decision C (the income tail): the round the match is expected to end; the tail past a fork runs to it,
    #: ``tail(r) = max(fw_tail_min_rounds, fw_end_round - r)`` (``tail_rounds``), the ladder judge's end horizon in
    #: rounds. None = the near horizon ``fw_tail_rounds_by_round`` (before round 10: 5 rounds, an eco send's income
    #: past round r+5 was worth nothing). A placeholder the tuner sets from the pool's game ends
    fw_end_round: float | None = None
    fw_tail_min_rounds: float = 5.0


def tail_rounds(rnd: int, p: "ValueParams", *, near: bool = False) -> float:
    """Round 10 decision C: the rounds of income counted past a fork's end at round ``rnd`` (the root's round):
    ``max(fw_tail_min_rounds, fw_end_round - rnd)``; the near horizon (``fw_tail_rounds_by_round``) when
    ``fw_end_round`` is None or ``near`` (the logged D_near column)."""
    nt = float(by_round(p.fw_tail_rounds_by_round, int(rnd), 0.0) or 0.0)
    if near or p.fw_end_round is None:
        return nt
    return max(float(p.fw_tail_min_rounds), float(p.fw_end_round) - float(rnd))


def near_params(p: "ValueParams") -> "ValueParams":
    """``p`` with the near horizon's tail (the logged D_near column; the ladder judge's near measure)."""
    from dataclasses import replace

    return p if p.fw_end_round is None else replace(p, fw_end_round=None)


def survival(l_min: float, rnd: int, p: "ValueParams") -> float | None:
    """Round 9 item 2: ``P_s = Phi((L_min - 0.5) / sigma_r)``; None when ``lives_sigma_by_round`` is off."""
    s = by_round(p.lives_sigma_by_round, rnd)
    if s is None or float(s) <= 0.0:
        return None
    return 0.5 * (1.0 + math.erf((float(l_min) - 0.5) / (float(s) * math.sqrt(2.0))))


def by_round(table: Sequence[Sequence[Any]], rnd: int, default: float | None = None) -> float | None:
    """The value of the last ``(round, value)`` entry whose round <= ``rnd`` (the entries sorted by round); before
    the first entry the first one's value; ``default`` for an empty table."""
    rows = sorted((int(r), float(v)) for r, v in (table or ()))
    if not rows:
        return default
    out = rows[0][1]
    for r, v in rows:
        if r <= int(rnd):
            out = v
    return out


def life_price(rnd: int, p: ValueParams | Sequence[Sequence[Any]] = ValueParams()) -> float:
    """Dollars per life at 150 lives in round ``rnd`` (``p``: the params or a ``life_price_by_round`` table): the one
    life price of the core and the ladder."""
    table = p.life_price_by_round if isinstance(p, ValueParams) else p
    v = by_round(table, rnd)
    return 0.0 if v is None else float(v)


def lives_value(lives: float, rnd: int, p: ValueParams = ValueParams()) -> float:
    """``LV(L, r) = life_price_r x 150 x ln(1 + L)``: concave, so the price of one more life at ``L`` lives is
    ``life_price_r x 150 / (1 + L)`` (at 150 lives about the life price)."""
    return life_price(rnd, p) * LIFE_PRICE_LIVES * math.log1p(max(0.0, float(lives)))


def payout_ticks(gd: Any) -> float:
    """The income payout period in ticks: the game data's ``give_cash_timer`` (s) x the tick rate."""
    from bloonsim.constants import TICK_RATE_HZ

    return float(gd.rules.give_cash_timer) * float(TICK_RATE_HZ)


def payouts_per_round(gd: Any, round_ticks: float) -> float:
    """Income payouts in a round of ``round_ticks`` ticks."""
    return float(round_ticks) / max(1.0, payout_ticks(gd))


def _get(x: Any, k: str, default: Any = None) -> Any:
    if isinstance(x, Mapping):
        v = x.get(k, default)
    else:
        v = getattr(x, k, default)
    return default if v is None else v


def sell_modifier(gd: Any) -> float:
    """The engine's sell rule (``rules.sell_price_modifier``)."""
    return float(gd.rules.sell_price_modifier)


def liquid(read: Any, gd: Any) -> float:
    """What the position liquidates to: cash + bananas on the ground + bank balances + the eco towers' sell value +
    the sell modifier x the other towers' invested dollars (a snapshot's ``liquid`` when it carries one)."""
    if _get(read, "liquid") is not None and _get(read, "sell") is None:
        return float(_get(read, "liquid"))
    return (float(_get(read, "cash", 0.0)) + float(_get(read, "uncollected", 0.0)) + float(_get(read, "bank", 0.0))
            + float(_get(read, "sell", 0.0)) + sell_modifier(gd) * float(_get(read, "def_value", 0.0)))


def income_per_round(read: Any, gd: Any, round_ticks: float) -> float:
    """Dollars a round brings: income per payout x the multiplier x the payouts in a round of ``round_ticks`` + the
    farm rate x :data:`COLLECT_RATE`."""
    inc = float(_get(read, "income", 0.0)) * float(_get(read, "income_multiplier", 1.0))
    return inc * payouts_per_round(gd, round_ticks) + float(_get(read, "farm_rate", 0.0)) * COLLECT_RATE


def forward_wealth(read: Any, gd: Any, round_ticks: float, rnd: int, p: ValueParams = ValueParams()) -> float:
    """``FW`` (module docstring) of one side's end state ``read``; ``round_ticks``: the length of a round on the
    fork's own clock; ``rnd``: the round whose parameters apply."""
    tail = tail_rounds(rnd, p)
    worth = float(by_round(p.use_worth_by_round, rnd, 0.0) or 0.0)
    return (liquid(read, gd) + income_per_round(read, gd, round_ticks) * tail
            + float(_get(read, "powers_left", 0)) * worth)


def side_wealth(read: Any, gd: Any, round_ticks: float, rnd: int, p: ValueParams = ValueParams()) -> float:
    """``W = FW + LV(lives)`` of one side."""
    return forward_wealth(read, gd, round_ticks, rnd, p) + lives_value(float(_get(read, "lives", 0)), rnd, p)


def margin(ours: Any, his: Any, gd: Any, round_ticks: float, rnd: int, p: ValueParams = ValueParams(),
           his_round_ticks: float | None = None) -> float:
    """``D = W_me - W_him`` (dollars)."""
    rt_h = round_ticks if his_round_ticks is None else his_round_ticks
    return side_wealth(ours, gd, round_ticks, rnd, p) - side_wealth(his, gd, rt_h, rnd, p)


def win_scale(rnd: int, p: ValueParams = ValueParams()) -> float | None:
    """``s_r`` (dollars per logit), None when not fitted."""
    v = by_round(p.win_scale_by_round, rnd)
    return None if v is None or v <= 0.0 else float(v)


def win_prob(d: float, rnd: int, p: ValueParams = ValueParams()) -> float | None:
    """``1 / (1 + exp(-D / s_r))``; None while ``s_r`` is not fitted."""
    s = win_scale(rnd, p)
    if s is None:
        return None
    z = max(-60.0, min(60.0, float(d) / s))
    return 1.0 / (1.0 + math.exp(-z))


def _dead(read: Any) -> bool:
    return bool(_get(read, "dead", False)) or int(_get(read, "lives", 1)) <= 0


def row_value(ours: Any, his: Any, gd: Any, *, round_ticks: float, rnd: int, root_tick: int, end_tick: int,
              root_ours: Any = None, p: ValueParams = ValueParams(), ref_end_tick: int | None = None,
              align_his: bool = True, root_his: Any = None) -> dict[str, Any]:
    """The value of one fork row: ``{"W_me", "W_him", "D", "P", "V", "dead", "his_dead", "lived"}`` (module
    docstring). ``root_ours``: our side at the root (the dollar form of a death); ``lived``: the share of the horizon
    we lived (1 alive). ``ref_end_tick`` (follow-up item 2): the rows of one root are read at one tick, the wait
    row's end: a live side's wealth is moved from the row's own end to it by its income per tick (a fork whose round
    ended sooner is not credited with his income it did not run, nor debited ours)."""
    dead, his_dead = _dead(ours), _dead(his)
    span = max(1, int(end_tick) - int(root_tick))
    lived = 1.0
    if dead:
        dt = _get(ours, "death_tick")
        lived = 0.0 if dt is None else min(1.0, max(0.0, (int(dt) - int(root_tick)) / float(span)))
    lives = float(_get(ours, "lives", 0))
    # round 9 item 2: our side alive by the alive formula (a dying row at its death with 0 lives)
    w_me = forward_wealth(ours, gd, round_ticks, rnd, p) + lives_value(max(0.0, lives), rnd, p)
    w_him = side_wealth(his, gd, round_ticks, rnd, p)
    gap = 0 if ref_end_tick is None else int(ref_end_tick) - int(end_tick)
    if gap and float(round_ticks) > 0.0:
        w_me += income_per_round(ours, gd, round_ticks) / float(round_ticks) * gap
        if align_his:  # a send's row reads his side off wait's row: already at the reference tick
            w_him += income_per_round(his, gd, round_ticks) / float(round_ticks) * gap
    # L_min: lives only fall in a fork, so its lowest is its end (0 for a row that dies)
    ps = survival(0.0 if dead else lives, rnd, p)
    if ps is not None:
        # round 9 item 2 (death continuity): P_s x V_alive + (1 - P_s) x V_dead (``lives_sigma_by_round``)
        w_me_a, w_him_a = w_me, (0.0 if his_dead else w_him)
        w_root = side_wealth(root_ours, gd, round_ticks, rnd, p) if root_ours is not None else 0.0
        w_me_d = float(p.death_delay_eps) * lived * w_root
        w_him_d = side_wealth(root_his, gd, round_ticks, rnd, p) if root_his is not None else w_him
        d_a, d_d = w_me_a - w_him_a, w_me_d - w_him_d
        pr_a = 1.0 if his_dead else win_prob(d_a, rnd, p)
        pr_d = float(p.death_delay_eps) * lived
        w_me = ps * w_me_a + (1.0 - ps) * w_me_d
        w_him = ps * w_him_a + (1.0 - ps) * w_him_d
        d = w_me - w_him
        pr = None if pr_a is None else ps * float(pr_a) + (1.0 - ps) * pr_d
        v = d if win_scale(rnd, p) is None else float(pr)
        return {"W_me": w_me, "W_him": w_him, "D": d, "P": pr, "V": v, "dead": dead, "his_dead": his_dead,
                "lived": lived, "p_survive": ps}
    if dead:
        w_root = side_wealth(root_ours, gd, round_ticks, rnd, p) if root_ours is not None else 0.0
        w_me = float(p.death_delay_eps) * lived * w_root  # death_as_dollars: all is lost, a later death a little less
        if root_his is not None:
            # round 8 item 3: his wealth at the root, one figure for every dying row of the root: the fork stops at our
            # death, so his wealth at its end grew with the time we lived and a later death read lower than an
            # earlier one (baggage_claim t11574-t11826: every row died; farm lines ranked over defence by his noise)
            w_him = side_wealth(root_his, gd, round_ticks, rnd, p)
    elif his_dead:
        w_him = 0.0
    d = w_me - w_him
    if dead:
        pr: float | None = float(p.death_delay_eps) * lived
    elif his_dead:
        pr = 1.0
    else:
        pr = win_prob(d, rnd, p)
    v = d if win_scale(rnd, p) is None else float(pr)
    return {"W_me": w_me, "W_him": w_him, "D": d, "P": pr, "V": v, "dead": dead, "his_dead": his_dead,
            "lived": lived}


def line_row_value(row: Mapping[str, Any], gd: Any, rnd: int, p: ValueParams = ValueParams(),
                   wait_round_ticks: float | None = None, ref_end_tick: int | None = None) -> dict[str, Any] | None:
    """:func:`row_value` of a DefenceLab line row (``lab.defence._line_row``: ``ours`` / ``his`` / ``root_ours``,
    ``base_tick``, ``end_tick``, ``round_ticks``), its round clock the row's own, else ``wait_round_ticks``, else the
    game data's round length (``economy.ledger.round_ticks``); None for a row without both sides. The one reading of
    a line row for the lab (its bound and pruning) and the core (the choice)."""
    if row.get("refused") or row.get("ours") is None or row.get("his") is None:
        return None
    rt = None if str(getattr(p, "round_clock", "fork")) == "ledger" else (row.get("round_ticks") or wait_round_ticks)
    if not rt:
        from bloonsim.economy import ledger as L

        rt = float(L.round_ticks(gd, max(1, int(rnd))))
    return row_value(row["ours"], row["his"], gd, round_ticks=float(rt), rnd=int(rnd), root_tick=int(row["base_tick"]),
                     end_tick=int(row.get("end_tick") or row["base_tick"]), root_ours=row.get("root_ours"), p=p,
                     ref_end_tick=ref_end_tick, align_his=not (row.get("send") or row.get("his_at_ref")),
                     root_his=row.get("root_his") if bool(getattr(p, "dead_his_at_root", True)) else None)


#: the most income one use adds (the power's data: income per life he leaks for 25 s, capped); the same number as
#: tools/ladder_lib/bound.py ECO_POWER_MAX; a power not listed has no finite bound
ECO_POWER_INCOME_MAX: dict[str, float] = {"EconomyPower_SaltedWounds": 100.0}


def dfw_max(*, eco: bool, cost: float, rate_added: float, power: bool, rounds_left: float, rnd: int, gd: Any,
            p: ValueParams = ValueParams(), use_worth: float | None = None, eco_power: str | None = None,
            round_ticks: float | None = None, income_mult: float = 1.0) -> float:
    """Design §3.2's closed form: the most forward wealth an option can add by the horizon with no leak. An eco
    line: the farm income it adds x (the rounds left to the horizon + the tail) x :data:`COLLECT_RATE`, less what its
    price loses to the sell rule; a defence line: minus that loss; a power use: minus a use's worth. An economy power
    (``eco_power``, its full name): minus a use's worth plus the most income it adds
    (:data:`ECO_POWER_INCOME_MAX`) x ``income_mult`` over the payouts of the rounds left and the tail
    (:func:`payouts_per_round` on ``round_ticks``, else the ledger's round; one more payout for the payout clock's
    phase, as an eco send's bound); ``inf`` for a power not in the table (never pruned)."""
    loss = (1.0 - sell_modifier(gd)) * float(cost)
    if power or eco_power:
        w = float(by_round(p.use_worth_by_round, rnd, 0.0) or 0.0) if use_worth is None else float(use_worth)
        if not eco_power:
            return -w
        inc_max = ECO_POWER_INCOME_MAX.get(str(eco_power))
        if inc_max is None:
            return float("inf")
        rt = float(round_ticks or 0.0)
        if rt <= 0.0:
            from bloonsim.economy import ledger as L

            rt = float(L.round_ticks(gd, max(1, int(rnd))))
        pays = payouts_per_round(gd, rt) * (max(0.0, float(rounds_left)) + tail_rounds(rnd, p)) + 1.0
        return -w + float(inc_max) * float(income_mult) * pays
    if eco:
        tail = tail_rounds(rnd, p)
        # round 5: a farm's output comes by the round, so a span of ``rounds_left`` rounds can hold
        # floor(rounds_left) + 1 rounds of it (a farm tier at r14, 0.65 rounds before the horizon, banked a whole
        # round's bananas: its row 37 above its bound)
        rl = math.floor(max(0.0, float(rounds_left))) + 1.0 if float(rate_added) > 0.0 else max(0.0, float(rounds_left))
        return float(rate_added) * (rl + tail) * COLLECT_RATE - loss
    return -loss


def upper_bound(*, wait_d: float, wait_lives: float, root_lives: float, adds_defence: bool, dfw: float, rnd: int,
                p: ValueParams = ValueParams()) -> float:
    """Design §3.2: ``UB(o) = P(D_wait + dFW_max(o) + lives_back(o))`` for one scenario (M2: the natural rounds);
    ``lives_back`` = ``LV(lives at the root) - LV(lives of wait's row)`` for an option that adds defence or a power
    (it cannot save more lives than wait lost), else 0. The dollar form while ``s_r`` is unset."""
    back = (lives_value(root_lives, rnd, p) - lives_value(wait_lives, rnd, p)) if adds_defence else 0.0
    d = float(wait_d) + float(dfw) + max(0.0, back)
    pr = win_prob(d, rnd, p)
    return d if pr is None else pr


_ECO_RETURN: dict[int, float] = {}


def eco_return(gd: Any) -> float:
    """The most farm income per round a dollar buys in one step (a placement or one tier of any eco tower of the game
    data: ``options.eco_tables``), the bound of the income cash moved from defence into farms can bring."""
    k = id(gd)
    if k not in _ECO_RETURN:
        best = 0.0
        try:
            from bloonsim.decision_core.options import eco_tables
            from bloonsim.economy.sells import ECO_TOWERS

            for farm in ECO_TOWERS:
                if farm not in gd.towers:
                    continue
                rate, nxt, place = eco_tables(gd, farm)
                if place > 0:
                    best = max(best, float(rate.get("0,0", 0.0)) / float(place))
                for key, price in nxt.items():
                    a, b, path = (int(x) for x in key.split(","))
                    n = f"{a + 1},{b}" if path == 0 else f"{a},{b + 1}"
                    if price > 0 and n in rate:
                        best = max(best, (float(rate[n]) - float(rate.get(f"{a},{b}", 0.0))) / float(price))
        except Exception:  # noqa: BLE001 - no farm data: no redirect term
            best = 0.0
        _ECO_RETURN[k] = best
    return _ECO_RETURN[k]


def eco_unlock(gd: Any, cash: float, rounds_left: float, rnd: int, p: ValueParams = ValueParams()) -> float:
    """Round 3 (the bound of an option placing an eco tower): the most the continuation's tiers on that new tower can
    add (``LinePolicy._best_eco``: a tier whose income to the tail pays its sell-rule loss), any eco tower of the game
    data, the tiers taken greedily by their gain while their prices fit ``cash`` (wait's end cash: an upper end of
    what the option's continuation has to spend on them)."""
    try:
        from bloonsim.decision_core.options import eco_tables
        from bloonsim.economy.sells import ECO_TOWERS
    except Exception:  # noqa: BLE001 - no farm data: no term
        return 0.0
    k = max(0.0, float(rounds_left)) + tail_rounds(rnd, p)
    loss = 1.0 - sell_modifier(gd)
    best = 0.0
    for farm in ECO_TOWERS:
        if farm not in gd.towers:
            continue
        try:
            rate, nxt, _place = eco_tables(gd, farm)
        except Exception:  # noqa: BLE001
            continue
        a = b = 0
        left, got = float(cash), 0.0
        while True:
            steps = []
            for path in (0, 1):
                price = nxt.get(f"{a},{b},{path}")
                if price is None or float(price) > left + 1e-9:
                    continue
                n = (a + 1, b) if path == 0 else (a, b + 1)
                g = (float(rate.get(f"{n[0]},{n[1]}", 0.0)) - float(rate.get(f"{a},{b}", 0.0))) * k * COLLECT_RATE \
                    - float(price) * loss
                if g > 0.0:
                    steps.append((g, float(price), n))
            if not steps:
                break
            g, price, (a, b) = max(steps)
            got += g
            left -= price
        best = max(best, got)
    return best


def wait_back(wait: Mapping[str, Any], gd: Any, rnd: int, p: ValueParams = ValueParams(), *, rounds_left: float,
              round_ticks: float, use_worth: float | None = None, eco_back: bool = False) -> float:
    """Follow-up item 2: the most an option can win back of what wait's own line gave up after the root (its
    continuation and its reaction act in the fork too): the sell-rule loss on the defence towers it bought (the growth
    of their invested dollars), the worth of the power uses it spent, and the income per round its sales gave up over
    the rounds left and the tail. A farm the continuation buys is not counted: it buys one only when the farm's
    income to the tail pays its sell-rule loss (``LinePolicy._best_eco``), so an option that keeps the continuation
    from it does not gain. 0 without both reads. ``eco_back``: count the eco towers' sell-rule loss too (the
    continuation's choices differ between forks: an upper end for that)."""
    w, r0 = wait.get("ours"), wait.get("root_ours")
    if w is None or r0 is None:
        return 0.0
    sm = sell_modifier(gd)
    d_def = max(0.0, float(_get(w, "def_value", 0.0)) - float(_get(r0, "def_value", 0.0)))
    tail = tail_rounds(rnd, p)
    # the defence wait bought, kept as cash (its sell-rule loss back) or put into farms by the continuation (the
    # most farm income a dollar buys over the rounds left and the tail): the larger
    loss = max((1.0 - sm) * d_def, d_def * eco_return(gd) * COLLECT_RATE * (max(0.0, rounds_left) + tail))
    if eco_back and sm > 0.0:
        loss += (1.0 - sm) * max(0.0, float(_get(w, "sell", 0.0)) - float(_get(r0, "sell", 0.0))) / sm
    worth = float(by_round(p.use_worth_by_round, rnd, 0.0) or 0.0) if use_worth is None else float(use_worth)
    used = max(0, int(_get(r0, "powers_left", 0)) - int(_get(w, "powers_left", 0))) * worth
    rt = float(round_ticks) if round_ticks else 0.0
    drop = 0.0
    if rt > 0.0:
        drop = max(0.0, income_per_round(r0, gd, rt) - income_per_round(w, gd, rt)) * (max(0.0, rounds_left) + tail)
    return loss + used + drop


def option_bound(*, eco: bool, cost: float, rate_added: float, power: bool, adds_defence: bool,
                 wait: Mapping[str, Any], wait_v: Mapping[str, Any], gd: Any, rnd: int, p: ValueParams = ValueParams(),
                 scen: Mapping[str, Any] | None = None, timing: str = "equal", rounds_left: float,
                 root_lives: int, dead_extra: Mapping[str, float] | None = None, his_back: float = 0.0,
                 use_worth: float | None = None, pay_added: float = 0.0, base_tick: int | None = None,
                 eco_back: bool = False, saves: bool = True, unlock: bool = False,
                 funding: str = "now", take: int = 0, eco_power: str | None = None) -> tuple[float, float]:
    """The bound of one option on one root (design §3.2, M3 per scenario; the lab's pruning and reading order, the
    core's hold, ``tools/value_replay.py``): ``(UB, dFW)``. Per scenario ``s`` of wait's row (natural first)::

        UB_s = D_wait_s + dFW_max(o) + lives_back_s + wait_back_s + his_back

    ``wait_back`` (:func:`wait_back`): what wait's own line gave up that the option can keep; ``his_back``: the most
    the option takes from his side (his lives an eco send's bloons can take, at ``LV``); a scenario in which wait
    dies: the natural bound plus ``dead_extra[s]`` (his price of the rush). Mixed by the scenario weights of the
    bounds (:func:`scenario_weights`). The dollar form while ``s_r`` is unset. ``pay_added`` (an eco send's income
    per payout, item 2): its income is counted over every payout from the root to wait's end (one more for the
    payout clock's phase) and the tail's payouts, at our income multiplier, in place of ``rate_added``.

    ``saves`` (round 3 item 3): the option adds defence at all (a tower, tier, targeting or power, or a sale that
    frees cash for the reaction). Only such an option is bounded alive where wait dies; one that does not (an eco
    tower, an eco send, a rush) takes wait's death row there, at its latest death (``death_tick`` at the row's end)
    plus ``his_back``.

    ``take`` (round 4 item 8): his lives the option's own bloons can take (an eco send's). Its cut of his side is read
    per scenario, at that scenario's end state of wait's row (:func:`take_at`: all of the scenario's ``W_him`` when
    ``take`` reaches his lives there, else ``LV(L_s) - LV(L_s - take)``) and added to ``his_back``. One read at the
    natural row (``take_bound``) undercounted it where a scenario's ``W_him`` is larger (2 rows above their bound in
    the round-4 smoke)."""
    rt = float(wait.get("round_ticks") or 0.0)
    if str(getattr(p, "round_clock", "fork")) == "ledger":  # round 8 item 2: the value's own clock
        from bloonsim.economy import ledger as L

        rt = float(L.round_ticks(gd, max(1, int(rnd))))
    send_inc = 0.0
    if pay_added > 0.0:
        pt = max(1.0, payout_ticks(gd))
        t0 = int(wait.get("base_tick") if base_tick is None else base_tick)
        span = max(0, int(wait.get("end_tick") or t0) - t0)
        tail = tail_rounds(rnd, p)
        mult = float(_get(wait.get("root_ours") or {}, "income_multiplier", 1.0))
        send_inc = float(pay_added) * mult * (math.floor(span / pt) + 1 + tail * (rt / pt if rt > 0 else 0.0))
        rate_added = 0.0
    dfw = dfw_max(eco=eco, cost=cost, rate_added=rate_added, power=power, rounds_left=rounds_left, rnd=rnd, gd=gd,
                  p=p, use_worth=use_worth, eco_power=eco_power, round_ticks=rt or None,
                  income_mult=float(_get(wait.get("root_ours") or {}, "income_multiplier", 1.0))) + send_inc
    if math.isinf(dfw):
        # an economy power with no finite bound (not in ``ECO_POWER_INCOME_MAX``): never pruned (no scenario mix,
        # whose zero weights would turn inf into nan); its dFW (the unread scenarios' estimate, the reading order) a
        # power use's (minus a use's worth), not inf
        return float("inf"), dfw_max(eco=eco, cost=cost, rate_added=0.0, power=True, rounds_left=rounds_left, rnd=rnd,
                                     gd=gd, p=p, use_worth=use_worth)
    if unlock:
        # round 3: a new eco tower opens its own tiers to the continuation (wait's had no such tower to tier): the
        # most those tiers add from wait's end cash (``eco_unlock``)
        dfw += eco_unlock(gd, float(_get(wait.get("ours") or {}, "cash", 0.0)), rounds_left, rnd, p)
    if str(funding) not in ("now", ""):
        # round 3: a saved-for (or sale-funded) step may never be bought inside the horizon (its row is then wait's):
        # its price's sell-rule loss is not certain, so not counted (5 rows above their bound in the round-3 smoke)
        dfw = max(0.0, dfw)
    per = wait_v.get("per") or {}
    wl = int(wait.get("lives") or root_lives)

    def hb_at(w_row: Mapping[str, Any], v_row: Mapping[str, Any]) -> float:
        # his_back plus the option's take of his lives at this scenario's end state (item 8)
        if take <= 0:
            return float(his_back)
        return float(his_back) + take_at(int(take), w_row, v_row, rnd, p)

    def death_row(w_row: Mapping[str, Any], hb: float) -> float | None:
        # round 3 item 3: an option with no new defence dies where wait dies: wait's death row at the latest death
        ours = w_row.get("ours")
        end = w_row.get("end_tick")
        if ours is None or end is None:
            return None
        rv = line_row_value(dict(w_row, ours=dict(ours, death_tick=int(end))), gd, rnd, p, wait_round_ticks=rt or None)
        # + the option's positive dFW: an unread scenario is estimated at wait's row plus it (``line_scen_value``)
        return None if rv is None else float(rv["D"]) + float(hb) + max(0.0, float(dfw))

    def one(d: float, lives: int, w_row: Mapping[str, Any], v_row: Mapping[str, Any]) -> float:
        extra = wait_back(w_row, gd, rnd, p, rounds_left=rounds_left, round_ticks=rt, use_worth=use_worth,
                          eco_back=eco_back)
        hb = hb_at(w_row, v_row)
        ours = w_row.get("ours")
        if ours is not None and _dead(ours) and not saves:
            dr = death_row(w_row, hb)
            if dr is not None:
                pr = win_prob(dr, rnd, p)
                return dr if pr is None else pr
        if ours is not None and _dead(ours):
            # wait dies here: an option that saves us keeps our end state's wealth too (not only the lives): the
            # bound reads wait's end state alive at the root's lives (an option that adds defence)
            alive = dict(ours, dead=False, lives=int(root_lives))
            rv = line_row_value(dict(w_row, ours=alive), gd, rnd, p, wait_round_ticks=rt or None)
            if rv is not None:
                d, lives = max(float(d), float(rv["D"])), int(root_lives)
        return float(upper_bound(wait_d=d, wait_lives=lives, root_lives=root_lives, adds_defence=adds_defence,
                                 dfw=dfw + extra + float(hb), rnd=rnd, p=p))

    v_nat = per.get(NAT) or wait_v
    d_nat = float(v_nat.get("D", wait_v["D"]))
    ub_nat = one(d_nat, wl, wait, v_nat)
    if not scen or not scen.get("keys"):
        return ub_nat, dfw
    ubs = {NAT: ub_nat}
    for s in scen["keys"]:
        ws = (wait.get("scen") or {}).get(s) or {}
        ps = per.get(s) or {}
        if ps.get("dead") and ws and not ws.get("refused") and not saves:
            w_s = dict(wait, **ws)
            dr = death_row(w_s, hb_at(w_s, ps))
            if dr is not None:
                pr = win_prob(dr, rnd, p)
                ubs[s] = dr if pr is None else pr
                continue
        if ps.get("dead") or not ws or ws.get("refused"):
            ubs[s] = ub_nat + float((dead_extra or {}).get(s, 0.0))
            continue
        ubs[s] = one(float(ps.get("D", wait_v["D"])), int(ws.get("lives") or root_lives), dict(wait, **ws), ps)
    w = scenario_weights(ubs, scen, timing)
    return float(sum(float(w.get(s, 0.0)) * v for s, v in ubs.items())), dfw


def send_branches(rush: Mapping[str, Any], gd: Any) -> dict[str, Any] | None:
    """Follow-up item 4 ([A-SEP], design §2.4): his side's change in each branch of a RUSH row of the offence lab
    (his reaction to our send on his field) against the row's hold (no send): the lives he loses beyond the hold's,
    :func:`sell_modifier`'s loss on his forced spend beyond the hold's, his death. ``{"branches": [{"w", "d_lives",
    "d_spend", "dead"}], "his_lives"}``; None without a branch with a weight and a read."""
    brs = [b for b in rush.get("branches") or () if b.get("his_lives_lost") is not None
           and float(b.get("weight") or 0.0) > 0.0]
    if not brs:
        return None
    sm = sell_modifier(gd)
    his0 = int(rush.get("his_lives") or 0)
    h = rush.get("hold") or {}
    hl, hs = int(h.get("his_lives_lost") or 0), float(h.get("his_spend") or 0.0)
    tot = sum(float(b["weight"]) for b in brs)
    out = []
    for b in brs:
        lost = int(b.get("his_lives_lost") or 0)
        out.append({"w": float(b["weight"]) / tot, "d_lives": max(0, lost - hl),
                    "d_spend": (1.0 - sm) * max(0.0, float(b.get("his_spend") or 0.0) - hs),
                    "dead": bool(his0 > 0 and lost >= his0)})
    return {"branches": out, "his_lives": his0}


def send_effect(send: Mapping[str, Any], his_lives: float, rnd: int, p: ValueParams = ValueParams()
                ) -> list[tuple[float, float, bool]]:
    """``[(w_b, dW_him_b, dead_b)]``: each branch's cut of his wealth at the end state where he has ``his_lives``
    (``LV(L) - LV(L - lives he loses)`` + the loss on his forced spend); dead when the branch takes all his lives."""
    out = []
    L = max(0.0, float(his_lives))
    for b in send.get("branches") or ():
        d_l = float(b.get("d_lives") or 0.0)
        dead = bool(b.get("dead")) or (L > 0.0 and d_l >= L)
        dw = lives_value(L, rnd, p) - lives_value(max(0.0, L - d_l), rnd, p) + float(b.get("d_spend") or 0.0)
        out.append((float(b["w"]), float(dw), dead))
    return out


def _with_send(rv: Mapping[str, Any], send: Mapping[str, Any], his_lives: float, rnd: int,
               p: ValueParams) -> dict[str, Any]:
    """A row value ``rv`` (``row_value``) with our send's branches on his side: ``D_b = W_me - (W_him - dW_b)`` (his
    death: ``W_me``), ``V = sum_b w_b V_b``; our death stands (the send does not save us)."""
    if rv.get("dead"):
        return dict(rv)
    d = vs = 0.0
    dead_w = 0.0
    for w, dw, dead in send_effect(send, his_lives, rnd, p):
        db = float(rv["W_me"]) if dead else float(rv["D"]) + dw
        pr = win_prob(db, rnd, p)
        vb = db if win_scale(rnd, p) is None else (1.0 if dead else float(pr))
        d, vs = d + w * db, vs + w * vb
        dead_w += w if dead else 0.0
    return dict(rv, D=d, V=vs, P=win_prob(d, rnd, p), his_dead_w=dead_w)


def take_bound(take: int, wait: Mapping[str, Any], wait_v: Mapping[str, Any], rnd: int,
               p: ValueParams = ValueParams()) -> float:
    """The most bloons of ours that can take ``take`` of his lives cut from his side at wait's natural end state:
    ``LV(L) - LV(L - take)``; when ``take`` reaches all his lives, all of wait's ``W_him`` (his death)."""
    his = float((wait.get("his") or {}).get("lives") or 0.0)
    if take <= 0 or his <= 0.0:
        return 0.0
    if take >= his:
        return float((((wait_v.get("per") or {}).get(NAT)) or wait_v).get("W_him", 0.0) or 0.0)
    return lives_value(his, rnd, p) - lives_value(max(0.0, his - float(take)), rnd, p)


def take_at(take: int, w_row: Mapping[str, Any], v_row: Mapping[str, Any], rnd: int,
            p: ValueParams = ValueParams()) -> float:
    """Round 4 item 8: :func:`take_bound` at one scenario's end state: ``w_row`` wait's row of the scenario (its
    ``his``), ``v_row`` its value (its ``W_him``). A take that reaches his lives there is all of that ``W_him``. Else the
    lives it can take, ``LV(L) - LV(L - take)``, plus ``p.send_his_plan`` x his forward wealth ``W_him - LV(L)``: his
    side of a send's row is the fork's own (his reaction to our bloons: in the round-4 smoke a 5-blue send kept a farm
    and its tiers off his board, 2,478 off his wealth with no life taken); at most all of ``W_him``."""
    his = float((w_row.get("his") or {}).get("lives") or 0.0)
    w_him = max(0.0, float(v_row.get("W_him", 0.0) or 0.0))
    if take <= 0 or his <= 0.0:
        return 0.0
    if take >= his:
        return w_him
    lv = lives_value(his, rnd, p)
    cut = lv - lives_value(max(0.0, his - float(take)), rnd, p)
    plan = max(0.0, float(p.send_his_plan)) * max(0.0, w_him - lv)
    return min(w_him, cut + plan)


def send_bound(send: Mapping[str, Any] | None, wait: Mapping[str, Any], wait_v: Mapping[str, Any], rnd: int,
               p: ValueParams = ValueParams()) -> float:
    """The most a send takes from his side at wait's natural end state: the largest branch's ``dW_him`` (a branch
    that kills him: all of wait's ``W_him``)."""
    if not send:
        return 0.0
    his = float((wait.get("his") or {}).get("lives") or 0.0)
    w_him = float((((wait_v.get("per") or {}).get(NAT)) or wait_v).get("W_him", 0.0) or 0.0)
    best = 0.0
    for _w, dw, dead in send_effect(send, his, rnd, p):
        best = max(best, w_him if dead else dw)
    return best


#: M3: the scenario name of the natural rounds (his stream going on)
NAT = "nat"


def scenario_weights(values: Mapping[str, float], scen: Mapping[str, Any] | None,
                     timing: str = "equal") -> dict[str, float]:
    """M3 (design §1.3): the weight of each scenario of a line given its values (``values``: name -> V, ``"nat"`` and
    every key of ``scen["keys"]``). ``scen``: the root's scenarios, ``{"keys": [...], "p": {key: send-model mass},
    "h": {key: horizon}, "p_drop": {horizon: mass of the rows left out}, "horizons": [...]}``. ``timing`` (the
    design's ``threat_timing``): ``"equal"`` = a family's mass split over the horizons in equal parts (``w_s =
    p_s / len(horizons)``); the mass left out at a horizon goes to the worst-valued scenario of that horizon (none
    there: the worst of all); ``w_nat = 1 - the rest``. ``"worst"`` = today's reading: the horizon whose mixture is
    lowest takes all the weight (``p_none_h`` to nat, ``p_s`` to its rows, its drop to its worst row). The weights sum
    to 1."""
    w: dict[str, float] = {NAT: 1.0}
    if not scen or not scen.get("keys"):
        return w
    keys = [k for k in scen["keys"] if k in values]
    hz = list(scen.get("horizons") or sorted({str(scen["h"][k]) for k in keys}))
    if not hz:
        return w
    p = {k: max(0.0, float(scen["p"].get(k, 0.0))) for k in keys}
    drop = {h: max(0.0, float((scen.get("p_drop") or {}).get(h, 0.0))) for h in hz}

    def worst(ks: Sequence[str]) -> str:
        pool = list(ks) or list(values)
        return min(pool, key=lambda k: (float(values[k]), k))

    def mixture(h: str) -> dict[str, float]:
        out: dict[str, float] = {}
        at = [k for k in keys if str(scen["h"][k]) == h]
        for k in at:
            out[k] = out.get(k, 0.0) + p[k]
        if drop[h] > 0.0:
            kk = worst(at)
            out[kk] = out.get(kk, 0.0) + drop[h]
        rest = max(0.0, 1.0 - sum(out.values()))
        out[NAT] = out.get(NAT, 0.0) + rest
        tot = sum(out.values())
        return {k: v / tot for k, v in out.items()} if tot > 0 else {NAT: 1.0}

    if timing == "worst":
        mixes = [mixture(h) for h in hz]
        return min(mixes, key=lambda m: sum(v * float(values[k]) for k, v in m.items()))
    w = {}
    for h in hz:
        for k, v in mixture(h).items():
            w[k] = w.get(k, 0.0) + v / len(hz)
    return w


def line_scen_value(row: Mapping[str, Any], gd: Any, rnd: int, p: ValueParams = ValueParams(), *,
                    wait: Mapping[str, Any] | None = None, dfw: float = 0.0, timing: str = "equal",
                    wait_round_ticks: float | None = None, align_end: bool = True) -> dict[str, Any] | None:
    """M3: ``V(o) = sum_s w_s x V(row of o in scenario s)`` of a line row with scenarios (``row["scen"]``: key -> the
    fork's end state in his rush ``key``; the row's own fields: the natural rounds with his stream; ``row["scen_def"]``:
    :func:`scenario_weights`' ``scen``). A scenario not forked for this option (staging, design §3.3) counts at
    ``wait``'s row of that scenario plus the option's closed-form ``dfw`` [A-STAGE] (in dollars; through ``P`` when
    the win scale is set); with no wait row there, at the option's own natural value. Returns ``{"V", "D", "P",
    "dead", "per": {name: {"V", "D", "w", "est", "lives_lost", "dead"}}, "read", "est", "e_lives_lost", "dead_w"}``;
    None when the natural row is not readable. A row without scenarios: :func:`line_row_value` with weight 1.
    ``align_end`` (item 2): each scenario of the row read at the tick wait's row of it ended (``row_value``'s
    ``ref_end_tick``)."""
    wsubs = (wait or {}).get("scen") or {}

    def ref(w: Mapping[str, Any] | None) -> int | None:
        if not align_end or not w or w.get("refused") or w.get("end_tick") is None:
            return None
        return int(w["end_tick"])

    send = row.get("send")  # item 4: our send's branches on his side (a RUSH row as a line)

    def his_l(r: Mapping[str, Any]) -> float:
        return float((r.get("his") or {}).get("lives") or 0.0)

    nat = line_row_value(row, gd, rnd, p, wait_round_ticks=wait_round_ticks, ref_end_tick=ref(wait))
    if nat is None:
        return None
    if send:
        nat = _with_send(nat, send, his_l(row), rnd, p)
    rt = row.get("round_ticks") or wait_round_ticks
    per: dict[str, dict[str, Any]] = {NAT: {"V": float(nat["V"]), "D": float(nat["D"]), "est": False,
                                            "lives_lost": int(row.get("lives_lost") or 0), "dead": bool(nat["dead"]),
                                            "W_me": float(nat["W_me"]), "W_him": float(nat["W_him"])}}
    scen = row.get("scen_def") or {}
    subs = row.get("scen") or {}
    for k in scen.get("keys") or ():
        sub = subs.get(k)
        rv = None
        if sub is not None:
            rv = line_row_value(dict(row, **sub), gd, rnd, p, wait_round_ticks=rt or wait_round_ticks,
                                ref_end_tick=ref(wsubs.get(k)))
            if rv is not None and send:
                rv = _with_send(rv, send, his_l(dict(row, **sub)), rnd, p)
        if rv is not None:
            per[k] = {"V": float(rv["V"]), "D": float(rv["D"]), "est": False,
                      "lives_lost": int(sub.get("lives_lost") or 0), "dead": bool(rv["dead"]),
                      "W_me": float(rv["W_me"]), "W_him": float(rv["W_him"])}
            continue
        ws = wsubs.get(k)
        wv = None if ws is None else line_row_value(dict(wait, **ws), gd, rnd, p, wait_round_ticks=rt)
        if wv is not None:
            d = float(wv["D"]) + float(dfw)
            if send and not wv["dead"]:
                # an unread scenario of a send: wait's row of it + the send's own dFW + its mean cut of his wealth
                d += sum(w * (float(wv["W_him"]) if dead else dw)
                         for w, dw, dead in send_effect(send, his_l(dict(wait, **ws)), rnd, p))
            pr = win_prob(d, rnd, p)
            v = d if pr is None else (float(wv["V"]) if wv["dead"] else float(pr))
            per[k] = {"V": float(v), "D": d, "est": True, "lives_lost": int(ws.get("lives_lost") or 0),
                      "dead": bool(wv["dead"]), "W_me": float(wv["W_me"]), "W_him": float(wv["W_him"])}
        else:
            per[k] = dict(per[NAT], est=True)
    w = scenario_weights({k: v["V"] for k, v in per.items()}, scen, timing)
    for k, v in per.items():
        v["w"] = float(w.get(k, 0.0))
    V = sum(v["w"] * v["V"] for v in per.values())
    D = sum(v["w"] * v["D"] for v in per.values())
    return {"V": V, "D": D, "P": win_prob(D, rnd, p), "dead": bool(nat["dead"]), "per": per,
            "read": sum(1 for v in per.values() if not v["est"]), "est": sum(1 for v in per.values() if v["est"]),
            "e_lives_lost": sum(v["w"] * v["lives_lost"] for v in per.values()),
            "dead_w": sum(v["w"] for v in per.values() if v["dead"])}


def stage3_value(row: Mapping[str, Any], wait: Mapping[str, Any], rv: Mapping[str, Any], gd: Any, rnd: int,
                 p: ValueParams = ValueParams(), wait_round_ticks: float | None = None) -> float | None:
    """Item 11 (design §3.3 item 4): the line's value with its base scenario read at the start of round
    ``stop_round + 1`` (the row's ``stage3`` fork, wait's at the same reference tick) in place of the base row:
    ``V + w_nat x (V_3 - V_nat)``; None without a stage-3 read. ``rv``: the row's :func:`line_scen_value`."""
    s3 = row.get("stage3")
    if not s3 or s3.get("refused") or s3.get("ours") is None:
        return None
    w3 = wait.get("stage3") or {}
    ref = None if row is wait or not w3 or w3.get("refused") else w3.get("end_tick")
    r3 = line_row_value(dict(row, **s3), gd, rnd, p, wait_round_ticks=wait_round_ticks, ref_end_tick=ref)
    if r3 is None:
        return None
    if row.get("send"):
        r3 = _with_send(r3, row["send"], float((s3.get("his") or {}).get("lives") or 0.0), rnd, p)
    nat = (rv.get("per") or {}).get(NAT) or {"V": rv["V"], "w": 1.0}
    return float(rv["V"]) + float(nat.get("w", 1.0)) * (float(r3["V"]) - float(nat["V"]))


def t2_view(row: Mapping[str, Any], wait_view: Mapping[str, Any] | None = None) -> dict[str, Any] | None:
    """Round 9 item 1 (the typed mix): ``row`` as its second-type read saw it (``row["t2"]``: the fork fields of the
    natural rounds and of the scenarios it forked, his typed part played by the belief's second type): those fields in
    place of the row's own, its scenarios only the ones that read forked (the others count at ``wait_view``'s, as the
    staging does), no stage-3 read. A row that reads his side off wait's (a send, ``his_at_ref``) reads it off
    ``wait_view`` (wait's second-type view). None without a readable second-type read."""
    t2 = row.get("t2")
    if not t2 or t2.get("refused") or t2.get("ours") is None or t2.get("his") is None:
        return None
    v = dict(row)
    for k, x in t2.items():
        if k != "type":
            v[k] = x
    v["scen"] = {s: dict(sub) for s, sub in (t2.get("scen") or {}).items()}
    v.pop("stage3", None)
    v.pop("t2", None)
    return his_off_wait(v, wait_view)


def his_ref(row: Mapping[str, Any]) -> bool:
    """A row that reads his side off wait's row (a send: the offence branches price his reaction; an option that sends
    nothing: ``his_at_ref``), not off its own fork."""
    return bool(row.get("send") or row.get("his_at_ref"))


def his_off_wait(v: dict[str, Any], wait_view: Mapping[str, Any] | None) -> dict[str, Any]:
    """``v`` (a row view, changed in place) with his side read off ``wait_view`` of each scenario as the lab does
    (``DefenceLab._rush_his``) when the row reads his side off wait's (:func:`his_ref`)."""
    if wait_view is None or not his_ref(v):
        return v
    return _his_from(v, wait_view)


def _his_from(v: dict[str, Any], wait_view: Mapping[str, Any]) -> dict[str, Any]:
    """:func:`his_off_wait`'s replacement, whatever the row: ``v``'s his side (natural and each scenario) read off
    ``wait_view``'s."""
    v["his"], v["his_dead"] = wait_view.get("his"), wait_view.get("his_dead")
    wsc = wait_view.get("scen") or {}
    subs = {}
    for s, sub in (v.get("scen") or {}).items():
        sub = dict(sub)
        if not sub.get("refused"):
            ws = wsc.get(s)
            if ws and not ws.get("refused"):
                sub["his"], sub["his_dead"] = ws.get("his"), ws.get("his_dead")
            else:
                sub["his"], sub["his_dead"], sub["his_ref"] = wait_view.get("his"), wait_view.get("his_dead"), "nat"
        subs[s] = sub
    v["scen"] = subs
    return v


def typed_mix_root(wait: Mapping[str, Any], value_of: Any) -> dict[str, Any] | None:
    """Round 9 item 1: the typed mix of a root from its wait row: ``wait["t2_type"]`` (the belief's second type at the
    root), ``wait["t2_w"]`` (its weight, normalised over the top two) and wait's second-type read; ``value_of(row,
    wait_or_None)`` values a row as the caller does. Returns ``{"type", "w2", "wait_view", "v1", "v2", "d1", "d2",
    "v2_ref", "d2_ref", "shift", "shift_d"}`` (``shift`` = w2 x (V2 - V1) of wait: what a row with no second read of
    its own moves by; ``v2_ref`` / ``d2_ref``: wait's top-type row with his side read off ``wait_view`` and valued
    against it, exactly as a "his_ref" row's second view is (:func:`typed_mix_row`), the view a "his_ref" row is
    measured against), None when the root has no mix (or no ``v2_ref``)."""
    w2 = float(wait.get("t2_w") or 0.0)
    typ = wait.get("t2_type")
    t2 = wait.get("t2") or {}
    if w2 <= 0.0 or not typ or t2.get("type") != typ:
        return None
    wv = t2_view(wait)
    if wv is None:
        return None
    r1, r2 = value_of(wait, None), value_of(wv, None)
    if r1 is None or r2 is None:
        return None
    vr = _his_ref_view(wait, wv, force=True)
    rr = value_of(vr, wv)
    if rr is None:
        return None
    return {"type": str(typ), "w2": w2, "wait_view": wv, "v1": float(r1["V"]), "v2": float(r2["V"]),
            "d1": float(r1["D"]), "d2": float(r2["D"]), "v2_ref": float(rr["V"]), "d2_ref": float(rr["D"]),
            "shift": w2 * (float(r2["V"]) - float(r1["V"])), "shift_d": w2 * (float(r2["D"]) - float(r1["D"]))}


def _his_ref_view(row: Mapping[str, Any], wait_view: Mapping[str, Any], force: bool = False) -> dict[str, Any]:
    """The second view of a row that reads his side off wait's (:func:`his_ref`): the row's own top-type fork for our
    side, his side off ``wait_view`` (:func:`his_off_wait`), no stage-3 read. ``force``: for wait's own row (not a
    "his_ref" row itself), read and valued as one (``his_at_ref``)."""
    v = dict(row)
    if force:
        v["his_at_ref"] = True
    v = his_off_wait(v, wait_view)
    v.pop("stage3", None)
    return v


def typed_mix_row(row: Mapping[str, Any], rv: Mapping[str, Any], mix: Mapping[str, Any] | None,
                  value_of: Any, is_wait: bool = False) -> tuple[float, float, str | None]:
    """Round 9 item 1: a row's mixed ``(V, D, how)``: ``w1 x V1 + w2 x V2``, V2 from its own second-type read of the
    root's second type (``how`` "own"), or, for a row that reads his side off wait's (:func:`his_ref`: his type plays
    only his field, so our side of its fork is the type's either way), its own read with his side off wait's
    second-type view ("his_ref"); else ``V1`` + wait's shift ("shift"). ``rv``: its value under the top type;
    ``(V1, D1, None)`` when the root has no mix. A "his_ref" row is measured against wait on the same view: its
    second-view value minus wait's (``mix["v2_ref"]``: wait's top-type fork with his side off the same view), plus
    wait's own second-type value, so ``V(row) - V(wait) = w1 x (V1 row - V1 wait) + w2 x (V2_ref row - V2_ref wait)``
    and a row whose fork equals wait's reads 0."""
    v1, d1 = float(rv["V"]), float(rv["D"])
    if mix is None:
        return v1, d1, None
    w2 = float(mix["w2"])
    if is_wait:
        return (1.0 - w2) * float(mix["v1"]) + w2 * float(mix["v2"]), \
            (1.0 - w2) * float(mix["d1"]) + w2 * float(mix["d2"]), "own"
    t2 = row.get("t2") or {}
    how, v = None, None
    if t2.get("type") == mix["type"]:
        how, v = "own", t2_view(row, mix["wait_view"])
    elif his_ref(row):
        how, v = "his_ref", _his_ref_view(row, mix["wait_view"])
    r2 = None if v is None else value_of(v, mix["wait_view"])
    if r2 is not None:
        if how == "his_ref":
            v2 = float(r2["V"]) + float(mix["v2"]) - float(mix["v2_ref"])
            d2 = float(r2["D"]) + float(mix["d2"]) - float(mix["d2_ref"])
            return (1.0 - w2) * v1 + w2 * v2, (1.0 - w2) * d1 + w2 * d2, how
        return (1.0 - w2) * v1 + w2 * float(r2["V"]), (1.0 - w2) * d1 + w2 * float(r2["D"]), how
    return v1 + float(mix["shift"]), d1 + float(mix["shift_d"]), "shift"


def line_table(rows: Sequence[Mapping[str, Any]], wait: Mapping[str, Any], gd: Any, rnd: int,
               p: ValueParams = ValueParams(), *, timing: str = "equal", same_depth: bool = True,
               barred: Any = None, extra: Any = None) -> dict[str, Any] | None:
    """The line table of one root, one definition for the core's choice (``RuleCoreV2._lines``) and the lab's
    stage-3 choice (``DefenceLab._line_stage3``). ``rows``: the root's line rows (``wait`` among them, the same
    object); each row valued by :func:`line_scen_value` / :func:`line_row_value` against wait (wait's round clock),
    allowed by :func:`line_allowed` (and not ``barred(row)``), mixed over his top two types (:func:`typed_mix_root`,
    :func:`typed_mix_row`), read at stage 3 (:func:`stage3_value`), and its advantage over wait measured:
    ``same_depth`` (the core's ``lines_same_depth``): ``adv = V3(row) - V3(wait)`` for a row with its own stage-3 read
    when wait has one, else ``V12(row) - V12(wait)``, the entries ordered by adv; off: the stage-3 values of wait and
    the best two rows replace their values when all three have one, the entries ordered by value (the choice before
    2026-11-14). ``extra(wait_entry)``: further pre-valued rows ``(row, rv, allowed)`` (the offence lab's rush rows)
    that are mixed and ordered with the rest but cannot have a stage-3 read (``can_s3`` False). Returns ``{"entries"
    (in the choice's order), "scored" (by value), "wait" (wait's entry), "mix", "how", "w12", "w3" (wait's stage-3
    value or None), "s3_applied", "v3" (key -> stage-3 value of the rows compared there), "flags", "value_of"}``;
    each entry ``{"row", "key", "rv", "V", "D", "V12", "V3", "adv", "s3", "wait_v", "allowed", "is_wait", "can_s3",
    "t2_how"}``. None when wait's row is not readable."""
    rt_w = wait.get("round_ticks")

    def value_of(r: Mapping[str, Any], w: Mapping[str, Any] | None) -> Any:
        if r.get("scen_def") or r.get("send"):
            return line_scen_value(r, gd, rnd, p, wait=w, dfw=float(r.get("dfw") or 0.0), timing=str(timing),
                                   wait_round_ticks=rt_w)
        return line_row_value(r, gd, rnd, p, wait_round_ticks=rt_w,
                              ref_end_tick=None if w is None else w.get("end_tick"))

    entries: list[dict[str, Any]] = []
    for r in rows:
        rv = value_of(r, None if r is wait else wait)
        if rv is None:
            continue
        ws = [(float(v["w"]), v) for v in rv["per"].values()] if "per" in rv else [(1.0, rv)]
        ok = line_allowed(ws, p) and not (barred is not None and barred(r))
        entries.append({"row": r, "key": r.get("key"), "rv": rv, "V": float(rv["V"]), "D": float(rv["D"]),
                        "allowed": bool(ok), "is_wait": r is wait, "can_s3": True, "t2_how": None})
    wait_e = next((e for e in entries if e["is_wait"]), None)
    if wait_e is None:
        return None
    if extra is not None:
        for r, rv, ok in extra(wait_e) or ():
            entries.append({"row": r, "key": r.get("key"), "rv": rv, "V": float(rv["V"]), "D": float(rv["D"]),
                            "allowed": bool(ok), "is_wait": False, "can_s3": False, "t2_how": None})
    mix = typed_mix_root(wait, value_of)
    hw: dict[str, int] = {}
    if mix is not None:
        for e in entries:
            v2, d2, how = typed_mix_row(e["row"], e["rv"], mix, value_of, is_wait=e["is_wait"])
            hw[str(how)] = hw.get(str(how), 0) + 1
            e["rv"] = dict(e["rv"], V=float(v2), D=float(d2), V1=float(e["V"]), t2_how=how)
            e.update(V=float(v2), D=float(d2), t2_how=how)

    def by_v(e: Mapping[str, Any]) -> tuple:
        return (-round(float(e["V"]), 4), -float(e["D"]), 0 if e["is_wait"] else 1, str(e["key"]))

    entries.sort(key=by_v)
    for e in entries:
        e["V12"], e["V3"] = float(e["V"]), None
    w12 = float(wait_e["V12"])
    flags: list[str] = []
    w3: float | None = None
    v3: dict[str, float] = {}
    s3_applied = False
    if same_depth:
        # every row carrying its own stage-3 read is compared with wait at stage 3 whenever wait has one
        w3 = stage3_value(wait, wait, wait_e["rv"], gd, rnd, p, rt_w) if wait.get("stage3") else None
        if w3 is not None:
            for e in entries:
                if not e["is_wait"] and e["can_s3"] and e["row"].get("stage3"):
                    val = stage3_value(e["row"], wait, e["rv"], gd, rnd, p, rt_w)
                    if val is not None:
                        e["V3"] = float(val)
            if any(e["V3"] is not None for e in entries):
                s3_applied = True
                wait_e["V3"] = float(w3)
    else:
        top2 = [e for e in entries if not e["is_wait"]][:2]
        s3 = [wait_e] + top2
        if top2 and all(e["row"].get("stage3") for e in s3):
            vals = [stage3_value(e["row"], wait, e["rv"], gd, rnd, p, rt_w) for e in s3]
            if all(v is not None for v in vals):
                s3_applied = True
                for e, v in zip(s3, vals):
                    e["V3"] = float(v)
                w3 = float(wait_e["V3"])
        if not s3_applied and wait.get("stage3"):
            # wait carries its stage-3 read but a top-two row does not (or a value is missing): all compared at 1/2
            flags.append("lines_stage3_partial")
    if s3_applied:
        v3 = {str(e["key"]): float(e["V3"]) for e in entries if e["V3"] is not None}
        flags.append("lines_stage3")
        for e in entries:
            if e["V3"] is not None:
                e["V"] = float(e["V3"])
        entries.sort(key=by_v)
    for e in entries:
        if s3_applied and e["V3"] is not None:
            e.update(adv=float(e["V3"]) - float(wait_e["V3"]), s3=True, wait_v=float(wait_e["V3"]))
        else:
            e.update(adv=float(e["V12"]) - w12, s3=False, wait_v=w12)
    scored = list(entries)
    order = (sorted(entries, key=lambda e: (-round(float(e["adv"]), 4), -float(e["D"]), 0 if e["is_wait"] else 1,
                                            str(e["key"])))
             if same_depth else scored)
    return {"entries": order, "scored": scored, "wait": wait_e, "mix": mix, "how": hw, "w12": w12,
            "w3": None if w3 is None else float(w3), "s3_applied": s3_applied, "v3": v3, "flags": flags,
            "value_of": value_of}


def line_value(rows: Sequence[tuple[float, Mapping[str, Any]]]) -> float:
    """``V(o) = sum_s w_s x V(row s)`` over ``(weight, row_value)`` pairs (M1: one row, the natural rounds)."""
    tot = sum(float(w) for w, _r in rows)
    if tot <= 0.0:
        return -math.inf
    return sum(float(w) * float(r["V"]) for w, r in rows) / tot


def line_allowed(rows: Sequence[tuple[float, Mapping[str, Any]]], p: ValueParams = ValueParams()) -> bool:
    """The hard floor switch (``death_floor``): with it off every line is allowed; on, a line whose dying rows weigh
    more than the floor is not."""
    if p.death_floor is None:
        return True
    tot = sum(float(w) for w, _r in rows) or 1.0
    return sum(float(w) for w, r in rows if r.get("dead")) / tot <= float(p.death_floor) + 1e-12


__all__ = ["COLLECT_RATE", "ECO_POWER_INCOME_MAX", "LIFE_PRICE_LIVES", "NAT", "ValueParams", "by_round", "dfw_max", "forward_wealth",
           "income_per_round", "life_price", "line_allowed", "line_row_value", "line_scen_value", "line_table", "line_value",
           "option_bound", "send_bound", "send_branches", "send_effect", "wait_back",
           "liquid", "lives_value", "margin", "payout_ticks", "payouts_per_round", "row_value", "scenario_weights",
           "sell_modifier", "side_wealth", "his_off_wait", "his_ref", "t2_view", "typed_mix_root", "typed_mix_row", "upper_bound", "win_prob",
           "win_scale"]
