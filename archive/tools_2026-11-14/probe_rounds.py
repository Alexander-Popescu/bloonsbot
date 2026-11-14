"""Round starts of the base game against the record's, one record at a time.

The base game (``league.validity.run_match(rec, "base")``, as ``tools/probe_ceiling.py`` plays it: both seats replayed as
recorded, the simulator's own round clock) starts its rounds where its own fields complete; the record's rounds start
where the real host's did. This probe prints, per round:

* the record's start tick, the base game's, the difference (sim - record);
* the record's side: the host's ``HostStartingARound`` messages for that round (``host_schedule``: one at the previous
  round's start = the fail-safe, then one per completion the host saw: its own field +4.5 s, the guest's message +4.0 s,
  its own after the guest's +2.0 s, sent as a pair in one tick), the start the engine's rule gives from those
  completion ticks, and the residual (record start - that);
* the simulator's side: when each field completed the previous round (``round_completed``), every timer the host added
  (``round_scheduled``: tick, reason, due tick) and the one that fired;
* the completion difference per field (sim - record), where the record's rows can be told apart.

``--impose``: the counterfactual. The base game with the record's round starts imposed: after every stop the timers for
the next round are replaced by one timer due at the record's start tick (the state is edited and the C++ copy rebuilt,
``Rollout.invalidate``; no engine or league code changed). Everything else is the base game's.

Both runs print, per seat, the lives and cash of the simulator against the record's at the first sample of each record
round, and the game's end.

    python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/probe_rounds.py MATCH_ID [--impose] [--withdrawals on|off]
        [--dataset DIR] [--quiet-rounds]
"""

from __future__ import annotations

import argparse
import functools
import math
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

print = functools.partial(print, flush=True)  # noqa: A001

CHUNK = 30
DT = 1.0 / 60.0
H_DONE, G_DONE, BOTH = 270, 240, 120  # 4.5 s, 4.0 s, 2.0 s in ticks


def _kind(e: Any) -> str:
    k = e.kind
    return str(getattr(k, "value", k))


def run(mid: str, ds: str, *, withdrawals: bool = True, impose: bool = False, upto: int | None = None
        ) -> dict[str, Any]:
    from bloonsim.fast import Rollout
    from bloonsim.league import game as G
    from bloonsim.league import validity as V
    from bloonsim.match.config import Loadout, MatchConfig, visibility_preset
    from bloonsim.match.match import new_state
    from bloonsim.match.runner import PlayerSlot, start_players
    from bloonsim.match.state import RoundTimer
    from bloonsim.players.pro import ProReplayPlayer, load_records, record_slot
    from bloonsim.trace.diff import _rules_powers

    rec = load_records(ds)[mid]
    off = int(rec.get("tick_offset") or 0)
    gd = V._gd_of(rec)
    seats = [record_slot(dict(rec), s) for s in (0, 1)]
    towers = [tuple(seats[s]["towers"]) for s in (0, 1)]
    los = tuple(Loadout(towers[s], tuple(_rules_powers(list(seats[s]["powers"]), gd, s, []))) for s in (0, 1))
    end_tick = int((rec.get("ticks") or [0, 0])[1]) - off
    max_ticks = max(0, end_tick) + G.END_PAD_TICKS
    cfg = MatchConfig(map_name=str(seats[0]["map"]), loadouts=(los[0], los[1]), seed=V.match_seed(mid),
                      map_sides=(str(seats[0]["side"]), str(seats[1]["side"])), mode=str(seats[0]["mode"]),
                      ruleset=str(seats[0]["ruleset"]), visibility=visibility_preset("memory"),
                      max_ticks=max_ticks, core="cpp_full")
    players = [ProReplayPlayer(slot=s, gd=gd, dataset=str(ds), match_id=mid, side=str(seats[s]["side"]),
                               withdrawals=bool(withdrawals)) for s in (0, 1)]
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
    rows: list[list[dict[str, Any]]] = [[], []]
    cap = int(cfg.max_ticks) + G.CHUNK_TICKS
    stops = sorted(set(at) | set(range(0, cap + CHUNK, CHUNK)))
    si = 0
    edits = 0
    set_for: dict[int, int] = {}  # round -> the due tick this probe last set

    def impose_now() -> None:
        nonlocal edits
        ms = r.state
        nxt = int(ms.round.current) + 1
        T = rst.get(nxt)
        if T is None or (upto is not None and nxt > upto):
            return
        mine = [t for t in ms.round.timers if t.round == nxt]
        if set_for.get(nxt) == T and len(mine) == 1:
            return
        n = max(1, T - int(r.tick) + 1)  # increments at ticks now .. T
        ms.round.timers = [t for t in ms.round.timers if t.round != nxt]
        ms.round.timers.append(RoundTimer(threshold=(n - 0.5) * DT, elapsed=0.0, round=nxt, reason="failsafe"))
        set_for[nxt] = T
        r.invalidate()
        edits += 1

    while not r.over and r.tick < cap:
        if impose:
            impose_now()
        while si < len(stops) and stops[si] <= r.tick:
            si += 1
        nxt = stops[si] if si < len(stops) else cap
        n = min(max(1, nxt - r.tick), cap - r.tick)
        G._drive(r, slots, n, -1, [])
        if r.over:
            break
        t = r.tick
        if t in at:
            for s, row in at[t]:
                rows[s].append({"t": t, "rec_cash": row[1], "rec_lives": row[3], "cash": float(r.cash(s)),
                                "lives": int(r.lives(s)), "round": int(r.round)})
    ms = r.state
    res = ms.result
    ev: dict[str, Any] = {"start": {}, "done": {}, "sched": {}}
    for e in ms.events.events:
        k = _kind(e)
        d = getattr(e, "data", None) or {}
        t = int(e.tick)
        if k == "round_started" and getattr(e, "player", None) is None and d.get("round") is not None:
            ev["start"].setdefault(int(d["round"]), t)
        elif k == "round_completed":
            ev["done"].setdefault(int(d.get("round") or 0), {}).setdefault(int(e.player), t)
        elif k == "round_scheduled":
            ev["sched"].setdefault(int(d.get("round") or 0), []).append((t, str(d.get("reason")), float(d.get("delay") or 0)))
    return {"rec": rec, "off": off, "rst": rst, "rows": rows, "ev": ev, "players": players, "edits": edits,
            "native": bool(r.is_native), "python_ticks": int(getattr(r, "python_ticks", 0)),
            "host": int(cfg.unknowns.host_slot),
            "lives": [int(ms.players[0].lives), int(ms.players[1].lives)],
            "end": {"reason": "cap" if res is None else str(res.reason),
                    "winner": None if res is None or res.winner is None else int(res.winner),
                    "round": int(ms.round.current or 0) if res is None else int(res.round),
                    "tick": int(ms.tick) if res is None else int(res.tick)}}


def rec_rule(rows: list[int], prev_start: int | None, failsafe_ticks: int | None, start: int
             ) -> tuple[int | None, str, dict[str, int]]:
    """The start the engine's rule gives from the record's completion rows (ticks after the fail-safe row), its name,
    and the completions told apart ({"host": tick, "guest": tick})."""
    who: dict[str, int] = {}
    cands: list[tuple[int, str]] = []
    if failsafe_ticks is not None and prev_start is not None:
        cands.append((prev_start + failsafe_ticks, "failsafe"))
    rows = sorted(rows)
    i = 0
    singles: list[int] = []
    while i < len(rows):
        if i + 1 < len(rows) and rows[i + 1] - rows[i] <= 3:  # the pair: host completed after the guest
            who["host"] = rows[i]
            cands.append((rows[i] + BOTH, "both_host_last"))
            i += 2
        else:
            singles.append(rows[i])
            i += 1
    if "host" in who:
        for a in singles:
            who.setdefault("guest", a)
            cands.append((a + G_DONE, "guest_complete"))
    elif len(singles) >= 2:
        who["host"], who["guest"] = singles[0], singles[1]
        cands.append((singles[0] + H_DONE, "host_complete"))
        cands.append((singles[1] + G_DONE, "guest_complete"))
    elif len(singles) == 1:
        a = singles[0]
        if abs(start - (a + H_DONE)) <= abs(start - (a + G_DONE)):
            who["host"] = a
            cands.append((a + H_DONE, "host_complete?"))
        else:
            who["guest"] = a
            cands.append((a + G_DONE, "guest_complete?"))
    if not cands:
        return None, "-", who
    t, name = min(cands)
    return t, name, who


def report(o: dict[str, Any], quiet_rounds: bool) -> None:
    rec, off, rst, ev = o["rec"], o["off"], o["rst"], o["ev"]
    host = o["host"]
    e = o["end"]
    print(f"=== {rec['match_id']} map {rec.get('map')} mode {rec.get('mode')} ruleset {rec.get('ruleset')}; record "
          f"result {rec.get('result')}")
    print(f"sim end: {e['reason']} winner {e['winner']} round {e['round']} tick {e['tick']} lives {o['lives']} native "
          f"{o['native']} python_ticks {o['python_ticks']} timer edits {o['edits']}")
    for s in (0, 1):
        print(f"  seat {s} replay: {o['players'][s].stats()}")
    sched_rec: dict[int, list[tuple[int, int]]] = {}
    for row in rec.get("host_schedule") or []:
        sched_rec.setdefault(int(row[1]), []).append((int(row[0]) - off, int(row[2])))
    hosts = sorted({c for v in sched_rec.values() for _t, c in v})
    print(f"record host client(s) {hosts}; sim host slot {host}; record rounds {len(rst)}, host_schedule rows "
          f"{sum(len(v) for v in sched_rec.values())}")
    if not quiet_rounds:
        print("rnd | rec start | sim start | sim-rec | record: completions seen by the host for this round (tick, "
              "start-tick) | rule on the record -> start, residual (rec - rule) | sim: field done host/guest | sim "
              "timers (tick reason due) | fired | done sim-rec host/guest")
    summary = []
    for rn in sorted(set(rst) | set(ev["start"])):
        a, b = rst.get(rn), ev["start"].get(rn)
        diff = None if a is None or b is None else b - a
        sims = ev["sched"].get(rn, [])
        fs = next((int(math.ceil(d * 60 - 1e-6)) for _t, why, d in sims if why == "failsafe"), None)
        rr = sorted(t for t, _c in sched_rec.get(rn, []))
        prev = rst.get(rn - 1)
        comp = [t for t in rr if prev is None or t > prev + 3] if rn > 1 else []
        pred, name, who = (None, "-", {}) if a is None or rn == 1 else rec_rule(comp, prev, fs, a)
        resid = None if pred is None or a is None else a - pred
        done = ev["done"].get(rn - 1, {})
        dh, dg = done.get(host), done.get(1 - host)
        fired = "-"
        if b is not None and sims:
            due = [(abs(t + int(math.ceil(d * 60 - 1e-6)) - b), why) for t, why, d in sims]
            fired = min(due)[1] + f"({min(due)[0]:+d})"
        dd_h = None if dh is None or "host" not in who else dh - who["host"]
        dd_g = None if dg is None or "guest" not in who else dg - who["guest"]
        summary.append((rn, diff, resid, name, fired, dd_h, dd_g))
        if quiet_rounds:
            continue
        rc = ", ".join(f"{t}({a - t:+d})" for t in comp) if a is not None else str(comp)
        st = ", ".join(f"{t} {why} {t + int(math.ceil(d * 60 - 1e-6))}" for t, why, d in sims)
        print(f"r{rn:<3d}| {str(a):>6} | {str(b):>6} | {'' if diff is None else format(diff, '+d'):>5} | {rc or '-'} | "
              f"{name} -> {pred}, {'' if resid is None else format(resid, '+d')} | {dh}/{dg} | {st or '-'} | {fired} | "
              f"{'' if dd_h is None else format(dd_h, '+d')}/{'' if dd_g is None else format(dd_g, '+d')}")
    print("summary rnd:sim-rec[record rule residual|rule|sim fired|done sim-rec host/guest]: "
          + "; ".join(f"r{rn}:{'' if d is None else format(d, '+d')}[{'' if x is None else format(x, '+d')}|{nm}|{fi}|"
                      f"{'' if h is None else format(h, '+d')}/{'' if g is None else format(g, '+d')}]"
                      for rn, d, x, nm, fi, h, g in summary))
    for s in (0, 1):
        rows = o["rows"][s]
        cells = []
        for rn in sorted(rst):
            x = next((x for x in rows if x["t"] >= rst[rn]), None)
            if x is None:
                break
            rc = x["rec_cash"]
            cells.append(f"r{rn} L {x['lives']}/{x['rec_lives']} $ {x['cash']:.0f}/"
                         f"{'?' if rc is None else format(float(rc), '.0f')}")
        last = rows[-1] if rows else None
        print(f"seat {s} at each record round start, sim/record lives and cash: " + "; ".join(cells))
        if last:
            print(f"  seat {s} last sample: tick {last['t']} sim round {last['round']} lives {last['lives']}/"
                  f"{last['rec_lives']} cash {last['cash']:.0f}/{last['rec_cash']}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("match_id")
    ap.add_argument("--impose", action="store_true", help="counterfactual: the record's round starts imposed")
    ap.add_argument("--impose-upto", type=int, default=None, metavar="ROUND",
                    help="impose the record's starts of rounds 1..ROUND only (the sim's own clock after)")
    ap.add_argument("--withdrawals", choices=("on", "off"), default="on")
    ap.add_argument("--dataset", default=None)
    ap.add_argument("--quiet-rounds", action="store_true", help="only the summary line, not the per-round table")
    a = ap.parse_args(argv)
    ds = a.dataset
    if not ds:
        try:
            from bloonsim.league.pool import load_pool

            ds = str((load_pool().get("dataset") or {}).get("path") or "")
        except Exception:  # noqa: BLE001 - no pool: the default dataset
            ds = ""
    if not ds:
        from bloonsim.trace.dataset import default_dataset_dir

        ds = str(default_dataset_dir())
    print(f"probe_rounds {a.match_id}: withdrawals {a.withdrawals}; "
          f"{'record round starts IMPOSED' if a.impose else 'base game'}")
    o = run(a.match_id, ds, withdrawals=a.withdrawals == "on", impose=a.impose or a.impose_upto is not None,
            upto=a.impose_upto)
    report(o, a.quiet_rounds)
    return 0


if __name__ == "__main__":
    sys.exit(main())
