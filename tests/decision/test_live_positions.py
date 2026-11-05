"""T0 (``docs/decision/OVERHAUL_PLAN_2026-11-05.md``): the named E10 positions rebuild from their traces in < 10 s,
with the boards the live bot logged at that tick, on a plain-match (native) fork base. Skipped when the git-ignored
sessions are absent."""

from __future__ import annotations

import pytest

from tests.decision._live_positions import POSITIONS, decision_at, position


def _sorted(board):
    return sorted(tuple(t) for t in (board or []))


@pytest.mark.parametrize("name", list(POSITIONS))
def test_named_position_rebuilds_with_the_logged_boards(name):
    pos = position(name)
    np = POSITIONS[name]
    assert pos.build_s < 10.0, f"{name}: built in {pos.build_s:.1f} s"
    assert pos.imported_tick <= np.tick
    rec = decision_at(name)
    st = rec["state"]
    assert int(st["tick"]) == pos.imported_tick == np.tick
    assert int(st["round"]) == int(pos.obs().round)
    boards = pos.boards()
    assert _sorted(boards["them"]) == _sorted(st["them"]["board"]), name
    assert _sorted(boards["me"]) == _sorted(st["me"]["board"]), name
    o = pos.obs()
    assert float(o.me.cash) == pytest.approx(float(st["me"]["cash"]), abs=0.01)
    assert float(o.opponent.cash) == pytest.approx(float(st["them"]["cash"]), abs=0.01)
    assert (o.me.lives, o.opponent.lives) == (st["me"]["lives"], st["them"]["lives"])


@pytest.mark.parametrize("name", ["m6:t9804"])
def test_fork_base_is_a_plain_match(name):
    pos = position(name)
    cfg = pos.state.config
    assert cfg.local_slot is None and not cfg.spectator and not getattr(cfg, "sandbox", False)
    f = pos.fork()
    assert f is not pos.state and f.tick == pos.state.tick
    assert len(f.sides[pos.opponent].towers) == len(pos.state.sides[pos.opponent].towers)
