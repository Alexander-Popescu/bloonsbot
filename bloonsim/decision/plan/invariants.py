"""The v2 planner's absolute invariants and the enactor's plan tokens (docs/decision/OVERHAUL_V2_SPEC_2026-11-05.md
§5; INTERFACES §2). Outside V: a candidate a rule refuses is never chosen, whatever its value; one log line each.

(a) farms first: no non-farm placement while our farms / farm tier sum (after the candidate's own eco actions) are
    below max(``farm_curve.json rounds[r].farms.p50``, 1) / ``tiers.p50``, unless the hold's REAL-FIELD outcome
    (branch ``none``) loses more than the tolerance (or dies) in a trusted forecast (``ctx.scan_trusted``).
(b) no churn: no re-placement of a type within 2 x ``vulnfinder.CYCLE_MAX_SHIFT`` px of a spot where that type was
    sold within N = ``plan_timing.json churn_ticks`` ticks (``ctx.recent_sales`` and the candidate's own sales), no
    tier on a tower the same candidate sells; the ability cycle is exempt.
(c) a MOAB-class send's price within the free cash minus the hold branch's survival need (the cheapest candidate
    that keeps the worst branch within the tolerance; 0 when hold holds). The send penalty (``econ.send_penalty``)
    is shown as information only: V already prices it (income_H x P_rem); counting it again refused the robust
    ZOMG at m15 r26 ($9,000 + $14,539 penalty vs $14,264 free).
(g) sell only when a rush IS on the field (the owner's standing doctrine): a candidate with a SellTower is refused
    unless a rush of his is on / queued toward our field now (``opponent_branches.his_rush_on_our_field``) or the
    hold's real-field outcome (branch ``none``) dies in a trusted forecast; the ability cycle and an economy move that sells only farms (sell_fund /
    withdraw: a farm sold for a farm tier) are exempt.
(d) powers: V(power) > the best power-free V, and no holding purchase costs <= ``power_use.purchase_threshold(r,
    "p75")``.
(e) upgrades before new towers: no new non-farm tower when an upgrade-only candidate holds, never past the pro
    winners' p75 non-farm count + 1 (``tower_count_curve.json``).
(f) line source: ``ctx.line_source`` is ``pro:<map>`` / ``pro:_pool`` / ``none``; anything else refuses every purchase.

The tolerance is the behaviour's ``scan.max_loss`` (pro.json ``scan.max_loss`` 10; the default when absent).
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Mapping, Sequence

from bloonsim.decision.plan.types import Candidate, Evaluation, PlanContext, Refusal

#: the tower-count table (A4; schema ``tower_count/1``)
TOWER_COUNT_FILE = Path(__file__).resolve().parent.parent / "tower_count_curve.json"
_TOWER_COUNT: dict[str, Any] | None = None

#: pro.json ``scan.max_loss`` (the scan's tolerance, spec §5 "m21 reading the scan's max_loss 10"): the default when
#: the behaviour has no ``scan.max_loss``
TOLERANCE_DEFAULT = 10

#: invariant (a)'s farm floor from round 1 on: the owner's standing doctrine "farm r1 first, tiers before defence"
#: (no non-farm placement before the first farm stands); the rule's other numbers are farm_curve.json p50s
FARM_FLOOR = 1

PURCHASE_TYPES = ("PlaceTower", "UpgradeTower", "SendBloons", "ActivatePower")


# ---- data ------------------------------------------------------------------------------------------------------

def load_tower_count(path: Path | str | None = None) -> dict[str, Any]:
    global _TOWER_COUNT
    if path is not None:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    if _TOWER_COUNT is None:
        _TOWER_COUNT = json.loads(TOWER_COUNT_FILE.read_text(encoding="utf-8"))
    return _TOWER_COUNT


def pro_tower_count(rnd: int) -> int:
    """The pro winners' p75 non-farm tower count at round ``rnd`` (above the table: its last round)."""
    rows = load_tower_count().get("p75_by_round") or {}
    keys = sorted(int(k) for k in rows)
    if not keys:
        return 0
    r = min(max(int(rnd), keys[0]), keys[-1])
    while str(r) not in rows and r > keys[0]:
        r -= 1
    return int(rows[str(r)])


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


def tolerance(ctx: PlanContext) -> int:
    """``scan.max_loss`` of the behaviour, else :data:`TOLERANCE_DEFAULT`."""
    b = getattr(ctx, "behaviour", None)
    if b is not None:
        try:
            v = b.get("scan.max_loss", None)
        except Exception:  # noqa: BLE001 - a stub behaviour
            v = None
        if v is not None:
            return int(v)
    return TOLERANCE_DEFAULT


def churn_ticks(ctx: PlanContext) -> int:
    from bloonsim.decision.plan.horizon import timing_knobs

    return int(timing_knobs(getattr(ctx, "behaviour", None))["churn_ticks"])


# ---- candidate helpers -----------------------------------------------------------------------------------------

def _acts(cand: Candidate) -> Iterator[tuple[int, Any]]:
    for item in cand.actions:
        if isinstance(item, tuple) and len(item) == 2:
            yield int(item[0]), item[1]
        else:
            yield 0, item


def _kind(a: Any) -> str:
    return type(a).__name__


def _eco_types() -> tuple[str, ...]:
    from bloonsim.decision.reactions import ECO_TOWERS

    return tuple(ECO_TOWERS)


def _towers(ctx: PlanContext) -> dict[int, Any]:
    """Our standing towers (kind "tower": no aircraft / sub-towers / power towers), id -> TowerState."""
    st = getattr(ctx, "state", None)
    if st is None:
        return {}
    try:
        towers = st.sides[int(ctx.me)].towers
    except (AttributeError, IndexError, TypeError):
        return {}
    return {int(i): t for i, t in towers.items() if str(getattr(t, "kind", "tower")) == "tower"}


def _tiers(t: Any) -> int:
    seq = tuple(getattr(t, "upgrade_seq", ()) or ())
    return len(seq)


def is_farm_action(a: Any, gd: Any = None, towers: Mapping[int, Any] | None = None) -> bool:
    """A PlaceTower / UpgradeTower of an ECO_TOWERS type (an UpgradeTower needs ``towers``: id -> tower)."""
    eco = _eco_types()
    k = _kind(a)
    if k == "PlaceTower":
        return str(a.tower) in eco
    if k == "UpgradeTower" and towers is not None:
        t = towers.get(int(a.tower_id))
        return t is not None and str(getattr(t, "type_name", "")) in eco
    return False


def _sold_ids(cand: Candidate) -> set[int]:
    out = {int(i) for i in cand.sold_ids}
    out.update(int(a.tower_id) for _, a in _acts(cand) if _kind(a) == "SellTower")
    return out


def _upgraded_ids(cand: Candidate) -> set[int]:
    out = {int(i) for i in cand.upgraded_ids}
    out.update(int(a.tower_id) for _, a in _acts(cand) if _kind(a) == "UpgradeTower")
    return out


def _has_purchase(cand: Candidate) -> bool:
    return any(_kind(a) in PURCHASE_TYPES for _, a in _acts(cand))


def _sends(cand: Candidate) -> bool:
    return cand.kind in ("attack", "eco_send") or any(_kind(a) == "SendBloons" for _, a in _acts(cand))


def _is_power(cand: Candidate) -> bool:
    return cand.power is not None or cand.kind == "power" or any(_kind(a) == "ActivatePower" for _, a in _acts(cand))


def _new_placements(cand: Candidate) -> list[Any]:
    eco = _eco_types()
    return [a for _, a in _acts(cand) if _kind(a) == "PlaceTower" and str(a.tower) not in eco]


def _new_types(cand: Candidate) -> tuple[str, ...]:
    if cand.new_types:
        return tuple(cand.new_types)
    return tuple(str(a.tower) for a in _new_placements(cand))


def _holds(e: Evaluation, tol: int) -> bool:
    return not e.dead_branches and int(e.lives_lost_worst) <= int(tol)


def _hold_fails(hold: Evaluation | None, tol: int) -> bool:
    return hold is not None and not _holds(hold, tol)


def _lives_now(ctx: PlanContext) -> int | None:
    """Our lives at the decision: the Observation's (``obs.me.lives``), else the fork base's."""
    try:
        return int(ctx.obs.me.lives)
    except (AttributeError, TypeError, ValueError):
        pass
    try:
        return int(ctx.state.players[int(ctx.me)].lives)
    except (AttributeError, IndexError, TypeError, ValueError):
        return None


def real_field(ctx: PlanContext, hold: Evaluation | None) -> tuple[int | None, bool] | None:
    """(lives lost, dead) of the hold evaluation's REAL-FIELD outcome: the branch ``none`` (his queued sends only,
    never his hypothetical rush / reactions: on the m21 replay the rush branch opened the escapes of (a) and (g) at
    r2 and the planner sold its farm). None without a ``none`` outcome; lives lost None when our lives now are
    unknown."""
    if hold is None:
        return None
    o = next((o for o in hold.outcomes if getattr(o.branch, "key", "") == "none" and not o.error), None)
    if o is None:
        return None
    now = _lives_now(ctx)
    lost = None if now is None else max(0, now - int(o.ours.lives))
    return lost, bool(o.ours.dead)


def _real_fails(ctx: PlanContext, hold: Evaluation | None, tol: int) -> bool:
    """The real-field hold outcome dies or loses more than ``tol`` lives (False without one)."""
    rf = real_field(ctx, hold)
    if rf is None:
        return False
    lost, dead = rf
    return dead or (lost is not None and lost > int(tol))


def _scan_fails(ctx: PlanContext) -> bool:
    """The field survival scan's forecast of this board (``PlanContext.scan_forecast``) dies or loses more than the
    round's tolerance (False without one)."""
    sf = getattr(ctx, "scan_forecast", None)
    if not sf:
        return False
    return bool(sf[2]) or int(sf[0]) > int(tolerance(ctx))


def _real_text(ctx: PlanContext, hold: Evaluation | None) -> str:
    rf = real_field(ctx, hold)
    if rf is None:
        return "?"
    lost, dead = rf
    return "dead" if dead else ("?" if lost is None else str(lost))


def is_moab_send(cand: Candidate, gd: Any = None) -> bool:
    """A MOAB-class send: the plan's composition (``econ.moab_class``) or a SendBloons of a MOAB-class set."""
    from bloonsim.decision.econ import moab_class
    from bloonsim.decision.plan.horizon import _send_bloon, is_moab_name

    comp = getattr(cand.plan, "composition", None)
    if comp and moab_class(comp):
        return True
    for _, a in _acts(cand):
        if _kind(a) == "SendBloons":
            name = _send_bloon(gd, a.bloonset) if gd is not None else str(a.bloonset)
            if is_moab_name(gd, name) or moab_class([(a.bloonset, 1)]):
                return True
    return False


def _money(v: float) -> str:
    return f"${float(v):.0f}"


# ---- the rules -------------------------------------------------------------------------------------------------

def _rule_f(ctx: PlanContext, cand: Candidate) -> Refusal | None:
    src = str(getattr(ctx, "line_source", "none") or "none")
    if src.startswith("pro:") or src == "none" or not _has_purchase(cand):
        return None
    return Refusal("inv.f", cand.label,
                   f"inv.f: refused {cand.label}: line source {src} is not pro:<map> / pro:_pool / none")


def _rule_g(ctx: PlanContext, cand: Candidate, hold: Evaluation | None) -> Refusal | None:
    sold = sorted(_sold_ids(cand))
    if not sold or cand.is_cycle or cand.kind == "cycle":
        return None
    if cand.kind == "economy":
        eco = _eco_types()
        towers = _towers(ctx)
        if all(str(getattr(towers.get(i), "type_name", "")) in eco for i in sold):
            return None  # sell_fund / withdraw: a farm sold for a farm tier
    if bool(getattr(ctx, "scan_trusted", True)) and (_real_fails(ctx, hold, tolerance(ctx)) or _scan_fails(ctx)):
        # the escape: the real field is lethal in a trusted forecast (the real-field hold outcome, or the survival
        # scan's, dies or loses more than the round's tolerance): his bloons on our field threaten our lives, a sale
        # to defend is allowed whatever the bloonset, an eco stream included (live arena_20261106T040549Z t1743:
        # the scan forecast 43 of 143 lives lost on his RedGroup1 eco stream, every defending sale was refused)
        return None
    from bloonsim.decision.plan.opponent_branches import his_rush_on_our_field

    if his_rush_on_our_field(ctx):
        return None
    lost = _real_text(ctx, hold)
    ids = "+".join(str(i) for i in sold)
    return Refusal("inv.g", cand.label, f"inv.g: refused {cand.label}: sells {ids} with no rush on our field "
                                        f"(hold loses {lost})")


def _rule_a(ctx: PlanContext, cand: Candidate, hold: Evaluation | None, tol: int) -> Refusal | None:
    if not _new_types(cand) or cand.is_cycle or cand.kind == "cycle":
        return None  # the ability cycle re-places a standing tower: not a new one
    eco = _eco_types()
    towers = _towers(ctx)
    farms = [t for t in towers.values() if str(t.type_name) in eco]
    f = len(farms)
    tiers = sum(1 + _tiers(t) for t in farms)
    for _, a in _acts(cand):  # the candidate's own eco actions count (a compound that farms first)
        k = _kind(a)
        if k == "PlaceTower" and str(a.tower) in eco:
            f, tiers = f + 1, tiers + 1
        elif k == "UpgradeTower" and is_farm_action(a, None, towers):
            tiers += 1
        elif k == "SellTower":
            t = towers.get(int(a.tower_id))
            if t is not None and str(t.type_name) in eco:
                f, tiers = f - 1, tiers - 1 - _tiers(t)
    F, T = farm_curve_p50(int(ctx.round))
    # the owner's doctrine "farm r1 first, tiers before defence": no non-farm placement before the first farm
    # stands, from round 1 on (the p50 is 0 before r5); the tiers floor stays the p50
    f_req = max(F, float(FARM_FLOOR))
    if f >= f_req and tiers >= T:
        return None
    if _real_fails(ctx, hold, tol) and bool(getattr(ctx, "scan_trusted", True)):
        return None  # the escape: the real-field hold outcome fails in a trusted forecast
    lost = _real_text(ctx, hold)
    if real_field(ctx, hold) is None:
        why = f"hold loses {lost} (no real-field hold)"
    elif _real_fails(ctx, hold, tol):
        why = f"hold loses {lost} > {tol} (forecast untrusted)"
    else:
        why = f"hold loses {lost} <= {tol}"
    floor = f" (floor {FARM_FLOOR})" if F < f_req else ""
    return Refusal("inv.a", cand.label,
                   f"inv.a: refused {cand.label} {_money(cand.cost)}: farms {f}/{tiers} below pro p50 "
                   f"{F:.0f}{floor}/{T:.0f} at r{int(ctx.round)}, {why}")


def _rule_b(ctx: PlanContext, cand: Candidate) -> Refusal | None:
    if cand.is_cycle or cand.kind == "cycle":
        return None
    from bloonsim.decision.vulnfinder import CYCLE_MAX_SHIFT

    n_max = churn_ticks(ctx)
    now = int(ctx.tick)
    towers = _towers(ctx)
    sold = _sold_ids(cand)
    # a tier on a tower the same candidate sells
    for tid in sorted(sold & _upgraded_ids(cand)):
        t = towers.get(tid)
        typ = str(getattr(t, "type_name", f"#{tid}"))
        return Refusal("inv.b", cand.label, f"inv.b: refused {cand.label}: {typ} sold t{now} (0 ticks ago < {n_max})")
    sales = [(int(ts), str(typ), float(x), float(y)) for ts, typ, x, y in getattr(ctx, "recent_sales", ())
             if 0 <= now - int(ts) < n_max]
    for off, a in _acts(cand):
        if _kind(a) == "SellTower" and int(a.tower_id) in towers:
            t = towers[int(a.tower_id)]
            sales.append((now + int(off), str(t.type_name), float(t.x), float(t.y)))
    if not sales:
        return None
    radius = 2.0 * float(CYCLE_MAX_SHIFT)
    for _, a in _acts(cand):
        if _kind(a) != "PlaceTower":
            continue
        for ts, typ, x, y in sorted(sales, reverse=True):
            if typ == str(a.tower) and math.hypot(float(a.x) - x, float(a.y) - y) <= radius:
                ago = max(0, now - ts)
                return Refusal("inv.b", cand.label,
                               f"inv.b: refused {cand.label}: {typ} sold t{ts} ({ago} ticks ago < {n_max})")
    return None


def survival_need(ctx: PlanContext, evals: Mapping[str, Evaluation], hold: Evaluation | None, tol: int) -> float:
    """The hold branch's survival need: 0 when hold holds (or there is no hold), else the cheapest non-sending
    candidate's net cost that keeps the worst branch within ``tol`` lives; no such candidate: all of the free cash."""
    if hold is None or _holds(hold, tol):
        return 0.0
    costs = [max(0.0, float(e.candidate.net_cost)) for e in evals.values()
             if not _sends(e.candidate) and _holds(e, tol)]
    return min(costs) if costs else max(0.0, float(ctx.free))


def _rule_c(ctx: PlanContext, cand: Candidate, evals: Mapping[str, Evaluation], hold: Evaluation | None,
            tol: int) -> Refusal | None:
    if not _sends(cand) or not is_moab_send(cand, getattr(ctx, "gd", None)):
        return None
    need = survival_need(ctx, evals, hold, tol)
    free = float(ctx.free) - need
    if float(cand.cost) <= free:  # the price alone: V already prices the penalty
        return None
    tail = f" (hold needs {_money(need)})" if need > 0 else ""
    return Refusal("inv.c", cand.label,
                   f"inv.c: refused {cand.label} {_money(cand.cost)}+{float(cand.penalty):.0f} eco > free "
                   f"{_money(free)}{tail}")


def _rule_d(ctx: PlanContext, cand: Candidate, evals: Mapping[str, Evaluation], tol: int) -> Refusal | None:
    if not _is_power(cand):
        return None
    from bloonsim.decision.power_use import purchase_threshold

    name = cand.power or next((str(a.power) for _, a in _acts(cand) if _kind(a) == "ActivatePower"), cand.label)
    free_evals = [e for e in evals.values() if e.candidate.label != cand.label and not _is_power(e.candidate)]
    thr = purchase_threshold(int(ctx.round), "p75")
    if thr is not None:
        held = [e for e in free_evals if not _sends(e.candidate) and float(e.candidate.cost) > 0
                and _holds(e, tol) and float(e.candidate.net_cost) <= float(thr)]
        if held:
            best = min(held, key=lambda e: (float(e.candidate.net_cost), e.candidate.label))
            return Refusal("inv.d", cand.label,
                           f"inv.d: refused power {name}: {best.candidate.label} {_money(best.candidate.net_cost)} "
                           f"holds within the pro threshold {_money(thr)}")
    me = evals.get(cand.label)
    if me is not None and free_evals:
        top = max(free_evals, key=lambda e: float(e.V))
        if float(me.V) <= float(top.V):
            return Refusal("inv.d", cand.label,
                           f"inv.d: refused power {name}: V {float(me.V):.4f} <= {float(top.V):.4f} "
                           f"({top.candidate.label})")
    return None


def _upgrade_only(c: Candidate) -> bool:
    if c.kind not in ("tier", "targeting", "compound") or _new_types(c) or _sends(c) or _is_power(c):
        return False
    return any(_kind(a) in ("UpgradeTower", "SetTargeting") for _, a in _acts(c))


def _rule_e(ctx: PlanContext, cand: Candidate, evals: Mapping[str, Evaluation], tol: int) -> Refusal | None:
    types = _new_types(cand)
    if not types:
        return None
    head = cand.label if cand.label.startswith("new:") else f"new:{'+'.join(types)} ({cand.label})"
    eco = _eco_types()
    towers = _towers(ctx)
    sold = _sold_ids(cand)
    standing = sum(1 for i, t in towers.items() if str(t.type_name) not in eco and i not in sold)
    n_new = max(1, len(_new_placements(cand)))
    cap = pro_tower_count(int(ctx.round)) + 1
    if standing + n_new > cap:
        n = standing + n_new - 1
        return Refusal("inv.e", cand.label,
                       f"inv.e: refused {head} {_money(cand.cost)}: count {n} >= pro p75 {cap - 1}+1 "
                       f"at r{int(ctx.round)}")
    ups = [e for e in evals.values() if e.candidate.label != cand.label and _upgrade_only(e.candidate)
           and _holds(e, tol)]
    if ups:
        best = min(ups, key=lambda e: (float(e.candidate.net_cost), e.candidate.label))
        return Refusal("inv.e", cand.label,
                       f"inv.e: refused {head} {_money(cand.cost)}: {best.candidate.label} holds "
                       f"({int(best.lives_lost_worst)} lives)")
    return None


def check(ctx: PlanContext, cand: Candidate, evals: Mapping[str, Evaluation], hold: Evaluation | None
          ) -> Refusal | None:
    """The first rule (f, g, a, b, c, d, e) that refuses ``cand``, else None. ``evals``: label -> Evaluation of the
    decision's forked candidates; ``hold``: the hold candidate's evaluation. The hold candidate is never refused."""
    if cand.kind == "hold":
        return None
    tol = tolerance(ctx)
    return _check_own(ctx, cand, hold, tol) or _check_rel(ctx, cand, evals, hold, tol)


def _check_own(ctx: PlanContext, cand: Candidate, hold: Evaluation | None, tol: int) -> Refusal | None:
    """The rules that read the candidate alone (f, g, a, b)."""
    return _rule_f(ctx, cand) or _rule_g(ctx, cand, hold) or _rule_a(ctx, cand, hold, tol) or _rule_b(ctx, cand)


def _check_rel(ctx: PlanContext, cand: Candidate, evals: Mapping[str, Evaluation], hold: Evaluation | None,
               tol: int) -> Refusal | None:
    """The rules that compare the candidate with the others (c, d, e)."""
    return _rule_c(ctx, cand, evals, hold, tol) or _rule_d(ctx, cand, evals, tol) or _rule_e(ctx, cand, evals, tol)


def filter_evaluations(ctx: PlanContext, evals: Sequence[Evaluation], hold: Evaluation | None
                       ) -> tuple[list[Evaluation], list[Refusal]]:
    """``check`` on every evaluation: (kept in input order, refusals). The hold evaluation is always kept.

    Only ALLOWED candidates are the others c / d / e compare with (live arena_20261106T040549Z t1743: inv.d refused
    both powers for "sell:66+new:Apprentice holds", a candidate inv.g had already refused): the own rules (f, g, a,
    b) run first, then c, d and e in that order, each against the candidates no earlier rule refused."""
    tol = tolerance(ctx)
    refused: dict[int, Refusal] = {}
    stages: list[Callable[[Candidate, Mapping[str, Evaluation]], Refusal | None]] = [
        lambda c, _ev: _check_own(ctx, c, hold, tol),
        lambda c, ev: _rule_c(ctx, c, ev, hold, tol),
        lambda c, ev: _rule_d(ctx, c, ev, tol),
        lambda c, ev: _rule_e(ctx, c, ev, tol),
    ]
    for rule in stages:
        allowed = {e.candidate.label: e for i, e in enumerate(evals) if i not in refused}
        new: dict[int, Refusal] = {}
        for i, e in enumerate(evals):
            if i in refused or (hold is not None and e is hold) or e.candidate.kind == "hold":
                continue
            r = rule(e.candidate, allowed)
            if r is not None:
                new[i] = r
        refused.update(new)
    kept = [e for i, e in enumerate(evals) if i not in refused]
    return kept, [refused[i] for i in sorted(refused)]


# ---- plan tokens (the enactor guard) ---------------------------------------------------------------------------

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


__all__ = ["PURCHASE_TYPES", "TOLERANCE_DEFAULT", "check", "churn_ticks", "clear_tokens", "farm_curve_p50",
           "filter_evaluations", "is_farm_action", "is_moab_send", "load_tower_count", "make_token",
           "pro_tower_count", "stamp", "survival_need", "token_of", "tolerance", "verify"]
