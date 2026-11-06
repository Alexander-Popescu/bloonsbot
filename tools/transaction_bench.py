"""W2 / W8 offline benches over the recorded live sessions (``game_data/live_sessions/<id>/``). Nothing launches the
game; everything reads the session's ``act.jsonl`` / ``dec.jsonl.gz`` / ``traces/validation/*.btrace``.

    python tools/transaction_bench.py acts   [--sessions e10_match2 ...]        # the recorded enactor
    python tools/transaction_bench.py replay [--sessions ...]                   # the W8 Runner's scheduler offline
    python tools/transaction_bench.py belief [--sessions ...] [--every 1200]    # W2 belief vs trace
    (also reachable as ``tools/enact_bench.py tx|replay|belief ...``)

* ``acts`` (SPEC §2.6): per session ``{steps, dropped (reason "dropped:" / status dropped), superseded,
  submit_to_input_ms p50/p95, submit_to_effect_ms p50/p95, bursts: [(n_sends, first t_submit -> last t_verified s)]}``
  of the recorded ``act.jsonl`` (a burst: one decision's SendBloons rows).
* ``replay``: the same decisions' actions (the act log's rows grouped by decision, in submit order) as one
  :class:`bloonsim.live.transaction.Transaction` each, driven through :class:`~bloonsim.live.transaction.Runner`
  over a :class:`~bloonsim.live.enact.FakeEnactor` on a virtual clock (input 0.05 s, work 0.1 s per step; the
  recorded decisions' submit times; send gaps from ``decision.burst.human_gap_s``, others from the executor
  table's median): steps dropped, p50 / p95 submit-to-input, the 10-send burst completion time.
* ``belief`` (PLAN §3A acceptance): the live importer over the whole trace; at every round start and every
  ``--every`` ticks both boards as the decision log writes them (``declog._board``) against the trace frame's live
  towers by (type, p1, p2): diff rows, aircraft rows; at every net tick of his mirror the cash the Observation
  showed before it (the previous net tick's value: the old belief) and ``Importer.cash_estimate`` against the new
  net-tick value: share within $100; our Ace's flight path against the frame's record; the ability timers at the
  recorded UseAbility ticks.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any, Iterable, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def sessions_dir() -> Path:
    """The git-ignored sessions folder: this checkout's, else the main checkout's (a worktree under ``<main>/wt/``)."""
    for base in (ROOT, *ROOT.parents):
        d = base / "game_data" / "live_sessions"
        if d.is_dir():
            return d
    return ROOT / "game_data" / "live_sessions"


#: the recorded live matches (PLAN §0): E10 matches 2-22 with the replays 7b / 7c / 9b / 10b, and the v2 matches
SESSIONS = tuple([f"e10_match{i}" for i in range(2, 13)] + ["e10_match7b", "e10_match7c", "e10_match9b", "e10_match10b"]
                 + ["e10_match13_ceramic", "e10_match14_ceramic", "e10_match15_ceramic", "e10_match16_ceramic",
                    "e10_match17_ceramic", "e10_match18_ceramic", "e10_match19_moab", "e10_match20_ceramic",
                    "e10_match21_ceramic", "e10_match22_ceramic", "arena_20261106T040549Z",
                    "arena_20261106T043203Z"])


def trace_of(sd: Path) -> Path | None:
    vs = sorted((sd / "traces" / "validation").glob("*.btrace"))
    return vs[0] if vs else None


def read_acts(sd: Path) -> list[dict[str, Any]]:
    p = sd / "act.jsonl"
    if not p.is_file():
        return []
    out = []
    with p.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    return out


def q(xs: Sequence[float], p: float) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    k = (len(s) - 1) * p
    lo, hi = int(math.floor(k)), int(math.ceil(k))
    return round(s[lo] + (s[hi] - s[lo]) * (k - lo), 2)


# ------------------------------------------------------------------------------------------------------------------
# acts: the recorded enactor
# ------------------------------------------------------------------------------------------------------------------
def _dropped(r: dict[str, Any]) -> bool:
    return str(r.get("reason") or "").startswith("dropped") or r.get("status") == "dropped" or bool(r.get("dropped"))


def act_stats(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    rows = [r for r in rows if r.get("kind") != "CollectAt"]
    s2i = [1000.0 * (r["t_first_input"] - r["t_submit"]) for r in rows
           if r.get("t_first_input") is not None and r.get("t_submit") is not None]
    s2e = [1000.0 * (r["t_verified"] - r["t_submit"]) for r in rows
           if r.get("t_verified") is not None and r.get("t_submit") is not None and r.get("ok")]
    bursts = []
    by_dec: dict[Any, list[dict[str, Any]]] = {}
    for r in rows:
        if r.get("kind") == "SendBloons":
            by_dec.setdefault(r.get("decision"), []).append(r)
    for _d, rs in sorted(by_dec.items(), key=lambda kv: str(kv[0])):
        if len(rs) < 2:
            continue
        t0 = min(float(r["t_submit"]) for r in rs if r.get("t_submit") is not None)
        tv = [float(r["t_verified"]) for r in rs if r.get("t_verified") is not None]
        bursts.append((len(rs), round(max(tv) - t0, 2) if len(tv) == len(rs) else None))
    return {"steps": len(rows), "dropped": sum(1 for r in rows if _dropped(r)),
            "superseded": sum(1 for r in rows if "superseded" in str(r.get("reason") or "")),
            "submit_to_input_ms": {"p50": q(s2i, 0.5), "p95": q(s2i, 0.95), "n": len(s2i)},
            "submit_to_effect_ms": {"p50": q(s2e, 0.5), "p95": q(s2e, 0.95), "n": len(s2e)},
            "bursts": bursts[:12], "bursts_n": len(bursts)}


# ------------------------------------------------------------------------------------------------------------------
# replay: the W8 Runner's scheduler over the recorded decisions
# ------------------------------------------------------------------------------------------------------------------
_ACTION_RE = re.compile(r"^(\w+)\((.*)\)$")


def parse_action(text: str) -> Any:
    """The engine action of an act row's ``action`` repr (``PlaceTower(tower='BananaFarm', x=22.0, y=26.0)``)."""
    import ast

    from bloonsim.match import actions as A

    m = _ACTION_RE.match(str(text).strip())
    if not m:
        return None
    cls = getattr(A, m.group(1), None)
    if cls is None:
        return None
    try:
        call = ast.parse(f"f({m.group(2)})", mode="eval").body
        kw = {k.arg: ast.literal_eval(k.value) for k in call.keywords}  # type: ignore[attr-defined]
        return cls(**kw)
    except Exception:  # noqa: BLE001 - an action the parser cannot rebuild is skipped
        return None


def replay_session(rows: Sequence[dict[str, Any]], *, input_s: float = 0.05, work_s: float = 0.1) -> dict[str, Any]:
    """The act log's decisions as transactions through :class:`Runner` on a virtual clock (module docstring)."""
    from bloonsim.live.transaction import Runner, VirtualEnactor, transaction_of

    acts = [r for r in rows if r.get("kind") != "CollectAt" and r.get("t_submit") is not None]
    by_dec: dict[Any, list[dict[str, Any]]] = {}
    for r in acts:
        by_dec.setdefault((r.get("decision"), r.get("tick")), []).append(r)
    clock = [0.0]
    enact = VirtualEnactor(lambda: clock[0], input_s=input_s, work_s=work_s)
    runner = Runner(enact, lambda: clock[0])
    decs = sorted(by_dec.items(), key=lambda kv: min(float(r["t_submit"]) for r in kv[1]))
    if not decs:
        return {"steps": 0}
    t_base = min(float(r["t_submit"]) for _k, rs in decs for r in rs)
    queue = []
    for (dec, tick), rs in decs:
        rs = sorted(rs, key=lambda r: (float(r["t_submit"]), r.get("seq") or 0))
        a = [parse_action(r.get("action", "")) for r in rs]
        a = [x for x in a if x is not None]
        if a:
            queue.append((float(rs[0]["t_submit"]) - t_base, transaction_of(a, int(tick or 0), int(dec or 0))))
    # the 10-send burst (PLAN §3F target; no recorded decision sent 10): the session's most sent set x 10, 30 s
    # after its last decision, alone on the runner
    sets = Counter(r.get("action") for r in acts if r.get("kind") == "SendBloons")
    send = parse_action(sets.most_common(1)[0][0]) if sets else None
    if send is None:
        from bloonsim.match.actions import SendBloons

        send = SendBloons("PinkGroup1")
    t_burst = (queue[-1][0] if queue else 0.0) + 30.0
    queue.append((t_burst, transaction_of([send] * 10, 0, 10 ** 6)))
    results = []
    dt = 1.0 / 60.0
    i = 0
    end = (queue[-1][0] if queue else 0.0) + 120.0
    while clock[0] <= end and (i < len(queue) or runner.busy()):
        while i < len(queue) and queue[i][0] <= clock[0]:
            runner.start(queue[i][1], None)
            i += 1
        enact.advance(clock[0])
        results.extend(runner.on_frame(None))
        clock[0] += dt
    results.extend(runner.poll())  # finals outside on_frame (none expected)
    s2i = [1000.0 * (r.t_input - r.t_submit) for r in results if r.t_input is not None]
    bursts = []
    for tx_id, steps in runner.history().items():
        sends = [r for r in steps if r.kind == "SendBloons"]
        if len(sends) >= 2 and all(r.t_effect is not None for r in sends):
            bursts.append((len(sends), round(max(r.t_effect for r in sends) - min(r.t_submit for r in sends), 2)))
    tens = [b for n, b in bursts if n >= 10]
    s2i = [1000.0 * (r.t_input - r.t_submit) for r in results if r.t_input is not None and not r.tx.endswith("d1000000")]
    t_q = {tx.id: t for t, tx in queue}
    d2i = [1000.0 * (r.t_input - t_q[r.tx]) for r in results if r.t_input is not None and r.tx in t_q
           and not r.tx.endswith("d1000000")]
    return {"steps": len(results) - 10, "dropped": sum(1 for r in results if r.status == "dropped"),
            "superseded": sum(1 for r in results if "supersed" in r.reason),
            "failed": sum(1 for r in results if r.status == "failed"),
            "submit_to_input_ms": {"p50": q(s2i, 0.5), "p95": q(s2i, 0.95), "n": len(s2i)},
            "decision_to_input_ms": {"p50": q(d2i, 0.5), "p95": q(d2i, 0.95)},
            "bursts_n": len(bursts), "burst_10_s": max(tens) if tens else None,
            "burst_max": max(bursts) if bursts else None}


# ------------------------------------------------------------------------------------------------------------------
# belief: the importer against the trace
# ------------------------------------------------------------------------------------------------------------------
_ABILITY_RE = re.compile(r"UseAbility\(tower_id=(\d+), slot=(\w+)")


def belief_session(sd: Path, *, every: int = 1200, max_s: float | None = None) -> dict[str, Any]:
    from bloonsim.decision.declog import _board
    from bloonsim.engine import aircraft as air
    from bloonsim.live.importer import Importer, LiveContext, snapshots_of
    from bloonsim.live.state import state_from_importer
    from bloonsim.trace.dataset import open_context

    trace = trace_of(sd)
    if trace is None:
        return {"error": "no trace"}
    t_start = time.perf_counter()
    tc = open_context(str(trace))
    ctx = LiveContext.from_trace_context(tc)
    imp = Importer(ctx)
    me = ctx.local_slot if ctx.local_slot in (0, 1) else 0
    him = 1 - me
    names, gd = ctx.names, ctx.gd
    abil = []
    for r in read_acts(sd):
        m = _ABILITY_RE.search(str(r.get("action", "")))
        if m and r.get("tick") is not None:
            abil.append((int(r["tick"]), int(m.group(1)), None if m.group(2) == "None" else int(m.group(2)),
                         bool(r.get("ok"))))
    abil.sort()
    ab_i = 0
    ab_out = []
    checks = diff_rows = air_rows = 0
    diffs: list[str] = []
    skipped: Counter = Counter()
    flight_n = flight_bad = 0
    cash: list[tuple[int, float, float, float, float]] = []
    last_round = -1
    next_t: int | None = None
    for snap in snapshots_of(tc.trace.frames()):
        pre_seen = imp.net_seen[him]
        pre_synced = imp.net_synced[him]
        pre_mirror = float(imp.ms.players[him].cash)
        pre_est = imp.cash_estimate(him) if imp.tick is not None else pre_mirror
        pre_nc = imp.cash_estimate(him, lag_ticks=0) if imp.tick is not None else pre_mirror
        imp.update(snap)
        T = int(imp.tick)
        if pre_seen is not None and imp.net_seen[him] != pre_seen and pre_synced is not None \
                and imp.net_synced[him] is not None:
            cash.append((T, float(imp.net_synced[him][0]), float(pre_synced[0]), pre_mirror, float(pre_est),
                         float(pre_nc), int(imp.ms.round.current)))
        while ab_i < len(abil) and abil[ab_i][0] <= T:
            tk, tid, slot, ok = abil[ab_i]
            ab_i += 1
            obs = state_from_importer(imp, me, T, base=False).obs
            tv = next((t for t in obs.my_board.towers if t.id == tid), None)
            rd = None if tv is None else dict(tv.ability_ready or ())
            left = None if rd is None else (rd.get(slot) if slot is not None else (min(rd.values()) if rd else None))
            ab_out.append((tk, tid, slot, ok, left))
        rnd = int(imp.ms.round.current)
        if not (rnd > last_round or (next_t is not None and T >= next_t)):
            continue
        last_round, next_t = max(rnd, last_round), T + int(every)
        checks += 1
        obs = state_from_importer(imp, me, T, base=False).obs
        for s, bv in ((me, obs.my_board), (him, obs.opponent_board)):
            fr = snap.frames.get(s)
            if fr is None or bv.towers is None:
                continue
            truth: Counter = Counter()
            for t in fr.towers:
                if t["removed"]:
                    continue
                nm = names.tower(int(t["type"]))
                if nm not in gd.towers:
                    skipped[nm] += 1
                    continue
                truth[(nm, int(t["ul0"]), int(t["ul1"]))] += 1
            bel = Counter((str(r[0]), int(r[1]), int(r[2])) for r in (_board(bv) or ()))
            miss, extra = truth - bel, bel - truth
            n = sum(miss.values()) + sum(extra.values())
            diff_rows += n
            # the rows the decision log wrote before W2 fix 2 (``_board`` listed the aircraft): each one an extra row
            air_rows += sum(1 for t in bv.towers if getattr(t, "kind", "tower") == "aircraft")
            if n and len(diffs) < 6:
                diffs.append(f"t{T} r{rnd} {'me' if s == me else 'him'} missing {dict(miss)} extra {dict(extra)}")
            if s == me and fr.aircraft:
                views = {t.id: t for t in bv.towers}
                for a in fr.aircraft:
                    if a["removed"] or "mode" not in a:
                        continue
                    pid = imp.tower_ids[me].get(int(a["parent_id"]))
                    if pid is None or pid not in views:
                        continue
                    want = int(a["path_index"]) if int(a["mode"]) == air.FOLLOW_PATH else None
                    flight_n += 1
                    got = views[pid].flight_path
                    if want is not None and got != want:
                        flight_bad += 1
        if max_s is not None and time.perf_counter() - t_start > max_s:
            break
    within = lambda col: (round(sum(1 for c in cash if abs(c[col] - c[1]) <= 100.0) / len(cash), 4)  # noqa: E731
                          if cash else None)
    return {"trace": trace.name, "ticks": imp.tick, "checks": checks, "diff_rows": diff_rows,
            "diff_rows_before": diff_rows + air_rows, "diffs": diffs, "skipped_types": dict(skipped),
            "cash_n": len(cash), "cash_within_100_synced": within(2), "cash_within_100_mirror": within(3),
            "cash_within_100_estimate": within(4), "cash_within_100_lag0": within(5), "cash_lag": imp.cash_lag[him],
            "cash_abs_p95_estimate": q([abs(c[4] - c[1]) for c in cash], 0.95),
            "cash_bias_p50_estimate": q([c[4] - c[1] for c in cash], 0.5),
            "cash_within_n": [sum(1 for c in cash if abs(c[2] - c[1]) <= 100.0),
                              sum(1 for c in cash if abs(c[4] - c[1]) <= 100.0)],
            "flight_n": flight_n, "flight_bad": flight_bad,
            "abilities": {"n": len(ab_out), "ready_at_decision": sum(1 for a in ab_out if a[4] == 0.0),
                          "unknown": sum(1 for a in ab_out if a[4] is None),
                          "ok_and_ready": sum(1 for a in ab_out if a[3] and a[4] == 0.0),
                          "ok": sum(1 for a in ab_out if a[3]), "first": ab_out[:4]},
            "wall_s": round(time.perf_counter() - t_start, 1)}


# ------------------------------------------------------------------------------------------------------------------
def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("mode", choices=("acts", "tx", "replay", "belief"))
    p.add_argument("--sessions", nargs="*", default=None)
    p.add_argument("--every", type=int, default=1200)
    p.add_argument("--max-s", type=float, default=None, help="belief: stop a session after this many wall seconds")
    p.add_argument("--out", default=None, help="write the JSON report here")
    a = p.parse_args(argv)
    base = sessions_dir()
    names = a.sessions or [s for s in SESSIONS if (base / s).is_dir()]
    report: dict[str, Any] = {}
    for name in names:
        sd = base / name
        if not sd.is_dir():
            report[name] = {"error": "absent"}
            continue
        try:
            if a.mode in ("acts", "tx"):
                report[name] = act_stats(read_acts(sd))
            elif a.mode == "replay":
                report[name] = replay_session(read_acts(sd))
            else:
                report[name] = belief_session(sd, every=a.every, max_s=a.max_s)
        except Exception as e:  # noqa: BLE001 - one broken session is reported, the rest go on
            report[name] = {"error": f"{type(e).__name__}: {e}"}
        print(name, json.dumps(report[name], default=str), flush=True)
    if a.out:
        Path(a.out).write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
