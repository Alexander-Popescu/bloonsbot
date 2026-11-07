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

Verdicts (proof_fixes2): our leak F = lives at the decision - lives at the fork's end. P1 = "does not die": P(death)
= sum_i p_i x P(death_i) + p_none x P(death | no rush) (+ the dropped families at the worst read), P(death) of a fork
= P(real lives < :func:`lives_floor` | F) of the calibrated survive table; P1 passes at <= :data:`P1_MAX_DEATH`
(:func:`death_prob`; the pro p75 per-round tolerance is a diagnostic only, ``p_over_tol``). The attack forks run
with his lives unbounded (``run_plan(unbounded=True)``): P3 (drain-and-kill, 2026-11-07) holds when (a) the
belief-weighted mean of P(his real death | the fork's excess bin) (``Calibration.p_kill``, the family discount
included; the rush-level ``kill_all`` row when every branch kills) is >= :func:`p3_min` (``P3_MIN`` 0.5,
``P3_MIN_NARROW`` 0.4 with 1-2 defender types) and (b) the EV of :func:`attack_ev` is > 0; every belief branch
killing (``all_kill``) is a logged flag; the root keeps P3 among the P1-passing candidates; an attack's V per branch =
p_kill + (1 - p_kill) x V, its score = the hold's score + its EV (kills and pressure sends rank on the same EV).
Otherwise ``score = (1 - p_inf) x E_belief[V] + p_inf x V_worst``, p_inf 0.3 for a
candidate that sells or sends >= 50 % of free cash, else 0.1. Every fork carries a tick cap from the remaining wall
(:func:`tick_cap_for`); a capped fork is ``truncated`` and priced by :func:`death_prob`.
"""

from __future__ import annotations

import json
import math
import time
from collections import deque
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import Any, Sequence

from bloonsim.search import opponent_api
from bloonsim.search.calibration import Calibration
from bloonsim.search.candidates import KINDS, Candidate, Priors, SearchContext, signature, stream
from bloonsim.search.value import ZERO, VComponents, expected

#: P3 drain-and-kill (PLAN §2 P3, 2026-11-08): the calibrated P(kill) a sent kill needs (with every branch killing and
#: EV > 0); no fork signal on the pro replays reaches 0.9. 2026-11-09: 0.5 on the rush-level table (``kill_all``:
#: P(kill | every branch kills), whose best cell is 0.57; 0.6 never fired)
P3_MIN = 0.5
#: arena_20261107T000608Z (owner: "never even rushed the opponent"): P3's threshold when the belief is narrow (at
#: most BELIEF_NARROW_TYPES defender types hold BELIEF_SUPPORT_P each: his reaction is known, the forks read it)
P3_MIN_NARROW = 0.4
BELIEF_SUPPORT_P = 0.1
BELIEF_NARROW_TYPES = 2


def p3_min(ctx: Any) -> float:
    """P3's P(kill) threshold: :data:`P3_MIN_NARROW` when ``ctx.cache["belief_support"]`` (the defender types at or
    above :data:`BELIEF_SUPPORT_P`, the root's) is 1-2, else :data:`P3_MIN`."""
    n = getattr(ctx, "cache", {}).get("belief_support")
    return P3_MIN_NARROW if n is not None and 1 <= int(n) <= BELIEF_NARROW_TYPES else P3_MIN


def his_lost(o: Any, his0: int) -> int:
    """His lives lost over a fork (0 without a read)."""
    his = getattr(o, "his", None)
    return 0 if his is None else max(0, int(his0) - int(his.lives))
#: a kill on V's scale (V is P(win))
WIN_VALUE = 1.0
#: his forced farm sales count at this share of their proceeds in the EV (the resale he gets back is not lost)
FORCED_SALE_SHARE = 0.8
#: P1 passes when the death probability is at most this (proof_fixes2 B)
P1_MAX_DEATH = 0.02
#: P1 forks at most this many plausible rushes (the most probable families; the rest priced at the worst read)
P1_MAX_RUSHES = 3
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
    #: the fork's own end (a future-payout rush runs past H); None: the decision's H
    end_tick: int | None = None


@dataclass(frozen=True)
class Outcome:
    branch: Branch
    ours: Any
    his: Any
    end_tick: int
    ticks: int
    leak_tick: int | None
    error: str = ""
    #: an attack fork (his lives unbounded): his leak - his lives at the fork start, the death fraction
    excess: int | None = None
    death_frac: float | None = None
    #: the wall's tick cap cut the fork (C); the RBE still on / toward the forked field then
    truncated: bool = False
    rem_rbe: float = 0.0
    last_leak_tick: int | None = None


def excess_of(o: Outcome, his0: int) -> int:
    """The attack fork's excess (his leak - his lives at the fork start); a record without one (a test double, a
    bounded fork): his leak read off his lives (his death = excess 0)."""
    if o.excess is not None:
        return int(o.excess)
    return max(0, int(his0) - int(o.his.lives)) - int(his0)


@dataclass(frozen=True)
class Verdict:
    p_over_tol: float
    leak_p50: float
    leak_p90: float
    p_kill_ev: float
    p_kill_min: float
    #: P1 (proof_fixes2 B): sum_i p_i x P(death_i) (+ no rush), and the rushes' (key, p_i, P(death_i))
    p_death: float = 0.0
    p1_rows: tuple = ()
    #: Part 3: the death probability at the next two payouts (:func:`future_death`), the score pays DEATH_COST x it
    p_death_future: float = 0.0
    #: P3 drain-and-kill (:func:`attack_ev`, attack candidates only): every modelled belief branch leaves his lives
    #: <= 0 at H; EV on V's scale; the dollar terms behind it (belief-weighted means over the branches)
    all_kill: bool = False
    ev: float = 0.0
    forced_spend: float = 0.0
    forced_sales: float = 0.0
    send_cost: float = 0.0
    eco_penalty: float = 0.0
    gross_spend: float = 0.0  # his spend under the send before the hold's own spend is netted out
    drain: float = 0.0  # his lives the send takes, in dollars (value.LIFE_VALUE each), belief-weighted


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


NO_VERDICT = Verdict(1.0, 0.0, 0.0, 0.0, 0.0, p_death=1.0)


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


def p1_rushes(ctx: SearchContext, max_rushes: int = P1_MAX_RUSHES) -> tuple[list[tuple[Any, float]], dict]:
    """P1's rush distribution (proof_fixes2 B): ``opponent.sends.rush_distribution`` at his belief cash (+ one
    payout), our lives: [(the family's worst plausible plan, p_i)] of the most probable families, with ``p_none`` /
    ``p_drop`` / the cell in the info (also ``ctx.cache["p1_info"]``)."""
    from bloonsim.analysis._core import BLOON_BOOST

    him = 1 - int(ctx.me)
    cash, inc = his_cash_hi(ctx)
    now = float(getattr(ctx.obs.opponent, "cash", 0.0) or 0.0)
    ready = any(str(p.power) == BLOON_BOOST and int(p.uses_left) > 0 and float(p.ready_in) <= 0
                for p in (getattr(ctx.obs.opponent, "powers", None) or ()))
    try:
        rows, info = opponent_api.rush_distribution(ctx.obs, ctx.state, ctx.gd, him=him, cash=now, cash_hi=cash,
                                                    income=inc, boost_ready=ready,
                                                    our_lives=float(ctx.state.players[int(ctx.me)].lives),
                                                    max_rushes=int(max_rushes))
    except Exception as e:  # noqa: BLE001 - no P1 rush this decision (logged): the no-rush branch alone
        ctx.notes.append(f"p1 rushes: {type(e).__name__}: {e}")
        return [], {"p_none": 1.0, "p_drop": 0.0, "error": f"{type(e).__name__}: {e}"[:120]}
    ctx.cache["p1_info"] = info
    return rows, info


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


def branches_for(c: Candidate, ctx: SearchContext, belief: Any, types: Sequence[Any], *, p1_rush: Any = None,
                 seed: int, priors: Any = None, per_candidate: int = 12,
                 p1_rushes: Sequence[tuple[Any, float]] | None = None,
                 future: Sequence[tuple[str, Any, float, int]] = ()) -> list[Branch]:
    """The candidate's branches (module docstring): the belief branches, then one ``p1:<i>`` branch per P1 rush
    (``p1_rushes`` = [(plan, p_i)], weight p_i; ``p1_rush`` alone = one rush at p 1); an economy schedule's rushes
    each at its first checkpoints (3 // the rush count, at least 1: ``p1:<i>@<k>``)."""
    from bloonsim.search.forker import plan_at_offset

    rushes = list(p1_rushes) if p1_rushes is not None else ([(p1_rush, 1.0)] if p1_rush is not None else [])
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
        n_p1 = len(rushes) + len(future)
        for rank in (2, 1):
            while len(out) + n_p1 > int(per_candidate) and any(r == rank for r, b in rows if b in out):
                drop = next(b for r, b in reversed(rows) if r == rank and b in out)
                out.remove(drop)
        tot = sum(b.weight for b in out) or 1.0
        out = [replace(b, weight=b.weight / tot) for b in out]
    else:
        # 2026-11-07 (g1 interchange r6-7: one BlackSpaced1 every 144 ticks for 30 s, the no-rush fork sent nothing):
        # his ongoing periodic stream continues at its gap to H (``stream_plan``)
        sp = ctx.cache.get("stream_plan")
        out = [Branch("none", "belief", 1.0, None, 0, None, sp,
                      note="no send of ours: no type reacts" + (f"; his stream {sp.key}" if sp is not None else ""))]
    n_cp = max(1, 3 // max(1, len(rushes)))
    for i, (rush, p) in enumerate(rushes):
        pol, how = self_policy(ctx, types, rush, priors)
        if c.checkpoints:
            for k, off in enumerate(c.checkpoints[:n_cp]):
                out.append(Branch(f"p1:{i}@{k}", "p1", float(p), "self", 0, pol,
                                  plan_at_offset(rush, ctx.tick, int(off)),
                                  note=f"{rush.key} p {float(p):.3f} at +{int(off)} ({how})"))
        else:
            out.append(Branch(f"p1:{i}", "p1", float(p), "self", 0, pol, rush,
                              note=f"{rush.key} p {float(p):.3f} ({how})"))
    # Part 3: the rush he can send after one / two more payouts (his cash grown by his income), on the board this
    # candidate leaves; the death probability of these forks is the score's DEATH_COST term, not P1
    out += future_branches(ctx, types, priors, future)
    return out[: max(1, int(per_candidate))]


def future_branches(ctx: SearchContext, types: Sequence[Any], priors: Any,
                    future: Sequence[tuple[str, Any, float, int]]) -> list[Branch]:
    """The ``p1f:<k>`` branches of :func:`future_rushes` (our ``self`` answer, the fork's own end)."""
    out = []
    sp = ctx.cache.get("stream_plan")
    for key, rush, mass, end in future:
        if rush is None:  # the no-rush mass: the natural rounds to the fork's end (his ongoing stream too)
            out.append(Branch(key, "p1f", float(mass), None, 0, None, sp, note=f"no rush mass {mass:.3f}",
                              end_tick=int(end)))
            continue
        pol, how = self_policy(ctx, types, rush, priors)
        out.append(Branch(key, "p1f", float(mass), "self", 0, pol, rush, note=f"{rush.key} mass {mass:.3f} ({how})",
                          end_tick=int(end)))
    return out


#: Part 3: the score's cost of a death at the next payouts, on V's 0-1 scale
DEATH_COST = 1.0
#: the payouts after the decision's P1 rush whose rush is forked (his cash + k x income, first send at k payouts)
FUTURE_PAYOUTS = (1, 2)
#: the candidate kinds that fork the future-payout rushes past the reserve (on the forks left)
FUTURE_KINDS = ("economy",)
#: step 2 (2026-11-08): this share of the decision's fork budget is reserved for the future-death forks of the hold
#: and the first FUTURE_TOP economy candidates (before: only the forks left after every candidate's own)
FUTURE_RESERVE = 0.25
FUTURE_TOP = 3


#: p50 ticks between consecutive round starts per round (the dataset's ``rounds[].start``: round_ticks.json)
ROUND_TICKS_PATH = Path(__file__).with_name("round_ticks.json")
ROUND_TICKS_DEFAULT = 1100


@lru_cache(maxsize=1)
def round_ticks() -> dict[int, int]:
    try:
        d = json.loads(ROUND_TICKS_PATH.read_text(encoding="utf-8"))
        return {int(k): int(v) for k, v in (d.get("p50") or {}).items()}
    except (OSError, ValueError):
        return {}


def next_round_start(ctx: SearchContext) -> int | None:
    """The tick the next round starts: the pending round timer (``obs.next_round_in``) when one runs, else the round's
    start + the dataset's p50 round length (:func:`round_ticks`), at least a second ahead; None when unreadable."""
    tick = int(ctx.tick)
    nri = getattr(ctx.obs, "next_round_in", None)
    if nri is not None:
        try:
            return tick + int(round(float(nri) * 60.0))
        except (TypeError, ValueError):
            pass
    try:
        st = ctx.state
        elapsed = max(0.0, (float(st.time) - float(st.round.round_started_at)) * 60.0)
    except Exception:  # noqa: BLE001 - a stand-in state
        return None
    d = round_ticks().get(int(ctx.round), ROUND_TICKS_DEFAULT)
    return tick + max(60, int(d - elapsed))


class _RoundObs:
    """``obs`` with its round moved on (the send model reads ``obs.round``)."""

    def __init__(self, obs: Any, rnd: int) -> None:
        self._obs, self.round = obs, int(rnd)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._obs, name)


def next_round_view(ctx: SearchContext, him: int) -> tuple[Any, Any] | None:
    """(obs, state) seen at the next round: the observation's round + 1 and a clone of the state with his field's
    round counter + 1 (the lattice's unlocks: ``state.sides[him].round.round``); cached per tick; None when the state
    cannot be cloned."""
    k = ("next_round_view", int(ctx.tick))
    if k in ctx.cache:
        return ctx.cache[k]
    try:
        from bloonsim.match.snapshot import clone_state

        st = clone_state(ctx.state)
        st.sides[int(him)].round.round = int(st.sides[int(him)].round.round) + 1
        out: tuple[Any, Any] | None = (_RoundObs(ctx.obs, int(ctx.round) + 1), st)
    except Exception as e:  # noqa: BLE001 - this round's view only (logged)
        ctx.notes.append(f"next round view: {type(e).__name__}: {e}")
        out = None
    ctx.cache[k] = out
    return out


#: the defence choices that are a tower answer (a "fix" of the future-death risk); targeting / abilities / powers not
FIX_CHOICES = ("tier:", "new:", "compound")


def is_fix(c: Candidate) -> bool:
    return c.kind == "defence" and str(c.choice).startswith(FIX_CHOICES)


#: the defence choices with no future forks of their own that carry the hold's future death
HOLD_FUTURE_CHOICES = ("target:", "power:", "ability", "cycle:")


def inherits_hold_future(c: Candidate) -> bool:
    return c.kind == "defence" and str(c.choice).startswith(HOLD_FUTURE_CHOICES)


def future_rushes(ctx: SearchContext, H: int, max_rushes: int = 1) -> list[tuple[str, Any, float, int]]:
    """[(key ``p1f:<k>:<i>``, the i-th most probable family's worst plan at his cash + k payouts shifted to its
    first send at tick + k x payout, the family's probability p_i there, the fork's end H + k x payout)] for k in
    :data:`FUTURE_PAYOUTS`, i < ``max_rushes`` (the plausible-rush distribution: ``rush_distribution``; its
    ``p_drop`` per k in ``ctx.cache["p1_future_drop"]``, priced at the worst read by :func:`future_death`); cached
    per decision tick."""
    ck = ("future_rushes", int(ctx.tick), int(H), int(max_rushes))
    if ck in ctx.cache:
        return ctx.cache[ck]
    from bloonsim.analysis._core import BLOON_BOOST
    from bloonsim.search.forker import plan_at_offset
    from bloonsim.search.horizon import timing_knobs

    out: list[tuple[str, Any, float, int]] = []
    try:
        him = 1 - int(ctx.me)
        cash, inc = his_cash_hi(ctx)
        now = float(getattr(ctx.obs.opponent, "cash", 0.0) or 0.0)
        pay = int(timing_knobs()["payout_ticks"])
        ready = any(str(p.power) == BLOON_BOOST and int(p.uses_left) > 0 and float(p.ready_in) <= 0
                    for p in (getattr(ctx.obs.opponent, "powers", None) or ()))
        drops: dict[int, float] = {}
        # step 2 (2026-11-09): a round start inside the k-payout window -> the send model and the unlocks of the
        # NEXT round (r1-3: the hold saw no rush at all; the r2-3 rush mass starts at the next round's start)
        start = next_round_start(ctx)
        rounds: dict[int, int] = {}
        for k in FUTURE_PAYOUTS:
            obs_k, st_k = ctx.obs, ctx.state
            rounds[k] = int(ctx.round)
            if start is not None and start <= int(ctx.tick) + k * pay:
                view = next_round_view(ctx, him)
                if view is not None:
                    obs_k, st_k = view
                    rounds[k] = int(ctx.round) + 1
            rows, info = opponent_api.rush_distribution(
                obs_k, st_k, ctx.gd, him=him, cash=now + k * inc, cash_hi=cash + k * inc, income=inc,
                boost_ready=ready, our_lives=float(ctx.state.players[int(ctx.me)].lives),
                max_rushes=max(1, int(max_rushes)))
            drops[k] = max(0.0, float(info.get("p_drop", 0.0) or 0.0)) if rows else 0.0
            for i, (plan, p) in enumerate(rows):
                if float(p) <= 0.0:
                    continue
                out.append((f"p1f:{k}:{i}", plan_at_offset(plan, int(ctx.tick), k * pay), float(p),
                            int(H) + k * pay))
            # the no-rush mass: the natural rounds on this board to the same end (v2-1: a farm alone leaked the
            # rounds after H to death with no rush plausible at r1)
            p_none = max(0.0, min(1.0, float(info.get("p_none", 1.0 if not rows else 0.0))))
            if p_none > 0.0:
                out.append((f"p1f:{k}:n", None, p_none, int(H) + k * pay))
        ctx.cache[("p1_future_drop", int(ctx.tick))] = drops
        ctx.cache["p1_future_rounds"] = rounds
        bl = blimp_lookahead(ctx, int(H), pay, him=him, cash=now, income=inc, ready=ready)
        ctx.cache["blimp_lookahead"] = None if bl is None else {"key": bl[1].key, "p": round(bl[2], 4),
                                                                "tick": int(bl[1].first_spawn_tick)}
        if bl is not None:
            out.append(bl)
    except Exception as e:  # noqa: BLE001 - no future term this decision (logged)
        ctx.notes.append(f"future rushes: {type(e).__name__}: {e}")
        out = []
    ctx.cache[ck] = out
    return out


#: the blimp look-ahead (2026-11-07, the owner: "didnt put down a single moab bloonchipper upgrade"): a Blimp family
#: at or above this send-model probability whose cheapest send his cash does not cover yet is forked at the tick his
#: income pays it, at most BLIMP_AHEAD_ROUNDS rounds ahead
BLIMP_P_MIN = 0.1
BLIMP_AHEAD_ROUNDS = 2
ROUND_TICKS_DEFAULT = 1200


def blimp_lookahead(ctx: SearchContext, H: int, pay: int, *, him: int, cash: float, income: float,
                    ready: bool) -> tuple[str, Any, float, int] | None:
    """The ``p1f:b:0`` future branch: while the last P1 read's Blimp family is at or above :data:`BLIMP_P_MIN` and his
    cash does not cover the cheapest MOAB-class send (``Lattice.minimal_plans`` at his cash + the payouts of
    :data:`BLIMP_AHEAD_ROUNDS` rounds), that send at the payout his income pays it (``future_death`` prices its death
    at the family's probability); None otherwise."""
    from bloonsim.analysis._core import SendOrder
    from bloonsim.decision.econ import MOAB_CLASS
    from bloonsim.decision.rushes import RushPlan

    info = ctx.cache.get("p1_info") or {}
    try:
        pb = float((info.get("probs") or {}).get("Blimp", 0.0) or 0.0)
    except (TypeError, ValueError, AttributeError):
        pb = 0.0
    if pb < BLIMP_P_MIN or float(income) <= 0.0:
        return None
    from bloonsim.match import sends as msends

    rnd = int(ctx.round)
    rt = int(round_ticks().get(rnd) or ROUND_TICKS_DEFAULT)
    # his round counter and unlock reducers (the arena ruleset offsets / scales the file's UnlockRound:
    # ``msends.unlock_round``, the client's CalculateUnlockRound, is the round the quote unlocks the send at)
    try:
        hrnd = int(ctx.state.sides[him].round.round)
        reducers = int(ctx.state.players[him].send_unlock_reducers)
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        hrnd, reducers = rnd, 0
    # the cheapest MOAB-class send unlocked within BLIMP_AHEAD_ROUNDS rounds (a send the fork's round has not
    # unlocked is refused there: the branch then reads no rush)
    defs = getattr(ctx.gd, "sends", None) or {}
    rows = list(defs.values()) if isinstance(defs, dict) else list(defs)
    moab = {str(m).upper() for m in MOAB_CLASS}
    opts = []
    for s in rows:
        if str(getattr(s, "bloon", "")).upper() not in moab:
            continue
        try:
            u = int(msends.unlock_round(ctx.gd, s, reducers))
        except (AttributeError, TypeError, ValueError):
            u = int(getattr(s, "unlock_round_file", 0) or 0)
        if u <= hrnd + BLIMP_AHEAD_ROUNDS:
            opts.append((float(s.cost), u, str(s.name), s))
    if not opts:
        return None
    _c, unlock, _n, s = min(opts, key=lambda x: x[:3])
    cost = float(s.cost) * float(ctx.gd.rules.price_modifier)
    need = cost - float(cash)
    rnd = hrnd
    if need <= 0.0 and unlock <= rnd:
        return None  # he can send it now: P1's rush distribution holds it
    k = max(1, int(math.ceil(max(0.0, need) / float(income))))
    t = int(ctx.tick) + k * int(pay)
    # the round starts ahead: the next round's start (the pending timer, else the round's p50 length), then the
    # dataset's p50 lengths; the send goes a second into its unlock round (the fork refuses it before)
    rts = round_ticks()
    nrs = next_round_start(ctx)
    starts = {rnd + 1: int(nrs) if nrs is not None else int(ctx.tick) + rt}
    for r in range(rnd + 2, rnd + BLIMP_AHEAD_ROUNDS + 2):
        starts[r] = starts[r - 1] + int(rts.get(r - 1) or ROUND_TICKS_DEFAULT)
    if unlock > rnd:
        t = max(t, starts[unlock] + 60)
    if t > starts[rnd + BLIMP_AHEAD_ROUNDS + 1]:
        return None  # past the end of the second round ahead
    plan = RushPlan(sends=(SendOrder(str(s.name), camo=False, regrow=False),), purchase_ticks=(t,), wave_starts=(t,),
                    wave_pops=(t + 60,), first_spawn_tick=t, boost_tick=None, composition=((str(s.name), 1),),
                    spacing="human", boost="none", fraction=1.0, level=0, cost=cost, eco=float(s.income_change),
                    rbe=0, prior=0.0, tick0=int(ctx.tick), tags=frozenset({"blimp_lookahead"}))
    return ("p1f:b:0", plan, pb, int(H) + (t - int(ctx.tick)))


#: 2026-11-07 (g3 yellow_brick r4: the stream continued 3,000 ticks past H, unbounded by his cash, so every early
#: hold fork died): his stream continues past its last observed send for the observed stream duration so far,
#: clamped to [STREAM_TAIL_MIN_TICKS, STREAM_TAIL_MAX_TICKS] (10-30 s), never past H + STREAM_PAST_H_TICKS, and only
#: while his projected cash (cash + income accrual - each send's cost) stays >= 0
STREAM_TAIL_MIN_TICKS = 600
STREAM_TAIL_MAX_TICKS = 1800
STREAM_PAST_H_TICKS = 600


def stream_plan(ctx: SearchContext, H: int) -> Any:
    """His ongoing periodic stream (``ctx.cache["his_stream"]`` = (bloonset, gap ticks, last seen tick[, first seen
    tick]), the player's: the same set at a p50 gap < ``player.STREAM_GAP_TICKS`` in the last 30 s) as a ``RushPlan``
    sending it on at that gap from the next beat, bounded as :data:`STREAM_TAIL_MIN_TICKS` says; None without a
    stream (or none he can pay)."""
    s = ctx.cache.get("his_stream")
    if not s:
        return None
    from bloonsim.analysis._core import SendOrder
    from bloonsim.decision.rushes import RushPlan
    from bloonsim.search.horizon import timing_knobs

    bs, gap, last = str(s[0]), max(1, int(s[1])), int(s[2])
    first = int(s[3]) if len(s) > 3 else last - 2 * gap
    try:
        cost = float(ctx.gd.send(bs).cost) * float(ctx.gd.rules.price_modifier)
    except Exception:  # noqa: BLE001 - an unknown set: no stream
        return None
    tail = min(STREAM_TAIL_MAX_TICKS, max(STREAM_TAIL_MIN_TICKS, last - first))
    end = min(last + tail, int(H) + STREAM_PAST_H_TICKS)
    o = getattr(ctx.obs, "opponent", None)
    cash = float(getattr(o, "cash", 0.0) or 0.0)
    inc = float(getattr(o, "income", 0.0) or 0.0)
    try:
        pay = max(1, int(timing_knobs()["payout_ticks"]))
    except Exception:  # noqa: BLE001 - a stand-in: one payout every 6 s
        pay = 360
    t = max(int(ctx.tick) + 1, last + gap)
    ticks: list[int] = []
    while t <= end and len(ticks) < 200:
        # his projected cash at t: the payouts up to t, minus every stream send so far and this one
        have = cash + inc * ((t - int(ctx.tick)) // pay) - cost * (len(ticks) + 1)
        if have < 0.0:
            break
        ticks.append(t)
        t += gap
    if not ticks:
        return None
    return RushPlan(sends=tuple(SendOrder(bs, camo=False, regrow=False) for _ in ticks), purchase_ticks=tuple(ticks),
                    wave_starts=tuple(ticks), wave_pops=tuple(x + 60 for x in ticks), first_spawn_tick=ticks[0],
                    boost_tick=None, composition=((bs, len(ticks)),), spacing="stream", boost="none", fraction=1.0,
                    level=0, cost=cost * len(ticks), eco=0.0, rbe=0, prior=0.0, tick0=int(ctx.tick),
                    tags=frozenset({"his_stream"}))


def future_death(outs: Sequence[Outcome], ctx: SearchContext, calib: Calibration) -> float:
    """Part 3: 1 - prod_k (1 - pd_k), pd_k = sum_i p_i x P(death | the ``p1f:<k>:<i>`` fork) + p_none_k x P(death |
    the no-rush ``p1f:<k>:n`` fork, the natural table) + p_drop_k x the worst of them (the survive table, as P1's
    death)."""
    ours0 = int(ctx.state.players[int(ctx.me)].lives)
    need = max(1, ours0 - lives_floor(ours0) + 1)
    drops = ctx.cache.get(("p1_future_drop", int(ctx.tick))) or {}
    by: dict[str, list[tuple[float, float]]] = {}
    for o in outs:
        if o.branch.kind != "p1f" or o.error or o.ours is None:
            continue
        f = max(0, ours0 - int(o.ours.lives))
        p = float(calib.p_real_ge("survive", int(ctx.round), getattr(o.branch.his_plan, "family", None), f, need))
        if o.truncated:
            ref = float(getattr(o.branch.his_plan, "rbe", 0) or 0) or max(1.0, float(o.ours.lives))
            p = min(1.0, p + 0.5 * min(1.0, float(o.rem_rbe) / max(1.0, ref)))
        k = o.branch.key.split(":")[1] if o.branch.key.count(":") >= 1 else o.branch.key
        by.setdefault(k, []).append((min(1.0, max(0.0, float(o.branch.weight))), p))
    surv = 1.0
    for k, rows in by.items():
        try:
            drop = float(drops.get(int(k), 0.0))
        except (TypeError, ValueError):
            drop = 0.0
        pd = sum(w * p for w, p in rows) + drop * max(p for _w, p in rows)
        surv *= 1.0 - min(1.0, pd)
    return 1.0 - surv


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

    t_start = time.perf_counter()
    workers = max(1, int(getattr(pool, "workers", 0) or 1))
    cap = tick_cap_for(ctx, len(jobs), workers, deadline, t_start)
    built: list[tuple[Candidate, Branch, Any, Any]] = []
    for c, b in jobs:
        key = f"{c.id}|{b.key}"
        if c.plan is not None and b.kind == "belief":
            fk = forker(him)
            ours = [(tick + int(o), a) for o, a in c.actions if not (_is_send(a) or _is_bloon_boost(a))]
            # his lives unbounded: the fork reads how far past (or short of) his lives the rush leaks (the excess)
            job = fk.plan_job(ours, c.plan, (), int(H), key, 0, me=me, policy=b.policy, unbounded=True,
                              tick_cap=cap)
        else:
            fk = forker(me)
            ours = [(tick + int(o), a) for o, a in c.actions]
            if c.plan is not None and not any(_is_send(a) for _, a in ours):
                ours += [(tick + o, a) for o, a in plan_actions(c.plan, ctx.state, me, gd, tick)]
            job = fk.plan_job(ours, b.his_plan, (), int(b.end_tick or H), key, 0, me=me,
                              policy=b.policy if b.his_plan is not None else None, tick_cap=cap)
        built.append((c, b, fk, job))
    # C: the batches are spread over the workers (the pool's default 48-job batch put a whole decision's forks of
    # one forker on ONE worker: serial, the wall overrun), the hold's jobs first
    n_all = max(1, len(built))
    per = max(1, -(-n_all // workers))
    for fk in forkers.values():
        s = fk.session()
        if getattr(pool, "workers", 0) and hasattr(s, "prefetch_batches"):
            s.prefetch_batches([j for _c, _b, f, j in built if f is fk], batch=per)
    _stamp(ctx, "batch_submit", t_start)
    t_wait = time.perf_counter()
    f_sum = [0.0, 0]  # the forks' own run ms and their count (the batch's overhead = its wall - f_sum / workers)
    out: dict[tuple[str, str], Outcome] = {}
    try:
        for c, b, fk, job in built:
            k = (c.id, b.key)
            if deadline is not None and time.perf_counter() > deadline:
                out[k] = Outcome(b, None, None, tick, 0, None, error="wall")
                continue
            try:
                t_f = time.perf_counter()
                rec = fk.fork(job)
                dt_ms = (time.perf_counter() - t_f) * 1000.0
                err = (rec.error or rec.note or "fork error") if rec.verdict == "error" else ""
                # the fork's own run time (the worker's measure; in-process the call itself): the rate excludes the
                # pool's queueing and transfer, which would shrink the cap of the next decision without bound
                ws = getattr(fk.session(), "walls", None)
                fs = ws.get(job.key) if isinstance(ws, dict) else None
                f_ms = float(fs) * 1000.0 if fs is not None else (None if getattr(pool, "workers", 0) else dt_ms)
                if not err and f_ms is not None and f_ms > 0:
                    _rate_q(ctx.round).append((int(rec.ticks) + int(rec.sub_ticks), f_ms))
                    f_sum[0] += f_ms
                    f_sum[1] += 1
            except ForkPoolError as e:
                rec, err = None, f"{e.kind}: {e.message}"
            except Exception as e:  # noqa: BLE001 - one failed fork marks its branch, not the decision
                rec, err = None, f"{type(e).__name__}: {e}"
            if rec is None or err or rec.ours is None or rec.his is None:
                out[k] = Outcome(b, None, None, tick, 0, None, error=err or "fork error")
                continue
            out[k] = Outcome(b, rec.ours, rec.his, int(rec.end_tick), int(rec.ticks) + int(rec.sub_ticks),
                             rec.leak_tick, excess=getattr(rec, "excess", None),
                             death_frac=getattr(rec, "death_frac", None),
                             truncated=bool(getattr(rec, "truncated", False)),
                             rem_rbe=float(getattr(rec, "rem_rbe", 0.0) or 0.0),
                             last_leak_tick=getattr(rec, "last_leak_tick", None))
    finally:
        for fk in forkers.values():
            fk.close()
        _stamp(ctx, "batch_wait", t_wait)
        if getattr(pool, "workers", 0) and f_sum[1]:
            # Part 3 (the r33+ overrun): the batch's wall beyond its forks' own run time (the state's transfer to
            # the workers, their setup, the queueing): the next decision's tick cap leaves it out of the wall
            wall_ms = (time.perf_counter() - t_start) * 1000.0
            _over_q(ctx.round).append(max(0.0, wall_ms - f_sum[0] / float(workers)))
    return out


def _stamp(ctx: Any, stage: str, since: float) -> None:
    """Add the wall since ``since`` (perf_counter) to ``ctx.cache["wall_split"][stage]`` (the decision record's
    per-stage split: generate / p1_rushes / branches / batch_submit / batch_wait / verdict / root)."""
    try:
        ws = ctx.cache.setdefault("wall_split", {})
        ws[stage] = round(float(ws.get(stage, 0.0)) + (time.perf_counter() - float(since)), 4)
    except Exception:  # noqa: BLE001 - a stand-in context
        pass


# ------------------------------------------------------------------------------------------------------------------
# the wall's tick cap (proof_fixes2 C)
# ------------------------------------------------------------------------------------------------------------------

#: per 5-round band, the last RATE_N forks' (ticks, the fork's own run ms): the measured ticks per core-ms (a late
#: game rate must not cap an early-game decision)
RATE_N = 20
_RATES: dict[int, deque] = {}


def _rate_q(rnd: int) -> deque:
    return _RATES.setdefault(max(0, int(rnd)) // 5, deque(maxlen=RATE_N))


#: per 5-round band, the last batches' overhead ms (wall - the forks' own run ms / workers)
_OVER: dict[int, deque] = {}


def _over_q(rnd: int) -> deque:
    return _OVER.setdefault(max(0, int(rnd)) // 5, deque(maxlen=RATE_N))


def overhead_ms(rnd: int) -> float:
    """The p50 of the band's last batch overheads (0 before any): a fork batch's fixed wall beyond its forks."""
    q = sorted(_over_q(rnd))
    return float(q[len(q) // 2]) if q else 0.0
#: a fork's tick cap never below this (a cap that cuts every fork at once reads nothing)
MIN_CAP_TICKS = 120


def ticks_per_ms(rnd: int) -> float:
    """The forks' ticks per core-ms: the last :data:`RATE_N` forks' measured rate (from 5 forks), else the
    PERFORMANCE start values (r20 ~150, r30 ~50, linear between, 150 below r20)."""
    q = _rate_q(rnd)
    if len(q) >= 5:
        t = sum(a for a, _ in q)
        ms = sum(b for _, b in q)
        if ms > 0:
            return max(0.5, t / ms)
    r = int(rnd)
    return 150.0 if r <= 20 else (50.0 if r >= 30 else 150.0 - (r - 20) * 10.0)


def tick_cap_for(ctx: SearchContext, n: int, workers: int, deadline: float | None, now: float) -> int | None:
    """A fork's tick cap from the remaining wall (C): remaining ms x :func:`ticks_per_ms` x the pool's share
    (``workers / max(n, workers)``: n forks over the workers); None when it cannot bind (no deadline, or more than
    the longest fork, ``horizon_max_ticks``), at least :data:`MIN_CAP_TICKS`."""
    if deadline is None:
        return None
    from bloonsim.search.horizon import timing_knobs

    rem_ms = max(0.0, (float(deadline) - float(now)) * 1000.0 - overhead_ms(int(ctx.round)))
    cap = int(rem_ms * ticks_per_ms(int(ctx.round)) * float(workers) / float(max(int(n), int(workers), 1)))
    if cap >= int(timing_knobs()["horizon_max_ticks"]):
        return None
    return max(MIN_CAP_TICKS, cap)


# ------------------------------------------------------------------------------------------------------------------
# verdicts
# ------------------------------------------------------------------------------------------------------------------

def _lives_now(ctx: SearchContext) -> tuple[int, int]:
    me = int(ctx.me)
    return int(ctx.state.players[me].lives), int(ctx.state.players[1 - me].lives)


def defender_family(ctx: SearchContext) -> str | None:
    """[overkill ENGINE] His strongest non-eco tower's type (the most invested: base + the bought tiers), the key of
    the calibration's per-defender-family kill row; cached per decision tick."""
    k = ("defender_family", int(ctx.tick))
    if k in ctx.cache:
        return ctx.cache[k]
    best, fam = -1.0, None
    try:
        from bloonsim.data.upgrades import tiers_of
        from bloonsim.decision.reactions import ECO_TOWERS

        gd = ctx.gd
        for t in ctx.state.sides[1 - int(ctx.me)].towers.values():
            td = gd.towers.get(t.type_name)
            if getattr(t, "kind", "tower") != "tower" or td is None or t.type_name in ECO_TOWERS:
                continue
            p = tiers_of(tuple(t.upgrade_seq))
            v = float(td.base_cost) + sum(sum(float(x) for x in (td.upgrade_prices[q] if q < len(td.upgrade_prices)
                                                                 else ())[: p[q]]) for q in (0, 1))
            if v > best:
                best, fam = v, str(t.type_name)
    except Exception:  # noqa: BLE001 - a stand-in state: no family row
        fam = None
    ctx.cache[k] = fam
    return fam


def kill_probs(c: Candidate, outs: Sequence[Outcome], ctx: SearchContext, calib: Calibration) \
        -> list[tuple[float, float]]:
    """(branch weight, P(his real death | the branch fork's excess bin): ``calib.p_kill``, his strongest tower's
    family row when the table holds one) of an attack candidate's valid belief outcomes; [] for any other
    candidate."""
    if c.plan is None:
        return []
    his0 = _lives_now(ctx)[1]
    fam = getattr(c.plan, "family", None)
    dfam = defender_family(ctx)
    return [(float(o.branch.weight), calib.p_kill(int(ctx.round), excess_of(o, his0), his_lives=his0, family=fam,
                                                  defender_family=dfam))
            for o in outs if not o.error and o.branch.kind == "belief" and o.his is not None]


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
    for o in valid:
        fam = getattr(o.branch.his_plan, "family", None) if o.branch.kind == "p1" else "natural"
        f = max(0, ours0 - int(o.ours.lives))
        p90s.append(calib.interval("survive", rnd, fam, f)[1])
        p50s.append(calib.p50("survive", rnd, fam, f))
        povers.append(calib.p_real_ge("survive", rnd, fam, f, tol + 1))
    leak90 = float(max(p90s))  # the pro p75 tolerance stays a diagnostic (p_over_tol): leaks are priced in V
    kills = kill_probs(c, valid, ctx, calib)
    if kills:
        tw = sum(w for w, _ in kills) or 1.0
        p_ev = sum(w * p for w, p in kills) / tw
        p_min = min(p for _, p in kills)
    else:
        p_ev = p_min = 0.0
    if kills and not any(net_lost(o, his0, ctx) > 0 for o in valid if o.branch.kind == "belief" and o.his is not None):
        # arena_20261107T000608Z (owner: "spamming blacks when they arent leaking at all"): a send no belief branch
        # drains a life from kills nothing (the table's floor bin read 0.032 for 28 Blacks he absorbed at 150 lives)
        p_ev = p_min = 0.0
    if kills:
        # step 3 (2026-11-09): when every belief branch kills, the rush-level table P(kill | all branches kill,
        # smallest excess, band, his strongest tower) replaces the per-branch mean (a branch-level bin pools the
        # rushes some of whose branches survive)
        bel = [o for o in outs if o.branch.kind == "belief"]
        ok = [o for o in bel if not o.error and o.his is not None]
        if ok and len(ok) == len(bel):
            mins = min(excess_of(o, his0) for o in ok)
            if mins >= 0:
                pa = calib.p_kill_all(rnd, mins, defender_family(ctx))
                if pa is not None:
                    p_ev = float(pa)
    # P3 drain-and-kill (PLAN §2 P3, 2026-11-08): (a) every modelled belief branch (types x latency draws, the p_inf
    # q 0.1 draws included) leaves his lives <= 0 at H, (b) the calibrated P(kill) (the belief-weighted mean of the
    # band row with the defender-family discount) >= P3_MIN, (c) EV > 0
    atk = attack_ev(c, outs, ctx, calib, p_ev) if kills else {}
    # 2026-11-07 (P3 never fired: "not every belief branch kills" in 1,420 decisions): P3 = the belief-weighted
    # calibrated P(kill) >= p3_min AND EV > 0 (the root adds P1 of the position after the send); every branch killing
    # is a logged flag only (``all_kill``)
    p3_ok = bool(kills) and p_ev >= p3_min(ctx) and float(atk.get("ev", 0.0)) > 0.0
    p_death, rows = death_prob(valid, ctx, calib, attack=c.plan is not None)
    p1_ok = p_death <= P1_MAX_DEATH + 1e-12
    v = Verdict(p_over_tol=float(max(povers)), leak_p50=float(max(p50s)), leak_p90=leak90, p_kill_ev=p_ev,
                p_kill_min=p_min, p_death=p_death, p1_rows=rows, p_death_future=future_death(valid, ctx, calib),
                **atk)
    return v, p1_ok, P1_MAX_DEATH - p_death, p3_ok


def start_reads(ctx: SearchContext) -> tuple[Any, Any]:
    """(our, his) ``value.features_at`` at the decision state (cached per tick); (None, None) on a stand-in state."""
    k = ("start_reads", int(ctx.tick))
    if k in ctx.cache:
        return ctx.cache[k]
    from bloonsim.search.value import features_at

    try:
        out = (features_at(ctx.state, int(ctx.me), ctx.gd), features_at(ctx.state, 1 - int(ctx.me), ctx.gd))
    except Exception:  # noqa: BLE001 - a stand-in state (tests): no start reading, the dollar terms read 0
        out = (None, None)
    ctx.cache[k] = out
    return out


#: P3 step 1: an attack's forced dollars (his net spend + the sale share) are capped at this many times the send's cost
FORCED_CAP_X = 3.0
#: P2 pressure: a send that does not kill ranks only at an EV above this (V's scale)
PRESSURE_MIN_EV = 0.02


def hold_his_spend(outs: Sequence[Outcome], ctx: SearchContext) -> float:
    """His non-eco towers' invested-dollar growth in the hold's no-rush forks (the belief / natural branches, end H),
    weight-averaged; 0 without a start reading or a read fork."""
    _o0, h0 = start_reads(ctx)
    bel = [o for o in outs if o is not None and o.branch.kind == "belief" and not o.error and o.his is not None]
    if h0 is None or not bel:
        return 0.0
    tw = sum(max(0.0, float(o.branch.weight)) for o in bel) or 1.0
    return float(sum(max(0.0, float(o.branch.weight)) / tw
                     * max(0.0, float(getattr(o.his, "def_value", 0.0)) - float(h0.def_value)) for o in bel))


def hold_his_lost(outs: Sequence[Outcome], ctx: SearchContext) -> float:
    """His lives lost in the hold's no-send forks (the 'none' / belief branches: no send of ours), weight-averaged; 0
    without a read fork."""
    his0 = _lives_now(ctx)[1]
    rows = [o for o in outs if o is not None and not o.error and o.his is not None
            and (o.branch.kind == "belief" or o.branch.key == "none")]
    if not rows:
        return 0.0
    tw = sum(max(0.0, float(o.branch.weight)) for o in rows) or 1.0
    return float(sum(max(0.0, float(o.branch.weight)) / tw * his_lost(o, his0) for o in rows))


def net_lost(o: Any, his0: int, ctx: Any) -> float:
    """His lives a send's fork takes beyond the hold's no-send forks (``hold_his_lost``; 2026-11-07,
    arena_20261107T014730Z "the strangest zebra sending behavior ... it wasn't killing him": the hold forks read him
    losing 21-70 lives to his own rounds, every Zebra send was credited those lives)."""
    base = float(getattr(ctx, "cache", {}).get(("hold_his_lost", int(getattr(ctx, "tick", 0))), 0.0) or 0.0)
    return max(0.0, float(his_lost(o, his0)) - base)


def attack_ev(c: Candidate, outs: Sequence[Outcome], ctx: SearchContext, calib: Calibration, p_kill: float) \
        -> dict[str, Any]:
    """P3's drain-and-kill terms of an attack candidate (PLAN §2 P3): ``all_kill`` = every belief branch of the
    candidate was forked (no error) and its excess >= 0 (his lives <= 0 at H); EV = P(kill) x :data:`WIN_VALUE` +
    (1 - P(kill)) x V(his forced spend + :data:`FORCED_SALE_SHARE` x his forced sales - our send cost - our eco
    penalty), the dollars on V's scale by ``value.dollars_to_v``. Forced spend = the growth of his non-eco towers'
    invested dollars over the fork, forced sales = the drop of his eco towers' sell-back (belief-weighted means);
    the eco penalty = the income the sends lose (``plan.eco`` < 0) x the payouts left (``value.remaining``)."""
    from bloonsim.search.value import dollars_to_v, remaining

    bel_all = [o for o in outs if o.branch.kind == "belief"]
    bel = [o for o in bel_all if not o.error and o.his is not None]
    his0 = _lives_now(ctx)[1]
    all_kill = bool(bel) and len(bel) == len(bel_all) and all(excess_of(o, his0) >= 0 for o in bel)
    _o0, h0 = start_reads(ctx)
    tw = sum(max(0.0, float(o.branch.weight)) for o in bel) or 1.0
    spend = sales = drained = 0.0
    for o in bel:
        drained += max(0.0, float(o.branch.weight)) / tw * net_lost(o, his0, ctx)
    if h0 is not None:
        for o in bel:
            if net_lost(o, his0, ctx) <= 0:
                # arena_20261107T000608Z: a branch where he leaks nothing forced nothing (the type script's
                # reaction spend under 28 Blacks he absorbed at 150 lives made the send EV +0.23)
                continue
            w = max(0.0, float(o.branch.weight)) / tw
            spend += w * max(0.0, float(getattr(o.his, "def_value", 0.0)) - float(h0.def_value))
            sales += w * max(0.0, float(h0.sell) - float(getattr(o.his, "sell", h0.sell)))
    cost = float(getattr(c.plan, "cost", c.cost) or c.cost)
    eco = float(getattr(c.plan, "eco", 0.0) or 0.0)
    penalty = 0.0
    if eco < 0.0:
        try:
            penalty = -eco * float(remaining(int(ctx.round), ctx.gd)[1])
        except Exception:  # noqa: BLE001 - no rounds table: one payout
            penalty = -eco
    # step 1 (2026-11-09): forced = his spend under the send - his spend in the hold fork over the same window, the
    # forced dollars capped at FORCED_CAP_X x the send's cost (the type script's whole-cash burst at any send made a
    # single Blue group EV-positive)
    gross = spend
    spend = max(0.0, spend - float(ctx.cache.get(("hold_his_spend", int(ctx.tick)), 0.0) or 0.0))
    forced = min(spend + FORCED_SALE_SHARE * sales, FORCED_CAP_X * max(0.0, cost))
    # the drain (arena_20261107T000608Z, "you cant win if you dont rush"): his lives the send takes, at V's price of a
    # life (value.LIFE_VALUE dollars), belief-weighted
    from bloonsim.search.value import LIFE_VALUE

    drain = float(LIFE_VALUE) * drained
    dollars = forced + drain - cost - penalty
    try:
        dv = dollars_to_v(dollars, int(ctx.round), ctx.gd)
    except Exception:  # noqa: BLE001 - a stand-in game data: the linear default's floor
        from bloonsim.search.value import E_REF_FLOOR

        dv = dollars / E_REF_FLOOR
    pk = max(0.0, min(1.0, float(p_kill)))
    ev = pk * WIN_VALUE + (1.0 - pk) * dv
    return {"all_kill": all_kill, "ev": float(ev), "forced_spend": float(spend), "forced_sales": float(sales),
            "send_cost": cost, "eco_penalty": float(penalty), "gross_spend": float(gross), "drain": float(drain)}


def lives_floor(lives: int) -> int:
    """LIVES_FLOOR = max(25, 0.2 x lives) (proof_fixes2 B); at 50 lives or fewer half the lives (a floor at or above
    the lives would make every leak a death), at least 1."""
    L = int(lives)
    f = max(25.0, 0.2 * L)
    if f >= 0.5 * L:
        f = 0.5 * L
    return max(1, int(f))


def natural_death(valid: Sequence[Outcome], ctx: SearchContext, calib: Calibration) -> float | None:
    """P(death | no rush) of a candidate's belief forks on OUR field (the natural rounds, the ``natural`` survive
    table); None without one."""
    ours0 = int(ctx.state.players[int(ctx.me)].lives)
    need = max(1, ours0 - lives_floor(ours0) + 1)
    nat = []
    for o in valid:
        if o.branch.kind != "belief" or o.error or o.ours is None:
            continue
        f = max(0, ours0 - int(o.ours.lives))
        p = float(calib.p_real_ge("survive", int(ctx.round), "natural", f, need))
        if o.truncated:
            p = min(1.0, p + 0.5 * min(1.0, float(o.rem_rbe) / max(1.0, float(o.ours.lives))))
        nat.append((max(0.0, float(o.branch.weight)), p))
    if not nat:
        return None
    tw = sum(w for w, _ in nat)
    return (sum(w * p for w, p in nat) / tw) if tw > 0 else max(p for _, p in nat)


def death_prob(valid: Sequence[Outcome], ctx: SearchContext, calib: Calibration, *, attack: bool = False) \
        -> tuple[float, tuple[tuple[str, float, float], ...]]:
    """P1's death probability (proof_fixes2 B): ``sum_i p_i x P(death_i) + p_none x P(death | no rush) + p_drop x
    max_i P(death_i)``; P(death) of a fork = P(real lives at H < :func:`lives_floor` | the fork's leak bin) (the
    calibrated survive table of the rush's family, ``natural`` for the no-rush branches = the belief branches); a
    rush read at several checkpoints takes its worst; a rush whose fork failed counts 1; a fork the wall's tick cap cut
    (``truncated``) adds 0.5 x the RBE still on our field / the rush's RBE (natural: / our lives then), capped at 1.
    ``ctx.cache["p1_dist"]`` holds p_none / p_drop / the rushes (``evaluate``); without it p_none = 1 - sum p_i.
    Returns (p, the rushes' (key, p_i, P(death_i)) by p_i)."""
    ours0 = int(ctx.state.players[int(ctx.me)].lives)
    rnd = int(ctx.round)
    need = max(1, ours0 - lives_floor(ours0) + 1)  # a real leak of at least this leaves fewer than the floor

    def pd(o: Outcome, fam: str | None) -> float:
        f = max(0, ours0 - int(o.ours.lives))
        p = float(calib.p_real_ge("survive", rnd, fam, f, need))
        if o.truncated:
            ref = float(getattr(o.branch.his_plan, "rbe", 0) or 0) or max(1.0, float(o.ours.lives))
            p = min(1.0, p + 0.5 * min(1.0, float(o.rem_rbe) / max(1.0, ref)))
        return p

    dist = ctx.cache.get("p1_dist") or {}
    by: dict[str, list[float]] = {}
    pi: dict[str, float] = {}
    for o in valid:
        if o.branch.kind != "p1":
            continue
        k = o.branch.key.split("@")[0]
        by.setdefault(k, []).append(pd(o, getattr(o.branch.his_plan, "family", None)))
        pi[k] = float(o.branch.weight)
    for k, p in (dist.get("keys") or {}).items():  # a rush whose every fork failed: counted as a death
        if k not in by:
            by[k], pi[k] = [1.0], float(p)
    rows = tuple(sorted(((k, pi[k], max(v)) for k, v in by.items()), key=lambda r: (-r[1], r[0])))
    nat = [(max(0.0, float(o.branch.weight)), pd(o, "natural")) for o in valid if o.branch.kind == "belief"]
    tw = sum(w for w, _ in nat)
    p_nat = (sum(w * p for w, p in nat) / tw) if tw > 0 else (max(p for _, p in nat) if nat else 0.0)
    if attack:
        # 2026-11-09 (g9 park r13): an attack's belief forks run on HIS field, where our lives never move, so its
        # no-rush death read 0 and the lethal pick sent rushes while the natural rounds killed us (P(death) 0.06 vs
        # the hold's 0.37 on the same board): the no-rush mass reads the hold's natural rounds
        p_nat = float(ctx.cache.get(("hold_p_nat", int(ctx.tick)), p_nat) or 0.0)
    p_none = float(dist["p_none"]) if "p_none" in dist else max(0.0, 1.0 - sum(p for _k, p, _d in rows))
    p_drop = float(dist.get("p_drop", 0.0) or 0.0)
    worst = max([d for _k, _p, d in rows] + [p_nat])
    tot = sum(p * d for _k, p, d in rows) + p_none * p_nat + p_drop * worst
    return min(1.0, float(tot)), rows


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
             p_inf: float, calib: Calibration | None = None) -> tuple[float, float, VComponents]:
    """(V = E_belief[V], score, components) over the belief branches."""
    bel = [o for o in outs if not o.error and o.branch.kind == "belief"]
    if not bel:
        return 0.0, 0.0, ZERO
    worst = [o.branch.key for o in bel if o.branch.key.endswith("@q0.1")] or None
    sold = _defence_sold(c, ctx)
    ev, vw, comp = expected(bel, round_h, ctx.gd, sold_defence=sold, worst_keys=worst)
    if c.plan is not None and calib is not None:
        # a pressure send's EV reads the same kill table (A): per branch p_kill x 1 (a kill wins) + (1 - p_kill) x V
        from bloonsim.search.value import value
        his0 = _lives_now(ctx)[1]
        rows = []
        for o in bel:
            pk = calib.p_kill(int(ctx.round), excess_of(o, his0), his_lives=his0,
                              family=getattr(c.plan, "family", None), defender_family=defender_family(ctx))
            v = 0.0 if getattr(o.ours, "dead", False) else value(o.ours, o.his, round_h, ctx.gd, sold_defence=sold)[0]
            rows.append((max(0.0, float(o.branch.weight)), pk + (1.0 - pk) * v, o.branch.key))
        tw = sum(w for w, _v, _k in rows) or 1.0
        ev = sum(w * v for w, v, _k in rows) / tw
        pool = [v for _w, v, k in rows if worst is None or k in set(worst)] or [v for _w, v, _k in rows]
        vw = min(pool)
    p = p_inf_of(c, ctx, p_inf)
    # Part 3: a candidate that leaves us one rush from death at the next payouts pays for it
    pdf = future_death(outs, ctx, calib) if calib is not None else 0.0
    return ev, (1.0 - p) * ev + p * vw - DEATH_COST * pdf, comp


# ------------------------------------------------------------------------------------------------------------------
# the API
# ------------------------------------------------------------------------------------------------------------------

#: the attack fork reserve (2026-11-07): from this round, ATTACK_TOP attacks hold this share of the fork budget
ATTACK_RESERVE_ROUND = 8
ATTACK_RESERVE = 0.25
ATTACK_TOP = 3


def top_attacks(cands: Sequence[Candidate], order: Sequence[int], n: int = ATTACK_TOP) -> list[int]:
    """The indices of the ``n`` attack candidates the fork reserve covers: the pro templates (``origin
    "pro_template"``) first, then the highest RBE per dollar, the cheaper on a tie."""
    def key(i: int) -> tuple:
        c = cands[i]
        rbe = float(getattr(c.plan, "rbe", 0) or 0)
        cost = max(1.0, float(c.cost))
        return (0 if c.origin == "pro_template" else 1, -rbe / cost, cost, c.id)

    atk = [i for i in order if cands[i].kind == "attack" and cands[i].plan is not None]
    return sorted(atk, key=key)[: max(0, int(n))]


def evaluate(cands: list[Candidate], ctx: SearchContext, belief: Any, pool: Any, budget: Budget, *, types: Any,
             calib: Calibration, priors: Priors | None, p_inf: float = P_INF_LOW, p1: Any = "auto",
             horizon_tick: int | None = None, started: float | None = None) -> list[Evaluation]:
    """Every candidate's :class:`Evaluation`, in the order of ``cands`` (module docstring). ``p1`` = his P1 rushes
    ("auto": :func:`p1_rushes`, the plausible families with their probabilities and the no-rush rest; a plan: that
    rush at p 1; None: no rush, p_none 1); ``horizon_tick`` overrides :func:`horizon`; ``started`` (perf_counter):
    the wall counts from there (the decision's start), else from this call."""
    w0 = time.perf_counter() if started is None else float(started)
    H = int(horizon_tick) if horizon_tick is not None else horizon(ctx.state, ctx.me, ctx.gd, ctx.tick)
    t_p1 = time.perf_counter()
    future: list = []
    # step 2: FUTURE_RESERVE of the fork budget for the future-death forks of the hold + the first FUTURE_TOP economy
    # candidates (each forks |FUTURE_PAYOUTS| x n_fut rushes: as many plausible families as the reserve holds)
    n_tgt = 1 + min(FUTURE_TOP, sum(1 for c in cands if c.kind == "economy")) \
        + min(FUTURE_TOP, sum(1 for c in cands if is_fix(c)))
    reserve = int(math.ceil(FUTURE_RESERVE * int(budget.forks)))
    # per payout: the no-rush fork + n_fut rush families
    n_fut = max(1, min(P1_MAX_RUSHES, reserve // max(1, n_tgt * len(FUTURE_PAYOUTS)) - 1))
    if isinstance(p1, str) and p1 == "auto":
        rushes, info = p1_rushes(ctx)
        future = future_rushes(ctx, H, n_fut)
    elif p1 is None:
        rushes, info = [], {"p_none": 1.0, "p_drop": 0.0}
    else:
        rushes, info = [(p1, 1.0)], {"p_none": 0.0, "p_drop": 0.0}
    ctx.cache["p1_rush"] = rushes[0][0] if rushes else None
    ctx.cache["p1_dist"] = {"p_none": float(info.get("p_none", 0.0)), "p_drop": float(info.get("p_drop", 0.0)),
                            "keys": {f"p1:{i}": float(p) for i, (_r, p) in enumerate(rushes)}}
    ctx.cache["horizon"] = H
    try:
        ctx.cache["stream_plan"] = stream_plan(ctx, H)
    except Exception as e:  # noqa: BLE001 - no stream this decision (logged)
        ctx.notes.append(f"his stream: {type(e).__name__}: {e}")
        ctx.cache["stream_plan"] = None
    fr = ctx.cache.get("p1_future_rounds") or {}
    ctx.cache["p1_future"] = [[k, getattr(r, "key", None), round(m, 4),
                               fr.get(int(k.split(":")[1]), int(ctx.round))
                               if k.count(":") >= 2 and k.split(":")[1].isdigit() else None]
                              for k, r, m, _e in future]
    _stamp(ctx, "p1_rushes", t_p1)
    t_br = time.perf_counter()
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
    # the candidates' own forks stop short of the reserve (the hold always forks)
    main_cap = int(budget.forks) - (reserve if future else 0)
    # 2026-11-07 (every pro-round attack read "unread: budget"): from round ATTACK_RESERVE_ROUND the top
    # ATTACK_TOP attack candidates (the pro templates first, then the most RBE per dollar) hold ATTACK_RESERVE of the
    # forks; the other candidates stop short of it, the top attacks fork first after the hold
    top_atk = top_attacks(cands, order) if int(ctx.round) >= ATTACK_RESERVE_ROUND else []
    atk_res = int(math.ceil(ATTACK_RESERVE * int(budget.forks))) if top_atk else 0
    if top_atk:
        ctx.cache["attack_reserve"] = {"forks": atk_res, "top": [cands[i].id for i in top_atk]}
    rest = [i for i in order if i not in top_atk]
    for i in rest + top_atk:
        c = cands[i]
        hit = ctx.cache.get(("eval", sig, c.id)) if sig is not None else None
        if hit is not None and int(ctx.tick) - int(hit[0]) <= period * 10:
            cached[i] = replace(hit[1], cached=True)
            continue
        bs = branches_for(c, ctx, belief, types, p1_rushes=rushes, seed=int(ctx.seed), priors=priors,
                          per_candidate=int(budget.per_candidate))
        cap_i = main_cap if i in top_atk else main_cap - atk_res
        if used + len(bs) > cap_i and c.kind != "hold":
            flags[i] = ("budget",)
            continue
        plan[i] = bs
        used += len(bs)
    if top_atk:  # the fork jobs: the hold, the reserved attacks, then the rest (the wall cuts the tail)
        order = [i for i in order if cands[i].kind == "hold"] + top_atk + [
            i for i in order if cands[i].kind != "hold" and i not in top_atk]
    # step 2: the future-payout rushes fork first on the reserve for the hold and the first FUTURE_TOP economy
    # candidates, then on the forks left for the other economy candidates
    if future:
        fb = future_branches(ctx, types, priors, future)
        econ = [i for i in order if i in plan and cands[i].kind in FUTURE_KINDS]
        fixes = [i for i in order if i in plan and is_fix(cands[i])]
        # 2026-11-09: the first FUTURE_TOP tower answers (tiers / new tower / compounds) fork it on the reserve too
        tops = [i for i in order if i in plan and cands[i].kind == "hold"] + econ[:FUTURE_TOP] + fixes[:FUTURE_TOP]
        for i in tops + econ[FUTURE_TOP:]:
            if used + len(fb) <= int(budget.forks):
                plan[i] = list(plan[i]) + fb
                used += len(fb)
        ctx.cache["future_forked"] = sorted(set(ctx.cache.get("future_forked") or ()) | {
            cands[i].id for i in tops + econ[FUTURE_TOP:] if any(b.kind == "p1f" for b in plan[i])})
    jobs = [(cands[i], b) for i in order if i in plan for b in plan[i]]
    _stamp(ctx, "branches", t_br)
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
    t_v = time.perf_counter()
    # P3 step 1 (2026-11-09): his spend in the no-send (hold) fork over the same window, netted out of an attack's
    # forced spend (his own build-up is not forced by our send)
    for i in order:
        if cands[i].kind == "hold":
            h_outs = cached[i].outcomes if i in cached else tuple(
                res.get((cands[i].id, b.key)) or Outcome(b, None, None, int(ctx.tick), 0, None, error="missing")
                for b in plan.get(i, ()))
            ctx.cache[("hold_his_spend", int(ctx.tick))] = hold_his_spend(h_outs, ctx)
            ctx.cache[("hold_his_lost", int(ctx.tick))] = hold_his_lost(h_outs, ctx)
            pn = natural_death([o for o in h_outs if o is not None and not o.error], ctx, calib)
            if pn is not None:
                ctx.cache[("hold_p_nat", int(ctx.tick))] = float(pn)
            break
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
        V, score, comp = score_of(c, outs, ctx, round_h, p_inf=p_inf, calib=calib)
        e = Evaluation(candidate=c, outcomes=outs, p1_ok=p1_ok, p1_margin=margin, p3_ok=p3_ok, verdict=v, V=V,
                       score=score, components=comp, forks=sum(1 for o in outs if o.error != "wall"),
                       flags=tuple(fl))
        out[i] = e
        if sig is not None and not ({"wall", "unread"} & set(fl)):
            ctx.cache[("eval", sig, c.id)] = (int(ctx.tick), e)
    hold = next((out[i] for i in out if cands[i].kind == "hold"), None)
    # 2026-11-07 (g3 yellow_brick r4: ~30 targeting flips in a row while lives drained; every targeting / power /
    # ability candidate read future-death 0.0 for want of future forks, the hold 0.03-0.84): a targeting, power,
    # ability or cycle candidate without a read future fork carries the hold's future death (economy and tower
    # answers keep their own forks)
    if hold is not None and any(o.branch.kind == "p1f" and not o.error for o in hold.outcomes):
        h_pdf = float(hold.verdict.p_death_future)
        for i, e in list(out.items()):
            if not inherits_hold_future(e.candidate) or any(o.branch.kind == "p1f" and not o.error
                                                           for o in e.outcomes):
                continue
            d = h_pdf - float(e.verdict.p_death_future)
            if d > 0.0:
                out[i] = replace(e, verdict=replace(e.verdict, p_death_future=h_pdf), score=float(e.score)
                                 - DEATH_COST * d, flags=tuple(e.flags) + ("pdf:hold",))
    # 2026-11-07 (owner: "no overall vision game plan for defence"): with no threat (the hold's future death <= 0.02,
    # no rush on our field) a plan candidate (candidates.defence_plan) gains the pro-curve gap it closes on V's scale
    plan = ctx.cache.get("plan_bonus") or {}
    if plan and hold is not None and float(hold.verdict.p_death_future) <= 0.02 and not ctx.cache.get("rush_on_field"):
        # 2026-11-07 (the g1 / g3 attribution: the plan term on lost g1 r10's win and g3's lives): the bonus never
        # exceeds the best economy candidate's own V gain over the hold (the farms keep priority)
        econ_gain = max([float(e.V) - float(hold.V) for e in out.values() if e.candidate.kind == "economy"] or [0.0])
        for i, e in list(out.items()):
            b = min(float(plan.get(e.candidate.id, 0.0) or 0.0), max(0.0, econ_gain))
            if b > 0.0 and e.p1_ok:
                out[i] = replace(e, score=float(e.score) + b, flags=tuple(e.flags) + ("plan",))
    if hold is not None and not ({"wall", "unread"} & set(hold.flags)):
        ctx.cache[("hold_score", int(ctx.tick))] = float(hold.score)
    h_score = ctx.cache.get(("hold_score", int(ctx.tick)))
    if h_score is not None:
        # P3 drain-and-kill: an attack (a kill or a pressure send) ranks at the hold's score + its EV (the EV is the
        # gain of sending over holding, on V's scale)
        for i, e in list(out.items()):
            if e.candidate.kind == "attack" and e.candidate.plan is not None and not ({"wall", "unread"} & set(e.flags)):
                out[i] = replace(e, score=float(h_score) + float(e.verdict.ev))
    for i, fl in flags.items():
        c = cands[i]
        if hold is not None:
            out[i] = replace(hold, candidate=c, forks=0, cached=False, flags=fl + tuple(hold.flags))
        else:
            out[i] = Evaluation(c, (), False, 0.0, False, NO_VERDICT, 0.0, 0.0, ZERO, 0, flags=fl)
    for i, e in list(out.items()):
        if "wall" in e.flags and hold is not None and e.candidate.kind != "hold":
            out[i] = replace(hold, candidate=e.candidate, forks=e.forks, flags=e.flags)
    _stamp(ctx, "verdict", t_v)
    ctx.cache["eval_wall_s"] = time.perf_counter() - w0
    return [out[i] for i in range(len(cands)) if i in out]


__all__ = ["Branch", "Budget", "Evaluation", "Outcome", "P1_MAX_DEATH", "P3_MIN", "Verdict", "WIN_VALUE", "attack_ev",
           "branches_for",
           "death_prob", "evaluate", "fork_batch", "horizon", "lives_floor", "p1_rush", "p1_rushes",
           "tick_cap_for", "ticks_per_ms", "tolerance", "verdict_of"]
