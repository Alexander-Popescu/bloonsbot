"""Cross-check captured Battles TV replay files against the real-match dataset built from the recorder's traces.

The dylib's ``replay`` feature (docs/live/REPLAY_DUMP_2026-10-29.md) writes every replay file the client downloads to
``game_data/traces/replays/<matchID>.btdbreplay`` (+ ``.meta.json``). When the same match was also played back and
traced, ``game_data/datasets/real_matches`` holds a record for it (``bloonsim.trace.dataset``). The replay file is the
match's input stream (both players' messages, ``bloonsim.replay.mapping``); the record's ``actions`` were derived from
the traced engine state. This tool pairs the two and checks that they tell the same story:

* pairing: the record with the same map (letters and digits, case-insensitive) and the same two player names; the
  replay's client c is the record's slot whose name equals client c's name (SendingPlayerInfo, else the sidecar). Several
  candidates (a rematch on the same map): the one that agrees best is kept and the count is reported.
* counts per kind per player: PlaceTower, UpgradeTower, SellTower, SendBloons, ActivatePower, SetTargeting, UseAbility,
  TowerCommand. Only the first four decide (``CORE_KINDS``): they are discrete commands both sides see once each. The
  others are shown for information (targeting / ability / power / tower-command derivation from traces has known
  granularity differences: per-drag commands, tracker-only powers, subsampled abilities).
* time alignment, PlaceTower and SendBloons: the two clocks start at different moments, so per player a first offset
  is the (record tick - replay tick) most same-key pairs agree with (key = tower type / bloon set); around it the
  replay's and the record's actions of each key are paired in order by an edit-distance alignment (a pair costs its
  residual in ticks, an unpaired action costs --tick-tol), so one missing action leaves one action unpaired instead
  of shifting every later pair. The reported offset is the median of the paired deltas and every pair's residual is
  its difference from it.
* the record's end: a trace stops where the playback stopped, so replay actions whose tick + the player's offset
  lies after the record's last tick are not counted ("after end" column).
* ``compare_records``: the same check between a dataset record built from a replay file (``bloonsim.replay.record``)
  and the trace record of the same match.

Tolerances (defaults; the first run on real dumps may tune them, the report says what it saw):

  --count-tol 0        a core kind's count may differ by at most this many per player
  --tick-tol 30        a paired action's residual may exceed 30 ticks (0.5 s), or an action may stay unpaired beyond
                       what the count difference explains ...
  --outlier-share 0.05 ... for at most 5 % of a player's timed actions (network jitter between the sender's clock and
                       the spectator's playback moves single actions; a wrong pairing or a wrong clock moves many)

Ticks: the replay's ``tick`` (``--tick-base net_tick``, the sender's match clock from its GT messages, default) or
``spectate`` (the recording clock relative to the start offset); the record's ``tick`` is the trace frame tick.

Usage:
  PYTHONHASHSEED=0 python3 tools/venv_run.py <repo> tools/replay/crosscheck.py [DUMP ...] [--dumps-dir DIR] [--dataset DIR]
      [--tick-base net_tick|spectate] [--count-tol N] [--tick-tol T] [--outlier-share F] [--json]

Exit code: 0 every paired dump agrees; 1 a paired dump disagrees beyond the tolerance, or a dump does not parse;
2 nothing to compare (no dumps, or no dump has a dataset record with its map and player names).
"""

from __future__ import annotations

import argparse
import json
import math
import re
import statistics
import sys
from pathlib import Path
from typing import Any, Iterable, Sequence

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[2]))  # repo (worktree) root for `import bloonsim`

from bloonsim.replay.parser import ParsedReplay, iter_dumps, load_replay  # noqa: E402

KINDS = ("PlaceTower", "UpgradeTower", "SellTower", "SendBloons", "ActivatePower", "SetTargeting", "UseAbility",
         "TowerCommand")
#: the kinds whose counts decide the verdict
CORE_KINDS = ("PlaceTower", "UpgradeTower", "SellTower", "SendBloons")
#: the kinds whose times are aligned (keyed by tower type / bloon set)
TIMED_KINDS = ("PlaceTower", "SendBloons")
COUNT_TOL = 0
TICK_TOL = 30
OUTLIER_SHARE = 0.05


def norm(s: Any) -> str:
    return re.sub(r"[^0-9a-z]", "", str(s or "").lower())


def replay_names(rep: ParsedReplay) -> list[str | None]:
    """Client 0 / 1 names: SendingPlayerInfo (per client stream), filled from the sidecar by the parser."""
    return [p.name for p in rep.metadata.players[:2]]


def slot_mapping(rep_names: Sequence[str | None], rec: dict[str, Any]) -> dict[int, int] | None:
    """client -> record slot when the record's two player names are the replay's two names; else None."""
    rec_names = {int(p.get("slot", i)): norm(p.get("name")) for i, p in enumerate(rec.get("players") or [])}
    want = [norm(n) for n in rep_names]
    if len(rec_names) != 2 or not all(want) or sorted(want) != sorted(rec_names.values()):
        return None
    if want[0] == want[1]:
        return {0: 0, 1: 1}
    return {c: next(s for s, n in rec_names.items() if n == want[c]) for c in (0, 1)}


def candidates(rep: ParsedReplay, records: Iterable[dict[str, Any]]) -> list[tuple[dict[str, Any], dict[int, int]]]:
    m = norm(rep.metadata.map)
    names = replay_names(rep)
    out = []
    for rec in records:
        if not m or norm(rec.get("map")) != m:
            continue
        mp = slot_mapping(names, rec)
        if mp is not None:
            out.append((rec, mp))
    return out


def _key(typ: str, d: dict[str, Any]) -> Any:
    if typ == "PlaceTower":
        return d.get("tower")
    if typ == "SendBloons":
        return d.get("bloonset")
    return None


def replay_rows(rep: ParsedReplay, mapping: dict[int, int]) -> list[dict[str, Any]]:
    """The replay's actions as {p (record slot), type, tick, key, x, y}."""
    rows = []
    for a in rep.actions:
        if a.player not in mapping:
            continue
        typ = type(a.action).__name__
        act = a.action
        d = {"tower": getattr(act, "tower", None), "bloonset": getattr(act, "bloonset", None)}
        rows.append({"p": mapping[a.player], "type": typ, "tick": int(a.tick), "key": _key(typ, d),
                     "x": getattr(act, "x", None), "y": getattr(act, "y", None)})
    return rows


def record_rows(rec: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for e in rec.get("actions") or []:
        typ = e.get("type")
        d = {"tower": e.get("tower_type"), "bloonset": e.get("bloonset")}
        rows.append({"p": int(e.get("p", -1)), "type": typ, "tick": int(e.get("tick", 0)), "key": _key(typ, d),
                     "x": e.get("x"), "y": e.get("y")})
    return rows


def _mode_offset(deltas: Sequence[int], tol: int) -> int | None:
    """The offset most deltas agree with: the delta with the most other deltas within +-tol of it (ties: median)."""
    if not deltas:
        return None
    s = sorted(deltas)
    best, best_n, lo, hi = [], -1, 0, 0
    for i, d in enumerate(s):
        while s[lo] < d - tol:
            lo += 1
        while hi < len(s) and s[hi] <= d + tol:
            hi += 1
        n = hi - lo
        if n > best_n:
            best, best_n = [d], n
        elif n == best_n:
            best.append(d)
    return int(round(statistics.median(best)))


def align(ra: Sequence[dict[str, Any]], da: Sequence[dict[str, Any]], offset: int,
          gap: int) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Order-preserving pairing of two tick-sorted lists (an edit distance): a pair costs |record - offset - replay|
    ticks, leaving an action unpaired costs ``gap``; pairs further apart than 20 gaps are never made. A missing action
    on one side then leaves one action unpaired instead of shifting every later pair."""
    n, m = len(ra), len(da)
    far = 20 * gap
    inf = float("inf")
    cost = [[inf] * (m + 1) for _ in range(n + 1)]
    step = [[0] * (m + 1) for _ in range(n + 1)]
    cost[0][0] = 0.0
    for i in range(n + 1):
        for j in range(m + 1):
            c = cost[i][j]
            if c == inf:
                continue
            if i < n and c + gap < cost[i + 1][j]:
                cost[i + 1][j], step[i + 1][j] = c + gap, 1
            if j < m and c + gap < cost[i][j + 1]:
                cost[i][j + 1], step[i][j + 1] = c + gap, 2
            if i < n and j < m:
                r = abs(da[j]["tick"] - offset - ra[i]["tick"])
                if r <= far and c + r < cost[i + 1][j + 1]:
                    cost[i + 1][j + 1], step[i + 1][j + 1] = c + r, 3
    pairs = []
    i, j = n, m
    while i or j:
        s = step[i][j]
        if s == 3:
            pairs.append((ra[i - 1], da[j - 1]))
            i, j = i - 1, j - 1
        elif s == 1:
            i -= 1
        else:
            j -= 1
    return pairs[::-1]


def _p95(xs: Sequence[float]) -> float:
    if not xs:
        return 0.0
    s = sorted(xs)
    return float(s[min(len(s) - 1, math.ceil(0.95 * len(s)) - 1)])


def _pairing(groups: Sequence[tuple[str, list, list]], offset0: int | None, tick_tol: int) -> tuple:
    """(pairs, unpaired, unpaired beyond the count difference, median offset, residuals, outliers) of the
    order-preserving pairing of every key group around ``offset0``."""
    pairs, unpaired, excess = [], 0, 0
    for k, ra, da in groups:
        got = align(ra, da, offset0, tick_tol) if offset0 is not None else []
        pairs += [(k, x, y) for x, y in got]
        left = len(ra) + len(da) - 2 * len(got)
        unpaired += left
        excess += left - abs(len(ra) - len(da))  # beyond what the count difference explains
    deltas = [y["tick"] - x["tick"] for _, x, y in pairs]
    offset = int(round(statistics.median(deltas))) if deltas else None
    res = [d - offset for d in deltas] if offset is not None else []
    return pairs, unpaired, excess, offset, res, sum(1 for v in res if abs(v) > tick_tol)


def compare(rep: ParsedReplay, rec: dict[str, Any], mapping: dict[int, int], *, count_tol: int = COUNT_TOL,
            tick_tol: int = TICK_TOL, outlier_share: float = OUTLIER_SHARE) -> dict[str, Any]:
    """One replay vs one record: counts, per-player offset and residuals, the verdict and its reasons."""
    out = compare_rows(replay_rows(rep, mapping), record_rows(rec), (rec.get("ticks") or [None, None])[1],
                       count_tol=count_tol, tick_tol=tick_tol, outlier_share=outlier_share)
    return {"record": rec.get("match_id"), "map": rec.get("map"), "mapping": {str(c): s for c, s in mapping.items()},
            **out}


def name_mapping(a: dict[str, Any], b: dict[str, Any]) -> dict[int, int] | None:
    """slot of record ``a`` -> slot of record ``b`` by the players' names (:func:`slot_mapping`)."""
    names = [None, None]
    for i, p in enumerate(a.get("players") or []):
        s = int(p.get("slot", i))
        if s in (0, 1):
            names[s] = p.get("name")
    return slot_mapping(names, b)


def compare_records(replay_rec: dict[str, Any], rec: dict[str, Any], *, count_tol: int = COUNT_TOL,
                    tick_tol: int = TICK_TOL, outlier_share: float = OUTLIER_SHARE) -> dict[str, Any]:
    """A dataset record built from a replay file (``bloonsim.replay.record``) vs the trace record of the same match,
    with the same counts, offsets and tolerances as a replay file (slots paired by the players' names)."""
    mapping = name_mapping(replay_rec, rec)
    if mapping is None:
        return {"record": rec.get("match_id"), "ok": False, "problems": ["player names differ"], "counts": {},
                "timing": {}, "mapping": None}
    rr = [{**r, "p": mapping[r["p"]]} for r in record_rows(replay_rec) if r["p"] in mapping]
    out = compare_rows(rr, record_rows(rec), (rec.get("ticks") or [None, None])[1], count_tol=count_tol,
                       tick_tol=tick_tol, outlier_share=outlier_share)
    return {"record": rec.get("match_id"), "replay": replay_rec.get("match_id"), "map": rec.get("map"),
            "mapping": {str(c): s for c, s in mapping.items()}, **out}


def compare_rows(rr: list[dict[str, Any]], dr: list[dict[str, Any]], last_tick: int | None = None, *,
                 count_tol: int = COUNT_TOL, tick_tol: int = TICK_TOL,
                 outlier_share: float = OUTLIER_SHARE) -> dict[str, Any]:
    """Replay rows vs record rows ({p, type, tick, key, x, y}): the per-player offset and residuals first, then the
    counts per kind. ``last_tick``: the record's last recorded tick (a trace stops where the playback stopped): a
    replay action whose tick + the player's offset lies after it cannot be in the record and is not counted
    (``after_record_end``; DUCURTR: the ZOMG wave sent 9 ticks after the trace's last frame)."""
    counts: dict[str, dict[str, list[int]]] = {}
    problems: list[str] = []
    timing: dict[str, dict[str, Any]] = {}
    for s in (0, 1):
        groups = []
        for k in TIMED_KINDS:
            for key in sorted({r["key"] for r in rr + dr if r["p"] == s and r["type"] == k}, key=str):
                ra = sorted((r for r in rr if r["p"] == s and r["type"] == k and r["key"] == key), key=lambda r: r["tick"])
                da = sorted((r for r in dr if r["p"] == s and r["type"] == k and r["key"] == key), key=lambda r: r["tick"])
                groups.append((k, ra, da))
        # the clock offset most same-key action pairs agree with, then an order-preserving pairing around it. Two
        # windows for "agree" (+-tol and +-tol/2), the pairing with fewer misses kept: a key placed at a steady
        # rhythm (DUAHLFW: 28 Heli Pilots ~40 ticks apart) gives every k-th neighbour pair a delta k x 40 off, and a
        # +-30 window around a wrong delta can then hold as many deltas as the true one; on a long match the clocks
        # drift (DUCURTR) and the wide window finds the better centre
        all_deltas = [y["tick"] - x["tick"] for _, ra, da in groups for x in ra for y in da]
        tries = [_pairing(groups, _mode_offset(all_deltas, w), tick_tol) for w in (tick_tol, max(1, tick_tol // 2))]
        pairs, unpaired, excess, offset, res, outliers = min(tries, key=lambda t: (t[5] + t[2], t[1]))
        dist = [math.hypot(float(x["x"]) - float(y["x"]), float(x["y"]) - float(y["y"])) for k, x, y in pairs
                if k == "PlaceTower" and None not in (x["x"], x["y"], y["x"], y["y"])]
        n = max(sum(len(ra) for _, ra, _ in groups), sum(len(da) for _, _, da in groups))
        timing[str(s)] = {"pairs": len(pairs), "offset": offset, "max_abs": max((abs(v) for v in res), default=0),
                          "p95_abs": _p95([abs(v) for v in res]), "outliers": outliers, "unpaired": unpaired,
                          "unpaired_excess": excess, "place_max_dist": round(max(dist), 2) if dist else None}
        if n and outliers + excess > outlier_share * n:
            problems.append(f"slot {s}: of {n} timed actions {outliers} paired more than {tick_tol} ticks off the "
                            f"median offset {offset} and {excess} unpaired beyond the count difference")
    for s in (0, 1):
        counts[str(s)] = {}
        off = timing[str(s)]["offset"] or 0
        late = [r for r in rr if r["p"] == s and last_tick is not None and r["tick"] + off > last_tick]
        timing[str(s)]["after_record_end"] = len(late)
        for k in KINDS:
            a = sum(1 for r in rr if r["p"] == s and r["type"] == k) - sum(1 for r in late if r["type"] == k)
            b = sum(1 for r in dr if r["p"] == s and r["type"] == k)
            counts[str(s)][k] = [a, b]
            if k in CORE_KINDS and abs(a - b) > count_tol:
                problems.append(f"slot {s} {k}: replay {a} vs record {b}")
    return {"counts": counts, "timing": timing, "problems": problems, "ok": not problems}


def check_dump(path: Path, records: list[dict[str, Any]], *, tick_base: str = "net_tick", count_tol: int = COUNT_TOL,
               tick_tol: int = TICK_TOL, outlier_share: float = OUTLIER_SHARE) -> dict[str, Any]:
    """Parse one dump, pick its record (the best agreeing candidate), compare. ``status``: ok | mismatch | unmatched |
    parse_error."""
    out: dict[str, Any] = {"dump": str(path)}
    try:
        rep = load_replay(path, tick_base=tick_base)
    except Exception as e:  # a format change: report it, never crash the batch
        out.update(status="parse_error", error=f"{type(e).__name__}: {e}")
        return out
    m = rep.metadata
    out.update(map=m.map, players=replay_names(rep), match_id=m.match_id, replay_actions=len(rep.actions))
    cands = candidates(rep, records)
    out["candidates"] = len(cands)
    if not cands:
        out["status"] = "unmatched"
        return out
    reports = [compare(rep, rec, mp, count_tol=count_tol, tick_tol=tick_tol, outlier_share=outlier_share)
               for rec, mp in cands]
    best = min(reports, key=lambda r: (len(r["problems"]), sum(t["outliers"] for t in r["timing"].values())))
    out.update(best)
    out["status"] = "ok" if best["ok"] else "mismatch"
    return out


def format_report(r: dict[str, Any]) -> str:
    lines = [f"{Path(r['dump']).name}: {r['status'].upper()}"]
    if r["status"] == "parse_error":
        return "\n".join(lines + [f"  {r['error']}"])
    lines.append(f"  map {r.get('map')}  players {r.get('players')}  replay actions {r.get('replay_actions')}  "
                 f"candidate records {r.get('candidates')}")
    if r["status"] == "unmatched":
        lines.append("  no dataset record with this map and these two player names")
        return "\n".join(lines)
    lines.append(f"  record {r['record']}  client->slot {r['mapping']}")
    lines.append(f"  {'kind':<14}{'slot0 replay':>13}{'record':>8}{'slot1 replay':>14}{'record':>8}")
    for k in KINDS:
        c0, c1 = r["counts"]["0"][k], r["counts"]["1"][k]
        flag = "" if k in CORE_KINDS else "  (info)"
        mark = " *" if k in CORE_KINDS and (c0[0] != c0[1] or c1[0] != c1[1]) else ""
        lines.append(f"  {k:<14}{c0[0]:>13}{c0[1]:>8}{c1[0]:>14}{c1[1]:>8}{mark}{flag}")
    lines.append(f"  {'timing':<14}{'pairs':>7}{'offset':>8}{'max|res|':>10}{'p95':>6}{'>tol':>6}{'unpaired':>10}"
                 f"{'place dist':>12}{'after end':>11}")
    for s in ("0", "1"):
        t = r["timing"][s]
        lines.append(f"  slot {s:<9}{t['pairs']:>7}{str(t['offset']):>8}{t['max_abs']:>10}{t['p95_abs']:>6.0f}"
                     f"{t['outliers']:>6}{t['unpaired']:>10}{str(t['place_max_dist']):>12}"
                     f"{t.get('after_record_end', 0):>11}")
    for p in r["problems"]:
        lines.append(f"  MISMATCH {p}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    from bloonsim.trace.dataset import default_dataset_dir, default_traces_root, load_matches

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dumps", nargs="*", help="replay dump files (default: every *.btdbreplay under --dumps)")
    ap.add_argument("--dumps-dir", default=None, help="dump directory (default: game_data/traces/replays)")
    ap.add_argument("--dataset", default=None, help="dataset directory (default: game_data/datasets/real_matches)")
    ap.add_argument("--tick-base", choices=("net_tick", "spectate"), default="net_tick")
    ap.add_argument("--count-tol", type=int, default=COUNT_TOL)
    ap.add_argument("--tick-tol", type=int, default=TICK_TOL)
    ap.add_argument("--outlier-share", type=float, default=OUTLIER_SHARE)
    ap.add_argument("--json", action="store_true", help="print the reports as JSON instead of tables")
    a = ap.parse_args(argv)
    paths = [Path(p) for p in a.dumps] or list(iter_dumps(Path(a.dumps_dir) if a.dumps_dir
                                                           else default_traces_root() / "replays"))
    records = load_matches(Path(a.dataset) if a.dataset else default_dataset_dir())
    if not paths:
        print("no replay dumps to check")
        return 2
    reports = [check_dump(p, records, tick_base=a.tick_base, count_tol=a.count_tol, tick_tol=a.tick_tol,
                          outlier_share=a.outlier_share) for p in paths]
    if a.json:
        print(json.dumps(reports, indent=1))
    else:
        for r in reports:
            print(format_report(r))
        tally = {s: sum(r["status"] == s for r in reports) for s in ("ok", "mismatch", "unmatched", "parse_error")}
        print(f"{len(reports)} dump(s), {len(records)} dataset record(s): " + ", ".join(f"{k} {v}" for k, v in
                                                                                       tally.items()))
    if any(r["status"] in ("mismatch", "parse_error") for r in reports):
        return 1
    return 0 if any(r["status"] == "ok" for r in reports) else 2


if __name__ == "__main__":
    sys.exit(main())
