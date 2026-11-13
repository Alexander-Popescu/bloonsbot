"""The send lag measured, not fitted: leaks of untouched bloons in the control replay against the record's lives events.

    python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/probe_lag.py run --n 12 --skip 0 --out FILE.json
        [--ids A,B] [--max-round 6] [--send-lag 0]
    python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/probe_lag.py agg FILE1.json,FILE2.json [--pairs]

``run``: for each record (pool records in sorted order, ``--skip`` / ``--n``; or ``--ids``) the control replay
(``trace.propos.replay_record``: the record's round starts, seeds, cash, lives imposed; Python engine; ``--send-lag``
default 0) to the start of round ``--max-round`` + 1. Every bloon of both fields is followed tick by tick; a bloon is
*untouched* when it was first seen at the track's start (not a child), its type and health never changed and it never
carried a status. The sim's leaks of a field are merged by tick and cut into clusters (a gap of more than
:data:`GAP` ticks); a cluster whose leaks are all untouched and all sent (or all natural) is compared with the
record's lives drops in ``[first - WIN, last + WIN]``: when the drop sizes are the same sequence, leak i pairs with
drop i (``delta`` = record tick - sim tick); when only the sums agree, the first and last pair (``ends``).

``agg``: the distribution of delta overall and by kind (sent / natural), bloon type, round, map, sender (host /
guest), position in its cluster.
"""

from __future__ import annotations

import argparse
import functools
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

print = functools.partial(print, flush=True)  # noqa: A001

GAP = 45
WIN = 75


def _dataset(ds: str | None) -> str:
    if ds:
        return ds
    try:
        from bloonsim.league.pool import load_pool

        ds = str((load_pool().get("dataset") or {}).get("path") or "")
    except Exception:  # noqa: BLE001
        ds = ""
    if not ds:
        from bloonsim.trace.dataset import default_dataset_dir

        ds = str(default_dataset_dir())
    return ds


def one(rec: dict[str, Any], ds: str, max_round: int, send_lag: int) -> dict[str, Any]:
    from bloonsim.trace import dataset as DS
    from bloonsim.trace import propos as P

    mid = str(rec["match_id"])
    off = int(rec.get("tick_offset") or 0)
    acts = DS.load_inputs(Path(ds), mid)[0]
    gd = P.game_data(rec)
    rst = {int(r["round"]): int(r["start"][0]) - off for r in rec.get("rounds") or []
           if (r.get("start") or [None])[0] is not None}
    last = int((rec.get("ticks") or [0, 0])[1]) - off
    until = min(rst.get(max_round + 1, last), last)
    life: list[dict[int, list[Any]]] = [{}, {}]
    keep: dict[str, Any] = {}

    def on_state(t: int, ms: Any) -> None:
        keep["ms"] = ms
        for s in (0, 1):
            side = ms.sides[s]
            b = side.bloons
            lf = life[s]
            sts = b.statuses
            for r in range(b.n):
                if not b.alive[r]:
                    continue
                bid = int(b.id[r])
                L = lf.get(bid)
                ti = int(b.type_idx[r])
                h = float(b.health[r])
                d = float(b.distance[r])
                if L is None:
                    # [t0, type, health, d0, d1 (second tick), touched, sent, last d, last t]
                    lf[bid] = [t, ti, h, d, None, bool(sts.get(bid)), bool(b.sent[r]), d, t]
                    continue
                if L[4] is None:
                    L[4] = d
                if ti != L[1] or h != L[2] or sts.get(bid):
                    L[5] = True
                L[7], L[8] = d, t

    recon = P.replay_record(rec, acts, gd, range(0, until + 1), until=until, withdrawals=True, dataset=ds,
                            on_state=on_state, send_lag=send_lag)
    ms = keep.get("ms")
    sched = rec.get("host_schedule") or []
    host = int(sched[0][2]) if sched and len(sched[0]) > 2 else None

    def round_of(t: int) -> int:
        r0 = 0
        for rn in sorted(rst):
            if rst[rn] <= t:
                r0 = rn
        return r0

    pairs: list[dict[str, Any]] = []
    stats = {"clusters": 0, "pure": 0, "paired": 0, "ends": 0, "nomatch": 0}
    for s in (0, 1):
        by_tick: dict[int, list[tuple[int, str, int, bool]]] = defaultdict(list)
        for e in ms.events.events if ms is not None else ():
            if str(getattr(e.kind, "value", e.kind)) == "bloon_leaked" and int(e.player) == s:
                d = e.data or {}
                by_tick[int(e.tick)].append((int(d["id"]), str(d["type"]), int(d.get("rbe") or 0), bool(d.get("sent"))))
        ticks = sorted(by_tick)
        clusters: list[list[int]] = []
        for t in ticks:
            if clusters and t - clusters[-1][-1] <= GAP:
                clusters[-1].append(t)
            else:
                clusters.append([t])
        lv = sorted((int(t) - off, int(n)) for t, n in (rec.get("lives") or {}).get(str(s)) or [])
        drops = [(lv[i][0], lv[i - 1][1] - lv[i][1]) for i in range(1, len(lv)) if lv[i - 1][1] > lv[i][1]]
        for cl in clusters:
            stats["clusters"] += 1
            rows = []
            pure = True
            kinds = set()
            for t in cl:
                items = by_tick[t]
                for bid, _typ, _rbe, sent in items:
                    L = life[s].get(bid)
                    kinds.add(bool(sent))
                    if L is None or L[5]:
                        pure = False
                        continue
                    step = (L[4] - L[3]) if L[4] is not None else 0.0
                    if L[3] > 3.0 * max(step, 1e-6) + 1e-6:  # first seen away from the track's start: a child
                        pure = False
                rows.append((t, sum(x[2] for x in items), items))
            if not pure or len(kinds) != 1:
                continue
            if cl[-1] + WIN > until:
                continue
            stats["pure"] += 1
            sent = kinds.pop()
            dr = [x for x in drops if cl[0] - WIN <= x[0] <= cl[-1] + WIN]
            sim_sizes = [x[1] for x in rows]
            rec_sizes = [x[1] for x in dr]
            idx: list[tuple[int, int, str]] = []
            if sim_sizes == rec_sizes:
                idx = [(i, i, "seq") for i in range(len(rows))]
                stats["paired"] += 1
            elif sum(sim_sizes) == sum(rec_sizes) and rows and dr:
                idx = [(0, 0, "ends")] + ([(len(rows) - 1, len(dr) - 1, "ends")] if len(rows) > 1 and len(dr) > 1 else [])
                stats["ends"] += 1
            else:
                stats["nomatch"] += 1
                pairs.append({"m": mid, "seat": s, "kind": "sent" if sent else "nat", "nomatch": True,
                              "sim": [(x[0], x[1]) for x in rows][:12], "rec": dr[:12],
                              "type": rows[0][2][0][1], "round": round_of(rows[0][0])})
                continue
            for i, j, how in idx:
                t, size, items = rows[i]
                bid, typ = items[0][0], items[0][1]
                L = life[s][bid]
                pairs.append({"m": mid, "map": rec.get("map"), "seat": s, "kind": "sent" if sent else "nat",
                              "type": typ, "n_at_tick": len(items), "size": size, "sim": t, "rec": dr[j][0],
                              "delta": dr[j][0] - t, "round": round_of(t), "spawn": L[0], "spawn_round": round_of(L[0]),
                              "k": i, "of": len(rows), "how": how,
                              "sender": None if not sent or host is None else ("host" if (1 - s) == host else "guest"),
                              "field": None if host is None else ("host" if s == host else "guest")})
    return {"m": mid, "map": rec.get("map"), "host": host, "until": until, "wall": round(recon.wall_s, 1),
            "stats": stats, "pairs": pairs,
            "players": [{k: v for k, v in pl.items() if k in ("slot", "client", "name", "host", "side")}
                        for pl in rec["players"][:2]]}


def _dist(xs: list[int]) -> str:
    if not xs:
        return "n 0"
    ys = sorted(xs)
    n = len(ys)

    def q(p: float) -> int:
        return ys[min(n - 1, int(p * n))]

    mean = sum(ys) / n
    sd = (sum((y - mean) ** 2 for y in ys) / n) ** 0.5
    return f"n {n:4d} mean {mean:6.2f} sd {sd:5.2f} min {ys[0]:4d} p10 {q(0.1):4d} p50 {q(0.5):4d} p90 {q(0.9):4d} max {ys[-1]:4d}"


def agg(files: list[str], show_pairs: bool, max_abs: int) -> None:
    pairs: list[dict[str, Any]] = []
    tot: dict[str, int] = defaultdict(int)
    recs = 0
    for f in files:
        for g in json.loads(Path(f).read_text(encoding="utf-8")):
            recs += 1
            for k, v in g["stats"].items():
                tot[k] += v
            pairs += g["pairs"]
    good = [p for p in pairs if not p.get("nomatch")]
    print(f"records {recs}; clusters {dict(tot)}; pairs {len(good)}; unmatched pure clusters {len(pairs) - len(good)}")
    for kind in ("sent", "nat"):
        ps = [p for p in good if p["kind"] == kind]
        seq = [p for p in ps if p["how"] == "seq"]
        print(f"\n== {kind}: all pairs: {_dist([p['delta'] for p in ps])}")
        print(f"   seq-matched only: {_dist([p['delta'] for p in seq])}")
        hist: dict[int, int] = defaultdict(int)
        for p in seq:
            hist[p["delta"]] += 1
        print("   histogram (delta: n): " + " ".join(f"{d}:{n}" for d, n in sorted(hist.items())))
        use = [p for p in seq if abs(p["delta"]) <= max_abs]
        print(f"   below: seq pairs with |delta| <= {max_abs} ({len(use)})")
        for key in ("type", "round", "spawn_round", "map", "sender", "field", "seat", "k", "n_at_tick"):
            print(f"   by {key}:")
            groups: dict[Any, list[int]] = defaultdict(list)
            for p in use:
                groups[p.get(key)].append(p["delta"])
            for g in sorted(groups, key=lambda x: str(x)):
                print(f"     {str(g):>22}: {_dist(groups[g])}")
        print("   by record (mean):")
        groups2: dict[Any, list[int]] = defaultdict(list)
        for p in use:
            groups2[(p["m"], p["seat"], p.get("sender") or p.get("field"))].append(p["delta"])
        for g in sorted(groups2):
            print(f"     {g}: {_dist(groups2[g])}")
        if show_pairs:
            for p in ps:
                print(f"     {p['m']} s{p['seat']} r{p['round']} {p['type']} sim {p['sim']} rec {p['rec']} d {p['delta']} "
                      f"k {p['k']}/{p['of']} {p['how']} spawn {p['spawn']}")
    if show_pairs:
        for p in pairs:
            if p.get("nomatch"):
                print(f"   nomatch {p['m']} s{p['seat']} r{p['round']} {p['kind']} {p['type']}: sim {p['sim']} rec {p['rec']}")


def cross_ticks(path: Path) -> dict[str, Any]:
    """From the raw replay file: each client's GT clock offset at the relay (``gt.time - gt.game_time``) and, for every
    send message, its tick on the sender's clock (the record's stamp) and the tick the same relay time has on the
    RECEIVER's GT clock (``cross``). ``cross - stamp`` is the send's arrival on the receiver's clock up to the
    receiver's round trip to the relay."""
    import bisect

    from bloonsim.replay import format as F
    from bloonsim.replay.parser import load_replay, time_to_tick

    rep = load_replay(path, with_actions=False)
    gts: dict[int, list[tuple[float, float]]] = {0: [], 1: []}
    for m in rep.messages:
        if m.kind == "net_tick" and m.net_tick is not None and m.client in gts and F.float_ok(m.net_tick.game_time):
            gts[m.client].append((m.time, m.net_tick.game_time))
    keys = {c: [t for t, _ in v] for c, v in gts.items()}

    def on_clock(c: int, time: float) -> int | None:
        if not gts[c]:
            return None
        i = bisect.bisect_right(keys[c], time) - 1
        t0, g0 = gts[c][max(i, 0)]
        return time_to_tick(time - (t0 - g0))

    sends = []
    for m in rep.messages:
        if m.kind == "event" and m.event is not None and m.event.ok and m.client in (0, 1) \
                and m.event.type == F.EventType.OpponentSentBloonWave:
            sends.append({"p": int(m.client), "tick": int(m.tick), "cross": on_clock(1 - int(m.client), m.time)})
    offs = {c: [t - g for t, g in v] for c, v in gts.items()}
    return {"sends": sends, "offs": offs, "gt_times": keys}


def clock(recs: dict[str, Any], ids: list[str], out: str) -> None:
    from bloonsim.trace import dataset as DS

    root = DS.default_traces_root()
    res: dict[str, Any] = {}
    for mid in ids:
        rec = recs[mid]
        cands = [p for sub in ("replays", "battles_tv", "private", "validation", ".")
                 for p in sorted((root / sub).glob(f"*{mid}*.btdbreplay"))]
        if not cands:
            print(f"{mid}: no replay file under {root} (source {json.dumps(rec.get('source'), default=str)[:200]})")
            continue
        try:
            c = cross_ticks(cands[0])
        except Exception as e:  # noqa: BLE001
            print(f"{mid}: failed {type(e).__name__}: {str(e)[:160]}")
            continue
        line = [mid]
        res[mid] = {}
        for p in (0, 1):
            d = [s["cross"] - s["tick"] for s in c["sends"] if s["p"] == p and s["cross"] is not None]
            n = len(d)
            third = max(1, n // 3)
            res[mid][str(p)] = {"n": n, "mean": (sum(d) / n) if n else None,
                                "sends": [(s["tick"], s["cross"] - s["tick"]) for s in c["sends"]
                                          if s["p"] == p and s["cross"] is not None]}
            line.append(f"sender {p}: cross - stamp {_dist(d)}"
                        + (f" first third {sum(d[:third]) / third:.1f} last third {sum(d[-third:]) / third:.1f}" if n else ""))
        o = c["offs"]
        both = [sum(o[x]) / len(o[x]) for x in (0, 1) if o[x]]
        if len(both) == 2:
            line.append(f"GT offset at the relay, client 1 - client 0: {(both[1] - both[0]) * 60:.1f} ticks")
        print("; ".join(line))
    if out:
        Path(out).write_text(json.dumps(res), encoding="utf-8")


def resid(recs: dict[str, Any], files: list[str], kind: str = "sent") -> None:
    """Per sent pair of ``run`` files: the send it came from (the sender's latest send of that bloon stamped before the
    bloon's spawn), that send's ``cross - stamp`` from the raw replay, and ``delta - (cross - stamp)``: what is left
    when the send is played at the tick its relay time has on the receiver's clock."""
    from bloonsim.trace import dataset as DS

    root = DS.default_traces_root()
    pairs = []
    for f in files:
        for g in json.loads(Path(f).read_text(encoding="utf-8")):
            pairs += [p for p in g["pairs"] if not p.get("nomatch") and p["kind"] == "sent" and p["how"] == "seq"]
    cache: dict[str, Any] = {}
    rows = []
    for p in pairs:
        mid = p["m"]
        if mid not in cache:
            cands = [x for sub in ("replays", "battles_tv", "private", "validation", ".")
                     for x in sorted((root / sub).glob(f"*{mid}*.btdbreplay"))]
            try:
                cache[mid] = cross_ticks(cands[0]) if cands else None
            except Exception:  # noqa: BLE001
                cache[mid] = None
        c = cache[mid]
        if c is None:
            continue
        rec = recs[mid]
        off = int(rec.get("tick_offset") or 0)
        sender = 1 - int(p["seat"])
        ss = [s for s in rec.get("sends") or () if int(s["p"]) == sender and str(s.get("bloon")) == p["type"]
              and int(s["tick"]) - off < int(p["spawn"])]
        if not ss:
            continue
        s = max(ss, key=lambda s: int(s["tick"]))
        cr = [x for x in c["sends"] if x["p"] == sender and x["tick"] == int(s["tick"]) and x["cross"] is not None]
        if not cr:
            continue
        x = cr[0]["cross"] - cr[0]["tick"]
        rows.append({**p, "send": int(s["tick"]) - off, "set": s.get("bloonset"), "cross": x, "resid": p["delta"] - x,
                     "spawn_after": int(p["spawn"]) - (int(s["tick"]) - off)})
    for r in rows:
        print(f"  {r['m']} field {r['seat']} r{r['round']} {r['type']} ({r['set']}) send {r['send']} sim spawn +"
              f"{r['spawn_after']} leak sim {r['sim']} rec {r['rec']} delta {r['delta']:+d} cross-stamp {r['cross']:+d} "
              f"resid {r['resid']:+d} k {r['k']}/{r['of']} sender {r['sender']}")
    ok = [r for r in rows if abs(r["delta"]) <= 40]
    print(f"delta (record - sim, send lag 0):        {_dist([r['delta'] for r in ok])}")
    print(f"resid (delta - (cross - stamp)):         {_dist([r['resid'] for r in ok])}")
    for key in ("type", "sender", "round"):
        groups: dict[Any, list[int]] = defaultdict(list)
        for r in ok:
            groups[r[key]].append(r["resid"])
        for g in sorted(groups, key=str):
            print(f"   resid by {key} {str(g):>8}: {_dist(groups[g])}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("cmd", choices=("run", "agg", "keys", "clock", "resid"))
    ap.add_argument("files", nargs="?", default="")
    ap.add_argument("--n", type=int, default=10)
    ap.add_argument("--skip", type=int, default=0)
    ap.add_argument("--stride", type=int, default=1)
    ap.add_argument("--ids", default="")
    ap.add_argument("--max-round", type=int, default=6)
    ap.add_argument("--send-lag", type=int, default=0)
    ap.add_argument("--out", default="")
    ap.add_argument("--dataset", default=None)
    ap.add_argument("--pairs", action="store_true")
    ap.add_argument("--max-abs", type=int, default=40)
    a = ap.parse_args(argv)
    if a.cmd == "agg":
        agg([x for x in a.files.split(",") if x], a.pairs, a.max_abs)
        return 0
    from bloonsim.players.pro import load_records

    ds = _dataset(a.dataset)
    recs = load_records(ds)
    if a.cmd == "keys":
        rec = recs[a.ids.split(",")[0]]
        print(f"dataset {ds}")
        for k, v in rec.items():
            s = json.dumps(v, default=str)
            print(f"  {k}: {s[:300]}")
        sends = [x for x in rec.get("actions") or () if x["type"] == "SendBloons"][:3]
        print(f"  first sends: {sends}")
        return 0
    if a.cmd == "resid":
        resid(recs, [x for x in a.files.split(",") if x])
        return 0
    if a.cmd == "clock":
        clock(recs, [x for x in a.ids.split(",") if x], a.files)
        return 0
    if a.ids:
        ids = [x for x in a.ids.split(",") if x]
    else:
        from bloonsim.league.pool import load_pool

        ids = sorted(load_pool()["records"])[a.skip::a.stride][: a.n]
    out = []
    for mid in ids:
        try:
            g = one(recs[mid], ds, a.max_round, a.send_lag)
        except Exception as e:  # noqa: BLE001 - a probe: one record never stops the run
            print(f"{mid}: failed {type(e).__name__}: {str(e)[:120]}")
            continue
        out.append(g)
        ds_ = [p["delta"] for p in g["pairs"] if not p.get("nomatch") and p["kind"] == "sent"]
        dn = [p["delta"] for p in g["pairs"] if not p.get("nomatch") and p["kind"] == "nat"]
        print(f"{mid} {g['map']} host {g['host']} until {g['until']} wall {g['wall']} s {g['stats']} players {g['players']}\n"
              f"    sent {_dist(ds_)}\n    nat  {_dist(dn)}")
        if a.out:
            Path(a.out).write_text(json.dumps(out), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
