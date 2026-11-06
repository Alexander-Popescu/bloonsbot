"""The v2 planner: one decision = candidates -> his branches -> forks on the engine -> V -> invariants -> choice
(docs/decision/OVERHAUL_V2_2026-11-05.md §2; docs/decision/OVERHAUL_V2_SPEC_2026-11-05.md §1-§5; the orchestrator's
INTERFACES §2 "planner.py").

Flow of :func:`decide`: the static horizon H (``plan.horizon``; the forks extend to T_clear themselves); the hold
candidate forked first under its branches (``hold_fails``: a plausible branch dies or the worst loses more than the
tolerance ``scan.max_loss``); the candidates generated and pruned with ``hold_fails`` (``plan.candidates``), plus the
remembered plan (the previous decision's chosen candidate, its later steps shifted by the ticks elapsed, when still
legal: ``prev:<label>``); cached evaluations reused (position signature + label, within ``decision_period_ticks`` x
10); the rest forked as one batch (``plan.forks.fork_all``); valued (``plan.value.evaluate`` / ``rank``); filtered
by the invariants (``plan.invariants``); the best kept candidate chosen (every candidate at V 0: the latest worst-case
death, "lethal_fewest"); its first step (offset <= ``enact_ticks``) stamped with the decision's plan token.
"""

from __future__ import annotations

import importlib
import time
from dataclasses import replace
from typing import Any, Sequence

from bloonsim.decision.plan.types import (Branch, BranchOutcome, Candidate, Decision, Evaluation, PlanContext,
                                          SideRead)

_SIBLINGS = ("candidates", "opponent_branches", "horizon", "value", "invariants", "forks")


def _mods() -> dict[str, Any]:
    """The sibling modules (an ImportError names the missing one: no stub)."""
    out = {}
    for name in _SIBLINGS:
        full = f"bloonsim.decision.plan.{name}"
        try:
            out[name] = importlib.import_module(full)
        except ImportError as e:
            raise ImportError(f"plan.planner needs {full}: {e}") from e
    return out


HOLD = Candidate(label="hold", kind="hold", actions=(), cost=0.0, origin="hold")


def _lives_now(ctx: PlanContext) -> int:
    me = getattr(getattr(ctx, "obs", None), "me", None)
    if me is not None and getattr(me, "lives", None) is not None:
        return int(me.lives)
    return int(ctx.state.players[int(ctx.me)].lives)


def _plausible_dead(e: Evaluation) -> list[Any]:
    return [o for o in e.outcomes if not o.error and o.branch.plausible and o.ours.dead]


def hold_fails(e: Evaluation, tol: int) -> bool:
    """The hold branch fails: a plausible branch dies or the worst plausible branch loses more than ``tol`` lives."""
    return bool(_plausible_dead(e)) or int(e.lives_lost_worst) > int(tol)


def hold_from_scan(ctx: PlanContext, lives_now: int) -> Evaluation | None:
    """The hold's reading when every hold fork errored (live arena_20261106T040549Z t1743: the errored hold read
    V 0 / worst 0 as a death and the planner enacted nothing while the field leaked): the field survival scan's
    forecast of the same board (``PlanContext.scan_forecast``) as the real-field ``none`` branch, flagged
    ``unknown`` (never ranked, never a death bound beyond what the scan itself forecasts). None without a forecast."""
    sf = getattr(ctx, "scan_forecast", None)
    if not sf:
        return None
    lost, _lives, dead = int(sf[0]), int(sf[1]), bool(sf[2])
    left = max(0, int(lives_now) - max(0, lost))
    ours = SideRead(lives=0 if dead else left, cash=0.0, income=0.0, dead=dead)
    his = SideRead(lives=0, cash=0.0, income=0.0)
    o = BranchOutcome(branch=Branch("none", 1.0, note="scan forecast"), ours=ours, his=his, end_tick=int(ctx.tick),
                      ticks=0, forks=0)
    return Evaluation(candidate=HOLD, outcomes=(o,), V=0.0, logit=float("-inf"), lives_worst=int(ours.lives),
                      lives_lost_worst=max(0, int(lives_now) - int(ours.lives)), dead_branches=("none",) if dead else (),
                      his_lives_ev=0.0, econ_ours_ev=0.0, econ_his_ev=0.0, forks=0, unknown=True)


def _worst_death(e: Evaluation) -> int:
    """The earliest death tick over the plausible branches that die (their end tick when unknown)."""
    ds = [int(o.ours.death_tick if o.ours.death_tick is not None else o.end_tick) for o in _plausible_dead(e)]
    return min(ds) if ds else 10 ** 9


# ---- the remembered plan ------------------------------------------------------------------------------------------

def _towers(ctx: PlanContext) -> dict[int, Any]:
    sd = ctx.state.sides[int(ctx.me)]
    return {int(t.id): t for t in sd.towers.values() if getattr(t, "kind", "tower") == "tower"}


def _price(a: Any, ctx: PlanContext, towers: dict[int, Any]) -> float:
    """List price of a purchase (PlaceTower / UpgradeTower from the game data; sends / powers / free actions 0:
    the remembered plan's cash check covers the tower purchases)."""
    gd = ctx.gd
    pm = float(getattr(gd.rules, "price_modifier", 1.0) or 1.0)
    n = type(a).__name__
    try:
        if n == "PlaceTower":
            return float(gd.towers[a.tower].base_cost) * pm
        if n == "UpgradeTower":
            from bloonsim.data.upgrades import tiers_of

            t = towers[int(a.tower_id)]
            k = tiers_of(tuple(t.upgrade_seq))[int(a.path)]
            return float(gd.towers[t.type_name].upgrade_prices[int(a.path)][k]) * pm
    except (KeyError, IndexError, AttributeError):
        return float("inf")
    return 0.0


def enact_now(c: Candidate, ctx: PlanContext) -> tuple[Any, ...]:
    """The actions of ``c`` enacted this decision (``Decision.first_step``): offset <= ``enact_ticks``, except a
    ``wait:`` candidate, which enacts nothing now (its purchase is bought after a payout the cash does not hold yet:
    the decision after the payout re-plans it as the plain, affordable candidate; decisions_b3_base t12192 emitted
    ``wait:farm:place`` $1,100 on $1,070)."""
    if c.label.startswith("wait:"):
        return ()
    return tuple(a for o, a in c.actions if int(o) <= int(ctx.enact_ticks))


def remembered(ctx: PlanContext) -> Candidate | None:
    """The previous decision's chosen candidate's remaining steps (offset > its enacted first step), shifted by the
    ticks elapsed, as ``prev:<label>``; None when nothing remains or a step is no longer legal (a tower it names is
    gone, or the tower purchases cost more than our cash plus its sales)."""
    prev = ctx.previous
    ch = getattr(prev, "chosen", None) if prev is not None else None
    if ch is None:
        return None
    c = ch.candidate
    if c.kind == "hold":
        return None
    elapsed = max(0, int(ctx.tick) - int(prev.tick))
    wait = c.label.startswith("wait:")  # nothing of a wait was enacted (enact_now): every step remains
    rest = [(max(0, int(o) - elapsed), a) for o, a in c.actions if wait or int(o) > int(ctx.enact_ticks)]
    if not rest:
        return None
    towers = _towers(ctx)
    for _, a in rest:
        tid = getattr(a, "tower_id", None)
        if tid is not None and int(tid) not in towers:
            return None
    cost = sum(_price(a, ctx, towers) for _, a in rest)
    if cost == float("inf"):
        return None
    sold = {int(a.tower_id) for _, a in rest if type(a).__name__ == "SellTower"}
    sales = 0.0
    if sold:
        from bloonsim.decision.reactions import sell_values

        types = {towers[i].type_name for i in sold}
        sales = sum(v for tid, v in sell_values(ctx.state, ctx.gd, int(ctx.me), types) if int(tid) in sold)
    if cost > float(ctx.cash) + sales + 1e-6:
        return None
    base = c.label[5:] if c.label.startswith("prev:") else c.label
    return replace(c, label="prev:" + base, actions=tuple(sorted(rest, key=lambda x: x[0])), cost=float(cost),
                   sales=float(sales), origin="remembered",
                   sold_ids=tuple(i for i in c.sold_ids if i in sold),
                   note=f"remembered from t{int(prev.tick)} ({elapsed} ticks ago)")


# ---- the decision -------------------------------------------------------------------------------------------------

def _money(v: float) -> str:
    return f"{float(v):,.0f}"


def _by_kind(labels: Sequence[str], cands: Sequence[Candidate]) -> str:
    """``"6 targeting, 2 power"``: the dropped candidates counted per kind, in KINDS order."""
    from bloonsim.decision.plan.types import KINDS

    kind = {c.label: c.kind for c in cands}
    n: dict[str, int] = {}
    for lb in labels:
        k = kind.get(lb, "?")
        n[k] = n.get(k, 0) + 1
    order = {k: i for i, k in enumerate(KINDS)}
    return ", ".join(f"{v} {k}" for k, v in sorted(n.items(), key=lambda kv: order.get(kv[0], len(KINDS))))


def decide(ctx: PlanContext) -> Decision:
    """One decision on ``ctx`` (module docstring)."""
    M = _mods()
    C, OB, HZ, VAL, INV, FK = (M[k] for k in _SIBLINGS)
    w0 = time.perf_counter()
    if not isinstance(ctx.cache, dict):
        ctx.cache = {}
    cache: dict = ctx.cache
    tk = HZ.timing_knobs(ctx.behaviour)
    age_max = int(tk["decision_period_ticks"]) * 10
    leak_win = int(tk["churn_ticks"])  # the fidelity flag's window (the pro episode gap, plan_timing.json)
    H = int(HZ.horizon(ctx.state, int(ctx.me), ctx.gd, int(ctx.tick), knobs=ctx.behaviour))
    tol = int(INV.tolerance(ctx))
    lives_now = _lives_now(ctx)
    sig = tuple(C.signature(ctx))
    tick = int(ctx.tick)
    budget = int(ctx.budget_forks)
    br_memo: dict[str, list[Any]] = {}

    def branches_of(c: Candidate) -> list[Any]:
        if c.label not in br_memo:
            br_memo[c.label] = list(OB.branches(ctx, c))
        return br_memo[c.label]

    def cached(c: Candidate) -> tuple[Evaluation, int] | None:
        hit = cache.get(("plan.eval", sig, c.label))
        if hit is None:
            return None
        t0, ev, rh = hit
        if tick - int(t0) > age_max or repr(ev.candidate.actions) != repr(c.actions):
            return None
        return replace(ev, candidate=c, cached=True), int(rh)

    forks = jobs = ticks = hits = 0
    errors: list[str] = []
    dropped: tuple = ()

    # our / his defence steps now (value.evaluate prices the steps a candidate adds, not the board it stands on)
    d_now = (int(VAL.features_at(ctx.state, int(ctx.me), ctx.gd).def_steps),
             int(VAL.features_at(ctx.state, 1 - int(ctx.me), ctx.gd).def_steps))
    rush_notes: list[Any] = []
    rush_skip: list[str] = []

    # 1. hold first (the reference; its failure opens the compounds / pairs)
    hc = cached(HOLD)
    if hc is not None:
        hold_e, round_h = hc
        hits += 1
    else:
        info: dict[str, Any] = {}
        outs = FK.fork_all(ctx, [HOLD], branches_of, H, info=info)
        forks, jobs, ticks = forks + info["forks"], jobs + info["jobs"], ticks + info["ticks"]
        round_h = int(info["round_h"])
        rush_notes.append(info.get("rush_policy"))
        rush_skip += list(info.get("rush_skipped", ()))
        hold_e = VAL.evaluate(HOLD, outs["hold"], round_h, ctx.gd, lives_now=lives_now, d_now=d_now, sold_value=0.0)
        errors += [f"hold|{o.branch.key}: {o.error}" for o in outs["hold"] if o.error]
        if hold_e.unknown:  # every hold fork errored: fork it once more (an error is no reading, never a death)
            info = {}
            outs = FK.fork_all(ctx, [HOLD], branches_of, H, info=info)
            forks, jobs, ticks = forks + info["forks"], jobs + info["jobs"], ticks + info["ticks"]
            round_h = max(round_h, int(info["round_h"]))
            hold_e = VAL.evaluate(HOLD, outs["hold"], round_h, ctx.gd, lives_now=lives_now, d_now=d_now,
                                  sold_value=0.0)
            errors += [f"hold|{o.branch.key}: retry {o.error}" for o in outs["hold"] if o.error]
        if not hold_e.unknown:
            cache[("plan.eval", sig, "hold")] = (tick, hold_e, round_h)
    hold_scan = False
    if hold_e.unknown:  # still no reading: the survival scan's forecast of the same board is the hold's lives
        sub = hold_from_scan(ctx, lives_now)
        if sub is not None:
            hold_e, hold_scan = sub, True
    fails = hold_fails(hold_e, tol)
    dead = bool(_plausible_dead(hold_e))

    # 2. the candidates (hold excluded: forked above) and the remembered plan
    gen = [c for c in C.prune(C.generate(ctx, hold_fails=fails, hold_dead=dead), ctx, hold_fails=fails)
           if c.kind != "hold" and c.label != "hold"]
    n_gen = len(gen) + 1
    prev = remembered(ctx)
    if prev is not None and not any(repr(c.actions) == repr(prev.actions) for c in gen):
        gen.append(prev)
    evals: list[Evaluation] = [] if hold_e.unknown else [hold_e]  # an unread hold is dropped like any errored row
    todo: list[Candidate] = []
    for c in gen:
        hc = cached(c)
        if hc is not None:
            evals.append(hc[0])
            hits += 1
        else:
            todo.append(c)
    # 3. one batch for the rest, within what the hold left of the budget
    if todo:
        sub = replace(ctx, budget_forks=max(0, budget - jobs))  # (the same cache / notes objects)
        info = {}
        outs = FK.fork_all(sub, todo, branches_of, H, info=info)
        forks, jobs, ticks = forks + info["forks"], jobs + info["jobs"], ticks + info["ticks"]
        dropped = tuple(info["dropped"])
        rush_notes.append(info.get("rush_policy"))
        rush_skip += list(info.get("rush_skipped", ()))
        for c in todo:
            rows = outs.get(c.label)
            if not rows:
                continue
            bad = [o for o in rows if o.error]
            if bad:
                errors.append(f"{c.label}|{bad[0].branch.key}: {bad[0].error}")
                continue
            e = VAL.evaluate(c, rows, round_h, ctx.gd, lives_now=lives_now, d_now=d_now,
                             sold_value=float(c.sales))
            evals.append(e)
            cache[("plan.eval", sig, c.label)] = (tick, e, round_h)
    # 4. invariants, rank, choice
    kept, refusals = INV.filter_evaluations(ctx, evals, hold_e)
    ranked = VAL.rank(kept)
    chosen = ranked[0] if ranked else None
    how = "V"
    if ranked and all(float(e.V) <= 0.0 for e in ranked):
        chosen = max(ranked, key=lambda e: (_worst_death(e), -ranked.index(e)))
        how = "lethal_fewest"
    token, first = "", ()
    if chosen is not None:
        first = enact_now(chosen.candidate, ctx)
        token = INV.make_token(int(ctx.decision_seq), chosen.candidate.label, first)
        INV.stamp(first, token)
        INV.clear_tokens(keep=token)
    wall = time.perf_counter() - w0

    # 5. the log lines
    lines = [f"plan: {n_gen + (prev is not None)} candidates, {len(evals)} forked, H t{H} ({H - tick}), "
             f"{forks} forks {wall * 1000:.0f} ms" + (f", {hits} cached" if hits else "")
             + (f", over budget {len(dropped)}: {_by_kind(dropped, gen)}" if dropped else "")]
    rn = next((x for x in rush_notes if x), None)
    if rn or rush_skip:
        lines.append(f"plan: rush branch: our reactions = {rn or 'none'}"
                     + (f"; skipped (no policy of ours) on {len(rush_skip)} forks" if rush_skip else ""))
    for e in VAL.rank(evals)[:12]:
        c = e.candidate
        lines.append(f"plan: cand {c.label} ${_money(c.cost)} V {float(e.V):.4f} worst {e.lives_worst}/"
                     f"{lives_now} his {e.his_lives_ev:.0f} E {_money(e.econ_ours_ev)}/{_money(e.econ_his_ev)}"
                     + (f" dead {'+'.join(e.dead_branches)}" if e.dead_branches else "")
                     + (" (cached)" if e.cached else ""))
    if chosen is not None:
        c = chosen.candidate
        lines.append(f"plan: chose {c.label} ${_money(c.cost)} V {float(chosen.V):.4f} ({how}; hold V "
                     f"{float(hold_e.V):.4f}, hold worst {hold_e.lives_worst}/{lives_now}"
                     f"{', hold fails' if fails else ''}) token {token}, {len(first)} now")
    else:
        lines.append("plan: chose nothing (no candidate forked)")
    if hold_e.unknown:
        lines.append(f"plan: hold unread (every hold fork errored): the scan forecast loses "
                     f"{hold_e.lives_lost_worst} of {lives_now}{' (dead)' if hold_e.dead_branches else ''}"
                     if hold_scan else "plan: hold unread (every hold fork errored), no scan forecast")
    lines += [r.line for r in refusals]
    lines += [f"plan: {x.split('|', 1)[0]} fork error {x.split(': ', 1)[-1]}" for x in errors]
    flag = _fidelity(hold_e, tick, leak_win, ctx)
    if flag:
        lines.append(flag)
    return Decision(tick=tick, round=int(ctx.round), chosen=chosen, evaluations=tuple(VAL.rank(evals)),
                    refusals=tuple(refusals), horizon=H, forks=int(forks), wall_s=wall, cache_hits=hits, token=token,
                    first_step=first, lines=tuple(lines), hold=hold_e, signature=sig)


def _fidelity(hold_e: Evaluation, tick: int, window: int, ctx: PlanContext) -> str:
    """The m15 flag: the hold reads dead in a plausible branch although no bloon leaked on our field within
    ``window`` ticks of the decision (the first leak recorded by the fork: ``plan.forks`` leak memo)."""
    dead = _plausible_dead(hold_e)
    if not dead:
        return ""
    leaks = ctx.cache.get("plan.leaks", {}) if isinstance(ctx.cache, dict) else {}
    for o in dead:
        lk = leaks.get(("hold", o.branch.key, int(tick)))
        if lk is not None and int(lk) - tick > int(window):
            d = o.ours.death_tick if o.ours.death_tick is not None else o.end_tick
            return f"plan: fidelity: hold reads dead at t{int(d)}, no bloon leaked in {int(window)} ticks"
    return ""


class Planner:
    """The planner across decisions: holds the evaluation ``cache``, the ``previous`` decision (the remembered
    plan) and the decision ``seq`` (the plan tokens)."""

    def __init__(self) -> None:
        self.cache: dict = {}
        self.previous: Decision | None = None
        self.seq = 0

    def step(self, ctx: PlanContext) -> Decision:
        from bloonsim.decision.plan.horizon import timing_knobs

        ctx.cache = self.cache
        ctx.previous = self.previous
        ctx.decision_seq = self.seq
        d = decide(ctx)
        self.previous = d
        self.seq += 1
        age = int(timing_knobs(ctx.behaviour)["decision_period_ticks"]) * 10
        for k in [k for k, v in self.cache.items()
                  if isinstance(k, tuple) and k and k[0] == "plan.eval" and int(ctx.tick) - int(v[0]) > age]:
            del self.cache[k]
        lk = self.cache.get("plan.leaks")
        if isinstance(lk, dict):
            for k in [k for k in lk if int(ctx.tick) - int(k[2]) > age]:
                del lk[k]
        return d


__all__ = ["HOLD", "Planner", "decide", "enact_now", "hold_fails", "remembered"]
