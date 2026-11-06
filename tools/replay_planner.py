"""The v2 planner's replay proof (docs/decision/OVERHAUL_V2_SPEC_2026-11-05.md §6; the orchestrator's INTERFACES §2).

For a live session (``game_data/live_sessions/<session>``: ``dec.jsonl.gz``, ``act.jsonl``,
``traces/validation/*.btrace``) the real positions at the old bot's decision ticks are rebuilt from the trace
(``trace.position.positions_at``, chunks of at most 50 ticks), the v2 planner (``plan.planner.Planner.step``) runs on
each one with a :class:`bloonsim.decision.plan.types.PlanContext` built from the position and the decision record,
and the result is written next to the session as ``replay_planner.md`` (and printed):

| tick | r | cash | lives | real action | planner choice | V choice / V hold | worst-branch lives (planner / hold) | H |
forks | invariants refused |

The head carries the session, the OLD bot's line source (the header's ``compute.base``: "meta" = the hand-built
strategy the old bot followed; the planner's own ``line_source`` is the pro line of the loadout or none), the
decisions replayed, forks, wall p50 / p90 per decision, the cache hit rate, the planner's refusals per rule, and
the invariant proof: the old bot's real non-farm placements (from ``act.jsonl``, joined to the decision that issued
them) checked by ``invariants.check`` against the planner's evaluations at that tick, per rule, plus any violation
of the planner's own choice (must be zero, inv.f above all).

    python tools/replay_planner.py --session e10_match21_ceramic [--ticks 9759,25741] [--budget 320] [--workers 8]
        [--out path.md] [--max-decisions N]

Context fields the record does not carry: ``profile`` None (the old log has no ResponseProfile row), ``free`` = cash
(no pending costs are replayed), ``behaviour`` None (the planner's defaults). ``kill_plans``: the record's
``kill_scan`` best plan, looked up in our lattice at the row's cost (``rushes.lattice_for_state``, as
``tools/replay_decisions._b3_plan``), else rebuilt from the think's fork record (``tools/kill_truth.plan_from_dict``
moved onto the decision tick, as ``kill_truth.best_plan_at``); verdict "kill" when the row's ``plan_verdict`` is
kill / robust, "fragile" otherwise. ``scan_trusted`` False when the record or an earlier one of the same round logs
the scan's ``distrust_dead`` line.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import statistics
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Iterator, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

#: positions_at chunk size (spec §6: chunks of 50 ticks, each under 60 s)
CHUNK = 50
#: a chunk slower than this halves the next chunk (the 60 s per-call cap with headroom for the planner)
CHUNK_WALL_S = 45.0
#: action kinds of act.jsonl that make a real candidate
_REAL_KINDS = ("PlaceTower", "SellTower", "UpgradeTower", "SetTargeting")


def sessions_dir() -> Path:
    """The git-ignored live sessions (a worktree under ``<main>/wt/`` reads the main checkout's copy)."""
    here = ROOT / "game_data" / "live_sessions"
    if here.is_dir():
        return here
    for parent in ROOT.parents:
        cand = parent / "game_data" / "live_sessions"
        if cand.is_dir():
            return cand
    return here


def _kill_truth() -> Any:
    """tools/kill_truth.py as a module (registered before it runs: its dataclasses look their module up)."""
    name = "_kill_truth_for_replay"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / "kill_truth.py")
    mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    sys.modules[name] = mod
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


# ------------------------------------------------------------------------------------------------------------------
# the session
# ------------------------------------------------------------------------------------------------------------------

@dataclass
class Session:
    name: str
    folder: Path
    trace: Path
    header: dict[str, Any]
    decisions: list[dict[str, Any]]
    forks: dict[tuple[str, str], dict[str, Any]]  # (query_id, plan key) -> question.plan
    acts: dict[int, list[dict[str, Any]]]  # decision tick -> act.jsonl rows (ok only)
    placed_at: dict[int, tuple[float, float, str]] = field(default_factory=dict)  # tower id -> (x, y, type)

    @property
    def map_name(self) -> str:
        m = (self.header.get("match") or {}).get("map")
        if m:
            return str(m)
        stem = self.trace.name.split("_Arena")[0]
        return "_".join(stem.split("_")[3:])

    @property
    def side(self) -> str:
        return str((self.header.get("match") or {}).get("map_side") or "")

    @property
    def old_base(self) -> str:
        return str((self.header.get("compute") or {}).get("base") or "")

    def by_tick(self) -> dict[int, dict[str, Any]]:
        out: dict[int, dict[str, Any]] = {}
        for d in self.decisions:
            out.setdefault(_tick(d), d)
        return out


def _tick(d: dict[str, Any]) -> int:
    return int((d.get("state") or {}).get("tick", -1))


def _act_tick(r: dict[str, Any]) -> int:
    did = str(r.get("decision_id") or "")
    if did.startswith("t") and did[1:].lstrip("-").isdigit():
        return int(did[1:])
    return int(r.get("tick") or -1)


def load_session(name: str) -> Session:
    from bloonsim.decision.declog import read_log

    folder = Path(name) if Path(name).is_dir() else sessions_dir() / name
    traces = sorted((folder / "traces" / "validation").glob("*.btrace"))
    if not traces:
        raise FileNotFoundError(f"{folder}: no traces/validation/*.btrace")
    recs = read_log(folder / "dec.jsonl.gz")
    header = next((r for r in recs if r.get("type") == "header"), {})
    decs = [r for r in recs if r.get("type") == "decision"]
    forks: dict[tuple[str, str], dict[str, Any]] = {}
    for r in recs:
        if r.get("type") != "fork":
            continue
        p = (r.get("question") or {}).get("plan") or {}
        if p.get("key"):
            forks.setdefault((str((r.get("ids") or {}).get("query_id")), str(p["key"])), p)
    acts: dict[int, list[dict[str, Any]]] = {}
    placed: dict[int, tuple[float, float, str]] = {}
    ap = folder / "act.jsonl"
    if ap.is_file():
        for line in ap.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            if not r.get("ok") or r.get("kind") not in _REAL_KINDS:
                continue
            acts.setdefault(_act_tick(r), []).append(r)
            eff = r.get("effect") or {}
            if r.get("kind") == "PlaceTower" and eff.get("tower_id") is not None:
                placed[int(eff["tower_id"])] = (float(eff.get("x", 0.0)), float(eff.get("y", 0.0)),
                                                str(eff.get("type") or ""))
    return Session(name=folder.name, folder=folder, trace=traces[0], header=header, decisions=decs, forks=forks,
                   acts=acts, placed_at=placed)


# ------------------------------------------------------------------------------------------------------------------
# the real actions
# ------------------------------------------------------------------------------------------------------------------

_ARG = re.compile(r"(\w+)=('(?:[^']*)'|\"(?:[^\"]*)\"|[^,()]+)")


def parse_action(text: str) -> Any:
    """``PlaceTower(tower='X', x=1.0, y=2.0)`` (act.jsonl's repr) -> the ``bloonsim.match.actions`` action; None for
    a kind outside :data:`_REAL_KINDS`."""
    from bloonsim.match import actions as A

    m = re.match(r"\s*(\w+)\((.*)\)\s*$", str(text))
    if not m or m.group(1) not in _REAL_KINDS:
        return None
    kw: dict[str, Any] = {}
    for k, v in _ARG.findall(m.group(2)):
        v = v.strip()
        if v[:1] in ("'", '"'):
            kw[k] = v[1:-1]
        elif v == "None":
            kw[k] = None
        else:
            try:
                kw[k] = int(v)
            except ValueError:
                kw[k] = float(v)
    kind = m.group(1)
    if kind == "PlaceTower":
        return A.PlaceTower(tower=str(kw["tower"]), x=float(kw["x"]), y=float(kw["y"]))
    if kind == "SellTower":
        return A.SellTower(tower_id=int(kw["tower_id"]))
    if kind == "UpgradeTower":
        return A.UpgradeTower(tower_id=int(kw["tower_id"]), path=int(kw["path"]))
    return A.SetTargeting(tower_id=int(kw["tower_id"]), mode=str(kw["mode"]))


def real_action_text(d: dict[str, Any]) -> str:
    """The record's emitted choices (kind key $cost), ``-`` when nothing was emitted."""
    em = (d.get("choices") or {}).get("emitted") or []
    if not em:
        return "-"
    return "; ".join(f"{c.get('kind')} {c.get('key')} ${float(c.get('cost') or 0):.0f}" for c in em)


def _eco_types() -> tuple[str, ...]:
    from bloonsim.decision.reactions import ECO_TOWERS

    return tuple(ECO_TOWERS)


def real_candidates(sess: Session, churn: int) -> dict[int, Any]:
    """Decision tick -> the Candidate of the old bot's real purchase there when it holds a non-farm placement: the
    act.jsonl rows of that decision (sells, placements, tiers, targeting), plus the placement a sell-and-place
    choice (``fix:sell:<id>+new:<T>`` / ``+plan:<n>``) issued later under the same key within ``churn`` ticks (the
    placement then counts at the first decision, once)."""
    from bloonsim.decision.plan.types import Candidate

    eco = _eco_types()
    keys_at: dict[int, list[str]] = {}
    for d in sess.decisions:
        keys_at.setdefault(_tick(d), []).extend(str(c.get("key")) for c in (d.get("choices") or {}).get("emitted") or [])
    by_tick = sess.by_tick()
    ticks = sorted(sess.acts)
    consumed: set[int] = set()
    out: dict[int, Any] = {}
    for t in ticks:
        if t in consumed:
            continue
        rows = [(0, r) for r in sess.acts[t]]
        kinds = {r.get("kind") for _, r in rows}
        if "SellTower" in kinds and "PlaceTower" not in kinds:
            for k in keys_at.get(t, ()):
                nxt = next((t2 for t2 in ticks if t < t2 <= t + churn and t2 not in consumed and k in keys_at.get(t2, ())
                            and any(r.get("kind") == "PlaceTower" for r in sess.acts[t2])), None)
                if nxt is not None:
                    rows += [(nxt - t, r) for r in sess.acts[nxt] if r.get("kind") == "PlaceTower"]
                    consumed.add(nxt)
                    break
        acts: list[tuple[int, Any]] = []
        cost = sales = 0.0
        new_types: list[str] = []
        sold: list[int] = []
        ups: list[int] = []
        parts: list[str] = []
        for off, r in rows:
            a = parse_action(r.get("action", ""))
            if a is None:
                continue
            eff = r.get("effect") or {}
            k = type(a).__name__
            acts.append((int(off), a))
            if k == "PlaceTower":
                cost += float(eff.get("cost") or 0.0)
                if a.tower not in eco:
                    new_types.append(a.tower)
                parts.append(f"new:{a.tower}" if a.tower not in eco else "farm:place")
            elif k == "UpgradeTower":
                cost += float(eff.get("cost") or 0.0)
                ups.append(int(a.tower_id))
                parts.append(f"up:#{a.tower_id}.{a.path}")
            elif k == "SellTower":
                sales += float(eff.get("value") or 0.0)
                sold.append(int(a.tower_id))
                parts.append(f"sell:{a.tower_id}")
            else:
                parts.append(f"tgt:#{a.tower_id}->{a.mode}")
        if not new_types:
            continue
        acts.sort(key=lambda p: p[0])
        out[t] = Candidate(label="real:" + "+".join(parts), kind="compound" if sold else "new", actions=tuple(acts),
                           cost=cost, sales=sales, origin="real", new_types=tuple(new_types), sold_ids=tuple(sold),
                           upgraded_ids=tuple(ups), note=real_action_text(by_tick.get(t, {})))
    return out


def recent_sales(sess: Session, tick: int, window: int) -> tuple[tuple[int, str, float, float], ...]:
    """(tick sold, type, x, y) of our real sales before ``tick`` within ``window`` ticks (act.jsonl: the sale's
    event tick and type, the spot from the tower's own placement row)."""
    out = []
    for t, rows in sess.acts.items():
        if t >= tick:
            continue
        for r in rows:
            if r.get("kind") != "SellTower":
                continue
            eff = r.get("effect") or {}
            ts = int(eff.get("event_tick") or t)
            if not 0 <= tick - ts < window:
                continue
            tid = int(eff.get("tower_id") or -1)
            x, y, typ = sess.placed_at.get(tid, (None, None, ""))
            if x is None:
                continue
            out.append((ts, str(eff.get("type") or typ), float(x), float(y)))
    return tuple(sorted(out))


def scan_trusted(sess: Session, tick: int, rnd: int) -> bool:
    """False when the record at ``tick`` or an earlier one of the same round logs the scan's distrust_dead line."""
    for d in sess.decisions:
        t = _tick(d)
        if t > tick:
            break
        if int((d.get("state") or {}).get("round", -1)) != int(rnd):
            continue
        if any("distrust" in str(o) for o in d.get("orders") or ()):
            return False
    return True


def recorded_lost(sess: Session, tick: int, end: int) -> tuple[int, int]:
    """(our recorded lives lost from ``tick`` to the last decision record at or before ``end``, that record's tick):
    the live game's own lives (the decision log's ``state.me.lives``)."""
    lives0 = None
    last = (tick, None)
    for d in sess.decisions:
        t = _tick(d)
        lv = ((d.get("state") or {}).get("me") or {}).get("lives")
        if lv is None:
            continue
        if t <= tick:
            lives0 = int(lv)
        if t <= end:
            last = (t, int(lv))
    if lives0 is None or last[1] is None:
        return 0, tick
    return max(0, lives0 - int(last[1])), int(last[0])


# ------------------------------------------------------------------------------------------------------------------
# the context
# ------------------------------------------------------------------------------------------------------------------

def line_source(map_name: str, loadout: Sequence[str]) -> str:
    """``pro:<map>`` when ``plans/pro/<map>/`` has a line for the loadout, ``pro:_pool`` when ``_pool`` has one, else
    ``none`` (the key: the whole loadout, then the lobby's towers without the lottery copy, which comes last)."""
    from bloonsim.decision.loadouts import PLANS_PRO, loadout_key

    keys = [loadout_key(loadout)]
    if len(loadout) > 3:
        keys.append(loadout_key(loadout[:-1]))
    for k in keys:
        if (PLANS_PRO / map_name / f"{k}.json").is_file():
            return f"pro:{map_name}"
    for k in keys:
        if (PLANS_PRO / "_pool" / f"{k}.json").is_file():
            return "pro:_pool"
    return "none"


def kill_plan_of(sess: Session, pos: Any, d: dict[str, Any], notes: list[str]) -> tuple[tuple[Any, str], ...]:
    """The record's kill scan best plan as ((RushPlan, verdict),), empty when the row has no best."""
    from bloonsim.decision.rushes import lattice_for_state

    ks = d.get("kill_scan") or {}
    key = ks.get("best")
    if not key:
        return ()
    verdict = "kill" if str(ks.get("plan_verdict")) in ("kill", "robust") else "fragile"
    parts = str(key).split("|")
    sp = parts[1] if len(parts) > 1 else "human"
    o = pos.obs()
    cost = float(ks.get("cost") or 0.0)
    plan = None
    for cash in (cost, max(cost, float(o.me.cash or 0.0))):
        try:
            lat = lattice_for_state(pos.state, pos.player, pos.gd, cash=cash, income=float(o.me.income or 0.0),
                                    spacing_options=sp, order="pro")
            plan = next((p for p in lat.plans(400) if p.key == key), None)
        except Exception as e:  # noqa: BLE001 -- a lattice failure falls back to the fork record
            notes.append(f"kill_plans: lattice failed ({type(e).__name__}: {e})")
            plan = None
        if plan is not None:
            break
    if plan is None:
        q = f"kill@{ks.get('think')}" if ks.get("think") is not None else None
        pl = sess.forks.get((str(q), str(key))) if q else None
        if pl is None:
            pl = next((p for (qq, k), p in sess.forks.items() if k == key and qq.startswith("kill@")), None)
        if pl is not None:
            pl = dict(pl)
            t = int(pos.imported_tick)
            delta = t - int(pl.get("tick0") or t)
            pl["purchase_ticks"] = [int(x) + delta for x in pl.get("purchase_ticks") or ()]
            for k in ("boost_tick", "first_spawn_tick", "tick0"):
                if pl.get(k) is not None:
                    pl[k] = int(pl[k]) + delta
            try:
                plan = _kill_truth().plan_from_dict(pl)
                notes.append(f"kill_plans: {key} rebuilt from the fork record of {q}")
            except Exception as e:  # noqa: BLE001
                notes.append(f"kill_plans: {key} fork record unusable ({e})")
    if plan is None:
        notes.append(f"kill_plans: {key} not found (lattice at ${cost:.0f} nor fork records)")
        return ()
    return ((plan, verdict),)


def build_context(sess: Session, pos: Any, d: dict[str, Any], *, budget: int, executor: Any, churn: int) -> Any:
    from bloonsim.decision.plan.types import PlanContext

    o = pos.obs()
    notes: list[str] = ["profile: None (the old decision log carries no ResponseProfile row)"]
    loadout = tuple(o.me.loadout_towers or ())
    his = list(o.opponent.loadout_towers or ())
    for t in o.opponent_board.towers or ():
        if t.type_name not in his:
            his.append(t.type_name)
    tick = int(pos.imported_tick)
    rnd = int(o.round)
    ctx = PlanContext(state=pos.state, obs=o, me=int(pos.player), gd=pos.gd, tick=tick, round=rnd,
                      cash=float(o.me.cash or 0.0), free=float(o.me.cash or 0.0), income=float(o.me.income or 0.0),
                      behaviour=None, executor=executor, kill_plans=(), profile=None, loadout=loadout,
                      his_loadout=tuple(his), map_name=sess.map_name, side=sess.side,
                      line_source=line_source(sess.map_name, loadout),
                      recent_sales=recent_sales(sess, _tick(d), churn), budget_forks=int(budget),
                      scan_trusted=scan_trusted(sess, _tick(d), rnd), notes=notes)
    ctx.kill_plans = kill_plan_of(sess, pos, d, notes)
    return ctx


# ------------------------------------------------------------------------------------------------------------------
# the replay
# ------------------------------------------------------------------------------------------------------------------

def iter_positions(trace: Path, ticks: Sequence[int], chunk: int = CHUNK) -> Iterator[tuple[int, Any, float]]:
    """(tick, Position, chunk build seconds) in tick order, ``positions_at`` over chunks of ``<= chunk`` ticks; a
    chunk slower than :data:`CHUNK_WALL_S` halves the next one."""
    from bloonsim.trace.position import positions_at

    want = sorted({int(t) for t in ticks})
    i, n = 0, max(1, int(chunk))
    while i < len(want):
        part = want[i:i + n]
        t0 = time.perf_counter()
        ps = positions_at(trace, part)
        wall = time.perf_counter() - t0
        for t in part:
            yield t, ps[t], wall
        del ps
        i += len(part)
        if wall > CHUNK_WALL_S and n > 1:
            n = max(1, n // 2)


def _fmt_v(e: Any) -> str:
    return "-" if e is None else f"{float(e.V):.3f}"


def _lives(e: Any) -> str:
    if e is None:
        return "-"
    s = str(int(e.lives_worst))
    if e.dead_branches:
        s += " dead:" + ",".join(e.dead_branches)
    return s


def top_lines(dec: Any, n: int = 5) -> list[str]:
    """The planner's head line, its top ``n`` candidate lines, the choice and the refusals (the acceptance tests'
    failure message)."""
    lines = list(getattr(dec, "lines", ()) or ())
    cands = [x for x in lines if x.startswith("plan: cand")][:n]
    rest = [x for x in lines if not x.startswith("plan: cand")]
    if not cands:  # lines without the cand prefix: the evaluations themselves
        cands = [f"eval {e.candidate.label} ${e.candidate.cost:.0f} V {e.V:.3f} worst {e.lives_worst} "
                 f"lost {e.lives_lost_worst} dead {list(e.dead_branches)}" for e in (dec.evaluations or ())[:n]]
    return rest[:1] + cands + rest[1:]


def replay(session: str, ticks: Sequence[int] | None = None, budget: int = 320, workers: int = 8,
           max_decisions: int | None = None, chunk: int = CHUNK) -> list[dict[str, Any]]:
    """Run the planner at the session's decision ticks (all, or ``ticks``; the first ``max_decisions``). One row per
    decision: the table fields plus ``decision`` (the Decision), ``ctx`` (the PlanContext), ``real`` (the old bot's
    real placement Candidate or None), ``real_refusal`` (its Refusal against the planner's evaluations or None),
    ``own_violation`` (``invariants.check`` of the planner's own choice: must be None), ``engine`` (the
    ``engine: forecast dead, recorded <n> lost`` line when the hold branch reads dead, else ""), ``top`` (the
    planner's top lines), ``old_base``."""
    from bloonsim.decision.forkpool import shared_pool
    from bloonsim.decision.plan import invariants
    from bloonsim.decision.plan.horizon import timing_knobs
    from bloonsim.decision.plan.planner import Planner

    sess = load_session(session)
    by_tick = sess.by_tick()
    want = sorted(by_tick) if not ticks else sorted({int(t) for t in ticks})
    missing = [t for t in want if t not in by_tick]
    if missing:
        raise KeyError(f"{sess.name}: no decision record at ticks {missing}")
    if max_decisions:
        want = want[:int(max_decisions)]
    churn = int(timing_knobs(None)["churn_ticks"])
    reals = real_candidates(sess, churn)
    planner = Planner()
    pool = None
    rows: list[dict[str, Any]] = []
    for t, pos, build_s in iter_positions(sess.trace, want, chunk):
        if pool is None and workers:
            pool = shared_pool(int(workers), pos.gd)
        d = by_tick[t]
        ctx = build_context(sess, pos, d, budget=budget, executor=pool, churn=churn)
        t0 = time.perf_counter()
        dec = planner.step(ctx)
        wall = time.perf_counter() - t0
        evals = {e.candidate.label: e for e in dec.evaluations}
        hold = dec.hold
        chosen = dec.chosen
        own = invariants.check(ctx, chosen.candidate, evals, hold) if chosen is not None else None
        real = reals.get(t)
        real_ref = invariants.check(ctx, real, evals, hold) if real is not None else None
        engine = ""
        if hold is not None and hold.dead_branches:
            lost, end_t = recorded_lost(sess, t, int(dec.horizon))
            engine = (f"engine: forecast dead, recorded {lost} lost (t{t}..t{end_t}, hold dead in "
                      f"{','.join(hold.dead_branches)})")
        o = ctx.obs
        rows.append({
            "tick": t, "round": int(ctx.round), "cash": float(ctx.cash), "lives": o.me.lives,
            "real_action": real_action_text(d),
            "choice": "-" if chosen is None else f"{chosen.candidate.label} ${chosen.candidate.cost:.0f}",
            "choice_kind": None if chosen is None else chosen.candidate.kind,
            "V_choice": None if chosen is None else float(chosen.V), "V_hold": None if hold is None else float(hold.V),
            "lives_choice": _lives(chosen), "lives_hold": _lives(hold), "H": int(dec.horizon),
            "H_ticks": int(dec.horizon) - t, "forks": int(dec.forks),
            "refused": [f"{r.rule} {r.label}" for r in dec.refusals],
            "refusal_lines": [r.line for r in dec.refusals],
            "wall_s": wall, "planner_wall_s": float(dec.wall_s), "build_s": build_s, "cache_hits": int(dec.cache_hits),
            "n_evals": len(dec.evaluations), "line_source": ctx.line_source, "old_base": sess.old_base,
            "kill_plans": [(getattr(p, "key", str(p)), v) for p, v in ctx.kill_plans],
            "real": real, "real_refusal": real_ref, "own_violation": own, "engine": engine,
            "top": top_lines(dec), "notes": list(ctx.notes), "decision": dec, "ctx": ctx, "position": pos,
        })
    return rows


# ------------------------------------------------------------------------------------------------------------------
# the report
# ------------------------------------------------------------------------------------------------------------------

def _pct(xs: Sequence[float], q: float) -> float:
    if not xs:
        return 0.0
    s = sorted(xs)
    return s[min(len(s) - 1, int(round(q * (len(s) - 1))))]


def summary(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    walls = [float(r["wall_s"]) for r in rows]
    hits = sum(int(r["cache_hits"]) for r in rows)
    ev = sum(int(r["n_evals"]) for r in rows)
    reals = [r for r in rows if r["real"] is not None]
    return {
        "decisions": len(rows), "forks": sum(int(r["forks"]) for r in rows),
        "forks_max": max((int(r["forks"]) for r in rows), default=0),
        "over_budget": sum(1 for r in rows if int(r["forks"]) > int(r["ctx"].budget_forks)),
        "fork_errors": sum(1 for r in rows for x in r["decision"].lines if "fork error" in x),
        "wall_p50": statistics.median(walls) if walls else 0.0, "wall_p90": _pct(walls, 0.9),
        "cache_hit_rate": hits / ev if ev else 0.0,
        "refusals": dict(Counter(x.split(" ", 1)[0] for r in rows for x in r["refused"])),
        "real_placements": len(reals),
        "real_refused": dict(Counter(r["real_refusal"].rule for r in reals if r["real_refusal"] is not None)),
        "real_refused_n": sum(1 for r in reals if r["real_refusal"] is not None),
        "own_violations": dict(Counter(r["own_violation"].rule for r in rows if r["own_violation"] is not None)),
        "line_sources": dict(Counter(r["line_source"] for r in rows)),
        "engine_flags": sum(1 for r in rows if r["engine"]),
    }


def _cell(s: Any) -> str:
    return str(s).replace("|", "/").replace("\n", " ")


def format_report(session: str, rows: Sequence[dict[str, Any]], *, budget: int, workers: int) -> str:
    s = summary(rows)
    old = rows[0]["old_base"] if rows else ""
    out = [f"# Replay of the v2 planner: {session}", "",
           f"- session `{session}`; the OLD bot's line source (header compute.base): `{old or '?'}`; the planner's "
           f"line_source: {s['line_sources']}",
           f"- decisions replayed {s['decisions']}; forks total {s['forks']} (max {s['forks_max']} per decision, "
           f"budget {budget}, {workers} workers; {s['over_budget']} decisions over the budget; {s['fork_errors']} "
           f"fork error lines); wall per decision p50 {s['wall_p50']:.2f} s / p90 "
           f"{s['wall_p90']:.2f} s; cache hit rate {s['cache_hit_rate']:.1%}",
           f"- the planner's refusals per rule: {s['refusals'] or '{}'}",
           f"- the old bot's real non-farm placements at these ticks: {s['real_placements']}, refused by the "
           f"invariants: {s['real_refused_n']} {s['real_refused'] or '{}'}",
           f"- violations of the planner's own choice (must be none): {s['own_violations'] or 'none'}; engine "
           f"flags (hold reads dead): {s['engine_flags']}",
           "- profile None at every decision (the old log has no ResponseProfile row); free = cash", "",
           "| tick | r | cash | lives | real action | planner choice | V choice / V hold | worst-branch lives "
           "(planner / hold) | H | forks | invariants refused |",
           "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        vc = "-" if r["V_choice"] is None else f"{r['V_choice']:.3f}"
        vh = "-" if r["V_hold"] is None else f"{r['V_hold']:.3f}"
        ref = ", ".join(r["refused"]) or "-"
        out.append(f"| {r['tick']} | {r['round']} | {r['cash']:.0f} | {r['lives']} | {_cell(r['real_action'])} | "
                   f"{_cell(r['choice'])} | {vc} / {vh} | {_cell(r['lives_choice'])} / {_cell(r['lives_hold'])} | "
                   f"t{r['H']} (+{r['H_ticks']}) | {r['forks']} | {_cell(ref)} |")
    notes = [r for r in rows if r["real_refusal"] is not None or r["engine"] or r["own_violation"] is not None]
    if notes:
        out += ["", "## Per-decision notes", ""]
        for r in notes:
            if r["real_refusal"] is not None:
                out.append(f"- t{r['tick']}: real `{_cell(r['real'].label)}`: {_cell(r['real_refusal'].line)}")
            if r["engine"]:
                out.append(f"- t{r['tick']}: {r['engine']}")
            if r["own_violation"] is not None:
                out.append(f"- t{r['tick']}: OWN CHOICE VIOLATION {_cell(r['own_violation'].line)}")
    return "\n".join(out) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--session", required=True, help="game_data/live_sessions/<name> (or a session folder)")
    ap.add_argument("--ticks", default="", help="comma-separated decision ticks (default: every decision)")
    ap.add_argument("--budget", type=int, default=320, help="forks per decision (spec §3 K)")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--out", default="", help="report path (default <session>/replay_planner.md)")
    ap.add_argument("--max-decisions", type=int, default=0)
    a = ap.parse_args(argv)
    ticks = [int(x) for x in a.ticks.split(",") if x.strip()] or None
    t0 = time.perf_counter()
    rows = replay(a.session, ticks, budget=a.budget, workers=a.workers, max_decisions=a.max_decisions or None)
    sess_name = Path(a.session).name
    text = format_report(sess_name, rows, budget=a.budget, workers=a.workers)
    out = Path(a.out) if a.out else sessions_dir() / sess_name / "replay_planner.md"
    out.write_text(text, encoding="utf-8")
    print(text)
    for r in rows:
        print(f"t{r['tick']} top: " + " || ".join(r["top"]))
    print(f"wrote {out} ({time.perf_counter() - t0:.1f} s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
