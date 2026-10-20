"""Registry of the real traces the ``tests/trace_real`` tests use (docs/ground_truth/PHASE_A_PLAN_2026-10-19.md §5).

``TRACES`` maps a key to a path relative to the traces root (``tests.conftest.trace_path``), or to ``PENDING(reason)``
for a recording that does not exist yet. ``needs(key)`` is the marker: ``needs_trace`` for a recorded trace (skips,
or fails under ``BLOONSIM_REQUIRE_TRACES=1``, when the git-ignored file is absent) and a plain skip naming the
recording session for a pending one. The constant is filled in the commit that records the verdict; no test guesses
a value a missing trace would supply.

Branch ``sim-a-econ`` owns the keys below; ``sim-a0-diff`` creates the same registry (the coordinator merges them).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.conftest import needs_trace, trace_path

PLAN = "docs/ground_truth/PHASE_A_PLAN_2026-10-19.md section 0"


@dataclass(frozen=True)
class PENDING:
    """A recording that does not exist yet; ``reason`` names the session."""

    reason: str


TRACES: dict[str, str | PENDING] = {
    # trace 4 of the plan's inventory: Sandbox, snowy_castle, v1 (no setup record)
    "sandbox_snowy_castle": "btdb_20261017_001524_p99111_m1.btrace",
    # traces 7-9: Battles TV (spectating, both fields are mirrors), Arena + FreePowerups
    "tv_mine_arena": "battles_tv/btdb_20261017_163720_mine_Arena_m1.btrace",
    "tv_park_arena": "battles_tv/btdb_20261017_170603_park_Arena_m1.btrace",
    "tv_swamp_speed_bananza": "battles_tv/btdb_20261017_164552_swamp_Arena_m1.btrace",
    # recordings requested from the user
    "private_park_P1": PENDING(f"session P1 (private match, own account hosts), see {PLAN}"),
    "private_park_P2": PENDING(f"session P2 (private match, second account hosts), see {PLAN}"),
    "sandbox_park_S": PENDING(f"session S (Sandbox, park, farm / bank step 1), see {PLAN}"),
}


def path(key: str) -> Path | PENDING:
    v = TRACES[key]
    return v if isinstance(v, PENDING) else trace_path(v)


def needs(key: str) -> pytest.MarkDecorator:
    """Marker for a test that reads trace ``key``."""
    v = TRACES[key]
    if isinstance(v, PENDING):
        return pytest.mark.skip(reason=f"pending recording: {v.reason}")
    return needs_trace(trace_path(v))
