"""The session S Sandbox traces against the simulator, whole recordings (ROADMAP A10 Sandbox half, A14).  [sim-s-audit]

* ``sandbox_park_S`` (park, recorder v5, 16 381 ticks): a 2/0 farm and a 0/3 bank through rounds 1, 2 and 4 with the
  bank clicked once and both sold; Red Hot Spikes twice (the second pile among camo bloons), Lightning Bolts twice,
  Glue Storm, Juggerlanche twice, Exploding Mega Pineapples, Lots of Glue; an Engineer whose sentry outlives its
  sale by one tick; a Heli in Pursuit over regrow bloons; six Dart Monkeys. Clean on every compared field through
  tick 16351; from 16352 to the end (30 frames) only the local ``player.income_timer`` differs, by exactly one dt
  (2.5177 vs 2.5344): the player's controller skipped one FixedProcess 29 frames before the recording ends (the
  leave-match transition), nothing else moved (``--scan``: that one path, 30 frames).
* ``sandbox_park_S2`` (the top-up, 11 969 ticks): an Engineer 1/0 with five sentries, two expiring naturally and
  three flagged at its sale; one Red Hot Spikes pile among camo bloons; 32 Dart Monkeys. NO DIVERGENCE over all
  11 969 ticks.

What the two diffs pin (each fix has its unit test; this is the end-to-end evidence): the Sandbox power uses read
from the frames (``inputs._SandboxPowers``), local Track power uses applied after the tick's phases ([s-late]),
Lightning Bolts' first bolt with no bloon ([s-bolt]), the bank withdrawal derived from the v5 balance ([s-bank]),
the sentry flagged and processed once more when its Engineer leaves ([s-sentry]), Juggerlanche's out-of-range
shuffle slot at the field edge (knob 0.0), the Red Hot Spikes piles popping camo bloons.
"""

from __future__ import annotations

import pytest

from tests.trace_real._traces import needs, path

KEY, KEY2 = "sandbox_park_S", "sandbox_park_S2"
#: the last S tick on which every compared field matches (the income timer lags one dt from 16352 to 16381)
S_CLEAN_TO = 16351


def _offset(key: str) -> int:
    from bloonsim.trace import dataset as DS

    return int(DS.open_context(path(key)).offset)


@needs(KEY)
@pytest.mark.slow
def test_s_trace_clean_through_16351():
    from bloonsim.trace import diff

    rep = diff.run([str(path(KEY)), "--max-ticks", str(S_CLEAN_TO - _offset(KEY))])
    assert not rep.diverged, rep.format(5)
    assert any("9 power uses derived" in n for n in rep.notes)


@needs(KEY)
@pytest.mark.slow
def test_s_trace_tail_differs_only_in_the_income_timer():
    """The 30 frames after 16351: the local income timer one dt behind, no other path (``--scan``)."""
    from bloonsim.trace import diff

    rep = diff.run([str(path(KEY)), "--scan"])
    assert rep.diverged and rep.tick == 16352 and rep.first.path == "player.income_timer"
    assert {e.first.path for e in rep.scan.values()} == {"player.income_timer"}
    assert all(e.last == 16381 for e in rep.scan.values())


@needs(KEY2)
@pytest.mark.slow
def test_s2_trace_no_divergence():
    from bloonsim.trace import diff

    assert diff.main([str(path(KEY2))]) == 0
