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
    tail = float(by_round(p.fw_tail_rounds_by_round, rnd, 0.0) or 0.0)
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
              root_ours: Any = None, p: ValueParams = ValueParams()) -> dict[str, Any]:
    """The value of one fork row: ``{"W_me", "W_him", "D", "P", "V", "dead", "his_dead", "lived"}`` (module
    docstring). ``root_ours``: our side at the root (the dollar form of a death); ``lived``: the share of the horizon
    we lived (1 alive)."""
    dead, his_dead = _dead(ours), _dead(his)
    span = max(1, int(end_tick) - int(root_tick))
    lived = 1.0
    if dead:
        dt = _get(ours, "death_tick")
        lived = 0.0 if dt is None else min(1.0, max(0.0, (int(dt) - int(root_tick)) / float(span)))
    w_me = side_wealth(ours, gd, round_ticks, rnd, p)
    w_him = side_wealth(his, gd, round_ticks, rnd, p)
    if dead:
        w_root = side_wealth(root_ours, gd, round_ticks, rnd, p) if root_ours is not None else 0.0
        w_me = float(p.death_delay_eps) * lived * w_root  # death_as_dollars: all is lost, a later death a little less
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
                   wait_round_ticks: float | None = None) -> dict[str, Any] | None:
    """:func:`row_value` of a DefenceLab line row (``lab.defence._line_row``: ``ours`` / ``his`` / ``root_ours``,
    ``base_tick``, ``end_tick``, ``round_ticks``), its round clock the row's own, else ``wait_round_ticks``, else the
    game data's round length (``economy.ledger.round_ticks``); None for a row without both sides. The one reading of
    a line row for the lab (its bound and pruning) and the core (the choice)."""
    if row.get("refused") or row.get("ours") is None or row.get("his") is None:
        return None
    rt = row.get("round_ticks") or wait_round_ticks
    if not rt:
        from bloonsim.economy import ledger as L

        rt = float(L.round_ticks(gd, max(1, int(rnd))))
    return row_value(row["ours"], row["his"], gd, round_ticks=float(rt), rnd=int(rnd), root_tick=int(row["base_tick"]),
                     end_tick=int(row.get("end_tick") or row["base_tick"]), root_ours=row.get("root_ours"), p=p)


def dfw_max(*, eco: bool, cost: float, rate_added: float, power: bool, rounds_left: float, rnd: int, gd: Any,
            p: ValueParams = ValueParams(), use_worth: float | None = None) -> float:
    """Design §3.2's closed form: the most forward wealth an option can add by the horizon with no leak. An eco
    line: the farm income it adds x (the rounds left to the horizon + the tail) x :data:`COLLECT_RATE`, less what its
    price loses to the sell rule; a defence line: minus that loss; a power use: minus a use's worth."""
    loss = (1.0 - sell_modifier(gd)) * float(cost)
    if power:
        w = float(by_round(p.use_worth_by_round, rnd, 0.0) or 0.0) if use_worth is None else float(use_worth)
        return -w
    if eco:
        tail = float(by_round(p.fw_tail_rounds_by_round, rnd, 0.0) or 0.0)
        return float(rate_added) * (max(0.0, float(rounds_left)) + tail) * COLLECT_RATE - loss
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
                    wait_round_ticks: float | None = None) -> dict[str, Any] | None:
    """M3: ``V(o) = sum_s w_s x V(row of o in scenario s)`` of a line row with scenarios (``row["scen"]``: key -> the
    fork's end state in his rush ``key``; the row's own fields: the natural rounds with his stream; ``row["scen_def"]``:
    :func:`scenario_weights`' ``scen``). A scenario not forked for this option (staging, design §3.3) counts at
    ``wait``'s row of that scenario plus the option's closed-form ``dfw`` [A-STAGE] (in dollars; through ``P`` when
    the win scale is set); with no wait row there, at the option's own natural value. Returns ``{"V", "D", "P",
    "dead", "per": {name: {"V", "D", "w", "est", "lives_lost", "dead"}}, "read", "est", "e_lives_lost", "dead_w"}``;
    None when the natural row is not readable. A row without scenarios: :func:`line_row_value` with weight 1."""
    nat = line_row_value(row, gd, rnd, p, wait_round_ticks=wait_round_ticks)
    if nat is None:
        return None
    rt = row.get("round_ticks") or wait_round_ticks
    per: dict[str, dict[str, Any]] = {NAT: {"V": float(nat["V"]), "D": float(nat["D"]), "est": False,
                                            "lives_lost": int(row.get("lives_lost") or 0), "dead": bool(nat["dead"])}}
    scen = row.get("scen_def") or {}
    subs = row.get("scen") or {}
    wsubs = (wait or {}).get("scen") or {}
    for k in scen.get("keys") or ():
        sub = subs.get(k)
        rv = None
        if sub is not None:
            rv = line_row_value(dict(row, **sub), gd, rnd, p, wait_round_ticks=rt or wait_round_ticks)
        if rv is not None:
            per[k] = {"V": float(rv["V"]), "D": float(rv["D"]), "est": False,
                      "lives_lost": int(sub.get("lives_lost") or 0), "dead": bool(rv["dead"])}
            continue
        ws = wsubs.get(k)
        wv = None if ws is None else line_row_value(dict(wait, **ws), gd, rnd, p, wait_round_ticks=rt)
        if wv is not None:
            d = float(wv["D"]) + float(dfw)
            pr = win_prob(d, rnd, p)
            v = d if pr is None else (float(wv["V"]) if wv["dead"] else float(pr))
            per[k] = {"V": float(v), "D": d, "est": True, "lives_lost": int(ws.get("lives_lost") or 0),
                      "dead": bool(wv["dead"])}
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


__all__ = ["COLLECT_RATE", "LIFE_PRICE_LIVES", "NAT", "ValueParams", "by_round", "dfw_max", "forward_wealth",
           "income_per_round", "life_price", "line_allowed", "line_row_value", "line_scen_value", "line_value",
           "liquid", "lives_value", "margin", "payout_ticks", "payouts_per_round", "row_value", "scenario_weights",
           "sell_modifier", "side_wealth", "upper_bound", "win_prob", "win_scale"]
