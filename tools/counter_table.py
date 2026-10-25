"""The searched counter table (G4 stage 2; bloonsim/decision/counters.py, bloonsim/match/forks.py ``FixSpec``;
docs/training/COUNTERS.md). The data runs (``label``, ``defender``) are the coordinator's (docs/AGENT_RULES.md §1).

    python tools/counter_table.py label    --positions <set>.positions.jsonl --out <file>.fixforks.jsonl.gz
                                           [--workers 16] [--batch 48] [--plans 12] [--candidates 10] [--levels cash]
                                           [--n N] [--behaviour B] [--summary <file>.json] [--resume]
        fix forks (FixSpec) of the positions on the fork pool: the table's labels. --resume: an existing --out keeps
        the positions it already labels (the last one is relabelled), the rest are appended; the summary's "file"
        block counts the whole file.
    python tools/counter_table.py build    --labels <fixforks>.jsonl.gz[,...] --out bloonsim/decision/counters/<name>.json.gz
                                           [--split train|holdout] [--name NAME]
        the table: per (board family, round bucket, plan family) the cheapest fix that held in every position of the
        cell (else the largest share, flagged), with n, held_frac, lives lost, leak margin, the top-3 alternatives.
    python tools/counter_table.py coverage --table v1 --labels <fixforks>.jsonl.gz [--split holdout] [--json F]
        positions whose every breaking plan family has a row (and the key coverage).
    python tools/counter_table.py check-human --table v1 --human docs/training/counters_human.json [--json F]
        [--positions tests/decision/fixtures/d9_human_positions.jsonl]
        each hand-transcribed counter: present with a price, or a lattice / engine / table gap; with --positions also
        the plan families of the recorded human rushes and whether the table has rows for them.
    python tools/counter_table.py show     --table v1 [--family F] [--round R] [--limit N]
    python tools/counter_table.py defender --table v1 --positions <set>.positions.jsonl [--n 300] [--workers 16]
                                           [--json F]
        the defender-model check (G4 plan §5.2 step 4): per position the kill finder as the player runs it, with and
        without ``defender_fixes`` (the table's top-3 fixes of the defender's family); the share of robust kills that
        turn fragile / none with the fixes on.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _levels(spec: str) -> tuple[Any, ...]:
    return tuple(("cash" if x.strip() == "cash" else float(x)) for x in spec.split(",") if x.strip())


def _read_labels(spec: str) -> tuple[list[dict[str, Any]], list[list[str]], dict[str, Any]]:
    """The fork records of comma-separated label files, ``[file, sha16]`` per file, and the first header."""
    import hashlib

    from bloonsim.decision.declog import read_log

    recs: list[dict[str, Any]] = []
    files: list[list[str]] = []
    header: dict[str, Any] = {}
    for f in [x.strip() for x in spec.split(",") if x.strip()]:
        files.append([f, hashlib.sha256(Path(f).read_bytes()).hexdigest()[:16]])
        for r in read_log(f):
            if r.get("type") == "header" and not header:
                header = r
            elif r.get("type") == "fork":
                recs.append(r)
    return recs, files, header


def _dump(obj: Any, path: str | None) -> None:
    if path:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps(obj, indent=1, sort_keys=True, default=str) + "\n", encoding="utf-8")
        print(f"  -> {path}")


def cmd_label(a: argparse.Namespace) -> int:
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision.positions import read_positions
    from bloonsim.match.forks import FixSpec, run_forks

    gd = load_game_data()
    positions, streams = read_positions(a.positions)
    if streams is None:
        print(f"no streams next to {a.positions}", file=sys.stderr)
        return 2
    if a.n and len(positions) > a.n:
        positions = [positions[(j * len(positions)) // a.n] for j in range(a.n)]
    sink = kept = None
    if a.resume:
        from bloonsim.match.forks import resume_positions

        n0 = len(positions)
        positions, sink, kept = resume_positions(positions, a.out)
        print(f"resume: {(kept or {}).get('positions', 0)} positions ({(kept or {}).get('records', 0)} rows) kept in "
              f"{a.out}; {len(positions)} of {n0} to label", flush=True)
    spec = FixSpec(levels=_levels(a.levels), max_plans=a.plans, candidates=a.candidates)
    print(f"label: {len(positions)} positions, FixSpec levels={list(spec.levels)} plans={spec.max_plans} "
          f"candidates={spec.candidates}, {a.workers} workers, batch {a.batch}, load {os.getloadavg()}", flush=True)
    t0 = time.perf_counter()
    last = [t0]

    def progress(st: Any) -> None:
        now = time.perf_counter()
        if now - last[0] >= 15.0:
            last[0] = now
            print(f"  {st.units} units {st.forks} forks {st.forks / max(1e-9, now - t0):.1f} forks/s", flush=True)

    st = run_forks(positions, [spec], workers=a.workers, batch=a.batch, gd=gd, streams=streams, out=a.out, sink=sink,
                   progress=progress, behaviour=a.behaviour)
    print(f"  {st.forks} forks on {st.units} units in {st.wall_s:.1f} s = {st.forks_per_s:.1f} forks/s; verdicts "
          f"{st.by_verdict}", flush=True)
    extra: dict[str, Any] = {}
    if a.resume:
        from bloonsim.match.forks import resume_summary

        extra["file"] = resume_summary(a.out, kept)
        print(f"  file {a.out}: {extra['file']['records']} rows, {extra['file']['positions']} positions", flush=True)
    if a.summary:
        _dump({"args": {k: v for k, v in vars(a).items() if k != "func" and not (k == "resume" and not v)},
               "stats": st.as_dict(), **extra}, a.summary)
    return 0


def cmd_build(a: argparse.Namespace) -> int:
    from bloonsim.decision.counters import build_table, write_table

    recs, files, header = _read_labels(a.labels)
    versions = header.get("versions") or {}
    built = {"labels": files, "engine": versions.get("engine"), "commit": versions.get("code_commit"),
             "behaviour_hash": versions.get("behaviour_hash"),
             "fix_spec": ((header.get("batch") or {}).get("specs") or [None])[0]}
    name = a.name or Path(a.out).name.split(".")[0]
    data = build_table(recs, name=name, split=a.split, built=built)
    sha = write_table(data, a.out)
    flagged = sum(1 for r in data["rows"] if r["flagged"])
    print(f"build: {len(recs)} records, {data['built']['positions']} positions ({a.split or 'all'}) -> "
          f"{len(data['rows'])} rows ({flagged} flagged) -> {a.out} sha16 {sha}")
    return 0


def cmd_coverage(a: argparse.Namespace) -> int:
    from bloonsim.decision.counters import CounterTable, coverage

    t = CounterTable.load(a.table)
    recs, _, _ = _read_labels(a.labels)
    c = coverage(t, recs, split=a.split)
    print(f"coverage of {t.name} ({t.hash}) on {a.split or 'all'}: {json.dumps(c, sort_keys=True)}")
    _dump({"table": t.name, "hash": t.hash, "split": a.split, **c}, a.json)
    return 0


def human_rush_families(path: str) -> list[dict[str, Any]]:
    """The plan family of every recorded human rush of a D9 positions file (the recorded sends' bloonsets and
    flags; spacing ``recorded``, ``|boost`` when the sender fired Bloon Boost)."""
    from types import SimpleNamespace

    from bloonsim.analysis._core import SendOrder
    from bloonsim.decision.counters import plan_family

    out = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        d = json.loads(line)
        h = d.get("human") or {}
        if h.get("event") != "rush" or not h.get("sends"):
            continue
        sends = tuple(SendOrder(str(s["bloonset"]), camo=bool(s["camo"]), regrow=bool(s["regrow"]))
                      for s in h["sends"])
        plan = SimpleNamespace(composition=(), sends=sends, spacing="recorded",
                               boost="recorded" if h.get("boost") else "none")
        out.append({"id": h.get("id"), "round": h.get("round"), "map": d.get("map"), "plan_family": plan_family(plan)})
    return out


def cmd_check_human(a: argparse.Namespace) -> int:
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision.counters import CounterTable, check_human

    t = CounterTable.load(a.table)
    human = json.loads(Path(a.human).read_text(encoding="utf-8"))
    res = check_human(t, human, load_game_data())
    by: dict[str, int] = {}
    for r in res:
        by[r["status"]] = by.get(r["status"], 0) + 1
        extra = (f"${r['price']:.0f} {r['label']} ({r['family']} r{r['round']} {r['plan_family']})"
                 if r["status"] == "present" else r.get("why", ""))
        print(f"  {r['id']:<24} {r['status']:<12} {extra}")
    print(f"check-human {t.name} ({t.hash}): {len(res)} counters: {by}")
    out: dict[str, Any] = {"table": t.name, "hash": t.hash, "counts": by, "counters": res}
    if a.positions:
        fams = human_rush_families(a.positions)
        pfs = {r.plan_family.split("|")[0] for r in t.rows}
        for f in fams:
            f["table_rows"] = f["plan_family"].split("|")[0] in pfs
        hit = sum(1 for f in fams if f["table_rows"])
        print(f"  human rushes: {len(fams)}; bloonset families with a table row: {hit}")
        out["human_rushes"] = fams
    _dump(out, a.json)
    return 0


def cmd_show(a: argparse.Namespace) -> int:
    from bloonsim.decision.counters import CounterTable

    t = CounterTable.load(a.table)
    print(f"{t.name} ({t.hash}): {len(t.rows)} rows; built {json.dumps(t.built, sort_keys=True, default=str)[:400]}")
    n = 0
    for r in t.rows:
        if a.family and r.family != a.family:
            continue
        if a.round is not None and r.round != a.round:
            continue
        alts = ", ".join(f"{x['label']} ${x['cost']:.0f} {x['held_frac']:.2f}" for x in r.alternatives)
        print(f"  {r.family} r{r.round} {r.plan_family}: {r.label} ${r.cost:.0f} held {r.held_frac:.2f} n={r.n}"
              f"{' FLAGGED' if r.flagged else ''} lost<={r.lives_lost_max} leak+{r.leak_margin_ticks} | {alts}")
        n += 1
        if a.limit and n >= a.limit:
            break
    return 0


def defender_check(pairs: list[tuple[Any, Any]], table: Any, gd: Any, executor: Any, *,
                   max_forks: int = 24, max_plans: int = 8) -> dict[str, Any]:
    """Per position (``pos.side`` attacks): ``find_kill`` with the player's defender model (``SearchConfig``
    defaults: reactions, delay p10, placements, lookahead) without and with ``defender_fixes`` = the table's top-3
    fixes of the defender's (family, round bucket). Returns the counts and per-position rows."""
    from bloonsim.decision.config import SearchConfig
    from bloonsim.decision.counters import board_family, round_bucket, towers_of_state
    from bloonsim.decision.killfinder import KillBudget, defender_delay, find_kill
    from bloonsim.decision.positions import position_id
    from bloonsim.decision.rushes import lattice_for_state

    cfg = SearchConfig()
    reactions = tuple(r.strip() for r in cfg.kill_finder_reactions.split(",") if r.strip())
    delay, _ = defender_delay(None, cfg.kill_defender_delay_q)
    rows = []
    robust = turned = 0
    for pos, ms in pairs:
        if ms is None:
            continue
        me = int(pos.side)
        d = 1 - me
        fam = board_family(towers_of_state(ms, d), gd)
        fixes = table.top_fixes(fam, round_bucket(int(ms.round.current)), 3)
        cash = float(ms.players[me].cash)
        plans = lattice_for_state(ms, me, gd, cash=cash).plans(max_plans)
        kw = dict(gd=gd, executor=executor, reactions=reactions, reaction_delay=int(delay),
                  places=bool(cfg.kill_defender_places), defender_forks=int(cfg.kill_defender_forks),
                  defender_towers=tuple(ms.players[d].loadout.towers))
        bud = KillBudget(max_forks=int(max_forks))
        off = find_kill(ms, d, plans, bud, **kw)
        on = find_kill(ms, d, plans, bud, defender_fixes=fixes, **kw) if fixes else off
        if off.verdict == "kill":
            robust += 1
            if on.verdict != "kill":
                turned += 1
        rows.append({"position_id": position_id(pos), "family": fam, "fixes": [f[0] for f in fixes],
                     "off": off.verdict, "on": on.verdict, "off_best": off.best.plan.key if off.best else None,
                     "on_best": on.best.plan.key if on.best else None, "forks": [off.forks, on.forks]})
    return {"positions": len(rows), "robust_off": robust, "turned": turned,
            "turned_frac": round(turned / robust, 6) if robust else None, "rows": rows}


def cmd_defender(a: argparse.Namespace) -> int:
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision.counters import CounterTable
    from bloonsim.decision.forkpool import ForkPool, InProcessExecutor
    from bloonsim.decision.positions import read_positions, replay_positions

    gd = load_game_data()
    t = CounterTable.load(a.table)
    positions, streams = read_positions(a.positions)
    if streams is None:
        print(f"no streams next to {a.positions}", file=sys.stderr)
        return 2
    if a.n and len(positions) > a.n:
        positions = [positions[(j * len(positions)) // a.n] for j in range(a.n)]
    ex = InProcessExecutor(strict=True) if a.workers <= 0 else ForkPool(gd, a.workers)
    try:
        pairs = list(replay_positions(positions, streams, workers=max(0, a.workers), gd=gd))
        res = defender_check(pairs, t, gd, ex, max_forks=a.forks)
    finally:
        ex.close()
    print(f"defender {t.name} ({t.hash}): {res['positions']} positions, robust kills without fixes "
          f"{res['robust_off']}, turned by the fixes {res['turned']} ({res['turned_frac']})")
    _dump({"table": t.name, "hash": t.hash, **res}, a.json)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    lb = sub.add_parser("label")
    lb.add_argument("--positions", required=True)
    lb.add_argument("--out", required=True)
    lb.add_argument("--workers", type=int, default=16)
    lb.add_argument("--batch", type=int, default=48)
    lb.add_argument("--plans", type=int, default=12)
    lb.add_argument("--candidates", type=int, default=10)
    lb.add_argument("--levels", default="cash")
    lb.add_argument("--n", type=int, default=0)
    lb.add_argument("--behaviour", default=None)
    lb.add_argument("--summary", default=None)
    lb.add_argument("--resume", action="store_true",
                    help="keep the positions already labelled in an existing --out, label the rest and append them")
    lb.set_defaults(func=cmd_label)
    b = sub.add_parser("build")
    b.add_argument("--labels", required=True)
    b.add_argument("--out", required=True)
    b.add_argument("--split", choices=("train", "holdout"), default=None)
    b.add_argument("--name", default=None)
    b.set_defaults(func=cmd_build)
    c = sub.add_parser("coverage")
    c.add_argument("--table", required=True)
    c.add_argument("--labels", required=True)
    c.add_argument("--split", choices=("train", "holdout"), default=None)
    c.add_argument("--json", default=None)
    c.set_defaults(func=cmd_coverage)
    h = sub.add_parser("check-human")
    h.add_argument("--table", required=True)
    h.add_argument("--human", default=str(ROOT / "docs" / "training" / "counters_human.json"))
    h.add_argument("--positions", default=None, help="a D9 human positions file (the recorded rushes' families)")
    h.add_argument("--json", default=None)
    h.set_defaults(func=cmd_check_human)
    s = sub.add_parser("show")
    s.add_argument("--table", required=True)
    s.add_argument("--family", default=None)
    s.add_argument("--round", type=int, default=None)
    s.add_argument("--limit", type=int, default=0)
    s.set_defaults(func=cmd_show)
    d = sub.add_parser("defender")
    d.add_argument("--table", required=True)
    d.add_argument("--positions", required=True)
    d.add_argument("--n", type=int, default=300)
    d.add_argument("--workers", type=int, default=16)
    d.add_argument("--forks", type=int, default=24)
    d.add_argument("--json", default=None)
    d.set_defaults(func=cmd_defender)
    a = ap.parse_args(argv)
    return int(a.func(a))


if __name__ == "__main__":
    sys.exit(main())
