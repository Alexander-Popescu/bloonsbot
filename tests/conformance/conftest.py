"""Conformance-suite plumbing.  [WS8]

* A test (or fixture) that reaches code of a workstream that has not landed gets ``NotImplementedError`` from the
  skeleton. Here that becomes a **skip** whose reason names the missing piece (the skeleton messages name the
  workstream, e.g. ``"WS3"``). So the suite is green on every branch and turns tests on as workstreams merge.
* ``slow`` tests (full matches, performance) run only when selected explicitly (``-m slow``) or with
  ``BLOONSIM_RUN_SLOW=1``; the default run stays under the 60 s budget of WORK_BREAKDOWN §2 (WS8).
* Fixtures: ``raw`` (independent lenient reader of the raw game files), ``fresh_gd`` helpers.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from . import _oracle

_HERE = Path(__file__).resolve().parent


def _not_implemented_skip(outcome_exc: BaseException) -> None:
    msg = str(outcome_exc) or type(outcome_exc).__name__
    pytest.skip(f"not implemented yet ({msg})")


@pytest.hookimpl(wrapper=True)
def pytest_runtest_setup(item: pytest.Item) -> Any:
    try:
        return (yield)
    except NotImplementedError as e:
        _not_implemented_skip(e)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item: pytest.Item) -> Any:
    try:
        return (yield)
    except NotImplementedError as e:
        _not_implemented_skip(e)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    markexpr = config.getoption("-m", default="") or ""
    if "slow" in markexpr or os.environ.get("BLOONSIM_RUN_SLOW") == "1":
        return
    skip = pytest.mark.skip(reason="slow: run with -m slow or BLOONSIM_RUN_SLOW=1")
    for item in items:
        if "slow" in item.keywords and _HERE in Path(str(item.fspath)).resolve().parents:
            item.add_marker(skip)


class RawData:
    """Raw game files read with the suite's own lenient JSON reader (independent of ``bloonsim.data``)."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._cache: dict[str, Any] = {}

    def __call__(self, rel: str) -> Any:
        if rel not in self._cache:
            self._cache[rel] = _oracle.load(self.root / rel)
        return self._cache[rel]

    def exists(self, rel: str) -> bool:
        return (self.root / rel).is_file()

    def merged_rules(self, mode: str = "Assault", ruleset: str = "FreePowerups_BoostsOnly"
                     ) -> tuple[dict[str, dict[str, Any]], dict[str, str], list[str]]:
        """economy_and_rules.md §1 layering, per key, last writer wins; returns (sections, sources, files)."""
        files = ["Default/Default.mode", "Difficulty/Medium.mode", f"Modes/{mode}.mode"]
        rs = self(f"GameModeDefinitions/RuleSets/{ruleset}.ruleset")
        files += [f"Modes/{r}.mode" for r in rs["rules"]]
        merged: dict[str, dict[str, Any]] = {"Setup": {}, "Rules": {}, "LobbyRules": {}}
        sources: dict[str, str] = {}
        for f in files:
            d = self(f"GameModeDefinitions/{f}")
            for sec in merged:
                for k, v in (d.get(sec) or {}).items():
                    merged[sec][k] = v
                    sources[f"{sec}.{k}"] = f
        return merged, sources, files


@pytest.fixture(scope="session")
def raw(game_data_root: Path) -> RawData:
    return RawData(game_data_root)
