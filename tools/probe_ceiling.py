"""The simulator's ceiling, one record at a time: both seats of a recorded pro match replayed as recorded (the validity
run's ``base`` game, ``league.validity.run_match(rec, "base")``: the same configuration, players and loop), the record's
lives and cash against the simulator's at every recorded sample, and what was on the track where they part.

Run from any checkout (``<repo>`` = the checkout root), one process, one core::

    python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/probe_ceiling.py MATCH_ID [--seat 0|1] [--withdrawals on|off]
        [--rows around|all|none] [--around 12] [--window 900] [--dataset DIR]
        [--lottery] [--sync-cash 0,1] [--no-defer-cap] [--until TICK]

Printed:

* the game's end (reason, round, tick, lives) and each seat's replay counters (``ProReplayPlayer.stats``);
* the round starts: the record's tick of each round against the simulator's (sim - record);
* per seat (``--seat``: one): every recorded sample ``[tick, cash, income, lives]`` against the simulator entering that
  tick (``--rows all``; default the ``--around`` samples on each side of the first divergence), the first sample where
  lives differ by more than :data:`LIVES_DIV` (marked ``<LIVES``) and the first where the sim's cash is short of the
  record's by more than ``max(150, 10 %)`` for :data:`CASH_RUN` samples in a row (``<CASH``);
* at the lives divergence, over the ``--window`` ticks before it: the bloons that leaked on the seat's field (type, sent
  or natural, count, lives), the lives the record lost there, the opponent's sends in the simulator against the record's
  (by bloonset; the window plus 15 s before it), the seat's board in the simulator against the board rebuilt from the
  record's actions, every recorded input of the seat the replay dropped (never submitted), the engine refused, or that
  was applied late (more than :data:`LATE_TICKS` after its recorded tick), each with its tick and reason.

Counterfactuals (each changes one thing of the base game, nothing else):

* ``--lottery``: both loadouts hold the record's full tower list (the lobby's random-roll 4th tower included) under
  ``MatchConfig.lottery_tower``;
* ``--sync-cash S[,S]``: the seat's cash is set to the record's at every recorded sample (the state is edited and the
  C++ copy rebuilt, ``Rollout.invalidate``): "cash short" removed, everything else the simulator's own;
* ``--no-defer-cap``: a purchase that waits for cash is never dropped (``max_defer_ticks`` unbounded).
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

#: sim and record part at the first sample where lives differ by more than this
LIVES_DIV = 5
#: the cash divergence: this many samples in a row with the sim short
CASH_RUN = 3
#: an input accepted more than this many ticks after its recorded tick is "late"
LATE_TICKS = 30
_CLICKS = ("CollectAt", "HoverCollect")


def _desc(a: Any, types: dict[int, str] | None = None) -> str:
    n = type(a).__name__
    tid = getattr(a, "tower_id", None)
    tt = ""
    if tid is not None:
        tt = f"#{tid}" + (f"({types[int(tid)]})" if types and int(tid) in types else "")
    if n == "PlaceTower":
        return f"Place {a.tower} ({a.x:.0f},{a.y:.0f})"
    if n == "UpgradeTower":
        return f"Upgrade {tt} path {a.path}"
    if n == "SendBloons":
        return f"Send {a.bloonset}" + (" camo" if a.camo else "") + (" regrow" if a.regrow else "")
    if n == "ActivatePower":
        return f"Power {a.power}"
    if n == "SetTargeting":
        return f"Targeting {tt} {a.mode}"
    if n == "UseAbility":
        return f"Ability {tt} slot {getattr(a, 'slot', None)}"
    return f"{n} {tt}".strip()


def _kind(e: Any) -> str:
    k = e.kind
    return str(getattr(k, "value", k))


def run(mid: str, ds: str, *, withdrawals: bool = True, lottery: bool = False, sync_cash: tuple[int, ...] = (),
        no_defer_cap: bool = False, until: int | None = None, seed: int | None = None,
        auto_aim: bool = False) -> dict[str, Any]:
    """Play the base game of ``mid`` and return everything the report needs (module docstring)."""
    from bloonsim.fast import Rollout
    from bloonsim.league import game as G
    from bloonsim.league import validity as V
    from bloonsim.match.config import Loadout, MatchConfig, visibility_preset
    from bloonsim.match.match import new_state
    from bloonsim.match.runner import PlayerSlot, start_players
    from bloonsim.players.pro import ProReplayPlayer, load_records, record_slot
    from bloonsim.trace.diff import _rules_powers

    class Logged(ProReplayPlayer):
        """The replay player with its drops, late submissions and ordinal -> tower type kept."""

        def _init_state(self) -> None:
            super()._init_state()
            self.drops: list[tuple[int, int, str, Any]] = []
            self.late: list[tuple[int, int, Any]] = []
            self._now = -1
            self._seen_sent: set[int] = set()

        def reset(self, info: Any) -> None:
            super().reset(info)
            if auto_aim:  # the recorded pointer aims are not played: the engine's aim policy (hand_aim "auto")
                self._todo = [it for it in self._todo if type(it.action).__name__ != "SetAimPoint"]

        def _drop(self, it: Any, why: str) -> None:
            self.drops.append((self._now, int(it.tick), why, it.action))
            super()._drop(it, why)

        def act(self, obs: Any) -> Any:
            self._now = int(obs.tick)
            out = super().act(obs)
            for s in self._sent:
                it = s.item
                if it.idx not in self._seen_sent and it.first_submit == self._now:
                    self._seen_sent.add(it.idx)
                    if self._now - int(it.tick) > LATE_TICKS:
                        self.late.append((int(it.tick), self._now, it.action))
            return out

    rec = load_records(ds)[mid]
    off = int(rec.get("tick_offset") or 0)
    gd = V._gd_of(rec)
    seats = [record_slot(dict(rec), s) for s in (0, 1)]
    towers = [tuple(seats[s]["towers"]) for s in (0, 1)]
    full = [tuple(next(pl for pl in rec["players"] if pl.get("slot") == s).get("towers") or ()) for s in (0, 1)]
    if lottery:
        towers = full
    los = tuple(Loadout(towers[s], tuple(_rules_powers(list(seats[s]["powers"]), gd, s, []))) for s in (0, 1))
    end_tick = int((rec.get("ticks") or [0, 0])[1]) - off
    max_ticks = max(0, end_tick) + G.END_PAD_TICKS
    cfg = MatchConfig(map_name=str(seats[0]["map"]), loadouts=(los[0], los[1]),
                      seed=V.match_seed(mid) if seed is None else int(seed),
                      map_sides=(str(seats[0]["side"]), str(seats[1]["side"])), mode=str(seats[0]["mode"]),
                      ruleset=str(seats[0]["ruleset"]), visibility=visibility_preset("memory"),
                      max_ticks=max_ticks, core="cpp_full", lottery_tower=bool(lottery))
    players = []
    for s in (0, 1):
        kw: dict[str, Any] = {}
        if no_defer_cap:
            kw["max_defer_ticks"] = 1 << 40
        players.append(Logged(slot=s, gd=gd, dataset=str(ds), match_id=mid, side=str(seats[s]["side"]),
                              withdrawals=bool(withdrawals), **kw))
    slots = [PlayerSlot(p, decision_period_ticks=1, reaction_delay_ticks=0) for p in players]
    r = Rollout(new_state(cfg, gd), gd, copy=False, require_native=False)
    start_players(r, (slots[0], slots[1]))
    # the record's samples by engine tick
    at: dict[int, list[tuple[int, list[Any]]]] = {}
    for s in (0, 1):
        for row in (rec.get("series") or {}).get(str(s), []):
            t = int(row[0]) - off
            if t >= 0:
                at.setdefault(t, []).append((s, row))
    stops = sorted(at)
    si = 0
    rows: list[list[dict[str, Any]]] = [[], []]
    cap = int(cfg.max_ticks) + G.CHUNK_TICKS
    if until is not None:
        cap = min(cap, int(until))
    while not r.over and r.tick < cap:
        while si < len(stops) and stops[si] < r.tick:
            si += 1
        nxt = stops[si] if si < len(stops) else cap
        n = min(max(1, nxt - r.tick), G.CHUNK_TICKS, cap - r.tick) if nxt > r.tick else 0
        if n:
            G._drive(r, slots, n, -1, [])
            if r.over:
                break
        t = r.tick
        if t in at:
            edit = False
            for s, row in at[t]:
                rows[s].append({"t": t, "rec_cash": row[1], "rec_inc": row[2], "rec_lives": row[3],
                                "cash": float(r.cash(s)), "inc": float(r.income(s)), "lives": int(r.lives(s)),
                                "round": int(r.round)})
                if s in sync_cash and row[1] is not None:
                    ms = r.state
                    ms.players[s].cash = float(row[1])
                    edit = True
            if edit:
                r.invalidate()
            si += 1
            if t >= cap:
                break
            G._drive(r, slots, 1, -1, [])  # leave the sample tick
    ms = r.state
    res = ms.result
    out: dict[str, Any] = {"rec": rec, "off": off, "rows": rows, "players": players, "ms": ms, "gd": gd,
                           "towers": towers, "full": full, "native": bool(r.is_native),
                           "python_ticks": int(getattr(r, "python_ticks", 0)),
                           "lives": [int(ms.players[0].lives), int(ms.players[1].lives)],
                           "end": {"reason": "cap" if res is None else str(res.reason),
                                   "winner": None if res is None or res.winner is None else int(res.winner),
                                   "round": int(ms.round.current or 0) if res is None else int(res.round),
                                   "tick": int(ms.tick) if res is None else int(res.tick)}}
    # events
    ev: dict[str, Any] = {"round": {}, "leaks": [[], []], "lost": [[], []], "sends": [[], []], "board": [[], []],
                          "types": [{}, {}]}
    for e in ms.events.events:
        k = _kind(e)
        d = getattr(e, "data", None) or {}
        p = getattr(e, "player", None)
        t = int(e.tick)
        if k == "round_started":
            if p is None and d.get("round") is not None:
                ev["round"].setdefault(int(d["round"]), t)
            continue
        if p not in (0, 1):
            continue
        p = int(p)
        if k == "bloon_leaked":
            ev["leaks"][p].append((t, str(d.get("type")), int(d.get("rbe") or 0), bool(d.get("sent"))))
        elif k == "lives_lost":
            ev["lost"][p].append((t, int(d.get("amount") or 0)))
        elif k == "send_purchased":
            ev["sends"][p].append((t, str(d.get("bloonset")), float(d.get("cost") or 0.0)))
        elif k == "tower_placed":
            ev["board"][p].append((t, "place", int(d["tower_id"]), str(d.get("type"))))
            ev["types"][p][int(d["tower_id"])] = str(d.get("type"))
        elif k == "tower_upgraded":
            ev["board"][p].append((t, "upgrade", int(d["tower_id"]), int(d.get("path") or 0)))
        elif k == "tower_sold":
            ev["board"][p].append((t, "sell", int(d["tower_id"]), None))
        elif k in ("collectable_spawned", "collected", "collectable_expired"):
            ev.setdefault("pick", [[], []])[p].append((t, k, d.get("tower"), d.get("value", d.get("amount"))))
    out["ev"] = ev
    refused: list[list[tuple[int, str, str]]] = [[], []]
    for x in ms.action_results:
        if x.accepted or type(x.action).__name__ in _CLICKS:
            continue
        p = int(x.player)
        refused[p].append((int(x.tick), x.reason.value if x.reason is not None else "?",
                           _desc(x.action, ev["types"][p])))
    out["refused"] = refused
    try:
        out["digest"] = r.digest()
    except Exception:  # noqa: BLE001 - a probe: the digest is information only
        out["digest"] = None
    return out


# ------------------------------------------------------------------------------------------------------------------
def sim_board(ev: dict[str, Any], p: int, tick: int) -> list[tuple[str, int, int]]:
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
    return sorted((v[0], v[1], v[2]) for v in b.values())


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


def _fmt_board(b: list[tuple[str, int, int]]) -> str:
    c = Counter(f"{t} {a}/{x}" for t, a, x in b)
    return ", ".join(f"{k}" + (f" x{n}" if n > 1 else "") for k, n in sorted(c.items())) or "(empty)"


def divergence(rows: list[dict[str, Any]]) -> tuple[int | None, int | None]:
    """(index of the first lives divergence, index of the first cash-short run) in a seat's rows."""
    li = next((i for i, x in enumerate(rows) if x["rec_lives"] is not None
               and abs(int(x["lives"]) - int(x["rec_lives"])) > LIVES_DIV), None)
    ci = None
    run_ = 0
    for i, x in enumerate(rows):
        rc = x["rec_cash"]
        short = rc is not None and x["cash"] < float(rc) - max(150.0, 0.10 * abs(float(rc)))
        run_ = run_ + 1 if short else 0
        if run_ >= CASH_RUN:
            ci = i - CASH_RUN + 1
            break
    return li, ci


def report(o: dict[str, Any], seat_only: int | None, rows_mode: str, around: int, window: int) -> None:
    rec, off, ev = o["rec"], o["off"], o["ev"]
    mid = rec["match_id"]
    res = rec.get("result") or {}
    print(f"=== {mid} map {rec.get('map')} mode {rec.get('mode')} ruleset {rec.get('ruleset')} tick_offset {off}; "
          f"record result {res}; lottery_tower {rec.get('lottery_tower')}")
    for s in (0, 1):
        pl = next(pl for pl in rec["players"] if pl.get("slot") == s)
        print(f"  seat {s} {pl.get('name')}: record towers {list(o['full'][s])} lottery {pl.get('lottery')}; "
              f"loadout played {list(o['towers'][s])}")
    e = o["end"]
    print(f"sim end: {e['reason']} winner {e['winner']} round {e['round']} tick {e['tick']} lives {o['lives']} "
          f"native {o['native']} python_ticks {o['python_ticks']} digest {str(o['digest'])[:16]}")
    for s in (0, 1):
        print(f"  seat {s} replay: {o['players'][s].stats()}")
    # round starts
    rst = {int(r["round"]): int(r["start"][0]) - off for r in rec.get("rounds") or []
           if (r.get("start") or [None])[0] is not None}
    line = []
    for rn in sorted(set(rst) | set(ev["round"])):
        a, b = rst.get(rn), ev["round"].get(rn)
        line.append(f"r{rn}: {a}/{b}" + (f" ({b - a:+d})" if a is not None and b is not None else ""))
    print("round starts record/sim (sim - record): " + "; ".join(line))
    for s in (0, 1):
        if seat_only is not None and s != seat_only:
            continue
        rows = o["rows"][s]
        li, ci = divergence(rows)
        print(f"\n--- seat {s}: {len(rows)} samples; first lives divergence "
              f"{'none' if li is None else 'tick ' + str(rows[li]['t']) + ' (sim round ' + str(rows[li]['round']) + ')'}"
              f"; first cash-short run "
              f"{'none' if ci is None else 'tick ' + str(rows[ci]['t']) + ' (sim round ' + str(rows[ci]['round']) + ')'}")
        if rows_mode != "none":
            keep = set(range(len(rows)))
            if rows_mode == "around":
                keep = set()
                for i in (li, ci):
                    if i is not None:
                        keep |= set(range(max(0, i - around), min(len(rows), i + around + 1)))
                if li is None and ci is None:
                    keep = set(range(max(0, len(rows) - around), len(rows)))
            print("    tick   rnd  rec_lives sim_lives    dl   rec_cash   sim_cash       dc  rec_inc  sim_inc")
            prev = -1
            for i, x in enumerate(rows):
                if i not in keep:
                    continue
                if prev >= 0 and i != prev + 1:
                    print("    ...")
                prev = i
                rl, rc = x["rec_lives"], x["rec_cash"]
                dl = "" if rl is None else f"{int(x['lives']) - int(rl):+d}"
                dc = "" if rc is None else f"{x['cash'] - float(rc):+.0f}"
                mark = (" <LIVES" if i == li else "") + (" <CASH" if i == ci else "")
                print(f"    {x['t']:6d} {x['round']:4d} {str(rl):>9} {x['lives']:9d} {dl:>5} "
                      f"{(float(rc) if rc is not None else float('nan')):10.0f} {x['cash']:10.0f} {dc:>8} "
                      f"{(float(x['rec_inc']) if x['rec_inc'] is not None else float('nan')):8.0f} {x['inc']:8.0f}{mark}")
        pl = o["players"][s]
        types = ev["types"][s]
        for label, idx in (("LIVES", li), ("CASH", ci)):
            if idx is None:
                continue
            T = int(rows[idx]["t"])
            t0 = T - window
            print(f"\n    at the {label} divergence, tick {T} (window {t0}..{T}):")
            b0 = next((x for x in reversed(rows) if x["t"] <= t0), rows[0])
            print(f"      lives record {b0['rec_lives']} -> {rows[idx]['rec_lives']}, sim {b0['lives']} -> "
                  f"{rows[idx]['lives']}; cash record {b0['rec_cash']} -> {rows[idx]['rec_cash']}, sim "
                  f"{b0['cash']:.0f} -> {rows[idx]['cash']:.0f}")
            lk: Counter = Counter()
            lr: Counter = Counter()
            for t, typ, rbe, sent in ev["leaks"][s]:
                if t0 < t <= T:
                    lk[(typ, "sent" if sent else "natural")] += 1
                    lr[(typ, "sent" if sent else "natural")] += rbe
            print("      sim leaks: " + (", ".join(f"{k[0]} {k[1]} x{n} ({lr[k]} lives)" for k, n in lk.most_common())
                                         or "none"))
            first = next(((t, typ, sent) for t, typ, _r, sent in ev["leaks"][s] if t0 < t <= T), None)
            if first:
                print(f"      first leak in the window: tick {first[0]} {first[1]} {'sent' if first[2] else 'natural'}")
            w0 = t0 - 900
            ss = Counter(b for t, b, _c in ev["sends"][1 - s] if w0 < t <= T)
            rs = Counter(str(a.get("bloonset")) for a in rec.get("actions") or ()
                         if a["type"] == "SendBloons" and int(a["p"]) == 1 - s and w0 < int(a["tick"]) - off <= T)
            print(f"      opponent's sends {w0}..{T}: sim {dict(sorted(ss.items()))}; record {dict(sorted(rs.items()))}"
                  + ("" if ss == rs else "  <DIFFERENT"))
            sb, rb = sim_board(ev, s, T), rec_board(rec, s, T, off)
            print(f"      board sim:    {_fmt_board(sb)}")
            print(f"      board record: {_fmt_board(rb)}" + ("" if sb == rb else "  <DIFFERENT"))
            if sb != rb:
                cs, cr = Counter(sb), Counter(rb)
                print(f"        missing in sim: {_fmt_board(sorted((cr - cs).elements()))}; extra in sim: "
                      f"{_fmt_board(sorted((cs - cr).elements()))}")
            dr = [x for x in pl.drops if x[0] <= T]
            rf = [x for x in o["refused"][s] if x[0] <= T]
            lt = [x for x in pl.late if x[1] <= T]
            print(f"      inputs up to {T}: dropped {len(dr)} {dict(Counter(x[2] for x in dr))}, refused {len(rf)} "
                  f"{dict(Counter(x[1] for x in rf))}, late {len(lt)}")
            for now, tk, why, a in dr[:14]:
                print(f"        dropped at {now} (recorded {tk}) [{why}]: {_desc(a)}")
            for tk, why, d in rf[:14]:
                print(f"        refused at {tk} [{why}]: {d}")
            for tk, now, a in lt[:14]:
                print(f"        late: recorded {tk}, submitted {now} (+{now - tk}): {_desc(a, types)}")
        # the seat's pops by tower at the end
        st = getattr(o["ms"].sides[s], "stats", None) or {}
        pops = st.get("pops_by_tower")
        if isinstance(pops, dict) and pops:
            top = sorted(((int(v), types.get(int(k), "?"), int(k)) for k, v in pops.items()), reverse=True)[:8]
            print("    sim pops by tower (end): " + ", ".join(f"{n} {t}#{i}" for n, t, i in top))
        tot = sum(a for _t, a in ev["lost"][s])
        print(f"    sim lives lost in all {tot}")
        pk = (ev.get("pick") or [[], []])[s]
        by: Counter = Counter()
        val: Counter = Counter()
        for _t, k, tw, v in pk:
            key = (k, types.get(int(tw), "?") if tw is not None else "-")
            by[key] += 1
            val[key] += float(v or 0.0)
        print("    sim pickups (event, source tower: count, $): "
              + ("; ".join(f"{k[0]} {k[1]}: {n}, {val[k]:.0f}" for k, n in sorted(by.items())) or "none")
              + "; first: " + str(pk[:4]))
        # per round: the record's lives lost in its round against the sim's in its own round, the sim's leaks, the
        # boards at each game's round end, the cash difference at the sample nearest the sim's round end
        tl = sorted((int(t) - off, int(n)) for t, n in (rec.get("lives") or {}).get(str(s)) or [])

        def lives_at(t: int) -> int | None:
            v = None
            for tt, n in tl:
                if tt <= t:
                    v = n
                else:
                    break
            return v

        print("    per round: rnd | record lost | sim lost | sim leaks (type sent/natural lives) | boards at round end | "
              "cash sim - record")
        last_t = int(o["end"]["tick"])
        for rn in sorted(ev["round"]):
            a0, a1 = ev["round"][rn], ev["round"].get(rn + 1, last_t + 1)
            sl = sum(a for t, a in ev["lost"][s] if a0 <= t < a1)
            lk2: Counter = Counter()
            for t, typ, rbe, sent in ev["leaks"][s]:
                if a0 <= t < a1:
                    lk2[f"{typ} {'sent' if sent else 'nat'}"] += rbe
            rl = None
            if rn in rst:
                b0v = lives_at(rst[rn])
                b1v = lives_at(rst[rn + 1]) if rn + 1 in rst else (tl[-1][1] if tl else None)
                rl = None if b0v is None or b1v is None else b0v - b1v
            same = "?"
            if rn + 1 in rst:
                sb2, rb2 = sim_board(ev, s, a1 - 1), rec_board(rec, s, rst[rn + 1] - 1, off)
                same = "same" if sb2 == rb2 else ("DIFF: missing " + _fmt_board(sorted((Counter(rb2) - Counter(sb2)).elements()))
                                                  + "; extra " + _fmt_board(sorted((Counter(sb2) - Counter(rb2)).elements())))
            near = min(rows, key=lambda x: abs(x["t"] - (a1 - 1))) if rows else None
            dc = "" if near is None or near["rec_cash"] is None else f"{near['cash'] - float(near['rec_cash']):+.0f}"
            print(f"      r{rn:<3d} | {str(rl):>4} | {sl:4d} | "
                  f"{', '.join(f'{k} {v}' for k, v in lk2.most_common(4)) or '-'} | {same} | {dc}")


def resync(mid: str, ds: str, until_round: int, withdrawals: bool) -> None:
    """The control: the record replayed in spectator mode (``trace.propos.replay_record``, the Python engine: the
    record's round starts, tower reseeds, SetCash and SetLives imposed, purchases never refused), each field's own
    leaks per record round against the lives the record lost in it. What is left here is the engine (and what the
    record does not carry); what the base game adds on top is its own round clock, seeds and cash."""
    from bloonsim.players.pro import load_records
    from bloonsim.trace import dataset as DS
    from bloonsim.trace import propos as P

    rec = load_records(ds)[mid]
    off = int(rec.get("tick_offset") or 0)
    acts = DS.load_inputs(Path(ds), mid)[0]
    gd = P.game_data(rec)
    rst = {int(r["round"]): int(r["start"][0]) - off for r in rec.get("rounds") or []
           if (r.get("start") or [None])[0] is not None}
    last = int((rec.get("ticks") or [0, 0])[1]) - off
    until = rst.get(until_round + 1, last)
    recon = P.replay_record(rec, acts, gd, [], until=until, withdrawals=bool(withdrawals), dataset=ds)
    core = [x for x in recon.rejected if x["type"] in P.CORE_TYPES]
    print(f"\n=== resync control (spectator replay, Python engine) to tick {until}: resync {recon.resync}, ended "
          f"{recon.end_tick} {recon.result}, wall {recon.wall_s:.0f} s; rejected {len(recon.rejected)} "
          f"{dict(Counter(x['type'] + ':' + x['reason'] for x in recon.rejected))}; core rejected {core[:4]}")
    for s in (0, 1):
        tl = sorted((int(t) - off, int(n)) for t, n in (rec.get("lives") or {}).get(str(s)) or [])

        def lives_at(t: int) -> int | None:
            v = None
            for tt, n in tl:
                if tt <= t:
                    v = n
                else:
                    break
            return v

        cells = []
        for rn in sorted(rst):
            a0 = rst[rn]
            a1 = rst.get(rn + 1, last)
            if a0 >= len(recon.leaked):
                break
            a1 = min(a1, len(recon.leaked) - 1)
            sl = int(recon.leaked[a1][s]) - int(recon.leaked[a0][s])
            b0, b1 = lives_at(a0), lives_at(a1)
            rl = None if b0 is None or b1 is None else b0 - b1
            cells.append(f"r{rn} {rl}/{sl}")
        print(f"  seat {s} per round, record lost / the sim field's leaks: " + "; ".join(cells))


#: towers whose pops depend on recorded pointer / flight inputs replayed open loop
AIMED = ("DartlingGun", "MortarTower", "HeliPilot", "MonkeyAce")


def scan(path: str, ds: str, n: int, min_delta: int, withdrawals: bool, max_tick: int) -> None:
    """Over a base run's file (``tools/validity_base.py --out``): the ``n`` seats dying earliest against the record
    (sim death round - record round <= ``-min_delta``), each with the base game's refusals and drops, the loadout
    (lottery, aimed towers), the record's lives at the start of the sim's death round, and the control
    (:func:`resync`'s replay to the round after the sim's death): the record's lives lost up to there against the
    control field's leaks, and the round the control's leaks alone would have killed him."""
    import json

    from bloonsim.players.pro import load_records
    from bloonsim.trace import dataset as DS
    from bloonsim.trace import propos as P

    data = json.loads(Path(path).read_text(encoding="utf-8"))
    detail = {str(g["match_id"]): g for g in data.get("detail") or []}
    recs = load_records(ds)
    rows = [d for d in data.get("deaths") or [] if int(d["delta"]) <= -int(min_delta)]
    rows.sort(key=lambda d: (int(d["delta"]), d["match_id"], d["slot"]))
    print(f"scan {path}: {len(data.get('deaths') or [])} sim deaths, {len(rows)} at least {min_delta} rounds before "
          f"the record; reading the first {min(n, len(rows))}")
    print("seat | sim died / record | record lives at that round start | base refused / dropped | towers "
          "(lottery, aimed) | control to that round: record lost / control leaks | control dead round | class")
    tally: Counter = Counter()
    for d in rows[: int(n)]:
        mid, s = str(d["match_id"]), int(d["slot"])
        rec = recs[mid]
        off = int(rec.get("tick_offset") or 0)
        g = detail.get(mid) or {}
        pro = (g.get("pro") or [None, None])[s] or {}
        pl = next(pl for pl in rec["players"] if pl.get("slot") == s)
        towers = list(pl.get("towers") or ())
        lot = pl.get("lottery")
        rst = {int(r["round"]): int(r["start"][0]) - off for r in rec.get("rounds") or []
               if (r.get("start") or [None])[0] is not None}
        tl = sorted((int(t) - off, int(x)) for t, x in (rec.get("lives") or {}).get(str(s)) or [])

        def lives_at(t: int) -> int | None:
            v = None
            for tt, x in tl:
                if tt <= t:
                    v = x
                else:
                    break
            return v

        dr = int(d["sim_died"])
        last = int((rec.get("ticks") or [0, 0])[1]) - off
        until = min(rst.get(dr + 2, last), int(max_tick))
        start_lives = tl[0][1] if tl else 150
        lv = lives_at(rst.get(dr, 0))
        ctl = "-"
        dead = None
        rl = sl = None
        try:
            acts = DS.load_inputs(Path(ds), mid)[0]
            recon = P.replay_record(rec, acts, P.game_data(rec), [], until=until, withdrawals=bool(withdrawals),
                                    dataset=ds)
            hi = min(rst.get(dr + 1, until), len(recon.leaked) - 1)
            sl = int(recon.leaked[hi][s])
            b1 = lives_at(hi)
            rl = None if b1 is None else start_lives - b1
            for rn in sorted(rst):
                a1 = min(rst.get(rn + 1, last), len(recon.leaked) - 1)
                if int(recon.leaked[a1][s]) >= start_lives:
                    dead = rn
                    break
                if rst.get(rn + 1, last) >= len(recon.leaked):
                    break
            core = sum(1 for x in recon.rejected if x["type"] in P.CORE_TYPES and x["player"] == s)
            ctl = f"{rl}/{sl}" + (f" core rejected {core}" if core else "")
        except Exception as e:  # noqa: BLE001 - a scan line never stops the scan
            ctl = f"control failed: {type(e).__name__}: {str(e)[:80]}"
        rb = pro.get("refused_by") or {}
        db = pro.get("dropped_by") or {}
        aimed = [t for t in towers if t in AIMED]
        if rb.get("not_in_loadout"):
            cls = "refused: lottery tower"
        elif dead is not None and dead <= dr + 2:
            cls = "engine: dies in the control too" + (" (aimed tower)" if aimed else "")
        elif db.get("cash") or rb.get("insufficient_cash"):
            cls = "cash short: purchases dropped"
        elif sl is not None and rl is not None and sl > rl + 20:
            cls = "engine: control leaks more" + (" (aimed tower)" if aimed else "")
        elif lv is not None and lv <= 40:
            cls = "marginal in the record (<= 40 lives)"
        else:
            cls = "base game only (clock / seeds / refusals)"
        tally[cls] += 1
        print(f"{mid} p{s} | r{dr} / {'died' if d['rec_died'] else 'lived to'} r{d['rec_round']} | {lv} | "
              f"{rb} / {db} | {towers} lottery {lot} aimed {aimed} | {ctl} | {dead} | {cls}")
    print("classes: " + "; ".join(f"{k}: {v}" for k, v in tally.most_common()))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("match_id", help="a record id; with --scan: the base run's JSON file")
    ap.add_argument("--scan", action="store_true", help="read a base run's file instead of playing one record")
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--min-delta", type=int, default=3)
    ap.add_argument("--max-tick", type=int, default=30000)
    ap.add_argument("--auto-aim", action="store_true",
                    help="counterfactual: the recorded SetAimPoint inputs are not played (the engine's aim policy aims "
                         "Dartling Guns and Mortars)")
    ap.add_argument("--seed", type=int, default=None, help="the base game with another configuration seed")
    ap.add_argument("--seat", type=int, default=None, choices=(0, 1))
    ap.add_argument("--dataset", default=None)
    ap.add_argument("--withdrawals", choices=("on", "off"), default="on")
    ap.add_argument("--rows", choices=("around", "all", "none"), default="around")
    ap.add_argument("--around", type=int, default=12)
    ap.add_argument("--window", type=int, default=900)
    ap.add_argument("--lottery", action="store_true")
    ap.add_argument("--sync-cash", default="")
    ap.add_argument("--no-defer-cap", action="store_true")
    ap.add_argument("--until", type=int, default=None)
    ap.add_argument("--actions", default="", metavar="T0,T1",
                    help="only print the record's actions (``--seat``: one seat's) between two engine ticks")
    ap.add_argument("--resync", type=int, default=None, metavar="ROUND",
                    help="only the control: the spectator replay (record round starts, seeds, cash, lives imposed) to "
                         "the end of this record round, each field's leaks per round against the record")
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
    if a.scan:
        scan(a.match_id, ds, a.n, a.min_delta, a.withdrawals == "on", a.max_tick)
        return 0
    if a.actions:
        from bloonsim.players.pro import load_records

        rec = load_records(ds)[a.match_id]
        off = int(rec.get("tick_offset") or 0)
        t0, t1 = (int(x) for x in a.actions.split(","))
        skip = ("cash_before", "income_before", "dt", "type", "p", "tick", "r", "x", "y", "eco", "count", "bloon",
                "category", "upgrade")
        for x in rec.get("actions") or ():
            t = int(x["tick"]) - off
            if t0 <= t <= t1 and (a.seat is None or int(x["p"]) == a.seat):
                rest = {k: v for k, v in x.items() if k not in skip and v not in (None, False)}
                print(f"  {t:6d} r{x.get('r')} p{x['p']} {x['type']} {rest} cash_before {x.get('cash_before')}")
        return 0
    if a.resync is not None:
        resync(a.match_id, ds, int(a.resync), a.withdrawals == "on")
        return 0
    sync = tuple(int(x) for x in a.sync_cash.split(",") if x.strip() != "")
    cf = [x for x in (("lottery" if a.lottery else ""), (f"sync-cash {sync}" if sync else ""),
                      ("no-defer-cap" if a.no_defer_cap else ""), ("auto-aim" if a.auto_aim else ""),
                      (f"seed {a.seed}" if a.seed is not None else "")) if x]
    print(f"probe_ceiling {a.match_id}: withdrawals {a.withdrawals}; counterfactual: {', '.join(cf) or 'none (base)'}")
    o = run(a.match_id, ds, withdrawals=a.withdrawals == "on", lottery=a.lottery, sync_cash=sync,
            no_defer_cap=a.no_defer_cap, until=a.until, seed=a.seed, auto_aim=a.auto_aim)
    report(o, a.seat, a.rows, a.around, a.window)
    return 0


if __name__ == "__main__":
    sys.exit(main())
