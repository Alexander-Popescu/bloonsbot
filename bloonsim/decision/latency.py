"""Wall-clock latency of SearchPlayer decisions with the persistent worker pool.

Tournaments run the searches inline (results do not depend on wall time); this module plays matches with a
:class:`~bloonsim.decision.executor.PoolExecutor` and reports what a live bot would see:

* ``act``: every ``act()`` call (the reflex layer, plus the think it launches, if any);
* ``think``: each threat / kill think (belief build + forks on the pool + result handling).

    python -m bloonsim.decision.latency [map] [opponent] [max_round] [workers]
"""

from __future__ import annotations

import sys
import time
from typing import Any


def measure(map_name: str = "park", opponent: str = "meta", max_round: int | None = 20, workers: int | None = None,
            preset_name: str = "default", seed: int = 1) -> dict[str, Any]:
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision.arena import loadout_towers, make_player
    from bloonsim.decision.config import preset
    from bloonsim.decision.executor import PoolExecutor
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players

    gd = load_game_data()
    ex = PoolExecutor(gd, workers)
    try:
        me = SearchPlayer(preset(preset_name), gd=gd, executor=ex)
        opp = make_player(opponent, gd)
        cfg = MatchConfig(map_name=map_name, seed=seed, max_round=max_round,
                          loadouts=(Loadout(loadout_towers(me)), Loadout(loadout_towers(opp))))
        m = Match.new(cfg, gd)
        me.bind_match(m, 0)
        slots = (PlayerSlot(me, 6), PlayerSlot(opp, 6))
        start_players(m, slots)  # type: ignore[arg-type]
        t0 = time.perf_counter()
        while m.result is None and m.tick < 3600 * 40:
            drive(m, slots, 600)  # type: ignore[arg-type]
        wall = time.perf_counter() - t0
        rep = me.report()
        th = me.thinks
        walls = sorted(t.wall_s for t in th)
        return {"map": map_name, "opponent": opponent, "workers": ex.workers, "result": str(m.result),
                "match_wall_s": round(wall, 1), "thinks": len(th),
                "think_p50_s": round(walls[len(walls) // 2], 3) if walls else None,
                "think_p95_s": round(walls[int(len(walls) * 0.95)], 3) if walls else None,
                "think_max_s": round(walls[-1], 3) if walls else None,
                "think_over_0.5s": sum(1 for w in walls if w > 0.5), **rep["thinks"]}
    finally:
        ex.close()


def main(argv: list[str] | None = None) -> None:
    a = list(sys.argv[1:] if argv is None else argv)
    res = measure(a[0] if a else "park", a[1] if len(a) > 1 else "meta", int(a[2]) if len(a) > 2 else 20,
                  int(a[3]) if len(a) > 3 else None)
    for k, v in res.items():
        print(f"{k}: {v}")


if __name__ == "__main__":
    main()
