"""Re-decide a live session's positions with the current root (2026-11-07, the owner's arena_20261107T000608Z verdict).

    python tools/replay_session.py <session dir> <tick> [<tick> ...] [--forks N] [--wall S] [--out X.jsonl]

Each tick is rebuilt from the session's trace exactly as the live loop held it (``trace.position.position_at``: the
importer's Observation of our slot and its fork base) and decided by ``search.root.decide`` (forks in-process). One
line per tick: the recorded choice (``dec.jsonl.gz``, the decision row at that tick) against the new one, with P1's
death probability, P3 and the EV, the committed rows and the best attack's reason (the record's ``attack`` column).
"""

from __future__ import annotations

import argparse
import gzip
import json
import sys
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


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("session", type=Path)
    ap.add_argument("ticks", type=int, nargs="+")
    ap.add_argument("--forks", type=int, default=60)
    ap.add_argument("--wall", type=float, default=600.0)
    ap.add_argument("--out", type=Path, default=None)
    a = ap.parse_args(argv)
    rec = recorded(a.session)
    trace = trace_of(a.session)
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


if __name__ == "__main__":
    sys.exit(main())
