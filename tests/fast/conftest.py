"""Fixtures for the C++ core differential tests.  [perf]

Every test here runs the same thing with ``core="py"`` (the reference) and ``core="cpp"`` and asserts identical
results (state digests, kernel outputs). They skip when ``bloonsim._ccore`` is not built (``tools/build_core.py``).
``slow`` tests run with ``-m slow`` or ``BLOONSIM_RUN_SLOW=1``.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

_HERE = Path(__file__).resolve().parent


@pytest.fixture(scope="session")
def cpp():
    from bloonsim import core

    if not core.available():
        pytest.skip("bloonsim._ccore is not built (python tools/build_core.py)")
    return core.lib


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    markexpr = config.getoption("-m", default="") or ""
    if "slow" in markexpr or os.environ.get("BLOONSIM_RUN_SLOW") == "1":
        return
    skip = pytest.mark.skip(reason="slow: run with -m slow or BLOONSIM_RUN_SLOW=1")
    for item in items:
        if "slow" in item.keywords and _HERE in Path(str(item.fspath)).resolve().parents:
            item.add_marker(skip)
