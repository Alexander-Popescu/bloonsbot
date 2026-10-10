"""The Player protocol.  [WS0 contract]

A player sees only ``MatchInfo`` (static, visibility-filtered) and ``Observation``s, and acts only through
``bloonsim.match.actions``. The runner calls ``act`` every ``decision_period_ticks``. Returned actions are stamped
for ``obs.tick + reaction_delay_ticks`` (``match.runner.PlayerSlot``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, Sequence, runtime_checkable

if TYPE_CHECKING:
    from bloonsim.match.actions import Action
    from bloonsim.match.observation import Observation


@dataclass(frozen=True, slots=True)
class MatchInfo:
    player: int  # my index (I defend sides[player])
    map_name: str
    my_map_side: str  # "left" | "right"
    opponent_map_side: str
    my_towers: tuple[str, ...]  # loadout
    my_powers: tuple[str, ...]  # effective powers (forced in Boosts Only)
    opponent_towers: tuple[str, ...] | None  # None when VisibilityConfig.opponent_loadout is HIDDEN
    opponent_powers: tuple[str, ...] | None
    mode: str
    ruleset: str
    dt: float  # seconds per tick (float32 1/60)
    is_host: bool  # schedules rounds; its towers come first in the round-start reseed (UnknownsConfig.host_slot)
    data_fingerprint: str


@runtime_checkable
class Player(Protocol):
    name: str

    def reset(self, info: MatchInfo) -> None:
        """Called once before the first observation."""
        ...

    def act(self, obs: "Observation") -> Sequence["Action"]:
        """Return the actions to take now (possibly empty)."""
        ...
