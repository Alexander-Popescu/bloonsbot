"""Pro timing tables for the live bot's human-timing layer (``docs/live/ACCOUNT_SAFETY_2026-11-01.md`` §4.1;
results: pro timing results, doc removed 2026-11-06).

From the real-match dataset only (the pro rooms of ``propos.select_records``, the records the reaction model
``bloonsim/opponent/humanreact.py`` is fitted on), in seconds (record ticks / :data:`TICKS_PER_S`):

* ``spend_gaps_in_rush``: the gap between consecutive spending actions (``humanreact.SPEND_TYPES``, defensive
  powers only) of the defender inside a rush reaction window (``dataset_tables.rush_events``: first spawn to 30 s
  after the last wave), per threat class (the rush ``family``) and pooled; ``outside_rush``: the same gap for two
  spends that both lie outside every rush window against that player (from round 1).
* ``place_to_first_upgrade``: placement to that tower's first upgrade, per tower type and pooled, with the share
  of placed towers that were ever upgraded.
* ``eco_sends``: the gap between consecutive eco sends (``dataset_tables._is_eco_send``) of one player, pooled and
  split by whether the two sends are the same set (bloonset, camo, regen); ``burst_share`` = the share of eco
  sends with a neighbouring eco send of that player less than :data:`BURST_S` away.
* ``aim``: Dartling Gun / Mortar aim-point changes (the ``SetAimPoint`` inputs of ``inputs/<match_id>.json``: the
  replay's target-position messages), per minute of tower life and the move distance in game pixels, per message
  and per gesture (a run of messages with gaps of at most :data:`GESTURE_GAP_TICKS`).

Version 2 (branch live-human-timing: the executor's per-input gaps, owner 2026-11-04 "every input needs this
treatment ... you literally have real data"), from the same records' input messages (``actions`` + ``sends``; the
replay carries the game's messages, not the device, so a gesture's sub-steps are not in it):

* ``send_bursts``: consecutive sends of one player; a burst = a run of sends whose gaps lie in the fast mode of the
  same-set gap distribution (:func:`fast_mode`: a two-component log-normal mixture on the gap in ticks, the cutoff
  where the fast component's posterior falls under 0.5); ``same_set`` per threat class (``dataset_tables.family_of``
  of the bloon) and pooled, ``switch`` (consecutive sends of different sets, the fast mode of their gaps: a move to
  another cell / a toggle), the run length, the duration of the first nine sends of a run of nine or more, and the
  most sends of one player in any 5 s window (``live.actuate.ScreenActuator``'s rate cap).
* ``placement``: consecutive placements; ``place_to_upgrade_same``: a placement to the next action when that is an
  upgrade of the tower just placed (the 6.24 client keeps a placed tower selected: one move field -> panel + click).
* ``upgrade``: consecutive upgrades of one tower on the same path (one button clicked again), on the other path (a
  move to the next button), and an upgrade of another tower (select click + move + upgrade click).
* ``pairs``: every pair of consecutive distinct input kinds of one player (``A->B``), full and fast mode.
* ``reaction``: a rush's first spawn (``dataset_tables.rush_events``; a replay's wave spawns the tick after it was
  sent) to the defender's first input other than a send, and to the first defensive spend, per threat class.
* ``powers``: the first defensive power of the defender inside a rush window, from the first spawn, per class; the
  share of rushes answered by a power, and whether the power came before the first tower action.
* ``placement_scatter``: how pro placements of one tower type on one map scatter around their common spot, per
  footprint size class (``live.actuate.PLACE_BIG_FOOTPRINT``): the pair correlation of placements from different
  matches fitted with a Gaussian bump (:func:`placement_scatter`); radial offset quantiles of that Gaussian.
* ``executor``: the tables ``screen.actuator.HumanGaps`` samples, each a ``q`` grid (p5 .. p95 every 5 points, s) with
  the measured table it comes from (``meta.executor_sources``).
* ``rate_caps`` (branch live-caps-pro): the most inputs (all kinds / sends only) of one player-match in any 1 s and
  5 s window and the inputs per match, with p99 and max: what ``live.actuate.ScreenActuator``'s caps are set from
  (``send_bursts.max_in_5s`` gains p99 / max too).

    PYTHONHASHSEED=0 python3 "<repo>/tools/venv_run.py" "<repo>" tools/timing_tables.py [--dataset DIR] [--out FILE]

Every quantile row is ``dataset_tables.quantiles`` (numpy linear interpolation): p10 / p25 / p50 / p75 / p90, mean
and n; the version 2 rows add p5 / p95 and the grid ``q``. The keys are described in the output's ``meta.keys``.
"""

from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

import numpy as np

from bloonsim.opponent.humanreact import SPEND_TYPES, _defensive_power
from bloonsim.trace import dataset_tables as DT

SCHEMA = "bloonsim-human-timing"
VERSION = 2
OUT_FILE = Path(__file__).resolve().parents[1] / "bloonsim" / "rush" / "human_timing.json"
TICKS_PER_S = 60.0
#: two eco sends closer than this are a burst
BURST_S = 0.5
#: aim messages this close (ticks) belong to one gesture (the client sends the point about every 12 to 14 ticks
#: while it moves; 30 joins one skipped slot)
GESTURE_GAP_TICKS = 30
#: towers whose aim point the player sets by hand
AIM_TOWERS = ("DartlingGun", "MortarTower")
#: a tower standing less than this is left out of the per-tower aim rate (its rate is noise)
AIM_MIN_LIFE_S = 60.0
_KEYS = {
    "spend_gaps_in_rush": "classes[family] / all: seconds between consecutive spending actions (place, upgrade, "
                          "sell, ability, defensive power) of the defender inside a rush window; outside_rush: the "
                          "same for spends outside every rush window against that player (round >= 1)",
    "place_to_first_upgrade": "towers[type] / all: seconds from a placement to that tower's first upgrade "
                              "(upgraded towers only); upgraded_share = upgraded / placed",
    "eco_sends": "gap_all / gap_same_set / gap_different_set: seconds between consecutive eco sends of one player; "
                 "burst_share: share of eco sends with a neighbouring eco send under burst_s; gap_under_burst_share: "
                 "share of gaps under burst_s",
    "aim": "towers[type]: aimed_share (towers with at least one aim message), per_minute (aim messages per "
           "minute of tower life, towers standing >= min_life_s), gestures_per_minute (the same for gestures), "
           "*_aimed (the same over the aimed towers only), move_px (distance between consecutive aim points), "
           "gesture_px (aim point before the gesture to its last point), messages_per_gesture, gesture_s "
           "(first to last message of a gesture); pooled_per_minute = messages / total tower minutes",
    "send_bursts": "same_set{all, classes[family]}: s between consecutive same-set sends of one player inside a burst "
                   "(gap in the fast mode); switch: consecutive different-set sends in the fast mode; *_all: every "
                   "gap; fast: the fast-mode fit (cutoff_s, share); run_length; nine_sends_s: first to ninth send of "
                   "a run of >= 9; max_in_5s: most sends of one player-match in any 5 s window",
    "placement": "consecutive: s between consecutive placements of one player (all, fast mode); "
                 "place_to_upgrade_same: a placement to the next input when that upgrades the tower just placed",
    "upgrade": "same_path / other_path: consecutive upgrades of one tower; other_tower: an upgrade after an upgrade "
               "of another tower (select + upgrade); each all + fast mode",
    "pairs": "A->B: s from an input of kind A to the player's next input when that is of kind B (A != B), all + fast",
    "reaction": "classes[family] / all: s from a rush's first spawn to the defender's first non-send input "
                "(first_input) and first defensive spend (first_spend); answered = share with one",
    "powers": "classes[family] / all: s from a rush's first spawn to the defender's first defensive power in the "
              "window; power_share = rushes with one; before_first_tower_action = share of those where the power "
              "came before the first place / upgrade / sell",
    "placement_scatter": "classes[small|big]: Gaussian sigma (units) of the short-range excess of the pair "
                         "correlation of same-map same-tower placements from different matches; radial_p50 / p90 / "
                         "p95 of that Gaussian; pairs counted",
    "executor": "kind -> {q: [p5 .. p95 every 5, s], n, source}: what screen.actuator.HumanGaps samples per gap",
    "rate_caps": "actions_in_1s / actions_in_5s / sends_in_1s / sends_in_5s: most inputs of one player-match in any "
                 "window of that length; actions_per_match; each n, mean, p50 / p90 / p95 / p99 / max "
                 "(live.actuate.ScreenActuator's caps, live.actuate.pro_rate_caps)",
}
#: the quantile grid of the version 2 rows (p5 .. p95 every 5 points)
GRID = tuple(round(0.05 * i, 2) for i in range(1, 20))
#: the input kinds of ``pairs`` (TowerCommand / aim are not the bot's)
PAIR_KINDS = ("PlaceTower", "UpgradeTower", "SellTower", "SetTargeting", "SendBloons", "ActivatePower", "UseAbility")
#: footprint size (units across) from which a tower is "big" (``live.actuate.PLACE_BIG_FOOTPRINT``)
BIG_FOOTPRINT = 30.0
#: the rate cap window of ``live.actuate.ScreenActuator`` (s)
RATE_WINDOW_S = 5.0
#: a ``pairs`` row becomes an executor table with at least this many fast gaps, its fast mode holding at least this
#: share of the pair's gaps (:func:`executor_tables`)
PAIR_MIN_N = 30
PAIR_MIN_FAST_SHARE = 0.25


def _q(xs: Iterable[float]) -> dict[str, float] | None:
    """``dataset_tables.quantiles`` rounded to milliseconds (None without samples)."""
    q = DT.quantiles(list(xs))
    return None if q is None else {k: (v if k == "n" else round(float(v), 3)) for k, v in q.items()}


def _s(ticks: float) -> float:
    return float(ticks) / TICKS_PER_S


def _tower_key(a: Mapping[str, Any]) -> tuple[int, int]:
    """(player, placement ordinal); ordinal -1 when the action names no placed tower (an Engineer sentry)."""
    t = a.get("tower")
    return int(a["p"]), (int(t) if isinstance(t, (int, float)) else -1)


def _spend(a: Mapping[str, Any]) -> bool:
    return a["type"] in SPEND_TYPES and (a["type"] != "ActivatePower" or _defensive_power(a))


# ------------------------------------------------------------------------------------------------------------------
def spend_gaps(recs: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """(a) Gaps between the defender's consecutive spends inside each rush window (a gap two overlapping rushes
    share counts once per class and once in the pooled row), and outside every rush window."""
    by: dict[str, dict[tuple, float]] = defaultdict(dict)
    pooled: dict[tuple, float] = {}
    outside: list[float] = []
    for rec in recs:
        acts = rec.get("actions") or ()
        rushes = DT.rush_events(dict(rec))
        spends = {p: [(i, int(a["tick"])) for i, a in enumerate(acts) if int(a["p"]) == p and _spend(a)]
                  for p in (0, 1)}
        for e in rushes:
            d, t0, t1 = int(e["defender"]), int(e["first_spawn"]), int(e["window_end"])
            inw = [(i, t) for i, t in spends[d] if t0 <= t <= t1]
            for (i0, a), (i1, b) in zip(inw, inw[1:]):
                key = (rec["match_id"], d, i0, i1)
                by[str(e["family"])][key] = _s(b - a)
                pooled[key] = _s(b - a)
        for p in (0, 1):
            wins = [(int(e["first_spawn"]), int(e["window_end"])) for e in rushes if int(e["defender"]) == p]
            out = [t for i, t in spends[p] if int(acts[i].get("r") or 0) >= 1
                   and not any(w0 <= t <= w1 for w0, w1 in wins)]
            # consecutive spends of the player: no spend of a window may lie between them
            allt = [t for _, t in spends[p]]
            for a, b in zip(out, out[1:]):
                if not any(a < t < b for t in allt):
                    outside.append(_s(b - a))
    return {"classes": {k: _q(v.values()) for k, v in sorted(by.items())}, "all": _q(pooled.values()),
            "outside_rush": _q(outside)}


def place_to_upgrade(recs: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """(b) Seconds from a placement to that tower's first upgrade, per tower type and pooled."""
    gaps: dict[str, list[float]] = defaultdict(list)
    placed: dict[str, int] = defaultdict(int)
    for rec in recs:
        towers: dict[tuple[int, int], tuple[str, int]] = {}
        seen: set[tuple[int, int]] = set()
        for a in rec.get("actions") or ():
            key = _tower_key(a)
            if a["type"] == "PlaceTower":
                towers[key] = (str(a.get("tower_type")), int(a["tick"]))
                placed[str(a.get("tower_type"))] += 1
            elif a["type"] == "UpgradeTower" and key in towers and key not in seen:
                seen.add(key)
                typ, t0 = towers[key]
                gaps[typ].append(_s(int(a["tick"]) - t0))
    rows = {}
    for typ in sorted(placed):
        q = _q(gaps.get(typ, ()))
        rows[typ] = {**(q or {"n": 0}), "placed": placed[typ],
                     "upgraded_share": round(len(gaps.get(typ, ())) / placed[typ], 4)}
    allg = [g for v in gaps.values() for g in v]
    return {"towers": rows, "all": {**(_q(allg) or {"n": 0}), "placed": sum(placed.values()),
                                    "upgraded_share": round(len(allg) / max(1, sum(placed.values())), 4)}}


def eco_send_gaps(recs: Sequence[Mapping[str, Any]], burst_s: float = BURST_S) -> dict[str, Any]:
    """(c) Gaps between consecutive eco sends of one player, split by same / different set, and the burst share."""
    same: list[float] = []
    diff: list[float] = []
    n_sends = in_burst = 0
    for rec in recs:
        if not DT.sends_attributed(dict(rec)):
            continue
        for p in (0, 1):
            ss = sorted((s for s in rec.get("sends") or () if int(s["p"]) == p and DT._is_eco_send(s)),
                        key=lambda s: int(s["tick"]))
            g = [_s(int(b["tick"]) - int(a["tick"])) for a, b in zip(ss, ss[1:])]
            for a, b, x in zip(ss, ss[1:], g):
                ka = (a.get("bloonset"), bool(a.get("camo")), bool(a.get("regen")))
                kb = (b.get("bloonset"), bool(b.get("camo")), bool(b.get("regen")))
                (same if ka == kb else diff).append(x)
            n_sends += len(ss)
            for i in range(len(ss)):
                prev_ok = i > 0 and g[i - 1] < burst_s
                next_ok = i < len(g) and g[i] < burst_s
                in_burst += prev_ok or next_ok
    allg = same + diff
    return {"eco_sends": n_sends, "burst_s": burst_s, "gap_all": _q(allg), "gap_same_set": _q(same),
            "gap_different_set": _q(diff),
            "burst_share": round(in_burst / n_sends, 4) if n_sends else None,
            "gap_under_burst_share": round(sum(1 for x in allg if x < burst_s) / len(allg), 4) if allg else None}


def aim_changes(recs: Sequence[Mapping[str, Any]],
                inputs_of: Callable[[str], Sequence[Mapping[str, Any]] | None]) -> dict[str, Any]:
    """(d) Aim-point messages of the Dartling Gun / Mortar towers (``SetAimPoint`` in the timed inputs, tower
    ``tower_id`` = -(placement ordinal + 1)): rate per minute of tower life (placement to sale or the record's last
    tick) and move distances, per message and per gesture."""
    per_min: dict[str, list[float]] = defaultdict(list)
    ges_min: dict[str, list[float]] = defaultdict(list)
    move: dict[str, list[float]] = defaultdict(list)
    gpx: dict[str, list[float]] = defaultdict(list)
    gmsg: dict[str, list[float]] = defaultdict(list)
    gdur: dict[str, list[float]] = defaultdict(list)
    tot_msgs: dict[str, int] = defaultdict(int)
    tot_min: dict[str, float] = defaultdict(float)
    towers_n: dict[str, int] = defaultdict(int)
    aimed_n: dict[str, int] = defaultdict(int)
    per_min_aimed: dict[str, list[float]] = defaultdict(list)
    ges_min_aimed: dict[str, list[float]] = defaultdict(list)
    matches = with_inputs = unmatched = 0
    for rec in recs:
        ins = inputs_of(rec["match_id"])
        matches += 1
        if ins is None:
            continue
        with_inputs += 1
        end = int((rec.get("ticks") or [0, 0])[1])
        life: dict[tuple[int, int], list] = {}
        for a in rec.get("actions") or ():
            key = _tower_key(a)
            if a["type"] == "PlaceTower" and a.get("tower_type") in AIM_TOWERS:
                life[key] = [str(a["tower_type"]), int(a["tick"]), end]
            elif a["type"] == "SellTower" and key in life:
                life[key][2] = int(a["tick"])
        pts: dict[tuple[int, int], list[tuple[int, float, float]]] = defaultdict(list)
        for a in ins:
            if a.get("type") != "SetAimPoint":
                continue
            args = a.get("args") or {}
            tid = int(args.get("tower_id", 0))
            key = (int(a["player"]), -tid - 1)
            if tid >= 0 or key not in life:
                unmatched += 1
                continue
            pts[key].append((int(a["tick"]), float(args["x"]), float(args["y"])))
        for key, (typ, t0, t1) in life.items():
            ps = sorted(pts.get(key, ()))
            minutes = max(0, t1 - t0) / TICKS_PER_S / 60.0
            towers_n[typ] += 1
            tot_msgs[typ] += len(ps)
            tot_min[typ] += minutes
            for (_, x0, y0), (_, x1, y1) in zip(ps, ps[1:]):
                move[typ].append(math.hypot(x1 - x0, y1 - y0))
            gestures: list[list[tuple[int, float, float]]] = []
            for p in ps:
                if gestures and p[0] - gestures[-1][-1][0] <= GESTURE_GAP_TICKS:
                    gestures[-1].append(p)
                else:
                    gestures.append([p])
            for g_prev, g in zip(gestures, gestures[1:]):
                gpx[typ].append(math.hypot(g[-1][1] - g_prev[-1][1], g[-1][2] - g_prev[-1][2]))
            for g in gestures:
                gmsg[typ].append(len(g))
                gdur[typ].append(_s(g[-1][0] - g[0][0]))
            aimed_n[typ] += bool(ps)
            if minutes * 60.0 >= AIM_MIN_LIFE_S:
                per_min[typ].append(len(ps) / minutes)
                ges_min[typ].append(len(gestures) / minutes)
                if ps:
                    per_min_aimed[typ].append(len(ps) / minutes)
                    ges_min_aimed[typ].append(len(gestures) / minutes)
    rows = {}
    for typ in AIM_TOWERS:
        rows[typ] = {"towers": towers_n[typ], "aim_messages": tot_msgs[typ],
                     "aimed_share": round(aimed_n[typ] / towers_n[typ], 4) if towers_n[typ] else None,
                     "tower_minutes": round(tot_min[typ], 2),
                     "pooled_per_minute": round(tot_msgs[typ] / tot_min[typ], 3) if tot_min[typ] else None,
                     "per_minute": _q(per_min[typ]), "gestures_per_minute": _q(ges_min[typ]),
                     "per_minute_aimed": _q(per_min_aimed[typ]),
                     "gestures_per_minute_aimed": _q(ges_min_aimed[typ]),
                     "move_px": _q(move[typ]), "gesture_px": _q(gpx[typ]),
                     "messages_per_gesture": _q(gmsg[typ]), "gesture_s": _q(gdur[typ])}
    return {"available": with_inputs > 0, "matches": matches, "matches_with_inputs": with_inputs,
            "unmatched_messages": unmatched, "gesture_gap_ticks": GESTURE_GAP_TICKS,
            "min_life_s": AIM_MIN_LIFE_S, "towers": rows}


# ------------------------------------------------------------------------------------------------------------------
# version 2: the executor's per-input gaps
# ------------------------------------------------------------------------------------------------------------------
def _grid(xs: Iterable[float]) -> dict[str, Any] | None:
    """Quantiles of ``xs`` (s) on :data:`GRID` (``q``, p5 .. p95) plus the p5 / p10 / p25 / p50 / p75 / p90 / p95
    keys, mean and n (None without samples)."""
    a = np.asarray(list(xs), dtype=float)
    if a.size == 0:
        return None
    q = [round(float(np.quantile(a, g)), 4) for g in GRID]
    out: dict[str, Any] = {f"p{int(round(g * 100))}": v for g, v in zip(GRID, q)
                           if int(round(g * 100)) in (5, 10, 25, 50, 75, 90, 95)}
    out.update(q=q, mean=round(float(a.mean()), 4), n=int(a.size))
    return out


def fast_mode(ticks: Sequence[float], *, iters: int = 400) -> dict[str, Any] | None:
    """The fast ("hand") component of a gap distribution: a two-component Gaussian mixture on log(ticks) (a gap of 0
    ticks counts as 0.5), fitted by EM; ``cutoff_ticks`` = the first gap above the fast mean where the fast
    component's posterior falls under 0.5. None with fewer than 20 gaps. The slow component is the waits for cash
    and decisions (``pro_timing_2026-11-01.md`` (a): "the slow mode is the economy, not the hand")."""
    x = np.log(np.maximum(np.asarray(ticks, dtype=float), 0.5))
    if x.size < 20:
        return None
    mu = np.quantile(x, [0.25, 0.9]).astype(float)
    if mu[1] - mu[0] < 1e-6:
        mu[1] = mu[0] + 1.0
    sd = np.array([max(x.std() / 2.0, 0.1)] * 2)
    w = np.array([0.5, 0.5])
    for _ in range(iters):
        pdf = w * np.exp(-(x[:, None] - mu) ** 2 / (2.0 * sd ** 2)) / sd
        tot = pdf.sum(1, keepdims=True)
        tot[tot <= 0] = 1e-300
        resp = pdf / tot
        nk = resp.sum(0) + 1e-12
        w = nk / x.size
        mu = (resp * x[:, None]).sum(0) / nk
        sd = np.maximum(np.sqrt((resp * (x[:, None] - mu) ** 2).sum(0) / nk), 0.05)
    i, j = (0, 1) if mu[0] <= mu[1] else (1, 0)
    grid = np.linspace(mu[i], max(mu[j], mu[i] + 1e-3) + 3.0 * sd[j], 2000)
    pf = w[i] * np.exp(-(grid - mu[i]) ** 2 / (2 * sd[i] ** 2)) / sd[i]
    ps = w[j] * np.exp(-(grid - mu[j]) ** 2 / (2 * sd[j] ** 2)) / sd[j]
    below = np.where(pf < ps)[0]
    cut = float(np.exp(grid[below[0]])) if below.size else float(np.exp(grid[-1]))
    return {"cutoff_ticks": round(cut, 2), "cutoff_s": round(cut / TICKS_PER_S, 4),
            "share": round(float(np.mean(np.asarray(ticks, dtype=float) <= cut)), 4),
            "fast_median_s": round(float(np.exp(mu[i])) / TICKS_PER_S, 4), "fast_log_sd": round(float(sd[i]), 4),
            "slow_median_s": round(float(np.exp(mu[j])) / TICKS_PER_S, 4), "fast_weight": round(float(w[i]), 4)}


def _split(ticks: Sequence[float], fit: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """``all`` (every gap, s), ``fast`` (the mixture fit) and ``in_fast`` (the gaps at or under its cutoff, s)."""
    fit = fast_mode(ticks) if fit is None else fit
    out: dict[str, Any] = {"all": _grid(_s(t) for t in ticks), "fast": fit}
    out["in_fast"] = _grid(_s(t) for t in ticks if fit is not None and t <= fit["cutoff_ticks"]) if fit else None
    return out


def _sends_of(rec: Mapping[str, Any], p: int) -> list[Mapping[str, Any]]:
    return sorted((s for s in rec.get("sends") or () if int(s["p"]) == p), key=lambda s: int(s["tick"]))


def _set_key(s: Mapping[str, Any]) -> tuple:
    return s.get("bloonset"), bool(s.get("camo")), bool(s.get("regen"))


def send_bursts(recs: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """(a) Consecutive sends of one player: the same-set gaps inside a burst (fast mode) per threat class, the set
    switches, run lengths, the nine-send duration and the 5 s window counts."""
    same: list[tuple[str, int]] = []
    switch: list[int] = []
    per_player: list[list[int]] = []
    for rec in recs:
        if not DT.sends_attributed(dict(rec)):
            continue
        for p in (0, 1):
            ss = _sends_of(rec, p)
            per_player.append([int(s["tick"]) for s in ss])
            for a, b in zip(ss, ss[1:]):
                g = int(b["tick"]) - int(a["tick"])
                if _set_key(a) == _set_key(b):
                    same.append((DT.family_of(str(b.get("bloon"))), g))
                else:
                    switch.append(g)
    fit = fast_mode([g for _, g in same])
    cut = fit["cutoff_ticks"] if fit else 30.0
    classes: dict[str, list[float]] = defaultdict(list)
    for fam, g in same:
        if g <= cut:
            classes[fam].append(_s(g))
    runs: list[int] = []
    nine: list[float] = []
    for rec in recs:
        if not DT.sends_attributed(dict(rec)):
            continue
        for p in (0, 1):
            ss = _sends_of(rec, p)
            run = ss[:1]
            for a, b in zip(ss, ss[1:]):
                if _set_key(a) == _set_key(b) and int(b["tick"]) - int(a["tick"]) <= cut:
                    run.append(b)
                    continue
                if run:
                    runs.append(len(run))
                    if len(run) >= 9:
                        nine.append(_s(int(run[8]["tick"]) - int(run[0]["tick"])))
                run = [b]
            if run:
                runs.append(len(run))
                if len(run) >= 9:
                    nine.append(_s(int(run[8]["tick"]) - int(run[0]["tick"])))
    max5 = [_max_in_window(ts, RATE_WINDOW_S) for ts in per_player]
    sw = _split(switch)
    m5 = _grid(max5)
    if m5 is not None:  # [live-caps-pro] the tail the rate cap is set from
        m5.update(_tail(max5))
    return {"same_set": {"all": _grid(v for vs in classes.values() for v in vs),
                         "classes": {k: _grid(v) for k, v in sorted(classes.items())}},
            "same_set_all": _grid(_s(g) for _, g in same), "fast": fit,
            "switch": sw["in_fast"], "switch_all": sw["all"], "switch_fast": sw["fast"],
            "run_length": _grid(runs), "runs": len(runs), "runs_ge_9": len(nine), "nine_sends_s": _grid(nine),
            "max_in_5s": m5, "max_in_5s_over_20_share": round(float(np.mean(np.asarray(max5) > 20)), 4)
            if max5 else None}


def _max_in_window(ts: Sequence[int], window_s: float) -> int:
    """The most of the sorted ticks ``ts`` in any window of ``window_s`` (both ends in: ``[t - w, t]``, as the
    actuator's sliding window)."""
    w = int(round(window_s * TICKS_PER_S))
    best, j = 0, 0
    for i, t in enumerate(ts):
        while ts[j] < t - w:
            j += 1
        best = max(best, i - j + 1)
    return best


def _tail(xs: Sequence[float]) -> dict[str, Any]:
    """p99 and max of ``xs`` (numpy linear interpolation)."""
    a = np.asarray(list(xs), dtype=float)
    return {"p99": round(float(np.quantile(a, 0.99)), 4), "max": round(float(a.max()), 4)} if a.size else {}


def _tail_row(xs: Sequence[float]) -> dict[str, Any] | None:
    """A rate-cap row: n, mean, p50 / p90 / p95 / p99 / max."""
    a = np.asarray(list(xs), dtype=float)
    if a.size == 0:
        return None
    out = {f"p{int(q * 100)}": round(float(np.quantile(a, q)), 4) for q in (0.5, 0.9, 0.95, 0.99)}
    out.update(max=round(float(a.max()), 4), mean=round(float(a.mean()), 4), n=int(a.size))
    return out


#: the windows of ``rate_caps`` (s)
RATE_CAP_WINDOWS_S = (1.0, RATE_WINDOW_S)


def rate_caps(recs: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """[live-caps-pro] What ``live.actuate.ScreenActuator``'s caps are set from: per player-match, the most inputs of
    :data:`PAIR_KINDS` (sends included; aims and hovers are not inputs of the replay) in any 1 s / 5 s window, the same
    for sends only, and the inputs per match (n, p50 / p90 / p95 / p99 / max)."""
    acts: list[list[int]] = []
    sends: list[list[int]] = []
    for rec in recs:
        for p in (0, 1):
            ins = _inputs(rec, p)
            acts.append(sorted(int(a["tick"]) for a in ins))
            sends.append(sorted(int(a["tick"]) for a in ins if a["type"] == "SendBloons"))
    out: dict[str, Any] = {}
    for w in RATE_CAP_WINDOWS_S:
        tag = f"{w:g}s"
        out[f"actions_in_{tag}"] = _tail_row([_max_in_window(ts, w) for ts in acts])
        out[f"sends_in_{tag}"] = _tail_row([_max_in_window(ts, w) for ts in sends])
    out["actions_per_match"] = _tail_row([len(ts) for ts in acts])
    out["kinds"] = list(PAIR_KINDS)
    out["what"] = ("per player-match: most inputs (actions_*: every kind of 'kinds', sends included; sends_*: sends "
                   "only) in any window of the named length, both ends in; actions_per_match: inputs per match")
    return out


def _inputs(rec: Mapping[str, Any], p: int) -> list[Mapping[str, Any]]:
    """The player's inputs of :data:`PAIR_KINDS` in tick order (the record's ``actions``; sends included)."""
    return [a for a in rec.get("actions") or () if int(a["p"]) == p and a["type"] in PAIR_KINDS]


def placement_gaps(recs: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """(b) Consecutive placements of one player, and a placement to an upgrade of that tower right after it."""
    cons: list[int] = []
    p2u: list[int] = []
    for rec in recs:
        for p in (0, 1):
            acts = _inputs(rec, p)
            places = [a for a in acts if a["type"] == "PlaceTower"]
            cons += [int(b["tick"]) - int(a["tick"]) for a, b in zip(places, places[1:])]
            for a, b in zip(acts, acts[1:]):
                if a["type"] == "PlaceTower" and b["type"] == "UpgradeTower" and _tower_key(a) == _tower_key(b):
                    p2u.append(int(b["tick"]) - int(a["tick"]))
    return {"consecutive": _split(cons), "place_to_upgrade_same": _split(p2u),
            "note": "the replay has no shop-card message: card -> field is not observable; place_to_upgrade_same "
                    "(field -> panel button, the placed tower stays selected) is the one-move proxy"}


def upgrade_gaps(recs: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """(c) Consecutive upgrades: same tower same path, same tower other path, another tower."""
    rows: dict[str, list[int]] = defaultdict(list)
    for rec in recs:
        for p in (0, 1):
            acts = _inputs(rec, p)
            for a, b in zip(acts, acts[1:]):
                if a["type"] != "UpgradeTower" or b["type"] != "UpgradeTower":
                    continue
                g = int(b["tick"]) - int(a["tick"])
                if _tower_key(a) != _tower_key(b):
                    rows["other_tower"].append(g)
                elif a.get("path") == b.get("path"):
                    rows["same_path"].append(g)
                else:
                    rows["other_path"].append(g)
            for a, b in zip(acts, acts[1:]):
                if a["type"] == b["type"] == "SetTargeting" and _tower_key(a) == _tower_key(b):
                    rows["target_repeat"].append(int(b["tick"]) - int(a["tick"]))
    return {k: _split(v) for k, v in sorted(rows.items())}


def pair_gaps(recs: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """(d) Consecutive distinct input kinds of one player (A -> B, A != B)."""
    rows: dict[str, list[int]] = defaultdict(list)
    for rec in recs:
        for p in (0, 1):
            acts = _inputs(rec, p)
            for a, b in zip(acts, acts[1:]):
                if a["type"] != b["type"]:
                    rows[f"{a['type']}->{b['type']}"].append(int(b["tick"]) - int(a["tick"]))
    out = {k: _split(v) for k, v in sorted(rows.items())}
    out["all_distinct"] = _split([g for v in rows.values() for g in v])
    return out


def reaction_times(recs: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """(e) + (f) A rush's first spawn to the defender's first non-send input, first defensive spend and first
    defensive power, per threat class."""
    first_in: dict[str, list[float]] = defaultdict(list)
    first_sp: dict[str, list[float]] = defaultdict(list)
    power: dict[str, list[float]] = defaultdict(list)
    n_rush: dict[str, int] = defaultdict(int)
    before = after = 0
    for rec in recs:
        acts = rec.get("actions") or ()
        for e in DT.rush_events(dict(rec)):
            fam, d, t0, t1 = str(e["family"]), int(e["defender"]), int(e["first_spawn"]), int(e["window_end"])
            n_rush[fam] += 1
            win = [a for a in acts if int(a["p"]) == d and t0 <= int(a["tick"]) <= t1]
            fi = next((a for a in win if a["type"] in PAIR_KINDS and a["type"] != "SendBloons"), None)
            if fi is not None:
                first_in[fam].append(_s(int(fi["tick"]) - t0))
            if e.get("reaction_delay") is not None:
                first_sp[fam].append(_s(int(e["reaction_delay"])))
            if e.get("power_delay") is not None:
                power[fam].append(_s(int(e["power_delay"])))
                pt = t0 + int(e["power_delay"])
                tw = next((a for a in win if a["type"] in ("PlaceTower", "UpgradeTower", "SellTower")), None)
                if tw is None or pt <= int(tw["tick"]):
                    before += 1
                else:
                    after += 1
    tot = sum(n_rush.values())

    def rows(d: Mapping[str, list[float]], key: str) -> dict[str, Any]:
        cls = {k: {**(_grid(v) or {"n": 0}), "rushes": n_rush[k], key: round(len(v) / n_rush[k], 4)}
               for k, v in sorted(d.items())}
        allv = [x for v in d.values() for x in v]
        return {"classes": cls, "all": {**(_grid(allv) or {"n": 0}), "rushes": tot,
                                        key: round(len(allv) / tot, 4) if tot else None}}

    return {"reaction": {"first_input": rows(first_in, "answered"), "first_spend": rows(first_sp, "answered"),
                         "note": "first spawn = the send tick + 1 (a replay has no receiver queue): the time the "
                                 "wave appears on the defender's field, not when he saw it"},
            "powers": {**rows(power, "power_share"),
                       "before_first_tower_action": round(before / (before + after), 4) if before + after else None}}


def placement_scatter(recs: Sequence[Mapping[str, Any]], size_of: Callable[[str], float | None],
                      max_d: float = 30.0, bin_w: float = 0.5) -> dict[str, Any]:
    """How placements of one tower type on one map scatter around their common spot, per size class: the pair
    correlation g(d) (pairs of placements from different matches at distance d, over the ring area) fitted with
    ``A exp(-d^2 / (4 sigma^2)) + B + C d`` (a Gaussian spot of scatter sigma over a smooth background); the radial
    offset of a 2D Gaussian is Rayleigh: p50 = 1.177 sigma, p90 = 2.146 sigma, p95 = 2.448 sigma. No placement repeats
    a point: ``identical`` counts placements of one player, map and tower at the same 0.1-unit point as an earlier
    one of the same player."""
    pts: dict[tuple[str, str], list[tuple[str, float, float]]] = defaultdict(list)
    seen: dict[tuple, int] = defaultdict(int)
    identical = 0
    for rec in recs:
        for a in rec.get("actions") or ():
            if a["type"] != "PlaceTower":
                continue
            pts[(str(rec.get("map")), str(a.get("tower_type")))].append((str(rec["match_id"]), float(a["x"]),
                                                                          float(a["y"])))
            name = ((rec.get("players") or [{}, {}])[int(a["p"])] or {}).get("name")
            k = (name, rec.get("map"), a.get("tower_type"), round(float(a["x"]), 1), round(float(a["y"]), 1))
            identical += seen[k] > 0
            seen[k] += 1
    edges = np.arange(0.0, max_d + 1e-9, bin_w)
    mid = (edges[:-1] + edges[1:]) / 2.0
    out: dict[str, Any] = {}
    for cls in ("small", "big"):
        hist = np.zeros(len(mid))
        n_pairs = 0
        for (_m, t), P in pts.items():
            s = size_of(t)
            if ("big" if (s or 0.0) >= BIG_FOOTPRINT else "small") != cls or len(P) < 2:
                continue
            a = np.array([[x, y] for _, x, y in P])
            m = np.array([mid_ for mid_, _, _ in P])
            iu = np.triu_indices(len(a), 1)
            d = np.hypot(a[iu[0], 0] - a[iu[1], 0], a[iu[0], 1] - a[iu[1], 1])
            dd = d[m[iu[0]] != m[iu[1]]]
            n_pairs += int((dd < max_d).sum())
            hist += np.histogram(dd, bins=edges)[0]
        g = hist / (2.0 * math.pi * mid * bin_w)
        best = None
        for sig in np.arange(0.3, 10.0, 0.01):
            X = np.stack([np.exp(-mid ** 2 / (4.0 * sig * sig)), np.ones_like(mid), mid], 1)
            coef, *_ = np.linalg.lstsq(X, g, rcond=None)
            r = float(((X @ coef - g) ** 2).sum())
            if best is None or r < best[0]:
                best = (r, float(sig), coef)
        _r, sig, coef = best
        out[cls] = {"sigma": round(sig, 3), "radial_p50": round(1.1774 * sig, 3), "radial_p90": round(2.1460 * sig, 3),
                    "radial_p95": round(2.4477 * sig, 3), "bump": round(float(coef[0]), 3),
                    "background": round(float(coef[1]), 3), "pairs": n_pairs,
                    "g": [round(float(v), 2) for v in g[:20]]}
    out.update(identical=identical, placements=sum(len(v) for v in pts.values()), bin_w=bin_w, max_d=max_d,
               big_footprint=BIG_FOOTPRINT)
    return out


#: executor gap kind -> (where in the measured tables, what it stands for)
EXECUTOR_SOURCES: dict[str, tuple[tuple[str, ...], str]] = {
    "send_repeat": (("send_bursts", "same_set", "all"), "the same send cell clicked again inside a burst"),
    "send_switch": (("send_bursts", "switch"), "a move to another send-panel button + click (another cell, a toggle, "
                                               "a page chevron)"),
    "upgrade_repeat": (("upgrade", "same_path", "in_fast"), "the same upgrade button clicked again"),
    "button_to_button": (("upgrade", "other_path", "in_fast"), "a move between two panel buttons + click"),
    "target_repeat": (("upgrade", "target_repeat", "in_fast"), "the targeting chevron clicked again"),
    "hud_field": (("placement", "place_to_upgrade_same", "in_fast"), "a move between the field and the HUD + click "
                                                                     "(card -> field, select -> panel button, power "
                                                                     "button -> field)"),
    "placement": (("placement", "consecutive", "in_fast"), "one placement to the next"),
    "other_tower": (("upgrade", "other_tower", "in_fast"), "an upgrade of another tower after an upgrade (select + "
                                                           "upgrade, commit to commit)"),
    "distinct": (("pairs", "all_distinct", "in_fast"), "any input to an input of another kind (commit to commit)"),
}


def _at(data: Mapping[str, Any], path: Sequence[str]) -> Any:
    cur: Any = data
    for k in path:
        cur = cur.get(k) if isinstance(cur, Mapping) else None
    return cur


def executor_tables(data: Mapping[str, Any]) -> dict[str, Any]:
    """The tables ``screen.actuator.HumanGaps`` samples: the named measured rows (:data:`EXECUTOR_SOURCES`) and every
    ``pairs`` row's fast part as ``pair:A->B``."""
    out: dict[str, Any] = {}
    for kind, (path, what) in EXECUTOR_SOURCES.items():
        row = _at(data, path)
        if row and row.get("q"):
            out[kind] = {"q": row["q"], "n": row["n"], "source": ".".join(path), "what": what}
    for k, v in (data.get("pairs") or {}).items():
        row = (v or {}).get("in_fast")
        share = ((v or {}).get("fast") or {}).get("share") or 0.0
        # a fast "mode" holding under PAIR_MIN_FAST_SHARE of the pair's gaps is same-tick hotkey pairs (Upgrade ->
        # Sell: 47 of 1285 gaps, all 1-2 ticks), not the hand: such a pair samples the pooled ``distinct`` table
        if k != "all_distinct" and row and row.get("q") and row["n"] >= PAIR_MIN_N and share >= PAIR_MIN_FAST_SHARE:
            out[f"pair:{k}"] = {"q": row["q"], "n": row["n"], "source": f"pairs.{k}.in_fast",
                                "what": "commit to commit, fast mode"}
    sc = data.get("placement_scatter")
    if sc:
        out["place_jitter"] = {c: {"sigma": sc[c]["sigma"], "radial_p50": sc[c]["radial_p50"],
                                   "radial_p90": sc[c]["radial_p90"], "radial_p95": sc[c]["radial_p95"],
                                   "pairs": sc[c]["pairs"]} for c in ("small", "big")}
        out["place_jitter"]["big_footprint"] = sc["big_footprint"]
        out["place_jitter"]["source"] = "placement_scatter"
    return out


def _tower_size(gd: Any) -> Callable[[str], float | None]:
    from bloonsim.engine.placement import footprint_of

    cache: dict[str, float | None] = {}

    def size(t: str) -> float | None:
        if t not in cache:
            try:
                fp = footprint_of(gd, t)
                cache[t] = 2.0 * float(fp.radius) if fp.use_radius else max(float(fp.w), float(fp.h))
            except Exception:  # noqa: BLE001 - a tower the data does not know: small
                cache[t] = None
        return cache[t]

    return size


def build(recs: Iterable[Mapping[str, Any]],
          inputs_of: Callable[[str], Sequence[Mapping[str, Any]] | None] = lambda m: None, *,
          rooms: str = "pro", source: str = "", size_of: Callable[[str], float | None] | None = None
          ) -> dict[str, Any]:
    """The timing tables (a JSON-able dict) of the pro-room records of ``recs``."""
    from bloonsim.trace.propos import select_records

    sel, _ = select_records(list(recs), rooms)
    groups: dict[str, int] = defaultdict(int)
    for r in sel:
        groups[DT.group_of(r)] += 1
    rt = reaction_times(sel)
    data = {
        "meta": {"schema": SCHEMA, "version": VERSION, "source": source, "rooms": rooms, "matches": len(sel),
                 "groups": dict(sorted(groups.items())), "units": "seconds (ticks / 60) unless a key says px",
                 "quantiles": "numpy linear interpolation (dataset_tables.quantiles): p10 p25 p50 p75 p90 mean n; "
                              "version 2 rows: p5 .. p95 and q = the grid p5 .. p95 every 5 points",
                 "keys": _KEYS, "tool": "tools/timing_tables.py",
                 "doc": "docs/strategy/results/pro_timing_2026-11-01.md",
                 "executor_sources": {k: {"source": ".".join(p), "what": w} for k, (p, w) in EXECUTOR_SOURCES.items()},
                 "ticks_per_s": TICKS_PER_S},
        "spend_gaps_in_rush": spend_gaps(sel),
        "place_to_first_upgrade": place_to_upgrade(sel),
        "eco_sends": eco_send_gaps(sel),
        "aim": aim_changes(sel, inputs_of),
        "send_bursts": send_bursts(sel),
        "placement": placement_gaps(sel),
        "upgrade": upgrade_gaps(sel),
        "pairs": pair_gaps(sel),
        "reaction": rt["reaction"],
        "powers": rt["powers"],
        "rate_caps": rate_caps(sel),
    }
    if size_of is not None:
        data["placement_scatter"] = placement_scatter(sel, size_of)
    data["executor"] = executor_tables(data)
    return data


def main(argv: Sequence[str] | None = None) -> int:
    from bloonsim.trace import dataset as DS

    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dataset", default=None, help="dataset directory (default: game_data/datasets/real_matches)")
    ap.add_argument("--out", default=str(OUT_FILE))
    a = ap.parse_args(argv)
    ds = Path(a.dataset).expanduser().resolve() if a.dataset else DS.default_dataset_dir()

    def inputs_of(mid: str) -> list[dict[str, Any]] | None:
        f = ds / DS.INPUTS_DIR / f"{mid}.json"
        return json.loads(f.read_text(encoding="utf-8")).get("actions") if f.is_file() else None

    from bloonsim.data.gamedata import load_game_data

    data = build(DS.load_matches(ds), inputs_of, source=ds.name, size_of=_tower_size(load_game_data()))
    Path(a.out).write_text(json.dumps(data, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {a.out}: {data['meta']['matches']} matches")
    print(json.dumps(summary(data), indent=1))
    return 0


def summary(data: Mapping[str, Any]) -> dict[str, Any]:
    """The version 2 tables as p10 / p50 / p90 (s) and n, one line each (the report's tables)."""
    def row(r: Any) -> Any:
        if not isinstance(r, Mapping) or "n" not in r:
            return None
        return {k: r.get(k) for k in ("n", "p5", "p10", "p50", "p90", "p95") if k in r}

    out: dict[str, Any] = {}
    sb = data["send_bursts"]
    out["sends.same_set"] = row(sb["same_set"]["all"])
    out.update({f"sends.same_set.{k}": row(v) for k, v in sb["same_set"]["classes"].items()})
    out["sends.fast"] = sb["fast"]
    out["sends.switch"] = row(sb["switch"])
    out["sends.run_length"] = row(sb["run_length"])
    out["sends.nine_sends_s"] = row(sb["nine_sends_s"])
    out["sends.max_in_5s"] = row(sb["max_in_5s"])
    out["sends.max_in_5s_over_20_share"] = sb["max_in_5s_over_20_share"]
    out.update({f"rate_caps.{k}": v for k, v in (data.get("rate_caps") or {}).items() if isinstance(v, Mapping)})
    for sec in ("placement", "upgrade"):
        for k, v in data[sec].items():
            if isinstance(v, Mapping) and "all" in v:
                out[f"{sec}.{k}.all"] = row(v["all"])
                out[f"{sec}.{k}.in_fast"] = row(v["in_fast"])
                out[f"{sec}.{k}.cutoff_s"] = (v.get("fast") or {}).get("cutoff_s")
    for k, v in data["pairs"].items():
        out[f"pairs.{k}"] = {"all": row(v["all"]), "in_fast": row(v["in_fast"]),
                             "cutoff_s": (v.get("fast") or {}).get("cutoff_s")}
    for sec in ("reaction",):
        for kk in ("first_input", "first_spend"):
            d = data[sec][kk]
            out[f"{sec}.{kk}.all"] = {**(row(d["all"]) or {}), "answered": d["all"].get("answered")}
            out.update({f"{sec}.{kk}.{c}": {**(row(v) or {}), "answered": v.get("answered")}
                        for c, v in d["classes"].items()})
    p = data["powers"]
    out["powers.all"] = {**(row(p["all"]) or {}), "power_share": p["all"].get("power_share")}
    out.update({f"powers.{c}": {**(row(v) or {}), "power_share": v.get("power_share")} for c, v in p["classes"].items()})
    out["powers.before_first_tower_action"] = p.get("before_first_tower_action")
    if "placement_scatter" in data:
        out["placement_scatter"] = {k: v for k, v in data["placement_scatter"].items() if k not in ("small", "big")}
        for c in ("small", "big"):
            out[f"placement_scatter.{c}"] = {k: v for k, v in data["placement_scatter"][c].items() if k != "g"}
    return out


if __name__ == "__main__":
    raise SystemExit(main())
