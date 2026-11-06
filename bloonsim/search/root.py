"""The root (docs/SPEC.md §2.5, PLAN §3E): one decision = generate, evaluate, then

1. drop every candidate that fails P1 (or was not read: ``budget`` / ``wall`` / ``unread``); when none passes,
   regenerate with ``lethal=True`` (sells of every farm tier, deeper chains, compounds; the deadline = the hold's
   earliest P1 leak tick minus ``enact_ticks``) and choose the fewest calibrated expected lives lost
   (``how="lethal"``);
2. an attack candidate with ``p3_ok`` (a kill under every belief branch, the p_inf worst case included) is sent now,
   the cheapest such, with its boost schedule (``how="p3"``);
3. otherwise the best ``score`` among the P1-passing candidates; attack candidates enter only when they score at
   least the hold; candidates within :data:`V_BAND` of the best are mixed by regret matching (``how="p2:mixed"``);
4. four invariants, each refusal logged: ``inv.farm`` (a non-farm placement while below the pro farm curve, unless
   every P1-passing candidate places one), ``inv.moab_cash`` (a MOAB-class send above free cash), ``inv.churn``
   (sell type X and place X within 12 px within ``churn_ticks``; the sell-rebuy cycles exempt), ``inv.power`` (a
   power while a free targeting change passes P1 with no worse leak).

An unread hold (every fork errored) is retried once, then ``how="hold:unread"`` and no transaction. The plan tokens
of the enactor guard are ``plan/invariants``'s (one registry: the live loop's guard still imports it until W10).
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field, replace
from typing import Any, Sequence

from bloonsim.decision.plan.invariants import clear_tokens, make_token, stamp, token_of, verify  # noqa: F401
from bloonsim.rng import Stream
from bloonsim.search.calibration import Calibration
from bloonsim.search.candidates import Candidate, Priors, SearchContext, generate, hold_candidate, stream
from bloonsim.search.evaluate import NO_VERDICT, Budget, Evaluation, evaluate

V_BAND = 0.02
P3_MIN = 0.9
CHURN_PX = 12.0
UNUSABLE = frozenset({"budget", "wall", "unread"})


@dataclass
class RootState:
    regret: dict[str, float] = field(default_factory=dict)
    strategy: dict[str, float] = field(default_factory=dict)
    seq: int = 0
    previous: Any = None
    rng: Stream = field(default_factory=lambda: stream(1, "search.mix"))
    sales: list = field(default_factory=list)        # (tick, type, x, y) of our sales (inv.churn)
    last_mix: dict = field(default_factory=dict)

    @classmethod
    def new(cls, seed: int) -> "RootState":
        return cls(rng=stream(int(seed), "search.mix"))


@dataclass(frozen=True)
class Refusal:
    rule: str
    candidate_id: str
    line: str


@dataclass(frozen=True)
class Decision:
    tick: int
    round: int
    chosen: Evaluation | None
    evaluations: tuple[Evaluation, ...]
    refusals: tuple[Refusal, ...]
    how: str
    lethal: bool
    horizon: int
    forks: int
    wall_s: float
    token: str
    transaction: Any
    belief_row: dict
    lines: tuple[str, ...]
    record: dict


# ------------------------------------------------------------------------------------------------------------------
# invariants
# ------------------------------------------------------------------------------------------------------------------

def _name(a: Any) -> str:
    return type(a).__name__


def _usable(e: Evaluation) -> bool:
    return e.candidate.kind == "hold" or not (UNUSABLE & set(e.flags))


def below_farm_curve(ctx: SearchContext) -> tuple[bool, str]:
    """Our farms / tier sum below ``farm_curve.json`` p50 of the round (farms floored at 1)."""
    from bloonsim.decision.plan.invariants import farm_curve_p50
    from bloonsim.decision.reactions import ECO_TOWERS

    f50, t50 = farm_curve_p50(int(ctx.round))
    towers = [t for t in ctx.state.sides[int(ctx.me)].towers.values()
              if getattr(t, "kind", "tower") == "tower" and t.type_name in ECO_TOWERS]
    farms = len(towers)
    tiers = sum(len(tuple(getattr(t, "upgrade_seq", ()) or ())) for t in towers)
    want = max(1.0, float(f50))
    below = farms < want - 1e-9 or tiers < float(t50) - 1e-9
    return below, f"farms {farms} / p50 {want:g}, tiers {tiers} / p50 {float(t50):g}"


def _churn(c: Candidate, ctx: SearchContext, st: RootState) -> str | None:
    if c.choice.startswith(("cycle:", "plant.cycle")):
        return None
    from bloonsim.decision.plan.horizon import timing_knobs

    towers = ctx.state.sides[int(ctx.me)].towers
    sold = [(int(ctx.tick), str(towers[i].type_name), float(towers[i].x), float(towers[i].y))
            for i in c.sold_ids if i in towers]
    window = int(timing_knobs()["churn_ticks"])
    sold += [s for s in st.sales if int(ctx.tick) - int(s[0]) <= window]
    for _o, a in c.actions:
        if _name(a) != "PlaceTower":
            continue
        for _t, typ, x, y in sold:
            if str(a.tower) == typ and math.hypot(float(a.x) - x, float(a.y) - y) <= CHURN_PX:
                return f"sells {typ} at ({x:.0f}, {y:.0f}) and places it at ({float(a.x):.0f}, {float(a.y):.0f})"
    return None


def invariants(evals: Sequence[Evaluation], ctx: SearchContext, st: RootState, *, passing: Sequence[Evaluation],
               lethal: bool = False) -> tuple[list[Evaluation], list[Refusal]]:
    """The evaluations no invariant refuses, and the refusals (module docstring); ``passing`` = the P1-passing set
    (``inv.farm``'s exemption and ``inv.power``'s targeting alternatives)."""
    from bloonsim.decision.plan.invariants import is_moab_send

    below, why = below_farm_curve(ctx)
    no_new_ok = any(not e.candidate.new_types for e in passing)
    tgts = [e for e in passing if e.candidate.choice.startswith("target:")]
    kept, refs = [], []
    for e in evals:
        c = e.candidate
        r: tuple[str, str] | None = None
        if c.kind != "hold":
            if not lethal and c.new_types and below and no_new_ok:
                r = ("inv.farm", f"places {'+'.join(c.new_types)} below the farm curve ({why})")
            elif is_moab_send(c, ctx.gd) and float(c.cost) > float(ctx.free) + 1e-6:
                r = ("inv.moab_cash", f"MOAB-class send ${float(c.cost):,.0f} above free ${float(ctx.free):,.0f}")
            elif (ch := _churn(c, ctx, st)) is not None:
                r = ("inv.churn", ch)
            elif c.power and c.choice.startswith("power:") and any(
                    t.verdict.leak_p90 <= e.verdict.leak_p90 + 1e-9 for t in tgts):
                r = ("inv.power", f"{c.power} while a free targeting change passes P1 with no worse leak")
        if r is None:
            kept.append(e)
        else:
            refs.append(Refusal(r[0], c.id, f"search: {r[0]} refused {c.id} {r[1]}"))
    return kept, refs


# ------------------------------------------------------------------------------------------------------------------
# regret matching
# ------------------------------------------------------------------------------------------------------------------

def regret_mix(evals: list[Evaluation], st: RootState) -> Evaluation:
    """Among ``evals`` within :data:`V_BAND` of the best score, regret matching over ``st.strategy`` keyed by
    ``candidate.choice``: P(k) proportional to the positive regret (uniform when none is positive), one seeded draw;
    then ``regret[k] += score_k - score_chosen`` for every k in the band."""
    best = max(float(e.score) for e in evals)
    band = sorted((e for e in evals if best - float(e.score) <= V_BAND + 1e-12),
                  key=lambda e: (-float(e.score), e.candidate.id))
    keys = [e.candidate.choice for e in band]
    pos = [max(0.0, float(st.regret.get(k, 0.0))) for k in keys]
    tot = sum(pos)
    probs = [p / tot for p in pos] if tot > 0 else [1.0 / len(band)] * len(band)
    u = st.rng.random()
    acc, pick = 0.0, len(band) - 1
    for i, p in enumerate(probs):
        acc += p
        if u < acc:
            pick = i
            break
    chosen = band[pick]
    for e, k, p in zip(band, keys, probs):
        st.regret[k] = float(st.regret.get(k, 0.0)) + float(e.score) - float(chosen.score)
        st.strategy[k] = p
    st.last_mix = {"band": [e.candidate.id for e in band], "p": {e.candidate.id: round(p, 4) for e, p in
                                                                  zip(band, probs)}}
    return chosen


# ------------------------------------------------------------------------------------------------------------------
# transaction
# ------------------------------------------------------------------------------------------------------------------

def _transaction(c: Candidate, d: Decision, ctx: SearchContext, token: str) -> Any:
    """The chosen candidate's steps (``live.transaction.build`` when W8's module exists, else a ``TxStub``); the step
    actions stamped with the decision's token."""
    stamp([a for _o, a in c.actions], token)
    try:
        from bloonsim.live.transaction import build  # type: ignore[import-not-found]

        return build(c, d, ctx.obs, {})
    except ImportError:
        from bloonsim.search._stubs import TxStub

        return TxStub(id=f"t{int(ctx.tick)}d{int(d.record.get('seq', 0))}", token=token, decision_tick=int(ctx.tick),
                      steps=tuple(c.actions), source=c.id)


# ------------------------------------------------------------------------------------------------------------------
# the decision
# ------------------------------------------------------------------------------------------------------------------

def _leak_deadline(hold: Evaluation | None, ctx: SearchContext) -> int | None:
    if hold is None:
        return None
    ticks = [int(o.leak_tick) for o in hold.outcomes if o.branch.kind == "p1" and o.leak_tick is not None]
    return (min(ticks) - int(ctx.enact_ticks)) if ticks else None


def decide(ctx: SearchContext, belief: Any, pool: Any, *, state: RootState, types: Any, calib: Calibration,
           priors: Priors | None, budget: Budget = Budget(), candidates: Sequence[Candidate] | None = None,
           lethal_candidates: Sequence[Candidate] | None = None, p1: Any = "auto",
           horizon_tick: int | None = None) -> Decision:
    """One decision (module docstring). ``candidates`` / ``lethal_candidates`` replace the generator (the proof
    tools evaluate a recorded plan as the only attack candidate; tests); ``p1`` / ``horizon_tick`` pass to
    :func:`evaluate`."""
    w0 = time.perf_counter()
    pri = priors if priors is not None else Priors.empty()
    ekw = dict(types=types, calib=calib, priors=pri, p1=p1, horizon_tick=horizon_tick)
    st = state
    st.seq += 1
    cands = list(candidates) if candidates is not None else generate(ctx, belief, pri)
    if not any(c.kind == "hold" for c in cands):
        cands.insert(0, hold_candidate())
    evals = evaluate(cands, ctx, belief, pool, budget, **ekw)
    hold = next((e for e in evals if e.candidate.kind == "hold"), None)
    if hold is None or "unread" in hold.flags or "wall" in hold.flags:
        for k in [k for k in ctx.cache if isinstance(k, tuple) and k[:1] == ("eval",)]:
            ctx.cache.pop(k, None)
        again = evaluate([hold_candidate()], ctx, belief, pool, budget, **ekw)
        hold2 = again[0] if again else None
        if hold2 is None or {"unread", "wall"} & set(hold2.flags):
            d = _finish(ctx, belief, st, w0, hold2, tuple(evals), (), "hold:unread", False, None)
            return d
        evals = [hold2 if e.candidate.kind == "hold" else e for e in evals]
        hold = hold2
    passing = [e for e in evals if e.p1_ok and _usable(e)]
    refusals: list[Refusal] = []
    lethal = False
    how = "p2"
    chosen: Evaluation | None = None
    all_evals = list(evals)
    if not passing:
        lethal = True
        dl = _leak_deadline(hold, ctx)
        lc = list(lethal_candidates) if lethal_candidates is not None else generate(ctx, belief, pri, lethal=True,
                                                                                     deadline_tick=dl)
        seen = {e.candidate.id for e in evals}
        ev2 = evaluate([c for c in lc if c.id not in seen or c.kind == "hold"], ctx, belief, pool, budget, **ekw)
        all_evals += [e for e in ev2 if e.candidate.id not in seen]
        pool_ = [e for e in all_evals if _usable(e) and e.verdict is not NO_VERDICT]
        kept, refusals = invariants(pool_, ctx, st, passing=[e for e in pool_ if e.p1_ok], lethal=True)
        if kept:
            chosen = min(kept, key=lambda e: (float(e.verdict.leak_p50), float(e.verdict.leak_p90), -float(e.score),
                                              e.candidate.id))
        else:
            chosen = hold
        how = "lethal"
    else:
        kept, refusals = invariants(passing, ctx, st, passing=passing)
        p3 = [e for e in kept if e.candidate.kind == "attack" and e.p3_ok]
        if p3:
            chosen = min(p3, key=lambda e: (float(e.candidate.cost), e.candidate.id))
            how = "p3"
        else:
            h_score = float(hold.score) if hold is not None and hold.p1_ok else -1.0
            ranked = [e for e in kept if e.candidate.kind != "attack" or float(e.score) >= h_score - 1e-12]
            if not ranked:
                chosen, how = hold, "p2"
            else:
                best = max(ranked, key=lambda e: (float(e.score), float(e.components.lead), -float(e.candidate.cost)))
                band = [e for e in ranked if float(best.score) - float(e.score) <= V_BAND + 1e-12]
                if len(band) > 1:
                    chosen, how = regret_mix(band, st), "p2:mixed"
                else:
                    chosen, how = best, "p2"
                    st.last_mix = {}
    d = _finish(ctx, belief, st, w0, chosen, tuple(all_evals), tuple(refusals), how, lethal, chosen)
    if chosen is not None:
        towers = ctx.state.sides[int(ctx.me)].towers
        for i in chosen.candidate.sold_ids:
            t = towers.get(i)
            if t is not None:
                st.sales.append((int(ctx.tick), str(t.type_name), float(t.x), float(t.y)))
    st.previous = d
    return d


def _finish(ctx: SearchContext, belief: Any, st: RootState, w0: float, chosen: Evaluation | None,
            evals: tuple[Evaluation, ...], refusals: tuple[Refusal, ...], how: str, lethal: bool,
            tx_of: Evaluation | None) -> Decision:
    from bloonsim.search import record as R

    c = tx_of.candidate if tx_of is not None and tx_of.candidate.kind != "hold" else None
    token = make_token(st.seq, c.id if c is not None else "hold", [a for _o, a in (c.actions if c else ())])
    try:
        brow = belief.row(int(ctx.tick))
    except Exception:  # noqa: BLE001
        brow = {}
    d = Decision(tick=int(ctx.tick), round=int(ctx.round), chosen=chosen, evaluations=evals, refusals=refusals,
                 how=how, lethal=lethal, horizon=int(ctx.cache.get("horizon", 0) or 0),
                 forks=int(sum(int(e.forks) for e in evals if not e.cached)), wall_s=time.perf_counter() - w0,
                 token=token, transaction=None, belief_row=brow, lines=(), record={"seq": st.seq})
    if c is not None:
        d = replace(d, transaction=_transaction(c, d, ctx, token))
    row = R.record(d, ctx, belief, mix=st.last_mix if how == "p2:mixed" else {}, seq=st.seq)
    d = replace(d, record=row)
    return replace(d, lines=R.lines(d))


__all__ = ["Decision", "P3_MIN", "Refusal", "RootState", "V_BAND", "below_farm_curve", "clear_tokens", "decide",
           "invariants", "make_token", "regret_mix", "stamp", "token_of", "verify"]
