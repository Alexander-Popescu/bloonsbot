"""Shared pytest fixtures.  [WS0]

* ``game_data_root``: path of ``game_data/Assets/JSON``; tests that need it skip when it is absent (CI without
  the decrypted data). Mark such tests ``@pytest.mark.needs_game_data``.
* ``gd``: the loaded GameData (session-scoped; skips until WS1 implements ``load_game_data``).
"""

from __future__ import annotations

import pytest

from bloonsim.data.locate import try_find_game_data_root


@pytest.fixture(scope="session")
def game_data_root():
    root = try_find_game_data_root()
    if root is None:
        pytest.skip("game_data/Assets/JSON not found (set BLOONSIM_GAME_DATA)")
    return root


@pytest.fixture(scope="session")
def gd(game_data_root):
    from bloonsim.data.gamedata import load_game_data

    try:
        return load_game_data(game_data_root)
    except NotImplementedError:
        pytest.skip("data layer not implemented yet (WS1)")
