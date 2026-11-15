"""A CHECK only (the owner 2026-11-13: the bot reads no table of stored moves; ``spike_points.json`` is never read by
the bot): ``--check`` reports whether the bot's generated spike rows come within a tolerance of the pros' spike
points. Without it: build ``bloonsim/decision_core/spike_points.json``, the pros' recorded Red Hot Spikes points of
rounds 1-2, per map
and side (B3 of ``archive/docs/ROUND1_READING.md`` §7: the first spike rows the DefenceLab forks).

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
from typing import Any

RHS = "TrackPower_RedHotSpikes"
MERGE_PX = 6.0
OUT = Path(__file__).resolve().parents[1] / "bloonsim" / "decision_core" / "spike_points.json"
#: the owner's rule (2026-11-13): only ZOMG-arena room matches are reference (``room.name`` exactly "ZOMG")
ROOMS = ("ZOMG",)


def check(a: Any, rooms: tuple) -> int:
    """CHECK of the bot's spike-row generator (``decision_core.opening.spike_spots``: the route fractions of every
    natural lane plus the sent lane's row, no pro table) against the pros: per round-1/2 Red Hot Spikes use of a seat
    of the rooms, the generated rows on that seat's field at the start of round 1 (the default RuleCoreV2's
    ``spike_rows_max``, no jitter) and whether one lies within ``--tol`` px. A miss is a generator defect."""
    import math

    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision_core.opening import spike_spots
    from bloonsim.decision_core.rules import RuleCoreV2
    from bloonsim.league import paths
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.players.pro import load_records

    from bloonsim.trace.dataset_tables import modified_client

    ds = Path(a.dataset) if a.dataset else paths.records_dir()
    # [modified-client] a modified client's record is never pro data (dataset_tables.modified_client)
    recs = {m: r for m, r in load_records(str(ds)).items() if not modified_client(r)}
    gd = load_game_data()
    nrows = int(RuleCoreV2().spike_rows_max)
    cache: dict[tuple, list] = {}
    n = hit = errs = 0
    miss: dict[str, list[int]] = {}
    for mid, rec in sorted(recs.items()):
        if rooms and str((rec.get("room") or {}).get("name") or "") not in rooms:
            continue
        pl = rec.get("players") or []
        if not rec.get("map") or len(pl) < 2:
            continue
        for act in rec.get("actions") or ():
            if act.get("type") != "ActivatePower" or act.get("power") != RHS or act.get("x") is None:
                continue
            if not 1 <= int(act.get("r") or 0) <= int(a.rounds):
                continue
            p = int(act.get("p", -1))
            if p not in (0, 1):
                continue
            sides = tuple(str(pl[i].get("side") or ("left", "right")[i]) for i in (0, 1))
            key = (str(rec["map"]), sides[p])
            if key not in cache:
                try:
                    lo = tuple(Loadout(tuple(str(t) for t in pl[i].get("towers") or ())[:3]) for i in (0, 1))
                    m = Match.new(MatchConfig(map_name=key[0], seed=1, loadouts=lo, map_sides=sides,
                                              data_fingerprint=gd.fingerprint), gd)
                    while int(m.state.round.current or 0) < 1 and m.state.tick < 3000:
                        m.step()
                    cache[key] = spike_spots(m.state, p, gd, nrows)
                except Exception:  # noqa: BLE001 - this field cannot be set up (counted)
                    cache[key] = None
            rows = cache[key]
            if rows is None:
                errs += 1
                continue
            n += 1
            mm = miss.setdefault(key[0], [0, 0])
            mm[0] += 1
            d = min((math.hypot(float(x) - float(act["x"]), float(y) - float(act["y"])) for x, y, _s in rows),
                    default=math.inf)
            if d <= float(a.tol):
                hit += 1
            else:
                mm[1] += 1
    print(f"spike generator check, rooms {list(rooms) or 'all'}: {n} pro spike uses in rounds 1-{a.rounds} "
          f"({errs} not set up); a generated row within {a.tol:g} px: {hit} / {n}")
    for m, (k, x) in sorted(miss.items()):
        if x:
            print(f"  miss {m}: {x} of {k}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dataset", default=None, help="records dataset folder (default: the league's records dataset)")
    ap.add_argument("--rounds", type=int, default=2)
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--rooms", nargs="*", default=list(ROOMS),
                    help="only records whose room.name is exactly one of these (default: ZOMG; none given: every room)")
    ap.add_argument("--check", action="store_true",
                    help="no build: per pro spike use, whether a generated spike row lies within --tol px")
    ap.add_argument("--tol", type=float, default=12.0)
    a = ap.parse_args(argv)
    rooms = tuple(str(r) for r in a.rooms or ())
    if a.check:
        return check(a, rooms)

    from bloonsim.data.gamedata import load_game_data
    from bloonsim.league import paths
    from bloonsim.maps_ai.probook import GameGeometry, mirror_point, route_coords
    from bloonsim.opponent.instant import track_planner
    from bloonsim.players.pro import load_records

    ds = Path(a.dataset) if a.dataset else paths.records_dir()
    if ds is None or not (ds / "matches.jsonl").is_file():
        print(f"build_spike_points: no records dataset ({ds})", file=sys.stderr)
        return 2
    from bloonsim.trace.dataset_tables import modified_client

    # [modified-client] a modified client's record is never pro data (dataset_tables.modified_client)
    recs = {m: r for m, r in load_records(str(ds)).items() if not modified_client(r)}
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
