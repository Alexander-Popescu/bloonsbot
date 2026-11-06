"""The W3 opponent package by its SPEC names (docs/SPEC.md §2.2): the names the search codes against."""

from __future__ import annotations

from bloonsim.opponent.belief import Belief, ObservedEvent, events_from
from bloonsim.opponent.policy import OpponentPolicy, make_policy
from bloonsim.opponent.sends import affordable_rushes, plausible_rushes, rush_distribution
from bloonsim.opponent.types import ROUND_BANDS, DefenderType, load_types


def band_of(rnd: int) -> int:
    """The index of ``rnd``'s round band in :data:`ROUND_BANDS`."""
    r = int(rnd)
    for i, (lo, hi) in enumerate(ROUND_BANDS):
        if lo <= r <= hi:
            return i
    return len(ROUND_BANDS) - 1 if r > 0 else 0


__all__ = ["Belief", "DefenderType", "ObservedEvent", "OpponentPolicy", "ROUND_BANDS", "affordable_rushes", "band_of",
           "events_from", "load_types", "make_policy", "plausible_rushes", "rush_distribution"]
