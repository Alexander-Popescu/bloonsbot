"""Parallel what-if simulations for the bot's analyzers.  [WS5]

``run_what_ifs`` fans jobs out over a ``ProcessPoolExecutor``. Each worker process loads ``GameData`` once
(initializer). Workers inherit it with the fork start method, or reload it from ``(root, mode, ruleset)`` and
check ``fingerprint`` with spawn. A job carries pickled state bytes, a scripted action list and a horizon. The
result is a small summary, not a state. Results come back in job order. ``workers=0`` runs inline (tests,
debugging).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Sequence

from bloonsim.match.actions import StampedAction


@dataclass(frozen=True, slots=True)
class WhatIfJob:
    state_bytes: bytes  # snapshot.to_bytes(state)
    actions: tuple[StampedAction, ...] = ()  # scripted actions for both players
    horizon_ticks: int = 0
    stop_on_first_leak: bool = False
    tag: str = ""  # caller's label (e.g. rush id)


@dataclass(frozen=True, slots=True)
class WhatIfResult:
    tag: str
    end_tick: int
    lives_lost: tuple[int, int]
    first_leak_tick: tuple[int | None, int | None]
    leaked_rbe: tuple[int, int]
    result_winner: int | None
    digest: str
    extra: dict[str, Any] = field(default_factory=dict)


def run_what_if(job: WhatIfJob) -> WhatIfResult:
    """Run one job in this process (uses the process-cached GameData)."""
    raise NotImplementedError("WS5")


def run_what_ifs(jobs: Sequence[WhatIfJob], workers: int | None = None, *, root: str | None = None,
                 mode: str | None = None, ruleset: str | None = None) -> list[WhatIfResult]:
    raise NotImplementedError("WS5")
