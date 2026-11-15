"""The scanner (``docs/PLAN_2026-11-12_LEAGUE.md`` §5.0 item 1): reads the finished league games of the table core
(the decision logs the league keeps, ``logs/<version>/<version>__<match>_<slot>_s__<tier>.jsonl.gz``, read with
``decision_core.record.read`` as ``tools/tables_log.py`` reads them, and the game rows ``games/<version>/<tier>.jsonl``,
whose ``actions`` list every submitted bot action with its engine result) and reports every decision that breaks a
named check, with the lives it cost.

A check is a function ``check(game) -> [hit]`` registered in :data:`CHECKS` with a name, a one-line description and,
where the logs do not hold every field it needs, a "partial" note naming the missing field. Thresholds are the
named constants below.

A hit: ``game``, ``check``, ``tick``, ``round``, ``lives``, ``cash``, ``rule`` (the decision's ``how``), ``id``,
``reason``, ``extra`` (the check's facts), ``lives_lost`` (attributed), ``run`` (hits of one check on consecutive
decisions form a run). Attribution: for a check on decisions, the lives lost between the hit and the next decision
that does not hit the same check (the game's end when none); a run's lives are counted once in the totals (its first
hit's value). ``late_forecast`` is per round (the round's lives lost from the first loss on); ``cash_at_death`` has
no lives.

Not built: the comparison with the recorded pro in the bot's seat (defence value and farm count at the same tick):
no existing code gives the recorded pro's per-tick defence value or farm count (the game row's ``o_*`` columns are
the opponent seat, ``reference.py`` holds the winners' per-round ranges, not the seat), and the brief says not to
build an extractor.
"""

from __future__ import annotations

import bisect
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

# ---- thresholds (named, per check) ----
#: leak_while_passing: lives lost within this many ticks after a passing decision
LEAK_WINDOW_TICKS = 300
#: leak_while_passing: at least this many lives lost in the window
LEAK_MIN_LIVES = 5
#: idle_cash_lethal: cash at or above this ...
IDLE_MIN_CASH = 300.0
#: ... while the hold fails and the core holds, for at least this many ticks running
IDLE_MIN_TICKS = 120
#: eco_while_leaking: the hold's expected leak (lives) above which an R4 / R5 spend is a hit
ECO_LEAK_MAX = 25.0
#: eco_while_leaking: the rules (``Decision.how``) that spend on the economy
ECO_RULES = ("r4", "r5")
#: sale_without_purchase: the purchase must land within this many ticks of the sale
SALE_BUY_TICKS = 200
#: sale_without_purchase: the sale is looked for within this many ticks after the decision (plus its action offset)
SALE_FIND_TICKS = 300
#: row_chosen_twice: two choices of one row key within this many ticks
TWICE_TICKS = 300
#: row_chosen_twice: rules whose repeats are by design (R5's eco chain is sent again and again)
TWICE_SKIP_RULES = ("r5",)
#: late_forecast: the hold must have failed at least this many ticks before the round's first life lost ...
LATE_LEAD_TICKS = 120
#: ... looking back this far for its first failure
LATE_LOOKBACK_TICKS = 1200
#: late_forecast: a round counts when it loses at least this many lives
LATE_MIN_ROUND_LOSS = 1
#: cash_at_death: a death with at least this much cash in hand
DEATH_MIN_CASH = 500.0
#: opening_step_with_tiers_owed: an R0 step costing more than this (the free spikes are not a cash step)
OPENING_MIN_COST = 0.0
#: the decision flag of a chosen row whose new tower's tiers were left for later (``rules.answer_actions``)
DEFERRED_FLAG = "new_tower_tiers_deferred"
#: passing_row_not_bought: ``RuleCoreV2.churn_ticks`` (a row key chosen this recently is not chosen again)
CHURN_TICKS = 600
#: ``tables_log`` / ``record.TOP_N``: the ANSWER rows a decision keeps in the log
LOGGED_ROWS_NOTE = "the log keeps the 20 best-ranked ANSWER rows a decision (record.TOP_N)"
#: reason text truncated to this many characters in a hit
REASON_CHARS = 300
EPS = 1e-9

_LEAK_RE = re.compile(r"expected leak ([0-9.]+) vs hold ([0-9.]+) lives")


# ---- the game ----
@dataclass
class Game:
    """One logged game: its decision records, lives timeline and game row (``row`` None when not found)."""

    label: str
    fixture: str
    tier: str
    path: Path
    header: dict[str, Any]
    recs: list[dict[str, Any]]
    decs: list[dict[str, Any]]
    row: dict[str, Any] | None
    ticks: list[int] = field(default_factory=list)
    lives: list[int] = field(default_factory=list)
    end_tick: int | None = None
    died: bool | None = None
    death_round: int | None = None
    outcome: str = "?"
    cash_end: float | None = None
    log_cut: bool = False

    @property
    def actions(self) -> list[list[Any]] | None:
        """``[tick, type, what, a, b, ok]`` rows of the bot's submitted actions (``league.game.action_row``)."""
        return None if self.row is None else list(self.row.get("actions") or [])

    def lives_at(self, t: float) -> int | None:
        """Our lives at the last timeline point at or before ``t`` (the game's end included)."""
        i = bisect.bisect_right(self.ticks, int(t)) - 1
        return None if i < 0 else self.lives[i]


def _f(x: Any, default: float | None = None) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return default
    return v if v == v else default


def fixture_of(path: Path, version: str) -> tuple[str, str]:
    """(``<match>/<slot>``, tier) of a log file name ``<version>__<match>_<slot>_<kind>__<tier>.jsonl.gz``."""
    name = path.name
    for suf in (".jsonl.gz", ".jsonl"):
        if name.endswith(suf):
            name = name[: -len(suf)]
    if name.startswith(version + "__"):
        name = name[len(version) + 2:]
    if "__" not in name:  # a ladder log (``<match>_<slot>_<kind>.jsonl.gz``, ``tools/ladder_lib/game.py``)
        name = name + "__ladder"
    fid, _, tier = name.rpartition("__")
    parts = fid.split("_")
    fixture = f"{parts[0]}/{parts[1]}" if len(parts) >= 2 else fid
    if len(parts) >= 3 and parts[2] != "s":  # a fixture kind other than the survival seat ("~s")
        fixture += f"~{parts[2]}"
    return fixture, tier


def _fid_key(fid: str) -> str:
    return str(fid).replace("/", "_").replace("~", "_")


def _game_rows(league: Path, version: str, tier: str) -> list[dict[str, Any]]:
    from bloonsim.league.row import read_rows

    return read_rows(league / "games" / version / f"{tier}.jsonl")


def load_game(path: Path, version: str, rows_by_tier: dict[str, list[dict[str, Any]]], league: Path,
              max_round: int | None = None) -> Game:
    """A :class:`Game` from one decision log (``record.read``) and its game row (matched on fixture and seed; a
    ladder log has none). ``max_round``: only the records of rounds up to it (the end of round K)."""
    from bloonsim.live.declog import iter_log

    fixture, tier = fixture_of(path, version)
    header: dict[str, Any] = {}
    for r in iter_log(path):
        if r.get("type") == "header":
            header = r
        break
    # the archived table core's records (archive/table_core/record.py); the plan bot writes ``plan/1`` records,
    # which this scan does not read yet
    SCHEMA, TYPE = "tables/1", "tables"

    cut = False
    try:
        got = [r for r in iter_log(path) if r.get("type") == TYPE and r.get("schema") == SCHEMA]
    except (EOFError, ValueError, OSError):  # a log cut short (a game still writing, or killed): what is there
        cut = True
        got = [r for r in iter_log(path, live=True) if r.get("type") == TYPE and r.get("schema") == SCHEMA]
    recs = sorted(got, key=lambda r: (int(r.get("tick") or 0), int(r.get("seq") or 0)))
    if max_round is not None:
        recs = [r for r in recs if int(r.get("round") or 0) <= int(max_round)]
    if tier not in rows_by_tier:
        rows_by_tier[tier] = [] if tier == "ladder" else _game_rows(league, version, tier)
    fidpart = path.name[len(version) + 2:].rpartition("__")[0]
    cands = [g for g in rows_by_tier[tier] if _fid_key(g.get("fid", "")) == fidpart]
    seed = (header.get("match") or {}).get("seed")
    row = next((g for g in cands if seed is not None and g.get("seed") == seed), None)
    if row is None and cands:
        row = cands[-1]
    label = fixture if tier == "fast" else f"{fixture}:{tier}"
    g = Game(label=label, fixture=fixture, tier=tier, path=path, header=header, recs=recs,
             decs=[r for r in recs if r.get("decision")], row=row)
    pts = [(int(r["tick"]), int((r.get("lives") or [0])[0])) for r in recs if (r.get("lives") or [None])[0] is not None]
    if row is not None:
        rounds = row.get("rounds") or []
        surv = row.get("survival") or {}
        last = rounds[-1] if rounds else {}
        final = last.get("b_lives")
        died = surv.get("alive") is False if surv else (final is not None and int(final) <= 0)
        if final is not None and int(final) <= 0:
            died = True
        g.died = bool(died)
        g.end_tick = int(row.get("end_tick") or (pts[-1][0] if pts else 0))
        if died:
            final = 0
            g.death_round = row.get("end_round")
        if final is not None:
            pts.append((g.end_tick, int(final)))
        g.cash_end = _f(last.get("b_cash"))
        g.outcome = (f"{row.get('result')} ({row.get('reason')}), " +
                     (f"dead r{g.death_round}" if died else f"alive r{row.get('end_round')} on {final}"))
        if row.get("crash"):
            g.died = None
            tail = [x for x in str(row["crash"]).strip().splitlines() if x.strip()]
            g.outcome = f"crash row ({(tail[-1] if tail else '').strip()[:120]})"
    else:
        g.outcome = "no game row"
        if pts:
            g.end_tick = pts[-1][0]
    if g.cash_end is None and recs:
        g.cash_end = _f(recs[-1].get("cash"))
    g.log_cut = cut
    if cut:
        g.outcome += f" [log cut at t{recs[-1]['tick'] if recs else '?'}]"
    pts.sort()
    g.ticks = [p[0] for p in pts]
    g.lives = [p[1] for p in pts]
    return g


# ---- per-decision facts ----
def dec(r: Mapping[str, Any]) -> dict[str, Any]:
    return dict(r.get("decision") or {})


def p1(r: Mapping[str, Any]) -> dict[str, Any]:
    return dict(dec(r).get("p1") or {})


def floor_of(r: Mapping[str, Any]) -> float:
    return float(_f(p1(r).get("p_floor"), None) or _f((r.get("hold") or {}).get("boundary"), 0.02) or 0.02)


def hold_pd(r: Mapping[str, Any]) -> float | None:
    v = _f(p1(r).get("hold_p_death"))
    return v if v is not None else _f((r.get("hold") or {}).get("p_death_expected"))


def hold_passes(r: Mapping[str, Any]) -> bool | None:
    q = p1(r)
    if "hold_passes" in q:
        return bool(q["hold_passes"])
    v = hold_pd(r)
    return None if v is None else v <= floor_of(r)


def hold_leak(r: Mapping[str, Any]) -> tuple[float | None, str]:
    """The hold's expected leak the core used (``p1.hold_expected_leak``: uncapped when the version reads B5's
    uncapped leak), else the hold row's capped ``e_lives_lost``."""
    v = _f(p1(r).get("hold_expected_leak"))
    if v is not None:
        return v, "p1.hold_expected_leak"
    return _f((r.get("hold") or {}).get("e_lives_lost")), "hold.e_lives_lost (capped)"


def row_pd(row: Mapping[str, Any], falling: bool) -> float:
    """``rules.decide``'s ``pd``: the ``now`` horizon while lives fall, else ``p_death_expected``."""
    if falling:
        bh = row.get("p_death_by_horizon") or {}
        if "now" in bh and _f(bh.get("now")) is not None:
            return float(bh["now"])
    return float(_f(row.get("p_death_expected"), 1.0))


def answers(r: Mapping[str, Any]) -> list[dict[str, Any]]:
    return list(((r.get("tables") or {}).get("answer") or []))


def chosen_key(d: Mapping[str, Any]) -> str | None:
    k = d.get("kind")
    if k in (None, "hold"):
        return None
    return (d.get("keys") or {}).get(k)


def hit(g: Game, idx: int | None, check: str, r: Mapping[str, Any] | None, *, tick: int | None = None,
        extra: Mapping[str, Any] | None = None, partial: str | None = None, lives_lost: float | None = None
        ) -> dict[str, Any]:
    d = dec(r) if r is not None else {}
    lv = (r.get("lives") or [None])[0] if r is not None else None
    t = int(tick if tick is not None else (r or {}).get("tick") or 0)
    return {"game": g.label, "check": check, "idx": idx, "tick": t,
            "round": (r or {}).get("round"), "lives": lv if lv is not None else g.lives_at(t),
            "cash": _f((r or {}).get("cash")), "rule": d.get("how"), "kind": d.get("kind"), "id": d.get("id"),
            "reason": str(d.get("reason") or "")[:REASON_CHARS], "extra": dict(extra or {}), "partial": partial,
            "lives_lost": lives_lost}


def _eco_ids(r: Mapping[str, Any]) -> set[int]:
    e = (((r.get("tables") or {}).get("eco") or {}).get("ours") or {})
    out = set()
    for k in ("farms", "banks"):
        for x in e.get(k) or ():
            if x.get("tower_id") is not None:
                out.add(int(x["tower_id"]))
    return out


def _sell_ids(row: Mapping[str, Any]) -> list[int]:
    out = []
    for s in row.get("sells") or ():
        out.append(int(s[0]) if isinstance(s, (list, tuple)) else int(s))
    return out


def _sell_proceeds(row: Mapping[str, Any]) -> float:
    return sum(_f(s[1], 0.0) or 0.0 for s in row.get("sells") or () if isinstance(s, (list, tuple)) and len(s) > 1)


def _spec_actions(row: Mapping[str, Any]) -> list[tuple[int, dict[str, Any]]]:
    return [(int(o), dict(a)) for o, a in ((row.get("spec") or {}).get("actions") or [])]


def _landed(acts: Sequence[Sequence[Any]], typ: str, t0: float, t1: float, pred: Callable[[Sequence[Any]], bool],
            accept_unknown: bool = True) -> Sequence[Any] | None:
    """The first submitted action of type ``typ`` in [t0, t1] matching ``pred`` whose engine result is accepted
    (``ok`` True; None = no result recorded, taken as landed when ``accept_unknown``)."""
    for a in acts:
        if len(a) < 6 or a[1] != typ or not (t0 <= a[0] <= t1):
            continue
        if a[5] is False or (a[5] is None and not accept_unknown):
            continue
        if pred(a):
            return a
    return None


# ---- the checks ----
def check_leak_while_passing(g: Game) -> list[dict[str, Any]]:
    out = []
    for i, r in enumerate(g.decs):
        if hold_passes(r) is not True:
            continue
        t = int(r["tick"])
        l0 = g.lives_at(t)
        l1 = g.lives_at(t + LEAK_WINDOW_TICKS)
        if l0 is None or l1 is None or l0 - l1 < LEAK_MIN_LIVES:
            continue
        lk, src = hold_leak(r)
        out.append(hit(g, i, "leak_while_passing", r, extra={
            "lost_in_window": l0 - l1, "hold_p_death": hold_pd(r), "hold_leak": lk, "leak_src": src}))
    return out


def check_idle_cash_lethal(g: Game) -> list[dict[str, Any]]:
    out = []
    start = None
    for i, r in enumerate(g.decs):
        d = dec(r)
        ok = (d.get("kind") == "hold" and hold_passes(r) is False and (_f(r.get("cash"), 0.0) or 0.0) >= IDLE_MIN_CASH)
        if not ok:
            start = None
            continue
        t = int(r["tick"])
        if start is None:
            start = t
        if t - start >= IDLE_MIN_TICKS:
            out.append(hit(g, i, "idle_cash_lethal", r, extra={"idle_since": start, "hold_p_death": hold_pd(r),
                                                                "hold_leak": hold_leak(r)[0]}))
    return out


def check_eco_while_leaking(g: Game) -> list[dict[str, Any]]:
    out = []
    for i, r in enumerate(g.decs):
        d = dec(r)
        if d.get("kind") != "economy" or d.get("how") not in ECO_RULES:
            continue
        lk, src = hold_leak(r)
        if lk is None or lk <= ECO_LEAK_MAX:
            continue
        out.append(hit(g, i, "eco_while_leaking", r, extra={"cost": _f(d.get("cost")), "hold_leak": lk,
                                                             "leak_src": src, "hold_p_death": hold_pd(r)}))
    return out


def _tgt_towers(acts: Sequence[Any]) -> set[int]:
    out = set()
    for a in acts:
        a = a[1] if isinstance(a, (list, tuple)) else a
        n = str((a or {}).get("type"))
        if (n == "SetTargeting" or (n == "TowerCommand" and str(a.get("command")) == "flight_path")) \
                and a.get("tower_id") is not None:
            out.add(int(a["tower_id"]))
    return out


def _refusal(r: Mapping[str, Any], row: Mapping[str, Any], hold: Mapping[str, Any], max_stale: int | None,
             targeted: Mapping[int, int] | None = None, acted: Mapping[str, int] | None = None) -> list[str]:
    """Why ``rules.decide`` could not take a passing row, as far as the log tells (``targeted``: tower -> the round
    of the last targeting change chosen; ``acted``: row key -> the tick it was last chosen)."""
    why = []
    d = dec(r)
    cash = _f(r.get("cash"), 0.0) or 0.0
    t = int(r["tick"])
    if row.get("refused"):
        why.append("refused by the lab")
    if targeted is not None:
        rnd = int(r.get("round") or 0)
        hit_t = [tid for tid in _tgt_towers(_spec_actions(row)) if targeted.get(tid) == rnd]
        if hit_t:
            why.append(f"targeting once a tower a round (towers {hit_t})")
    if acted is not None and str(row.get("key")) in acted and t - acted[str(row.get("key"))] < CHURN_TICKS:
        why.append(f"churn (chosen at t{acted[str(row.get('key'))]})")
    if row.get("answer_kind") == "economy":
        why.append("economy row (not defensive)")
    hb = _f(hold.get("base_tick"))
    if hb is not None and (_f(row.get("base_tick"), hb) or 0) < hb:
        why.append("older root than the hold (B8)")
    if max_stale is not None and int(r["tick"]) - int(_f(row.get("base_tick"), r["tick"]) or 0) > max_stale:
        why.append(f"stale (> {max_stale} ticks)")
    sold = _sell_ids(row)
    if sold:
        eco = _eco_ids(r)
        bad = [t for t in sold if t not in eco]
        if bad:
            why.append(f"sells defence tower(s) {bad} (emergency_sells_ok)")
    cost = _f(row.get("cost"), 0.0) or 0.0
    have = cash + _sell_proceeds(row)
    if cost > have + 1e-6:
        why.append(f"unaffordable by ${cost - have:,.0f}")
    if row.get("answer_kind") == "power" or row.get("power"):
        fl = [f for f in d.get("flags") or () if str(f).startswith("r8_")]
        why.append("power" + (f" ({', '.join(fl)})" if fl else ""))
    if not why and int(_f(p1(r).get("leak_dropped"), 0) or 0) > 0:
        why.append(f"maybe min_leak_drop (leak_dropped {int(p1(r)['leak_dropped'])})")
    return why or ["unknown (not in the log)"]


def check_passing_row_not_bought(g: Game) -> list[dict[str, Any]]:
    out = []
    max_stale = (g.header.get("labs") or {}).get("max_staleness_ticks")
    targeted: dict[int, int] = {}
    acted: dict[str, int] = {}
    for i, r in enumerate(g.decs):
        d = dec(r)
        try:
            if hold_passes(r) is False:
                _passing_row_hit(g, i, r, d, out, max_stale, targeted, acted)
        finally:
            if d.get("kind") not in (None, "hold"):
                ck = chosen_key(d)
                if ck is not None and d.get("how") not in TWICE_SKIP_RULES:
                    acted[str(ck)] = int(r["tick"])
                for tid in _tgt_towers(d.get("actions") or []):
                    targeted[tid] = int(r.get("round") or 0)
    return out


def _passing_row_hit(g: Game, i: int, r: Mapping[str, Any], d: Mapping[str, Any], out: list, max_stale: Any,
                     targeted: Mapping[int, int], acted: Mapping[str, int]) -> None:
    """One decision of :func:`check_passing_row_not_bought` (the hold fails)."""
    falling = bool(p1(r).get("lives_falling"))
    floor = floor_of(r)
    hold = r.get("hold") or {}
    passing = [x for x in answers(r) if x.get("key") != "hold" and x.get("answer_kind") != "economy"
               and row_pd(x, falling) <= floor + EPS]  # economy rows are no answers (``rules.decide``'s defensive)
    if not passing:
        return
    ck = chosen_key(d)
    if ck is not None and any(str(x.get("key")) in str(ck) for x in passing):
        return  # the chosen row is (or holds) a passing row
    rows = sorted(passing, key=lambda x: (_f(x.get("cost"), 0.0), str(x.get("key"))))
    info = [{"key": x.get("key"), "kind": x.get("answer_kind"), "pd": round(row_pd(x, falling), 4),
             "cost": _f(x.get("cost")), "why": _refusal(r, x, hold, max_stale, targeted, acted)} for x in rows]
    cats = sorted({_why_cat(w) for x in info for w in x["why"]})
    out.append(hit(g, i, "passing_row_not_bought", r, partial=LOGGED_ROWS_NOTE, extra={
        "hold_p_death": hold_pd(r), "chosen": d.get("id"), "passing_rows": len(passing), "why_cats": cats,
        "rows": info[:5]}))


def _why_cat(w: str) -> str:
    """A refusal's class (the text before its details)."""
    for k in ("refused by the lab", "economy row", "older root", "stale", "sells defence tower", "unaffordable",
              "power", "maybe min_leak_drop", "targeting once", "churn", "unknown"):
        if w.startswith(k):
            return k
    return w


def _buys(d: Mapping[str, Any]) -> list[tuple[int, dict[str, Any]]]:
    return [(int(o), dict(a)) for o, a in d.get("actions") or [] if (a or {}).get("type") in ("PlaceTower",
                                                                                               "UpgradeTower")]


def check_sale_without_purchase(g: Game) -> list[dict[str, Any]]:
    acts = g.actions
    out = []
    for i, r in enumerate(g.decs):
        d = dec(r)
        sold = [int(t) for t in d.get("sells") or ()]
        if not sold:
            continue
        buys = _buys(d)
        if not buys:
            continue
        t = int(r["tick"])
        if acts is None:
            out.append(hit(g, i, "sale_without_purchase", r, partial="no game row: action results missing",
                           extra={"sells": sold}))
            continue
        offs = [int(o) for o, a in d.get("actions") or [] if (a or {}).get("type") == "SellTower"]
        sale = None
        for tid in sold:
            sale = _landed(acts, "SellTower", t, t + max(offs or [0]) + SALE_FIND_TICKS,
                           lambda a, tid=tid: a[3] == tid, accept_unknown=False)
            if sale is not None:
                break
        if sale is None:
            continue
        ts = int(sale[0])
        if g.end_tick is not None and g.end_tick < ts + SALE_BUY_TICKS:
            continue  # the game ended inside the window
        new_type = next((a.get("tower") for _o, a in buys if a.get("type") == "PlaceTower"), None)
        missing = []
        used: set[int] = set()  # a landed action matches one purchase step only (a chain has two of one path)
        for _o, a in buys:
            if a.get("type") == "PlaceTower":
                got = _landed(acts, "PlaceTower", ts - 5, ts + SALE_BUY_TICKS, lambda x, a=a: id(x) not in used
                              and x[2] == a.get("tower")
                              and abs((_f(x[3], 0) or 0) - (_f(a.get("x"), 0) or 0)) < 1.0
                              and abs((_f(x[4], 0) or 0) - (_f(a.get("y"), 0) or 0)) < 1.0)
            else:
                tid = int(a.get("tower_id") if a.get("tower_id") is not None else -1)
                if tid >= 0:
                    got = _landed(acts, "UpgradeTower", ts - 5, ts + SALE_BUY_TICKS,
                                  lambda x, a=a, tid=tid: id(x) not in used and x[3] == tid
                                  and x[4] == a.get("path"))
                else:
                    got = _landed(acts, "UpgradeTower", ts - 5, ts + SALE_BUY_TICKS,
                                  lambda x, a=a: id(x) not in used and x[2] == new_type and x[4] == a.get("path"))
            if got is not None:
                used.add(id(got))
            if got is None:
                missing.append(a.get("type") + (f" {a.get('tower')}" if a.get("tower") else
                                                f" #{a.get('tower_id')} path {a.get('path')}"))
        if missing:
            out.append(hit(g, i, "sale_without_purchase", r, extra={"sale_tick": ts, "sold": sold,
                                                                     "missing": missing, "buys": len(buys)}))
    return out


def check_row_chosen_twice(g: Game) -> list[dict[str, Any]]:
    out = []
    last: dict[str, tuple[int, int]] = {}
    for i, r in enumerate(g.decs):
        d = dec(r)
        if d.get("kind") in (None, "hold") or d.get("how") in TWICE_SKIP_RULES:
            continue
        k = str(d.get("id"))
        t = int(r["tick"])
        if k in last and t - last[k][0] <= TWICE_TICKS:
            first = g.decs[last[k][1]]
            out.append(hit(g, i, "row_chosen_twice", r, extra={
                "first_tick": last[k][0], "gap": t - last[k][0], "sells_first": dec(first).get("sells"),
                "sells_now": d.get("sells")}))
        last[k] = (t, i)
    return out


def check_bought_row_no_gain(g: Game) -> list[dict[str, Any]]:
    out = []
    for i, r in enumerate(g.decs):
        d = dec(r)
        if d.get("kind") != "answer" or d.get("how") in ("r0",):
            continue
        ck = str(chosen_key(d) or "")
        base = ck.split("withdraw|", 1)[-1]
        falling = bool(p1(r).get("lives_falling"))
        row = next((x for x in answers(r) if x.get("key") in (ck, base)), None)
        hpd = hold_pd(r)
        m = _LEAK_RE.search(str(d.get("reason") or ""))
        rleak = hleak = None
        partial = None
        if m:
            rleak, hleak = float(m.group(1)), float(m.group(2))
        elif row is not None:
            rleak = _f(row.get("e_lives_lost"))
            hleak = _f((r.get("hold") or {}).get("e_lives_lost"))
            partial = "leak from e_lives_lost (capped): the reason carries no expected leak"
        if row is not None:
            rpd = row_pd(row, falling)
        else:
            pm = re.search(re.escape(base) + r" P\(death\) ([0-9.]+)", str(d.get("reason") or ""))
            rpd = float(pm.group(1)) if pm else None
        if rpd is None or hpd is None or rleak is None or hleak is None:
            out.append(hit(g, i, "bought_row_no_gain", r, partial="row not in the logged rows and no numbers in the "
                           "reason", extra={"unchecked": True}))
            continue
        if rpd < hpd - EPS or rleak < hleak - EPS:
            continue
        out.append(hit(g, i, "bought_row_no_gain", r, partial=partial, extra={
            "row_pd": rpd, "hold_pd": hpd, "row_leak": rleak, "hold_leak": hleak, "cost": _f(d.get("cost"))}))
    return out


def check_late_forecast(g: Game) -> list[dict[str, Any]]:
    out = []
    recs = [r for r in g.recs if (r.get("lives") or [None])[0] is not None]
    seen: set[int] = set()
    fails = [(int(r["tick"]), r) for r in g.decs if hold_passes(r) is False]
    ftick = [t for t, _ in fails]
    for j in range(1, len(recs)):
        prev, r = recs[j - 1], recs[j]
        rnd = int(r.get("round") or 0)
        if rnd in seen or int(r["lives"][0]) >= int(prev["lives"][0]):
            continue
        seen.add(rnd)
        T = int(r["tick"])
        # the round's loss from here to the first record of the next round (or the game's end)
        nxt = next((x for x in recs[j:] if int(x.get("round") or 0) > rnd), None)
        l_end = g.lives_at(int(nxt["tick"])) if nxt is not None else g.lives_at(g.end_tick or T)
        lost = int(prev["lives"][0]) - int(l_end if l_end is not None else r["lives"][0])
        if lost < LATE_MIN_ROUND_LOSS:
            continue
        k = bisect.bisect_left(ftick, T - LATE_LOOKBACK_TICKS)
        t_fail = ftick[k] if k < len(ftick) and ftick[k] <= T else None
        lead = None if t_fail is None else T - t_fail
        if lead is not None and lead >= LATE_LEAD_TICKS:
            continue
        out.append(hit(g, None, "late_forecast", r, tick=T, lives_lost=float(lost), extra={
            "first_loss_seen": T, "previous_record": int(prev["tick"]), "hold_first_failed": t_fail, "lead": lead,
            "round_lost": lost}))
    return out


def check_opening_step_with_tiers_owed(g: Game) -> list[dict[str, Any]]:
    acts = g.actions
    owed: list[dict[str, Any]] = []  # {from, type, place_tick, until}
    out = []
    for i, r in enumerate(g.decs):
        d = dec(r)
        t = int(r["tick"])
        if DEFERRED_FLAG in (d.get("flags") or ()):
            pl = next((a for _o, a in d.get("actions") or [] if (a or {}).get("type") == "PlaceTower"), None)
            if pl is not None:
                ent = {"from": t, "type": pl.get("tower"), "until": None, "key": d.get("id")}
                if acts is not None:
                    p = _landed(acts, "PlaceTower", t, t + SALE_FIND_TICKS, lambda x, pl=pl: x[2] == pl.get("tower")
                                and abs((_f(x[3], 0) or 0) - (_f(pl.get("x"), 0) or 0)) < 1.0
                                and abs((_f(x[4], 0) or 0) - (_f(pl.get("y"), 0) or 0)) < 1.0)
                    if p is None:
                        continue  # never placed: nothing owed
                    up = _landed(acts, "UpgradeTower", int(p[0]) + 1, 10 ** 9, lambda x, pl=pl: x[2] == pl.get("tower"))
                    ent["until"] = None if up is None else int(up[0])
                    ent["place_tick"] = int(p[0])
                owed.append(ent)
        if acts is None:  # partial: a later decision that upgrades anything settles what is owed
            if any((a or {}).get("type") == "UpgradeTower" for _o, a in d.get("actions") or []):
                for e in owed:
                    if e["until"] is None and e["from"] < t:
                        e["until"] = t
        if d.get("how") != "r0" or d.get("kind") == "hold" or (_f(d.get("cost"), 0.0) or 0.0) <= OPENING_MIN_COST:
            continue
        due = [e for e in owed if e["from"] < t and (e["until"] is None or e["until"] > t)]
        if due:
            out.append(hit(g, i, "opening_step_with_tiers_owed", r,
                           partial=None if acts is not None else "no game row: upgrades read from decisions",
                           extra={"owed": [{"key": e["key"], "from": e["from"], "until": e["until"]} for e in due],
                                  "cost": _f(d.get("cost"))}))
    return out


def check_cash_at_death(g: Game) -> list[dict[str, Any]]:
    if not g.died:
        return []
    cash = g.cash_end
    last = g.recs[-1] if g.recs else None
    if cash is None or cash < DEATH_MIN_CASH:
        return []
    h = hit(g, None, "cash_at_death", last, tick=g.end_tick, extra={
        "cash_end": cash, "last_record_cash": _f((last or {}).get("cash")), "death_round": g.death_round,
        "last_record_tick": (last or {}).get("tick"), "last_record_lives": ((last or {}).get("lives") or [None])[0]})
    h.update(lives=0, cash=cash, round=g.death_round)
    return [h]


@dataclass(frozen=True)
class Check:
    name: str
    desc: str
    fn: Callable[[Game], list[dict[str, Any]]]
    #: the field missing from the logs, when the check can only run in part
    partial: str | None = None
    #: hits are on decisions (lives attributed to the next non-hit decision)
    on_decisions: bool = True


CHECKS: tuple[Check, ...] = (
    Check("leak_while_passing", f"lives fell by >= {LEAK_MIN_LIVES} within {LEAK_WINDOW_TICKS} ticks after a decision "
          "whose hold passed", check_leak_while_passing),
    Check("idle_cash_lethal", f"hold fails, the core holds, cash >= ${IDLE_MIN_CASH:,.0f}, for >= {IDLE_MIN_TICKS} "
          "ticks running", check_idle_cash_lethal),
    Check("eco_while_leaking", f"an R4 farm buy or R5 eco send while the hold's expected leak > {ECO_LEAK_MAX:g} "
          "lives", check_eco_while_leaking),
    Check("passing_row_not_bought", "a row passing the floor was on the table while the hold failed and the core "
          "chose another or held", check_passing_row_not_bought,
          partial="only the 20 best-ranked rows logged; min_leak_drop / fork-count filters not logged per row"),
    Check("sale_without_purchase", f"a chosen row's sale landed and its purchase did not within {SALE_BUY_TICKS} "
          "ticks (game row action results)", check_sale_without_purchase),
    Check("row_chosen_twice", f"the same row chosen at two decisions within {TWICE_TICKS} ticks (R5 eco sends "
          "left out)", check_row_chosen_twice),
    Check("bought_row_no_gain", "a chosen answer whose P(death) and expected leak are not better than the hold's",
          check_bought_row_no_gain),
    Check("late_forecast", f"a round's first life lost < {LATE_LEAD_TICKS} ticks after (or before) the hold first "
          f"failed in the {LATE_LOOKBACK_TICKS} ticks before", check_late_forecast,
          partial="lives are seen at decision records only (first loss tick = first record showing it)",
          on_decisions=False),
    Check("opening_step_with_tiers_owed", "an R0 cash step while a chosen row's deferred tiers are not bought",
          check_opening_step_with_tiers_owed),
    Check("cash_at_death", f"the game ended in death with cash >= ${DEATH_MIN_CASH:,.0f}", check_cash_at_death,
          on_decisions=False),
)
#: left out (see the module docstring)
LEFT_OUT = {"seat_vs_recorded_pro": "as a check (defence value and farm count of the recorded pro in the bot's seat per "
                                    "tick); the bot against that pro's record at each round start (lives, cash, "
                                    "income) is a table of `tools/scan.py --logs` (D2)"}


def attribute(g: Game, hits: list[dict[str, Any]], check: Check) -> None:
    """Lives lost from each hit to the next decision that does not hit ``check`` (the game's end when none); runs of
    consecutive hit decisions get one id, and the run's lives are its first hit's."""
    if not check.on_decisions:
        for n, h in enumerate(hits):
            h["run"] = n
            h["run_first"] = True
        return
    hit_idx = sorted({int(h["idx"]) for h in hits if h.get("idx") is not None})
    s = set(hit_idx)
    run_of: dict[int, int] = {}
    nxt_non: dict[int, int | None] = {}
    run = -1
    prev = None
    for i in hit_idx:
        if prev is None or i != prev + 1:
            run += 1
        run_of[i] = run
        prev = i
    for i in hit_idx:
        j = i + 1
        while j in s:
            j += 1
        nxt_non[i] = j if j < len(g.decs) else None
    first_of_run: set[int] = set()
    seen_runs: set[int] = set()
    for i in hit_idx:
        if run_of[i] not in seen_runs:
            seen_runs.add(run_of[i])
            first_of_run.add(i)
    for h in hits:
        i = h.get("idx")
        if i is None:
            h["run"], h["run_first"] = None, False
            continue
        t0 = int(g.decs[i]["tick"])
        j = nxt_non[i]
        t1 = int(g.decs[j]["tick"]) if j is not None else int(g.end_tick if g.end_tick is not None else t0)
        a, b = g.lives_at(t0), g.lives_at(t1)
        h["lives_lost"] = None if a is None or b is None else max(0, a - b)
        h["until_tick"] = t1
        h["run"] = run_of[i]
        h["run_first"] = i in first_of_run


def scan_game(g: Game) -> list[dict[str, Any]]:
    out = []
    for c in CHECKS:
        hs = c.fn(g)
        attribute(g, hs, c)
        out.extend(hs)
    return out


# ---- the version ----
def log_paths(league: Path, version: str, fixture: str | None = None, logs_dir: Path | None = None) -> list[Path]:
    """The decision logs of ``version``: ``<league>/logs/<version>/<version>__*.jsonl*``, or with ``logs_dir`` every
    ``*.jsonl*`` directly in that folder (a ladder folder ``ladder/<version>/<loadout>/r<K>/``)."""
    if logs_dir is not None:
        d = Path(logs_dir)
        ps = sorted(p for p in d.glob("*.jsonl*") if p.is_file()) if d.is_dir() else []
    else:
        d = league / "logs" / version
        ps = sorted(p for p in d.glob(f"{version}__*.jsonl*")) if d.is_dir() else []
    if fixture:
        ps = [p for p in ps if fixture_of(p, version)[0] == fixture]
    return ps


def scan_version(league: Path, version: str, fixture: str | None = None,
                 only: set[str] | None = None, logs_dir: Path | None = None,
                 max_round: int | None = None) -> tuple[list[Game], list[dict[str, Any]]]:
    rows_by_tier: dict[str, list[dict[str, Any]]] = {}
    games, hits = [], []
    for p in log_paths(league, version, fixture, logs_dir):
        g = load_game(p, version, rows_by_tier, league, max_round)
        if only is not None and g.label not in only:
            continue
        games.append(g)
        for h in scan_game(g):
            h["version"] = version
            hits.append(h)
    return games, hits


def totals(hits: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """Per check: games hit, hits, lives attributed (runs counted once), examples (the runs that cost most)."""
    out: dict[str, dict[str, Any]] = {}
    for c in CHECKS:
        hs = [h for h in hits if h["check"] == c.name and not (h.get("extra") or {}).get("unchecked")]
        firsts = [h for h in hs if h.get("run_first")]
        lives = sum(float(h.get("lives_lost") or 0.0) for h in firsts)
        ex = sorted(firsts, key=lambda h: (-(h.get("lives_lost") or 0.0), h["game"], h["tick"]))
        seen_g: list[str] = []
        picks = []
        for h in ex:  # three examples from different games where possible
            if h["game"] in seen_g:
                continue
            seen_g.append(h["game"])
            picks.append(f"{h['game']}@t{h['tick']}")
            if len(picks) == 3:
                break
        out[c.name] = {"games": len({h["game"] for h in hs}), "hits": len(hs), "runs": len(firsts),
                       "lives": round(lives, 1), "examples": picks,
                       "unchecked": sum(1 for h in hits if h["check"] == c.name
                                        and (h.get("extra") or {}).get("unchecked"))}
    return out


def ranked(tot: Mapping[str, Mapping[str, Any]]) -> list[str]:
    return sorted(tot, key=lambda k: (-tot[k]["lives"], -tot[k]["hits"], k))


def ranked_table(tot: Mapping[str, Mapping[str, Any]]) -> list[str]:
    lines = ["| check | games hit | hits | runs | lives lost attributed | examples |", "|---|---|---|---|---|---|"]
    status = {c.name: c.partial for c in CHECKS}
    for k in ranked(tot):
        t = tot[k]
        name = k + (" (partial)" if status.get(k) else "")
        lines.append(f"| {name} | {t['games']} | {t['hits']} | {t['runs']} | {t['lives']:g} | "
                     f"{', '.join(t['examples'])} |")
    return lines


def why_breakdown(hits: Sequence[Mapping[str, Any]]) -> str:
    c: dict[str, int] = {}
    for h in hits:
        if h["check"] == "passing_row_not_bought":
            for k in (h.get("extra") or {}).get("why_cats") or ():
                c[k] = c.get(k, 0) + 1
    return ", ".join(f"{k} {n}" for k, n in sorted(c.items(), key=lambda x: (-x[1], x[0]))) or "none"


def write_out(out: Path, version: str, games: Sequence[Game], hits: Sequence[Mapping[str, Any]]) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "games.jsonl", "w", encoding="utf-8") as fh:
        for h in hits:
            fh.write(json.dumps(h, sort_keys=True, default=str) + "\n")
    tot = totals(hits)
    md = [f"# Scan of `{version}`", "",
          f"{len(games)} logged games, {len(hits)} hits. Written by `tools/scan.py` "
          "(`bloonsim/league/scan.py`); one line per hit in `games.jsonl`.", "",
          "Lives lost attributed: from a hit to the next decision that does not hit the same check; consecutive hits "
          "form a run, counted once. `late_forecast`: the round's lives from its first loss on. `cash_at_death`: no "
          "lives.", "", "## Ranked over all games", ""]
    md += ranked_table(tot)
    md += ["", "`passing_row_not_bought`, hits by the refusals the log shows for the passing rows (a hit counts once "
           "under each class among its rows): " + why_breakdown(hits) + ".", "", "## Checks", ""]
    for c in CHECKS:
        md.append(f"- `{c.name}`: {c.desc}." + (f" **Partial**: {c.partial}." if c.partial else ""))
    for k, v in LEFT_OUT.items():
        md.append(f"- `{k}`: **left out**: {v}.")
    unc = {k: t["unchecked"] for k, t in tot.items() if t["unchecked"]}
    if unc:
        md.append(f"- Decisions a check could not read (not counted as hits): {unc}.")
    md += ["", "## Per game", ""]
    by_game: dict[str, list[Mapping[str, Any]]] = {}
    for h in hits:
        by_game.setdefault(h["game"], []).append(h)
    for g in sorted(games, key=lambda g: g.label):
        hs = [h for h in by_game.get(g.label, []) if not (h.get("extra") or {}).get("unchecked")]
        md.append(f"### {g.label}: {g.outcome}" + ("" if g.died is not True else f", cash at the end "
                                                                                    f"${g.cash_end or 0:,.0f}"))
        md.append("")
        if not hs:
            md += ["no hits", ""]
            continue
        md += ["| check | hits | runs | lives | first ticks |", "|---|---|---|---|---|"]
        for c in CHECKS:
            ch = [h for h in hs if h["check"] == c.name]
            if not ch:
                continue
            firsts = [h for h in ch if h.get("run_first")]
            lv = sum(float(h.get("lives_lost") or 0.0) for h in firsts)
            ticks = ", ".join(f"t{h['tick']}" for h in firsts[:4])
            md.append(f"| {c.name} | {len(ch)} | {len(firsts)} | {lv:g} | {ticks} |")
        md.append("")
    (out / "SCAN.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return tot


def around(g: Game, tick: int, window: int, *, lines: bool = False, top: int = 12,
           full_keys: Sequence[str] = ()) -> list[str]:
    """The decisions and the game row's submitted actions of ``g`` within ``window`` ticks of ``tick`` (for reading
    a hit by hand). ``lines``: after each decision, the line table it was made on (``line_table``)."""
    lo, hi = int(tick) - int(window), int(tick) + int(window)
    ev: list[tuple[int, int, str, list[str]]] = []
    for r in g.recs:
        t = int(r.get("tick") or 0)
        if not lo <= t <= hi:
            continue
        d = dec(r)
        lk = hold_leak(r)[0]
        fl = [str(f) for f in d.get("flags") or () if str(f).startswith(("lines_", "acted_before"))]
        ev.append((t, 0, f"t{t} r{r.get('round')} ${_f(r.get('cash'), 0):,.0f} lives {(r.get('lives') or [None])[0]} "
                         f"| {d.get('id', 'HELD: ' + str(r.get('held_back')))} ({d.get('how')}) | hold P(death) "
                         f"{hold_pd(r)} passes {hold_passes(r)} leak {lk} | cost {d.get('cost')} sells "
                         f"{d.get('sells')}" + (f" | flags {' '.join(fl)}" if fl else ""),
                   line_table(r, top, full_keys) if lines else []))
    for a in g.actions or []:
        if lo <= int(a[0]) <= hi:
            ev.append((int(a[0]), 1, f"    action t{a[0]} {a[1]} {a[2]} {a[3]} {a[4]} ok={a[5] if len(a) > 5 else '?'}",
                       []))
    out: list[str] = []
    for _t, _k, s, extra in sorted(ev, key=lambda e: (e[0], e[1], e[2])):
        out.append(s)
        out += extra
    return out


LINE_WAIT_KEY = "line:wait"  # = bloonsim.decision_core.options.WAIT_KEY (not imported: the scan reads logs only)


def _short(x: Any, n_list: int = 12, n_str: int = 300) -> Any:
    """``x`` with every list longer than ``n_list`` cut to its first ``n_list`` items plus a count, every string
    longer than ``n_str`` cut to ``n_str`` characters."""
    if isinstance(x, Mapping):
        return {str(k): _short(v, n_list, n_str) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        if len(x) > n_list:
            return [_short(v, n_list, n_str) for v in x[:n_list]] + [f"... {len(x) - n_list} more ({len(x)} items)"]
        return [_short(v, n_list, n_str) for v in x]
    if isinstance(x, str) and len(x) > n_str:
        return x[:n_str] + f"... ({len(x)} chars)"
    return x


def _cell(x: Any) -> str:
    if x is None:
        return "-"
    if isinstance(x, bool):
        return "T" if x else "F"
    if isinstance(x, float):
        return f"{x:,.2f}" if abs(x) < 1e6 else f"{x:,.0f}"
    return str(x)


def line_table(r: Mapping[str, Any], top: int = 12, full_keys: Sequence[str] = ()) -> list[str]:
    """The line table a decision record was made on (``p1["lines"]``, ``rules.py`` ``_lines``): a header, the
    ``values`` rows (at most ``top`` in stored order, always with the wait row and the chosen row) and, when the
    record carries ``rows_full``, the full rows of wait, the chosen line and ``full_keys``."""
    info = p1(r).get("lines")
    pad = "    "
    if not isinstance(info, Mapping):
        return [pad + "no line table"]
    chosen = info.get("chosen")
    head = (f"{pad}lines: root t{info.get('root')} rows {info.get('rows')} options {info.get('options')} unread "
            f"{info.get('unread')} wait_value {info.get('wait_value')} chosen {chosen} chosen_value "
            f"{info.get('chosen_value')} first_cost {info.get('first_cost')} saving {info.get('saving')}")
    for k in ("typed_mix", "stage3", "reading", "depth", "stage3_state", "stage3_reading"):
        if info.get(k) is not None:
            head += f" {k} " + json.dumps(info[k], separators=(",", ":"), sort_keys=True, default=str)
    sr = info.get("search")
    if isinstance(sr, Mapping) and sr.get("stage3_n") is not None:
        head += f" stage3_n {sr.get('stage3_n')}"
    out = [head]
    vals = [v for v in info.get("values") or () if isinstance(v, Mapping)]
    if vals:
        wv = next((_f(v.get("V")) for v in vals if v.get("key") == LINE_WAIT_KEY), None)
        if wv is None:
            wv = _f(info.get("wait_value"))
        keep = [i for i, v in enumerate(vals) if i < int(top) or v.get("key") in (LINE_WAIT_KEY, chosen)]
        cols = ["key", "cost", "V", "V-wait", "adv", "s3", "t2_how", "V_near", "lives_lost", "e_lives_lost", "dead", "dead_w",
                "allowed", "end_round", "funding"]
        rows = []
        for i in keep:
            v = vals[i]
            vv = _f(v.get("V"))
            mark = "*" if v.get("key") == chosen else ("=" if v.get("key") == LINE_WAIT_KEY else " ")
            rows.append([mark + str(v.get("key")), _cell(v.get("cost")), _cell(vv),
                         _cell(None if vv is None or wv is None else round(vv - wv, 2)), _cell(v.get("adv")),
                         _cell(v.get("s3")), _cell(v.get("t2_how")), _cell(v.get("V_near")),
                         _cell(v.get("lives_lost")), _cell(v.get("e_lives_lost")), _cell(v.get("dead")),
                         _cell(v.get("dead_w")), _cell(v.get("allowed")), _cell(v.get("end_round")),
                         _cell(v.get("funding"))])
        w = [max(len(c), *(len(row[j]) for row in rows)) for j, c in enumerate(cols)]
        out.append(pad + "  ".join((" " + c).ljust(w[0]) if j == 0 else c.rjust(w[j]) for j, c in enumerate(cols)))
        for row in rows:
            out.append(pad + "  ".join(c.ljust(w[0]) if j == 0 else c.rjust(w[j]) for j, c in enumerate(row)))
        if len(keep) < len(vals):
            out.append(f"{pad}({len(vals) - len(keep)} more rows; * chosen, = wait)")
        else:
            out.append(f"{pad}(* chosen, = wait)")
    else:
        out.append(pad + "no values")
    full = info.get("rows_full")
    if full:
        want = [LINE_WAIT_KEY] + ([chosen] if chosen and chosen != LINE_WAIT_KEY else [])
        want += [k for k in full_keys if k not in want]
        for k in want:
            got = [x for x in full if isinstance(x, Mapping) and x.get("key") == k]
            if not got:
                out.append(f"{pad}full row {k}: not in this record's rows_full ({len(full)} rows)")
                continue
            for x in got:
                out.append(f"{pad}full row {k} (stage {x.get('stage')}):")
                txt = json.dumps(_short(x), indent=2, sort_keys=True, default=str)
                out += [pad + "  " + s for s in txt.splitlines()]
    return out


def compare(league: Path, v1: str, v2: str) -> tuple[list[str], set[str]]:
    """Class totals of two versions on the logged games both have."""
    g1 = {fixture_of(p, v1)[0] + ("" if fixture_of(p, v1)[1] == "fast" else ":" + fixture_of(p, v1)[1])
          for p in log_paths(league, v1)}
    g2 = {fixture_of(p, v2)[0] + ("" if fixture_of(p, v2)[1] == "fast" else ":" + fixture_of(p, v2)[1])
          for p in log_paths(league, v2)}
    common = g1 & g2
    _, h1 = scan_version(league, v1, only=common)
    _, h2 = scan_version(league, v2, only=common)
    t1, t2 = totals(h1), totals(h2)
    lines = [f"Compare on {len(common)} logged games both versions have.", "",
             f"| check | {v1} games / hits / lives | {v2} games / hits / lives |", "|---|---|---|"]
    for k in ranked(t1):
        a, b = t1[k], t2[k]
        lines.append(f"| {k} | {a['games']} / {a['hits']} / {a['lives']:g} | {b['games']} / {b['hits']} / "
                     f"{b['lives']:g} |")
    return lines, common


__all__ = ["CHECKS", "Check", "Game", "LEFT_OUT", "compare", "load_game", "log_paths", "ranked_table", "scan_game",
           "scan_version", "totals", "write_out"]
