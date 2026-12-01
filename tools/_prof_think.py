"""Temporary profiling script for slowest thinks on triage games."""
from __future__ import annotations

import multiprocessing as mp
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "tools"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))


def profile_job(job: dict[str, Any]) -> dict[str, Any]:
    from bloonsim.decision_core import player as PL
    from bloonsim.decision_core import react as R
    import fast_eval as FE

    cur_think: list[dict[str, Any] | None] = [None]
    phase = ["other"]
    orig_run = R.run
    orig_defend = R.defend
    orig_kill = R.kill
    orig_answers = R.answers
    orig_think = PL.PlanPlayer._think
    orig_reserve = R.reserve

    thinks: list[dict[str, Any]] = []
    reserve_stats = {"calls": 0, "wall": 0.0, "forks": 0, "max_wall": 0.0}

    def wrap_run(*a, **kw):
        fr = sys._getframe(1)
        site = f"{fr.f_code.co_name}:{fr.f_lineno}"
        fr2 = fr.f_back
        if fr2 is not None and fr.f_code.co_name in ("fork", "check", "_race", "_counter", "_bait"):
            site = f"{fr2.f_code.co_name}:{fr2.f_lineno}->{site}"
        t0 = time.perf_counter()
        res = orig_run(*a, **kw)
        dt = time.perf_counter() - t0
        ct = cur_think[0]
        if ct is not None:
            p = phase[0]
            ct["phase_wall"][p] += dt
            ct["phase_forks"][p] += 1
            ct["phase_ticks"][p] += int(res[3].tick) - int(a[0].tick)
            ct["site_wall"][site] += dt
            ct["site_forks"][site] += 1
            ct["py_ticks"][p] += getattr(res[3], "python_ticks", 0)
            ct["max_fork"] = max(
                ct["max_fork"],
                (dt, site, int(res[3].tick) - int(a[0].tick), kw.get("ticks"), getattr(res[3], "python_ticks", 0)),
            )
        elif phase[0] == "reserve":
            reserve_stats["forks"] += 1
        return res

    def wrap_defend(*a, **kw):
        old, phase[0] = phase[0], "defend"
        t0 = time.perf_counter()
        try:
            return orig_defend(*a, **kw)
        finally:
            if cur_think[0] is not None:
                cur_think[0]["defend_wall"] += time.perf_counter() - t0
            phase[0] = old

    def wrap_kill(*a, **kw):
        tag = "race" if kw.get("race") else "kill"
        old, phase[0] = phase[0], tag
        t0 = time.perf_counter()
        try:
            return orig_kill(*a, **kw)
        finally:
            if cur_think[0] is not None:
                cur_think[0][f"{tag}_wall"] += time.perf_counter() - t0
            phase[0] = old

    def wrap_answers(*a, **kw):
        t0 = time.perf_counter()
        try:
            return orig_answers(*a, **kw)
        finally:
            if cur_think[0] is not None:
                cur_think[0]["answers_wall"] += time.perf_counter() - t0
                cur_think[0]["answers_calls"] += 1

    def wrap_reserve(*a, **kw):
        old, phase[0] = phase[0], "reserve"
        t0 = time.perf_counter()
        try:
            return orig_reserve(*a, **kw)
        finally:
            dt = time.perf_counter() - t0
            reserve_stats["calls"] += 1
            reserve_stats["wall"] += dt
            reserve_stats["max_wall"] = max(reserve_stats["max_wall"], dt)
            phase[0] = old

    def wrap_think(self, st, me, tick):
        rec = {
            "tick": int(tick),
            "round": int(st.round.current or 0),
            "phase_wall": Counter(),
            "phase_forks": Counter(),
            "phase_ticks": Counter(),
            "py_ticks": Counter(),
            "site_wall": Counter(),
            "site_forks": Counter(),
            "defend_wall": 0.0,
            "kill_wall": 0.0,
            "race_wall": 0.0,
            "answers_wall": 0.0,
            "answers_calls": 0,
            "max_fork": (0.0, "", 0, None, 0),
            "towers": (len(st.sides[me].towers), len(st.sides[1 - me].towers)),
        }
        cur_think[0] = rec
        t0 = time.perf_counter()
        try:
            return orig_think(self, st, me, tick)
        finally:
            rec["wall"] = time.perf_counter() - t0
            cur_think[0] = None
            thinks.append(rec)

    R.run = wrap_run
    R.defend = wrap_defend
    R.kill = wrap_kill
    R.answers = wrap_answers
    R.reserve = wrap_reserve
    PL.PlanPlayer._think = wrap_think

    res = FE._run_one(job)
    top = sorted(thinks, key=lambda x: -x["wall"])[:3]
    top_clean = []
    for t in top:
        top_sites = [(s, round(w, 3), t["site_forks"][s]) for s, w in t["site_wall"].most_common(5)]
        top_clean.append({
            "tick": t["tick"],
            "round": t["round"],
            "wall": round(t["wall"], 3),
            "def": round(t["defend_wall"], 3),
            "kill": round(t["kill_wall"], 3),
            "race": round(t["race_wall"], 3),
            "ans": (round(t["answers_wall"], 3), t["answers_calls"]),
            "forks": dict(t["phase_forks"]),
            "ticks": dict(t["phase_ticks"]),
            "py": dict(t["py_ticks"]),
            "sites": top_sites,
            "max_fork": (round(t["max_fork"][0], 3), *t["max_fork"][1:]),
            "tw": t["towers"],
        })
    return {
        "id": res["id"],
        "result": res["result"],
        "round": res["round"],
        "seconds": res["seconds"],
        "slowest_think_s": res["slowest_think_s"],
        "n_thinks": len(thinks),
        "reserve": {k: round(v, 3) if isinstance(v, float) else v for k, v in reserve_stats.items()},
        "top_thinks": top_clean,
    }


def main() -> int:
    import fast_eval as FE

    jobs = FE.build_jobs("triage")
    # 8 high-signal games: 2 humans, 2 real, 4 pushes on 'game' (P2, P3, P6, P7)
    sample = jobs[:2] + jobs[12:14] + [j for j in jobs[20:] if "|game|" in j["id"]]
    print(f"Profiling {len(sample)} games on 4 workers...", flush=True)
    with mp.get_context("spawn").Pool(4) as pool:
        for r in pool.imap_unordered(profile_job, sample):
            print(f"\n=== {r['id']} | {r['result']} r{r['round']} wall={r['seconds']}s slowest={r['slowest_think_s']}s thinks={r['n_thinks']} reserve={r['reserve']}", flush=True)
            for t in r["top_thinks"]:
                print(f"  t{t['tick']} r{t['round']} wall={t['wall']}s (def={t['def']}s kill={t['kill']}s race={t['race']}s ans={t['ans']}) "
                      f"forks={t['forks']} ticks={t['ticks']} py={t['py']} tw={t['tw']}", flush=True)
                print(f"    sites={t['sites']} max_fork={t['max_fork']}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
