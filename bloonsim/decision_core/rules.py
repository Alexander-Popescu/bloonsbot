"""The first decision core: today's root rules (``search/root.py``) ported onto the status tables
(``docs/PLAN_2026-11-07_PRUNE_AND_TABLES.md`` §2.6, owner answer Q5). :class:`RuleCore` reads one ``TableSet``:

**P1** (survive). The ANSWER table's ``hold`` row (``lab.defence.rows_for_core``: at least one fork reading, at most
``max_staleness_ticks`` old) carries P1 of doing nothing (``p_death_expected``, the worst horizon of his p-weighted
THREAT rows). No hold row: None (nothing to decide on yet). When it exceeds ``p_floor`` (0.02, ``evaluate
.P1_MAX_DEATH``) the core takes the best ANSWER row by ``rank_eco`` among those with ``p_death_expected <= p_floor``
(the root's "best score among the P1-passing", priced in forward economy); when none passes, the lowest
``p_death_expected`` row, sells allowed (the root's lethal rule, now a lookup; ties: fewer expected lives lost, the
cheaper priced cost, the key). Economy rows (kind "economy", the runner's extra answers) and refused rows are not
answers here; a Tower Boost row is an answer like any other (Q5: used when it is what passes).

**P3** (kill). Only while the hold passes P1. Among ``lab.offence.rows_for_core`` (at least ``min_rush_forks``
branches returned untruncated, fresh): a row *kills* when ``p_kill >= p3_min`` (0.5; 0.4 while 1-2 defender types
hold ``evaluate.BELIEF_SUPPORT_P`` of the belief, ``evaluate.p3_min``'s rule) and ``p_kill_worst >= p3_worst_min``
(0.3). A boosted row (Bloon Boost, ``boost != "none"``) is allowed when it kills or when ``e_his_forced_spend >=
boost_margin x |eco_delta|`` (1.5: the forward economy he is forced to spend beats ours by the margin, Q5); an
unboosted row only when it kills (no pressure sends: every proxy produced spam). The chosen row: killing rows first,
then the most ``e_his_lives_lost``, then the higher ``eco_delta`` (the cheaper in forward economy), then the key.

**P2** (economy). Among the context's economy moves (``economy.moves``) whose P1 holds, the best
``economy.moves.eco_value`` (``eco_gain - priced cost`` at +3 payouts) above 0 (hold is 0); ties by the owner's
priors (farms first, upgrades over towers: ``EconomyMove.prior``), then the key. Otherwise hold.

**P1 of a spend** (P3 and P2). First the spend must be affordable now (cash + its own sell proceeds >= its cost).
Exact when the DefenceLab forked the move as an answer (its ANSWER row: ``passes_p1``; the runner appends every
affordable economy move to the ANSWER enumeration). Otherwise the approximation of the brief: the hold
passes P1, and the cheapest P1-passing ANSWER row other than the hold and the economy rows (its net cash: cost less
its sells, at least 0) is still affordable from the cash the spend leaves (cash + the move's own sell proceeds -
its cost); no such row: the hold's pass alone. It reads "if a rush comes after this spend, a passing answer is still
in reach"; it is lenient (a free targeting row that passes makes every affordable spend pass), and it does not see
what the hold's own forks spent through the self policy. It prices liquidity only, so a RUSH row funded by selling a
defence tower (an L2 tier: our board changes, no fork of ours reads it) is refused (flag ``p3_defence_sell:<key>``;
observed on the "game" session at r13: a boosted 7-Rainbow L2:2 row was the best forced-spend send).

Not ported (the tables or the runner hold them, or they belong to the live loop): the regret mixing of near-equal
P2 scores (one deterministic best), the five root invariants (``inv.farm`` / ``inv.churn`` / ``inv.power`` /
``inv.e`` / ``inv.moab_cash``: powers are priced in the ANSWER table instead; MOAB-class rushes are cash or
sell funded by construction), the threat reserve's eco-send income stop (a threat is a failing hold here, which
takes P1 first), the committed-rows cut (``root.committed``: the transaction enacts every action of the row; the
next decision re-decides), the unread-hold retry. A ``place_chain`` answer's tiers of its new tower (``NEW_TOWER``)
are left to the next decision (flag ``new_tower_tiers_deferred``).
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from bloonsim.decision_core.interface import CoreContext, Decision

P_FLOOR = 0.02
P3_MIN = 0.5
P3_MIN_NARROW = 0.4
P3_WORST_MIN = 0.3
BOOST_MARGIN = 1.5
BELIEF_SUPPORT_P = 0.1
BELIEF_NARROW_TYPES = 2


def _num(x: Any, default: float = math.inf) -> float:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return default
    return v if math.isfinite(v) else default


def belief_support(belief: Any, tick: int) -> int | None:
    """The defender types holding at least :data:`BELIEF_SUPPORT_P` of ``belief`` (``root.belief_support``'s rule:
    its ``row(tick)["p"]``, else its ``support()``); None without a belief."""
    if belief is None:
        return None
    try:
        p = (belief.row(int(tick)) or {}).get("p") or {}
        if p:
            return sum(1 for v in p.values() if float(v) >= BELIEF_SUPPORT_P)
    except Exception:  # noqa: BLE001 - a stand-in belief
        pass
    try:
        return sum(1 for _n, w in belief.support() if float(w) >= BELIEF_SUPPORT_P)
    except Exception:  # noqa: BLE001
        return None


def make_token(seq: int, label: str, actions: Sequence[Any]) -> str:
    """sha1 of (seq, label, the actions' reprs), 12 hex digits (``search.root.make_token``'s form)."""
    body = repr((int(seq), str(label), tuple(repr(a) for a in actions)))
    return hashlib.sha1(body.encode("utf-8")).hexdigest()[:12]


def _shift(rows: Sequence[tuple[int, Any]]) -> tuple[tuple[int, Any], ...]:
    """The rows by offset, the first at 0."""
    rs = sorted(((int(o), a) for o, a in rows), key=lambda x: x[0])
    if not rs:
        return ()
    m = rs[0][0]
    return tuple((o - m, a) for o, a in rs)


@dataclass
class RuleCore:
    """The rule port (module docstring); every threshold a field."""

    p_floor: float = P_FLOOR
    p3_min: float = P3_MIN
    p3_min_narrow: float = P3_MIN_NARROW
    p3_worst_min: float = P3_WORST_MIN
    boost_margin: float = BOOST_MARGIN
    min_rush_forks: int = 3
    min_answer_forks: int = 1
    max_staleness_ticks: int = 600
    eco_horizon: int | str = 3

    # ---- the decision ----
    def decide(self, tables: Any, *, eco: Any = None, belief: Any = None, obs: Any = None, state: Any = None,
               me: int = 0, tick: int | None = None, ctx: CoreContext | Mapping[str, Any] | None = None
               ) -> Decision | None:
        from bloonsim.lab.defence import rows_for_core as defence_rows
        from bloonsim.lab.offence import rows_for_core as offence_rows
        from bloonsim.lab.store import TableStore, thaw

        ctx = _ctx(ctx)
        snap = tables
        store = TableStore(snap)
        now = int(tick if tick is not None else (snap.published_tick or 0))
        ours, _his = (tuple(eco) if eco is not None else tuple(snap.eco))
        threats, answers = defence_rows(store, min_confidence_forks=self.min_answer_forks,
                                        max_staleness_ticks=self.max_staleness_ticks, now_tick=now)
        hold = next((r for r in answers if r["key"] == "hold"), None)
        if hold is None:
            return None
        rnd = int(getattr(ours, "round", 0) or 0) if ours is not None else 0
        if not rnd and state is not None:
            rnd = int(state.round.current or 0)
        cash = float(ctx.cash if ctx.cash is not None else (
            ours.cash if ours is not None else (state.players[int(me)].cash if state is not None else 0.0)))
        hold_pd = _num(hold.get("p_death_expected"), 1.0)
        base = dict(tick=now, round=rnd, table_versions=thaw(snap.table_versions), tables_version=int(snap.version))
        p1 = {"hold_p_death": round(hold_pd, 6), "p_floor": self.p_floor, "hold_passes": hold_pd <= self.p_floor,
              "hold_by_horizon": thaw(hold.get("p_death_by_horizon")), "worst_threat": _worst_threat(threats)}
        defensive = [r for r in answers if r.get("answer_kind") != "economy" and not r.get("refused")]
        flags: list[str] = []

        # ---- P1: the hold dies -> the answer ----
        if hold_pd > self.p_floor:
            passing = [r for r in defensive if r["key"] != "hold" and _num(r.get("p_death_expected"), 1.0)
                       <= self.p_floor]
            if passing:
                row = min(passing, key=lambda r: (_num(r.get("rank_eco")), -_num(r.get("eco_delta"), -math.inf),
                                                  _num(r.get("priced_cost")), repr(r["key"])))
                how = "p1"
                why = (f"hold P(death) {hold_pd:.3f} > {self.p_floor}: best passing answer by net eco "
                       f"({row['key']}, P(death) {_num(row.get('p_death_expected'), 1.0):.3f}, eco_delta "
                       f"{_num(row.get('eco_delta'), 0.0):,.0f})")
            else:
                row = min(defensive, key=lambda r: (_num(r.get("p_death_expected"), 1.0),
                                                    _num(r.get("e_lives_lost")), _num(r.get("priced_cost")),
                                                    repr(r["key"])))
                how = "lethal"
                why = (f"hold P(death) {hold_pd:.3f} > {self.p_floor} and no answer passes: the lowest P(death) "
                       f"({row['key']}, {_num(row.get('p_death_expected'), 1.0):.3f})")
            p1["chosen_p_death"] = _num(row.get("p_death_expected"), 1.0)
            p1["passing_answers"] = len(passing)
            if row["key"] == "hold":
                return self._finish(ctx, kind="hold", how=how, keys={"answer": "hold"}, actions=(), cost=0.0,
                                    sells=(), reason=why, p1=p1, p3={}, flags=flags, **base)
            acts, fl = answer_actions(row)
            flags += fl
            return self._finish(ctx, kind="answer", how=how, keys={"answer": row["key"]}, actions=acts,
                                cost=_num(row.get("cost"), 0.0), sells=tuple(int(t) for t, _v in row.get("sells")
                                                                            or ()),
                                reason=why, p1=p1, p3={}, flags=flags, **base)

        # ---- the hold passes: P1 of a spend ----
        reserve = min((max(0.0, _num(r.get("net_cash"), _num(r.get("cost"), 0.0))) for r in defensive
                       if r["key"] != "hold" and _num(r.get("p_death_expected"), 1.0) <= self.p_floor), default=0.0)
        p1["reserve"] = round(reserve, 2)
        by_key = {r["key"]: r for r in answers}

        def spend_passes(key: str | None, cash_after: float) -> tuple[bool, str]:
            if cash_after < -1e-6:
                return False, "unaffordable"
            own = by_key.get(key) if key is not None else None
            if own is not None:
                return bool(_num(own.get("p_death_expected"), 1.0) <= self.p_floor), "forked"
            return cash_after >= reserve - 1e-6, "approx"

        # ---- P3: a kill (or a boosted rush whose forced spend beats our eco cost) ----
        n_sup = belief_support(belief, now)
        thr = self.p3_min_narrow if n_sup is not None and 1 <= int(n_sup) <= BELIEF_NARROW_TYPES else self.p3_min
        rows = offence_rows(store, min_confidence_forks=self.min_rush_forks,
                            max_staleness_ticks=self.max_staleness_ticks, now_tick=now)
        proceeds = _proceeds(ours)
        defence_ids = {int(x.tower_id) for x in getattr(ours, "defence", ()) or ()} if ours is not None else set()
        allowed: list[tuple[tuple, Any, bool, str]] = []
        best_seen = None
        for r in rows:
            pk, pw = _num(r.get("p_kill"), 0.0), _num(r.get("p_kill_worst"), 0.0)
            kills = pk >= thr and pw >= self.p3_worst_min
            boosted = str(r.get("boost") or "none") != "none"
            ed = _num(r.get("eco_delta"), 0.0)
            forced = _num(r.get("e_his_forced_spend"), 0.0)
            forcing = boosted and forced >= self.boost_margin * abs(ed) and forced > 0.0
            if best_seen is None or (pk, _num(r.get("rank"), -math.inf)) > (
                    best_seen[0], _num(best_seen[1].get("rank"), -math.inf)):
                best_seen = (pk, r)
            if not (kills or forcing):
                continue
            got = sum(proceeds.get(int(t), 0.0) for t in r.get("sells") or ())
            if any(int(t) in defence_ids for t in r.get("sells") or ()):
                # a sold defence tower changes our board: the liquidity approximation cannot price it (no fork)
                flags.append(f"p3_defence_sell:{r['key']}")
                continue
            ok, mode = spend_passes(None, cash + got - _num(r.get("cost"), 0.0))
            if not ok:
                flags.append(f"p3_p1_refused:{r['key']}")
                continue
            allowed.append(((0 if kills else 1, -_num(r.get("e_his_lives_lost"), 0.0), -ed, repr(r["key"])), r,
                            kills, mode))
        p3: dict[str, Any] = {"threshold": thr, "worst_min": self.p3_worst_min, "boost_margin": self.boost_margin,
                              "belief_support": n_sup, "rows": len(rows), "allowed": len(allowed)}
        if best_seen is not None:
            b = best_seen[1]
            p3["best_p_kill"] = {"key": b["key"], "p_kill": _num(b.get("p_kill"), 0.0),
                                 "p_kill_worst": _num(b.get("p_kill_worst"), 0.0),
                                 "e_his_lives_lost": _num(b.get("e_his_lives_lost"), 0.0)}
        if allowed:
            _k, r, kills, mode = min(allowed, key=lambda x: x[0])
            how = "p3" if kills else "p3:boost"
            why = (f"{'kill' if kills else 'boosted forced spend'}: {r['key']} P(kill) {_num(r.get('p_kill'), 0):.3f}"
                   f" worst {_num(r.get('p_kill_worst'), 0):.3f}, E[his lives] {_num(r.get('e_his_lives_lost'), 0):.1f}"
                   f", forced ${_num(r.get('e_his_forced_spend'), 0):,.0f} vs eco_delta "
                   f"{_num(r.get('eco_delta'), 0):,.0f} (P1 of the spend: {mode})")
            p3.update(chosen=r["key"], p_kill=_num(r.get("p_kill"), 0.0), p_kill_worst=_num(r.get("p_kill_worst"), 0.0),
                      kills=bool(kills), spend_p1=mode)
            acts = rush_actions(r, state, int(me), ctx.gd, ours)
            return self._finish(ctx, kind="rush", how=how, keys={"rush": r["key"]}, actions=acts,
                                cost=_num(r.get("cost"), 0.0), sells=tuple(int(t) for t in r.get("sells") or ()),
                                reason=why, p1=p1, p3=p3, flags=flags, **base)

        # ---- P2: the best economy move whose P1 holds ----
        from bloonsim.economy.moves import eco_value

        scored = []
        p2: dict[str, Any] = {"moves": len(ctx.economy_moves)}
        for m in ctx.economy_moves:
            if ours is None:
                break
            try:
                v = float(eco_value(m, ours, horizon=self.eco_horizon))
            except Exception as e:  # noqa: BLE001 - a move the ECO row cannot price (noted)
                ctx.notes.append(f"eco_value {m.key}: {type(e).__name__}: {e}")
                continue
            ok, mode = spend_passes(m.key, cash - float(m.net_cash))
            if not ok:
                continue
            scored.append(((-round(v, 2), int(m.prior), str(m.key)), m, v, mode))
        p2["p1_passing"] = len(scored)
        good = [x for x in scored if x[2] > 0.0]
        if good:
            _k, m, v, mode = min(good, key=lambda x: x[0])
            p2.update(chosen=m.key, eco_value=round(v, 2), eco_gain=dict(m.eco_gain), spend_p1=mode)
            why = f"economy: {m.key} eco_value {v:,.0f} at +3 ({m.note}; P1 of the spend: {mode})"
            return self._finish(ctx, kind="economy", how="p2", keys={"economy": m.key}, actions=_shift(m.actions),
                                cost=float(m.cost), sells=tuple(int(t) for t, _v in m.sells), reason=why, p1=p1,
                                p3=p3, p2=p2, flags=flags, **base)
        if scored:
            top = min(scored, key=lambda x: x[0])
            p2["best"] = {"key": top[1].key, "eco_value": round(top[2], 2)}
        return self._finish(ctx, kind="hold", how="hold", keys={}, actions=(), cost=0.0, sells=(),
                            reason="hold passes P1; no kill, no economy move with a positive value", p1=p1, p3=p3,
                            p2=p2, flags=flags, **base)

    def _finish(self, ctx: CoreContext, *, kind: str, how: str, keys: Mapping[str, Any],
                actions: Sequence[tuple[int, Any]], cost: float, sells: Sequence[int], reason: str,
                p1: Mapping[str, Any], p3: Mapping[str, Any], flags: Sequence[str], tick: int, round: int,  # noqa: A002
                table_versions: Mapping[str, Any], tables_version: int,
                p2: Mapping[str, Any] | None = None) -> Decision:
        full = {"answer": None, "rush": None, "economy": None}
        full.update(keys)
        label = str(full.get(kind)) if kind != "hold" else "hold"
        acts = tuple(actions)
        return Decision(tick=int(tick), round=int(round), kind=kind, how=how, keys=full, actions=acts,
                        cost=float(cost), sells=tuple(int(t) for t in sells), reason=reason, p1=dict(p1), p3=dict(p3),
                        p2=dict(p2 or {}), table_versions=dict(table_versions), tables_version=int(tables_version),
                        flags=tuple(flags), token=make_token(ctx.seq, label, [a for _o, a in acts]), seq=int(ctx.seq))


# ------------------------------------------------------------------------------------------------------------------
# helpers
# ------------------------------------------------------------------------------------------------------------------

def _ctx(ctx: Any) -> CoreContext:
    if ctx is None:
        return CoreContext()
    if isinstance(ctx, CoreContext):
        return ctx
    if isinstance(ctx, Mapping):
        return CoreContext(gd=ctx.get("gd"), economy_moves=tuple(ctx.get("economy_moves") or ()),
                           cash=ctx.get("cash"), seq=int(ctx.get("seq", 0) or 0))
    return CoreContext(gd=getattr(ctx, "gd", None), economy_moves=tuple(getattr(ctx, "economy_moves", ()) or ()),
                       cash=getattr(ctx, "cash", None), seq=int(getattr(ctx, "seq", 0) or 0))


def _worst_threat(threats: Sequence[Any]) -> dict[str, Any] | None:
    if not threats:
        return None
    t = threats[0]  # by rank = p x p_death_hold, highest first
    return {"key": t["key"], "p": _num(t.get("p"), 0.0), "p_death_hold": t.get("p_death_hold"),
            "family": t.get("family"), "moab": bool(t.get("moab"))}


def _proceeds(ours: Any) -> dict[int, float]:
    """Per tower id what selling it pays (an eco tower's sell value plus a bank's withdrawable balance, a defence
    tower's sell value) from our ECO row."""
    if ours is None:
        return {}
    out = {int(f.tower_id): float(f.sell_value) for f in getattr(ours, "farms", ()) or ()}
    for b in getattr(ours, "banks", ()) or ():
        out[int(b.tower_id)] = out.get(int(b.tower_id), 0.0) + float(b.withdrawable)
    for d in getattr(ours, "defence", ()) or ():
        out[int(d.tower_id)] = float(d.sell_value)
    return out


def answer_actions(row: Mapping[str, Any]) -> tuple[tuple[tuple[int, Any], ...], list[str]]:
    """An ANSWER row's actions (its ``AnswerSpec``; the tiers naming ``NEW_TOWER`` left out and flagged), the first
    at offset 0."""
    from bloonsim.lab.answers import NEW_TOWER, AnswerSpec
    from bloonsim.lab.store import thaw

    spec = AnswerSpec.from_dict(thaw(row["spec"]))
    keep = [(o, a) for o, a in spec.actions if getattr(a, "tower_id", None) != NEW_TOWER]
    flags = ["new_tower_tiers_deferred"] if len(keep) < len(spec.actions) else []
    return _shift(keep), flags


def rush_actions(row: Mapping[str, Any], state: Any, me: int, gd: Any, ours: Any) -> tuple[tuple[int, Any], ...]:
    """A RUSH row's actions: its funding sales at offset 0 (a bank withdrawn first), then the plan's sends at their
    purchase offsets from the row's base tick and its Bloon Boost (``fork.forker.plan_actions``)."""
    from bloonsim.lab.offence import sell_actions
    from bloonsim.lab.store import thaw
    from bloonsim.rush.enumerate import _plan_from_dict

    banks = {int(b.tower_id) for b in getattr(ours, "banks", ()) or ()} if ours is not None else set()
    sells = [(int(t), 0.0, int(t) in banks) for t in row.get("sells") or ()]
    out = list(sell_actions(sells, 0))
    plan = _plan_from_dict(thaw(row["spec"])["plan"])
    base = int(row["base_tick"])
    if state is not None and gd is not None:
        from bloonsim.fork.forker import plan_actions

        out += plan_actions(plan, state, int(me), gd, base)
    else:
        from bloonsim.match.actions import SendBloons

        out += [(int(t) - base, SendBloons(so.bloonset, camo=so.camo, regrow=so.regrow))
                for so, t in zip(plan.sends, plan.purchase_ticks)]
    return _shift(out)


__all__ = ["BOOST_MARGIN", "P3_MIN", "P3_MIN_NARROW", "P3_WORST_MIN", "P_FLOOR", "RuleCore", "answer_actions",
           "belief_support", "make_token", "rush_actions"]
