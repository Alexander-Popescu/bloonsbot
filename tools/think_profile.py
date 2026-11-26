"""Measurement only: replay a recorded live trace through the live loop's replay mode (``run_trace``, lockstep, the
trace's tick clock, as ``tools/smoke.py`` starts it) and time every act, think and fork on the wall clock.

    tools/think_profile.py list
    tools/think_profile.py run <trace> --out <json> [--max-ticks N]
"""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import sys
import time
import traceback
from pathlib import Path
from typing import Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def traces() -> list[Path]:
    from bloonsim.league.paths import main_checkout

    return sorted((main_checkout() / "game_data" / "live_sessions").rglob("*.btrace"))


def q(xs: list[float], p: float) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    k = (len(s) - 1) * p
    lo, hi = int(math.floor(k)), int(math.ceil(k))
    return round(s[lo] + (s[hi] - s[lo]) * (k - lo), 4)


def run(path: str, out: str, max_ticks: int | None, detail: Sequence[int] = (), speed: float | None = None,
        skip_ticks: int = 0, inline: bool = False) -> None:
    """``detail``: the think ticks whose forks are described one by one (``details`` in the result). ``speed``:
    the replay in real time at that speed (None: lockstep on the trace's tick clock); ``skip_ticks``: the trace's
    ticks imported before the loop starts; ``inline``: the kill search in the think (no ``KillJob``). The forks
    of a kill job (its thread) are not in the thinks' fork lists; its counts are ``kill_jobs``."""
    import threading

    from bloonsim.decision_core import plan as P
    from bloonsim.decision_core import player as PL
    from bloonsim.decision_core import react as R
    from bloonsim.live import loop as L

    job = lambda: threading.current_thread().name == "PlanPlayer-kill"  # noqa: E731
    if inline:
        mk = PL.make_plan_player

        def mk_inline(*a, **kw):
            lp = mk(*a, **kw)
            lp.player.kill_job = None
            return lp

        PL.make_plan_player = mk_inline

    cur: list = [None]  # the think being timed
    phase = ["defend"]
    depth = [0]
    thinks: list[dict] = []
    acts: list[dict] = []
    side: dict = {}

    orig_run = R.run
    from collections import Counter

    from bloonsim.fast.rollout import Rollout

    py_why: Counter = Counter()  # the Python engine's ticks of the decider thread's Rollouts, by reason label
    orig_py = Rollout._python_tick

    def py_w(self, why):
        if not job():
            py_why[getattr(why, "label", None) or "disabled: Python engine"] += 1
        return orig_py(self, why)

    Rollout._python_tick = py_w

    def run_w(*a, **kw):
        if job():
            return orig_run(*a, **kw)
        d = depth[0]
        depth[0] += 1
        f0, p0 = R.FORKS[0], Counter(py_why)
        t0 = time.perf_counter()
        try:
            res = orig_run(*a, **kw)
        finally:
            depth[0] -= 1
        if d == 0 and cur[0] is not None:  # ticks: the ticks the rollout ran (``run``'s res[2] stops at a death)
            cur[0]["forks"].append([phase[0], round(time.perf_counter() - t0, 4), int(res[3].tick) - int(a[0].tick),
                                    R.FORKS[0] - f0 - 1, dict(py_why - p0)])  # last: Python ticks by reason
            if "detail" in cur[0]:  # what the fork is: its callers, the stream, sales, start, funding, result
                fr, callers = sys._getframe(1), []
                while fr is not None and len(callers) < 4:
                    callers.append(fr.f_code.co_name)
                    fr = fr.f_back
                st = [type(x).__name__ if type(x).__name__ != "SendBloons" else
                      f"{x.bloonset}{' camo' * bool(x.camo)}{' regrow' * bool(x.regrow)}" for x in kw.get("stream", ())]
                cnt = {s: st.count(s) for s in dict.fromkeys(st)}
                cur[0]["detail"].append({
                    "callers": callers, "by": kw.get("by"), "late": [type(x).__name__ for x in kw.get("late", ())], "start": kw.get("start", 0), "lag": kw.get("lag", 0),
                    "ticks_arg": kw.get("ticks"), "ran": int(res[3].tick) - int(a[0].tick), "whole": kw.get("whole"),
                    "stream": cnt, "ours": [type(x).__name__ for x in kw.get("ours", ())], "counter": len(kw.get(
                        "counter", ())), "need": kw.get("need"), "answer": kw.get("answer") is not None,
                    "cash_me": round(float(a[0].players[int(a[1])].cash), 1), "lost_hurt": [res[0], res[1]]})
        return res

    R.run = run_w

    def tag(name: str, fn):
        def w(*a, **kw):
            if job():
                return fn(*a, **kw)
            old, phase[0] = phase[0], name
            try:
                return fn(*a, **kw)
            finally:
                phase[0] = old
        return w

    R.kill = tag("kill", R.kill)
    R.stands = tag("stands", R.stands)

    orig_think = PL.PlanPlayer._think

    def think_w(self, st, me, tick):
        if not side:
            sd = st.sides[me]
            side.update(map=str(sd.map_name), side=str(sd.map_side), slot=int(me))
        outer = cur[0]
        rec = {"tick": int(tick), "round": int(st.round.current or 0), "forks": [], "nested": outer is not None}
        if int(tick) in detail:
            rec["detail"] = []
        cur[0] = rec if outer is None else outer
        f0, k0 = R.FORKS[0], self.kill_forks
        t0 = time.perf_counter()
        try:
            return orig_think(self, st, me, tick)
        finally:
            rec["wall"] = round(time.perf_counter() - t0, 4)
            rec["forks_all"] = R.FORKS[0] - f0
            rec["kill_forks"] = self.kill_forks - k0
            if "detail" in rec:
                rec["kill_rows"] = json.loads(json.dumps(self._kill_rows, default=str))
                rec["rows"] = [R.row_words(r) for r in self.weighing]
                Path(f"{out}.t{rec['tick']}.json").write_text(json.dumps(rec, indent=1), encoding="utf-8")
            cur[0] = outer
            if outer is None:
                thinks.append(rec)

    PL.PlanPlayer._think = think_w

    orig_decide = L.LivePlayer.decide

    def decide_w(self, req):
        n0 = len(thinks)
        t0 = time.perf_counter()
        try:
            return orig_decide(self, req)
        finally:
            acts.append({"tick": int(req.obs.tick), "kind": req.kind, "wall": round(time.perf_counter() - t0, 4),
                         "thinks": len(thinks) - n0})

    L.LivePlayer.decide = decide_w

    scratch = Path(out).with_suffix(".lat.jsonl")
    exc = None
    summ: dict = {}
    t0 = time.perf_counter()
    with open(os.devnull, "w") as dn, contextlib.redirect_stdout(dn):
        try:
            summ = L.run_trace(str(path), workers=0, fast=speed is None, speed=speed or 1.0, max_ticks=max_ticks,
                               skip_ticks=skip_ticks, log_path=str(scratch))
        except Exception as e:  # noqa: BLE001 - reported
            exc = f"{type(e).__name__}: {e} | {traceback.format_exc().strip().splitlines()[-3:]}"
    wall = time.perf_counter() - t0
    rows = []
    if scratch.is_file():
        rows = [json.loads(ln) for ln in scratch.read_text(encoding="utf-8").splitlines() if ln.strip()]
    dticks = [r["tick"] for r in rows]
    gaps = [b - a for a, b in zip(dticks, dticks[1:])]
    tticks = [t["tick"] for t in thinks]
    tgaps = [b - a for a, b in zip(tticks, tticks[1:])]
    tw = [t["wall"] for t in thinks]
    aw = [a["wall"] for a in acts]
    mp = side.get("map") or summ.get("map")
    pf = P.PLANS_DIR / f"{mp}.json"
    has_plan = False
    if pf.is_file():
        try:
            has_plan = bool(json.loads(pf.read_text(encoding="utf-8")).get(side.get("side")))
        except ValueError:
            has_plan = False

    def brief(t: dict) -> dict:
        by: dict = {}
        for ph, w, tk, nest, *_py in t["forks"]:
            b = by.setdefault(ph, {"n": 0, "ticks": [], "wall": 0.0, "nested": 0})
            b["n"] += 1
            b["ticks"].append(tk)
            b["wall"] = round(b["wall"] + w, 4)
            b["nested"] += nest
        return {"tick": t["tick"], "round": t["round"], "wall": t["wall"], "forks_all": t["forks_all"],
                "kill_forks": t["kill_forks"], "by_phase": by}

    res = {
        "trace": str(path), "size": Path(path).stat().st_size, "map": mp, "side": side.get("side"),
        "slot": side.get("slot", summ.get("player")), "plan_file": pf.is_file(), "plan_side": has_plan,
        "python_ticks": dict(py_why.most_common()),  # the decider's Rollouts' Python engine ticks by reason
        "ticks": summ.get("ticks"), "frames": summ.get("frames"), "replay_wall_s": round(wall, 1),
        "decisions": len(rows), "acts": len(acts), "thinks": len(thinks),
        "forks": (summ.get("player_report") or {}).get("forks_run"),
        "kill_forks": (summ.get("player_report") or {}).get("kill_forks"),
        "think_max": max(tw, default=None), "think_p95": q(tw, 0.95), "think_p50": q(tw, 0.5),
        "think_over_100ms": sum(1 for x in tw if x > 0.1), "think_over_400ms": sum(1 for x in tw if x > 0.4),
        "think_over_1500ms": sum(1 for x in tw if x > 1.5), "speed": speed, "skip_ticks": skip_ticks,
        "inline": inline, "kill_jobs": (summ.get("player_report") or {}).get("kill_jobs"),
        "act_max": max(aw, default=None), "act_p95": q(aw, 0.95), "act_over_100ms": sum(1 for x in aw if x > 0.1),
        "act_wall_sum_s": round(sum(aw), 2),
        # real time: a dispatch every 100 ms; an act of w s takes the slots of ceil(w / 0.1) dispatches
        "slots_lost": sum(max(0, math.ceil(w * 10.0) - 1) for w in aw),
        "busy_share": None if not summ.get("ticks") else round(sum(aw) / (summ["ticks"] / 60.0), 4),
        "max_dispatch_gap_ticks": max(gaps, default=None), "max_think_gap_ticks": max(tgaps, default=None),
        "max_act_in_ticks": None if not aw else round(max(aw) * 60.0, 1),
        "exception": exc, "warm_up_error": summ.get("warm_up_error"), "loop_errors": summ.get("errors"),
        "first_errors": summ.get("first_errors"),
        "kill_thinks": sum(1 for t in thinks if t["kill_forks"]),
        "kills": (summ.get("player_report") or {}).get("kills"),
        "slowest": [brief(t) for t in sorted(thinks, key=lambda t: -t["wall"])[:5]],
        "details": [{**brief(t), "forks": t["detail"], "kill_rows": t.get("kill_rows")} for t in thinks
                    if "detail" in t],
        "report": {k: v for k, v in (summ.get("player_report") or {}).items() if k in ("kill_think_s",
                   "slowest_think_s", "reactions", "kills", "steps_played", "plan_steps", "kill_checks")},
    }
    Path(out).write_text(json.dumps(res, indent=1, default=str) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in res.items() if k not in ("slowest", "details")}, default=str))


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    r = sub.add_parser("run")
    r.add_argument("trace")
    r.add_argument("--out", required=True)
    r.add_argument("--max-ticks", type=int, default=None)
    r.add_argument("--detail", type=int, nargs="*", default=(), help="think ticks whose forks are described")
    r.add_argument("--speed", type=float, default=None, help="real time at this speed (default: lockstep)")
    r.add_argument("--skip-ticks", type=int, default=0, help="trace ticks imported before the loop starts")
    r.add_argument("--inline", action="store_true", help="the kill search in the think (no kill job)")
    b = sub.add_parser("batch", help="each trace in its own process, one after the other")
    b.add_argument("out_dir")
    b.add_argument("traces", nargs="+")
    b.add_argument("--timeout", type=float, default=280.0)
    t = sub.add_parser("table", help="the per-trace table and the five slowest thinks of these result files")
    t.add_argument("files", nargs="+")
    a = ap.parse_args()
    if a.cmd == "table":
        allt = []
        for f in a.files:
            r = json.loads(Path(f).read_text(encoding="utf-8"))
            name = Path(r["trace"]).parents[2].name
            print(f"| {name} | {r['map']} | {r['side']} | {'yes' if r['plan_side'] else 'no'} | {r['ticks']} | "
                  f"{r['thinks']} | {r['forks']} | {r['think_max']} | {r['think_p95']} | {r['think_over_100ms']} | "
                  f"{r['think_over_400ms']} | {r.get('slots_lost')} | {r.get('busy_share')} | {r['max_act_in_ticks']} | "
                  f"{r['max_think_gap_ticks']} | {'none' if not r['exception'] else r['exception'][:60]} | "
                  f"{r['loop_errors']} | {r['replay_wall_s']} |")
            allt += [(s["wall"], name, s) for s in r["slowest"]]
        for w, name, s in sorted(allt, key=lambda x: -x[0])[:5]:
            print(name, json.dumps(s))
        return 0
    if a.cmd == "batch":
        import subprocess

        for t in a.traces:
            name = Path(t).parents[2].name
            try:
                p = subprocess.run([sys.executable, __file__, "run", t, "--out", str(Path(a.out_dir) / f"{name}.json")],
                                   capture_output=True, text=True, timeout=a.timeout, check=False)
                print(name, p.returncode, (p.stdout + p.stderr).strip()[-300:], flush=True)
            except subprocess.TimeoutExpired:
                print(name, "TIMEOUT", a.timeout, flush=True)
        return 0
    if a.cmd == "list":
        for p in traces():
            print(p.stat().st_size, p)
        return 0
    run(a.trace, a.out, a.max_ticks, a.detail, a.speed, a.skip_ticks, a.inline)
    return 0


if __name__ == "__main__":
    sys.exit(main())
