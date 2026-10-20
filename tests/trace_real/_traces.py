"""Registry of the real traces the ``tests/trace_real`` tests use, by name (docs/ground_truth/PHASE_A_PLAN_2026-10-19.md
§1 inventory, §5 rules).

A recorded trace is a path relative to the traces root (``tests.conftest.trace_path``: ``$BLOONSIM_TRACES``, else
``game_data/traces`` of the first repository root that has one, so a worktree under ``<main>/wt/`` finds the main
checkout's git-ignored copy). A trace that still has to be recorded is a :class:`PENDING` entry named after the
recording session of the plan (§0: S = Sandbox sitting, P1 / P2 = the two private matches); :func:`needs_trace` then
skips with the session as the reason, and the entry becomes a path in the commit that records the verdict. No test
guesses a value a missing trace would supply.

    from tests.trace_real._traces import needs_trace, path_of
    pytestmark = needs_trace("training_park_practice")
    TRACE = path_of("training_park_practice")
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.conftest import needs_trace as _needs_file
from tests.conftest import trace_path

_PLAN = "docs/ground_truth/PHASE_A_PLAN_2026-10-19.md §0"


@dataclass(frozen=True)
class PENDING:
    """A trace not recorded yet: ``session`` names the recording session that supplies it."""

    session: str

    def __str__(self) -> str:
        return f"pending recording: {self.session} (see {_PLAN})"


TRACES: dict[str, str | PENDING] = {
    # Training (offline). 1: Training + Assault + Tutorial, aborted before round 1; 2: Training + Defense/Practice
    "training_park_assault_aborted": "validation/btdb_20261017_162657_park_Training_m1.btrace",
    "training_park_practice": "validation/btdb_20261017_163257_park_Training_m1.btrace",
    # Sandbox
    "sandbox_v1_apprentice": "btdb_20261016_234936_p95937_m1.btrace",
    "sandbox_snowy_castle": "btdb_20261017_001524_p99111_m1.btrace",
    "sandbox_wattle_resorts": "validation/btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace",
    "sandbox_bloon_circles_heli_v4": "validation/btdb_20261017_213437_bloon_circles_Sandbox_m1.btrace",
    # Battles TV (spectating: both fields mirrors)
    "tv_mine_arena": "battles_tv/btdb_20261017_163720_mine_Arena_m1.btrace",
    "tv_park_arena": "battles_tv/btdb_20261017_170603_park_Arena_m1.btrace",
    "tv_swamp_speed_bananza": "battles_tv/btdb_20261017_164552_swamp_Arena_m1.btrace",
    # to be recorded (plan §0)
    "sandbox_park_session_S": PENDING("session S (Sandbox, park: farm/bank rounds, RHS on camo, sentries, Heli "
                                      "pursuit, track placement, 24+ towers)"),
    "private_park_P1": PENDING("session P1 (private match, park, Assault / Boosts Only, own account hosts, rounds "
                               "15-18)"),
    "private_park_P2": PENDING("session P2 (private match, park, the second account hosts, 6-8 rounds)"),
}


def entry(name: str) -> str | PENDING:
    return TRACES[name]


def path_of(name: str) -> Path | None:
    """The trace's path (it may be missing on this machine), or None for a pending recording."""
    e = TRACES[name]
    return None if isinstance(e, PENDING) else trace_path(e)


def needs_trace(name: str) -> pytest.MarkDecorator:
    """Marker: a recorded trace runs when its file exists (``tests.conftest.needs_trace``: skip, or fail with
    ``BLOONSIM_REQUIRE_TRACES=1``); a pending one is skipped with the recording session as the reason."""
    e = TRACES[name]
    if isinstance(e, PENDING):
        return pytest.mark.skip(reason=str(e))
    return _needs_file(trace_path(e))
