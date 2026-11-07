"""HumanPlayer: turns UI input into the same Actions every other player uses.  [WS6]

The UI pushes actions into a queue as the user clicks. ``act`` drains it each tick (decision period 1, reaction
delay 0). Banana collection: pointer motion over own pickups produces ``CollectAt`` (game: hover/tap to collect).
"""

from __future__ import annotations

from collections import deque
from typing import TYPE_CHECKING, Sequence

from bloonsim.match.actions import CollectAt

if TYPE_CHECKING:
    from bloonsim.match.actions import Action, ActionResult
    from bloonsim.match.observation import Observation
    from bloonsim.players.base import MatchInfo

#: Pointer-over-pickup radius in map px, for deciding *when* to send ``CollectAt`` (UI only). It is about the
#: half-size of the ``bananas`` frame (≈30x26 texture px = 15x13 map px). The match decides whether the point
#: actually collects anything (engine collect radius: WS4).
HOVER_PICKUP_RADIUS = 10.0


class HumanPlayer:
    name = "human"

    def __init__(self) -> None:
        self.queue: deque["Action"] = deque()
        self.info: "MatchInfo | None" = None
        self.last_obs: "Observation | None" = None
        self._collect_sent: dict[int, tuple[float, float]] = {}  # pickup id -> pointer pos of the last CollectAt
        #: action results of every observation since the UI last took them (several ticks run per frame)
        self.unseen_results: list["ActionResult"] = []

    def push(self, action: "Action") -> None:
        self.queue.append(action)

    def reset(self, info: "MatchInfo") -> None:
        self.info = info
        self.queue.clear()
        self._collect_sent.clear()
        self.unseen_results.clear()

    def act(self, obs: "Observation") -> Sequence["Action"]:
        self.last_obs = obs
        if obs is not None:
            self.unseen_results.extend(obs.action_results)
        out = tuple(self.queue)
        self.queue.clear()
        return out

    def take_results(self) -> list["ActionResult"]:
        out, self.unseen_results = self.unseen_results, []
        return out

    def hover(self, hover: tuple[str, float, float] | None, obs: "Observation | None") -> CollectAt | None:
        """Queue ``CollectAt`` at the pointer when it is over one of my pickups.

        One action per pickup per pointer position (moving over the same banana again retries)."""
        if hover is None or obs is None or obs.my_board.collectables is None:
            return None
        side, x, y = hover
        live = {c.id for c in obs.my_board.collectables}
        for cid in [k for k in self._collect_sent if k not in live]:
            del self._collect_sent[cid]
        if side != obs.my_board.map_side:
            return None
        r2 = HOVER_PICKUP_RADIUS * HOVER_PICKUP_RADIUS
        for c in obs.my_board.collectables:
            if (c.x - x) ** 2 + (c.y - y) ** 2 <= r2 and self._collect_sent.get(c.id) != (x, y):
                self._collect_sent[c.id] = (x, y)
                action = CollectAt(x, y)
                self.push(action)
                return action
        return None


class Spectator(HumanPlayer):
    """The window's seat when programme players play both sides (``--bot``, ``--replay``): clicks still select
    towers and the speed keys work, but no action is kept (it is not a player of the match)."""

    name = "spectator"

    def push(self, action: "Action") -> None:
        return None

    def take_results(self) -> None:  # type: ignore[override]
        """None: the HUD reads the results of the observation it draws (``Hud.observe``)."""
        return None
