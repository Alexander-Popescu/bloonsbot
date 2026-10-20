"""Registry of the real traces the Phase A tests read (``docs/ground_truth/PHASE_A_PLAN_2026-10-19.md`` §5).

``TRACES[key]`` is a path relative to the traces root (``tests.conftest.trace_path``), or a :class:`PENDING` entry
for a recording that does not exist yet: a test written against it skips with the session as the reason (also under
``BLOONSIM_REQUIRE_TRACES=1``: a recording nobody has made is not a missing file). The constant is filled in the
commit that records the verdict. No test guesses a value a missing trace would supply.

Minimal copy made on branch ``sim-a-powers`` (only its pending keys); branch ``sim-a0-diff`` owns the full registry
and the coordinator merges the two (same shape: ``TRACES``, ``PENDING``, :func:`trace`, :func:`needs`).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.conftest import needs_trace, trace_path

PLAN = "see docs/ground_truth/PHASE_A_PLAN_2026-10-19.md section 0"


@dataclass(frozen=True)
class PENDING:
    """A recording the user has not made yet."""

    session: str


TRACES: dict[str, str | PENDING] = {
    "private_park_P1": PENDING(f"session P1 (private match on park, Boosts Only, each power twice), {PLAN}"),
    "sandbox_park_S": PENDING(f"session S (Sandbox on park, audit recordings R1-R8, T8), {PLAN}"),
}


def trace(key: str) -> Path | None:
    """The trace's path, or None while it is pending."""
    v = TRACES[key]
    return None if isinstance(v, PENDING) else trace_path(v)


def needs(key: str) -> pytest.MarkDecorator:
    """Marker: skip with the session name while ``key`` is pending, else ``needs_trace(path)``."""
    v = TRACES[key]
    if isinstance(v, PENDING):
        return pytest.mark.skip(reason=f"trace {key} not recorded yet: {v.session}")
    return needs_trace(trace_path(v))
