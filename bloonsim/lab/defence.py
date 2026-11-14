"""The DefenceLab (T6, ``docs/PLAN_2026-11-07_PRUNE_AND_TABLES.md`` §2.4, owner answers Q5 / Q6): keeps the THREAT
table (his rushes at us) and the ANSWER table (our priced defensive moves) of the :class:`~.store.TableStore` current,
forking every (answer, threat) pair on OUR field through the :class:`~.scheduler.LabScheduler`.

THREAT rows (``kind`` "threat", one per (his rush plan, horizon))
-----------------------------------------------------------------

``key`` = ``"<RushPlan.key>|<horizon>"``; ``base_tick``; ``plan`` = {key, family (the send model's / calibration's
family: RBG, YP, BWZ, Lead, Rainbow, Ceramic, Blimp), size (sends), rbe, boost, cost (to him), composition,
first_send_tick, source (``plausible`` / ``template`` / ``dump:L0`` / ``dump:L1``)}; ``family``; ``moab``; ``p`` (his
probability, below); ``p_family`` (the family's send-model probability at the horizon's cell); ``horizon`` (``now``,
``+1``, ``+2``: the rush's first send right after his k-th income payout from now, his cash the ECO row's projection
``cash + k x income x multiplier``, the bound ``cash_hi + (k + 1) payouts`` as ``search.evaluate.his_cash_hi``);
``p_death_hold`` (calibrated, our hold answered by the instant self policy as today); ``lives_lost_hold`` = {fork (raw
fork leak), lo, p50, hi (the survive table's q10 / q50 / q90)}; ``p_death_best`` / ``best_answer_key`` (the lowest
P(death) any computed answer of this root reads against the row; ties: the cheaper priced cost, then the key);
``his_type`` (the belief's top defender type) and ``his_policy`` (the status line below); ``confidence`` = {forks,
calib_n, answers}; ``boundary`` = ``|p x p_death_hold - p_floor|``; ``rank`` = ``p x p_death_hold`` (higher first).

The rows come from his side (``opponent.sends``): per horizon the worst plausible plan of every family
(``rush_distribution``), the round's pro templates at :data:`~bloonsim.opponent.sends.PRO_RUSH_ROUNDS`
(``template_rushes``) and his complete dump at his liquid tiers (``rush.enumerate.enumerate_rushes`` on his ECO row:
``L0`` = his cash bound, ``L1`` = + his eco sells; per (family, tier) the full count of the highest RBE, boosted when
his Bloon Boost is up). **p**: a family's send-model mass ``p_f`` (``family_probs``) is split over its rows by the
cell's size distribution (``size_over_income`` quantiles, linear between them, extrapolated on the last slope to 1): a
rush of size s is charged to the largest row at most s, the family's plausible row also takes every size below it (so
with no bigger row it carries ``p_f`` exactly as today's P1), and the largest row, the dump, takes the tail
``p_f x P(size >= its cost)``: its all-in probability. Sizes below a non-plausible family's smallest row stay in
``p_none``. Selection: per horizon the most probable MOAB-class row first (kept whenever legal, even at p 0), then the
rest by p (then RBE) up to ``max_threats`` in all; the mass of the rows dropped is that horizon's ``p_drop``, charged
the worst P(death) read (as ``evaluate.death_prob``); ``p_none_h = 1 - sum of the horizon's masses``.

ANSWER rows (``kind`` "answer", one per :class:`~.answers.AnswerSpec`)
--------------------------------------------------------------------

``key`` = ``AnswerSpec.key``; ``base_tick``; ``spec`` (``to_dict``); ``answer_kind``; ``cost``; ``sells``;
``net_cash``; ``power`` / ``power_price``; ``priced_cost`` = cost + power_price; ``eco_delta`` =
``economy.eco_table.eco_delta(ours, spend=cost + power_price, sells=the spec's sells)`` (forward economy at +3 payouts:
a power use is spend at its priced future value, never free); ``p_death_natural`` / ``natural_lives_lost`` (no rush:
the natural rounds to the last horizon's end on the board the answer leaves, the m15 class); ``per_threat`` = {threat
key: {p_death, lives_lost (raw fork leak), lives_p50 (calibrated), inherited}}; ``p_death_by_horizon`` = per horizon
``pd_h = sum_i p_i P(death | answer, rush_i) + p_none_h x p_death_natural + p_drop_h x the worst read``;
``p_death_expected`` = ``max_h pd_h`` (P1 of the answer: the round's rush mass comes once and its timing is unknown, so
P1 charges the worst timing; with ``horizons=("now",)`` it is today's ``evaluate.death_prob`` exactly);
``e_lives_lost`` (the calibrated p50 lives, the same weights, at the worst horizon); ``passes_p1`` =
``p_death_expected <= p_floor``; ``rank_survive_now`` (position by p_death_natural, then priced cost, then key; 1 =
best), ``rank_survive_rush`` (by p_death_expected, then priced cost, then key), ``rank_eco`` (P1-passing rows first by
eco_delta descending, then every row above the floor by p_death_expected; then priced cost, key); ``rank`` =
``-rank_survive_rush`` (the store's ``top`` sorts higher first); ``boundary`` = ``|p_death_expected - p_floor|``;
``confidence`` = {forks (readings the row rests on), own_forks, inherited, shared, threats, calib_n}; ``refused`` (the
engine refused an action of the answer on a clone: no forks, P(death) 1); ``shared_with`` (the answer whose forks it
reuses: same post-apply board signature, power and abilities); ``monotone``; ``notes``. Ranks are recomputed over
every row whenever one lands (rows are rebuilt and republished, never mutated in the store).

Calibration: each fork's lives lost F maps to P(death) = ``Calibration.p_real_ge("survive", round, family, F,
need)``, ``need = lives - evaluate.lives_floor(lives) + 1`` (``evaluate.lives_floor`` imported, the formula
re-implemented here as :func:`p_death_of`, the packaged ``calibration.json`` by default, the same table and bins); a
failed fork reads 1; rows carry the raw fork leak beside it. The family key (``calib_family``): ``"evaluate"`` (the
default) passes what ``evaluate.death_prob`` passes, ``RushPlan.family``, which is a tuple (variant keys, shares,
spacing, boost), so no family cell ever matches and the pooled rush row is read (an empty tuple reads the band's
``natural`` cell); ``"send_model"`` reads the family's own cell (``survive|<band>|Blimp`` ...) when it holds enough
samples. The difference is large: at r16-20 and 150 lives a dead fork (F = 150) reads 0.152 on the pooled row and
0.018 on the Blimp cell, so the fitted table passes P1 against rushes whose fork kills us (a calibration question
for the coordinator; the row's ``calib_cell`` names the cell read). The natural forks read the ``natural`` cell.

Forks and scheduling
--------------------

One root forker per :meth:`DefenceLab.refresh` (``fork.forker.make_forker`` on our field). Each LabJob is one ANSWER
row: its ``build`` returns one ``plan`` ForkJob per (answer, threat) pair plus the natural-round (no rush) fork, the
answer's actions stamped at ``tick + offset`` (enact latency, the spec's own offsets: the fork plays the answer and the
rush on one timeline, PLAN §2.4) with the self policy (``evaluate.our_policy``: a ReactionPolicy armed with the
monotone catalogue, as today's P1 forks) answering each rush. Before forking, the answer is applied once on a clone
(``answers.apply_answer``): a refused answer gets a row without forks, the new tower of a ``place_chain`` row is bound
to its real id, and an answer whose real post-apply board signature (plus power and abilities) equals one already
computed at this root reuses that row's readings (``shared_with``). ``fork_mode="applied"`` instead builds each
answer's forker from the applied clone (the instruction's literal form; it costs one forker / pool session per answer
and starts the rush's earlier sends late, at the clone's tick).

Order (explicit priorities on the scheduler's tiers): (1) the hold x every THREAT row plus its natural fork
(:data:`PRIO_HOLD`, above every default tier: it is P1 of doing nothing); when it lands the THREAT rows are rebuilt and
the answers are submitted: (2) when the hold fails P1, every answer by priced cost ascending (the cheapest first) in the
dirty tier (:data:`PRIO_ANSWER_URGENT` 4.0-4.9), (3) otherwise by priced cost ascending between the overdue and the
never-computed tier (3.0-3.85; the value of information of an answer when the hold passes is whether it is cheap enough
to matter). B1 (``urgent_order``, loss reading 2026-11-13 §7.5): in (2) the answers go strongest first
(:meth:`DefenceLab._strong_order`) and, on a new root whose hold still fails, the rows not read since the hold last
passed go before those already read. B2 (``answer_forks_min``, ``answer_cash_trigger``): in (3), while the hold's
expected leak is above 0 or our cash is above the trigger x the core's reserve, ``answer_forks_min`` rows a decision
(B1's order) run at :data:`PRIO_ANSWER_FIRST`, ahead of the offence lab. A monotone answer (no defence tower sold,
no targeting change) inherits the hold's reading of every THREAT row the hold survives (P(death) <= :data:`INHERIT_EPS`); the others fork every row.

His side: **his defender types' policies are not run in these forks.** ``VulnForker.run_plan`` has one policy slot,
the forker side's (ours); his rush (sends, spacing, his Bloon Boost tick) is played exactly, his towers and natural
rounds run natively, but his own reactions (his Tower Boost, his purchases) are not. His Tower Boost acts on his field
only, where nothing of ours is sent in a THREAT fork, so the lives we lose do not depend on it; the rows carry the
belief's top type for the record (``his_type``). ``tests/lab/test_defence.py`` pins this as an xfail.

His stream (T2 of the 2026-11-13 takeover loss reading, ``his_stream_window_ticks``, default 600, 0 = off): the
waves he sent onto our field in the last ``his_stream_window_ticks`` ticks, as we observed them (``refresh(his_sends=)``:
(first tick on our track, bloonset), the player's memory of ``Observation.own_field_sends``), are sent once more in
every fork of the generation (the hold, the natural fork, every answer's forks): the same sequence shifted so its
first send is bought at the root tick, the same spacing, plain sends (camo / regrow are not observed), only the
bloonsets his catalogue still unlocks at the root (:func:`his_stream_rows`), sent as his ``SendBloons`` through the
fork's input path (``VulnForker.set_his_stream``; his cash gets their price; a stream send refused for a full queue
is retried ``his_stream_retry_ticks`` later, default 10, the fork stepping in its normal chunks meanwhile). No scaling and no guess at his cash: he
keeps doing for the next window what he did in the last one; nothing seen, nothing added. Every row carries
``his_stream`` = {window_ticks, seen, sends, cost, illegal, span_ticks}.

Limits: the future horizons keep this round's send model cell and unlocks (no next-round view as
``evaluate.future_rushes`` takes at a round start); his stream is replayed once (one window), not to the fork's end,
and a stream send that his catalogue locks during the fork is refused there; the natural fork runs no
policy (the self policy answers rushes only); a ``place_chain`` row's tiers name the id its placement got on the
clone, so a self-policy placement landing first in the fork makes those tiers refused there (the row reads weaker);
the self policy is armed on the root board, so in an answer's fork it may spend the cash the answer already spent
(its purchases are then refused for cash).

LINE rows (``kind`` "line", M1 of the decision design, :meth:`DefenceLab._submit_lines`): on every root one fork per
option of ``decision_core.options.generate`` plus the wait line, the natural rounds to the start of round ``rnd +
line_horizon_rounds``, both sides' end states kept; read by ``RuleCoreV2``'s line block, never by :func:`rows_for_core`.
M2: the wait line first, then the options by the evaluation's bound, pruned below the best value read. M3
(``line_scenarios``): the scenarios of the design's §1.3 (:meth:`DefenceLab._line_scenarios`): the natural rounds with
his stream (``line_stream_window_ticks`` of his sends seen on our track, replayed by the line policy, whatever the
root forker's ``his_stream_window_ticks``) and his rushes of the THREAT rows (mass above 0, template rushes left out
unless ``line_pro_templates``), each line fork running our reaction (the self policy, trigger ``pi_react_rbe``)
before the line's own steps; staged by §3.3: the wait line on every scenario, an option on the natural rounds and
wait's worst scenario, the best three on the rest (``_line_stage2``); one row per option, the rush scenarios in
``row["scen"]``, valued by ``value.line_scen_value``.

The labs must be refreshed at least every ``max_age_ticks`` of the scheduler (600): its overdue re-queue re-runs a
row's last job, which forks the root that job was built on.

Measured 2026-11-07 (``tests/lab/test_defence.py::test_r20_refresh_two_workers``: 2-worker ForkPool, the defaults (3
horizons, 12 threats, 300 answers, self policy on, the packaged calibration), synthetic volcano r20 board: BananaFarm
2-0 + two Bloonchipper 2-0, our cash $4,500, his $5,000 at $600 income, natural waves off): a full refresh (hold,
then every answer) in 5.1 s wall (the hold's 13 forks in 0.69 s, the enumeration 0.55 s), 12 THREAT rows, 58 ANSWER
rows (the whole enumeration on this board), 559 forks run plus 195 readings inherited from the hold, 124 forks/s,
13.3 ms mean fork; 9 of the 58 rows pass P1. :data:`MEASURED` holds the same numbers.
"""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass, field, replace
from types import SimpleNamespace
from typing import Any, Callable, Iterable, Mapping, Sequence

from bloonsim.lab.scheduler import TIER_DIRTY, LabJob
from bloonsim.lab.store import Row, TableStore

THREAT_SCHEMA = "threat_row/1"
ANSWER_SCHEMA = "answer_row/1"
#: P1's floor (``search.evaluate.P1_MAX_DEATH``)
P_FLOOR = 0.02
HORIZONS: tuple[str, ...] = ("now", "+1", "+2")
MAX_THREATS = 12
MAX_ANSWERS = 300
#: a THREAT row the hold survives at P(death) at most this is inherited by monotone answers (no fork of their own)
INHERIT_EPS = 1e-3
#: the hold's priority (above every default tier of the scheduler: P1 of doing nothing first)
PRIO_HOLD = TIER_DIRTY + 0.99
#: the answers' priority band when the hold fails P1 (dirty tier, cheapest first) / when it passes
PRIO_ANSWER_URGENT = (4.0, 4.9)
PRIO_ANSWER = (3.0, 3.85)
#: B2 (loss reading 2026-11-13 §7.5): the ``answer_forks_min`` answer rows a decision forked while the hold passes run
#: at this priority: below the hold (:data:`PRIO_HOLD`), above the offence lab's rows (never computed 3.9, dirty
#: 4.0-4.999 by age: a dirty RUSH row older than 98.5 % of the scheduler's ``max_age_ticks`` still goes first)
PRIO_ANSWER_FIRST = TIER_DIRTY + 0.985
#: B1 (round-1 reading §7, the coordinator's decisions of 2026-11-13): the opening rows are queued first on a new root
#: (right below the hold, above every answer row); ``OPENING_SCHEMA`` their rows (kind "opening" in the ANSWER table,
#: never read by ``rows_for_core``: the core's R0 reads them by kind)
PRIO_OPENING = TIER_DIRTY + 0.989
OPENING_SCHEMA = "opening/1"
#: M1 (decision design 2026-11-13): the line rows (kind "line" in the ANSWER table, never read by ``rows_for_core``:
#: the core's line block reads them by kind), queued at :data:`PRIO_OPENING`
LINE_SCHEMA = "line/1"
#: B1: the free rows (targeting changes) a failing hold forks right after the strongest rows (``urgent_free_rows``)
URGENT_FREE_ROWS = 2
#: B2: answer rows forked ahead of the offence lab per decision while the hold passes (0: today's order)
ANSWER_FORKS_MIN = 1
#: B2: ... when the hold's expected leak is above 0 or our cash is above this x the core's reserve
ANSWER_CASH_TRIGGER = 1.0
#: the measured refresh of the r20 board (module docstring; ``test_r20_refresh_two_workers``, 2026-11-07)
MEASURED: dict[str, Any] = {"date": "2026-11-07", "workers": 2, "board": "volcano r20 synthetic", "wall_s": 5.1,
                            "hold_s": 0.69, "enumerate_s": 0.55, "threat_rows": 12, "answer_rows": 58, "forks": 559,
                            "inherited": 195, "forks_per_s": 124.5, "mean_fork_ms": 13.3, "p1_passing": 9}
#: the refresh summaries kept (``DefenceLab.history``)
HISTORY_KEPT = 50

_TABLE_THREAT = "threat"
_TABLE_ANSWER = "answer"
_KEEP_DUMP_FRACTION = 1.0


# ------------------------------------------------------------------------------------------------------------------
# calibration (the evaluator's formula)
# ------------------------------------------------------------------------------------------------------------------

def lives_need(lives: int) -> int:
    """The real leak that leaves fewer lives than ``evaluate.lives_floor``: ``max(1, lives - floor + 1)``."""
    from bloonsim.search.evaluate import lives_floor

    L = int(lives)
    return max(1, L - lives_floor(L) + 1)


def p_death_of(calib: Any, rnd: int, family: str | None, fork_lost: int | None, need: int, *,
               dead_fork_is_death: bool = False) -> float:
    """P(death) of one fork reading (module docstring "Calibration"); a failed fork (None) reads 1.
    ``dead_fork_is_death`` (``DefenceLab.dead_fork_is_death``, F1 of the 2026-11-12 loss reading): a fork whose raw
    lives lost is at or above ``need`` (we are dead in the fork) reads 1.0, not the calibrated value (the pooled row
    read a dead fork as 0.152, so a hold that dies in every rush fork passed P1)."""
    if fork_lost is None:
        return 1.0
    if dead_fork_is_death and int(fork_lost) >= int(need):
        return 1.0
    return float(min(1.0, max(0.0, calib.p_real_ge("survive", int(rnd), family, int(fork_lost), int(need)))))


def lives_interval(calib: Any, rnd: int, family: str | None, fork_lost: int | None) -> dict[str, Any]:
    """{fork, lo, p50, hi} of the real lives lost given the fork's (the survive table's q10 / q50 / q90)."""
    if fork_lost is None:
        return {"fork": None, "lo": None, "p50": None, "hi": None}
    lo, hi = calib.interval("survive", int(rnd), family, int(fork_lost))
    return {"fork": int(fork_lost), "lo": int(lo), "p50": float(calib.p50("survive", int(rnd), family,
                                                                             int(fork_lost))), "hi": int(hi)}


def _calib_n(calib: Any, rnd: int, family: Any) -> int:
    try:
        return int(calib.cell("survive", int(rnd), family).get("n", 0) or 0)
    except Exception:  # noqa: BLE001 - an identity table
        return 0


def _cell_name(rnd: int, family: Any) -> str:
    """The survive cell key a lookup names (a tuple family names no cell: the pooled row is read)."""
    from bloonsim.search.calibration import cell_key

    if family is None or isinstance(family, str) or not family:
        return cell_key("survive", int(rnd), family or None)
    return cell_key("survive", int(rnd), "<RushPlan.family tuple>") + " -> pooled"


# ------------------------------------------------------------------------------------------------------------------
# his rushes: the THREAT candidates
# ------------------------------------------------------------------------------------------------------------------

def horizon_payouts(h: str) -> int:
    """``now`` -> 0, ``+k`` -> k."""
    if h == "now":
        return 0
    if isinstance(h, str) and h.startswith("+"):
        return int(h[1:])
    raise ValueError(f"horizon {h!r}: 'now' or '+k'")


def size_cdf(cell: Mapping[str, Any] | None) -> Callable[[float], float]:
    """P(rush size / income <= x) from a send-model cell's ``size_over_income`` quantiles (p25 / p50 / p75 / p90),
    linear from (0, 0) through them, past p90 on the last segment's slope up to 1; no quantiles: 0 everywhere (every
    size counts as at least any row: the largest row takes the mass)."""
    q = (cell or {}).get("size_over_income") or None
    if not q:
        return lambda x: 0.0
    pts: list[tuple[float, float]] = [(0.0, 0.0)]
    for name, pr in (("p25", 0.25), ("p50", 0.5), ("p75", 0.75), ("p90", 0.9)):
        v = q.get(name)
        if v is None:
            continue
        x = max(float(v), pts[-1][0])
        if x <= pts[-1][0] + 1e-12:
            pts[-1] = (pts[-1][0], max(pts[-1][1], pr))
        else:
            pts.append((x, pr))
    if len(pts) < 2:
        return lambda x: 0.0
    (xa, pa), (xb, pb) = pts[-2], pts[-1]
    slope = (pb - pa) / (xb - xa) if xb > xa else math.inf

    def F(x: float) -> float:
        x = float(x)
        if not math.isfinite(x):
            return 1.0 if x > 0 else 0.0
        if x <= 0.0:
            return 0.0
        for (x0, p0), (x1, p1) in zip(pts, pts[1:]):
            if x <= x1:
                return p0 + (p1 - p0) * (x - x0) / (x1 - x0)
        return min(1.0, pb + slope * (x - xb)) if math.isfinite(slope) else 1.0

    return F


@dataclass
class _Cand:
    plan: Any
    source: str
    family: str
    horizon: str
    offset: int
    p: float = 0.0
    p_family: float = 0.0
    moab: bool = False
    #: the family key the calibration is read with (``DefenceLab.calib_family``)
    cal_family: Any = None


def partition(rows: Sequence[_Cand], p_f: float, F: Callable[[float], float], income: float,
              base_key: str | None) -> dict[str, float]:
    """The family mass ``p_f`` split over its ``rows`` (module docstring "p"): plan key -> mass."""
    rs = sorted(rows, key=lambda c: (float(c.plan.cost), c.plan.key))
    if not rs:
        return {}
    inc = float(income)
    xs = [(float(c.plan.cost) / inc) if inc > 0 else math.inf for c in rs]
    Fx = [F(x) if inc > 0 else 0.0 for x in xs]
    out: dict[str, float] = {}
    b = next((i for i, c in enumerate(rs) if c.plan.key == base_key), None)
    for j, c in enumerate(rs):
        upper = Fx[j + 1] if j + 1 < len(rs) else 1.0
        if b is not None and j < b:
            m = 0.0
        elif b is not None and j == b:
            m = upper
        else:
            m = max(0.0, upper - Fx[j])
        out[c.plan.key] = float(p_f) * max(0.0, min(1.0, m))
    return out


def _plan_family(plan: Any, gd: Any) -> str:
    from bloonsim.opponent.sends import _plan_family as pf

    return str(pf(plan, gd) or "RBG")


def _is_moab(plan: Any) -> bool:
    from bloonsim.economy.ledger import moab_class

    try:
        return bool(moab_class(plan.composition))
    except Exception:  # noqa: BLE001
        return False


def threat_candidates(state: Any, me: int, gd: Any, his_row: Any, *, tick: int, horizons: Sequence[str],
                      max_threats: int, our_lives: float, notes: list[str]) -> tuple[list[_Cand], dict[str, Any]]:
    """His rushes at us per horizon with their masses (module docstring "THREAT rows"); returns (the kept rows in
    selection order, per horizon {p_none, p_drop, cell, probs})."""
    from bloonsim.analysis._core import BLOON_BOOST
    from bloonsim.match import powers as mp
    from bloonsim.opponent import sends as S
    from bloonsim.rush.enumerate import FundingTiers, enumerate_rushes
    from bloonsim.trace.dataset_tables import family_of as ds_family

    me = int(me)
    him = 1 - me
    rnd = int(state.round.current or state.sides[me].round.round or 1)
    obs = SimpleNamespace(round=rnd)
    inc = float(his_row.income)
    inc_eff = inc * float(his_row.income_multiplier or 1.0)
    hi0 = float(his_row.cash_interval[1]) if his_row.cash_interval else float(his_row.cash)
    try:
        boost_ready = bool(mp.is_ready(state, gd, him, BLOON_BOOST))
    except Exception:  # noqa: BLE001 - no tracker
        boost_ready = False
    reads = list(his_row.horizon_ticks)
    by_h: dict[str, list[_Cand]] = {}
    info: dict[str, Any] = {}
    for h in horizons:
        k = horizon_payouts(h)
        cash = float(his_row.cash) + k * inc_eff
        cash_hi = hi0 + (k + 1) * inc_eff
        offset = 0 if k == 0 else (int(reads[k - 1]) - int(tick) if k - 1 < len(reads) else k * 360)
        cands: list[_Cand] = []
        base: dict[str, str] = {}
        try:
            dist, dinfo = S.rush_distribution(obs, state, gd, him=him, cash=cash, cash_hi=cash_hi, income=inc,
                                              boost_ready=boost_ready, our_lives=our_lives, max_rushes=10 ** 6)
        except Exception as e:  # noqa: BLE001 - no plausible rows this horizon (noted)
            notes.append(f"{h}: rush_distribution: {type(e).__name__}: {e}")
            dist, dinfo = [], {}
        for plan, _p in dist:
            fam = _plan_family(plan, gd)
            cands.append(_Cand(plan, "plausible", fam, h, offset))
            base.setdefault(fam, plan.key)
        if rnd in S.PRO_RUSH_ROUNDS:
            try:
                for plan in S.template_rushes(obs, state, gd, him=him, cash_hi=cash_hi, income=inc,
                                              boost_ready=boost_ready, round=rnd):
                    cands.append(_Cand(plan, "template", _plan_family(plan, gd), h, offset))
            except Exception as e:  # noqa: BLE001
                notes.append(f"{h}: template_rushes: {type(e).__name__}: {e}")
        try:
            specs = enumerate_rushes(state, him, gd, FundingTiers(L0=cash_hi, L1=cash_hi + float(his_row.sellable_eco)),
                                     his_boost_ready=False)
        except Exception as e:  # noqa: BLE001
            notes.append(f"{h}: enumerate_rushes: {type(e).__name__}: {e}")
            specs = []
        best: dict[tuple[str, str], Any] = {}
        for s in specs:
            if s.bait or abs(float(s.fraction) - _KEEP_DUMP_FRACTION) > 1e-9:
                continue
            fam = str(ds_family(str(s.bloon)))
            kk = (fam, s.funding_tier)
            cur = best.get(kk)
            score = (int(s.rbe), s.boost != "none", -float(s.cost), s.key)
            if cur is None or score > cur[0]:
                best[kk] = (score, s)
        for (fam, tier), (_sc, s) in sorted(best.items()):
            cands.append(_Cand(s.plan, f"dump:{tier}", fam, h, offset))
        # one row per plan (the first source wins: plausible, template, dump)
        seen: dict[str, _Cand] = {}
        for c in cands:
            seen.setdefault(c.plan.key, c)
        cands = list(seen.values())
        key, cell = S.send_cell(rnd, inc, cash, our_lives)
        probs = S.family_probs(rnd, inc, cash, our_lives)
        F = size_cdf(cell)
        fams: dict[str, list[_Cand]] = {}
        for c in cands:
            c.moab = _is_moab(c.plan)
            fams.setdefault(c.family, []).append(c)
        for fam, rows in fams.items():
            pf = float(probs.get(fam, 0.0))
            mass = partition(rows, pf, F, inc, base.get(fam))
            for c in rows:
                c.p = mass.get(c.plan.key, 0.0)
                c.p_family = pf
        by_h[h] = cands
        info[h] = {"cell": key, "probs": {f: round(v, 4) for f, v in sorted(probs.items())},
                   "offset": int(offset), "cash": round(cash, 1), "cash_hi": round(cash_hi, 1),
                   "candidates": len(cands), "p_rows": 0.0, "p_drop": 0.0, "p_none": 1.0}
    # the selection: per horizon its most probable MOAB-class row first, then by p
    kept: list[_Cand] = []
    first = []
    for h in horizons:
        m = sorted((c for c in by_h.get(h, ()) if c.moab), key=lambda c: (-c.p, -int(c.plan.rbe), c.plan.key))
        if m:
            first.append(m[0])
    rest = sorted((c for h in horizons for c in by_h.get(h, ()) if not any(c is f for f in first)),
                  key=lambda c: (-c.p, -int(c.plan.rbe), horizons.index(c.horizon), c.plan.key))
    for c in first + rest:
        if len(kept) >= max(1, int(max_threats)):
            break
        if c.p <= 0.0 and not c.moab:
            continue
        kept.append(c)
    kept_ids = {id(c) for c in kept}
    for h in horizons:
        rows = by_h.get(h, ())
        p_rows = sum(c.p for c in rows if id(c) in kept_ids)
        p_drop = sum(c.p for c in rows if id(c) not in kept_ids)
        info[h]["p_rows"] = round(p_rows, 6)
        info[h]["p_drop"] = round(p_drop, 6)
        info[h]["p_none"] = round(max(0.0, 1.0 - p_rows - p_drop), 6)
    order = {h: i for i, h in enumerate(horizons)}
    kept.sort(key=lambda c: (order[c.horizon], -c.p, c.plan.key))
    return kept, info


# ------------------------------------------------------------------------------------------------------------------
# his stream (module docstring "His stream")
# ------------------------------------------------------------------------------------------------------------------

def his_stream_rows(state: Any, me: int, gd: Any, sends: Iterable[tuple[int, str]], *, tick: int,
                    window_ticks: int) -> tuple[tuple[tuple[int, str], ...], dict[str, Any]]:
    """(rows, info): his waves seen on our track (``sends``: (first tick, bloonset); a first tick below 0, unknown,
    is skipped) with a first tick in ``[tick - window_ticks, tick]``, in tick order, shifted so the first one is
    bought at ``tick`` (each row ``tick + first tick - the window's first first tick``), kept when his plain send of
    that bloonset is unlocked now (``analysis.sends.catalogue``). ``info`` = {window_ticks, seen, sends, cost (his
    plain price of the rows), illegal (seen but locked now), span_ticks}. ``window_ticks`` <= 0: nothing."""
    W = int(window_ticks)
    T = int(tick)
    allk = [(int(f), str(b)) for f, b in (sends or ())]
    known = [f for f, _b in allk if f >= 0 and f <= T]
    info: dict[str, Any] = {"window_ticks": W, "seen": 0, "sends": 0, "cost": 0.0, "illegal": 0, "span_ticks": 0,
                            "known": len(allk), "unknown_tick": sum(1 for f, _b in allk if f < 0),
                            "last_age": (T - max(known)) if known else None}
    if W <= 0:
        return (), info
    seen = sorted({(int(f), str(b)) for f, b in (sends or ()) if int(f) >= 0 and T - W <= int(f) <= T})
    info["seen"] = len(seen)
    if not seen:
        return (), info
    from bloonsim.analysis.sends import catalogue

    cat = {v.bloonset: v for v in catalogue(state, 1 - int(me), gd, modifiers=((False, False),))}
    f0 = seen[0][0]
    rows = tuple((T + f - f0, b) for f, b in seen if b in cat)
    info.update(sends=len(rows), cost=round(sum(float(cat[b].cost) for _t, b in rows), 2),
                illegal=len(seen) - len(rows), span_ticks=(rows[-1][0] - rows[0][0]) if rows else 0)
    return rows, info


# ------------------------------------------------------------------------------------------------------------------
# the lab's per-root context
# ------------------------------------------------------------------------------------------------------------------

@dataclass
class _Threat:
    key: str
    plan: Any  # the RushPlan as forked (shifted to its horizon)
    cand: _Cand
    end_tick: int


@dataclass
class _Gen:
    gen: int
    state: Any
    me: int
    tick: int
    rnd: int
    lives0: int
    need: int
    threats: list[_Threat]
    hinfo: dict[str, Any]
    specs: dict[str, Any]
    order: list[str]
    forker: Any
    policy: Any
    policy_note: str
    nat_end: int
    H: int
    eco_ours: Any
    his_type: str | None
    notes: list[str]
    t_start: float
    eco_types: frozenset[str] = frozenset()
    #: his stream replayed in this generation's forks (:func:`his_stream_rows`): rows and info
    stream: tuple[tuple[int, str], ...] = ()
    stream_info: dict[str, Any] = field(default_factory=dict)
    hold: dict[str, Any] | None = None
    dying: frozenset[str] = frozenset()
    pending: set[str] = field(default_factory=set)
    sigs: dict[tuple, str] = field(default_factory=dict)
    forks: int = 0
    t_hold: float | None = None
    t_done: float | None = None
    submitted: int = 0
    #: B2: the answers in B1's order (the promotion order) and the keys promoted ahead of the offence lab
    queue: list[str] = field(default_factory=list)
    promoted: set[str] = field(default_factory=set)
    #: the answer rows landed on this root and the dearest of them (priced cost, key; the decision log's ``lab``)
    landed: int = 0
    dearest: tuple[float, str] | None = None
    #: B1 (round-1 reading §7, ``RuleCoreV2.opening_by_fork``): the opening rows of this root, key -> (candidate or
    #: None for "open:stop", its fork policy); M1: the line rows of this root, key -> (option or None for the wait
    #: line, its fork policy)
    openings: dict = field(default_factory=dict)
    #: M1: the root's reads for the line rows (both sides' ``SideRead``, the cash after pending actions, the save
    #: limit, the horizon estimate, the round's start tick, the stop round)
    line_root: dict = field(default_factory=dict)
    #: M2: the line rows' values read on this root, the options' bounds, the keys submitted / pruned, the options
    #: carried from the previous root, the fork's tick cap
    line_v: dict = field(default_factory=dict)
    line_ub: dict = field(default_factory=dict)
    #: follow-up item 1: the reading order's key (the bound without the price's sell-rule loss)
    line_ord: dict = field(default_factory=dict)
    line_submitted: set = field(default_factory=set)
    line_pruned: set = field(default_factory=set)
    line_carried: int = 0
    line_end: int = 0
    #: M3: the root's scenarios (``value.scenario_weights``' ``scen``), every scenario name (``"nat"`` first), the
    #: rush plans by key, the line rows as merged over the stages, the options' closed-form dFW, wait's worst
    #: scenario (stage 1), the options given their stage 2, the carried options (queued behind wait), his stream info
    line_scen: dict = field(default_factory=dict)
    line_scen_all: tuple = ("nat",)
    line_threats: dict = field(default_factory=dict)
    line_rows: dict = field(default_factory=dict)
    line_dfw: dict = field(default_factory=dict)
    line_sstar: str | None = None
    line_stage2: set = field(default_factory=set)
    line_carry: list = field(default_factory=list)
    line_stream_info: dict = field(default_factory=dict)
    #: item 11: the one-step options dropped as duplicates; the scenario rows inherited from wait's (no fork); the
    #: options given their stage 3 (the base scenario to the start of round ``rnd + hr + 1``)
    line_dups: int = 0
    line_inherited: int = 0
    line_stage3: dict = field(default_factory=dict)
    #: the stage-3 choice by the shared line table (``value.line_table``): jobs submitted on this root (wait included),
    #: those for rows other than wait (the budget ``line_stage3_max`` counts these), whether the first submission
    #: (wait and the first two candidates) went out, the precondition (every option read or pruned) at the last call,
    #: and the first candidate there (an allowed row above wait, None: none)
    line_stage3_n: int = 0
    line_stage3_rows_n: int = 0
    line_stage3_started: bool = False
    line_stage3_ready: bool = False
    line_stage3_first: str | None = None
    #: the options whose line fork was refused (read, with no value: the stage-3 precondition counts them as read)
    line_refused: set = field(default_factory=set)
    #: round 3 item 1: what this root's rows depend on (``DefenceLab._carry_ctx``); the options whose row of an earlier
    #: root still holds (key -> the cache entry), landed without a fork once wait's row is in; the options whose
    #: earlier row no longer holds (re-read); the read root of each landed row's dependencies
    line_ctx: Any = None
    line_carry_rows: dict = field(default_factory=dict)
    line_stale: set = field(default_factory=set)
    line_row_ctx: dict = field(default_factory=dict)
    line_carry_landed: bool = False
    line_stale_why: dict = field(default_factory=dict)
    #: round 9 item 1 (the typed mix): his side's policy with the belief's second type as its typed part, that type
    #: and its weight (normalised over the top two; None / 0: no mix on this root); the second-type reads back (key
    #: -> fork fields), the keys submitted for one, each landed row's value under the top type and how it was mixed
    t2_policy: Any = None
    t2_type: str | None = None
    t2_w: float = 0.0
    t2_reads: dict = field(default_factory=dict)
    t2_sub: set = field(default_factory=set)
    line_v1: dict = field(default_factory=dict)
    t2_how: dict = field(default_factory=dict)
    t2_mix: Any = None
    #: round 10 decision B: the recourse options (sales, the reaction's answers) this root offers
    line_recourse: int = 0


@dataclass
class _Inherited:
    """Item 11: a scenario row of an option taken from wait's (``DefenceLab._line_inherit``): the fork fields."""

    fields: dict


@dataclass
class _Build:
    """What a job's ``build`` decided (read by its ``on_result``)."""

    tkeys: list[str] = field(default_factory=list)
    natural: bool = False
    inherited: list[str] = field(default_factory=list)
    refused: str = ""
    shared_with: str | None = None
    notes: list[str] = field(default_factory=list)


HIS_POLICY = ("not modelled: run_plan has one policy slot (ours); his rush and Bloon Boost are played, his own "
              "reactions (Tower Boost, purchases) are not; they act on his field only")


def _monotone(spec: Any, eco_types: frozenset[str], towers: Mapping[int, Any]) -> bool:
    """No defence tower sold and no targeting / flight path change: an answer that can only add defence."""
    for _o, a in spec.actions:
        n = type(a).__name__
        if n in ("SetTargeting", "TowerCommand"):
            return False
        if n == "SellTower":
            t = towers.get(int(a.tower_id))
            if t is None or str(t.type_name) not in eco_types:
                return False
    return True


def option_saves(o: Any) -> bool:
    """Round 3 item 3: the option adds defence at all (a tower, tier, targeting change or power), or sells (cash freed
    for the reaction): only such an option is bounded alive in a scenario where wait dies (``value.option_bound``)."""
    if o is None:
        return False
    sp = getattr(o, "spec", None)
    if sp is not None and getattr(sp, "sells", ()):
        return True
    return not bool(getattr(o, "eco", False)) and str(getattr(o, "kind", "")) != "rush"


def option_family(o: Any, state: Any, me: int) -> tuple:
    """Round 3 item 2: the family of an option for the reading order's estimate of an option never read (its kind,
    eco or not, its first action's class and tower / power type, an upgrade's path)."""
    a = getattr(o, "first", None)
    typ = getattr(a, "tower", None) or getattr(a, "power", None)
    tid = getattr(a, "tower_id", None)
    if typ is None and tid is not None:
        try:
            t = state.sides[int(me)].towers.get(int(tid))
            typ = None if t is None else str(t.type_name)
        except Exception:  # noqa: BLE001 - a stand-in state
            typ = None
    return (str(getattr(o, "kind", "")), bool(getattr(o, "eco", False)), type(a).__name__, typ,
            getattr(a, "path", None))


#: M8: the most actions of a line row kept for following (the rest of the line is read again at its end trigger)
FOLLOW_MAX = 48


def _follow_rows(acted: Sequence[Any]) -> list[list]:
    """M8: a fork's accepted policy actions as plain rows ``[tick, action dict, cash]`` (``lab.answers``
    ``action_to_dict``; the core rebuilds them with ``action_from_dict``), in tick order, at most :data:`FOLLOW_MAX`."""
    from bloonsim.lab.answers import action_to_dict

    out = []
    for t, a, c in sorted(acted, key=lambda x: int(x[0]))[:FOLLOW_MAX]:
        try:
            out.append([int(t), action_to_dict(a), round(float(c), 2)])
        except Exception:  # noqa: BLE001 - an action that is not plain data: the line stops there
            break
    return out


#: round 5: the most change points of a fork's track a row keeps
TRACK_MAX = 240


def _track_rows(track: Sequence[Any]) -> list[list]:
    """Round 5 items 4-5: a fork's ``(tick, cash, lives, income)`` track as its change points (the first point, then
    each point where one of them changed), plain rows: the fork's own step function of cash, lives and income at the
    policy's decision ticks, at most :data:`TRACK_MAX` points."""
    out: list[list] = []
    for t, c, lv, inc in sorted(track, key=lambda x: int(x[0])):
        p = [int(t), round(float(c), 1), int(lv), round(float(inc), 2)]
        if not out or out[-1][1:] != p[1:]:
            out.append(p)
            if len(out) >= TRACK_MAX:
                break
    return out


def _sends_hold(then: Any, now: Any) -> bool:
    """Round 3 item 1: no new send since ``then`` (``decision_core.his_sends.HisSends`` of one side): the purchase
    counter is the same; without one, no wave in flight that was not there, and no more new queued waves than flights
    gone into the queue (``DecisionRunner._new_send``'s reading)."""
    if then is None or now is None:
        return then is None and now is None
    if then.counter is not None and now.counter is not None:
        return int(now.counter) == int(then.counter)
    flying = sum(1 for k in then.keys if k[0] == 1 and k not in now.keys)
    new_q = [k for k in now.keys - then.keys if k[0] == 0]
    new_f = [k for k in now.keys - then.keys if k[0] == 1]
    return not new_f and len(new_q) <= flying


def _num(x: Any, default: float = math.inf) -> float:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return default
    return v if math.isfinite(v) else default


# ------------------------------------------------------------------------------------------------------------------
# the lab
# ------------------------------------------------------------------------------------------------------------------

class DefenceLab:
    """The THREAT and ANSWER tables' lab (module docstring). ``belief_fn()``: the opponent Belief (its top type is
    recorded; None: no belief); ``calibration``: a ``search.calibration.Calibration`` (default the packaged table);
    ``self_policy``: our reaction policy answers each rush in the forks (as today's P1; False: a pure hold);
    ``fork_mode``: ``"stamp"`` (default) or ``"applied"`` (module docstring)."""

    def __init__(self, gd: Any, store: TableStore, scheduler: Any, *, belief_fn: Callable[[], Any] | None = None,
                 calibration: Any = None, p_floor: float = P_FLOOR, horizons: Sequence[str] = HORIZONS,
                 max_threats: int = MAX_THREATS, max_answers: int = MAX_ANSWERS, self_policy: bool = True,
                 fork_mode: str = "stamp", inherit_eps: float = INHERIT_EPS, validate_answers: bool = True,
                 calib_family: str = "evaluate", seed: int = 1, inherit_on_fail: bool = True,
                 dead_fork_is_death: bool = True, urgent_order: bool = True,
                 urgent_free_rows: int = URGENT_FREE_ROWS, answer_forks_min: int = ANSWER_FORKS_MIN,
                 answer_cash_trigger: float = ANSWER_CASH_TRIGGER,
                 reserve_fn: Callable[[int], float] | None = None, his_stream_window_ticks: int = 0,
                 his_stream_retry_ticks: int = 10) -> None:
        if fork_mode not in ("stamp", "applied"):
            raise ValueError(f"fork_mode {fork_mode!r}: 'stamp' or 'applied'")
        if calib_family not in ("evaluate", "send_model"):
            raise ValueError(f"calib_family {calib_family!r}: 'evaluate' or 'send_model'")
        #: "evaluate": the survive cell read exactly as ``evaluate.death_prob`` reads it (``RushPlan.family``, a
        #: tuple: the pooled rush row; an empty one: the band's natural cell); "send_model": the family's own cell
        self.calib_family = calib_family
        for h in horizons:
            horizon_payouts(h)
        self.gd = gd
        self.store = store
        self.scheduler = scheduler
        self.belief_fn = belief_fn
        if calibration is None:
            from bloonsim.search.calibration import Calibration

            calibration = Calibration.load()
        self.calib = calibration
        self.p_floor = float(p_floor)
        self.horizons = tuple(horizons)
        self.max_threats = max(1, int(max_threats))
        self.max_answers = max(1, int(max_answers))
        self.self_policy = bool(self_policy)
        self.fork_mode = fork_mode
        self.inherit_eps = float(inherit_eps)
        #: False (RuleCoreV2's R10): when the hold fails P1 no answer inherits the hold's readings (every answer
        #: forks every THREAT row: the inherited reads made "hold" win lethal picks headless)
        self.inherit_on_fail = bool(inherit_on_fail)
        #: F1 (loss reading 2026-11-12): a fork reading in which we are dead (raw lives lost >= need) reads P(death)
        #: 1.0, not the calibrated value; False: the calibration as before (``runner_kw.defence_kw`` switches it)
        self.dead_fork_is_death = bool(dead_fork_is_death)
        #: B1 (loss reading 2026-11-13 §7.5): when the hold fails P1 the answers are forked strongest first
        #: (:meth:`_strong_order`) and a new root whose hold still fails forks the rows not yet read before the ones
        #: read on an older root; False: cheapest first, every root from the start (as before)
        self.urgent_order = bool(urgent_order)
        #: B1: the free rows (targeting changes) forked right after the strongest rows; the rest come later
        self.urgent_free_rows = max(0, int(urgent_free_rows))
        #: B2: while the hold passes and its expected leak is above 0 or our cash is above ``answer_cash_trigger`` x
        #: the reserve, this many answer rows a decision (B1's order) are forked ahead of the offence lab; 0: off
        self.answer_forks_min = max(0, int(answer_forks_min))
        self.answer_cash_trigger = float(answer_cash_trigger)
        #: the core's reserve floor by round (``RuleCoreV2._reserve_floor``; the player passes it), raised to the
        #: cheapest passing paid cash answer as the core does; None: that answer alone
        self.reserve_fn = reserve_fn
        #: B1: answer keys read (row landed) on a root whose hold failed, since the last passing hold
        self._urgent_seen: set[str] = set()
        #: B2: the latest promotion's summary (``stats``)
        self.b2_last: dict[str, Any] = {}
        #: T2 (loss reading 2026-11-13): his waves on our field in the last this many ticks are sent once more in
        #: every fork of the root forker (the hold and the answers; module docstring "His stream"); 0 = off (no
        #: stream, as before; the default: the league dropped def-stream at the position stage, run 4). The line
        #: forks carry their own stream (``line_stream_window_ticks``, M3), whatever this is
        self.his_stream_window_ticks = max(0, int(his_stream_window_ticks))
        #: a stream send refused for a full queue is retried this many ticks later (the fork steps in its normal
        #: chunks meanwhile; 1: the next tick with one-tick steps, as the plan's sends)
        self.his_stream_retry_ticks = max(1, int(his_stream_retry_ticks))
        self.validate_answers = bool(validate_answers)
        self.seed = int(seed)
        #: ``RuleCoreV2.lines_scenarios_from_round`` (set by the player): a root of an earlier round runs with
        #: ``line_scenarios`` and the flags chained on it off (:meth:`line_flags`); 0 = from the start
        self.line_scenarios_from_round = 0
        #: ``RuleCoreV2.line_react_before_scen`` (set by the player): the reaction inside every line fork also before
        #: ``line_scenarios_from_round`` (with ``line_scenarios`` on); False: with the scenarios only
        self.line_react_before_scen = False
        self._lock = threading.RLock()
        self._gen_n = 0
        self._g: _Gen | None = None
        #: round 3 item 1: option key -> its last landed line row, the root it was read on (``_carry_ctx``), the
        #: option's own key, its advantage over wait's row of that root and its family (``_line_cache_put``)
        self._line_cache: dict[str, dict[str, Any]] = {}
        #: answer key -> its row dict (the rows as published; ranks updated in place, then republished)
        self._answers: dict[str, dict[str, Any]] = {}
        self._answer_gen: dict[str, int] = {}
        self.history: list[dict[str, Any]] = []

    def line_flags(self, rnd: int) -> dict[str, bool]:
        """The effective line flags of a root of round ``rnd``: ``scenarios`` (``line_scenarios``), ``answers``
        (``line_answers``), ``sends`` (``line_sends``), ``rush`` (``line_rush``) as the player set them, all off
        before ``line_scenarios_from_round`` (the chain hangs on the scenarios: off, the others are off too)."""
        on = int(rnd) >= int(getattr(self, "line_scenarios_from_round", 0) or 0)
        return {k: on and bool(getattr(self, f"line_{k}", False)) for k in ("scenarios", "answers", "sends", "rush")}

    # ---- refresh ----
    def refresh(self, state: Any, me: int, tick: int, eco_rows: Sequence[Any] | None = None, *,
                loadout: Sequence[str], his_loadout: Sequence[str] | None = None,
                extra_answers: Sequence[Any] = (), bad_spots: Sequence[Any] = (),
                his_sends: Sequence[tuple[int, str]] = ()) -> dict[str, Any]:
        """A new root: enumerate the THREAT rows (published at once, their fork fields kept from the previous root
        for keys that persist) and the ANSWER specs, build the root forker and our self policy, submit the hold job
        (the answers follow when it lands). ``extra_answers``: further AnswerSpec rows forked like the enumerated
        ones (T7: the economy moves, ``economy.moves.EconomyMove.as_answer``, kind "economy"), appended after them
        (a key already enumerated is skipped; not counted against ``max_answers``); ``bad_spots``: (type, x, y)
        placements the game refused this match (``enumerate_answers(bad_spots=)``, T9); ``his_sends``: (first tick,
        bloonset) of his waves seen on our track (module docstring "His stream"; empty: no stream). Returns the
        refresh summary."""
        from bloonsim.economy.eco_table import eco_rows as _eco_rows
        from bloonsim.economy.sells import ECO_TOWERS
        from bloonsim.fork.forker import make_forker, plan_at_offset
        from bloonsim.lab import answers as A
        from bloonsim.search.evaluate import horizon as _horizon

        t0 = time.perf_counter()
        me = int(me)
        tick = int(tick)
        gd = self.gd
        notes: list[str] = []
        if eco_rows is None:
            eco_rows = _eco_rows(state, gd, me=me)
        ours, his = eco_rows[0], eco_rows[1]
        rnd = int(state.round.current or state.sides[me].round.round or 1)
        lives0 = int(state.players[me].lives)
        his_type = None
        if self.belief_fn is not None:
            try:
                b = self.belief_fn()
                his_type = None if b is None else str(b.top())
            except Exception as e:  # noqa: BLE001 - no belief this root
                notes.append(f"belief: {type(e).__name__}: {e}")
        cands, hinfo = threat_candidates(state, me, gd, his, tick=tick, horizons=self.horizons,
                                         max_threats=self.max_threats, our_lives=float(lives0), notes=notes)
        H = int(_horizon(state, me, gd, tick))
        threats: list[_Threat] = []
        for c in cands:
            plan = plan_at_offset(c.plan, tick, c.offset) if c.offset else c.plan
            c.cal_family = getattr(plan, "family", None) if self.calib_family == "evaluate" else c.family
            threats.append(_Threat(key=f"{c.plan.key}|{c.horizon}", plan=plan, cand=c, end_tick=H + int(c.offset)))
        nat_end = max([H] + [t.end_tick for t in threats])
        try:
            specs = A.enumerate_answers(state, me, gd, loadout=tuple(loadout), round=rnd,
                                        max_specs=self.max_answers, notes=notes, bad_spots=tuple(bad_spots or ()),
                                        # B6 / B4: set on the lab by the player from the core (default off / 2.0)
                                        swap_defence_sells=bool(getattr(self, "swap_defence_sells", False)),
                                        swap_min_x=float(getattr(self, "swap_min_x", 2.0)),
                                        horizon_ticks=max(0, int(nat_end) - tick),
                                        # B3: set on the lab by the player from the core (default 0: one spike row)
                                        spike_rows=int(getattr(self, "spike_rows_max", 0)),
                                        spike_jitter_px=float(getattr(self, "spike_jitter_px", 0.0)),
                                        spike_seed=int(getattr(self, "spike_seed", 1)))
        except Exception as e:  # noqa: BLE001 - the hold alone
            notes.append(f"enumerate_answers: {type(e).__name__}: {e}")
            specs = [A.HOLD]
        if not specs or specs[0].key != "hold":
            specs = [A.HOLD] + [s for s in specs if s.key != "hold"]
        if extra_answers:
            have = {s.key for s in specs}
            for s in extra_answers:
                if s.key not in have:
                    have.add(s.key)
                    specs.append(s)
        if his_loadout is None:
            try:
                his_loadout = tuple(state.config.loadouts[1 - me].towers)
            except (AttributeError, IndexError):
                his_loadout = ()
        ex = getattr(self.scheduler, "executor", None)
        forker = make_forker(state, me, gd, sim_s=max(1, nat_end - tick) / 60.0, executor=ex,
                             his_loadout=tuple(his_loadout), me=me)
        try:
            stream, sinfo = his_stream_rows(state, me, gd, his_sends, tick=tick,
                                            window_ticks=self.his_stream_window_ticks)
        except Exception as e:  # noqa: BLE001 - no stream this root (noted)
            notes.append(f"his stream: {type(e).__name__}: {e}")
            stream, sinfo = (), {"window_ticks": self.his_stream_window_ticks, "seen": 0, "sends": 0, "cost": 0.0,
                                 "illegal": 0, "span_ticks": 0, "error": f"{type(e).__name__}"}
        if stream:
            forker.set_his_stream(stream, self.his_stream_retry_ticks)
        policy, pnote = None, "self policy off"
        if self.self_policy:
            policy, pnote = self._our_policy(state, me, tick, rnd, loadout, his_loadout, notes)
        with self._lock:
            self._gen_n += 1
            g = _Gen(gen=self._gen_n, state=state, me=me, tick=tick, rnd=rnd, lives0=lives0, need=lives_need(lives0),
                     threats=threats, hinfo=hinfo, specs={s.key: s for s in specs}, order=[s.key for s in specs],
                     forker=forker, policy=policy, policy_note=pnote, nat_end=int(nat_end), H=H, eco_ours=ours,
                     his_type=his_type, notes=notes, t_start=t0,
                     eco_types=frozenset(t for t in ECO_TOWERS if t in gd.towers), stream=tuple(stream),
                     stream_info=dict(sinfo))
            old = self._g
            self._g = g
            keep = set(g.specs)
            gone = [k for k in self._answers if k not in keep]
            for k in gone:
                self._answers.pop(k, None)
                self._answer_gen.pop(k, None)
            # the previous root's queued answers are dropped (this root's hold submits them again)
            for k in set(gone) | (set(old.pending) | set(old.openings) if old is not None else set()):
                try:
                    self.scheduler.forget(_TABLE_ANSWER, k)
                except Exception:  # noqa: BLE001 - a scheduler without forget
                    pass
            tkeys = {t.key for t in threats}
            rows = [self._threat_row(g, t) for t in threats]

            def mut(d: Any) -> None:
                prev = {r["key"]: r for r in d.base.rows(_TABLE_THREAT)}
                d.retain(_TABLE_THREAT, lambda r: r["key"] in tkeys)
                d.retain(_TABLE_ANSWER, lambda r: r["key"] in keep)
                for r in rows:
                    if r["key"] in prev and (prev[r["key"]].get("confidence") or {}).get("forks", 0):
                        continue  # the previous root's reading stays until this root's hold lands
                    d.put(_TABLE_THREAT, r)
                meta = dict(d.meta.get("defence") or {})
                meta.update(self._meta(g))
                d.meta["defence"] = meta

            self.store.publish(mut, tick=tick)
            g.pending = {"hold"}
            self.scheduler.submit(self._job(g, "hold", PRIO_HOLD))
            self._his_sends_root = tuple(his_sends or ())  # M3: the line forks' own stream of his
            self._submit_openings(g, state, me, loadout, bad_spots, rnd)
        out = {"gen": g.gen, "tick": tick, "round": rnd, "threats": len(threats), "answers": len(specs),
               "H": H, "nat_end": nat_end, "policy": pnote, "his_stream": dict(sinfo), "notes": list(notes),
               "enumerate_s": round(time.perf_counter() - t0, 4), "horizons": hinfo}
        return out

    def _our_policy(self, state: Any, me: int, tick: int, rnd: int, loadout: Sequence[str],
                    his_loadout: Sequence[str], notes: list[str]) -> tuple[Any, str]:
        from bloonsim.search.candidates import SearchContext
        from bloonsim.search.evaluate import our_policy

        sd = state.sides[me]
        pl = state.players[me]
        try:
            ctx = SearchContext(obs=SimpleNamespace(round=rnd, opponent=None, me=None, tick=tick), state=state,
                                gd=self.gd, me=me, tick=tick, round=rnd, map_name=str(sd.map_name),
                                side=str(sd.map_side), loadout=tuple(loadout), his_loadout=tuple(his_loadout),
                                cash=float(pl.cash), free=float(pl.cash), income=float(pl.income), seed=self.seed)
            pol, how = our_policy(ctx)
            notes.extend(ctx.notes)
            if pol is not None and bool(getattr(self, "line_react_target", False)):
                # round 3 item 5 (reaction parity): the reaction also changes targeting (the catalogue's "target"
                # rows), as the live core did where the line forks over-predicted the leak (5 of its 13 acts
                # r13-r15 of the 2026-11-13 smoke were targeting); live pi and the line forks arm this one set
                from bloonsim.opponent.instant import reaction_catalogue

                tg = tuple(r for r in reaction_catalogue(state, self.gd, me, pol.cfg) if r.kind == "target")
                if tg:
                    pol.arm(tuple(pol.armed) + tg, from_tick=int(tick))
                    how = f"{how} + targeting ({len(tg)})"
            dz = getattr(self, "react_danger", None)
            if pol is not None and dz:
                # round 11: the one danger trigger (``opponent.danger``): every fork's copy and the live reaction
                # (``TablesPlayer._live_react`` copies this policy) fire on danger on our field, not on his waves
                pol.danger_mode = True
                pol.danger_rbe = float(dz.get("rbe", 60.0))
                pol.danger_progress = float(dz.get("progress", 0.6))
                pol.danger_check_ticks = int(dz.get("check_ticks", 30))
                how = f"{how} + danger trigger"
            return pol, how
        except Exception as e:  # noqa: BLE001 - no policy: a pure hold (noted)
            notes.append(f"self policy: {type(e).__name__}: {e}")
            return None, f"no policy ({type(e).__name__})"

    def _meta(self, g: _Gen) -> dict[str, Any]:
        return {"tick": g.tick, "round": g.rnd, "H": g.H, "nat_end": g.nat_end, "lives": g.lives0,
                "need": g.need, "p_floor": self.p_floor, "horizons": list(self.horizons),
                "per_horizon": {h: {k: v for k, v in d.items() if k in ("cell", "p_rows", "p_drop", "p_none",
                                                                      "offset", "cash_hi")}
                                for h, d in g.hinfo.items()},
                "threats": len(g.threats), "answers": len(g.specs), "policy": g.policy_note,
                "his_type": g.his_type, "his_policy": HIS_POLICY, "fork_mode": self.fork_mode,
                "his_stream": dict(g.stream_info), "notes": list(g.notes)[:20]}

    # ---- jobs ----
    def _job(self, g: _Gen, key: str, prio: float) -> LabJob:
        bx = _Build()
        return LabJob(table=_TABLE_ANSWER, key=key, deps_signature=None, priority=float(prio),
                      build=lambda: self._build(g, key, bx), on_result=lambda recs: self._on_result(g, key, bx, recs),
                      base_tick=int(g.tick), kind="answer")

    # ---- B1: the opening rows ----
    def _submit_openings(self, g: _Gen, state: Any, me: int, loadout: Sequence[str], bad_spots: Sequence[Any],
                         rnd: int) -> None:
        """B1 (``RuleCoreV2.opening_by_fork``; set on the lab by the player: ``opening_rows_max`` > 0,
        ``opening_fork_ticks``, ``opening_rounds``, ``opening_value_rounds``, ``opening_open_fn`` /
        ``opening_skip_fn`` / ``opening_limit_fn`` from the core): while the opening is not done (rounds <=
        opening_rounds + 1) one row per candidate generated from the root (``decision_core.options
        .opening_candidates``, at most ``opening_rows_max``, the cash limit from the core), each a fork of the natural
        rounds to ``tick + opening_fork_ticks`` with the candidate's purchase and the greedy eco continuation, plus
        "open:stop" (no purchase at all). Queued first (:data:`PRIO_OPENING`). The pre-M1 path (``RuleCoreV2
        .lines_decide`` False); with the lines on, :meth:`_submit_lines` makes the rows instead."""
        if bool(getattr(self, "lines_on", False)):
            self._submit_lines(g, state, me, loadout, bad_spots, rnd)
            return
        n = int(getattr(self, "opening_rows_max", 0))
        rounds = int(getattr(self, "opening_rounds", 2))
        if n <= 0 or int(rnd) > rounds + 1:
            return
        fn = getattr(self, "opening_open_fn", None)
        try:
            if callable(fn) and not fn():
                return
        except Exception:  # noqa: BLE001 - the core cannot say: the rows are made
            pass
        from bloonsim.decision_core.options import continuation_farm_spots
        from bloonsim.decision_core.options import make_opening_policy as make_policy
        from bloonsim.decision_core.options import opening_candidates as generate
        from bloonsim.decision_core.rules import _sell_mod

        sk = getattr(self, "opening_skip_fn", None)
        lf = getattr(self, "opening_limit_fn", None)
        try:
            skip = tuple(sk()) if callable(sk) else ()
        except Exception:  # noqa: BLE001
            skip = ()
        pl = state.players[me]
        try:
            from bloonsim.decision_core.options import cash_after_pending

            cash0 = cash_after_pending(state, me, self.gd)  # review item 4: the cash our pending actions leave
        except Exception:  # noqa: BLE001 - a stand-in state
            cash0 = float(pl.cash)
        try:
            limit = (float(lf(cash0, float(pl.income), self.gd, float(getattr(pl, "income_multiplier", 1.0))))
                     if callable(lf) else cash0)
        except Exception:  # noqa: BLE001
            limit = cash0
        bad = tuple(bad_spots or ())
        try:
            cands = generate(state, me, self.gd, tuple(loadout), limit, max_rows=n, bad_spots=bad, skip_types=skip)
            spots = continuation_farm_spots(state, me, self.gd, tuple(loadout), bad_spots=bad)
        except Exception as e:  # noqa: BLE001 - no opening rows this root (noted)
            g.notes.append(f"opening candidates: {type(e).__name__}: {e}")
            return
        vr = float(getattr(self, "opening_value_rounds", 5))
        sm = _sell_mod(self.gd)
        for c in [None] + list(cands):
            k = "open:stop" if c is None else c.key
            try:
                g.openings[k] = (c, make_policy(c, state, me, self.gd, tuple(loadout), value_rounds=vr, sell_mod=sm,
                                                farm_spots=spots, skip_types=skip))
            except Exception as e:  # noqa: BLE001 - this candidate has no row this root (noted)
                g.notes.append(f"opening {k}: {type(e).__name__}: {e}")
        end = int(g.tick) + max(1, int(getattr(self, "opening_fork_ticks", 2400)))
        for i, k in enumerate(list(g.openings)):
            self.scheduler.submit(self._opening_job(g, k, end, PRIO_OPENING - 0.0001 * i))

    # ---- M1: the line rows (every root, every round) ----
    def _submit_lines(self, g: _Gen, state: Any, me: int, loadout: Sequence[str], bad_spots: Sequence[Any],
                      rnd: int) -> None:
        """M1 (decision design 2026-11-13 §6; ``RuleCoreV2.lines_decide``, set on the lab by the player: ``lines_on``,
        ``line_rows_max``, ``line_horizon_rounds``, ``line_horizon_cap_ticks``, ``line_value_params`` (the
        continuation's income tail: ``value.ValueParams.fw_tail_rounds_by_round``),
        ``spike_jitter_px`` / ``spike_seed``): on every root one row per option generated from the root
        (``decision_core.options.generate`` on the cash after our pending actions, the save limit to the horizon,
        at most ``line_rows_max``) plus the wait line (``options.WAIT_KEY``: the continuation alone). Each is one fork
        of the natural rounds (his stream not replayed: M3) from the root to the start of round ``rnd +
        line_horizon_rounds`` (``LinePolicy.stop_round``; ``tick + line_horizon_cap_ticks`` at the latest): the
        option's steps as the cash covers them, then the greedy eco continuation. Both sides' end states are kept in
        the row (``_line_row``). Queued first (:data:`PRIO_OPENING`), the wait line first."""
        from bloonsim.decision_core import options as O
        from bloonsim.decision_core.rules import _sell_mod
        from bloonsim.search.value import features_at

        bound = bool(getattr(self, "lines_bound_order", False))
        fl = self.line_flags(int(rnd))
        n = None if bound else int(getattr(self, "line_rows_max", 16))
        hr = int(getattr(self, "line_horizon_rounds", 2))
        cap = max(1, int(getattr(self, "line_horizon_cap_ticks", 6000)))
        from bloonsim.decision_core.value import ValueParams, tail_rounds

        vp = getattr(self, "line_value_params", None) or ValueParams()
        vr = tail_rounds(int(rnd), vp)  # the same tail as the value (round 10 decision C: to the match's end)
        stop_round = int(rnd) + hr
        bad = tuple(bad_spots or ())
        gd = self.gd
        try:
            cash = O.cash_after_pending(state, me, gd)
            horizon = self._line_horizon_ticks(state, int(rnd), hr, cap)
            limit = O.save_limit(state, me, gd, cash, horizon, round_ticks=self._line_round_clock(int(rnd)))
            opts = O.generate(state, me, gd, tuple(loadout), cash=cash, limit=limit, max_rows=n, bad_spots=bad,
                              spike_jitter_px=float(getattr(self, "spike_jitter_px", 0.0)),
                              seed=int(getattr(self, "spike_seed", 1)),
                              stored=bool(getattr(self, "line_stored", True)),
                              route_n=int(getattr(self, "line_route_spots", 0)))
            spots = O.continuation_farm_spots(state, me, gd, tuple(loadout), bad_spots=bad)
            if fl["answers"]:
                # M4: the ANSWER enumeration's rows are options too (sale-funded and defence-sale rows included)
                have = {o.key for o in opts}
                mx = getattr(self, "line_answer_rows_max", None)
                opts = list(opts) + [o for o in O.answer_options(
                    [g.specs[k] for k in g.order if k in g.specs], state, me, gd, cash=cash,
                    max_rows=None if mx is None else int(mx),
                    include_economy=fl["sends"]) if o.key not in have]
            if fl["sends"] and bool(getattr(self, "line_eco_sends", True)):
                # item 8: every unlocked eco send (the modal chain among them), dominated ones left out
                es = O.eco_send_options(state, me, gd, cash=cash)
                if es:
                    opts = [o for o in opts if str(getattr(getattr(o, "spec", None), "base", "")) != "eco.chain"] + es
            if fl["rush"]:
                opts = list(opts) + self._rush_options(g, state, me, cash)
            # item 11: one line per action: a one-step option the generator and the enumeration both made (the same
            # first action at the same price) is forked once (the first made is kept)
            seen: set = set()
            uniq = []
            for o in opts:
                sig = ((repr(o.first), round(float(o.cost), 2)) if len(o.steps) <= 1 and o.kind != "rush"
                       else ("key", o.key))
                if sig in seen:
                    g.line_dups += 1
                    continue
                seen.add(sig)
                uniq.append(o)
            opts = uniq
            if bool(getattr(self, "line_recourse", True)):
                # round 10 decision B: no root without recourse: every sale and every reaction of the live reaction's
                # catalogue are options too (only what is already in flight is left out); baggage_claim r12
                # t11394-t11580: 7 roots offered wait alone while 2,005-2,361 dollars sat idle and wait died
                rx = list(getattr(getattr(g, "policy", None), "armed", ()) or ())
                rec = O.recourse_options(state, me, gd, reactions=rx, have=[o.key for o in opts])
                opts = list(opts) + rec
                g.line_recourse = len(rec)
            g.line_root = {"ours": features_at(state, me, gd), "his": features_at(state, 1 - me, gd),
                           "cash": float(cash), "limit": float(limit), "horizon_est": int(horizon),
                           "round_start": self._round_start_tick(state), "stop_round": stop_round,
                           "options": len(opts), "first_payout_tick": self._first_payout_tick(state, me)}
        except Exception as e:  # noqa: BLE001 - no line rows this root (noted)
            g.notes.append(f"line options: {type(e).__name__}: {e}")
            return
        sm = _sell_mod(gd)
        scen_on = fl["scenarios"]
        # 2026-11-14 (``line_react_before_scen``): the reaction inside every line fork from round 1, as live
        # (``RuleCoreV2.live_react_priced``); before, it came with the scenarios only, and rounds 1-2's forks bought
        # farms and no defence (wait leaked 70+ lives by round 4, rows selling the farm for defence beat it)
        react_on = scen_on or (bool(getattr(self, "line_react_before_scen", False))
                               and bool(getattr(self, "line_scenarios", False)))
        react = stream = None
        scash = 0.0
        rearm = None
        if scen_on:
            react, stream, scash = self._line_scenarios(g, state, me)
        elif react_on:
            react = self._line_reaction(g)
        if react is not None and bool(getattr(self, "line_rearm", True)):
            # item 5: the reaction re-armed on each fork's board when it may fire: the root's new-tower buys
            from bloonsim.match.actions import PlaceTower
            from bloonsim.search.evaluate import P1_KINDS

            cands = []
            for rx in getattr(g.policy, "armed", ()) or ():
                if rx.kind == "buy":
                    acts = tuple(a for a in rx.actions if isinstance(a, PlaceTower))
                    if acts:
                        cands.append(SimpleNamespace(actions=acts, cost=float(rx.buy_cost or rx.cost),
                                                     label=str(rx.key)))
            kinds = set(P1_KINDS) | ({"target"} if bool(getattr(self, "line_react_target", False)) else set())
            rearm = {"me": int(me), "candidates": tuple(cands), "kinds": tuple(sorted(kinds))}
        # M9 (design §11): his side's policy in every line fork of this root (``line_his_policy``)
        hisp = None
        hmode = str(getattr(self, "line_his_policy", "static") or "static")
        if hmode != "static":
            try:
                from bloonsim.decision_core.his_policy import make_his_policy

                try:
                    hlo = tuple(state.config.loadouts[1 - me].towers)
                except (AttributeError, IndexError):
                    hlo = ()
                bel = None
                if self.belief_fn is not None:
                    try:
                        bel = self.belief_fn()
                    except Exception:  # noqa: BLE001 - no belief: no typed part
                        bel = None
                pi = getattr(self, "pi_react_rbe", None)
                hisp = make_his_policy(state, me, gd, mode=hmode, his_loadout=hlo, belief=bel,
                                       gate_rbe=None if pi is None else float(pi), value_rounds=vr, sell_mod=sm,
                                       tick=int(g.tick), notes=g.notes,
                                       mirror_cash_rounds=getattr(self, "line_his_mirror_cash_rounds", None),
                                       typed_gate_rbe=getattr(self, "line_his_typed_rbe", None),
                                       typed_eco_catalogue=bool(getattr(self, "line_his_typed_eco_catalogue", False)),
                                       mirror_eco_filter=bool(getattr(self, "line_his_mirror_eco_filter", False)),
                                       danger=getattr(self, "react_danger", None))
                if hisp is not None:
                    hisp.quiet_ticks = int(getattr(self, "line_his_quiet_ticks", 0) or 0)  # round 7 item 6
                g.his_policy_parts = None if hisp is None else {
                    "typed": hisp.typed is not None, "mirror": hisp.mirror is not None, "eco": hisp.cont is not None,
                    "types": getattr(hisp, "types_info", None),
                    "buys": list(getattr(hisp, "his_buys", ()) or ()),
                    # round 10 decision A: the typed part's RBE gate and our eco sends' sets it leaves out
                    "typed_gate": getattr(hisp, "typed_gate_rbe", None),
                    "mirror_eco_filter": bool(getattr(hisp, "mirror_eco_filter", False)),
                    "danger": bool(getattr(hisp, "danger_mode", False)),
                    "eco_sets": None if getattr(hisp, "typed_eco_names", None) is None
                    else len(hisp.typed_eco_names)}
                # round 9 item 1: the typed mix: the same his side with the belief's second type as its typed part
                t2min = float(getattr(self, "line_his_type2_min", 2.0))
                if hisp is not None and bel is not None and t2min <= 1.0:
                    from bloonsim.decision_core.his_policy import second_type_policy

                    sec = second_type_policy(hisp, state, me, gd, bel, his_loadout=hlo, tick=int(g.tick),
                                             w_min=t2min, notes=g.notes)
                    if sec is not None:
                        g.t2_policy, _w1, g.t2_w = sec[0], float(sec[1]), float(sec[2])
                        g.t2_type = str((hisp.types_info or {}).get("second"))
                        g.his_policy_parts["type2"] = {"type": g.t2_type, "w": round(g.t2_w, 4)}
            except Exception as e:  # noqa: BLE001 - his board static this root (noted)
                g.notes.append(f"his policy: {type(e).__name__}: {e}")
                hisp = None
        wpol = None
        for o in [None] + list(opts):
            k = O.WAIT_KEY if o is None else o.key
            try:
                if o is not None and o.source in ("answers", "economy", "offence") and wpol is not None:
                    # M4: the root's board and continuation as wait's (built once: hundreds of answer rows)
                    from bloonsim.decision_core.line_policy import LinePolicy

                    pol = LinePolicy(steps=tuple(o.steps), board=wpol.board, known=wpol.known, cont=wpol.cont,
                                     stop_round=stop_round)
                else:
                    pol = O.make_line_policy(o, state, me, gd, tuple(loadout), value_rounds=vr, sell_mod=sm,
                                             farm_spots=spots, stop_round=stop_round)
                if o is None:
                    wpol = pol
                pol.his_policy = hisp  # M9: shared; every fork runs its own copy (``LinePolicy.fork_copy``)
                pol.collect_ticks = int(getattr(self, "line_collect_ticks", 0) or 0)  # round 6 item 2
                pol.cont_hold_rush = bool(getattr(self, "line_cont_hold_rush", False))  # round 8 item 1
                if react_on:  # M3: the reaction inside every fork of the line (from round 1: line_react_before_scen)
                    pol.react = react
                    pol.rearm = rearm
                if scen_on:  # M3: his stream inside every fork of the line
                    pol.his_stream = stream
                    pol.his_stream_retry = int(self.his_stream_retry_ticks)
                    pol.his_stream_cash = float(scash)
                g.openings[k] = (o, pol)
            except Exception as e:  # noqa: BLE001 - this option has no row this root (noted)
                g.notes.append(f"line {k}: {type(e).__name__}: {e}")
        end = int(g.tick) + cap
        g.line_end = end
        if not bound:  # M1's order: every (capped) option at once, the wait line first
            for i, k in enumerate(list(g.openings)):
                self.scheduler.submit(self._line_job(g, k, end, PRIO_OPENING - 0.0001 * i))
            return
        # round 3 item 1: the rows of earlier roots whose dependencies still hold (``_carry_holds``: the round, both
        # boards, lives, income, powers, pending actions, no new send either way, our cash on its projection; the
        # option's own funding and price) are re-based onto this root, not forked again; the others are read again,
        # in the order of their expected value (``_line_estimates``: the stale rows' values first)
        self._line_prev = g
        g.line_ctx = self._carry_ctx(state, me, int(rnd), float(cash), cap)
        if bool(getattr(self, "line_carry_on", True)):
            ok: dict[int, str | None] = {}
            for k, (o, _pol) in g.openings.items():
                e = self._line_cache.get(k)
                if e is None:
                    continue
                c = e["ctx"]
                if id(c) not in ok:
                    ok[id(c)] = self._carry_holds(c, g.line_ctx, int(g.tick))
                why = (ok[id(c)] or (None if e["osig"] == self._option_sig(o) else "option")
                       or self._fork_diverged(e["row"], k == O.WAIT_KEY, int(g.tick)))
                if why is None:
                    g.line_carry_rows[k] = e
                else:
                    g.line_stale.add(k)
                    g.line_stale_why[why] = g.line_stale_why.get(why, 0) + 1
            # an entry of an older round can no longer hold: it orders only (its value against wait's of its root)
            for k in [k for k, e in self._line_cache.items() if int(e["ctx"]["rnd"]) < int(rnd) - 1]:
                self._line_cache.pop(k, None)
        g.line_submitted.update(g.line_carry_rows)
        g.line_carried = len(g.line_carry_rows)
        if O.WAIT_KEY in g.line_carry_rows:
            self._land_carried(g, [O.WAIT_KEY])  # wait's row is in: the bound, the carried options, the queue
            return
        g.line_submitted.add(O.WAIT_KEY)
        sc = g.line_scen_all if scen_on else None
        self.scheduler.submit(self._line_job(g, O.WAIT_KEY, end, PRIO_OPENING, sc))
        self._t2_submit(g, O.WAIT_KEY, PRIO_OPENING - 0.00005)  # round 9 item 1: wait's second-type read beside it

    def _line_round_clock(self, rnd: int) -> float | None:
        """The round length the line forks measured last (ticks), None before any did."""
        rt = getattr(self, "_line_round_ticks", None)
        return None if rt is None else float(rt)

    def _first_payout_tick(self, state: Any, me: int) -> int | None:
        """The tick of our next income payout (the engine's schedule from the player's ``income_timer``)."""
        try:
            from bloonsim.analysis.eco import payout_ticks as schedule

            t0 = int(state.tick)
            pays = schedule(float(state.players[int(me)].income_timer), t0, t0 + 2000,
                            period=float(self.gd.rules.give_cash_timer))
            return int(pays[0]) if pays else None
        except Exception:  # noqa: BLE001 - a stand-in state
            return None

    def _line_bound(self, g: _Gen, wait: Mapping[str, Any], wait_v: Mapping[str, Any]) -> None:
        """M2: the bound of every option of ``g`` (``value.upper_bound`` on wait's row: its margin, its lives, the
        closed-form wealth change of the option), then the options not yet submitted queued by it, highest first."""
        from bloonsim.decision_core import value as VAL

        vp = getattr(self, "line_value_params", None) or VAL.ValueParams()
        rt = float(wait.get("round_ticks") or 0.0) or None
        span = max(0, int(wait.get("end_tick") or g.tick) - int(g.tick))
        rounds_left = span / rt if rt else 0.0
        root_lives = int(g.lives0)
        wl = int(wait.get("lives") or root_lives)
        scen = g.line_scen if self.line_flags(int(g.rnd))["scenarios"] else {}
        per = wait_v.get("per") or {}
        timing = str(getattr(self, "threat_timing", "equal"))
        # M3: where wait dies in a scenario the bound is the natural one plus his price of the rush (his cash gone
        # into it: an upper end, not a read); item 2: plus what wait's own line gave up (``value.wait_back``) and an
        # eco send's take of his lives (``his_back``)
        dead_extra = dict(scen.get("cost") or {})
        his_lives = int((wait.get("his") or {}).get("lives") or 0)
        for k, (o, _pol) in g.openings.items():
            if o is None:
                continue
            # an eco send's bloons on his field: his lives they can take (all of his wealth when they can kill him),
            # read per scenario at wait's end state of it (round 4 item 8: ``take``)
            hb, take = 0.0, int(getattr(o, "his_lives_max", 0) or 0)
            if o.kind == "rush":  # item 4: the most the send's branches take from his side
                hb, take = VAL.send_bound(o.send, wait, wait_v, int(g.rnd), vp), 0
            ub, dfw = VAL.option_bound(eco=bool(o.eco), cost=float(o.cost), rate_added=float(o.rate_added),
                                       power=o.kind == "power", adds_defence=not o.eco and o.kind != "rush",
                                       wait=wait, wait_v=wait_v,
                                       gd=self.gd, rnd=int(g.rnd), p=vp, scen=scen, timing=timing,
                                       rounds_left=rounds_left, root_lives=root_lives, dead_extra=dead_extra,
                                       his_back=hb, pay_added=float(getattr(o, "pay_added", 0.0) or 0.0),
                                       base_tick=int(g.tick),
                                       eco_back=bool(getattr(self, "line_bound_eco_back", True)),
                                       saves=(not bool(getattr(self, "line_bound_saves", False))) or option_saves(o),
                                       unlock=bool(o.eco and type(o.first).__name__ == "PlaceTower"),
                                       funding=str(o.funding), take=take,
                                       eco_power=getattr(o, "eco_power", None))
            g.line_dfw[k] = float(dfw)
            g.line_ub[k] = float(ub)
        # round 3 item 2: the reading order is the expected value (``_line_estimates``: the option's last read value
        # against wait's of that root, else its family's, else wait's row plus its closed-form dFW); the bound
        # (``line_ub``) only prunes and holds the root (``best_unread_ub``)
        g.line_ord = self._line_estimates(g, float(wait_v["V"]), float(wait_v.get("dead_w") or 0.0)
                                          + (1.0 if wait_v.get("dead") and not wait_v.get("per") else 0.0))
        rest = sorted((k for k in g.openings if k not in g.line_submitted),
                      key=lambda k: (-round(g.line_ord.get(k, -math.inf), 6),
                                     -float(getattr(g.openings[k][0], "cost", 0.0) or 0.0), k))
        if scen.get("keys") and per:
            # M3 stage 1 (design §3.3): the natural rounds and the scenario where wait loses most (w_s x (V of
            # wait's natural row - V of wait's row s)); none when wait loses nothing in any rush
            wn = float((per.get(VAL.NAT) or {}).get("V", wait_v["V"]))
            loss = {s: float((per.get(s) or {}).get("w", 0.0)) * (wn - float((per.get(s) or {}).get("V", wn)))
                    for s in scen["keys"]}
            best = max(loss.items(), key=lambda kv: (kv[1], kv[0]), default=(None, 0.0))
            g.line_sstar = best[0] if best[1] > 1e-9 else None
        st1 = (VAL.NAT,) if g.line_sstar is None else (VAL.NAT, g.line_sstar)
        base = PRIO_OPENING - 0.0001 * (len(g.line_submitted) + 1)
        for i, k in enumerate(rest):
            g.line_submitted.add(k)
            self.scheduler.submit(self._line_job(g, k, int(g.line_end), base - 0.00001 * i,
                                                 st1 if scen.get("keys") else None))

    # ---- round 3 item 1: reads carried across roots ----
    def _carry_ctx(self, state: Any, me: int, rnd: int, cash: float, cap: int) -> dict[str, Any]:
        """What a line row read on this root depends on: the round, both boards (``answers.board_signature``), both
        sides' lives, income and powers, our pending actions' cash, the sends either way (``his_sends``), our cash
        and its projection by our income (``analysis.eco.project``: no purchase, the payouts only)."""
        from bloonsim.decision_core.his_sends import his_sends
        from bloonsim.lab.answers import board_signature

        me = int(me)
        him = 1 - me
        pm, ph = state.players[me], state.players[him]
        root = getattr(self._g, "line_root", None) or {}

        def powers(r: Any) -> Any:
            return None if r is None else getattr(r, "powers_left", None)

        def sends(side: int) -> Any:
            try:
                s = his_sends(state, side, self.gd)
                return s if s.ok else None
            except Exception:  # noqa: BLE001 - a stand-in state: no carry
                return None

        proj = None
        try:
            from bloonsim.analysis.eco import eco_state, project

            proj = project(eco_state(state, me, self.gd), int(state.tick) + int(cap) + 1)
        except Exception:  # noqa: BLE001 - no projection: no carry
            proj = None
        return {"rnd": int(rnd), "rnd_raw": int(state.round.current or 0), "board": board_signature(state, me), "his_board": board_signature(state, him),
                "lives": int(pm.lives), "his_lives": int(ph.lives), "income": round(float(pm.income), 2),
                "his_income": round(float(ph.income), 2), "mult": round(float(pm.income_multiplier), 4),
                "powers": powers(root.get("ours")), "his_powers": powers(root.get("his")),
                "pending": round(float(cash) - float(pm.cash), 2), "his_sends": sends(me), "our_sends": sends(him),
                "proj": proj, "cash": float(pm.cash), "tick": int(state.tick)}

    def _carry_holds(self, then: Mapping[str, Any], now: Mapping[str, Any], tick: int) -> str | None:
        """None when a row read on the root of ``then`` still holds on the root of ``now``: the same round, boards,
        lives, income, powers and pending actions, no new send either way, and our cash within ``line_carry_cash_tol``
        of what the projection from ``then`` says at ``tick`` (a farm's collected cash is the only other inflow); else
        the first part that changed."""
        if then is now:
            return None
        # his board, lives, income and powers are not part of the key: an option of ours leaves his side as wait's
        # (a carried row reads his side off this root's wait row, ``_land_carried``); a send's key has its branches
        for f in ("rnd", "rnd_raw", "board", "lives", "income", "mult", "powers", "pending"):
            if then.get(f) != now.get(f):
                return f
        if then.get("his_sends") is None or now.get("his_sends") is None:
            return "his_sends_unknown"
        if not _sends_hold(then["his_sends"], now["his_sends"]):
            return "his_sends"
        if not _sends_hold(then["our_sends"], now["our_sends"]):
            return "our_sends"
        proj = then.get("proj")
        if proj is None or int(tick) >= int(proj.end_tick):
            return "proj"
        tol = float(getattr(self, "line_carry_cash_tol", 500.0))
        return None if abs(float(now["cash"]) - float(proj.cash_at(int(tick)))) <= tol else "cash"

    @staticmethod
    def _fork_diverged(row: Mapping[str, Any], wait: bool, tick: int) -> str | None:
        """None while every fork of ``row`` (natural and each scenario) is still the match's own future at ``tick``:
        its policy took no action up to ``tick`` (wait: none at all; an option: none after its read root's tick, its
        own first steps there excepted) and it lost no life up to ``tick``; else why not. A row without the action
        ticks (an older row) does not hold."""
        t0 = int(row.get("read_tick", row.get("base_tick", 0)) or 0)
        if int(tick) <= t0:
            return None  # a re-base at the read tick itself: nothing has happened since (the same root's forks again)
        t2 = row.get("t2") or {}  # round 9 item 1: its second-type read holds on the same terms
        for sub in ([row, row.get("stage3"), t2 or None] + list((row.get("scen") or {}).values())
                    + list((t2.get("scen") or {}).values())):
            if not sub or sub.get("refused"):
                continue
            if sub.get("inherited"):
                continue  # wait's row with the price moved: wait's own acts are checked on wait
            ticks = sub.get("act_ticks")
            if ticks is None:
                return "no_act_ticks"
            if any((t <= int(tick)) if wait else (t0 < t <= int(tick)) for t in ticks):
                return "fork_acted"
            lt = sub.get("leak_tick")
            if lt is not None and int(lt) <= int(tick):
                return "fork_leaked"
        return None

    @staticmethod
    def _option_sig(o: Any) -> tuple:
        """The option's own part of a carried row's key: its funding, price and steps (wait: none)."""
        if o is None:
            return ("wait",)
        sig = (str(o.funding), round(float(o.cost), 2), round(float(o.first_cost), 2), len(o.steps), repr(o.first))
        if o.kind == "rush" or getattr(o, "his_lives_max", 0):
            # a send's take of his side reads his board: its branches (and the lives it can take) are its key too
            sig = sig + (repr(getattr(o, "send", None)), int(getattr(o, "his_lives_max", 0) or 0))
        return sig

    def _rebase(self, g: _Gen, key: str, row: Mapping[str, Any]) -> dict[str, Any]:
        """A carried row on root ``g`` (time shift only): this root's tick, root reads and scenarios (a scenario this
        root does not have is dropped; one it has that the row lacks counts at wait's row, ``line_scen_value``); its
        value is read again against this root's wait row on landing. The read root is kept (``read_tick``)."""
        from dataclasses import asdict

        r = dict(row)
        for f in ("V", "D", "UB", "dfw", "scen_read", "scen_est", "e_lives_lost", "dead_w", "V1", "t2_how"):
            r.pop(f, None)
        from bloonsim.decision_core.options import WAIT_KEY

        if key == WAIT_KEY:  # round 9 item 1: this root's second type and its weight (``_line_landed``)
            r.update(t2_type=g.t2_type if g.t2_policy is not None else None,
                     t2_w=round(float(g.t2_w), 6) if g.t2_policy is not None else 0.0)
        s3 = r.get("stage3")
        if s3 is not None:
            g.line_stage3[key] = 0.0 if s3.get("refused") else 1.0  # its stage-3 read holds too
        r["read_tick"] = int(row.get("read_tick", row.get("base_tick", g.tick)))
        r["base_tick"] = int(g.tick)
        r["carried"] = True
        root = getattr(g, "line_root", None) or {}
        r.update(root_ours=asdict(root["ours"]) if root.get("ours") is not None else row.get("root_ours"),
                 root_his=asdict(root["his"]) if root.get("his") is not None else row.get("root_his"),
                 save_limit=root.get("limit"), cash_root=root.get("cash"), options=root.get("options"),
                 first_payout_tick=root.get("first_payout_tick"), lives_root=int(g.lives0), cap_tick=int(g.line_end))
        if g.line_scen.get("keys"):
            keys = set(g.line_scen["keys"])
            r["scen"] = {s: v for s, v in (row.get("scen") or {}).items() if s in keys}
            r["scen_def"] = dict(g.line_scen)
        if g.line_stream_info:
            r["his_stream"] = {k: g.line_stream_info.get(k) for k in ("sends", "cost", "span_ticks")}
        return r

    def _land_carried(self, g: _Gen, keys: Sequence[str]) -> None:
        """Land the carried rows of ``keys`` on root ``g`` (no fork): re-based, published to the ANSWER table, valued
        (``_line_landed``: wait's first, which bounds and queues the rest, then the carried options)."""
        from bloonsim.decision_core.options import WAIT_KEY

        rows = []
        for k in keys:
            e = g.line_carry_rows.get(k)
            if e is None or k not in g.openings:
                continue
            r = self._rebase(g, k, e["row"])
            if k != WAIT_KEY:
                self._rush_his(g, r)  # his side as this root's wait row (his board may have changed since)
                wr = g.line_rows.get(WAIT_KEY)
                if wr and not wr.get("refused"):
                    r["his_at_ref"] = True  # his side already at wait's end tick: not moved by his income again
            g.line_rows[k] = r
            g.line_row_ctx[k] = e["ctx"]
            rows.append((k, r))
        if not rows:
            return

        def mut(d: Any) -> None:
            for k, r in rows:
                d.put(_TABLE_ANSWER, dict(r, key=k, deps_signature=None))

        try:
            self.store.publish(mut, tick=int(g.tick))
        except Exception as e:  # noqa: BLE001 - the rows are read again (noted)
            g.notes.append(f"line carry publish: {type(e).__name__}: {e}")
        for k, r in rows:
            self._line_landed(g, k, r)  # wait's landing lands the carried options in turn (``_line_landed``)

    def _line_estimates(self, g: _Gen, wait_v: float, dead_w: float = 0.0) -> dict[str, float]:
        """Round 3 item 2: the reading order's estimate of each option's value: wait's value on this root plus the
        option's last read advantage over wait (an earlier root's row, held or not), else its family's mean advantage
        (``option_family``), else its closed-form dFW. Where wait dies (``dead_w`` > 0) an option that adds defence
        and has no read of its own on such a root is estimated at least ``line_est_save_share`` of the way from wait's
        value to its bound (the lives it may save: without it the eco sends were read first while the hold died, and
        the deadline acted on them, round-3 smoke r16: 116 lives lost)."""
        share = float(getattr(self, "line_est_save_share", 0.5))
        out0 = self._line_estimates_base(g, wait_v)
        if dead_w <= 0.0 or share <= 0.0:
            return out0
        for k, v in list(out0.items()):
            o = g.openings[k][0]
            ub = g.line_ub.get(k)
            if ub is None or not option_saves(o):
                continue
            e = self._line_cache.get(k)
            if e is not None and e.get("adv") is not None and float(e.get("dead_w_wait") or 0.0) > 0.0:
                continue  # read on a root where wait died too: its own advantage stands
            out0[k] = max(float(v), float(wait_v) + share * (float(ub) - float(wait_v)))
        return out0

    def _line_estimates_base(self, g: _Gen, wait_v: float) -> dict[str, float]:
        fam: dict[tuple, list[float]] = {}
        for e in self._line_cache.values():
            if e.get("adv") is not None and e.get("fam") is not None:
                fam.setdefault(e["fam"], []).append(float(e["adv"]))
        out: dict[str, float] = {}
        for k, (o, _pol) in g.openings.items():
            if o is None:
                continue
            e = self._line_cache.get(k)
            if e is not None and e.get("adv") is not None:
                out[k] = float(wait_v) + float(e["adv"])
                continue
            f = option_family(o, g.state, g.me)
            if f in fam:
                out[k] = float(wait_v) + sum(fam[f]) / len(fam[f])
            else:
                out[k] = float(wait_v) + float(g.line_dfw.get(k, 0.0))
        return out

    def _line_cache_put(self, g: _Gen, key: str, row: Mapping[str, Any]) -> None:
        """A row landed on root ``g``: kept for the roots after it (its dependencies: the root it was read on)."""
        from bloonsim.decision_core.options import WAIT_KEY

        ctx = g.line_row_ctx.get(key, g.line_ctx)
        if ctx is None or row.get("V") is None:
            return
        o = g.openings[key][0] if key in g.openings else None
        wv = g.line_v.get(WAIT_KEY)
        adv = None if key == WAIT_KEY or wv is None else float(row["V"]) - float(wv)
        wrow = g.line_rows.get(WAIT_KEY) or {}
        self._line_cache[key] = {"row": row, "ctx": ctx, "osig": self._option_sig(o), "adv": adv,
                                 "fam": None if o is None else option_family(o, g.state, g.me),
                                 "dead_w_wait": float(wrow.get("dead_w") or (1.0 if wrow.get("dead") else 0.0))}

    def _line_prune(self, g: _Gen) -> None:
        """M2 (design §1.2 item 4): an option still queued whose bound is below the best value read on this root is
        not forked (forgotten; it stays in the list as pruned, ``lines`` meta)."""
        if not g.line_v:
            return
        best = max(g.line_v.values())
        for k in list(g.line_submitted):
            if k in g.line_v or k in g.line_pruned or k not in g.line_ub:
                continue
            if g.line_ub[k] < best - 1e-6:
                g.line_pruned.add(k)
                try:
                    self.scheduler.forget(_TABLE_ANSWER, k)
                except Exception:  # noqa: BLE001 - a scheduler without forget: it is forked anyway
                    pass

    def _line_stage2(self, g: _Gen) -> None:
        """M3 stage 2 (design §3.3): the best three options read on this root (by their value with the unread
        scenarios at wait's row plus their dFW) get their remaining scenarios, wait's largest weight x loss first, at
        a priority below every stage-1 row; each option once a root."""
        from bloonsim.decision_core.options import WAIT_KEY
        from bloonsim.decision_core.value import NAT

        wait = g.line_rows.get(WAIT_KEY) or {}
        top = sorted((k for k in g.line_v if k != WAIT_KEY), key=lambda k: (-g.line_v[k], k))[:3]
        wper = {}
        try:
            from bloonsim.decision_core import value as VAL

            vp = getattr(self, "line_value_params", None) or VAL.ValueParams()
            wv = VAL.line_scen_value(wait, self.gd, int(g.rnd), vp,
                                     timing=str(getattr(self, "threat_timing", "equal"))) if wait else None
            wper = (wv or {}).get("per") or {}
        except Exception:  # noqa: BLE001 - the order falls back to the scenario list's
            wper = {}
        wn = float((wper.get(NAT) or {}).get("V", 0.0))
        for j, k in enumerate(k for k in top if k not in g.line_stage2):
            row = g.line_rows.get(k) or {}
            have = set((row.get("scen") or {}).keys())
            rest = [s for s in g.line_scen.get("keys") or () if s not in have]
            g.line_stage2.add(k)
            if not rest:
                continue
            rest.sort(key=lambda s: (-float((wper.get(s) or {}).get("w", 0.0))
                                     * (wn - float((wper.get(s) or {}).get("V", wn))), s))
            self.scheduler.submit(self._line_job(g, k, int(g.line_end), PRIO_OPENING - 0.0035 - 0.00001 * j, rest))

    def _stage3_candidates(self, g: _Gen) -> list[str] | None:
        """The rows the core may choose over wait, in the core's order: the allowed rows other than wait with an
        advantage over wait above 0 in the shared line table (``value.line_table``, read with the core's value
        parameters, ``line_value_params``, ``threat_timing``, ``line_same_depth``), keys of this root's options. None
        when the table cannot be read (wait's row not readable, an error: noted)."""
        from bloonsim.decision_core import value as VAL
        from bloonsim.decision_core.options import WAIT_KEY

        wait = g.line_rows.get(WAIT_KEY)
        if not wait or wait.get("refused"):
            return None
        rows = [r if r.get("key") == k else dict(r, key=k) for k, r in g.line_rows.items() if r is not wait]
        wait_r = wait if wait.get("key") == WAIT_KEY else dict(wait, key=WAIT_KEY)
        rows.append(wait_r)
        vp = getattr(self, "line_value_params", None) or VAL.ValueParams()
        try:
            tab = VAL.line_table(rows, wait_r, self.gd, int(g.rnd), vp,
                                 timing=str(getattr(self, "threat_timing", "equal")),
                                 same_depth=bool(getattr(self, "line_same_depth", True)))
        except Exception as e:  # noqa: BLE001 - no stage-3 choice on this call (noted)
            g.notes.append(f"line stage3 table: {type(e).__name__}: {e}")
            return None
        if tab is None:
            return None
        return [str(e["key"]) for e in tab["entries"]
                if not e["is_wait"] and e["allowed"] and float(e["adv"]) > 0.0 and str(e["key"]) in g.openings]

    def _line_stage3(self, g: _Gen) -> None:
        """Item 11 (design §3.3 item 4): once every option of the root is read or pruned, wait and the rows the core
        may choose over it are forked once more in the base scenario to the start of round ``stop_round + 1``; the
        row carries it as ``stage3`` and the core compares it with wait there (``value.stage3_value``). The rows are
        picked by the shared line table (:meth:`_stage3_candidates`, the core's order): the first call of a root
        submits wait and the first two candidates; every later call (a row landing, a stage-3 read landing) submits
        the first candidate when it has no stage-3 read or job, until ``line_stage3_max`` rows other than wait were
        given one on this root. A carried row's stage-3 read holds with it (round 3 item 1)."""
        from bloonsim.decision_core.options import WAIT_KEY

        g.line_stage3_ready = False
        if not bool(getattr(self, "line_stage3_on", True)) or WAIT_KEY not in g.line_v:
            return
        if any(k not in g.line_v and k not in g.line_pruned and k not in g.line_refused for k in g.openings):
            return
        g.line_stage3_ready = True
        if g.line_stage3.get(WAIT_KEY, 1.0) == 0.0:
            g.line_stage3_first = None
            return  # wait's stage-3 read was refused: the core compares at stage 1/2, nothing more to read
        cands = self._stage3_candidates(g)
        g.line_stage3_first = cands[0] if cands else None
        if not cands:
            return
        budget = int(getattr(self, "line_stage3_max", 6))
        if not g.line_stage3_started:
            g.line_stage3_started = True
            need = [k for k in [WAIT_KEY] + cands[:2] if k not in g.line_stage3]
        else:
            need = [k for k in cands[:1] if k not in g.line_stage3]
        cap = int(getattr(self, "line_horizon_cap_ticks", 6000))
        end3 = int(g.tick) + int(cap * 1.5)
        for k in need:
            if k != WAIT_KEY:
                if g.line_stage3_rows_n >= budget:
                    continue
                g.line_stage3_rows_n += 1
            g.line_stage3[k] = None
            self.scheduler.submit(self._stage3_job(g, k, end3, PRIO_OPENING - 0.004 - 0.00001 * g.line_stage3_n))
            g.line_stage3_n += 1

    def _publish_line_meta(self, g: _Gen, meta: Mapping[str, Any],
                           row: tuple[str, Mapping[str, Any]] | None = None) -> None:
        """The root's ``lines`` meta (and a row of it, ``(key, row)``) published in one store write."""

        def mut(d: Any) -> None:
            if row is not None:
                d.put(_TABLE_ANSWER, dict(row[1], key=row[0], deps_signature=None))
            d.meta["lines"] = meta

        try:
            self.store.publish(mut, tick=int(g.tick))
        except Exception as e:  # noqa: BLE001 - the row stays without its read in the table (noted)
            g.notes.append(f"line meta publish: {type(e).__name__}: {e}")

    def _stage3_state(self, g: _Gen) -> str:
        """For the core (``lines`` meta ``stage3_state``): "pending" while a stage-3 job of this root is out, or before
        every option is read or pruned (the lab submits then), or while the first candidate is about to get one;
        "budget" when the first candidate has no stage-3 read and the budget is spent; "done" otherwise (stage 3 off,
        wait's read refused, no candidate, the first candidate read)."""
        from bloonsim.decision_core.options import WAIT_KEY

        if not bool(getattr(self, "line_stage3_on", True)):
            return "done"
        if any(v is None for v in g.line_stage3.values()):
            return "pending"
        if WAIT_KEY not in g.line_v or not g.line_stage3_ready:
            return "pending"
        if g.line_stage3.get(WAIT_KEY, 1.0) == 0.0:
            return "done"
        k = g.line_stage3_first
        if k is None or k in g.line_stage3:
            return "done"
        return "budget" if g.line_stage3_rows_n >= int(getattr(self, "line_stage3_max", 6)) else "pending"

    def _stage3_job(self, g: _Gen, key: str, end: int, prio: float) -> LabJob:
        from bloonsim.decision_core.options import WAIT_KEY

        _o, pol = g.openings[key]
        ours = tuple((int(g.tick) + int(off), a) for off, a in (getattr(_o, "rush_acts", ()) or ()))
        p3 = pol.fork_copy()
        if getattr(p3, "stop_round", None) is not None:
            p3.stop_round = int(p3.stop_round) + 1

        def build() -> Any:
            fk = g.forker
            return (fk, [fk.plan_job(ours, None, (), int(end), f"line3|g{g.gen}|{key}", 0, me=g.me, policy=p3)])

        def on_result(recs: Any) -> Any:
            rec = recs[0] if isinstance(recs, (list, tuple)) and recs else recs
            with self._lock:
                if g is not self._g or key not in g.line_rows:
                    return None
                row = dict(g.line_rows[key])
                fx = self._line_read(g, p3, rec, end)
                if (row.get("send") or row.get("his_at_ref")) and not fx.get("refused"):
                    w3 = (g.line_rows.get(WAIT_KEY) or {}).get("stage3") or {}
                    if w3 and not w3.get("refused"):
                        fx["his"], fx["his_dead"] = w3.get("his"), w3.get("his_dead")
                row["stage3"] = fx
                g.line_rows[key] = row
                g.line_stage3[key] = 0.0 if fx.get("refused") else 1.0
                self._line_cache_put(g, key, row)  # round 3 item 1: the stage-3 read is carried with the row
                # the next stage-3 read on demand (the first candidate of the table with this read in it)
                self._line_stage3(g)
                meta = self._line_meta(g)
            # the row and the root's meta in one publish: the core never sees the meta's state without the read
            self._publish_line_meta(g, meta, (key, row))
            return None  # the row is published with its read above

        def on_error(msg: str) -> None:
            # the job gave no read (failed or dropped): recorded as a refused read, so the root never waits on it
            with self._lock:
                if g is not self._g or key not in g.line_rows or g.line_stage3.get(key, 1.0) is not None:
                    return
                row = dict(g.line_rows[key])
                row["stage3"] = {"refused": True, "error": f"stage3 job: {str(msg)[:160]}"}
                g.line_rows[key] = row
                g.line_stage3[key] = 0.0
                g.notes.append(f"line stage3 {key}: {str(msg)[:80]}")
                self._line_stage3(g)
                meta = self._line_meta(g)
            self._publish_line_meta(g, meta, (key, row))

        # keyed apart from the row (``s3|key``): the scheduler replaces a queued job of the same key, and a stage-2 job
        # of the row submitted later must not replace this one (nor this one it)
        return LabJob(table=_TABLE_ANSWER, key=f"s3|{key}", deps_signature=None, priority=float(prio), build=build,
                      on_result=on_result, base_tick=int(g.tick), kind="line", on_error=on_error)

    # ---- round 9 item 1: the typed mix ----
    def _t2_job(self, g: _Gen, key: str, end: int, prio: float, scen: Sequence[str] | None = None) -> LabJob:
        """The second-type read of line ``key``: its forks (``scen``, default the natural rounds) with his side's typed
        part played by the belief's second type (``g.t2_policy``); the fork fields go to ``row["t2"]`` (``_t2_land``).
        Keyed apart from the row (``t2|key``): the scheduler replaces a queued job of the same key."""
        from bloonsim.decision_core.value import NAT

        _o, pol = g.openings[key]
        sc = tuple(scen) if scen else (NAT,)
        ours = tuple((int(g.tick) + int(off), a) for off, a in (getattr(_o, "rush_acts", ()) or ()))
        p2 = pol.fork_copy()
        p2.his_policy = g.t2_policy  # every fork runs its own copy (``LinePolicy.fork_copy``)

        def build() -> Any:
            fk = g.forker
            jobs = []
            for s in sc:
                plan = None if s == NAT else g.line_threats[s].plan
                lab = f"line2|g{g.gen}|{key}" if s == NAT else f"line2|g{g.gen}|{key}|{s}"
                jobs.append(fk.plan_job(ours, plan, (), int(end), lab, 0, me=g.me, policy=p2))
            return (fk, jobs)

        def on_result(recs: Any) -> Any:
            got = list(recs) if isinstance(recs, (list, tuple)) else [recs]
            got += [None] * (len(sc) - len(got))
            fx = self._line_read(g, p2, got[sc.index(NAT)] if NAT in sc else got[0], end)
            if not fx.get("refused"):
                fx["scen"] = {s: self._line_read(g, p2, r, end) for s, r in zip(sc, got) if s != NAT}
            fx["type"] = g.t2_type
            self._t2_land(g, key, fx)
            return None  # the row itself is published again with its read (``_t2_land``)

        return LabJob(table=_TABLE_ANSWER, key=f"t2|{key}", deps_signature=None, priority=float(prio), build=build,
                      on_result=on_result, base_tick=int(g.tick), kind="line")

    def _t2_submit(self, g: _Gen, key: str, prio: float) -> None:
        from bloonsim.decision_core.options import WAIT_KEY
        from bloonsim.decision_core.value import NAT

        if g.t2_policy is None or key in g.t2_sub or key not in g.openings:
            return
        g.t2_sub.add(key)
        if key == WAIT_KEY:
            sc = g.line_scen_all if g.line_scen.get("keys") else None
        else:
            sc = ((NAT,) if g.line_sstar is None else (NAT, g.line_sstar)) if g.line_scen.get("keys") else None
        self.scheduler.submit(self._t2_job(g, key, int(g.line_end), prio, sc))

    def _t2_valid(self, g: _Gen, row: Mapping[str, Any] | None) -> bool:
        t2 = (row or {}).get("t2") or {}
        return bool(t2) and t2.get("type") == g.t2_type

    def _t2_land(self, g: _Gen, key: str, fx: dict[str, Any]) -> None:
        """A second-type read is back: kept on the root; when the row is in, it joins the row (published again) and
        the row is valued again (``_line_landed``: wait's mixes every landed row)."""
        with self._lock:
            if g is not self._g:
                return
            g.t2_reads[key] = fx
            row = g.line_rows.get(key)
            if row is None or row.get("refused"):
                return  # it joins the row when the row lands (``_line_row``)
            row = dict(row, t2=fx)
            g.line_rows[key] = row

        def mut(d: Any) -> None:
            d.put(_TABLE_ANSWER, dict(row, key=key, deps_signature=None))

        try:
            self.store.publish(mut, tick=int(g.tick))
        except Exception as e:  # noqa: BLE001 - the row stays unmixed in the table (noted)
            g.notes.append(f"t2 publish {key}: {type(e).__name__}: {e}")
        if bool(getattr(self, "lines_bound_order", False)):
            self._line_landed(g, key, row)

    def _t2_value_of(self, g: _Gen, key: str, scen: bool) -> Any:
        """The value of a view of row ``key`` against a wait view, as ``_line_landed`` reads the row."""
        from bloonsim.decision_core import value as VAL

        vp = getattr(self, "line_value_params", None) or VAL.ValueParams()
        timing = str(getattr(self, "threat_timing", "equal"))

        def value_of(r: Mapping[str, Any], w: Mapping[str, Any] | None) -> Any:
            if scen or r.get("send"):
                return VAL.line_scen_value(r, self.gd, int(g.rnd), vp, wait=w, dfw=g.line_dfw.get(key, 0.0),
                                           timing=timing)
            return VAL.line_row_value(r, self.gd, int(g.rnd), vp,
                                      ref_end_tick=None if not w or w.get("refused") else w.get("end_tick"))

        return value_of

    def _t2_remix(self, g: _Gen, scen: bool) -> None:
        """Wait's mix changed (its second read landed): every other landed row valued again under it (from its value
        under the top type, kept in ``line_v1``)."""
        from bloonsim.decision_core import value as VAL
        from bloonsim.decision_core.options import WAIT_KEY

        for k in list(g.line_v):
            if k == WAIT_KEY or k not in g.line_v1:
                continue
            row = g.line_rows.get(k)
            if not row:
                continue
            v1, d1 = g.line_v1[k]
            V, D, how = VAL.typed_mix_row(row, {"V": v1, "D": d1}, g.t2_mix, self._t2_value_of(g, k, scen))
            g.line_v[k] = float(V)
            g.t2_how[k] = how
            row.update(V=round(float(V), 4), D=round(float(D), 4), V1=round(float(v1), 4), t2_how=how)

    def _t2_wanted(self, g: _Gen) -> None:
        """The rows that get a second-type read on this root: wait's, every send's (``line_sends``' eco sends that take
        his lives: their his side is their own fork's) and the best ``line_his_types_top_rows`` by value; a row that
        reads his side off wait's (``value.his_ref``) is not forked again (its view is wait's, ``typed_mix_row``)."""
        from bloonsim.decision_core import value as VAL
        from bloonsim.decision_core.options import WAIT_KEY

        if g.t2_policy is None:
            return
        wrow = g.line_rows.get(WAIT_KEY)
        if wrow and not wrow.get("refused") and not self._t2_valid(g, wrow):
            self._t2_submit(g, WAIT_KEY, PRIO_OPENING - 0.00005)
        n = int(getattr(self, "line_his_types_top_rows", 0) or 0)
        top = set(sorted((k for k in g.line_v if k != WAIT_KEY), key=lambda k: (-g.line_v[k], k))[:max(0, n)])
        j = 0
        for k in list(g.line_v):
            if k == WAIT_KEY or k in g.t2_sub:
                continue
            row = g.line_rows.get(k) or {}
            o = g.openings.get(k, (None, None))[0]
            send = o is not None and (o.kind == "rush" or int(getattr(o, "his_lives_max", 0) or 0) > 0)
            if (k in top or send) and not VAL.his_ref(row) and not self._t2_valid(g, row):
                self._t2_submit(g, k, PRIO_OPENING - 0.003 - 0.00001 * j)
                j += 1

    def _line_meta(self, g: _Gen) -> dict[str, Any]:
        """The root's search control for the log and the core: options, submitted, read, pruned, carried, the best
        value read and the best bound unread (pruned options are not unread); M3: the scenarios, the stage-1 rush
        scenario, the options given their stage 2, his stream."""
        unread = [k for k in g.openings if k not in g.line_v and k not in g.line_pruned]
        bu = max((g.line_ub[k] for k in unread if k in g.line_ub), default=None)
        out = {"gen": g.gen, "base_tick": int(g.tick), "options": len(g.openings) - 1, "read": len(g.line_v),
               "submitted": len(g.line_submitted), "pruned": len(g.line_pruned), "carried": int(g.line_carried),
               "unread": len(unread), "best_unread_ub": None if bu is None else round(bu, 2),
               "best_v": None if not g.line_v else round(max(g.line_v.values()), 2),
               "dups": int(g.line_dups), "inherited": int(g.line_inherited),
               # round 3 item 1: rows carried from earlier roots, read again (an earlier row no longer held), read
               # for the first time (no earlier row)
               "reread": sum(1 for k in g.line_v if k in g.line_stale),
               "new": sum(1 for k in g.line_v if k not in g.line_stale and k not in g.line_carry_rows),
               "stale_why": dict(g.line_stale_why),
               # M9 / round 7 items 1, 3: his side's policy parts in this root's line forks
               "his_side": getattr(g, "his_policy_parts", None),
               "recourse": int(getattr(g, "line_recourse", 0))}
        if g.t2_policy is not None:
            # round 9 item 1: the typed mix: the second type, its weight, the reads submitted / back, wait's shift,
            # how each landed row was mixed
            hw: dict[str, int] = {}
            for h in g.t2_how.values():
                hw[str(h)] = hw.get(str(h), 0) + 1
            out["typed_mix"] = {"type": g.t2_type, "w2": round(float(g.t2_w), 4), "submitted": len(g.t2_sub),
                                "back": len(g.t2_reads), "how": hw,
                                "shift": None if g.t2_mix is None else round(float(g.t2_mix["shift"]), 2),
                                "wait_v1": None if g.t2_mix is None else round(float(g.t2_mix["v1"]), 2),
                                "wait_v2": None if g.t2_mix is None else round(float(g.t2_mix["v2"]), 2)}
        if g.line_stage3:
            out["stage3"] = {k: (None if v is None else round(float(v), 2)) for k, v in g.line_stage3.items()}
        # the stage-3 reads on demand (``_line_stage3``): the state the core reads, the jobs submitted on this root
        out["stage3_state"] = self._stage3_state(g)
        out["stage3_n"] = int(g.line_stage3_n)
        if g.line_scen.get("keys"):
            out.update(scenarios=len(g.line_scen["keys"]), stage1=g.line_sstar, stage2=sorted(g.line_stage2),
                       timing=g.line_scen.get("timing"))
        if g.line_stream_info:
            # item 9: what the window saw (all of his sends known at the root, those in the window, those locked now,
            # the ticks since his newest send)
            out["his_stream"] = {k: g.line_stream_info.get(k) for k in ("sends", "cost", "seen", "illegal", "known",
                                                                        "unknown_tick", "last_age")}
        return out

    @staticmethod
    def _round_start_tick(state: Any) -> int | None:
        """The tick the current round started (``round.round_started_at``, seconds), None when unknown."""
        from bloonsim.constants import DT

        try:
            v = getattr(state.round, "round_started_at", None)
            return None if v is None else int(round(float(v) / float(DT)))
        except Exception:  # noqa: BLE001 - a stand-in state
            return None

    def _line_horizon_ticks(self, state: Any, rnd: int, hr: int, cap: int) -> int:
        """The ticks from the root to the line horizon (the start of round ``rnd + hr``) as the last line forks
        measured it (their round clock, :attr:`_line_round_ticks`); before any fork measured one, the game data's
        round lengths (``economy.ledger.round_ticks`` of rounds ``rnd`` .. ``rnd + hr - 1``); at most the cap."""
        rt = getattr(self, "_line_round_ticks", None)
        start = self._round_start_tick(state)
        if start is None:
            start = int(state.tick)
        if rt is not None:
            total = int(hr) * float(rt)
        else:
            try:
                from bloonsim.economy import ledger as L

                total = sum(float(L.round_ticks(self.gd, max(1, int(r)))) for r in range(int(rnd), int(rnd) + int(hr)))
            except Exception:  # noqa: BLE001 - no round data: the cap
                return int(cap)
        return int(max(0, min(int(cap), int(start) + total - int(state.tick))))

    def _line_scenarios(self, g: _Gen, state: Any, me: int) -> tuple[Any, Any, float]:
        """M3 (design §1.3, §1.4; ``RuleCoreV2.lines_scenarios``, set on the lab by the player:
        ``line_scenarios``, ``threat_timing``, ``line_stream_window_ticks``, ``pi_react_rbe``,
        ``line_pro_templates``): the root's scenarios for the line forks (``g.line_scen``): the natural rounds with
        his stream going on (``"nat"``) and his rushes of this root's THREAT rows (``threat_candidates``, the send
        model's masses per horizon) with a mass above 0; the fixed template rushes (``PRO_RUSH_ROUNDS``) are not a
        scenario of their own unless ``line_pro_templates`` (their mass joins the rows left out at their horizon,
        given to the worst kept row there). Returns (the reaction every line fork runs: a fork copy of the lab's
        self policy armed at the root with the trigger ``pi_react_rbe``, or None; his stream for the line forks or
        None; his price of it)."""
        from bloonsim.decision_core.value import NAT

        templates = bool(getattr(self, "line_pro_templates", False))
        keys: list[str] = []
        p: dict[str, float] = {}
        h: dict[str, str] = {}
        drop = {hz: float((g.hinfo.get(hz) or {}).get("p_drop", 0.0)) for hz in self.horizons}
        for t in g.threats:
            c = t.cand
            if str(c.source) == "template" and not templates:
                drop[str(c.horizon)] = drop.get(str(c.horizon), 0.0) + float(c.p)
                continue
            if float(c.p) <= 0.0:
                continue
            keys.append(t.key)
            p[t.key] = float(c.p)
            h[t.key] = str(c.horizon)
            g.line_threats[t.key] = t
        g.line_scen = {"keys": keys, "p": p, "h": h, "p_drop": {k: round(v, 6) for k, v in drop.items()},
                       "horizons": list(self.horizons), "timing": str(getattr(self, "threat_timing", "equal")),
                       "cost": {k: float(getattr(g.line_threats[k].plan, "cost", 0.0) or 0.0) for k in keys}}
        g.line_scen_all = (NAT,) + tuple(keys)
        react = self._line_reaction(g)
        stream, scash = None, 0.0
        win = int(getattr(self, "line_stream_window_ticks", 0) or 0)
        if win > 0:
            try:
                rows, info = his_stream_rows(state, me, self.gd, getattr(self, "_his_sends_root", ()), tick=int(g.tick),
                                             window_ticks=win)
                stream, scash = tuple(rows), float(info.get("cost") or 0.0)
                g.line_stream_info = dict(info)
            except Exception as e:  # noqa: BLE001 - no stream in the line forks this root (noted)
                g.notes.append(f"line stream: {type(e).__name__}: {e}")
                stream = ()
        return react, stream, scash

    def _line_reaction(self, g: _Gen) -> Any:
        """The reaction every line fork of this root runs (M3; from round 1 with ``line_react_before_scen``): a fork
        copy of the lab's self policy armed at the root with the trigger ``pi_react_rbe``; None without a self policy
        (or when its copy fails, noted)."""
        if g.policy is None:
            return None
        pi = getattr(self, "pi_react_rbe", None)
        try:
            return (g.policy.fork_copy() if pi is None else
                    g.policy.fork_copy(reactions=tuple(g.policy.armed), from_tick=int(g.tick), gate_rbe=float(pi)))
        except Exception as e:  # noqa: BLE001 - no reaction in the line forks this root (noted)
            g.notes.append(f"line reaction: {type(e).__name__}: {e}")
            return None

    def _rush_options(self, g: _Gen, state: Any, me: int, cash: float) -> list[Any]:
        """Follow-up items 3-4 ([A-SEP]; ``RuleCoreV2.sends_as_lines``, set on the lab by the player:
        ``line_rush``): the offence lab's RUSH rows (``lab.offence.rows_for_core``, at least one branch back, at most
        ``line_rush_staleness_ticks`` older than this root) as options of this root: our side forked like any line
        with the send's actions stamped at their offsets from the root (its sales, its sends, its boost:
        ``rules.rush_actions``), under the same scenarios as wait; his side = wait's of each scenario, cut by the
        offence lab's branches (``value.send_branches``). A rush funded by a defence sale, one the cash and its sales
        cannot pay, or one without a branch is not an option."""
        from types import SimpleNamespace

        from bloonsim.decision_core import value as VAL
        from bloonsim.decision_core.options import Option
        from bloonsim.decision_core.rules import rush_actions
        from bloonsim.economy.sells import ECO_TOWERS, sell_values
        from bloonsim.lab.offence import rows_for_core
        from bloonsim.lab.store import thaw

        towers = state.sides[int(me)].towers
        eco_ids = {int(t) for t, tw in towers.items() if str(getattr(tw, "type_name", "")) in ECO_TOWERS}
        banks = [SimpleNamespace(tower_id=int(t)) for t, tw in towers.items()
                 if str(getattr(tw, "type_name", "")) == "MonkeyBank"]
        try:
            proceeds = {int(t): float(v) for t, v in sell_values(state, self.gd, int(me))}
        except Exception:  # noqa: BLE001 - a stand-in state: no sale proceeds
            proceeds = {}
        rows = rows_for_core(self.store, min_confidence_forks=1,
                             max_staleness_ticks=int(getattr(self, "line_rush_staleness_ticks", 600)),
                             now_tick=int(g.tick))
        out = []
        for r0 in rows:
            rr = thaw(r0)
            sells = [int(t) for t in rr.get("sells") or ()]
            if any(t not in eco_ids for t in sells):
                continue  # the offence lab funds a rush by eco sales only; a defence sale is not a send
            cost = float(rr.get("cost") or 0.0)
            if cost > float(cash) + sum(proceeds.get(t, 0.0) for t in sells) + 1e-6:
                continue
            send = VAL.send_branches(rr, self.gd)
            if send is None:
                continue
            try:
                acts = tuple(rush_actions(rr, state, int(me), self.gd, SimpleNamespace(banks=banks)))
            except Exception as e:  # noqa: BLE001 - a row whose plan cannot be rebuilt (noted)
                g.notes.append(f"line rush {rr.get('key')}: {type(e).__name__}: {e}")
                continue
            if not acts:
                continue
            pay = -float(((rr.get("spec") or {}).get("eco_cost")) or 0.0)
            out.append(Option(key=f"line:rush:{rr['key']}", kind="rush", funding="sell" if sells else "now",
                              label=f"send {rr['key']}", steps=(), first=acts[0][1], cost=cost, first_cost=cost,
                              source="offence", pay_added=max(0.0, pay), rush=rr, rush_acts=acts, send=send))
        return out

    def _line_job(self, g: _Gen, key: str, end: int, prio: float, scen: Sequence[str] | None = None) -> LabJob:
        """One job of a line row: one fork per scenario of ``scen`` (default the natural rounds alone), each the
        line's policy to its horizon; the scenario's rush (his THREAT plan) played on our field."""
        from bloonsim.decision_core.value import NAT

        _o, pol = g.openings[key]
        sc = tuple(scen) if scen else (NAT,)
        # item 4: a send's actions at their offsets from the root, in every fork of its line
        ours = tuple((int(g.tick) + int(off), a) for off, a in (getattr(_o, "rush_acts", ()) or ()))
        # item 11 (design §3.3 item 3): a scenario inherited from wait's row is not forked
        inh = self._line_inherit(g, _o, sc) if bool(getattr(self, "line_inherit", True)) else {}
        fsc = tuple(s for s in sc if s not in inh)

        def build() -> Any:
            fk = g.forker
            jobs = []
            for s in fsc:
                plan = None if s == NAT else g.line_threats[s].plan
                lab = f"line|g{g.gen}|{key}" if s == NAT else f"line|g{g.gen}|{key}|{s}"
                jobs.append(fk.plan_job(ours, plan, (), int(end), lab, 0, me=g.me, policy=pol))
            return (fk, jobs)

        def on_result(recs: Any) -> Any:
            got = list(recs) if isinstance(recs, (list, tuple)) else [recs]
            it = iter(got)
            full = [inh[s] if s in inh else next(it, None) for s in sc]
            return self._line_row(g, key, end, full, sc)

        return LabJob(table=_TABLE_ANSWER, key=key, deps_signature=None, priority=float(prio), build=build,
                      on_result=on_result, base_tick=int(g.tick), kind="line")

    def _line_inherit(self, g: _Gen, o: Any, sc: Sequence[str]) -> dict[str, "_Inherited"]:
        """Item 11 (design §3.3 item 3): the scenarios of ``sc`` in which option ``o``'s row is wait's row with the
        price moved from cash to board, not forked: ``o`` adds defence only (no eco tower, no sale, no send; paid now)
        and in wait's row of the scenario we lose no life and ``pi`` (the reaction and the continuation) buys
        nothing. A power use moves a use instead of cash. Counted (``inherited`` in the lines meta)."""
        from bloonsim.decision_core.options import WAIT_KEY
        from bloonsim.decision_core.value import NAT

        wait = g.line_rows.get(WAIT_KEY)
        if o is None or not wait or wait.get("refused") or o.eco or o.kind == "rush" or o.funding != "now":
            return {}
        if getattr(o, "eco_power", None):  # an economy power earns income wait's row does not hold: always forked
            return {}
        sp = getattr(o, "spec", None)
        if sp is not None and (getattr(sp, "sells", ()) or str(getattr(sp, "kind", "")) == "economy"):
            return {}
        out: dict[str, _Inherited] = {}
        for s in sc:
            w = wait if s == NAT else (wait.get("scen") or {}).get(s)
            if not w or w.get("refused") or int(w.get("lives_lost") or 0) > 0 or w.get("bought") \
                    or w.get("ours") is None:
                continue
            ours = dict(w["ours"])
            if o.kind == "power":
                ours["powers_left"] = max(0, int(ours.get("powers_left") or 0) - 1)
            cost = float(o.cost)
            ours["cash"] = float(ours.get("cash") or 0.0) - cost
            ours["def_value"] = float(ours.get("def_value") or 0.0) + cost
            f = {k: w.get(k) for k in ("end_tick", "end_round", "reached", "round_ticks", "lives", "lives_lost",
                                       "dead", "his_dead", "death_tick", "leak_tick")}
            f.update(refused=False, ours=ours, his=w.get("his"), bought=[], inherited=True)
            out[s] = _Inherited(f)
        if out:
            g.line_inherited += len(out)
        return out

    def _line_read(self, g: _Gen, pol: Any, rec: Any, end: int) -> dict[str, Any]:
        """The fork fields of one line fork's record (``_line_row``); ``{"refused": True, "error"}`` for a fork with
        no read."""
        from dataclasses import asdict

        if isinstance(rec, _Inherited):  # item 11: wait's row with the price moved (no fork)
            return dict(rec.fields)
        root = getattr(g, "line_root", None) or {}
        ours = None if rec is None or getattr(rec, "verdict", "") == "error" else getattr(rec, "ours", None)
        his = None if ours is None else getattr(rec, "his", None)
        if ours is None or his is None:
            return {"refused": True,
                    "error": str(getattr(rec, "error", "") or getattr(rec, "note", "") or "no read")[:200]}
        et = int(getattr(rec, "end_tick", end))
        er = int(getattr(rec, "round", g.rnd) or g.rnd)
        start = root.get("round_start")
        played = max(1, er - int(g.rnd))
        rt = None if start is None or et <= int(start) else (et - int(start)) / float(played)
        reached = pol is not None and getattr(pol, "stop_round", None) is not None and er >= int(pol.stop_round)
        return {"refused": False, "ours": asdict(ours), "his": asdict(his), "end_tick": et, "end_round": er,
                "reached": bool(reached), "round_ticks": rt, "lives": int(ours.lives),
                "lives_lost": max(0, int(g.lives0) - int(ours.lives)), "dead": bool(ours.dead),
                "his_dead": bool(his.dead), "death_tick": ours.death_tick,
                "leak_tick": getattr(rec, "leak_tick", None),
                "bought": [str(x) for x in list(getattr(rec, "choices", ()) or ())[:8]],
                # round 3 item 1: the ticks the fork's policy acted (its steps, continuation, reaction): a row is
                # carried to a later root only while none of them (after the option's own first steps) came before it
                "act_ticks": sorted(int(t) for t in (getattr(rec, "choice_ticks", ()) or ()))[:32],
                # M8 (design §10): the line as the fork played it: its policy's accepted actions (tick, action, our
                # cash at the decision); the core follows them when it chooses this line (``follow_line``)
                "follow": _follow_rows(getattr(rec, "acted", ()) or ()),
                # round 5 items 4-5: our cash / lives / income along the fork, one point per 60 ticks
                "track": _track_rows(getattr(rec, "track", ()) or ()),
                "last_leak_tick": getattr(rec, "last_leak_tick", None),
                # 2026-11-14: the actions the fork's reaction issued (None: the fork ran no line policy's reaction)
                "react_acts": getattr(rec, "react_acts", None)}

    def _line_row(self, g: _Gen, key: str, end: int, recs: Any,
                  scen: Sequence[str] = ("nat",)) -> dict[str, Any] | None:
        """The line row of ``key`` (kind "line", :data:`LINE_SCHEMA`): the option (kind, funding, label, cost, its
        first action), the fork's end (tick, round, whether it reached the horizon round), the round clock it measured
        (``round_ticks``: ticks from the root round's start to its end / rounds played), both sides' end states
        (``ours`` / ``his``, ``search.value.SideRead`` fields), both at the root (``root_ours`` / ``root_his``), the
        lives the fork lost and its purchases: of the natural rounds. M3: ``scen`` = the scenario of each record
        (``"nat"`` or a THREAT key); the rush scenarios' fork fields go to ``row["scen"][key]``, merged into the row
        of an earlier stage of the same root (``stage`` 2), with the root's scenarios (``scen_def``) and his stream
        (``his_stream``). None when a newer root is in."""
        from dataclasses import asdict

        from bloonsim.decision_core.options import WAIT_KEY as O_WAIT
        from bloonsim.decision_core.value import NAT
        from bloonsim.lab.answers import action_to_dict

        with self._lock:
            if g is not self._g:
                return None
        recs = list(recs) if isinstance(recs, (list, tuple)) else [recs]
        sc = list(scen) or [NAT]
        o, pol = g.openings[key]
        prev = g.line_rows.get(key)
        if prev is not None and NAT not in sc:
            # a later stage of this root: its scenarios join the row
            row = dict(prev)
            subs = dict(row.get("scen") or {})
            for s, rec in zip(sc, recs):
                subs[s] = self._line_read(g, pol, rec, end)
            row.update(scen=subs, stage=2,
                       confidence={"forks": int((prev.get("confidence") or {}).get("forks", 0) or 0)
                                   + sum(1 for s in sc if not subs[s].get("refused"))})
            if (o is not None and o.kind == "rush") or row.get("his_at_ref"):
                self._rush_his(g, row)  # a carried row's scenarios read his side off wait's too (round 3 item 1)
            g.line_rows[key] = row
            if bool(getattr(self, "lines_bound_order", False)):
                self._line_landed(g, key, row)
            return row
        rec = recs[sc.index(NAT)] if NAT in sc and len(recs) > sc.index(NAT) else (recs[0] if recs else None)
        root = getattr(g, "line_root", None) or {}
        row: dict[str, Any] = {
            "schema": LINE_SCHEMA, "key": key, "base_tick": int(g.tick), "kind": "line", "round": int(g.rnd),
            "option": "wait" if o is None else o.kind, "funding": "" if o is None else o.funding,
            "label": "wait" if o is None else o.label, "cost": 0.0 if o is None else float(o.cost),
            "first_cost": 0.0 if o is None else float(o.first_cost),
            "first_action": None if o is None else action_to_dict(o.first),
            "steps": 0 if o is None else len(o.steps), "stop_round": getattr(pol, "stop_round", None),
            "cap_tick": int(end), "refused": False, "confidence": {"forks": 1},
            "root_ours": asdict(root["ours"]) if root.get("ours") is not None else None,
            "root_his": asdict(root["his"]) if root.get("his") is not None else None,
            "save_limit": root.get("limit"), "cash_root": root.get("cash"), "options": root.get("options"),
            "eco": False if o is None else bool(o.eco), "rate_added": 0.0 if o is None else float(o.rate_added),
            "pay_added": 0.0 if o is None else float(getattr(o, "pay_added", 0.0) or 0.0),
            "his_lives_max": 0 if o is None else int(getattr(o, "his_lives_max", 0) or 0),
            "lives_root": int(g.lives0)}
        sp = None if o is None else getattr(o, "spec", None)
        if sp is not None:  # M4: the answer the core enacts whole
            row.update(spec=sp.to_dict(), answer_kind=str(sp.kind), sells=[[int(t), float(v)] for t, v in sp.sells],
                       net_cash=float(sp.net_cash))
        fx = self._line_read(g, pol, rec, end)
        if fx.get("refused"):
            row.update(refused=True, error=fx.get("error"), confidence={"forks": 0})
            if o is None and bool(getattr(self, "lines_bound_order", False)):
                # no wait row on this root: no bound either; the options go in their generated order, natural
                # rounds only (the M1 order), so the root still gets rows
                with self._lock:
                    if g is self._g:
                        rest = [k for k in g.openings if k not in g.line_submitted]
                        base = PRIO_OPENING - 0.0001 * (len(g.line_submitted) + 1)
                        for i, k in enumerate(rest):
                            g.line_submitted.add(k)
                            self.scheduler.submit(self._line_job(g, k, int(g.line_end), base - 0.00001 * i))
                        if not g.line_carry_landed:  # round 3 item 1: the carried rows land with no wait row
                            g.line_carry_landed = True
                            todo = [k for k in g.line_carry_rows if k != O_WAIT]
                            if todo:
                                self._land_carried(g, todo)
                g.notes.append(f"line wait refused: {str(fx.get('error'))[:80]}")
            elif o is not None:
                # an option whose fork was refused is read (it never gets a value): the stage-3 precondition counts it
                meta = None
                with self._lock:
                    if g is self._g:
                        g.line_refused.add(key)
                        self._line_stage3(g)
                        meta = self._line_meta(g)
                if meta is not None:
                    self._publish_line_meta(g, meta)
            return row
        if fx["round_ticks"] is not None and fx["reached"]:
            self._line_round_ticks = float(fx["round_ticks"])  # the next roots' save limit reads the measured clock
        row.update(fx)
        row.update(first_payout_tick=root.get("first_payout_tick"), scenario="nat", weight=1.0, stage=1,
                   source="generated" if o is None else o.source)
        if g.line_scen.get("keys"):
            subs = {s: self._line_read(g, pol, r, end) for s, r in zip(sc, recs) if s != NAT}
            row.update(scen=subs, scen_def=dict(g.line_scen),
                       confidence={"forks": 1 + sum(1 for v in subs.values() if not v.get("refused"))})
        if g.line_stream_info:
            row["his_stream"] = {k: g.line_stream_info.get(k) for k in ("sends", "cost", "span_ticks")}
        if o is not None and o.kind == "rush":
            # item 4: the send's branches on his side and the offence row the core enacts
            row.update(send=o.send, rush_row=o.rush)
            self._rush_his(g, row)
        elif o is not None and not int(getattr(o, "his_lives_max", 0) or 0):
            # round 3: an option of ours that sends nothing leaves his side as wait's (the bound's reading): his side
            # read off wait's row of each scenario, at wait's end tick (his static board leaks the natural rounds; a
            # fork that ended later read him 22 lives lower at r5, 3 rows above their bound)
            w0 = g.line_rows.get(O_WAIT)
            if w0 and not w0.get("refused"):
                self._rush_his(g, row)
                row["his_at_ref"] = True
        if key in g.t2_reads:  # round 9 item 1: its second-type read came back first
            row["t2"] = g.t2_reads[key]
        g.line_rows[key] = row
        if bool(getattr(self, "lines_bound_order", False)):
            self._line_landed(g, key, row)
        return row

    @staticmethod
    def _rush_his(g: _Gen, row: dict[str, Any]) -> None:
        """Item 4 ([A-SEP]): a send's line row reads his side off wait's row of the same scenario (the fork's his side
        has our bloons on his static board; the offence lab's branches price his reaction to them,
        ``value.send_branches``)."""
        from bloonsim.decision_core.options import WAIT_KEY

        wait = g.line_rows.get(WAIT_KEY)
        if not wait or wait.get("refused"):
            return
        row["his"], row["his_dead"] = wait.get("his"), wait.get("his_dead")
        wsc = wait.get("scen") or {}
        for s, sub in (row.get("scen") or {}).items():
            ws = wsc.get(s)
            if sub and not sub.get("refused") and ws and not ws.get("refused"):
                sub["his"], sub["his_dead"] = ws.get("his"), ws.get("his_dead")
            elif sub and not sub.get("refused"):
                # round 4 item 8: wait has no read of this scenario (its value there is its natural row's, an
                # estimate): his side is wait's natural one, as that estimate reads him. The fork's own his side
                # read him dead at t20163 in all 9 rush scenarios of a farm tier at r18 while wait's natural row
                # kept him at 150 lives (2 rows 20,000 above their bound)
                sub["his"], sub["his_dead"], sub["his_ref"] = wait.get("his"), wait.get("his_dead"), "nat"

    def _line_landed(self, g: _Gen, key: str, row: dict[str, Any]) -> None:
        """M2: a line row of ``g`` landed: its value (``value.line_row_value``, the core's reading), the bound of the
        other options when it is the wait line's (and their queue), the pruning, the root's search meta."""
        from bloonsim.decision_core import value as VAL
        from bloonsim.decision_core.options import WAIT_KEY

        vp = getattr(self, "line_value_params", None) or VAL.ValueParams()
        scen = bool(g.line_scen.get("keys"))
        if scen or row.get("send"):
            wait = None if key == WAIT_KEY else g.line_rows.get(WAIT_KEY)
            rv = VAL.line_scen_value(row, self.gd, int(g.rnd), vp, wait=wait, dfw=g.line_dfw.get(key, 0.0),
                                     timing=str(getattr(self, "threat_timing", "equal")))
        else:
            w0 = None if key == WAIT_KEY else g.line_rows.get(WAIT_KEY)
            rv = VAL.line_row_value(row, self.gd, int(g.rnd), vp,
                                    ref_end_tick=None if not w0 or w0.get("refused") else w0.get("end_tick"))
        if rv is None:
            return
        # round 9 item 1: the typed mix (``value.typed_mix_row``; wait's row carries the root's second type and weight)
        if key == WAIT_KEY:
            row.update(t2_type=g.t2_type if g.t2_policy is not None else None,
                       t2_w=round(float(g.t2_w), 6) if g.t2_policy is not None else 0.0)
            g.t2_mix = VAL.typed_mix_root(row, self._t2_value_of(g, key, scen))
        V, D, how = VAL.typed_mix_row(row, rv, g.t2_mix, self._t2_value_of(g, key, scen), is_wait=key == WAIT_KEY)
        row.update(V=round(float(V), 4), D=round(float(D), 4))
        if how is not None:
            row.update(V1=round(float(rv["V"]), 4), t2_how=how)
        if scen:
            row.update(dfw=round(float(g.line_dfw.get(key, 0.0)), 4), scen_read=int(rv["read"]), scen_est=int(rv["est"]),
                       e_lives_lost=round(float(rv["e_lives_lost"]), 3), dead_w=round(float(rv["dead_w"]), 6))
        with self._lock:
            if g is not self._g:
                return
            g.line_v[key] = float(V)
            g.line_v1[key] = (float(rv["V"]), float(rv["D"]))
            g.t2_how[key] = how
            if key == WAIT_KEY:
                self._t2_remix(g, scen)
            self._line_cache_put(g, key, row)
            if key == WAIT_KEY:
                self._line_bound(g, row, dict(rv, V=float(V), D=float(D)))
            elif scen:
                self._line_stage2(g)
            self._t2_wanted(g)
            if key in g.line_ub:
                row["UB"] = round(g.line_ub[key], 4)
            self._line_prune(g)
            self._line_stage3(g)
            meta = self._line_meta(g)

        def mut(d: Any) -> None:
            d.meta["lines"] = meta

        try:
            self.store.publish(mut, tick=int(g.tick))
        except Exception:  # noqa: BLE001 - the meta is for the log; the rows land anyway
            pass
        if key == WAIT_KEY and not g.line_carry_landed:
            # round 3 item 1: wait's row is in: the carried options land against it (``_line_bound`` queued the rest)
            g.line_carry_landed = True
            todo = [k for k in g.line_carry_rows if k != WAIT_KEY]
            if todo:
                self._land_carried(g, todo)

    def _opening_job(self, g: _Gen, key: str, end: int, prio: float) -> LabJob:
        _c, pol = g.openings[key]

        def build() -> Any:
            fk = g.forker
            return (fk, [fk.plan_job((), None, (), int(end), f"open|g{g.gen}|{key}", 0, me=g.me, policy=pol)])

        return LabJob(table=_TABLE_ANSWER, key=key, deps_signature=None, priority=float(prio), build=build,
                      on_result=lambda recs: self._opening_row(g, key, end, recs), base_tick=int(g.tick),
                      kind="opening")

    def _opening_row(self, g: _Gen, key: str, end: int, recs: Any) -> dict[str, Any] | None:
        """The opening row of ``key``: its fork's end state (our side), the lives the fork lost, the purchases it made
        (``choices``). None when a newer root is in (its own rows follow)."""
        with self._lock:
            if g is not self._g:
                return None
        rec = recs[0] if isinstance(recs, (list, tuple)) and recs else recs
        c, pol = g.openings[key]
        row: dict[str, Any] = {
            "schema": OPENING_SCHEMA, "key": key, "base_tick": int(g.tick), "kind": "opening",
            "cls": "stop" if c is None else c.cls, "step": "" if c is None else c.label,
            "cost": 0.0 if c is None else float(c.cost), "horizon_ticks": int(end) - int(g.tick),
            "farm_spots": [[round(p[0], 1), round(p[1], 1)] for p in ((getattr(pol, "cont", None) or {}).get("spots")
                                                                        or ())],
            "refused": False, "confidence": {"forks": 1}}
        o = None if rec is None or getattr(rec, "verdict", "") == "error" else getattr(rec, "ours", None)
        if o is None:
            row.update(refused=True, error=str(getattr(rec, "error", "") or getattr(rec, "note", "") or "no read")[:200],
                       confidence={"forks": 0})
            return row
        row.update(cash=float(o.cash), uncollected=float(o.uncollected), bank=float(o.bank), sell=float(o.sell),
                   def_value=float(o.def_value), income=float(o.income),
                   income_multiplier=float(getattr(o, "income_multiplier", 1.0)), farm_rate=float(o.farm_rate),
                   lives=int(o.lives), lives_lost=max(0, int(g.lives0) - int(o.lives)), dead=bool(o.dead),
                   end_tick=int(getattr(rec, "end_tick", end)), bought=list(getattr(rec, "choices", ()) or ())[:8])
        return row

    def _build(self, g: _Gen, key: str, bx: _Build) -> Any:
        from bloonsim.lab import answers as A

        spec = g.specs[key]
        bx.tkeys, bx.inherited, bx.refused, bx.shared_with, bx.notes = [], [], "", None, []
        fk = g.forker
        ours = tuple((g.tick + int(o), a) for o, a in spec.actions)
        applied = None
        if spec.actions and (self.validate_answers or self.fork_mode == "applied"
                             or any(getattr(a, "tower_id", None) == A.NEW_TOWER for _o, a in spec.actions)):
            try:
                applied = A.apply_answer(g.state, g.me, self.gd, spec)
            except A.AnswerRefused as e:
                bx.refused = str(e)[:200]
                return (None, [])
            except Exception as e:  # noqa: BLE001 - an answer the clone cannot play: refused
                bx.refused = f"{type(e).__name__}: {e}"[:200]
                return (None, [])
            new = [int(t) for t, v in applied.sides[g.me].towers.items()
                   if int(t) not in g.state.sides[g.me].towers and getattr(v, "kind", "tower") == "tower"]
            if new:
                nid = min(new)
                ours = tuple((t, replace(a, tower_id=nid) if getattr(a, "tower_id", None) == A.NEW_TOWER else a)
                             for t, a in ours)
            abil = tuple(sorted((int(a.tower_id), int(a.slot or 0)) for _o, a in spec.actions
                                if type(a).__name__ == "UseAbility"))
            sig = (A.board_signature(applied, g.me), spec.power, abil)
            spots = A.power_spots(spec)
            if spots:  # B3: the same power at another spot is another answer (its own forks)
                sig = sig + (spots,)
            if spec.kind == "economy":
                # an eco send or a withdraw leaves the board as it is but not the cash: its own forks (T7)
                sig = sig + (spec.key,)
            with self._lock:
                lead = g.sigs.get(sig)
                if lead is not None and lead != key:
                    row = self._answers.get(lead)
                    if row is not None and self._answer_gen.get(lead) == g.gen:
                        bx.shared_with = lead
                        return (None, [])
                else:
                    g.sigs.setdefault(sig, key)
        hold = g.hold if key != "hold" else None
        if hold is not None and not self.inherit_on_fail and not hold.get("passes_p1"):
            hold = None  # R10: a failing hold's readings are not reused (every THREAT row forked)
        towers = g.state.sides[g.me].towers
        mono = _monotone(spec, g.eco_types, towers)  # type: ignore[attr-defined]
        for t in g.threats:
            if hold is not None and mono and t.key not in g.dying and t.key in (hold.get("per_threat") or {}):
                bx.inherited.append(t.key)
                continue
            bx.tkeys.append(t.key)
        bx.natural = True
        if self.fork_mode == "applied" and applied is not None:
            from bloonsim.fork.forker import make_forker

            fk = make_forker(applied, g.me, self.gd, sim_s=max(1, g.nat_end - int(applied.tick)) / 60.0,
                             executor=getattr(self.scheduler, "executor", None), me=g.me)
            if g.stream:
                fk.set_his_stream(g.stream, self.his_stream_retry_ticks)
            ours = ()
        by = {t.key: t for t in g.threats}
        sk = f"def|g{g.gen}|{key}"
        jobs = [fk.plan_job(ours, by[tk].plan, (), by[tk].end_tick, f"{sk}|{tk}", 0, me=g.me, policy=g.policy)
                for tk in bx.tkeys]
        jobs.append(fk.plan_job(ours, None, (), g.nat_end, f"{sk}|natural", 0, me=g.me))
        return (fk, jobs)

    # ---- results ----
    def _read(self, g: _Gen, rec: Any) -> int | None:
        if rec is None or getattr(rec, "verdict", "") == "error" or getattr(rec, "ours", None) is None:
            return None
        return max(0, int(g.lives0) - int(rec.ours.lives))

    def _uncapped(self, g: _Gen, rec: Any, end_tick: int) -> float | None:
        """B5 (loss reading 2026-11-13 §7.5): the leak of a fork in which we die, uncapped by our lives. The fork
        stops at the death and its record carries the tick of death (``ours.death_tick``; else its ``end_tick``), not
        the leak past it, so a later death ranks better: ``lives + (end - death) / (end - root) x lives`` with ``end``
        the fork's planned end (its horizon), in [lives, 2 x lives]. None: we survive the fork (or it failed)."""
        if rec is None or getattr(rec, "verdict", "") == "error" or getattr(rec, "ours", None) is None:
            return None
        o = rec.ours
        if not (bool(getattr(o, "dead", False)) or int(o.lives) <= 0):
            return None
        dt = getattr(o, "death_tick", None)
        if dt is None:
            dt = getattr(rec, "end_tick", None)
        L = float(g.lives0)
        span = max(1, int(end_tick) - int(g.tick))
        if dt is None:
            return 2.0 * L
        frac = min(1.0, max(0.0, (int(end_tick) - int(dt)) / float(span)))
        return L + frac * L

    def _on_result(self, g: _Gen, key: str, bx: _Build, recs: Any) -> dict[str, Any] | None:
        recs = list(recs) if isinstance(recs, (list, tuple)) else [recs]
        with self._lock:
            if self._answer_gen.get(key, 0) > g.gen:
                return None  # a newer root's row is in already
            spec = g.specs[key]
            row = self._answer_row(g, key, spec, bx, recs)
            g.forks += len(recs)
            self._answers[key] = row
            self._answer_gen[key] = g.gen
            g.pending.discard(key)
            if key == "hold":
                if g is self._g and row.get("passes_p1"):
                    self._urgent_seen.clear()  # B1: a passing hold ends the failing streak
            elif g.hold is not None and not g.hold.get("passes_p1"):
                self._urgent_seen.add(key)
            if key != "hold" and int((row.get("confidence") or {}).get("own_forks") or 0) > 0:
                g.landed += 1
                pc = float(row.get("priced_cost") or 0.0)
                if g.dearest is None or pc > g.dearest[0]:
                    g.dearest = (pc, key)
            changed = self._rerank()
            threat_rows = []
            if g is self._g:
                if key == "hold":
                    g.hold = row
                    g.t_hold = time.perf_counter()
                    g.dying = frozenset(tk for tk, v in (row.get("per_threat") or {}).items()
                                        if _num(v.get("p_death"), 1.0) > self.inherit_eps)
                threat_rows = [self._threat_row(g, t) for t in g.threats]
            others = [dict(r) for k, r in self._answers.items() if k in changed and k != key]

            def mut(d: Any) -> None:
                for r in others:
                    d.put(_TABLE_ANSWER, r)
                for r in threat_rows:
                    d.put(_TABLE_THREAT, r)

            if others or threat_rows:
                self.store.publish(mut, tick=int(g.tick))
            if g is self._g and key == "hold":
                self._submit_answers(g, row)
            if g is self._g and not g.pending and g.t_done is None:
                g.t_done = time.perf_counter()
                self.history.append(self._summary(g))
                del self.history[:-HISTORY_KEPT]
            return row

    def _submit_answers(self, g: _Gen, hold: Mapping[str, Any]) -> None:
        if self.line_flags(int(g.rnd))["answers"]:
            return  # M4: the answers are options of the line forks (``_submit_lines``); no ANSWER row of their own
        urgent = not bool(hold.get("passes_p1"))
        keys = [k for k in g.order if k != "hold"]
        keys.sort(key=lambda k: (float(g.specs[k].cost) + float(g.specs[k].power_price), k))
        strong = self._strong_order(g, keys) if self.urgent_order else list(keys)
        if urgent and self.urgent_order:
            # B1: strongest first; a new root whose hold still fails forks the rows not read yet first
            seen = self._urgent_seen
            keys = [k for k in strong if k not in seen] + [k for k in strong if k in seen]
        g.queue = list(strong)
        lo, hi = PRIO_ANSWER_URGENT if urgent else PRIO_ANSWER
        n = max(1, len(keys))
        for i, k in enumerate(keys):
            prio = hi - (hi - lo) * (i / n)
            g.pending.add(k)
            self.scheduler.submit(self._job(g, k, prio))
            g.submitted += 1
        if not urgent:
            self._promote(g, float(g.state.players[g.me].cash))

    def _strong_order(self, g: _Gen, keys: Sequence[str]) -> list[str]:
        """B1's order of the answer ``keys`` (given cheapest first): (1) per standing tower and path the dearest
        upgrade / chain row that cash plus farm / bank sales pay, dearest first; (2) per placed type and path the
        dearest place / place_chain row the same way (a bare placement only when its type has no chain row); (3) at
        most ``urgent_free_rows`` free targeting rows; (4) the other rows of those groups (second dearest of each group
        first, then the next); (5) the remaining rows (powers, abilities, economy moves, the other free rows, compounds
        without a targeting change) cheapest first; (6) compounds with a targeting change; (7) rows whose funding
        sells a defence tower (the core never takes them), cheapest first.

        Deep rows (B3, ``answers.is_deep``) and rows that fire a newly granted ability (B4) are keyed like any other
        chain: a deep ``chain`` on a standing tower by (tower, path), a deep ``place_chain`` by (type, its main path:
        the path with the most tiers, the last one bought on a tie), so the dearest affordable row of each group goes
        first whether it is deep or not. With the swap on (``swap_defence_sells``, B6) a deep row that sells a defence
        tower is one the core may take: it joins its group instead of (7)."""
        from bloonsim.lab import answers as A

        towers = g.state.sides[g.me].towers
        swap = bool(getattr(self, "swap_defence_sells", False))

        def main_path(s: Any) -> int:
            top: dict[int, int] = {}
            last = -1
            for _t, p, n in s.upgraded:
                top[int(p)] = max(top.get(int(p), 0), int(n))
                last = int(p)
            if not top:
                return -1
            hi = max(top.values())
            return last if top.get(last) == hi else min(p for p, n in top.items() if n == hi)

        def eco_sells(s: Any) -> bool:
            for t, _v in s.sells:
                tw = towers.get(int(t))
                if tw is None or str(tw.type_name) not in g.eco_types:
                    return False
            return True

        def pcost(k: str) -> float:
            s = g.specs[k]
            return float(s.cost) + float(s.power_price)

        groups: dict[tuple, list[str]] = {}
        free: list[str] = []
        other: list[str] = []
        cmp_tgt: list[str] = []
        unpaid: list[str] = []
        for k in keys:
            s = g.specs[k]
            kind = (s.base or s.kind) if s.kind == "sell_fund" else s.kind
            deep = A.is_deep(s)
            if s.sells and not eco_sells(s) and not (swap and deep):
                unpaid.append(k)
                continue
            ups = {(int(t), int(p)) for t, p, _n in s.upgraded}
            if kind in ("upgrade", "chain") and len(ups) == 1 and not s.targeting and not s.power:
                t, p = next(iter(ups))
                groups.setdefault((0, str(t), p), []).append(k)
            elif kind in ("place", "place_chain") and s.new_types and not s.targeting and not s.power:
                groups.setdefault((1, str(s.new_types[0]), main_path(s)), []).append(k)
            elif kind == "compound" and s.targeting:
                cmp_tgt.append(k)
            elif kind == "targeting" and not s.sells and pcost(k) <= 0.0:
                free.append(k)
            else:
                other.append(k)
        chained = {gk[1] for gk in groups if gk[0] == 1 and gk[2] >= 0}
        ranked: list[tuple[tuple, str]] = []
        for gk, ks in groups.items():
            ks = sorted(ks, key=lambda k: (-pcost(k), k))
            base = 1 if (gk[0] == 1 and gk[2] < 0 and gk[1] in chained) else 0
            for i, k in enumerate(ks):
                ranked.append(((base + i, gk[0], -pcost(k), k), k))
        ranked.sort(key=lambda x: x[0])
        first = [k for r, k in ranked if r[0] == 0]
        later = [k for r, k in ranked if r[0] > 0]
        n_free = self.urgent_free_rows
        rest = sorted(other + free[n_free:], key=lambda k: (pcost(k), k))
        return (first + free[:n_free] + later + rest + sorted(cmp_tgt, key=lambda k: (pcost(k), k))
                + sorted(unpaid, key=lambda k: (pcost(k), k)))

    def _reserve(self, rnd: int, cash: float) -> float:
        """The core's reserve as the lab can see it: ``reserve_fn(round)`` raised to the cheapest passing paid cash
        answer (no sells, no power, not an economy move) of the rows held (``RuleCoreV2.decide``'s ``reserve``)."""
        floor = 0.0
        if self.reserve_fn is not None:
            try:
                floor = float(self.reserve_fn(int(rnd)))
            except Exception:  # noqa: BLE001 - no reserve: the answers alone
                floor = 0.0
        paid = [float(r.get("cost") or 0.0) for k, r in self._answers.items()
                if k != "hold" and r.get("passes_p1") and not r.get("sells") and not r.get("power")
                and not r.get("refused") and r.get("answer_kind") != "economy"
                and 0.0 < float(r.get("cost") or 0.0) <= cash + 1e-6]
        return max(floor, min(paid, default=0.0))

    def _promote(self, g: _Gen, cash: float) -> None:
        """B2: while ``g``'s hold passes and its expected leak is above 0 or ``cash`` is above
        ``answer_cash_trigger`` x the reserve, the first ``answer_forks_min`` answers of B1's order still queued are
        re-queued at :data:`PRIO_ANSWER_FIRST` (ahead of the offence lab). Called once when the answers are submitted
        and once per decision (:meth:`on_decision`)."""
        if self.answer_forks_min <= 0 or g.hold is None or not g.hold.get("passes_p1"):
            return
        from bloonsim.decision_core.rules import expected_leak

        leak = float(expected_leak(g.hold, lives=int(g.lives0)))
        reserve = self._reserve(g.rnd, cash)
        due = leak > 1e-9 or cash > self.answer_cash_trigger * reserve + 1e-9
        out: dict[str, Any] = {"gen": g.gen, "tick": g.tick, "hold_leak": round(leak, 3), "cash": round(cash, 1),
                               "reserve": round(reserve, 1), "due": bool(due), "promoted": []}
        if due:
            try:
                queued = {k for t, k, _p in self.scheduler.queued() if t == _TABLE_ANSWER}
            except Exception:  # noqa: BLE001 - a scheduler without the listing: the pending rows
                queued = set(g.pending)
            for k in g.queue:
                if len(out["promoted"]) >= self.answer_forks_min:
                    break
                if k in g.promoted or k not in g.pending or k not in queued:
                    continue
                g.promoted.add(k)
                self.scheduler.submit(self._job(g, k, PRIO_ANSWER_FIRST))
                out["promoted"].append(k)
        self.b2_last = out

    def on_decision(self, cash: float | None = None) -> None:
        """B2, once per decision (``LabRunner.apply_pending`` after a new state): promote the next
        ``answer_forks_min`` answers of the current root (:meth:`_promote`; ``cash`` default the root's)."""
        with self._lock:
            g = self._g
            if g is None or g.hold is None:
                return
            self._promote(g, float(g.state.players[g.me].cash) if cash is None else float(cash))

    def _answer_row(self, g: _Gen, key: str, spec: Any, bx: _Build, recs: list) -> dict[str, Any]:
        from bloonsim.economy.eco_table import eco_delta

        calib, rnd, need = self.calib, g.rnd, g.need
        notes = list(bx.notes)
        shared = None
        if bx.shared_with is not None:
            shared = self._answers.get(bx.shared_with)
        per: dict[str, dict[str, Any]] = {}
        nat: dict[str, Any] = {"p_death": 1.0, "lives": None, "lives_p50": None}
        own = 0
        cal_n: list[int] = []
        by = {t.key: t for t in g.threats}
        if bx.refused:
            notes.append(f"refused: {bx.refused}")
            for t in g.threats:
                per[t.key] = {"p_death": 1.0, "lives_lost": None, "lives_p50": None, "inherited": False}
        elif shared is not None:
            notes.append(f"forks shared with {bx.shared_with} (same post-apply board)")
            per = {k: dict(v) for k, v in (shared.get("per_threat") or {}).items()}
            nat = {"p_death": shared.get("p_death_natural", 1.0),
                   "lives": (shared.get("natural_lives_lost") or {}).get("fork"),
                   "lives_p50": (shared.get("natural_lives_lost") or {}).get("p50"),
                   "uncapped": (shared.get("natural_lives_lost") or {}).get("uncapped")}
        else:
            for tk, rec in zip(bx.tkeys, recs):
                fam = by[tk].cand.cal_family
                f = self._read(g, rec)
                own += 1
                cal_n.append(_calib_n(calib, rnd, fam))
                li = lives_interval(calib, rnd, fam, f)
                per[tk] = {"p_death": p_death_of(calib, rnd, fam, f, need,
                                                 dead_fork_is_death=self.dead_fork_is_death), "lives_lost": f,
                           "lives_p50": li["p50"], "inherited": False}
                unc = self._uncapped(g, rec, by[tk].end_tick)
                if unc is not None:
                    per[tk]["lives_uncapped"] = round(unc, 3)  # B5: read by the core's expected leak
                if f is None:
                    notes.append(f"fork failed vs {tk}: {getattr(rec, 'error', '') or getattr(rec, 'note', '')}"[:160])
            hold = g.hold or {}
            for tk in bx.inherited:
                v = dict((hold.get("per_threat") or {}).get(tk) or {})
                v["inherited"] = True
                per[tk] = v
            if bx.natural and len(recs) > len(bx.tkeys):
                rec = recs[len(bx.tkeys)]
                f = self._read(g, rec)
                own += 1
                cal_n.append(_calib_n(calib, rnd, "natural"))
                li = lives_interval(calib, rnd, "natural", f)
                nat = {"p_death": p_death_of(calib, rnd, "natural", f, need,
                                             dead_fork_is_death=self.dead_fork_is_death),
                       "lives": f, "lives_p50": li["p50"], "uncapped": self._uncapped(g, rec, g.nat_end)}
        # each reading carries its THREAT row's mass and horizon (the core's expected leak, F2 of the 2026-11-12 loss
        # reading, weighs the raw fork leaks with them)
        for t in g.threats:
            v = per.get(t.key)
            if v is not None:
                per[t.key] = dict(v, p=float(t.cand.p), horizon=str(t.cand.horizon))
        nat_li = lives_interval(calib, rnd, "natural", nat["lives"]) if nat["lives"] is not None else \
            {"fork": None, "lo": None, "p50": None, "hi": None}
        if nat.get("uncapped") is not None:
            nat_li = dict(nat_li, uncapped=round(float(nat["uncapped"]), 3))  # B5
        p_nat = float(nat["p_death"])
        l_nat = _num(nat["lives_p50"], float(g.lives0))
        by_h: dict[str, float] = {}
        el_h: dict[str, float] = {}
        for h in self.horizons:
            hi = g.hinfo.get(h) or {}
            rows = [(by[t.key].cand.p, per.get(t.key) or {}) for t in g.threats if t.cand.horizon == h]
            pds = [_num(v.get("p_death"), 1.0) for _p, v in rows]
            lvs = [_num(v.get("lives_p50"), float(g.lives0)) for _p, v in rows]
            worst = max(pds + [p_nat])
            worst_l = max(lvs + [l_nat])
            p_none = float(hi.get("p_none", 1.0))
            p_drop = float(hi.get("p_drop", 0.0))
            by_h[h] = min(1.0, sum(p * d for (p, _v), d in zip(rows, pds)) + p_none * p_nat + p_drop * worst)
            el_h[h] = sum(p * l for (p, _v), l in zip(rows, lvs)) + p_none * l_nat + p_drop * worst_l
        hstar = max(self.horizons, key=lambda h: (by_h[h], -self.horizons.index(h)))
        pde = float(by_h[hstar])
        priced = float(spec.cost) + float(spec.power_price)
        try:
            ed = float(eco_delta(g.eco_ours, spend=priced, sells=[int(t) for t, _v in spec.sells]))
        except Exception as e:  # noqa: BLE001 - a sale the ECO row does not know
            ed = None
            notes.append(f"eco_delta: {type(e).__name__}: {e}")
        n_inh = len(bx.inherited)
        forks = own + n_inh
        if shared is not None:
            forks = int((shared.get("confidence") or {}).get("forks", 0) or 0)
        mono = _monotone(spec, g.eco_types, g.state.sides[g.me].towers)  # type: ignore[attr-defined]
        if spec.power:
            notes.append(f"power {spec.power} priced ${float(spec.power_price):,.0f} (never free)")
        if spec.note:
            notes.append(spec.note)
        return {
            "schema": ANSWER_SCHEMA, "key": key, "base_tick": int(g.tick), "kind": "answer",
            "spec": spec.to_dict(), "answer_kind": spec.kind, "cost": float(spec.cost),
            "sells": [[int(t), float(v)] for t, v in spec.sells], "net_cash": float(spec.net_cash),
            "power": spec.power, "power_price": float(spec.power_price), "priced_cost": priced, "eco_delta": ed,
            "p_death_natural": p_nat, "natural_lives_lost": nat_li, "per_threat": per,
            "p_death_by_horizon": {h: float(v) for h, v in by_h.items()}, "worst_horizon": hstar,
            "p_none_by_horizon": {h: float((g.hinfo.get(h) or {}).get("p_none", 1.0)) for h in self.horizons},
            "p_drop_by_horizon": {h: float((g.hinfo.get(h) or {}).get("p_drop", 0.0)) for h in self.horizons},
            "p_death_expected": pde, "e_lives_lost": float(el_h[hstar]), "passes_p1": bool(pde <= self.p_floor),
            "rank_survive_now": None, "rank_survive_rush": None, "rank_eco": None, "rank": None,
            "boundary": abs(pde - self.p_floor), "refused": bool(bx.refused), "shared_with": bx.shared_with,
            "monotone": bool(mono), "his_stream": dict(g.stream_info),
            "confidence": {"forks": int(forks), "own_forks": int(own), "inherited": int(n_inh),
                           "shared": bx.shared_with is not None, "threats": len(g.threats),
                           "calib_n": int(min(cal_n)) if cal_n else 0},
            "notes": notes[:12], "deps_signature": None,
        }

    def _rerank(self) -> set[str]:
        """Recompute the three ranks (and ``rank``) of every answer row in place; the keys whose ranks changed."""
        rows = list(self._answers.values())

        def pos(key_fn: Callable[[dict], tuple]) -> dict[str, int]:
            return {r["key"]: i + 1 for i, r in enumerate(sorted(rows, key=key_fn))}

        now = pos(lambda r: (_num(r.get("p_death_natural"), 1.0), _num(r.get("priced_cost")), r["key"]))
        rush = pos(lambda r: (_num(r.get("p_death_expected"), 1.0), _num(r.get("priced_cost")), r["key"]))
        eco = pos(lambda r: (0 if r.get("passes_p1") else 1,
                             -_num(r.get("eco_delta"), -math.inf) if r.get("passes_p1") else
                             _num(r.get("p_death_expected"), 1.0),
                             _num(r.get("priced_cost")), r["key"]))
        changed: set[str] = set()
        for r in rows:
            k = r["key"]
            new = (now[k], rush[k], eco[k], -float(rush[k]))
            if (r.get("rank_survive_now"), r.get("rank_survive_rush"), r.get("rank_eco"), r.get("rank")) != new:
                r["rank_survive_now"], r["rank_survive_rush"], r["rank_eco"], r["rank"] = new
                changed.add(k)
        return changed

    def _threat_row(self, g: _Gen, t: _Threat) -> dict[str, Any]:
        c = t.cand
        hold = g.hold or (self._answers.get("hold") if self._answer_gen.get("hold") == g.gen else None)
        hv = ((hold or {}).get("per_threat") or {}).get(t.key) if hold else None
        pdh = None if hv is None else _num(hv.get("p_death"), 1.0)
        lh = lives_interval(self.calib, g.rnd, c.cal_family, hv.get("lives_lost")) if hv else \
            {"fork": None, "lo": None, "p50": None, "hi": None}
        best_p, best_k, n_ans = None, None, 0
        for k, r in self._answers.items():
            if self._answer_gen.get(k) != g.gen:
                continue
            v = (r.get("per_threat") or {}).get(t.key)
            if v is None:
                continue
            n_ans += 1
            p = _num(v.get("p_death"), 1.0)
            cand = (p, _num(r.get("priced_cost")), k)
            if best_p is None or cand < (best_p, _num(self._answers[best_k].get("priced_cost")), best_k):
                best_p, best_k = p, k
        plan = c.plan
        return {
            "schema": THREAT_SCHEMA, "key": t.key, "base_tick": int(g.tick), "kind": "threat",
            "plan": {"key": str(plan.key), "family": c.family, "size": len(plan.sends), "rbe": int(plan.rbe),
                     "boost": str(plan.boost), "cost": float(plan.cost),
                     "composition": [[str(k), int(n)] for k, n in plan.composition],
                     "first_send_tick": int(t.plan.purchase_ticks[0]) if t.plan.purchase_ticks else None,
                     "source": c.source},
            "family": c.family, "moab": bool(c.moab), "p": float(c.p), "p_family": float(c.p_family),
            "horizon": c.horizon, "end_tick": int(t.end_tick), "p_death_hold": pdh, "lives_lost_hold": lh,
            "p_death_best": best_p, "best_answer_key": best_k, "his_type": g.his_type, "his_policy": HIS_POLICY,
            "confidence": {"forks": 0 if hv is None else 1, "failed": bool(hv is not None and
                                                                           hv.get("lives_lost") is None),
                           "calib_n": _calib_n(self.calib, g.rnd, c.cal_family), "answers": n_ans},
            "calib_cell": _cell_name(g.rnd, c.cal_family),
            "boundary": None if pdh is None else abs(float(c.p) * pdh - self.p_floor),
            "rank": None if pdh is None else float(c.p) * pdh,
        }

    # ---- running ----
    def run_until_idle(self, *, timeout_s: float = 600.0, sleep_s: float = 0.002) -> dict[str, Any]:
        """Step the scheduler until nothing is queued or running (tests and offline replays; the live loop runs the
        scheduler's thread instead). Returns the latest root's summary."""
        t0 = time.perf_counter()
        sch = self.scheduler
        while time.perf_counter() - t0 < float(timeout_s):
            sch.run_once()
            st = sch.stats()
            if st["queued"] == 0 and st["running"] == 0:
                break
            if getattr(sch.executor, "workers", 0):
                time.sleep(float(sleep_s))
        with self._lock:
            g = self._g
            return {} if g is None else self._summary(g)

    def _summary(self, g: _Gen) -> dict[str, Any]:
        end = g.t_done if g.t_done is not None else time.perf_counter()
        # B3: the deep rows of this root, those read on it, and the forks they ran (shared / refused rows run none)
        deep = [k for k, s in g.specs.items() if getattr(s, "deep", False)]
        read = [k for k in deep if self._answer_gen.get(k) == g.gen]
        return {"gen": g.gen, "tick": g.tick, "round": g.rnd, "threats": len(g.threats), "answers": len(g.specs),
                "answers_done": sum(1 for k in g.specs if self._answer_gen.get(k) == g.gen),
                "forks": g.forks, "pending": len(g.pending),
                "hold_s": None if g.t_hold is None else round(g.t_hold - g.t_start, 3),
                "refresh_s": round(end - g.t_start, 3), "done": g.t_done is not None,
                "hold_passes": None if g.hold is None else bool(g.hold.get("passes_p1")),
                "answers_landed": int(g.landed),
                "dearest_landed": None if g.dearest is None else [round(g.dearest[0], 1), g.dearest[1]],
                "promoted": len(g.promoted), "b2": dict(self.b2_last),
                "deep_enumerated": len(deep), "deep_forked": len(read),
                "deep_forks": sum(int(((self._answers.get(k) or {}).get("confidence") or {}).get("own_forks", 0) or 0)
                                  for k in read),
                "his_stream": {k: g.stream_info.get(k) for k in ("sends", "cost")}}

    def stats(self) -> dict[str, Any]:
        with self._lock:
            return {} if self._g is None else self._summary(self._g)


# ------------------------------------------------------------------------------------------------------------------
# the core adapter's read (T7)
# ------------------------------------------------------------------------------------------------------------------

def _forks_of(r: Mapping[str, Any]) -> int:
    c = r.get("confidence")
    if isinstance(c, Mapping):
        try:
            return int(c.get("forks", 0) or 0)
        except (TypeError, ValueError):
            return 0
    return int(c or 0)


def rows_for_core(store: TableStore, *, min_confidence_forks: int = 1, max_staleness_ticks: int = 600,
                  now_tick: int | None = None) -> tuple[tuple[Row, ...], tuple[Row, ...]]:
    """(THREAT rows by rank, highest first; ANSWER rows by ``rank_survive_rush``, best first) of the latest snapshot
    that rest on at least ``min_confidence_forks`` fork readings and whose ``base_tick`` is at most
    ``max_staleness_ticks`` before ``now_tick`` (default: the snapshot's ``published_tick``, else the newest row's)."""
    snap = store.latest()
    rows_t = [r for r in snap.threat if r.get("kind") == "threat"]
    rows_a = [r for r in snap.answer if r.get("kind") == "answer"]
    if now_tick is None:
        now_tick = snap.published_tick
    if now_tick is None:
        now_tick = max([int(r["base_tick"]) for r in rows_t + rows_a] or [0])

    def ok(r: Mapping[str, Any]) -> bool:
        return _forks_of(r) >= int(min_confidence_forks) and int(now_tick) - int(r["base_tick"]) <= int(
            max_staleness_ticks)

    th = sorted((r for r in rows_t if ok(r)), key=lambda r: (-_num(r.get("rank"), -math.inf), repr(r["key"])))
    an = sorted((r for r in rows_a if ok(r)), key=lambda r: (_num(r.get("rank_survive_rush")), repr(r["key"])))
    return tuple(th), tuple(an)


__all__ = ["ANSWER_SCHEMA", "DefenceLab", "HIS_POLICY", "HORIZONS", "INHERIT_EPS", "MAX_ANSWERS", "MAX_THREATS",
           "MEASURED", "PRIO_ANSWER", "PRIO_ANSWER_FIRST", "PRIO_ANSWER_URGENT", "PRIO_HOLD", "P_FLOOR", "THREAT_SCHEMA",
           "his_stream_rows", "horizon_payouts", "lives_interval", "lives_need", "p_death_of", "partition",
           "rows_for_core",
           "size_cdf", "threat_candidates"]
