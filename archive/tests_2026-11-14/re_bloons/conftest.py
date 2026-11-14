"""[RE-BLOONS] fixtures: the WS2 game data and tick harness (bloons, paths, rounds, sends)."""

from __future__ import annotations

import pytest

from bloonsim.data.maps import MapSideDef


def _route_from_is_implemented() -> bool:
    try:
        MapSideDef.route_from(None, 0)  # type: ignore[arg-type]
    except NotImplementedError:
        return False
    except Exception:  # noqa: BLE001 - implemented (fails on the dummy argument)
        return True
    return True


@pytest.fixture(scope="session")
def rgd(game_data_root):
    from ws2 import fixture_data

    mp = pytest.MonkeyPatch()
    if not _route_from_is_implemented():
        mp.setattr(MapSideDef, "route_from", fixture_data.route_from)
    yield fixture_data.build_game_data(game_data_root)
    mp.undo()


@pytest.fixture
def rharness(rgd, monkeypatch):
    from ws2.harness import make_harness

    def factory(map_name: str = "park", **kw):
        return make_harness(rgd, monkeypatch, map_name, **kw)

    return factory
