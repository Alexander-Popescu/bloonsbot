"""Defence-purchase types shared by the vulnerability finder's fix search (``vulnfinder.fix_with_reactions``), the
decision player's fix needs and the planner's emergency buys.

The legacy homogeneous searches that lived here (``threat_check``, ``fix_search``, ``kill_check``: affordable
homogeneous rushes on the analysis layer's fork jobs) were removed on 2026-10-19 (branch ``dec-inside-out``): the
vulnerability finder (:mod:`.vulnfinder`) and the kill finder (:mod:`.killfinder`) are the only checks.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bloonsim.match.actions import Action


@dataclass(frozen=True, slots=True)
class DefenceCandidate:
    actions: tuple["Action", ...]
    cost: float
    label: str
    kind: str = "extra"  # "plan" (steps of the base build order) | "extra"
    steps: tuple[int, ...] = ()  # base build-order step indices (kind "plan")


@dataclass(slots=True)
class FixReport:
    choice: DefenceCandidate | None
    held_all: bool
    lives_lost: int  # of the choice, summed over the tested threats
    baseline_lost: int
    table: list[tuple[str, float, bool, int]] = field(default_factory=list)  # (label, cost, held_all, lost)
    #: [E10 match 9b fix 8] label -> the earliest death tick of its forks (absent: none died); "-" = no purchase
    deaths: dict[str, int] = field(default_factory=dict)


#: score of an unresolved fork in the fix search (between any real leak and a death)
UNRESOLVED_PENALTY = 1000
DEATH_PENALTY = 10_000
