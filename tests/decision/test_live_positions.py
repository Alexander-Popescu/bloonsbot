"""The named live-match positions rebuild from their traces in < 10 s,
with the boards the live bot logged at that tick, on a plain-match (native) fork base. Skipped when the git-ignored
sessions are absent."""

from __future__ import annotations

import pytest

from tests.decision._live_positions import POSITIONS, decision_at, position


def _sorted(board):
    return sorted(tuple(t) for t in (board or []))


@pytest.mark.parametrize("name", ["m6:t9804"])
def test_fork_base_is_a_plain_match(name):
    pos = position(name)
    cfg = pos.state.config
    assert cfg.local_slot is None and not cfg.spectator and not getattr(cfg, "sandbox", False)
    f = pos.fork()
    assert f is not pos.state and f.tick == pos.state.tick
    assert len(f.sides[pos.opponent].towers) == len(pos.state.sides[pos.opponent].towers)
