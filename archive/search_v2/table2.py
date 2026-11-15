"""S7: the search2 table of a version and round (``docs/league/SEARCH_V2.md`` brief S7).

Reads every ``<ladder>/<version>/<loadout>/r<k>/search2/*_r<k>[.<tag>].json`` (one tag, default: every file without
a tag and ``engine-here``) and writes ``<ladder>/<version>/search2_r<k>.md``: per seat and loadout the status and
claim, the best line against the record's P (the judge's) and P_sim, the gap, the flags (``forced_beats_F``, the
longer play, a bound error, P's towers outside the loadout), and the counts over the seats (by claim, the seats
whose best line beats P, the checks' violations summed).

    tools/ladder.py search-table --version V --round K [--loadout own pro ...] [--tag T]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Sequence


def rows_of(vid: str, k: int, loadouts: Sequence[str] | None, tag: str | None) -> list[dict[str, Any]]:
    from ladder_lib.params import ladder_root

    base = Path(ladder_root()) / str(vid)
    out = []
    for lo_dir in sorted(p for p in base.iterdir() if p.is_dir()) if base.is_dir() else []:
        if loadouts and lo_dir.name not in loadouts:
            continue
        d = lo_dir / f"r{int(k)}" / "search2"
        if not d.is_dir():
            continue
        for f in sorted(d.glob(f"*_r{int(k)}*.json")):
            parts = f.name[:-5].split(".")
            ftag = parts[1] if len(parts) > 1 else ""
            if tag is not None and ftag != tag:
                continue
            if tag is None and ftag not in ("", "engine-here"):
                continue
            try:
                res = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(res, dict) or "status" not in res or "fid" not in res or \
                    res.get("status") in ("covers_only", "frontier_only"):
                continue
            sm = res.get("summary") or {}
            vr, vs = sm.get("best_vs_P_record"), sm.get("best_vs_P_sim")
            viol = sum(int((c or {}).get("violated") or 0) for c in (res.get("checks") or {}).values())
            out.append({"seat": res.get("fid"), "loadout": lo_dir.name, "tag": ftag, "status": res.get("status"),
                        "claim": res.get("claim"), "best": (sm.get("best") or {}).get("v"),
                        "best_seed": (sm.get("best") or {}).get("seed"),
                        "P_record": (sm.get("P_record") or {}).get("vector_at_Tc"), "P_sim": sm.get("P_sim"),
                        "vs_record": None if vr is None else vr["diff"], "beats_record": bool(vr and vr["dominates"]),
                        "vs_sim": None if vs is None else vs["diff"], "beats_sim": bool(vs and vs["dominates"]),
                        "gap": res.get("gap"), "forced_beats_F": res.get("forced_beats_F"),
                        "longer": (sm.get("longer") or {}).get("longer_play") if sm.get("longer") else None,
                        "bound_error": bool(res.get("bound_error")), "violations": viol,
                        "pro_not_in_loadout": sm.get("pro_towers_outside_loadout"),
                        "lottery": sm.get("pro_lottery_dropped"), "cache_hit": res.get("cache_hit"),
                        "whole_beats": (sm.get("best") or {}).get("beats_P_whole"),
                        "p_only": bool(res.get("p_only")), "wall_s": res.get("wall_s")})
    return out


def main_table2(argv: Sequence[str] | None = None) -> int:
    from bloonsim.league import game as G

    from ladder_lib.params import ladder_root

    ap = argparse.ArgumentParser(prog="tools/ladder.py search-table", description="S7: the search table of a round.")
    ap.add_argument("--version", required=True)
    ap.add_argument("--round", type=int, required=True, dest="k")
    ap.add_argument("--loadout", nargs="*", default=None)
    ap.add_argument("--tag", default=None)
    a = ap.parse_args(list(argv) if argv is not None else None)
    vid = str(G.resolve_version(a.version).get("id"))
    rows = rows_of(vid, a.k, a.loadout, a.tag)
    lines = [f"# search2, round {a.k} (version {vid}, tag {a.tag if a.tag is not None else 'none / engine-here'})", "",
             "| seat | loadout | claim | best | P record (at Tc) | best - P record | P_sim | best - P_sim | gap | flags |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        flags = [x for x, on in (("P-only seat (P_sim untrusted)", r["p_only"]),
                                 ("forced_beats_F", bool(r["forced_beats_F"])), ("longer_play", bool(r["longer"])),
                                 ("BOUND_ERROR", r["bound_error"]), (f"violations {r['violations']}", r["violations"] > 0),
                                 (f"P towers out {r['pro_not_in_loadout']}", bool(r["pro_not_in_loadout"])),
                                 ("cache", bool(r["cache_hit"])), (f"best is seed {r['best_seed']}", bool(r["best_seed"])))
                 if on]
        lines.append(f"| {r['seat']} | {r['loadout']} | {r['claim']} | {r['best']} | {r['P_record']} | {r['vs_record']} | "
                     f"{r['P_sim']} | {r['vs_sim']} | {r['gap']} | {', '.join(flags)} |")
    by_claim: dict[str, int] = {}
    for r in rows:
        by_claim[str(r["claim"])] = by_claim.get(str(r["claim"]), 0) + 1
    lines += ["", f"Seats {len(rows)}; by claim {json.dumps(by_claim, sort_keys=True)}; best beats the record's P "
              f"{sum(1 for r in rows if r['beats_record'])}; beats P_sim {sum(1 for r in rows if r['beats_sim'])}; "
              f"forced beats F {sum(1 for r in rows if r['forced_beats_F'])}; check violations "
              f"{sum(r['violations'] for r in rows)}; bound errors {sum(1 for r in rows if r['bound_error'])}."]
    out = Path(ladder_root()) / vid / f"search2_r{int(a.k)}.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"-> {out}")
    return 0


__all__ = ["main_table2", "rows_of"]
