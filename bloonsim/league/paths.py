"""Where the league keeps its data: ``game_data/league/`` of the MAIN checkout, also when the code runs from a
worktree under ``<main>/wt/`` (every version's game process writes into the same league).

The constants are names relative to :func:`league_dir`; :func:`path` joins them.
"""

from __future__ import annotations

from pathlib import Path

#: pool/pool.json (seats), written by ``pool``
POOL = "pool"
#: queue/<UTC stamp>-<version id>.json, one per submitted challenger
QUEUE = "queue"
#: versions/<version id>.json
VERSIONS = "versions"
#: games/<version id>/<tier>.jsonl, one game row per line
GAMES = "games"
#: logs/: full decision logs kept for a loss or a crash
LOGS = "logs"
#: positions/: the seat-takeover positions (M1)
POSITIONS = "positions"
#: reference.json: the winners' per-round ranges
REFERENCE = "reference.json"
#: champion.json: the current champion
CHAMPION = "champion.json"
#: history.jsonl: one line per promotion
HISTORY = "history.jsonl"
#: REPORT.md
REPORT = "REPORT.md"
#: cores: one integer, the cores the league may use (0 pauses it)
CORES = "cores"
#: validity.json: the opponent validity run (pro against pro, ``docs/league/DESIGN_OPPONENT.md`` §3)
VALIDITY = "validity.json"
#: a version's pinned worktree is ``<main checkout>/wt/<PINNED_PREFIX><version id>``
PINNED_PREFIX = "v-"
#: the pro seats (``game.make_opponent``: recorded and reacting) play the bank withdrawals inferred from the record's
#: cash samples (the sidecars ``<dataset>/withdrawals/<id>.json`` of ``trace.withdrawals``); False: none
PRO_WITHDRAWALS = True


def main_checkout() -> Path:
    """The main checkout: of the repository roots above this file (``trace.dataset.repo_roots``, nearest first) the
    one whose ``.git`` is a directory (a worktree's ``.git`` is a file), else the outermost."""
    from bloonsim.trace.dataset import repo_roots

    roots = repo_roots(Path(__file__))
    for r in roots:
        if (r / ".git").is_dir():
            return r
    return roots[-1] if roots else Path.cwd()


def league_dir() -> Path:
    """``<main checkout>/game_data/league`` (not created here)."""
    return main_checkout() / "game_data" / "league"


def path(*parts: str) -> Path:
    """``league_dir()`` joined with ``parts`` (e.g. ``path(POOL, "pool.json")``)."""
    return league_dir().joinpath(*parts)
