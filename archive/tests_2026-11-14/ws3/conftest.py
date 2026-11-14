"""WS3 fixtures: fake bloon seam (``mark_damage``) and fake routes until WS2 merges (WORK_BREAKDOWN §3)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

import ws3_fakes as F  # noqa: E402


@pytest.fixture(autouse=True)
def _fake_bloon_seams(monkeypatch):
    from bloonsim.engine import bloons, paths

    monkeypatch.setattr(bloons, "mark_damage", F.fake_mark_damage)
    monkeypatch.setattr(paths, "side_routes", lambda gd, m, s, bit, **kw: F.fake_routes())
    yield


@pytest.fixture
def fgd():
    return F.FakeGD()
