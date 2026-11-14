"""The record's round clock on a search rollout (round 5 item 1, ``SearchV2Params.ROUND_CLOCK = "record"``).

The search's root comes from the bot's ladder game, whose rounds start when its own fields clear (later than the
record's on DUAATBU: T(3) 2308 against 2268, T(4) 3408 against 3243). The comparison the owner asked for is the pro
in the same seat receiving the same sends, so under ``"record"`` every rollout of the search plays on the record's
own round starts and round seeds, as the record replays (``league.validity`` base games) do:

* :class:`ClockRollout` wraps a ``fast.Rollout`` (which has ``__slots__``: a proxy, every other attribute is the
  rollout's): ``step`` runs in chunks of at most ``validity.IMPOSE_EVERY_TICKS`` ticks; before each chunk the next
  round's start timer is checked (the observation's ``next_round_in``) and, when it does not fire at the record's
  start tick (none yet, or the simulator's own timer scheduled when the fields cleared), replaced by one that does
  (``validity.impose_round_start``); the record's round seed is applied once per round (``validity.apply_round_seed``).
  ``clone`` returns a ClockRollout on the same clock.
* the imposed clock forbids a line to move a round: a round never starts before the record's tick (clearing faster
  does not bring the next round's bloons or its payouts earlier) and never later (a slower clear does not hold the
  next round back: its bloons come while the last ones are still on the field).

The opponent's inputs are the recorded opponent's, played on the clocked root (``search.pro_line`` for his seat), so
they reach the line at the ticks they reached the pro.
"""

from __future__ import annotations

from typing import Any, Mapping


class ClockRollout:
    """A Rollout on an imposed round clock (module docstring)."""

    __slots__ = ("_r", "starts", "seeds", "_seed_done", "clock_edits")

    def __init__(self, r: Any, starts: Mapping[int, int], seeds: Mapping[int, int] | None = None,
                 done: set | None = None) -> None:
        object.__setattr__(self, "_r", r)
        object.__setattr__(self, "starts", {int(k): int(v) for k, v in starts.items()})
        object.__setattr__(self, "seeds", {int(k): int(v) for k, v in (seeds or {}).items()})
        object.__setattr__(self, "_seed_done", set(done or ()))
        object.__setattr__(self, "clock_edits", 0)

    def __getattr__(self, name: str) -> Any:
        return getattr(object.__getattribute__(self, "_r"), name)

    def __setattr__(self, name: str, value: Any) -> None:
        if name in ClockRollout.__slots__:
            object.__setattr__(self, name, value)
        else:
            setattr(self._r, name, value)

    @property
    def inner(self) -> Any:
        return self._r

    def clone(self) -> "ClockRollout":
        c = ClockRollout(self._r.clone(), self.starts, self.seeds, self._seed_done)
        return c

    def _clock(self) -> None:
        from bloonsim.league.validity import apply_round_seed, impose_round_start

        r = self._r
        if self.seeds:
            apply_round_seed(r, self.seeds, self._seed_done)
        nxt = int(r.round) + 1
        T = self.starts.get(nxt)
        if T is None:
            return
        o = r.observe(0, since_tick=int(r.tick))
        nri = getattr(o, "next_round_in", None)
        tf = None if nri is None else int(r.tick) + int(round(float(nri) * 60.0))
        if tf is None or abs(tf - int(T)) > 2:
            if impose_round_start(r, self.starts, {}):
                self.clock_edits += 1

    def step(self, n: int = 1, *, stop: Any = None) -> int:
        from bloonsim.league.validity import IMPOSE_EVERY_TICKS

        r = self._r
        ran = 0
        n = int(n)
        while ran < n:
            self._clock()
            k = min(n - ran, int(IMPOSE_EVERY_TICKS))
            got = int(r.step(k, stop=stop))
            ran += got
            if got < k or r.stopped or r.over:
                break
        return ran


def clocked(r: Any, starts: Mapping[int, int], seeds: Mapping[int, int] | None = None) -> ClockRollout:
    return r if isinstance(r, ClockRollout) else ClockRollout(r, starts, seeds)


def clock_like(src: Any, r: Any) -> Any:
    """``r`` on ``src``'s clock when ``src`` is clocked (a Rollout built from ``src``'s exported state)."""
    if isinstance(src, ClockRollout) and not isinstance(r, ClockRollout):
        return ClockRollout(r, src.starts, src.seeds, src._seed_done)
    return r


def record_clock(rec: Mapping[str, Any]) -> tuple[dict[int, int], dict[int, int]]:
    """(round -> start engine tick, round -> seed) of a record."""
    from bloonsim.league.validity import record_round_seeds
    from bloonsim.players.pro import record_round_starts

    return dict(record_round_starts(dict(rec))), dict(record_round_seeds(rec))


__all__ = ["ClockRollout", "clock_like", "clocked", "record_clock"]
