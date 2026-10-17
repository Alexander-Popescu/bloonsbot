"""Shared pytest fixtures and path helpers.  [WS0]

* ``game_data_root``: path of ``game_data/Assets/JSON``; tests that need it skip when it is absent (CI without
  the decrypted data). Mark such tests ``@pytest.mark.needs_game_data``.
* ``gd``: the loaded GameData (session-scoped; skips until WS1 implements ``load_game_data``).

Real-game files (git-ignored, present only in the main checkout) are resolved from the repository root, never from
an absolute path, so the suite works from any checkout or worktree:

* :func:`trace_path` (``trace_path("validation/btdb_..._m1.btrace")``): under ``$BLOONSIM_TRACES`` when set, else
  under ``game_data/traces`` of the first repository root above this file that has one (a directory containing
  ``pyproject.toml``; worktrees under ``<main checkout>/wt/`` find the main checkout's copy).
* :func:`game_data_path` (``game_data_path("bin/BTDB-Steam")``): same walk for ``game_data/<relative>``.
* :func:`require_trace` (inside a test or fixture) and ``needs_trace(path)`` (a marker, also usable as
  ``pytestmark``): skip with a clear message when the trace is missing, or fail when ``BLOONSIM_REQUIRE_TRACES=1``
  (a run that must exercise the real-trace gate).

Test modules import the helpers as ``from tests.conftest import trace_path, needs_trace, require_trace``.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from bloonsim.data.locate import try_find_game_data_root

TRACES_ENV = "BLOONSIM_TRACES"
REQUIRE_ENV = "BLOONSIM_REQUIRE_TRACES"


def repo_roots() -> list[Path]:
    """Every directory above this file that contains ``pyproject.toml``, nearest first (a worktree, then the main
    checkout it sits in)."""
    return [p for p in Path(__file__).resolve().parents if (p / "pyproject.toml").is_file()]


def game_data_path(relative: str | os.PathLike[str]) -> Path:
    """``<repo root>/game_data/<relative>`` for the first repository root where it exists (else the nearest root's,
    which does not exist, so callers can report the expected location)."""
    roots = repo_roots() or [Path(__file__).resolve().parents[1]]
    for root in roots:
        cand = root / "game_data" / relative
        if cand.exists():
            return cand
    return roots[0] / "game_data" / relative


def traces_root() -> Path:
    """``$BLOONSIM_TRACES``, else ``game_data/traces`` of the first repository root that has it."""
    env = os.environ.get(TRACES_ENV, "").strip()
    if env:
        return Path(env).expanduser().resolve()
    return game_data_path("traces")


def trace_path(relative: str | os.PathLike[str]) -> Path:
    """A trace file by its path relative to the traces root, e.g. ``"validation/btdb_..._m1.btrace"``."""
    return traces_root() / relative


def traces_required() -> bool:
    return os.environ.get(REQUIRE_ENV, "").strip() == "1"


def require_trace(path: str | os.PathLike[str]) -> Path:
    """Return ``path`` when it exists; else skip the test, or fail it when ``BLOONSIM_REQUIRE_TRACES=1``."""
    p = Path(path)
    if p.exists():
        return p
    msg = f"real trace not present: {p} (git-ignored; set {TRACES_ENV} to the traces directory)"
    if traces_required():
        pytest.fail(f"{msg}; failing because {REQUIRE_ENV}=1", pytrace=False)
    pytest.skip(f"{msg}; {REQUIRE_ENV}=1 turns this skip into a failure")
    raise AssertionError("unreachable")


def needs_trace(path: str | os.PathLike[str]) -> pytest.MarkDecorator:
    """Marker: run the test only when ``path`` exists (see :func:`require_trace`; checked at test setup)."""
    return pytest.mark.needs_trace(str(path))


def pytest_runtest_setup(item: pytest.Item) -> None:
    for m in item.iter_markers("needs_trace"):
        require_trace(m.args[0])


@pytest.fixture(scope="session")
def game_data_root():
    root = try_find_game_data_root()
    if root is None:
        pytest.skip("game_data/Assets/JSON not found (set BLOONSIM_GAME_DATA)")
    return root


@pytest.fixture(scope="session")
def gd(game_data_root):
    from bloonsim.data.gamedata import load_game_data

    try:
        return load_game_data(game_data_root)
    except NotImplementedError:
        pytest.skip("data layer not implemented yet (WS1)")
