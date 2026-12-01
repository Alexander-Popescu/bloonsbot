"""Quick diagnostic profiler for slowest thinks and visible-wealth push deaths."""
import sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from bloonsim.decision_core import react as R
from bloonsim.decision_core import player as PL
import fast_eval as FE

# Monkey-patch react.defend, react.kill, react.reserve to time each call
stats = {"defend": [], "kill": [], "reserve": [], "licensed": []}
_orig_defend = R.defend
_orig_kill = R.kill
_orig_reserve = R.reserve
_orig_licensed = R.licensed

def _wrap(name, fn):
    def wrapped(*a, **kw):
        f0 = R.forks_here()
        t0 = time.perf_counter()
        res = fn(*a, **kw)
        dt = time.perf_counter() - t0
        df = R.forks_here() - f0
        rnd = int(a[0].round.current or 0) if a else -1
        tick = int(a[0].tick) if a else -1
        extra = ""
        if name == "defend" and len(a) > 6 and isinstance(a[6], list) and a[6]:
            r0 = a[6][0]
            taken = [r["what"] for r in a[6] if r.get("state") == "taken"]
            extra = f"base_lost={r0.get('lost')} his={r0.get('his')} rows={len(a[6])} taken={taken[:1]}"
        elif name == "reserve":
            extra = f"res={res[0]:.0f} prom={None if res[1] is None else (len(res[1][0]), res[1][1])}"
        elif name == "kill":
            extra = f"k={'YES' if res is not None else 'no'}"
        stats[name].append((dt, df, rnd, tick, extra))
        return res
    return wrapped

R.defend = _wrap("defend", _orig_defend)
R.kill = _wrap("kill", _orig_kill)
R.reserve = _wrap("reserve", _orig_reserve)
R.licensed = _wrap("licensed", _orig_licensed)

def run_id(target_id: str):
    for k in stats:
        stats[k].clear()
    jobs = {j["id"]: j for j in FE.build_jobs("triage")}
    job = jobs[target_id]
    res = FE._run_one(job)
    print(f"\n=== {target_id} === result={res['result']} r={res['round']} lives={res['lives']} wall={res['seconds']}s slow={res['slowest_think_s']:.3f}s")
    for name in ("defend", "kill", "reserve", "licensed"):
        xs = stats[name]
        tot_t = sum(x[0] for x in xs)
        tot_f = sum(x[1] for x in xs)
        top = sorted(xs, key=lambda x: -x[0])[:5]
        print(f"  {name}: calls={len(xs)} total_t={tot_t:.2f}s total_forks={tot_f}")
        for dt, df, rnd, tick, extra in top:
            if dt >= 0.15:
                print(f"    {dt:.3f}s ({df:3d} forks) r{rnd} t{tick} {extra}")

if __name__ == "__main__":
    targets = sys.argv[1:] or [
        "real|rush_engineer|in_ruins|0",
        "push_vis|P2|game|0",
        "push_vis|P3|game|0",
        "push_vis|P6|interchange|0",
    ]
    for tid in targets:
        run_id(tid)
