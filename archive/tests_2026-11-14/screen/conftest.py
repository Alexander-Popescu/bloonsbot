"""Screen-layer fixtures: the extracted art.

The headless-pygame fixtures for the synthetic frames (``spg``, ``renderer``) are archived with the perception path
in archive/screen_perception/tests/screen/conftest.py.
"""

from __future__ import annotations

import pytest


@pytest.fixture(scope="session")
def art():
    from bloonsim.screen.art import default_art

    a = default_art()
    if not a.available:
        pytest.skip("assets_local/ not extracted")
    return a
