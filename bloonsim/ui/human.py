"""HumanPlayer: turns UI input into the same Actions every other player uses.  [WS6]

The UI pushes actions into a queue as the user clicks. ``act`` drains it each tick (decision period 1, reaction
delay 0). Banana collection: pointer motion over own pickups produces ``CollectAt`` (game: hover/tap to collect).
"""

from __future__ import annotations

from collections import deque
from typing import TYPE_CHECKING, Sequence

if TYPE_CHECKING:
    from bloonsim.match.actions import Action
    from bloonsim.match.observation import Observation
    from bloonsim.players.base import MatchInfo


class HumanPlayer:
    name = "human"

    def __init__(self) -> None:
        self.queue: deque["Action"] = deque()
        self.info: "MatchInfo | None" = None
        self.last_obs: "Observation | None" = None

    def push(self, action: "Action") -> None:
        self.queue.append(action)

    def reset(self, info: "MatchInfo") -> None:
        self.info = info
        self.queue.clear()

    def act(self, obs: "Observation") -> Sequence["Action"]:
        self.last_obs = obs
        out = tuple(self.queue)
        self.queue.clear()
        return out
