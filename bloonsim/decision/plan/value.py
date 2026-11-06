"""The v2 planner's value V (docs/decision/OVERHAUL_V2_SPEC_2026-11-05.md §1; INTERFACES §2 "value.py").

A candidate c is forked to the horizon H under his branches b; each branch's end state is read on both sides
(:func:`features_at`). With L_b / L'_b our / his lives, E_b / E'_b the forward economies (:func:`economy`), P / P'
the powers left and D / D' the defence steps:

    logit(c) = beta_L x (EV_w[L_b] - EV_w[L'_b]) + beta_E x (EV_b[E_b] - EV_b[E'_b])
               + beta_P x (EV_b[P_b] - EV_b[P'_b]) - beta_D x (EV_b[D_b] - EV_b[D'_b])
    V(c)     = 0 when any plausible branch has our side dead, else sigmoid(logit(c))

EV_w = the weighted mean over EVERY branch with weight > 0, the ``rush`` branch included (its weight is the pro rush
probability of the round; it is not plausible, so it never enters the survival bound); EV = the weighted mean over
the table branches with weight > 0, ``rush`` excluded. L_worst / lives_lost_worst and the survival bound run over
the plausible branches. The betas are the pro fit of
``bloonsim/decision/value_fit.json`` (``tools/fit_value.py``; spec §1.1 row 3): no coefficient is written here.
Cash enters only through E at the forward-economy rate (beta_E), never with the fit's negative cash coefficient
(spec §1.1 (iii): unspent cash at a round start is a confound of the dataset; a fork's cash at H is an asset).
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Iterable, Sequence

from bloonsim.decision import econ
from bloonsim.decision.plan.types import BranchOutcome, Candidate, Evaluation, SideRead

FIT_PATH = Path(__file__).resolve().parents[1] / "value_fit.json"
#: owner 2026-11-06: the forward-economy dollars one life is worth in V (death is an absolute bound regardless)
LIFE_VALUE_DOLLARS = 50.0
SCHEMA = "value_fit/1"
#: ties within this of V fall to the cheaper outlay, the fewer actions, then hold (spec §1.2)
TIE_EPS = 1e-4

_FIT: dict[str, Any] | None = None


def load_fit(path: str | Path | None = None) -> dict[str, Any]:
    """``bloonsim/decision/value_fit.json`` (schema ``value_fit/1``; cached for the default path). Raises
    ValueError on another schema or a missing coefficient."""
    global _FIT
    if path is None and _FIT is not None:
        return _FIT
    p = Path(path) if path is not None else FIT_PATH
    d = json.loads(p.read_text(encoding="utf-8"))
    if d.get("schema") != SCHEMA:
        raise ValueError(f"{p}: schema {d.get('schema')!r}, want {SCHEMA!r}")
    for k in ("beta_L", "beta_E", "beta_P", "beta_D", "n_rows", "manifest_sha", "cv_table"):
        if k not in d:
            raise ValueError(f"{p}: no {k!r}")
    if path is None:
        _FIT = d
    return d


# ------------------------------------------------------------------------------------------------------------------
# the read of one side
# ------------------------------------------------------------------------------------------------------------------

def _towers(state: Any, side: int, gd: Any) -> list[Any]:
    """``side``'s real towers (kind "tower", a type of the game data), by id (``reactions._towers``)."""
    from bloonsim.decision.reactions import _towers as towers_of

    return towers_of(state, gd, side)


def _powers_left(player: Any) -> int:
    """Uses left over the player's power trackers (``PlayerState.powers``: max_uses - uses each, the Observation's
    ``PowerView.uses_left``); 0 when the state carries no trackers."""
    total = 0
    for t in getattr(player, "powers", None) or ():
        try:
            total += max(0, int(t.max_uses) - int(t.uses))
        except (AttributeError, TypeError, ValueError):
            continue
    return total


def features_at(state: Any, side: int, gd: Any, *, expired: float = 0.0, death_tick: int | None = None) -> SideRead:
    """One side of a MatchState (any tick, either side): lives, cash, income, the alive bananas (value x
    money_multiplier, life-giving ones excluded: ``engine.collectables.collectables_of``), ``expired`` (the bananas
    that expired since the fork start: the forker's events, passed in), the banks' balances, the eco towers'
    sell-back (``reactions.sell_values``), ``econ.farm_rate`` of the eco towers, the defence steps (non-farm tiers +
    non-farm towers), the farm count / tiers, the powers left and dead (lives <= 0 or game over)."""
    from bloonsim.decision.reactions import ECO_TOWERS, sell_values
    from bloonsim.engine.collectables import collectables_of

    d = int(side)
    pl = state.players[d]
    sd = state.sides[d]
    eco = {t for t in ECO_TOWERS if t in gd.towers}
    towers = _towers(state, d, gd)
    farms = [(str(t.type_name), int(t.p1), int(t.p2)) for t in towers if t.type_name in eco]
    nonfarm = [t for t in towers if t.type_name not in eco]
    unc = sum(float(c.value) * float(c.money_multiplier) for c in collectables_of(sd, d)
              if not getattr(c, "gives_lives", False))
    bank = sum(float(t.bank.balance) for t in sd.towers.values() if getattr(t, "bank", None) is not None)
    sell = sum(v for _, v in sell_values(state, gd, d))
    lives = int(pl.lives)
    return SideRead(lives=lives, cash=float(pl.cash), income=float(pl.income), uncollected=float(unc),
                    expired=float(expired), bank=float(bank), sell=float(sell),
                    farm_rate=float(econ.farm_rate(gd, farms)),
                    def_steps=int(sum(int(t.p1) + int(t.p2) for t in nonfarm) + len(nonfarm)),
                    powers_left=_powers_left(pl), farms=len(farms), farm_tiers=int(sum(a + b for _, a, b in farms)),
                    dead=lives <= 0 or bool(getattr(pl, "game_over", False)), death_tick=death_tick)


# ------------------------------------------------------------------------------------------------------------------
# the forward economy
# ------------------------------------------------------------------------------------------------------------------

def remaining(round_h: int, gd: Any) -> tuple[int, float]:
    """(R_rem, P_rem) from round ``round_h``: the rounds to the pro p50 game length (``econ.rem_rounds`` with econ's
    default knobs and ``farm_curve.json``'s remaining rounds) and the income payouts in them (``econ.rem_payouts``
    at ``give_cash_timer``)."""
    k = econ.DEFAULTS
    r_h = max(1, int(round_h))
    r_rem = econ.rem_rounds(r_h, int(k["game_len_round"]), int(k["min_rem_rounds"]),
                            econ.curve_rem_rounds(r_h) if k.get("rem_from_curve", True) else None)
    period = float(getattr(gd.rules, "give_cash_timer", 6.0) or 6.0)
    return r_rem, float(econ.rem_payouts(gd, r_h, r_rem, period))


def economy(read: SideRead, round_h: int, gd: Any, *, collect_rate: float = econ.DEFAULTS["collect_rate"]) -> float:
    """E of spec §1.2 (``econ.terminal_value``'s formula): cash + (uncollected + expired) x collect_rate + bank +
    income x P_rem + farm_rate x R_rem x collect_rate + sell."""
    r_rem, p_rem = remaining(round_h, gd)
    cr = float(collect_rate)
    return (float(read.cash) + (float(read.uncollected) + float(read.expired)) * cr + float(read.bank)
            + float(read.income) * p_rem + float(read.farm_rate) * float(r_rem) * cr + float(read.sell))


# ------------------------------------------------------------------------------------------------------------------
# the value
# ------------------------------------------------------------------------------------------------------------------

def _sigmoid(x: float) -> float:
    if x >= 0:
        return 1.0 / (1.0 + math.exp(-x))
    e = math.exp(x)
    return e / (1.0 + e)


def _ev(pairs: Iterable[tuple[float, float]]) -> float:
    pairs = list(pairs)
    tw = sum(w for w, _ in pairs)
    if tw <= 0:
        return sum(v for _, v in pairs) / len(pairs) if pairs else 0.0
    return sum(w * v for w, v in pairs) / tw


def evaluate(candidate: Candidate, outcomes: Sequence[BranchOutcome], round_h: int, gd: Any,
             fit: dict[str, Any] | None = None, *, lives_now: int | None = None, cached: bool = False,
             d_now: tuple[int, int] | None = None, sold_value: float = 0.0) -> Evaluation:
    """V of ``candidate`` from its branch outcomes (module docstring). Outcomes with an ``error`` are left out (the
    planner drops a candidate whose fork errors); with none left V is 0 and the logit -inf. ``lives_now``: our lives
    at the decision (``lives_lost_worst`` = lives_now - L_worst); None reads the best branch's lives as the
    reference. The expectation runs over the branches with weight > 0 other than ``rush`` (equal weights when none
    has a weight; every valid branch when only ``rush`` ran).

    ``d_now`` = (our, his) defence steps at the decision: the defence term then prices ADDED steps only,
    ``beta_D x (EV max(0, D_b - D_now) - EV max(0, D'_b - D'_now))`` (replay proof m19 t7227, m21 t11881 / t25741:
    with the plain gap a sale of defence towers read as a gain; his added steps are our pressure and stay a gain).
    None: the plain gap (spec §1.2). ``sold_value``: the cash the candidate's own sales produced
    (``Candidate.sales``), taken off E_ours: a sale converts a tower into cash at the sell-back rate, it is no new
    economy."""
    f = fit if fit is not None else load_fit()
    bL, bE, bP, bD = (float(f[k]) for k in ("beta_L", "beta_E", "beta_P", "beta_D"))
    # owner 2026-11-06 ("just price a life at like 50 unless you die"): a life is worth LIFE_VALUE_DOLLARS of forward
    # economy; the fit's $1,063 per life (a weak round-start logistic, AUC 0.58) made any forecast leak beat any
    # farm (the v2 planner sold its only farm against an eco stream). Death keeps its absolute bound (V = 0 below).
    bL = bE * float(LIFE_VALUE_DOLLARS)
    valid = [o for o in outcomes if not o.error]
    forks = int(sum(int(o.forks) for o in outcomes))
    if not valid:
        return Evaluation(candidate=candidate, outcomes=tuple(outcomes), V=0.0, logit=float("-inf"), lives_worst=0,
                          lives_lost_worst=int(lives_now or 0), dead_branches=(), his_lives_ev=0.0,
                          econ_ours_ev=0.0, econ_his_ev=0.0, forks=forks, cached=cached, unknown=True)
    plaus = [o for o in valid if o.branch.plausible] or valid
    table = [o for o in valid if o.branch.key != "rush" and float(o.branch.weight) > 0]
    if not table:
        table = [o for o in valid if o.branch.key != "rush"] or valid
    l_worst = min(int(o.ours.lives) for o in plaus)
    ref = int(lives_now) if lives_now is not None else max(int(o.ours.lives) for o in valid)
    dead = tuple(o.branch.key for o in valid if o.ours.dead)
    die = any(o.ours.dead for o in plaus)

    def ev(fn: Any) -> float:
        return _ev((float(o.branch.weight), float(fn(o))) for o in table)

    # the lives term: EV over EVERY branch with weight > 0, the rush branch included (its weight = the pro rush
    # probability of the round); the survival bound and lives_worst stay over the plausible branches
    lw = [o for o in valid if float(o.branch.weight) > 0] or table
    ours_l = _ev((float(o.branch.weight), float(o.ours.lives)) for o in lw)
    his_l = _ev((float(o.branch.weight), float(o.his.lives)) for o in lw)
    e_ours = ev(lambda o: economy(o.ours, round_h, gd)) - float(sold_value or 0.0)
    e_his = ev(lambda o: economy(o.his, round_h, gd))
    p_gap = ev(lambda o: o.ours.powers_left) - ev(lambda o: o.his.powers_left)
    if d_now is None:
        d_gap = ev(lambda o: o.ours.def_steps) - ev(lambda o: o.his.def_steps)
    else:
        d0, d0h = int(d_now[0]), int(d_now[1])
        d_gap = (ev(lambda o: max(0, int(o.ours.def_steps) - d0))
                 - ev(lambda o: max(0, int(o.his.def_steps) - d0h)))
    logit = bL * (ours_l - his_l) +bE * (e_ours - e_his) + bP * p_gap - bD * d_gap
    return Evaluation(candidate=candidate, outcomes=tuple(outcomes), V=0.0 if die else _sigmoid(logit), logit=logit,
                      lives_worst=l_worst, lives_lost_worst=max(0, ref - l_worst), dead_branches=dead,
                      his_lives_ev=his_l, econ_ours_ev=e_ours, econ_his_ev=e_his, forks=forks, cached=cached)


def _tie_key(e: Evaluation) -> tuple[float, int, int, str]:
    c = e.candidate
    # a sale-funded candidate's outlay is at least 0: a sale is never a cheaper outlay than buying nothing
    return (max(0.0, float(c.net_cost)), len(c.actions), 0 if (c.kind == "hold" or c.label == "hold") else 1, str(c.label))


def rank(evals: Iterable[Evaluation]) -> list[Evaluation]:
    """Best first: V descending; candidates within :data:`TIE_EPS` of a group's best V are one tie group, ordered by
    the lower net cash outlay (floored at 0), the fewer actions, hold first (then the label, for a stable order)."""
    rows = sorted(evals, key=lambda e: (-float(e.V),) + _tie_key(e))
    out: list[Evaluation] = []
    i = 0
    while i < len(rows):
        top = float(rows[i].V)
        j = i
        while j < len(rows) and top - float(rows[j].V) <= TIE_EPS:
            j += 1
        out.extend(sorted(rows[i:j], key=_tie_key))
        i = j
    return out
