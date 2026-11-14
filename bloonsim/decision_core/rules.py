"""The decision cores over the status tables. :class:`RuleCoreV2` (the table player's core since 2026-11-07, the
owner's verdict on V1 live: "bloon boosting for no reason, selling all the time, no road spikes first round") is
documented on the class; the rest of this docstring is the V1 port, kept as :class:`RuleCoreV1` (alias
``RuleCore``) for comparison.

The first decision core: today's root rules (``search/root.py``) ported onto the status tables
(``docs/PLAN_2026-11-07_PRUNE_AND_TABLES.md`` §2.6, owner answer Q5). :class:`RuleCoreV1` reads one ``TableSet``:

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
import json
import math
from dataclasses import dataclass, field
from pathlib import Path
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
class RuleCoreV1:
    """The rule port (module docstring, the V1 rules; kept for comparison, :class:`RuleCoreV2` is the table player's
    core); every threshold a field."""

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


#: the V1 name (the tests' core; the offline tools study :data:`LIVE_CORE`)
RuleCore = RuleCoreV1


# ==================================================================================================================
# V2: the owner's rules (2026-11-07)
# ==================================================================================================================

#: the rounds the pros' rush templates fire (``opponent.sends.PRO_RUSH_ROUNDS``)
def _pro_rush_rounds() -> tuple[int, ...]:
    try:
        from bloonsim.opponent.sends import PRO_RUSH_ROUNDS

        return tuple(int(r) for r in PRO_RUSH_ROUNDS)
    except Exception:  # noqa: BLE001 - the send model gone: the values it had
        return (8, 13, 18, 20, 23)


DEFENCE_CURVE_PATH = Path(__file__).resolve().parents[1] / "search" / "defence_curve.json"
_DEF_CURVE: dict[str, Any] = {}

#: R2 preference among passing cash rows within ``prefer_window`` of the cheapest: upgrade, targeting, new tower,
#: power
CATEGORY_NAMES = ("upgrade", "targeting", "new tower", "power")


def defence_curve_value(rnd: int) -> float | None:
    """The pros' p50 non-farm board value at round ``rnd`` (``search/defence_curve.json``); None without the file."""
    if not _DEF_CURVE:
        try:
            _DEF_CURVE.update(json.loads(DEFENCE_CURVE_PATH.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return None
    by = _DEF_CURVE.get("value_p50_by_round") or {}
    if not by:
        return None
    keys = sorted(int(k) for k in by)
    r = max(keys[0], min(int(rnd), keys[-1]))
    return float(by.get(str(r), 0.0))


def _spec_actions(row: Mapping[str, Any]) -> list[dict[str, Any]]:
    from bloonsim.lab.store import thaw

    spec = thaw(row.get("spec") or {})
    return [a for _o, a in (spec.get("actions") or ()) if isinstance(a, Mapping)]


def answer_category(row: Mapping[str, Any]) -> int:
    """0 upgrade (a tier on a standing tower, a compound of tiers), 1 targeting / ability (free changes), 2 a new
    tower, 3 a power (Tower Boost, Red Hot Spikes, ...)."""
    names = {str(a.get("type")) for a in _spec_actions(row)} - {"SellTower"}
    if row.get("power") or "ActivatePower" in names:
        return 3
    if "PlaceTower" in names:
        return 2
    if names and names <= {"SetTargeting", "TowerCommand", "UseAbility"}:
        return 1
    return 0


def _pure_kind(row: Mapping[str, Any], name: str) -> bool:
    """Every action of the row (its sells aside) is ``name``, or (a placement) a placement plus its own tiers."""
    names = {str(a.get("type")) for a in _spec_actions(row)} - {"SellTower"}
    return bool(names) and (names == {name} or (name == "PlaceTower" and names == {"PlaceTower", "UpgradeTower"}
                                                and "place" in str(row.get("answer_kind", ""))))


def branch_kill_fractions(row: Mapping[str, Any]) -> tuple[list[float], list[float]]:
    """(per weighted branch the kill fraction, the branch weights) of a RUSH row, from the raw branch reads (never the
    calibrated ``p_kill``): 1.0 when he died in the branch (``death_frac`` set, or ``excess >= 0``), else his lives
    lost / his lives. Branches with an error or no weight are left out."""
    his = int(row.get("his_lives") or 0)
    fr: list[float] = []
    ws: list[float] = []
    for b in row.get("branches") or ():
        if b.get("error"):
            continue
        w = _num(b.get("weight_norm", b.get("weight", 0.0)), 0.0)
        if w <= 0.0:
            continue
        ex = b.get("excess")
        if b.get("death_frac") is not None or (ex is not None and _num(ex, -1.0) >= 0.0):
            fr.append(1.0)
        elif his > 0 and b.get("his_lives_lost") is not None:
            fr.append(max(0.0, min(1.0, _num(b.get("his_lives_lost"), 0.0) / float(his))))
        else:
            fr.append(0.0)
        ws.append(w)
    return fr, ws


@dataclass
class _V2Memory:
    """RuleCoreV2's per-match state (cleared by :meth:`RuleCoreV2.reset`)."""

    acted: dict = field(default_factory=dict)      # decision label -> the tick it was chosen
    power_tick: int | None = None                  # the last power use chosen
    lives: list = field(default_factory=list)      # (tick, our lives)
    attack_round: int | None = None                # the round of the last non-kill attack
    rush_until: int | None = None                  # our last rush is sent / on his field until this tick (approx.)
    farm_sale_rush: tuple | None = None            # (round, rushes funded by farm sales chosen in that round)
    emergency_farm_sale: int | None = None         # the round R2's emergency / lethal last sold a farm or bank
    sold_types: dict = field(default_factory=dict)  # B4 (b): tower type -> the round R2's emergency / lethal sold one
    touched: dict = field(default_factory=dict)    # tower id -> the round it was placed / upgraded
    targeted: dict = field(default_factory=dict)   # tower id -> the round of its last targeting change
    seen: set = field(default_factory=set)         # tower ids seen on our board
    spiked: bool = False                           # the opening spikes chosen (offline: no state to read)
    saving: tuple | None = None                    # L: (line key, first step's cost, root tick) of the save chosen
    lines_logged_root: int | None = None           # M2: the line root whose rows the log carries already
    reading_holds: int = 0                         # item 1: L's reading holds in a row (0 once a root is read)
    #: the line table of L's latest decision that read one (``live_react_priced``): {"root", "round", "tick",
    #: "margin", "values": key -> V of every read, allowed, not refused line (wait included; the V the choice uses),
    #: "barred": the keys read but not allowed or refused}
    line_table: dict | None = None
    follow_trigger: str | None = None              # M8: the trigger that ended the followed line (this decision)
    spike_at: int | None = None                    # the opening spikes wait for this tick (random in round 1)
    spike_frac: float | None = None                # the opening spikes' route fraction (random near the exit)
    rng: Any = None                                # the match's spike draws (spike_draws(seed)), made on first use
    opening_done: bool = False
    last_tick: int | None = None
    last_action_tick: int | None = None            # the tick of our last chosen action (rows must be newer)
    #: per decision with actions, oldest first: {"token", "tick", "set": {(field, key): [prior, value]}}, what it
    #: wrote to this memory (``RuleCoreV2.drop`` undoes one decision's writes by its token); the last UNDO_KEEP kept
    undo: list = field(default_factory=list)

    def clear(self) -> None:
        self.__init__()  # type: ignore[misc]

    def get(self, fld: str, key: Any = None) -> Any:
        v = getattr(self, fld)
        return v if key is None else v.get(key, _ABSENT)

    def put(self, fld: str, key: Any, value: Any) -> None:
        if key is None:
            setattr(self, fld, value)
        elif value is _ABSENT:
            getattr(self, fld).pop(key, None)
        else:
            getattr(self, fld)[key] = value

    def write(self, rec: dict, fld: str, key: Any, value: Any) -> None:
        """Set ``fld`` (``[key]``) to ``value`` and note the prior value in the decision's undo record ``rec``."""
        k = (fld, key)
        if k in rec["set"]:
            rec["set"][k][1] = value
        else:
            rec["set"][k] = [self.get(fld, key), value]
        self.put(fld, key, value)


class _Absent:
    """A memory dict key that was not there (an undo deletes it)."""

    def __repr__(self) -> str:
        return "<absent>"


_ABSENT = _Absent()
#: the decisions' undo records kept (a transaction that never ran is reported within seconds)
UNDO_KEEP = 256
#: the income payout period in ticks (6 s: cash +income every 360 ticks, the round-1 clock of the 2026-11-13 reading)
PAYOUT_TICKS = 360


def payout_period(gd: Any) -> float:
    """The income payout period in ticks (``value.payout_ticks``: the game data's ``give_cash_timer`` x the tick
    rate, the one definition); :data:`PAYOUT_TICKS` only for a stand-in game data without rules."""
    from bloonsim.decision_core.value import payout_ticks

    try:
        return float(payout_ticks(gd))
    except AttributeError:  # a stand-in game data (offline tables)
        return float(PAYOUT_TICKS)


def payouts_per_round(gd: Any, round_ticks: float) -> float:
    """B1: income payouts in a round of ``round_ticks`` ticks (:func:`payout_period`)."""
    return float(round_ticks) / max(1.0, payout_period(gd))


def spike_draws(seed: int) -> tuple[int, float]:
    """The opening spikes' two draws from ``seed`` without the ``random`` module (``tests/conformance``
    ``test_no_nondeterministic_imports``): sha256 of ``"<seed>:spikes"``; its first 8 bytes give the tick offset into
    round 1 (60-480, both included: 1-8 s), the next 8 the route fraction (0.78-0.92, near the end of the track).
    Equal for the same seed, different across seeds."""
    d = hashlib.sha256(f"{int(seed)}:spikes".encode()).digest()
    tick = 60 + int.from_bytes(d[:8], "big") % 421
    frac = 0.78 + 0.14 * (int.from_bytes(d[8:16], "big") / float(2 ** 64))
    return int(tick), float(frac)


@dataclass
class RuleCoreV2:
    """The owner's rules (brief 2026-11-07), every rule named in ``Decision.reason``; one rule acts per decision.

    **M1 of the decision design** (``lines_decide``, the default; ``docs/league/DECISION_DESIGN_2026-11-13.md`` §6):
    R9, R2 as below; then **L**: the best of this root's line rows by ``decision_core.value`` (every option generated
    from the position and the wait line, each forked to the start of round ``rnd + line_horizon_rounds``): its first
    step when the cash pays it, a hold while it saves for it, the rules below when the wait line is best; then R6 / R7
    and R5. R0, R3 and R4 do not act (their fields are read only with ``lines_decide`` False). The pre-M1 order:

    * **R2 survival** first: P1 = the hold row's ``p_death_expected`` (``now`` / ``+1`` / ``+2``; ``now`` only while
      our lives fell in the last ``falling_window_ticks``), floor ``p_floor``. A failing hold takes the cheapest
      cash-funded passing answer (no sells), preferring upgrade > targeting > new tower among the rows within
      ``prefer_window`` of the cheapest; a power (R8) only when no other cash row passes and the last power is
      ``power_gap_ticks`` old (unless lives fall). Emergency (no cash row passes): a bank withdrawal that funds a
      passing answer, else the cheapest passing answer funded by farm sells (farms before banks), else the lowest
      P(death) row of any funding but a defence sale.
    * **R0 opening** (rounds 1-2, round 3 while unfinished; ``decision_core.opening``): Red Hot Spikes at a random
      route fraction from a random round-1 tick (drawn from ``seed``; never in the pre-game round 0; due until the
      end of round 2), then the pro
      line's steps, each as soon as affordable (the core holds while it waits).
    * **R6 attacks** (from round ``min_attack_round``): (a) a kill (every weighted branch's raw kill fraction >=
      ``kill_frac`` and E[his lives lost] >= his lives) funded by cash, or by farm sells when the hold passes and the
      cash left covers the reserve ("kill funded by farm sells"); (b) a pro-template-round rush at L0 forcing at least
      ``template_forced_x`` x its cost with a mean kill fraction >= ``template_frac``, once a round. **R7**: a boosted
      (or bait) row only when its unboosted twin fails and it meets (a), or (b) with forced spend >=
      ``boost_forced_x`` x cost and >= ``boost_forced_min``. No new rush (kill or template) while our last one is
      still being sent or on his field (``rush_until``: its last action's offset plus ``rush_field_ticks``; a second
      wave is a new decision once the first has landed); at most ``farm_sale_rush_per_round`` rushes funded by farm
      sells a round.
    * **R3 pre-emptive defence**: when the hold's +1 / +2 P(death) exceeds the floor or our defence value is below
      ``defence_floor_share`` x the pros' p50 defence value of the round, the cheapest passing upgrade (else new
      tower) the cash pays while keeping the reserve.
    * **R4 farms**: the best farm move (place / tier / bank) by ``eco_value`` at ``eco_horizon``, above 0, whose
      +1 P(death) passes (its own ANSWER row) or that keeps the reserve.
    * **R5 eco**: the round's eco chain when it keeps the reserve (and, before round ``early_eco_round``,
      ``early_eco_keep`` of the cash), never while our rush is on his field.
    * otherwise hold.

    **R1**: rows with sells, ``sell_fund`` rows and RUSH rows above L0 are read only by R2's emergency and the farm-sell
    kill; a defence tower is never sold; a tower placed or upgraded in the last two rounds is never sold (except a
    farm or bank in R2's emergency and "lethal", ``emergency_sells_recent_farms``). **R9**: a
    decision label is never chosen twice within ``churn_ticks`` (eco sends exempt), one targeting change per tower a
    round, and rows whose hold is not newer than our last action hold back (checked first) for at most
    ``max_holdback_ticks`` after the action and never while our lives fall (then the core decides on the rows it has,
    flag ``rows_predate_last_action``); a decision that never ran (held behind a running transaction, its
    transaction ended live with no step sent) is undone by :meth:`drop` with its token, that decision's writes
    only. The reserve = the larger of ``reserve_by_round`` (the dollars of the last entry whose round
    <= the round) and the cheapest passing cash answer's cost above $0 (powers aside); R2 and the emergency ignore it.
    **Leak-priced defence** (``leak_priced_defence``, on by default; F2 / F3 / F6 of the 2026-11-12 loss reading):
    every defensive row whose :func:`expected_leak` is not ``min_leak_drop`` lives below the hold's is dropped; R2's
    cash answer, its bank-withdrawal and farm-sale emergencies and R3 take, among the rows that pass the floor and the
    cash (plus allowed sells) pays, the largest net value ``life_price x 150 / lives x lives saved - priced cost``
    (R3 only above 0); "lethal" (nothing passes) takes the lowest P(death) among the affordable rows that lower
    P(death) or the leak, rows within ``lethal_p_band`` tied to the largest net, never the hold while one exists; the
    free row that saves the most is compounded into a paid choice (flag ``free_row_not_forked``); R3 triggers on the
    hold's expected leak above ``r3_leak_trigger`` (``defence_floor_share`` 0; ``defence_floor_share_v1`` applies with
    the switch off). Off: the rules above exactly. B7 / B8 (loss reading 2026-11-13 §7.5): ``keep_passing_rows`` keeps
    a row the leak filter would drop when it passes the floor and the hold fails; ``same_root_rows_only`` leaves out
    of every comparison the rows read on an older root than the hold's (p1 ``older_root_rows``).
    No row is chosen whose cash cost exceeds our cash plus its own sells' proceeds (plus, in the bank-withdrawal
    branch, the withdrawal); the hold always can be."""

    p_floor: float = P_FLOOR
    min_rush_forks: int = 3
    min_answer_forks: int = 1
    max_staleness_ticks: int = 600
    churn_ticks: int = 600
    power_gap_ticks: int = 600
    falling_window_ticks: int = 300
    prefer_window: float = 0.2
    kill_frac: float = 0.9
    template_frac: float = 0.5
    template_forced_x: float = 2.0
    boost_forced_x: float = 3.0
    boost_forced_min: float = 3000.0
    min_attack_round: int = 6
    #: R3's dollar trigger "defence value below this x the pros' p50" (F6: 0 with ``leak_priced_defence``, kept as a
    #: field; ``defence_floor_share_v1`` applies when the switch is off)
    defence_floor_share: float = 0.0
    eco_horizon: int | str = "end"
    early_eco_round: int = 8
    early_eco_keep: float = 0.25
    rush_field_ticks: int = 600
    #: R6: rushes funded by farm sales chosen per round at most (each sells farms; a kill that did not land is not
    #: paid for again with more farms in the same round)
    farm_sale_rush_per_round: int = 1
    opening_rounds: int = 2
    #: R10: the DefenceLab forks every THREAT row of an answer when the hold fails P1 (no inherited hold readings)
    inherit_on_fail: bool = False
    #: T2 (takeover loss reading 2026-11-13): the DefenceLab replays his waves seen on our track in the last this many
    #: ticks once more in every fork (hold, natural, answers): same sequence and spacing from the root tick, plain
    #: sends, only bloonsets still unlocked (``lab.defence.his_stream_rows``); 0 = off (the forks as before; the
    #: default on core-next: the league dropped def-stream at the position stage, run 4, and R2's forks stay the
    #: champion's until M4; the line forks replay his stream by ``stream_window_ticks``)
    his_stream_window_ticks: int = 0
    #: a stream send refused for a full queue is retried this many ticks later, the fork stepping in its normal
    #: chunks meanwhile (1: the next tick, one-tick steps, as the plan's sends)
    his_stream_retry_ticks: int = 10
    #: R9: rows that predate our last action hold back at most this many ticks after it (never while lives fall)
    max_holdback_ticks: int = 120
    #: the reserve's floor by round: (round, dollars), the last entry whose round <= the round applies. The numbers
    #: are the pro winners' median lowest cash inside a round (Boosts Only: $156 at round 5, $296 at 10, $578 at 15,
    #: $309 at 20; Default within $170 of those), rounded; the first values (1,000 from round 7) came from a strategy
    #: survey and sat above the winners' 75th percentile
    reserve_by_round: tuple[tuple[int, float], ...] = ((1, 0.0), (4, 150.0), (10, 300.0), (15, 500.0), (20, 350.0))
    #: R2's emergency (farm-sell funding) and "lethal": a farm or bank placed or tiered in the last two rounds may be
    #: sold (F4 of the 2026-11-12 loss reading: the anti-churn guard blocked the only surviving answer); defence
    #: towers stay unsellable. False: the guard applies there too (as before)
    emergency_sells_recent_farms: bool = True
    #: R4 buys no farm / bank in a round in which R2's emergency or "lethal" sold one for defence (the smoke game
    #: 2026-11-12: farm sold at t1758 for a Glue Gunner, a new farm bought by R4 at t1800). False: no such wait
    no_farm_rebuy_after_emergency_sale: bool = True
    #: F2 + F3 + F6 of the 2026-11-12 loss reading (one challenger): R2, its emergencies (bank withdrawal, farm
    #: sale) and R3 choose the largest net value (``life price x (expected_leak(hold) - expected_leak(row)) - priced
    #: cost``) among the rows that pass the death floor (R3: only a net above 0); "lethal" takes the lowest P(death)
    #: with ``lethal_p_band`` ties to the largest net; rows that do not lower the expected leak by ``min_leak_drop``
    #: lives are dropped, the best free row is compounded into the chosen paid row, and R3 triggers on the hold's
    #: expected leak above ``r3_leak_trigger``. False: core-fix3's choices exactly
    leak_priced_defence: bool = True
    #: dollars per life at 150 lives (scaled by 150 / our lives); no trusted price yet: a parameter (tuner $5-100)
    life_price: float = 20.0
    #: "lethal": rows within this P(death) of the lowest are tied (the tie goes to the largest net value)
    lethal_p_band: float = 0.02
    #: F3: a row whose expected leak is not at least this many lives below the hold's is no answer
    min_leak_drop: float = 1.0
    #: F6: R3 acts while the hold's expected leak (lives) is above this
    r3_leak_trigger: float = 0.0
    #: core-fix3's ``defence_floor_share`` (R3's dollar trigger), used only when ``leak_priced_defence`` is False
    defence_floor_share_v1: float = 0.5
    #: B7 (loss reading 2026-11-13 §7.5): ``min_leak_drop`` never drops a row whose P(death) passes the floor while
    #: the hold's fails. False: the leak filter alone (as before)
    keep_passing_rows: bool = True
    #: B8: an ANSWER row whose ``base_tick`` is older than the hold row's is not compared with that hold (kept in the
    #: table, neither chosen nor counted as a saving; it waits for its own reading on the hold's root). False: every
    #: row is compared (as before)
    same_root_rows_only: bool = True
    #: B5: in a fork where we die the expected leak reads the leak uncapped by our lives (``lives_uncapped``: a later
    #: death reads less, ``DefenceLab._uncapped``), so a row that delays the death saves lives against the hold.
    #: False: a dead fork reads the lives we had (as before)
    uncapped_leak: bool = True
    #: B5: in "lethal" a row that lowers neither P(death) nor the capped leak (it only delays the death) is a candidate
    #: only when its net value (life price x uncapped lives saved - priced cost) is at least this many dollars; the
    #: replay DUDOLCK/0@12374 spent $1,900 / $1,250 / $1,400 / $2,000 on rows saving 1-5 uncapped lives without it.
    #: ``-inf``: any such row (B5 as first built)
    delay_net_min: float = 0.0
    #: B6 (loss reading 2026-11-13 §7.5): R2's emergency and "lethal" may take a deep row (``AnswerSpec.deep``) of a
    #: standing tower (not a place row: its tiers are deferred) that sells our other defence towers (not its own, none
    #: placed / tiered in the last two rounds) when its cost is at least ``swap_min_x`` x their sell value; the
    #: decision records them (``p1.swap_sold``, flag ``swap_sold:<ids>``).
    #: The player passes both to the DefenceLab, which then also makes the swap rows. False: no defence sale (as before)
    swap_defence_sells: bool = False
    swap_min_x: float = 2.0
    #: enact-fix (2026-11-13: DUDOLCK/0@12374 t13478, a sell-funded R2 row cancelled by the next decision after its
    #: sale, the next rows selling more farms): a chosen defence row whose first action went out is a transaction.
    #: The player (``TablesPlayer``) completes its remaining actions before another defence row (a later choice is
    #: queued behind it; a passing hold cancels it only with ``inflight_hold_cancels``) and hands the core its pending
    #: cash (``CoreContext.inflight``): the core chooses on cash + the proceeds still due - the spend still due, and
    #: leaves out every defensive row
    #: that upgrades a (tower, path) the in-flight row upgrades or sells / names a tower it sells (p1 ``inflight``,
    #: flag ``inflight_guard``). False: as before (a p1 / lethal / kill choice cancels the running queue)
    inflight_guard: bool = True
    #: with ``inflight_guard``: a passing hold (``how`` ``hold``) cancels the in-flight row's remaining actions. Off
    #: by default: in DUEKEUL/1@9916 it cancelled a sell-funded chain at t10048 right after its farm sale landed (the
    #: proceeds went to eco sends; the next lethal decision sold another farm), the very defect the guard is for
    inflight_hold_cancels: bool = False
    #: with ``inflight_guard``: while a defence row is in flight (an action of it still due) and our lives are not
    #: falling, no defence row funded by a sale is chosen: the rows (the hold too) were read on roots without the
    #: in-flight row's remaining actions, so they read a death the in-flight row answers (DUEKEUL/1@9916 t10192: farm
    #: 25 sold for a new Sub 3 ticks before the in-flight Sub 0-3 landed). False: sale-funded rows stay eligible.
    #: Round 10 decision B: only while the hold's P(death) is at most ``read_hold_pdeath`` (over it, every sale stays
    #: available: no root without recourse)
    inflight_no_new_sales: bool = True
    #: round 10 decision B (no root without recourse): every root's line options include every sale of ours not in
    #: flight and every reaction of the live reaction's catalogue (``options.recourse_options``); False = off
    line_recourse: bool = True
    #: B3 (round-1 reading 2026-11-13 §7): the spikes' spot and tick come from forks. The DefenceLab makes at most
    #: ``spike_rows_max`` Red Hot Spikes ANSWER rows (``opening.spike_spots``: route fractions of every lane the
    #: current round's natural bloons take, then our sent route's ``RHS_FRACTION`` point; no stored point is read),
    #: each moved by a seeded ``spike_jitter_px`` (kept only where the moved point is placeable; the row forks the
    #: moved point); R2's power branch reads them. Pre-M1 (``lines_decide`` False) R0 also takes the spikes in rounds
    #: 1-2 when the hold's expected leak of the current round ("now") is above 0, the row with the lowest expected leak
    #: (tie: the later spot on the natural lane), and only when it is below the hold's; with the lines on, the spikes
    #: are L's power options (every spot of ``spike_spots``, no cap; ``spike_jitter_px`` applies). False: the random
    #: tick and route fraction (``spike_draws``) and the one row at ``RHS_FRACTION`` (as before)
    spikes_by_fork: bool = True
    spike_rows_max: int = 6
    spike_jitter_px: float = 6.0
    #: B4 (a) (round-1 reading §7, H3 cause 2: R0 held "waiting for $1,200" with $610-670 in hand to the end of round
    #: 1, the farm tier never reached): while R0 waits for cash for its next step, R6 / R3 / R4 / R5 act on a spend
    #: that moves that step's purchase by at most this many ticks (the payouts it needs, recomputed from our cash and
    #: income per payout, may grow by ``opening_delay_max_ticks // payout period``). 0: R0 holds while it waits (as
    #: before)
    opening_delay_max_ticks: int = 360
    #: B4 (b) (D2: R0 re-bought the farm R2 had sold): False: an opening place step (and its upgrade steps) of a tower
    #: type that R2's emergency or "lethal" sold this match is done. True: R0 buys it again (as before)
    opening_rebuys_sold: bool = False
    #: B2 (round-1 reading §7, D1: the round-1 farm, valued "eco_value 978 at end", was sold 30-70 ticks into round 2
    #: in 8 of 8 games read): when a farm move's own ANSWER row (the board after the purchase) fails the floor at +1
    #: or +2 and no cash answer passes there with the cash the purchase leaves (only sale-funded rows would), R4 and
    #: R0's farm step value it only to that horizon: the bananas it adds until then (rate added x the rounds to the
    #: horizon x the collect rate) less what the forced sale loses (price x (1 - the sell modifier)); R4 takes it only
    #: above 0, R0 lets the other rules act instead. Real quantities only. False: ``eco_value`` at ``eco_horizon``
    #: (as before)
    farm_value_to_forced_sale: bool = True
    #: the round-2 brief beside B1 (round-1 reading §7 B2, D1: DUACGGB/0 sold its farm with a frozen hold of 0 on
    #: "worst threat 40xBlueSpaced1 p 0.086"): R2's emergency sales (farm-sell funded rows) and the "lethal" rows that
    #: sell are taken only while a rush of his is on our field: the RBE of his sent bloons alive on our track plus the
    #: waves in our send queue at least ``emergency_sale_rush_rbe`` (the live policy's sell gate, ``ReactionConfig
    #: .sell_rush_only`` / ``min_rbe``; owner 2026-11-04: "sell if it DOES come"), or when the hold's natural fork
    #: alone kills us (the natural round is no hypothesis). A natural leak short of death is not a rush; a state the
    #: core cannot read keeps the sale. False: a weighted hypothetical rush may fund a sale (as before)
    emergency_sale_needs_rush_on_field: bool = True
    emergency_sale_rush_rbe: float = 60.0
    #: B1 (round-1 reading §7, the coordinator's decisions and the owner's rule of 2026-11-13: no table of stored
    #: moves): R0's next purchase in the opening is chosen by fork among candidates generated from the live position
    #: (``decision_core.opening_fork.generate``: each placement of a loadout type at each spot class of the lab's spot
    #: list and each next tier of a tower on our board, within cash + the income of ``opening_wait_ticks``; by cost
    #: descending, at most ``opening_candidates_max`` rows). The DefenceLab forks each on every new root (queued first;
    #: the natural rounds to ``tick + opening_fork_ticks``: the purchase as soon as the cash allows, then the greedy
    #: eco continuation) plus "open:stop" (no purchase at all); R0 takes the row of the largest value, cash + bananas
    #: on the ground + bank balances + the board's sell value + (income per payout x the payouts in a round + farm
    #: income per round) x ``opening_value_rounds`` (``payouts_per_round``) - the life price x the fork's lives lost,
    #: and enacts that purchase, re-chosen every decision; "open:stop" ends the opening. No row of the hold's root yet:
    #: R0 waits as it waits for cash (B4's cap). False: today's stored line (``opening.opening_steps``)
    opening_by_fork: bool = True
    opening_candidates_max: int = 6
    #: B1: the wait R0 tolerates for a candidate: its cost may reach our cash + the income of the payouts in this many
    #: ticks (720: two payouts, the round-0 farm's $1,100 from $650 at $250 a payout)
    opening_wait_ticks: int = 720
    opening_value_rounds: int = 5
    opening_fork_ticks: int = 2400
    #: the round length the opening forks see (ticks): the median length of rounds 1 and 2 in the 232 round-1 ladder
    #: games of 3ba5196 (round 1 1,350.5, round 2 1,243.5, both 1,269; ``economy.ledger.round_ticks`` models 821 /
    #: 669, spawn window + gap only, without the clearing); with the 360-tick payout 3.525 payouts a round
    opening_round_ticks: float = 1269.0
    #: M1 of the decision design (``docs/league/DECISION_DESIGN_2026-11-13.md`` §6): the line block L replaces R0 (the
    #: opening), R3 (pre-emptive defence) and R4 (farms): on every root of every round the DefenceLab forks the line of
    #: every option generated from the position (``decision_core.options.generate``: placements, next tiers, target
    #: boards, spikes, each payable now or saved for before the horizon) and the wait line, to the start of round
    #: ``rnd + line_horizon_rounds`` (``line_horizon_cap_ticks`` at most), at most ``line_rows_max`` options; L takes
    #: the line of the largest value (``decision_core.value``: the dollar margin of both sides' forward wealth and
    #: lives while ``win_scale_by_round`` is unset) and enacts its first step, holds while it saves for it, and lets
    #: R6 / R7 / R5 act when the wait line is best. False: the pre-M1 rules (R0 / R3 / R4 and B1's opening rows) exactly
    lines_decide: bool = True
    line_rows_max: int = 16
    line_horizon_rounds: int = 2
    line_horizon_cap_ticks: int = 6000
    #: the evaluation's parameters (``value.ValueParams``, design §4.1 at their starting values): dollars per life at
    #: 150 lives by round (the one life price, ``value.life_price``; the ladder's ``LIFE_PRICE_BY_ROUND``), rounds of
    #: income past the fork by round, dollars per logit of winning by round (() = unset: the dollar margin), a power
    #: use's worth by round (() = 0), the ordering of dying lines, and the hard death floor as a named switch (None:
    #: off; a weight: a line whose dying rows weigh more is never chosen)
    life_price_by_round: tuple = ((1, 20.0),)
    fw_tail_rounds_by_round: tuple = ((1, 5.0),)
    #: round 10 decision C (the income tail): the income past a fork runs to the expected end of the match,
    #: ``tail(r) = max(fw_tail_min_rounds, fw_end_round - r)`` (``value.tail_rounds``; the ladder judge's end horizon);
    #: ``fw_tail_rounds_by_round`` stays the near horizon (the logged ``V_near``). None = the near horizon (before)
    fw_end_round: float | None = 20.0
    fw_tail_min_rounds: float = 5.0
    win_scale_by_round: tuple = ()
    use_worth_by_round: tuple = ()
    death_delay_eps: float = 0.01
    death_floor: float | None = None
    #: review item 6 (core-next 2026-11-13): a new send of his against us re-bases the DefenceLab this many ticks
    #: after its last base at the earliest (``LabRunner.rebase_on_send_min_ticks``; the player passes it). M2 (design
    #: §5.1: an event re-bases at once): 0
    rebase_on_send_min_ticks: int = 0
    #: coordinator 2026-11-13 (5): with ``use_worth_by_round`` unset a power use left is worth the placement price of
    #: the cheapest non-eco tower type of the loadout (what the same effect costs bought as a tower; the design's
    #: drill fit replaces it, M6). False: a use is free (M1)
    use_worth_cheapest_tower: bool = True
    #: coordinator (5): no power in the pre-game round 0 unless the wait line forecasts a leak before our first payout
    no_pregame_power: bool = True
    #: M2 (design §3.2-§3.4): the DefenceLab forks the wait line first, the previous root's best and unread options
    #: next, the rest by the evaluation's bound (``value.upper_bound``), and skips an option whose bound is below the
    #: best value read (``line_rows_max`` no longer applies). False: M1's capped round robin
    lines_bound_order: bool = True
    #: M2 (design §5.3): the least gain of the best line over the wait line that moves the bot, by round (dollars
    #: while the win scale is unset); ((1, 0.0),) = off
    act_margin_by_round: tuple = ((1, 0.0),)
    #: coordinator (2), until M4: R2 may not spend the cash the chosen save line holds unless a rush of his is on
    #: our field, queued or in flight (``his_sends``, ``emergency_sale_rush_rbe``). False: R2 spends it (M1)
    r2_keeps_saved_cash: bool = True
    #: M3 (design §1.3, §1.4, §3.3): the line forks play scenarios: the natural rounds with his stream going on, and
    #: his rushes of the THREAT rows weighted by the send model; our reaction (the self policy) answers inside every
    #: fork; staged (wait on every scenario; an option on the natural rounds and wait's worst scenario, the best three
    #: on the rest; an unread scenario at wait's row plus the option's dFW). Needs ``lines_bound_order``. False: M2
    lines_scenarios: bool = True
    #: the line scenarios (M3), the answers as options (M4) and (``live_react_priced`` False) the live reaction apply
    #: from this round on; before it
    #: the core behaves as with ``lines_scenarios`` False. Fitted on the round-1 ladder 2026-11-14 (64 -> 70 of 87
    #: seats with the scenarios off in rounds 1-2); 0 or 1 = from the start (before)
    lines_scenarios_from_round: int = 3
    #: M3: a rush family's mass over the horizons now / +1 / +2 payouts of his: "equal" (thirds, the design's start)
    #: or "worst" (today's P1 reading: the worst horizon takes it all)
    threat_timing: str = "equal"
    #: M3: his sends seen on our track in the last this many ticks replayed in every line fork (``def-stream``'s
    #: replay, ``lab.defence.his_stream_rows``); 0 = no stream in the line forks
    stream_window_ticks: int = 600
    #: M3: the RBE of his sends started on our field that triggers our reaction in a line fork (the self policy's
    #: gate; ``emergency_sale_rush_rbe`` today, 60); None = the self policy's own arming
    pi_react_rbe: float | None = 60.0
    #: M3: the fixed template rushes (``opponent.sends.PRO_RUSH_ROUNDS``) as scenarios of their own in the line forks;
    #: False (the design): their mass goes with the rows left out at their horizon (R2's THREAT rows keep them)
    line_pro_templates: bool = False
    #: M4 (design §6 M4): R2 is removed: the ANSWER enumeration's rows (upgrade, chain, place, place_chain, deep,
    #: targeting, ability, power, sale-funded with farm and defence sales, compound) are options of the line forks,
    #: valued by the same ``V`` (one life price: ``life_price_by_round``), the DefenceLab forks no ANSWER row but the
    #: hold; a chosen answer is enacted whole (a transaction). Needs ``lines_scenarios``. False: M3 (R2 as before)
    answers_as_options: bool = True
    #: M4: at most this many of the enumeration's rows become options a root (its order); None = all
    line_answer_rows_max: int | None = None
    #: M5 (design §6 M5): sends are options: R5, R6, R7 are off; the economy moves (the eco chain, farm moves,
    #: withdrawals) are line options of the DefenceLab, the offence lab's RUSH rows are valued in L by the same V
    #: (our side: wait's row with the send's forward-economy change; his: each branch's lives lost, forced spend and
    #: death, design §2.4, [A-SEP]) from round 1. Needs ``answers_as_options``. False: M4 (R5 / R6 / R7 as before)
    sends_as_options: bool = True
    #: M5, until our rush in flight is a pending action of the root (design §5.2, not built): no new rush while our
    #: last one is being sent / on his field (``_V2Memory.rush_until``, ``rush_field_ticks``); False: off
    rush_in_flight_blocks: bool = True
    #: follow-up items 3-4 ([A-SEP], design §2.4): a send is a line like any other: the offence lab's RUSH rows are
    #: options of the DefenceLab's root (our side forked with the send under wait's scenarios, his side wait's cut by
    #: the offence branches; ``DefenceLab._rush_options``), valued by the one ``V`` against wait's row of the same
    #: root; L's separate send value (``_rush_value``) is off. Needs ``sends_as_options``. False: M5's ``_rush_value``
    sends_as_lines: bool = True
    #: follow-up item 1 (design §3.4): L holds while an unread option's bound (the lab's ``best_unread_ub``) is above
    #: the best value read on the root, unless a deadline comes first (``_read_deadline``); False: L acts on what is
    #: read (M5)
    read_before_act: bool = True
    #: item 1: the deadline's reach: wait's natural row leaks within this many ticks (the runner's longest gap between
    #: roots, ``runner.REBASE_TICKS``), our lives fall, or his sends on our field reach ``pi_react_rbe``
    read_deadline_ticks: int = 300
    #: item 1: the most reading holds in a row; then L acts on what is read (deadline ``read_holds:n``, counted in
    #: ``acted_before_read``) until a root is read to its bound. A root is read afresh at every decision with the same
    #: budget, so a hold does not read the options it lacks: in the M7 smoke (admissible bound: a wait-dead scenario
    #: bounds every option alive) 341 of 411 decisions were reading holds and $5,800 sat unspent at P(death) 0.2.
    #: None: no cap (holds until a deadline)
    read_hold_roots: int | None = 2
    #: round 3 item 4: a deadline too: hold's P(death) (the hold row's) above this; a reading hold never keeps cash
    #: unspent while the hold may die. None: off
    read_hold_pdeath: float | None = 0.05
    #: M8 (design §10): the chosen line is followed (``TablesPlayer._follow``): its fork's actions enacted at their
    #: ticks, a new decision only on a trigger (his unforeseen send, a life the fork did not lose, cash off by more
    #: than ``follow_cash_tol``, a step refused or later than ``follow_tick_tol``, the line's end, a round start, a
    #: line read better by the act margin, at least ``follow_act_margin``); ``read_hold_roots`` is dormant. False: M7
    #: (every period a decision). On by default after its first smoke (round 4)
    follow_line: bool = True
    follow_cash_tol: float = 500.0
    #: M9 (design §11): his side in our line forks: "static" (his board as it stands, M8), "typed" (his fitted
    #: defender type where it triggers), "mirror" (our own reaction policy for his seat, his leaks and our waves
    #: trigger it), "typed+mirror"; his cash between reactions follows the eco continuation our lines use
    line_his_policy: str = "typed+mirror"
    #: round 6 item 2: the line forks collect bananas every this many ticks (settled or near expiry), as the live
    #: player does (``search.player.RootPlayer._bananas``); 0: never (the fork's cash ran below the live game's)
    line_collect_ticks: int = 60
    #: round 7 item 6: his side in a line fork decides on an event (a wave of ours arriving on his field, a leak
    #: there, a result of his actions) or when a part asks, else every this many ticks; 0: every decision period
    line_his_quiet_ticks: int = 60
    #: round 8 item 1: a line fork's continuation buys no eco while a send of his is queued / in flight toward us or
    #: alive on our field (the reaction then sold the farms back at a loss: a 7,400 swing between roots 18 ticks apart)
    line_cont_hold_rush: bool = True
    #: round 9 item 1 (the typed mix): when the belief's second type weighs at least ``line_his_type2_min``, wait's
    #: row, every send row and the best ``line_his_types_top_rows`` rows of a root are forked again with his typed
    #: part played by that type; a row's V = w1 x V(top type) + w2 x V(second type) (the pair's weights normalised);
    #: a row that reads his side off wait's (a send, an option that sends nothing) is not forked again: its second
    #: view is its own read with his side off wait's second read (his type plays only his field); a row with neither
    #: moves by wait's (w2 x (V2 - V1) of wait). A minimum above 1: off; 0 rows: wait and the sends only
    line_his_types_top_rows: int = 3
    line_his_type2_min: float = 0.25
    #: round 9 item 3: his mirror's catalogue is built on his cash plus this many rounds of his income (the line's
    #: horizon), its own cash gate deciding inside the fork, and has the cash-only upgrades when he has no eco to sell;
    #: None: his cash at the root (a broke root had no mirror)
    line_his_mirror_cash_rounds: float | None = 2.0
    #: round 10 decision A: his typed part in our line forks treats a wave of ours as an eco send when the send
    #: catalogue gives it eco > 0 (the test our options use; False: the belief's Group-set rule), and fires its burst
    #: only when the threat on his field reaches this RBE within the reaction window (None: ``pi_react_rbe``; 0: the
    #: first non-eco wave, before round 10). A 5-pink spaced send of ours made his fork sell 16,800 of farms
    #: round 11: dormant (the danger trigger, ``react_danger``, replaces the eco test in every trigger)
    line_his_typed_eco_catalogue: bool = False
    line_his_typed_rbe: float | None = None
    #: round 10 decision A: his mirror (our reaction on his side) reads the same threat waves: our eco sends (the
    #: catalogue test above) never count toward its RBE gate; a leak they cause still triggers it. False: every wave
    #: of ours counts (round 7 to 9). r10a snowy t18480: 5 BlueSpaced1 eco sends made his fork sell 6,120 of farms
    #: and use a power in every row (wait jump 15,007). Round 11: dormant (``react_danger``)
    line_his_mirror_eco_filter: bool = False
    #: round 11 (coordinator: one trigger for every reaction): our reaction live and in the forks, his typed burst and
    #: his mirror in the forks fire on danger seen on the field (``opponent.danger``): a leak there, or live bloons
    #: past ``react_progress`` of their route whose RBE adds up to ``react_progress_rbe`` (None: ``pi_react_rbe``),
    #: read in the forks at most every ``react_check_ticks``. No wave is classed eco or rush. False: the triggers
    #: before (the RBE window of started waves, the round-10 eco filters behind their switches)
    react_danger: bool = True
    react_progress: float = 0.6
    react_progress_rbe: float | None = None
    react_check_ticks: int = 30
    #: the core holds a root's choice until wait's second-type read is in (as it holds for wait's row itself), unless
    #: our position is falling
    typed_mix_wait: bool = True
    #: round 9 item 2 (death continuity, ``value.ValueParams.lives_sigma_by_round``): the forecast's lives spread by
    #: round; a row's value is P_s x V_alive + (1 - P_s) x V_dead with P_s = Phi((L_min - 0.5) / sigma). A placeholder
    #: for the fit (parity data: fork lives against live lives at the horizon); () = the hard death
    lives_sigma_by_round: tuple = ((1, 5.0),)
    #: round 8 item 2: the round length a row's income per round is counted on ("ledger": the game data's, one clock
    #: for every row of a root; "fork": the fork's own measured round, before round 8)
    value_round_clock: str = "ledger"
    follow_tick_tol: int = 120
    #: round 5 item 2: the switch margin while ``act_margin_by_round`` is 0 (the value's units: dollars while
    #: ``win_scale_by_round`` is unset, win probability once it is fitted); a placeholder for the coordinator's value
    follow_act_margin: float = 250.0
    #: round 3 item 1: the line rows of earlier roots whose dependencies hold are carried to the new root (no fork;
    #: ``DefenceLab._carry_holds``: the round, both boards, lives, income, powers, pending actions, no new send either
    #: way, our cash within ``line_carry_cash_tol`` of its projection); False: every root is read from nothing
    line_carry: bool = True
    line_carry_cash_tol: float = 500.0
    #: round 3 item 2: the reading order (not the value): where wait dies, an option that adds defence and was not
    #: read on such a root is estimated at least this share of the way from wait's value to its bound; 0: off
    line_est_save_share: float = 0.5
    #: round 3 item 3: only an option that adds defence (or sells) is bounded alive where wait dies; the others take
    #: wait's death row (``value.option_bound`` ``saves``); False: every option bounded alive there. Off: not
    #: admissible: in the round-3 smoke 5 eco rows lived where wait died (a BananaFarm tier's fork 14 lives, wait's 0:
    #: its continuation bought a Glue Gunner and tiers where wait's bought farms)
    bound_saves: bool = False
    #: round 3 item 5 (reaction parity): the reaction (``DefenceLab`` self policy: live pi and every line fork's pi)
    #: is armed with the catalogue's targeting rows too (``target:Strong`` / ``target:First``); False: the monotone
    #: P1 kinds only. Off: the catalogue's rows switch every attack tower at once (the Glue Gunner to Strong / First
    #: on the first leak); the round-3 smoke with it on lost 131 lives (19-94), its forks' rows lost 13-17 lives in
    #: round 1 where they lost 0-5 without it
    react_targeting: bool = False
    #: item 2: the bound counts the sell-rule loss of the eco purchases wait's continuation made (``value.wait_back``
    #: ``eco_back``: the continuation's choices differ between forks; without it 22 of 6,301 read rows of the item-1
    #: smoke were above their bound, with it 1); False: only wait's defence purchases, powers and sales
    bound_eco_back: bool = True
    #: item 11 (design §3.3 items 3-4): an option that adds defence only takes wait's row of a scenario where wait
    #: loses no life and buys nothing (no fork; ``DefenceLab._line_inherit``); once a root is read, wait and its best
    #: two lines are forked one round further in the base scenario and compared on it (``DefenceLab._line_stage3``)
    line_inherit: bool = True
    line_stage3: bool = True
    #: the stage-3 reads on demand (``DefenceLab._line_stage3``): the rows other than wait given a stage-3 job per root;
    #: with ``lines_same_depth`` a row above wait is chosen only on its stage-3 advantage when wait has a stage-3
    #: read (held while its read is pending, skipped once the budget is spent or a deadline comes)
    line_stage3_max: int = 6
    #: a row is compared with wait only at the deepest depth both were read to: its advantage adv = V3(row) - V3(wait)
    #: for every row with its own stage-3 read when wait has one, V12(row) - V12(wait) (the stage-1/2 values before
    #: the stage-3 replacement) for every other row; the choice takes the allowed row of the largest adv above the act
    #: margin (logged per row: ``adv``, ``s3``; the chosen pair: ``depth``). False: the stage-3 values of the three
    #: are mixed with the stage-1/2 values of the rest (the choice before 2026-11-14)
    lines_same_depth: bool = True
    #: item 5 (design §1.4 item 2): the reaction inside a line fork is re-armed on the fork's board at the tick it may
    #: fire, so it sees the option's new towers (``LinePolicy.see_state``); False: armed on the root's board (M3)
    line_rearm: bool = True
    #: the reaction inside every line fork (the lab's self policy, trigger ``pi_react_rbe``) from round 1, as live
    #: (``live_react_priced``): the continuation's defence comes from the fork's own reaction on its own board. False:
    #: only from ``lines_scenarios_from_round`` (with the scenarios), the behaviour before 2026-11-14
    line_react_before_scen: bool = True
    #: item 6 (reaction parity): live, the player runs the reaction the line forks assume (the DefenceLab's self
    #: policy, trigger ``pi_react_rbe``) on the real match (``TablesPlayer._live_react``); False: only L reacts
    live_react: bool = True
    #: the live reaction is priced: its actions go out only when the core's latest line table of the round values the
    #: reaction's row ``line:react:<key>`` above every other line (wait included) by the act margin; else it waits,
    #: unconsumed, for the next period; live from round 1 (``lines_scenarios_from_round`` no longer gates it). False:
    #: issued unpriced from ``lines_scenarios_from_round`` on (before 2026-11-14)
    live_react_priced: bool = True
    #: the live reaction that stayed unpriced for this many ticks (no line table of the round, or no row for its key;
    #: a priced-out period in between starts the count again) is issued unpriced (``pi_unpriced_issued``): the recourse when the line reader returns nothing. None: it waits
    #: for a price without limit (the behaviour before 2026-11-14). A priced-out reaction (rows read, not best) waits
    live_react_unpriced_ticks: int | None = 120
    #: item 7 (design §5.2): our pending actions (an answer's rows still due, a rush's sends still to go, queued
    #: economy moves; issued or not) are stamped on the labs' fork base (both labs: his-side forks carry our rush in
    #: flight) and their spend leaves the core's cash; L chooses only on a root made after our last action. R9, the
    #: player's hold-back on rows that predate our action and ``rush_in_flight_blocks`` are dormant while it is on.
    #: Harness only (``own_schedule``): live, the queued rows are the loop's and are not stamped. False: as M5
    pending_in_root: bool = True
    #: item 8: every unlocked eco send is an economy option (``options.eco_send_options``; the modal eco chain among
    #: them), the dominated ones left out; False: the modal chain alone (M5)
    eco_sends_all: bool = True
    #: item 10: the offence lab forks its rush specs by their bound inside a priority tier (``OffenceLab._send_bounds``:
    #: his lives the RBE could take at ``LV``, the income added, less the price); False: by dominance class (M5)
    offence_bound_order: bool = True
    #: M7 (READINESS C4): every stored source enters as candidate options beside the generated ones, valued alike
    #: (``options.generate`` ``stored``: the pro line and every pro spot of ``loadout/plans/pro``, the pro spot book
    #: ``maps_ai/book_pro.json``, the pros' openings ``opening_lines.json``, the pros' spike points
    #: ``spike_points.json``); the log row's ``source`` names it. False: only the pro line (M5) and the spot classes
    stored_as_options: bool = True
    #: M7: placements at this many spots from the map's route per tower type (``options.route_spots``); 0: none
    route_spots: int = 3
    #: the match's random draws (the opening spikes' tick and route fraction; the spike jitter)
    seed: int = 1
    mem: _V2Memory = field(default_factory=_V2Memory, compare=False, repr=False)

    def reset(self) -> None:
        """A new match: the per-match state cleared."""
        self.mem.clear()

    def value_params(self, gd: Any = None, loadout: Sequence[str] = ()) -> Any:
        """The evaluation's parameters (``value.ValueParams``) from this core's fields; with ``use_worth_by_round``
        unset and ``use_worth_cheapest_tower`` a power use is worth the cheapest non-eco loadout tower's placement
        price (``gd`` and ``loadout`` needed; else 0)."""
        from bloonsim.decision_core.value import ValueParams

        uw = tuple(self.use_worth_by_round)
        if not uw and self.use_worth_cheapest_tower and gd is not None and loadout:
            c = cheapest_tower_price(gd, loadout)
            if c is not None:
                uw = ((1, float(c)),)
        return ValueParams(life_price_by_round=tuple(self.life_price_by_round),
                           fw_tail_rounds_by_round=tuple(self.fw_tail_rounds_by_round),
                           win_scale_by_round=tuple(self.win_scale_by_round),
                           use_worth_by_round=uw,
                           death_delay_eps=float(self.death_delay_eps), death_floor=self.death_floor,
                           round_clock=str(getattr(self, "value_round_clock", "ledger")),
                           lives_sigma_by_round=tuple(getattr(self, "lives_sigma_by_round", ()) or ()),
                           fw_end_round=None if getattr(self, "fw_end_round", None) is None
                           else float(self.fw_end_round),
                           fw_tail_min_rounds=float(getattr(self, "fw_tail_min_rounds", 5.0)))

    def _rush_value(self, r: Mapping[str, Any], wait: Mapping[str, Any], wait_v: Mapping[str, Any], gd: Any, rnd: int,
                    vp: Any, ours: Any) -> dict[str, Any] | None:
        """M5 (design §2.4, [A-SEP]): ``V`` of sending the RUSH row ``r``: per branch ``b`` of the offence lab (his
        reaction to it on his field) ``V_b`` from wait's margin ``D`` plus our change (its price, the income per
        payout it adds over the rounds to the horizon and the tail, the income of the farms it sells) less his (the
        lives he loses beyond the hold, at ``LV``; 20 % of his forced spend beyond the hold's, the sell rule's loss);
        his death in a branch: his ``W`` is 0. ``V = sum_b w_b V_b``. None without a branch."""
        from bloonsim.decision_core import value as VAL

        brs = [b for b in r.get("branches") or () if b.get("his_lives_lost") is not None
               and _num(b.get("weight"), 0.0) > 0.0]
        if not brs:
            return None
        sm = VAL.sell_modifier(gd)
        rt = float(wait.get("round_ticks") or 0.0)
        if rt <= 0.0:
            from bloonsim.economy import ledger as L

            rt = float(L.round_ticks(gd, max(1, int(rnd))))
        span = max(0, int(wait.get("end_tick") or wait["base_tick"]) - int(wait["base_tick"]))
        tail = VAL.tail_rounds(rnd, vp)  # round 10 decision C
        rounds = span / rt + tail
        spec = r.get("spec") or {}
        d_inc = -_num(spec.get("eco_cost"), 0.0)  # the income per payout the sends add (``-plan.eco``)
        mult = _num(getattr(ours, "income_multiplier", None), 1.0) if ours is not None else 1.0
        sold = {int(t) for t in r.get("sells") or ()}
        farm_loss = sum(float(f.rate_per_round) for f in (getattr(ours, "farms", ()) or ())
                        if int(f.tower_id) in sold) * VAL.COLLECT_RATE * rounds
        d_me = -_num(r.get("cost"), 0.0) + d_inc * mult * VAL.payouts_per_round(gd, rt) * rounds - farm_loss
        his0 = int(r.get("his_lives") or 0)
        h = r.get("hold") or {}
        hl, hs = int(h.get("his_lives_lost") or 0), _num(h.get("his_spend"), 0.0)
        w_me = float(wait_v.get("W_me", 0.0)) if "W_me" in wait_v else None
        tot = vs = ds = 0.0
        dead_w = 0.0
        for b in brs:
            w = _num(b.get("weight"), 0.0)
            lost = int(b.get("his_lives_lost") or 0)
            dead = his0 > 0 and lost >= his0
            d_lives = VAL.lives_value(max(0, his0 - hl), rnd, vp) - VAL.lives_value(max(0, his0 - lost), rnd, vp)
            d_spend = (1.0 - sm) * max(0.0, _num(b.get("his_spend"), 0.0) - hs)
            d = float(wait_v["D"]) + d_me + max(0.0, d_lives) + d_spend
            if dead:
                dead_w += w
                d = (w_me if w_me is not None else float(wait_v["D"])) + d_me  # his W is 0
            pr = VAL.win_prob(d, rnd, vp)
            v = d if pr is None else (1.0 if dead else float(pr))
            tot, vs, ds = tot + w, vs + w * v, ds + w * d
        if tot <= 0.0:
            return None
        return {"V": vs / tot, "D": ds / tot, "dead": False, "his_dead_w": dead_w / tot, "d_me": d_me,
                "branches": len(brs)}

    def _read_deadline(self, wait: Mapping[str, Any], state: Any, me: int, gd: Any, now: int,
                       falling: bool) -> str | None:
        """Item 1: why the root cannot wait for its unread options (None: it can): our lives fall now, wait's natural
        row leaks within ``read_deadline_ticks``, or his sends on our field (in flight, queued, alive) reach the
        reaction's gate (``pi_react_rbe``, else ``emergency_sale_rush_rbe``)."""
        if falling:
            return "lives_falling"
        lt = wait.get("leak_tick")
        if lt is not None and int(lt) <= int(now) + int(self.read_deadline_ticks):
            return f"leak_t{int(lt)}"
        if state is not None and gd is not None:
            from bloonsim.decision_core.his_sends import his_sends

            s = his_sends(state, me, gd)
            gate = self.pi_react_rbe if self.pi_react_rbe is not None else self.emergency_sale_rush_rbe
            if s.ok and float(s.rbe) >= float(gate) - 1e-9:
                return f"his_rush_rbe{float(s.rbe):.0f}"
        return None

    def _lines(self, snap: Any, hold: Mapping[str, Any], state: Any, me: int, ctx: CoreContext, rnd: int, now: int,
               cash: float, p1: dict[str, Any], flags: list[str], fin: dict[str, Any], *,
               rush_rows: Sequence[Mapping[str, Any]] = (), ours: Any = None, eco_ids: set[int] | None = None,
               recent: set[int] | None = None, falling: bool = False, scen_round_off: bool = False
               ) -> Decision | None:
        """L (M1): the line rows of the hold's root valued by ``value.row_value``; the decision of the best line's
        first step, a hold while saving for it or while this root's wait line is not back; None when the wait line
        is the best (the rules below act). ``cash``: after the in-flight rows' pending cash."""
        from bloonsim.decision_core import value as VAL
        from bloonsim.decision_core.options import WAIT_KEY
        from bloonsim.economy.sells import ECO_TOWERS
        from bloonsim.lab.answers import action_from_dict, price_actions

        gd = ctx.gd
        hb = int(hold["base_tick"])
        rows = [r for r in getattr(snap, "answer", ()) or () if r.get("kind") == "line"
                and int(r.get("base_tick", -1)) >= hb]
        if rows:
            top = max(int(r["base_tick"]) for r in rows)
            rows = [r for r in rows if int(r["base_tick"]) == top]  # one root's rows, never mixed
        info: dict[str, Any] = {"rows": len(rows), "root": None if not rows else int(rows[0]["base_tick"])}
        p1["lines"] = info
        wait = next((r for r in rows if r["key"] == WAIT_KEY and not r.get("refused")), None)
        if wait is None or gd is None:
            flags.append("lines_pending")
            return self._make(kind="hold", how="line", key="hold", actions=(), cost=0.0, sells=(),
                              reason=f"L: waiting for the wait line of this root ({len(rows)} line rows back)", **fin)
        if wait.get("round") is not None and int(wait["round"]) != int(rnd):
            # round 9 item 4: a root's rows are valued in the root's round, as the lab valued them (a decision made
            # after the round turned read the root of the round before at the next round's clock and prices: wait's
            # value moved 2,035 between two roots 30 ticks apart, baggage_claim t6354 / t6384)
            flags.append("lines_root_round")
            rnd = int(wait["round"])
        if (self.typed_mix_wait and float(wait.get("t2_w") or 0.0) > 0.0 and not falling
                and (wait.get("t2") or {}).get("type") != wait.get("t2_type")):
            # round 9 item 1: the root has a second type: its wait row's read under it is not back yet (24 of 79
            # decisions of the first smoke chose on the top type alone, the root's wait value then moved by w2 x 4,700)
            flags.append("lines_pending_t2")
            return self._make(kind="hold", how="line", key="hold", actions=(), cost=0.0, sells=(),
                              reason=f"L: waiting for the wait line's read under his second type "
                                     f"{wait.get('t2_type')} (w {float(wait.get('t2_w') or 0.0):.2f})", **fin)
        la = self.mem.last_action_tick
        if self.pending_in_root and la is not None and int(info["root"]) <= int(la) and not falling:
            # item 7 (design §5.2): our pending actions are part of a root made after them (the player stamps them on
            # the fork base); a root from before our last action does not know it: no choice on it (R9's work)
            flags.append("lines_root_predates_action")
            return self._make(kind="hold", how="line", key="hold", actions=(), cost=0.0, sells=(),
                              reason=f"L: the rows of root t{info['root']} predate our last action (t{int(la)}): "
                                     f"waiting for the root that carries it", **fin)
        try:
            loadout = tuple(state.config.loadouts[int(me)].towers) if state is not None else ()
        except (AttributeError, IndexError):
            loadout = ()
        vp = self.value_params(gd, loadout)
        # coordinator (5): no power in the pre-game round 0 unless the wait line leaks before our first payout
        lt, fp = wait.get("leak_tick"), wait.get("first_payout_tick")
        pregame_block = (bool(self.no_pregame_power) and int(rnd) == 0
                         and not (lt is not None and fp is not None and int(lt) <= int(fp)))

        if pregame_block:
            flags.append("lines_no_pregame_power")
        rush_n: list[int] = []

        def rush_extra(wsc: Mapping[str, Any]) -> list[tuple[Mapping[str, Any], Mapping[str, Any], bool]]:
            # M5: the sends of the offence lab's RUSH rows, valued by the same V against wait's row of this root
            busy = (self.rush_in_flight_blocks and not self.pending_in_root and self.mem.rush_until is not None
                    and int(now) < int(self.mem.rush_until))
            if busy:
                flags.append("rush_in_flight")
                return []
            wn = VAL.line_row_value(wait, gd, rnd, vp, wait_round_ticks=wait.get("round_ticks")) or {}
            wv = {"D": float(wsc["D"]), "W_me": float(wn.get("W_me", 0.0))}
            out = []
            for rr in rush_rows:
                if any(int(t) not in (eco_ids or set()) for t in rr.get("sells") or ()):
                    continue  # the offence lab funds a rush by eco sales only; a defence sale is not a send
                rv = self._rush_value(rr, wait, wv, gd, rnd, vp, ours)
                if rv is None:
                    continue
                pr = {"key": "rush:" + str(rr["key"]), "label": f"send {rr['key']}", "option": "rush",
                      "funding": str(rr.get("funding_tier") or ""), "cost": _num(rr.get("cost"), 0.0),
                      "lives_lost": None, "end_round": None, "base_tick": int(rr["base_tick"]), "rush_row": rr}
                out.append((pr, rv, True))
            rush_n.append(len(out))
            return out

        # the line table (``value.line_table``, the one definition the lab's stage-3 choice reads too): each row's
        # value against wait, allowed, the typed mix over his top two types (round 9 item 1), the stage-3 values and
        # each row's advantage over wait; the pre-game power block and the offence lab's rush rows are the core's
        same = bool(self.lines_same_depth)
        tab = VAL.line_table(rows, wait, gd, rnd, vp, timing=str(self.threat_timing), same_depth=same,
                             barred=(lambda r: r.get("option") == "power") if pregame_block else None,
                             extra=rush_extra if rush_rows else None)
        if tab is None:
            flags.append("lines_pending")
            return self._make(kind="hold", how="line", key="hold", actions=(), cost=0.0, sells=(),
                              reason=f"L: the wait line of root t{info['root']} is not readable", **fin)
        if rush_n:
            info["rush_rows"] = rush_n[0]
        rt_w = wait.get("round_ticks")
        mix = tab["mix"]
        if mix is not None:
            info["typed_mix"] = {"type": mix["type"], "w2": round(float(mix["w2"]), 4),
                                 "wait_v1": round(float(mix["v1"]), 2), "wait_v2": round(float(mix["v2"]), 2),
                                 "wait_v2_ref": round(float(mix["v2_ref"]), 2),
                                 "shift": round(float(mix["shift"]), 2), "how": dict(tab["how"])}
        meta = dict((getattr(snap, "meta", None) or {}).get("lines") or {})
        if meta and int(meta.get("base_tick", -1)) != int(info["root"]):
            meta = {}
        n_opt = rows[0].get("options") if rows else None
        unread = None if n_opt is None else max(0, int(n_opt) + 1 - len(rows))
        if meta:
            info["search"] = meta
            if meta.get("unread") is not None:
                unread = int(meta["unread"])  # M3: pruned options are not unread (the lab's count)
        # M2: the log carries every line row of a root once (both sides' end states, scenario, weight, stage, UB), at
        # the first decision that reads it
        lg = self.mem.lines_logged_root
        if not lg or lg[0] != info["root"]:
            lg = (info["root"], set())
        # M3: a row merged with its stage-2 scenarios is logged again
        # round 9 item 1: and once more when its second-type read joins it
        new = [r for r in rows if (r["key"], int(r.get("stage") or 1), bool(r.get("t2"))) not in lg[1]]
        if new:
            info["rows_full"] = [dict(r) for r in new]
            lg[1].update((r["key"], int(r.get("stage") or 1), bool(r.get("t2"))) for r in new)
        self.mem.lines_logged_root = lg
        # item 11 (design §3.3 item 4) and ``lines_same_depth``: the table's stage-3 values and each row's advantage
        # over wait at the deepest depth both were read to, (adv, at stage 3, wait's value there)
        flags.extend(tab["flags"])
        if tab["s3_applied"]:
            info["stage3"] = {k: round(float(v), 2) for k, v in tab["v3"].items()}
        scored = [(float(e["V"]), float(e["D"]), e["row"], e["rv"], bool(e["allowed"])) for e in tab["scored"]]
        order = [(float(e["V"]), float(e["D"]), e["row"], e["rv"], bool(e["allowed"])) for e in tab["entries"]]
        adv: dict[int, tuple[float, bool, float]] = {id(e["row"]): (float(e["adv"]), bool(e["s3"]), float(e["wait_v"]))
                                                     for e in tab["entries"]}
        w12 = float(tab["w12"])
        vw = next(x for x in scored if x[2] is wait)
        # round 10 decision C: each row's value on the near horizon's tail too (the ladder judge's near measure; a
        # logged column, the choice reads V): the top type's read, before the typed mix and stage 3
        v_near: dict[str, float] = {}
        if getattr(vp, "fw_end_round", None) is not None:
            vpn = VAL.near_params(vp)
            for x in scored:
                r = x[2]
                if r.get("rush_row") is not None:
                    continue
                try:
                    if r.get("scen_def") or r.get("send"):
                        rn = VAL.line_scen_value(r, gd, rnd, vpn, wait=None if r is wait else wait,
                                                 dfw=float(r.get("dfw") or 0.0), timing=str(self.threat_timing),
                                                 wait_round_ticks=rt_w)
                    else:
                        rn = VAL.line_row_value(r, gd, rnd, vpn, wait_round_ticks=rt_w,
                                                ref_end_tick=None if r is wait else wait.get("end_tick"))
                except Exception:  # noqa: BLE001 - a logged column never stops the choice
                    rn = None
                if rn is not None:
                    v_near[str(r["key"])] = float(rn["V"])
        info.update(options=n_opt, unread=unread, wait_value=round(vw[0], 2),
                    values=[{"key": x[2]["key"], "label": x[2].get("label"), "funding": x[2].get("funding"),
                             "cost": x[2].get("cost"), "V": round(x[0], 2), "D": round(x[1], 2),
                             "lives_lost": x[2].get("lives_lost"), "dead": bool(x[3]["dead"]),
                             "end_round": x[2].get("end_round"), "allowed": bool(x[4]),
                             "s3": bool(adv[id(x[2])][1]), "adv": round(adv[id(x[2])][0], 2),
                             **({"V1": round(float(x[3]["V1"]), 2)} if "V1" in x[3] else {}),
                             **({"t2_how": x[3]["t2_how"]} if x[3].get("t2_how") else {}),
                             **({"V_near": round(v_near[str(x[2]["key"])], 2)} if str(x[2]["key"]) in v_near
                                else {}),
                             **({"scen_read": x[3]["read"], "scen_est": x[3]["est"],
                                 "e_lives_lost": round(float(x[3]["e_lives_lost"]), 2),
                                 "dead_w": round(float(x[3]["dead_w"]), 4)} if "per" in x[3] else {})}
                            for x in order])
        if unread:
            flags.append(f"lines_unread:{unread}")

        def top_note(k: int = 5) -> str:
            if same:
                return "; ".join(f"{x[2].get('label')} {adv[id(x[2])][0]:+,.0f}" for x in order[:k])
            return "; ".join(f"{x[2].get('label')} {x[0]:,.0f}" for x in scored[:k])

        margin = float(VAL.by_round(self.act_margin_by_round, rnd, 0.0) or 0.0)
        # the stage-3 rule (``lines_same_depth`` and ``line_stage3``): when wait carries a usable stage-3 read, a row is
        # chosen over wait only on its advantage measured at stage 3 (the offence lab's rush rows, which cannot have
        # one, excepted); the lab reads the first candidate on demand (``stage3_state`` of its meta)
        s3_rule = same and bool(self.line_stage3)
        w3_ok = tab["w3"] is not None
        no_s3 = {id(e["row"]) for e in tab["entries"] if not e["can_s3"]}
        st3 = str(meta.get("stage3_state") or "done") if meta else "done"
        if meta and meta.get("stage3_state") is not None:
            info["stage3_state"] = st3
        # wait has no usable stage-3 read: its job is out, or none yet while the lab is about to submit one (every
        # option not yet read or pruned): held as for a pending job; a refused read or stage 3 off: stage 1/2
        s3m = (meta.get("stage3") or {}) if meta else {}
        w3_pending = bool(meta) and s3_rule and not w3_ok and (
            (WAIT_KEY in s3m and s3m.get(WAIT_KEY) is None) or (WAIT_KEY not in s3m and st3 == "pending"))
        # D: the engine's global power lock since our last power: a row that starts with a power is not chosen
        plock_n = _power_lock_ticks(gd)
        plock = self.mem.power_tick is not None and plock_n > 0 and int(now) - int(self.mem.power_tick) <= plock_n
        if not plock and state is not None:
            # the engine's own lock (a power the live reaction fired is not in ``mem.power_tick``)
            try:
                plock = float(getattr(state.players[int(me)], "global_power_lock", 0.0) or 0.0) > 0.0
            except Exception:  # noqa: BLE001 - a stand-in state: the memory's lock only
                plock = False

        def choosable(x: Any) -> bool:
            if not x[4] or x[2].get("refused"):
                return False
            if plock and x[2] is not wait and _line_power(x[2]):
                return False
            if (s3_rule and w3_ok and st3 != "budget" and x[2] is not wait and id(x[2]) not in no_s3
                    and not adv[id(x[2])][1]):
                return False
            return True

        # ``live_react_priced``: this decision's line table, for the live reaction's price (the same V as the choice)
        self.mem.line_table = {
            "root": info["root"], "round": int(rnd), "tick": int(now), "margin": margin,
            # ``lines_same_depth``: each line's advantage over wait at the depth both were read to (wait: 0); only the
            # rows the choice may take (the stage-3 rule, the power lock), every other read row barred
            "values": {str(x[2]["key"]): (float(adv[id(x[2])][0]) if same else float(x[0]))
                       for x in scored if choosable(x)},
            "barred": {str(x[2]["key"]) for x in scored if not choosable(x)}}
        self.mem.saving = None
        # follow-up item 1 (design §3.4): the root does not act while an unread option's bound is above the best value
        # read; a deadline (a leak or his rush on our field before the next root) acts on what is read, counted
        bu = meta.get("best_unread_ub") if meta else None
        n_unread = int(meta.get("unread") or 0) if meta else 0
        if same:
            # the lab's bound is on the stage-1/2 scale (``line_ub``, the unread options have no stage-3 read): wait's
            # stage-1/2 value plus the best advantage read
            advs = [adv[id(x[2])][0] for x in scored if x[4]]  # id: a dict key, never an order
            best_read = w12 + max(advs, default=0.0)
        else:
            best_read = max((x[0] for x in scored if x[4]), default=vw[0])
        if self.read_before_act and bu is not None and n_unread > 0 and float(bu) > best_read + 1e-6:
            dl = self._read_deadline(wait, state, me, gd, now, falling)
            hpd = _num(p1.get("hold_p_death"), 0.0) if isinstance(p1, Mapping) else 0.0
            # before lines_scenarios_from_round the hold's P(death) (the scenario reading) is no deadline
            if dl is None and self.read_hold_pdeath is not None and not scen_round_off \
                    and hpd > float(self.read_hold_pdeath) + 1e-12:
                dl = f"hold_p_death{hpd:.3f}"
            if dl is None and self.read_hold_roots is not None and not self.follow_line \
                    and self.mem.reading_holds >= int(self.read_hold_roots):
                dl = f"read_holds:{self.mem.reading_holds}"
            if dl is None:
                self.mem.reading_holds += 1
            info["reading"] = {"unread": n_unread, "best_unread_ub": round(float(bu), 2),
                               "best_read": round(best_read, 2), "deadline": dl}
            if dl is None:
                flags.append(f"lines_reading:{n_unread}")
                return self._make(kind="hold", how="line", key="hold", actions=(), cost=0.0, sells=(),
                                  reason=f"L: reading this root: {n_unread} options unread, the best bound "
                                         f"{float(bu):,.0f} above the best value read {best_read:,.0f} "
                                         f"(top: {top_note()})", **fin)
            abr = n_unread
        else:
            abr = 0
            self.mem.reading_holds = 0
        dl3: list[str | None] = []
        skip3: dict[str, int] = {}
        skip3_at: dict[str, int] = {}
        partial3 = False

        def deadline3() -> str | None:
            # the unread-options hold's deadline (no hold P(death) part), read once a decision
            if not dl3:
                dl3.append(self._read_deadline(wait, state, me, gd, now, falling))
            return dl3[0]

        # the stage-3 budget spent: a row with no stage-3 read is compared with wait at stage 1/2 on both sides, after
        # every row with a stage-3 advantage (a second pass over those rows, ``lines_stage12_on_budget``)
        on_budget: list[Any] = []
        seq, i, second = list(order), 0, False
        while True:
            if i >= len(seq):
                if second or not on_budget:
                    break
                seq, i, second = on_budget, 0, True
                flags.append(f"lines_stage12_on_budget:{len(on_budget)}")
            v, _dd, r, _rv, ok = seq[i]
            i += 1
            if not ok:
                continue
            a_r, deep_r, vwr = adv[id(r)]
            if not same:
                vwr = vw[0]
            if r["key"] == WAIT_KEY or (a_r <= max(1e-9, margin) if same else v <= vw[0] + max(1e-9, margin)):
                if on_budget and not second:
                    i = len(seq)
                    continue
                info.update(chosen=WAIT_KEY)
                flags.append("lines_wait_best")
                return None
            if plock and _line_power(r):
                # D: inside the engine's global power lock a power is refused: the next row
                if "lines_power_global_lock" not in flags:
                    flags.append("lines_power_global_lock")
                continue
            if s3_rule and id(r) not in no_s3 and not deep_r and not second:
                if w3_ok and st3 == "budget":
                    on_budget.append(seq[i - 1])
                    continue
                if w3_ok:
                    # a row above wait read only at stage 1/2 while wait has its stage-3 read: held while its read is
                    # pending, else skipped (a deadline, or no read coming)
                    cut = False
                    if st3 == "pending":
                        dl = deadline3()
                        info["stage3_reading"] = {"row": r["key"], "adv12": round(a_r, 2), "deadline": dl}
                        if dl is None:
                            flags.append("lines_reading_stage3")
                            return self._make(kind="hold", how="line", key="hold", actions=(), cost=0.0, sells=(),
                                              reason=f"L: reading stage 3 of {r.get('label')} (its advantage "
                                                     f"{a_r:+,.0f} over wait read at stage 1/2 only; top: "
                                                     f"{top_note()})", **fin)
                        cut = True
                    # skipped: a deadline cut its pending read (``lines_no_stage3_deadline``), or no read is coming
                    # (the lab done: ``lines_no_stage3``)
                    tag = "lines_no_stage3_deadline" if cut else "lines_no_stage3"
                    skip3[tag] = skip3.get(tag, 0) + 1
                    if tag not in skip3_at:
                        skip3_at[tag] = len(flags)
                        flags.append(f"{tag}:{skip3[tag]}")
                    else:
                        flags[skip3_at[tag]] = f"{tag}:{skip3[tag]}"
                    continue
                if w3_pending and not partial3:
                    # wait's own stage-3 read is pending: held the same way; on a deadline compared at stage 1/2
                    dl = deadline3()
                    info["stage3_reading"] = {"row": WAIT_KEY, "adv12": round(a_r, 2), "deadline": dl}
                    if dl is None:
                        flags.append("lines_reading_stage3")
                        return self._make(kind="hold", how="line", key="hold", actions=(), cost=0.0, sells=(),
                                          reason=f"L: reading wait's stage 3 before {r.get('label')} (its advantage "
                                                 f"{a_r:+,.0f} read at stage 1/2; top: {top_note()})", **fin)
                    partial3 = True
                    flags.append("lines_stage3_partial")
            # the pair the choice compared: the row's and wait's value at the depth both were read to
            dep = {"adv": round(a_r if same else v - vwr, 2), "s3": bool(deep_r), "wait": round(vwr, 2)}
            if abr:
                flags.append(f"acted_before_read:{abr}")  # the deadline case only, with the count unread
                abr = 0
            if r.get("rush_row") is not None:
                # M5: a send of the offence lab: its sales, then its sends (and boost) at their offsets
                rr = r["rush_row"]
                if (self.rush_in_flight_blocks and not self.pending_in_root and self.mem.rush_until is not None
                        and int(now) < int(self.mem.rush_until)):
                    flags.append("rush_in_flight")
                    continue  # until our rush in flight is a pending action of the root (item 7)
                cost = _num(rr.get("cost"), 0.0)
                prc = _proceeds(ours)
                sells = [int(t) for t in rr.get("sells") or ()]
                got = sum(prc.get(t, 0.0) for t in sells)
                if cost > cash + got + 1e-6:
                    flags.append(f"lines_rush_unaffordable:{rr['key']}")
                    continue  # a send is not saved for (its timing is the root's): the next best
                acts = rush_actions(rr, state, int(me), gd, ours)
                info.update(chosen=r["key"], chosen_value=round(v, 2), first_cost=round(cost, 2), depth=dep)
                d = self._make(kind="rush", how="line", key=str(rr["key"]), actions=acts, cost=cost,
                               sells=tuple(sells),
                               reason=(f"L: send {rr['key']} value {v:,.0f} vs wait {vwr:,.0f} (his death in "
                                       f"{_num(_rv.get('his_dead_w'), 0.0):.0%} of the branches, our change "
                                       f"${_num(_rv.get('d_me'), 0.0):,.0f}; top: {top_note()})"), **fin)
                last = max((int(o) for o, _a in acts), default=0)
                self._remember(d, "rush_until", int(now) + last + int(self.rush_field_ticks))
                return d
            if r.get("spec"):
                # M4: an answer of the enumeration, enacted whole (its sales, then its purchases: a transaction);
                # payable when the cash and its own sales cover it, else saved for
                head = (f"L: line {r.get('label')} value {v:,.0f} vs wait {vwr:,.0f} (best of {len(scored)} lines "
                        f"read" + (f", {unread} unread" if unread else "") + f"; top: {top_note()})")
                cost = float(r.get("cost") or 0.0)
                got = sum(float(s[1]) for s in r.get("sells") or () if isinstance(s, (list, tuple)) and len(s) > 1)
                info.update(chosen=r["key"], chosen_value=round(v, 2), first_cost=round(cost, 2), depth=dep)
                if cost > cash + got + 1e-6:
                    info["saving"] = True
                    flags.append("lines_saving")
                    self.mem.saving = (str(r["key"]), float(cost - got), int(r["base_tick"]))
                    return self._make(kind="hold", how="line", key="hold", actions=(), cost=0.0, sells=(),
                                      reason=f"{head}: saving for it (${cost:,.0f}, cash ${cash:,.0f} + sales "
                                             f"${got:,.0f})", **fin)
                row = {"key": str(r["key"]), "spec": r["spec"], "cost": cost, "sells": r.get("sells") or []}
                if r.get("answer_kind") == "economy":
                    # M5: an economy move (the eco chain, a farm move, a withdrawal) is a line like any other
                    acts, fl = answer_actions(row)
                    flags.extend(fl)
                    return self._make(kind="economy", how="line", key=str(r["key"]), actions=acts, cost=cost,
                                      sells=tuple(int(s[0]) for s in row["sells"]),
                                      reason=f"{head}: the economy move ${cost:,.0f}", **fin)
                d = self._answer(row, how="line", reason=f"{head}: the answer ${cost:,.0f}"
                                 + (f" funded by sales ${got:,.0f}" if got else ""), **fin)
                if row["sells"]:
                    self._emergency_sale(d, row, state, me, rnd)
                return d
            try:
                act = action_from_dict(r["first_action"])
            except Exception:  # noqa: BLE001 - a row whose action cannot be rebuilt (noted): the next one
                flags.append(f"lines_unbindable:{r['key']}")
                continue
            n = type(act).__name__
            if n in ("PlaceTower", "UpgradeTower"):
                c = price_actions(state, me, gd, (act,)) if state is not None else r.get("first_cost")
                if c is None:
                    flags.append(f"lines_unbindable:{r['key']}")
                    continue
                cost = float(c)
            else:
                cost = 0.0
            info.update(chosen=r["key"], chosen_value=round(v, 2), first_cost=round(cost, 2), depth=dep)
            head = (f"L: line {r.get('label')} value {v:,.0f} vs wait {vwr:,.0f} (best of {len(scored)} lines read"
                    + (f", {unread} unread" if unread else "") + f"; top: {top_note()})")
            if cost > cash + 1e-6:
                info["saving"] = True
                flags.append("lines_saving")
                self.mem.saving = (str(r["key"]), float(cost), int(r["base_tick"]))
                return self._make(kind="hold", how="line", key="hold", actions=(), cost=0.0, sells=(),
                                  reason=f"{head}: saving for its first step (${cost:,.0f}, cash ${cash:,.0f})", **fin)
            typ = str(getattr(act, "tower", "") or "")
            if n == "UpgradeTower" and state is not None:
                t = state.sides[int(me)].towers.get(int(act.tower_id))
                typ = str(getattr(t, "type_name", ""))
            kind = "economy" if typ in ECO_TOWERS else "answer"
            return self._make(kind=kind, how="line", key=str(r["key"]), actions=((0, act),), cost=cost, sells=(),
                              reason=f"{head}: its first step ${cost:,.0f}", **fin)
        info.update(chosen=WAIT_KEY)
        flags.append("lines_wait_best")
        return None

    def drop(self, decision: Any = None) -> bool:
        """A decision that never ran (the player held it behind a running transaction, the live loop held or
        cancelled its transaction before any step went out): what that decision wrote to the memory (anti-churn
        label, touched / targeted towers, power / attack / rush ticks, the last-action tick) is undone, and nothing
        else. ``decision``: its token (``Decision.token``, the stamp on its actions), the Decision, or None for the
        newest decision. A value a later decision wrote over is kept (that decision's own undo then restores what
        was there before the dropped one). True when a record was found and undone."""
        m = self.mem
        if not m.undo:
            return False
        if decision is None:
            idx = len(m.undo) - 1
        else:
            tok = decision if isinstance(decision, str) else getattr(decision, "token", None)
            idx = next((i for i in range(len(m.undo) - 1, -1, -1) if m.undo[i]["token"] == tok), None)
            if idx is None:
                return False
        rec = m.undo.pop(idx)
        self._undo_keys(rec, list(rec["set"]), m.undo[idx:])
        return True

    def not_run(self, decision: Any, not_run: Sequence[Any], actions: Sequence[Any] = ()) -> list[str]:
        """Part of a decision never ran (the harness dropped its tail, the engine refused a step) while other steps
        did: the memory writes that depend only on the steps that did not run are undone, nothing else. The row's
        label ban is lifted (the row did not happen as chosen: the retry is free); a tower's "touched this round"
        mark / targeting mark only when no step that ran touched that tower; the power tick when no power use ran.
        The last-action tick stays (the steps that ran must be seen by the next rows). ``decision``: its token or
        the Decision; ``not_run``: the actions that did not run; ``actions``: all its actions (default: unknown, so
        every tower of ``not_run`` is undone). Returns the memory keys undone."""
        m = self.mem
        tok = decision if isinstance(decision, str) else getattr(decision, "token", None)
        idx = next((i for i in range(len(m.undo) - 1, -1, -1) if m.undo[i]["token"] == tok), None)
        if idx is None:
            return []
        rec = m.undo[idx]
        gone = {id(a) for a in not_run}
        ran = [a for a in actions if id(a) not in gone]

        def tids(acts: Sequence[Any], names: tuple[str, ...]) -> set[int]:
            out = set()
            for a in acts:
                n = type(a).__name__
                if n in names or (n == "TowerCommand" and "SetTargeting" in names
                                  and str(getattr(a, "command", "")) == "flight_path"):
                    if getattr(a, "tower_id", None) is not None:
                        out.add(int(a.tower_id))
            return out

        keys = [k for k in rec["set"] if k[0] == "acted"]
        keys += [("touched", t) for t in tids(not_run, ("UpgradeTower",)) - tids(ran, ("UpgradeTower",))]
        keys += [("targeted", t) for t in tids(not_run, ("SetTargeting",)) - tids(ran, ("SetTargeting",))]
        if any(type(a).__name__ == "ActivatePower" for a in not_run) and \
                not any(type(a).__name__ == "ActivatePower" for a in ran):
            keys += [("power_tick", None), ("spiked", None)]
        keys = [k for k in keys if k in rec["set"]]
        self._undo_keys(rec, keys, m.undo[idx + 1:])
        return [f"{k[0]}[{k[1]}]" if k[1] is not None else k[0] for k in keys]

    def _undo_keys(self, rec: dict, keys: Sequence[tuple], later: Sequence[dict]) -> None:
        """Undo ``rec``'s writes of ``keys`` (removed from it); a key a ``later`` record wrote over keeps its value
        and that record's prior is re-pointed to ours."""
        m = self.mem
        for k in keys:
            prior, mine = rec["set"].pop(k)
            over = next((r for r in later if k in r["set"]), None)
            if over is not None:
                over["set"][k][0] = prior  # the next writer of this field now restores what was before ours
            elif m.get(*k) == mine:
                m.put(k[0], k[1], prior)

    # ---- memory ----
    def _falling(self, now: int, lives: int | None) -> bool:
        m = self.mem
        m.lives = [(t, v) for t, v in m.lives if now - t <= self.falling_window_ticks]
        if lives is None:
            return False
        falling = any(int(v) > int(lives) for _t, v in m.lives)
        m.lives.append((int(now), int(lives)))
        return falling

    def _observe_board(self, state: Any, me: int, rnd: int) -> None:
        if state is None:
            return
        try:
            for tid, t in state.sides[int(me)].towers.items():
                if getattr(t, "kind", "tower") == "tower" and int(tid) not in self.mem.seen:
                    self.mem.seen.add(int(tid))
                    self.mem.touched[int(tid)] = int(rnd)
        except Exception:  # noqa: BLE001 - a stand-in state
            pass

    def _churn(self, label: str, now: int) -> bool:
        t = self.mem.acted.get(str(label))
        return t is not None and int(now) - int(t) < self.churn_ticks

    def _tgt_blocked(self, row: Mapping[str, Any], rnd: int) -> bool:
        for a in _spec_actions(row):
            n = str(a.get("type"))
            if n == "SetTargeting" or (n == "TowerCommand" and str(a.get("command")) == "flight_path"):
                if self.mem.targeted.get(int(a.get("tower_id", -9))) == int(rnd):
                    return True
        return False

    def _reserve_floor(self, rnd: int) -> float:
        """``reserve_by_round``'s dollars at ``rnd`` (the last entry whose round <= ``rnd``; none: 0)."""
        out = 0.0
        for r, usd in sorted((int(r), float(v)) for r, v in self.reserve_by_round):
            if r <= int(rnd):
                out = usd
        return out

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
        me = int(me)
        now = int(tick if tick is not None else (snap.published_tick or 0))
        mem = self.mem
        if mem.last_tick is not None and now < int(mem.last_tick) - 60:
            mem.clear()  # the clock went back: a new match
        mem.last_tick = now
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
            ours.cash if ours is not None else (state.players[me].cash if state is not None else 0.0)))
        falling = self._falling(now, _lives_of(obs, state, me))
        self._observe_board(state, me, rnd)
        floor = float(self.p_floor)

        def pd(r: Mapping[str, Any]) -> float:
            if falling:
                bh = r.get("p_death_by_horizon") or {}
                if "now" in bh:
                    return _num(bh.get("now"), 1.0)
            return _num(r.get("p_death_expected"), 1.0)

        hold_pd = pd(hold)
        hold_h = thaw(hold.get("p_death_by_horizon")) or {}
        base = dict(tick=now, round=rnd, table_versions=thaw(snap.table_versions), tables_version=int(snap.version))
        p1: dict[str, Any] = {"hold_p_death": round(hold_pd, 6), "p_floor": floor, "hold_passes": hold_pd <= floor,
                              "hold_by_horizon": hold_h, "lives_falling": bool(falling),
                              "horizon": "now" if falling else "worst of now/+1/+2",
                              "worst_threat": _worst_threat(threats)}
        flags: list[str] = []
        eco_ids = {int(f.tower_id) for f in getattr(ours, "farms", ()) or ()} if ours is not None else set()
        eco_ids |= {int(b.tower_id) for b in getattr(ours, "banks", ()) or ()} if ours is not None else set()
        bank_ids = {int(b.tower_id) for b in getattr(ours, "banks", ()) or ()} if ours is not None else set()
        bank_ids |= {int(f.tower_id) for f in getattr(ours, "farms", ()) or () if getattr(f, "is_bank", False)} \
            if ours is not None else set()
        recent = {int(t) for t, r in mem.touched.items() if int(r) >= rnd - 1}

        def sell_ids(r: Mapping[str, Any]) -> list[int]:
            out = []
            for s in r.get("sells") or ():
                out.append(int(s[0]) if isinstance(s, (list, tuple)) else int(s))
            return out

        def sells_ok(r: Mapping[str, Any]) -> bool:  # R1 / R9: eco towers only, none touched in the last two rounds
            return all(t in eco_ids and t not in recent for t in sell_ids(r))

        def emergency_sells_ok(r: Mapping[str, Any]) -> bool:
            # R2's emergency and "lethal": a farm / bank placed or tiered in the last two rounds may be sold
            # (``emergency_sells_recent_farms``); a defence tower never is, but by B6's swap (``swap_defence_sells``)
            ids = sell_ids(r)
            ok_eco = (lambda t: t in eco_ids) if self.emergency_sells_recent_farms else \
                (lambda t: t in eco_ids and t not in recent)
            if all(ok_eco(t) for t in ids):
                return True
            if not self.swap_defence_sells:
                return False
            spec = thaw(r.get("spec")) or {}
            own = {int(t) for t in spec.get("targets") or ()}
            dfn = [t for t in ids if t not in eco_ids]
            if not spec.get("deep") or spec.get("new_types") or any(t in own or t in recent for t in dfn):
                return False  # a place row's new tower tiers are deferred (answer_actions): no defence sale for it
            if not all(ok_eco(t) for t in ids if t in eco_ids):
                return False
            val = {int(s[0]): _num(s[1], 0.0) for s in r.get("sells") or () if isinstance(s, (list, tuple))
                   and len(s) > 1}
            return _num(r.get("cost"), 0.0) >= float(self.swap_min_x) * sum(val.get(t, 0.0) for t in dfn) - 1e-6

        # ---- enact-fix: the in-flight defence row (its pending cash, its towers and paths) ----
        inf = getattr(ctx, "inflight", None) if self.inflight_guard else None
        busy_paths: set[tuple[int, int]] = set()
        busy_sells: set[int] = set()
        if inf:
            ps, pp = _num(inf.get("spend"), 0.0), _num(inf.get("proceeds"), 0.0)
            busy_paths = {(int(t), int(p)) for t, p in inf.get("paths") or ()}
            busy_sells = {int(t) for t in inf.get("selling") or ()}
            p1["inflight"] = {"tokens": list(inf.get("tokens") or ()), "spend": round(ps, 2),
                              "proceeds": round(pp, 2), "cash_seen": round(cash, 2),
                              "paths": sorted(busy_paths), "selling": sorted(busy_sells)}
            cash = cash + pp - ps
            flags.append("inflight_guard")

        def inflight_clash(r: Mapping[str, Any]) -> bool:
            """The row upgrades a (tower, path) the in-flight row upgrades, or sells / names a tower it sells."""
            if not busy_paths and not busy_sells:
                return False
            if any(t in busy_sells for t in sell_ids(r)):
                return True
            for a in _spec_actions(r):
                tid = a.get("tower_id")
                if tid is None:
                    continue
                if int(tid) in busy_sells:
                    return True
                if str(a.get("type")) == "UpgradeTower" and (int(tid), int(a.get("path", -1))) in busy_paths:
                    return True
            return False

        defensive = [r for r in answers if r["key"] != "hold" and r.get("answer_kind") != "economy"
                     and not r.get("refused") and not self._churn(r["key"], now) and not self._tgt_blocked(r, rnd)]
        if busy_paths or busy_sells:
            clash = [r["key"] for r in defensive if inflight_clash(r)]
            if clash:
                defensive = [r for r in defensive if not inflight_clash(r)]
                p1["inflight"]["excluded"] = len(clash)
        # round 10 decision B: no root without recourse: the guard above blocks only a duplicate of what is in flight
        # (a sale of a tower being sold, any action on that tower, an upgrade of the same (tower, path)); new sales
        # wait for the in-flight row only while the hold is safe (P(death) <= read_hold_pdeath): when it is not, every
        # sale stays available
        rhp = self.read_hold_pdeath
        hold_unsafe = rhp is not None and hold_pd > float(rhp) + 1e-12
        if inf and hold_unsafe:
            p1["inflight"]["sales_open"] = round(hold_pd, 4)
        if inf and self.inflight_no_new_sales and not falling and not hold_unsafe:
            held_sales = [r["key"] for r in defensive if sell_ids(r)]
            if held_sales:
                defensive = [r for r in defensive if not sell_ids(r)]
                p1["inflight"]["sales_held"] = len(held_sales)
        if self.same_root_rows_only:
            # B8: a row read on an older root than the hold is not compared with it (it waits for its own reading)
            hb = int(hold["base_tick"])
            older = [r for r in defensive if int(r["base_tick"]) < hb]
            if older:
                defensive = [r for r in defensive if int(r["base_tick"]) >= hb]
                p1["older_root_rows"] = len(older)
        # ---- F2 / F3: the expected leak (raw fork lives, weighted by his rush masses) and net value ----
        lp = bool(self.leak_priced_defence)
        lives_now = _lives_of(obs, state, me) or 150
        leak_hs = ("now",) if falling else None
        _leaks: dict[str, float] = {}

        def leak(r: Mapping[str, Any]) -> float:
            k = str(r["key"])
            if k not in _leaks:
                _leaks[k] = expected_leak(r, lives=lives_now, horizons=leak_hs,
                                          uncapped=bool(self.uncapped_leak))
            return _leaks[k]

        hold_leak = leak(hold) if lp else 0.0
        price = float(self.life_price) * 150.0 / float(max(1, int(lives_now)))

        def saved(r: Mapping[str, Any]) -> float:
            return hold_leak - leak(r)

        _capped: dict[str, float] = {}

        def capped_saved(r: Mapping[str, Any]) -> float:
            """The lives saved with a dead fork read at the lives we had (B5 off: ``saved`` itself)."""
            if not self.uncapped_leak:
                return saved(r)
            for x in (hold, r):
                kx = str(x["key"])
                if kx not in _capped:
                    _capped[kx] = expected_leak(x, lives=lives_now, horizons=leak_hs)
            return _capped[str(hold["key"])] - _capped[str(r["key"])]

        def pcost(r: Mapping[str, Any]) -> float:
            return _num(r.get("priced_cost"), _num(r.get("cost"), 0.0))

        def net(r: Mapping[str, Any]) -> float:
            """The lives it saves at the life price, less its priced cost (dollars)."""
            return price * saved(r) - pcost(r)

        def best(rows: Sequence[Mapping[str, Any]]) -> Mapping[str, Any] | None:
            """The row with the largest net value (then more lives saved, cheaper, key); None: no row."""
            if not rows:
                return None
            return min(rows, key=lambda r: (-net(r), -saved(r), pcost(r), repr(r["key"])))

        if lp:
            # F3: an answer that does not lower the expected leak by min_leak_drop lives is no answer
            def keeps(r: Mapping[str, Any]) -> bool:
                if saved(r) >= float(self.min_leak_drop) - 1e-9:
                    return True
                # B7: a row that passes the floor while the hold fails is an answer whatever its leak reads
                return bool(self.keep_passing_rows) and hold_pd > floor and pd(r) <= floor

            dropped = [r["key"] for r in defensive if not keeps(r)]
            defensive = [r for r in defensive if keeps(r)]
            p1.update(hold_expected_leak=round(hold_leak, 3), life_price=round(price, 3),
                      leak_dropped=len(dropped))
        free_rows = [r for r in defensive if lp and not r.get("sells") and pcost(r) <= 0.0
                     and answer_category(r) != 3]
        best_free = min(free_rows, key=lambda r: (-saved(r), repr(r["key"]))) if free_rows else None

        def with_free(row: Mapping[str, Any]) -> Mapping[str, Any] | None:
            """F3: the best free row compounded into a chosen paid row (not one it conflicts with)."""
            if not lp or best_free is None or row is best_free or pcost(row) <= 0.0:
                return None
            mine = {int(a.get("tower_id")) for a in _spec_actions(row) if a.get("tower_id") is not None
                    and str(a.get("type")) in ("SetTargeting", "TowerCommand", "UseAbility", "SellTower")}
            theirs = {int(a.get("tower_id")) for a in _spec_actions(best_free) if a.get("tower_id") is not None}
            sold = set(sell_ids(row))
            return None if (mine & theirs) or (sold & theirs) else best_free

        def leak_note(row: Mapping[str, Any], extra: Mapping[str, Any] | None) -> str:
            s = (f"; expected leak {leak(row):.1f} vs hold {hold_leak:.1f} lives (saves {saved(row):.1f} for "
                 f"${pcost(row):,.0f}, life ${price:.1f}: net ${net(row):,.0f})")
            if extra is not None:
                s += f" + free {extra['key']} (saves {saved(extra):.1f})"
            return s

        # coordinator (2), until M4: the cash the chosen save line holds is not R2's unless his rush is here or coming
        held = 0.0
        if self.lines_decide and self.r2_keeps_saved_cash and mem.saving is not None:
            rush = self._rush_on_field(state, me, ctx.gd)
            nat = (thaw(hold.get("natural_lives_lost")) or {}).get("fork")
            nat_death = nat is not None and _num(nat, 0.0) >= float(lives_now) - 1e-9  # the natural round is no hypothesis
            if (rush is None or not rush[0]) and not nat_death:
                held = max(0.0, min(float(cash), float(mem.saving[1])))
                p1["r2_saved_cash_kept"] = {"line": mem.saving[0], "held": round(held, 2),
                                            "rush_rbe": None if rush is None else round(rush[1], 1)}
        cash_r2 = float(cash) - held
        cash_rows = [r for r in defensive if not r.get("sells") and _num(r.get("cost"), 0.0) <= cash_r2 + 1e-6]
        passing_cash = [r for r in cash_rows if pd(r) <= floor]
        nonpower = [r for r in passing_cash if answer_category(r) != 3]
        reserve_floor = self._reserve_floor(rnd)

        def reserve_of(rows: Sequence[Mapping[str, Any]]) -> float:  # the schedule, or the cheapest paid answer
            paid = [c for c in (_num(r.get("cost"), 0.0) for r in rows) if c > 0.0]
            return max(reserve_floor, min(paid, default=0.0))

        scen_on = bool(self.lines_scenarios) and int(rnd) >= int(self.lines_scenarios_from_round)
        m4 = bool(self.lines_decide and scen_on and self.answers_as_options)
        # before lines_scenarios_from_round the scenario reading is off in all its forms: the hold's P(death) (his
        # hypothetical rushes, the natural fork with our board frozen past the round) is no actor (R2), no reserve and
        # no reading deadline; L decides on the line table (the recourse options included)
        scen_round_off = bool(self.lines_decide and self.lines_scenarios) \
            and int(rnd) < int(self.lines_scenarios_from_round)
        # M4: no P(death) reading sets the reserve (the schedule alone, for R5 / R6 / R7 until M5)
        reserve = reserve_floor if (m4 or scen_round_off) else reserve_of(nonpower)
        p1.update(reserve=round(reserve, 2), reserve_floor=round(reserve_floor, 2), passing_cash=len(passing_cash))
        fin = dict(ctx=ctx, rnd=rnd, now=now, p1=p1, flags=flags, base=base, state=state)
        proceeds = _proceeds(ours)

        def affordable(r: Mapping[str, Any]) -> bool:  # cash + its own sells' proceeds pay its cost
            got = 0.0
            for s in r.get("sells") or ():
                if isinstance(s, (list, tuple)):
                    got += proceeds.get(int(s[0]), _num(s[1], 0.0) if len(s) > 1 else 0.0)
                else:
                    got += proceeds.get(int(s), 0.0)
            return _num(r.get("cost"), 0.0) <= cash_r2 + got + 1e-6

        # ---- R9: rows that predate our last action do not know it (they would choose it again) ----
        if mem.last_action_tick is not None and int(hold["base_tick"]) <= int(mem.last_action_tick) \
                and not (self.pending_in_root and self.lines_decide):
            waited = now - int(mem.last_action_tick)
            if not falling and waited < int(self.max_holdback_ticks):  # a decision max_holdback_ticks on is free
                return self._make(kind="hold", how="r9", key="hold", actions=(), cost=0.0, sells=(),
                                  reason=f"R9: the rows (hold t{int(hold['base_tick'])}) predate our last action "
                                         f"(t{mem.last_action_tick}): held back", **fin)
            flags.append("rows_predate_last_action")  # lives fall, or the hold-back ran out: the rows we have

        # ---- R2: the hold dies -> the cheapest passing answer (cash first, sells only in the emergency) ----
        # M4: R2 is off; the answers are line options (L below). Before lines_scenarios_from_round as well
        if hold_pd > floor and not m4 and scen_round_off:
            flags.append("r2_off_before_scen_round")
        if hold_pd > floor and not m4 and not scen_round_off:
            head = f"R2: hold P(death) {hold_pd:.3f} > {floor} ({p1['horizon']})"
            if nonpower and lp:
                row = best(nonpower)
                ex = with_free(row)
                cat = CATEGORY_NAMES[answer_category(row)]
                return self._answer(row, how="p1", extra=ex,
                                    reason=f"{head}: the passing cash answer with the largest net value, "
                                           f"{cat} {row['key']} P(death) {pd(row):.3f} "
                                           f"${_num(row.get('cost'), 0):,.0f}{leak_note(row, ex)}", **fin)
            if nonpower:
                row = self._prefer(nonpower)
                cat = CATEGORY_NAMES[answer_category(row)]
                return self._answer(row, how="p1", reason=f"{head}: cheapest passing cash answer, {cat} {row['key']} "
                                    f"P(death) {pd(row):.3f} ${_num(row.get('cost'), 0):,.0f}", **fin)
            # the engine refuses any power for PowerGlobalCooldown after our last one (Default: 4 s): rows that predate
            # that use (lives falling lifts R9) offered a second power 12 ticks later, refused power_locked (F7)
            lock_ticks = _power_lock_ticks(ctx.gd)
            locked = mem.power_tick is not None and lock_ticks > 0 and now - int(mem.power_tick) <= lock_ticks
            if locked:
                flags.append("r8_power_global_lock")
            power_ok = not locked and (falling or mem.power_tick is None
                                       or now - int(mem.power_tick) >= self.power_gap_ticks)
            powers = [r for r in passing_cash if answer_category(r) == 3]
            if powers and power_ok:
                if lp and self._spike_rows_on():
                    # B3: several spike spots: the one that saves the most (then the cheapest priced use)
                    row = min(powers, key=lambda r: (-saved(r), _num(r.get("priced_cost")), repr(r["key"])))
                else:
                    row = min(powers, key=lambda r: (_num(r.get("priced_cost")), repr(r["key"])))
                return self._answer(row, how="p1", reason=f"{head}; no cash answer passes without a power (R8): "
                                    f"{row['key']} P(death) {pd(row):.3f}", **fin)
            if powers:
                flags.append("r8_power_gap")
            # the emergency: a bank withdrawal that funds a passing answer, then farm sells, then the lowest P(death)
            wds = [m for m in ctx.economy_moves if getattr(m, "move", "") == "withdraw"
                   and not self._churn(m.key, now)]
            w_cash = sum(float(m.cash_now) for m in wds)
            if wds:
                fund = [r for r in defensive if r.get("sells") and pd(r) <= floor
                        and (answer_category(r) != 3 or power_ok)
                        and _num(r.get("cost"), math.inf) <= cash_r2 + w_cash + 1e-6]  # its sells are not enacted here
                if fund:
                    # leak-priced: the largest net value (item 7); else the cheapest
                    row = best(fund) if lp else min(fund, key=lambda r: (_num(r.get("cost")), repr(r["key"])))
                    acts, fl = answer_actions(row)
                    keep = [(o, a) for o, a in acts if type(a).__name__ != "SellTower"]
                    w_acts = [(0, a) for m in wds for _o, a in m.actions]
                    flags.extend(fl)
                    return self._make(kind="answer", how="p1", key=f"withdraw|{row['key']}",
                                      actions=_shift(w_acts + [(o + 1, a) for o, a in keep]),
                                      cost=_num(row.get("cost"), 0.0), sells=(),
                                      reason=f"{head}; emergency: no cash answer passes, the bank withdrawal "
                                             f"(${w_cash:,.0f}) funds {row['key']} P(death) {pd(row):.3f}"
                                             + (leak_note(row, None) if lp else ""), **fin)
            sale_ok = True
            if self.emergency_sale_needs_rush_on_field:
                rush = self._rush_on_field(state, me, ctx.gd)
                if rush is not None:
                    # the natural round is no hypothesis: its fork alone killing us lets a sale fund the answer
                    nat = (thaw(hold.get("natural_lives_lost")) or {}).get("fork")
                    nat_death = nat is not None and _num(nat, 0.0) >= float(lives_now) - 1e-9
                    p1["rush_on_field"] = {"rbe": round(rush[1], 1), "on": bool(rush[0]),
                                           "min_rbe": float(self.emergency_sale_rush_rbe),
                                           "natural_death": bool(nat_death)}
                    sale_ok = bool(rush[0]) or bool(nat_death)
                    if not sale_ok:
                        flags.append("r2_no_rush_on_field_no_sale")
            farm = [r for r in defensive if r.get("sells") and emergency_sells_ok(r) and pd(r) <= floor
                    and (answer_category(r) != 3 or power_ok) and affordable(r)] if sale_ok else []
            if farm and lp:
                # farms before banks, then the largest net value (priced cost: the sells fund it)
                row = min(farm, key=lambda r: (any(t in bank_ids for t in sell_ids(r)), -net(r), -saved(r),
                                               pcost(r), repr(r["key"])))
                ex = with_free(row)
                d = self._answer(row, how="p1", extra=ex,
                                 reason=f"{head}; emergency: no cash answer passes, the passing answer funded by "
                                        f"farm sells with the largest net value {row['key']} P(death) "
                                        f"{pd(row):.3f}{leak_note(row, ex)}", **fin)
                self._emergency_sale(d, row, state, me, rnd)
                return d
            if farm:
                row = min(farm, key=lambda r: (any(t in bank_ids for t in sell_ids(r)), _num(r.get("cost")),
                                               repr(r["key"])))
                d = self._answer(row, how="p1", reason=f"{head}; emergency: no cash answer passes, the cheapest "
                                 f"passing answer funded by farm sells {row['key']} P(death) {pd(row):.3f}", **fin)
                self._emergency_sale(d, row, state, me, rnd)
                return d
            # never a row we cannot pay (cash + its own sells' proceeds); the hold is always eligible
            pool = [r for r in defensive if emergency_sells_ok(r) and (answer_category(r) != 3 or power_ok)
                    and affordable(r) and (sale_ok or not sell_ids(r))] + [hold]
            if lp:
                # nothing passes the floor: the lowest P(death) among the affordable rows that lower P(death) or the
                # expected leak; rows within lethal_p_band of it are tied and the tie goes to the largest net value;
                # never the hold while such a row exists
                # B5: a row whose only gain is a later death (its saving is on the uncapped leak alone) is a candidate
                # only when that saving pays for it (net >= delay_net_min)
                cand = [r for r in pool if r is not hold and (
                    pd(r) < hold_pd or capped_saved(r) > 0.0
                    or (saved(r) > 0.0 and net(r) >= float(self.delay_net_min) - 1e-9))]
                row = hold
                if cand:
                    pmin = min(pd(r) for r in cand)
                    row = best([r for r in cand if pd(r) <= pmin + float(self.lethal_p_band) + 1e-12])
                ex = with_free(row) if row is not hold else None
                why = (f"{head}; emergency: nothing passes, the lowest P(death) (band {self.lethal_p_band:g}) with the "
                       f"largest net value {row['key']} P(death) {pd(row):.3f} (no defence sale)"
                       + (leak_note(row, ex) if row is not hold else f"; hold expected leak {hold_leak:.1f}"))
                if row["key"] == "hold":
                    return self._make(kind="hold", how="lethal", key="hold", actions=(), cost=0.0, sells=(),
                                      reason=why, **fin)
                d = self._answer(row, how="lethal", extra=ex, reason=why, **fin)
                if sell_ids(row):
                    self._emergency_sale(d, row, state, me, rnd)
                return d
            row = min(pool, key=lambda r: (pd(r), _num(r.get("e_lives_lost")), _num(r.get("priced_cost")),
                                           repr(r["key"])))
            why = (f"{head}; emergency: nothing passes, the lowest P(death) {row['key']} {pd(row):.3f} "
                   f"(no defence sale)")
            if row["key"] == "hold":
                return self._make(kind="hold", how="lethal", key="hold", actions=(), cost=0.0, sells=(), reason=why,
                                  **fin)
            d = self._answer(row, how="lethal", reason=why, **fin)
            if sell_ids(row):
                self._emergency_sale(d, row, state, me, rnd)
            return d

        # ---- L (M1): the best line by the value; it replaces R0, R3 and R4 ----
        pre_m1 = not self.lines_decide
        m5 = bool(m4 and self.sends_as_options)
        if self.lines_decide:
            d = self._lines(snap, hold, state, me, ctx, rnd, now, cash, p1, flags, fin,
                            rush_rows=(offence_rows(store, min_confidence_forks=1,
                                                    max_staleness_ticks=self.max_staleness_ticks, now_tick=now)
                                       if m5 and not self.sends_as_lines else ()), ours=ours, eco_ids=eco_ids,
                            recent=recent,
                            falling=bool(falling), scen_round_off=scen_round_off)
            if d is not None:
                return d  # the line's first step, or a hold while saving for it / waiting for the wait line
        if m5:
            # M5: the wait line is best over every line, answer, economy move and send: hold (R5, R6, R7 are off)
            return self._make(kind="hold", how="hold", key="hold", actions=(), cost=0.0, sells=(),
                              reason="hold: the wait line is the best of the lines, answers, economy moves and sends "
                                     "(L)", **fin)

        # ---- R0: the opening (pre-M1) ----
        spend_cap = math.inf  # B4 (a): the most the other rules may spend while R0 waits for cash
        if pre_m1 and not mem.opening_done and rnd <= self.opening_rounds + 1:
            if self._spike_rows_on() and state is not None:
                sp = self._spike_row(answers, hold, state, me, ctx, rnd, now, int(lives_now), p1, flags,
                                     raw=tuple(getattr(snap, "answer", ()) or ()))
                if sp is not None:
                    row, lk, hl, fr = sp
                    return self._answer(row, how="r0",
                                        reason=f"R0: opening spikes by fork: {row['key']} expected leak {lk:.1f} vs "
                                               f"hold {hl:.1f} lives this round (lowest of the spike rows, spot at "
                                               f"{fr:.2f} of the natural lane)", **fin)
            if self.opening_by_fork and int(self.opening_candidates_max) > 0 and state is not None \
                    and ctx.gd is not None:
                nxt = self._opening_by_fork(snap, hold, state, me, ctx, rnd, now, int(lives_now), p1, flags)
            else:
                nxt = self._opening_next(answers, state, me, ctx, rnd, now, flags)
            if isinstance(nxt, tuple) and nxt and nxt[0] == "rows_pending":
                # B1: this root's opening forks are not back: R0 waits as it waits for cash (B4's cap below)
                _tag, cost, label = nxt
                cap = self._opening_spend_cap(cost, cash, ours, ctx.gd)
                if cap is None:
                    return self._make(kind="hold", how="r0", key="hold", actions=(), cost=0.0, sells=(),
                                      reason=f"R0: opening by fork, waiting for the opening rows of this root "
                                             f"({label} ${cost:,.0f}, cash ${cash:,.0f})", **fin)
                spend_cap = cap
                p1["r0_wait"] = {"step": label, "cost": round(cost, 2), "cash": round(cash, 2),
                                 "spend_cap": round(cap, 2), "delay_max_ticks": int(self.opening_delay_max_ticks),
                                 "rows_pending": True}
                flags.append("r0_wait_others_act")
                nxt = "wait"
            if nxt is None:
                mem.opening_done = True
                flags.append("r0_opening_done")
            elif nxt == "wait":
                pass  # only the spikes are left and their tick has not come: the other rules act
            elif type(nxt[0]).__name__ == "ActivatePower" and mem.power_tick is not None \
                    and 0 < _power_lock_ticks(ctx.gd) and now - int(mem.power_tick) <= _power_lock_ticks(ctx.gd):
                # the engine refuses any power for PowerGlobalCooldown after our last one: the other rules act, the
                # spikes come once the lock is off
                flags.append("r0_power_global_lock")
            else:
                act, cost, label, kind = nxt
                if self._churn(label, now):
                    return self._make(kind="hold", how="r0", key="hold", actions=(), cost=0.0, sells=(),
                                      reason=f"R0: opening step {label} issued at t{mem.acted.get(label)}, waiting "
                                             f"for it to land", **fin)
                if cost > cash + 1e-6:
                    cap = self._opening_spend_cap(cost, cash, ours, ctx.gd)
                    if cap is None:
                        return self._make(kind="hold", how="r0", key="hold", actions=(), cost=0.0, sells=(),
                                          reason=f"R0: opening, waiting for ${cost:,.0f} for {label} (cash "
                                                 f"${cash:,.0f})", **fin)
                    # B4 (a): the other rules act, on a spend of at most ``cap`` (the step's purchase moves by at most
                    # opening_delay_max_ticks)
                    spend_cap = cap
                    p1["r0_wait"] = {"step": label, "cost": round(cost, 2), "cash": round(cash, 2),
                                     "spend_cap": round(cap, 2), "delay_max_ticks": int(self.opening_delay_max_ticks)}
                    flags.append("r0_wait_others_act")
                else:
                    fs = None
                    ro = p1.get("r0_open") or {}
                    if ro.get("chosen"):
                        # B1: the opening rows compete only with each other (their forks price the board and lives)
                        return self._make(kind=kind, how="r0", key=label, actions=((0, act),), cost=cost, sells=(),
                                          reason=f"R0: opening by fork: {ro['chosen']} ({ro.get('cls')}, value "
                                                 f"${float(ro.get('value', 0.0)):,.0f}, best of {ro.get('rows')} "
                                                 f"rows) step {label} ${cost:,.0f}", **fin)
                    if kind == "economy" and self.farm_value_to_forced_sale:
                        # B2: the farm step is valued by the farm placement's own row (the board after the purchase)
                        mv = next((x for x in ctx.economy_moves if getattr(x, "move", "") == "farm.place"), None)
                        fs = None if mv is None else self._forced_sale_value(mv, answers, cash, state, ctx.gd, now,
                                                                              rnd, me)
                    if fs is not None and fs[0] <= 0.0:
                        p1["r0_forced_sale"] = {"step": label, "value": round(fs[0], 2), "horizon": fs[1]}
                        flags.append("r0_farm_forced_sale")  # the other rules act on the cash instead
                    else:
                        return self._make(kind=kind, how="r0", key=label, actions=((0, act),), cost=cost, sells=(),
                                          reason=f"R0: opening step {label} ${cost:,.0f}"
                                                 + ("" if fs is None else f" (value to its forced sale at {fs[1]}: "
                                                                          f"${fs[0]:,.0f})"), **fin)

        # ---- R6 / R7: attacks ----
        p3: dict[str, Any] = {"kill_frac": self.kill_frac, "template_rounds": list(_pro_rush_rounds())}
        fin["p3"] = p3
        if rnd >= self.min_attack_round and math.isinf(spend_cap):
            d = self._attack(offence_rows(store, min_confidence_forks=self.min_rush_forks,
                                          max_staleness_ticks=self.max_staleness_ticks, now_tick=now),
                             ours=ours, cash=cash, reserve=reserve, eco_ids=eco_ids, recent=recent, me=me, fin=fin)
            if d is not None:
                return d
        elif rnd >= self.min_attack_round:
            p3["note"] = "R0 waits for cash: no attack"
        else:
            p3["note"] = f"no attack before round {self.min_attack_round}"

        # ---- R3: pre-emptive defence ----
        dval = 0.0
        if ours is not None:
            sm = _sell_mod(ctx.gd)
            dval = sum(float(x.sell_value) for x in getattr(ours, "defence", ()) or ()) / sm
        curve = defence_curve_value(rnd)
        share = self.defence_floor_share if lp else self.defence_floor_share_v1
        dfloor = None if curve is None else share * curve
        if lp:  # F6: the hold's expected leak over the horizons above the trigger
            ahead = hold_leak > float(self.r3_leak_trigger)
        else:
            ahead = max(_num(hold_h.get("+1"), 0.0), _num(hold_h.get("+2"), 0.0)) > floor
        below = dfloor is not None and dval < dfloor
        p1.update(defence_value=round(dval, 2), defence_floor=None if dfloor is None else round(dfloor, 2))
        if pre_m1 and (ahead or below) and lp:
            why0 = (f"hold expected leak {hold_leak:.1f} lives > {self.r3_leak_trigger:g}" if ahead else
                    f"defence ${dval:,.0f} below {share:g} x the pros' p50 ${curve:,.0f}")
            group = [r for r in nonpower if pcost(r) > 0.0]
            ok = [r for r in group if cash - _num(r.get("cost"), 0.0)
                  >= reserve_of([x for x in nonpower if x is not r]) - 1e-6
                  and _num(r.get("cost"), 0.0) <= spend_cap + 1e-6]
            pos = [r for r in ok if net(r) > 0.0]  # a pre-emptive buy whose lives are worth less than it costs: none
            if pos:
                row = best(pos)
                ex = with_free(row)
                return self._answer(row, how="r3", extra=ex,
                                    reason=f"R3: {why0}: the passing {CATEGORY_NAMES[answer_category(row)]} with "
                                           f"the largest net value {row['key']} "
                                           f"${_num(row.get('cost'), 0):,.0f}{leak_note(row, ex)}", **fin)
            if ok:
                flags.append("r3_no_positive_net")
            elif group:
                flags.append("r3_unaffordable")
        elif pre_m1 and (ahead or below):
            why0 = ("hold P(death) at +1/+2 above the floor" if ahead else
                    f"defence ${dval:,.0f} below {share:g} x the pros' p50 ${curve:,.0f}")
            for cat in (0, 2):  # upgrades over towers: a new tower only when no upgrade row passes
                group = [r for r in nonpower if answer_category(r) == cat and _num(r.get("cost"), 0.0) > 0.0]
                pure = [r for r in group if _pure_kind(r, "UpgradeTower" if cat == 0 else "PlaceTower")]
                group = pure or group  # tiers / a placement alone before a compound with a targeting change
                ok = []
                for r in group:
                    c = _num(r.get("cost"), 0.0)
                    rest = reserve_of([x for x in nonpower if x is not r])
                    if cash - c >= rest - 1e-6 and c <= spend_cap + 1e-6:
                        ok.append(r)
                if ok:
                    row = min(ok, key=lambda r: (_num(r.get("cost")), repr(r["key"])))
                    return self._answer(row, how="r3", reason=f"R3: {why0}: the cheapest passing "
                                        f"{CATEGORY_NAMES[cat]} {row['key']} ${_num(row.get('cost'), 0):,.0f}",
                                        **fin)
                if group:
                    flags.append(f"r3_{CATEGORY_NAMES[cat].replace(' ', '_')}_unaffordable")

        # ---- R4: farms first ----
        by_key = {r["key"]: r for r in answers}
        p2: dict[str, Any] = {"moves": len(ctx.economy_moves)}
        fin["p2"] = p2
        if ours is not None and pre_m1:
            from bloonsim.economy.moves import eco_value

            scored = []
            rebuy_wait = self.no_farm_rebuy_after_emergency_sale and mem.emergency_farm_sale == rnd
            for m in ctx.economy_moves:
                if m.move not in ("farm.place", "farm.tier", "bank", "bank.chain") or m.sells:
                    continue
                if rebuy_wait:
                    if "r4_farm_sold_this_round" not in flags:
                        flags.append("r4_farm_sold_this_round")
                    continue
                if float(m.net_cash) > min(cash, spend_cap) + 1e-6 or self._churn(m.key, now):
                    continue
                try:
                    v = float(eco_value(m, ours, horizon=self.eco_horizon))
                except Exception as e:  # noqa: BLE001 - a move the ECO row cannot price (noted)
                    ctx.notes.append(f"eco_value {m.key}: {type(e).__name__}: {e}")
                    continue
                fs = self._forced_sale_value(m, answers, cash, state, ctx.gd, now, rnd, me)
                if fs is not None:  # B2: the forecast forces its sale: valued to that horizon
                    p2.setdefault("forced_sale", {})[m.key] = {"value": round(fs[0], 2), "horizon": fs[1],
                                                               "eco_value": round(v, 2)}
                    v = float(fs[0])
                if v <= 0.0:
                    continue
                own = by_key.get(m.key)
                if own is not None:
                    bh = own.get("p_death_by_horizon") or {}
                    h1 = _num(bh.get("now" if falling else "+1", own.get("p_death_expected")), 1.0)
                    ok, mode = h1 <= floor, "forked +1"
                else:
                    ok, mode = cash - float(m.net_cash) >= reserve - 1e-6, "reserve"
                    if not ok:
                        flags.append(f"r4_reserve:{m.key}")  # it would leave less than the reserve
                if ok:
                    scored.append(((-round(v, 2), int(m.prior), str(m.key)), m, v, mode))
            p2["farm_passing"] = len(scored)
            if scored:
                _k, m, v, mode = min(scored, key=lambda x: x[0])
                p2.update(chosen=m.key, eco_value=round(v, 2), spend_p1=mode)
                fsd = (p2.get("forced_sale") or {}).get(m.key)
                at = f"its forced sale at {fsd['horizon']}" if fsd else f"{self.eco_horizon}"
                return self._make(kind="economy", how="r4", key=m.key, actions=_shift(m.actions), cost=float(m.cost),
                                  sells=(), reason=f"R4: farms first: {m.key} eco_value {v:,.0f} at "
                                                   f"{at} ({m.note}; survival: {mode})", **fin)

        # ---- R5: the eco send ----
        on_field = mem.rush_until is not None and now < int(mem.rush_until)
        for m in ctx.economy_moves:
            if m.move != "eco.chain":
                continue
            if on_field:
                flags.append("r5_rush_on_his_field")
                break
            after = cash - float(m.cost)
            ok = after >= -1e-6 and after >= reserve - 1e-6 and float(m.cost) <= spend_cap + 1e-6 and (
                rnd >= self.early_eco_round or after >= self.early_eco_keep * cash - 1e-6)
            if not ok:
                flags.append(f"r5_keeps_too_little:{m.key}")
                continue
            p2.update(eco=m.key)
            return self._make(kind="economy", how="r5", key=m.key, actions=_shift(m.actions), cost=float(m.cost),
                              sells=(), reason=f"R5: eco send {m.key} (${float(m.cost):,.0f}, cash left "
                                               f"${after:,.0f} >= reserve ${reserve:,.0f})", **fin)
        return self._make(kind="hold", how="hold", key="hold", actions=(), cost=0.0, sells=(),
                          reason=("hold: the hold passes; the wait line is the best line (L), no attack or eco send"
                                  if not pre_m1 else
                                  "hold: the hold passes; no opening step, attack, defence, farm or eco move"), **fin)

    # ---- pieces ----
    def _prefer(self, rows: Sequence[Mapping[str, Any]]) -> Mapping[str, Any]:
        cheapest = min(_num(r.get("priced_cost"), _num(r.get("cost"), 0.0)) for r in rows)
        lim = cheapest * (1.0 + self.prefer_window) + 1e-6
        near = [r for r in rows if _num(r.get("priced_cost"), _num(r.get("cost"), 0.0)) <= lim]
        return min(near, key=lambda r: (answer_category(r), _num(r.get("priced_cost"), _num(r.get("cost"), 0.0)),
                                        repr(r["key"])))

    def _rush_on_field(self, state: Any, me: int, gd: Any) -> tuple[bool, float] | None:
        """(a rush of his is on our field, its RBE): the RBE of his sends in network flight toward us, the bloons
        still to spawn from his waves in our send queue and his sent bloons alive on our track
        (``decision_core.his_sends.his_sends``, the reading the DefenceLab's re-base trigger uses too), against
        ``emergency_sale_rush_rbe``; None when the state cannot be read."""
        from bloonsim.decision_core.his_sends import his_sends

        if gd is None:
            return None
        s = his_sends(state, me, gd)
        if not s.ok:
            return None  # a stand-in state: the sale is kept (as before)
        rbe = s.rbe
        return rbe >= float(self.emergency_sale_rush_rbe) - 1e-9, float(rbe)

    def _forced_sale_value(self, m: Any, answers: Sequence[Mapping[str, Any]], cash: float, state: Any, gd: Any,
                           now: int, rnd: int, me: int = 0) -> tuple[float, str] | None:
        """B2: (the farm move's value to its forced sale, the horizon) when the forecast forces the sale, else None
        (``eco_value`` stands): the move's own ANSWER row fails ``p_floor`` at "+1" (else "+2") and no defensive row
        without sells that the cash left after the move pays (``cash - net_cash``) passes at that horizon. The value
        is ``(rate after - rate before) x R x COLLECT_RATE - price x (1 - sell modifier)``, ``R`` = the share of this
        round still to play (+1) plus one round (+2); a bank's interest is not counted (its deposits are in the
        rate). None also without the row's reading or the farm levels."""
        if not self.farm_value_to_forced_sale or state is None or gd is None:
            return None
        if getattr(m, "after", None) is None:
            return None
        own = next((r for r in answers if r["key"] == m.key), None)
        if own is None:
            return None
        bh = own.get("p_death_by_horizon") or {}
        floor = float(self.p_floor)
        h = next((x for x in ("+1", "+2") if x in bh and _num(bh.get(x), 0.0) > floor), None)
        if h is None:
            return None
        left = float(cash) - float(m.net_cash)
        for r in answers:
            if r["key"] in ("hold", m.key) or r.get("answer_kind") == "economy" or r.get("refused") or r.get("sells"):
                continue
            if _num(r.get("cost"), math.inf) > left + 1e-6:
                continue
            if r.get("power") and _num(r.get("cost"), 0.0) <= 1e-6 and not self._power_free(r, state, gd, now, me):
                continue  # a $0 power row is a cash answer only while that power is there to use
            rb = r.get("p_death_by_horizon") or {}
            if h in rb and _num(rb.get(h), 1.0) <= floor:
                return None  # a cash answer still passes there: the sale is not forced
        try:
            from bloonsim.constants import DT
            from bloonsim.economy import ledger as L
            from bloonsim.economy.moves import COLLECT_RATE, _level_parts

            r1, _ic1 = _level_parts(gd, *m.after)
            r0, _ic0 = _level_parts(gd, *m.before) if m.before is not None else (0.0, 0.0)
            start = float(getattr(state.round, "round_started_at", 0.0) or 0.0) / float(DT)
            length = float(L.round_ticks(gd, max(1, int(rnd))))
            share = max(0.0, min(1.0, 1.0 - (float(now) - start) / max(1.0, length)))
        except Exception:  # noqa: BLE001 - no farm data: eco_value stands
            return None
        rounds = share + (1.0 if h == "+2" else 0.0)
        loss = float(m.cost) * (1.0 - _sell_mod(gd))
        return (r1 - r0) * rounds * float(COLLECT_RATE) - loss, h

    def _power_free(self, r: Mapping[str, Any], state: Any, gd: Any, now: int, me: int) -> bool:
        """Fix (a) of B2 (coordinator 2026-11-13): the row's power is available and unused: our tracker of it has
        no use spent (and uses to spend) and the engine's global power lock since our last power is off."""
        try:
            tr = next((t for t in getattr(state.players[int(me)], "powers", ()) or () if str(t.power) == str(r["power"])),
                      None)
        except Exception:  # noqa: BLE001 - a stand-in state: not counted
            return False
        if tr is None or int(tr.uses) > 0 or int(tr.uses) >= int(tr.max_uses):
            return False
        lock = _power_lock_ticks(gd)
        return not (self.mem.power_tick is not None and lock > 0 and int(now) - int(self.mem.power_tick) <= lock)

    def _opening_spend_cap(self, cost: float, cash: float, ours: Any, gd: Any = None) -> float | None:
        """B4 (a): the most the other rules may spend while R0 waits for ``cost`` with ``cash``: the spend after which
        the payouts the step needs grow by at most ``opening_delay_max_ticks // payout period``: ``cash - cost + (n0
        + k) x income`` (``n0`` payouts needed now, ``k`` the extra ones allowed, ``income`` per payout x its
        multiplier, the payout period from the game data: :func:`payout_period`, as :meth:`opening_limit`; banana
        collections not counted), at most our cash. None: off (``opening_delay_max_ticks`` 0), no income, or nothing
        to spend (R0 holds as before)."""
        d = int(self.opening_delay_max_ticks)
        if d <= 0 or ours is None:
            return None
        period = payout_period(gd) if gd is not None else float(PAYOUT_TICKS)
        inc = _paid_income(ours)
        if inc <= 0.0:
            return None
        n0 = max(0, int(math.ceil((float(cost) - float(cash)) / inc - 1e-9)))
        k = d // max(1, int(period))
        cap = min(float(cash), float(cash) - float(cost) + (n0 + k) * inc)
        return cap if cap > 1e-6 else None

    def _spike_rows_on(self) -> bool:
        return bool(self.spikes_by_fork) and int(self.spike_rows_max) > 0

    def _spike_row(self, answers: Sequence[Mapping[str, Any]], hold: Mapping[str, Any], state: Any, me: int,
                   ctx: CoreContext, rnd: int, now: int, lives: int, p1: dict[str, Any], flags: list[str],
                   raw: Sequence[Mapping[str, Any]] = ()) -> tuple[Mapping[str, Any], float, float, float] | None:
        """B3: the opening spikes row R0 takes now, as (row, its expected leak, the hold's, its spot's route fraction),
        or None: rounds 1-2 only, while a use is left and none spent; the hold's expected leak of the current round
        ("now") above 0; among the Red Hot Spikes rows read on the hold's root (no sells, not refused, not churned)
        the lowest expected leak "now", ties to the later spot on the natural lane; and that leak below the hold's
        (a spot that saves nothing waits). The engine's power lock holds it back like the step list's spikes."""
        from bloonsim.decision_core.opening import OpeningStep, spot_fraction, step_done
        from bloonsim.opponent.instant import RED_HOT_SPIKES

        if not 1 <= int(rnd) <= 2:
            return None
        try:
            if step_done(OpeningStep(kind="power"), state, me, rnd=rnd):
                return None
        except Exception:  # noqa: BLE001 - a stand-in state
            return None
        hb = int(hold["base_tick"])
        rows = [r for r in answers if r.get("power") == RED_HOT_SPIKES and not r.get("refused") and not r.get("sells")
                and str(r["key"]).startswith("power:") and int(r.get("base_tick", hb)) >= hb
                and not self._churn(r["key"], now)]
        unc = bool(self.uncapped_leak)
        hl = expected_leak(hold, lives=lives, horizons=("now",), uncapped=unc)
        info: dict[str, Any] = {"hold_leak_now": round(hl, 3), "rows": len(rows)}
        p1["r0_spikes"] = info
        same = [r for r in raw if r.get("kind") == "answer" and r.get("power") == RED_HOT_SPIKES
                and int(r.get("base_tick", -1)) >= hb]
        if same and all(r.get("refused") for r in same):
            # due, but every spike row of this root was refused (no spot the engine takes, e.g. a map mask)
            flags.append("r0_spikes_unbindable")
        if hl <= 0.0 or not rows:
            return None
        scored = []
        for r in rows:
            acts = _spec_actions(r)
            a = next((x for x in acts if str(x.get("type")) == "ActivatePower"), None)
            fr = spot_fraction(state, me, ctx.gd, float(a.get("x") or 0.0), float(a.get("y") or 0.0)) \
                if a is not None else -1.0
            scored.append((expected_leak(r, lives=lives, horizons=("now",), uncapped=unc), -fr, repr(r["key"]), r))
        lk, nfr, _k, row = min(scored, key=lambda x: (round(x[0], 6), x[1], x[2]))
        info.update(best=row["key"], best_leak=round(lk, 3),
                    leaks={str(x[3]["key"]): round(x[0], 3) for x in scored})
        if lk >= hl - 1e-9:
            flags.append("r0_spikes_no_saving")
            return None
        lock = _power_lock_ticks(ctx.gd)
        if self.mem.power_tick is not None and lock > 0 and now - int(self.mem.power_tick) <= lock:
            flags.append("r0_power_global_lock")
            return None
        return row, float(lk), float(hl), float(-nfr)

    def _opening_skip_types(self) -> tuple[str, ...]:
        """B4 (b): the tower types whose opening steps are done because R2 sold one this match (() when R0 re-buys)."""
        return () if self.opening_rebuys_sold else tuple(sorted(self.mem.sold_types))

    def opening_limit(self, cash: float, income: float, gd: Any = None, multiplier: float = 1.0) -> float:
        """B1: the most a generated opening candidate may cost: our cash + the income paid (``income`` per payout x
        its ``multiplier``, as :meth:`_opening_spend_cap`) by the payouts within ``opening_wait_ticks`` (the wait R0
        tolerates for its purchase; the period from the game data, :func:`payout_period`)."""
        period = max(1, int(round(payout_period(gd)))) if gd is not None else PAYOUT_TICKS
        paid = max(0.0, float(income)) * float(multiplier)
        return float(cash) + paid * (max(0, int(self.opening_wait_ticks)) // period)

    def opening_open(self) -> bool:
        """Whether R0's opening is still on (the DefenceLab makes the opening rows only then)."""
        return not self.mem.opening_done

    def _opening_value(self, r: Mapping[str, Any], lives: int, gd: Any) -> float:
        """B1: an opening row's value from its fork's end state (no eco_value): cash + the bananas on the ground +
        the bank balances + the board's sell value (the eco towers' sell-back + the defence's invested dollars x the
        sell modifier) + the economy per round x ``opening_value_rounds`` - the life price (``life_price`` x 150 /
        lives) x the lives the fork lost. Economy per round = income per payout x :func:`payouts_per_round` of
        ``opening_round_ticks`` + farm income per round."""
        price = float(self.life_price) * 150.0 / float(max(1, int(lives)))
        board = float(r.get("sell") or 0.0) + float(r.get("def_value") or 0.0) * _sell_mod(gd)
        liquid = float(r.get("cash") or 0.0) + float(r.get("uncollected") or 0.0) + float(r.get("bank") or 0.0)
        per_round = (_paid_income(r) * payouts_per_round(gd, float(self.opening_round_ticks))
                     + float(r.get("farm_rate") or 0.0))
        return liquid + board + per_round * float(self.opening_value_rounds) - price * float(r.get("lives_lost") or 0.0)

    def _opening_by_fork(self, snap: Any, hold: Mapping[str, Any], state: Any, me: int, ctx: CoreContext, rnd: int,
                         now: int, lives: int, p1: dict[str, Any], flags: list[str]
                         ) -> tuple[Any, ...] | str | None:
        """B1 (``opening_by_fork``): R0's next opening purchase as (action, cash cost, label, decision kind), the row
        chosen in ``p1["r0_open"]``; None: the opening is done ("open:stop", no purchase, has the largest value);
        ("rows_pending", cost, label): no opening row of the hold's root is back yet (the cheapest candidate);
        "wait": no candidate now (none within the cash limit, or none of the rows' candidates on this state)."""
        from bloonsim.decision_core.options import opening_candidates as generate
        from bloonsim.economy.sells import ECO_TOWERS

        gd = ctx.gd
        try:
            loadout = tuple(state.config.loadouts[int(me)].towers)
        except (AttributeError, IndexError):
            loadout = ()
        skip = self._opening_skip_types()
        bad = tuple(getattr(ctx, "bad_spots", ()) or ())
        pl = state.players[int(me)]
        try:
            from bloonsim.decision_core.options import cash_after_pending

            cash0 = cash_after_pending(state, me, gd)  # review item 4: the cash our pending actions leave
        except Exception:  # noqa: BLE001 - a stand-in state
            cash0 = float(pl.cash)
        limit = self.opening_limit(cash0, float(pl.income), gd, float(getattr(pl, "income_multiplier", 1.0)))
        try:
            # every candidate of this state (no cap: a row the lab capped on its root still finds its own here)
            open_ = {c.key: c for c in generate(state, me, gd, loadout, limit, max_rows=10 ** 6, bad_spots=bad,
                                                 skip_types=skip)}
        except Exception as e:  # noqa: BLE001 - no opening on this state (noted): the opening is over
            ctx.notes.append(f"opening by fork: {type(e).__name__}: {e}")
            return None
        info: dict[str, Any] = {"open": len(open_), "limit": round(limit, 2)}
        p1["r0_open"] = info

        def done() -> str | None:
            # the opening ends, unless the spikes (B3's fork choice) are still due: then it waits for them, as the
            # step list does
            from bloonsim.decision_core.opening import OpeningStep, step_done

            try:
                due = self._spike_rows_on() and not step_done(OpeningStep(kind="power"), state, me, rnd=rnd)
            except Exception:  # noqa: BLE001 - a stand-in state
                due = False
            return "wait" if due else None

        order = {k: i for i, k in enumerate(sorted(open_, key=lambda k: (-open_[k].cost, k)))}
        order["open:stop"] = len(order)
        hb = int(hold["base_tick"])
        rows = [r for r in getattr(snap, "answer", ()) or () if r.get("kind") == "opening" and not r.get("refused")
                and int(r.get("base_tick", -1)) >= hb and r["key"] in order]
        info["rows"] = len(rows)
        if not rows:
            if not open_:
                flags.append("r0_open_none")
                return "wait"
            flags.append("r0_open_rows_pending")
            c = min(open_.values(), key=lambda c: (c.cost, c.key))
            return "rows_pending", float(c.cost), f"open:{c.label}"
        vals = {r["key"]: self._opening_value(r, lives, gd) for r in rows}
        info["values"] = {k: round(v, 2) for k, v in vals.items()}
        for r in sorted(rows, key=lambda x: (-round(vals[x["key"]], 6), order[x["key"]])):
            k = r["key"]
            if k == "open:stop":
                info.update(chosen=k, cls="stop", value=round(vals[k], 2))
                flags.append("r0_open:stop")
                return done()
            c = open_[k]
            info.update(chosen=k, cls=c.cls, value=round(vals[k], 2), step=c.label)
            flags.append(f"r0_open:{c.cls}")
            kind = "economy" if c.step.tower in ECO_TOWERS else "answer"
            return c.action, float(c.cost), f"open:{c.label}", kind
        return "wait"

    def _opening_next(self, answers: Sequence[Mapping[str, Any]], state: Any, me: int, ctx: CoreContext,
                      rnd: int, now: int, flags: list[str] | None = None) -> tuple[Any, float, str, str] | str | None:
        """The opening's next step as (action, cash cost, label, decision kind); None when the opening is done;
        "wait" when only the spikes are left and their random round-1 tick has not come. The spikes stay due from
        that tick until the end of round 2 (a round 1 that ends before it does not lose them)."""
        from bloonsim.opponent.instant import RED_HOT_SPIKES

        m = self.mem
        by_fork = self._spike_rows_on() and state is not None
        if by_fork:
            # B3: the spikes are R0's fork choice (``_spike_row``), never a step of the list: the other steps go on
            spike_wait = True
        else:
            if m.rng is None:
                m.rng = spike_draws(int(self.seed))  # once per match (the memory is cleared with the match)
            if rnd == 1 and m.spike_at is None:
                m.spike_at = int(now) + int(m.rng[0])  # 1-8 s into round 1
                m.spike_frac = float(m.rng[1])         # near the end of the track
            # before round 1 (the pre-game, round 0) the spikes wait for round 1's draw: a decision at round 0 took
            # them at once at the default spot (probe_core spikes, 2026-11-12)
            spike_wait = rnd < 1 or (rnd <= 2 and m.spike_at is not None and int(now) < m.spike_at)
        gd = ctx.gd
        if state is not None and gd is not None:
            from bloonsim.decision_core.opening import opening_steps
            from bloonsim.economy.sells import ECO_TOWERS

            sd = state.sides[int(me)]
            try:
                loadout = tuple(state.config.loadouts[int(me)].towers)
            except (AttributeError, IndexError):
                loadout = ()
            try:
                steps = opening_steps(str(sd.map_name), str(sd.map_side), loadout, state=state, me=me, gd=gd,
                                      bad_spots=tuple(getattr(ctx, "bad_spots", ()) or ()), rnd=rnd,
                                      rounds=self.opening_rounds, spike_fraction=m.spike_frac,
                                      skip_types=() if self.opening_rebuys_sold else tuple(sorted(m.sold_types)),
                                      flags=flags)
            except Exception as e:  # noqa: BLE001 - no opening on this state (noted): the opening is over
                ctx.notes.append(f"opening: {type(e).__name__}: {e}")
                return None
            if spike_wait and steps and steps[0][2].kind == "power":
                steps = steps[1:]
                if not steps:
                    return "wait"
            if not steps:
                return None
            act, cost, step = steps[0]
            kind = "economy" if step.kind == "place" and step.tower in ECO_TOWERS else "answer"
            return act, float(cost), f"open:{step.label}", kind
        # no state (offline): the spikes from the ANSWER table's power row, due until the end of round 2
        if 1 <= rnd <= 2 and not self.mem.spiked:
            if spike_wait:
                return "wait"
            for r in answers:
                if r.get("power") == RED_HOT_SPIKES and not r.get("refused") and not r.get("sells"):
                    acts, _fl = answer_actions(r)
                    if acts:
                        return acts[0][1], 0.0, "open:spikes", "answer"
        return None

    def _attack(self, rows: Sequence[Mapping[str, Any]], *, ours: Any, cash: float, reserve: float,
                eco_ids: set[int], recent: set[int], me: int, fin: dict[str, Any]) -> Decision | None:
        rnd, now, p3, flags = fin["rnd"], fin["now"], fin["p3"], fin["flags"]
        mem = self.mem
        if mem.rush_until is not None and int(now) < int(mem.rush_until):
            # our last rush is still being sent or is on his field: no new rush until it has landed (a kill chosen at
            # every decision cancelled the one running, sold farms again for each and held every other decision,
            # park 2026-11-12 t15123)
            p3["note"] = f"our last rush is sent / on his field until t{int(mem.rush_until)}: no new rush"
            flags.append("r6_rush_running")
            return None
        template_round = rnd in _pro_rush_rounds()
        proceeds = _proceeds(ours)
        fs = mem.farm_sale_rush
        farm_sales_left = int(self.farm_sale_rush_per_round) - (int(fs[1]) if fs and int(fs[0]) == rnd else 0)

        def boosted(r: Mapping[str, Any]) -> bool:
            return str(r.get("boost") or "none") != "none" or bool(r.get("bait"))

        def twin_key(r: Mapping[str, Any]) -> tuple:
            return (r.get("family_key"), int(r.get("count") or 0), r.get("spacing"), r.get("funding_tier"),
                    round(_num(r.get("fraction"), 1.0), 4))

        def stats(r: Mapping[str, Any]) -> tuple[bool, float, float]:
            fr, ws = branch_kill_fractions(r)
            mean = sum(f * w for f, w in zip(fr, ws)) / sum(ws) if ws else 0.0
            his = int(r.get("his_lives") or 0)
            kills = bool(fr) and min(fr) >= self.kill_frac - 1e-9 and his > 0 and \
                _num(r.get("e_his_lives_lost"), 0.0) >= his - 1e-6
            return kills, mean, _num(r.get("e_his_forced_spend"), 0.0)

        def template_ok(r: Mapping[str, Any], x: float, floor_usd: float = 0.0) -> bool:
            _k, mean, forced = stats(r)
            c = _num(r.get("cost"), 0.0)
            return (template_round and str(r.get("funding_tier")) == "L0" and forced >= x * c and forced >= floor_usd
                    and mean >= self.template_frac and fin_attack_free)

        fin_attack_free = self.mem.attack_round != rnd
        twins = {twin_key(r): r for r in rows if not boosted(r)}
        allowed: list[tuple[tuple, Mapping[str, Any], bool, str]] = []
        best = None
        for r in rows:
            kills, mean, forced = stats(r)
            if best is None or mean > best[0]:
                best = (mean, r)
            if self._churn(r["key"], now):
                continue
            tier = str(r.get("funding_tier") or "")
            sells = [int(t) for t in r.get("sells") or ()]
            if any(t not in eco_ids or t in recent for t in sells):
                if any(t not in eco_ids for t in sells):
                    flags.append(f"r1_defence_sell:{r['key']}")
                continue
            if tier == "L0":
                funded = "cash"
            elif tier in ("L1", "L1b") and kills:
                funded = "farm sells"
            else:
                continue
            if (sells or funded == "farm sells") and farm_sales_left <= 0:
                if "r6_farm_sale_rush_per_round" not in flags:
                    flags.append("r6_farm_sale_rush_per_round")  # this round's rush funded by farm sells was chosen
                continue
            c = _num(r.get("cost"), 0.0)
            got = sum(proceeds.get(t, 0.0) for t in sells)
            after = cash + got - c
            if after < -1e-6:
                continue
            if after < reserve - 1e-6:
                flags.append(f"r6_reserve:{r['key']}")
                continue
            if boosted(r):
                tw = twins.get(twin_key(r))
                if kills and not (tw is not None and stats(tw)[0]):
                    why = "kill that needs the boost (R7)"
                elif template_ok(r, self.boost_forced_x, self.boost_forced_min) and not (
                        tw is not None and template_ok(tw, self.template_forced_x)):
                    why = (f"boosted template-round rush (R7): forced ${forced:,.0f} >= {self.boost_forced_x:g} x "
                           f"${c:,.0f}")
                else:
                    continue
            elif kills:
                why = "kill"
            elif template_ok(r, self.template_forced_x):
                why = f"template-round rush: forced ${forced:,.0f} >= {self.template_forced_x:g} x ${c:,.0f}"
            else:
                continue
            if funded == "farm sells":
                why = "kill funded by farm sells"
            allowed.append(((0 if kills else 1, -_num(r.get("e_his_lives_lost"), 0.0), c, repr(r["key"])), r, kills,
                            why))
        p3.update(rows=len(rows), allowed=len(allowed))
        if best is not None:
            b = best[1]
            p3["best_p_kill"] = {"key": b["key"], "p_kill": round(best[0], 4), "kill_frac_mean": round(best[0], 4),
                                 "p_kill_calibrated": _num(b.get("p_kill"), 0.0),
                                 "e_his_lives_lost": _num(b.get("e_his_lives_lost"), 0.0)}
        if not allowed:
            return None
        _k, r, kills, why = min(allowed, key=lambda x: x[0])
        fr, _ws = branch_kill_fractions(r)
        p3.update(chosen=r["key"], kills=bool(kills), kill_fracs=[round(f, 3) for f in fr],
                  p_kill=_num(r.get("p_kill"), 0.0), boost=r.get("boost"))
        acts = rush_actions(r, fin["state"], int(me), fin["ctx"].gd, ours)
        reason = (f"R6: {why}: {r['key']} kill fractions {[round(f, 2) for f in fr]}, E[his lives] "
                  f"{_num(r.get('e_his_lives_lost'), 0):.1f}/{int(r.get('his_lives') or 0)}, forced "
                  f"${_num(r.get('e_his_forced_spend'), 0):,.0f}, cost ${_num(r.get('cost'), 0):,.0f} "
                  f"({r.get('funding_tier')})")
        d = self._make(kind="rush", how="p3" if kills else "p3:template", key=r["key"], actions=acts,
                       cost=_num(r.get("cost"), 0.0), sells=tuple(int(t) for t in r.get("sells") or ()),
                       reason=reason, **fin)
        if not kills:
            self._remember(d, "attack_round", rnd)
        if r.get("sells") or str(r.get("funding_tier") or "") in ("L1", "L1b"):
            self._remember(d, "farm_sale_rush", (rnd, int(self.farm_sale_rush_per_round) - farm_sales_left + 1))
        # the whole sending time (the last action's offset: its last send or boost) plus the time on his field
        last = max((int(o) for o, _a in acts), default=0)
        self._remember(d, "rush_until", int(now) + last + int(self.rush_field_ticks))
        return d

    def _answer(self, row: Mapping[str, Any], *, how: str, reason: str, extra: Mapping[str, Any] | None = None,
                **fin: Any) -> Decision:
        """The ANSWER row's decision; ``extra``: a free row (F3) whose actions follow the row's, its label banned
        with the row's."""
        acts, fl = answer_actions(row)
        fin["flags"].extend(fl)
        if extra is not None:
            eacts, efl = answer_actions(extra)
            off = max((int(o) for o, _a in acts), default=0)
            acts = tuple(acts) + tuple((off + int(o), a) for o, a in eacts)
            fin["flags"].extend(efl)
            fin["flags"].append(f"free_row_compounded:{extra['key']}")
            fin["flags"].append("free_row_not_forked")  # the pair was never forked together
        sells = []
        for s in row.get("sells") or ():
            sells.append(int(s[0]) if isinstance(s, (list, tuple)) else int(s))
        if self.swap_defence_sells:  # B6: the defence towers a deep row sells (only R2's swap admits such a row)
            from bloonsim.lab.store import thaw

            sold = [int(t) for t in (thaw(row.get("spec")) or {}).get("defence_sells") or ()]
            if sold:
                fin["p1"]["swap_sold"] = sold
                fin["flags"].append("swap_sold:" + "+".join(str(t) for t in sold))
        d = self._make(kind="answer", how=how, key=row["key"], actions=acts, cost=_num(row.get("cost"), 0.0),
                       sells=tuple(sells), reason=reason, **fin)
        if extra is not None:
            m = self.mem
            rec = next((r for r in reversed(m.undo) if r["token"] == d.token), None)
            if rec is not None:
                m.write(rec, "acted", str(extra["key"]), int(fin["now"]))
        return d

    def _make(self, *, kind: str, how: str, key: str, actions: Sequence[tuple[int, Any]], cost: float,
              sells: Sequence[int], reason: str, ctx: CoreContext, rnd: int, now: int, p1: Mapping[str, Any],
              flags: list[str], base: Mapping[str, Any], state: Any = None, p3: Mapping[str, Any] | None = None,
              p2: Mapping[str, Any] | None = None) -> Decision:
        keys = {} if kind == "hold" else {kind: key}
        acts = tuple(actions)
        d = RuleCoreV1._finish(self, ctx, kind=kind, how=how, keys=keys, actions=acts, cost=float(cost),  # type: ignore[arg-type]
                               sells=sells, reason=reason, p1=p1, p3=p3 or {}, flags=flags, p2=p2, **base)
        if acts:
            m = self.mem
            rec: dict[str, Any] = {"token": d.token, "tick": int(now), "set": {}}
            m.undo.append(rec)
            del m.undo[:-UNDO_KEEP]
            m.write(rec, "last_action_tick", None, int(now))
            m.write(rec, "acted", str(key), int(now))
            for _o, a in acts:
                n = type(a).__name__
                tid = getattr(a, "tower_id", None)
                if n == "UpgradeTower" and tid is not None:
                    m.write(rec, "touched", int(tid), int(rnd))
                elif n == "SetTargeting" or (n == "TowerCommand" and str(getattr(a, "command", "")) == "flight_path"):
                    m.write(rec, "targeted", int(tid), int(rnd))
                elif n == "ActivatePower":
                    m.write(rec, "power_tick", None, int(now))
                    if "RedHotSpikes" in str(a.power) and state is None:
                        m.write(rec, "spiked", None, True)
        return d

    def _emergency_sale(self, d: Decision, row: Mapping[str, Any], state: Any, me: int, rnd: int) -> None:
        """R2's emergency / "lethal" chose a row that sells: the round noted (``emergency_farm_sale``) and, for B4
        (b), the sold towers' types (``sold_types``), both in ``d``'s undo record."""
        self._remember(d, "emergency_farm_sale", rnd)
        if state is None:
            return
        m = self.mem
        rec = next((r for r in reversed(m.undo) if r["token"] == d.token), None)
        try:
            towers = state.sides[int(me)].towers
        except Exception:  # noqa: BLE001 - a stand-in state
            return
        for s in row.get("sells") or ():
            tid = int(s[0]) if isinstance(s, (list, tuple)) else int(s)
            t = towers.get(tid)
            typ = getattr(t, "type_name", None)
            if typ is None:
                continue
            if rec is None:
                m.put("sold_types", str(typ), int(rnd))
            else:
                m.write(rec, "sold_types", str(typ), int(rnd))

    def _remember(self, d: Decision, fld: str, value: Any) -> None:
        """``fld`` = ``value`` in the memory, noted in decision ``d``'s undo record (so :meth:`drop` undoes it)."""
        m = self.mem
        rec = next((r for r in reversed(m.undo) if r["token"] == d.token), None)
        if rec is None:
            m.put(fld, None, value)
        else:
            m.write(rec, fld, None, value)


#: the live bot's core (the table player's default; ``tools/replay_session.py --core tables`` studies it)
LIVE_CORE = RuleCoreV2


def _lives_of(obs: Any, state: Any, me: int) -> int | None:
    try:
        v = getattr(getattr(obs, "me", None), "lives", None)
        if v is not None:
            return int(v)
    except (TypeError, ValueError):
        pass
    try:
        return int(state.players[int(me)].lives) if state is not None else None
    except Exception:  # noqa: BLE001 - a stand-in state
        return None


def expected_leak(row: Mapping[str, Any], *, lives: int = 150, horizons: Sequence[str] | None = None,
                  uncapped: bool = False) -> float:
    """F2 (loss reading 2026-11-12): an ANSWER row's expected lives lost, raw fork leaks (not calibrated): per
    horizon ``natural fork leak x p_none + sum over its THREAT readings of p x raw lives lost + p_drop x the row's
    largest read leak at that horizon (its readings and the natural fork)``, the worst horizon (of ``horizons`` when
    given and present: "now" while our lives fall, as P1). A failed fork (no reading) counts ``lives``. The masses
    come from the row (``per_threat[k].p`` / ``.horizon``, ``p_none_by_horizon``, ``p_drop_by_horizon``; the
    DefenceLab stamps them); a row without them: every reading at one horizon, ``p_none = 1 - sum p``, no drop.
    ``uncapped`` (B5, ``RuleCoreV2.uncapped_leak``): a reading in which we die counts its ``lives_uncapped`` (the
    natural fork its ``natural_lives_lost.uncapped``) instead of the lives we had, so a row that delays the death
    reads a smaller leak (``DefenceLab._uncapped``)."""
    from bloonsim.lab.store import thaw

    per = thaw(row.get("per_threat")) or {}
    nll = thaw(row.get("natural_lives_lost")) or {}
    nat = nll.get("fork")
    if uncapped and nll.get("uncapped") is not None:
        nat = nll.get("uncapped")
    nat_l = float(lives) if nat is None else float(nat)
    pn = thaw(row.get("p_none_by_horizon")) or {}
    pdrop = thaw(row.get("p_drop_by_horizon")) or {}
    by_h: dict[str, list[tuple[float, float]]] = {}
    for v in per.values():
        if not isinstance(v, Mapping):
            continue
        h = str(v.get("horizon") or "?")
        raw = v.get("lives_lost")
        if uncapped and v.get("lives_uncapped") is not None:
            raw = v.get("lives_uncapped")
        by_h.setdefault(h, []).append((_num(v.get("p"), 0.0), float(lives) if raw is None else float(raw)))
    hs = set(pn) | set(by_h)
    if not hs:
        hs = {"now"}
    if horizons:
        want = [h for h in hs if h in set(horizons)]
        if want:
            hs = set(want)
    out = 0.0
    for h in hs:
        rows = by_h.get(h, [])
        p_none = _num(pn.get(h), max(0.0, 1.0 - sum(p for p, _l in rows))) if h in pn else \
            max(0.0, 1.0 - sum(p for p, _l in rows))
        worst = max([lv for _p, lv in rows] + [nat_l])
        out = max(out, sum(p * lv for p, lv in rows) + p_none * nat_l + _num(pdrop.get(h), 0.0) * worst)
    return float(out)


def _power_lock_ticks(gd: Any) -> int:
    """The rules' global power cooldown (``PowerGlobalCooldown``: 4 s in Default, 0 in Boosts Only) in ticks (0: no
    game data)."""
    try:
        from bloonsim.constants import DT

        return int(math.ceil(float(getattr(gd.rules, "power_global_cooldown", 0.0) or 0.0) / float(DT) - 1e-9))
    except Exception:  # noqa: BLE001 - no game data (synthetic tables)
        return 0


def cheapest_tower_price(gd: Any, loadout: Sequence[str]) -> float | None:
    """The placement price (base cost x the price modifier, multiples of 5) of the cheapest non-eco, non-manual-aim
    tower type of ``loadout``; None when it has none (coordinator 2026-11-13 (5): a power use's starting worth)."""
    from bloonsim.economy.sells import ECO_TOWERS

    try:
        from bloonsim.loadout.loadouts import MANUAL_AIM_TOWERS
    except Exception:  # noqa: BLE001
        MANUAL_AIM_TOWERS = ()  # noqa: N806
    pm = float(getattr(gd.rules, "price_modifier", 1.0))
    prices = [round(float(gd.towers[t].base_cost) * pm / 5.0) * 5.0 for t in loadout
              if t in gd.towers and t not in ECO_TOWERS and t not in MANUAL_AIM_TOWERS]
    return min(prices) if prices else None


def _paid_income(x: Any) -> float:
    """What one payout pays: ``income`` x ``income_multiplier`` (1 when the record has none) of an ECO row, a
    ``SideRead`` or an opening row (mapping)."""
    get = x.get if isinstance(x, Mapping) else (lambda k, d=None: getattr(x, k, d))
    inc = get("income", 0.0)
    mult = get("income_multiplier", 1.0)
    return float(0.0 if inc is None else inc) * float(1.0 if mult is None else mult)


def _sell_mod(gd: Any) -> float:
    try:
        return float(getattr(gd.rules, "sell_price_modifier", 0.8) or 0.8)
    except AttributeError:
        return 0.8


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
                           cash=ctx.get("cash"), seq=int(ctx.get("seq", 0) or 0), inflight=ctx.get("inflight"))
    return CoreContext(gd=getattr(ctx, "gd", None), economy_moves=tuple(getattr(ctx, "economy_moves", ()) or ()),
                       cash=getattr(ctx, "cash", None), seq=int(getattr(ctx, "seq", 0) or 0),
                       inflight=getattr(ctx, "inflight", None))


def _line_power(r: Mapping[str, Any]) -> bool:
    """A line row whose actions start with a power (a power option, an answer with a power, a reaction whose first
    action is ``ActivatePower``, e.g. ``line:react:RedHotSpikes``): the engine's global power lock refuses it."""
    if r.get("option") == "power" or r.get("power"):
        return True
    sp = r.get("spec")
    if isinstance(sp, Mapping) and sp.get("power"):
        return True
    fa = r.get("first_action")
    return isinstance(fa, Mapping) and str(fa.get("type")) == "ActivatePower"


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


__all__ = ["BOOST_MARGIN", "CATEGORY_NAMES", "LIVE_CORE", "P3_MIN", "P3_MIN_NARROW", "P3_WORST_MIN", "P_FLOOR",
           "RuleCore", "RuleCoreV1", "RuleCoreV2", "answer_actions", "answer_category", "belief_support",
           "branch_kill_fractions", "defence_curve_value", "expected_leak", "make_token", "rush_actions"]
