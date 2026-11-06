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
