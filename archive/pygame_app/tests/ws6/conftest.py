"""WS6 fixtures: headless pygame (SDL dummy driver), the UI catalog and asset store."""

from __future__ import annotations

import os

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pytest  # noqa: E402


@pytest.fixture(scope="session")
def catalog(game_data_root):
    from bloonsim.ui.catalog import UiCatalog

    return UiCatalog(game_data_root)


@pytest.fixture()
def assets(game_data_root, pg):
    from bloonsim.ui.assets import make_asset_store

    return make_asset_store(game_data_root)


@pytest.fixture()
def pg():
    """pygame with the dummy video driver. On teardown pygame is dropped from ``sys.modules`` again, so
    ``tests/test_smoke.py::test_ui_does_not_import_pygame_eagerly`` holds whatever the test order."""
    import sys

    had = "pygame" in sys.modules
    pygame = pytest.importorskip("pygame")
    pygame.init()
    pygame.display.set_mode((64, 64))
    yield pygame
    from bloonsim.ui import render

    render._ROT_CACHE.clear()
    render._TEXT_CACHE.clear()
    pygame.display.quit()
    pygame.quit()
    if not had:
        for name in [m for m in sys.modules if m == "pygame" or m.startswith("pygame.")]:
            del sys.modules[name]
