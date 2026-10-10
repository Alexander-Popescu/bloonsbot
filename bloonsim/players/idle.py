"""A player that never acts (baseline opponent for tests and for measuring natural-round leaks).  [WS0]"""

from __future__ import annotations

from typing import TYPE_CHECKING, Sequence

if TYPE_CHECKING:
    from bloonsim.match.actions import Action
    from bloonsim.match.observation import Observation
    from bloonsim.players.base import MatchInfo


class IdlePlayer:
    name = "idle"

    def reset(self, info: "MatchInfo") -> None:
        self.info = info

    def act(self, obs: "Observation") -> Sequence["Action"]:
        return ()
