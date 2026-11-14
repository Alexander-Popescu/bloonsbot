"""Audit of the simulator's tower-type check on placement against the recorded pro placements.

  tools/placement_loadout_audit.py [--dataset real_matches_v8] [--list N]

For every recorded ``PlaceTower`` input of the dataset: is the tower type among the seat's listed towers (the
record's ``players[].towers``, the lottery tower included, which is what ``trace.propos.record_config`` gives the
simulator's ``Loadout``)? Counts by tower type of placements outside it, the Monkey Farmer facts (the record's
mode / ruleset ``LobbyRules.ShouldAllowMonkeyFarmer``, a BananaFarm in the listed towers), and how many recorded
placements ``match.match._do_place``'s type check (the loadout, else the lobby Monkey Farmer through
``match.match.farmer_refusal``) refuses.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from types import SimpleNamespace


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default="real_matches_v8")
    ap.add_argument("--list", type=int, default=20, help="list up to N refused placements")
    a = ap.parse_args()

    from bloonsim.league.paths import datasets_dir
    from bloonsim.match.match import INVENTORY_TOWERS, MONKEY_FARMER, farmer_refusal
    from bloonsim.trace.dataset import INPUTS_DIR, load_matches
    from bloonsim.trace.dataset_tables import NON_PRO_MODES
    from bloonsim.trace.propos import game_data

    ds = Path(a.dataset) if Path(a.dataset).is_absolute() else datasets_dir() / a.dataset
    recs = load_matches(ds)
    n_place = 0
    outside: Counter = Counter()
    outside_seats: dict[str, set] = {}
    farmer_facts: Counter = Counter()
    lottery_used: Counter = Counter()
    refused: dict[str, list] = {"before": [], "after": []}
    rulesets: Counter = Counter()
    for rec in recs:
        mid = str(rec["match_id"])
        f = ds / INPUTS_DIR / f"{mid}.json"
        if not f.is_file():
            continue
        gd = game_data(rec)
        rulesets[(rec.get("mode"), rec.get("ruleset"), bool(gd.rules.should_allow_monkey_farmer))] += 1
        towers = {int(p.get("slot", i)): tuple(p.get("towers") or ()) for i, p in enumerate(rec["players"][:2])}
        lots = {int(p.get("slot", i)): p.get("lottery") for i, p in enumerate(rec["players"][:2])}
        d = json.loads(f.read_text(encoding="utf-8"))
        for e in d.get("actions", ()):
            if e.get("type") != "PlaceTower":
                continue
            n_place += 1
            p = int(e["player"])
            t = (e.get("args") or {}).get("tower")
            lo = towers.get(p, ())
            if lots.get(p) is not None and t == lots.get(p):
                lottery_used[t] += 1
            if t not in lo:
                outside[t] += 1
                outside_seats.setdefault(t, set()).add((mid, p))
                if t in INVENTORY_TOWERS:
                    farmer_facts[(t, "BananaFarm listed" if "BananaFarm" in lo else "no BananaFarm",
                                  f"ShouldAllowMonkeyFarmer={bool(gd.rules.should_allow_monkey_farmer)}")] += 1
            # match.match._do_place's type check, on the record's loadout: before (only the Monkey Farmer as a lobby
            # inventory tower) and after (INVENTORY_TOWERS)
            ms = SimpleNamespace(config=SimpleNamespace(loadouts={p: SimpleNamespace(towers=lo)}))
            for k, inv in (("before", (MONKEY_FARMER,)), ("after", INVENTORY_TOWERS)):
                if t in inv and t not in lo:
                    why = farmer_refusal(ms, gd, p, t)  # type: ignore[arg-type]
                else:
                    why = None if (t in lo and t in gd.towers) else "not in the loadout"
                if why is not None:
                    refused[k].append((mid, p, t, lo, why, e.get("tick"), rec.get("mode"), rec.get("ruleset")))
    print(f"records {len(recs)}; recorded PlaceTower inputs {n_place}")
    print(f"(mode, ruleset, ShouldAllowMonkeyFarmer) -> records: {dict(rulesets)}")
    print(f"placements of the seat's lottery tower: {dict(lottery_used)} (it is in the listed towers)")
    print("placements of a type outside the seat's listed towers (lottery included), by type:")
    for t, n in outside.most_common():
        print(f"  {t}: {n} placements, {len(outside_seats[t])} seats")
    print(f"inventory-tower placements outside the listed towers: {dict(farmer_facts)}")
    for k in ("before", "after"):
        rf = refused[k]
        pro = [r for r in rf if r[6] not in NON_PRO_MODES]
        print(f"refused by the simulator's type check {k}: {len(rf)} ({len(pro)} outside the non-pro modes "
              f"{NON_PRO_MODES})")
        by_seat: Counter = Counter()
        for mid, p, t, lo, why, _tick, mode, rs in rf:
            by_seat[(mid, p, mode, rs, lo)] += 1
        print("  per seat (match, slot, mode, ruleset, listed towers): refused placements, types")
        for s, n in sorted(by_seat.items()):
            types = sorted({r[2] for r in rf if (r[0], r[1]) == s[:2]})
            print(f"    {s}: {n} {types}")
        for r in rf[:a.list]:
            print(f"  {r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
