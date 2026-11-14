"""Cash of the base game against the record's, to the dollar, one record at a time.

The base game (``league.validity.run_match(rec, "base")``: both seats replayed as recorded, the validity run's own
configuration) is driven one tick at a time; each seat's cash is read after every tick, so every credit and debit of
the simulator is known with its tick, and the events of that tick name it.

    python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/probe_cash.py MATCH_ID [--seat 0|1] [--impose]
        [--thresh 20] [--ledger T0,T1] [--sync-cash S --sync-until TICK] [--until TICK] [--dataset DIR]

Printed, per seat:

* the game's end, the replay counters, every dropped input and the refusals by reason;
* the *steps*: every recorded sample where (sim cash - record cash) moved by more than ``--thresh`` against the
  previous sample, with the round, both cash values and both incomes (a round-start payment arriving at another tick
  shows as a step out and a step back; a real difference stays);
* ``--ledger T0,T1``: between two engine ticks, the simulator's cash changes (tick, dollars, the seat's events of that
  tick) and the record's actions (tick, type, ``cash_before``) and samples, side by side in tick order.

Counterfactuals (probe only; the state is edited and the C++ copy rebuilt, ``Rollout.invalidate``):

* ``--impose``: the record's round starts imposed (``tools/probe_rounds.py``'s edit: the next round's timers replaced
  by one due at the record's start tick);
* ``--sync-cash S[,S] [--sync-until TICK]``: the seat's cash set to the record's at every recorded sample (up to TICK);
* ``--wd-first TICKS``: each inferred bank withdrawal is played one tick before the seat's earliest placement /
  upgrade recorded up to TICKS before it (the withdrawal is stamped at the cash sample after the purchase it paid for;
  ``ProReplayPlayer`` rule (f) holds it behind a waiting upgrade of the same bank, which waits for that cash).

``--wd-scan TICKS`` (no game; the match id is ignored): over the dataset, the inferred withdrawals stamped up to TICKS
after a recorded upgrade of the same bank, per seat.

The record's ``cost`` and ``cash_before`` of an action are the dataset builder's (base prices subtracted between two
cash samples), not measured: only the ``series`` samples are the game's cash (a regrow Lead group is 200 in ``cost``
and 360 in the samples).
"""

from __future__ import annotations

import argparse
import functools
import sys
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

print = functools.partial(print, flush=True)  # noqa: A001

DT = 1.0 / 60.0
#: the events that name a cash change
CASH_EVENTS = ("income_paid", "cash_changed", "tower_placed", "tower_upgraded", "tower_sold", "send_purchased",
               "collected", "power_activated", "round_started", "income_changed", "ability_used", "bank_collected",
               "farm_paid")


def _kind(e: Any) -> str:
    k = e.kind
    return str(getattr(k, "value", k))


def run(mid: str, ds: str, *, impose: bool = False, sync: tuple[int, ...] = (), sync_until: int | None = None,
        until: int | None = None, withdrawals: bool = True, wd_first: int = 0, send_lag: int = 0) -> dict[str, Any]:
    from bloonsim.fast import Rollout
    from bloonsim.league import game as G
    from bloonsim.league import validity as V
    from bloonsim.match.match import new_state
    from bloonsim.match.runner import PlayerSlot, start_players
    from bloonsim.match.state import RoundTimer
    from bloonsim.players.pro import ProReplayPlayer, load_records

    class Logged(ProReplayPlayer):
        def _init_state(self) -> None:
            super()._init_state()
            self.drops: list[tuple[int, int, str, Any]] = []
            self._now = -1

        def reset(self, info: Any) -> None:
            super().reset(info)
            self.wd_ticks = [(int(it.tick), getattr(it.action, "tower_id", None)) for it in self._todo
                             if type(it.action).__name__ == "WithdrawBank"]
            self.wd_moved = 0
            if wd_first:
                buys = [it for it in self._todo if type(it.action).__name__ in ("PlaceTower", "UpgradeTower")]
                for it in self._todo:
                    if type(it.action).__name__ != "WithdrawBank":
                        continue
                    c = [int(b.tick) for b in buys if it.tick - wd_first <= b.tick <= it.tick]
                    if c:
                        it.tick = min(c) - 1
                        self.wd_moved += 1
                self._todo.sort(key=lambda x: (x.tick, x.idx))

        def _drop(self, it: Any, why: str) -> None:
            self.drops.append((self._now, int(it.tick), why, it.action))
            super()._drop(it, why)

        def act(self, obs: Any) -> Any:
            self._now = int(obs.tick)
            return super().act(obs)

    rec = load_records(ds)[mid]
    off = int(rec.get("tick_offset") or 0)
    gd = V._gd_of(rec)
    cfg, seats = V.record_match_config(rec, gd)
    players = [Logged(slot=s, gd=gd, dataset=str(ds), match_id=mid, side=str(seats[s]["side"]),
                      withdrawals=bool(withdrawals), send_lag=int(send_lag)) for s in (0, 1)]
    slots = [PlayerSlot(p, decision_period_ticks=1, reaction_delay_ticks=0) for p in players]
    r = Rollout(new_state(cfg, gd), gd, copy=False, require_native=False)
    start_players(r, (slots[0], slots[1]))
    rst = {int(x["round"]): int(x["start"][0]) - off for x in rec.get("rounds") or []
           if (x.get("start") or [None])[0] is not None}
    at: dict[int, list[tuple[int, list[Any]]]] = {}
    for s in (0, 1):
        for row in (rec.get("series") or {}).get(str(s), []):
            t = int(row[0]) - off
            if t >= 0:
                at.setdefault(t, []).append((s, row))
    cap = int(cfg.max_ticks) + G.CHUNK_TICKS
    if until is not None:
        cap = min(cap, int(until))
    set_for: dict[int, int] = {}

    def impose_now() -> None:
        ms = r.state
        nxt = int(ms.round.current) + 1
        T = rst.get(nxt)
        if T is None:
            return
        mine = [t for t in ms.round.timers if t.round == nxt]
        if set_for.get(nxt) == T and len(mine) == 1:
            return
        n = max(1, T - int(r.tick) + 1)
        ms.round.timers = [t for t in ms.round.timers if t.round != nxt]
        ms.round.timers.append(RoundTimer(threshold=(n - 0.5) * DT, elapsed=0.0, round=nxt, reason="failsafe"))
        set_for[nxt] = T
        r.invalidate()

    rows: list[list[dict[str, Any]]] = [[], []]
    deltas: list[list[tuple[int, float, float]]] = [[], []]  # (tick the change happened in, delta, cash after)
    prev = [float(r.cash(0)), float(r.cash(1))]
    while not r.over and r.tick < cap:
        if impose and r.tick % 15 == 0:
            impose_now()
        t0 = int(r.tick)
        G._drive(r, slots, 1, -1, [])
        for s in (0, 1):
            c = float(r.cash(s))
            if abs(c - prev[s]) > 1e-9:
                deltas[s].append((t0, c - prev[s], c))
                prev[s] = c
        if r.over:
            break
        t = int(r.tick)
        if t in at:
            edit = False
            for s, row in at[t]:
                rows[s].append({"t": t, "rec_cash": row[1], "rec_inc": row[2], "rec_lives": row[3],
                                "cash": float(r.cash(s)), "inc": float(r.income(s)), "lives": int(r.lives(s)),
                                "round": int(r.round)})
                if s in sync and row[1] is not None and (sync_until is None or t <= sync_until):
                    r.state.players[s].cash = float(row[1])
                    edit = True
            if edit:
                r.invalidate()
                for s in (0, 1):
                    prev[s] = float(r.cash(s))
    ms = r.state
    res = ms.result
    evs: list[dict[int, list[str]]] = [{}, {}]
    rstart: dict[int, int] = {}
    for e in ms.events.events:
        k = _kind(e)
        d = getattr(e, "data", None) or {}
        p = getattr(e, "player", None)
        if k == "round_started" and p is None and d.get("round") is not None:
            rstart.setdefault(int(d["round"]), int(e.tick))
        if k not in CASH_EVENTS:
            continue
        txt = k + " " + ",".join(f"{a}={d[a]}" for a in ("type", "path", "bloonset", "cost", "amount", "value",
                                                           "tower_id", "power", "refund", "income", "round", "reason")
                                 if d.get(a) is not None)
        for s in ((0, 1) if p is None else (int(p),)):
            evs[s].setdefault(int(e.tick), []).append(txt)
    refused: list[Counter] = [Counter(), Counter()]
    for x in ms.action_results:
        if not x.accepted:
            refused[int(x.player)][(x.reason.value if x.reason is not None else "?") + ":"
                                   + type(x.action).__name__] += 1
    return {"rec": rec, "off": off, "rows": rows, "deltas": deltas, "evs": evs, "players": players, "rst": rst,
            "rstart": rstart, "refused": refused,
            "lives": [int(ms.players[0].lives), int(ms.players[1].lives)],
            "end": {"reason": "cap" if res is None else str(res.reason),
                    "winner": None if res is None or res.winner is None else int(res.winner),
                    "round": int(ms.round.current or 0) if res is None else int(res.round),
                    "tick": int(ms.tick) if res is None else int(res.tick)}}


def report(o: dict[str, Any], seat_only: int | None, thresh: float, ledger: tuple[int, int] | None,
           max_after: int = 8) -> None:
    rec, off = o["rec"], o["off"]
    e = o["end"]
    print(f"=== {rec['match_id']} record result {rec.get('result')}")
    print(f"sim end: {e['reason']} winner {e['winner']} round {e['round']} tick {e['tick']} lives {o['lives']}")
    print("round starts record/sim: " + "; ".join(
        f"r{rn}: {o['rst'].get(rn)}/{o['rstart'].get(rn)}" for rn in sorted(o["rstart"]))
        + f"; record's last round {max(o['rst']) if o['rst'] else None}")
    for s in (0, 1):
        if seat_only is not None and s != seat_only:
            continue
        pl = o["players"][s]
        st = pl.stats()
        prow = next(p for p in rec["players"] if p.get("slot") == s)
        print(f"\n--- seat {s} {prow.get('name')} towers {prow.get('towers')}: dropped {st.get('dropped')} "
              f"{st.get('dropped_by')}, refused {dict(o['refused'][s])}, unplayed {st.get('unplayed')}")
        print(f"    inferred withdrawals (tick, tower ref): {pl.wd_ticks[:30]}; moved before a purchase: {pl.wd_moved}; "
              f"{ {k: v for k, v in st.items() if k.startswith('withdrawals')} }")
        for now, tk, why, a in pl.drops[:12]:
            tid = getattr(a, "tower_id", None)
            near = [w for w in pl.wd_ticks if w[1] == tid and tk <= w[0] <= tk + 240] if tid is not None else []
            print(f"    dropped at {now} (recorded {tk}) [{why}]: {type(a).__name__} "
                  f"{getattr(a, 'tower', '') or getattr(a, 'bloonset', '') or ''} tower ref {tid} path "
                  f"{getattr(a, 'path', '')}" + (f"  <WITHDRAWAL OF THIS TOWER QUEUED BEHIND IT {near}" if near else ""))
        rows = o["rows"][s]
        print("    steps (sim - record moved by more than the threshold):")
        print("      tick  rnd   rec_cash   sim_cash       dc  step   rec_inc  sim_inc lives rec/sim")
        pd = 0.0
        first_drop = pl.drops[0][0] if pl.drops else None
        after = shown = 0  # at most 30 step lines, at most ``max_after`` of them after the first drop
        for x in rows:
            if x["rec_cash"] is None:
                continue
            dc = x["cash"] - float(x["rec_cash"])
            if abs(dc - pd) > thresh:
                mark = "" if first_drop is None or x["t"] < first_drop else "  (after a drop)"
                after += 1 if mark else 0
                shown += 1
                if after > max_after or shown > 30:
                    pd = dc
                    continue
                print(f"    {x['t']:6d} {x['round']:4d} {float(x['rec_cash']):10.1f} {x['cash']:10.1f} {dc:+8.1f} "
                      f"{dc - pd:+7.1f} {float(x['rec_inc'] or 0):8.1f} {x['inc']:8.1f} "
                      f"{x['rec_lives']}/{x['lives']}{mark}")
            pd = dc
        if rows:
            x = rows[-1]
            print(f"    last sample {x['t']}: record {x['rec_cash']} sim {x['cash']:.1f}; income record {x['rec_inc']} "
                  f"sim {x['inc']:.1f}")
        if ledger is not None:
            t0, t1 = ledger
            items: list[tuple[int, int, str]] = []
            for t, d, c in o["deltas"][s]:
                if t0 <= t <= t1:
                    items.append((t, 1, f"SIM  {d:+9.1f} -> {c:9.1f}  " + "; ".join(o["evs"][s].get(t, [])
                                                                                    + o["evs"][s].get(t + 1, []))))
            for a in rec.get("actions") or ():
                t = int(a["tick"]) - off
                if t0 <= t <= t1 and int(a["p"]) == s:
                    rest = {k: v for k, v in a.items() if k in ("tower", "tower_type", "path", "bloonset", "power",
                                                                 "cost", "value", "amount", "eco")
                            and v not in (None, False)}
                    items.append((t, 0, f"REC  {a['type']} {rest} cash_before {a.get('cash_before')} income_before "
                                        f"{a.get('income_before')}"))
            for x in rows:
                if t0 <= x["t"] <= t1:
                    items.append((x["t"], 2, f"SAMPLE record cash {x['rec_cash']} inc {x['rec_inc']} | sim cash "
                                             f"{x['cash']:.1f} inc {x['inc']:.1f}"))
            for rn, t in o["rst"].items():
                if t0 <= t <= t1:
                    items.append((t, -1, f"REC  round {rn} starts"))
            print(f"    ledger {t0}..{t1}:")
            for t, _o, txt in sorted(items):
                print(f"      {t:6d} {txt}")


def wd_scan(ds: str, window: int) -> None:
    """No game played. Over the dataset's records with a withdrawals sidecar: the inferred withdrawals stamped up to
    ``window`` ticks after a recorded upgrade of the same bank (``ProReplayPlayer`` rule (f) then holds the withdrawal
    behind that upgrade while the upgrade waits for the cash the withdrawal would bring), per seat, first one first."""
    import json

    from bloonsim.league import paths
    from bloonsim.players.pro import load_records

    recs = load_records(ds)
    ex = tuple(getattr(paths, "POOL_EXCLUDE_TOWERS_AS_OPPONENT", ()) or ())  # [pool-roles] a simulated use
    n_rec = n_wd = n_hit = 0
    seats: list[tuple[int, str]] = []
    for mid in sorted(recs):
        f = Path(ds) / "withdrawals" / f"{mid}.json"
        if not f.exists():
            continue
        wds = json.loads(f.read_text(encoding="utf-8")).get("withdrawals") or []
        if not wds:
            continue
        rec = recs[mid]
        off = int(rec.get("tick_offset") or 0)
        n_rec += 1
        ups: dict[tuple[int, int], list[tuple[int, Any]]] = {}
        for a in rec.get("actions") or ():
            if a["type"] == "UpgradeTower" and a.get("tower") is not None:
                ups.setdefault((int(a["p"]), int(a["tower"])), []).append((int(a["tick"]) - off, a.get("tiers")))
        per: dict[int, list[str]] = {}
        for w in wds:
            n_wd += 1
            s, t, k = int(w["slot"]), int(w["tick"]), int(w["tower_ordinal"])
            hit = [(ut, tiers) for ut, tiers in ups.get((s, k), []) if t - window <= ut <= t]
            if hit:
                n_hit += 1
                per.setdefault(s, []).append(f"upgrade {hit[0][1]} at {hit[0][0]}, withdrawal of {w['amount']:.0f} at "
                                             f"{t}")
        for s, xs in sorted(per.items()):
            pl = next(p for p in rec["players"] if p.get("slot") == s)
            excl = any(t in ex for p in rec["players"] for t in (p.get("towers") or ()))
            seats.append((len(xs), f"{mid} p{s}{' (record out of the pool)' if excl else ''} towers "
                                   f"{pl.get('towers')}: {len(xs)}; first: {xs[0]}"))
    print(f"wd-scan: {n_rec} records with inferred withdrawals, {n_wd} withdrawals, {n_hit} stamped within {window} "
          f"ticks after an upgrade of the same bank, on {len(seats)} seats")
    for _n, line in sorted(seats, reverse=True):
        print("  " + line)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("match_id")
    ap.add_argument("--seat", type=int, default=None, choices=(0, 1))
    ap.add_argument("--impose", action="store_true")
    ap.add_argument("--thresh", type=float, default=20.0)
    ap.add_argument("--ledger", default="")
    ap.add_argument("--sync-cash", default="")
    ap.add_argument("--sync-until", type=int, default=None)
    ap.add_argument("--until", type=int, default=None)
    ap.add_argument("--wd-first", type=int, default=0, metavar="TICKS",
                    help="counterfactual: an inferred withdrawal is played one tick before the seat's earliest "
                         "placement / upgrade recorded up to TICKS before it (the sample interval is about 120)")
    ap.add_argument("--wd-scan", type=int, default=0, metavar="TICKS",
                    help="only, no game: over the dataset, the inferred withdrawals stamped up to TICKS after a recorded "
                         "upgrade of the same bank (match_id is ignored)")
    ap.add_argument("--send-lag", type=int, default=0, metavar="TICKS",
                    help="the pro seats' send lag (ProReplayPlayer rule (k); the validity run uses "
                         "league.paths.PRO_SEND_LAG_TICKS); default 0")
    ap.add_argument("--dataset", default=None)
    a = ap.parse_args(argv)
    ds = a.dataset
    if not ds:
        try:
            from bloonsim.league.pool import load_pool

            ds = str((load_pool().get("dataset") or {}).get("path") or "")
        except Exception:  # noqa: BLE001
            ds = ""
    if not ds:
        from bloonsim.trace.dataset import default_dataset_dir

        ds = str(default_dataset_dir())
    if a.wd_scan:
        wd_scan(ds, int(a.wd_scan))
        return 0
    sync = tuple(int(x) for x in a.sync_cash.split(",") if x.strip() != "")
    led = tuple(int(x) for x in a.ledger.split(",")) if a.ledger else None
    print(f"probe_cash {a.match_id}: impose {a.impose}, sync-cash {sync} until {a.sync_until}, "
          f"send lag {a.send_lag}")
    o = run(a.match_id, ds, impose=a.impose, sync=sync, sync_until=a.sync_until, until=a.until,
            wd_first=a.wd_first, send_lag=a.send_lag)
    report(o, a.seat, a.thresh, led)  # type: ignore[arg-type]
    return 0


if __name__ == "__main__":
    sys.exit(main())
