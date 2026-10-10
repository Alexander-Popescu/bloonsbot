"""WS2 fixtures: game data built locally (WS1 may not be merged yet) and the tick harness.  [WS2]"""

from __future__ import annotations

import pytest

from bloonsim.data.maps import MapSideDef

from . import fixture_data


def _route_from_is_implemented() -> bool:
    try:
        MapSideDef.route_from(None, 0)  # type: ignore[arg-type]
    except NotImplementedError:
        return False
    except Exception:  # noqa: BLE001 - implemented (fails on the dummy argument)
        return True
    return True


@pytest.fixture(scope="session")
def wgd(game_data_root):
    """GameData for WS2 tests, built from the JSON by ``fixture_data`` (no towers/powers/masks)."""
    mp = pytest.MonkeyPatch()
    if not _route_from_is_implemented():
        mp.setattr(MapSideDef, "route_from", fixture_data.route_from)
    yield fixture_data.build_game_data(game_data_root)
    mp.undo()


@pytest.fixture
def harness(wgd, monkeypatch):
    from .harness import make_harness

    def factory(map_name: str = "park", **kw):
        return make_harness(wgd, monkeypatch, map_name, **kw)

    return factory
