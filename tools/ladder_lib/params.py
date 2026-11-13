"""The ladder's named parameters (``ROUND_LADDER.md`` §2.2) and its output folders (§2.7).

Every capital-letter name of §2.2 lives in :class:`LadderParams` so a round can be re-judged without replaying.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class LadderParams:
    #: H1: lives slack for rounds <= ``LIVES_SLACK_EARLY_ROUNDS`` / after
    LIVES_SLACK_EARLY: int = 0
    LIVES_SLACK_LATE: int = 2
    LIVES_SLACK_EARLY_ROUNDS: int = 3
    #: H2: lives the bot's frozen hold may lose over the pro's
    HOLD_SLACK: int = 2
    #: H3 dominance: income may be this many dollars below the pro's
    INCOME_EPS: float = 1.0
    #: H3 dominance: liquid at least this share of the pro's
    LIQUID_FRAC: float = 0.97
    #: H3 priced: forward wealth at least this share of the pro's (at either horizon)
    FW_FRAC: float = 0.97
    #: H3 priced: the near horizon in rounds
    NEAR_ROUNDS: int = 5
    #: H3 priced: the share of a farm's bananas per round counted (collection loss)
    FARM_COLLECT: float = 0.98
    #: B's liquid moved to P's boundary tick by its income (``clock`` of §2.2)
    CLOCK_ADJUST: bool = True
    #: the frozen hold window is capped at the main run's T(j+2) + this many ticks (§2.1 item 4)
    HOLD_PAD_TICKS: int = 1200
    #: ``sim_off``: run P against the record (``trace.propos`` fidelity tolerances: lives max(3, 5 %), cash
    #: max($150, 10 %))
    SIM_LIVES_TOL: int = 3
    SIM_LIVES_TOL_REL: float = 0.05
    SIM_CASH_TOL: float = 150.0
    SIM_CASH_TOL_REL: float = 0.10

    def lives_slack(self, k: int) -> int:
        return self.LIVES_SLACK_EARLY if int(k) <= self.LIVES_SLACK_EARLY_ROUNDS else self.LIVES_SLACK_LATE

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def ladder_root() -> Path:
    """``<main checkout>/game_data/league/ladder``."""
    from bloonsim.league import paths

    return paths.path("ladder")


def out_dir(version_id: str, loadout: str, k: int) -> Path:
    """``ladder/<version id>/<loadout>/r<k>``."""
    from bloonsim.league import paths

    return paths.path("ladder", str(version_id), str(loadout), f"r{int(k)}")


def ref_dir() -> Path:
    """``ladder/_ref`` (the pro reference runs, one file per match)."""
    from bloonsim.league import paths

    return paths.path("ladder", "_ref")


__all__ = ["LadderParams", "ladder_root", "out_dir", "ref_dir"]
