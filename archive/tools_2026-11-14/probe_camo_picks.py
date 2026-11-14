"""Round 6 item 7: the camo filter of the targeting picks (``ladder_lib.policy.Policy.picks``) on a real field.

    tools/probe_camo_picks.py --version V --fid F --round K [--loadout own] [--every 30]

Plays the fixture's ladder game to T(K) (``search.replay_main``), then steps round K on a clone (no input of ours),
and at every ``--every`` ticks reads our field: the camo bloons on it, and per standing tower whether it sees camo
(``Policy._sees_camo``), the camo bloons in its range, and whether its picks (First / Last / Strong / Close) differ
with the filter on and off. Prints the counts and the first cases.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.append(str(HERE))


def main(argv: list[str]) -> int:
    from bloonsim.league import game as G

    from ladder_lib.game import safe
    from ladder_lib.params import LADDER_TIER, out_dir
    from ladder_lib.params2 import SearchV2Params
    from ladder_lib.policy import Policy
    from ladder_lib.search import replay_main
    from ladder_lib.search2 import fixture_any

    ap = argparse.ArgumentParser(prog="tools/probe_camo_picks.py")
    ap.add_argument("--version", required=True)
    ap.add_argument("--fid", required=True)
    ap.add_argument("--round", type=int, required=True, dest="k")
    ap.add_argument("--loadout", default="own")
    ap.add_argument("--every", type=int, default=30)
    a = ap.parse_args(argv)
    version = G.resolve_version(a.version)
    vid = str(version.get("id"))
    fx = fixture_any(a.fid, vid, a.loadout)
    sink = Path(out_dir(vid, a.loadout, a.k)) / "search2" / f"{safe(a.fid)}_camo_main.jsonl.gz"
    main_ = replay_main(fx, version, LADDER_TIER, a.loadout, a.k, sink, root_round=a.k)
    gs = main_["gs"]
    me = int(gs.b)
    root = main_["root"]
    pol = Policy(None, gs.gd, SearchV2Params(), [])
    r = root.clone()
    polls = camo_polls = blind_in_range = changed = 0
    cases = []
    blind_types: dict[str, int] = {}
    while int(r.round) <= int(a.k):
        ran = int(r.step(int(a.every)))
        if ran <= 0 or r.over:
            break
        o = r.observe(me, since_tick=int(r.tick))
        bl = list(getattr(o.my_board, "bloons", None) or ())
        polls += 1
        if not any(bool(getattr(b, "camo", False)) for b in bl):
            continue
        camo_polls += 1
        for tv in o.my_board.towers or ():
            if str(getattr(tv, "kind", "tower")) != "tower":
                continue
            if pol._sees_camo(tv):
                continue
            rng = pol._range(str(tv.type_name))
            inr = [b for b in bl if bool(b.camo) and (b.x - tv.x) ** 2 + (b.y - tv.y) ** 2 <= rng * rng]
            if not inr:
                continue
            blind_in_range += 1
            blind_types[f"{tv.type_name} {int(tv.p1)}-{int(tv.p2)}"] = blind_types.get(
                f"{tv.type_name} {int(tv.p1)}-{int(tv.p2)}", 0) + 1
            on = pol.picks(tv, bl)
            pol._camo_cache[(str(tv.type_name), int(tv.p1), int(tv.p2))] = True  # the filter off
            off = pol.picks(tv, bl)
            pol._camo_cache[(str(tv.type_name), int(tv.p1), int(tv.p2))] = False
            if on != off:
                changed += 1
                if len(cases) < 5:
                    cases.append({"tick": int(r.tick), "tower": f"{tv.type_name}#{int(tv.id)} {int(tv.p1)}-{int(tv.p2)}",
                                  "camo_in_range": len(inr), "picks_filtered": on, "picks_unfiltered": off})
    print(f"camo picks {a.fid} round {a.k} ({a.loadout}): polls {polls}, with camo on our field {camo_polls}; "
          f"tower-polls of a tower without camo detection with camo in range {blind_in_range} {blind_types}; "
          f"picks changed by the filter {changed}")
    for c in cases:
        print("  ", c)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
