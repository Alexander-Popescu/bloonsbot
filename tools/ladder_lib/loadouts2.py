"""S8: the search over the bot's loadout (``docs/league/SEARCH_V2.md`` §10, brief S8).

The bot may play any loadout; the ladder compares it, whatever it plays, with the pro in the seat. Per map the
candidates are (§10.1): the ``N_LOADOUTS`` most used three-tower loadouts of the ZOMG pool's seats on the map
(winners' seats weight 2, the pool's weights; the record's three, the lottery tower never), the bot's own loadout
(``own``) and, per seat, the pro's in that seat (``pro``). A candidate holding a manual-aim tower, a tower not in the
data or not native is dropped and listed. Each candidate is searched per seat with ``search2`` (loadout
``q_<A>+<B>+<C>``, :mod:`ladder_lib.loadout`); the chain of §10.2 is the window from round 1 (item 2,
``WINDOW_FROM_ROUND1``: each stage's F, and its carry band, are the next stage's starts), so no chain state is
stored apart from the search's own stages.

The table (§10.3), per loadout over the map's seats: (a) the seats where its best line beats the record's P (the
judge's, ``summary.best_vs_P_record.dominates``; P_sim where the record is not usable), (b) the median of the best
line's FW near and FW end minus P's, (c) the seats with claim ``proved_exact``. Ranked by (a), then (b) near. Written
to ``<ladder>/<version>/loadouts_r<k>_<map>.md`` and printed.

    tools/ladder.py loadouts2 --version V --round K --map M [--fids F...] [--n 5] [--cap-s S] [--set ...]
        [--tag lo] [--table-only]
"""

from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path
from typing import Any, Sequence


def candidates(map_name: str, gd: Any, n: int) -> tuple[list[tuple[tuple[str, ...], float]], list[dict[str, Any]]]:
    """(the ``n`` most used loadouts of the map's pool seats with their weights, the dropped ones with why)."""
    from bloonsim.fast.bridge import native_tower_types
    from bloonsim.league import pool as P
    from bloonsim.loadout.loadouts import MANUAL_AIM_TOWERS

    native = native_tower_types()
    w: dict[tuple[str, ...], float] = {}
    for s in P.ladder_seats(P.load_pool() or {}):  # round 5 item 4: the ladder's seats (league + P-only)
        if str(s.get("map")) != str(map_name):
            continue
        key = tuple(sorted(str(t) for t in (s.get("towers") or ())))
        if key:
            w[key] = w.get(key, 0.0) + float(s.get("weight") or (2 if s.get("won") else 1))
    keep, dropped = [], []
    for key, wt in sorted(w.items(), key=lambda kv: (-kv[1], kv[0])):
        bad = [t for t in key if t in MANUAL_AIM_TOWERS or t not in gd.towers or (native is not None and t not in native)]
        if bad:
            dropped.append({"loadout": list(key), "weight": wt, "why": f"manual-aim / unknown / not native: {bad}"})
            continue
        keep.append((key, wt))
    return keep[:int(n)], dropped


def power_candidates(map_name: str, n: int, p2: Any = None) -> tuple[list[tuple[tuple[str, ...], float]],
                                                                       list[dict[str, Any]]]:
    """Round 6 decision 1: the ``n`` most used power sets of the map's seats (sorted triples, the pool's weights),
    only sets whose powers are all in ``POWERS_AVAILABLE`` (``loadout.powers_available``); the dropped with why."""
    from bloonsim.league import pool as P

    from ladder_lib.loadout import powers_available

    avail = set(powers_available(p2))
    w: dict[tuple[str, ...], float] = {}
    for s in P.ladder_seats(P.load_pool() or {}):
        if str(s.get("map")) != str(map_name):
            continue
        key = tuple(sorted(str(x) for x in (s.get("powers") or ())))
        if key:
            w[key] = w.get(key, 0.0) + float(s.get("weight") or (2 if s.get("won") else 1))
    keep, dropped = [], []
    for key, wt in sorted(w.items(), key=lambda kv: (-kv[1], kv[0])):
        bad = [x for x in key if avail and x not in avail]
        if bad:
            dropped.append({"powers": list(key), "weight": wt, "why": f"not in POWERS_AVAILABLE: {bad}"})
            continue
        keep.append((key, wt))
    return keep[:int(n)], dropped


def _seats_of_map(map_name: str) -> list[str]:
    from bloonsim.league import pool as P

    return [f"{s['seat']}~s" for s in P.ladder_seats(P.load_pool() or {}) if str(s.get("map")) == str(map_name)]


def _gd_of_map(map_name: str) -> Any:
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.league import pool as P

    for s in P.ladder_seats(P.load_pool() or {}):
        if str(s.get("map")) == str(map_name):
            return load_game_data(None, str(s["mode"]), str(s["ruleset"]))
    raise KeyError(f"no pool seat on map {map_name!r}")


def table(vid: str, k: int, fids: Sequence[str], names: Sequence[str], tag: str) -> tuple[list[dict[str, Any]], list[str]]:
    from ladder_lib.game import safe
    from ladder_lib.params import out_dir

    rows = []
    for name in names:
        per = []
        for fid in fids:
            f = out_dir(vid, name, k) / "search2" / f"{safe(fid)}_r{int(k)}.{tag}.json"
            try:
                res = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                per.append({"fid": fid, "missing": str(f)})
                continue
            sm = res.get("summary") or {}
            vr, vs = sm.get("best_vs_P_record"), sm.get("best_vs_P_sim")
            ref = vr if vr is not None else vs
            per.append({"fid": fid, "best": (sm.get("best") or {}).get("v"), "claim": res.get("claim"),
                        "beats": bool(ref and ref.get("dominates")), "against": "record" if vr is not None else "sim",
                        "d_near": None if ref is None else ref["diff"]["fw_near"],
                        "d_end": None if ref is None else ref["diff"]["fw_end"],
                        "d_lives": None if ref is None else ref["diff"]["lives"], "towers": res.get("bot_towers")})
        ok = [p for p in per if "missing" not in p]
        dn = [p["d_near"] for p in ok if p.get("d_near") is not None]
        de = [p["d_end"] for p in ok if p.get("d_end") is not None]
        rows.append({"loadout": name, "seats": len(ok), "missing": len(per) - len(ok),
                     "beats_P": sum(1 for p in ok if p["beats"]),
                     "median_d_near": round(statistics.median(dn), 1) if dn else None,
                     "median_d_end": round(statistics.median(de), 1) if de else None,
                     "proved": sum(1 for p in ok if p.get("claim") == "proved_exact"), "per_seat": per})
    rows.sort(key=lambda r: (-r["beats_P"], -(r["median_d_near"] if r["median_d_near"] is not None else -1e18)))
    lines = [f"| loadout | seats | beats P | median FW near - P | median FW end - P | proved | missing |",
             "|---|---|---|---|---|---|---|"]
    for r in rows:
        lines.append(f"| {r['loadout']} | {r['seats']} | {r['beats_P']} | {r['median_d_near']} | {r['median_d_end']} | "
                     f"{r['proved']} | {r['missing']} |")
    for r in rows:
        for p in r["per_seat"]:
            lines.append(f"- {r['loadout']} {p.get('fid')}: " + json.dumps({x: p.get(x) for x in
                         ("best", "claim", "beats", "against", "d_lives", "d_near", "d_end", "towers", "missing")}))
    return rows, lines


def main_loadouts(argv: Sequence[str] | None = None) -> int:
    from bloonsim.league import game as G

    from ladder_lib.loadout import q_name
    from ladder_lib.params import ladder_root
    from ladder_lib.search2 import main_search2

    ap = argparse.ArgumentParser(prog="tools/ladder.py loadouts2", description="S8: the loadout table of a map.")
    ap.add_argument("--version", required=True)
    ap.add_argument("--round", type=int, required=True, dest="k")
    ap.add_argument("--map", required=True)
    ap.add_argument("--fids", nargs="*", default=None, help="default: every pool seat of the map")
    ap.add_argument("--n", type=int, default=None, help="default SearchV2Params.N_LOADOUTS")
    ap.add_argument("--cap-s", type=float, default=300.0)
    ap.add_argument("--set", nargs="*", default=[])
    ap.add_argument("--tag", default="lo")
    ap.add_argument("--engine", default="here", choices=("pinned", "here"))
    ap.add_argument("--table-only", action="store_true")
    ap.add_argument("--n-powers", type=int, default=None, dest="n_powers", help="default N_POWER_SETS")
    ap.add_argument("--max-candidates", type=int, default=None, dest="max_candidates",
                    help="only the first N candidate names (a check run)")
    a = ap.parse_args(list(argv) if argv is not None else None)
    from ladder_lib.params2 import SearchV2Params

    p2d = SearchV2Params()
    n = int(a.n if a.n is not None else p2d.N_LOADOUTS)
    vid = str(G.resolve_version(a.version).get("id"))
    gd = _gd_of_map(a.map)
    cands, dropped = candidates(a.map, gd, n)
    pcands, pdropped = power_candidates(a.map, int(a.n_powers if a.n_powers is not None else p2d.N_POWER_SETS), p2d)
    fids = list(a.fids) if a.fids else _seats_of_map(a.map)
    # round 6 decision 1: the tower sets with the bot's own powers and with each of the map's most used power sets;
    # per seat P's towers with the bot's powers (pro) and with P's own powers (pro_p, always a candidate)
    names = ["own", "pro", "pro_p"] + [q_name(c) for c, _w in cands] + \
        [q_name(c, pw) for c, _w in cands for pw, _pw in pcands]
    if a.max_candidates is not None:
        names = names[:int(a.max_candidates)]
    print(f"loadouts2 {a.map} r{a.k}: seats {fids}; tower sets {[(list(c), w) for c, w in cands]}; dropped "
          f"{dropped}; power sets {[(list(c), w) for c, w in pcands]}; dropped {pdropped}; candidates {names}",
          flush=True)
    if not a.table_only:
        for name in names:
            main_search2(["--version", a.version, "--round", str(a.k), "--fids", *fids, "--loadout", name, "--cap-s",
                          str(a.cap_s), "--tag", a.tag, "--engine", a.engine, "--set", *a.set])
    rows, lines = table(vid, a.k, fids, names, a.tag)
    out = Path(ladder_root()) / vid / f"loadouts_r{int(a.k)}_{a.map}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    head = [f"# Loadouts, round {a.k}, map {a.map} (version {vid}, tag {a.tag})", "",
            f"Tower sets: {[(list(c), w) for c, w in cands]}; dropped {dropped}; power sets "
            f"{[(list(c), w) for c, w in pcands]}; dropped {pdropped}; candidates {names}; seats {fids}.", "",
            "beats P: the best line dominates the record's P at the search's common tick (P_sim where the record is "
            "not usable); medians of the best line's FW minus P's. A-L1: an early-round lead says nothing about later "
            "rounds; the choice for play is a challenger the league judges.", ""]
    out.write_text("\n".join(head + lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"-> {out}")
    return 0


__all__ = ["candidates", "main_loadouts", "power_candidates", "table"]
