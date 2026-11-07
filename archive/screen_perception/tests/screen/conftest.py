"""Screen-layer fixtures: the extracted art, and headless pygame for the synthetic frames.

Frames are drawn by the bloonsim UI (pygame, SDL dummy driver). ``spg`` is module-scoped and drops pygame from
``sys.modules`` again on teardown, so ``tests/test_smoke.py::test_ui_does_not_import_pygame_eagerly`` holds
whatever the test order (same pattern as ``tests/ws6/conftest.py``).
"""

from __future__ import annotations

import os

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pytest  # noqa: E402


@pytest.fixture(scope="session")
def art():
    from bloonsim.screen.art import default_art

    a = default_art()
    if not a.available:
        pytest.skip("assets_local/ not extracted")
    return a


@pytest.fixture(scope="module")
def spg(gd, art):
    import sys

    had = "pygame" in sys.modules
    pygame = pytest.importorskip("pygame")
    from bloonsim.screen.synth import ensure_pygame

    ensure_pygame()
    yield pygame
    from bloonsim.ui import render

    render._ROT_CACHE.clear()
    render._TEXT_CACHE.clear()
    pygame.display.quit()
    pygame.quit()
    if not had:
        for name in [m for m in sys.modules if m == "pygame" or m.startswith("pygame.")]:
            del sys.modules[name]


@pytest.fixture(scope="module")
def renderer(spg, gd):
    from bloonsim.screen.synth import SimUiRenderer

    return SimUiRenderer("park", gd=gd)
