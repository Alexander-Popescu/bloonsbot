"""The W3 opponent package by its SPEC names (docs/SPEC.md §2.2), or the stand-ins of ``_stubs.py`` while it is
absent. ``STUBBED`` says which; the decision record logs it.

TODO(W3): once ``bloonsim/opponent/`` is merged, drop the ``except`` branch and ``_stubs.py``'s opponent half.
"""

from __future__ import annotations

try:
    from bloonsim.opponent.belief import Belief, ObservedEvent
    from bloonsim.opponent.policy import OpponentPolicy, make_policy
    from bloonsim.opponent.sends import affordable_rushes
    from bloonsim.opponent.types import ROUND_BANDS, DefenderType, load_types

    STUBBED = False
except ImportError:  # the opponent package is not on this branch yet
    from bloonsim.search._stubs import (ROUND_BANDS, Belief, DefenderType, ObservedEvent,  # noqa: F401
                                        affordable_rushes, load_types, make_policy)

    OpponentPolicy = None  # type: ignore[assignment,misc]
    STUBBED = True


def band_of(rnd: int) -> int:
    """The index of ``rnd``'s round band in :data:`ROUND_BANDS`."""
    r = int(rnd)
    for i, (lo, hi) in enumerate(ROUND_BANDS):
        if lo <= r <= hi:
            return i
    return len(ROUND_BANDS) - 1 if r > 0 else 0


__all__ = ["Belief", "DefenderType", "ObservedEvent", "OpponentPolicy", "ROUND_BANDS", "STUBBED",
           "affordable_rushes", "band_of", "load_types", "make_policy"]
