"""Fixtures for the CI engine-diff streams (C6): bot-shaped action streams recorded on the Python reference and
replayed on the full-tick C++ engine (``tools/diff_streams.py``). They skip when ``bloonsim._cfull`` is not built
(``tools/build_core.py``). ``slow`` tests run with ``-m slow`` or ``BLOONSIM_RUN_SLOW=1``.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

import pytest

_HERE = Path(__file__).resolve().parent
_TOOL = _HERE.parents[1] / "tools" / "diff_streams.py"


@pytest.fixture(scope="session")
def streams_tool():
    """``tools/diff_streams.py`` as a module."""
    name = "_diff_streams_tool"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, _TOOL)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="session")
def cfull():
    from bloonsim import fast

    if not fast.available():
        pytest.skip(f"bloonsim._cfull is not usable: {fast.LOAD_ERROR}")
    return fast.lib


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    markexpr = config.getoption("-m", default="") or ""
    if "slow" in markexpr or os.environ.get("BLOONSIM_RUN_SLOW") == "1":
        return
    skip = pytest.mark.skip(reason="slow: run with -m slow or BLOONSIM_RUN_SLOW=1")
    for item in items:
        if "slow" in item.keywords and _HERE in Path(str(item.fspath)).resolve().parents:
            item.add_marker(skip)
