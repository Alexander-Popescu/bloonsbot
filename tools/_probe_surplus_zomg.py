"""Temporary targeted probe for P7 ZOMG, P2/P3/P6 pushes, and early eco liquidity."""

from __future__ import annotations

import multiprocessing as mp
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "tools"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import fast_eval as FE


def main() -> int:
    jobs = [j for j in FE.build_jobs("triage") if j["group"] == "push_vis"]
    print(f"Running {len(jobs)} visible-wealth push games on 4 workers...", flush=True)
    t0 = time.time()
    rows = []
    with mp.get_context("spawn").Pool(4) as pool:
        for idx, r in enumerate(pool.imap_unordered(FE._run_one, jobs), 1):
            rows.append(r)
            tag = "!" if r["result"] == "loss" else "+"
            r15 = r["at"].get(15) or {}
            print(
                f"  [{idx:02d}/{len(jobs):02d}] {tag} {r['id']}: {r['result']} ({r['why']}) r{r['round']} "
                f"lives={r['lives']} {r['seconds']:.1f}s slow={r['slowest_think_s']} "
                f"r15_tot={r15.get('total_6s')} eco={r15.get('eco')} farms={r15.get('farms')} cash={r15.get('cash')}",
                flush=True,
            )
    rows.sort(key=lambda x: x["id"])
    deaths = sum(r["result"] == "loss" for r in rows)
    print(f"\nPush deaths (vis): {deaths}/{len(rows)} in {time.time() - t0:.1f}s", flush=True)
    for tier in ("P2", "P3", "P6", "P7"):
        sub = [r for r in rows if f"|{tier}|" in r["id"]]
        d = sum(r["result"] == "loss" for r in sub)
        print(f"  {tier}: {d}/{len(sub)} deaths -> {[r['id'].split('|')[2] for r in sub if r['result'] == 'loss']}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
