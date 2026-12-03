"""The mirror scan of every map of the game data (``bloonsim.maps_ai.mirror``), written to its ``mirror.json``.

    PYTHONHASHSEED=0 python3 "<main>/tools/venv_run.py" "<worktree>" tools/mirror_scan.py [--spots <map>...]

Prints one row per map: class, transform (the best candidate), offset, route max / mean px, legality agreement, and
per candidate route max / lowest agreement. ``--spots``: no scan; three left-side spots of each map moved to the right.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def spots(gd, maps) -> None:
    """Per map: a farm spot and the coverage spots of the two defence towers on the left side, their moved point on
    the right side (``placement._mirror``) and its legality, and ``placement.equivalent_spot`` there."""
    import math
    from types import SimpleNamespace

    from bloonsim.maps_ai import placement as PL

    for m in maps:
        right = SimpleNamespace(map_name=m, map_side="right", index=1, towers={})
        for tw, pol in (("BananaFarm", "farm"), ("Bloonchipper", "coverage"), ("MonkeyApprentice", "coverage")):
            p = PL._place_planner(gd, m, "left", (tw,), 8.0).choose(tw, pol, PL._tower_range(gd, tw))
            q = PL._mirror(SimpleNamespace(gd=gd, map_name=m, side="right"), *p, "left")
            e = PL.equivalent_spot(right, gd, tw, "left", p, q)
            print(f"{m} {tw}: left ({p[0]:.1f}, {p[1]:.1f}) -> right ({q[0]:.1f}, {q[1]:.1f}) legal "
                  f"{PL.legal(right, gd, tw, *q)}; equivalent_spot "
                  f"{None if e is None else (round(e[0], 1), round(e[1], 1))}, "
                  f"{'-' if e is None else f'{math.dist(q, e):.1f} px'}")


def main() -> int:
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.maps_ai import mirror as M
    from bloonsim.maps_ai.probook import GameGeometry

    gd = load_game_data()
    if sys.argv[1:2] == ["--spots"]:
        spots(gd, sys.argv[2:])
        return 0
    geo = GameGeometry(gd)
    rows = []
    for name, _display, _water in gd.map_list:
        r = M.scan_map(gd, geo, name)
        rows.append(r)
        a = r["legal_agree"]
        print(f"{name:16s} {r['class']:10s} {r['best']:9s} {r['offset'][0]:7.1f} {r['offset'][1]:7.1f} "
              f"{r['route_max_px']:7.2f} {r['route_mean_px']:6.2f} {a[M.TOWERS[0]]:.4f} {a[M.TOWERS[1]]:.4f} "
              "| " +" ".join(f"{k}:{c['route_max_px']:.1f}/{min(c['legal_agree'].values()):.3f}"
                                     for k, c in r["candidates"].items()), flush=True)
    M.PATH.write_text(json.dumps({"route_max_px": M.ROUTE_MAX_PX, "agree_min": M.AGREE_MIN, "grid_px": M.GRID_PX,
                                  "towers": list(M.TOWERS), "maps": rows}, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {M.PATH} ({len(rows)} maps)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
