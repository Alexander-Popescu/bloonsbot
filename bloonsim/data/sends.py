"""Bloon send definitions (``BloonSetDefinitions/*.bloonset``; menu order = CacheList.json).  [WS1]

Research: research/bloon_sends.md. Cost/eco/unlock *formulas* that combine these with rules and power
modifiers live in ``bloonsim.match.sends`` (WS5); this module only exposes the file values plus pure helpers.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from bloonsim.data.rules import RulesInfo


@dataclass(frozen=True, slots=True)
class BloonSetDef:
    name: str  # Type, e.g. "RedGroup1"
    menu_index: int  # position in CacheList.json
    bloon: str  # BloonType (bloon file stem)
    quantity: int  # Quantity
    interval: float  # Interval (s between bloons)
    cost: float  # Cost ($)
    income_change: float  # IncomeChange (eco, applied at send time)
    unlock_round_file: int  # UnlockRound as in the file
    raw: Mapping[str, Any] = field(default_factory=dict)

    def effective_unlock_round(self, rules: RulesInfo) -> int:
        """``max(0, trunc((UnlockRound + offset) * multiplier) - N)`` with N = 0 (bloon_sends.md).

        The reducer N (a per-player list in CGameProfile, presumably COBRA Offensive Push) is applied by the
        caller in ``match.sends``. Usable when the current round index >= the result.
        """
        raise NotImplementedError("WS1")


def load_sends(root: Path) -> tuple[BloonSetDef, ...]:
    """All sends in menu order (25 in 6.24)."""
    raise NotImplementedError("WS1")
