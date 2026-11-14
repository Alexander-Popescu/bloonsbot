"""Benchmark-suite tests (tools/bench, tools/bench_sim.py).  [perf]

``slow`` tests here run with ``-m slow`` or ``BLOONSIM_RUN_SLOW=1``.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

_HERE = Path(__file__).resolve().parent


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    markexpr = config.getoption("-m", default="") or ""
    if "slow" in markexpr or os.environ.get("BLOONSIM_RUN_SLOW") == "1":
        return
    skip = pytest.mark.skip(reason="slow: run with -m slow or BLOONSIM_RUN_SLOW=1")
    for item in items:
        if "slow" in item.keywords and _HERE in Path(str(item.fspath)).resolve().parents:
            item.add_marker(skip)
