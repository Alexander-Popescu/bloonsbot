"""Deaths of the base game against the record's, one seat at a time (the validity run's ``base`` game:
``league.validity.run_match(rec, "base")``: both seats replayed as recorded with the league's own switches,
``paths.PRO_WITHDRAWALS`` / ``PRO_SEND_LAG_TICKS`` / ``PRO_SEND_RTT_TICKS``, the records of ``paths.records_dataset``).

    python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/probe_deaths.py list [--validity FILE] [--bands 11-15,16-20]
    python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/probe_deaths.py rush MATCH_ID SLOT [--window 3600]
        [--impose] [--sync-cash 0,1] [--send-lag N] [--send-rtt N|off] [--pad TICKS] [--no-sell SLOT]
    python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/probe_deaths.py classify MATCH_ID/SLOT [MATCH_ID/SLOT ...]
        [--band-hi 20] [--no-impose]

``list``: the base cells of a validity file's base games (``validity.seat_cells`` over its ``detail`` rows, the record
part rebuilt with ``validity.recorded_rounds``) that disagree, per band: seat, kind, why, recorded and simulated death
round, the game's end.

``rush`` (question A: a seat that died in the record and does not die in the base game): the record's last ``--window``
ticks (the opponent's sends by set / camo / regrow and round, both seats' power uses, the seat's lives at every change
and the sizes of its lives steps, the seat's own actions) against the simulator over the same ticks: what became of
every recorded send of the opponent (accepted and at which tick and sim round, refused with the reason, dropped with the
reason, not played), the powers that fired, the seat's lives at the same ticks, its leaks by bloon, the pops of each of
its towers inside the window, both boards at the window's end, the bloons left on its field at the game's end, the
round starts of both games. Counterfactuals (one thing changed, probe only): ``--impose`` the record's round starts
(``tools/probe_rounds.py``'s timer edit), ``--sync-cash`` the record's cash at every sample, ``--send-lag`` /
``--send-rtt`` another send clock, ``--pad`` more ticks after the record's end (default ``game.END_PAD_TICKS``),
``--no-sell SLOT`` the seat's recorded sales are not played.

``classify`` (question B: a seat that dies in the base game while the record survives the band): per seat the base
game and the control with the record's round starts imposed; the first round by whose end the seat's lives are more
than :data:`PART_LIVES` under the record's, the purchases the replay dropped or the engine refused before that round's
end, the cash difference there, the record's lives at the band's end, and the class.
"""

from __future__ import annotations

import argparse
import functools
import json
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

print = functools.partial(print, flush=True)  # noqa: A001

DT = 1.0 / 60.0
#: sim and record part at the first record round start where the sim's lives are this far from the record's
PART_LIVES = 10
#: "razor-edge": the record ends the band with fewer lives than this
RAZOR_LIVES = 30
_BUY = ("PlaceTower", "UpgradeTower")


def _kind(e: Any) -> str:
    k = e.kind
    return str(getattr(k, "value", k))


def _pool_ds() -> str:
    try:
        from bloonsim.league.pool import load_pool

        ds = str((load_pool().get("dataset") or {}).get("path") or "")
    except Exception:  # noqa: BLE001
        ds = ""
    if not ds:
        from bloonsim.trace.dataset import default_dataset_dir

        ds = str(default_dataset_dir())
    return ds


def _record(mid: str) -> tuple[dict[str, Any], str]:
    from bloonsim.league import paths
    from bloonsim.players.pro import load_records

    rds = str(paths.records_dataset(_pool_ds(), mid))
    return load_records(rds)[mid], rds


def _desc(a: Any, types: dict[int, str] | None = None) -> str:
    n = type(a).__name__
    tid = getattr(a, "tower_id", None)
    tt = ""
    if tid is not None:
        tt = f"#{tid}" + (f"({types[int(tid)]})" if types and int(tid) in types else "")
    if n == "PlaceTower":
        return f"Place {a.tower}"
    if n == "UpgradeTower":
        return f"Upgrade {tt} path {a.path}"
    if n == "SendBloons":
        return f"Send {a.bloonset}" + (" camo" if a.camo else "") + (" regrow" if a.regrow else "")
    if n == "ActivatePower":
        tg = getattr(a, "target_tower_id", None)
        return f"Power {a.power}" + (f" target_tower_id {tg} at ({a.x}, {a.y})" if tg is not None else "")
    return f"{n} {tt}".strip()


def _timeline(rec: dict[str, Any], s: int, off: int) -> list[tuple[int, int]]:
    return sorted((int(t) - off, int(n)) for t, n in (rec.get("lives") or {}).get(str(s)) or [])


def _at(tl: list[tuple[int, Any]], t: int) -> Any:
    v = None
    for tt, n in tl:
        if tt <= t:
            v = n
        else:
            break
    return v


# ------------------------------------------------------------------------------------------------------------------
def play(mid: str, *, impose: bool = False, sync_cash: tuple[int, ...] = (), pad: int | None = None,
         send_lag: int | None = None, send_rtt: Any = "paths", no_sell: tuple[int, ...] = (),
         fix_knockout: bool = False) -> dict[str, Any]:
    """The base game of ``mid`` (``validity.run_match(rec, "base")``'s configuration, players and loop) with what the
    reports need kept."""
    from bloonsim.fast import Rollout
    from bloonsim.league import game as G
    from bloonsim.league import paths
    from bloonsim.league import validity as V
    from bloonsim.match.match import new_state
    from bloonsim.match.runner import PlayerSlot, start_players
    from bloonsim.match.state import RoundTimer
    from bloonsim.players.pro import ProReplayPlayer

    class Logged(ProReplayPlayer):
        def _init_state(self) -> None:
            super()._init_state()
            self.drops: list[tuple[int, int, str, Any]] = []
            self.results: list[tuple[int, int, int, bool, str | None, Any]] = []
            self.knock: list[tuple[int, int, str, float]] = []
            self._now = -1

        def reset(self, info: Any) -> None:
            super().reset(info)
            if self.slot in no_sell:
                self._todo = [it for it in self._todo if type(it.action).__name__ != "SellTower"]
            self.items = {it.idx: it for it in self._todo}

        def _drop(self, it: Any, why: str) -> None:
            self.drops.append((self._now, int(it.tick), why, it.action))
            super()._drop(it, why)

        def _match(self, r: Any) -> Any:
            s = super()._match(r)
            if s is not None:
                self.results.append((self._now, int(s.item.idx), int(s.item.tick), bool(r.accepted),
                                     None if r.reason is None else r.reason.value, s.action))
            return s

        def act(self, obs: Any) -> Any:
            self._now = int(obs.tick)
            return super().act(obs)

        def _resolve(self, a: Any) -> Any:
            act, why = super()._resolve(a)
            tg = getattr(act, "target_tower_id", None) if act is not None else None
            if (fix_knockout and type(a).__name__ == "ActivatePower" and isinstance(tg, int) and tg > 0
                    and "KnockOut" in str(a.power)):
                # counterfactual: the record's raw game tower id -> the victim's standing tower nearest the picked point
                import dataclasses as _dc

                best = None
                for tid, tw in box["r"].state.sides[1 - self.slot].towers.items():
                    if tw.kind in ("aircraft", "power") or tw.flags.get("sold"):
                        continue
                    d = (float(tw.x) - float(a.x)) ** 2 + (float(tw.y) - float(a.y)) ** 2
                    if best is None or d < best[0]:
                        best = (d, int(tid), tw.type_name)
                if best is not None:
                    self.knock.append((self._now, best[1], best[2], round(best[0] ** 0.5, 1)))
                    act = _dc.replace(act, target_tower_id=best[1])
            return act, why

    box: dict[str, Any] = {}
    t_wall = time.perf_counter()
    rec, rds = _record(mid)
    off = int(rec.get("tick_offset") or 0)
    gd = V._gd_of(rec)
    # [retime] the league's switch; off when the record's round starts are imposed (the inputs keep the record's clock)
    rt = bool(getattr(paths, "PRO_PHASE_RETIME", False)) and not impose
    cfg, seats = V.record_match_config(rec, gd, retime=rt)
    death = V.record_death(rec) if rt else None  # [end-at-death] re-timed with the inputs
    if pad is not None:
        import dataclasses

        cfg = dataclasses.replace(cfg, max_ticks=int(cfg.max_ticks) - G.END_PAD_TICKS + int(pad))
    lag = int(paths.PRO_SEND_LAG_TICKS) if send_lag is None else int(send_lag)
    rtt = G._rtt(paths) if send_rtt == "paths" else send_rtt
    players = [Logged(slot=s, gd=gd, dataset=rds, match_id=mid, side=str(seats[s]["side"]),
                      withdrawals=bool(paths.PRO_WITHDRAWALS), send_lag=lag, send_rtt=rtt, retime=rt)
               for s in (0, 1)]
    slots = [PlayerSlot(p, decision_period_ticks=1, reaction_delay_ticks=0) for p in players]
    r = Rollout(new_state(cfg, gd), gd, copy=False, require_native=False)
    box["r"] = r
    for i, p in enumerate(players):  # as validity.run_match: the seats share their placements ([opp-ref])
        p.bind_match(r, i)
    start_players(r, (slots[0], slots[1]))
    rst = {int(x["round"]): int(x["start"][0]) - off for x in rec.get("rounds") or []
           if (x.get("start") or [None])[0] is not None}
    series: dict[int, dict[int, list[Any]]] = {0: {}, 1: {}}
    for s in (0, 1):
        for row in (rec.get("series") or {}).get(str(s), []):
            series[s][int(row[0]) - off] = row
    cap = int(cfg.max_ticks) + G.CHUNK_TICKS
    step = 30 if (impose or sync_cash) else G.CHUNK_TICKS
    samples: list[dict[str, Any]] = []
    set_for: dict[int, int] = {}
    edits = 0

    def impose_now() -> bool:
        ms = r.state
        nxt = int(ms.round.current) + 1
        T = rst.get(nxt)
        if T is None:
            return False
        mine = [t for t in ms.round.timers if t.round == nxt]
        if set_for.get(nxt) == T and len(mine) == 1:
            return False
        n = max(1, T - int(r.tick) + 1)
        ms.round.timers = [t for t in ms.round.timers if t.round != nxt]
        ms.round.timers.append(RoundTimer(threshold=(n - 0.5) * DT, elapsed=0.0, round=nxt, reason="failsafe"))
        set_for[nxt] = T
        return True

    lim = None
    pad_t = G.END_PAD_TICKS if pad is None else int(pad)
    while not r.over and r.tick < cap:
        if death is not None and lim is None:
            lim = V.retimed_limit(death, players, pad_t)
        if lim is not None and r.tick >= lim:
            break
        edit = False
        if impose:
            edit = impose_now()
        if sync_cash:
            t = int(r.tick)
            for s in sync_cash:
                row = series[s].get(t) or series[s].get(t - 1)
                near = [series[s][k] for k in range(t - step + 1, t + 1) if k in series[s]]
                row = near[-1] if near else None
                if row is not None and row[1] is not None:
                    r.state.players[s].cash = float(row[1])
                    edit = True
        if edit:
            r.invalidate()
            edits += 1
        G._drive(r, slots, min(step, cap - r.tick, (lim - int(r.tick)) if lim is not None else step), -1, [])
        ms = r.state
        pops = [dict((getattr(ms.sides[s], "stats", None) or {}).get("pops_by_tower") or {}) for s in (0, 1)]
        samples.append({"t": int(ms.tick), "lives": [int(ms.players[0].lives), int(ms.players[1].lives)],
                        "cash": [float(ms.players[0].cash), float(ms.players[1].cash)],
                        "round": int(ms.round.current or 0), "pops": pops})
    ms = r.state
    res = ms.result
    ev: dict[str, Any] = {"round": {}, "leaks": [[], []], "lost": [[], []], "sends": [[], []], "queued": [[], []],
                          "board": [[], []], "types": [{}, {}], "powers": [], "abilities": [[], []],
                          "kinds": Counter()}
    for e in ms.events.events:
        k = _kind(e)
        ev["kinds"][k] += 1
        d = getattr(e, "data", None) or {}
        p = getattr(e, "player", None)
        t = int(e.tick)
        if k == "round_started":
            if d.get("round") is not None:
                ev["round"].setdefault(int(d["round"]), t)
            continue
        if p not in (0, 1):
            continue
        p = int(p)
        if k == "bloon_leaked":
            sd = getattr(e, "side", None)
            ev["leaks"][p if sd is None else int(sd)].append((t, str(d.get("type")), int(d.get("rbe") or 0),
                                                              bool(d.get("sent")), bool(d.get("camo")),
                                                              bool(d.get("regrow"))))
        elif k == "lives_lost":
            ev["lost"][p].append((t, int(d.get("amount") or 0)))
        elif k == "send_purchased":
            ev["sends"][p].append((t, str(d.get("bloonset")), bool(d.get("camo")), bool(d.get("regrow"))))
        elif k == "send_started":
            ev["queued"][p].append((t, str(d.get("bloonset"))))
        elif k == "power_activated":
            ev["powers"].append((t, p, str(d.get("power")), getattr(e, "side", None)))
        elif k == "ability_used":
            ev["abilities"][p].append((t, dict(d)))
        elif k == "tower_placed":
            ev["board"][p].append((t, "place", int(d["tower_id"]), str(d.get("type"))))
            ev["types"][p][int(d["tower_id"])] = str(d.get("type"))
        elif k == "tower_upgraded":
            ev["board"][p].append((t, "upgrade", int(d["tower_id"]), int(d.get("path") or 0)))
        elif k == "tower_sold":
            ev["board"][p].append((t, "sell", int(d["tower_id"]), None))
    left: list[Counter] = [Counter(), Counter()]
    for s in (0, 1):
        try:
            b = ms.sides[s].bloons
            for i in range(b.n):
                if b.alive[i]:
                    left[s][gd.bloon_order[int(b.type_idx[i])] + (" sent" if b.sent[i] else " nat")] += 1
        except Exception as e:  # noqa: BLE001 - a probe
            left[s]["(field not readable: " + type(e).__name__ + ")"] += 1
    return {"rec": rec, "off": off, "rst": rst, "series": series, "samples": samples, "ev": ev, "players": players,
            "gd": gd, "left": left, "edits": edits, "native": bool(r.is_native), "cap": cap,
            "lives": [int(ms.players[0].lives), int(ms.players[1].lives)],
            "end": {"reason": "cap" if res is None else str(res.reason),
                    "winner": None if res is None or res.winner is None else int(res.winner),
                    "round": int(ms.round.current or 0) if res is None else int(res.round),
                    "tick": int(ms.tick) if res is None else int(res.tick)},
            "wall": time.perf_counter() - t_wall}


def sim_board(ev: dict[str, Any], p: int, tick: int) -> dict[int, list[Any]]:
    b: dict[int, list[Any]] = {}
    for t, what, tid, x in ev["board"][p]:
        if t > tick:
            break
        if what == "place":
            b[tid] = [x, 0, 0]
        elif what == "upgrade" and tid in b:
            b[tid][1 + int(x)] += 1
        elif what == "sell":
            b.pop(tid, None)
    return b


def rec_board(rec: dict[str, Any], p: int, tick: int, off: int) -> list[tuple[str, int, int]]:
    b: dict[int, list[Any]] = {}
    for a in sorted((a for a in rec.get("actions") or () if int(a.get("p", -1)) == p), key=lambda a: int(a["tick"])):
        if int(a["tick"]) - off > tick:
            break
        k = a.get("tower")
        if k is None:
            continue
        k = int(k)
        if a["type"] == "PlaceTower":
            b[k] = [str(a.get("tower_type")), 0, 0]
        elif a["type"] == "UpgradeTower" and k in b and a.get("path") in (0, 1):
            b[k][1 + int(a["path"])] += 1
        elif a["type"] == "SellTower":
            b.pop(k, None)
    return sorted((v[0], v[1], v[2]) for v in b.values())


def _fmt(b: Any) -> str:
    c = Counter(f"{t} {a}/{x}" for t, a, x in b)
    return ", ".join(f"{k}" + (f" x{n}" if n > 1 else "") for k, n in sorted(c.items())) or "(empty)"


def _sim_at(samples: list[dict[str, Any]], t: int) -> dict[str, Any] | None:
    v = None
    for x in samples:
        if x["t"] <= t:
            v = x
        else:
            break
    return v


def _sim_round(ev: dict[str, Any], t: int) -> int:
    return max((r for r, tt in ev["round"].items() if tt <= t), default=0)


# ------------------------------------------------------------------------------------------------------------------
def cmd_list(a: argparse.Namespace) -> int:
    from bloonsim.league import paths
    from bloonsim.league import validity as V

    path = Path(a.validity) if a.validity else paths.path(paths.VALIDITY)
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    want = set(a.bands.split(",")) if a.bands else None
    rows = [g for g in doc.get("detail") or [] if g.get("mode") == "base"]
    print(f"{path}: {len(rows)} base games; records dataset {doc.get('records_dataset')}")
    tally: Counter = Counter()
    for g in sorted(rows, key=lambda g: str(g["match_id"])):
        mid = str(g["match_id"])
        try:
            rec, _ = _record(mid)
            gd = V._gd_of(rec)
            g = dict(g)
            g["record"] = {}
            for s in (0, 1):
                rr = V.recorded_rounds(rec, s, gd)
                g["record"][str(s)] = {"rounds": rr, **V.record_outcome(rec, s, rr)}
        except Exception as e:  # noqa: BLE001
            print(f"  {mid}: record not readable ({type(e).__name__}: {e})")
            continue
        for s in (0, 1):
            for c in V.seat_cells(g, s):
                if "censored" in c:
                    tally[(c["band"], "censored " + c["censored"])] += 1
                    continue
                tally[(c["band"], c["kind"] + (" agree" if c["agree"] else " " + str(c["why"])))] += 1
                if c["agree"] or (want is not None and c["band"] not in want):
                    continue
                ro = g["record"][str(s)]
                last = [x for x in ro["rounds"] if x["r"] <= c["rounds"][1]]
                lv = last[-1]["lives_end"] if last else None
                print(f"  {c['band']:>6s} {mid}/{s}: {c['kind']} {c['why']}; record "
                      f"{'died r' + str(ro['death_round']) if ro['died'] else 'alive to r' + str(ro['final_round'])}"
                      f" ({ro['ended']}), record lives at the band's last round end {lv}; sim "
                      f"{'died r' + str(c['sim_dr']) if c.get('sim_dr') else 'alive'}; game end {g['end']} lives "
                      f"{g['lives']}")
    for k in sorted(tally):
        print(f"  {k[0]:>6s} {k[1]}: {tally[k]}")
    return 0


# ------------------------------------------------------------------------------------------------------------------
def cmd_rush(a: argparse.Namespace) -> int:
    mid, s = a.match_id, int(a.slot)
    o = 1 - s
    sync = tuple(int(x) for x in a.sync_cash.split(",") if x.strip() != "")
    nosell = tuple(int(x) for x in a.no_sell.split(",") if x.strip() != "")
    rtt: Any = "paths" if a.send_rtt is None else (None if a.send_rtt == "off" else int(a.send_rtt))
    cf = [x for x in (("impose" if a.impose else ""), (f"sync-cash {sync}" if sync else ""),
                      (f"send-lag {a.send_lag}" if a.send_lag is not None else ""),
                      (f"send-rtt {a.send_rtt}" if a.send_rtt is not None else ""),
                      (f"pad {a.pad}" if a.pad is not None else ""), (f"no-sell {nosell}" if nosell else "")) if x]
    g = play(mid, impose=a.impose, sync_cash=sync, pad=a.pad, send_lag=a.send_lag, send_rtt=rtt, no_sell=nosell,
             fix_knockout=a.fix_knockout)
    if a.fix_knockout:
        cf.append("fix-knockout")
        for p in (0, 1):
            print(f"fix-knockout seat {p}: (tick, victim tower id, type, distance from the picked point) "
                  f"{g['players'][p].knock}")
    rec, off, ev, rst = g["rec"], g["off"], g["ev"], g["rst"]
    res = rec.get("result") or {}
    T1 = int((rec.get("ticks") or [0, 0])[1]) - off
    if a.at is not None:  # another window: the --window ticks up to this engine tick
        T1 = int(a.at)
    T0 = T1 - int(a.window)
    tl = _timeline(rec, s, off)
    tlo = _timeline(rec, o, off)
    dead_t = next((t for t, n in tl if n <= 0), None)
    names = {int(pl["slot"]): pl for pl in rec["players"]}
    print(f"=== rush {mid} seat {s} ({names[s].get('name')}; towers {names[s].get('towers')}) against seat {o} "
          f"({names[o].get('name')}; towers {names[o].get('towers')}); map {rec.get('map')} {rec.get('mode')}/"
          f"{rec.get('ruleset')}; counterfactual: {', '.join(cf) or 'none (base)'}")
    print(f"record: result {res}; end tick {T1} (engine), seat's lives reach 0 at tick {dead_t}; last lives seat "
          f"{tl[-1] if tl else None}, opponent {tlo[-1] if tlo else None}; rounds {min(rst) if rst else None}.."
          f"{max(rst) if rst else None}")
    e = g["end"]
    print(f"sim: end {e['reason']} winner {e['winner']} round {e['round']} tick {e['tick']} lives {g['lives']} "
          f"(cap {g['cap']}); native {g['native']}; timer/cash edits {g['edits']}; wall {g['wall']:.0f} s")
    for p in (0, 1):
        print(f"  seat {p} replay: {g['players'][p].stats()}")
    print(f"  event kinds: {dict(g['ev']['kinds'])}")
    line = []
    for rn in sorted(set(rst) | set(ev["round"])):
        x, y = rst.get(rn), ev["round"].get(rn)
        if (x is not None and x >= T0 - 3600) or (y is not None and y >= T0 - 3600):
            line.append(f"r{rn}: {x}/{y}" + (f" ({y - x:+d})" if x is not None and y is not None else ""))
    print("round starts record/sim (sim - record): " + "; ".join(line))
    # ---- the record's window
    print(f"\n--- record, ticks {T0}..{T1} (the last {a.window} ticks)")
    print(f"  seat's lives before the window {_at(tl, T0)}; changes: "
          + ", ".join(f"{t}:{n}" for t, n in tl if T0 < t <= T1))
    steps = Counter()
    prev = _at(tl, T0)
    for t, n in tl:
        if T0 < t <= T1 and prev is not None:
            if prev - n > 0:
                steps[prev - n] += 1
        if t > T0 or True:
            prev = n if t <= T1 else prev
    print(f"  lives steps in the window (size x count): " + ", ".join(f"{k} x{v}" for k, v in sorted(steps.items())))
    rs = [x for x in rec.get("sends") or () if int(x["p"]) == o and T0 < int(x["tick"]) - off <= T1]
    c = Counter((x["bloonset"], bool(x.get("camo")), bool(x.get("regen")), x.get("r")) for x in rs)
    print(f"  opponent's sent waves seen in the seat's queue: {len(rs)}: "
          + "; ".join(f"{k[0]}{' camo' if k[1] else ''}{' regrow' if k[2] else ''} r{k[3]} x{n}"
                      for k, n in sorted(c.items(), key=lambda kv: (kv[0][3] or 0, kv[0][0]))))
    ra = [x for x in rec.get("actions") or () if x["type"] == "SendBloons" and int(x["p"]) == o
          and T0 < int(x["tick"]) - off <= T1]
    print(f"  opponent's SendBloons actions: {len(ra)}"
          + ("" if len(ra) == len(rs) else "  <differs from the queue's waves"))
    skip = ("cash_before", "income_before", "dt", "type", "p", "tick", "x", "y", "eco", "count", "bloon", "category")
    for x in rec.get("actions") or ():
        t = int(x["tick"]) - off
        if T0 < t <= T1 and x["type"] == "ActivatePower":
            rest = {k: v for k, v in x.items() if k not in skip and v not in (None, False)}
            print(f"  power: {t} seat {x['p']} {rest}")
    own = [x for x in rec.get("actions") or () if int(x["p"]) == s and T0 < int(x["tick"]) - off <= T1
           and x["type"] in ("PlaceTower", "UpgradeTower", "SellTower", "UseAbility")]
    print(f"  seat's own actions: " + "; ".join(
        f"{int(x['tick']) - off} {x['type']} {x.get('tower_type') or ''}#{x.get('tower')}"
        + (f" path {x.get('path')}" if x["type"] == "UpgradeTower" else "") for x in own))
    # ---- the simulator on the same ticks
    print(f"\n--- simulator, ticks {T0}..{T1} (and to its end {e['tick']})")
    pl = g["players"][o]
    by_idx: dict[int, list[Any]] = {}
    for now, idx, due, acc, why, act in pl.results:
        by_idx.setdefault(idx, []).append((now, acc, why))
    dropped = {(tk, id(act)): (now, why) for now, tk, why, act in pl.drops}
    fate: Counter = Counter()
    detail = []
    n_send = 0
    for idx, it in sorted(pl.items.items()):
        if type(it.action).__name__ != "SendBloons":
            continue
        if not (T0 < int(it.tick) <= T1 + 60):
            continue
        n_send += 1
        rr = by_idx.get(idx) or []
        acc = next((x for x in rr if x[1]), None)
        key = _desc(it.action)
        if acc is not None:
            rn = _sim_round(ev, acc[0])
            late = acc[0] - int(it.tick)
            fate[(key, f"accepted r{rn}" + (f" late>{30}" if late > 30 else ""))] += 1
            if late > 30:
                detail.append(f"{key} due {it.tick} accepted {acc[0]} (+{late})")
        elif (int(it.tick), id(it.action)) in dropped:
            now, why = dropped[(int(it.tick), id(it.action))]
            fate[(key, f"DROPPED {why}")] += 1
            detail.append(f"{key} due {it.tick} dropped at {now} [{why}]")
        elif rr:
            fate[(key, f"REFUSED {rr[-1][2]}")] += 1
            detail.append(f"{key} due {it.tick} refused at {rr[-1][0]} [{rr[-1][2]}] after {len(rr)} tries")
        else:
            fate[(key, "NOT PLAYED (game over or still waiting)")] += 1
            detail.append(f"{key} due {it.tick} not played")
    print(f"  opponent's recorded sends due in the window: {n_send}: "
          + "; ".join(f"{k[0]} -> {k[1]} x{n}" for k, n in sorted(fate.items())))
    for d in detail[:40]:
        print(f"    {d}")
    ss = Counter((b, cm, rg, _sim_round(ev, t)) for t, b, cm, rg in ev["sends"][o] if T0 < t <= T1 + 60)
    print(f"  sim send_purchased by the opponent: {sum(ss.values())}: "
          + "; ".join(f"{k[0]}{' camo' if k[1] else ''}{' regrow' if k[2] else ''} r{k[3]} x{n}"
                      for k, n in sorted(ss.items(), key=lambda kv: (kv[0][3], kv[0][0]))))
    print("  sim powers fired (tick, seat, power, on side): "
          + ("; ".join(f"{t} p{p} {nm} side {sd}" for t, p, nm, sd in ev["powers"] if T0 < t <= e["tick"]) or "none"))
    for p in (0, 1):
        bad = [(now, why, _desc(act)) for now, tk, why, act in g["players"][p].drops
               if type(act).__name__ in ("ActivatePower", "UseAbility", "SellTower", "SendBloons") + _BUY]
        ref = [(now, f"r{_sim_round(ev, now)}", why, _desc(act)) for now, idx, due, acc, why, act
               in g["players"][p].results
               if not acc and why not in ("insufficient_cash", "send_locked", "queue_full")]
        qf = Counter(f"r{_sim_round(ev, now)}" for now, idx, due, acc, why, act in g["players"][p].results
                     if not acc and why == "queue_full")
        print(f"  seat {p} whole game: drops (power / ability / sale / purchase / send): {bad[:12]}; refusals other "
              f"than cash / lock / queue: {ref[:12]}; queue_full results by round: {dict(qf)}")
    print(f"  sim tower ids placed: seat {s} {sorted(ev['types'][s].items())}; seat {o} "
          f"{sorted(ev['types'][o].items())}")
    sm0, sm1 = _sim_at(g["samples"], T0), _sim_at(g["samples"], T1)
    print(f"  seat's lives: sim {sm0['lives'][s] if sm0 else None} at {T0} -> {sm1['lives'][s] if sm1 else None} at "
          f"{T1} -> {g['lives'][s]} at the end; record {_at(tl, T0)} -> {_at(tl, T1)}")
    def sim_lives(t: int) -> int:  # exact: the final lives plus what was lost after t
        return g["lives"][s] + sum(x for tt, x in ev["lost"][s] if tt > t)

    ch = [x for x in tl if T0 < x[0] <= T1]
    print("  sim/record lives at the record's changes (every 3rd and the last): " + ", ".join(
        f"{t}:{sim_lives(t)}/{n}" for i, (t, n) in enumerate(ch) if i % 3 == 0 or i == len(ch) - 1))
    cum = 0
    marks = []
    for t, x in ev["lost"][s]:
        if t > T0:
            cum += x
            marks.append((t, cum))
    print("  sim lives lost from the window's start (tick:cumulative, every 4th and the last): " + ", ".join(
        f"{t}:{c_}" for i, (t, c_) in enumerate(marks) if i % 4 == 0 or i == len(marks) - 1))
    grp: dict[str, list[int]] = {}
    for x in rs:
        grp.setdefault(str(x["bloonset"]) + (" camo" if x.get("camo") else "") + (" regrow" if x.get("regen") else ""),
                       []).append(int(x["tick"]) - off)
    print("  record send ticks by set (first..last xN): " + "; ".join(
        f"{k} {min(v)}..{max(v)} x{len(v)}" for k, v in sorted(grp.items(), key=lambda kv: min(kv[1]))))
    grp = {}
    for t, b, cm, rg in ev["sends"][o]:
        if T0 < t <= T1 + 60:
            grp.setdefault(b + (" camo" if cm else "") + (" regrow" if rg else ""), []).append(t)
    print("  sim purchase ticks by set (first..last xN):  " + "; ".join(
        f"{k} {min(v)}..{max(v)} x{len(v)}" for k, v in sorted(grp.items(), key=lambda kv: min(kv[1]))))
    print(f"  opponent's lives: sim {sm0['lives'][o] if sm0 else None} -> {sm1['lives'][o] if sm1 else None} -> "
          f"{g['lives'][o]}; record {_at(tlo, T0)} -> {_at(tlo, T1)}")
    print(f"  cash at {T0} / {T1}: seat sim {sm0['cash'][s] if sm0 else 0:.0f} / {sm1['cash'][s] if sm1 else 0:.0f}, "
          f"record {(_near(g['series'][s], T0) or [0, None])[1]} / {(_near(g['series'][s], T1) or [0, None])[1]}; "
          f"opponent sim {sm0['cash'][o] if sm0 else 0:.0f} / {sm1['cash'][o] if sm1 else 0:.0f}, record "
          f"{(_near(g['series'][o], T0) or [0, None])[1]} / {(_near(g['series'][o], T1) or [0, None])[1]}")
    lk: Counter = Counter()
    lr: Counter = Counter()
    for t, typ, rbe, sent, cm, rg in ev["leaks"][s]:
        if T0 < t:
            k = (typ, "sent" if sent else "nat")
            lk[k] += 1
            lr[k] += rbe
    print("  sim leaks on the seat's field from the window's start: "
          + (", ".join(f"{k[0]} {k[1]} x{n} ({lr[k]} lives)" for k, n in lk.most_common()) or "none"))
    types = ev["types"][s]
    bd = sim_board(ev, s, e["tick"])
    p0 = (sm0 or {"pops": [{}, {}]})["pops"][s]
    p1 = g["samples"][-1]["pops"][s] if g["samples"] else {}
    rows = []
    for k, v in p1.items():
        d = int(v) - int(p0.get(k, 0))
        if d:
            tw = bd.get(int(k))
            rows.append((d, f"{types.get(int(k), '?')}#{k}" + (f" {tw[1]}/{tw[2]}" if tw else " (sold/sub)")))
    print("  sim pops by the seat's towers from the window's start to the end: "
          + (", ".join(f"{n} {t}" for n, t in sorted(rows, reverse=True)) or "none (no pops_by_tower stat)"))
    sb = sorted((v[0], v[1], v[2]) for v in sim_board(ev, s, T1).values())
    rb = rec_board(rec, s, T1, off)
    print(f"  board sim at {T1}:    {_fmt(sb)}")
    print(f"  board record at {T1}: {_fmt(rb)}" + ("" if sb == rb else "  <DIFFERENT: missing in sim "
                                                    + _fmt(sorted((Counter(rb) - Counter(sb)).elements()))
                                                    + "; extra in sim "
                                                    + _fmt(sorted((Counter(sb) - Counter(rb)).elements()))))
    print(f"  bloons on the seat's field at the sim's end: {dict(g['left'][s]) or 'none'}; on the opponent's: "
          f"{dict(g['left'][o]) or 'none'}")
    # per round table: record lost / sim lost
    cells = []
    for rn in sorted(rst):
        a0, a1 = rst[rn], rst.get(rn + 1, T1)
        b0, b1 = _at(tl, a0), _at(tl, a1)
        s0, s1 = ev["round"].get(rn), ev["round"].get(rn + 1, e["tick"] + 1)
        sl = None if s0 is None else sum(x for t, x in ev["lost"][s] if s0 <= t < s1)
        cells.append(f"r{rn} {None if b0 is None or b1 is None else b0 - b1}/{sl}")
    print("  per round record lost / sim lost (each in its own round): " + "; ".join(cells))
    return 0


def _near(ser: dict[int, list[Any]], t: int) -> list[Any] | None:
    ks = [k for k in ser if k <= t]
    return ser[max(ks)] if ks else None


# ------------------------------------------------------------------------------------------------------------------
def _part(g: dict[str, Any], s: int) -> tuple[int | None, int | None, int | None]:
    """(round, sim lives, record lives): the first record round by whose end (the next round's recorded start; the
    record's end for the last) the sim's lives are more than PART_LIVES under the record's."""
    rec, off, rst = g["rec"], g["off"], g["rst"]
    tl = _timeline(rec, s, off)
    T1 = int((rec.get("ticks") or [0, 0])[1]) - off
    for rn in sorted(rst):
        t = rst.get(rn + 1, T1)
        sm = _sim_at(g["samples"], t)
        rl = _at(tl, t)
        if sm is None or rl is None:
            continue
        if sm["t"] < t - 120:  # the sim game ended before this tick: its final lives
            sl = g["lives"][s]
        else:
            sl = sm["lives"][s]
        if sl < rl - PART_LIVES:
            return rn, sl, rl
    return None, None, None


def cmd_classify(a: argparse.Namespace) -> int:
    hi = int(a.band_hi)
    tally: Counter = Counter()
    print("seat | sim death (base) | first parting round (sim/record lives at its end) | purchases dropped / refused "
          "before it | cash sim - record at its start | record lives at the band's end | control (record round starts "
          "imposed): death | class")
    for seat in a.seats:
        mid, sl = seat.rsplit("/", 1)
        s = int(sl)
        g = play(mid)
        rec, off, rst, ev = g["rec"], g["off"], g["rst"], g["ev"]
        tl = _timeline(rec, s, off)
        T1 = int((rec.get("ticks") or [0, 0])[1]) - off
        dr = g["end"]["round"] if g["lives"][s] <= 0 else None
        pr, sl_, rl_ = _part(g, s)
        t_end = rst.get((pr or 0) + 1, T1) if pr else g["end"]["tick"]
        t_beg = rst.get(pr, 0) if pr else 0
        pl = g["players"][s]
        types = ev["types"][s]
        dr_buy = [(now, why, _desc(act, types)) for now, tk, why, act in pl.drops
                  if now <= t_end and type(act).__name__ in _BUY]
        rf_buy = [(now, why, _desc(act, types)) for now, idx, due, acc, why, act in pl.results
                  if not acc and now <= t_end and type(act).__name__ in _BUY
                  and why not in ("insufficient_cash",)]
        cash_drops = [x for x in dr_buy if x[1] == "cash"]
        sm = _sim_at(g["samples"], t_beg)
        rrow = _near(g["series"][s], t_beg)
        dc = None if sm is None or rrow is None or rrow[1] is None else sm["cash"][s] - float(rrow[1])
        band_t = rst.get(hi + 1, T1)
        rec_band = _at(tl, band_t)
        starts = "; ".join(f"r{rn}{ev['round'][rn] - rst[rn]:+d}" for rn in sorted(rst)
                           if rn in ev["round"] and (pr is None or pr - 3 <= rn <= pr))
        ctl = "-"
        ctl_dies = None
        if not a.no_impose:
            h = play(mid, impose=True)
            ctl_dr = h["end"]["round"] if h["lives"][s] <= 0 else None
            cpr, csl, crl = _part(h, s)
            ctl_dies = ctl_dr is not None and ctl_dr <= hi
            ctl = (f"{'dies r' + str(ctl_dr) if ctl_dr else 'alive'} (end {h['end']['reason']} r{h['end']['round']} "
                   f"lives {h['lives']}; parts r{cpr} {csl}/{crl}; drops "
                   f"{dict(Counter(why for now, tk, why, act in h['players'][s].drops if type(act).__name__ in _BUY))})")
        if cash_drops:
            cls = "cash short"
        elif ctl_dies is False:
            cls = "round clock"
        elif rec_band is not None and rec_band < RAZOR_LIVES:
            cls = "razor-edge"
        else:
            cls = "lives lost with cash matching"
        flags = []
        if ctl_dies is False and cls != "round clock":
            flags.append("control survives")
        if rec_band is not None and rec_band < RAZOR_LIVES and cls != "razor-edge":
            flags.append("razor")
        if dc is not None and dc < -300 and cls != "cash short":
            flags.append(f"cash {dc:+.0f}")
        tally[cls] += 1
        print(f"{seat} | {'r' + str(dr) if dr else 'alive'} (end {g['end']['reason']} r{g['end']['round']} lives "
              f"{g['lives']}, {g['wall']:.0f} s) | r{pr} ({sl_}/{rl_}); round starts sim-rec {starts} | dropped "
              f"{dr_buy[:6]} refused {rf_buy[:4]} | {'' if dc is None else format(dc, '+.0f')} | {rec_band} | {ctl} | "
              f"{cls}" + (f" [{', '.join(flags)}]" if flags else ""))
        if pr:
            lk: Counter = Counter()
            for t, typ, rbe, sent, cm, rg in ev["leaks"][s]:
                if t_beg <= t <= t_end:
                    lk[f"{typ} {'sent' if sent else 'nat'}"] += rbe
            sb = sorted((v[0], v[1], v[2]) for v in sim_board(ev, s, t_beg).values())
            rb = rec_board(rec, s, t_beg, off)
            print(f"    r{pr}: sim leaks (lives) {dict(lk.most_common(6))}; board at its start "
                  + ("same as the record's" if sb == rb else "DIFF: missing in sim "
                     + _fmt(sorted((Counter(rb) - Counter(sb)).elements())) + "; extra in sim "
                     + _fmt(sorted((Counter(sb) - Counter(rb)).elements())))
                  + f"; towers {names_of(rec, s)}")
    print("classes: " + "; ".join(f"{k}: {v}" for k, v in tally.most_common()))
    return 0


def names_of(rec: dict[str, Any], s: int) -> list[str]:
    return list(next(pl for pl in rec["players"] if pl.get("slot") == s).get("towers") or ())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("list")
    p.add_argument("--validity", default=None)
    p.add_argument("--bands", default="11-15,16-20")
    p.set_defaults(fn=cmd_list)
    p = sub.add_parser("rush")
    p.add_argument("match_id")
    p.add_argument("slot", type=int, choices=(0, 1))
    p.add_argument("--window", type=int, default=3600)
    p.add_argument("--impose", action="store_true")
    p.add_argument("--sync-cash", default="")
    p.add_argument("--send-lag", type=int, default=None)
    p.add_argument("--send-rtt", default=None)
    p.add_argument("--pad", type=int, default=None)
    p.add_argument("--no-sell", default="")
    p.add_argument("--at", type=int, default=None, help="the window ends at this engine tick (default: the record's end)")
    p.add_argument("--fix-knockout", action="store_true",
                   help="counterfactual: a Knock Out's raw game target id is replaced by the victim's standing tower "
                        "nearest the picked point")
    p.set_defaults(fn=cmd_rush)
    p = sub.add_parser("classify")
    p.add_argument("seats", nargs="+")
    p.add_argument("--band-hi", type=int, default=20)
    p.add_argument("--no-impose", action="store_true")
    p.set_defaults(fn=cmd_classify)
    a = ap.parse_args(argv)
    return int(a.fn(a))


if __name__ == "__main__":
    sys.exit(main())
