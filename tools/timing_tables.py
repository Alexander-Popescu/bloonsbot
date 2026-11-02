"""Pro timing tables for the live bot's human-timing layer (``docs/live/ACCOUNT_SAFETY_2026-11-01.md`` §4.1;
results: ``docs/strategy/results/pro_timing_2026-11-01.md``).

From the real-match dataset only (the pro rooms of ``propos.select_records``, the records the reaction model
``bloonsim/decision/humanreact.py`` is fitted on), in seconds (record ticks / :data:`TICKS_PER_S`):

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

    python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/timing_tables.py [--dataset DIR] [--out FILE]

Every quantile row is ``dataset_tables.quantiles`` (numpy linear interpolation): p10 / p25 / p50 / p75 / p90, mean
and n. The keys are described in the output's ``meta.keys``.
"""

from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from bloonsim.decision.humanreact import SPEND_TYPES, _defensive_power
from bloonsim.trace import dataset_tables as DT

SCHEMA = "bloonsim-human-timing"
VERSION = 1
OUT_FILE = Path(__file__).resolve().parents[1] / "bloonsim" / "decision" / "human_timing.json"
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
}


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


def build(recs: Iterable[Mapping[str, Any]],
          inputs_of: Callable[[str], Sequence[Mapping[str, Any]] | None] = lambda m: None, *,
          rooms: str = "pro", source: str = "") -> dict[str, Any]:
    """The timing tables (a JSON-able dict) of the pro-room records of ``recs``."""
    from bloonsim.trace.propos import select_records

    sel, _ = select_records(list(recs), rooms)
    groups: dict[str, int] = defaultdict(int)
    for r in sel:
        groups[DT.group_of(r)] += 1
    return {
        "meta": {"schema": SCHEMA, "version": VERSION, "source": source, "rooms": rooms, "matches": len(sel),
                 "groups": dict(sorted(groups.items())), "units": "seconds (ticks / 60) unless a key says px",
                 "quantiles": "numpy linear interpolation (dataset_tables.quantiles): p10 p25 p50 p75 p90 mean n",
                 "keys": _KEYS, "tool": "tools/timing_tables.py",
                 "doc": "docs/strategy/results/pro_timing_2026-11-01.md"},
        "spend_gaps_in_rush": spend_gaps(sel),
        "place_to_first_upgrade": place_to_upgrade(sel),
        "eco_sends": eco_send_gaps(sel),
        "aim": aim_changes(sel, inputs_of),
    }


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

    data = build(DS.load_matches(ds), inputs_of, source=ds.name)
    Path(a.out).write_text(json.dumps(data, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {a.out}: {data['meta']['matches']} matches")
    print(json.dumps({k: v for k, v in data.items() if k != "meta"}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
