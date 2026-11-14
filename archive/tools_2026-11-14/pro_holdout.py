"""Held-out validation of the pro defaults: checks 1 and 3 of ``docs/data/PRO_DATA_TO_DEFAULTS.md``
section 6 (brief B5, branch ``pro-validate``), one command over the real-match dataset.

Run from any checkout (``<repo>`` = the checkout root)::

    python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/pro_holdout.py [--dataset DIR] [--pro-rooms W | --all-rooms]
        [--rank-max N] [--group Arena/Default,Arena/FreePowerups_BoostsOnly] [--min-support 2] [--min-matches 2]
        [--json PATH] [--md PATH]

* **Match filter** (2026-10-31, design section 8). Only matches played in a pro arena room enter
  (``dataset_tables.pro_slots``: the room name is exactly one of ``--pro-rooms``, default ``PRO_ROOMS``, [zomg-only]
  ``ZOMG``; Card Battle /
  Defense and roomless records never do; later recordings of one match are left out), both players of each: their
  placements are the book's training rows and the held-out rows, and only those matches are folds of both checks.
  ``--rank-max N`` additionally keeps only players ranked at most N (replay records carry no rank, so it is off by
  default; ``--all-ranks`` is the default's alias). ``--all-rooms`` drops the room gate; the output says so in its
  first lines, and its numbers are plumbing, not pro evidence.
* **Check 1, the book reproduces the pros** (section 6 item 1). Leave-one-match-out over the matches of ``--group``
  (a comma list, pooled as ``build --pro`` pools it): for each held-out match the pro book is built from the
  other matches' placements (``probook.build_pro_book`` on ``book_sim.json``, the ``build --pro`` base, without the
  scorer), and every held-out placement of a tower type the book covers on that side is scored by the distance in px
  to the nearest book spot of that type on that map / side. Reported pooled, per fold, per ``map/side/tower`` and per
  ``side_source`` of the nearest spot (``data`` / ``mirror`` / ... from ``pro.clusters``; ``base`` when the map was
  not rebuilt, i.e. no training data on it): ``n``, median, p90, the shares within :data:`TOL_MEDIAN_PX` (8 px,
  ``simscore.GRID_PX``) and :data:`TOL_P90_PX` (20 px, ``simscore.MIN_SEP_PX``), and ``pass`` = median <= 8 and
  p90 <= 20. The same placements against ``book.json`` and ``book_sim.json`` (which know nothing of the pros) are the
  baselines; ``pro_smaller`` = the pro book's median and p90 both strictly smaller on the placements both books
  cover. Placements of a type without a spot on that side are counted as ``uncovered``.
* **Check 3, the priors predict held-out rush cash** (section 6 item 3, the leave-one-match-out fit of 4.2):
  ``dataset_tables.loo_fit`` per ``mode/ruleset`` group of the kept matches (never pooled) with the same rank filter
  for the training tables, the pooled coverage, the fold spread and ``opponent.cash_model.loo_verdict`` (coverage >= 0.85,
  ``rush_income_mult`` spread <= 0.20). ``loo_fit`` scores every rush of the held-out match, whoever sent it.

Output: the markdown report on stdout and in ``--md`` (default ``DIR/pro_holdout.md``), the JSON report in ``--json``
(default ``DIR/pro_holdout.json``). Deterministic (folds in match-id order, no RNG); no engine forks, no match runs.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from bloonsim.maps_ai import probook as PB
from bloonsim.maps_ai.simscore import GRID_PX, MIN_SEP_PX
from bloonsim.trace import dataset_tables as DT

#: check 1 targets (section 6 item 1): median <= GRID_PX and p90 <= MIN_SEP_PX
TOL_MEDIAN_PX = float(GRID_PX)
TOL_P90_PX = float(MIN_SEP_PX)
GROUP = PB.GROUP
REPORT_VERSION = 1


# ------------------------------------------------------------------------------------------------------------------
# helpers
def kept_matches(recs: Sequence[dict[str, Any]], rank_max: int | None = None,
                 group: str | Sequence[str] | None = None, pro_rooms: str | None = DT.PRO_ROOMS
                 ) -> tuple[list[dict[str, Any]], dict[str, tuple[int, ...]]]:
    """The human matches (of ``group`` when given: one name or a comma list) with at least one pro slot
    (``dataset_tables.pro_slots``: a pro arena room, then the optional rank filter; judged as the pro tables judge
    it: later recordings of one match left out, a roomless trace by its replay twin's room), sorted by match id, and
    their kept slots."""
    groups = None if group is None else set(PB.split_groups(group))
    dups = DT.duplicates(recs)
    rooms = DT.known_rooms(recs, dups)
    keep: dict[str, tuple[int, ...]] = {}
    out = []
    for r in recs:
        if (r.get("kind") not in DT.HUMAN_KINDS or (groups is not None and DT.group_of(r) not in groups)
                or r["match_id"] in dups):
            continue
        s = DT.pro_slots({**r, "room": rooms.get(r["match_id"])}, rank_max, pro_rooms)
        if s:
            keep[r["match_id"]] = s
            out.append(r)
    out.sort(key=lambda r: r["match_id"])
    return out, keep


def stats(dists: Sequence[float]) -> dict[str, Any]:
    """``n``, ``median``, ``p90`` (numpy linear quantiles), ``mean``, ``max``, the shares within the two tolerances
    and ``pass`` (median <= 8 and p90 <= 20); the statistics None without a distance."""
    a = np.asarray(list(dists), dtype=float)
    if a.size == 0:
        return {"n": 0, "median": None, "p90": None, "mean": None, "max": None, "within_median_tol": None,
                "within_p90_tol": None, "pass": None}
    med, p90 = float(np.quantile(a, 0.5)), float(np.quantile(a, 0.9))
    return {"n": int(a.size), "median": med, "p90": p90, "mean": float(a.mean()), "max": float(a.max()),
            "within_median_tol": float((a <= TOL_MEDIAN_PX + 1e-9).mean()),
            "within_p90_tol": float((a <= TOL_P90_PX + 1e-9).mean()),
            "pass": bool(med <= TOL_MEDIAN_PX + 1e-9 and p90 <= TOL_P90_PX + 1e-9)}


def nearest(book: Mapping[str, Any], map_name: str, side: str, tower: str, x: float, y: float
            ) -> tuple[float, int, list[float]] | None:
    """(distance, index k, spot) of the nearest spot of ``tower`` on ``map_name`` / ``side`` of ``book`` (first on
    ties), None when the book has no such spot."""
    spots = ((book.get("maps") or {}).get(map_name) or {}).get(side, {}).get(tower) or []
    best = None
    for k, (sx, sy) in enumerate(spots):
        d = math.hypot(float(x) - float(sx), float(y) - float(sy))
        if best is None or d < best[0] - 1e-12:
            best = (d, k, [float(sx), float(sy)])
    return best


def _source(book: Mapping[str, Any], map_name: str, side: str, tower: str, k: int) -> str:
    cl = (((book.get("pro") or {}).get("clusters") or {}).get(map_name) or {}).get(side, {}).get(tower) or []
    for c in cl:
        if c.get("k") == k:
            return str(c.get("side_source"))
    return "base"


def _is_pro_source(src: Any) -> bool:
    """A spot the recorded placements made: a data cluster, its mirror or a transfer (not a base book spot)."""
    return src in ("data", "mirror") or str(src).startswith("transfer:")


# ------------------------------------------------------------------------------------------------------------------
# check 1
def book_holdout(recs: Sequence[dict[str, Any]], geo: PB.Geometry, base: Mapping[str, Any], *,
                 baselines: Mapping[str, Mapping[str, Any]] | None = None, group: str = GROUP,
                 rank_max: int | None = None, pro_rooms: str | None = DT.PRO_ROOMS,
                 min_support: float = PB.MIN_SUPPORT, min_matches: int = PB.MIN_MATCHES) -> dict[str, Any]:
    """Check 1 (module docstring): leave-one-match-out over the kept matches of ``group`` (a comma list is pooled,
    as ``build --pro`` pools it); ``geo`` / ``base`` / ``baselines`` as ``probook.build_pro_book`` takes them
    (``baselines``: name -> book; default ``{"base": base}``). The training rows are already filtered here
    (:func:`kept_matches`), so the book is built without its own rank filter."""
    baselines = dict(baselines) if baselines is not None else {"base": base}
    rs, keep = kept_matches(recs, rank_max, group, pro_rooms)
    rows = DT.placements(rs, keep)
    by_match: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_match[r["match_id"]].append(r)
    scored: list[dict[str, Any]] = []
    folds = []
    for m in [r["match_id"] for r in rs]:
        train = [r for r in rows if r["match_id"] != m]
        book = PB.build_pro_book(train, base, geo, min_support=min_support, min_matches=min_matches, group=group,
                                 rank_max=None)
        fold_rows = []
        for r in by_match.get(m, []):
            got = nearest(book, r["map"], r["side"], r["tower"], r["x"], r["y"])
            e = {k: r[k] for k in ("match_id", "slot", "map", "side", "tower", "ordinal", "x", "y", "r", "rank",
                                   "weight", "kept")}
            e["covered"] = got is not None
            e["dist"] = None if got is None else round(got[0], 6)
            e["k"] = None if got is None else got[1]
            e["spot"] = None if got is None else got[2]
            e["source"] = None if got is None else _source(book, r["map"], r["side"], r["tower"], got[1])
            e["baselines"] = {}
            for name, bk in baselines.items():
                b = nearest(bk, r["map"], r["side"], r["tower"], r["x"], r["y"])
                e["baselines"][name] = None if b is None else round(b[0], 6)
            fold_rows.append(e)
        pro = book["pro"]
        folds.append({"match_id": m, "train_matches": len({r["match_id"] for r in train}), "train_rows": len(train),
                      "rebuilt_maps": list(pro["maps"]),
                      "pro_spots": sum(1 for sides in pro["clusters"].values() for ts in sides.values()
                                       for cs in ts.values() for c in cs if _is_pro_source(c.get("side_source"))),
                      "placements": len(fold_rows), "uncovered": sum(1 for e in fold_rows if not e["covered"]),
                      "stats": stats([e["dist"] for e in fold_rows if e["covered"]])})
        scored += fold_rows
    cov = [e for e in scored if e["covered"]]
    by_key: dict[str, list[float]] = defaultdict(list)
    by_src: dict[str, list[float]] = defaultdict(list)
    for e in cov:
        by_key[f"{e['map']}/{e['side']}/{e['tower']}"].append(e["dist"])
        by_src[e["source"]].append(e["dist"])
    base_out = {}
    for name in baselines:
        pairs = [(e["dist"], e["baselines"][name]) for e in cov if e["baselines"][name] is not None]
        mine, theirs = stats([p[0] for p in pairs]), stats([p[1] for p in pairs])
        smaller = None
        if pairs:
            smaller = bool(mine["median"] < theirs["median"] and mine["p90"] < theirs["p90"])
        base_out[name] = {"all": stats([e["baselines"][name] for e in scored if e["baselines"][name] is not None]),
                          "paired": {"pro": mine, name: theirs}, "pro_smaller": smaller,
                          "uncovered": sum(1 for e in scored if e["baselines"][name] is None)}
    return {"group": group, "matches": [r["match_id"] for r in rs], "placements": len(scored),
            "covered": len(cov), "uncovered": len(scored) - len(cov), "min_support": min_support,
            "min_matches": min_matches,
            "tolerance": {"median_px": TOL_MEDIAN_PX, "p90_px": TOL_P90_PX},
            "stats": stats([e["dist"] for e in cov]),
            "by_key": {k: stats(v) for k, v in sorted(by_key.items())},
            "by_source": {k: stats(v) for k, v in sorted(by_src.items())},
            "baselines": base_out, "folds": folds, "rows": scored}


# ------------------------------------------------------------------------------------------------------------------
# check 3
def priors_holdout(recs: Sequence[dict[str, Any]], *, rank_max: int | None = None,
                   pro_rooms: str | None = DT.PRO_ROOMS, groups: Sequence[str] | None = None,
                   **loo_kw: Any) -> dict[str, Any]:
    """Check 3 (module docstring): ``{group: loo_fit result + "verdict" (the refusal reasons, [] = accepted)}`` over
    the kept matches, one fit per group (never pooled); ``loo_kw`` goes to ``dataset_tables.loo_fit`` (``base`` /
    ``fit`` / ``priors_of`` in tests)."""
    from bloonsim.opponent.cash_model import loo_verdict

    rs, _ = kept_matches(recs, rank_max, None, pro_rooms)
    names = sorted({DT.group_of(r) for r in rs}) if groups is None else list(groups)
    out = {}
    for g in names:
        res = DT.loo_fit(rs, g, tables_kw={"rank_max": rank_max}, **loo_kw)
        res["verdict"] = loo_verdict(res)
        out[g] = res
    return out


# ------------------------------------------------------------------------------------------------------------------
def report(recs: Sequence[dict[str, Any]], geo: PB.Geometry, base: Mapping[str, Any], *,
           baselines: Mapping[str, Mapping[str, Any]] | None = None, group: str = GROUP,
           rank_max: int | None = None, pro_rooms: str | None = DT.PRO_ROOMS,
           min_support: float = PB.MIN_SUPPORT, min_matches: int = PB.MIN_MATCHES,
           dataset: Mapping[str, Any] | None = None, **loo_kw: Any) -> dict[str, Any]:
    """Both checks and the filter / dataset header (the JSON report)."""
    human = [r for r in recs if r.get("kind") in DT.HUMAN_KINDS]
    ranks = [DT._player(r, s).get("rank") for r in human for s in (0, 1)]
    return {"version": REPORT_VERSION, "dataset": dict(dataset or {}),
            "filter": {"pro_rooms": pro_rooms, "rank_max": rank_max, "all_ranks": rank_max is None},
            "players": {"human_matches": len(human), "room_matches": len(kept_matches(recs, None, None, pro_rooms)[0]),
                        "ranked": sum(1 for k in ranks if k is not None),
                        "unranked": sum(1 for k in ranks if k is None),
                        "top": sum(1 for k in ranks if k is not None and int(k) <= DT.PRO_RANK_MAX)},
            "book": book_holdout(recs, geo, base, baselines=baselines, group=group, rank_max=rank_max,
                                 pro_rooms=pro_rooms, min_support=min_support, min_matches=min_matches),
            "priors": priors_holdout(recs, rank_max=rank_max, pro_rooms=pro_rooms, **loo_kw)}


def _f(x: Any, nd: int = 1) -> str:
    if x is None:
        return "-"
    if isinstance(x, bool):
        return "yes" if x else "no"
    if isinstance(x, float):
        return f"{x:.{nd}f}"
    return str(x)


def _pct(x: Any) -> str:
    return "-" if x is None else f"{100.0 * float(x):.0f} %"


def _stat_row(label: str, s: Mapping[str, Any]) -> str:
    return (f"| {label} | {s['n']} | {_f(s['median'])} | {_f(s['p90'])} | {_pct(s['within_median_tol'])} | "
            f"{_pct(s['within_p90_tol'])} | {_f(s['pass'])} |")


def markdown(rep: Mapping[str, Any]) -> str:
    """The markdown report."""
    from bloonsim.opponent.cash_model import loo_table

    b, flt, pl = rep["book"], rep["filter"], rep["players"]
    tol = b["tolerance"]
    head = f"| | n | median px | p90 px | <= {tol['median_px']:g} px | <= {tol['p90_px']:g} px | pass |"
    sep = "|---|---|---|---|---|---|---|"
    out = ["# Pro hold-out validation (checks 1 and 3)", ""]
    ds = rep.get("dataset") or {}
    if ds:
        out.append("Dataset: " + ", ".join(f"{k} `{v}`" for k, v in ds.items()) + ".")
    if flt.get("pro_rooms"):
        out.append(f"Match filter: pro arena rooms ({flt['pro_rooms']}); Card Battle / Defense and matches without a "
                   "room never enter.")
    else:
        out.append("**Match filter: `--all-rooms` was used: every human match enters, whatever its room. These "
                   "numbers are plumbing, not pro evidence.**")
    if flt["rank_max"] is not None:
        out.append(f"Player filter: leaderboard rank <= {flt['rank_max']} (players without a rank never enter).")
    out.append(f"Human matches {pl['human_matches']}, in the filter's rooms {pl.get('room_matches', '-')}; players "
               f"ranked {pl['ranked']}, unranked {pl['unranked']}, top-{DT.PRO_RANK_MAX} {pl['top']}.")
    if not b["matches"] and not rep["priors"]:
        out.append("No match passes the filter: both checks are empty.")
    out += ["", f"## Check 1: the pro book reproduces held-out placements ({b['group']})", "",
            f"Leave-one-match-out over {len(b['matches'])} matches; book = `probook.build_pro_book` of the other "
            f"matches on `book_sim.json` (no scorer), min support {b['min_support']:g}, min matches "
            f"{b['min_matches']}. Placements {b['placements']}, covered {b['covered']}, uncovered (no spot of the "
            f"type on that side) {b['uncovered']}. Target: median <= {tol['median_px']:g} px and p90 <= {tol['p90_px']:g} px, "
            "strictly below the baselines.", "", head, sep, _stat_row("pro book", b["stats"])]
    for name, v in b["baselines"].items():
        out.append(_stat_row(f"{name} (all, {v['uncovered']} uncovered)", v["all"]))
    out.append("")
    for name, v in b["baselines"].items():
        p = v["paired"]
        out.append(f"Paired with {name} ({p['pro']['n']} placements both cover): pro median {_f(p['pro']['median'])}"
                   f" / p90 {_f(p['pro']['p90'])} px vs {_f(p[name]['median'])} / {_f(p[name]['p90'])} px; pro "
                   f"strictly smaller: {_f(v['pro_smaller'])}.")
    out += ["", "Per fold (pro spots = data / mirror / transfer spots of the fold's book):", "",
            "| held-out | train matches | rebuilt maps | pro spots | placements | uncovered | "
            "median px | p90 px | pass |", "|---|---|---|---|---|---|---|---|---|"]
    for f in b["folds"]:
        s = f["stats"]
        out.append(f"| {f['match_id']} | {f['train_matches']} | {', '.join(f['rebuilt_maps']) or '-'} | "
                   f"{f['pro_spots']} | {f['placements']} | {f['uncovered']} | {_f(s['median'])} | {_f(s['p90'])} | "
                   f"{_f(s['pass'])} |")
    out += ["", "Per nearest spot's `side_source` (`base` = map not rebuilt):", "", head, sep]
    out += [_stat_row(k, s) for k, s in b["by_source"].items()]
    out += ["", "Per map / side / tower:", "", head, sep]
    out += [_stat_row(k, s) for k, s in b["by_key"].items()]
    out += ["", "## Check 3: leave-one-match-out priors coverage", ""]
    if not rep["priors"]:
        out.append("No group with a kept match.")
    for g, res in rep["priors"].items():
        v = res["verdict"]
        out += [f"### {g}", "", "```", loo_table(res), "```", "",
                "Verdict (coverage >= 0.85, rush_income_mult spread <= 0.20): "
                + ("accepted" if not v else "refused: " + "; ".join(v)) + ".", ""]
    return "\n".join(out).rstrip() + "\n"


def _json_default(o: Any) -> Any:
    if isinstance(o, (np.floating, np.integer)):
        return o.item()
    if isinstance(o, (set, tuple)):
        return list(o)
    raise TypeError(f"not JSON serialisable: {type(o).__name__}")


def main(argv: Sequence[str] | None = None, *, geo: PB.Geometry | None = None, base: Mapping[str, Any] | None = None,
         baselines: Mapping[str, Mapping[str, Any]] | None = None) -> int:
    """The CLI (module docstring); ``geo`` / ``base`` / ``baselines`` default to the game data, ``book_sim.json``
    and ``{book.json, book_sim.json}`` (tests pass stubs)."""
    from bloonsim.maps_ai import book as BK
    from bloonsim.trace import dataset as DS

    ap = argparse.ArgumentParser(prog="tools/pro_holdout.py", description=__doc__.split("\n")[0])
    ap.add_argument("--dataset", type=Path, default=None, help="dataset dir with matches.jsonl (default real_matches)")
    ap.add_argument("--pro-rooms", default=DT.PRO_ROOMS, help="pro arena room names, exact, comma-separated (default %(default)s)")
    ap.add_argument("--all-rooms", action="store_true", help="no room gate (every human match: plumbing)")
    ap.add_argument("--rank-max", type=int, default=None, help="optional leaderboard rank filter (default off)")
    ap.add_argument("--all-ranks", action="store_true", help="no rank filter (the default; kept as an alias)")
    ap.add_argument("--group", default=GROUP, help="check 1's group(s), a comma list pooled as build --pro pools "
                                                   "it (default %(default)s); check 3 runs per group")
    ap.add_argument("--min-support", type=float, default=PB.MIN_SUPPORT)
    ap.add_argument("--min-matches", type=int, default=PB.MIN_MATCHES)
    ap.add_argument("--json", type=Path, default=None, help="JSON report (default DIR/pro_holdout.json)")
    ap.add_argument("--md", type=Path, default=None, help="markdown report (default DIR/pro_holdout.md)")
    a = ap.parse_args(list(argv) if argv is not None else None)
    ds = (a.dataset or BK._default_dataset()).resolve()
    recs = DS.load_matches(ds)
    if not recs:
        print(f"empty dataset: {ds} (no matches.jsonl; build it with tools/build_dataset.py)")
        return 1
    if geo is None:
        from bloonsim.data.gamedata import load_game_data

        geo = PB.GameGeometry(load_game_data())
    if base is None:
        base = BK.load_book(BK.BOOK_SIM_PATH)
    if baselines is None:
        baselines = {"book.json": BK.load_book(BK.BOOK_PATH), "book_sim.json": BK.load_book(BK.BOOK_SIM_PATH)}
    rank_max = None if a.all_ranks else a.rank_max
    dataset = {"dir": str(ds), "matches": len(recs), "manifest_sha256": PB.manifest_sha256(ds)}
    rep = report(recs, geo, base, baselines=baselines, group=a.group, rank_max=rank_max,
                 pro_rooms=None if a.all_rooms else a.pro_rooms, min_support=a.min_support,
                 min_matches=a.min_matches, dataset=dataset)
    md = markdown(rep)
    print(md, end="")
    jp, mp = a.json or ds / "pro_holdout.json", a.md or ds / "pro_holdout.md"
    jp.write_text(json.dumps(rep, indent=1, sort_keys=True, default=_json_default) + "\n", encoding="utf-8")
    mp.write_text(md, encoding="utf-8")
    print(f"\nwrote {jp} and {mp}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
