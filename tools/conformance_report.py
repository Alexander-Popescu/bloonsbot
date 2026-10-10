"""Conformance report: per tower x purchase sequence, which task types are UNIMPLEMENTED and which UNKNOWN
fallbacks (``UnknownsConfig`` knobs) the simulator reaches.  [WS8]

Static part (always): walks every resolved weapon (and aircraft weapon) of every legal purchase sequence and
classifies each task type against ``bloonsim.engine.tasks``:

* ``missing``  - no handler and not cosmetic (the engine reports UNIMPLEMENTED and skips it);
* ``stub``     - the handler only reports UNIMPLEMENTED / raises NotImplementedError for the type itself;
* ``partial``  - the handler reports UNIMPLEMENTED for some variants (model names, flags). Heuristic: the handler's
  source calls ``report_unimplemented`` with something other than ``task.type``.

Dynamic part (``--dynamic``): builds a scenario per (tower, sequence) on Park (round 20, the tower beside the
path, a mixed bloon column walking past it), runs ``--ticks`` ticks and collects the UNIMPLEMENTED and
UNKNOWN_FALLBACK names the match reported (``MatchState.reported``).

usage:
    python tools/conformance_report.py [--dynamic] [--ticks 300] [--all-orders] [--towers DartMonkey,TackTower]
                                       [--json OUT.json] [--md OUT.md]

By default only the natural purchase order of each combo is used (all path-1 tiers, then path 2); ``--all-orders``
uses every legal order (2002 sequences; the dynamic part then takes a few minutes).
"""

from __future__ import annotations

import argparse
import inspect
import json
import math
import sys
from collections import defaultdict
from itertools import combinations
from pathlib import Path
from typing import Any, Iterable

try:  # use the bloonsim already on the path (e.g. another checkout); else the one next to this file
    import bloonsim  # noqa: F401
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

PLAYER_TOWERS = ("BananaFarm", "Bloonchipper", "BombTower", "BoomerangThrower", "CobraMonkey", "DartMonkey",
                 "DartlingGun", "GlueGunner", "HeliPilot", "IceTower", "MonkeyAce", "MonkeyApprentice",
                 "MonkeyBuccaneer", "MonkeyEngineer", "MonkeySub", "MonkeyVillage", "MortarTower", "NinjaMonkey",
                 "SniperMonkey", "SpikeFactory", "SuperMonkey", "TackTower")

BLOON_COLUMN = (("Red", False, False), ("Lead", False, False), ("Zebra", True, True), ("Ceramic", True, True),
                ("MOAB", False, False), ("Rainbow", False, True), ("BFB", False, False))


def sequences(p1: int, p2: int, all_orders: bool) -> list[tuple[int, ...]]:
    if not all_orders:
        return [(0,) * p1 + (1,) * p2]
    out = []
    for pos in combinations(range(p1 + p2), p1):
        seq = [1] * (p1 + p2)
        for i in pos:
            seq[i] = 0
        out.append(tuple(seq))
    return out


def walk(tasks: Iterable[Any]) -> Iterable[Any]:
    for t in tasks:
        yield t
        yield from walk(getattr(t, "children", ()) or ())


def resolved_task_types(r: Any) -> set[str]:
    out: set[str] = set()
    for res in (r, getattr(r, "aircraft", None)):
        if res is None:
            continue
        for w in res.weapons:
            if w is not None:
                out |= {t.type for t in walk(w.tasks)}
    return out


def classify_handlers() -> dict[str, str]:
    """task type -> "ok" | "stub" | "partial" for every registered handler."""
    from bloonsim.engine import tasks

    out = {}
    for typ, fn in tasks.HANDLERS.items():
        try:
            src = inspect.getsource(fn)
        except (OSError, TypeError):
            out[typ] = "ok"
            continue
        body = src.split(":", 1)[-1]
        if "report_unimplemented(task.type)" in body or "raise NotImplementedError" in body:
            out[typ] = "stub"
        elif "report_unimplemented(" in body:
            out[typ] = "partial"
        else:
            out[typ] = "ok"
    return out


def static_report(gd: Any, towers: list[str], all_orders: bool) -> dict[str, Any]:
    from bloonsim.engine import tasks

    cls = classify_handlers()
    cosmetic = set(tasks.COSMETIC_TYPES)
    rep: dict[str, Any] = {}
    for tower in towers:
        per: dict[str, set[str]] = {"missing": set(), "stub": set(), "partial": set()}
        n = 0
        hits: dict[str, list[str]] = defaultdict(list)
        for p1, p2 in sorted(gd.towers[tower].legal_combos):
            for seq in sequences(p1, p2, all_orders):
                n += 1
                for typ in resolved_task_types(gd.resolved(tower, seq)):
                    if typ in cosmetic:
                        continue
                    kind = "missing" if typ not in tasks.HANDLERS else cls[typ]
                    if kind != "ok":
                        per[kind].add(typ)
                        hits[typ].append("".join(str(p + 1) for p in seq) or "base")
        rep[tower] = {"sequences": n, **{k: sorted(v) for k, v in per.items()},
                      "first_sequences": {k: v[:3] for k, v in sorted(hits.items())}}
    return rep


def _spot(gd: Any) -> tuple[int, float, float, list[tuple[float, float]]]:
    msd = gd.map("park").sides["left"]
    node = sorted(msd.spawn_nodes)[0]
    pts = [tuple(p) for p in msd.route_from(node).points]
    acc, target = 0.0, 300.0
    for a, b in zip(pts, pts[1:]):
        seg = math.dist(a, b)
        if seg > 0 and acc + seg >= target:
            u = (target - acc) / seg
            x, y = a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u
            nx, ny = -(b[1] - a[1]) / seg, (b[0] - a[0]) / seg
            return node, x + 22.0 * nx, y + 22.0 * ny, pts
        acc += seg
    raise RuntimeError("route too short")


def dynamic_report(gd: Any, towers: list[str], all_orders: bool, ticks: int) -> dict[str, Any]:
    from bloonsim.match.config import Loadout, MatchConfig, VisibilityConfig
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import BloonSpec, PlayerSpec, Scenario, TowerSpec, build_state
    from bloonsim.unknowns import UnknownsConfig

    node, x, y, _ = _spot(gd)
    rep: dict[str, Any] = {}
    for tower in towers:
        unimpl: dict[str, int] = defaultdict(int)
        unknown: dict[str, int] = defaultdict(int)
        errors: list[str] = []
        n = 0
        others = [t for t in ("DartMonkey", "BananaFarm", "MonkeyVillage") if t != tower][:2]
        cfg = MatchConfig(map_name="park", loadouts=(Loadout((tower, *others)),) * 2, seed=1,
                          unknowns=UnknownsConfig(), visibility=(VisibilityConfig(), VisibilityConfig()))
        bloons = tuple(BloonSpec(t, node, 240.0 - 18.0 * i, camo=c, regrow=g)
                       for i, (t, c, g) in enumerate(BLOON_COLUMN))
        for p1, p2 in sorted(gd.towers[tower].legal_combos):
            for seq in sequences(p1, p2, all_orders):
                n += 1
                players = (PlayerSpec(cash=1e7, income=250.0, lives=10**9, towers=(TowerSpec(tower, x, y, seq),)),
                           PlayerSpec(cash=1e7, income=250.0, lives=10**9))
                sc = Scenario(config=cfg, round=20, time_into_round=0.0, players=players, bloons=(bloons, ()),
                              natural_waves="none", trust_positions=True)
                try:
                    m = Match.from_state(build_state(sc, gd), gd)
                    m.step(ticks)
                except Exception as e:  # noqa: BLE001 - a crash is itself a finding
                    errors.append(f"{''.join(str(p + 1) for p in seq) or 'base'}: {type(e).__name__}: {e}")
                    continue
                for w in m.state.reported.get("unimplemented", ()):
                    unimpl[w] += 1
                for k in m.state.reported.get("unknown", ()):
                    unknown[k] += 1
        rep[tower] = {"sequences": n, "unimplemented": dict(sorted(unimpl.items())),
                      "unknown_fallback": dict(sorted(unknown.items())), "error_count": len(errors),
                      "errors": errors[:5]}
    return rep


def to_markdown(static: dict[str, Any], dynamic: dict[str, Any] | None) -> str:
    lines = ["# Conformance report", "", "## Static: task types per tower (all legal sequences)", "",
             "| Tower | Sequences | Missing handler | Stub handler | Partial handler |", "|---|---|---|---|---|"]
    for t, r in static.items():
        lines.append(f"| {t} | {r['sequences']} | {', '.join(r['missing']) or '-'} | {', '.join(r['stub']) or '-'} "
                     f"| {', '.join(r['partial']) or '-'} |")
    if dynamic:
        lines += ["", "## Dynamic: reported while running (count = sequences reaching it)", "",
                  "| Tower | Sequences | UNIMPLEMENTED | UNKNOWN_FALLBACK | Errors |", "|---|---|---|---|---|"]
        for t, r in dynamic.items():
            u = ", ".join(f"{k} ({v})" for k, v in r["unimplemented"].items()) or "-"
            k = ", ".join(f"{k} ({v})" for k, v in r["unknown_fallback"].items()) or "-"
            err = f"{r['error_count']}: {r['errors'][0]}" if r["errors"] else "0"
            lines.append(f"| {t} | {r['sequences']} | {u} | {k} | {err} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dynamic", action="store_true", help="also run a scenario per sequence")
    ap.add_argument("--ticks", type=int, default=300)
    ap.add_argument("--all-orders", action="store_true", help="every purchase order (default: natural order only)")
    ap.add_argument("--towers", default="", help="comma-separated subset")
    ap.add_argument("--json", default="", help="write the raw report as JSON")
    ap.add_argument("--md", default="", help="write the markdown report here (default: stdout)")
    a = ap.parse_args(argv)

    from bloonsim.data.gamedata import load_game_data
    from bloonsim.data.locate import try_find_game_data_root

    root = try_find_game_data_root()
    if root is None:
        print("game data not found (set BLOONSIM_GAME_DATA)", file=sys.stderr)
        return 2
    gd = load_game_data(root)
    towers = [t for t in (a.towers.split(",") if a.towers else PLAYER_TOWERS) if t]
    static = static_report(gd, towers, a.all_orders)
    dynamic = dynamic_report(gd, towers, a.all_orders, a.ticks) if a.dynamic else None
    md = to_markdown(static, dynamic)
    if a.md:
        Path(a.md).write_text(md)
    else:
        print(md)
    if a.json:
        Path(a.json).write_text(json.dumps({"static": static, "dynamic": dynamic}, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
