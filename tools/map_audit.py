"""The map data audit: per arena map and side, what the plan search and the bot read of the map.

    PYTHONHASHSEED=0 python3 "<main>/tools/venv_run.py" "<worktree>" tools/map_audit.py [--maps M ...] [--detail]

Per map side (the search's own ``Game`` root and ``AtomSource`` spot table, ``tools/ladder_lib/search.py``) one row:

* ``load``: the root steps 30 ticks on the C++ engine (native, else its fallback reason) and on the Python engine;
* ``paths``: the distinct routes (the sent route and each spawn node's, ``FieldGeometry``), and the largest
  difference between a route's length (``RouteDef.length``) and its length summed again from the ``.path`` file
  (polylines plus the gaps of non-teleport links);
* ``mirror``: the stored transform (``maps_ai/mirror.json``; ``-`` none) and the largest distance from a route
  sample of one side moved by it to the other side's route samples (both ways; a map without a transform: the
  scan's best candidate, in brackets);
* per tower type (``F`` Banana Farm, ``A`` Monkey Apprentice, ``C`` Bloonchipper): the number of candidate spots,
  then for the first 5 in the search's order: placed alone in a fresh game at tick 0 with cash 1e9 (the engine's
  refusal reason), the distance to the nearest route sample against the tower's range, the terrain under it;
* ``farms``: how many farms the search can plan (its farm spots taken in order, each that overlaps none taken;
  fewer than ``atoms.FARM_SPOTS``: the spot table's note says why the farm chain stopped);
* ``together``: the search's first choices (``search.children``'s ``free``: 3 farms, then 2 of each defence type,
  each its type's first spot overlapping none taken) placed in one tick (refused ones);
* ``covA`` / ``covC``: the route length (px, all routes) within range of the first Apprentice / Chipper spot;
* a mirrored map's right side: the left side's first 5 spots per type moved by ``search.other_side``'s rule
  (``mirror`` then ``equivalent_spot``): how many have no spot, and the largest move off the mirrored point.

Faults (printed at the end): a side that does not load or steps off the C++ engine; a route length off its file by
more than 0.5 px; a stored transform whose routes are more than ``mirror.ROUTE_MAX_PX`` apart; a type with no
candidate; a candidate the engine refuses; a defence candidate whose range does not reach a route; a farm
candidate within its footprint of a route; a spot table note other than the farm chain's stop; fewer than 7 first
choices free (the farms the side holds, at most 3, and 4 defence towers) or their placement together refused; a
mirrored spot with no legal spot.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.append(str(HERE))

TYPES = (("F", "BananaFarm"), ("A", "MonkeyApprentice"), ("C", "Bloonchipper"))
FIRST = 5
LEN_TOL_PX = 0.5


def _route_len_from_file(raw: dict, nodes: tuple[int, ...]) -> float:
    """The route through ``nodes`` summed from the ``.path`` file: each node's polyline, and the straight gap of
    each link entering a node unless the link teleports."""
    from bloonsim.constants import LINK_FLAG_TELEPORT

    pts = [[(float(p[0]), float(p[1])) for p in n.get("Points", ())] for n in raw["Nodes"]]
    flags = {(int(ln["Start"]), int(ln["End"])): int(ln.get("Flags", 0)) for ln in raw.get("Links", ())}
    total, last = 0.0, None
    for k, n in enumerate(nodes):
        for j, p in enumerate(pts[n]):
            if last is not None and not (j == 0 and k > 0 and flags.get((nodes[k - 1], n), 0) & LINK_FLAG_TELEPORT):
                total += math.dist(last, p)
            last = p
    return total


def _paths(gd, name: str, side: str) -> tuple[int, int, float]:
    """(file nodes, distinct routes, largest length difference px)."""
    from bloonsim.data import jsonc
    from bloonsim.data.maps import LEVEL_DIR

    ms = gd.map(name).sides[side]
    raw = jsonc.load(Path(gd.root) / LEVEL_DIR / name / f"{name}_{side}.path")
    seen, worst = [], 0.0
    for r in [ms.sent_route()] + [ms.route_from(n) for n in ms.spawn_nodes]:
        if r.nodes in seen:
            continue
        seen.append(r.nodes)
        worst = max(worst, abs(float(r.length) - _route_len_from_file(raw, r.nodes)))
    return len(raw["Nodes"]), len(seen), worst


def _near(a, b):
    """Per point of ``a``: the distance to the nearest point of ``b``."""
    import numpy as np

    out = np.empty(len(a))
    for i in range(0, len(a), 512):
        d2 = ((a[i:i + 512, None, :] - b[None, :, :]) ** 2).sum(axis=2)
        out[i:i + 512] = np.sqrt(d2.min(axis=1))
    return out


def _mirror_dist(name: str, samples: dict) -> tuple[str, float | None]:
    import numpy as np

    from bloonsim.maps_ai import mirror as M

    k = M.transform(name)
    row = M._table().get(name)
    lin = k if k is not None else (row or {}).get("best")
    if lin is None:
        return "?", None
    (sx, sy), (tx, ty) = M.LINEAR[lin], row["offset"]
    a, b = samples["left"], samples["right"]
    moved = a * np.array([sx, sy]) + np.array([tx, ty])
    back = (b - np.array([tx, ty])) * np.array([sx, sy])
    d = max(float(_near(moved, b).max()), float(_near(back, a).max()))
    return (k if k is not None else f"-({lin})"), d


def _terrain(mask, x: float, y: float) -> str:
    from bloonsim.constants import MASK_BLOCK, MASK_PATH, MASK_WATER

    v = mask.at(int(x), int(y))
    return "blocked" if v & MASK_BLOCK else "path" if v & MASK_PATH else "water" if v & MASK_WATER else "land"


def _place(base, actions) -> list[tuple[bool, str | None]]:
    """Each action submitted at the root's tick on a clone, one tick stepped: (accepted, refusal) per action."""
    r = base.clone()
    seqs = [r.submit(0, a, at_tick=int(r.tick)).seq for a in actions]
    r.step(1)
    got = {q: (ok, why) for q, ok, why in r.poll_results()}
    return [got.get(q, (False, "no result")) for q in seqs]


def _foot(fp) -> float:
    return float(fp.radius) if fp.use_radius else max(float(fp.w), float(fp.h)) / 2.0


def audit_side(name: str, side: str, g, samples, faults: list[str], detail: bool) -> dict:
    import numpy as np

    from bloonsim.fast import Rollout
    from bloonsim.maps_ai import placement as PL
    from bloonsim.match.actions import PlaceTower
    from bloonsim.match.snapshot import clone_state

    gd, src, tag = g.gd, g.src, f"{name} {side}"
    row: dict = {"map": name, "side": side}
    row["notes"] = list(src.notes)
    for n in src.notes:
        if not n.startswith("farm chain"):  # the farm chain's stop is a fact of the map; any other note an error
            faults.append(f"{tag}: spot table note: {n}")
    # load: both engines
    try:
        rn = g.root.clone()
        rn.step(30)
        rp = Rollout(g.root.state, gd, native=False, require_native=False)
        rp.step(30)
        why = rn.fallback_reason
        row["load"] = "ok" if why is None and rn.python_ticks == 0 else f"py-fallback {why}"
        if row["load"] != "ok":
            faults.append(f"{tag}: steps off the C++ engine: {why}")
    except Exception as e:  # noqa: BLE001 - a map that does not load is a row
        row["load"] = f"{type(e).__name__}: {e}"
        faults.append(f"{tag}: does not load: {row['load']}")
    nn, nr, dl = _paths(gd, name, side)
    row["paths"] = f"{nr} routes ({nn} nodes) dlen {dl:.2f}"
    if dl > LEN_TOL_PX:
        faults.append(f"{tag}: a route length is {dl:.2f} px off the .path file")
    s = clone_state(g.root.state)
    s.players[0].cash = 1e9
    base = Rollout(s, gd, copy=False, require_native=False)
    mask = gd.map(name).sides[side].mask
    sm = samples[side]
    row["types"] = {}
    for short, t in TYPES:
        sps = src.spots.get(t) or []
        rng = 0.0 if t in src.eco else PL._tower_range(gd, t)
        fp = PL.footprint_for(gd, t)
        cands = []
        if not sps:
            faults.append(f"{tag}: {t} has no candidate spot")
        for x, y, why in sps[:FIRST]:
            ok, ref = _place(base, [PlaceTower(t, x, y)])[0]
            d = float(np.sqrt(((sm - (x, y)) ** 2).sum(axis=1)).min())
            ter = _terrain(mask, x, y)
            cands.append({"xy": (round(x, 1), round(y, 1)), "why": why, "ok": ok, "ref": ref, "d": round(d, 1),
                          "ter": ter})
            if not ok:
                faults.append(f"{tag}: {t} at ({x:.1f},{y:.1f}) [{why}] refused by the engine: {ref}")
            if t not in src.eco and d > rng:
                faults.append(f"{tag}: {t} at ({x:.1f},{y:.1f}) [{why}] is {d:.1f} px from the path, range {rng:.1f}")
            if t in src.eco and d < _foot(fp):
                faults.append(f"{tag}: {t} at ({x:.1f},{y:.1f}) [{why}] is on the path ({d:.1f} px)")
        row["types"][short] = {"n": len(sps), "range": round(rng, 1), "first": cands}
    # farms the search can plan: its farm spots in order, each overlapping none taken (``search.children.free``)
    from types import SimpleNamespace

    stand = []
    for x, y, _w in src.spots.get("BananaFarm") or ():
        if not src._overlaps("BananaFarm", (x, y), stand):
            stand.append(SimpleNamespace(type_name="BananaFarm", x=x, y=y))
    row["farms"] = len(stand)
    # the search's first choices: 3 farms, 2 of each defence type, each its type's first spot overlapping none taken
    stand = []
    for t, n in (("BananaFarm", 3), ("MonkeyApprentice", 2), ("Bloonchipper", 2)):
        for _ in range(n):
            p = next(((x, y) for x, y, _w in src.spots.get(t) or () if not src._overlaps(t, (x, y), stand)), None)
            if p is not None:
                stand.append(SimpleNamespace(type_name=t, x=p[0], y=p[1]))
    acts = [PlaceTower(s.type_name, s.x, s.y) for s in stand]
    if len(acts) < min(3, row["farms"]) + 4:
        faults.append(f"{tag}: the search finds {len(acts)} of its first choices free")
    res = _place(base, acts)
    bad = [f"{a.tower}@{a.x:.0f},{a.y:.0f}: {why}" for a, (ok, why) in zip(acts, res) if not ok]
    row["together"] = "ok" if not bad else "; ".join(bad)
    if bad:
        faults.append(f"{tag}: the first choices together are refused: {row['together']}")
    for short, t in TYPES[1:]:
        sps = src.spots.get(t) or []
        rng = PL._tower_range(gd, t)
        hit = (((sm - sps[0][:2]) ** 2).sum(axis=1) <= rng * rng).sum() if sps else None
        row[f"cov{short}"] = None if hit is None else round(float(hit) * float(src._planner.sample_step))
    return row


def audit_mirror(name: str, games: dict, faults: list[str], detail: bool = False) -> str:
    """A mirrored map's right side: the left's first spots moved as ``search.other_side`` moves them (``detail``: one
    line per spot: left spot, mirrored point with ``placement.legal`` and the engine's answer there, right spot,
    move)."""
    from bloonsim.fast import Rollout
    from bloonsim.maps_ai.placement import equivalent_spot, legal
    from bloonsim.match.actions import PlaceTower
    from bloonsim.match.snapshot import clone_state

    from ladder_lib.search import ME, mirror

    g = games["right"]
    s = clone_state(g.root.state)
    s.players[0].cash = 1e9
    base = Rollout(s, g.gd, copy=False, require_native=False)
    out = []
    for short, t in TYPES:
        none, worst = 0, 0.0
        for x, y, _w in (games["left"].src.spots.get(t) or [])[:FIRST]:
            p = mirror(g.gd, name, "left", "right", x, y)
            q = None if p is None else equivalent_spot(g.root.state.sides[ME], g.gd, t, "left", (x, y), p)
            if q is None:
                none += 1
                faults.append(f"{name} right: {t} of left ({x:.1f},{y:.1f}) has no legal mirrored spot")
            else:
                worst = max(worst, math.dist(p, q))
            if detail:
                at = "-" if p is None else (f"({p[0]:.1f},{p[1]:.1f}) legal {legal(g.root.state.sides[ME], g.gd, t, *p)}"
                                            f" engine {_place(base, [PlaceTower(t, *p)])[0]}")
                print(f"    mirror {short} ({x:.1f},{y:.1f}) -> {at} -> "
                      + ("none" if q is None else f"({q[0]:.1f},{q[1]:.1f}) move {math.dist(p, q):.1f}"))
        out.append(f"{short} none {none} move {worst:.1f}")
    return ", ".join(out)


def fmt(row: dict) -> str:
    notes = "; ".join(row.get("notes") or ())
    ty = " ".join(f"{k}{v['n']}:{''.join('+' if c['ok'] else 'x' for c in v['first'])}" for k, v in row["types"].items())
    return (f"{row['map']:16s} {row['side']:5s} load {row['load']}; {row['paths']}; mirror {row.get('mirror')}; "
            f"{ty}; farms {row['farms']}; together {row['together']}; covA {row['covA']} covC {row['covC']}"
            + (f"; right from left: {row['mirrored']}" if row.get("mirrored") else "") + (f"; {notes}" if notes else ""))


def main(argv: list[str] | None = None) -> int:
    import numpy as np

    from bloonsim import maps_ai

    from ladder_lib.params import LadderParams
    from ladder_lib.search import SIDES, Game

    ap = argparse.ArgumentParser(description="the map data audit (module docstring)")
    ap.add_argument("--maps", nargs="*", default=None, help="these maps (default: the arena's search list)")
    ap.add_argument("--detail", action="store_true", help="one line per candidate spot")
    ap.add_argument("--out", default=None, help="the rows as JSON to this file")
    a = ap.parse_args(argv)
    maps = a.maps or json.loads(Path(maps_ai.__file__).with_name("arena_maps.json").read_text(encoding="utf-8"))["search"]
    faults: list[str] = []
    rows = []
    for name in maps:
        games, samples = {}, {}
        try:
            import contextlib
            import io

            with contextlib.redirect_stdout(io.StringIO()):
                for sd in SIDES:
                    games[sd] = Game(name, sd, 1, LadderParams())
                    samples[sd] = np.asarray(games[sd].src._planner.samples)
        except Exception as e:  # noqa: BLE001
            faults.append(f"{name}: does not load: {type(e).__name__}: {e}")
            print(f"{name:16s} does not load: {type(e).__name__}: {e}", flush=True)
            continue
        mk, md = _mirror_dist(name, samples)
        from bloonsim.maps_ai.mirror import ROUTE_MAX_PX, transform

        if transform(name) is not None and (md is None or md > ROUTE_MAX_PX):
            faults.append(f"{name}: stored transform {mk} but the routes are {md} px apart")
        for sd in SIDES:
            row = audit_side(name, sd, games[sd], samples, faults, a.detail)
            row["mirror"] = f"{mk} {md:.1f}px" if md is not None else mk
            if sd == SIDES[1] and transform(name) is not None:
                row["mirrored"] = audit_mirror(name, games, faults, a.detail)
            rows.append(row)
            print(fmt(row), flush=True)
            if a.detail:
                for k, v in row["types"].items():
                    for c in v["first"]:
                        print(f"    {k} {c['xy']} {c['why']}: {'ok' if c['ok'] else 'REFUSED ' + str(c['ref'])}, "
                              f"path {c['d']} (range {v['range']}), {c['ter']}")
    print(f"\nfaults ({len(faults)}):")
    for f in faults:
        print("  " + f)
    sides_bad = {" ".join(f.split(":")[0].split()[:2]) for f in faults}
    print(f"rows {len(rows)}, rows with a fault {sum(1 for r in rows if f'{r['map']} {r['side']}' in sides_bad)}")
    if a.out:
        Path(a.out).write_text(json.dumps(rows, indent=1, default=str), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
