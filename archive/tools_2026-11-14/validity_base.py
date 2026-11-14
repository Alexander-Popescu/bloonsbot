"""The validity run's base games only (both seats replayed as recorded, the simulator alone), with the pro seats' inferred
bank withdrawals on or off (``league.paths.PRO_WITHDRAWALS`` set in each worker), and optionally another send lag
(``--send-lag N`` sets ``league.paths.PRO_SEND_LAG_TICKS`` in each worker; ``--send-rtt N|off`` sets
``league.paths.PRO_SEND_RTT_TICKS``; ``--dataset DIR`` plays that dataset's records of the pool's ids: it sets
``league.paths.PRO_RECORDS_DATASET`` to DIR in every worker, the pool's ids DIR does not hold are left out; without
it the records come from ``paths.records_dataset``, the constant's folder).

Run from any checkout (``<repo>`` = the checkout root)::

    python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/validity_base.py --withdrawals on|off --out FILE
        [--send-lag N] [--workers 8] [--limit N] [--game-timeout S] [--earliest 10]

The games are ``league.validity.run_match(rec, "base", dataset)`` over ``validity.pool_records(load_pool())`` in the
validity run's own worker pool (``validity.run_jobs``: fresh processes, PYTHONHASHSEED 0, the game timeout); only the
worker command differs (this script with ``--worker``, which sets the switch and then serves ``validity._worker``).
Output: the base band table (``validity.measure(...)["base"]``: survive / death agreement per round band), the
``--earliest`` seats whose sim death comes earliest against the record (sim death round minus the recorded death round,
or the recorded final round when he survived; id, seat, both rounds, whether the seat banks and how many withdrawals its
sidecar holds), and the JSON (``--out``: games' details, the table, the earliest list).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _set(flag: str, send_lag: int | None = None, send_rtt: str | None = None, dataset: str | None = None,
         retime: str | None = None) -> None:
    from bloonsim.league import paths

    paths.PRO_WITHDRAWALS = flag == "on"
    if retime is not None:  # [retime] --retime on|off overrides league.paths.PRO_PHASE_RETIME
        paths.PRO_PHASE_RETIME = retime == "on"
    if send_lag is not None:
        paths.PRO_SEND_LAG_TICKS = int(send_lag)
    if send_rtt is not None:
        paths.PRO_SEND_RTT_TICKS = None if send_rtt == "off" else int(send_rtt)
    if dataset is not None:  # [records-dataset] --dataset overrides paths.PRO_RECORDS_DATASET
        paths.PRO_RECORDS_DATASET = str(Path(dataset).resolve())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--withdrawals", choices=("on", "off"), required=True)
    ap.add_argument("--out", default=None)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--game-timeout", type=float, default=None)
    ap.add_argument("--earliest", type=int, default=10)
    ap.add_argument("--send-lag", type=int, default=None,
                    help="override league.paths.PRO_SEND_LAG_TICKS in every worker (0 = sends at their recorded ticks)")
    ap.add_argument("--send-rtt", default=None,
                    help="override league.paths.PRO_SEND_RTT_TICKS in every worker: N plays an input with tick_recv "
                         "(replay records v7) at tick_recv + N; off = ignore tick_recv (the send lag for every send)")
    ap.add_argument("--dataset", default=None,
                    help="play the records of this dataset directory instead of the pool's (same record ids)")
    ap.add_argument("--retime", choices=("on", "off"), default=None,
                    help="override league.paths.PRO_PHASE_RETIME in every worker (the pro seats' inputs on the "
                         "simulator's round clock, and the game's end at the recorded death re-timed)")
    ap.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a.send_rtt is not None and a.send_rtt != "off":
        int(a.send_rtt)  # a bad value fails here, not in every worker
    _set(a.withdrawals, a.send_lag, a.send_rtt, a.dataset, a.retime)
    from bloonsim.league import validity as V

    if a.worker:
        return V._worker()
    if not a.out:
        ap.error("--out is required")
    from bloonsim.league import paths
    from bloonsim.league.game import repo_root
    from bloonsim.league.pool import load_pool

    lag = int(paths.PRO_SEND_LAG_TICKS)
    rtt = paths.PRO_SEND_RTT_TICKS
    rtt_s = "off" if rtt is None else str(int(rtt))
    rt_s = "on" if bool(getattr(paths, "PRO_PHASE_RETIME", False)) else "off"

    def cmd() -> list[str]:
        return [sys.executable, "-s", str(paths.main_checkout() / "tools" / "venv_run.py"), str(repo_root()),
                "tools/validity_base.py", "--worker", "--withdrawals", a.withdrawals, "--send-lag", str(lag),
                "--send-rtt", rtt_s, "--retime", rt_s] + (["--dataset", str(Path(a.dataset).resolve())]
                                                          if a.dataset else [])

    V._worker_cmd = cmd  # the validity pool, this script's workers
    t0 = time.monotonic()
    pool = load_pool()
    ds = str((pool.get("dataset") or {}).get("path") or "")
    if not ds:
        from bloonsim.trace.dataset import default_dataset_dir

        ds = str(default_dataset_dir())
    mids = V.pool_records(pool)
    if a.dataset:  # the records the given dataset does not hold are left out (not played from the pool's dataset)
        missing = [m for m in mids if not paths.holds_record(Path(str(paths.records_dir())), m)]
        if missing:
            print(f"--dataset {paths.records_dir()}: {len(missing)} pool records not in it, left out: "
                  f"{', '.join(missing[:12])}", flush=True)
        mids = [m for m in mids if m not in set(missing)]
    if a.limit is not None:
        mids = mids[: max(0, int(a.limit))]
    # jobs carry the pool's dataset; each record is played from paths.records_dataset (the records dataset)
    jobs = [{"i": i, "match_id": mid, "mode": "base", "dataset": ds} for i, mid in enumerate(mids)]
    workers = max(1, min(8, int(a.workers)))
    rf = paths.records_dataset_facts(mids)
    print(f"validity base, withdrawals {a.withdrawals}, send lag {lag}, send rtt {rtt_s}, retime {rt_s}, pool dataset "
          f"{ds}, records "
          f"dataset {rf['path'] or '(the pool dataset)'}: {rf['records']} of {len(mids)} records there, "
          f"{rf['fallback']} fall back: {len(jobs)} games on {workers} workers -> {a.out}", flush=True)
    results = V.run_jobs(jobs, workers, float(a.game_timeout or V.GAME_TIMEOUT_S),
                         log=lambda s: print(s, flush=True))
    m = V.measure(results)
    lines = [f"base (both seats as recorded), withdrawals {a.withdrawals}, send lag {lag}, send rtt {rtt_s}, "
             f"retime {rt_s}:",
             f"  {'band':>8s} {'seat_bands':>10s} {'survive':>8s} {'death':>8s} {'lives_err':>9s} {'spend':>6s} counts"]
    for label, b in m["base"]["bands"].items():
        lines.append(f"  {label:>8s} {b['seat_bands']:>10d} {V._f(b['survive_agreement']):>8s} "
                     f"{V._f(b['death_agreement']):>8s} {V._f(b['lives_error']):>9s} {V._f(b['spend_ratio']):>6s} "
                     f"{b['counts']}")
    # the earliest sim deaths against the record
    from bloonsim.players.pro import load_records
    from bloonsim.trace import withdrawals as W

    rows = []
    for g in results:
        if g.get("crash") or not g.get("end"):
            continue
        lv = g.get("lives") or [None, None]
        for s in (0, 1):
            if lv[s] is None or int(lv[s]) > 0:
                continue
            rc = (g.get("record") or {}).get(str(s)) or {}
            ref = rc.get("death_round") if rc.get("died") else rc.get("final_round")
            if ref is None:
                continue
            sim_dr = int(g["end"]["round"])
            mid = str(g["match_id"])
            rds = str(paths.records_dataset(ds, mid))
            rec = load_records(rds).get(mid) or {}
            wd = W.load(rds, mid)
            nwd = sum(1 for w in (wd or {}).get("withdrawals") or () if int(w["slot"]) == s)
            rows.append({"match_id": mid, "slot": s, "sim_died": sim_dr, "rec_round": int(ref),
                         "rec_died": bool(rc.get("died")), "delta": sim_dr - int(ref),
                         "banks": s in W.has_bank(rec), "sidecar_withdrawals": nwd})
    rows.sort(key=lambda x: (x["delta"], x["match_id"], x["slot"]))
    early = rows[: int(a.earliest)]
    lines.append(f"the {len(early)} seats dying earliest against the record (of {len(rows)} sim deaths):")
    for x in early:
        lines.append(f"  {x['match_id']} p{x['slot']}: sim died r{x['sim_died']}, record "
                     f"{'died' if x['rec_died'] else 'survived to'} r{x['rec_round']} (delta {x['delta']}); banks "
                     f"{'yes' if x['banks'] else 'no'}, sidecar withdrawals {x['sidecar_withdrawals']}")
    lines.append(f"crashes: {len(m['crashes'])}" + (f" ({', '.join(m['crashes'])})" if m["crashes"] else ""))
    lines.append(f"wall {time.monotonic() - t0:.0f} s")
    print("\n".join(lines), flush=True)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"withdrawals": a.withdrawals, "send_lag": lag, "send_rtt": rtt, "retime": rt_s,
                               "dataset": ds,
                               "records_dataset": rf,
                               "records": mids, "base": m["base"],
                               "crashes": m["crashes"], "earliest": early, "deaths": rows,
                               "detail": [V._detail_row(g) for g in results]}, indent=1, default=str),
                   encoding="utf-8")
    print(f"wrote {out}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
