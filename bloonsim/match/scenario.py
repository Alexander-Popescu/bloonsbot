"""Build a ``MatchState`` from a position description (no game history).  [WS5]

Used by the bot's analyzers (turn a World Model, including estimated opponent cash bounds, into a simulatable
state), by tests (one tower vs one bloon), and by the conformance suite. A scenario never bypasses rules that
matter for the outcome: towers are created with ``engine.towers.create_tower`` and placements are checked
unless ``trust_positions`` is set.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from bloonsim.match.config import MatchConfig

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.state import MatchState


@dataclass(frozen=True, slots=True)
class TowerSpec:
    type_name: str
    x: float
    y: float
    upgrade_seq: tuple[int, ...] = ()  # purchase order of paths (incremental upgrade model, ES §6.1)
    targeting: str | None = None
    total_spent: float | None = None  # None = combo cost
    rng_state: int | None = None  # None = assign by the round-start reseed order


@dataclass(frozen=True, slots=True)
class BloonSpec:
    type_name: str
    route: int  # start node
    distance: float
    camo: bool = False
    regrow: bool = False
    sent: bool = False
    health: float | None = None  # None = fresh layer HP


@dataclass(frozen=True, slots=True)
class PlayerSpec:
    cash: float
    income: float
    lives: int
    towers: tuple[TowerSpec, ...] = ()
    power_uses: dict[str, int] = field(default_factory=dict)  # power -> uses already spent
    power_elapsed: dict[str, float] = field(default_factory=dict)  # power -> seconds since last use
    income_timer: float = 0.0


@dataclass(frozen=True, slots=True)
class Scenario:
    config: MatchConfig
    round: int
    time_into_round: float  # seconds since the round started (natural waves fast-forwarded to this point)
    players: tuple[PlayerSpec, PlayerSpec]
    bloons: tuple[tuple[BloonSpec, ...], tuple[BloonSpec, ...]] = ((), ())  # per side, extra bloons
    incoming_sends: tuple[tuple[str, ...], tuple[str, ...]] = ((), ())  # per side, queued bloonsets
    natural_waves: str = "from_round"  # "from_round" | "none" (isolate a test)
    trust_positions: bool = False


def build_state(scenario: Scenario, gd: "GameData") -> "MatchState":
    raise NotImplementedError("WS5")
