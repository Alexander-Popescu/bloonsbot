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

[recv-tick] (replay records v7, inputs with ``tick_recv``): ``run --send-rtt N`` plays every input with ``tick_recv`` at
``tick_recv + N`` (default 0; ``off`` = the constant ``--send-lag``); each sent pair names the send it came from (the
sender's latest send of that bloon due by the bloon's spawn: ``stamp``, ``tick_recv``, ``cs`` = tick_recv - stamp).
Single-leak clusters pair like any other (``cluster_bloons``). ``resid FILES`` on ``--send-rtt 0`` runs: the residual
(record - sim leak tick) overall, by sender, by |cross - stamp| bucket, by cluster size and round, with its slope on
cross - stamp. ``diffds --dataset A --other B --ids ...``: records / inputs of two datasets compared (``tick_recv``
aside). ``powers``: the cross-field powers (``replay.record.acts_on_opponent``) and the dataset's power inputs with and
without ``tick_recv``. ``clock`` / ``cross_ticks`` read the clocks with ``replay.parser.GameClocks`` (the extractor's).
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
#: [recv-tick] ``sub`` pairing (a cluster whose window also holds a neighbour's drops, e.g. a single leak among
#: natural Reds 35 ticks apart): the record's drops of the same size sequence, each within [-SUB_LO, +SUB_HI] ticks of
#: its sim leak, taken only when exactly one such contiguous run exists
SUB_LO = 15
SUB_HI = 45


def _sub_match(rows: list[tuple[int, int, Any]], drops: list[tuple[int, int]]) -> list[tuple[int, int]] | None:
    """[recv-tick] The record drops matching the cluster ``rows`` one to one (sizes equal, each within
    [-SUB_LO, +SUB_HI] of its sim leak) when that run is unique; else None."""
    n = len(rows)
    if not n:
        return None
    sizes = [x[1] for x in rows]
    dr = [x for x in drops if rows[0][0] - SUB_LO <= x[0] <= rows[-1][0] + SUB_HI]
    cands = [j for j in range(len(dr) - n + 1)
             if [x[1] for x in dr[j:j + n]] == sizes
             and all(-SUB_LO <= dr[j + i][0] - rows[i][0] <= SUB_HI for i in range(n))]
    return dr[cands[0]:cands[0] + n] if len(cands) == 1 else None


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


def one(rec: dict[str, Any], ds: str, max_round: int, send_lag: int, send_rtt: int | None = 0) -> dict[str, Any]:
    from bloonsim.match import actions as A
    from bloonsim.trace import dataset as DS
    from bloonsim.trace import inputs as I
    from bloonsim.trace import propos as P

    mid = str(rec["match_id"])
    off = int(rec.get("tick_offset") or 0)
    acts = DS.load_inputs(Path(ds), mid)[0]
    gd = P.game_data(rec)
    bloon_of = {sd.name: sd.bloon for sd in gd.sends}
    # [recv-tick] each player's recorded sends: (due tick in this replay, stamp, tick_recv, bloon type)
    sends_of: dict[int, list[tuple[int, int, int | None, str | None]]] = {0: [], 1: []}
    for ta in acts:
        if isinstance(ta.action, A.SendBloons) and int(ta.player) in sends_of:
            sends_of[int(ta.player)].append((I.due_tick(ta, send_lag, send_rtt), int(ta.tick), ta.tick_recv,
                                             bloon_of.get(ta.action.bloonset)))
    for v in sends_of.values():
        v.sort()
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
                            on_state=on_state, send_lag=send_lag, send_rtt=send_rtt)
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
    stats = {"clusters": 0, "pure": 0, "paired": 0, "sub": 0, "ends": 0, "nomatch": 0}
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
            sub = None if sim_sizes == rec_sizes else _sub_match(rows, drops)
            if sim_sizes == rec_sizes:
                idx = [(i, i, "seq") for i in range(len(rows))]
                stats["paired"] += 1
            elif sub is not None:
                dr = sub
                idx = [(i, i, "sub") for i in range(len(rows))]
                stats["sub"] += 1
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
                src = None
                if sent:  # [recv-tick] the send it came from: the sender's latest send of that bloon due by its spawn
                    cand = [x for x in sends_of[1 - s] if x[0] <= L[0] and x[3] == typ]
                    src = cand[-1] if cand else None
                pairs.append({"m": mid, "map": rec.get("map"), "seat": s, "kind": "sent" if sent else "nat",
                              "type": typ, "n_at_tick": len(items), "size": size, "sim": t, "rec": dr[j][0],
                              "delta": dr[j][0] - t, "round": round_of(t), "spawn": L[0], "spawn_round": round_of(L[0]),
                              "k": i, "of": len(rows), "how": how, "cluster_bloons": sum(len(x[2]) for x in rows),
                              "sender": None if not sent or host is None else ("host" if (1 - s) == host else "guest"),
                              "field": None if host is None else ("host" if s == host else "guest"),
                              "send_due": None if src is None else src[0], "stamp": None if src is None else src[1],
                              "tick_recv": None if src is None else src[2],
                              "cs": None if src is None or src[2] is None else src[2] - src[1]})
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
    from bloonsim.replay import format as F
    from bloonsim.replay.parser import GameClocks, load_replay

    rep = load_replay(path, with_actions=False)
    clocks = GameClocks(rep.messages)  # the extractor's [recv-tick] clocks (replay.record v7)
    sends = []
    for m in rep.messages:
        if m.kind == "event" and m.event is not None and m.event.ok and m.client in (0, 1) \
                and m.event.type == F.EventType.OpponentSentBloonWave:
            sends.append({"p": int(m.client), "tick": int(m.tick), "cross": clocks.tick(1 - int(m.client), m.time)})
    offs = {c: [t - g for t, g in v] for c, v in clocks.series.items()}
    return {"sends": sends, "offs": offs, "gt_times": clocks.keys}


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


#: [recv-tick] |cross - stamp| buckets of ``resid``
CS_BUCKETS = ((0, 2), (3, 5), (6, 9), (10, 14), (15, 10**6))


def _slope(xs: list[float], ys: list[float]) -> tuple[float, float] | None:
    """Least-squares (slope, intercept) of ys on xs; None when xs do not vary."""
    n = len(xs)
    if n < 2:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx <= 0:
        return None
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    return b, my - b * mx


def resid(files: list[str], max_abs: int = 40, show: bool = False, hows: tuple[str, ...] = ("seq", "sub")) -> None:
    """[recv-tick] The residual of ``run`` files made with ``--send-rtt 0`` (each send played at its ``tick_recv``):
    per sent pair (seq-matched, a send found, |delta| <= ``max_abs``) ``delta`` = record leak tick - sim leak tick, the
    transit left after the receiver's clock. Printed overall, by sender, by |cross - stamp| bucket (cross - stamp =
    ``tick_recv - tick`` of the pair's send), by cluster size, with the least-squares slope of the residual on
    cross - stamp. ``ends`` pairs (only the sums agree) are counted apart."""
    pairs: list[dict[str, Any]] = []
    rtts = set()
    seen: set[str] = set()  # overlapping chunks: a record counts once
    for f in files:
        for g in json.loads(Path(f).read_text(encoding="utf-8")):
            if g["m"] in seen:
                continue
            seen.add(g["m"])
            rtts.add(g.get("send_rtt", "?"))
            pairs += [p for p in g["pairs"] if not p.get("nomatch") and p["kind"] == "sent"]
    print(f"records {len(seen)}")
    seq = [p for p in pairs if p["how"] in hows]
    nosrc = [p for p in seq if p.get("cs") is None]
    big = [p for p in seq if p.get("cs") is not None and abs(p["delta"]) > max_abs]
    ok = [p for p in seq if p.get("cs") is not None and abs(p["delta"]) <= max_abs]
    print(f"run files {len(files)} (send_rtt {sorted(map(str, rtts))}); sent pairs {len(pairs)}: {'+'.join(hows)} "
          f"{len(seq)} (no send found / no tick_recv {len(nosrc)}, |delta| > {max_abs}: {len(big)}), other "
          f"{len(pairs) - len(seq)}; used {len(ok)}")
    if show:
        for p in ok:
            print(f"  {p['m']} field {p['seat']} r{p['round']} {p['type']} stamp {p['stamp']} recv {p['tick_recv']} "
                  f"(cs {p['cs']:+d}) spawn {p['spawn']} leak sim {p['sim']} rec {p['rec']} resid {p['delta']:+d} "
                  f"k {p['k']}/{p['of']} sender {p['sender']}")
    print(f"resid (record - sim leak tick, sends at tick_recv): {_dist([p['delta'] for p in ok])}")
    groups: dict[Any, list[dict[str, Any]]] = defaultdict(list)
    for p in ok:
        groups[("sender", str(p.get("sender")))].append(p)
        a = abs(int(p["cs"]))
        lo, hi = next(b for b in CS_BUCKETS if b[0] <= a <= b[1])
        groups[("|cs|", f"{lo}-{hi}" if hi < 10**6 else f">={lo}")].append(p)
        groups[("cs sign", "neg" if p["cs"] < 0 else ("zero" if p["cs"] == 0 else "pos"))].append(p)
        groups[("cluster bloons", "1" if p.get("cluster_bloons", p["of"]) == 1 else ">1")].append(p)
        groups[("round", int(p["round"]))].append(p)
        groups[("how", p["how"])].append(p)
    for key in sorted(groups, key=lambda k: (k[0], str(k[1]).zfill(4))):
        ps = groups[key]
        sl = _slope([float(p["cs"]) for p in ps], [float(p["delta"]) for p in ps])
        print(f"   by {key[0]:>14} {str(key[1]):>6}: {_dist([p['delta'] for p in ps])}"
              + (f"  slope on cs {sl[0]:+.3f}" if sl else ""))
    sl = _slope([float(p["cs"]) for p in ok], [float(p["delta"]) for p in ok])
    if sl:
        print(f"slope of resid on (cross - stamp), all used pairs: {sl[0]:+.3f} per tick (intercept {sl[1]:+.2f}), "
              f"n {len(ok)}; cross - stamp {_dist([int(p['cs']) for p in ok])}")
    # the same pairs read as the old constant lag: delta + cs = record leak - sim leak with the send at its stamp
    print(f"for comparison, record - sim leak tick with the send at its STAMP (delta + cs): "
          f"{_dist([p['delta'] + int(p['cs']) for p in ok])}")


def diffds(a_dir: str, b_dir: str, ids: list[str]) -> None:
    """[recv-tick] Records and inputs of ``ids`` in dataset ``a_dir`` against ``b_dir``: the record keys that differ
    (``extractor_version`` and ``fingerprint`` listed apart) and, in the inputs, entries that differ once
    ``tick_recv`` is dropped, plus how many inputs carry ``tick_recv`` by type."""
    from bloonsim.players.pro import load_records

    ra, rb = load_records(a_dir), load_records(b_dir)
    for mid in ids:
        x, y = ra.get(mid), rb.get(mid)
        if x is None or y is None:
            print(f"{mid}: missing in {'A' if x is None else 'B'}")
            continue
        keys = sorted(set(x) | set(y))
        diff = [k for k in keys if x.get(k) != y.get(k)]
        ia = json.loads((Path(a_dir) / "inputs" / f"{mid}.json").read_text(encoding="utf-8"))
        ib = json.loads((Path(b_dir) / "inputs" / f"{mid}.json").read_text(encoding="utf-8"))
        aa, bb = ia["actions"], ib["actions"]
        recv: dict[str, int] = defaultdict(int)
        for e in aa:
            if "tick_recv" in e:
                recv[e["type"] + ("" if e["type"] != "ActivatePower" else " " + str(e["args"].get("power")))] += 1
        strip = [{k: v for k, v in e.items() if k != "tick_recv"} for e in aa]
        strip_b = [{k: v for k, v in e.items() if k != "tick_recv"} for e in bb]
        nd = sum(1 for u, v in zip(strip, strip_b) if u != v) + abs(len(strip) - len(strip_b))
        other = {k: (ia.get(k) == ib.get(k)) for k in sorted(set(ia) | set(ib)) if k != "actions"}
        detail = []
        for k in diff:
            if isinstance(x.get(k), dict) and isinstance(y.get(k), dict):
                detail.append(f"{k}[{','.join(sorted(s for s in set(x[k]) | set(y[k]) if x[k].get(s) != y[k].get(s)))}]")
            else:
                detail.append(k)
        print(f"{mid}: record keys differing: {detail or 'none'}; inputs {len(aa)} vs {len(bb)}, differing without "
              f"tick_recv {nd}, other inputs-file keys equal {other}; tick_recv on {dict(recv)}")
        if nd:
            shown = 0
            for i, (u, v) in enumerate(zip(strip, strip_b)):
                if u != v and shown < 3:
                    print(f"    input {i}: A {json.dumps(u)[:160]} | B {json.dumps(v)[:160]}")
                    shown += 1


def powers(ds: str) -> None:
    """[recv-tick] The powers ``replay.record.acts_on_opponent`` counts as cross-field, and the ActivatePower inputs of
    the dataset by power with and without ``tick_recv``."""
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.replay.record import acts_on_opponent

    gd = load_game_data()
    cross = sorted(n for n in gd.powers if acts_on_opponent(gd, n))
    print("cross-field powers (" + str(len(cross)) + "): " + ", ".join(
        f"{n} ({gd.powers[n].category}/{gd.powers[n].targeting_side})" for n in cross))
    own = sorted(n for n in gd.powers if not acts_on_opponent(gd, n))
    print("own-field powers (" + str(len(own)) + "): " + ", ".join(
        f"{n} ({gd.powers[n].category}/{gd.powers[n].targeting_side})" for n in own))
    cnt: dict[tuple[str, str], int] = defaultdict(int)
    for f in sorted((Path(ds) / "inputs").glob("*.json")):
        for e in json.loads(f.read_text(encoding="utf-8"))["actions"]:
            if e["type"] in ("ActivatePower", "SendBloons"):
                name = e["type"] if e["type"] == "SendBloons" else str(e["args"].get("power"))
                cnt[(name, "tick_recv" if "tick_recv" in e else "none")] += 1
    for (name, k), n in sorted(cnt.items()):
        print(f"  {name:>32} {k:>9}: {n}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("cmd", choices=("run", "agg", "keys", "clock", "resid", "diffds", "powers"))
    ap.add_argument("files", nargs="?", default="")
    ap.add_argument("--n", type=int, default=10)
    ap.add_argument("--skip", type=int, default=0)
    ap.add_argument("--stride", type=int, default=1)
    ap.add_argument("--ids", default="")
    ap.add_argument("--max-round", type=int, default=6)
    ap.add_argument("--send-lag", type=int, default=0)
    ap.add_argument("--send-rtt", default="0",
                    help="run: inputs with tick_recv play at tick_recv + N (default 0); off = ignore tick_recv")
    ap.add_argument("--out", default="")
    ap.add_argument("--dataset", default=None)
    ap.add_argument("--other", default=None, help="diffds: the dataset to compare --dataset with")
    ap.add_argument("--pairs", action="store_true")
    ap.add_argument("--max-abs", type=int, default=40)
    ap.add_argument("--hows", default="seq,sub", help="resid: the pairings used (seq, sub, ends)")
    a = ap.parse_args(argv)
    send_rtt = None if a.send_rtt == "off" else int(a.send_rtt)
    if a.cmd == "agg":
        agg([x for x in a.files.split(",") if x], a.pairs, a.max_abs)
        return 0
    if a.cmd == "resid":
        resid([x for x in a.files.split(",") if x], a.max_abs, a.pairs, tuple(a.hows.split(",")))
        return 0
    if a.cmd == "diffds":
        diffds(_dataset(a.dataset), str(a.other), [x for x in a.ids.split(",") if x])
        return 0
    if a.cmd == "powers":
        powers(_dataset(a.dataset))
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
        if mid not in recs:
            print(f"{mid}: not in the dataset {ds}")
            continue
        try:
            g = one(recs[mid], ds, a.max_round, a.send_lag, send_rtt)
        except Exception as e:  # noqa: BLE001 - a probe: one record never stops the run
            print(f"{mid}: failed {type(e).__name__}: {str(e)[:120]}")
            continue
        g["send_rtt"] = "off" if send_rtt is None else send_rtt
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
