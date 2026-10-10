"""Replays: record and play back action logs.  [WS5]

A replay file holds ``MatchConfig``, ``GameData.fingerprint``, the per-player ``StampedAction`` lists, and
optional periodic digests. Playing it back must reproduce every digest (determinism test). Human UI sessions
are recorded the same way, so any played game can be re-simulated and debugged.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Sequence

from bloonsim.match.actions import StampedAction
from bloonsim.match.config import MatchConfig

if TYPE_CHECKING:
    from bloonsim.match.actions import Action
    from bloonsim.match.observation import Observation
    from bloonsim.players.base import MatchInfo


@dataclass(slots=True)
class ReplayLog:
    config: MatchConfig
    data_fingerprint: str
    actions: list[StampedAction] = field(default_factory=list)
    digests: dict[int, str] = field(default_factory=dict)  # tick -> state digest

    def save(self, path: Path) -> None:
        raise NotImplementedError("WS5 (JSON, versioned)")

    @classmethod
    def load(cls, path: Path) -> "ReplayLog":
        raise NotImplementedError("WS5")


class ReplayPlayer:
    """Returns the recorded actions of one player at their recorded ticks (requires reaction delay 0,
    decision period 1)."""

    name = "replay"

    def __init__(self, log: ReplayLog, player: int) -> None:
        self.log = log
        self.player = player

    def reset(self, info: "MatchInfo") -> None:
        raise NotImplementedError("WS5")

    def act(self, obs: "Observation") -> Sequence["Action"]:
        raise NotImplementedError("WS5")
