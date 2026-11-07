"""His affordable rushes (SPEC §2.2 ``sends.py``): the pro rush templates of the round (``send_model.json``,
:mod:`.fit`) priced by the kill lattice at his cash upper bound, income and Bloon Boost. P1 enumerates these; W5's
attack generator prices the same templates for our side."""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping

from bloonsim.analysis._core import SendOrder
from bloonsim.decision.rushes import PowerAvail, RushPlan, lattice_for_state, upcoming_threat_plans
from bloonsim.opponent.types import SEND_MODEL_PATH

SEND_SCHEMA = "send_model/1"


@dataclass(frozen=True)
class RushTemplate:
    family: str
    sends: tuple[SendOrder, ...]
    boost: str
    cost: float
    share: float


@lru_cache(maxsize=4)
def _load(path: str) -> dict:
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    if d.get("schema") != SEND_SCHEMA:
        raise ValueError(f"{path}: not a {SEND_SCHEMA} file")
    return d


def load_send_model(path: str | Path | None = None) -> dict:
    return _load(str(Path(path) if path is not None else SEND_MODEL_PATH))


def templates(round: int, send_model: Mapping[str, Any] | None = None) -> tuple[RushTemplate, ...]:
    """The pro rush templates of ``round`` (``send_model["templates"][round]``), most frequent first."""
    sm = send_model if send_model is not None else load_send_model()
    out = []
    for t in (sm.get("templates") or {}).get(str(int(round)), ()):
        sends: list[SendOrder] = []
        for bs, n, camo, regrow in t["sends"]:
            sends += [SendOrder(str(bs), camo=bool(camo), regrow=bool(regrow))] * int(n)
        out.append(RushTemplate(family=str(t["family"]), sends=tuple(sends), boost=str(t.get("boost", "none")),
                                cost=float(t.get("cost_p50", 0.0)), share=float(t.get("share", 0.0))))
    return tuple(out)


def _base_sets(plan: RushPlan) -> set[str]:
    return {str(k).split("+")[0] for k, _n in plan.composition}


def _plan_family(plan: RushPlan, gd: Any) -> str | None:
    from bloonsim.trace.dataset_tables import family_of

    by: dict[str, float] = {}
    for so in plan.sends:
        try:
            sd = gd.send(so.bloonset)
        except KeyError:
            continue
        f = family_of(str(sd.bloon))
        by[f] = by.get(f, 0.0) + float(sd.cost)
    return max(sorted(by), key=lambda f: by[f]) if by else None


def affordable_rushes(obs: Any, state: Any, gd: Any, *, him: int, cash_hi: float, income: float, boost_ready: bool,
                      horizon_s: float = 6.0, max_plans: int = 6,
                      send_model: Mapping[str, Any] | None = None) -> list[RushPlan]:
    """The templates of ``obs.round`` and ``obs.round + 1`` priced by ``lattice_for_state(state, him, gd,
    cash=cash_hi, income=income, spacing_options="human", boost_variants=True)``: its plans whose bloonsets are a
    template's (or whose dominant family is a template family), plus ``minimal_plans()`` and the next round's
    MOAB-class ``upcoming_threat_plans``; without ``boost_ready`` no boosted plan; RBE descending, at most
    ``max_plans``. ``cash_hi``: his belief cash upper bound plus the payouts within ``horizon_s`` (the caller's)."""
    rnd = int(getattr(obs, "round", 0) or state.sides[int(him)].round.round)
    tm = templates(rnd, send_model) + templates(rnd + 1, send_model)
    sets = {so.bloonset for t in tm for so in t.sends}
    fams = {t.family for t in tm}
    powers = None if boost_ready else PowerAvail(None)
    lat = lattice_for_state(state, int(him), gd, cash=float(cash_hi), income=float(income), powers=powers,
                            spacing_options="human", boost_variants=True, horizon_s=float(horizon_s))
    rows: list[RushPlan] = []
    for p in lat.plans():
        if (sets and _base_sets(p) <= sets) or (fams and _plan_family(p, gd) in fams):
            rows.append(p)
    rows += list(lat.minimal_plans())
    rows += upcoming_threat_plans(state, int(him), gd, cash=float(cash_hi), income=float(income), powers=powers,
                                  horizon_s=float(horizon_s), boost_variants=True)
    seen: dict[str, RushPlan] = {}
    for p in rows:
        if not boost_ready and p.boost != "none":
            continue
        if float(p.cost) > float(cash_hi) + 1e-6 + float(income) * max(1.0, float(horizon_s) / 6.0):
            continue
        seen.setdefault(p.key, p)
    out = sorted(seen.values(), key=lambda p: (-int(p.rbe), float(p.cost), p.key))
    return out[:max(0, int(max_plans))]


#: the rounds the pros rush at (the owner, 2026-11-07: "you cant win if you dont rush"): the round's pro templates
#: become explicit attack candidates there (``template_rushes``)
PRO_RUSH_ROUNDS = (8, 13, 18, 20, 23)


def template_rushes(obs: Any, state: Any, gd: Any, *, him: int, cash_hi: float, income: float, boost_ready: bool,
                    round: int, max_templates: int = 3,  # noqa: A002
                    send_model: Mapping[str, Any] | None = None) -> list[RushPlan]:
    """The round's ``max_templates`` most frequent pro templates (``templates(round)``) as rushes sized to
    ``cash_hi``: per template, the highest-RBE plan of :func:`affordable_rushes` (all its plans) whose bloonsets are
    the template's; one plan per template, the first template first."""
    tm = templates(int(round), send_model)[: max(0, int(max_templates))]
    if not tm:
        return []
    plans = affordable_rushes(obs, state, gd, him=him, cash_hi=cash_hi, income=income, boost_ready=boost_ready,
                              max_plans=1 << 10, send_model=send_model)
    # 2026-11-07 (g9 park r13: nothing ever matched): the templates name the pros' sets (PinkGroup1, WhiteGroup1,
    # RainbowGroup1) while the lattice prices its own spacing variants (PinkSpaced1, WhiteSpaced1): a template matches
    # a plan by the bloon types, never by the set name
    def bloons(names: Any) -> set[str]:
        out_: set[str] = set()
        for n in names:
            try:
                out_.add(str(gd.send(str(n)).bloon))
            except KeyError:
                out_.add(str(n))
        return out_

    out: list[RushPlan] = []
    seen: set[str] = set()
    for t in tm:
        sets = bloons({so.bloonset for so in t.sends})
        fit = [p for p in plans if bloons(_base_sets(p)) <= sets and p.key not in seen]
        if fit:
            best = max(fit, key=lambda p: (int(p.rbe), -float(p.cost), p.key))
            seen.add(best.key)
            out.append(best)
    return out


# ------------------------------------------------------------------------------------------------------------------
# the plausible worst case (P1's rush set)
# ------------------------------------------------------------------------------------------------------------------

#: a family a human sends from his position with at least this probability this round enters P1's worst case
P_PLAUSIBLE = 0.05
#: a MOAB-class family enters at this probability (it decides games; proof_fixes2 B: never unconditionally)
P_PLAUSIBLE_MOAB = 0.02
#: the pro p90 cash / income multiple at a rush's first send (pro_priors.json rush_size.cash_over_income p90 9.75,
#: the bounds fit's ``--quantile p90``): a plausible rush costs at most this many of his payouts
RUSH_INCOME_P90 = 9.75
#: a send-model cell below this many player-rounds reads its band's pooled cell
CELL_MIN_ROUNDS = 20


def _lives_bucket(lives: float | None, buckets: Any) -> str:
    if lives is None:
        return "?"
    for b in buckets or ("0-50", "51-100", "101-150"):
        lo, hi = (int(x) for x in str(b).split("-"))
        if float(lives) <= hi:
            return str(b)
    return str(list(buckets)[-1])


def send_cell(round: int, income: float | None, cash: float | None, lives: float | None,  # noqa: A002
              send_model: Mapping[str, Any] | None = None) -> tuple[str, dict]:
    """(key, cell) of ``send_model.json`` at (his round band, his income band, his cash band, OUR lives band); a cell
    under :data:`CELL_MIN_ROUNDS` player-rounds reads its band's ``"<band>|*|*|*"`` cell."""
    from bloonsim.opponent.types import band_key, band_of
    from bloonsim.trace import dataset_tables as DT

    sm = send_model if send_model is not None else load_send_model()
    cells = sm.get("cells") or {}
    b = band_key(band_of(int(round)))
    key = f"{b}|{DT.income_bucket(income)}|{DT.cash_bucket(cash)}|{_lives_bucket(lives, sm.get('lives_buckets'))}"
    c = cells.get(key)
    if c is None or int(c.get("player_rounds") or 0) < CELL_MIN_ROUNDS or c.get("p_rush") is None:
        key = f"{b}|*|*|*"
        c = cells.get(key) or {}
    return key, c


def family_probs(round: int, income: float | None, cash: float | None, lives: float | None,  # noqa: A002
                 send_model: Mapping[str, Any] | None = None) -> dict[str, float]:
    """P(he rushes with family f this round) = the cell's ``p_rush`` x its family share (:func:`send_cell`)."""
    _k, c = send_cell(round, income, cash, lives, send_model)
    p = float(c.get("p_rush") or 0.0)
    return {str(f): p * float(s) for f, s in (c.get("families") or {}).items()}


def plausible_rushes(obs: Any, state: Any, gd: Any, *, him: int, cash: float, cash_hi: float, income: float,
                     boost_ready: bool, our_lives: float | None, horizon_s: float = 6.0, max_plans: int = 6,
                     send_model: Mapping[str, Any] | None = None) -> tuple[list[RushPlan], dict[str, Any]]:
    """P1's rush set (PLAN §2 P1, the plausible worst case): the :func:`affordable_rushes` a human would send from
    his position: the family has probability >= :data:`P_PLAUSIBLE` at his (round, income, cash) and our lives
    (:func:`family_probs`) and the plan costs at most ``min(cash_hi, RUSH_INCOME_P90 x income)``; a MOAB-class plan
    enters at probability >= :data:`P_PLAUSIBLE_MOAB` when he can afford it outright (cost <= ``cash_hi``). RBE
    descending (the first is the worst case), at most ``max_plans``; with (cell key, family probabilities, cap,
    dropped counts)."""
    from bloonsim.economy.ledger import moab_class

    rnd = int(getattr(obs, "round", 0) or state.sides[int(him)].round.round)
    rows = affordable_rushes(obs, state, gd, him=him, cash_hi=cash_hi, income=income, boost_ready=boost_ready,
                             horizon_s=horizon_s, max_plans=10 ** 6, send_model=send_model)
    key, _c = send_cell(rnd, income, cash, our_lives, send_model)
    probs = family_probs(rnd, income, cash, our_lives, send_model)
    cap = min(float(cash_hi), RUSH_INCOME_P90 * max(0.0, float(income)))
    out: list[RushPlan] = []
    drop = {"family": 0, "cap": 0}
    for p in rows:
        moab = bool(moab_class(p.composition))
        # proof_fixes2 B: a MOAB-class plan enters with its send-model probability only (>= P_PLAUSIBLE_MOAB, he
        # affords it outright), never unconditionally
        if probs.get(str(_plan_family(p, gd)), 0.0) < (P_PLAUSIBLE_MOAB if moab else P_PLAUSIBLE):
            drop["family"] += 1
            continue
        if float(p.cost) > (float(cash_hi) if moab else cap) + 1e-6:
            drop["cap"] += 1
            continue
        out.append(p)
    info = {"cell": key, "probs": {f: round(v, 4) for f, v in sorted(probs.items())}, "cap": round(cap, 1),
            "affordable": len(rows), "dropped": drop}
    return out[:max(0, int(max_plans))], info


def rush_distribution(obs: Any, state: Any, gd: Any, *, him: int, cash: float, cash_hi: float, income: float,
                      boost_ready: bool, our_lives: float | None, horizon_s: float = 6.0, max_rushes: int = 3,
                      send_model: Mapping[str, Any] | None = None) -> tuple[list[tuple[RushPlan, float]],
                                                                          dict[str, Any]]:
    """P1's rush distribution (proof_fixes2 B): per family of :func:`plausible_rushes` its worst plan (the highest
    RBE) with the family's probability p_i (:func:`family_probs`), the most probable :data:`max_rushes` families;
    ``info`` adds ``p_none`` (no rush: 1 - the plausible families' mass) and ``p_drop`` (the plausible families
    beyond ``max_rushes``: the caller charges them the worst death probability it read)."""
    plans, info = plausible_rushes(obs, state, gd, him=him, cash=cash, cash_hi=cash_hi, income=income,
                                   boost_ready=boost_ready, our_lives=our_lives, horizon_s=horizon_s,
                                   max_plans=10 ** 6, send_model=send_model)
    probs = info["probs"]
    worst: dict[str, RushPlan] = {}
    for p in plans:  # RBE descending: the first plan of a family is its worst
        worst.setdefault(str(_plan_family(p, gd)), p)
    rows = sorted(((p, float(probs.get(f, 0.0))) for f, p in worst.items()), key=lambda x: (-x[1], -int(x[0].rbe)))
    keep = rows[:max(0, int(max_rushes))]
    p_drop = sum(p for _pl, p in rows[len(keep):])
    p_none = max(0.0, 1.0 - sum(p for _pl, p in rows))
    info = {**info, "p_none": round(p_none, 4), "p_drop": round(p_drop, 4),
            "rushes": [[pl.key, str(_plan_family(pl, gd)), round(p, 4)] for pl, p in keep]}
    return keep, info
