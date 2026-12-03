"""Build ``bloonsim/maps_ai/book_sim.json`` (the simulated-spot book): a thin wrapper of
``python -m bloonsim.maps_ai.book build --simscore`` in the allowed ``tools/<script>.py`` shape.

    PYTHONHASHSEED=0 python3 "<main>/tools/venv_run.py" "<worktree>" tools/build_book_sim.py [--maps park,...] [--steps 4]
        [--workers 4]

Every argument is passed on to ``maps_ai.book.main(["build", "--simscore", ...])`` (its ``_sim_main``).
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main(argv: list[str] | None = None) -> int:
    from bloonsim.maps_ai.book import main as book_main

    args = list(sys.argv[1:] if argv is None else argv)
    return int(book_main(["build", "--simscore", *args]) or 0)


if __name__ == "__main__":
    sys.exit(main())
