"""The root (docs/SPEC.md §2.5, PLAN §3E): one decision = generate, evaluate, then

1. drop every candidate that fails P1 (or was not read: ``budget`` / ``wall`` / ``unread``); when none passes,
   regenerate with ``lethal=True`` (sells of every farm tier, deeper chains, compounds; the deadline = the hold's
   earliest P1 leak tick minus ``enact_ticks``) and choose the lowest P1 death probability (``Verdict.p_death`` =
   sum_i p_i x P(death_i), then the fewest calibrated expected lives lost; ``how="lethal"``); the regeneration forks only the unseen candidates within what is left of
   :data:`LETHAL_BUDGET_X` x the decision budget (forks and wall), the best so far chosen when it is cut
   (``Decision.flags`` ``lethal:no_budget`` / ``lethal:wall`` / ``lethal:budget``);
2. a P1-passing attack candidate with ``p3_ok`` (drain-and-kill: the belief-weighted calibrated P(kill) >=
   ``evaluate.p3_min`` (0.5; 0.4 with 1-2 defender types); EV > 0; every branch killing is a logged flag) is sent
   now, the best EV such, with its boost schedule
   (``how="p3"``);
3. otherwise the best ``score`` among the P1-passing candidates; attack candidates (pressure sends) enter with score
   = the hold's + their EV, only when EV > ``PRESSURE_MIN_EV`` (0.02), and never when they sell farms (``inv.pressure_sell``); candidates
   within :data:`V_BAND` of the best are mixed by regret matching (``how="p2:mixed"``);
4. five invariants, each refusal logged: ``inv.farm`` (a non-farm placement while below the pro farm curve, unless
   every P1-passing candidate places one), ``inv.moab_cash`` (a MOAB-class send above free cash), ``inv.churn``
   (sell type X and place X within 12 px within ``churn_ticks``; the sell-rebuy cycles exempt), ``inv.power`` (a
   power while a free targeting change passes P1 with no worse leak, or, outside the lethal state, while a
   candidate without a power keeps as many lives in P1's forks at no higher death probability: a use is scarce and
   V does not price it), ``inv.e`` (a new non-farm tower while an upgrade of a standing tower keeps as many lives at
   no higher death probability).

The chosen candidate's transaction holds only its committed rows (:func:`committed`: a kill's whole burst, else the
rows due within the enact latency + :data:`COMMIT_TICKS`); the next decision re-decides the rest.

An unread hold (every fork errored) is retried once, then ``how="hold:unread"`` and no transaction. The plan tokens
of the enactor guard live here (:func:`make_token` / :func:`stamp` / :func:`token_of` / :func:`verify` /
:func:`clear_tokens`): the live loop's guard (``live/loop.py _guard_verdict``) submits a guarded action only with the
token of the decision that chose it.
"""

from __future__ import annotations

import hashlib
import logging
import math
import time
from dataclasses import dataclass, field, replace
from typing import Any, Iterable, Iterator, Mapping, Sequence

from bloonsim.rng import Stream
from bloonsim.search.calibration import Calibration
from bloonsim.search.candidates import Candidate, Priors, SearchContext, generate, hold_candidate, stream
from bloonsim.search.evaluate import (NO_VERDICT, P1_MAX_DEATH, P3_MIN, PRESSURE_MIN_EV, Budget,  # noqa: F401
                                      Evaluation, evaluate, is_fix)  # (P3_MIN re-exported)

_log = logging.getLogger(__name__)

#: 2026-11-09: a threat = the hold's future-death risk above this, or a rush of his on our field
THREAT_PDF = 0.02

V_BAND = 0.02
CHURN_PX = 12.0
UNUSABLE = frozenset({"budget", "wall", "unread"})
#: a decision with the lethal regeneration spends at most this many times the decision budget (forks and wall)
LETHAL_BUDGET_X = 2.0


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
    #: ``lethal:no_budget`` / ``lethal:wall`` / ``lethal:budget``: the regeneration was skipped or cut and the
    #: choice is the best so far
    flags: tuple[str, ...] = ()
    #: the chosen candidate's committed ``(offset, action)`` rows (:func:`committed`): what the transaction enacts;
    #: the later rows are re-decided by the next decision
    commit: tuple = ()


# ------------------------------------------------------------------------------------------------------------------
# plan tokens (the enactor guard)
# ------------------------------------------------------------------------------------------------------------------

#: id(action) -> (token, action): the action is held so its id is never reused while stamped (actions are frozen
#: slots dataclasses: no attribute can be added and no weak reference taken)
_TOKENS: dict[int, tuple[str, Any]] = {}


def make_token(seq: int, label: str, actions: Sequence[Any]) -> str:
    """sha1 of (decision seq, candidate label, the actions' reprs), first 12 hex digits."""
    body = repr((int(seq), str(label), tuple(repr(a) for a in actions)))
    return hashlib.sha1(body.encode("utf-8")).hexdigest()[:12]


def _bare(items: Iterable[Any]) -> Iterator[Any]:
    for a in items:
        if isinstance(a, tuple) and len(a) == 2 and isinstance(a[0], int):
            yield a[1]
        else:
            yield a


def stamp(actions: Iterable[Any], token: str) -> tuple[Any, ...]:
    """Stamp each action (or the action of each ``(offset, action)``) with ``token``; returns the actions."""
    out = tuple(_bare(actions))
    for a in out:
        _TOKENS[id(a)] = (str(token), a)
    return out


def token_of(action: Any) -> str | None:
    hit = _TOKENS.get(id(action))
    if hit is None or hit[1] is not action:
        return None
    return hit[0]


def verify(action: Any, token: str) -> bool:
    """The action is this very object, stamped with ``token``."""
    t = token_of(action)
    return t is not None and t == str(token)


def clear_tokens(keep: str | None = None) -> None:
    """Drop every stamp (``keep``: except those of that token), e.g. when a new decision supersedes the last."""
    for k in [k for k, (t, _) in _TOKENS.items() if keep is None or t != keep]:
        del _TOKENS[k]


def is_farm_action(a: Any, gd: Any = None, towers: Mapping[int, Any] | None = None) -> bool:
    """A PlaceTower / UpgradeTower of an ``ECO_TOWERS`` type (an UpgradeTower needs ``towers``: id -> tower)."""
    from bloonsim.decision.reactions import ECO_TOWERS

    k = _name(a)
    if k == "PlaceTower":
        return str(a.tower) in ECO_TOWERS
    if k == "UpgradeTower" and towers is not None:
        t = towers.get(int(a.tower_id))
        return t is not None and str(getattr(t, "type_name", "")) in ECO_TOWERS
    return False


# ------------------------------------------------------------------------------------------------------------------
# invariants
# ------------------------------------------------------------------------------------------------------------------

def _name(a: Any) -> str:
    return type(a).__name__


def _usable(e: Evaluation) -> bool:
    return e.candidate.kind == "hold" or not (UNUSABLE & set(e.flags))


def farm_curve_p50(rnd: int) -> tuple[float, float]:
    """(farms p50, tiers p50) of ``farm_curve.json`` at ``rnd`` (above the table: its last round; none: (0, 0))."""
    from bloonsim.decision.econ import load_farm_curve

    rows = load_farm_curve().get("rounds") or {}
    row = rows.get(str(int(rnd)))
    if row is None and rows:
        last = max(int(k) for k in rows)
        row = rows.get(str(last)) if int(rnd) > last else None
    if not row:
        return 0.0, 0.0
    try:
        return float(row["farms"]["p50"]), float(row["tiers"]["p50"])
    except (KeyError, TypeError, ValueError):
        return 0.0, 0.0


def is_moab_send(cand: Candidate, gd: Any = None) -> bool:
    """A MOAB-class send: the plan's composition (``econ.moab_class``) or a SendBloons of a MOAB-class set."""
    from bloonsim.decision.econ import moab_class
    from bloonsim.search.horizon import is_moab_name, send_bloon

    comp = getattr(cand.plan, "composition", None)
    if comp and moab_class(comp):
        return True
    for _o, a in cand.actions:
        if _name(a) == "SendBloons":
            name = send_bloon(gd, a.bloonset) if gd is not None else str(a.bloonset)
            if is_moab_name(gd, name) or moab_class([(a.bloonset, 1)]):
                return True
    return False


def below_farm_curve(ctx: SearchContext) -> tuple[bool, str]:
    """Our farms / tier sum below ``farm_curve.json`` p50 of the round (farms floored at 1)."""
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
    from bloonsim.search.horizon import timing_knobs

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


def _eco_types() -> frozenset:
    from bloonsim.decision.reactions import ECO_TOWERS

    return frozenset(ECO_TOWERS)


def farm_sales(c: Candidate, ctx: SearchContext, *, any_tower: bool = False) -> list[tuple[int, float]]:
    """(tower id, sell value) of our eco towers (farms, banks; ``any_tower``: every tower) the candidate sells; [] for
    none."""
    out = []
    try:
        towers = ctx.state.sides[int(ctx.me)].towers
        from bloonsim.decision.reactions import sell_values

        sv = dict(sell_values(ctx.state, ctx.gd, int(ctx.me), _eco_types()))
    except Exception:  # noqa: BLE001 - a stand-in state: no sale read
        return []
    for _o, a in c.actions:
        if _name(a) == "SellTower":
            t = towers.get(int(a.tower_id))
            if t is not None and (any_tower or t.type_name in _eco_types()):
                v = sv.get(int(a.tower_id))
                if v is None:  # a non-eco tower (any_tower): the engine's rule, as reactions.sell_values reads it
                    try:
                        from bloonsim.engine.towers import sell_value

                        v = float(sell_value(t, ctx.gd, int(ctx.state.sides[int(ctx.me)].round.round),
                                             unknowns=ctx.state.config.unknowns))
                    except Exception as exc:  # noqa: BLE001 - no sell read: the sale counts at 0, logged
                        _log.warning("farm_sales: no sell value for tower %s (%s): %r; the sale counts at 0",
                                     int(a.tower_id), getattr(t, "type_name", "?"), exc)
                        v = 0.0
                out.append((int(a.tower_id), float(v or 0.0)))
    return out


def sale_refusal(e: Evaluation, fs: list[tuple[int, float]], evals: Sequence[Evaluation],
                 ctx: SearchContext) -> tuple[str, str] | None:
    """PLAN §2 (2026-11-07, arena_20261107T014730Z, owner: "you keep selling banana farms, most of those you did not
    need to sell"): a farm sale only when no cash-funded candidate (the hold included) passes P1 and the sale's
    candidate does, and no P1-passing sale of fewer dollars exists (a plantation before a republic, never the bank
    when a cheaper sale suffices); the refusal names the best cash-funded alternative's P1 numbers."""
    pd = float(e.verdict.p_death)
    cash = [t for t in evals if t is not e and t.verdict is not NO_VERDICT
            and not farm_sales(t.candidate, ctx, any_tower=True) and t.candidate.kind != "attack"]
    best = min(cash, key=lambda t: (float(t.verdict.p_death), -float(t.score)), default=None)
    alt = ("none" if best is None else
           f"{best.candidate.id} P(death) {float(best.verdict.p_death):.4f} future {float(best.verdict.p_death_future):.4f}")
    sold = "+".join(f"{tid} (${v:,.0f})" for tid, v in fs)
    if best is not None and float(best.verdict.p_death) <= P1_MAX_DEATH + 1e-12:
        return "inv.sale", f"sells {sold} while a cash-funded candidate passes P1: {alt}"
    if pd > P1_MAX_DEATH + 1e-12 and (best is None or float(best.verdict.p_death) <= pd + 1e-9):
        # still failing P1 and no lower death than the cash-funded answers buy (t6104: S(P) 2 sales $1,400 at the
        # hold's own 0.1434)
        return "inv.sale", f"sells {sold}, still fails P1 (P(death) {pd:.4f}) and buys nothing over: {alt}"
    mine = sum(v for _t, v in fs)
    for t in evals:
        if t is e or t.verdict is NO_VERDICT or float(t.verdict.p_death) > P1_MAX_DEATH + 1e-12:
            continue
        other = farm_sales(t.candidate, ctx, any_tower=True)
        if t.candidate.kind == "defence" and other and sum(v for _t, v in other) < mine - 1e-6:
            return "inv.sale", f"sells {sold} while {t.candidate.id} passes P1 selling less"
    return None


def hold_nat_dies(evals: Sequence[Evaluation]) -> bool:
    """Whether the hold's every read no-rush fork (the belief branches and the ``p1f:<k>:n`` ones) ends with our
    lives at 0."""
    hold = next((e for e in evals if e.candidate.kind == "hold"), None)
    if hold is None:
        return False
    nat = [o for o in hold.outcomes if not o.error and o.ours is not None
           and (o.branch.kind == "belief" or (o.branch.kind == "p1f" and o.branch.key.endswith(":n")))]
    return bool(nat) and all(int(o.ours.lives) <= 0 for o in nat)


def invariants(evals: Sequence[Evaluation], ctx: SearchContext, st: RootState, *, passing: Sequence[Evaluation],
               lethal: bool = False) -> tuple[list[Evaluation], list[Refusal]]:
    """The evaluations no invariant refuses, and the refusals (module docstring); ``passing`` = the P1-passing set
    (``inv.farm``'s exemption and ``inv.power``'s targeting alternatives)."""
    below, why = below_farm_curve(ctx)
    # 2026-11-07 (g3 yellow_brick t3975: a $500 Apprentice refused "below the farm curve" while every no-rush hold
    # fork died): the farm curve yields when P1 demands it, i.e. the hold dies on its no-rush branches
    if below and hold_nat_dies(evals):
        below, why = False, why + "; the hold dies with no rush"
    # a power is no alternative to a placement (inv.power refuses it while the placement passes): without this the
    # two rules refused each other's candidates and the failing hold was chosen
    no_new_ok = any(not e.candidate.new_types and not e.candidate.power for e in passing)
    tgts = [e for e in passing if e.candidate.choice.startswith("target:")]
    # arena_20261107T000608Z: the alternatives a power / a new tower is measured against, by lives kept (P1's forks)
    # and death probability: the P1-passing set, in the lethal state every read candidate
    ref = list(passing) if not lethal else [e for e in evals if e.verdict is not NO_VERDICT and _usable(e)]
    ups = [t for t in ref if is_fix(t.candidate) and not t.candidate.new_types and not t.candidate.power
           and any(_name(a) == "UpgradeTower" for _o, a in t.candidate.actions)]
    hold_e = next((e for e in evals if e.candidate.kind == "hold"), None)
    hold_pd = float(hold_e.verdict.p_death) if hold_e is not None and hold_e.verdict is not NO_VERDICT else 1.0
    hold_ok = hold_e is not None and hold_e.verdict is not NO_VERDICT and hold_pd <= P1_MAX_DEATH + 1e-12
    try:
        n_def = sum(1 for t in ctx.state.sides[int(ctx.me)].towers.values()
                    if t.type_name not in _eco_types() and getattr(t, "kind", "tower") == "tower")
    except (AttributeError, IndexError, KeyError, TypeError):
        n_def = 0
    kept, refs = [], []
    for e in evals:
        c = e.candidate
        r: tuple[str, str] | None = None
        if c.kind != "hold":
            pd = round(float(e.verdict.p_death), 4)
            lives = _p1_lives(e)
            if not lethal and c.new_types and below and no_new_ok:
                r = ("inv.farm", f"places {'+'.join(c.new_types)} below the farm curve ({why})")
            elif is_moab_send(c, ctx.gd) and float(c.cost) > float(ctx.free) + 1e-6:
                r = ("inv.moab_cash", f"MOAB-class send ${float(c.cost):,.0f} above free ${float(ctx.free):,.0f}")
            elif (ch := _churn(c, ctx, st)) is not None:
                r = ("inv.churn", ch)
            elif c.power and c.choice.startswith("power:") and any(
                    t.verdict.p_death <= e.verdict.p_death + 1e-9 and t.verdict.leak_p90 <= e.verdict.leak_p90 + 1e-9
                    for t in tgts):
                r = ("inv.power", f"{c.power} while a free targeting change passes P1 with no worse leak")
            elif c.power and c.choice.startswith("power:") and not lethal and any(
                    not t.candidate.power and t.candidate.kind != "hold" and round(float(t.verdict.p_death), 4) <= pd
                    and _p1_lives(t) >= lives - 1e-9 and t.verdict.leak_p90 <= e.verdict.leak_p90 + 1e-9
                    for t in ref):
                # a power use is scarce (V does not price it): refused only while a candidate without one keeps as
                # many lives in P1's forks at no higher death probability and no worse leak (2026-11-07: before, any
                # P1-passing candidate refused it, even one that lost the lives the Boost kept)
                r = ("inv.power", f"{c.power} while a candidate without a power keeps as many lives")
            elif c.kind == "defence" and c.new_types and not any(t in _eco_types() for t in c.new_types) and any(
                    round(float(t.verdict.p_death), 4) <= pd and _p1_lives(t) >= lives - 1e-9 for t in ups):
                # inv.e: a new tower only when no upgrade of a standing tower keeps as many lives at no higher death
                # probability (arena_20261107T000608Z: 12 Apprentices placed, lethal ties went to the new tower)
                r = ("inv.e", f"places {'+'.join(c.new_types)} while an upgrade keeps as many lives")
            if r is None and c.kind == "defence" and c.new_types and int(ctx.round) < EARLY_ROUNDS \
                    and not any(t in _eco_types() for t in c.new_types) and n_def >= EARLY_MAX_TOWERS \
                    and (hold_ok or any(t.verdict.p_death <= P1_MAX_DEATH + 1e-12 for t in ups)):
                # 2026-11-07 (arena_20261107T030143Z, owner: "one tower maybe 2 max for early game is more than
                # enough"): the pros stand 1-2 non-farm towers r1-5; a third only when the hold and every upgrade fail P1
                r = ("inv.early", f"places {'+'.join(c.new_types)} as non-farm tower {n_def + 1} before r{EARLY_ROUNDS}")
            if r is None and c.power and c.choice.startswith("power:") and hold_ok:
                # 2026-11-07 (arena_20261107T014730Z, owner: "wtf tower boost there at the beginning?"): a power only
                # when the hold fails P1 (t926-t1201, r1: Spikes x3 and the Boost at hold P(death) 0.000)
                r = ("inv.power_hold", f"{c.power} while the hold passes P1 (P(death) {hold_pd:.4f})")
            # 2026-11-07 (arena_20261107T021257Z, owner: "selling like crazy for no reason"): the rule holds for every
            # tower a defence candidate sells (the lethal compounds sold a $2,880 Bloonchipper at t8281 while a
            # targeting change passed P1, and the Bloonchipper placed at t7588 at t7798), the sell-rebuy cycle included
            if r is None and c.kind == "defence" and (fs := farm_sales(c, ctx, any_tower=True)):
                r = sale_refusal(e, fs, evals, ctx)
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

#: arena_20261107T000608Z (owner: "hoarding money at the beginning instead of upgrading the farm"): a decision
#: commits only the rows of its candidate due within this many ticks after the enact latency; a BOSS schedule's later
#: payout steps, a wait twin's purchase after the payout and a pressure send's later sends were one transaction that
#: held the live Runner (t2640: a pressure send's 19 sends held t2640-t4830, 35 decisions' farm tier / farm / defence
#: tier "held" and never issued while $542-$2,153 sat unspent)
COMMIT_TICKS = 60
#: inv.early: before this round at most EARLY_MAX_TOWERS non-farm towers unless P1 demands a third
EARLY_ROUNDS = 6
EARLY_MAX_TOWERS = 2
#: the lethal pick's lives tie width (P1's mean lives kept, bucketed): within it the main tower's pro tier wins
LETHAL_LIVES_TIE = 5


def committed(c: Candidate, how: str, ctx: SearchContext) -> tuple[tuple[int, Any], ...]:
    """The rows of ``c`` this decision enacts: every row of a drain-and-kill (``how == "p3"``: the burst is the kill);
    otherwise the rows at offsets <= ``ctx.enact_ticks`` + :data:`COMMIT_TICKS` (a compound's buys after its sells, the
    pro burst of a send; one planner every tick re-decides the rest). () when every row is later (a wait twin: the
    cash is kept for the next decision)."""
    rows = tuple(sorted(((int(o), a) for o, a in c.actions), key=lambda x: x[0]))
    # 2026-11-07 (arena_20261107T014730Z, owner: "the strangest zebra sending behavior I've ever seen"): a pressure
    # send was priced as its whole 15-29-send rush (the forks' drain) but committed one ZebraSpaced1 per decision, a
    # dribble over r11-r20 that never took the lives it was credited; an attack commits the rush its forks priced
    if how == "p3" or c.kind == "attack":
        return rows
    lim = int(ctx.enact_ticks) + COMMIT_TICKS
    return tuple(r for r in rows if r[0] <= lim)


def _transaction(c: Candidate, d: Decision, ctx: SearchContext, token: str) -> Any:
    """The chosen candidate's committed steps (``live.transaction.build`` of :attr:`Decision.commit`), the step actions
    stamped with the decision's token; None when nothing is committed."""
    from bloonsim.live.transaction import build

    if c.actions and not d.commit:
        return None
    stamp([a for _o, a in d.commit], token)
    return build(replace(c, actions=tuple(d.commit)), d, ctx.obs)


# ------------------------------------------------------------------------------------------------------------------
# the decision
# ------------------------------------------------------------------------------------------------------------------

def _p1_lives(e: Evaluation) -> float:
    """The mean of our lives at the end of the candidate's P1 forks (0 without one)."""
    xs = [int(o.ours.lives) for o in e.outcomes if o.branch.kind == "p1" and not o.error and o.ours is not None]
    return float(sum(xs)) / len(xs) if xs else 0.0


def is_free_answer(c: Candidate) -> bool:
    """A tower ability (all ready together, or the sell-rebuy cycle) or a held power: lands at once, costs no cash."""
    ch = str(c.choice)
    return c.kind == "defence" and (ch == "ability" or ch.startswith(("power:", "cycle:")))


def _lethal_rank(c: Candidate) -> int:
    """arena_20261107T000608Z (owner: "didnt use tower boost or powers on the bfbs, just spams stupid towers"): at
    equal death probability and lives kept, a ready ability / power first (instant: it lands before any purchase's
    enact latency, no cash), then an upgrade of a standing tower, then a new tower, then targeting, then the rest
    (a power still cooling down among them), attacks last."""
    # 2026-11-07 (g1 interchange r7): a power still cooling down (its row at its ready tick: nothing is enacted now)
    # and a targeting flip rank after the purchases: with every fork dying and $1,312-$2,002 on hand the decision
    # chose a flip or a not-yet-ready Boost each tick and bought nothing
    if is_free_answer(c) and all(int(o) <= 0 for o, _a in c.actions):
        return 0
    if is_fix(c):
        return 2 if c.new_types else 1
    if c.kind == "defence" and str(c.choice).startswith("target:"):
        return 3
    if c.kind == "defence":
        return 4
    return 6 if c.kind == "attack" else 5


def threat_of(hold: Evaluation | None, ctx: SearchContext) -> dict[str, Any]:
    """The decision's threat (2026-11-09): the hold's future-death risk > :data:`THREAT_PDF` or a rush of his on our
    field (``ctx.cache["rush_on_field"]``, the player's: a non-eco wave seen on our track within its window)."""
    pdf = float(hold.verdict.p_death_future) if hold is not None and hold.verdict is not NO_VERDICT else 0.0
    field_ = ctx.cache.get("rush_on_field")
    why = []
    if pdf > THREAT_PDF:
        why.append(f"future-death {pdf:.3f} > {THREAT_PDF}")
    if field_:
        why.append(f"rush on our field ({field_})")
    return {"on": bool(why), "pdf": round(pdf, 4), "field": bool(field_), "why": "; ".join(why)}


def _pro_income_p50(rnd: int) -> float | None:
    """The pros' p50 income at round ``rnd`` (``income_curve.json``), None without the curve."""
    try:
        from bloonsim.decision.income_curve import load_income_curve, target_income

        v = target_income(load_income_curve(), "p50", int(rnd))
        return None if v is None else float(v)
    except Exception:  # noqa: BLE001 - no curve: no income stop
        return None


def threat_reserve(kept: list[Evaluation], evals: Sequence[Evaluation], ctx: SearchContext,
                   threat: Mapping[str, Any]) -> tuple[list[Evaluation], list[Refusal], dict[str, Any] | None]:
    """The threat reserve (2026-11-09, the only form of it): while the hold's future-death risk > THREAT_PDF, an
    economy candidate may not leave free cash below the cheapest P1-passing fix (a tower answer whose own future
    death is <= THREAT_PDF; none: the one that lowers it most, the cheaper on a tie). Returns (kept, refusals,
    the fix row or None). Under any threat, an eco-chain send is refused once our income is at or above the pros'
    p50 income of the round (arena_20261107T000608Z, the owner: eco sends stop when we are not behind)."""
    eco_refs: list[Refusal] = []
    if threat.get("on"):
        p50 = _pro_income_p50(int(ctx.round))
        if p50 is not None and float(ctx.income) >= p50:
            keep = []
            for e in kept:
                if e.candidate.kind == "economy" and str(e.candidate.choice).startswith("eco.chain"):
                    eco_refs.append(Refusal("inv.threat_reserve", e.candidate.id,
                                            f"search: inv.threat_reserve refused {e.candidate.id}: income "
                                            f"{float(ctx.income):.0f} >= the pro p50 {p50:.0f} under a threat"))
                    continue
                keep.append(e)
            kept = keep
    if float(threat.get("pdf") or 0.0) <= THREAT_PDF:
        return kept, eco_refs, None
    forked = set(ctx.cache.get("future_forked") or ())
    fx = [e for e in evals if is_fix(e.candidate) and e.p1_ok and _usable(e) and e.candidate.id in forked]
    if not fx:
        return kept, eco_refs, None
    ok = [e for e in fx if float(e.verdict.p_death_future) <= THREAT_PDF]
    pdf_h = float(threat.get("pdf") or 0.0)
    if ok:
        fix = min(ok, key=lambda e: (float(e.candidate.cost), e.candidate.id))
    else:
        better = [e for e in fx if float(e.verdict.p_death_future) < pdf_h - 1e-9]
        if not better:
            return kept, eco_refs, None
        fix = min(better, key=lambda e: (float(e.verdict.p_death_future), float(e.candidate.cost), e.candidate.id))
    need = float(fix.candidate.cost)
    out, refs = [], list(eco_refs)
    for e in kept:
        c = e.candidate
        if c.kind == "economy" and float(ctx.free) - float(c.cost) < need - 1e-6:
            refs.append(Refusal("inv.threat_reserve", c.id,
                                f"search: inv.threat_reserve refused {c.id} (${float(c.cost):,.0f}): free "
                                f"${float(ctx.free):,.0f} must keep ${need:,.0f} for {fix.candidate.id} (future death "
                                f"{pdf_h:.3f} -> {float(fix.verdict.p_death_future):.3f})"))
            continue
        out.append(e)
    return out, refs, {"fix": fix.candidate.id, "cost": round(need, 1),
                       "pdf_fix": round(float(fix.verdict.p_death_future), 4)}


def attack_best(evals: Sequence[Evaluation], chosen: Evaluation | None, refusals: Sequence[Refusal], how: str,
                ctx: SearchContext) -> dict[str, Any] | None:
    """The decision's best attack (P3 first, then the EV) and why it was not sent (2026-11-07: "P3 never fires":
    the record's ``attack`` column); None without an attack candidate."""
    from bloonsim.search.evaluate import PRESSURE_MIN_EV, p3_min

    atks = [e for e in evals if e.candidate.kind == "attack"]
    if not atks:
        return None
    read = [e for e in atks if _usable(e) and e.verdict is not NO_VERDICT]
    best = max(read or atks, key=lambda e: (bool(e.p3_ok), float(e.verdict.ev), e.candidate.id))
    v = best.verdict
    refused = {r.candidate_id: r.rule for r in refusals}
    pmin = p3_min(ctx)
    if chosen is not None and chosen.candidate.id == best.candidate.id:
        why = "sent (p3)" if how == "p3" else f"sent ({how})"
    elif not read:
        why = "unread: " + ",".join(sorted(set(best.flags) & UNUSABLE) or ["no verdict"])
    elif not best.p1_ok:
        why = f"fails P1 (death {float(v.p_death):.3f})"
    elif best.candidate.id in refused:
        why = f"refused {refused[best.candidate.id]}"
    elif float(v.p_kill_ev) < pmin:
        why = f"P(kill) {float(v.p_kill_ev):.3f} < {pmin}"
    elif float(v.ev) <= 0.0:
        why = f"EV {float(v.ev):.3f} <= 0"
    elif how == "lethal":
        why = "lethal state (P1 first)"
    elif float(v.ev) <= PRESSURE_MIN_EV:
        why = f"pressure EV {float(v.ev):.3f} <= {PRESSURE_MIN_EV}"
    else:
        why = "a higher score chosen"
    return {"id": best.candidate.id, "origin": best.candidate.origin, "p_kill": round(float(v.p_kill_ev), 4),
            "ev": round(float(v.ev), 4), "all_kill": bool(v.all_kill), "drain": round(float(v.drain), 1),
            "p3_ok": bool(best.p3_ok), "why": why}


def belief_support(belief: Any, tick: int) -> int | None:
    """The defender types holding at least ``evaluate.BELIEF_SUPPORT_P`` of the belief (P3's narrow threshold reads
    it), None without a belief row."""
    from bloonsim.search.evaluate import BELIEF_SUPPORT_P

    try:
        p = (belief.row(int(tick)) or {}).get("p") or {}
    except Exception:  # noqa: BLE001 - a stand-in belief
        return None
    return sum(1 for v in p.values() if float(v) >= BELIEF_SUPPORT_P) if p else None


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
    from bloonsim.search.evaluate import _stamp

    ctx.cache["wall_split"] = {}
    ctx.cache["future_forked"] = []
    ctx.cache["threat"] = None
    ctx.cache["attack_best"] = None
    ctx.cache["attack_reserve"] = None
    ctx.cache["blimp_lookahead"] = None
    ctx.cache["plan_bonus"] = {}
    ctx.cache["belief_support"] = belief_support(belief, int(ctx.tick))
    cands = list(candidates) if candidates is not None else generate(ctx, belief, pri)
    _stamp(ctx, "generate", w0)
    if not any(c.kind == "hold" for c in cands):
        cands.insert(0, hold_candidate())
    # the wall counts from the decision's start (the generation included: C)
    evals = evaluate(cands, ctx, belief, pool, budget, started=w0, **ekw)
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
    # 2026-11-09: a threat (the hold's future-death risk > 0.02, or a rush on our field) regenerates the defence set
    # in its threat mode (multi-tier chains, the new tower at the pro spot beside the tiers, the farm-sale-funded
    # compounds, powers last) on what is left of LETHAL_BUDGET_X x the budget; their tower answers fork the future
    # death on the reserve
    threat = threat_of(hold, ctx)
    ctx.cache["threat"] = threat
    tflags: list[str] = []
    if threat["on"] and candidates is None:
        used = sum(int(e.forks) for e in evals if not e.cached)
        rem_forks = int(LETHAL_BUDGET_X * int(budget.forks)) - used
        rem_wall = float(LETHAL_BUDGET_X * float(budget.wall_s)) - (time.perf_counter() - w0)
        if rem_forks > 0 and rem_wall > 0.0:
            seen = {e.candidate.id for e in evals}
            tc = [c for c in generate(ctx, belief, pri, threat=True, exclude=seen)
                  if c.kind != "hold" and c.id not in seen]
            if tc:
                tb = replace(budget, forks=max(1, rem_forks), wall_s=rem_wall)
                evals = list(evals) + [e for e in evaluate(tc, ctx, belief, pool, tb, **ekw)
                                       if e.candidate.id not in seen]
                tflags.append(f"threat:+{len(tc)}")
        else:
            tflags.append("threat:no_budget")
    passing = [e for e in evals if e.p1_ok and _usable(e)]
    refusals: list[Refusal] = []
    lethal = False
    how = "p2"
    chosen: Evaluation | None = None
    all_evals = list(evals)
    flags: list[str] = list(tflags)
    if not passing:
        lethal = True
        # the regeneration's forks / wall: what is left of LETHAL_BUDGET_X x the decision budget (never more)
        used = sum(int(e.forks) for e in evals if not e.cached)
        rem_forks = int(LETHAL_BUDGET_X * int(budget.forks)) - used
        rem_wall = float(LETHAL_BUDGET_X * float(budget.wall_s)) - (time.perf_counter() - w0)
        seen = {e.candidate.id for e in evals}
        if rem_forks <= 0 or rem_wall <= 0.0:
            flags.append("lethal:no_budget")
        else:
            dl = _leak_deadline(hold, ctx)
            lc = (list(lethal_candidates) if lethal_candidates is not None
                  else generate(ctx, belief, pri, lethal=True, deadline_tick=dl, exclude=seen))
            rem_wall = float(LETHAL_BUDGET_X * float(budget.wall_s)) - (time.perf_counter() - w0)
            if rem_wall <= 0.0:
                flags.append("lethal:wall")
            else:
                # the unseen candidates first (the hold is read already; a seen one would re-read its cache)
                new = [c for c in lc if c.id not in seen]
                lb = replace(budget, forks=max(1, rem_forks), wall_s=rem_wall)
                ev2 = evaluate(new, ctx, belief, pool, lb, **ekw) if new else []
                if any("wall" in e.flags or "budget" in e.flags for e in ev2):
                    flags.append("lethal:wall" if any("wall" in e.flags for e in ev2) else "lethal:budget")
                all_evals += [e for e in ev2 if e.candidate.id not in seen]
        pool_ = [e for e in all_evals if _usable(e) and e.verdict is not NO_VERDICT]
        kept, refusals = invariants(pool_, ctx, st, passing=[e for e in pool_ if e.p1_ok], lethal=True)
        if kept:
            # proof_fixes2 B: the response minimising P1's death probability sum_i p_i x P(death_i)
            # 2026-11-09 (g1 interchange r6: every candidate read P(death) 0.0439, the leak bins tied at 80, and the
            # best score was a $384 send): ties go to the most lives our P1 forks keep, then a tower answer, then
            # a free defence, then the rest, attacks last
            # 2026-11-07 (frozen_river t5740: a third 0-0 Bloonchipper over the main one's tier at the same P(death)):
            # lives within LETHAL_LIVES_TIE tie, and the tie goes to the main tower's pro-path tier first
            from bloonsim.search.candidates import pro_tier_choices

            pro = pro_tier_choices(ctx)
            chosen = min(kept, key=lambda e: (round(float(e.verdict.p_death), 4),
                                              -int(_p1_lives(e) // LETHAL_LIVES_TIE),
                                              (0 if _lethal_rank(e.candidate) == 0
                                               else 1 if e.candidate.choice in pro else 2),
                                              _lethal_rank(e.candidate), -_p1_lives(e), float(e.verdict.leak_p50),
                                              float(e.verdict.leak_p90), -float(e.score), e.candidate.id))
        else:
            chosen = hold
        how = "lethal"
    else:
        kept, refusals = invariants(passing, ctx, st, passing=passing)
        kept, r_res, fix = threat_reserve(kept, all_evals, ctx, threat)
        refusals = list(refusals) + r_res
        threat["reserve"] = fix
        p3 = [e for e in kept if e.candidate.kind == "attack" and e.p3_ok]
        if p3:
            # drain-and-kill: the best EV, the cheaper on a tie
            chosen = max(p3, key=lambda e: (float(e.verdict.ev), -float(e.candidate.cost), e.candidate.id))
            how = "p3"
        else:
            # pressure sends (no sure kill) rank by their EV (score = the hold's + EV) only when EV > 0, and never
            # sell farms
            ranked = []
            for e in kept:
                c = e.candidate
                if c.kind == "attack" and c.sold_ids:
                    refusals.append(Refusal("inv.pressure_sell", c.id,
                                            f"search: inv.pressure_sell refused {c.id} a pressure send selling "
                                            f"{len(c.sold_ids)} farm(s) (EV {float(e.verdict.ev):.3f})"))
                    continue
                if c.kind == "attack" and float(e.verdict.ev) <= PRESSURE_MIN_EV:
                    continue  # step 1 (2026-11-09): a pressure send needs EV > PRESSURE_MIN_EV on V's scale
                ranked.append(e)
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
    if any("wall" in e.flags for e in all_evals):  # C: the best so far at the wall
        flags.append("wall")
    ctx.cache["attack_best"] = attack_best(all_evals, chosen, refusals, how, ctx)
    d = _finish(ctx, belief, st, w0, chosen, tuple(all_evals), tuple(refusals), how, lethal, chosen,
                flags=tuple(flags))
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
            tx_of: Evaluation | None, *, flags: tuple[str, ...] = ()) -> Decision:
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
                 token=token, transaction=None, belief_row=brow, lines=(), record={"seq": st.seq},
                 flags=tuple(flags))
    if c is not None:
        d = replace(d, commit=committed(c, how, ctx))
        d = replace(d, transaction=_transaction(c, d, ctx, token))
    row = R.record(d, ctx, belief, mix=st.last_mix if how == "p2:mixed" else {}, seq=st.seq)
    # Part 3: the decision's wall per stage (generate / p1_rushes / branches / batch_submit / batch_wait / verdict;
    # root = the rest: invariants, the lethal regeneration's generation, the record) and the future death term
    ws = dict(ctx.cache.get("wall_split") or {})
    ws["root"] = round(max(0.0, float(d.wall_s) - sum(float(v) for v in ws.values())), 4)
    ctx.cache["wall_split"] = ws
    row = {**row, "wall_split": ws, "p1_future": ctx.cache.get("p1_future"),
           "p_death_future": None if chosen is None else round(float(chosen.verdict.p_death_future), 4),
           "threat": ctx.cache.get("threat"),
           "commit": None if c is None else [len(d.commit), len(c.actions)],
           "attack": ctx.cache.get("attack_best"), "attack_reserve": ctx.cache.get("attack_reserve"),
           "blimp_lookahead": ctx.cache.get("blimp_lookahead")}
    if flags:
        row = {**row, "flags": list(flags)}
    d = replace(d, record=row)
    return replace(d, lines=R.lines(d))


__all__ = ["Decision", "P3_MIN", "Refusal", "RootState", "V_BAND", "below_farm_curve", "clear_tokens", "decide",
           "farm_curve_p50", "invariants", "is_farm_action", "is_moab_send", "make_token", "regret_mix", "stamp",
           "token_of", "verify"]
