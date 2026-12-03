"""Build ``bloonsim/search/defence_curve.json``: the pro winners' standing defence per round (2026-11-07, owner: "no
overall vision game plan for defence, which it should have").

    PYTHONHASHSEED=0 python3 tools/venv_run.py . tools/build_defence_curve.py [--positions DIR] [--out PATH]

From the positions dataset (``<dataset>/<trace.positions.POSITIONS>/<match_id>.jsonl``): for every match winner (an
aimed-tower winner left out) and round, the
board at that player's last position row of the round; per round the p50 non-farm board value (base cost + the
bought tiers, game-data prices without the ruleset modifier), and per tower type, over the rounds where it was the
winner's main tower (the most invested non-eco tower), the most common (path 0, path 1) tiers.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path


def tower_value(gd, typ: str, p0: int, p1: int) -> float:
    td = gd.towers.get(typ)
    if td is None:
        return 0.0
    v = float(td.base_cost)
    for path, n in ((0, p0), (1, p1)):
        prices = td.upgrade_prices[path] if path < len(td.upgrade_prices) else ()
        v += sum(float(x) for x in prices[: int(n)])
    return v


def main(argv: list[str] | None = None) -> int:
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.economy.sells import ECO_TOWERS
    from bloonsim.opponent.fit import dataset_dir

    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--positions", default=None)
    ap.add_argument("--out", default=str(Path(__file__).resolve().parents[1] / "bloonsim" / "search"
                                         / "defence_curve.json"))
    # [zomg-only] 2026-11-13: only the pro selection (propos.select_records 'pro': the ZOMG room exactly) of the
    # ruleset groups --group enters; before, every positions file in the folder did (285 matches of every pro-word
    # room and ruleset, Play With Fire's cash-rich boards included)
    ap.add_argument("--group", default="Arena/Default",
                    help="ruleset groups (dataset_tables.group_of), comma list; '' = every group")
    a = ap.parse_args(argv)
    from bloonsim.trace import dataset as DS
    from bloonsim.trace import dataset_tables as DT
    from bloonsim.trace import positions as POS
    from bloonsim.trace import propos as PP

    root = Path(a.positions) if a.positions else dataset_dir(None) / POS.POSITIONS
    sel, _ = PP.select_records(DS.load_matches(dataset_dir(None)), rooms="pro")
    groups = {g.strip() for g in str(a.group or "").split(",") if g.strip()}
    keep = {str(r["match_id"]) for r in sel if not groups or DT.group_of(r) in groups}
    # [pool-roles] 2026-11-13: a winner whose loadout holds an aimed tower (paths.POOL_EXCLUDE_TOWERS_AS_OPPONENT) is
    # left out: the simulator's replay of his own play is not trusted (trace.positions.aimed_slots)
    aimed = {str(r["match_id"]): POS.aimed_slots(r) for r in sel}
    n_aimed = 0
    gd = load_game_data()
    values: dict[int, list[float]] = defaultdict(list)
    mains: dict[str, dict[int, Counter]] = defaultdict(lambda: defaultdict(Counter))
    n_matches = 0
    for f in sorted(root.glob("*.jsonl")):
        if f.stem not in keep:
            continue
        last: dict[int, dict] = {}
        winner = None
        with f.open(encoding="utf-8") as fh:
            for line in fh:
                r = json.loads(line)
                if r.get("type") == "header":
                    winner = (r.get("result") or {}).get("winner")
                    continue
                if r.get("type") != "position" or winner is None or int(r.get("player", -1)) != int(winner):
                    continue
                last[int(r.get("round") or 0)] = r
        if not last:
            continue
        if winner is not None and int(winner) in aimed.get(f.stem, ()):
            n_aimed += 1
            continue
        n_matches += 1
        for rnd, r in last.items():
            towers = [t for t in (r.get("boards") or {}).get("me") or [] if str(t[0]) not in ECO_TOWERS]
            vals = [(tower_value(gd, str(t[0]), int(t[1]), int(t[2])), t) for t in towers]
            values[rnd].append(sum(v for v, _t in vals))
            if vals:
                _v, t = max(vals, key=lambda x: x[0])
                mains[str(t[0])][rnd][(int(t[1]), int(t[2]))] += 1

    def p50(xs: list[float]) -> float:
        s = sorted(xs)
        return float(s[len(s) // 2]) if s else 0.0

    out = {"schema": "defence_curve/1", "matches": n_matches,
           "note": f"pro winners ({root.name}; ZOMG room, groups {sorted(groups) or 'all'}; {n_aimed} aimed-tower "
                   "winners left out): p50 non-farm board value "
                   "per round; per main tower type, the most common (path0, path1) tiers per round "
                   "(tools/build_defence_curve.py)",
           "value_p50_by_round": {str(r): round(p50(v), 1) for r, v in sorted(values.items())},
           "main_tiers": {typ: {str(r): list(c.most_common(1)[0][0]) for r, c in sorted(by.items())
                                if sum(c.values()) >= 3}
                          for typ, by in sorted(mains.items())}}
    Path(a.out).write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {a.out}: {n_matches} matches, rounds {len(values)}, main types {len(out['main_tiers'])}")
    print("value p50 r1-10:", {k: v for k, v in out["value_p50_by_round"].items() if int(k) <= 10})
    print("Bloonchipper:", out["main_tiers"].get("Bloonchipper"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
