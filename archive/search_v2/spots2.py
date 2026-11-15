"""Search v2's coverage-distinct spots (``docs/league/SEARCH_V2.md`` §5, brief S2).

    tools/ladder.py spots --fid F [--refresh]                 (map, side and own loadout of a fixture; no game run)
    tools/ladder.py spots --map M --side S --towers A,B,C [--refresh]

Per (map, map side, tower type), from the route alone:

1. **Candidates**: the pro spots of the type (``placement.pro_spots``: the pro line's place steps, then the pro spot
   book), ordered by how many ZOMG winner seats of the pool on that map placed a tower of the type within
   ``SPOT_USE_PX`` of them (their recorded placements, mirrored onto our side when recorded on the other; stable
   on ties: ``pro_spots`` order); then the planner's grid points (``SpotPlanner.cand`` masked by ``valid(type)``) by
   descending ``score("coverage", range, None, type)``.
2. **Signature**: the route samples (``SpotPlanner.samples``) within the type's base range
   (``placement._tower_range``) of the spot; an aircraft: the samples its pattern reaches
   (``geom.aircraft[type].covered``). Covered length = samples x ``sample_step``; mean route fraction.
3. **Representatives** (A3, farthest-point): among the grid candidates covering at least ``SPOT_MIN_COVER`` of
   the best one's length: the best-coverage spot; then, best cover first, one spot per distinct track stretch (the
   (route, ``SPOT_STRETCH`` share of it) holding most of the spot's covered samples) not within ``SPOT_JACCARD`` of a
   kept one; then repeatedly the candidate whose least Jaccard distance to the kept ones is largest, while that
   distance is at least ``1 - SPOT_JACCARD``; at most ``SPOT_MAX``. The pros' spots are added on top as extra
   candidates (the owner, 2026-11-13: pros' spots stay in the search).
4. **Members**: every other candidate joins its most similar representative when the similarity is at least
   ``SPOT_JACCARD`` (``SPOT_MEMBERS`` each) for the replacement of a blocked representative. Types with one spot:
   eco towers (``farm_spot`` on the root, plus the first member that does not overlap it, so a second farm fits),
   types whose range covers the field diagonal, and ``SPOT_SINGLE_TYPES`` (Heli Pilot): their first candidate.
5. The pro in the seat's recorded placements of the type are added per search when they fall in no kept class
   (their signature below the Jaccard threshold against every kept representative).

Cache: ``<ladder>/_spots/<map>_<side>.json``, one entry per type and loadout key (the pro line read by
``pro_spots`` depends on the loadout), with the parameters that shaped it; a parameter change recomputes.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Mapping, Sequence

CACHE_VERSION = 2


@dataclass
class SpotClass:
    rep: tuple[float, float]
    members: list[tuple[float, float]] = field(default_factory=list)
    cover_len: float = 0.0
    mean_frac: float = 0.0
    source: str = "coverage"
    uses: int = 0


def _env(gd: Any, map_name: str, side: str, loadout: Sequence[str]) -> Any:
    """The stand-in ``placement.pro_spots`` / ``_mirror`` read (no state: the route alone)."""
    from bloonsim.economy.sells import ECO_TOWERS

    lt = tuple(str(t) for t in loadout)
    lottery = lt[3] if len(lt) > 3 and lt[3] not in ECO_TOWERS else ""
    return SimpleNamespace(gd=gd, map_name=str(map_name), side=str(side), loadout=lt, lottery=lottery, towers={},
                           state=None, me=0, notes=[], ctx=SimpleNamespace(cache={"bad_spots": ()}))


def winner_placements(gd: Any, map_name: str, side: str, tower: str) -> list[tuple[float, float]]:
    """Every placement of ``tower`` by a ZOMG winner seat of the pool on ``map_name``, on ``side``'s coordinates
    (one entry per placement; a seat recorded on the other side is mirrored, ``placement._mirror``)."""
    from bloonsim.league import paths
    from bloonsim.league import pool as P
    from bloonsim.maps_ai import placement as PL
    from bloonsim.trace.dataset import load_inputs

    pool = P.load_pool()
    ds = (pool.get("dataset") or {}).get("path")
    env = _env(gd, map_name, side, ())
    out: list[tuple[float, float]] = []
    done: set[str] = set()
    for s in P.ladder_seats(pool or {}):  # round 5 item 4: the ladder's seats (league + P-only)
        if str(s.get("map")) != str(map_name) or not s.get("won"):
            continue
        if s["seat"] in done:
            continue
        done.add(s["seat"])
        try:
            acts, _ref = load_inputs(Path(str(paths.records_dataset(ds, str(s["match_id"])))), str(s["match_id"]))
        except Exception:  # noqa: BLE001 - a record without inputs: not counted
            continue
        for ta in acts:
            a = ta.action
            if int(ta.player) != int(s["slot"]) or type(a).__name__ != "PlaceTower" or str(a.tower) != tower:
                continue
            p = (float(a.x), float(a.y)) if str(s["side"]) == str(side) else PL._mirror(env, float(a.x), float(a.y),
                                                                                       str(s["side"]))
            if p is not None:
                out.append((float(p[0]), float(p[1])))
    return out


class _Sig:
    """Signatures of points for one type on one planner."""

    def __init__(self, sp: Any, gd: Any, tower: str) -> None:
        import numpy as np

        from bloonsim.maps_ai import placement as PL

        self.np = np
        self.sp = sp
        self.tower = tower
        self.ar = sp.geom.aircraft.get(tower) if getattr(sp.geom, "aircraft", None) else None
        self.rng = float(PL._tower_range(gd, tower))
        self.step = float(sp.sample_step)

    def of(self, p: tuple[float, float]) -> Any:
        np = self.np
        s = self.sp.samples
        if len(s) == 0:
            return np.zeros(0, dtype=bool)
        if self.ar is not None:
            return np.asarray(self.ar.covered((float(p[0]), float(p[1])), s), dtype=bool)
        return ((s[:, 0] - p[0]) ** 2 + (s[:, 1] - p[1]) ** 2) <= self.rng ** 2

    def cover(self, sig: Any) -> float:
        return float(sig.sum()) * self.step

    def frac(self, sig: Any) -> float:
        return float(self.sp.frac[sig].mean()) if sig.any() else 0.0


def _jaccard(a: Any, b: Any) -> float:
    u = int((a | b).sum())
    return 1.0 if u == 0 else float((a & b).sum()) / float(u)


def classes(gd: Any, map_name: str, map_side: str, tower_type: str, params: Any,
            loadout: Sequence[str] = (), grid_px: float = 8.0) -> list[SpotClass]:
    """The kept classes of one type (module docstring, items 1-4; eco and single types get one class)."""
    from bloonsim.economy.sells import ECO_TOWERS
    from bloonsim.maps_ai import placement as PL

    t = str(tower_type)
    types = tuple(sorted(set(str(x) for x in loadout) | {t}))
    sp = PL._place_planner(gd, str(map_name), str(map_side), types, float(grid_px))
    env = _env(gd, map_name, map_side, loadout)
    sg = _Sig(sp, gd, t)
    valid = sp.valid(t)
    # 1. candidates
    pros = [(float(x), float(y)) for x, y in PL.pro_spots(env, t)]
    uses = [0] * len(pros)
    if pros:
        try:
            wp = winner_placements(gd, map_name, map_side, t)
        except Exception:  # noqa: BLE001 - no pool: pro_spots order
            wp = []
        for i, (x, y) in enumerate(pros):
            uses[i] = sum(1 for a, b in wp if math.hypot(a - x, b - y) <= float(params.SPOT_USE_PX))
    order = sorted(range(len(pros)), key=lambda i: (-uses[i], i))
    cands: list[tuple[tuple[float, float], str, int]] = [(pros[i], "pro_book", uses[i]) for i in order]
    np = sg.np
    score = sp.score("coverage", PL._tower_range(gd, t), None, t)
    for i in np.argsort(-score, kind="stable"):
        if not valid[i] or not score[i] > 0.0:
            continue
        cands.append(((float(sp.cand[i, 0]), float(sp.cand[i, 1])), "coverage", 0))
    if not cands:
        return []
    sigs = [sg.of(p) for p, _w, _u in cands]
    covers = [sg.cover(s) for s in sigs]
    single = t in ECO_TOWERS or t in tuple(params.SPOT_SINGLE_TYPES) or \
        (sg.ar is None and sg.rng >= math.hypot(float(sp.geom.width), float(sp.geom.height)))
    if single:  # one class: the first candidate (pros first), the rest its members in walk order
        p, why, u = cands[0]
        return [SpotClass(rep=p, members=[c[0] for c in cands[:int(params.SPOT_MEMBERS)]],
                          cover_len=round(covers[0], 1), mean_frac=round(sg.frac(sigs[0]), 3), source=why,
                          uses=int(u))]
    return _farthest(cands, sigs, covers, sg, params)


def _farthest(cands: list, sigs: list, covers: list, sg: Any, params: Any) -> list[SpotClass]:
    """A3: the coverage representatives by farthest-point selection on the signatures (module docstring item 3),
    then the pros' spots as extra candidates; every other candidate is a member of its most similar representative
    (Jaccard at least ``SPOT_JACCARD``) for the replacement of a blocked one."""
    np = sg.np
    nb = len(cands)
    grid = [i for i in range(nb) if cands[i][1] == "coverage"]
    pro = [i for i in range(nb) if cands[i][1] != "coverage"]
    best = max((covers[i] for i in grid), default=0.0)
    elig = [i for i in grid if covers[i] >= float(params.SPOT_MIN_COVER) * best and covers[i] > 0.0]
    if not elig and not pro:
        return []
    S = np.stack([sigs[i] for i in range(nb)]).astype(np.float64) if nb else np.zeros((0, 0))
    sizes = S.sum(axis=1)
    # the stretch of a candidate: (route, share bucket) holding most of its covered samples
    sp = sg.sp
    nbk = max(1, int(round(1.0 / max(1e-6, float(params.SPOT_STRETCH)))))
    skey = np.asarray(sp.route_index, dtype=np.int64) * nbk + np.minimum(
        nbk - 1, (np.asarray(sp.frac) * nbk).astype(np.int64))
    nk = int(skey.max()) + 1 if len(skey) else 1
    onehot = np.zeros((len(skey), nk))
    onehot[np.arange(len(skey)), skey] = 1.0
    counts = S @ onehot
    stretch = counts.argmax(axis=1)

    def jac(i: int, k: int) -> float:
        inter = float(S[i] @ S[k])
        u = float(sizes[i] + sizes[k] - inter)
        return 1.0 if u <= 0 else inter / u

    chosen: list[int] = []
    cap = int(params.SPOT_MAX)
    if elig:
        chosen.append(max(elig, key=lambda i: (covers[i], -i)))
        done_st = {int(stretch[chosen[0]])}
        for i in sorted(elig, key=lambda i: (-covers[i], i)):  # one per distinct stretch, best cover first
            if len(chosen) >= cap:
                break
            st = int(stretch[i])
            if st in done_st:
                continue
            if all(jac(i, k) < float(params.SPOT_JACCARD) for k in chosen):
                chosen.append(i)
                done_st.add(st)
        while len(chosen) < cap:  # farthest point: maximise the least Jaccard distance to the kept ones
            far, fi = -1.0, None
            for i in elig:
                if i in chosen:
                    continue
                d = min(1.0 - jac(i, k) for k in chosen)
                if d > far + 1e-12:
                    far, fi = d, i
            if fi is None or far < 1.0 - float(params.SPOT_JACCARD):
                break
            chosen.append(fi)
    reps = list(chosen)
    for i in pro:  # the pros' spots on top (the owner 2026-11-13), unless one sits on a kept spot
        if all(math.hypot(cands[i][0][0] - cands[k][0][0], cands[i][0][1] - cands[k][0][1]) > 1.0 for k in reps):
            reps.append(i)
    out = [SpotClass(rep=cands[i][0], members=[cands[i][0]], cover_len=round(covers[i], 1),
                     mean_frac=round(sg.frac(sigs[i]), 3), source=f"{cands[i][1]}:stretch{int(stretch[i])}",
                     uses=int(cands[i][2])) for i in reps]
    for i in range(nb):
        if i in reps:
            continue
        sims = [jac(i, k) for k in reps]
        if not sims:
            continue
        b = int(np.argmax(sims))
        if sims[b] >= float(params.SPOT_JACCARD) and len(out[b].members) < int(params.SPOT_MEMBERS):
            out[b].members.append(cands[i][0])
    return out


def _cache_path(map_name: str, side: str) -> Path:
    from ladder_lib.params import ladder_root

    return ladder_root() / "_spots" / f"{map_name}_{side}.json"


def _shape(params: Any) -> dict[str, Any]:
    return {k: getattr(params, k) for k in ("SPOT_MAX", "SPOT_STRETCH", "SPOT_JACCARD", "SPOT_MIN_COVER",
                                            "SPOT_SINGLE_TYPES", "SPOT_USE_PX", "SPOT_MEMBERS")}


def cached_classes(gd: Any, map_name: str, side: str, tower: str, params: Any, loadout: Sequence[str],
                   grid_px: float = 8.0, refresh: bool = False) -> list[SpotClass]:
    """:func:`classes` through the file cache of the module docstring."""
    from bloonsim.loadout.loadouts import loadout_key

    from ladder_lib.game import write_json

    f = _cache_path(map_name, side)
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    main = tuple(x for x in loadout if x != _env(gd, map_name, side, loadout).lottery)
    key = f"{tower}|{loadout_key(main) if main else ''}"
    shape = {**_shape(params), "grid_px": float(grid_px), "version": CACHE_VERSION}
    ent = (data.get("entries") or {}).get(key)
    if ent is not None and not refresh and ent.get("shape") == json.loads(json.dumps(shape)):
        return [SpotClass(rep=tuple(c["rep"]), members=[tuple(m) for m in c["members"]], cover_len=c["cover_len"],
                          mean_frac=c["mean_frac"], source=c["source"], uses=c["uses"]) for c in ent["classes"]]
    cl = classes(gd, map_name, side, tower, params, loadout, grid_px)
    data.setdefault("entries", {})[key] = {"shape": shape, "classes": [asdict(c) for c in cl]}
    data["map"], data["side"] = str(map_name), str(side)
    try:
        write_json(f, data)
    except OSError:
        pass
    return cl


def apply_spots(asrc: Any, state: Any, me: int, gd: Any, params: Any, pro_places: Sequence[Any]) -> dict[str, Any]:
    """Replace the spot lists of an :class:`ladder_lib.atoms.AtomSource` by the class representatives (eco: its
    ``farm_spot`` first) and their members (the price cache needs them; :class:`ladder_lib.items.ItemSource` offers
    one free member per class), plus the pro in the seat's placements that fall in no kept class; with
    ``SPOT_EXTRA = "v1"`` v1's spots stay as extra classes of one member. ``asrc.spot_classes`` is set; the class
    table (for the result file) is returned."""
    from bloonsim.lab.answers import _spot_env
    from bloonsim.maps_ai import placement as PL

    env = _spot_env(state, me, gd, asrc.loadout)
    grid = float(getattr(asrc.params, "COVER_GRID_PX", 8.0))
    v1 = {t: list(v) for t, v in asrc.spots.items()}
    table: dict[str, Any] = {}
    groups: dict[str, list[list[tuple[float, float]]]] = {}
    spots: dict[str, list[tuple[float, float, str]]] = {}
    for t in asrc.place_types:
        cl = cached_classes(gd, asrc.map_name, asrc.map_side, t, params, asrc.loadout, grid)
        gs: list[list[tuple[float, float]]] = []
        if t in asrc.eco:
            fs = None
            try:
                fs = PL.farm_spot(env, t)
            except Exception:  # noqa: BLE001
                fs = None
            first = [(float(fs[0]), float(fs[1]))] if fs is not None else []
            mem = first + [m for c in cl for m in c.members]
            gs.append([m for m in mem if PL.can_place(env, t, m[0], m[1])])
            # a second farm: the first member that does not overlap the first spot
            if gs[0]:
                a = gs[0][0]
                sec = [m for m in gs[0][1:] if not asrc._overlaps(t, m, [SimpleNamespace(type_name=t, x=a[0], y=a[1])])]
                if sec:
                    gs.append(sec)
            for a in pro_places:  # the pro's own farm spots (item 1)
                if str(getattr(a, "tower", "")) != t:
                    continue
                p = (float(a.x), float(a.y))
                if any(abs(m[0] - p[0]) <= 1.0 and abs(m[1] - p[1]) <= 1.0 for g in gs for m in g[:1]):
                    continue
                try:
                    if PL.can_place(env, t, *p):
                        gs.append([p])
                except Exception:  # noqa: BLE001
                    pass
        else:
            for c in cl:
                mem = [m for m in c.members if PL.can_place(env, t, m[0], m[1])]
                if mem:
                    gs.append(mem)
            # the pro in the seat's placements, each its own class at his exact spot (2026-11-13, item 1: a pro spot
            # inside a class by coverage but off its members was not an item, so his line was not in the space)
            for a in pro_places:
                if str(getattr(a, "tower", "")) != t:
                    continue
                p = (float(a.x), float(a.y))
                if any(abs(g[0][0] - p[0]) <= 1.0 and abs(g[0][1] - p[1]) <= 1.0 for g in gs if g):
                    continue
                try:
                    ok = PL.can_place(env, t, *p)
                except Exception:  # noqa: BLE001
                    ok = False
                if ok:
                    gs.append([p])
        if params.SPOT_EXTRA == "v1":  # every v1 spot that is not a class's representative is its own item
            have = {g[0] for g in gs if g}
            for x, y, _w in v1.get(t, ()):
                if (x, y) not in have:
                    gs.append([(x, y)])
        groups[t] = gs
        spots[t] = []
        seen: set[tuple[float, float]] = set()
        for g in gs:
            for m in g:
                if m not in seen:
                    seen.add(m)
                    spots[t].append((m[0], m[1], "class"))
        table[t] = {"classes": [asdict(c) for c in cl], "offered": [[list(m) for m in g] for g in gs],
                    "v1_spots": len(v1.get(t, ()))}
    asrc.spots = spots
    asrc.spot_classes = groups
    asrc._board_prices.clear()
    return table


# ------------------------------------------------------------------------------------------------------------------
# command line
# ------------------------------------------------------------------------------------------------------------------
def main_spots(argv: Sequence[str] | None = None) -> int:
    """``ladder.py spots``: the classes per type of a loadout, printed (module docstring)."""
    from ladder_lib.params2 import SearchV2Params, parse_overrides

    ap = argparse.ArgumentParser(prog="tools/ladder.py spots", description="Coverage-distinct spots (S2).")
    ap.add_argument("--fid", default=None, help="take map, side and own loadout from this fixture")
    ap.add_argument("--version", default="enact-fix-f76536a-44136fa3",
                    help="--fid not in the pool: the version whose stored ladder game rebuilds the fixture")
    ap.add_argument("--map", default=None)
    ap.add_argument("--side", default=None)
    ap.add_argument("--towers", default=None, help="comma-separated loadout")
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--set", nargs="*", default=[])
    a = ap.parse_args(list(argv) if argv is not None else None)
    p2 = SearchV2Params().with_(**parse_overrides(list(a.set or ())))
    if a.fid:
        from bloonsim.data.gamedata import load_game_data
        from bloonsim.league import game as G
        from bloonsim.match.match import new_state

        from ladder_lib.search2 import fixture_any

        fx = fixture_any(a.fid, a.version)
        seat = fx["seat_row"]
        gd = load_game_data(None, str(seat["mode"]), str(seat["ruleset"]))
        cfg, game = G.match_config(fx, gd)
        b = int(game["bot_slot"])
        ms0 = new_state(cfg, gd)
        map_name, side = str(ms0.sides[b].map_name), str(ms0.sides[b].map_side)
        towers = tuple(str(t) for t in cfg.loadouts[b].towers)
    else:
        if not (a.map and a.side and a.towers):
            print("spots: --fid, or --map, --side and --towers", file=sys.stderr)
            return 2
        from bloonsim.data.gamedata import load_game_data

        gd = load_game_data(None, "Arena", "Default")
        map_name, side, towers = a.map, a.side, tuple(x for x in a.towers.split(",") if x)
    from bloonsim.economy.sells import ECO_TOWERS
    from bloonsim.loadout.loadouts import MANUAL_AIM_TOWERS
    from bloonsim.maps_ai import placement as PL

    print(f"spots {map_name} {side} loadout {','.join(towers)}: SPOT_MAX {p2.SPOT_MAX} SPOT_JACCARD {p2.SPOT_JACCARD} "
          f"SPOT_MIN_COVER {p2.SPOT_MIN_COVER}")
    for t in dict.fromkeys(towers):
        if t not in gd.towers or t in MANUAL_AIM_TOWERS:
            print(f"  {t}: not placed by the search")
            continue
        cl = cached_classes(gd, map_name, side, t, p2, towers, refresh=a.refresh)
        types = tuple(sorted(set(towers) | {t}))
        sp = PL._place_planner(gd, map_name, side, types, 8.0)
        sg = _Sig(sp, gd, t)
        sigs = [sg.of(c.rep) for c in cl]
        jmax = max((_jaccard(sigs[i], sigs[k]) for i in range(len(sigs)) for k in range(i + 1, len(sigs))),
                   default=0.0)
        kind = "eco" if t in ECO_TOWERS else ("single" if t in p2.SPOT_SINGLE_TYPES else "classes")
        print(f"  {t} ({kind}, range {sg.rng:.1f}{', aircraft' if sg.ar is not None else ''}): {len(cl)} kept; max "
              f"Jaccard between kept reps {jmax:.4f} (threshold {p2.SPOT_JACCARD})")
        for i, c in enumerate(cl):
            print(f"    {i}: rep {c.rep[0]:.0f},{c.rep[1]:.0f} ({c.source}, winner uses {c.uses}) cover "
                  f"{c.cover_len:.0f} px, mean route frac {c.mean_frac:.2f}, members {len(c.members)}: "
                  + " ".join(f"{m[0]:.0f},{m[1]:.0f}" for m in c.members))
    return 0


__all__ = ["SpotClass", "apply_spots", "cached_classes", "classes", "main_spots", "winner_placements"]
