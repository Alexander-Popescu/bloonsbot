"""Observations: only what a real player can see.  [types: WS0 contract; builder: WS5]

Everything is copied into frozen dataclasses, so players can never reach into ``MatchState``. Hidden values are
``None``. ``NET_SYNCED`` values come from ``PlayerState.synced_opponent_*``. The opponent's board is read from
their authoritative field (``UnknownsConfig.observe_opponent_field``; the real client shows a lagging mirror). The
UI renders from the human's Observation, so it shows no more than the game would (ARCHITECTURE §10).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from bloonsim.match.actions import ActionResult
from bloonsim.match.events import Event

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.config import VisibilityConfig
    from bloonsim.match.state import MatchState


@dataclass(frozen=True, slots=True)
class TowerView:
    id: int
    type_name: str
    x: float
    y: float
    p1: int
    p2: int
    kind: str
    targeting: str | None  # None when hidden
    ability_ready: tuple[tuple[int, float], ...] | None  # (slot, seconds left); None when hidden
    sell_value: int | None  # own towers only


@dataclass(frozen=True, slots=True)
class BloonView:
    id: int
    type_name: str
    camo: bool
    regrow: bool
    x: float
    y: float
    route: int
    distance: float
    route_length: float
    health: float | None  # None when VisibilityConfig.bloon_health is HIDDEN


@dataclass(frozen=True, slots=True)
class CollectableView:
    id: int
    x: float
    y: float
    value: float
    expires_in: float


@dataclass(frozen=True, slots=True)
class PowerView:
    power: str
    uses_left: int
    ready_in: float  # seconds (0 = ready)


@dataclass(frozen=True, slots=True)
class SendView:
    bloonset: str
    camo: bool
    regrow: bool
    queued_tick: int


@dataclass(frozen=True, slots=True)
class SendOption:
    """One entry of the send menu for the observer (price/unlock right now)."""

    bloonset: str
    cost: float
    camo_cost: float | None
    regrow_cost: float | None
    income_change: float
    unlocked: bool


@dataclass(frozen=True, slots=True)
class BoardView:
    side: int
    map_side: str
    towers: tuple[TowerView, ...] | None  # None when hidden
    bloons: tuple[BloonView, ...] | None
    collectables: tuple[CollectableView, ...] | None
    incoming_sends: tuple[SendView, ...] | None  # queue waiting to spawn on this side


@dataclass(frozen=True, slots=True)
class PlayerView:
    index: int
    cash: float | None
    income: float | None
    lives: int | None
    powers: tuple[PowerView, ...] | None
    loadout_towers: tuple[str, ...] | None


@dataclass(frozen=True, slots=True)
class Observation:
    player: int
    tick: int
    time: float
    round: int
    round_phase: str
    next_round_in: float | None  # seconds, when known (PRE_GAME / BETWEEN)
    next_income_in: float  # own income timer
    me: PlayerView
    opponent: PlayerView
    my_board: BoardView
    opponent_board: BoardView
    send_menu: tuple[SendOption, ...]
    events: tuple[Event, ...]  # since the previous observation, visibility-filtered
    action_results: tuple[ActionResult, ...]  # own results since the previous observation
    match_over: bool
    winner: int | None


def build_observation(ms: "MatchState", gd: "GameData", player: int, visibility: "VisibilityConfig",
                      since_tick: int) -> Observation:
    raise NotImplementedError("WS5")
