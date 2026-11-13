"""Re-decide a live session's positions with the current root (2026-11-07, the owner's arena_20261107T000608Z verdict).

    python tools/replay_session.py <session dir> <tick> [<tick> ...] [--forks N] [--wall S] [--out X.jsonl]

Each tick is rebuilt from the session's trace exactly as the live loop held it (``trace.position.position_at``: the
importer's Observation of our slot and its fork base) and decided by ``search.root.decide`` (forks in-process). One
line per tick: the recorded choice (``dec.jsonl.gz``, the decision row at that tick) against the new one, with P1's
death probability, P3 and the EV, the committed rows and the best attack's reason (the record's ``attack`` column).

``--core tables [--workers N]`` (T7; the default): the same positions through the status-table pipeline
(``decision_core.runner.LabRunner``: the ECO rows, the economy moves, both labs refreshed and run until idle, in
process or on N pool workers; ``decision_core.rules.LIVE_CORE``, the live bot's core, decides). One line per tick: the
recorded choice against the table decision, the hold row's P1, the best RUSH row's P(kill) and the top ANSWER rows;
``--out`` appends ``tables/1`` records (``decision_core.record``; gzip for ``.gz``). ``--core search`` decides with
``search.root.decide`` instead.
"""

from __future__ import annotations

import argparse
import gzip
import json
import sys
import time
from pathlib import Path
from typing import Any


def recorded(session: Path) -> dict[int, dict[str, Any]]:
    """The session's search/1 decision rows by tick."""
    out: dict[int, dict[str, Any]] = {}
    with gzip.open(session / "dec.jsonl.gz", "rt", encoding="utf-8") as fh:
        for line in fh:
            r = json.loads(line)
            if r.get("type") == "search":
                out[int(r["tick"])] = r
    return out


def trace_of(session: Path) -> Path:
    s = json.loads((session / "summary.json").read_text(encoding="utf-8"))
    p = Path(str(s.get("trace") or ""))
    if p.is_file():
        return p
    hits = sorted((session / "traces" / "validation").glob("*.btrace"))
    if not hits:
        raise FileNotFoundError(f"{session}: no trace")
    return hits[-1]


def old_row(r: dict[str, Any] | None) -> dict[str, Any]:
    if r is None:
        return {}
    ch = next((c for c in r["candidates"] if c["id"] == r["chosen"]), {})
    return {"chosen": r["chosen"], "how": r["how"], "p_death": ch.get("p_death"), "p3": ch.get("p3_ok"),
            "p_kill": ch.get("p_kill_ev"), "V": ch.get("V"), "cost": ch.get("cost"), "lives": r["lives"],
            "cash": round(float(r["cash"]), 1), "round": r["round"]}


def decision_at(trace: Path, tick: int, *, forks: int, wall: float) -> Any:
    """``search.root.decide`` on the position the live loop held at ``tick`` (the :class:`root.Decision`)."""
    from bloonsim.search import root
    from bloonsim.search.calibration import Calibration
    from bloonsim.search.candidates import Priors, SearchContext
    from bloonsim.search.evaluate import Budget
    from bloonsim.search.opponent_api import Belief, load_types
    from bloonsim.trace.position import position_at

    pos = position_at(trace, int(tick))
    ctx = SearchContext.from_obs(pos.obs(), pos.fork(), pos.gd, pos.player, seed=1, cache={}, budget_forks=forks,
                                 wall_s=wall)
    types = tuple(load_types())
    return root.decide(ctx, Belief(types), None, state=root.RootState.new(1), types=types, calib=Calibration.load(),
                       priors=Priors.load(), budget=Budget(forks=forks, wall_s=wall))


def decide_at(trace: Path, tick: int, *, forks: int, wall: float) -> dict[str, Any]:
    d = decision_at(trace, tick, forks=forks, wall=wall)
    e = d.chosen
    v = e.verdict if e is not None else None
    return {"chosen": e.candidate.id if e is not None else None, "how": d.how,
            "p_death": None if v is None else round(float(v.p_death), 4),
            "p3": None if e is None else bool(e.p3_ok), "p_kill": None if v is None else round(float(v.p_kill_ev), 4),
            "ev": None if v is None else round(float(v.ev), 4), "V": None if e is None else round(float(e.V), 4),
            "pdf": None if v is None else round(float(v.p_death_future), 4),
            "hold_pdf": (d.record.get("threat") or {}).get("pdf"),
            "commit": d.record.get("commit"), "attack": d.record.get("attack"),
            "attack_reserve": d.record.get("attack_reserve"), "blimp_lookahead": d.record.get("blimp_lookahead"),
            "threat": (d.record.get("threat") or {}).get("why"),
            "refusals": sorted({r.rule for r in d.refusals}), "wall_s": round(float(d.wall_s), 1)}


def tables_at(trace: Path, tick: int, *, workers: int | None = None, offence_kw: dict | None = None,
              defence_kw: dict | None = None, timeout_s: float = 900.0) -> tuple[Any, Any, dict[str, Any]]:
    """``--core tables``: the position the live loop held at ``tick`` through ``decision_core.runner.LabRunner``
    (``on_state`` + ``run_until_idle``, in process or on ``workers`` pool workers) and decided by
    ``decision_core.rules.LIVE_CORE`` (a fresh one: no match memory; its ``inherit_on_fail`` False reaches the
    DefenceLab as in the player). Returns (the runner, the Decision or None, the ``tables/1`` record)."""
    from bloonsim.decision_core.record import record as tables_record
    from bloonsim.decision_core.rules import LIVE_CORE
    from bloonsim.decision_core.runner import LabRunner
    from bloonsim.search.opponent_api import Belief, load_types
    from bloonsim.trace.position import position_at

    pos = position_at(trace, int(tick))
    st, me, gd, obs = pos.fork(), pos.player, pos.gd, pos.obs()
    loadout = tuple(getattr(obs.me, "loadout_towers", None) or ())
    if not loadout:
        try:
            loadout = tuple(st.config.loadouts[me].towers)
        except (AttributeError, IndexError):
            loadout = ()
    belief = Belief(tuple(load_types()))
    core = LIVE_CORE()
    if getattr(core, "inherit_on_fail", True) is False:
        defence_kw = dict(defence_kw or {})
        defence_kw.setdefault("inherit_on_fail", False)
    runner = LabRunner(gd, workers=workers, loadout=loadout, offence_kw=offence_kw, defence_kw=defence_kw)
    t0 = time.perf_counter()
    runner.on_state(st, me, int(st.tick), belief)
    runner.run_until_idle(timeout_s=timeout_s)
    refresh = time.perf_counter() - t0
    t1 = time.perf_counter()
    d = core.decide(runner.latest(), eco=runner.latest().eco, belief=belief, obs=obs, state=st, me=me,
                    tick=int(st.tick), ctx=runner.context())
    decide = time.perf_counter() - t1
    timings = {"refresh_wall_s": round(refresh, 3), "decide_wall_s": round(decide, 4), **runner.timings}
    rec = tables_record(d, runner.latest(), state=st, me=me, tick=int(tick), belief=belief,
                        economy_moves=runner.economy_moves, eco_row=runner.latest().eco[0], timings=timings,
                        lab_stats=runner.stats())
    return runner, d, rec


def tables_row(rec: dict[str, Any], d: Any) -> dict[str, Any]:
    """The printed comparison of one ``--core tables`` tick (the table decision's side)."""
    hold = rec.get("hold") or {}
    rush = (rec["tables"].get("rush") or [None])[0]
    answers = sorted((r for r in rec["tables"].get("answer") or ()), key=lambda r: (r.get("rank_survive_rush") or 1e9))
    return {"chosen": None if d is None else d.id, "how": None if d is None else d.how,
            "reason": None if d is None else d.reason,
            "hold_p1": {"p_death": hold.get("p_death_expected"), "passes": hold.get("passes_p1"),
                        "by_horizon": hold.get("p_death_by_horizon")},
            "best_rush": None if rush is None else {"key": rush["key"], "p_kill": rush.get("p_kill"),
                                                    "p_kill_worst": rush.get("p_kill_worst"),
                                                    "e_his_lives_lost": rush.get("e_his_lives_lost"),
                                                    "cost": rush.get("cost")},
            "top_answers": [{"key": r["key"], "p_death": r.get("p_death_expected"), "eco_delta": r.get("eco_delta"),
                             "cost": r.get("cost")} for r in answers[:5]],
            "counts": rec["tables"].get("counts"), "timings": rec.get("timings")}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("session", type=Path)
    ap.add_argument("ticks", type=int, nargs="+")
    ap.add_argument("--forks", type=int, default=60)
    ap.add_argument("--wall", type=float, default=600.0)
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--core", choices=("search", "tables"), default="tables",
                    help="tables (the default): the labs + decision_core.rules.LIVE_CORE, --out writes tables/1 "
                         "records; search: search.root.decide")
    ap.add_argument("--workers", type=int, default=None, help="--core tables: lab pool workers (default in process)")
    a = ap.parse_args(argv)
    rec = recorded(a.session)
    trace = trace_of(a.session)
    if a.core == "tables":
        return _main_tables(a, rec, trace)
    for tick in a.ticks:
        row = {"tick": int(tick), "old": old_row(rec.get(int(tick))),
               "new": decide_at(trace, int(tick), forks=a.forks, wall=a.wall)}
        line = json.dumps(row, default=str)
        print(line, flush=True)
        if a.out is not None:
            a.out.parent.mkdir(parents=True, exist_ok=True)
            with a.out.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
    return 0


def _main_tables(a: Any, rec: dict[int, dict[str, Any]], trace: Path) -> int:
    from bloonsim.decision_core.record import write

    for tick in a.ticks:
        runner, d, trow = tables_at(trace, int(tick), workers=a.workers)
        try:
            # the recorded decision at the tick, else the last one before it (its tick shown)
            near = max((t for t in rec if t <= int(tick)), default=None)
            old = old_row(rec.get(near)) if near is not None else {}
            if old:
                old["tick"] = int(near)
            row = {"tick": int(tick), "old": old, "tables": tables_row(trow, d)}
            print(json.dumps(row, default=str), flush=True)
            if a.out is not None:
                write([trow], a.out, append=a.out.exists())
        finally:
            runner.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
