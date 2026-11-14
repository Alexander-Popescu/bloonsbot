"""tests/ui: the surviving UI pieces (cursor model, analysis table, render transform, asset store), headless. The
pygame app's tests (bot games, replay viewer, clicks, prices) are archived in archive/pygame_app/tests/.

``pg``: pygame on the SDL dummy video driver, set inside the fixture (never in the shell); pygame is dropped from
``sys.modules`` again on teardown, so ``tests/test_smoke.py::test_ui_does_not_import_pygame_eagerly`` holds
whatever the test order.
"""

from __future__ import annotations

import pytest


@pytest.fixture()
def pg(monkeypatch):
    import sys

    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    monkeypatch.setenv("SDL_AUDIODRIVER", "dummy")
    had = "pygame" in sys.modules
    pygame = pytest.importorskip("pygame")
    pygame.init()
    pygame.display.set_mode((64, 64))
    yield pygame
    from bloonsim.ui import overlay, render

    render._ROT_CACHE.clear()
    render._TEXT_CACHE.clear()
    overlay._FONTS.clear()
    overlay._TEXT.clear()
    pygame.display.quit()
    pygame.quit()
    if not had:
        for name in [m for m in sys.modules if m == "pygame" or m.startswith("pygame.")]:
            del sys.modules[name]


@pytest.fixture(scope="session")
def ui_catalog(game_data_root):
    from bloonsim.ui.catalog import UiCatalog

    return UiCatalog(game_data_root)
