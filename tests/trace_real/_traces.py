"""Registry of the real traces the ``tests/trace_real`` tests use (docs/ground_truth/PHASE_A_PLAN_2026-10-19.md §5).

``TRACES`` maps a key to a path relative to the traces root (``tests.conftest.trace_path``), or to ``PENDING(session)``
for a recording that does not exist yet. ``needs(key)`` is the marker: ``needs_trace`` for a recorded trace (skips,
or fails under ``BLOONSIM_REQUIRE_TRACES=1``, when the git-ignored file is absent) and a plain skip naming the
recording session for a pending one. The constant is filled in the commit that records the verdict; no test guesses
a value a missing trace would supply.

Merged from the copies of branches ``sim-a-powers``, ``sim-a-audit`` and ``sim-a-econ`` (2026-10-20): both accessor
spellings are kept (:func:`trace` returns ``None`` while pending, :func:`path` returns the ``PENDING`` entry).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.conftest import needs_trace, trace_path

PLAN = "docs/ground_truth/PHASE_A_PLAN_2026-10-19.md section 0"


@dataclass(frozen=True)
class PENDING:
    """A recording the user has not made yet; ``session`` names it."""

    session: str

    @property
    def reason(self) -> str:
        return self.session


TRACES: dict[str, str | PENDING] = {
    # trace 4 of the plan's inventory: Sandbox, snowy_castle, v1 (no setup record)
    "sandbox_snowy_castle": "btdb_20261017_001524_p99111_m1.btrace",
    # traces 7-9: Battles TV (spectating, both fields are mirrors), Arena + FreePowerups
    "tv_mine_arena": "battles_tv/btdb_20261017_163720_mine_Arena_m1.btrace",
    "tv_park_arena": "battles_tv/btdb_20261017_170603_park_Arena_m1.btrace",
    "tv_swamp_speed_bananza": "battles_tv/btdb_20261017_164552_swamp_Arena_m1.btrace",
    # recordings requested from the user
    "private_park_P1": PENDING(
        f"session P1 (private match on park, own account hosts, Boosts Only, each power twice), see {PLAN}"
    ),
    "private_park_P2": PENDING(f"session P2 (private match, second account hosts), see {PLAN}"),
    "sandbox_park_S": PENDING(f"session S (Sandbox on park: farm / bank step 1, audit recordings R1-R8, T8), see {PLAN}"),
}


def trace(key: str) -> Path | None:
    """The trace's path, or None while it is pending."""
    v = TRACES[key]
    return None if isinstance(v, PENDING) else trace_path(v)


def path(key: str) -> Path | PENDING:
    """The trace's path, or the ``PENDING`` entry while it is pending."""
    v = TRACES[key]
    return v if isinstance(v, PENDING) else trace_path(v)


def needs(key: str) -> pytest.MarkDecorator:
    """Marker: skip with the session name while ``key`` is pending, else ``needs_trace(path)``."""
    v = TRACES[key]
    if isinstance(v, PENDING):
        return pytest.mark.skip(reason=f"trace {key} not recorded yet: {v.session}")
    return needs_trace(trace_path(v))
