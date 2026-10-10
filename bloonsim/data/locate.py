"""Find the decrypted game data directory.  [WS1]

Order: explicit argument, then env ``BLOONSIM_GAME_DATA`` (pointing at ``.../Assets/JSON``), then each parent
of this package for ``game_data/Assets/JSON``. Walking up also works from git worktrees under
``<main checkout>/.claude/worktrees/``, because ``game_data/`` is git-ignored and exists only in the main checkout.
"""

from __future__ import annotations

import os
from pathlib import Path

ENV_VAR = "BLOONSIM_GAME_DATA"
RELATIVE = Path("game_data") / "Assets" / "JSON"


class GameDataNotFound(FileNotFoundError):
    """No game_data/Assets/JSON directory could be located."""


def find_game_data_root(explicit: str | os.PathLike[str] | None = None) -> Path:
    """Return the absolute path of ``game_data/Assets/JSON``, or raise :class:`GameDataNotFound`."""
    if explicit is not None:
        p = Path(explicit).expanduser().resolve()
        if p.is_dir():
            return p
        raise GameDataNotFound(str(p))
    env = os.environ.get(ENV_VAR)
    if env:
        p = Path(env).expanduser().resolve()
        if p.is_dir():
            return p
        raise GameDataNotFound(f"{ENV_VAR}={env} is not a directory")
    for parent in Path(__file__).resolve().parents:
        cand = parent / RELATIVE
        if cand.is_dir():
            return cand
    raise GameDataNotFound(f"no {RELATIVE} above {Path(__file__).resolve()}; set {ENV_VAR}")


def try_find_game_data_root() -> Path | None:
    """Like :func:`find_game_data_root` but returns None when absent (used by tests to skip)."""
    try:
        return find_game_data_root()
    except GameDataNotFound:
        return None
