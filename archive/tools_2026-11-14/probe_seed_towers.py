"""Round 6 decision 2: which tower types are seed-dependent (``ladder_lib.seeds.seed_dependent_types``).

    tools/probe_seed_towers.py [<mode> <ruleset>]      (default Arena Default)

Prints every tower type of the game data with the RNG-drawing keys found in its data, and the types without any.
"""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.append(str(HERE))


def main(argv: list[str]) -> int:
    from bloonsim.data.gamedata import load_game_data

    from ladder_lib.seeds import seed_dependent_types

    mode = argv[0] if argv else "Arena"
    rs = argv[1] if len(argv) > 1 else "Default"
    gd = load_game_data(None, mode, rs)
    dep = seed_dependent_types(gd)
    for t in sorted(gd.towers):
        print(f"{t}: {'SEED ' + ', '.join(dep[t]) if t in dep else '-'}")
    print(f"seed-dependent: {sorted(dep)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
