"""Build ``bloonsim/decision_core/spike_points.json``: the pros' recorded Red Hot Spikes points of rounds 1-2, per map
and side (B3 of ``docs/league/ROUND1_READING.md`` §7: the first spike rows the DefenceLab forks).

    python3 -I "<main>/tools/venv_run.py" "<worktree>" tools/build_spike_points.py [--dataset DIR] [--rounds 2]
        [--rooms ZOMG ...]   (default ZOMG only: the records whose room.name is exactly "ZOMG"; --rooms alone: all)

Source: the league's records dataset (``league.paths.records_dir()``, the pro replays), every record's
``ActivatePower TrackPower_RedHotSpikes`` with a position in rounds 1..``--rounds``. Each point is written on its own
side and mirrored to the other (``maps_ai.probook.mirror_point``: same route kind, fraction, offset), then points within
``MERGE_PX`` of each other on one side are merged (mean position, counts summed). Per side the clusters are ordered
by the winners' uses first (``won``), then all uses, then the earliest round; only points the engine's track-power
placement test accepts are kept (a mask with no path pixel, e.g. shipyard, keeps none).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

RHS = "TrackPower_RedHotSpikes"
MERGE_PX = 6.0
OUT = Path(__file__).resolve().parents[1] / "bloonsim" / "decision_core" / "spike_points.json"
#: the owner's rule (2026-11-13): only ZOMG-arena room matches are reference (``room.name`` exactly "ZOMG")
ROOMS = ("ZOMG",)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dataset", default=None, help="records dataset folder (default: the league's records dataset)")
    ap.add_argument("--rounds", type=int, default=2)
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--rooms", nargs="*", default=list(ROOMS),
                    help="only records whose room.name is exactly one of these (default: ZOMG; none given: every room)")
    a = ap.parse_args(argv)
    rooms = tuple(str(r) for r in a.rooms or ())

    from bloonsim.data.gamedata import load_game_data
    from bloonsim.league import paths
    from bloonsim.maps_ai.probook import GameGeometry, mirror_point, route_coords
    from bloonsim.opponent.instant import track_planner
    from bloonsim.players.pro import load_records

    ds = Path(a.dataset) if a.dataset else paths.records_dir()
    if ds is None or not (ds / "matches.jsonl").is_file():
        print(f"build_spike_points: no records dataset ({ds})", file=sys.stderr)
        return 2
    recs = load_records(str(ds))
    gd = load_game_data()
    geo = GameGeometry(gd)
    raw: dict[str, dict[str, list[dict]]] = {}
    n_uses = 0
    used = 0
    for mid, rec in sorted(recs.items()):
        if rooms and str((rec.get("room") or {}).get("name") or "") not in rooms:
            continue
        used += 1
        m = str(rec.get("map") or "")
        players = rec.get("players") or []
        if not m or len(players) < 2:
            continue
        try:
            gd.map(m)
        except Exception:  # noqa: BLE001 - a map the data does not hold
            continue
        winner = (rec.get("result") or {}).get("winner")
        for act in rec.get("actions") or ():
            if act.get("type") != "ActivatePower" or act.get("power") != RHS:
                continue
            r = int(act.get("r") or 0)
            if not 1 <= r <= int(a.rounds) or act.get("x") is None or act.get("y") is None:
                continue
            p = int(act.get("p", -1))
            if p not in (0, 1):
                continue
            src = str(players[p].get("side") or "")
            if src not in ("left", "right"):
                continue
            n_uses += 1
            won = winner is not None and int(winner) == p
            x, y = float(act["x"]), float(act["y"])
            row = {"r": r, "won": bool(won), "src": f"{mid}/{p}"}
            raw.setdefault(m, {}).setdefault(src, []).append(dict(row, x=x, y=y, mirrored=False))
            dst = "right" if src == "left" else "left"
            try:
                rc = route_coords(geo.routes(m, src), x, y)
                q = None if rc is None else mirror_point(geo, m, src, m, dst, rc)
            except Exception:  # noqa: BLE001 - no mirror for this point
                q = None
            if q is not None:
                raw[m].setdefault(dst, []).append(dict(row, x=float(q[0]), y=float(q[1]), mirrored=True))
    out_maps: dict[str, dict[str, list[dict]]] = {}
    kept = 0
    for m, sides in sorted(raw.items()):
        for side, pts in sorted(sides.items()):
            pl = track_planner(gd, m, side, RHS)
            if pl is None:
                continue
            geom = pl[0]
            clusters: list[dict] = []
            for pt in sorted(pts, key=lambda q: (not q["won"], q["r"], q["src"])):
                if not geom.on_path(pt["x"], pt["y"]):
                    continue
                c = next((c for c in clusters if (c["x"] - pt["x"]) ** 2 + (c["y"] - pt["y"]) ** 2
                          <= MERGE_PX * MERGE_PX), None)
                if c is None:
                    clusters.append({"x": pt["x"], "y": pt["y"], "n": 1, "won": int(pt["won"]), "r": pt["r"],
                                     "mirrored": int(pt["mirrored"]), "src": [pt["src"]], "_sx": pt["x"],
                                     "_sy": pt["y"]})
                else:
                    c["n"] += 1
                    c["won"] += int(pt["won"])
                    c["r"] = min(c["r"], pt["r"])
                    c["mirrored"] += int(pt["mirrored"])
                    c["src"].append(pt["src"])
                    c["_sx"] += pt["x"]
                    c["_sy"] += pt["y"]
            rows = []
            for c in clusters:
                x, y = c["_sx"] / c["n"], c["_sy"] / c["n"]
                if not geom.on_path(x, y):
                    x, y = c["x"], c["y"]
                rows.append({"x": round(x, 2), "y": round(y, 2), "n": c["n"], "won": c["won"], "r": c["r"],
                             "mirrored": c["mirrored"], "src": sorted(c["src"])[:6]})
            rows.sort(key=lambda q: (-q["won"], -q["n"], q["r"], q["x"], q["y"]))
            if rows:
                out_maps.setdefault(m, {})[side] = rows
                kept += len(rows)
    doc = {"schema": "spike_points/1", "dataset": str(ds.name), "rounds": int(a.rounds), "merge_px": MERGE_PX,
           "uses": n_uses, "rooms": list(rooms), "records": used, "maps": out_maps}
    Path(a.out).write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"build_spike_points: rooms {list(rooms) or 'all'}: {n_uses} spike uses in rounds 1-{a.rounds} from {used} "
          f"of {len(recs)} records -> {kept} points on {len(out_maps)} maps -> {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
