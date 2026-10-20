"""A spectating trace (both fields mirrors) does not compare the global power lock by default (trace.diff)."""

from __future__ import annotations

from types import SimpleNamespace

from bloonsim.trace import diff as D


def test_is_spectating_reads_the_match_record():
    assert D.is_spectating(SimpleNamespace(match={"spectating": 1, "local_slot": 0}))
    assert not D.is_spectating(SimpleNamespace(match={"spectating": 0}))
    assert not D.is_spectating(SimpleNamespace(match=None))


def test_spectator_ignore_is_the_power_lock_and_the_timers():
    # [a0] a mirror's round-start timers are the host's messages converted by latency (diff.SPECTATOR_IGNORE)
    assert D.SPECTATOR_IGNORE == ("player.global_cd", "timers")
    assert "player.global_cd" not in D.SANDBOX_IGNORE
