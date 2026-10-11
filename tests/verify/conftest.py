"""Per-tower measured-behaviour tests (real game data, WS3 tick driver).  [VERIFY]"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import vharness as V  # noqa: E402

from bloonsim.data.gamedata import load_game_data  # noqa: E402


@pytest.fixture(scope="session")
def gd():
    return load_game_data()


@pytest.fixture
def vsim(gd, monkeypatch):
    V.patch_engine(monkeypatch)
    return lambda unknowns=None: V.VSim(gd, unknowns)
