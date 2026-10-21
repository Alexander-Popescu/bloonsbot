"""Wall-clock latency of SearchPlayer decisions with the finders' fork executor (decision/forkpool.py).

Tournaments run the searches inline (results do not depend on wall time); this module plays a match with the
finders' forks on ``workers`` spawn workers (``forkpool.executor_for``; 0 = in-process) and reports what a live bot
would see:

* ``act``: every ``act()`` call (the reflex layer, plus the think it launches, if any);
* ``think``: each threat / kill think (belief build + forks on the pool + result handling);
* ``queries``: wall p50 / p95 per query kind (``SearchPlayer.queries``, decision/queries.py).

History (scoping doc §1.3 (d), verified on branch ``act-queries``): until 2026-10-21 ``measure`` passed a
``decision.executor.PoolExecutor`` as ``SearchPlayer(executor=)``, which is the checkpoint schedule's batch executor
(no ``open``), not the finders' ``fork_executor``; the thinks therefore ran on ``SearchConfig.fork_workers`` (0 for
the default preset) whatever ``workers`` said. :func:`make_player` now builds the finders' executor.

    python -m bloonsim.decision.latency [map] [opponent] [max_round] [workers]
"""

from __future__ import annotations

import sys
import time
from typing import Any


def make_player(gd: Any, workers: int | None, preset_name: str = "default") -> Any:
    """The measured SearchPlayer: ``preset_name`` with the finders' forks on ``workers`` spawn workers of the shared
    pool (``forkpool.executor_for``; 0 / None = in-process), passed as ``fork_executor``."""
    from bloonsim.decision.config import preset
    from bloonsim.decision.forkpool import executor_for
    from bloonsim.decision.player import SearchPlayer

    fx = executor_for(int(workers or 0), gd)
    return SearchPlayer(preset(preset_name), gd=gd, fork_executor=fx)


def measure(map_name: str = "park", opponent: str = "meta", max_round: int | None = 20, workers: int | None = None,
            preset_name: str = "default", seed: int = 1) -> dict[str, Any]:
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision.arena import loadout_towers, make_player as make_opponent
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players

    gd = load_game_data()
    me = make_player(gd, workers, preset_name)
    opp = make_opponent(opponent, gd)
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
    return {"map": map_name, "opponent": opponent, "workers": int(getattr(me._forks, "workers", 0)),
            "result": str(m.result), "match_wall_s": round(wall, 1), "thinks": len(th),
            "think_p50_s": round(walls[len(walls) // 2], 3) if walls else None,
            "think_p95_s": round(walls[int(len(walls) * 0.95)], 3) if walls else None,
            "think_max_s": round(walls[-1], 3) if walls else None,
            "think_over_0.5s": sum(1 for w in walls if w > 0.5), **rep["thinks"]}


def main(argv: list[str] | None = None) -> None:
    a = list(sys.argv[1:] if argv is None else argv)
    res = measure(a[0] if a else "park", a[1] if len(a) > 1 else "meta", int(a[2]) if len(a) > 2 else 20,
                  int(a[3]) if len(a) > 3 else None)
    for k, v in res.items():
        print(f"{k}: {v}")


if __name__ == "__main__":
    main()
