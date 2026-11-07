"""Selective popping: "should we avoid popping X?" (doc removed 2026-11-06).

Two whole-match forks run the same future:

* **A**: normal targeting;
* **B**: on ``side``'s field, bloons of the types ``X`` are excluded (``mode="target"``: no tower picks them as a
  target, stray projectiles/AoE can still hit them; ``mode="immune"``: they take no damage at all), optionally with
  alternative targeting modes for some towers.

Nobody is kept alive: the forks are a race, scored by who dies first (:class:`RaceOutcome.score`): a win beats a
draw beats a loss; among losses the later death is better, among wins the earlier kill, and within a draw the
larger lives margin (ours minus theirs) at the horizon. ``avoid`` is true when B scores better than A.
Optional incoming sends (``rush``) and scripted actions of either player are applied to both forks.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Sequence

from bloonsim.analysis._core import BatchStats, ForkJob, ForkResult, as_state, get_gd, run_jobs, secs_to_ticks
from bloonsim.analysis.sends import Rush, RushOption

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.actions import Action
    from bloonsim.match.state import MatchState


@dataclass(slots=True)
class RaceOutcome:
    side: int
    result: ForkResult

    @property
    def winner(self) -> int | None:
        dead = self.result.dead
        if dead[self.side] and dead[1 - self.side]:
            return None
        if dead[1 - self.side]:
            return self.side
        if dead[self.side]:
            return 1 - self.side
        return None

    @property
    def our_lives(self) -> int:
        return self.result.lives_end[self.side]

    @property
    def their_lives(self) -> int:
        return self.result.lives_end[1 - self.side]

    @property
    def our_lives_lost(self) -> int:
        return self.result.lives_lost[self.side]

    @property
    def score(self) -> tuple:
        r = self.result
        if self.winner == self.side:
            return (1, -(r.death_tick[1 - self.side] or 0), 0)
        if self.winner == 1 - self.side:
            return (-1, r.death_tick[self.side] or 0, 0)
        return (0, 0, self.our_lives - self.their_lives)

    def describe(self) -> str:
        w = self.winner
        if w == self.side:
            return f"win at tick {self.result.death_tick[1 - self.side]}"
        if w is not None:
            return f"loss at tick {self.result.death_tick[self.side]}"
        return f"no death by tick {self.result.end_tick}: lives {self.our_lives} vs {self.their_lives}"


@dataclass(slots=True)
class SelectivePopReport:
    side: int
    types: tuple[str, ...]
    mode: str
    avoid: bool
    normal: RaceOutcome
    excluded: RaceOutcome
    stats: BatchStats
    latency_s: float

    def summary(self) -> dict[str, Any]:
        return {"avoid": self.avoid, "types": self.types, "mode": self.mode,
                "normal": self.normal.describe(), "excluded": self.excluded.describe(),
                "normal_lives_lost": self.normal.our_lives_lost, "excluded_lives_lost": self.excluded.our_lives_lost,
                "latency_s": round(self.latency_s, 3)}


def should_avoid_popping(state: "MatchState", side: int, types: str | Sequence[str], gd: "GameData | None" = None,
                         *, horizon_s: float = 60.0, mode: str = "target", rush: Rush | RushOption | None = None,
                         scripted: Sequence[tuple[float, int, "Action"]] = (),
                         alternative_targeting: dict[int, str] | None = None, workers: int | None = None,
                         cache: bool = True) -> SelectivePopReport:
    """Compare a fork with normal targeting against one where ``side``'s towers leave ``types`` alone.

    ``rush``: sends of the opponent applied in both forks (bought through the queue, opponent given the cash).
    ``scripted``: ``(seconds after the fork point, player, action)`` in both forks.
    ``alternative_targeting``: ``{tower_id: mode}`` applied (SetTargeting) at the fork point in fork B only."""
    from bloonsim.match.actions import SetTargeting

    t0 = time.perf_counter()
    ms = as_state(state)
    gd = get_gd(gd)
    tps = (types,) if isinstance(types, str) else tuple(types)
    timed = tuple((secs_to_ticks(s), p, a) for s, p, a in scripted)
    r = rush.rush if isinstance(rush, RushOption) else rush
    common: dict[str, Any] = dict(defender=side, horizon_ticks=secs_to_ticks(horizon_s), stop="horizon",
                                  keep_attacker_alive=False, react_tower_boost=False)
    if r is not None:
        start = secs_to_ticks(r.start_s)
        common.update(sends=r.sends, start_tick_offset=start,
                      not_before=tuple(secs_to_ticks(x) for x in r.not_before_s),
                      boost_offset=start if r.boost else None)
    alt = tuple((0, side, SetTargeting(tid, m)) for tid, m in sorted((alternative_targeting or {}).items()))
    job_a = ForkJob(timed=timed, tag="normal", **common)
    job_b = ForkJob(timed=alt + timed, exclude_types=tps if mode != "none" else (), exclude_mode=mode
                    if mode != "none" else "target", tag="excluded", **common)
    st = BatchStats()
    ra, rb = run_jobs(ms, gd, [job_a, job_b], workers=workers, cache=cache, stats=st)
    a, b = RaceOutcome(side, ra), RaceOutcome(side, rb)
    return SelectivePopReport(side=side, types=tps, mode=mode, avoid=b.score > a.score, normal=a, excluded=b,
                              stats=st, latency_s=time.perf_counter() - t0)
