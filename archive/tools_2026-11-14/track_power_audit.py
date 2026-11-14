"""Audit of the track-power placement rule against the recorded pro placements.

  tools/track_power_audit.py [--dataset real_matches_v8] [--verbose] [--match ID]

1. PATH pixels (mask bit 1) per map side; the sides with none or few.
2. Every recorded ``ActivatePower`` of a placed power (``PlacementMode: Tower``: Red Hot Spikes and the other track
   powers) in the dataset's inputs: per map the mask bits under the point / under the PlacementRadius circle, the
   distance to the side's path node polylines, and whether ``match.powers.track_power_mask_ok`` (the simulator's
   rule without the overlap test) accepts it BEFORE (``UnknownsConfig.track_power_route_eps`` None: the mask test
   only) and AFTER (the default config).
3. Share of the side's centres (4 px grid) the rule accepts before / after, per map side.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np


def _seg_dist(px: float, py: float, pts: np.ndarray) -> float:
    a, b = pts[:-1], pts[1:]
    d = b - a
    ll = (d * d).sum(1)
    t = np.where(ll > 0, ((px - a[:, 0]) * d[:, 0] + (py - a[:, 1]) * d[:, 1]) / np.where(ll > 0, ll, 1), 0)
    t = np.clip(t, 0, 1)
    cx, cy = a[:, 0] + t * d[:, 0], a[:, 1] + t * d[:, 1]
    return float(np.sqrt((cx - px) ** 2 + (cy - py) ** 2).min())


def route_dist(mside, x: float, y: float) -> float:
    """Distance to the nearest path node polyline of the side."""
    return min(_seg_dist(x, y, np.asarray(n.points, dtype=np.float64).reshape(-1, 2)) for n in mside.nodes
               if len(n.points) >= 2)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default="real_matches_v8")
    ap.add_argument("--verbose", action="store_true", help="per-side PATH counts and the per-map bit table")
    ap.add_argument("--match", default=None, help="list this match's placed-power uses")
    ap.add_argument("--few", type=int, default=500, help="a side with fewer PATH pixels is listed")
    a = ap.parse_args()

    from bloonsim.data.gamedata import load_game_data
    from bloonsim.data.mask import PATH
    from bloonsim.league.paths import datasets_dir
    from bloonsim.match.powers import track_power_mask_ok
    from bloonsim.trace.dataset import INPUTS_DIR, load_matches
    from bloonsim.unknowns import UnknownsConfig

    after_u = UnknownsConfig()
    before_u = dataclasses.replace(after_u, track_power_route_eps=None)
    gd = load_game_data()

    def ok_of(u, m, side, pw, x, y) -> bool:
        return track_power_mask_ok(gd, m, side, pw, float(x), float(y), unknowns=u)

    names = [row[0] if isinstance(row, (tuple, list)) else row for row in gd.map_list]
    print("== 1. PATH pixels per side ==")
    few = []
    for m in names:
        md = gd.map(m)
        cnt = {s: int(np.count_nonzero(md.sides[s].mask.px & PATH)) for s in md.sides}
        if a.verbose:
            print(f"  {m}: {cnt}")
        if min(cnt.values()) < a.few:
            few.append((m, cnt))
    print(f"  maps {len(names)}; sides with < {a.few} PATH px: {few if few else 'none'}")

    ds = Path(a.dataset) if Path(a.dataset).is_absolute() else datasets_dir() / a.dataset
    recs = {str(r["match_id"]): r for r in load_matches(ds)}
    placed = {n for n, p in gd.powers.items() if p.placement_mode == "Tower"}
    rows = []
    for mid, rec in sorted(recs.items()):
        f = ds / INPUTS_DIR / f"{mid}.json"
        if not f.is_file():
            continue
        d = json.loads(f.read_text(encoding="utf-8"))
        for e in d.get("actions", ()):
            args = e.get("args") or {}
            if e.get("type") != "ActivatePower" or args.get("power") not in placed:
                continue
            slot = int(e["player"])
            side = (rec.get("sides") or ["left", "right"])[slot]
            rows.append((mid, rec["map"], side, slot, args["power"], args.get("x"), args.get("y")))
    print(f"\n== 2. recorded placed-power uses in {ds.name}: {len(rows)} (route_eps after: "
          f"{after_u.track_power_route_eps}) ==")
    if a.match:
        print(f"  {a.match} sides {recs[a.match].get('sides')}:")
        for r_ in rows:
            if r_[0] == a.match:
                print(f"    {r_}")
    by_map: dict[str, Counter] = defaultdict(Counter)
    refused = {"before": [], "after": []}
    pts = []
    no_xy = 0
    for mid, m, side, slot, pw, x, y in rows:
        if x is None or y is None:
            no_xy += 1
            continue
        mside = gd.map(m).sides[side]
        mask = mside.mask
        td = gd.towers[gd.powers[pw].tower_type or pw]
        ix, iy = int(x), int(y)
        c = mask.at(ix, iy) if 0 <= ix < mask.width and 0 <= iy < mask.height else -1
        r = float(td.placement_radius)
        ys, xs = np.mgrid[0:mask.height, 0:mask.width]
        circ = (xs - x) ** 2 + (ys - y) ** 2 <= r * r
        orbits = int(np.bitwise_or.reduce(mask.px[circ])) if circ.any() else c
        dist = route_dist(mside, float(x), float(y))
        ok_b, ok_a = ok_of(before_u, m, side, pw, x, y), ok_of(after_u, m, side, pw, x, y)
        pts.append((dist, ok_b, ok_a, bool(td.can_be_placed_anywhere), pw))
        cs = "out" if c < 0 else f"0x{c:x}"
        os_ = "out" if orbits < 0 else f"0x{orbits:x}"
        by_map[m][(pw, f"centre={cs}", f"circle|={os_}", "ok" if ok_b else "REFUSED",
                   "ok" if ok_a else "REFUSED")] += 1
        row = (mid, m, side, slot, pw, round(x, 3), round(y, 3), cs, f"{dist:.1e}")
        if not ok_b:
            refused["before"].append(row)
        if not ok_a:
            refused["after"].append(row)
    print(f"  without a point: {no_xy}")
    if a.verbose:
        print("  per map: n  power  centre bits  circle bits (OR)  before  after")
        for m in sorted(by_map):
            print(f"  {m}:")
            for k, n in sorted(by_map[m].items()):
                print(f"    {n:4d}  {' '.join(k)}")
    edges = (1e-5, 1e-4, 1e-3, 1e-2, 2e-2, 5e-2, 0.1, 0.5)
    for ok in (True, False):
        v = np.asarray([p[0] for p in pts if p[1] == ok and not p[3]])
        print(f"  {'accepted' if ok else 'refused'} before (n {len(v)}, not Anywhere): distance to the polyline "
              f"below {list(edges)}: {[int((v < e).sum()) for e in edges]}")
    per_power: dict[str, list[float]] = defaultdict(list)
    for p in pts:
        per_power[p[4]].append(p[0])
    print("  distance to the polylines per power (n, median, p95, max):")
    for pw, v in sorted(per_power.items()):
        q = np.asarray(v)
        anyw = gd.towers[gd.powers[pw].tower_type or pw].can_be_placed_anywhere
        print(f"    {pw}{' (Anywhere)' if anyw else ''}: {len(v)}, {np.median(q):.2f}, "
              f"{np.quantile(q, 0.95):.2f}, {q.max():.2f}")
    for k in ("before", "after"):
        print(f"  refused {k}: {len(refused[k])}")
        if k == "after" or a.verbose:
            for r_ in refused[k]:
                print(f"    {r_}")
    by_m = Counter(r_[1] for r_ in refused["before"])
    print(f"  refused before, per map: {dict(sorted(by_m.items()))}")

    print("\n== 3. share of centres accepted, Red Hot Spikes (4 px grid, no overlap test): before -> after ==")
    for m in ("shipyard", "park", "swamp", "ghostly_coast"):
        if m not in names:
            continue
        for s in ("left", "right"):
            nb = na = 0
            for y in range(0, 320, 4):
                for x in range(0, 240, 4):
                    nb += ok_of(before_u, m, s, "TrackPower_RedHotSpikes", x, y)
                    na += ok_of(after_u, m, s, "TrackPower_RedHotSpikes", x, y)
            print(f"  {m} {s}: {nb}/4800 = {100.0 * nb / 4800:.2f}% -> {na}/4800 = {100.0 * na / 4800:.2f}%")
    from bloonsim.engine.placement import route_segments

    for m in ("shipyard", "park"):
        for s in ("left", "right"):
            length = sum(float(np.hypot(bx - ax, by - ay)) for ax, ay, bx, by in route_segments(gd, m, s))
            eps = float(after_u.track_power_route_eps or 0.0)
            print(f"  {m} {s}: polyline length {length:.0f} px -> at most {2 * eps * length:.2f} px^2 added "
                  f"({100.0 * 2 * eps * length / 76800:.4f}% of the side)")

    print("\n== 4. the bot's Red Hot Spikes spot (opponent.instant.track_point) ==")
    from bloonsim.opponent.instant import track_point

    for m in ("shipyard", "park"):
        for s in ("left", "right"):
            p = track_point(gd, m, s)
            print(f"  {m} {s}: {p}" + ("" if p is None else
                                        f" accepted {ok_of(after_u, m, s, 'TrackPower_RedHotSpikes', *p)}"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
