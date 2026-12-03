"""Pro farm timing: the data behind the economy planner's references (``bloonsim/economy/farm_curve.json``;
economy planner spec §3, doc removed 2026-11-06).

For every pro player-match of the real-match dataset (``propos.select_records(rooms="pro")``): per round, the number
of farms held (``round_state``), the farms' tier sum (the BananaFarm placements and the upgrades of those towers in
``actions``), the tick-within-round of the farm purchases (before the next round start: ``after`` the round start of
the purchase's round, counted in the 360 ticks before the next start as ``late``), the share of farms on the bank path
(tier >= 3 on path 2, the 2-3 / 2-4 banks), and the game length: the final round's quantiles and, per round r, the
remaining rounds of the matches that reached r (``rem_rounds``: the planner's R_rem, a match past r19 continues).

    PYTHONHASHSEED=0 python3 tools/venv_run.py <repo> tools/farm_timing_stats.py [--dataset DIR] [--out FILE]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

OUT = REPO / "bloonsim" / "economy" / "farm_curve.json"
FARM = "BananaFarm"
QS = (0.25, 0.5, 0.75, 0.9)
MAX_ROUND = 40


def quantile(xs: list[float], q: float) -> float:
    """Nearest-rank quantile of ``xs`` (0 when empty)."""
    s = sorted(xs)
    if not s:
        return 0
    i = min(len(s) - 1, max(0, int(-(-q * len(s) // 1)) - 1))
    return s[i]


def summary(xs: list[float]) -> dict[str, float]:
    out: dict[str, float] = {f"p{int(round(q * 100))}": quantile(xs, q) for q in QS}
    out["n"] = len(xs)
    return out


def farm_tiers(rec: dict, p: int) -> list[tuple[int, int, int, int]]:
    """(tick, round, tower id, path) of player ``p``'s farm purchases: path -1 = the placement."""
    farms: set = set()
    out = []
    for a in rec.get("actions") or ():
        if int(a.get("p", -1)) != p:
            continue
        typ = str(a.get("type", ""))
        if typ == "PlaceTower" and a.get("tower_type") == FARM:
            farms.add(a.get("tower"))
            out.append((int(a["tick"]), int(a.get("r", 0)), a.get("tower"), -1))
        elif "Upgrade" in typ and a.get("tower") in farms:
            out.append((int(a["tick"]), int(a.get("r", 0)), a.get("tower"), int(a.get("path", 0) or 0)))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dataset", default=None)
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args(argv)
    from bloonsim.trace import dataset as DS
    from bloonsim.trace.propos import select_records

    ds = Path(a.dataset).expanduser().resolve() if a.dataset else DS.default_dataset_dir()
    sel, _ = select_records(DS.load_matches(ds), "pro")
    held: dict[int, list[float]] = {}
    tiers: dict[int, list[float]] = {}
    banks: dict[int, list[float]] = {}
    late = early = 0
    finals: list[float] = []
    upgrade_kinds: set = set()
    for rec in sel:
        fr = int((rec.get("result") or {}).get("final_round") or len(rec.get("rounds") or ()))
        finals.append(fr)
        starts = {int(x["round"]): int(x["start"][0]) for x in rec.get("rounds") or () if x.get("start")}
        rs = rec.get("round_state") or {}
        for p in (0, 1):
            for k, row in (rs.get(str(p)) or {}).items():
                r = int(k)
                if r <= MAX_ROUND and row.get("farms") is not None:
                    held.setdefault(r, []).append(float(row["farms"]))
            buys = farm_tiers(rec, p)
            upgrade_kinds |= {str(x.get("type")) for x in rec.get("actions") or () if "Upgrade" in str(x.get("type"))}
            lvl: dict = {}
            bi = 0
            for r in range(1, min(fr, MAX_ROUND) + 1):
                end = starts.get(r + 1)
                while bi < len(buys) and (end is None or buys[bi][0] < end):
                    t, br, tid, path = buys[bi]
                    if path < 0:
                        lvl[tid] = [0, 0]
                    elif tid in lvl:
                        lvl[tid][min(1, path)] += 1
                    if end is not None:
                        if end - t <= 360:
                            late += 1
                        else:
                            early += 1
                    bi += 1
                tiers.setdefault(r, []).append(float(sum(sum(v) for v in lvl.values())))
                banks.setdefault(r, []).append(float(sum(1 for v in lvl.values() if v[1] >= 3)))
    rem = {r: [f - r for f in finals if f >= r] for r in range(1, MAX_ROUND + 1)}
    data = {
        "schema": "farm_curve/1",
        "method": ("pro rooms (propos.select_records rooms='pro'), both players; farms held = round_state farms; "
                   "tier sum = BananaFarm placements and their upgrades in actions up to the next round start; banks "
                   "= farms with >= 3 tiers on path 2; late = purchases in the 360 ticks before the next round start; "
                   "rem_rounds[r] = final_round - r over the matches that reached r; nearest-rank quantiles"),
        "dataset": str(ds.name),
        "matches": len(sel),
        "upgrade_action_types": sorted(upgrade_kinds),
        "game_len": summary(finals),
        "purchases_late_share": round(late / max(1, late + early), 3),
        "rounds": {str(r): {"farms": summary(held.get(r, [])), "tiers": summary(tiers.get(r, [])),
                            "banks": summary(banks.get(r, [])), "rem_rounds": summary(rem[r])}
                   for r in range(1, MAX_ROUND + 1) if held.get(r) or tiers.get(r)},
    }
    all_farms = [x for xs in held.values() for x in xs]
    data["farms_held"] = summary(all_farms)
    Path(a.out).write_text(json.dumps(data, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in data.items() if k != "rounds"}, indent=1, sort_keys=True))
    for r in (5, 9, 13, 16, 19, 22):
        print(r, json.dumps(data["rounds"].get(str(r))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
