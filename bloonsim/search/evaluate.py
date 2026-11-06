"""The evaluator (docs/SPEC.md §2.4, PLAN §3D): every candidate forked from the belief to the horizon under the
opponent branches, the outcomes calibrated, P1 / P3 checked, V and the score computed.

Branches per candidate:

* attack candidates (our sends): for each type of ``belief.support()`` three latency draws (q 0.1 / 0.5 / one seeded
  u; draw weights 0.25 / 0.5 / 0.25), his side driven by the type's ``OpponentPolicy`` on a forker on HIS field;
  the fast q 0.1 draw spends the most (u_spend = 1 - q) and is the p_inf worst case;
* every other candidate: one ``none`` branch (no send of ours on his field: a defender type has nothing to react
  to, so every type's fork is that one fork);
* P1: his plausible worst-case rush (:func:`p1_rush`: ``plausible_rushes`` on his belief cash + one payout) on OUR
  field, our side answered by the ``self`` policy (without a ``self`` type: a ReactionPolicy armed with
  :data:`P1_KINDS`, farm sales under the sell gate and a new tower at the pro spot included); an economy
  schedule gets ``p1@k`` instead, the rush started at each of its first three checkpoints.

At most ``per_candidate`` branches (the u draws dropped first, then the third type), at most ``Budget.forks``
forks per decision (hold first, then the candidates in ``KINDS`` order; the rest flagged ``budget``); past
``wall_s`` the remaining candidates are flagged ``wall``. Flagged candidates carry the hold's reading and are never
chosen by the root (except the hold).

Verdicts: our leak F = lives at the decision - lives at the fork's end; P1 holds when, on every P1 branch and every
belief branch, the calibrated p90 of the real leak (``calibration.interval("survive", ...)``) is within the round's
tolerance (``rush_profile.json rounds[r].lives_lost.p75``, 0 from r18) and our side is alive. P3 holds when every
belief branch kills with calibrated P(his real leak >= his lives) >= ``P3_MIN`` (identity calibration: the fork
kills). ``score = (1 - p_inf) x E_belief[V] + p_inf x V_worst``, p_inf 0.3 for a candidate that sells or sends
>= 50 % of free cash, else 0.1.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Sequence

from bloonsim.search import opponent_api
from bloonsim.search.calibration import Calibration
from bloonsim.search.candidates import KINDS, Candidate, Priors, SearchContext, signature, stream
from bloonsim.search.value import ZERO, VComponents, expected

P3_MIN = 0.9
P_INF_LOW = 0.1
P_INF_HIGH = 0.3
DRAWS = ((0.1, 0.25), (0.5, 0.5), ("u", 0.25))
LATE_ROUND = 18


@dataclass(frozen=True)
class Branch:
    key: str
    kind: str
    weight: float
    type_name: str | None
    latency_ticks: int
    policy: Any
    his_plan: Any
    note: str = ""


@dataclass(frozen=True)
class Outcome:
    branch: Branch
    ours: Any
    his: Any
    end_tick: int
    ticks: int
    leak_tick: int | None
    error: str = ""


@dataclass(frozen=True)
class Verdict:
    p_over_tol: float
    leak_p50: float
    leak_p90: float
    p_kill_ev: float
    p_kill_min: float


@dataclass(frozen=True)
class Evaluation:
    candidate: Candidate
    outcomes: tuple[Outcome, ...]
    p1_ok: bool
    p1_margin: float
    p3_ok: bool
    verdict: Verdict
    V: float
    score: float
    components: VComponents
    forks: int
    cached: bool = False
    flags: tuple[str, ...] = ()


@dataclass(frozen=True)
class Budget:
    forks: int = 150
    wall_s: float = 1.5
    per_candidate: int = 12


NO_VERDICT = Verdict(1.0, 0.0, 0.0, 0.0, 0.0)


# ------------------------------------------------------------------------------------------------------------------
# tolerance, horizon
# ------------------------------------------------------------------------------------------------------------------

_PROFILE: dict | None = None


def tolerance(rnd: int) -> int:
    """The pro p75 lives lost of the round (``rush_profile.json``), 0 from round 18 (PLAN §9.2)."""
    global _PROFILE
    if int(rnd) >= LATE_ROUND:
        return 0
    if _PROFILE is None:
        from bloonsim.decision import econ

        try:
            _PROFILE = json.loads(Path(econ.__file__).with_name("rush_profile.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _PROFILE = {}
    row = (_PROFILE.get("rounds") or {}).get(str(int(rnd))) or {}
    try:
        return int(round(float(row["lives_lost"]["p75"])))
    except (KeyError, TypeError, ValueError):
        return 0


def horizon(state: Any, me: int, gd: Any, tick: int) -> int:
    """``search.horizon.horizon`` (2 payouts | 593 ticks | T_blimp, cap 4,800; T_clear is the fork's)."""
    from bloonsim.search.horizon import horizon as _h

    return int(_h(state, int(me), gd, int(tick)))


# ------------------------------------------------------------------------------------------------------------------
# branches
# ------------------------------------------------------------------------------------------------------------------

def his_cash_hi(ctx: SearchContext) -> tuple[float, float]:
    """(his cash upper bound: the belief cash + one payout, his income)."""
    o = ctx.obs.opponent
    inc = float(getattr(o, "income", 0.0) or 0.0)
    return float(getattr(o, "cash", 0.0) or 0.0) + inc, inc


def p1_rush(ctx: SearchContext) -> Any:
    """His plausible worst-case rush (PLAN §2 P1): the highest RBE of ``opponent.sends.plausible_rushes`` (the
    send model's families with p >= 0.05 at his round / income / cash band and our lives band, cost <= min(his cash
    bound, the pro p90 9.75 x income); a MOAB-class plan he can afford outright always enters), None when there is
    none. The filter's cell / probabilities / cap land in ``ctx.cache["p1_info"]``."""
    from bloonsim.analysis._core import BLOON_BOOST

    him = 1 - int(ctx.me)
    cash, inc = his_cash_hi(ctx)
    now = float(getattr(ctx.obs.opponent, "cash", 0.0) or 0.0)
    ready = any(str(p.power) == BLOON_BOOST and int(p.uses_left) > 0 and float(p.ready_in) <= 0
                for p in (getattr(ctx.obs.opponent, "powers", None) or ()))
    try:
        rows, info = opponent_api.plausible_rushes(ctx.obs, ctx.state, ctx.gd, him=him, cash=now, cash_hi=cash,
                                                   income=inc, boost_ready=ready,
                                                   our_lives=float(ctx.state.players[int(ctx.me)].lives),
                                                   max_plans=1)
    except Exception as e:  # noqa: BLE001 - no P1 branch this decision (logged)
        ctx.notes.append(f"p1 rush: {type(e).__name__}: {e}")
        return None
    ctx.cache["p1_info"] = info
    return rows[0] if rows else None


def _types_by_name(types: Sequence[Any]) -> dict[str, Any]:
    return {str(t.name): t for t in types or ()}


def _policy(dtype: Any, ctx: SearchContext, side: int, *, cls: str | None, u_lat: float, u_spend: float,
            loadout: Sequence[str], priors: Any, rush_tick: int | None = None) -> Any:
    if dtype is None:
        return None
    try:
        return opponent_api.make_policy(dtype, ctx.state, int(side), ctx.gd, band=opponent_api.band_of(ctx.round),
                                        cls=cls, u_latency=float(u_lat), u_spend=float(u_spend), tick0=int(ctx.tick),
                                        loadout=tuple(loadout), priors=priors, rush_tick=rush_tick)
    except Exception as e:  # noqa: BLE001 - no script: the fork runs the side without a reaction (logged)
        ctx.notes.append(f"policy {getattr(dtype, 'name', '?')}: {type(e).__name__}: {e}")
        return None


@dataclass(frozen=True)
class _Buy:
    """A new-tower purchase the P1 answer may make (``reaction_catalogue(candidates=...)``)."""
    actions: tuple
    cost: float
    label: str


def pro_spot_buys(ctx: SearchContext) -> list[_Buy]:
    """One PlaceTower per placeable loadout type (``moves.new_types``) at its pro spot (else the best spot), priced."""
    from bloonsim.match.actions import PlaceTower
    from bloonsim.search import moves as M

    out: list[_Buy] = []
    try:
        env = M.make_env(ctx)
        for typ in M.new_types(env):
            spot = M.pro_spot(env, typ) or M.best_spot(env, typ)
            if spot is None:
                continue
            act = PlaceTower(typ, spot[0], spot[1])
            price = M.price(env, (act,))
            if price is not None:
                out.append(_Buy((act,), float(price), f"new:{typ}"))
    except Exception as e:  # noqa: BLE001 - no new-tower answer this decision (logged)
        ctx.notes.append(f"p1 buys: {type(e).__name__}: {e}")
    return out


#: the reaction kinds P1's answer may use (PLAN §2 P1): powers (the boost), abilities, tiers on standing towers from
#: the cash, eco sales funding tiers (sell_buy) or a new tower at the pro spot (buy)
P1_KINDS = frozenset({"power", "ability", "upgrades", "sell_buy", "buy"})


def our_policy(ctx: SearchContext) -> tuple[Any, str]:
    """(a ``ReactionPolicy(gd, me, ReactionConfig(sell_rush_only=True))`` armed now with the P1 response set
    :data:`P1_KINDS`: powers, abilities, tiers from the cash, the farm / plantation sales (only while a rush is on
    the field and only as far as the cash lacks, cheapest eco first: the sell gate) funding tiers or a new tower at
    the pro spot (:func:`pro_spot_buys`), how it was made) or (None, why). ``run_plan`` runs a fork copy per job."""
    from bloonsim.decision.reactions import ReactionConfig, ReactionPolicy, reaction_catalogue

    me = int(ctx.me)
    try:
        base = ReactionPolicy(ctx.gd, me, ReactionConfig(sell_rush_only=True))
        cat = reaction_catalogue(ctx.state, ctx.gd, me, base.cfg, candidates=pro_spot_buys(ctx))
        joint = tuple(r for r in cat if r.kind in P1_KINDS)
        if not joint:
            return None, "no monotone reaction in our catalogue"
        p = base.fork_copy()
        p.arm(joint, from_tick=int(ctx.tick))
    except Exception as e:  # noqa: BLE001 -- no policy: the branch is skipped and the line says so
        return None, f"no policy ({type(e).__name__}: {e})"
    return p, f"a ReactionPolicy armed with the monotone catalogue ({len(joint)}: " \
              f"{'+'.join(sorted({r.kind for r in joint}))})"


def self_policy(ctx: SearchContext, types: Sequence[Any], rush: Any, priors: Any) -> tuple[Any, str]:
    """Our answer inside a P1 fork: the ``self`` type's OpponentPolicy on our side (latency q 0.9, the full spend),
    else (no ``self`` type in ``defender_types.json``) a ReactionPolicy armed with the monotone catalogue."""
    pol = _policy(_types_by_name(types).get("self"), ctx, int(ctx.me), cls=getattr(rush, "family", None), u_lat=0.9,
                  u_spend=1.0, loadout=ctx.loadout, priors=priors)
    if pol is not None:
        return pol, "self"
    hit = ctx.cache.get(("self_policy", ctx.tick))
    if hit is None:
        hit = our_policy(ctx)
        ctx.cache[("self_policy", ctx.tick)] = hit
    return hit


def branches_for(c: Candidate, ctx: SearchContext, belief: Any, types: Sequence[Any], *, p1_rush: Any, seed: int,
                 priors: Any = None, per_candidate: int = 12) -> list[Branch]:
    from bloonsim.search.forker import plan_at_offset

    out: list[Branch] = []
    if c.plan is not None:
        by = _types_by_name(types)
        cls = getattr(c.plan, "family", None)
        band = opponent_api.band_of(ctx.round)
        # the policy is armed at our rush's first spawn on his field: a pure eco-set rush (which the policy's own
        # trigger skips) is answered too
        fs = getattr(c.plan, "first_spawn_tick", None)
        rush_tick = int(fs) if fs is not None else None
        rows: list[tuple[int, Branch]] = []  # (drop rank, branch)
        for ti, (name, w) in enumerate(belief.support()):
            dt = by.get(str(name))
            for q, dw in DRAWS:
                if q == "u":
                    u = stream(seed, f"search.latency.{ctx.tick}.{c.id}.{name}").random()
                    lat = int(dt.latency_draw(band, cls, u)) if dt is not None else 0
                    key, u_lat, u_sp = f"type:{name}@u", u, 1.0 - u
                else:
                    lat = int(dt.latency_q(band, cls, float(q))) if dt is not None else 0
                    key, u_lat, u_sp = f"type:{name}@q{q}", float(q), 1.0 - float(q)
                pol = _policy(dt, ctx, 1 - int(ctx.me), cls=cls, u_lat=u_lat, u_spend=u_sp, loadout=ctx.his_loadout,
                              priors=priors, rush_tick=rush_tick)
                rank = 2 if q == "u" else (1 if ti >= 2 else 0)
                rows.append((rank, Branch(key, "belief", float(w) * float(dw), str(name), lat, pol, None,
                                          note=f"q {u_lat:.2f} spend {u_sp:.2f}")))
        out = [b for _r, b in rows]
        n_p1 = 0 if p1_rush is None else 1
        for rank in (2, 1):
            while len(out) + n_p1 > int(per_candidate) and any(r == rank for r, b in rows if b in out):
                drop = next(b for r, b in reversed(rows) if r == rank and b in out)
                out.remove(drop)
        tot = sum(b.weight for b in out) or 1.0
        out = [replace(b, weight=b.weight / tot) for b in out]
    else:
        out = [Branch("none", "belief", 1.0, None, 0, None, None, note="no send of ours: no type reacts")]
    if p1_rush is not None:
        pol, how = self_policy(ctx, types, p1_rush, priors)
        if c.checkpoints:
            for k, off in enumerate(c.checkpoints[:3]):
                out.append(Branch(f"p1@{k}", "p1", 0.0, "self", 0, pol, plan_at_offset(p1_rush, ctx.tick, int(off)),
                                  note=f"{p1_rush.key} at +{int(off)} ({how})"))
        else:
            out.append(Branch("p1", "p1", 0.0, "self", 0, pol, p1_rush, note=f"{p1_rush.key} ({how})"))
    return out[: max(1, int(per_candidate))]


# ------------------------------------------------------------------------------------------------------------------
# forks
# ------------------------------------------------------------------------------------------------------------------

def _is_send(a: Any) -> bool:
    return type(a).__name__ == "SendBloons"


def _is_bloon_boost(a: Any) -> bool:
    p = str(getattr(a, "power", "")).lower()
    return type(a).__name__ == "ActivatePower" and "bloon" in p and "boost" in p


def fork_batch(ctx: SearchContext, jobs: list[tuple[Candidate, Branch]], H: int, pool: Any, *,
               deadline: float | None = None) -> dict[tuple[str, str], Outcome]:
    """One fork per (candidate, branch), batched per forker (the ``plan/forks.fork_all`` pattern):
    ``VulnForker(state, him)`` for an attack candidate's belief branches (our plan attacks, his policy defends),
    ``VulnForker(state, me)`` otherwise (his P1 rush or nothing attacks us, our candidate stamped, the self policy
    answering); ``set_key = f"{c.id}|{b.key}"`` (``ForkJob.key`` ignores the policy). A pool exposing
    ``run_jobs(ctx, jobs, H)`` (a test double) answers instead. Past ``deadline`` (perf_counter) the rest come back
    with ``error="wall"``."""
    if hasattr(pool, "run_jobs"):
        return pool.run_jobs(ctx, jobs, H)
    from bloonsim.search.forker import ForkPoolError, make_forker, plan_actions

    me, him, gd, tick = int(ctx.me), 1 - int(ctx.me), ctx.gd, int(ctx.tick)
    sim_s = max(1, int(H) - tick) / 60.0
    forkers: dict[int, Any] = {}

    def forker(side: int) -> Any:
        fk = forkers.get(side)
        if fk is None:
            fk = forkers[side] = make_forker(ctx.state, side, gd, sim_s=sim_s, executor=pool,
                                             his_loadout=ctx.his_loadout, me=me)
        return fk

    built: list[tuple[Candidate, Branch, Any, Any]] = []
    for c, b in jobs:
        key = f"{c.id}|{b.key}"
        if c.plan is not None and b.kind == "belief":
            fk = forker(him)
            ours = [(tick + int(o), a) for o, a in c.actions if not (_is_send(a) or _is_bloon_boost(a))]
            job = fk.plan_job(ours, c.plan, (), int(H), key, 0, me=me, policy=b.policy)
        else:
            fk = forker(me)
            ours = [(tick + int(o), a) for o, a in c.actions]
            if c.plan is not None and not any(_is_send(a) for _, a in ours):
                ours += [(tick + o, a) for o, a in plan_actions(c.plan, ctx.state, me, gd, tick)]
            job = fk.plan_job(ours, b.his_plan, (), int(H), key, 0, me=me,
                              policy=b.policy if b.his_plan is not None else None)
        built.append((c, b, fk, job))
    for fk in forkers.values():
        s = fk.session()
        if getattr(pool, "workers", 0) and hasattr(s, "prefetch_batches"):
            s.prefetch_batches([j for _c, _b, f, j in built if f is fk])
    out: dict[tuple[str, str], Outcome] = {}
    try:
        for c, b, fk, job in built:
            k = (c.id, b.key)
            if deadline is not None and time.perf_counter() > deadline:
                out[k] = Outcome(b, None, None, tick, 0, None, error="wall")
                continue
            try:
                rec = fk.fork(job)
                err = (rec.error or rec.note or "fork error") if rec.verdict == "error" else ""
            except ForkPoolError as e:
                rec, err = None, f"{e.kind}: {e.message}"
            except Exception as e:  # noqa: BLE001 - one failed fork marks its branch, not the decision
                rec, err = None, f"{type(e).__name__}: {e}"
            if rec is None or err or rec.ours is None or rec.his is None:
                out[k] = Outcome(b, None, None, tick, 0, None, error=err or "fork error")
                continue
            out[k] = Outcome(b, rec.ours, rec.his, int(rec.end_tick), int(rec.ticks) + int(rec.sub_ticks),
                             rec.leak_tick)
    finally:
        for fk in forkers.values():
            fk.close()
    return out


# ------------------------------------------------------------------------------------------------------------------
# verdicts
# ------------------------------------------------------------------------------------------------------------------

def _lives_now(ctx: SearchContext) -> tuple[int, int]:
    me = int(ctx.me)
    return int(ctx.state.players[me].lives), int(ctx.state.players[1 - me].lives)


def verdict_of(c: Candidate, outs: Sequence[Outcome], ctx: SearchContext, calib: Calibration) -> tuple[Verdict, bool,
                                                                                                     float, bool]:
    """(Verdict, p1_ok, p1_margin, p3_ok) of a candidate's valid outcomes."""
    ours0, his0 = _lives_now(ctx)
    rnd = int(ctx.round)
    tol = tolerance(rnd)
    valid = [o for o in outs if not o.error]
    if not valid:
        return NO_VERDICT, False, -float(ours0), False
    p90s, p50s, povers = [], [], []
    alive = True
    for o in valid:
        fam = getattr(o.branch.his_plan, "family", None) if o.branch.kind == "p1" else "natural"
        f = max(0, ours0 - int(o.ours.lives))
        p90s.append(calib.interval("survive", rnd, fam, f)[1])
        p50s.append(calib.p50("survive", rnd, fam, f))
        povers.append(calib.p_real_ge("survive", rnd, fam, f, tol + 1))
        alive = alive and not bool(o.ours.dead)
    leak90 = float(max(p90s))
    p1_ok = alive and leak90 <= tol + 1e-9
    kills: list[tuple[float, float]] = []
    if c.plan is not None:
        fam = getattr(c.plan, "family", None)
        for o in valid:
            if o.branch.kind != "belief":
                continue
            f = max(0, his0 - int(o.his.lives))
            kills.append((float(o.branch.weight), 1.0 if (calib.identity and o.his.dead) else
                          calib.p_real_ge("kill", rnd, fam, f, his0)))
    if kills:
        tw = sum(w for w, _ in kills) or 1.0
        p_ev = sum(w * p for w, p in kills) / tw
        p_min = min(p for _, p in kills)
    else:
        p_ev = p_min = 0.0
    p3_ok = bool(kills) and p_min >= P3_MIN
    v = Verdict(p_over_tol=float(max(povers)), leak_p50=float(max(p50s)), leak_p90=leak90, p_kill_ev=p_ev,
                p_kill_min=p_min)
    return v, p1_ok, float(tol) - leak90, p3_ok


def p_inf_of(c: Candidate, ctx: SearchContext, low: float = P_INF_LOW) -> float:
    sends = float(c.plan.cost) if c.plan is not None else 0.0
    if c.sold_ids or (sends > 0 and sends >= 0.5 * max(1.0, float(ctx.free))):
        return P_INF_HIGH
    return float(low)


def _defence_sold(c: Candidate, ctx: SearchContext) -> float:
    """Sale proceeds of the non-eco towers ``c`` sells (taken off our economy: a sale is no new economy)."""
    if not c.sold_ids:
        return 0.0
    from bloonsim.decision.reactions import ECO_TOWERS, sell_values

    towers = ctx.state.sides[int(ctx.me)].towers
    sold = [int(i) for i in c.sold_ids if int(i) in towers]
    non_eco = [i for i in sold if towers[i].type_name not in ECO_TOWERS]
    if not non_eco:
        return 0.0
    try:
        vals = dict(sell_values(ctx.state, ctx.gd, int(ctx.me), {towers[i].type_name for i in non_eco}))
        return float(sum(vals.get(i, 0.0) for i in non_eco))
    except Exception:  # noqa: BLE001 - a stand-in state: the sales split by count
        return float(c.sales) * len(non_eco) / max(1, len(sold))


def score_of(c: Candidate, outs: Sequence[Outcome], ctx: SearchContext, round_h: int, *,
             p_inf: float) -> tuple[float, float, VComponents]:
    """(V = E_belief[V], score, components) over the belief branches."""
    bel = [o for o in outs if not o.error and o.branch.kind == "belief"]
    if not bel:
        return 0.0, 0.0, ZERO
    worst = [o.branch.key for o in bel if o.branch.key.endswith("@q0.1")] or None
    ev, vw, comp = expected(bel, round_h, ctx.gd, sold_defence=_defence_sold(c, ctx), worst_keys=worst)
    p = p_inf_of(c, ctx, p_inf)
    return ev, (1.0 - p) * ev + p * vw, comp


# ------------------------------------------------------------------------------------------------------------------
# the API
# ------------------------------------------------------------------------------------------------------------------

def evaluate(cands: list[Candidate], ctx: SearchContext, belief: Any, pool: Any, budget: Budget, *, types: Any,
             calib: Calibration, priors: Priors | None, p_inf: float = P_INF_LOW, p1: Any = "auto",
             horizon_tick: int | None = None) -> list[Evaluation]:
    """Every candidate's :class:`Evaluation`, in the order of ``cands`` (module docstring). ``p1`` = his P1 rush
    ("auto": :func:`p1_rush`; None: no P1 branch); ``horizon_tick`` overrides :func:`horizon`."""
    w0 = time.perf_counter()
    H = int(horizon_tick) if horizon_tick is not None else horizon(ctx.state, ctx.me, ctx.gd, ctx.tick)
    rush = p1_rush(ctx) if isinstance(p1, str) and p1 == "auto" else p1
    ctx.cache["p1_rush"] = rush
    ctx.cache["horizon"] = H
    try:
        sig = signature(ctx)
    except Exception:  # noqa: BLE001 - a stand-in observation
        sig = None
    period = 600
    order = sorted(range(len(cands)), key=lambda i: (0 if cands[i].kind == "hold" else 1,
                                                     KINDS.index(cands[i].kind) if cands[i].kind in KINDS else 9, i))
    plan: dict[int, list[Branch]] = {}
    cached: dict[int, Evaluation] = {}
    flags: dict[int, tuple[str, ...]] = {}
    used = 0
    for i in order:
        c = cands[i]
        hit = ctx.cache.get(("eval", sig, c.id)) if sig is not None else None
        if hit is not None and int(ctx.tick) - int(hit[0]) <= period * 10:
            cached[i] = replace(hit[1], cached=True)
            continue
        bs = branches_for(c, ctx, belief, types, p1_rush=rush, seed=int(ctx.seed), priors=priors,
                          per_candidate=int(budget.per_candidate))
        if used + len(bs) > int(budget.forks) and c.kind != "hold":
            flags[i] = ("budget",)
            continue
        plan[i] = bs
        used += len(bs)
    jobs = [(cands[i], b) for i in order if i in plan for b in plan[i]]
    res = fork_batch(ctx, jobs, H, pool, deadline=w0 + float(budget.wall_s)) if jobs else {}
    if horizon_tick is None and jobs:
        # never shorter than the hold fork's first leak + LEAK_TAIL_TICKS (a leak at the window's edge is read whole)
        from bloonsim.search.horizon import LEAK_TAIL_TICKS, timing_knobs

        hold_ids = {cands[i].id for i in plan if cands[i].kind == "hold"}
        leaks = [int(o.leak_tick) for (cid, _bk), o in res.items() if cid in hold_ids and o.leak_tick is not None]
        cap = int(ctx.tick) + int(timing_knobs()["horizon_max_ticks"])
        need = min(cap, min(leaks) + LEAK_TAIL_TICKS) if leaks else H
        if need > H and time.perf_counter() < w0 + float(budget.wall_s):
            res2 = fork_batch(ctx, jobs, need, pool, deadline=w0 + float(budget.wall_s))
            if not any(o.error == "wall" for o in res2.values()):  # a re-fork cut by the wall keeps the first read
                H = need
                ctx.cache["horizon"] = H
                res = res2
    round_h = int(ctx.round)
    out: dict[int, Evaluation] = {}
    for i in order:
        c = cands[i]
        if i in cached:
            out[i] = cached[i]
            continue
        if i not in plan:
            continue
        outs = tuple(res.get((c.id, b.key)) or Outcome(b, None, None, int(ctx.tick), 0, None, error="missing")
                     for b in plan[i])
        fl: list[str] = []
        if all(o.error for o in outs):
            fl.append("wall" if all(o.error == "wall" for o in outs) else "unread")
        if calib.identity:
            fl.append("calib:identity")
        v, p1_ok, margin, p3_ok = verdict_of(c, outs, ctx, calib)
        V, score, comp = score_of(c, outs, ctx, round_h, p_inf=p_inf)
        e = Evaluation(candidate=c, outcomes=outs, p1_ok=p1_ok, p1_margin=margin, p3_ok=p3_ok, verdict=v, V=V,
                       score=score, components=comp, forks=sum(1 for o in outs if o.error != "wall"),
                       flags=tuple(fl))
        out[i] = e
        if sig is not None and not ({"wall", "unread"} & set(fl)):
            ctx.cache[("eval", sig, c.id)] = (int(ctx.tick), e)
    hold = next((out[i] for i in out if cands[i].kind == "hold"), None)
    for i, fl in flags.items():
        c = cands[i]
        if hold is not None:
            out[i] = replace(hold, candidate=c, forks=0, cached=False, flags=fl + tuple(hold.flags))
        else:
            out[i] = Evaluation(c, (), False, 0.0, False, NO_VERDICT, 0.0, 0.0, ZERO, 0, flags=fl)
    for i, e in list(out.items()):
        if "wall" in e.flags and hold is not None and e.candidate.kind != "hold":
            out[i] = replace(hold, candidate=e.candidate, forks=e.forks, flags=e.flags)
    ctx.cache["eval_wall_s"] = time.perf_counter() - w0
    return [out[i] for i in range(len(cands)) if i in out]


__all__ = ["Branch", "Budget", "Evaluation", "Outcome", "P3_MIN", "Verdict", "branches_for", "evaluate",
           "fork_batch", "horizon", "p1_rush", "tolerance", "verdict_of"]
