"""WS5 fixtures: a fake GameData and the fake WS2 seams (see ``_fakes``)."""

from __future__ import annotations

import pytest

from . import _fakes


@pytest.fixture
def fgd():
    return _fakes.make_gd()


@pytest.fixture
def fakes(monkeypatch):
    """Patch the WS2 seam that network delivery calls; return the Match options using the fake phases."""
    from bloonsim.engine import spawning

    monkeypatch.setattr(spawning, "enqueue_sent_wave", _fakes.fake_enqueue_sent_wave)
    return dict(_fakes.MATCH_OPTIONS)


@pytest.fixture
def fake_towers(monkeypatch):
    """Patch the WS3 tower/placement seams with inert stand-ins (``_fakes.TOWER_FAKES``)."""
    from bloonsim.engine import placement, towers

    for name, fn in _fakes.TOWER_FAKES:
        monkeypatch.setattr(towers, name, fn)
    monkeypatch.setattr(placement, "can_place", _fakes.fake_can_place)


@pytest.fixture
def new_match(fgd, fakes):
    """``new_match(**config_overrides)`` -> Match on the fake data with the fake phases."""
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match

    def make(match_options=None, **over):  # noqa: ANN001, ANN003, ANN202
        kw = dict(map_name="park", loadouts=(Loadout(("DartMonkey",)), Loadout(("DartMonkey",))), seed=1)
        kw.update(over)
        opts = dict(fakes)
        opts.update(match_options or {})
        return Match.new(MatchConfig(**kw), fgd, **opts)

    return make


def set_round(match, r: int) -> None:  # noqa: ANN001
    """Put both fields in round ``r`` (the fake round flow would get there by stepping)."""
    ms = match.state
    ms.round.current = r
    for side in ms.sides:
        side.round.round = r
        side.round.active = r > 0
