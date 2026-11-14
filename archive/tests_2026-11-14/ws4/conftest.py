"""WS4 fixtures (see ws4_helpers).  [WS4]"""

from __future__ import annotations

import pytest

from ws4_helpers import FakeGD, patch_economy, patch_network, patch_row_of


@pytest.fixture(scope="session")
def fgd(game_data_root):
    """Fake GameData built from the real files (skips when game_data/ is absent)."""
    return FakeGD(game_data_root)


@pytest.fixture
def fakes(monkeypatch):
    """WS5 economy + network fakes and WS2 ``BloonTable.row_of``."""
    patch_economy(monkeypatch)
    patch_network(monkeypatch)
    patch_row_of(monkeypatch)
    return monkeypatch
