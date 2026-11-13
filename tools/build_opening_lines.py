"""Build ``bloonsim/decision_core/opening_lines.json``: the pros' openings per map (B1 of
``docs/league/ROUND1_READING.md`` §7, the coordinator's decisions of 2026-11-13): every pro seat's first three
purchases of the pre-game and round 1 as an ordered list of steps (no ticks, no spots), deduplicated, the winners'
lines first, then the most frequent.

    python3 -I "<main>/tools/venv_run.py" "<worktree>" tools/build_opening_lines.py [--dataset DIR] [--steps 3]
        [--rooms ZOMG ...]   (default ZOMG only: the records whose room.name is exactly "ZOMG"; --rooms alone: all)

A step is ``[kind, tower, nth, path, tier]``: ``["place", T, k, 0, 0]`` = the k-th tower of type T placed;
``["upgrade", T, k, p, t]`` = the k-th tower of type T reaches tier t on path p. Only towers of the seat's own loadout
count (the MonkeyFarmer, which every seat has outside its loadout, is left out). Source: the league's records dataset
(``league.paths.records_dir()``, the pro replays).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "bloonsim" / "decision_core" / "opening_lines.json"
#: the owner's rule (2026-11-13): only ZOMG-arena room matches are reference (``room.name`` exactly "ZOMG")
ROOMS = ("ZOMG",)


def room_name(rec: dict) -> str:
    return str((rec.get("room") or {}).get("name") or "")


def seat_line(rec: dict, p: int, n_steps: int) -> list[list]:
    players = rec.get("players") or []
    own = {str(t) for t in (players[p].get("towers") or [])}
    ords: dict[int, tuple[str, int]] = {}  # record tower ordinal -> (type, k-th of its type)
    per_type: dict[str, int] = {}
    out: list[list] = []
    for a in rec.get("actions") or ():
        if int(a.get("p", -1)) != p or int(a.get("r", 99)) > 1:
            continue
        typ = str(a.get("tower_type") or "")
        if a.get("type") == "PlaceTower":
            if typ not in own:
                continue
            per_type[typ] = per_type.get(typ, 0) + 1
            if a.get("tower") is not None:
                ords[int(a["tower"])] = (typ, per_type[typ])
            out.append(["place", typ, per_type[typ], 0, 0])
        elif a.get("type") == "UpgradeTower":
            key = ords.get(int(a.get("tower", -1)))
            if key is None or key[0] not in own:
                continue
            out.append(["upgrade", key[0], int(key[1]), int(a.get("path", 0)), int(a.get("tier", 1))])
        if len(out) >= n_steps:
            break
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dataset", default=None)
    ap.add_argument("--steps", type=int, default=3)
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--rooms", nargs="*", default=list(ROOMS),
                    help="only records whose room.name is exactly one of these (default: ZOMG; none given: every room)")
    a = ap.parse_args(argv)
    rooms = tuple(str(r) for r in a.rooms or ())

    from bloonsim.league import paths
    from bloonsim.players.pro import load_records

    ds = Path(a.dataset) if a.dataset else paths.records_dir()
    if ds is None or not (ds / "matches.jsonl").is_file():
        print(f"build_opening_lines: no records dataset ({ds})", file=sys.stderr)
        return 2
    recs = load_records(str(ds))
    by_map: dict[str, dict[tuple, dict]] = {}
    seats = 0
    used = 0
    for mid, rec in sorted(recs.items()):
        if rooms and room_name(rec) not in rooms:
            continue
        used += 1
        m = str(rec.get("map") or "")
        if not m or len(rec.get("players") or []) < 2:
            continue
        winner = (rec.get("result") or {}).get("winner")
        for p in (0, 1):
            line = seat_line(rec, p, int(a.steps))
            if not line:
                continue
            seats += 1
            k = tuple(tuple(s) for s in line)
            row = by_map.setdefault(m, {}).setdefault(k, {"steps": line, "n": 0, "won": 0, "src": []})
            row["n"] += 1
            row["won"] += int(winner is not None and int(winner) == p)
            row["src"].append(f"{mid}/{p}")
    out = {}
    for m, rows in sorted(by_map.items()):
        lst = sorted(rows.values(), key=lambda r: (-r["won"], -r["n"], json.dumps(r["steps"])))
        out[m] = [dict(r, src=sorted(r["src"])[:6]) for r in lst]
    doc = {"schema": "opening_lines/1", "dataset": str(ds.name), "steps": int(a.steps), "seats": seats,
           "rooms": list(rooms), "records": used, "maps": out}
    Path(a.out).write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"build_opening_lines: rooms {list(rooms) or 'all'}: {seats} seats of {used} of {len(recs)} records -> "
          f"{sum(len(v) for v in out.values())} lines on {len(out)} maps -> {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
