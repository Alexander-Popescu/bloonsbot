"""First-divergence audit: both seats of a record replayed as recorded, the simulator's state against the record's own
series at every tick, per quantity (round starts, lives, cash, income of each seat).

    python3 -I "<repo>/tools/venv_run.py" "<worktree>" tools/probe_diverge.py list --out DIR
    python3 -I "<repo>/tools/venv_run.py" "<worktree>" tools/probe_diverge.py run --out DIR --shard I/N [--mode impose|free]
        [--ids A,B] [--budget-s S]
    python3 -I "<repo>/tools/venv_run.py" "<worktree>" tools/probe_diverge.py report --out DIR [--mode impose] [--ctx ID]

``list``: the records of ``paths.PRO_RECORDS_DATASET`` whose room name is exactly "ZOMG", Play With Fire left out, each
with its group (``pool`` / ``fidelity`` (below the pool's threshold) / ``aimed`` (Dartling / Mortar in a loadout) /
``other:<the pool's skip reason>``), in the order pool, fidelity, the rest -> ``DIR/groups.json``.

``run``: one game per record of the shard, driven one tick at a time, -> ``DIR/<mode>/<id>.json``.

* ``impose`` (default): the recorded inputs at their recorded ticks (sends and cross-field powers at ``tick_recv`` +
  ``paths.PRO_SEND_RTT_TICKS``, inferred withdrawals on, no re-timing) and the record's round starts imposed (the
  host's ``HostStartingARound`` is a message of the replay: an input; ``tools/probe_cash.py``'s edit). The round clock
  cannot walk, so lives / cash / income are compared at the record's own ticks. The simulator's OWN start of every
  round is still read: the earliest ``round_scheduled`` event for it (tick + delay), emitted whether or not the timer
  list kept the timer.
* ``free``: the league's base game (``validity.run_match(rec, "base")``'s configuration: ``PRO_PHASE_RETIME``, the
  simulator's own round clock); samples are compared at the same phase of the same round.

A record sample (cash, income: the sender's GT net tick, about every 2 s; lives: event 9 at each change) is compared
with the simulator's ticks within ``WINDOW`` of it and the nearest value counts (the two clients' clocks differ by up
to 18 ticks).

``report``: first departures per record and quantity, the classes, the counts by round block.
"""

from __future__ import annotations

import argparse
import functools
import json
import math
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
WINDOW = 20
#: [seeds] base games take the record's tower seeds (event 15) and round seeds (``--seeds off``: the simulator's own)
SEEDS = True
#: [jitter] ``run --shift K``: every recorded input of both seats played K ticks later (output ``<mode>_sh<K>``,
#: read by ``report`` like a seed run: the spread of the shifted runs is the stamp-jitter tolerance (A))
SHIFT = 0
#: [classbias] pops per tower class are sampled every CB_EVERY ticks through round CB_ROUNDS
CB_EVERY = 30
CB_ROUNDS = 8
#: [classbias] a seat-round counts for a class when the class did at least this share of the simulator's pops
CB_MAJORITY = 0.8
KEEP =("round_started", "round_completed", "round_scheduled", "cash_changed", "tower_placed", "tower_upgraded",
        "tower_sold", "send_purchased", "send_queued", "collected", "collectable_expired", "bank_deposited",
        "bank_interest", "bank_withdrawn", "power_activated", "power_expired", "ability_used", "bloon_leaked",
        "lives_gained", "action_rejected", "unknown_fallback", "unimplemented", "income_changed", "match_ended")
DATA_KEYS = ("id", "type", "tower", "path", "tier", "bloonset", "cost", "amount", "value", "tower_id", "power", "refund",
             "income", "round", "reason", "delay", "rbe", "sent", "natural", "what", "name", "key", "before", "after",
             "slot", "kept")


def _kind(e: Any) -> str:
    k = e.kind
    return str(getattr(k, "value", k))


def _small(v: Any) -> Any:
    if isinstance(v, float):
        return round(v, 2)
    if isinstance(v, (int, str, bool)) or v is None:
        return v
    if isinstance(v, list) and v and all(isinstance(x, dict) for x in v):
        # [collects-log] a log of entries (players.pro collect_contradictions) is kept readable, not stringified
        return [{str(a): _small(b) for a, b in x.items()} for x in v[:64]]
    return str(v)[:60]


def groups() -> list[dict[str, Any]]:
    from bloonsim.league import paths
    from bloonsim.league import pool as P
    from bloonsim.players.pro import load_records
    from bloonsim.trace import dataset_tables as DTB

    ds = P._dataset(None)
    entries, _skipped, _facts = P.screen_records(ds)
    ent = {e["rec"]["match_id"]: e for e in entries}
    recs = load_records(str(paths.records_dir()))
    try:
        dups = DTB.duplicates(list(recs.values()))
    except Exception:  # noqa: BLE001
        dups = set()
    out = []
    for mid in sorted(recs):
        rec = recs[mid]
        if P.room_name(rec) != "ZOMG":
            continue
        if not DTB.sends_attributed(rec):
            continue
        if DTB.modified_client(rec):  # [modified-client] not a game the simulator must replay (DUEKSOE)
            continue
        e = ent.get(mid)
        res = rec.get("result") or {}
        towers = [P.record_towers(rec, s) for s in (0, 1)]
        aimed = P.excluded_towers(rec)
        if e is not None:
            g = "aimed" if aimed else ("fidelity" if e["below"] else "pool")
            fid = e["fidelity"]
        else:
            fid = None
            why = "duplicate" if mid in dups else (
                f"mode {rec.get('mode')}" if rec.get("mode") != P.MODE else (
                    f"ruleset {rec.get('ruleset')}" if rec.get("ruleset") not in P.RULESETS else (
                        "ended early" if not (res.get("ended") == "lives"
                                              or int(res.get("final_round") or 0) >= P.MIN_FINAL_ROUND)
                        else "no index entry or inputs")))
            g = "other:" + why + ("+aimed" if aimed else "")
        out.append({"id": mid, "group": g, "fidelity": fid, "towers": towers, "aimed": aimed,
                    "final_round": int(res.get("final_round") or 0), "ended": res.get("ended"),
                    "winner": res.get("winner"), "lottery": bool(rec.get("lottery_tower")),
                    "mode": rec.get("mode"), "ruleset": rec.get("ruleset"), "map": rec.get("map")})
    rank = {"pool": 0, "fidelity": 1}
    out.sort(key=lambda x: (rank.get(x["group"], 2), x["id"]))
    return out


def play(mid: str, mode: str, salt: int = 0) -> dict[str, Any]:
    from bloonsim.fast import Rollout
    from bloonsim.league import game as G
    from bloonsim.league import paths
    from bloonsim.league import validity as V
    from bloonsim.match.match import new_state
    from bloonsim.match.runner import PlayerSlot, start_players
    from bloonsim.players import pro as PRO

    t_wall = time.perf_counter()
    impose = mode == "impose"
    ds = str(paths.records_dir())
    rec = PRO.load_records(ds)[mid]
    off = int(rec.get("tick_offset") or 0)
    gd = V._gd_of(rec)
    cfg, seats = V.record_match_config(rec, gd, retime=not impose,
                                       seed=None if not salt else V.match_seed(mid) + 7919 * int(salt),
                                       seeds=SEEDS)
    rseeds = V.record_round_seeds(rec) if SEEDS else {}
    rdone: set[int] = set()
    drops: list[list[Any]] = []
    orig_drop = PRO.ProReplayPlayer._drop

    def _drop(self: Any, it: Any, why: str) -> None:
        a = it.action
        drops.append([int(getattr(self, "_now", -1)), int(it.tick), int(self.player), why, type(a).__name__,
                      str(getattr(a, "tower", "") or getattr(a, "bloonset", "") or getattr(a, "power", "") or ""),
                      _small(getattr(a, "tower_id", None)), _small(getattr(a, "path", None))])
        orig_drop(self, it, why)

    PRO.ProReplayPlayer._drop = _drop  # type: ignore[method-assign]
    orig_act = PRO.ProReplayPlayer.act

    def _act(self: Any, obs: Any) -> Any:
        self._now = int(obs.tick)
        return orig_act(self, obs)

    PRO.ProReplayPlayer.act = _act  # type: ignore[method-assign]
    orig_load = PRO.ProReplayPlayer._load

    def _load(self: Any) -> Any:
        src = orig_load(self)
        if SHIFT and not getattr(self, "_jitter_done", False):
            # [jitter] every recorded input of the seat (and its tick_recv), its inferred withdrawals and its recorded
            # pickups moved by SHIFT ticks: the spread this alone causes is the stamp-jitter floor
            import dataclasses as _dc

            def mv(ta: Any) -> Any:
                return _dc.replace(ta, tick=max(0, int(ta.tick) + SHIFT),
                                   tick_recv=None if ta.tick_recv is None else max(0, int(ta.tick_recv) + SHIFT))
            self._source[:] = [mv(ta) for ta in self._source]
            self._wd = [(mv(ta), x) for ta, x in self._wd or ()]
            self._rec_collects = [[max(0, int(e[0]) + SHIFT), e[1]] for e in self._rec_collects or ()]
            self._jitter_done = True
            src = self._source
        return src

    PRO.ProReplayPlayer._load = _load  # type: ignore[method-assign]
    try:
        players = [PRO.ProReplayPlayer(slot=s, gd=gd, dataset=ds, match_id=mid, side=str(seats[s]["side"]),
                                       withdrawals=bool(paths.PRO_WITHDRAWALS),
                                       send_lag=int(paths.PRO_SEND_LAG_TICKS), send_rtt=G._rtt(paths),
                                       retime=not impose and bool(paths.PRO_PHASE_RETIME)) for s in (0, 1)]
        slots = [PlayerSlot(p, decision_period_ticks=1, reaction_delay_ticks=0) for p in players]
        r = Rollout(new_state(cfg, gd), gd, copy=False, require_native=False)
        for i, s in enumerate(slots):
            s.player.bind_match(r, i)
        start_players(r, (slots[0], slots[1]))
        rst = PRO.record_round_starts(rec)
        cap = int(cfg.max_ticks) + G.CHUNK_TICKS
        death = V.record_death(rec) if (not impose and bool(paths.PRO_PHASE_RETIME)) else None
        lim: int | None = None
        set_for: dict[int, int] = {}
        n_edit = 0

        def impose_now() -> None:  # [impose] validity.impose_round_start (the league's base game does the same)
            nonlocal n_edit
            if V.impose_round_start(r, rst, set_for):
                n_edit += 1

        cash: list[list[float]] = [[], []]
        inc: list[list[float]] = [[], []]
        lives: list[list[int]] = [[], []]
        rnd: list[int] = []
        # [classbias] the simulator's pops per round and per popping tower class (root tower "Type p1/p2": its
        # aircraft and sub-towers counted under it), sampled every CB_EVERY ticks through round CB_ROUNDS
        cb_pops: list[dict[int, dict[str, int]]] = [{}, {}]
        cb_root: list[dict[int, int]] = [{}, {}]  # tower id -> root tower id
        cb_key: list[dict[int, str]] = [{}, {}]  # root tower id -> class key (its tiers at the latest sample)
        cb_prev: list[dict[int, int]] = [{}, {}]
        cb_round = [0]

        def cb_sample() -> None:
            ms_ = r.state
            rn = cb_round[0]
            for s_ in (0, 1):
                side_ = ms_.sides[s_]
                tws = getattr(side_, "towers", None) or {}
                for t_ in tws.values():
                    if getattr(t_, "kind", "tower") != "tower":
                        continue
                    rid = int(t_.id)
                    cb_key[s_][rid] = f"{t_.type_name} {int(t_.p1)}/{int(t_.p2)}"
                    cb_root[s_][rid] = rid
                    stack = [int(c) for c in (getattr(t_, "children", None) or ())]
                    while stack:
                        i_ = stack.pop()
                        if cb_root[s_].get(i_) == rid:
                            continue
                        cb_root[s_][i_] = rid
                        c_ = tws.get(i_)
                        if c_ is not None:
                            stack.extend(int(x) for x in (getattr(c_, "children", None) or ()))
                st_ = (getattr(side_, "stats", None) or {}).get("pops_by_tower") or {}
                for k_, v_ in st_.items():
                    i_ = int(k_)
                    dv = int(v_) - cb_prev[s_].get(i_, 0)
                    if dv <= 0 or rn < 1:
                        cb_prev[s_][i_] = int(v_)
                        continue
                    cb_prev[s_][i_] = int(v_)
                    root = cb_root[s_].get(i_)
                    key = cb_key[s_].get(root, "?") if root is not None else "?"
                    d_ = cb_pops[s_].setdefault(rn, {})
                    d_[key] = d_.get(key, 0) + dv

        while not r.over and r.tick < cap:
            if death is not None and lim is None:
                lim = V.retimed_limit(death, players, G.END_PAD_TICKS)
            if lim is not None and r.tick >= lim:
                break
            if impose and r.tick % 15 == 0:
                impose_now()
            V.apply_round_seed(r, rseeds, rdone)
            G._drive(r, slots, 1, -1, [])
            for s in (0, 1):  # index i = the state after tick i (r.tick == i + 1)
                cash[s].append(float(r.cash(s)))
                inc[s].append(float(r.income(s)))
                lives[s].append(int(r.lives(s)))
            rnd.append(int(r.round))
            if cb_round[0] <= CB_ROUNDS and (rnd[-1] != cb_round[0] or r.tick % CB_EVERY == 0):
                cb_sample()  # the pops since the last sample go to the round of the last sample
                cb_round[0] = rnd[-1]
        ms = r.state
        res = ms.result
        n_t = len(rnd)
        # events
        evs: list[list[Any]] = []
        sim_start: dict[int, int] = {}
        own_start: dict[int, int] = {}
        completed: dict[int, dict[int, int]] = {}
        unimpl: Counter = Counter()
        for e in ms.events.events:
            k = _kind(e)
            d = getattr(e, "data", None) or {}
            p = getattr(e, "player", None)
            if k == "round_started" and d.get("round") is not None:
                sim_start.setdefault(int(d["round"]), int(e.tick))
            elif k == "round_scheduled" and d.get("round") is not None and d.get("reason") != "recorded":
                due = int(e.tick) + int(math.ceil(float(d.get("delay") or 0.0) / DT - 1e-6))
                rr = int(d["round"])
                own_start[rr] = min(own_start.get(rr, 1 << 60), due)
            elif k == "round_completed" and d.get("round") is not None and p is not None:
                completed.setdefault(int(d["round"]), {}).setdefault(int(p), int(e.tick))
            if k in ("unimplemented", "unknown_fallback"):
                unimpl[k + ":" + str(d.get("what") or d.get("name") or d.get("key") or sorted(d.items())[:2])] += 1
                continue
            if k in KEEP:
                evs.append([int(e.tick), k, p, {a: _small(d[a]) for a in DATA_KEYS if d.get(a) is not None}])
        refused = []
        for x in ms.action_results:
            if not x.accepted:
                a = x.action
                refused.append([int(x.tick), int(x.player), type(a).__name__,
                                x.reason.value if x.reason is not None else "?",
                                str(getattr(a, "tower", "") or getattr(a, "bloonset", "") or getattr(a, "power", "")
                                    or ""), _small(getattr(a, "tower_id", None)), _small(getattr(a, "path", None)),
                                {k: _small(v) for k, v in (x.info or {}).items()}])

        # tick mapping record -> sim
        rs_sorted = sorted(rst.items(), key=lambda x: x[1])

        def sim_tick(t: int) -> int | None:
            if impose:
                return t
            j = -1
            for i, (_rn, st) in enumerate(rs_sorted):
                if st <= t:
                    j = i
            if j < 0:
                return t
            rn, st = rs_sorted[j]
            s0 = sim_start.get(rn)
            return None if s0 is None else s0 + (t - st)

        def best(arr: list[Any], t: int, v: float, bracket: bool = False) -> tuple[Any, Any] | None:
            """(value at the sample tick, signed nearest difference within WINDOW); None past the game's end.
            [lives-bracket] ``bracket``: 0 when the simulator's values within the window straddle ``v`` (lives only
            fall: the simulator's one drop of 3 over the record's 1 then 2 two ticks apart, DUAATBU 2297-2299)."""
            i = t - 1  # the state at the start of tick t = after tick t - 1
            if i >= n_t:
                return None
            i = max(0, i)
            lo, hi = max(0, i - WINDOW), min(n_t - 1, i + WINDOW)
            if bracket:
                win = arr[lo:hi + 1]
                if min(win) <= v <= max(win):
                    return arr[i], 0
            bd = None
            for j in range(lo, hi + 1):
                d = arr[j] - v
                if bd is None or abs(d) < abs(bd):
                    bd = d
                    if bd == 0:
                        break
            return arr[i], bd

        samples: list[list[list[Any]]] = [[], []]
        lev: list[list[list[Any]]] = [[], []]
        # [end-tick] (extractor v12) a surrender's / disconnect's record samples after the message that ended the match
        # are not compared: the game stopped there (DUEKWGM: the surrender at 171, a GT at 469 without the payout)
        t_end = V.record_end_tick(rec)
        for s in (0, 1):
            for row in (rec.get("series") or {}).get(str(s), []):
                t = int(row[0]) - off
                if t_end is not None and t > t_end:
                    continue
                st = sim_tick(t) if t >= 0 else None
                if st is None or row[1] is None:
                    continue
                c = best(cash[s], st, float(row[1]))
                if c is None:
                    break
                i_ = best(inc[s], st, float(row[2] or 0.0))
                lv = best(lives[s], st, int(row[3]), True) if row[3] is not None else (None, None)
                samples[s].append([t, st, rnd[min(n_t - 1, max(0, st - 1))], row[1], round(c[0], 2), round(c[1], 2),
                                   row[2], round(i_[0], 2), round(i_[1], 2), row[3], lv[0], lv[1]])
            for t0, v in (rec.get("lives") or {}).get(str(s), []):
                t = int(t0) - off
                if t_end is not None and t > t_end:
                    continue
                st = sim_tick(t) if t >= 0 else None
                if st is None or v is None:
                    continue
                lv = best(lives[s], st, int(v), True)
                if lv is None:
                    break
                lev[s].append([t, st, rnd[min(n_t - 1, max(0, st - 1))], int(v), lv[0], lv[1]])
        # [classbias] the simulator's lives lost per round between the (imposed) round starts
        cb_lost: dict[str, dict[str, int]] = {"0": {}, "1": {}}
        for s in (0, 1):
            for rr in range(1, CB_ROUNDS + 1):
                if rr in rst and rr + 1 in rst and lives[s]:
                    a0 = lives[s][min(max(0, int(rst[rr]) - 1), len(lives[s]) - 1)]
                    a1 = lives[s][min(max(0, int(rst[rr + 1]) - 1), len(lives[s]) - 1)]
                    if int(rst[rr + 1]) - 1 < len(lives[s]):
                        cb_lost[str(s)][str(rr)] = int(a0 - a1)
        out = {"id": mid, "mode": mode, "ok": True, "window": WINDOW,
               "classbias": {"pops": {str(s): {str(k): v for k, v in cb_pops[s].items()} for s in (0, 1)},
                             "sim_lost": cb_lost},
               "towers": [list(cfg.loadouts[s].towers) for s in (0, 1)],
               "record_result": rec.get("result"), "rec_start": {str(k): v for k, v in rst.items()},
               "sim_start": {str(k): v for k, v in sim_start.items()},
               "own_start": {str(k): v for k, v in own_start.items()},
               "completed": {str(k): {str(p): t for p, t in v.items()} for k, v in completed.items()},
               "host_schedule": rec.get("host_schedule"),
               "end": {"reason": ("limit" if lim is not None else "cap") if res is None else str(res.reason),
                       "winner": None if res is None or res.winner is None else int(res.winner),
                       "round": int(ms.round.current or 0) if res is None else int(res.round),
                       "tick": int(ms.tick) if res is None else int(res.tick)},
               "lives_end": [int(ms.players[0].lives), int(ms.players[1].lives)],
               "samples": samples, "lives_events": lev, "events": evs, "refused": refused, "drops": drops,
               "stats": [V._pro_summary(dict(p.stats())) for p in players],
               "stats_full": [{k: _small(v) if not isinstance(v, dict) else {str(a): _small(b) for a, b in v.items()}
                               for k, v in dict(p.stats()).items() if k != "react"} for p in players],
               "unimplemented": dict(unimpl), "imposed_edits": n_edit, "native": bool(r.is_native),
               "wall_s": round(time.perf_counter() - t_wall, 1)}
        return out
    finally:
        PRO.ProReplayPlayer._drop = orig_drop  # type: ignore[method-assign]
        PRO.ProReplayPlayer.act = orig_act  # type: ignore[method-assign]
        PRO.ProReplayPlayer._load = orig_load  # type: ignore[method-assign]


# ----------------------------------------------------------------------------------------------------------------------
# report
# ----------------------------------------------------------------------------------------------------------------------
BLOCKS = (("1-5", 1, 5), ("6-10", 6, 10), ("11-15", 11, 15), ("16-20", 16, 20), ("21+", 21, 999))
TOL = {"cash": 0.5, "income": 0.05, "lives": 0, "round": 2}
#: departures that are replay timing, not a (B) difference: a send paid at the receiver's tick; a round start whose
#: fields' clears agree with the record (the guest-completion message's transit varies, the replay's is constant);
#: a round start caused by a field clear (the [clear] departure is the (B) one)
NON_B_Q = ("sendpay", "roundnet", "roundclr")
_CLEARS: dict[str, dict[str, Any]] = {}


def _clears_of(mid: str) -> dict[str, Any]:
    """:func:`record_clears` of a record, cached; {} when its replay file is unreadable."""
    if mid not in _CLEARS:
        try:
            _CLEARS[mid] = record_clears(mid)
        except Exception:  # noqa: BLE001
            _CLEARS[mid] = {}
    return _CLEARS[mid]
RETRY = ("insufficient_cash", "send_locked", "queue_full")
#: [power-stamp] power refusals players.pro retries for a recorded cross-field power (``POWER_RETRY_TICKS``)
POWER_RETRY = ("power_not_ready", "power_locked")
POWER_RETRY_WINDOW = 2


def _ab(ds: list[float], tol: float) -> str | None:
    """None: no departure in the main run (ds[0]); "A": the seeds disagree and the record lies inside their range
    widened by its own width; "B": otherwise (every seed is off the same way, or the record is outside the range)."""
    if abs(ds[0]) <= tol:
        return None
    lo, hi = min(ds), max(ds)
    m = hi - lo
    if m > tol and lo - m <= 0 <= hi + m:
        return "A"
    return "B"


def _load(d: Path, mid: str) -> dict[str, Any] | None:
    f = d / f"{mid}.json"
    if not f.exists():
        return None
    o = json.loads(f.read_text(encoding="utf-8"))
    return o if o.get("ok") else None


def _b_events(o: dict[str, Any]) -> list[tuple[int, int, str]]:
    """(tick, player, class) of the inputs the simulator did not take: the player's final drops, the engine's
    refusals that are not a retried wait."""
    out = []
    for now, _tk, p, why, typ, what, _tid, _path in o["drops"]:
        out.append((int(now), int(p), f"input dropped ({why}): {typ} {what}".strip()))
    runs: dict[tuple[Any, ...], list[int]] = {}
    used = {(int(tk), int(p), str((d or {}).get("power"))) for tk, k, p, d in o["events"] if k == "power_activated"}
    for tk, p, typ, reason, what, tid, path, _info in o["refused"]:
        if (typ == "ActivatePower" and reason in POWER_RETRY
                and any((int(tk) + j, int(p), str(what)) in used for j in range(1, POWER_RETRY_WINDOW + 2))):
            continue  # [power-stamp] a recorded cross-field power retried and used on the next ticks (players.pro (c))
        if reason in RETRY:
            runs.setdefault((p, typ, reason, what, tid, path), []).append(int(tk))
            continue
        out.append((int(tk), int(p), f"engine refused ({reason}): {typ} {what}".strip()))
    for (p, typ, reason, what, _tid, _path), tks in runs.items():
        if reason != "queue_full":
            continue
        tks = sorted(tks)
        b = 0
        for i in range(1, len(tks) + 1):  # runs of retries on following ticks; one of >= 55 ticks is a final refusal
            if i == len(tks) or tks[i] - tks[i - 1] > 2:
                if tks[i - 1] - tks[b] >= 55:
                    out.append((tks[b], int(p), f"engine refused (queue_full, retried 60 ticks): {typ} {what}".strip()))
                b = i
    return sorted(out)


def _send_pairs(o: dict[str, Any], rec: dict[str, Any]) -> list[list[tuple[int, int, float]]]:
    """Per seat (record tick, simulator purchase tick, cost) of its sends, paired in order (the k-th recorded
    ``SendBloons`` with the k-th ``send_purchased``): the replay pays a send at the receiver's tick, not the click."""
    off = int(rec.get("tick_offset") or 0)
    out: list[list[tuple[int, int, float]]] = [[], []]
    for s in (0, 1):
        rt = [int(a_["tick"]) - off for a_ in rec.get("actions") or () if a_["type"] == "SendBloons"
              and int(a_["p"]) == s]
        st = [(tk, float(d.get("cost") or 0.0)) for tk, k, p, d in o["events"] if k == "send_purchased" and p == s]
        out[s] = [(a_, b[0], b[1]) for a_, b in zip(rt, st)]
    return out


def _pending(pairs: list[tuple[int, int, float]], t: int, slack: int = 0) -> tuple[float, int]:
    """(dollars the simulator has not paid yet at tick t that the record has, minus the reverse; sends within 60 ticks)."""
    adj = 0.0
    near = 0
    for rt, st, c in pairs:
        if rt > t + 80:
            break
        if abs(rt - t) <= 60 or abs(st - t) <= 60:
            near += 1
        adj += c * ((1 if rt <= t + slack else 0) - (1 if st <= t else 0))
    return adj, near


def analyse(mid: str, runs: list[dict[str, Any]], rec: dict[str, Any] | None = None) -> dict[str, Any]:
    o = runs[0]
    pairs = _send_pairs(o, rec) if rec is not None else [[], []]
    deps: list[dict[str, Any]] = []  # every departure: tick, round, q, seat, size, ab
    # [clear] each field's clear tick against the record's (record_clears: host field = slot 0, guest = slot 1)
    rc = _clears_of(mid)
    for r_s, comp in sorted(o["completed"].items(), key=lambda x: int(x[0])):
        r = int(r_s)
        for s, key in ((0, "host"), (1, "guest")):
            rt = (rc.get(key) or {}).get(r)
            if rt is None or str(s) not in comp:
                continue
            ds = [float(x["completed"][r_s][str(s)] - rt) for x in runs
                  if str(s) in (x["completed"].get(r_s) or {})]
            ab = _ab(ds, TOL["round"])
            if ab:
                deps.append({"t": int(rt), "r": r, "q": "clear", "s": s, "d": ds[0], "ab": ab, "ds": ds})
    # round starts: (B) only when neither field's clear is known; with known clears that agree, the start's
    # difference is the guest-completion message's transit (replay timing, "roundnet"); with a clear that departs,
    # the [clear] departure carries it ("roundclr")
    for r_s, rt in sorted(o["rec_start"].items(), key=lambda x: x[1]):
        if int(r_s) < 2 or r_s not in o["own_start"]:
            continue
        ds = [float(x["own_start"][r_s] - rt) for x in runs if r_s in x["own_start"]]
        ab = _ab(ds, TOL["round"])
        if ab:
            r = int(r_s) - 1
            comp = o["completed"].get(str(r)) or {}
            known = [comp[str(s)] - (rc.get(key) or {})[r] for s, key in ((0, "host"), (1, "guest"))
                     if str(s) in comp and r in (rc.get(key) or {})]
            q = "round" if not known else ("roundnet" if all(abs(x) <= TOL["round"] for x in known) else "roundclr")
            deps.append({"t": int(rt), "r": r, "q": q, "s": -1, "d": ds[0], "ab": ab, "ds": ds})
    for s in (0, 1):
        n = min(len(x["samples"][s]) for x in runs)
        for i in range(n):
            row = o["samples"][s][i]
            for q, j in (("cash", 5), ("income", 8), ("lives", 11)):
                if row[j] is None:
                    continue
                ds = [float(x["samples"][s][i][j]) for x in runs if x["samples"][s][i][j] is not None]
                ab = _ab(ds, TOL[q])
                if ab:
                    d = {"t": row[0], "r": row[2], "q": q, "s": s, "d": ds[0], "ab": ab, "ds": ds,
                         "rec": row[{"cash": 3, "income": 6, "lives": 9}[q]]}
                    if q in ("cash", "income"):
                        adj, near = _pending(pairs[s], int(row[0]))
                        raw = float(row[4]) - float(row[3])
                        if q == "cash" and adj and (abs(raw - adj) <= 0.5 or any(
                                abs(raw - _pending(pairs[s], int(row[0]), k)[0]) <= 0.5 for k in (-3, -2, -1, 1, 2, 3))):
                            d["q"] = "sendpay"
                        elif q == "income" and near:
                            d["q"] = "sendpay"
                    deps.append(d)
        n = min(len(x["lives_events"][s]) for x in runs)
        for i in range(n):
            row = o["lives_events"][s][i]
            ds = [float(x["lives_events"][s][i][5]) for x in runs]
            ab = _ab(ds, TOL["lives"])
            if ab:
                deps.append({"t": row[0], "r": row[2], "q": "lives", "s": s, "d": ds[0], "ab": ab, "ds": ds,
                             "rec": row[3]})
    bev = _b_events(o)
    rs = sorted(((int(k), v) for k, v in o["rec_start"].items()), key=lambda x: x[1])

    def round_at(t: int) -> int:
        r = 0
        for rn, st in rs:
            if st <= t:
                r = rn
        return r

    for t, p, cls in bev:
        deps.append({"t": t, "r": round_at(t), "q": "input", "s": p, "d": None, "ab": "B", "cls": cls})
    farm_at = [min([tk for tk, k, p, d in o["events"] if k == "tower_placed" and p == s
                    and str(d.get("type")) in ("BananaFarm", "MonkeyBank")] or [1 << 60]) for s in (0, 1)]
    for d in deps:
        q = d["q"]
        if q == "input":
            c = d["cls"]
            k = c.split(":")[0] + ": " + (c.split(": ")[1].split(" ")[0] if ": " in c else "")
            if "TowerCommand" in k or "SetTargeting" in k or "SetAimPoint" in k:
                pass
        elif q == "sendpay":
            k = "send paid at the receiver's tick (replay timing)"
        elif q == "round":
            k = "round start (field clears " + ("later" if d["d"] > 0 else "earlier") + " in the simulator)"
        elif q == "roundnet":
            k = "round start (guest-completion transit, replay timing)"
        elif q == "roundclr":
            k = "round start (from a field clear)"
        elif q == "clear":
            k = ("host" if d["s"] == 0 else "guest") + " field clears " + ("later" if d["d"] > 0 else "earlier") + \
                " in the simulator"
        elif q == "cash":
            k = "cash, farm standing" if farm_at[d["s"]] <= d["t"] else "cash, no farm"
        elif q == "income":
            k = "income"
        else:
            k = "lives (simulator leaks " + ("more" if d["d"] < 0 else "less") + ")"
        d["k"] = k + ("" if q in ("input",) + NON_B_Q else " [" + d["ab"] + "]")
    deps.sort(key=lambda x: (x["t"], {"input": 0, "sendpay": 1, "income": 1, "cash": 2, "clear": 3, "round": 3,
                                      "roundnet": 3, "roundclr": 3, "lives": 4}[x["q"]]))
    first: dict[str, Any] = {}
    for d in deps:
        first.setdefault("any", d)
        first.setdefault(d["ab"], d)
        first.setdefault(d["q"] + ":" + d["ab"], d)
    last_round = max([x[0] for x in rs] or [0])
    return {"id": mid, "deps": deps, "first": first, "last_round": last_round, "n_seeds": len(runs)}


def _standing(o: dict[str, Any], s: int, t: int) -> list[str]:
    tw: dict[Any, list[Any]] = {}
    for tk, k, p, d in o["events"]:
        if tk > t or p != s:
            continue
        if k == "tower_placed":
            tw[d.get("tower_id")] = [str(d.get("type") or d.get("tower")), 0, 0]
        elif k == "tower_upgraded" and d.get("tower_id") in tw and d.get("path") is not None:
            tw[d["tower_id"]][1 + int(d["path"])] += 1
        elif k == "tower_sold":
            tw.pop(d.get("tower_id"), None)
    return [f"{v[0]} {v[1]}/{v[2]}" for v in tw.values()]


def classify(o: dict[str, Any], a: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
    """The class of the record's first (B) departure (None: there is none)."""
    d = next((x for x in a["deps"] if x["ab"] == "B" and x["q"] not in NON_B_Q), None)
    if d is None:
        return "none", None
    return d["k"], d


def context(o: dict[str, Any], rec: dict[str, Any], t: int, s: int, back: int = 300, fwd: int = 30) -> list[str]:
    off = int(rec.get("tick_offset") or 0)
    items: list[tuple[int, int, str]] = []
    for a_ in rec.get("actions") or ():
        tk = int(a_["tick"]) - off
        if t - back <= tk <= t + fwd:
            rest = {k: v for k, v in a_.items() if k in ("tower", "tower_type", "path", "tiers", "bloon", "bloonset",
                                                         "count", "power", "cost", "slot", "mode", "command")
                    and v not in (None, False)}
            items.append((tk, 0, f"REC p{a_['p']} {a_['type']} {rest} cash_before {a_.get('cash_before')}"))
    for tk, k, p, dd in o["events"]:
        if t - back <= tk <= t + fwd and k not in ("send_queued", "income_changed"):
            items.append((tk, 1, f"SIM p{p} {k} {dd}"))
    for tk, p, typ, reason, what, tid, path, info in o["refused"]:
        if t - back <= tk <= t + fwd:
            items.append((tk, 2, f"SIM REFUSED p{p} {typ} {what} ref {tid} path {path}: {reason} {info}"))
    for now, tk0, p, why, typ, what, tid, path in o["drops"]:
        if t - back <= now <= t + fwd:
            items.append((now, 2, f"SIM DROPPED p{p} {typ} {what} ref {tid} path {path} (recorded {tk0}): {why}"))
    for q in (0, 1):
        for row in o["samples"][q]:
            if t - back <= row[0] <= t + fwd:
                items.append((row[0], 3, f"SAMPLE p{q} cash rec {row[3]} sim {row[4]} (best d {row[5]}) income rec "
                                         f"{row[6]} sim {row[7]} lives rec {row[9]} sim {row[10]}"))
        for row in o["lives_events"][q]:
            if t - back <= row[0] <= t + fwd:
                items.append((row[0], 4, f"REC LIVES p{q} -> {row[3]} (sim {row[4]}, best d {row[5]})"))
    return [f"  {tk:6d} {txt}" for tk, _o, txt in sorted(items)] + [
        f"  standing p{s} at {t}: {_standing(o, s, t)}", f"  standing p{1 - s} at {t}: {_standing(o, 1 - s, t)}"]


def _pct(xs: list[float], q: float) -> float:
    if not xs:
        return float("nan")
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))]


def report(a: Any) -> int:
    from bloonsim.league import paths
    from bloonsim.players.pro import load_records

    out = Path(a.out)
    gs = json.loads((out / "groups.json").read_text(encoding="utf-8"))
    seed_dirs = [out / a.mode] + sorted(p for p in out.iterdir() if p.is_dir() and p.name.startswith(a.mode + "_s"))
    if getattr(a, "main_only", False):  # [jitter] the main run alone (no seed / shift runs: no (A) tolerance)
        seed_dirs = seed_dirs[:1]
    recs = load_records(str(paths.records_dir()))
    res = []
    for g in gs:
        runs = [x for x in (_load(d, g["id"]) for d in seed_dirs) if x is not None]
        if not runs or _load(seed_dirs[0], g["id"]) is None:
            print(f"{g['id']}: not run or crashed")
            continue
        an = analyse(g["id"], runs, recs[g["id"]])
        cls, d = classify(runs[0], an)
        res.append({"g": g, "o": runs[0], "runs": runs, "an": an, "cls": cls, "d": d})
    if a.ctx:
        mid, _, tk = a.ctx.partition(":")
        x = next(r for r in res if r["g"]["id"] == mid)
        for k, d in sorted(x["an"]["first"].items()):
            print(f"first {k}: {d}")
        d = x["d"] or x["an"]["first"].get("any")
        t = int(tk) if tk else int(d["t"])
        s = max(0, int(d["s"])) if d else 0
        print(f"{mid} class {x['cls']}; context around {t}; end {x['o']['end']} record {x['o']['record_result']}; "
              f"stats {x['o']['stats']}; unimplemented {x['o']['unimplemented']}")
        print("\n".join(context(x["o"], recs[mid], t, s)))
        return 0
    print(f"mode {a.mode}, seeds per record {Counter(r['an']['n_seeds'] for r in res)}, records {len(res)}")
    per: list[str] = []
    for r in res:
        f = r["an"]["first"]

        def fmt(d: dict[str, Any] | None) -> str:
            if d is None:
                return "-"
            return f"t{d['t']} r{d['r']} {d['q']} p{d['s']} d={d['d']} {d['ab']}"
        firsts: dict[str, Any] = {}
        for d in r["an"]["deps"]:
            firsts.setdefault(d["k"], d)
        per.append(f"{r['g']['id']} [{r['g']['group']} fid {r['g']['fidelity']}] rounds {r['an']['last_round']} sim end "
                   f"{r['o']['end']} lives {r['o']['lives_end']} record {r['o']['record_result'].get('final_lives')}: "
                   f"any {fmt(f.get('any'))} | first B not send-pay: {fmt(r['d'])} {r['cls']}"
                   + (f" | {r['d'].get('cls')}" if r["d"] and r["d"].get("cls") else "") + "\n      "
                   + "; ".join(f"{k} @t{d['t']} r{d['r']} d={d['d']}" for k, d in firsts.items()))
    (out / f"report_records_{a.mode}.txt").write_text("\n".join(per) + "\n", encoding="utf-8")
    # block counts
    def groups_of(r: dict[str, Any]) -> list[str]:
        g = r["g"]
        out_ = ["all", g["group"].split(":")[0]]
        if g["fidelity"] is not None and g["fidelity"] < 0.4:
            out_.append("fidelity<0.4 (any loadout)")
        return out_

    print("\n== exact (no departure) and exact-or-(A) (no (B) departure) through the END of each block, of the "
          "records that reach the block")
    for grp in ("all", "pool", "fidelity", "aimed", "other", "fidelity<0.4 (any loadout)"):
        rr = [r for r in res if grp in groups_of(r)]
        if not rr:
            continue
        line = [f"{grp} ({len(rr)}):"]
        for label, lo, hi in BLOCKS:
            reach = [r for r in rr if r["an"]["last_round"] >= lo]
            ex = sum(1 for r in reach if not any(d["r"] <= hi for d in r["an"]["deps"]))
            exa = sum(1 for r in reach if not any(d["r"] <= hi and d["ab"] == "B" for d in r["an"]["deps"]))
            exs = sum(1 for r in reach if not any(d["r"] <= hi and d["ab"] == "B" and d["q"] not in NON_B_Q
                                                  for d in r["an"]["deps"]))
            exr = sum(1 for r in reach if not any(d["r"] <= hi and d["ab"] == "B" and d["q"] not in
                                                  NON_B_Q + ("round", "clear") for d in r["an"]["deps"]))
            line.append(f"{label}: {ex} / {exa} / {exs} / {exr} of {len(reach)}")
        ex = sum(1 for r in rr if not r["an"]["deps"])
        exa = sum(1 for r in rr if not any(d["ab"] == "B" for d in r["an"]["deps"]))
        line.append(f"whole: {ex} / {exa} of {len(rr)}")
        print("  " + "; ".join(line))
    print("  (four numbers: exact / exact-or-(A) / also leaving out send-payment timing / also leaving out round "
          "starts)")
    print("\n== records with at least one departure of a class through each block (all records; classes overlap)")
    keys: Counter = Counter()
    for r in res:
        for k in {d["k"] for d in r["an"]["deps"]}:
            keys[k] += 1
    for k, _n in keys.most_common():
        line = [f"{k}:"]
        for label, lo, hi in BLOCKS:
            reach = [r for r in res if r["an"]["last_round"] >= lo]
            n = sum(1 for r in reach if any(d["k"] == k and d["r"] <= hi for d in r["an"]["deps"]))
            line.append(f"{label} {n}/{len(reach)}")
        ft = min(d["t"] for r in res for d in r["an"]["deps"] if d["k"] == k)
        ex = sorted(((d["t"], r["g"]["id"], d) for r in res for d in r["an"]["deps"][:400] if d["k"] == k),
                    key=lambda x: x[0])
        seen: list[str] = []
        exs_ = []
        for t, mid, d in ex:
            if mid not in seen:
                seen.append(mid)
                exs_.append(f"{mid} t{t} r{d['r']} p{d['s']} d={d['d']} rec={d.get('rec')}"
                            + (f" seeds {d['ds']}" if d.get("ds") else "") + (f" {d['cls']}" if d.get("cls") else ""))
            if len(exs_) == 3:
                break
        print("  " + "; ".join(line) + f"; whole {keys[k]}/{len(res)}; earliest tick {ft}")
        for e in exs_:
            print("        " + e)
    print("\n== size of the round-start departure |own start - record start| per round, by block: median / p90 / max")
    for label, lo, hi in BLOCKS:
        xs = [abs(float(r["o"]["own_start"][k] - v)) for r in res for k, v in r["o"]["rec_start"].items()
              if k in r["o"]["own_start"] and lo <= int(k) - 1 <= hi]
        if xs:
            print(f"  {label}: n {len(xs)} within 2 ticks {sum(1 for x in xs if x <= 2)}, within 8 "
                  f"{sum(1 for x in xs if x <= 8)}; {_pct(xs, .5):.0f} / {_pct(xs, .9):.0f} / {max(xs):.0f}")
    print("\n== per quantity: records with no (B) departure of that quantity through each block (all records)")
    for q in ("input", "round", "clear", "income", "cash", "lives"):
        line = [f"{q}:"]
        for label, lo, hi in BLOCKS:
            reach = [r for r in res if r["an"]["last_round"] >= lo]
            ok = sum(1 for r in reach if not any(d["r"] <= hi and d["ab"] == "B" and d["q"] == q
                                                 for d in r["an"]["deps"]))
            ok0 = sum(1 for r in reach if not any(d["r"] <= hi and d["q"] == q for d in r["an"]["deps"]))
            line.append(f"{label}: {ok0} / {ok} of {len(reach)}")
        print("  " + "; ".join(line))
    print("\n== classes of the first (B) departure")
    by: dict[str, list[dict[str, Any]]] = {}
    for r in res:
        by.setdefault(r["cls"], []).append(r)
    for cls, rr in sorted(by.items(), key=lambda x: -len(x[1])):
        ds = [r["d"] for r in rr if r["d"]]
        gc = Counter(r["g"]["group"].split(":")[0] for r in rr)
        print(f"  {len(rr):3d}  {cls}  groups {dict(gc)}  earliest tick {min([d['t'] for d in ds] or [0])}  "
              f"median round {_pct([d['r'] for d in ds], 0.5)}")
        for r in sorted(rr, key=lambda x: x["d"]["t"] if x["d"] else 0)[:6]:
            d = r["d"]
            if d:
                print(f"         {r['g']['id']} t{d['t']} r{d['r']} p{d['s']} d={d['d']} rec={d.get('rec')} "
                      f"{d.get('cls') or ''} seeds {d.get('ds')}")
    # all input classes (every B input event, not only the first)
    print("\n== every input the simulator did not take (all records, all ticks)")
    ic: Counter = Counter()
    irec: dict[str, set[str]] = {}
    for r in res:
        for d in r["an"]["deps"]:
            if d["q"] == "input":
                k = d["cls"]
                ic[k] += 1
                irec.setdefault(k, set()).add(r["g"]["id"])
    for k, n in ic.most_common(60):
        print(f"  {n:4d} in {len(irec[k]):2d} records  {k}  e.g. {sorted(irec[k])[:3]}")
    um: Counter = Counter()
    for r in res:
        for k in r["o"]["unimplemented"]:
            um[k] += 1
    print("\n== unimplemented / unknown-fallback events (records): " + str(um.most_common(30)))
    cc: Counter = Counter()
    n_seats = 0
    for r in res:
        for st in r["o"].get("stats_full") or ():
            if "collect_events" in st:
                n_seats += 1
                for k, v in st.items():
                    if (k.startswith("collect") or k.startswith("pickups")) and isinstance(v, int):
                        cc[k] += v
    if n_seats:
        print(f"\n== [collects] recorded pickups replayed, summed over {n_seats} seats: " + str(dict(cc)))
    # the seeds' own spread at the end of each block
    if len(seed_dirs) > 1:
        print("\n== (A) envelope: spread between seeds (max - min of the simulator's own value) at the last sample of "
              "each block, per seat: median / p90 / max; and |sim - record| of the main run at the same sample")
        for label, lo, hi in BLOCKS:
            sl: list[float] = []
            sc: list[float] = []
            el: list[float] = []
            ec: list[float] = []
            for r in res:
                if r["an"]["last_round"] < lo or len(r["runs"]) < 2:
                    continue
                for s in (0, 1):
                    n = min(len(x["samples"][s]) for x in r["runs"])
                    idx = [i for i in range(n) if r["o"]["samples"][s][i][2] <= hi]
                    if not idx:
                        continue
                    i = idx[-1]
                    lv = [x["samples"][s][i][10] for x in r["runs"]]
                    cs = [x["samples"][s][i][4] for x in r["runs"]]
                    if None in lv:
                        continue
                    sl.append(max(lv) - min(lv))
                    sc.append(max(cs) - min(cs))
                    row = r["o"]["samples"][s][i]
                    el.append(abs(row[10] - row[9]))
                    ec.append(abs(row[4] - row[3]))
            print(f"  {label} ({len(sl)} seats): seed spread lives {_pct(sl, .5):.0f} / {_pct(sl, .9):.0f} / "
                  f"{max(sl or [0]):.0f}, cash {_pct(sc, .5):.0f} / {_pct(sc, .9):.0f} / {max(sc or [0]):.0f}; "
                  f"|sim - record| lives {_pct(el, .5):.0f} / {_pct(el, .9):.0f} / {max(el or [0]):.0f}, cash "
                  f"{_pct(ec, .5):.0f} / {_pct(ec, .9):.0f} / {max(ec or [0]):.0f}")
    if a.json:
        Path(a.json).write_text(json.dumps([{"id": r["g"]["id"], "group": r["g"]["group"], "cls": r["cls"],
                                             "first": r["an"]["first"]} for r in res], indent=1, default=str),
                                encoding="utf-8")
    return 0


def record_clears(mid: str) -> dict[str, Any]:
    """[rc-transit] From the record's replay file (``<main>/game_data/traces/replays/<id>.btdbreplay``): per round r
    the host field's clear tick (the host's ``HostStartingARound`` for r + 1 scheduled 4.5 s on: host_time x 60 - tick
    above 255), the guest field's clear tick (its ``OpponentRoundComplete`` (event 14) stamp, guest clock) and the
    tick the host acted on it (the schedule 4.0 s on: 225-255), so ``transit`` = host receipt - guest stamp (the relay
    and the clock offset together, as the simulator's single clock sees it)."""
    from bloonsim.league import paths
    from bloonsim.replay import format as F
    from bloonsim.replay.parser import load_replay

    p = paths.main_checkout() / "game_data" / "traces" / "replays" / f"{mid}.btdbreplay"
    rep = load_replay(p, with_actions=False)
    host: dict[int, int] = {}
    recv: dict[int, int] = {}
    guest: dict[int, int] = {}
    for m in rep.events(F.EventType.HostStartingARound, F.EventType.OpponentRoundComplete):
        if m.event is None or not m.event.ok:
            continue
        f = m.event.fields
        if m.event_type == int(F.EventType.OpponentRoundComplete) and m.client == 1:
            guest.setdefault(int(f["round"]), int(m.tick))
        elif m.event_type == int(F.EventType.HostStartingARound) and m.client == 0 and f.get("host_time") is not None:
            d = float(f["host_time"]) * 60.0 - int(m.tick)
            r = int(f["round"]) - 1
            if d > 255.0 and d < 300.0:
                host.setdefault(r, int(m.tick))
            elif 225.0 <= d <= 255.0:
                recv.setdefault(r, int(m.tick))
            elif 110.0 <= d <= 130.0:  # both_host_last: the host cleared after the guest's message
                host.setdefault(r, int(m.tick))
    return {"host": host, "guest": guest, "recv": recv,
            "transit": {r: recv[r] - guest[r] for r in recv if r in guest}}


def cmd_clears(a: Any) -> int:
    """[rc-transit] Per block: the record's guest-completion transit (host receipt - guest stamp) and the simulator's
    own field-clear tick minus the record's, per field (host = slot 0, guest = slot 1), median / p10 / p90."""
    out = Path(a.out)
    gs = json.loads((out / "groups.json").read_text(encoding="utf-8"))
    tr: dict[str, list[float]] = {}
    dh: dict[str, list[float]] = {}
    dg: dict[str, list[float]] = {}
    allt: list[float] = []
    per_rec: list[tuple[str, float]] = []
    for g in gs:
        o = _load(out / a.mode, g["id"])
        if o is None:
            continue
        try:
            rc = record_clears(g["id"])
        except Exception as e:  # noqa: BLE001
            print(f"{g['id']}: replay unreadable ({type(e).__name__}: {e})")
            continue
        comp = o["completed"]
        ts = []
        for label, lo, hi in BLOCKS:
            for r in range(lo, hi + 1):
                if r in rc["transit"]:
                    tr.setdefault(label, []).append(rc["transit"][r])
                    ts.append(rc["transit"][r])
                c = comp.get(str(r)) or {}
                if r in rc["host"] and "0" in c:
                    dh.setdefault(label, []).append(c["0"] - rc["host"][r])
                if r in rc["guest"] and "1" in c:
                    dg.setdefault(label, []).append(c["1"] - rc["guest"][r])
        allt += ts
        if ts:
            per_rec.append((g["id"], sorted(ts)[len(ts) // 2]))

    def fmt(xs: list[float]) -> str:
        if not xs:
            return "-"
        return (f"n {len(xs)} median {_pct(xs, .5):.0f} p10 {_pct(xs, .1):.0f} p90 {_pct(xs, .9):.0f}; within 2 ticks "
                f"{sum(1 for x in xs if abs(x) <= 2)}")
    print("== guest round-complete transit (host receipt - guest stamp, ticks), by block")
    for label, _lo, _hi in BLOCKS:
        print(f"  {label}: {fmt(tr.get(label, []))}")
    print(f"  all: {fmt(allt)}; per-record medians: {fmt([x for _m, x in per_rec])}")
    print("== simulator's own clear tick - record's, host field (slot 0)")
    for label, _lo, _hi in BLOCKS:
        print(f"  {label}: {fmt(dh.get(label, []))}")
    print("== simulator's own clear tick - record's, guest field (slot 1, guest clock)")
    for label, _lo, _hi in BLOCKS:
        print(f"  {label}: {fmt(dg.get(label, []))}")
    if a.json:
        Path(a.json).write_text(json.dumps({"per_record_transit": dict(per_rec)}, indent=1), encoding="utf-8")
    return 0


#: [lives-tab] towers that never pop (farms, the lobby farmer): left out of the suspects
NON_POPPERS = ("BananaFarm", "MonkeyFarmer", "MonkeyBank", "RoboFarmer")
#: bloon type by the lives one leak costs (RBE of a plain bloon) where the record shows only the lives drop
RBE_TYPE = {1: "Red", 2: "Blue", 3: "Green", 4: "Yellow", 5: "Pink"}


def cmd_lives(a: Any) -> int:
    """[lives-tab] At every record's first (B) lives departure: the seat, the side of the error (the simulator leaks
    less / more), the leaking bloon (the simulator's own leak event within 30 ticks, else the record's lives drop as a
    plain bloon's RBE), and the defender's standing towers with their tiers and the ticks since each was placed or last
    upgraded. Grouped by the suspect: the defender's popping tower placed or upgraded last before the departure; the
    top groups with three examples each."""
    from bloonsim.league import paths
    from bloonsim.players.pro import load_records

    out = Path(a.out)
    gs = json.loads((out / "groups.json").read_text(encoding="utf-8"))
    seed_dirs = [out / a.mode] + sorted(p for p in out.iterdir() if p.is_dir() and p.name.startswith(a.mode + "_s"))
    recs = load_records(str(paths.records_dir()))
    rows: list[dict[str, Any]] = []
    for g in gs:
        runs = [x for x in (_load(d, g["id"]) for d in seed_dirs) if x is not None]
        if not runs:
            continue
        o = runs[0]
        rec = recs[g["id"]]
        an = analyse(g["id"], runs, rec)
        d = an["first"].get("lives:B")
        if d is None:
            continue
        s, t = int(d["s"]), int(d["t"])
        lv = (rec.get("lives") or {}).get(str(s), [])
        drop = None
        for (t0, v0), (t1, v1) in zip(lv, lv[1:]):
            if abs(int(t1) - t) <= WINDOW and int(v1) < int(v0):
                drop = int(v0) - int(v1)
                break
        leak = [dd.get("type") for tk, k, p, dd in o["events"] if k == "bloon_leaked" and p == s and abs(tk - t) <= 30]
        if not leak and d["d"] < 0:  # the simulator leaked more: its last leaks before the sample
            ls = [(tk, dd.get("type")) for tk, k, p, dd in o["events"] if k == "bloon_leaked" and p == s and tk <= t]
            leak = [x for tk, x in ls if tk >= (ls[-1][0] - 30)] if ls else []
        tw: dict[Any, dict[str, Any]] = {}
        for tk, k, p, dd in o["events"]:
            if tk > t or p != s:
                continue
            if k == "tower_placed":
                tw[dd.get("tower_id")] = {"type": str(dd.get("type") or dd.get("tower")), "t": [0, 0], "placed": tk,
                                          "changed": tk}
            elif k == "tower_upgraded" and dd.get("tower_id") in tw and dd.get("path") is not None:
                e = tw[dd["tower_id"]]
                e["t"][int(dd["path"])] += 1
                e["changed"] = tk
            elif k == "tower_sold":
                tw.pop(dd.get("tower_id"), None)
        pop = [e for e in tw.values() if e["type"] not in NON_POPPERS]
        sus = max(pop, key=lambda e: e["changed"]) if pop else None
        rows.append({"id": g["id"], "t": t, "r": d["r"], "s": s, "side": "sim leaks less" if d["d"] > 0 else
                     "sim leaks more", "bloon": ",".join(str(x) for x in leak) if leak else
                     (RBE_TYPE.get(drop, f"rbe {drop}") if drop else "?") + " (record drop)",
                     "suspect": f"{sus['type']} {sus['t'][0]}/{sus['t'][1]}" if sus else "none",
                     "suspect_type": sus["type"] if sus else "none",
                     "since": t - sus["changed"] if sus else None,
                     "towers": [f"{e['type']} {e['t'][0]}/{e['t'][1]} +{t - e['changed']}" for e in tw.values()]})
    by: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by.setdefault(r["suspect_type"], []).append(r)
    print(f"== first (B) lives departure in {len(rows)} records, grouped by the suspect (the defender's popping tower "
          f"placed / upgraded last)")
    for k, rr in sorted(by.items(), key=lambda x: -len(x[1]))[: int(a.top)]:
        sides = Counter(r["side"] for r in rr)
        print(f"  {len(rr):3d}  {k}  {dict(sides)}; ticks since its last change: median "
              f"{_pct([r['since'] for r in rr if r['since'] is not None], .5)}")
        for r in sorted(rr, key=lambda x: x["t"])[:3]:
            print(f"        {r['id']} t{r['t']} r{r['r']} p{r['s']} {r['side']}: bloon {r['bloon']}; suspect "
                  f"{r['suspect']} +{r['since']}; towers {r['towers']}")
    if a.json:
        Path(a.json).write_text(json.dumps(rows, indent=1), encoding="utf-8")
    return 0


def cmd_run(a: Any) -> int:
    import traceback

    global SEEDS, SHIFT
    SEEDS = a.seeds != "off"
    SHIFT = int(a.shift)
    out = Path(a.out)
    gs = json.loads((out / "groups.json").read_text(encoding="utf-8"))
    ids = [g["id"] for g in gs]
    if a.ids:
        ids = [x for x in a.ids.split(",") if x]
    elif a.shard:
        i, n = (int(x) for x in a.shard.split("/"))
        ids = ids[i::n]
    t0 = time.monotonic()
    for salt in [int(x) for x in (a.salts or "0").split(",")]:
        d = out / (a.mode + (f"_s{salt}" if salt else "") + (f"_sh{SHIFT:+d}" if SHIFT else ""))
        d.mkdir(parents=True, exist_ok=True)
        for mid in ids:
            f = d / f"{mid}.json"
            if f.exists() and not a.force:
                continue
            if a.budget_s and time.monotonic() - t0 > a.budget_s:
                print(f"budget reached before {mid}")
                return 0
            try:
                o = play(mid, a.mode, salt)
            except Exception as e:  # noqa: BLE001
                o = {"id": mid, "mode": a.mode, "ok": False, "crash": f"{type(e).__name__}: {e}",
                     "trace": traceback.format_exc()[-1500:]}
            f.write_text(json.dumps(o, separators=(",", ":"), default=str), encoding="utf-8")
            print(f"{mid} {a.mode} s{salt}: {'ok' if o.get('ok') else o.get('crash')} wall {o.get('wall_s')} end "
                  f"{o.get('end')}")
    return 0


def _rec_lost(rec: dict[str, Any], s: int, rst: dict[int, int], rr: int) -> int | None:
    """[classbias] The record's lives lost by seat ``s`` between round ``rr``'s start and round ``rr + 1``'s (the last
    event-9 value before each start)."""
    if rr not in rst or rr + 1 not in rst:
        return None
    off = int(rec.get("tick_offset") or 0)
    tl = [(int(t) - off, int(v)) for t, v in (rec.get("lives") or {}).get(str(s), [])]

    def at(t: int) -> int | None:
        v = None
        for tk, x in tl:
            if tk < t:
                v = x
            else:
                break
        return v
    a0, a1 = at(rst[rr]), at(rst[rr + 1])
    return None if a0 is None or a1 is None else a0 - a1


def classbias_rows(out: Path, mode: str = "impose", majority: float = CB_MAJORITY) -> list[dict[str, Any]]:
    """[classbias] One row per seat-round of rounds 1..CB_ROUNDS whose simulator pops (main run) are at least
    ``majority`` one tower class's: the class (``Type p1/p2`` at the round's last sample), its share, the signed
    differences simulator - record of the lives lost in the round and of the field's clear tick (host field: the host's
    schedule; guest field: its event-14 stamp), and the same simulator values in the +-2 shift runs (``<mode>_sh+2``,
    ``<mode>_sh-2``) for their spread."""
    from bloonsim.league import paths
    from bloonsim.players import pro as PRO

    recs = PRO.load_records(str(paths.records_dir()))
    gs = json.loads((out / "groups.json").read_text(encoding="utf-8"))
    rows: list[dict[str, Any]] = []
    for g in gs:
        mid = g["id"]
        o = _load(out / mode, mid)
        if o is None or "classbias" not in o or mid not in recs:
            continue
        sh = [x for x in (_load(out / f"{mode}_sh+2", mid), _load(out / f"{mode}_sh-2", mid))
              if x is not None and "classbias" in x]
        rec = recs[mid]
        rst = PRO.record_round_starts(rec)
        rc = _clears_of(mid)
        for s in (0, 1):
            for rr in range(1, CB_ROUNDS + 1):
                pops = (o["classbias"]["pops"].get(str(s)) or {}).get(str(rr)) or {}
                tot = sum(pops.values())
                if tot <= 0:
                    continue
                key, top = max(pops.items(), key=lambda kv: kv[1])
                if key == "?" or top < majority * tot:
                    continue
                rl = _rec_lost(rec, s, rst, rr)
                runs = [o] + sh
                sims = [(x["classbias"]["sim_lost"].get(str(s)) or {}).get(str(rr)) for x in runs]
                clr_rec = (rc.get("host") if s == 0 else rc.get("guest")) or {}
                cr = clr_rec.get(rr)
                clears = [((x.get("completed") or {}).get(str(rr)) or {}).get(str(s)) for x in runs]
                row = {"id": mid, "seat": s, "round": rr, "class": key, "type": key.split(" ")[0],
                       "share": round(top / tot, 3), "pops": tot,
                       "d_lives": None if rl is None or sims[0] is None else sims[0] - rl,
                       "sp_lives": (max(v for v in sims if v is not None) - min(v for v in sims if v is not None))
                       if len([v for v in sims if v is not None]) > 1 else None,
                       "d_clear": None if cr is None or clears[0] is None else int(clears[0]) - int(cr),
                       "sp_clear": (max(int(v) for v in clears if v is not None)
                                    - min(int(v) for v in clears if v is not None))
                       if len([v for v in clears if v is not None]) > 1 else None}
                rows.append(row)
    return rows


def cmd_classbias(a: Any) -> int:
    """[classbias] Per tower class (and per class with tiers): over the seat-rounds of :func:`classbias_rows`, n, mean /
    median of the signed difference simulator - record (lives lost in the round; field clear tick), the shares of
    seat-rounds above / below zero, the mean shift spread (max - min of the simulator's value over the main and +-2
    runs), and the bias / spread ratio (|mean| / mean spread, the spread floored at 0.5): a class whose bias is well
    outside its spread is a wrong rule. Signs: lives > 0 = the simulator loses more lives in the round; clear > 0 =
    its field clears later."""
    out = Path(a.out)
    rows = classbias_rows(out, a.mode, float(a.majority))

    def stats(vals: list[float], sps: list[float]) -> str:
        if not vals:
            return f"{'-':>40}"
        n = len(vals)
        mean = sum(vals) / n
        med = _pct(vals, .5)
        pos = sum(1 for v in vals if v > 0) / n
        neg = sum(1 for v in vals if v < 0) / n
        # the shift spread is mostly 0 (rounds where nothing leaks): its mean, not its median, is the scale
        sp = sum(sps) / len(sps) if sps else float("nan")
        ratio = abs(mean) / max(0.5, sp) if sps else float("nan")
        return (f"n {n:3d} mean {mean:+7.1f} med {med:+6.1f} >0 {pos:4.0%} <0 {neg:4.0%} spread(mean) {sp:5.1f} "
                f"bias/spread {ratio:5.2f}")

    def table(keyf: Any, title: str, min_n: int) -> list[dict[str, Any]]:
        by: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            by.setdefault(keyf(r), []).append(r)
        res = []
        for k, rs in by.items():
            lv = [r["d_lives"] for r in rs if r["d_lives"] is not None]
            ls = [r["sp_lives"] for r in rs if r["d_lives"] is not None and r["sp_lives"] is not None]
            cv = [r["d_clear"] for r in rs if r["d_clear"] is not None]
            cs = [r["sp_clear"] for r in rs if r["d_clear"] is not None and r["sp_clear"] is not None]
            if len(lv) < min_n and len(cv) < min_n:
                continue
            res.append({"class": k, "lives": lv, "lives_sp": ls, "clear": cv, "clear_sp": cs,
                        "score": abs(sum(lv) / len(lv)) * len(lv) if lv else 0.0})
        res.sort(key=lambda x: -x["score"])
        print(f"== {title} (rounds 1-{CB_ROUNDS}, the class did >= {float(a.majority):.0%} of the simulator's pops; "
              f"sorted by |mean lives bias| x n)")
        for x in res:
            print(f"  {x['class']:28s} lives  {stats(x['lives'], x['lives_sp'])}")
            print(f"  {'':28s} clear  {stats(x['clear'], x['clear_sp'])}")
        return res

    print(f"{len(rows)} seat-rounds from {len({r['id'] for r in rows})} records")
    per_type = table(lambda r: r["type"], "per tower type", 1)
    per_class = table(lambda r: r["class"], "per tower type and tiers (n >= 3)", 3)
    if a.json:
        Path(a.json).write_text(json.dumps({"rows": rows, "per_type": per_type, "per_class": per_class}, indent=1),
                                encoding="utf-8")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("list")
    p.add_argument("--out", required=True)
    p = sub.add_parser("run")
    p.add_argument("--out", required=True)
    p.add_argument("--mode", choices=("impose", "free"), default="impose")
    p.add_argument("--shard", default="")
    p.add_argument("--ids", default="")
    p.add_argument("--budget-s", type=float, default=0.0)
    p.add_argument("--force", action="store_true")
    p.add_argument("--salts", default="0", help="match seeds to play: 0 = validity's seed, N = that + 7919 N "
                                                "(output folder <mode>_sN)")
    p.add_argument("--seeds", choices=("on", "off"), default="on",
                   help="the record's tower seeds (event 15) and round seeds applied (MatchConfig.recorded_seeds)")
    p.add_argument("--shift", type=int, default=0,
                   help="[jitter] play every recorded input (both seats, withdrawals, pickups) this many ticks later "
                        "(output folder <mode>_sh<+K>; report reads it as one more seed run)")
    p = sub.add_parser("report")
    p.add_argument("--out", required=True)
    p.add_argument("--mode", choices=("impose", "free"), default="impose")
    p.add_argument("--ctx", default="")
    p.add_argument("--json", default="")
    p.add_argument("--main-only", action="store_true",
                   help="[jitter] read the main run alone, not the seed / shift runs (no (A) tolerance)")
    p = sub.add_parser("lives")
    p.add_argument("--out", required=True)
    p.add_argument("--mode", choices=("impose", "free"), default="impose")
    p.add_argument("--top", default="5")
    p.add_argument("--json", default="")
    p = sub.add_parser("clears")
    p.add_argument("--out", required=True)
    p.add_argument("--mode", choices=("impose", "free"), default="impose")
    p.add_argument("--json", default="")
    p = sub.add_parser("classbias", help="[classbias] signed sim - record bias per popping tower class")
    p.add_argument("--out", required=True)
    p.add_argument("--mode", choices=("impose", "free"), default="impose")
    p.add_argument("--majority", default=str(CB_MAJORITY))
    p.add_argument("--json", default="")
    for sp in sub.choices.values():
        sp.add_argument("--dataset", default="",
                        help="records dataset (a folder name under game_data/datasets or a path) instead of "
                             "paths.PRO_RECORDS_DATASET")
    a = ap.parse_args(argv)
    if a.dataset:
        from bloonsim.league import paths

        paths.PRO_RECORDS_DATASET = a.dataset
    if a.cmd == "clears":
        return cmd_clears(a)
    if a.cmd == "lives":
        return cmd_lives(a)
    if a.cmd == "classbias":
        return cmd_classbias(a)
    if a.cmd == "list":
        gs = groups()
        out = Path(a.out)
        out.mkdir(parents=True, exist_ok=True)
        (out / "groups.json").write_text(json.dumps(gs, indent=1), encoding="utf-8")
        print(f"{len(gs)} records: {dict(Counter(g['group'] for g in gs))}")
        return 0
    if a.cmd == "run":
        return cmd_run(a)
    return report(a)


if __name__ == "__main__":
    sys.exit(main())
