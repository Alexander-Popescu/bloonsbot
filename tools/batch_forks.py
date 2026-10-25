"""The batch forker on a position set (bloonsim/match/forks.py, bloonsim/decision/positions.py; DESIGN "Batch forker
and positions").

    python tools/batch_forks.py record --set <dir>/<name> --matches 256 --maps park,mine,hydro_dam,interchange
                                       --rounds 30 --workers 16 [--seed 1] [--buckets 5-30] [--per-bucket 1]
                                       [--sides 0,1] [--n 1000]
        plays the scripted matches on pool.run_matches (record_actions), samples the positions by round bucket and
        writes <name>.positions.jsonl + <name>.streams.pkl (the one coordinator-scheduled position source;
        docs/AGENT_RULES.md §1).
    python tools/batch_forks.py sample --set <name> [--buckets 5-30] [--per-bucket 1] [--sides 0,1] [--n N] [--seed 1]
        re-samples positions from the recorded streams.
    python tools/batch_forks.py label  --positions <name>.positions.jsonl --out <file>.jsonl.gz --workers 16
                                       [--batch 48] [--plans 8] [--sets none,joint,single] [--levels cash]
                                       [--kinds kill,vuln] [--exhaustive] [--n N] [--summary <file>.json] [--resume]
        labels the positions: ForkRecord JSONL on the fork pool; prints forks/s and the load average.
        --resume: an existing --out keeps the positions it already labels (by ids.position_id; the last one is
        relabelled), the rest are labelled and appended; the summary's "file" block counts the whole file.
        --exhaustive: the kill lattice at the attacker's cash plus the fixed levels 1,000 / 2,000 / 4,000 with every
        reaction set (none, joint, each single) for every plan, and the vulnerability lattice with the no-reaction /
        joint / single reaction sets.
    python tools/batch_forks.py bench [--workers 16] [--batch 48] [--n 32] [--maps park] [--round 13]
        the throughput setting of the scoping doc (§3 "Batch forker"): records --n / 4 matches inline-cheaply on the
        pool, samples --n positions at round --round, labels them with the default specs and prints forks/s.
    --bench / --positions as leading flags are accepted as aliases of the sub-commands.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

OUT = os.path.join("docs", "decision", "results")


def _range(spec: str) -> list[int]:
    out: list[int] = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            out.extend(range(int(a), int(b) + 1))
        else:
            out.append(int(part))
    return sorted(set(out))


def _specs(a: argparse.Namespace) -> list[Any]:
    from bloonsim.match.forks import KillSpec, VulnSpec

    kinds = [k.strip() for k in a.kinds.split(",") if k.strip()]
    sets = tuple(s.strip() for s in a.sets.split(",") if s.strip())
    levels: tuple[Any, ...] = tuple(("cash" if x.strip() == "cash" else float(x)) for x in a.levels.split(",")
                                    if x.strip())
    out: list[Any] = []
    if a.exhaustive:
        if "kill" in kinds:
            out.append(KillSpec(levels=("cash", 1000.0, 2000.0, 4000.0), max_plans=a.plans,
                                sets=("none", "joint", "singles"), sets_when="always"))
        if "vuln" in kinds:
            out.append(VulnSpec(levels=("cash",), max_plans=a.plans, sets=("none", "joint", "singles"),
                                sets_when="always"))
        return out
    if "kill" in kinds:
        out.append(KillSpec(levels=levels, max_plans=a.plans, sets=sets, sets_when=a.sets_when))
    if "vuln" in kinds:
        out.append(VulnSpec(levels=levels, max_plans=a.plans, sets=sets))
    return out


def cmd_record(a: argparse.Namespace) -> int:
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision.positions import record_streams, sample_positions, write_positions
    from bloonsim.match.pool import PoolError, meta_jobs

    gd = load_game_data()
    maps = tuple(m.strip() for m in a.maps.split(",") if m.strip())
    jobs = meta_jobs(a.matches, maps=maps, max_round=a.rounds, seed=a.seed, tower_powers=True)
    print(f"record: {a.matches} {a.strategy} matches on {','.join(maps)} to round {a.rounds}, {a.workers} workers",
          flush=True)
    t0 = time.perf_counter()
    try:
        streams = record_streams(jobs, workers=a.workers, gd=gd)
    except PoolError as e:
        print(f"FAILED: {e}", file=sys.stderr)
        return 2
    wall = time.perf_counter() - t0
    rounds = [s.end_round for s in streams]
    print(f"  {len(streams)} streams in {wall:.1f} s ({len(streams) / wall:.2f} matches/s); end round min / median /"
          f" max {min(rounds)} / {sorted(rounds)[len(rounds) // 2]} / {max(rounds)}; "
          f"{sum(len(s.actions) for s in streams)} actions", flush=True)
    return _sample(a, gd, streams)


def _sample(a: argparse.Namespace, gd: Any, streams: Any) -> int:
    from bloonsim.decision.positions import sample_positions, write_positions

    t0 = time.perf_counter()
    pos = sample_positions(streams, buckets=_range(a.buckets), per_bucket=a.per_bucket,
                           sides=[int(x) for x in a.sides.split(",")], seed=a.seed, workers=a.workers, gd=gd)
    if a.n and len(pos) > a.n:  # an even spread over the list (streams x buckets x sides, in order)
        pos = [pos[(j * len(pos)) // a.n] for j in range(a.n)]
    pj, ps = write_positions(a.set, pos, streams)
    by_round: dict[int, int] = {}
    for p in pos:
        by_round[p.params["round"]] = by_round.get(p.params["round"], 0) + 1
    print(f"  {len(pos)} positions in {time.perf_counter() - t0:.1f} s -> {pj} (+ {ps.name}); per round: "
          + " ".join(f"{r}:{n}" for r, n in sorted(by_round.items())), flush=True)
    return 0


def cmd_sample(a: argparse.Namespace) -> int:
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision.positions import read_positions

    _, streams = read_positions(a.set)
    if streams is None:
        print(f"no streams next to {a.set}", file=sys.stderr)
        return 2
    return _sample(a, load_game_data(), streams)


def cmd_label(a: argparse.Namespace) -> int:
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision.positions import read_positions
    from bloonsim.match.forks import run_forks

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

        if not a.out:
            print("--resume needs --out", file=sys.stderr)
            return 2
        n0 = len(positions)
        positions, sink, kept = resume_positions(positions, a.out)
        print(f"resume: {(kept or {}).get('positions', 0)} positions ({(kept or {}).get('records', 0)} rows) kept in "
              f"{a.out}; {len(positions)} of {n0} to label", flush=True)
    specs = _specs(a)
    print(f"label: {len(positions)} positions, {len(specs)} specs "
          f"({'; '.join(f'{s.kind} levels={list(s.levels)} plans={s.max_plans} sets={list(s.sets)}' for s in specs)}), "
          f"{a.workers} workers, batch {a.batch}, cpus {os.cpu_count()}, load {os.getloadavg()}", flush=True)
    last = [time.perf_counter()]

    def progress(st: Any) -> None:
        now = time.perf_counter()
        if now - last[0] >= float(a.every):
            last[0] = now
            print(f"  {st.units} units {st.forks} forks {st.forks / max(1e-9, now - t0):.1f} forks/s "
                  f"({st.positions} positions seen, {st.skipped} skipped)", flush=True)

    t0 = time.perf_counter()
    st = run_forks(positions, specs, workers=a.workers, batch=a.batch, gd=gd, streams=streams, out=a.out, sink=sink,
                   window=a.window, progress=progress, behaviour=a.behaviour, shadow=a.shadow == "on")
    d = st.as_dict()
    extra: dict[str, Any] = {}
    if a.resume:
        from bloonsim.match.forks import resume_summary

        extra["file"] = resume_summary(a.out, kept)
        print(f"  file {a.out}: {extra['file']['records']} rows, {extra['file']['positions']} positions", flush=True)
    print(f"  {st.forks} forks on {st.units} units of {st.positions} positions in {st.wall_s:.1f} s = "
          f"{st.forks_per_s:.1f} forks/s ({st.ticks / max(1e-9, st.wall_s):.0f} sim ticks/s); first record after "
          f"{st.first_fork_s:.1f} s; worker fork seconds {st.pool.get('fork_s', 0)} ({100 * float(st.pool.get('fork_s', 0)) / max(1e-9, st.wall_s * max(1, a.workers)):.0f} % busy); "
          f"load {st.loadavg_before} -> {st.loadavg_after}; verdicts {st.by_verdict}", flush=True)
    if a.summary:
        Path(a.summary).parent.mkdir(parents=True, exist_ok=True)
        with open(a.summary, "w", encoding="utf-8") as fh:
            json.dump({"args": {k: v for k, v in vars(a).items() if k != "func" and not (k == "resume" and not v)},
                       "stats": d, **extra}, fh, indent=1, default=str)
        print(f"  summary -> {a.summary}")
    return 0


def cmd_bench(a: argparse.Namespace) -> int:
    """The scoping doc's throughput setting: positions at one round, the default specs, forks/s."""
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision.positions import record_streams, sample_positions
    from bloonsim.match.forks import run_forks
    from bloonsim.match.pool import meta_jobs

    gd = load_game_data()
    maps = tuple(m.strip() for m in a.maps.split(",") if m.strip())
    n_matches = max(1, a.n // max(1, 2 * a.per_bucket))
    t0 = time.perf_counter()
    streams = record_streams(meta_jobs(n_matches, maps=maps, max_round=a.round + 1, seed=a.seed), workers=a.workers,
                             gd=gd)
    pos = sample_positions(streams, buckets=(a.round,), per_bucket=a.per_bucket, sides=(0, 1), seed=a.seed,
                           workers=a.workers, gd=gd)[: a.n]
    print(f"bench: {len(streams)} matches recorded in {time.perf_counter() - t0:.1f} s, {len(pos)} positions at "
          f"round {a.round}; {a.workers} workers, batch {a.batch}, load {os.getloadavg()}", flush=True)
    specs = _specs(a)
    t0 = time.perf_counter()
    st = run_forks(pos, specs, workers=a.workers, batch=a.batch, gd=gd, streams=streams, out=a.out,
                   window=a.window, behaviour=a.behaviour, shadow=a.shadow == "on")
    print(f"  {st.forks} forks in {st.wall_s:.1f} s = {st.forks_per_s:.1f} forks/s (first record after "
          f"{st.first_fork_s:.1f} s; {st.ticks / max(1e-9, st.wall_s):.0f} sim ticks/s); pool {st.pool}; load "
          f"{st.loadavg_before} -> {st.loadavg_after}; verdicts {st.by_verdict}", flush=True)
    if a.summary:
        with open(a.summary, "w", encoding="utf-8") as fh:
            json.dump({"args": {k: v for k, v in vars(a).items() if k != "func"}, "stats": st.as_dict()}, fh,
                      indent=1, default=str)
    return 0


def _common_label(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("--workers", type=int, default=16)
    ap.add_argument("--batch", type=int, default=48)
    ap.add_argument("--plans", type=int, default=8)
    ap.add_argument("--sets", default="none,joint,single")
    ap.add_argument("--sets-when", default="kill", choices=("kill", "always"))
    ap.add_argument("--levels", default="cash")
    ap.add_argument("--kinds", default="kill,vuln")
    ap.add_argument("--exhaustive", action="store_true")
    ap.add_argument("--window", type=int, default=None)
    ap.add_argument("--out", default=None)
    ap.add_argument("--summary", default=None)
    ap.add_argument("--n", type=int, default=0)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--behaviour", default=None, help="behaviour name / path (default: decision/behaviours/default)")
    ap.add_argument("--shadow", default="on", choices=("on", "off"),
                    help="[C10-1b] shadow the attacker's field in the forks after each baseline (same records)")


def _common_sample(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("--set", required=True)
    ap.add_argument("--buckets", default="5-30")
    ap.add_argument("--per-bucket", type=int, default=1)
    ap.add_argument("--sides", default="0,1")
    ap.add_argument("--n", type=int, default=0)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--workers", type=int, default=16)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "--bench":
        argv[0] = "bench"
    elif argv and argv[0] == "--positions":
        argv = ["label", "--positions"] + argv[1:]
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("record")
    _common_sample(r)
    r.add_argument("--matches", type=int, default=256)
    r.add_argument("--maps", default="park,mine,hydro_dam,interchange")
    r.add_argument("--rounds", type=int, default=30)
    r.add_argument("--strategy", default="meta")
    r.set_defaults(func=cmd_record)
    s = sub.add_parser("sample")
    _common_sample(s)
    s.set_defaults(func=cmd_sample)
    lb = sub.add_parser("label")
    lb.add_argument("--positions", required=True)
    lb.add_argument("--every", type=float, default=15.0)
    lb.add_argument("--resume", action="store_true",
                    help="keep the positions already labelled in an existing --out, label the rest and append them")
    _common_label(lb)
    lb.set_defaults(func=cmd_label)
    b = sub.add_parser("bench")
    _common_label(b)
    b.add_argument("--maps", default="park")
    b.add_argument("--round", type=int, default=13)
    b.add_argument("--per-bucket", type=int, default=2)
    b.set_defaults(func=cmd_bench)
    a = ap.parse_args(argv)
    if a.cmd == "bench" and not a.n:
        a.n = 32
    return int(a.func(a))


if __name__ == "__main__":
    sys.exit(main())
