"""A CHECK only (the owner 2026-11-13: the bot reads no table of stored moves; ``opening_lines.json`` is never read by
the bot): ``--check`` reports, per seat, whether the bot's generated opening candidates hold the pro's first
purchase. Without it: build ``bloonsim/decision_core/opening_lines.json``, the pros' openings per map (B1 of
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
from typing import Any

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


def seat_state(rec: dict, p: int, gd: Any) -> Any:
    """The pre-game MatchState of seat ``p`` of ``rec`` (its map and side, both loadouts, the record's ruleset when
    the data takes it), as the bot would see it at its first decision."""
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match

    pl = rec["players"]
    sides = tuple(str(pl[i].get("side") or ("left", "right")[i]) for i in (0, 1))
    lo = tuple(Loadout(tuple(str(t) for t in pl[i].get("towers") or ())) for i in (0, 1))
    kw: dict[str, Any] = {}
    if rec.get("ruleset"):
        kw["ruleset"] = str(rec["ruleset"])
    try:
        m = Match.new(MatchConfig(map_name=str(rec["map"]), seed=1, loadouts=lo, map_sides=sides,
                                  data_fingerprint=gd.fingerprint, **kw), gd)
    except Exception:  # noqa: BLE001 - a ruleset the data does not take: the default one
        m = Match.new(MatchConfig(map_name=str(rec["map"]), seed=1, loadouts=lo, map_sides=sides,
                                  data_fingerprint=gd.fingerprint), gd)
    return m.state


def first_purchase(rec: dict, p: int) -> dict | None:
    """The seat's first purchase of its own towers in the pre-game or round 1 (MonkeyFarmer aside)."""
    own = {str(t) for t in (rec["players"][p].get("towers") or [])}
    for a in rec.get("actions") or ():
        if int(a.get("p", -1)) != p or int(a.get("r", 99)) > 1:
            continue
        if a.get("type") in ("PlaceTower", "UpgradeTower") and str(a.get("tower_type") or "") in own:
            return a
    return None


def check(recs: dict, rooms: tuple, tol: float) -> int:
    """CHECK of the bot's opening generator (``decision_core.options.opening_candidates``) against the pros: per seat of
    the rooms, the generator's candidates on the seat's pre-game position (cash limit and row cap of the default
    RuleCoreV2) and whether they hold the pro's actual first purchase: its type (capped rows / any row), its spot
    within ``tol`` px of a generated row of that type. A miss is a generator defect."""
    import math

    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision_core.options import opening_candidates as generate
    from bloonsim.decision_core.rules import RuleCoreV2

    gd = load_game_data()
    core = RuleCoreV2()
    n = hit_t = hit_t_any = hit_s = 0
    miss: dict[str, dict[str, int]] = {}
    errs = 0
    examples: list[str] = []
    whys: dict[str, int] = {}
    for mid, rec in sorted(recs.items()):
        if rooms and room_name(rec) not in rooms:
            continue
        if not rec.get("map") or len(rec.get("players") or []) < 2:
            continue
        for p in (0, 1):
            fp = first_purchase(rec, p)
            if fp is None:
                continue
            try:
                st = seat_state(rec, p, gd)
                pl = st.players[p]
                lim = core.opening_limit(float(pl.cash), float(pl.income), gd,
                                         float(getattr(pl, "income_multiplier", 1.0)))
                lo = tuple(str(t) for t in rec["players"][p].get("towers") or ())
                every = generate(st, p, gd, lo, lim, max_rows=10 ** 6)
            except Exception as e:  # noqa: BLE001 - this seat cannot be set up (counted)
                errs += 1
                if len(examples) < 8:
                    examples.append(f"{mid}/{p}: {type(e).__name__}: {e}")
                continue
            capped = every[:int(core.opening_candidates_max)]
            n += 1
            typ = str(fp.get("tower_type"))
            mm = miss.setdefault(str(rec["map"]), {"seats": 0, "type": 0, "type_capped": 0, "spot": 0})
            mm["seats"] += 1
            same = [c for c in capped if c.step.tower == typ and c.step.kind == "place"]
            if any(c.step.tower == typ for c in every):
                hit_t_any += 1
            if not same:
                gen = any(c.step.tower == typ for c in every)
                mm["type" if not gen else "type_capped"] += 1
                if not gen:
                    from bloonsim.decision_core.opening import _main_loadout
                    from bloonsim.loadout.loadouts import MANUAL_AIM_TOWERS

                    td = gd.towers.get(typ)
                    why = ("manual-aim" if typ in MANUAL_AIM_TOWERS else "lottery slot" if typ not in
                           _main_loadout(lo) else "unknown type" if td is None else
                           f"over the cash limit {lim:.0f}" if float(td.base_cost) > lim else "no spot")
                    whys[why] = whys.get(why, 0) + 1
                continue
            hit_t += 1
            if fp.get("x") is None:
                continue
            d = min(math.hypot(float(c.step.x) - float(fp["x"]), float(c.step.y) - float(fp["y"])) for c in same)
            if d <= tol:
                hit_s += 1
            else:
                mm["spot"] += 1
    print(f"opening generator check, rooms {list(rooms) or 'all'}: {n} seats ({errs} not set up)")
    print(f"  pro's first purchase type among the capped rows: {hit_t} / {n}; among all generated rows: "
          f"{hit_t_any} / {n}; spot within {tol:g} px (type hit): {hit_s} / {hit_t}")
    print(f"  why a type was not generated: {whys}")
    for m, d in sorted(miss.items()):
        if d["type"] or d["type_capped"] or d["spot"]:
            print(f"  miss {m}: seats {d['seats']}, type not generated {d['type']}, type cut by the cap "
                  f"{d['type_capped']}, spot off {d['spot']}")
    for e in examples:
        print("  not set up:", e)
    return 0


def check_lines(recs: dict, rooms: tuple, tol: float, *, stored: bool, route_n: int) -> int:
    """M7 (READINESS C5): the CHECK of the line generator (``decision_core.options.generate``, M1-M7: the spot classes,
    with ``stored`` every stored source, ``route_n`` spots from the map's route per type) on each seat's pre-game
    position, the cash and the save limit to the line horizon as the DefenceLab computes them (the game data's round
    lengths of the root round and the next, from the round's start; ``options.save_limit``): whether a generated
    placement of the pro's first purchase type lies within ``tol`` px of the pro's spot (covered), and the seats whose
    first purchase costs more than the limit (over the cash horizon)."""
    import math

    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision_core import options as O
    from bloonsim.decision_core.rules import RuleCoreV2
    from bloonsim.economy import ledger as L
    from bloonsim.lab.answers import price_actions
    from bloonsim.match.actions import PlaceTower

    gd = load_game_data()
    core = RuleCoreV2()
    hr, cap = int(core.line_horizon_rounds), int(core.line_horizon_cap_ticks)
    n = covered = typed = errs = 0
    over: list[str] = []
    missing: list[str] = []
    classes: dict[str, int] = {}
    by_src: dict[str, int] = {}
    unplayable: dict[str, int] = {}
    for mid, rec in sorted(recs.items()):
        if rooms and room_name(rec) not in rooms:
            continue
        if not rec.get("map") or len(rec.get("players") or []) < 2:
            continue
        for p in (0, 1):
            fp = first_purchase(rec, p)
            if fp is None or fp.get("type") != "PlaceTower" or fp.get("x") is None:
                continue
            try:
                st = seat_state(rec, p, gd)
                lo = tuple(str(t) for t in rec["players"][p].get("towers") or ())
                cash = O.cash_after_pending(st, p, gd)
                rnd = int(st.round.current or 0)
                total = sum(float(L.round_ticks(gd, max(1, r))) for r in range(rnd, rnd + hr))
                horizon = int(max(0, min(cap, total)))
                limit = O.save_limit(st, p, gd, cash, horizon)
                opts = O.generate(st, p, gd, lo, cash=cash, limit=limit, stored=stored, route_n=route_n)
            except Exception as e:  # noqa: BLE001 - this seat cannot be set up (counted)
                errs += 1
                if errs <= 5:
                    print(f"  not set up {mid}/{p}: {type(e).__name__}: {e}")
                continue
            typ = str(fp.get("tower_type"))
            if typ not in O._types(gd, lo):
                unplayable[typ] = unplayable.get(typ, 0) + 1  # a manual-aim tower or the lottery slot: never generated
                continue
            n += 1
            fx, fy = float(fp["x"]), float(fp["y"])
            price = price_actions(st, p, gd, (PlaceTower(typ, fx, fy),))
            if price is not None and float(price) > float(limit) + 1e-6:
                over.append(f"{mid}/{p} {rec['map']} {typ} ${float(price):,.0f} > limit ${float(limit):,.0f} "
                            f"(cash ${cash:,.0f}, horizon {horizon} ticks)")
            same = [o for o in opts if type(o.first).__name__ == "PlaceTower" and str(o.first.tower) == typ]
            d = None
            best = None
            if same:
                typed += 1
                best = min(same, key=lambda o: math.hypot(float(o.first.x) - fx, float(o.first.y) - fy))
                d = math.hypot(float(best.first.x) - fx, float(best.first.y) - fy)
            if d is not None and d <= tol:
                covered += 1
                src = str(best.source) + ":" + str(best.key).split(":")[-1].rstrip("0123456789")
                by_src[src] = by_src.get(src, 0) + 1
            else:
                # round 3 item 6: the class of a missing spot (``_miss_class``)
                cls, note = _miss_class(st, p, gd, lo, typ, fx, fy)
                classes[cls] = classes.get(cls, 0) + 1
                near = ("no placement of the type generated" if best is None else
                        f"nearest generated ({float(best.first.x):.0f}, {float(best.first.y):.0f}) {d:.0f} px")
                missing.append(f"{mid}/{p} {rec['map']} {typ} pro ({fx:.0f}, {fy:.0f}) {near}; {cls}: {note}")
    print(f"line generator check (stored {stored}, route spots {route_n}), rooms {list(rooms) or 'all'}: {n} seats "
          f"({errs} not set up)")
    print(f"  pro's first placement type generated: {typed} / {n}; its spot within {tol:g} px: {covered} / {n} "
          f"(by the covering option's source and class: {dict(sorted(by_src.items()))}); spot missing: "
          f"{n - covered}; over the cash horizon: {len(over)}; seats left out, first purchase a type the bot never "
          f"plays (manual aim, the lottery slot): {dict(sorted(unplayable.items()))}")
    for s in over:
        print("  over:", s)
    print(f"  missing by class: {dict(sorted(classes.items()))}")
    for s in missing:
        print("  missing:", s)
    return 0


def _miss_class(st, p: int, gd, lo: tuple, typ: str, fx: float, fy: float) -> tuple[str, str]:
    """Round 3 item 6: why the pro's first spot is not among the options: the engine refuses the spot on the seat's
    board (water / special placement or a blocked spot), the type has no route spot (the route generator's planner
    has none for it), the spot is beyond the type's reach of the route, or it is in reach but not one of the route
    spots chosen (with its share of the best coverage)."""
    import math

    import numpy as np

    from bloonsim.decision_core import options as O
    from bloonsim.lab.answers import _spot_env
    from bloonsim.maps_ai.placement import _place_planner, _tower_range, can_place

    env = _spot_env(st, p, gd, lo, ())
    if not can_place(env, typ, fx, fy):
        return "spot refused", "can_place refuses the pro's spot on the seat's board"
    rs = O.route_spots(env, typ, O.ROUTE_SPOTS)
    try:
        sp = _place_planner(gd, env.map_name, env.side, tuple(sorted({typ} | set(lo))), 8.0)
        samples = sp.samples
        dist = float(np.sqrt(((samples - np.array([fx, fy])) ** 2).sum(axis=1)).min()) if len(samples) else math.inf
        rng = max(float(_tower_range(gd, typ)), 40.0)
        cov = sp.coverage(rng)
        valid = sp.valid(typ)
        best = float(cov[valid].max()) if valid.any() else 0.0
        i = int(np.argmin(((sp.cand - np.array([fx, fy])) ** 2).sum(axis=1)))
        share = float(cov[i]) / best if best > 0 else 0.0
    except Exception as e:  # noqa: BLE001 - no planner for this map side
        return "no planner", f"{type(e).__name__}: {e}"
    if not rs:
        return "no route spot", f"route_spots gives none for {typ}; route {dist:.0f} px away, reach {rng:.0f}"
    if dist > rng:
        return "far from route", f"route {dist:.0f} px away > reach {rng:.0f}"
    return "in reach, not chosen", (f"route {dist:.0f} px, reach {rng:.0f}, coverage {share:.2f} of the best; "
                                    f"route spots {[(round(x), round(y)) for x, y in rs]}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dataset", default=None)
    ap.add_argument("--steps", type=int, default=3)
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--rooms", nargs="*", default=list(ROOMS),
                    help="only records whose room.name is exactly one of these (default: ZOMG; none given: every room)")
    ap.add_argument("--check", action="store_true",
                    help="no build: per seat, whether the bot's generated opening candidates hold the pro's first "
                         "purchase (type; spot within --tol px)")
    ap.add_argument("--tol", type=float, default=20.0)
    ap.add_argument("--lines", action="store_true",
                    help="with --check: the line generator (options.generate, M1-M7) instead of the pre-M1 opening one")
    ap.add_argument("--no-stored", action="store_true", help="with --lines: without the stored sources")
    ap.add_argument("--route", type=int, default=None, help="with --lines: route spots per type (default the core's)")
    a = ap.parse_args(argv)
    rooms = tuple(str(r) for r in a.rooms or ())

    from bloonsim.league import paths
    from bloonsim.players.pro import load_records

    ds = Path(a.dataset) if a.dataset else paths.records_dir()
    if ds is None or not (ds / "matches.jsonl").is_file():
        print(f"build_opening_lines: no records dataset ({ds})", file=sys.stderr)
        return 2
    from bloonsim.trace.dataset_tables import modified_client

    # [modified-client] a modified client's record is never pro data (dataset_tables.modified_client)
    recs = {m: r for m, r in load_records(str(ds)).items() if not modified_client(r)}
    if a.check and a.lines:
        from bloonsim.decision_core.rules import RuleCoreV2

        rn = int(RuleCoreV2().route_spots if a.route is None else a.route)
        return check_lines(recs, rooms, float(a.tol), stored=not a.no_stored, route_n=rn)
    if a.check:
        return check(recs, rooms, float(a.tol))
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
