"""Threat classes of a vulnerability report (ROADMAP B9 forward plan (a) and (c); DESIGN.md "Verdicts robust to what
the opponent controls", "Threat classes"): what the bot does about each failing plan, not whether it fails.

The vulnerability finder says which of the opponent's affordable rushes break our board (``VulnReport.failing``).
Before 2026-11-01 every one of them was a must-hold: the fix need held cash now and bought the fix by the plan's first
purchase. :func:`classify` splits them (behaviour key ``threat.classes``; champion 0 never reaches it):

* **watch**: the plan's composition family, or its size (cost over the opponent's income), is reached by fewer than
  ``pct`` % of the pro rushes of this round (:class:`.profiles.RushProfile.outside`, the rush profile of the 320
  dataset matches). No hold; the plan stays in the lattice and is re-judged at every threat think, and when it is
  sent the rush event's re-check judges the field as before. A round with too few pro rushes is never *watch*.
* **must** (*must hold now*): the opponent can afford the plan now (its cost is at most their cash now: the
  Observation's exact value under memory visibility, the belief's upper bound when the cash is hidden).
* **hold_by** (*hold by its checkpoint*): affordable only after more payouts. The fix is needed by the tick the
  opponent can first afford the plan (the first payout at which cash + k x income reaches its cost, plus the plan's
  own lead to its first purchase and its failing start offset), not now: the fix need's ``needed_by`` moves there,
  so its hold is the fix cost less our income until then and its purchase waits.
* **field**: the rush on our field (an event re-check's ``seen`` plan): handled as before.

For a *must* plan, **pre-empt or react** (behaviour key ``threat.react``): the reaction window is the plan's travel
time from its first spawn to its first leak in its no-reaction fork (``RushVuln.base.leak_tick`` at its failing
offset) minus the live latency (``SearchConfig.latency_ticks`` plus ``threat.react_margin_ticks``: the measured live
think results land 42-122 ticks late, ``docs/live/results/g3_w1w2_2026-10-22.md``). The holding reaction is the fix
bought as the send appears (the rush event's decision moves a ``react`` need to due at once; its placement takes
effect on the tick it is bought in this engine), so the plan is **react** when the window is at least 0 (no cash held;
the need waits in the ``react`` state for the send) and **pre-empt** otherwise (the fix bought by the due tick, as
before). A plan without a leak tick in its no-reaction fork (an unresolved fork) is pre-empted.

Everything here is a pure function of the report and inputs frozen at prep (``thinks.run_threat`` calls it), so the
deferred think mode decides the same.
"""

from __future__ import annotations

import bisect
import math
from dataclasses import dataclass, field, replace
from typing import Any, Mapping, Sequence

CLASSES = ("watch", "must", "hold_by", "field")
ACTIONS = ("none", "react", "preempt", "later")
#: ticks between income payouts without a payout schedule (6 s)
PAYOUT_TICKS = 360


@dataclass(frozen=True, slots=True)
class ThreatInputs:
    """The classification's inputs, frozen at prep (``SearchPlayer._threat_class_inputs``)."""

    round_: int
    now: int
    opp_cash: float  # the opponent's cash now (exact when visible, else the belief's upper bound)
    opp_income: float  # the opponent's income estimate (the early rule's)
    payouts: tuple[int, ...] | None = None  # the belief's payout schedule (None: one per PAYOUT_TICKS)
    latency_ticks: int = 84
    margin_ticks: int = 60
    react: bool = True
    pct: float = 10.0
    min_rushes: int = 20
    profile_path: str | None = None
    #: [eco-first] the reactive path's own time (ticks) from his send to our fix landing (:func:`human_react_ticks`);
    #: None = ``latency_ticks + margin_ticks`` (the rule before)
    react_ticks: int | None = None


def human_react_ticks(seen_s: float = 0.5, human_s: float = 3.5, input_s: float = 0.7, inputs: int = 3,
                      dt: float = 1.0 / 60.0) -> int:
    """[eco-first] Ticks from his send to our reactive purchase landing: the send seen on our field (``seen_s``),
    the human reaction (``human_s``: decision/human_timing.json p50 3.5 s) and the enactor's ``input_s`` per input
    x ``inputs`` (a placement: select, place, confirm)."""
    return int(math.ceil((float(seen_s) + float(human_s) + float(input_s) * max(0, int(inputs))) / float(dt)))


@dataclass(frozen=True, slots=True)
class ThreatClass:
    plan: str
    cls: str
    action: str
    cost: float
    family: str = ""
    size: float | None = None
    window: int | None = None  # react window (ticks), must plans only
    travel: int | None = None  # first spawn -> first leak of the no-reaction fork
    affordable_at: int | None = None  # hold_by: the payout tick the opponent can afford it
    needed_by: int | None = None  # hold_by: the moved fix deadline (None: the default rule)
    reach: Mapping[str, Any] | None = field(default=None, compare=False)

    def as_dict(self) -> dict[str, Any]:
        return {"plan": self.plan, "class": self.cls, "action": self.action, "cost": round(self.cost, 2),
                "family": self.family, "size": None if self.size is None else round(self.size, 3),
                "window": self.window, "travel": self.travel, "affordable_at": self.affordable_at,
                "needed_by": self.needed_by, "reach": dict(self.reach) if self.reach else None}


def affordable_at(cost: float, inp: ThreatInputs) -> int | None:
    """The first tick (now, or a payout tick) at which ``opp_cash + k x opp_income`` reaches ``cost``; None with no
    income."""
    need = float(cost) - float(inp.opp_cash)
    if need <= 1e-6:
        return int(inp.now)
    inc = float(inp.opp_income)
    if inc <= 0:
        return None
    k = int(math.ceil(need / inc - 1e-9))
    if inp.payouts:
        pays = sorted(int(t) for t in inp.payouts)
        i = bisect.bisect_right(pays, int(inp.now))
        if i + k - 1 < len(pays):
            return pays[i + k - 1]
        last = pays[-1] if pays else int(inp.now)
        return last + (i + k - len(pays)) * PAYOUT_TICKS
    return int(inp.now) + k * PAYOUT_TICKS


def react_window(v: Any, inp: ThreatInputs) -> tuple[int | None, int | None]:
    """(window, travel) of a failing plan from its no-reaction fork: travel = first leak - first spawn (at the
    fork's start offset), window = travel - (latency + margin); (None, None) without a leak tick."""
    o = getattr(v, "base", None)
    if o is None or o.leak_tick is None:
        return None, None
    p = v.plan
    first = int(p.first_spawn_tick) + int(getattr(o, "offset", 0) or 0)
    travel = int(o.leak_tick) - first
    rt = getattr(inp, "react_ticks", None)
    if rt is not None:  # [eco-first] the reactive path's measured time: seen + human reaction + enactor inputs
        return travel - int(rt), travel
    return travel - int(inp.latency_ticks) - int(inp.margin_ticks), travel


def classify(failing: Sequence[Any], inp: ThreatInputs, gd: Any, profile: Any = None) -> list[ThreatClass]:
    """The class of every failing plan (``RushVuln``) in report order (module docstring)."""
    from bloonsim.decision.profiles import load_profile, plan_family

    if profile is None:
        profile = load_profile(inp.profile_path)
    out: list[ThreatClass] = []
    inc = max(1.0, float(inp.opp_income))
    for v in failing:
        p = v.plan
        cost = float(p.cost)
        if p.spacing == "seen" or not p.sends:
            out.append(ThreatClass(plan=p.key, cls="field", action="preempt", cost=cost))
            continue
        fam = plan_family(p, gd)
        size = cost / inc
        # [T6] a next-round plan (rushes.upcoming_threat_plans) is judged against the profile of the round it lands in
        outside, reach = profile.outside(plan_round(p, int(inp.round_)), fam, size, inp.pct, inp.min_rushes)
        if outside:
            out.append(ThreatClass(plan=p.key, cls="watch", action="none", cost=cost, family=fam, size=size,
                                   reach=reach))
            continue
        o = v.outcome or v.base
        off = int(getattr(o, "offset", 0) or 0) if o is not None else 0
        if cost <= float(inp.opp_cash) + 1e-6:
            w, travel = react_window(v, inp)
            act = "react" if inp.react and w is not None and w >= 0 else "preempt"
            out.append(ThreatClass(plan=p.key, cls="must", action=act, cost=cost, family=fam, size=size, window=w,
                                   travel=travel, reach=reach))
            continue
        at = affordable_at(cost, inp)
        if at is None:  # no income seen: they cannot get there by payouts; keep the old rule (the plan's own tick)
            out.append(ThreatClass(plan=p.key, cls="must", action="preempt", cost=cost, family=fam, size=size,
                                   reach=reach))
            continue
        lead = int(p.purchase_ticks[0]) - int(p.tick0) if p.purchase_ticks else 0
        nb = int(at) + max(0, lead) + off
        out.append(ThreatClass(plan=p.key, cls="hold_by", action="later", cost=cost, family=fam, size=size,
                               affordable_at=int(at), needed_by=nb, reach=reach))
    return out


@dataclass(frozen=True, slots=True)
class ClassDecision:
    """What the threat think does with the classes: ``targets`` = the failing plans the fix search runs for (the
    pre-empted ones and the later ones; the react ones only when there is nothing else), ``react`` = the fix is for
    react plans only (the need waits for the send), ``accept`` = nothing to act on (no fix, no danger pause)."""

    rows: tuple[ThreatClass, ...]
    targets: tuple[str, ...]
    react: bool
    accept: bool

    def counts(self) -> dict[str, int]:
        c: dict[str, int] = {}
        for r in self.rows:
            k = r.action if r.cls == "must" else r.cls
            c[k] = c.get(k, 0) + 1
        return c


def decide(rows: Sequence[ThreatClass]) -> ClassDecision:
    now = tuple(r.plan for r in rows if r.action in ("preempt", "later"))
    react = tuple(r.plan for r in rows if r.action == "react")
    if now:
        return ClassDecision(tuple(rows), now, False, False)
    if react:
        return ClassDecision(tuple(rows), react, True, False)
    return ClassDecision(tuple(rows), (), False, True)


def restrict(rep: Any, keys: Sequence[str]) -> Any:
    """``rep`` with only the failing plans in ``keys`` (the held ones kept): the fix search's report."""
    from bloonsim.decision.vulnfinder import NOT_HELD

    ks = set(keys)
    return replace(rep, vulns=[v for v in rep.vulns if v.verdict not in NOT_HELD or v.plan.key in ks])


def needed_by(rows: Sequence[ThreatClass], failing: Sequence[Any], default_of: Any, now: int) -> int:
    """The fix deadline over the plans the fix is bought for (``failing``, the fix search's worst ones): a *later*
    plan's moved tick, the default rule's tick for the others (``default_of(v)``: ``SearchPlayer._needed_by`` of
    that plan alone); ``now`` without plans."""
    by = {r.plan: r for r in rows}
    ticks = []
    for v in failing:
        r = by.get(v.plan.key)
        ticks.append(int(r.needed_by) if r is not None and r.needed_by is not None else int(default_of(v)))
    return min(ticks) if ticks else int(now)


# ------------------------------------------------------------------------------------------------------------------
# [T6] the profile's due families and the threat reserve (OVERHAUL_PLAN_2026-11-05 T6, §3 "Cash rungs")
# ------------------------------------------------------------------------------------------------------------------

def plan_round(plan: Any, round_: int) -> int:
    """The round a plan's sends land in: a next-round plan's (``rushes.upcoming_round``), else ``round_``."""
    from bloonsim.decision.rushes import upcoming_round

    r = upcoming_round(plan)
    return int(round_) if r is None else max(int(round_), int(r))


def family_shares(round_: int, profile: Any = None, min_rushes: int = 20) -> dict[str, float]:
    """The pro rush profile's family shares (%) of ``round_`` (pooled with its neighbours to ``min_rushes``,
    :meth:`.profiles.RushProfile.pooled`); {} when the profile has too few rushes."""
    from bloonsim.decision.profiles import load_profile

    prof = profile if profile is not None else load_profile(None)
    p = prof.pooled(int(round_), int(min_rushes))
    if p is None or not p["rushes"]:
        return {}
    n = float(p["rushes"])
    return {str(f): 100.0 * float(k) / n for f, k in p["families"].items()}


def due_families(round_: int, pct: float = 10.0, min_rushes: int = 20, profile: Any = None) -> dict[str, float]:
    """The rule of T6: the families with a profile share of at least ``pct`` % at ``round_`` (E10 match 6, round 18:
    Blimp 56 of 108 = 51.9 %; round 17: Blimp 4 of 48 = 8.3 %, below)."""
    return {f: s for f, s in family_shares(round_, profile, min_rushes).items() if s >= float(pct)}


@dataclass(frozen=True, slots=True)
class ReservePlan:
    """The profile's p50 threat of a round: its most frequent family and the round's p50 rush cost."""

    round_: int
    family: str
    share: float  # % of the round's pro rushes
    p50_cost: float
    rate: float | None  # rushes per player-round


def reserve_plan(round_: int, pct: float = 10.0, min_rushes: int = 20, profile: Any = None) -> ReservePlan | None:
    """The profile's p50 plan of ``round_`` (round 18: Blimp, 51.9 %, $2,100, rate 0.675); None when no family
    reaches ``pct`` % or the round has no cost row."""
    from bloonsim.decision.profiles import load_profile

    prof = profile if profile is not None else load_profile(None)
    due = due_families(round_, pct, min_rushes, prof)
    row = prof.rounds.get(int(round_)) or {}
    p50 = (row.get("cost") or {}).get("p50")
    if not due or p50 is None:
        return None
    fam = max(sorted(due), key=lambda f: due[f])
    return ReservePlan(round_=int(round_), family=fam, share=round(due[fam], 2), p50_cost=float(p50),
                       rate=row.get("rate"))


@dataclass(frozen=True, slots=True)
class ThreatReserve:
    """Cash held above eco (the reserve rung, ``actions.PriorityArbiter``): the cheapest holding defence against the
    profile's p50 plan of the coming round, until ``until`` (None: until replaced)."""

    amount: float
    plan: str  # the threat plan the defence holds (its key)
    family: str
    round_: int
    defence: str = ""  # the defence's label
    until: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {"amount": round(float(self.amount), 2), "plan": self.plan, "family": self.family,
                "round": self.round_, "defence": self.defence, "until": self.until}


def reserve_from_fix(table: Sequence[tuple[str, float, bool, int]], plan: str, rp: ReservePlan,
                     *, cash_now: float = 0.0, until: int | None = None) -> ThreatReserve | None:
    """The reserve from a fix search's table against the reserve plan (``FixReport.table``: (label, cost, held,
    lives lost)): the cheapest candidate that holds; none holding: the one losing the fewest lives, cheapest on a
    tie. The reserve is that cost (cash held above eco; ``cash_now`` is not subtracted: eco stops at the reserve, the
    defence is not bought before the threat). None without a candidate."""
    rows = [r for r in table if r[1] is not None and float(r[1]) > 0]
    if not rows:
        return None
    held = [r for r in rows if r[2]]
    best = (min(held, key=lambda r: (float(r[1]), r[0])) if held
            else min(rows, key=lambda r: (int(r[3]), float(r[1]), r[0])))
    return ThreatReserve(amount=float(best[1]), plan=plan, family=rp.family, round_=rp.round_, defence=str(best[0]),
                         until=until)


def reserve_target(rep: Any, rp: ReservePlan) -> tuple[str | None, bool]:
    """[T6 wiring] The threat report's plan the reserve is searched for: a next-round plan of ``rp.round_``
    (``rushes.upcoming_threat_plans``: in the lattice only when his cash plus the payouts until then pays it, and only
    of the families that round's profile rushes with >= 10 %, ``due_families``), the cheapest failing one, else the
    cheapest. Returns (its key, whether it fails); (None, False) when the lattice has no such plan."""
    from bloonsim.decision.rushes import upcoming_round
    from bloonsim.decision.vulnfinder import NOT_HELD

    vs = [v for v in getattr(rep, "vulns", ()) or () if upcoming_round(v.plan) == int(rp.round_)]
    if not vs:
        return None, False
    failing = [v for v in vs if v.verdict in NOT_HELD and v.verdict != "error"]
    pick = min(failing or vs, key=lambda v: (float(getattr(v.plan, "cost", 0.0) or 0.0), v.plan.key))
    return pick.plan.key, bool(failing)


__all__ = ["ACTIONS", "CLASSES", "ClassDecision", "ReservePlan", "ThreatClass", "ThreatInputs", "ThreatReserve",
           "affordable_at", "classify", "decide", "due_families", "family_shares", "needed_by", "plan_round",
           "react_window", "reserve_from_fix", "reserve_plan", "reserve_target", "restrict"]
