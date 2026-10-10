"""Headless CLI: ``python -m bloonsim --map park --p0 scripted --p1 idle --seed 1 [--max-round 30]``.  [WS5]

Prints the MatchResult, the final digest and the counts of UNKNOWN_FALLBACK / UNIMPLEMENTED events.
"""

from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    raise NotImplementedError("WS5")


if __name__ == "__main__":
    sys.exit(main())
