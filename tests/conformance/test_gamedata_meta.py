"""GameData meta: fingerprint, read-only digest, never inside a state (WORK_BREAKDOWN §2 WS1 "Meta", WS8 "GameData
read-only"; ARCHITECTURE §13.6)."""

from __future__ import annotations

import io
import pickle
import re

import pytest

from ._support import every_purchase_sequence, new_match, run

pytestmark = pytest.mark.conformance


def test_fingerprint_is_stable(gd, game_data_root):
    from bloonsim.data.gamedata import load_game_data

    assert re.fullmatch(r"[0-9a-f]{64}", gd.fingerprint)
    again = load_game_data(game_data_root)
    assert again.fingerprint == gd.fingerprint
    assert load_game_data(game_data_root) is again  # memoized per (root, mode, ruleset)


def test_fingerprint_depends_on_ruleset(gd, game_data_root):
    """A different ruleset is a different GameData (and must not be confused with ours by the memo)."""
    from bloonsim.data.gamedata import load_game_data

    other = load_game_data(game_data_root, ruleset="FreePowerups")
    assert other is not gd
    assert other.rules.forced_powers == ()


def test_digest_unchanged_after_resolving_everything(gd):
    d0 = gd.digest()
    for tower, seqs in every_purchase_sequence(gd):
        for seq in seqs:
            gd.resolved(tower, seq)
    for name, *_ in gd.map_list[:5]:
        gd.map(name)
    assert gd.digest() == d0


def test_digest_unchanged_after_a_match(gd):
    d0 = gd.digest()
    m = new_match(gd)
    run(m, 2400)
    assert gd.digest() == d0


class _NoGameData(pickle.Pickler):
    def persistent_id(self, obj):  # noqa: ANN001
        from bloonsim.data.gamedata import GameData

        if isinstance(obj, GameData):
            raise AssertionError("GameData reachable from a MatchState")
        return None


def test_state_never_holds_gamedata(gd):
    m = new_match(gd)
    run(m, 400)
    _NoGameData(io.BytesIO(), protocol=pickle.HIGHEST_PROTOCOL).dump(m.state)
    assert m.state.data_fingerprint == gd.fingerprint


def test_summary_counts(gd):
    s = gd.summary()
    assert isinstance(s, dict) and s
