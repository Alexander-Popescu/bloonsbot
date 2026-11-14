"""Registry of the real traces the ``tests/trace_real`` tests use, by name (docs/ground_truth/PHASE_A_PLAN_2026-10-19.md
§1 inventory, §5 rules).

A recorded trace is a path relative to the traces root (``tests.conftest.trace_path``: ``$BLOONSIM_TRACES``, else
``game_data/traces`` of the first repository root that has one, so a worktree under ``<main>/wt/`` finds the main
checkout's git-ignored copy). A trace that still has to be recorded is a :class:`PENDING` entry named after the
recording session of the plan (§0: S = Sandbox sitting, P1 / P2 = the two private matches); the marker then skips
with the session as the reason, and the entry becomes a path in the commit that records the verdict. No test guesses
a value a missing trace would supply.

Merged on 2026-10-20 from the copies of branches ``sim-a-powers``, ``sim-a-audit``, ``sim-a-econ`` and ``sim-a0-diff``;
every accessor spelling the branches used is kept:

    from tests.trace_real._traces import needs, needs_trace, trace, path, path_of
    pytestmark = needs_trace("training_park_practice")      # == needs(...)
    TRACE = path_of("training_park_practice")               # == trace(...): None while pending
    P = path("private_park_P1")                             # the PENDING entry while pending
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.conftest import needs_trace as _needs_file
from tests.conftest import trace_path

PLAN = "docs/ground_truth/PHASE_A_PLAN_2026-10-19.md section 0"
_PLAN = PLAN


@dataclass(frozen=True)
class PENDING:
    """A trace not recorded yet: ``session`` names the recording session that supplies it."""

    session: str

    @property
    def reason(self) -> str:
        return self.session

    def __str__(self) -> str:
        return f"pending recording: {self.session} (see {PLAN})"


# session S recorded 2026-10-21 (recorder v5, 16 381 ticks, rounds started by hand up to 4, farms, Engineer sentries
# + sell, Heli, Dart; Lightning Bolts x2, Juggerlanche x2, Glue Storm, camo and regrow bloons; Sandbox keeps every
# power's `uses` at 0, so activations are read from the cooldown timers, not the counter)
_S = "validation/btdb_20261021_120854_park_Sandbox_m1.btrace"
# session S top-up recorded 2026-10-21 13:50 (3.3 min, 11 969 ticks): Engineer with five sentries, two of them
# expiring naturally after 25 s (R2); 32 Dart Monkeys with two same-row pairs (T8); camo bloons for Red Hot Spikes (R1)
_S2 = "validation/btdb_20261021_135056_park_Sandbox_m1.btrace"
# session P recorded 2026-10-21 16:36 (recorder v5, live online private match, local slot 1 = the guest, host slot 0,
# 18 168 ticks, both slots to round 17, game over at frame 17973): map wattle_resorts (not park), Assault with
# ClassicRules + Private (the lobby offered no Boosts Only: each loadout keeps its own three powers, plus a lottery
# tower); a 1/3 bank (balance recorded), eco sends, Monkey Glue and Improved Boost, a Heli through FollowPlayer /
# LockInPlace / Pursuit over regrow bloons. The second match (host-slot swap) was not played.
_P1 = "validation/btdb_20261021_163615_wattle_resorts_Assault_m1.btrace"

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
    # to be recorded (plan §0); the two S keys name the same recording
    "sandbox_park_S": _S,
    "sandbox_park_session_S": _S,
    "sandbox_park_S2": _S2,
    # session P as played: wattle_resorts under ClassicRules (the plan's park / Boosts Only script was not available
    # in the private lobby); the park key names the same file so the older references resolve, but map and rules
    # differ from what those tests were written for (they now read the trace's own setup record)
    "private_wattle_P1": _P1,
    "private_park_P1": _P1,
    "private_park_P2": PENDING("session P2 (private match, the second account hosts, 6-8 rounds): not played on "
                               "2026-10-21; the host-slot swap (A5 with local_slot = host) is still unrecorded"),
}


def entry(name: str) -> str | PENDING:
    return TRACES[name]


def path_of(name: str) -> Path | None:
    """The trace's path (it may be missing on this machine), or None for a pending recording."""
    e = TRACES[name]
    return None if isinstance(e, PENDING) else trace_path(e)


trace = path_of


def path(name: str) -> Path | PENDING:
    """The trace's path, or the ``PENDING`` entry while it is pending."""
    e = TRACES[name]
    return e if isinstance(e, PENDING) else trace_path(e)


def needs_trace(name: str) -> pytest.MarkDecorator:
    """Marker: a recorded trace runs when its file exists (``tests.conftest.needs_trace``: skip, or fail with
    ``BLOONSIM_REQUIRE_TRACES=1``); a pending one is skipped with the recording session as the reason."""
    e = TRACES[name]
    if isinstance(e, PENDING):
        return pytest.mark.skip(reason=f"trace {name} not recorded yet: {e}")
    return _needs_file(trace_path(e))


needs = needs_trace
