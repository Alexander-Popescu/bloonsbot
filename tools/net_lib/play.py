"""The fast game loop of two :class:`~net_lib.env.NetPlayer` s: the arena's game (``league_lib.arena.play``: its rules,
seat rule by the seed, memory visibility, the C++ engine) without its per-6-tick observation: every
:data:`~net_lib.env.DECIDE_TICKS` the state is exported once, both players decide on it, their actions are stamped
for their landing ticks and the engine runs the next ticks in one call. Ends at a death or at the start of round
``max_round + 1``."""

from __future__ import annotations

import time
from typing import Any


def play(a: dict, b: dict, map_name: str, seed: int, max_round: int = 20, arena: Any = None,
         full: bool = False) -> dict:
    """One game of spec ``a`` against spec ``b`` (both ``kind: net``). ``{"winner": 0 (a) | 1 (b) | None, "round",
    "tick", "lives": [a, b], "seconds", "time": {"step", "export", "obs", "mask", "forward", "act"}, "stats": [a, b]
    (``NetPlayer.stats``)}``. ``arena``:
    ``ladder_lib.search.arena()``'s (gd, mode, ruleset), read once by the caller. The state is exported without its
    bloons (``Rollout.light_state``; the players read theirs with ``Rollout.alive_bloons``); ``full``: with them
    (``tools/net.py speed --check``)."""
    from bloonsim.fast import Rollout
    from bloonsim.fast.rollout import StopWhen
    from bloonsim.league import game as G
    from bloonsim.match.config import MatchConfig, visibility_preset
    from bloonsim.match.match import new_state

    from league_lib.arena import _loadout

    from ladder_lib.search import arena as _arena

    from net_lib.env import DECIDE_TICKS

    t0, seed = time.perf_counter(), int(seed)
    gd, mode, ruleset = arena or _arena()
    sa, a_side = seed % 2, ("left", "right")[(seed // 2) % 2]  # arena.play's rule
    other = "right" if a_side == "left" else "left"
    specs, sides = ((a, b), (a_side, other)) if sa == 0 else ((b, a), (other, a_side))
    players = [G.make_player(s, gd, seed * 2 + i) for i, s in enumerate(specs)]
    los = (_loadout(specs[0], gd), _loadout(specs[1], gd))
    lottery = any(len(lo.towers) > int(getattr(gd.rules, "selectable_tower_count", 3) or 3) for lo in los)
    cfg = MatchConfig(map_name=str(map_name), loadouts=los, seed=seed // 4, map_sides=sides, mode=mode,
                      ruleset=ruleset, visibility=visibility_preset("memory"), core="cpp_full",
                      lottery_tower=lottery, round_complete_transit_ticks=G.rc_transit())
    r = Rollout(new_state(cfg, gd), gd, copy=False, require_native=False)
    for i, p in enumerate(players):
        p.bind_match(None, i)
        p.reset(None)
        p.env.bloons = r.alive_bloons
    stop = StopWhen(round_reached=int(max_round) + 1)
    t_step = t_export = 0.0
    while not r.over and int(r.round) <= int(max_round):
        t = int(r.tick)
        q = time.perf_counter()
        st = r.state if full else r.light_state
        t_export += time.perf_counter() - q
        todo = [(i, lag, x) for i, p in enumerate(players) for lag, x in p.decide(st, t)]
        for i, lag, x in todo:
            r.submit(i, x, at_tick=t + max(1, lag))
        q = time.perf_counter()
        r.step(DECIDE_TICKS, stop=stop)
        t_step += time.perf_counter() - q
    o = r.outcome()
    win = None if o.winner is None else int(o.winner != sa)
    ab = lambda xs: [xs[sa], xs[1 - sa]]  # noqa: E731
    tm = {"step": t_step, "export": t_export,
          **{k: sum(p.env.t[k] for p in players) for k in ("obs", "mask", "act")},
          "forward": sum(p.t_forward for p in players)}
    return {"winner": win, "round": int(o.round), "tick": int(o.tick), "lives": ab(list(o.lives)),
            "seconds": time.perf_counter() - t0, "time": tm, "decisions": sum(p.decisions for p in players),
            "python_ticks": int(r.python_ticks), "stats": ab([p.stats() for p in players])}


__all__ = ["play"]
