"""The aimed towers' replay against the record: per round the record's lost lives, the simulator's field leaks and the
pops of the seat's Dartling Guns / Mortars, and the first tick the seat's lives depart from the record.

    python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/probe_aim.py MATCH:SEAT [MATCH:SEAT ...]
        [--dataset DIR] [--rounds N] [--aim-fill hold|linear|linear_last] [--aim-engine shared|named]
        [--out FILE.json]

The control replay of ``tools/probe_pops.py`` (``trace.propos.replay_record``: the record's round starts, seeds, cash
and lives imposed, the Python reference engine). The record carries no pop counter (no replay event counts pops):
its per-round figure is the lives the seat lost (event 9), compared with the lives the simulator's field leaked.
``first departure``: the first tick ``t`` at which the simulator's leaked lives so far differ from the record's lost
lives at every tick within ``DEPART_WINDOW`` of ``t`` (leak timing jitter), before the record's last lives change.
``--aim-fill``: the reconstruction of the cursor between the recorded aim samples (``trace.inputs.fill_aims``, set
as ``trace.inputs.AIM_FILL`` in this process); default ``trace.inputs.AIM_FILL``.
"""

from __future__ import annotations

import argparse
import bisect
import functools
import json
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

print = functools.partial(print, flush=True)  # noqa: A001

AIMED = ("DartlingGun", "MortarTower")
DEPART_WINDOW = 30


def _dataset(ds: str | None) -> str:
    if ds:
        return ds
    from bloonsim.league import paths

    d = paths.records_dir()
    if d is None:
        from bloonsim.trace.dataset import default_dataset_dir

        d = default_dataset_dir()
    return str(d)


def named_aim() -> None:
    """``--aim-engine named`` (probe only, this process): a SetAimPoint aims only the tower it names, the engine before
    [aim-shared] (every Dartling of the field turns to the point)."""
    from bloonsim.match import actions as A
    from bloonsim.match import match as M

    def do_aim(ms: Any, gd: Any, ctx: Any, sa: Any, reject: Any) -> Any:
        from bloonsim.engine.towers import set_manual_target
        from bloonsim.f32 import f32

        t, why = M._find_tower(ms, sa.player, sa.action.tower_id)
        if t is None:
            return reject(why)
        set_manual_target(t, f32(sa.action.x), f32(sa.action.y))
        t.flags["hand_aimed"] = True
        return M._ok(ctx, sa, tower_id=t.id)

    M._DISPATCH[A.SetAimPoint] = do_aim


def probe(ds: str, mid: str, seat: int, rounds: int | None, aim_fill: str | None) -> dict[str, Any]:
    from bloonsim.players.pro import load_records
    from bloonsim.trace import dataset as DS
    from bloonsim.trace import inputs as I
    from bloonsim.trace import propos as P

    rec = load_records(ds)[mid]
    off = int(rec.get("tick_offset") or 0)
    acts = DS.load_inputs(Path(ds), mid)[0]
    if aim_fill is not None:
        I.AIM_FILL = aim_fill  # replay_record fills a replay record's aims with it
    aim_fill = I.AIM_FILL
    gd = P.game_data(rec)
    rst = {int(r["round"]): int(r["start"][0]) - off for r in rec.get("rounds") or []
           if (r.get("start") or [None])[0] is not None}
    lives = sorted((int(t) - off, int(n)) for t, n in (rec.get("lives") or {}).get(str(seat)) or [])
    last_change = lives[-1][0] if lives else 0
    end = max(int(a.tick) for a in acts)
    if rounds:
        cut = rst.get(rounds + 1)
        if cut is not None:
            end = min(end, cut)
    end = min(end, last_change + 600) if lives else end
    want = sorted(set(range(0, end + 1, 30)) | {v for v in rst.values() if v <= end})
    types: dict[int, str] = {}
    pops_at: dict[int, dict[int, float]] = {}
    latest: list[dict[int, float]] = [{}]

    def on_state(t: int, ms: Any) -> None:
        side = ms.sides[seat]
        for tid, tw in side.towers.items():
            types.setdefault(int(tid), tw.type_name)
        cur = dict(side.stats.get("pops_by_tower") or {})
        latest[0] = cur
        if t in rst.values():
            pops_at[t] = cur

    t0 = time.perf_counter()
    recon = P.replay_record(rec, acts, gd, want, until=end, withdrawals=True, dataset=ds, on_state=on_state)
    leaked = recon.leaked
    pops_last = latest[0]
    ticks = [t for t, _ in lives]

    def rec_lost(t: int) -> int:
        i = bisect.bisect_right(ticks, t) - 1
        return lives[0][1] - (lives[i][1] if i >= 0 else lives[0][1])

    def sim_leak(t: int) -> int:
        t = min(t, len(leaked) - 1)
        return int(leaked[t][seat]) if t >= 0 else 0

    depart = None
    stop = min(last_change, len(leaked) - 1)
    for t in range(0, stop + 1):
        s = sim_leak(t)
        if s == rec_lost(t):
            continue
        if any(s == rec_lost(u) for u in range(max(0, t - DEPART_WINDOW), t + DEPART_WINDOW + 1)):
            continue
        depart = t
        break
    rows = []
    last = len(leaked) - 1
    for rn in sorted(rst):
        a0, a1 = rst[rn], rst.get(rn + 1)
        if a0 > min(end, last):
            break
        partial = a1 is None or a1 > last
        if partial:  # the last round played: up to where the replay stopped (a death ends it at the record's tick)
            a1 = last
            if a1 not in pops_at:
                pops_at[a1] = pops_last
        if a1 <= a0:
            break
        p0, p1 = pops_at.get(a0, {}), pops_at.get(a1, {})
        aimed = {k: float(p1.get(k, 0)) - float(p0.get(k, 0)) for k in set(p1) | set(p0)
                 if types.get(int(k)) in AIMED}
        allp = sum(float(p1.get(k, 0)) - float(p0.get(k, 0)) for k in set(p1) | set(p0))
        rows.append({"round": rn, "start": a0, "record_lost": rec_lost(a1) - rec_lost(a0),
                     "sim_leaked": sim_leak(a1) - sim_leak(a0), "aimed_pops": int(sum(aimed.values())),
                     "all_pops": int(allp), "partial": partial})
        if partial:
            break
    r_of = (lambda t: max((k for k, v in rst.items() if v <= t), default=0))
    return {"match": mid, "seat": seat, "aim_fill": aim_fill, "end": end, "ended": recon.end_tick,
            "wall_s": round(time.perf_counter() - t0, 1), "first_departure": depart,
            "first_departure_round": None if depart is None else r_of(depart),
            "record_last_lives_change": last_change, "record_final_lives": lives[-1][1] if lives else None,
            "sim_final_leaked": sim_leak(len(leaked) - 1), "rounds": rows,
            "rejected_seat": [x for x in recon.rejected if x["player"] == seat][:10]}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("seats", nargs="+", help="MATCH:SEAT")
    ap.add_argument("--dataset", default=None)
    ap.add_argument("--rounds", type=int, default=None, help="stop at the start of round N+1")
    ap.add_argument("--aim-fill", default=None, choices=("hold", "linear", "linear_last"))
    ap.add_argument("--aim-engine", default="shared", choices=("shared", "named"),
                    help="named: a SetAimPoint aims only the tower it names (the engine before [aim-shared])")
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    if a.aim_engine == "named":
        named_aim()
    ds = _dataset(a.dataset)
    res = []
    for x in a.seats:
        mid, s = x.split(":")
        r = probe(ds, mid, int(s), a.rounds, a.aim_fill)
        r["aim_engine"] = a.aim_engine
        res.append(r)
        print(f"{mid} p{s} fill {r['aim_fill']}: first departure {r['first_departure']} (round "
              f"{r['first_departure_round']}), record final lives {r['record_final_lives']} (last change "
              f"{r['record_last_lives_change']}), sim leaked {r['sim_final_leaked']}, wall {r['wall_s']} s")
        print("   round: record lost / sim leaked / aimed pops / all pops: " + "; ".join(
            f"r{w['round']}{'*' if w['partial'] else ''} {w['record_lost']}/{w['sim_leaked']}/{w['aimed_pops']}/"
            f"{w['all_pops']}" for w in r["rounds"]) + "   (* = the last round, up to where the replay stopped)")
        if r["rejected_seat"]:
            print(f"   seat's rejected inputs (first 10): {r['rejected_seat']}")
        if a.out:
            Path(a.out).write_text(json.dumps(res, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
